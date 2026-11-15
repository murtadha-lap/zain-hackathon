"""Every endpoint of the API is called at least once with real data, on a database in the state the
Docker seed leaves it (plus sample models for triage).

The last assertion compares the routes called here with the routes the app serves: a new endpoint
fails this test until it is exercised, and no call may answer with a 5xx.
"""
import json

from app.main import app
from tests.test_api import CLEAR, MIXED, telegram_ticket

ADMIN = ("admin@zain.local", "Admin123!")
AGENT = ("agent@zain.local", "Agent123!")
TRANSFERS = ("transfers@zain.local", "Team123!")

GOLD_ROWS = [
    {"id": "t_1", "text": CLEAR, "channel": "app", "created_at": "2026-10-01T09:00:00+03:00",
     "labels": {"category": "failed_transfer", "secondary_category": None, "priority": "high",
                "fields": {"transaction_ref": "TX84213907", "amount_iqd": 250000, "amount_text": "ربع مليون",
                           "date": None, "date_text": "البارحة"},
                "flags": ["money_already_gone"], "escalate": False, "escalate_reason": None},
     "draft_reply": "تم استلام طلبك."},
    {"id": "t_2", "text": MIXED, "channel": "whatsapp", "created_at": "2026-10-02T10:30:00+03:00",
     "labels": {"category": "failed_transfer", "secondary_category": "card_issue", "priority": "high",
                "fields": {"transaction_ref": "TX61004477", "amount_iqd": None, "amount_text": None,
                           "date": None, "date_text": "البارحة"},
                "flags": ["mixed_issue"], "escalate": True, "escalate_reason": "mixed_issue"},
     "draft_reply": "راح نراجع الطلبين."},
    {"id": "t_3", "text": "شلون أغير الرقم السري مال المحفظة؟", "channel": "telegram", "created_at": "2026-10-03T12:00:00+03:00",
     "labels": {"category": "general_question", "secondary_category": None, "priority": "low",
                "fields": {"transaction_ref": None, "amount_iqd": None, "amount_text": None, "date": None, "date_text": None},
                "flags": [], "escalate": False, "escalate_reason": None},
     "draft_reply": "من الإعدادات."},
]


def served_routes() -> set[tuple[str, str]]:
    return {(method.upper(), path) for path, ops in app.openapi()["paths"].items() for method in ops}


class Calls:
    """Sends requests and remembers which route templates were exercised."""

    def __init__(self) -> None:
        self.seen: set[tuple[str, str]] = set()

    def __call__(self, client, method: str, template: str, expect: int = 200, path: dict | None = None, **kwargs):
        r = client.request(method, template.format(**(path or {})), **kwargs)
        assert r.status_code < 500, f"{method} {template} crashed: {r.status_code} {r.text[:500]}"
        assert r.status_code == expect, f"{method} {template}: expected {expect}, got {r.status_code} {r.text[:500]}"
        self.seen.add((method, template))
        return r


def test_every_endpoint_answers(client, login, tmp_path, monkeypatch):
    from app.services import dataset

    split = tmp_path / "test.jsonl"
    split.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in GOLD_ROWS), encoding="utf-8")
    monkeypatch.setattr(dataset, "test_split_path", lambda: split)

    call = Calls()
    routes = served_routes()

    # ---- public
    assert call(client, "GET", "/api/health").json()["db"] == "ok"
    assert call(client, "GET", "/api/auth/config").json() == {"demo_login": False}
    call(client, "POST", "/api/auth/login", expect=401, json={"email": ADMIN[0], "password": "wrong"})
    assert call(client, "POST", "/api/auth/login", json={"email": ADMIN[0], "password": ADMIN[1]}).json()["role"] == "admin"
    admin, agent, team = client, login(*AGENT), login(*TRANSFERS)
    me = {name: call(c, "GET", "/api/auth/me").json() for name, c in (("admin", admin), ("agent", agent), ("team", team))}
    assert len(call(agent, "GET", "/api/meta").json()["categories"]) == 9

    # ---- users
    assert len(call(admin, "GET", "/api/users").json()) == 10
    assert len(call(admin, "GET", "/api/users", params={"role": "agent", "q": "ali"}).json()) == 1
    assert call(admin, "GET", "/api/users", params={"team_key": "cards"}).json()[0]["team_name"] == "Cards"
    user = call(admin, "POST", "/api/users", json={"email": "Sweep@Zain.Local", "full_name": "Sweep", "password": "Sweep-pass-1",
                                                   "role": "team_member", "team_key": "cards"}).json()
    assert user["email"] == "sweep@zain.local"
    call(admin, "POST", "/api/users", expect=409, json={"email": "sweep@zain.local", "full_name": "S", "password": "Sweep-pass-1", "role": "agent"})
    uid = {"user_id": user["id"]}
    assert call(admin, "PATCH", "/api/users/{user_id}", path=uid, json={"full_name": "Swept", "role": "agent"}).json()["team_key"] is None
    call(admin, "PATCH", "/api/users/{user_id}", expect=404, path={"user_id": 99999}, json={"full_name": "x"})
    call(admin, "DELETE", "/api/users/{user_id}", path=uid)
    call(admin, "DELETE", "/api/users/{user_id}", expect=404, path={"user_id": 99999})

    # ---- teams and routing
    assert len(call(team, "GET", "/api/teams").json()) == 7
    call(admin, "POST", "/api/teams", json={"key": "vip", "name": "VIP", "name_ar": "كبار الزبائن", "color": "#112233"})
    call(admin, "POST", "/api/teams", expect=409, json={"key": "vip", "name": "VIP", "name_ar": "كبار"})
    assert call(admin, "PATCH", "/api/teams/{key}", path={"key": "vip"}, json={"description": "Priority customers"}).json()["description"]
    call(admin, "PATCH", "/api/teams/{key}", expect=404, path={"key": "nope"}, json={"name": "x"})
    rules = call(agent, "GET", "/api/routing").json()
    rules[0]["team_key"] = "vip"
    assert call(admin, "PUT", "/api/routing", json=rules).json()[0]["team_key"] == "vip"
    call(admin, "DELETE", "/api/teams/{key}", expect=409, path={"key": "vip"})  # a rule still points at it
    rules[0]["team_key"] = "transfers"
    call(admin, "PUT", "/api/routing", json=rules)
    call(admin, "DELETE", "/api/teams/{key}", path={"key": "vip"})

    # ---- models
    models = call(team, "GET", "/api/models").json()
    lora = next(m for m in models if m["live_priority"] == 1)
    new = call(admin, "POST", "/api/models", json={"name": "Groq sweep", "provider": "groq", "model_id": "some-model"}).json()
    mid = {"model_id": new["id"]}
    call(admin, "POST", "/api/models", expect=400, json={"name": "No url", "provider": "vllm", "model_id": "m"})
    assert call(admin, "PATCH", "/api/models/{model_id}", path=mid, json={"notes": "sweep", "temperature": 0.2}).json()["notes"] == "sweep"
    order = [m["id"] for m in sorted((m for m in models if m["live_priority"]), key=lambda m: m["live_priority"])]
    assert len(call(admin, "PUT", "/api/models/live-order", json={"model_ids": order}).json()) == 4
    assert call(admin, "POST", "/api/models/{model_id}/test", path={"model_id": lora["id"]}, json={"text": CLEAR}).json()["ok"]
    assert call(admin, "POST", "/api/models/{model_id}/test", path=mid).json()["ok"] is False  # no API key configured
    call(admin, "DELETE", "/api/models/{model_id}", path=mid)
    call(admin, "DELETE", "/api/models/{model_id}", expect=404, path=mid)

    # ---- settings and the Telegram bot
    assert "{created_at}" in call(agent, "GET", "/api/settings").json()["system_prompt"]
    assert call(admin, "PUT", "/api/settings", json={"max_retries": 2, "batch_concurrency": 4}).json()["max_retries"] == 2
    tg = call(admin, "GET", "/api/telegram").json()
    assert tg["token_set"] is False and tg["enabled"] is False
    call(admin, "PUT", "/api/telegram", expect=400, json={"enabled": True})  # no token saved
    assert call(admin, "PUT", "/api/telegram", json={"enabled": False, "bot_token": ""}).json()["token_set"] is False
    call(admin, "PUT", "/api/telegram", expect=422, json={"bot_token": "not-a-token"})

    # ---- tickets: one routed, one escalated, one waiting
    routed = {"ticket_id": telegram_ticket(CLEAR, chat_id=555301)}
    escalated = {"ticket_id": telegram_ticket(MIXED, chat_id=555302)}
    second = {"ticket_id": telegram_ticket(CLEAR + " مرة ثانية", chat_id=555303)}
    assert call(admin, "GET", "/api/tickets").json()["total"] == 3
    for sort in ("created_at", "-created_at", "priority", "-priority", "confidence", "-confidence", "-updated_at"):
        assert len(call(agent, "GET", "/api/tickets", params={"sort": sort, "page_size": 2}).json()["items"]) == 2
    for params in ({"status": "routed,escalated"}, {"category": "failed_transfer"}, {"priority": "high,medium"},
                   {"team_key": "transfers"}, {"escalation_reason": "mixed_issue"}, {"assignee": "me"}, {"assignee": "none"},
                   {"assignee": str(me["agent"]["id"])}, {"is_synthetic": "false"}, {"source": "live"}, {"source": "batch"},
                   {"q": "TX84213907"}, {"q": "ZS-000001"}, {"q": "1"}, {"page": 2, "page_size": 1}):
        call(agent, "GET", "/api/tickets", params=params)
    call(agent, "GET", "/api/tickets", expect=400, params={"assignee": "somebody"})
    call(agent, "GET", "/api/tickets", expect=400, params={"source": "nowhere"})
    call(agent, "GET", "/api/tickets", expect=422, params={"page": 0})
    assert call(team, "GET", "/api/tickets").json()["total"] == 2  # a team member sees only the team's queue

    detail = call(team, "GET", "/api/tickets/{ticket_id}", path=routed).json()
    assert detail["status"] == "routed" and detail["team_key"] == "transfers"
    call(team, "GET", "/api/tickets/{ticket_id}", expect=404, path=escalated)
    call(agent, "GET", "/api/tickets/{ticket_id}", expect=404, path={"ticket_id": 99999})
    call(team, "PUT", "/api/tickets/{ticket_id}/draft", path=routed, json={"draft_md": detail["draft_md"] + " شكراً"})
    labels = {"priority": "medium", "fields": {"amount_iqd": 250000}, "note": "checked"}
    assert call(agent, "PATCH", "/api/tickets/{ticket_id}/labels", path=escalated, json=labels).json()["priority"] == "medium"
    call(agent, "PATCH", "/api/tickets/{ticket_id}/labels", expect=422, path=escalated, json={"category": "not_a_category"})
    assigned = call(agent, "POST", "/api/tickets/{ticket_id}/assign", path=escalated, json={"user_id": me["agent"]["id"]}).json()
    assert assigned["assignee_id"] == me["agent"]["id"]
    call(agent, "POST", "/api/tickets/{ticket_id}/route", expect=400, path=escalated, json={"team_key": "no_such_team"})
    assert call(agent, "POST", "/api/tickets/{ticket_id}/route", path=escalated, json={"note": "to transfers"}).json()["status"] == "routed"
    call(agent, "POST", "/api/tickets/{ticket_id}/open", expect=423, path=escalated)  # the team member holds it now
    assert call(team, "POST", "/api/tickets/{ticket_id}/escalate", path=escalated, json={"note": "needs an agent"}).json()["status"] == "escalated"
    assert len(call(agent, "POST", "/api/tickets/{ticket_id}/retriage", path=escalated, json={}).json()["triage_history"]) == 2
    call(agent, "POST", "/api/tickets/{ticket_id}/retriage", expect=400, path=escalated, json={"model_config_id": 99999})
    approved = call(team, "POST", "/api/tickets/{ticket_id}/approve", path=routed, json={"draft_md": "تم حل المشكلة"}).json()
    assert approved["status"] == "resolved" and approved["messages"][-1]["author_type"] == "staff"
    call(team, "POST", "/api/tickets/{ticket_id}/approve", expect=400, path=second, json={"draft_md": "   "})
    call(agent, "POST", "/api/tickets/{ticket_id}/close", expect=423, path=second, json={"note": "duplicate"})
    assert call(team, "POST", "/api/tickets/{ticket_id}/close", path=second, json={"note": "duplicate"}).json()["status"] == "closed"
    assert call(agent, "POST", "/api/tickets/{ticket_id}/close", path=escalated).json()["status"] == "closed"  # no body

    # two tickets wait for a model, like the seeded example tickets
    from app.db import new_session
    from app.models import Ticket

    with new_session() as s:
        s.add_all([Ticket(text=CLEAR, channel="telegram", status="new") for _ in range(2)])
        s.commit()
    assert call(admin, "POST", "/api/tickets/triage-waiting").json() == {"queued": 2}
    assert call(admin, "GET", "/api/tickets", params={"status": "new"}).json()["total"] == 0

    # ---- batches on the test split
    names_before = call(agent, "GET", "/api/batches/names").json()
    assert names_before == [] and call(admin, "GET", "/api/batches").json() == []
    est = call(admin, "GET", "/api/batches/estimate", params={"model_config_id": lora["id"]}).json()
    assert est["items"] == 3 and est["is_free"]
    call(admin, "GET", "/api/batches/estimate", expect=400, params={"model_config_id": 99999})
    call(admin, "POST", "/api/batches", expect=422, json={})
    batch = call(admin, "POST", "/api/batches", json={"model_config_id": lora["id"], "name": "Sweep"}).json()
    bid = {"batch_id": batch["id"]}
    done = call(admin, "GET", "/api/batches/{batch_id}", path=bid).json()
    assert done["status"] == "completed" and done["total"] == done["processed"] == 3 and done["eval"]["n"] == 3
    call(admin, "GET", "/api/batches/{batch_id}", expect=404, path={"batch_id": 99999})
    assert call(admin, "GET", "/api/batches").json()[0]["name"] == "Sweep"
    assert call(team, "GET", "/api/batches/names").json()[0]["total"] == 3
    for flt in ("all", "wrong", "escalated", "failed", "edited", "open"):
        call(admin, "GET", "/api/batches/{batch_id}/tickets", path=bid, params={"filter": flt})
    call(admin, "GET", "/api/batches/{batch_id}/tickets", expect=400, path=bid, params={"filter": "nonsense"})
    call(admin, "POST", "/api/batches/{batch_id}/review", expect=400, path=bid, json={"model_config_id": 99999})
    assert call(admin, "GET", "/api/tickets", params={"batch_id": batch["id"]}).json()["total"] == 3

    # ---- dashboards
    for params in ({}, {"source": "live"}, {"source": "batch"}, {"batch_id": batch["id"]}):
        ov = call(admin, "GET", "/api/stats/overview", params=params).json()
        assert len(ov["daily"]) == 14 and len(ov["confidence_histogram"]) == 10
    call(admin, "GET", "/api/stats/overview", expect=400, params={"source": "nowhere"})
    for c in (admin, agent, team):
        assert set(call(c, "GET", "/api/stats/me").json()) >= {"escalated_open", "team_open", "assigned_to_me"}
    assert call(team, "GET", "/api/stats/me").json()["resolved_today"] == 1

    # ---- live updates (the stream normally stays open: here it ends at once)
    from app.services import live

    monkeypatch.setattr(live, "STREAM_LIFETIME_S", 0)
    assert "event: ready" in call(team, "GET", "/api/events").text

    # ---- exports
    lines = [json.loads(x) for x in call(admin, "GET", "/api/export/corrections.jsonl").text.splitlines() if x.strip()]
    assert len(lines) == 1 and lines[0]["meta"]["source"] == "human"
    csv_text = call(admin, "GET", "/api/export/tickets.csv").text.lstrip("﻿")  # Excel byte-order mark
    assert csv_text.splitlines()[0].startswith("ref") and len(csv_text.splitlines()) >= 8

    # ---- an endpoint another branch may add: exercised when it exists
    if ("DELETE", "/api/batches/{batch_id}") in routes:
        call(admin, "DELETE", "/api/batches/{batch_id}", path=bid)
        call(admin, "GET", "/api/batches/{batch_id}", expect=404, path=bid)

    call(admin, "POST", "/api/auth/logout")
    call(admin, "GET", "/api/auth/me", expect=401)

    missing = routes - call.seen
    assert not missing, f"Endpoint(s) never called by this test, add a call for each: {sorted(missing)}"
