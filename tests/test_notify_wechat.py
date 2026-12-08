"""微信通知：升级判定、去重、各 Provider HTTP（mock）。"""

from __future__ import annotations

import json
import os
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from luckycat import notify


class FakeHTTPResponse:
    def __init__(self, payload: dict, status: int = 200):
        self._payload = payload
        self.status = status

    def read(self) -> bytes:
        return json.dumps(self._payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class TestSellUpgrade(unittest.TestCase):
    def test_new_reduce_is_upgrade(self):
        self.assertTrue(notify._is_sell_upgrade("持有", "减仓"))
        self.assertTrue(notify._is_sell_upgrade(None, "卖出"))
        self.assertTrue(notify._is_sell_upgrade("减仓", "卖出"))

    def test_same_or_downgrade_not_upgrade(self):
        self.assertFalse(notify._is_sell_upgrade("减仓", "减仓"))
        self.assertFalse(notify._is_sell_upgrade("卖出", "减仓"))
        self.assertFalse(notify._is_sell_upgrade("持有", "加仓"))
        self.assertFalse(notify._is_sell_upgrade("卖出", "持有"))

    def test_sell_upgrade_events_filters_portfolio(self):
        as_of = "2099-01-02"
        signals = {
            "600000": {
                "code": "600000",
                "name": "浦发",
                "action": "减仓",
                "in_portfolio": True,
                "evidence": [{"text": "破位"}],
                "price_band": {"low": 10, "high": 10.5},
                "stop_loss": 9.8,
            },
            "000001": {
                "code": "000001",
                "name": "平安",
                "action": "卖出",
                "in_portfolio": False,
            },
        }
        with patch.object(notify, "previous_as_of", return_value="2099-01-01"), patch.object(
            notify,
            "load_signals",
            side_effect=lambda d: {
                "signals": (
                    {"600000": {"action": "持有", "in_portfolio": True}}
                    if d == "2099-01-01"
                    else signals
                )
            },
        ):
            events = notify.sell_upgrade_events(as_of, signals)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["code"], "600000")
        self.assertEqual(events[0]["dedupe_key"], "2099-01-02:600000:减仓")


class TestWeChatProviders(unittest.TestCase):
    def setUp(self):
        self._env = os.environ.copy()

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._env)

    def _mock_urlopen(self, payload: dict):
        return MagicMock(return_value=FakeHTTPResponse(payload))

    def test_unconfigured_skips(self):
        os.environ.pop("WECHAT_PUSH_PROVIDER", None)
        os.environ.pop("WECHAT_PUSH_TOKEN", None)
        out = notify.WeChatChannel().send_text("hi")
        self.assertTrue(out.get("skipped"))
        self.assertFalse(notify.wechat_configured())

    def test_serverchan(self):
        os.environ["WECHAT_PUSH_PROVIDER"] = "serverchan"
        os.environ["WECHAT_PUSH_TOKEN"] = "SCT_TEST"
        with patch(
            "urllib.request.urlopen",
            self._mock_urlopen({"code": 0, "message": "ok"}),
        ) as m:
            out = notify.WeChatChannel().send_text("body", title="t")
        self.assertTrue(out.get("ok"))
        req = m.call_args[0][0]
        self.assertIn("sctapi.ftqq.com/SCT_TEST.send", req.full_url)

    def test_pushplus(self):
        os.environ["WECHAT_PUSH_PROVIDER"] = "pushplus"
        os.environ["WECHAT_PUSH_TOKEN"] = "PP_TOKEN"
        with patch(
            "urllib.request.urlopen",
            self._mock_urlopen({"code": 200}),
        ) as m:
            out = notify.WeChatChannel().send_text("body")
        self.assertTrue(out.get("ok"))
        self.assertIn("pushplus.plus", m.call_args[0][0].full_url)

    def test_wxpusher(self):
        os.environ["WECHAT_PUSH_PROVIDER"] = "wxpusher"
        os.environ["WECHAT_PUSH_TOKEN"] = "AT_x"
        os.environ["WECHAT_PUSH_UIDS"] = "UID_1"
        with patch(
            "urllib.request.urlopen",
            self._mock_urlopen({"code": 1000, "success": True}),
        ) as m:
            out = notify.WeChatChannel().send_text("body")
        self.assertTrue(out.get("ok"))
        body = json.loads(m.call_args[0][0].data.decode("utf-8"))
        self.assertEqual(body["appToken"], "AT_x")
        self.assertEqual(body["uids"], ["UID_1"])

    def test_wecom_bot(self):
        os.environ["WECHAT_PUSH_PROVIDER"] = "wecom_bot"
        os.environ["WECHAT_PUSH_TOKEN"] = "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=X"
        with patch(
            "urllib.request.urlopen",
            self._mock_urlopen({"errcode": 0}),
        ) as m:
            out = notify.WeChatChannel().send_text("body", title="t")
        self.assertTrue(out.get("ok"))
        self.assertIn("qyapi.weixin.qq.com", m.call_args[0][0].full_url)

    def test_openclaw_weixin_requires_scan_login(self):
        import tempfile

        from luckycat import paths
        from luckycat import weixin_clawbot as wc

        os.environ["WECHAT_PUSH_PROVIDER"] = "openclaw-weixin"
        os.environ.pop("WECHAT_PUSH_TOKEN", None)
        os.environ.pop("WECHAT_PUSH_UIDS", None)
        with tempfile.TemporaryDirectory() as td:
            with patch.object(paths, "INTERNAL", Path(td)), patch.object(
                wc.paths, "INTERNAL", Path(td)
            ):
                out = notify.WeChatChannel().send_text("body", title="t")
        self.assertTrue(out.get("skipped"))
        self.assertIn("扫码", out.get("reason", ""))

    def test_openclaw_weixin_sends_via_clawbot(self):
        import tempfile

        from luckycat import paths
        from luckycat import weixin_clawbot as wc

        os.environ["WECHAT_PUSH_PROVIDER"] = "openclaw-weixin"
        with tempfile.TemporaryDirectory() as td:
            with patch.object(paths, "INTERNAL", Path(td)), patch.object(
                wc.paths, "INTERNAL", Path(td)
            ):
                os.environ["LUCKYCAT_AUTH_USER"] = "alice"
                wc.save_credentials(
                    {
                        "bot_token": "tok",
                        "bot_id": "b",
                        "user_id": "u",
                        "base_url": "https://ilinkai.weixin.qq.com",
                        "context_token": "ctx",
                    },
                    owner="alice",
                )
                with patch.object(
                    wc,
                    "send_text_message",
                    return_value={"ret": 0, "message_id": "m", "client_id": "c"},
                ) as m:
                    out = notify.WeChatChannel().send_text("alert body", title="卖出提醒")
        self.assertTrue(out.get("ok"))
        self.assertEqual(out.get("provider"), "openclaw-weixin")
        kwargs = m.call_args.kwargs
        self.assertEqual(kwargs["to_user_id"], "u")
        self.assertEqual(kwargs.get("context_token"), "ctx")
        self.assertIn("卖出提醒", kwargs["text"])
        self.assertIn("alert body", kwargs["text"])


class TestDedupeAndPush(unittest.TestCase):
    def setUp(self):
        self._env = os.environ.copy()
        self._tmpdir = Path(self.id().replace(".", "_"))
        # use real INTERNAL via patch

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._env)

    def test_push_dedupes_same_day(self):
        import tempfile

        os.environ["WECHAT_PUSH_PROVIDER"] = "serverchan"
        os.environ["WECHAT_PUSH_TOKEN"] = "SCT_X"
        result = {
            "as_of": "2099-06-01",
            "liquidity_gate": "绿",
            "signals": {
                "600519": {
                    "code": "600519",
                    "name": "茅台",
                    "action": "卖出",
                    "in_portfolio": True,
                    "evidence": [{"text": "破均线"}],
                    "price_band": {"low": 1600, "high": 1620},
                    "stop_loss": 1550,
                }
            },
            "portfolio": {"positions": [{"code": "600519"}]},
        }
        with tempfile.TemporaryDirectory() as td:
            alerts = Path(td) / "alerts"
            alerts.mkdir()
            with patch.object(notify.paths, "INTERNAL", Path(td)), patch.object(
                notify, "previous_as_of", return_value=None
            ), patch.object(
                notify,
                "load_signals",
                return_value={"signals": {}},
            ), patch(
                "urllib.request.urlopen",
                MagicMock(return_value=FakeHTTPResponse({"code": 0})),
            ) as m:
                first = notify.push_sell_upgrades(result)
                second = notify.push_sell_upgrades(result)
        self.assertEqual(first["events"], 1)
        self.assertEqual(len(first["sent"]), 1)
        self.assertTrue(first["sent"][0]["wechat"].get("ok"))
        self.assertEqual(len(second["skipped"]), 1)
        self.assertEqual(second["skipped"][0]["reason"], "同日已推送")
        self.assertEqual(m.call_count, 1)

    def test_message_contains_disclaimer_and_link(self):
        title, text = notify.format_sell_push_message(
            {
                "code": "600519",
                "name": "茅台",
                "to": "减仓",
                "card": {
                    "price_band": {"low": 1, "high": 2},
                    "stop_loss": 0.9,
                    "evidence": [{"text": "放量下跌"}],
                },
            },
            as_of="2099-01-01",
        )
        self.assertIn("减仓", title)
        self.assertIn("研究信号", text)
        self.assertIn("ecardaily.top", text)
        self.assertIn("600519", text)


if __name__ == "__main__":
    unittest.main()
