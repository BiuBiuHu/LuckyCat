"""A 股交易日判断（Asia/Shanghai）。

优先 AkShare 交易日历；失败则退化为「周一至周五，排除内置节假日」。
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from typing import Iterable

TZ = timezone(timedelta(hours=8))

# 粗粒度节假日兜底（非完整法定假日表；AkShare 可用时不走这里）
_FALLBACK_HOLIDAYS = {
    # 2026
    "2026-01-01",
    "2026-01-02",
    "2026-02-16",
    "2026-02-17",
    "2026-02-18",
    "2026-02-19",
    "2026-02-20",
    "2026-02-21",
    "2026-02-22",
    "2026-04-04",
    "2026-04-05",
    "2026-04-06",
    "2026-05-01",
    "2026-05-02",
    "2026-05-03",
    "2026-05-04",
    "2026-05-05",
    "2026-06-19",
    "2026-06-20",
    "2026-06-21",
    "2026-10-01",
    "2026-10-02",
    "2026-10-03",
    "2026-10-04",
    "2026-10-05",
    "2026-10-06",
    "2026-10-07",
}


def _as_date(value: str | date | datetime | None) -> date:
    if value is None:
        return datetime.now(TZ).date()
    if isinstance(value, datetime):
        return value.astimezone(TZ).date()
    if isinstance(value, date):
        return value
    return datetime.strptime(str(value)[:10], "%Y-%m-%d").date()


@lru_cache(maxsize=4)
def _akshare_trade_dates(year: int) -> frozenset[str] | None:
    try:
        import akshare as ak

        df = ak.tool_trade_date_hist_sina()
        col = "trade_date" if "trade_date" in df.columns else df.columns[0]
        dates = set()
        for raw in df[col].astype(str).tolist():
            s = raw.replace("/", "-").strip()
            if len(s) >= 10 and s.startswith(str(year)):
                dates.add(s[:10])
            elif len(s) == 8 and s.startswith(str(year)):
                dates.add(f"{s[:4]}-{s[4:6]}-{s[6:8]}")
        return frozenset(dates) if dates else None
    except Exception:  # noqa: BLE001
        return None


def is_trading_day(day: str | date | datetime | None = None) -> bool:
    d = _as_date(day)
    key = d.isoformat()
    ak_dates = _akshare_trade_dates(d.year)
    if ak_dates is not None:
        return key in ak_dates
    if d.weekday() >= 5:
        return False
    return key not in _FALLBACK_HOLIDAYS


def previous_trading_day(day: str | date | datetime | None = None) -> str:
    d = _as_date(day) - timedelta(days=1)
    for _ in range(20):
        if is_trading_day(d):
            return d.isoformat()
        d -= timedelta(days=1)
    return d.isoformat()


def next_trading_days(
    start: str | date | datetime | None = None, *, n: int = 5
) -> list[str]:
    d = _as_date(start)
    out: list[str] = []
    while len(out) < n:
        if is_trading_day(d):
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


def filter_trading_days(days: Iterable[str]) -> list[str]:
    return [d for d in days if is_trading_day(d)]
