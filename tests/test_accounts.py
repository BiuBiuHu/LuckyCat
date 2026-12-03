"""账号：验证码、邀请门槛、限流、邀请码申请。"""

from __future__ import annotations

import pytest

from luckycat import accounts, tenant
from luckycat.accounts import AuthError


class Clock:
    def __init__(self) -> None:
        self.t = 1_800_000_000

    def __call__(self) -> int:
        return self.t

    def tick(self, seconds: int) -> None:
        self.t += seconds


@pytest.fixture
def clock(multiuser, monkeypatch):  # noqa: ANN001
    c = Clock()
    monkeypatch.setattr(accounts, "_now", c)
    return c


def _code_for(email: str, **kwargs) -> str:  # noqa: ANN003
    return accounts.issue_login_code(email, **kwargs)["code"]


def test_owner_email_logs_in_as_owner_without_invite(clock) -> None:  # noqa: ANN001
    issued = accounts.issue_login_code("Owner@Example.com ")
    assert issued["email"] == "owner@example.com"
    assert issued["is_new"] is False
    assert len(issued["code"]) == 6 and issued["code"].isdigit()
    user = accounts.login_with_code("owner@example.com", issued["code"])
    assert user["id"] == tenant.OWNER
    assert user["role"] == "owner"


def test_stranger_gets_no_code_without_invite(clock) -> None:  # noqa: ANN001
    with pytest.raises(AuthError) as e:
        accounts.issue_login_code("stranger@example.com")
    assert e.value.code == "AUTH_INVITE_REQUIRED"
    assert e.value.status == 403
    with pytest.raises(AuthError) as e:
        accounts.issue_login_code("stranger@example.com", invite_code="NOPE1234")
    assert e.value.code == "AUTH_INVITE_INVALID"


def test_invite_code_registers_once(clock) -> None:  # noqa: ANN001
    invite = accounts.create_invite(note="给朋友")
    code = _code_for("friend@example.com", invite_code=invite["code"].lower())
    user = accounts.login_with_code("friend@example.com", code, invite_code=invite["code"])
    assert user["is_new"] is True
    assert user["role"] == "member"
    assert tenant.valid_id(user["id"]) and user["id"] != tenant.OWNER
    assert accounts.list_invites()[0]["state"] == "used"

    # 同一个码不能再注册第二个人
    with pytest.raises(AuthError) as e:
        accounts.issue_login_code("other@example.com", invite_code=invite["code"])
    assert e.value.code == "AUTH_INVITE_INVALID"

    # 已注册的人之后登录不再需要邀请码
    clock.tick(61)
    again = accounts.login_with_code("friend@example.com", _code_for("friend@example.com"))
    assert again["id"] == user["id"]
    assert again["is_new"] is False


def test_invite_consumed_only_on_successful_login(clock) -> None:  # noqa: ANN001
    invite = accounts.create_invite()
    _code_for("friend@example.com", invite_code=invite["code"])
    assert accounts.list_invites()[0]["used_count"] == 0
    with pytest.raises(AuthError):
        accounts.login_with_code("friend@example.com", "000000x", invite_code=invite["code"])
    assert accounts.list_invites()[0]["used_count"] == 0
    assert accounts.list_users() == []


def test_email_bound_invite_and_allowlist(clock, monkeypatch) -> None:  # noqa: ANN001
    invite = accounts.create_invite(email="Bound@Example.com")
    assert invite["email"] == "bound@example.com"
    # 绑定邮箱的邀请：本人不用填码
    user = accounts.login_with_code("bound@example.com", _code_for("bound@example.com"))
    assert user["role"] == "member"
    # 别的邮箱拿这个码没用
    other = accounts.create_invite(email="x@example.com")
    with pytest.raises(AuthError):
        accounts.issue_login_code("y@example.com", invite_code=other["code"])

    monkeypatch.setenv("LUCKYCAT_AUTH_ALLOWED_EMAILS", "vip@example.com, second@example.com")
    vip = accounts.login_with_code("vip@example.com", _code_for("vip@example.com"))
    assert vip["role"] == "member"


def test_revoked_and_expired_invites_rejected(clock) -> None:  # noqa: ANN001
    revoked = accounts.create_invite()
    accounts.revoke_invite(revoked["code"])
    with pytest.raises(AuthError):
        accounts.issue_login_code("a@example.com", invite_code=revoked["code"])
    expiring = accounts.create_invite(expires_days=1)
    clock.tick(86400 + 1)
    with pytest.raises(AuthError):
        accounts.issue_login_code("a@example.com", invite_code=expiring["code"])


def test_code_expiry_attempts_and_single_use(clock) -> None:  # noqa: ANN001
    code = _code_for("owner@example.com")
    wrong = "000000" if code != "000000" else "111111"
    for _ in range(accounts.CODE_MAX_ATTEMPTS):
        with pytest.raises(AuthError) as e:
            accounts.login_with_code("owner@example.com", wrong)
        assert e.value.code == "AUTH_INVALID_CODE"
    # 试满 5 次后，正确的验证码也作废
    with pytest.raises(AuthError) as e:
        accounts.login_with_code("owner@example.com", code)
    assert e.value.code == "AUTH_CODE_ATTEMPTS"

    clock.tick(61)
    code = _code_for("owner@example.com")
    clock.tick(accounts.CODE_TTL_S + 1)
    with pytest.raises(AuthError):
        accounts.login_with_code("owner@example.com", code)

    code = _code_for("owner@example.com")
    accounts.login_with_code("owner@example.com", code)
    with pytest.raises(AuthError):
        accounts.login_with_code("owner@example.com", code)  # 用过即废


def test_only_latest_code_is_valid(clock) -> None:  # noqa: ANN001
    first = _code_for("owner@example.com")
    clock.tick(61)
    second = _code_for("owner@example.com")
    if first != second:
        with pytest.raises(AuthError):
            accounts.login_with_code("owner@example.com", first)
    accounts.login_with_code("owner@example.com", second)


def test_send_rate_limits(clock, monkeypatch) -> None:  # noqa: ANN001
    _code_for("owner@example.com", ip="1.1.1.1")
    with pytest.raises(AuthError) as e:
        accounts.issue_login_code("owner@example.com", ip="1.1.1.1")
    assert e.value.code == "AUTH_COOLDOWN"
    assert e.value.status == 429
    assert 0 < e.value.extra["retry_after"] <= accounts.SEND_COOLDOWN_S

    for _ in range(accounts.SEND_MAX_PER_EMAIL_PER_DAY - 1):
        clock.tick(61)
        _code_for("owner@example.com", ip="1.1.1.1")
    clock.tick(61)
    with pytest.raises(AuthError) as e:
        accounts.issue_login_code("owner@example.com", ip="1.1.1.1")
    assert e.value.code == "AUTH_RATE_LIMIT"

    # 全站每日上限
    monkeypatch.setenv("LUCKYCAT_AUTH_MAX_CODES_PER_DAY", "1")
    monkeypatch.setenv("LUCKYCAT_AUTH_ALLOWED_EMAILS", "z@example.com")
    with pytest.raises(AuthError) as e:
        accounts.issue_login_code("z@example.com", ip="2.2.2.2")
    assert e.value.code == "AUTH_RATE_LIMIT"


def test_codes_stored_hashed(clock) -> None:  # noqa: ANN001
    import sqlite3

    code = _code_for("owner@example.com")
    con = sqlite3.connect(accounts.auth_db_path())
    rows = con.execute("SELECT code_hash FROM auth_login_codes").fetchall()
    con.close()
    assert len(rows) == 1
    assert len(rows[0][0]) == 64
    assert code not in rows[0][0]


def test_disabled_user_cannot_login_and_owner_cannot_be_disabled(clock) -> None:  # noqa: ANN001
    invite = accounts.create_invite()
    user = accounts.login_with_code(
        "friend@example.com",
        _code_for("friend@example.com", invite_code=invite["code"]),
        invite_code=invite["code"],
    )
    owner = accounts.login_with_code("owner@example.com", _code_for("owner@example.com"))
    accounts.set_user_status(user["id"], "disabled")
    assert accounts.get_user_cached(user["id"])["status"] == "disabled"
    clock.tick(61)
    with pytest.raises(AuthError) as e:
        accounts.issue_login_code("friend@example.com")
    assert e.value.code == "AUTH_DISABLED"
    with pytest.raises(AuthError):
        accounts.set_user_status(owner["id"], "disabled")
    assert accounts.active_tenant_ids() == [tenant.OWNER]
    accounts.set_user_status(user["id"], "active")
    assert accounts.active_tenant_ids() == [tenant.OWNER, user["id"]]


def test_invite_request_flow(clock) -> None:  # noqa: ANN001
    req = accounts.create_invite_request("New@Example.com", "  想试试  ", ip="3.3.3.3")
    assert req["created"] is True and req["status"] == "pending"
    assert req["message"] == "想试试"
    # 重复申请不重复登记
    assert accounts.create_invite_request("new@example.com", ip="3.3.3.3")["created"] is False
    assert len(accounts.list_invite_requests("pending")) == 1

    # 批准前仍然拿不到验证码
    with pytest.raises(AuthError):
        accounts.issue_login_code("new@example.com")

    out = accounts.resolve_invite_request(req["id"], approve=True, handled_by="owner")
    assert out["status"] == "approved"
    assert out["invite"]["email"] == "new@example.com"
    with pytest.raises(AuthError) as e:
        accounts.resolve_invite_request(req["id"], approve=False)
    assert e.value.code == "AUTH_REQUEST_HANDLED"

    # 批准后直接用邮箱登录，不用填码
    user = accounts.login_with_code("new@example.com", _code_for("new@example.com"))
    assert user["role"] == "member" and user["is_new"] is True
    with pytest.raises(AuthError) as e:
        accounts.create_invite_request("new@example.com")
    assert e.value.code == "AUTH_ALREADY_REGISTERED"


def test_invite_request_reject_and_rate_limit(clock) -> None:  # noqa: ANN001
    req = accounts.create_invite_request("no@example.com", ip="4.4.4.4")
    out = accounts.resolve_invite_request(req["id"], approve=False)
    assert out["status"] == "rejected" and out["invite"] is None
    with pytest.raises(AuthError):
        accounts.issue_login_code("no@example.com")
    for i in range(accounts.REQUEST_MAX_PER_IP_PER_DAY - 1):
        accounts.create_invite_request(f"p{i}@example.com", ip="4.4.4.4")
    with pytest.raises(AuthError) as e:
        accounts.create_invite_request("over@example.com", ip="4.4.4.4")
    assert e.value.code == "AUTH_RATE_LIMIT"


@pytest.mark.parametrize("bad", ["", "nope", "a@b", "a b@c.com", "x" * 250 + "@example.com", "a@b.com\nBcc: x@y.com"])
def test_invalid_email_rejected(clock, bad) -> None:  # noqa: ANN001
    with pytest.raises(AuthError) as e:
        accounts.issue_login_code(bad)
    assert e.value.code == "AUTH_INVALID_EMAIL"


def test_owner_can_change_login_email(clock, monkeypatch) -> None:  # noqa: ANN001
    accounts.login_with_code("owner@example.com", _code_for("owner@example.com"))
    monkeypatch.setenv("LUCKYCAT_OWNER_EMAIL", "new-owner@example.com")
    user = accounts.login_with_code("new-owner@example.com", _code_for("new-owner@example.com"))
    assert user["id"] == tenant.OWNER and user["email"] == "new-owner@example.com"
    # 旧邮箱不再是站长，也没被邀请
    with pytest.raises(AuthError):
        accounts.issue_login_code("owner@example.com")


def test_new_member_gets_empty_workspace(clock, tmp_path) -> None:  # noqa: ANN001
    invite = accounts.create_invite()
    user = accounts.login_with_code(
        "friend@example.com",
        _code_for("friend@example.com", invite_code=invite["code"]),
        invite_code=invite["code"],
    )
    root = tmp_path / "tenants" / user["id"]
    assert (root / "configs" / "portfolio.yaml").is_file()
    from luckycat import portfolio_view as pv

    with tenant.use(user["id"]):
        assert pv.load_portfolio()["positions"] == []
