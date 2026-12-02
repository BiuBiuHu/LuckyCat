"""盘中盯盘：时段判断、规则触发、去重与推送（不触网、不读真实密钥）。"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import yaml

from a_share_data import realtime
from luckycat import alerts, notify, paths
from luckycat import intraday_watch as iw
from luckycat.schema import DISCLAIMER

TZ = timezone(timedelta(hours=8))
DAY = date(2026, 12, 2)  # 周三
TODAY = DAY.isoformat()


def at(hh: int, mm: int, ss: int = 0, *, day: date = DAY) -> datetime:
    return datetime(day.year, day.month, day.day, hh, mm, ss, tzinfo=TZ)


def weekday_only(d: date) -> bool:
    return d.weekday() < 5


def quote(
    last: float,
    prev_close: float,
    *,
    vr: float | None = 1.0,
    limit_down: float | None = None,
    limit_up: float | None = None,
    when: datetime | None = None,
) -> dict:
    return {
        "name": "测试",
        "last": last,
        "prev_close": prev_close,
        "chg_pct": round((last / prev_close - 1) * 100, 2),
        "volume_ratio": vr,
        "limit_down": limit_down,
        "limit_up": limit_up,
        "quote_time": (when or at(10, 0)).strftime("%Y-%m-%dT%H:%M:%S%z"),
        "source": "test",
    }


class EnvCase(unittest.TestCase):
    def setUp(self):
        self._env = os.environ.copy()
        for k in list(os.environ):
            if k.startswith(("WATCH_", "WECHAT_", "LLM_", "DEEPSEEK_", "DASHSCOPE_")):
                os.environ.pop(k, None)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._env)


class TestSession(EnvCase):
    def test_in_session_boundaries(self):
        self.assertFalse(iw.in_session(at(9, 29, 59)))
        self.assertTrue(iw.in_session(at(9, 30)))
        self.assertTrue(iw.in_session(at(11, 30)))
        self.assertFalse(iw.in_session(at(11, 30, 1)))
        self.assertFalse(iw.in_session(at(12, 15)))
        self.assertTrue(iw.in_session(at(13, 0)))
        self.assertTrue(iw.in_session(at(15, 0)))
        self.assertFalse(iw.in_session(at(15, 0, 1)))

    def test_session_uses_beijing_time(self):
        utc = datetime(2026, 12, 2, 2, 0, tzinfo=timezone.utc)  # 北京时间 10:00
        self.assertTrue(iw.in_session(utc))
        self.assertTrue(iw.in_session(datetime(2026, 12, 2, 10, 0)))  # 无时区按北京时间
        self.assertFalse(iw.in_session(datetime(2026, 12, 2, 10, 0, tzinfo=timezone.utc)))

    def test_watch_time_needs_trading_day(self):
        self.assertTrue(iw.is_watch_time(at(10, 0), trading_day=lambda d: True))
        self.assertFalse(iw.is_watch_time(at(10, 0), trading_day=lambda d: False))
        self.assertFalse(iw.is_watch_time(at(12, 0), trading_day=lambda d: True))
        saturday = at(10, 0, day=date(2026, 12, 5))
        self.assertFalse(iw.is_watch_time(saturday, trading_day=weekday_only))

    def test_day_ticks_five_minutes(self):
        ticks = iw.day_ticks(DAY, 300)
        self.assertEqual(len(ticks), 50)
        self.assertEqual(ticks[0], at(9, 30))
        self.assertIn(at(11, 30), ticks)
        self.assertIn(at(13, 0), ticks)
        self.assertEqual(ticks[-1], at(15, 0))
        self.assertNotIn(at(12, 0), ticks)

    def test_next_tick(self):
        nt = lambda now, sec=300: iw.next_tick(now, sec, trading_day=weekday_only)  # noqa: E731
        self.assertEqual(nt(at(8, 0)), at(9, 30))
        self.assertEqual(nt(at(10, 2)), at(10, 5))
        self.assertEqual(nt(at(10, 5)), at(10, 10))
        self.assertEqual(nt(at(11, 30)), at(13, 0))
        self.assertEqual(nt(at(12, 10)), at(13, 0))
        self.assertEqual(nt(at(15, 0)), at(9, 30, day=date(2026, 12, 3)))
        friday_close = at(15, 0, day=date(2026, 12, 4))
        self.assertEqual(nt(friday_close), at(9, 30, day=date(2026, 12, 7)))
        self.assertEqual(nt(at(10, 2, 30), 60), at(10, 3))
        self.assertIsNone(iw.next_tick(at(10, 0), 300, trading_day=lambda d: False))

    def test_config_from_env(self):
        self.assertEqual(iw.load_config().interval_sec, 300)
        self.assertTrue(iw.load_config().enabled)
        os.environ["WATCH_INTERVAL_SEC"] = "60"
        os.environ["WATCH_ENABLED"] = "0"
        os.environ["WATCH_LLM_DAILY_MAX"] = "3"
        cfg = iw.load_config()
        self.assertEqual(cfg.interval_sec, 60)
        self.assertFalse(cfg.enabled)
        self.assertEqual(cfg.llm_daily_max, 3)
        os.environ["WATCH_INTERVAL_SEC"] = "5"
        self.assertEqual(iw.load_config().interval_sec, 30)
        os.environ["WATCH_INTERVAL_SEC"] = "abc"
        self.assertEqual(iw.load_config().interval_sec, 300)


class TestRules(EnvCase):
    cfg = iw.WatchConfig()
    pos = {"code": "600000.SH", "name": "浦发", "cost": 10.0, "shares": 100}
    levels = {"stop_loss": 9.2, "stop_source": "信号卡", "band_low": 9.8, "band_high": 10.2}

    def rules(self, q, *, pos=None, levels=None, now=None):
        trigs = iw.evaluate_position(
            pos or self.pos, q, levels or self.levels, self.cfg, now=now or at(10, 0)
        )
        return {t["rule"]: t for t in trigs}

    def test_quiet_day_no_trigger(self):
        self.assertEqual(self.rules(quote(10.05, 10.0)), {})

    def test_stop_loss_is_hard_sell(self):
        got = self.rules(quote(9.2, 9.5))
        self.assertEqual(got["stop_loss"]["level"], "hard")
        self.assertEqual(got["stop_loss"]["action"], "卖出")
        self.assertNotIn("stop_loss", self.rules(quote(9.21, 9.5)))

    def test_stop_loss_levels_prefer_card_then_cost(self):
        card = {"stop_loss": 9.5, "price_band": {"low": 9.8, "high": 10.2}}
        self.assertEqual(iw.reference_levels(self.pos, card, self.cfg)["stop_loss"], 9.5)
        fallback = iw.reference_levels(self.pos, None, self.cfg)
        self.assertEqual(fallback["stop_loss"], 9.2)
        self.assertIn("成本", fallback["stop_source"])
        self.assertIsNone(iw.reference_levels({"code": "x"}, {}, self.cfg)["stop_loss"])

    def test_day_drop_threshold_by_board(self):
        self.assertIn("day_drop", self.rules(quote(9.48, 10.0)))  # −5.2%
        self.assertNotIn("day_drop", self.rules(quote(9.52, 10.0)))  # −4.8%
        gem = {"code": "300001.SZ", "cost": 5.0}
        lv = {"stop_loss": None, "band_low": None, "band_high": None}
        self.assertNotIn("day_drop", self.rules(quote(9.48, 10.0), pos=gem, levels=lv))
        got = self.rules(quote(9.25, 10.0), pos=gem, levels=lv)  # −7.5%
        self.assertEqual(got["day_drop"]["level"], "medium")
        self.assertEqual(got["day_drop"]["action"], "减仓")

    def test_volume_drop_needs_ratio_and_warmup(self):
        q = quote(9.65, 10.0, vr=2.5)  # −3.5%，量比 2.5
        self.assertIn("volume_drop", self.rules(q))
        self.assertNotIn("volume_drop", self.rules(q, now=at(9, 35)))
        self.assertNotIn("volume_drop", self.rules(quote(9.65, 10.0, vr=1.5)))
        self.assertNotIn("volume_drop", self.rules(quote(9.65, 10.0, vr=None)))

    def test_limit_down_is_hard(self):
        got = self.rules(quote(9.0, 10.0, limit_down=9.0))
        self.assertEqual(got["limit_down"]["level"], "hard")

    def test_upside_is_info_only(self):
        got = self.rules(quote(11.0, 10.0, vr=3.0, limit_up=11.0))
        self.assertTrue({"limit_up", "day_surge", "volume_up", "band_high"} <= set(got))
        self.assertTrue(all(t["level"] == "info" for t in got.values()))
        self.assertIsNone(iw.strongest_action(list(got.values())))

    def test_band_low_is_info(self):
        got = self.rules(quote(9.75, 10.0))
        self.assertEqual(got["band_low"]["level"], "info")
        self.assertIsNone(got["band_low"]["action"])

    def test_strongest_action(self):
        trigs = list(self.rules(quote(9.1, 10.0, vr=2.5)).values())
        self.assertEqual(iw.strongest_action(trigs), "卖出")

    def test_sector_rules(self):
        s = {"name": "半导体", "proxy": "512480.SH", "related": []}
        rules = lambda q: {  # noqa: E731
            t["rule"] for t in iw.evaluate_sector(s, q, self.cfg, now=at(10, 0))
        }
        self.assertEqual(rules(quote(0.965, 1.0)), {"sector_drop"})
        self.assertEqual(rules(quote(1.035, 1.0, vr=2.2)), {"sector_surge", "sector_volume"})
        self.assertEqual(rules(quote(0.99, 1.0)), set())

    def test_normalize_review(self):
        self.assertEqual(
            iw.normalize_review({"action": "减仓", "confidence": "中", "reason": "破位"}, hard=False)[
                "action"
            ],
            "减仓",
        )
        floored = iw.normalize_review({"action": "持有"}, hard=True)
        self.assertEqual(floored["action"], "减仓")
        self.assertTrue(floored["floored"])
        self.assertEqual(iw.normalize_review({"action": "持有"}, hard=False)["action"], "持有")
        self.assertIsNone(iw.normalize_review({"action": "买入"}, hard=False))
        self.assertIsNone(iw.normalize_review({"action": "加仓"}, hard=False))
        self.assertIsNone(iw.normalize_review("卖出", hard=False))
        bad = iw.normalize_review({"action": "卖出", "reason": "明天必涨先卖"}, hard=False)
        self.assertEqual(bad["reason"], "")


class FakeWeChat:
    """替身微信通道：results 依次作为返回值，用完后一直成功。"""

    sent: list[tuple[str, str]] = []
    results: list[dict] = []
    is_configured = True

    def configured(self) -> bool:
        return type(self).is_configured

    def send_text(self, text: str, *, title: str | None = None) -> dict:
        cls = type(self)
        if not cls.is_configured:
            return {"ok": False, "skipped": True, "reason": "未配置 WECHAT_PUSH_PROVIDER"}
        cls.sent.append((title or "", text))
        if cls.results:
            return cls.results.pop(0)
        return {"ok": True, "skipped": False, "provider": "fake"}


class PipelineCase(EnvCase):
    A = "600000.SH"  # 主板，成本 10，信号卡止损 9.2、价位区间 9.8-10.2
    B = "300001.SZ"  # 创业板，成本 20，无信号卡 → 止损兜底 18.4

    def setUp(self):
        super().setUp()
        self._tmp = tempfile.TemporaryDirectory()
        root = Path(self._tmp.name)
        configs, internal, signals, boards = (
            root / "configs",
            root / "internal",
            root / "signals",
            root / "boards",
        )
        for d in (configs, internal, signals / "600000_SH", boards):
            d.mkdir(parents=True)
        (configs / "portfolio.yaml").write_text(
            yaml.safe_dump(
                {
                    "positions": [
                        {"code": self.A, "name": "浦发", "shares": 100, "cost": 10.0},
                        {"code": self.B, "name": "特锐德", "shares": 100, "cost": 20.0},
                    ]
                },
                allow_unicode=True,
            ),
            encoding="utf-8",
        )
        (configs / "watchlist.yaml").write_text(
            yaml.safe_dump(
                {"sectors": [{"name": "银行", "proxy": "512800.SH", "related": [self.A]}]},
                allow_unicode=True,
            ),
            encoding="utf-8",
        )
        (signals / "600000_SH" / "2026-12-01.json").write_text(
            json.dumps(
                {
                    "code": self.A,
                    "name": "浦发",
                    "as_of": "2026-12-01",
                    "action": "持有",
                    "in_portfolio": True,
                    "stop_loss": 9.2,
                    "price_band": {"low": 9.8, "high": 10.2},
                    "liquidity_gate": "绿",
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        self._patches = [
            patch.object(paths, "CONFIGS", configs),
            patch.object(paths, "INTERNAL", internal),
            patch.object(paths, "PORTFOLIO", configs / "portfolio.yaml"),
            patch.object(paths, "PORTFOLIO_EXAMPLE", configs / "portfolio.example.yaml"),
            patch.object(paths, "SIGNALS", signals),
            patch.object(paths, "PORTFOLIO_BOARDS", boards),
            patch.object(iw, "is_trading_day", weekday_only),
            patch.object(iw, "WeChatChannel", FakeWeChat),
            patch.object(iw, "wechat_configured", lambda: FakeWeChat.is_configured),
            patch.object(iw, "_llm_ready", lambda: self.llm_ready),
        ]
        for p in self._patches:
            p.start()
        FakeWeChat.sent = []
        FakeWeChat.results = []
        FakeWeChat.is_configured = True
        self.llm_ready = False
        self.reviews: list[dict] = []
        self.review_result: object = {"action": "减仓", "confidence": "中", "reason": "放量下跌"}
        self.gate = "绿"
        self.fetches = 0

    def tearDown(self):
        for p in reversed(self._patches):
            p.stop()
        self._tmp.cleanup()
        super().tearDown()

    def reviewer(self, ctx, cfg):
        self.reviews.append(ctx)
        if isinstance(self.review_result, Exception):
            raise self.review_result
        return self.review_result

    def run_tick(self, now, quotes, **kw):
        def fetch(codes):
            self.fetches += 1
            got = {c: quotes[c] for c in codes if c in quotes}
            return {
                "quotes": got,
                "errors": {c: "无有效报价" for c in codes if c not in got},
            }

        kw.setdefault("cfg", iw.WatchConfig())
        return iw.run_once(
            now=now,
            quote_fetcher=fetch,
            gate_fetcher=lambda: {"liquidity_gate": self.gate, "gate_note": "test"},
            reviewer=self.reviewer,
            **kw,
        )

    def calm(self):
        return {self.A: quote(10.0, 10.0), self.B: quote(20.0, 20.0)}

    def intraday(self, kind=None):
        items = alerts.load_intraday_alerts(TODAY)
        return [x for x in items if kind is None or x.get("kind") == kind]


class TestRunGuards(PipelineCase):
    def test_skips_outside_session(self):
        out = self.run_tick(at(12, 0), self.calm())
        self.assertTrue(out["skipped"])
        self.assertEqual(self.fetches, 0)
        self.assertEqual(out["next_run_at"], "2026-12-02T13:00:00+0800")

    def test_skips_non_trading_day(self):
        out = self.run_tick(at(10, 0, day=date(2026, 12, 5)), self.calm())
        self.assertTrue(out["skipped"])
        self.assertEqual(self.fetches, 0)

    def test_disabled_switch(self):
        out = self.run_tick(at(10, 0), self.calm(), cfg=iw.WatchConfig(enabled=False))
        self.assertTrue(out["skipped"])
        self.assertEqual(self.fetches, 0)

    def test_force_runs_outside_session(self):
        out = self.run_tick(at(20, 0), self.calm(), force=True)
        self.assertFalse(out["skipped"])
        self.assertEqual(self.fetches, 1)
        self.assertEqual(len(out["positions"]), 2)

    def test_quiet_tick_no_alert_no_model(self):
        self.llm_ready = True
        out = self.run_tick(at(10, 0), self.calm())
        self.assertTrue(out["ok"])
        self.assertEqual((out["new_triggers"], out["llm_calls"]), (0, 0))
        self.assertEqual(self.reviews, [])
        self.assertEqual(self.intraday(), [])
        self.assertEqual(FakeWeChat.sent, [])

    def test_all_quotes_failed_is_not_ok(self):
        out = self.run_tick(at(10, 0), {})
        self.assertFalse(out["ok"])
        self.assertTrue(out["errors"])
        self.assertFalse(iw.status(now=at(10, 1))["last_run_ok"])

    def test_stale_quote_skipped(self):
        stale = quote(9.0, 10.0, when=at(15, 0, day=date(2026, 12, 1)))
        out = self.run_tick(at(10, 0), {self.A: stale, self.B: quote(20.0, 20.0)})
        self.assertEqual(self.intraday("sell"), [])
        self.assertTrue(any("非当日" in e for e in out["errors"]))


class TestAlertsAndDedupe(PipelineCase):
    def drop_a(self, last=9.1):
        return {self.A: quote(last, 10.0), self.B: quote(20.0, 20.0)}

    def test_alert_written_when_wechat_unconfigured(self):
        FakeWeChat.is_configured = False
        out = self.run_tick(at(10, 0), self.drop_a())
        self.assertTrue(out["ok"])
        self.assertFalse(out["wechat_configured"])
        sells = self.intraday("sell")
        self.assertEqual(len(sells), 1)
        self.assertEqual(sells[0]["action"], "卖出")
        self.assertEqual(sells[0]["dedupe_key"], f"{TODAY}:{self.A}:卖出")
        self.assertEqual(sells[0]["judged_by"], "rule")
        self.assertTrue(sells[0]["push"]["skipped"])
        self.assertEqual(sells[0]["disclaimer"], DISCLAIMER)
        self.assertEqual(notify.load_dedupe(), set())
        self.assertEqual(FakeWeChat.sent, [])

    def test_same_action_not_repeated_same_day(self):
        self.llm_ready = True
        self.review_result = {"action": "卖出", "confidence": "高", "reason": "跌破止损"}
        for i, minute in enumerate((0, 5, 10)):
            out = self.run_tick(at(10, minute), self.drop_a(9.1 - i * 0.05))
            self.assertTrue(out["ok"])
        self.assertEqual(len(FakeWeChat.sent), 1)
        self.assertEqual(len(self.intraday("sell")), 1)
        self.assertEqual(len(self.reviews), 1)
        self.assertEqual(notify.load_dedupe(), {f"{TODAY}:{self.A}:卖出"})
        st = iw.status(now=at(10, 11))
        self.assertEqual(st["today"]["alerts"], 1)
        self.assertEqual(st["today"]["pushes"], 1)
        self.assertEqual(st["today"]["runs"], 3)

    def test_shares_dedupe_key_with_daily_push(self):
        notify.save_dedupe({f"{TODAY}:{self.A}:卖出"})
        self.run_tick(at(10, 0), self.drop_a())
        self.assertEqual(FakeWeChat.sent, [])
        sells = self.intraday("sell")
        self.assertEqual(len(sells), 1)
        self.assertEqual(sells[0]["push"]["reason"], "同日已推送")

    def test_escalation_reduce_then_sell(self):
        self.run_tick(at(10, 0), self.drop_a(9.45))  # −5.5%，未破止损 → 减仓
        self.assertEqual([x["action"] for x in self.intraday("sell")], ["减仓"])
        self.run_tick(at(10, 5), self.drop_a(9.44))  # 同一规则，不重复
        self.assertEqual(len(FakeWeChat.sent), 1)
        self.run_tick(at(10, 10), self.drop_a(9.1))  # 跌破止损 → 升级为卖出
        self.assertEqual([x["action"] for x in self.intraday("sell")], ["减仓", "卖出"])
        self.assertEqual(len(FakeWeChat.sent), 2)
        self.assertIn("盘中卖出提醒", FakeWeChat.sent[1][0])
        self.run_tick(at(10, 15), self.drop_a(9.0))
        self.assertEqual(len(FakeWeChat.sent), 2)

    def test_sell_then_weaker_rule_does_not_push_reduce(self):
        self.run_tick(at(10, 0), {self.A: quote(9.1, 9.3), self.B: quote(20.0, 20.0)})
        self.assertEqual([x["action"] for x in self.intraday("sell")], ["卖出"])
        # 价格回到止损位上方，只剩 day_drop（减仓级）：当日已有更强的卖出提醒，不再推减仓
        self.run_tick(at(10, 5), self.drop_a(9.45))
        self.assertEqual(len(FakeWeChat.sent), 1)
        self.assertEqual([x["action"] for x in self.intraday("sell")], ["卖出"])
        self.assertEqual(iw.status(now=at(10, 6))["today"]["alerts"], 1)
        self.assertEqual(notify.load_dedupe(), {f"{TODAY}:{self.A}:卖出"})

    def test_buy_side_never_pushed(self):
        self.llm_ready = True
        up = {
            self.A: quote(11.0, 10.0, vr=3.0, limit_up=11.0),
            self.B: quote(22.0, 20.0, vr=3.0),
        }
        out = self.run_tick(at(10, 0), up)
        self.assertEqual(FakeWeChat.sent, [])
        self.assertEqual(self.reviews, [])
        self.assertEqual(out["alerts"], [])
        self.assertEqual(self.intraday("sell"), [])
        notes = self.intraday("info")
        self.assertTrue(notes)
        self.assertTrue(all(n["action"] is None and n["push"] is None for n in notes))
        self.assertEqual(out["new_triggers"], 0)

    def test_notify_off_only_writes_alert(self):
        self.run_tick(at(10, 0), self.drop_a(), notify=False)
        self.assertEqual(FakeWeChat.sent, [])
        self.assertEqual(len(self.intraday("sell")), 1)

    def test_failed_push_retried_next_tick(self):
        FakeWeChat.results = [{"ok": False, "skipped": False, "error": "HTTP 500"}]
        self.run_tick(at(10, 0), self.drop_a())
        self.assertEqual(notify.load_dedupe(), set())
        self.assertFalse(self.intraday("sell")[0]["push"]["ok"])
        self.run_tick(at(10, 5), self.drop_a())
        self.assertEqual(len(FakeWeChat.sent), 2)
        self.assertEqual(len(self.intraday("sell")), 1)
        self.assertTrue(self.intraday("sell")[0]["push"]["ok"])
        self.assertEqual(notify.load_dedupe(), {f"{TODAY}:{self.A}:卖出"})
        self.run_tick(at(10, 10), self.drop_a())
        self.assertEqual(len(FakeWeChat.sent), 2)

    def test_failed_push_gives_up_after_max_attempts(self):
        FakeWeChat.results = [{"ok": False, "error": "HTTP 500"} for _ in range(10)]
        for minute in (0, 5, 10, 15, 20):
            self.run_tick(at(10, minute), self.drop_a())
        self.assertEqual(len(FakeWeChat.sent), 3)

    def test_daily_write_alerts_keeps_intraday(self):
        self.run_tick(at(10, 0), self.drop_a())
        alerts.write_alerts({"as_of": TODAY, "signals": {}, "liquidity_gate": "绿"})
        data = alerts.load_alerts(TODAY)
        self.assertIn("changes", data)
        self.assertEqual(len([x for x in data["intraday"] if x["kind"] == "sell"]), 1)

    def test_counters_reset_next_day(self):
        self.run_tick(at(10, 0), self.drop_a())
        nxt = date(2026, 12, 3)
        st = iw.status(now=at(9, 0, day=nxt))
        self.assertEqual(st["triggers_today"], 0)
        self.assertEqual(st["today"]["alerts"], 0)
        self.assertEqual(st["last_run_at"], "2026-12-02T10:00:00+0800")
        tomorrow = quote(9.1, 9.3, when=at(10, 0, day=nxt))
        self.run_tick(at(10, 0, day=nxt), {self.A: tomorrow})
        self.assertEqual(len(FakeWeChat.sent), 2)

    def test_push_message_content(self):
        self.run_tick(at(10, 0), self.drop_a())
        title, text = FakeWeChat.sent[0]
        self.assertIn("盘中卖出提醒", title)
        for needle in ("浦发", self.A, "止损：9.2", "跌破止损位", "2026-12-02 10:00", DISCLAIMER):
            self.assertIn(needle, text)
        for word in ("买入", "加仓", "必涨", "稳赚"):
            self.assertNotIn(word, text.replace("当日买入的部分当日不可卖出", ""))

    def test_push_result_masks_token(self):
        os.environ["WECHAT_PUSH_TOKEN"] = "SCT_SECRET_TOKEN"
        safe = iw._safe_push_result(
            {"ok": False, "error": "bad url https://sctapi.ftqq.com/SCT_SECRET_TOKEN.send"}
        )
        self.assertNotIn("SCT_SECRET_TOKEN", json.dumps(safe))


class TestModelReview(PipelineCase):
    def setUp(self):
        super().setUp()
        self.llm_ready = True

    def both_drop(self):
        return {self.A: quote(9.45, 10.0), self.B: quote(18.5, 20.0)}  # −5.5% / −7.5%

    def test_model_confirms_and_reason_used(self):
        self.review_result = {"action": "减仓", "confidence": "中", "reason": "急跌且量比偏高"}
        out = self.run_tick(at(10, 0), {self.A: quote(9.45, 10.0), self.B: quote(20.0, 20.0)})
        self.assertEqual(out["llm_calls"], 1)
        item = self.intraday("sell")[0]
        self.assertEqual((item["action"], item["judged_by"]), ("减仓", "llm"))
        self.assertEqual(item["reason"], "急跌且量比偏高")
        ctx = self.reviews[0]
        self.assertEqual(ctx["code"], self.A)
        self.assertEqual(ctx["allowed_actions"], ["卖出", "减仓", "持有"])
        self.assertEqual(ctx["levels"]["stop_loss"], 9.2)

    def test_daily_cap(self):
        cfg = iw.WatchConfig(llm_daily_max=1)
        out = self.run_tick(at(10, 0), self.both_drop(), cfg=cfg)
        self.assertEqual(len(self.reviews), 1)
        self.assertEqual(out["llm_calls"], 1)
        by = {x["code"]: x for x in self.intraday("sell")}
        self.assertEqual(sorted(x["judged_by"] for x in by.values()), ["llm", "rule"])
        capped = next(x for x in by.values() if x["judged_by"] == "rule")
        self.assertIn("上限", capped["judge_note"])
        # 之后再出新规则也不再调模型
        self.run_tick(at(10, 5), {self.A: quote(9.1, 10.0), self.B: quote(18.0, 20.0)}, cfg=cfg)
        self.assertEqual(len(self.reviews), 1)
        self.assertEqual(iw.status(now=at(10, 6))["llm_calls_today"], 1)

    def test_hard_trigger_takes_budget_first(self):
        cfg = iw.WatchConfig(llm_daily_max=1)
        # A 只是急跌（中等），B 跌破兜底止损 18.4（硬触发）
        self.run_tick(at(10, 0), {self.A: quote(9.45, 10.0), self.B: quote(18.3, 19.0)}, cfg=cfg)
        self.assertEqual([c["code"] for c in self.reviews], [self.B])

    def test_model_hold_suppresses_medium_push(self):
        self.review_result = {"action": "持有", "confidence": "低", "reason": "跟随板块回调"}
        out = self.run_tick(at(10, 0), {self.A: quote(9.45, 10.0), self.B: quote(20.0, 20.0)})
        self.assertEqual(FakeWeChat.sent, [])
        self.assertEqual(out["alerts"], [])
        self.assertEqual(self.intraday("sell"), [])
        self.assertEqual(self.intraday("review")[0]["action"], "持有")
        self.run_tick(at(10, 5), {self.A: quote(9.44, 10.0), self.B: quote(20.0, 20.0)})
        self.assertEqual(len(self.reviews), 1)

    def test_hard_trigger_not_downgraded_by_model(self):
        self.review_result = {"action": "持有", "confidence": "高", "reason": "看好"}
        self.run_tick(at(10, 0), {self.A: quote(9.1, 9.3), self.B: quote(20.0, 20.0)})
        item = self.intraday("sell")[0]
        self.assertEqual(item["action"], "减仓")
        self.assertIn("硬触发", item["judge_note"])
        self.assertEqual(len(FakeWeChat.sent), 1)

    def test_model_buy_output_rejected(self):
        self.review_result = {"action": "加仓", "reason": "抄底"}
        self.run_tick(at(10, 0), {self.A: quote(9.45, 10.0), self.B: quote(20.0, 20.0)})
        item = self.intraday("sell")[0]
        self.assertEqual((item["action"], item["judged_by"]), ("减仓", "rule"))
        self.assertIn("不合规", item["judge_note"])

    def test_model_failure_falls_back_to_rule(self):
        self.review_result = TimeoutError("boom")
        out = self.run_tick(at(10, 0), {self.A: quote(9.1, 9.3), self.B: quote(20.0, 20.0)})
        self.assertTrue(out["ok"])
        item = self.intraday("sell")[0]
        self.assertEqual((item["action"], item["judged_by"]), ("卖出", "rule"))
        self.assertIn("TimeoutError", item["judge_note"])
        self.assertEqual(len(FakeWeChat.sent), 1)
        self.assertEqual(out["llm_calls"], 1)

    def test_medium_needs_model_when_push_without_llm_off(self):
        self.llm_ready = False
        cfg = iw.WatchConfig(push_without_llm=False)
        self.run_tick(at(10, 0), self.both_drop(), cfg=cfg)
        self.assertEqual(FakeWeChat.sent, [])
        self.assertEqual(self.intraday("sell"), [])
        self.run_tick(at(10, 5), {self.A: quote(9.1, 10.0), self.B: quote(18.5, 20.0)}, cfg=cfg)
        self.assertEqual([x["action"] for x in self.intraday("sell")], ["卖出"])

    def test_sector_note_reaches_review_context(self):
        q = {
            self.A: quote(9.45, 10.0),
            self.B: quote(20.0, 20.0),
            "512800.SH": quote(0.96, 1.0),
        }
        out = self.run_tick(at(10, 0), q)
        self.assertEqual(len(out["sectors"]), 1)
        self.assertTrue(self.reviews[0]["sector_notes"])
        sector_notes = [x for x in self.intraday("info") if x.get("scope") == "sector"]
        self.assertEqual(len(sector_notes), 1)
        self.run_tick(at(10, 5), q)
        self.assertEqual(
            len([x for x in self.intraday("info") if x.get("scope") == "sector"]), 1
        )


class TestGateAndStatus(PipelineCase):
    def test_gate_change_recorded_not_pushed(self):
        self.gate = "红"
        out = self.run_tick(at(10, 0), self.calm())
        self.assertIn("绿 → 红", out["gate_event"])
        gate_notes = [x for x in self.intraday("info") if x.get("scope") == "gate"]
        self.assertEqual(len(gate_notes), 1)
        self.assertIn("不压卖出", gate_notes[0]["text"])
        self.assertEqual(FakeWeChat.sent, [])
        out = self.run_tick(at(10, 5), self.calm())  # 未到复查间隔
        self.assertIsNone(out["gate_event"])
        out = self.run_tick(at(10, 35), self.calm())  # 复查，仍为红，不重复
        self.assertIsNone(out["gate_event"])
        self.assertEqual(out["liquidity_gate"], "红")

    def test_gate_unknown_is_ignored(self):
        self.gate = "数据不足"
        out = self.run_tick(at(10, 0), self.calm())
        self.assertIsNone(out["gate_event"])
        self.assertEqual(out["liquidity_gate"], "绿")

    def test_status_fields(self):
        st = iw.status(now=at(9, 0))
        self.assertIsNone(st["last_run_at"])
        self.assertEqual(st["next_run_at"], "2026-12-02T09:30:00+0800")
        self.assertFalse(st["loop_alive"])
        self.llm_ready = True
        self.run_tick(at(10, 0), {self.A: quote(9.1, 9.3), self.B: quote(20.0, 20.0)})
        with patch(
            "luckycat.follow_symbols.analysis_universe_codes",
            return_value=[self.A, self.B],
        ):
            st = iw.status(now=at(10, 1))
        self.assertEqual(st["last_run_at"], "2026-12-02T10:00:00+0800")
        self.assertTrue(st["last_run_ok"])
        self.assertEqual(st["next_run_at"], "2026-12-02T10:05:00+0800")
        self.assertEqual(st["triggers_today"], 1)
        self.assertEqual(st["llm_calls_today"], 1)
        self.assertEqual(st["llm_daily_max"], 10)
        self.assertTrue(st["in_session"])
        self.assertEqual(st["interval_sec"], 300)
        self.assertTrue(st["recent_alerts"])
        self.assertEqual(st["recent_alerts"][-1]["action"], "减仓")
        self.assertEqual(st["disclaimer"], DISCLAIMER)
        json.dumps(st)

    def test_status_when_disabled(self):
        os.environ["WATCH_ENABLED"] = "0"
        st = iw.status(now=at(10, 0))
        self.assertFalse(st["enabled"])
        self.assertIsNone(st["next_run_at"])

    def test_status_filters_alerts_to_universe(self):
        day_alerts = [
            {
                "id": "1",
                "kind": "intraday",
                "at": "2026-12-02T10:00:00+0800",
                "code": self.A,
                "name": "浦发",
                "action": "减仓",
                "level": "medium",
                "text": "in-universe",
            },
            {
                "id": "2",
                "kind": "intraday",
                "at": "2026-12-02T10:01:00+0800",
                "code": "999999.SH",
                "name": "烟雾",
                "action": "减仓",
                "level": "medium",
                "text": "smoke",
            },
            {
                "id": "3",
                "kind": "system",
                "at": "2026-12-02T10:02:00+0800",
                "code": None,
                "name": None,
                "action": None,
                "level": "info",
                "text": "heartbeat note",
            },
        ]
        with patch.object(iw, "load_intraday_alerts", return_value=day_alerts), patch(
            "luckycat.follow_symbols.analysis_universe_codes",
            return_value=[self.A, self.B],
        ):
            st = iw.status(now=at(10, 5))
            codes = {a.get("code") for a in st["recent_alerts"]}
            self.assertIn(self.A, codes)
            self.assertIn(None, codes)
            self.assertNotIn("999999.SH", codes)
            self.assertEqual(st["recent_alerts_unfiltered_count"], 3)
            self.assertEqual(st["recent_alerts_filtered_out"], 1)

            st_h = iw.status(now=at(10, 5), history=True)
            codes_h = {a.get("code") for a in st_h["recent_alerts"]}
            self.assertIn("999999.SH", codes_h)
            self.assertTrue(st_h["alerts_history"])

    def test_loop_runs_one_tick_and_writes_heartbeat(self):
        ticks = iter([at(10, 0)])
        calls: list[dict] = []
        with patch.object(iw, "next_tick", lambda *a, **k: next(ticks)), patch.object(
            iw._time, "sleep", lambda s: None
        ), patch.object(iw, "run_once", lambda **kw: calls.append(kw) or {"ok": True}), patch(
            "builtins.print"
        ):
            iw.run_loop(max_ticks=1)
        self.assertEqual(len(calls), 1)
        self.assertTrue(calls[0]["scheduled"])
        self.assertTrue((paths.INTERNAL / "watch" / "heartbeat.json").exists())


TENCENT_SAMPLE = (
    'v_sz002625="51~光启技术~002625~19.45~19.17~19.28~233565~111024~122531~19.43~10~19.42~101'
    "~19.41~54~19.40~53~19.39~4~19.45~12~19.46~208~19.47~43~19.48~16~19.49~132~~20261202112621"
    "~0.28~1.46~19.90~19.25~19.45/233565/457316321~233565~45732~1.08~104.71~~19.90~19.25~3.39"
    '~419.06~419.07~4.29~21.09~17.25~0.86~-189~19.58";\n'
    'v_sh000001="1~上证指数~000001~3662.45~3653.22~3650.00~1~1~1~0~0~0~0~0~0~0~0~0~0~0~0~0~0~0'
    "~0~0~0~0~0~~20261202113003~9.23~0.25~3670.00~3640.00~x~1~1~0.5~~~3670~3640~0.8~1~1~0~-1~-1"
    '~1.05~0~0";\n'
)
SINA_SAMPLE = (
    'var hq_str_sh688825="长鑫科技,39.780,39.270,39.510,40.580,39.210,39.460,39.510,180790134,'
    "7210060346.000,26991,39.460,31558,39.450,29881,39.440,9485,39.430,19021,39.420,1325,39.510,"
    '3880,39.520,11152,39.530,23675,39.540,13705,39.550,2026-12-02,11:26:18,00,";\n'
    'var hq_str_sz000000="";\n'
)


class TestRealtimeQuotes(unittest.TestCase):
    def test_vendor_symbol(self):
        self.assertEqual(realtime.vendor_symbol("002625.SZ"), "sz002625")
        self.assertEqual(realtime.vendor_symbol("513310.SH"), "sh513310")
        self.assertEqual(realtime.vendor_symbol("000001.SH"), "sh000001")
        self.assertEqual(realtime.vendor_symbol("600519"), "sh600519")
        self.assertEqual(realtime.vendor_symbol("300058"), "sz300058")

    def test_limit_pct(self):
        self.assertEqual(realtime.limit_pct("600000.SH"), 10)
        self.assertEqual(realtime.limit_pct("300058.SZ"), 20)
        self.assertEqual(realtime.limit_pct("688825.SH"), 20)
        self.assertEqual(realtime.limit_pct("600000.SH", "*ST 某某"), 5)

    def test_parse_tencent(self):
        got = realtime.parse_tencent(TENCENT_SAMPLE)
        q = got["sz002625"]
        self.assertEqual(q["name"], "光启技术")
        self.assertEqual((q["last"], q["prev_close"], q["chg_pct"]), (19.45, 19.17, 1.46))
        self.assertEqual((q["limit_up"], q["limit_down"], q["volume_ratio"]), (21.09, 17.25, 0.86))
        self.assertEqual(q["quote_time"], "2026-12-02T11:26:21+0800")
        idx = got["sh000001"]
        self.assertIsNone(idx["limit_down"])
        self.assertEqual(idx["volume_ratio"], 1.05)

    def test_parse_sina(self):
        got = realtime.parse_sina(SINA_SAMPLE)
        self.assertEqual(set(got), {"sh688825"})
        q = got["sh688825"]
        self.assertEqual((q["last"], q["prev_close"]), (39.51, 39.27))
        self.assertEqual(q["chg_pct"], 0.61)
        self.assertIsNone(q["volume_ratio"])
        self.assertEqual(q["quote_time"], "2026-12-02T11:26:18+0800")

    def test_fetch_falls_back_to_sina(self):
        def fake_get(url, *, timeout, referer=None):
            if "gtimg" in url:
                raise OSError("down")
            return SINA_SAMPLE

        with patch.object(realtime, "_http_get", fake_get):
            out = realtime.fetch_realtime_quotes(["688825.SH", "000000.SZ"])
        self.assertEqual(out["quotes"]["688825.SH"]["source"], "hq.sinajs.cn")
        self.assertIn("000000.SZ", out["errors"])

    def test_fetch_never_raises(self):
        def boom(url, *, timeout, referer=None):
            raise OSError("down")

        with patch.object(realtime, "_http_get", boom):
            out = realtime.fetch_realtime_quotes(["600000.SH"])
        self.assertEqual(out["quotes"], {})
        self.assertIn("600000.SH", out["errors"])


if __name__ == "__main__":
    unittest.main()
