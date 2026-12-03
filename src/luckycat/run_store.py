"""运行过程落盘：与推给前端的步骤/LLM 事件同源写入 internal/runs/{run_id}/。"""

from __future__ import annotations

import json
import os
import queue
import re
import shutil
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from . import paths, tenant
from .db.config import write_files_enabled
from .db import repos as db_repos
from .db.safe import db_read, db_write

TZ = timezone(timedelta(hours=8))
_lock = threading.Lock()

# 禁止写入的密钥类字段名（大小写不敏感子串）
_SECRET_KEYS = re.compile(
    r"(api[_-]?key|authorization|bearer|password|secret|token|credential)",
    re.I,
)


def _now() -> datetime:
    return datetime.now(TZ)


def _ts() -> str:
    return _now().strftime("%Y-%m-%dT%H:%M:%S%z")


def runs_root() -> Path:
    d = paths.INTERNAL / "runs"
    d.mkdir(parents=True, exist_ok=True)
    ignore = d / ".gitignore"
    if not ignore.exists():
        ignore.write_text("*\n!.gitignore\n", encoding="utf-8")
    return d


def retention_days() -> int:
    raw = (os.environ.get("LUCKYCAT_RUN_RETENTION_DAYS") or "30").strip()
    try:
        n = int(raw)
        return max(1, n)
    except ValueError:
        return 30


def new_run_id() -> str:
    return f"{_now().strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:8]}"


def _scrub(obj: Any) -> Any:
    """递归去掉疑似密钥字段，避免落盘。"""
    if isinstance(obj, dict):
        out: dict[str, Any] = {}
        for k, v in obj.items():
            if _SECRET_KEYS.search(str(k)):
                out[k] = "[redacted]"
            else:
                out[k] = _scrub(v)
        return out
    if isinstance(obj, list):
        return [_scrub(x) for x in obj]
    if isinstance(obj, str) and len(obj) > 8000:
        return obj[:8000] + "…[truncated]"
    return obj


def _write_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(_scrub(obj), ensure_ascii=False, indent=2), encoding="utf-8")


def _append_ndjson(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(_scrub(obj), ensure_ascii=False) + "\n")


class RunRecorder:
    """一次运行的落盘句柄；emit 的事件与前端推送同源。"""

    def __init__(
        self,
        *,
        source: str,
        conversation_id: str | None = None,
        as_of: str | None = None,
        symbols: list[str] | None = None,
        mode: str | None = None,
        model: str | None = None,
        query: str | None = None,
        verify: bool = False,
        extra_meta: dict[str, Any] | None = None,
    ) -> None:
        self.run_id = new_run_id()
        self.dir = runs_root() / self.run_id
        self.steps_path = self.dir / "steps.ndjson"
        if write_files_enabled():
            self.dir.mkdir(parents=True, exist_ok=True)
            (self.dir / "nodes").mkdir(exist_ok=True)
            (self.dir / "llm").mkdir(exist_ok=True)
        self._llm_seq = 0
        self._llm_buf: dict[int, dict[str, Any]] = {}
        self._seq_lock = threading.Lock()
        self._pending: dict[tuple, dict[str, Any]] = {}
        self._q: queue.Queue = queue.Queue()
        self._started = time.monotonic()
        self._writer = threading.Thread(
            target=tenant.bind(self._write_loop),
            name=f"run-writer-{self.run_id}",
            daemon=True,
        )
        self._writer.start()
        self.meta: dict[str, Any] = {
            "run_id": self.run_id,
            "source": source,
            "conversation_id": conversation_id,
            "as_of": as_of,
            "symbols": list(symbols or []),
            "mode": mode,
            "model": model,
            "query": (query or "")[:500],
            "verify": verify,
            "status": "running",
            "started_at": _ts(),
            "finished_at": None,
            "elapsed_s": None,
            "error": None,
            "artifacts": {},
            **(extra_meta or {}),
        }
        self._flush_meta()

    def _flush_meta(self) -> None:
        if write_files_enabled():
            with _lock:
                _write_json(self.dir / "meta.json", self.meta)
        meta = dict(self.meta)
        db_write(lambda s: db_repos.upsert_run_meta(s, meta))

    def update_meta(self, **kwargs: Any) -> None:
        self.meta.update(kwargs)
        self._flush_meta()

    def emit_step(self, evt: dict[str, Any]) -> dict[str, Any]:
        """写入步骤事件并返回可推送给前端的同一对象（附加 run_id）。"""
        row = {
            "ts": evt.get("ts") or _ts(),
            "run_id": self.run_id,
            "kind": "step",
            **{k: v for k, v in evt.items() if k != "kind"},
        }
        self._q.put(("step", row))
        return row

    def emit_card(self, code: str, card: dict[str, Any]) -> dict[str, Any]:
        """把一张信号卡写进这次运行，切回会话时还能读出来。"""
        row = {
            "ts": _ts(),
            "run_id": self.run_id,
            "kind": "card",
            "code": code,
            "step": f"{code}:card",
            "card": card,
        }
        self._q.put(("step", row))
        return row

    def _write_loop(self) -> None:
        while True:
            item = self._q.get()
            if item is None:
                return
            batch = [item]
            while True:
                try:
                    nxt = self._q.get_nowait()
                except queue.Empty:
                    break
                if nxt is None:
                    self._flush_batch(batch)
                    return
                batch.append(nxt)
            self._flush_batch(batch)

    def _flush_batch(self, batch: list[tuple[str, dict[str, Any]]]) -> None:
        rows = [row for kind, row in batch if kind == "step"]
        if not rows:
            return
        if write_files_enabled():
            with _lock:
                for row in rows:
                    _append_ndjson(self.steps_path, row)
        run_id = self.run_id

        def _db(session: Any) -> None:
            for row in rows:
                db_repos.append_run_step(session, run_id, row)

        db_write(_db)

    def _coalesce_delta(self, row: dict[str, Any]) -> None:
        key = (row.get("seq"), row.get("type"))
        now = time.monotonic()
        flushed: dict[str, Any] | None = None
        with self._seq_lock:
            cur = self._pending.get(key)
            text = row.get("text") or ""
            if cur is None:
                self._pending[key] = {"row": dict(row), "n": len(text), "t": now}
                return
            cur["row"]["text"] = (cur["row"].get("text") or "") + text
            cur["n"] += len(text)
            if cur["n"] >= 600 or now - cur["t"] >= 0.5:
                flushed = self._pending.pop(key)["row"]
        if flushed is not None:
            self._q.put(("step", flushed))

    def _flush_pending(self) -> None:
        with self._seq_lock:
            items = [item["row"] for item in self._pending.values()]
            self._pending.clear()
        for row in items:
            self._q.put(("step", row))

    def emit_llm_delta(self, evt: dict[str, Any]) -> dict[str, Any]:
        """流式增量：边推边累计到 llm/{seq}.json。落盘的增量按段合并，返回给前端的仍是单次增量。"""
        seq = int(evt.get("seq") or self._llm_seq or 1)
        typ = evt.get("type") or evt.get("stream_type")
        text = evt.get("text") or ""
        with self._seq_lock:
            buf = self._llm_buf.setdefault(
                seq,
                {
                    "seq": seq,
                    "role": evt.get("role") or "assistant",
                    "step": evt.get("step"),
                    "system_prompt": evt.get("system_prompt"),
                    "user_prompt": evt.get("user_prompt"),
                    "reasoning": "",
                    "content": "",
                    "model": evt.get("model") or self.meta.get("model"),
                    "started_at": _ts(),
                    "finished_at": None,
                    "elapsed_ms": None,
                    "usage": {},
                },
            )
            if typ == "reasoning_delta" and text:
                buf["reasoning"] += text
            elif typ == "content_delta" and text:
                buf["content"] += text
            elif typ == "restart":
                buf["reasoning"] = ""
                buf["content"] = ""
            elif typ == "done":
                if evt.get("raw") and not buf["content"]:
                    buf["content"] = str(evt.get("raw"))
                if evt.get("json") is not None:
                    buf["parsed_json"] = evt.get("json")
                buf["finished_at"] = _ts()
                if evt.get("elapsed_ms") is not None:
                    buf["elapsed_ms"] = evt.get("elapsed_ms")
                if evt.get("usage"):
                    buf["usage"] = evt.get("usage")
            elif typ == "error":
                buf["error"] = evt.get("error") or text
                buf["finished_at"] = _ts()
            snap = dict(buf)
        if typ in ("done", "error"):
            if write_files_enabled():
                with _lock:
                    _write_json(self.dir / "llm" / f"{seq:03d}.json", snap)
            run_id = self.run_id
            db_write(lambda s: db_repos.upsert_run_llm(s, run_id, snap))

        row = {
            "ts": _ts(),
            "run_id": self.run_id,
            "kind": "llm",
            "seq": seq,
            **{k: v for k, v in evt.items() if k not in ("system_prompt", "user_prompt")},
        }
        step_row = {
            "ts": row["ts"],
            "run_id": self.run_id,
            "kind": "llm",
            "seq": seq,
            "type": typ,
            "step": evt.get("step"),
            "lane": evt.get("lane") or "",
            "role": evt.get("role") or "",
            "text": text,
        }
        if typ in ("reasoning_delta", "content_delta"):
            self._coalesce_delta(step_row)
        else:
            self._flush_pending()
            self._q.put(("step", step_row))
        return row

    def begin_llm_call(
        self,
        *,
        step: str | None = None,
        system_prompt: str | None = None,
        user_prompt: str | None = None,
        model: str | None = None,
    ) -> int:
        with self._seq_lock:
            self._llm_seq += 1
            seq = self._llm_seq
            self._llm_buf[seq] = {
            "seq": seq,
            "role": "assistant",
            "step": step,
            "system_prompt": (system_prompt or "")[:12000],
            "user_prompt": (user_prompt or "")[:12000],
            "reasoning": "",
            "content": "",
            "model": model or self.meta.get("model"),
            "started_at": _ts(),
            "finished_at": None,
            "elapsed_ms": None,
                "usage": {},
            }
            snap = dict(self._llm_buf[seq])
        if write_files_enabled():
            with _lock:
                _write_json(self.dir / "llm" / f"{seq:03d}.json", snap)
        run_id = self.run_id
        db_write(lambda s: db_repos.upsert_run_llm(s, run_id, snap))
        return seq

    def save_node_snapshot(self, code: str, snapshot: dict[str, Any]) -> None:
        safe = (code or "unknown").replace(".", "_").replace("/", "_")
        if write_files_enabled():
            with _lock:
                _write_json(self.dir / "nodes" / f"{safe}.json", snapshot)
        run_id = self.run_id
        snap = dict(snapshot)
        db_write(lambda s: db_repos.upsert_run_node(s, run_id, safe, snap))

    def link_artifact(self, key: str, rel_path: str) -> None:
        arts = dict(self.meta.get("artifacts") or {})
        arts[key] = rel_path
        self.meta["artifacts"] = arts
        self._flush_meta()

    def finish(
        self,
        *,
        status: str = "done",
        error: str | None = None,
        artifacts: dict[str, Any] | None = None,
    ) -> None:
        self._flush_pending()
        self._q.put(None)
        self._writer.join(timeout=15)
        if artifacts:
            arts = dict(self.meta.get("artifacts") or {})
            arts.update(artifacts)
            self.meta["artifacts"] = arts
        self.meta["status"] = status
        self.meta["finished_at"] = _ts()
        self.meta["elapsed_s"] = round(time.monotonic() - self._started, 2)
        if error:
            self.meta["error"] = error
        self._flush_meta()
        # 偶尔清理过期 runs
        try:
            purge_old_runs()
        except Exception:  # noqa: BLE001
            pass


def purge_old_runs(*, days: int | None = None) -> dict[str, Any]:
    """删除超过保留天数的 run（文件 + SQL）。默认 LUCKYCAT_RUN_RETENTION_DAYS=30。"""
    keep = days if days is not None else retention_days()
    removed: list[str] = []

    def _db_purge(session: Any) -> None:
        removed.extend(db_repos.purge_runs_older_than(session, days=keep))

    db_write(_db_purge)

    root = runs_root()
    if root.exists():
        cutoff = _now() - timedelta(days=keep)
        for p in root.iterdir():
            if not p.is_dir() or p.name.startswith("."):
                continue
            meta_path = p / "meta.json"
            try:
                if meta_path.exists():
                    meta = json.loads(meta_path.read_text(encoding="utf-8"))
                    started = meta.get("started_at") or ""
                    dt = datetime.strptime(started[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=TZ)
                else:
                    dt = datetime.fromtimestamp(p.stat().st_mtime, TZ)
            except Exception:  # noqa: BLE001
                dt = datetime.fromtimestamp(p.stat().st_mtime, TZ)
            if dt < cutoff:
                shutil.rmtree(p, ignore_errors=True)
                if p.name not in removed:
                    removed.append(p.name)
    return {"retention_days": keep, "removed": removed, "removed_count": len(removed)}


def _list_runs_files(
    *,
    limit: int = 50,
    conversation_id: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    root = runs_root()
    items: list[dict[str, Any]] = []
    if not root.exists():
        return items
    for p in sorted(root.iterdir(), key=lambda x: x.name, reverse=True):
        if not p.is_dir() or p.name.startswith("."):
            continue
        meta_path = p / "meta.json"
        if not meta_path.exists():
            continue
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        if conversation_id and meta.get("conversation_id") != conversation_id:
            continue
        if status and meta.get("status") != status:
            continue
        items.append(meta)
        if len(items) >= limit:
            break
    return items


def list_runs(
    *,
    limit: int = 50,
    conversation_id: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    db_items = db_read(
        lambda s: db_repos.list_run_metas(
            s, limit=limit, conversation_id=conversation_id, status=status
        ),
        default=None,
    )
    if db_items is not None and len(db_items) > 0:
        return db_items
    return _list_runs_files(limit=limit, conversation_id=conversation_id, status=status)


def _load_run_files(run_id: str) -> dict[str, Any]:
    if "/" in run_id or "\\" in run_id or ".." in run_id:
        raise FileNotFoundError(run_id)
    d = runs_root() / run_id
    meta_path = d / "meta.json"
    if not meta_path.is_file():
        raise FileNotFoundError(run_id)
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    steps: list[dict[str, Any]] = []
    steps_path = d / "steps.ndjson"
    if steps_path.is_file():
        for line in steps_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                steps.append(json.loads(line))
            except Exception:  # noqa: BLE001
                continue
    nodes: dict[str, Any] = {}
    nodes_dir = d / "nodes"
    if nodes_dir.is_dir():
        for p in nodes_dir.glob("*.json"):
            try:
                nodes[p.stem] = json.loads(p.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                continue
    llm: list[dict[str, Any]] = []
    llm_dir = d / "llm"
    if llm_dir.is_dir():
        for p in sorted(llm_dir.glob("*.json")):
            try:
                llm.append(json.loads(p.read_text(encoding="utf-8")))
            except Exception:  # noqa: BLE001
                continue
    return {"meta": meta, "steps": steps, "nodes": nodes, "llm": llm}


def load_run(run_id: str) -> dict[str, Any]:
    if "/" in run_id or "\\" in run_id or ".." in run_id:
        raise FileNotFoundError(run_id)
    bundle = db_read(lambda s: db_repos.load_run_bundle(s, run_id), default=None)
    if bundle is not None:
        return bundle
    return _load_run_files(run_id)


# —— 对话消息历史 ——


def append_message(
    conversation_id: str,
    *,
    role: str,
    content: str,
    run_id: str | None = None,
    extra: dict[str, Any] | None = None,
) -> None:
    ts = _ts()
    row = {
        "ts": ts,
        "role": role,
        "content": content,
        "run_id": run_id,
        **(extra or {}),
    }
    if write_files_enabled():
        d = paths.INTERNAL / "conversations" / paths.safe_segment(conversation_id)
        d.mkdir(parents=True, exist_ok=True)
        _append_ndjson(d / "messages.ndjson", row)
    extra_payload = dict(extra or {})
    db_write(
        lambda s: db_repos.append_message_row(
            s,
            conversation_id,
            role=role,
            content=content,
            run_id=run_id,
            ts=ts,
            extra=extra_payload,
        )
    )


def _list_messages_files(conversation_id: str, *, limit: int = 200) -> list[dict[str, Any]]:
    path = paths.INTERNAL / "conversations" / paths.safe_segment(conversation_id) / "messages.ndjson"
    if not path.is_file():
        return []
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except Exception:  # noqa: BLE001
            continue
    if limit and len(rows) > limit:
        return rows[-limit:]
    return rows


def list_messages(conversation_id: str, *, limit: int = 200) -> list[dict[str, Any]]:
    db_rows = db_read(
        lambda s: db_repos.list_message_rows(s, conversation_id, limit=limit),
        default=None,
    )
    if db_rows is not None and len(db_rows) > 0:
        return db_rows
    return _list_messages_files(conversation_id, limit=limit)


def link_run_to_conversation(conversation_id: str, run_id: str) -> None:
    ts = _ts()
    if write_files_enabled():
        meta_path = paths.INTERNAL / "conversations" / paths.safe_segment(conversation_id) / "meta.json"
        meta: dict[str, Any] = {}
        if meta_path.exists():
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8")) or {}
            except Exception:  # noqa: BLE001
                meta = {}
        ids = list(meta.get("run_ids") or [])
        if run_id not in ids:
            ids.append(run_id)
        meta["conversation_id"] = conversation_id
        meta["run_ids"] = ids[-100:]
        meta["updated_at"] = ts
        meta["latest_run_id"] = run_id
        _write_json(meta_path, meta)
    db_write(lambda s: db_repos.link_run_conversation(s, conversation_id, run_id, ts=ts))


def _safe_rel(name: str) -> str:
    rel = (name or "").strip().replace("\\", "/")
    if not rel or rel.startswith("/") or ".." in rel.split("/"):
        raise FileNotFoundError(name)
    return rel


def list_run_files(run_id: str) -> list[dict[str, Any]]:
    """列出某次 run 的可预览产物（顶层文本 + nodes/llm 下 json）。"""
    if "/" in run_id or "\\" in run_id or ".." in run_id:
        return []
    d = runs_root() / run_id
    if not d.is_dir():
        return []
    files: list[dict[str, Any]] = []

    def _add(path: Path, *, title: str | None = None) -> None:
        if not path.is_file():
            return
        rel = str(path.relative_to(d)).replace("\\", "/")
        kind = "md" if path.suffix == ".md" else ("json" if path.suffix == ".json" else "file")
        if path.suffix == ".ndjson":
            kind = "ndjson"
        st = path.stat()
        files.append(
            {
                "name": rel,
                "title": title or path.name,
                "kind": kind,
                "size": st.st_size,
                "mtime": datetime.fromtimestamp(st.st_mtime, TZ).strftime("%Y-%m-%d %H:%M:%S"),
                "path": str(path.relative_to(paths.REPO_ROOT)),
            }
        )

    for name in ("meta.json", "steps.ndjson"):
        _add(d / name)
    for sub in ("nodes", "llm"):
        sd = d / sub
        if not sd.is_dir():
            continue
        for p in sorted(sd.glob("*.json")):
            _add(p, title=f"{sub}/{p.name}")
    return files


def read_run_file(run_id: str, name: str) -> tuple[str, str]:
    if "/" in run_id or "\\" in run_id or ".." in run_id:
        raise FileNotFoundError(run_id)
    rel = _safe_rel(name)
    path = (runs_root() / run_id / rel).resolve()
    root = (runs_root() / run_id).resolve()
    if not str(path).startswith(str(root) + "/") and path != root:
        raise FileNotFoundError(name)
    if not path.is_file():
        raise FileNotFoundError(name)
    if path.suffix not in {".md", ".json", ".txt", ".ndjson"}:
        raise FileNotFoundError(name)
    media = "application/json; charset=utf-8"
    if path.suffix == ".md":
        media = "text/markdown; charset=utf-8"
    elif path.suffix in {".txt", ".ndjson"}:
        media = "text/plain; charset=utf-8"
    return path.read_text(encoding="utf-8"), media
