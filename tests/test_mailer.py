"""发信通道：不触网，httpx 用假的。"""

from __future__ import annotations

import httpx
import pytest

from luckycat import mailer

MAIL_ENV = (
    "LUCKYCAT_MAIL_PROVIDER",
    "EMAIL_SERVICE_URL",
    "EMAIL_SERVICE_BASE_URL",
    "EMAIL_SERVICE_API_KEY",
    "RESEND_API_KEY",
    "MAIL_FROM",
    "SMTP_HOST",
)


@pytest.fixture
def clean_env(monkeypatch):  # noqa: ANN001
    for name in MAIL_ENV:
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


class FakeResp:
    def __init__(self, status: int, data: object) -> None:
        self.status_code = status
        self._data = data

    def json(self) -> object:
        if isinstance(self._data, Exception):
            raise ValueError("not json")
        return self._data


def test_not_configured_by_default(clean_env) -> None:  # noqa: ANN001
    assert mailer.mail_provider() == ""
    assert mailer.mail_configured() is False
    out = mailer.send_mail("a@example.com", "s", "t")
    assert out["ok"] is False


def test_provider_auto_select(clean_env) -> None:  # noqa: ANN001
    clean_env.setenv("SMTP_HOST", "smtp.example.com")
    clean_env.setenv("MAIL_FROM", "招财猫 <noreply@example.com>")
    assert mailer.mail_provider() == "smtp"
    clean_env.setenv("RESEND_API_KEY", "re_test")
    assert mailer.mail_provider() == "resend"
    clean_env.setenv("EMAIL_SERVICE_URL", "https://mail.example.com")
    clean_env.setenv("EMAIL_SERVICE_API_KEY", "key-for-test")
    assert mailer.mail_provider() == "email_service"
    clean_env.setenv("LUCKYCAT_MAIL_PROVIDER", "smtp")
    assert mailer.mail_provider() == "smtp"
    clean_env.setenv("LUCKYCAT_MAIL_PROVIDER", "carrier-pigeon")
    assert mailer.mail_configured() is False


@pytest.mark.parametrize(
    ("base", "expected"),
    [
        ("https://mail.example.com", "https://mail.example.com/api/v1/email/send"),
        ("https://mail.example.com/", "https://mail.example.com/api/v1/email/send"),
        ("https://mail.example.com/api/v1", "https://mail.example.com/api/v1/email/send"),
        ("https://mail.example.com/api", "https://mail.example.com/api/email/send"),
    ],
)
def test_email_service_request(clean_env, base, expected) -> None:  # noqa: ANN001
    clean_env.setenv("EMAIL_SERVICE_URL", base)
    clean_env.setenv("EMAIL_SERVICE_API_KEY", "key-for-test")
    seen: dict = {}

    def fake_post(url, **kwargs):  # noqa: ANN001, ANN003
        seen.update(url=url, **kwargs)
        return FakeResp(200, {"success": True, "messageId": "m1"})

    clean_env.setattr(httpx, "post", fake_post)
    out = mailer.send_mail("a@example.com", "主题", "正文", "<p>正文</p>")
    assert out == {"ok": True, "provider": "email_service", "message_id": "m1"}
    assert seen["url"] == expected
    assert seen["headers"] == {"X-API-Key": "key-for-test"}
    assert seen["json"] == {"to": "a@example.com", "subject": "主题", "text": "正文", "html": "<p>正文</p>"}


def test_email_service_failure_is_scrubbed(clean_env) -> None:  # noqa: ANN001
    clean_env.setenv("EMAIL_SERVICE_URL", "https://mail.example.com")
    clean_env.setenv("EMAIL_SERVICE_API_KEY", "key-for-test")
    # 200 但 success=false（配额超限）也算失败
    clean_env.setattr(
        httpx, "post", lambda url, **kw: FakeResp(200, {"success": False, "error": "quota key-for-test"})
    )
    out = mailer.send_mail("a@example.com", "s", "t")
    assert out["ok"] is False
    assert "key-for-test" not in out["error"]

    def boom(url, **kw):  # noqa: ANN001, ANN003
        raise httpx.ConnectError("cannot reach key-for-test")

    clean_env.setattr(httpx, "post", boom)
    out = mailer.send_mail("a@example.com", "s", "t")
    assert out["ok"] is False
    assert "key-for-test" not in out["error"]


def test_documented_base_url_takes_precedence(clean_env) -> None:  # noqa: ANN001
    clean_env.setenv("EMAIL_SERVICE_URL", "https://old.example.com")
    clean_env.setenv("EMAIL_SERVICE_BASE_URL", "https://mail.example.com/api/v1/")
    clean_env.setenv("EMAIL_SERVICE_API_KEY", "key-for-test")
    assert mailer.mail_provider() == "email_service"
    assert mailer.mail_configured()
    assert mailer._email_service_url() == "https://mail.example.com/api/v1/email/send"
    clean_env.delenv("EMAIL_SERVICE_URL")
    assert mailer.mail_configured()


@pytest.mark.parametrize("status,data", [
    (200, {"success": "false", "messageId": "m1"}),
    (200, {"success": 1, "messageId": "m1"}),
    (200, {"success": True}),
    (200, {"success": True, "messageId": " "}),
    (200, {"success": True, "messageId": 12}),
    (200, [True]),
    (200, ValueError()),
    (302, {"success": True, "messageId": "m1"}),
    (500, {"success": True, "messageId": "m1"}),
])
def test_email_service_rejects_ambiguous_response_without_retry(clean_env, status, data) -> None:  # noqa: ANN001
    clean_env.setenv("EMAIL_SERVICE_BASE_URL", "https://mail.example.com")
    clean_env.setenv("EMAIL_SERVICE_API_KEY", "key-for-test")
    calls = []

    def fake_post(url, **kwargs):  # noqa: ANN001, ANN003
        calls.append(url)
        return FakeResp(status, data)

    clean_env.setattr(httpx, "post", fake_post)
    assert mailer.send_mail("a@example.com", "s", "t")["ok"] is False
    assert len(calls) == 1


def test_resend_request(clean_env) -> None:  # noqa: ANN001
    clean_env.setenv("RESEND_API_KEY", "re_test")
    clean_env.setenv("MAIL_FROM", "招财猫 <noreply@example.com>")
    seen: dict = {}

    def fake_post(url, **kwargs):  # noqa: ANN001, ANN003
        seen.update(url=url, **kwargs)
        return FakeResp(200, {"id": "r1"})

    clean_env.setattr(httpx, "post", fake_post)
    out = mailer.send_mail("a@example.com", "s", "t")
    assert out["ok"] is True and out["provider"] == "resend"
    assert seen["json"]["from"] == "招财猫 <noreply@example.com>"
    assert seen["json"]["to"] == ["a@example.com"]
