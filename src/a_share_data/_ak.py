"""AkShare 兼容层：1.20.44+ 起大量函数改名，这里按候选名依次尝试。"""

from __future__ import annotations

from typing import Any


def ak_call(names: list[str], **kwargs: Any) -> Any:
    import akshare as ak

    last_err: Exception | None = None
    for n in names:
        try:
            fn = getattr(ak, n)
        except AttributeError as e:  # 新版对旧名抛 AttributeError
            last_err = e
            continue
        return fn(**kwargs)
    raise RuntimeError(f"akshare has none of {names}: {last_err}")
