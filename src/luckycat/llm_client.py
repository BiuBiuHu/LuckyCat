"""OpenAI-compatible LLM client（默认 DeepSeek 官方 API · deepseek-v4-pro）。"""

from __future__ import annotations

import json
import os
import re
from typing import Any

import httpx

from . import paths

# 官方文档（api-docs.deepseek.com，2026-12 查证）：
# - 现行模型 id：deepseek-flash（V4.1-Flash）、deepseek-v4-pro（更高能力旗舰）
# - deepseek-chat / deepseek-reasoner 已于 2026-07-24 退役
# - 最强可用档：deepseek-v4-pro（默认识别/思考模式）
DEFAULT_BASE = "https://api.deepseek.com"
DEFAULT_MODEL = "deepseek-v4-pro"


def _load_dotenv() -> None:
    env_path = paths.REPO_ROOT / ".env"
    if not env_path.exists():
        return
    try:
        from dotenv import load_dotenv

        load_dotenv(env_path, override=False)
    except Exception:  # noqa: BLE001
        for line in env_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, _, v = line.partition("=")
            k, v = k.strip(), v.strip().strip("'").strip('"')
            os.environ.setdefault(k, v)


_load_dotenv()


def _base_url() -> str:
    return (os.environ.get("LLM_BASE_URL") or DEFAULT_BASE).rstrip("/")


def _is_deepseek(base: str | None = None) -> bool:
    b = (base or _base_url()).lower()
    return "deepseek" in b


def _is_dashscope(base: str | None = None) -> bool:
    b = (base or _base_url()).lower()
    return "dashscope" in b


def llm_config() -> dict[str, Any]:
    """解析 Key / base / model。DeepSeek 站不回退到百炼 Key。"""
    base = _base_url()
    if _is_deepseek(base):
        # Cursor Secrets 实际名：LLM_API_KEY_DS（用户确认）；兼读 DEEPSEEK_API_KEY / LLM_API_KEY
        deepseek = (
            os.environ.get("LLM_API_KEY_DS")
            or os.environ.get("DEEPSEEK_API_KEY")
            or ""
        ).strip()
        generic = (os.environ.get("LLM_API_KEY") or "").strip()
        qwen_keys = {
            (os.environ.get("LLM_API_KEY_QWen") or "").strip(),
            (os.environ.get("LLM_API_KEY_QWEN") or "").strip(),
            (os.environ.get("LLM_API_KEY_Qwen") or "").strip(),
            (os.environ.get("DASHSCOPE_API_KEY") or "").strip(),
        }
        qwen_keys.discard("")
        # 优先 LLM_API_KEY_DS / DEEPSEEK_API_KEY；LLM_API_KEY 仅在非百炼同款时兼用
        if deepseek:
            key = deepseek
        elif generic and generic not in qwen_keys:
            key = generic
        else:
            key = ""
        provider = "deepseek"
    elif _is_dashscope(base):
        key = (
            os.environ.get("LLM_API_KEY_QWen")
            or os.environ.get("LLM_API_KEY_QWEN")
            or os.environ.get("LLM_API_KEY_Qwen")
            or os.environ.get("DASHSCOPE_API_KEY")
            or os.environ.get("LLM_API_KEY")
            or ""
        ).strip()
        provider = "dashscope"
    else:
        key = (
            os.environ.get("LLM_API_KEY")
            or os.environ.get("DEEPSEEK_API_KEY")
            or os.environ.get("DASHSCOPE_API_KEY")
            or ""
        ).strip()
        provider = "openai-compatible"

    model = (
        os.environ.get("LLM_MODEL")
        or os.environ.get("LLM_MODEL_STRONG")
        or os.environ.get("LLM_MODEL_FAST")
        or DEFAULT_MODEL
    )
    return {
        "api_key": key,
        "base_url": base,
        "model": model,
        "ready": bool(key),
        "provider": provider,
    }


def llm_ready() -> bool:
    return llm_config()["ready"]


def load_prompt(name: str) -> str:
    p = paths.PROMPTS / f"{name}.md"
    if not p.exists():
        return f"你是 {name} 节点。只输出 JSON。"
    return p.read_text(encoding="utf-8")


def _extract_json(text: str) -> dict[str, Any]:
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    candidates = [text]
    m = re.search(r"\{[\s\S]*\}", text)
    if m:
        candidates.append(m.group(0))
    last_err: Exception | None = None
    for cand in candidates:
        for variant in (cand, re.sub(r",\s*([}\]])", r"\1", cand)):
            try:
                data = json.loads(variant)
                if isinstance(data, dict):
                    return data
            except Exception as e:  # noqa: BLE001
                last_err = e
                continue
    raise ValueError(f"LLM 未返回可用 JSON: {last_err}")


def _message_text(message: dict[str, Any]) -> str:
    """优先最终 content；若空则回退 reasoning_content（思考模式）。"""
    content = (message.get("content") or "").strip()
    if content:
        return content
    reasoning = (message.get("reasoning_content") or "").strip()
    return reasoning


def chat_json(
    *,
    system: str,
    user: str,
    model: str | None = None,
    temperature: float = 0.2,
    timeout: float = 180.0,
    reasoning_effort: str | None = None,
) -> dict[str, Any]:
    cfg = llm_config()
    if not cfg["ready"]:
        raise RuntimeError(
            "未配置 LLM Key：DeepSeek 请设 LLM_API_KEY_DS（或 DEEPSEEK_API_KEY）；"
            "百炼请设 DASHSCOPE_API_KEY / LLM_API_KEY_QWen"
        )

    payload: dict[str, Any] = {
        "model": model or cfg["model"],
        "temperature": temperature,
        "messages": [
            {"role": "system", "content": system},
            {
                "role": "user",
                "content": user
                + "\n\n请只输出一个 JSON 对象，不要 Markdown 解释。",
            },
        ],
    }
    base = cfg["base_url"]
    # DeepSeek：默认最强思考；设 LLM_THINKING=disabled 可关。JSON 任务仍从 content 取最终答案。
    thinking_env = (os.environ.get("LLM_THINKING") or "").strip().lower()
    effort = (
        reasoning_effort or os.environ.get("LLM_REASONING_EFFORT") or ""
    ).strip().lower()
    if _is_deepseek(base):
        if thinking_env in ("disabled", "0", "false", "off", "none"):
            payload["thinking"] = {"type": "disabled"}
        else:
            # 最强档：开启思考；effort 默认 max（可被 env 覆盖）
            payload["thinking"] = {"type": "enabled"}
            payload["reasoning_effort"] = effort if effort in (
                "low",
                "high",
                "max",
            ) else "max"
    elif _is_dashscope(base):
        payload["enable_thinking"] = False

    # DeepSeek OpenAI 兼容：base 可为 https://api.deepseek.com 或 .../v1
    if base.endswith("/v1"):
        url = f"{base}/chat/completions"
    else:
        url = f"{base}/chat/completions"
    headers = {
        "Authorization": f"Bearer {cfg['api_key']}",
        "Content-Type": "application/json",
    }
    with httpx.Client(timeout=timeout, trust_env=False) as client:
        resp = client.post(url, headers=headers, json=payload)
        if resp.status_code >= 400:
            # 去掉厂商扩展字段再试一次（兼容旧代理）
            payload.pop("enable_thinking", None)
            payload.pop("thinking", None)
            payload.pop("reasoning_effort", None)
            resp = client.post(url, headers=headers, json=payload)
        resp.raise_for_status()
        body = resp.json()

    message = ((body.get("choices") or [{}])[0].get("message") or {})
    content = _message_text(message)
    return _extract_json(content)
