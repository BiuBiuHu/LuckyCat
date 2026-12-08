"""微信入站 → LuckyCat 顾问对话（run_chat / outer_agent 结构化路由）。

按已绑定的招财猫账号跑顾问，落盘到现有 conversations，再把文本回发微信。
禁止游客；限频与长度限制；不自动下单。
"""

from __future__ import annotations

import os
import re
import threading
import time
from collections import defaultdict, deque
from typing import Any

from .schema import DISCLAIMER

PROCESSING_TEXT = "处理中，招财猫正在分析…"
UNBOUND_TEXT = "尚未绑定招财猫账号。请先在网页登录并扫码绑定微信后再提问。"
RATE_LIMIT_TEXT = "提问过于频繁，请稍后再试。"
EMPTY_TEXT = "请发送文字问题（持仓复盘、关注标的等）。"
GUEST_DENIED = "游客账号不开放微信顾问。"

_DEFAULT_MAX_IN = 800
_DEFAULT_MAX_OUT = 1800
_DEFAULT_RATE_PER_MIN = 6
_CHUNK = 700

_lock = threading.Lock()
_rate: dict[str, deque[float]] = defaultdict(deque)


def _env_int(name: str, default: int) -> int:
    try:
        return int((os.environ.get(name) or str(default)).strip())
    except ValueError:
        return default


def max_in_chars() -> int:
    return max(40, _env_int("LUCKYCAT_WEIXIN_MAX_IN", _DEFAULT_MAX_IN))


def max_out_chars() -> int:
    return max(200, _env_int("LUCKYCAT_WEIXIN_MAX_OUT", _DEFAULT_MAX_OUT))


def rate_per_min() -> int:
    return max(1, _env_int("LUCKYCAT_WEIXIN_RATE_PER_MIN", _DEFAULT_RATE_PER_MIN))


def weixin_conversation_id(owner: str) -> str:
    safe = re.sub(r"[^a-zA-Z0-9._-]+", "_", (owner or "").strip())[:48] or "user"
    return f"wx-{safe}"


def _chat_mode() -> str:
    try:
        from .llm_client import llm_config

        return "llm" if llm_config().get("ready") else "dry_run"
    except Exception:  # noqa: BLE001
        return "dry_run"


def check_rate_limit(owner: str) -> bool:
    """True = 允许；False = 超限。"""
    now = time.time()
    window = 60.0
    limit = rate_per_min()
    with _lock:
        q = _rate[owner]
        while q and now - q[0] > window:
            q.popleft()
        if len(q) >= limit:
            return False
        q.append(now)
        return True


def _chunk_text(text: str, *, size: int = _CHUNK) -> list[str]:
    t = (text or "").strip()
    if not t:
        return []
    if len(t) <= size:
        return [t]
    parts: list[str] = []
    i = 0
    while i < len(t):
        parts.append(t[i : i + size])
        i += size
    return parts


def _ensure_conv_meta(conversation_id: str, owner: str) -> None:
    from .chat_runner import _conv_dir, _write_json, _ts

    cdir = _conv_dir(conversation_id)
    meta_path = cdir / "meta.json"
    meta: dict[str, Any] = {}
    if meta_path.exists():
        try:
            meta = json_load(meta_path) or {}
        except Exception:  # noqa: BLE001
            meta = {}
    meta.update(
        {
            "conversation_id": conversation_id,
            "title": f"微信顾问 · {owner}",
            "channel": "weixin",
            "owner": owner,
            "updated_at": _ts(),
            "file_titles": dict(meta.get("file_titles") or {}),
        }
    )
    _write_json(meta_path, meta)


def json_load(path) -> dict[str, Any]:  # noqa: ANN001
    import json

    data = json.loads(path.read_text(encoding="utf-8"))
    return data if isinstance(data, dict) else {}


def format_advisor_reply(assistant_text: str, *, intent: str | None = None) -> str:
    body = (assistant_text or "").strip() or "（无文本回复）"
    cap = max_out_chars()
    if len(body) > cap:
        body = body[: cap - 12].rstrip() + "\n…(已截断)"
    # 免责声明：有则保留，无则追加
    if DISCLAIMER not in body:
        body = f"{body}\n\n{DISCLAIMER}"
    if intent and intent not in body and len(body) < cap:
        # 不强调意图标签，避免噪音
        pass
    return body


def run_weixin_advisor(*, owner: str, text: str) -> dict[str, Any]:
    """调用现有 run_chat（外层助手 + 模型结构化路由），写入 conversations。"""
    from .chat_runner import run_chat

    query = (text or "").strip()
    if not query:
        return {"ok": False, "reason": "empty", "assistant_text": EMPTY_TEXT}

    limit = max_in_chars()
    if len(query) > limit:
        query = query[:limit].rstrip() + "…"

    cid = weixin_conversation_id(owner)
    _ensure_conv_meta(cid, owner)
    mode = _chat_mode()
    try:
        out = run_chat(query, mode=mode, conversation_id=cid, verify=False)
    except Exception as e:  # noqa: BLE001
        return {
            "ok": False,
            "reason": "chat_failed",
            "error": str(e)[:300],
            "assistant_text": f"分析失败：{str(e)[:160]}\n\n{DISCLAIMER}",
            "conversation_id": cid,
        }
    reply = format_advisor_reply(
        str(out.get("assistant_text") or ""),
        intent=str(out.get("intent") or "") or None,
    )
    return {
        "ok": bool(out.get("ok", True)),
        "assistant_text": reply,
        "conversation_id": cid,
        "intent": out.get("intent"),
        "mode": mode,
        "elapsed_s": out.get("elapsed_s"),
    }


def send_chunked_weixin_text(
    *,
    text: str,
    to_user_id: str,
    token: str,
    base_url: str,
    context_token: str | None,
) -> list[dict[str, Any]]:
    from .weixin_clawbot import send_text_message

    results: list[dict[str, Any]] = []
    for part in _chunk_text(text, size=_CHUNK):
        results.append(
            send_text_message(
                text=part,
                to_user_id=to_user_id,
                token=token,
                base_url=base_url,
                context_token=context_token,
            )
        )
    return results
