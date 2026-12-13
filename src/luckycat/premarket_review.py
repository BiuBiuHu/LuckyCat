"""盘前复盘能力（capability_id=`premarket_review`）。

对比上一交易日收盘与本日盘前/开盘初；与 16:05 日更、盘中盯盘互补。
可注册的只读能力：不改持仓。手动与对话走同一入口 `run_premarket_review` /
`capabilities.run_capability("premarket_review", ...)`。
不在此绑定调度器；调度 worker 日后按 capability_id 挂载即可。
"""

from __future__ import annotations

import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from . import paths, tenant
from .capabilities import CapabilitySpec, register_capability
from .portfolio_store import is_guest, load_portfolio_for, primary_owner, resolve_tenant_id
from .trading_calendar import is_trading_day, previous_trading_day

_TZ = timezone(timedelta(hours=8))

CAPABILITY_ID = "premarket_review"
# 建议默认时刻（仅元数据，供日后调度选用；本模块不执行定时）
SUGGESTED_DEFAULT_TIME = (os.environ.get("LUCKYCAT_PREMARKET_TIME") or "09:00").strip() or "09:00"


def _today() -> str:
    return datetime.now(_TZ).strftime("%Y-%m-%d")


def _now_iso() -> str:
    return datetime.now(_TZ).strftime("%Y-%m-%dT%H:%M:%S%z")


def _premarket_dir() -> Path:
    d = paths.INTERNAL / "premarket"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _bucket_action(action: str | None, gate: str | None) -> str:
    """红灯压加仓不压卖出（与 board_view 一致）。"""
    if action in ("卖出", "减仓"):
        return "sell"
    if action in ("加仓", "买入"):
        if gate == "红":
            return "hold"
        return "add"
    return "hold"


def _safe_float(v: Any) -> float | None:
    try:
        if v is None or v == "":
            return None
        return float(v)
    except (TypeError, ValueError):
        return None


def _round(v: float | None, n: int = 3) -> float | None:
    return None if v is None else round(v, n)


def collect_premarket_facts(
    owner: str,
    *,
    as_of: str | None = None,
) -> dict[str, Any]:
    """代码侧拉齐事实；模型只许基于此写正文，不得补数字。"""
    from .alerts import load_alerts, load_intraday_alerts
    from .board_view import load_signals

    day = as_of or _today()
    prev = previous_trading_day(day)
    portfolio = load_portfolio_for(owner)
    positions = [p for p in (portfolio.get("positions") or []) if isinstance(p, dict) and p.get("code")]
    codes = [str(p["code"]).strip() for p in positions]

    # 昨收侧：信号 / 告警 / 盯盘
    prev_pack = load_signals(prev) if prev else {"as_of": None, "signals": {}}
    prev_signals = prev_pack.get("signals") or {}
    prev_alerts = load_alerts(prev) if prev else None
    prev_gate = None
    prev_gate_note = None
    if isinstance(prev_alerts, dict):
        prev_gate = prev_alerts.get("liquidity_gate")
        prev_gate_note = prev_alerts.get("gate_note")
    if not prev_gate:
        for card in prev_signals.values():
            if isinstance(card, dict) and card.get("liquidity_gate"):
                prev_gate = card.get("liquidity_gate")
                break
    intraday_events = load_intraday_alerts(prev) if prev else []
    intraday_brief = []
    for ev in intraday_events[-12:]:
        if not isinstance(ev, dict):
            continue
        intraday_brief.append(
            {
                "id": ev.get("id"),
                "code": ev.get("code") or ev.get("symbol"),
                "name": ev.get("name"),
                "kind": ev.get("kind") or ev.get("type") or ev.get("level"),
                "text": (ev.get("text") or ev.get("summary") or ev.get("title") or "")[:120],
                "at": ev.get("at") or ev.get("ts"),
            }
        )

    # 今日盘前门控 + 隔夜流动性（已有数据源，不编造新闻）
    today_gate = "数据不足"
    today_gate_note = ""
    overnight_bits: list[str] = []
    try:
        from a_share_data.liquidity import evaluate_liquidity_gate

        gate_res = evaluate_liquidity_gate()
        today_gate = str(gate_res.get("liquidity_gate") or "数据不足")
        today_gate_note = str(gate_res.get("gate_note") or "")
        for ev in gate_res.get("evidence") or []:
            if isinstance(ev, dict) and ev.get("text"):
                overnight_bits.append(str(ev["text"])[:160])
    except Exception as e:  # noqa: BLE001
        today_gate_note = f"大环境数据暂不可用：{e}"

    # 行情：昨收 / 今开 / 最新 / 涨跌 / 成交
    quotes: dict[str, Any] = {}
    quote_errors: dict[str, str] = {}
    quote_provider = None
    if codes:
        try:
            from a_share_data.realtime import fetch_realtime_quotes

            rt = fetch_realtime_quotes(codes)
            quotes.update(rt.get("quotes") or {})
            quote_errors.update(rt.get("errors") or {})
            quote_provider = rt.get("provider")
        except Exception as e:  # noqa: BLE001
            quote_errors = {c: f"realtime: {e}" for c in codes}
        missing = [c for c in codes if c not in quotes]
        if missing:
            try:
                from a_share_data.quotes import fetch_quotes_for_codes

                ak = fetch_quotes_for_codes(missing)
                quotes.update(ak.get("quotes") or {})
                for c, msg in (ak.get("errors") or {}).items():
                    if c not in quotes:
                        quote_errors[c] = msg
                quote_provider = (quote_provider or "") + "+akshare" if quote_provider else "akshare"
            except Exception as e:  # noqa: BLE001
                for c in missing:
                    quote_errors[c] = quote_errors.get(c) or f"akshare: {e}"

    holdings_rows: list[dict[str, Any]] = []
    focus_sell: list[str] = []
    focus_add: list[str] = []
    focus_hold: list[str] = []

    for pos in positions:
        code = str(pos.get("code") or "").strip()
        name = str(pos.get("name") or code)
        q = quotes.get(code) or {}
        sig = prev_signals.get(code) or {}
        action = sig.get("action")
        bucket = _bucket_action(action, today_gate)
        prev_close = _safe_float(q.get("prev_close"))
        open_px = _safe_float(q.get("open"))
        last = _safe_float(q.get("last"))
        chg_pct = _safe_float(q.get("chg_pct"))
        open_vs_prev = None
        if open_px is not None and prev_close not in (None, 0):
            open_vs_prev = round((open_px - prev_close) / prev_close * 100, 3)
        evidence0 = ""
        if isinstance(sig.get("evidence"), list) and sig["evidence"]:
            evidence0 = str((sig["evidence"][0] or {}).get("text") or "")[:80]
        suppressed = bool(action in ("加仓", "买入") and today_gate == "红")
        if suppressed:
            bucket = "hold"
        row = {
            "code": code,
            "name": name,
            "shares": pos.get("shares"),
            "cost": pos.get("cost"),
            "prev_close": _round(prev_close),
            "open": _round(open_px),
            "last": _round(last),
            "chg_pct": _round(chg_pct, 2),
            "open_vs_prev_pct": open_vs_prev,
            "volume_lots": q.get("volume_lots"),
            "y_action": action,
            "y_confidence": sig.get("confidence"),
            "evidence": evidence0,
            "hint": {"sell": "该卖/减仓", "add": "可加仓", "hold": "继续持有"}.get(bucket, "继续持有"),
            "bucket": bucket,
            "gate_suppressed_add": suppressed,
        }
        holdings_rows.append(row)
        label = f"{name}({code})"
        if bucket == "sell":
            focus_sell.append(label)
        elif bucket == "add":
            focus_add.append(label)
        else:
            focus_hold.append(label)

    gate_changed = (str(prev_gate or "") != str(today_gate or "")) if prev_gate else True

    return {
        "as_of": day,
        "previous_trading_day": prev,
        "owner": owner,
        "tenant_id": resolve_tenant_id(owner),
        "is_trading_day": is_trading_day(day),
        "collected_at": _now_iso(),
        "quote_provider": quote_provider,
        "quote_errors": quote_errors,
        "prev_close": {
            "as_of": prev,
            "liquidity_gate": prev_gate,
            "gate_note": prev_gate_note,
            "n_signals": len(prev_signals),
            "signal_actions": {
                c: (card or {}).get("action")
                for c, card in prev_signals.items()
                if isinstance(card, dict)
            },
            "intraday_events": intraday_brief,
            "n_intraday": len(intraday_events),
        },
        "premarket": {
            "liquidity_gate": today_gate,
            "gate_note": today_gate_note,
            "overnight_evidence": overnight_bits[:8],
            "note": "隔夜外盘/公告：仅纳入已有流动性数据源证据；无额外新闻源时不编造。",
        },
        "gate_change": {
            "from": prev_gate,
            "to": today_gate,
            "changed": gate_changed,
        },
        "holdings": holdings_rows,
        "focus": {
            "sell": focus_sell,
            "add": focus_add,
            "hold": focus_hold,
            "rule": "大环境偏弱时压加仓不压卖出",
        },
        "cash_cny": portfolio.get("cash_cny"),
    }


_JARGON_RES = (
    ("流动性门控", "大环境"),
    ("门控", "大环境"),
    ("研究信号", "昨收提示"),
    ("绿灯", "偏稳"),
    ("黄灯", "偏谨慎"),
    ("红灯", "偏防守"),
)


def _scrub_user_text(text: str, *, trim_edges: bool = True) -> str:
    """出站文案清洗：去掉内部术语与颜色灯号写法。"""
    import re

    t = str(text or "")
    for a, b in _JARGON_RES:
        t = t.replace(a, b)
    # 「红 → 绿」「黄->红」等灯号箭头
    t = re.sub(r"[绿黄红]\s*[→\->～~]+\s*[绿黄红]", "大环境有变化", t)
    t = re.sub(r"(?<![A-Za-z0-9])[绿黄红](?![A-Za-z0-9])", "—", t)
    if trim_edges:
        return t.strip(" ：:，,|")
    return t


def _climate_plain(gate: str | None, note: str = "") -> str:
    """内部流动性门控 → 用户可读大环境一句话（不出现门控/颜色术语）。"""
    g = str(gate or "").strip()
    if g == "绿":
        base = "今天大环境整体平稳，可按计划正常操作"
    elif g == "黄":
        base = "今天整体偏谨慎，先别急着加仓，优先看清持仓强弱"
    elif g == "红":
        base = "今天更适合防守：先别加仓，该减的可以按计划执行"
    else:
        base = "今天大环境数据暂不完整，操作上先保守一点"
    note = _scrub_user_text(note)
    # 过长/过技术的 note 只留短数字摘要
    if note and len(note) <= 72 and "压买入" not in note:
        return f"{base}（{note}）"
    return base


def _fmt_px(v: Any) -> str:
    if v is None or v == "":
        return "—"
    try:
        return f"{float(v):.3f}".rstrip("0").rstrip(".")
    except (TypeError, ValueError):
        return str(v)


def _fmt_pct(v: Any) -> str:
    if v is None or v == "":
        return "—"
    try:
        return f"{float(v):+.2f}%"
    except (TypeError, ValueError):
        return str(v)


def _row_reason(h: dict[str, Any], *, kind: str, compact: bool = False) -> str:
    """精简理由：持仓多时只留动作依据一句。"""
    y = h.get("y_action")
    if compact:
        if kind == "sell" and y:
            return f"昨收「{y}」"
        if kind == "add":
            bits = []
            if y:
                bits.append(f"昨收「{y}」")
            if h.get("open") is not None:
                bits.append(f"开 {_fmt_px(h.get('open'))}")
            return "，".join(bits) if bits else "具备加仓条件"
        if y:
            return f"昨收「{y}」"
        return "观望"
    bits: list[str] = []
    ev = _scrub_user_text(str(h.get("evidence") or ""))
    if ev and "报价" in ev and h.get("last") is not None:
        bits.append(f"现价 {_fmt_px(h.get('last'))}")
    elif ev and len(ev) <= 40:
        bits.append(ev)
    if y:
        bits.append(f"昨收「{y}」")
    if kind == "add" and h.get("open") is not None:
        bits.append(f"参考开盘 {_fmt_px(h.get('open'))}")
    if kind == "sell" and h.get("chg_pct") is not None:
        bits.append(f"涨跌 {_fmt_pct(h.get('chg_pct'))}")
    if h.get("gate_suppressed_add"):
        bits.append("大环境偏弱暂不加")
    return "；".join(bits) if bits else "依据昨收与盘前行情"


def build_premarket_sections(facts: dict[str, Any]) -> list[dict[str, Any]]:
    """能力返回的结构化分区（盘后总结等可复用同一风格）。"""
    from .weixin_format import empty_placeholder

    holdings = [h for h in (facts.get("holdings") or []) if isinstance(h, dict)]
    pre = facts.get("premarket") or {}
    climate = _climate_plain(pre.get("liquidity_gate"), str(pre.get("gate_note") or ""))
    compact = len(holdings) >= 4

    sell_rows = [h for h in holdings if h.get("bucket") == "sell"]
    add_rows = [h for h in holdings if h.get("bucket") == "add"]
    hold_rows = [h for h in holdings if h.get("bucket") == "hold"]

    if sell_rows and add_rows:
        conclusion = f"{climate}。有减有加，先分清优先级。"
    elif sell_rows:
        conclusion = f"{climate}。今天优先处理该减/该卖。"
    elif add_rows:
        conclusion = f"{climate}。可关注具备加仓条件的标的。"
    elif holdings:
        conclusion = f"{climate}。持仓以观望为主。"
    else:
        conclusion = f"{climate}。当前账户无持仓。"

    def _action_items(rows: list[dict[str, Any]], kind: str) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for h in rows:
            name = str(h.get("name") or "")
            code = str(h.get("code") or "")
            reason = _row_reason(h, kind=kind, compact=compact or kind == "hold")
            action = {"add": "可加仓", "sell": "减仓", "hold": "持有"}.get(kind, "持有")
            item: dict[str, Any] = {
                "name": name,
                "code": "" if compact or kind == "hold" else code,
                "action": action,
                "reason": reason,
                "compact": compact or kind == "hold",
            }
            if kind == "add" and not compact and h.get("open") is not None:
                item["condition"] = f"开盘参考 {_fmt_px(h.get('open'))}"
            out.append(item)
        return out

    watch: list[str] = []
    for t in (pre.get("overnight_evidence") or [])[:3]:
        bit = _scrub_user_text(str(t)[:90])
        if bit and "大环境有变化" not in bit:
            watch.append(bit)
    for h in holdings:
        ov = h.get("open_vs_prev_pct")
        if ov is None:
            continue
        try:
            if abs(float(ov)) >= 1.5:
                watch.append(f"{h.get('name')} 开盘 {_fmt_pct(ov)}，留意强弱")
        except (TypeError, ValueError):
            pass
    prev = facts.get("prev_close") or {}
    for ev in (prev.get("intraday_events") or [])[:3]:
        if not isinstance(ev, dict):
            continue
        raw = (ev.get("text") or "").strip()
        bit = _scrub_user_text(raw)
        if not bit or "大环境有变化" in bit or "大环境变化" in bit:
            continue
        name = (ev.get("name") or ev.get("code") or "").strip()
        short = bit[:70]
        watch.append(f"昨盘中·{name} {short}" if name else f"昨盘中·{short}")
    watch = watch[:6]

    compare_items: list[str] = []
    for h in holdings:
        name = str(h.get("name") or h.get("code") or "标的")
        open_px = h.get("open") if h.get("open") is not None else h.get("last")
        compare_items.append(
            f"{name} 昨收 {_fmt_px(h.get('prev_close'))} → 今开 {_fmt_px(open_px)}"
            f"（{_fmt_pct(h.get('open_vs_prev_pct'))}）"
        )

    empty = empty_placeholder()
    return [
        {"key": "conclusion", "title": "今日结论一句话", "body": conclusion},
        {
            "key": "add",
            "title": "该买/可加仓",
            "items": _action_items(add_rows, "add"),
            "empty_text": empty,
        },
        {
            "key": "sell",
            "title": "该卖/减仓",
            "items": _action_items(sell_rows, "sell"),
            "empty_text": empty,
        },
        {
            "key": "hold",
            "title": "继续持有",
            "items": _action_items(hold_rows, "hold"),
            "empty_text": empty,
        },
        {
            "key": "watch",
            "title": "今天重点关注",
            "items": watch,
            "empty_text": empty,
        },
        {
            "key": "compare",
            "title": "昨收 vs 今开 对比",
            "items": compare_items,
            "empty_text": empty,
        },
    ]


def format_premarket_text(
    facts: dict[str, Any],
    sections: list[dict[str, Any]] | None = None,
) -> str:
    """结构化分区 → 微信可读正文（无免责声明、无内部术语）。"""
    from .weixin_format import format_weixin_message

    secs = sections if sections is not None else build_premarket_sections(facts)
    day = facts.get("as_of") or ""
    prev = facts.get("previous_trading_day") or "—"
    title = f"盘前复盘 {day}"
    footer = f"上一交易日：{prev}"
    text = format_weixin_message(title=title, sections=secs, footer=footer)
    return _scrub_user_text(text, trim_edges=False)


def _persist(
    facts: dict[str, Any],
    text: str,
    *,
    path_tag: str,
    sections: list[dict[str, Any]] | None = None,
) -> dict[str, str]:
    day = str(facts.get("as_of") or _today())
    d = _premarket_dir()
    payload = {
        "as_of": day,
        "saved_at": _now_iso(),
        "owner": facts.get("owner"),
        "tenant_id": facts.get("tenant_id"),
        "text_path": path_tag,
        "text": text,
        "sections": sections or [],
        "facts": facts,
    }
    json_path = d / f"{day}.json"
    md_path = d / f"{day}.md"
    latest_md = d / "latest.md"
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    md_path.write_text(text if text.endswith("\n") else text + "\n", encoding="utf-8")
    latest_md.write_text(text if text.endswith("\n") else text + "\n", encoding="utf-8")
    return {"json": str(json_path), "md": str(md_path), "latest_md": str(latest_md)}


def _notify_owner_key(owner: str) -> str:
    """微信凭据目录名：站长用 LUCKYCAT_AUTH_USER，成员用其 owner/tenant id。"""
    tid = resolve_tenant_id(owner)
    if tid == tenant.OWNER:
        return primary_owner()
    return (owner or "").strip() or primary_owner()


def _push_weixin(
    text: str,
    *,
    owner: str,
    title: str,
    sections: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    from .notify import WeChatChannel, notify_blocked_for_guest, wechat_configured
    from .schema import DISCLAIMER
    from .weixin_format import format_weixin_message, split_weixin_message

    if is_guest(owner) or notify_blocked_for_guest() or tenant.is_guest(resolve_tenant_id(owner)):
        return {"ok": False, "skipped": True, "reason": "游客不推送"}
    if not wechat_configured():
        return {"ok": False, "skipped": True, "reason": "未配置微信推送"}
    body = text.replace(DISCLAIMER, "").strip()
    if sections and not body:
        body = format_weixin_message(title=title, sections=sections).strip()
    parts = split_weixin_message(body)
    own_key = _notify_owner_key(owner)
    results: list[dict[str, Any]] = []
    try:
        from .notify_settings import effective_wechat
        from .weixin_clawbot import send_alert_text

        prov = (effective_wechat().get("provider") or "").strip().lower()
        if prov in ("openclaw-weixin", "openclaw_weixin", "openclaw", "weixin"):
            for i, part in enumerate(parts):
                # 正文已含标题；勿再叠 title，避免无谓超长
                r = send_alert_text(part, title=None, owner=own_key)
                results.append(
                    {
                        "ok": bool(r.get("ok")),
                        "skipped": bool(r.get("skipped")),
                        "part": i + 1,
                        "chars": len(part),
                    }
                )
                if r.get("skipped") or not r.get("ok"):
                    return {
                        "ok": bool(r.get("ok")),
                        "skipped": bool(r.get("skipped")),
                        "reason": r.get("reason"),
                        "parts": len(parts),
                        "sent_parts": i,
                        "chars": [len(p) for p in parts],
                        "text_chars": len(body),
                        "channel": r.get("channel"),
                        "provider": r.get("provider"),
                        "results": results,
                    }
            return {
                "ok": True,
                "skipped": False,
                "parts": len(parts),
                "sent_parts": len(parts),
                "chars": [len(p) for p in parts],
                "text_chars": len(body),
                "channel": "wechat",
                "provider": "openclaw-weixin",
                "results": results,
            }
    except Exception:  # noqa: BLE001
        pass
    # 非 clawbot：整段一次（旧通道）
    return WeChatChannel().send_text(body, title=title)


def run_premarket_review(
    owner: str,
    *,
    as_of: str | None = None,
    force: bool = False,
    notify: bool = False,
    persist: bool = True,
) -> dict[str, Any]:
    """盘前复盘唯一业务入口（手动 / 对话 / 日后调度均调此函数）。

    参数：
    - owner: 用户名或 tenant id（必填）
    - as_of: 覆盖「今日」日期 YYYY-MM-DD
    - force: 非交易日也跑
    - notify: 是否另推微信（对话内已回正文时请 False，避免双发）
    - persist: 是否落盘到 internal/premarket/（不改持仓）

    返回：
    - text / assistant_text: 正文
    - data: 结构化事实与元数据（gate_change / focus / facts 摘要等）
    - capability_id / ok / skipped / reason
    """
    tid = resolve_tenant_id(owner)
    with tenant.use(tid):
        return _run_premarket_review_body(
            owner=owner,
            as_of=as_of,
            force=force,
            notify=notify,
            persist=persist,
        )


def _run_premarket_review_body(
    *,
    owner: str,
    as_of: str | None,
    force: bool,
    notify: bool,
    persist: bool,
) -> dict[str, Any]:
    day = as_of or _today()
    trading = is_trading_day(day)
    if not trading and not force:
        text = f"{day} 不是交易日，今天不做盘前复盘。"
        return {
            "ok": True,
            "capability_id": CAPABILITY_ID,
            "skipped": True,
            "reason": f"{day} 非交易日（加 force 可强跑）",
            "text": text,
            "assistant_text": text,
            "data": {
                "as_of": day,
                "is_trading_day": False,
                "owner": owner,
                "tenant_id": resolve_tenant_id(owner),
            },
        }

    facts = collect_premarket_facts(owner, as_of=day)
    sections = build_premarket_sections(facts)
    path_tag = "sections"
    text = format_premarket_text(facts, sections)
    paths_out: dict[str, str] = {}
    if persist:
        paths_out = _persist(facts, text, path_tag=path_tag, sections=sections)

    notify_out: dict[str, Any] | None = None
    if notify:
        if is_guest(owner) or tenant.is_guest(resolve_tenant_id(owner)):
            notify_out = {"ok": False, "skipped": True, "reason": "游客不推送"}
        else:
            title = f"盘前复盘 {day}"
            notify_out = _push_weixin(text, owner=owner, title=title, sections=sections)
    else:
        notify_out = {"ok": True, "skipped": True, "reason": "notify=false"}

    data = {
        "as_of": day,
        "previous_trading_day": facts.get("previous_trading_day"),
        "is_trading_day": trading,
        "forced": bool(force and not trading),
        "owner": owner,
        "tenant_id": facts.get("tenant_id"),
        "gate_change": facts.get("gate_change"),
        "focus": facts.get("focus"),
        "holdings": facts.get("holdings"),
        "prev_close": facts.get("prev_close"),
        "premarket": facts.get("premarket"),
        "sections": sections,
        "text_path": path_tag,
        "paths": paths_out,
        "notify": notify_out,
        "n_holdings": len(facts.get("holdings") or []),
        "suggested_default_time": SUGGESTED_DEFAULT_TIME,
    }
    return {
        "ok": True,
        "capability_id": CAPABILITY_ID,
        "skipped": False,
        "text": text,
        "assistant_text": text,
        "data": data,
        # 扁平兼容（旧测试/CLI 读顶栏字段）
        "as_of": day,
        "previous_trading_day": data["previous_trading_day"],
        "is_trading_day": trading,
        "forced": data["forced"],
        "owner": owner,
        "tenant_id": data["tenant_id"],
        "gate_change": data["gate_change"],
        "focus": data["focus"],
        "text_path": path_tag,
        "paths": paths_out,
        "notify": notify_out,
        "n_holdings": data["n_holdings"],
    }


def run_premarket_all(
    *,
    force: bool = False,
    notify: bool = False,
    persist: bool = True,
) -> dict[str, Any]:
    """站长 + 其他活跃用户各跑一遍（批量手动/运维用；非调度绑定）。"""
    from .accounts import active_tenant_ids
    from .follow_symbols import analysis_universe_codes

    was_strict = tenant.is_strict()
    tenant.set_strict(True)
    try:
        with tenant.use(tenant.OWNER):
            out = run_premarket_review(
                primary_owner(), force=force, notify=notify, persist=persist
            )
        members: list[dict[str, Any]] = []
        if not out.get("skipped"):
            for tenant_id in active_tenant_ids():
                if tenant_id == tenant.OWNER or tenant.is_guest(tenant_id):
                    continue
                try:
                    with tenant.use(tenant_id):
                        if not analysis_universe_codes():
                            members.append(
                                {"user": tenant_id, "skipped": True, "reason": "没有持仓或关注"}
                            )
                            continue
                        res = run_premarket_review(
                            tenant_id, force=force, notify=notify, persist=persist
                        )
                    members.append(
                        {
                            "user": tenant_id,
                            "ok": res.get("ok"),
                            "skipped": bool(res.get("skipped")),
                            "n_holdings": (res.get("data") or {}).get("n_holdings", res.get("n_holdings")),
                            "errors": res.get("errors") or [],
                        }
                    )
                except Exception as e:  # noqa: BLE001
                    members.append(
                        {
                            "user": tenant_id,
                            "ok": False,
                            "errors": [f"{type(e).__name__}: {str(e)[:200]}"],
                        }
                    )
    finally:
        tenant.set_strict(was_strict)
    out["members"] = members
    return out


_PREMARKET_ASK = re.compile(
    r"(盘前复盘|开盘前复盘|做一次盘前|来一?次盘前|盘前对比|盘前回顾)",
    re.I,
)


def looks_like_premarket_ask(query: str) -> bool:
    q = re.sub(r"\s+", "", (query or "").strip())
    return bool(q and _PREMARKET_ASK.search(q))


register_capability(
    CapabilitySpec(
        id=CAPABILITY_ID,
        title="盘前复盘",
        description="对比上一交易日收盘与本日盘前/开盘初；只读，不改持仓",
        entry="luckycat.premarket_review:run_premarket_review",
        readonly=True,
        params_schema={
            "owner": {"required": True, "type": "string", "desc": "用户名或 tenant id"},
            "as_of": {"required": False, "type": "string", "desc": "YYYY-MM-DD"},
            "force": {"required": False, "type": "bool", "default": False},
            "notify": {"required": False, "type": "bool", "default": False, "desc": "是否另推微信"},
            "persist": {"required": False, "type": "bool", "default": True, "desc": "是否落盘报告"},
        },
        triggers=("盘前复盘", "做一次盘前复盘", "开盘前复盘"),
    ),
    run_premarket_review,
)
