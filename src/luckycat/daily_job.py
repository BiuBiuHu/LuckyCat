"""阶段 3 日更：交易日 run_portfolio → 纸面台账 → alerts → 微信/飞书通知。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from .alerts import write_alerts
from .graph import run_portfolio
from .notify import (
    FeishuChannel,
    format_daily_alert_message,
    push_sell_upgrades,
    wechat_configured,
)
from .paper_ledger import write_paper_ledger
from .release_window import record_observation
from .trading_calendar import is_trading_day

TZ = timezone(timedelta(hours=8))


def post_portfolio_artifacts(result: dict[str, Any]) -> dict[str, Any]:
    """任意持仓复盘结束后落台账与告警（CLI / API / cron 共用）。"""
    if result.get("intent") == "out_of_scope":
        return {"ledger": None, "alerts": None, "notify": None}
    ledger = write_paper_ledger(result)
    alerts = write_alerts(result)
    return {"ledger": ledger, "alerts": alerts}


def run_daily(
    *,
    mode: str = "dry_run",
    as_of: str | None = None,
    liquidity_gate: str | None = None,
    force: bool = False,
    notify: bool = True,
    notify_even_if_unchanged: bool = False,
) -> dict[str, Any]:
    day = as_of or datetime.now(TZ).strftime("%Y-%m-%d")
    trading = is_trading_day(day)
    if not trading and not force:
        return {
            "ok": True,
            "skipped": True,
            "reason": f"{day} 非交易日（加 --force 可强跑）",
            "as_of": day,
            "is_trading_day": False,
        }

    result = run_portfolio(
        query="每日持仓复盘（cron）",
        mode=mode,
        as_of=day,
        liquidity_gate=liquidity_gate,
    )
    artifacts = post_portfolio_artifacts(result)
    alert = artifacts.get("alerts") or {}

    notify_result: dict[str, Any] | None = None
    if notify:
        # 微信：仅卖出/减仓新出现或升级（内含同日去重）
        wechat_out = push_sell_upgrades(result)
        feishu_out = None
        # 飞书：保留可选摘要（配置了才发；是否长期保留待用户定）
        should_feishu = bool(alert.get("should_notify")) or notify_even_if_unchanged
        if should_feishu and FeishuChannel().configured():
            text = format_daily_alert_message(
                alert,
                gate=result.get("liquidity_gate"),
            )
            feishu_out = FeishuChannel().send_text(text)
        elif should_feishu and not FeishuChannel().configured() and not wechat_configured():
            feishu_out = {
                "ok": False,
                "skipped": True,
                "reason": "未配置飞书或微信推送",
            }
        notify_result = {
            "ok": True,
            "wechat": wechat_out,
            "feishu": feishu_out,
            "wechat_configured": wechat_configured(),
            "skipped": not wechat_out.get("sent") and not (
                feishu_out and feishu_out.get("ok")
            ),
        }
    else:
        notify_result = {
            "ok": True,
            "skipped": True,
            "reason": "已禁用通知（--no-notify）",
        }

    actions = {
        f"{(v.get('name') or k)}({k})": v.get("action")
        for k, v in (result.get("signals") or {}).items()
    }
    out = {
        "ok": bool(result.get("board_path")),
        "skipped": False,
        "as_of": day,
        "is_trading_day": trading,
        "forced": bool(force and not trading),
        "mode": mode,
        "gate": result.get("liquidity_gate"),
        "gate_note": result.get("gate_note"),
        "board_path": result.get("board_path"),
        "actions": actions,
        "errors": result.get("errors") or [],
        "ledger": artifacts.get("ledger"),
        "alerts": {
            "path": alert.get("path"),
            "should_notify": alert.get("should_notify"),
            "n_changes": alert.get("n_changes"),
            "lines": alert.get("lines"),
        },
        "notify": notify_result,
    }
    try:
        out["release_window"] = record_observation(out)
    except Exception as e:  # noqa: BLE001
        errs = list(out.get("errors") or [])
        errs.append(f"release_window: {e}")
        out["errors"] = errs
    return out


def run_daily_all(**kwargs: Any) -> dict[str, Any]:
    """定时日更：站长照常跑，然后给其他有持仓或关注的用户各跑一遍（数据、提醒、推送各归各）。

    返回值就是站长那一份的结果，另加 `members` 列出其他用户的概况，
    所以调用方（run-daily.sh / systemd）的判断逻辑不用改。
    """
    from . import tenant
    from .accounts import active_tenant_ids
    from .follow_symbols import analysis_universe_codes

    was_strict = tenant.is_strict()
    tenant.set_strict(True)
    try:
        with tenant.use(tenant.OWNER):
            out = run_daily(**kwargs)
        members: list[dict[str, Any]] = []
        if not out.get("skipped"):
            for tenant_id in active_tenant_ids():
                if tenant_id == tenant.OWNER:
                    continue
                try:
                    with tenant.use(tenant_id):
                        if not analysis_universe_codes():
                            members.append({"user": tenant_id, "skipped": True, "reason": "没有持仓或关注"})
                            continue
                        res = run_daily(**kwargs)
                    members.append(
                        {
                            "user": tenant_id,
                            "ok": res.get("ok"),
                            "skipped": bool(res.get("skipped")),
                            "symbols": len(res.get("actions") or {}),
                            "errors": res.get("errors") or [],
                        }
                    )
                except Exception as e:  # noqa: BLE001
                    members.append({"user": tenant_id, "ok": False, "errors": [f"{type(e).__name__}: {str(e)[:200]}"]})
    finally:
        tenant.set_strict(was_strict)
    out["members"] = members
    return out
