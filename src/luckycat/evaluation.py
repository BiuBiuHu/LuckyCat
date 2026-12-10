"""信号评估：同一把尺子给所有来源打分。

成交与收益口径（详见 docs/upgrade-plan.md）：
- 入场：信号日之后、且开盘时间晚于录入时间的第一个交易日，按**开盘价**成交；
  停牌则顺延到复牌首日（记录 entry_delay_days）。
- 一字涨停的买入信号 / 一字跌停的卖出信号 → untradable，不计胜率。
- 第 h 个交易日收盘（入场日为第 1 日）计收益，后复权口径；h 日停牌则用最近收盘。
- 基准：沪深300 同区间（开盘→收盘）。
- 方向收益 = 方向 × 收益（卖出信号跌了算对）；持有/观望方向为 0，只参与 IC。
- 成本（扣费后收益）：买入=双边佣金+卖出印花税+双边滑点；卖出=单边佣金+印花税+单边滑点。
- IC：信号分数（方向×置信度）与收益的 Spearman 秩相关。
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Any

import pandas as pd

from a_share_data.bars import BENCHMARK, BarStore
from a_share_data.calendar import TradingCalendar, to_date

TZ = timezone(timedelta(hours=8))
DEFAULT_HORIZONS = (1, 5, 20)
MARKET_OPEN = time(9, 30)


@dataclass(frozen=True)
class CostModel:
    commission: float = 0.00025  # 单边佣金
    stamp_duty: float = 0.0005  # 卖出印花税（2023-08-28 起减半至 0.05%）
    slippage: float = 0.001  # 单边滑点

    def round_trip_long(self) -> float:
        return 2 * self.commission + self.stamp_duty + 2 * self.slippage

    def one_way_sell(self) -> float:
        return self.commission + self.stamp_duty + self.slippage


def _parse_recorded(recorded_at: str | None) -> datetime | None:
    if not recorded_at:
        return None
    dt = datetime.fromisoformat(recorded_at)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=TZ)
    return dt.astimezone(TZ)


def planned_entry_day(cal: TradingCalendar, as_of: str | date, recorded_at: str | None) -> date | None:
    """信号日之后、开盘时间晚于录入时间的第一个交易日。"""
    d = cal.next_trading_day(as_of, strict=True)
    rec = _parse_recorded(recorded_at)
    while d is not None and rec is not None and datetime.combine(d, MARKET_OPEN, TZ) <= rec:
        d = cal.next_trading_day(d, strict=True)
    return d


def _bar_index(df: pd.DataFrame) -> dict[date, dict[str, Any]]:
    return {r["date"]: r for r in df.to_dict("records")}


def evaluate_signal(
    sig: dict[str, Any],
    bars: pd.DataFrame,
    bench: pd.DataFrame,
    cal: TradingCalendar,
    *,
    horizons: Iterable[int] = DEFAULT_HORIZONS,
    costs: CostModel = CostModel(),
) -> list[dict[str, Any]]:
    """评估一条台账信号，每个持有期一行。bars/bench 需含 adj_open/adj_close/涨跌停列。"""
    direction = int(sig["direction"])
    base = {
        "signal_id": sig["signal_id"],
        "code": sig["code"],
        "name": sig.get("name"),
        "as_of": sig["as_of"],
        "action": sig["action"],
        "confidence": sig["confidence"],
        "direction": direction,
        "score": sig["score"],
        "source_type": sig["source_type"],
        "source_name": sig["source_name"],
        "strategy_id": sig["strategy_id"],
        "strategy_version": sig["strategy_version"],
    }
    hs = list(horizons)

    def rows(status: str, **extra: Any) -> list[dict[str, Any]]:
        return [{**base, "horizon": h, "status": status, **extra} for h in hs]

    planned = planned_entry_day(cal, sig["as_of"], sig.get("recorded_at"))
    if planned is None:
        return rows("pending")
    if bars.empty:
        return rows("no_data")

    stock_last = bars["date"].iloc[-1]
    after = bars[bars["date"] >= planned]
    if after.empty:
        return rows("pending")
    entry = after.iloc[0]
    entry_date: date = entry["date"]
    delay = len(cal.between(planned, entry_date)) - 1

    common = {"entry_date": entry_date.isoformat(), "entry_delay_days": delay}
    if direction > 0 and bool(entry.get("buy_blocked", False)):
        return rows("untradable", **common, note="入场日一字涨停，买不进")
    if direction < 0 and bool(entry.get("sell_blocked", False)):
        return rows("untradable", **common, note="入场日一字跌停，卖不出")

    entry_px = float(entry["adj_open"])
    bench_idx = _bar_index(bench) if not bench.empty else {}
    bench_entry = bench_idx.get(entry_date)

    out = []
    for h in hs:
        exit_day = cal.offset(entry_date, h - 1)
        if exit_day is None or exit_day > stock_last:
            out.append({**base, "horizon": h, "status": "pending", **common})
            continue
        upto = bars[bars["date"] <= exit_day].iloc[-1]
        ret = float(upto["adj_close"]) / entry_px - 1
        bench_ret = None
        b_exit = bench_idx.get(exit_day)
        if bench_entry is not None and b_exit is not None:
            bench_ret = float(b_exit["adj_close"]) / float(bench_entry["adj_open"]) - 1
        excess = ret - bench_ret if bench_ret is not None else None
        dir_ret = direction * ret
        if direction > 0:
            net = ret - costs.round_trip_long()
        elif direction < 0:
            net = dir_ret - costs.one_way_sell()
        else:
            net = None
        out.append({
            **base,
            "horizon": h,
            "status": "ok",
            **common,
            "exit_date": exit_day.isoformat(),
            "ret": ret,
            "bench_ret": bench_ret,
            "excess": excess,
            "dir_ret": dir_ret,
            "dir_excess": direction * excess if excess is not None else None,
            "net_ret": net,
            "win": (dir_ret > 0) if direction != 0 else None,
        })
    return out


def evaluate_ledger(
    signals: list[dict[str, Any]],
    store: BarStore,
    *,
    horizons: Iterable[int] = DEFAULT_HORIZONS,
    costs: CostModel = CostModel(),
    benchmark: str = BENCHMARK,
) -> pd.DataFrame:
    cal = store.calendar()
    bench = store.get(benchmark, with_limits=False)
    cache: dict[str, pd.DataFrame] = {}
    rows: list[dict[str, Any]] = []
    for sig in signals:
        code = sig["code"]
        if code not in cache:
            cache[code] = store.get(code, name=sig.get("name"))
        rows.extend(evaluate_signal(sig, cache[code], bench, cal, horizons=horizons, costs=costs))
    return pd.DataFrame(rows)


def spearman(x: pd.Series, y: pd.Series) -> float | None:
    df = pd.DataFrame({"x": x, "y": y}).dropna()
    if len(df) < 5 or df["x"].nunique() < 2 or df["y"].nunique() < 2:
        return None
    return float(df["x"].rank().corr(df["y"].rank()))


GROUP_KEYS = ["source_type", "source_name", "strategy_id", "strategy_version"]


def summarize(results: pd.DataFrame, by: list[str] | None = None) -> pd.DataFrame:
    """按来源/策略 × 持有期汇总。"""
    by = by or GROUP_KEYS
    if results.empty:
        return pd.DataFrame()
    out = []
    for key, g in results.groupby(by + ["horizon"], dropna=False, sort=True):
        ok = g[g["status"] == "ok"]
        directional = ok[ok["direction"] != 0]
        row = dict(zip(by + ["horizon"], key))

        def mean(col: str, frame: pd.DataFrame = directional) -> float | None:
            if col not in frame or frame[col].dropna().empty:
                return None
            return float(frame[col].dropna().mean())

        row.update({
            "n_signals": int(len(g)),
            "n_evaluated": int(len(ok)),
            "n_pending": int((g["status"] == "pending").sum()),
            "n_untradable": int((g["status"] == "untradable").sum()),
            "n_directional": int(len(directional)),
            "win_rate": float(directional["win"].astype(bool).mean()) if len(directional) else None,
            "avg_dir_ret": mean("dir_ret"),
            "avg_dir_excess": mean("dir_excess"),
            "avg_net_ret": mean("net_ret"),
            "ic": spearman(ok["score"], ok["ret"]) if "ret" in ok else None,
        })
        out.append(row)
    return pd.DataFrame(out)


def _pct(x: Any) -> str:
    return "—" if x is None or pd.isna(x) else f"{x * 100:.2f}%"


def _num(x: Any) -> str:
    return "—" if x is None or pd.isna(x) else f"{x:.3f}"


def render_markdown(summary: pd.DataFrame, results: pd.DataFrame, *, as_of: str) -> str:
    lines = [
        f"# 信号评估报告 · {as_of}",
        "",
        "> 口径：信号日后首个可成交交易日开盘入场，第 h 个交易日收盘计价，后复权；基准沪深300；"
        "扣费=佣金 0.025%/边 + 印花税 0.05%（卖）+ 滑点 0.1%/边。研究用途，非投资建议。",
        "",
    ]
    if summary.empty:
        lines.append("台账为空，或尚无可评估信号。")
        return "\n".join(lines) + "\n"

    lines += [
        "## 成绩单（按来源 / 策略）",
        "",
        "| 来源 | 名称 | 策略@版本 | 持有期 | 信号 | 已评估 | 待观察 | 无法成交 | 胜率 | 平均方向收益 | 平均超额 | 扣费后 | IC |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in summary.to_dict("records"):
        lines.append(
            f"| {r['source_type']} | {r['source_name']} | {r['strategy_id']}@{r['strategy_version']} "
            f"| T+{r['horizon']} | {r['n_signals']} | {r['n_evaluated']} | {r['n_pending']} "
            f"| {r['n_untradable']} | {_pct(r['win_rate'])} | {_pct(r['avg_dir_ret'])} "
            f"| {_pct(r['avg_dir_excess'])} | {_pct(r['avg_net_ret'])} | {_num(r['ic'])} |"
        )
    lines += [
        "",
        "> 样本少于 30 条时胜率和 IC 波动很大，仅供参考。",
        "",
        "## 明细（已评估）",
        "",
        "| 信号日 | 代码 | 名称 | 来源 | 动作 | 置信 | 持有期 | 入场 | 离场 | 收益 | 基准 | 超额 |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    ok = results[results["status"] == "ok"] if not results.empty else results
    for r in ok.sort_values(["as_of", "code", "horizon"]).to_dict("records"):
        lines.append(
            f"| {r['as_of']} | {r['code']} | {r.get('name') or ''} | {r['source_name']} "
            f"| {r['action']} | {r['confidence']} | T+{r['horizon']} | {r['entry_date']} "
            f"| {r['exit_date']} | {_pct(r['ret'])} | {_pct(r['bench_ret'])} | {_pct(r['excess'])} |"
        )
    other = results[results["status"] != "ok"] if not results.empty else results
    if not other.empty:
        lines += ["", "## 未评估", "", "| 信号日 | 代码 | 来源 | 持有期 | 状态 | 备注 |", "|---|---|---|---|---|---|"]
        for r in other.sort_values(["as_of", "code", "horizon"]).to_dict("records"):
            note = r.get("note")
            note = "" if note is None or (isinstance(note, float) and pd.isna(note)) else note
            lines.append(
                f"| {r['as_of']} | {r['code']} | {r['source_name']} | T+{r['horizon']} "
                f"| {r['status']} | {note} |"
            )
    return "\n".join(lines) + "\n"


def today_str() -> str:
    return datetime.now(TZ).date().isoformat()


__all__ = [
    "CostModel",
    "evaluate_signal",
    "evaluate_ledger",
    "planned_entry_day",
    "render_markdown",
    "spearman",
    "summarize",
    "to_date",
]
