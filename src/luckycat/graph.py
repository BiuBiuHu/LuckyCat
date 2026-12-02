from __future__ import annotations

import time
from typing import Any, Callable

from langgraph.graph import END, START, StateGraph

from . import nodes
from .state import PipelineState

StepCb = Callable[[dict[str, Any]], None]
CancelCb = Callable[[], bool]
LlmDeltaCb = Callable[[dict[str, Any]], None]


class PipelineCancelled(Exception):
    """用户取消研究流水线。"""


def _symbols_for_run(state: PipelineState) -> list[str]:
    intent = state.get("intent")
    if intent == "deep_symbol":
        return list(state.get("symbols") or [])
    if intent == "out_of_scope":
        return []
    if intent == "macro_only":
        return []
    # portfolio_review：持仓 ∪ 关注
    from .follow_symbols import analysis_universe_codes

    return analysis_universe_codes(state.get("portfolio") or {})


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


class _StepSeq:
    """保证同一时刻只有一步 running，并附带耗时。"""

    def __init__(
        self,
        on_step: StepCb | None,
        should_cancel: CancelCb | None = None,
    ) -> None:
        self.on_step = on_step
        self.should_cancel = should_cancel
        self._active: str | None = None
        self._label: str = ""
        self._t0: float = 0.0

    def _check(self) -> None:
        if self.should_cancel and self.should_cancel():
            raise PipelineCancelled("用户取消")

    def start(self, step: str, label: str) -> None:
        self._check()
        if self._active and self._active != step:
            # 未显式 done 的上一步视为完成（防漏）
            self.done(self._active, self._label, summary="（自动收束）")
        self._active = step
        self._label = label
        self._t0 = time.monotonic()
        if self.on_step:
            self.on_step(
                {
                    "step": step,
                    "status": "running",
                    "label": label,
                    "elapsed_ms": 0,
                }
            )

    def done(
        self,
        step: str,
        label: str | None = None,
        *,
        summary: str = "",
        detail: str = "",
    ) -> None:
        self._check()
        elapsed_ms = int((time.monotonic() - self._t0) * 1000) if self._active == step else 0
        if self.on_step:
            self.on_step(
                {
                    "step": step,
                    "status": "done",
                    "label": label or self._label or step,
                    "summary": summary,
                    "detail": detail or summary,
                    "elapsed_ms": elapsed_ms,
                }
            )
        if self._active == step:
            self._active = None

    def fail(self, step: str, label: str, *, reason: str) -> None:
        elapsed_ms = int((time.monotonic() - self._t0) * 1000) if self._active == step else 0
        if self.on_step:
            self.on_step(
                {
                    "step": step,
                    "status": "failed",
                    "label": label,
                    "summary": reason,
                    "detail": reason,
                    "elapsed_ms": elapsed_ms,
                    "error": reason,
                }
            )
        self._active = None


def _summarize_gate(state: PipelineState) -> str:
    gate = state.get("liquidity_gate") or "数据不足"
    note = state.get("gate_note") or ""
    return f"门控 {gate}" + (f"：{note}" if note else "")


def _summarize_quotes(state: PipelineState) -> str:
    quotes = state.get("quotes") or {}
    n = len(quotes)
    code = state.get("current_code")
    if code and code in quotes:
        q = quotes[code] or {}
        last = q.get("last")
        chg = q.get("chg_pct")
        return f"{code} 最新 {last} · 涨跌 {chg}% · 共 {n} 只行情"
    return f"已拉取 {n} 只行情"


def _summarize_analyst(state: PipelineState) -> str:
    news = state.get("analyst_news") or {}
    fund = state.get("analyst_fund") or {}
    tech = state.get("analyst_tech") or {}
    n_pts = len(news.get("points") or news.get("headlines") or [])
    f_sum = (fund.get("summary") or "")[:48]
    t_sum = (tech.get("summary") or tech.get("note") or "")[:48]
    parts = [f"新闻要点 {n_pts}"]
    if f_sum:
        parts.append(f"财务 {f_sum}")
    if t_sum:
        parts.append(f"技术 {t_sum}")
    return "；".join(parts)


def _summarize_judge(state: PipelineState) -> str:
    bull = state.get("bull") or {}
    bear = state.get("bear") or {}
    judge = state.get("judge") or {}
    bp = "；".join((bull.get("points") or [])[:2]) or "—"
    ep = "；".join((bear.get("points") or [])[:2]) or "—"
    lean = judge.get("lean") or "中性"
    rationale = (judge.get("rationale") or judge.get("note") or "")[:80]
    return f"多头：{bp}｜空头：{ep}｜裁决 {lean}（{rationale}）"


def _summarize_card(state: PipelineState) -> str:
    card = state.get("signal") or {}
    return (
        f"{card.get('name') or card.get('code') or '—'} → "
        f"{card.get('action') or '—'} · 置信 {card.get('confidence') or '—'} · "
        f"{(card.get('one_liner') or '')[:60]}"
    )


def _summarize_audit(state: PipelineState) -> str:
    audit = state.get("audit") or {}
    issues = "；".join(audit.get("issues") or []) or "无问题"
    return f"裁决 {audit.get('verdict') or '—'}：{issues}"


def _run_one_symbol(
    state: PipelineState,
    code: str,
    *,
    seq: _StepSeq | None = None,
    on_llm_delta: LlmDeltaCb | None = None,
) -> PipelineState:
    s: PipelineState = {
        **state,
        "current_code": code,
        "_on_llm_delta": on_llm_delta,
    }
    phases = (
        ("analyst_bundle", "新闻/财务/技术分析", nodes.analyst_bundle, _summarize_analyst),
        ("bull_bear_judge", "多空裁决", nodes.bull_bear_judge, _summarize_judge),
        ("trader", "交易员信号卡", nodes.trader, _summarize_card),
        ("auditor", "审计", nodes.auditor, _summarize_audit),
        ("accumulate_signal", "落盘信号", nodes.accumulate_signal, lambda st: f"已写入 {code}"),
    )
    for step, label, fn, summarizer in phases:
        if seq:
            seq.start(step, label)
        try:
            s = {**s, **fn(s)}
        except PipelineCancelled:
            raise
        except Exception as e:  # noqa: BLE001
            if seq:
                seq.fail(step, label, reason=str(e))
            raise
        if seq:
            seq.done(step, label, summary=summarizer(s))
        # 节点快照（与步骤同源 run）
        rec = s.get("_run_recorder")
        if rec is not None and step in (
            "analyst_bundle",
            "bull_bear_judge",
            "trader",
            "auditor",
        ):
            try:
                snap = {
                    "code": code,
                    "step": step,
                    "analyst_news": s.get("analyst_news"),
                    "analyst_fund": s.get("analyst_fund"),
                    "analyst_tech": s.get("analyst_tech"),
                    "bull": s.get("bull"),
                    "bear": s.get("bear"),
                    "judge": s.get("judge"),
                    "signal": s.get("signal"),
                    "audit": s.get("audit"),
                }
                # 每票最终覆盖写；中间阶段写 step 后缀
                if step == "auditor":
                    rec.save_node_snapshot(code, snap)
                else:
                    rec.save_node_snapshot(f"{code}__{step}", snap)
            except Exception:  # noqa: BLE001
                pass
    # 清理内部回调，避免污染返回
    s.pop("_on_llm_delta", None)
    return s


def run_portfolio(
    *,
    query: str = "今天持仓哪些该卖、哪些加仓",
    mode: str = "dry_run",
    as_of: str | None = None,
    liquidity_gate: str | None = None,
    on_step: StepCb | None = None,
    should_cancel: CancelCb | None = None,
    on_llm_delta: LlmDeltaCb | None = None,
    run_recorder: Any = None,
) -> dict[str, Any]:
    seq = _StepSeq(on_step, should_cancel)
    state: PipelineState = {
        "query": query,
        "mode": mode,
        "intent": "portfolio_review",
        "signals": {},
        "audits": {},
        "errors": [],
    }
    if run_recorder is not None:
        state["_run_recorder"] = run_recorder
    if as_of:
        state["as_of"] = as_of
    if liquidity_gate:
        # 请求级覆盖，禁止写入进程 ENV（避免污染后续请求）
        state["liquidity_gate_override"] = liquidity_gate

    try:
        seq.start("load_portfolio", "读取持仓")
        state = {**state, **nodes.load_portfolio(state)}
        n_pos = len((state.get("portfolio") or {}).get("positions") or [])
        seq.done("load_portfolio", "读取持仓", summary=f"{n_pos} 只持仓")

        seq.start("intent_router", "意图路由")
        state = {**state, **nodes.intent_router(state)}
        seq.done(
            "intent_router",
            "意图路由",
            summary=f"{state.get('intent')} · {state.get('reason') or ''}",
        )

        if state.get("intent") == "out_of_scope":
            return {**state, "board_md": "out_of_scope", "errors": ["意图拒答"]}

        seq.start("liquidity_gate", "流动性门控")
        state = {**state, **nodes.liquidity_gate(state)}
        seq.done("liquidity_gate", "流动性门控", summary=_summarize_gate(state))

        seq.start("fetch_quotes", "拉取行情")
        state = {**state, **nodes.fetch_quotes(state)}
        seq.done("fetch_quotes", "拉取行情", summary=_summarize_quotes(state))

        codes = _symbols_for_run(state)
        for i, code in enumerate(codes):
            seq.start("per_symbol", f"逐票分析 {code}（{i + 1}/{len(codes)}）")
            state = _run_one_symbol(
                state, code, seq=None, on_llm_delta=on_llm_delta
            )
            card = (state.get("signals") or {}).get(code) or {}
            seq.done(
                "per_symbol",
                f"逐票分析 {code}",
                summary=f"{card.get('action') or '—'} · {card.get('confidence') or '—'}",
            )

        seq.start("portfolio_digest", "汇总行动看板")
        state = {**state, **nodes.portfolio_digest(state)}
        seq.done("portfolio_digest", "汇总行动看板", summary="看板已生成")
    except PipelineCancelled:
        raise
    except Exception as e:  # noqa: BLE001
        if seq._active:
            seq.fail(seq._active, seq._label, reason=str(e))
        raise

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
    on_step: StepCb | None = None,
    should_cancel: CancelCb | None = None,
    on_llm_delta: LlmDeltaCb | None = None,
    run_recorder: Any = None,
) -> dict[str, Any]:
    seq = _StepSeq(on_step, should_cancel)
    state: PipelineState = {
        "query": query or f"分析 {code}",
        "mode": mode,
        "intent": "deep_symbol",
        "symbols": [code],
        "signals": {},
        "audits": {},
        "errors": [],
    }
    if run_recorder is not None:
        state["_run_recorder"] = run_recorder
    if as_of:
        state["as_of"] = as_of

    try:
        seq.start("load_portfolio", "读取持仓")
        state = {**state, **nodes.load_portfolio(state)}
        n_pos = len((state.get("portfolio") or {}).get("positions") or [])
        held = any(
            p.get("code") == code
            for p in ((state.get("portfolio") or {}).get("positions") or [])
        )
        seq.done(
            "load_portfolio",
            "读取持仓",
            summary=f"{n_pos} 只持仓 · {code}{'在仓' if held else '不在仓'}",
        )

        seq.start("intent_router", "意图路由")
        state = {**state, **nodes.intent_router(state)}
        seq.done(
            "intent_router",
            "意图路由",
            summary=f"{state.get('intent')} · {state.get('reason') or ''}",
        )

        seq.start("liquidity_gate", "流动性门控")
        state = {**state, **nodes.liquidity_gate(state)}
        seq.done("liquidity_gate", "流动性门控", summary=_summarize_gate(state))

        seq.start("fetch_quotes", "拉取行情")
        state = {**state, **nodes.fetch_quotes(state)}
        state = {**state, "current_code": code}
        seq.done("fetch_quotes", "拉取行情", summary=_summarize_quotes(state))

        state = _run_one_symbol(
            state, code, seq=seq, on_llm_delta=on_llm_delta
        )

        seq.start("portfolio_digest", "生成报告摘要")
        state = {**state, **nodes.portfolio_digest(state)}
        seq.done("portfolio_digest", "生成报告摘要", summary=_summarize_card(state))
    except PipelineCancelled:
        raise
    except Exception as e:  # noqa: BLE001
        if seq._active:
            seq.fail(seq._active, seq._label, reason=str(e))
        raise

    return dict(state)
