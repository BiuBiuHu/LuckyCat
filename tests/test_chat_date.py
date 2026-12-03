"""日期回答来自时钟工具，不再交给模型猜。"""

from datetime import datetime, timedelta, timezone

from luckycat.outer_agent import run_outer_agent

TZ = timezone(timedelta(hours=8))


def test_date_question_does_not_call_the_model(monkeypatch) -> None:  # noqa: ANN001
    fixed = datetime(2026, 12, 3, 8, 42, tzinfo=TZ)
    monkeypatch.setattr("luckycat.agent_tools._now", lambda now=None: fixed)
    monkeypatch.setattr("luckycat.agent_tools.is_trading_day", lambda *_a, **_k: True)
    monkeypatch.setattr("luckycat.agent_tools.previous_trading_day", lambda *_a, **_k: "2026-12-02")

    def _boom(*_a, **_k):  # noqa: ANN002, ANN003
        raise AssertionError("日期问题不应调用模型")

    monkeypatch.setattr("luckycat.llm_client.llm_ready", lambda: False)
    monkeypatch.setattr("luckycat.llm_client.chat_with_tools", _boom)
    reply = run_outer_agent("今天是那天？")
    assert reply["action"] == "reply"
    assert reply["reply"] == "今天是2026年12月3日，星期四（北京时间），是交易日。"
    assert reply["facts"]["lookups"][0]["tool"] == "beijing_clock"
