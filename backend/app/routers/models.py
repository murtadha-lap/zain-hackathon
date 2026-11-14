from fastapi import APIRouter, Depends, HTTPException
from sqlmodel import Session, select

from ..db import get_session
from ..deps import require_admin, require_staff
from ..enums import PROVIDER_PRESETS
from ..llm.base import ProviderConfig
from ..llm.keys import encrypt_api_key
from ..models import ModelConfig, Triage, utcnow
from ..schemas import LiveOrderIn, ModelConfigCreate, ModelConfigOut, ModelConfigUpdate, ModelTestIn, ModelTestOut, OkResponse
from ..serializers import model_out, triage_out
from ..services.pipeline import PipelineError, run_triage
from ..services.routing import get_settings, route_for

router = APIRouter(prefix="/api/models", tags=["models"])

SAMPLE_TICKET = (
    "السلام عليكم، حولت ربع مليون لأخوية البارحة العصر وطلعتلي العملية ناجحة بس هو للحين ما وصلته. "
    "رقم العملية TX84213907 … شنو السالفة؟ والله فلوس ضرورية"
)


def _get(session: Session, model_id: int) -> ModelConfig:
    row = session.get(ModelConfig, model_id)
    if row is None:
        raise HTTPException(404, "Model not found")
    return row


def _renumber_live_order(session: Session) -> None:
    """Keep live priorities 1..n with no gaps (after a model leaves the order)."""
    chain = session.exec(
        select(ModelConfig).where(ModelConfig.live_priority.is_not(None)).order_by(ModelConfig.live_priority, ModelConfig.id)
    ).all()
    for i, m in enumerate(chain, start=1):
        if m.live_priority != i:
            m.live_priority = i
            session.add(m)


@router.get("", response_model=list[ModelConfigOut])
def list_models(session: Session = Depends(get_session), _=Depends(require_staff)):
    return [model_out(m) for m in session.exec(select(ModelConfig).order_by(ModelConfig.id)).all()]


@router.put("/live-order", response_model=list[ModelConfigOut])
def set_live_order(body: LiveOrderIn, session: Session = Depends(get_session), _=Depends(require_admin)):
    """Live tickets try these models in this order; the next one runs only when the previous one fails."""
    if len(set(body.model_ids)) != len(body.model_ids):
        raise HTTPException(400, "A model can appear only once in the live order")
    rows = {m.id: m for m in session.exec(select(ModelConfig)).all()}
    for mid in body.model_ids:
        if mid not in rows:
            raise HTTPException(404, f"Model {mid} not found")
        if not rows[mid].enabled:
            raise HTTPException(400, f"Model '{rows[mid].name}' is disabled; enable it first")
    position = {mid: i for i, mid in enumerate(body.model_ids, start=1)}
    for m in rows.values():
        new = position.get(m.id)
        if m.live_priority != new:
            m.live_priority = new
            m.updated_at = utcnow()
            session.add(m)
    session.commit()
    return [model_out(m) for m in session.exec(select(ModelConfig).order_by(ModelConfig.id)).all()]


@router.post("", response_model=ModelConfigOut)
def create_model(body: ModelConfigCreate, session: Session = Depends(get_session), _=Depends(require_admin)):
    data = body.model_dump(exclude={"api_key"})
    data["provider"] = body.provider.value
    if body.provider.value in PROVIDER_PRESETS:
        preset_url, preset_env = PROVIDER_PRESETS[body.provider.value]
        data["base_url"] = body.base_url or preset_url
        data["api_key_env"] = body.api_key_env or preset_env
    if body.provider.value in ("vllm", "openai_compatible") and not body.base_url:
        raise HTTPException(400, "base_url is required for vllm / openai_compatible")
    row = ModelConfig(**data)
    if body.api_key:
        row.api_key_encrypted = encrypt_api_key(body.api_key)
    session.add(row)
    session.commit()
    session.refresh(row)
    return model_out(row)


@router.patch("/{model_id}", response_model=ModelConfigOut)
def update_model(model_id: int, body: ModelConfigUpdate, session: Session = Depends(get_session), _=Depends(require_admin)):
    row = _get(session, model_id)
    data = body.model_dump(exclude_unset=True)
    if "api_key" in data:  # left out: the saved key stays
        key = data.pop("api_key")
        row.api_key_encrypted = encrypt_api_key(key) if key else None
    if "provider" in data and data["provider"] is not None:
        data["provider"] = data["provider"].value
    nullable = {"base_url", "api_key_env", "temperature", "effort", "price_in_per_mtok", "price_out_per_mtok"}
    for k, v in data.items():
        if v is None and k not in nullable:
            continue
        setattr(row, k, v)
    if not row.enabled and row.live_priority is not None:
        row.live_priority = None  # a disabled model leaves the live order
        session.add(row)
        session.flush()
        _renumber_live_order(session)
    row.updated_at = utcnow()
    session.add(row)
    session.commit()
    session.refresh(row)
    return model_out(row)


@router.delete("/{model_id}", response_model=OkResponse)
def delete_model(model_id: int, session: Session = Depends(get_session), _=Depends(require_admin)):
    row = _get(session, model_id)
    session.delete(row)
    session.flush()
    _renumber_live_order(session)
    session.commit()
    return {"ok": True}


@router.post("/{model_id}/test", response_model=ModelTestOut)
async def test_model(model_id: int, body: ModelTestIn | None = None, session: Session = Depends(get_session),
                     _=Depends(require_admin)):
    row = _get(session, model_id)
    cfg = ProviderConfig.from_row(row)
    settings = get_settings(session)
    text = (body.text if body and body.text and body.text.strip() else SAMPLE_TICKET)
    try:
        comp = await run_triage(cfg, text, utcnow(), settings)
    except PipelineError as e:
        return {"ok": False, "latency_ms": 0, "message": str(e), "triage": None}
    tri = Triage(
        id=0, ticket_id=0, model_config_id=row.id, model_name=row.name, model_id=row.model_id, provider=row.provider,
        prompt_version=comp.prompt_version, threshold=comp.threshold, category=comp.category,
        secondary_category=comp.secondary_category, priority=comp.priority, fields=comp.fields, flags=comp.flags,
        draft_reply=comp.draft_reply, confidence=comp.confidence, category_probs=comp.category_probs, checks=comp.checks,
        decision=comp.decision, escalation_reason=comp.escalation_reason, latency_ms=comp.latency_ms,
        tokens_in=comp.tokens_in, tokens_out=comp.tokens_out, raw_output=comp.raw_output, error=comp.error,
        created_at=utcnow(),
    )
    ok = comp.error is None
    if ok:
        team, _prio = route_for(session, comp.category)
        conf = "n/a" if comp.confidence is None else f"{comp.confidence:.2f}"
        where = f"routed to {team}" if comp.decision == "routed" else f"escalated ({comp.escalation_reason})"
        message = f"OK: {comp.category}, confidence {conf}, {where}"
    else:
        message = comp.error or "model error"
    return {"ok": ok, "latency_ms": comp.latency_ms, "message": message, "triage": triage_out(tri)}
