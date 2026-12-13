"""兼容层：内置能力列表。

调度是通用能力，与具体业务解耦。请用 `luckycat.capabilities` 按
`capability_id` 发现/调用。本模块仅作过渡别名，不表达「任务已绑定调度」。
"""

from __future__ import annotations

from typing import Any

from .capabilities import ensure_builtin_capabilities_loaded, get_capability, list_capabilities


def builtin_scheduled_tasks() -> list[dict[str, Any]]:
    """已废弃命名：实际返回可注册能力列表。"""
    ensure_builtin_capabilities_loaded()
    return list_capabilities()


def get_scheduled_task(task_id: str) -> dict[str, Any] | None:
    ensure_builtin_capabilities_loaded()
    return get_capability(task_id)
