"""多用户隔离：目录、严格模式、线程传递、各模块按用户分开。"""

from __future__ import annotations

import re
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from luckycat import paths, tenant

A = "u" + "a" * 16
B = "u" + "b" * 16
SRC = Path(__file__).resolve().parents[1] / "src" / "luckycat"


def test_member_paths_are_separate_from_owner(multiuser, tmp_path) -> None:  # noqa: ANN001
    owner_internal = paths.INTERNAL
    assert owner_internal == tmp_path / "owner" / "internal"
    with tenant.use(A):
        a_internal = paths.INTERNAL
        assert a_internal == tmp_path / "tenants" / A / "internal"
        assert paths.PORTFOLIO == tmp_path / "tenants" / A / "configs" / "portfolio.yaml"
        assert paths.SIGNALS == tmp_path / "tenants" / A / "docs" / "signals"
    with tenant.use(B):
        assert paths.INTERNAL == tmp_path / "tenants" / B / "internal"
        assert paths.INTERNAL != a_internal
    assert paths.INTERNAL == owner_internal


def test_owner_default_paths_unchanged() -> None:
    """站长沿用仓库根下原来的目录，现有数据不用搬。"""
    assert paths.INTERNAL == paths.REPO_ROOT / "internal"
    assert paths.PORTFOLIO == paths.REPO_ROOT / "configs" / "portfolio.yaml"
    assert paths.SIGNALS == paths.REPO_ROOT / "docs" / "signals"
    assert paths.PORTFOLIO_BOARDS == paths.REPO_ROOT / "docs" / "portfolio"


@pytest.mark.parametrize("bad", ["owner2", "u123", "../x", "U" + "a" * 16, "", None, "u" + "g" * 16])
def test_invalid_tenant_id_rejected(bad) -> None:  # noqa: ANN001
    assert not tenant.valid_id(bad)
    with pytest.raises(ValueError):
        with tenant.use(bad):  # type: ignore[arg-type]
            pass


@pytest.mark.parametrize("bad", ["../x", "a/b", "a\\b", "..", ".hidden", "", "a" * 81, "a..b"])
def test_safe_segment_rejects_traversal(bad) -> None:  # noqa: ANN001
    with pytest.raises(ValueError):
        paths.safe_segment(bad)


def test_safe_segment_accepts_real_ids() -> None:
    for ok in ("3f2a9c1b7d4e", "20261203-161100-abcdef12", "2026-12-03", "600519_SH"):
        assert paths.safe_segment(ok) == ok


def test_strict_mode_fails_closed_without_context(multiuser) -> None:  # noqa: ANN001
    tenant.set_strict(True)
    with pytest.raises(tenant.TenantContextMissing):
        _ = paths.INTERNAL
    with tenant.use(A):
        assert paths.INTERNAL.parts[-2] == A

    seen: list[object] = []

    def unbound() -> None:
        try:
            seen.append(paths.INTERNAL)
        except tenant.TenantContextMissing as e:
            seen.append(e)

    with tenant.use(A):
        # 裸线程不带上下文：严格模式下报错，而不是落到站长目录
        t = threading.Thread(target=unbound)
        t.start()
        t.join()
        assert isinstance(seen[0], tenant.TenantContextMissing)
        # bind 之后带得过去
        with ThreadPoolExecutor(max_workers=2) as pool:
            got = pool.submit(tenant.bind(lambda: paths.INTERNAL)).result()
        assert got.parts[-2] == A


def test_follow_and_portfolio_isolated(multiuser, monkeypatch) -> None:  # noqa: ANN001
    from luckycat import follow_symbols as fs
    from luckycat import portfolio_view as pv

    monkeypatch.setattr(pv, "_lookup_name", lambda code: None)
    tenant.set_strict(True)
    with tenant.use(A):
        assert pv.load_portfolio()["positions"] == []  # 新用户是空仓，不是示例持仓
        fs.add_follow_symbol("600519.SH", name="茅台")
        pv.upsert_position("300750.SZ", shares=100, cost=200.5, name="宁德时代")
    with tenant.use(B):
        assert fs.list_follow_symbols() == []
        assert pv.load_portfolio()["positions"] == []
        with pytest.raises(ValueError):
            pv.remove_position("300750.SZ")
    with tenant.use(tenant.OWNER):
        assert [s["code"] for s in fs.list_follow_symbols()] == []
    with tenant.use(A):
        assert [s["code"] for s in fs.list_follow_symbols()] == ["600519.SH"]
        positions = pv.load_portfolio()["positions"]
        assert [(p["code"], p["shares"], p["cost"]) for p in positions] == [("300750.SZ", 100, 200.5)]
        pv.upsert_position("300750", shares=300, cost=190)
        assert pv.load_portfolio()["positions"][0]["shares"] == 300
        assert pv.load_portfolio()["positions"][0]["name"] == "宁德时代"
        pv.remove_position("300750.SZ")
        assert pv.load_portfolio()["positions"] == []


@pytest.mark.parametrize(
    "kwargs",
    [
        {"shares": 0, "cost": 10},
        {"shares": -1, "cost": 10},
        {"shares": 100, "cost": 0},
        {"shares": 100, "cost": 10, "max_weight_pct": 150},
    ],
)
def test_upsert_position_validates(multiuser, monkeypatch, kwargs) -> None:  # noqa: ANN001
    from luckycat import portfolio_view as pv

    monkeypatch.setattr(pv, "_lookup_name", lambda code: None)
    with tenant.use(A), pytest.raises(ValueError):
        pv.upsert_position("600519.SH", **kwargs)
    with tenant.use(A), pytest.raises(ValueError):
        pv.upsert_position("../../etc", shares=1, cost=1)


def test_run_lock_is_per_user(multiuser) -> None:  # noqa: ANN001
    from luckycat.run_lock import pipeline_lock

    with tenant.use(A):
        gen = pipeline_lock.acquire()
        assert pipeline_lock.snapshot()["running"] is True
    try:
        with tenant.use(B):
            assert pipeline_lock.snapshot()["running"] is False
            gen_b = pipeline_lock.acquire()  # A 在跑不挡 B
            pipeline_lock.cancel_and_unlock("c1")  # B 取消不影响 A
            pipeline_lock.release(gen_b)
        with tenant.use(A):
            assert pipeline_lock.snapshot()["running"] is True
            with pytest.raises(RuntimeError):
                pipeline_lock.acquire()
    finally:
        with tenant.use(A):
            pipeline_lock.release(gen)


def test_env_push_secrets_belong_to_owner_only(multiuser, monkeypatch) -> None:  # noqa: ANN001
    from luckycat import notify, notify_settings

    monkeypatch.setenv("WECHAT_PUSH_PROVIDER", "serverchan")
    monkeypatch.setenv("WECHAT_PUSH_TOKEN", "owner-token-xyz")
    monkeypatch.setenv("FEISHU_WEBHOOK", "https://example.com/hook")
    with tenant.use(tenant.OWNER):
        assert notify.wechat_configured()
        assert notify.feishu_webhook_url() == "https://example.com/hook"
    with tenant.use(A):
        assert not notify.wechat_configured()
        assert notify.feishu_webhook_url() is None
        assert "owner-token-xyz" not in str(notify_settings.wechat_settings_public())
        notify_settings.save_wechat_settings(provider="pushplus", token="member-token-123456")
        assert notify.wechat_configured()
        assert notify.wechat_token() == "member-token-123456"
    with tenant.use(B):
        assert not notify.wechat_configured()
    with tenant.use(tenant.OWNER):
        assert notify.wechat_token() == "owner-token-xyz"


def test_pipeline_threads_stay_in_member_tenant(multiuser, monkeypatch, tmp_path) -> None:  # noqa: ANN001
    """并行流水线（LangGraph 线程池）在严格模式下跑完，产物只落在该用户目录。"""
    import a_share_data.realtime as realtime
    from luckycat.graph import run_analysis

    monkeypatch.setattr(
        "luckycat.daily_job.post_portfolio_artifacts",
        lambda result: {"ledger": None, "alerts": None},
    )
    monkeypatch.setattr(
        "luckycat.nodes._analyst_news_for_code",
        lambda code, **kwargs: {"items": [], "summary": code},
    )
    monkeypatch.setattr(
        "luckycat.nodes._analyst_fund_for_code", lambda code, **kwargs: {"summary": code}
    )
    monkeypatch.setattr(
        "luckycat.nodes.liquidity_gate", lambda state: {"liquidity_gate": "绿", "gate_note": ""}
    )
    monkeypatch.setattr(
        realtime,
        "fetch_realtime_quotes",
        lambda codes: {
            "quotes": {c: {"last": 10, "chg_pct": 1.0, "source": "test"} for c in codes},
            "errors": {},
        },
    )
    monkeypatch.setattr("luckycat.portfolio_view._lookup_name", lambda code: None)
    from luckycat import portfolio_view as pv

    tenant.set_strict(True)
    with tenant.use(A):
        pv.upsert_position("600519.SH", shares=100, cost=8, name="茅台")
        pv.upsert_position("300750.SZ", shares=100, cost=8, name="宁德")
        out = run_analysis(mode="dry_run", policy="all_full", as_of="2026-12-03")
    assert set(out["signals"]) == {"600519.SH", "300750.SZ"}
    assert not out.get("errors"), out.get("errors")

    a_root = tmp_path / "tenants" / A
    assert (a_root / "docs" / "signals" / "600519_SH" / "2026-12-03.json").is_file()
    assert (a_root / "docs" / "portfolio" / "2026-12-03.md").is_file()
    # 站长和别的用户目录里什么都没多出来
    owner_files = [p for p in (tmp_path / "owner").rglob("*") if p.is_file()]
    assert owner_files == []
    assert not (tmp_path / "tenants" / B).exists()


def test_source_never_freezes_tenant_paths() -> None:
    """守卫：带数据的目录只能在调用时取 `paths.X`，不能 import 成常量或在模块顶层拼路径。"""
    names = "|".join(sorted(paths.SCOPED_NAMES))
    frozen_import = re.compile(rf"from\s+\.{{1,2}}paths\s+import\s+.*\b({names})\b")
    top_level = re.compile(rf"^[A-Za-z_][A-Za-z0-9_]*\s*(:[^=]+)?=.*\bpaths\.({names})\b")
    offenders: list[str] = []
    for path in SRC.rglob("*.py"):
        if path.name == "paths.py":
            continue
        for i, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if frozen_import.search(line) or top_level.search(line):
                offenders.append(f"{path.relative_to(SRC)}:{i}: {line.strip()}")
    assert offenders == []


def test_watch_loop_ticks_every_user_with_something_to_watch(multiuser, monkeypatch) -> None:  # noqa: ANN001
    from luckycat import intraday_watch as iw
    from luckycat import portfolio_view as pv

    monkeypatch.setattr(pv, "_lookup_name", lambda code: None)
    with tenant.use(A):
        pv.upsert_position("600519.SH", shares=100, cost=8)
    ran: list[str] = []

    def fake_run_once(**kwargs):  # noqa: ANN003
        ran.append(tenant.current_id())
        if tenant.current_id() == A:
            raise RuntimeError("A 出错不该影响别人")
        return {"ok": True}

    monkeypatch.setattr(iw, "run_once", fake_run_once)
    monkeypatch.setattr(iw, "_log", lambda obj: None)
    # B 没有持仓也没有关注：跳过；站长总是跑
    iw._tick_all([A, B, tenant.OWNER])
    assert ran == [A, tenant.OWNER]


def test_daily_job_runs_per_user(multiuser, monkeypatch) -> None:  # noqa: ANN001
    from luckycat import accounts, daily_job
    from luckycat import portfolio_view as pv

    monkeypatch.setattr(pv, "_lookup_name", lambda code: None)
    monkeypatch.setattr(accounts, "active_tenant_ids", lambda: [tenant.OWNER, A, B])
    with tenant.use(A):
        pv.upsert_position("600519.SH", shares=100, cost=8)
    ran: list[tuple[str, str]] = []

    def fake_run_daily(**kwargs):  # noqa: ANN003
        ran.append((tenant.current_id(), kwargs["mode"]))
        return {"ok": True, "skipped": False, "actions": {"x": "持有"}, "errors": []}

    monkeypatch.setattr(daily_job, "run_daily", fake_run_daily)
    out = daily_job.run_daily_all(mode="dry_run")
    assert ran == [(tenant.OWNER, "dry_run"), (A, "dry_run")]
    assert out["ok"] is True
    assert out["members"] == [
        {"user": A, "ok": True, "skipped": False, "symbols": 1, "errors": []},
        {"user": B, "skipped": True, "reason": "没有持仓或关注"},
    ]
    assert tenant.is_strict() is False

    # 非交易日站长那份跳过时，其他用户也不跑
    ran.clear()
    monkeypatch.setattr(daily_job, "run_daily", lambda **k: {"ok": True, "skipped": True})
    assert daily_job.run_daily_all(mode="dry_run")["members"] == []
