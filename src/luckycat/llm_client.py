"""OpenAI-compatible LLM client（默认 DeepSeek 官方 API · deepseek-v4-pro）。"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Iterator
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
            or os.environ.get("LLM_API_KEY_DS")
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
    content = (message.get("content") or "").strip()
    if content:
        return content
    return (message.get("reasoning_content") or "").strip()


def _build_chat_payload(
    *,
    system: str,
    user: str,
    model: str | None,
    temperature: float,
    stream: bool,
    reasoning_effort: str | None = None,
) -> tuple[dict[str, Any], dict[str, str], str]:
    cfg = llm_config()
    if not cfg["ready"]:
        raise RuntimeError(
            "未配置 LLM Key：DeepSeek 请设 LLM_API_KEY_DS（或 DEEPSEEK_API_KEY）；"
            "百炼请设 DASHSCOPE_API_KEY / LLM_API_KEY_QWen"
        )
    payload: dict[str, Any] = {
        "model": model or cfg["model"],
        "temperature": temperature,
        "stream": stream,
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
    thinking_env = (os.environ.get("LLM_THINKING") or "").strip().lower()
    effort = (
        reasoning_effort or os.environ.get("LLM_REASONING_EFFORT") or ""
    ).strip().lower()
    if _is_deepseek(base):
        if thinking_env in ("disabled", "0", "false", "off", "none"):
            payload["thinking"] = {"type": "disabled"}
        else:
            payload["thinking"] = {"type": "enabled"}
            payload["reasoning_effort"] = (
                effort if effort in ("low", "high", "max") else "max"
            )
    elif _is_dashscope(base):
        payload["enable_thinking"] = False

    url = f"{base}/chat/completions"
    headers = {
        "Authorization": f"Bearer {cfg['api_key']}",
        "Content-Type": "application/json",
    }
    return payload, headers, url


def chat_json(
    *,
    system: str,
    user: str,
    model: str | None = None,
    temperature: float = 0.2,
    timeout: float = 180.0,
    reasoning_effort: str | None = None,
) -> dict[str, Any]:
    payload, headers, url = _build_chat_payload(
        system=system,
        user=user,
        model=model,
        temperature=temperature,
        stream=False,
        reasoning_effort=reasoning_effort,
    )
    with httpx.Client(timeout=timeout, trust_env=False) as client:
        resp = client.post(url, headers=headers, json=payload)
        if resp.status_code >= 400:
            payload.pop("enable_thinking", None)
            payload.pop("thinking", None)
            payload.pop("reasoning_effort", None)
            resp = client.post(url, headers=headers, json=payload)
        resp.raise_for_status()
        body = resp.json()
    message = ((body.get("choices") or [{}])[0].get("message") or {})
    return _extract_json(_message_text(message))


def chat_text(
    *,
    system: str,
    user: str,
    model: str | None = None,
    temperature: float = 0.4,
    timeout: float = 60.0,
) -> str:
    """轻量纯文本回复（闲聊/身份）；不要求 JSON，不启分析图。"""
    cfg = llm_config()
    if not cfg["ready"]:
        raise RuntimeError("未配置 LLM Key")
    payload: dict[str, Any] = {
        "model": model or cfg["model"],
        "temperature": temperature,
        "stream": False,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
    }
    base = cfg["base_url"]
    if _is_deepseek(base):
        payload["thinking"] = {"type": "disabled"}
    elif _is_dashscope(base):
        payload["enable_thinking"] = False
    url = f"{base}/chat/completions"
    headers = {
        "Authorization": f"Bearer {cfg['api_key']}",
        "Content-Type": "application/json",
    }
    with httpx.Client(timeout=timeout, trust_env=False) as client:
        resp = client.post(url, headers=headers, json=payload)
        if resp.status_code >= 400:
            payload.pop("thinking", None)
            payload.pop("enable_thinking", None)
            resp = client.post(url, headers=headers, json=payload)
        resp.raise_for_status()
        body = resp.json()
    message = ((body.get("choices") or [{}])[0].get("message") or {})
    text = _message_text(message)
    if not text:
        raise RuntimeError("模型未返回内容")
    return text.strip()


def vision_model() -> str:
    """识图模型：DeepSeek 官方 vision 走 deepseek-flash（不改默认文本强模型）。"""
    return (
        os.environ.get("LLM_MODEL_VISION")
        or os.environ.get("LLM_MODEL_FAST")
        or "deepseek-flash"
    ).strip() or "deepseek-flash"


def chat_vision(
    *,
    prompt: str,
    images: list[dict[str, str]],
    model: str | None = None,
    temperature: float = 0.2,
    timeout: float = 180.0,
) -> str:
    """多模态识图：images 为 [{data_url, name?}]，返回纯文本（不含密钥）。"""
    cfg = llm_config()
    if not cfg["ready"]:
        raise RuntimeError(
            "未配置 LLM Key：DeepSeek 请设 LLM_API_KEY_DS（或 DEEPSEEK_API_KEY）"
        )
    if not images:
        raise ValueError("缺少图片")
    content: list[dict[str, Any]] = [
        {
            "type": "text",
            "text": (prompt or "请识别图片中的关键信息并条理输出。").strip(),
        }
    ]
    for img in images:
        url = (img.get("data_url") or img.get("url") or "").strip()
        if not url.startswith("data:image/"):
            raise ValueError("仅支持 data:image/*;base64,... 图片")
        content.append(
            {
                "type": "image_url",
                "image_url": {"url": url, "detail": "high"},
            }
        )
    payload: dict[str, Any] = {
        "model": model or vision_model(),
        "temperature": temperature,
        "stream": False,
        "messages": [
            {
                "role": "system",
                "content": (
                    "你是 A 股研究助手的识图模块。识别截图/图表中的标的代码、名称、价格、"
                    "仓位、信号或关键文字；不确定处标明；不要编造数字；不要输出密钥。"
                ),
            },
            {"role": "user", "content": content},
        ],
    }
    # 识图请求不强制 thinking，避免部分兼容层拒收
    url = f"{cfg['base_url']}/chat/completions"
    headers = {
        "Authorization": f"Bearer {cfg['api_key']}",
        "Content-Type": "application/json",
    }
    with httpx.Client(timeout=timeout, trust_env=False) as client:
        resp = client.post(url, headers=headers, json=payload)
        if resp.status_code >= 400:
            # 兼容：去掉 detail 再试
            for part in content:
                if part.get("type") == "image_url":
                    part["image_url"].pop("detail", None)
            resp = client.post(url, headers=headers, json=payload)
        resp.raise_for_status()
        body = resp.json()
    message = ((body.get("choices") or [{}])[0].get("message") or {})
    text = _message_text(message)
    if not text:
        raise RuntimeError("识图模型未返回内容")
    return text


def chat_stream(
    *,
    system: str,
    user: str,
    model: str | None = None,
    temperature: float = 0.2,
    timeout: float = 300.0,
) -> Iterator[dict[str, Any]]:
    """流式产出事件：reasoning_delta / content_delta / done{json|raw} / error。

    不回传密钥；reasoning 仅含模型思考文本。
    """
    payload, headers, url = _build_chat_payload(
        system=system, user=user, model=model, temperature=temperature, stream=True
    )
    reasoning_parts: list[str] = []
    content_parts: list[str] = []
    try:
        with httpx.Client(timeout=timeout, trust_env=False) as client:
            with client.stream("POST", url, headers=headers, json=payload) as resp:
                if resp.status_code >= 400:
                    # 非流式回退
                    payload["stream"] = False
                    payload.pop("thinking", None)
                    payload.pop("reasoning_effort", None)
                    payload.pop("enable_thinking", None)
                    r2 = client.post(url, headers=headers, json=payload)
                    r2.raise_for_status()
                    message = ((r2.json().get("choices") or [{}])[0].get("message") or {})
                    text = _message_text(message)
                    yield {"type": "content_delta", "text": text}
                    try:
                        yield {"type": "done", "json": _extract_json(text), "raw": text}
                    except Exception as e:  # noqa: BLE001
                        yield {"type": "done", "raw": text, "error": str(e)}
                    return
                resp.raise_for_status()
                for line in resp.iter_lines():
                    if not line:
                        continue
                    if line.startswith("data:"):
                        data = line[5:].strip()
                    else:
                        continue
                    if data == "[DONE]":
                        break
                    try:
                        chunk = json.loads(data)
                    except Exception:  # noqa: BLE001
                        continue
                    delta = ((chunk.get("choices") or [{}])[0].get("delta") or {})
                    r = delta.get("reasoning_content") or ""
                    c = delta.get("content") or ""
                    if r:
                        reasoning_parts.append(r)
                        yield {"type": "reasoning_delta", "text": r}
                    if c:
                        content_parts.append(c)
                        yield {"type": "content_delta", "text": c}
        raw = "".join(content_parts).strip() or "".join(reasoning_parts).strip()
        try:
            yield {"type": "done", "json": _extract_json(raw), "raw": raw}
        except Exception as e:  # noqa: BLE001
            yield {"type": "done", "raw": raw, "error": str(e)}
    except Exception as e:  # noqa: BLE001
        yield {"type": "error", "error": str(e)}
