"""浏览器会话鉴权：HMAC 签名的 HttpOnly Cookie，不引入额外依赖。"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from typing import Any

from starlette.requests import Request

from app.core.config import Settings


def _secret(settings: Settings) -> bytes:
    raw = settings.auth_secret.strip() or f"multi-auth::{settings.auth_password}"
    return hashlib.sha256(raw.encode("utf-8")).digest()


def issue_token(settings: Settings) -> str:
    payload = {
        "u": settings.auth_username,
        "exp": int(time.time() + settings.auth_session_days * 86400),
    }
    raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    data = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    signature = hmac.new(
        _secret(settings), data.encode("ascii"), hashlib.sha256
    ).hexdigest()
    return f"{data}.{signature}"


def verify_token(token: str | None, settings: Settings) -> str | None:
    if not token or "." not in token:
        return None
    data, signature = token.rsplit(".", 1)
    expected = hmac.new(
        _secret(settings), data.encode("ascii"), hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(signature, expected):
        return None
    try:
        padding = "=" * (-len(data) % 4)
        payload: dict[str, Any] = json.loads(
            base64.urlsafe_b64decode(data + padding).decode("utf-8")
        )
        expires = int(payload.get("exp") or 0)
    except (ValueError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    if expires < time.time():
        return None
    username = str(payload.get("u") or "")
    if not username or username != settings.auth_username:
        return None
    return username


def current_username(request: Request, settings: Settings) -> str | None:
    if not settings.auth_enabled:
        return settings.auth_username
    return verify_token(request.cookies.get(settings.auth_cookie_name), settings)


def check_credentials(username: str, password: str, settings: Settings) -> bool:
    user_ok = hmac.compare_digest(
        username.strip().encode("utf-8"), settings.auth_username.encode("utf-8")
    )
    pass_ok = hmac.compare_digest(
        password.encode("utf-8"), settings.auth_password.encode("utf-8")
    )
    return user_ok and pass_ok
