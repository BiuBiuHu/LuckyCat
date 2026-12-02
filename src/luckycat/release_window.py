"""opc release-gated：3 个交易日观察窗口证据落盘。"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from . import paths
from .trading_calendar import is_trading_day

# Any used in db_write callback typing below

TZ = timezone(timedelta(hours=8))
TARGET_DAYS = 3


def window_dir() -> Path:
    p = paths.INTERNAL / "release-window"
    p.mkdir(parents=True, exist_ok=True)
    return p


def window_state_path() -> Path:
    return window_dir() / "state.json"


def _empty_window_state() -> dict[str, Any]:
    return {
        "target_trading_days": TARGET_DAYS,
        "started_at": None,
        "days": [],
        "complete": False,
    }


def _load_window_state_files() -> dict[str, Any]:
    p = window_state_path()
    if not p.exists():
        return _empty_window_state()
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return _empty_window_state()


def load_window_state() -> dict[str, Any]:
    from .db import repos as db_repos
    from .db.safe import db_read

    row = db_read(lambda s: db_repos.load_release_window_state(s), default=None)
    if row is not None:
        return row
    return _load_window_state_files()


def record_observation(daily_result: dict[str, Any]) -> dict[str, Any]:
    """每次成功日更写入一日观察证据；跳过非交易日 skip。"""
    if daily_result.get("skipped"):
        return load_window_state()

    as_of = daily_result.get("as_of") or datetime.now(TZ).strftime("%Y-%m-%d")
    entry = {
        "as_of": as_of,
        "recorded_at": datetime.now(TZ).strftime("%Y-%m-%dT%H:%M:%S%z"),
        "is_trading_day": bool(daily_result.get("is_trading_day") or is_trading_day(as_of)),
        "mode": daily_result.get("mode"),
        "gate": daily_result.get("gate"),
        "board_path": daily_result.get("board_path"),
        "ledger_path": (daily_result.get("ledger") or {}).get("path"),
        "alerts_path": (daily_result.get("alerts") or {}).get("path"),
        "n_alert_changes": (daily_result.get("alerts") or {}).get("n_changes"),
        "should_notify": (daily_result.get("alerts") or {}).get("should_notify"),
        "notify": {
            "ok": (daily_result.get("notify") or {}).get("ok"),
            "skipped": (daily_result.get("notify") or {}).get("skipped"),
            "reason": (daily_result.get("notify") or {}).get("reason"),
            "error": (daily_result.get("notify") or {}).get("error"),
            "wechat_configured": (daily_result.get("notify") or {}).get(
                "wechat_configured"
            ),
            "wechat_sent": len(
                ((daily_result.get("notify") or {}).get("wechat") or {}).get("sent")
                or []
            ),
        },
        "actions": daily_result.get("actions") or {},
        "errors": daily_result.get("errors") or [],
        "checks": {
            "board_ok": bool(daily_result.get("board_path")),
            "ledger_ok": bool((daily_result.get("ledger") or {}).get("path")),
            "alerts_ok": bool((daily_result.get("alerts") or {}).get("path")),
            "no_pipeline_errors": not bool(daily_result.get("errors")),
        },
    }

    from .db.config import write_files_enabled
    from .db import repos as db_repos
    from .db.safe import db_write

    day_path = window_dir() / f"{as_of}.json"
    if write_files_enabled():
        day_path.write_text(json.dumps(entry, ensure_ascii=False, indent=2), encoding="utf-8")

    state = load_window_state()
    if not state.get("started_at"):
        state["started_at"] = entry["recorded_at"]
    days = [d for d in (state.get("days") or []) if d.get("as_of") != as_of]
    days.append(
        {
            "as_of": as_of,
            "path": str(day_path),
            "gate": entry["gate"],
            "n_alert_changes": entry["n_alert_changes"],
            "checks": entry["checks"],
        }
    )
    days.sort(key=lambda x: x["as_of"])
    trading_days = [d for d in days if is_trading_day(d["as_of"])]
    state["days"] = days
    state["trading_day_count"] = len(trading_days)
    state["target_trading_days"] = TARGET_DAYS
    state["complete"] = len(trading_days) >= TARGET_DAYS
    state["updated_at"] = entry["recorded_at"]

    md = [
        "# 试运行观察窗口",
        "",
        f"- 目标交易日数：{TARGET_DAYS}",
        f"- 已记录交易日：{state['trading_day_count']}",
        f"- 是否完成：{'是' if state['complete'] else '否'}",
        f"- 更新：{state['updated_at']}",
        "",
        "## 日程",
    ]
    for d in days:
        c = d.get("checks") or {}
        md.append(
            f"- {d['as_of']} · 门控 {d.get('gate')} · 变化 {d.get('n_alert_changes')} · "
            f"board={'✓' if c.get('board_ok') else '×'} ledger={'✓' if c.get('ledger_ok') else '×'}"
        )
    if write_files_enabled():
        window_state_path().write_text(
            json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        (window_dir() / "README.md").write_text("\n".join(md) + "\n", encoding="utf-8")

    def _persist(session: Any) -> None:
        db_repos.upsert_release_window_day(session, as_of=as_of, payload=entry)
        db_repos.save_release_window_state(session, state)

    db_write(_persist)
    return state
