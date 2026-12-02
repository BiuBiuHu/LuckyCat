"""持仓视图：读 portfolio.yaml，汇总市值/盈亏，供 UI API 使用。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import yaml

from a_share_data.quotes import refresh_portfolio_quotes

from .paths import PORTFOLIO, PORTFOLIO_EXAMPLE, QUOTES_LATEST


def load_portfolio(path: Path | None = None) -> dict[str, Any]:
    p = path or PORTFOLIO
    if not p.exists():
        p = PORTFOLIO_EXAMPLE
    data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict):
        raise ValueError("portfolio.yaml 格式错误：顶层须为映射")
    return data


def summarize_portfolio(portfolio: dict[str, Any]) -> dict[str, Any]:
    positions = list(portfolio.get("positions") or [])
    rows: list[dict[str, Any]] = []
    total_mv = 0.0
    total_cost = 0.0
    total_day_pnl = 0.0

    for pos in positions:
        shares = float(pos.get("shares") or 0)
        cost = float(pos.get("cost") or 0)
        last = pos.get("last")
        last_f = float(last) if last is not None else None
        mv = pos.get("market_value")
        if mv is None and last_f is not None:
            mv = round(last_f * shares, 2)
        mv_f = float(mv) if mv is not None else 0.0
        cost_v = cost * shares
        day_pnl = float(pos.get("day_pnl") or 0)
        total_mv += mv_f
        total_cost += cost_v
        total_day_pnl += day_pnl
        weight = round(mv_f / total_mv * 100, 2) if False else None  # filled below
        pnl_vs_cost_amt = round(mv_f - cost_v, 2) if last_f is not None else None
        pnl_pct = pos.get("pnl_pct_vs_cost")
        if pnl_pct is None and cost_v:
            pnl_pct = round((mv_f / cost_v - 1) * 100, 2)
        rows.append(
            {
                "code": pos.get("code"),
                "name": pos.get("name") or pos.get("code"),
                "shares": shares,
                "cost": cost,
                "last": last_f,
                "market_value": mv_f if mv is not None else None,
                "day_pnl": pos.get("day_pnl"),
                "day_pnl_pct": pos.get("day_pnl_pct"),
                "pnl_pct_vs_cost": pnl_pct,
                "pnl_vs_cost": pnl_vs_cost_amt,
                "max_weight_pct": pos.get("max_weight_pct"),
                "notes": pos.get("notes"),
                "quote_source": pos.get("quote_source"),
                "quote_error": pos.get("quote_error"),
                "weight_pct": weight,
            }
        )

    raw_cash = portfolio.get("cash_cny")
    cash_filled = raw_cash is not None and raw_cash != ""
    try:
        cash_cny = float(raw_cash) if cash_filled else None
    except (TypeError, ValueError):
        cash_cny = None
        cash_filled = False
    if cash_cny is not None and cash_cny < 0:
        cash_cny = 0.0
    cash_effective = float(cash_cny or 0.0)
    total_assets = round(total_mv + cash_effective, 2)
    weight_basis = total_assets if total_assets > 0 else 0.0

    if weight_basis > 0:
        for r in rows:
            if r["market_value"] is not None:
                r["weight_pct"] = round(float(r["market_value"]) / weight_basis * 100, 2)

    pnl_vs_cost = None
    pnl_vs_cost_amt = None
    if total_cost:
        pnl_vs_cost = round((total_mv / total_cost - 1) * 100, 2)
        pnl_vs_cost_amt = round(total_mv - total_cost, 2)
    # 当日盈亏%：相对昨收市值近似（昨收市值 ≈ 今市值 - 当日盈亏）
    day_base = total_mv - total_day_pnl
    day_pnl_pct = round(total_day_pnl / day_base * 100, 2) if day_base else None

    for r in rows:
        code = str(r.get("code") or "")
        num = code.split(".")[0]
        r["is_etf"] = num.startswith(("51", "56", "58", "15", "16", "18"))

    return {
        "as_of": portfolio.get("as_of"),
        "fetched_at": portfolio.get("quotes_fetched_at"),
        "quote_provider": portfolio.get("quote_provider") or "akshare",
        "timezone": "Asia/Shanghai",
        "cash_cny": cash_cny,
        "cash_filled": cash_filled,
        "cash_updated_at": portfolio.get("cash_updated_at"),
        "totals": {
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
        },
        "positions": rows,
        "disclaimer": "研究信号 ≠ 投资建议；纸面台账，非实盘。当日盈亏=(最新−昨收)×股数。仓位占比分母=持股市值+现金（未填现金按 0）。",
        "day_pnl_note": "当日盈亏=(最新价−昨收)×持股数；ETF 行情可能为日线收盘、盘中滞后。",
    }


def snapshot(path: Path | None = None) -> dict[str, Any]:
    return summarize_portfolio(load_portfolio(path))


def update_cash_cny(
    cash_cny: float | None,
    *,
    clear: bool = False,
    path: Path | None = None,
    updated_at: str | None = None,
) -> dict[str, Any]:
    """写入纸面现金。clear=True 恢复 yaml null（未填写）；否则要求 cash_cny≥0。"""
    from datetime import datetime, timedelta, timezone

    p = path or PORTFOLIO
    if not p.exists():
        p.write_text(PORTFOLIO_EXAMPLE.read_text(encoding="utf-8"), encoding="utf-8")
    data = load_portfolio(p)
    tz = timezone(timedelta(hours=8))
    stamp = updated_at or datetime.now(tz).strftime("%Y-%m-%dT%H:%M:%S%z")
    if clear:
        data["cash_cny"] = None
    else:
        if cash_cny is None:
            raise ValueError("cash_cny 必填；清空请传 clear=true")
        value = float(cash_cny)
        if value < 0:
            raise ValueError("cash_cny 不能为负")
        data["cash_cny"] = round(value, 2)
    data["cash_updated_at"] = stamp
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(
        yaml.safe_dump(data, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    return summarize_portfolio(data)


def refresh_and_persist(path: Path | None = None) -> dict[str, Any]:
    """拉行情、写回 portfolio.yaml 与 latest.json，返回最新快照。"""
    p = path or PORTFOLIO
    if not p.exists():
        # 首次：从示例复制再刷新
        p.write_text(PORTFOLIO_EXAMPLE.read_text(encoding="utf-8"), encoding="utf-8")
    data = load_portfolio(p)
    updated, payload = refresh_portfolio_quotes(data)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(
        yaml.safe_dump(updated, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    QUOTES_LATEST.parent.mkdir(parents=True, exist_ok=True)
    QUOTES_LATEST.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    snap = summarize_portfolio(updated)
    snap["errors"] = payload.get("errors") or {}
    return snap
