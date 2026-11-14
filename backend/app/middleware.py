"""Request guard for the whole API (pure ASGI, so background tasks and streaming are unaffected).

1. Cross-site request check. A browser attaches the session cookie to requests another site triggers.
   `SameSite=Lax` already stops that for POST/PUT/PATCH/DELETE; this is the second lock: such a request
   is refused unless its `Origin` is the app itself or an origin listed in FRONTEND_ORIGIN.
   Requests without an `Origin` header (curl, scripts, tests) are not browser requests and pass.
2. Response headers that every API answer should carry.
"""
from __future__ import annotations

import json
from urllib.parse import urlsplit

from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
}


def _host_of(value: str) -> str:
    """'host[:port]' of an origin or a Host header, lower case, default ports removed."""
    value = value.strip().lower()
    parts = urlsplit(value if "://" in value else f"//{value}")
    host = parts.hostname or ""
    if ":" in host:  # IPv6 literal
        host = f"[{host}]"
    try:
        port = parts.port
    except ValueError:
        return ""
    if port is None or (parts.scheme == "http" and port == 80) or (parts.scheme == "https" and port == 443):
        return host
    return f"{host}:{port}"


class ApiGuardMiddleware:
    def __init__(self, app: ASGIApp, allowed_origins: list[str] | None = None) -> None:
        self.app = app
        self.allowed = {o.strip().rstrip("/").lower() for o in (allowed_origins or []) if o.strip()}

    def _same_site(self, origin: str, headers: Headers) -> bool:
        origin = origin.strip().rstrip("/").lower()
        if origin in self.allowed:
            return True
        origin_host = _host_of(origin)
        if not origin_host:
            return False
        # behind the Next.js proxy the host the browser used arrives as X-Forwarded-Host
        own_hosts = [headers.get("host", ""), *headers.get("x-forwarded-host", "").split(",")]
        return origin_host in {_host_of(h) for h in own_hosts if h.strip()}

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = Headers(scope=scope)
        origin = headers.get("origin")
        if scope["method"] not in SAFE_METHODS and origin is not None and not self._same_site(origin, headers):
            body = json.dumps({"detail": "Cross-site request refused"}).encode()
            await send({"type": "http.response.start", "status": 403, "headers": [
                (b"content-type", b"application/json"), (b"content-length", str(len(body)).encode()),
            ]})
            await send({"type": "http.response.body", "body": body})
            return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                out = MutableHeaders(scope=message)
                for name, value in SECURITY_HEADERS.items():
                    out.setdefault(name, value)
                # answers hold customer data and session state: no shared or browser cache keeps them
                out.setdefault("Cache-Control", "no-store")
            await send(message)

        await self.app(scope, receive, send_with_headers)
