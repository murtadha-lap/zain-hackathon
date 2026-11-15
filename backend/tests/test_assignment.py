"""Routed tickets go straight to a team member, an open ticket is locked to its holder, and the AI team member
reviews a batch's routed tickets (services/assignment.py, services/ai_review.py)."""
import json

from sqlmodel import select

from app.db import new_session
from app.llm.base import LLMResult
from app.models import Ticket
from app.services import ai_review
from tests.test_api import ADMIN, AGENT, CLEAR, TRANSFERS, telegram_ticket

LOGIN = "ما اگدر اسجل دخول للتطبيق، يگول الرمز غلط"


def _transfer(i: int) -> str:
    return CLEAR.replace("TX84213907", f"TX8421390{i}")


def _second_transfers_member(admin) -> int:
    r = admin.post("/api/users", json={"email": "transfers2@zain.local", "full_name": "Second transfers",
                                       "role": "team_member", "team_key": "transfers", "password": "Team123!x"})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def test_routed_tickets_are_shared_out_and_locked_to_their_holder(client, login):
    admin = login(*ADMIN)
    second_id = _second_transfers_member(admin)
    first = login(*TRANSFERS)
    first_id = first.get("/api/auth/me").json()["id"]
    second = login("transfers2@zain.local", "Team123!x")

    tids = [telegram_ticket(_transfer(i), chat_id=556000 + i) for i in range(4)]
    holders = [admin.get(f"/api/tickets/{t}").json()["assignee_id"] for t in tids]
    assert sorted(holders) == sorted([first_id, first_id, second_id, second_id])  # two each, nobody picked them up

    mine = [t for t, h in zip(tids, holders, strict=True) if h == first_id]
    theirs = [t for t, h in zip(tids, holders, strict=True) if h == second_id]
    # the whole team sees the queue, but only the holder can open or change a ticket
    assert {i["id"] for i in second.get("/api/tickets", params={"status": "routed"}).json()["items"]} == set(tids)
    r = second.get(f"/api/tickets/{mine[0]}")
    assert r.status_code == 423 and "Transfers member" in r.json()["detail"]
    assert second.put(f"/api/tickets/{mine[0]}/draft", json={"draft_md": "x"}).status_code == 423
    assert second.post(f"/api/tickets/{mine[0]}/approve", json={"draft_md": "x"}).status_code == 423
    assert second.post(f"/api/tickets/{mine[0]}/assign", json={"user_id": second_id}).status_code == 423  # no take over
    assert first.post(f"/api/tickets/{mine[0]}/open").json()["assignee_id"] == first_id
    assert admin.get(f"/api/tickets/{mine[0]}").status_code == 200  # admins can always look

    # releasing passes the ticket to the other member
    d = first.post(f"/api/tickets/{mine[0]}/assign", json={"user_id": None}).json()
    assert d["assignee_id"] == second_id
    assert first.get(f"/api/tickets/{mine[0]}").status_code == 423

    # a finished ticket is no longer locked
    d = second.get(f"/api/tickets/{theirs[0]}").json()
    second.post(f"/api/tickets/{theirs[0]}/approve", json={"draft_md": d["draft_md"] or "تم"})
    assert first.get(f"/api/tickets/{theirs[0]}").status_code == 200

    # deactivating a member passes their open tickets on
    assert admin.delete(f"/api/users/{second_id}").json() == {"ok": True}
    with new_session() as s:
        open_ = s.exec(select(Ticket).where(Ticket.id.in_(tids), Ticket.status == "routed")).all()
        assert open_ and all(t.assignee_id == first_id for t in open_)


def test_unassigned_tickets_are_taken_by_whoever_opens_them_first(client, login):
    tid = telegram_ticket("الحوالة TX61004477 ما وصلت للمستلم، وفوگاها من البارحة البطاقة انقفلت وما أگدر أفتح الحساب أصلاً.")
    agent = login(*AGENT)
    agent2 = login("agent2@zain.local", "Agent123!")
    assert agent.get(f"/api/tickets/{tid}").json()["assignee_id"] is None  # looking does not take it
    d = agent.post(f"/api/tickets/{tid}/open").json()
    assert d["assignee_name"] == "Sara Agent" and d["decisions"][0]["note"] == "Opened the ticket"
    assert agent2.post(f"/api/tickets/{tid}/open").status_code == 423


def test_a_team_without_members_gets_its_tickets_when_someone_joins(client, login):
    admin = login(*ADMIN)
    member = next(u for u in admin.get("/api/users", params={"team_key": "accounts"}).json())
    admin.delete(f"/api/users/{member['id']}")
    tid = telegram_ticket(LOGIN, chat_id=557001)
    d = admin.get(f"/api/tickets/{tid}").json()
    assert d["status"] == "routed" and d["team_key"] == "accounts" and d["assignee_id"] is None
    r = admin.post("/api/users", json={"email": "accounts2@zain.local", "full_name": "New accounts", "role": "team_member",
                                       "team_key": "accounts", "password": "Team123!x"})
    assert admin.get(f"/api/tickets/{tid}").json()["assignee_id"] == r.json()["id"]


# --------------------------------------------------------------------------- AI team member

ROWS = [_transfer(i) for i in range(4)] + [LOGIN, LOGIN.replace("الرمز", "رمز التحقق")]


def _split(tmp_path, monkeypatch) -> None:
    from app.services import dataset

    rows = [{"id": f"r{i}", "text": text, "channel": "app", "created_at": "2026-10-01T09:00:00+03:00",
             "labels": {"category": "failed_transfer" if "TX" in text else "login_problem", "secondary_category": None,
                        "priority": "high", "fields": {"transaction_ref": None, "amount_iqd": None, "amount_text": None,
                                                       "date": None, "date_text": None},
                        "flags": [], "escalate": False, "escalate_reason": None},
             "draft_reply": "تم"} for i, text in enumerate(ROWS)]
    path = tmp_path / "test.jsonl"
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows), encoding="utf-8")
    monkeypatch.setattr(dataset, "test_split_path", lambda: path)


class Reviewer:
    """Approves the transfer drafts as they are and adds a sentence to the others; garbage when told to fail."""

    def __init__(self, fail_on: str | None = None):
        self.fail_on = fail_on
        self.calls = 0

    def __call__(self, cfg):
        return self

    async def complete(self, system: str, user: str, schema: dict) -> LLMResult:
        self.calls += 1
        assert "team" in system and schema["required"] == ["verdict", "reply", "reason"]
        data = json.loads(user)
        if self.fail_on and self.fail_on in data["message"]:
            text = "not json"
        elif data["category"] == "failed_transfer":
            text = json.dumps({"verdict": "approve", "reply": data["draft"], "reason": "Correct."})
        else:
            text = json.dumps({"verdict": "edit", "reply": data["draft"] + " نعتذر عن الإزعاج.", "reason": "Added an apology."},
                              ensure_ascii=False)
        return LLMResult(text=text, token_logprobs=None, tokens_in=100, tokens_out=20, latency_ms=1)


def _models(admin) -> tuple[dict, dict]:
    models = admin.get("/api/models").json()
    lora = next(m for m in models if m["live_priority"] == 1)
    claude = next(m for m in models if m["provider"] == "anthropic")
    admin.patch(f"/api/models/{claude['id']}", json={"enabled": True})
    return lora, claude


def test_ai_team_member_reviews_a_batch_chosen_at_the_start(client, login, tmp_path, monkeypatch):
    _split(tmp_path, monkeypatch)
    reviewer = Reviewer()
    monkeypatch.setattr(ai_review, "get_provider", reviewer)
    admin = login(*ADMIN)
    lora, claude = _models(admin)

    r = admin.post("/api/batches", json={"model_config_id": lora["id"], "reviewer_model_config_id": claude["id"]})
    assert r.status_code == 200, r.text
    b = admin.get(f"/api/batches/{r.json()['id']}").json()
    ai = b["ai_review"]
    assert b["status"] == "completed" and ai["status"] == "completed" and ai["model_name"] == claude["name"]
    assert ai["total"] == ai["done"] == ai["reviewed"] == b["routed"] == reviewer.calls and ai["failed"] == 0
    transfers = sum(1 for x in admin.get(f"/api/batches/{b['id']}/tickets").json()["items"]
                    if x["decision"] == "routed" and x["category"] == "failed_transfer")
    assert ai["sent_as_is"] == transfers and ai["edited"] == ai["reviewed"] - transfers
    assert ai["edit_rate"] == round(ai["edited"] / ai["reviewed"], 4) and 0 < ai["avg_edit_ratio_edited"] < 0.5
    assert ai["small_edits"] + ai["medium_edits"] + ai["large_edits"] == ai["edited"]
    assert ai["tokens_in"] == 100 * ai["reviewed"] and ai["cost_usd"] > 0
    # people's own numbers leave the AI team member out
    assert b["human"]["replies"] == 0 and b["human"]["handled"] == ai["reviewed"]

    rows = admin.get(f"/api/batches/{b['id']}/tickets", params={"filter": "edited"}).json()["items"]
    assert rows and all(x["approved_by_ai"] and x["approved_by"] == "AI team member" and x["review_note"] for x in rows)
    ov = admin.get("/api/stats/overview", params={"batch_id": b["id"]}).json()
    row = next(m for m in ov["models"] if m["model_name"] == lora["name"])
    assert row["ai_reviewed"] == ai["reviewed"] and row["ai_edited"] == ai["edited"] and row["replies"] == 0
    # the AI team member's account is not listed with the people
    assert all(u["role"] != "ai_agent" for u in admin.get("/api/users").json())


def test_ai_team_member_takes_over_an_existing_batch(client, login, tmp_path, monkeypatch):
    _split(tmp_path, monkeypatch)
    monkeypatch.setattr(ai_review, "get_provider", Reviewer(fail_on="TX84213900"))
    admin = login(*ADMIN)
    lora, claude = _models(admin)
    bid = admin.post("/api/batches", json={"model_config_id": lora["id"]}).json()["id"]
    routed = admin.get("/api/tickets", params={"status": "routed", "batch_id": bid, "page_size": 50}).json()["items"]
    assert routed and all(t["assignee_name"] and t["assignee_name"] != "AI team member" for t in routed)

    r = admin.post(f"/api/batches/{bid}/review", json={"model_config_id": claude["id"]})
    assert r.status_code == 200, r.text
    ai = admin.get(f"/api/batches/{bid}").json()["ai_review"]
    assert ai["status"] == "completed" and ai["done"] == len(routed) and ai["failed"] == 1
    assert ai["reviewed"] == len(routed) - 1 and "Invalid review output" in ai["error"]
    # the ticket it could not review went back to a person in the team
    left = admin.get("/api/tickets", params={"status": "routed", "batch_id": bid}).json()["items"]
    assert len(left) == 1 and left[0]["assignee_name"] == "Transfers member"
    # nothing left to review
    assert admin.post(f"/api/batches/{bid}/review", json={"model_config_id": claude["id"]}).status_code == 200
    assert admin.get(f"/api/batches/{bid}").json()["ai_review"]["failed"] == 1


def _hold_for_review(bid: int, reviewer_id: int, status: str = "queued") -> int:
    """Give the batch's routed tickets to the AI team member, as a review that has not finished yet."""
    from app.models import Batch, ModelConfig

    with new_session() as s:
        b = s.get(Batch, bid)
        n = ai_review.start_review(s, b, s.get(ModelConfig, reviewer_id))
        b.review_status = status
        s.add(b)
        s.commit()
    return n


def test_tickets_go_back_to_the_team_when_the_reviewer_is_disabled(client, login, tmp_path, monkeypatch):
    import asyncio

    _split(tmp_path, monkeypatch)
    admin = login(*ADMIN)
    lora, claude = _models(admin)
    bid = admin.post("/api/batches", json={"model_config_id": lora["id"]}).json()["id"]
    assert _hold_for_review(bid, claude["id"]) > 0
    admin.patch(f"/api/models/{claude['id']}", json={"enabled": False})
    asyncio.run(ai_review.run_review(bid))

    ai = admin.get(f"/api/batches/{bid}").json()["ai_review"]
    assert ai["status"] == "failed" and "disabled" in ai["error"]
    routed = admin.get("/api/tickets", params={"status": "routed", "batch_id": bid, "page_size": 50}).json()["items"]
    assert routed and all(t["assignee_name"] not in (None, "AI team member") for t in routed)


def test_an_interrupted_review_continues_after_a_restart(db, login, tmp_path, monkeypatch):
    import time

    from fastapi.testclient import TestClient

    from app.main import app

    _split(tmp_path, monkeypatch)
    monkeypatch.setattr(ai_review, "get_provider", Reviewer())
    with TestClient(app):
        admin = login(*ADMIN)
        lora, claude = _models(admin)
        bid = admin.post("/api/batches", json={"model_config_id": lora["id"]}).json()["id"]
        taken = _hold_for_review(bid, claude["id"], status="running")  # the server stopped mid-review
    with TestClient(app):  # the next start finishes it
        deadline = time.monotonic() + 30
        while (ai := admin.get(f"/api/batches/{bid}").json()["ai_review"])["status"] in ("queued", "running"):
            assert time.monotonic() < deadline, "the review was not continued"
            time.sleep(0.05)
    assert ai["status"] == "completed" and ai["reviewed"] == taken
