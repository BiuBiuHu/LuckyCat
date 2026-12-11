"""最外层助手的基础工具。

日期、交易日、代码和持仓归属在这里算一次。下游只读这份结果，不再各自查询。
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from typing import Any

from .trading_calendar import is_trading_day, next_trading_days, previous_trading_day

TZ = timezone(timedelta(hours=8))
_WEEKDAYS = "一二三四五六日"

TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "beijing_clock",
            "description": "读取北京时间的今天、星期，以及今天是不是 A 股交易日。",
            "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "trading_day",
            "description": "查询某一个公历日期是不是 A 股交易日，并给出前一个、后一个交易日。",
            "parameters": {
                "type": "object",
                "properties": {
                    "date": {
                        "type": "string",
                        "description": "公历日期 YYYY-MM-DD。不填则查今天。",
                    }
                },
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "normalize_code",
            "description": "把 6 位代码或带后缀的代码收成交易所代码，如 600519.SH。不能凭名称编造代码。",
            "parameters": {
                "type": "object",
                "properties": {"text": {"type": "string", "description": "用户原文里的代码或一小段话"}},
                "required": ["text"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "lookup_symbol",
            "description": "在持仓和关注列表里查找名称或代码，返回是否持有、是否在关注列表。",
            "parameters": {
                "type": "object",
                "properties": {"text": {"type": "string", "description": "名称或代码"}},
                "required": ["text"],
                "additionalProperties": False,
            },
        },
    },
]


def _now(now: datetime | None = None) -> datetime:
    if now is None:
        now = datetime.now(TZ)
    if now.tzinfo is None:
        return now.replace(tzinfo=TZ)
    return now.astimezone(TZ)


def ambient_facts(now: datetime | None = None) -> dict[str, Any]:
    """每次提问都带上的事实，不需要模型决定要不要查。"""
    current = _now(now)
    as_of = current.strftime("%Y-%m-%d")
    return {
        "timezone": "Asia/Shanghai",
        "as_of": as_of,
        "date_label": f"{current.year}年{current.month}月{current.day}日",
        "weekday": _WEEKDAYS[current.weekday()],
        "time": current.strftime("%H:%M"),
        "is_trading_day": bool(is_trading_day(as_of)),
        "previous_trading_day": previous_trading_day(as_of),
    }


def empty_packet(now: datetime | None = None) -> dict[str, Any]:
    return {"ambient": ambient_facts(now), "lookups": []}


def render_facts(facts: dict[str, Any] | None) -> str:
    """写进下游每个角色提示里的同一段话。"""
    if not isinstance(facts, dict):
        return ""
    ambient = facts.get("ambient") or {}
    lookups = facts.get("lookups") or []
    if not ambient and not lookups:
        return ""
    lines = ["基础事实（北京时间，已核对，不要改写）："]
    if ambient:
        trading = "是" if ambient.get("is_trading_day") else "否"
        lines.append(
            f"- 今天：{ambient.get('date_label')} 星期{ambient.get('weekday')}（{ambient.get('as_of')} {ambient.get('time')}）"
        )
        lines.append(
            f"- 今天是否交易日：{trading}；上一交易日 {ambient.get('previous_trading_day')}"
        )
    for item in lookups:
        if not isinstance(item, dict):
            continue
        lines.append(
            f"- 工具 {item.get('tool')}：{json.dumps(item.get('result'), ensure_ascii=False)}"
        )
    return "\n".join(lines)


def with_facts(user: str, facts: dict[str, Any] | None) -> str:
    block = render_facts(facts)
    if not block:
        return user
    return f"{block}\n\n{user}"


def _normalize_one(text: str) -> str | None:
    from .follow_symbols import normalize_code

    try:
        return normalize_code(text)
    except ValueError:
        return None


def tool_beijing_clock() -> dict[str, Any]:
    return ambient_facts()


def tool_trading_day(date: str | None = None) -> dict[str, Any]:
    raw = (date or "").strip()
    as_of = raw[:10] if raw else ambient_facts()["as_of"]
    try:
        day = datetime.strptime(as_of, "%Y-%m-%d").date()
    except ValueError:
        return {"error": "日期需要 YYYY-MM-DD", "date": raw}
    nxt = next_trading_days(day + timedelta(days=1), n=1)
    return {
        "date": as_of,
        "is_trading_day": bool(is_trading_day(day)),
        "previous_trading_day": previous_trading_day(day),
        "next_trading_day": nxt[0] if nxt else "",
    }


def tool_normalize_code(text: str) -> dict[str, Any]:
    raw = (text or "").strip()
    codes: list[str] = []
    direct = _normalize_one(raw)
    if direct:
        codes.append(direct)
    for piece in re.findall(r"\d{6}", raw):
        code = _normalize_one(piece)
        if code and code not in codes:
            codes.append(code)
    return {"text": raw, "codes": codes}


def tool_lookup_symbol(text: str) -> dict[str, Any]:
    from .nodes import _intent_universe

    raw = (text or "").strip()
    universe = _intent_universe()
    codes = tool_normalize_code(raw)["codes"]
    matches: list[dict[str, Any]] = []
    seen: set[str] = set()

    def add(row: dict[str, Any]) -> None:
        code = str(row.get("code") or "")
        if not code or code in seen:
            return
        seen.add(code)
        matches.append(
            {
                "code": code,
                "name": row.get("name") or code,
                "held": bool(row.get("held")),
                "watchlist": not bool(row.get("held")),
            }
        )

    for row in universe:
        code = str(row.get("code") or "")
        name = str(row.get("name") or "")
        if code and code in codes:
            add(row)
            continue
        if raw and name and (raw in name or name in raw):
            add(row)
    return {"text": raw, "codes": codes, "matches": matches}


def execute_tool(
    name: str,
    arguments: dict[str, Any] | None = None,
    *,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """执行工具。context 可含 owner / image_session_id / image_recognize_calls / schedule_trigger。"""
    args = arguments or {}
    ctx = context or {}
    schedule_trigger = bool(ctx.get("schedule_trigger"))
    if name == "beijing_clock":
        return tool_beijing_clock()
    if name == "trading_day":
        return tool_trading_day(str(args.get("date") or ""))
    if name == "normalize_code":
        return tool_normalize_code(str(args.get("text") or ""))
    if name == "lookup_symbol":
        return tool_lookup_symbol(str(args.get("text") or ""))
    if name == "image_recognize":
        from .portfolio_tools import tool_image_recognize

        sid = str(ctx.get("image_session_id") or "").strip()
        calls = int(ctx.get("image_recognize_calls") or 0)
        out = tool_image_recognize(
            session_id=sid,
            focus=str(args.get("focus") or ""),
            image_id=(str(args["image_id"]).strip() if args.get("image_id") else None),
            call_count=calls,
        )
        if out.get("ok") or out.get("call_count"):
            ctx["image_recognize_calls"] = int(out.get("call_count") or calls)
        return out
    if name == "update_portfolio":
        if schedule_trigger:
            return {"ok": False, "error": "定时任务触发上下文禁止修改持仓"}
        from .portfolio_tools import tool_update_portfolio

        owner = str(ctx.get("owner") or "").strip()
        if not owner:
            return {"ok": False, "error": "未绑定用户，无法更新持仓"}
        return tool_update_portfolio(
            owner=owner,
            action=str(args.get("action") or ""),
            positions=list(args.get("positions") or []),
            codes=list(args.get("codes") or []),
            cash_cny=args.get("cash_cny"),
            confirmed=bool(args.get("confirmed")),
            reason=str(args.get("reason") or ""),
        )
    if name == "undo_portfolio":
        if schedule_trigger:
            return {"ok": False, "error": "定时任务触发上下文禁止撤销持仓"}
        from .portfolio_tools import tool_undo_portfolio

        owner = str(ctx.get("owner") or "").strip()
        if not owner:
            return {"ok": False, "error": "未绑定用户，无法撤销持仓"}
        return tool_undo_portfolio(owner=owner)
    if name == "list_capabilities":
        from .schedule_tools import tool_list_capabilities

        owner = str(ctx.get("owner") or "").strip()
        return tool_list_capabilities(owner, args)
    if name == "schedule_task":
        from .schedule_tools import tool_schedule_task

        owner = str(ctx.get("owner") or "").strip()
        if not owner:
            return {"ok": False, "error": "未绑定用户"}
        if schedule_trigger:
            return {"ok": False, "error": "定时触发上下文不可再创建任务"}
        return tool_schedule_task(owner, args)
    if name == "list_tasks":
        from .schedule_tools import tool_list_tasks

        owner = str(ctx.get("owner") or "").strip()
        if not owner:
            return {"ok": False, "error": "未绑定用户"}
        return tool_list_tasks(owner, args)
    if name == "cancel_task":
        from .schedule_tools import tool_cancel_task

        owner = str(ctx.get("owner") or "").strip()
        if not owner:
            return {"ok": False, "error": "未绑定用户"}
        if schedule_trigger:
            return {"ok": False, "error": "定时触发上下文不可取消任务"}
        return tool_cancel_task(owner, args)
    return {"error": f"未知工具 {name}"}
