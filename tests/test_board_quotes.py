"""GET /api/board 附带 realtime 行情（mock，不触网）。"""

from __future__ import annotations

from fastapi.testclient import TestClient


def test_api_board_attaches_realtime_quotes(monkeypatch) -> None:  # noqa: ANN001
    from backend.app import main as app_main

    sample = {
        "as_of": "2026-12-02",
        "liquidity_gate": "黄",
        "disclaimer": "研究信号",
        "sell": [
            {
                "code": "300750.SZ",
                "name": "宁德时代",
                "action": "减仓",
                "confidence": "中",
                "pnl_pct": -5.0,
                "reason": "测试",
                "trigger": "止损",
            }
        ],
        "add": [],
        "hold": [
            {
                "code": "600519.SH",
                "name": "贵州茅台",
                "action": "持有",
                "confidence": "中",
                "pnl_pct": 1.0,
                "reason": "测试",
                "trigger": "—",
            }
        ],
        "counts": {"sell": 1, "add": 0, "hold": 1, "signals": 2},
    }
    monkeypatch.setattr(app_main, "action_board_snapshot", lambda: dict(sample))

    def fake_quotes(codes, *, timeout=8.0):  # noqa: ANN001, ARG001
        assert "300750.SZ" in codes
        assert "600519.SH" in codes
        return {
            "fetched_at": "2026-12-02T19:00:00+0800",
            "provider": "tencent+sina",
            "quotes": {
                "300750.SZ": {
                    "code": "300750.SZ",
                    "name": "宁德时代",
                    "last": 212.8,
                    "chg": -7.2,
                    "chg_pct": -3.27,
                    "prev_close": 220.0,
                    "quote_time": "2026-12-02T15:00:00+0800",
                },
                "600519.SH": {
                    "code": "600519.SH",
                    "name": "贵州茅台",
                    "last": 1500.0,
                    "chg": 10.0,
                    "chg_pct": 0.67,
                    "prev_close": 1490.0,
                    "quote_time": "2026-12-02T15:00:00+0800",
                },
            },
            "errors": {},
        }

    monkeypatch.setattr("a_share_data.realtime.fetch_realtime_quotes", fake_quotes)

    client = TestClient(app_main.app)
    resp = client.get("/api/board?quotes=1")
    assert resp.status_code == 200
    data = resp.json()
    sell = data["sell"][0]
    assert sell["last"] == 212.8
    assert sell["chg"] == -7.2
    assert sell["chg_pct"] == -3.27
    hold = data["hold"][0]
    assert hold["last"] == 1500.0
    assert data["quotes_meta"]["provider"] == "tencent+sina"


def test_api_board_quotes_off_skips_fetch(monkeypatch) -> None:  # noqa: ANN001
    from backend.app import main as app_main

    monkeypatch.setattr(
        app_main,
        "action_board_snapshot",
        lambda: {
            "as_of": "2026-12-02",
            "sell": [{"code": "600519.SH", "name": "贵州茅台", "action": "持有"}],
            "add": [],
            "hold": [],
            "counts": {"sell": 1, "add": 0, "hold": 0, "signals": 1},
        },
    )

    def boom(*_a, **_k):  # noqa: ANN001
        raise AssertionError("quotes=0 不应拉行情")

    monkeypatch.setattr("a_share_data.realtime.fetch_realtime_quotes", boom)

    client = TestClient(app_main.app)
    resp = client.get("/api/board?quotes=0")
    assert resp.status_code == 200
    assert "quotes_meta" not in resp.json()
