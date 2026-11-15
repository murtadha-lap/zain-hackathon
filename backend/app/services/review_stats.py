"""How much people change the AI's work, the numbers used to compare models.

- edit size of a reply: 0 = the AI draft was sent as is, 1 = rewritten from scratch (difflib, whitespace-normalised)
- label fixes: approved tickets whose category / priority / fields a person corrected
- handling time: from AI triage to the approved reply

Every approve and relabel decision stores the name of the model whose triage was current at that moment,
so the numbers stay with the model that wrote the draft even after a later re-triage.

Replies the AI team member approved (services/ai_review.py, user_role ai_agent) are counted apart: people's
numbers leave them out, and ai_review_stats reports how many drafts the AI team member had to edit.
"""
from __future__ import annotations

import statistics
from collections import defaultdict
from difflib import SequenceMatcher

from sqlmodel import Session, select

from ..models import Decision, Ticket, Triage
from .pipeline import as_utc

DONE_STATUSES = ("resolved", "closed")
AI_ROLE = "ai_agent"
# Edit size buckets for the AI team member's edits: a word or two / part of the reply / most of it rewritten.
SMALL_EDIT, LARGE_EDIT = 0.15, 0.5


def in_batch(batch_id: int):
    """SQL condition for the tickets a batch created. Real tickets that an older batch re-triaged also carry
    its batch_id, but they stay real customer tickets."""
    return (Ticket.batch_id == batch_id) & (Ticket.is_synthetic == True)  # noqa: E712


def edit_ratio(ai_draft: str | None, sent: str | None) -> float:
    a, b = " ".join((ai_draft or "").split()), " ".join((sent or "").split())
    if a == b:
        return 0.0
    if not a:
        return 1.0  # no AI draft: the reply was written from scratch
    return round(1 - SequenceMatcher(None, a, b, autojunk=False).ratio(), 4)


def entered_at(t: Ticket):
    """When the ticket entered this system: arrival for a real customer; for a batch ticket the moment the batch
    triaged it (its created_at is the dataset row's own date, kept so relative dates in the text resolve)."""
    return as_utc(t.triaged_at or t.created_at) if t.is_synthetic else as_utc(t.created_at)


def handle_seconds(t: Ticket) -> float | None:
    """Entered → approved reply, for resolved tickets. Impossible (negative) spans from imported data are skipped."""
    if t.status != "resolved" or not t.resolved_at:
        return None
    start = entered_at(t)
    if start is None:
        return None
    span = (as_utc(t.resolved_at) - start).total_seconds()
    return span if span >= 0 else None


def _decisions(session: Session, ids: list[int]) -> tuple[dict[int, Decision], set[int], dict[int, Decision]]:
    """Latest approve per ticket by a person, the tickets whose labels a person changed, and the latest approve
    per ticket by the AI team member."""
    last_approve: dict[int, Decision] = {}
    relabeled: set[int] = set()
    ai_approve: dict[int, Decision] = {}
    if not ids:
        return last_approve, relabeled, ai_approve
    rows = session.exec(
        select(Decision).where(Decision.ticket_id.in_(ids), Decision.action.in_(["approve", "relabel"])).order_by(Decision.id)
    ).all()
    for d in rows:
        if d.action == "approve":
            if d.user_role == AI_ROLE:
                ai_approve[d.ticket_id] = d
                last_approve.pop(d.ticket_id, None)
            else:
                last_approve[d.ticket_id] = d
                ai_approve.pop(d.ticket_id, None)
        elif d.after:  # a relabel with only a note changes nothing
            relabeled.add(d.ticket_id)
    return last_approve, relabeled, ai_approve


def _unedited(d: Decision) -> bool:
    return d.edit_ratio == 0 if d.edit_ratio is not None else d.draft_edited is False


def _summary(approves: list[Decision], relabeled_n: int) -> dict:
    replies = len(approves)
    ratios = [d.edit_ratio for d in approves if d.edit_ratio is not None]
    return {
        "replies": replies,
        "unedited_rate": round(sum(_unedited(d) for d in approves) / replies, 4) if replies else None,
        "avg_edit_ratio": round(statistics.fmean(ratios), 4) if ratios else None,
        "relabel_rate": round(relabeled_n / replies, 4) if replies else None,
    }


def human_stats(session: Session, tickets: list[Ticket]) -> dict:
    """Review progress and edit numbers for a set of tickets (a batch, live data, everything). Handled counts
    every finished ticket; the edit numbers and handling time are people's only."""
    ids = [t.id for t in tickets]
    last_approve, relabeled, ai_approve = _decisions(session, ids)
    handled = sum(1 for t in tickets if t.status in DONE_STATUSES)
    times = [d for t in tickets if t.id not in ai_approve and (d := handle_seconds(t)) is not None]
    return {
        "tickets": len(tickets),
        "handled": handled,
        "open": len(tickets) - handled,
        **_summary(list(last_approve.values()), len(relabeled & set(last_approve))),
        "median_handle_s": round(statistics.median(times), 1) if times else None,
    }


def model_comparison(session: Session, tickets: list[Ticket]) -> list[dict]:
    """One row per model: what it triaged, and how much people had to change its work."""
    ids = [t.id for t in tickets]
    latest_ids = [t.latest_triage_id for t in tickets if t.latest_triage_id]
    latest = {tr.id: tr for tr in session.exec(select(Triage).where(Triage.id.in_(latest_ids))).all()} if latest_ids else {}
    by_ticket = {t.id: t for t in tickets}
    last_approve, relabeled, ai_approve = _decisions(session, ids)

    rows: dict[str, dict] = defaultdict(
        lambda: {"tickets": 0, "escalated": 0, "confs": [], "approves": [], "relabeled": 0, "ai": []})
    for t in tickets:
        tr = latest.get(t.latest_triage_id)
        if tr is None:
            continue
        r = rows[tr.model_name or "unknown"]
        r["tickets"] += 1
        r["escalated"] += tr.decision == "escalated"
        if tr.confidence is not None:
            r["confs"].append(tr.confidence)
    def credited(tid: int, d: Decision) -> str:
        if d.model_name:
            return d.model_name
        tr = latest.get(by_ticket[tid].latest_triage_id)  # decisions made before the model was recorded
        return tr.model_name if tr else "unknown"

    for tid, d in last_approve.items():
        r = rows[credited(tid, d)]
        r["approves"].append(d)
        r["relabeled"] += tid in relabeled
    for tid, d in ai_approve.items():
        rows[credited(tid, d)]["ai"].append(d)

    out = []
    for name, r in rows.items():
        out.append({
            "model_name": name,
            "tickets": r["tickets"],
            "escalation_rate": round(r["escalated"] / r["tickets"], 4) if r["tickets"] else None,
            "avg_confidence": round(statistics.fmean(r["confs"]), 4) if r["confs"] else None,
            **_summary(r["approves"], r["relabeled"]),
            **{f"ai_{k}": v for k, v in _ai_summary(r["ai"]).items() if k in ("reviewed", "edited", "edit_rate", "avg_edit_ratio")},
        })
    # least editing first; models nobody has reviewed yet go last
    return sorted(out, key=lambda x: (x["avg_edit_ratio"] is None, x["avg_edit_ratio"] or 0, -x["replies"]))


def _ai_summary(approves: list[Decision]) -> dict:
    n = len(approves)
    ratios = [d.edit_ratio or 0.0 for d in approves]
    edited = [r for r in ratios if r > 0]
    return {
        "reviewed": n,
        "sent_as_is": n - len(edited),
        "edited": len(edited),
        "edit_rate": round(len(edited) / n, 4) if n else None,
        "avg_edit_ratio": round(statistics.fmean(ratios), 4) if ratios else None,
        "avg_edit_ratio_edited": round(statistics.fmean(edited), 4) if edited else None,
        "small_edits": sum(1 for r in edited if r < SMALL_EDIT),
        "medium_edits": sum(1 for r in edited if SMALL_EDIT <= r < LARGE_EDIT),
        "large_edits": sum(1 for r in edited if r >= LARGE_EDIT),
    }


def ai_review_stats(session: Session, tickets: list[Ticket]) -> dict:
    """How many drafts the AI team member sent as they were and how many it had to edit (and how much)."""
    _, _, ai_approve = _decisions(session, [t.id for t in tickets])
    return _ai_summary(list(ai_approve.values()))
