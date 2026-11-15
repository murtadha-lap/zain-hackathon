import asyncio
import itertools
import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlmodel import delete, select

from app.config import get_config
from app.db import new_session
from app.llm import keys
from app.llm.base import ProviderConfig
from app.llm.keys import encrypt_api_key
from app.main import app
from app.models import Batch, ModelConfig, Ticket, Triage, User
from app.security import hash_password, start_session
from app.services import telegram as tg
from app.services.batches import model_problem as real_model_problem  # captured before the conftest patch
from app.services.pipeline import auto_triage_ticket

REPO = Path(__file__).resolve().parent.parent.parent

ADMIN = ("admin@zain.local", "Admin123!")
AGENT = ("agent@zain.local", "Agent123!")
TRANSFERS = ("transfers@zain.local", "Team123!")
SECURITY = ("security@zain.local", "Team123!")

CLEAR = "السلام عليكم، حولت ربع مليون لأخوية البارحة وطلعتلي العملية ناجحة بس هو للحين ما وصلته. رقم العملية TX84213907"
MIXED = "الحوالة TX61004477 ما وصلت للمستلم، وفوگاها من البارحة البطاقة انقفلت وما أگدر أفتح الحساب أصلاً. شنو أسوي؟"

_update_ids = itertools.count(1000)


def telegram_ticket(text: str, chat_id: int = 555100) -> int:
    """A customer writes to the bot: the update becomes a ticket and is auto-triaged, as the poller does."""
    msg = {"message_id": 1, "date": 1793000000, "chat": {"id": chat_id, "type": "private"},
           "from": {"id": chat_id, "first_name": "Ali", "last_name": "Hasan"}, "text": text}
    with new_session() as s:
        incoming = tg.process_update(s, {"update_id": next(_update_ids), "message": msg})
    assert incoming is not None and incoming.triage_ticket_id is not None, "expected a new ticket"
    asyncio.run(auto_triage_ticket(incoming.triage_ticket_id))
    return incoming.triage_ticket_id


def test_auth_and_meta(client, login):
    assert client.get("/api/auth/me").status_code == 401
    r = client.post("/api/auth/login", json={"email": "admin@zain.local", "password": "wrong"})
    assert r.status_code == 401
    # no self-registration: customers only reach support through the Telegram bot
    assert client.post("/api/auth/register", json={"email": "new@x.iq", "password": "secret123", "full_name": "x"}).status_code == 404
    with new_session() as s:
        contact = User(email="tg1@telegram.local", full_name="Contact", role="customer", password_hash=hash_password("secret123"))
        s.add(contact)
        s.commit()
        contact_id = contact.id
    r = client.post("/api/auth/login", json={"email": "tg1@telegram.local", "password": "secret123"})
    assert r.status_code == 403 and "Telegram" in r.json()["detail"]
    with new_session() as s:  # even a correctly signed session of a customer account is refused
        token = start_session(s, s.get(User, contact_id))[0]
        s.commit()
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401
    meta = login(*ADMIN).get("/api/meta").json()
    assert len(meta["categories"]) == 9 and meta["categories"][0]["label_ar"]
    assert {p["key"]: p["is_cloud"] for p in meta["providers"]}["anthropic"] is True
    assert {p["key"] for p in meta["providers"] if p["is_cloud"]} >= {"google", "groq", "openrouter"}
    assert client.post("/api/auth/logout").json() == {"ok": True}
    assert client.get("/api/auth/me").status_code == 401
    # bearer token also accepted
    r = client.post("/api/auth/login", json={"email": ADMIN[0], "password": ADMIN[1]})
    token = r.cookies.get("zsp_token") or client.cookies.get("zsp_token")
    client.cookies.clear()
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"}).json()["role"] == "admin"


def test_role_forbidden(client, login):
    agent = login(*AGENT)
    for method, path in [("get", "/api/stats/overview"), ("get", "/api/users"), ("get", "/api/export/tickets.csv")]:
        assert getattr(agent, method)(path).status_code == 403, path
    assert agent.get("/api/settings").status_code == 200
    assert agent.put("/api/settings", json={"confidence_threshold": 0.5}).status_code == 403
    assert agent.post("/api/tickets", json={"text": "hello there"}).status_code == 405  # tickets come from Telegram
    admin = login(*ADMIN)
    r = admin.post("/api/users", json={"email": "c@x.iq", "full_name": "C", "password": "secret123", "role": "customer"})
    assert r.status_code == 400
    team = login(*TRANSFERS)
    assert team.get("/api/models").status_code == 200
    assert team.post("/api/models", json={"name": "x", "provider": "vllm", "model_id": "m", "base_url": "http://x/v1"}).status_code == 403


def test_telegram_to_resolution_flow(client, login):
    tid = telegram_ticket(CLEAR)

    team = login(*TRANSFERS)
    page = team.get("/api/tickets", params={"status": "routed"}).json()
    assert tid in [i["id"] for i in page["items"]]
    detail = team.get(f"/api/tickets/{tid}").json()
    assert detail["triage"]["decision"] == "routed" and detail["triage"]["raw_output"] is None  # team: no raw
    assert detail["team_key"] == "transfers" and detail["draft_md"]

    other = login(*SECURITY)
    assert other.get(f"/api/tickets/{tid}").status_code == 404
    assert other.post(f"/api/tickets/{tid}/approve", json={"draft_md": "x"}).status_code == 404

    # team member cannot change category, but can edit draft and approve
    assert team.patch(f"/api/tickets/{tid}/labels", json={"category": "card_issue"}).status_code == 403
    assert team.put(f"/api/tickets/{tid}/draft", json={"draft_md": detail["draft_md"] + " شكراً"}).status_code == 200
    r = team.post(f"/api/tickets/{tid}/approve", json={"draft_md": detail["draft_md"] + " شكراً"})
    assert r.status_code == 200 and r.json()["status"] == "resolved"
    approve = next(x for x in r.json()["decisions"] if x["action"] == "approve")
    assert approve["draft_edited"] is True

    d = r.json()
    assert d["ref"] == f"ZS-{tid:06d}" and d["channel"] == "telegram" and d["messages"][-1]["author_type"] == "staff"

    # writing again after the answer opens a new ticket for the same contact
    tid2 = telegram_ticket("شكراً بس بعد ما وصلت الحوالة TX84213907")
    assert tid2 != tid

    admin = login(*ADMIN)
    assert admin.get(f"/api/tickets/{tid}").json()["triage"]["raw_output"]
    ov = admin.get("/api/stats/overview").json()
    assert ov["tickets_total"] == 2 and len(ov["daily"]) == 14 and len(ov["confidence_histogram"]) == 10
    me = team.get("/api/stats/me").json()
    assert me["resolved_today"] == 1


def test_escalated_ticket_agent_flow(client, login):
    tid = telegram_ticket(MIXED)
    agent = login(*AGENT)
    page = agent.get("/api/tickets", params={"status": "escalated"}).json()
    item = next(i for i in page["items"] if i["id"] == tid)
    assert item["escalation_reason"] == "mixed_issue"
    team = login(*TRANSFERS)
    assert team.get(f"/api/tickets/{tid}").status_code == 404  # not routed yet

    assert agent.post(f"/api/tickets/{tid}/assign", json={"user_id": 1}).status_code == 403
    me_id = agent.get("/api/auth/me").json()["id"]
    assert agent.post(f"/api/tickets/{tid}/assign", json={"user_id": me_id}).json()["assignee_id"] == me_id
    # Admins are never assignees: they cannot assign themselves or others.
    admin = login(*ADMIN)
    admin_id = admin.get("/api/auth/me").json()["id"]
    assert admin.post(f"/api/tickets/{tid}/assign", json={"user_id": admin_id}).status_code == 403
    assert admin.post(f"/api/tickets/{tid}/assign", json={"user_id": me_id}).status_code == 403
    assert agent.post(f"/api/tickets/{tid}/assign", json={"user_id": admin_id}).status_code == 403
    # the ticket is the agent's now: another agent can neither open nor take it
    agent2 = login("agent2@zain.local", "Agent123!")
    assert agent2.get(f"/api/tickets/{tid}").status_code == 423
    assert agent2.post(f"/api/tickets/{tid}/open").status_code == 423
    assert agent2.post(f"/api/tickets/{tid}/assign", json={"user_id": agent2.get("/api/auth/me").json()["id"]}).status_code == 423
    assert admin.get(f"/api/tickets/{tid}").status_code == 200  # admins can always look
    d = agent.patch(f"/api/tickets/{tid}/labels", json={"secondary_category": None, "note": "split later"}).json()
    assert d["secondary_category"] is None and d["decisions"][0]["action"] == "relabel"
    d = agent.post(f"/api/tickets/{tid}/route", json={"note": "transfer first"}).json()
    assert d["status"] == "routed" and d["team_key"] == "transfers"
    # routed: given to the team member straight away, and out of the agent's hands
    assert d["assignee_name"] == "Transfers member"
    assert agent.get(f"/api/tickets/{tid}").status_code == 423
    assert team.get(f"/api/tickets/{tid}").status_code == 200
    d = team.post(f"/api/tickets/{tid}/escalate", json={"note": "needs agent"}).json()
    assert d["status"] == "escalated" and d["escalation_reason"] == "manual" and d["assignee_id"] is None
    d = agent.post(f"/api/tickets/{tid}/retriage", json={}).json()
    assert len(d["triage_history"]) == 2 and d["decisions"][0]["action"] == "retriage"
    assert d["status"] == "escalated" and d["assignee_id"] == me_id  # the agent who acted took it again
    assert agent.post(f"/api/tickets/{tid}/approve", json={"draft_md": "  "}).status_code == 400
    d = agent.post(f"/api/tickets/{tid}/close", json={"note": "dup"}).json()
    assert d["status"] == "closed"


def test_admin_crud_and_model_test(client, login):
    admin = login(*ADMIN)
    models = admin.get("/api/models").json()
    assert len(models) == 3 and not any(m["provider"] == "mock" for m in models)
    lora, base, claude = models
    assert (lora["live_priority"], base["live_priority"], claude["live_priority"]) == (1, 2, None)
    assert lora["is_free"] and lora["effective_price_in"] == 0
    assert claude["is_cloud"] and claude["effective_price_in"] == 4.0 and claude["effective_price_out"] == 20.0
    r = admin.post(f"/api/models/{lora['id']}/test", json={})
    assert r.status_code == 200 and r.json()["ok"] and r.json()["triage"]["category"] == "failed_transfer"
    assert admin.post("/api/models", json={"name": "m", "provider": "mock", "model_id": "m"}).status_code == 422

    new = admin.post("/api/models", json={"name": "Local", "provider": "vllm", "model_id": "x",
                                          "base_url": "http://localhost:9/v1", "supports_logprobs": True}).json()
    assert new["is_cloud"] is False and new["has_api_key"] is False and new["live_priority"] is None
    assert admin.patch(f"/api/models/{new['id']}", json={"notes": "n"}).json()["notes"] == "n"
    # live order: new model first, then the LoRA; the base model leaves the order
    order = admin.put("/api/models/live-order", json={"model_ids": [new["id"], lora["id"]]}).json()
    prio = {m["id"]: m["live_priority"] for m in order}
    assert prio[new["id"]] == 1 and prio[lora["id"]] == 2 and prio[base["id"]] is None
    assert admin.put("/api/models/live-order", json={"model_ids": [claude["id"]]}).status_code == 400  # disabled
    assert admin.put("/api/models/live-order", json={"model_ids": [lora["id"], lora["id"]]}).status_code == 400
    # disabling or deleting a model takes it out of the order and closes the gap
    assert admin.patch(f"/api/models/{new['id']}", json={"enabled": False}).json()["live_priority"] is None
    assert next(m for m in admin.get("/api/models").json() if m["id"] == lora["id"])["live_priority"] == 1
    assert admin.delete(f"/api/models/{new['id']}").json() == {"ok": True}
    # prices on a cloud model override the list price
    c = admin.patch(f"/api/models/{claude['id']}", json={"price_in_per_mtok": 1.5, "price_out_per_mtok": 3}).json()
    assert (c["effective_price_in"], c["effective_price_out"]) == (1.5, 3.0)

    # google / groq / openrouter: cloud providers with a preset endpoint and key variable
    for prov, host, env in (("google", "generativelanguage.googleapis.com", "GEMINI_API_KEY"),
                            ("groq", "api.groq.com", "GROQ_API_KEY"), ("openrouter", "openrouter.ai", "OPENROUTER_API_KEY")):
        m = admin.post("/api/models", json={"name": f"{prov} test", "provider": prov, "model_id": "some-model"}).json()
        assert m["is_cloud"] and host in m["base_url"] and m["api_key_env"] == env and not m["is_free"]
        assert admin.delete(f"/api/models/{m['id']}").json() == {"ok": True}

    s = admin.put("/api/settings", json={"confidence_threshold": 0.7}).json()
    assert s["confidence_threshold"] == 0.7 and s["prompt_version"] == "triage_v4"
    # the system prompt lives in settings (not a file); the version is just a label recorded on each triage
    assert "{created_at}" in s["system_prompt"]
    assert admin.put("/api/settings", json={"system_prompt": "  "}).status_code == 422
    assert admin.put("/api/settings", json={"system_prompt": "no date placeholder"}).status_code == 422
    new_prompt = s["system_prompt"] + " Be brief."
    s = admin.put("/api/settings", json={"system_prompt": new_prompt, "prompt_version": "triage_v5"}).json()
    assert s["system_prompt"] == new_prompt and s["prompt_version"] == "triage_v5"

    teams = admin.get("/api/teams").json()
    assert len(teams) == 7 and next(t for t in teams if t["key"] == "transfers")["member_count"] == 1
    assert admin.post("/api/teams", json={"key": "vip", "name": "VIP", "name_ar": "كبار الزبائن"}).status_code == 200
    assert admin.delete("/api/teams/transfers").status_code == 409
    rules = admin.get("/api/routing").json()
    assert len(rules) == 9
    rules[0]["team_key"] = "vip"
    assert admin.put("/api/routing", json=rules).json()[0]["team_key"] == "vip"
    assert admin.put("/api/routing", json=rules[:3]).status_code == 400

    u = admin.post("/api/users", json={"email": "t@zain.local", "full_name": "T", "password": "Team1234!", "role": "team_member"})
    assert u.status_code == 400
    u = admin.post("/api/users", json={"email": "t@zain.local", "full_name": "T", "password": "Team1234!",
                                       "role": "team_member", "team_key": "vip"}).json()
    assert u["team_name"] == "VIP"
    assert admin.get("/api/users", params={"role": "team_member", "team_key": "vip"}).json()[0]["email"] == "t@zain.local"
    assert admin.delete(f"/api/users/{u['id']}").json() == {"ok": True}
    me = admin.get("/api/auth/me").json()
    assert admin.delete(f"/api/users/{me['id']}").status_code == 400
    h = client.get("/api/health").json()
    assert h["status"] == "ok" and h["db"] == "ok" and all(m["provider"] != "mock" for m in h["models"])


def _small_test_split(tmp_path, monkeypatch, n: int = 12) -> None:
    """Point the batch dataset at the first n rows of the real test split (skip when it isn't downloaded)."""
    from app.services import dataset

    src = REPO / "data" / "test.jsonl"
    if not src.is_file():
        pytest.skip("dataset not downloaded (see README: Dataset)")
    small = tmp_path / "test.jsonl"
    small.write_text("\n".join(src.read_text(encoding="utf-8").splitlines()[:n]), encoding="utf-8")
    monkeypatch.setattr(dataset, "test_split_path", lambda: small)


def test_batch_tickets_go_to_the_real_queues_and_filter_apart(client, login, tmp_path, monkeypatch):
    _small_test_split(tmp_path, monkeypatch)
    telegram_ticket(CLEAR)  # one real customer ticket next to the batch
    admin = login(*ADMIN)
    lora = next(m for m in admin.get("/api/models").json() if m["live_priority"] == 1)
    assert admin.post("/api/batches", json={}).status_code == 422  # a batch needs a model
    est = admin.get("/api/batches/estimate", params={"model_config_id": lora["id"]}).json()
    assert est["items"] == 12 and est["is_free"] and est["est_cost_usd"] == 0

    r = admin.post("/api/batches", json={"model_config_id": lora["id"], "name": "LoRA round 1"})
    assert r.status_code == 200, r.text
    bid = r.json()["id"]
    b = admin.get(f"/api/batches/{bid}").json()
    assert b["status"] == "completed" and b["dataset"] == "test" and b["total"] == 12 and b["processed"] == 12
    assert b["routed"] + b["escalated"] + b["failed"] == 12 and b["is_free"] and b["cost_usd"] == 0
    assert b["latency_p50_ms"] is not None and b["eval"]["n"] == 12 and "routed_accuracy" in b["eval"]
    assert b["human"]["tickets"] == 12 and b["human"]["open"] == 12 and b["human"]["replies"] == 0

    # the batch tickets are real tickets, kept apart by filters
    assert admin.get("/api/tickets").json()["total"] == 13
    assert admin.get("/api/tickets", params={"source": "live"}).json()["total"] == 1
    batch_page = admin.get("/api/tickets", params={"source": "batch", "page_size": 50}).json()
    assert batch_page["total"] == 12 and {i["batch_name"] for i in batch_page["items"]} == {"LoRA round 1"}
    assert admin.get("/api/tickets", params={"batch_id": bid}).json()["total"] == 12
    assert admin.get("/api/tickets", params={"source": "nope"}).status_code == 400
    agent = login(*AGENT)
    assert agent.get("/api/batches/names").json()[0]["name"] == "LoRA round 1"
    escalated = agent.get("/api/tickets", params={"status": "escalated", "batch_id": bid}).json()
    assert escalated["total"] == b["escalated"] + b["failed"]

    # people finish the batch: one reply sent as the AI wrote it, one edited
    routed = admin.get("/api/tickets", params={"status": "routed", "batch_id": bid, "page_size": 2}).json()["items"]
    assert len(routed) == 2
    first, second = (admin.get(f"/api/tickets/{t['id']}").json() for t in routed)
    # every routed ticket already belongs to a member of its team; the agent cannot touch it
    assert first["assignee_name"] and agent.post(f"/api/tickets/{first['id']}/approve", json={"draft_md": "x"}).status_code == 423
    member = {t["team_key"]: login(f"{t['team_key']}@zain.local", "Team123!") for t in (first, second)}
    member[first["team_key"]].post(f"/api/tickets/{first['id']}/approve", json={"draft_md": first["ai_draft"]})
    d = member[second["team_key"]].post(f"/api/tickets/{second['id']}/approve",
                                        json={"draft_md": second["ai_draft"] + " وشكراً لصبرك."}).json()
    approve = next(x for x in d["decisions"] if x["action"] == "approve")
    assert 0 < approve["edit_ratio"] < 1 and approve["model_name"] == lora["name"]

    b = admin.get(f"/api/batches/{bid}").json()
    h = b["human"]
    assert h["replies"] == 2 and h["handled"] == 2 and h["open"] == 10 and h["unedited_rate"] == 0.5
    assert 0 < h["avg_edit_ratio"] < 0.5 and h["median_handle_s"] is not None
    rows = admin.get(f"/api/batches/{bid}/tickets", params={"filter": "edited"}).json()
    assert rows["total"] == 1 and rows["items"][0]["approved_by"] == second["assignee_name"] and rows["items"][0]["gold_category"]
    assert admin.get(f"/api/batches/{bid}/tickets", params={"filter": "open"}).json()["total"] == 10
    wrong = admin.get(f"/api/batches/{bid}/tickets", params={"filter": "wrong"}).json()
    assert all(i["correct"] is False for i in wrong["items"])

    # dashboard scopes: one batch, all batches, real customers
    ov = admin.get("/api/stats/overview", params={"batch_id": bid}).json()
    assert ov["scope"] == f"batch:{bid}" and ov["tickets_total"] == 12 and ov["human"]["replies"] == 2
    row = next(m for m in ov["models"] if m["model_name"] == lora["name"])
    assert row["tickets"] == 12 and row["replies"] == 2 and row["unedited_rate"] == 0.5
    assert admin.get("/api/stats/overview", params={"source": "batch"}).json()["tickets_total"] == 12
    live = admin.get("/api/stats/overview", params={"source": "live"}).json()
    assert live["tickets_total"] == 1 and live["human"]["replies"] == 0
    # 'Triage waiting' never picks up batch tickets
    assert admin.post("/api/tickets/triage-waiting").json() == {"queued": 0}

    # deleting the batch removes its test tickets and leaves the real customer ticket alone
    assert agent.delete(f"/api/batches/{bid}").status_code == 403
    assert admin.delete(f"/api/batches/{bid}").json() == {"ok": True}
    assert admin.get(f"/api/batches/{bid}").status_code == 404
    assert admin.get(f"/api/tickets/{first['id']}").status_code == 404
    assert admin.get("/api/tickets").json()["total"] == 1
    assert admin.get("/api/batches/names").json() == []
    assert admin.get("/api/stats/overview", params={"source": "batch"}).json()["tickets_total"] == 0
    assert admin.delete(f"/api/batches/{bid}").status_code == 404


def _restart_and_wait(admin, bid: int) -> dict:
    """Start the server again and wait until it has dealt with the batch it finds unfinished."""
    with TestClient(app):
        deadline = time.monotonic() + 30
        while (b := admin.get(f"/api/batches/{bid}").json())["status"] in ("queued", "running"):
            assert time.monotonic() < deadline, "the batch was not continued"
            time.sleep(0.05)
    return b


def test_interrupted_batch_continues_after_a_restart(db, login, tmp_path, monkeypatch):
    _small_test_split(tmp_path, monkeypatch)
    admin = login(*ADMIN)
    lora = next(m for m in admin.get("/api/models").json() if m["live_priority"] == 1)
    with TestClient(app):
        bid = admin.post("/api/batches", json={"model_config_id": lora["id"]}).json()["id"]
    first = admin.get(f"/api/batches/{bid}").json()
    assert first["status"] == "completed" and first["processed"] == 12

    # the server is killed after 7 of the 12 tickets: 5 have no answer, 2 of them were with the model
    with new_session() as s:
        b = s.get(Batch, bid)
        lost = b.ticket_ids[7:]
        for i, t in enumerate(s.exec(select(Ticket).where(Ticket.id.in_(lost)).order_by(Ticket.id)).all()):
            t.status, t.latest_triage_id = ("processing" if i < 2 else "new"), None
            s.add(t)
        s.flush()
        s.exec(delete(Triage).where(Triage.ticket_id.in_(lost)))
        b.status, b.processed, b.finished_at, b.eval = "running", 7, None, None
        s.add(b)
        s.commit()
        kept = set(s.exec(select(Triage.id).where(Triage.batch_id == bid)).all())
    assert len(kept) == 7

    again = _restart_and_wait(admin, bid)
    assert again["status"] == "completed" and again["processed"] == 12 and again["error"] is None
    assert [again[k] for k in ("routed", "escalated", "failed")] == [first[k] for k in ("routed", "escalated", "failed")]
    assert again["eval"]["n"] == 12 and again["started_at"] == first["started_at"]
    with new_session() as s:  # only the 5 missing tickets went to the model again
        triages = s.exec(select(Triage).where(Triage.batch_id == bid)).all()
        assert len(triages) == 12 and len({tr.ticket_id for tr in triages}) == 12 and kept <= {tr.id for tr in triages}
        assert not s.exec(select(Ticket).where(Ticket.batch_id == bid, Ticket.status.in_(("new", "processing")))).all()

    # a batch whose model cannot run any more is closed, with the reason
    with new_session() as s:
        b, model = s.get(Batch, bid), s.get(ModelConfig, lora["id"])
        b.status, model.enabled = "running", False
        s.add(b)
        s.add(model)
        s.commit()
    closed = _restart_and_wait(admin, bid)
    assert closed["status"] == "failed" and "restarted" in closed["error"] and "disabled" in closed["error"]


def test_batch_refuses_a_model_that_cannot_run(client, login):
    down = ModelConfig(name="Local", provider="vllm", model_id="x", base_url="http://127.0.0.1:9/v1")
    assert "not reachable" in real_model_problem(down)
    keyless = ModelConfig(name="Claude", provider="anthropic", model_id="claude-opus-5-5", api_key_env="ZSP_TEST_NO_SUCH_KEY")
    assert "'Claude' has no API key" in real_model_problem(keyless)
    keyless.api_key_encrypted = encrypt_api_key("sk-ant-test-000000000000")
    assert real_model_problem(keyless) is None


def test_model_api_key_typed_in_the_form(client, login, monkeypatch):
    """The key typed in Admin → Models is saved encrypted, used for calls and never sent back."""
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    admin = login(*ADMIN)
    key = "gsk_test_1234567890abcdWXYZ"
    m = admin.post("/api/models", json={"name": "Groq", "provider": "groq", "model_id": "some-model", "api_key": f" {key}\n"}).json()
    assert (m["has_api_key"], m["api_key_source"], m["api_key_hint"]) == (True, "stored", "WXYZ")
    url = f"/api/models/{m['id']}"
    assert key not in admin.get("/api/models").text
    with new_session() as s:
        row = s.get(ModelConfig, m["id"])
        assert row.api_key_encrypted and key not in row.api_key_encrypted  # not in the clear in the database
        cfg = ProviderConfig.from_row(row)
        assert cfg.api_key == key and key not in repr(cfg)
    # the saved key wins over the environment variable
    monkeypatch.setenv("GROQ_API_KEY", "gsk_from_env_000000000000")
    with new_session() as s:
        assert ProviderConfig.from_row(s.get(ModelConfig, m["id"])).api_key == key

    # an edit that leaves the key out keeps it, a new key replaces it, null removes it
    assert admin.patch(url, json={"notes": "n"}).json()["api_key_hint"] == "WXYZ"
    assert admin.patch(url, json={"api_key": "gsk_other_0987654321QRST"}).json()["api_key_hint"] == "QRST"
    removed = admin.patch(url, json={"api_key": None}).json()
    assert (removed["has_api_key"], removed["api_key_source"], removed["api_key_hint"]) == (True, "env", None)
    monkeypatch.delenv("GROQ_API_KEY")
    assert next(x for x in admin.get("/api/models").json() if x["id"] == m["id"])["has_api_key"] is False
    r = admin.post(f"{url}/test").json()
    assert not r["ok"] and "'Groq' has no API key" in r["message"]

    # a key with spaces or control characters is refused, and the 422 does not repeat it
    for bad in ("gsk_has space_123456", "gsk_nul\x00_123456789", "gsk_ar_مفتاح_123456"):
        r = admin.patch(url, json={"api_key": bad})
        assert r.status_code == 422 and "gsk_" not in r.text

    # after JWT_SECRET changes the saved key can't be decrypted: reported, never sent
    admin.patch(url, json={"api_key": key})
    other = get_config().model_copy(update={"jwt_secret": "another-secret-another-secret-12345678"})
    monkeypatch.setattr(keys, "get_config", lambda: other)  # only the key store sees the new secret; sessions stay valid
    after = next(x for x in admin.get("/api/models").json() if x["id"] == m["id"])
    assert (after["has_api_key"], after["api_key_source"]) == (False, None)
    with new_session() as s:
        row = s.get(ModelConfig, m["id"])
        assert "can't be read" in real_model_problem(row) and ProviderConfig.from_row(row).api_key is None


def test_cloud_batch_cost_from_token_usage(client, login, tmp_path, monkeypatch):
    from app.llm.base import LLMResult
    from app.services import pipeline

    _small_test_split(tmp_path, monkeypatch, n=4)

    class Cloud:
        async def complete(self, system, user, schema):
            text = json.dumps({"category": "general_question", "secondary_category": None, "priority": "low",
                               "fields": {"transaction_ref": None, "amount_iqd": None, "amount_text": None,
                                          "date": None, "date_text": None},
                               "flags": [], "draft_reply": "هلا"})
            return LLMResult(text=text, token_logprobs=None, tokens_in=1000, tokens_out=200, latency_ms=5)

    monkeypatch.setattr(pipeline, "get_provider", lambda cfg: Cloud())
    admin = login(*ADMIN)
    claude = next(m for m in admin.get("/api/models").json() if m["provider"] == "anthropic")
    assert admin.post("/api/batches", json={"model_config_id": claude["id"]}).status_code == 400  # disabled
    admin.patch(f"/api/models/{claude['id']}", json={"enabled": True})
    est = admin.get("/api/batches/estimate", params={"model_config_id": claude["id"]}).json()
    assert not est["is_free"] and est["est_cost_usd"] > 0
    b = admin.post("/api/batches", json={"model_config_id": claude["id"]}).json()
    b = admin.get(f"/api/batches/{b['id']}").json()
    assert b["status"] == "completed" and b["est_cost_usd"] == est["est_cost_usd"]
    assert b["tokens_in"] == 4000 and b["tokens_out"] == 800
    assert b["cost_usd"] == pytest.approx(4 * (1000 * 4.0 + 200 * 20.0) / 1_000_000)


def test_triage_waiting_and_exports(client, login):
    with new_session() as s:
        from app.models import Ticket
        for _ in range(2):
            s.add(Ticket(text=CLEAR, channel="telegram", status="new"))
        s.commit()
    admin = login(*ADMIN)
    assert admin.post("/api/tickets/triage-waiting").json() == {"queued": 2}
    assert admin.get("/api/tickets", params={"status": "new"}).json()["total"] == 0
    assert login(*AGENT).post("/api/tickets/triage-waiting").status_code == 403

    # approve one routed ticket, then export corrections
    routed = admin.get("/api/tickets", params={"status": "routed", "page_size": 1}).json()["items"][0]
    d = admin.get(f"/api/tickets/{routed['id']}").json()
    admin.post(f"/api/tickets/{routed['id']}/approve", json={"draft_md": d["draft_md"] or "تم"})
    r = admin.get("/api/export/corrections.jsonl")
    assert r.status_code == 200
    rows = [json.loads(x) for x in r.text.splitlines() if x.strip()]
    assert len(rows) == 1 and rows[0]["meta"]["source"] == "human" and rows[0]["meta"]["split"] == "train"
    assert set(rows[0]) == {"id", "text", "channel", "created_at", "labels", "draft_reply", "meta"}
    r = admin.get("/api/export/tickets.csv")
    assert r.status_code == 200 and "ref" in r.text.splitlines()[0]


def test_cloud_guard_on_live_tickets(client, login):
    admin = login(*ADMIN)
    claude = next(m for m in admin.get("/api/models").json() if m["provider"] == "anthropic")
    admin.patch(f"/api/models/{claude['id']}", json={"enabled": True})
    tid = telegram_ticket(CLEAR)
    r = admin.post(f"/api/tickets/{tid}/retriage", json={"model_config_id": claude["id"]})
    assert r.status_code == 400 and "live ticket" in r.json()["detail"]
    # a cloud model first in the live order is skipped for live tickets unless allowed in settings
    lora = next(m for m in admin.get("/api/models").json() if m["live_priority"] == 1)
    admin.put("/api/models/live-order", json={"model_ids": [claude["id"], lora["id"]]})
    d = admin.post(f"/api/tickets/{tid}/retriage", json={}).json()
    assert d["triage"]["model_name"] == lora["name"] and d["triage"]["fallback_errors"] == []


def test_pagination_and_filters(client, login):
    for i in range(3):
        telegram_ticket(f"{CLEAR} {i}", chat_id=555200 + i)
    admin = login(*ADMIN)
    p = admin.get("/api/tickets", params={"page_size": 2, "sort": "-priority"}).json()
    assert p["total"] == 3 and len(p["items"]) == 2 and p["page_size"] == 2
    assert admin.get("/api/tickets", params={"page_size": 500}).json()["page_size"] == 100
    first = p["items"][0]
    assert admin.get("/api/tickets", params={"q": first["ref"]}).json()["total"] >= 1
    assert admin.get("/api/tickets", params={"q": "TX84213907"}).json()["total"] == 3
    assert admin.get("/api/tickets", params={"category": "failed_transfer", "status": "routed,escalated"}).json()["total"] == 3
    security = login(*SECURITY)
    assert security.get("/api/tickets").json()["total"] == 0
    assert security.get(f"/api/tickets/{first['id']}").status_code == 404
