"""并行流水线：墙钟、失败隔离、取消、精简链路不再跑多空。"""

from __future__ import annotations

import json
import time

import pytest

from luckycat.graph import PipelineCancelled, run_analysis

CODES = [
    "600519.SH",
    "300750.SZ",
    "000858.SZ",
    "601318.SH",
    "600036.SH",
    "002594.SZ",
]


def _portfolio(n: int) -> dict:
    return {
        "positions": [
            {"code": code, "name": code, "cost": 8, "shares": 100} for code in CODES[:n]
        ]
    }


@pytest.fixture
def isolated(monkeypatch, tmp_path):  # noqa: ANN001
    monkeypatch.setattr("luckycat.paths.SIGNALS", tmp_path / "signals")
    monkeypatch.setattr("luckycat.paths.PORTFOLIO_BOARDS", tmp_path / "boards")
    monkeypatch.setattr(
        "luckycat.daily_job.post_portfolio_artifacts",
        lambda result: {"ledger": None, "alerts": None},
    )
    monkeypatch.setattr("luckycat.follow_symbols.follow_codes", lambda: [])
    monkeypatch.setattr("luckycat.follow_symbols.list_follow_symbols", lambda: [])
    monkeypatch.setattr(
        "luckycat.nodes._analyst_news_for_code",
        lambda code, **kwargs: {"items": [], "summary": code},
    )
    monkeypatch.setattr(
        "luckycat.nodes._analyst_fund_for_code",
        lambda code, **kwargs: {"summary": code},
    )

    def quotes(codes):  # noqa: ANN001
        return {
            "quotes": {
                code: {"last": 10, "chg_pct": 1.0, "source": "test"} for code in codes
            },
            "errors": {},
        }

    import a_share_data.realtime as realtime

    monkeypatch.setattr(realtime, "fetch_realtime_quotes", quotes)
    return monkeypatch


def _load(monkeypatch, n: int) -> None:  # noqa: ANN001
    monkeypatch.setattr(
        "luckycat.nodes.load_portfolio",
        lambda state: {"portfolio": _portfolio(n)},
    )
    monkeypatch.setattr(
        "luckycat.nodes.liquidity_gate",
        lambda state: {"liquidity_gate": "绿", "gate_note": ""},
    )


def test_parallel_wall_clock(isolated) -> None:
    _load(isolated, 6)
    isolated.setenv(
        "LUCKYCAT_TEST_PACE",
        json.dumps(
            {
                "news": 0.3,
                "fund": 0.3,
                "tech": 0.3,
                "bull": 0.3,
                "bear": 0.3,
                "judge": 0.3,
                "trader": 0.3,
            }
        ),
    )
    started = time.monotonic()
    out = run_analysis(mode="dry_run", policy="all_full", as_of="2026-12-03")
    elapsed = time.monotonic() - started
    assert set(out["signals"]) == set(CODES)
    assert list(out["signals"]) == CODES
    # 串行约 7 秒；并行的关键路径是 1.2 秒。
    assert elapsed < 2.6


def test_one_symbol_failure_keeps_the_others(isolated) -> None:
    _load(isolated, 2)
    isolated.setenv("LUCKYCAT_TEST_FAIL", "300750.SZ:trader")
    out = run_analysis(mode="dry_run", policy="all_full", as_of="2026-12-03")
    assert "600519.SH" in out["signals"]
    assert "300750.SZ" not in out["signals"]
    assert any("300750.SZ" in err for err in out["errors"])


def test_cancel_before_start(isolated) -> None:
    _load(isolated, 1)
    with pytest.raises(PipelineCancelled):
        run_analysis(
            mode="dry_run",
            policy="all_full",
            as_of="2026-12-03",
            should_cancel=lambda: True,
        )


def test_lite_llm_skips_debate(isolated) -> None:
    _load(isolated, 1)
    isolated.setattr("luckycat.llm_client.llm_ready", lambda: False)
    steps: list[dict] = []
    cards: list[dict] = []
    out = run_analysis(
        mode="llm",
        intent="portfolio_review",
        decision=False,
        scope="holdings",
        policy="by_intent",
        as_of="2026-12-03",
        on_step=steps.append,
        on_card=cards.append,
    )
    roles = {step.get("role") for step in steps}
    assert "bull" not in roles
    assert "bear" not in roles
    assert "judge" not in roles
    assert "trader" in roles
    assert cards and cards[0]["depth"] == "lite"
    assert out["signals"]["600519.SH"]["depth"] == "lite"


def test_empty_plan_finishes_without_board(isolated) -> None:
    isolated.setattr(
        "luckycat.nodes.load_portfolio",
        lambda state: {"portfolio": {"positions": []}},
    )
    isolated.setattr(
        "luckycat.nodes.liquidity_gate",
        lambda state: {"liquidity_gate": "数据不足", "gate_note": ""},
    )
    out = run_analysis(mode="dry_run", policy="by_intent", as_of="2026-12-03")
    assert out["signals"] == {}
    assert not out.get("board_path")
