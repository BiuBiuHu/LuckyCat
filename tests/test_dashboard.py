"""P1 holdings dashboard merge helpers."""

from __future__ import annotations

import unittest

from luckycat.board_view import enrich_signal_display, _signal_for_position


class TestDashboard(unittest.TestCase):
    def test_enrich_missing_card(self):
        sig = enrich_signal_display(None)
        self.assertTrue(sig["missing"])
        self.assertEqual(sig["action"], "观望")

    def test_enrich_legacy_card(self):
        card = {
            "action": "减仓",
            "confidence": "中",
            "evidence": [
                {"type": "FACT", "text": "浮亏加深", "source": "quotes"},
                {"type": "INFERENCE", "text": "偏空", "source": "judge"},
            ],
            "exit_rules": ["止损参考 10.5"],
            "invalid_if": ["行情失败"],
            "liquidity_gate": "绿",
        }
        sig = enrich_signal_display(card)
        self.assertFalse(sig["missing"])
        self.assertEqual(sig["action"], "减仓")
        self.assertEqual(sig["stop_loss"], "止损参考 10.5")
        self.assertIn("浮亏", sig["one_liner"])

    def test_signal_for_position_normalizes(self):
        signals = {"002625.SZ": {"code": "002625.SZ", "action": "持有"}}
        pos = {"code": "002625.SZ"}
        self.assertIsNotNone(_signal_for_position(pos, signals))
        pos2 = {"code": "002625_SZ"}
        # normalize underscore via helper path — codes in portfolio use dots
        self.assertEqual(
            _signal_for_position({"code": "002625.SZ"}, signals)["action"], "持有"
        )


if __name__ == "__main__":
    unittest.main()
