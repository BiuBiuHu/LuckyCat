"""SQLAlchemy engine / session 工厂（惰性初始化）。"""

from __future__ import annotations

import logging
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from .config import database_url, db_enabled

logger = logging.getLogger("luckycat.db")

_lock = threading.Lock()
_engine: Engine | None = None
_SessionLocal: sessionmaker[Session] | None = None
_init_failed = False


def reset_engine() -> None:
    """测试用：重置惰性单例。"""
    global _engine, _SessionLocal, _init_failed
    with _lock:
        if _engine is not None:
            _engine.dispose()
        _engine = None
        _SessionLocal = None
        _init_failed = False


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


def get_session_factory() -> sessionmaker[Session] | None:
    if get_engine() is None:
        return None
    return _SessionLocal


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
