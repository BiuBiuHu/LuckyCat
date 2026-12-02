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


def test_sync_follow_from_portfolio_skips_existing(tmp_path, monkeypatch) -> None:  # noqa: ANN001
    from luckycat import follow_symbols as fs
    from luckycat.db import safe as db_safe

    store = tmp_path / "follow_symbols.json"
    monkeypatch.setattr(fs, "STORE", store)
    monkeypatch.setattr(db_safe, "db_write", lambda fn: False)
    monkeypatch.setattr(db_safe, "db_read", lambda fn, default=None: default)

    fs.add_follow_symbol("600519.SH", name="茅台手动")
    assert fs.list_follow_symbols()[0]["source"] == "manual"

    out = fs.sync_follow_from_portfolio(
        {
            "positions": [
                {"code": "600519.SH", "name": "茅台"},
                {"code": "300750.SZ", "name": "宁德时代"},
            ]
        }
    )
    assert "300750.SZ" in out["added"]
    assert "600519.SH" in out["skipped"]
    rows = {r["code"]: r for r in fs.list_follow_symbols()}
    assert rows["600519.SH"]["source"] == "manual"
    assert rows["600519.SH"]["name"] == "茅台手动"
    assert rows["300750.SZ"]["source"] == "holdings"
