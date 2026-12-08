"""微信 ClawBot（iLink）通道：对照 @tencent-weixin/openclaw-weixin 协议的纯 Python 实现。

不依赖 OpenClaw Gateway。凭据按 LuckyCat 账号隔离落在
paths.INTERNAL/notify/weixin_users/<owner>/，永不进 git。
"""

from __future__ import annotations

import base64
import json
import os
import re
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

from . import paths, tenant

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
USERS_DIR = "weixin_users"
BIND_INDEX_FILE = "weixin_bind_index.json"
ACK_TEXT = "处理中，招财猫正在分析…"  # 入站后的即时提示（顾问回复随后发出）
NEED_USER_MESSAGE_REASON = "需先给 bot 发一条消息"
SESSION_EXPIRED_REASON = "微信会话已过期，请重新扫码登录"
GUEST_NAMES = frozenset({"guest", "anonymous", "anon"})

MessageItemType_TEXT = 1
MessageItemType_IMAGE = 2
MessageType_USER = 1
MessageType_BOT = 2
MessageState_FINISH = 2
GETUPDATES_TIMEOUT_S = 35.0
INBOUND_BACKOFF_MAX_S = 60.0
DEFAULT_CDN_BASE = "https://novac2c.cdn.weixin.qq.com/c2c"


def _safe_owner(username: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9._-]+", "_", (username or "").strip())[:64]
    if not s or s in (".", ".."):
        raise ValueError("无效的账号名")
    return s


def assert_weixin_owner_allowed(username: str | None) -> str:
    """游客 / 未登录不可绑定微信。返回规范化 owner。"""
    from . import auth as luckycat_auth

    u = (username or "").strip()
    if not u or u.lower() in GUEST_NAMES:
        raise PermissionError("游客账号不开放微信绑定")
    if not luckycat_auth.auth_configured():
        raise PermissionError("未配置登录凭据时不可绑定微信（请配置 LUCKYCAT_AUTH_*）")
    return _safe_owner(u)


def resolve_tenant_for_owner(owner: str | None) -> str:
    """微信凭据目录名 → 租户 id。

    密码站长用户名（如 admin）不是 u/g/owner 形态，映射到 tenant.OWNER；
    邮箱多用户的 user_id（u… / g… / owner）原样使用。
    """
    o = (owner or "").strip()
    if o and tenant.valid_id(o):
        return o
    return tenant.OWNER


def _notify_base() -> Path:
    # 绑定索引与 weixin_users/ 统一挂在站长 INTERNAL，避免后台线程无租户上下文时炸；
    # 子目录仍按 luckycat owner 名隔离。
    d = paths.scoped("INTERNAL", tenant.OWNER) / "notify"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _legacy_credentials_path() -> Path:
    return _notify_base() / CREDENTIALS_FILE


def _credentials_path(owner: str) -> Path:
    d = _notify_base() / USERS_DIR / _safe_owner(owner)
    d.mkdir(parents=True, exist_ok=True)
    return d / CREDENTIALS_FILE


def _index_path() -> Path:
    return _notify_base() / BIND_INDEX_FILE


def _load_bind_index() -> dict[str, str]:
    path = _index_path()
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return {}
        return {str(k): str(v) for k, v in data.items() if k and v}
    except Exception:  # noqa: BLE001
        return {}


def _save_bind_index(index: dict[str, str]) -> None:
    path = _index_path()
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(index, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def bind_weixin_to_owner(weixin_user_id: str, owner: str) -> None:
    wid = (weixin_user_id or "").strip()
    if not wid:
        return
    owner_s = _safe_owner(owner)
    idx = _load_bind_index()
    # 同一微信只能绑一个招财猫账号：清掉旧映射
    for k, v in list(idx.items()):
        if k == wid or v == owner_s:
            if k != wid:
                idx.pop(k, None)
    idx[wid] = owner_s
    _save_bind_index(idx)


def unbind_owner(owner: str) -> None:
    owner_s = _safe_owner(owner)
    idx = _load_bind_index()
    changed = False
    for k, v in list(idx.items()):
        if v == owner_s:
            idx.pop(k, None)
            changed = True
    if changed:
        _save_bind_index(idx)


def lookup_owner_by_weixin(weixin_user_id: str) -> str | None:
    return _load_bind_index().get((weixin_user_id or "").strip()) or None


def default_notify_owner() -> str | None:
    """推送通道默认账号：环境登录用户，或唯一已绑定账号。"""
    env_u = (os.environ.get("LUCKYCAT_AUTH_USER") or "").strip()
    if env_u:
        try:
            return _safe_owner(env_u)
        except ValueError:
            pass
    owners = list_bound_owners()
    if len(owners) == 1:
        return owners[0]
    return None


def list_bound_owners() -> list[str]:
    users_dir = _notify_base() / USERS_DIR
    if not users_dir.is_dir():
        return []
    out: list[str] = []
    for p in sorted(users_dir.iterdir()):
        if p.is_dir() and (p / CREDENTIALS_FILE).exists():
            out.append(p.name)
    return out


def list_connected_owners() -> list[str]:
    connected: list[str] = []
    for owner in list_bound_owners():
        creds = load_credentials(owner)
        if str(creds.get("bot_token") or "").strip() and creds.get("user_id"):
            connected.append(owner)
    return connected


def migrate_legacy_credentials() -> str | None:
    """将旧版单文件凭据迁到 LUCKYCAT_AUTH_USER 目录。返回迁移后的 owner 或 None。"""
    legacy = _legacy_credentials_path()
    if not legacy.exists():
        return None
    owner = default_notify_owner() or "default"
    try:
        owner = _safe_owner(owner)
    except ValueError:
        owner = "default"
    dest = _credentials_path(owner)
    try:
        raw = json.loads(legacy.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None
    if not isinstance(raw, dict):
        return None
    if not dest.exists():
        raw["luckycat_username"] = owner
        save_credentials(raw, owner=owner)
        wid = str(raw.get("user_id") or "").strip()
        if wid:
            bind_weixin_to_owner(wid, owner)
    try:
        legacy.rename(legacy.with_suffix(".json.legacy"))
    except OSError:
        pass
    return owner


def _mask(token: str | None) -> str | None:
    t = (token or "").strip()
    if not t:
        return None
    if len(t) <= 8:
        return "****"
    return t[:4] + "…" + t[-4:]


def load_credentials(owner: str | None = None) -> dict[str, Any]:
    own = owner or default_notify_owner()
    if not own:
        # 兼容：尝试 legacy
        path = _legacy_credentials_path()
        if path.exists():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                return data if isinstance(data, dict) else {}
            except Exception:  # noqa: BLE001
                return {}
        return {}
    path = _credentials_path(own)
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def save_credentials(payload: dict[str, Any], *, owner: str | None = None) -> None:
    own = owner or payload.get("luckycat_username") or default_notify_owner()
    if not own:
        raise ValueError("保存微信凭据需要 luckycat 账号 owner")
    own = _safe_owner(str(own))
    path = _credentials_path(own)
    tmp = path.with_name(path.name + ".tmp")
    body = {
        **payload,
        "luckycat_username": own,
        "updated_at": datetime.now(TZ).strftime("%Y-%m-%dT%H:%M:%S%z"),
    }
    tmp.write_text(json.dumps(body, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def clear_credentials(owner: str | None = None) -> None:
    own = owner or default_notify_owner()
    if not own:
        path = _legacy_credentials_path()
        if path.exists():
            path.unlink()
        wake_inbound_supervisor()
        return
    unbind_owner(own)
    path = _credentials_path(own)
    if path.exists():
        path.unlink()
    wake_inbound_supervisor()


def mark_session_expired(owner: str | None = None, *, reason: str = SESSION_EXPIRED_REASON) -> None:
    """会话过期：清 bot_token，保留 user/bot 提示字段，设置页标需重新扫码。"""
    own = owner or default_notify_owner()
    if not own:
        return
    creds = load_credentials(own)
    if not creds and not _credentials_path(own).exists():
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
            "luckycat_username": own,
        },
        owner=own,
    )
    wake_inbound_supervisor()


def credentials_public(owner: str | None = None) -> dict[str, Any]:
    own = owner or default_notify_owner()
    raw = load_credentials(own) if own else {}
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
        "luckycat_username": raw.get("luckycat_username") or own,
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


def fetch_bot_qrcode(*, bot_type: str = DEFAULT_BOT_TYPE, owner: str | None = None) -> dict[str, Any]:
    """POST ilink/bot/get_bot_qrcode → qrcode + qrcode_img_content。"""
    creds = load_credentials(owner)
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


def persist_updates_buf(buf: str, *, owner: str) -> None:
    """保存 getupdates 游标；与其它凭据字段合并写盘。"""
    creds = load_credentials(owner)
    if not str(creds.get("bot_token") or "").strip():
        return
    if str(creds.get("get_updates_buf") or "") == (buf or ""):
        return
    creds["get_updates_buf"] = buf or ""
    save_credentials(creds, owner=owner)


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


def _send_plain(
    *,
    text: str,
    owner: str,
    to_user_id: str,
    context_token: str | None,
) -> None:
    creds = load_credentials(owner)
    token = str(creds.get("bot_token") or "").strip()
    base = str(creds.get("base_url") or DEFAULT_BASE_URL).strip() or DEFAULT_BASE_URL
    if not token or not to_user_id:
        return
    send_text_message(
        text=text[:3500],
        to_user_id=to_user_id,
        token=token,
        base_url=base,
        context_token=context_token,
    )


def handle_inbound_message(msg: dict[str, Any], *, owner: str | None = None) -> dict[str, Any]:
    """处理一条入站消息：按微信 id 找招财猫账号 → 顾问对话 → 回微信。"""
    if not isinstance(msg, dict):
        return {"ok": False, "reason": "invalid_msg"}
    msg_type = msg.get("message_type")
    if msg_type == MessageType_BOT and not msg.get("from_user_id"):
        return {"ok": True, "skipped": True, "reason": "bot_echo"}

    from_user = str(msg.get("from_user_id") or msg.get("from_user") or "").strip()
    ctx = str(msg.get("context_token") or "").strip() or None
    text = _extract_inbound_text(msg)

    # 轮询账号（持有 bot_token 的 owner）用于未绑定提示
    poll_owner = owner or default_notify_owner()
    mapped = lookup_owner_by_weixin(from_user) if from_user else None
    target_owner = mapped or (
        poll_owner
        if poll_owner and str(load_credentials(poll_owner).get("user_id") or "") == from_user
        else None
    )

    if not target_owner:
        # 未绑定：用当前轮询凭据回提示（若可）
        if poll_owner and ctx and from_user:
            try:
                from .weixin_advisor import UNBOUND_TEXT

                _send_plain(
                    text=UNBOUND_TEXT,
                    owner=poll_owner,
                    to_user_id=from_user,
                    context_token=ctx,
                )
            except Exception:  # noqa: BLE001
                pass
        return {"ok": True, "skipped": True, "reason": "unbound_weixin"}

    try:
        assert_weixin_owner_allowed(target_owner)
    except PermissionError:
        return {"ok": True, "skipped": True, "reason": "guest_denied"}

    creds = load_credentials(target_owner)
    token = str(creds.get("bot_token") or "").strip()
    bound = str(creds.get("user_id") or "").strip()
    base = str(creds.get("base_url") or DEFAULT_BASE_URL).strip() or DEFAULT_BASE_URL
    if not token:
        return {"ok": False, "reason": "not_connected"}

    remembered = False
    if ctx:
        remembered = remember_context_token(from_user or bound or None, ctx, owner=target_owner)

    # 入站图片 → 会话临时目录（处理后删除）
    image_session_id: str | None = None
    n_images = 0
    try:
        from .image_session import create_session, destroy_session, put_image
        from .weixin_media import (
            DEFAULT_CDN_BASE as _CDN,
            download_and_decrypt_image_item,
            extract_inbound_images,
            sniff_mime,
        )

        img_items = extract_inbound_images(msg)
        if img_items:
            image_session_id = create_session(prefix=f"wx-{target_owner}")
            cdn = str(creds.get("cdn_base_url") or _CDN).strip() or _CDN
            for img in img_items[:3]:
                try:
                    raw = download_and_decrypt_image_item(img, cdn_base_url=cdn)
                    put_image(
                        image_session_id,
                        data=raw,
                        mime=sniff_mime(raw),
                        name="weixin.png",
                    )
                    n_images += 1
                except Exception:  # noqa: BLE001
                    continue
            if n_images == 0:
                destroy_session(image_session_id)
                image_session_id = None
    except Exception:  # noqa: BLE001
        image_session_id = None
        n_images = 0

    # 无文字且无图：只记 context
    if not text and not image_session_id:
        return {
            "ok": True,
            "remembered": remembered,
            "replied": False,
            "has_text": False,
            "owner": target_owner,
        }

    from .weixin_advisor import (
        PROCESSING_TEXT,
        RATE_LIMIT_TEXT,
        check_rate_limit,
        log_latency,
        owner_advisor_lock,
        run_weixin_advisor,
        send_chunked_weixin_text,
    )

    to = bound or from_user
    t_msg = time.monotonic()
    # 即时「处理中」（必须在顾问之前发出，且不阻塞 getupdates）
    processing_s = None
    if ctx:
        t_proc = time.monotonic()
        try:
            send_text_message(
                text=PROCESSING_TEXT,
                to_user_id=to,
                token=token,
                base_url=base,
                context_token=ctx,
            )
            processing_s = round(time.monotonic() - t_proc, 3)
        except Exception as e:  # noqa: BLE001
            if _is_stale_error(e):
                mark_session_expired(target_owner)
                if image_session_id:
                    try:
                        from .image_session import destroy_session as _ds

                        _ds(image_session_id)
                    except Exception:  # noqa: BLE001
                        pass
                return {"ok": False, "reason": "stale", "owner": target_owner}

    if not check_rate_limit(target_owner):
        if ctx:
            try:
                send_text_message(
                    text=RATE_LIMIT_TEXT,
                    to_user_id=to,
                    token=token,
                    base_url=base,
                    context_token=ctx,
                )
            except Exception:  # noqa: BLE001
                pass
        if image_session_id:
            try:
                from .image_session import destroy_session as _ds

                _ds(image_session_id)
            except Exception:  # noqa: BLE001
                pass
        return {"ok": True, "skipped": True, "reason": "rate_limited", "owner": target_owner}

    sid = image_session_id
    inbound_text = text

    # 顾问与回发放到后台线程，避免阻塞 getupdates 长轮询
    tid = resolve_tenant_for_owner(target_owner)

    def _advise_and_reply() -> None:
        with tenant.use(tid):
            lock = owner_advisor_lock(target_owner)
            if not lock.acquire(blocking=False):
                try:
                    if ctx:
                        send_text_message(
                            text="上一条还在处理，请稍候再问。",
                            to_user_id=to,
                            token=token,
                            base_url=base,
                            context_token=ctx,
                        )
                except Exception:  # noqa: BLE001
                    pass
                if sid:
                    try:
                        from .image_session import destroy_session as _ds

                        _ds(sid)
                    except Exception:  # noqa: BLE001
                        pass
                return
            try:
                t0 = time.monotonic()
                adv = run_weixin_advisor(
                    owner=target_owner,
                    text=inbound_text,
                    image_session_id=sid,
                )
                reply = str(adv.get("assistant_text") or "").strip()
                send_s = None
                if ctx and reply:
                    creds2 = load_credentials(target_owner)
                    tok2 = str(creds2.get("bot_token") or "").strip() or token
                    ctx2 = str(creds2.get("context_token") or "").strip() or ctx
                    t_send = time.monotonic()
                    try:
                        send_chunked_weixin_text(
                            text=reply,
                            to_user_id=to,
                            token=tok2,
                            base_url=base,
                            context_token=ctx2,
                        )
                    except Exception as e:  # noqa: BLE001
                        if _is_stale_error(e):
                            mark_session_expired(target_owner)
                        raise
                    send_s = round(time.monotonic() - t_send, 3)
                timing = dict(adv.get("timing") or {})
                timing.update(
                    {
                        "processing_send_s": processing_s,
                        "send_s": send_s,
                        "inbound_to_done_s": round(time.monotonic() - t_msg, 3),
                        "bg_total_s": round(time.monotonic() - t0, 3),
                        "async": True,
                        "n_images": n_images,
                    }
                )
                log_latency(timing)
            except Exception:  # noqa: BLE001
                pass
            finally:
                if sid:
                    try:
                        from .image_session import destroy_session as _ds

                        _ds(sid)
                    except Exception:  # noqa: BLE001
                        pass
                lock.release()

    threading.Thread(
        target=_advise_and_reply,
        name=f"weixin-adv-{target_owner[:16]}",
        daemon=True,
    ).start()

    return {
        "ok": True,
        "remembered": remembered,
        "replied": False,
        "async": True,
        "has_text": bool(text),
        "has_images": bool(n_images),
        "n_images": n_images,
        "owner": target_owner,
        "processing_send_s": processing_s,
    }


# ----- in-memory QR login sessions (per API process) -----


@dataclass
class LoginSession:
    session_id: str
    qrcode: str
    qrcode_url: str
    owner_username: str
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


def start_login(*, force: bool = False, owner_username: str | None = None) -> dict[str, Any]:
    """发起二维码登录；绑定到当前 LuckyCat 账号。"""
    _ = force
    owner = assert_weixin_owner_allowed(owner_username)
    with _LOCK:
        _purge_sessions()
    # fetch_bot_qrcode 可读该用户旧 token（本地续期）
    qr = fetch_bot_qrcode(owner=owner)
    qrcode = str(qr.get("qrcode") or "")
    qrcode_url = str(qr.get("qrcode_img_content") or "")
    if not qrcode or not qrcode_url:
        raise RuntimeError("获取二维码失败：响应缺少 qrcode / qrcode_img_content")
    session_id = uuid.uuid4().hex
    sess = LoginSession(
        session_id=session_id,
        qrcode=qrcode,
        qrcode_url=qrcode_url,
        owner_username=owner,
        message=f"用手机微信扫描二维码以连接招财猫（绑定账号 {owner}）",
    )
    with _LOCK:
        _SESSIONS[session_id] = sess
    return {
        "ok": True,
        "session_id": session_id,
        "qrcode_url": qrcode_url,
        "expires_in_s": LOGIN_TTL_S,
        "message": sess.message,
        "luckycat_username": owner,
    }


def poll_login(
    session_id: str,
    *,
    verify_code: str | None = None,
    owner_username: str | None = None,
) -> dict[str, Any]:
    """轮询扫码状态；confirmed 时落盘到 owner 目录并写入绑定索引。"""
    with _LOCK:
        sess = _SESSIONS.get(session_id)
    if not sess:
        return {"ok": False, "status": "gone", "message": "没有进行中的登录，请重新生成二维码"}
    if owner_username:
        try:
            want = assert_weixin_owner_allowed(owner_username)
        except PermissionError as e:
            return {"ok": False, "status": "forbidden", "message": str(e)}
        if want != sess.owner_username:
            return {"ok": False, "status": "forbidden", "message": "扫码会话不属于当前登录账号"}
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
        qr = fetch_bot_qrcode(owner=sess.owner_username)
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
        owner = sess.owner_username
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
                "luckycat_username": owner,
            },
            owner=owner,
        )
        bind_weixin_to_owner(str(user_id or ""), owner)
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
            "message": (
                f"已绑定到招财猫账号 {owner}。"
                "请先在微信里给招财猫发一条消息，以便启用提醒与顾问对话。"
            ),
            "bot_id": sess.bot_id,
            "user_id_hint": _mask(sess.user_id),
            "luckycat_username": owner,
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


def disconnect(owner: str | None = None) -> dict[str, Any]:
    """清除该招财猫账号的 ClawBot 凭据（不断开微信侧绑定，仅本端）。"""
    own = owner or default_notify_owner()
    if own:
        clear_credentials(own)
    else:
        clear_credentials(None)
    with _LOCK:
        dead = [k for k, s in _SESSIONS.items() if not own or s.owner_username == own]
        for k in dead:
            _SESSIONS.pop(k, None)
    return {"ok": True, "connected": False, "message": "已断开本机微信连接", "luckycat_username": own}


def remember_context_token(
    user_id: str | None,
    context_token: str | None,
    *,
    owner: str | None = None,
) -> bool:
    """入站消息带来的 context_token，供后续回复/提醒复用。返回是否已写入。"""
    tok = (context_token or "").strip()
    if not tok:
        return False
    own = owner or lookup_owner_by_weixin(user_id or "") or default_notify_owner()
    if not own:
        return False
    creds = load_credentials(own)
    if not str(creds.get("bot_token") or "").strip():
        return False
    if user_id and creds.get("user_id") and str(user_id) != str(creds.get("user_id")):
        return False
    if str(creds.get("context_token") or "").strip() == tok:
        return True
    creds["context_token"] = tok
    creds["session_expired"] = False
    creds["session_expired_reason"] = None
    save_credentials(creds, owner=own)
    return True


def send_alert_text(
    text: str,
    *,
    title: str | None = None,
    owner: str | None = None,
) -> dict[str, Any]:
    """用已保存凭据发送文本提醒（NotifyChannel 用）。缺 context_token 时不假装成功。"""
    own = owner or default_notify_owner()
    creds = load_credentials(own) if own else {}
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
            if own:
                mark_session_expired(own)
            err = SESSION_EXPIRED_REASON
        return {
            "ok": False,
            "skipped": False,
            "error": err,
            "need_relogin": _is_stale_error(err) or err == SESSION_EXPIRED_REASON,
            "provider": "openclaw-weixin",
            "channel": "wechat",
        }


# ----- 常驻入站 getupdates：监督器 + 每绑定账号一线程 -----


_INBOUND_LOCK = threading.Lock()
_INBOUND_STOP = threading.Event()
_INBOUND_WAKE = threading.Event()
_INBOUND_SUPERVISOR: threading.Thread | None = None
_OWNER_THREADS: dict[str, threading.Thread] = {}
_OWNER_STOP: dict[str, threading.Event] = {}


def inbound_supervisor_running() -> bool:
    """监督线程或任一账号入站线程存活。"""
    if _INBOUND_SUPERVISOR is not None and _INBOUND_SUPERVISOR.is_alive():
        return True
    return any(t.is_alive() for t in _OWNER_THREADS.values())


def wake_inbound_supervisor() -> None:
    """登录/登出/过期后唤醒监督器，重新对账账号线程。"""
    _INBOUND_WAKE.set()


def start_inbound_supervisor() -> None:
    """幂等启动监督器。由 API lifespan 调用。"""
    global _INBOUND_SUPERVISOR
    flag = (os.environ.get("LUCKYCAT_WEIXIN_INBOUND") or "1").strip().lower()
    if flag in ("0", "false", "no", "off"):
        return
    with _INBOUND_LOCK:
        if _INBOUND_SUPERVISOR is not None and _INBOUND_SUPERVISOR.is_alive():
            _INBOUND_WAKE.set()
            return
        _INBOUND_STOP.clear()
        _INBOUND_WAKE.set()
        t = threading.Thread(
            target=_supervisor_loop,
            name="luckycat-weixin-supervisor",
            daemon=True,
        )
        _INBOUND_SUPERVISOR = t
        t.start()


def stop_inbound_supervisor(*, join_timeout: float = 5.0) -> None:
    """停止监督器与全部账号入站线程。"""
    global _INBOUND_SUPERVISOR
    _INBOUND_STOP.set()
    _INBOUND_WAKE.set()
    with _INBOUND_LOCK:
        for ev in _OWNER_STOP.values():
            ev.set()
        owners = list(_OWNER_THREADS.keys())
    for owner in owners:
        t = _OWNER_THREADS.get(owner)
        if t is not None and t.is_alive():
            t.join(timeout=join_timeout)
    sup = _INBOUND_SUPERVISOR
    if sup is not None and sup.is_alive():
        sup.join(timeout=join_timeout)
    with _INBOUND_LOCK:
        _OWNER_THREADS.clear()
        _OWNER_STOP.clear()
        if _INBOUND_SUPERVISOR is sup:
            _INBOUND_SUPERVISOR = None


def _supervisor_loop() -> None:
    with tenant.use(tenant.OWNER):
        migrate_legacy_credentials()
    while not _INBOUND_STOP.is_set():
        try:
            with tenant.use(tenant.OWNER):
                _reconcile_owner_threads()
        except Exception:  # noqa: BLE001
            pass
        _INBOUND_WAKE.clear()
        _INBOUND_WAKE.wait(timeout=20.0)


def _reconcile_owner_threads() -> None:
    wanted = set(list_connected_owners())
    with _INBOUND_LOCK:
        current = set(_OWNER_THREADS.keys())
        for owner in current - wanted:
            ev = _OWNER_STOP.get(owner)
            if ev:
                ev.set()
            _OWNER_THREADS.pop(owner, None)
            _OWNER_STOP.pop(owner, None)
        for owner in wanted - current:
            stop_ev = threading.Event()
            _OWNER_STOP[owner] = stop_ev
            t = threading.Thread(
                target=_owner_inbound_loop,
                args=(owner, stop_ev),
                name=f"luckycat-weixin-{owner[:20]}",
                daemon=True,
            )
            _OWNER_THREADS[owner] = t
            t.start()
        # 清理已死线程
        for owner in list(_OWNER_THREADS.keys()):
            t = _OWNER_THREADS[owner]
            if not t.is_alive() and owner in wanted:
                stop_ev = threading.Event()
                _OWNER_STOP[owner] = stop_ev
                nt = threading.Thread(
                    target=_owner_inbound_loop,
                    args=(owner, stop_ev),
                    name=f"luckycat-weixin-{owner[:20]}",
                    daemon=True,
                )
                _OWNER_THREADS[owner] = nt
                nt.start()


def _owner_inbound_loop(owner: str, stop_ev: threading.Event) -> None:
    """单账号 getupdates 循环；断线指数退避，过期标需重新扫码。"""
    tid = resolve_tenant_for_owner(owner)
    backoff = 1.0
    while not _INBOUND_STOP.is_set() and not stop_ev.is_set():
        with tenant.use(tid):
            creds = load_credentials(owner)
            token = str(creds.get("bot_token") or "").strip()
            if not token:
                stop_ev.wait(timeout=15.0)
                continue
            base = str(creds.get("base_url") or DEFAULT_BASE_URL).strip() or DEFAULT_BASE_URL
            buf = str(creds.get("get_updates_buf") or "")
            try:
                resp = get_updates(
                    token=token,
                    base_url=base,
                    get_updates_buf=buf,
                    timeout=GETUPDATES_TIMEOUT_S,
                )
                if _is_stale_response(resp):
                    mark_session_expired(owner)
                    backoff = 1.0
                    break
                ret = resp.get("ret")
                if ret not in (None, 0):
                    raise RuntimeError(f"getupdates ret={ret} errmsg={resp.get('errmsg')}")

                new_buf = resp.get("get_updates_buf")
                if new_buf is None:
                    new_buf = buf
                new_buf_s = str(new_buf)
                if new_buf_s != buf:
                    persist_updates_buf(new_buf_s, owner=owner)

                msgs = resp.get("msgs") or resp.get("msg_list") or []
                if isinstance(msgs, list):
                    for msg in msgs:
                        if _INBOUND_STOP.is_set() or stop_ev.is_set():
                            break
                        if isinstance(msg, dict):
                            try:
                                handle_inbound_message(msg, owner=owner)
                            except Exception:  # noqa: BLE001
                                pass
                backoff = 1.0
            except Exception as e:  # noqa: BLE001
                if _is_stale_error(e):
                    mark_session_expired(owner)
                    break
                stop_ev.wait(timeout=backoff)
                backoff = min(backoff * 2.0, INBOUND_BACKOFF_MAX_S)
