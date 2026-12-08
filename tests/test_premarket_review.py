"""盘前复盘能力：注册、结构化分区、游客不推、对话同入口。"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest


def test_capability_registered() -> None:
    from luckycat.capabilities import (
        ensure_builtin_capabilities_loaded,
        get_capability,
        list_capabilities,
        run_capability,
    )
    from luckycat.premarket_review import CAPABILITY_ID, SUGGESTED_DEFAULT_TIME

    ensure_builtin_capabilities_loaded()
    spec = get_capability(CAPABILITY_ID)
    assert spec is not None
    assert spec["id"] == "premarket_review"
    assert spec["readonly"] is True
    assert "owner" in spec["params_schema"]
    assert any(c["id"] == "premarket_review" for c in list_capabilities())
    assert SUGGESTED_DEFAULT_TIME
    # 未知能力
    miss = run_capability("no_such_cap", owner="admin")
    assert miss["skipped"] and miss["ok"] is False


def test_looks_like_premarket_ask() -> None:
    from luckycat.premarket_review import looks_like_premarket_ask

    assert looks_like_premarket_ask("做一次盘前复盘")
    assert looks_like_premarket_ask("请帮我盘前复盘一下")
    assert not looks_like_premarket_ask("我的持仓是什么")
    assert not looks_like_premarket_ask("")


def test_skip_non_trading_day(monkeypatch: pytest.MonkeyPatch) -> None:
    from luckycat import premarket_review as pm

    monkeypatch.setattr(pm, "is_trading_day", lambda day: False)
    out = pm.run_premarket_review("admin", as_of="2026-12-06", force=False, notify=False, persist=False)
    assert out["skipped"] is True
    assert out["capability_id"] == "premarket_review"
    assert out["data"]["is_trading_day"] is False
    assert "不是交易日" in out["text"]


def test_bucket_red_suppresses_add_not_sell() -> None:
    from luckycat.premarket_review import _bucket_action

    assert _bucket_action("卖出", "红") == "sell"
    assert _bucket_action("减仓", "红") == "sell"
    assert _bucket_action("加仓", "红") == "hold"
    assert _bucket_action("买入", "黄") == "add"
    assert _bucket_action("持有", "绿") == "hold"


def test_climate_plain_no_jargon() -> None:
    from luckycat.premarket_review import _climate_plain, _scrub_user_text

    for gate, needle in (
        ("绿", "平稳"),
        ("黄", "谨慎"),
        ("红", "防守"),
        ("", "保守"),
    ):
        s = _climate_plain(gate, "门控测试研究信号红灯")
        assert needle in s
        assert "门控" not in s
        assert "研究信号" not in s
        assert "红灯" not in s
        assert "绿灯" not in s
        assert "黄灯" not in s

    scrubbed = _scrub_user_text("昨盘中· 流动性门控变化：红 → 绿；研究信号≠投资建议")
    assert "门控" not in scrubbed
    assert "研究信号" not in scrubbed
    assert "红 → 绿" not in scrubbed
    assert "红" not in scrubbed or "大环境" in scrubbed


def test_build_sections_fixed_keys_and_empty() -> None:
    from luckycat.premarket_review import build_premarket_sections, format_premarket_text

    facts = {
        "as_of": "2026-12-08",
        "previous_trading_day": "2026-12-05",
        "quote_provider": "test",
        "premarket": {"liquidity_gate": "黄", "gate_note": "门控偏紧", "overnight_evidence": []},
        "prev_close": {"intraday_events": []},
        "holdings": [],
        "focus": {"sell": [], "add": [], "hold": []},
    }
    sections = build_premarket_sections(facts)
    keys = [s["key"] for s in sections]
    assert keys == ["conclusion", "add", "sell", "hold", "watch", "compare"]
    text = format_premarket_text(facts, sections)
    for title in ("今日结论一句话", "该买/可加仓", "该卖/减仓", "继续持有", "今天重点关注", "昨收 vs 今开 对比"):
        assert f"【{title}】" in text
    assert "门控" not in text
    assert "研究信号" not in text
    # 空分区写「无」，不省略
    assert text.count("\n无\n") + text.count("\n无") >= 4


def test_run_premarket_returns_text_and_data(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from luckycat import paths, tenant
    from luckycat import premarket_review as pm
    from luckycat.capabilities import ensure_builtin_capabilities_loaded, run_capability

    monkeypatch.setattr(paths, "CONFIGS", tmp_path / "configs")
    monkeypatch.setattr(paths, "PORTFOLIO", tmp_path / "configs" / "portfolio.yaml")
    monkeypatch.setattr(paths, "PORTFOLIO_EXAMPLE", tmp_path / "portfolio.example.yaml")
    monkeypatch.setattr(paths, "INTERNAL", tmp_path / "internal")
    monkeypatch.setenv("LUCKYCAT_AUTH_USER", "admin")
    monkeypatch.setattr(pm, "is_trading_day", lambda day: True)
    monkeypatch.setattr(pm, "previous_trading_day", lambda day: "2026-12-05")

    facts = {
        "as_of": "2026-12-08",
        "previous_trading_day": "2026-12-05",
        "owner": "admin",
        "tenant_id": tenant.OWNER,
        "is_trading_day": True,
        "collected_at": "2026-12-08T09:00:00+0800",
        "quote_provider": "test",
        "quote_errors": {},
        "prev_close": {
            "as_of": "2026-12-05",
            "liquidity_gate": "黄",
            "gate_note": "测试",
            "n_signals": 1,
            "signal_actions": {"600519.SH": "持有"},
            "intraday_events": [],
            "n_intraday": 0,
        },
        "premarket": {
            "liquidity_gate": "绿",
            "gate_note": "今开测试",
            "overnight_evidence": ["OMO 测试证据"],
            "note": "x",
        },
        "gate_change": {"from": "黄", "to": "绿", "changed": True},
        "holdings": [
            {
                "code": "600519.SH",
                "name": "贵州茅台",
                "shares": 100,
                "cost": 1600,
                "prev_close": 1700.0,
                "open": 1710.0,
                "last": 1712.0,
                "chg_pct": 0.7,
                "open_vs_prev_pct": 0.588,
                "volume_lots": 1,
                "y_action": "持有",
                "y_confidence": 0.5,
                "evidence": "均线仍向上",
                "hint": "继续持有",
                "bucket": "hold",
                "gate_suppressed_add": False,
            }
        ],
        "focus": {"sell": [], "add": [], "hold": ["贵州茅台(600519.SH)"], "rule": "大环境偏弱时压加仓不压卖出"},
        "cash_cny": 0,
    }

    monkeypatch.setattr(pm, "collect_premarket_facts", lambda owner, as_of=None: facts)

    pushed: list[dict] = []

    def fake_push(text, *, owner, title, sections=None):
        pushed.append({"text": text, "owner": owner, "title": title, "sections": sections})
        return {"ok": True, "skipped": False}

    monkeypatch.setattr(pm, "_push_weixin", fake_push)

    out = pm.run_premarket_review("admin", as_of="2026-12-08", force=True, notify=True, persist=True)
    assert out["ok"] is True
    assert out["capability_id"] == "premarket_review"
    assert "【今日结论一句话】" in out["text"]
    assert "贵州茅台" in out["text"]
    assert "1700" in out["text"]
    assert "昨收 1700 → 今开" in out["text"]
    assert "|" not in out["text"]  # 禁止表格
    assert "门控" not in out["text"]
    assert out["data"]["sections"]
    assert [s["key"] for s in out["data"]["sections"]] == [
        "conclusion",
        "add",
        "sell",
        "hold",
        "watch",
        "compare",
    ]
    assert out["data"]["gate_change"]["to"] == "绿"
    assert (tmp_path / "internal" / "premarket" / "2026-12-08.md").is_file()
    assert pushed and "免责" not in pushed[0]["text"]
    assert pushed[0]["sections"]

    # 统一 capability 入口与直接调用一致
    ensure_builtin_capabilities_loaded()
    via = run_capability(
        "premarket_review",
        owner="admin",
        as_of="2026-12-08",
        force=True,
        notify=False,
        persist=False,
    )
    assert via["capability_id"] == "premarket_review"
    assert "【今日结论一句话】" in via["text"]
    assert via["data"]["gate_change"]["from"] == "黄"
    assert via["data"]["sections"]

    guest = "g" + ("ab" * 8)
    out_g = pm.run_premarket_review(guest, as_of="2026-12-08", force=True, notify=True, persist=False)
    assert out_g["data"]["notify"]["skipped"] is True
    assert out_g["data"]["notify"]["reason"] == "游客不推送"


def test_weixin_advisor_routes_premarket(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from luckycat import paths
    from luckycat import weixin_advisor as wa

    monkeypatch.setattr(paths, "INTERNAL", tmp_path / "internal")
    monkeypatch.setenv("LUCKYCAT_AUTH_USER", "admin")

    with patch(
        "luckycat.capabilities.run_capability",
        return_value={
            "ok": True,
            "capability_id": "premarket_review",
            "skipped": False,
            "text": "盘前样例",
            "assistant_text": "盘前样例",
            "data": {
                "as_of": "2026-12-08",
                "previous_trading_day": "2026-12-05",
                "paths": {},
                "gate_change": {"from": "黄", "to": "绿"},
                "sections": [],
            },
        },
    ):
        out = wa.run_weixin_advisor(owner="admin", text="做一次盘前复盘")
    assert out["ok"] is True
    assert out["path"] == "premarket_review"
    assert "盘前样例" in out["assistant_text"]
