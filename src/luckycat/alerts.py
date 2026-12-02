"""相对昨日动作变化 → internal/alerts 落盘；优先卖出/减仓与加仓。"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from . import paths
from .board_view import diff_actions, load_signals, previous_as_of

TZ = timezone(timedelta(hours=8))

PRIORITY = {
    "卖出": 0,
    "减仓": 1,
    "加仓": 2,
    "买入": 3,
    "持有": 4,
    "观望": 5,
}


def alerts_dir() -> Path:
    p = paths.INTERNAL / "alerts"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _bucket_priority(action: str | None) -> int:
    return PRIORITY.get(action or "", 9)


def noteworthy_changes(as_of: str, signals: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """只保留「新出现的卖出/减仓/加仓」或动作切入这些桶的变化。"""
    signals = signals if signals is not None else load_signals(as_of)["signals"]
    prev = previous_as_of(as_of)
    yesterday = load_signals(prev)["signals"] if prev else {}
    items: list[dict[str, Any]] = []
    codes = set(signals) | set(yesterday)
    for code in sorted(codes):
        today_card = signals.get(code) or {}
        yday_card = yesterday.get(code) or {}
        a = today_card.get("action")
        b = yday_card.get("action")
        name = today_card.get("name") or yday_card.get("name") or code
        if a == b:
            continue
        # 今日进入卖/减/加，或昨日是卖/减/加而今日离开
        interesting = a in ("卖出", "减仓", "加仓", "买入") or b in (
            "卖出",
            "减仓",
            "加仓",
            "买入",
        )
        if not interesting:
            continue
        items.append(
            {
                "code": code,
                "name": name,
                "from": b,
                "to": a,
                "priority": min(_bucket_priority(a), _bucket_priority(b)),
                "text": f"{name}({code}): {b or '无'} → {a or '无'}",
                "pnl_pct": (today_card.get("position_context") or {}).get("pnl_pct"),
                "confidence": today_card.get("confidence"),
            }
        )
    items.sort(key=lambda x: (x["priority"], x["code"]))
    return items


def write_alerts(result: dict[str, Any]) -> dict[str, Any]:
    as_of = result.get("as_of") or datetime.now(TZ).strftime("%Y-%m-%d")
    signals = result.get("signals") or {}
    changes = noteworthy_changes(as_of, signals)
    lines = [c["text"] for c in changes]
    if not lines:
        # 仍记录全量 diff 文案，便于看板；但标记 push=false
        lines = [x for x in (result.get("board_changes") or diff_actions(as_of)) if x]

    payload = {
        "as_of": as_of,
        "saved_at": datetime.now(TZ).strftime("%Y-%m-%dT%H:%M:%S%z"),
        "liquidity_gate": result.get("liquidity_gate"),
        "gate_note": result.get("gate_note"),
        "should_notify": bool(changes),
        "priority_order": "卖出/减仓 > 加仓 > 其他",
        "changes": changes,
        "lines": lines,
        "board_path": result.get("board_path"),
        "disclaimer": "研究信号变化提示，非投资建议。",
    }

    from .db.config import write_files_enabled
    from .db import repos as db_repos
    from .db.safe import db_write

    out = alerts_dir() / f"{as_of}.json"
    latest_md = alerts_dir() / "latest.md"
    md_lines = [f"# 动作变化提示 {as_of}", "", f"> 门控：{payload['liquidity_gate']}", ""]
    if changes:
        md_lines.append("## 需关注（相对昨日）")
        for c in changes:
            md_lines.append(f"- {c['text']}")
    else:
        md_lines.append("## 今日无卖出/加仓类动作变化")
        for line in lines[:8]:
            md_lines.append(f"- {line}")
    md_text = "\n".join(md_lines) + "\n"

    if write_files_enabled():
        out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        latest_md.write_text(md_text, encoding="utf-8")

    db_write(
        lambda s: db_repos.upsert_alert(s, as_of=as_of, payload=payload, latest_md=md_text)
    )

    return {
        "as_of": as_of,
        "path": str(out),
        "latest_md": str(latest_md),
        "should_notify": payload["should_notify"],
        "n_changes": len(changes),
        "lines": [c["text"] for c in changes] or lines[:5],
    }


def _load_alerts_files(as_of: str) -> dict[str, Any] | None:
    p = alerts_dir() / f"{as_of}.json"
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None


def load_alerts(as_of: str) -> dict[str, Any] | None:
    from .db import repos as db_repos
    from .db.safe import db_read

    row = db_read(lambda s: db_repos.load_alert_row(s, as_of), default=None)
    if row is not None:
        return row
    return _load_alerts_files(as_of)
