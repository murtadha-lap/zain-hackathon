"""Evaluation batches: one chosen model over the dataset's locked test split.

A batch never touches live tickets or queues. Each test row is a BatchItem; the model's answer, the checks'
decision, tokens, latency and cost are stored on it. In-process asyncio with Semaphore(batch_concurrency).
"""
from __future__ import annotations

import asyncio
import statistics
from collections import Counter

from sqlalchemy import func
from sqlmodel import Session, select

from ..db import new_session
from ..llm.base import ProviderConfig
from ..logging_utils import get_logger, mask_pii
from ..models import Batch, BatchItem, ModelConfig, Triage, utcnow
from .evaluation import EvalItem, compute_eval
from .pipeline import render_prompt, run_triage
from .pricing import cost_usd, is_local, prices_for_row
from .routing import get_settings, route_for

log = get_logger("batches")

# Rough guess when the model has no past calls: ~3 characters per token for Arabic-heavy text,
# and a JSON answer with a short draft reply.
CHARS_PER_TOKEN = 3.0
ROUGH_TOKENS_OUT = 350


def estimate(session: Session, model: ModelConfig, rows: list) -> dict:
    """Expected tokens and cost for running `model` over `rows`."""
    prices = prices_for_row(model)
    past_in, past_out = session.exec(
        select(func.avg(Triage.tokens_in), func.avg(Triage.tokens_out))
        .where(Triage.model_config_id == model.id, Triage.tokens_in.is_not(None))
    ).one()
    item_in, item_out = session.exec(
        select(func.avg(BatchItem.tokens_in), func.avg(BatchItem.tokens_out))
        .join(Batch, Batch.id == BatchItem.batch_id)
        .where(Batch.model_config_id == model.id, BatchItem.tokens_in.is_not(None))
    ).one()
    avg_in = item_in or past_in
    avg_out = item_out or past_out
    if avg_in:
        basis = "history"
        tin, tout = int(round(avg_in)), int(round(avg_out or ROUGH_TOKENS_OUT))
    else:
        basis = "rough"
        settings = get_settings(session)
        system_chars = len(render_prompt(settings["system_prompt"], utcnow()))
        avg_text = (sum(len(r.text) for r in rows) / len(rows)) if rows else 0
        tin, tout = int((system_chars + avg_text) / CHARS_PER_TOKEN), ROUGH_TOKENS_OUT
    n = len(rows)
    est = cost_usd(prices, tin * n, tout * n)
    return {
        "items": n,
        "is_free": is_local(model.provider),
        "price_in_per_mtok": prices[0] if prices else None,
        "price_out_per_mtok": prices[1] if prices else None,
        "tokens_in_per_item": tin,
        "tokens_out_per_item": tout,
        "basis": basis,
        "est_cost_usd": est,
    }


async def run_batch(batch_id: int) -> None:
    with new_session() as s:
        batch = s.get(Batch, batch_id)
        if batch is None:
            return
        model = s.get(ModelConfig, batch.model_config_id)
        if model is None:
            batch.status, batch.error, batch.finished_at = "failed", "model was deleted", utcnow()
            s.add(batch)
            s.commit()
            return
        cfg = ProviderConfig.from_row(model)
        prices = prices_for_row(model)
        settings = get_settings(s)
        batch.status = "running"
        batch.started_at = utcnow()
        batch.processed = batch.routed = batch.escalated = batch.failed = 0
        batch.error = None
        s.add(batch)
        s.commit()
        item_ids = list(s.exec(select(BatchItem.id).where(BatchItem.batch_id == batch_id).order_by(BatchItem.id)).all())
    sem = asyncio.Semaphore(max(1, int(settings.get("batch_concurrency", 8))))

    async def one(item_id: int) -> None:
        with new_session() as s:
            item = s.get(BatchItem, item_id)
            text, created_at = item.text, item.ticket_created_at
        comp, error = None, None
        async with sem:
            try:
                comp = await run_triage(cfg, text, created_at, settings)
            except Exception as e:  # configuration problem (prompt) or provider bug: keep the batch going
                error = f"{type(e).__name__}: {e}"[:500]
                log.warning(mask_pii(f"batch {batch_id}: item {item_id} failed: {error}"))
        # sync DB writes with no await in between: no race between coroutines on the event loop
        with new_session() as s:
            item = s.get(BatchItem, item_id)
            b = s.get(Batch, batch_id)
            b.processed += 1
            if comp is None or comp.error:
                item.status = "failed"
                item.error = error or comp.error
                b.failed += 1
            else:
                item.status = "done"
                b.routed += comp.decision == "routed"
                b.escalated += comp.decision == "escalated"
            if comp is not None:
                item.category, item.secondary_category, item.priority = comp.category, comp.secondary_category, comp.priority
                item.fields, item.raw_fields, item.flags = comp.fields, comp.raw_fields, comp.flags
                item.confidence, item.decision, item.escalation_reason = comp.confidence, comp.decision, comp.escalation_reason
                item.team_key = route_for(s, comp.category)[0] if comp.decision == "routed" else None
                item.draft_reply = comp.draft_reply
                item.latency_ms, item.tokens_in, item.tokens_out = comp.latency_ms, comp.tokens_in, comp.tokens_out
                item.cost_usd = cost_usd(prices, comp.tokens_in, comp.tokens_out)
            s.add(item)
            s.add(b)
            s.commit()

    try:
        await asyncio.gather(*(one(i) for i in item_ids))
        finalize_batch(batch_id)
    except Exception as e:  # pragma: no cover
        log.exception(f"batch {batch_id} crashed")
        with new_session() as s:
            b = s.get(Batch, batch_id)
            b.status = "failed"
            b.error = f"{type(e).__name__}: {e}"
            b.finished_at = utcnow()
            s.add(b)
            s.commit()


def _percentile(values: list[int], q: float) -> int | None:
    if not values:
        return None
    if len(values) == 1:
        return values[0]
    return int(round(statistics.quantiles(values, n=100, method="inclusive")[int(q) - 1]))


def finalize_batch(batch_id: int) -> None:
    with new_session() as s:
        b = s.get(Batch, batch_id)
        model = s.get(ModelConfig, b.model_config_id)
        items = s.exec(select(BatchItem).where(BatchItem.batch_id == batch_id)).all()

        per_team: Counter = Counter()
        reasons: Counter = Counter()
        errors: Counter = Counter()
        confs, latencies, evals = [], [], []
        tin = tout = 0
        cost = 0.0
        cost_known = model is not None and prices_for_row(model) is not None
        for i in items:
            if i.status == "failed":
                errors[(i.error or "model error")[:160]] += 1
            elif i.decision == "routed":
                per_team[i.team_key or "unrouted"] += 1
            elif i.escalation_reason:
                reasons[i.escalation_reason] += 1
            if i.confidence is not None:
                confs.append(i.confidence)
            if i.latency_ms is not None:
                latencies.append(i.latency_ms)
            tin += i.tokens_in or 0
            tout += i.tokens_out or 0
            cost += i.cost_usd or 0.0
            if i.gold:
                evals.append(EvalItem(
                    text=i.text, gold=i.gold, pred_category=i.category, pred_fields=i.fields,
                    raw_fields=i.raw_fields, escalated=i.status == "failed" or i.decision == "escalated",
                ))
        b.per_team = dict(per_team)
        b.escalation_reasons = dict(reasons)
        b.avg_confidence = round(sum(confs) / len(confs), 4) if confs else None
        b.eval = compute_eval(evals)
        b.tokens_in, b.tokens_out = tin, tout
        b.cost_usd = round(cost, 6) if cost_known else None
        b.latency_p50_ms = _percentile(latencies, 50)
        b.latency_p95_ms = _percentile(latencies, 95)
        b.error = "; ".join(f"{n} item(s): {msg}" for msg, n in errors.most_common(3)) or None
        b.status = "failed" if b.total and b.failed >= b.total else "completed"
        b.finished_at = utcnow()
        s.add(b)
        s.commit()
        log.info(f"batch {batch_id} {b.status}: total={b.total} routed={b.routed} escalated={b.escalated} "
                 f"failed={b.failed} cost={b.cost_usd}")
