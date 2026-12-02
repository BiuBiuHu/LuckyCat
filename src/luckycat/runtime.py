"""一次分析运行的回调与计时。state 里只放可序列化数据，句柄都放这里。"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from langchain_core.runnables import RunnableConfig


class PipelineCancelled(Exception):
    """用户取消研究流水线。"""


StepCb = Callable[[dict[str, Any]], None]
DeltaCb = Callable[[dict[str, Any]], None]
CardCb = Callable[[dict[str, Any]], None]
CancelCb = Callable[[], bool]


@dataclass
class StepEmitter:
    """按步骤标识各自计时。并行时不会把还在跑的步骤收成完成。"""

    on_step: StepCb | None
    should_cancel: CancelCb | None = None
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _t0: dict[str, float] = field(default_factory=dict)
    _meta: dict[str, dict[str, str]] = field(default_factory=dict)

    def _check(self) -> None:
        if self.should_cancel and self.should_cancel():
            raise PipelineCancelled("用户取消")

    def _emit(self, payload: dict[str, Any]) -> None:
        if self.on_step:
            self.on_step(payload)

    def start(self, step: str, label: str, *, lane: str = "", role: str = "") -> None:
        self._check()
        with self._lock:
            self._t0[step] = time.monotonic()
            self._meta[step] = {"label": label, "lane": lane, "role": role}
        self._emit(
            {
                "step": step,
                "status": "running",
                "label": label,
                "elapsed_ms": 0,
                "lane": lane,
                "role": role,
            }
        )

    def _finish(
        self,
        step: str,
        status: str,
        *,
        summary: str = "",
        detail: str = "",
        data: dict[str, Any] | None = None,
        error: str | None = None,
    ) -> None:
        with self._lock:
            meta = self._meta.get(step) or {}
            t0 = self._t0.get(step)
        elapsed = int((time.monotonic() - t0) * 1000) if t0 else 0
        payload: dict[str, Any] = {
            "step": step,
            "status": status,
            "label": meta.get("label") or step,
            "summary": summary,
            "detail": detail or summary,
            "elapsed_ms": elapsed,
            "lane": meta.get("lane") or "",
            "role": meta.get("role") or "",
        }
        if data:
            payload["data"] = data
        if error:
            payload["error"] = error
        self._emit(payload)

    def done(
        self,
        step: str,
        *,
        summary: str = "",
        detail: str = "",
        data: dict[str, Any] | None = None,
    ) -> None:
        self._check()
        self._finish(step, "done", summary=summary, detail=detail, data=data)

    def fail(self, step: str, *, reason: str) -> None:
        self._finish(step, "failed", summary=reason, detail=reason, error=reason)


@dataclass
class PipelineRuntime:
    mode: str
    profile: str
    as_of: str
    steps: StepEmitter
    recorder: Any = None
    on_llm_delta: DeltaCb | None = None
    on_card: CardCb | None = None
    should_cancel: CancelCb | None = None


def rt_of(config: RunnableConfig) -> PipelineRuntime:
    return config["configurable"]["rt"]
