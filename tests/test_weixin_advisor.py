"""微信顾问桥接：限频、对话 id、回复截断、短答正文。"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest


def test_weixin_conversation_id_stable() -> None:
    from luckycat.weixin_advisor import weixin_conversation_id

    assert weixin_conversation_id("alice") == "wx-alice"
    assert weixin_conversation_id("a/b") == "wx-a_b"


def test_format_advisor_reply_no_disclaimer() -> None:
    from luckycat.schema import DISCLAIMER
    from luckycat.weixin_advisor import format_advisor_reply

    out = format_advisor_reply("持仓看起来稳健")
    assert out == "持仓看起来稳健"
    assert DISCLAIMER not in out


def test_format_strips_embedded_disclaimer() -> None:
    from luckycat.schema import DISCLAIMER
    from luckycat.weixin_advisor import format_advisor_reply

    out = format_advisor_reply(f"持仓平稳\n\n{DISCLAIMER}")
    assert "持仓平稳" in out
    assert DISCLAIMER not in out


def test_format_rejects_gate_only_as_body() -> None:
    from luckycat.schema import DISCLAIMER
    from luckycat.weixin_advisor import format_advisor_reply

    bad = "门控「黄」；本轮以持有/观察为主；研究信号≠投资建议。"
    out = format_advisor_reply(bad, intent="portfolio_review")
    assert "门控「黄」；本轮以持有" not in out
    assert "有效正文" in out or "换个问法" in out
    assert DISCLAIMER not in out


def test_rate_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    from luckycat import weixin_advisor as wa

    monkeypatch.setenv("LUCKYCAT_WEIXIN_RATE_PER_MIN", "2")
    wa._rate.clear()
    assert wa.check_rate_limit("u1") is True
    assert wa.check_rate_limit("u1") is True
    assert wa.check_rate_limit("u1") is False


def test_holdings_list_ask_direct(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """「我的持仓是什么」必须回持仓列表，不能回门控摘要。"""
    from luckycat import paths
    from luckycat import weixin_advisor as wa
    from luckycat.schema import DISCLAIMER

    monkeypatch.setattr(paths, "INTERNAL", tmp_path)
    with patch(
        "luckycat.outer_agent.run_outer_agent",
        return_value={
            "action": "handoff",
            "intent": "portfolio_review",
            "symbols": [],
            "scope": "holdings",
            "reason": "持仓列表",
        },
    ), patch.object(
        wa,
        "_holdings_snapshot_text",
        return_value="持仓共 2 只\n明细：\n- 测试A 000001.SZ\n- 测试B 000002.SZ",
    ), patch.object(wa, "_flash_phrase", return_value="门控「黄」；本轮以持有/观察为主"):
        out = wa.run_weixin_advisor(owner="alice", text="我的持仓是什么？")
    assert out["ok"] is True
    assert out.get("path") == "holdings_list"
    assert "测试A" in out["assistant_text"]
    assert "测试B" in out["assistant_text"]
    assert "门控「黄」；本轮以持有/观察为主" not in out["assistant_text"]
    assert DISCLAIMER not in out["assistant_text"]
    assert (tmp_path / "conversations" / "wx-alice" / "messages.ndjson").exists()


def test_holdings_list_overrides_empty_outer_reply(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """外层误称无持仓时，仍以本地 portfolio 快照为准。"""
    from luckycat import paths
    from luckycat import weixin_advisor as wa

    monkeypatch.setattr(paths, "INTERNAL", tmp_path)
    with patch(
        "luckycat.outer_agent.run_outer_agent",
        return_value={
            "action": "reply",
            "reply": "我这边没有查到你的持仓记录。",
            "intent": "chat",
        },
    ), patch.object(
        wa,
        "_holdings_snapshot_text",
        return_value="持仓共 1 只\n明细：\n- 光启技术 002625.SZ",
    ):
        out = wa.run_weixin_advisor(owner="admin", text="我的持仓是什么？")
    assert out["path"] == "holdings_list"
    assert "光启技术" in out["assistant_text"]
    assert "没有查到" not in out["assistant_text"]


def test_run_weixin_advisor_fast_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from luckycat import paths
    from luckycat import weixin_advisor as wa
    from luckycat.schema import DISCLAIMER

    monkeypatch.setattr(paths, "INTERNAL", tmp_path)
    monkeypatch.setenv("LUCKYCAT_WEIXIN_MAX_IN", "100")

    with patch(
        "luckycat.outer_agent.run_outer_agent",
        return_value={
            "action": "handoff",
            "intent": "portfolio_review",
            "symbols": [],
            "scope": "holdings",
            "reason": "持仓问题",
        },
    ), patch.object(
        wa,
        "_holdings_snapshot_text",
        return_value="持仓共 1 只\n明细：\n- 测试 000001.SZ",
    ), patch.object(wa, "_flash_phrase", return_value="你目前持有测试股，整体波动不大。"), patch.object(
        wa, "_liquidity_gate_brief", return_value=("黄", "边际偏紧")
    ):
        out = wa.run_weixin_advisor(owner="alice", text="我的持仓怎么样")
    assert out["ok"] is True
    assert out.get("path") == "holdings_flash"
    assert "测试" in out["assistant_text"] or "持有" in out["assistant_text"]
    assert "门控「黄」" in out["assistant_text"]  # 补充附注
    assert DISCLAIMER not in out["assistant_text"]
    assert out["conversation_id"] == "wx-alice"
    assert out["timing"]["total_s"] < 5


def test_outer_reply_short_circuits(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from luckycat import paths
    from luckycat import weixin_advisor as wa

    monkeypatch.setattr(paths, "INTERNAL", tmp_path)
    with patch(
        "luckycat.outer_agent.run_outer_agent",
        return_value={"action": "reply", "reply": "今天是交易日。", "intent": "chat"},
    ):
        out = wa.run_weixin_advisor(owner="bob", text="今天是交易日吗")
    assert out["path"] == "outer_reply"
    assert "交易日" in out["assistant_text"]
