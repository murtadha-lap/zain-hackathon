from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from sqlmodel import Session, delete, select, update

from ..db import get_session
from ..deps import require_admin, require_staff
from ..models import Batch, Decision, Message, ModelConfig, Ticket, Triage, User, utcnow
from ..schemas import BatchCreate, BatchEstimateOut, BatchName, BatchOut, BatchReviewIn, BatchTicketOut, OkResponse, Page
from ..serializers import batch_out, batch_ticket_out
from ..services import ai_review
from ..services import batches as batch_service
from ..services.dataset import DatasetError, load_test_split
from ..services.pipeline import PipelineError, resolve_model
from ..services.pricing import cost_usd, prices_for_row
from ..services.review_stats import DONE_STATUSES, ai_review_stats, human_stats, in_batch
from ..services.routing import route_for

router = APIRouter(prefix="/api/batches", tags=["batches"])

TICKET_FILTERS = ("all", "wrong", "escalated", "failed", "edited", "open")


def _get(session: Session, batch_id: int) -> Batch:
    b = session.get(Batch, batch_id)
    if b is None:
        raise HTTPException(404, "Batch not found")
    return b


def _providers(session: Session) -> dict[int, str]:
    return {m.id: m.provider for m in session.exec(select(ModelConfig)).all()}


def _tickets(session: Session, batch_id: int) -> list[Ticket]:
    return list(session.exec(select(Ticket).where(in_batch(batch_id)).order_by(Ticket.id)).all())


def _out(session: Session, b: Batch, providers: dict[int, str]) -> dict:
    tickets = _tickets(session, b.id)
    return batch_out(b, providers.get(b.model_config_id), human_stats(session, tickets), ai_review_stats(session, tickets))


def _reviewer(session: Session, model_config_id: int) -> ModelConfig:
    """The model the AI team member works with. Any enabled model; it only ever sees test tickets."""
    model = _model_for_batch(session, model_config_id)
    problem = batch_service.model_problem(model)
    if problem:
        raise HTTPException(400, problem)
    return model


def _model_for_batch(session: Session, model_config_id: int) -> ModelConfig:
    try:
        return resolve_model(session, model_config_id, require_enabled=True)
    except PipelineError as e:
        raise HTTPException(400, str(e)) from e


def _test_rows() -> list:
    try:
        return load_test_split()
    except DatasetError as e:
        raise HTTPException(503, str(e)) from e


@router.get("", response_model=list[BatchOut])
def list_batches(session: Session = Depends(get_session), _=Depends(require_admin)):
    providers = _providers(session)
    return [_out(session, b, providers) for b in session.exec(select(Batch).order_by(Batch.id.desc())).all()]


@router.get("/names", response_model=list[BatchName])
def batch_names(session: Session = Depends(get_session), _=Depends(require_staff)):
    """For the source filter in every queue (agents and team members too)."""
    rows = session.exec(select(Batch).order_by(Batch.id.desc())).all()
    return [{"id": b.id, "name": b.name, "model_name": b.model_name, "total": b.total} for b in rows]


@router.get("/estimate", response_model=BatchEstimateOut)
def estimate_batch(model_config_id: int, session: Session = Depends(get_session), _=Depends(require_admin)):
    model = _model_for_batch(session, model_config_id)
    return batch_service.estimate(session, model, _test_rows())


@router.get("/{batch_id}", response_model=BatchOut)
def get_batch(batch_id: int, session: Session = Depends(get_session), _=Depends(require_admin)):
    return _out(session, _get(session, batch_id), _providers(session))


@router.delete("/{batch_id}", response_model=OkResponse)
def delete_batch(batch_id: int, session: Session = Depends(get_session), _=Depends(require_admin)):
    """Remove the batch and the test tickets it created (with their triages, messages and decisions).
    Real customer tickets that an older batch re-triaged are kept; they just lose the batch tag."""
    b = _get(session, batch_id)
    if b.status in ("queued", "running"):
        raise HTTPException(409, "The batch is still running. Wait for it to finish, then delete it.")
    if b.review_status in ai_review.ACTIVE:
        raise HTTPException(409, "The AI team member is still reviewing this batch. Wait for it to finish, then delete it.")
    ids = list(session.exec(select(Ticket.id).where(in_batch(batch_id))).all())
    if ids:
        for table in (Message, Decision, Triage):
            session.exec(delete(table).where(table.ticket_id.in_(ids)))
        session.exec(delete(Ticket).where(Ticket.id.in_(ids)))
    session.exec(update(Triage).where(Triage.batch_id == batch_id).values(batch_id=None))
    session.exec(update(Ticket).where(Ticket.batch_id == batch_id).values(batch_id=None))
    session.delete(b)
    session.commit()
    return {"ok": True}


@router.post("", response_model=BatchOut)
def create_batch(body: BatchCreate, background: BackgroundTasks, session: Session = Depends(get_session),
                 admin: User = Depends(require_admin)):
    """Create one real ticket per test-split row and triage them with the chosen model (no fallback)."""
    model = _model_for_batch(session, body.model_config_id)
    problem = batch_service.model_problem(model)
    if problem:
        raise HTTPException(400, problem)
    reviewer = _reviewer(session, body.reviewer_model_config_id) if body.reviewer_model_config_id else None
    rows = _test_rows()
    est = batch_service.estimate(session, model, rows)
    b = Batch(
        name=body.name or f"{model.name} · test split · {utcnow():%Y-%m-%d %H:%M}",
        model_config_id=model.id, model_name=model.name, status="queued", source="test", dataset="test",
        total=len(rows), est_cost_usd=est["est_cost_usd"], created_by_id=admin.id, created_by_name=admin.full_name,
    )
    session.add(b)
    session.flush()
    if reviewer is not None:  # the pipeline routes the batch's tickets to the AI team member as they come in
        ai_review.start_review(session, b, reviewer)
    now = utcnow()
    tickets = [
        # created_at keeps the row's own time: relative dates in the text ("yesterday") resolve against it
        Ticket(channel=r.channel, text=r.text, status="new", is_synthetic=True, gold=r.gold, external_id=r.external_id,
               batch_id=b.id, created_at=r.created_at or now, updated_at=now)
        for r in rows
    ]
    session.add_all(tickets)
    session.flush()
    b.ticket_ids = [t.id for t in tickets]
    session.add(b)
    session.commit()
    session.refresh(b)
    background.add_task(batch_service.run_batch, b.id)
    return batch_out(b, model.provider, human_stats(session, tickets), ai_review_stats(session, tickets))


@router.post("/{batch_id}/review", response_model=BatchOut)
def review_batch(batch_id: int, body: BatchReviewIn, background: BackgroundTasks, session: Session = Depends(get_session),
                 _=Depends(require_admin)):
    """Let the AI team member work the batch's open routed tickets: it takes them from the team members,
    sends each draft as it is or edits it, and approves. The batch then shows how many drafts needed an edit."""
    b = _get(session, batch_id)
    if b.status in ("queued", "running"):
        raise HTTPException(409, "The batch is still running. Choose the AI team member when you start a batch, "
                                 "or wait for it to finish.")
    if b.review_status in ai_review.ACTIVE:
        raise HTTPException(409, "The AI team member is already reviewing this batch.")
    reviewer = _reviewer(session, body.model_config_id)
    taken = ai_review.start_review(session, b, reviewer)
    if not taken:
        session.rollback()
        raise HTTPException(400, "The batch has no open routed tickets to review.")
    session.commit()
    session.refresh(b)
    background.add_task(ai_review.run_review, b.id)
    return _out(session, b, _providers(session))


@router.get("/{batch_id}/tickets", response_model=Page[BatchTicketOut])
def batch_tickets(batch_id: int, filter: str = Query("all"), page: int = Query(1, ge=1), page_size: int = Query(25, ge=1),
                  session: Session = Depends(get_session), _=Depends(require_admin)):
    """The batch's tickets: gold label, the batch model's answer, and what people did with it."""
    if filter not in TICKET_FILTERS:
        raise HTTPException(400, f"filter must be one of {', '.join(TICKET_FILTERS)}")
    page_size = min(page_size, 100)
    b = _get(session, batch_id)
    model = session.get(ModelConfig, b.model_config_id)
    prices = prices_for_row(model) if model else None
    tickets = _tickets(session, batch_id)
    triages = batch_service.batch_triages(session, batch_id)
    ids = [t.id for t in tickets]
    approves: dict[int, Decision] = {}
    if ids:
        for d in session.exec(select(Decision).where(Decision.ticket_id.in_(ids), Decision.action == "approve").order_by(Decision.id)).all():
            approves[d.ticket_id] = d

    rows = []
    for t in tickets:
        tr = triages.get(t.id)
        d = approves.get(t.id)
        gold = t.gold or {}
        wrong = tr is not None and not tr.error and gold.get("category") is not None and tr.category != gold.get("category")
        keep = {
            "all": True,
            "wrong": wrong,
            "escalated": tr is not None and not tr.error and tr.decision == "escalated",
            "failed": tr is not None and bool(tr.error),
            "edited": d is not None and (d.edit_ratio or 0) > 0,
            "open": t.status not in DONE_STATUSES,
        }[filter]
        if keep:
            rows.append(batch_ticket_out(
                t, tr, d,
                team_key=route_for(session, tr.category)[0] if tr is not None and tr.decision == "routed" else None,
                cost=cost_usd(prices, tr.tokens_in, tr.tokens_out) if tr is not None else None,
            ))
    chunk = rows[(page - 1) * page_size: page * page_size]
    return {"items": chunk, "total": len(rows), "page": page, "page_size": page_size}
