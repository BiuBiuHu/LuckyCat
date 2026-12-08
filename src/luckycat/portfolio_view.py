"""持仓视图：读 portfolio.yaml，汇总市值/盈亏，供 UI API 使用。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import yaml

from a_share_data.quotes import refresh_portfolio_quotes

from . import paths, tenant


def empty_portfolio() -> dict[str, Any]:
    return {"as_of": None, "cash_cny": None, "positions": []}


def portfolio_file() -> Path | None:
    """当前用户的持仓文件。站长没填时回退示例；其他用户没填就是空仓（返回 None）。"""
    p = paths.PORTFOLIO
    if p.exists():
        return p
    return paths.PORTFOLIO_EXAMPLE if tenant.is_owner() else None


def _seed_portfolio(p: Path) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    if tenant.is_owner():
        p.write_text(paths.PORTFOLIO_EXAMPLE.read_text(encoding="utf-8"), encoding="utf-8")
    else:
        _write_portfolio(p, empty_portfolio())


def _write_portfolio(p: Path, data: dict[str, Any]) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(
        yaml.safe_dump(data, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    tmp.replace(p)


def load_portfolio(path: Path | None = None) -> dict[str, Any]:
    p = path or portfolio_file()
    if p is None:
        return empty_portfolio()
    if not p.exists():
        p = paths.PORTFOLIO_EXAMPLE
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

    p = path or paths.PORTFOLIO
    if not p.exists():
        _seed_portfolio(p)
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
    _write_portfolio(p, data)
    return summarize_portfolio(data)


_POSITION_LIMIT = 100


def upsert_position(
    code: str,
    *,
    shares: float,
    cost: float,
    name: str | None = None,
    notes: str | None = None,
    max_weight_pct: float | None = None,
) -> dict[str, Any]:
    """新增或修改一只持仓（按代码）。纸面台账，不是下单。"""
    from .follow_symbols import normalize_code

    norm = normalize_code(code)
    try:
        shares_f = float(shares)
        cost_f = float(cost)
    except (TypeError, ValueError) as e:
        raise ValueError("股数和成本价须为数字") from e
    if not (0 < shares_f <= 1e10):
        raise ValueError("股数须大于 0")
    if not (0 < cost_f <= 1e7):
        raise ValueError("成本价须大于 0")
    if max_weight_pct is not None and not (0 < float(max_weight_pct) <= 100):
        raise ValueError("仓位上限须在 0 到 100 之间")

    p = paths.PORTFOLIO
    if not p.exists():
        _seed_portfolio(p)
    data = load_portfolio(p)
    positions = [x for x in (data.get("positions") or []) if isinstance(x, dict)]
    existing = next((x for x in positions if str(x.get("code") or "").upper() == norm), None)
    if existing is None and len(positions) >= _POSITION_LIMIT:
        raise ValueError(f"持仓最多 {_POSITION_LIMIT} 只")
    row = existing if existing is not None else {"code": norm}
    row["shares"] = int(shares_f) if shares_f == int(shares_f) else shares_f
    row["cost"] = round(cost_f, 4)
    label = (name or "").strip()[:40]
    if label:
        row["name"] = label
    elif not row.get("name"):
        row["name"] = _lookup_name(norm) or norm
    if notes is not None:
        row["notes"] = notes.strip()[:200] or None
    if max_weight_pct is not None:
        row["max_weight_pct"] = float(max_weight_pct)
    # 股数或成本变了，旧的市值和盈亏不再成立，等下一次刷新行情重算
    for stale in ("market_value", "pnl_pct_vs_cost", "day_pnl", "day_pnl_pct"):
        row.pop(stale, None)
    if existing is None:
        positions.append(row)
    data["positions"] = positions
    _write_portfolio(p, data)
    return summarize_portfolio(data)


def remove_position(code: str) -> dict[str, Any]:
    from .follow_symbols import normalize_code

    norm = normalize_code(code)
    p = paths.PORTFOLIO
    if not p.exists():
        raise ValueError("没有这只持仓")
    data = load_portfolio(p)
    positions = [x for x in (data.get("positions") or []) if isinstance(x, dict)]
    kept = [x for x in positions if str(x.get("code") or "").upper() != norm]
    if len(kept) == len(positions):
        raise ValueError("没有这只持仓")
    data["positions"] = kept
    _write_portfolio(p, data)
    return summarize_portfolio(data)


def _lookup_name(code: str) -> str | None:
    try:
        from a_share_data.realtime import fetch_realtime_quotes

        quote = (fetch_realtime_quotes([code]).get("quotes") or {}).get(code) or {}
        name = str(quote.get("name") or "").strip()
        return name[:40] or None
    except Exception:  # noqa: BLE001
        return None


def refresh_and_persist(path: Path | None = None) -> dict[str, Any]:
    """拉行情、写回 portfolio.yaml 与 latest.json，返回最新快照。"""
    p = path or paths.PORTFOLIO
    if not p.exists():
        _seed_portfolio(p)
    data = load_portfolio(p)
    updated, payload = refresh_portfolio_quotes(data)
    _write_portfolio(p, updated)
    quotes_latest = paths.QUOTES_LATEST
    quotes_latest.parent.mkdir(parents=True, exist_ok=True)
    quotes_latest.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    snap = summarize_portfolio(updated)
    snap["errors"] = payload.get("errors") or {}
    return snap
