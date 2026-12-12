from datetime import date

import pytest

from a_share_data.bars import BENCHMARK, BarStore
from luckycat.evaluation import (
    CostModel,
    evaluate_ledger,
    planned_entry_day,
    render_markdown,
    spearman,
    summarize,
)
from luckycat.signal_ledger import Signal, SignalLedger
from market_helpers import make_bars


def _sig(led, code, as_of, action, *, conf="中", who="老王", recorded_at=None, name=None):
    kw = {"recorded_at": recorded_at} if recorded_at else {}
    s = Signal(code=code, as_of=as_of, action=action, confidence=conf, source_type="expert",
               source_name=who, name=name, **kw)
    led.record(s)
    return s


@pytest.fixture
def env(tmp_path, days):
    store = BarStore(tmp_path / "market")
    # 基准每天 +0.1%（开=收，方便手算）
    bench = [4000 * (1.001 ** i) for i in range(30)]
    store.write(BENCHMARK, make_bars(days[:30], bench))
    led = SignalLedger(tmp_path / "s.sqlite")
    return store, led, days


def test_planned_entry_respects_recording_time(env):
    store, _, days = env
    cal = store.calendar()
    d0 = days[0].isoformat()
    # 收盘后录入 → 次日
    assert planned_entry_day(cal, d0, f"{d0}T15:30:00+08:00") == days[1]
    # 次日开盘前录入 → 仍是次日
    assert planned_entry_day(cal, d0, f"{days[1].isoformat()}T09:00:00+08:00") == days[1]
    # 次日盘中才补录 → 再下一天
    assert planned_entry_day(cal, d0, f"{days[1].isoformat()}T10:00:00+08:00") == days[2]


def test_buy_signal_returns_and_excess(env):
    store, led, days = env
    closes = [10 + 0.1 * i for i in range(30)]
    opens = [c - 0.05 for c in closes]
    store.write("600000.SH", make_bars(days[:30], closes, opens=opens))
    _sig(led, "600000.SH", days[0].isoformat(), "买入", recorded_at=f"{days[0]}T20:00:00+08:00")

    res = evaluate_ledger(led.rows(), store, horizons=[1, 5])
    r1 = res[res["horizon"] == 1].iloc[0]
    r5 = res[res["horizon"] == 5].iloc[0]
    assert r1["status"] == "ok" and r1["entry_date"] == days[1].isoformat()
    assert r1["exit_date"] == days[1].isoformat()
    assert r1["ret"] == pytest.approx(closes[1] / opens[1] - 1)
    assert r5["exit_date"] == days[5].isoformat()
    assert r5["ret"] == pytest.approx(closes[5] / opens[1] - 1)
    bench_ret = 1.001 ** 5 / 1.001 ** 1 - 1
    assert r5["bench_ret"] == pytest.approx(bench_ret)
    assert r5["excess"] == pytest.approx(r5["ret"] - bench_ret)
    assert r5["net_ret"] == pytest.approx(r5["ret"] - CostModel().round_trip_long())
    assert bool(r5["win"])


def test_adjusted_returns_across_ex_rights(env):
    store, led, days = env
    # 第 3 天 10 送 10：价格腰斩、因子翻倍，真实收益为 0
    store.write("600000.SH", make_bars(days[:6], [10, 10, 5, 5, 5, 5], factors=[1, 1, 2, 2, 2, 2]))
    _sig(led, "600000.SH", days[0].isoformat(), "买入", recorded_at=f"{days[0]}T20:00:00+08:00")
    r = evaluate_ledger(led.rows(), store, horizons=[3]).iloc[0]
    assert r["ret"] == pytest.approx(0.0)


def test_sell_signal_direction(env):
    store, led, days = env
    store.write("600000.SH", make_bars(days[:10], [10 - 0.2 * i for i in range(10)]))
    _sig(led, "600000.SH", days[0].isoformat(), "卖出", recorded_at=f"{days[0]}T20:00:00+08:00")
    r = evaluate_ledger(led.rows(), store, horizons=[5]).iloc[0]
    assert r["ret"] < 0 and r["dir_ret"] > 0 and bool(r["win"])
    assert r["net_ret"] == pytest.approx(r["dir_ret"] - CostModel().one_way_sell())


def test_untradable_limit_up_and_suspension_delay(env):
    store, led, days = env
    # 第 1 天一字涨停 → 买入无法成交
    store.write("600001.SH", make_bars(days[:5], [10, 11, 11, 11, 11],
                                       opens=[10, 11, 11, 11, 11], highs=[10, 11, 11.5, 11.5, 11.5],
                                       lows=[10, 11, 10.8, 10.8, 10.8]))
    # 第 1、2 天停牌 → 顺延到第 3 天
    stock_days = [d for i, d in enumerate(days[:10]) if i not in (1, 2)]
    store.write("600002.SH", make_bars(stock_days, [10] * len(stock_days)))
    rec = f"{days[0]}T20:00:00+08:00"
    _sig(led, "600001.SH", days[0].isoformat(), "买入", recorded_at=rec)
    _sig(led, "600002.SH", days[0].isoformat(), "买入", recorded_at=rec)
    res = evaluate_ledger(led.rows(), store, horizons=[1])
    a = res[res["code"] == "600001.SH"].iloc[0]
    b = res[res["code"] == "600002.SH"].iloc[0]
    assert a["status"] == "untradable"
    assert b["status"] == "ok" and b["entry_date"] == days[3].isoformat() and b["entry_delay_days"] == 2


def test_pending_and_no_data(env):
    store, led, days = env
    store.write("600000.SH", make_bars(days[:30], [10] * 30))
    _sig(led, "600000.SH", days[25].isoformat(), "买入", recorded_at=f"{days[25]}T20:00:00+08:00")
    _sig(led, "600999.SH", days[0].isoformat(), "买入", recorded_at=f"{days[0]}T20:00:00+08:00")
    res = evaluate_ledger(led.rows(), store, horizons=[1, 20])
    got = {(r["code"], r["horizon"]): r["status"] for r in res.to_dict("records")}
    assert got[("600000.SH", 1)] == "ok"
    assert got[("600000.SH", 20)] == "pending"
    assert got[("600999.SH", 1)] == "no_data"


def test_summary_win_rate_and_ic(env):
    store, led, days = env
    rec = f"{days[0]}T20:00:00+08:00"
    # 5 只票：分数越高涨得越多 → IC = 1
    plan = [("600010.SH", "卖出", "高", -0.03), ("600011.SH", "减仓", "低", -0.01),
            ("600012.SH", "持有", "中", 0.0), ("600013.SH", "买入", "低", 0.01),
            ("600014.SH", "买入", "高", 0.03)]
    for code, action, conf, step in plan:
        store.write(code, make_bars(days[:10], [10 * (1 + step) ** i for i in range(10)]))
        _sig(led, code, days[0].isoformat(), action, conf=conf, recorded_at=rec)
    res = evaluate_ledger(led.rows(), store, horizons=[5])
    s = summarize(res).iloc[0]
    assert s["n_signals"] == 5 and s["n_evaluated"] == 5 and s["n_directional"] == 4
    assert s["win_rate"] == pytest.approx(1.0)
    assert s["ic"] == pytest.approx(1.0)
    md = render_markdown(summarize(res), res, as_of="2026-12-10")
    assert "成绩单" in md and "600014.SH" in md and "100.00%" in md


def test_spearman_needs_enough_samples():
    import pandas as pd

    assert spearman(pd.Series([1, 2]), pd.Series([1, 2])) is None
    assert spearman(pd.Series([1, 2, 3, 4, 5]), pd.Series([5, 4, 3, 2, 1])) == pytest.approx(-1.0)


def test_empty_report():
    import pandas as pd

    assert "台账为空" in render_markdown(pd.DataFrame(), pd.DataFrame(), as_of="2026-12-10")
