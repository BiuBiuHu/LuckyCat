"""用户定时任务存储：Postgres 权威（租户 schema）；无库时文件回退供单测。"""

from __future__ import annotations

import json
import os
import re
import uuid
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from . import paths, tenant
from .portfolio_store import is_guest, resolve_tenant_id
from .trading_calendar import is_trading_day, next_trading_days

TZ = timezone(timedelta(hours=8))
CLOSE_DEFAULT = "15:30"
KINDS = frozenset({"trading_day_time", "one_shot", "price_alert"})
STATUSES = frozenset({"active", "paused", "cancelled", "done"})

_DEFAULT_MAX_ACTIVE = 20
_DEFAULT_DAILY_TRIGGERS = 30


def max_active_tasks() -> int:
    try:
        return max(1, int((os.environ.get("LUCKYCAT_SCHEDULE_MAX_ACTIVE") or str(_DEFAULT_MAX_ACTIVE)).strip()))
    except ValueError:
        return _DEFAULT_MAX_ACTIVE


def max_daily_triggers() -> int:
    try:
        return max(
            1,
            int((os.environ.get("LUCKYCAT_SCHEDULE_DAILY_MAX") or str(_DEFAULT_DAILY_TRIGGERS)).strip()),
        )
    except ValueError:
        return _DEFAULT_DAILY_TRIGGERS


def _now() -> datetime:
    return datetime.now(TZ)


def _ts() -> str:
    return _now().strftime("%Y-%m-%dT%H:%M:%S%z")


def _parse_hhmm(raw: str) -> tuple[int, int]:
    s = (raw or "").strip()
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", s)
    if not m:
        raise ValueError(f"时间须为 HH:MM，收到 {raw!r}")
    h, mi = int(m.group(1)), int(m.group(2))
    if not (0 <= h <= 23 and 0 <= mi <= 59):
        raise ValueError(f"非法时刻 {raw!r}")
    return h, mi


def _at_local(day: date, hhmm: str) -> datetime:
    h, mi = _parse_hhmm(hhmm)
    return datetime(day.year, day.month, day.day, h, mi, tzinfo=TZ)


def _file_dir(tid: str) -> Path:
    with tenant.use(tid):
        d = paths.INTERNAL / "schedules"
        d.mkdir(parents=True, exist_ok=True)
        return d


def _tasks_path(tid: str) -> Path:
    return _file_dir(tid) / "tasks.json"


def _runs_path(tid: str) -> Path:
    return _file_dir(tid) / "runs.json"


def _load_file_tasks(tid: str) -> list[dict[str, Any]]:
    p = _tasks_path(tid)
    if not p.is_file():
        return []
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return []
    return list(data.get("tasks") or []) if isinstance(data, dict) else []


def _save_file_tasks(tid: str, tasks: list[dict[str, Any]]) -> None:
    p = _tasks_path(tid)
    p.write_text(
        json.dumps({"tasks": tasks, "updated_at": _ts()}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def _load_file_runs(tid: str) -> list[dict[str, Any]]:
    p = _runs_path(tid)
    if not p.is_file():
        return []
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return []
    return list(data.get("runs") or []) if isinstance(data, dict) else []


def _save_file_runs(tid: str, runs: list[dict[str, Any]]) -> None:
    p = _runs_path(tid)
    # 只保留最近 200 条
    slim = runs[-200:]
    p.write_text(
        json.dumps({"runs": slim, "updated_at": _ts()}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def _db_ok() -> bool:
    from .db.config import db_enabled
    from .db.engine import get_session_factory

    if tenant.is_guest():
        return False
    return bool(db_enabled() and get_session_factory())


def _row_to_dict(row: Any) -> dict[str, Any]:
    return {
        "id": row.id,
        "owner": row.owner,
        "title": row.title,
        "kind": row.kind,
        "schedule": dict(row.schedule or {}),
        "capability_id": row.capability_id,
        "params": dict(row.params or {}),
        "channels": list(row.channels or ["weixin", "inbox"]),
        "status": row.status,
        "next_run_at": row.next_run_at.isoformat() if row.next_run_at else None,
        "last_run_at": row.last_run_at.isoformat() if row.last_run_at else None,
        "last_status": row.last_status,
        "last_error": row.last_error,
        "meta": dict(row.meta or {}),
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def normalize_schedule(kind: str, schedule: dict[str, Any] | None) -> dict[str, Any]:
    raw = dict(schedule or {})
    tz = str(raw.get("tz") or "Asia/Shanghai")
    if kind == "trading_day_time":
        time_s = str(raw.get("time") or "").strip()
        if not time_s:
            # 收盘后语义
            if str(raw.get("slot") or "").strip() in ("after_close", "close", "收盘后"):
                time_s = CLOSE_DEFAULT
            else:
                raise ValueError("trading_day_time 需要 time=HH:MM 或 slot=after_close")
        _parse_hhmm(time_s)
        out = {"tz": tz, "type": "trading_days", "time": time_s}
        if raw.get("slot"):
            out["slot"] = str(raw.get("slot"))
        return out
    if kind == "one_shot":
        when = str(raw.get("at") or raw.get("when") or "").strip()
        if not when:
            raise ValueError("one_shot 需要 at=ISO 时间")
        # 允许 YYYY-MM-DD HH:MM 或 ISO
        dt = _parse_when(when)
        return {"tz": tz, "type": "one_shot", "at": dt.isoformat()}
    if kind == "price_alert":
        code = str(raw.get("code") or "").strip().upper()
        if not code:
            raise ValueError("price_alert 需要 code")
        from .follow_symbols import normalize_code

        code = normalize_code(code)
        op = str(raw.get("op") or raw.get("type") or "below").strip().lower()
        if op in ("price_below", "below", "跌破", "<"):
            op = "below"
        elif op in ("price_above", "above", "涨过", ">"):
            op = "above"
        else:
            raise ValueError("price_alert op 仅支持 below/above")
        try:
            price = float(raw.get("price"))
        except (TypeError, ValueError) as e:
            raise ValueError("price_alert 需要数值 price") from e
        if price <= 0:
            raise ValueError("price 须为正数")
        return {
            "tz": tz,
            "type": f"price_{op}",
            "code": code,
            "price": round(price, 4),
            "session": str(raw.get("session") or "intraday"),
        }
    raise ValueError(f"未知 kind: {kind}")


def _parse_when(raw: str) -> datetime:
    s = raw.strip().replace("/", "-")
    for fmt in (
        "%Y-%m-%dT%H:%M:%S%z",
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%dT%H:%M",
        "%Y-%m-%d %H:%M",
        "%Y-%m-%d",
    ):
        try:
            dt = datetime.strptime(s[:26], fmt) if "%z" not in fmt else datetime.strptime(s, fmt)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=TZ)
            else:
                dt = dt.astimezone(TZ)
            if fmt == "%Y-%m-%d":
                dt = dt.replace(hour=9, minute=30)
            return dt
        except ValueError:
            continue
    raise ValueError(f"无法解析时间 {raw!r}")


def compute_next_run_at(
    kind: str,
    schedule: dict[str, Any],
    *,
    after: datetime | None = None,
) -> datetime | None:
    """计算下一次日历触发；价格提醒返回 None（由盯盘评估）。"""
    after = after or _now()
    if after.tzinfo is None:
        after = after.replace(tzinfo=TZ)
    else:
        after = after.astimezone(TZ)

    if kind == "price_alert":
        return None
    if kind == "one_shot":
        dt = _parse_when(str(schedule.get("at") or ""))
        return dt if dt > after else None
    if kind == "trading_day_time":
        time_s = str(schedule.get("time") or CLOSE_DEFAULT)
        # 从今天起找下一个交易日同时刻（若今天已过则从明天）
        day = after.date()
        for _ in range(40):
            if is_trading_day(day):
                slot = _at_local(day, time_s)
                if slot > after:
                    return slot
            day += timedelta(days=1)
        # 兜底：next_trading_days
        for d in next_trading_days(after.date() + timedelta(days=1), n=10):
            slot = _at_local(date.fromisoformat(d), time_s)
            if slot > after:
                return slot
        return None
    return None


def planned_for_key(task: dict[str, Any], when: datetime | None = None) -> str:
    """防重复槽位键。"""
    kind = task.get("kind")
    sched = task.get("schedule") or {}
    when = when or _now()
    if when.tzinfo is None:
        when = when.replace(tzinfo=TZ)
    else:
        when = when.astimezone(TZ)
    if kind == "price_alert":
        return f"price:{when.strftime('%Y%m%d')}:{sched.get('code')}:{sched.get('type')}:{sched.get('price')}"
    if kind == "one_shot":
        return f"once:{str(sched.get('at') or '')[:19]}"
    # 交易日：按日期+时刻
    return f"cal:{when.strftime('%Y-%m-%d')}:{sched.get('time') or CLOSE_DEFAULT}"


def create_task(
    *,
    owner: str,
    title: str,
    kind: str,
    schedule: dict[str, Any] | None = None,
    capability_id: str,
    params: dict[str, Any] | None = None,
    channels: list[str] | None = None,
    task_id: str | None = None,
) -> dict[str, Any]:
    from . import capabilities as caps

    tid = resolve_tenant_id(owner)
    if is_guest(tid) or tenant.is_guest(tid):
        return {"ok": False, "error": "游客不可创建定时任务"}
    kind = (kind or "").strip()
    if kind not in KINDS:
        return {"ok": False, "error": f"kind 须为 {sorted(KINDS)}"}
    cid = (capability_id or "").strip()
    spec = caps.get(cid)
    if spec is None or spec.handler is None:
        return {"ok": False, "error": f"未知或未实现能力: {cid}"}
    if not spec.readonly:
        return {"ok": False, "error": f"能力「{cid}」非只读，不可用于定时任务"}
    try:
        sched = normalize_schedule(kind, schedule)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": str(e)}
    params_d = dict(params or {})
    # 价格提醒：把 schedule 里的 code 同步进 params，便于能力渲染
    if kind == "price_alert":
        params_d.setdefault("code", sched.get("code"))
        params_d.setdefault("price", sched.get("price"))
        op = "below" if "below" in str(sched.get("type")) else "above"
        params_d.setdefault("op", op)
        if cid != "price_alert":
            # 允许用户选其它能力，但仍建议默认 price_alert
            pass

    with tenant.use(tid):
        active = [t for t in list_tasks(owner=tid, status="active") if t.get("status") == "active"]
        if len(active) >= max_active_tasks():
            return {
                "ok": False,
                "error": f"已达每用户 active 上限 {max_active_tasks()} 条，请先取消或暂停部分任务",
            }
        next_at = compute_next_run_at(kind, sched)
        row = {
            "id": (task_id or uuid.uuid4().hex[:16]),
            "owner": tid,
            "title": (title or spec.name or kind)[:200],
            "kind": kind,
            "schedule": sched,
            "capability_id": cid,
            "params": params_d,
            "channels": channels or ["weixin", "inbox"],
            "status": "active",
            "next_run_at": next_at.isoformat() if next_at else None,
            "last_run_at": None,
            "last_status": None,
            "last_error": None,
            "meta": {},
            "created_at": _ts(),
            "updated_at": _ts(),
        }
        if _db_ok():
            from .db.models import UserScheduledTask
            from .db.safe import db_write

            def _ins(s):  # noqa: ANN001
                s.add(
                    UserScheduledTask(
                        id=row["id"],
                        owner=tid,
                        title=row["title"],
                        kind=kind,
                        schedule=sched,
                        capability_id=cid,
                        params=params_d,
                        channels=row["channels"],
                        status="active",
                        next_run_at=next_at,
                        meta={},
                    )
                )

            if not db_write(_ins):
                return {"ok": False, "error": "写入数据库失败"}
        else:
            tasks = _load_file_tasks(tid)
            tasks.append(row)
            _save_file_tasks(tid, tasks)
        return {"ok": True, "task": row}


def update_task(
    *,
    owner: str,
    task_id: str,
    title: str | None = None,
    schedule: dict[str, Any] | None = None,
    capability_id: str | None = None,
    params: dict[str, Any] | None = None,
    status: str | None = None,
) -> dict[str, Any]:
    from . import capabilities as caps

    tid = resolve_tenant_id(owner)
    if is_guest(tid):
        return {"ok": False, "error": "游客不可修改定时任务"}
    with tenant.use(tid):
        tasks = list_tasks(owner=tid, include_cancelled=True)
        hit = next((t for t in tasks if t.get("id") == task_id), None)
        if not hit:
            return {"ok": False, "error": "任务不存在"}
        if title is not None:
            hit["title"] = title[:200]
        if status is not None:
            st = status.strip()
            if st not in STATUSES:
                return {"ok": False, "error": f"status 无效: {status}"}
            hit["status"] = st
        if capability_id is not None:
            cid = capability_id.strip()
            spec = caps.get(cid)
            if spec is None or spec.handler is None:
                return {"ok": False, "error": f"未知或未实现能力: {cid}"}
            if not spec.readonly:
                return {"ok": False, "error": f"能力「{cid}」非只读，不可用于定时任务"}
            hit["capability_id"] = cid
        if params is not None:
            hit["params"] = dict(params)
        if schedule is not None:
            try:
                hit["schedule"] = normalize_schedule(hit["kind"], schedule)
            except Exception as e:  # noqa: BLE001
                return {"ok": False, "error": str(e)}
        if hit["status"] == "active":
            nxt = compute_next_run_at(hit["kind"], hit["schedule"])
            hit["next_run_at"] = nxt.isoformat() if nxt else None
        hit["updated_at"] = _ts()
        return _persist_task(tid, hit)


def cancel_task(*, owner: str, task_id: str) -> dict[str, Any]:
    return update_task(owner=owner, task_id=task_id, status="cancelled")


def _persist_task(tid: str, hit: dict[str, Any]) -> dict[str, Any]:
    with tenant.use(tid):
        if _db_ok():
            from .db.models import UserScheduledTask
            from .db.safe import db_write

            def _up(s):  # noqa: ANN001
                row = s.get(UserScheduledTask, hit["id"])
                if not row:
                    raise RuntimeError("missing")
                row.title = hit["title"]
                row.schedule = hit["schedule"]
                row.capability_id = hit.get("capability_id") or row.capability_id
                row.params = hit.get("params") or {}
                row.status = hit["status"]
                row.last_status = hit.get("last_status")
                row.last_error = hit.get("last_error")
                nxt = hit.get("next_run_at")
                if isinstance(nxt, str) and nxt:
                    row.next_run_at = datetime.fromisoformat(nxt)
                elif nxt is None and hit["kind"] == "price_alert":
                    row.next_run_at = None
                elif hit["status"] != "active":
                    row.next_run_at = None
                last = hit.get("last_run_at")
                if isinstance(last, str) and last:
                    row.last_run_at = datetime.fromisoformat(last)

            if not db_write(_up):
                return {"ok": False, "error": "更新数据库失败"}
            return {"ok": True, "task": hit}
        tasks = _load_file_tasks(tid)
        out = []
        for t in tasks:
            out.append(hit if t.get("id") == hit["id"] else t)
        if not any(t.get("id") == hit["id"] for t in out):
            out.append(hit)
        _save_file_tasks(tid, out)
        return {"ok": True, "task": hit}


def list_tasks(
    *,
    owner: str,
    status: str | None = "active",
    include_cancelled: bool = False,
) -> list[dict[str, Any]]:
    tid = resolve_tenant_id(owner)
    with tenant.use(tid):
        if _db_ok():
            from sqlalchemy import select

            from .db.models import UserScheduledTask
            from .db.safe import db_read

            def _read(s):  # noqa: ANN001
                q = select(UserScheduledTask).where(UserScheduledTask.owner == tid)
                if status and not include_cancelled:
                    q = q.where(UserScheduledTask.status == status)
                elif not include_cancelled:
                    q = q.where(UserScheduledTask.status != "cancelled")
                rows = s.scalars(q.order_by(UserScheduledTask.created_at.desc())).all()
                return [_row_to_dict(r) for r in rows]

            return db_read(_read, default=[]) or []
        tasks = _load_file_tasks(tid)
        out = []
        for t in tasks:
            if include_cancelled:
                out.append(t)
            elif status:
                if t.get("status") == status:
                    out.append(t)
            elif t.get("status") != "cancelled":
                out.append(t)
        return out


def get_task(*, owner: str, task_id: str) -> dict[str, Any] | None:
    for t in list_tasks(owner=owner, include_cancelled=True):
        if t.get("id") == task_id:
            return t
    return None


def _run_to_dict(row: Any) -> dict[str, Any]:
    return {
        "id": row.id,
        "task_id": row.task_id,
        "owner": row.owner,
        "planned_for": row.planned_for,
        "status": row.status,
        "attempt": row.attempt,
        "started_at": row.started_at.isoformat() if row.started_at else None,
        "finished_at": row.finished_at.isoformat() if row.finished_at else None,
        "result_summary": row.result_summary,
        "conversation_id": row.conversation_id,
        "push": dict(row.push or {}) if isinstance(row.push, dict) else (row.push or {}),
        "error": row.error,
    }


def list_runs(
    *,
    owner: str,
    task_id: str | None = None,
    limit: int = 20,
) -> list[dict[str, Any]]:
    """最近运行记录（新→旧）。"""
    tid = resolve_tenant_id(owner)
    lim = max(1, min(int(limit or 20), 100))
    with tenant.use(tid):
        if _db_ok():
            from sqlalchemy import select

            from .db.models import UserScheduledTaskRun
            from .db.safe import db_read

            def _read(s):  # noqa: ANN001
                q = select(UserScheduledTaskRun).where(UserScheduledTaskRun.owner == tid)
                if task_id:
                    q = q.where(UserScheduledTaskRun.task_id == task_id)
                rows = s.scalars(
                    q.order_by(UserScheduledTaskRun.started_at.desc()).limit(lim)
                ).all()
                return [_run_to_dict(r) for r in rows]

            return db_read(_read, default=[]) or []
        runs = [
            r
            for r in _load_file_runs(tid)
            if not task_id or r.get("task_id") == task_id
        ]
        runs.sort(key=lambda r: str(r.get("started_at") or ""), reverse=True)
        return runs[:lim]


def count_triggers_today(*, owner: str, day: str | None = None) -> int:
    tid = resolve_tenant_id(owner)
    day = day or _now().strftime("%Y-%m-%d")
    with tenant.use(tid):
        if _db_ok():
            from sqlalchemy import func, select

            from .db.models import UserScheduledTaskRun
            from .db.safe import db_read

            def _read(s):  # noqa: ANN001
                # planned_for 或 started_at 落在当天
                rows = s.scalars(
                    select(UserScheduledTaskRun).where(UserScheduledTaskRun.owner == tid)
                ).all()
                n = 0
                for r in rows:
                    if (r.planned_for or "").startswith(day) or (
                        r.started_at and r.started_at.astimezone(TZ).strftime("%Y-%m-%d") == day
                    ):
                        if r.status in ("ok", "running", "failed"):
                            n += 1
                return n

            return int(db_read(_read, default=0) or 0)
        n = 0
        for r in _load_file_runs(tid):
            if str(r.get("planned_for") or "").startswith(day) or str(
                r.get("started_at") or ""
            ).startswith(day):
                if r.get("status") in ("ok", "running", "failed"):
                    n += 1
        return n


def claim_run(
    *,
    owner: str,
    task: dict[str, Any],
    planned_for: str,
    attempt: int = 1,
) -> dict[str, Any]:
    """插入 run；唯一冲突则 ok=False duplicate。"""
    tid = resolve_tenant_id(owner)
    run_id = uuid.uuid4().hex[:16]
    with tenant.use(tid):
        if _db_ok():
            from sqlalchemy.exc import IntegrityError

            from .db.engine import get_session_factory
            from .db.models import UserScheduledTaskRun

            factory = get_session_factory()
            if factory is None:
                return {"ok": False, "error": "no_db"}
            session = factory()
            try:
                session.add(
                    UserScheduledTaskRun(
                        id=run_id,
                        task_id=task["id"],
                        owner=tid,
                        planned_for=planned_for,
                        status="running",
                        attempt=attempt,
                    )
                )
                session.commit()
                return {"ok": True, "run_id": run_id, "planned_for": planned_for}
            except IntegrityError:
                session.rollback()
                return {"ok": False, "duplicate": True, "error": "already_claimed"}
            except Exception as e:  # noqa: BLE001
                session.rollback()
                return {"ok": False, "error": str(e)[:200]}
            finally:
                session.close()
        runs = _load_file_runs(tid)
        if any(r.get("task_id") == task["id"] and r.get("planned_for") == planned_for for r in runs):
            return {"ok": False, "duplicate": True, "error": "already_claimed"}
        runs.append(
            {
                "id": run_id,
                "task_id": task["id"],
                "owner": tid,
                "planned_for": planned_for,
                "status": "running",
                "attempt": attempt,
                "started_at": _ts(),
            }
        )
        _save_file_runs(tid, runs)
        return {"ok": True, "run_id": run_id, "planned_for": planned_for}


def finish_run(
    *,
    owner: str,
    run_id: str,
    task_id: str,
    status: str,
    result_summary: str | None = None,
    conversation_id: str | None = None,
    push: dict[str, Any] | None = None,
    error: str | None = None,
    next_run_at: datetime | None = None,
    mark_task_done: bool = False,
) -> None:
    tid = resolve_tenant_id(owner)
    with tenant.use(tid):
        if _db_ok():
            from .db.models import UserScheduledTask, UserScheduledTaskRun
            from .db.safe import db_write

            def _fin(s):  # noqa: ANN001
                run = s.get(UserScheduledTaskRun, run_id)
                if run:
                    run.status = status
                    run.finished_at = _now()
                    run.result_summary = (result_summary or "")[:4000] or None
                    run.conversation_id = conversation_id
                    run.push = push or {}
                    run.error = (error or "")[:1000] or None
                task = s.get(UserScheduledTask, task_id)
                if task:
                    task.last_run_at = _now()
                    task.last_status = status
                    task.last_error = (error or "")[:1000] or None
                    if mark_task_done:
                        task.status = "done"
                        task.next_run_at = None
                    elif next_run_at is not None:
                        task.next_run_at = next_run_at
                    elif task.kind == "one_shot" and status == "ok":
                        task.status = "done"
                        task.next_run_at = None

            db_write(_fin)
            return
        runs = _load_file_runs(tid)
        for r in runs:
            if r.get("id") == run_id:
                r["status"] = status
                r["finished_at"] = _ts()
                r["result_summary"] = result_summary
                r["conversation_id"] = conversation_id
                r["push"] = push or {}
                r["error"] = error
        _save_file_runs(tid, runs)
        tasks = _load_file_tasks(tid)
        for t in tasks:
            if t.get("id") == task_id:
                t["last_run_at"] = _ts()
                t["last_status"] = status
                t["last_error"] = error
                if mark_task_done or (t.get("kind") == "one_shot" and status == "ok"):
                    t["status"] = "done"
                    t["next_run_at"] = None
                elif next_run_at is not None:
                    t["next_run_at"] = next_run_at.isoformat()
                t["updated_at"] = _ts()
        _save_file_tasks(tid, tasks)


def list_due_calendar_tasks(*, owner: str, now: datetime | None = None) -> list[dict[str, Any]]:
    """到期的日历/一次性任务（不含价格提醒）。"""
    now = now or _now()
    if now.tzinfo is None:
        now = now.replace(tzinfo=TZ)
    else:
        now = now.astimezone(TZ)
    due = []
    for t in list_tasks(owner=owner, status="active"):
        if t.get("kind") == "price_alert":
            continue
        nxt = t.get("next_run_at")
        if not nxt:
            # 尝试补算
            computed = compute_next_run_at(t["kind"], t.get("schedule") or {})
            if computed and computed <= now:
                due.append(t)
            continue
        try:
            dt = datetime.fromisoformat(str(nxt))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=TZ)
            if dt <= now:
                due.append(t)
        except ValueError:
            continue
    return due


def list_active_price_alerts(*, owner: str) -> list[dict[str, Any]]:
    return [
        t
        for t in list_tasks(owner=owner, status="active")
        if t.get("kind") == "price_alert"
    ]


def evaluate_price_alerts(
    *,
    owner: str,
    quotes: dict[str, Any],
) -> list[dict[str, Any]]:
    """根据行情判断哪些价格提醒命中；不写库。quotes: code -> {last,...}"""
    hits: list[dict[str, Any]] = []
    for t in list_active_price_alerts(owner=owner):
        sched = t.get("schedule") or {}
        code = str(sched.get("code") or "")
        q = quotes.get(code) or quotes.get(code.split(".")[0])
        if not isinstance(q, dict):
            continue
        try:
            last = float(q.get("last"))
        except (TypeError, ValueError):
            continue
        target = float(sched.get("price") or 0)
        typ = str(sched.get("type") or "")
        ok = (typ == "price_below" and last <= target) or (
            typ == "price_above" and last >= target
        )
        if ok:
            hits.append({**t, "_last": last, "_quote": q})
    return hits
