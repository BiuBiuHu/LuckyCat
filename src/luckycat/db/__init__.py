"""Postgres 持久化：连接、模型、repository。无 DATABASE_URL 时全部静默降级到文件存储。"""

from __future__ import annotations

from .config import database_url, db_enabled, dual_write_enabled, read_prefer_db

__all__ = [
    "database_url",
    "db_enabled",
    "dual_write_enabled",
    "read_prefer_db",
]
