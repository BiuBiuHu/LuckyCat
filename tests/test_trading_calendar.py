"""交易日历：AkShare 接口改名兼容、失败重试、兜底规则（不触网）。"""

from __future__ import annotations

import sys
import types
import unittest
from unittest.mock import patch

from luckycat import trading_calendar as tc


class FakeFrame:
    def __init__(self, dates):
        self.columns = ["trade_date"]
        self._dates = dates

    def __getitem__(self, col):
        return self

    def astype(self, _):
        return self

    def tolist(self):
        return list(self._dates)


class TestTradingCalendar(unittest.TestCase):
    def setUp(self):
        tc._CALENDAR_CACHE.clear()

    def tearDown(self):
        tc._CALENDAR_CACHE.clear()

    def test_prefers_renamed_akshare_function(self):
        fake = types.SimpleNamespace(
            calendar_trade_date_hist_sina=lambda: FakeFrame(["2026-12-01", "2026-12-02"]),
        )
        with patch.dict(sys.modules, {"akshare": fake}):
            self.assertEqual(
                tc._fetch_trade_dates(2026), frozenset({"2026-12-01", "2026-12-02"})
            )
            self.assertIsNone(tc._fetch_trade_dates(2027))

    def test_old_akshare_name_still_works(self):
        fake = types.SimpleNamespace(
            tool_trade_date_hist_sina=lambda: FakeFrame(["20261202"]),
        )
        with patch.dict(sys.modules, {"akshare": fake}):
            self.assertEqual(tc._fetch_trade_dates(2026), frozenset({"2026-12-02"}))

    def test_calendar_decides_when_available(self):
        with patch.object(tc, "_fetch_trade_dates", return_value=frozenset({"2026-12-02"})) as m:
            self.assertTrue(tc.is_trading_day("2026-12-02"))
            self.assertFalse(tc.is_trading_day("2026-12-03"))
            self.assertEqual(m.call_count, 1)

    def test_fallback_weekday_and_holidays(self):
        with patch.object(tc, "_fetch_trade_dates", return_value=None):
            self.assertTrue(tc.is_trading_day("2026-12-02"))
            self.assertFalse(tc.is_trading_day("2026-12-05"))
            self.assertFalse(tc.is_trading_day("2026-10-01"))
            self.assertFalse(tc.is_trading_day("2027-01-01"))

    def test_failure_is_retried_after_ttl(self):
        results = [None, frozenset({"2026-12-02"})]
        clock = [1000.0]
        with patch.object(tc, "_fetch_trade_dates", side_effect=lambda y: results.pop(0)) as m, patch.object(
            tc.time, "monotonic", lambda: clock[0]
        ):
            self.assertIsNone(tc._akshare_trade_dates(2026))
            self.assertIsNone(tc._akshare_trade_dates(2026))
            self.assertEqual(m.call_count, 1)
            clock[0] += tc._FAILED_TTL_SEC + 1
            self.assertEqual(tc._akshare_trade_dates(2026), frozenset({"2026-12-02"}))
            clock[0] += 10 * tc._FAILED_TTL_SEC
            self.assertEqual(tc._akshare_trade_dates(2026), frozenset({"2026-12-02"}))
            self.assertEqual(m.call_count, 2)


if __name__ == "__main__":
    unittest.main()
