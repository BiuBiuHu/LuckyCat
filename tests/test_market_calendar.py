from datetime import date

import pandas as pd
import pytest

from a_share_data.calendar import TradingCalendar, to_date


def test_to_date_formats():
    assert to_date("2026-12-10") == date(2026, 12, 10)
    assert to_date("20261210") == date(2026, 12, 10)
    assert to_date(pd.Timestamp("2026-12-10 15:00")) == date(2026, 12, 10)
    assert to_date("2026-12-10T15:30:00+08:00") == date(2026, 12, 10)


def test_navigation():
    cal = TradingCalendar(["2026-12-07", "2026-12-08", "2026-12-10", "2026-12-11"])
    assert cal.is_trading_day("2026-12-08")
    assert not cal.is_trading_day("2026-12-09")
    assert cal.next_trading_day("2026-12-08") == date(2026, 12, 10)
    assert cal.next_trading_day("2026-12-09") == date(2026, 12, 10)
    assert cal.next_trading_day("2026-12-10", strict=False) == date(2026, 12, 10)
    assert cal.next_trading_day("2026-12-11") is None
    assert cal.prev_trading_day("2026-12-10") == date(2026, 12, 8)
    assert cal.prev_trading_day("2026-12-09") == date(2026, 12, 8)
    assert cal.prev_trading_day("2026-12-07") is None
    assert cal.offset("2026-12-07", 2) == date(2026, 12, 10)
    assert cal.offset("2026-12-07", 9) is None
    assert cal.between("2026-12-08", "2026-12-10") == [date(2026, 12, 8), date(2026, 12, 10)]
    with pytest.raises(ValueError):
        cal.offset("2026-12-09", 1)


def test_save_load(tmp_path):
    cal = TradingCalendar(["2026-12-07", "2026-12-08"])
    p = tmp_path / "cal.parquet"
    cal.save(p)
    assert TradingCalendar.load(p).days == cal.days
