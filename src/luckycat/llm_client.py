"""OpenAI-compatible LLM client（默认 DeepSeek 官方 API · deepseek-v4-pro）。"""

from __future__ import annotations

import json
import os
import random
import re
import threading
import time
from collections.abc import Callable, Iterator
from typing import Any

import httpx

from . import paths, tenant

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
    out: dict[str, Any] = {
        "api_key": key,
        "base_url": base,
        "model": model,
        "ready": bool(key),
        "provider": provider,
    }
    if key and _guest_blocked(charge=False):
        out.update(api_key="", ready=False, blocked="guest_quota")
    return out


def _guest_blocked(*, charge: bool) -> bool:
    """游客用的是站长的 Key，有次数上限。charge=True 时记一次调用。"""
    # 严格模式下没有用户上下文会在这里报错，而不是当成站长放行
    guest_id = tenant.current_id()
    if not tenant.is_guest(guest_id):
        return False
    from . import guests

    return not (guests.llm_charge(guest_id) if charge else guests.llm_allowed(guest_id))


def _call_config(missing: str = "未配置 LLM Key") -> dict[str, Any]:
    """真正要发请求时用：没 Key 报错；游客在这里扣一次额度，扣不到也报错。"""
    cfg = llm_config()
    if cfg["ready"] and _guest_blocked(charge=True):
        cfg = {**cfg, "api_key": "", "ready": False, "blocked": "guest_quota"}
    if not cfg["ready"]:
        if cfg.get("blocked") == "guest_quota":
            from .guests import QUOTA_MESSAGE

            raise RuntimeError(QUOTA_MESSAGE)
        raise RuntimeError(missing)
    return cfg


def llm_ready() -> bool:
    return llm_config()["ready"]


def not_ready_message(default: str = "未配置模型密钥") -> str:
    """模型不可用时给人看的原因：游客额度用完和没配 Key 是两回事。"""
    if llm_config().get("blocked") == "guest_quota":
        from .guests import QUOTA_MESSAGE

        return QUOTA_MESSAGE
    return default


class LlmCancelled(Exception):
    """调用方取消了正在进行或排队中的模型调用。"""


class LlmTimeout(Exception):
    """超过该角色的总时限（含排队）。"""


_sem_lock = threading.Lock()
_sem: threading.BoundedSemaphore | None = None
_sem_size = -1
_usage_lock = threading.Lock()
_include_usage = True


def _concurrency() -> int:
    raw = (os.environ.get("LLM_MAX_CONCURRENCY") or "16").strip()
    try:
        return max(1, int(raw))
    except ValueError:
        return 16


def _semaphore() -> threading.BoundedSemaphore:
    global _sem, _sem_size
    n = _concurrency()
    with _sem_lock:
        if _sem is None or _sem_size != n:
            _sem = threading.BoundedSemaphore(n)
            _sem_size = n
        return _sem


def _acquire_llm(
    should_cancel: Callable[[], bool] | None,
    deadline: float,
) -> threading.BoundedSemaphore:
    sem = _semaphore()
    while True:
        if should_cancel and should_cancel():
            raise LlmCancelled("用户取消")
        if time.monotonic() >= deadline:
            raise LlmTimeout("LLM 等待超时")
        if sem.acquire(timeout=0.5):
            return sem


def _retry_sleep(attempt: int, headers: dict[str, str] | None = None) -> None:
    retry_after = 0.0
    if headers:
        raw = headers.get("Retry-After") or headers.get("retry-after") or ""
        try:
            retry_after = min(20.0, float(raw))
        except ValueError:
            retry_after = 0.0
    base = 2.0 if attempt <= 1 else 6.0
    time.sleep(max(base, retry_after) + random.random())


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
    thinking: bool | None = None,
    json_mode: bool = True,
) -> tuple[dict[str, Any], dict[str, str], str]:
    cfg = _call_config(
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
                + (
                    "\n\n请只输出一个 JSON 对象，不要 Markdown 解释。"
                    if json_mode
                    else ""
                ),
            },
        ],
    }
    base = cfg["base_url"]
    thinking_env = (os.environ.get("LLM_THINKING") or "").strip().lower()
    effort = (
        reasoning_effort or os.environ.get("LLM_REASONING_EFFORT") or ""
    ).strip().lower()
    if _is_deepseek(base):
        disabled = thinking is False or (
            thinking is None and thinking_env in ("disabled", "0", "false", "off", "none")
        )
        if disabled:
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


def _strip_thinking(payload: dict[str, Any]) -> None:
    payload.pop("enable_thinking", None)
    payload.pop("thinking", None)
    payload.pop("reasoning_effort", None)


def chat_json(
    *,
    system: str,
    user: str,
    model: str | None = None,
    temperature: float = 0.2,
    timeout: float = 180.0,
    reasoning_effort: str | None = None,
    thinking: bool | None = None,
) -> dict[str, Any]:
    payload, headers, url = _build_chat_payload(
        system=system,
        user=user,
        model=model,
        temperature=temperature,
        stream=False,
        reasoning_effort=reasoning_effort,
        thinking=thinking,
    )
    deadline = time.monotonic() + timeout
    degraded = False
    attempt = 0
    while True:
        attempt += 1
        sem = _acquire_llm(None, deadline)
        try:
            with httpx.Client(timeout=min(60.0, timeout), trust_env=False) as client:
                resp = client.post(url, headers=headers, json=payload)
        except LlmCancelled:
            raise
        except LlmTimeout:
            raise
        except Exception:
            sem.release()
            if attempt > 3:
                raise
            _retry_sleep(attempt)
            continue
        code = resp.status_code
        if code == 400 and not degraded:
            sem.release()
            degraded = True
            _strip_thinking(payload)
            continue
        if code in (401, 403):
            sem.release()
            resp.raise_for_status()
        if code == 429 or code >= 500:
            sem.release()
            if attempt > 3:
                resp.raise_for_status()
            _retry_sleep(attempt, dict(resp.headers))
            continue
        sem.release()
        resp.raise_for_status()
        body = resp.json()
        message = ((body.get("choices") or [{}])[0].get("message") or {})
        return _extract_json(_message_text(message))


def chat_with_tools(
    *,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]],
    model: str | None = None,
    temperature: float = 0.0,
    timeout: float = 25.0,
    thinking: bool | None = False,
) -> dict[str, Any]:
    """最外层助手的一轮补全。返回 content 和 tool_calls，不强制 JSON。"""
    cfg = _call_config()
    payload: dict[str, Any] = {
        "model": model or cfg["model"],
        "temperature": temperature,
        "stream": False,
        "messages": messages,
        "tools": tools,
    }
    base = cfg["base_url"]
    if _is_deepseek(base):
        payload["thinking"] = {"type": "enabled" if thinking else "disabled"}
    elif _is_dashscope(base):
        payload["enable_thinking"] = False
    url = f"{base}/chat/completions"
    headers = {
        "Authorization": f"Bearer {cfg['api_key']}",
        "Content-Type": "application/json",
    }
    with httpx.Client(timeout=timeout, trust_env=False) as client:
        resp = client.post(url, headers=headers, json=payload)
        if resp.status_code == 400:
            payload.pop("thinking", None)
            payload.pop("enable_thinking", None)
            resp = client.post(url, headers=headers, json=payload)
        resp.raise_for_status()
        body = resp.json()
    message = ((body.get("choices") or [{}])[0].get("message") or {})
    return {
        "content": message.get("content") or "",
        "tool_calls": message.get("tool_calls") or [],
    }


def chat_text(
    *,
    system: str,
    user: str,
    model: str | None = None,
    temperature: float = 0.4,
    timeout: float = 60.0,
) -> str:
    """轻量纯文本回复（闲聊/身份）；不要求 JSON，不启分析图。"""
    cfg = _call_config()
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
    cfg = _call_config("未配置 LLM Key：DeepSeek 请设 LLM_API_KEY_DS（或 DEEPSEEK_API_KEY）")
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


def _usage_enabled() -> bool:
    with _usage_lock:
        return _include_usage


def _disable_usage() -> None:
    global _include_usage
    with _usage_lock:
        _include_usage = False


def chat_stream(
    *,
    system: str,
    user: str,
    model: str | None = None,
    temperature: float = 0.2,
    timeout: float = 300.0,
    reasoning_effort: str | None = None,
    thinking: bool | None = None,
    should_cancel: Callable[[], bool] | None = None,
    json_mode: bool = True,
) -> Iterator[dict[str, Any]]:
    """流式产出事件：reasoning_delta / content_delta / restart / done / error。

    取消和总时限以异常抛出（LlmCancelled / LlmTimeout），方便调用方中断整条流水线。
    其余失败仍产出 error 事件，保持原有调用方的行为。
    done 额外带 usage、degraded、attempts。不回传密钥。
    """
    global _include_usage
    payload, headers, url = _build_chat_payload(
        system=system,
        user=user,
        model=model,
        temperature=temperature,
        stream=True,
        reasoning_effort=reasoning_effort,
        thinking=thinking,
        json_mode=json_mode,
    )
    if _usage_enabled():
        payload["stream_options"] = {"include_usage": True}
    deadline = time.monotonic() + timeout
    degraded = False
    attempt = 0
    saw_delta = False
    reasoning_parts: list[str] = []
    content_parts: list[str] = []
    usage: dict[str, Any] = {}
    client_timeout = httpx.Timeout(60.0, connect=20.0)

    def _done(raw: str) -> dict[str, Any]:
        event: dict[str, Any] = {
            "type": "done",
            "raw": raw,
            "usage": usage,
            "degraded": degraded,
            "attempts": attempt,
        }
        if json_mode:
            try:
                event["json"] = _extract_json(raw)
            except Exception as e:  # noqa: BLE001
                event["error"] = str(e)
        return event

    try:
        while True:
            attempt += 1
            sem = _acquire_llm(should_cancel, deadline)
            sleep_headers: dict[str, str] | None = None
            retry_same = False
            try:
                with httpx.Client(timeout=client_timeout, trust_env=False) as client:
                    with client.stream("POST", url, headers=headers, json=payload) as resp:
                        code = resp.status_code
                        if code == 400 and payload.get("stream_options") is not None:
                            _disable_usage()
                            payload.pop("stream_options", None)
                            retry_same = True
                        elif code == 400 and not degraded and (
                            payload.get("thinking") is not None or payload.get("reasoning_effort") is not None
                        ):
                            degraded = True
                            _strip_thinking(payload)
                            retry_same = True
                        elif code in (401, 403):
                            resp.raise_for_status()
                        elif code == 429 or code >= 500:
                            if attempt > 3:
                                resp.raise_for_status()
                            sleep_headers = dict(resp.headers)
                        elif code >= 400:
                            payload["stream"] = False
                            _strip_thinking(payload)
                            payload.pop("stream_options", None)
                            degraded = True
                            r2 = client.post(url, headers=headers, json=payload)
                            r2.raise_for_status()
                            message = ((r2.json().get("choices") or [{}])[0].get("message") or {})
                            text = _message_text(message)
                            if text:
                                yield {"type": "content_delta", "text": text}
                            yield _done(text)
                            return
                        else:
                            resp.raise_for_status()
                            for line in resp.iter_lines():
                                if should_cancel and should_cancel():
                                    raise LlmCancelled("用户取消")
                                if time.monotonic() >= deadline:
                                    raise LlmTimeout("LLM 超时")
                                if not line or not line.startswith("data:"):
                                    continue
                                data = line[5:].strip()
                                if data == "[DONE]":
                                    break
                                try:
                                    chunk = json.loads(data)
                                except Exception:  # noqa: BLE001
                                    continue
                                if chunk.get("usage"):
                                    usage = chunk["usage"]
                                delta = ((chunk.get("choices") or [{}])[0].get("delta") or {})
                                r = delta.get("reasoning_content") or ""
                                c = delta.get("content") or ""
                                if r or c:
                                    saw_delta = True
                                if r:
                                    reasoning_parts.append(r)
                                    yield {"type": "reasoning_delta", "text": r}
                                if c:
                                    content_parts.append(c)
                                    yield {"type": "content_delta", "text": c}
                            raw = "".join(content_parts).strip() or "".join(reasoning_parts).strip()
                            yield _done(raw)
                            return
            except (LlmCancelled, LlmTimeout):
                raise
            except Exception:
                if attempt > 3:
                    raise
                sleep_headers = {}
                if saw_delta:
                    reasoning_parts = []
                    content_parts = []
                    saw_delta = False
                    yield {"type": "restart"}
            finally:
                sem.release()
            if retry_same:
                continue
            if sleep_headers is not None:
                _retry_sleep(attempt, sleep_headers)
                continue
    except (LlmCancelled, LlmTimeout):
        raise
    except Exception as e:  # noqa: BLE001
        yield {"type": "error", "error": str(e)}
