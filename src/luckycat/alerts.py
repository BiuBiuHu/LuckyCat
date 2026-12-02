"""相对昨日动作变化 → internal/alerts 落盘；优先卖出/减仓与加仓。"""

from __future__ import annotations

import json
import os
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
    # 盘中盯盘先于日更写入同一文件，日更重写时必须带上。
    intraday = load_intraday_alerts(as_of)
    if intraday:
        payload["intraday"] = intraday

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


def _write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def load_intraday_alerts(as_of: str) -> list[dict[str, Any]]:
    data = load_alerts(as_of) or {}
    items = data.get("intraday")
    return [x for x in items if isinstance(x, dict)] if isinstance(items, list) else []


def append_intraday_alert(as_of: str, item: dict[str, Any]) -> dict[str, Any]:
    """盘中盯盘事件写入当日 alerts 的 intraday 列表；同一 id 覆盖而不是重复追加。"""
    from .db.config import write_files_enabled
    from .db import repos as db_repos
    from .db.safe import db_write

    out = alerts_dir() / f"{as_of}.json"
    payload = load_alerts(as_of) or {
        "as_of": as_of,
        "liquidity_gate": None,
        "should_notify": False,
        "priority_order": "卖出/减仓 > 加仓 > 其他",
        "changes": [],
        "lines": [],
        "disclaimer": "研究信号变化提示，非投资建议。",
    }
    items = [x for x in (payload.get("intraday") or []) if isinstance(x, dict)]
    item_id = item.get("id")
    replaced = False
    if item_id:
        for i, old in enumerate(items):
            if old.get("id") == item_id:
                items[i] = item
                replaced = True
                break
    if not replaced:
        items.append(item)
    payload["intraday"] = items
    payload["intraday_saved_at"] = datetime.now(TZ).strftime("%Y-%m-%dT%H:%M:%S%z")
    if write_files_enabled():
        _write_json_atomic(out, payload)

    def _db_upsert(s):
        # 保留已有 latest_md，避免盘中追加把日更 markdown 冲掉
        existing = db_repos.load_alert_row(s, as_of)
        prev_md = None
        # load_alert_row 只回 payload；直接读 ORM 太重，用文件侧 latest.md 兜底
        md_path = alerts_dir() / "latest.md"
        if md_path.exists():
            try:
                prev_md = md_path.read_text(encoding="utf-8")
            except Exception:  # noqa: BLE001
                prev_md = None
        db_repos.upsert_alert(s, as_of=as_of, payload=payload, latest_md=prev_md)
        return existing

    db_write(_db_upsert)
    return {"path": str(out), "n_intraday": len(items), "replaced": replaced}
