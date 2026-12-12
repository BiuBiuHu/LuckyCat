import pandas as pd

from a_share_data.bars import BENCHMARK, BarStore, merge_adjusted
from market_helpers import FakeSource, make_bars


def test_merge_adjusted_factor(days):
    raw = make_bars(days[:3], [10, 10, 5])
    hfq = make_bars(days[:3], [10, 10, 10])
    m = merge_adjusted(raw, hfq)
    assert list(m["adj_factor"]) == [1.0, 1.0, 2.0]


def test_initial_and_incremental_sync(tmp_path, days):
    full = make_bars(days[:10], list(range(10, 20)))
    src = FakeSource({"600000.SH": full})
    store = BarStore(tmp_path, src)
    assert store.sync("600000.SH", start=days[0], end=days[4]) == 5
    assert store.sync("600000.SH", end=days[4]) == 0  # 已最新
    assert store.sync("600000.SH", end=days[9]) == 5
    df = store.read("600000.SH")
    assert len(df) == 10 and df["date"].iloc[-1] == days[9]
    # 增量请求从最后一根开始（含重叠一根做校验）
    assert src.calls[-1][1] == days[4]


def test_factor_revision_triggers_full_refetch(tmp_path, days):
    v1 = make_bars(days[:5], [10] * 5)
    src = FakeSource({"600000.SH": v1})
    store = BarStore(tmp_path, src)
    store.sync("600000.SH", start=days[0], end=days[4])
    # 数据商修订了历史复权因子
    src.data["600000.SH"] = make_bars(days[:8], [10] * 8, factors=[1.1] * 8)
    store.sync("600000.SH", end=days[7])
    df = store.read("600000.SH")
    assert len(df) == 8 and (df["adj_factor"] == 1.1).all()


def test_get_as_of_hides_future(tmp_path, days):
    store = BarStore(tmp_path)
    store.write("600000.SH", make_bars(days[:10], list(range(10, 20))))
    df = store.get("600000.SH", as_of=days[4])
    assert df["date"].max() == days[4]
    df2 = store.get("600000.SH", start=days[2], end=days[8], as_of=days[5])
    assert df2["date"].min() == days[2] and df2["date"].max() == days[5]
    assert "adj_close" in df and "buy_blocked" in df


def test_limits_use_history_before_start(tmp_path, days):
    store = BarStore(tmp_path)
    store.write("600000.SH", make_bars(days[:3], [10, 11, 11]))
    df = store.get("600000.SH", start=days[1])
    assert df.loc[0, "ref_prev_close"] == 10.0  # 裁剪前已算好前收


def test_calendar_falls_back_to_benchmark_and_suspension(tmp_path, days):
    store = BarStore(tmp_path)
    store.write(BENCHMARK, make_bars(days[:6], [4000] * 6))
    # 个股第 3、4 天停牌
    stock_days = [d for i, d in enumerate(days[:6]) if i not in (2, 3)]
    store.write("600000.SH", make_bars(stock_days, [10] * 4))
    cal = store.calendar()
    assert cal.days == days[:6]
    assert store.suspended_days("600000.SH", cal, days[0], days[5]) == [days[2], days[3]]


def test_sync_calendar_persists(tmp_path, days):
    src = FakeSource({}, calendar=days[:5])
    store = BarStore(tmp_path, src)
    store.sync_calendar()
    assert BarStore(tmp_path).calendar().days == days[:5]


def test_write_roundtrip_dates_are_dates(tmp_path, days):
    store = BarStore(tmp_path)
    store.write("510300.SH", make_bars(days[:2], [4.0, 4.1]))
    df = store.read("510300.SH")
    assert not isinstance(df["date"].iloc[0], pd.Timestamp)
    assert df["date"].iloc[0] == days[0]


def test_akshare_source_maps_columns(monkeypatch, days):
    """不联网：模拟东财返回格式，检查列映射与复权因子。"""
    from a_share_data import _ak, bars

    def fake_call(names, **kw):
        if names[0] == "stock_zh_a_hist_em":
            k = 2.0 if kw["adjust"] == "hfq" else 1.0
            return pd.DataFrame({"日期": [d.isoformat() for d in days[:2]], "股票代码": ["600000"] * 2,
                                 "开盘": [10 * k, 11 * k], "收盘": [10.5 * k, 11.5 * k],
                                 "最高": [11 * k, 12 * k], "最低": [9 * k, 10 * k],
                                 "成交量": [100, 200], "成交额": [1e5, 2e5]})
        if names[0] == "index_zh_hist_em":
            raise RuntimeError("em down")
        if names[0] == "index_zh_daily_sina":
            return pd.DataFrame({"date": days[:3], "open": [1, 2, 3], "high": [1, 2, 3],
                                 "low": [1, 2, 3], "close": [1, 2, 3], "volume": [1, 1, 1]})
        raise AssertionError(names)

    monkeypatch.setattr(_ak, "ak_call", fake_call)
    src = bars.AkShareBarSource(pause_sec=0)
    df = src.fetch("600000.SH", days[0], days[1])
    assert list(df.columns) == bars.BAR_COLUMNS
    assert list(df["close"]) == [10.5, 11.5] and list(df["adj_factor"]) == [2.0, 2.0]
    idx = src.fetch(BENCHMARK, days[1], days[2])
    assert list(idx["date"]) == days[1:3] and (idx["adj_factor"] == 1.0).all()
