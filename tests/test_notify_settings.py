"""微信推送设置：文件覆盖、掩码、env 优先。"""

from __future__ import annotations

import os


def test_save_and_mask(tmp_path, monkeypatch) -> None:  # noqa: ANN001
    from luckycat import paths
    from luckycat import notify_settings as ns
    from luckycat import notify

    monkeypatch.setattr(paths, "INTERNAL", tmp_path)
    for k in ("WECHAT_PUSH_PROVIDER", "WECHAT_PUSH_TOKEN", "WECHAT_PUSH_UIDS"):
        monkeypatch.delenv(k, raising=False)

    pub = ns.save_wechat_settings(provider="serverchan", token="SCT_SECRET_TOKEN_XYZ")
    assert pub["configured"] is True
    assert pub["provider"] == "serverchan"
    assert pub["token_set"] is True
    assert pub["token_hint"] and "XYZ" in pub["token_hint"]
    assert "SCT_SECRET_TOKEN_XYZ" not in str(pub)
    assert notify.wechat_configured() is True
    assert notify.wechat_provider() == "serverchan"
    assert notify.wechat_token() == "SCT_SECRET_TOKEN_XYZ"


def test_env_beats_file(tmp_path, monkeypatch) -> None:  # noqa: ANN001
    from luckycat import paths
    from luckycat import notify_settings as ns
    from luckycat import notify

    monkeypatch.setattr(paths, "INTERNAL", tmp_path)
    ns.save_wechat_settings(provider="pushplus", token="FILE_TOKEN")
    monkeypatch.setenv("WECHAT_PUSH_PROVIDER", "serverchan")
    monkeypatch.setenv("WECHAT_PUSH_TOKEN", "ENV_TOKEN")
    assert notify.wechat_provider() == "serverchan"
    assert notify.wechat_token() == "ENV_TOKEN"
    pub = ns.wechat_settings_public()
    assert pub["env_locked"] is True
    assert pub["source"] == "env"


def test_reject_unknown_provider(tmp_path, monkeypatch) -> None:  # noqa: ANN001
    from luckycat import paths
    from luckycat import notify_settings as ns

    monkeypatch.setattr(paths, "INTERNAL", tmp_path)
    try:
        ns.save_wechat_settings(provider="telegram", token="x")
        assert False, "should reject"
    except ValueError as e:
        assert "不支持" in str(e)


def test_api_roundtrip_no_secret_leak(tmp_path, monkeypatch) -> None:  # noqa: ANN001
    from fastapi.testclient import TestClient

    from backend.app import main as app_main
    from luckycat import paths

    monkeypatch.setattr(paths, "INTERNAL", tmp_path)
    for k in list(os.environ):
        if k.startswith("WECHAT_"):
            monkeypatch.delenv(k, raising=False)

    client = TestClient(app_main.app)
    got = client.get("/api/notify/wechat")
    assert got.status_code == 200
    assert got.json()["configured"] is False

    put = client.put(
        "/api/notify/wechat",
        json={"provider": "pushplus", "token": "PP_SUPER_SECRET_99"},
    )
    assert put.status_code == 200
    body = put.json()
    assert body["configured"] is True
    assert "PP_SUPER_SECRET_99" not in put.text
    assert body["token_hint"] and "99" in body["token_hint"]
