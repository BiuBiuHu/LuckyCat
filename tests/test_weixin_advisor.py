"""微信顾问桥接：限频、对话 id、回复截断。"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest


def test_weixin_conversation_id_stable() -> None:
    from luckycat.weixin_advisor import weixin_conversation_id

    assert weixin_conversation_id("alice") == "wx-alice"
    assert weixin_conversation_id("a/b") == "wx-a_b"


def test_format_advisor_reply_appends_disclaimer() -> None:
    from luckycat.schema import DISCLAIMER
    from luckycat.weixin_advisor import format_advisor_reply

    out = format_advisor_reply("持仓看起来稳健")
    assert "持仓看起来稳健" in out
    assert DISCLAIMER in out


def test_rate_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    from luckycat import weixin_advisor as wa

    monkeypatch.setenv("LUCKYCAT_WEIXIN_RATE_PER_MIN", "2")
    wa._rate.clear()
    assert wa.check_rate_limit("u1") is True
    assert wa.check_rate_limit("u1") is True
    assert wa.check_rate_limit("u1") is False


def test_run_weixin_advisor_calls_run_chat(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from luckycat import paths
    from luckycat import weixin_advisor as wa

    monkeypatch.setattr(paths, "INTERNAL", tmp_path)
    monkeypatch.setenv("LUCKYCAT_WEIXIN_MAX_IN", "100")

    def fake_chat(message, **kwargs):  # noqa: ANN001
        assert "持仓" in message
        assert kwargs.get("conversation_id") == "wx-alice"
        return {
            "ok": True,
            "assistant_text": "持仓简评",
            "intent": "portfolio_review",
            "elapsed_s": 0.1,
        }

    with patch("luckycat.chat_runner.run_chat", side_effect=fake_chat):
        out = wa.run_weixin_advisor(owner="alice", text="我的持仓怎么样")
    assert out["ok"] is True
    assert "持仓简评" in out["assistant_text"]
    assert out["conversation_id"] == "wx-alice"
    meta = (tmp_path / "conversations" / "wx-alice" / "meta.json").read_text(encoding="utf-8")
    assert "微信顾问" in meta
