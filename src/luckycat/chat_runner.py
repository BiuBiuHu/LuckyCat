"""主对话研究壳：自然语言 → 意图路由 → 复用流水线 → 报告产物。"""

from __future__ import annotations

import json
import re
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from . import nodes, paths
from .board_view import pipeline_summary
from .schema import DISCLAIMER

TZ = timezone(timedelta(hours=8))
StepCb = Callable[[dict[str, Any]], None]


def _now() -> datetime:
    return datetime.now(TZ)


def _ts() -> str:
    return _now().strftime("%Y-%m-%dT%H:%M:%S%z")


def _conv_dir(conversation_id: str) -> Path:
    d = paths.INTERNAL / "conversations" / paths.safe_segment(conversation_id)
    d.mkdir(parents=True, exist_ok=True)
    return d


def _emit(cb: StepCb | None, **payload: Any) -> None:
    if cb:
        cb({"ts": _ts(), **payload})


def _extract_codes(text: str) -> list[str]:
    codes = re.findall(r"\b(\d{6})\b", text or "")
    out: list[str] = []
    for c in codes:
        suf = ".SH" if c.startswith(("5", "6", "9")) else ".SZ"
        out.append(f"{c}{suf}")
    return list(dict.fromkeys(out))


def _write_json(path: Path, obj: Any) -> None:
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


def _file_entry(path: Path, *, title: str, kind: str) -> dict[str, Any]:
    st = path.stat()
    return {
        "name": path.name,
        "title": title,
        "kind": kind,
        "size": st.st_size,
        "mtime": datetime.fromtimestamp(st.st_mtime, TZ).strftime("%Y-%m-%d %H:%M:%S"),
        "path": str(path.relative_to(paths.REPO_ROOT)),
    }


# 会话目录里的流水账，不是给用户看的分析产物。
_PROCESS_FILE_NAMES = {"meta.json", "messages.ndjson", "latest_summary.json"}
_ARTIFACT_SUFFIXES = {".md", ".png", ".jpg", ".jpeg", ".gif", ".webp"}


def list_conversation_files(conversation_id: str) -> list[dict[str, Any]]:
    d = paths.INTERNAL / "conversations" / paths.safe_segment(conversation_id)
    if not d.is_dir():
        return []
    meta_path = d / "meta.json"
    titles: dict[str, str] = {}
    file_meta: dict[str, Any] = {}
    if meta_path.exists():
        try:
            raw_meta = json.loads(meta_path.read_text(encoding="utf-8")) or {}
            titles = raw_meta.get("file_titles") or {}
            file_meta = raw_meta.get("file_meta") or {}
        except Exception:  # noqa: BLE001
            titles = {}
            file_meta = {}
    files: list[dict[str, Any]] = []
    for p in sorted(d.iterdir(), key=lambda x: x.stat().st_mtime, reverse=True):
        if not p.is_file() or p.name in _PROCESS_FILE_NAMES:
            continue
        suf = p.suffix.lower()
        if suf not in _ARTIFACT_SUFFIXES:
            continue
        if suf == ".md":
            kind = "md"
        else:
            kind = "image"
        entry = _file_entry(p, title=titles.get(p.name) or p.name, kind=kind)
        extra = file_meta.get(p.name) if isinstance(file_meta, dict) else None
        if isinstance(extra, dict):
            for key in ("source", "mime", "original_name", "bytes"):
                if key in extra and extra[key] is not None:
                    entry[key] = extra[key]
        files.append(entry)
    return files


def read_conversation_file(conversation_id: str, name: str) -> tuple[str, str]:
    if "/" in name or "\\" in name or name.startswith("."):
        raise FileNotFoundError(name)
    path = paths.INTERNAL / "conversations" / paths.safe_segment(conversation_id) / name
    if not path.is_file():
        raise FileNotFoundError(name)
    media = "text/markdown; charset=utf-8" if path.suffix == ".md" else "application/json; charset=utf-8"
    if path.suffix not in (".md", ".json", ".txt"):
        media = "application/octet-stream"
    return path.read_text(encoding="utf-8"), media


def read_conversation_bytes(conversation_id: str, name: str) -> tuple[bytes, str]:
    if "/" in name or "\\" in name or name.startswith("."):
        raise FileNotFoundError(name)
    path = paths.INTERNAL / "conversations" / paths.safe_segment(conversation_id) / name
    if not path.is_file():
        raise FileNotFoundError(name)
    suf = path.suffix.lower()
    media = {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".gif": "image/gif",
        ".webp": "image/webp",
        ".md": "text/markdown; charset=utf-8",
        ".json": "application/json; charset=utf-8",
        ".txt": "text/plain; charset=utf-8",
        ".ndjson": "text/plain; charset=utf-8",
    }.get(suf, "application/octet-stream")
    return path.read_bytes(), media


def _conversation_title(conversation_id: str, meta: dict[str, Any], files: list[dict[str, Any]]) -> str:
    if meta.get("title"):
        return str(meta["title"])[:60]
    titles = meta.get("file_titles") or {}
    for f in files:
        if f.get("kind") == "md":
            t = titles.get(f["name"]) or f.get("title")
            if t:
                return str(t)[:60]
    for f in files:
        t = titles.get(f.get("name") or "") or f.get("title")
        if t and t != f.get("name"):
            return str(t)[:60]
    msgs_path = paths.INTERNAL / "conversations" / paths.safe_segment(conversation_id) / "messages.ndjson"
    if msgs_path.is_file():
        try:
            for line in msgs_path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                row = json.loads(line)
                if row.get("role") == "user" and row.get("content"):
                    return str(row["content"]).strip().replace("\n", " ")[:48]
        except Exception:  # noqa: BLE001
            pass
    return f"会话 {conversation_id[:8]}"


def delete_conversation(conversation_id: str) -> dict[str, Any]:
    """删除会话目录与 DB 行（消息级联）；不删独立 run 产物目录。"""
    import shutil

    cid = (conversation_id or "").strip()
    if not cid or "/" in cid or ".." in cid:
        raise ValueError("无效会话 id")

    from .db.safe import db_write

    def _db(session):  # noqa: ANN001
        from .db.models import Conversation

        row = session.get(Conversation, cid)
        if row is not None:
            session.delete(row)

    db_write(_db)

    cdir = paths.INTERNAL / "conversations" / paths.safe_segment(cid)
    removed_dir = False
    if cdir.is_dir():
        shutil.rmtree(cdir, ignore_errors=True)
        removed_dir = not cdir.exists()
    return {"conversation_id": cid, "removed": True, "removed_dir": removed_dir}


def list_conversations_tree(*, limit: int = 40) -> list[dict[str, Any]]:
    """按会话列出分析产物，供右侧文件树。运行步骤和消息流水不放进来。"""
    root = paths.INTERNAL / "conversations"
    if not root.is_dir():
        return []
    dirs = [p for p in root.iterdir() if p.is_dir() and not p.name.startswith(".")]
    dirs.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    out: list[dict[str, Any]] = []
    for d in dirs[: max(1, min(limit, 100))]:
        cid = d.name
        meta: dict[str, Any] = {}
        meta_path = d / "meta.json"
        if meta_path.exists():
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8")) or {}
            except Exception:  # noqa: BLE001
                meta = {}
        files = list_conversation_files(cid)
        updated = meta.get("updated_at")
        if not updated:
            updated = datetime.fromtimestamp(d.stat().st_mtime, TZ).strftime("%Y-%m-%d %H:%M:%S")
        out.append(
            {
                "conversation_id": cid,
                "title": _conversation_title(cid, meta, files),
                "updated_at": updated,
                "latest_run_id": meta.get("latest_run_id"),
                "project_id": meta.get("project_id") or None,
                "files": files,
                "runs": [],
            }
        )
    return out


def _portfolio_report_md(summary: dict[str, Any], *, query: str, elapsed_s: float) -> str:
    board = summary.get("board") or {}
    gate = summary.get("gate") or "数据不足"
    note = summary.get("gate_note") or ""
    actions = summary.get("actions") or {}
    lines = [
        f"# 持仓复盘报告",
        "",
        f"> {DISCLAIMER}",
        "",
        f"- 提问：{query}",
        f"- 模式：{summary.get('mode')}",
        f"- 流动性门控：**{gate}**（{note}）",
        f"- 耗时：{elapsed_s:.1f}s",
        f"- 生成：{_ts()}",
        "",
        "## 动作一览",
        "",
    ]
    if actions:
        for k, v in actions.items():
            lines.append(f"- {k} → **{v}**")
    else:
        lines.append("- （无信号）")
    lines.extend(["", "## 分区看板", ""])
    for section, key in (
        ("建议卖出 / 减仓", "sell"),
        ("建议加仓", "add"),
        ("持有 / 观察", "hold"),
    ):
        rows = board.get(key) or []
        lines.append(f"### {section}")
        lines.append("")
        if not rows:
            lines.append("- （无）")
        for r in rows:
            if isinstance(r, dict):
                lines.append(
                    f"- {r.get('name') or r.get('code')} `{r.get('code')}` · {r.get('action') or '—'} · 置信 {r.get('confidence') or '—'} · {r.get('reason') or ''}"
                )
            else:
                lines.append(f"- {r}")
        lines.append("")
    changes = board.get("changes") or []
    if changes:
        lines.extend(["## 相对昨变动", ""])
        for ch in changes:
            lines.append(f"- {ch}")
        lines.append("")
    errs = summary.get("errors") or []
    if errs:
        lines.extend(["## 错误", ""])
        for e in errs:
            lines.append(f"- {e}")
    return "\n".join(lines).rstrip() + "\n"


def _symbol_report_md(
    *,
    query: str,
    code: str,
    card: dict[str, Any] | None,
    summary: dict[str, Any],
    elapsed_s: float,
) -> str:
    card = card or {}
    gate = summary.get("gate") or card.get("liquidity_gate") or "数据不足"
    lines = [
        f"# 深析：{card.get('name') or code}（{code}）",
        "",
        f"> {DISCLAIMER}",
        "",
        f"- 提问：{query}",
        f"- 动作：**{card.get('action') or '—'}** · 置信 **{card.get('confidence') or '—'}**",
        f"- 流动性门控：**{gate}**（{summary.get('gate_note') or ''}）",
        f"- 耗时：{elapsed_s:.1f}s",
        f"- 生成：{_ts()}",
        "",
        "## 规则摘要",
        "",
        f"- 入场：{', '.join(card.get('entry_rules') or ['—'])}",
        f"- 出场：{', '.join(card.get('exit_rules') or ['—'])}",
        f"- 加仓：{', '.join(card.get('add_rules') or ['—'])}",
        f"- 失效：{', '.join(card.get('invalid_if') or ['—'])}",
        "",
        "## 证据",
        "",
    ]
    evidence = nodes.readable_evidence(card.get("evidence"))
    if evidence:
        for ev in evidence:
            lines.append(f"- [{ev.get('type') or 'FACT'}] {ev.get('text')} （{ev.get('source') or '—'}）")
    else:
        lines.append("- （无）")
    audit = (summary.get("audits") or {}).get(code) or {}
    if audit:
        lines.extend(
            [
                "",
                "## 审计",
                "",
                f"- 裁决：{audit.get('verdict')}",
                f"- 问题：{', '.join(audit.get('issues') or []) or '无'}",
            ]
        )
    return "\n".join(lines).rstrip() + "\n"


def _macro_report_md(*, query: str, gate: str, note: str, metrics: dict[str, Any], elapsed_s: float) -> str:
    lines = [
        "# 流动性 / 宏观门控说明",
        "",
        f"> {DISCLAIMER}",
        "",
        f"- 提问：{query}",
        f"- 门控：**{gate}**",
        f"- 说明：{note}",
        f"- 耗时：{elapsed_s:.1f}s",
        f"- 生成：{_ts()}",
        "",
        "## 指标",
        "",
    ]
    for k, v in (metrics or {}).items():
        lines.append(f"- `{k}`: {v}")
    lines.extend(
        [
            "",
            "## 语义",
            "",
            "- **红**：压制买入/加仓，不压制卖出/减仓",
            "- **黄**：边际偏紧，谨慎加仓",
            "- **绿**：近端未显示明显收紧",
            "- **数据不足**：不默认当作绿灯",
        ]
    )
    return "\n".join(lines).rstrip() + "\n"


def _assistant_blurb(summary: dict[str, Any], *, intent: str, code: str | None = None) -> str:
    gate = summary.get("gate") or "数据不足"
    note = summary.get("gate_note") or ""
    if intent == "macro_only":
        return f"流动性门控当前为「{gate}」。{note}"
    actions = summary.get("actions") or {}
    if intent == "deep_symbol" and code:
        card = (summary.get("signals") or {}).get(code) or {}
        return (
            f"{card.get('name') or code} 研究动作「{card.get('action') or '—'}」"
            f"（置信 {card.get('confidence') or '—'}）；门控「{gate}」。研究信号≠投资建议。"
        )
    sell = [k for k, v in actions.items() if v in ("卖出", "减仓")]
    add = [k for k, v in actions.items() if v in ("买入", "加仓")]
    parts = [f"门控「{gate}」"]
    if sell:
        parts.append("关注减仓/卖出：" + "、".join(sell[:4]))
    if add:
        parts.append("可观察加仓：" + "、".join(add[:4]))
    if not sell and not add:
        parts.append("本轮以持有/观察为主")
    parts.append("研究信号≠投资建议。")
    return "；".join(parts)


def _load_prev_signal(code: str) -> dict[str, Any] | None:
    try:
        from .board_view import load_signals, latest_as_of

        packed = load_signals(latest_as_of())
        card = (packed.get("signals") or {}).get(code)
        if card:
            return card
    except Exception:  # noqa: BLE001
        pass
    try:
        out_dir = paths.SIGNALS / code.replace(".", "_")
        if not out_dir.is_dir():
            return None
        files = sorted(out_dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
        if not files:
            return None
        return json.loads(files[0].read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None


_IMAGE_EXT = {
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/png": ".png",
    "image/gif": ".gif",
    "image/webp": ".webp",
}


def _normalize_chat_images(images: list[dict[str, Any]] | None) -> list[dict[str, str]]:
    """校验前端上传的 data_url 图片；最多 3 张，单张 data_url ≤ 6MB 字符。"""
    out: list[dict[str, str]] = []
    for raw in (images or [])[:3]:
        if not isinstance(raw, dict):
            continue
        data_url = str(raw.get("data_url") or raw.get("url") or "").strip()
        if not data_url.startswith("data:image/") or ";base64," not in data_url:
            raise ValueError("图片格式无效：需要 data:image/*;base64,...")
        header, _, _b64 = data_url.partition(",")
        mime = header[5:].split(";")[0].strip().lower()
        if mime not in _IMAGE_EXT:
            raise ValueError(f"不支持的图片类型：{mime}")
        if len(data_url) > 6_000_000:
            raise ValueError("单张图片过大（请压缩后重试）")
        name = str(raw.get("name") or f"upload{_IMAGE_EXT[mime]}")
        name = re.sub(r"[^\w.\-]+", "_", name)[:80] or f"upload{_IMAGE_EXT[mime]}"
        out.append({"data_url": data_url, "name": name, "mime": mime})
    return out


_MAX_IMAGE_BYTES = 12 * 1024 * 1024
_ALLOWED_IMAGE_SOURCES = {"web", "wechat"}


def _safe_image_basename(name: str | None, ext: str) -> str:
    base = re.sub(r"[^\w.\-]+", "_", (name or "").strip())[:80]
    if not base:
        return f"upload{ext}"
    if "." not in base:
        return f"{base}{ext}"
    return base


def save_conversation_image_bytes(
    conversation_id: str,
    data: bytes,
    *,
    mime: str,
    name: str | None = None,
    source: str = "web",
    index: int = 0,
    stamp: str | None = None,
) -> dict[str, Any]:
    """将图片字节写入会话产物目录，返回附件元数据（供消息 extra / 文件栏）。"""
    if not data:
        raise ValueError("空图片")
    if len(data) > _MAX_IMAGE_BYTES:
        raise ValueError("图片过大（>12MB）")
    mime_s = (mime or "image/jpeg").strip().lower()
    if mime_s not in _IMAGE_EXT:
        raise ValueError(f"不支持的图片类型：{mime_s}")
    src = (source or "web").strip().lower()
    if src not in _ALLOWED_IMAGE_SOURCES:
        src = "web"
    cdir = _conv_dir(conversation_id)
    ext = _IMAGE_EXT[mime_s]
    stamp_s = stamp or _now().strftime("%Y%m%d-%H%M%S")
    fname = f"img-{stamp_s}-{int(index)}{ext}"
    # 防路径穿越：只允许落在 cdir 内的纯文件名
    if "/" in fname or "\\" in fname or fname.startswith(".") or ".." in fname:
        raise ValueError("非法文件名")
    path = cdir / fname
    path.write_bytes(data)
    original = _safe_image_basename(name, ext)
    title = original if original != fname else f"上传图片 {int(index) + 1}"
    _update_meta(
        cdir,
        conversation_id,
        file_titles={fname: title},
        file_meta={
            fname: {
                "source": src,
                "mime": mime_s,
                "original_name": original,
                "bytes": len(data),
                "saved_at": _ts(),
            }
        },
    )
    return {
        "name": fname,
        "title": title,
        "kind": "image",
        "mime": mime_s,
        "size": len(data),
        "source": src,
        "original_name": original,
    }


def _save_chat_images(
    conversation_id: str,
    images: list[dict[str, str]],
    *,
    source: str = "web",
) -> list[dict[str, Any]]:
    """将 data_url 图片落为会话文件；返回 attachments 列表。"""
    import base64

    saved: list[dict[str, Any]] = []
    stamp = _now().strftime("%Y%m%d-%H%M%S")
    for i, img in enumerate(images):
        _hdr, _, b64 = img["data_url"].partition(",")
        try:
            raw = base64.b64decode(b64, validate=False)
        except Exception as e:  # noqa: BLE001
            raise ValueError("图片 base64 无效") from e
        saved.append(
            save_conversation_image_bytes(
                conversation_id,
                raw,
                mime=str(img.get("mime") or "image/png"),
                name=str(img.get("name") or ""),
                source=source,
                index=i,
                stamp=stamp,
            )
        )
    return saved


def persist_session_images_to_conversation(
    conversation_id: str,
    image_session_id: str,
    *,
    source: str = "wechat",
) -> list[dict[str, Any]]:
    """把临时会话图复制进对话产物目录（微信入站等）。"""
    from .image_session import get_image_bytes, list_images

    images = list_images(image_session_id)
    if not images:
        return []
    stamp = _now().strftime("%Y%m%d-%H%M%S")
    saved: list[dict[str, Any]] = []
    for i, row in enumerate(images[:3]):
        raw, mime, meta = get_image_bytes(image_session_id, str(row.get("id") or "") or None)
        att = save_conversation_image_bytes(
            conversation_id,
            raw,
            mime=mime,
            name=str(meta.get("name") or row.get("name") or "weixin.png"),
            source=source,
            index=i,
            stamp=stamp,
        )
        saved.append(att)
    return saved


_CHAT_SYSTEM = (
    "你是 LuckyCat，A股持仓研究信号助手（纸面研究，非投资建议）。"
    "用简洁中文回答身份、能力与用法；不要编造行情或买卖建议；"
    "若用户要复盘/深研/盯盘，提示他们直接说出具体需求（如「今日复盘」「513310 怎么样」）。"
)


def _chat_system() -> str:
    from .agent_tools import ambient_facts, render_facts

    return _CHAT_SYSTEM + "\n" + render_facts({"ambient": ambient_facts(), "lookups": []})

_CHAT_FALLBACK = (
    "我是 LuckyCat，帮你做持仓复盘、单票深研与盯盘信号的研究助手（纸面研究，非投资建议）。"
    "可以说「今日复盘」「流动性门控」「513310 怎么样」来启动分析；闲聊我会直接回答，不会跑完整分析流水线。"
)


def _lightweight_chat_reply(query: str, *, mode: str) -> str:
    """闲聊/身份直答：不启 LangGraph。dry_run 或无 Key 时用固定文案。"""
    q = (query or "").strip()
    if mode != "llm":
        return _CHAT_FALLBACK
    try:
        from .llm_client import chat_text, llm_ready

        if not llm_ready():
            return _CHAT_FALLBACK
        return chat_text(system=_chat_system(), user=q or "你好", temperature=0.3, timeout=45.0)
    except Exception:  # noqa: BLE001
        return _CHAT_FALLBACK


def run_chat(
    message: str,
    *,
    mode: str = "dry_run",
    conversation_id: str | None = None,
    verify: bool = False,
    images: list[dict[str, Any]] | None = None,
    owner: str | None = None,
    on_step: StepCb | None = None,
    on_llm_delta: StepCb | None = None,
    on_card: StepCb | None = None,
    should_cancel: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    """执行一轮对话研究，落盘报告，返回前端所需结构。"""
    from .llm_client import chat_vision, llm_config, vision_model
    from .run_store import (
        RunRecorder,
        append_message,
        link_run_to_conversation,
    )

    t0 = time.monotonic()
    conversation_id = conversation_id or uuid.uuid4().hex[:12]
    cdir = _conv_dir(conversation_id)
    query = (message or "").strip()
    norm_images = _normalize_chat_images(images)
    if not query and not norm_images:
        raise ValueError("消息为空")
    if not query and norm_images:
        query = "请识别附图中的持仓/行情信息；若要更新我的持仓，先确认再写入。"
    chat_owner = (owner or "").strip() or None
    image_session_id: str | None = None
    saved_attachments: list[dict[str, Any]] = []
    if norm_images:
        # 先落盘为会话文件（本对话文件 / 气泡预览），再写入临时会话供本轮识图
        saved_attachments = _save_chat_images(conversation_id, norm_images, source="web")
        from .image_session import create_session, put_data_url

        image_session_id = create_session(prefix=f"chat-{conversation_id}")
        for i, im in enumerate(norm_images):
            artifact = saved_attachments[i]["name"] if i < len(saved_attachments) else None
            put_data_url(
                image_session_id,
                im["data_url"],
                name=str(im.get("name") or "upload.png"),
                artifact=artifact,
            )

    symbols = _extract_codes(query)
    cfg = llm_config()
    recorder = RunRecorder(
        source="chat",
        conversation_id=conversation_id,
        symbols=symbols,
        mode=mode,
        model=cfg.get("model") if mode == "llm" else None,
        query=query,
        verify=verify,
        extra_meta={
            "has_images": bool(norm_images),
            "n_images": len(norm_images),
            "attachments": [a.get("name") for a in saved_attachments],
        },
    )
    user_log = query
    if norm_images:
        user_log = f"{query}\n\n[附图片 ×{len(norm_images)}]"
    user_extra: dict[str, Any] | None = None
    if saved_attachments:
        user_extra = {
            "attachments": saved_attachments,
            "has_images": True,
            "channel": "web",
        }
    append_message(
        conversation_id,
        role="user",
        content=user_log,
        run_id=recorder.run_id,
        extra=user_extra,
    )
    link_run_to_conversation(conversation_id, recorder.run_id)

    def _cancelled() -> bool:
        return bool(should_cancel and should_cancel())

    def _guard() -> None:
        if _cancelled():
            from luckycat.graph import PipelineCancelled

            raise PipelineCancelled("用户取消")

    def emit(**payload: Any) -> None:
        row = recorder.emit_step(payload)
        if on_step:
            on_step(row)

    def emit_llm(evt: dict[str, Any]) -> None:
        row = recorder.emit_llm_delta(evt)
        if on_llm_delta:
            on_llm_delta(row)
        elif on_step and evt.get("type") in ("reasoning_delta", "content_delta"):
            on_step(
                {
                    "kind": "llm",
                    "step": evt.get("step") or "llm_stream",
                    "status": "running",
                    "label": "模型思考",
                    "stream_type": evt.get("type"),
                    "text": evt.get("text") or "",
                    "run_id": recorder.run_id,
                    "seq": row.get("seq"),
                }
            )

    def _finish_ok(result: dict[str, Any], *, artifacts: dict[str, Any] | None = None) -> dict[str, Any]:
        result = {
            **result,
            "run_id": recorder.run_id,
            "conversation_id": conversation_id,
        }
        if saved_attachments:
            result.setdefault("attachments", saved_attachments)
            result.setdefault("files", list_conversation_files(conversation_id))
        append_message(
            conversation_id,
            role="assistant",
            content=result.get("assistant_text") or "",
            run_id=recorder.run_id,
            extra={
                "intent": result.get("intent"),
                "report_filename": (result.get("report") or {}).get("filename"),
                "elapsed_s": result.get("elapsed_s"),
            },
        )
        recorder.finish(status="done", artifacts=artifacts or {})
        return result

    def _finish_fail(err: Exception, *, step: str | None = None) -> None:
        emit(
            step=step or "error",
            status="failed",
            label="失败",
            summary=str(err),
            detail=str(err),
            error=str(err),
        )
        append_message(
            conversation_id,
            role="assistant",
            content=f"执行失败：{err}",
            run_id=recorder.run_id,
            extra={"error": str(err)},
        )
        recorder.finish(status="failed", error=str(err))

    t_accept = time.monotonic()
    emit(step="accept", status="running", label="接收问题")
    state: dict[str, Any] = {
        "query": query,
        "mode": mode,
        "symbols": symbols,
        "signals": {},
        "audits": {},
        "errors": [],
        "_run_recorder": recorder,
        "_llm_profile": "deep" if verify else "interactive",
    }
    if verify:
        state["reason"] = "求证重跑"
    emit(
        step="accept",
        status="done",
        label="接收问题",
        summary=f"识别代码 {', '.join(symbols) or '无'} · 模式 {mode}"
        + (f" · 图片 {len(norm_images)}" if norm_images else ""),
        detail=f"识别代码 {', '.join(symbols) or '无'} · 模式 {mode}",
        elapsed_ms=int((time.monotonic() - t_accept) * 1000),
    )
    _guard()

    # 图片已落会话文件；本轮识图仍用临时 session，结束后销毁临时目录
    if norm_images:
        names = ", ".join(a.get("name") or "" for a in saved_attachments) or image_session_id or ""
        emit(
            step="vision",
            status="done",
            label="图片入会话",
            summary=f"{len(norm_images)} 张已保存 · image_recognize 将引用会话文件",
            detail=names,
        )
        _guard()

    t_intent = time.monotonic()
    emit(step="outer", status="running", label="外层助手")
    from .agent_tools import empty_packet
    from .outer_agent import run_outer_agent

    state["facts"] = empty_packet()
    try:
        try:
            outer = run_outer_agent(
                query,
                profile=state.get("_llm_profile") or "interactive",
                should_cancel=_cancelled,
                owner=chat_owner,
                image_session_id=image_session_id,
            )
        finally:
            if image_session_id:
                try:
                    from .image_session import destroy_session

                    destroy_session(image_session_id)
                except Exception:  # noqa: BLE001
                    pass
                image_session_id = None
    except Exception as e:  # noqa: BLE001
        from .runtime import PipelineCancelled

        if isinstance(e, PipelineCancelled):
            raise
        outer = None
        emit(
            step="outer",
            status="failed",
            label="外层助手",
            summary=str(e),
            detail=str(e),
            error=str(e),
        )
    if outer is not None:
        state["facts"] = outer.get("facts") or state["facts"]
        ambient = (state["facts"] or {}).get("ambient") or {}
        if ambient.get("as_of"):
            state["as_of"] = ambient["as_of"]
    if outer is not None and outer.get("action") == "reply":
        reply = str(outer.get("reply") or "").strip() or "已完成。"
        emit(
            step="outer",
            status="done",
            label="外层助手",
            summary=(outer.get("reason") or "直接回答")[:80],
            detail=reply[:240],
            elapsed_ms=int((time.monotonic() - t_intent) * 1000),
        )
        elapsed = time.monotonic() - t0
        emit(step="done", status="done", label="结束", detail="outer")
        return _finish_ok(
            {
                "ok": True,
                "conversation_id": conversation_id,
                "intent": "chat",
                "mode": mode,
                "elapsed_s": round(elapsed, 2),
                "assistant_text": reply,
                "report": None,
                "files": list_conversation_files(conversation_id),
                "summary": {"ok": True, "intent": "chat", "gate": None, "graph": False},
                "verify": verify,
            }
        )
    if outer is not None and outer.get("action") == "handoff" and outer.get("reason") != "无模型，交给原意图路由":
        state["intent"] = outer.get("intent") or "chat"
        state["symbols"] = list(outer.get("symbols") or state.get("symbols") or [])
        state["decision"] = outer.get("decision") if isinstance(outer.get("decision"), bool) else True
        state["scope"] = outer.get("scope") or "holdings"
        state["reason"] = outer.get("reason") or ""
        emit(
            step="outer",
            status="done",
            label="外层助手",
            summary=f"{state['intent']} · {state['reason']}",
            detail=f"{state['intent']} · {state['reason']}",
            elapsed_ms=int((time.monotonic() - t_intent) * 1000),
        )
    else:
        if outer is not None:
            emit(
                step="outer",
                status="done",
                label="外层助手",
                summary=str(outer.get("reason") or "交给意图路由")[:80],
                detail=str(outer.get("reason") or ""),
                elapsed_ms=int((time.monotonic() - t_intent) * 1000),
            )
        emit(step="intent_router", status="running", label="意图路由")
        routed = nodes.intent_router(state)
        state.update(routed)
        emit(
            step="intent_router",
            status="done",
            label="意图路由",
            summary=f"{state.get('intent')} · {state.get('reason')}",
            detail=f"{state.get('intent')} · {state.get('reason')}",
            elapsed_ms=int((time.monotonic() - t_intent) * 1000),
        )
    intent = state.get("intent") or "chat"
    if intent in ("deep_research", "deep"):
        intent = "deep_symbol"
        state["intent"] = intent
    if intent == "watch":
        intent = "portfolio_review"
        state["intent"] = intent
    # 禁止静默落到持仓复盘
    if intent not in (
        "chat",
        "portfolio_review",
        "deep_symbol",
        "macro_only",
        "out_of_scope",
    ):
        intent = "chat"
        state["intent"] = intent
        state["reason"] = (state.get("reason") or "") + " · 未知意图改闲聊"
    emit(
        step="intent_router",
        status="done",
        label="意图路由",
        summary=f"{intent} · {state.get('reason')}",
        detail=f"{intent} · {state.get('reason')}",
        elapsed_ms=int((time.monotonic() - t_intent) * 1000),
    )
    recorder.update_meta(intent=intent, as_of=state.get("as_of"))

    try:
        if intent == "chat":
            _guard()
            emit(step="chat_reply", status="running", label="轻量直答")
            t_chat = time.monotonic()
            assistant_text = _lightweight_chat_reply(query, mode=mode)
            _guard()
            emit(
                step="chat_reply",
                status="done",
                label="轻量直答",
                summary="未启分析图",
                detail=assistant_text[:240],
                elapsed_ms=int((time.monotonic() - t_chat) * 1000),
            )
            elapsed = time.monotonic() - t0
            emit(step="done", status="done", label="结束", detail="chat")
            return _finish_ok(
                {
                    "ok": True,
                    "conversation_id": conversation_id,
                    "intent": intent,
                    "mode": mode,
                    "elapsed_s": round(elapsed, 2),
                    "assistant_text": assistant_text,
                    "report": None,
                    "files": list_conversation_files(conversation_id),
                    "summary": {
                        "ok": True,
                        "intent": intent,
                        "gate": None,
                        "graph": False,
                    },
                    "verify": verify,
                }
            )

        if intent == "out_of_scope":
            elapsed = time.monotonic() - t0
            report = (
                f"# 无法按该请求产出信号\n\n> {DISCLAIMER}\n\n"
                f"问题「{query}」命中拒答规则（无约束荐股/收益承诺等）。"
                "请改为持仓复盘或给出具体代码做深研。\n"
            )
            report_name = f"refuse-{_now().strftime('%H%M%S')}.md"
            (cdir / report_name).write_text(report, encoding="utf-8")
            emit(step="done", status="done", label="结束", detail="out_of_scope")
            return _finish_ok(
                {
                    "ok": True,
                    "conversation_id": conversation_id,
                    "intent": intent,
                    "mode": mode,
                    "elapsed_s": round(elapsed, 2),
                    "assistant_text": "该请求超出研究信号范围，已拒绝编造荐股。",
                    "report": {
                        "title": "拒答说明",
                        "filename": report_name,
                        "markdown": report,
                    },
                    "files": list_conversation_files(conversation_id),
                    "summary": {"ok": True, "intent": intent, "gate": None},
                    "verify": verify,
                },
                artifacts={"report": f"internal/conversations/{conversation_id}/{report_name}"},
            )

        if intent == "macro_only":
            emit(step="liquidity_gate", status="running", label="流动性门控")
            from a_share_data.liquidity import evaluate_liquidity_gate

            gate_res = evaluate_liquidity_gate()
            gate = gate_res.get("liquidity_gate") or "数据不足"
            note = gate_res.get("gate_note") or ""
            emit(
                step="liquidity_gate",
                status="done",
                label="流动性门控",
                summary=f"{gate}：{note}",
                detail=gate,
            )
            elapsed = time.monotonic() - t0
            report = _macro_report_md(
                query=query,
                gate=gate,
                note=note,
                metrics=gate_res.get("metrics") or {},
                elapsed_s=elapsed,
            )
            report_name = f"liquidity-{_now().strftime('%Y%m%d-%H%M%S')}.md"
            (cdir / report_name).write_text(report, encoding="utf-8")
            _write_json(
                cdir / "latest_summary.json",
                {"gate": gate, "gate_note": note, "metrics": gate_res.get("metrics")},
            )
            _update_meta(cdir, conversation_id, {report_name: "流动性门控说明"})
            summary = {"ok": True, "intent": intent, "gate": gate, "gate_note": note, "mode": mode}
            emit(step="done", status="done", label="生成报告")
            return _finish_ok(
                {
                    "ok": True,
                    "conversation_id": conversation_id,
                    "intent": intent,
                    "mode": mode,
                    "elapsed_s": round(elapsed, 2),
                    "assistant_text": _assistant_blurb(summary, intent=intent),
                    "report": {
                        "title": "流动性门控说明",
                        "filename": report_name,
                        "markdown": report,
                    },
                    "files": list_conversation_files(conversation_id),
                    "summary": summary,
                    "gate_payload": gate_res,
                    "verify": verify,
                },
                artifacts={"report": f"internal/conversations/{conversation_id}/{report_name}"},
            )

        if intent == "deep_symbol":
            codes = list(state.get("symbols") or [])
            if not codes:
                raise ValueError("未识别到股票代码，请在问题中写明 6 位代码")
            code = codes[0]
            from luckycat.graph import PipelineCancelled, run_analysis

            prev_card = _load_prev_signal(code)
            recorder.update_meta(symbols=codes)

            def _forward_step(evt: dict[str, Any]) -> None:
                if evt.get("step") == "intent_router":
                    return
                emit(**{k: v for k, v in evt.items() if k not in ("ts", "kind", "run_id")})

            def _forward_llm(evt: dict[str, Any]) -> None:
                # 落盘已在 nodes._llm_json → recorder；此处只推前端
                if on_llm_delta:
                    on_llm_delta({**evt, "run_id": recorder.run_id, "kind": "llm"})

            try:
                result = run_analysis(
                    query=query,
                    mode=mode,
                    profile=state.get("_llm_profile") or "interactive",
                    intent="deep_symbol",
                    decision=True,
                    scope="named",
                    symbols=codes,
                    policy="by_intent",
                    as_of=state.get("as_of"),
                    facts=state.get("facts"),
                    on_step=_forward_step,
                    should_cancel=_cancelled,
                    on_llm_delta=_forward_llm,
                    on_card=on_card,
                    run_recorder=recorder,
                )
            except PipelineCancelled as e:
                emit(
                    step="cancelled",
                    status="failed",
                    label="已取消",
                    summary=str(e),
                    detail=str(e),
                    error=str(e),
                )
                recorder.finish(status="cancelled", error=str(e))
                append_message(
                    conversation_id,
                    role="assistant",
                    content="已取消。",
                    run_id=recorder.run_id,
                )
                raise
            summary = pipeline_summary(result)
            card = (result.get("signals") or {}).get(code)
            elapsed = time.monotonic() - t0
            report = _symbol_report_md(
                query=query, code=code, card=card, summary=summary, elapsed_s=elapsed
            )
            title = f"深析：{((card or {}).get('name') or code)}"
            report_name = f"symbol-{code.replace('.', '_')}-{_now().strftime('%H%M%S')}.md"
            if verify:
                report_name = f"verify-{report_name}"
                title = "求证 · " + title
            (cdir / report_name).write_text(report, encoding="utf-8")
            _write_json(cdir / "latest_summary.json", summary)
            if card:
                card_with_run = {**card, "run_id": recorder.run_id}
                _write_json(cdir / f"signal-{code.replace('.', '_')}.json", card_with_run)
                # 回链信号卡
                try:
                    as_of_sig = card.get("as_of") or summary.get("as_of") or "latest"
                    sig_path = paths.SIGNALS / code.replace(".", "_") / f"{as_of_sig}.json"
                    on_disk = dict(card_with_run)
                    if sig_path.is_file():
                        on_disk = json.loads(sig_path.read_text(encoding="utf-8"))
                        on_disk["run_id"] = recorder.run_id
                        sig_path.write_text(
                            json.dumps(on_disk, ensure_ascii=False, indent=2),
                            encoding="utf-8",
                        )
                    from .db import repos as db_repos
                    from .db.safe import db_write

                    db_write(
                        lambda s: db_repos.upsert_signal(
                            s, code=code, as_of=as_of_sig, payload=on_disk
                        )
                    )
                except Exception:  # noqa: BLE001
                    pass
            _update_meta(cdir, conversation_id, {report_name: title})

            signal_updated = False
            previous_action = (prev_card or {}).get("action")
            new_action = (card or {}).get("action")
            if previous_action and new_action and previous_action != new_action:
                signal_updated = True

            emit(step="done", status="done", label="生成报告", detail=report_name)
            return _finish_ok(
                {
                    "ok": True,
                    "conversation_id": conversation_id,
                    "intent": intent,
                    "mode": mode,
                    "elapsed_s": round(elapsed, 2),
                    "assistant_text": _assistant_blurb(summary, intent=intent, code=code),
                    "report": {"title": title, "filename": report_name, "markdown": report},
                    "files": list_conversation_files(conversation_id),
                    "summary": summary,
                    "card": card,
                    "verify": verify,
                    "signal_updated": signal_updated,
                    "previous_action": previous_action,
                    "new_action": new_action,
                    "signal_update_note": (
                        f"信号已更新：{previous_action} → {new_action}（深析回写）"
                        if signal_updated
                        else None
                    ),
                },
                artifacts={
                    "report": f"internal/conversations/{conversation_id}/{report_name}",
                    "signal": f"docs/signals/{code.replace('.', '_')}/",
                },
            )

        # portfolio_review (default)
        from luckycat.graph import PipelineCancelled, run_analysis

        def _forward_step(evt: dict[str, Any]) -> None:
            if evt.get("step") == "intent_router":
                return
            emit(**{k: v for k, v in evt.items() if k not in ("ts", "kind", "run_id")})

        def _forward_llm(evt: dict[str, Any]) -> None:
            if on_llm_delta:
                on_llm_delta({**evt, "run_id": recorder.run_id, "kind": "llm"})

        try:
            result = run_analysis(
                query=query,
                mode=mode,
                profile=state.get("_llm_profile") or "interactive",
                intent="portfolio_review",
                decision=state.get("decision") if isinstance(state.get("decision"), bool) else True,
                scope=state.get("scope") or "holdings",
                symbols=list(state.get("symbols") or []),
                policy="by_intent",
                as_of=state.get("as_of"),
                facts=state.get("facts"),
                on_step=_forward_step,
                should_cancel=_cancelled,
                on_llm_delta=_forward_llm,
                on_card=on_card,
                run_recorder=recorder,
            )
        except PipelineCancelled as e:
            emit(
                step="cancelled",
                status="failed",
                label="已取消",
                summary=str(e),
                detail=str(e),
                error=str(e),
            )
            recorder.finish(status="cancelled", error=str(e))
            append_message(
                conversation_id,
                role="assistant",
                content="已取消。",
                run_id=recorder.run_id,
            )
            raise
        summary = pipeline_summary(result)
        elapsed = time.monotonic() - t0
        report = _portfolio_report_md(summary, query=query, elapsed_s=elapsed)
        title = f"持仓复盘 {_now().strftime('%Y-%m-%d')}"
        report_name = f"portfolio-{_now().strftime('%Y%m%d-%H%M%S')}.md"
        if verify:
            report_name = f"verify-{report_name}"
            title = "求证 · " + title
        (cdir / report_name).write_text(report, encoding="utf-8")
        _write_json(cdir / "latest_summary.json", summary)
        board_path = result.get("board_path")
        extra_titles = {report_name: title}
        if board_path and Path(board_path).is_file():
            dest = cdir / "portfolio-board.md"
            dest.write_text(Path(board_path).read_text(encoding="utf-8"), encoding="utf-8")
            extra_titles[dest.name] = "行动看板原文"
        _update_meta(cdir, conversation_id, extra_titles)
        emit(step="done", status="done", label="生成报告", detail=report_name)
        return _finish_ok(
            {
                "ok": True,
                "conversation_id": conversation_id,
                "intent": intent,
                "mode": mode,
                "elapsed_s": round(elapsed, 2),
                "assistant_text": _assistant_blurb(summary, intent=intent),
                "report": {"title": title, "filename": report_name, "markdown": report},
                "files": list_conversation_files(conversation_id),
                "summary": summary,
                "verify": verify,
            },
            artifacts={
                "report": f"internal/conversations/{conversation_id}/{report_name}",
                "board": str(board_path) if board_path else None,
            },
        )
    except Exception as e:  # noqa: BLE001
        from luckycat.graph import PipelineCancelled

        if isinstance(e, PipelineCancelled):
            raise
        if recorder.meta.get("status") == "running":
            _finish_fail(e)
        raise


def _update_meta(
    cdir: Path,
    conversation_id: str,
    file_titles: dict[str, str] | None = None,
    file_meta: dict[str, dict[str, Any]] | None = None,
) -> None:
    meta_path = cdir / "meta.json"
    meta: dict[str, Any] = {}
    if meta_path.exists():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8")) or {}
        except Exception:  # noqa: BLE001
            meta = {}
    titles = dict(meta.get("file_titles") or {})
    if file_titles:
        titles.update(file_titles)
    meta_files = dict(meta.get("file_meta") or {})
    if file_meta:
        for k, v in file_meta.items():
            prev = dict(meta_files.get(k) or {})
            prev.update(v)
            meta_files[k] = prev
    meta.update(
        {
            "conversation_id": conversation_id,
            "updated_at": _ts(),
            "file_titles": titles,
            "file_meta": meta_files,
        }
    )
    _write_json(meta_path, meta)
