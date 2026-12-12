"""日线仓库：不复权 OHLCV + 后复权因子，按代码存 Parquet。

为什么是「不复权 + 后复权因子」：
- 涨跌停 / 成交价判断要用真实成交价（不复权）；
- 收益计算要用复权价（close * adj_factor）；
- 后复权以上市首日为基准，新分红不会改写历史数据 → 增量追加即 point-in-time。

目录：data/market/bars/{CODE}.parquet，data/market/calendar.parquet
"""

from __future__ import annotations

import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Protocol

import pandas as pd

from .calendar import TradingCalendar, fetch_calendar_akshare, to_date
from .limits import annotate_limits, instrument_kind, plain_code

TZ = timezone(timedelta(hours=8))
BAR_COLUMNS = ["date", "open", "high", "low", "close", "volume", "amount", "adj_factor"]
DEFAULT_START = date(2018, 1, 1)
BENCHMARK = "000300.SH"


class BarSource(Protocol):
    def fetch(self, code: str, start: date, end: date) -> pd.DataFrame:
        """返回 BAR_COLUMNS 列的日线（date 为 datetime.date），按日期升序。"""

    def fetch_calendar(self) -> list[date]: ...


def _sina_symbol(code: str) -> str:
    p = plain_code(code)
    if code.endswith(".SH"):
        return f"sh{p}"
    if code.endswith(".SZ"):
        return f"sz{p}"
    if code.endswith(".BJ"):
        return f"bj{p}"
    return f"sh{p}" if p.startswith(("5", "6", "9")) else f"sz{p}"


_EM_COLS = {"日期": "date", "开盘": "open", "最高": "high", "最低": "low", "收盘": "close",
            "成交量": "volume", "成交额": "amount"}


def _normalize(df: pd.DataFrame) -> pd.DataFrame:
    df = df.rename(columns=_EM_COLS)
    out = pd.DataFrame({
        "date": [to_date(x) for x in df["date"]],
        "open": df["open"].astype(float),
        "high": df["high"].astype(float),
        "low": df["low"].astype(float),
        "close": df["close"].astype(float),
        "volume": df["volume"].astype(float) if "volume" in df else float("nan"),
        "amount": df["amount"].astype(float) if "amount" in df else float("nan"),
    })
    return out.sort_values("date").reset_index(drop=True)


def merge_adjusted(raw: pd.DataFrame, hfq: pd.DataFrame) -> pd.DataFrame:
    """raw（不复权）+ hfq（后复权）→ raw 价 + adj_factor = hfq_close / raw_close。"""
    m = raw.merge(hfq[["date", "close"]].rename(columns={"close": "hfq_close"}), on="date", how="left")
    m["adj_factor"] = m["hfq_close"] / m["close"]
    m["adj_factor"] = m["adj_factor"].ffill().fillna(1.0)
    return m[BAR_COLUMNS]


class AkShareBarSource:
    """AkShare 日线：股票东财优先、新浪兜底；ETF 东财；指数东财优先、新浪兜底。"""

    def __init__(self, pause_sec: float = 0.5):
        self.pause_sec = pause_sec

    def fetch_calendar(self) -> list[date]:
        return fetch_calendar_akshare()

    def fetch(self, code: str, start: date, end: date) -> pd.DataFrame:
        kind = instrument_kind(code)
        s, e = start.strftime("%Y%m%d"), end.strftime("%Y%m%d")
        try:
            if kind == "index":
                return self._index(code, s, e)
            raw = self._fetch_one(code, kind, s, e, adjust="")
            hfq = self._fetch_one(code, kind, s, e, adjust="hfq")
            return merge_adjusted(raw, hfq)
        finally:
            time.sleep(self.pause_sec)

    def _fetch_one(self, code: str, kind: str, s: str, e: str, *, adjust: str) -> pd.DataFrame:
        from ._ak import ak_call

        p = plain_code(code)
        if kind == "etf":
            df = ak_call(["fund_etf_hist_em"], symbol=p, period="daily",
                         start_date=s, end_date=e, adjust=adjust)
            return _normalize(df)
        errors = []
        try:
            df = ak_call(["stock_zh_a_hist_em", "stock_zh_a_hist"], symbol=p, period="daily",
                         start_date=s, end_date=e, adjust=adjust)
            if df is not None and not df.empty:
                return _normalize(df)
        except Exception as ex:  # noqa: BLE001
            errors.append(f"em: {ex}")
        try:
            df = ak_call(["stock_zh_a_hist_sina"], symbol=_sina_symbol(code), period="daily",
                         start_date=s, end_date=e, adjust=adjust)
        except RuntimeError:
            df = ak_call(["stock_zh_a_daily"], symbol=_sina_symbol(code),
                         start_date=s, end_date=e, adjust=adjust)
        if df is None or df.empty:
            raise RuntimeError(f"{code}: no bars ({'; '.join(errors)})")
        return _normalize(df)

    def _index(self, code: str, s: str, e: str) -> pd.DataFrame:
        from ._ak import ak_call

        try:
            df = ak_call(["index_zh_hist_em", "index_zh_a_hist"], symbol=plain_code(code),
                         period="daily", start_date=s, end_date=e)
            out = _normalize(df)
        except Exception:  # noqa: BLE001
            df = ak_call(["index_zh_daily_sina", "stock_zh_index_daily"], symbol=_sina_symbol(code))
            out = _normalize(df)
            out = out[(out["date"] >= to_date(s)) & (out["date"] <= to_date(e))]
        out["adj_factor"] = 1.0
        return out[BAR_COLUMNS].reset_index(drop=True)


class BarStore:
    def __init__(self, root: Path, source: BarSource | None = None):
        self.root = Path(root)
        self.source = source
        self.bars_dir = self.root / "bars"
        self.calendar_path = self.root / "calendar.parquet"

    # ---- paths ----
    def _path(self, code: str) -> Path:
        return self.bars_dir / f"{code.replace('.', '_')}.parquet"

    def has(self, code: str) -> bool:
        return self._path(code).exists()

    # ---- read ----
    def read(self, code: str) -> pd.DataFrame:
        path = self._path(code)
        if not path.exists():
            return pd.DataFrame(columns=BAR_COLUMNS)
        df = pd.read_parquet(path)
        df["date"] = [to_date(x) for x in df["date"]]
        return df.sort_values("date").reset_index(drop=True)

    def get(
        self,
        code: str,
        *,
        start: date | str | None = None,
        end: date | str | None = None,
        as_of: date | str | None = None,
        name: str | None = None,
        with_limits: bool = True,
    ) -> pd.DataFrame:
        """读日线。as_of：只返回 date <= as_of（防未来函数）。

        附加列：adj_close/adj_open（后复权价），涨跌停标记（with_limits）。
        """
        df = self.read(code)
        if df.empty:
            return df
        if with_limits:
            df = annotate_limits(df, code, name=name)  # 用全量历史算前收，再裁剪
        df["adj_open"] = df["open"] * df["adj_factor"]
        df["adj_close"] = df["close"] * df["adj_factor"]
        bounds = [to_date(x) for x in (end, as_of) if x]
        hi = min(bounds) if bounds else None
        if start:
            df = df[df["date"] >= to_date(start)]
        if hi:
            df = df[df["date"] <= hi]
        return df.reset_index(drop=True)

    def calendar(self) -> TradingCalendar:
        days: set[date] = set()
        if self.calendar_path.exists():
            days |= set(TradingCalendar.load(self.calendar_path).days)
        bench = self.read(BENCHMARK)
        if not bench.empty:
            days |= set(bench["date"])
        if not days:
            raise RuntimeError("no calendar yet: run `luckycat data sync` first")
        return TradingCalendar(days)

    # ---- write ----
    def write(self, code: str, df: pd.DataFrame) -> None:
        self.bars_dir.mkdir(parents=True, exist_ok=True)
        out = df[BAR_COLUMNS].copy()
        out["date"] = pd.to_datetime(out["date"])
        out.to_parquet(self._path(code), index=False)

    def sync_calendar(self) -> TradingCalendar:
        assert self.source is not None, "BarStore has no source"
        cal = TradingCalendar(self.source.fetch_calendar())
        cal.save(self.calendar_path)
        return cal

    def sync(self, code: str, *, start: date | None = None, end: date | None = None) -> int:
        """增量同步：只拉最后一根之后的数据。返回新增行数。

        若新拉到的重叠日复权因子与已存不一致（极少见，数据商修订），整段重拉。
        """
        assert self.source is not None, "BarStore has no source"
        end = end or datetime.now(TZ).date()
        old = self.read(code)
        if old.empty:
            new = self.source.fetch(code, start or DEFAULT_START, end)
            self.write(code, new)
            return len(new)
        last = old["date"].iloc[-1]
        if last >= end:
            return 0
        # 多拉一根做重叠校验
        new = self.source.fetch(code, last, end)
        if new.empty:
            return 0
        overlap = new[new["date"] == last]
        if not overlap.empty:
            f_old = float(old["adj_factor"].iloc[-1])
            f_new = float(overlap["adj_factor"].iloc[0])
            if abs(f_old - f_new) > 1e-4 * max(1.0, abs(f_old)):
                full = self.source.fetch(code, old["date"].iloc[0], end)
                self.write(code, full)
                return len(full) - len(old)
        add = new[new["date"] > last]
        if add.empty:
            return 0
        merged = pd.concat([old[BAR_COLUMNS], add[BAR_COLUMNS]], ignore_index=True)
        self.write(code, merged)
        return len(add)

    def suspended_days(self, code: str, cal: TradingCalendar, start, end) -> list[date]:
        """日历内有、日线里没有 → 停牌（只统计首根日线之后的区间）。"""
        df = self.read(code)
        if df.empty:
            return []
        have = set(df["date"])
        lo = max(to_date(start), df["date"].iloc[0])
        return [d for d in cal.between(lo, end) if d not in have]
