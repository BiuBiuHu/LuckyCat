"""微信 ClawBot / iLink 出站文本格式化（全通道复用）。

依据（社区实测 + openclaw-weixin，2026）：
- 出站是普通 text_item；客户端可渲染部分 Markdown
- 可用：H1–H4、**加粗**、列表、引用、分隔线 `---`、行内/代码块
- **禁止表格**：微信对 markdown 表格/空格对齐伪表不友好 → 一律列表
- 慎用：CJK 斜体；裸 `<`；`_` 易被当成斜体
- 不用：图片语法、任务列表、H5/H6

长度（ilink sendmessage 社区日志）：
- 成功送达观测上限约 2374 字；~1800 手工分段可靠；5000 偶发成功，7337 明确失败
- 默认单条上限 2000；仅真正超限才按分区边界拆，并标注「1/2」
"""

from __future__ import annotations

import re
from typing import Any

# 社区可靠区间约 1800–2000；过往 700 过紧导致盘前样例被无谓拆成 2 条
DEFAULT_CHUNK_CHARS = 2000
HARD_MAX_CHARS = 4000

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
    t = t.replace("<", "＜").replace(">", "＞")
    return t


def bold(s: str) -> str:
    s = sanitize_weixin_markdown(str(s or "")).strip()
    if not s:
        return ""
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


def bullet(line: str, *, mark: str = "-") -> str:
    line = sanitize_weixin_markdown(str(line or "")).strip()
    if not line:
        return ""
    if line.startswith(("- ", "* ", "• ")):
        body = line[2:].strip() if line.startswith(("- ", "* ", "• ")) else line
        return f"{mark} {body}"
    return f"{mark} {line}"


def hr() -> str:
    return "---"


def empty_placeholder() -> str:
    """空分区统一占位，勿省略分区。"""
    return "无"


def _looks_like_md_table(text: str) -> bool:
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    if len(lines) < 2:
        return False
    pipe_rows = [ln for ln in lines if ln.startswith("|") and ln.count("|") >= 2]
    return len(pipe_rows) >= 2


def _strip_pseudo_table(text: str) -> str:
    """禁止空格对齐伪表：连续多空格压成单空格。"""
    return re.sub(r"[ \t]{2,}", " ", text or "")


def _rows_to_compare_lines(
    rows: list[Any],
    *,
    headers: list[str] | None = None,
) -> list[str]:
    """表格行 → 「名称 昨收 xx → 今开 xx（+x.x%）」列表。"""
    out: list[str] = []
    for row in rows:
        if isinstance(row, dict):
            name = str(row.get("name") or row.get("标的") or row.get("label") or "").strip()
            prev = row.get("prev_close", row.get("昨收"))
            open_px = row.get("open", row.get("今开", row.get("今开/盘前")))
            chg = row.get("change", row.get("变化", row.get("open_vs_prev_pct")))
            if not name and headers:
                # 按 headers 取
                cells = [row.get(h, "") for h in headers]
            else:
                cells = None
        elif isinstance(row, (list, tuple)):
            cells = list(row)
            name = str(cells[0]) if cells else ""
            prev = cells[1] if len(cells) > 1 else None
            open_px = cells[2] if len(cells) > 2 else None
            chg = cells[3] if len(cells) > 3 else None
        else:
            out.append(str(row))
            continue
        if cells is not None and not (isinstance(row, dict) and name):
            name = str(cells[0]) if cells else ""
            prev = cells[1] if len(cells) > 1 else prev
            open_px = cells[2] if len(cells) > 2 else open_px
            chg = cells[3] if len(cells) > 3 else chg
        # 名称可能已是「海光信息(688041.SH)」→ 列表展示时去掉代码括号更短
        label = re.sub(r"\([^)]*\)\s*$", "", str(name or "")).strip() or str(name or "标的")
        chg_s = str(chg) if chg is not None and str(chg) != "" else "—"
        if chg_s != "—" and not chg_s.endswith("%") and re.match(r"^[+-]?\d", chg_s):
            chg_s = f"{chg_s}%"
        out.append(f"{label} 昨收 {prev} → 今开 {open_px}（{chg_s}）")
    return out


def format_section(section: dict[str, Any], *, level: int = 2) -> str:
    """单分区 → markdown 文本（无表格）。

    section 约定：
    - id / key / title
    - body: 单段正文
    - items: list[dict|str]
    - empty_text / empty
    - 若误传 kind=table / rows+headers：自动降级为列表，不输出 `|` 表
    """
    sid = str(section.get("id") or section.get("key") or "")
    title = str(section.get("title") or DEFAULT_SECTION_TITLES.get(sid, "") or "分区")
    empty = str(section.get("empty_text") or section.get("empty") or empty_placeholder())
    kind = str(section.get("kind") or "").lower()
    parts = [heading(title, level=level), ""]

    # 兼容旧 table 入参 → 列表
    if kind == "table" or (
        section.get("rows") is not None and (section.get("columns") or section.get("headers"))
    ):
        headers = [str(c) for c in (section.get("columns") or section.get("headers") or [])]
        rows = section.get("rows") or []
        items = _rows_to_compare_lines(rows, headers=headers) if rows else []
        if not items:
            parts.append(empty)
        else:
            for line in items:
                parts.append(bullet(line, mark="•"))
        return "\n".join(parts).rstrip() + "\n"

    body = section.get("body")
    if body is not None and str(body).strip() and not section.get("items"):
        parts.append(_strip_pseudo_table(sanitize_weixin_markdown(str(body).strip())))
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
        line = _strip_pseudo_table(line)
        # 误塞进 markdown 表行则跳过
        if line.strip().startswith("|") and line.count("|") >= 2:
            continue
        mark = "•" if sid == "compare" else "-"
        b = bullet(line, mark=mark)
        if b:
            parts.append(b)
    return "\n".join(parts).rstrip() + "\n"


def _item_to_line(it: dict[str, Any]) -> str:
    name = str(it.get("name") or "").strip()
    code = str(it.get("code") or "").strip()
    action = str(it.get("action") or "").strip()
    reason = str(it.get("reason") or "").strip()
    condition = str(it.get("condition") or "").strip()
    compact = bool(it.get("compact"))
    label = name or code or "标的"
    if code and name and not compact:
        label = f"{name} {code}"
    bits = [label]
    if action:
        bits.append(action)
    if reason:
        bits.append(reason)
    if condition and not compact:
        bits.append(condition)
    return " · ".join(bits)


def format_weixin_message(
    *,
    title: str | None = None,
    sections: list[dict[str, Any]] | None = None,
    footer: str | None = None,
    body: str | None = None,
) -> str:
    """组装完整消息。优先 sections；否则用 body。禁止表格。"""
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
        body_s = sanitize_weixin_markdown(body).strip()
        if _looks_like_md_table(body_s):
            # 整段表 → 按行变列表，丢掉对齐行
            lines = []
            for ln in body_s.splitlines():
                s = ln.strip()
                if not s or re.match(r"^\|?\s*:?---", s):
                    continue
                if s.startswith("|"):
                    cells = [c.strip() for c in s.strip("|").split("|")]
                    lines.append(bullet(" ".join(cells), mark="•"))
                else:
                    lines.append(s)
            body_s = "\n".join(lines)
        chunks.append(_strip_pseudo_table(body_s))
    if footer:
        chunks.append("")
        chunks.append(sanitize_weixin_markdown(footer).strip())
    text = "\n".join(chunks).strip() + "\n"
    # 最终兜底：清掉残留 markdown 表
    if "|" in text and _looks_like_md_table(text):
        cleaned: list[str] = []
        for ln in text.splitlines():
            s = ln.strip()
            if re.match(r"^\|?\s*:?---", s) and s.count("-") >= 3:
                continue
            if s.startswith("|") and s.count("|") >= 2:
                cells = [c.strip() for c in s.strip("|").split("|")]
                cleaned.append(bullet(" ".join(c for c in cells if c), mark="•"))
            else:
                cleaned.append(ln)
        text = "\n".join(cleaned).strip() + "\n"
    return sanitize_weixin_markdown(text)


def _section_blocks(text: str) -> list[str]:
    """按分区标题 / 分隔线切成块（首块可含总标题）。"""
    text = (text or "").strip()
    if not text:
        return []
    # 在 ## 【 或 --- 前切开，保留分隔符归属下一块
    parts = re.split(r"\n(?=(?:#{1,4} 【|---\s*$))", text, flags=re.M)
    blocks: list[str] = []
    buf = ""
    for p in parts:
        p = p.strip("\n")
        if not p:
            continue
        if p.strip() == "---":
            # 单独分隔线并入下一块前缀时跳过；格式化时块间已有空行
            continue
        if p.startswith("---"):
            p = p.lstrip("-").lstrip("\n").strip("\n")
            if not p:
                continue
        if not buf:
            buf = p
            continue
        # 若本块是新分区标题，先收束上一块
        if re.match(r"#{1,4} 【", p):
            blocks.append(buf.strip())
            buf = p
        else:
            buf = (buf + "\n\n" + p).strip()
    if buf:
        blocks.append(buf.strip())
    return blocks or [text]


def split_weixin_message(text: str, *, max_chars: int = DEFAULT_CHUNK_CHARS) -> list[str]:
    """仅超限才拆；优先按分区边界；多条时加「1/2」前缀。"""
    text = (text or "").strip()
    if not text:
        return []
    max_chars = max(120, min(int(max_chars), HARD_MAX_CHARS))
    if len(text) <= max_chars:
        return [text]

    blocks = _section_blocks(text)
    # 标题块单独：尽量跟后续分区拼在同一条
    out: list[str] = []
    buf = ""
    for block in blocks:
        block = block.strip()
        if not block:
            continue
        # 预留下「(n/m)\n」约 8 字余量
        budget = max_chars - 8
        candidate = (buf + ("\n\n---\n\n" if buf else "") + block).strip()
        if len(candidate) <= budget:
            buf = candidate
            continue
        if buf:
            out.append(buf)
            buf = ""
        if len(block) <= budget:
            buf = block
            continue
        # 单分区仍超长：按行切
        lines = block.split("\n")
        cur = ""
        for line in lines:
            trial = (cur + "\n" + line).strip() if cur else line
            if len(trial) <= budget:
                cur = trial
            else:
                if cur:
                    out.append(cur)
                if len(line) <= budget:
                    cur = line
                else:
                    for i in range(0, len(line), budget):
                        out.append(line[i : i + budget])
                    cur = ""
        if cur:
            buf = cur
    if buf:
        out.append(buf)

    if len(out) <= 1:
        return out or [text[:max_chars]]

    n = len(out)
    return [f"（{i}/{n}）\n{part}" for i, part in enumerate(out, 1)]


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
        r = send_alert_text(part, title=None, owner=owner)
        results.append(
            {
                "ok": bool(r.get("ok")),
                "skipped": bool(r.get("skipped")),
                "part": i + 1,
                "chars": len(part),
            }
        )
        if r.get("skipped") or not r.get("ok"):
            return {
                "ok": bool(r.get("ok")),
                "skipped": bool(r.get("skipped")),
                "reason": r.get("reason"),
                "parts": len(parts),
                "sent_parts": i,
                "chars": [len(p) for p in parts],
                "channel": r.get("channel"),
                "provider": r.get("provider"),
                "results": results,
            }
    return {
        "ok": True,
        "skipped": False,
        "parts": len(parts),
        "sent_parts": len(parts),
        "chars": [len(p) for p in parts],
        "channel": "wechat",
        "provider": "openclaw-weixin",
        "results": results,
    }
