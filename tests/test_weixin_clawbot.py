"""微信 ClawBot：登录会话、凭据脱敏、账号绑定、sendmessage（mock HTTP）。"""

from __future__ import annotations

import json
import time
from pathlib import Path
from unittest.mock import patch

import pytest


def _auth_ok(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LUCKYCAT_AUTH_USER", "alice")
    monkeypatch.setenv("LUCKYCAT_AUTH_PASSWORD", "secret-pass")
    monkeypatch.setenv("LUCKYCAT_AUTH_SECRET", "test-secret-key-32bytes-long!!")


def test_credentials_public_masks_secrets(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from luckycat import paths
    from luckycat import weixin_clawbot as wc

    monkeypatch.setattr(paths, "INTERNAL", tmp_path)
    _auth_ok(monkeypatch)
    wc.save_credentials(
        {
            "bot_token": "BOT_TOKEN_SUPER_SECRET_XYZ",
            "bot_id": "bot-1",
            "user_id": "user_abcdef123456",
            "base_url": "https://ilinkai.weixin.qq.com",
            "context_token": "CTX_SECRET",
        },
        owner="alice",
    )
    pub = wc.credentials_public("alice")
    assert pub["connected"] is True
    assert pub["token_hint"] and "BOT_" in pub["token_hint"]
    assert "SUPER_SECRET" not in str(pub)
    assert pub["user_id_hint"] and "user" in pub["user_id_hint"]
    assert "abcdef123456" not in str(pub)
    assert pub["has_context_token"] is True
    assert pub["luckycat_username"] == "alice"


def test_start_and_poll_login_confirmed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from luckycat import paths
    from luckycat import weixin_clawbot as wc

    monkeypatch.setattr(paths, "INTERNAL", tmp_path)
    _auth_ok(monkeypatch)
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
        started = wc.start_login(owner_username="alice")
        assert started["ok"] is True
        assert started["session_id"]
        assert started["luckycat_username"] == "alice"
        polled = wc.poll_login(started["session_id"], owner_username="alice")

    assert polled["ok"] is True
    assert polled["connected"] is True
    assert "LIVE_BOT_TOKEN" not in str(polled)
    creds = wc.load_credentials("alice")
    assert creds["bot_token"] == "LIVE_BOT_TOKEN_SHOULD_NOT_LEAK"
    assert creds["user_id"] == "wx_user_001"
    assert wc.lookup_owner_by_weixin("wx_user_001") == "alice"
    from luckycat.notify_settings import effective_wechat

    eff = effective_wechat()
    assert eff["provider"] == "openclaw-weixin"
    assert "wx_user_001" in eff["uids"]


def test_guest_cannot_bind(monkeypatch: pytest.MonkeyPatch) -> None:
    from luckycat import weixin_clawbot as wc

    _auth_ok(monkeypatch)
    with pytest.raises(PermissionError):
        wc.assert_weixin_owner_allowed("guest")


def test_send_alert_text_posts_sendmessage(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from luckycat import paths
    from luckycat import weixin_clawbot as wc

    monkeypatch.setattr(paths, "INTERNAL", tmp_path)
    _auth_ok(monkeypatch)
    wc.save_credentials(
        {
            "bot_token": "tok_abc",
            "bot_id": "b1",
            "user_id": "u1",
            "base_url": "https://ilinkai.weixin.qq.com",
            "context_token": "ctx1",
        },
        owner="alice",
    )

    captured: dict = {}

    def fake_post(base_url, endpoint, payload, *, token=None, timeout=15):  # noqa: ANN001
        captured["base_url"] = base_url
        captured["endpoint"] = endpoint
        captured["payload"] = payload
        captured["token"] = token
        return {"ret": 0, "message_id": "m1"}

    with patch.object(wc, "api_post", side_effect=fake_post):
        out = wc.send_alert_text("减仓提醒正文", title="卖出提醒", owner="alice")

    assert out["ok"] is True
    assert out["provider"] == "openclaw-weixin"
    assert captured["endpoint"] == "ilink/bot/sendmessage"
    assert captured["token"] == "tok_abc"
    msg = captured["payload"]["msg"]
    assert msg["to_user_id"] == "u1"
    assert msg["context_token"] == "ctx1"


def test_send_alert_requires_context_token(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from luckycat import paths
    from luckycat import weixin_clawbot as wc

    monkeypatch.setattr(paths, "INTERNAL", tmp_path)
    _auth_ok(monkeypatch)
    wc.save_credentials(
        {
            "bot_token": "tok_abc",
            "bot_id": "b1",
            "user_id": "u1",
            "base_url": "https://ilinkai.weixin.qq.com",
            "context_token": None,
        },
        owner="alice",
    )
    out = wc.send_alert_text("x", owner="alice")
    assert out.get("ok") is False
    assert out.get("need_user_message") is True
    assert "需先给 bot 发一条消息" in out.get("reason", "")


def test_send_alert_skips_without_login(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from luckycat import paths
    from luckycat import weixin_clawbot as wc

    monkeypatch.setattr(paths, "INTERNAL", tmp_path)
    _auth_ok(monkeypatch)
    out = wc.send_alert_text("x", owner="alice")
    assert out.get("skipped") is True
    assert "扫码" in out.get("reason", "")


def test_notify_channel_uses_clawbot(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from luckycat import paths
    from luckycat import notify
    from luckycat import notify_settings as ns
    from luckycat import weixin_clawbot as wc

    monkeypatch.setattr(paths, "INTERNAL", tmp_path)
    _auth_ok(monkeypatch)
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
        },
        owner="alice",
    )
    wc.bind_weixin_to_owner("u", "alice")
    assert notify.wechat_configured() is True
    with patch.object(wc, "send_text_message", return_value={"ret": 0, "message_id": "1", "client_id": "c"}):
        out = notify.WeChatChannel().send_text("hello", title="t")
    assert out["ok"] is True
    assert out["provider"] == "openclaw-weixin"


def test_handle_inbound_routes_to_owner_and_advisor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from luckycat import paths
    from luckycat import weixin_clawbot as wc

    monkeypatch.setattr(paths, "INTERNAL", tmp_path)
    _auth_ok(monkeypatch)
    wc.save_credentials(
        {
            "bot_token": "tok",
            "bot_id": "b",
            "user_id": "u1",
            "base_url": "https://ilinkai.weixin.qq.com",
            "context_token": None,
            "get_updates_buf": "",
        },
        owner="alice",
    )
    wc.bind_weixin_to_owner("u1", "alice")
    sent: list[str] = []

    def fake_send(**kwargs):  # noqa: ANN003
        sent.append(str(kwargs.get("text") or ""))
        return {"ret": 0, "message_id": "ack1", "client_id": "c"}

    with patch.object(wc, "send_text_message", side_effect=fake_send), patch(
        "luckycat.weixin_advisor.run_weixin_advisor",
        return_value={
            "ok": True,
            "assistant_text": "顾问回复：持仓平稳\n\n研究信号，非投资建议；可能错误；盈亏自负；请优先纸面验证。",
            "conversation_id": "wx-alice",
            "intent": "portfolio_review",
            "timing": {"path": "holdings_flash", "total_s": 0.2},
        },
    ), patch("luckycat.weixin_advisor.send_chunked_weixin_text") as chunked:
        chunked.side_effect = lambda **kw: [fake_send(**kw)]
        out = wc.handle_inbound_message(
            {
                "from_user_id": "u1",
                "message_type": 1,
                "context_token": "CTX_FROM_USER",
                "item_list": [{"type": 1, "text_item": {"text": "我的持仓怎么样"}}],
            },
            owner="alice",
        )
        # 顾问在后台线程
        for _ in range(50):
            if chunked.called:
                break
            time.sleep(0.05)
    assert out["remembered"] is True
    assert out.get("async") is True
    assert out["owner"] == "alice"
    assert wc.load_credentials("alice").get("context_token") == "CTX_FROM_USER"
    assert any("处理中" in t for t in sent)
    assert chunked.called


def test_unbound_weixin_gets_hint(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from luckycat import paths
    from luckycat import weixin_clawbot as wc

    monkeypatch.setattr(paths, "INTERNAL", tmp_path)
    _auth_ok(monkeypatch)
    wc.save_credentials(
        {
            "bot_token": "tok",
            "bot_id": "b",
            "user_id": "bound_user",
            "base_url": "https://ilinkai.weixin.qq.com",
        },
        owner="alice",
    )
    wc.bind_weixin_to_owner("bound_user", "alice")
    sent: list[str] = []

    def fake_send(**kwargs):  # noqa: ANN003
        sent.append(str(kwargs.get("text") or ""))
        return {"ret": 0, "message_id": "1", "client_id": "c"}

    with patch.object(wc, "send_text_message", side_effect=fake_send):
        out = wc.handle_inbound_message(
            {
                "from_user_id": "stranger",
                "context_token": "CTX",
                "item_list": [{"type": 1, "text_item": {"text": "hi"}}],
            },
            owner="alice",
        )
    assert out.get("reason") == "unbound_weixin"
    assert any("绑定" in t for t in sent)


def test_persist_updates_buf(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from luckycat import paths
    from luckycat import weixin_clawbot as wc

    monkeypatch.setattr(paths, "INTERNAL", tmp_path)
    _auth_ok(monkeypatch)
    wc.save_credentials(
        {
            "bot_token": "tok",
            "bot_id": "b",
            "user_id": "u",
            "base_url": "https://ilinkai.weixin.qq.com",
            "get_updates_buf": "old",
        },
        owner="alice",
    )
    wc.persist_updates_buf("new-cursor", owner="alice")
    assert wc.load_credentials("alice").get("get_updates_buf") == "new-cursor"


def test_mark_session_expired_sets_needs_relogin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from luckycat import paths
    from luckycat import weixin_clawbot as wc

    monkeypatch.setattr(paths, "INTERNAL", tmp_path)
    _auth_ok(monkeypatch)
    wc.save_credentials(
        {
            "bot_token": "tok",
            "bot_id": "b",
            "user_id": "u",
            "base_url": "https://ilinkai.weixin.qq.com",
            "context_token": "ctx",
        },
        owner="alice",
    )
    wc.mark_session_expired("alice")
    pub = wc.credentials_public("alice")
    assert pub["connected"] is False
    assert pub["needs_relogin"] is True


def test_migrate_legacy_credentials(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from luckycat import paths
    from luckycat import weixin_clawbot as wc

    monkeypatch.setattr(paths, "INTERNAL", tmp_path)
    _auth_ok(monkeypatch)
    legacy = tmp_path / "notify" / "weixin_clawbot.json"
    legacy.parent.mkdir(parents=True, exist_ok=True)
    legacy.write_text(
        json.dumps(
            {
                "bot_token": "legacy-tok",
                "bot_id": "b",
                "user_id": "wx1",
                "base_url": "https://ilinkai.weixin.qq.com",
                "context_token": "ctx",
                "get_updates_buf": "buf",
            }
        ),
        encoding="utf-8",
    )
    owner = wc.migrate_legacy_credentials()
    assert owner == "alice"
    assert wc.load_credentials("alice").get("bot_token") == "legacy-tok"
    assert wc.lookup_owner_by_weixin("wx1") == "alice"
    assert not legacy.exists()


def test_inbound_loop_processes_msgs_and_buf(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from luckycat import paths
    from luckycat import weixin_clawbot as wc

    monkeypatch.setattr(paths, "INTERNAL", tmp_path)
    _auth_ok(monkeypatch)
    monkeypatch.setenv("LUCKYCAT_WEIXIN_INBOUND", "1")
    wc.stop_inbound_supervisor(join_timeout=1.0)
    wc.save_credentials(
        {
            "bot_token": "tok",
            "bot_id": "b",
            "user_id": "u1",
            "base_url": "https://ilinkai.weixin.qq.com",
            "get_updates_buf": "",
        },
        owner="alice",
    )
    wc.bind_weixin_to_owner("u1", "alice")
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
                        "message_type": 1,
                        "item_list": [{"type": 1, "text_item": {"text": "ping"}}],
                    }
                ],
            }
        wc.stop_inbound_supervisor(join_timeout=0.1)
        return {"ret": 0, "msgs": [], "get_updates_buf": "cursor-1"}

    with patch.object(wc, "get_updates", side_effect=fake_get_updates), patch.object(
        wc, "send_text_message", return_value={"ret": 0, "message_id": "1", "client_id": "c"}
    ), patch(
        "luckycat.weixin_advisor.run_weixin_advisor",
        return_value={
            "ok": True,
            "assistant_text": "pong",
            "conversation_id": "wx-alice",
        },
    ), patch("luckycat.weixin_advisor.send_chunked_weixin_text", return_value=[{"ret": 0}]):
        wc.start_inbound_supervisor()
        for _ in range(80):
            if wc.load_credentials("alice").get("context_token") == "CTX_LOOP":
                break
            time.sleep(0.05)
        wc.stop_inbound_supervisor(join_timeout=2.0)

    assert wc.load_credentials("alice").get("context_token") == "CTX_LOOP"
    assert wc.load_credentials("alice").get("get_updates_buf") == "cursor-1"
    assert calls["n"] >= 1


def test_poll_refreshes_expired_qr(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from luckycat import paths
    from luckycat import weixin_clawbot as wc

    monkeypatch.setattr(paths, "INTERNAL", tmp_path)
    _auth_ok(monkeypatch)
    monkeypatch.setattr(wc, "_SESSIONS", {})

    with patch.object(
        wc,
        "api_post",
        side_effect=[
            {"qrcode": "old", "qrcode_img_content": "https://example.com/old.png"},
            {"qrcode": "new", "qrcode_img_content": "https://example.com/new.png"},
        ],
    ), patch.object(wc, "api_get", return_value={"status": "expired"}):
        started = wc.start_login(owner_username="alice")
        polled = wc.poll_login(started["session_id"], owner_username="alice")
    assert polled["status"] == "refreshed"
    assert polled["qrcode_url"] == "https://example.com/new.png"


def test_api_login_routes_no_secret_leak(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi.testclient import TestClient

    from backend.app import main as app_main
    from luckycat import paths
    from luckycat import weixin_clawbot as wc

    monkeypatch.setattr(paths, "INTERNAL", tmp_path)
    _auth_ok(monkeypatch)
    monkeypatch.setattr(wc, "_SESSIONS", {})

    client = TestClient(app_main.app)
    # 注入已登录用户
    client.cookies.set(
        __import__("luckycat.auth", fromlist=["auth"]).COOKIE_NAME,
        __import__("luckycat.auth", fromlist=["auth"]).issue_session("alice"),
    )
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


def test_resolve_tenant_and_notify_base_under_strict(tmp_path, monkeypatch):
    """严格模式下微信 notify 路径不依赖当前租户上下文。"""
    from luckycat import paths, tenant
    from luckycat import weixin_clawbot as wc

    monkeypatch.setattr(paths, "INTERNAL", tmp_path / "internal")
    # owner path override via scoped owner default: patch REPO paths by setting INTERNAL override
    # Use OWNER scoped dir: monkeypatch module-level via paths setter if available
    tenant.set_strict(True)
    assert wc.resolve_tenant_for_owner("admin") == tenant.OWNER
    assert wc.resolve_tenant_for_owner("u" + "0" * 16) == "u" + "0" * 16
    with tenant.use(tenant.OWNER):
        base = wc._notify_base()
    # no context + strict: _notify_base still works via scoped OWNER
    tenant.set_strict(True)
    base2 = wc._notify_base()
    assert base == base2
    assert base.name == "notify"
