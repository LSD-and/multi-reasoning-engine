"""登录、登出与当前身份。"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from app.core.auth import check_credentials, current_username, issue_token
from app.core.config import Settings

router = APIRouter(prefix="/api/auth", tags=["auth"])


class LoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


class IdentityOut(BaseModel):
    authenticated: bool
    username: str | None = None


def _settings(request: Request) -> Settings:
    return request.app.state.settings


@router.get("/me", response_model=IdentityOut)
async def me(request: Request) -> IdentityOut:
    settings = _settings(request)
    username = current_username(request, settings)
    return IdentityOut(authenticated=username is not None, username=username)


@router.post("/login", response_model=IdentityOut)
async def login(payload: LoginIn, request: Request, response: Response) -> IdentityOut:
    settings = _settings(request)
    if not check_credentials(payload.username, payload.password, settings):
        raise HTTPException(status_code=401, detail="账号或密码不正确")

    response.set_cookie(
        key=settings.auth_cookie_name,
        value=issue_token(settings),
        max_age=settings.auth_session_days * 86400,
        httponly=True,
        samesite="lax",
        secure=settings.auth_cookie_secure,
        path="/",
    )
    return IdentityOut(authenticated=True, username=settings.auth_username)


@router.post("/logout")
async def logout(request: Request, response: Response) -> dict[str, bool]:
    settings = _settings(request)
    response.delete_cookie(settings.auth_cookie_name, path="/")
    return {"ok": True}
