"""数据库连接与双写开关。密钥只读环境变量，不写日志。"""

from __future__ import annotations

import os


def database_url() -> str | None:
    """优先 LUCKYCAT_DATABASE_URL，其次 DATABASE_URL。空字符串视为未配置。"""
    for key in ("LUCKYCAT_DATABASE_URL", "DATABASE_URL"):
        raw = (os.environ.get(key) or "").strip()
        if raw:
            return raw
    return None


def db_enabled() -> bool:
    """显式关闭：LUCKYCAT_DB=0/false/off；否则有连接串即启用。"""
    flag = (os.environ.get("LUCKYCAT_DB") or "").strip().lower()
    if flag in ("0", "false", "off", "no", "disabled"):
        return False
    if flag in ("1", "true", "on", "yes", "enabled"):
        return True
    return database_url() is not None


def dual_write_enabled() -> bool:
    """Postgres 为主写入时是否继续写文件。默认 true（过渡期双写）。"""
    if not db_enabled():
        return False
    flag = (os.environ.get("LUCKYCAT_DUAL_WRITE") or "true").strip().lower()
    return flag not in ("0", "false", "off", "no")


def read_prefer_db() -> bool:
    """读优先 Postgres，缺则回退文件。默认 true。"""
    if not db_enabled():
        return False
    flag = (os.environ.get("LUCKYCAT_DB_READ") or "true").strip().lower()
    return flag not in ("0", "false", "off", "no")


def write_files_enabled() -> bool:
    """无库时必须写文件；有库时由双写开关决定。游客不进库，只写文件。"""
    from .. import tenant

    if not db_enabled() or tenant.is_guest():
        return True
    return dual_write_enabled()
