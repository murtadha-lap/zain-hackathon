"""Seed data. Idempotent: every step only adds what is missing.

    python -m app.seed            # teams, routing, the triage prompt, staff users (+ sample models in development)
    python -m app.seed --reset    # drop all tables first
    python -m app.seed --demo     # + 200 example Telegram tickets, waiting for AI triage

What is seeded depends on APP_ENV:

    development   the 3 default users plus one more agent and a member for every team, and three sample
                  model rows (two local vLLM models, prompt only, and a disabled Claude row)
    production    the 3 default users only. No model rows, no Telegram bot token and no other settings:
                  an admin adds those in the app. Only the triage prompt is stored.

The server runs the same seed at startup: the base always, the demo part when SEED_DEMO=true.
"""
from __future__ import annotations

import argparse
import json
import secrets
import sys
from dataclasses import dataclass
from pathlib import Path

from sqlmodel import Session, select

from .config import get_config
from .db import drop_db, init_db, new_session
from .models import ModelConfig, RoutingRule, Team, Ticket, User, utcnow
from .security import hash_password
from .services.routing import SEED_ROUTING, SEED_TEAMS, ensure_prompt_settings
from .services.upload import _parse_dt

# 200 example tickets (Iraqi-dialect, synthetic, balanced over the 9 categories) taken from the train split of
# the Hugging Face dataset. Bundled so the Docker image can seed itself without downloading anything.
DEMO_TICKETS_FILE = Path(__file__).resolve().parent / "seed_data" / "demo_tickets.jsonl"
DEMO_TICKETS = 200

# The 200 locked test tickets that batches run on are bundled next to the demo tickets (seed_data/test.jsonl);
# services/dataset.py reads them and checks their SHA-256.

# Live fallback order: gemma-4-E4B first (the model the project runs on), Qwen3.5-4B second. Both are used
# prompt only: no model was fine-tuned yet. Claude is off until an API key is set.
SEED_MODELS = [
    dict(name="gemma-4-E4B (vLLM)", provider="vllm", model_id="gemma-4-E4B", base_url="http://localhost:8001/v1",
         supports_logprobs=True, enabled=True, live_priority=1, temperature=0, max_tokens=1024, timeout_s=60,
         notes="The live model, prompt only (no fine-tuning). Served by vLLM (see docs/vllm.md)."),
    dict(name="Qwen3.5-4B base (vLLM)", provider="vllm", model_id="Qwen/Qwen3.5-4B", base_url="http://localhost:8002/v1",
         supports_logprobs=True, enabled=True, live_priority=2, temperature=0, max_tokens=1024, timeout_s=60,
         notes="The earlier baseline, prompt only: the live fallback when model 1 fails. Its own vLLM server."),
    dict(name="Claude Opus 5.5 (cloud)", provider="anthropic", model_id="claude-opus-5-5", api_key_env="ANTHROPIC_API_KEY",
         supports_logprobs=False, enabled=False, effort="low", use_fallbacks=True, max_tokens=2048, timeout_s=120,
         price_in_per_mtok=4.0, price_out_per_mtok=20.0,
         notes="Cloud model: no logprobs (confidence null). Live tickets only when allowed in settings."),
]

# The 3 default staff accounts: (email, development password, name, role, team, config field with the password).
DEFAULT_USERS = [
    ("admin@zain.local", "Admin123!", "Admin", "admin", None, "seed_admin_password"),
    ("agent@zain.local", "Agent123!", "Sara Agent", "agent", None, "seed_agent_password"),
    ("transfers@zain.local", "Team123!", "Transfers member", "team_member", "transfers", "seed_team_password"),
]
# Development only: a second agent and a member for each of the other teams.
EXTRA_DEV_USERS = [
    ("agent2@zain.local", "Agent123!", "Ali Agent", "agent", None),
    *[(f"{key}@zain.local", "Team123!", f"{name} member", "team_member", key)
      for key, name, *_ in SEED_TEAMS if key != "transfers"],
]
# (email, password, name, role, team) of every development account.
SEED_USERS = [u[:5] for u in DEFAULT_USERS] + EXTRA_DEV_USERS

# Demo Telegram contacts: the people who wrote to the bot. They own the demo tickets and cannot sign in.
DEMO_CONTACTS = [
    (700100001, "Ahmed Kareem"),
    (700100002, "Zainab Ali"),
    (700100003, "Mustafa Hasan"),
    (700100004, "Noor Abbas"),
    (700100005, "Hussein Jabbar"),
    (700100006, "Maryam Saad"),
]


@dataclass
class SeededUser:
    email: str
    role: str
    team_key: str | None
    password: str
    origin: str  # default | env | generated


def seed_base(session: Session, only_if_empty: bool = False) -> None:
    """Teams, routing and the triage prompt. Sample model rows only where SEED_MODELS allows (development)."""
    has_teams = session.exec(select(Team)).first() is not None
    if not (only_if_empty and has_teams):
        for key, name, name_ar, desc, color in SEED_TEAMS:
            if session.get(Team, key) is None:
                session.add(Team(key=key, name=name, name_ar=name_ar, description=desc, color=color))
        session.commit()
        for cat, (team, prio) in SEED_ROUTING.items():
            if session.get(RoutingRule, cat) is None:
                session.add(RoutingRule(category=cat, team_key=team, default_priority=prio))
        session.commit()
    ensure_prompt_settings(session)
    if not get_config().seed_models:
        return
    has_models = session.exec(select(ModelConfig)).first() is not None
    if not (only_if_empty and has_models):
        existing = session.exec(select(ModelConfig)).all()
        names = {m.name for m in existing}
        taken = {m.live_priority for m in existing if m.live_priority is not None}
        for spec in SEED_MODELS:
            if spec["name"] in names:
                continue
            spec = dict(spec)
            if spec.get("live_priority") in taken:  # an admin already set the live order: don't reshuffle it
                spec["live_priority"] = None
            session.add(ModelConfig(**spec))
        session.commit()


def _staff_to_seed() -> list[tuple[str, str, str, str, str | None, str]]:
    """(email, password, name, role, team, origin) for this environment. Production never gets a known password."""
    cfg = get_config()
    users = []
    for email, dev_password, name, role, team, field in DEFAULT_USERS:
        configured = getattr(cfg, field)
        if configured:
            users.append((email, configured, name, role, team, "env"))
        elif cfg.is_production:
            users.append((email, secrets.token_urlsafe(12), name, role, team, "generated"))
        else:
            users.append((email, dev_password, name, role, team, "default"))
    if not cfg.is_production:
        users += [(*u, "default") for u in EXTRA_DEV_USERS]
    return users


def seed_users(session: Session) -> list[SeededUser]:
    """Create the staff accounts that are missing. Returns the ones created now (their passwords are only known here)."""
    created = []
    for email, password, name, role, team, origin in _staff_to_seed():
        if session.exec(select(User).where(User.email == email)).first() is None:
            session.add(User(email=email, full_name=name, role=role, team_key=team, password_hash=hash_password(password)))
            created.append(SeededUser(email, role, team, password, origin))
    session.commit()
    return created


def seed_demo_contacts(session: Session) -> list[int]:
    ids = []
    for chat_id, name in DEMO_CONTACTS:
        email = f"tg{chat_id}@telegram.local"
        user = session.exec(select(User).where(User.email == email)).first()
        if user is None:
            user = User(email=email, full_name=name, role="customer", password_hash=hash_password(secrets.token_urlsafe(24)))
            session.add(user)
            session.flush()
        ids.append(user.id)
    session.commit()
    return ids


def load_demo_rows(n: int = DEMO_TICKETS) -> list[dict]:
    lines = DEMO_TICKETS_FILE.read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()][:n]


def seed_demo_tickets(session: Session, n: int = DEMO_TICKETS) -> int:
    """Example Telegram tickets, left as 'new' so the live model order triages them once a model is running.

    Returns how many were imported (0 when they are already there).
    """
    cust_ids = seed_demo_contacts(session)
    existing = session.exec(select(Ticket).where(Ticket.customer_id.in_(cust_ids), Ticket.external_id.is_not(None))).first()
    if existing:
        return 0
    tickets = []
    for idx, r in enumerate(load_demo_rows(n)):
        created = _parse_dt(r.get("created_at")) or utcnow()
        tickets.append(Ticket(customer_id=cust_ids[idx % len(cust_ids)], channel="telegram", text=r["text"],
                              status="new", is_synthetic=False, external_id=r.get("id"),
                              created_at=created, updated_at=created))
    session.add_all(tickets)
    session.commit()
    return len(tickets)


def seed_all(demo: bool = False) -> tuple[list[SeededUser], int]:
    """Base data and staff users, plus the example tickets when `demo`. Returns (users created, tickets imported)."""
    with new_session() as s:
        seed_base(s)
        created = seed_users(s)
        imported = seed_demo_tickets(s) if demo else 0
    return created, imported


def credentials_report(created: list[SeededUser]) -> str:
    """The accounts created by this run. This is the only time a generated password is shown."""
    if not created:
        return ""
    lines = ["Seed users created:"]
    for u in created:
        shown = "(password from the environment)" if u.origin == "env" else u.password
        lines.append(f"  {u.role:<12} {u.email:<28} {shown:<34} {('team=' + u.team_key) if u.team_key else ''}".rstrip())
    if any(u.origin == "generated" for u in created):
        lines.append("  These passwords are random and shown only now. Sign in as the admin and change them in Admin > Users.")
    elif any(u.origin == "default" for u in created):
        lines.append("  Development passwords. Never use this database in production.")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="Seed the Zain support pipeline database")
    ap.add_argument("--reset", action="store_true", help="drop and recreate all tables")
    ap.add_argument("--demo", action="store_true", help=f"import {DEMO_TICKETS} example Telegram tickets (status new)")
    args = ap.parse_args(argv)

    from .logging_utils import setup_logging

    setup_logging("WARNING")
    cfg = get_config()
    print(f"Database: {cfg.database_label} (APP_ENV={cfg.app_env})")
    if args.reset:
        print("  reset: dropping all tables")
        drop_db()
    init_db()
    created, imported = seed_all(demo=args.demo)
    with new_session() as s:
        print(f"  teams={len(s.exec(select(Team)).all())} routing={len(s.exec(select(RoutingRule)).all())} "
              f"models={len(s.exec(select(ModelConfig)).all())} users={len(s.exec(select(User)).all())} "
              f"tickets={len(s.exec(select(Ticket.id)).all())}")
    if args.demo:
        if imported:
            print(f"  demo: imported {imported} Telegram tickets, waiting for AI triage. Add or start a model, "
                  "then press 'Triage waiting tickets' on the admin dashboard.")
        else:
            print("  demo: example tickets already present, nothing imported")
    report = credentials_report(created)
    print("\n" + report if report else "\nNo new users: the staff accounts already exist.")


if __name__ == "__main__":
    sys.exit(main())
