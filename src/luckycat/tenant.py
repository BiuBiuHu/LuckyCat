"""多用户隔离：当前租户（用户）上下文。

每个用户一套独立数据。隔离只靠两个收口点：

- 文件：`luckycat.paths` 里的目录按当前租户解析；
- 数据库：`luckycat.db.engine` 发出的会话按当前租户切到各自的 schema。

站长（owner）沿用原来的目录和 `public` schema，所以现有数据不用搬。
游客（g 开头）是临时租户：只有文件、不建 schema，到期整目录清掉（见 `luckycat.guests`）。

严格模式（API 进程在开启邮箱登录后打开）下，没有租户上下文就读写数据会直接报错，
而不是悄悄落到站长的数据上。新开线程时用 `bind()` 把租户带过去。
"""

from __future__ import annotations

import os
import re
import secrets
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
from typing import Any, TypeVar

OWNER = "owner"
_MEMBER_RE = re.compile(r"^u[0-9a-f]{16}$")
_GUEST_RE = re.compile(r"^g[0-9a-f]{16}$")

_current: ContextVar[str | None] = ContextVar("luckycat_tenant", default=None)
_strict = False

F = TypeVar("F", bound=Callable[..., Any])


class TenantContextMissing(RuntimeError):
    """严格模式下没有租户上下文。"""


def new_member_id() -> str:
    return "u" + secrets.token_hex(8)


def new_guest_id() -> str:
    return "g" + secrets.token_hex(8)


def valid_id(tenant_id: Any) -> bool:
    return isinstance(tenant_id, str) and (
        tenant_id == OWNER
        or bool(_MEMBER_RE.fullmatch(tenant_id))
        or bool(_GUEST_RE.fullmatch(tenant_id))
    )


def is_guest(tenant_id: Any = None) -> bool:
    """是不是游客。不传就看当前上下文；没有上下文时返回 False，不报错。"""
    tid = _current.get() if tenant_id is None else tenant_id
    return isinstance(tid, str) and bool(_GUEST_RE.fullmatch(tid))


def role_of(tenant_id: str) -> str:
    if tenant_id == OWNER:
        return "owner"
    return "guest" if is_guest(tenant_id) else "member"


def set_strict(flag: bool) -> None:
    global _strict
    _strict = bool(flag)


def is_strict() -> bool:
    if (os.environ.get("LUCKYCAT_TENANT_STRICT") or "").strip() == "0":
        return False
    return _strict


def current_id() -> str:
    tenant_id = _current.get()
    if tenant_id is None:
        if is_strict():
            raise TenantContextMissing(
                "没有用户上下文：后台线程或任务需要用 tenant.bind() / tenant.use() 带上用户"
            )
        return OWNER
    return tenant_id


def is_owner() -> bool:
    return current_id() == OWNER


def has_context() -> bool:
    return _current.get() is not None


@contextmanager
def use(tenant_id: str) -> Iterator[str]:
    if not valid_id(tenant_id):
        raise ValueError("无效的用户标识")
    token = _current.set(tenant_id)
    try:
        yield tenant_id
    finally:
        _current.reset(token)


def bind(fn: F) -> F:
    """把当前租户绑到 fn 上，供新线程 / 线程池调用。"""
    tenant_id = current_id()

    @wraps(fn)
    def inner(*args: Any, **kwargs: Any) -> Any:
        with use(tenant_id):
            return fn(*args, **kwargs)

    return inner  # type: ignore[return-value]
