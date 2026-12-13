"""顾问工具：schedule_task / list_tasks / cancel_task / list_capabilities。"""

from __future__ import annotations

from typing import Any

from . import capabilities as caps
from .portfolio_store import is_guest, resolve_tenant_id
from . import schedule_store as store

SCHEDULE_TASK_TOOL: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "schedule_task",
        "description": (
            "创建或更新定时任务。两层：触发规则 kind+时刻/价格，以及能力 capability_id+params。"
            "先 list_capabilities 选能力。收盘后用 slot=after_close（默认 15:30）。"
            "定时触发只读；完整复盘仅当能力 params.mode=full。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "kind": {
                    "type": "string",
                    "enum": ["trading_day_time", "one_shot", "price_alert"],
                },
                "capability_id": {
                    "type": "string",
                    "description": "如 advisor_prompt / premarket_review / closing_review / holdings_snapshot / price_alert",
                },
                "params": {
                    "type": "object",
                    "description": "能力参数，如 {prompt, mode} 或价格提醒 note",
                },
                "time": {"type": "string", "description": "HH:MM"},
                "slot": {"type": "string", "description": "after_close → 15:30"},
                "at": {"type": "string", "description": "一次性 ISO/本地时间"},
                "code": {"type": "string"},
                "price": {"type": "number"},
                "op": {"type": "string", "enum": ["below", "above"]},
                "task_id": {"type": "string", "description": "更新已有任务"},
            },
            "required": ["kind", "capability_id"],
            "additionalProperties": False,
        },
    },
}

LIST_TASKS_TOOL: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "list_tasks",
        "description": "列出当前用户的定时任务（默认仅 active）。",
        "parameters": {
            "type": "object",
            "properties": {
                "status": {
                    "type": "string",
                    "enum": ["active", "paused", "cancelled", "done", "all"],
                }
            },
            "additionalProperties": False,
        },
    },
}

CANCEL_TASK_TOOL: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "cancel_task",
        "description": "取消（软删）一条定时任务。",
        "parameters": {
            "type": "object",
            "properties": {"task_id": {"type": "string"}},
            "required": ["task_id"],
            "additionalProperties": False,
        },
    },
}

LIST_CAPABILITIES_TOOL: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "list_capabilities",
        "description": "列出可挂到定时任务上的能力（id/名称/参数/是否只读）。创建任务前先调用。",
        "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
    },
}


def schedule_tool_defs() -> list[dict[str, Any]]:
    return [LIST_CAPABILITIES_TOOL, SCHEDULE_TASK_TOOL, LIST_TASKS_TOOL, CANCEL_TASK_TOOL]


def tool_list_capabilities(_owner: str, _args: dict[str, Any] | None = None) -> dict[str, Any]:
    rows = caps.list_capability_summaries(for_agent=True)
    lines = [
        f"- {r['id']}: {r['name']}（{r['default_mode']}，"
        f"{'只读' if r['readonly'] else '可变'}）— {r['description']}"
        for r in rows
    ]
    return {
        "ok": True,
        "capabilities": rows,
        "summary_text": "可选能力：\n" + ("\n".join(lines) if lines else "（无）"),
    }


def tool_schedule_task(owner: str, args: dict[str, Any]) -> dict[str, Any]:
    tid = resolve_tenant_id(owner)
    if is_guest(tid):
        return {"ok": False, "error": "游客不可使用定时任务"}
    kind = str(args.get("kind") or "").strip()
    capability_id = str(args.get("capability_id") or "").strip()
    task_id = str(args.get("task_id") or "").strip() or None
    title = str(args.get("title") or "").strip()
    params = dict(args.get("params") or {}) if isinstance(args.get("params"), dict) else {}

    schedule: dict[str, Any] = {}
    if kind == "trading_day_time":
        if args.get("slot"):
            schedule["slot"] = args.get("slot")
        if args.get("time"):
            schedule["time"] = args.get("time")
        elif str(args.get("slot") or "") in ("after_close", "close", "收盘后"):
            schedule["slot"] = "after_close"
        elif capability_id == "premarket_review":
            # 与 premarket_review.SUGGESTED_DEFAULT_TIME 对齐（默认 09:00）
            try:
                from .premarket_review import SUGGESTED_DEFAULT_TIME

                schedule["time"] = SUGGESTED_DEFAULT_TIME
            except Exception:  # noqa: BLE001
                schedule["time"] = "09:00"
        else:
            return {"ok": False, "error": "请提供 time=HH:MM 或 slot=after_close"}
    elif kind == "one_shot":
        schedule["at"] = args.get("at")
    elif kind == "price_alert":
        schedule = {
            "code": args.get("code") or params.get("code"),
            "price": args.get("price") if args.get("price") is not None else params.get("price"),
            "op": args.get("op") or params.get("op") or "below",
        }
        capability_id = capability_id or "price_alert"
    else:
        return {"ok": False, "error": f"未知 kind: {kind}"}

    # 兼容：若未给 params.prompt 但 title 像话术，塞进 advisor 类能力
    if capability_id in ("advisor_prompt", "closing_review", "premarket_review"):
        if not params.get("prompt") and title:
            params["prompt"] = title

    if task_id:
        return store.update_task(
            owner=tid,
            task_id=task_id,
            title=title or None,
            schedule=schedule,
            capability_id=capability_id or None,
            params=params or None,
            status="active",
        )
    if not capability_id:
        return {"ok": False, "error": "需要 capability_id（先 list_capabilities）"}
    if not title:
        spec = caps.get(capability_id)
        title = (spec.name if spec else capability_id)[:40]
    return store.create_task(
        owner=tid,
        title=title,
        kind=kind,
        schedule=schedule,
        capability_id=capability_id,
        params=params,
    )


def tool_list_tasks(owner: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
    tid = resolve_tenant_id(owner)
    if is_guest(tid):
        return {"ok": False, "error": "游客不可使用定时任务"}
    args = args or {}
    status = str(args.get("status") or "active").strip()
    include = status == "all"
    st = None if include else status
    tasks = store.list_tasks(owner=tid, status=st, include_cancelled=include)
    lines = []
    for t in tasks:
        nxt = t.get("next_run_at") or ("盯盘轮询" if t.get("kind") == "price_alert" else "-")
        lines.append(
            f"- [{t.get('status')}] {t.get('id')} {t.get('title')} · "
            f"{t.get('kind')} → {t.get('capability_id')} · 下次 {nxt}"
        )
    return {
        "ok": True,
        "count": len(tasks),
        "tasks": tasks,
        "summary_text": "\n".join(lines) if lines else "当前没有定时任务。",
    }


def tool_cancel_task(owner: str, args: dict[str, Any]) -> dict[str, Any]:
    tid = resolve_tenant_id(owner)
    if is_guest(tid):
        return {"ok": False, "error": "游客不可使用定时任务"}
    task_id = str(args.get("task_id") or "").strip()
    if not task_id:
        return {"ok": False, "error": "需要 task_id"}
    out = store.cancel_task(owner=tid, task_id=task_id)
    if out.get("ok"):
        out["summary_text"] = f"已取消定时任务 {task_id}"
    return out
