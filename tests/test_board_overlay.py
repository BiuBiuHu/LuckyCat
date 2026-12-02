"""日更板 overlay 合并盘中升级。"""

from __future__ import annotations

from luckycat.board_view import apply_intraday_overlay


def test_overlay_upgrades_and_inserts(monkeypatch) -> None:  # noqa: ANN001
    board = {
        "as_of": "2026-12-02",
        "liquidity_gate": "黄",
        "sell": [],
        "add": [],
        "hold": [
            {
                "code": "600000.SH",
                "name": "浦发",
                "action": "持有",
                "confidence": "中",
                "reason": "日更",
            }
        ],
        "counts": {"sell": 0, "add": 0, "hold": 1, "signals": 1},
    }

    def fake_alerts(_day):  # noqa: ANN001
        return [
            {
                "kind": "sell",
                "code": "600000.SH",
                "name": "浦发",
                "action": "减仓",
                "at": "2026-12-02T10:00:00+0800",
                "judged_by": "rule",
                "reason": "破位",
                "last": 9.1,
                "chg_pct": -3.0,
                "rules": ["day_drop"],
                "triggers": ["当日急跌"],
            },
            {
                "kind": "buy",
                "code": "300750.SZ",
                "name": "宁德时代",
                "action": "买入",
                "at": "2026-12-02T10:05:00+0800",
                "judged_by": "llm",
                "reason": "带内可开仓",
                "last": 195.0,
                "badge": "可开仓",
                "in_portfolio": False,
                "sizing": {
                    "target_weight_pct": 2.0,
                    "delta_weight_pct": 2.0,
                    "text": "建议开仓至总资产约 2%",
                },
                "rules": ["open_band_touch"],
                "triggers": ["落在价位带"],
            },
        ]

    monkeypatch.setattr("luckycat.alerts.load_intraday_alerts", fake_alerts)
    monkeypatch.setattr(
        "luckycat.portfolio_view.snapshot",
        lambda: {"totals": {"total_assets": 1}, "cash_cny": 0, "cash_filled": True},
    )

    out = apply_intraday_overlay(board, as_of="2026-12-02")
    assert out["overlay_meta"]["upgraded"] == 1
    assert out["overlay_meta"]["inserted"] == 1
    assert out["counts"]["sell"] == 1
    assert out["counts"]["add"] == 1
    assert out["sell"][0]["action"] == "减仓"
    assert out["sell"][0]["overlay"] is True
    assert out["add"][0]["badge"] == "可开仓"
    assert out["add"][0]["sizing"]["target_weight_pct"] == 2.0
