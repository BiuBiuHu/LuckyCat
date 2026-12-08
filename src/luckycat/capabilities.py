"""可注册能力（capability）抽象。

每个能力有稳定的 `capability_id`，纯分析入口：入参明确、返回「正文 + 结构化数据」。
调度器把能力挂到用户定时任务上；本模块提供注册表与统一调用，**不**负责任何触发规则。

扩展约定：
- 盘前复盘：`premarket_review`（见 luckycat.premarket_review）
- 盘后总结等：另注册（如 `closing_review`）——不要把名称/逻辑写死在调度或对话层

调度侧冻结约定（见 `register` / `invoke`）：
  handler(*, owner, params, context) -> dict
  context 至少含 schedule_trigger / readonly / tenant_id
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Callable

CapabilityFn = Callable[..., dict[str, Any]]

# 调度 invoke 时从 params 中剥离、并入 context 的保留键
_CONTEXT_KEYS = frozenset(
    {
        "schedule_trigger",
        "tenant_id",
        "task_id",
        "kind",
        "schedule",
        "readonly",
        "mode",
        "_context",
    }
)


@dataclass(frozen=True)
class CapabilitySpec:
    """能力元数据（供对话路由 / 调度注册表发现）。"""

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


@dataclass
class CapabilityView:
    """调度 / 顾问侧视图（兼容冻结 API：.name / .handler / .default_mode）。"""

    id: str
    name: str
    description: str
    params_schema: dict[str, Any]
    readonly: bool
    default_mode: str
    handler: CapabilityFn | None
    entry: str = ""
    triggers: tuple[str, ...] = ()


_REGISTRY: dict[str, CapabilitySpec] = {}
_HANDLERS: dict[str, CapabilityFn] = {}
_DEFAULT_MODES: dict[str, str] = {}
_CONTEXT_HANDLERS: set[str] = set()
_BUILTINS_LOADED = False
_BUILTINS_LOADING = False


def register_capability(spec: CapabilitySpec, handler: CapabilityFn) -> None:
    if not spec.id or not callable(handler):
        raise ValueError("capability id 与 handler 必填")
    _REGISTRY[spec.id] = spec
    _HANDLERS[spec.id] = handler


def list_capabilities() -> list[dict[str, Any]]:
    ensure_builtin_capabilities_loaded()
    return [asdict(s) for s in _REGISTRY.values()]


def get_capability(capability_id: str) -> dict[str, Any] | None:
    ensure_builtin_capabilities_loaded()
    spec = _REGISTRY.get((capability_id or "").strip())
    return asdict(spec) if spec else None


def run_capability(
    capability_id: str,
    *,
    owner: str,
    **params: Any,
) -> dict[str, Any]:
    """统一调用入口：所有能力都接受 owner + 可选覆盖项。

    返回至少含：ok / capability_id / text / data；业务细节在 data 内。
    调度触发请优先用 `invoke(..., context={schedule_trigger: True, ...})`，
    以免把 context 字段误传给原生 handler（如 premarket_review）。
    """
    ensure_builtin_capabilities_loaded()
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

    # 冻结 handler：把保留键收成 context
    if capability_id in _CONTEXT_HANDLERS:
        context: dict[str, Any] = {}
        raw_ctx = params.pop("_context", None)
        if isinstance(raw_ctx, dict):
            context.update(raw_ctx)
        call_params: dict[str, Any] = {}
        for k, v in list(params.items()):
            if k in _CONTEXT_KEYS:
                if k != "_context":
                    context[k] = v
            else:
                call_params[k] = v
        spec = _REGISTRY.get(capability_id)
        context.setdefault("readonly", bool(spec.readonly) if spec else True)
        try:
            out = handler(owner=owner, params=call_params, context=context)
        except Exception as e:  # noqa: BLE001
            return CapabilityResult(
                ok=False,
                capability_id=capability_id,
                text="",
                errors=[f"{type(e).__name__}: {str(e)[:300]}"],
                reason=str(e)[:300],
            ).as_dict()
    else:
        # 原生 PR#13 handler：只传业务 params
        try:
            out = handler(owner=owner, **params)
        except TypeError as e:
            return CapabilityResult(
                ok=False,
                capability_id=capability_id,
                text="",
                errors=[f"TypeError: {str(e)[:300]}"],
                reason=str(e)[:300],
            ).as_dict()
        except Exception as e:  # noqa: BLE001
            return CapabilityResult(
                ok=False,
                capability_id=capability_id,
                text="",
                errors=[f"{type(e).__name__}: {str(e)[:300]}"],
                reason=str(e)[:300],
            ).as_dict()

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
        meta = out.get("meta") if isinstance(out.get("meta"), dict) else None
        if meta is not None:
            data = dict(meta)
        else:
            data = {
                k: v
                for k, v in out.items()
                if k
                not in {
                    "text",
                    "assistant_text",
                    "ok",
                    "skipped",
                    "reason",
                    "errors",
                    "error",
                    "meta",
                }
            }
    ok = bool(out.get("ok", True))
    if "ok" not in out and out.get("error"):
        ok = False
    result = {
        "ok": ok,
        "capability_id": capability_id,
        "text": text,
        "data": data,
        "skipped": bool(out.get("skipped")),
        "reason": out.get("reason") or out.get("error"),
        "errors": list(out.get("errors") or ([] if not out.get("error") else [str(out.get("error"))])),
        "meta": out.get("meta") if isinstance(out.get("meta"), dict) else data,
    }
    if out.get("error") and not result.get("error"):
        result["error"] = str(out.get("error"))
    elif not ok and not result.get("error"):
        result["error"] = str(result.get("reason") or "capability_failed")
    # 兼容旧字段名（对话/CLI 仍可读 assistant_text）
    result["assistant_text"] = text
    return result


def ensure_builtin_capabilities_loaded() -> None:
    """导入内置能力模块以完成 register（幂等）。"""
    global _BUILTINS_LOADED, _BUILTINS_LOADING
    if _BUILTINS_LOADED or _BUILTINS_LOADING:
        return
    _BUILTINS_LOADING = True
    try:
        # 延迟导入避免环依赖
        from . import premarket_review as _pm  # noqa: F401
        from . import schedule_capabilities as _sc  # noqa: F401

        _ = _pm.CAPABILITY_ID
        _sc.ensure_schedule_capabilities()
        _BUILTINS_LOADED = True
    finally:
        _BUILTINS_LOADING = False


# ----- 调度侧冻结 API（register / get / invoke / list_capability_summaries）-----


def _default_mode_of(spec: CapabilitySpec) -> str:
    if spec.id in _DEFAULT_MODES:
        return _DEFAULT_MODES[spec.id]
    schema = spec.params_schema or {}
    # 兼容两种 schema：扁平 param 说明 vs JSON-ish properties.mode.enum
    props = schema.get("properties") if isinstance(schema.get("properties"), dict) else schema
    mode = props.get("mode") if isinstance(props, dict) else None
    if isinstance(mode, dict):
        enum = mode.get("enum") or []
        default = mode.get("default")
        if default in ("flash", "full", "none"):
            return str(default)
        if "flash" in enum:
            return "flash"
    return "flash"


def get(capability_id: str) -> CapabilityView | None:
    """调度/顾问侧：返回带 .handler / .name 的视图。"""
    ensure_builtin_capabilities_loaded()
    cid = (capability_id or "").strip()
    spec = _REGISTRY.get(cid)
    if spec is None:
        return None
    return CapabilityView(
        id=spec.id,
        name=spec.title,
        description=spec.description,
        params_schema=dict(spec.params_schema or {}),
        readonly=bool(spec.readonly),
        default_mode=_default_mode_of(spec),
        handler=_HANDLERS.get(cid),
        entry=spec.entry,
        triggers=tuple(spec.triggers or ()),
    )


def list_capability_summaries(*, for_agent: bool = True) -> list[dict[str, Any]]:
    ensure_builtin_capabilities_loaded()
    rows = []
    for spec in sorted(_REGISTRY.values(), key=lambda s: s.id):
        handler = _HANDLERS.get(spec.id)
        if for_agent and handler is None:
            continue
        rows.append(
            {
                "id": spec.id,
                "name": spec.title,
                "description": spec.description,
                "readonly": bool(spec.readonly),
                "default_mode": _default_mode_of(spec),
                "params_schema": dict(spec.params_schema or {}),
            }
        )
    return rows


def register(
    capability_id: str,
    *,
    name: str,
    description: str,
    params_schema: dict[str, Any] | None = None,
    readonly: bool = True,
    default_mode: str = "flash",
    handler: CapabilityFn | None = None,
    replace: bool = False,
    entry: str = "",
    triggers: tuple[str, ...] | list[str] | None = None,
) -> CapabilityView:
    """调度侧注册：handler 使用冻结签名 (*, owner, params, context)。

    底层写入同一套 `register_capability` 注册表，与 PR#13 的
    `run_capability` / `list_capabilities` 共用。
    """
    cid = (capability_id or "").strip()
    if not cid:
        raise ValueError("capability_id 不能为空")
    mode = (default_mode or "flash").strip().lower()
    if mode not in {"flash", "full", "none"}:
        raise ValueError("default_mode 须为 flash|full|none")
    if cid in _HANDLERS and not replace and handler is not None:
        existing = get(cid)
        if existing and existing.handler is not None:
            raise ValueError(f"capability 已注册: {cid}（传 replace=True 覆盖）")
    if handler is None and cid not in _HANDLERS:
        # 仅占位元数据：仍要求有 handler 才 register_capability；跳过
        _DEFAULT_MODES[cid] = mode
        return CapabilityView(
            id=cid,
            name=(name or cid).strip(),
            description=(description or "").strip(),
            params_schema=params_schema or {"type": "object", "properties": {}},
            readonly=bool(readonly),
            default_mode=mode,
            handler=None,
            entry=entry or f"luckycat.capabilities:{cid}",
            triggers=tuple(triggers or ()),
        )
    if handler is None:
        return get(cid)  # type: ignore[return-value]

    spec = CapabilitySpec(
        id=cid,
        title=(name or cid).strip(),
        description=(description or "").strip(),
        entry=entry or f"luckycat.schedule_capabilities:{cid}",
        readonly=bool(readonly),
        params_schema=params_schema or {"type": "object", "properties": {}},
        triggers=tuple(triggers or ()),
    )
    register_capability(spec, handler)
    _CONTEXT_HANDLERS.add(cid)
    _DEFAULT_MODES[cid] = mode
    return get(cid)  # type: ignore[return-value]


def invoke(
    capability_id: str,
    *,
    owner: str,
    params: dict[str, Any] | None = None,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """调度触发入口：冻结 context + 只读校验，再走 run_capability。"""
    ensure_builtin_capabilities_loaded()
    cid = (capability_id or "").strip()
    view = get(cid)
    if view is None:
        return {"ok": False, "error": f"未知能力: {cid}", "capability_id": cid, "text": ""}
    if view.handler is None:
        return {"ok": False, "error": f"能力未实现: {cid}", "capability_id": cid, "text": ""}
    ctx = dict(context or {})
    ctx.setdefault("readonly", view.readonly)
    if ctx.get("schedule_trigger") and not view.readonly:
        return {
            "ok": False,
            "error": f"定时触发禁止可变能力「{cid}」（readonly=false）",
            "capability_id": cid,
            "text": "",
        }
    call_params = dict(params or {})
    if cid in _CONTEXT_HANDLERS:
        out = run_capability(cid, owner=owner, _context=ctx, **call_params)
    else:
        # 原生能力（如 premarket_review）：不把 context 键塞进 **params
        if ctx.get("schedule_trigger") and cid == "premarket_review":
            # 调度器会统一推送，避免能力内再推微信
            call_params.setdefault("notify", False)
            call_params.setdefault("persist", True)
        out = run_capability(cid, owner=owner, **call_params)
    if not out.get("ok") and not out.get("error"):
        out["error"] = str(out.get("reason") or "capability_failed")
    if "meta" not in out or not isinstance(out.get("meta"), dict):
        data = out.get("data")
        out["meta"] = data if isinstance(data, dict) else {}
    return out


def notify_owner_for_tenant(tid: str) -> str:
    """租户 id → 微信凭据目录名（避免 capabilities↔scheduler 循环依赖）。"""
    from . import tenant

    if tid == tenant.OWNER:
        try:
            from .weixin_clawbot import default_notify_owner

            return default_notify_owner() or "admin"
        except Exception:  # noqa: BLE001
            return "admin"
    return tid
