"""Seed data. Idempotent.

    python -m app.seed            # teams, routing, settings, models, users
    python -m app.seed --reset    # drop all tables first
    python -m app.seed --demo     # + 60 demo Telegram tickets from data/train.jsonl, waiting for AI triage
"""
from __future__ import annotations

import argparse
import json
import secrets
import sys
from collections import defaultdict
from pathlib import Path

from sqlmodel import Session, select

from .config import get_config
from .db import drop_db, init_db, new_session
from .models import ModelConfig, RoutingRule, Team, Ticket, User, utcnow
from .security import hash_password
from .services.routing import SEED_ROUTING, SEED_TEAMS, ensure_default_settings
from .services.upload import _parse_dt

# Live fallback order: LoRA first, base model second. Claude is off until an API key is set.
SEED_MODELS = [
    dict(name="Qwen3.5-4B + LoRA (vLLM)", provider="vllm", model_id="zain-triage-lora", base_url="http://localhost:8001/v1",
         supports_logprobs=True, enabled=True, live_priority=1, temperature=0, max_tokens=1024, timeout_s=60,
         notes="Fine-tuned LoRA adapter served by vLLM (see docs/vllm.md)."),
    dict(name="Qwen3.5-4B base (vLLM)", provider="vllm", model_id="Qwen/Qwen3.5-4B", base_url="http://localhost:8001/v1",
         supports_logprobs=True, enabled=True, live_priority=2, temperature=0, max_tokens=1024, timeout_s=60,
         notes="Base model without the adapter: the live fallback when the LoRA fails."),
    dict(name="Claude Opus 5.5 (cloud)", provider="anthropic", model_id="claude-opus-5-5", api_key_env="ANTHROPIC_API_KEY",
         supports_logprobs=False, enabled=False, effort="low", use_fallbacks=True, max_tokens=2048, timeout_s=120,
         price_in_per_mtok=4.0, price_out_per_mtok=20.0,
         notes="Cloud model: no logprobs (confidence null). Live tickets only when allowed in settings."),
]

SEED_USERS = [
    ("admin@zain.local", "Admin123!", "Admin", "admin", None),
    ("agent@zain.local", "Agent123!", "Sara Agent", "agent", None),
    ("agent2@zain.local", "Agent123!", "Ali Agent", "agent", None),
    *[(f"{key}@zain.local", "Team123!", f"{name} member", "team_member", key) for key, name, *_ in SEED_TEAMS],
]

# Demo Telegram contacts: the people who wrote to the bot. They own the demo tickets and cannot sign in.
DEMO_CONTACTS = [
    (700100001, "Ahmed Kareem"),
    (700100002, "Zainab Ali"),
    (700100003, "Mustafa Hasan"),
    (700100004, "Noor Abbas"),
    (700100005, "Hussein Jabbar"),
    (700100006, "Maryam Saad"),
]


def seed_base(session: Session, only_if_empty: bool = False) -> None:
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
    ensure_default_settings(session)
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


def seed_users(session: Session) -> None:
    for email, pw, name, role, team in SEED_USERS:
        if session.exec(select(User).where(User.email == email)).first() is None:
            session.add(User(email=email, full_name=name, role=role, team_key=team, password_hash=hash_password(pw)))
    session.commit()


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


def _pick_demo_rows(path: Path, n: int = 60) -> list[dict]:
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    by_cat: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        by_cat[r["labels"]["category"]].append(r)
    picked: list[dict] = []
    cats = sorted(by_cat)
    i = 0
    while len(picked) < n and any(by_cat.values()):
        bucket = by_cat[cats[i % len(cats)]]
        if bucket:
            picked.append(bucket.pop(0))
        i += 1
    return picked


def seed_demo(n: int = 60) -> int | None:
    """Demo Telegram tickets, left as 'new' so the live model order triages them once a model is running."""
    path = Path(get_config().data_dir) / "train.jsonl"
    if not path.is_file():
        print(f"  demo: {path} not found, skipping")
        return None
    with new_session() as s:
        seed_users(s)
        cust_ids = seed_demo_contacts(s)
        existing = s.exec(select(Ticket).where(Ticket.customer_id.in_(cust_ids), Ticket.external_id.is_not(None))).first()
        if existing:
            print("  demo: demo tickets already present, skipping import")
            return None
        rows = _pick_demo_rows(path, n)
        tickets = []
        for idx, r in enumerate(rows):
            created = _parse_dt(r.get("created_at")) or utcnow()
            tickets.append(Ticket(customer_id=cust_ids[idx % len(cust_ids)], channel="telegram", text=r["text"],
                                  status="new", is_synthetic=False, external_id=r.get("id"),
                                  created_at=created, updated_at=created))
        s.add_all(tickets)
        s.commit()
    print(f"  demo: imported {len(tickets)} Telegram tickets, waiting for AI triage. Start a model (docs/vllm.md), "
          "then press 'Triage waiting tickets' on the admin dashboard.")
    return len(tickets)


def print_users() -> None:
    print("\nSeed users:")
    for email, pw, name, role, team in SEED_USERS:
        print(f"  {role:<12} {email:<32} {pw:<14} {('team=' + team) if team else ''}")


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="Seed the Zain support pipeline database")
    ap.add_argument("--reset", action="store_true", help="drop and recreate all tables")
    ap.add_argument("--demo", action="store_true", help="import 60 demo Telegram tickets (status new)")
    args = ap.parse_args(argv)

    from .logging_utils import setup_logging

    setup_logging("WARNING")
    print(f"Database: {get_config().database_url}")
    if args.reset:
        print("  reset: dropping all tables")
        drop_db()
    init_db()
    with new_session() as s:
        seed_base(s)
        seed_users(s)
        print(f"  teams={len(s.exec(select(Team)).all())} routing={len(s.exec(select(RoutingRule)).all())} "
              f"models={len(s.exec(select(ModelConfig)).all())} users={len(s.exec(select(User)).all())}")
    if args.demo:
        seed_demo()
    print_users()


if __name__ == "__main__":
    sys.exit(main())
