"""单操作员会话登录：HttpOnly Cookie + HMAC（凭据来自环境变量）。"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from typing import Any

COOKIE_NAME = "luckycat_session"
SESSION_TTL_S = 60 * 60 * 24 * 14  # 14 天


def auth_disabled() -> bool:
    return os.environ.get("LUCKYCAT_AUTH_DISABLED", "").strip() == "1"


def auth_configured() -> bool:
    if auth_disabled():
        return False
    user = (os.environ.get("LUCKYCAT_AUTH_USER") or "").strip()
    pwd = (os.environ.get("LUCKYCAT_AUTH_PASSWORD") or "").strip()
    ph = (os.environ.get("LUCKYCAT_AUTH_PASSWORD_HASH") or "").strip()
    secret = (os.environ.get("LUCKYCAT_AUTH_SECRET") or "").strip()
    return bool(user and secret and (pwd or ph))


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
    if not auth_configured():
        return False
    expect_user = (os.environ.get("LUCKYCAT_AUTH_USER") or "").strip()
    if not hmac.compare_digest(username.strip(), expect_user):
        # 仍做一次假校验，降低时序差异
        _stored_password_ok(password or "x")
        return False
    return _stored_password_ok(password)


def issue_session(username: str) -> str:
    payload = {
        "u": username,
        "iat": int(time.time()),
        "exp": int(time.time()) + SESSION_TTL_S,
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
        return {"username": user, "exp": payload.get("exp")}
    except Exception:  # noqa: BLE001
        return None


def cookie_kwargs(*, clear: bool = False) -> dict[str, Any]:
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
        kw["max_age"] = SESSION_TTL_S
    return kw
