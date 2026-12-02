"""关注标的：代码归一化与分析范围合并（不触网）。"""

from __future__ import annotations

from luckycat.follow_symbols import analysis_universe_codes, infer_kind, normalize_code


def test_normalize_code_suffix() -> None:
    assert normalize_code("600519") == "600519.SH"
    assert normalize_code("000001") == "000001.SZ"
    assert normalize_code("513310.SH") == "513310.SH"


def test_infer_kind() -> None:
    assert infer_kind("513310.SH") == "etf"
    assert infer_kind("600519.SH") == "stock"


def test_analysis_universe_merges_follow(monkeypatch) -> None:  # noqa: ANN001
    from luckycat import follow_symbols as fs

    monkeypatch.setattr(fs, "follow_codes", lambda: ["600519.SH", "513310.SH"])
    portfolio = {
        "positions": [
            {"code": "002292.SZ", "name": "光启"},
            {"code": "600519.SH", "name": "茅台"},
        ]
    }
    codes = analysis_universe_codes(portfolio)
    assert codes == ["002292.SZ", "600519.SH", "513310.SH"]
