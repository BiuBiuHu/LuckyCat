from __future__ import annotations

from typing import Any, TypedDict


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
