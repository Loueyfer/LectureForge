from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, Response, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.api.deps import DB, CurrentUser
from app.core.config import get_settings
from app.core.ratelimit import limiter
from app.core.security import create_access_token, hash_password, needs_rehash, verify_password
from app.models import User
from app.schemas import LoginIn, RegisterIn, TokenOut, UserOut, UserUpdate

router = APIRouter(prefix="/auth", tags=["auth"])
_DUMMY_HASH = hash_password("timing-equaliser-password-1")


def _set_session(response: Response, token: str) -> None:
    s = get_settings()
    response.set_cookie(
        s.cookie_name, token, max_age=s.access_token_expire_minutes * 60, httponly=True,
        secure=s.cookie_secure, samesite="lax", path="/",
    )


@router.post("/register", response_model=TokenOut, status_code=201)
@limiter.limit(lambda: get_settings().rate_limit_auth)
async def register(request: Request, response: Response, body: RegisterIn, db: DB) -> TokenOut:
    email = body.email.lower().strip()
    if await db.scalar(select(func.count()).select_from(User).where(User.email == email)):
        raise HTTPException(status.HTTP_409_CONFLICT, "An account with this email already exists")
    user = User(email=email, password_hash=hash_password(body.password), full_name=body.full_name.strip(),
                institution=body.institution.strip(), locale=body.locale)
    db.add(user)
    try:
        await db.commit()
    except IntegrityError as e:
        await db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "An account with this email already exists") from e
    token = create_access_token(user.id)
    _set_session(response, token)
    return TokenOut(access_token=token, user=UserOut.model_validate(user))


@router.post("/login", response_model=TokenOut)
@limiter.limit(lambda: get_settings().rate_limit_auth)
async def login(request: Request, response: Response, body: LoginIn, db: DB) -> TokenOut:
    user = await db.scalar(select(User).where(User.email == body.email.lower().strip()))
    if user is None:
        verify_password(body.password, _DUMMY_HASH)  # equalise timing to prevent account enumeration
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid email or password")
    if not verify_password(body.password, user.password_hash) or not user.is_active:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid email or password")
    if needs_rehash(user.password_hash):
        user.password_hash = hash_password(body.password)
        await db.commit()
    token = create_access_token(user.id)
    _set_session(response, token)
    return TokenOut(access_token=token, user=UserOut.model_validate(user))


@router.post("/logout", status_code=204)
async def logout(response: Response) -> Response:
    s = get_settings()
    response.delete_cookie(s.cookie_name, path="/")
    response.status_code = 204
    return response


@router.get("/me", response_model=UserOut)
async def me(user: CurrentUser) -> User:
    return user


@router.patch("/me", response_model=UserOut)
async def update_me(body: UserUpdate, user: CurrentUser, db: DB) -> User:
    for k, v in body.model_dump(exclude_none=True).items():
        setattr(user, k, v)
    await db.commit()
    await db.refresh(user)
    return user
