"""CLI：data / ledger / eval 子命令（研究与评估）。"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

from . import paths
from .signal_ledger import Signal, SignalLedger, import_signal_dir, now_iso


def _ledger() -> SignalLedger:
    return SignalLedger(paths.LEDGER_DB)


def _store(with_source: bool):
    from a_share_data.bars import AkShareBarSource, BarStore

    return BarStore(paths.market_dir(), AkShareBarSource() if with_source else None)


def _portfolio_codes() -> list[str]:
    from .portfolio_store import load_portfolio_for, primary_owner

    try:
        data = load_portfolio_for(primary_owner()) or {}
    except Exception:  # noqa: BLE001
        return []
    return [x["code"] for x in data.get("positions") or [] if x.get("code")]


def sync_codes(codes: list[str], *, start: date | None = None) -> dict[str, object]:
    from a_share_data.bars import BENCHMARK

    store = _store(True)
    report: dict[str, object] = {}
    try:
        cal = store.sync_calendar()
        report["calendar"] = f"{cal.first}..{cal.last}"
    except Exception as e:  # noqa: BLE001 — 指数日线可兜底日历
        report["calendar"] = f"失败，用沪深300交易日兜底: {e}"
    for code in [BENCHMARK, *sorted(set(codes) - {BENCHMARK})]:
        try:
            report[code] = store.sync(code, start=start)
        except Exception as e:  # noqa: BLE001
            report[code] = f"ERROR {e}"
    return report


def add_parsers(sub) -> None:
    """注册 data / ledger / eval 子命令。"""
    pd_ = sub.add_parser("data", help="日线数据：同步交易日历 / 后复权日线 / 基准")
    dsub = pd_.add_subparsers(dest="data_cmd", required=True)
    ds = dsub.add_parser("sync", help="增量同步日线（默认：持仓 + 台账里出现过的代码 + 沪深300）")
    ds.add_argument("codes", nargs="*", help="额外代码，如 600519.SH 510300.SH")
    ds.add_argument("--start", default=None, help="首次同步起始日，默认 2018-01-01")
    ds.add_argument("--no-portfolio", action="store_true")
    ds.add_argument("--no-ledger", action="store_true")
    dsub.add_parser("status", help="查看本地已有日线")

    pl = sub.add_parser("ledger", help="信号台账（只追加）")
    lsub = pl.add_subparsers(dest="ledger_cmd", required=True)
    la = lsub.add_parser("add", help="录入专家/手工信号")
    la.add_argument("code", help="如 600519.SH")
    la.add_argument("action", choices=["买入", "加仓", "持有", "观望", "减仓", "卖出"])
    la.add_argument("--source", default="expert", choices=["expert", "manual"])
    la.add_argument("--who", required=True, help="专家名字/代号，如 老王")
    la.add_argument("--confidence", default="中", choices=["低", "中", "高"])
    la.add_argument("--as-of", default=None, help="信号日，默认今天")
    la.add_argument("--strategy", default="discretionary", help="策略 id，如 均线回踩")
    la.add_argument("--strategy-version", default="1")
    la.add_argument("--price", type=float, default=None, help="专家给出时的参考价")
    la.add_argument("--name", default=None)
    la.add_argument("--note", default=None, help="专家原话 / 理由")
    la.add_argument("--recorded-at", default=None,
                    help="补录历史观点时填专家实际发出的时间（如聊天记录时间 2026-12-01T20:15+08:00）；默认现在")
    li = lsub.add_parser("import-docs", help="把 docs/signals/ 下历史卡片导入台账")
    li.add_argument("--strategy-version", default="0.1.0")
    ll = lsub.add_parser("list", help="列出台账")
    ll.add_argument("--code", default=None)
    ll.add_argument("--who", default=None)
    ll.add_argument("--since", default=None)

    pe = sub.add_parser("eval", help="评估台账信号：T+1/5/20 收益、超额、胜率、IC")
    pe.add_argument("--horizons", default="1,5,20")
    pe.add_argument("--since", default=None, help="只评估该日及以后的信号")
    pe.add_argument("--who", default=None, help="只看某个来源名")
    pe.add_argument("--sync", action="store_true", help="评估前先增量同步日线")
    pe.add_argument("--out", default=None, help="报告路径，默认 docs/evaluation/{今天}.md")
    pe.add_argument("--csv", default=None, help="另存逐条明细 CSV")


def dispatch(args: argparse.Namespace) -> int:
    if args.cmd == "data":
        if args.data_cmd == "sync":
            codes = list(args.codes)
            if not args.no_portfolio:
                codes += _portfolio_codes()
            if not args.no_ledger:
                codes += [r["code"] for r in _ledger().rows()]
            start = date.fromisoformat(args.start) if args.start else None
            report = sync_codes(codes, start=start)
            print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
            return 0 if not any(str(v).startswith("ERROR") for v in report.values()) else 2
        if args.data_cmd == "status":
            store = _store(False)
            for f in sorted(store.bars_dir.glob("*.parquet")):
                code = f.stem.replace("_", ".")
                df = store.read(code)
                print(f"{code}\t{len(df)} 根\t{df['date'].iloc[0]}..{df['date'].iloc[-1]}")
            return 0

    if args.cmd == "ledger":
        ledger = _ledger()
        if args.ledger_cmd == "add":
            sig = Signal(
                code=args.code,
                as_of=args.as_of or now_iso()[:10],
                action=args.action,
                confidence=args.confidence,
                source_type=args.source,
                source_name=args.who,
                strategy_id=args.strategy,
                strategy_version=args.strategy_version,
                mode="human",
                name=args.name,
                ref_price=args.price,
                rationale=args.note,
                payload={"note": args.note} if args.note else {},
                **({"recorded_at": args.recorded_at} if args.recorded_at else {}),
            )
            added = ledger.record(sig)
            print(json.dumps({"signal_id": sig.signal_id, "added": added,
                              "recorded_at": sig.recorded_at}, ensure_ascii=False))
            if not added:
                print("同一来源/策略/代码/日期已存在，台账只保留第一条。", file=sys.stderr)
            return 0
        if args.ledger_cmd == "import-docs":
            added, skipped = import_signal_dir(
                ledger, paths.SIGNALS, strategy_id="dry_run_heuristic",
                strategy_version=args.strategy_version,
            )
            print(json.dumps({"added": added, "skipped": skipped}, ensure_ascii=False))
            return 0
        if args.ledger_cmd == "list":
            for r in ledger.rows(code=args.code, source_name=args.who, since=args.since):
                print(f"{r['as_of']}\t{r['code']}\t{r['name'] or ''}\t{r['action']}\t{r['confidence']}"
                      f"\t{r['source_type']}:{r['source_name']}\t{r['strategy_id']}@{r['strategy_version']}")
            return 0

    if args.cmd == "eval":
        from .evaluation import evaluate_ledger, render_markdown, summarize, today_str

        horizons = [int(x) for x in args.horizons.split(",") if x.strip()]
        rows = _ledger().rows(source_name=args.who, since=args.since)
        if args.sync:
            print(json.dumps(sync_codes([r["code"] for r in rows]), ensure_ascii=False, default=str))
        results = evaluate_ledger(rows, _store(False), horizons=horizons)
        summary = summarize(results)
        out = Path(args.out) if args.out else paths.EVALUATION / f"{today_str()}.md"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(render_markdown(summary, results, as_of=today_str()), encoding="utf-8")
        if args.csv:
            results.to_csv(args.csv, index=False)
        print(f"signals={len(rows)} report={out}")
        if not summary.empty:
            cols = ["source_name", "strategy_id", "horizon", "n_evaluated", "win_rate", "avg_dir_excess", "ic"]
            print(summary[cols].to_string(index=False))
        return 0

    return 2
