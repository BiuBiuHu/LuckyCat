from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import yaml

from . import paths
from .schema import DISCLAIMER, audit_card, empty_card
from .state import PipelineState

TZ = timezone(timedelta(hours=8))


def _today() -> str:
    return datetime.now(TZ).strftime("%Y-%m-%d")


def _llm_json(state: PipelineState, *, system: str, user: str, step: str | None = None) -> dict[str, Any]:
    """优先流式：把 reasoning/content 增量推给 state['_on_llm_delta']，并写入 run llm trace。"""
    from .agent_tools import empty_packet, with_facts

    facts = state.get("facts")
    if not (isinstance(facts, dict) and facts.get("ambient")):
        facts = empty_packet()
    user = with_facts(user, facts)
    import time as _time

    on_delta = state.get("_on_llm_delta")
    recorder = state.get("_run_recorder")
    lane = str(state.get("_llm_lane") or "")
    role = str(state.get("_llm_role") or "")
    if lane and step and ":" not in str(step):
        step = f"{lane}:{role or step}"
    spec = None
    profile = state.get("_llm_profile")
    if profile and role:
        from .llm_roles import resolve

        spec = resolve(role, str(profile))
    seq = None
    t0 = _time.monotonic()
    model_used = None
    if spec is not None:
        from .llm_roles import model_name

        model_used = model_name(spec)
    if recorder is not None:
        try:
            from .llm_client import llm_config

            seq = recorder.begin_llm_call(
                step=step or state.get("current_code"),
                system_prompt=system,
                user_prompt=user,
                model=model_used or llm_config().get("model"),
            )
        except Exception:  # noqa: BLE001
            seq = None

    def _fanout(ev: dict[str, Any]) -> None:
        payload = {**ev, "seq": seq, "step": step, "lane": lane, "role": role}
        if ev.get("type") == "done":
            holder = state.get("_llm_meta_out")
            if isinstance(holder, dict):
                holder.update(
                    {
                        "model": model_used,
                        "degraded": bool(ev.get("degraded")),
                        "attempts": ev.get("attempts"),
                        "usage": ev.get("usage") or {},
                        "elapsed_ms": int((_time.monotonic() - t0) * 1000),
                    }
                )
        if on_delta:
            on_delta(payload)
        if recorder is not None and seq is not None:
            try:
                if ev.get("type") == "done":
                    payload = {
                        **payload,
                        "elapsed_ms": int((_time.monotonic() - t0) * 1000),
                    }
                recorder.emit_llm_delta(payload)
            except Exception:  # noqa: BLE001
                pass

    stream_kwargs: dict[str, Any] = {}
    if spec is not None:
        stream_kwargs = {
            "model": model_used,
            "reasoning_effort": spec.effort,
            "thinking": spec.thinking,
            "timeout": spec.timeout_s,
            "temperature": spec.temperature,
        }
    cancel = state.get("_should_cancel")
    if cancel:
        stream_kwargs["should_cancel"] = cancel

    if on_delta or recorder is not None:
        from .llm_client import LlmCancelled, chat_stream

        data: dict[str, Any] | None = None
        err: str | None = None
        try:
            for ev in chat_stream(system=system, user=user, **stream_kwargs):
                typ = ev.get("type")
                if typ in ("reasoning_delta", "content_delta", "done", "error", "restart"):
                    _fanout(ev)
                if typ == "done":
                    data = ev.get("json")
                    if not data and ev.get("error"):
                        err = str(ev.get("error"))
                elif typ == "error":
                    err = str(ev.get("error") or "llm stream error")
        except LlmCancelled as e:
            from .runtime import PipelineCancelled

            raise PipelineCancelled(str(e)) from e
        if data is not None:
            return data
        if err:
            raise RuntimeError(err)
        raise RuntimeError("LLM 流式未返回 JSON")
    from .llm_client import chat_json

    out = chat_json(system=system, user=user)
    if recorder is not None and seq is not None:
        try:
            recorder.emit_llm_delta(
                {
                    "type": "done",
                    "seq": seq,
                    "step": step,
                    "json": out,
                    "raw": json.dumps(out, ensure_ascii=False),
                    "elapsed_ms": int((_time.monotonic() - t0) * 1000),
                }
            )
        except Exception:  # noqa: BLE001
            pass
    return out


def load_portfolio(state: PipelineState) -> dict[str, Any]:
    from .portfolio_view import load_portfolio as _load_portfolio_file

    data = _load_portfolio_file()
    return {
        "portfolio": data,
        "as_of": state.get("as_of") or data.get("as_of") or _today(),
        "errors": list(state.get("errors") or []),
    }


_INTENT_ALLOWED = frozenset(
    {
        "chat",
        "portfolio_review",
        "deep_symbol",
        "deep_research",
        "watch",
        "macro_only",
        "out_of_scope",
    }
)

_INTENT_SYSTEM = """你是 LuckyCat 的意图分类器。根据用户一句话和给出的持仓/关注列表，决定调用哪块能力。
只输出一个 JSON 对象，字段：
- intent: 枚举之一
  - chat：闲聊/身份/能力/用法/感谢问候，不需要跑持仓分析流水线
  - portfolio_review：持仓复盘、该卖/加仓、买卖信号总览、询问关注列表
  - deep_research 或 deep_symbol：点名某几只票做判断（可以只有名称，没有代码）
  - watch：盯盘、盘中跟踪
  - macro_only：宏观/流动性/门控/大盘环境（不针对单票持仓）
  - out_of_scope：无约束荐股、收益承诺、违法违规
- reason: 简短中文理由
- symbols: 字符串数组。只填写 universe 里出现过的代码，或用户原文里的 6 位代码。用名称对应到 universe 的代码。没有则 []
- decision: 布尔。用户是在做买卖决定（该不该卖、怎么操作、能不能买）为 true；只是了解情况（表现怎么样、涨了多少）为 false。拿不准为 true
- scope: named / holdings / watchlist / all。点名的票、持仓、关注列表，或全部

硬约束：不确定 intent 时选 chat，绝不要为了「有用」而选 portfolio_review。
闲聊示例：「你是谁」「你好」「你能做什么」→ chat。
若用户消息里带了 facts，日期和交易日以 facts 为准，不要改写。"""


_SCOPES = frozenset({"named", "holdings", "watchlist", "all"})


def _as_bool(value: Any, default: bool = True) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        s = value.strip().lower()
        if s in ("true", "1", "yes"):
            return True
        if s in ("false", "0", "no"):
            return False
    return default


def _intent_universe() -> list[dict[str, Any]]:
    try:
        portfolio = (load_portfolio({}) or {}).get("portfolio") or {}
    except Exception:  # noqa: BLE001
        portfolio = {}
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    for pos in portfolio.get("positions") or []:
        code = str((pos or {}).get("code") or "").strip()
        if code and code not in seen:
            seen.add(code)
            rows.append({"code": code, "name": (pos or {}).get("name") or code, "held": True})
    try:
        from .follow_symbols import list_follow_symbols

        for row in list_follow_symbols():
            code = str((row or {}).get("code") or "").strip()
            if code and code not in seen:
                seen.add(code)
                rows.append(
                    {"code": code, "name": (row or {}).get("name") or code, "held": False}
                )
    except Exception:  # noqa: BLE001
        pass
    return rows


def _resolve_symbols(raw: Any, query: str, universe: list[dict[str, Any]]) -> list[str]:
    allowed = {str(u.get("code")): u for u in universe if u.get("code")}
    by_name = {
        str(u.get("name")): str(u.get("code"))
        for u in universe
        if u.get("name") and u.get("code")
    }
    query_codes = set(_extract_symbol_codes(query))
    out: list[str] = []

    def add(code: str) -> None:
        if code and code not in out:
            out.append(code)

    items = raw if isinstance(raw, list) else []
    for item in items:
        text = str(item or "").strip()
        if not text:
            continue
        found = _extract_symbol_codes(text)
        if found:
            for code in found:
                if code in allowed or code in query_codes:
                    add(code)
            continue
        upper = text.upper()
        if upper in allowed or upper in query_codes:
            add(upper)
            continue
        if text in by_name:
            add(by_name[text])
    for code in _extract_symbol_codes(query):
        add(code)
    return out


def _scope_of(raw: Any, symbols: list[str]) -> str:
    scope = str(raw or "").strip().lower()
    if scope in _SCOPES:
        return scope
    return "named" if symbols else "holdings"


def _normalize_intent(raw: str | None) -> str:
    s = str(raw or "").strip().lower().replace("-", "_").replace(" ", "_")
    aliases = {
        "smalltalk": "chat",
        "chitchat": "chat",
        "greeting": "chat",
        "identity": "chat",
        "portfolio": "portfolio_review",
        "review": "portfolio_review",
        "deep": "deep_symbol",
        "deep_research": "deep_symbol",
        "symbol": "deep_symbol",
        "intraday": "watch",
        "macro": "macro_only",
        "liquidity": "macro_only",
        "refuse": "out_of_scope",
    }
    s = aliases.get(s, s)
    if s not in _INTENT_ALLOWED and s != "deep_symbol":
        return "chat"
    if s == "deep_research":
        return "deep_symbol"
    if s == "watch":
        # 盯盘与复盘共用分析图输入，chat_runner 按 portfolio_review 跑板
        return "watch"
    return s


def _extract_symbol_codes(text: str) -> list[str]:
    import re

    out: list[str] = []
    for c in re.findall(r"\b(\d{6})\b", text or ""):
        suf = ".SH" if c.startswith(("5", "6", "9")) else ".SZ"
        code = f"{c}{suf}"
        if code not in out:
            out.append(code)
    return out


def intent_router(state: PipelineState) -> dict[str, Any]:
    """LLM 结构化意图路由。默认 chat；禁止默认 fallback 到 portfolio_review。"""
    q = (state.get("query") or "").strip()
    symbols = list(state.get("symbols") or [])
    if state.get("intent"):
        intent = _normalize_intent(str(state.get("intent")))
        if intent == "watch":
            intent = "portfolio_review"
        resolved = symbols or _extract_symbol_codes(q)
        return {
            "intent": intent,
            "symbols": resolved,
            "reason": state.get("reason") or "调用方指定意图",
            "decision": _as_bool(state.get("decision"), True),
            "scope": _scope_of(state.get("scope"), resolved),
        }

    if not symbols:
        symbols = _extract_symbol_codes(q)
    universe = _intent_universe()

    # 模型决定能力；无 Key / 失败时安全落到 chat（不进图）
    try:
        from .llm_client import chat_json, llm_ready
        from .llm_roles import model_name, resolve

        if llm_ready():
            profile = str(state.get("_llm_profile") or "interactive")
            spec = resolve("intent", profile)
            payload = {"message": q or "（空）", "universe": universe}
            if state.get("facts"):
                payload["facts"] = state.get("facts")
            out = chat_json(
                system=_INTENT_SYSTEM,
                user=json.dumps(payload, ensure_ascii=False),
                model=model_name(spec),
                temperature=0.0,
                timeout=spec.timeout_s,
                reasoning_effort=spec.effort,
                thinking=spec.thinking,
            )
            intent = _normalize_intent(str(out.get("intent") or "chat"))
            reason = str(out.get("reason") or "模型意图分类").strip() or "模型意图分类"
            merged = _resolve_symbols(out.get("symbols"), q, universe)
            for code in symbols:
                if code not in merged:
                    merged.append(code)
            decision = _as_bool(out.get("decision"), True)
            scope = _scope_of(out.get("scope"), merged)
            if intent == "watch":
                return {
                    "intent": "portfolio_review",
                    "symbols": merged,
                    "reason": reason or "盯盘/盘中跟踪",
                    "decision": decision,
                    "scope": scope,
                }
            if intent == "deep_research":
                intent = "deep_symbol"
            return {
                "intent": intent,
                "symbols": merged,
                "reason": reason,
                "decision": decision,
                "scope": scope,
            }
    except Exception as e:  # noqa: BLE001
        return {
            "intent": "chat",
            "symbols": symbols,
            "reason": f"意图分类失败，默认闲聊（{type(e).__name__}）",
            "decision": True,
            "scope": _scope_of(None, symbols),
        }

    return {
        "intent": "chat",
        "symbols": symbols,
        "reason": "无 LLM，默认闲聊（不进分析图）",
        "decision": True,
        "scope": _scope_of(None, symbols),
    }


def liquidity_gate(state: PipelineState) -> dict[str, Any]:
    """央行 OMO + 短端利率真门控；请求级/ENV 覆盖优先。红灯压加仓不压卖出。"""
    import os

    override = str(
        state.get("liquidity_gate_override")
        or os.environ.get("LIQUIDITY_GATE_OVERRIDE")
        or ""
    ).strip()
    if override in ("绿", "黄", "红", "数据不足"):
        src = "请求覆盖" if state.get("liquidity_gate_override") else "环境变量覆盖"
        return {"liquidity_gate": override, "gate_note": src}

    try:
        from a_share_data.liquidity import evaluate_liquidity_gate

        result = evaluate_liquidity_gate()
        gate = result.get("liquidity_gate") or "数据不足"
        note = result.get("gate_note") or ""
        gaps = result.get("gaps") or []
        if gaps:
            note = (note + "｜gaps=" + ";".join(str(g) for g in gaps[:3])).strip("｜")
        return {"liquidity_gate": gate, "gate_note": note}
    except Exception as e:  # noqa: BLE001
        return {
            "liquidity_gate": "数据不足",
            "gate_note": f"流动性抓取异常：{e}；不默认绿灯",
        }


def fetch_quotes(state: PipelineState) -> dict[str, Any]:
    portfolio = state.get("portfolio") or {}
    positions = portfolio.get("positions") or []
    codes = [p["code"] for p in positions]
    try:
        from .follow_symbols import follow_codes

        codes = list(dict.fromkeys(codes + follow_codes()))
    except Exception:  # noqa: BLE001
        pass
    if state.get("intent") == "deep_symbol":
        codes = list(dict.fromkeys((state.get("symbols") or []) + codes))

    if not codes:
        return {"quotes": {}, "quote_errors": {"_": "no codes"}}

    try:
        from a_share_data.quotes import fetch_quotes_for_codes

        payload = fetch_quotes_for_codes(codes)
        # 可选落盘
        paths.QUOTES_LATEST.parent.mkdir(parents=True, exist_ok=True)
        paths.QUOTES_LATEST.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return {"quotes": payload.get("quotes") or {}, "quote_errors": payload.get("errors") or {}}
    except Exception as e:  # noqa: BLE001
        errors = {c: str(e) for c in codes}
        return {
            "quotes": {},
            "quote_errors": errors,
            "errors": list(state.get("errors") or []) + [f"quotes:{e}"],
        }


def _pos_map(portfolio: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {p["code"]: p for p in (portfolio.get("positions") or [])}


def _resolve_name(code: str, pos: dict[str, Any] | None, quote: dict[str, Any] | None) -> str:
    for src in (pos or {}, quote or {}):
        n = src.get("name")
        if n:
            return str(n)
    return code


def _analyst_news_for_code(
    code: str,
    *,
    mode: str,
    state: PipelineState | None = None,
) -> dict[str, Any]:
    """拉取公开新闻；llm 模式下用提示词润色 summary（禁止无来源编造）。"""
    try:
        from a_share_data.news import fetch_news_for_code

        news = fetch_news_for_code(code)
    except Exception as e:  # noqa: BLE001
        news = {
            "code": code,
            "items": [],
            "summary": "新闻拉取失败",
            "gaps": [str(e)],
            "source": "a_share_data.news",
        }

    if mode != "llm" or not news.get("items"):
        return news

    try:
        from .llm_client import chat_json, llm_ready, load_prompt

        if not llm_ready():
            return news
        packed = {
            "code": code,
            "items": news.get("items") or [],
            "gaps": news.get("gaps") or [],
            "rule": "只能基于 items 中已有 title/source/url 写 summary 与 sentiment；禁止新增无来源事件",
        }
        user = json.dumps(packed, ensure_ascii=False)
        if state is not None and state.get("_llm_profile"):
            enriched = dict(state)
            enriched["_llm_role"] = "analyst_news"
            out = _llm_json(enriched, system=load_prompt("analyst-news"), user=user, step="news")
        else:
            out = chat_json(
                system=load_prompt("analyst-news"),
                user=user,
            )
        # 只允许覆盖 summary / items.sentiment；items 本体仍以工具结果为准
        if isinstance(out.get("summary"), str) and out["summary"].strip():
            news["summary"] = out["summary"].strip()
        llm_items = out.get("items")
        if isinstance(llm_items, list) and llm_items:
            by_title = {
                str(it.get("title") or ""): it
                for it in llm_items
                if isinstance(it, dict)
            }
            for it in news["items"]:
                hit = by_title.get(it.get("title") or "")
                if hit and hit.get("sentiment") in ("偏多", "偏空", "中性"):
                    it["sentiment"] = hit["sentiment"]
        news["llm_enriched"] = True
    except Exception as e:  # noqa: BLE001
        news["gaps"] = list(news.get("gaps") or []) + [f"analyst-news llm 润色失败: {e}"]
    return news


def _analyst_fund_for_code(
    code: str,
    *,
    mode: str,
    pos: dict[str, Any] | None,
    state: PipelineState | None = None,
) -> dict[str, Any]:
    """拉取估值/财报可算事实；llm 可选润色 summary（禁止编造数字）。"""
    try:
        from a_share_data.fundamentals import fetch_fundamentals_for_code

        fund = fetch_fundamentals_for_code(code)
    except Exception as e:  # noqa: BLE001
        fund = {
            "code": code,
            "metrics": [],
            "summary": "财务/估值拉取失败",
            "gaps": [str(e)],
            "source": "a_share_data.fundamentals",
        }

    # 附带仓位事实（非估值 API，但 trader 需要）
    fund["max_weight_pct"] = (pos or {}).get("max_weight_pct")
    fund["shares"] = (pos or {}).get("shares")
    fund["cost"] = (pos or {}).get("cost")

    if mode != "llm" or not fund.get("metrics"):
        return fund

    try:
        from .llm_client import chat_json, llm_ready, load_prompt

        if not llm_ready():
            return fund
        packed = {
            "code": code,
            "metrics": fund.get("metrics") or [],
            "gaps": fund.get("gaps") or [],
            "as_of": fund.get("as_of"),
            "rule": "只能复述 metrics 中已有 value/source/as_of；禁止预测点位与编造数字",
        }
        user = json.dumps(packed, ensure_ascii=False)
        if state is not None and state.get("_llm_profile"):
            enriched = dict(state)
            enriched["_llm_role"] = "analyst_fund"
            out = _llm_json(
                enriched,
                system=load_prompt("analyst-fundamentals"),
                user=user,
                step="fund",
            )
        else:
            out = chat_json(
                system=load_prompt("analyst-fundamentals"),
                user=user,
            )
        if isinstance(out.get("summary"), str) and out["summary"].strip():
            fund["summary"] = out["summary"].strip()
        fund["llm_enriched"] = True
    except Exception as e:  # noqa: BLE001
        fund["gaps"] = list(fund.get("gaps") or []) + [
            f"analyst-fundamentals llm 润色失败: {e}"
        ]
    return fund


def analyst_bundle(state: PipelineState) -> dict[str, Any]:
    """tech/news/fund：行情启发式 + 新闻 Tool + 财务/估值事实。"""
    code = state["current_code"]
    q = (state.get("quotes") or {}).get(code) or {}
    pos = _pos_map(state.get("portfolio") or {}).get(code) or {}
    name = _resolve_name(code, pos, q)
    last = q.get("last") or pos.get("last")
    chg = q.get("chg_pct")
    cost = pos.get("cost")
    pnl = None
    if last and cost:
        pnl = round((float(last) / float(cost) - 1) * 100, 2)
    mode = str(state.get("mode") or "dry_run")

    tech = {
        "code": code,
        "name": name,
        "last": last,
        "chg_pct": chg,
        "pnl_pct_vs_cost": pnl if pnl is not None else pos.get("pnl_pct_vs_cost"),
        "source": q.get("source") or pos.get("quote_source") or "portfolio/snapshot",
        "summary": f"{name}({code}) 现价={last} 日涨跌={chg}% 相对成本={pnl if pnl is not None else '未知'}%",
    }
    news = _analyst_news_for_code(code, mode=mode)
    fund = _analyst_fund_for_code(code, mode=mode, pos=pos)
    return {"analyst_tech": tech, "analyst_news": news, "analyst_fund": fund}


def _bull_bear_judge_dry(state: PipelineState) -> dict[str, Any]:
    tech = state.get("analyst_tech") or {}
    pnl = tech.get("pnl_pct_vs_cost")
    chg = tech.get("chg_pct")
    bull_pts = []
    bear_pts = []
    if chg is not None and float(chg) > 0:
        bull_pts.append(f"当日上涨 {chg}%")
    if chg is not None and float(chg) < 0:
        bear_pts.append(f"当日下跌 {chg}%")
    if pnl is not None and float(pnl) > 5:
        bull_pts.append(f"相对成本浮盈 {pnl}%")
    if pnl is not None and float(pnl) < -8:
        bear_pts.append(f"相对成本浮亏 {pnl}%")
    if not bull_pts:
        bull_pts.append("暂无明显多头量价证据（dry_run）")
    if not bear_pts:
        bear_pts.append("暂无明显空头量价证据（dry_run）")

    score = 0
    if chg is not None:
        score += 1 if float(chg) > 0 else -1
    if pnl is not None:
        if float(pnl) < -10:
            score -= 2
        elif float(pnl) > 10:
            score += 1
    if score <= -2:
        lean = "偏空"
    elif score >= 2:
        lean = "偏多"
    else:
        lean = "中性"

    return {
        "bull": {"points": bull_pts},
        "bear": {"points": bear_pts},
        "judge": {"lean": lean, "score": score, "note": "dry_run 启发式裁决"},
    }


def _bull_bear_judge_llm(state: PipelineState) -> dict[str, Any]:
    from .llm_client import load_prompt

    tech = state.get("analyst_tech") or {}
    news = state.get("analyst_news") or {}
    fund = state.get("analyst_fund") or {}
    gate = state.get("liquidity_gate") or "数据不足"
    payload = {
        "analyst_tech": tech,
        "analyst_news": news,
        "analyst_fund": fund,
        "liquidity_gate": gate,
        "disclaimer": DISCLAIMER,
    }
    user = json.dumps(payload, ensure_ascii=False)
    bull = _llm_json(state, system=load_prompt("bull"), user=user, step="bull")
    bear = _llm_json(state, system=load_prompt("bear"), user=user, step="bear")
    judge = _llm_json(
        state,
        system=load_prompt("judge"),
        user=json.dumps(
            {"bull": bull, "bear": bear, "liquidity_gate": gate, "tech": tech},
            ensure_ascii=False,
        ),
        step="judge",
    )
    lean = judge.get("lean") or "中性"
    if lean not in ("偏多", "偏空", "中性"):
        lean = "中性"
    return {
        "bull": {"points": list(bull.get("points") or []) or ["LLM 未给出多头点"]},
        "bear": {"points": list(bear.get("points") or []) or ["LLM 未给出空头点"]},
        "judge": {
            "lean": lean,
            "rationale": judge.get("rationale") or "",
            "open_questions": judge.get("open_questions") or [],
            "note": "llm",
        },
    }


def bull_bear_judge(state: PipelineState) -> dict[str, Any]:
    if state.get("mode") == "llm":
        try:
            from .llm_client import llm_ready, not_ready_message

            if llm_ready():
                return _bull_bear_judge_llm(state)
            err = not_ready_message(
                "llm 模式但未配置 LLM_API_KEY_DS/DEEPSEEK_API_KEY，回退 dry_run"
            )
        except Exception as e:  # noqa: BLE001
            err = f"llm bull_bear_judge 失败，回退 dry_run: {e}"
        out = _bull_bear_judge_dry(state)
        out["judge"] = {**(out.get("judge") or {}), "fallback": err}
        return {
            **out,
            "errors": list(state.get("errors") or []) + [err],
        }
    return _bull_bear_judge_dry(state)


def _trader_dry(state: PipelineState) -> dict[str, Any]:
    code = state["current_code"]
    as_of = state.get("as_of") or _today()
    gate = state.get("liquidity_gate") or "数据不足"
    pos = _pos_map(state.get("portfolio") or {}).get(code)
    in_pf = pos is not None
    tech = state.get("analyst_tech") or {}
    judge = state.get("judge") or {}
    lean = judge.get("lean") or "中性"
    pnl = tech.get("pnl_pct_vs_cost")
    last = tech.get("last")

    name = _resolve_name(code, pos, (state.get("quotes") or {}).get(code))
    if not name or name == code:
        name = tech.get("name") or code
    card = empty_card(code, as_of, name=name, in_portfolio=in_pf)
    card["liquidity_gate"] = gate
    if pos:
        card["position_context"] = {
            "shares": pos.get("shares"),
            "cost": pos.get("cost"),
            "last": last,
            "pnl_pct": pnl,
            "weight_pct": None,
            "max_weight_pct": pos.get("max_weight_pct"),
        }

    if in_pf and pnl is not None and float(pnl) <= -12:
        action, conf = "减仓", "中"
        card["exit_rules"] = [f"相对成本浮亏约 {pnl}%：评估减仓/止损"]
    elif in_pf and lean == "偏空" and pnl is not None and float(pnl) < 0:
        action, conf = "持有", "低"
        card["exit_rules"] = ["若继续跌破成本再下探 5% 则复评减仓"]
    elif in_pf and lean == "偏多" and gate != "红":
        action, conf = "持有", "中"
        card["add_rules"] = ["趋势确认且未超 max_weight 时可小额加仓；红灯禁止"]
    elif in_pf:
        action, conf = "持有", "低"
    else:
        action, conf = "观望", "低"

    if gate == "红" and action in ("买入", "加仓"):
        action, conf = ("持有" if in_pf else "观望"), "低"

    card["action"] = action
    card["confidence"] = conf
    cost = (pos or {}).get("cost")
    # 行内信号字段：价位 / 止损 / 一句话（确定性启发式，非承诺）
    if last is not None:
        try:
            last_f = float(last)
            card["price_band"] = {
                "low": round(last_f * 0.98, 3),
                "high": round(last_f * 1.02, 3),
            }
        except (TypeError, ValueError):
            card["price_band"] = {"low": None, "high": None}
    if cost is not None and in_pf:
        try:
            cost_f = float(cost)
            # 默认止盈/止损：成本 ±8%（研究启发式，可被 exit_rules 覆盖）
            card["take_profit"] = round(cost_f * 1.08, 3)
            card["stop_loss"] = round(cost_f * 0.92, 3)
        except (TypeError, ValueError):
            card["take_profit"] = None
            card["stop_loss"] = None
    if (pos or {}).get("max_weight_pct") is not None:
        card["sizing"] = f"上限 {pos.get('max_weight_pct')}% 总资产"
    card["one_liner"] = {
        "减仓": f"浮亏偏深或偏空，评估减仓（门控{gate}）",
        "卖出": f"卖出侧信号触发，复核仓位（门控{gate}）",
        "加仓": f"偏多且未触红灯，可小额加仓但勿超上限",
        "持有": f"倾向持有观望，等待更清晰触发（门控{gate}）",
        "观望": "未持仓或证据不足，观望",
        "买入": "可选买入关注，非催单",
    }.get(action, f"动作={action}")
    card["evidence"] = [
        {
            "type": "FACT",
            "text": tech.get("summary") or "无行情摘要",
            "source": tech.get("source") or "unknown",
        },
        {
            "type": "INFERENCE",
            "text": f"裁决倾向={lean}；门控={gate}",
            "source": "judge+liquidity-gate",
        },
    ]
    if tech.get("last") is not None:
        card["evidence"].insert(
            0,
            {
                "type": "FACT",
                "text": f"报价 last={tech.get('last')} chg_pct={tech.get('chg_pct')}",
                "source": tech.get("source") or "quotes",
            },
        )
    card["invalid_if"] = ["行情源失败超过1日", "持仓文件未更新"]
    card["disclaimer"] = DISCLAIMER
    return {"signal": card}


def readable_evidence(raw: Any) -> list[dict[str, str]]:
    """把模型返回的证据收成可读的几条。

    整段字符串、或被拆成逐字的列表，都拼回原文，避免报告里一行一个字。
    """
    if isinstance(raw, str):
        pieces: list[Any] = [raw]
    elif isinstance(raw, dict):
        pieces = [raw]
    elif isinstance(raw, list):
        pieces = list(raw)
    else:
        pieces = []

    items: list[dict[str, str]] = []
    for piece in pieces:
        if isinstance(piece, dict):
            text = str(piece.get("text") or "")
            if not text.strip():
                continue
            items.append(
                {
                    "type": str(piece.get("type") or "INFERENCE"),
                    "text": text,
                    "source": str(piece.get("source") or "llm:trader"),
                }
            )
        elif isinstance(piece, str) and piece.strip():
            items.append({"type": "INFERENCE", "text": piece, "source": "llm:trader"})

    merged: list[dict[str, str]] = []
    buf: list[dict[str, str]] = []

    def flush() -> None:
        if not buf:
            return
        text = "".join(item["text"] for item in buf).strip()
        if text:
            merged.append({**buf[0], "text": text})
        buf.clear()

    for item in items:
        shard = len(item["text"]) <= 1
        if shard and buf and (buf[0]["type"] != item["type"] or buf[0]["source"] != item["source"]):
            flush()
        if shard:
            buf.append(item)
        else:
            flush()
            merged.append({**item, "text": item["text"].strip()})
    flush()
    return merged


def _trader_llm(state: PipelineState) -> dict[str, Any]:
    from .llm_client import load_prompt

    code = state["current_code"]
    as_of = state.get("as_of") or _today()
    gate = state.get("liquidity_gate") or "数据不足"
    pos = _pos_map(state.get("portfolio") or {}).get(code)
    in_pf = pos is not None
    tech = state.get("analyst_tech") or {}
    news = state.get("analyst_news") or {}
    fund = state.get("analyst_fund") or {}
    judge = state.get("judge") or {}
    bull = state.get("bull") or {}
    bear = state.get("bear") or {}
    last = tech.get("last")
    pnl = tech.get("pnl_pct_vs_cost")

    name = _resolve_name(code, pos, (state.get("quotes") or {}).get(code))
    if not name or name == code:
        name = tech.get("name") or code

    base = empty_card(code, as_of, name=name, in_portfolio=in_pf)
    base["liquidity_gate"] = gate
    if pos:
        base["position_context"] = {
            "shares": pos.get("shares"),
            "cost": pos.get("cost"),
            "last": last,
            "pnl_pct": pnl,
            "weight_pct": None,
            "max_weight_pct": pos.get("max_weight_pct"),
        }

    user = json.dumps(
        {
            "code": code,
            "name": name,
            "as_of": as_of,
            "in_portfolio": in_pf,
            "liquidity_gate": gate,
            "position": pos,
            "analyst_tech": tech,
            "analyst_news": news,
            "analyst_fund": fund,
            "bull": bull,
            "bear": bear,
            "judge": judge,
            "depth": state.get("analysis_depth") or "full",
            "required_schema_keys": list(base.keys()),
            "allowed_actions": ["买入", "加仓", "持有", "减仓", "卖出", "观望"],
            "allowed_confidence": ["低", "中", "高"],
            "disclaimer": DISCLAIMER,
        },
        ensure_ascii=False,
    )
    raw = _llm_json(state, system=load_prompt("trader"), user=user, step="trader")
    card = {**base, **{k: raw[k] for k in raw if k in base or k in (
        "action", "confidence", "horizon", "entry_rules", "exit_rules",
        "add_rules", "invalid_if", "evidence", "position_context",
        "one_liner", "price_band", "take_profit", "stop_loss", "sizing",
    )}}
    card["code"] = code
    card["name"] = name
    card["as_of"] = as_of
    card["in_portfolio"] = in_pf
    card["liquidity_gate"] = gate
    card["disclaimer"] = DISCLAIMER
    if card.get("action") not in ("买入", "加仓", "持有", "减仓", "卖出", "观望"):
        card["action"] = "持有" if in_pf else "观望"
    if card.get("confidence") not in ("低", "中", "高"):
        card["confidence"] = "低"
    if gate == "红" and card.get("action") in ("买入", "加仓"):
        card["action"] = "持有" if in_pf else "观望"
        card["confidence"] = "低"

    # 规范化列表字段：模型常把 evidence 弄成纯字符串列表
    for list_key in ("entry_rules", "exit_rules", "add_rules", "invalid_if"):
        val = card.get(list_key)
        if isinstance(val, str):
            card[list_key] = [val] if val.strip() else []
        elif not isinstance(val, list):
            card[list_key] = []
        else:
            card[list_key] = [str(x) for x in val if x is not None]

    card["evidence"] = readable_evidence(card.get("evidence"))

    if not card.get("evidence"):
        card["evidence"] = [
            {
                "type": "FACT",
                "text": tech.get("summary") or f"报价 last={last}",
                "source": tech.get("source") or "quotes",
            },
            {
                "type": "INFERENCE",
                "text": f"LLM 裁决 lean={judge.get('lean')}；门控={gate}",
                "source": "llm:trader",
            },
        ]
    if not card.get("invalid_if"):
        card["invalid_if"] = ["行情源失败超过1日", "持仓文件未更新", "新闻/财务缺口未补"]
    if not isinstance(card.get("position_context"), dict):
        card["position_context"] = base.get("position_context") or {}
    return {"signal": card}


def trader(state: PipelineState) -> dict[str, Any]:
    if state.get("mode") == "llm":
        try:
            from .llm_client import llm_ready, not_ready_message

            if llm_ready():
                return _trader_llm(state)
            err = not_ready_message(
                "llm 模式但未配置 LLM_API_KEY_DS/DEEPSEEK_API_KEY，回退 dry_run"
            )
        except Exception as e:  # noqa: BLE001
            err = f"llm trader 失败，回退 dry_run: {e}"
        out = _trader_dry(state)
        return {
            **out,
            "errors": list(state.get("errors") or []) + [err],
        }
    return _trader_dry(state)


def auditor(state: PipelineState) -> dict[str, Any]:
    card = state.get("signal") or {}
    result = audit_card(card)
    # 红灯高置信冲突时降级动作（自动修复一轮）
    if result["verdict"] == "REVISE" and any("红灯" in i for i in result["issues"]):
        fixed = dict(card)
        if fixed.get("action") in ("买入", "加仓"):
            fixed["action"] = "持有" if fixed.get("in_portfolio") else "观望"
            fixed["confidence"] = "低"
            result = audit_card(fixed)
            return {"signal": fixed, "audit": result}
    return {"audit": result}


def persist_signal(code: str, card: dict[str, Any], as_of: str, *, mode: str | None = None) -> None:
    """单票信号落盘。Postgres 为主，文件双写过渡；同时追加进信号台账（用于评估）。"""
    from .db import repos as db_repos
    from .db.config import write_files_enabled
    from .db.safe import db_write

    payload = dict(card)
    if write_files_enabled():
        out_dir = paths.SIGNALS / code.replace(".", "_")
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / f"{as_of}.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    db_write(lambda s: db_repos.upsert_signal(s, code=code, as_of=as_of, payload=payload))
    record_signal_ledger(payload, as_of, mode=mode)


def record_signal_ledger(card: dict[str, Any], as_of: str, *, mode: str | None = None) -> str | None:
    """信号追加进台账（只追加，评估用）；失败只返回错误文本，不影响看板。

    LUCKYCAT_LEDGER=off 关闭。
    """
    if os.environ.get("LUCKYCAT_LEDGER", "").strip().lower() in ("off", "0", "false"):
        return None
    if not card.get("code"):
        return None
    try:
        from .signal_ledger import SignalLedger, pipeline_signal

        SignalLedger(paths.LEDGER_DB).record(pipeline_signal({**card, "as_of": as_of}, mode=mode))
        return None
    except Exception as e:  # noqa: BLE001
        return f"ledger:{card.get('code')}:{e}"


def accumulate_signal(state: PipelineState) -> dict[str, Any]:
    code = state["current_code"]
    signals = dict(state.get("signals") or {})
    audits = dict(state.get("audits") or {})
    card = dict(state.get("signal") or {})
    rec = state.get("_run_recorder")
    if rec is not None:
        card["run_id"] = getattr(rec, "run_id", None)
    signals[code] = card
    audits[code] = state.get("audit") or {}
    persist_signal(code, card, state.get("as_of") or _today(), mode=state.get("mode"))
    return {"signals": signals, "audits": audits, "signal": card}


def portfolio_digest(state: PipelineState) -> dict[str, Any]:
    as_of = state.get("as_of") or _today()
    gate = state.get("liquidity_gate") or "数据不足"
    signals = state.get("signals") or {}

    sell_rows: list[str] = []
    add_rows: list[str] = []
    hold_rows: list[str] = []

    for code, card in signals.items():
        name = card.get("name") or code
        label = f"{name} `{code}`"
        action = card.get("action")
        conf = card.get("confidence")
        ctx = card.get("position_context") or {}
        pnl = ctx.get("pnl_pct")
        pnl_s = f"{pnl}%" if pnl is not None else "未知"
        reason = ""
        if card.get("evidence"):
            reason = card["evidence"][0].get("text", "")[:48]
        trigger = "；".join((card.get("exit_rules") or card.get("add_rules") or ["—"])[:1])
        if action in ("卖出", "减仓"):
            sell_rows.append(
                f"| {label} | {action} | {conf} | {pnl_s} | {reason} | {trigger} |"
            )
        elif action == "加仓":
            if gate == "红":
                continue
            add_rows.append(
                f"| {label} | {conf} | {pnl_s} | {ctx.get('max_weight_pct')} | {reason} | {trigger} |"
            )
        else:
            hold_rows.append(
                f"| {label} | {action} | {conf} | {pnl_s} | {reason} | {trigger} |"
            )

    def _section(title: str, header: str, sep: str, rows: list[str]) -> str:
        body = "\n".join(rows) if rows else "| （无） |"
        return f"## {title}\n{header}\n{sep}\n{body}\n"

    md = f"""# 持仓行动看板 {as_of}

> {DISCLAIMER}

**大盘/流动性门控：** {gate}（{state.get('gate_note') or ''}）
**模式：** {state.get('mode') or 'dry_run'} · 意图：{state.get('intent')}

"""
    md += _section(
        "建议卖出 / 减仓",
        "| 名称/代码 | 动作 | 置信 | 浮盈亏 | 一句话原因 | 触发条件 |",
        "|-----------|------|------|--------|------------|----------|",
        sell_rows,
    )
    md += "\n"
    md += _section(
        "建议加仓",
        "| 名称/代码 | 置信 | 浮盈亏 | 距仓位上限 | 一句话原因 | 触发条件 |",
        "|-----------|------|--------|------------|------------|----------|",
        add_rows,
    )
    md += "\n"
    md += _section(
        "建议持有（观察）",
        "| 名称/代码 | 动作 | 置信 | 浮盈亏 | 一句话原因 | 触发条件 |",
        "|-----------|------|------|--------|------------|----------|",
        hold_rows,
    )
    from .board_view import build_action_board, diff_actions

    changes = diff_actions(as_of)
    md += "\n## 今日相对昨日的变化提示\n"
    for line in changes:
        md += f"- {line}\n"

    md += "\n## 审计摘要\n"
    for code, aud in (state.get("audits") or {}).items():
        md += f"- {code}: {aud.get('verdict')} {aud.get('issues')}\n"

    from .db.config import write_files_enabled
    from .db import repos as db_repos
    from .db.safe import db_write

    board_json = build_action_board(
        signals,
        as_of=as_of,
        gate=gate,
        gate_note=state.get("gate_note"),
        mode=state.get("mode") or "dry_run",
        intent=state.get("intent") or "portfolio_review",
        audits=state.get("audits") or {},
        changes=changes,
    )
    board_path = paths.PORTFOLIO_BOARDS / f"{as_of}.md"
    if write_files_enabled():
        paths.PORTFOLIO_BOARDS.mkdir(parents=True, exist_ok=True)
        board_path.write_text(md, encoding="utf-8")
    db_write(
        lambda s: db_repos.upsert_digest(
            s,
            as_of=as_of,
            board_md=md,
            board_json=board_json,
            path=str(board_path),
        )
    )
    return {"board_md": md, "board_path": str(board_path), "board_changes": changes}
