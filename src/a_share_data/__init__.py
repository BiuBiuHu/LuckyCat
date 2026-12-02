"""A股数据层（AkShare）。数字与新闻由本模块拉取，禁止由 LLM 编造。"""

from __future__ import annotations

from importlib import import_module
from typing import Any

# 惰性导出：import a_share_data.realtime 这类轻量子模块时不必加载 akshare/pandas。
_EXPORTS = {
    "fetch_quotes_for_codes": "quotes",
    "refresh_portfolio_quotes": "quotes",
    "fetch_news_for_code": "news",
    "fetch_fundamentals_for_code": "fundamentals",
    "evaluate_liquidity_gate": "liquidity",
}

__all__ = list(_EXPORTS)


def __getattr__(name: str) -> Any:
    module = _EXPORTS.get(name)
    if module is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    return getattr(import_module(f".{module}", __name__), name)
