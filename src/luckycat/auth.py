"""会话：HttpOnly Cookie + HMAC。

两种登录方式共用同一种会话：
- 邮箱验证码（见 `luckycat.accounts`）：多用户，每人一套数据；
- 用户名密码（凭据来自环境变量）：站长的应急入口，登录后就是站长。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from typing import Any

from . import tenant

COOKIE_NAME = "luckycat_session"
SESSION_TTL_S = 60 * 60 * 24 * 14  # 14 天


def auth_disabled() -> bool:
    return os.environ.get("LUCKYCAT_AUTH_DISABLED", "").strip() == "1"


def password_login_configured() -> bool:
    if auth_disabled():
        return False
    user = (os.environ.get("LUCKYCAT_AUTH_USER") or "").strip()
    pwd = (os.environ.get("LUCKYCAT_AUTH_PASSWORD") or "").strip()
    ph = (os.environ.get("LUCKYCAT_AUTH_PASSWORD_HASH") or "").strip()
    secret = (os.environ.get("LUCKYCAT_AUTH_SECRET") or "").strip()
    return bool(user and secret and (pwd or ph))


def email_login_configured() -> bool:
    if auth_disabled():
        return False
    from .accounts import email_login_enabled

    return email_login_enabled()


def guest_login_enabled() -> bool:
    """游客体验：不注册先进来看看。

    默认跟着邮箱登录走（开了多用户就能当游客）；`LUCKYCAT_GUEST_LOGIN=0` 关掉，
    `=1` 在只有密码登录时也打开。
    """
    if auth_disabled() or not (os.environ.get("LUCKYCAT_AUTH_SECRET") or "").strip():
        return False
    flag = (os.environ.get("LUCKYCAT_GUEST_LOGIN") or "").strip().lower()
    if flag in ("0", "false", "off", "no"):
        return False
    if flag in ("1", "true", "on", "yes"):
        return auth_configured()
    return email_login_configured()


def auth_configured() -> bool:
    """任一种登录方式可用就要求登录；都没配时不拦（本地开发）。"""
    return password_login_configured() or email_login_configured()


def _secret() -> bytes:
    s = (os.environ.get("LUCKYCAT_AUTH_SECRET") or "").strip()
    if not s:
        raise RuntimeError("LUCKYCAT_AUTH_SECRET missing")
    return s.encode("utf-8")


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _b64url_decode(data: str) -> bytes:
    pad = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + pad)


def hash_password(password: str, *, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 120_000)
    return f"pbkdf2_sha256$120000${_b64url(salt)}${_b64url(dk)}"


def verify_password(password: str, encoded: str) -> bool:
    try:
        algo, rounds_s, salt_b64, hash_b64 = encoded.split("$", 3)
        if algo != "pbkdf2_sha256":
            return False
        rounds = int(rounds_s)
        salt = _b64url_decode(salt_b64)
        expect = _b64url_decode(hash_b64)
        got = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, rounds)
        return hmac.compare_digest(got, expect)
    except Exception:  # noqa: BLE001
        return False


def _stored_password_ok(password: str) -> bool:
    ph = (os.environ.get("LUCKYCAT_AUTH_PASSWORD_HASH") or "").strip()
    if ph:
        return verify_password(password, ph)
    plain = (os.environ.get("LUCKYCAT_AUTH_PASSWORD") or "").strip()
    if not plain:
        return False
    return hmac.compare_digest(password, plain)


def authenticate(username: str, password: str) -> bool:
    if not password_login_configured():
        return False
    expect_user = (os.environ.get("LUCKYCAT_AUTH_USER") or "").strip()
    if not hmac.compare_digest(username.strip(), expect_user):
        # 仍做一次假校验，降低时序差异
        _stored_password_ok(password or "x")
        return False
    return _stored_password_ok(password)


def issue_session(
    username: str,
    *,
    user_id: str = tenant.OWNER,
    role: str = "owner",
    ttl_s: int | None = None,
) -> str:
    payload = {
        "u": username,
        "uid": user_id,
        "r": role,
        "iat": int(time.time()),
        "exp": int(time.time()) + (ttl_s or SESSION_TTL_S),
        "n": secrets.token_hex(8),
    }
    body = _b64url(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    sig = hmac.new(_secret(), body.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{body}.{sig}"


def parse_session(token: str | None) -> dict[str, Any] | None:
    if not token or "." not in token:
        return None
    try:
        body, sig = token.rsplit(".", 1)
        expect = hmac.new(_secret(), body.encode("ascii"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expect):
            return None
        payload = json.loads(_b64url_decode(body).decode("utf-8"))
        if int(payload.get("exp") or 0) < int(time.time()):
            return None
        user = str(payload.get("u") or "")
        if not user:
            return None
        # 没有 uid 的是多用户之前签发的会话，那时只有站长一个人
        uid = str(payload.get("uid") or tenant.OWNER)
        if not tenant.valid_id(uid):
            return None
        role = tenant.role_of(uid)
        return {"username": user, "user_id": uid, "role": role, "exp": payload.get("exp")}
    except Exception:  # noqa: BLE001
        return None


def cookie_kwargs(*, clear: bool = False, max_age: int | None = None) -> dict[str, Any]:
    secure = (os.environ.get("LUCKYCAT_AUTH_COOKIE_SECURE") or "1").strip() != "0"
    kw: dict[str, Any] = {
        "key": COOKIE_NAME,
        "httponly": True,
        "samesite": "lax",
        "secure": secure,
        "path": "/",
    }
    if clear:
        kw["value"] = ""
        kw["max_age"] = 0
    else:
        kw["max_age"] = max_age or SESSION_TTL_S
    return kw
