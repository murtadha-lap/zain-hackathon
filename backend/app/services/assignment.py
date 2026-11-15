"""Who works on a ticket, and the lock that keeps everyone else out.

- A routed ticket is given to one member of its team straight away: the active member with the fewest open
  tickets (ties: the lower user id). Nobody has to pick it up.
- An open ticket belongs to its assignee. Nobody else can open or change it until it is finished or released.
- A ticket without an assignee (an escalated ticket, or a team with no members yet) is taken by the first
  person who opens it. Taking it is one UPDATE ... WHERE assignee_id IS NULL, so two people who open it at the
  same moment cannot both get it.
- A batch with an AI team member (services/ai_review.py) sends its routed tickets to that member instead.
"""
from __future__ import annotations

import secrets

from sqlalchemy import func, update
from sqlmodel import Session, select

from ..models import Batch, Decision, Ticket, User
from ..security import hash_password

DONE_STATUSES = ("resolved", "closed")
AI_MEMBER_EMAIL = "ai-team-member@system.local"
AI_MEMBER_NAME = "AI team member"


def is_open(t: Ticket) -> bool:
    return t.status not in DONE_STATUSES


def held_by_other(t: Ticket, user: User) -> bool:
    """The ticket is open and someone else holds it."""
    return is_open(t) and t.assignee_id is not None and t.assignee_id != user.id


def holder_name(session: Session, t: Ticket) -> str:
    u = session.get(User, t.assignee_id) if t.assignee_id else None
    return u.full_name if u and u.full_name else "someone else"


def ai_member(session: Session) -> User:
    """The account the AI team member works under. Its role is not a staff role, so it can never sign in."""
    user = session.exec(select(User).where(User.email == AI_MEMBER_EMAIL)).first()
    if user is None:
        user = User(email=AI_MEMBER_EMAIL, full_name=AI_MEMBER_NAME, role="ai_agent",
                    password_hash=hash_password(secrets.token_urlsafe(32)))
        session.add(user)
        session.flush()
    return user


def _log(session: Session, t: Ticket, before: int | None, after: int | None, note: str) -> None:
    names = {u.id: u.full_name for u in session.exec(select(User).where(User.id.in_([i for i in (before, after) if i]))).all()}
    session.add(Decision(
        ticket_id=t.id, user_id=None, user_name="system", action="assign",
        before={"assignee_id": before, "assignee_name": names.get(before)},
        after={"assignee_id": after, "assignee_name": names.get(after)}, note=note,
    ))


def team_members(session: Session, team_key: str | None) -> list[User]:
    if not team_key:
        return []
    return list(session.exec(
        select(User).where(User.role == "team_member", User.team_key == team_key, User.is_active == True)  # noqa: E712
        .order_by(User.id)
    ).all())


def pick_member(session: Session, team_key: str | None, exclude: set[int] | frozenset[int] = frozenset()) -> int | None:
    """The team member with the fewest open tickets, or None when the team has nobody (else)."""
    members = [u.id for u in team_members(session, team_key) if u.id not in exclude]
    if not members:
        return None
    load = dict(session.exec(
        select(Ticket.assignee_id, func.count(Ticket.id))
        .where(Ticket.assignee_id.in_(members), Ticket.status.not_in(DONE_STATUSES))
        .group_by(Ticket.assignee_id)
    ).all())
    return min(members, key=lambda uid: (load.get(uid, 0), uid))


def _ai_reviews(session: Session, t: Ticket) -> bool:
    """The ticket's batch has an AI team member that has not finished yet."""
    if not (t.is_synthetic and t.batch_id):
        return False
    b = session.get(Batch, t.batch_id)
    return b is not None and b.reviewer_model_id is not None and b.review_status in ("queued", "running")


def distribute(session: Session, t: Ticket, exclude: set[int] | frozenset[int] = frozenset(), allow_ai: bool = True,
               note: str = "Distributed to the team") -> None:
    """Give a routed ticket to someone in its team. Keeps the current assignee when they are still a member."""
    if t.status != "routed":
        return
    before = t.assignee_id
    target: int | None
    if allow_ai and _ai_reviews(session, t):
        target = ai_member(session).id
    else:
        current = session.get(User, before) if before else None
        keep = (current is not None and current.id not in exclude and current.is_active
                and current.role == "team_member" and current.team_key == t.team_key)
        target = before if keep else pick_member(session, t.team_key, exclude)
    if target != before:
        t.assignee_id = target
        session.add(t)
        session.flush()  # the next pick in this session counts this ticket
        _log(session, t, before, target, note)


def distribute_unassigned(session: Session, team_key: str | None = None) -> int:
    """Hand out routed tickets nobody holds (e.g. routed while the team had no members). Returns how many."""
    stmt = select(Ticket).where(Ticket.status == "routed", Ticket.assignee_id.is_(None)).order_by(Ticket.id)
    if team_key:
        stmt = stmt.where(Ticket.team_key == team_key)
    n = 0
    for t in session.exec(stmt).all():
        distribute(session, t)
        n += t.assignee_id is not None
    return n


def release_user(session: Session, user_id: int) -> None:
    """The person left the team, changed role or was deactivated: pass their open tickets on."""
    for t in session.exec(select(Ticket).where(Ticket.assignee_id == user_id, Ticket.status.not_in(DONE_STATUSES))).all():
        if t.status == "routed":
            distribute(session, t, exclude={user_id}, note="Passed on: the previous assignee left the team")
            if t.assignee_id == user_id:  # nobody else in the team
                t.assignee_id = None
                session.add(t)
        else:
            t.assignee_id = None
            session.add(t)
            _log(session, t, user_id, None, "Released: the assignee left")


def claim(session: Session, t: Ticket, user: User) -> bool:
    """Take an unassigned ticket. True when the user holds it afterwards."""
    if t.assignee_id == user.id:
        return True
    if t.assignee_id is not None:
        return False
    res = session.exec(update(Ticket).where(Ticket.id == t.id, Ticket.assignee_id.is_(None)).values(assignee_id=user.id))
    session.refresh(t)
    return res.rowcount == 1 or t.assignee_id == user.id
