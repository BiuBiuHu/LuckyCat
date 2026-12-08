"""持仓截图导入：复用 chat_vision → 结构化表 → 确认后写入。

临时图不落仓库；draft 只存 JSON 字段；游客禁用。
"""

from __future__ import annotations

import json
import re
import tempfile
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .follow_symbols import normalize_code
from .portfolio_store import (
    assert_owner_allowed,
    load_portfolio_for,
    primary_owner,
    write_portfolio_for,
)
from .schema import DISCLAIMER

_TZ = timezone(timedelta(hours=8))
_lock = threading.Lock()
_DRAFT_TTL_S = 30 * 60
_NUM_RE = re.compile(r"^-?\d+(\.\d+)?$")

_VISION_PROMPT = """请从持仓/证券账户截图中提取持仓明细，只输出一个 JSON 对象（不要 markdown 围栏）：
{"cash_cny": null或数字, "positions":[{"code":"600519或600519.SH","name":"名称","shares":股数,"cost":成本价,"last":现价或null}], "notes":"不确定处说明"}
规则：数字以截图为准，看不清就填 null 并在 notes 说明；不要编造；不要输出免责声明。"""


def _ts() -> str:
    return datetime.now(_TZ).strftime("%Y-%m-%dT%H:%M:%S%z")


def _draft_dir(owner: str) -> Path:
    from .portfolio_store import portfolio_dir

    d = portfolio_dir(owner) / "import_drafts"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _draft_path(owner: str, draft_id: str) -> Path:
    safe = re.sub(r"[^a-zA-Z0-9._-]+", "_", draft_id)[:64]
    return _draft_dir(owner) / f"{safe}.json"


def _parse_number(raw: Any) -> tuple[float | None, str | None]:
    if raw is None or raw == "":
        return None, None
    if isinstance(raw, (int, float)):
        return float(raw), None
    s = str(raw).strip().replace(",", "").replace("，", "").replace("%", "")
    s = s.replace("元", "").replace("股", "").strip()
    if not s or s in {"-", "—", "无", "null", "None"}:
        return None, None
    # 截图常见「1,234.56」已去逗号
    if not _NUM_RE.match(s):
        return None, f"数字格式异常：{raw!r}"
    try:
        return float(s), None
    except ValueError:
        return None, f"数字无法解析：{raw!r}"


def _extract_json_obj(text: str) -> dict[str, Any]:
    from .llm_client import _extract_json

    t = (text or "").strip()
    if not t:
        raise ValueError("识图结果为空")
    try:
        data = _extract_json(t)
    except Exception:  # noqa: BLE001
        # 尝试截取首个 {...}
        m = re.search(r"\{[\s\S]*\}", t)
        if not m:
            raise ValueError("识图结果不是 JSON") from None
        data = json.loads(m.group(0))
    if not isinstance(data, dict):
        raise ValueError("识图 JSON 顶层须为对象")
    return data


def validate_and_normalize_rows(
    raw_positions: list[Any],
    *,
    cash_cny: Any = None,
) -> dict[str, Any]:
    """校验代码/数字；名称用代码映射校验（有行情名则对照）。"""
    warnings: list[str] = []
    rows: list[dict[str, Any]] = []
    name_map = _code_name_hints()

    cash_v, cash_err = _parse_number(cash_cny)
    if cash_err:
        warnings.append(f"现金：{cash_err}")

    for i, item in enumerate(raw_positions or []):
        if not isinstance(item, dict):
            warnings.append(f"第{i+1}行不是对象，已跳过")
            continue
        code_raw = str(item.get("code") or "").strip()
        name_raw = str(item.get("name") or "").strip()
        if not code_raw and name_raw:
            # 仅有名称：尝试从已知映射反查
            hit = [c for c, n in name_map.items() if name_raw in n or n in name_raw]
            if len(hit) == 1:
                code_raw = hit[0]
                warnings.append(f"「{name_raw}」仅名称，已映射为 {code_raw}")
            else:
                warnings.append(f"「{name_raw}」无代码且无法唯一映射，已跳过")
                continue
        try:
            code = normalize_code(code_raw)
        except ValueError as e:
            warnings.append(f"代码无效「{code_raw}」：{e}")
            continue

        shares, sh_err = _parse_number(item.get("shares"))
        cost, cost_err = _parse_number(item.get("cost"))
        last, last_err = _parse_number(item.get("last"))
        for err in (sh_err, cost_err, last_err):
            if err:
                warnings.append(f"{code}：{err}")

        if shares is None or shares <= 0:
            warnings.append(f"{code}：股数缺失或无效，已跳过")
            continue
        if cost is None or cost < 0:
            warnings.append(f"{code}：成本缺失或无效，已跳过")
            continue

        mapped_name = name_map.get(code) or name_map.get(code.split(".")[0])
        name = name_raw or mapped_name or code
        if mapped_name and name_raw and mapped_name != name_raw:
            # 不完全相等时保留代码映射名，提示差异
            if mapped_name not in name_raw and name_raw not in mapped_name:
                warnings.append(f"{code}：截图名「{name_raw}」与映射「{mapped_name}」不一致，已用映射名")
                name = mapped_name
        elif mapped_name and not name_raw:
            name = mapped_name

        row: dict[str, Any] = {
            "code": code,
            "name": name[:40],
            "shares": round(shares, 4) if shares != int(shares) else int(shares),
            "cost": round(float(cost), 4),
        }
        if last is not None and last >= 0:
            row["last"] = round(float(last), 4)
        rows.append(row)

    # 同代码合并（股数相加、成本加权）
    merged: dict[str, dict[str, Any]] = {}
    for r in rows:
        code = r["code"]
        if code not in merged:
            merged[code] = dict(r)
            continue
        a = merged[code]
        s1, s2 = float(a["shares"]), float(r["shares"])
        c1, c2 = float(a["cost"]), float(r["cost"])
        total = s1 + s2
        a["shares"] = int(total) if total == int(total) else round(total, 4)
        a["cost"] = round((c1 * s1 + c2 * s2) / total, 4) if total else c1
        if r.get("last") is not None:
            a["last"] = r["last"]
        warnings.append(f"{code}：重复行已合并")

    positions = list(merged.values())
    return {
        "cash_cny": cash_v,
        "positions": positions,
        "warnings": warnings,
        "ok": bool(positions),
    }


def _code_name_hints() -> dict[str, str]:
    """从当前主仓/关注列表收集代码→名称，供校验（不编造）。"""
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
        pf = load_portfolio_for(primary_owner())
        for pos in pf.get("positions") or []:
            code = str(pos.get("code") or "").strip().upper()
            name = str(pos.get("name") or "").strip()
            if code and name:
                out[code] = name
                out[code.split(".")[0]] = name
    except Exception:  # noqa: BLE001
        pass
    return out


def recognize_portfolio_image(
    *,
    owner: str,
    data_url: str | None = None,
    image_bytes: bytes | None = None,
    mime: str = "image/jpeg",
    extra_note: str = "",
) -> dict[str, Any]:
    """识图并生成待确认 draft（不写持仓）。"""
    assert_owner_allowed(owner)
    from .llm_client import chat_vision, llm_ready

    if not llm_ready():
        raise RuntimeError("未配置 LLM Key，无法识图")

    tmp_path: Path | None = None
    try:
        if data_url:
            url = data_url.strip()
            if not url.startswith("data:image/") or ";base64," not in url:
                raise ValueError("仅支持 data:image/*;base64 图片")
        elif image_bytes:
            import base64

            b64 = base64.b64encode(image_bytes).decode("ascii")
            url = f"data:{mime};base64,{b64}"
            # 临时文件仅用于本地排查开关；默认不落盘到仓库
            fd, name = tempfile.mkstemp(prefix="luckycat-pf-import-", suffix=".bin")
            import os

            os.close(fd)
            tmp_path = Path(name)
            tmp_path.write_bytes(image_bytes)
        else:
            raise ValueError("缺少图片")

        prompt = _VISION_PROMPT
        if extra_note.strip():
            prompt += f"\n用户补充：{extra_note.strip()[:200]}"

        raw_text = chat_vision(
            prompt=prompt,
            images=[{"data_url": url, "name": "portfolio.png"}],
            timeout=120.0,
        )
        parsed = _extract_json_obj(raw_text)
        notes = str(parsed.get("notes") or "").strip()
        validated = validate_and_normalize_rows(
            list(parsed.get("positions") or []),
            cash_cny=parsed.get("cash_cny"),
        )
        if notes:
            validated["warnings"] = [notes, *validated["warnings"]]

        draft_id = uuid.uuid4().hex[:12]
        draft = {
            "draft_id": draft_id,
            "owner": owner,
            "created_at": _ts(),
            "expires_at": time.time() + _DRAFT_TTL_S,
            "channel": "web",
            "raw_model_text": raw_text[:4000],
            "cash_cny": validated.get("cash_cny"),
            "positions": validated.get("positions") or [],
            "warnings": validated.get("warnings") or [],
            "ok": validated.get("ok"),
        }
        path = _draft_path(owner, draft_id)
        with _lock:
            path.write_text(json.dumps(draft, ensure_ascii=False, indent=2), encoding="utf-8")
        return {
            "ok": bool(draft["ok"]),
            "draft_id": draft_id,
            "cash_cny": draft["cash_cny"],
            "positions": draft["positions"],
            "warnings": draft["warnings"],
            "expires_in_s": _DRAFT_TTL_S,
        }
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass


def load_draft(owner: str, draft_id: str) -> dict[str, Any]:
    assert_owner_allowed(owner)
    path = _draft_path(owner, draft_id)
    if not path.is_file():
        raise FileNotFoundError("草稿不存在或已过期")
    data = json.loads(path.read_text(encoding="utf-8"))
    if float(data.get("expires_at") or 0) < time.time():
        try:
            path.unlink()
        except OSError:
            pass
        raise FileNotFoundError("草稿已过期，请重新上传截图")
    return data


def save_draft_edits(
    owner: str,
    draft_id: str,
    *,
    positions: list[dict[str, Any]],
    cash_cny: Any = None,
) -> dict[str, Any]:
    """网页端可编辑预览后回写 draft。"""
    draft = load_draft(owner, draft_id)
    validated = validate_and_normalize_rows(positions, cash_cny=cash_cny)
    draft.update(
        {
            "cash_cny": validated.get("cash_cny"),
            "positions": validated.get("positions") or [],
            "warnings": validated.get("warnings") or [],
            "ok": validated.get("ok"),
            "edited_at": _ts(),
        }
    )
    path = _draft_path(owner, draft_id)
    with _lock:
        path.write_text(json.dumps(draft, ensure_ascii=False, indent=2), encoding="utf-8")
    return {
        "ok": bool(draft["ok"]),
        "draft_id": draft_id,
        "cash_cny": draft["cash_cny"],
        "positions": draft["positions"],
        "warnings": draft["warnings"],
    }


def confirm_draft(owner: str, draft_id: str) -> dict[str, Any]:
    """确认后写入该用户持仓（写前备份）。"""
    draft = load_draft(owner, draft_id)
    positions = list(draft.get("positions") or [])
    if not positions:
        raise ValueError("没有可写入的持仓行")
    existing = load_portfolio_for(owner)
    as_of = datetime.now(_TZ).strftime("%Y-%m-%d")
    data = {
        "as_of": as_of,
        "source": "screenshot_import",
        "cash_cny": draft.get("cash_cny"),
        "positions": [
            {
                "code": p["code"],
                "name": p.get("name") or p["code"],
                "shares": p["shares"],
                "cost": p["cost"],
                **({"last": p["last"]} if p.get("last") is not None else {}),
            }
            for p in positions
        ],
        "import_draft_id": draft_id,
        "import_at": _ts(),
    }
    # 保留未识别的 max_weight_pct（若同代码旧仓有）
    old_by_code = {
        str(p.get("code")): p for p in (existing.get("positions") or []) if isinstance(p, dict)
    }
    for p in data["positions"]:
        old = old_by_code.get(p["code"]) or {}
        if old.get("max_weight_pct") is not None and "max_weight_pct" not in p:
            p["max_weight_pct"] = old["max_weight_pct"]

    path = write_portfolio_for(owner, data, backup=True)
    # 清理 draft
    try:
        _draft_path(owner, draft_id).unlink(missing_ok=True)
    except OSError:
        pass
    return {
        "ok": True,
        "owner": owner,
        "path": str(path),
        "position_count": len(positions),
        "cash_cny": data.get("cash_cny"),
        "as_of": as_of,
    }


def format_draft_for_weixin(draft: dict[str, Any]) -> str:
    """微信文字清单（无免责声明）。"""
    lines = ["识别到以下持仓，请核对："]
    for i, p in enumerate(draft.get("positions") or [], 1):
        last = p.get("last")
        last_s = f" 现价{last}" if last is not None else ""
        lines.append(
            f"{i}. {p.get('name') or ''} {p.get('code')} "
            f"{p.get('shares')}股 成本{p.get('cost')}{last_s}"
        )
    cash = draft.get("cash_cny")
    if cash is not None:
        lines.append(f"现金：{cash}")
    warns = draft.get("warnings") or []
    if warns:
        lines.append("注意：")
        for w in warns[:8]:
            lines.append(f"- {w}")
    if not draft.get("positions"):
        lines.append("（未识别到有效持仓行）")
    else:
        lines.append("回复「确认」写入你的持仓；或说明要改哪一行。")
    # 防御：剥掉误带免责
    text = "\n".join(lines)
    if DISCLAIMER in text:
        text = text.replace(DISCLAIMER, "").strip()
    return text


def set_weixin_pending(owner: str, draft_id: str) -> None:
    meta = {
        "draft_id": draft_id,
        "owner": owner,
        "created_at": _ts(),
        "expires_at": time.time() + _DRAFT_TTL_S,
    }
    path = _draft_dir(owner) / "weixin_pending.json"
    path.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")


def get_weixin_pending(owner: str) -> dict[str, Any] | None:
    path = _draft_dir(owner) / "weixin_pending.json"
    if not path.is_file():
        return None
    try:
        meta = json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None
    if float(meta.get("expires_at") or 0) < time.time():
        try:
            path.unlink()
        except OSError:
            pass
        return None
    return meta


def clear_weixin_pending(owner: str) -> None:
    path = _draft_dir(owner) / "weixin_pending.json"
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass
