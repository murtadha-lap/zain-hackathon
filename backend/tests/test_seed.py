"""What the seed puts in an empty database, per environment."""
import json

import pytest
from fastapi.testclient import TestClient
from sqlmodel import select

from app.config import get_config
from app.db import drop_db, init_db, new_session
from app.main import app
from app.models import ModelConfig, RoutingRule, Setting, Team, TelegramChat, Ticket, User
from app.seed import DEMO_TICKETS, DEMO_TICKETS_FILE, credentials_report, load_demo_rows, seed_all
from app.services.routing import DEFAULT_SYSTEM_PROMPT

DEFAULT_EMAILS = {"admin@zain.local", "agent@zain.local", "transfers@zain.local"}
DEV_PASSWORDS = {"admin@zain.local": "Admin123!", "agent@zain.local": "Agent123!", "transfers@zain.local": "Team123!"}


@pytest.fixture()
def empty_db():
    drop_db()
    init_db()
    yield


@pytest.fixture()
def production(monkeypatch):
    cfg = get_config()
    monkeypatch.setattr(cfg, "app_env", "production")
    monkeypatch.setattr(cfg, "seed_models", False)
    return cfg


def _staff(session) -> list[User]:
    return list(session.exec(select(User).where(User.role != "customer")).all())


def _login(email: str, password: str) -> int:
    with TestClient(app) as c:
        return c.post("/api/auth/login", json={"email": email, "password": password}).status_code


def test_the_locked_test_split_is_bundled_and_a_changed_file_is_refused(monkeypatch):
    from app.services import dataset

    rows = dataset.load_test_split()
    assert len(rows) == 200 and len({r.external_id for r in rows}) == 200 and all(r.gold for r in rows)
    # the example tickets come from the train split: none of them is a test ticket
    assert not {r.external_id for r in rows} & {r["id"] for r in load_demo_rows()}
    # the same bytes with Windows line endings are the same split; any other content is refused
    data = dataset.TEST_SPLIT_FILE.read_bytes()
    assert dataset.test_split_sha256(data.replace(b"\n", b"\r\n")) == dataset.TEST_SPLIT_SHA256
    monkeypatch.setattr(dataset, "TEST_SPLIT_SHA256", "0" * 64)
    with pytest.raises(dataset.DatasetError, match="not the locked test split"):
        dataset.load_test_split()


def test_bundled_example_tickets_are_well_formed():
    lines = [line for line in DEMO_TICKETS_FILE.read_text(encoding="utf-8").splitlines() if line.strip()]
    rows = [json.loads(line) for line in lines]
    assert len(rows) == DEMO_TICKETS == 200 and len(load_demo_rows()) == 200
    assert len({r["id"] for r in rows}) == 200 and len({r["text"] for r in rows}) == 200
    for r in rows:
        assert set(r) == {"id", "text", "created_at"}
        assert 5 <= len(r["text"]) <= 4000 and len(r["id"]) <= 64


def test_production_seed_is_three_users_departments_prompt_and_200_tickets(empty_db, production):
    created, imported = seed_all(demo=True)
    assert imported == 200
    with new_session() as s:
        staff = _staff(s)
        assert {u.email for u in staff} == DEFAULT_EMAILS
        assert {u.email: (u.role, u.team_key) for u in staff} == {
            "admin@zain.local": ("admin", None),
            "agent@zain.local": ("agent", None),
            "transfers@zain.local": ("team_member", "transfers"),
        }
        assert all(u.password_hash.startswith("$2b$") and u.is_active for u in staff)

        # the departments and how categories reach them
        assert len(s.exec(select(Team)).all()) == 7 and len(s.exec(select(RoutingRule)).all()) == 9

        tickets = s.exec(select(Ticket)).all()
        assert len(tickets) == 200
        assert {(t.status, t.channel, t.is_synthetic) for t in tickets} == {("new", "telegram", False)}
        assert all(t.customer_id and t.external_id and t.category is None for t in tickets)

        # the prompt is stored; models, the Telegram bot token and every other setting are left to the admin
        settings = {row.key: row.value for row in s.exec(select(Setting)).all()}
        assert set(settings) == {"system_prompt", "prompt_version"}
        assert settings["system_prompt"] == DEFAULT_SYSTEM_PROMPT and "{created_at}" in settings["system_prompt"]
        assert s.exec(select(ModelConfig)).all() == []
        assert s.exec(select(TelegramChat)).all() == []


def test_production_passwords_are_random_and_shown_once(empty_db, production):
    created, _ = seed_all(demo=True)
    assert {u.email for u in created} == DEFAULT_EMAILS and all(u.origin == "generated" for u in created)
    passwords = {u.email: u.password for u in created}
    assert len(set(passwords.values())) == 3 and all(len(p) >= 16 for p in passwords.values())
    report = credentials_report(created)
    assert all(p in report for p in passwords.values()) and "shown only now" in report
    for email, dev_password in DEV_PASSWORDS.items():
        assert _login(email, dev_password) == 401, "a published development password works in production"
        assert _login(email, passwords[email]) == 200

    # running the seed again changes nothing and reveals nothing
    again, imported = seed_all(demo=True)
    assert again == [] and imported == 0 and credentials_report(again) == ""
    with new_session() as s:
        assert len(_staff(s)) == 3 and len(s.exec(select(Ticket)).all()) == 200
    assert _login("admin@zain.local", passwords["admin@zain.local"]) == 200


def test_passwords_from_the_environment_are_used_and_not_printed(empty_db, production, monkeypatch):
    monkeypatch.setattr(production, "seed_admin_password", "Chosen-admin-pass-1")
    created, _ = seed_all()
    by_email = {u.email: u for u in created}
    assert by_email["admin@zain.local"].origin == "env" and by_email["agent@zain.local"].origin == "generated"
    report = credentials_report(created)
    assert "Chosen-admin-pass-1" not in report and by_email["agent@zain.local"].password in report
    assert _login("admin@zain.local", "Chosen-admin-pass-1") == 200


def test_development_seed_keeps_the_demo_accounts_and_sample_models(empty_db):
    created, imported = seed_all()
    assert imported == 0 and len(created) == 10 and all(u.origin == "default" for u in created)
    with new_session() as s:
        assert len(_staff(s)) == 10 and len(s.exec(select(ModelConfig)).all()) == 3
        assert s.exec(select(Ticket)).all() == []
        assert {row.key for row in s.exec(select(Setting)).all()} == {"system_prompt", "prompt_version"}
    for email, password in DEV_PASSWORDS.items():
        assert _login(email, password) == 200


def test_seed_demo_runs_at_startup_when_asked(empty_db, production, monkeypatch, capsys):
    monkeypatch.setattr(production, "seed_demo", True)
    with TestClient(app) as c:
        assert c.get("/api/health").json()["status"] == "ok"
        out = capsys.readouterr().out
        assert "Seed users created" in out and "admin@zain.local" in out
        with new_session() as s:
            assert len(s.exec(select(Ticket)).all()) == 200 and len(_staff(s)) == 3
    # a restart finds everything in place
    with TestClient(app):
        assert "Seed users created" not in capsys.readouterr().out
        with new_session() as s:
            assert len(s.exec(select(Ticket)).all()) == 200 and len(_staff(s)) == 3


def test_startup_without_seed_demo_creates_no_users_or_tickets(empty_db, production):
    with TestClient(app):
        with new_session() as s:
            assert s.exec(select(User)).all() == [] and s.exec(select(Ticket)).all() == []
            assert len(s.exec(select(Team)).all()) == 7  # the departments are always there
