"""账号：邮箱验证码登录、邀请码、邀请码申请。

流程照搬安拍 auth-service 的邮箱登录：6 位验证码，10 分钟有效，最多试 5 次，
同一邮箱 60 秒内只发一次，库里只存哈希；第一次验证通过即建号（注册和登录是同一个动作）。

和安拍不同的是注册要先过门槛（三选一）：
- 邮箱在 `LUCKYCAT_AUTH_ALLOWED_EMAILS` 白名单里；
- 填了有效的邀请码；
- 站长给这个邮箱发过绑定邮箱的邀请（等同白名单，不用手输）。

没过门槛的陌生邮箱不会收到任何邮件。
"""

from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import create_engine, func, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from . import paths, tenant
from .db.auth_models import AuthBase, AuthInvite, AuthInviteRequest, AuthLoginCode, AuthUser

TZ = timezone(timedelta(hours=8))

CODE_LENGTH = 6
CODE_TTL_S = 10 * 60
CODE_MAX_ATTEMPTS = 5
SEND_COOLDOWN_S = 60
SEND_MAX_PER_EMAIL_PER_DAY = 10
SEND_MAX_PER_IP_PER_HOUR = 20
REQUEST_MAX_PER_IP_PER_DAY = 5
REQUEST_MAX_PER_DAY = 50
_CODE_KEEP_S = 2 * 86400

_EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+$")
_INVITE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"

_lock = threading.Lock()
_engine: Engine | None = None
_engine_key: str | None = None
_factory: sessionmaker[Session] | None = None
_user_cache: dict[str, tuple[float, dict[str, Any] | None]] = {}
_USER_CACHE_TTL_S = 30.0


class AuthError(Exception):
    def __init__(self, code: str, message: str, status: int = 400, **extra: Any) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.extra = extra


# ----- 配置 -----


def _env(name: str) -> str:
    return (os.environ.get(name) or "").strip()


def _env_emails(name: str) -> list[str]:
    return [e.strip().lower() for e in _env(name).split(",") if e.strip()]


def owner_emails() -> list[str]:
    return _env_emails("LUCKYCAT_OWNER_EMAIL")


def allowed_emails() -> list[str]:
    return _env_emails("LUCKYCAT_AUTH_ALLOWED_EMAILS")


def email_login_enabled() -> bool:
    """有会话密钥、有邮件通道、没被显式关掉。"""
    from .mailer import mail_configured

    if _env("LUCKYCAT_EMAIL_LOGIN").lower() in ("0", "false", "off", "no"):
        return False
    return bool(_env("LUCKYCAT_AUTH_SECRET")) and mail_configured()


def max_codes_per_day() -> int:
    try:
        return max(1, int(_env("LUCKYCAT_AUTH_MAX_CODES_PER_DAY") or "300"))
    except ValueError:
        return 300


def normalize_email(raw: Any) -> str:
    email = str(raw or "").strip().lower()
    if not email or len(email) > 254 or not _EMAIL_RE.fullmatch(email):
        raise AuthError("AUTH_INVALID_EMAIL", "邮箱格式不对")
    return email


def normalize_invite_code(raw: Any) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(raw or "").upper())[:32]


def _now() -> int:
    return int(time.time())


def _iso(ts: int | None) -> str | None:
    if ts is None:
        return None
    return datetime.fromtimestamp(ts, TZ).strftime("%Y-%m-%dT%H:%M:%S%z")


# ----- 存储 -----


def auth_db_path() -> str:
    return _env("LUCKYCAT_AUTH_DB_PATH") or str(paths.REPO_ROOT / "data" / "auth.sqlite")


def reset_store() -> None:
    """测试用：丢掉引擎和缓存。"""
    global _engine, _engine_key, _factory
    with _lock:
        if _engine is not None and _engine_key and _engine_key.startswith("sqlite"):
            _engine.dispose()
        _engine = None
        _engine_key = None
        _factory = None
        _user_cache.clear()


def _get_factory() -> sessionmaker[Session]:
    """账号表所在的库：配了 Postgres 就用它（public schema），否则用本机 SQLite 文件。

    Postgres 已配置但连不上时直接报错，不回退 SQLite：否则账号会「凭空消失」，
    下一次登录还会在 SQLite 里重新建号。
    """
    global _engine, _engine_key, _factory
    from .db.config import db_enabled
    from .db.engine import get_engine

    if db_enabled():
        eng = get_engine()
        if eng is None:
            raise AuthError("AUTH_STORE_UNAVAILABLE", "数据库暂时不可用，请稍后再试", 503)
        key = "main"
    else:
        eng = None
        key = "sqlite:" + auth_db_path()
    with _lock:
        if _factory is not None and _engine_key == key:
            return _factory
        if eng is None:
            path = auth_db_path()
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
            eng = create_engine(f"sqlite:///{path}", future=True)
        AuthBase.metadata.create_all(eng, checkfirst=True)
        _engine = eng
        _engine_key = key
        _factory = sessionmaker(bind=eng, autoflush=False, autocommit=False, future=True)
        return _factory


@contextmanager
def _session() -> Iterator[Session]:
    session = _get_factory()()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


# ----- 用户 -----


def _user_dict(u: AuthUser) -> dict[str, Any]:
    return {
        "id": u.id,
        "email": u.email,
        "role": u.role,
        "status": u.status,
        "created_at": _iso(u.created_at),
        "last_login_at": _iso(u.last_login_at),
    }


def get_user(user_id: str) -> dict[str, Any] | None:
    with _session() as s:
        u = s.get(AuthUser, user_id)
        return _user_dict(u) if u else None


def get_user_cached(user_id: str) -> dict[str, Any] | None:
    """给每个请求的鉴权用：停用账号最多 30 秒后失效。"""
    hit = _user_cache.get(user_id)
    now = time.monotonic()
    if hit and now - hit[0] < _USER_CACHE_TTL_S:
        return hit[1]
    user = get_user(user_id)
    _user_cache[user_id] = (now, user)
    return user


def list_users() -> list[dict[str, Any]]:
    with _session() as s:
        rows = s.scalars(select(AuthUser).order_by(AuthUser.created_at)).all()
        return [_user_dict(u) for u in rows]


def set_user_status(user_id: str, status: str) -> dict[str, Any]:
    if status not in ("active", "disabled"):
        raise AuthError("AUTH_BAD_STATUS", "状态只能是 active 或 disabled")
    with _session() as s:
        u = s.get(AuthUser, user_id)
        if u is None:
            raise AuthError("AUTH_USER_NOT_FOUND", "用户不存在", 404)
        if u.role == "owner":
            raise AuthError("AUTH_OWNER_LOCKED", "不能停用站长账号")
        u.status = status
        out = _user_dict(u)
    _user_cache.pop(user_id, None)
    return out


def active_tenant_ids() -> list[str]:
    """定时任务要遍历的用户：站长在前，其后是启用中的其他用户。账号库不可用时只跑站长。"""
    from .db.config import db_enabled

    if not db_enabled() and not os.path.exists(auth_db_path()):
        return [tenant.OWNER]  # 还没人用邮箱登录过，不为此新建账号库
    try:
        with _session() as s:
            rows = s.scalars(
                select(AuthUser.id)
                .where(AuthUser.status == "active", AuthUser.role != "owner")
                .order_by(AuthUser.created_at)
            ).all()
    except Exception:  # noqa: BLE001
        rows = []
    return [tenant.OWNER, *[r for r in rows if tenant.valid_id(r) and r != tenant.OWNER]]


def provision_tenant(user_id: str) -> None:
    """给新用户准备独立的数据空间：目录、空持仓、数据库 schema。"""
    if user_id == tenant.OWNER:
        return
    from .db.engine import ensure_tenant_schema
    from .portfolio_view import empty_portfolio, _write_portfolio

    with tenant.use(user_id):
        for d in (paths.CONFIGS, paths.DOCS, paths.INTERNAL, paths.DATA):
            d.mkdir(parents=True, exist_ok=True)
        if not paths.PORTFOLIO.exists():
            _write_portfolio(paths.PORTFOLIO, empty_portfolio())
    ensure_tenant_schema(user_id)


# ----- 邀请码 -----


def _invite_dict(i: AuthInvite) -> dict[str, Any]:
    now = _now()
    if i.revoked_at:
        state = "revoked"
    elif i.expires_at and i.expires_at < now:
        state = "expired"
    elif i.used_count >= i.max_uses:
        state = "used"
    else:
        state = "active"
    return {
        "code": i.code,
        "email": i.email,
        "note": i.note,
        "max_uses": i.max_uses,
        "used_count": i.used_count,
        "state": state,
        "created_at": _iso(i.created_at),
        "expires_at": _iso(i.expires_at),
    }


def _invite_usable(i: AuthInvite | None, email: str) -> bool:
    if i is None or i.revoked_at:
        return False
    if i.expires_at and i.expires_at < _now():
        return False
    if i.used_count >= i.max_uses:
        return False
    return not i.email or i.email == email


def _new_invite_code() -> str:
    return "".join(secrets.choice(_INVITE_ALPHABET) for _ in range(8))


def create_invite(
    *,
    email: str | None = None,
    note: str | None = None,
    max_uses: int = 1,
    expires_days: int | None = 30,
    created_by: str | None = None,
) -> dict[str, Any]:
    bound = normalize_email(email) if email else None
    uses = max(1, min(int(max_uses or 1), 100))
    now = _now()
    with _session() as s:
        if bound and s.scalar(select(AuthUser).where(AuthUser.email == bound)) is not None:
            raise AuthError("AUTH_ALREADY_REGISTERED", "这个邮箱已经注册过了")
        invite = AuthInvite(
            code=_new_invite_code(),
            email=bound,
            note=(note or "").strip()[:200] or None,
            max_uses=1 if bound else uses,
            used_count=0,
            created_by=created_by,
            created_at=now,
            expires_at=now + int(expires_days) * 86400 if expires_days else None,
        )
        s.add(invite)
        s.flush()
        return _invite_dict(invite)


def list_invites() -> list[dict[str, Any]]:
    with _session() as s:
        rows = s.scalars(select(AuthInvite).order_by(AuthInvite.created_at.desc())).all()
        return [_invite_dict(i) for i in rows]


def revoke_invite(code: str) -> dict[str, Any]:
    with _session() as s:
        invite = s.get(AuthInvite, normalize_invite_code(code))
        if invite is None:
            raise AuthError("AUTH_INVITE_NOT_FOUND", "邀请码不存在", 404)
        if not invite.revoked_at:
            invite.revoked_at = _now()
        return _invite_dict(invite)


def _find_invite(s: Session, email: str, invite_code: str | None) -> AuthInvite | None:
    """这个邮箱能用的邀请：先看手输的码，再看绑定到这个邮箱的邀请。"""
    code = normalize_invite_code(invite_code)
    if code:
        invite = s.get(AuthInvite, code)
        return invite if _invite_usable(invite, email) else None
    rows = s.scalars(select(AuthInvite).where(AuthInvite.email == email)).all()
    return next((i for i in rows if _invite_usable(i, email)), None)


def _registration_gate(s: Session, email: str, invite_code: str | None) -> AuthInvite | None:
    """新邮箱能不能注册。能则返回要消耗的邀请（白名单时为 None），不能则抛错。"""
    if email in allowed_emails():
        return None
    invite = _find_invite(s, email, invite_code)
    if invite is not None:
        return invite
    if normalize_invite_code(invite_code):
        raise AuthError("AUTH_INVITE_INVALID", "邀请码无效、已用完或已过期", 403)
    raise AuthError("AUTH_INVITE_REQUIRED", "这个邮箱还没有注册，需要邀请码", 403)


# ----- 验证码 -----


def _code_hash(email: str, code: str) -> str:
    secret = _env("LUCKYCAT_AUTH_SECRET")
    if not secret:
        raise AuthError("AUTH_NOT_CONFIGURED", "未配置登录密钥", 503)
    return hmac.new(secret.encode("utf-8"), f"{email}:{code}".encode("utf-8"), hashlib.sha256).hexdigest()


def _owner_claimable(s: Session, email: str) -> bool:
    """这个邮箱登录后是不是站长：在 LUCKYCAT_OWNER_EMAIL 里，且站长账号还没被另一个有效的站长邮箱占着。"""
    if email not in owner_emails():
        return False
    owner = s.get(AuthUser, tenant.OWNER)
    return owner is None or owner.email == email or owner.email not in owner_emails()


def issue_login_code(email: str, *, ip: str = "", invite_code: str | None = None) -> dict[str, Any]:
    """校验能否给这个邮箱发验证码，通过则生成并返回明文验证码（由调用方发邮件）。"""
    email = normalize_email(email)
    now = _now()
    with _session() as s:
        user = s.scalar(select(AuthUser).where(AuthUser.email == email))
        if user is not None and user.status != "active":
            raise AuthError("AUTH_DISABLED", "这个账号已被停用", 403)
        is_new = user is None and not _owner_claimable(s, email)
        if is_new:
            _registration_gate(s, email, invite_code)

        last = s.scalar(
            select(AuthLoginCode)
            .where(AuthLoginCode.email == email)
            .order_by(AuthLoginCode.created_at.desc())
            .limit(1)
        )
        if last is not None and now - last.created_at < SEND_COOLDOWN_S:
            wait = SEND_COOLDOWN_S - (now - last.created_at)
            raise AuthError("AUTH_COOLDOWN", f"请 {wait} 秒后再试", 429, retry_after=wait)

        def _count(*conds: Any) -> int:
            return int(s.scalar(select(func.count()).select_from(AuthLoginCode).where(*conds)) or 0)

        if _count(AuthLoginCode.email == email, AuthLoginCode.created_at > now - 86400) >= SEND_MAX_PER_EMAIL_PER_DAY:
            raise AuthError("AUTH_RATE_LIMIT", "这个邮箱今天发送次数太多，明天再试", 429)
        if ip and _count(AuthLoginCode.ip == ip, AuthLoginCode.created_at > now - 3600) >= SEND_MAX_PER_IP_PER_HOUR:
            raise AuthError("AUTH_RATE_LIMIT", "发送太频繁，请稍后再试", 429)
        if _count(AuthLoginCode.created_at > now - 86400) >= max_codes_per_day():
            raise AuthError("AUTH_RATE_LIMIT", "今天的验证码发送量已达上限，请明天再试", 429)

        s.query(AuthLoginCode).filter(AuthLoginCode.created_at < now - _CODE_KEEP_S).delete()
        # 旧验证码作废：同一邮箱只认最新一条
        for old in s.scalars(
            select(AuthLoginCode).where(AuthLoginCode.email == email, AuthLoginCode.used_at.is_(None))
        ).all():
            old.used_at = now

        code = "".join(str(secrets.randbelow(10)) for _ in range(CODE_LENGTH))
        s.add(
            AuthLoginCode(
                email=email,
                code_hash=_code_hash(email, code),
                ip=(ip or "")[:64],
                attempts=0,
                created_at=now,
                expires_at=now + CODE_TTL_S,
            )
        )
    return {"email": email, "code": code, "is_new": is_new, "expires_in": CODE_TTL_S}


def discard_login_code(email: str) -> None:
    """邮件没发出去时撤掉刚生成的验证码，不占冷却时间。"""
    try:
        with _session() as s:
            s.query(AuthLoginCode).filter(
                AuthLoginCode.email == email, AuthLoginCode.used_at.is_(None)
            ).delete()
    except Exception:  # noqa: BLE001
        pass


def login_with_code(
    email: str, code: str, *, invite_code: str | None = None
) -> dict[str, Any]:
    """校验验证码；新邮箱在这里建号并消耗邀请。返回用户信息（含 is_new）。"""
    email = normalize_email(email)
    code = re.sub(r"\s", "", str(code or ""))
    invalid = AuthError("AUTH_INVALID_CODE", "验证码不对或已过期", 401)
    now = _now()
    with _session() as s:
        row = s.scalar(
            select(AuthLoginCode)
            .where(AuthLoginCode.email == email, AuthLoginCode.used_at.is_(None))
            .order_by(AuthLoginCode.created_at.desc())
            .limit(1)
        )
        if row is None or row.expires_at < now:
            raise invalid
        if row.attempts >= CODE_MAX_ATTEMPTS:
            row.used_at = now
            s.commit()
            raise AuthError("AUTH_CODE_ATTEMPTS", "试错次数太多，请重新获取验证码", 429)
        row.attempts += 1
        if not code or not hmac.compare_digest(row.code_hash, _code_hash(email, code)):
            s.commit()
            raise invalid
        row.used_at = now

        user = s.scalar(select(AuthUser).where(AuthUser.email == email))
        is_new = user is None
        if user is None:
            owner = s.get(AuthUser, tenant.OWNER)
            if _owner_claimable(s, email) and owner is not None:
                # 站长换了邮箱：账号和数据不变，只换登录邮箱
                owner.email = email
                user = owner
            elif _owner_claimable(s, email):
                user = AuthUser(id=tenant.OWNER, email=email, role="owner", status="active", created_at=now)
            else:
                invite = _registration_gate(s, email, invite_code)
                if invite is not None:
                    invite.used_count += 1
                user = AuthUser(
                    id=tenant.new_member_id(),
                    email=email,
                    role="member",
                    status="active",
                    invite_code=invite.code if invite is not None else None,
                    created_at=now,
                )
            if user is not owner:
                s.add(user)
        elif user.status != "active":
            raise AuthError("AUTH_DISABLED", "这个账号已被停用", 403)
        user.last_login_at = now
        s.flush()
        out = {**_user_dict(user), "is_new": is_new}
    _user_cache.pop(out["id"], None)
    provision_tenant(out["id"])
    return out


# ----- 邀请码申请 -----


def _request_dict(r: AuthInviteRequest) -> dict[str, Any]:
    return {
        "id": r.id,
        "email": r.email,
        "message": r.message,
        "status": r.status,
        "invite_code": r.invite_code,
        "created_at": _iso(r.created_at),
        "handled_at": _iso(r.handled_at),
    }


def create_invite_request(email: str, message: str | None = None, *, ip: str = "") -> dict[str, Any]:
    """登记一条邀请码申请。同一邮箱已有待处理申请时不重复登记（created=False）。"""
    email = normalize_email(email)
    now = _now()
    with _session() as s:
        if s.scalar(select(AuthUser).where(AuthUser.email == email)) is not None:
            raise AuthError("AUTH_ALREADY_REGISTERED", "这个邮箱已经注册，直接登录即可")
        if _find_invite(s, email, None) is not None:
            raise AuthError("AUTH_ALREADY_INVITED", "这个邮箱已获邀请，直接获取验证码登录即可")
        pending = s.scalar(
            select(AuthInviteRequest).where(
                AuthInviteRequest.email == email, AuthInviteRequest.status == "pending"
            )
        )
        if pending is not None:
            return {**_request_dict(pending), "created": False}

        def _count(*conds: Any) -> int:
            return int(s.scalar(select(func.count()).select_from(AuthInviteRequest).where(*conds)) or 0)

        day_ago = now - 86400
        if ip and _count(AuthInviteRequest.ip == ip, AuthInviteRequest.created_at > day_ago) >= REQUEST_MAX_PER_IP_PER_DAY:
            raise AuthError("AUTH_RATE_LIMIT", "申请太频繁，请明天再试", 429)
        # 每条新申请都会给管理员发一封邮件，这里封顶，免得被人拿来刷管理员的邮箱
        if _count(AuthInviteRequest.created_at > day_ago) >= REQUEST_MAX_PER_DAY:
            raise AuthError("AUTH_RATE_LIMIT", "今天的申请已满，请明天再试", 429)
        req = AuthInviteRequest(
            email=email,
            message=(message or "").strip()[:500] or None,
            ip=(ip or "")[:64],
            status="pending",
            created_at=now,
        )
        s.add(req)
        s.flush()
        return {**_request_dict(req), "created": True}


def list_invite_requests(status: str | None = None) -> list[dict[str, Any]]:
    with _session() as s:
        q = select(AuthInviteRequest).order_by(AuthInviteRequest.created_at.desc())
        if status:
            q = q.where(AuthInviteRequest.status == status)
        return [_request_dict(r) for r in s.scalars(q.limit(200)).all()]


def resolve_invite_request(
    request_id: int, *, approve: bool, handled_by: str | None = None
) -> dict[str, Any]:
    """通过：发一条绑定申请邮箱的邀请（对方直接用邮箱登录即可）；拒绝：只改状态。"""
    with _session() as s:
        req = s.get(AuthInviteRequest, int(request_id))
        if req is None:
            raise AuthError("AUTH_REQUEST_NOT_FOUND", "申请不存在", 404)
        if req.status != "pending":
            raise AuthError("AUTH_REQUEST_HANDLED", "这条申请已经处理过了", 409)
        email = req.email
    invite = None
    if approve:
        invite = create_invite(email=email, note="邀请码申请通过", created_by=handled_by)
    with _session() as s:
        req = s.get(AuthInviteRequest, int(request_id))
        assert req is not None
        req.status = "approved" if approve else "rejected"
        req.handled_at = _now()
        req.invite_code = invite["code"] if invite else None
        return {**_request_dict(req), "invite": invite}
