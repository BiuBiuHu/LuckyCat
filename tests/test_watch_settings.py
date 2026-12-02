"""盯盘安全子集设置：覆盖优先级与校验。"""

from __future__ import annotations

import os

from fastapi.testclient import TestClient


def test_override_below_env(tmp_path, monkeypatch) -> None:  # noqa: ANN001
    from luckycat import paths
    from luckycat import watch_settings as ws

    monkeypatch.setattr(paths, "INTERNAL", tmp_path)
    monkeypatch.delenv("WATCH_NO_CHASE_PCT", raising=False)
    ws.save_overrides({"no_chase_pct": 8})
    assert ws.get_effective("no_chase_pct") == 8.0
    monkeypatch.setenv("WATCH_NO_CHASE_PCT", "12")
    assert ws.get_effective("no_chase_pct") == 12.0


def test_rejects_unsafe_field(tmp_path, monkeypatch) -> None:  # noqa: ANN001
    from luckycat import paths
    from luckycat import watch_settings as ws

    monkeypatch.setattr(paths, "INTERNAL", tmp_path)
    try:
        ws.save_overrides({"llm_model": "secret-model"})
        assert False, "should reject"
    except ValueError as e:
        assert "不允许" in str(e)


def test_api_watch_settings_roundtrip(tmp_path, monkeypatch) -> None:  # noqa: ANN001
    from backend.app import main as app_main
    from luckycat import paths
    from luckycat import watch_settings as ws

    monkeypatch.setattr(paths, "INTERNAL", tmp_path)
    for k in list(os.environ):
        if k.startswith("WATCH_"):
            monkeypatch.delenv(k, raising=False)

    client = TestClient(app_main.app)
    got = client.get("/api/watch/settings")
    assert got.status_code == 200
    assert "fields" in got.json()
    assert got.json()["fields"]["no_chase_pct"]["default"] == 10.0

    put = client.put(
        "/api/watch/settings",
        json={"overrides": {"no_chase_pct": 9, "buy_push": False, "llm_daily_max": 15}},
    )
    assert put.status_code == 200
    body = put.json()
    assert body["ok"] is True
    assert body["fields"]["no_chase_pct"]["effective"] == 9.0
    assert body["fields"]["buy_push"]["effective"] is False
    assert body["fields"]["llm_daily_max"]["effective"] == 15
    assert ws.load_overrides()["buy_push"] is False
