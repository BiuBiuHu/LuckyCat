"""盘中盯盘：交易时段内按固定间隔检查持仓与关注板块。

流程：轻量实时报价 → 规则判断 → 只有卖出侧规则新触发时才调模型做单票复判
→ 卖出/减仓写入当日 alerts 并走微信通道（与日更共用去重键）。
盘中不推买入；不下单；所有输出带免责声明。
"""

from __future__ import annotations

import fcntl
import json
import os
import time as _time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterator

import yaml

from . import paths, tenant
from .alerts import append_intraday_alert, load_intraday_alerts
from .board_view import _signal_for_position, load_signals
from .notify import (
    ACTION_RANK,
    SELL_ACTIONS,
    WeChatChannel,
    load_dedupe,
    public_base_url,
    save_dedupe,
    wechat_configured,
    wechat_token,
)
from .schema import DISCLAIMER, FORBIDDEN
from .trading_calendar import is_trading_day

TZ = timezone(timedelta(hours=8))

SESSIONS: tuple[tuple[time, time], ...] = (
    (time(9, 30), time(11, 30)),
    (time(13, 0), time(15, 0)),
)
KNOWN_GATES = ("绿", "黄", "红")
REVIEW_ACTIONS = ("卖出", "减仓", "持有")
MIN_INTERVAL_SEC = 30


# ----- 配置 -----


@dataclass(frozen=True)
class WatchConfig:
    enabled: bool = True
    interval_sec: int = 300
    # 信号卡没有止损位时，用 成本 ×(1 − stop_loss_pct%) 兜底（与日更启发式一致）
    stop_loss_pct: float = 8.0
    day_drop_pct: float = 5.0
    day_drop_pct_20cm: float = 7.0
    volume_ratio: float = 2.0
    volume_drop_pct: float = 3.0
    # 开盘后量比极不稳定，这段时间不看放量规则
    volume_warmup_min: int = 15
    sector_move_pct: float = 3.0
    llm_enabled: bool = True
    llm_daily_max: int = 10
    llm_model: str = ""
    llm_reasoning_effort: str = ""
    llm_timeout_sec: float = 120.0
    # 模型不可用或超上限时，中等触发是否仍按规则推送（止损/跌停这类硬触发始终推送）
    push_without_llm: bool = True
    notify: bool = True
    gate_refresh_min: int = 30
    push_max_attempts: int = 3


def _env_bool(name: str, default: bool) -> bool:
    raw = (os.environ.get(name) or "").strip().lower()
    if not raw:
        return default
    return raw not in ("0", "false", "off", "no", "disabled")


def _env_float(name: str, default: float, *, minimum: float = 0.0) -> float:
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        return default
    return value if value >= minimum else default


def load_config() -> WatchConfig:
    d = WatchConfig()
    # 安全子集：env > settings.json/PG 覆盖 > 代码默认（见 watch_settings）
    from .watch_settings import get_effective

    def _num(key: str, fallback: float) -> float:
        try:
            return float(get_effective(key, fallback))
        except (TypeError, ValueError):
            return fallback

    def _bool(key: str, fallback: bool) -> bool:
        v = get_effective(key, fallback)
        if isinstance(v, bool):
            return v
        return _env_bool(f"WATCH_{key.upper()}", fallback)

    return WatchConfig(
        enabled=_env_bool("WATCH_ENABLED", d.enabled),
        interval_sec=max(MIN_INTERVAL_SEC, int(_num("interval_sec", d.interval_sec))),
        stop_loss_pct=_num("stop_loss_pct", d.stop_loss_pct),
        day_drop_pct=_num("day_drop_pct", d.day_drop_pct),
        day_drop_pct_20cm=_num("day_drop_pct_20cm", d.day_drop_pct_20cm),
        volume_ratio=_num("volume_ratio", d.volume_ratio),
        volume_drop_pct=_num("volume_drop_pct", d.volume_drop_pct),
        volume_warmup_min=int(_num("volume_warmup_min", d.volume_warmup_min)),
        sector_move_pct=_num("sector_move_pct", d.sector_move_pct),
        llm_enabled=_bool("llm_enabled", d.llm_enabled),
        llm_daily_max=int(_num("llm_daily_max", d.llm_daily_max)),
        llm_model=(os.environ.get("WATCH_LLM_MODEL") or "").strip(),
        llm_reasoning_effort=(os.environ.get("WATCH_LLM_REASONING_EFFORT") or "")
        .strip()
        .lower(),
        llm_timeout_sec=_env_float("WATCH_LLM_TIMEOUT_SEC", d.llm_timeout_sec, minimum=5),
        push_without_llm=_bool("push_without_llm", d.push_without_llm),
        notify=_bool("notify", d.notify),
        gate_refresh_min=int(_num("gate_refresh_min", d.gate_refresh_min)),
        push_max_attempts=d.push_max_attempts,
    )


# ----- 交易时段 -----


def _local(dt: datetime) -> datetime:
    return dt.replace(tzinfo=TZ) if dt.tzinfo is None else dt.astimezone(TZ)


def _iso(dt: datetime | None) -> str | None:
    return _local(dt).strftime("%Y-%m-%dT%H:%M:%S%z") if dt else None


def _parse_iso(raw: Any) -> datetime | None:
    if not raw:
        return None
    try:
        return _local(datetime.strptime(str(raw), "%Y-%m-%dT%H:%M:%S%z"))
    except ValueError:
        return None


def in_session(dt: datetime) -> bool:
    """北京时间 9:30-11:30、13:00-15:00（含两端）；不判断是否交易日。"""
    t = _local(dt).time().replace(microsecond=0)
    return any(start <= t <= end for start, end in SESSIONS)


def is_watch_time(
    dt: datetime, *, trading_day: Callable[[date], bool] | None = None
) -> bool:
    check = trading_day or is_trading_day
    local = _local(dt)
    return bool(check(local.date())) and in_session(local)


def day_ticks(day: date, interval_sec: int) -> list[datetime]:
    """某交易日的全部检查时刻：每个时段从开盘起按间隔对齐，含收盘时刻。"""
    step = timedelta(seconds=max(MIN_INTERVAL_SEC, int(interval_sec)))
    out: list[datetime] = []
    for start, end in SESSIONS:
        cur = datetime.combine(day, start, tzinfo=TZ)
        stop = datetime.combine(day, end, tzinfo=TZ)
        while cur <= stop:
            out.append(cur)
            cur += step
    return out


def next_tick(
    now: datetime,
    interval_sec: int,
    *,
    trading_day: Callable[[date], bool] | None = None,
) -> datetime | None:
    """严格晚于 now 的下一个检查时刻；20 天内找不到交易日返回 None。"""
    check = trading_day or is_trading_day
    local = _local(now)
    for i in range(20):
        day = local.date() + timedelta(days=i)
        if not check(day):
            continue
        for tick in day_ticks(day, interval_sec):
            if tick > local:
                return tick
    return None


# ----- 状态落盘 -----


def watch_dir() -> Path:
    p = paths.INTERNAL / "watch"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _state_path() -> Path:
    return watch_dir() / "state.json"


def _heartbeat_path() -> Path:
    return watch_dir() / "heartbeat.json"


def _read_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _fresh_day(today: str, *, gate: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "date": today,
        "runs_today": 0,
        "triggers_today": 0,
        "notes_today": 0,
        "llm_calls_today": 0,
        "alerts_today": 0,
        "pushes_today": 0,
        "fired": {},
        "judged": {},
        "pending_push": {},
        "gate": gate or {},
        "last_run_at": None,
        "last_run_ok": None,
        "last_error": None,
        "last_summary": None,
    }


def _state_db_key(today: str) -> str:
    return f"state:{today}"


def load_state(today: str) -> dict[str, Any]:
    """读状态；跨日时清零当日计数，只保留门控基线和上次运行信息。

    优先 Postgres `watch_states`（key=`state:{date}`），失败回文件。
    """
    from .db import repos as db_repos
    from .db.safe import db_read

    raw = db_read(lambda s: db_repos.load_watch_state(s, _state_db_key(today)), default=None)
    if not isinstance(raw, dict) or not raw:
        raw = _read_json(_state_path())
    if raw.get("date") == today:
        base = _fresh_day(today)
        base.update(raw)
        return base
    # 跨日：尝试读昨日文件/库里的门控与 last_run 信息
    prev = raw if isinstance(raw, dict) else {}
    if not prev:
        prev = _read_json(_state_path())
    state = _fresh_day(
        today, gate=prev.get("gate") if isinstance(prev.get("gate"), dict) else None
    )
    for key in ("last_run_at", "last_run_ok", "last_error", "last_summary"):
        state[key] = prev.get(key)
    return state


def save_state(state: dict[str, Any]) -> None:
    """写文件 + 双写 Postgres watch_states（key=`state:{date}` / `last_run`）。"""
    from .db.config import write_files_enabled
    from .db import repos as db_repos
    from .db.safe import db_write

    today = str(state.get("date") or datetime.now(TZ).date().isoformat())
    if write_files_enabled():
        _write_json(_state_path(), state)

    def _persist(s):
        db_repos.upsert_watch_state(s, _state_db_key(today), dict(state))
        db_repos.upsert_watch_state(
            s,
            "last_run",
            {
                "date": today,
                "last_run_at": state.get("last_run_at"),
                "last_run_ok": state.get("last_run_ok"),
                "last_error": state.get("last_error"),
                "last_summary": state.get("last_summary"),
            },
        )

    db_write(_persist)


@contextmanager
def _run_lock() -> Iterator[bool]:
    """常驻进程与手动 CLI 共用状态文件，同一时刻只允许一个在跑。"""
    handle = open(watch_dir() / "run.lock", "w")  # noqa: SIM115
    try:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
            return
        try:
            yield True
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)
    finally:
        handle.close()


# ----- 输入：持仓、关注板块、参考价位 -----


def _f(value: Any) -> float | None:
    try:
        if value is None or isinstance(value, bool) or value == "":
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def load_positions() -> list[dict[str, Any]]:
    from .portfolio_view import load_portfolio

    data = load_portfolio()
    positions = data.get("positions") if isinstance(data, dict) else None
    return [p for p in (positions or []) if isinstance(p, dict) and p.get("code")]


def load_watchlist() -> list[dict[str, Any]]:
    """关注板块：configs/watchlist.yaml，没有则用 watchlist.example.yaml。"""
    for path in (
        paths.CONFIGS / "watchlist.yaml",
        paths.CONFIGS / "watchlist.example.yaml",
        paths.WATCHLIST_EXAMPLE,
    ):
        if not path.exists():
            continue
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except Exception:  # noqa: BLE001
            return []
        sectors = data.get("sectors") if isinstance(data, dict) else None
        out: list[dict[str, Any]] = []
        for s in sectors or []:
            if not isinstance(s, dict) or not s.get("proxy"):
                continue
            out.append(
                {
                    "name": str(s.get("name") or s["proxy"]),
                    "proxy": str(s["proxy"]).strip(),
                    "related": [str(c).strip() for c in (s.get("related") or [])],
                }
            )
        return out
    return []


def reference_levels(
    pos: dict[str, Any], card: dict[str, Any] | None, cfg: WatchConfig
) -> dict[str, Any]:
    """止损位与价位区间：优先取最近一次日更信号卡，缺失时止损用成本兜底。"""
    card = card or {}
    cost = _f(pos.get("cost"))
    stop = _f(card.get("stop_loss"))
    stop_source = "信号卡"
    if not stop or stop <= 0:
        stop = round(cost * (1 - cfg.stop_loss_pct / 100), 3) if cost else None
        stop_source = f"成本×(1−{cfg.stop_loss_pct:g}%)"
    band = card.get("price_band") if isinstance(card.get("price_band"), dict) else {}
    return {
        "stop_loss": stop,
        "stop_source": stop_source if stop else None,
        "band_low": _f(band.get("low")),
        "band_high": _f(band.get("high")),
        "card_as_of": card.get("as_of"),
        "card_action": card.get("action"),
    }


# ----- 规则 -----


def _is_20cm(code: str) -> bool:
    from a_share_data.realtime import limit_pct

    return limit_pct(code) >= 20


def _past_warmup(now: datetime, cfg: WatchConfig) -> bool:
    local = _local(now)
    opened = datetime.combine(local.date(), SESSIONS[0][0], tzinfo=TZ)
    return local >= opened + timedelta(minutes=cfg.volume_warmup_min)


def _trigger(rule: str, level: str, action: str | None, text: str) -> dict[str, Any]:
    return {"rule": rule, "level": level, "action": action, "text": text}


def evaluate_position(
    pos: dict[str, Any],
    quote: dict[str, Any],
    levels: dict[str, Any],
    cfg: WatchConfig,
    *,
    now: datetime,
) -> list[dict[str, Any]]:
    """对一只持仓跑全部规则。level：hard（止损/跌停）、medium（急跌/放量下跌）、info（只记录）。"""
    code = str(pos.get("code"))
    last = _f(quote.get("last"))
    chg = _f(quote.get("chg_pct"))
    vr = _f(quote.get("volume_ratio"))
    if last is None:
        return []
    out: list[dict[str, Any]] = []

    stop = _f(levels.get("stop_loss"))
    if stop and last <= stop:
        out.append(
            _trigger(
                "stop_loss",
                "hard",
                "卖出",
                f"现价 {last:g} 跌破止损位 {stop:g}（{levels.get('stop_source')}）",
            )
        )

    limit_down = _f(quote.get("limit_down"))
    limit_up = _f(quote.get("limit_up"))
    if limit_down and last <= limit_down:
        out.append(
            _trigger("limit_down", "hard", "减仓", f"触及跌停价 {limit_down:g}，卖出可能难以成交")
        )
    elif limit_up and last >= limit_up:
        out.append(_trigger("limit_up", "info", None, f"触及涨停价 {limit_up:g}（盘中不推买入）"))

    if chg is not None:
        drop_thr = cfg.day_drop_pct_20cm if _is_20cm(code) else cfg.day_drop_pct
        if chg <= -drop_thr:
            out.append(
                _trigger("day_drop", "medium", "减仓", f"当日跌幅 {chg:+.2f}% 超过阈值 −{drop_thr:g}%")
            )
        elif chg >= drop_thr:
            out.append(
                _trigger("day_surge", "info", None, f"当日涨幅 {chg:+.2f}%（盘中不推买入）")
            )
        if vr is not None and vr >= cfg.volume_ratio and _past_warmup(now, cfg):
            if chg <= -cfg.volume_drop_pct:
                out.append(
                    _trigger(
                        "volume_drop",
                        "medium",
                        "减仓",
                        f"放量下跌：量比 {vr:g}，当日 {chg:+.2f}%",
                    )
                )
            elif chg >= cfg.volume_drop_pct:
                out.append(
                    _trigger("volume_up", "info", None, f"放量上涨：量比 {vr:g}，当日 {chg:+.2f}%")
                )

    band_low = _f(levels.get("band_low"))
    band_high = _f(levels.get("band_high"))
    if band_low and last < band_low:
        out.append(_trigger("band_low", "info", None, f"现价 {last:g} 跌出价位区间下沿 {band_low:g}"))
    elif band_high and last > band_high:
        out.append(_trigger("band_high", "info", None, f"现价 {last:g} 高于价位区间上沿 {band_high:g}"))
    return out


def evaluate_sector(
    sector: dict[str, Any], quote: dict[str, Any], cfg: WatchConfig, *, now: datetime
) -> list[dict[str, Any]]:
    """关注板块用指数或 ETF 做代理，只产生记录级事件，不推送。"""
    chg = _f(quote.get("chg_pct"))
    vr = _f(quote.get("volume_ratio"))
    if chg is None:
        return []
    label = f"{sector['name']}（{sector['proxy']}）"
    out: list[dict[str, Any]] = []
    if chg <= -cfg.sector_move_pct:
        out.append(_trigger("sector_drop", "info", None, f"板块 {label} 当日 {chg:+.2f}%"))
    elif chg >= cfg.sector_move_pct:
        out.append(_trigger("sector_surge", "info", None, f"板块 {label} 当日 {chg:+.2f}%"))
    if (
        vr is not None
        and vr >= cfg.volume_ratio
        and abs(chg) >= cfg.sector_move_pct / 2
        and _past_warmup(now, cfg)
    ):
        out.append(
            _trigger("sector_volume", "info", None, f"板块 {label} 放量异动：量比 {vr:g}，当日 {chg:+.2f}%")
        )
    return out


def strongest_action(triggers: list[dict[str, Any]]) -> str | None:
    actions = [t["action"] for t in triggers if t.get("action") in SELL_ACTIONS]
    return max(actions, key=lambda a: ACTION_RANK.get(a, 0)) if actions else None


# ----- 模型单票复判 -----


def _llm_ready() -> bool:
    from .llm_client import llm_ready

    return llm_ready()


def llm_review(ctx: dict[str, Any], cfg: WatchConfig) -> dict[str, Any]:
    from .llm_client import chat_json, load_prompt

    return chat_json(
        system=load_prompt("intraday-review"),
        user=json.dumps(ctx, ensure_ascii=False),
        model=cfg.llm_model or None,
        timeout=cfg.llm_timeout_sec,
        reasoning_effort=cfg.llm_reasoning_effort or None,
    )


def normalize_review(raw: Any, *, hard: bool) -> dict[str, Any] | None:
    """模型输出收口：只认 卖出/减仓/持有；硬触发不允许降到持有；违禁话术的理由丢弃。"""
    if not isinstance(raw, dict):
        return None
    action = str(raw.get("action") or "").strip()
    if action not in REVIEW_ACTIONS:
        return None
    floored = False
    if hard and action == "持有":
        action, floored = "减仓", True
    reason = " ".join(str(raw.get("reason") or "").split())[:160]
    if any(w in reason for w in FORBIDDEN):
        reason = ""
    confidence = raw.get("confidence")
    return {
        "action": action,
        "confidence": confidence if confidence in ("低", "中", "高") else "低",
        "reason": reason,
        "floored": floored,
    }


def _review_context(
    pos: dict[str, Any],
    quote: dict[str, Any],
    levels: dict[str, Any],
    triggers: list[dict[str, Any]],
    card: dict[str, Any] | None,
    *,
    gate: str | None,
    sector_notes: list[str],
    hard: bool,
    now: datetime,
) -> dict[str, Any]:
    card = card or {}
    cost = _f(pos.get("cost"))
    last = _f(quote.get("last"))
    return {
        "now": _iso(now),
        "code": pos.get("code"),
        "name": pos.get("name") or quote.get("name"),
        "position": {
            "shares": pos.get("shares"),
            "cost": cost,
            "pnl_pct_vs_cost": round((last / cost - 1) * 100, 2) if cost and last else None,
            "max_weight_pct": pos.get("max_weight_pct"),
        },
        "quote": {
            k: quote.get(k)
            for k in (
                "last",
                "prev_close",
                "open",
                "high",
                "low",
                "chg_pct",
                "volume_ratio",
                "turnover_pct",
                "limit_up",
                "limit_down",
                "quote_time",
                "source",
            )
        },
        "levels": levels,
        "triggers": [
            {"rule": t["rule"], "level": t["level"], "rule_action": t["action"], "text": t["text"]}
            for t in triggers
        ],
        "hard_trigger": hard,
        "daily_card": {
            "as_of": card.get("as_of"),
            "action": card.get("action"),
            "confidence": card.get("confidence"),
            "one_liner": card.get("one_liner"),
            "exit_rules": (card.get("exit_rules") or [])[:3],
        },
        "liquidity_gate": gate or "数据不足",
        "sector_notes": sector_notes,
        "allowed_actions": list(REVIEW_ACTIONS),
        "disclaimer": DISCLAIMER,
    }


# ----- 提醒与推送 -----


def format_intraday_push_message(item: dict[str, Any]) -> tuple[str, str]:
    code = item.get("code")
    name = item.get("name") or code
    action = item.get("action")
    chg = _f(item.get("chg_pct"))
    last = item.get("last")
    price = f"{last}" if last is not None else "—"
    if chg is not None:
        price += f"（当日 {chg:+.2f}%）"
    stop = item.get("stop_loss")
    at = _parse_iso(item.get("at"))
    judged = "模型复判" if item.get("judged_by") == "llm" else "规则判断"
    if item.get("judge_note"):
        judged += f"（{item['judge_note']}）"
    lines = [
        f"标的：{name}（{code}）",
        f"建议：{action}（盘中提醒）",
        f"现价：{price}",
        f"止损：{stop if stop is not None else '—'}",
        f"触发：{'；'.join(item.get('triggers') or []) or '—'}",
        f"理由：{item.get('reason') or '见触发条件'}",
        f"判断：{judged}",
        f"时间：{at.strftime('%Y-%m-%d %H:%M') if at else item.get('at')}（北京时间）",
        f"详情：{public_base_url()}/?view=watch" if public_base_url() else "详情：盯盘页",
    ]
    if not item.get("is_etf"):
        lines.append("提示：A 股 T+1，当日买入的部分当日不可卖出。")
    lines += ["", DISCLAIMER]
    return f"LuckyCat · 盘中{action}提醒 · {name}", "\n".join(lines)


def _safe_push_result(raw: dict[str, Any]) -> dict[str, Any]:
    """推送结果落盘前只留必要字段，并抹掉可能混进错误串的 token。"""
    out: dict[str, Any] = {"ok": bool(raw.get("ok")), "skipped": bool(raw.get("skipped"))}
    for key in ("reason", "error", "provider"):
        if raw.get(key):
            text = str(raw[key])[:200]
            token = wechat_token()
            out[key] = text.replace(token, "***") if token else text
    return out


def _push(item: dict[str, Any], *, notify: bool) -> dict[str, Any]:
    key = item["dedupe_key"]
    if not notify:
        return {"ok": False, "skipped": True, "reason": "已禁用通知"}
    dedupe = load_dedupe()
    if key in dedupe:
        return {"ok": False, "skipped": True, "reason": "同日已推送"}
    title, text = format_intraday_push_message(item)
    result = WeChatChannel().send_text(text, title=title)
    if result.get("ok"):
        dedupe.add(key)
        save_dedupe(dedupe)
    return _safe_push_result(result)


# ----- 流动性门控 -----


def _fetch_gate() -> dict[str, Any]:
    from . import nodes

    return nodes.liquidity_gate({})


def refresh_gate(
    state: dict[str, Any],
    cfg: WatchConfig,
    *,
    now: datetime,
    baseline: str | None,
    fetcher: Callable[[], dict[str, Any]],
) -> dict[str, Any] | None:
    """按 gate_refresh_min 复查门控；绿/黄/红之间发生变化时返回一条记录级事件。"""
    gate = state.setdefault("gate", {})
    checked = _parse_iso(gate.get("checked_at"))
    if checked and (now - checked) < timedelta(minutes=cfg.gate_refresh_min):
        return None
    try:
        res = fetcher() or {}
    except Exception as e:  # noqa: BLE001
        res = {"liquidity_gate": "数据不足", "gate_note": f"门控复查失败：{type(e).__name__}"}
    gate["checked_at"] = _iso(now)
    new = res.get("liquidity_gate")
    gate["note"] = str(res.get("gate_note") or "")[:200]
    if new not in KNOWN_GATES:
        gate["last_unknown_at"] = _iso(now)
        return None
    prev = gate.get("value") if gate.get("value") in KNOWN_GATES else baseline
    gate["value"] = new
    if prev in KNOWN_GATES and prev != new:
        text = f"流动性门控变化：{prev} → {new}"
        if new == "红":
            text += "（红灯压买入/加仓，不压卖出/减仓）"
        return {**_trigger("gate_change", "info", None, text), "from": prev, "to": new}
    return None


# ----- 单次运行 -----


def _info_item(
    *, today: str, now: datetime, key: str, trig: dict[str, Any], extra: dict[str, Any]
) -> dict[str, Any]:
    return {
        "id": f"{today}:{key}:{trig['rule']}",
        "kind": "info",
        "at": _iso(now),
        "action": None,
        "level": "info",
        "rules": [trig["rule"]],
        "triggers": [trig["text"]],
        "text": trig["text"],
        "push": None,
        "disclaimer": DISCLAIMER,
        **extra,
    }


def _mark_fired(state: dict[str, Any], key: str, trig: dict[str, Any], now: datetime) -> bool:
    fired = state["fired"].setdefault(key, {})
    if trig["rule"] in fired:
        return False
    fired[trig["rule"]] = {"at": _iso(now), "level": trig["level"]}
    return True


def run_once(
    *,
    force: bool = False,
    scheduled: bool = False,
    notify: bool | None = None,
    use_llm: bool | None = None,
    now: datetime | None = None,
    cfg: WatchConfig | None = None,
    quote_fetcher: Callable[[list[str]], dict[str, Any]] | None = None,
    gate_fetcher: Callable[[], dict[str, Any]] | None = None,
    reviewer: Callable[[dict[str, Any], WatchConfig], dict[str, Any]] | None = None,
    username: str | None = None,
) -> dict[str, Any]:
    """跑一轮盯盘。force：忽略开关、交易日和时段（手动调试）；scheduled：调度器已确认在时段内。"""
    cfg = cfg or load_config()
    now = _local(now or datetime.now(TZ))
    today = now.date().isoformat()
    base = {"ok": True, "at": _iso(now), "date": today, "disclaimer": DISCLAIMER}

    if not cfg.enabled and not force:
        return {**base, "skipped": True, "reason": "盯盘已停用（WATCH_ENABLED=0）"}
    if not force and not scheduled and not is_watch_time(now):
        return {
            **base,
            "skipped": True,
            "reason": "非交易日或不在交易时段（9:30-11:30、13:00-15:00）；加 --force 可强跑",
            "next_run_at": _iso(next_tick(now, cfg.interval_sec)),
        }

    with _run_lock() as locked:
        if not locked:
            return {**base, "skipped": True, "reason": "另一个盯盘进程正在运行"}
        return _run_locked(
            cfg=cfg,
            now=now,
            today=today,
            base=base,
            force=force,
            notify=cfg.notify if notify is None else notify,
            use_llm=cfg.llm_enabled if use_llm is None else use_llm,
            quote_fetcher=quote_fetcher,
            gate_fetcher=gate_fetcher or _fetch_gate,
            reviewer=reviewer or llm_review,
            username=username,
        )


def _note(
    today: str, now: datetime, key: str, trig: dict[str, Any], extra: dict[str, Any]
) -> None:
    append_intraday_alert(
        today, _info_item(today=today, now=now, key=key, trig=trig, extra=extra)
    )


def _scan_sectors(
    sectors: list[dict[str, Any]],
    usable: Callable[[str], dict[str, Any] | None],
    state: dict[str, Any],
    cfg: WatchConfig,
    *,
    today: str,
    now: datetime,
) -> tuple[list[dict[str, Any]], dict[str, list[str]], int]:
    """板块异动只留痕；同时按 related 归到持仓上，作为复判上下文。"""
    rows: list[dict[str, Any]] = []
    notes_by_code: dict[str, list[str]] = {}
    new_notes = 0
    for s in sectors:
        q = usable(s["proxy"])
        if not q:
            continue
        trigs = evaluate_sector(s, q, cfg, now=now)
        rows.append(
            {
                "name": s["name"],
                "proxy": s["proxy"],
                "last": q.get("last"),
                "chg_pct": q.get("chg_pct"),
                "volume_ratio": q.get("volume_ratio"),
                "triggers": [t["text"] for t in trigs],
            }
        )
        for t in trigs:
            for rel in s["related"]:
                notes_by_code.setdefault(rel, []).append(t["text"])
            if _mark_fired(state, f"sector:{s['proxy']}", t, now):
                new_notes += 1
                _note(
                    today,
                    now,
                    s["proxy"],
                    t,
                    {"code": s["proxy"], "name": s["name"], "scope": "sector"},
                )
    return rows, notes_by_code, new_notes


def _scan_positions(
    positions: list[dict[str, Any]],
    signals: dict[str, Any],
    usable: Callable[[str], dict[str, Any] | None],
    state: dict[str, Any],
    cfg: WatchConfig,
    *,
    today: str,
    now: datetime,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], int, int]:
    """跑规则。返回 (每只持仓的摘要行, 需要定动作的候选, 新卖出侧触发数, 新记录数)。"""
    rows: list[dict[str, Any]] = []
    candidates: list[dict[str, Any]] = []
    new_triggers = 0
    new_notes = 0
    for pos in positions:
        code = str(pos["code"])
        q = usable(code)
        name = pos.get("name") or (q or {}).get("name") or code
        if not q:
            rows.append({"code": code, "name": name, "error": "无可用报价"})
            continue
        card = _signal_for_position(pos, signals)
        levels = reference_levels(pos, card, cfg)
        trigs = evaluate_position(pos, q, levels, cfg, now=now)
        row: dict[str, Any] = {
            "code": code,
            "name": name,
            "last": q.get("last"),
            "chg_pct": q.get("chg_pct"),
            "volume_ratio": q.get("volume_ratio"),
            "stop_loss": levels["stop_loss"],
            "band": [levels["band_low"], levels["band_high"]],
            "triggers": [f"[{t['level']}] {t['text']}" for t in trigs],
            "action": None,
        }
        rows.append(row)

        for t in trigs:
            if not _mark_fired(state, code, t, now):
                continue
            if t["level"] != "info":
                new_triggers += 1
                continue
            new_notes += 1
            _note(
                today,
                now,
                code,
                t,
                {
                    "code": code,
                    "name": name,
                    "scope": "position",
                    "last": q.get("last"),
                    "chg_pct": q.get("chg_pct"),
                },
            )

        sell_trigs = [t for t in trigs if t["level"] in ("hard", "medium")]
        if not sell_trigs:
            continue
        prev = state["judged"].get(code) or {}
        rule_ids = {t["rule"] for t in sell_trigs}
        if not (rule_ids - set(prev.get("rules") or [])):
            # 这些规则今天已经定过动作，不重复复判、不重复提醒
            row["action"] = prev.get("action")
            continue
        candidates.append(
            {
                "pos": pos,
                "code": code,
                "name": name,
                "quote": q,
                "card": card,
                "levels": levels,
                "sell_trigs": sell_trigs,
                "rule_ids": rule_ids,
                "hard": any(t["level"] == "hard" for t in sell_trigs),
                "rule_action": strongest_action(sell_trigs) or "减仓",
                "prev": prev,
                "row": row,
                "review": None,
                "note": "",
            }
        )
    return rows, candidates, new_triggers, new_notes


def _review_candidates(
    candidates: list[dict[str, Any]],
    state: dict[str, Any],
    cfg: WatchConfig,
    *,
    use_llm: bool,
    reviewer: Callable[[dict[str, Any], WatchConfig], dict[str, Any]],
    gate: str | None,
    sector_notes: dict[str, list[str]],
    now: datetime,
    errors: list[str],
) -> int:
    """在日上限内对候选做模型复判（硬触发优先占额度，多只并发）。返回本轮调用次数。"""
    if not candidates:
        return 0
    ready = False
    if use_llm:
        try:
            ready = _llm_ready()
        except Exception:  # noqa: BLE001
            ready = False
    to_call: list[dict[str, Any]] = []
    for c in sorted(candidates, key=lambda c: not c["hard"]):
        if not use_llm:
            c["note"] = "未启用模型复判，按规则"
        elif not ready:
            c["note"] = "模型未配置，按规则"
        elif state["llm_calls_today"] + len(to_call) >= cfg.llm_daily_max:
            c["note"] = f"模型日调用已达上限 {cfg.llm_daily_max}，按规则"
        else:
            to_call.append(c)
    if not to_call:
        return 0

    # 先记账再调用：进程中途崩溃也不会少算调用次数
    state["llm_calls_today"] += len(to_call)
    save_state(state)

    def one(c: dict[str, Any]) -> dict[str, Any]:
        return reviewer(
            _review_context(
                c["pos"],
                c["quote"],
                c["levels"],
                c["sell_trigs"],
                c["card"],
                gate=gate,
                sector_notes=sector_notes.get(c["code"], []),
                hard=c["hard"],
                now=now,
            ),
            cfg,
        )

    with ThreadPoolExecutor(max_workers=min(4, len(to_call))) as pool:
        run_one = tenant.bind(one)
        futures = [(c, pool.submit(run_one, c)) for c in to_call]
        for c, fut in futures:
            try:
                c["review"] = normalize_review(fut.result(), hard=c["hard"])
                if c["review"] is None:
                    c["note"] = "模型输出不合规，按规则"
            except Exception as e:  # noqa: BLE001
                c["note"] = f"模型复判失败（{type(e).__name__}），按规则"
                errors.append(f"模型复判 {c['code']}: {type(e).__name__}")
    return len(to_call)


def _settle(
    c: dict[str, Any],
    state: dict[str, Any],
    cfg: WatchConfig,
    *,
    today: str,
    now: datetime,
    gate: str | None,
    notify: bool,
    alerts_written: list[dict[str, Any]],
    pushes: list[dict[str, Any]],
) -> None:
    """定最终动作；当日首次或升级的卖出/减仓写 alerts 并推送，其余只留痕。"""
    from a_share_data.realtime import plain_code

    code, name, q, levels = c["code"], c["name"], c["quote"], c["levels"]
    review, note, hard = c["review"], c["note"], c["hard"]
    prev_action = c["prev"].get("action")

    if review:
        final, judged_by, reason = review["action"], "llm", review["reason"]
        if review["floored"]:
            note = "硬触发不降为持有，按减仓处理"
    elif hard or cfg.push_without_llm:
        final, judged_by, reason = c["rule_action"], "rule", ""
    else:
        final, judged_by, reason = "持有", "rule", ""
        note = (note + "；" if note else "") + "中等触发需模型确认，本次不推送"

    best = max((a for a in (prev_action, final) if a), key=lambda a: ACTION_RANK.get(a, 0))
    state["judged"][code] = {
        "action": best,
        "rules": sorted(set(c["prev"].get("rules") or []) | c["rule_ids"]),
        "by": judged_by,
        "at": _iso(now),
    }
    c["row"]["action"] = final
    c["row"]["judged_by"] = judged_by

    trigger_texts = [t["text"] for t in c["sell_trigs"]]
    common = {
        "at": _iso(now),
        "code": code,
        "name": name,
        "scope": "position",
        "level": "hard" if hard else "medium",
        "rules": sorted(c["rule_ids"]),
        "triggers": trigger_texts,
        "last": q.get("last"),
        "chg_pct": q.get("chg_pct"),
        "volume_ratio": q.get("volume_ratio"),
        "stop_loss": levels["stop_loss"],
        "price_band": {"low": levels["band_low"], "high": levels["band_high"]},
        "judged_by": judged_by,
        "judge_note": note or None,
        "reason": reason or "；".join(trigger_texts)[:160],
        "confidence": (review or {}).get("confidence"),
        "liquidity_gate": gate,
        "quote_time": q.get("quote_time"),
        "quote_source": q.get("source"),
        "disclaimer": DISCLAIMER,
    }

    is_upgrade = final in SELL_ACTIONS and (
        prev_action not in SELL_ACTIONS
        or ACTION_RANK.get(final, 0) > ACTION_RANK.get(prev_action, 0)
    )
    if not is_upgrade:
        append_intraday_alert(
            today,
            {
                **common,
                "id": f"{today}:{code}:review:{'+'.join(sorted(c['rule_ids']))}",
                "kind": "review",
                "action": final,
                "text": f"{name}（{code}）盘中复判：{final}，不推送",
                "push": None,
            },
        )
        return

    key = f"{today}:{code}:{final}"
    item = {
        **common,
        "id": key,
        "dedupe_key": key,
        "kind": "sell",
        "action": final,
        "from": prev_action or levels.get("card_action"),
        "is_etf": plain_code(code).startswith(("15", "16", "51", "56", "58")),
        "text": f"{name}（{code}）盘中{final}：{trigger_texts[0]}",
    }
    item["push"] = _push(item, notify=notify)
    append_intraday_alert(today, item)
    state["alerts_today"] += 1
    alerts_written.append({"dedupe_key": key, "action": final, "judged_by": judged_by})
    _track_push(state, item, cfg, pushes)


def _record_watch_run(
    *,
    ok: bool,
    force: bool,
    username: str | None,
    summary: dict[str, Any],
    ran_at: datetime,
) -> None:
    """可选审计：写入 watch_runs；失败不打断主流程。"""
    from .db import repos as db_repos
    from .db.safe import db_write

    slim = {
        "date": summary.get("date"),
        "forced": bool(force),
        "positions": (summary.get("last_summary") or {}).get("positions")
        if isinstance(summary.get("last_summary"), dict)
        else summary.get("positions")
        if isinstance(summary.get("positions"), int)
        else len(summary.get("positions") or [])
        if isinstance(summary.get("positions"), list)
        else None,
        "new_triggers": summary.get("new_triggers"),
        "new_notes": summary.get("new_notes"),
        "llm_calls": summary.get("llm_calls"),
        "llm_buy_calls": summary.get("llm_buy_calls"),
        "alerts": len(summary.get("alerts") or [])
        if isinstance(summary.get("alerts"), list)
        else summary.get("alerts"),
        "pushes_sent": sum(1 for p in (summary.get("pushes") or []) if p.get("ok"))
        if isinstance(summary.get("pushes"), list)
        else None,
        "errors": (summary.get("errors") or [])[:5]
        if isinstance(summary.get("errors"), list)
        else [],
        "skipped": bool(summary.get("skipped")),
        "reason": summary.get("reason"),
    }
    when = ran_at.astimezone(timezone.utc) if ran_at.tzinfo else ran_at.replace(tzinfo=TZ).astimezone(timezone.utc)
    db_write(
        lambda s: db_repos.insert_watch_run(
            s,
            ok=ok,
            summary=slim,
            force=force,
            username=username,
            ran_at=when,
        )
    )


def _run_locked(
    *,
    cfg: WatchConfig,
    now: datetime,
    today: str,
    base: dict[str, Any],
    force: bool,
    notify: bool,
    use_llm: bool,
    quote_fetcher: Callable[[list[str]], dict[str, Any]] | None,
    gate_fetcher: Callable[[], dict[str, Any]],
    reviewer: Callable[[dict[str, Any], WatchConfig], dict[str, Any]],
    username: str | None = None,
) -> dict[str, Any]:
    if quote_fetcher is None:
        from a_share_data.realtime import fetch_realtime_quotes as quote_fetcher

    state = load_state(today)
    errors: list[str] = []
    positions = load_positions()
    sectors = load_watchlist()
    signals = load_signals().get("signals") or {}
    follow_codes: list[str] = []
    try:
        from .follow_symbols import load_follow_codes

        follow_codes = load_follow_codes()
    except Exception:  # noqa: BLE001
        follow_codes = []

    codes = [str(p["code"]) for p in positions]
    price_alert_codes: list[str] = []
    try:
        from .schedule_store import list_active_price_alerts

        price_alert_codes = [
            str((t.get("schedule") or {}).get("code") or "")
            for t in list_active_price_alerts(owner=tenant.current_id())
            if (t.get("schedule") or {}).get("code")
        ]
    except Exception:  # noqa: BLE001
        price_alert_codes = []
    payload = quote_fetcher(
        list(
            dict.fromkeys(
                codes + [s["proxy"] for s in sectors] + follow_codes + price_alert_codes
            )
        )
    )
    quotes = payload.get("quotes") or {}
    for code, msg in (payload.get("errors") or {}).items():
        errors.append(f"报价 {code}: {msg}")

    def usable(code: str) -> dict[str, Any] | None:
        q = quotes.get(code)
        if not q:
            return None
        qt = _parse_iso(q.get("quote_time"))
        if qt and qt.date() != now.date() and not force:
            errors.append(f"报价 {code}: 非当日数据（停牌或行情源滞后），本轮跳过")
            return None
        return q

    baseline_gate = next(
        (
            c.get("liquidity_gate")
            for c in signals.values()
            if c.get("liquidity_gate") in KNOWN_GATES
        ),
        None,
    )
    # 本轮判断用上一次复查到的门控；复查放在最后，不拖慢提醒
    gate_now = (state.get("gate") or {}).get("value") or baseline_gate

    sector_rows, sector_notes, sector_new = _scan_sectors(
        sectors, usable, state, cfg, today=today, now=now
    )
    position_rows, candidates, new_triggers, new_notes = _scan_positions(
        positions, signals, usable, state, cfg, today=today, now=now
    )
    new_notes += sector_new

    llm_calls = _review_candidates(
        candidates,
        state,
        cfg,
        use_llm=use_llm,
        reviewer=reviewer,
        gate=gate_now,
        sector_notes=sector_notes,
        now=now,
        errors=errors,
    )

    alerts_written: list[dict[str, Any]] = []
    pushes: list[dict[str, Any]] = []
    for c in candidates:
        _settle(
            c,
            state,
            cfg,
            today=today,
            now=now,
            gate=gate_now,
            notify=notify,
            alerts_written=alerts_written,
            pushes=pushes,
        )

    # 买侧：规则命中后再 LLM；卖侧已优先占用日额度
    from .intraday_buy import run_buy_side
    from .portfolio_view import snapshot as portfolio_snapshot

    try:
        totals = (portfolio_snapshot().get("totals") or {})
    except Exception:  # noqa: BLE001
        totals = {"market_value": 0, "cash_effective": 0, "total_assets": 0}

    buy_out = run_buy_side(
        positions=positions,
        follow_codes=follow_codes,
        signals=signals,
        quotes=quotes,
        usable=usable,
        state=state,
        cfg=cfg,
        totals=totals,
        gate=gate_now,
        sector_notes=sector_notes,
        use_llm=use_llm,
        notify=notify,
        today=today,
        now=now,
        errors=errors,
    )
    llm_buy_calls = int(buy_out.get("llm_buy_calls") or 0)
    llm_calls += llm_buy_calls
    new_triggers += int(buy_out.get("candidates") or 0)
    new_notes += int(buy_out.get("blocked_notes") or 0)
    alerts_written.extend(buy_out.get("alerts") or [])
    pushes.extend(buy_out.get("pushes") or [])

    # 用户价格提醒（并入盯盘轮询，不单独扫）
    schedule_price_hits = 0
    if notify:
        try:
            from .scheduler import process_price_hits

            for r in process_price_hits(tenant.current_id(), quotes):
                schedule_price_hits += 1
                if isinstance(r.get("push"), dict):
                    pushes.append(r["push"])
                alerts_written.append(
                    {
                        "dedupe_key": f"schedule_price:{r.get('run_id')}",
                        "action": "价格提醒",
                        "ok": r.get("ok"),
                    }
                )
        except Exception as e:  # noqa: BLE001
            errors.append(f"价格提醒: {type(e).__name__}: {str(e)[:120]}")

    _retry_pending(
        state,
        cfg,
        today=today,
        notify=notify,
        pushes=pushes,
        skip={a["dedupe_key"] for a in alerts_written},
    )

    gate_event = refresh_gate(
        state, cfg, now=now, baseline=baseline_gate, fetcher=gate_fetcher
    )
    if gate_event:
        new_notes += 1
        _note(
            today,
            now,
            f"gate:{gate_event['from']}->{gate_event['to']}",
            gate_event,
            {
                "scope": "gate",
                "code": None,
                "name": "流动性门控",
                "liquidity_gate": gate_event["to"],
            },
        )

    ok = bool(quotes) or not (codes or sectors)
    summary = {
        **base,
        "ok": ok,
        "skipped": False,
        "forced": force,
        "interval_sec": cfg.interval_sec,
        "positions": position_rows,
        "sectors": sector_rows,
        "liquidity_gate": (state.get("gate") or {}).get("value") or baseline_gate,
        "gate_event": gate_event["text"] if gate_event else None,
        "new_triggers": new_triggers,
        "new_notes": new_notes,
        "llm_calls": llm_calls,
        "llm_buy_calls": llm_buy_calls,
        "llm_calls_today": state["llm_calls_today"],
        "alerts": alerts_written,
        "pushes": pushes,
        "schedule_price_hits": schedule_price_hits,
        "wechat_configured": wechat_configured(),
        "errors": errors,
    }

    state["runs_today"] += 1
    state["triggers_today"] += new_triggers
    state["notes_today"] += new_notes
    state["last_run_at"] = _iso(now)
    state["last_run_ok"] = ok
    state["last_error"] = None if ok else ("；".join(errors)[:300] or "行情全部获取失败")
    state["last_summary"] = {
        "positions": len(position_rows),
        "sectors": len(sector_rows),
        "follow": len(follow_codes),
        "new_triggers": new_triggers,
        "new_notes": new_notes,
        "llm_calls": llm_calls,
        "llm_buy_calls": llm_buy_calls,
        "alerts": len(alerts_written),
        "pushes_sent": sum(1 for p in pushes if p.get("ok")),
        "errors": len(errors),
    }
    save_state(state)
    _record_watch_run(
        ok=ok,
        force=force,
        username=username,
        summary=summary,
        ran_at=now,
    )
    return summary


def _track_push(
    state: dict[str, Any], item: dict[str, Any], cfg: WatchConfig, pushes: list[dict[str, Any]]
) -> None:
    key = item["dedupe_key"]
    result = item.get("push") or {}
    pushes.append({"dedupe_key": key, **result})
    pending = state["pending_push"]
    if result.get("ok"):
        state["pushes_today"] += 1
        pending.pop(key, None)
    elif result.get("skipped"):
        pending.pop(key, None)
    else:
        attempts = int((pending.get(key) or {}).get("attempts") or 0) + 1
        if attempts >= cfg.push_max_attempts:
            pending.pop(key, None)
        else:
            pending[key] = {"attempts": attempts}


def _retry_pending(
    state: dict[str, Any],
    cfg: WatchConfig,
    *,
    today: str,
    notify: bool,
    pushes: list[dict[str, Any]],
    skip: set[str],
) -> None:
    """微信已配置但上次发送失败的提醒，在后续轮次重试，最多 push_max_attempts 次。"""
    pending_keys = [k for k in state["pending_push"] if k not in skip]
    if not pending_keys:
        return
    by_id = {x.get("id"): x for x in load_intraday_alerts(today)}
    for key in pending_keys:
        item = by_id.get(key)
        if not item:
            state["pending_push"].pop(key, None)
            continue
        item["push"] = _push(item, notify=notify)
        append_intraday_alert(today, item)
        _track_push(state, item, cfg, pushes)


# ----- 状态查询（/api/watch/status 与 CLI 共用）-----


def _alert_in_universe(item: dict[str, Any], universe: set[str]) -> bool:
    """系统级（无 code）保留；有 code 时须属于当前持仓∪关注宇宙。"""
    code = str(item.get("code") or "").strip()
    if not code:
        return True
    return code in universe


def status(*, now: datetime | None = None, history: bool = False) -> dict[str, Any]:
    from .db import repos as db_repos
    from .db.safe import db_read

    cfg = load_config()
    now = _local(now or datetime.now(TZ))
    today = now.date().isoformat()
    state = load_state(today)
    hb = db_read(lambda s: db_repos.load_watch_state(s, "heartbeat"), default=None)
    if not isinstance(hb, dict) or not hb:
        hb = _read_json(_heartbeat_path())
    hb_at = _parse_iso(hb.get("at"))
    # 一轮里可能在等模型返回，心跳的容忍时间要盖住模型超时
    loop_alive = bool(
        hb_at and (now - hb_at) <= timedelta(seconds=max(300, cfg.llm_timeout_sec + 120))
    )
    trading = bool(is_trading_day(now.date()))
    # 常驻进程在跑时以它的实际配置为准（API 进程的环境变量可能还没重启生效）
    enabled = bool(hb.get("enabled", cfg.enabled)) if loop_alive else cfg.enabled
    interval = int(hb.get("interval_sec") or cfg.interval_sec) if loop_alive else cfg.interval_sec
    nxt = next_tick(now, interval) if enabled else None
    try:
        llm_ok = _llm_ready()
    except Exception:  # noqa: BLE001
        llm_ok = False

    raw_today = load_intraday_alerts(today)
    try:
        from .follow_symbols import analysis_universe_codes

        universe = set(analysis_universe_codes())
    except Exception:  # noqa: BLE001
        universe = set()

    def _slim(x: dict[str, Any]) -> dict[str, Any]:
        return {
            k: x.get(k)
            for k in (
                "id",
                "kind",
                "at",
                "code",
                "name",
                "action",
                "level",
                "text",
                "judged_by",
                "push",
            )
        }

    if history:
        recent = [_slim(x) for x in raw_today[-20:]]
        filtered_out = 0
    else:
        kept = [x for x in raw_today if _alert_in_universe(x, universe)]
        filtered_out = len(raw_today) - len(kept)
        recent = [_slim(x) for x in kept[-20:]]

    return {
        "enabled": enabled,
        "interval_sec": interval,
        "now": _iso(now),
        "is_trading_day": trading,
        "in_session": trading and in_session(now),
        "loop_alive": loop_alive,
        "heartbeat_at": hb.get("at"),
        "last_run_at": state.get("last_run_at"),
        "last_run_ok": state.get("last_run_ok"),
        "last_error": state.get("last_error"),
        "last_summary": state.get("last_summary"),
        # 常驻进程没在跑时，这只是按配置推算的计划时间
        "next_run_at": _iso(nxt),
        "triggers_today": state["triggers_today"],
        "llm_calls_today": state["llm_calls_today"],
        "llm_daily_max": cfg.llm_daily_max,
        "today": {
            "date": today,
            "runs": state["runs_today"],
            "triggers": state["triggers_today"],
            "notes": state["notes_today"],
            "llm_calls": state["llm_calls_today"],
            "alerts": state["alerts_today"],
            "pushes": state["pushes_today"],
            "pending_push": len(state["pending_push"]),
        },
        "liquidity_gate": (state.get("gate") or {}).get("value"),
        "gate_checked_at": (state.get("gate") or {}).get("checked_at"),
        "llm_ready": llm_ok,
        "llm_enabled": cfg.llm_enabled,
        "wechat_configured": wechat_configured(),
        "thresholds": {
            k: v
            for k, v in asdict(cfg).items()
            if k
            in (
                "stop_loss_pct",
                "day_drop_pct",
                "day_drop_pct_20cm",
                "volume_ratio",
                "volume_drop_pct",
                "volume_warmup_min",
                "sector_move_pct",
                "push_without_llm",
                "gate_refresh_min",
            )
        },
        "recent_alerts": recent,
        "recent_alerts_unfiltered_count": len(raw_today),
        "recent_alerts_filtered_out": filtered_out,
        "alerts_history": bool(history),
        "timezone": "Asia/Shanghai",
        "disclaimer": DISCLAIMER,
    }


# ----- 常驻循环 -----


def _heartbeat(next_run: datetime | None, cfg: WatchConfig) -> None:
    from .db.config import write_files_enabled
    from .db import repos as db_repos
    from .db.safe import db_write

    payload = {
        "at": _iso(datetime.now(TZ)),
        "pid": os.getpid(),
        "next_run_at": _iso(next_run),
        "interval_sec": cfg.interval_sec,
        "enabled": cfg.enabled,
    }
    if write_files_enabled():
        _write_json(_heartbeat_path(), payload)
    db_write(lambda s: db_repos.upsert_watch_state(s, "heartbeat", payload))


def _log(obj: dict[str, Any]) -> None:
    print(json.dumps(obj, ensure_ascii=False), flush=True)


def _watch_tenants() -> list[str]:
    from .accounts import active_tenant_ids

    return active_tenant_ids()


def _has_watch_universe() -> bool:
    """这个用户有没有东西可盯（持仓或关注）。"""
    try:
        if load_positions():
            return True
        from .follow_symbols import list_follow_symbols

        return bool(list_follow_symbols())
    except Exception:  # noqa: BLE001
        return False


def _tick_all(tenants: list[str]) -> None:
    """对每个用户各跑一轮，各用各的持仓、阈值、提醒和推送；一个人出错不影响其他人。"""
    for tenant_id in tenants:
        try:
            with tenant.use(tenant_id):
                if tenant_id != tenant.OWNER and not _has_watch_universe():
                    continue
                out = run_once(scheduled=True)
            _log(
                {
                    "event": "tick",
                    "user": tenant_id,
                    "at": out.get("at"),
                    "ok": out.get("ok"),
                    "skipped": out.get("skipped"),
                    "reason": out.get("reason"),
                    "new_triggers": out.get("new_triggers"),
                    "llm_calls": out.get("llm_calls"),
                    "alerts": out.get("alerts"),
                    "pushes": out.get("pushes"),
                    "errors": out.get("errors"),
                }
            )
        except Exception as e:  # noqa: BLE001
            _log(
                {
                    "event": "tick error",
                    "user": tenant_id,
                    "error": f"{type(e).__name__}: {str(e)[:200]}",
                }
            )


def run_loop(*, max_ticks: int | None = None) -> None:
    """常驻进程：睡到下一个检查时刻再给每个用户跑一轮；非交易时段只写心跳。

    检查间隔是进程级的，取站长的设置；其余阈值每个用户用自己的。
    """
    was_strict = tenant.is_strict()
    tenant.set_strict(True)
    try:
        with tenant.use(tenant.OWNER):
            cfg = load_config()
        _log({"event": "watch-loop start", "interval_sec": cfg.interval_sec, "enabled": cfg.enabled})
        last_tick: datetime | None = None
        done = 0
        while max_ticks is None or done < max_ticks:
            with tenant.use(tenant.OWNER):
                cfg = load_config()
            tenants = _watch_tenants()
            now = datetime.now(TZ)
            base = max(now, last_tick) if last_tick else now
            try:
                nxt = next_tick(base, cfg.interval_sec) if cfg.enabled else None
            except Exception as e:  # noqa: BLE001
                _log({"event": "next_tick error", "error": type(e).__name__})
                nxt = None
            for tenant_id in tenants:
                try:
                    with tenant.use(tenant_id):
                        _heartbeat(nxt, cfg)
                except Exception as e:  # noqa: BLE001
                    _log({"event": "heartbeat error", "user": tenant_id, "error": type(e).__name__})
            if nxt is None:
                _time.sleep(60)
                continue
            wait = (nxt - now).total_seconds()
            if wait > 30:
                _time.sleep(30)
                continue
            if wait > 0:
                _time.sleep(wait)
            last_tick = nxt
            done += 1
            _tick_all(tenants)
    finally:
        tenant.set_strict(was_strict)
