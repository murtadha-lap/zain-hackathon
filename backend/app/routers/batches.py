from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from sqlmodel import Session, select

from ..db import get_session
from ..deps import require_admin
from ..models import Batch, BatchItem, ModelConfig, User, utcnow
from ..schemas import BatchCreate, BatchEstimateOut, BatchItemOut, BatchOut, Page
from ..serializers import batch_item_out, batch_out
from ..services.batches import estimate, run_batch
from ..services.dataset import DatasetError, load_test_split
from ..services.pipeline import PipelineError, resolve_model

router = APIRouter(prefix="/api/batches", tags=["batches"])

ITEM_FILTERS = ("all", "wrong", "escalated", "failed")


def _get(session: Session, batch_id: int) -> Batch:
    b = session.get(Batch, batch_id)
    if b is None:
        raise HTTPException(404, "Batch not found")
    return b


def _providers(session: Session) -> dict[int, str]:
    return {m.id: m.provider for m in session.exec(select(ModelConfig)).all()}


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
    return [batch_out(b, providers.get(b.model_config_id)) for b in session.exec(select(Batch).order_by(Batch.id.desc())).all()]


@router.get("/estimate", response_model=BatchEstimateOut)
def estimate_batch(model_config_id: int, session: Session = Depends(get_session), _=Depends(require_admin)):
    model = _model_for_batch(session, model_config_id)
    return estimate(session, model, _test_rows())


@router.get("/{batch_id}", response_model=BatchOut)
def get_batch(batch_id: int, session: Session = Depends(get_session), _=Depends(require_admin)):
    b = _get(session, batch_id)
    return batch_out(b, _providers(session).get(b.model_config_id))


@router.post("", response_model=BatchOut)
def create_batch(body: BatchCreate, background: BackgroundTasks, session: Session = Depends(get_session),
                 admin: User = Depends(require_admin)):
    """Run one model over the test split. Nothing here touches live tickets."""
    model = _model_for_batch(session, body.model_config_id)
    rows = _test_rows()
    est = estimate(session, model, rows)
    b = Batch(
        name=body.name or f"{model.name} · test split · {utcnow():%Y-%m-%d %H:%M}",
        model_config_id=model.id, model_name=model.name, status="queued", source="test", dataset="test",
        total=len(rows), est_cost_usd=est["est_cost_usd"], created_by_id=admin.id, created_by_name=admin.full_name,
    )
    session.add(b)
    session.flush()
    session.add_all([
        BatchItem(batch_id=b.id, external_id=r.external_id, text=r.text, ticket_created_at=r.created_at, gold=r.gold)
        for r in rows
    ])
    session.commit()
    session.refresh(b)
    background.add_task(run_batch, b.id)
    return batch_out(b, model.provider)


@router.get("/{batch_id}/items", response_model=Page[BatchItemOut])
def batch_items(batch_id: int, filter: str = Query("all"), page: int = Query(1, ge=1), page_size: int = Query(25, ge=1),
                session: Session = Depends(get_session), _=Depends(require_admin)):
    if filter not in ITEM_FILTERS:
        raise HTTPException(400, f"filter must be one of {', '.join(ITEM_FILTERS)}")
    page_size = min(page_size, 100)
    _get(session, batch_id)
    stmt = select(BatchItem).where(BatchItem.batch_id == batch_id)
    if filter == "escalated":
        stmt = stmt.where(BatchItem.decision == "escalated", BatchItem.status == "done")
    elif filter == "failed":
        stmt = stmt.where(BatchItem.status == "failed")
    rows = list(session.exec(stmt.order_by(BatchItem.id)).all())
    if filter == "wrong":  # gold lives in JSON: filter in Python (a test split is a few hundred rows)
        rows = [i for i in rows if i.status == "done" and (i.gold or {}).get("category") and i.category != i.gold["category"]]
    total = len(rows)
    chunk = rows[(page - 1) * page_size: page * page_size]
    return {"items": [batch_item_out(i) for i in chunk], "total": total, "page": page, "page_size": page_size}
