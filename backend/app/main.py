"""LuckyCat API — 前后端分离后端（FastAPI + WebSocket）。"""

from __future__ import annotations

import asyncio
import json
import os
import threading
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import FastAPI, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

# Ensure repo src is importable when running as `uvicorn app.main:app`
import sys
from pathlib import Path

_REPO = Path(__file__).resolve().parents[2]
_SRC = _REPO / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from luckycat.board_view import (  # noqa: E402
    action_board_snapshot,
    holdings_dashboard_snapshot,
    load_latest_pipeline,
    load_signals,
    pipeline_summary,
    save_latest_pipeline,
)
from luckycat.portfolio_view import (  # noqa: E402
    refresh_and_persist,
    snapshot,
    update_cash_cny,
)
from luckycat.run_lock import pipeline_lock  # noqa: E402

TZ = timezone(timedelta(hours=8))

_lock = threading.Lock()
_state: dict[str, Any] = {
    "refreshing": False,
    # running / last_error 以 pipeline_lock 为准（见 _status）
}
_clients: set[WebSocket] = set()
_clients_lock = asyncio.Lock()


def _request_cancel(conversation_id: str) -> None:
    pipeline_lock.request_cancel(conversation_id)


def _clear_cancel(conversation_id: str) -> None:
    pipeline_lock.clear_cancel(conversation_id)


def _is_cancelled(conversation_id: str) -> bool:
    return pipeline_lock.is_cancelled(conversation_id)

class RunPortfolioBody(BaseModel):
    mode: str = "dry_run"
    gate: str | None = None
    async_mode: bool = Field(default=False, alias="async")

    model_config = {"populate_by_name": True}


class RunDailyBody(BaseModel):
    mode: str = "dry_run"
    gate: str | None = None
    force: bool = False
    notify: bool = True
    notify_always: bool = False


class NotifyTestBody(BaseModel):
    channel: str = "wechat"


class RunSymbolBody(BaseModel):
    code: str
    mode: str = "dry_run"


class ChatImage(BaseModel):
    data_url: str
    name: str | None = None


class ChatBody(BaseModel):
    message: str = ""
    conversation_id: str | None = None
    mode: str | None = None
    verify: bool = False
    async_mode: bool = Field(default=False, alias="async")
    images: list[ChatImage] | None = None

    model_config = {"populate_by_name": True}


class ChatCancelBody(BaseModel):
    conversation_id: str


def _status() -> dict[str, Any]:
    with _lock:
        st = dict(_state)
    snap = pipeline_lock.snapshot()
    st["running"] = snap["running"]
    st["last_error"] = snap["last_error"]
    return st


async def _broadcast(obj: dict[str, Any]) -> None:
    dead: list[WebSocket] = []
    payload = json.dumps(obj, ensure_ascii=False)
    async with _clients_lock:
        clients = list(_clients)
    for ws in clients:
        try:
            await ws.send_text(payload)
        except Exception:  # noqa: BLE001
            dead.append(ws)
    if dead:
        async with _clients_lock:
            for ws in dead:
                _clients.discard(ws)


def _run_in_thread(fn, *args, **kwargs):
    loop = asyncio.get_running_loop()
    return loop.run_in_executor(None, lambda: fn(*args, **kwargs))


@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
        from luckycat.follow_symbols import sync_follow_from_portfolio

        sync_follow_from_portfolio()
    except Exception:  # noqa: BLE001
        pass
    try:
        from luckycat.weixin_clawbot import start_inbound_supervisor

        start_inbound_supervisor()
    except Exception:  # noqa: BLE001
        pass
    try:
        yield
    finally:
        try:
            from luckycat.weixin_clawbot import stop_inbound_supervisor

            stop_inbound_supervisor()
        except Exception:  # noqa: BLE001
            pass


app = FastAPI(
    title="LuckyCat API",
    version="0.3.0",
    description="A股持仓复盘研究信号 API（纸面；非投资建议）",
    lifespan=lifespan,
)

_cors_all = os.environ.get("LUCKYCAT_CORS_ALL") == "1"
_origins = [
    o.strip()
    for o in os.environ.get(
        "LUCKYCAT_CORS_ORIGINS",
        "http://127.0.0.1:8080,http://localhost:8080,http://127.0.0.1:8000,http://localhost:8000",
    ).split(",")
    if o.strip()
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"] if _cors_all else _origins,
    allow_credentials=not _cors_all,
    allow_methods=["*"],
    allow_headers=["*"],
)


_AUTH_PUBLIC_PATHS = {
    "/healthz",
    "/api/auth/login",
    "/api/auth/logout",
    "/api/auth/me",
    "/docs",
    "/openapi.json",
    "/redoc",
}


@app.middleware("http")
async def luckycat_auth_middleware(request: Request, call_next):
    from luckycat import auth as luckycat_auth

    path = request.url.path
    if path in _AUTH_PUBLIC_PATHS or path.startswith("/docs") or path.startswith("/redoc"):
        return await call_next(request)
    if not path.startswith("/api/"):
        return await call_next(request)
    if not luckycat_auth.auth_configured():
        # 未配置凭据时不强制登录（本地开发）；生产 ECS 必须配置
        return await call_next(request)
    token = request.cookies.get(luckycat_auth.COOKIE_NAME)
    session = luckycat_auth.parse_session(token)
    if not session:
        return JSONResponse({"detail": "未登录"}, status_code=401)
    request.state.user = session.get("username")
    return await call_next(request)


class AuthLoginBody(BaseModel):
    username: str
    password: str


@app.post("/api/auth/login")
def api_auth_login(body: AuthLoginBody, response: Response) -> dict[str, Any]:
    from luckycat import auth as luckycat_auth

    if not luckycat_auth.auth_configured():
        raise HTTPException(503, "未配置登录凭据（LUCKYCAT_AUTH_*）")
    if not luckycat_auth.authenticate(body.username, body.password):
        raise HTTPException(401, "用户名或密码错误")
    token = luckycat_auth.issue_session(body.username.strip())
    kw = luckycat_auth.cookie_kwargs()
    response.set_cookie(value=token, **{k: v for k, v in kw.items() if k != "value"})
    return {"ok": True, "username": body.username.strip()}


@app.post("/api/auth/logout")
def api_auth_logout(response: Response) -> dict[str, Any]:
    from luckycat import auth as luckycat_auth

    kw = luckycat_auth.cookie_kwargs(clear=True)
    response.set_cookie(**kw)
    return {"ok": True}


@app.get("/api/auth/me")
def api_auth_me(request: Request) -> dict[str, Any]:
    from luckycat import auth as luckycat_auth

    if not luckycat_auth.auth_configured():
        return {"authenticated": True, "username": "dev", "auth_required": False}
    token = request.cookies.get(luckycat_auth.COOKIE_NAME)
    session = luckycat_auth.parse_session(token)
    if not session:
        return {"authenticated": False, "username": None, "auth_required": True}
    return {
        "authenticated": True,
        "username": session.get("username"),
        "auth_required": True,
    }


@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok", "service": "luckycat-api"}


@app.get("/api/status")
def api_status() -> dict[str, Any]:
    st = _status()
    try:
        st["fetched_at"] = snapshot().get("fetched_at")
    except Exception as e:  # noqa: BLE001
        st["snapshot_error"] = str(e)
    st["ws_clients"] = len(_clients)
    try:
        from luckycat.llm_client import llm_config

        cfg = llm_config()
        st["llm_ready"] = bool(cfg.get("ready"))
        st["llm_model"] = cfg.get("model")
        st["default_mode"] = "llm" if cfg.get("ready") else "dry_run"
    except Exception as e:  # noqa: BLE001
        st["llm_ready"] = False
        st["default_mode"] = "dry_run"
        st["llm_error"] = str(e)
    try:
        from luckycat.notify import feishu_webhook_url, wechat_configured, wechat_provider
        from luckycat.release_window import load_window_state

        st["feishu_configured"] = bool(feishu_webhook_url())
        st["wechat_configured"] = bool(wechat_configured())
        st["wechat_provider"] = wechat_provider() or None
        win = load_window_state()
        st["release_window"] = {
            "trading_day_count": win.get("trading_day_count") or 0,
            "target_trading_days": win.get("target_trading_days") or 3,
            "complete": bool(win.get("complete")),
        }
    except Exception as e:  # noqa: BLE001
        st["feishu_configured"] = False
        st["wechat_configured"] = False
        st["release_window_error"] = str(e)
    try:
        from luckycat.db.config import database_url, db_enabled, dual_write_enabled
        from luckycat.db.engine import db_ping

        st["db_enabled"] = db_enabled()
        st["db_configured"] = bool(database_url())
        st["db_dual_write"] = dual_write_enabled()
        st["db"] = db_ping()
    except Exception as e:  # noqa: BLE001
        st["db_enabled"] = False
        st["db_error"] = str(e)
    return st


@app.get("/api/holdings")
def api_holdings() -> dict[str, Any]:
    try:
        from luckycat.follow_symbols import sync_follow_from_portfolio

        sync_follow_from_portfolio()
        return snapshot()
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, str(e)) from e


class PortfolioCashBody(BaseModel):
    cash_cny: float | None = None
    clear: bool = False


@app.patch("/api/portfolio/cash")
def api_portfolio_cash(body: PortfolioCashBody) -> dict[str, Any]:
    """纸面现金可填；clear=true 恢复未填写（yaml null）。仓位占比分母含现金。"""
    try:
        snap = update_cash_cny(body.cash_cny, clear=bool(body.clear))
        return {
            "ok": True,
            "cash_cny": snap.get("cash_cny"),
            "cash_filled": snap.get("cash_filled"),
            "cash_updated_at": snap.get("cash_updated_at"),
            "totals": snap.get("totals"),
        }
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, str(e)) from e


@app.get("/api/dashboard")
def api_dashboard(quotes: bool = True) -> dict[str, Any]:
    """P1 持仓大盘：持仓 + 行内信号 + 为什么字段。默认附带 realtime 现价/涨跌。"""
    try:
        from luckycat.follow_symbols import sync_follow_from_portfolio

        sync_follow_from_portfolio()
        return holdings_dashboard_snapshot(quotes=quotes)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, str(e)) from e


@app.get("/api/board")
def api_board(quotes: bool = True, overlay: bool = True) -> dict[str, Any]:
    """日更买卖板。默认附带 realtime 现价/涨跌，并合并今日盘中 overlay。"""
    try:
        from luckycat.board_view import apply_intraday_overlay, attach_realtime_quotes

        board = action_board_snapshot()
        if overlay:
            apply_intraday_overlay(board)
        if quotes:
            attach_realtime_quotes(board)
        return board
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, str(e)) from e


@app.get("/api/signals")
def api_signals(as_of: str | None = None) -> dict[str, Any]:
    try:
        return load_signals(as_of)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, str(e)) from e


class FollowAddBody(BaseModel):
    code: str
    name: str | None = None
    kind: str | None = None
    note: str | None = None


@app.get("/api/follow")
def api_list_follow(quotes: bool = True) -> dict[str, Any]:
    """关注列表。默认附带腾讯/新浪实时现价与涨跌（与盯盘/大盘同源，不造数）。"""
    from luckycat.follow_symbols import (
        analysis_universe_codes,
        list_follow_symbols,
        sync_follow_from_portfolio,
    )

    sync = sync_follow_from_portfolio()
    symbols = list_follow_symbols()
    out: dict[str, Any] = {
        "symbols": symbols,
        "universe": analysis_universe_codes(),
        "sync": sync,
    }
    if quotes and symbols:
        from a_share_data.realtime import fetch_realtime_quotes

        codes = [str(s.get("code") or "") for s in symbols if s.get("code")]
        try:
            rt = fetch_realtime_quotes(codes)
        except Exception as e:  # noqa: BLE001
            for row in symbols:
                row["last"] = None
                row["chg"] = None
                row["chg_pct"] = None
                row["prev_close"] = None
                row["quote_time"] = None
                row["quote_error"] = f"{type(e).__name__}: {e}"
            out["quotes_meta"] = {
                "fetched_at": None,
                "provider": None,
                "errors": {"_all": f"{type(e).__name__}: {e}"},
            }
            return out
        qmap = rt.get("quotes") or {}
        errors = rt.get("errors") or {}
        for row in symbols:
            code = str(row.get("code") or "")
            q = qmap.get(code) or {}
            row["last"] = q.get("last")
            row["chg"] = q.get("chg")
            row["chg_pct"] = q.get("chg_pct")
            row["prev_close"] = q.get("prev_close")
            row["quote_time"] = q.get("quote_time")
            if code in errors and not q:
                row["quote_error"] = errors[code]
            else:
                row.pop("quote_error", None)
            if not row.get("name") and q.get("name"):
                row["name"] = q.get("name")
        out["quotes_meta"] = {
            "fetched_at": rt.get("fetched_at"),
            "provider": rt.get("provider"),
            "errors": errors,
        }
    return out


@app.post("/api/follow")
def api_add_follow(body: FollowAddBody) -> dict[str, Any]:
    from luckycat.follow_symbols import add_follow_symbol

    try:
        return add_follow_symbol(
            body.code, name=body.name, kind=body.kind, note=body.note
        )
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@app.delete("/api/follow/{code}")
def api_delete_follow(code: str) -> dict[str, Any]:
    from luckycat.follow_symbols import remove_follow_symbol

    try:
        return remove_follow_symbol(code)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@app.get("/api/pipeline/latest")
def api_pipeline_latest() -> dict[str, Any]:
    latest = load_latest_pipeline()
    return latest or {"empty": True}


@app.get("/api/alerts")
def api_alerts(as_of: str | None = None) -> dict[str, Any]:
    """阶段 3：相对昨日动作变化（internal/alerts）。"""
    from luckycat.alerts import alerts_dir, load_alerts
    from luckycat.board_view import latest_as_of

    day = as_of or latest_as_of()
    data = load_alerts(day)
    latest_md = alerts_dir() / "latest.md"
    return {
        "as_of": day,
        "empty": data is None,
        "alert": data,
        "latest_md": latest_md.read_text(encoding="utf-8") if latest_md.exists() else None,
    }


@app.get("/api/watch/status")
def api_watch_status(history: bool = False) -> dict[str, Any]:
    """盘中盯盘：上次/下次运行、今日触发数、今日模型调用数、最近盘中提醒。

    默认 recent_alerts = 今日 ∩ 当前分析宇宙（无 code 的系统提醒保留）；
    `history=1` 时不过滤宇宙（仍限今日文件）。
    """
    from luckycat.intraday_buy import buy_config_knobs
    from luckycat.intraday_watch import status

    try:
        out = status(history=history)
        knobs = buy_config_knobs()
        thr = dict(out.get("thresholds") or {})
        thr["no_chase_pct"] = knobs["no_chase_pct"]
        thr["no_chase_pct_20cm"] = knobs["no_chase_pct_20cm"]
        out["thresholds"] = thr
        out["llm_buy_enabled"] = knobs["llm_buy_enabled"]
        out["operator"] = {"can_run": True, "can_force": True}
        return out
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, str(e)) from e


class WatchSettingsBody(BaseModel):
    overrides: dict[str, Any] = Field(default_factory=dict)


@app.get("/api/watch/settings")
def api_watch_settings_get() -> dict[str, Any]:
    """盯盘安全子集阈值：默认 / 覆盖 / env / 生效值（不含密钥）。"""
    from luckycat.watch_settings import effective_settings

    try:
        return effective_settings()
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, str(e)) from e


@app.put("/api/watch/settings")
def api_watch_settings_put(body: WatchSettingsBody) -> dict[str, Any]:
    """更新盯盘安全子集覆盖值；env 仍优先于覆盖。"""
    from luckycat.watch_settings import effective_settings, save_overrides

    try:
        cleaned = save_overrides(body.overrides or {})
        out = effective_settings()
        out["saved"] = cleaned
        out["ok"] = True
        return out
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, str(e)) from e


class WatchRunBody(BaseModel):
    force: bool = False
    notify: bool = True
    use_llm: bool = True


_WATCH_RUN_GATE = threading.Lock()
_WATCH_RUN_LAST = 0.0
_WATCH_RUN_BUSY = False


@app.post("/api/watch/run")
def api_watch_run(request: Request, body: WatchRunBody) -> dict[str, Any]:
    """立即跑一轮盘中盯盘。已登录即操作员；盘外可 force。"""
    import time

    from luckycat.intraday_watch import run_once

    global _WATCH_RUN_LAST, _WATCH_RUN_BUSY
    now = time.time()
    with _WATCH_RUN_GATE:
        if _WATCH_RUN_BUSY:
            raise HTTPException(409, "已有一轮盯盘在跑")
        if now - _WATCH_RUN_LAST < 60:
            raise HTTPException(429, "距上次跑一轮不足 60 秒")
        _WATCH_RUN_BUSY = True
        _WATCH_RUN_LAST = now
    try:
        result = run_once(
            force=bool(body.force),
            notify=bool(body.notify),
            use_llm=bool(body.use_llm),
            username=getattr(request.state, "user", None),
        )
        if result.get("skipped"):
            return {
                "ok": True,
                "skipped": True,
                "reason": result.get("reason") or "skipped",
                "ran_at": result.get("at"),
                "summary": None,
            }
        return {
            "ok": bool(result.get("ok", True)),
            "skipped": False,
            "reason": None,
            "ran_at": result.get("at"),
            "summary": {
                "triggers": result.get("new_triggers"),
                "alerts": len(result.get("alerts") or []),
                "pushes_sent": sum(
                    1 for p in (result.get("pushes") or []) if p.get("ok")
                ),
                "llm_calls": result.get("llm_calls"),
                "llm_buy_calls": result.get("llm_buy_calls"),
                "errors": result.get("errors") or [],
            },
        }
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, str(e)) from e
    finally:
        with _WATCH_RUN_GATE:
            _WATCH_RUN_BUSY = False


@app.get("/api/ledger")
def api_ledger(as_of: str | None = None) -> dict[str, Any]:
    """阶段 3：纸面台账快照。"""
    from luckycat.board_view import latest_as_of
    from luckycat.paper_ledger import load_ledger

    day = as_of or latest_as_of()
    data = load_ledger(day)
    return {"as_of": day, "empty": data is None, "ledger": data}


@app.get("/api/release-window")
def api_release_window() -> dict[str, Any]:
    """opc release-gated：3 交易日观察窗口状态。"""
    from luckycat.release_window import load_window_state, window_dir

    state = load_window_state()
    readme = window_dir() / "README.md"
    return {
        "state": state,
        "readme": readme.read_text(encoding="utf-8") if readme.exists() else None,
    }


def _do_refresh() -> dict[str, Any]:
    with _lock:
        if _state["refreshing"]:
            raise RuntimeError("已有刷新在进行中")
        _state["refreshing"] = True
    pipeline_lock.set_error(None)
    try:
        return refresh_and_persist()
    except Exception as e:  # noqa: BLE001
        pipeline_lock.set_error(str(e))
        raise
    finally:
        with _lock:
            _state["refreshing"] = False


def _do_run_portfolio(*, gate: str | None, mode: str) -> dict[str, Any]:
    from luckycat.graph import run_portfolio

    gen = pipeline_lock.acquire()
    try:
        today = datetime.now(TZ).strftime("%Y-%m-%d")
        result = run_portfolio(mode=mode or "dry_run", as_of=today, liquidity_gate=gate)
        summary = pipeline_summary(result)
        save_latest_pipeline(summary)
        return summary
    except Exception as e:  # noqa: BLE001
        pipeline_lock.set_error(str(e))
        raise
    finally:
        pipeline_lock.release(gen)


def _do_run_symbol(code: str, *, mode: str) -> dict[str, Any]:
    from luckycat.graph import run_symbol

    result = run_symbol(code, mode=mode or "dry_run")
    summary = pipeline_summary(result)
    save_latest_pipeline(summary)
    card = (result.get("signals") or {}).get(code)
    return {"summary": summary, "card": card, "errors": result.get("errors") or []}


async def _job_refresh() -> None:
    await _broadcast({"type": "status", "data": {**_status(), "refreshing": True}})
    try:
        data = await _run_in_thread(_do_refresh)
        await _broadcast({"type": "holdings", "data": data})
    except Exception as e:  # noqa: BLE001
        await _broadcast({"type": "error", "message": str(e)})
    finally:
        await _broadcast({"type": "status", "data": _status()})


async def _job_run_portfolio(*, gate: str | None, mode: str) -> dict[str, Any] | None:
    await _broadcast({"type": "status", "data": {**_status(), "running": True}})
    try:
        summary = await _run_in_thread(_do_run_portfolio, gate=gate, mode=mode)
        await _broadcast({"type": "pipeline", "data": summary})
        if summary.get("board"):
            await _broadcast({"type": "board", "data": summary["board"]})
        try:
            await _broadcast({"type": "holdings", "data": snapshot()})
        except Exception:  # noqa: BLE001
            pass
        return summary
    except Exception as e:  # noqa: BLE001
        await _broadcast({"type": "error", "message": str(e)})
        return None
    finally:
        await _broadcast({"type": "status", "data": _status()})


@app.post("/api/refresh")
async def api_refresh(async_mode: bool = False) -> dict[str, Any]:
    if async_mode:
        asyncio.create_task(_job_refresh())
        return {"ok": True, "refreshing": True}
    try:
        await _broadcast({"type": "status", "data": {**_status(), "refreshing": True}})
        data = await _run_in_thread(_do_refresh)
        await _broadcast({"type": "holdings", "data": data})
        await _broadcast({"type": "status", "data": _status()})
        return data
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, str(e)) from e


@app.post("/api/run-portfolio")
async def api_run_portfolio(body: RunPortfolioBody) -> dict[str, Any]:
    if body.async_mode:
        asyncio.create_task(_job_run_portfolio(gate=body.gate, mode=body.mode))
        return {"ok": True, "running": True}
    try:
        summary = await _run_in_thread(
            _do_run_portfolio, gate=body.gate, mode=body.mode
        )
        await _broadcast({"type": "pipeline", "data": summary})
        if summary.get("board"):
            await _broadcast({"type": "board", "data": summary["board"]})
        return summary
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, str(e)) from e


@app.post("/api/run-daily")
async def api_run_daily(body: RunDailyBody) -> dict[str, Any]:
    """交易日日更：复盘 + 纸面台账 + alerts + 微信/飞书通知。"""

    def _do() -> dict[str, Any]:
        from luckycat.daily_job import run_daily

        return run_daily(
            mode=body.mode or "dry_run",
            liquidity_gate=body.gate,
            force=body.force,
            notify=body.notify,
            notify_even_if_unchanged=body.notify_always,
        )

    try:
        out = await _run_in_thread(_do)
        if out.get("board_path"):
            await _broadcast({"type": "daily", "data": out})
        return out
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, str(e)) from e


class WechatSettingsBody(BaseModel):
    provider: str | None = None
    token: str | None = None
    uids: str | None = None
    clear_token: bool = False


def _request_owner(request: Request) -> str | None:
    return getattr(request.state, "user", None)


@app.get("/api/notify/wechat")
def api_notify_wechat_get(request: Request) -> dict[str, Any]:
    """微信推送设置（安全视图：无完整 Token）。"""
    from luckycat.notify_settings import wechat_settings_public

    try:
        return wechat_settings_public(owner=_request_owner(request))
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, str(e)) from e


@app.put("/api/notify/wechat")
def api_notify_wechat_put(request: Request, body: WechatSettingsBody) -> dict[str, Any]:
    """保存微信推送覆盖到 internal/notify/wechat.json；env 仍优先。"""
    from luckycat.notify_settings import save_wechat_settings, wechat_settings_public

    try:
        out = save_wechat_settings(
            provider=body.provider,
            token=body.token,
            uids=body.uids,
            clear_token=bool(body.clear_token),
        )
        # 覆盖返回中的 clawbot 视图为当前登录用户
        pub = wechat_settings_public(owner=_request_owner(request))
        out = {**out, **{k: pub[k] for k in ("clawbot", "luckycat_username") if k in pub}}
        out["saved"] = True
        return out
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, str(e)) from e


class WeixinLoginStartBody(BaseModel):
    force: bool = False


class WeixinLoginPollBody(BaseModel):
    session_id: str
    verify_code: str | None = None


@app.post("/api/notify/weixin/login/start")
async def api_weixin_login_start(
    request: Request, body: WeixinLoginStartBody | None = None
) -> dict[str, Any]:
    """发起个人微信 ClawBot 扫码登录；绑定当前登录账号。"""

    force = bool(body.force) if body else False
    owner = _request_owner(request)

    def _do() -> dict[str, Any]:
        from luckycat.weixin_clawbot import start_login

        return start_login(force=force, owner_username=owner)

    try:
        return await _run_in_thread(_do)
    except PermissionError as e:
        raise HTTPException(403, str(e)) from e
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, str(e)[:300]) from e


@app.post("/api/notify/weixin/login/poll")
async def api_weixin_login_poll(request: Request, body: WeixinLoginPollBody) -> dict[str, Any]:
    """长轮询扫码状态；confirmed 时落盘凭据到当前账号（脱敏响应）。"""

    session_id = (body.session_id or "").strip()
    if not session_id:
        raise HTTPException(422, "缺少 session_id")
    owner = _request_owner(request)

    def _do() -> dict[str, Any]:
        from luckycat.weixin_clawbot import poll_login

        return poll_login(session_id, verify_code=body.verify_code, owner_username=owner)

    try:
        out = await _run_in_thread(_do)
        if isinstance(out, dict):
            for k in ("bot_token", "token", "Authorization"):
                out.pop(k, None)
        return out
    except PermissionError as e:
        raise HTTPException(403, str(e)) from e
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, str(e)[:300]) from e


@app.post("/api/notify/weixin/logout")
def api_weixin_logout(request: Request) -> dict[str, Any]:
    """清除当前登录账号的 ClawBot 凭据。"""
    from luckycat.notify_settings import wechat_settings_public
    from luckycat.weixin_clawbot import disconnect

    owner = _request_owner(request)
    try:
        out = disconnect(owner=owner)
        pub = wechat_settings_public(owner=owner)
        return {**out, "wechat": pub}
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, str(e)[:300]) from e


@app.post("/api/notify/test")
async def api_notify_test(body: NotifyTestBody | None = None) -> dict[str, Any]:
    """手动发一条测试推送，验证 WECHAT_PUSH_* / FEISHU_WEBHOOK。"""

    channel = (body.channel if body else "wechat") or "wechat"

    def _do() -> dict[str, Any]:
        from luckycat.notify import send_test_message

        return send_test_message(channel)

    try:
        out = await _run_in_thread(_do)
        # 绝不把可能含 token 的原始错误全文直接放大；已有通道层 scrub
        if isinstance(out, dict) and out.get("error"):
            from luckycat.notify import wechat_token
            from luckycat.weixin_clawbot import load_credentials

            tok = wechat_token()
            err = str(out.get("error"))
            if tok and tok in err:
                err = err.replace(tok, "***")
            bot = str(load_credentials().get("bot_token") or "")
            if bot and bot in err:
                err = err.replace(bot, "***")
            out = {**out, "error": err}
        return out
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, str(e)) from e


@app.post("/api/run-symbol")
async def api_run_symbol(body: RunSymbolBody) -> dict[str, Any]:
    code = body.code.strip()
    if not code:
        raise HTTPException(400, "缺少 code")
    try:
        out = await _run_in_thread(_do_run_symbol, code, mode=body.mode)
        if out.get("summary"):
            await _broadcast({"type": "pipeline", "data": out["summary"]})
            board = (out["summary"] or {}).get("board")
            if board:
                await _broadcast({"type": "board", "data": board})
        return out
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, str(e)) from e


def _default_chat_mode() -> str:
    try:
        from luckycat.llm_client import llm_config

        return "llm" if llm_config().get("ready") else "dry_run"
    except Exception:  # noqa: BLE001
        return "dry_run"


def _do_chat(
    *,
    message: str,
    conversation_id: str | None,
    mode: str,
    verify: bool,
    images: list[dict[str, Any]] | None = None,
    owner: str | None = None,
    step_queue: list[dict[str, Any]] | None = None,
    manage_lock: bool = True,
    lock_generation: int | None = None,
) -> dict[str, Any]:
    from luckycat.chat_runner import run_chat

    cid = conversation_id or ""
    gen = lock_generation
    if manage_lock:
        gen = pipeline_lock.acquire()
    if cid:
        _clear_cancel(cid)
    try:

        def on_step(evt: dict[str, Any]) -> None:
            if step_queue is not None:
                step_queue.append({"kind": "step", **evt})

        def on_llm_delta(evt: dict[str, Any]) -> None:
            if step_queue is not None:
                step_queue.append({"kind": "llm", **evt})

        def on_card(card: dict[str, Any]) -> None:
            if step_queue is not None:
                step_queue.append(
                    {"kind": "card", "code": card.get("code"), "card": card}
                )

        return run_chat(
            message,
            mode=mode,
            conversation_id=conversation_id,
            verify=verify,
            images=images,
            owner=owner,
            on_step=on_step,
            on_llm_delta=on_llm_delta,
            on_card=on_card,
            should_cancel=(lambda: _is_cancelled(cid)) if cid else None,
        )
    except Exception as e:  # noqa: BLE001
        pipeline_lock.set_error(str(e))
        raise
    finally:
        if cid:
            _clear_cancel(cid)
        if manage_lock:
            pipeline_lock.release(gen)


async def _job_chat(
    *,
    message: str,
    conversation_id: str,
    mode: str,
    verify: bool,
    images: list[dict[str, Any]] | None = None,
    owner: str | None = None,
) -> dict[str, Any] | None:
    try:
        gen = pipeline_lock.acquire()
    except RuntimeError:
        await _broadcast({"type": "error", "message": "已有流水线在运行"})
        return None

    await _broadcast(
        {
            "type": "chat_status",
            "data": {"running": True, "conversation_id": conversation_id},
        }
    )
    await _broadcast({"type": "status", "data": {**_status(), "running": True}})
    step_queue: list[dict[str, Any]] = []

    async def pump() -> None:
        idx = 0
        while True:
            while idx < len(step_queue):
                evt = step_queue[idx]
                idx += 1
                kind = evt.get("kind") or "step"
                if kind == "llm":
                    msg_type = "chat_llm"
                elif kind == "card":
                    msg_type = "chat_card"
                else:
                    msg_type = "chat_step"
                await _broadcast(
                    {
                        "type": msg_type,
                        "data": {**evt, "conversation_id": conversation_id},
                    }
                )
            await asyncio.sleep(0.05)
            still = pipeline_lock.snapshot()["running"]
            if not still and idx >= len(step_queue):
                break

    pump_task = asyncio.create_task(pump())
    try:
        out = await _run_in_thread(
            _do_chat,
            message=message,
            conversation_id=conversation_id,
            mode=mode,
            verify=verify,
            images=images,
            owner=owner,
            step_queue=step_queue,
            manage_lock=False,
            lock_generation=gen,
        )
        await asyncio.sleep(0.12)
        await _broadcast({"type": "chat_result", "data": out})
        if out.get("summary"):
            await _broadcast({"type": "pipeline", "data": out["summary"]})
            board = (out.get("summary") or {}).get("board")
            if board:
                await _broadcast({"type": "board", "data": board})
        return out
    except Exception as e:  # noqa: BLE001
        await _broadcast({"type": "error", "message": str(e)})
        return None
    finally:
        pipeline_lock.release(gen)
        await asyncio.sleep(0.15)
        pump_task.cancel()
        await _broadcast({"type": "status", "data": _status()})
        await _broadcast(
            {
                "type": "chat_status",
                "data": {"running": False, "conversation_id": conversation_id},
            }
        )


def _chat_images_payload(body: ChatBody) -> list[dict[str, Any]]:
    return [
        {"data_url": img.data_url, "name": img.name}
        for img in (body.images or [])
        if img and img.data_url
    ]


@app.post("/api/chat")
async def api_chat(request: Request, body: ChatBody) -> dict[str, Any]:
    import uuid

    message = (body.message or "").strip()
    images = _chat_images_payload(body)
    if not message and not images:
        raise HTTPException(400, "缺少 message")
    mode = (body.mode or "").strip() or _default_chat_mode()
    conversation_id = (body.conversation_id or "").strip() or uuid.uuid4().hex[:12]
    owner = str(getattr(request.state, "user", None) or "").strip() or None
    if body.async_mode:
        asyncio.create_task(
            _job_chat(
                message=message,
                conversation_id=conversation_id,
                mode=mode,
                verify=body.verify,
                images=images,
                owner=owner,
            )
        )
        return {
            "ok": True,
            "running": True,
            "conversation_id": conversation_id,
            "mode": mode,
        }
    step_queue: list[dict[str, Any]] = []
    try:

        async def pump() -> None:
            idx = 0
            while True:
                while idx < len(step_queue):
                    evt = step_queue[idx]
                    idx += 1
                    kind = evt.get("kind") or "step"
                    msg_type = {"llm": "chat_llm", "card": "chat_card"}.get(kind, "chat_step")
                    await _broadcast(
                        {
                            "type": msg_type,
                            "data": {
                                **evt,
                                "conversation_id": conversation_id,
                            },
                        }
                    )
                await asyncio.sleep(0.05)
                still = pipeline_lock.snapshot()["running"]
                if not still and idx >= len(step_queue):
                    break

        await _broadcast({"type": "status", "data": {**_status(), "running": True}})
        pump_task = asyncio.create_task(pump())
        try:
            out = await _run_in_thread(
                _do_chat,
                message=message,
                conversation_id=conversation_id,
                mode=mode,
                verify=body.verify,
                images=images,
                owner=owner,
                step_queue=step_queue,
                manage_lock=True,
            )
            await asyncio.sleep(0.1)
            await _broadcast({"type": "chat_result", "data": out})
            return out
        finally:
            pump_task.cancel()
            await _broadcast({"type": "status", "data": _status()})
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, str(e)) from e


@app.post("/api/chat/stream")
async def api_chat_stream(request: Request, body: ChatBody):
    """SSE：步骤与 LLM 增量与落盘同源事件推送。"""
    import uuid

    from fastapi.responses import StreamingResponse
    from luckycat.graph import PipelineCancelled

    message = (body.message or "").strip()
    images = _chat_images_payload(body)
    if not message and not images:
        raise HTTPException(400, "缺少 message")
    mode = (body.mode or "").strip() or _default_chat_mode()
    conversation_id = (body.conversation_id or "").strip() or uuid.uuid4().hex[:12]
    owner = str(getattr(request.state, "user", None) or "").strip() or None
    step_queue: list[dict[str, Any]] = []

    def sse(event: str, data: dict[str, Any]) -> str:
        return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"

    async def event_gen():
        yield sse(
            "meta",
            {"conversation_id": conversation_id, "mode": mode, "running": True},
        )
        try:
            lock_gen = pipeline_lock.acquire()
        except RuntimeError:
            yield sse("error", {"message": "已有流水线在运行", "step": "busy"})
            yield sse("done", {"ok": False})
            return

        pump_alive = True

        async def pump():
            idx = 0
            while pump_alive:
                while idx < len(step_queue):
                    evt = step_queue[idx]
                    idx += 1
                    kind = evt.get("kind") or "step"
                    if kind == "llm":
                        yield_evt = ("llm", {**evt, "conversation_id": conversation_id})
                    elif kind == "card":
                        yield_evt = ("card", {**evt, "conversation_id": conversation_id})
                    else:
                        yield_evt = ("step", {**evt, "conversation_id": conversation_id})
                    # store for outer gen via queue
                    await out_q.put(yield_evt)
                await asyncio.sleep(0.04)
                still = pipeline_lock.snapshot()["running"]
                if not still and idx >= len(step_queue):
                    break
            await out_q.put(None)

        out_q: asyncio.Queue = asyncio.Queue()
        pump_task = asyncio.create_task(pump())
        # _run_in_thread 已返回 Future，勿再 create_task
        task = _run_in_thread(
            _do_chat,
            message=message,
            conversation_id=conversation_id,
            mode=mode,
            verify=body.verify,
            images=images,
            owner=owner,
            step_queue=step_queue,
            manage_lock=False,
            lock_generation=lock_gen,
        )
        last_ping = time.monotonic()
        try:
            while True:
                if task.done() and out_q.empty():
                    await asyncio.sleep(0.08)
                    if out_q.empty():
                        break
                try:
                    item = await asyncio.wait_for(out_q.get(), timeout=0.2)
                except asyncio.TimeoutError:
                    # 保活注释，避免 Cloudflare/Nginx 空闲断流（约 100s）
                    if time.monotonic() - last_ping >= 15:
                        yield ": keepalive\n\n"
                        last_ping = time.monotonic()
                    continue
                if item is None:
                    break
                ev_name, payload = item
                yield sse(ev_name, payload)
                last_ping = time.monotonic()
                await _broadcast(
                    {
                        "type": {"llm": "chat_llm", "card": "chat_card"}.get(ev_name, "chat_step"),
                        "data": payload,
                    }
                )
            try:
                out = await task
            except PipelineCancelled as e:
                yield sse(
                    "error",
                    {
                        "message": str(e),
                        "step": "cancelled",
                        "conversation_id": conversation_id,
                    },
                )
                yield sse("done", {"ok": False, "cancelled": True})
                return
            except Exception as e:  # noqa: BLE001
                yield sse(
                    "error",
                    {
                        "message": str(e),
                        "step": "error",
                        "conversation_id": conversation_id,
                    },
                )
                yield sse("done", {"ok": False})
                return
            await _broadcast({"type": "chat_result", "data": out})
            yield sse("result", out)
            yield sse("done", {"ok": True, "run_id": out.get("run_id")})
        finally:
            pump_alive = False
            # 正常/异常结束：按 generation 释放；若已被 cancel force_release，则 no-op
            pipeline_lock.release(lock_gen)
            pump_task.cancel()
            await _broadcast({"type": "status", "data": _status()})

    return StreamingResponse(
        event_gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@app.post("/api/chat/cancel")
def api_chat_cancel(body: ChatCancelBody) -> dict[str, Any]:
    cid = (body.conversation_id or "").strip()
    if not cid:
        raise HTTPException(400, "缺少 conversation_id")
    # 必须同时标 conversation 取消 + 清全局 running，否则前端会一直卡「已有流水线在运行」
    out = pipeline_lock.cancel_and_unlock(cid)
    return {"ok": True, **out}


@app.get("/api/runs")
def api_list_runs(
    limit: int = 50,
    conversation_id: str | None = None,
    status: str | None = None,
) -> dict[str, Any]:
    from luckycat.run_store import list_runs, retention_days

    return {
        "runs": list_runs(
            limit=min(max(limit, 1), 200),
            conversation_id=conversation_id,
            status=status,
        ),
        "retention_days": retention_days(),
    }


@app.get("/api/runs/{run_id}")
def api_get_run(run_id: str) -> dict[str, Any]:
    from luckycat.run_store import load_run

    try:
        return load_run(run_id)
    except FileNotFoundError as e:
        raise HTTPException(404, "run 不存在") from e


@app.get("/api/runs/{run_id}/files")
def api_run_files(run_id: str) -> dict[str, Any]:
    from luckycat.run_store import list_run_files

    return {"run_id": run_id, "files": list_run_files(run_id)}


@app.get("/api/runs/{run_id}/files/{name:path}")
def api_run_file(run_id: str, name: str):
    from fastapi.responses import PlainTextResponse
    from luckycat.run_store import read_run_file

    try:
        text, media = read_run_file(run_id, name)
    except FileNotFoundError as e:
        raise HTTPException(404, "文件不存在") from e
    return PlainTextResponse(text, media_type=media)


@app.get("/api/conversations")
def api_list_conversations(limit: int = 40) -> dict[str, Any]:
    from luckycat.chat_runner import list_conversations_tree

    return {
        "conversations": list_conversations_tree(limit=min(max(limit, 1), 100)),
    }


class ProjectCreateBody(BaseModel):
    name: str = "新项目"


class ProjectRenameBody(BaseModel):
    name: str


class ConversationProjectBody(BaseModel):
    project_id: str | None = None


@app.get("/api/chat-projects")
def api_list_chat_projects() -> dict[str, Any]:
    from luckycat.chat_projects import list_projects

    return {"projects": list_projects()}


@app.post("/api/chat-projects")
def api_create_chat_project(body: ProjectCreateBody) -> dict[str, Any]:
    from luckycat.chat_projects import create_project

    return create_project(body.name)


@app.patch("/api/chat-projects/{project_id}")
def api_rename_chat_project(project_id: str, body: ProjectRenameBody) -> dict[str, Any]:
    from luckycat.chat_projects import rename_project

    try:
        return rename_project(project_id, body.name)
    except KeyError as e:
        raise HTTPException(404, "项目不存在") from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@app.delete("/api/chat-projects/{project_id}")
def api_delete_chat_project(project_id: str, ungroup: bool = True) -> dict[str, Any]:
    from luckycat.chat_projects import delete_project

    return delete_project(project_id, ungroup=ungroup)


@app.patch("/api/conversations/{conversation_id}/project")
def api_set_conversation_project(
    conversation_id: str, body: ConversationProjectBody
) -> dict[str, Any]:
    from luckycat.chat_projects import set_conversation_project

    try:
        return set_conversation_project(conversation_id, body.project_id)
    except KeyError as e:
        raise HTTPException(404, "项目不存在") from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@app.delete("/api/conversations/{conversation_id}")
def api_delete_conversation(conversation_id: str) -> dict[str, Any]:
    from luckycat.chat_runner import delete_conversation

    try:
        return delete_conversation(conversation_id)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@app.get("/api/conversations/{conversation_id}/messages")
def api_conversation_messages(conversation_id: str, limit: int = 200) -> dict[str, Any]:
    from luckycat.run_store import list_messages

    return {
        "conversation_id": conversation_id,
        "messages": list_messages(conversation_id, limit=min(max(limit, 1), 500)),
    }


@app.get("/api/conversations/{conversation_id}/files")
def api_conversation_files(conversation_id: str) -> dict[str, Any]:
    from luckycat.chat_runner import list_conversation_files

    return {
        "conversation_id": conversation_id,
        "files": list_conversation_files(conversation_id),
    }


@app.get("/api/conversations/{conversation_id}/files/{name}")
def api_conversation_file(conversation_id: str, name: str):
    from fastapi.responses import PlainTextResponse, Response
    from luckycat.chat_runner import read_conversation_bytes

    try:
        data, media = read_conversation_bytes(conversation_id, name)
    except FileNotFoundError as e:
        raise HTTPException(404, "文件不存在") from e
    if media.startswith("image/"):
        return Response(content=data, media_type=media)
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as e:
        raise HTTPException(415, "非文本文件") from e
    return PlainTextResponse(text, media_type=media)


@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket) -> None:
    await ws.accept()
    async with _clients_lock:
        _clients.add(ws)
    try:
        await ws.send_text(json.dumps({"type": "status", "data": _status()}, ensure_ascii=False))
        try:
            await ws.send_text(
                json.dumps({"type": "holdings", "data": snapshot()}, ensure_ascii=False)
            )
            board = action_board_snapshot()
            await ws.send_text(json.dumps({"type": "board", "data": board}, ensure_ascii=False))
            latest = load_latest_pipeline()
            if latest:
                await ws.send_text(
                    json.dumps({"type": "pipeline", "data": latest}, ensure_ascii=False)
                )
        except Exception as e:  # noqa: BLE001
            await ws.send_text(
                json.dumps({"type": "error", "message": str(e)}, ensure_ascii=False)
            )

        while True:
            raw = await ws.receive_text()
            try:
                msg = json.loads(raw)
            except Exception:  # noqa: BLE001
                continue
            op = (msg or {}).get("op")
            if op in {"subscribe", "snapshot"}:
                await ws.send_text(
                    json.dumps({"type": "holdings", "data": snapshot()}, ensure_ascii=False)
                )
                await ws.send_text(
                    json.dumps(
                        {"type": "board", "data": action_board_snapshot()},
                        ensure_ascii=False,
                    )
                )
                await ws.send_text(
                    json.dumps({"type": "status", "data": _status()}, ensure_ascii=False)
                )
                latest = load_latest_pipeline()
                if latest:
                    await ws.send_text(
                        json.dumps({"type": "pipeline", "data": latest}, ensure_ascii=False)
                    )
            elif op == "refresh":
                asyncio.create_task(_job_refresh())
            elif op == "run_portfolio":
                asyncio.create_task(
                    _job_run_portfolio(
                        gate=msg.get("gate"),
                        mode=msg.get("mode") or "dry_run",
                    )
                )
            elif op == "ping":
                await ws.send_text(
                    json.dumps(
                        {"type": "pong", "ts": datetime.now(TZ).isoformat()},
                        ensure_ascii=False,
                    )
                )
    except WebSocketDisconnect:
        pass
    finally:
        async with _clients_lock:
            _clients.discard(ws)
