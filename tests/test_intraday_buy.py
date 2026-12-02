"""盘中买侧规则与复判收口（不触网）。"""

from __future__ import annotations

from luckycat import intraday_buy as ib
from luckycat.sizing import propose_sizing


def test_band_touch_closed_interval() -> None:
    assert ib._band_touch(100.0, 100.0, 110.0)
    assert ib._band_touch(110.0, 100.0, 110.0)
    assert not ib._band_touch(99.9, 100.0, 110.0)
    assert not ib._band_touch(110.1, 100.0, 110.0)


def test_evaluate_add_and_no_chase() -> None:
    knobs = ib.buy_config_knobs()
    pos = {"code": "600000.SH", "max_weight_pct": 20}
    levels = {"band_low": 9.0, "band_high": 10.0, "stop_loss": 8.0}
    card = {"action": "加仓", "add_rules": ["回踩加仓"]}
    hit = ib.evaluate_add(
        pos,
        {"last": 9.5, "chg_pct": 1.0},
        card,
        levels,
        weight_pct=10.0,
        knobs=knobs,
    )
    assert hit and hit["action"] == "加仓" and not hit.get("blocked")

    chased = ib.evaluate_add(
        pos,
        {"last": 9.5, "chg_pct": 12.0},
        card,
        levels,
        weight_pct=10.0,
        knobs=knobs,
    )
    assert chased and chased.get("blocked") == "no_chase"

    full = ib.evaluate_add(
        pos,
        {"last": 9.5, "chg_pct": 1.0},
        card,
        levels,
        weight_pct=20.0,
        knobs=knobs,
    )
    assert full and full.get("blocked") == "at_max_weight"


def test_evaluate_open_requires_card_band() -> None:
    knobs = ib.buy_config_knobs()
    levels = {"band_low": 10.0, "band_high": 12.0}
    assert (
        ib.evaluate_open("300750.SZ", {"last": 11.0, "chg_pct": 1.0}, None, levels, knobs=knobs)
        is None
    )
    assert (
        ib.evaluate_open(
            "300750.SZ",
            {"last": 11.0, "chg_pct": 1.0},
            {"action": "观望"},
            {"band_low": None, "band_high": None},
            knobs=knobs,
        )
        is None
    )
    hit = ib.evaluate_open(
        "300750.SZ",
        {"last": 11.0, "chg_pct": 1.0},
        {"action": "观望"},
        levels,
        knobs=knobs,
    )
    assert hit and hit["action"] == "买入"


def test_normalize_buy_review_veto_and_no_upgrade() -> None:
    ok = ib.normalize_buy_review(
        {"action": "加仓", "confidence": "中", "reason": "带内温和"},
        allowed={"加仓", "持有"},
        gate_red=False,
    )
    assert ok and ok["action"] == "加仓"

    veto = ib.normalize_buy_review(
        {"action": "持有", "confidence": "低", "reason": "涨太快", "veto": True},
        allowed={"加仓", "持有"},
        gate_red=False,
    )
    assert veto and veto["action"] == "持有" and veto["veto"]

    # 不得升级为买入
    assert (
        ib.normalize_buy_review(
            {"action": "买入", "confidence": "高", "reason": "想开仓"},
            allowed={"加仓", "持有"},
            gate_red=False,
        )
        is None
    )

    red = ib.normalize_buy_review(
        {"action": "加仓", "confidence": "中", "reason": "带内"},
        allowed={"加仓", "持有"},
        gate_red=True,
    )
    assert red and red["action"] == "持有" and red["floored"]


def test_propose_sizing_actions() -> None:
    add = propose_sizing(action="加仓", current_weight_pct=10, max_weight_pct=15, step_pct=2)
    assert add["target_weight_pct"] == 12.0
    buy = propose_sizing(action="买入", current_weight_pct=0, max_weight_pct=None, open_max_pct=5)
    assert buy["target_weight_pct"] == 2.0
    sell = propose_sizing(action="卖出", current_weight_pct=8, max_weight_pct=15)
    assert sell["target_weight_pct"] == 0.0
