"""意图到分析深度的规则。"""

from __future__ import annotations

from luckycat.analysis_plan import build_plan

PORTFOLIO = {
    "positions": [
        {"code": "600519.SH", "name": "贵州茅台"},
        {"code": "300750.SZ", "name": "宁德时代"},
    ]
}


def _codes(plans):
    return [(p.code, p.depth) for p in plans]


def test_decision_holdings_full_follow_lite() -> None:
    plans, notes = build_plan(
        intent="portfolio_review",
        decision=True,
        scope="holdings",
        symbols=[],
        portfolio=PORTFOLIO,
        follow_codes=["000858.SZ"],
        follow_names={"000858.SZ": "五粮液"},
    )
    assert notes == []
    assert _codes(plans) == [
        ("600519.SH", "full"),
        ("300750.SZ", "full"),
        ("000858.SZ", "lite"),
    ]


def test_named_symbol_upgrades_lite_follow() -> None:
    plans, _ = build_plan(
        intent="portfolio_review",
        decision=True,
        scope="holdings",
        symbols=["000858.SZ"],
        portfolio=PORTFOLIO,
        follow_codes=["000858.SZ"],
    )
    assert ("000858.SZ", "full") in _codes(plans)


def test_not_decision_is_all_lite() -> None:
    plans, _ = build_plan(
        intent="portfolio_review",
        decision=False,
        scope="holdings",
        symbols=[],
        portfolio=PORTFOLIO,
        follow_codes=["000858.SZ"],
    )
    assert {depth for _, depth in _codes(plans)} == {"lite"}


def test_watchlist_is_follow_only_and_full() -> None:
    plans, _ = build_plan(
        intent="portfolio_review",
        decision=True,
        scope="watchlist",
        symbols=["601318.SH"],
        portfolio=PORTFOLIO,
        follow_codes=["000858.SZ"],
    )
    codes = [p.code for p in plans]
    assert "600519.SH" not in codes
    assert codes[0] == "000858.SZ"
    assert "601318.SH" in codes
    assert {p.depth for p in plans} == {"full"}


def test_deep_symbol_plans_every_named_code() -> None:
    plans, _ = build_plan(
        intent="deep_symbol",
        decision=True,
        scope="named",
        symbols=["600519.SH", "601318.SH"],
        portfolio=PORTFOLIO,
        follow_codes=[],
    )
    assert [p.code for p in plans] == ["600519.SH", "601318.SH"]
    assert {p.depth for p in plans} == {"full"}


def test_all_full_includes_holdings_and_follow() -> None:
    plans, _ = build_plan(
        intent="portfolio_review",
        decision=False,
        scope="holdings",
        symbols=[],
        portfolio=PORTFOLIO,
        follow_codes=["000858.SZ", "600519.SH"],
        policy="all_full",
    )
    assert _codes(plans) == [
        ("600519.SH", "full"),
        ("300750.SZ", "full"),
        ("000858.SZ", "full"),
    ]


def test_cap_truncates_and_notes(monkeypatch) -> None:  # noqa: ANN001
    monkeypatch.setenv("PLAN_MAX_SYMBOLS", "1")
    plans, notes = build_plan(
        intent="portfolio_review",
        decision=True,
        scope="holdings",
        symbols=[],
        portfolio=PORTFOLIO,
        follow_codes=[],
        policy="all_full",
    )
    assert len(plans) == 1
    assert notes and "300750.SZ" in notes[0]
