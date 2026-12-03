from __future__ import annotations

import operator
from typing import Annotated, Any, TypedDict


def merge_dict(left: dict | None, right: dict | None) -> dict:
    return {**(left or {}), **(right or {})}


class SymbolState(TypedDict, total=False):
    code: str
    depth: str
    ctx: dict[str, Any]
    analyst_tech: dict[str, Any]
    analyst_news: dict[str, Any]
    analyst_fund: dict[str, Any]
    bull: dict[str, Any]
    bear: dict[str, Any]
    judge: dict[str, Any]
    signal: dict[str, Any]
    audit: dict[str, Any]
    llm_meta: Annotated[dict[str, Any], merge_dict]
    errors: Annotated[list[str], operator.add]


class PortfolioState(TypedDict, total=False):
    query: str
    intent: str
    decision: bool
    scope: str
    symbols: list[str]
    policy: str
    as_of: str
    facts: dict[str, Any]
    portfolio: dict[str, Any]
    plan: list[dict[str, Any]]
    quotes: dict[str, Any]
    quote_errors: dict[str, str]
    liquidity_gate: str
    liquidity_gate_override: str
    gate_note: str
    signals: Annotated[dict[str, Any], merge_dict]
    audits: Annotated[dict[str, Any], merge_dict]
    errors: Annotated[list[str], operator.add]
    board_md: str
    board_path: str
    board_changes: list[str]


class PipelineState(TypedDict, total=False):
    query: str
    mode: str  # dry_run | llm
    as_of: str
    intent: str
    symbols: list[str]
    reason: str
    portfolio: dict[str, Any]
    liquidity_gate: str
    liquidity_gate_override: str
    gate_note: str
    quotes: dict[str, Any]
    quote_errors: dict[str, str]
    # per-symbol working set
    current_code: str
    analyst_tech: dict[str, Any]
    analyst_news: dict[str, Any]
    analyst_fund: dict[str, Any]
    bull: dict[str, Any]
    bear: dict[str, Any]
    judge: dict[str, Any]
    signal: dict[str, Any]
    audit: dict[str, Any]
    # accumulators
    signals: dict[str, dict[str, Any]]
    audits: dict[str, dict[str, Any]]
    board_md: str
    board_path: str
    errors: list[str]
