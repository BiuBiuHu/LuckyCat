"""由意图决定每只票走完整链路还是精简链路。纯函数，不调模型、不做 I/O。"""

from __future__ import annotations

import os
from dataclasses import asdict, dataclass
from typing import Any, Literal

Depth = Literal["full", "lite"]


@dataclass(frozen=True)
class SymbolPlan:
    code: str
    name: str
    held: bool
    depth: Depth
    reason: str

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _cap() -> int:
    raw = (os.environ.get("PLAN_MAX_SYMBOLS") or "12").strip()
    try:
        return max(1, int(raw))
    except ValueError:
        return 12


def _positions(portfolio: dict[str, Any] | None) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    seen: set[str] = set()
    for pos in (portfolio or {}).get("positions") or []:
        code = str((pos or {}).get("code") or "").strip()
        if not code or code in seen:
            continue
        seen.add(code)
        out.append((code, str((pos or {}).get("name") or code)))
    return out


def build_plan(
    *,
    intent: str,
    decision: bool,
    scope: str,
    symbols: list[str] | None,
    portfolio: dict[str, Any] | None,
    follow_codes: list[str] | None,
    follow_names: dict[str, str] | None = None,
    policy: str = "by_intent",
) -> tuple[list[SymbolPlan], list[str]]:
    """返回 (计划, 截断说明)。计划顺序：持仓在前，关注在后。"""
    held_rows = _positions(portfolio)
    held_codes = [c for c, _ in held_rows]
    held_set = set(held_codes)
    names = {c: n for c, n in held_rows}
    for code in follow_codes or []:
        code = str(code or "").strip()
        if code and code not in names:
            names[code] = (follow_names or {}).get(code) or code
    follow = [c for c in (follow_codes or []) if c and c not in held_set]
    # 去重保序
    seen_f: set[str] = set()
    follow = [c for c in follow if not (c in seen_f or seen_f.add(c))]
    named = [str(c).strip() for c in (symbols or []) if str(c).strip()]
    named_set = set(named)

    def row(code: str, depth: Depth, reason: str) -> SymbolPlan:
        if code in named_set and depth == "lite":
            depth = "full"
            reason = "点名，升为完整分析"
        return SymbolPlan(
            code=code,
            name=names.get(code) or code,
            held=code in held_set,
            depth=depth,
            reason=reason,
        )

    plans: list[SymbolPlan]
    if policy == "all_full":
        plans = [row(c, "full", "全量完整分析") for c in held_codes + follow]
    elif intent == "deep_symbol":
        plans = []
        for code in named:
            names.setdefault(code, code)
            plans.append(
                SymbolPlan(
                    code=code,
                    name=names.get(code) or code,
                    held=code in held_set,
                    depth="full",
                    reason="点名分析",
                )
            )
    elif intent == "portfolio_review" and decision and scope == "watchlist":
        codes = list(follow)
        for code in named:
            if code not in codes:
                names.setdefault(code, code)
                codes.append(code)
        plans = [row(c, "full", "关注列表里找标的") for c in codes]
    elif intent == "portfolio_review" and decision:
        plans = [row(c, "full", "持仓 · 要做决定") for c in held_codes]
        plans += [row(c, "lite", "关注 · 精简") for c in follow]
    elif intent == "portfolio_review":
        plans = [row(c, "lite", "了解情况，不做多空辩论") for c in held_codes + follow]
    else:
        plans = [row(c, "lite", "默认精简") for c in held_codes + follow]

    notes: list[str] = []
    cap = _cap()
    if len(plans) > cap:
        skipped = [p.code for p in plans[cap:]]
        plans = plans[:cap]
        notes.append(f"超过 {cap} 只，未分析：{'、'.join(skipped)}")
    return plans, notes
