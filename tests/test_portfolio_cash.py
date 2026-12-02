"""纸面现金写入与总资产分母（仓位占比）。"""

from __future__ import annotations

import yaml
from fastapi.testclient import TestClient


def test_summarize_includes_cash_in_weight(tmp_path, monkeypatch) -> None:  # noqa: ANN001
    from luckycat import paths
    from luckycat import portfolio_view as pv

    port = tmp_path / "portfolio.yaml"
    port.write_text(
        yaml.safe_dump(
            {
                "cash_cny": 100000,
                "positions": [
                    {
                        "code": "600519.SH",
                        "name": "贵州茅台",
                        "shares": 100,
                        "cost": 1000.0,
                        "last": 1000.0,
                        "market_value": 100000.0,
                    }
                ],
            },
            allow_unicode=True,
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(paths, "PORTFOLIO", port)
    monkeypatch.setattr(pv, "PORTFOLIO", port)

    snap = pv.snapshot(port)
    assert snap["cash_filled"] is True
    assert snap["totals"]["total_assets"] == 200000.0
    assert snap["positions"][0]["weight_pct"] == 50.0


def test_summarize_null_cash_treated_as_zero(tmp_path, monkeypatch) -> None:  # noqa: ANN001
    from luckycat import paths
    from luckycat import portfolio_view as pv

    port = tmp_path / "portfolio.yaml"
    port.write_text(
        yaml.safe_dump(
            {
                "cash_cny": None,
                "positions": [
                    {
                        "code": "600519.SH",
                        "shares": 100,
                        "cost": 1000.0,
                        "last": 1000.0,
                        "market_value": 100000.0,
                    }
                ],
            },
            allow_unicode=True,
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(paths, "PORTFOLIO", port)
    monkeypatch.setattr(pv, "PORTFOLIO", port)
    snap = pv.snapshot(port)
    assert snap["cash_filled"] is False
    assert snap["totals"]["cash_effective"] == 0.0
    assert snap["positions"][0]["weight_pct"] == 100.0


def test_update_cash_and_api(tmp_path, monkeypatch) -> None:  # noqa: ANN001
    from backend.app import main as app_main
    from luckycat import paths
    from luckycat import portfolio_view as pv

    port = tmp_path / "portfolio.yaml"
    port.write_text(
        yaml.safe_dump({"cash_cny": None, "positions": []}, allow_unicode=True),
        encoding="utf-8",
    )
    monkeypatch.setattr(paths, "PORTFOLIO", port)
    monkeypatch.setattr(pv, "PORTFOLIO", port)
    monkeypatch.setattr(paths, "PORTFOLIO_EXAMPLE", port)
    monkeypatch.setattr(pv, "PORTFOLIO_EXAMPLE", port)

    snap = pv.update_cash_cny(12345.678)
    assert snap["cash_cny"] == 12345.68
    assert snap["cash_filled"] is True

    cleared = pv.update_cash_cny(None, clear=True)
    assert cleared["cash_cny"] is None
    assert cleared["cash_filled"] is False

    client = TestClient(app_main.app)
    resp = client.patch("/api/portfolio/cash", json={"cash_cny": 5000})
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["cash_cny"] == 5000.0

    bad = client.patch("/api/portfolio/cash", json={"cash_cny": -1})
    assert bad.status_code == 422
