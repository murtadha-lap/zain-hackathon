"""Malformed and hostile input must be answered with a 4xx, never with a server error."""
import json

ADMIN = ("admin@zain.local", "Admin123!")
JSON = {"Content-Type": "application/json"}
NUL = chr(0)
LONE_SURROGATE = chr(0xD800)  # valid in a JSON escape, impossible to encode as UTF-8
HUGE = "99999999999999999999999"


def test_validation_errors_do_not_echo_the_request(client):
    r = client.post("/api/auth/login", json={"password": "My-secret-pass-1"})
    assert r.status_code == 422 and "My-secret-pass-1" not in r.text
    assert r.json()["detail"] == [{"type": "missing", "loc": ["body", "email"], "msg": "Field required"}]


def test_text_that_cannot_be_encoded_does_not_crash_the_error_answer(client):
    # json.dumps writes the two characters as ASCII escapes, exactly what a hostile client would send
    body = json.dumps({"text": NUL + LONE_SURROGATE}).encode("ascii")
    r = client.post("/api/auth/login", content=body, headers=JSON)
    assert r.status_code == 422, r.text
    body = json.dumps({"email": LONE_SURROGATE, "password": "x"}).encode("ascii")
    r = client.post("/api/auth/login", content=body, headers=JSON)
    assert r.status_code == 422 and r.json()["detail"][0]["loc"] == ["body", "email"]
    body = json.dumps({"email": "a" + NUL + "b@zain.local", "password": "x" + NUL}).encode("ascii")
    assert client.post("/api/auth/login", content=body, headers=JSON).status_code in (401, 422)
    assert client.post("/api/auth/login", content=b"{not json", headers=JSON).status_code == 422
    assert client.post("/api/auth/login", content=bytes([0xFF, 0xFE, 0x00]), headers=JSON).status_code in (400, 422)


def test_values_the_database_cannot_hold_are_refused_not_crashed(client, login):
    """NUL bytes and out-of-range numbers: PostgreSQL rejects what SQLite accepts. Neither may answer 500."""
    admin = login(*ADMIN)
    probes = [
        ("GET", f"/api/tickets/{HUGE}", None),
        ("GET", f"/api/tickets?assignee={HUGE}", None),
        ("GET", f"/api/tickets?batch_id={HUGE}", None),
        ("GET", f"/api/tickets?q=ZS-{HUGE}", None),
        ("GET", f"/api/batches/{HUGE}", None),
        ("GET", f"/api/batches/{HUGE}/tickets", None),
        ("GET", f"/api/stats/overview?batch_id={HUGE}", None),
        ("GET", f"/api/batches/estimate?model_config_id={HUGE}", None),
        ("GET", "/api/tickets?q=%00", None),
        ("GET", "/api/tickets?status=%00&category=%00&team_key=%00", None),
        ("GET", "/api/users?q=a%00b&role=%00&team_key=%00", None),
        ("PATCH", f"/api/users/{HUGE}", {"full_name": "x"}),
        ("DELETE", f"/api/users/{HUGE}", None),
        ("PATCH", f"/api/models/{HUGE}", {"notes": "x"}),
        ("POST", f"/api/tickets/{HUGE}/close", {}),
        ("POST", "/api/users", {"email": "nul@zain.local", "full_name": "a" + NUL + "b", "password": "Password-1", "role": "agent"}),
        ("POST", "/api/users", {"email": "n" + NUL + "@zain.local", "full_name": "N", "password": "Password-1", "role": "agent"}),
        ("POST", "/api/teams", {"key": "nul_team", "name": "a" + NUL + "b", "name_ar": "x"}),
        ("PATCH", "/api/teams/transfers", {"description": NUL}),
        ("POST", "/api/models", {"name": NUL, "provider": "groq", "model_id": "m" + NUL}),
        ("PUT", "/api/models/live-order", {"model_ids": [int(HUGE)]}),
        ("POST", "/api/batches", {"model_config_id": int(HUGE)}),
        ("PUT", "/api/settings", {"system_prompt": "{created_at} " + NUL}),
        ("PUT", "/api/settings", {"max_retries": int(HUGE)}),
    ]
    for method, path, body in probes:
        r = admin.request(method, path, json=body) if body is not None else admin.request(method, path)
        assert r.status_code < 500, f"{method} {path} answered {r.status_code}: {r.text[:200]}"
    # the app and its database connection are still healthy afterwards
    assert admin.get("/api/auth/me").status_code == 200
    assert len(admin.get("/api/teams").json()) >= 7
