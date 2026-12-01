"""简易财务/估值事实（AkShare 可算字段）。

优先：
- `stock_value_em`：PE(TTM)/PB/总市值等（带数据日期）
- `stock_financial_abstract`：最近报告期营收/归母净利润

ETF 或不适用标的写入 gaps，不抛崩。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

import akshare as ak
import pandas as pd

TZ = timezone(timedelta(hours=8))


def _plain_code(code: str) -> str:
    return code.split(".")[0]


def _is_etf(code: str) -> bool:
    plain = _plain_code(code)
    return plain.startswith(("51", "56", "58", "15", "16"))


def _fmt_yi(v: Any) -> str | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    if abs(f) >= 1e8:
        return f"{f / 1e8:.2f}亿元"
    if abs(f) >= 1e4:
        return f"{f / 1e4:.2f}万元"
    return f"{f:.4g}"


def _fmt_num(v: Any, *, suffix: str = "") -> str | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f"{f:.4g}{suffix}"


def _latest_value_em(code: str) -> tuple[list[dict[str, Any]], list[str], str | None]:
    plain = _plain_code(code)
    metrics: list[dict[str, Any]] = []
    gaps: list[str] = []
    as_of: str | None = None
    try:
        df = ak.stock_value_em(symbol=plain)
    except Exception as e:  # noqa: BLE001
        return [], [f"stock_value_em 失败: {e}"], None
    if df is None or getattr(df, "empty", True):
        return [], ["stock_value_em 空表"], None

    row = df.iloc[-1]
    as_of = str(row.get("数据日期") or "")
    mapping = [
        ("PE_TTM", "PE(TTM)", ""),
        ("PE_static", "PE(静)", ""),
        ("PB", "市净率", ""),
        ("PS", "市销率", ""),
        ("PEG", "PEG值", ""),
        ("market_cap", "总市值", "yi"),
        ("float_cap", "流通市值", "yi"),
        ("close", "当日收盘价", ""),
    ]
    for name, col, kind in mapping:
        if col not in df.columns:
            continue
        raw = row.get(col)
        if pd.isna(raw):
            continue
        if kind == "yi":
            val = _fmt_yi(raw)
        else:
            val = _fmt_num(raw)
        if val is None:
            continue
        metrics.append(
            {
                "name": name,
                "label": col,
                "value": val,
                "raw": float(raw) if kind != "yi" else float(raw),
                "source": "akshare.stock_value_em",
                "as_of": as_of,
            }
        )
    if not metrics:
        gaps.append("stock_value_em 无可用估值字段")
    return metrics, gaps, as_of


def _latest_financial_abstract(code: str) -> tuple[list[dict[str, Any]], list[str], str | None]:
    plain = _plain_code(code)
    metrics: list[dict[str, Any]] = []
    gaps: list[str] = []
    try:
        df = ak.stock_financial_abstract(symbol=plain)
    except Exception as e:  # noqa: BLE001
        return [], [f"stock_financial_abstract 失败: {e}"], None
    if df is None or getattr(df, "empty", True):
        return [], ["stock_financial_abstract 空表"], None

    # 列：选项 / 指标 / YYYYMMDD...
    date_cols = [c for c in df.columns if str(c).isdigit() and len(str(c)) == 8]
    if not date_cols:
        return [], ["financial_abstract 无报告期列"], None
    date_cols_sorted = sorted(date_cols, reverse=True)
    period = date_cols_sorted[0]

    wanted = {
        "归母净利润": "net_profit_parent",
        "营业总收入": "total_revenue",
        "扣非净利润": "net_profit_ex_nonrecurring",
        "股东权益合计(净资产)": "net_assets",
        "经营现金流量净额": "operating_cashflow",
    }
    for _, row in df.iterrows():
        label = str(row.get("指标") or "").strip()
        if label not in wanted:
            continue
        raw = row.get(period)
        if pd.isna(raw):
            continue
        val = _fmt_yi(raw)
        if val is None:
            continue
        metrics.append(
            {
                "name": wanted[label],
                "label": label,
                "value": val,
                "raw": float(raw),
                "source": "akshare.stock_financial_abstract",
                "as_of": period,
            }
        )
    if not metrics:
        gaps.append(f"financial_abstract 报告期 {period} 无目标指标")
    return metrics, gaps, period


def fetch_fundamentals_for_code(code: str) -> dict[str, Any]:
    gaps: list[str] = []
    metrics: list[dict[str, Any]] = []
    as_ofs: list[str] = []

    if _is_etf(code):
        gaps.append("ETF 跳过 A 股财务/估值表（T-31 简易范围）")
        return {
            "code": code,
            "metrics": [],
            "summary": "ETF：未拉取个股财务估值事实",
            "gaps": gaps,
            "source": "a_share_data.fundamentals",
            "as_of": None,
            "fetched_at": datetime.now(TZ).strftime("%Y-%m-%dT%H:%M:%S%z"),
        }

    m1, g1, a1 = _latest_value_em(code)
    metrics.extend(m1)
    gaps.extend(g1)
    if a1:
        as_ofs.append(a1)

    m2, g2, a2 = _latest_financial_abstract(code)
    metrics.extend(m2)
    gaps.extend(g2)
    if a2:
        as_ofs.append(str(a2))

    if metrics:
        bits = [f"{m.get('label') or m['name']}={m['value']}" for m in metrics[:6]]
        summary = "；".join(bits)
    else:
        summary = "未取得可用财务/估值事实"

    return {
        "code": code,
        "metrics": metrics,
        "summary": summary,
        "gaps": gaps,
        "source": "akshare.stock_value_em+stock_financial_abstract",
        "as_of": as_ofs[0] if as_ofs else None,
        "fetched_at": datetime.now(TZ).strftime("%Y-%m-%dT%H:%M:%S%z"),
    }
