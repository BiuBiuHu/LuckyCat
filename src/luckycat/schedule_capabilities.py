"""调度侧内置能力：以冻结 handler(*, owner, params, context) 注册到同一 capabilities 表。

盘前复盘 `premarket_review` 由 luckycat.premarket_review 以原生签名注册；
本模块不覆盖它，只补充顾问可挂定时的其它能力。
"""

from __future__ import annotations

from typing import Any

from .capabilities import register

_LOADED = False


def _strip_disclaimer(text: str) -> str:
    try:
        from .schema import DISCLAIMER

        if DISCLAIMER in (text or ""):
            return (text or "").replace(DISCLAIMER, "").strip()
    except Exception:  # noqa: BLE001
        pass
    return (text or "").strip()


def _cap_advisor_prompt(
    *, owner: str, params: dict[str, Any], context: dict[str, Any]
) -> dict[str, Any]:
    """自由提问短答（默认 flash）；完整复盘仅当 params.mode=full 或 full_review。"""
    from . import tenant
    from .capabilities import notify_owner_for_tenant
    from .weixin_advisor import run_weixin_advisor

    prompt = str(params.get("prompt") or params.get("text") or "").strip()
    if not prompt:
        return {"ok": False, "error": "advisor_prompt 需要 params.prompt"}
    mode = str(params.get("mode") or context.get("mode") or "flash").strip().lower()
    full = mode == "full" or bool(params.get("full_review"))
    tid = str(context.get("tenant_id") or owner)
    owner_key = notify_owner_for_tenant(tid) if tid == tenant.OWNER else tid

    if full:
        from .daily_job import run_daily
        import os

        with tenant.use(tid):
            dmode = (os.environ.get("LUCKYCAT_SCHEDULE_FULL_MODE") or "dry_run").strip() or "dry_run"
            result = run_daily(mode=dmode, notify=False)
        text = (
            f"完整复盘完成（mode={dmode}）。门控={result.get('gate') or '—'}；"
            f"看板={result.get('board_path') or '—'}。\n原话术：{prompt[:120]}"
        )
        return {"ok": True, "text": _strip_disclaimer(text), "meta": {"mode": "full"}}

    with tenant.use(tid):
        out = run_weixin_advisor(
            owner=owner_key if tid == tenant.OWNER else tid,
            text=prompt,
            schedule_trigger=True,
        )
    return {
        "ok": bool(out.get("ok", True)),
        "text": _strip_disclaimer(str(out.get("assistant_text") or "")),
        "meta": {
            "mode": "flash",
            "conversation_id": out.get("conversation_id"),
            "path": out.get("path"),
        },
    }


def _cap_holdings_snapshot(
    *, owner: str, params: dict[str, Any], context: dict[str, Any]
) -> dict[str, Any]:
    from . import tenant
    from .weixin_advisor import _holdings_snapshot_text

    tid = str(context.get("tenant_id") or owner)
    with tenant.use(tid):
        body = _holdings_snapshot_text(tid if tid != tenant.OWNER else owner)
    focus = str(params.get("focus") or "").strip()
    text = f"持仓快照：\n{body}"
    if focus:
        text = f"{text}\n（关注：{focus}）"
    return {"ok": True, "text": _strip_disclaimer(text), "meta": {}}


def _cap_price_alert(
    *, owner: str, params: dict[str, Any], context: dict[str, Any]
) -> dict[str, Any]:
    """价格条件命中后的通知正文（条件本身在 trigger.schedule 里）。"""
    code = str(params.get("code") or context.get("code") or "").strip()
    last = params.get("last", context.get("last"))
    op = str(params.get("op") or context.get("op") or "").strip()
    price = params.get("price", context.get("price"))
    note = str(params.get("note") or "").strip()
    text = f"价格提醒：{code} 现价 {last}，条件 {op} {price}。"
    if note:
        text += f"\n{note}"
    return {"ok": True, "text": _strip_disclaimer(text), "meta": {"code": code, "last": last}}


def _cap_closing_review(
    *, owner: str, params: dict[str, Any], context: dict[str, Any]
) -> dict[str, Any]:
    """盘后总结：默认走 advisor 短答模板；可被专用实现 replace。"""
    prompt = str(params.get("prompt") or "请总结今日持仓与门控，收盘后简报。").strip()
    return _cap_advisor_prompt(
        owner=owner,
        params={**params, "prompt": prompt, "mode": params.get("mode") or "flash"},
        context=context,
    )


def ensure_schedule_capabilities() -> None:
    """幂等注册调度侧内置能力（不覆盖已存在的 premarket_review）。"""
    global _LOADED
    if _LOADED:
        return
    builtins = [
        (
            "advisor_prompt",
            "自由提问",
            "到点把 prompt 交给顾问短答（flash）；params.mode=full 才完整复盘",
            {
                "type": "object",
                "properties": {
                    "prompt": {"type": "string"},
                    "mode": {"type": "string", "enum": ["flash", "full"], "default": "flash"},
                },
                "required": ["prompt"],
            },
            True,
            "flash",
            _cap_advisor_prompt,
        ),
        (
            "holdings_snapshot",
            "持仓快照",
            "推送当前持仓摘要，不调完整复盘图",
            {
                "type": "object",
                "properties": {"focus": {"type": "string"}},
            },
            True,
            "none",
            _cap_holdings_snapshot,
        ),
        (
            "price_alert",
            "价格提醒通知",
            "价格条件命中后的通知文案（触发规则在 schedule 层）",
            {
                "type": "object",
                "properties": {
                    "code": {"type": "string"},
                    "op": {"type": "string"},
                    "price": {"type": "number"},
                    "note": {"type": "string"},
                },
            },
            True,
            "none",
            _cap_price_alert,
        ),
        (
            "closing_review",
            "盘后总结",
            "收盘后短总结；可后续替换为专用实现",
            {
                "type": "object",
                "properties": {
                    "prompt": {"type": "string"},
                    "mode": {"type": "string", "enum": ["flash", "full"], "default": "flash"},
                },
            },
            True,
            "flash",
            _cap_closing_review,
        ),
    ]
    from . import capabilities as caps

    for cid, name, desc, schema, ro, mode, handler in builtins:
        if caps._HANDLERS.get(cid) is not None:  # noqa: SLF001
            continue
        register(
            cid,
            name=name,
            description=desc,
            params_schema=schema,
            readonly=ro,
            default_mode=mode,
            handler=handler,
            replace=True,
        )
    _LOADED = True
