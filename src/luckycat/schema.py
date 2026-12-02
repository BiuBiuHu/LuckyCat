from __future__ import annotations

from typing import Any, Literal

Action = Literal["买入", "加仓", "持有", "减仓", "卖出", "观望"]
Confidence = Literal["低", "中", "高"]
Gate = Literal["绿", "黄", "红", "数据不足"]

DISCLAIMER = "研究信号，非投资建议；可能错误；盈亏自负；请优先纸面验证。"
FORBIDDEN = ("稳赚", "必涨", "保证收益", "稳赚不赔", "明天必涨")


def empty_card(
    code: str,
    as_of: str,
    *,
    name: str | None = None,
    in_portfolio: bool = False,
) -> dict[str, Any]:
    return {
        "code": code,
        "name": name or code,
        "as_of": as_of,
        "in_portfolio": in_portfolio,
        "action": "观望",
        "confidence": "低",
        "horizon": "中线",
        "position_context": {
            "shares": None,
            "cost": None,
            "last": None,
            "pnl_pct": None,
            "weight_pct": None,
            "max_weight_pct": None,
        },
        "entry_rules": [],
        "exit_rules": [],
        "add_rules": [],
        "invalid_if": [],
        "liquidity_gate": "数据不足",
        "evidence": [],
        "price_band": {"low": None, "high": None},
        "take_profit": None,
        "stop_loss": None,
        "sizing": None,
        "one_liner": None,
        "disclaimer": DISCLAIMER,
    }


def audit_card(card: dict[str, Any]) -> dict[str, Any]:
    """确定性审计：PASS / REVISE。"""
    issues: list[str] = []
    required = [
        "code",
        "name",
        "as_of",
        "action",
        "confidence",
        "liquidity_gate",
        "evidence",
        "disclaimer",
    ]
    for k in required:
        if k not in card or card[k] in (None, ""):
            issues.append(f"缺字段:{k}")

    evidence = card.get("evidence") or []
    evidence_texts: list[str] = []
    for e in evidence:
        if isinstance(e, dict):
            evidence_texts.append(str(e.get("text") or ""))
        else:
            evidence_texts.append(str(e))

    text_blob = " ".join(
        [
            str(card.get("action", "")),
            str(card.get("disclaimer", "")),
            " ".join(str(x) for x in (card.get("entry_rules") or [])),
            " ".join(str(x) for x in (card.get("exit_rules") or [])),
            " ".join(evidence_texts),
        ]
    )
    for w in FORBIDDEN:
        if w in text_blob:
            issues.append(f"违禁词:{w}")

    facts = [
        e
        for e in evidence
        if isinstance(e, dict) and e.get("type") == "FACT"
    ]
    if card.get("confidence") == "高" and len(facts) < 2:
        issues.append("高置信需至少2条FACT")

    gate = card.get("liquidity_gate")
    action = card.get("action")
    if gate == "红" and action in ("买入", "加仓") and card.get("confidence") == "高":
        issues.append("红灯禁止高置信买入/加仓")

    if issues:
        return {"verdict": "REVISE", "issues": issues, "bounce_to": "trader"}
    return {"verdict": "PASS", "issues": [], "bounce_to": None}
