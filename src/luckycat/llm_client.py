"""OpenAI-compatible LLM client（默认通义千问 Qwen-Flash / 百炼）。"""

from __future__ import annotations

import json
import os
import re
from typing import Any

import httpx

from . import paths

# 首期默认：阿里云百炼 OpenAI 兼容接口 + qwen-flash
DEFAULT_BASE = "https://dashscope.aliyuncs.com/compatible-mode/v1"
DEFAULT_MODEL = "qwen-flash"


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


def llm_config() -> dict[str, Any]:
    # 用户 Cursor Secret 约定名：LLM_API_KEY_QWen（大小写变体一并兼容）
    key = (
        os.environ.get("LLM_API_KEY_QWen")
        or os.environ.get("LLM_API_KEY_QWEN")
        or os.environ.get("LLM_API_KEY_Qwen")
        or os.environ.get("LLM_API_KEY")
        or os.environ.get("DASHSCOPE_API_KEY")
        or os.environ.get("DEEPSEEK_API_KEY")
        or ""
    ).strip()
    return {
        "api_key": key,
        "base_url": (os.environ.get("LLM_BASE_URL") or DEFAULT_BASE).rstrip("/"),
        "model": (
            os.environ.get("LLM_MODEL")
            or os.environ.get("LLM_MODEL_FAST")
            or os.environ.get("LLM_MODEL_STRONG")
            or DEFAULT_MODEL
        ),
        "ready": bool(key),
        "provider": "dashscope"
        if "dashscope" in (os.environ.get("LLM_BASE_URL") or DEFAULT_BASE)
        else "openai-compatible",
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


def chat_json(
    *,
    system: str,
    user: str,
    model: str | None = None,
    temperature: float = 0.2,
    timeout: float = 90.0,
) -> dict[str, Any]:
    cfg = llm_config()
    if not cfg["ready"]:
        raise RuntimeError("LLM_API_KEY_QWen / LLM_API_KEY / DASHSCOPE_API_KEY 未配置")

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
    # 控成本：关闭思考链（百炼 / DeepSeek 字段不同，失败则去掉重试）
    base = cfg["base_url"]
    if "dashscope" in base:
        payload["enable_thinking"] = False
    elif "deepseek" in base:
        payload["thinking"] = {"type": "disabled"}

    url = f"{base}/chat/completions"
    headers = {
        "Authorization": f"Bearer {cfg['api_key']}",
        "Content-Type": "application/json",
    }
    # ECS 可能有全局 SOCKS/HTTP 代理环境变量，直连百炼时关掉
    with httpx.Client(timeout=timeout, trust_env=False) as client:
        resp = client.post(url, headers=headers, json=payload)
        if resp.status_code >= 400:
            # 去掉厂商扩展字段再试一次
            payload.pop("enable_thinking", None)
            payload.pop("thinking", None)
            resp = client.post(url, headers=headers, json=payload)
        resp.raise_for_status()
        body = resp.json()

    content = (
        ((body.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
    )
    return _extract_json(content)
