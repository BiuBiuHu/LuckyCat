"""最外层助手：调用基础工具，或把同一份事实交给下游分析。"""

from __future__ import annotations

import json
import re
from typing import Any, Callable

from .agent_tools import TOOLS, empty_packet, execute_tool
from .llm_client import _extract_json

CompleteFn = Callable[[list[dict[str, Any]], list[dict[str, Any]]], dict[str, Any]]

_OUTER_SYSTEM = """你是 LuckyCat 最外层助手。facts 里是已经核对过的北京时间和交易日。
回答日期、星期、今天是不是交易日时，使用 facts；需要再确认就调用 beijing_clock。
把代码收成交易所代码时调用 normalize_code。查持仓或关注列表时调用 lookup_symbol。
查今天以外的某一个公历日期时调用 trading_day。不要编造日期、代码和持仓。

工具调用结束后，只输出一个 JSON 对象：
{"action":"reply","text":"给用户的话"}
或
{"action":"handoff","intent":"chat|portfolio_review|deep_symbol|macro_only|out_of_scope","reason":"...","symbols":[],"decision":true,"scope":"named|holdings|watchlist|all"}

只靠 facts 和工具就能回答的问题用 reply，不要进入分析。
复盘、深研、买卖建议、流动性门控用 handoff。身份和闲聊用 reply。
不确定时 handoff 且 intent 用 chat。"""

_INTENTS = frozenset({"chat", "portfolio_review", "deep_symbol", "macro_only", "out_of_scope"})
_SCOPES = frozenset({"named", "holdings", "watchlist", "all"})
_CLOCK_ASK = re.compile(
    r"^(?:今天|今日|现在)(?:是)?(?:几号|哪天|那天|哪一天|那一天|星期几|周几|什么日子|日期|交易日吗|是交易日吗)$"
)


def _clock_question(query: str) -> bool:
    """没有模型时，只有这种整句才直接走时钟工具。"""
    q = re.sub(r"\s+", "", (query or "").strip()).strip("？?。！!，,.")
    return bool(q and _CLOCK_ASK.fullmatch(q))


def _clock_text(result: dict[str, Any]) -> str:
    trading = "是交易日" if result.get("is_trading_day") else "不是交易日"
    return (
        f"今天是{result.get('date_label')}，星期{result.get('weekday')}（北京时间），{trading}。"
    )


def _normalize_intent(raw: Any) -> str:
    intent = str(raw or "chat").strip()
    if intent in ("deep_research", "deep"):
        return "deep_symbol"
    if intent == "watch":
        return "portfolio_review"
    if intent not in _INTENTS:
        return "chat"
    return intent


def _handoff(packet: dict[str, Any], *, reason: str, intent: str = "chat") -> dict[str, Any]:
    return {
        "action": "handoff",
        "reply": None,
        "intent": _normalize_intent(intent),
        "symbols": [],
        "decision": True,
        "scope": "holdings",
        "reason": reason,
        "facts": packet,
    }


def _offline(query: str, packet: dict[str, Any]) -> dict[str, Any]:
    if _clock_question(query):
        result = execute_tool("beijing_clock", {})
        packet["lookups"].append({"tool": "beijing_clock", "arguments": {}, "result": result})
        return {
            "action": "reply",
            "reply": _clock_text(result),
            "intent": "chat",
            "symbols": [],
            "decision": False,
            "scope": "holdings",
            "reason": "时钟工具",
            "facts": packet,
        }
    return _handoff(packet, reason="无模型，交给原意图路由")


def _parse_arguments(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    text = str(raw or "").strip()
    if not text:
        return {}
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def _read_tool_calls(message: dict[str, Any]) -> list[dict[str, Any]]:
    calls = []
    for i, call in enumerate(message.get("tool_calls") or []):
        if not isinstance(call, dict):
            continue
        fn = call.get("function") if isinstance(call.get("function"), dict) else call
        name = str((fn or {}).get("name") or call.get("name") or "").strip()
        if not name:
            continue
        calls.append(
            {
                "id": str(call.get("id") or f"call-{i}"),
                "name": name,
                "arguments": _parse_arguments((fn or {}).get("arguments")),
            }
        )
    return calls


def _finish_from_text(content: str, packet: dict[str, Any]) -> dict[str, Any]:
    text = (content or "").strip()
    try:
        data = _extract_json(text) if text else {}
    except ValueError:
        data = {}
    if data.get("action") == "reply" and str(data.get("text") or "").strip():
        return {
            "action": "reply",
            "reply": str(data["text"]).strip(),
            "intent": "chat",
            "symbols": [],
            "decision": False,
            "scope": "holdings",
            "reason": "外层直接回答",
            "facts": packet,
        }
    if data.get("action") == "handoff":
        symbols = [str(c) for c in (data.get("symbols") or []) if str(c).strip()]
        scope = str(data.get("scope") or "holdings")
        if scope not in _SCOPES:
            scope = "named" if symbols else "holdings"
        decision = data.get("decision")
        return {
            "action": "handoff",
            "reply": None,
            "intent": _normalize_intent(data.get("intent")),
            "symbols": symbols,
            "decision": True if not isinstance(decision, bool) else decision,
            "scope": scope,
            "reason": str(data.get("reason") or "外层交给下游").strip() or "外层交给下游",
            "facts": packet,
        }
    if text:
        return {
            "action": "reply",
            "reply": text,
            "intent": "chat",
            "symbols": [],
            "decision": False,
            "scope": "holdings",
            "reason": "外层直接回答",
            "facts": packet,
        }
    return _handoff(packet, reason="外层没有给出可用结论")


def run_outer_agent(
    query: str,
    *,
    profile: str = "interactive",
    should_cancel: Callable[[], bool] | None = None,
    complete: CompleteFn | None = None,
) -> dict[str, Any]:
    """跑最外层。complete 只在测试里替换模型。"""
    packet = empty_packet()
    if should_cancel and should_cancel():
        from .runtime import PipelineCancelled

        raise PipelineCancelled("用户取消")
    if complete is None:
        from .llm_client import llm_ready

        if not llm_ready():
            return _offline(query, packet)

    from .llm_client import chat_with_tools
    from .llm_roles import model_name, resolve

    spec = resolve("outer", profile)
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": _OUTER_SYSTEM + "\n\nfacts=" + json.dumps(packet, ensure_ascii=False)},
        {"role": "user", "content": (query or "").strip() or "你好"},
    ]
    caller = complete
    for _ in range(3):
        if should_cancel and should_cancel():
            from .runtime import PipelineCancelled

            raise PipelineCancelled("用户取消")
        if caller is None:
            message = chat_with_tools(
                messages=messages,
                tools=TOOLS,
                model=model_name(spec),
                temperature=0.0,
                timeout=spec.timeout_s,
                thinking=spec.thinking,
            )
        else:
            message = caller(messages, TOOLS)
        calls = _read_tool_calls(message)
        if not calls:
            return _finish_from_text(str(message.get("content") or ""), packet)
        messages.append(
            {
                "role": "assistant",
                "content": message.get("content") or "",
                "tool_calls": [
                    {
                        "id": call["id"],
                        "type": "function",
                        "function": {
                            "name": call["name"],
                            "arguments": json.dumps(call["arguments"], ensure_ascii=False),
                        },
                    }
                    for call in calls
                ],
            }
        )
        for call in calls:
            result = execute_tool(call["name"], call["arguments"])
            packet["lookups"].append(
                {"tool": call["name"], "arguments": call["arguments"], "result": result}
            )
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": call["id"],
                    "content": json.dumps(result, ensure_ascii=False),
                }
            )
    return _handoff(packet, reason="基础工具已核对，交给下游")
