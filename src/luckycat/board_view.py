"""行动看板 / 信号卡视图：供 Web 台与 CLI 共用。"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from . import paths
from .schema import DISCLAIMER

TZ = timezone(timedelta(hours=8))


def _today() -> str:
    return datetime.now(TZ).strftime("%Y-%m-%d")


def _list_board_dates_files() -> list[str]:
    if not paths.PORTFOLIO_BOARDS.exists():
        return []
    return sorted(
        p.stem for p in paths.PORTFOLIO_BOARDS.glob("*.md") if p.stem[:4].isdigit()
    )


def list_board_dates() -> list[str]:
    from .db import repos as db_repos
    from .db.safe import db_read

    db_dates = db_read(lambda s: db_repos.list_digest_as_ofs(s), default=None)
    file_dates = _list_board_dates_files()
    if db_dates:
        return sorted(set(db_dates) | set(file_dates))
    return file_dates


def list_signal_files(as_of: str | None = None) -> list[Path]:
    if not paths.SIGNALS.exists():
        return []
    out: list[Path] = []
    for d in paths.SIGNALS.iterdir():
        if not d.is_dir():
            continue
        if as_of:
            p = d / f"{as_of}.json"
            if p.exists():
                out.append(p)
        else:
            files = sorted(d.glob("*.json"))
            if files:
                out.append(files[-1])
    return out


def latest_as_of() -> str:
    from .db import repos as db_repos
    from .db.safe import db_read

    db_latest = db_read(lambda s: db_repos.latest_signal_as_of(s), default=None)
    dates = list_board_dates()
    candidates = [x for x in (db_latest, dates[-1] if dates else None) if x]
    if candidates:
        return max(candidates)
    newest: str | None = None
    for p in list_signal_files():
        if newest is None or p.stem > newest:
            newest = p.stem
    return newest or _today()


def _load_signals_files(as_of: str) -> dict[str, Any]:
    cards: dict[str, Any] = {}
    for p in list_signal_files(as_of):
        try:
            card = json.loads(p.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        code = card.get("code") or p.parent.name.replace("_", ".")
        cards[code] = card
    return {"as_of": as_of, "signals": cards}


def load_signals(as_of: str | None = None) -> dict[str, Any]:
    from .db import repos as db_repos
    from .db.safe import db_read

    as_of = as_of or latest_as_of()
    packed = db_read(lambda s: db_repos.load_signals_as_of(s, as_of), default=None)
    if packed is not None and packed.get("signals"):
        return packed
    return _load_signals_files(as_of)


def _bucket_action(action: str | None, gate: str | None) -> str:
    if action in ("卖出", "减仓"):
        return "sell"
    if action == "加仓":
        if gate == "红":
            return "hold"  # 红灯压加仓
        return "add"
    return "hold"


def build_action_board(
    signals: dict[str, Any],
    *,
    as_of: str,
    gate: str | None = None,
    gate_note: str | None = None,
    mode: str = "dry_run",
    intent: str = "portfolio_review",
    audits: dict[str, Any] | None = None,
    changes: list[str] | None = None,
) -> dict[str, Any]:
    gate = gate or "数据不足"
    sell: list[dict[str, Any]] = []
    add: list[dict[str, Any]] = []
    hold: list[dict[str, Any]] = []

    for code, card in signals.items():
        g = card.get("liquidity_gate") or gate
        ctx = card.get("position_context") or {}
        evidence0 = ""
        if card.get("evidence"):
            evidence0 = (card["evidence"][0] or {}).get("text") or ""
        from .sizing import coerce_sizing

        row = {
            "code": code,
            "name": card.get("name") or code,
            "action": card.get("action"),
            "confidence": card.get("confidence"),
            "depth": card.get("depth"),
            "generated_at": card.get("generated_at"),
            "pnl_pct": ctx.get("pnl_pct"),
            "max_weight_pct": ctx.get("max_weight_pct"),
            "reason": evidence0[:80],
            "trigger": "；".join(
                (card.get("exit_rules") or card.get("add_rules") or ["—"])[:1]
            ),
            "liquidity_gate": g,
            "sizing": coerce_sizing(card.get("sizing")),
            "source": "daily_board",
            "badge": "可开仓"
            if card.get("action") == "买入" and not ctx.get("shares")
            else None,
        }
        bucket = _bucket_action(card.get("action"), g)
        if bucket == "sell":
            sell.append(row)
        elif bucket == "add":
            add.append(row)
        else:
            hold.append(row)

    board_path = paths.PORTFOLIO_BOARDS / f"{as_of}.md"
    return {
        "as_of": as_of,
        "liquidity_gate": gate,
        "gate_note": gate_note,
        "mode": mode,
        "intent": intent,
        "disclaimer": DISCLAIMER,
        "sell": sell,
        "add": add,
        "hold": hold,
        "audits": audits or {},
        "changes": changes or [],
        "board_path": str(board_path) if board_path.exists() else None,
        "board_md": board_path.read_text(encoding="utf-8") if board_path.exists() else None,
        "counts": {
            "sell": len(sell),
            "add": len(add),
            "hold": len(hold),
            "signals": len(signals),
        },
    }


def action_board_snapshot(as_of: str | None = None) -> dict[str, Any]:
    packed = load_signals(as_of)
    signals = packed["signals"]
    as_of = packed["as_of"]
    gate = "数据不足"
    for card in signals.values():
        if card.get("liquidity_gate"):
            gate = card["liquidity_gate"]
            break
    # day-over-day changes from adjacent signal dates
    changes = diff_actions(as_of)
    return build_action_board(
        signals,
        as_of=as_of,
        gate=gate,
        changes=changes,
    )


def _row_index(board: dict[str, Any]) -> dict[str, tuple[str, dict[str, Any]]]:
    idx: dict[str, tuple[str, dict[str, Any]]] = {}
    for bucket in ("sell", "add", "hold"):
        for row in board.get(bucket) or []:
            if isinstance(row, dict) and row.get("code"):
                idx[str(row["code"])] = (bucket, row)
    return idx


def _move_row(board: dict[str, Any], code: str, from_bucket: str, to_bucket: str, row: dict[str, Any]) -> None:
    src = [r for r in (board.get(from_bucket) or []) if str(r.get("code")) != code]
    board[from_bucket] = src
    dst = list(board.get(to_bucket) or [])
    dst = [r for r in dst if str(r.get("code")) != code]
    dst.insert(0, row)
    board[to_bucket] = dst


def apply_intraday_overlay(
    board: dict[str, Any],
    *,
    as_of: str | None = None,
) -> dict[str, Any]:
    """把今日盘中卖/买升级合并进日更板骨架（不改 signals 存档）。"""
    from .alerts import load_intraday_alerts
    from .notify import ACTION_RANK, SELL_ACTIONS
    from .sizing import coerce_sizing

    day = as_of or _today()
    alerts = load_intraday_alerts(day)
    actionable = [
        a
        for a in alerts
        if isinstance(a, dict)
        and a.get("kind") in ("sell", "buy", "add")
        and a.get("action") in ("卖出", "减仓", "加仓", "买入")
        and a.get("code")
    ]
    # 同码取最新
    latest: dict[str, dict[str, Any]] = {}
    for a in actionable:
        code = str(a["code"])
        prev = latest.get(code)
        if not prev or str(a.get("at") or "") >= str(prev.get("at") or ""):
            latest[code] = a

    upgraded = 0
    inserted = 0
    idx = _row_index(board)
    held_actions_sell = SELL_ACTIONS

    for code, alert in latest.items():
        action = str(alert.get("action"))
        overlay_fields = {
            "overlay": True,
            "source": "intraday_llm"
            if alert.get("judged_by") == "llm"
            else "intraday_rule",
            "trigger_price": alert.get("trigger_price") or alert.get("last"),
            "trigger_rule": alert.get("trigger_rule")
            or ((alert.get("rules") or [None])[0]),
            "judged_by": alert.get("judged_by"),
            "judge_note": alert.get("judge_note"),
            "model_unchecked": alert.get("model_unchecked"),
            "push_eligible": alert.get("push_eligible"),
            "push": alert.get("push"),
            "invalidation": alert.get("invalidation"),
            "badge": alert.get("badge"),
            "sizing": coerce_sizing(alert.get("sizing")),
        }
        if code in idx:
            bucket, row = idx[code]
            row = dict(row)
            old_action = row.get("action")
            # 分侧比较：卖侧与买侧不交叉降级
            if action in held_actions_sell:
                if old_action in held_actions_sell:
                    if ACTION_RANK.get(action, 0) >= ACTION_RANK.get(str(old_action), 0):
                        row["action"] = action
                else:
                    row["action"] = action
                target = "sell"
            else:
                if old_action in ("加仓", "买入"):
                    if ACTION_RANK.get(action, 0) >= ACTION_RANK.get(str(old_action), 0):
                        row["action"] = action
                elif old_action not in held_actions_sell:
                    row["action"] = action
                target = "add"
            if alert.get("reason"):
                row["reason"] = alert.get("reason")
            if alert.get("last") is not None:
                row["last"] = alert.get("last")
                row["chg"] = alert.get("chg")
                row["chg_pct"] = alert.get("chg_pct")
            row.update(overlay_fields)
            if not row.get("badge") and action == "买入":
                row["badge"] = "可开仓"
            _move_row(board, code, bucket, target, row)
            upgraded += 1
            idx[code] = (target, row)
        else:
            # 关注可开仓：插入买栏
            if action not in ("买入", "加仓"):
                continue
            row = {
                "code": code,
                "name": alert.get("name") or code,
                "action": action,
                "confidence": alert.get("confidence") or "中",
                "pnl_pct": None,
                "reason": alert.get("reason") or alert.get("text"),
                "trigger": "；".join(alert.get("triggers") or [])[:80],
                "liquidity_gate": alert.get("liquidity_gate") or board.get("liquidity_gate"),
                "last": alert.get("last"),
                "chg": alert.get("chg"),
                "chg_pct": alert.get("chg_pct"),
                "in_portfolio": bool(alert.get("in_portfolio")),
                "followed": True,
                **overlay_fields,
            }
            if action == "买入":
                row["badge"] = row.get("badge") or "可开仓"
            board.setdefault("add", []).insert(0, row)
            inserted += 1
            idx[code] = ("add", row)

    # 规范化 sizing 对象（日更字符串兼容）
    for bucket in ("sell", "add", "hold"):
        for row in board.get(bucket) or []:
            if isinstance(row, dict) and "sizing" in row:
                row["sizing"] = coerce_sizing(row.get("sizing"))
            elif isinstance(row, dict):
                # 从日更卡未带 sizing 时保持缺省
                pass

    board["counts"] = {
        "sell": len(board.get("sell") or []),
        "add": len(board.get("add") or []),
        "hold": len(board.get("hold") or []),
        "signals": board.get("counts", {}).get("signals")
        or (
            len(board.get("sell") or [])
            + len(board.get("add") or [])
            + len(board.get("hold") or [])
        ),
    }
    board["overlay_meta"] = {
        "applied": True,
        "alert_date": day,
        "upgraded": upgraded,
        "inserted": inserted,
    }
    try:
        from .portfolio_view import snapshot as portfolio_snapshot

        snap = portfolio_snapshot()
        board["totals"] = snap.get("totals")
        board["cash_cny"] = snap.get("cash_cny")
        board["cash_filled"] = snap.get("cash_filled")
    except Exception:  # noqa: BLE001
        pass
    return board


def attach_realtime_quotes(
    board: dict[str, Any],
    *,
    timeout: float = 8.0,
) -> dict[str, Any]:
    """为看板行附上 realtime 现价/涨跌（与关注页同源）。局部失败不抛，写 quotes_meta.errors。"""
    from a_share_data.realtime import fetch_realtime_quotes

    rows: list[dict[str, Any]] = []
    for key in ("sell", "add", "hold"):
        for row in board.get(key) or []:
            if isinstance(row, dict):
                rows.append(row)
    codes = sorted(
        {
            str(r.get("code") or "").strip()
            for r in rows
            if str(r.get("code") or "").strip()
        }
    )
    if not codes:
        board["quotes_meta"] = {
            "fetched_at": None,
            "provider": None,
            "errors": {},
        }
        return board

    try:
        rt = fetch_realtime_quotes(codes, timeout=timeout)
    except Exception as e:  # noqa: BLE001
        for r in rows:
            r["last"] = None
            r["chg"] = None
            r["chg_pct"] = None
            r["prev_close"] = None
            r["quote_time"] = None
        board["quotes_meta"] = {
            "fetched_at": None,
            "provider": None,
            "errors": {"_all": f"{type(e).__name__}: {e}"},
        }
        return board

    qmap = rt.get("quotes") or {}
    for r in rows:
        code = str(r.get("code") or "")
        q = qmap.get(code) or {}
        r["last"] = q.get("last")
        r["chg"] = q.get("chg")
        r["chg_pct"] = q.get("chg_pct")
        r["prev_close"] = q.get("prev_close")
        r["quote_time"] = q.get("quote_time")
        if not r.get("name") and q.get("name"):
            r["name"] = q.get("name")
    board["quotes_meta"] = {
        "fetched_at": rt.get("fetched_at"),
        "provider": rt.get("provider"),
        "errors": rt.get("errors") or {},
    }
    return board


def _normalize_code(code: str | None) -> str:
    return (code or "").replace("_", ".").strip().upper()


def _signal_for_position(
    pos: dict[str, Any], signals: dict[str, Any]
) -> dict[str, Any] | None:
    code = _normalize_code(pos.get("code"))
    if not code:
        return None
    if code in signals:
        return signals[code]
    # try bare 6-digit
    bare = code.split(".")[0]
    for k, v in signals.items():
        if _normalize_code(k) == code or _normalize_code(k).split(".")[0] == bare:
            return v
    return None


def enrich_signal_display(
    card: dict[str, Any] | None,
    *,
    cost: float | None = None,
) -> dict[str, Any]:
    """为前端行内信号补齐价位/止盈/止损/一句话（兼容旧卡缺字段）。"""
    if not card:
        take = None
        stop = None
        if cost is not None:
            try:
                c = float(cost)
                take = round(c * 1.08, 3)
                stop = round(c * 0.92, 3)
            except (TypeError, ValueError):
                pass
        return {
            "action": "观望",
            "confidence": None,
            "price_band": None,
            "take_profit": take,
            "stop_loss": stop,
            "sizing": None,
            "one_liner": "暂无信号卡，待复盘更新",
            "evidence": [],
            "invalid_if": [],
            "exit_rules": [],
            "add_rules": [],
            "entry_rules": [],
            "liquidity_gate": None,
            "as_of": None,
            "missing": True,
        }
    band = card.get("price_band")
    if not isinstance(band, dict):
        band = None
    stop = card.get("stop_loss")
    if stop is None:
        for r in card.get("exit_rules") or []:
            if "止损" in str(r) or "减仓" in str(r):
                stop = r
                break
    take = card.get("take_profit")
    if take is None:
        for r in card.get("exit_rules") or []:
            if "止盈" in str(r):
                take = r
                break
    # 旧卡缺字段：用持仓成本 ±8% 补齐数值止盈/止损（研究启发式，非承诺）
    cost_f = cost
    if cost_f is None:
        try:
            cost_f = float((card.get("position_context") or {}).get("cost"))
        except (TypeError, ValueError):
            cost_f = None
    if cost_f is not None:
        try:
            c = float(cost_f)
            if take is None:
                take = round(c * 1.08, 3)
            if stop is None:
                stop = round(c * 0.92, 3)
        except (TypeError, ValueError):
            pass
    one = card.get("one_liner")
    if not one:
        from .nodes import readable_evidence

        for e in readable_evidence(card.get("evidence")):
            if e.get("text"):
                one = e["text"][:80]
                break
    one = one or "见证据与规则"
    return {
        "action": card.get("action") or "观望",
        "confidence": card.get("confidence"),
        "price_band": band,
        "take_profit": take,
        "stop_loss": stop,
        "sizing": card.get("sizing"),
        "one_liner": one,
        "evidence": card.get("evidence") or [],
        "invalid_if": card.get("invalid_if") or [],
        "exit_rules": card.get("exit_rules") or [],
        "add_rules": card.get("add_rules") or [],
        "entry_rules": card.get("entry_rules") or [],
        "liquidity_gate": card.get("liquidity_gate"),
        "as_of": card.get("as_of"),
        "disclaimer": card.get("disclaimer") or DISCLAIMER,
        "missing": False,
        "raw": card,
    }


def _apply_live_quote_to_holding_row(
    row: dict[str, Any], quote: dict[str, Any] | None
) -> None:
    """把 realtime 报价写进行；有股数则重算市值/当日盈亏。"""
    if not quote:
        row.setdefault("chg", None)
        row.setdefault("chg_pct", None)
        row.setdefault("quote_time", None)
        row.setdefault("quote_error", None)
        return
    last = quote.get("last")
    if last is None:
        row["quote_error"] = "无有效报价"
        return
    last_f = float(last)
    row["last"] = last_f
    row["chg"] = quote.get("chg")
    row["chg_pct"] = quote.get("chg_pct")
    row["prev_close"] = quote.get("prev_close")
    row["quote_time"] = quote.get("quote_time")
    row["quote_source"] = quote.get("source")
    row.pop("quote_error", None)
    if not row.get("name") and quote.get("name"):
        row["name"] = quote.get("name")

    shares = row.get("shares")
    cost = row.get("cost")
    if shares is not None:
        shares_f = float(shares)
        row["market_value"] = round(last_f * shares_f, 2)
        prev = quote.get("prev_close")
        if prev is None and quote.get("chg_pct") is not None and last_f:
            try:
                prev = last_f / (1 + float(quote["chg_pct"]) / 100)
            except (TypeError, ValueError, ZeroDivisionError):
                prev = None
        if prev is not None:
            row["day_pnl"] = round((last_f - float(prev)) * shares_f, 2)
        if quote.get("chg_pct") is not None:
            row["day_pnl_pct"] = float(quote["chg_pct"])
        if cost is not None and float(cost):
            cost_f = float(cost)
            row["pnl_vs_cost"] = round((last_f - cost_f) * shares_f, 2)
            row["pnl_pct_vs_cost"] = round((last_f / cost_f - 1) * 100, 2)


def _recompute_holdings_totals(
    rows: list[dict[str, Any]],
    *,
    cash_cny: float | None,
    cash_filled: bool,
) -> dict[str, Any]:
    total_mv = 0.0
    total_cost = 0.0
    total_day_pnl = 0.0
    for r in rows:
        shares = float(r.get("shares") or 0)
        cost = float(r.get("cost") or 0)
        mv = r.get("market_value")
        last = r.get("last")
        if mv is None and last is not None:
            mv = round(float(last) * shares, 2)
            r["market_value"] = mv
        mv_f = float(mv) if mv is not None else 0.0
        total_mv += mv_f
        total_cost += cost * shares
        total_day_pnl += float(r.get("day_pnl") or 0)

    cash_effective = float(cash_cny or 0.0) if cash_filled or cash_cny is not None else 0.0
    if cash_cny is None:
        cash_effective = 0.0
    total_assets = round(total_mv + cash_effective, 2)
    weight_basis = total_assets if total_assets > 0 else 0.0
    if weight_basis > 0:
        for r in rows:
            if r.get("market_value") is not None:
                r["weight_pct"] = round(float(r["market_value"]) / weight_basis * 100, 2)

    pnl_vs_cost = None
    pnl_vs_cost_amt = None
    if total_cost:
        pnl_vs_cost = round((total_mv / total_cost - 1) * 100, 2)
        pnl_vs_cost_amt = round(total_mv - total_cost, 2)
    day_base = total_mv - total_day_pnl
    day_pnl_pct = round(total_day_pnl / day_base * 100, 2) if day_base else None
    return {
        "market_value": round(total_mv, 2),
        "cash_cny": cash_cny if cash_filled else None,
        "cash_effective": cash_effective,
        "total_assets": total_assets,
        "weight_basis": "total_assets",
        "cost_value": round(total_cost, 2),
        "pnl_vs_cost_pct": pnl_vs_cost,
        "pnl_vs_cost": pnl_vs_cost_amt,
        "day_pnl": round(total_day_pnl, 2),
        "day_pnl_pct": day_pnl_pct,
        "position_count": len(rows),
    }


def attach_dashboard_realtime_quotes(
    dash: dict[str, Any],
    *,
    timeout: float = 8.0,
) -> dict[str, Any]:
    """为大盘持仓行附上 realtime 现价/涨跌，并重算市值与当日盈亏。局部失败不抛。"""
    from a_share_data.realtime import fetch_realtime_quotes

    rows = [r for r in (dash.get("rows") or []) if isinstance(r, dict)]
    codes = sorted(
        {
            str(r.get("code") or "").strip()
            for r in rows
            if str(r.get("code") or "").strip()
        }
    )
    if not codes:
        dash["quotes_meta"] = {"fetched_at": None, "provider": None, "errors": {}}
        return dash

    try:
        rt = fetch_realtime_quotes(codes, timeout=timeout)
    except Exception as e:  # noqa: BLE001
        for r in rows:
            r["chg"] = None
            r["chg_pct"] = None
            r["quote_time"] = None
            r["quote_error"] = f"{type(e).__name__}: {e}"
        dash["quotes_meta"] = {
            "fetched_at": None,
            "provider": None,
            "errors": {"_all": f"{type(e).__name__}: {e}"},
        }
        return dash

    qmap = rt.get("quotes") or {}
    errors = dict(rt.get("errors") or {})
    for r in rows:
        code = str(r.get("code") or "")
        q = qmap.get(code)
        _apply_live_quote_to_holding_row(r, q)
        if not q and code in errors:
            r["quote_error"] = errors[code]

    dash["totals"] = _recompute_holdings_totals(
        rows,
        cash_cny=dash.get("cash_cny"),
        cash_filled=bool(dash.get("cash_filled")),
    )
    dash["fetched_at"] = rt.get("fetched_at")
    dash["quote_provider"] = rt.get("provider")
    dash["quotes_meta"] = {
        "fetched_at": rt.get("fetched_at"),
        "provider": rt.get("provider"),
        "errors": errors,
    }
    return dash


def holdings_dashboard_snapshot(
    as_of: str | None = None, *, quotes: bool = True
) -> dict[str, Any]:
    """持仓大盘：持仓行 + 行内信号 + 为何字段（P1）。默认附带 realtime 现价/涨跌。"""
    from .portfolio_view import snapshot as holdings_snapshot

    hold = holdings_snapshot()
    packed = load_signals(as_of)
    signals = packed["signals"]
    sig_as_of = packed["as_of"]
    board = action_board_snapshot(sig_as_of)
    rows: list[dict[str, Any]] = []
    held_codes = set()
    for pos in hold.get("positions") or []:
        card = _signal_for_position(pos, signals)
        sig = enrich_signal_display(card, cost=pos.get("cost"))
        code = pos.get("code")
        if code:
            held_codes.add(str(code))
        rows.append(
            {
                "code": code,
                "name": pos.get("name") or (card or {}).get("name") or pos.get("code"),
                "shares": pos.get("shares"),
                "cost": pos.get("cost"),
                "last": pos.get("last"),
                "chg": None,
                "chg_pct": pos.get("day_pnl_pct"),
                "market_value": pos.get("market_value"),
                "day_pnl": pos.get("day_pnl"),
                "day_pnl_pct": pos.get("day_pnl_pct"),
                "pnl_pct_vs_cost": pos.get("pnl_pct_vs_cost"),
                "pnl_vs_cost": pos.get("pnl_vs_cost"),
                "weight_pct": pos.get("weight_pct"),
                "max_weight_pct": pos.get("max_weight_pct"),
                "is_etf": bool(pos.get("is_etf")),
                "followed": False,
                "in_portfolio": True,
                "signal": sig,
            }
        )
    followed_rows: list[dict[str, Any]] = []
    try:
        from .follow_symbols import list_follow_symbols

        for item in list_follow_symbols():
            code = str(item.get("code") or "")
            if not code or code in held_codes:
                continue
            fake_pos = {"code": code, "name": item.get("name") or code}
            card = _signal_for_position(fake_pos, signals)
            sig = enrich_signal_display(card, cost=None)
            last = None
            if isinstance(card, dict):
                last = (card.get("position_context") or {}).get("last")
            followed_rows.append(
                {
                    "code": code,
                    "name": item.get("name") or (card or {}).get("name") or code,
                    "shares": None,
                    "cost": None,
                    "last": last,
                    "kind": item.get("kind") or "stock",
                    "note": item.get("note"),
                    "followed": True,
                    "in_portfolio": False,
                    "is_etf": str(item.get("kind") or "") in ("etf", "fund"),
                    "signal": sig,
                }
            )
    except Exception:  # noqa: BLE001
        followed_rows = []
    dash = {
        "as_of": hold.get("as_of") or sig_as_of,
        "signals_as_of": sig_as_of,
        "fetched_at": hold.get("fetched_at"),
        "quote_provider": hold.get("quote_provider"),
        "liquidity_gate": board.get("liquidity_gate"),
        "cash_cny": hold.get("cash_cny"),
        "cash_filled": hold.get("cash_filled"),
        "cash_updated_at": hold.get("cash_updated_at"),
        "totals": hold.get("totals") or {},
        "rows": rows,
        "followed_rows": followed_rows,
        "disclaimer": hold.get("disclaimer") or DISCLAIMER,
        "day_pnl_note": hold.get("day_pnl_note"),
        "board_counts": board.get("counts") or {},
    }
    if quotes:
        attach_dashboard_realtime_quotes(dash)
    return dash


def previous_as_of(as_of: str) -> str | None:
    from .db import repos as db_repos
    from .db.safe import db_read

    dates = list_board_dates()
    sig_dates = set()
    db_sig_dates = db_read(lambda s: db_repos.list_signal_as_ofs(s), default=None) or []
    sig_dates.update(db_sig_dates)
    if paths.SIGNALS.exists():
        for d in paths.SIGNALS.iterdir():
            if d.is_dir():
                for f in d.glob("*.json"):
                    sig_dates.add(f.stem)
    all_dates = sorted(set(dates) | sig_dates)
    if as_of not in all_dates:
        older = [d for d in all_dates if d < as_of]
        return older[-1] if older else None
    i = all_dates.index(as_of)
    return all_dates[i - 1] if i > 0 else None


def diff_actions(as_of: str) -> list[str]:
    prev = previous_as_of(as_of)
    if not prev:
        return ["无昨日信号可对比（首日或仅单日样例）"]
    today = load_signals(as_of)["signals"]
    yesterday = load_signals(prev)["signals"]
    notes: list[str] = []
    codes = set(today) | set(yesterday)
    for code in sorted(codes):
        a = (today.get(code) or {}).get("action")
        b = (yesterday.get(code) or {}).get("action")
        name = (today.get(code) or yesterday.get(code) or {}).get("name") or code
        if a and b and a != b:
            notes.append(f"{name}({code}): {b} → {a}")
        elif a and not b:
            notes.append(f"{name}({code}): 新增信号 {a}")
        elif b and not a:
            notes.append(f"{name}({code}): 昨日 {b}，今日无卡")
    return notes or [f"相对 {prev}：动作无变化"]


def pipeline_summary(result: dict[str, Any]) -> dict[str, Any]:
    signals = result.get("signals") or {}
    as_of = result.get("as_of") or _today()
    board = build_action_board(
        signals,
        as_of=as_of,
        gate=result.get("liquidity_gate"),
        gate_note=result.get("gate_note"),
        mode=result.get("mode") or "dry_run",
        intent=result.get("intent") or "portfolio_review",
        audits=result.get("audits") or {},
        changes=diff_actions(as_of),
    )
    actions = {
        f"{(v.get('name') or k)}({k})": v.get("action") for k, v in signals.items()
    }
    return {
        "ok": True,
        "board_path": result.get("board_path"),
        "gate": result.get("liquidity_gate"),
        "gate_note": result.get("gate_note"),
        "mode": result.get("mode"),
        "intent": result.get("intent"),
        "actions": actions,
        "errors": result.get("errors") or [],
        "board": board,
        "signals": signals,
        "audits": result.get("audits") or {},
    }


def save_latest_pipeline(summary: dict[str, Any]) -> Path:
    out = paths.INTERNAL / "ui" / "latest_pipeline.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    payload = dict(summary)
    payload["saved_at"] = datetime.now(TZ).strftime("%Y-%m-%dT%H:%M:%S%z")
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return out


def load_latest_pipeline() -> dict[str, Any] | None:
    p = paths.INTERNAL / "ui" / "latest_pipeline.json"
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None
