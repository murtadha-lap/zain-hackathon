"""Live updates: tell the open browsers that data changed, so no page needs a refresh button.

Every database commit is watched (the session events at the end of this file). The tables a commit wrote
become topics, and each browser holds one Server-Sent Events stream (GET /api/events) that receives them.
The browser then reloads the lists and the tickets that show this data. Only topic names and ticket ids
travel on the stream, never ticket content: what a person may see is still decided by the normal endpoints.

In memory, like the login limiter: one backend process serves the app.
"""
from __future__ import annotations

import asyncio
import json
import signal
import threading
from collections.abc import AsyncIterator

from sqlalchemy import event, inspect
from sqlalchemy.orm import Session

from ..logging_utils import get_logger

log = get_logger("live")

# table -> topic. auth_sessions and telegram_chats change nothing a page shows.
TOPIC_OF = {
    "tickets": "tickets",
    "triages": "tickets",
    "messages": "tickets",
    "decisions": "tickets",
    "batches": "batches",
    "users": "users",
    "teams": "teams",
    "routing_rules": "routing",
    "model_configs": "models",
    "settings": "settings",
}
# Columns that are bookkeeping, not something a page shows: a wrong password must not make every browser reload.
QUIET_COLUMNS = {"users": {"failed_logins", "locked_until"}}
MAX_TICKET_IDS = 200  # a commit that touched more tickets says "all of them" instead of listing them

HEARTBEAT_S = 15.0  # a "ping" this often: the browser knows the stream is alive, a proxy keeps it open
MIN_GAP_S = 2.0  # a burst of commits (a running batch) reaches a browser as one event per this many seconds
STREAM_LIFETIME_S = 600.0  # then the stream ends and the browser reconnects, which checks its session again
RETRY_MS = 2000  # how long the browser waits before it reconnects


class Changes:
    """What one or more commits changed."""

    __slots__ = ("topics", "ticket_ids", "all_tickets")

    def __init__(self) -> None:
        self.topics: set[str] = set()
        self.ticket_ids: set[int] = set()
        self.all_tickets = False

    def __bool__(self) -> bool:
        return bool(self.topics)

    def add_row(self, obj: object) -> None:
        table = getattr(obj, "__tablename__", None)
        topic = TOPIC_OF.get(table)
        if topic is None:
            return
        if table == "settings" and str(getattr(obj, "key", "")).startswith("telegram"):
            topic = "telegram"  # the bot's config and its polling offset, not the pipeline settings
        self.topics.add(topic)
        if topic == "tickets":
            ticket_id = getattr(obj, "id" if table == "tickets" else "ticket_id", None)
            if ticket_id is None:
                self.all_tickets = True
            else:
                self.ticket_ids.add(int(ticket_id))

    def add_table(self, table: str) -> None:
        """An UPDATE or DELETE statement: the rows it touched are not known."""
        topic = TOPIC_OF.get(table)
        if topic is None:
            return
        self.topics.add(topic)
        if topic == "tickets":
            self.all_tickets = True

    def merge(self, other: Changes) -> None:
        self.topics |= other.topics
        self.ticket_ids |= other.ticket_ids
        self.all_tickets = self.all_tickets or other.all_tickets

    def payload(self) -> dict:
        """{"topics": [...], "tickets": [ids]}; "tickets" is null when every open ticket should reload."""
        out: dict = {"topics": sorted(self.topics)}
        if "tickets" in self.topics:
            too_many = self.all_tickets or len(self.ticket_ids) > MAX_TICKET_IDS
            out["tickets"] = None if too_many else sorted(self.ticket_ids)
        return out


class _Subscriber:
    """One open stream. `pending` and `wake` are only touched on the loop that serves it."""

    __slots__ = ("loop", "pending", "wake", "closing")

    def __init__(self) -> None:
        self.loop = asyncio.get_running_loop()
        self.pending = Changes()
        self.wake = asyncio.Event()
        self.closing = False

    def push(self, changes: Changes) -> None:
        self.pending.merge(changes)
        self.wake.set()

    def close(self) -> None:
        self.closing = True
        self.wake.set()


class LiveHub:
    """Fan-out from the code that commits (any thread) to the open streams (the event loop)."""

    def __init__(self) -> None:
        self._subscribers: set[_Subscriber] = set()
        self._lock = threading.Lock()

    @property
    def subscribers(self) -> int:
        return len(self._subscribers)

    def subscribe(self) -> _Subscriber:
        sub = _Subscriber()
        with self._lock:
            self._subscribers.add(sub)
        return sub

    def unsubscribe(self, sub: _Subscriber) -> None:
        with self._lock:
            self._subscribers.discard(sub)

    def publish(self, changes: Changes) -> None:
        """Thread-safe: request handlers commit in worker threads, the background jobs on the loop."""
        self._each(lambda sub: sub.push(changes))

    def close(self) -> None:
        """End every stream (the server is stopping). Safe to call from a signal handler."""
        self._each(lambda sub: sub.close())

    def _each(self, fn) -> None:
        if not self._subscribers:
            return
        with self._lock:
            subs = tuple(self._subscribers)
        for sub in subs:
            try:
                sub.loop.call_soon_threadsafe(fn, sub)
            except RuntimeError:  # its loop is closed: that stream is gone
                self.unsubscribe(sub)


hub = LiveHub()


def _event(name: str, data: dict | None = None) -> str:
    return f"event: {name}\ndata: {json.dumps(data or {}, separators=(',', ':'))}\n\n"


async def stream(lifetime_s: float | None = None) -> AsyncIterator[str]:
    """The body of one event stream: "ready", then "change" events and a "ping" while nothing happens."""
    loop = asyncio.get_running_loop()
    sub = hub.subscribe()
    try:
        yield f"retry: {RETRY_MS}\n\n" + _event("ready")
        deadline = loop.time() + (STREAM_LIFETIME_S if lifetime_s is None else lifetime_s)
        last_sent = 0.0
        while not sub.closing:
            remaining = deadline - loop.time()
            if remaining <= 0:
                return
            try:
                await asyncio.wait_for(sub.wake.wait(), timeout=min(HEARTBEAT_S, remaining))
            except asyncio.TimeoutError:
                if loop.time() < deadline:
                    yield _event("ping")
                continue
            if sub.closing:
                return
            wait = MIN_GAP_S - (loop.time() - last_sent)
            if wait > 0:  # collect what else commits in the meantime
                await asyncio.sleep(wait)
            changes, sub.pending = sub.pending, Changes()
            sub.wake.clear()
            last_sent = loop.time()
            if changes:
                yield _event("change", changes.payload())
    finally:
        hub.unsubscribe(sub)


def close_streams_on_exit() -> None:
    """Make Ctrl+C / SIGTERM end the open streams first.

    uvicorn waits for open connections before it stops, and an event stream never ends by itself:
    without this a browser tab that is still open would hold a restart until its stream's lifetime is over.
    uvicorn's own handler runs right after ours. Call it from the lifespan (uvicorn's handlers are installed then).
    """
    if threading.current_thread() is not threading.main_thread():
        return  # signal handlers can only be set from the main thread (the test client runs the app in another)
    for name in ("SIGINT", "SIGTERM", "SIGBREAK"):
        sig = getattr(signal, name, None)
        if sig is None:
            continue
        previous = signal.getsignal(sig)
        if not callable(previous):
            continue  # default or ignored: leave the behaviour as it is

        def handler(signum, frame, previous=previous):
            hub.close()
            previous(signum, frame)

        signal.signal(sig, handler)


# --------------------------------------------------------------------------- what a commit changed

_INFO_KEY = "live_changes"


def _pending(session: Session) -> Changes:
    changes = session.info.get(_INFO_KEY)
    if changes is None:
        changes = session.info[_INFO_KEY] = Changes()
    return changes


def _only_quiet_columns(obj: object) -> bool:
    quiet = QUIET_COLUMNS.get(getattr(obj, "__tablename__", ""))
    if not quiet:
        return False
    changed = {attr.key for attr in inspect(obj).attrs if attr.history.has_changes()}
    return bool(changed) and changed <= quiet


@event.listens_for(Session, "after_flush")
def _collect_rows(session: Session, _flush_context) -> None:
    try:
        changes = _pending(session)
        for obj in session.new:
            changes.add_row(obj)
        for obj in session.deleted:
            changes.add_row(obj)
        for obj in session.dirty:
            if session.is_modified(obj) and not _only_quiet_columns(obj):
                changes.add_row(obj)
    except Exception:  # a notification must never break a commit
        log.exception("live: could not record a flush")


@event.listens_for(Session, "do_orm_execute")
def _collect_statements(state) -> None:
    """session.exec(update(...)) and delete(...) write rows without loading them."""
    try:
        if not (state.is_update or state.is_delete or state.is_insert):
            return
        mapper = state.bind_mapper
        if mapper is not None:
            _pending(state.session).add_table(mapper.local_table.name)
    except Exception:
        log.exception("live: could not record a statement")


@event.listens_for(Session, "after_commit")
def _publish(session: Session) -> None:
    changes = session.info.pop(_INFO_KEY, None)
    if changes:
        hub.publish(changes)


@event.listens_for(Session, "after_rollback")
def _discard(session: Session) -> None:
    session.info.pop(_INFO_KEY, None)
