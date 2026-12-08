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
        today_gate_note = f"门控抓取异常：{e}"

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
            "hint": {"sell": "该卖/减仓", "add": "可加", "hold": "持有"}.get(bucket, "持有"),
            "bucket": bucket,
            "gate_suppressed_add": bool(action in ("加仓", "买入") and today_gate == "红"),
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
            "rule": "红灯压加仓不压卖出",
        },
        "cash_cny": portfolio.get("cash_cny"),
    }


def _facts_for_prompt(facts: dict[str, Any]) -> str:
    """把结构化事实压成模型可读、不可改数字的文本。"""
    lines: list[str] = [
        f"日期(北京)：{facts.get('as_of')}；上一交易日：{facts.get('previous_trading_day')}",
        f"门控：昨收「{facts.get('gate_change', {}).get('from') or '无'}」→ 今开「{facts.get('gate_change', {}).get('to') or '无'}」"
        f"（变化={facts.get('gate_change', {}).get('changed')}）",
    ]
    pre = facts.get("premarket") or {}
    if pre.get("gate_note"):
        lines.append(f"今开门控说明：{pre.get('gate_note')}")
    if pre.get("overnight_evidence"):
        lines.append("隔夜/流动性证据：")
        for t in pre["overnight_evidence"]:
            lines.append(f"- {t}")
    else:
        lines.append("隔夜/流动性证据：无可用条目（勿编造）。")

    prev = facts.get("prev_close") or {}
    events = prev.get("intraday_events") or []
    if events:
        lines.append(f"上一交易日盯盘事件（{len(events)} 条，最多列 8）：")
        for ev in events[:8]:
            lines.append(
                f"- {ev.get('at') or ''} {ev.get('name') or ''} {ev.get('code') or ''} "
                f"{ev.get('kind') or ''}: {ev.get('text') or ''}"
            )
    else:
        lines.append("上一交易日盯盘事件：无记录。")

    lines.append("持仓对比（代码拉取的数字，禁止改写）：")
    for r in facts.get("holdings") or []:
        lines.append(
            f"- {r.get('name')} {r.get('code')} 昨收={r.get('prev_close')} 今开={r.get('open')} "
            f"最新={r.get('last')} 涨跌%={r.get('chg_pct')} 开盘相对昨收%={r.get('open_vs_prev_pct')} "
            f"昨信号={r.get('y_action') or '无'} → 今日提示={r.get('hint')}"
            + ("（红灯已压加仓）" if r.get("gate_suppressed_add") else "")
        )
    if not (facts.get("holdings") or []):
        lines.append("- （无持仓）")

    focus = facts.get("focus") or {}
    lines.append(
        f"关注点汇总：该卖/减仓={focus.get('sell') or []}；可加={focus.get('add') or []}；"
        f"持有={focus.get('hold') or []}；规则={focus.get('rule')}"
    )
    return "\n".join(lines)


def _fallback_text(facts: dict[str, Any]) -> str:
    """模型不可用时的纯事实摘要（仍不含免责声明）。"""
    gc = facts.get("gate_change") or {}
    lines = [
        f"盘前复盘 {facts.get('as_of')}（对比 {facts.get('previous_trading_day')}）",
        f"门控：{gc.get('from') or '—'} → {gc.get('to') or '—'}",
    ]
    for r in facts.get("holdings") or []:
        lines.append(
            f"- {r.get('name')} {r.get('code')}：开{r.get('open')}/昨收{r.get('prev_close')} "
            f"涨跌{r.get('chg_pct')}% · {r.get('hint')}"
        )
    focus = facts.get("focus") or {}
    if focus.get("sell"):
        lines.append("关注卖/减：" + "、".join(focus["sell"]))
    if focus.get("add"):
        lines.append("可加（非红灯）：" + "、".join(focus["add"]))
    return "\n".join(lines)


def _flash_body(facts: dict[str, Any]) -> tuple[str, str]:
    """deepseek-flash 生成简洁正文；失败回退事实摘要。返回 (text, path)。"""
    try:
        from .llm_client import chat_text, llm_ready
        from .llm_roles import model_name, resolve

        if not llm_ready():
            return _fallback_text(facts), "facts_fallback_no_llm"
        spec = resolve("outer", "interactive")
        system = (
            "你是招财猫盘前复盘助手。只根据「事实」写简洁中文正文（约 300–500 字）；"
            "必须点名持仓变化与门控变化；给出今日关注点（该卖/可加/持有）；"
            "红灯压加仓不压卖出；禁止编造价格、成交、新闻或信号；"
            "不要写免责声明；不要推荐具体下单指令以外的空话。"
        )
        user = (
            "请写盘前复盘正文。\n\n【事实】\n"
            + _facts_for_prompt(facts)
            + "\n\n输出结构建议：①一句话总览 ②门控变化 ③持仓要点 ④今日关注与行动提示。"
        )
        text = chat_text(
            system=system,
            user=user,
            model=model_name(spec),
            temperature=0.2,
            timeout=min(45.0, spec.timeout_s + 20),
        )
        body = (text or "").strip()
        if not body:
            return _fallback_text(facts), "facts_fallback_empty"
        # 去掉可能夹带的免责声明
        from .schema import DISCLAIMER

        if DISCLAIMER in body:
            body = body.replace(DISCLAIMER, "").strip()
        return body, "flash"
    except Exception:  # noqa: BLE001
        return _fallback_text(facts), "facts_fallback_error"


def _persist(facts: dict[str, Any], text: str, *, path_tag: str) -> dict[str, str]:
    day = str(facts.get("as_of") or _today())
    d = _premarket_dir()
    payload = {
        "as_of": day,
        "saved_at": _now_iso(),
        "owner": facts.get("owner"),
        "tenant_id": facts.get("tenant_id"),
        "text_path": path_tag,
        "text": text,
        "facts": facts,
    }
    json_path = d / f"{day}.json"
    md_path = d / f"{day}.md"
    latest_md = d / "latest.md"
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    md = f"# 盘前复盘 {day}\n\n{text}\n"
    md_path.write_text(md, encoding="utf-8")
    latest_md.write_text(md, encoding="utf-8")
    return {"json": str(json_path), "md": str(md_path), "latest_md": str(latest_md)}


def _notify_owner_key(owner: str) -> str:
    """微信凭据目录名：站长用 LUCKYCAT_AUTH_USER，成员用其 owner/tenant id。"""
    tid = resolve_tenant_id(owner)
    if tid == tenant.OWNER:
        return primary_owner()
    return (owner or "").strip() or primary_owner()


def _push_weixin(text: str, *, owner: str, title: str) -> dict[str, Any]:
    from .notify import WeChatChannel, notify_blocked_for_guest, wechat_configured
    from .schema import DISCLAIMER

    if is_guest(owner) or notify_blocked_for_guest() or tenant.is_guest(resolve_tenant_id(owner)):
        return {"ok": False, "skipped": True, "reason": "游客不推送"}
    if not wechat_configured():
        return {"ok": False, "skipped": True, "reason": "未配置微信推送"}
    body = text.replace(DISCLAIMER, "").strip()
    own_key = _notify_owner_key(owner)
    try:
        from .notify_settings import effective_wechat
        from .weixin_clawbot import send_alert_text

        prov = (effective_wechat().get("provider") or "").strip().lower()
        if prov in ("openclaw-weixin", "openclaw_weixin", "openclaw", "weixin"):
            return send_alert_text(body, title=title, owner=own_key)
    except Exception:  # noqa: BLE001
        pass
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
    text, path_tag = _flash_body(facts)
    paths_out: dict[str, str] = {}
    if persist:
        paths_out = _persist(facts, text, path_tag=path_tag)

    notify_out: dict[str, Any] | None = None
    if notify:
        if is_guest(owner) or tenant.is_guest(resolve_tenant_id(owner)):
            notify_out = {"ok": False, "skipped": True, "reason": "游客不推送"}
        else:
            title = f"盘前复盘 {day}"
            notify_out = _push_weixin(text, owner=owner, title=title)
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
