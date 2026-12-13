"""LuckyCat API — 前后端分离后端（FastAPI + WebSocket）。"""

from __future__ import annotations

import asyncio
import contextvars
import html
import json
import os
import re
import threading
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import FastAPI, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

# Ensure repo src is importable when running as `uvicorn app.main:app`
import sys
from pathlib import Path

_REPO = Path(__file__).resolve().parents[2]
_SRC = _REPO / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from luckycat.board_view import (  # noqa: E402
    action_board_snapshot,
    holdings_dashboard_snapshot,
    load_latest_pipeline,
    load_signals,
    pipeline_summary,
    save_latest_pipeline,
)
from luckycat.portfolio_view import (  # noqa: E402
    refresh_and_persist,
    snapshot,
    update_cash_cny,
)
import luckycat.llm_client  # noqa: E402,F401  启动时读入 .env（登录与邮件配置在里面）
from luckycat import tenant  # noqa: E402
from luckycat.run_lock import pipeline_lock  # noqa: E402

TZ = timezone(timedelta(hours=8))

# 以下进程内状态都按用户分开：一个用户在刷新/在跑，不影响也不暴露给别人
_lock = threading.Lock()
_refreshing: set[str] = set()
_clients: dict[WebSocket, str] = {}
_clients_lock = asyncio.Lock()

_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
_DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _safe_id(value: str | None, what: str = "id") -> str:
    """会话/运行/项目的标识会拼进文件路径，只放行字母数字、下划线和连字符。"""
    v = (value or "").strip()
    if not _ID_RE.fullmatch(v):
        raise HTTPException(400, f"{what} 格式无效")
    return v


def _safe_day(value: str | None) -> str | None:
    v = (value or "").strip()
    if not v:
        return None
    if not _DAY_RE.fullmatch(v):
        raise HTTPException(400, "日期格式须为 YYYY-MM-DD")
    return v


def _request_cancel(conversation_id: str) -> None:
    pipeline_lock.request_cancel(conversation_id)


def _clear_cancel(conversation_id: str) -> None:
    pipeline_lock.clear_cancel(conversation_id)


def _is_cancelled(conversation_id: str) -> bool:
    return pipeline_lock.is_cancelled(conversation_id)

class RunPortfolioBody(BaseModel):
    mode: str = "dry_run"
    gate: str | None = None
    async_mode: bool = Field(default=False, alias="async")

    model_config = {"populate_by_name": True}


class RunDailyBody(BaseModel):
    mode: str = "dry_run"
    gate: str | None = None
    force: bool = False
    notify: bool = True
    notify_always: bool = False


class NotifyTestBody(BaseModel):
    channel: str = "wechat"


class RunSymbolBody(BaseModel):
    code: str
    mode: str = "dry_run"


class ChatImage(BaseModel):
    data_url: str
    name: str | None = None


class ChatBody(BaseModel):
    message: str = ""
    conversation_id: str | None = None
    mode: str | None = None
    verify: bool = False
    async_mode: bool = Field(default=False, alias="async")
    images: list[ChatImage] | None = None

    model_config = {"populate_by_name": True}


class ChatCancelBody(BaseModel):
    conversation_id: str


def _status() -> dict[str, Any]:
    tenant_id = tenant.current_id()
    with _lock:
        refreshing = tenant_id in _refreshing
    snap = pipeline_lock.snapshot()
    return {
        "refreshing": refreshing,
        "running": snap["running"],
        "last_error": snap["last_error"],
    }


async def _broadcast(obj: dict[str, Any]) -> None:
    """只推给当前用户自己的连接。"""
    tenant_id = tenant.current_id()
    dead: list[WebSocket] = []
    payload = json.dumps(obj, ensure_ascii=False)
    async with _clients_lock:
        clients = [ws for ws, owner in _clients.items() if owner == tenant_id]
    for ws in clients:
        try:
            await ws.send_text(payload)
        except Exception:  # noqa: BLE001
            dead.append(ws)
    if dead:
        async with _clients_lock:
            for ws in dead:
                _clients.pop(ws, None)


def _run_in_thread(fn, *args, **kwargs):
    # run_in_executor 不带 contextvars，这里手动把当前用户带进工作线程
    loop = asyncio.get_running_loop()
    ctx = contextvars.copy_context()
    return loop.run_in_executor(None, lambda: ctx.run(fn, *args, **kwargs))


@asynccontextmanager
async def lifespan(app: FastAPI):
    from luckycat import auth as luckycat_auth

    # 多用户时，没带用户上下文的读写直接报错，而不是悄悄落到站长的数据上
    tenant.set_strict(
        luckycat_auth.email_login_configured() or luckycat_auth.guest_login_enabled()
    )
    if luckycat_auth.guest_login_enabled():
        try:
            from luckycat import guests

            guests.purge_expired(force=True)
        except Exception:  # noqa: BLE001
            pass
    try:
        from luckycat.follow_symbols import sync_follow_from_portfolio

        with tenant.use(tenant.OWNER):
            sync_follow_from_portfolio()
    except Exception:  # noqa: BLE001
        pass
    try:
        from luckycat.weixin_clawbot import start_inbound_supervisor

        start_inbound_supervisor()
    except Exception:  # noqa: BLE001
        pass
    try:
        yield
    finally:
        try:
            from luckycat.weixin_clawbot import stop_inbound_supervisor

            stop_inbound_supervisor()
        except Exception:  # noqa: BLE001
            pass
        tenant.set_strict(False)


app = FastAPI(
    title="LuckyCat API",
    version="0.3.0",
    description="A股持仓复盘研究信号 API（纸面；非投资建议）",
    lifespan=lifespan,
)

_cors_all = os.environ.get("LUCKYCAT_CORS_ALL") == "1"
_origins = [
    o.strip()
    for o in os.environ.get(
        "LUCKYCAT_CORS_ORIGINS",
        "http://127.0.0.1:8080,http://localhost:8080,http://127.0.0.1:8000,http://localhost:8000",
    ).split(",")
    if o.strip()
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"] if _cors_all else _origins,
    allow_credentials=not _cors_all,
    allow_methods=["*"],
    allow_headers=["*"],
)


_AUTH_PUBLIC_PATHS = {
    "/healthz",
    "/api/auth/login",
    "/api/auth/logout",
    "/api/auth/me",
    "/api/auth/email/code",
    "/api/auth/email/login",
    "/api/auth/invite-request",
    "/api/auth/guest",
    "/docs",
    "/openapi.json",
    "/redoc",
}


def _session_from_token(token: str | None) -> dict[str, Any] | None:
    """Cookie → 会话。账号被停用或删除后，旧 Cookie 立即作废（最多 30 秒缓存）。"""
    from luckycat import accounts
    from luckycat import auth as luckycat_auth

    session = luckycat_auth.parse_session(token)
    if not session:
        return None
    uid = session["user_id"]
    if uid == tenant.OWNER:
        # 站长可能只用密码登录、账号表里没有记录
        session["email"] = session["username"] if "@" in session["username"] else None
        return session
    if tenant.is_guest(uid):
        from luckycat import guests

        if not luckycat_auth.guest_login_enabled():
            return None
        try:
            if not guests.get_guest_cached(uid):
                return None
        except Exception:  # noqa: BLE001
            return None
        session["email"] = None
        return session
    try:
        user = accounts.get_user_cached(uid)
    except Exception:  # noqa: BLE001
        return None
    if not user or user.get("status") != "active":
        return None
    session["email"] = user.get("email")
    return session


@app.middleware("http")
async def luckycat_auth_middleware(request: Request, call_next):
    from luckycat import auth as luckycat_auth

    path = request.url.path
    if path in _AUTH_PUBLIC_PATHS or path.startswith("/docs") or path.startswith("/redoc"):
        return await call_next(request)
    if not path.startswith("/api/"):
        return await call_next(request)
    if not luckycat_auth.auth_configured():
        # 未配置凭据时不强制登录（本地开发），数据就是站长那一套；生产 ECS 必须配置
        request.state.user = "dev"
        request.state.user_id = tenant.OWNER
        request.state.role = "owner"
        with tenant.use(tenant.OWNER):
            return await call_next(request)
    session = _session_from_token(request.cookies.get(luckycat_auth.COOKIE_NAME))
    if not session:
        return JSONResponse({"detail": "未登录"}, status_code=401)
    request.state.user = session.get("username")
    request.state.user_id = session["user_id"]
    request.state.role = session["role"]
    with tenant.use(session["user_id"]):
        return await call_next(request)


def _require_admin(request: Request) -> str:
    if getattr(request.state, "role", None) != "owner":
        raise HTTPException(403, "只有管理员可以操作")
    return str(getattr(request.state, "user", "") or "owner")


def _forbid_guest(request: Request, what: str) -> None:
    if getattr(request.state, "role", None) == "guest":
        raise HTTPException(403, {"code": "GUEST_FORBIDDEN", "message": f"游客体验不能{what}，注册后可用"})


def _client_ip(request: Request) -> str:
    for header in ("cf-connecting-ip", "x-real-ip"):
        value = (request.headers.get(header) or "").strip()
        if value:
            return value[:64]
    return (request.client.host if request.client else "")[:64]


def _public_base_url() -> str:
    return (os.environ.get("PUBLIC_BASE_URL") or "https://ecardaily.top").rstrip("/")


def _auth_http(e: Exception) -> HTTPException:
    from luckycat.accounts import AuthError

    if isinstance(e, AuthError):
        return HTTPException(e.status, {"code": e.code, "message": e.message, **e.extra})
    return HTTPException(500, "登录服务出错，请稍后再试")


def _require_email_login() -> None:
    from luckycat import auth as luckycat_auth

    if not luckycat_auth.email_login_configured():
        raise HTTPException(503, "邮箱登录还没开通")


def _set_session_cookie(response: Response, token: str, *, max_age: int | None = None) -> None:
    from luckycat import auth as luckycat_auth

    kw = luckycat_auth.cookie_kwargs(max_age=max_age)
    response.set_cookie(value=token, **{k: v for k, v in kw.items() if k != "value"})


class AuthLoginBody(BaseModel):
    username: str
    password: str


@app.post("/api/auth/login")
def api_auth_login(body: AuthLoginBody, response: Response) -> dict[str, Any]:
    """用户名密码：站长的应急入口，登录后就是站长。"""
    from luckycat import auth as luckycat_auth

    if not luckycat_auth.password_login_configured():
        raise HTTPException(503, "未配置登录凭据（LUCKYCAT_AUTH_*）")
    if not luckycat_auth.authenticate(body.username, body.password):
        raise HTTPException(401, "用户名或密码错误")
    _set_session_cookie(response, luckycat_auth.issue_session(body.username.strip()))
    return {"ok": True, "username": body.username.strip(), "role": "owner"}


class EmailCodeBody(BaseModel):
    email: str
    invite_code: str | None = None


class EmailLoginBody(BaseModel):
    email: str
    code: str
    invite_code: str | None = None


class InviteRequestBody(BaseModel):
    email: str
    message: str | None = None


def _mail_html(title: str, lines: list[str], *, highlight: str | None = None) -> str:
    """邮件正文。lines 里的内容一律转义，不直接拼进 HTML。"""
    body = "".join(
        f'<p style="margin:0 0 12px;color:#333;font-size:14px;line-height:1.7">{html.escape(x)}</p>'
        for x in lines
    )
    big = (
        f'<p style="margin:16px 0;font-size:30px;font-weight:700;letter-spacing:6px;color:#111">'
        f"{html.escape(highlight)}</p>"
        if highlight
        else ""
    )
    return (
        '<div style="max-width:480px;margin:0 auto;padding:24px;font-family:-apple-system,'
        'BlinkMacSystemFont,Segoe UI,PingFang SC,Microsoft YaHei,sans-serif">'
        f'<h2 style="margin:0 0 16px;font-size:18px;color:#111">{html.escape(title)}</h2>'
        f"{big}{body}"
        '<p style="margin:24px 0 0;color:#999;font-size:12px">招财猫 · 研究参考，不构成投资建议</p>'
        "</div>"
    )


@app.post("/api/auth/email/code")
def api_auth_email_code(body: EmailCodeBody, request: Request) -> dict[str, Any]:
    """发登录验证码。没注册过的邮箱要先有邀请（邀请码、白名单或管理员批准）。"""
    from luckycat import accounts
    from luckycat.mailer import send_mail

    _require_email_login()
    try:
        issued = accounts.issue_login_code(
            body.email, ip=_client_ip(request), invite_code=body.invite_code
        )
    except Exception as e:  # noqa: BLE001
        raise _auth_http(e) from e
    minutes = accounts.CODE_TTL_S // 60
    lines = [f"验证码 {minutes} 分钟内有效，只能用一次。", "如果不是你本人在登录，忽略这封邮件即可。"]
    sent = send_mail(
        issued["email"],
        f"招财猫登录验证码：{issued['code']}",
        f"你的招财猫登录验证码是 {issued['code']}\n" + "\n".join(lines),
        _mail_html("你的招财猫登录验证码", lines, highlight=issued["code"]),
    )
    if not sent.get("ok"):
        accounts.discard_login_code(issued["email"])
        raise HTTPException(
            502, {"code": "AUTH_MAIL_FAILED", "message": "验证码邮件没发出去，请稍后再试"}
        )
    return {
        "ok": True,
        "is_new": issued["is_new"],
        "expires_in": issued["expires_in"],
        "cooldown": accounts.SEND_COOLDOWN_S,
    }


@app.post("/api/auth/email/login")
def api_auth_email_login(body: EmailLoginBody, response: Response) -> dict[str, Any]:
    """校验验证码并登录；第一次登录即注册。"""
    from luckycat import accounts
    from luckycat import auth as luckycat_auth

    _require_email_login()
    try:
        user = accounts.login_with_code(body.email, body.code, invite_code=body.invite_code)
    except Exception as e:  # noqa: BLE001
        raise _auth_http(e) from e
    token = luckycat_auth.issue_session(user["email"], user_id=user["id"], role=user["role"])
    _set_session_cookie(response, token)
    return {
        "ok": True,
        "username": user["email"],
        "email": user["email"],
        "role": user["role"],
        "is_new": user["is_new"],
    }


@app.post("/api/auth/invite-request")
def api_auth_invite_request(body: InviteRequestBody, request: Request) -> dict[str, Any]:
    """没有邀请码的人在登录页申请：登记后给管理员发一封邮件，管理员在设置页批准。"""
    from luckycat import accounts
    from luckycat.mailer import send_mail

    _require_email_login()
    try:
        req = accounts.create_invite_request(body.email, body.message, ip=_client_ip(request))
    except Exception as e:  # noqa: BLE001
        raise _auth_http(e) from e
    notified = False
    if req.get("created"):
        admins = accounts.owner_emails()
        lines = [
            f"申请邮箱：{req['email']}",
            f"留言：{req.get('message') or '（没有留言）'}",
            f"到「设置 → 用户与邀请」里批准或拒绝：{_public_base_url()}/?view=settings",
        ]
        for admin in admins:
            sent = send_mail(
                admin,
                "招财猫：有人申请邀请码",
                "\n".join(lines),
                _mail_html("有人申请招财猫的邀请码", lines),
            )
            notified = notified or bool(sent.get("ok"))
    return {"ok": True, "status": req["status"], "created": bool(req.get("created")), "notified": notified}


GUEST_NAME = "游客"


def _guest_public(guest: dict[str, Any]) -> dict[str, Any]:
    return {"expires_at": guest["expires_at"], "llm_left": guest["llm_left"]}


@app.post("/api/auth/guest")
def api_auth_guest(request: Request, response: Response) -> dict[str, Any]:
    """游客体验：不注册，拿一个临时空间（示例持仓，可自行改），到期自动清除。"""
    from luckycat import auth as luckycat_auth
    from luckycat import guests

    if not luckycat_auth.guest_login_enabled():
        raise HTTPException(503, "游客体验没有开放")
    try:
        # 同一个浏览器再点一次：还在有效期内就回到原来的空间，不重复开
        current = luckycat_auth.parse_session(request.cookies.get(luckycat_auth.COOKIE_NAME))
        guest = None
        if current and tenant.is_guest(current["user_id"]):
            guest = guests.get_guest(current["user_id"])
        if guest is None:
            guest = guests.create_guest(ip=_client_ip(request))
    except Exception as e:  # noqa: BLE001
        raise _auth_http(e) from e
    ttl = max(60, guest["expires_ts"] - int(time.time()))
    token = luckycat_auth.issue_session(GUEST_NAME, user_id=guest["id"], role="guest", ttl_s=ttl)
    _set_session_cookie(response, token, max_age=ttl)
    return {
        "ok": True,
        "username": GUEST_NAME,
        "email": None,
        "role": "guest",
        "guest": _guest_public(guest),
    }


@app.post("/api/auth/logout")
def api_auth_logout(response: Response) -> dict[str, Any]:
    from luckycat import auth as luckycat_auth

    kw = luckycat_auth.cookie_kwargs(clear=True)
    response.set_cookie(**kw)
    return {"ok": True}


@app.get("/api/auth/me")
def api_auth_me(request: Request) -> dict[str, Any]:
    from luckycat import auth as luckycat_auth

    methods = {
        "email": luckycat_auth.email_login_configured(),
        "password": luckycat_auth.password_login_configured(),
        "guest": luckycat_auth.guest_login_enabled(),
    }
    if not luckycat_auth.auth_configured():
        return {
            "authenticated": True,
            "username": "dev",
            "email": None,
            "role": "owner",
            "auth_required": False,
            "methods": methods,
        }
    session = _session_from_token(request.cookies.get(luckycat_auth.COOKIE_NAME))
    if not session:
        return {
            "authenticated": False,
            "username": None,
            "email": None,
            "role": None,
            "auth_required": True,
            "methods": methods,
        }
    out: dict[str, Any] = {
        "authenticated": True,
        "username": session.get("username"),
        "email": session.get("email"),
        "role": session.get("role"),
        "auth_required": True,
        "methods": methods,
    }
    if session.get("role") == "guest":
        from luckycat import guests

        guest = guests.get_guest(session["user_id"])
        if guest:
            out["guest"] = _guest_public(guest)
    return out


# ----- 管理员：用户、邀请码、邀请码申请 -----


class AdminUserBody(BaseModel):
    status: str


class AdminInviteBody(BaseModel):
    email: str | None = None
    note: str | None = None
    max_uses: int = 1
    expires_days: int | None = 30
    send_email: bool = False


def _invite_mail(email: str, code: str) -> dict[str, Any]:
    from luckycat.mailer import send_mail

    lines = [
        f"打开 {_public_base_url()} ，用这个邮箱（{email}）获取验证码就能登录，不用再填邀请码。",
        f"如果换了别的邮箱注册，填邀请码：{code}",
        "登录后先在「持仓」里添加你的持仓或在「关注」里添加标的，数据只有你自己能看到。",
    ]
    return send_mail(
        email,
        "你可以使用招财猫了",
        "\n".join(lines),
        _mail_html("你可以使用招财猫了", lines),
    )


async def _drop_connections(tenant_id: str) -> None:
    async with _clients_lock:
        targets = [ws for ws, owner in _clients.items() if owner == tenant_id]
        for ws in targets:
            _clients.pop(ws, None)
    for ws in targets:
        try:
            await ws.close(code=4401)
        except Exception:  # noqa: BLE001
            pass


@app.get("/api/admin/users")
def api_admin_users(request: Request) -> dict[str, Any]:
    from luckycat import accounts

    _require_admin(request)
    return {"users": accounts.list_users()}


@app.patch("/api/admin/users/{user_id}")
async def api_admin_user_update(
    user_id: str, body: AdminUserBody, request: Request
) -> dict[str, Any]:
    """停用/启用账号。停用后对方的登录立即失效，数据保留。"""
    from luckycat import accounts

    _require_admin(request)
    if not tenant.valid_id(user_id):
        raise HTTPException(404, "用户不存在")
    try:
        user = await _run_in_thread(accounts.set_user_status, user_id, body.status)
    except Exception as e:  # noqa: BLE001
        raise _auth_http(e) from e
    if user["status"] != "active":
        await _drop_connections(user_id)
    return {"ok": True, "user": user}


@app.get("/api/admin/invites")
def api_admin_invites(request: Request) -> dict[str, Any]:
    from luckycat import accounts

    _require_admin(request)
    return {"invites": accounts.list_invites()}


@app.post("/api/admin/invites")
def api_admin_invite_create(body: AdminInviteBody, request: Request) -> dict[str, Any]:
    """发邀请。填了邮箱就是只给这个邮箱用的一次性邀请（对方直接用邮箱登录）。"""
    from luckycat import accounts

    admin = _require_admin(request)
    try:
        invite = accounts.create_invite(
            email=body.email or None,
            note=body.note,
            max_uses=body.max_uses,
            expires_days=body.expires_days,
            created_by=admin,
        )
    except Exception as e:  # noqa: BLE001
        raise _auth_http(e) from e
    mail = None
    if body.send_email and invite.get("email"):
        mail = _invite_mail(invite["email"], invite["code"])
    return {"ok": True, "invite": invite, "mail_sent": bool(mail and mail.get("ok")) if mail else None}


@app.delete("/api/admin/invites/{code}")
def api_admin_invite_revoke(code: str, request: Request) -> dict[str, Any]:
    from luckycat import accounts

    _require_admin(request)
    try:
        return {"ok": True, "invite": accounts.revoke_invite(code)}
    except Exception as e:  # noqa: BLE001
        raise _auth_http(e) from e


@app.get("/api/admin/invite-requests")
def api_admin_invite_requests(request: Request, status: str | None = None) -> dict[str, Any]:
    from luckycat import accounts

    _require_admin(request)
    if status not in (None, "pending", "approved", "rejected"):
        raise HTTPException(400, "status 无效")
    return {"requests": accounts.list_invite_requests(status)}


@app.post("/api/admin/invite-requests/{request_id}/{decision}")
def api_admin_invite_request_resolve(
    request_id: int, decision: str, request: Request
) -> dict[str, Any]:
    """批准：给申请邮箱发一条专属邀请并邮件通知；拒绝：只改状态，不发邮件。"""
    from luckycat import accounts

    admin = _require_admin(request)
    if decision not in ("approve", "reject"):
        raise HTTPException(404, "未知操作")
    try:
        out = accounts.resolve_invite_request(
            request_id, approve=decision == "approve", handled_by=admin
        )
    except Exception as e:  # noqa: BLE001
        raise _auth_http(e) from e
    mail = None
    if out.get("invite"):
        mail = _invite_mail(out["email"], out["invite"]["code"])
    return {"ok": True, "request": out, "mail_sent": bool(mail and mail.get("ok")) if mail else None}


@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok", "service": "luckycat-api"}


@app.get("/api/status")
def api_status() -> dict[str, Any]:
    st = _status()
    try:
        st["fetched_at"] = snapshot().get("fetched_at")
    except Exception as e:  # noqa: BLE001
        st["snapshot_error"] = str(e)
    tenant_id = tenant.current_id()
    st["ws_clients"] = sum(1 for owner in list(_clients.values()) if owner == tenant_id)
    try:
        from luckycat.llm_client import llm_config

        cfg = llm_config()
        st["llm_ready"] = bool(cfg.get("ready"))
        st["llm_model"] = cfg.get("model")
        st["default_mode"] = "llm" if cfg.get("ready") else "dry_run"
        if tenant.is_guest(tenant_id):
            from luckycat import guests

            guest = guests.get_guest(tenant_id)
            if guest:
                st["guest"] = _guest_public(guest)
    except Exception as e:  # noqa: BLE001
        st["llm_ready"] = False
        st["default_mode"] = "dry_run"
        st["llm_error"] = str(e)
    try:
        from luckycat.notify import feishu_webhook_url, wechat_configured, wechat_provider
        from luckycat.release_window import load_window_state

        st["feishu_configured"] = bool(feishu_webhook_url())
        st["wechat_configured"] = bool(wechat_configured())
        st["wechat_provider"] = wechat_provider() or None
        win = load_window_state()
        st["release_window"] = {
            "trading_day_count": win.get("trading_day_count") or 0,
            "target_trading_days": win.get("target_trading_days") or 3,
            "complete": bool(win.get("complete")),
        }
    except Exception as e:  # noqa: BLE001
        st["feishu_configured"] = False
        st["wechat_configured"] = False
        st["release_window_error"] = str(e)
    try:
        from luckycat.db.config import database_url, db_enabled, dual_write_enabled
        from luckycat.db.engine import db_ping

        st["db_enabled"] = db_enabled()
        st["db_configured"] = bool(database_url())
        st["db_dual_write"] = dual_write_enabled()
        st["db"] = db_ping()
    except Exception as e:  # noqa: BLE001
        st["db_enabled"] = False
        st["db_error"] = str(e)
    return st


@app.get("/api/holdings")
def api_holdings() -> dict[str, Any]:
    try:
        from luckycat.follow_symbols import sync_follow_from_portfolio

        sync_follow_from_portfolio()
        return snapshot()
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, str(e)) from e


class PortfolioCashBody(BaseModel):
    cash_cny: float | None = None
    clear: bool = False


@app.patch("/api/portfolio/cash")
def api_portfolio_cash(body: PortfolioCashBody) -> dict[str, Any]:
    """纸面现金可填；clear=true 恢复未填写（yaml null）。仓位占比分母含现金。"""
    try:
        snap = update_cash_cny(body.cash_cny, clear=bool(body.clear))
        return {
            "ok": True,
            "cash_cny": snap.get("cash_cny"),
            "cash_filled": snap.get("cash_filled"),
            "cash_updated_at": snap.get("cash_updated_at"),
            "totals": snap.get("totals"),
        }
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, str(e)) from e


class PositionBody(BaseModel):
    code: str
    shares: float
    cost: float
    name: str | None = None
    notes: str | None = None
    max_weight_pct: float | None = None


def _positions_result(snap: dict[str, Any]) -> dict[str, Any]:
    from luckycat.follow_symbols import sync_follow_from_portfolio

    try:
        sync_follow_from_portfolio()
    except Exception:  # noqa: BLE001
        pass
    return {"ok": True, "positions": snap.get("positions"), "totals": snap.get("totals")}


@app.put("/api/portfolio/positions")
def api_portfolio_position_upsert(body: PositionBody) -> dict[str, Any]:
    """新增或修改一只持仓（纸面记录，不是下单）。"""
    from luckycat.portfolio_view import upsert_position

    try:
        snap = upsert_position(
            body.code,
            shares=body.shares,
            cost=body.cost,
            name=body.name,
            notes=body.notes,
            max_weight_pct=body.max_weight_pct,
        )
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, str(e)) from e
    return _positions_result(snap)


@app.delete("/api/portfolio/positions/{code}")
def api_portfolio_position_delete(code: str) -> dict[str, Any]:
    from luckycat.portfolio_view import remove_position

    try:
        snap = remove_position(code)
    except ValueError as e:
        raise HTTPException(404, str(e)) from e
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, str(e)) from e
    return _positions_result(snap)


@app.get("/api/dashboard")
def api_dashboard(quotes: bool = True) -> dict[str, Any]:
    """P1 持仓大盘：持仓 + 行内信号 + 为什么字段。默认附带 realtime 现价/涨跌。"""
    try:
        from luckycat.follow_symbols import sync_follow_from_portfolio

        sync_follow_from_portfolio()
        return holdings_dashboard_snapshot(quotes=quotes)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, str(e)) from e


@app.get("/api/board")
def api_board(quotes: bool = True, overlay: bool = True) -> dict[str, Any]:
    """日更买卖板。默认附带 realtime 现价/涨跌，并合并今日盘中 overlay。"""
    try:
        from luckycat.board_view import apply_intraday_overlay, attach_realtime_quotes

        board = action_board_snapshot()
        if overlay:
            apply_intraday_overlay(board)
        if quotes:
            attach_realtime_quotes(board)
        return board
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, str(e)) from e


@app.get("/api/signals")
def api_signals(as_of: str | None = None) -> dict[str, Any]:
    as_of = _safe_day(as_of)
    try:
        return load_signals(as_of)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, str(e)) from e


class FollowAddBody(BaseModel):
    code: str
    name: str | None = None
    kind: str | None = None
    note: str | None = None


@app.get("/api/follow")
def api_list_follow(quotes: bool = True) -> dict[str, Any]:
    """关注列表。默认附带腾讯/新浪实时现价与涨跌（与盯盘/大盘同源，不造数）。"""
    from luckycat.follow_symbols import (
        analysis_universe_codes,
        list_follow_symbols,
        sync_follow_from_portfolio,
    )

    sync = sync_follow_from_portfolio()
    symbols = list_follow_symbols()
    out: dict[str, Any] = {
        "symbols": symbols,
        "universe": analysis_universe_codes(),
        "sync": sync,
    }
    if quotes and symbols:
        from a_share_data.realtime import fetch_realtime_quotes

        codes = [str(s.get("code") or "") for s in symbols if s.get("code")]
        try:
            rt = fetch_realtime_quotes(codes)
        except Exception as e:  # noqa: BLE001
            for row in symbols:
                row["last"] = None
                row["chg"] = None
                row["chg_pct"] = None
                row["prev_close"] = None
                row["quote_time"] = None
                row["quote_error"] = f"{type(e).__name__}: {e}"
            out["quotes_meta"] = {
                "fetched_at": None,
                "provider": None,
                "errors": {"_all": f"{type(e).__name__}: {e}"},
            }
            return out
        qmap = rt.get("quotes") or {}
        errors = rt.get("errors") or {}
        for row in symbols:
            code = str(row.get("code") or "")
            q = qmap.get(code) or {}
            row["last"] = q.get("last")
            row["chg"] = q.get("chg")
            row["chg_pct"] = q.get("chg_pct")
            row["prev_close"] = q.get("prev_close")
            row["quote_time"] = q.get("quote_time")
            if code in errors and not q:
                row["quote_error"] = errors[code]
            else:
                row.pop("quote_error", None)
            if not row.get("name") and q.get("name"):
                row["name"] = q.get("name")
        out["quotes_meta"] = {
            "fetched_at": rt.get("fetched_at"),
            "provider": rt.get("provider"),
            "errors": errors,
        }
    return out


@app.post("/api/follow")
def api_add_follow(body: FollowAddBody) -> dict[str, Any]:
    from luckycat.follow_symbols import add_follow_symbol

    try:
        return add_follow_symbol(
            body.code, name=body.name, kind=body.kind, note=body.note
        )
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@app.delete("/api/follow/{code}")
def api_delete_follow(code: str) -> dict[str, Any]:
    from luckycat.follow_symbols import remove_follow_symbol

    try:
        return remove_follow_symbol(code)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@app.get("/api/pipeline/latest")
def api_pipeline_latest() -> dict[str, Any]:
    latest = load_latest_pipeline()
    return latest or {"empty": True}


@app.get("/api/alerts")
def api_alerts(as_of: str | None = None) -> dict[str, Any]:
    """阶段 3：相对昨日动作变化（internal/alerts）。"""
    from luckycat.alerts import alerts_dir, load_alerts
    from luckycat.board_view import latest_as_of

    day = _safe_day(as_of) or latest_as_of()
    data = load_alerts(day)
    latest_md = alerts_dir() / "latest.md"
    return {
        "as_of": day,
        "empty": data is None,
        "alert": data,
        "latest_md": latest_md.read_text(encoding="utf-8") if latest_md.exists() else None,
    }


@app.get("/api/watch/status")
def api_watch_status(history: bool = False) -> dict[str, Any]:
    """盘中盯盘：上次/下次运行、今日触发数、今日模型调用数、最近盘中提醒。

    默认 recent_alerts = 今日 ∩ 当前分析宇宙（无 code 的系统提醒保留）；
    `history=1` 时不过滤宇宙（仍限今日文件）。
    """
    from luckycat.intraday_buy import buy_config_knobs
    from luckycat.intraday_watch import status

    try:
        out = status(history=history)
        knobs = buy_config_knobs()
        thr = dict(out.get("thresholds") or {})
        thr["no_chase_pct"] = knobs["no_chase_pct"]
        thr["no_chase_pct_20cm"] = knobs["no_chase_pct_20cm"]
        out["thresholds"] = thr
        out["llm_buy_enabled"] = knobs["llm_buy_enabled"]
        out["operator"] = {"can_run": True, "can_force": True}
        return out
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, str(e)) from e


class WatchSettingsBody(BaseModel):
    overrides: dict[str, Any] = Field(default_factory=dict)


@app.get("/api/watch/settings")
def api_watch_settings_get() -> dict[str, Any]:
    """盯盘安全子集阈值：默认 / 覆盖 / env / 生效值（不含密钥）。"""
    from luckycat.watch_settings import effective_settings

    try:
        return effective_settings()
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, str(e)) from e


@app.put("/api/watch/settings")
def api_watch_settings_put(body: WatchSettingsBody) -> dict[str, Any]:
    """更新盯盘安全子集覆盖值；env 仍优先于覆盖。"""
    from luckycat.watch_settings import effective_settings, save_overrides

    try:
        cleaned = save_overrides(body.overrides or {})
        out = effective_settings()
        out["saved"] = cleaned
        out["ok"] = True
        return out
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, str(e)) from e


class WatchRunBody(BaseModel):
    force: bool = False
    notify: bool = True
    use_llm: bool = True


_WATCH_RUN_GATE = threading.Lock()
_WATCH_RUN_LAST: dict[str, float] = {}
_WATCH_RUN_BUSY: set[str] = set()


@app.post("/api/watch/run")
def api_watch_run(request: Request, body: WatchRunBody) -> dict[str, Any]:
    """立即跑一轮盘中盯盘。已登录即操作员；盘外可 force。"""
    import time

    from luckycat.intraday_watch import run_once

    tenant_id = tenant.current_id()
    now = time.time()
    with _WATCH_RUN_GATE:
        if tenant_id in _WATCH_RUN_BUSY:
            raise HTTPException(409, "已有一轮盯盘在跑")
        if now - _WATCH_RUN_LAST.get(tenant_id, 0.0) < 60:
            raise HTTPException(429, "距上次跑一轮不足 60 秒")
        _WATCH_RUN_BUSY.add(tenant_id)
        _WATCH_RUN_LAST[tenant_id] = now
    try:
        result = run_once(
            force=bool(body.force),
            notify=bool(body.notify),
            use_llm=bool(body.use_llm),
            username=getattr(request.state, "user", None),
        )
        if result.get("skipped"):
            return {
                "ok": True,
                "skipped": True,
                "reason": result.get("reason") or "skipped",
                "ran_at": result.get("at"),
                "summary": None,
            }
        return {
            "ok": bool(result.get("ok", True)),
            "skipped": False,
            "reason": None,
            "ran_at": result.get("at"),
            "summary": {
                "triggers": result.get("new_triggers"),
                "alerts": len(result.get("alerts") or []),
                "pushes_sent": sum(
                    1 for p in (result.get("pushes") or []) if p.get("ok")
                ),
                "llm_calls": result.get("llm_calls"),
                "llm_buy_calls": result.get("llm_buy_calls"),
                "errors": result.get("errors") or [],
            },
        }
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, str(e)) from e
    finally:
        with _WATCH_RUN_GATE:
            _WATCH_RUN_BUSY.discard(tenant_id)


# ----- 用户定时任务（挂 capabilities；游客禁用）-----


class ScheduleTaskCreateBody(BaseModel):
    title: str = ""
    kind: str
    capability_id: str
    params: dict[str, Any] = Field(default_factory=dict)
    schedule: dict[str, Any] = Field(default_factory=dict)
    # 便捷字段（与顾问工具对齐；也可全部塞进 schedule）
    time: str | None = None
    slot: str | None = None
    at: str | None = None
    code: str | None = None
    price: float | None = None
    op: str | None = None


class ScheduleTaskUpdateBody(BaseModel):
    title: str | None = None
    capability_id: str | None = None
    params: dict[str, Any] | None = None
    schedule: dict[str, Any] | None = None
    status: str | None = None
    time: str | None = None
    slot: str | None = None
    at: str | None = None
    code: str | None = None
    price: float | None = None
    op: str | None = None


def _schedule_owner(request: Request) -> str:
    _forbid_guest(request, "使用定时任务")
    return str(getattr(request.state, "user_id", None) or tenant.current_id())


def _merge_schedule_fields(
    kind: str,
    schedule: dict[str, Any] | None,
    *,
    time: str | None = None,
    slot: str | None = None,
    at: str | None = None,
    code: str | None = None,
    price: float | None = None,
    op: str | None = None,
) -> dict[str, Any]:
    sched = dict(schedule or {})
    if time:
        sched["time"] = time
    if slot:
        sched["slot"] = slot
    if at:
        sched["at"] = at
    if code:
        sched["code"] = code
    if price is not None:
        sched["price"] = price
    if op:
        sched["op"] = op
    if kind == "trading_day_time" and not sched.get("time") and not sched.get("slot"):
        # 盘前能力默认 09:00 由 store / 工具侧处理；API 层留给调用方显式传
        pass
    return sched


def _schedule_http(out: dict[str, Any]) -> dict[str, Any]:
    if not out.get("ok"):
        raise HTTPException(400, out.get("error") or "操作失败")
    return out


@app.get("/api/schedule/capabilities")
def api_schedule_capabilities(request: Request) -> dict[str, Any]:
    """可挂定时任务的能力列表（只读摘要）。"""
    _forbid_guest(request, "查看定时能力")
    from luckycat.capabilities import list_capability_summaries

    rows = list_capability_summaries(for_agent=True)
    return {"ok": True, "capabilities": rows}


@app.get("/api/schedule/tasks")
def api_schedule_tasks_list(request: Request, status: str | None = None) -> dict[str, Any]:
    """列出当前用户定时任务（默认不含已取消）。"""
    owner = _schedule_owner(request)
    from luckycat import schedule_store as store

    include_cancelled = (status or "").strip().lower() == "all"
    st = None if include_cancelled or not status else status.strip()
    if include_cancelled:
        tasks = store.list_tasks(owner=owner, include_cancelled=True)
    elif st:
        tasks = store.list_tasks(owner=owner, status=st)
    else:
        tasks = store.list_tasks(owner=owner, status=None, include_cancelled=False)
    return {"ok": True, "tasks": tasks, "count": len(tasks)}


@app.post("/api/schedule/tasks")
def api_schedule_tasks_create(request: Request, body: ScheduleTaskCreateBody) -> dict[str, Any]:
    owner = _schedule_owner(request)
    from luckycat import schedule_store as store

    kind = (body.kind or "").strip()
    cid = (body.capability_id or "").strip()
    if kind == "premarket_review":  # 容错：有人把能力 id 填到 kind
        raise HTTPException(400, "kind 须为 trading_day_time / one_shot / price_alert")
    sched = _merge_schedule_fields(
        kind,
        body.schedule,
        time=body.time,
        slot=body.slot,
        at=body.at,
        code=body.code,
        price=body.price,
        op=body.op,
    )
    if kind == "trading_day_time" and not sched.get("time") and not sched.get("slot"):
        if cid == "premarket_review":
            try:
                from luckycat.premarket_review import SUGGESTED_DEFAULT_TIME

                sched["time"] = SUGGESTED_DEFAULT_TIME
            except Exception:  # noqa: BLE001
                sched["time"] = "09:00"
        elif cid == "closing_review":
            sched["slot"] = "after_close"
    if kind == "price_alert":
        cid = cid or "price_alert"
    out = store.create_task(
        owner=owner,
        title=(body.title or "").strip(),
        kind=kind,
        schedule=sched,
        capability_id=cid,
        params=dict(body.params or {}),
    )
    return _schedule_http(out)


@app.get("/api/schedule/tasks/{task_id}")
def api_schedule_task_get(request: Request, task_id: str) -> dict[str, Any]:
    owner = _schedule_owner(request)
    from luckycat import schedule_store as store

    task = store.get_task(owner=owner, task_id=_safe_id(task_id, "task_id"))
    if not task or task.get("status") == "cancelled":
        # 已取消仍可读详情（便于审计）；不存在才 404
        if not task:
            raise HTTPException(404, "任务不存在")
    return {"ok": True, "task": task}


@app.put("/api/schedule/tasks/{task_id}")
def api_schedule_task_update(
    request: Request, task_id: str, body: ScheduleTaskUpdateBody
) -> dict[str, Any]:
    owner = _schedule_owner(request)
    from luckycat import schedule_store as store

    tid = _safe_id(task_id, "task_id")
    existing = store.get_task(owner=owner, task_id=tid)
    if not existing:
        raise HTTPException(404, "任务不存在")
    kind = existing.get("kind") or ""
    sched = None
    if any(
        x is not None
        for x in (body.schedule, body.time, body.slot, body.at, body.code, body.price, body.op)
    ):
        base = dict(body.schedule) if body.schedule is not None else dict(existing.get("schedule") or {})
        sched = _merge_schedule_fields(
            kind,
            base,
            time=body.time,
            slot=body.slot,
            at=body.at,
            code=body.code,
            price=body.price,
            op=body.op,
        )
    out = store.update_task(
        owner=owner,
        task_id=tid,
        title=body.title,
        schedule=sched,
        capability_id=body.capability_id,
        params=body.params,
        status=body.status,
    )
    return _schedule_http(out)


@app.post("/api/schedule/tasks/{task_id}/pause")
def api_schedule_task_pause(request: Request, task_id: str) -> dict[str, Any]:
    owner = _schedule_owner(request)
    from luckycat import schedule_store as store

    return _schedule_http(
        store.update_task(owner=owner, task_id=_safe_id(task_id, "task_id"), status="paused")
    )


@app.post("/api/schedule/tasks/{task_id}/resume")
def api_schedule_task_resume(request: Request, task_id: str) -> dict[str, Any]:
    owner = _schedule_owner(request)
    from luckycat import schedule_store as store

    return _schedule_http(
        store.update_task(owner=owner, task_id=_safe_id(task_id, "task_id"), status="active")
    )


@app.delete("/api/schedule/tasks/{task_id}")
def api_schedule_task_delete(request: Request, task_id: str) -> dict[str, Any]:
    owner = _schedule_owner(request)
    from luckycat import schedule_store as store

    return _schedule_http(store.cancel_task(owner=owner, task_id=_safe_id(task_id, "task_id")))


@app.post("/api/schedule/tasks/{task_id}/run")
def api_schedule_task_run(request: Request, task_id: str) -> dict[str, Any]:
    """立即运行一次（写入 runs；不依赖日历到期）。"""
    import uuid

    owner = _schedule_owner(request)
    from luckycat import schedule_store as store
    from luckycat.scheduler import execute_task

    tid = _safe_id(task_id, "task_id")
    task = store.get_task(owner=owner, task_id=tid)
    if not task:
        raise HTTPException(404, "任务不存在")
    if task.get("status") == "cancelled":
        raise HTTPException(400, "任务已取消")
    planned = f"manual:{datetime.now(TZ).strftime('%Y%m%dT%H%M%S')}:{uuid.uuid4().hex[:8]}"
    try:
        out = execute_task(task, planned_for=planned)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, str(e)[:300]) from e
    return {"ok": bool(out.get("ok")), "result": out, "planned_for": planned}


@app.get("/api/schedule/runs")
def api_schedule_runs(
    request: Request,
    task_id: str | None = None,
    limit: int = 20,
) -> dict[str, Any]:
    owner = _schedule_owner(request)
    from luckycat import schedule_store as store

    tid = _safe_id(task_id, "task_id") if task_id else None
    runs = store.list_runs(owner=owner, task_id=tid, limit=limit)
    return {"ok": True, "runs": runs, "count": len(runs)}


@app.get("/api/ledger")
def api_ledger(as_of: str | None = None) -> dict[str, Any]:
    """阶段 3：纸面台账快照。"""
    from luckycat.board_view import latest_as_of
    from luckycat.paper_ledger import load_ledger

    day = _safe_day(as_of) or latest_as_of()
    data = load_ledger(day)
    return {"as_of": day, "empty": data is None, "ledger": data}


@app.get("/api/release-window")
def api_release_window() -> dict[str, Any]:
    """opc release-gated：3 交易日观察窗口状态。"""
    from luckycat.release_window import load_window_state, window_dir

    state = load_window_state()
    readme = window_dir() / "README.md"
    return {
        "state": state,
        "readme": readme.read_text(encoding="utf-8") if readme.exists() else None,
    }


def _do_refresh() -> dict[str, Any]:
    tenant_id = tenant.current_id()
    with _lock:
        if tenant_id in _refreshing:
            raise RuntimeError("已有刷新在进行中")
        _refreshing.add(tenant_id)
    pipeline_lock.set_error(None)
    try:
        return refresh_and_persist()
    except Exception as e:  # noqa: BLE001
        pipeline_lock.set_error(str(e))
        raise
    finally:
        with _lock:
            _refreshing.discard(tenant_id)


def _do_run_portfolio(*, gate: str | None, mode: str) -> dict[str, Any]:
    from luckycat.graph import run_portfolio

    gen = pipeline_lock.acquire()
    try:
        today = datetime.now(TZ).strftime("%Y-%m-%d")
        result = run_portfolio(mode=mode or "dry_run", as_of=today, liquidity_gate=gate)
        summary = pipeline_summary(result)
        save_latest_pipeline(summary)
        return summary
    except Exception as e:  # noqa: BLE001
        pipeline_lock.set_error(str(e))
        raise
    finally:
        pipeline_lock.release(gen)


def _do_run_symbol(code: str, *, mode: str) -> dict[str, Any]:
    from luckycat.graph import run_symbol

    result = run_symbol(code, mode=mode or "dry_run")
    summary = pipeline_summary(result)
    save_latest_pipeline(summary)
    card = (result.get("signals") or {}).get(code)
    return {"summary": summary, "card": card, "errors": result.get("errors") or []}


async def _job_refresh() -> None:
    await _broadcast({"type": "status", "data": {**_status(), "refreshing": True}})
    try:
        data = await _run_in_thread(_do_refresh)
        await _broadcast({"type": "holdings", "data": data})
    except Exception as e:  # noqa: BLE001
        await _broadcast({"type": "error", "message": str(e)})
    finally:
        await _broadcast({"type": "status", "data": _status()})


async def _job_run_portfolio(*, gate: str | None, mode: str) -> dict[str, Any] | None:
    await _broadcast({"type": "status", "data": {**_status(), "running": True}})
    try:
        summary = await _run_in_thread(_do_run_portfolio, gate=gate, mode=mode)
        await _broadcast({"type": "pipeline", "data": summary})
        if summary.get("board"):
            await _broadcast({"type": "board", "data": summary["board"]})
        try:
            await _broadcast({"type": "holdings", "data": snapshot()})
        except Exception:  # noqa: BLE001
            pass
        return summary
    except Exception as e:  # noqa: BLE001
        await _broadcast({"type": "error", "message": str(e)})
        return None
    finally:
        await _broadcast({"type": "status", "data": _status()})


@app.post("/api/refresh")
async def api_refresh(async_mode: bool = False) -> dict[str, Any]:
    if async_mode:
        asyncio.create_task(_job_refresh())
        return {"ok": True, "refreshing": True}
    try:
        await _broadcast({"type": "status", "data": {**_status(), "refreshing": True}})
        data = await _run_in_thread(_do_refresh)
        await _broadcast({"type": "holdings", "data": data})
        await _broadcast({"type": "status", "data": _status()})
        return data
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, str(e)) from e


@app.post("/api/run-portfolio")
async def api_run_portfolio(body: RunPortfolioBody) -> dict[str, Any]:
    if body.async_mode:
        asyncio.create_task(_job_run_portfolio(gate=body.gate, mode=body.mode))
        return {"ok": True, "running": True}
    try:
        summary = await _run_in_thread(
            _do_run_portfolio, gate=body.gate, mode=body.mode
        )
        await _broadcast({"type": "pipeline", "data": summary})
        if summary.get("board"):
            await _broadcast({"type": "board", "data": summary["board"]})
        return summary
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, str(e)) from e


@app.post("/api/run-daily")
async def api_run_daily(body: RunDailyBody) -> dict[str, Any]:
    """交易日日更：复盘 + 纸面台账 + alerts + 微信/飞书通知。"""

    def _do() -> dict[str, Any]:
        from luckycat.daily_job import run_daily

        return run_daily(
            mode=body.mode or "dry_run",
            liquidity_gate=body.gate,
            force=body.force,
            notify=body.notify,
            notify_even_if_unchanged=body.notify_always,
        )

    try:
        out = await _run_in_thread(_do)
        if out.get("board_path"):
            await _broadcast({"type": "daily", "data": out})
        return out
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, str(e)) from e


class WechatSettingsBody(BaseModel):
    provider: str | None = None
    token: str | None = None
    uids: str | None = None
    clear_token: bool = False


def _request_owner(request: Request) -> str | None:
    return getattr(request.state, "user", None)


@app.get("/api/notify/wechat")
def api_notify_wechat_get(request: Request) -> dict[str, Any]:
    """微信推送设置（安全视图：无完整 Token）。"""
    from luckycat.notify_settings import wechat_settings_public

    try:
        return wechat_settings_public(owner=_request_owner(request))
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, str(e)) from e


@app.put("/api/notify/wechat")
def api_notify_wechat_put(request: Request, body: WechatSettingsBody) -> dict[str, Any]:
    """保存微信推送覆盖到 internal/notify/wechat.json；env 仍优先。"""
    from luckycat.notify_settings import save_wechat_settings, wechat_settings_public

    _forbid_guest(request, "配置推送")
    try:
        out = save_wechat_settings(
            provider=body.provider,
            token=body.token,
            uids=body.uids,
            clear_token=bool(body.clear_token),
        )
        # 覆盖返回中的 clawbot 视图为当前登录用户
        pub = wechat_settings_public(owner=_request_owner(request))
        out = {**out, **{k: pub[k] for k in ("clawbot", "luckycat_username") if k in pub}}
        out["saved"] = True
        return out
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, str(e)) from e


class WeixinLoginStartBody(BaseModel):
    force: bool = False


class WeixinLoginPollBody(BaseModel):
    session_id: str
    verify_code: str | None = None


@app.post("/api/notify/weixin/login/start")
async def api_weixin_login_start(
    request: Request, body: WeixinLoginStartBody | None = None
) -> dict[str, Any]:
    """发起个人微信 ClawBot 扫码登录；绑定当前登录账号。"""

    force = bool(body.force) if body else False
    owner = _request_owner(request)

    def _do() -> dict[str, Any]:
        from luckycat.weixin_clawbot import start_login

        return start_login(force=force, owner_username=owner)

    try:
        return await _run_in_thread(_do)
    except PermissionError as e:
        raise HTTPException(403, str(e)) from e
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, str(e)[:300]) from e


@app.post("/api/notify/weixin/login/poll")
async def api_weixin_login_poll(request: Request, body: WeixinLoginPollBody) -> dict[str, Any]:
    """长轮询扫码状态；confirmed 时落盘凭据到当前账号（脱敏响应）。"""

    session_id = (body.session_id or "").strip()
    if not session_id:
        raise HTTPException(422, "缺少 session_id")
    owner = _request_owner(request)

    def _do() -> dict[str, Any]:
        from luckycat.weixin_clawbot import poll_login

        return poll_login(session_id, verify_code=body.verify_code, owner_username=owner)

    try:
        out = await _run_in_thread(_do)
        if isinstance(out, dict):
            for k in ("bot_token", "token", "Authorization"):
                out.pop(k, None)
        return out
    except PermissionError as e:
        raise HTTPException(403, str(e)) from e
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, str(e)[:300]) from e


@app.post("/api/notify/weixin/logout")
def api_weixin_logout(request: Request) -> dict[str, Any]:
    """清除当前登录账号的 ClawBot 凭据。"""
    from luckycat.notify_settings import wechat_settings_public
    from luckycat.weixin_clawbot import disconnect

    owner = _request_owner(request)
    try:
        out = disconnect(owner=owner)
        pub = wechat_settings_public(owner=owner)
        return {**out, "wechat": pub}
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, str(e)[:300]) from e


@app.post("/api/notify/test")
async def api_notify_test(request: Request, body: NotifyTestBody | None = None) -> dict[str, Any]:
    """手动发一条测试推送，验证 WECHAT_PUSH_* / FEISHU_WEBHOOK。"""

    _forbid_guest(request, "发送推送")

    channel = (body.channel if body else "wechat") or "wechat"

    def _do() -> dict[str, Any]:
        from luckycat.notify import send_test_message

        return send_test_message(channel)

    try:
        out = await _run_in_thread(_do)
        # 绝不把可能含 token 的原始错误全文直接放大；已有通道层 scrub
        if isinstance(out, dict) and out.get("error"):
            from luckycat.notify import wechat_token
            from luckycat.weixin_clawbot import load_credentials

            tok = wechat_token()
            err = str(out.get("error"))
            if tok and tok in err:
                err = err.replace(tok, "***")
            bot = str(load_credentials().get("bot_token") or "")
            if bot and bot in err:
                err = err.replace(bot, "***")
            out = {**out, "error": err}
        return out
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, str(e)) from e


@app.post("/api/run-symbol")
async def api_run_symbol(body: RunSymbolBody) -> dict[str, Any]:
    from luckycat.follow_symbols import normalize_code

    try:
        code = normalize_code(body.code)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    try:
        out = await _run_in_thread(_do_run_symbol, code, mode=body.mode)
        if out.get("summary"):
            await _broadcast({"type": "pipeline", "data": out["summary"]})
            board = (out["summary"] or {}).get("board")
            if board:
                await _broadcast({"type": "board", "data": board})
        return out
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, str(e)) from e


def _default_chat_mode() -> str:
    try:
        from luckycat.llm_client import llm_config

        return "llm" if llm_config().get("ready") else "dry_run"
    except Exception:  # noqa: BLE001
        return "dry_run"


def _do_chat(
    *,
    message: str,
    conversation_id: str | None,
    mode: str,
    verify: bool,
    images: list[dict[str, Any]] | None = None,
    owner: str | None = None,
    step_queue: list[dict[str, Any]] | None = None,
    manage_lock: bool = True,
    lock_generation: int | None = None,
) -> dict[str, Any]:
    from luckycat.chat_runner import run_chat

    cid = conversation_id or ""
    gen = lock_generation
    if manage_lock:
        gen = pipeline_lock.acquire()
    if cid:
        _clear_cancel(cid)
    try:

        def on_step(evt: dict[str, Any]) -> None:
            if step_queue is not None:
                step_queue.append({"kind": "step", **evt})

        def on_llm_delta(evt: dict[str, Any]) -> None:
            if step_queue is not None:
                step_queue.append({"kind": "llm", **evt})

        def on_card(card: dict[str, Any]) -> None:
            if step_queue is not None:
                step_queue.append(
                    {"kind": "card", "code": card.get("code"), "card": card}
                )

        return run_chat(
            message,
            mode=mode,
            conversation_id=conversation_id,
            verify=verify,
            images=images,
            owner=owner,
            on_step=on_step,
            on_llm_delta=on_llm_delta,
            on_card=on_card,
            should_cancel=(lambda: _is_cancelled(cid)) if cid else None,
        )
    except Exception as e:  # noqa: BLE001
        pipeline_lock.set_error(str(e))
        raise
    finally:
        if cid:
            _clear_cancel(cid)
        if manage_lock:
            pipeline_lock.release(gen)


async def _job_chat(
    *,
    message: str,
    conversation_id: str,
    mode: str,
    verify: bool,
    images: list[dict[str, Any]] | None = None,
    owner: str | None = None,
) -> dict[str, Any] | None:
    try:
        gen = pipeline_lock.acquire()
    except RuntimeError:
        await _broadcast({"type": "error", "message": "已有流水线在运行"})
        return None

    await _broadcast(
        {
            "type": "chat_status",
            "data": {"running": True, "conversation_id": conversation_id},
        }
    )
    await _broadcast({"type": "status", "data": {**_status(), "running": True}})
    step_queue: list[dict[str, Any]] = []

    async def pump() -> None:
        idx = 0
        while True:
            while idx < len(step_queue):
                evt = step_queue[idx]
                idx += 1
                kind = evt.get("kind") or "step"
                if kind == "llm":
                    msg_type = "chat_llm"
                elif kind == "card":
                    msg_type = "chat_card"
                else:
                    msg_type = "chat_step"
                await _broadcast(
                    {
                        "type": msg_type,
                        "data": {**evt, "conversation_id": conversation_id},
                    }
                )
            await asyncio.sleep(0.05)
            still = pipeline_lock.snapshot()["running"]
            if not still and idx >= len(step_queue):
                break

    pump_task = asyncio.create_task(pump())
    try:
        out = await _run_in_thread(
            _do_chat,
            message=message,
            conversation_id=conversation_id,
            mode=mode,
            verify=verify,
            images=images,
            owner=owner,
            step_queue=step_queue,
            manage_lock=False,
            lock_generation=gen,
        )
        await asyncio.sleep(0.12)
        await _broadcast({"type": "chat_result", "data": out})
        if out.get("summary"):
            await _broadcast({"type": "pipeline", "data": out["summary"]})
            board = (out.get("summary") or {}).get("board")
            if board:
                await _broadcast({"type": "board", "data": board})
        return out
    except Exception as e:  # noqa: BLE001
        await _broadcast({"type": "error", "message": str(e)})
        return None
    finally:
        pipeline_lock.release(gen)
        await asyncio.sleep(0.15)
        pump_task.cancel()
        await _broadcast({"type": "status", "data": _status()})
        await _broadcast(
            {
                "type": "chat_status",
                "data": {"running": False, "conversation_id": conversation_id},
            }
        )


def _chat_images_payload(body: ChatBody) -> list[dict[str, Any]]:
    return [
        {"data_url": img.data_url, "name": img.name}
        for img in (body.images or [])
        if img and img.data_url
    ]


@app.post("/api/chat")
async def api_chat(request: Request, body: ChatBody) -> dict[str, Any]:
    import uuid

    message = (body.message or "").strip()
    images = _chat_images_payload(body)
    if not message and not images:
        raise HTTPException(400, "缺少 message")
    mode = (body.mode or "").strip() or _default_chat_mode()
    conversation_id = (
        _safe_id(body.conversation_id, "conversation_id")
        if (body.conversation_id or "").strip()
        else uuid.uuid4().hex[:12]
    )
    owner = str(getattr(request.state, "user", None) or "").strip() or None
    if body.async_mode:
        asyncio.create_task(
            _job_chat(
                message=message,
                conversation_id=conversation_id,
                mode=mode,
                verify=body.verify,
                images=images,
                owner=owner,
            )
        )
        return {
            "ok": True,
            "running": True,
            "conversation_id": conversation_id,
            "mode": mode,
        }
    step_queue: list[dict[str, Any]] = []
    try:

        async def pump() -> None:
            idx = 0
            while True:
                while idx < len(step_queue):
                    evt = step_queue[idx]
                    idx += 1
                    kind = evt.get("kind") or "step"
                    msg_type = {"llm": "chat_llm", "card": "chat_card"}.get(kind, "chat_step")
                    await _broadcast(
                        {
                            "type": msg_type,
                            "data": {
                                **evt,
                                "conversation_id": conversation_id,
                            },
                        }
                    )
                await asyncio.sleep(0.05)
                still = pipeline_lock.snapshot()["running"]
                if not still and idx >= len(step_queue):
                    break

        await _broadcast({"type": "status", "data": {**_status(), "running": True}})
        pump_task = asyncio.create_task(pump())
        try:
            out = await _run_in_thread(
                _do_chat,
                message=message,
                conversation_id=conversation_id,
                mode=mode,
                verify=body.verify,
                images=images,
                owner=owner,
                step_queue=step_queue,
                manage_lock=True,
            )
            await asyncio.sleep(0.1)
            await _broadcast({"type": "chat_result", "data": out})
            return out
        finally:
            pump_task.cancel()
            await _broadcast({"type": "status", "data": _status()})
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, str(e)) from e


@app.post("/api/chat/stream")
async def api_chat_stream(request: Request, body: ChatBody):
    """SSE：步骤与 LLM 增量与落盘同源事件推送。"""
    import uuid

    from fastapi.responses import StreamingResponse
    from luckycat.graph import PipelineCancelled

    message = (body.message or "").strip()
    images = _chat_images_payload(body)
    if not message and not images:
        raise HTTPException(400, "缺少 message")
    mode = (body.mode or "").strip() or _default_chat_mode()
    conversation_id = (
        _safe_id(body.conversation_id, "conversation_id")
        if (body.conversation_id or "").strip()
        else uuid.uuid4().hex[:12]
    )
    owner = str(getattr(request.state, "user", None) or "").strip() or None
    step_queue: list[dict[str, Any]] = []

    def sse(event: str, data: dict[str, Any]) -> str:
        return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"

    async def event_gen():
        yield sse(
            "meta",
            {"conversation_id": conversation_id, "mode": mode, "running": True},
        )
        try:
            lock_gen = pipeline_lock.acquire()
        except RuntimeError:
            yield sse("error", {"message": "已有流水线在运行", "step": "busy"})
            yield sse("done", {"ok": False})
            return

        pump_alive = True

        async def pump():
            idx = 0
            while pump_alive:
                while idx < len(step_queue):
                    evt = step_queue[idx]
                    idx += 1
                    kind = evt.get("kind") or "step"
                    if kind == "llm":
                        yield_evt = ("llm", {**evt, "conversation_id": conversation_id})
                    elif kind == "card":
                        yield_evt = ("card", {**evt, "conversation_id": conversation_id})
                    else:
                        yield_evt = ("step", {**evt, "conversation_id": conversation_id})
                    # store for outer gen via queue
                    await out_q.put(yield_evt)
                await asyncio.sleep(0.04)
                still = pipeline_lock.snapshot()["running"]
                if not still and idx >= len(step_queue):
                    break
            await out_q.put(None)

        out_q: asyncio.Queue = asyncio.Queue()
        pump_task = asyncio.create_task(pump())
        # _run_in_thread 已返回 Future，勿再 create_task
        task = _run_in_thread(
            _do_chat,
            message=message,
            conversation_id=conversation_id,
            mode=mode,
            verify=body.verify,
            images=images,
            owner=owner,
            step_queue=step_queue,
            manage_lock=False,
            lock_generation=lock_gen,
        )
        last_ping = time.monotonic()
        try:
            while True:
                if task.done() and out_q.empty():
                    await asyncio.sleep(0.08)
                    if out_q.empty():
                        break
                try:
                    item = await asyncio.wait_for(out_q.get(), timeout=0.2)
                except asyncio.TimeoutError:
                    # 保活注释，避免 Cloudflare/Nginx 空闲断流（约 100s）
                    if time.monotonic() - last_ping >= 15:
                        yield ": keepalive\n\n"
                        last_ping = time.monotonic()
                    continue
                if item is None:
                    break
                ev_name, payload = item
                yield sse(ev_name, payload)
                last_ping = time.monotonic()
                await _broadcast(
                    {
                        "type": {"llm": "chat_llm", "card": "chat_card"}.get(ev_name, "chat_step"),
                        "data": payload,
                    }
                )
            try:
                out = await task
            except PipelineCancelled as e:
                yield sse(
                    "error",
                    {
                        "message": str(e),
                        "step": "cancelled",
                        "conversation_id": conversation_id,
                    },
                )
                yield sse("done", {"ok": False, "cancelled": True})
                return
            except Exception as e:  # noqa: BLE001
                yield sse(
                    "error",
                    {
                        "message": str(e),
                        "step": "error",
                        "conversation_id": conversation_id,
                    },
                )
                yield sse("done", {"ok": False})
                return
            await _broadcast({"type": "chat_result", "data": out})
            yield sse("result", out)
            yield sse("done", {"ok": True, "run_id": out.get("run_id")})
        finally:
            pump_alive = False
            # 正常/异常结束：按 generation 释放；若已被 cancel force_release，则 no-op
            pipeline_lock.release(lock_gen)
            pump_task.cancel()
            await _broadcast({"type": "status", "data": _status()})

    return StreamingResponse(
        event_gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@app.post("/api/chat/cancel")
def api_chat_cancel(body: ChatCancelBody) -> dict[str, Any]:
    cid = _safe_id(body.conversation_id, "conversation_id")
    # 必须同时标 conversation 取消 + 清全局 running，否则前端会一直卡「已有流水线在运行」
    out = pipeline_lock.cancel_and_unlock(cid)
    return {"ok": True, **out}


@app.get("/api/runs")
def api_list_runs(
    limit: int = 50,
    conversation_id: str | None = None,
    status: str | None = None,
) -> dict[str, Any]:
    from luckycat.run_store import list_runs, retention_days

    if conversation_id:
        conversation_id = _safe_id(conversation_id, "conversation_id")
    return {
        "runs": list_runs(
            limit=min(max(limit, 1), 200),
            conversation_id=conversation_id,
            status=status,
        ),
        "retention_days": retention_days(),
    }


@app.get("/api/runs/{run_id}")
def api_get_run(run_id: str) -> dict[str, Any]:
    from luckycat.run_store import load_run

    run_id = _safe_id(run_id, "run_id")
    try:
        return load_run(run_id)
    except FileNotFoundError as e:
        raise HTTPException(404, "run 不存在") from e


@app.get("/api/runs/{run_id}/files")
def api_run_files(run_id: str) -> dict[str, Any]:
    from luckycat.run_store import list_run_files

    run_id = _safe_id(run_id, "run_id")
    return {"run_id": run_id, "files": list_run_files(run_id)}


@app.get("/api/runs/{run_id}/files/{name:path}")
def api_run_file(run_id: str, name: str):
    from fastapi.responses import PlainTextResponse
    from luckycat.run_store import read_run_file

    run_id = _safe_id(run_id, "run_id")
    try:
        text, media = read_run_file(run_id, name)
    except FileNotFoundError as e:
        raise HTTPException(404, "文件不存在") from e
    return PlainTextResponse(text, media_type=media)


@app.get("/api/conversations")
def api_list_conversations(limit: int = 40) -> dict[str, Any]:
    from luckycat.chat_runner import list_conversations_tree

    return {
        "conversations": list_conversations_tree(limit=min(max(limit, 1), 100)),
    }


class ProjectCreateBody(BaseModel):
    name: str = "新项目"


class ProjectRenameBody(BaseModel):
    name: str


class ConversationProjectBody(BaseModel):
    project_id: str | None = None


@app.get("/api/chat-projects")
def api_list_chat_projects() -> dict[str, Any]:
    from luckycat.chat_projects import list_projects

    return {"projects": list_projects()}


@app.post("/api/chat-projects")
def api_create_chat_project(body: ProjectCreateBody) -> dict[str, Any]:
    from luckycat.chat_projects import create_project

    return create_project(body.name)


@app.patch("/api/chat-projects/{project_id}")
def api_rename_chat_project(project_id: str, body: ProjectRenameBody) -> dict[str, Any]:
    from luckycat.chat_projects import rename_project

    project_id = _safe_id(project_id, "project_id")
    try:
        return rename_project(project_id, body.name)
    except KeyError as e:
        raise HTTPException(404, "项目不存在") from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@app.delete("/api/chat-projects/{project_id}")
def api_delete_chat_project(project_id: str, ungroup: bool = True) -> dict[str, Any]:
    from luckycat.chat_projects import delete_project

    project_id = _safe_id(project_id, "project_id")
    return delete_project(project_id, ungroup=ungroup)


@app.patch("/api/conversations/{conversation_id}/project")
def api_set_conversation_project(
    conversation_id: str, body: ConversationProjectBody
) -> dict[str, Any]:
    from luckycat.chat_projects import set_conversation_project

    conversation_id = _safe_id(conversation_id, "conversation_id")
    project_id = _safe_id(body.project_id, "project_id") if body.project_id else None
    try:
        return set_conversation_project(conversation_id, project_id)
    except KeyError as e:
        raise HTTPException(404, "项目不存在") from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@app.delete("/api/conversations/{conversation_id}")
def api_delete_conversation(conversation_id: str) -> dict[str, Any]:
    from luckycat.chat_runner import delete_conversation

    conversation_id = _safe_id(conversation_id, "conversation_id")
    try:
        return delete_conversation(conversation_id)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@app.get("/api/conversations/{conversation_id}/messages")
def api_conversation_messages(conversation_id: str, limit: int = 200) -> dict[str, Any]:
    from luckycat.run_store import list_messages

    conversation_id = _safe_id(conversation_id, "conversation_id")
    return {
        "conversation_id": conversation_id,
        "messages": list_messages(conversation_id, limit=min(max(limit, 1), 500)),
    }


@app.get("/api/conversations/{conversation_id}/files")
def api_conversation_files(conversation_id: str) -> dict[str, Any]:
    from luckycat.chat_runner import list_conversation_files

    conversation_id = _safe_id(conversation_id, "conversation_id")
    return {
        "conversation_id": conversation_id,
        "files": list_conversation_files(conversation_id),
    }


@app.get("/api/conversations/{conversation_id}/files/{name}")
def api_conversation_file(conversation_id: str, name: str):
    from fastapi.responses import PlainTextResponse, Response
    from luckycat.chat_runner import read_conversation_bytes

    conversation_id = _safe_id(conversation_id, "conversation_id")
    try:
        data, media = read_conversation_bytes(conversation_id, name)
    except FileNotFoundError as e:
        raise HTTPException(404, "文件不存在") from e
    if media.startswith("image/"):
        return Response(content=data, media_type=media)
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as e:
        raise HTTPException(415, "非文本文件") from e
    return PlainTextResponse(text, media_type=media)


def _ws_origin_ok(ws: WebSocket) -> bool:
    """浏览器发起的连接必须来自本站页面，防止别的网站借用户的 Cookie 连进来。"""
    origin = (ws.headers.get("origin") or "").strip().rstrip("/")
    if not origin:
        return True  # 非浏览器客户端不带 Origin，靠 Cookie 鉴权

    def hostname(value: str) -> str:
        # 只比主机名：反代转发的 Host 常常不带端口
        return value.split("://", 1)[-1].split("/", 1)[0].rsplit(":", 1)[0].lower()

    allowed = {hostname(ws.headers.get("host") or ""), hostname(_public_base_url())}
    return hostname(origin) in allowed or origin in _origins or _cors_all


def _ws_tenant(ws: WebSocket) -> str | None:
    """这条连接属于谁；未登录返回 None。"""
    from luckycat import auth as luckycat_auth

    if not luckycat_auth.auth_configured():
        return tenant.OWNER
    if not _ws_origin_ok(ws):
        return None
    session = _session_from_token(ws.cookies.get(luckycat_auth.COOKIE_NAME))
    return session["user_id"] if session else None


@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket) -> None:
    tenant_id = _ws_tenant(ws)
    if tenant_id is None:
        await ws.close(code=4401)
        return
    await ws.accept()
    with tenant.use(tenant_id):
        await _ws_session(ws, tenant_id)


async def _ws_session(ws: WebSocket, tenant_id: str) -> None:
    async with _clients_lock:
        _clients[ws] = tenant_id
    try:
        await ws.send_text(json.dumps({"type": "status", "data": _status()}, ensure_ascii=False))
        try:
            await ws.send_text(
                json.dumps({"type": "holdings", "data": snapshot()}, ensure_ascii=False)
            )
            board = action_board_snapshot()
            await ws.send_text(json.dumps({"type": "board", "data": board}, ensure_ascii=False))
            latest = load_latest_pipeline()
            if latest:
                await ws.send_text(
                    json.dumps({"type": "pipeline", "data": latest}, ensure_ascii=False)
                )
        except Exception as e:  # noqa: BLE001
            await ws.send_text(
                json.dumps({"type": "error", "message": str(e)}, ensure_ascii=False)
            )

        while True:
            raw = await ws.receive_text()
            try:
                msg = json.loads(raw)
            except Exception:  # noqa: BLE001
                continue
            op = (msg or {}).get("op")
            if op in {"subscribe", "snapshot"}:
                await ws.send_text(
                    json.dumps({"type": "holdings", "data": snapshot()}, ensure_ascii=False)
                )
                await ws.send_text(
                    json.dumps(
                        {"type": "board", "data": action_board_snapshot()},
                        ensure_ascii=False,
                    )
                )
                await ws.send_text(
                    json.dumps({"type": "status", "data": _status()}, ensure_ascii=False)
                )
                latest = load_latest_pipeline()
                if latest:
                    await ws.send_text(
                        json.dumps({"type": "pipeline", "data": latest}, ensure_ascii=False)
                    )
            elif op == "refresh":
                asyncio.create_task(_job_refresh())
            elif op == "run_portfolio":
                asyncio.create_task(
                    _job_run_portfolio(
                        gate=msg.get("gate"),
                        mode=msg.get("mode") or "dry_run",
                    )
                )
            elif op == "ping":
                await ws.send_text(
                    json.dumps(
                        {"type": "pong", "ts": datetime.now(TZ).isoformat()},
                        ensure_ascii=False,
                    )
                )
    except WebSocketDisconnect:
        pass
    except RuntimeError:
        # 账号被停用时连接已由服务端关闭
        pass
    finally:
        async with _clients_lock:
            _clients.pop(ws, None)
