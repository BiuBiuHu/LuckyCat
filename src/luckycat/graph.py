"""编译后的 LangGraph：票与票并行，票内新闻/财务、多头/空头并行。

LUCKYCAT_PIPELINE_ENGINE=serial 时 run_portfolio / run_symbol 走改动前的串行实现。
"""

from __future__ import annotations

import os
from datetime import datetime
from typing import Any

from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph
from langgraph.types import Send

from . import nodes, symbol_nodes as sn
from .analysis_plan import build_plan
from .llm_roles import normalize_profile
from .runtime import (
    CancelCb,
    CardCb,
    DeltaCb,
    PipelineCancelled,
    PipelineRuntime,
    StepCb,
    StepEmitter,
    rt_of,
)
from .state import PortfolioState, SymbolState

__all__ = [
    "PipelineCancelled",
    "build_graph",
    "run_analysis",
    "run_portfolio",
    "run_symbol",
]


def _serial() -> bool:
    return (os.environ.get("LUCKYCAT_PIPELINE_ENGINE") or "").strip().lower() == "serial"


def _ordered(state: dict[str, Any]) -> dict[str, Any]:
    signals = dict(state.get("signals") or {})
    ordered: dict[str, Any] = {}
    for item in state.get("plan") or []:
        code = item.get("code")
        if code in signals:
            ordered[code] = signals[code]
    for code, card in signals.items():
        if code not in ordered:
            ordered[code] = card
    return ordered


def route_depth(state: SymbolState, config: RunnableConfig) -> list[str]:
    rt = rt_of(config)
    # dry_run 走完整规则路径，保证和串行引擎的信号卡一致。
    if rt.mode != "llm":
        return ["bull", "bear"]
    if state.get("depth") == "lite":
        return ["trader"]
    return ["bull", "bear"]


def build_symbol_graph():
    g = StateGraph(SymbolState)
    for name, fn in (
        ("news", sn.node_news),
        ("fund", sn.node_fund),
        ("tech", sn.node_tech),
        ("evidence", sn.node_evidence),
        ("bull", sn.node_bull),
        ("bear", sn.node_bear),
        ("judge", sn.node_judge),
        ("trader", sn.node_trader),
        ("audit", sn.node_audit),
        ("persist", sn.node_persist),
    ):
        g.add_node(name, fn)
    for name in ("news", "fund", "tech"):
        g.add_edge(START, name)
    g.add_edge(["news", "fund", "tech"], "evidence")
    g.add_conditional_edges("evidence", route_depth, ["bull", "bear", "trader"])
    g.add_edge(["bull", "bear"], "judge")
    g.add_edge("judge", "trader")
    g.add_edge("trader", "audit")
    g.add_edge("audit", "persist")
    g.add_edge("persist", END)
    return g.compile()


SYMBOL_GRAPH = build_symbol_graph()


def _symbol_input(state: PortfolioState, plan: dict[str, Any]) -> dict[str, Any]:
    return {
        "code": plan["code"],
        "depth": plan.get("depth") or "full",
        "ctx": {
            "portfolio": state.get("portfolio") or {},
            "quotes": state.get("quotes") or {},
            "liquidity_gate": state.get("liquidity_gate") or "数据不足",
            "gate_note": state.get("gate_note") or "",
            "name": plan.get("name") or plan["code"],
            "held": bool(plan.get("held")),
            "facts": state.get("facts") or {},
        },
    }


def analyze_symbol(state: dict[str, Any], config: RunnableConfig) -> dict[str, Any]:
    rt = rt_of(config)
    code = state["code"]
    name = (state.get("ctx") or {}).get("name") or code
    rt.steps.start(code, name, lane=code, role="symbol")
    try:
        out = SYMBOL_GRAPH.invoke(state, config)
    except PipelineCancelled:
        raise
    except Exception as e:  # noqa: BLE001
        rt.steps.fail(code, reason=f"{type(e).__name__}: {e}")
        return {"errors": [f"{code}: {type(e).__name__}: {e}"]}
    card = out.get("signal") or {}
    rt.steps.done(code, summary=f"{card.get('action') or '—'} · {card.get('confidence') or '—'}")
    return {
        "signals": {code: card},
        "audits": {code: out.get("audit") or {}},
        "errors": list(out.get("errors") or []),
    }


def node_load_portfolio(state: PortfolioState, config: RunnableConfig) -> dict[str, Any]:
    rt = rt_of(config)
    rt.steps.start("load_portfolio", "读取持仓")
    loaded = nodes.load_portfolio(state)
    loaded.pop("errors", None)
    n = len((loaded.get("portfolio") or {}).get("positions") or [])
    rt.steps.done("load_portfolio", summary=f"{n} 只持仓")
    return loaded


def node_plan(state: PortfolioState, config: RunnableConfig) -> dict[str, Any]:
    rt = rt_of(config)
    rt.steps.start("plan", "确定分析范围")
    try:
        from .follow_symbols import follow_codes, list_follow_symbols

        codes = follow_codes()
        names = {str(r.get("code")): str(r.get("name") or "") for r in list_follow_symbols()}
    except Exception:  # noqa: BLE001
        codes, names = [], {}
    plans, notes = build_plan(
        intent=str(state.get("intent") or "portfolio_review"),
        decision=bool(state.get("decision", True)),
        scope=str(state.get("scope") or "holdings"),
        symbols=list(state.get("symbols") or []),
        portfolio=state.get("portfolio") or {},
        follow_codes=codes,
        follow_names=names,
        policy=str(state.get("policy") or "by_intent"),
    )
    lanes = [
        {"code": p.code, "name": p.name, "depth": p.depth, "held": p.held, "reason": p.reason}
        for p in plans
    ]
    full_n = sum(1 for p in plans if p.depth == "full")
    lite_n = len(plans) - full_n
    rt.steps.done(
        "plan",
        summary=f"{len(plans)} 只 · 完整 {full_n} · 精简 {lite_n}",
        data={"lanes": lanes},
    )
    return {"plan": [p.as_dict() for p in plans], "errors": notes}


def node_liquidity_gate(state: PortfolioState, config: RunnableConfig) -> dict[str, Any]:
    rt = rt_of(config)
    rt.steps.start("liquidity_gate", "流动性门控")
    out = nodes.liquidity_gate(state)
    gate = out.get("liquidity_gate") or "数据不足"
    note = out.get("gate_note") or ""
    rt.steps.done("liquidity_gate", summary=f"门控 {gate}" + (f"：{note}" if note else ""))
    return out


def node_fetch_quotes(state: PortfolioState, config: RunnableConfig) -> dict[str, Any]:
    rt = rt_of(config)
    rt.steps.start("fetch_quotes", "拉取行情")
    codes = [p["code"] for p in (state.get("plan") or []) if p.get("code")]
    for pos in (state.get("portfolio") or {}).get("positions") or []:
        code = str((pos or {}).get("code") or "")
        if code and code not in codes:
            codes.append(code)
    quotes: dict[str, Any] = {}
    errors: dict[str, str] = {}
    if codes:
        try:
            from a_share_data.realtime import fetch_realtime_quotes

            payload = fetch_realtime_quotes(codes)
            quotes = payload.get("quotes") or {}
            errors = dict(payload.get("errors") or {})
            if not quotes:
                raise RuntimeError("实时行情为空")
        except Exception as primary:  # noqa: BLE001
            try:
                from a_share_data.quotes import fetch_quotes_for_codes

                payload = fetch_quotes_for_codes(codes)
                quotes = payload.get("quotes") or {}
                errors = dict(payload.get("errors") or {})
            except Exception as secondary:  # noqa: BLE001
                errors = {c: f"{primary}; {secondary}" for c in codes}
                rt.steps.fail("fetch_quotes", reason=str(secondary))
                return {"quotes": {}, "quote_errors": errors, "errors": [f"quotes:{secondary}"]}
    rt.steps.done("fetch_quotes", summary=f"已拉取 {len(quotes)} 只行情")
    return {"quotes": quotes, "quote_errors": errors}


def node_dispatch(state: PortfolioState, config: RunnableConfig) -> dict[str, Any]:
    return {}


def fan_out(state: PortfolioState) -> list[Any]:
    plan = state.get("plan") or []
    if not plan:
        return ["finalize"]
    return [Send("analyze_symbol", _symbol_input(state, item)) for item in plan]


def node_finalize(state: PortfolioState, config: RunnableConfig) -> dict[str, Any]:
    rt = rt_of(config)
    ordered = _ordered(state)
    held = {
        str((p or {}).get("code") or "")
        for p in (state.get("portfolio") or {}).get("positions") or []
        if (p or {}).get("code")
    }
    planned = {p.get("code") for p in (state.get("plan") or [])}
    covers = bool(held) and held <= planned
    if not covers:
        return {}
    rt.steps.start("portfolio_digest", "汇总行动看板")
    digest_state = dict(state)
    digest_state["signals"] = ordered
    digest_state["mode"] = rt.mode
    digest_state["as_of"] = rt.as_of
    out = nodes.portfolio_digest(digest_state)
    rt.steps.done("portfolio_digest", summary="看板已生成")
    return out


def build_portfolio_graph():
    g = StateGraph(PortfolioState)
    g.add_node("load_portfolio", node_load_portfolio)
    g.add_node("plan", node_plan)
    g.add_node("liquidity_gate", node_liquidity_gate)
    g.add_node("fetch_quotes", node_fetch_quotes)
    g.add_node("dispatch", node_dispatch)
    g.add_node("analyze_symbol", analyze_symbol)
    g.add_node("finalize", node_finalize)
    g.add_edge(START, "load_portfolio")
    g.add_edge("load_portfolio", "plan")
    g.add_edge("plan", "liquidity_gate")
    g.add_edge("plan", "fetch_quotes")
    g.add_edge(["liquidity_gate", "fetch_quotes"], "dispatch")
    g.add_conditional_edges("dispatch", fan_out, ["analyze_symbol", "finalize"])
    g.add_edge("analyze_symbol", "finalize")
    g.add_edge("finalize", END)
    return g.compile()


def build_graph():
    """兼容旧导出。实际执行入口是 run_analysis。"""
    return PORTFOLIO_GRAPH


PORTFOLIO_GRAPH = build_portfolio_graph()


def run_analysis(
    *,
    query: str = "今天持仓哪些该卖、哪些加仓",
    mode: str = "dry_run",
    profile: str = "deep",
    intent: str = "portfolio_review",
    decision: bool = True,
    scope: str = "holdings",
    symbols: list[str] | None = None,
    policy: str = "by_intent",
    as_of: str | None = None,
    liquidity_gate: str | None = None,
    on_step: StepCb | None = None,
    on_llm_delta: DeltaCb | None = None,
    on_card: CardCb | None = None,
    should_cancel: CancelCb | None = None,
    run_recorder: Any = None,
    facts: dict[str, Any] | None = None,
) -> dict[str, Any]:
    from .agent_tools import empty_packet

    packet = facts if isinstance(facts, dict) and facts.get("ambient") else empty_packet()
    as_of_value = as_of or str((packet.get("ambient") or {}).get("as_of") or "") or datetime.now(nodes.TZ).strftime("%Y-%m-%d")
    rt = PipelineRuntime(
        mode=mode,
        profile=normalize_profile(profile),
        as_of=as_of_value,
        steps=StepEmitter(on_step, should_cancel),
        recorder=run_recorder,
        on_llm_delta=on_llm_delta,
        on_card=on_card,
        should_cancel=should_cancel,
    )
    init: dict[str, Any] = {
        "query": query,
        "intent": intent,
        "decision": decision,
        "scope": scope,
        "symbols": list(symbols or []),
        "policy": policy,
        "as_of": as_of_value,
        "facts": packet,
        "signals": {},
        "audits": {},
        "errors": [],
    }
    if liquidity_gate:
        init["liquidity_gate_override"] = liquidity_gate
    config: dict[str, Any] = {
        "configurable": {"rt": rt},
        "max_concurrency": 32,
    }
    out = dict(PORTFOLIO_GRAPH.invoke(init, config))
    out["signals"] = _ordered(out)
    out["mode"] = mode
    out["as_of"] = as_of_value
    out["intent"] = intent
    out["query"] = query
    if out.get("board_path"):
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


def run_portfolio(
    *,
    query: str = "今天持仓哪些该卖、哪些加仓",
    mode: str = "dry_run",
    as_of: str | None = None,
    liquidity_gate: str | None = None,
    on_step: StepCb | None = None,
    should_cancel: CancelCb | None = None,
    on_llm_delta: DeltaCb | None = None,
    run_recorder: Any = None,
) -> dict[str, Any]:
    if _serial():
        from . import graph_serial

        return graph_serial.run_portfolio(
            query=query,
            mode=mode,
            as_of=as_of,
            liquidity_gate=liquidity_gate,
            on_step=on_step,
            should_cancel=should_cancel,
            on_llm_delta=on_llm_delta,
            run_recorder=run_recorder,
        )
    return run_analysis(
        query=query,
        mode=mode,
        profile="deep",
        intent="portfolio_review",
        decision=True,
        scope="holdings",
        policy="all_full",
        as_of=as_of,
        liquidity_gate=liquidity_gate,
        on_step=on_step,
        on_llm_delta=on_llm_delta,
        should_cancel=should_cancel,
        run_recorder=run_recorder,
    )


def run_symbol(
    code: str,
    *,
    query: str | None = None,
    mode: str = "dry_run",
    as_of: str | None = None,
    on_step: StepCb | None = None,
    should_cancel: CancelCb | None = None,
    on_llm_delta: DeltaCb | None = None,
    run_recorder: Any = None,
) -> dict[str, Any]:
    if _serial():
        from . import graph_serial

        return graph_serial.run_symbol(
            code,
            query=query,
            mode=mode,
            as_of=as_of,
            on_step=on_step,
            should_cancel=should_cancel,
            on_llm_delta=on_llm_delta,
            run_recorder=run_recorder,
        )
    return run_analysis(
        query=query or f"分析 {code}",
        mode=mode,
        profile="deep",
        intent="deep_symbol",
        decision=True,
        scope="named",
        symbols=[code],
        policy="by_intent",
        as_of=as_of,
        on_step=on_step,
        on_llm_delta=on_llm_delta,
        should_cancel=should_cancel,
        run_recorder=run_recorder,
    )
