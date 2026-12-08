"""通知通道抽象：飞书 + 微信（Server酱 / PushPlus / WxPusher / 企微机器人）。"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any, Protocol

from . import paths
from .board_view import load_signals, previous_as_of
from .schema import DISCLAIMER

TZ = timezone(timedelta(hours=8))

SELL_ACTIONS = frozenset({"卖出", "减仓"})
ACTION_RANK = {
    "观望": 0,
    "持有": 1,
    "加仓": 2,
    "买入": 3,
    "减仓": 4,
    "卖出": 5,
}


class NotifyChannel(Protocol):
    name: str

    def configured(self) -> bool: ...

    def send_text(self, text: str, *, title: str | None = None) -> dict[str, Any]: ...


def _http_json(
    url: str,
    payload: dict[str, Any] | None = None,
    *,
    method: str = "POST",
    form: dict[str, str] | None = None,
    timeout: int = 15,
) -> dict[str, Any]:
    if form is not None:
        data = urllib.parse.urlencode(form).encode("utf-8")
        headers = {"Content-Type": "application/x-www-form-urlencoded"}
    else:
        data = json.dumps(payload or {}).encode("utf-8")
        headers = {"Content-Type": "application/json"}
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            try:
                parsed: Any = json.loads(raw)
            except Exception:  # noqa: BLE001
                parsed = {"raw": raw}
            return {"ok": True, "skipped": False, "status": resp.status, "response": parsed}
    except urllib.error.HTTPError as e:
        body = e.read()[:300]
        return {
            "ok": False,
            "skipped": False,
            "error": f"HTTP {e.code}: {body!r}",
        }
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "skipped": False, "error": str(e)}


# ----- Feishu -----


def feishu_webhook_url() -> str | None:
    url = (
        os.environ.get("FEISHU_WEBHOOK")
        or os.environ.get("FEISHU_WEBHOOK_URL")
        or ""
    ).strip()
    return url or None


class FeishuChannel:
    name = "feishu"

    def __init__(self, webhook: str | None = None) -> None:
        self._webhook = (webhook or "").strip() or None

    def configured(self) -> bool:
        return bool(self._webhook or feishu_webhook_url())

    def send_text(self, text: str, *, title: str | None = None) -> dict[str, Any]:
        url = (self._webhook or feishu_webhook_url() or "").strip()
        if not url:
            return {
                "ok": False,
                "skipped": True,
                "reason": "未配置 FEISHU_WEBHOOK",
                "channel": self.name,
            }
        body = {
            "msg_type": "text",
            "content": {"text": (f"{title}\n\n{text}" if title else text)[:3500]},
        }
        out = _http_json(url, body)
        out["channel"] = self.name
        if not out.get("ok"):
            return out
        parsed = out.get("response") or {}
        ok = True
        if isinstance(parsed, dict):
            if "StatusCode" in parsed:
                ok = parsed.get("StatusCode") == 0
            elif "code" in parsed:
                ok = parsed.get("code") == 0
        out["ok"] = ok
        return out


def send_feishu_text(text: str, *, webhook: str | None = None) -> dict[str, Any]:
    return FeishuChannel(webhook=webhook).send_text(text)


# ----- WeChat providers -----


def wechat_provider() -> str:
    from .notify_settings import effective_wechat

    return effective_wechat()["provider"]


def wechat_token() -> str:
    from .notify_settings import effective_wechat

    return effective_wechat()["token"]


def wechat_uids() -> str:
    from .notify_settings import effective_wechat

    return effective_wechat()["uids"]


def wechat_configured() -> bool:
    return bool(wechat_provider() and wechat_token())


def public_base_url() -> str:
    return (os.environ.get("PUBLIC_BASE_URL") or "https://ecardaily.top").rstrip("/")


def notify_blocked_for_guest() -> bool:
    """游客不推送。多用户开启后由 accounts/tenant 判定；否则仅显式标记时跳过。"""
    flag = (os.environ.get("LUCKYCAT_NOTIFY_SKIP_GUEST") or "1").strip().lower()
    if flag in ("0", "false", "no", "off"):
        return False
    try:
        from .accounts import current_principal  # type: ignore

        prin = current_principal()
        if prin is None:
            # 无身份上下文（如未开多用户 / 系统任务未绑用户）不按游客拦截
            return False
        role = str(getattr(prin, "role", "") or "").lower()
        if role in ("guest", "anonymous", "anon"):
            return True
        if bool(getattr(prin, "is_guest", False)):
            return True
    except Exception:  # noqa: BLE001
        pass
    return False


def openclaw_hook_url() -> str:
    return (
        os.environ.get("OPENCLAW_HOOK_URL")
        or os.environ.get("OPENCLAW_LUCKYCAT_HOOK_URL")
        or "http://127.0.0.1:18789/hooks/luckycat-alert"
    ).rstrip("/")


def _send_openclaw_weixin(
    text: str,
    *,
    title: str | None,
    token: str,
    to: str,
) -> dict[str, Any]:
    """经本机 OpenClaw Gateway hook 推送到个人微信（channel=openclaw-weixin）。"""
    if notify_blocked_for_guest():
        return {
            "ok": False,
            "skipped": True,
            "reason": "游客不推送",
            "channel": "wechat",
            "provider": "openclaw-weixin",
        }
    recipient = (to or "").strip()
    if not recipient:
        return {
            "ok": False,
            "skipped": True,
            "reason": "未配置 OpenClaw 收件人 to（微信用户 id）",
            "channel": "wechat",
            "provider": "openclaw-weixin",
        }
    body_text = f"{title}\n\n{text}" if title else text
    url = openclaw_hook_url()
    payload: dict[str, Any] = {
        "message": body_text[:3500],
        "name": "LuckyCat",
        "deliver": True,
        "channel": "openclaw-weixin",
        "to": recipient,
        "wakeMode": "now",
    }
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {token}",
            "x-openclaw-token": token,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            try:
                parsed: Any = json.loads(raw)
            except Exception:  # noqa: BLE001
                parsed = {"raw": raw}
            return {
                "ok": True,
                "skipped": False,
                "status": resp.status,
                "response": parsed,
                "channel": "wechat",
                "provider": "openclaw-weixin",
            }
    except urllib.error.HTTPError as e:
        body = e.read()[:300]
        return {
            "ok": False,
            "skipped": False,
            "error": f"HTTP {e.code}: {body!r}",
            "channel": "wechat",
            "provider": "openclaw-weixin",
        }
    except Exception as e:  # noqa: BLE001
        return {
            "ok": False,
            "skipped": False,
            "error": str(e),
            "channel": "wechat",
            "provider": "openclaw-weixin",
        }


class WeChatChannel:
    """WECHAT_PUSH_PROVIDER: serverchan | pushplus | wxpusher | wecom_bot | openclaw-weixin"""

    name = "wechat"

    def configured(self) -> bool:
        if not wechat_configured():
            return False
        if wechat_provider() in ("openclaw-weixin", "openclaw_weixin", "openclaw", "weixin"):
            return bool(wechat_token() and wechat_uids().strip())
        return True

    def send_text(self, text: str, *, title: str | None = None) -> dict[str, Any]:
        provider = wechat_provider()
        token = wechat_token()
        if not provider or not token:
            return {
                "ok": False,
                "skipped": True,
                "reason": "未配置 WECHAT_PUSH_PROVIDER / WECHAT_PUSH_TOKEN",
                "channel": self.name,
            }
        title = title or "LuckyCat 提醒"
        if provider in ("openclaw-weixin", "openclaw_weixin", "openclaw", "weixin"):
            return _send_openclaw_weixin(
                text, title=title, token=token, to=wechat_uids()
            )
        if provider in ("serverchan", "server_chan", "sct"):
            url = f"https://sctapi.ftqq.com/{token}.send"
            out = _http_json(url, form={"title": title[:100], "desp": text})
        elif provider in ("pushplus", "push_plus"):
            out = _http_json(
                "https://www.pushplus.plus/send",
                {
                    "token": token,
                    "title": title[:100],
                    "content": text,
                    "template": "txt",
                },
            )
        elif provider in ("wxpusher",):
            uids = [u.strip() for u in wechat_uids().split(",") if u.strip()]
            payload: dict[str, Any] = {
                "appToken": token,
                "content": text,
                "summary": title[:20],
                "contentType": 1,
            }
            if uids:
                payload["uids"] = uids
            out = _http_json(
                "https://wxpusher.zjiecode.com/api/send/message",
                payload,
            )
        elif provider in ("wecom_bot", "wecom", "qywx"):
            out = _http_json(
                token,
                {
                    "msgtype": "text",
                    "text": {"content": f"{title}\n\n{text}"[:2048]},
                },
            )
        else:
            return {
                "ok": False,
                "skipped": False,
                "error": f"未知 WECHAT_PUSH_PROVIDER: {provider}",
                "channel": self.name,
            }
        out["channel"] = self.name
        out["provider"] = provider
        if out.get("ok") and isinstance(out.get("response"), dict):
            resp = out["response"]
            if provider in ("serverchan", "server_chan", "sct"):
                out["ok"] = resp.get("code") in (0, 200)
            elif provider in ("pushplus", "push_plus"):
                out["ok"] = resp.get("code") == 200
            elif provider == "wxpusher":
                out["ok"] = resp.get("code") == 1000 or resp.get("success") is True
            elif provider in ("wecom_bot", "wecom", "qywx"):
                out["ok"] = resp.get("errcode", 0) == 0
        return out


def get_channels() -> list[NotifyChannel]:
    return [FeishuChannel(), WeChatChannel()]


# ----- Sell / reduce events + dedupe -----


def _is_sell_upgrade(prev_action: str | None, new_action: str | None) -> bool:
    if new_action not in SELL_ACTIONS:
        return False
    if prev_action not in SELL_ACTIONS:
        return True
    return ACTION_RANK.get(new_action or "", 0) > ACTION_RANK.get(prev_action or "", 0)


def sell_upgrade_events(
    as_of: str,
    signals: dict[str, Any] | None = None,
    *,
    portfolio_codes: set[str] | None = None,
) -> list[dict[str, Any]]:
    """持仓上新的卖出/减仓，或减仓→卖出等升级。"""
    signals = signals if signals is not None else load_signals(as_of)["signals"]
    prev = previous_as_of(as_of)
    yesterday = load_signals(prev)["signals"] if prev else {}
    events: list[dict[str, Any]] = []
    for code, card in sorted(signals.items()):
        in_pf = bool(card.get("in_portfolio"))
        if portfolio_codes is not None:
            in_pf = in_pf or code in portfolio_codes
        if not in_pf:
            continue
        a = card.get("action")
        b = (yesterday.get(code) or {}).get("action")
        if not _is_sell_upgrade(b, a):
            continue
        events.append(
            {
                "code": code,
                "name": card.get("name") or code,
                "from": b,
                "to": a,
                "card": card,
                "dedupe_key": f"{as_of}:{code}:{a}",
            }
        )
    return events


def _dedupe_path():
    p = paths.INTERNAL / "alerts"
    p.mkdir(parents=True, exist_ok=True)
    return p / "wechat_push_dedupe.json"


def load_dedupe() -> set[str]:
    path = _dedupe_path()
    if not path.exists():
        return set()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return set(data.get("keys") or [])
    except Exception:  # noqa: BLE001
        return set()


def save_dedupe(keys: set[str]) -> None:
    path = _dedupe_path()
    trimmed = sorted(keys)[-500:]
    path.write_text(
        json.dumps(
            {
                "keys": trimmed,
                "updated_at": datetime.now(TZ).isoformat(),
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )


def format_sell_push_message(event: dict[str, Any], *, as_of: str) -> tuple[str, str]:
    card = event.get("card") or {}
    code = event.get("code")
    name = event.get("name") or code
    action = event.get("to") or card.get("action")
    band = card.get("price_band") or {}
    if isinstance(band, dict) and (
        band.get("low") is not None or band.get("high") is not None
    ):
        price = f"{band.get('low', '—')}–{band.get('high', '—')}"
    else:
        price = "—"
        rules = card.get("exit_rules") or card.get("entry_rules") or []
        if rules:
            price = str(rules[0])[:40]
    stop = card.get("stop_loss")
    if stop is None:
        for r in card.get("exit_rules") or []:
            if "止损" in str(r):
                stop = r
                break
    reason = ""
    for e in card.get("evidence") or []:
        if isinstance(e, dict) and e.get("text"):
            reason = str(e["text"])[:80]
            break
    if not reason:
        reason = "见系统信号卡"
    title = f"LuckyCat · {action}提醒 · {name}"
    link = f"{public_base_url()}/?code={urllib.parse.quote(str(code))}"
    text = "\n".join(
        [
            f"标的：{name}（{code}）",
            f"建议：{action}",
            f"价位：{price}",
            f"止损：{stop if stop is not None else '—'}",
            f"理由：{reason}",
            f"日期：{as_of}",
            f"详情：{link}",
            "",
            DISCLAIMER,
        ]
    )
    return title, text


def format_daily_alert_message(alert: dict[str, Any], *, gate: str | None = None) -> str:
    as_of = alert.get("as_of") or ""
    lines = alert.get("lines") or [c.get("text") for c in (alert.get("changes") or [])]
    gate = gate or alert.get("liquidity_gate") or "—"
    parts = [
        f"LuckyCat 持仓动作变化 · {as_of}",
        f"流动性门控：{gate}",
        DISCLAIMER,
        "",
    ]
    if lines:
        parts.append("关注：")
        parts.extend(f"· {x}" for x in lines[:20])
    else:
        parts.append("今日无卖出/加仓类变化。")
    return "\n".join(parts)


def push_sell_upgrades(
    result: dict[str, Any],
    *,
    force: bool = False,
) -> dict[str, Any]:
    """日更后：对卖出/减仓升级推微信；飞书若已配置则发摘要（并存，去留待产品拍板）。"""
    as_of = result.get("as_of") or datetime.now(TZ).strftime("%Y-%m-%d")
    signals = result.get("signals") or {}
    portfolio = result.get("portfolio") or {}
    codes = {p.get("code") for p in (portfolio.get("positions") or []) if p.get("code")}
    events = sell_upgrade_events(as_of, signals, portfolio_codes=codes)
    dedupe = load_dedupe()
    wechat = WeChatChannel()
    sent: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []

    for ev in events:
        key = ev["dedupe_key"]
        if not force and key in dedupe:
            skipped.append({"dedupe_key": key, "reason": "同日已推送"})
            continue
        title, text = format_sell_push_message(ev, as_of=as_of)
        w = wechat.send_text(text, title=title)
        item = {
            "dedupe_key": key,
            "code": ev["code"],
            "action": ev["to"],
            "wechat": w,
        }
        if w.get("skipped"):
            skipped.append({**item, "reason": w.get("reason")})
            continue
        sent.append(item)
        if w.get("ok"):
            dedupe.add(key)

    save_dedupe(dedupe)
    return {
        "as_of": as_of,
        "events": len(events),
        "sent": sent,
        "skipped": skipped,
        "wechat_configured": wechat.configured(),
    }


def send_test_message(channel: str = "wechat") -> dict[str, Any]:
    text = (
        f"LuckyCat 通知测试 · {datetime.now(TZ).strftime('%Y-%m-%d %H:%M')}\n"
        f"{DISCLAIMER}"
    )
    ch = channel.strip().lower()
    if ch in ("wechat", "wx"):
        return WeChatChannel().send_text(text, title="LuckyCat 测试")
    if ch in ("feishu", "lark"):
        return FeishuChannel().send_text(text, title="LuckyCat 测试")
    return {"ok": False, "error": f"未知 channel: {channel}"}
