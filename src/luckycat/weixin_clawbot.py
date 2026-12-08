"""微信 ClawBot（iLink）通道：对照 @tencent-weixin/openclaw-weixin 协议的纯 Python 实现。

不依赖 OpenClaw Gateway。凭据落在 paths.INTERNAL/notify/（随租户隔离），永不进 git。
"""

from __future__ import annotations

import base64
import json
import os
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from . import paths

TZ = timezone(timedelta(hours=8))

# 与插件 package.json ilink_appid / version 对齐（2.4.10 → 0x0002040A）
ILINK_APP_ID = "bot"
ILINK_APP_CLIENT_VERSION = ((2 & 0xFF) << 16) | ((4 & 0xFF) << 8) | (10 & 0xFF)
DEFAULT_BASE_URL = "https://ilinkai.weixin.qq.com"
DEFAULT_BOT_TYPE = "3"
CHANNEL_VERSION = "luckycat-weixin-clawbot/0.1.0"

QR_LONG_POLL_MS = 35_000
API_TIMEOUT_S = 15
LOGIN_TTL_S = 5 * 60
STALE_TOKEN_ERRCODE = -14
CREDENTIALS_FILE = "weixin_clawbot.json"
ACK_TEXT = "已收到，招财猫提醒已就绪"
NEED_USER_MESSAGE_REASON = "需先给 bot 发一条消息"
SESSION_EXPIRED_REASON = "微信会话已过期，请重新扫码登录"

MessageItemType_TEXT = 1
MessageType_BOT = 2
MessageState_FINISH = 2
GETUPDATES_TIMEOUT_S = 35.0
INBOUND_BACKOFF_MAX_S = 60.0


def _credentials_path() -> Path:
    d = paths.INTERNAL / "notify"
    d.mkdir(parents=True, exist_ok=True)
    return d / CREDENTIALS_FILE


def _mask(token: str | None) -> str | None:
    t = (token or "").strip()
    if not t:
        return None
    if len(t) <= 8:
        return "****"
    return t[:4] + "…" + t[-4:]


def load_credentials() -> dict[str, Any]:
    path = _credentials_path()
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def save_credentials(payload: dict[str, Any]) -> None:
    path = _credentials_path()
    tmp = path.with_name(path.name + ".tmp")
    body = {
        **payload,
        "updated_at": datetime.now(TZ).strftime("%Y-%m-%dT%H:%M:%S%z"),
    }
    tmp.write_text(json.dumps(body, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def clear_credentials() -> None:
    path = _credentials_path()
    if path.exists():
        path.unlink()
    wake_inbound_supervisor()


def mark_session_expired(*, reason: str = SESSION_EXPIRED_REASON) -> None:
    """会话过期：清 bot_token，保留 user/bot 提示字段，设置页标需重新扫码。"""
    creds = load_credentials()
    if not creds and not _credentials_path().exists():
        return
    save_credentials(
        {
            "bot_id": creds.get("bot_id"),
            "user_id": creds.get("user_id"),
            "base_url": creds.get("base_url") or DEFAULT_BASE_URL,
            "bot_token": "",
            "context_token": None,
            "get_updates_buf": "",
            "session_expired": True,
            "session_expired_reason": reason,
        }
    )
    wake_inbound_supervisor()


def credentials_public() -> dict[str, Any]:
    raw = load_credentials()
    token = str(raw.get("bot_token") or "").strip()
    has_ctx = bool(str(raw.get("context_token") or "").strip())
    connected = bool(token and raw.get("user_id"))
    needs_relogin = bool(raw.get("session_expired")) and not connected
    return {
        "connected": connected,
        "bot_id": raw.get("bot_id") or None,
        "user_id_hint": _mask(str(raw.get("user_id") or "") or None),
        "token_hint": _mask(token) if token else None,
        "base_url": raw.get("base_url") or None,
        "updated_at": raw.get("updated_at"),
        "has_context_token": has_ctx,
        "needs_relogin": needs_relogin,
        "need_user_message": bool(connected and not has_ctx),
        "ready_to_push": bool(connected and has_ctx),
        "inbound_running": inbound_supervisor_running(),
        "session_expired_reason": (
            str(raw.get("session_expired_reason") or SESSION_EXPIRED_REASON)
            if needs_relogin
            else None
        ),
    }


def _random_wechat_uin() -> str:
    n = secrets.randbits(32)
    return base64.b64encode(str(n).encode("utf-8")).decode("ascii")


def _common_headers() -> dict[str, str]:
    return {
        "iLink-App-Id": ILINK_APP_ID,
        "iLink-App-ClientVersion": str(ILINK_APP_CLIENT_VERSION),
    }


def _auth_headers(token: str | None = None) -> dict[str, str]:
    headers = {
        "Content-Type": "application/json",
        "AuthorizationType": "ilink_bot_token",
        "X-WECHAT-UIN": _random_wechat_uin(),
        **_common_headers(),
    }
    if token and token.strip():
        headers["Authorization"] = f"Bearer {token.strip()}"
    return headers


def _base_info() -> dict[str, str]:
    return {"channel_version": CHANNEL_VERSION, "bot_agent": "LuckyCat/1.0"}


# iLink 直连：忽略进程环境里的死代理（如 ECS .env 指向 127.0.0.1:7890）
_ILINK_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _http(
    method: str,
    url: str,
    *,
    headers: dict[str, str],
    body: bytes | None = None,
    timeout: float = API_TIMEOUT_S,
) -> str:
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with _ILINK_OPENER.open(req, timeout=timeout) as resp:
            return resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        raw = e.read()[:500].decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {e.code}: {raw}") from e


def api_get(base_url: str, endpoint: str, *, timeout: float = API_TIMEOUT_S) -> dict[str, Any]:
    base = base_url if base_url.endswith("/") else base_url + "/"
    url = urllib.parse.urljoin(base, endpoint)
    raw = _http("GET", url, headers=_common_headers(), timeout=timeout)
    return json.loads(raw)


def api_post(
    base_url: str,
    endpoint: str,
    payload: dict[str, Any],
    *,
    token: str | None = None,
    timeout: float = API_TIMEOUT_S,
) -> dict[str, Any]:
    base = base_url if base_url.endswith("/") else base_url + "/"
    url = urllib.parse.urljoin(base, endpoint)
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    raw = _http("POST", url, headers=_auth_headers(token), body=body, timeout=timeout)
    return json.loads(raw)


def fetch_bot_qrcode(*, bot_type: str = DEFAULT_BOT_TYPE) -> dict[str, Any]:
    """POST ilink/bot/get_bot_qrcode → qrcode + qrcode_img_content。"""
    creds = load_credentials()
    local_tokens: list[str] = []
    tok = str(creds.get("bot_token") or "").strip()
    if tok:
        local_tokens.append(tok)
    return api_post(
        DEFAULT_BASE_URL,
        f"ilink/bot/get_bot_qrcode?bot_type={urllib.parse.quote(bot_type)}",
        {"local_token_list": local_tokens},
        timeout=API_TIMEOUT_S,
    )


def poll_qrcode_status(
    qrcode: str,
    *,
    base_url: str = DEFAULT_BASE_URL,
    verify_code: str | None = None,
    timeout: float = QR_LONG_POLL_MS / 1000,
) -> dict[str, Any]:
    endpoint = f"ilink/bot/get_qrcode_status?qrcode={urllib.parse.quote(qrcode)}"
    if verify_code:
        endpoint += f"&verify_code={urllib.parse.quote(verify_code)}"
    try:
        return api_get(base_url, endpoint, timeout=timeout)
    except Exception as e:  # noqa: BLE001
        # 长轮询超时 / 网关错误 → 视为 wait，与插件一致
        if "timed out" in str(e).lower() or "timeout" in str(e).lower():
            return {"status": "wait"}
        return {"status": "wait", "error": str(e)[:200]}


def send_text_message(
    *,
    text: str,
    to_user_id: str,
    token: str,
    base_url: str,
    context_token: str | None = None,
) -> dict[str, Any]:
    """POST ilink/bot/sendmessage。"""
    client_id = f"luckycat-{uuid.uuid4().hex[:16]}"
    msg: dict[str, Any] = {
        "from_user_id": "",
        "to_user_id": to_user_id,
        "client_id": client_id,
        "message_type": MessageType_BOT,
        "message_state": MessageState_FINISH,
        "item_list": [{"type": MessageItemType_TEXT, "text_item": {"text": text}}],
    }
    if context_token:
        msg["context_token"] = context_token
    body = {"msg": msg, "base_info": _base_info()}
    resp = api_post(base_url, "ilink/bot/sendmessage", body, token=token, timeout=API_TIMEOUT_S)
    if isinstance(resp, dict) and resp.get("ret") not in (None, 0):
        raise RuntimeError(f"sendmessage ret={resp.get('ret')} errmsg={resp.get('errmsg')}")
    return {**resp, "client_id": client_id}


def get_updates(
    *,
    token: str,
    base_url: str,
    get_updates_buf: str = "",
    timeout: float = GETUPDATES_TIMEOUT_S,
) -> dict[str, Any]:
    """POST ilink/bot/getupdates（入站长轮询）。"""
    try:
        return api_post(
            base_url,
            "ilink/bot/getupdates",
            {"get_updates_buf": get_updates_buf or "", "base_info": _base_info()},
            token=token,
            timeout=timeout,
        )
    except Exception as e:  # noqa: BLE001
        if "timed out" in str(e).lower() or "timeout" in str(e).lower():
            return {"ret": 0, "msgs": [], "get_updates_buf": get_updates_buf}
        raise


def _is_stale_error(err: str | Exception | None) -> bool:
    s = str(err or "")
    if not s:
        return False
    low = s.lower()
    if "stale" in low:
        return True
    if str(STALE_TOKEN_ERRCODE) in s:
        return True
    if "session timeout" in low or "session expired" in low:
        return True
    return False


def _is_stale_response(resp: dict[str, Any] | None) -> bool:
    if not isinstance(resp, dict):
        return False
    ret = resp.get("ret")
    if ret == STALE_TOKEN_ERRCODE:
        return True
    errcode = resp.get("errcode")
    if errcode == STALE_TOKEN_ERRCODE:
        return True
    return _is_stale_error(resp.get("errmsg") or resp.get("error"))


def persist_updates_buf(buf: str) -> None:
    """保存 getupdates 游标；与其它凭据字段合并写盘。"""
    creds = load_credentials()
    if not str(creds.get("bot_token") or "").strip():
        return
    if str(creds.get("get_updates_buf") or "") == (buf or ""):
        return
    creds["get_updates_buf"] = buf or ""
    save_credentials(creds)


def _extract_inbound_text(msg: dict[str, Any]) -> str:
    items = msg.get("item_list") or msg.get("items") or []
    if not isinstance(items, list):
        return ""
    parts: list[str] = []
    for it in items:
        if not isinstance(it, dict):
            continue
        text_item = it.get("text_item") or {}
        if isinstance(text_item, dict):
            t = str(text_item.get("text") or "").strip()
            if t:
                parts.append(t)
        elif it.get("type") == MessageItemType_TEXT and it.get("text"):
            parts.append(str(it.get("text")).strip())
    return "\n".join(parts).strip()


def handle_inbound_message(msg: dict[str, Any]) -> dict[str, Any]:
    """处理一条入站消息：持久化 context_token，并回短确认。"""
    if not isinstance(msg, dict):
        return {"ok": False, "reason": "invalid_msg"}
    # 跳过 bot 自己发出的消息
    msg_type = msg.get("message_type")
    if msg_type == MessageType_BOT and not msg.get("from_user_id"):
        return {"ok": True, "skipped": True, "reason": "bot_echo"}

    from_user = str(msg.get("from_user_id") or msg.get("from_user") or "").strip()
    ctx = str(msg.get("context_token") or "").strip() or None
    creds = load_credentials()
    token = str(creds.get("bot_token") or "").strip()
    bound = str(creds.get("user_id") or "").strip()
    base = str(creds.get("base_url") or DEFAULT_BASE_URL).strip() or DEFAULT_BASE_URL
    if not token:
        return {"ok": False, "reason": "not_connected"}

    if from_user and bound and from_user != bound:
        # 非绑定用户：仍可记 token 若无 bound 限制；当前单用户租户忽略
        return {"ok": True, "skipped": True, "reason": "other_user"}

    remembered = False
    if ctx:
        remember_context_token(from_user or bound or None, ctx)
        remembered = True

    replied = False
    reply_error = None
    # 有 context 才回得了；无 context 无法可靠投递
    if ctx:
        to = bound or from_user
        try:
            send_text_message(
                text=ACK_TEXT,
                to_user_id=to,
                token=token,
                base_url=base,
                context_token=ctx,
            )
            replied = True
        except Exception as e:  # noqa: BLE001
            err = str(e)
            if token and token in err:
                err = err.replace(token, "***")
            if _is_stale_error(err):
                mark_session_expired()
            reply_error = err[:300]

    return {
        "ok": True,
        "remembered": remembered,
        "replied": replied,
        "has_text": bool(_extract_inbound_text(msg)),
        "error": reply_error,
    }


# ----- in-memory QR login sessions (per API process) -----


@dataclass
class LoginSession:
    session_id: str
    qrcode: str
    qrcode_url: str
    started_at: float = field(default_factory=time.time)
    status: str = "wait"
    pending_verify_code: str | None = None
    current_api_base_url: str = DEFAULT_BASE_URL
    bot_token: str | None = None
    bot_id: str | None = None
    user_id: str | None = None
    base_url: str | None = None
    message: str = ""
    connected: bool = False


_LOCK = threading.Lock()
_SESSIONS: dict[str, LoginSession] = {}


def _purge_sessions() -> None:
    now = time.time()
    dead = [k for k, s in _SESSIONS.items() if now - s.started_at > LOGIN_TTL_S and not s.connected]
    for k in dead:
        _SESSIONS.pop(k, None)


def start_login(*, force: bool = False) -> dict[str, Any]:
    """发起二维码登录；返回 session_id + qrcode_url（可直接给前端 <img>）。"""
    _ = force  # 每次 start 都换新 session；force 留给前端语义
    with _LOCK:
        _purge_sessions()
    qr = fetch_bot_qrcode()
    qrcode = str(qr.get("qrcode") or "")
    qrcode_url = str(qr.get("qrcode_img_content") or "")
    if not qrcode or not qrcode_url:
        raise RuntimeError("获取二维码失败：响应缺少 qrcode / qrcode_img_content")
    session_id = uuid.uuid4().hex
    sess = LoginSession(
        session_id=session_id,
        qrcode=qrcode,
        qrcode_url=qrcode_url,
        message="用手机微信扫描二维码以连接招财猫",
    )
    with _LOCK:
        _SESSIONS[session_id] = sess
    return {
        "ok": True,
        "session_id": session_id,
        "qrcode_url": qrcode_url,
        "expires_in_s": LOGIN_TTL_S,
        "message": sess.message,
    }


def poll_login(
    session_id: str,
    *,
    verify_code: str | None = None,
) -> dict[str, Any]:
    """轮询扫码状态；confirmed 时落盘凭据并返回 connected。"""
    with _LOCK:
        sess = _SESSIONS.get(session_id)
    if not sess:
        return {"ok": False, "status": "gone", "message": "没有进行中的登录，请重新生成二维码"}
    if time.time() - sess.started_at > LOGIN_TTL_S and not sess.connected:
        with _LOCK:
            _SESSIONS.pop(session_id, None)
        return {"ok": False, "status": "expired", "message": "二维码已过期，请重新生成"}

    if verify_code is not None:
        sess.pending_verify_code = verify_code.strip() or None

    status = poll_qrcode_status(
        sess.qrcode,
        base_url=sess.current_api_base_url,
        verify_code=sess.pending_verify_code,
    )
    st = str(status.get("status") or "wait")
    sess.status = st

    if st == "scaned" and sess.pending_verify_code:
        sess.pending_verify_code = None

    if st == "scaned_but_redirect":
        host = status.get("redirect_host")
        if host:
            sess.current_api_base_url = f"https://{host}"

    if st == "expired":
        # 自动换一张码
        qr = fetch_bot_qrcode()
        sess.qrcode = str(qr.get("qrcode") or "")
        sess.qrcode_url = str(qr.get("qrcode_img_content") or "")
        sess.started_at = time.time()
        sess.status = "wait"
        sess.pending_verify_code = None
        return {
            "ok": True,
            "status": "refreshed",
            "qrcode_url": sess.qrcode_url,
            "message": "二维码已刷新，请重新扫描",
            "need_verify_code": False,
            "connected": False,
        }

    if st == "confirmed":
        bot_id = status.get("ilink_bot_id")
        bot_token = status.get("bot_token")
        user_id = status.get("ilink_user_id")
        base_url = status.get("baseurl") or DEFAULT_BASE_URL
        if not bot_id or not bot_token:
            return {
                "ok": False,
                "status": "confirmed",
                "message": "登录失败：服务器未返回 bot_token / ilink_bot_id",
                "connected": False,
            }
        save_credentials(
            {
                "bot_token": bot_token,
                "bot_id": bot_id,
                "user_id": user_id,
                "base_url": base_url,
                "context_token": None,
                "get_updates_buf": "",
                "session_expired": False,
                "session_expired_reason": None,
            }
        )
        # 同步设置页 provider，收件人 to = 扫码用户
        try:
            from .notify_settings import save_wechat_settings

            save_wechat_settings(provider="openclaw-weixin", uids=str(user_id or ""))
        except Exception:  # noqa: BLE001
            pass
        sess.connected = True
        sess.bot_token = bot_token
        sess.bot_id = str(bot_id)
        sess.user_id = str(user_id or "")
        sess.base_url = str(base_url)
        with _LOCK:
            _SESSIONS.pop(session_id, None)
        wake_inbound_supervisor()
        return {
            "ok": True,
            "status": "confirmed",
            "connected": True,
            "message": "已连接到微信。请先在微信里给招财猫发一条消息，以便启用提醒推送。",
            "bot_id": sess.bot_id,
            "user_id_hint": _mask(sess.user_id),
            "need_verify_code": False,
            "need_user_message": True,
        }

    if st == "binded_redirect":
        with _LOCK:
            _SESSIONS.pop(session_id, None)
        return {
            "ok": True,
            "status": st,
            "connected": False,
            "already_connected": True,
            "message": "此微信已连接过，无需重复扫码",
            "need_verify_code": False,
        }

    return {
        "ok": True,
        "status": st,
        "connected": False,
        "qrcode_url": sess.qrcode_url,
        "need_verify_code": st == "need_verifycode",
        "message": (
            "请输入手机微信显示的验证数字"
            if st == "need_verifycode"
            else ("正在验证…" if st == "scaned" else "等待扫码…")
        ),
    }


def disconnect() -> dict[str, Any]:
    """清除本机 ClawBot 凭据（不断开微信侧绑定，仅本端）。"""
    clear_credentials()
    with _LOCK:
        _SESSIONS.clear()
    return {"ok": True, "connected": False, "message": "已断开本机微信连接"}


def remember_context_token(user_id: str | None, context_token: str | None) -> bool:
    """入站消息带来的 context_token，供后续回复/提醒复用。返回是否已写入。"""
    tok = (context_token or "").strip()
    if not tok:
        return False
    creds = load_credentials()
    if not str(creds.get("bot_token") or "").strip():
        return False
    if user_id and creds.get("user_id") and str(user_id) != str(creds.get("user_id")):
        return False
    if str(creds.get("context_token") or "").strip() == tok:
        return True
    creds["context_token"] = tok
    # 成功拿到会话上下文后，清掉过期标记（若仍有 token）
    creds["session_expired"] = False
    creds["session_expired_reason"] = None
    save_credentials(creds)
    return True


def send_alert_text(text: str, *, title: str | None = None) -> dict[str, Any]:
    """用已保存凭据发送文本提醒（NotifyChannel 用）。缺 context_token 时不假装成功。"""
    creds = load_credentials()
    token = str(creds.get("bot_token") or "").strip()
    to = str(creds.get("user_id") or "").strip()
    base = str(creds.get("base_url") or DEFAULT_BASE_URL).strip() or DEFAULT_BASE_URL
    ctx = str(creds.get("context_token") or "").strip() or None
    if not token or not to:
        reason = (
            SESSION_EXPIRED_REASON
            if creds.get("session_expired")
            else "未完成微信扫码登录（缺少 bot_token / user_id）"
        )
        return {
            "ok": False,
            "skipped": True,
            "reason": reason,
            "need_relogin": bool(creds.get("session_expired")),
            "channel": "wechat",
            "provider": "openclaw-weixin",
        }
    if not ctx:
        return {
            "ok": False,
            "skipped": True,
            "reason": NEED_USER_MESSAGE_REASON,
            "need_user_message": True,
            "channel": "wechat",
            "provider": "openclaw-weixin",
        }
    body = f"{title}\n\n{text}" if title else text
    try:
        resp = send_text_message(
            text=body[:3500],
            to_user_id=to,
            token=token,
            base_url=base,
            context_token=ctx,
        )
        return {
            "ok": True,
            "skipped": False,
            "provider": "openclaw-weixin",
            "channel": "wechat",
            "response": {k: resp.get(k) for k in ("ret", "message_id", "client_id") if k in resp},
        }
    except Exception as e:  # noqa: BLE001
        err = str(e)
        if token and token in err:
            err = err.replace(token, "***")
        if _is_stale_error(err):
            mark_session_expired()
            err = SESSION_EXPIRED_REASON
        return {
            "ok": False,
            "skipped": False,
            "error": err,
            "need_relogin": _is_stale_error(err) or err == SESSION_EXPIRED_REASON,
            "provider": "openclaw-weixin",
            "channel": "wechat",
        }


# ----- 常驻入站 getupdates（随 luckycat-api 启动；当前一租户一凭据文件 → 一循环） -----


_INBOUND_LOCK = threading.Lock()
_INBOUND_STOP = threading.Event()
_INBOUND_WAKE = threading.Event()
_INBOUND_THREAD: threading.Thread | None = None
_INBOUND_RUNNING = False


def inbound_supervisor_running() -> bool:
    """监督线程是否存活（含长轮询等待 / 退避中）。"""
    return bool(_INBOUND_THREAD is not None and _INBOUND_THREAD.is_alive())


def wake_inbound_supervisor() -> None:
    """登录/登出/过期后唤醒已启动的监督器（不负责首次启动）。"""
    _INBOUND_WAKE.set()


def start_inbound_supervisor() -> None:
    """幂等启动后台入站长轮询线程（daemon）。由 API lifespan 调用。"""
    global _INBOUND_THREAD
    flag = (os.environ.get("LUCKYCAT_WEIXIN_INBOUND") or "1").strip().lower()
    if flag in ("0", "false", "no", "off"):
        return
    with _INBOUND_LOCK:
        if _INBOUND_THREAD is not None and _INBOUND_THREAD.is_alive():
            _INBOUND_WAKE.set()
            return
        _INBOUND_STOP.clear()
        _INBOUND_WAKE.set()
        t = threading.Thread(
            target=_inbound_loop,
            name="luckycat-weixin-inbound",
            daemon=True,
        )
        _INBOUND_THREAD = t
        t.start()


def stop_inbound_supervisor(*, join_timeout: float = 5.0) -> None:
    """停止入站线程（API lifespan 关闭时调用）。"""
    global _INBOUND_THREAD, _INBOUND_RUNNING
    _INBOUND_STOP.set()
    _INBOUND_WAKE.set()
    t = _INBOUND_THREAD
    if t is not None and t.is_alive():
        t.join(timeout=join_timeout)
    with _INBOUND_LOCK:
        if _INBOUND_THREAD is t:
            _INBOUND_THREAD = None
    _INBOUND_RUNNING = False


def _inbound_loop() -> None:
    """单租户凭据文件上的 getupdates 循环；断线指数退避，过期标需重新扫码。"""
    global _INBOUND_RUNNING
    backoff = 1.0
    while not _INBOUND_STOP.is_set():
        creds = load_credentials()
        token = str(creds.get("bot_token") or "").strip()
        if not token:
            _INBOUND_RUNNING = False
            _INBOUND_WAKE.clear()
            _INBOUND_WAKE.wait(timeout=30.0)
            continue

        base = str(creds.get("base_url") or DEFAULT_BASE_URL).strip() or DEFAULT_BASE_URL
        buf = str(creds.get("get_updates_buf") or "")
        _INBOUND_RUNNING = True
        try:
            resp = get_updates(
                token=token,
                base_url=base,
                get_updates_buf=buf,
                timeout=GETUPDATES_TIMEOUT_S,
            )
            if _is_stale_response(resp):
                mark_session_expired()
                backoff = 1.0
                continue
            ret = resp.get("ret")
            if ret not in (None, 0):
                # 其它错误：退避后重试，不立刻清凭据
                raise RuntimeError(f"getupdates ret={ret} errmsg={resp.get('errmsg')}")

            new_buf = resp.get("get_updates_buf")
            if new_buf is None:
                new_buf = buf
            new_buf_s = str(new_buf)
            if new_buf_s != buf:
                persist_updates_buf(new_buf_s)

            msgs = resp.get("msgs") or resp.get("msg_list") or []
            if isinstance(msgs, list):
                for msg in msgs:
                    if _INBOUND_STOP.is_set():
                        break
                    if isinstance(msg, dict):
                        try:
                            handle_inbound_message(msg)
                        except Exception:  # noqa: BLE001
                            # 单条失败不影响游标与后续
                            pass
            backoff = 1.0
        except Exception as e:  # noqa: BLE001
            _INBOUND_RUNNING = False
            if _is_stale_error(e):
                mark_session_expired()
                backoff = 1.0
                continue
            _INBOUND_WAKE.clear()
            _INBOUND_WAKE.wait(timeout=backoff)
            backoff = min(backoff * 2.0, INBOUND_BACKOFF_MAX_S)
