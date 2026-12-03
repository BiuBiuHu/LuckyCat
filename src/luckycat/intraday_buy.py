"""盘中买侧：规则筛选 →（命中后）LLM 复判 → alerts/微信。

与卖侧共用日 LLM 额度；红灯不推买侧；数字由代码算，模型不得改写。
"""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Any, Callable

from a_share_data.realtime import plain_code

from . import tenant
from .alerts import append_intraday_alert
from .board_view import _signal_for_position
from .intraday_watch import (
    WatchConfig,
    _f,
    _iso,
    _is_20cm,
    _llm_ready,
    _mark_fired,
    _push,
    _track_push,
    reference_levels,
)
from .notify import ACTION_RANK, public_base_url
from .schema import DISCLAIMER, FORBIDDEN
from .sizing import propose_sizing

BUY_ACTIONS = frozenset({"加仓", "买入"})
BUY_REVIEW_ACTIONS = frozenset({"加仓", "买入", "持有"})


def _env_float(name: str, default: float) -> float:
    import os

    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def _env_bool(name: str, default: bool) -> bool:
    import os

    raw = (os.environ.get(name) or "").strip().lower()
    if not raw:
        return default
    return raw not in ("0", "false", "off", "no", "disabled")


def buy_config_knobs() -> dict[str, Any]:
    from .watch_settings import get_effective

    def _num(key: str, fallback: float) -> float:
        try:
            return float(get_effective(key, fallback))
        except (TypeError, ValueError):
            return fallback

    def _bool(key: str, fallback: bool) -> bool:
        v = get_effective(key, fallback)
        return bool(v) if isinstance(v, bool) else _env_bool(
            "WATCH_LLM_BUY_ENABLED" if key == "llm_buy_enabled" else "WATCH_BUY_PUSH",
            fallback,
        )

    return {
        "no_chase_pct": _num("no_chase_pct", 10.0),
        "no_chase_pct_20cm": _num("no_chase_pct_20cm", 15.0),
        "open_max_weight_pct": _num("open_max_weight_pct", 5.0),
        "step_pct": _num("step_pct", 2.0),
        "llm_buy_enabled": _bool("llm_buy_enabled", True),
        "buy_push": _bool("buy_push", True),
    }


def _band_touch(last: float, low: float | None, high: float | None) -> bool:
    return low is not None and high is not None and low <= last <= high


def _no_chase(code: str, chg_pct: float | None, knobs: dict[str, Any]) -> bool:
    if chg_pct is None:
        return False
    thr = knobs["no_chase_pct_20cm"] if _is_20cm(code) else knobs["no_chase_pct"]
    return chg_pct >= thr


def _at_max_weight(weight_pct: float | None, max_weight_pct: float | None) -> bool:
    if weight_pct is None or max_weight_pct is None:
        return False
    return float(weight_pct) >= float(max_weight_pct)


def evaluate_add(
    pos: dict[str, Any],
    quote: dict[str, Any],
    card: dict[str, Any] | None,
    levels: dict[str, Any],
    *,
    weight_pct: float | None,
    knobs: dict[str, Any],
) -> dict[str, Any] | None:
    """持仓加仓：带内闭区间 + 卡意图/add_rules；过安全阀才返回候选触发。"""
    last = _f(quote.get("last"))
    if last is None:
        return None
    card = card or {}
    band_ok = _band_touch(last, levels.get("band_low"), levels.get("band_high"))
    if not band_ok:
        return None
    wants_add = card.get("action") == "加仓" or bool(card.get("add_rules"))
    if not wants_add:
        return None
    chg = _f(quote.get("chg_pct"))
    if _no_chase(str(pos.get("code")), chg, knobs):
        return {
            "blocked": "no_chase",
            "rule": "add_band_touch",
            "text": f"现价落在价位带内，但当日涨幅 {chg:+.2f}% 过大不追",
        }
    if _at_max_weight(weight_pct, pos.get("max_weight_pct")):
        return {
            "blocked": "at_max_weight",
            "rule": "add_band_touch",
            "text": f"已达/超过 max_weight {pos.get('max_weight_pct')}%，不加仓",
        }
    low, high = levels.get("band_low"), levels.get("band_high")
    return {
        "rule": "add_band_touch",
        "level": "medium",
        "action": "加仓",
        "text": f"现价 {last:g} 落在价位带 {low:g}–{high:g}（闭区间）",
        "blocked": None,
    }


def evaluate_open(
    code: str,
    quote: dict[str, Any],
    card: dict[str, Any] | None,
    levels: dict[str, Any],
    *,
    knobs: dict[str, Any],
) -> dict[str, Any] | None:
    """关注未持仓可开仓：须有有效日更卡价位带；无卡/无效 band → 不触发。"""
    last = _f(quote.get("last"))
    if last is None:
        return None
    if not card:
        return None
    if levels.get("band_low") is None or levels.get("band_high") is None:
        return None
    if not _band_touch(last, levels.get("band_low"), levels.get("band_high")):
        return None
    chg = _f(quote.get("chg_pct"))
    if _no_chase(code, chg, knobs):
        return {
            "blocked": "no_chase",
            "rule": "open_band_touch",
            "text": f"现价落在价位带内，但当日涨幅 {chg:+.2f}% 过大不开仓",
        }
    low, high = levels.get("band_low"), levels.get("band_high")
    return {
        "rule": "open_band_touch",
        "level": "medium",
        "action": "买入",
        "text": f"现价 {last:g} 落在价位带 {low:g}–{high:g}，关注可开仓",
        "blocked": None,
    }


def llm_buy_review(ctx: dict[str, Any], cfg: WatchConfig) -> dict[str, Any]:
    from .llm_client import chat_json, load_prompt

    return chat_json(
        system=load_prompt("intraday-buy-review"),
        user=json.dumps(ctx, ensure_ascii=False),
        model=cfg.llm_model or None,
        timeout=cfg.llm_timeout_sec,
        reasoning_effort=cfg.llm_reasoning_effort or None,
    )


def normalize_buy_review(
    raw: Any, *, allowed: set[str], gate_red: bool
) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    action = str(raw.get("action") or "").strip()
    if action not in BUY_REVIEW_ACTIONS:
        return None
    if action not in allowed and action != "持有":
        return None
    # 不得升级：allowed 里只有加仓时不可变买入
    if action in BUY_ACTIONS and action not in allowed:
        return None
    if gate_red:
        action = "持有"
    reason = " ".join(str(raw.get("reason") or "").split())[:160]
    if any(w in reason for w in FORBIDDEN):
        reason = ""
    confidence = raw.get("confidence")
    veto = bool(raw.get("veto")) or action == "持有"
    return {
        "action": action,
        "confidence": confidence if confidence in ("低", "中", "高") else "低",
        "reason": reason,
        "veto": veto,
        "floored": gate_red,
    }


def _buy_context(
    c: dict[str, Any],
    *,
    gate: str | None,
    sector_notes: list[str],
    totals: dict[str, Any],
    now: datetime,
) -> dict[str, Any]:
    card = c.get("card") or {}
    pos = c.get("pos") or {}
    q = c["quote"]
    levels = c["levels"]
    intent = c["rule_action"]
    allowed = [intent, "持有"] if intent in BUY_ACTIONS else ["持有"]
    return {
        "side": "buy",
        "now": _iso(now),
        "code": c["code"],
        "name": c["name"],
        "intent": intent,
        "in_portfolio": bool(c.get("in_portfolio")),
        "position": {
            "shares": pos.get("shares") or 0,
            "cost": pos.get("cost"),
            "weight_pct": c.get("weight_pct"),
            "max_weight_pct": pos.get("max_weight_pct"),
            "pnl_pct_vs_cost": c.get("pnl_pct"),
        },
        "quote": {
            k: q.get(k)
            for k in (
                "last",
                "prev_close",
                "chg_pct",
                "volume_ratio",
                "limit_up",
                "limit_down",
                "quote_time",
                "source",
            )
        },
        "levels": {
            "price_band": {"low": levels.get("band_low"), "high": levels.get("band_high")},
            "stop_loss": levels.get("stop_loss"),
        },
        "triggers": [
            {
                "rule": c["rule"]["rule"],
                "level": c["rule"]["level"],
                "rule_action": c["rule"]["action"],
                "text": c["rule"]["text"],
            }
        ],
        "sizing_proposed": c.get("sizing"),
        "daily_card": {
            "as_of": card.get("as_of"),
            "action": card.get("action"),
            "confidence": card.get("confidence"),
            "one_liner": card.get("one_liner"),
            "add_rules": (card.get("add_rules") or [])[:3],
        },
        "liquidity_gate": gate or "数据不足",
        "sector_notes": sector_notes,
        "totals": totals,
        "allowed_actions": allowed,
        "disclaimer": DISCLAIMER,
    }


def format_intraday_buy_push_message(item: dict[str, Any]) -> tuple[str, str]:
    code = item.get("code")
    name = item.get("name") or code
    action = item.get("action")
    label = "可开仓" if action == "买入" else "加仓"
    chg = _f(item.get("chg_pct"))
    last = item.get("last")
    price = f"{last}" if last is not None else "—"
    if chg is not None:
        price += f"（当日 {chg:+.2f}%）"
    band = item.get("price_band") or {}
    sizing = item.get("sizing") or {}
    sizing_text = sizing.get("text") if isinstance(sizing, dict) else sizing
    judged = "模型复判" if item.get("judged_by") == "llm" else "规则判断"
    if item.get("judge_note"):
        judged += f"（{item['judge_note']}）"
    if item.get("model_unchecked"):
        judged += "；未经模型复核"
    base = public_base_url()
    lines = [
        f"标的：{name}（{code}）",
        f"建议：{action}" + ("（可开仓）" if action == "买入" else ""),
        f"现价：{price}",
        f"价位带：{band.get('low', '—')}–{band.get('high', '—')}",
        f"仓位：{sizing_text or '—'}",
        f"触发：{'；'.join(item.get('triggers') or [])}",
        f"判断：{judged}",
        f"理由：{item.get('reason') or '—'}",
        f"门控：{item.get('liquidity_gate') or '—'}",
        f"时间：{str(item.get('at') or '').replace('T', ' ')[:19]}",
        f"详情：{base}/?view=watch" if base else "详情：盯盘页",
        "提示：研究信号，非投资建议；不自动下单。",
        DISCLAIMER,
    ]
    if item.get("is_etf"):
        lines.insert(-1, "提示：ETF 通常无涨跌停；T+0/T+1 以品种规则为准。")
    else:
        lines.insert(-1, "提示：A 股股票通常 T+1。")
    return f"LuckyCat · 盘中{label}提醒 · {name}", "\n".join(lines)


def _scan_buy_candidates(
    *,
    positions: list[dict[str, Any]],
    follow_codes: list[str],
    signals: dict[str, Any],
    quotes: dict[str, Any],
    usable: Callable[[str], dict[str, Any] | None],
    state: dict[str, Any],
    cfg: WatchConfig,
    totals: dict[str, Any],
    knobs: dict[str, Any],
    today: str,
    now: datetime,
) -> tuple[list[dict[str, Any]], int]:
    held = {str(p["code"]) for p in positions if p.get("code")}
    candidates: list[dict[str, Any]] = []
    blocked_notes = 0
    total_assets = float((totals or {}).get("total_assets") or 0) or None

    for pos in positions:
        code = str(pos["code"])
        q = usable(code)
        if not q:
            continue
        card = _signal_for_position(pos, signals)
        levels = reference_levels(pos, card, cfg)
        last = _f(q.get("last"))
        shares = float(pos.get("shares") or 0)
        mv = (last * shares) if last is not None else None
        weight = (
            round(mv / total_assets * 100, 2)
            if mv is not None and total_assets and total_assets > 0
            else None
        )
        cost = _f(pos.get("cost"))
        pnl = round((last / cost - 1) * 100, 2) if cost and last else None
        trig = evaluate_add(
            pos, q, card, levels, weight_pct=weight, knobs=knobs
        )
        if not trig:
            continue
        if trig.get("blocked"):
            if _mark_fired(state, code, {"rule": f"block:{trig['blocked']}", "level": "info"}, now):
                blocked_notes += 1
                append_intraday_alert(
                    today,
                    {
                        "id": f"{today}:{code}:block:{trig['blocked']}",
                        "kind": "buy_block",
                        "at": _iso(now),
                        "code": code,
                        "name": pos.get("name") or code,
                        "action": None,
                        "level": "info",
                        "text": trig["text"],
                        "judged_by": "rule",
                        "push": None,
                    },
                )
            continue
        if not _mark_fired(state, code, trig, now):
            continue
        prev = state["judged"].get(f"buy:{code}") or state["judged"].get(code) or {}
        sizing = propose_sizing(
            action="加仓",
            current_weight_pct=weight,
            max_weight_pct=_f(pos.get("max_weight_pct")),
            step_pct=knobs["step_pct"],
            open_max_pct=knobs["open_max_weight_pct"],
        )
        candidates.append(
            {
                "side": "buy",
                "in_portfolio": True,
                "pos": pos,
                "code": code,
                "name": pos.get("name") or q.get("name") or code,
                "quote": q,
                "card": card,
                "levels": levels,
                "rule": trig,
                "rule_ids": {trig["rule"]},
                "rule_action": "加仓",
                "hard": False,
                "weight_pct": weight,
                "pnl_pct": pnl,
                "sizing": sizing,
                "prev": prev,
                "review": None,
                "note": "",
                "model_unchecked": False,
            }
        )

    for code in follow_codes:
        code = str(code)
        if code in held:
            continue
        q = usable(code)
        if not q:
            continue
        fake = {"code": code, "name": (q or {}).get("name") or code}
        card = _signal_for_position(fake, signals)
        levels = reference_levels(fake, card, cfg)
        trig = evaluate_open(code, q, card, levels, knobs=knobs)
        if not trig:
            continue
        if trig.get("blocked"):
            if _mark_fired(state, code, {"rule": f"block:{trig['blocked']}", "level": "info"}, now):
                blocked_notes += 1
            continue
        if not _mark_fired(state, code, trig, now):
            continue
        prev = state["judged"].get(f"buy:{code}") or {}
        sizing = propose_sizing(
            action="买入",
            current_weight_pct=0.0,
            max_weight_pct=None,
            step_pct=knobs["step_pct"],
            open_max_pct=knobs["open_max_weight_pct"],
        )
        candidates.append(
            {
                "side": "buy",
                "in_portfolio": False,
                "pos": {"code": code, "shares": 0, "cost": None, "max_weight_pct": None},
                "code": code,
                "name": (card or {}).get("name") or q.get("name") or code,
                "quote": q,
                "card": card,
                "levels": levels,
                "rule": trig,
                "rule_ids": {trig["rule"]},
                "rule_action": "买入",
                "hard": False,
                "weight_pct": 0.0,
                "pnl_pct": None,
                "sizing": sizing,
                "prev": prev,
                "review": None,
                "note": "",
                "model_unchecked": False,
            }
        )
    return candidates, blocked_notes


def review_buy_candidates(
    candidates: list[dict[str, Any]],
    state: dict[str, Any],
    cfg: WatchConfig,
    *,
    use_llm: bool,
    reviewer: Callable[[dict[str, Any], WatchConfig], dict[str, Any]],
    gate: str | None,
    sector_notes: dict[str, list[str]],
    totals: dict[str, Any],
    knobs: dict[str, Any],
    now: datetime,
    errors: list[str],
) -> int:
    if not candidates:
        return 0
    buy_llm = bool(knobs.get("llm_buy_enabled", True)) and use_llm
    ready = False
    if buy_llm:
        try:
            ready = _llm_ready()
        except Exception:  # noqa: BLE001
            ready = False
    to_call: list[dict[str, Any]] = []
    for c in candidates:
        if not buy_llm:
            c["note"] = "未启用买侧模型复判，按规则"
            c["model_unchecked"] = True
        elif not ready:
            c["note"] = "模型未配置，按规则"
            c["model_unchecked"] = True
        elif state["llm_calls_today"] + len(to_call) >= cfg.llm_daily_max:
            c["note"] = f"模型日调用已达上限 {cfg.llm_daily_max}，按规则"
            c["model_unchecked"] = True
        else:
            to_call.append(c)
    if not to_call:
        return 0

    state["llm_calls_today"] += len(to_call)
    from .intraday_watch import save_state

    save_state(state)

    gate_red = gate == "红"

    def one(c: dict[str, Any]) -> dict[str, Any]:
        return reviewer(
            _buy_context(
                c,
                gate=gate,
                sector_notes=sector_notes.get(c["code"], []),
                totals=totals,
                now=now,
            ),
            cfg,
        )

    with ThreadPoolExecutor(max_workers=min(4, len(to_call))) as pool:
        run_one = tenant.bind(one)
        futures = [(c, pool.submit(run_one, c)) for c in to_call]
        for c, fut in futures:
            allowed = {c["rule_action"], "持有"}
            try:
                c["review"] = normalize_buy_review(
                    fut.result(), allowed=allowed, gate_red=gate_red
                )
                if c["review"] is None:
                    c["note"] = "模型输出不合规，按规则"
                    c["model_unchecked"] = True
            except Exception as e:  # noqa: BLE001
                c["note"] = f"模型复判失败（{type(e).__name__}），按规则"
                c["model_unchecked"] = True
                errors.append(f"买侧模型复判 {c['code']}: {type(e).__name__}")
    return len(to_call)


def settle_buy(
    c: dict[str, Any],
    state: dict[str, Any],
    cfg: WatchConfig,
    *,
    today: str,
    now: datetime,
    gate: str | None,
    notify: bool,
    knobs: dict[str, Any],
    alerts_written: list[dict[str, Any]],
    pushes: list[dict[str, Any]],
) -> None:
    code, name, q, levels = c["code"], c["name"], c["quote"], c["levels"]
    review, note = c.get("review"), c.get("note") or ""
    prev_action = c["prev"].get("action")
    gate_red = gate == "红"

    if review:
        final, judged_by, reason = review["action"], "llm", review["reason"]
    elif cfg.push_without_llm or c.get("model_unchecked"):
        final, judged_by, reason = c["rule_action"], "rule", ""
        if c.get("model_unchecked") and "未经模型复核" not in note:
            note = (note + "；" if note else "") + "未经模型复核"
    else:
        final, judged_by, reason = "持有", "rule", ""
        note = (note + "；" if note else "") + "买侧需模型确认，本次不推送"

    if gate_red and final in BUY_ACTIONS:
        final = "持有"
        note = (note + "；" if note else "") + "红灯暂缓买侧"

    key_judged = f"buy:{code}"
    state["judged"][key_judged] = {
        "action": final,
        "rules": sorted(set(c["prev"].get("rules") or []) | c["rule_ids"]),
        "by": judged_by,
        "at": _iso(now),
    }

    band = {"low": levels.get("band_low"), "high": levels.get("band_high")}
    trigger_texts = [c["rule"]["text"]]
    common = {
        "at": _iso(now),
        "code": code,
        "name": name,
        "scope": "buy",
        "level": "medium",
        "rules": sorted(c["rule_ids"]),
        "triggers": trigger_texts,
        "last": q.get("last"),
        "chg_pct": q.get("chg_pct"),
        "trigger_price": q.get("last"),
        "trigger_rule": c["rule"]["rule"],
        "stop_loss": levels.get("stop_loss"),
        "price_band": band,
        "sizing": c.get("sizing"),
        "invalidation": [
            f"现价离开价位带 {band.get('low')}–{band.get('high')}",
            "门控转红则暂缓",
        ],
        "judged_by": judged_by,
        "judge_note": note or None,
        "model_unchecked": bool(c.get("model_unchecked")),
        "reason": reason or trigger_texts[0],
        "confidence": (review or {}).get("confidence"),
        "liquidity_gate": gate,
        "badge": (
            "暂缓开仓"
            if gate_red and c["rule_action"] == "买入"
            else "暂缓加仓"
            if gate_red and c["rule_action"] == "加仓"
            else "可开仓"
            if final == "买入"
            else None
        ),
        "in_portfolio": c.get("in_portfolio"),
        "quote_time": q.get("quote_time"),
        "disclaimer": DISCLAIMER,
    }

    is_upgrade = final in BUY_ACTIONS and (
        prev_action not in BUY_ACTIONS
        or ACTION_RANK.get(final, 0) > ACTION_RANK.get(prev_action or "", 0)
    )
    if not is_upgrade:
        append_intraday_alert(
            today,
            {
                **common,
                "id": f"{today}:{code}:buy_review:{'+'.join(sorted(c['rule_ids']))}",
                "kind": "buy_review",
                "action": final,
                "text": f"{name}（{code}）盘中买侧复判：{final}，不推送",
                "push": None,
                "push_eligible": False,
            },
        )
        return

    key = f"{today}:{code}:{final}"
    push_eligible = (
        bool(knobs.get("buy_push", True))
        and notify
        and not gate_red
        and final in BUY_ACTIONS
    )
    item = {
        **common,
        "id": key,
        "dedupe_key": key,
        "kind": "buy" if final == "买入" else "add",
        "action": final,
        "from": prev_action or levels.get("card_action"),
        "is_etf": plain_code(code).startswith(("15", "16", "51", "56", "58")),
        "text": f"{name}（{code}）盘中{final}：{trigger_texts[0]}",
        "push_eligible": push_eligible,
    }
    if push_eligible:
        from .notify import WeChatChannel, load_dedupe, save_dedupe

        dedupe = load_dedupe()
        if key in dedupe:
            item["push"] = {"ok": False, "skipped": True, "reason": "同日已推送"}
        else:
            title, text = format_intraday_buy_push_message(item)
            ch = WeChatChannel()
            if not ch.configured():
                item["push"] = {"ok": False, "skipped": True, "reason": "未配置微信"}
            else:
                result = ch.send_text(text, title=title)
                item["push"] = {
                    "ok": bool(result.get("ok")),
                    "provider": result.get("provider"),
                    "skipped": result.get("skipped"),
                    "error": result.get("error"),
                    "at": _iso(now),
                }
                if result.get("ok"):
                    dedupe.add(key)
                    save_dedupe(dedupe)
                _track_push(state, item, cfg, pushes)
    else:
        item["push"] = {"ok": False, "skipped": True, "reason": "买侧不推送或红灯"}

    append_intraday_alert(today, item)
    state["alerts_today"] += 1
    alerts_written.append(
        {
            "dedupe_key": key,
            "action": final,
            "judged_by": judged_by,
            "kind": item["kind"],
        }
    )


def run_buy_side(
    *,
    positions: list[dict[str, Any]],
    follow_codes: list[str],
    signals: dict[str, Any],
    quotes: dict[str, Any],
    usable: Callable[[str], dict[str, Any] | None],
    state: dict[str, Any],
    cfg: WatchConfig,
    totals: dict[str, Any],
    gate: str | None,
    sector_notes: dict[str, list[str]],
    use_llm: bool,
    notify: bool,
    today: str,
    now: datetime,
    errors: list[str],
    reviewer: Callable[[dict[str, Any], WatchConfig], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    knobs = buy_config_knobs()
    candidates, blocked = _scan_buy_candidates(
        positions=positions,
        follow_codes=follow_codes,
        signals=signals,
        quotes=quotes,
        usable=usable,
        state=state,
        cfg=cfg,
        totals=totals,
        knobs=knobs,
        today=today,
        now=now,
    )
    llm_buy_calls = review_buy_candidates(
        candidates,
        state,
        cfg,
        use_llm=use_llm,
        reviewer=reviewer or llm_buy_review,
        gate=gate,
        sector_notes=sector_notes,
        totals=totals,
        knobs=knobs,
        now=now,
        errors=errors,
    )
    alerts_written: list[dict[str, Any]] = []
    pushes: list[dict[str, Any]] = []
    for c in candidates:
        settle_buy(
            c,
            state,
            cfg,
            today=today,
            now=now,
            gate=gate,
            notify=notify,
            knobs=knobs,
            alerts_written=alerts_written,
            pushes=pushes,
        )
    return {
        "candidates": len(candidates),
        "blocked_notes": blocked,
        "llm_buy_calls": llm_buy_calls,
        "alerts": alerts_written,
        "pushes": pushes,
    }
