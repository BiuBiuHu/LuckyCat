"""按用户隔离的持仓读写；统一落到 tenant 的 paths.PORTFOLIO。

规则：
- 站长（tenant.OWNER / 主账号用户名）继续读写仓库 configs/portfolio.yaml
- 成员：data/tenants/<id>/configs/portfolio.yaml
- 兼容读/迁：internal/portfolios/<owner>/（PR #12 遗留）
- 永不写入 portfolio.example.yaml
- 写前备份到 configs/backups/（或租户 configs/backups/），可回滚
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import yaml

from . import paths, tenant

_TZ = timezone(timedelta(hours=8))
_lock = threading.Lock()
_SAFE = re.compile(r"[^a-zA-Z0-9._-]+")
_log = logging.getLogger(__name__)


def _safe_owner(owner: str) -> str:
    s = _SAFE.sub("_", (owner or "").strip())[:48]
    return s or "user"


def primary_owner() -> str:
    return (os.environ.get("LUCKYCAT_AUTH_USER") or "admin").strip() or "admin"


def resolve_tenant_id(owner: str | None) -> str:
    """调用方传入的 owner（用户名或 u…/g…/owner）→ 租户 id。

    与微信 resolve_tenant_for_owner 对齐：合法租户 id 原样使用，其余（含 admin）→ OWNER。
    """
    o = (owner or "").strip()
    if o and tenant.valid_id(o):
        return o
    return tenant.OWNER


def is_guest(owner: str | None) -> bool:
    u = (owner or "").strip()
    if not u or u.lower() in {"guest", "anonymous", "anon"}:
        return True
    if tenant.valid_id(u) and tenant.is_guest(u):
        return True
    return False


def assert_owner_allowed(owner: str | None) -> str:
    if is_guest(owner):
        raise PermissionError("游客不可读写持仓")
    return _safe_owner(owner or "")


def portfolio_dir(owner: str) -> Path:
    """持仓所在 configs 目录（站长=仓库 configs；成员=tenants/<id>/configs）。"""
    tid = resolve_tenant_id(owner)
    with tenant.use(tid):
        d = paths.CONFIGS
        d.mkdir(parents=True, exist_ok=True)
        return d


def portfolio_path(owner: str) -> Path:
    tid = resolve_tenant_id(owner)
    with tenant.use(tid):
        return paths.PORTFOLIO


def backups_dir(owner: str) -> Path:
    d = portfolio_dir(owner) / "backups"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _legacy_owner_keys(owner: str) -> list[str]:
    """遗留 internal/portfolios/<key>/ 可能用过的目录名。"""
    keys: list[str] = []
    raw = (owner or "").strip()
    tid = resolve_tenant_id(owner)
    for k in (raw, _safe_owner(raw), tid, _safe_owner(tid), primary_owner(), _safe_owner(primary_owner())):
        if not k or k == tenant.OWNER:
            continue
        if k not in keys:
            keys.append(k)
    return keys


def legacy_portfolio_dir(owner_key: str) -> Path:
    """PR #12 遗留目录：始终挂在站长 INTERNAL/portfolios/<key>/。"""
    return paths.scoped("INTERNAL", tenant.OWNER) / "portfolios" / _safe_owner(owner_key)


def legacy_portfolio_path(owner_key: str) -> Path:
    return legacy_portfolio_dir(owner_key) / "portfolio.yaml"


def find_legacy_portfolio(owner: str) -> Path | None:
    for key in _legacy_owner_keys(owner):
        p = legacy_portfolio_path(key)
        if p.is_file():
            return p
    return None


def _ts() -> str:
    return datetime.now(_TZ).strftime("%Y%m%d-%H%M%S")


def _load_yaml(path: Path) -> dict[str, Any]:
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict):
        raise ValueError("portfolio.yaml 格式错误：顶层须为映射")
    return data


def migrate_legacy_portfolio(owner: str, *, force: bool = False) -> Path | None:
    """把 internal/portfolios/<owner>/ 拷到 tenant 规范路径；成功返回规范路径。

    - 规范路径已存在且非 force → 跳过（返回 None）
    - 站长：仅当 configs/portfolio.yaml 不存在（或 force）时才迁入，避免覆盖全局仓
    """
    assert_owner_allowed(owner)
    tid = resolve_tenant_id(owner)
    legacy = find_legacy_portfolio(owner)
    if legacy is None:
        return None

    with tenant.use(tid):
        target = paths.PORTFOLIO
        if target.exists() and not force:
            return None
        # 站长额外保护：已有全局仓绝不被遗留覆盖（除非 force）
        if tid == tenant.OWNER and target.exists() and not force:
            return None

        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + ".tmp")
        shutil.copy2(legacy, tmp)
        os.replace(tmp, target)
        try:
            if tid == tenant.OWNER:
                os.chmod(target, 0o600)
        except OSError:
            pass

        # 一并迁备份
        legacy_backs = legacy.parent / "backups"
        if legacy_backs.is_dir():
            dest_backs = backups_dir(owner)
            for src in sorted(legacy_backs.glob("portfolio-*.yaml")):
                dest = dest_backs / src.name
                if not dest.exists():
                    shutil.copy2(src, dest)

        # 遗留目录改名保留，不立即删除
        try:
            parent = legacy.parent
            stamp = _ts()
            archived = parent.with_name(f"{parent.name}.migrated-{stamp}")
            if not archived.exists():
                parent.rename(archived)
        except OSError as e:
            _log.warning("legacy portfolio archive failed owner=%s err=%s", owner, e)

        _log.info(
            "migrated portfolio owner=%s tid=%s from=%s to=%s",
            _safe_owner(owner),
            tid,
            legacy,
            target,
        )
        return target


def load_portfolio_for(owner: str) -> dict[str, Any]:
    """读用户持仓；主账号无文件时回退 example（只读，不复制）。兼容遗留路径。"""
    tid = resolve_tenant_id(owner)
    with tenant.use(tid):
        p = paths.PORTFOLIO
        if p.exists():
            return _load_yaml(p)

    # 规范路径缺失：尝试迁/读遗留
    legacy = find_legacy_portfolio(owner)
    if legacy is not None:
        # 非站长：读时自动迁到 tenant；站长仅在全局仓不存在时迁
        if tid != tenant.OWNER or not portfolio_path(owner).exists():
            migrated = migrate_legacy_portfolio(owner)
            if migrated is not None and migrated.exists():
                return _load_yaml(migrated)
        return _load_yaml(legacy)

    if tid == tenant.OWNER:
        ex = paths.PORTFOLIO_EXAMPLE
        if ex.exists():
            return _load_yaml(ex)
    return {
        "as_of": datetime.now(_TZ).strftime("%Y-%m-%d"),
        "cash_cny": None,
        "positions": [],
        "source": "empty",
    }


def backup_portfolio(owner: str) -> Path | None:
    """写前备份；无现有文件则返回 None。"""
    p = portfolio_path(owner)
    if not p.exists():
        return None
    dest = backups_dir(owner) / f"portfolio-{_ts()}.yaml"
    shutil.copy2(p, dest)
    files = sorted(backups_dir(owner).glob("portfolio-*.yaml"), key=lambda x: x.name)
    for old in files[:-20]:
        try:
            old.unlink()
        except OSError:
            pass
    return dest


def write_portfolio_for(owner: str, data: dict[str, Any], *, backup: bool = True) -> Path:
    """原子写入用户持仓（只写规范路径）；可选备份。禁止写 example。"""
    assert_owner_allowed(owner)
    if not isinstance(data, dict):
        raise ValueError("持仓须为映射")
    # 写前若仅有遗留则先迁，避免备份丢历史
    if not portfolio_path(owner).exists() and find_legacy_portfolio(owner) is not None:
        migrate_legacy_portfolio(owner)

    tid = resolve_tenant_id(owner)
    with tenant.use(tid):
        target = paths.PORTFOLIO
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
                if tid == tenant.OWNER:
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
    payload = src.read_text(encoding="utf-8")
    with _lock:
        backup_portfolio(owner)
        target = portfolio_path(owner)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + ".tmp")
        tmp.write_text(payload, encoding="utf-8")
        os.replace(tmp, target)
    return target


def list_legacy_portfolio_owners() -> list[str]:
    """扫描站长 INTERNAL/portfolios/ 下仍可迁移的目录名。"""
    base = paths.scoped("INTERNAL", tenant.OWNER) / "portfolios"
    if not base.is_dir():
        return []
    out: list[str] = []
    for child in sorted(base.iterdir()):
        if not child.is_dir():
            continue
        if ".migrated-" in child.name:
            continue
        if (child / "portfolio.yaml").is_file():
            out.append(child.name)
    return out
