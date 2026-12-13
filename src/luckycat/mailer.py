"""发邮件：登录验证码、邀请码申请通知。

通道（`LUCKYCAT_MAIL_PROVIDER`，不填则按已配置的环境变量自动选）：

- `email_service`：自建邮件服务（安拍那套，底层 Resend）。`EMAIL_SERVICE_BASE_URL` + `EMAIL_SERVICE_API_KEY`（兼容旧 `EMAIL_SERVICE_URL`）
- `resend`：直连 Resend。`RESEND_API_KEY` + `MAIL_FROM`
- `smtp`：`SMTP_HOST` / `SMTP_PORT` / `SMTP_USER` / `SMTP_PASSWORD` + `MAIL_FROM`
- `log`：只打到进程日志，本地调试用，线上不要开（验证码会进日志）

密钥只读环境变量，不写日志、不出现在返回值里。
"""

from __future__ import annotations

import logging
import os
import re
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr, parseaddr
from typing import Any

import httpx

logger = logging.getLogger("luckycat.mail")

PROVIDERS = ("email_service", "resend", "smtp", "log")
_TIMEOUT_S = 10.0


def _env(name: str) -> str:
    return (os.environ.get(name) or "").strip()


def _email_service_base() -> str:
    return _env("EMAIL_SERVICE_BASE_URL") or _env("EMAIL_SERVICE_URL")


def mail_provider() -> str:
    explicit = _env("LUCKYCAT_MAIL_PROVIDER").lower()
    if explicit:
        return explicit if explicit in PROVIDERS else ""
    if _email_service_base() and _env("EMAIL_SERVICE_API_KEY"):
        return "email_service"
    if _env("RESEND_API_KEY") and _env("MAIL_FROM"):
        return "resend"
    if _env("SMTP_HOST") and _env("MAIL_FROM"):
        return "smtp"
    return ""


def mail_configured() -> bool:
    provider = mail_provider()
    if provider == "email_service":
        return bool(_email_service_base() and _env("EMAIL_SERVICE_API_KEY"))
    if provider == "resend":
        return bool(_env("RESEND_API_KEY") and _env("MAIL_FROM"))
    if provider == "smtp":
        return bool(_env("SMTP_HOST") and _env("MAIL_FROM"))
    return provider == "log"


def _scrub(text: str) -> str:
    out = text
    for name in ("EMAIL_SERVICE_API_KEY", "RESEND_API_KEY", "SMTP_PASSWORD"):
        secret = _env(name)
        if secret:
            out = out.replace(secret, "***")
    return out[:300]


def _email_service_url() -> str:
    base = _email_service_base().rstrip("/")
    if not re.search(r"/api(/v\d+)?$", base):
        base = f"{base}/api/v1"
    return f"{base}/email/send"


def _send_email_service(to: str, subject: str, text: str, html: str | None) -> dict[str, Any]:
    body: dict[str, Any] = {"to": to, "subject": subject, "text": text}
    if html:
        body["html"] = html
    resp = httpx.post(
        _email_service_url(),
        json=body,
        headers={"X-API-Key": _env("EMAIL_SERVICE_API_KEY")},
        timeout=_TIMEOUT_S,
    )
    try:
        data = resp.json()
    except ValueError:
        data = {}
    # 这个服务在配额超限等情况下也可能回 200 + success=false
    if not 200 <= resp.status_code < 300 or not (isinstance(data, dict) and data.get("success") is True):
        detail = (data.get("error") or data.get("message")) if isinstance(data, dict) else None
        return {"ok": False, "error": _scrub(f"HTTP {resp.status_code}: {detail or '发送失败'}")}
    message_id = data.get("messageId")
    if not isinstance(message_id, str) or not message_id.strip():
        return {"ok": False, "error": "邮件服务返回缺少有效 messageId，请核对发送结果"}
    return {"ok": True, "message_id": message_id}


def _send_resend(to: str, subject: str, text: str, html: str | None) -> dict[str, Any]:
    body: dict[str, Any] = {
        "from": _env("MAIL_FROM"),
        "to": [to],
        "subject": subject,
        "text": text,
    }
    if html:
        body["html"] = html
    resp = httpx.post(
        "https://api.resend.com/emails",
        json=body,
        headers={"Authorization": f"Bearer {_env('RESEND_API_KEY')}"},
        timeout=_TIMEOUT_S,
    )
    try:
        data = resp.json()
    except ValueError:
        data = {}
    if resp.status_code >= 400:
        detail = data.get("message") if isinstance(data, dict) else None
        return {"ok": False, "error": _scrub(f"HTTP {resp.status_code}: {detail or '发送失败'}")}
    return {"ok": True, "message_id": data.get("id") if isinstance(data, dict) else None}


def _send_smtp(to: str, subject: str, text: str, html: str | None) -> dict[str, Any]:
    host = _env("SMTP_HOST")
    port = int(_env("SMTP_PORT") or "465")
    user = _env("SMTP_USER")
    password = _env("SMTP_PASSWORD")
    name, addr = parseaddr(_env("MAIL_FROM"))
    msg = EmailMessage()
    msg["From"] = formataddr((name, addr)) if name else addr
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(text)
    if html:
        msg.add_alternative(html, subtype="html")
    context = ssl.create_default_context()
    if port == 465:
        client: smtplib.SMTP = smtplib.SMTP_SSL(host, port, timeout=_TIMEOUT_S, context=context)
    else:
        client = smtplib.SMTP(host, port, timeout=_TIMEOUT_S)
    with client:
        if port != 465:
            client.starttls(context=context)
        if user:
            client.login(user, password)
        client.send_message(msg)
    return {"ok": True}


def send_mail(to: str, subject: str, text: str, html: str | None = None) -> dict[str, Any]:
    """发一封邮件。不抛异常；失败时 ok=False 并带已脱敏的原因。"""
    provider = mail_provider()
    if not mail_configured():
        return {"ok": False, "skipped": True, "provider": provider or None, "error": "邮件通道未配置"}
    try:
        if provider == "email_service":
            out = _send_email_service(to, subject, text, html)
        elif provider == "resend":
            out = _send_resend(to, subject, text, html)
        elif provider == "smtp":
            out = _send_smtp(to, subject, text, html)
        else:
            logger.warning("[mail:log] to=%s subject=%s\n%s", to, subject, text)
            out = {"ok": True}
    except Exception as e:  # noqa: BLE001
        out = {"ok": False, "error": _scrub(f"{type(e).__name__}: {e}")}
    out["provider"] = provider
    if not out.get("ok"):
        logger.warning("mail send failed via %s: %s", provider, out.get("error"))
    return out
