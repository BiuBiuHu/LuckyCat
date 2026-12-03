"""持仓大盘 realtime 行情附着（mock，不触网）。"""

from __future__ import annotations


def test_attach_dashboard_realtime_quotes_unit(monkeypatch) -> None:  # noqa: ANN001
    from luckycat.board_view import attach_dashboard_realtime_quotes

    def fake_quotes(codes, *, timeout=8.0):  # noqa: ANN001, ARG001
        assert "600519.SH" in codes
        return {
            "fetched_at": "2026-12-03T10:31:00+0800",
            "provider": "tencent+sina",
            "quotes": {
                "600519.SH": {
                    "last": 1500.0,
                    "chg": 10.0,
                    "chg_pct": 0.67,
                    "prev_close": 1490.0,
                    "quote_time": "2026-12-03T10:31:00+0800",
                    "source": "qt.gtimg.cn",
                    "name": "贵州茅台",
                }
            },
            "errors": {},
        }

    monkeypatch.setattr("a_share_data.realtime.fetch_realtime_quotes", fake_quotes)
    dash = {
        "cash_cny": 1000.0,
        "cash_filled": True,
        "rows": [
            {
                "code": "600519.SH",
                "name": "贵州茅台",
                "shares": 10,
                "cost": 1400.0,
                "last": 1450.0,
            }
        ],
    }
    attach_dashboard_realtime_quotes(dash)
    row = dash["rows"][0]
    assert row["last"] == 1500.0
    assert row["chg"] == 10.0
    assert row["chg_pct"] == 0.67
    assert row["market_value"] == 15000.0
    assert row["day_pnl"] == 100.0
    assert dash["totals"]["market_value"] == 15000.0
    assert dash["totals"]["total_assets"] == 16000.0
    assert abs(row["weight_pct"] - 93.75) < 0.01
    assert dash["quotes_meta"]["provider"] == "tencent+sina"


def test_api_dashboard_quotes_query(monkeypatch) -> None:  # noqa: ANN001
    from fastapi.testclient import TestClient

    from backend.app import main as app_main

    calls: list[bool] = []

    def fake_snap(*, quotes=True):  # noqa: ANN001
        calls.append(quotes)
        return {
            "as_of": "2026-12-03",
            "rows": [],
            "quotes_meta": {
                "fetched_at": "2026-12-03T10:00:00+0800" if quotes else None,
                "provider": "tencent+sina" if quotes else None,
                "errors": {},
            },
        }

    monkeypatch.setattr(app_main, "holdings_dashboard_snapshot", fake_snap)
    monkeypatch.setattr(
        "luckycat.follow_symbols.sync_follow_from_portfolio",
        lambda: {"added": [], "skipped": []},
    )

    client = TestClient(app_main.app)
    assert client.get("/api/dashboard?quotes=1").status_code == 200
    assert client.get("/api/dashboard?quotes=0").status_code == 200
    assert calls == [True, False]


def test_refresh_portfolio_quotes_prefers_realtime(monkeypatch) -> None:  # noqa: ANN001
    from a_share_data import quotes as qmod

    def fake_rt(codes, *, timeout=8.0):  # noqa: ANN001, ARG001
        return {
            "fetched_at": "2026-12-03T10:32:00+0800",
            "provider": "tencent+sina",
            "quotes": {
                "002625.SZ": {
                    "last": 19.5,
                    "chg": 0.1,
                    "chg_pct": 0.52,
                    "prev_close": 19.4,
                    "source": "qt.gtimg.cn",
                }
            },
            "errors": {},
        }

    def boom_ak(_codes):  # noqa: ANN001
        raise AssertionError("realtime 已覆盖时不应再拉 AkShare")

    monkeypatch.setattr("a_share_data.realtime.fetch_realtime_quotes", fake_rt)
    monkeypatch.setattr(qmod, "fetch_quotes_for_codes", boom_ak)

    portfolio = {
        "positions": [
            {"code": "002625.SZ", "name": "光启技术", "shares": 100, "cost": 19.0}
        ]
    }
    updated, payload = qmod.refresh_portfolio_quotes(portfolio)
    assert payload["provider"] == "tencent+sina"
    assert updated["positions"][0]["last"] == 19.5
    assert updated["positions"][0]["market_value"] == 1950.0
    assert updated["quote_provider"] == "tencent+sina"
