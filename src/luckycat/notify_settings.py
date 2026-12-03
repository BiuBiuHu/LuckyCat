"""通知渠道设置（微信）：UI 可写，不进 git。

优先级：环境变量 > internal/notify/wechat.json 覆盖。
GET 永不回传完整 Token，仅 hint / 是否已配置。
"""

from __future__ import annotations

import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from . import paths, tenant

TZ = timezone(timedelta(hours=8))
SETTINGS_FILE = "wechat.json"

PROVIDERS = (
    "serverchan",
    "pushplus",
    "wxpusher",
    "wecom_bot",
    "openclaw-weixin",
)

PROVIDER_LABELS = {
    "serverchan": "Server酱",
    "pushplus": "PushPlus",
    "wxpusher": "WxPusher",
    "wecom_bot": "企业微信群机器人",
    "openclaw-weixin": "个人微信（ClawBot 扫码）",
}


def _owner_env(name: str) -> str:
    """环境变量里的推送配置是站长的，其他用户只认自己在设置页填的。"""
    if not tenant.is_owner():
        return ""
    return os.environ.get(name) or ""


def _path() -> Path:
    d = paths.INTERNAL / "notify"
    d.mkdir(parents=True, exist_ok=True)
    return d / SETTINGS_FILE


def _load_file() -> dict[str, Any]:
    path = _path()
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def _save_file(payload: dict[str, Any]) -> None:
    path = _path()
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _mask_token(token: str) -> dict[str, Any]:
    t = (token or "").strip()
    if not t:
        return {"token_set": False, "token_hint": None}
    if len(t) <= 4:
        hint = "****"
    elif t.startswith("http"):
        # webhook：只露域名末段
        hint = "…" + t[-12:]
    else:
        hint = ("*" * max(4, len(t) - 4)) + t[-4:]
    return {"token_set": True, "token_hint": hint}


def load_wechat_overrides() -> dict[str, str]:
    """文件中的覆盖值（可能含 token）；仅服务端内部使用。"""
    raw = _load_file()
    out: dict[str, str] = {}
    for key in ("provider", "token", "uids"):
        v = raw.get(key)
        if isinstance(v, str) and v.strip():
            out[key] = v.strip()
    return out


def effective_wechat() -> dict[str, str]:
    """env 优先，否则文件覆盖。"""
    env_p = _owner_env("WECHAT_PUSH_PROVIDER").strip().lower()
    env_t = _owner_env("WECHAT_PUSH_TOKEN").strip()
    env_u = _owner_env("WECHAT_PUSH_UIDS").strip()
    file_o = load_wechat_overrides()
    provider = env_p or (file_o.get("provider") or "").lower()
    token = env_t or file_o.get("token") or ""
    uids = env_u or file_o.get("uids") or ""
    return {"provider": provider, "token": token, "uids": uids}


def wechat_settings_public(*, owner: str | None = None) -> dict[str, Any]:
    """给前端的安全视图：无完整密钥。"""
    env_p = _owner_env("WECHAT_PUSH_PROVIDER").strip().lower()
    env_t = _owner_env("WECHAT_PUSH_TOKEN").strip()
    file_o = load_wechat_overrides()
    eff = effective_wechat()
    masked = _mask_token(eff["token"])
    claw = _clawbot_public_safe(owner=owner)
    is_claw = eff["provider"] == "openclaw-weixin"
    if is_claw and claw.get("connected"):
        configured = True
        if not masked["token_set"]:
            masked = {
                "token_set": True,
                "token_hint": claw.get("token_hint") or "扫码已连接",
            }
    else:
        configured = bool(eff["provider"] and eff["token"])
    if env_p and env_t and not is_claw:
        source = "env"
    elif env_p or env_t:
        source = "env+override"
    elif is_claw and claw.get("connected"):
        source = "clawbot"
    elif file_o.get("provider") or file_o.get("token"):
        source = "override"
    else:
        source = "none"
    return {
        "ok": True,
        "channel": "wechat",
        "providers": [{"id": p, "label": PROVIDER_LABELS.get(p, p)} for p in PROVIDERS],
        "provider": eff["provider"] or None,
        "provider_label": PROVIDER_LABELS.get(eff["provider"]) if eff["provider"] else None,
        "configured": configured,
        "token_set": masked["token_set"],
        "token_hint": masked["token_hint"],
        "uids": eff["uids"] or "",
        "source": source,
        "env_locked": bool(env_p and env_t),
        "env_provider_set": bool(env_p),
        "env_token_set": bool(env_t),
        "hint": (
            "选择通道并填入 Token/SendKey/Webhook；保存后立即对 API 生效。"
            "个人微信（ClawBot）：扫码连接后，请先在微信里给招财猫发一条消息，"
            "才能推送提醒（用于获取会话 context）。凭据存本机/租户目录，勿提交仓库。"
            "盯盘常驻进程会读同一配置文件。密钥不会在接口中回显。"
        ),
        "disclaimer": "研究信号提醒，非投资建议。Token 仅存本机 internal/notify/，勿提交 git。",
        "uids_label": (
            "收件人（扫码后自动填入，一般无需改）"
            if eff["provider"] == "openclaw-weixin"
            else "WxPusher UIDs（可选）"
        ),
        "uids_placeholder": (
            "扫码登录后自动写入"
            if eff["provider"] == "openclaw-weixin"
            else "UID_xxx,UID_yyy"
        ),
        "clawbot": claw,
        "luckycat_username": claw.get("luckycat_username") or owner,
    }


def _clawbot_public_safe(*, owner: str | None = None) -> dict[str, Any]:
    try:
        from .weixin_clawbot import credentials_public

        return credentials_public(owner=owner)
    except Exception:  # noqa: BLE001
        return {"connected": False}


def save_wechat_settings(
    *,
    provider: str | None,
    token: str | None = None,
    uids: str | None = None,
    clear_token: bool = False,
) -> dict[str, Any]:
    """保存覆盖。token 空字符串且 clear_token=False → 保留原 token。"""
    current = load_wechat_overrides()
    prov = (provider or "").strip().lower()
    if prov and prov not in PROVIDERS:
        # 允许别名归一
        aliases = {
            "server_chan": "serverchan",
            "sct": "serverchan",
            "push_plus": "pushplus",
            "wecom": "wecom_bot",
            "qywx": "wecom_bot",
            "openclaw_weixin": "openclaw-weixin",
            "openclaw": "openclaw-weixin",
            "weixin": "openclaw-weixin",
        }
        prov = aliases.get(prov, prov)
    if prov and prov not in PROVIDERS:
        raise ValueError(f"不支持的 provider: {provider}（可选：{', '.join(PROVIDERS)}）")

    if clear_token:
        current.pop("token", None)
    elif token is not None:
        tok = token.strip()
        if tok:
            # 粗校验：禁止明显占位
            if re.fullmatch(r"[*•·]+", tok):
                raise ValueError("请填入真实 Token，不要用掩码字符")
            current["token"] = tok

    if provider is not None:
        if prov:
            current["provider"] = prov
        else:
            current.pop("provider", None)

    if uids is not None:
        cleaned = ",".join(u.strip() for u in uids.split(",") if u.strip())
        if cleaned:
            current["uids"] = cleaned
        else:
            current.pop("uids", None)

    payload = {
        **current,
        "updated_at": datetime.now(TZ).strftime("%Y-%m-%dT%H:%M:%S%z"),
    }
    _save_file(payload)
    # 不写回 os.environ：避免「文件已更新但进程 env 仍占优」；
    # wechat_provider/token 每次经 effective_wechat() 读 env>文件。
    return wechat_settings_public()


def clear_wechat_overrides() -> dict[str, Any]:
    _save_file({"updated_at": datetime.now(TZ).strftime("%Y-%m-%dT%H:%M:%S%z")})
    # 仅清我们写入的 env（若原本来自文件）
    return wechat_settings_public()
