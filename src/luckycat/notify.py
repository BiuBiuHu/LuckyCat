"""通知通道：首期飞书自定义机器人 Webhook（可选）。"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Any


def feishu_webhook_url() -> str | None:
    url = (
        os.environ.get("FEISHU_WEBHOOK")
        or os.environ.get("FEISHU_WEBHOOK_URL")
        or ""
    ).strip()
    return url or None


def send_feishu_text(text: str, *, webhook: str | None = None) -> dict[str, Any]:
    url = (webhook or feishu_webhook_url() or "").strip()
    if not url:
        return {"ok": False, "skipped": True, "reason": "未配置 FEISHU_WEBHOOK"}

    body = {
        "msg_type": "text",
        "content": {"text": text[:3500]},
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            try:
                parsed = json.loads(raw)
            except Exception:  # noqa: BLE001
                parsed = {"raw": raw}
            ok = bool(parsed.get("StatusCode") == 0 or parsed.get("code") in (0, None))
            # 飞书成功常见 {"StatusCode":0,"StatusMessage":"success"} 或 {"code":0}
            if "StatusCode" in parsed:
                ok = parsed.get("StatusCode") == 0
            elif "code" in parsed:
                ok = parsed.get("code") == 0
            return {"ok": ok, "skipped": False, "response": parsed}
    except urllib.error.HTTPError as e:
        return {"ok": False, "skipped": False, "error": f"HTTP {e.code}: {e.read()[:200]!r}"}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "skipped": False, "error": str(e)}


def format_daily_alert_message(alert: dict[str, Any], *, gate: str | None = None) -> str:
    as_of = alert.get("as_of") or ""
    lines = alert.get("lines") or [c.get("text") for c in (alert.get("changes") or [])]
    gate = gate or alert.get("liquidity_gate") or "—"
    parts = [
        f"LuckyCat 持仓动作变化 · {as_of}",
        f"流动性门控：{gate}",
        "研究信号，非投资建议。",
        "",
    ]
    if lines:
        parts.append("关注：")
        parts.extend(f"· {x}" for x in lines[:20])
    else:
        parts.append("今日无卖出/加仓类变化。")
    return "\n".join(parts)
