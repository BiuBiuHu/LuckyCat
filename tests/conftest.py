"""多用户相关单测的公共夹具。"""

from __future__ import annotations

import pytest


@pytest.fixture
def multiuser(monkeypatch, tmp_path):  # noqa: ANN001
    """开启邮箱登录的隔离环境：站长和其他用户的数据都落在 tmp_path 下，发出的邮件收进 outbox。"""
    from luckycat import accounts, guests, mailer, paths, tenant
    from luckycat.db import engine as db_engine

    for name in (
        "LUCKYCAT_DATABASE_URL",
        "DATABASE_URL",
        "LUCKYCAT_DB",
        "LUCKYCAT_DUAL_WRITE",
        "LUCKYCAT_DB_READ",
        "LUCKYCAT_AUTH_USER",
        "LUCKYCAT_AUTH_PASSWORD",
        "LUCKYCAT_AUTH_PASSWORD_HASH",
        "LUCKYCAT_AUTH_DISABLED",
        "LUCKYCAT_AUTH_ALLOWED_EMAILS",
        "LUCKYCAT_EMAIL_LOGIN",
        "LUCKYCAT_TENANT_STRICT",
        "LUCKYCAT_GUEST_LOGIN",
        "LUCKYCAT_GUEST_TTL_HOURS",
        "LUCKYCAT_GUEST_MAX_PER_DAY",
        "LUCKYCAT_GUEST_LLM_CALLS",
        "LUCKYCAT_GUEST_LLM_CALLS_PER_DAY",
        "WECHAT_PUSH_PROVIDER",
        "WECHAT_PUSH_TOKEN",
        "FEISHU_WEBHOOK",
        "FEISHU_WEBHOOK_URL",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("LUCKYCAT_AUTH_SECRET", "test-secret-not-a-real-one")
    monkeypatch.setenv("LUCKYCAT_AUTH_COOKIE_SECURE", "0")
    monkeypatch.setenv("LUCKYCAT_OWNER_EMAIL", "owner@example.com")
    monkeypatch.setenv("LUCKYCAT_MAIL_PROVIDER", "log")
    monkeypatch.setenv("LUCKYCAT_AUTH_DB_PATH", str(tmp_path / "auth.sqlite"))
    monkeypatch.setenv("LUCKYCAT_TENANTS_DIR", str(tmp_path / "tenants"))

    owner_root = tmp_path / "owner"
    for name, rel in (
        ("CONFIGS", "configs"),
        ("DOCS", "docs"),
        ("INTERNAL", "internal"),
        ("DATA", "data"),
    ):
        monkeypatch.setattr(paths, name, owner_root / rel)

    outbox: list[dict] = []

    def fake_send(to, subject, text, html=None):  # noqa: ANN001
        outbox.append({"to": to, "subject": subject, "text": text, "html": html})
        return {"ok": True, "provider": "test"}

    monkeypatch.setattr(mailer, "send_mail", fake_send)
    db_engine.reset_engine()
    accounts.reset_store()
    guests.reset_cache()
    was_strict = tenant.is_strict()
    yield outbox
    tenant.set_strict(was_strict)
    guests.reset_cache()
    accounts.reset_store()
    db_engine.reset_engine()


@pytest.fixture
def days():
    """2026-11-02 起 40 个工作日（合成交易日）。"""
    from datetime import date

    from market_helpers import weekdays

    return weekdays(date(2026, 11, 2), 40)


@pytest.fixture(autouse=True)
def _no_real_signal_ledger(monkeypatch):
    """单测默认不往仓库 data/ledger 写台账；台账相关用例自己 delenv 并指向 tmp。"""
    monkeypatch.setenv("LUCKYCAT_LEDGER", "off")
