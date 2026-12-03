"""会话项目/文件夹：Postgres 优先，文件镜像可迁移。"""

from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from . import paths

logger = logging.getLogger("luckycat.chat_projects")
TZ = ZoneInfo("Asia/Shanghai")
def _projects_file() -> Path:
    return paths.INTERNAL / "chat_projects.json"


def _ts() -> str:
    return datetime.now(TZ).strftime("%Y-%m-%dT%H:%M:%S%z").replace("+0800", "+0800")


def _read_file_store() -> dict[str, Any]:
    projects_file = _projects_file()
    if not projects_file.exists():
        return {"projects": [], "updated_at": None}
    try:
        data = json.loads(projects_file.read_text(encoding="utf-8")) or {}
        if not isinstance(data, dict):
            return {"projects": [], "updated_at": None}
        projects = data.get("projects") or []
        if not isinstance(projects, list):
            projects = []
        return {"projects": projects, "updated_at": data.get("updated_at")}
    except Exception:  # noqa: BLE001
        return {"projects": [], "updated_at": None}


def _write_file_store(projects: list[dict[str, Any]]) -> None:
    paths.INTERNAL.mkdir(parents=True, exist_ok=True)
    payload = {"projects": projects, "updated_at": _ts()}
    _projects_file().write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def _conv_meta_path(conversation_id: str) -> Path:
    return paths.INTERNAL / "conversations" / paths.safe_segment(conversation_id) / "meta.json"


def _read_conv_meta(conversation_id: str) -> dict[str, Any]:
    p = _conv_meta_path(conversation_id)
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8")) or {}
    except Exception:  # noqa: BLE001
        return {}


def _write_conv_meta(conversation_id: str, meta: dict[str, Any]) -> None:
    p = _conv_meta_path(conversation_id)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _db_list_projects() -> list[dict[str, Any]] | None:
    from .db.safe import db_read

    def _read(session):  # noqa: ANN001
        from .db.models import ChatProject
        from sqlalchemy import select

        rows = session.scalars(
            select(ChatProject).order_by(ChatProject.updated_at.desc())
        ).all()
        return [
            {
                "project_id": r.project_id,
                "name": r.name,
                "created_at": r.created_at.isoformat() if r.created_at else None,
                "updated_at": r.updated_at.isoformat() if r.updated_at else None,
            }
            for r in rows
        ]

    return db_read(_read, default=None)


def list_projects() -> list[dict[str, Any]]:
    db_rows = _db_list_projects()
    if db_rows is not None:
        # 文件镜像落后时仍以 DB 为准，并回写文件便于迁移
        try:
            _write_file_store(
                [
                    {
                        "project_id": p["project_id"],
                        "name": p["name"],
                        "created_at": p.get("created_at"),
                        "updated_at": p.get("updated_at"),
                    }
                    for p in db_rows
                ]
            )
        except Exception:  # noqa: BLE001
            pass
        return db_rows
    store = _read_file_store()
    projects = []
    for p in store.get("projects") or []:
        if not isinstance(p, dict) or not p.get("project_id"):
            continue
        projects.append(
            {
                "project_id": str(p["project_id"]),
                "name": str(p.get("name") or "未命名项目"),
                "created_at": p.get("created_at"),
                "updated_at": p.get("updated_at"),
            }
        )
    projects.sort(key=lambda x: str(x.get("updated_at") or ""), reverse=True)
    return projects


def create_project(name: str) -> dict[str, Any]:
    name = (name or "").strip() or "新项目"
    project_id = uuid.uuid4().hex[:12]
    now = _ts()
    row = {
        "project_id": project_id,
        "name": name[:80],
        "created_at": now,
        "updated_at": now,
    }

    from .db.safe import db_write

    def _write(session):  # noqa: ANN001
        from .db.models import ChatProject

        session.add(
            ChatProject(
                project_id=project_id,
                name=row["name"],
            )
        )

    db_write(_write)

    store = _read_file_store()
    projects = list(store.get("projects") or [])
    projects.append(row)
    _write_file_store(projects)
    return row


def rename_project(project_id: str, name: str) -> dict[str, Any]:
    name = (name or "").strip()
    if not name:
        raise ValueError("名称不能为空")
    project_id = (project_id or "").strip()
    found: dict[str, Any] | None = None

    from .db.safe import db_write

    def _write(session):  # noqa: ANN001
        from .db.models import ChatProject

        row = session.get(ChatProject, project_id)
        if row is None:
            return
        row.name = name[:80]

    db_write(_write)

    store = _read_file_store()
    projects = []
    for p in store.get("projects") or []:
        if not isinstance(p, dict):
            continue
        if str(p.get("project_id")) == project_id:
            p = dict(p)
            p["name"] = name[:80]
            p["updated_at"] = _ts()
            found = p
        projects.append(p)
    if found is None:
        # DB 有、文件无：补一条
        for p in list_projects():
            if p["project_id"] == project_id:
                found = {**p, "name": name[:80], "updated_at": _ts()}
                projects.append(found)
                break
    if found is None:
        raise KeyError("项目不存在")
    _write_file_store(projects)
    return found


def delete_project(project_id: str, *, ungroup: bool = True) -> dict[str, Any]:
    project_id = (project_id or "").strip()
    moved = 0
    if ungroup:
        moved = _ungroup_conversations(project_id)

    from .db.safe import db_write

    def _write(session):  # noqa: ANN001
        from sqlalchemy import update

        from .db.models import ChatProject, Conversation

        if ungroup:
            session.execute(
                update(Conversation)
                .where(Conversation.project_id == project_id)
                .values(project_id=None)
            )
        row = session.get(ChatProject, project_id)
        if row is not None:
            session.delete(row)

    db_write(_write)

    store = _read_file_store()
    projects = [
        p
        for p in (store.get("projects") or [])
        if isinstance(p, dict) and str(p.get("project_id")) != project_id
    ]
    _write_file_store(projects)
    return {"project_id": project_id, "ungrouped": moved}


def _ungroup_conversations(project_id: str) -> int:
    root = paths.INTERNAL / "conversations"
    if not root.is_dir():
        return 0
    n = 0
    for d in root.iterdir():
        if not d.is_dir() or d.name.startswith("."):
            continue
        meta = _read_conv_meta(d.name)
        if str(meta.get("project_id") or "") != project_id:
            continue
        meta.pop("project_id", None)
        meta["updated_at"] = _ts()
        _write_conv_meta(d.name, meta)
        n += 1
    return n


def set_conversation_project(conversation_id: str, project_id: str | None) -> dict[str, Any]:
    conversation_id = (conversation_id or "").strip()
    if not conversation_id:
        raise ValueError("conversation_id 必填")
    pid = (project_id or "").strip() or None
    if pid:
        known = {p["project_id"] for p in list_projects()}
        if pid not in known:
            raise KeyError("项目不存在")

    meta = _read_conv_meta(conversation_id)
    if not meta:
        meta = {"conversation_id": conversation_id}
    if pid:
        meta["project_id"] = pid
    else:
        meta.pop("project_id", None)
    meta["updated_at"] = _ts()
    _write_conv_meta(conversation_id, meta)

    from .db.safe import db_write

    def _write(session):  # noqa: ANN001
        from .db.models import Conversation
        from .db.repos import ensure_conversation

        row = ensure_conversation(session, conversation_id)
        row.project_id = pid
        m = dict(row.meta or {})
        if pid:
            m["project_id"] = pid
        else:
            m.pop("project_id", None)
        m["updated_at"] = meta["updated_at"]
        row.meta = m

    db_write(_write)
    return {"conversation_id": conversation_id, "project_id": pid}


def conversation_project_id(conversation_id: str, meta: dict[str, Any] | None = None) -> str | None:
    m = meta if meta is not None else _read_conv_meta(conversation_id)
    pid = m.get("project_id")
    return str(pid) if pid else None
