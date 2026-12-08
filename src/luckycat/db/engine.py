"""SQLAlchemy engine / session 工厂（惰性初始化）。

多用户：会话按当前用户切 schema。站长用 `public`（原样），其他用户用 `tenant_<id>`，
表结构相同。业务代码照常写查询，不需要也不应该自己加用户过滤条件。
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from .. import tenant
from .config import database_url, db_enabled

logger = logging.getLogger("luckycat.db")

_lock = threading.Lock()
_engine: Engine | None = None
_SessionLocal: sessionmaker[Session] | None = None
_init_failed = False
_ensured_schemas: set[str] = set()


def reset_engine() -> None:
    """测试用：重置惰性单例。"""
    global _engine, _SessionLocal, _init_failed
    with _lock:
        if _engine is not None:
            _engine.dispose()
        _engine = None
        _SessionLocal = None
        _init_failed = False
        _ensured_schemas.clear()


def get_engine() -> Engine | None:
    global _engine, _SessionLocal, _init_failed
    if not db_enabled() or _init_failed:
        return None
    if _engine is not None:
        return _engine
    url = database_url()
    if not url:
        return None
    with _lock:
        if _engine is not None:
            return _engine
        if _init_failed:
            return None
        try:
            eng = create_engine(
                url,
                pool_pre_ping=True,
                pool_size=3,
                max_overflow=5,
                future=True,
            )
            with eng.connect() as conn:
                conn.execute(text("SELECT 1"))
            _engine = eng
            _SessionLocal = sessionmaker(bind=eng, autoflush=False, autocommit=False, future=True)
            return _engine
        except Exception as e:  # noqa: BLE001
            _init_failed = True
            logger.warning("postgres unavailable, falling back to files: %s", type(e).__name__)
            return None


def tenant_schema(tenant_id: str | None = None) -> str | None:
    """用户对应的 schema 名；站长返回 None（默认 schema）。"""
    tid = tenant_id or tenant.current_id()
    if not tenant.valid_id(tid):
        raise ValueError("无效的用户标识")
    return None if tid == tenant.OWNER else f"tenant_{tid}"


def _alembic_head() -> str | None:
    try:
        from pathlib import Path

        from alembic.config import Config
        from alembic.script import ScriptDirectory

        repo = Path(__file__).resolve().parents[3]
        cfg = Config(str(repo / "alembic.ini"))
        cfg.set_main_option("script_location", str(repo / "alembic"))
        return ScriptDirectory.from_config(cfg).get_current_head()
    except Exception:  # noqa: BLE001
        return None


def ensure_tenant_schema(tenant_id: str) -> bool:
    """建用户的 schema 和全部业务表（已存在则跳过）。站长或没有库时什么都不做。"""
    if tenant.is_guest(tenant_id):
        return False
    schema = tenant_schema(tenant_id)
    if schema is None:
        return False
    eng = get_engine()
    if eng is None:
        return False
    if schema in _ensured_schemas:
        return True
    from .models import Base

    with _lock:
        if schema in _ensured_schemas:
            return True
        with eng.begin() as conn:
            conn.execute(text(f'CREATE SCHEMA IF NOT EXISTS "{schema}"'))
            Base.metadata.create_all(
                conn.execution_options(schema_translate_map={None: schema}),
                checkfirst=True,
            )
            # 记下建表时的迁移版本，之后的迁移从这里接着跑（见 alembic/env.py 的 tenant_schema）
            head = _alembic_head()
            if head:
                conn.execute(
                    text(
                        f'CREATE TABLE IF NOT EXISTS "{schema}".alembic_version '
                        "(version_num VARCHAR(32) NOT NULL PRIMARY KEY)"
                    )
                )
                has = conn.execute(
                    text(f'SELECT count(*) FROM "{schema}".alembic_version')
                ).scalar()
                if not has:
                    conn.execute(
                        text(f'INSERT INTO "{schema}".alembic_version (version_num) VALUES (:v)'),
                        {"v": head},
                    )
        _ensured_schemas.add(schema)
    return True


def list_tenant_schemas() -> list[str]:
    eng = get_engine()
    if eng is None:
        return []
    with eng.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT schema_name FROM information_schema.schemata "
                "WHERE schema_name LIKE 'tenant%' ORDER BY schema_name"
            )
        ).all()
    return [
        r[0]
        for r in rows
        if r[0].startswith("tenant_") and tenant.valid_id(r[0][7:]) and not tenant.is_guest(r[0][7:])
    ]


def _new_session() -> Session:
    """当前用户的会话。"""
    assert _SessionLocal is not None and _engine is not None
    schema = tenant_schema()
    if schema is None:
        return _SessionLocal()
    ensure_tenant_schema(tenant.current_id())
    return _SessionLocal(
        bind=_engine.execution_options(schema_translate_map={None: schema})
    )


def get_session_factory() -> Callable[[], Session] | None:
    # 游客是临时的：数据只落文件，到期删目录即可，不为他们建 schema
    if tenant.is_guest():
        return None
    if get_engine() is None:
        return None
    return _new_session


@contextmanager
def session_scope() -> Iterator[Session]:
    factory = get_session_factory()
    if factory is None:
        raise RuntimeError("database not configured")
    session = factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def try_session() -> Session | None:
    """拿不到库时返回 None（调用方回退文件）。"""
    factory = get_session_factory()
    if factory is None:
        return None
    return factory()


def db_ping() -> dict[str, Any]:
    eng = get_engine()
    if eng is None:
        return {"ok": False, "enabled": db_enabled(), "reason": "no_engine"}
    try:
        with eng.connect() as conn:
            conn.execute(text("SELECT 1"))
        return {"ok": True, "enabled": True}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "enabled": True, "reason": type(e).__name__}
