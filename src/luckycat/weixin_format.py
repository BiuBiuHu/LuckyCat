"""微信 ClawBot / iLink 出站文本格式化（全通道复用）。

依据（社区实测 + openclaw-weixin 过滤策略，2026）：
- 出站是普通 text_item，客户端会按 Markdown 渲染
- 可用：H1–H4、**加粗**、列表、引用、表格、分隔线 `---`、行内/代码块
- 慎用：CJK 斜体效果差；裸 `<` 会被当成 HTML 吞行；`_` 易被当成斜体吞噬
- 不用：图片语法、任务列表、H5/H6（不稳定）

本模块生成「安全子集」Markdown；超长按分区/段落切条，供盘前/盘后/提醒等复用。
"""

from __future__ import annotations

import re
from typing import Any

# 与 weixin_advisor 分片同量级；略小于 sendmessage 经验上限
DEFAULT_CHUNK_CHARS = 700
HARD_MAX_CHARS = 3200

# 分区 id → 默认中文标题（能力可覆盖 title）
DEFAULT_SECTION_TITLES: dict[str, str] = {
    "conclusion": "今日结论一句话",
    "add": "该买/可加仓",
    "sell": "该卖/减仓",
    "hold": "继续持有",
    "watch": "今天重点关注",
    "compare": "昨收 vs 今开 对比",
}


def sanitize_weixin_markdown(text: str) -> str:
    """去掉/替换会破坏微信渲染的字符，保留可用 Markdown。"""
    t = text or ""
    # 裸 < 会吞行并打断加粗 → 全角
    t = t.replace("<", "＜").replace(">", "＞")
    # 免责/内部词由调用方控制；此处不做业务过滤
    return t


def bold(s: str) -> str:
    s = sanitize_weixin_markdown(str(s or "")).strip()
    if not s:
        return ""
    # 避免嵌套 **
    s = s.replace("**", "")
    return f"**{s}**"


def heading(title: str, *, level: int = 2) -> str:
    """H1–H4；标题外包【】便于扫读。"""
    level = max(1, min(4, int(level)))
    raw = sanitize_weixin_markdown(str(title or "")).strip()
    if not raw:
        return ""
    if not (raw.startswith("【") and raw.endswith("】")):
        raw = f"【{raw.strip('【】')}】"
    return f"{'#' * level} {raw}"


def bullet(line: str) -> str:
    line = sanitize_weixin_markdown(str(line or "")).strip()
    if not line:
        return ""
    if line.startswith(("- ", "* ", "• ")):
        return line if line.startswith("- ") else "- " + line.lstrip("*• ").strip()
    return f"- {line}"


def hr() -> str:
    return "---"


def empty_placeholder() -> str:
    """空分区统一占位，勿省略分区。"""
    return "无"


def format_section(section: dict[str, Any], *, level: int = 2) -> str:
    """单分区 → markdown 文本。

    section 约定：
    - id / key / title
    - body: 单段正文（结论区）
    - items: list[dict|str]；空则输出 empty_text（默认「无」）
    - empty_text / empty
    - kind: "lines" | "table"（compare 可用 table）
    - columns / headers / rows：table 时用
    """
    sid = str(section.get("id") or section.get("key") or "")
    title = str(section.get("title") or DEFAULT_SECTION_TITLES.get(sid, "") or "分区")
    empty = str(section.get("empty_text") or section.get("empty") or empty_placeholder())
    kind = str(section.get("kind") or ("table" if section.get("rows") is not None and (
        section.get("columns") or section.get("headers")
    ) else "lines"))
    parts = [heading(title, level=level), ""]

    body = section.get("body")
    if body is not None and str(body).strip() and kind != "table" and not section.get("items"):
        parts.append(sanitize_weixin_markdown(str(body).strip()))
        return "\n".join(parts).rstrip() + "\n"

    if kind == "table":
        columns = [str(c) for c in (section.get("columns") or section.get("headers") or [])]
        rows = section.get("rows") or []
        if not columns or not rows:
            parts.append(empty)
        else:
            parts.append("| " + " | ".join(sanitize_weixin_markdown(c) for c in columns) + " |")
            parts.append("| " + " | ".join("---" for _ in columns) + " |")
            for row in rows:
                if isinstance(row, dict):
                    cells = [row.get(c, "") for c in columns]
                elif isinstance(row, (list, tuple)):
                    cells = list(row)
                else:
                    cells = [row]
                while len(cells) < len(columns):
                    cells.append("")
                parts.append(
                    "| "
                    + " | ".join(sanitize_weixin_markdown(str(c if c is not None else "")) for c in cells[: len(columns)])
                    + " |"
                )
        return "\n".join(parts).rstrip() + "\n"

    items = section.get("items")
    if not items:
        parts.append(empty)
        return "\n".join(parts).rstrip() + "\n"

    for it in items:
        if isinstance(it, str):
            line = it
        elif isinstance(it, dict):
            line = str(it.get("line") or "").strip()
            if not line:
                line = _item_to_line(it)
        else:
            line = str(it)
        b = bullet(line)
        if b:
            parts.append(b)
    return "\n".join(parts).rstrip() + "\n"


def _item_to_line(it: dict[str, Any]) -> str:
    name = str(it.get("name") or "").strip()
    code = str(it.get("code") or "").strip()
    action = str(it.get("action") or "").strip()
    reason = str(it.get("reason") or "").strip()
    condition = str(it.get("condition") or "").strip()
    label = f"{name} {code}".strip() or code or name or "标的"
    bits = [label]
    if action:
        bits.append(action)
    if reason:
        bits.append(reason)
    if condition:
        bits.append(condition)
    return " · ".join(bits)


def format_weixin_message(
    *,
    title: str | None = None,
    sections: list[dict[str, Any]] | None = None,
    footer: str | None = None,
    body: str | None = None,
) -> str:
    """组装完整消息。优先 sections；否则用 body。"""
    chunks: list[str] = []
    if title:
        t = sanitize_weixin_markdown(title).strip()
        if t:
            chunks.append(f"# {t}" if not t.startswith("#") else t)
            chunks.append("")
    if sections:
        for i, sec in enumerate(sections):
            chunks.append(format_section(sec).rstrip())
            if i < len(sections) - 1:
                chunks.append("")
                chunks.append(hr())
                chunks.append("")
    elif body:
        chunks.append(sanitize_weixin_markdown(body).strip())
    if footer:
        chunks.append("")
        chunks.append(sanitize_weixin_markdown(footer).strip())
    text = "\n".join(chunks).strip() + "\n"
    return sanitize_weixin_markdown(text)


def split_weixin_message(text: str, *, max_chars: int = DEFAULT_CHUNK_CHARS) -> list[str]:
    """超长按段落/分区切条，尽量不拆表格行。"""
    text = (text or "").strip()
    if not text:
        return []
    max_chars = max(120, min(int(max_chars), HARD_MAX_CHARS))
    if len(text) <= max_chars:
        return [text]

    # 先按分隔线 / 空行分段
    raw_parts = re.split(r"\n(?=#{1,4} |---|)", text)
    if len(raw_parts) == 1:
        raw_parts = text.split("\n\n")

    out: list[str] = []
    buf = ""
    for part in raw_parts:
        part = part.strip("\n")
        if not part:
            continue
        candidate = (buf + ("\n\n" if buf else "") + part).strip()
        if len(candidate) <= max_chars:
            buf = candidate
            continue
        if buf:
            out.append(buf)
            buf = ""
        if len(part) <= max_chars:
            buf = part
            continue
        # 单段仍过长：按行切
        lines = part.split("\n")
        cur = ""
        for line in lines:
            trial = (cur + "\n" + line).strip() if cur else line
            if len(trial) <= max_chars:
                cur = trial
            else:
                if cur:
                    out.append(cur)
                if len(line) <= max_chars:
                    cur = line
                else:
                    # 极端长行硬切
                    for i in range(0, len(line), max_chars):
                        out.append(line[i : i + max_chars])
                    cur = ""
        if cur:
            buf = cur
    if buf:
        out.append(buf)
    return out or [text[:max_chars]]


def send_formatted_weixin(
    *,
    sections: list[dict[str, Any]] | None = None,
    title: str | None = None,
    body: str | None = None,
    owner: str | None = None,
    max_chars: int = DEFAULT_CHUNK_CHARS,
) -> dict[str, Any]:
    """格式化并分条发送；返回汇总结果（不含 token）。"""
    from .weixin_clawbot import send_alert_text

    text = format_weixin_message(title=title, sections=sections, body=body)
    parts = split_weixin_message(text, max_chars=max_chars)
    results: list[dict[str, Any]] = []
    for i, part in enumerate(parts):
        # 首条可带标题前缀已在 text 内；后续条不加重复大标题
        r = send_alert_text(part, title=None if i else None, owner=owner)
        results.append({"ok": bool(r.get("ok")), "skipped": bool(r.get("skipped")), "part": i + 1})
        if r.get("skipped") or not r.get("ok"):
            return {
                "ok": bool(r.get("ok")),
                "skipped": bool(r.get("skipped")),
                "reason": r.get("reason"),
                "parts": len(parts),
                "sent_parts": i,
                "channel": r.get("channel"),
                "provider": r.get("provider"),
                "results": results,
            }
    return {
        "ok": True,
        "skipped": False,
        "parts": len(parts),
        "sent_parts": len(parts),
        "channel": "wechat",
        "provider": "openclaw-weixin",
        "results": results,
    }
