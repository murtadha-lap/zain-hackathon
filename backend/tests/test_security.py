"""Authentication, sessions and access control.

`ROUTE_ACCESS` is the access contract of the API. A new endpoint must be added to it (the test below
fails with the missing route), so nobody ships an endpoint without deciding who may call it.
"""
import re
from datetime import timedelta

import jwt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.engine import make_url
from sqlmodel import select

from app.config import AppConfig, ConfigError, get_config
from app.db import new_session
from app.main import app
from app.models import AuthSession, User, utcnow
from app.security import ALGORITHM, COOKIE_NAME, create_token, hash_password, start_session, verify_password

ADMIN = ("admin@zain.local", "Admin123!")
AGENT = ("agent@zain.local", "Agent123!")
TRANSFERS = ("transfers@zain.local", "Team123!")
SECRET = "test-secret-test-secret-test-secret-32"

PUBLIC, SIGNED_IN, ADMIN_ONLY = "public", "signed_in", "admin"
ROUTE_ACCESS = {
    ("GET", "/api/health"): PUBLIC,
    ("GET", "/api/auth/config"): PUBLIC,
    ("POST", "/api/auth/login"): PUBLIC,
    ("POST", "/api/auth/logout"): PUBLIC,
    ("GET", "/api/auth/me"): SIGNED_IN,
    ("GET", "/api/meta"): SIGNED_IN,
    ("GET", "/api/teams"): SIGNED_IN,
    ("GET", "/api/routing"): SIGNED_IN,
    ("GET", "/api/models"): SIGNED_IN,
    ("GET", "/api/settings"): SIGNED_IN,
    ("GET", "/api/stats/me"): SIGNED_IN,
    ("GET", "/api/events"): SIGNED_IN,
    ("GET", "/api/batches/names"): SIGNED_IN,
    ("GET", "/api/tickets"): SIGNED_IN,
    ("GET", "/api/tickets/{ticket_id}"): SIGNED_IN,
    ("PUT", "/api/tickets/{ticket_id}/draft"): SIGNED_IN,
    ("PATCH", "/api/tickets/{ticket_id}/labels"): SIGNED_IN,
    ("POST", "/api/tickets/{ticket_id}/route"): SIGNED_IN,
    ("POST", "/api/tickets/{ticket_id}/approve"): SIGNED_IN,
    ("POST", "/api/tickets/{ticket_id}/escalate"): SIGNED_IN,
    ("POST", "/api/tickets/{ticket_id}/close"): SIGNED_IN,
    ("POST", "/api/tickets/{ticket_id}/assign"): SIGNED_IN,
    ("POST", "/api/tickets/{ticket_id}/retriage"): SIGNED_IN,
    ("POST", "/api/tickets/{ticket_id}/open"): SIGNED_IN,
    ("GET", "/api/users"): ADMIN_ONLY,
    ("POST", "/api/users"): ADMIN_ONLY,
    ("PATCH", "/api/users/{user_id}"): ADMIN_ONLY,
    ("DELETE", "/api/users/{user_id}"): ADMIN_ONLY,
    ("POST", "/api/teams"): ADMIN_ONLY,
    ("PATCH", "/api/teams/{key}"): ADMIN_ONLY,
    ("DELETE", "/api/teams/{key}"): ADMIN_ONLY,
    ("PUT", "/api/routing"): ADMIN_ONLY,
    ("POST", "/api/models"): ADMIN_ONLY,
    ("PUT", "/api/models/live-order"): ADMIN_ONLY,
    ("PATCH", "/api/models/{model_id}"): ADMIN_ONLY,
    ("DELETE", "/api/models/{model_id}"): ADMIN_ONLY,
    ("POST", "/api/models/{model_id}/test"): ADMIN_ONLY,
    ("PUT", "/api/settings"): ADMIN_ONLY,
    ("GET", "/api/telegram"): ADMIN_ONLY,
    ("PUT", "/api/telegram"): ADMIN_ONLY,
    ("GET", "/api/stats/overview"): ADMIN_ONLY,
    ("POST", "/api/tickets/triage-waiting"): ADMIN_ONLY,
    ("GET", "/api/batches"): ADMIN_ONLY,
    ("POST", "/api/batches"): ADMIN_ONLY,
    ("GET", "/api/batches/estimate"): ADMIN_ONLY,
    ("GET", "/api/batches/{batch_id}"): ADMIN_ONLY,
    ("DELETE", "/api/batches/{batch_id}"): ADMIN_ONLY,
    ("GET", "/api/batches/{batch_id}/tickets"): ADMIN_ONLY,
    ("POST", "/api/batches/{batch_id}/review"): ADMIN_ONLY,
    ("GET", "/api/export/corrections.jsonl"): ADMIN_ONLY,
    ("GET", "/api/export/tickets.csv"): ADMIN_ONLY,
}
# Ticket actions that a signed-in role may not perform (the rest of the role rules live in test_api.py).
ROLE_DENIED = {
    ("POST", "/api/tickets/{ticket_id}/route"): ["team_member"],
    ("POST", "/api/tickets/{ticket_id}/escalate"): ["agent"],
    ("POST", "/api/tickets/{ticket_id}/assign"): ["admin"],
    ("POST", "/api/tickets/{ticket_id}/retriage"): ["team_member"],
}


def api_routes() -> set[tuple[str, str]]:
    return {(method.upper(), path) for path, ops in app.openapi()["paths"].items() for method in ops}


def _call(client: TestClient, method: str, template: str, **kwargs):
    path = re.sub(r"\{[^}]+\}", "1", template)
    if method != "GET":
        kwargs.setdefault("json", {})
    return client.request(method, path, **kwargs)


def _open_session(email: str) -> tuple[int, AuthSession, str]:
    with new_session() as s:
        user = s.exec(select(User).where(User.email == email)).one()
        token, row = start_session(s, user)
        s.commit()
        s.refresh(row)
        return user.id, row, token


def _claims(user_id: int, session_id: str, **override) -> dict:
    now = int(utcnow().timestamp())
    claims = {"iss": get_config().jwt_issuer, "sub": str(user_id), "sid": session_id, "typ": "access",
              "iat": now, "nbf": now, "exp": now + 600}
    claims.update(override)
    return {k: v for k, v in claims.items() if v is not None}


def _me(client: TestClient, token: str) -> int:
    return client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code


def _with_cookie(client: TestClient, token: str):
    """GET /api/auth/me as a browser that holds only this cookie."""
    client.cookies.clear()
    return client.get("/api/auth/me", headers={"Cookie": f"{COOKIE_NAME}={token}"})


# --------------------------------------------------------------------------- access control

def test_every_route_has_an_access_rule():
    missing = api_routes() - set(ROUTE_ACCESS)
    assert not missing, f"New endpoint(s) without an access rule, add them to ROUTE_ACCESS: {sorted(missing)}"


def test_every_private_route_refuses_anonymous_callers(client):
    for method, path in sorted(api_routes()):
        if ROUTE_ACCESS[(method, path)] == PUBLIC:
            continue
        r = _call(client, method, path)
        assert r.status_code == 401, f"{method} {path} answered {r.status_code} without a session"
        r = _call(client, method, path, headers={"Authorization": "Bearer not-a-token"})
        assert r.status_code == 401, f"{method} {path} answered {r.status_code} to a garbage token"


def test_admin_routes_refuse_agents_and_team_members(client, login):
    for who in (AGENT, TRANSFERS):
        c = login(*who)
        for method, path in sorted(api_routes()):
            if ROUTE_ACCESS[(method, path)] == ADMIN_ONLY:
                r = _call(c, method, path)
                assert r.status_code == 403, f"{who[0]}: {method} {path} answered {r.status_code}"


def test_ticket_actions_are_limited_by_role(client, login):
    clients = {"admin": login(*ADMIN), "agent": login(*AGENT), "team_member": login(*TRANSFERS)}
    for (method, path), roles in ROLE_DENIED.items():
        for role in roles:
            body = {"note": "x", "user_id": 1}
            assert _call(clients[role], method, path, json=body).status_code == 403, f"{role}: {method} {path}"


# --------------------------------------------------------------------------- tokens

def test_forged_and_malformed_tokens_are_refused(client):
    uid, row, token = _open_session(ADMIN[0])
    assert _me(client, token) == 200

    forged = {
        "signed with another key": jwt.encode(_claims(uid, row.id), "another-secret-another-secret-12345678", algorithm=ALGORITHM),
        "unsigned (alg none)": jwt.encode(_claims(uid, row.id), None, algorithm="none"),
        "expired": jwt.encode(_claims(uid, row.id, exp=int(utcnow().timestamp()) - 3600), SECRET, algorithm=ALGORITHM),
        "not valid yet": jwt.encode(_claims(uid, row.id, nbf=int(utcnow().timestamp()) + 3600), SECRET, algorithm=ALGORITHM),
        "no session id": jwt.encode(_claims(uid, row.id, sid=None), SECRET, algorithm=ALGORITHM),
        "unknown session id": jwt.encode(_claims(uid, "no-such-session"), SECRET, algorithm=ALGORITHM),
        "no expiry": jwt.encode(_claims(uid, row.id, exp=None), SECRET, algorithm=ALGORITHM),
        "another issuer": jwt.encode(_claims(uid, row.id, iss="someone-else"), SECRET, algorithm=ALGORITHM),
        "another token type": jwt.encode(_claims(uid, row.id, typ="refresh"), SECRET, algorithm=ALGORITHM),
        "another user's id": jwt.encode(_claims(uid + 1, row.id), SECRET, algorithm=ALGORITHM),
        "tampered signature": token[:-6] + ("AAAAAA" if not token.endswith("AAAAAA") else "BBBBBB"),
        "empty": "",
    }
    for what, bad in forged.items():
        assert _me(client, bad) == 401, f"a token {what} was accepted"


def test_token_does_not_carry_the_role_or_the_password(client):
    _, _, token = _open_session(ADMIN[0])
    claims = jwt.decode(token, options={"verify_signature": False})
    assert set(claims) == {"iss", "sub", "sid", "typ", "iat", "nbf", "exp"}


def test_session_expires_on_the_server_even_with_a_long_token(client):
    uid, row, _ = _open_session(ADMIN[0])
    token = create_token(uid, row.id, utcnow() + timedelta(days=30))
    assert _me(client, token) == 200
    with new_session() as s:
        db_row = s.get(AuthSession, row.id)
        db_row.expires_at = utcnow() - timedelta(seconds=1)
        s.add(db_row)
        s.commit()
    assert _me(client, token) == 401


def test_active_session_slides_forward_until_the_hard_stop(client):
    cfg = get_config()
    uid, row, _ = _open_session(ADMIN[0])
    soon = utcnow() + timedelta(minutes=10)
    with new_session() as s:
        db_row = s.get(AuthSession, row.id)
        db_row.expires_at = soon
        s.add(db_row)
        s.commit()
    almost_over = create_token(uid, row.id, soon)

    # a bearer token (script) is never renewed
    r = client.get("/api/auth/me", headers={"Authorization": f"Bearer {almost_over}"})
    assert r.status_code == 200 and "set-cookie" not in r.headers

    r = _with_cookie(client, almost_over)
    assert r.status_code == 200 and COOKIE_NAME in r.headers["set-cookie"]
    with new_session() as s:
        renewed = s.get(AuthSession, row.id).expires_at
    renewed = renewed.replace(tzinfo=utcnow().tzinfo) if renewed.tzinfo is None else renewed
    assert renewed > utcnow() + timedelta(minutes=cfg.jwt_expire_minutes - 5)
    assert client.get("/api/auth/me").status_code == 200  # the renewed cookie works

    # a session that reached its maximum age is not extended any more
    uid2, row2, _ = _open_session(AGENT[0])
    with new_session() as s:
        db_row = s.get(AuthSession, row2.id)
        db_row.created_at = utcnow() - timedelta(days=cfg.session_max_days) + timedelta(minutes=5)
        db_row.expires_at = soon
        s.add(db_row)
        s.commit()
    r = _with_cookie(client, create_token(uid2, row2.id, soon))
    assert r.status_code == 200 and "set-cookie" not in r.headers


def test_cookie_flags(client, monkeypatch):
    r = client.post("/api/auth/login", json={"email": ADMIN[0], "password": ADMIN[1]})
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie and "path=/" in cookie and "secure" not in cookie
    assert r.headers["cache-control"] == "no-store"
    assert COOKIE_NAME not in r.text and "password" not in r.text  # the token only travels in the cookie

    monkeypatch.setattr(get_config(), "cookie_secure", True)
    r = client.post("/api/auth/login", json={"email": ADMIN[0], "password": ADMIN[1]})
    assert "secure" in r.headers["set-cookie"].lower()


# --------------------------------------------------------------------------- logout / revocation

def test_logout_ends_the_session_on_the_server(client, login):
    browser = login(*ADMIN)
    other_browser = login(*ADMIN)
    stolen = browser.cookies.get(COOKIE_NAME)
    assert _me(client, stolen) == 200

    assert browser.post("/api/auth/logout").json() == {"ok": True}
    assert browser.get("/api/auth/me").status_code == 401
    assert _me(client, stolen) == 401, "a token copied before logout still works"
    assert _with_cookie(client, stolen).status_code == 401
    assert other_browser.get("/api/auth/me").status_code == 200  # only that session ended
    assert client.post("/api/auth/logout").status_code == 200  # logging out twice is harmless


def test_password_change_signs_out_the_other_sessions(client, login):
    admin = login(*ADMIN)
    agent = login(*AGENT)
    agent_id = agent.get("/api/auth/me").json()["id"]
    assert admin.patch(f"/api/users/{agent_id}", json={"password": "A-new-pass-2026"}).status_code == 200
    assert agent.get("/api/auth/me").status_code == 401
    assert client.post("/api/auth/login", json={"email": AGENT[0], "password": AGENT[1]}).status_code == 401
    assert client.post("/api/auth/login", json={"email": AGENT[0], "password": "A-new-pass-2026"}).status_code == 200

    # an admin who changes their own password stays signed in here and is signed out everywhere else
    elsewhere = login(*ADMIN)
    admin_id = admin.get("/api/auth/me").json()["id"]
    assert admin.patch(f"/api/users/{admin_id}", json={"password": "Admin-new-2026"}).status_code == 200
    assert admin.get("/api/auth/me").status_code == 200
    assert elsewhere.get("/api/auth/me").status_code == 401


def test_deactivated_user_is_signed_out_at_once(client, login):
    admin = login(*ADMIN)
    agent = login(*AGENT)
    agent_id = agent.get("/api/auth/me").json()["id"]
    assert admin.delete(f"/api/users/{agent_id}").json() == {"ok": True}
    assert agent.get("/api/tickets").status_code == 401
    r = client.post("/api/auth/login", json={"email": AGENT[0], "password": AGENT[1]})
    assert r.status_code == 403 and "deactivated" in r.json()["detail"]
    # switching the account off through PATCH ends the sessions too
    team = login(*TRANSFERS)
    team_id = team.get("/api/auth/me").json()["id"]
    assert admin.patch(f"/api/users/{team_id}", json={"is_active": False}).status_code == 200
    assert team.get("/api/auth/me").status_code == 401


# --------------------------------------------------------------------------- brute force

def test_unknown_email_and_wrong_password_look_the_same(client):
    wrong = client.post("/api/auth/login", json={"email": ADMIN[0], "password": "nope"})
    unknown = client.post("/api/auth/login", json={"email": "nobody@zain.local", "password": "nope"})
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json() == {"detail": "Invalid email or password"}
    assert client.post("/api/auth/login", json={"email": "", "password": ""}).status_code == 422
    assert client.post("/api/auth/login", json={"email": ADMIN[0]}).status_code == 422


def test_account_locks_after_repeated_wrong_passwords(client, login):
    cfg = get_config()
    for _ in range(cfg.login_max_attempts):
        assert client.post("/api/auth/login", json={"email": AGENT[0], "password": "guess"}).status_code == 401
    r = client.post("/api/auth/login", json={"email": AGENT[0], "password": AGENT[1]})
    assert r.status_code == 429 and "Too many" in r.json()["detail"], "the right password must not open a locked account"
    assert 0 < int(r.headers["retry-after"]) <= cfg.login_lock_minutes * 60 + 1
    assert client.post("/api/auth/login", json={"email": ADMIN[0], "password": ADMIN[1]}).status_code == 200  # others unaffected

    # the lock ends by itself
    with new_session() as s:
        user = s.exec(select(User).where(User.email == AGENT[0])).one()
        user.locked_until = utcnow() - timedelta(seconds=1)
        s.add(user)
        s.commit()
    assert client.post("/api/auth/login", json={"email": AGENT[0], "password": AGENT[1]}).status_code == 200

    # ... or an admin lifts it by setting a new password
    for _ in range(cfg.login_max_attempts):
        client.post("/api/auth/login", json={"email": AGENT[0], "password": "guess"})
    assert client.post("/api/auth/login", json={"email": AGENT[0], "password": AGENT[1]}).status_code == 429
    admin = login(*ADMIN)
    agent_id = next(u["id"] for u in admin.get("/api/users").json() if u["email"] == AGENT[0])
    assert admin.patch(f"/api/users/{agent_id}", json={"password": "Fresh-pass-2026"}).status_code == 200
    assert client.post("/api/auth/login", json={"email": AGENT[0], "password": "Fresh-pass-2026"}).status_code == 200


def test_a_good_login_resets_the_failure_count(client):
    cfg = get_config()
    for _ in range(2):
        for _ in range(cfg.login_max_attempts - 1):
            assert client.post("/api/auth/login", json={"email": AGENT[0], "password": "guess"}).status_code == 401
        assert client.post("/api/auth/login", json={"email": AGENT[0], "password": AGENT[1]}).status_code == 200


def test_one_address_cannot_spray_logins(client, monkeypatch):
    monkeypatch.setattr(get_config(), "login_ip_max_attempts", 3)
    for i in range(3):
        assert client.post("/api/auth/login", json={"email": f"user{i}@zain.local", "password": "guess"}).status_code == 401
    r = client.post("/api/auth/login", json={"email": ADMIN[0], "password": ADMIN[1]})
    assert r.status_code == 429 and int(r.headers["retry-after"]) > 0


# --------------------------------------------------------------------------- passwords

def test_passwords_are_stored_as_bcrypt_hashes_and_never_returned(client, login, monkeypatch):
    admin = login(*ADMIN)
    r = admin.post("/api/users", json={"email": "new@zain.local", "full_name": "New", "password": "S3cret-pass", "role": "agent"})
    assert r.status_code == 200 and "password" not in r.text
    listing = admin.get("/api/users").text
    assert "password" not in listing and "$2b$" not in listing
    with new_session() as s:
        stored = s.exec(select(User).where(User.email == "new@zain.local")).one().password_hash
    assert stored.startswith("$2b$") and "S3cret-pass" not in stored
    assert verify_password("S3cret-pass", stored) and not verify_password("s3cret-pass", stored)
    assert hash_password("S3cret-pass") != hash_password("S3cret-pass")  # salted

    # a hash made with a lower cost is upgraded at the next successful login
    monkeypatch.setattr(get_config(), "bcrypt_rounds", 5)
    assert client.post("/api/auth/login", json={"email": "new@zain.local", "password": "S3cret-pass"}).status_code == 200
    with new_session() as s:
        upgraded = s.exec(select(User).where(User.email == "new@zain.local")).one().password_hash
    assert upgraded.startswith("$2b$05$") and verify_password("S3cret-pass", upgraded)


def test_password_rules(client, login):
    admin = login(*ADMIN)
    base = {"email": "p@zain.local", "full_name": "P", "role": "agent"}
    assert admin.post("/api/users", json={**base, "password": "short"}).status_code == 422
    assert admin.post("/api/users", json={**base, "password": "x" * 73}).status_code == 422  # bcrypt would cut it
    assert admin.post("/api/users", json={**base, "password": "ك" * 40}).status_code == 422  # 80 bytes
    assert admin.post("/api/users", json={**base, "password": "x" * 72}).status_code == 200
    assert client.post("/api/auth/login", json={"email": "p@zain.local", "password": "x" * 72}).status_code == 200
    assert client.post("/api/auth/login", json={"email": "p@zain.local", "password": "x" * 71}).status_code == 401


# --------------------------------------------------------------------------- cross-site requests / headers

def test_cross_site_requests_are_refused(client, login):
    admin = login(*ADMIN)
    evil = {"Origin": "https://evil.example"}
    r = admin.put("/api/settings", json={"confidence_threshold": 0.1}, headers=evil)
    assert r.status_code == 403 and r.json() == {"detail": "Cross-site request refused"}
    assert admin.get("/api/settings").json()["confidence_threshold"] == 0.8  # nothing changed
    assert admin.post("/api/auth/logout", headers=evil).status_code == 403
    assert admin.post("/api/auth/logout", headers={"Origin": "null"}).status_code == 403
    assert admin.get("/api/auth/me").status_code == 200  # still signed in
    assert admin.get("/api/settings", headers=evil).status_code == 200  # reads change nothing

    same_host = {"Origin": "http://testserver"}
    assert admin.put("/api/settings", json={"confidence_threshold": 0.7}, headers=same_host).status_code == 200
    behind_proxy = {"Origin": "https://support.example.com", "X-Forwarded-Host": "support.example.com"}
    assert admin.put("/api/settings", json={"confidence_threshold": 0.75}, headers=behind_proxy).status_code == 200
    listed = {"Origin": get_config().allowed_origins[0]}
    assert admin.put("/api/settings", json={"confidence_threshold": 0.8}, headers=listed).status_code == 200
    lookalike = {"Origin": "http://testserver.evil.example"}
    assert admin.put("/api/settings", json={"confidence_threshold": 0.1}, headers=lookalike).status_code == 403


def test_security_headers(client):
    r = client.get("/api/health")
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["x-frame-options"] == "DENY"
    assert r.headers["cache-control"] == "no-store"
    assert client.get("/api/auth/config").json() == {"demo_login": False}  # demo accounts: development only


# --------------------------------------------------------------------------- configuration

def _config(**values) -> AppConfig:
    values.setdefault("jwt_secret", SECRET)
    return AppConfig(_env_file=None, **values)


def test_production_refuses_weak_or_missing_secrets(tmp_path):
    for bad in ("short", "change-me-in-production", "change-me-to-a-long-random-string", "dev-only-change-me-please-32-bytes-min"):
        with pytest.raises(ConfigError):
            _config(app_env="production", jwt_secret=bad)
    with pytest.raises(ConfigError):
        _config(app_env="production", jwt_secret="", jwt_secret_file="")
    assert _config(app_env="production", jwt_secret="k" * 32).jwt_secret == "k" * 32
    assert _config(app_env="development", jwt_secret="short").jwt_secret == "short"  # development may use its own value
    # ... but a placeholder copied from an example file is public knowledge: ignored, a random secret is used
    dev = _config(app_env="development", jwt_secret="change-me-to-a-long-random-string", jwt_secret_file=str(tmp_path / "dev"))
    assert dev.jwt_secret != "change-me-to-a-long-random-string" and len(dev.jwt_secret) >= 32

    # no secret given: a random one is created once and reused, never a value from the source code
    path = tmp_path / "keys" / "jwt_secret"
    first = _config(app_env="production", jwt_secret="", jwt_secret_file=str(path)).jwt_secret
    assert len(first) >= 32 and path.read_text(encoding="utf-8").strip() == first
    assert _config(app_env="production", jwt_secret="", jwt_secret_file=str(path)).jwt_secret == first
    other = _config(app_env="production", jwt_secret="", jwt_secret_file=str(tmp_path / "other")).jwt_secret
    assert other != first


def test_production_defaults_are_the_safe_ones():
    prod = _config(app_env="production")
    assert prod.cookie_secure is True and prod.seed_models is False and prod.demo_login is False
    dev = _config(app_env="development")
    assert dev.cookie_secure is False and dev.seed_models is True and dev.demo_login is True
    assert _config(app_env="development", seed_admin_password="Own-pass-1").demo_login is False
    assert _config(app_env="production", cookie_secure=False).cookie_secure is False  # plain-HTTP test deployment


def test_database_url_is_built_from_postgres_parts():
    cfg = _config(database_url="", postgres_host="db", postgres_user="zsp", postgres_password="p@ss:w/rd#1 x", postgres_db="support")
    url = make_url(cfg.database_url)
    assert (url.drivername, url.host, url.port, url.database) == ("postgresql+psycopg", "db", 5432, "support")
    assert url.password == "p@ss:w/rd#1 x" and "p@ss" not in cfg.database_label
    assert _config(database_url="sqlite:///./x.db", postgres_host="db").database_url == "sqlite:///./x.db"
    assert _config(database_url="").database_url == "sqlite:///./zsp.db"
