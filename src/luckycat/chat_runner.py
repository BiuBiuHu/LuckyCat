"""主对话研究壳：自然语言 → 意图路由 → 复用流水线 → 报告产物。"""

from __future__ import annotations

import json
import re
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from . import nodes, paths
from .board_view import pipeline_summary
from .schema import DISCLAIMER

TZ = timezone(timedelta(hours=8))
StepCb = Callable[[dict[str, Any]], None]


def _now() -> datetime:
    return datetime.now(TZ)


def _ts() -> str:
    return _now().strftime("%Y-%m-%dT%H:%M:%S%z")


def _conv_dir(conversation_id: str) -> Path:
    d = paths.INTERNAL / "conversations" / conversation_id
    d.mkdir(parents=True, exist_ok=True)
    return d


def _emit(cb: StepCb | None, **payload: Any) -> None:
    if cb:
        cb({"ts": _ts(), **payload})


def _extract_codes(text: str) -> list[str]:
    codes = re.findall(r"\b(\d{6})\b", text or "")
    out: list[str] = []
    for c in codes:
        suf = ".SH" if c.startswith(("5", "6", "9")) else ".SZ"
        out.append(f"{c}{suf}")
    return list(dict.fromkeys(out))


def _write_json(path: Path, obj: Any) -> None:
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


def _file_entry(path: Path, *, title: str, kind: str) -> dict[str, Any]:
    st = path.stat()
    return {
        "name": path.name,
        "title": title,
        "kind": kind,
        "size": st.st_size,
        "mtime": datetime.fromtimestamp(st.st_mtime, TZ).strftime("%Y-%m-%d %H:%M:%S"),
        "path": str(path.relative_to(paths.REPO_ROOT)),
    }


def list_conversation_files(conversation_id: str) -> list[dict[str, Any]]:
    d = paths.INTERNAL / "conversations" / conversation_id
    if not d.is_dir():
        return []
    meta_path = d / "meta.json"
    titles: dict[str, str] = {}
    if meta_path.exists():
        try:
            titles = (json.loads(meta_path.read_text(encoding="utf-8")) or {}).get("file_titles") or {}
        except Exception:  # noqa: BLE001
            titles = {}
    files: list[dict[str, Any]] = []
    for p in sorted(d.iterdir(), key=lambda x: x.stat().st_mtime, reverse=True):
        if not p.is_file() or p.name == "meta.json":
            continue
        kind = "md" if p.suffix == ".md" else ("json" if p.suffix == ".json" else "file")
        files.append(
            _file_entry(p, title=titles.get(p.name) or p.name, kind=kind)
        )
    return files


def read_conversation_file(conversation_id: str, name: str) -> tuple[str, str]:
    if "/" in name or "\\" in name or name.startswith("."):
        raise FileNotFoundError(name)
    path = paths.INTERNAL / "conversations" / conversation_id / name
    if not path.is_file():
        raise FileNotFoundError(name)
    media = "text/markdown; charset=utf-8" if path.suffix == ".md" else "application/json; charset=utf-8"
    if path.suffix not in (".md", ".json", ".txt"):
        media = "application/octet-stream"
    return path.read_text(encoding="utf-8"), media


def _portfolio_report_md(summary: dict[str, Any], *, query: str, elapsed_s: float) -> str:
    board = summary.get("board") or {}
    gate = summary.get("gate") or "数据不足"
    note = summary.get("gate_note") or ""
    actions = summary.get("actions") or {}
    lines = [
        f"# 持仓复盘报告",
        "",
        f"> {DISCLAIMER}",
        "",
        f"- 提问：{query}",
        f"- 模式：{summary.get('mode')}",
        f"- 流动性门控：**{gate}**（{note}）",
        f"- 耗时：{elapsed_s:.1f}s",
        f"- 生成：{_ts()}",
        "",
        "## 动作一览",
        "",
    ]
    if actions:
        for k, v in actions.items():
            lines.append(f"- {k} → **{v}**")
    else:
        lines.append("- （无信号）")
    lines.extend(["", "## 分区看板", ""])
    for section, key in (
        ("建议卖出 / 减仓", "sell"),
        ("建议加仓", "add"),
        ("持有 / 观察", "hold"),
    ):
        rows = board.get(key) or []
        lines.append(f"### {section}")
        lines.append("")
        if not rows:
            lines.append("- （无）")
        for r in rows:
            if isinstance(r, dict):
                lines.append(
                    f"- {r.get('name') or r.get('code')} `{r.get('code')}` · {r.get('action') or '—'} · 置信 {r.get('confidence') or '—'} · {r.get('reason') or ''}"
                )
            else:
                lines.append(f"- {r}")
        lines.append("")
    changes = board.get("changes") or []
    if changes:
        lines.extend(["## 相对昨变动", ""])
        for ch in changes:
            lines.append(f"- {ch}")
        lines.append("")
    errs = summary.get("errors") or []
    if errs:
        lines.extend(["## 错误", ""])
        for e in errs:
            lines.append(f"- {e}")
    return "\n".join(lines).rstrip() + "\n"


def _symbol_report_md(
    *,
    query: str,
    code: str,
    card: dict[str, Any] | None,
    summary: dict[str, Any],
    elapsed_s: float,
) -> str:
    card = card or {}
    gate = summary.get("gate") or card.get("liquidity_gate") or "数据不足"
    lines = [
        f"# 深析：{card.get('name') or code}（{code}）",
        "",
        f"> {DISCLAIMER}",
        "",
        f"- 提问：{query}",
        f"- 动作：**{card.get('action') or '—'}** · 置信 **{card.get('confidence') or '—'}**",
        f"- 流动性门控：**{gate}**（{summary.get('gate_note') or ''}）",
        f"- 耗时：{elapsed_s:.1f}s",
        f"- 生成：{_ts()}",
        "",
        "## 规则摘要",
        "",
        f"- 入场：{', '.join(card.get('entry_rules') or ['—'])}",
        f"- 出场：{', '.join(card.get('exit_rules') or ['—'])}",
        f"- 加仓：{', '.join(card.get('add_rules') or ['—'])}",
        f"- 失效：{', '.join(card.get('invalid_if') or ['—'])}",
        "",
        "## 证据",
        "",
    ]
    for ev in card.get("evidence") or []:
        if isinstance(ev, dict):
            lines.append(f"- [{ev.get('type') or 'FACT'}] {ev.get('text')} （{ev.get('source') or '—'}）")
        else:
            lines.append(f"- {ev}")
    if not card.get("evidence"):
        lines.append("- （无）")
    audit = (summary.get("audits") or {}).get(code) or {}
    if audit:
        lines.extend(
            [
                "",
                "## 审计",
                "",
                f"- 裁决：{audit.get('verdict')}",
                f"- 问题：{', '.join(audit.get('issues') or []) or '无'}",
            ]
        )
    return "\n".join(lines).rstrip() + "\n"


def _macro_report_md(*, query: str, gate: str, note: str, metrics: dict[str, Any], elapsed_s: float) -> str:
    lines = [
        "# 流动性 / 宏观门控说明",
        "",
        f"> {DISCLAIMER}",
        "",
        f"- 提问：{query}",
        f"- 门控：**{gate}**",
        f"- 说明：{note}",
        f"- 耗时：{elapsed_s:.1f}s",
        f"- 生成：{_ts()}",
        "",
        "## 指标",
        "",
    ]
    for k, v in (metrics or {}).items():
        lines.append(f"- `{k}`: {v}")
    lines.extend(
        [
            "",
            "## 语义",
            "",
            "- **红**：压制买入/加仓，不压制卖出/减仓",
            "- **黄**：边际偏紧，谨慎加仓",
            "- **绿**：近端未显示明显收紧",
            "- **数据不足**：不默认当作绿灯",
        ]
    )
    return "\n".join(lines).rstrip() + "\n"


def _assistant_blurb(summary: dict[str, Any], *, intent: str, code: str | None = None) -> str:
    gate = summary.get("gate") or "数据不足"
    note = summary.get("gate_note") or ""
    if intent == "macro_only":
        return f"流动性门控当前为「{gate}」。{note}"
    actions = summary.get("actions") or {}
    if intent == "deep_symbol" and code:
        card = (summary.get("signals") or {}).get(code) or {}
        return (
            f"{card.get('name') or code} 研究动作「{card.get('action') or '—'}」"
            f"（置信 {card.get('confidence') or '—'}）；门控「{gate}」。研究信号≠投资建议。"
        )
    sell = [k for k, v in actions.items() if v in ("卖出", "减仓")]
    add = [k for k, v in actions.items() if v in ("买入", "加仓")]
    parts = [f"门控「{gate}」"]
    if sell:
        parts.append("关注减仓/卖出：" + "、".join(sell[:4]))
    if add:
        parts.append("可观察加仓：" + "、".join(add[:4]))
    if not sell and not add:
        parts.append("本轮以持有/观察为主")
    parts.append("研究信号≠投资建议。")
    return "；".join(parts)


def run_chat(
    message: str,
    *,
    mode: str = "dry_run",
    conversation_id: str | None = None,
    verify: bool = False,
    on_step: StepCb | None = None,
) -> dict[str, Any]:
    """执行一轮对话研究，落盘报告，返回前端所需结构。"""
    t0 = time.monotonic()
    conversation_id = conversation_id or uuid.uuid4().hex[:12]
    cdir = _conv_dir(conversation_id)
    query = (message or "").strip()
    if not query:
        raise ValueError("消息为空")

    _emit(on_step, step="accept", status="running", label="接收问题")
    symbols = _extract_codes(query)
    state: dict[str, Any] = {
        "query": query,
        "mode": mode,
        "symbols": symbols,
        "signals": {},
        "audits": {},
        "errors": [],
    }
    if verify:
        state["reason"] = "求证重跑"

    _emit(on_step, step="intent_router", status="running", label="意图路由")
    routed = nodes.intent_router(state)
    state.update(routed)
    intent = state.get("intent") or "portfolio_review"
    _emit(
        on_step,
        step="intent_router",
        status="done",
        label="意图路由",
        detail=f"{intent} · {state.get('reason')}",
    )

    if intent == "out_of_scope":
        elapsed = time.monotonic() - t0
        report = (
            f"# 无法按该请求产出信号\n\n> {DISCLAIMER}\n\n"
            f"问题「{query}」命中拒答规则（无约束荐股/收益承诺等）。"
            "请改为持仓复盘或给出具体代码做深研。\n"
        )
        report_name = f"refuse-{_now().strftime('%H%M%S')}.md"
        (cdir / report_name).write_text(report, encoding="utf-8")
        _emit(on_step, step="done", status="done", label="结束", detail="out_of_scope")
        return {
            "ok": True,
            "conversation_id": conversation_id,
            "intent": intent,
            "mode": mode,
            "elapsed_s": round(elapsed, 2),
            "assistant_text": "该请求超出研究信号范围，已拒绝编造荐股。",
            "report": {
                "title": "拒答说明",
                "filename": report_name,
                "markdown": report,
            },
            "files": list_conversation_files(conversation_id),
            "summary": {"ok": True, "intent": intent, "gate": None},
            "verify": verify,
        }

    if intent == "macro_only":
        _emit(on_step, step="liquidity_gate", status="running", label="流动性门控")
        from a_share_data.liquidity import evaluate_liquidity_gate

        gate_res = evaluate_liquidity_gate()
        gate = gate_res.get("liquidity_gate") or "数据不足"
        note = gate_res.get("gate_note") or ""
        _emit(on_step, step="liquidity_gate", status="done", label="流动性门控", detail=gate)
        elapsed = time.monotonic() - t0
        report = _macro_report_md(
            query=query,
            gate=gate,
            note=note,
            metrics=gate_res.get("metrics") or {},
            elapsed_s=elapsed,
        )
        report_name = f"liquidity-{_now().strftime('%Y%m%d-%H%M%S')}.md"
        (cdir / report_name).write_text(report, encoding="utf-8")
        _write_json(cdir / "latest_summary.json", {"gate": gate, "gate_note": note, "metrics": gate_res.get("metrics")})
        _update_meta(cdir, conversation_id, {report_name: "流动性门控说明"})
        summary = {"ok": True, "intent": intent, "gate": gate, "gate_note": note, "mode": mode}
        _emit(on_step, step="done", status="done", label="生成报告")
        return {
            "ok": True,
            "conversation_id": conversation_id,
            "intent": intent,
            "mode": mode,
            "elapsed_s": round(elapsed, 2),
            "assistant_text": _assistant_blurb(summary, intent=intent),
            "report": {"title": "流动性门控说明", "filename": report_name, "markdown": report},
            "files": list_conversation_files(conversation_id),
            "summary": summary,
            "gate_payload": gate_res,
            "verify": verify,
        }

    # load portfolio for symbol context
    _emit(on_step, step="load_portfolio", status="running", label="读取持仓")
    state.update(nodes.load_portfolio(state))
    _emit(on_step, step="load_portfolio", status="done", label="读取持仓")

    if intent == "deep_symbol":
        codes = list(state.get("symbols") or [])
        if not codes:
            raise ValueError("未识别到股票代码，请在问题中写明 6 位代码")
        code = codes[0]
        from luckycat.graph import run_symbol

        _emit(on_step, step="pipeline", status="running", label=f"单票流水线 {code}")
        # progressive substeps (coarse; engine is one call)
        for step, label in (
            ("liquidity_gate", "流动性门控"),
            ("fetch_quotes", "拉取行情"),
            ("analyst_bundle", "新闻/财务/技术分析"),
            ("bull_bear_judge", "多空裁决"),
            ("trader", "交易员信号卡"),
            ("auditor", "审计"),
        ):
            _emit(on_step, step=step, status="running", label=label)
        result = run_symbol(code, query=query, mode=mode)
        for step, label in (
            ("liquidity_gate", "流动性门控"),
            ("fetch_quotes", "拉取行情"),
            ("analyst_bundle", "新闻/财务/技术分析"),
            ("bull_bear_judge", "多空裁决"),
            ("trader", "交易员信号卡"),
            ("auditor", "审计"),
        ):
            detail = ""
            if step == "liquidity_gate":
                detail = str(result.get("liquidity_gate") or "")
            _emit(on_step, step=step, status="done", label=label, detail=detail)
        summary = pipeline_summary(result)
        card = (result.get("signals") or {}).get(code)
        elapsed = time.monotonic() - t0
        report = _symbol_report_md(
            query=query, code=code, card=card, summary=summary, elapsed_s=elapsed
        )
        title = f"深析：{((card or {}).get('name') or code)}"
        report_name = f"symbol-{code.replace('.', '_')}-{_now().strftime('%H%M%S')}.md"
        if verify:
            report_name = f"verify-{report_name}"
            title = "求证 · " + title
        (cdir / report_name).write_text(report, encoding="utf-8")
        _write_json(cdir / "latest_summary.json", summary)
        if card:
            _write_json(cdir / f"signal-{code.replace('.', '_')}.json", card)
        _update_meta(cdir, conversation_id, {report_name: title})
        _emit(on_step, step="done", status="done", label="生成报告", detail=report_name)
        return {
            "ok": True,
            "conversation_id": conversation_id,
            "intent": intent,
            "mode": mode,
            "elapsed_s": round(elapsed, 2),
            "assistant_text": _assistant_blurb(summary, intent=intent, code=code),
            "report": {"title": title, "filename": report_name, "markdown": report},
            "files": list_conversation_files(conversation_id),
            "summary": summary,
            "card": card,
            "verify": verify,
        }

    # portfolio_review (default)
    from luckycat.graph import run_portfolio

    _emit(on_step, step="pipeline", status="running", label="持仓复盘流水线")
    for step, label in (
        ("liquidity_gate", "流动性门控"),
        ("fetch_quotes", "拉取行情"),
        ("per_symbol", "逐票分析师/多空/交易员/审计"),
        ("portfolio_digest", "汇总行动看板"),
    ):
        _emit(on_step, step=step, status="running", label=label)
    result = run_portfolio(query=query, mode=mode, as_of=state.get("as_of"))
    summary = pipeline_summary(result)
    for step, label in (
        ("liquidity_gate", "流动性门控"),
        ("fetch_quotes", "拉取行情"),
        ("per_symbol", "逐票分析师/多空/交易员/审计"),
        ("portfolio_digest", "汇总行动看板"),
    ):
        detail = str(summary.get("gate") or "") if step == "liquidity_gate" else ""
        _emit(on_step, step=step, status="done", label=label, detail=detail)
    elapsed = time.monotonic() - t0
    report = _portfolio_report_md(summary, query=query, elapsed_s=elapsed)
    title = f"持仓复盘 {_now().strftime('%Y-%m-%d')}"
    report_name = f"portfolio-{_now().strftime('%Y%m%d-%H%M%S')}.md"
    if verify:
        report_name = f"verify-{report_name}"
        title = "求证 · " + title
    (cdir / report_name).write_text(report, encoding="utf-8")
    _write_json(cdir / "latest_summary.json", summary)
    # also keep board markdown if pipeline wrote one
    board_path = result.get("board_path")
    extra_titles = {report_name: title}
    if board_path and Path(board_path).is_file():
        dest = cdir / "portfolio-board.md"
        dest.write_text(Path(board_path).read_text(encoding="utf-8"), encoding="utf-8")
        extra_titles[dest.name] = "行动看板原文"
    _update_meta(cdir, conversation_id, extra_titles)
    _emit(on_step, step="done", status="done", label="生成报告", detail=report_name)
    return {
        "ok": True,
        "conversation_id": conversation_id,
        "intent": intent,
        "mode": mode,
        "elapsed_s": round(elapsed, 2),
        "assistant_text": _assistant_blurb(summary, intent=intent),
        "report": {"title": title, "filename": report_name, "markdown": report},
        "files": list_conversation_files(conversation_id),
        "summary": summary,
        "verify": verify,
    }


def _update_meta(cdir: Path, conversation_id: str, file_titles: dict[str, str]) -> None:
    meta_path = cdir / "meta.json"
    meta: dict[str, Any] = {}
    if meta_path.exists():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8")) or {}
        except Exception:  # noqa: BLE001
            meta = {}
    titles = dict(meta.get("file_titles") or {})
    titles.update(file_titles)
    meta.update(
        {
            "conversation_id": conversation_id,
            "updated_at": _ts(),
            "file_titles": titles,
        }
    )
    _write_json(meta_path, meta)
