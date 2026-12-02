"""盯盘安全子集阈值：可 UI 改写，不存密钥。

优先级：环境变量 > 持久化覆盖 > 代码默认。
持久化：文件 `internal/watch/settings.json` +（可选）PG `watch_states` key=`settings:overrides`。
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from . import paths

SETTINGS_KEY = "settings:overrides"

# 允许 UI/API 改写的字段（不含模型名、密钥、Webhook）
SAFE_FIELDS: dict[str, dict[str, Any]] = {
    "interval_sec": {"type": "int", "min": 30, "max": 3600, "default": 300, "label": "轮询间隔(秒)"},
    "stop_loss_pct": {"type": "float", "min": 1, "max": 30, "default": 8.0, "label": "止损兜底%"},
    "day_drop_pct": {"type": "float", "min": 1, "max": 20, "default": 5.0, "label": "当日急跌%"},
    "day_drop_pct_20cm": {"type": "float", "min": 1, "max": 25, "default": 7.0, "label": "20cm急跌%"},
    "volume_ratio": {"type": "float", "min": 1, "max": 10, "default": 2.0, "label": "量比阈值"},
    "volume_drop_pct": {"type": "float", "min": 0.5, "max": 15, "default": 3.0, "label": "放量下跌%"},
    "volume_warmup_min": {"type": "int", "min": 0, "max": 60, "default": 15, "label": "开盘量比预热(分)"},
    "sector_move_pct": {"type": "float", "min": 1, "max": 15, "default": 3.0, "label": "板块异动%"},
    "no_chase_pct": {"type": "float", "min": 1, "max": 30, "default": 10.0, "label": "不追涨%"},
    "no_chase_pct_20cm": {"type": "float", "min": 1, "max": 40, "default": 15.0, "label": "20cm不追涨%"},
    "open_max_weight_pct": {"type": "float", "min": 1, "max": 30, "default": 5.0, "label": "开仓默认上限%"},
    "step_pct": {"type": "float", "min": 0.5, "max": 10, "default": 2.0, "label": "加仓步长%"},
    "llm_daily_max": {"type": "int", "min": 0, "max": 100, "default": 10, "label": "模型日调用上限"},
    "llm_enabled": {"type": "bool", "default": True, "label": "启用卖侧模型复判"},
    "llm_buy_enabled": {"type": "bool", "default": True, "label": "启用买侧模型复判"},
    "push_without_llm": {"type": "bool", "default": True, "label": "无模型时仍按规则推送"},
    "notify": {"type": "bool", "default": True, "label": "启用微信通知"},
    "buy_push": {"type": "bool", "default": True, "label": "买侧微信推送"},
    "gate_refresh_min": {"type": "int", "min": 5, "max": 240, "default": 30, "label": "门控复查间隔(分)"},
}

ENV_MAP = {
    "interval_sec": "WATCH_INTERVAL_SEC",
    "stop_loss_pct": "WATCH_STOP_LOSS_PCT",
    "day_drop_pct": "WATCH_DAY_DROP_PCT",
    "day_drop_pct_20cm": "WATCH_DAY_DROP_PCT_20CM",
    "volume_ratio": "WATCH_VOLUME_RATIO",
    "volume_drop_pct": "WATCH_VOLUME_DROP_PCT",
    "volume_warmup_min": "WATCH_VOLUME_WARMUP_MIN",
    "sector_move_pct": "WATCH_SECTOR_MOVE_PCT",
    "no_chase_pct": "WATCH_NO_CHASE_PCT",
    "no_chase_pct_20cm": "WATCH_NO_CHASE_PCT_20CM",
    "open_max_weight_pct": "WATCH_OPEN_MAX_WEIGHT_PCT",
    "step_pct": "WATCH_SIZING_STEP_PCT",
    "llm_daily_max": "WATCH_LLM_DAILY_MAX",
    "llm_enabled": "WATCH_LLM_ENABLED",
    "llm_buy_enabled": "WATCH_LLM_BUY_ENABLED",
    "push_without_llm": "WATCH_PUSH_WITHOUT_LLM",
    "notify": "WATCH_NOTIFY",
    "buy_push": "WATCH_BUY_PUSH",
    "gate_refresh_min": "WATCH_GATE_REFRESH_MIN",
}


def _settings_path() -> Path:
    p = paths.INTERNAL / "watch"
    p.mkdir(parents=True, exist_ok=True)
    return p / "settings.json"


def _parse_bool(raw: str) -> bool:
    return raw.strip().lower() not in ("0", "false", "off", "no", "disabled")


def _coerce(key: str, value: Any) -> Any:
    meta = SAFE_FIELDS[key]
    t = meta["type"]
    if t == "bool":
        if isinstance(value, bool):
            return value
        if isinstance(value, (int, float)):
            return bool(value)
        return _parse_bool(str(value))
    if t == "int":
        n = int(float(value))
        return max(int(meta["min"]), min(int(meta["max"]), n))
    n = float(value)
    return max(float(meta["min"]), min(float(meta["max"]), n))


def load_overrides() -> dict[str, Any]:
    """读持久化覆盖（DB 优先，失败回文件）。"""
    from .db import repos as db_repos
    from .db.safe import db_read

    db_payload = db_read(lambda s: db_repos.load_watch_state(s, SETTINGS_KEY), default=None)
    if isinstance(db_payload, dict) and db_payload.get("overrides"):
        raw = db_payload.get("overrides") or {}
    else:
        path = _settings_path()
        if not path.exists():
            return {}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return {}
        raw = data.get("overrides") if isinstance(data, dict) else {}
        if not isinstance(raw, dict):
            return {}
    out: dict[str, Any] = {}
    for k, v in raw.items():
        if k not in SAFE_FIELDS:
            continue
        try:
            out[k] = _coerce(k, v)
        except (TypeError, ValueError):
            continue
    return out


def save_overrides(overrides: dict[str, Any]) -> dict[str, Any]:
    """校验并写入覆盖；返回清洗后的 overrides。"""
    cleaned: dict[str, Any] = {}
    for k, v in (overrides or {}).items():
        if k not in SAFE_FIELDS:
            raise ValueError(f"不允许改写字段: {k}")
        cleaned[k] = _coerce(k, v)

    payload = {
        "overrides": cleaned,
        "updated_at": __import__("datetime").datetime.now(
            __import__("datetime").timezone(__import__("datetime").timedelta(hours=8))
        ).strftime("%Y-%m-%dT%H:%M:%S%z"),
    }
    path = _settings_path()
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)

    from .db import repos as db_repos
    from .db.safe import db_write

    db_write(lambda s: db_repos.upsert_watch_state(s, SETTINGS_KEY, payload))
    return cleaned


def clear_overrides() -> None:
    save_overrides({})


def effective_settings() -> dict[str, Any]:
    """返回每个安全字段的 default / override / env / effective / source。"""
    overrides = load_overrides()
    items: dict[str, Any] = {}
    for key, meta in SAFE_FIELDS.items():
        default = meta["default"]
        env_name = ENV_MAP[key]
        env_raw = (os.environ.get(env_name) or "").strip()
        env_val = None
        if env_raw:
            try:
                env_val = _coerce(key, env_raw if meta["type"] != "bool" else env_raw)
            except (TypeError, ValueError):
                env_val = None
        override_val = overrides.get(key)
        if env_val is not None:
            effective, source = env_val, "env"
        elif override_val is not None:
            effective, source = override_val, "override"
        else:
            effective, source = default, "default"
        items[key] = {
            "label": meta["label"],
            "type": meta["type"],
            "default": default,
            "override": override_val,
            "env": env_val,
            "env_name": env_name,
            "effective": effective,
            "source": source,
            "min": meta.get("min"),
            "max": meta.get("max"),
        }
    return {
        "fields": items,
        "overrides": overrides,
        "disclaimer": "研究信号，非投资建议；不自动下单。密钥不在此配置。",
    }


def get_effective(key: str, default: Any = None) -> Any:
    info = effective_settings()["fields"].get(key)
    if not info:
        return default
    return info["effective"]
