"""Live updates: what a commit reports, and the event stream the browsers listen to."""
import json
import threading

import pytest
from sqlmodel import select, update

from app.db import new_session
from app.models import AuthSession, Decision, Setting, Ticket, User, utcnow
from app.services import live
from app.services.live import Changes

ADMIN = ("admin@zain.local", "Admin123!")


@pytest.fixture()
def published(db, monkeypatch):
    """Every Changes a commit hands to the hub, as its payload."""
    seen: list[dict] = []
    monkeypatch.setattr(live.hub, "publish", lambda changes: seen.append(changes.payload()))
    return seen


def _ticket(text: str = "ما وصل التحويل") -> int:
    with new_session() as s:
        t = Ticket(text=text)
        s.add(t)
        s.commit()
        return t.id


def test_a_commit_reports_the_ticket_it_wrote(published):
    tid = _ticket()
    assert published == [{"topics": ["tickets"], "tickets": [tid]}]

    published.clear()
    with new_session() as s:
        t = s.get(Ticket, tid)
        t.status = "escalated"
        s.add(t)
        s.add(Decision(ticket_id=tid, action="escalate"))  # a row of another table that belongs to the ticket
        s.commit()
    assert published == [{"topics": ["tickets"], "tickets": [tid]}]


def test_reading_or_rolling_back_reports_nothing(published):
    tid = _ticket()
    published.clear()
    with new_session() as s:
        t = s.get(Ticket, tid)
        s.add(t)  # loaded and added again, nothing changed
        s.commit()
    with new_session() as s:
        s.add(Ticket(text="never stored"))
        s.flush()
        s.rollback()
        s.commit()
    assert published == []


def test_tables_no_page_shows_report_nothing(published):
    with new_session() as s:
        user = s.exec(select(User)).first()
        s.add(AuthSession(id="live-test", user_id=user.id, expires_at=utcnow()))
        s.commit()
    assert published == []


def test_a_wrong_password_reloads_nothing(client, published):
    assert client.post("/api/auth/login", json={"email": ADMIN[0], "password": "wrong"}).status_code == 401
    with new_session() as s:
        assert s.exec(select(User).where(User.email == ADMIN[0])).one().failed_logins == 1  # it was counted
    assert client.post("/api/auth/login", json={"email": ADMIN[0], "password": ADMIN[1]}).status_code == 200
    assert published == []


def test_an_update_statement_reloads_every_open_ticket(published):
    tid = _ticket()
    published.clear()
    with new_session() as s:
        s.exec(update(Ticket).where(Ticket.id == tid).values(assignee_id=1))
        s.commit()
    assert published == [{"topics": ["tickets"], "tickets": None}]


def test_topics_by_table(published):
    with new_session() as s:
        s.add(Setting(key="telegram_offset", value=7))  # the bot's bookkeeping is not a pipeline setting
        s.commit()
        s.add(Setting(key="live_test_setting", value=1))
        user = s.exec(select(User)).first()
        user.full_name = "Renamed"
        s.add(user)
        s.commit()
    assert published == [{"topics": ["telegram"]}, {"topics": ["settings", "users"]}]


def test_many_tickets_are_not_listed():
    changes = Changes()
    for i in range(live.MAX_TICKET_IDS + 1):
        changes.add_row(Ticket(id=i + 1, text="x"))
    assert changes.payload() == {"topics": ["tickets"], "tickets": None}


def _events(body: str) -> list[tuple[str, dict]]:
    out = []
    for block in body.split("\n\n"):
        fields = dict(line.split(": ", 1) for line in block.splitlines() if ": " in line)
        if "event" in fields:
            out.append((fields["event"], json.loads(fields["data"])))
    return out


def test_the_stream_needs_a_session(client):
    assert client.get("/api/events").status_code == 401


def test_the_stream_tells_the_browser_about_a_commit(client, monkeypatch):
    monkeypatch.setattr(live, "STREAM_LIFETIME_S", 2.0)  # the test client reads the stream until it ends
    monkeypatch.setattr(live, "MIN_GAP_S", 0.5)
    assert client.post("/api/auth/login", json={"email": ADMIN[0], "password": ADMIN[1]}).status_code == 200

    created: list[int] = []

    def commit_when_someone_listens():
        for _ in range(200):
            if live.hub.subscribers:
                created.extend(_ticket(text) for text in ("one", "two", "three"))
                return
            threading.Event().wait(0.01)

    writer = threading.Thread(target=commit_when_someone_listens)
    writer.start()
    r = client.get("/api/events")
    writer.join()

    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/event-stream")
    assert "no-transform" in r.headers["cache-control"]
    assert r.text.startswith(f"retry: {live.RETRY_MS}\n\n")
    assert len(created) == 3
    ready, *changes = _events(r.text)
    assert ready == ("ready", {})
    assert all(name == "change" and data["topics"] == ["tickets"] for name, data in changes)
    assert sorted(i for _, data in changes for i in data["tickets"]) == created
    assert len(changes) <= 2  # the first commit is sent at once, the rest of the burst together
    assert live.hub.subscribers == 0  # the stream ended: nothing is left listening


def test_closing_the_hub_ends_the_streams(client, monkeypatch):
    monkeypatch.setattr(live, "STREAM_LIFETIME_S", 30)
    assert client.post("/api/auth/login", json={"email": ADMIN[0], "password": ADMIN[1]}).status_code == 200

    def stop_when_someone_listens():
        for _ in range(200):
            if live.hub.subscribers:
                live.hub.close()  # what Ctrl+C / SIGTERM does
                return
            threading.Event().wait(0.01)

    stopper = threading.Thread(target=stop_when_someone_listens)
    stopper.start()
    r = client.get("/api/events")
    stopper.join()
    assert _events(r.text) == [("ready", {})]
