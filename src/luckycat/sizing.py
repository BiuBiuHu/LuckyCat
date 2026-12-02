"""仓位建议：可机读总资产占比（日更/盘中共用）。"""

from __future__ import annotations

from typing import Any


def coerce_sizing(raw: Any) -> dict[str, Any] | None:
    """旧字符串 / 对象 / null → 统一对象。"""
    if raw is None:
        return None
    if isinstance(raw, dict):
        out = dict(raw)
        if "text" not in out and out.get("target_weight_pct") is not None:
            tw = out["target_weight_pct"]
            mx = out.get("max_weight_pct")
            out["text"] = (
                f"建议至总资产约 {tw:g}%"
                + (f"（上限 {mx:g}%）" if mx is not None else "")
            )
        return out
    text = str(raw).strip()
    if not text:
        return None
    return {"text": text, "target_weight_pct": None, "delta_weight_pct": None}


def propose_sizing(
    *,
    action: str,
    current_weight_pct: float | None,
    max_weight_pct: float | None,
    step_pct: float = 2.0,
    open_max_pct: float = 5.0,
) -> dict[str, Any]:
    """按动作给出 target/delta（总资产占比）。"""
    cur = float(current_weight_pct or 0.0)
    mx = float(max_weight_pct) if max_weight_pct is not None else None
    if action == "卖出":
        target = 0.0
        delta = -cur
        text = "建议清仓（目标仓位 0%）"
    elif action == "减仓":
        step = max(cur * 0.5, step_pct)
        target = max(0.0, round(cur - step, 2))
        delta = round(target - cur, 2)
        text = f"建议减至总资产约 {target:g}%"
    elif action == "加仓":
        target = round(cur + step_pct, 2)
        if mx is not None:
            target = min(target, mx)
        delta = round(target - cur, 2)
        text = f"建议加至总资产约 {target:g}%" + (
            f"（上限 {mx:g}%）" if mx is not None else ""
        )
    elif action == "买入":
        cap = mx if mx is not None else open_max_pct
        target = min(step_pct, cap)
        delta = target
        text = f"建议开仓至总资产约 {target:g}%" + (
            f"（上限 {cap:g}%）" if cap is not None else ""
        )
    else:
        return {
            "target_weight_pct": cur if current_weight_pct is not None else None,
            "delta_weight_pct": 0.0,
            "max_weight_pct": mx,
            "text": "维持观察",
        }
    return {
        "target_weight_pct": target,
        "delta_weight_pct": delta,
        "max_weight_pct": mx,
        "text": text,
    }
