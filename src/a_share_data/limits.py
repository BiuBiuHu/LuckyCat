"""涨跌停价与可成交性标记（A 股规则，算数不靠 LLM）。

规则（简化，已覆盖绝大多数情形）：
- 主板 10%，主板 ST 5%
- 创业板（300/301）2020-08-24 起 20%，之前 10%（ST 同）
- 科创板（688/689）20%
- 北交所（4/8/92 开头或 .BJ）30%
- ETF / LOF 10%；指数无涨跌停
- 新股上市前几日无涨跌幅限制：目前未建模（需上市日期，后续补）
- ST 判断用当前名称，不是历史名称：point-in-time 有偏差，已知限制

除权日的涨跌停基准是「除权参考价」，这里用后复权因子把前收折算到当日口径：
    ref_prev_close = prev_close * prev_factor / factor
"""

from __future__ import annotations

from datetime import date
from decimal import ROUND_HALF_UP, Decimal

import pandas as pd

from .calendar import to_date

CHINEXT_20PCT_FROM = date(2020, 8, 24)
INDEX_CODES = {"000300.SH", "000905.SH", "000852.SH", "000001.SH", "399001.SZ", "399006.SZ"}


def plain_code(code: str) -> str:
    return code.split(".")[0]


def instrument_kind(code: str) -> str:
    """'index' | 'etf' | 'stock'。"""
    if code in INDEX_CODES:
        return "index"
    p = plain_code(code)
    if p.startswith(("51", "56", "58", "15", "16")):
        return "etf"
    return "stock"


def is_bj(code: str) -> bool:
    p = plain_code(code)
    return code.endswith(".BJ") or p.startswith(("4", "8", "92"))


def limit_pct(code: str, on: date | str, *, name: str | None = None) -> float | None:
    """当日涨跌幅限制（0.1 = 10%）；无限制返回 None。"""
    kind = instrument_kind(code)
    if kind == "index":
        return None
    if kind == "etf":
        return 0.10
    p = plain_code(code)
    d = to_date(on)
    if is_bj(code):
        return 0.30
    if p.startswith(("688", "689")):
        return 0.20
    if p.startswith(("300", "301")):
        return 0.20 if d >= CHINEXT_20PCT_FROM else (0.05 if _is_st(name) else 0.10)
    return 0.05 if _is_st(name) else 0.10


def _is_st(name: str | None) -> bool:
    return bool(name) and "ST" in name.upper()


def _round_price(x: float, ndigits: int) -> float:
    q = Decimal(1).scaleb(-ndigits)
    return float(Decimal(str(x)).quantize(q, rounding=ROUND_HALF_UP))


def limit_prices(
    prev_close: float, pct: float, *, ndigits: int = 2
) -> tuple[float, float]:
    up = _round_price(prev_close * (1 + pct), ndigits)
    down = _round_price(prev_close * (1 - pct), ndigits)
    return up, down


def annotate_limits(bars: pd.DataFrame, code: str, *, name: str | None = None) -> pd.DataFrame:
    """在日线上增加涨跌停相关列。

    输入列：date, open, high, low, close, adj_factor（不复权价 + 后复权因子），按日期升序。
    输出新增：ref_prev_close, limit_up, limit_down, is_limit_up, is_limit_down,
             buy_blocked（一字涨停，全天买不进）, sell_blocked（一字跌停，全天卖不出）。
    """
    df = bars.sort_values("date").reset_index(drop=True).copy()
    kind = instrument_kind(code)
    ndigits = 3 if kind == "etf" else 2
    factor = df["adj_factor"] if "adj_factor" in df else pd.Series(1.0, index=df.index)
    df["ref_prev_close"] = df["close"].shift(1) * factor.shift(1) / factor

    ups, downs = [], []
    for d, prev in zip(df["date"], df["ref_prev_close"]):
        pct = limit_pct(code, d, name=name)
        if pct is None or pd.isna(prev):
            ups.append(float("nan"))
            downs.append(float("nan"))
            continue
        up, down = limit_prices(float(prev), pct, ndigits=ndigits)
        ups.append(up)
        downs.append(down)
    df["limit_up"] = ups
    df["limit_down"] = downs

    eps = 1e-6
    df["is_limit_up"] = df["close"] >= df["limit_up"] - eps
    df["is_limit_down"] = df["close"] <= df["limit_down"] + eps
    df["buy_blocked"] = df["low"] >= df["limit_up"] - eps
    df["sell_blocked"] = df["high"] <= df["limit_down"] + eps
    return df
