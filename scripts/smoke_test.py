#!/usr/bin/env python3
"""Smoke test of a running deployment, through its public URL (browser -> Next.js -> FastAPI -> database).

CI runs it against the Docker image; it works the same against a local dev setup:

    python scripts/smoke_test.py --base-url http://localhost:3000 \
        --admin-password ... --agent-password ... --team-password ... --production

Standard library only. Exits 0 when every check passes, 1 otherwise.
"""
from __future__ import annotations

import argparse
import http.cookiejar
import json
import sys
import time
import urllib.error
import urllib.request

EVIL_ORIGIN = "https://evil.example"


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):  # report 3xx instead of following it
        return None


class Browser:
    """One cookie jar, like one browser profile."""

    def __init__(self, base_url: str) -> None:
        self.base = base_url.rstrip("/")
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar), NoRedirect)

    def request(self, method: str, path: str, body: dict | None = None, headers: dict | None = None):
        """(status, headers, parsed JSON or text)."""
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.base + path, data=data, method=method)
        if data is not None:
            req.add_header("Content-Type", "application/json")
        for key, value in (headers or {}).items():
            req.add_header(key, value)
        try:
            with self.opener.open(req, timeout=30) as resp:
                status, resp_headers, raw = resp.status, resp.headers, resp.read()
        except urllib.error.HTTPError as e:
            status, resp_headers, raw = e.code, e.headers, e.read()
        text = raw.decode("utf-8", "replace")
        try:
            return status, resp_headers, json.loads(text)
        except ValueError:
            return status, resp_headers, text

    def get(self, path: str, **kw):
        return self.request("GET", path, **kw)

    def post(self, path: str, body: dict | None = None, **kw):
        return self.request("POST", path, body if body is not None else {}, **kw)

    def cookie(self, name: str) -> str | None:
        return next((c.value for c in self.jar if c.name == name), None)


class Checks:
    def __init__(self) -> None:
        self.failed: list[str] = []
        self.passed = 0

    def check(self, ok: bool, what: str, detail: object = "") -> bool:
        if ok:
            self.passed += 1
            print(f"  ok    {what}")
        else:
            self.failed.append(what)
            print(f"  FAIL  {what}  {str(detail)[:400]}")
        return ok


def wait_until_healthy(base_url: str, timeout_s: int) -> bool:
    browser = Browser(base_url)
    deadline = time.monotonic() + timeout_s
    last: object = ""
    while time.monotonic() < deadline:
        try:
            status, _, body = browser.get("/api/health")
            if status == 200 and isinstance(body, dict) and body.get("status") == "ok":
                return True
            last = (status, body)
        except OSError as e:  # connection refused while the container starts
            last = e
        time.sleep(2)
    print(f"not healthy after {timeout_s}s: {last}")
    return False


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base-url", default="http://localhost:3000")
    ap.add_argument("--admin-password", default="Admin123!")
    ap.add_argument("--agent-password", default="Agent123!")
    ap.add_argument("--team-password", default="Team123!")
    ap.add_argument("--expect-tickets", type=int, default=200, help="example tickets the seed must have created")
    ap.add_argument("--production", action="store_true",
                    help="expect the production seed: no model rows, no demo logins, exactly the 3 default users")
    ap.add_argument("--wait", type=int, default=120, help="seconds to wait for the app to become healthy")
    args = ap.parse_args()

    c = Checks()
    base = args.base_url.rstrip("/")
    print(f"Smoke test of {base}")
    if not wait_until_healthy(base, args.wait):
        return 1

    anon = Browser(base)
    print("\nPublic surface")
    status, headers, body = anon.get("/api/health")
    c.check(status == 200 and body.get("db") == "ok", "health: API and database answer", body)
    c.check(headers.get("X-Content-Type-Options") == "nosniff" and headers.get("Cache-Control") == "no-store",
            "API answers carry the security headers", dict(headers))
    status, headers, body = anon.get("/login")
    c.check(status == 200 and "<html" in str(body).lower(), "the login page is served", status)
    c.check(headers.get("X-Frame-Options") == "DENY", "pages cannot be framed (X-Frame-Options)", dict(headers))
    status, headers, _ = anon.get("/app/admin")
    c.check(status in (302, 307) and "/login" in (headers.get("Location") or ""),
            "the app redirects to /login without a session", (status, headers.get("Location")))
    status, _, body = anon.get("/api/auth/config")
    c.check(status == 200 and body == {"demo_login": not args.production}, "demo logins are offered only in development", body)
    for path in ("/api/tickets", "/api/users", "/api/settings", "/api/export/tickets.csv"):
        status, _, _ = anon.get(path)
        c.check(status == 401, f"anonymous GET {path} is refused", status)
    if args.production:
        for path in ("/openapi.json", "/docs", "/api/openapi.json"):
            status, _, _ = anon.get(path)
            c.check(status == 404, f"the API description is not published ({path})", status)
        for password in ("Admin123!", "admin"):
            if password != args.admin_password:
                status, _, _ = anon.post("/api/auth/login", {"email": "admin@zain.local", "password": password})
                c.check(status == 401, "a well-known password does not open the admin account", status)

    print("\nSign-in")
    status, _, body = anon.post("/api/auth/login", {"email": "admin@zain.local", "password": args.admin_password + "x"})
    c.check(status == 401 and body == {"detail": "Invalid email or password"}, "a wrong password is refused", (status, body))
    users = {}
    for email, password, role in (("admin@zain.local", args.admin_password, "admin"),
                                  ("agent@zain.local", args.agent_password, "agent"),
                                  ("transfers@zain.local", args.team_password, "team_member")):
        browser = Browser(base)
        status, headers, body = browser.post("/api/auth/login", {"email": email, "password": password}, headers={"Origin": base})
        cookie = (headers.get("Set-Cookie") or "").lower()
        ok = c.check(status == 200 and isinstance(body, dict) and body.get("role") == role, f"{email} signs in as {role}", (status, body))
        if not ok:
            continue
        c.check("httponly" in cookie and "samesite=lax" in cookie, f"{role}: the session cookie is HttpOnly and SameSite", cookie[-80:])
        c.check("password" not in json.dumps(body), f"{role}: the answer holds no password field", body)
        status, _, me = browser.get("/api/auth/me")
        c.check(status == 200 and me.get("email") == email, f"{role}: the session works", (status, me))
        users[role] = browser
    if len(users) < 3:
        print("\nsign-in failed, stopping here")
        return 1
    admin, agent, team = users["admin"], users["agent"], users["team_member"]

    print("\nSeeded data")
    status, _, tickets = admin.get("/api/tickets?page_size=5")
    c.check(status == 200 and tickets.get("total") == args.expect_tickets, f"{args.expect_tickets} example tickets", tickets.get("total"))
    status, _, waiting = admin.get("/api/tickets?status=new&source=live&page_size=1")
    c.check(waiting.get("total") == args.expect_tickets, "all of them wait for triage (status new)", waiting.get("total"))
    first = (tickets.get("items") or [{}])[0]
    status, _, detail = admin.get(f"/api/tickets/{first.get('id')}")
    c.check(status == 200 and len(detail.get("text", "")) >= 5 and detail.get("channel") == "telegram", "a ticket opens with its text", status)
    status, _, teams = admin.get("/api/teams")
    c.check(status == 200 and len(teams) == 7, "7 departments", len(teams) if isinstance(teams, list) else teams)
    c.check({t["key"]: t["member_count"] for t in teams}.get("transfers") == 1, "the team user belongs to Transfers", teams)
    status, _, rules = admin.get("/api/routing")
    c.check(status == 200 and len(rules) == 9, "9 routing rules", rules)
    status, _, settings = admin.get("/api/settings")
    prompt = settings.get("system_prompt", "") if isinstance(settings, dict) else ""
    c.check("{created_at}" in prompt and "JSON" in prompt, "the triage prompt is stored", prompt[:80])
    status, _, staff = admin.get("/api/users")
    emails = sorted(u["email"] for u in staff if u["role"] != "customer") if isinstance(staff, list) else staff
    status, _, models = admin.get("/api/models")
    status, _, telegram = admin.get("/api/telegram")
    c.check(telegram.get("token_set") is False and telegram.get("enabled") is False, "no Telegram bot token is seeded", telegram)
    if args.production:
        c.check(emails == ["admin@zain.local", "agent@zain.local", "transfers@zain.local"], "exactly the 3 default users", emails)
        c.check(models == [], "no model rows are seeded", models)
    status, _, overview = admin.get("/api/stats/overview")
    c.check(status == 200 and overview.get("tickets_total") == args.expect_tickets and overview.get("live_waiting") == args.expect_tickets,
            "the admin dashboard counts them", (status, overview.get("tickets_total") if isinstance(overview, dict) else overview))
    status, _, csv_text = admin.get("/api/export/tickets.csv")
    c.check(status == 200 and len(str(csv_text).splitlines()) > args.expect_tickets, "the CSV export contains every ticket", status)

    print("\nRoles")
    for path in ("/api/users", "/api/stats/overview", "/api/telegram", "/api/batches"):
        status, _, _ = agent.get(path)
        c.check(status == 403, f"agent: GET {path} is admin-only", status)
    status, _, mine = team.get("/api/tickets")
    c.check(status == 200 and mine.get("total") == 0, "team member: sees only the team queue (empty until triage)", mine)
    status, _, _ = team.post("/api/tickets/triage-waiting")
    c.check(status == 403, "team member: cannot start triage", status)
    status, _, stats = agent.get("/api/stats/me")
    c.check(status == 200 and stats.get("new_waiting") == args.expect_tickets, "agent: sees the waiting count", stats)

    print("\nSession security")
    status, _, body = admin.request("PUT", "/api/settings", {"confidence_threshold": 0.01}, headers={"Origin": EVIL_ORIGIN})
    c.check(status == 403, "a request from another site is refused", (status, body))
    status, _, body = admin.request("PUT", "/api/settings", {"confidence_threshold": settings.get("confidence_threshold", 0.8)},
                                    headers={"Origin": base})
    c.check(status == 200, "the same request from the app itself is accepted", (status, body))
    token = agent.cookie("zsp_token")
    status, _, _ = agent.post("/api/auth/logout", headers={"Origin": base})
    c.check(status == 200, "agent signs out", status)
    status, _, _ = Browser(base).get("/api/auth/me", headers={"Cookie": f"zsp_token={token}"})
    c.check(status == 401, "the old session token is dead after sign-out", status)
    status, _, _ = Browser(base).get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
    c.check(status == 401, "... also as a bearer token", status)
    status, _, _ = admin.get("/api/auth/me")
    c.check(status == 200, "other sessions are unaffected", status)

    print(f"\n{c.passed} passed, {len(c.failed)} failed")
    for what in c.failed:
        print(f"  FAILED: {what}")
    return 1 if c.failed else 0


if __name__ == "__main__":
    sys.exit(main())
