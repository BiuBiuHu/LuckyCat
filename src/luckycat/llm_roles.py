"""角色到模型、思考强度和超时的映射。

档位：
- interactive：对话里的普通提问，偏快
- deep：求证重跑、命令行、日更，与改动前的最强配置一致

环境变量优先级：LLM_ROLE_<角色>_* 覆盖单个角色，LLM_PROFILE 强制全部调用方用同一档位。
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Literal

Tier = Literal["strong", "fast"]

_PROFILES = ("interactive", "deep")


@dataclass(frozen=True)
class RoleSpec:
    tier: Tier
    thinking: bool
    effort: str | None
    timeout_s: float
    temperature: float = 0.2
    model_override: str | None = None


def _spec(
    tier: Tier,
    thinking: bool,
    effort: str | None,
    timeout_s: float,
) -> RoleSpec:
    return RoleSpec(tier, thinking, effort, timeout_s)


# 交互档的取值是初始值，基准跑完后只改这张表。
_TABLE: dict[str, dict[str, RoleSpec]] = {
    "interactive": {
        "intent": _spec("fast", False, None, 20),
        "outer": _spec("fast", False, None, 25),
        "analyst_news": _spec("fast", False, None, 40),
        "analyst_fund": _spec("fast", False, None, 40),
        "bull": _spec("fast", True, "low", 90),
        "bear": _spec("fast", True, "low", 90),
        "judge": _spec("strong", True, "high", 150),
        "trader": _spec("strong", True, "high", 180),
        "answer": _spec("strong", True, "low", 120),
    },
    "deep": {
        "intent": _spec("strong", True, "low", 45),
        "outer": _spec("fast", False, None, 25),
        "analyst_news": _spec("strong", True, "max", 180),
        "analyst_fund": _spec("strong", True, "max", 180),
        "bull": _spec("strong", True, "max", 300),
        "bear": _spec("strong", True, "max", 300),
        "judge": _spec("strong", True, "max", 300),
        "trader": _spec("strong", True, "max", 300),
        "answer": _spec("strong", True, "high", 300),
    },
}

_DEFAULTS = {
    "intent": _spec("strong", True, "low", 45),
    "outer": _spec("fast", False, None, 25),
    "analyst_news": _spec("strong", True, "max", 180),
    "analyst_fund": _spec("strong", True, "max", 180),
    "bull": _spec("strong", True, "max", 300),
    "bear": _spec("strong", True, "max", 300),
    "judge": _spec("strong", True, "max", 300),
    "trader": _spec("strong", True, "max", 300),
    "answer": _spec("strong", True, "high", 300),
}


def forced_profile() -> str | None:
    name = (os.environ.get("LLM_PROFILE") or "").strip().lower()
    return name if name in _PROFILES else None


def normalize_profile(profile: str | None, *, default: str = "deep") -> str:
    forced = forced_profile()
    if forced:
        return forced
    name = (profile or default).strip().lower()
    return name if name in _PROFILES else "deep"


def resolve(role: str, profile: str | None = None) -> RoleSpec:
    prof = normalize_profile(profile)
    base = _TABLE.get(prof, _TABLE["deep"]).get(role) or _DEFAULTS.get(role) or _DEFAULTS["trader"]
    key = role.upper()
    model = (os.environ.get(f"LLM_ROLE_{key}_MODEL") or "").strip() or None
    effort = (os.environ.get(f"LLM_ROLE_{key}_EFFORT") or "").strip().lower() or base.effort
    thinking_env = (os.environ.get(f"LLM_ROLE_{key}_THINKING") or "").strip().lower()
    thinking = base.thinking
    if thinking_env:
        thinking = thinking_env not in ("0", "false", "off", "disabled", "none")
    timeout = base.timeout_s
    raw_timeout = (os.environ.get(f"LLM_ROLE_{key}_TIMEOUT") or "").strip()
    if raw_timeout:
        try:
            timeout = float(raw_timeout)
        except ValueError:
            pass
    if effort not in ("low", "high", "max"):
        effort = base.effort
    return RoleSpec(
        base.tier,
        thinking,
        effort,
        timeout,
        base.temperature,
        model,
    )


def model_name(spec: RoleSpec) -> str:
    if spec.model_override:
        return spec.model_override
    if spec.tier == "fast":
        return (os.environ.get("LLM_MODEL_FAST") or "deepseek-flash").strip() or "deepseek-flash"
    return (
        os.environ.get("LLM_MODEL_STRONG")
        or os.environ.get("LLM_MODEL")
        or "deepseek-v4-pro"
    ).strip() or "deepseek-v4-pro"
