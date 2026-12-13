"""定时任务 REST：鉴权、游客禁用、CRUD、运行记录。"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def app_main(multiuser, monkeypatch, tmp_path: Path):  # noqa: ANN001
    from luckycat import paths

    monkeypatch.setattr(paths, "INTERNAL", tmp_path / "internal")
    (tmp_path / "internal").mkdir(parents=True)
    monkeypatch.setenv("LUCKYCAT_DATABASE_URL", "")

    from backend.app import main as app_main

    monkeypatch.setattr("luckycat.portfolio_view._lookup_name", lambda code: None)
    monkeypatch.setattr(
        "luckycat.follow_symbols.sync_follow_from_portfolio",
        lambda *a, **k: {"added": [], "skipped": []},
    )
    # 强制文件回退，避免测试依赖 PG
    monkeypatch.setattr("luckycat.schedule_store._db_ok", lambda: False)
    app_main._clients.clear()
    return app_main


def _client(app_main) -> TestClient:  # noqa: ANN001
    return TestClient(app_main.app)


def _last_code(outbox: list[dict], to: str) -> str:
    import re

    mails = [m for m in outbox if m["to"] == to and "验证码" in m["subject"]]
    assert mails, f"没有发给 {to} 的验证码邮件"
    return re.search(r"\b(\d{6})\b", mails[-1]["subject"]).group(1)


def _login(client: TestClient, outbox: list[dict], email: str, invite_code: str | None = None) -> dict:
    body = {"email": email, "invite_code": invite_code}
    r = client.post("/api/auth/email/code", json=body)
    assert r.status_code == 200, r.text
    r = client.post("/api/auth/email/login", json={**body, "code": _last_code(outbox, email)})
    assert r.status_code == 200, r.text
    return r.json()


def _owner(app_main, outbox) -> TestClient:  # noqa: ANN001
    c = _client(app_main)
    assert _login(c, outbox, "owner@example.com")["role"] == "owner"
    return c


def _member(app_main, outbox, owner: TestClient, email: str) -> TestClient:  # noqa: ANN001
    r = owner.post("/api/admin/invites", json={"note": "test"})
    assert r.status_code == 200, r.text
    c = _client(app_main)
    assert _login(c, outbox, email, r.json()["invite"]["code"])["role"] == "member"
    return c


def test_schedule_requires_login(app_main) -> None:  # noqa: ANN001
    c = _client(app_main)
    assert c.get("/api/schedule/tasks").status_code == 401
    assert c.get("/api/schedule/capabilities").status_code == 401


def test_guest_forbidden(app_main, multiuser) -> None:  # noqa: ANN001
    c = _client(app_main)
    assert c.post("/api/auth/guest").status_code == 200
    r = c.get("/api/schedule/tasks")
    assert r.status_code == 403
    assert r.json()["detail"]["code"] == "GUEST_FORBIDDEN"
    assert c.post("/api/schedule/tasks", json={
        "kind": "trading_day_time",
        "capability_id": "holdings_snapshot",
        "time": "09:00",
        "title": "x",
    }).status_code == 403


def test_crud_pause_run_and_isolation(app_main, multiuser, monkeypatch) -> None:  # noqa: ANN001
    owner = _owner(app_main, multiuser)
    member = _member(app_main, multiuser, owner, "alice@example.com")

    caps = owner.get("/api/schedule/capabilities")
    assert caps.status_code == 200, caps.text
    ids = {c["id"] for c in caps.json()["capabilities"]}
    assert "premarket_review" in ids
    assert "holdings_snapshot" in ids

    created = owner.post(
        "/api/schedule/tasks",
        json={
            "title": "盘前",
            "kind": "trading_day_time",
            "capability_id": "premarket_review",
            "params": {},
        },
    )
    assert created.status_code == 200, created.text
    task = created.json()["task"]
    assert task["capability_id"] == "premarket_review"
    assert task["schedule"]["time"] == "09:00"
    task_id = task["id"]

    listed = owner.get("/api/schedule/tasks")
    assert listed.status_code == 200
    assert any(t["id"] == task_id for t in listed.json()["tasks"])

    # 成员看不到站长任务
    other = member.get("/api/schedule/tasks")
    assert other.status_code == 200
    assert all(t["id"] != task_id for t in other.json()["tasks"])

    paused = owner.post(f"/api/schedule/tasks/{task_id}/pause")
    assert paused.status_code == 200
    assert paused.json()["task"]["status"] == "paused"

    resumed = owner.post(f"/api/schedule/tasks/{task_id}/resume")
    assert resumed.status_code == 200
    assert resumed.json()["task"]["status"] == "active"

    # 立即运行：桩掉能力调用，避免真打模型
    def _fake_invoke(cid, *, owner, params=None, context=None):  # noqa: ANN001
        return {"ok": True, "text": f"stub-{cid}", "meta": {}}

    monkeypatch.setattr("luckycat.scheduler.invoke", _fake_invoke)
    monkeypatch.setattr("luckycat.scheduler._push_text", lambda **_k: {"ok": True, "skipped": True})

    ran = owner.post(f"/api/schedule/tasks/{task_id}/run")
    assert ran.status_code == 200, ran.text
    assert ran.json()["ok"] is True

    runs = owner.get("/api/schedule/runs")
    assert runs.status_code == 200
    assert runs.json()["count"] >= 1
    assert runs.json()["runs"][0]["task_id"] == task_id

    updated = owner.put(
        f"/api/schedule/tasks/{task_id}",
        json={"title": "盘前改名", "time": "09:15"},
    )
    assert updated.status_code == 200
    assert updated.json()["task"]["title"] == "盘前改名"
    assert updated.json()["task"]["schedule"]["time"] == "09:15"

    deleted = owner.delete(f"/api/schedule/tasks/{task_id}")
    assert deleted.status_code == 200
    assert deleted.json()["task"]["status"] == "cancelled"


def test_price_alert_create(app_main, multiuser) -> None:  # noqa: ANN001
    owner = _owner(app_main, multiuser)
    r = owner.post(
        "/api/schedule/tasks",
        json={
            "title": "茅台提醒",
            "kind": "price_alert",
            "capability_id": "price_alert",
            "code": "600519",
            "price": 1600,
            "op": "below",
        },
    )
    assert r.status_code == 200, r.text
    task = r.json()["task"]
    assert task["kind"] == "price_alert"
    assert task["schedule"]["code"].startswith("600519")
    assert task["schedule"]["price"] == 1600
