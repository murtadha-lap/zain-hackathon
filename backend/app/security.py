"""Passwords (bcrypt) and session tokens (JWT bound to a server-side session row).

A token is only accepted while its `auth_sessions` row exists, is not revoked and has not expired, so
logging out, deactivating a user or changing a password ends the session immediately, even for a
token that was copied before.
"""
from __future__ import annotations

import secrets
import threading
import time
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
from functools import lru_cache

import bcrypt
import jwt
from sqlmodel import Session, select

from .config import get_config
from .models import AuthSession, User, utcnow

COOKIE_NAME = "zsp_token"
ALGORITHM = "HS256"
TOKEN_TYPE = "access"  # noqa: S105 (a claim value, not a secret)
CLOCK_LEEWAY_S = 10
REQUIRED_CLAIMS = ["exp", "iat", "nbf", "iss", "sub", "sid"]


def as_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


# --------------------------------------------------------------------------- passwords

def hash_password(password: str) -> str:
    salt = bcrypt.gensalt(rounds=get_config().bcrypt_rounds)
    return bcrypt.hashpw(password.encode("utf-8")[:72], salt).decode("ascii")


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode("utf-8")[:72], password_hash.encode("ascii"))
    except (ValueError, TypeError):
        return False


def needs_rehash(password_hash: str) -> bool:
    """True when the hash was made with a lower cost than the configured one (upgraded at the next login)."""
    try:
        return int(password_hash.split("$")[2]) < get_config().bcrypt_rounds
    except (IndexError, ValueError):
        return True


@lru_cache
def _dummy_hash() -> str:
    return hash_password(secrets.token_urlsafe(16))


def burn_password_check(password: str) -> None:
    """Spend the same time as a real check, so an unknown email answers as slowly as a wrong password."""
    verify_password(password, _dummy_hash())


# --------------------------------------------------------------------------- tokens

def create_token(user_id: int, session_id: str, expires_at: datetime) -> str:
    cfg = get_config()
    now = int(utcnow().timestamp())
    payload = {
        "iss": cfg.jwt_issuer,
        "sub": str(user_id),
        "sid": session_id,
        "typ": TOKEN_TYPE,
        "iat": now,
        "nbf": now,
        "exp": int(as_utc(expires_at).timestamp()),
    }
    return jwt.encode(payload, cfg.jwt_secret, algorithm=ALGORITHM)


def decode_token(token: str) -> dict | None:
    """Claims of a well-formed, correctly signed, unexpired session token; None for anything else."""
    cfg = get_config()
    try:
        payload = jwt.decode(
            token, cfg.jwt_secret, algorithms=[ALGORITHM], issuer=cfg.jwt_issuer, leeway=CLOCK_LEEWAY_S,
            options={"require": REQUIRED_CLAIMS},
        )
    except jwt.PyJWTError:
        return None
    if payload.get("typ") != TOKEN_TYPE or not isinstance(payload.get("sid"), str):
        return None
    return payload


def set_auth_cookie(response, token: str, expires_at: datetime) -> None:
    cfg = get_config()
    response.set_cookie(
        COOKIE_NAME,
        token,
        max_age=max(0, int((as_utc(expires_at) - utcnow()).total_seconds())),
        httponly=True,
        samesite="lax",
        secure=bool(cfg.cookie_secure),
        path="/",
    )


def clear_auth_cookie(response) -> None:
    cfg = get_config()
    response.delete_cookie(COOKIE_NAME, path="/", httponly=True, samesite="lax", secure=bool(cfg.cookie_secure))


# --------------------------------------------------------------------------- sessions

def start_session(db: Session, user: User, user_agent: str = "", ip: str = "") -> tuple[str, AuthSession]:
    """Create the session row and its first token. The caller commits."""
    cfg = get_config()
    now = utcnow()
    row = AuthSession(
        id=secrets.token_urlsafe(32), user_id=user.id, created_at=now,
        expires_at=now + timedelta(minutes=cfg.jwt_expire_minutes),
        user_agent=(user_agent or "")[:255], ip=(ip or "")[:64],
    )
    db.add(row)
    # housekeeping: a user's dead sessions go when they sign in again
    for old in db.exec(select(AuthSession).where(AuthSession.user_id == user.id)).all():
        if old.revoked_at is not None or as_utc(old.expires_at) <= now:
            db.delete(old)
    return create_token(user.id, row.id, row.expires_at), row


def renewed_expiry(row: AuthSession, token_exp: int) -> datetime | None:
    """New expiry when the token is past half its life and the session may still be extended, else None."""
    cfg = get_config()
    now = utcnow()
    lifetime = timedelta(minutes=cfg.jwt_expire_minutes)
    if datetime.fromtimestamp(token_exp, timezone.utc) - now > lifetime / 2:
        return None
    hard_stop = as_utc(row.created_at) + timedelta(days=cfg.session_max_days)
    new_exp = min(now + lifetime, hard_stop)
    return new_exp if new_exp > as_utc(row.expires_at) + timedelta(seconds=60) else None


def revoke_session(db: Session, session_id: str) -> None:
    row = db.get(AuthSession, session_id)
    if row is not None and row.revoked_at is None:
        row.revoked_at = utcnow()
        db.add(row)


def revoke_user_sessions(db: Session, user_id: int, keep: str | None = None) -> int:
    """End every session of a user (password changed, account deactivated), except `keep`. The caller commits."""
    rows = db.exec(select(AuthSession).where(AuthSession.user_id == user_id, AuthSession.revoked_at.is_(None))).all()
    rows = [r for r in rows if r.id != keep]
    now = utcnow()
    for row in rows:
        row.revoked_at = now
        db.add(row)
    return len(rows)


# --------------------------------------------------------------------------- login throttling

class AttemptLimiter:
    """Sliding-window counter per key, in memory (one backend process serves the app)."""

    def __init__(self) -> None:
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def retry_after(self, key: str, limit: int, window_s: int) -> int:
        """Record one attempt. 0 when it is allowed, else the seconds until the next one is."""
        now = time.monotonic()
        with self._lock:
            hits = self._hits[key]
            while hits and now - hits[0] >= window_s:
                hits.popleft()
            if len(hits) >= limit:
                return max(1, int(window_s - (now - hits[0])) + 1)
            hits.append(now)
            if len(self._hits) > 10_000:  # bound memory under an address-spraying attack
                for k in [k for k, v in self._hits.items() if not v or now - v[-1] >= window_s]:
                    del self._hits[k]
            return 0

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


login_limiter = AttemptLimiter()
