"""持仓工具：校验、预览确认、备份撤销。"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest
import yaml


def test_primary_owner_uses_global_portfolio(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from luckycat import paths, tenant
    from luckycat import portfolio_store as ps

    monkeypatch.setattr(paths, "CONFIGS", tmp_path)
    monkeypatch.setattr(paths, "PORTFOLIO", tmp_path / "portfolio.yaml")
    monkeypatch.setattr(paths, "PORTFOLIO_EXAMPLE", tmp_path / "portfolio.example.yaml")
    monkeypatch.setattr(paths, "INTERNAL", tmp_path / "internal")
    monkeypatch.setenv("LUCKYCAT_TENANTS_DIR", str(tmp_path / "tenants"))
    monkeypatch.setenv("LUCKYCAT_AUTH_USER", "admin")
    (tmp_path / "portfolio.example.yaml").write_text(
        "as_of: '2026-01-01'\npositions: []\n", encoding="utf-8"
    )
    assert ps.portfolio_path("admin") == tmp_path / "portfolio.yaml"
    # 非租户字符串（如 bob）映射到站长全局仓，不再写 internal/portfolios/
    assert ps.portfolio_path("bob") == tmp_path / "portfolio.yaml"
    assert ps.resolve_tenant_id("admin") == tenant.OWNER
    uid = "u" + ("ab" * 8)
    member_path = ps.portfolio_path(uid)
    assert str(tmp_path / "tenants" / uid / "configs" / "portfolio.yaml") == str(member_path)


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
    guest_id = "g" + ("cd" * 8)
    out2 = tool_update_portfolio(owner=guest_id, action="set_cash", cash_cny=1)
    assert out2["ok"] is False


def test_member_portfolio_under_tenant(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from luckycat import paths
    from luckycat import portfolio_store as ps
    from luckycat.portfolio_tools import tool_undo_portfolio, tool_update_portfolio

    monkeypatch.setattr(paths, "CONFIGS", tmp_path / "owner_configs")
    monkeypatch.setattr(paths, "PORTFOLIO", tmp_path / "owner_configs" / "portfolio.yaml")
    monkeypatch.setattr(paths, "PORTFOLIO_EXAMPLE", tmp_path / "portfolio.example.yaml")
    monkeypatch.setattr(paths, "INTERNAL", tmp_path / "internal")
    monkeypatch.setenv("LUCKYCAT_TENANTS_DIR", str(tmp_path / "tenants"))
    monkeypatch.setenv("LUCKYCAT_AUTH_USER", "admin")
    uid = "u" + ("11" * 8)

    out = tool_update_portfolio(
        owner=uid,
        action="upsert",
        positions=[{"code": "600519.SH", "name": "贵州茅台", "shares": 10, "cost": 1600}],
        confirmed=True,
    )
    assert out["ok"] is True
    target = tmp_path / "tenants" / uid / "configs" / "portfolio.yaml"
    assert target.is_file()
    data = yaml.safe_load(target.read_text(encoding="utf-8"))
    assert data["positions"][0]["code"] == "600519.SH"
    # 站长仓未被写入
    assert not (tmp_path / "owner_configs" / "portfolio.yaml").exists()

    tool_update_portfolio(
        owner=uid,
        action="upsert",
        positions=[{"code": "600519.SH", "name": "贵州茅台", "shares": 20, "cost": 1600}],
        confirmed=True,
    )
    undo = tool_undo_portfolio(owner=uid)
    assert undo["ok"] is True
    data2 = yaml.safe_load(target.read_text(encoding="utf-8"))
    assert data2["positions"][0]["shares"] == 10


def test_legacy_internal_portfolios_migrate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from luckycat import paths
    from luckycat import portfolio_store as ps

    monkeypatch.setattr(paths, "CONFIGS", tmp_path / "configs")
    monkeypatch.setattr(paths, "PORTFOLIO", tmp_path / "configs" / "portfolio.yaml")
    monkeypatch.setattr(paths, "PORTFOLIO_EXAMPLE", tmp_path / "portfolio.example.yaml")
    monkeypatch.setattr(paths, "INTERNAL", tmp_path / "internal")
    monkeypatch.setenv("LUCKYCAT_TENANTS_DIR", str(tmp_path / "tenants"))
    monkeypatch.setenv("LUCKYCAT_AUTH_USER", "admin")

    uid = "u" + ("22" * 8)
    legacy_dir = tmp_path / "internal" / "portfolios" / uid
    legacy_dir.mkdir(parents=True)
    (legacy_dir / "portfolio.yaml").write_text(
        yaml.safe_dump(
            {
                "as_of": "2026-01-01",
                "positions": [
                    {"code": "300750.SZ", "name": "宁德时代", "shares": 50, "cost": 180}
                ],
            },
            allow_unicode=True,
        ),
        encoding="utf-8",
    )
    (legacy_dir / "backups").mkdir()
    (legacy_dir / "backups" / "portfolio-20260101-000000.yaml").write_text(
        "positions: []\n", encoding="utf-8"
    )

    data = ps.load_portfolio_for(uid)
    assert data["positions"][0]["code"] == "300750.SZ"
    canonical = tmp_path / "tenants" / uid / "configs" / "portfolio.yaml"
    assert canonical.is_file()
    # 遗留目录已改名归档
    assert not legacy_dir.exists()
    archived = list((tmp_path / "internal" / "portfolios").glob(f"{uid}.migrated-*"))
    assert archived
    # 备份一并迁入
    backs = ps.list_backups(uid)
    assert any(b["name"] == "portfolio-20260101-000000.yaml" for b in backs)


def test_admin_legacy_does_not_overwrite_existing_global(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from luckycat import paths
    from luckycat import portfolio_store as ps

    monkeypatch.setattr(paths, "CONFIGS", tmp_path / "configs")
    monkeypatch.setattr(paths, "PORTFOLIO", tmp_path / "configs" / "portfolio.yaml")
    monkeypatch.setattr(paths, "PORTFOLIO_EXAMPLE", tmp_path / "portfolio.example.yaml")
    monkeypatch.setattr(paths, "INTERNAL", tmp_path / "internal")
    monkeypatch.setenv("LUCKYCAT_AUTH_USER", "admin")

    (tmp_path / "configs").mkdir(parents=True)
    (tmp_path / "configs" / "portfolio.yaml").write_text(
        yaml.safe_dump(
            {"positions": [{"code": "600519.SH", "shares": 1, "cost": 1}]},
            allow_unicode=True,
        ),
        encoding="utf-8",
    )
    legacy = tmp_path / "internal" / "portfolios" / "admin"
    legacy.mkdir(parents=True)
    (legacy / "portfolio.yaml").write_text(
        yaml.safe_dump(
            {"positions": [{"code": "300750.SZ", "shares": 9, "cost": 9}]},
            allow_unicode=True,
        ),
        encoding="utf-8",
    )
    data = ps.load_portfolio_for("admin")
    assert data["positions"][0]["code"] == "600519.SH"
    assert ps.migrate_legacy_portfolio("admin") is None
    assert legacy.exists()


def test_weixin_aes_key_hex() -> None:
    from luckycat.weixin_media import parse_aes_key

    key = parse_aes_key(aeskey_hex="00112233445566778899aabbccddeeff")
    assert len(key) == 16


def test_image_recognize_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    from luckycat.portfolio_tools import tool_image_recognize

    out = tool_image_recognize(session_id="x", call_count=3)
    assert out["ok"] is False
    assert "上限" in out["error"]
