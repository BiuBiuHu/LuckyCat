"""A 股交易日历。

来源：新浪交易日历 ∪ 基准指数实际有成交的日期（新浪日历偶尔滞后，指数日线兜底）。
所有日期统一为 ``datetime.date``。
"""

from __future__ import annotations

import bisect
from collections.abc import Iterable
from datetime import date, datetime
from pathlib import Path

import pandas as pd


def to_date(d: str | date | datetime | pd.Timestamp) -> date:
    """接受 'YYYY-MM-DD' / 'YYYYMMDD' / date / Timestamp。"""
    if isinstance(d, pd.Timestamp):
        return d.date()
    if isinstance(d, datetime):
        return d.date()
    if isinstance(d, date):
        return d
    s = str(d).strip()
    if len(s) == 8 and s.isdigit():
        return date(int(s[:4]), int(s[4:6]), int(s[6:]))
    return date.fromisoformat(s[:10])


class TradingCalendar:
    def __init__(self, days: Iterable[str | date | datetime | pd.Timestamp]):
        self._days: list[date] = sorted({to_date(d) for d in days})
        if not self._days:
            raise ValueError("empty trading calendar")
        self._set = set(self._days)

    @property
    def days(self) -> list[date]:
        return list(self._days)

    @property
    def first(self) -> date:
        return self._days[0]

    @property
    def last(self) -> date:
        return self._days[-1]

    def is_trading_day(self, d) -> bool:
        return to_date(d) in self._set

    def next_trading_day(self, d, *, strict: bool = True) -> date | None:
        """d 之后（strict）或当天起（非 strict）的第一个交易日；超出日历返回 None。"""
        d = to_date(d)
        i = bisect.bisect_right(self._days, d) if strict else bisect.bisect_left(self._days, d)
        return self._days[i] if i < len(self._days) else None

    def prev_trading_day(self, d, *, strict: bool = True) -> date | None:
        d = to_date(d)
        i = bisect.bisect_left(self._days, d) if strict else bisect.bisect_right(self._days, d)
        return self._days[i - 1] if i > 0 else None

    def offset(self, d, n: int) -> date | None:
        """从交易日 d 起数第 n 个交易日（n=0 为 d 本身）。d 必须是交易日。"""
        d = to_date(d)
        if d not in self._set:
            raise ValueError(f"{d} is not a trading day")
        i = bisect.bisect_left(self._days, d) + n
        if 0 <= i < len(self._days):
            return self._days[i]
        return None

    def between(self, start, end) -> list[date]:
        s, e = to_date(start), to_date(end)
        lo = bisect.bisect_left(self._days, s)
        hi = bisect.bisect_right(self._days, e)
        return self._days[lo:hi]

    # ---- persistence ----
    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        pd.DataFrame({"trade_date": pd.to_datetime(self._days)}).to_parquet(path, index=False)

    @classmethod
    def load(cls, path: Path) -> "TradingCalendar":
        df = pd.read_parquet(path)
        return cls(df["trade_date"])


def fetch_calendar_akshare() -> list[date]:
    """新浪交易日历；兼容 AkShare 新旧函数名。"""
    from ._ak import ak_call

    df = ak_call(["calendar_trade_date_hist_sina", "tool_trade_date_hist_sina"])
    return [to_date(x) for x in df["trade_date"]]
