from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlmodel import Session, select

from ..config import get_config
from ..db import get_session
from ..deps import _token_from_request, client_ip, get_current_user
from ..enums import STAFF_ROLES
from ..logging_utils import get_logger
from ..models import User, utcnow
from ..schemas import AuthConfigOut, LoginIn, OkResponse, UserOut
from ..security import (
    as_utc,
    burn_password_check,
    clear_auth_cookie,
    decode_token,
    hash_password,
    login_limiter,
    needs_rehash,
    revoke_session,
    set_auth_cookie,
    start_session,
    verify_password,
)
from ..serializers import user_out_s

router = APIRouter(prefix="/api/auth", tags=["auth"])
log = get_logger("auth")

BAD_CREDENTIALS = "Invalid email or password"


def _too_many(retry_after_s: int) -> HTTPException:
    minutes = max(1, -(-retry_after_s // 60))
    return HTTPException(429, f"Too many sign-in attempts. Try again in {minutes} minute{'s' if minutes != 1 else ''}.",
                         headers={"Retry-After": str(retry_after_s)})


@router.get("/config", response_model=AuthConfigOut)
def auth_config():
    """Public: what the login page may show. Demo accounts exist only in development."""
    return {"demo_login": get_config().demo_login}


@router.post("/login", response_model=UserOut)
def login(body: LoginIn, request: Request, response: Response, session: Session = Depends(get_session)):
    cfg = get_config()
    ip = client_ip(request)
    wait = login_limiter.retry_after(f"ip:{ip}", cfg.login_ip_max_attempts, cfg.login_ip_window_s)
    if wait:
        log.warning("login throttled for address %s", ip)
        raise _too_many(wait)

    response.headers["Cache-Control"] = "no-store"
    user = session.exec(select(User).where(User.email == body.email.strip().lower())).first()
    if user is None:
        burn_password_check(body.password)
        raise HTTPException(401, BAD_CREDENTIALS)

    now = utcnow()
    if user.locked_until is not None and as_utc(user.locked_until) > now:
        burn_password_check(body.password)
        raise _too_many(int((as_utc(user.locked_until) - now).total_seconds()) + 1)

    if not verify_password(body.password, user.password_hash):
        user.failed_logins = (user.failed_logins or 0) + 1
        if user.failed_logins >= cfg.login_max_attempts:
            user.failed_logins = 0
            user.locked_until = now + timedelta(minutes=cfg.login_lock_minutes)
            log.warning("account %s locked for %d minutes after repeated wrong passwords", user.id, cfg.login_lock_minutes)
        session.add(user)
        session.commit()
        raise HTTPException(401, BAD_CREDENTIALS)

    if user.role not in STAFF_ROLES:
        raise HTTPException(403, "Customers contact support through the Telegram bot")
    if not user.is_active:
        raise HTTPException(403, "Account is deactivated")

    user.failed_logins, user.locked_until = 0, None
    if needs_rehash(user.password_hash):
        user.password_hash = hash_password(body.password)
    session.add(user)
    token, row = start_session(session, user, request.headers.get("user-agent", ""), ip)
    session.commit()
    set_auth_cookie(response, token, row.expires_at)
    return user_out_s(session, user)


@router.post("/logout", response_model=OkResponse)
def logout(request: Request, response: Response, session: Session = Depends(get_session)):
    """Ends the session on the server, so the token stops working even if it was copied."""
    token, _ = _token_from_request(request)
    payload = decode_token(token) if token else None
    if payload is not None:
        revoke_session(session, payload["sid"])
        session.commit()
    clear_auth_cookie(response)
    response.headers["Cache-Control"] = "no-store"
    return {"ok": True}


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(get_current_user), session: Session = Depends(get_session)):
    return user_out_s(session, user)
