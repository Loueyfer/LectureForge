from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.security import decode_access_token
from app.db.session import get_db
from app.models import Course, Generation, GenerationItem, Lecture, User

DB = Annotated[AsyncSession, Depends(get_db)]

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
CSRF_HEADER = "x-requested-with"


async def get_current_user(request: Request, db: DB) -> User:
    s = get_settings()
    token: str | None = None
    via_cookie = False
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        token = auth[7:].strip()
    elif s.cookie_name in request.cookies:
        token = request.cookies[s.cookie_name]
        via_cookie = True
    if not token:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not authenticated")
    # CSRF defence for cookie sessions: state-changing requests must carry a custom header,
    # which browsers never attach cross-site without a CORS preflight.
    if via_cookie and request.method not in SAFE_METHODS and not request.headers.get(CSRF_HEADER):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Missing CSRF header")
    user_id = decode_access_token(token)
    if user_id is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or expired session")
    user = await db.get(User, user_id)
    if user is None or not user.is_active:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid session")
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


def _not_found(what: str) -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, f"{what} not found")


# Ownership helpers: a resource that belongs to someone else is reported as "not found"
# so that IDs of other users' data cannot be probed.
async def owned_course(db: AsyncSession, user: User, course_id: uuid.UUID) -> Course:
    c = await db.get(Course, course_id)
    if c is None or c.owner_id != user.id:
        raise _not_found("Course")
    return c


async def owned_lecture(db: AsyncSession, user: User, lecture_id: uuid.UUID) -> Lecture:
    lec = await db.get(Lecture, lecture_id)
    if lec is None or lec.owner_id != user.id:
        raise _not_found("Lecture")
    return lec


async def owned_generation(db: AsyncSession, user: User, generation_id: uuid.UUID) -> Generation:
    g = await db.get(Generation, generation_id)
    if g is None or g.owner_id != user.id:
        raise _not_found("Generation")
    return g


async def owned_item(db: AsyncSession, user: User, item_id: uuid.UUID) -> tuple[GenerationItem, Generation]:
    item = await db.get(GenerationItem, item_id)
    if item is None:
        raise _not_found("Item")
    gen = await db.get(Generation, item.generation_id)
    if gen is None or gen.owner_id != user.id:
        raise _not_found("Item")
    return item, gen
