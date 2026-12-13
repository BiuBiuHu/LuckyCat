"""可注册能力（capability）抽象。

每个能力有稳定的 `capability_id`，纯分析入口：入参明确、返回「正文 + 结构化数据」。
调度器（其他 worker）日后可把能力挂到用户定时任务上；本模块**不**负责任何调度。

扩展约定：
- 盘前复盘：`premarket_review`
- 盘后总结（将来）：另注册，例如 `postmarket_summary`——不要把名称/逻辑写死在调度或对话层
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Callable

CapabilityFn = Callable[..., dict[str, Any]]


@dataclass(frozen=True)
class CapabilitySpec:
    """能力元数据（供对话路由 / 日后调度注册表发现）。"""

    id: str
    title: str
    description: str
    entry: str
    """导入路径，如 luckycat.premarket_review:run_premarket_review"""
    readonly: bool = True
    """只读：不改持仓 / 不写交易指令；落盘报告与推送由调用方可选开关控制。"""
    params_schema: dict[str, Any] = field(default_factory=dict)
    """参数说明（非 JSON Schema 强制校验，给人与调度器读）。"""
    triggers: tuple[str, ...] = ()
    """对话侧可选触发提示词（仅文档；实际匹配在调用方）。"""


@dataclass
class CapabilityResult:
    ok: bool
    capability_id: str
    text: str
    data: dict[str, Any] = field(default_factory=dict)
    skipped: bool = False
    reason: str | None = None
    errors: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


_REGISTRY: dict[str, CapabilitySpec] = {}
_HANDLERS: dict[str, CapabilityFn] = {}


def register_capability(spec: CapabilitySpec, handler: CapabilityFn) -> None:
    if not spec.id or not callable(handler):
        raise ValueError("capability id 与 handler 必填")
    _REGISTRY[spec.id] = spec
    _HANDLERS[spec.id] = handler


def list_capabilities() -> list[dict[str, Any]]:
    return [asdict(s) for s in _REGISTRY.values()]


def get_capability(capability_id: str) -> dict[str, Any] | None:
    spec = _REGISTRY.get(capability_id)
    return asdict(spec) if spec else None


def run_capability(
    capability_id: str,
    *,
    owner: str,
    **params: Any,
) -> dict[str, Any]:
    """统一调用入口：所有能力都接受 owner + 可选覆盖项。

    返回至少含：ok / capability_id / text / data；业务细节在 data 内。
    """
    handler = _HANDLERS.get(capability_id)
    if handler is None:
        return CapabilityResult(
            ok=False,
            capability_id=capability_id,
            text="",
            skipped=True,
            reason=f"未知能力：{capability_id}",
            errors=[f"unknown_capability:{capability_id}"],
        ).as_dict()
    out = handler(owner=owner, **params)
    if not isinstance(out, dict):
        return CapabilityResult(
            ok=False,
            capability_id=capability_id,
            text="",
            errors=["handler_returned_non_dict"],
        ).as_dict()
    # 规范化：保证 text/data/capability_id
    text = str(out.get("text") or out.get("assistant_text") or "")
    data = out.get("data")
    if not isinstance(data, dict):
        data = {k: v for k, v in out.items() if k not in {"text", "assistant_text", "ok", "skipped", "reason", "errors"}}
    result = {
        "ok": bool(out.get("ok", True)),
        "capability_id": capability_id,
        "text": text,
        "data": data,
        "skipped": bool(out.get("skipped")),
        "reason": out.get("reason"),
        "errors": list(out.get("errors") or []),
    }
    # 兼容旧字段名（对话/CLI 仍可读 assistant_text）
    result["assistant_text"] = text
    return result


def ensure_builtin_capabilities_loaded() -> None:
    """导入内置能力模块以完成 register（幂等）。"""
    # 延迟导入避免环依赖
    from . import premarket_review as _pm  # noqa: F401

    _ = _pm.CAPABILITY_ID
