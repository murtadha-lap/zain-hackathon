"""The AI team member: a model that works the routed tickets of a batch the way a team member does.

For every routed ticket it reads the customer's message, the labels and the AI draft, then either sends the
draft as it is or corrects it and sends the corrected reply (prompts/review_v1.txt). The approve is stored like
a person's (Message + Decision with edit_ratio), under the account "AI team member" (role ai_agent), so the
batch shows how many of each model's drafts needed an edit and how big the edits were
(review_stats.ai_review_stats). People's own numbers leave these approves out.

Only batch (test) tickets: the AI team member never answers a real customer. A ticket it cannot review (the
model failed or returned something unusable) goes to a person in the team instead.
"""
from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ValidationError
from sqlmodel import Session, select

from ..db import new_session
from ..llm.base import LLMError, LLMResult, ProviderConfig
from ..llm.factory import get_provider
from ..logging_utils import get_logger, mask_pii
from ..models import Batch, Decision, Message, ModelConfig, Team, Ticket, Triage, utcnow
from .assignment import ai_member, distribute
from .pricing import cost_usd, prices_for_row
from .review_stats import edit_ratio
from .routing import get_settings

log = get_logger("ai_review")

REVIEW_PROMPT_VERSION = "review_v1"
REVIEW_PROMPT = (Path(__file__).resolve().parent.parent / "prompts" / f"{REVIEW_PROMPT_VERSION}.txt").read_text(encoding="utf-8").strip()
REVIEW_SCHEMA = {
    "type": "object",
    "properties": {
        "verdict": {"type": "string", "enum": ["approve", "edit"]},
        "reply": {"type": "string"},
        "reason": {"type": "string"},
    },
    "required": ["verdict", "reply", "reason"],
    "additionalProperties": False,
}
ACTIVE = ("queued", "running")


class ReviewOutput(BaseModel):
    verdict: Literal["approve", "edit"]
    reply: str
    reason: str = ""


def parse_review(text: str) -> ReviewOutput:
    s = (text or "").strip()
    if s.startswith("```"):
        s = re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", s).strip()
    if not s.startswith("{"):
        i, j = s.find("{"), s.rfind("}")
        if i < 0 or j <= i:
            raise ValueError("no JSON object in output")
        s = s[i:j + 1]
    return ReviewOutput.model_validate_json(s)


def review_input(t: Ticket, team_name: str) -> str:
    return json.dumps({
        "message": t.text,
        "category": t.category,
        "priority": t.priority,
        "fields": t.fields or {},
        "flags": list(t.flags or []),
        "team": team_name,
        "draft": t.ai_draft or "",
    }, ensure_ascii=False)


def open_routed(session: Session, batch_id: int) -> list[Ticket]:
    """The batch's routed tickets nobody has answered yet."""
    return list(session.exec(
        select(Ticket).where(Ticket.batch_id == batch_id, Ticket.is_synthetic == True, Ticket.status == "routed")  # noqa: E712
        .order_by(Ticket.id)
    ).all())


def start_review(session: Session, batch: Batch, model: ModelConfig) -> int:
    """Hand the batch's open routed tickets to the AI team member and mark the review queued. The caller commits
    and then runs run_review. On a batch that has not run yet this takes nothing: the pipeline routes its tickets
    to the AI team member as they are triaged, and run_batch starts the review when it is done.
    Returns how many tickets it took."""
    ai = ai_member(session)
    batch.reviewer_model_id, batch.reviewer_model_name = model.id, model.name
    batch.review_status, batch.review_error = "queued", None
    batch.review_done = batch.review_failed = 0
    batch.review_tokens_in = batch.review_tokens_out = 0
    batch.review_cost_usd = None
    batch.review_started_at = batch.review_finished_at = None
    session.add(batch)
    session.flush()
    tickets = open_routed(session, batch.id)
    for t in tickets:
        distribute(session, t, note="Given to the AI team member")
    batch.review_total = sum(1 for t in tickets if t.assignee_id == ai.id)
    session.add(batch)
    return batch.review_total


async def _ask(cfg: ProviderConfig, system: str, user: str, retries: int) -> tuple[ReviewOutput | None, LLMResult | None, str | None]:
    provider = get_provider(cfg)
    error, result = None, None
    for _ in range(1 + max(0, retries)):
        try:
            result = await provider.complete(system, user, REVIEW_SCHEMA)
        except LLMError as e:
            error = f"Model call failed: {e}"
            continue
        except Exception as e:  # unexpected provider bug: count it, keep the run going
            error = f"Model call failed: {type(e).__name__}: {e}"
            continue
        try:
            out = parse_review(result.text)
        except (ValidationError, ValueError) as e:
            error = "Invalid review output: " + str(e).splitlines()[0][:300]
            continue
        if out.verdict == "edit" and not out.reply.strip():
            error = "The review returned an empty reply"
            continue
        return out, result, None
    return None, result, error


def _pass_to_team(s: Session, t: Ticket, ai_id: int) -> None:
    distribute(s, t, allow_ai=False, note="The AI team member could not review it: passed to the team")
    if t.assignee_id == ai_id:  # nobody in the team: the first person who opens it takes it
        t.assignee_id = None
        s.add(t)


def hand_back(ticket_id: int) -> None:
    """A review that crashed: the ticket must not stay with the AI team member."""
    with new_session() as s:
        t = s.get(Ticket, ticket_id)
        ai = ai_member(s)
        if t is not None and t.status == "routed" and t.assignee_id == ai.id:
            _pass_to_team(s, t, ai.id)
        s.commit()


def hand_back_all(batch_id: int) -> None:
    """The review stopped for good: every routed ticket the AI team member still holds goes to a person."""
    with new_session() as s:
        ai = ai_member(s)
        for t in open_routed(s, batch_id):
            if t.assignee_id == ai.id:
                _pass_to_team(s, t, ai.id)
        s.commit()


async def review_ticket(cfg: ProviderConfig, ticket_id: int, retries: int) -> tuple[bool, LLMResult | None, str | None]:
    """Review one ticket and store the outcome. Returns (reviewed, model result, error)."""
    with new_session() as s:
        t = s.get(Ticket, ticket_id)
        ai = ai_member(s)
        if t is None or t.status != "routed" or t.assignee_id != ai.id:
            return False, None, None  # someone else took it meanwhile
        team = s.get(Team, t.team_key) if t.team_key else None
        team_name = team.name if team else (t.team_key or "support")
        system = REVIEW_PROMPT.replace("{team}", team_name)
        user = review_input(t, team_name)
        s.commit()

    out, result, error = await _ask(cfg, system, user, retries)

    with new_session() as s:
        t = s.get(Ticket, ticket_id)
        ai = ai_member(s)
        if t is None or t.status != "routed" or t.assignee_id != ai.id:
            return False, result, None
        if out is None:
            _pass_to_team(s, t, ai.id)
            s.commit()
            return False, result, error
        ai_draft = (t.ai_draft or "").strip()
        reply = ai_draft if out.verdict == "approve" and ai_draft else out.reply.strip()
        ratio = edit_ratio(t.ai_draft, reply)
        tr = s.get(Triage, t.latest_triage_id) if t.latest_triage_id else None
        s.add(Message(ticket_id=t.id, author_type="staff", author_id=ai.id, author_name=ai.full_name, body_md=reply))
        t.draft_md = reply
        t.status = "resolved"
        t.resolved_at = t.updated_at = utcnow()
        s.add(t)
        s.add(Decision(
            ticket_id=t.id, user_id=ai.id, user_name=ai.full_name, user_role="ai_agent", action="approve",
            before={"status": "routed"},
            after={"status": "resolved", "reviewer_model": cfg.name, "verdict": out.verdict},
            draft_edited=reply != ai_draft, edit_ratio=ratio, model_name=tr.model_name if tr else None,
            note=out.reason.strip()[:500],
        ))
        s.commit()
    return True, result, None


async def run_review(batch_id: int) -> None:
    """Review every open routed ticket the AI team member holds in the batch. Never raises.

    After a restart it continues with the tickets it has not answered yet."""
    try:
        await _run(batch_id)
    except Exception as e:  # pragma: no cover - logged and shown on the batch
        log.exception(f"batch {batch_id}: the AI review crashed")
        with new_session() as s:
            b = s.get(Batch, batch_id)
            if b is not None:
                b.review_status, b.review_error, b.review_finished_at = "failed", f"{type(e).__name__}: {e}", utcnow()
                s.add(b)
                s.commit()
        hand_back_all(batch_id)


async def _run(batch_id: int) -> None:
    with new_session() as s:
        b = s.get(Batch, batch_id)
        if b is None or b.reviewer_model_id is None:
            return
        model = s.get(ModelConfig, b.reviewer_model_id)
        if model is None or not model.enabled:
            b.review_status, b.review_finished_at = "failed", utcnow()
            b.review_error = "The reviewer model was removed or disabled: its tickets went to the team members."
            s.add(b)
            s.commit()
            hand_back_all(batch_id)
            return
        cfg = ProviderConfig.from_row(model)
        prices = prices_for_row(model)
        settings = get_settings(s)
        b.review_status = "running"
        b.review_started_at = b.review_started_at or utcnow()
        s.add(b)
        s.commit()
        ai_id = ai_member(s).id
        s.commit()
    sem = asyncio.Semaphore(max(1, int(settings.get("batch_concurrency", 8))))
    retries = int(settings.get("max_retries", 1))
    errors: dict[str, int] = {}

    async def one(tid: int) -> None:
        async with sem:
            try:
                reviewed, result, error = await review_ticket(cfg, tid, retries)
            except Exception as e:  # keep the run going; the ticket goes to a person
                log.exception(mask_pii(f"batch {batch_id}: AI review of ticket {tid} failed"))
                reviewed, result, error = False, None, f"{type(e).__name__}: {e}"
                hand_back(tid)
        if not reviewed and not error:
            return  # someone else took the ticket meanwhile
        with new_session() as s2:  # no await in between: no race between the coroutines
            b2 = s2.get(Batch, batch_id)
            b2.review_done = (b2.review_done or 0) + 1
            if error:
                b2.review_failed = (b2.review_failed or 0) + 1
                errors[error[:160]] = errors.get(error[:160], 0) + 1
            if result is not None:
                b2.review_tokens_in = (b2.review_tokens_in or 0) + (result.tokens_in or 0)
                b2.review_tokens_out = (b2.review_tokens_out or 0) + (result.tokens_out or 0)
            s2.add(b2)
            s2.commit()

    seen: set[int] = set()
    while True:  # again until none are left: an agent may route more of the batch's tickets meanwhile
        with new_session() as s:
            ids = [t.id for t in open_routed(s, batch_id) if t.assignee_id == ai_id and t.id not in seen]
            if ids:
                b = s.get(Batch, batch_id)
                b.review_total = max(b.review_total or 0, (b.review_done or 0) + len(ids))
                s.add(b)
                s.commit()
        if not ids:
            break
        seen.update(ids)
        await asyncio.gather(*(one(t) for t in ids))

    with new_session() as s:
        b = s.get(Batch, batch_id)
        b.review_cost_usd = cost_usd(prices, b.review_tokens_in or 0, b.review_tokens_out or 0)
        b.review_error = "; ".join(f"{n} ticket(s): {m}" for m, n in sorted(errors.items(), key=lambda x: -x[1])[:3]) or None
        b.review_status = "failed" if b.review_done and b.review_failed == b.review_done else "completed"
        b.review_finished_at = utcnow()
        s.add(b)
        s.commit()
        log.info(f"batch {batch_id}: AI review {b.review_status}, {b.review_done} reviewed, {b.review_failed} failed")


async def resume_reviews() -> None:
    """After a restart (and after the interrupted batches continued): finish the reviews still pending."""
    with new_session() as s:
        ids = list(s.exec(
            select(Batch.id).where(Batch.status.not_in(ACTIVE), Batch.review_status.in_(ACTIVE)).order_by(Batch.id)
        ).all())
    for bid in ids:
        await run_review(bid)
