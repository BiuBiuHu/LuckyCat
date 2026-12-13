"""能力注册表 + 定时任务两层模型（文件回退，不依赖 Postgres）。"""

from __future__ import annotations

from pathlib import Path

import pytest


def test_register_and_list(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from luckycat import paths, tenant
    from luckycat import capabilities as caps

    monkeypatch.setattr(paths, "INTERNAL", tmp_path / "internal")
    (tmp_path / "internal").mkdir(parents=True)

    def my_premarket(*, owner: str, params: dict, context: dict) -> dict:
        assert context.get("schedule_trigger") is True
        return {"ok": True, "text": f"盘前占位给 {owner}", "meta": {"v": 1}}

    caps.register(
        "premarket_review_test_only",
        name="盘前复盘测试",
        description="test",
        params_schema={"type": "object", "properties": {}},
        readonly=True,
        default_mode="flash",
        handler=my_premarket,
        replace=True,
    )
    spec = caps.get("premarket_review_test_only")
    assert spec and spec.handler is my_premarket
    ids = {c["id"] for c in caps.list_capability_summaries()}
    assert "premarket_review_test_only" in ids
    assert "advisor_prompt" in ids
    # PR#13 原生盘前能力也在同一注册表
    assert "premarket_review" in ids
    assert any(c["id"] == "premarket_review" for c in caps.list_capabilities())

    with tenant.use(tenant.OWNER):
        out = caps.invoke(
            "premarket_review_test_only",
            owner=tenant.OWNER,
            params={},
            context={"schedule_trigger": True, "tenant_id": tenant.OWNER},
        )
    assert out["ok"] and "盘前" in out["text"]


def test_run_capability_premarket_native(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """调度适配不得破坏 PR#13 的 run_capability(owner=..., **params)。"""
    from luckycat import paths
    from luckycat.capabilities import ensure_builtin_capabilities_loaded, run_capability

    monkeypatch.setattr(paths, "INTERNAL", tmp_path / "internal")
    (tmp_path / "internal").mkdir(parents=True)
    ensure_builtin_capabilities_loaded()
    # 未知能力
    miss = run_capability("no_such_cap", owner="admin")
    assert miss.get("skipped") or not miss.get("ok")


def test_create_task_with_capability(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from luckycat import paths, tenant
    from luckycat import schedule_store as store

    monkeypatch.setattr(paths, "INTERNAL", tmp_path / "internal")
    (tmp_path / "internal").mkdir(parents=True)
    monkeypatch.setenv("LUCKYCAT_DATABASE_URL", "")
    # force file path
    monkeypatch.setattr(store, "_db_ok", lambda: False)

    with tenant.use(tenant.OWNER):
        created = store.create_task(
            owner=tenant.OWNER,
            title="收盘总结",
            kind="trading_day_time",
            schedule={"slot": "after_close"},
            capability_id="closing_review",
            params={"prompt": "总结今天"},
        )
    assert created["ok"], created
    task = created["task"]
    assert task["capability_id"] == "closing_review"
    assert task["schedule"]["time"] == "15:30"
    assert task["next_run_at"]

    with tenant.use(tenant.OWNER):
        listed = store.list_tasks(owner=tenant.OWNER)
    assert any(t["id"] == task["id"] for t in listed)


def test_mutable_capability_rejected_for_schedule(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from luckycat import paths, tenant
    from luckycat import capabilities as caps
    from luckycat import schedule_store as store

    monkeypatch.setattr(paths, "INTERNAL", tmp_path / "internal")
    (tmp_path / "internal").mkdir(parents=True)
    monkeypatch.setattr(store, "_db_ok", lambda: False)

    def _dangerous(*, owner: str, params: dict, context: dict) -> dict:
        return {"ok": True, "text": "no"}

    caps.register(
        "dangerous_write",
        name="危险写",
        description="test",
        readonly=False,
        default_mode="none",
        handler=_dangerous,
        replace=True,
    )
    with tenant.use(tenant.OWNER):
        out = store.create_task(
            owner=tenant.OWNER,
            title="x",
            kind="one_shot",
            schedule={"at": "2099-01-01 10:00"},
            capability_id="dangerous_write",
            params={},
        )
    assert out["ok"] is False
    assert "只读" in out["error"]


def test_schedule_trigger_blocks_portfolio_tools() -> None:
    from luckycat.agent_tools import execute_tool

    out = execute_tool(
        "update_portfolio",
        {"action": "set_cash", "cash_cny": 1},
        context={"owner": "owner", "schedule_trigger": True},
    )
    assert out.get("ok") is False
    assert "禁止" in str(out.get("error"))
