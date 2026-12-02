#!/usr/bin/env python3
"""把现有文件存储导入 Postgres（可离线、可重复跑，幂等 upsert）。

用法（在仓库根目录）::

    export LUCKYCAT_DATABASE_URL='postgresql+psycopg://luckycat:...@127.0.0.1:5432/luckycat'
    PYTHONPATH=src python scripts/import_file_store_to_postgres.py
    PYTHONPATH=src python scripts/import_file_store_to_postgres.py --root /opt/luckycat

导入内容：runs / conversations+messages / signals / portfolio digests /
paper-ledger / alerts / release-window。不导入密钥、不改持仓 yaml。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from sqlalchemy import delete  # noqa: E402

from luckycat.db.engine import get_engine, session_scope  # noqa: E402
from luckycat.db import repos as db_repos  # noqa: E402
from luckycat.db.models import Message, Run, RunStep  # noqa: E402


def _load_json(path: Path) -> Any | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception as e:  # noqa: BLE001
        print(f"  skip json {path}: {type(e).__name__}")
        return None


def import_runs(root: Path) -> dict[str, int]:
    runs_dir = root / "internal" / "runs"
    n_runs = n_steps = n_nodes = n_llm = 0
    if not runs_dir.is_dir():
        return {"runs": 0, "steps": 0, "nodes": 0, "llm": 0}
    for d in sorted(runs_dir.iterdir()):
        if not d.is_dir() or d.name.startswith("."):
            continue
        meta = _load_json(d / "meta.json")
        if not isinstance(meta, dict):
            continue
        meta.setdefault("run_id", d.name)
        with session_scope() as s:
            existing = s.get(Run, meta["run_id"])
            db_repos.upsert_run_meta(s, meta)
            # 幂等：已有 run 则重建 steps（避免重复 append），nodes/llm 仍 upsert
            if existing is not None:
                s.execute(delete(RunStep).where(RunStep.run_id == meta["run_id"]))
            steps_path = d / "steps.ndjson"
            if steps_path.is_file():
                for line in steps_path.read_text(encoding="utf-8").splitlines():
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        row = json.loads(line)
                    except Exception:  # noqa: BLE001
                        continue
                    db_repos.append_run_step(s, meta["run_id"], row)
                    n_steps += 1
            nodes_dir = d / "nodes"
            if nodes_dir.is_dir():
                for p in nodes_dir.glob("*.json"):
                    snap = _load_json(p)
                    if isinstance(snap, dict):
                        db_repos.upsert_run_node(s, meta["run_id"], p.stem, snap)
                        n_nodes += 1
            llm_dir = d / "llm"
            if llm_dir.is_dir():
                for p in sorted(llm_dir.glob("*.json")):
                    buf = _load_json(p)
                    if isinstance(buf, dict):
                        if "seq" not in buf:
                            try:
                                buf["seq"] = int(p.stem)
                            except ValueError:
                                buf["seq"] = 0
                        db_repos.upsert_run_llm(s, meta["run_id"], buf)
                        n_llm += 1
        n_runs += 1
        print(f"  run {d.name}")
    return {"runs": n_runs, "steps": n_steps, "nodes": n_nodes, "llm": n_llm}


def import_conversations(root: Path) -> dict[str, int]:
    base = root / "internal" / "conversations"
    n_conv = n_msg = 0
    if not base.is_dir():
        return {"conversations": 0, "messages": 0}
    for d in sorted(base.iterdir()):
        if not d.is_dir() or d.name.startswith("."):
            continue
        cid = d.name
        meta = _load_json(d / "meta.json") or {}
        with session_scope() as s:
            db_repos.ensure_conversation(s, cid)
            if isinstance(meta, dict) and meta:
                # 用 link 逻辑刷新 meta
                for rid in meta.get("run_ids") or []:
                    db_repos.link_run_conversation(
                        s, cid, rid, ts=meta.get("updated_at") or ""
                    )
                if meta.get("latest_run_id"):
                    db_repos.link_run_conversation(
                        s, cid, meta["latest_run_id"], ts=meta.get("updated_at") or ""
                    )
            msg_path = d / "messages.ndjson"
            if msg_path.is_file():
                # 幂等：整会话重建消息，避免重复 append
                s.execute(delete(Message).where(Message.conversation_id == cid))
                for line in msg_path.read_text(encoding="utf-8").splitlines():
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        row = json.loads(line)
                    except Exception:  # noqa: BLE001
                        continue
                    extra = {
                        k: v
                        for k, v in row.items()
                        if k not in ("ts", "role", "content", "run_id")
                    }
                    db_repos.append_message_row(
                        s,
                        cid,
                        role=row.get("role") or "user",
                        content=row.get("content") or "",
                        run_id=row.get("run_id"),
                        ts=row.get("ts"),
                        extra=extra,
                    )
                    n_msg += 1
        n_conv += 1
        print(f"  conversation {cid}")
    return {"conversations": n_conv, "messages": n_msg}


def import_signals(root: Path) -> int:
    base = root / "docs" / "signals"
    n = 0
    if not base.is_dir():
        return 0
    for d in sorted(base.iterdir()):
        if not d.is_dir():
            continue
        for p in sorted(d.glob("*.json")):
            card = _load_json(p)
            if not isinstance(card, dict):
                continue
            code = card.get("code") or d.name.replace("_", ".")
            as_of = card.get("as_of") or p.stem
            with session_scope() as s:
                db_repos.upsert_signal(s, code=code, as_of=as_of, payload=card)
            n += 1
    print(f"  signals {n}")
    return n


def import_digests(root: Path) -> int:
    base = root / "docs" / "portfolio"
    n = 0
    if not base.is_dir():
        return 0
    for p in sorted(base.glob("*.md")):
        if not p.stem[:4].isdigit():
            continue
        md = p.read_text(encoding="utf-8")
        with session_scope() as s:
            db_repos.upsert_digest(s, as_of=p.stem, board_md=md, board_json={}, path=str(p))
        n += 1
    print(f"  digests {n}")
    return n


def import_ledgers(root: Path) -> int:
    n = 0
    for rel in ("internal/paper-ledger", "data/paper-ledger"):
        base = root / rel
        if not base.is_dir():
            continue
        for p in sorted(base.glob("*.json")):
            if not p.stem[:4].isdigit():
                continue
            payload = _load_json(p)
            if not isinstance(payload, dict):
                continue
            with session_scope() as s:
                db_repos.upsert_ledger(s, as_of=p.stem, payload=payload)
            n += 1
    print(f"  ledgers {n}")
    return n


def import_alerts(root: Path) -> int:
    base = root / "internal" / "alerts"
    n = 0
    if not base.is_dir():
        return 0
    latest_md = None
    latest_path = base / "latest.md"
    if latest_path.is_file():
        latest_md = latest_path.read_text(encoding="utf-8")
    files = [p for p in sorted(base.glob("*.json")) if p.stem[:4].isdigit()]
    last_stem = files[-1].stem if files else None
    for p in files:
        payload = _load_json(p)
        if not isinstance(payload, dict):
            continue
        with session_scope() as s:
            db_repos.upsert_alert(
                s,
                as_of=p.stem,
                payload=payload,
                latest_md=latest_md if p.stem == last_stem else None,
            )
        n += 1
    print(f"  alerts {n}")
    return n


def import_release_window(root: Path) -> dict[str, int]:
    base = root / "internal" / "release-window"
    n_days = 0
    n_state = 0
    if not base.is_dir():
        return {"days": 0, "state": 0}
    state = _load_json(base / "state.json")
    if isinstance(state, dict):
        with session_scope() as s:
            db_repos.save_release_window_state(s, state)
        n_state = 1
    for p in sorted(base.glob("*.json")):
        if p.name == "state.json" or not p.stem[:4].isdigit():
            continue
        payload = _load_json(p)
        if isinstance(payload, dict):
            with session_scope() as s:
                db_repos.upsert_release_window_day(s, as_of=p.stem, payload=payload)
            n_days += 1
    print(f"  release-window days={n_days} state={n_state}")
    return {"days": n_days, "state": n_state}


def main() -> int:
    ap = argparse.ArgumentParser(description="Import LuckyCat file store into Postgres")
    ap.add_argument("--root", type=Path, default=REPO, help="repo / deploy root")
    args = ap.parse_args()
    root = args.root.resolve()

    eng = get_engine()
    if eng is None:
        print("ERROR: database not available. Set LUCKYCAT_DATABASE_URL / DATABASE_URL.", file=sys.stderr)
        return 2

    print(f"Importing from {root}")
    stats = {
        "runs": import_runs(root),
        "conversations": import_conversations(root),
        "signals": import_signals(root),
        "digests": import_digests(root),
        "ledgers": import_ledgers(root),
        "alerts": import_alerts(root),
        "release_window": import_release_window(root),
    }
    print("DONE", json.dumps(stats, ensure_ascii=False))
    print("Re-run safe: runs rebuild steps; conversations rebuild messages; others upsert.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
