"""纸面台账：每次持仓复盘回填当日信号与浮盈亏快照（不对实盘下单）。"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from . import paths

TZ = timezone(timedelta(hours=8))


def ledger_dir() -> Path:
    # tech-plan: internal/paper-ledger；README 亦提到 data/ — 双写目录保持兼容
    primary = paths.INTERNAL / "paper-ledger"
    legacy = paths.DATA / "paper-ledger"
    primary.mkdir(parents=True, exist_ok=True)
    legacy.mkdir(parents=True, exist_ok=True)
    return primary


def _legacy_dir() -> Path:
    p = paths.DATA / "paper-ledger"
    p.mkdir(parents=True, exist_ok=True)
    return p


def write_paper_ledger(result: dict[str, Any]) -> dict[str, Any]:
    as_of = result.get("as_of") or datetime.now(TZ).strftime("%Y-%m-%d")
    signals = result.get("signals") or {}
    portfolio = result.get("portfolio") or {}
    positions = {
        p.get("code"): p for p in (portfolio.get("positions") or []) if p.get("code")
    }

    rows: list[dict[str, Any]] = []
    for code, card in signals.items():
        ctx = card.get("position_context") or {}
        pos = positions.get(code) or {}
        rows.append(
            {
                "code": code,
                "name": card.get("name") or pos.get("name") or code,
                "action": card.get("action"),
                "confidence": card.get("confidence"),
                "shares": ctx.get("shares") if ctx.get("shares") is not None else pos.get("shares"),
                "cost": ctx.get("cost") if ctx.get("cost") is not None else pos.get("cost"),
                "last": ctx.get("last") if ctx.get("last") is not None else pos.get("last"),
                "pnl_pct": ctx.get("pnl_pct")
                if ctx.get("pnl_pct") is not None
                else pos.get("pnl_pct_vs_cost"),
                "liquidity_gate": card.get("liquidity_gate") or result.get("liquidity_gate"),
                "audit": (result.get("audits") or {}).get(code),
                "evidence": (card.get("evidence") or [])[:3],
            }
        )

    payload = {
        "as_of": as_of,
        "saved_at": datetime.now(TZ).strftime("%Y-%m-%dT%H:%M:%S%z"),
        "mode": result.get("mode"),
        "intent": result.get("intent"),
        "liquidity_gate": result.get("liquidity_gate"),
        "gate_note": result.get("gate_note"),
        "disclaimer": "研究信号纸面台账，非实盘成交记录。",
        "board_path": result.get("board_path"),
        "rows": rows,
        "board_changes": result.get("board_changes") or [],
    }

    from .db.config import write_files_enabled
    from .db import repos as db_repos
    from .db.safe import db_read, db_write

    primary = ledger_dir() / f"{as_of}.json"
    legacy = _legacy_dir() / f"{as_of}.json"
    if write_files_enabled():
        text = json.dumps(payload, ensure_ascii=False, indent=2)
        primary.write_text(text, encoding="utf-8")
        legacy.write_text(text, encoding="utf-8")
        ndjson = ledger_dir() / "ledger.ndjson"
        with ndjson.open("a", encoding="utf-8") as f:
            f.write(
                json.dumps(
                    {"as_of": as_of, "n": len(rows), "gate": payload["liquidity_gate"]},
                    ensure_ascii=False,
                )
            )
            f.write("\n")

    db_write(lambda s: db_repos.upsert_ledger(s, as_of=as_of, payload=payload))

    return {
        "as_of": as_of,
        "path": str(primary),
        "legacy_path": str(legacy),
        "rows": len(rows),
    }


def _load_ledger_files(as_of: str) -> dict[str, Any] | None:
    for base in (ledger_dir(), _legacy_dir()):
        p = base / f"{as_of}.json"
        if p.exists():
            try:
                return json.loads(p.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                return None
    return None


def load_ledger(as_of: str) -> dict[str, Any] | None:
    from .db import repos as db_repos
    from .db.safe import db_read

    row = db_read(lambda s: db_repos.load_ledger_row(s, as_of), default=None)
    if row is not None:
        return row
    return _load_ledger_files(as_of)
