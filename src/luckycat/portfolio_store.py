"""按用户隔离的持仓读写；兼容现有 admin 全局 configs/portfolio.yaml。

规则：
- 主账号（LUCKYCAT_AUTH_USER，缺省 admin）继续读写 configs/portfolio.yaml
- 其他账号：internal/portfolios/<owner>/portfolio.yaml
- 永不写入 portfolio.example.yaml
- 写前备份到同目录 backups/，可回滚
"""

from __future__ import annotations

import os
import re
import shutil
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import yaml

from . import paths

_TZ = timezone(timedelta(hours=8))
_lock = threading.Lock()
_SAFE = re.compile(r"[^a-zA-Z0-9._-]+")


def _safe_owner(owner: str) -> str:
    s = _SAFE.sub("_", (owner or "").strip())[:48]
    return s or "user"


def primary_owner() -> str:
    return (os.environ.get("LUCKYCAT_AUTH_USER") or "admin").strip() or "admin"


def is_guest(owner: str | None) -> bool:
    u = (owner or "").strip().lower()
    return (not u) or u in {"guest", "anonymous", "anon"}


def assert_owner_allowed(owner: str | None) -> str:
    if is_guest(owner):
        raise PermissionError("游客不可读写持仓")
    return _safe_owner(owner or "")


def portfolio_dir(owner: str) -> Path:
    o = _safe_owner(owner)
    if o == _safe_owner(primary_owner()):
        return paths.CONFIGS
    d = paths.INTERNAL / "portfolios" / o
    d.mkdir(parents=True, exist_ok=True)
    return d


def portfolio_path(owner: str) -> Path:
    o = _safe_owner(owner)
    if o == _safe_owner(primary_owner()):
        return paths.PORTFOLIO
    return portfolio_dir(o) / "portfolio.yaml"


def backups_dir(owner: str) -> Path:
    d = portfolio_dir(owner) / "backups"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _ts() -> str:
    return datetime.now(_TZ).strftime("%Y%m%d-%H%M%S")


def load_portfolio_for(owner: str) -> dict[str, Any]:
    """读用户持仓；主账号无文件时回退 example（只读，不复制）。"""
    p = portfolio_path(owner)
    if not p.exists():
        if _safe_owner(owner) == _safe_owner(primary_owner()):
            p = paths.PORTFOLIO_EXAMPLE
        else:
            return {
                "as_of": datetime.now(_TZ).strftime("%Y-%m-%d"),
                "cash_cny": None,
                "positions": [],
                "source": "empty",
            }
    data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict):
        raise ValueError("portfolio.yaml 格式错误：顶层须为映射")
    return data


def backup_portfolio(owner: str) -> Path | None:
    """写前备份；无现有文件则返回 None。"""
    p = portfolio_path(owner)
    if not p.exists():
        return None
    dest = backups_dir(owner) / f"portfolio-{_ts()}.yaml"
    shutil.copy2(p, dest)
    # 保留最近 20 份
    files = sorted(backups_dir(owner).glob("portfolio-*.yaml"), key=lambda x: x.name)
    for old in files[:-20]:
        try:
            old.unlink()
        except OSError:
            pass
    return dest


def write_portfolio_for(owner: str, data: dict[str, Any], *, backup: bool = True) -> Path:
    """原子写入用户持仓；可选备份。禁止写 example。"""
    assert_owner_allowed(owner)
    if not isinstance(data, dict):
        raise ValueError("持仓须为映射")
    target = portfolio_path(owner)
    if target.resolve() == paths.PORTFOLIO_EXAMPLE.resolve():
        raise RuntimeError("禁止写入 portfolio.example.yaml")
    with _lock:
        bak = backup_portfolio(owner) if backup else None
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + ".tmp")
        payload = dict(data)
        payload["updated_at"] = datetime.now(_TZ).strftime("%Y-%m-%dT%H:%M:%S%z")
        if bak is not None:
            payload["last_backup"] = bak.name
        tmp.write_text(
            yaml.safe_dump(payload, allow_unicode=True, sort_keys=False),
            encoding="utf-8",
        )
        os.replace(tmp, target)
        try:
            if _safe_owner(owner) == _safe_owner(primary_owner()):
                os.chmod(target, 0o600)
        except OSError:
            pass
    return target


def list_backups(owner: str) -> list[dict[str, str]]:
    rows = []
    for p in sorted(backups_dir(owner).glob("portfolio-*.yaml"), key=lambda x: x.name, reverse=True):
        rows.append({"name": p.name, "path": str(p)})
    return rows


def rollback_portfolio(owner: str, backup_name: str | None = None) -> Path:
    """回滚到指定备份；默认最近一份（写前备份）。"""
    assert_owner_allowed(owner)
    backs = list_backups(owner)
    if not backs:
        raise FileNotFoundError("没有可回滚的备份")
    name = (backup_name or "").strip() or backs[0]["name"]
    src = backups_dir(owner) / name
    if not src.is_file():
        raise FileNotFoundError(f"备份不存在：{name}")
    # 先读出要恢复的内容，再备份当前，最后写入（避免备份操作干扰选定文件）
    payload = src.read_text(encoding="utf-8")
    with _lock:
        backup_portfolio(owner)
        target = portfolio_path(owner)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + ".tmp")
        tmp.write_text(payload, encoding="utf-8")
        os.replace(tmp, target)
    return target
