"""最外层助手：调用基础工具，或把同一份事实交给下游分析。

支持会话图片（image_recognize）与按用户持仓工具（update_portfolio / undo_portfolio）。
"""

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

会话消息历史（若有）与上一轮识图提取/待确认方案都属于同一对话，必须沿用，不要装作没见过截图或清单。
若会话带有图片：可用 image_recognize 识别截图（可带 focus 追问缺字段，同一轮最多 3 次）。
更新用户自己的持仓时用 update_portfolio（upsert/delete/replace/set_cash）；撤销用 undo_portfolio。
整仓替换、大改动、缺股数/成本等含糊信息时：先用文字向用户确认，用户同意后再调用并设 confirmed=true；不要猜测、不要擅自写入。
若用户回复「确认 / 同意 / 整仓替换 / 没错」等，且历史或 pending_update 已有待执行的持仓方案：立刻调用 update_portfolio（action 与 positions 按方案），confirmed=true；不要再问「你有哪些持仓」，不要要求用户重发截图或重打清单。
定时任务是「触发规则 + 能力」两层：先 list_capabilities，再用 schedule_task（kind+时刻/价格，capability_id+params）。
管理用 list_tasks / cancel_task。「收盘后」slot=after_close（默认 15:30）。
能力默认 flash 短答；仅 params.mode=full 才完整复盘。定时触发禁止改持仓。
工具不会改其他用户持仓。微信回复不要附加免责声明。

工具调用结束后，只输出一个 JSON 对象：
{"action":"reply","text":"给用户的话"}
或
{"action":"handoff","intent":"chat|portfolio_review|deep_symbol|macro_only|out_of_scope","reason":"...","symbols":[],"decision":true,"scope":"named|holdings|watchlist|all"}

只靠 facts、历史和工具就能回答的问题用 reply，不要进入分析。
复盘、深研、买卖建议、流动性门控用 handoff。持仓增删改、识图核对、确认写入、撤销用 reply（配合工具）。
身份和闲聊用 reply。不确定时 handoff 且 intent 用 chat。"""

_INTENTS = frozenset({"chat", "portfolio_review", "deep_symbol", "macro_only", "out_of_scope"})
_SCOPES = frozenset({"named", "holdings", "watchlist", "all"})
_CLOCK_ASK = re.compile(
    r"^(?:今天|今日|现在)(?:是)?(?:几号|哪天|那天|哪一天|那一天|星期几|周几|什么日子|日期|交易日吗|是交易日吗)$"
)
_UNDO_ASK = re.compile(r"^(撤销|撤销上次|回滚|undo)[！!。.\s]*$", re.I)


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


def _active_tools(
    *,
    has_images: bool,
    has_owner: bool,
    schedule_trigger: bool = False,
) -> list[dict[str, Any]]:
    tools = list(TOOLS)
    if has_images or has_owner:
        from .portfolio_tools import portfolio_tool_defs

        for t in portfolio_tool_defs():
            name = ((t.get("function") or {}).get("name") or "")
            if name == "image_recognize" and not has_images:
                continue
            if name in ("update_portfolio", "undo_portfolio"):
                if not has_owner or schedule_trigger:
                    continue
            tools.append(t)
    if has_owner and not schedule_trigger:
        from .schedule_tools import schedule_tool_defs

        tools.extend(schedule_tool_defs())
    return tools


def _history_messages(history: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """把近 N 轮 user/assistant 文本塞进模型上下文（截断过长内容）。"""
    out: list[dict[str, Any]] = []
    for row in history or []:
        if not isinstance(row, dict):
            continue
        role = str(row.get("role") or "").strip()
        if role not in {"user", "assistant"}:
            continue
        content = str(row.get("content") or "").strip()
        if not content:
            continue
        if len(content) > 3500:
            content = content[:3490].rstrip() + "\n…(已截断)"
        out.append({"role": role, "content": content})
    return out


def run_outer_agent(
    query: str,
    *,
    profile: str = "interactive",
    should_cancel: Callable[[], bool] | None = None,
    complete: CompleteFn | None = None,
    owner: str | None = None,
    image_session_id: str | None = None,
    history: list[dict[str, Any]] | None = None,
    pending_update: dict[str, Any] | None = None,
    schedule_trigger: bool = False,
) -> dict[str, Any]:
    """跑最外层。complete 只在测试里替换模型。

    owner：持仓工具作用域；image_session_id：会话临时图，先自动识图再交给模型。
    history：同一会话近 N 轮消息；pending_update：待确认的持仓变更方案。
    schedule_trigger：定时触发上下文，禁用改仓与再建任务。
    """
    packet = empty_packet()
    ctx: dict[str, Any] = {
        "owner": (owner or "").strip() or None,
        "image_session_id": (image_session_id or "").strip() or None,
        "image_recognize_calls": 0,
        "schedule_trigger": bool(schedule_trigger),
    }
    if should_cancel and should_cancel():
        from .runtime import PipelineCancelled

        raise PipelineCancelled("用户取消")
    if complete is None:
        from .llm_client import llm_ready

        if not llm_ready():
            # 无模型时：撤销可走工具；有图则提示
            q = (query or "").strip()
            if ctx["owner"] and _UNDO_ASK.match(re.sub(r"\s+", "", q)):
                result = execute_tool("undo_portfolio", {}, context=ctx)
                packet["lookups"].append(
                    {"tool": "undo_portfolio", "arguments": {}, "result": result}
                )
                return {
                    "action": "reply",
                    "reply": str(result.get("summary_text") or result.get("error") or result),
                    "intent": "chat",
                    "symbols": [],
                    "decision": False,
                    "scope": "holdings",
                    "reason": "撤销持仓",
                    "facts": packet,
                }
            return _offline(query, packet)

    from .llm_client import chat_with_tools
    from .llm_roles import model_name, resolve

    has_images = bool(ctx["image_session_id"])
    has_owner = bool(ctx["owner"])
    tools = _active_tools(
        has_images=has_images,
        has_owner=has_owner,
        schedule_trigger=bool(schedule_trigger),
    )

    # 有图：先自动 image_recognize 一轮
    auto_vision = None
    if has_images:
        auto_vision = execute_tool("image_recognize", {"focus": ""}, context=ctx)
        packet["lookups"].append(
            {"tool": "image_recognize", "arguments": {"focus": "", "auto": True}, "result": auto_vision}
        )

    user_content = (query or "").strip() or ("请根据附图处理" if has_images else "你好")
    if auto_vision and auto_vision.get("ok"):
        user_content = (
            f"{user_content}\n\n[自动识图结果]\n{auto_vision.get('text') or ''}"
        ).strip()
        if auto_vision.get("structured"):
            user_content += (
                "\n[结构化]\n"
                + json.dumps(auto_vision["structured"], ensure_ascii=False)[:2000]
            )
    elif auto_vision and not auto_vision.get("ok"):
        user_content = (
            f"{user_content}\n\n[自动识图失败] {auto_vision.get('error')}"
        ).strip()

    pending = pending_update if isinstance(pending_update, dict) else None
    if pending and pending.get("positions"):
        packet["pending_update"] = {
            "action": pending.get("action") or "replace",
            "positions": pending.get("positions"),
            "cash_cny": pending.get("cash_cny"),
            "reason": pending.get("reason") or "",
            "source": pending.get("source") or "",
        }
        user_content = (
            f"{user_content}\n\n[待确认持仓方案 pending_update]\n"
            + json.dumps(packet["pending_update"], ensure_ascii=False)[:2500]
        ).strip()

    prior = _history_messages(history)
    system_content = _OUTER_SYSTEM + "\n\nfacts=" + json.dumps(packet, ensure_ascii=False)
    if prior:
        system_content += (
            f"\n\n已附带近 {len(prior)} 条会话历史；确认类回复请承接其中的识图/变更方案。"
        )

    spec = resolve("outer", profile)
    messages: list[dict[str, Any]] = [
        {
            "role": "system",
            "content": system_content,
        },
        *prior,
        {"role": "user", "content": user_content},
    ]
    caller = complete
    # 多轮工具：外层循环略放宽（含识图追问）
    max_rounds = 5 if (has_images or has_owner) else 3
    for _ in range(max_rounds):
        if should_cancel and should_cancel():
            from .runtime import PipelineCancelled

            raise PipelineCancelled("用户取消")
        if caller is None:
            message = chat_with_tools(
                messages=messages,
                tools=tools,
                model=model_name(spec),
                temperature=0.0,
                timeout=max(spec.timeout_s, 60.0 if has_images else spec.timeout_s),
                thinking=spec.thinking,
            )
        else:
            message = caller(messages, tools)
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
            result = execute_tool(call["name"], call["arguments"], context=ctx)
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
