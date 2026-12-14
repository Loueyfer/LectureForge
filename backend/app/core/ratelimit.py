"""API rate limiting (slowapi). Keyed by authenticated user when possible, otherwise client IP."""

from __future__ import annotations

from slowapi import Limiter
from slowapi.util import get_remote_address
from starlette.requests import Request

from app.core.config import get_settings
from app.core.security import decode_access_token


def _key(request: Request) -> str:
    s = get_settings()
    token = request.cookies.get(s.cookie_name)
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        token = auth[7:]
    if token:
        uid = decode_access_token(token)
        if uid:
            return f"user:{uid}"
    return f"ip:{get_remote_address(request)}"


limiter = Limiter(
    key_func=_key,
    default_limits=[get_settings().rate_limit_default],
    enabled=get_settings().env != "test",
)
