"""游客体验：不注册的临时空间，隔离、限量、到期清除。"""

from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from luckycat import tenant

from test_auth_api import _client, _member, _owner, app_main  # noqa: F401


def _guest(app_main) -> TestClient:  # noqa: ANN001, F811
    c = _client(app_main)
    r = c.post("/api/auth/guest")
    assert r.status_code == 200, r.text
    assert r.json()["role"] == "guest"
    return c


def _guest_dirs(tmp_path) -> list:  # noqa: ANN001
    base = tmp_path / "tenants"
    return sorted(p for p in base.iterdir() if tenant.is_guest(p.name)) if base.exists() else []


def test_guest_gets_a_private_sample_space(app_main, multiuser, tmp_path) -> None:  # noqa: ANN001, F811
    owner = _owner(app_main, multiuser)
    alice = _member(app_main, multiuser, owner, "alice@example.com")
    alice.put("/api/portfolio/positions", json={"code": "000858", "shares": 100, "cost": 120})
    guest = _guest(app_main)

    me = guest.get("/api/auth/me").json()
    assert me["authenticated"] is True and me["role"] == "guest" and me["email"] is None
    assert me["guest"]["llm_left"] == 40 and me["guest"]["expires_at"]

    # 一进来就有示例持仓，可以自己改
    codes = [p["code"] for p in guest.get("/api/holdings").json()["positions"]]
    assert codes == ["600519.SH", "300750.SZ"]
    assert guest.put(
        "/api/portfolio/positions", json={"code": "601318", "shares": 300, "cost": 50}
    ).status_code == 200
    assert guest.post("/api/follow", json={"code": "000001", "name": "平安银行"}).status_code == 200

    # 互相看不到
    assert "601318.SH" not in str(owner.get("/api/holdings").json())
    assert "601318.SH" not in str(alice.get("/api/holdings").json())
    assert "000858.SZ" not in str(guest.get("/api/holdings").json())
    assert "000001.SZ" not in str(alice.get("/api/follow?quotes=false").json())
    other = _guest(app_main)
    assert "601318.SH" not in str(other.get("/api/holdings").json())

    # 数据落在游客自己的目录
    dirs = _guest_dirs(tmp_path)
    assert len(dirs) == 2
    assert sum("601318.SH" in (d / "configs" / "portfolio.yaml").read_text("utf-8") for d in dirs) == 1


def test_guest_cannot_admin_or_configure_push(app_main, multiuser) -> None:  # noqa: ANN001, F811
    guest = _guest(app_main)
    assert guest.get("/api/admin/users").status_code == 403
    assert guest.post("/api/admin/invites", json={}).status_code == 403
    r = guest.put("/api/notify/wechat", json={"provider": "pushplus", "token": "x" * 20})
    assert r.status_code == 403 and r.json()["detail"]["code"] == "GUEST_FORBIDDEN"
    assert guest.post("/api/notify/test", json={"channel": "wechat"}).status_code == 403


def test_same_browser_keeps_its_space(app_main, multiuser, tmp_path) -> None:  # noqa: ANN001, F811
    guest = _guest(app_main)
    guest.put("/api/portfolio/positions", json={"code": "601318", "shares": 300, "cost": 50})
    assert guest.post("/api/auth/guest").status_code == 200
    assert len(_guest_dirs(tmp_path)) == 1
    assert "601318.SH" in str(guest.get("/api/holdings").json())


def test_guest_slots_are_limited(app_main, multiuser, monkeypatch) -> None:  # noqa: ANN001, F811
    from luckycat import guests

    for _ in range(guests.GUEST_MAX_PER_IP_PER_DAY):
        _guest(app_main)
    r = _client(app_main).post("/api/auth/guest")
    assert r.status_code == 429 and r.json()["detail"]["code"] == "GUEST_RATE_LIMIT"

    # 全站名额：换 IP 也不行
    monkeypatch.setenv("LUCKYCAT_GUEST_MAX_PER_DAY", str(guests.GUEST_MAX_PER_IP_PER_DAY))
    r = _client(app_main).post("/api/auth/guest", headers={"cf-connecting-ip": "203.0.113.9"})
    assert r.status_code == 429


def test_guest_login_can_be_switched_off(app_main, multiuser, monkeypatch) -> None:  # noqa: ANN001, F811
    guest = _guest(app_main)
    monkeypatch.setenv("LUCKYCAT_GUEST_LOGIN", "0")
    assert guest.get("/api/holdings").status_code == 401
    c = _client(app_main)
    assert c.get("/api/auth/me").json()["methods"]["guest"] is False
    assert c.post("/api/auth/guest").status_code == 503


def test_expired_guest_is_logged_out_and_purged(app_main, multiuser, tmp_path) -> None:  # noqa: ANN001, F811
    from luckycat import accounts, guests
    from luckycat.db.auth_models import AuthGuest

    guest = _guest(app_main)
    keeper = _guest(app_main)
    assert guest.get("/api/status").status_code == 200 and len(_guest_dirs(tmp_path)) == 2
    # 找出 guest 对应的空间：改它的持仓，再看哪个目录变了
    guest.put("/api/portfolio/positions", json={"code": "601318", "shares": 300, "cost": 50})
    expired_id = next(
        d.name
        for d in _guest_dirs(tmp_path)
        if "601318.SH" in (d / "configs" / "portfolio.yaml").read_text("utf-8")
    )
    with accounts._session() as s:
        row = s.get(AuthGuest, expired_id)
        row.created_at = int(time.time()) - 2 * 86400
        row.expires_at = int(time.time()) - 86400
    guests.reset_cache()

    assert guest.get("/api/holdings").status_code == 401
    assert guest.get("/api/auth/me").json()["authenticated"] is False
    assert keeper.get("/api/holdings").status_code == 200

    assert guests.purge_expired(force=True) == 1
    assert [d.name for d in _guest_dirs(tmp_path)] != [] and expired_id not in [
        d.name for d in _guest_dirs(tmp_path)
    ]
    with accounts._session() as s:
        assert s.get(AuthGuest, expired_id) is None


def test_purge_removes_orphan_guest_dirs_only(multiuser, tmp_path) -> None:  # noqa: ANN001
    from luckycat import guests

    base = tmp_path / "tenants"
    orphan = base / ("g" + "0" * 16)
    member = base / ("u" + "0" * 16)
    for d in (orphan, member):
        (d / "configs").mkdir(parents=True)
    live = guests.create_guest(ip="198.51.100.1")
    guests.purge_expired(force=True)
    assert not orphan.exists()
    assert member.exists() and (base / live["id"]).exists()


def test_guest_model_calls_are_capped(multiuser, monkeypatch) -> None:  # noqa: ANN001
    """游客用的是站长的 Key：每人有上限，全体游客每天也有上限，用完就当没有模型。"""
    from luckycat import guests, llm_client

    monkeypatch.setenv("LLM_API_KEY", "test-key-not-real")
    monkeypatch.setenv("LLM_API_KEY_DS", "test-key-not-real")
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("LLM_BASE_URL", raising=False)
    monkeypatch.setenv("LUCKYCAT_GUEST_LLM_CALLS", "2")
    monkeypatch.setenv("LUCKYCAT_GUEST_LLM_CALLS_PER_DAY", "3")
    tenant.set_strict(True)
    a = guests.create_guest(ip="198.51.100.1")["id"]
    b = guests.create_guest(ip="198.51.100.2")["id"]

    with tenant.use(a):
        assert llm_client.llm_ready() is True
        assert llm_client._call_config()["api_key"] == "test-key-not-real"
        assert llm_client._call_config()["ready"] is True
        assert llm_client.llm_ready() is False
        assert llm_client.llm_config()["api_key"] == ""
        with pytest.raises(RuntimeError, match="游客的模型体验次数用完了"):
            llm_client._call_config()
        with pytest.raises(RuntimeError, match="游客的模型体验次数用完了"):
            llm_client.chat_text(system="s", user="u")
    assert guests.get_guest(a)["llm_calls"] == 2

    with tenant.use(b):
        assert guests.get_guest(b)["llm_left"] == 1  # 每天合计 3 次，A 用掉了 2 次
        assert llm_client._call_config()["ready"] is True
        assert llm_client.llm_ready() is False
    assert guests.get_guest(b)["llm_calls"] == 1

    # 站长和注册用户不受游客额度影响
    with tenant.use(tenant.OWNER):
        assert llm_client.llm_ready() is True
        assert llm_client._call_config()["api_key"] == "test-key-not-real"
    with tenant.use("u" + "a" * 16):
        assert llm_client._call_config()["ready"] is True

    # 不知道是谁（严格模式下没有上下文）就不放行
    with pytest.raises(tenant.TenantContextMissing):
        llm_client.llm_config()


def test_guest_model_calls_can_be_disabled(multiuser, monkeypatch) -> None:  # noqa: ANN001
    from luckycat import guests, llm_client

    monkeypatch.setenv("LLM_API_KEY", "test-key-not-real")
    monkeypatch.setenv("LLM_API_KEY_DS", "test-key-not-real")
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("LLM_BASE_URL", raising=False)
    monkeypatch.setenv("LUCKYCAT_GUEST_LLM_CALLS", "0")
    gid = guests.create_guest()["id"]
    with tenant.use(gid):
        assert llm_client.llm_ready() is False
        assert guests.llm_charge(gid) is False


def test_guests_are_not_in_scheduled_jobs(multiuser) -> None:  # noqa: ANN001
    from luckycat import accounts, guests

    guests.create_guest()
    assert accounts.active_tenant_ids() == [tenant.OWNER]


def test_guest_session_role_comes_from_id(multiuser) -> None:  # noqa: ANN001
    from luckycat import auth

    gid = tenant.new_guest_id()
    # 即使有人把角色字段改成 owner，角色仍由 id 决定
    token = auth.issue_session("游客", user_id=gid, role="owner", ttl_s=60)
    session = auth.parse_session(token)
    assert session["role"] == "guest" and session["user_id"] == gid


def test_guest_mode_follows_email_login_by_default(multiuser, monkeypatch) -> None:  # noqa: ANN001
    from luckycat import auth

    assert auth.guest_login_enabled() is True
    monkeypatch.setenv("LUCKYCAT_EMAIL_LOGIN", "0")
    assert auth.guest_login_enabled() is False
    # 只有密码登录时，要显式打开
    monkeypatch.setenv("LUCKYCAT_AUTH_USER", "boss")
    monkeypatch.setenv("LUCKYCAT_AUTH_PASSWORD", "pw-for-test")
    assert auth.guest_login_enabled() is False
    monkeypatch.setenv("LUCKYCAT_GUEST_LOGIN", "1")
    assert auth.guest_login_enabled() is True


def test_strict_mode_on_when_only_guest_and_password(app_main, multiuser, monkeypatch) -> None:  # noqa: ANN001, F811
    monkeypatch.setenv("LUCKYCAT_EMAIL_LOGIN", "0")
    monkeypatch.setenv("LUCKYCAT_AUTH_USER", "boss")
    monkeypatch.setenv("LUCKYCAT_AUTH_PASSWORD", "pw-for-test")
    monkeypatch.setenv("LUCKYCAT_GUEST_LOGIN", "1")
    with TestClient(app_main.app) as c:
        assert tenant.is_strict() is True
        assert c.post("/api/auth/guest").status_code == 200
        assert [p["code"] for p in c.get("/api/holdings").json()["positions"]] == [
            "600519.SH",
            "300750.SZ",
        ]


def test_guest_chat_and_run_stay_in_guest_space(app_main, multiuser, monkeypatch, tmp_path) -> None:  # noqa: ANN001, F811
    """游客的对话和复盘在严格模式下跑完，产物只进游客目录。"""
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
        owner = _owner(app_main, multiuser)
        guest = _guest(app_main)
        r = guest.post("/api/chat", json={"message": "你是谁", "mode": "dry_run"})
        assert r.status_code == 200, r.text
        cid = r.json()["conversation_id"]
        r = guest.post("/api/run-portfolio", json={"mode": "dry_run"})
        assert r.status_code == 200, r.text
        assert not r.json().get("errors"), r.json().get("errors")
        assert guest.get(f"/api/conversations/{cid}/messages").json()["messages"]
        assert "600519.SH" in str(guest.get("/api/signals").json())
        assert owner.get(f"/api/conversations/{cid}/messages").json()["messages"] == []
        assert owner.get("/api/pipeline/latest").json() == {"empty": True}

    dirs = _guest_dirs(tmp_path)
    assert len(dirs) == 1
    assert list((dirs[0] / "docs" / "signals" / "600519_SH").glob("*.json"))
    leaked = [p for p in (tmp_path / "owner").rglob("*") if p.is_file() and p.name != ".gitignore"]
    assert leaked == []


def test_quota_message_is_not_missing_key(multiuser, monkeypatch) -> None:  # noqa: ANN001
    """额度用完时说的是「次数用完了」，不是「没配 Key」。"""
    from luckycat import guests, llm_client

    monkeypatch.setenv("LLM_API_KEY", "test-key-not-real")
    monkeypatch.setenv("LLM_API_KEY_DS", "test-key-not-real")
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("LLM_BASE_URL", raising=False)
    monkeypatch.setenv("LUCKYCAT_GUEST_LLM_CALLS", "1")
    gid = guests.create_guest()["id"]
    with tenant.use(gid):
        assert llm_client.not_ready_message("没配") == "没配"  # 还有额度时不误报
        assert guests.llm_charge(gid) is True
        assert llm_client.not_ready_message("没配") == guests.QUOTA_MESSAGE
    with tenant.use(tenant.OWNER):
        assert llm_client.not_ready_message("没配") == "没配"
