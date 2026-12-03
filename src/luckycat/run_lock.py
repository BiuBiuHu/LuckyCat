"""研究流水线运行锁（每个用户一把）：结束/异常/取消都必须释放。"""

from __future__ import annotations

import threading
from typing import Any


class PipelineRunLock:
    """进程内单飞锁。

    - ``acquire()`` 成功返回 generation；``release(generation)`` 仅当仍是同一代时清 running。
    - ``force_release()`` 递增 generation 并立即 ``running=False``（cancel / 运维清锁）。
    - 旧任务的 ``release`` 不会把新任务的锁清掉，也不会把已 force 的锁重新置回 True。
    """

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.running = False
        self.last_error: str | None = None
        self._generation = 0
        self._cancel_flags: dict[str, bool] = {}

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "running": self.running,
                "last_error": self.last_error,
                "generation": self._generation,
            }

    def acquire(self) -> int:
        with self._lock:
            if self.running:
                raise RuntimeError("已有流水线在运行")
            self.running = True
            self.last_error = None
            self._generation += 1
            return self._generation

    def release(self, generation: int | None = None) -> None:
        with self._lock:
            if generation is None or generation == self._generation:
                self.running = False

    def force_release(self, *, error: str | None = None) -> int:
        """取消或清锁：立刻 running=False，并使进行中的 release 失效。"""
        with self._lock:
            self.running = False
            if error is not None:
                self.last_error = error
            self._generation += 1
            return self._generation

    def set_error(self, message: str | None) -> None:
        with self._lock:
            self.last_error = message

    def request_cancel(self, conversation_id: str) -> None:
        with self._lock:
            self._cancel_flags[conversation_id] = True

    def clear_cancel(self, conversation_id: str) -> None:
        with self._lock:
            self._cancel_flags.pop(conversation_id, None)

    def is_cancelled(self, conversation_id: str) -> bool:
        with self._lock:
            return bool(self._cancel_flags.get(conversation_id))

    def cancel_and_unlock(self, conversation_id: str) -> dict[str, Any]:
        """标取消 + 强制释放全局 running（cancel API 主路径）。"""
        with self._lock:
            self._cancel_flags[conversation_id] = True
            self.running = False
            self._generation += 1
            return {
                "conversation_id": conversation_id,
                "cancel_requested": True,
                "running": False,
                "generation": self._generation,
            }


class TenantRunLocks:
    """每个用户一把锁：一个用户在跑分析不挡别人，取消也只影响自己。"""

    def __init__(self) -> None:
        self._guard = threading.Lock()
        self._locks: dict[str, PipelineRunLock] = {}

    def _current(self) -> PipelineRunLock:
        from . import tenant

        tenant_id = tenant.current_id()
        with self._guard:
            lock = self._locks.get(tenant_id)
            if lock is None:
                lock = self._locks[tenant_id] = PipelineRunLock()
            return lock

    def __getattr__(self, name: str) -> Any:
        return getattr(self._current(), name)


# 进程单例（API 与单测可替换）
pipeline_lock = TenantRunLocks()
