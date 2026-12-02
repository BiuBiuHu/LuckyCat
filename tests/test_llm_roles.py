"""角色分档：交互档用快模型，深度档保持最强思考。"""

from __future__ import annotations

from luckycat.llm_roles import model_name, normalize_profile, resolve


def test_interactive_bull_is_fast_low() -> None:
    spec = resolve("bull", "interactive")
    assert spec.tier == "fast"
    assert spec.thinking is True
    assert spec.effort == "low"
    assert model_name(spec) == "deepseek-flash"


def test_interactive_trader_stays_strong() -> None:
    spec = resolve("trader", "interactive")
    assert spec.tier == "strong"
    assert spec.effort == "high"


def test_deep_matches_max_effort() -> None:
    spec = resolve("judge", "deep")
    assert spec.tier == "strong"
    assert spec.effort == "max"
    assert spec.timeout_s == 300


def test_profile_env_forces_callers(monkeypatch) -> None:  # noqa: ANN001
    monkeypatch.setenv("LLM_PROFILE", "deep")
    assert normalize_profile("interactive") == "deep"


def test_role_model_override(monkeypatch) -> None:  # noqa: ANN001
    monkeypatch.setenv("LLM_ROLE_BULL_MODEL", "deepseek-v4-pro")
    spec = resolve("bull", "interactive")
    assert model_name(spec) == "deepseek-v4-pro"
