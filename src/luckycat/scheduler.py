"""用户定时任务调度：只负责触发规则与 claim；业务一律走 capabilities.invoke。"""

from __future__ import annotations

import json
import os
import time as _time
from datetime import datetime, timedelta, timezone
from typing import Any

from . import schedule_store as store
from . import tenant
from .capabilities import ensure_builtin_capabilities_loaded, invoke, notify_owner_for_tenant
from .portfolio_store import resolve_tenant_id

TZ = timezone(timedelta(hours=8))
_RETRY_DELAYS_S = (60, 300, 900)


def _env_float(name: str, default: float) -> float:
    try:
        return float((os.environ.get(name) or str(default)).strip())
    except ValueError:
        return default


def tick_interval_s() -> float:
    return max(5.0, _env_float("LUCKYCAT_SCHEDULE_TICK_SEC", 20.0))


def _now() -> datetime:
    return datetime.now(TZ)


def _log(obj: dict[str, Any]) -> None:
    print(json.dumps(obj, ensure_ascii=False), flush=True)


def _push_text(*, tid: str, text: str, title: str) -> dict[str, Any]:
    own = notify_owner_for_tenant(tid)
    try:
        from .weixin_clawbot import send_alert_text

        return send_alert_text(text, title=title, owner=own)
    except Exception:  # noqa: BLE001
        from .notify import WeChatChannel

        return WeChatChannel().send_text(text, title=title)


def _quota_ok(tid: str) -> tuple[bool, str | None]:
    n = store.count_triggers_today(owner=tid)
    lim = store.max_daily_triggers()
    if n >= lim:
        return False, f"今日定时触发已达上限 {lim}"
    return True, None


def execute_task(
    task: dict[str, Any],
    *,
    planned_for: str,
    attempt: int = 1,
    extra_params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """claim → capabilities.invoke → 推送 → finish。不写死业务。"""
    tid = resolve_tenant_id(task.get("owner"))
    with tenant.use(tid):
        ok_q, reason = _quota_ok(tid)
        if not ok_q:
            claim = store.claim_run(
                owner=tid,
                task=task,
                planned_for=f"quota:{_now().strftime('%Y-%m-%d')}:{task['id']}",
                attempt=attempt,
            )
            if claim.get("ok"):
                msg = f"定时任务「{task.get('title')}」今日未执行：{reason}"
                push = _push_text(tid=tid, text=msg, title="LuckyCat 定时额度")
                store.finish_run(
                    owner=tid,
                    run_id=claim["run_id"],
                    task_id=task["id"],
                    status="skipped",
                    result_summary=msg,
                    push=push,
                    error=reason,
                )
            return {"ok": False, "skipped": True, "reason": reason}

        claim = store.claim_run(
            owner=tid, task=task, planned_for=planned_for, attempt=attempt
        )
        if claim.get("duplicate"):
            return {"ok": True, "skipped": True, "reason": "duplicate"}
        if not claim.get("ok"):
            return {"ok": False, "error": claim.get("error")}

        run_id = claim["run_id"]
        cid = str(task.get("capability_id") or "").strip()
        params = dict(task.get("params") or {})
        if extra_params:
            params.update(extra_params)

        ensure_builtin_capabilities_loaded()
        out = invoke(
            cid,
            owner=tid,
            params=params,
            context={
                "schedule_trigger": True,
                "tenant_id": tid,
                "task_id": task.get("id"),
                "kind": task.get("kind"),
                "schedule": task.get("schedule") or {},
            },
        )
        text = str(out.get("text") or out.get("error") or "（无正文）")
        err = None if out.get("ok") else str(out.get("error") or "capability_failed")
        conv_id = (out.get("meta") or {}).get("conversation_id") if isinstance(out.get("meta"), dict) else None

        push = _push_text(
            tid=tid,
            text=text,
            title=f"LuckyCat · {task.get('title') or cid or '定时'}",
        )

        next_at = None
        mark_done = False
        if task.get("kind") == "one_shot":
            mark_done = err is None
        elif task.get("kind") == "trading_day_time" and err is None:
            next_at = store.compute_next_run_at(
                task["kind"],
                task.get("schedule") or {},
                after=_now() + timedelta(minutes=1),
            )

        status = "failed" if err else "ok"
        store.finish_run(
            owner=tid,
            run_id=run_id,
            task_id=task["id"],
            status=status,
            result_summary=text[:2000],
            conversation_id=conv_id,
            push=push if isinstance(push, dict) else {},
            error=err,
            next_run_at=next_at,
            mark_task_done=mark_done,
        )

        if err and task.get("kind") == "trading_day_time" and attempt < len(_RETRY_DELAYS_S):
            delay = _RETRY_DELAYS_S[attempt - 1]
            retry_at = _now() + timedelta(seconds=delay)
            t2 = store.get_task(owner=tid, task_id=task["id"])
            if t2:
                t2["next_run_at"] = retry_at.isoformat()
                store._persist_task(tid, t2)  # noqa: SLF001

        return {
            "ok": err is None,
            "run_id": run_id,
            "capability_id": cid,
            "text_preview": text[:160],
            "push": push,
            "error": err,
        }


def process_tenant_due(tid: str, *, now: datetime | None = None) -> list[dict[str, Any]]:
    now = now or _now()
    outs = []
    with tenant.use(tid):
        for task in store.list_due_calendar_tasks(owner=tid, now=now):
            planned = store.planned_for_key(task, now)
            outs.append(execute_task(task, planned_for=planned))
    return outs


def process_price_hits(tid: str, quotes: dict[str, Any]) -> list[dict[str, Any]]:
    outs = []
    with tenant.use(tid):
        hits = store.evaluate_price_alerts(owner=tid, quotes=quotes)
        for task in hits:
            last = task.get("_last")
            sched = task.get("schedule") or {}
            planned = store.planned_for_key(task, _now())
            outs.append(
                execute_task(
                    task,
                    planned_for=planned,
                    extra_params={
                        "code": sched.get("code"),
                        "price": sched.get("price"),
                        "op": "below" if "below" in str(sched.get("type")) else "above",
                        "last": last,
                    },
                )
            )
    return outs


def run_once_all() -> dict[str, Any]:
    from .accounts import active_tenant_ids
    from .db.config import db_enabled
    from .db.engine import get_engine

    if not db_enabled() or get_engine() is None:
        tenants = [tenant.OWNER]
        _log({"event": "schedule-once", "warning": "no_postgres_using_owner_file_fallback"})
    else:
        tenants = active_tenant_ids()

    was = tenant.is_strict()
    tenant.set_strict(True)
    results: list[dict[str, Any]] = []
    try:
        for tid in tenants:
            try:
                for r in process_tenant_due(tid):
                    results.append({"user": tid, **r})
            except Exception as e:  # noqa: BLE001
                results.append({"user": tid, "ok": False, "error": f"{type(e).__name__}: {e}"})
    finally:
        tenant.set_strict(was)
    return {"ok": True, "n": len(results), "results": results}


def run_loop(*, max_ticks: int | None = None) -> None:
    from .db.config import db_enabled
    from .db.engine import get_engine

    if not db_enabled() or get_engine() is None:
        _log({"event": "schedule-loop refuse", "reason": "postgres_required"})
        raise SystemExit(2)

    was = tenant.is_strict()
    tenant.set_strict(True)
    _log({"event": "schedule-loop start", "tick_sec": tick_interval_s()})
    done = 0
    try:
        while max_ticks is None or done < max_ticks:
            try:
                out = run_once_all()
                if out.get("n"):
                    _log({"event": "schedule-tick", "n": out.get("n"), "results": out.get("results")})
            except Exception as e:  # noqa: BLE001
                _log(
                    {
                        "event": "schedule-tick error",
                        "error": f"{type(e).__name__}: {str(e)[:200]}",
                    }
                )
            done += 1
            _time.sleep(tick_interval_s())
    finally:
        tenant.set_strict(was)
