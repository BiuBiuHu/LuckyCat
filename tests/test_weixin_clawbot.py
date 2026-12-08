"""微信 ClawBot：登录会话、凭据脱敏、sendmessage 载荷（mock HTTP）。"""

from __future__ import annotations

import json
import time
from pathlib import Path
from unittest.mock import patch

import pytest


class FakeHTTPResponse:
    def __init__(self, payload: dict, status: int = 200):
        self._payload = payload
        self.status = status

    def read(self) -> bytes:
        return json.dumps(self._payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def test_credentials_public_masks_secrets(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from luckycat import paths
    from luckycat import weixin_clawbot as wc

    monkeypatch.setattr(paths, "INTERNAL", tmp_path)
    wc.save_credentials(
        {
            "bot_token": "BOT_TOKEN_SUPER_SECRET_XYZ",
            "bot_id": "bot-1",
            "user_id": "user_abcdef123456",
            "base_url": "https://ilinkai.weixin.qq.com",
            "context_token": "CTX_SECRET",
        }
    )
    pub = wc.credentials_public()
    assert pub["connected"] is True
    assert pub["token_hint"] and "BOT_" in pub["token_hint"]
    assert "SUPER_SECRET" not in str(pub)
    assert "CTX_SECRET" not in str(pub)
    assert pub["user_id_hint"] and "user" in pub["user_id_hint"]
    assert "abcdef123456" not in str(pub)
    assert pub["has_context_token"] is True


def test_start_and_poll_login_confirmed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from luckycat import paths
    from luckycat import weixin_clawbot as wc

    monkeypatch.setattr(paths, "INTERNAL", tmp_path)
    monkeypatch.setattr(wc, "_SESSIONS", {})

    qr_payload = {
        "qrcode": "qr-abc",
        "qrcode_img_content": "https://example.com/qr.png",
    }
    status_payload = {
        "status": "confirmed",
        "ilink_bot_id": "bot-99",
        "bot_token": "LIVE_BOT_TOKEN_SHOULD_NOT_LEAK",
        "ilink_user_id": "wx_user_001",
        "baseurl": "https://ilinkai.weixin.qq.com",
    }

    with patch.object(wc, "api_post", return_value=qr_payload), patch.object(
        wc, "api_get", return_value=status_payload
    ):
        started = wc.start_login()
        assert started["ok"] is True
        assert started["session_id"]
        assert started["qrcode_url"] == qr_payload["qrcode_img_content"]
        polled = wc.poll_login(started["session_id"])

    assert polled["ok"] is True
    assert polled["connected"] is True
    assert "LIVE_BOT_TOKEN" not in str(polled)
    creds = wc.load_credentials()
    assert creds["bot_token"] == "LIVE_BOT_TOKEN_SHOULD_NOT_LEAK"
    assert creds["user_id"] == "wx_user_001"
    # 设置页 provider 同步
    from luckycat.notify_settings import effective_wechat

    eff = effective_wechat()
    assert eff["provider"] == "openclaw-weixin"
    assert "wx_user_001" in eff["uids"]


def test_send_alert_text_posts_sendmessage(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from luckycat import paths
    from luckycat import weixin_clawbot as wc

    monkeypatch.setattr(paths, "INTERNAL", tmp_path)
    wc.save_credentials(
        {
            "bot_token": "tok_abc",
            "bot_id": "b1",
            "user_id": "u1",
            "base_url": "https://ilinkai.weixin.qq.com",
            "context_token": "ctx1",
        }
    )

    captured: dict = {}

    def fake_post(base_url, endpoint, payload, *, token=None, timeout=15):  # noqa: ANN001
        captured["base_url"] = base_url
        captured["endpoint"] = endpoint
        captured["payload"] = payload
        captured["token"] = token
        return {"ret": 0, "message_id": "m1"}

    with patch.object(wc, "api_post", side_effect=fake_post):
        out = wc.send_alert_text("减仓提醒正文", title="卖出提醒")

    assert out["ok"] is True
    assert out["provider"] == "openclaw-weixin"
    assert captured["endpoint"] == "ilink/bot/sendmessage"
    assert captured["token"] == "tok_abc"
    msg = captured["payload"]["msg"]
    assert msg["to_user_id"] == "u1"
    assert msg["context_token"] == "ctx1"
    assert "卖出提醒" in msg["item_list"][0]["text_item"]["text"]
    assert "减仓提醒正文" in msg["item_list"][0]["text_item"]["text"]


def test_send_alert_requires_context_token(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from luckycat import paths
    from luckycat import weixin_clawbot as wc

    monkeypatch.setattr(paths, "INTERNAL", tmp_path)
    wc.save_credentials(
        {
            "bot_token": "tok_abc",
            "bot_id": "b1",
            "user_id": "u1",
            "base_url": "https://ilinkai.weixin.qq.com",
            "context_token": None,
        }
    )
    out = wc.send_alert_text("x")
    assert out.get("ok") is False
    assert out.get("skipped") is True
    assert out.get("need_user_message") is True
    assert "需先给 bot 发一条消息" in out.get("reason", "")


def test_send_alert_skips_without_login(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from luckycat import paths
    from luckycat import weixin_clawbot as wc

    monkeypatch.setattr(paths, "INTERNAL", tmp_path)
    out = wc.send_alert_text("x")
    assert out.get("skipped") is True
    assert "扫码" in out.get("reason", "")


def test_notify_channel_uses_clawbot(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from luckycat import paths
    from luckycat import notify
    from luckycat import notify_settings as ns
    from luckycat import weixin_clawbot as wc

    monkeypatch.setattr(paths, "INTERNAL", tmp_path)
    for k in ("WECHAT_PUSH_PROVIDER", "WECHAT_PUSH_TOKEN", "WECHAT_PUSH_UIDS"):
        monkeypatch.delenv(k, raising=False)
    ns.save_wechat_settings(provider="openclaw-weixin", uids="")
    wc.save_credentials(
        {
            "bot_token": "tok",
            "bot_id": "b",
            "user_id": "u",
            "base_url": "https://ilinkai.weixin.qq.com",
            "context_token": "ctx",
        }
    )
    assert notify.wechat_configured() is True
    with patch.object(wc, "send_text_message", return_value={"ret": 0, "message_id": "1", "client_id": "c"}):
        out = notify.WeChatChannel().send_text("hello", title="t")
    assert out["ok"] is True
    assert out["provider"] == "openclaw-weixin"


def test_handle_inbound_remembers_context_and_acks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from luckycat import paths
    from luckycat import weixin_clawbot as wc

    monkeypatch.setattr(paths, "INTERNAL", tmp_path)
    wc.save_credentials(
        {
            "bot_token": "tok",
            "bot_id": "b",
            "user_id": "u1",
            "base_url": "https://ilinkai.weixin.qq.com",
            "context_token": None,
            "get_updates_buf": "",
        }
    )
    sent: dict = {}

    def fake_send(**kwargs):  # noqa: ANN003
        sent.update(kwargs)
        return {"ret": 0, "message_id": "ack1", "client_id": "c"}

    with patch.object(wc, "send_text_message", side_effect=fake_send):
        out = wc.handle_inbound_message(
            {
                "from_user_id": "u1",
                "context_token": "CTX_FROM_USER",
                "item_list": [{"type": 1, "text_item": {"text": "你好"}}],
            }
        )
    assert out["remembered"] is True
    assert out["replied"] is True
    assert wc.load_credentials().get("context_token") == "CTX_FROM_USER"
    assert wc.credentials_public()["has_context_token"] is True
    assert wc.credentials_public()["ready_to_push"] is True
    assert sent["context_token"] == "CTX_FROM_USER"
    assert sent["text"] == wc.ACK_TEXT


def test_persist_updates_buf(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from luckycat import paths
    from luckycat import weixin_clawbot as wc

    monkeypatch.setattr(paths, "INTERNAL", tmp_path)
    wc.save_credentials(
        {
            "bot_token": "tok",
            "bot_id": "b",
            "user_id": "u",
            "base_url": "https://ilinkai.weixin.qq.com",
            "get_updates_buf": "old",
        }
    )
    wc.persist_updates_buf("new-cursor")
    assert wc.load_credentials().get("get_updates_buf") == "new-cursor"


def test_mark_session_expired_sets_needs_relogin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from luckycat import paths
    from luckycat import weixin_clawbot as wc

    monkeypatch.setattr(paths, "INTERNAL", tmp_path)
    wc.save_credentials(
        {
            "bot_token": "tok",
            "bot_id": "b",
            "user_id": "u",
            "base_url": "https://ilinkai.weixin.qq.com",
            "context_token": "ctx",
        }
    )
    wc.mark_session_expired()
    pub = wc.credentials_public()
    assert pub["connected"] is False
    assert pub["needs_relogin"] is True
    assert pub["has_context_token"] is False
    assert not wc.load_credentials().get("bot_token")


def test_inbound_loop_processes_msgs_and_buf(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from luckycat import paths
    from luckycat import weixin_clawbot as wc

    monkeypatch.setattr(paths, "INTERNAL", tmp_path)
    monkeypatch.setenv("LUCKYCAT_WEIXIN_INBOUND", "1")
    wc.stop_inbound_supervisor(join_timeout=1.0)
    wc.save_credentials(
        {
            "bot_token": "tok",
            "bot_id": "b",
            "user_id": "u1",
            "base_url": "https://ilinkai.weixin.qq.com",
            "get_updates_buf": "",
        }
    )
    calls = {"n": 0}

    def fake_get_updates(**kwargs):  # noqa: ANN003
        calls["n"] += 1
        if calls["n"] == 1:
            return {
                "ret": 0,
                "get_updates_buf": "cursor-1",
                "msgs": [
                    {
                        "from_user_id": "u1",
                        "context_token": "CTX_LOOP",
                        "item_list": [{"type": 1, "text_item": {"text": "ping"}}],
                    }
                ],
            }
        # second iteration: stop supervisor
        wc.stop_inbound_supervisor(join_timeout=0.1)
        return {"ret": 0, "msgs": [], "get_updates_buf": "cursor-1"}

    with patch.object(wc, "get_updates", side_effect=fake_get_updates), patch.object(
        wc, "send_text_message", return_value={"ret": 0, "message_id": "1", "client_id": "c"}
    ):
        wc.start_inbound_supervisor()
        # wait until context saved or timeout
        for _ in range(50):
            if wc.load_credentials().get("context_token") == "CTX_LOOP":
                break
            time.sleep(0.05)
        wc.stop_inbound_supervisor(join_timeout=2.0)

    assert wc.load_credentials().get("context_token") == "CTX_LOOP"
    assert wc.load_credentials().get("get_updates_buf") == "cursor-1"
    assert calls["n"] >= 1


def test_poll_refreshes_expired_qr(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from luckycat import paths
    from luckycat import weixin_clawbot as wc

    monkeypatch.setattr(paths, "INTERNAL", tmp_path)
    monkeypatch.setattr(wc, "_SESSIONS", {})

    with patch.object(
        wc,
        "api_post",
        side_effect=[
            {"qrcode": "old", "qrcode_img_content": "https://example.com/old.png"},
            {"qrcode": "new", "qrcode_img_content": "https://example.com/new.png"},
        ],
    ), patch.object(wc, "api_get", return_value={"status": "expired"}):
        started = wc.start_login()
        polled = wc.poll_login(started["session_id"])
    assert polled["status"] == "refreshed"
    assert polled["qrcode_url"] == "https://example.com/new.png"


def test_api_login_routes_no_secret_leak(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi.testclient import TestClient

    from backend.app import main as app_main
    from luckycat import paths
    from luckycat import weixin_clawbot as wc

    monkeypatch.setattr(paths, "INTERNAL", tmp_path)
    monkeypatch.setattr(wc, "_SESSIONS", {})

    client = TestClient(app_main.app)
    with patch.object(
        wc,
        "api_post",
        return_value={"qrcode": "q", "qrcode_img_content": "data:image/png;base64,xxx"},
    ):
        start = client.post("/api/notify/weixin/login/start", json={"force": True})
    assert start.status_code == 200
    body = start.json()
    assert body["session_id"]
    assert "bot_token" not in body

    with patch.object(
        wc,
        "api_get",
        return_value={
            "status": "confirmed",
            "ilink_bot_id": "b",
            "bot_token": "SECRET_TOKEN_NEVER",
            "ilink_user_id": "u",
            "baseurl": "https://ilinkai.weixin.qq.com",
        },
    ):
        polled = client.post(
            "/api/notify/weixin/login/poll",
            json={"session_id": body["session_id"]},
        )
    assert polled.status_code == 200
    assert "SECRET_TOKEN_NEVER" not in polled.text
    assert polled.json()["connected"] is True

    logout = client.post("/api/notify/weixin/logout")
    assert logout.status_code == 200
    assert logout.json()["connected"] is False
    assert wc.load_credentials() == {} or not wc.load_credentials().get("bot_token")
