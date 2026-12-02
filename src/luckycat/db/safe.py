"""安全包装：DB 写失败不打断主流程（双写过渡期）。"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import TypeVar

from .config import db_enabled, read_prefer_db
from .engine import get_session_factory

logger = logging.getLogger("luckycat.db")
T = TypeVar("T")


def db_write(fn: Callable) -> bool:
    """执行写事务；成功 True，跳过/失败 False。"""
    if not db_enabled():
        return False
    factory = get_session_factory()
    if factory is None:
        return False
    session = factory()
    try:
        fn(session)
        session.commit()
        return True
    except Exception as e:  # noqa: BLE001
        session.rollback()
        logger.warning("db write failed: %s", type(e).__name__)
        return False
    finally:
        session.close()


def db_read(fn: Callable[..., T], default: T | None = None) -> T | None:
    """执行读；失败或未启用返回 default。"""
    if not read_prefer_db():
        return default
    factory = get_session_factory()
    if factory is None:
        return default
    session = factory()
    try:
        return fn(session)
    except Exception as e:  # noqa: BLE001
        logger.warning("db read failed: %s", type(e).__name__)
        return default
    finally:
        session.close()
