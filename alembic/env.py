"""Alembic 环境：从 LUCKYCAT_DATABASE_URL / DATABASE_URL 读取连接串。"""

from __future__ import annotations

import os
import sys
from logging.config import fileConfig
from pathlib import Path

from alembic import context
from sqlalchemy import engine_from_config, pool

# 保证可 import luckycat
REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from luckycat.db.models import Base  # noqa: E402

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def _url() -> str:
    url = (os.environ.get("LUCKYCAT_DATABASE_URL") or os.environ.get("DATABASE_URL") or "").strip()
    if not url:
        raise RuntimeError(
            "Set LUCKYCAT_DATABASE_URL or DATABASE_URL before running alembic "
            "(never commit real passwords)."
        )
    return url


def _tenant_schema() -> str | None:
    import re

    raw = (context.get_x_argument(as_dictionary=True).get("tenant_schema") or "").strip()
    if not raw:
        return None
    if not re.fullmatch(r"tenant_u[0-9a-f]{16}", raw):
        raise RuntimeError("tenant_schema 必须形如 tenant_u<16 位十六进制>")
    return raw


def run_migrations_offline() -> None:
    context.configure(
        url=_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    cfg = config.get_section(config.config_ini_section) or {}
    cfg["sqlalchemy.url"] = _url()
    connectable = engine_from_config(cfg, prefix="sqlalchemy.", poolclass=pool.NullPool)
    # 多用户：`alembic -x tenant_schema=tenant_u... upgrade head` 把迁移跑在某个用户的 schema 上
    # （`python -m luckycat migrate-tenants` 会对每个用户跑一遍）。
    # 迁移只管业务表；账号表（auth_*）是全局的，由 luckycat.accounts 首次使用时自动建，不走迁移。
    schema = _tenant_schema()
    with connectable.connect() as connection:
        opts: dict = {}
        if schema:
            connection.exec_driver_sql(f'SET search_path TO "{schema}"')
            connection.commit()
            opts["version_table_schema"] = schema
        context.configure(
            connection=connection, target_metadata=target_metadata, compare_type=True, **opts
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
