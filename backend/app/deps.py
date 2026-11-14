from collections.abc import Callable

from fastapi import Depends, HTTPException, Request, Response, status
from sqlmodel import Session

from .db import get_session
from .enums import STAFF_ROLES
from .models import AuthSession, User, utcnow
from .security import COOKIE_NAME, as_utc, create_token, decode_token, renewed_expiry, set_auth_cookie

SessionDep = Depends(get_session)

INVALID_SESSION = "Invalid or expired session"


def _token_from_request(request: Request) -> tuple[str | None, bool]:
    """(token, came_from_cookie). An Authorization header wins over the cookie (scripts and tests)."""
    auth = request.headers.get("authorization")
    if auth and auth.lower().startswith("bearer "):
        return auth[7:].strip() or None, False
    return request.cookies.get(COOKIE_NAME), True


def client_ip(request: Request) -> str:
    """Caller address. Behind the bundled Next.js proxy uvicorn sets it from X-Forwarded-For (--proxy-headers)."""
    return request.client.host if request.client else ""


def get_current_user(request: Request, response: Response, session: Session = Depends(get_session)) -> User:
    token, from_cookie = _token_from_request(request)
    if not token:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not logged in")
    payload = decode_token(token)
    if payload is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, INVALID_SESSION)
    row = session.get(AuthSession, payload["sid"])
    if (
        row is None
        or row.revoked_at is not None
        or as_utc(row.expires_at) <= utcnow()
        or str(row.user_id) != payload["sub"]
    ):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, INVALID_SESSION)
    user = session.get(User, row.user_id)
    # the role comes from the database on every request, never from the token
    if user is None or not user.is_active or user.role not in STAFF_ROLES:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, INVALID_SESSION)
    request.state.auth_session_id = row.id
    if from_cookie:
        new_exp = renewed_expiry(row, payload["exp"])
        if new_exp is not None:  # the user is active: slide the session forward
            row.expires_at = new_exp
            session.add(row)
            session.commit()
            set_auth_cookie(response, create_token(user.id, row.id, new_exp), new_exp)
    return user


def require_roles(*roles: str) -> Callable[..., User]:
    allowed = set(roles)

    def dep(user: User = Depends(get_current_user)) -> User:
        if user.role not in allowed:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Not allowed for your role")
        return user

    return dep


require_staff = require_roles(*STAFF_ROLES)
require_admin = require_roles("admin")
