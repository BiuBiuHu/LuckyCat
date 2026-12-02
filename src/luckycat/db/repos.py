"""业务 repository：Postgres 读写；失败向上抛或由调用方吞掉后回退文件。"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from .models import (
    Alert,
    Conversation,
    Message,
    PaperLedger,
    PortfolioDigest,
    ReleaseWindowDay,
    ReleaseWindowState,
    Run,
    RunLlmCall,
    RunNode,
    RunStep,
    Signal,
    WatchRun,
    WatchState,
)

logger = logging.getLogger("luckycat.db.repos")
TZ = timezone(timedelta(hours=8))


def _scrub_meta(meta: dict[str, Any]) -> dict[str, Any]:
    """防止密钥字段进库（与 run_store._scrub 对齐的轻量版）。"""
    import re

    secret = re.compile(r"(api[_-]?key|authorization|bearer|password|secret|token|credential)", re.I)

    def walk(obj: Any) -> Any:
        if isinstance(obj, dict):
            return {k: ("[redacted]" if secret.search(str(k)) else walk(v)) for k, v in obj.items()}
        if isinstance(obj, list):
            return [walk(x) for x in obj]
        return obj

    return walk(meta)  # type: ignore[return-value]


# —— runs ——


def upsert_run_meta(session: Session, meta: dict[str, Any]) -> None:
    meta = _scrub_meta(dict(meta))
    run_id = meta.get("run_id")
    if not run_id:
        raise ValueError("run_id required")
    values = {
        "run_id": run_id,
        "source": meta.get("source"),
        "conversation_id": meta.get("conversation_id"),
        "as_of": meta.get("as_of"),
        "symbols": list(meta.get("symbols") or []),
        "mode": meta.get("mode"),
        "model": meta.get("model"),
        "query": meta.get("query"),
        "verify": bool(meta.get("verify") or False),
        "status": meta.get("status") or "running",
        "started_at": meta.get("started_at"),
        "finished_at": meta.get("finished_at"),
        "elapsed_s": meta.get("elapsed_s"),
        "error": meta.get("error"),
        "artifacts": dict(meta.get("artifacts") or {}),
        "meta": meta,
    }
    stmt = pg_insert(Run).values(**values)
    update_cols = {k: stmt.excluded[k] for k in values if k != "run_id"}
    session.execute(stmt.on_conflict_do_update(index_elements=["run_id"], set_=update_cols))


def append_run_step(session: Session, run_id: str, row: dict[str, Any]) -> None:
    session.add(
        RunStep(
            run_id=run_id,
            ts=row.get("ts"),
            kind=row.get("kind"),
            payload=_scrub_meta(dict(row)),
        )
    )


def upsert_run_node(session: Session, run_id: str, node_key: str, snapshot: dict[str, Any]) -> None:
    values = {
        "run_id": run_id,
        "node_key": node_key,
        "snapshot": _scrub_meta(dict(snapshot)),
    }
    stmt = pg_insert(RunNode).values(**values)
    session.execute(
        stmt.on_conflict_do_update(
            index_elements=["run_id", "node_key"],
            set_={"snapshot": stmt.excluded.snapshot, "updated_at": datetime.now(timezone.utc)},
        )
    )


def upsert_run_llm(session: Session, run_id: str, buf: dict[str, Any]) -> None:
    buf = _scrub_meta(dict(buf))
    seq = int(buf.get("seq") or 0)
    values = {
        "run_id": run_id,
        "seq": seq,
        "role": buf.get("role"),
        "step": buf.get("step"),
        "system_prompt": buf.get("system_prompt"),
        "user_prompt": buf.get("user_prompt"),
        "reasoning": buf.get("reasoning"),
        "content": buf.get("content"),
        "model": buf.get("model"),
        "started_at": buf.get("started_at"),
        "finished_at": buf.get("finished_at"),
        "elapsed_ms": buf.get("elapsed_ms"),
        "usage": dict(buf.get("usage") or {}),
        "parsed_json": buf.get("parsed_json"),
        "error": buf.get("error"),
        "payload": buf,
    }
    stmt = pg_insert(RunLlmCall).values(**values)
    update_cols = {k: stmt.excluded[k] for k in values if k not in ("run_id", "seq")}
    session.execute(
        stmt.on_conflict_do_update(index_elements=["run_id", "seq"], set_=update_cols)
    )


def list_run_metas(
    session: Session,
    *,
    limit: int = 50,
    conversation_id: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    q = select(Run).order_by(Run.run_id.desc())
    if conversation_id:
        q = q.where(Run.conversation_id == conversation_id)
    if status:
        q = q.where(Run.status == status)
    q = q.limit(limit)
    rows = session.scalars(q).all()
    out: list[dict[str, Any]] = []
    for r in rows:
        meta = dict(r.meta or {})
        if not meta.get("run_id"):
            meta["run_id"] = r.run_id
        out.append(meta)
    return out


def load_run_bundle(session: Session, run_id: str) -> dict[str, Any] | None:
    run = session.get(Run, run_id)
    if run is None:
        return None
    meta = dict(run.meta or {})
    if not meta.get("run_id"):
        meta["run_id"] = run.run_id
    steps = [
        dict(s.payload or {})
        for s in session.scalars(
            select(RunStep).where(RunStep.run_id == run_id).order_by(RunStep.id.asc())
        ).all()
    ]
    nodes = {
        n.node_key: dict(n.snapshot or {})
        for n in session.scalars(select(RunNode).where(RunNode.run_id == run_id)).all()
    }
    llm = [
        dict(c.payload or {})
        for c in session.scalars(
            select(RunLlmCall).where(RunLlmCall.run_id == run_id).order_by(RunLlmCall.seq.asc())
        ).all()
    ]
    return {"meta": meta, "steps": steps, "nodes": nodes, "llm": llm}


def purge_runs_older_than(session: Session, *, days: int) -> list[str]:
    cutoff = datetime.now(TZ) - timedelta(days=days)
    removed: list[str] = []
    for run in session.scalars(select(Run)).all():
        started = run.started_at or ""
        try:
            dt = datetime.strptime(started[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=TZ)
        except Exception:  # noqa: BLE001
            dt = run.created_at
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc).astimezone(TZ)
        if dt < cutoff:
            removed.append(run.run_id)
            session.delete(run)
    return removed


# —— conversations / messages ——


def ensure_conversation(session: Session, conversation_id: str) -> Conversation:
    row = session.get(Conversation, conversation_id)
    if row is None:
        row = Conversation(conversation_id=conversation_id, run_ids=[], meta={})
        session.add(row)
        session.flush()
    return row


def append_message_row(
    session: Session,
    conversation_id: str,
    *,
    role: str,
    content: str,
    run_id: str | None = None,
    ts: str | None = None,
    extra: dict[str, Any] | None = None,
) -> None:
    ensure_conversation(session, conversation_id)
    session.add(
        Message(
            conversation_id=conversation_id,
            ts=ts,
            role=role,
            content=content or "",
            run_id=run_id,
            extra=dict(extra or {}),
        )
    )


def list_message_rows(
    session: Session, conversation_id: str, *, limit: int = 200
) -> list[dict[str, Any]]:
    rows = session.scalars(
        select(Message)
        .where(Message.conversation_id == conversation_id)
        .order_by(Message.id.asc())
    ).all()
    out = [
        {
            "ts": r.ts,
            "role": r.role,
            "content": r.content,
            "run_id": r.run_id,
            **(dict(r.extra or {})),
        }
        for r in rows
    ]
    if limit and len(out) > limit:
        return out[-limit:]
    return out


def link_run_conversation(session: Session, conversation_id: str, run_id: str, *, ts: str) -> None:
    conv = ensure_conversation(session, conversation_id)
    ids = list(conv.run_ids or [])
    if run_id not in ids:
        ids.append(run_id)
    conv.run_ids = ids[-100:]
    conv.latest_run_id = run_id
    meta = dict(conv.meta or {})
    meta["conversation_id"] = conversation_id
    meta["run_ids"] = conv.run_ids
    meta["latest_run_id"] = run_id
    meta["updated_at"] = ts
    conv.meta = meta
    conv.updated_at = datetime.now(timezone.utc)


# —— signals / digests / ledger / alerts / release-window / watch ——


def upsert_signal(session: Session, *, code: str, as_of: str, payload: dict[str, Any]) -> None:
    values = {
        "code": code,
        "as_of": as_of,
        "payload": dict(payload),
        "run_id": payload.get("run_id"),
    }
    stmt = pg_insert(Signal).values(**values)
    session.execute(
        stmt.on_conflict_do_update(
            constraint="uq_signals_code_as_of",
            set_={
                "payload": stmt.excluded.payload,
                "run_id": stmt.excluded.run_id,
                "updated_at": datetime.now(timezone.utc),
            },
        )
    )


def load_signals_as_of(session: Session, as_of: str) -> dict[str, Any]:
    rows = session.scalars(select(Signal).where(Signal.as_of == as_of)).all()
    cards = {r.code: dict(r.payload or {}) for r in rows}
    return {"as_of": as_of, "signals": cards}


def latest_signal_as_of(session: Session) -> str | None:
    rows = session.scalars(select(Signal.as_of).order_by(Signal.as_of.desc()).limit(1)).all()
    return rows[0] if rows else None


def list_signal_as_ofs(session: Session) -> list[str]:
    rows = session.scalars(select(Signal.as_of).distinct().order_by(Signal.as_of.asc())).all()
    return list(rows)


def upsert_digest(
    session: Session,
    *,
    as_of: str,
    board_md: str | None,
    board_json: dict[str, Any] | None = None,
    path: str | None = None,
) -> None:
    values = {
        "as_of": as_of,
        "board_md": board_md,
        "board_json": dict(board_json or {}),
        "path": path,
    }
    stmt = pg_insert(PortfolioDigest).values(**values)
    session.execute(
        stmt.on_conflict_do_update(
            index_elements=["as_of"],
            set_={
                "board_md": stmt.excluded.board_md,
                "board_json": stmt.excluded.board_json,
                "path": stmt.excluded.path,
                "updated_at": datetime.now(timezone.utc),
            },
        )
    )


def load_digest(session: Session, as_of: str) -> dict[str, Any] | None:
    row = session.get(PortfolioDigest, as_of)
    if row is None:
        return None
    return {
        "as_of": as_of,
        "board_md": row.board_md,
        "board_json": dict(row.board_json or {}),
        "path": row.path,
    }


def list_digest_as_ofs(session: Session) -> list[str]:
    return list(session.scalars(select(PortfolioDigest.as_of).order_by(PortfolioDigest.as_of.asc())).all())


def upsert_ledger(session: Session, *, as_of: str, payload: dict[str, Any]) -> None:
    values = {"as_of": as_of, "payload": dict(payload)}
    stmt = pg_insert(PaperLedger).values(**values)
    session.execute(
        stmt.on_conflict_do_update(
            index_elements=["as_of"],
            set_={"payload": stmt.excluded.payload, "updated_at": datetime.now(timezone.utc)},
        )
    )


def load_ledger_row(session: Session, as_of: str) -> dict[str, Any] | None:
    row = session.get(PaperLedger, as_of)
    return dict(row.payload) if row else None


def upsert_alert(
    session: Session, *, as_of: str, payload: dict[str, Any], latest_md: str | None = None
) -> None:
    values = {"as_of": as_of, "payload": dict(payload), "latest_md": latest_md}
    stmt = pg_insert(Alert).values(**values)
    session.execute(
        stmt.on_conflict_do_update(
            index_elements=["as_of"],
            set_={
                "payload": stmt.excluded.payload,
                "latest_md": stmt.excluded.latest_md,
                "updated_at": datetime.now(timezone.utc),
            },
        )
    )


def load_alert_row(session: Session, as_of: str) -> dict[str, Any] | None:
    row = session.get(Alert, as_of)
    return dict(row.payload) if row else None


def save_release_window_state(session: Session, state: dict[str, Any]) -> None:
    values = {"id": 1, "state": dict(state)}
    stmt = pg_insert(ReleaseWindowState).values(**values)
    session.execute(
        stmt.on_conflict_do_update(
            index_elements=["id"],
            set_={"state": stmt.excluded.state, "updated_at": datetime.now(timezone.utc)},
        )
    )


def load_release_window_state(session: Session) -> dict[str, Any] | None:
    row = session.get(ReleaseWindowState, 1)
    return dict(row.state) if row else None


def upsert_release_window_day(session: Session, *, as_of: str, payload: dict[str, Any]) -> None:
    values = {"as_of": as_of, "payload": dict(payload)}
    stmt = pg_insert(ReleaseWindowDay).values(**values)
    session.execute(
        stmt.on_conflict_do_update(
            index_elements=["as_of"],
            set_={"payload": stmt.excluded.payload, "updated_at": datetime.now(timezone.utc)},
        )
    )


def upsert_watch_state(session: Session, key: str, payload: dict[str, Any]) -> None:
    values = {"key": key, "payload": dict(payload)}
    stmt = pg_insert(WatchState).values(**values)
    session.execute(
        stmt.on_conflict_do_update(
            index_elements=["key"],
            set_={"payload": stmt.excluded.payload, "updated_at": datetime.now(timezone.utc)},
        )
    )


def load_watch_state(session: Session, key: str) -> dict[str, Any] | None:
    row = session.get(WatchState, key)
    return dict(row.payload) if row else None


def insert_watch_run(
    session: Session,
    *,
    ok: bool,
    summary: dict[str, Any],
    force: bool = False,
    username: str | None = None,
    ran_at: datetime | None = None,
) -> int:
    row = WatchRun(
        ran_at=ran_at or datetime.now(timezone.utc),
        ok=bool(ok),
        summary=dict(summary or {}),
        force=bool(force),
        username=(username or None),
    )
    session.add(row)
    session.flush()
    return int(row.id)


def list_watch_runs(session: Session, *, limit: int = 20) -> list[dict[str, Any]]:
    lim = max(1, min(100, int(limit)))
    rows = session.execute(
        select(WatchRun).order_by(WatchRun.ran_at.desc()).limit(lim)
    ).scalars()
    out: list[dict[str, Any]] = []
    for r in rows:
        out.append(
            {
                "id": int(r.id),
                "ran_at": r.ran_at.isoformat() if r.ran_at else None,
                "ok": bool(r.ok),
                "summary": dict(r.summary or {}),
                "force": bool(r.force),
                "username": r.username,
            }
        )
    return out


def delete_all_for_import_reset(session: Session, tables: list[str] | None = None) -> None:
    """导入脚本可选：不默认调用。"""
    mapping = {
        "run_steps": RunStep,
        "run_nodes": RunNode,
        "run_llm_calls": RunLlmCall,
        "runs": Run,
        "messages": Message,
        "conversations": Conversation,
        "signals": Signal,
        "portfolio_digests": PortfolioDigest,
        "paper_ledgers": PaperLedger,
        "alerts": Alert,
        "release_window_days": ReleaseWindowDay,
        "release_window_state": ReleaseWindowState,
        "watch_states": WatchState,
        "watch_runs": WatchRun,
    }
    for name in tables or []:
        model = mapping.get(name)
        if model is not None:
            session.execute(delete(model))
