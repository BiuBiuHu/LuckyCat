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


def test_api_follow_attaches_realtime_quotes(monkeypatch) -> None:  # noqa: ANN001
    """GET /api/follow 默认附带实时报价字段（mock 行情，不触网）。"""
    from fastapi.testclient import TestClient

    from backend.app import main as app_main
    from luckycat import follow_symbols as fs

    monkeypatch.setattr(fs, "sync_follow_from_portfolio", lambda: {"added": [], "skipped": []})
    monkeypatch.setattr(
        fs,
        "list_follow_symbols",
        lambda: [{"code": "600519.SH", "name": "贵州茅台", "kind": "stock", "source": "manual"}],
    )
    monkeypatch.setattr(fs, "analysis_universe_codes", lambda: ["600519.SH"])

    def fake_quotes(codes, *, timeout=8.0):  # noqa: ANN001, ARG001
        return {
            "fetched_at": "2026-12-02T19:00:00+0800",
            "provider": "tencent+sina",
            "quotes": {
                "600519.SH": {
                    "code": "600519.SH",
                    "name": "贵州茅台",
                    "last": 1500.5,
                    "chg": 12.5,
                    "chg_pct": 0.84,
                    "prev_close": 1488.0,
                    "quote_time": "2026-12-02T15:00:00+0800",
                }
            },
            "errors": {},
        }

    monkeypatch.setattr("a_share_data.realtime.fetch_realtime_quotes", fake_quotes)

    client = TestClient(app_main.app)
    resp = client.get("/api/follow?quotes=1")
    assert resp.status_code == 200
    data = resp.json()
    row = data["symbols"][0]
    assert row["last"] == 1500.5
    assert row["chg"] == 12.5
    assert row["chg_pct"] == 0.84
    assert data["quotes_meta"]["provider"] == "tencent+sina"
