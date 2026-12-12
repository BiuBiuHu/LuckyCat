"""单票图的节点。签名 (state, config)，并行时各写各的键。"""

from __future__ import annotations

import json
import os
import time
from datetime import datetime
from typing import Any

from langchain_core.runnables import RunnableConfig

from . import nodes
from .runtime import PipelineCancelled, PipelineRuntime, rt_of
from .state import SymbolState

TZ = nodes.TZ


def _pace(role: str) -> None:
    """测试用：LUCKYCAT_TEST_PACE='{"news":0.2}' 时该角色睡一会儿。未设置则什么都不做。"""
    raw = (os.environ.get("LUCKYCAT_TEST_PACE") or "").strip()
    if not raw:
        return
    try:
        table = json.loads(raw)
    except json.JSONDecodeError:
        return
    delay = table.get(role)
    if delay:
        time.sleep(float(delay))


def _maybe_fail(code: str, role: str) -> None:
    raw = (os.environ.get("LUCKYCAT_TEST_FAIL") or "").strip()
    if raw and raw == f"{code}:{role}":
        raise RuntimeError("测试注入失败")


def _pipe(state: SymbolState, rt: PipelineRuntime) -> dict[str, Any]:
    ctx = state.get("ctx") or {}
    return {
        "current_code": state["code"],
        "mode": rt.mode,
        "as_of": rt.as_of,
        "portfolio": ctx.get("portfolio") or {},
        "quotes": ctx.get("quotes") or {},
        "liquidity_gate": ctx.get("liquidity_gate") or "数据不足",
        "gate_note": ctx.get("gate_note") or "",
        "analyst_tech": state.get("analyst_tech"),
        "analyst_news": state.get("analyst_news"),
        "analyst_fund": state.get("analyst_fund"),
        "bull": state.get("bull"),
        "bear": state.get("bear"),
        "judge": state.get("judge"),
        "signal": state.get("signal"),
        "errors": [],
        "analysis_depth": state.get("depth") or "full",
        "facts": ctx.get("facts") or {},
        "_llm_profile": rt.profile,
        "_llm_lane": state["code"],
        "_should_cancel": rt.should_cancel,
        "_on_llm_delta": rt.on_llm_delta,
        "_run_recorder": rt.recorder,
    }


def _summary_news(news: dict[str, Any]) -> str:
    n = len(news.get("items") or news.get("points") or [])
    text = (news.get("summary") or "")[:40]
    return f"新闻 {n} 条" + (f" · {text}" if text else "")


def node_news(state: SymbolState, config: RunnableConfig) -> dict[str, Any]:
    rt = rt_of(config)
    code = state["code"]
    step = f"{code}:news"
    rt.steps.start(step, "新闻", lane=code, role="news")
    _pace("news")
    _maybe_fail(code, "news")
    t0 = time.monotonic()
    try:
        news = nodes._analyst_news_for_code(code, mode=rt.mode, state=_pipe(state, rt))
    except PipelineCancelled:
        raise
    except Exception as e:  # noqa: BLE001
        rt.steps.fail(step, reason=str(e))
        return {"analyst_news": {"items": [], "summary": "新闻获取失败"}, "errors": [f"{code} news: {e}"]}
    rt.steps.done(
        step,
        summary=_summary_news(news),
        data={"fetch_ms": int((time.monotonic() - t0) * 1000)},
    )
    return {"analyst_news": news}


def node_fund(state: SymbolState, config: RunnableConfig) -> dict[str, Any]:
    rt = rt_of(config)
    code = state["code"]
    step = f"{code}:fund"
    rt.steps.start(step, "财务", lane=code, role="fund")
    _pace("fund")
    _maybe_fail(code, "fund")
    t0 = time.monotonic()
    ctx = state.get("ctx") or {}
    pos = nodes._pos_map(ctx.get("portfolio") or {}).get(code)
    try:
        fund = nodes._analyst_fund_for_code(code, mode=rt.mode, pos=pos, state=_pipe(state, rt))
    except PipelineCancelled:
        raise
    except Exception as e:  # noqa: BLE001
        rt.steps.fail(step, reason=str(e))
        return {"analyst_fund": {"summary": "财务获取失败"}, "errors": [f"{code} fund: {e}"]}
    rt.steps.done(
        step,
        summary=(fund.get("summary") or "")[:48],
        data={"fetch_ms": int((time.monotonic() - t0) * 1000)},
    )
    return {"analyst_fund": fund}


def node_tech(state: SymbolState, config: RunnableConfig) -> dict[str, Any]:
    rt = rt_of(config)
    code = state["code"]
    step = f"{code}:tech"
    rt.steps.start(step, "技术", lane=code, role="tech")
    _pace("tech")
    ctx = state.get("ctx") or {}
    quote = (ctx.get("quotes") or {}).get(code) or {}
    pos = nodes._pos_map(ctx.get("portfolio") or {}).get(code) or {}
    name = nodes._resolve_name(code, pos, quote)
    last = quote.get("last") or pos.get("last")
    chg = quote.get("chg_pct")
    cost = pos.get("cost")
    pnl = None
    if last and cost:
        pnl = round((float(last) / float(cost) - 1) * 100, 2)
    tech = {
        "code": code,
        "name": name,
        "last": last,
        "chg_pct": chg,
        "pnl_pct_vs_cost": pnl if pnl is not None else pos.get("pnl_pct_vs_cost"),
        "source": quote.get("source") or pos.get("quote_source") or "portfolio/snapshot",
        "summary": (
            f"{name}({code}) 现价={last} 日涨跌={chg}% "
            f"相对成本={pnl if pnl is not None else '未知'}%"
        ),
    }
    rt.steps.done(step, summary=tech["summary"][:60])
    return {"analyst_tech": tech}


def node_evidence(state: SymbolState, config: RunnableConfig) -> dict[str, Any]:
    return {}


def _debate_side(
    state: SymbolState,
    config: RunnableConfig,
    *,
    role: str,
    label: str,
    prompt: str,
) -> dict[str, Any]:
    rt = rt_of(config)
    code = state["code"]
    step = f"{code}:{role}"
    rt.steps.start(step, label, lane=code, role=role)
    _pace(role)
    _maybe_fail(code, role)
    if rt.mode != "llm":
        dry = nodes._bull_bear_judge_dry(_pipe(state, rt))
        rt.steps.done(step, summary="；".join((dry.get(role) or {}).get("points") or [])[:2] or "—")
        return {role: dry.get(role) or {"points": []}}
    try:
        from .llm_client import llm_ready, load_prompt, not_ready_message

        if not llm_ready():
            raise RuntimeError(not_ready_message())
        pipe = _pipe(state, rt)
        pipe["_llm_role"] = role
        meta: dict[str, Any] = {}
        pipe["_llm_meta_out"] = meta
        payload = {
            "analyst_tech": state.get("analyst_tech") or {},
            "analyst_news": state.get("analyst_news") or {},
            "analyst_fund": state.get("analyst_fund") or {},
            "liquidity_gate": (state.get("ctx") or {}).get("liquidity_gate") or "数据不足",
        }
        data = nodes._llm_json(
            pipe,
            system=load_prompt(prompt),
            user=json.dumps(payload, ensure_ascii=False),
            step=role,
        )
        points = list(data.get("points") or []) or [f"未给出{label}论点"]
        rt.steps.done(step, summary="；".join(points[:2]))
        return {role: {"points": points}, "llm_meta": {role: meta}}
    except PipelineCancelled:
        raise
    except Exception as e:  # noqa: BLE001
        rt.steps.fail(step, reason=str(e))
        return {
            role: {"points": [], "note": "生成失败"},
            "errors": [f"{code} {role}: {e}"],
            "llm_meta": {role: {"fallback": True}},
        }


def node_bull(state: SymbolState, config: RunnableConfig) -> dict[str, Any]:
    return _debate_side(state, config, role="bull", label="多头", prompt="bull")


def node_bear(state: SymbolState, config: RunnableConfig) -> dict[str, Any]:
    return _debate_side(state, config, role="bear", label="空头", prompt="bear")


def node_judge(state: SymbolState, config: RunnableConfig) -> dict[str, Any]:
    rt = rt_of(config)
    code = state["code"]
    step = f"{code}:judge"
    rt.steps.start(step, "裁决", lane=code, role="judge")
    _pace("judge")
    _maybe_fail(code, "judge")
    if rt.mode != "llm":
        dry = nodes._bull_bear_judge_dry(_pipe(state, rt))
        judge = dry.get("judge") or {}
        rt.steps.done(step, summary=str(judge.get("lean") or "中性"))
        return {"judge": judge}
    try:
        from .llm_client import llm_ready, load_prompt, not_ready_message

        if not llm_ready():
            raise RuntimeError(not_ready_message())
        pipe = _pipe(state, rt)
        pipe["_llm_role"] = "judge"
        meta: dict[str, Any] = {}
        pipe["_llm_meta_out"] = meta
        gate = (state.get("ctx") or {}).get("liquidity_gate") or "数据不足"
        data = nodes._llm_json(
            pipe,
            system=load_prompt("judge"),
            user=json.dumps(
                {
                    "bull": state.get("bull") or {},
                    "bear": state.get("bear") or {},
                    "liquidity_gate": gate,
                    "tech": state.get("analyst_tech") or {},
                },
                ensure_ascii=False,
            ),
            step="judge",
        )
        lean = data.get("lean") or "中性"
        if lean not in ("偏多", "偏空", "中性"):
            lean = "中性"
        judge = {
            "lean": lean,
            "rationale": data.get("rationale") or "",
            "open_questions": data.get("open_questions") or [],
            "note": "llm",
        }
        rt.steps.done(step, summary=lean)
        return {"judge": judge, "llm_meta": {"judge": meta}}
    except PipelineCancelled:
        raise
    except Exception as e:  # noqa: BLE001
        dry = nodes._bull_bear_judge_dry(_pipe(state, rt))
        judge = {**(dry.get("judge") or {}), "fallback": str(e)}
        rt.steps.done(step, summary=f"{judge.get('lean') or '中性'} · 规则回退")
        return {
            "judge": judge,
            "errors": [f"{code} judge: {e}"],
            "llm_meta": {"judge": {"fallback": True}},
        }


def node_trader(state: SymbolState, config: RunnableConfig) -> dict[str, Any]:
    rt = rt_of(config)
    code = state["code"]
    step = f"{code}:trader"
    rt.steps.start(step, "交易员", lane=code, role="trader")
    _pace("trader")
    _maybe_fail(code, "trader")
    depth = state.get("depth") or "full"
    pipe = _pipe(state, rt)
    meta: dict[str, Any] = {}
    fallback = False
    try:
        if rt.mode == "llm":
            from .llm_client import llm_ready, not_ready_message

            if not llm_ready():
                raise RuntimeError(not_ready_message())
            pipe["_llm_role"] = "trader"
            pipe["_llm_meta_out"] = meta
            out = nodes._trader_llm(pipe)
        else:
            out = nodes._trader_dry(pipe)
    except PipelineCancelled:
        raise
    except Exception as e:  # noqa: BLE001
        out = nodes._trader_dry(pipe)
        fallback = True
        meta = {"fallback": True}
        rt.steps.done(step, summary=f"规则回退 · {e}")
        card = dict(out.get("signal") or {})
        card["fallback"] = list(card.get("fallback") or []) + ["trader"]
        return {
            "signal": card,
            "errors": [f"{code} trader: {e}"],
            "llm_meta": {"trader": meta},
        }
    card = dict(out.get("signal") or {})
    if rt.mode == "llm" and depth == "lite" and card.get("confidence") == "高":
        card["confidence"] = "中"
    if fallback:
        card["fallback"] = list(card.get("fallback") or []) + ["trader"]
    rt.steps.done(
        step,
        summary=f"{card.get('action') or '—'} · {card.get('confidence') or '—'}",
    )
    result: dict[str, Any] = {"signal": card}
    if meta:
        result["llm_meta"] = {"trader": meta}
    return result


def node_audit(state: SymbolState, config: RunnableConfig) -> dict[str, Any]:
    rt = rt_of(config)
    code = state["code"]
    step = f"{code}:audit"
    rt.steps.start(step, "审计", lane=code, role="audit")
    out = nodes.auditor(_pipe(state, rt))
    audit = out.get("audit") or {}
    rt.steps.done(step, summary=str(audit.get("verdict") or "—"))
    result: dict[str, Any] = {"audit": audit}
    if out.get("signal"):
        result["signal"] = out["signal"]
    return result


def node_persist(state: SymbolState, config: RunnableConfig) -> dict[str, Any]:
    rt = rt_of(config)
    code = state["code"]
    card = dict(state.get("signal") or {})
    meta = state.get("llm_meta") or {}
    card["depth"] = "full" if rt.mode != "llm" else (state.get("depth") or "full")
    card["generated_at"] = datetime.now(TZ).isoformat()
    card["profile"] = rt.profile
    card["models"] = {
        role: info.get("model")
        for role, info in meta.items()
        if isinstance(info, dict) and info.get("model")
    }
    card["degraded"] = [
        role for role, info in meta.items() if isinstance(info, dict) and info.get("degraded")
    ]
    fallback = list(card.get("fallback") or [])
    for role, info in meta.items():
        if isinstance(info, dict) and info.get("fallback") and role not in fallback:
            fallback.append(role)
    card["fallback"] = fallback
    if rt.recorder is not None:
        card["run_id"] = getattr(rt.recorder, "run_id", None)
        rt.recorder.emit_card(code, card)
    nodes.persist_signal(code, card, rt.as_of, mode=rt.mode)
    if rt.on_card:
        rt.on_card(card)
    return {"signal": card}
