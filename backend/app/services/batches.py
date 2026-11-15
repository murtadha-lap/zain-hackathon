"""Batches: one chosen model over the dataset's locked test split, inside the real system.

Each test row becomes a real ticket (is_synthetic, tagged with batch_id) that is triaged by the batch's model
and then routed to a team queue or escalated to the agents, like a Telegram ticket. People then approve the
draft as is or edit it, so the batch also measures how much human work each model's drafts need. Batch
tickets have no Telegram chat: approving them sends nothing. Filters (source / batch) keep them apart from
real customers in every queue and on the dashboard.

Model-side numbers (accuracy vs gold, tokens, cost, latency) come from the triages tagged with the batch;
the human-side numbers (edit size, label fixes) come from services/review_stats.py.
"""
from __future__ import annotations

import asyncio
import statistics
from collections import Counter

import httpx
from sqlalchemy import func
from sqlmodel import Session, select

from ..db import new_session
from ..llm.keys import resolve_api_key
from ..logging_utils import get_logger, mask_pii
from ..models import Batch, ModelConfig, Ticket, Triage, utcnow
from .ai_review import run_review
from .evaluation import EvalItem, compute_eval
from .pipeline import PipelineError, render_prompt, resolve_model, triage_ticket
from .pricing import cost_usd, is_local, prices_for_row
from .routing import get_settings, route_for

log = get_logger("batches")

# Rough guess when the model has no past calls: ~3 characters per token for Arabic-heavy text,
# and a JSON answer with a short draft reply.
CHARS_PER_TOKEN = 3.0
ROUGH_TOKENS_OUT = 350


def model_problem(model: ModelConfig) -> str | None:
    """Why the model can't run right now (checked before creating 200 tickets), or None."""
    if model.provider == "vllm":
        url = (model.base_url or "").rstrip("/") + "/models"
        try:
            httpx.get(url, timeout=3.0)
        except httpx.HTTPError:
            return f"The vLLM server for '{model.name}' is not reachable at {model.base_url}. Start it first (docs/vllm.md)."
        return None
    return resolve_api_key(model).problem


def estimate(session: Session, model: ModelConfig, rows: list) -> dict:
    """Expected tokens and cost for running `model` over `rows`, from its past calls when there are some."""
    prices = prices_for_row(model)
    avg_in, avg_out = session.exec(
        select(func.avg(Triage.tokens_in), func.avg(Triage.tokens_out))
        .where(Triage.model_config_id == model.id, Triage.tokens_in.is_not(None))
    ).one()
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
    return {
        "items": n,
        "is_free": is_local(model.provider),
        "price_in_per_mtok": prices[0] if prices else None,
        "price_out_per_mtok": prices[1] if prices else None,
        "tokens_in_per_item": tin,
        "tokens_out_per_item": tout,
        "basis": basis,
        "est_cost_usd": cost_usd(prices, tin * n, tout * n),
    }


def _bucket(session: Session, tr: Triage) -> str:
    """How the batch counts a stored answer: routed, escalated, or failed (no usable answer)."""
    if tr.decision == "routed" and route_for(session, tr.category)[0]:
        return "routed"
    return "failed" if (tr.escalation_reason or "model_error") == "model_error" else "escalated"


async def run_batch(batch_id: int) -> None:
    """Triage the batch's tickets. Tickets the batch already answered are skipped and counted from their
    stored answers, so a batch that a server restart interrupted continues where it stopped."""
    with new_session() as s:
        batch = s.get(Batch, batch_id)
        if batch is None:
            return
        settings = get_settings(s)
        done = batch_triages(s, batch_id)
        counts = Counter(_bucket(s, tr) for tr in done.values())
        batch.status = "running"
        batch.started_at = batch.started_at or utcnow()
        batch.processed = len(done)
        batch.routed, batch.escalated, batch.failed = counts["routed"], counts["escalated"], counts["failed"]
        batch.error = None
        s.add(batch)
        s.commit()
        ticket_ids = [t for t in (batch.ticket_ids or []) if t not in done]
        model_config_id = batch.model_config_id
    sem = asyncio.Semaphore(max(1, int(settings.get("batch_concurrency", 8))))
    errors: Counter = Counter()

    async def one(tid: int) -> None:
        outcome = None
        async with sem:
            try:
                outcome = await triage_ticket(tid, model_config_id, batch_id=batch_id)
            except PipelineError as e:
                errors[str(e)[:160]] += 1
            except Exception as e:  # keep the batch going
                errors[f"{type(e).__name__}: {e}"[:160]] += 1
                log.exception(mask_pii(f"batch {batch_id}: ticket {tid} failed"))
        # sync DB update with no await in between: no race between coroutines on the event loop
        with new_session() as s2:
            b = s2.get(Batch, batch_id)
            b.processed += 1
            if outcome is None or outcome.escalation_reason == "model_error":
                b.failed += 1  # no usable answer: the ticket sits with the agents as 'model error'
            elif outcome.decision == "routed":
                b.routed += 1
            else:
                b.escalated += 1
            s2.add(b)
            s2.commit()

    try:
        await asyncio.gather(*(one(t) for t in ticket_ids))
        finalize_batch(batch_id, errors)
    except Exception as e:  # pragma: no cover
        log.exception(f"batch {batch_id} crashed")
        with new_session() as s:
            b = s.get(Batch, batch_id)
            b.status = "failed"
            b.error = f"{type(e).__name__}: {e}"
            b.finished_at = utcnow()
            s.add(b)
            s.commit()
    # chosen when the batch was started: the AI team member now works the routed tickets
    with new_session() as s:
        b = s.get(Batch, batch_id)
        review = b is not None and b.reviewer_model_id is not None and b.review_status in ("queued", "running")
    if review:
        await run_review(batch_id)


async def resume_interrupted(batch_ids: list[int]) -> None:
    """After a restart: continue the batches the stopped server left unfinished, one after another.
    A batch whose model cannot run any more is closed as failed instead."""
    for batch_id in batch_ids:
        try:
            await _resume(batch_id)
        except Exception:  # one batch that cannot continue must not stop the next one
            log.exception(f"batch {batch_id}: could not continue after the restart")


async def _resume(batch_id: int) -> None:
    with new_session() as s:
        batch = s.get(Batch, batch_id)
        if batch is None:
            return
        try:
            model, problem = resolve_model(s, batch.model_config_id, require_enabled=True), None
        except PipelineError as e:
            model, problem = None, str(e)
    if model is not None:
        problem = await asyncio.to_thread(model_problem, model)  # a blocking reachability check
    if problem:
        with new_session() as s:
            b = s.get(Batch, batch_id)
            b.status, b.finished_at = "failed", utcnow()
            b.error = f"The server restarted while the batch was running and could not continue it: {problem}"
            s.add(b)
            s.commit()
        log.warning(f"batch {batch_id} not continued after the restart: {problem}")
        return
    log.info(f"batch {batch_id}: continuing after the restart")
    await run_batch(batch_id)


def _percentile(values: list[int], q: int) -> int | None:
    if not values:
        return None
    if len(values) == 1:
        return values[0]
    return int(round(statistics.quantiles(values, n=100, method="inclusive")[q - 1]))


def batch_triages(session: Session, batch_id: int) -> dict[int, Triage]:
    """The batch model's answer per ticket (later re-triages by people are not the batch's answer)."""
    latest: dict[int, Triage] = {}
    for tr in session.exec(select(Triage).where(Triage.batch_id == batch_id).order_by(Triage.id)).all():
        latest[tr.ticket_id] = tr
    return latest


def finalize_batch(batch_id: int, errors: Counter | None = None) -> None:
    with new_session() as s:
        b = s.get(Batch, batch_id)
        model = s.get(ModelConfig, b.model_config_id)
        prices = prices_for_row(model) if model else None
        triages = batch_triages(s, batch_id)
        ids = list(triages)
        tickets = {t.id: t for t in s.exec(select(Ticket).where(Ticket.id.in_(ids))).all()} if ids else {}

        per_team: Counter = Counter()
        reasons: Counter = Counter()
        model_errors: Counter = Counter(errors or {})
        confs, latencies, evals = [], [], []
        tin = tout = 0
        for tid, tr in triages.items():
            if tr.error:
                model_errors[tr.error[:160]] += 1
            elif tr.decision == "routed":
                per_team[route_for(s, tr.category)[0] or "unrouted"] += 1
            elif tr.escalation_reason:
                reasons[tr.escalation_reason] += 1
            if tr.confidence is not None:
                confs.append(tr.confidence)
            latencies.append(tr.latency_ms)
            tin += tr.tokens_in or 0
            tout += tr.tokens_out or 0
            t = tickets.get(tid)
            if t is not None and t.gold:
                evals.append(EvalItem(text=t.text, gold=t.gold, pred_category=tr.category, pred_fields=tr.fields,
                                      raw_fields=tr.raw_fields, escalated=tr.decision == "escalated"))
        b.per_team = dict(per_team)
        b.escalation_reasons = dict(reasons)
        b.avg_confidence = round(sum(confs) / len(confs), 4) if confs else None
        b.eval = compute_eval(evals)
        b.tokens_in, b.tokens_out = tin, tout
        b.cost_usd = cost_usd(prices, tin, tout)
        b.latency_p50_ms = _percentile(latencies, 50)
        b.latency_p95_ms = _percentile(latencies, 95)
        b.error = "; ".join(f"{n} ticket(s): {msg}" for msg, n in model_errors.most_common(3)) or None
        b.status = "failed" if b.total and b.failed >= b.total else "completed"
        b.finished_at = utcnow()
        s.add(b)
        s.commit()
        log.info(f"batch {batch_id} {b.status}: total={b.total} routed={b.routed} escalated={b.escalated} "
                 f"failed={b.failed} cost={b.cost_usd}")
