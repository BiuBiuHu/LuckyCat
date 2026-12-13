"""顾问工具：image_recognize / update_portfolio / undo_portfolio。

图片识别复用 chat_vision；持仓按 owner 隔离，写前备份，支持撤销。
整仓替换或信息含糊时，未 confirmed 则只返回预览、不写入。
"""

from __future__ import annotations

import json
import re
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from typing import Any

from .follow_symbols import normalize_code
from .portfolio_store import (
    assert_owner_allowed,
    backup_portfolio,
    is_guest,
    list_backups,
    load_portfolio_for,
    rollback_portfolio,
    write_portfolio_for,
)
from .schema import DISCLAIMER

_TZ = timezone(timedelta(hours=8))
_NUM_RE = re.compile(r"^-?\d+(\.\d+)?$")
_IMAGE_RECOGNIZE_MAX = 3

IMAGE_RECOGNIZE_TOOL: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "image_recognize",
        "description": (
            "识别当前会话临时图片中的文字/持仓表。可带 focus 追问某一行成本、代码等。"
            "同一轮最多调用 3 次。不要编造看不清的数字。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "focus": {
                    "type": "string",
                    "description": "追问重点，如「第三行成本价」「确认代码」。首轮可空。",
                },
                "image_id": {
                    "type": "string",
                    "description": "可选，指定会话内某张图；默认最近一张。",
                },
            },
            "additionalProperties": False,
        },
    },
}

UPDATE_PORTFOLIO_TOOL: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "update_portfolio",
        "description": (
            "更新当前登录用户自己的持仓（增/改/删/整仓替换/改现金）。"
            "写前自动备份。整仓替换、大改动或缺股数等含糊信息时，必须先向用户确认，"
            "确认后再调用并设 confirmed=true；不要猜测。禁止改其他用户持仓。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["upsert", "delete", "replace", "set_cash"],
                    "description": "upsert=按代码增改；delete=按代码删除；replace=整仓替换；set_cash=只改现金",
                },
                "positions": {
                    "type": "array",
                    "description": "持仓行：code/name/shares/cost/last",
                    "items": {"type": "object"},
                },
                "codes": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "delete 时要删的代码列表",
                },
                "cash_cny": {"type": ["number", "null"], "description": "纸面现金；null 表示不改"},
                "confirmed": {
                    "type": "boolean",
                    "description": "用户已明确确认大改/替换时为 true；否则大改只返回预览",
                },
                "reason": {"type": "string", "description": "变更原因简述"},
            },
            "required": ["action"],
            "additionalProperties": False,
        },
    },
}

UNDO_PORTFOLIO_TOOL: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "undo_portfolio",
        "description": "撤销上一次持仓写入（回滚最近备份）。用户说「撤销」时调用。",
        "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
    },
}


def portfolio_tool_defs() -> list[dict[str, Any]]:
    return [IMAGE_RECOGNIZE_TOOL, UPDATE_PORTFOLIO_TOOL, UNDO_PORTFOLIO_TOOL]


def _ts() -> str:
    return datetime.now(_TZ).strftime("%Y-%m-%dT%H:%M:%S%z")


def _parse_number(raw: Any) -> tuple[float | None, str | None]:
    if raw is None or raw == "":
        return None, None
    if isinstance(raw, (int, float)):
        return float(raw), None
    s = str(raw).strip().replace(",", "").replace("，", "").replace("%", "")
    s = s.replace("元", "").replace("股", "").strip()
    if not s or s in {"-", "—", "无", "null", "None"}:
        return None, None
    if not _NUM_RE.match(s):
        return None, f"数字格式异常：{raw!r}"
    try:
        return float(s), None
    except ValueError:
        return None, f"数字无法解析：{raw!r}"


def _code_name_hints(owner: str) -> dict[str, str]:
    out: dict[str, str] = {}
    try:
        from .nodes import _intent_universe

        for row in _intent_universe() or []:
            code = str(row.get("code") or "").strip().upper()
            name = str(row.get("name") or "").strip()
            if code and name:
                out[code] = name
                out[code.split(".")[0]] = name
    except Exception:  # noqa: BLE001
        pass
    try:
        for pos in load_portfolio_for(owner).get("positions") or []:
            code = str(pos.get("code") or "").strip().upper()
            name = str(pos.get("name") or "").strip()
            if code and name:
                out[code] = name
                out[code.split(".")[0]] = name
    except Exception:  # noqa: BLE001
        pass
    return out


def normalize_position_rows(
    raw_positions: list[Any] | None,
    *,
    owner: str,
    require_shares_cost: bool = True,
) -> dict[str, Any]:
    warnings: list[str] = []
    rows: list[dict[str, Any]] = []
    name_map = _code_name_hints(owner)
    ambiguous = False

    for i, item in enumerate(raw_positions or []):
        if not isinstance(item, dict):
            warnings.append(f"第{i+1}行不是对象，已跳过")
            continue
        code_raw = str(item.get("code") or "").strip()
        name_raw = str(item.get("name") or "").strip()
        if not code_raw and name_raw:
            hit = [c for c, n in name_map.items() if "." in c and (name_raw in n or n in name_raw)]
            if len(hit) == 1:
                code_raw = hit[0]
                warnings.append(f"「{name_raw}」仅名称，已映射为 {code_raw}")
            else:
                warnings.append(f"「{name_raw}」无代码且无法唯一映射，已跳过")
                ambiguous = True
                continue
        try:
            code = normalize_code(code_raw)
        except ValueError as e:
            warnings.append(f"代码无效「{code_raw}」：{e}")
            ambiguous = True
            continue

        shares, sh_err = _parse_number(item.get("shares"))
        cost, cost_err = _parse_number(item.get("cost"))
        last, last_err = _parse_number(item.get("last"))
        for err in (sh_err, cost_err, last_err):
            if err:
                warnings.append(f"{code}：{err}")
                ambiguous = True

        if require_shares_cost:
            if shares is None or shares <= 0:
                warnings.append(f"{code}：缺股数或股数无效")
                ambiguous = True
                continue
            if cost is None or cost < 0:
                warnings.append(f"{code}：缺成本或成本无效")
                ambiguous = True
                continue

        mapped = name_map.get(code) or name_map.get(code.split(".")[0])
        name = name_raw or mapped or code
        if mapped and name_raw and mapped not in name_raw and name_raw not in mapped:
            warnings.append(f"{code}：截图/输入名「{name_raw}」与映射「{mapped}」不一致，已用映射名")
            name = mapped
        elif mapped and not name_raw:
            name = mapped

        row: dict[str, Any] = {"code": code, "name": str(name)[:40]}
        if shares is not None:
            row["shares"] = int(shares) if shares == int(shares) else round(shares, 4)
        if cost is not None:
            row["cost"] = round(float(cost), 4)
        if last is not None and last >= 0:
            row["last"] = round(float(last), 4)
        # 保留旧 max_weight
        if item.get("max_weight_pct") is not None:
            row["max_weight_pct"] = item.get("max_weight_pct")
        rows.append(row)

    return {"positions": rows, "warnings": warnings, "ambiguous": ambiguous}


def _pos_key(p: dict[str, Any]) -> str:
    return str(p.get("code") or "")


def _brief_positions(positions: list[dict[str, Any]]) -> list[str]:
    lines = []
    for p in positions:
        lines.append(
            f"{p.get('name') or ''} {p.get('code')} "
            f"{p.get('shares')}股@{p.get('cost')}"
            + (f" 现价{p.get('last')}" if p.get("last") is not None else "")
        )
    return lines


def _diff_summary(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    bmap = {_pos_key(p): p for p in (before.get("positions") or []) if _pos_key(p)}
    amap = {_pos_key(p): p for p in (after.get("positions") or []) if _pos_key(p)}
    added = [amap[c] for c in amap.keys() - bmap.keys()]
    removed = [bmap[c] for c in bmap.keys() - amap.keys()]
    changed = []
    for c in amap.keys() & bmap.keys():
        a, b = amap[c], bmap[c]
        if (a.get("shares"), a.get("cost"), a.get("name")) != (
            b.get("shares"),
            b.get("cost"),
            b.get("name"),
        ):
            changed.append({"code": c, "before": b, "after": a})
    cash_before = before.get("cash_cny")
    cash_after = after.get("cash_cny")
    return {
        "added": added,
        "removed": removed,
        "changed": changed,
        "cash_before": cash_before,
        "cash_after": cash_after,
        "before_count": len(bmap),
        "after_count": len(amap),
        "before_lines": _brief_positions(list(bmap.values())),
        "after_lines": _brief_positions(list(amap.values())),
    }


def _is_large_change(action: str, before: dict[str, Any], preview: dict[str, Any]) -> bool:
    if action == "replace":
        return True
    diff = _diff_summary(before, preview)
    b_n = max(1, diff["before_count"])
    touched = len(diff["added"]) + len(diff["removed"]) + len(diff["changed"])
    if touched >= max(2, int(b_n * 0.5 + 0.999)):
        return True
    if action == "delete" and len(diff["removed"]) >= b_n:
        return True
    return False


def tool_image_recognize(
    *,
    session_id: str,
    focus: str = "",
    image_id: str | None = None,
    call_count: int = 0,
) -> dict[str, Any]:
    """复用 chat_vision；需绑定会话临时图。"""
    if call_count >= _IMAGE_RECOGNIZE_MAX:
        return {
            "ok": False,
            "error": f"本轮 image_recognize 已达上限 {_IMAGE_RECOGNIZE_MAX} 次",
            "call_count": call_count,
        }
    from .image_session import as_data_url, list_images
    from .llm_client import chat_vision, llm_ready

    if not session_id:
        return {"ok": False, "error": "无图片会话"}
    session_images = list_images(session_id)
    if not session_images:
        return {"ok": False, "error": "会话内没有临时图片"}
    if not llm_ready():
        return {"ok": False, "error": "未配置 LLM Key"}

    focus_s = (focus or "").strip()
    prompt = (
        "请识别图片中的持仓/行情信息。尽量提取：代码、名称、股数、成本、现价、现金。"
        "看不清的字段标 null，不要编造。用简洁中文分点；若可结构化也附带 JSON。"
    )
    if focus_s:
        prompt += f"\n本轮重点核对：{focus_s}"

    # 优先引用已落盘的会话文件名（artifact），避免工具结果只暴露临时路径
    file_refs = [
        str(it.get("artifact") or it.get("name") or it.get("path") or "").strip()
        for it in session_images
        if (it.get("artifact") or it.get("name") or it.get("path"))
    ]
    try:
        url = as_data_url(session_id, image_id)
        vision_name = "session.png"
        if image_id:
            for it in session_images:
                if it.get("id") == image_id and it.get("artifact"):
                    vision_name = str(it["artifact"])
                    break
        elif session_images and session_images[-1].get("artifact"):
            vision_name = str(session_images[-1]["artifact"])
        text = chat_vision(
            prompt=prompt,
            images=[{"data_url": url, "name": vision_name}],
            timeout=120.0,
        )
    except Exception as e:  # noqa: BLE001
        return {
            "ok": False,
            "error": str(e)[:300],
            "call_count": call_count + 1,
            "files": [f for f in file_refs if f],
        }

    # 尝试抽 JSON 持仓
    structured = None
    try:
        from .llm_client import _extract_json

        data = _extract_json(text)
        if isinstance(data, dict) and (data.get("positions") or data.get("cash_cny") is not None):
            structured = data
    except Exception:  # noqa: BLE001
        structured = None

    return {
        "ok": True,
        "text": text,
        "structured": structured,
        "focus": focus_s or None,
        "call_count": call_count + 1,
        "remaining": _IMAGE_RECOGNIZE_MAX - (call_count + 1),
        "files": [f for f in file_refs if f],
    }


def tool_update_portfolio(
    *,
    owner: str,
    action: str,
    positions: list[Any] | None = None,
    codes: list[Any] | None = None,
    cash_cny: Any = None,
    confirmed: bool = False,
    reason: str = "",
) -> dict[str, Any]:
    if is_guest(owner):
        return {"ok": False, "error": "游客不可更新持仓"}
    try:
        owner_s = assert_owner_allowed(owner)
    except PermissionError as e:
        return {"ok": False, "error": str(e)}

    action = (action or "").strip().lower()
    if action not in {"upsert", "delete", "replace", "set_cash"}:
        return {"ok": False, "error": f"未知 action：{action}"}

    before = load_portfolio_for(owner_s)
    preview = deepcopy(before)
    warnings: list[str] = []
    ambiguous = False

    if action == "set_cash":
        v, err = _parse_number(cash_cny)
        if err or v is None:
            return {"ok": False, "error": err or "现金无效", "needs_confirmation": False}
        if v < 0:
            return {"ok": False, "error": "现金不能为负"}
        preview["cash_cny"] = round(float(v), 2)
    elif action == "delete":
        del_codes: set[str] = set()
        for c in codes or []:
            try:
                del_codes.add(normalize_code(str(c)))
            except ValueError as e:
                warnings.append(str(e))
                ambiguous = True
        if not del_codes:
            return {"ok": False, "error": "delete 需要 codes", "warnings": warnings}
        preview["positions"] = [
            p for p in (preview.get("positions") or []) if str(p.get("code")) not in del_codes
        ]
    else:
        # upsert / replace
        require = action == "replace" or action == "upsert"
        norm = normalize_position_rows(
            positions or [],
            owner=owner_s,
            require_shares_cost=require,
        )
        warnings.extend(norm["warnings"])
        ambiguous = ambiguous or bool(norm["ambiguous"])
        new_rows = norm["positions"]
        if action == "replace":
            if not new_rows:
                return {
                    "ok": False,
                    "error": "整仓替换需要有效持仓行",
                    "warnings": warnings,
                    "ambiguous": True,
                }
            # 保留旧 max_weight
            old_map = {str(p.get("code")): p for p in (before.get("positions") or [])}
            for r in new_rows:
                old = old_map.get(r["code"]) or {}
                if "max_weight_pct" not in r and old.get("max_weight_pct") is not None:
                    r["max_weight_pct"] = old["max_weight_pct"]
            preview["positions"] = new_rows
            if cash_cny is not None:
                v, err = _parse_number(cash_cny)
                if err:
                    warnings.append(err)
                    ambiguous = True
                elif v is not None:
                    preview["cash_cny"] = round(float(v), 2)
            preview["source"] = "advisor_replace"
        else:  # upsert
            if not new_rows:
                return {"ok": False, "error": "upsert 需要 positions", "warnings": warnings}
            by = {str(p.get("code")): dict(p) for p in (preview.get("positions") or [])}
            for r in new_rows:
                old = by.get(r["code"]) or {}
                merged = {**old, **r}
                if "max_weight_pct" not in merged and old.get("max_weight_pct") is not None:
                    merged["max_weight_pct"] = old["max_weight_pct"]
                by[r["code"]] = merged
            preview["positions"] = list(by.values())
            preview["source"] = "advisor_upsert"

    preview["as_of"] = datetime.now(_TZ).strftime("%Y-%m-%d")
    diff = _diff_summary(before, preview)
    needs_confirm = bool(ambiguous) or _is_large_change(action, before, preview)

    if needs_confirm and not confirmed:
        return {
            "ok": False,
            "needs_confirmation": True,
            "action": action,
            "reason": reason or None,
            "warnings": warnings,
            "ambiguous": ambiguous,
            "preview": {
                "cash_cny": preview.get("cash_cny"),
                "positions": preview.get("positions") or [],
            },
            "diff": diff,
            "message": "改动较大或信息含糊，请先向用户确认；确认后再调用并设 confirmed=true。",
        }

    # 写入
    path = write_portfolio_for(owner_s, preview, backup=True)
    return {
        "ok": True,
        "action": action,
        "owner": owner_s,
        "path": str(path),
        "reason": reason or None,
        "warnings": warnings,
        "diff": diff,
        "summary_text": _format_diff_text(diff, action=action),
        "undo_hint": "若要撤销，用户可说「撤销」或调用 undo_portfolio。",
    }


def _format_diff_text(diff: dict[str, Any], *, action: str) -> str:
    lines = [f"持仓已更新（{action}）。"]
    if diff.get("added"):
        lines.append("新增：" + "；".join(_brief_positions(diff["added"])) )
    if diff.get("removed"):
        lines.append("删除：" + "；".join(_brief_positions(diff["removed"])) )
    if diff.get("changed"):
        bits = []
        for c in diff["changed"]:
            b, a = c["before"], c["after"]
            bits.append(
                f"{a.get('name') or c['code']} {c['code']}："
                f"{b.get('shares')}股@{b.get('cost')} → {a.get('shares')}股@{a.get('cost')}"
            )
        lines.append("变更：" + "；".join(bits))
    if diff.get("cash_before") != diff.get("cash_after"):
        lines.append(f"现金：{diff.get('cash_before')} → {diff.get('cash_after')}")
    if len(lines) == 1:
        lines.append("（内容无实质变化）")
    lines.append("可回复「撤销」回滚上一次写入。")
    text = "\n".join(lines)
    if DISCLAIMER in text:
        text = text.replace(DISCLAIMER, "").strip()
    return text


def tool_undo_portfolio(*, owner: str) -> dict[str, Any]:
    if is_guest(owner):
        return {"ok": False, "error": "游客不可撤销持仓"}
    try:
        owner_s = assert_owner_allowed(owner)
    except PermissionError as e:
        return {"ok": False, "error": str(e)}
    backs = list_backups(owner_s)
    if not backs:
        return {"ok": False, "error": "没有可回滚的备份"}
    before = load_portfolio_for(owner_s)
    path = rollback_portfolio(owner_s, backs[0]["name"])
    after = load_portfolio_for(owner_s)
    diff = _diff_summary(before, after)
    return {
        "ok": True,
        "owner": owner_s,
        "restored_backup": backs[0]["name"],
        "path": str(path),
        "diff": diff,
        "summary_text": "已撤销上一次持仓写入。\n" + _format_diff_text(diff, action="undo"),
    }


def strip_disclaimer(text: str) -> str:
    t = (text or "").strip()
    if DISCLAIMER in t:
        t = t.replace(DISCLAIMER, "").strip()
    return t
