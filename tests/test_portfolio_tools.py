"""持仓工具：校验、预览确认、备份撤销。"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest
import yaml


def test_primary_owner_uses_global_portfolio(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from luckycat import paths
    from luckycat import portfolio_store as ps

    monkeypatch.setattr(paths, "CONFIGS", tmp_path)
    monkeypatch.setattr(paths, "PORTFOLIO", tmp_path / "portfolio.yaml")
    monkeypatch.setattr(paths, "PORTFOLIO_EXAMPLE", tmp_path / "portfolio.example.yaml")
    monkeypatch.setattr(paths, "INTERNAL", tmp_path / "internal")
    monkeypatch.setenv("LUCKYCAT_AUTH_USER", "admin")
    (tmp_path / "portfolio.example.yaml").write_text(
        "as_of: '2026-01-01'\npositions: []\n", encoding="utf-8"
    )
    assert ps.portfolio_path("admin") == tmp_path / "portfolio.yaml"
    other = ps.portfolio_path("bob")
    assert "portfolios" in str(other)
    assert other.name == "portfolio.yaml"


def test_update_replace_needs_confirmation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from luckycat import paths
    from luckycat import portfolio_store as ps
    from luckycat.portfolio_tools import tool_update_portfolio

    monkeypatch.setattr(paths, "CONFIGS", tmp_path)
    monkeypatch.setattr(paths, "PORTFOLIO", tmp_path / "portfolio.yaml")
    monkeypatch.setattr(paths, "PORTFOLIO_EXAMPLE", tmp_path / "portfolio.example.yaml")
    monkeypatch.setattr(paths, "INTERNAL", tmp_path / "internal")
    monkeypatch.setenv("LUCKYCAT_AUTH_USER", "admin")
    paths.PORTFOLIO.write_text(
        yaml.safe_dump(
            {
                "as_of": "2026-01-01",
                "positions": [
                    {"code": "600519.SH", "name": "贵州茅台", "shares": 100, "cost": 1600}
                ],
            },
            allow_unicode=True,
        ),
        encoding="utf-8",
    )
    out = tool_update_portfolio(
        owner="admin",
        action="replace",
        positions=[
            {"code": "300750.SZ", "name": "宁德时代", "shares": 200, "cost": 180},
        ],
        confirmed=False,
    )
    assert out["needs_confirmation"] is True
    assert out["ok"] is False
    # 未写入
    data = yaml.safe_load(paths.PORTFOLIO.read_text(encoding="utf-8"))
    assert data["positions"][0]["code"] == "600519.SH"

    out2 = tool_update_portfolio(
        owner="admin",
        action="replace",
        positions=[
            {"code": "300750.SZ", "name": "宁德时代", "shares": 200, "cost": 180},
        ],
        confirmed=True,
    )
    assert out2["ok"] is True
    data2 = yaml.safe_load(paths.PORTFOLIO.read_text(encoding="utf-8"))
    assert data2["positions"][0]["code"] == "300750.SZ"
    assert ps.list_backups("admin")


def test_undo_portfolio(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from luckycat import paths
    from luckycat.portfolio_tools import tool_undo_portfolio, tool_update_portfolio

    monkeypatch.setattr(paths, "CONFIGS", tmp_path)
    monkeypatch.setattr(paths, "PORTFOLIO", tmp_path / "portfolio.yaml")
    monkeypatch.setattr(paths, "PORTFOLIO_EXAMPLE", tmp_path / "portfolio.example.yaml")
    monkeypatch.setattr(paths, "INTERNAL", tmp_path / "internal")
    monkeypatch.setenv("LUCKYCAT_AUTH_USER", "admin")
    paths.PORTFOLIO.write_text(
        yaml.safe_dump(
            {
                "as_of": "2026-01-01",
                "positions": [
                    {"code": "600519.SH", "name": "贵州茅台", "shares": 100, "cost": 1600}
                ],
            },
            allow_unicode=True,
        ),
        encoding="utf-8",
    )
    tool_update_portfolio(
        owner="admin",
        action="upsert",
        positions=[{"code": "600519.SH", "name": "贵州茅台", "shares": 150, "cost": 1600}],
        confirmed=True,
    )
    out = tool_undo_portfolio(owner="admin")
    assert out["ok"] is True
    data = yaml.safe_load(paths.PORTFOLIO.read_text(encoding="utf-8"))
    assert data["positions"][0]["shares"] == 100


def test_guest_blocked() -> None:
    from luckycat.portfolio_tools import tool_update_portfolio

    out = tool_update_portfolio(owner="guest", action="set_cash", cash_cny=1)
    assert out["ok"] is False


def test_weixin_aes_key_hex() -> None:
    from luckycat.weixin_media import parse_aes_key

    key = parse_aes_key(aeskey_hex="00112233445566778899aabbccddeeff")
    assert len(key) == 16


def test_image_recognize_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    from luckycat.portfolio_tools import tool_image_recognize

    out = tool_image_recognize(session_id="x", call_count=3)
    assert out["ok"] is False
    assert "上限" in out["error"]
