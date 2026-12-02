"""意图路由：闲聊不得进图；默认不得 fallback portfolio_review。"""

from __future__ import annotations

from luckycat.nodes import intent_router


def _intent(q: str, *, symbols: list[str] | None = None) -> str:
    out = intent_router({"query": q, "symbols": symbols or []})
    return str(out["intent"])


def test_who_are_you_is_chat() -> None:
    assert _intent("你是谁？") == "chat"
    assert _intent("你是谁") == "chat"


def test_greeting_and_capability_are_chat() -> None:
    assert _intent("你好") == "chat"
    assert _intent("你能做什么") == "chat"
    assert _intent("hello") == "chat"


def test_default_is_chat_not_portfolio() -> None:
    assert _intent("随便聊聊") == "chat"
    assert _intent("今天天气不错") == "chat"


def test_portfolio_keywords_enter_graph() -> None:
    assert _intent("今日复盘") == "portfolio_review"
    assert _intent("哪些该卖哪些可加仓") == "portfolio_review"
    assert _intent("帮我盯盘") == "portfolio_review"


def test_deep_symbol_needs_code_context() -> None:
    assert _intent("513310 怎么样") == "deep_symbol"
    assert _intent("513310.SH") == "deep_symbol"


def test_hello_plus_review_still_portfolio() -> None:
    assert _intent("你好，帮我复盘一下持仓") == "portfolio_review"


def test_macro_and_refuse() -> None:
    assert _intent("流动性门控怎么样") == "macro_only"
    assert _intent("给我稳赚的票") == "out_of_scope"
