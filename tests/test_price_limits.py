from datetime import date

from a_share_data.limits import annotate_limits, instrument_kind, limit_pct, limit_prices
from market_helpers import make_bars


def test_limit_pct_by_board():
    d = date(2026, 12, 10)
    assert limit_pct("600519.SH", d) == 0.10
    assert limit_pct("000001.SZ", d) == 0.10
    assert limit_pct("600001.SH", d, name="*ST某某") == 0.05
    assert limit_pct("300750.SZ", d) == 0.20
    assert limit_pct("300750.SZ", date(2020, 8, 21)) == 0.10
    assert limit_pct("688981.SH", d) == 0.20
    assert limit_pct("830799.BJ", d) == 0.30
    assert limit_pct("510300.SH", d) == 0.10
    assert limit_pct("000300.SH", d) is None


def test_instrument_kind():
    assert instrument_kind("000300.SH") == "index"
    assert instrument_kind("510300.SH") == "etf"
    assert instrument_kind("159915.SZ") == "etf"
    assert instrument_kind("600519.SH") == "stock"


def test_limit_price_rounding_half_up():
    # 10.05 * 1.1 = 11.055 → 11.06（四舍五入，不是银行家舍入）
    assert limit_prices(10.05, 0.10) == (11.06, 9.05)


def test_one_word_limit_up_blocks_buy(days):
    d = days[:3]
    # 第 2 天一字涨停：开高低收都在 11.00
    bars = make_bars(d, [10.0, 11.0, 11.5], opens=[10.0, 11.0, 11.2],
                     highs=[10.2, 11.0, 12.0], lows=[9.8, 11.0, 11.0])
    out = annotate_limits(bars, "600000.SH")
    assert out.loc[1, "limit_up"] == 11.0
    assert bool(out.loc[1, "is_limit_up"]) and bool(out.loc[1, "buy_blocked"])
    assert not bool(out.loc[2, "buy_blocked"])
    assert not bool(out.loc[0, "is_limit_up"])  # 第一根无前收


def test_one_word_limit_down_blocks_sell(days):
    bars = make_bars(days[:2], [10.0, 9.0], opens=[10.0, 9.0], highs=[10.0, 9.0], lows=[10.0, 9.0])
    out = annotate_limits(bars, "600000.SH")
    assert bool(out.loc[1, "sell_blocked"]) and bool(out.loc[1, "is_limit_down"])


def test_ex_rights_reference_price(days):
    # 10 送 10：前收 20，除权日价格腰斩、后复权因子翻倍 → 参考前收 10，涨停 11
    bars = make_bars(days[:2], [20.0, 11.0], opens=[20.0, 10.5], factors=[1.0, 2.0])
    out = annotate_limits(bars, "600000.SH")
    assert out.loc[1, "ref_prev_close"] == 10.0
    assert out.loc[1, "limit_up"] == 11.0
    assert bool(out.loc[1, "is_limit_up"])
