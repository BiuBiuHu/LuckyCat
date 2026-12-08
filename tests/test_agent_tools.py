"""最外层工具：日期和代码只算一次，再交给下游。"""

import json
from datetime import datetime, timedelta, timezone

from luckycat.agent_tools import (
    ambient_facts,
    execute_tool,
    render_facts,
    tool_normalize_code,
)
from luckycat.outer_agent import run_outer_agent

TZ = timezone(timedelta(hours=8))


def test_ambient_clock_is_beijing(monkeypatch) -> None:  # noqa: ANN001
    fixed = datetime(2026, 12, 3, 8, 42, tzinfo=TZ)
    monkeypatch.setattr("luckycat.agent_tools._now", lambda now=None: fixed)
    monkeypatch.setattr("luckycat.agent_tools.is_trading_day", lambda *_a, **_k: True)
    monkeypatch.setattr("luckycat.agent_tools.previous_trading_day", lambda *_a, **_k: "2026-12-02")
    facts = ambient_facts()
    assert facts["as_of"] == "2026-12-03"
    assert facts["date_label"] == "2026年12月3日"
    assert facts["weekday"] == "四"
    assert facts["is_trading_day"] is True
    text = render_facts({"ambient": facts, "lookups": []})
    assert "2026年12月3日" in text
    assert "不要改写" in text


def test_tools_normalize_and_lookup(monkeypatch) -> None:  # noqa: ANN001
    monkeypatch.setattr(
        "luckycat.nodes._intent_universe",
        lambda: [
            {"code": "600519.SH", "name": "贵州茅台", "held": True},
            {"code": "513310.SH", "name": "中韩半导体ETF", "held": False},
        ],
    )
    assert tool_normalize_code("600519")["codes"] == ["600519.SH"]
    found = execute_tool("lookup_symbol", {"text": "茅台"})
    assert found["matches"][0]["code"] == "600519.SH"
    assert found["matches"][0]["held"] is True
    assert found["matches"][0]["watchlist"] is False


def test_trading_day_tool_rejects_bad_date() -> None:
    out = execute_tool("trading_day", {"date": "昨天"})
    assert "error" in out


def test_outer_agent_calls_clock_then_replies(monkeypatch) -> None:  # noqa: ANN001
    fixed = datetime(2026, 12, 3, 8, 42, tzinfo=TZ)
    monkeypatch.setattr("luckycat.agent_tools._now", lambda now=None: fixed)
    monkeypatch.setattr("luckycat.agent_tools.is_trading_day", lambda *_a, **_k: True)
    monkeypatch.setattr("luckycat.agent_tools.previous_trading_day", lambda *_a, **_k: "2026-12-02")

    def complete(messages, _tools):  # noqa: ANN001
        if not any(m.get("role") == "tool" for m in messages):
            return {
                "content": "",
                "tool_calls": [{"id": "c1", "name": "beijing_clock", "arguments": {}}],
            }
        clock = json.loads(next(m["content"] for m in messages if m.get("role") == "tool"))
        return {
            "content": json.dumps(
                {"action": "reply", "text": f"今天是{clock['date_label']}，星期{clock['weekday']}。"},
                ensure_ascii=False,
            )
        }

    out = run_outer_agent("今天是那天?", complete=complete)
    assert out["action"] == "reply"
    assert out["reply"] == "今天是2026年12月3日，星期四。"
    assert out["facts"]["lookups"][0]["tool"] == "beijing_clock"


def test_outer_agent_hands_analysis_off() -> None:
    def complete(_messages, _tools):  # noqa: ANN001
        return {
            "content": json.dumps(
                {
                    "action": "handoff",
                    "intent": "deep_symbol",
                    "symbols": ["600519.SH"],
                    "decision": True,
                    "scope": "named",
                    "reason": "点名茅台",
                },
                ensure_ascii=False,
            )
        }

    out = run_outer_agent("茅台该不该卖", complete=complete)
    assert out["action"] == "handoff"
    assert out["intent"] == "deep_symbol"
    assert out["symbols"] == ["600519.SH"]
    assert out["facts"]["ambient"]["as_of"]


def test_outer_agent_includes_history_and_pending() -> None:
    seen: dict = {}

    def complete(messages, _tools):  # noqa: ANN001
        seen["messages"] = messages
        return {
            "content": json.dumps(
                {"action": "reply", "text": "已按待确认方案写入。"},
                ensure_ascii=False,
            )
        }

    out = run_outer_agent(
        "确认",
        complete=complete,
        history=[
            {"role": "user", "content": "附图持仓"},
            {"role": "assistant", "content": "请确认整仓替换"},
        ],
        pending_update={
            "action": "replace",
            "positions": [{"code": "002625.SZ", "name": "光启技术", "shares": 800, "cost": 19.1}],
            "reason": "截图",
        },
    )
    assert out["action"] == "reply"
    roles = [m["role"] for m in seen["messages"]]
    assert roles[:3] == ["system", "user", "assistant"]
    assert any("pending_update" in str(m.get("content") or "") for m in seen["messages"])
    assert any("请确认整仓替换" in str(m.get("content") or "") for m in seen["messages"])


def test_offline_date_uses_clock_tool(monkeypatch) -> None:  # noqa: ANN001
    fixed = datetime(2026, 12, 3, 8, 42, tzinfo=TZ)
    monkeypatch.setattr("luckycat.agent_tools._now", lambda now=None: fixed)
    monkeypatch.setattr("luckycat.agent_tools.is_trading_day", lambda *_a, **_k: True)
    monkeypatch.setattr("luckycat.agent_tools.previous_trading_day", lambda *_a, **_k: "2026-12-02")
    monkeypatch.setattr("luckycat.llm_client.llm_ready", lambda: False)
    out = run_outer_agent("今天是那天?")
    assert out["action"] == "reply"
    assert out["reply"] == "今天是2026年12月3日，星期四（北京时间），是交易日。"
    assert out["facts"]["lookups"][0]["tool"] == "beijing_clock"
