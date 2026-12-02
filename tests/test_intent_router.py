"""意图路由：由模型结构化分类；默认不得 fallback portfolio_review。"""

from __future__ import annotations

from luckycat.nodes import _normalize_intent, intent_router


def test_normalize_maps_aliases() -> None:
    assert _normalize_intent("deep_research") == "deep_symbol"
    assert _normalize_intent("smalltalk") == "chat"
    assert _normalize_intent("unknown_thing") == "chat"


def test_caller_override_still_works() -> None:
    out = intent_router({"query": "x", "intent": "portfolio_review", "symbols": []})
    assert out["intent"] == "portfolio_review"
    assert out["decision"] is True


def test_llm_who_are_you_is_chat(monkeypatch) -> None:  # noqa: ANN001
    import luckycat.llm_client as llm_mod

    monkeypatch.setattr(llm_mod, "llm_ready", lambda: True)
    monkeypatch.setattr(
        llm_mod,
        "chat_json",
        lambda **kwargs: {"intent": "chat", "reason": "身份询问", "symbols": []},
    )
    out = intent_router({"query": "你是谁？", "symbols": [], "mode": "llm"})
    assert out["intent"] == "chat"
    assert out["intent"] != "portfolio_review"


def test_llm_review_is_portfolio(monkeypatch) -> None:  # noqa: ANN001
    import luckycat.llm_client as llm_mod

    monkeypatch.setattr(llm_mod, "llm_ready", lambda: True)
    monkeypatch.setattr(
        llm_mod,
        "chat_json",
        lambda **kwargs: {
            "intent": "portfolio_review",
            "reason": "持仓复盘",
            "symbols": [],
        },
    )
    out = intent_router({"query": "今日复盘", "symbols": [], "mode": "llm"})
    assert out["intent"] == "portfolio_review"


def test_llm_watch_maps_to_portfolio_path(monkeypatch) -> None:  # noqa: ANN001
    import luckycat.llm_client as llm_mod

    monkeypatch.setattr(llm_mod, "llm_ready", lambda: True)
    monkeypatch.setattr(
        llm_mod,
        "chat_json",
        lambda **kwargs: {"intent": "watch", "reason": "盯盘", "symbols": []},
    )
    out = intent_router({"query": "帮我盯盘", "symbols": [], "mode": "llm"})
    assert out["intent"] == "portfolio_review"


def test_no_llm_defaults_to_chat_not_portfolio(monkeypatch) -> None:  # noqa: ANN001
    import luckycat.llm_client as llm_mod

    monkeypatch.setattr(llm_mod, "llm_ready", lambda: False)
    out = intent_router({"query": "你是谁？", "symbols": []})
    assert out["intent"] == "chat"


def test_llm_failure_defaults_to_chat(monkeypatch) -> None:  # noqa: ANN001
    import luckycat.llm_client as llm_mod

    monkeypatch.setattr(llm_mod, "llm_ready", lambda: True)

    def _boom(**kwargs):  # noqa: ANN003
        raise RuntimeError("boom")

    monkeypatch.setattr(llm_mod, "chat_json", _boom)
    out = intent_router({"query": "随便", "symbols": []})
    assert out["intent"] == "chat"
