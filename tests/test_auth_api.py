"""邮箱登录与多用户隔离：接口级。"""

from __future__ import annotations

import asyncio
import re

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from luckycat import tenant


@pytest.fixture
def app_main(multiuser, monkeypatch):  # noqa: ANN001
    from backend.app import main as app_main

    monkeypatch.setattr("luckycat.portfolio_view._lookup_name", lambda code: None)
    monkeypatch.setattr(
        "luckycat.follow_symbols.sync_follow_from_portfolio",
        lambda *a, **k: {"added": [], "skipped": []},
    )
    app_main._clients.clear()
    return app_main


def _client(app_main) -> TestClient:  # noqa: ANN001
    return TestClient(app_main.app)


def _last_code(outbox: list[dict], to: str) -> str:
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


def test_requires_login_and_reports_methods(app_main, multiuser) -> None:  # noqa: ANN001
    c = _client(app_main)
    assert c.get("/api/holdings").status_code == 401
    assert c.get("/api/follow?quotes=false").status_code == 401
    assert c.get("/api/admin/users").status_code == 401
    me = c.get("/api/auth/me").json()
    assert me["authenticated"] is False
    assert me["methods"] == {"email": True, "password": False, "guest": True}


def test_stranger_gets_no_mail(app_main, multiuser) -> None:  # noqa: ANN001
    c = _client(app_main)
    r = c.post("/api/auth/email/code", json={"email": "stranger@example.com"})
    assert r.status_code == 403
    assert r.json()["detail"]["code"] == "AUTH_INVITE_REQUIRED"
    r = c.post("/api/auth/email/code", json={"email": "stranger@example.com", "invite_code": "BADCODE1"})
    assert r.status_code == 403
    assert r.json()["detail"]["code"] == "AUTH_INVITE_INVALID"
    assert multiuser == []
    r = c.post("/api/auth/email/login", json={"email": "stranger@example.com", "code": "123456"})
    assert r.status_code == 401


def test_owner_login_and_session(app_main, multiuser) -> None:  # noqa: ANN001
    c = _owner(app_main, multiuser)
    me = c.get("/api/auth/me").json()
    assert me["authenticated"] is True
    assert me["role"] == "owner"
    assert me["email"] == "owner@example.com"
    assert c.get("/api/holdings").status_code == 200
    # 60 秒内不能重发
    r = c.post("/api/auth/email/code", json={"email": "owner@example.com"})
    assert r.status_code == 429
    assert r.json()["detail"]["code"] == "AUTH_COOLDOWN"
    assert c.post("/api/auth/logout").status_code == 200
    assert c.get("/api/holdings").status_code == 401


def test_mail_failure_does_not_burn_cooldown(app_main, multiuser, monkeypatch) -> None:  # noqa: ANN001
    from luckycat import mailer

    monkeypatch.setattr(mailer, "send_mail", lambda *a, **k: {"ok": False, "error": "boom"})
    c = _client(app_main)
    r = c.post("/api/auth/email/code", json={"email": "owner@example.com"})
    assert r.status_code == 502
    assert r.json()["detail"]["code"] == "AUTH_MAIL_FAILED"
    assert c.post("/api/auth/email/code", json={"email": "owner@example.com"}).status_code == 502


def test_invite_request_to_registration(app_main, multiuser) -> None:  # noqa: ANN001
    """申请邀请码 → 管理员收到邮件 → 批准 → 申请人收到邮件 → 直接用邮箱登录。"""
    visitor = _client(app_main)
    r = visitor.post(
        "/api/auth/invite-request",
        json={"email": "new@example.com", "message": "<b>想用</b>"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["notified"] is True
    admin_mail = multiuser[-1]
    assert admin_mail["to"] == "owner@example.com"
    assert "new@example.com" in admin_mail["text"]
    assert "<b>" not in admin_mail["html"]  # 留言转义后才进 HTML
    assert "&lt;b&gt;" in admin_mail["html"]

    # 重复申请不再发第二封
    n = len(multiuser)
    r = visitor.post("/api/auth/invite-request", json={"email": "new@example.com"})
    assert r.status_code == 200 and r.json()["created"] is False
    assert len(multiuser) == n

    owner = _owner(app_main, multiuser)
    pending = owner.get("/api/admin/invite-requests?status=pending").json()["requests"]
    assert [p["email"] for p in pending] == ["new@example.com"]
    r = owner.post(f"/api/admin/invite-requests/{pending[0]['id']}/approve")
    assert r.status_code == 200, r.text
    assert r.json()["mail_sent"] is True
    assert multiuser[-1]["to"] == "new@example.com"

    user = _login(visitor, multiuser, "new@example.com")
    assert user["role"] == "member" and user["is_new"] is True
    users = owner.get("/api/admin/users").json()["users"]
    assert {u["email"] for u in users} == {"owner@example.com", "new@example.com"}


def test_member_cannot_use_admin_api(app_main, multiuser) -> None:  # noqa: ANN001
    owner = _owner(app_main, multiuser)
    member = _member(app_main, multiuser, owner, "m@example.com")
    assert member.get("/api/auth/me").json()["role"] == "member"
    for method, path in [
        ("get", "/api/admin/users"),
        ("get", "/api/admin/invites"),
        ("post", "/api/admin/invites"),
        ("get", "/api/admin/invite-requests"),
        ("post", "/api/admin/invite-requests/1/approve"),
        ("delete", "/api/admin/invites/ABCDEFGH"),
        ("patch", "/api/admin/users/owner"),
    ]:
        r = member.request(method.upper(), path, json={"status": "disabled"})
        assert r.status_code == 403, (method, path, r.status_code)


def test_users_only_see_their_own_data(app_main, multiuser) -> None:  # noqa: ANN001
    owner = _owner(app_main, multiuser)
    alice = _member(app_main, multiuser, owner, "alice@example.com")
    bob = _member(app_main, multiuser, owner, "bob@example.com")

    # 新用户是空的，看不到站长的持仓（站长这里回退到示例持仓）
    assert owner.get("/api/holdings").json()["positions"]
    assert alice.get("/api/holdings").json()["positions"] == []

    r = alice.put(
        "/api/portfolio/positions",
        json={"code": "600519", "shares": 100, "cost": 1500, "name": "贵州茅台"},
    )
    assert r.status_code == 200, r.text
    assert [p["code"] for p in r.json()["positions"]] == ["600519.SH"]
    assert alice.post("/api/follow", json={"code": "300750.SZ", "name": "宁德时代"}).status_code == 200
    assert alice.patch("/api/portfolio/cash", json={"cash_cny": 8888}).status_code == 200

    assert [p["code"] for p in alice.get("/api/holdings").json()["positions"]] == ["600519.SH"]
    assert alice.get("/api/holdings").json()["cash_cny"] == 8888
    assert [s["code"] for s in alice.get("/api/follow?quotes=false").json()["symbols"]] == ["300750.SZ"]

    assert bob.get("/api/holdings").json()["positions"] == []
    assert bob.get("/api/holdings").json().get("cash_cny") != 8888
    assert bob.get("/api/follow?quotes=false").json()["symbols"] == []
    owner_codes = [p["code"] for p in owner.get("/api/holdings").json()["positions"]]
    assert "600519.SH" not in owner_codes or owner.get("/api/holdings").json().get("cash_cny") != 8888
    assert owner.get("/api/follow?quotes=false").json()["symbols"] == []

    # 微信推送设置也各归各
    r = alice.put("/api/notify/wechat", json={"provider": "pushplus", "token": "alice-token-123456"})
    assert r.status_code == 200, r.text
    assert alice.get("/api/notify/wechat").json()["configured"] is True
    assert bob.get("/api/notify/wechat").json()["configured"] is False
    assert owner.get("/api/notify/wechat").json()["configured"] is False

    assert alice.delete("/api/portfolio/positions/600519.SH").status_code == 200
    assert alice.get("/api/holdings").json()["positions"] == []
    assert alice.delete("/api/portfolio/positions/600519.SH").status_code == 404


def test_conversations_and_runs_are_private(app_main, multiuser) -> None:  # noqa: ANN001
    from luckycat.run_store import RunRecorder, append_message

    owner = _owner(app_main, multiuser)
    alice = _member(app_main, multiuser, owner, "alice@example.com")
    bob = _member(app_main, multiuser, owner, "bob@example.com")
    alice_id = next(
        u["id"] for u in owner.get("/api/admin/users").json()["users"] if u["email"] == "alice@example.com"
    )
    tenant.set_strict(True)
    with tenant.use(alice_id):
        rec = RunRecorder(source="chat", conversation_id="conv1234abcd", query="只有我能看")
        rec.emit_step({"step": "plan", "status": "done"})
        rec.finish(status="done")
        append_message("conv1234abcd", role="user", content="只有我能看", run_id=rec.run_id)

    msgs = alice.get("/api/conversations/conv1234abcd/messages").json()["messages"]
    assert [m["content"] for m in msgs] == ["只有我能看"]
    assert alice.get(f"/api/runs/{rec.run_id}").status_code == 200
    assert [r["run_id"] for r in alice.get("/api/runs").json()["runs"]] == [rec.run_id]

    for other in (bob, owner):
        assert other.get("/api/conversations/conv1234abcd/messages").json()["messages"] == []
        assert other.get(f"/api/runs/{rec.run_id}").status_code == 404
        assert other.get("/api/runs").json()["runs"] == []
        assert other.get("/api/conversations").json()["conversations"] == []


@pytest.mark.parametrize(
    "path",
    [
        "/api/alerts?as_of=../../../owner/internal/alerts/2026-12-03",
        "/api/ledger?as_of=..%2F..%2Fx",
        "/api/signals?as_of=2026-12-03/..",
        "/api/conversations/a.b/messages",
        "/api/conversations/%2e%2e/files",
        "/api/conversations/..%5C..%5Cx/files/meta.json",
        "/api/runs/%2e%2e/files",
        "/api/runs?conversation_id=../x",
    ],
)
def test_path_traversal_rejected(app_main, multiuser, path) -> None:  # noqa: ANN001
    owner = _owner(app_main, multiuser)
    member = _member(app_main, multiuser, owner, "m@example.com")
    assert member.get(path).status_code in (400, 404)
    r = member.post("/api/chat/cancel", json={"conversation_id": "../../x"})
    assert r.status_code == 400
    r = member.post("/api/run-symbol", json={"code": "/etc/passwd"})
    assert r.status_code == 400


def test_disabled_member_is_logged_out(app_main, multiuser) -> None:  # noqa: ANN001
    owner = _owner(app_main, multiuser)
    member = _member(app_main, multiuser, owner, "m@example.com")
    uid = next(u["id"] for u in owner.get("/api/admin/users").json()["users"] if u["role"] == "member")
    assert member.get("/api/holdings").status_code == 200
    r = owner.patch(f"/api/admin/users/{uid}", json={"status": "disabled"})
    assert r.status_code == 200 and r.json()["user"]["status"] == "disabled"
    assert member.get("/api/holdings").status_code == 401
    assert member.get("/api/auth/me").json()["authenticated"] is False
    assert owner.patch("/api/admin/users/owner", json={"status": "disabled"}).status_code == 400
    assert owner.patch(f"/api/admin/users/{uid}", json={"status": "active"}).status_code == 200
    assert member.get("/api/holdings").status_code == 200


def test_forged_or_foreign_session_rejected(app_main, multiuser) -> None:  # noqa: ANN001
    from luckycat import auth as luckycat_auth

    c = _client(app_main)
    # 签名对、但账号不存在的会话不认
    ghost = luckycat_auth.issue_session("ghost@example.com", user_id="u" + "9" * 16, role="member")
    c.cookies.set(luckycat_auth.COOKIE_NAME, ghost)
    assert c.get("/api/holdings").status_code == 401
    # 改 payload 冒充站长：签名对不上
    body, sig = ghost.rsplit(".", 1)
    forged = luckycat_auth._b64url(b'{"u":"x","uid":"owner","exp":99999999999}') + "." + sig
    c.cookies.set(luckycat_auth.COOKIE_NAME, forged)
    assert c.get("/api/holdings").status_code == 401


def test_password_login_is_owner(app_main, multiuser, monkeypatch) -> None:  # noqa: ANN001
    monkeypatch.setenv("LUCKYCAT_AUTH_USER", "boss")
    monkeypatch.setenv("LUCKYCAT_AUTH_PASSWORD", "pw-for-test")
    c = _client(app_main)
    assert c.post("/api/auth/login", json={"username": "boss", "password": "bad"}).status_code == 401
    assert c.post("/api/auth/login", json={"username": "boss", "password": "pw-for-test"}).status_code == 200
    me = c.get("/api/auth/me").json()
    assert me["role"] == "owner" and me["methods"] == {"email": True, "password": True, "guest": True}
    assert c.get("/api/admin/users").status_code == 200


def test_websocket_requires_login_and_is_scoped(app_main, multiuser) -> None:  # noqa: ANN001
    owner = _owner(app_main, multiuser)
    alice = _member(app_main, multiuser, owner, "alice@example.com")
    alice.put("/api/portfolio/positions", json={"code": "600519", "shares": 100, "cost": 1500})

    anon = _client(app_main)
    with pytest.raises(WebSocketDisconnect):
        with anon.websocket_connect("/ws"):
            pass
    # 别的网站的页面带着 Cookie 连进来也不行
    with pytest.raises(WebSocketDisconnect):
        with alice.websocket_connect("/ws", headers={"origin": "https://evil.example"}):
            pass

    with alice.websocket_connect("/ws") as ws:
        assert ws.receive_json()["type"] == "status"
        holdings = ws.receive_json()
        assert holdings["type"] == "holdings"
        assert [p["code"] for p in holdings["data"]["positions"]] == ["600519.SH"]
        assert set(app_main._clients.values()) == {
            u["id"] for u in owner.get("/api/admin/users").json()["users"] if u["role"] == "member"
        }


def test_broadcast_only_reaches_own_connections(app_main, multiuser) -> None:  # noqa: ANN001
    class FakeWs:
        def __init__(self) -> None:
            self.got: list[str] = []

        async def send_text(self, text: str) -> None:
            self.got.append(text)

    a, b, o = FakeWs(), FakeWs(), FakeWs()
    ida, idb = "u" + "a" * 16, "u" + "b" * 16
    app_main._clients.update({a: ida, b: idb, o: tenant.OWNER})

    async def go() -> None:
        with tenant.use(ida):
            await app_main._broadcast({"type": "holdings", "data": {"secret": "alice"}})

    asyncio.run(go())
    assert len(a.got) == 1 and "alice" in a.got[0]
    assert b.got == [] and o.got == []
    app_main._clients.clear()


def test_run_in_thread_carries_user(app_main, multiuser) -> None:  # noqa: ANN001
    ida = "u" + "a" * 16

    async def go() -> str:
        with tenant.use(ida):
            return await app_main._run_in_thread(tenant.current_id)

    tenant.set_strict(True)
    assert asyncio.run(go()) == ida


def test_strict_mode_on_while_serving(app_main, multiuser) -> None:  # noqa: ANN001
    assert tenant.is_strict() is False
    with TestClient(app_main.app) as c:
        assert tenant.is_strict() is True
        _login(c, multiuser, "owner@example.com")
        assert c.get("/api/holdings").status_code == 200
        assert c.get("/api/status").status_code == 200
        assert c.get("/api/watch/status").status_code == 200
        assert c.get("/api/conversations").status_code == 200
    assert tenant.is_strict() is False


def test_chat_and_pipeline_run_inside_the_members_space(app_main, multiuser, monkeypatch, tmp_path) -> None:  # noqa: ANN001
    """对话（落盘线程）和持仓复盘（并行流水线）在严格模式下跑完，产物只进该用户目录。"""
    import a_share_data.realtime as realtime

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
    with TestClient(app_main.app):
        assert tenant.is_strict() is True
        owner = _owner(app_main, multiuser)
        alice = _member(app_main, multiuser, owner, "alice@example.com")
        alice.put(
            "/api/portfolio/positions",
            json={"code": "600519", "shares": 100, "cost": 8, "name": "茅台"},
        )
        # 对话：落盘线程（RunRecorder）
        r = alice.post("/api/chat", json={"message": "你是谁", "mode": "dry_run"})
        assert r.status_code == 200, r.text
        cid, run_id = r.json()["conversation_id"], r.json()["run_id"]
        # 持仓复盘：并行流水线
        r = alice.post("/api/run-portfolio", json={"mode": "dry_run"})
        assert r.status_code == 200, r.text
        assert not r.json().get("errors"), r.json().get("errors")

        assert alice.get(f"/api/conversations/{cid}/messages").json()["messages"]
        assert alice.get(f"/api/runs/{run_id}").status_code == 200
        assert "600519.SH" in str(alice.get("/api/signals").json())
        assert alice.get("/api/pipeline/latest").json().get("empty") is not True
        assert owner.get(f"/api/conversations/{cid}/messages").json()["messages"] == []
        assert owner.get(f"/api/runs/{run_id}").status_code == 404
        assert owner.get("/api/pipeline/latest").json() == {"empty": True}
        assert "600519.SH" not in str(owner.get("/api/signals").json())
        assert alice.get("/api/status").json()["running"] is False

    alice_dirs = list((tmp_path / "tenants").iterdir())
    assert len(alice_dirs) == 1
    assert list((alice_dirs[0] / "docs" / "signals" / "600519_SH").glob("*.json"))
    leaked = [p for p in (tmp_path / "owner").rglob("*") if p.is_file() and p.name != ".gitignore"]
    assert leaked == []


def test_mail_text_has_real_line_breaks(app_main, multiuser) -> None:  # noqa: ANN001
    c = _client(app_main)
    c.post("/api/auth/email/code", json={"email": "owner@example.com"})
    c.post("/api/auth/invite-request", json={"email": "new@example.com", "message": "hi"})
    for mail in multiuser:
        assert "\\n" not in mail["text"]
        assert "\n" in mail["text"]
