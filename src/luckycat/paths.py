"""项目路径。带数据的目录按当前用户解析（见 `luckycat.tenant`）。

- 站长：沿用仓库根下原来的 `configs/`、`docs/`、`internal/`、`data/`。
- 其他用户：`TENANTS_DIR/<用户 id>/` 下同样的四个目录。

用法不变：`paths.INTERNAL / "alerts"`。必须在调用时取值，
不要 `from .paths import INTERNAL`，也不要在模块顶层拼路径，否则会固定成站长的目录。
"""

from __future__ import annotations

import os
import re
import sys
import types
from pathlib import Path

from . import tenant

REPO_ROOT = Path(__file__).resolve().parents[2]

# 所有用户共用、只读
PROMPTS = REPO_ROOT / "docs" / "prompts" / "signal"
PORTFOLIO_EXAMPLE = REPO_ROOT / "configs" / "portfolio.example.yaml"
WATCHLIST_EXAMPLE = REPO_ROOT / "configs" / "watchlist.example.yaml"


def market_dir() -> Path:
    """日线 / 交易日历（行情是公共数据，所有用户共用）。LUCKYCAT_MARKET_DIR 可覆盖。"""
    raw = (os.environ.get("LUCKYCAT_MARKET_DIR") or "").strip()
    return Path(raw) if raw else REPO_ROOT / "data" / "market"

# 名称 -> (上级名称, 相对路径)；上级为 None 表示相对用户根目录
_SCOPED: dict[str, tuple[str | None, tuple[str, ...]]] = {
    "CONFIGS": (None, ("configs",)),
    "DOCS": (None, ("docs",)),
    "INTERNAL": (None, ("internal",)),
    "DATA": (None, ("data",)),
    "PORTFOLIO": ("CONFIGS", ("portfolio.yaml",)),
    "QUOTES_LATEST": ("INTERNAL", ("quotes", "latest.json")),
    "SIGNALS": ("DOCS", ("signals",)),
    "PORTFOLIO_BOARDS": ("DOCS", ("portfolio",)),
    "LEDGER_DB": ("DATA", ("ledger", "signals.sqlite")),  # 信号台账（每个用户一份）
    "EVALUATION": ("DOCS", ("evaluation",)),  # 信号评估报告
}
SCOPED_NAMES = frozenset(_SCOPED)

# 站长目录的覆盖值（单测用 monkeypatch.setattr(paths, "INTERNAL", tmp) 写进来）
_owner_overrides: dict[str, Path] = {}
_tenants_dir_override: Path | None = None


def _owner_default(name: str) -> Path:
    parent, rel = _SCOPED[name]
    base = REPO_ROOT if parent is None else _owner_path(parent)
    return base.joinpath(*rel)


def _owner_path(name: str) -> Path:
    override = _owner_overrides.get(name)
    return override if override is not None else _owner_default(name)


def tenants_dir() -> Path:
    if _tenants_dir_override is not None:
        return _tenants_dir_override
    raw = (os.environ.get("LUCKYCAT_TENANTS_DIR") or "").strip()
    return Path(raw) if raw else REPO_ROOT / "data" / "tenants"


def tenant_root(tenant_id: str | None = None) -> Path:
    tid = tenant_id or tenant.current_id()
    if not tenant.valid_id(tid):
        raise ValueError("无效的用户标识")
    if tid == tenant.OWNER:
        return REPO_ROOT
    return tenants_dir() / tid


def scoped(name: str, tenant_id: str | None = None) -> Path:
    tid = tenant_id or tenant.current_id()
    if tid == tenant.OWNER:
        return _owner_path(name)
    parent, rel = _SCOPED[name]
    base = tenant_root(tid) if parent is None else scoped(parent, tid)
    return base.joinpath(*rel)


def _scoped_property(name: str) -> property:
    def getter(_self: types.ModuleType) -> Path:
        return scoped(name)

    def setter(_self: types.ModuleType, value: Path) -> None:
        value = Path(value)
        _owner_overrides.pop(name, None)
        if value != _owner_default(name):
            _owner_overrides[name] = value

    def deleter(_self: types.ModuleType) -> None:
        _owner_overrides.pop(name, None)

    return property(getter, setter, deleter)


_SEGMENT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,79}$")


def safe_segment(value: object) -> str:
    """会拼进路径的标识（会话、运行、日期等）：不许带分隔符或 `..`，否则能跳出用户自己的目录。"""
    v = str(value or "")
    if not _SEGMENT_RE.fullmatch(v) or ".." in v:
        raise ValueError("标识格式无效")
    return v


class _PathsModule(types.ModuleType):
    @property
    def TENANTS_DIR(self) -> Path:
        return tenants_dir()

    @TENANTS_DIR.setter
    def TENANTS_DIR(self, value: Path | None) -> None:
        global _tenants_dir_override
        _tenants_dir_override = Path(value) if value is not None else None

    @TENANTS_DIR.deleter
    def TENANTS_DIR(self) -> None:
        global _tenants_dir_override
        _tenants_dir_override = None


for _name in _SCOPED:
    setattr(_PathsModule, _name, _scoped_property(_name))

sys.modules[__name__].__class__ = _PathsModule
