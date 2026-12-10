"""日线/台账单测用的合成数据（不联网）。"""

from __future__ import annotations

from datetime import date, timedelta

import pandas as pd

from a_share_data.bars import BAR_COLUMNS, BarStore


def weekdays(start: date, n: int) -> list[date]:
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


def make_bars(days, closes, *, opens=None, highs=None, lows=None, factors=None) -> pd.DataFrame:
    n = len(days)
    opens = opens or closes
    highs = highs or [max(o, c) for o, c in zip(opens, closes)]
    lows = lows or [min(o, c) for o, c in zip(opens, closes)]
    factors = factors or [1.0] * n
    return pd.DataFrame({
        "date": list(days),
        "open": [float(x) for x in opens],
        "high": [float(x) for x in highs],
        "low": [float(x) for x in lows],
        "close": [float(x) for x in closes],
        "volume": [1e6] * n,
        "amount": [1e8] * n,
        "adj_factor": [float(x) for x in factors],
    })[BAR_COLUMNS]


class FakeSource:
    """离线数据源：data[code] 为完整日线，fetch 按区间切片。"""

    def __init__(self, data: dict[str, pd.DataFrame], calendar: list[date] | None = None):
        self.data = data
        self.cal = calendar
        self.calls: list[tuple[str, date, date]] = []

    def fetch(self, code, start, end):
        self.calls.append((code, start, end))
        df = self.data[code]
        return df[(df["date"] >= start) & (df["date"] <= end)].reset_index(drop=True)

    def fetch_calendar(self):
        if self.cal is None:
            raise RuntimeError("no calendar")
        return self.cal


