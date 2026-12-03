"""闲聊里的「今天」按北京时间回答，不交给模型猜。"""

from datetime import datetime, timedelta, timezone

from luckycat import chat_runner


def test_direct_date_reply_uses_beijing_clock(monkeypatch) -> None:  # noqa: ANN001
    fixed = datetime(2026, 12, 3, 8, 35, tzinfo=timezone(timedelta(hours=8)))
    monkeypatch.setattr(chat_runner, "_now", lambda: fixed)
    text = chat_runner._direct_date_reply("今天是那天?")
    assert text == "今天是2026年12月3日，星期四（北京时间）。"
    assert chat_runner._direct_date_reply("今天星期几") == text
    assert chat_runner._direct_date_reply("513310 今天怎么样") is None


def test_chat_system_states_beijing_today(monkeypatch) -> None:  # noqa: ANN001
    fixed = datetime(2026, 12, 3, 8, 35, tzinfo=timezone(timedelta(hours=8)))
    monkeypatch.setattr(chat_runner, "_now", lambda: fixed)
    system = chat_runner._chat_system()
    assert "2026年12月3日" in system
    assert "星期四" in system


def test_lightweight_chat_answers_date_without_model(monkeypatch) -> None:  # noqa: ANN001
    fixed = datetime(2026, 12, 3, 8, 35, tzinfo=timezone(timedelta(hours=8)))
    monkeypatch.setattr(chat_runner, "_now", lambda: fixed)

    def _boom(**_kwargs):  # noqa: ANN003
        raise AssertionError("日期问题不应调用模型")

    monkeypatch.setattr("luckycat.llm_client.chat_text", _boom)
    reply = chat_runner._lightweight_chat_reply("今天是那天？", mode="llm")
    assert reply == "今天是2026年12月3日，星期四（北京时间）。"
