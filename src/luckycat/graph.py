from __future__ import annotations

from typing import Any

from langgraph.graph import END, START, StateGraph

from . import nodes
from .state import PipelineState


def _symbols_for_run(state: PipelineState) -> list[str]:
    intent = state.get("intent")
    if intent == "deep_symbol":
        return list(state.get("symbols") or [])
    if intent == "out_of_scope":
        return []
    if intent == "macro_only":
        return []
    # portfolio_review
    positions = (state.get("portfolio") or {}).get("positions") or []
    return [p["code"] for p in positions]


def build_graph():
    g = StateGraph(PipelineState)
    g.add_node("load_portfolio", nodes.load_portfolio)
    g.add_node("intent_router", nodes.intent_router)
    g.add_node("liquidity_gate", nodes.liquidity_gate)
    g.add_node("fetch_quotes", nodes.fetch_quotes)
    g.add_node("analyst_bundle", nodes.analyst_bundle)
    g.add_node("bull_bear_judge", nodes.bull_bear_judge)
    g.add_node("trader", nodes.trader)
    g.add_node("auditor", nodes.auditor)
    g.add_node("accumulate_signal", nodes.accumulate_signal)
    g.add_node("portfolio_digest", nodes.portfolio_digest)

    g.add_edge(START, "load_portfolio")
    g.add_edge("load_portfolio", "intent_router")
    g.add_edge("intent_router", "liquidity_gate")
    g.add_edge("liquidity_gate", "fetch_quotes")
    # per-symbol loop is driven outside for clarity in v0.1
    g.add_edge("fetch_quotes", END)
    return g.compile()


def _run_one_symbol(state: PipelineState, code: str) -> PipelineState:
    s: PipelineState = {**state, "current_code": code}
    for fn in (
        nodes.analyst_bundle,
        nodes.bull_bear_judge,
        nodes.trader,
        nodes.auditor,
        nodes.accumulate_signal,
    ):
        s = {**s, **fn(s)}
    return s


def run_portfolio(
    *,
    query: str = "今天持仓哪些该卖、哪些加仓",
    mode: str = "dry_run",
    as_of: str | None = None,
    liquidity_gate: str | None = None,
) -> dict[str, Any]:
    state: PipelineState = {
        "query": query,
        "mode": mode,
        "intent": "portfolio_review",
        "signals": {},
        "audits": {},
        "errors": [],
    }
    if as_of:
        state["as_of"] = as_of
    if liquidity_gate:
        # 请求级覆盖，禁止写入进程 ENV（避免污染后续请求）
        state["liquidity_gate_override"] = liquidity_gate

    state = {**state, **nodes.load_portfolio(state)}
    state = {**state, **nodes.intent_router(state)}
    if state.get("intent") == "out_of_scope":
        return {**state, "board_md": "out_of_scope", "errors": ["意图拒答"]}

    state = {**state, **nodes.liquidity_gate(state)}
    state = {**state, **nodes.fetch_quotes(state)}

    for code in _symbols_for_run(state):
        state = _run_one_symbol(state, code)

    state = {**state, **nodes.portfolio_digest(state)}
    out = dict(state)
    try:
        from .daily_job import post_portfolio_artifacts

        artifacts = post_portfolio_artifacts(out)
        out["ledger"] = artifacts.get("ledger")
        out["alerts"] = artifacts.get("alerts")
    except Exception as e:  # noqa: BLE001
        errs = list(out.get("errors") or [])
        errs.append(f"post_artifacts: {e}")
        out["errors"] = errs
    return out


def run_symbol(
    code: str,
    *,
    query: str | None = None,
    mode: str = "dry_run",
    as_of: str | None = None,
) -> dict[str, Any]:
    state: PipelineState = {
        "query": query or f"分析 {code}",
        "mode": mode,
        "intent": "deep_symbol",
        "symbols": [code],
        "signals": {},
        "audits": {},
        "errors": [],
    }
    if as_of:
        state["as_of"] = as_of

    state = {**state, **nodes.load_portfolio(state)}
    state = {**state, **nodes.intent_router(state)}
    state = {**state, **nodes.liquidity_gate(state)}
    state = {**state, **nodes.fetch_quotes(state)}
    state = _run_one_symbol(state, code)
    # 单票也写一页迷你看板
    state = {**state, **nodes.portfolio_digest(state)}
    return dict(state)
