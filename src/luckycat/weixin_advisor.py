"""微信入站 → LuckyCat 顾问短答（外层结构化路由 + 快路径，避免整图复盘）。

按已绑定账号回答；落盘 conversations/wx-<user>；限频/长度；不自动下单。
微信通道默认不用完整 portfolio_review 图（实测可达 ~80s+），而用持仓快照 + flash 措辞。
正文必须直接回答用户原问题；门控只作补充；微信回复不再附加免责声明（网页端信号卡/看板不变）。
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from . import paths
from .schema import DISCLAIMER

PROCESSING_TEXT = "处理中，招财猫正在分析…"
UNBOUND_TEXT = "尚未绑定招财猫账号。请先在网页登录并扫码绑定微信后再提问。"
RATE_LIMIT_TEXT = "提问过于频繁，请稍后再试。"
EMPTY_TEXT = "请发送文字问题（持仓复盘、关注标的等）。"
GUEST_DENIED = "游客账号不开放微信顾问。"

_DEFAULT_MAX_IN = 800
_DEFAULT_MAX_OUT = 1200
_DEFAULT_RATE_PER_MIN = 6
# 与 weixin_format 对齐：ilink 社区可靠上限约 2k，勿再用过紧的 700
try:
    from .weixin_format import DEFAULT_CHUNK_CHARS as _CHUNK
except Exception:  # noqa: BLE001
    _CHUNK = 2000

_TZ = timezone(timedelta(hours=8))
_lock = threading.Lock()
_rate: dict[str, deque[float]] = defaultdict(deque)
_owner_busy: dict[str, threading.Lock] = defaultdict(threading.Lock)
_log = logging.getLogger("luckycat.weixin")

# 「我的持仓是什么/有哪些」→ 直接列持仓，不走复盘门控摘要
_HOLDINGS_LIST_ASK = re.compile(
    r"(持仓|仓位|持有).{0,8}(是什么|有哪些|哪些|什么|列表|明细)|"
    r"(有哪些|哪些|什么).{0,6}(持仓|仓位)|"
    r"^我的持仓[？?！!。.\s]*$|"
    r"^持仓[？?！!。.\s]*$"
)
_REVIEW_HINT = re.compile(r"怎么样|如何|该不该|买卖|加仓|减仓|复盘|建议|看法|分析")
_GATE_ONLY = re.compile(r"^门控[「\"']")
# 确认/承接上一轮待写入方案：禁止走无历史的 holdings_list / flash
_CONFIRM_ASK = re.compile(
    r"^(确认|确认更新|确认写入|确认替换|整仓替换|同意|可以|是的|好的|没错|"
    r"按这个|按上表|按方案|写入|执行|ok|okay|yes)[！!。.\s]*$",
    re.I,
)
_DEFAULT_HISTORY_TURNS = 8  # 近 N 轮（一轮=user+assistant）


def _env_int(name: str, default: int) -> int:
    try:
        return int((os.environ.get(name) or str(default)).strip())
    except ValueError:
        return default


def max_in_chars() -> int:
    return max(40, _env_int("LUCKYCAT_WEIXIN_MAX_IN", _DEFAULT_MAX_IN))


def max_out_chars() -> int:
    return max(200, _env_int("LUCKYCAT_WEIXIN_MAX_OUT", _DEFAULT_MAX_OUT))


def rate_per_min() -> int:
    return max(1, _env_int("LUCKYCAT_WEIXIN_RATE_PER_MIN", _DEFAULT_RATE_PER_MIN))


def weixin_conversation_id(owner: str) -> str:
    safe = re.sub(r"[^a-zA-Z0-9._-]+", "_", (owner or "").strip())[:48] or "user"
    return f"wx-{safe}"


def history_turn_limit() -> int:
    return max(2, min(20, _env_int("LUCKYCAT_WEIXIN_HISTORY_TURNS", _DEFAULT_HISTORY_TURNS)))


def _chat_mode() -> str:
    try:
        from .llm_client import llm_config

        return "llm" if llm_config().get("ready") else "dry_run"
    except Exception:  # noqa: BLE001
        return "dry_run"


def check_rate_limit(owner: str) -> bool:
    """True = 允许；False = 超限。"""
    now = time.time()
    window = 60.0
    limit = rate_per_min()
    with _lock:
        q = _rate[owner]
        while q and now - q[0] > window:
            q.popleft()
        if len(q) >= limit:
            return False
        q.append(now)
        return True


def owner_advisor_lock(owner: str) -> threading.Lock:
    with _lock:
        return _owner_busy[owner]


def _chunk_text(text: str, *, size: int = _CHUNK) -> list[str]:
    t = (text or "").strip()
    if not t:
        return []
    if len(t) <= size:
        return [t]
    parts: list[str] = []
    i = 0
    while i < len(t):
        parts.append(t[i : i + size])
        i += size
    return parts


def _latency_path() -> Path:
    d = paths.INTERNAL / "notify"
    d.mkdir(parents=True, exist_ok=True)
    return d / "weixin_latency.ndjson"


def log_latency(row: dict[str, Any]) -> None:
    """分段耗时落盘（不含任何 token）。"""
    safe = {
        **row,
        "ts": datetime.now(_TZ).strftime("%Y-%m-%dT%H:%M:%S%z"),
    }
    for k in list(safe.keys()):
        if "token" in k.lower() or k in ("bot_token", "context_token", "Authorization"):
            safe.pop(k, None)
    try:
        with _latency_path().open("a", encoding="utf-8") as f:
            f.write(json.dumps(safe, ensure_ascii=False) + "\n")
    except Exception:  # noqa: BLE001
        pass
    try:
        _log.info(
            "weixin_latency path=%s total_s=%s outer_s=%s answer_s=%s send_s=%s",
            safe.get("path"),
            safe.get("total_s"),
            safe.get("outer_s"),
            safe.get("answer_s"),
            safe.get("send_s"),
        )
    except Exception:  # noqa: BLE001
        pass


def json_load(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return data if isinstance(data, dict) else {}


def _ts() -> str:
    return datetime.now(_TZ).strftime("%Y-%m-%dT%H:%M:%S%z")


def _ensure_conv_meta(conversation_id: str, owner: str) -> None:
    from .chat_runner import _conv_dir, _write_json

    cdir = _conv_dir(conversation_id)
    meta_path = cdir / "meta.json"
    meta: dict[str, Any] = {}
    if meta_path.exists():
        try:
            meta = json_load(meta_path) or {}
        except Exception:  # noqa: BLE001
            meta = {}
    meta.update(
        {
            "conversation_id": conversation_id,
            "title": f"微信顾问 · {owner}",
            "channel": "weixin",
            "owner": owner,
            "updated_at": _ts(),
            "file_titles": dict(meta.get("file_titles") or {}),
        }
    )
    _write_json(meta_path, meta)


def _conv_meta_path(conversation_id: str) -> Path:
    return paths.INTERNAL / "conversations" / conversation_id / "meta.json"


def _read_conv_meta(conversation_id: str) -> dict[str, Any]:
    p = _conv_meta_path(conversation_id)
    if not p.is_file():
        return {}
    try:
        return json_load(p) or {}
    except Exception:  # noqa: BLE001
        return {}


def _write_conv_meta_patch(conversation_id: str, patch: dict[str, Any]) -> None:
    from .chat_runner import _write_json

    meta = _read_conv_meta(conversation_id)
    meta.update(patch)
    meta["updated_at"] = _ts()
    d = paths.INTERNAL / "conversations" / conversation_id
    d.mkdir(parents=True, exist_ok=True)
    _write_json(d / "meta.json", meta)


def load_recent_history(conversation_id: str, *, max_turns: int | None = None) -> list[dict[str, str]]:
    """读取同一微信会话近 N 轮 user/assistant（稳定 conversation_id=wx-<owner>）。"""
    n = max_turns if max_turns is not None else history_turn_limit()
    path = paths.INTERNAL / "conversations" / conversation_id / "messages.ndjson"
    if not path.is_file():
        return []
    rows: list[dict[str, Any]] = []
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                o = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(o, dict):
                continue
            role = str(o.get("role") or "")
            if role not in {"user", "assistant"}:
                continue
            content = str(o.get("content") or "").strip()
            if not content:
                continue
            rows.append({"role": role, "content": content})
    except OSError:
        return []
    # 取末尾约 2N 条消息
    return rows[-(max(1, n) * 2) :]


def get_pending_portfolio_update(conversation_id: str) -> dict[str, Any] | None:
    meta = _read_conv_meta(conversation_id)
    pending = meta.get("pending_portfolio_update")
    if not isinstance(pending, dict):
        return None
    positions = pending.get("positions")
    if not isinstance(positions, list) or not positions:
        return None
    return pending


def set_pending_portfolio_update(conversation_id: str, pending: dict[str, Any] | None) -> None:
    if pending is None:
        meta = _read_conv_meta(conversation_id)
        if "pending_portfolio_update" in meta:
            meta.pop("pending_portfolio_update", None)
            meta["updated_at"] = _ts()
            from .chat_runner import _write_json

            _write_json(_conv_meta_path(conversation_id), meta)
        return
    _write_conv_meta_patch(conversation_id, {"pending_portfolio_update": pending})


def clear_pending_portfolio_update(conversation_id: str) -> None:
    set_pending_portfolio_update(conversation_id, None)


def _extract_pending_from_outer(
    outer: dict[str, Any], *, owner: str | None = None
) -> dict[str, Any] | None:
    """从工具结果提取待确认方案：优先 update_portfolio 预览，其次识图结构化。"""
    lookups = ((outer.get("facts") or {}).get("lookups") or []) if isinstance(outer, dict) else []
    for item in reversed(list(lookups)):
        if not isinstance(item, dict):
            continue
        if item.get("tool") == "update_portfolio":
            res = item.get("result") or {}
            if res.get("ok") and not res.get("needs_confirmation"):
                return None  # 已写入
            if res.get("needs_confirmation"):
                preview = res.get("preview") or {}
                positions = preview.get("positions") or res.get("positions") or []
                if positions:
                    return {
                        "action": str((item.get("arguments") or {}).get("action") or "replace"),
                        "positions": positions,
                        "cash_cny": preview.get("cash_cny", res.get("cash_cny")),
                        "reason": str((item.get("arguments") or {}).get("reason") or "待确认持仓变更"),
                        "source": "update_portfolio_preview",
                        "saved_at": _ts(),
                    }
        if item.get("tool") == "image_recognize":
            res = item.get("result") or {}
            structured = res.get("structured") if isinstance(res, dict) else None
            if isinstance(structured, dict) and structured.get("positions"):
                positions = list(structured.get("positions") or [])
                # 尽量规范化代码/股数，确认时可直接写入
                try:
                    from .portfolio_tools import normalize_position_rows
                    from .portfolio_store import primary_owner

                    norm = normalize_position_rows(
                        positions,
                        owner=(owner or "").strip() or primary_owner(),
                        require_shares_cost=True,
                    )
                    if norm.get("positions"):
                        positions = norm["positions"]
                except Exception:  # noqa: BLE001
                    pass
                if not positions:
                    continue
                return {
                    "action": "replace",
                    "positions": positions,
                    "cash_cny": structured.get("cash_cny"),
                    "reason": "截图识别待确认整仓替换",
                    "source": "image_recognize",
                    "extract_text": str(res.get("text") or "")[:2000],
                    "saved_at": _ts(),
                }
    return None


def _vision_extract_for_log(outer: dict[str, Any]) -> str:
    lookups = ((outer.get("facts") or {}).get("lookups") or []) if isinstance(outer, dict) else []
    chunks: list[str] = []
    for item in lookups:
        if not isinstance(item, dict) or item.get("tool") != "image_recognize":
            continue
        res = item.get("result") or {}
        if not res.get("ok"):
            continue
        text = str(res.get("text") or "").strip()
        if text:
            chunks.append(text[:2000])
        structured = res.get("structured")
        if isinstance(structured, dict) and structured.get("positions"):
            chunks.append(
                "[结构化]\n" + json.dumps(structured, ensure_ascii=False)[:2000]
            )
    return "\n".join(chunks)


def _portfolio_updated_ok(outer: dict[str, Any]) -> bool:
    lookups = ((outer.get("facts") or {}).get("lookups") or []) if isinstance(outer, dict) else []
    for item in lookups:
        if not isinstance(item, dict):
            continue
        if item.get("tool") in ("update_portfolio", "undo_portfolio"):
            res = item.get("result") or {}
            if res.get("ok") and not res.get("needs_confirmation"):
                return True
    return False


def _apply_pending_update(
    *,
    owner: str,
    pending: dict[str, Any],
) -> dict[str, Any]:
    from .agent_tools import execute_tool

    return execute_tool(
        "update_portfolio",
        {
            "action": str(pending.get("action") or "replace"),
            "positions": list(pending.get("positions") or []),
            "cash_cny": pending.get("cash_cny"),
            "confirmed": True,
            "reason": str(pending.get("reason") or "用户确认待执行方案"),
        },
        context={"owner": owner},
    )


def _looks_like_holdings_list_ask(query: str) -> bool:
    q = re.sub(r"\s+", "", (query or "").strip())
    if not q:
        return False
    if _REVIEW_HINT.search(q):
        return False
    return bool(_HOLDINGS_LIST_ASK.search(q))


def _looks_like_confirm(query: str) -> bool:
    q = re.sub(r"\s+", "", (query or "").strip())
    if not q:
        return False
    if _CONFIRM_ASK.match(q):
        return True
    # 「海光代码没错」「确认替换」等短承接
    if len(q) <= 24 and re.search(r"(确认|没错|同意|整仓替换|按上表|写入)", q):
        return True
    return False


def _is_gate_only_blurb(text: str) -> bool:
    t = (text or "").strip()
    if not t:
        return True
    if _GATE_ONLY.match(t):
        return True
    # 旧 chat_runner _assistant_blurb 形态
    if "本轮以持有/观察为主" in t and "门控" in t and "持仓" not in t:
        return True
    return False


def _liquidity_gate_brief() -> tuple[str | None, str | None]:
    try:
        from a_share_data.liquidity import evaluate_liquidity_gate

        gate_res = evaluate_liquidity_gate()
        gate = str(gate_res.get("liquidity_gate") or "").strip() or None
        note = str(gate_res.get("gate_note") or "").strip() or None
        return gate, note
    except Exception:  # noqa: BLE001
        return None, None


def format_advisor_reply(
    assistant_text: str,
    *,
    intent: str | None = None,
    gate: str | None = None,
    gate_note: str | None = None,
    include_gate_supplement: bool = False,
) -> str:
    """正文优先；门控可选补充；微信通道不附加免责声明。"""
    body = (assistant_text or "").strip() or "（无文本回复）"
    # 模型偶发带上免责时剥掉，避免微信里再出现
    if DISCLAIMER in body:
        body = body.replace(DISCLAIMER, "").strip() or "（无文本回复）"
    if _is_gate_only_blurb(body) and intent != "macro_only":
        body = "暂时没能根据你的问题生成有效正文，请换个问法再试（例如「我的持仓是什么」）。"

    if include_gate_supplement and gate and intent != "macro_only" and "门控" not in body:
        extra = f"（补充：流动性门控「{gate}」"
        if gate_note:
            extra += f"，{gate_note}"
        extra += "）"
        body = f"{body}\n{extra}"

    cap = max_out_chars()
    if len(body) > cap:
        body = body[: cap - 12].rstrip() + "\n…(已截断)"
    return body


def _holdings_snapshot_text(owner: str | None = None) -> str:
    """持仓快照（不强制刷新行情，避免拖慢微信）。"""
    from .portfolio_store import load_portfolio_for, primary_owner
    from .portfolio_view import summarize_portfolio

    snap = summarize_portfolio(load_portfolio_for(owner or primary_owner()))
    totals = snap.get("totals") or {}
    lines = [
        f"持仓共 {totals.get('position_count') or 0} 只",
        f"持股市值 {totals.get('market_value')}",
        f"总资产(含现金) {totals.get('total_assets')}",
        f"相对成本盈亏 {totals.get('pnl_vs_cost')}（{totals.get('pnl_vs_cost_pct')}%）",
        f"当日盈亏 {totals.get('day_pnl')}（{totals.get('day_pnl_pct')}%）",
        "",
        "明细：",
    ]
    positions = snap.get("positions") or []
    if not positions:
        lines.append("- （当前无持仓记录）")
    for r in positions:
        lines.append(
            f"- {r.get('name') or r.get('code')} {r.get('code')} "
            f"仓位{r.get('weight_pct')}% 现价{r.get('last')} "
            f"成本盈亏{r.get('pnl_pct_vs_cost')}% 当日{r.get('day_pnl')}"
        )
    return "\n".join(lines)


def _flash_phrase(system: str, user: str, *, timeout: float = 20.0) -> str | None:
    """微信短答专用：deepseek-flash / 交互档。失败返回 None。"""
    try:
        from .llm_client import chat_text, llm_ready
        from .llm_roles import model_name, resolve

        if not llm_ready():
            return None
        spec = resolve("outer", "interactive")
        return chat_text(
            system=system,
            user=user,
            model=model_name(spec),
            temperature=0.2,
            timeout=min(timeout, spec.timeout_s),
        )
    except Exception:  # noqa: BLE001
        return None


def _weixin_fast_answer(
    query: str,
    outer: dict[str, Any],
    *,
    owner: str | None = None,
    has_images: bool = False,
    has_history: bool = False,
    has_pending: bool = False,
) -> tuple[str, str, dict[str, Any]]:
    """返回 (reply, path, meta)。禁止完整 LangGraph 持仓复盘；禁止门控摘要当答案。"""
    intent = str(outer.get("intent") or "chat")
    meta: dict[str, Any] = {"intent": intent, "include_gate_supplement": False}
    confirmish = _looks_like_confirm(query) or has_pending

    # 工具已更新/撤销持仓：优先用工具摘要
    facts_lookups = (outer.get("facts") or {}).get("lookups") or []
    for item in reversed(list(facts_lookups)):
        if not isinstance(item, dict):
            continue
        if item.get("tool") in ("update_portfolio", "undo_portfolio"):
            res = item.get("result") or {}
            if res.get("ok") and res.get("summary_text"):
                return str(res["summary_text"]), f"tool_{item.get('tool')}", meta
            if res.get("needs_confirmation") and res.get("message"):
                preview = res.get("preview") or {}
                lines = [str(res.get("message"))]
                for p in preview.get("positions") or []:
                    lines.append(
                        f"- {p.get('name') or ''} {p.get('code')} "
                        f"{p.get('shares')}股@{p.get('cost')}"
                    )
                return "\n".join(lines), "tool_needs_confirm", meta
        if item.get("tool") in (
            "schedule_task",
            "list_tasks",
            "cancel_task",
            "list_capabilities",
        ):
            res = item.get("result") or {}
            if res.get("ok") and res.get("summary_text"):
                return str(res["summary_text"]), f"tool_{item.get('tool')}", meta
            if res.get("ok") and item.get("tool") == "schedule_task" and res.get("task"):
                t = res["task"]
                return (
                    f"已创建定时任务「{t.get('title')}」({t.get('id')})，"
                    f"触发 {t.get('kind')} → 能力 {t.get('capability_id')}，"
                    f"下次 {t.get('next_run_at') or '由盯盘评估'}。",
                    "tool_schedule_task",
                    meta,
                )
            if res.get("ok") and item.get("tool") == "list_tasks":
                return str(res.get("summary_text") or "无任务"), "tool_list_tasks", meta
            if not res.get("ok") and res.get("error"):
                return str(res["error"]), f"tool_{item.get('tool')}_error", meta

    # 有图时以外层 reply 为主（已含识图/工具结果）
    if has_images and outer.get("action") == "reply" and str(outer.get("reply") or "").strip():
        reply = str(outer["reply"]).strip()
        if not _is_gate_only_blurb(reply):
            return reply, "outer_image_reply", meta

    # 确认语 / 待确认方案：绝不能掉进无历史的 holdings_list / flash
    if confirmish:
        if outer.get("action") == "reply" and str(outer.get("reply") or "").strip():
            reply = str(outer["reply"]).strip()
            if not _is_gate_only_blurb(reply):
                return reply, "outer_reply", meta
        return (
            "我还没拿到可执行的待确认持仓方案。请先发持仓截图，或说明要增删改的代码/股数/成本。",
            "confirm_missing_pending",
            meta,
        )

    # 「持仓是什么」优先本地持仓快照：外层 lookup 可能空转，不能盖过真实 portfolio
    # 有会话历史承接时也不要用列表快路径盖掉外层对确认/变更的 reply
    if (not has_images) and (not has_history) and (
        _looks_like_holdings_list_ask(query)
        or (intent == "portfolio_review" and re.search(r"是什么|有哪些|列表|明细", query or ""))
    ):
        facts = _holdings_snapshot_text(owner)
        return f"你当前持仓如下：\n{facts}", "holdings_list", meta

    # 有历史时：列表问句仍可走本地快照，但若外层已直接 reply 则优先外层
    if (not has_images) and _looks_like_holdings_list_ask(query):
        if outer.get("action") == "reply" and str(outer.get("reply") or "").strip():
            reply = str(outer["reply"]).strip()
            if not _is_gate_only_blurb(reply):
                return reply, "outer_reply", meta
        facts = _holdings_snapshot_text(owner)
        return f"你当前持仓如下：\n{facts}", "holdings_list", meta

    if outer.get("action") == "reply" and str(outer.get("reply") or "").strip():
        reply = str(outer["reply"]).strip()
        if not _is_gate_only_blurb(reply):
            return reply, "outer_reply", meta

    if intent == "out_of_scope":
        return (
            "该请求超出研究信号范围，已拒绝编造荐股。请改为持仓/关注问题或给出具体代码。",
            "out_of_scope",
            meta,
        )

    if intent == "macro_only":
        gate, note = _liquidity_gate_brief()
        meta["gate"] = gate
        meta["gate_note"] = note
        if gate:
            body = f"流动性门控当前为「{gate}」。"
            if note:
                body += f" {note}"
            body += " 这是宏观流动性观察，不是个股买卖指令。"
            return body, "macro_fast", meta
        return "流动性门控暂不可用，请稍后再问。", "macro_error", meta

    symbols = [str(c) for c in (outer.get("symbols") or []) if str(c).strip()]
    facts = _holdings_snapshot_text(owner)

    # 有历史时 flash 也要带上最近对话，避免「像新会话」
    history_hint = ""
    if has_history:
        history_hint = "\n（本轮已附带同一微信会话的近期对话，请承接上文，不要当成新会话。）"

    if intent == "deep_symbol" and symbols:
        phrased = _flash_phrase(
            system=(
                "你是招财猫微信短答助手。必须直接回答用户原问题；"
                "只依据给定事实，不要编造价格；不要下单；"
                "不要把流动性门控或免责声明当作答案正文；结尾不要写免责声明。"
            ),
            user=(
                f"用户原问题：{query}\n相关代码：{', '.join(symbols)}\n"
                f"持仓事实：\n{facts}{history_hint}"
            ),
            timeout=25.0,
        )
        if phrased and not _is_gate_only_blurb(phrased):
            meta["include_gate_supplement"] = True
            gate, note = _liquidity_gate_brief()
            meta["gate"] = gate
            meta["gate_note"] = note
            return phrased.strip(), "deep_flash", meta
        return f"关于 {', '.join(symbols)}：\n{facts}", "deep_facts", meta

    # portfolio_review / chat handoff：围绕原问题短答
    phrased = _flash_phrase(
        system=(
            "你是招财猫微信短答助手。必须先直接回答用户原问题，再用一两句补充持仓事实；"
            "不要启动冗长复盘，不要下单，不要编造持仓；"
            "禁止只回复门控颜色或「以持有/观察为主」这类空话；"
            "结尾不要写免责声明。"
            + ("若上文已有识图/待确认方案，必须承接，不要装作没见过。" if has_history else "")
        ),
        user=f"用户原问题：{query}\n\n持仓事实：\n{facts}{history_hint}",
        timeout=20.0,
    )
    if phrased and not _is_gate_only_blurb(phrased):
        meta["include_gate_supplement"] = intent == "portfolio_review"
        if meta["include_gate_supplement"]:
            gate, note = _liquidity_gate_brief()
            meta["gate"] = gate
            meta["gate_note"] = note
        return phrased.strip(), "holdings_flash", meta

    # flash 失败：至少回持仓事实，绝不用门控摘要充数
    return f"按你的问题，先给你持仓事实：\n{facts}", "holdings_facts", meta


def _persist_turn(conversation_id: str, *, user: str, assistant: str, extra: dict[str, Any]) -> None:
    """落盘 messages.ndjson；DB 尽力而为（避免缺 sqlalchemy / 重复写文件）。"""
    d = paths.INTERNAL / "conversations" / conversation_id
    d.mkdir(parents=True, exist_ok=True)
    path = d / "messages.ndjson"
    rows = [
        ("user", user, {"channel": "weixin"}),
        ("assistant", assistant, {"channel": "weixin", **extra}),
    ]
    for role, content, ex in rows:
        row = {"ts": _ts(), "role": role, "content": content, **ex}
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    try:
        from .db import repos as db_repos
        from .run_store import db_write

        for role, content, ex in rows:
            ts = _ts()
            db_write(
                lambda s, r=role, c=content, e=ex, t=ts: db_repos.append_message_row(
                    s,
                    conversation_id,
                    role=r,
                    content=c,
                    run_id=None,
                    ts=t,
                    extra=dict(e),
                )
            )
    except Exception:  # noqa: BLE001
        pass


def run_weixin_advisor(
    *,
    owner: str,
    text: str,
    image_session_id: str | None = None,
    schedule_trigger: bool = False,
) -> dict[str, Any]:
    """微信顾问：稳定会话 + 近 N 轮历史 + 外层工具（识图/持仓）+ 快路径。"""
    from . import tenant
    from .weixin_clawbot import resolve_tenant_for_owner

    tid = resolve_tenant_for_owner(owner)
    with tenant.use(tid):
        return _run_weixin_advisor_body(
            owner=owner,
            text=text,
            image_session_id=image_session_id,
            schedule_trigger=schedule_trigger,
        )


def _run_weixin_advisor_body(
    *,
    owner: str,
    text: str,
    image_session_id: str | None = None,
    schedule_trigger: bool = False,
) -> dict[str, Any]:
    t0 = time.monotonic()
    timing: dict[str, Any] = {"owner": owner, "schedule_trigger": bool(schedule_trigger)}
    has_images = bool(image_session_id)

    query = (text or "").strip()
    if not query and not has_images:
        return {"ok": False, "reason": "empty", "assistant_text": EMPTY_TEXT, "timing": timing}
    if not query and has_images:
        query = "请识别附图中的持仓信息，必要时向我确认后更新我的持仓。"

    limit = max_in_chars()
    if len(query) > limit:
        query = query[:limit].rstrip() + "…"

    cid = weixin_conversation_id(owner)
    _ensure_conv_meta(cid, owner)
    history = load_recent_history(cid)
    pending = get_pending_portfolio_update(cid)
    mode = _chat_mode()
    timing["mode"] = mode
    timing["query_preview"] = query[:80]
    timing["has_images"] = has_images
    timing["conversation_id"] = cid
    timing["history_msgs"] = len(history)
    timing["has_pending"] = bool(pending)

    # 盘前复盘能力：对话与手动同一入口；正文回会话，不二次推送
    from .capabilities import ensure_builtin_capabilities_loaded, run_capability
    from .premarket_review import looks_like_premarket_ask

    if (not has_images) and looks_like_premarket_ask(query):
        t_pm = time.monotonic()
        ensure_builtin_capabilities_loaded()
        try:
            pm = run_capability(
                "premarket_review",
                owner=owner,
                force=False,
                notify=False,
                persist=True,
            )
        except Exception as e:  # noqa: BLE001
            timing["premarket_s"] = round(time.monotonic() - t_pm, 3)
            timing["path"] = "premarket_error"
            reply = format_advisor_reply(f"盘前复盘失败：{str(e)[:160]}")
            _persist_turn(cid, user=query, assistant=reply, extra={"error": str(e)[:200]})
            timing["total_s"] = round(time.monotonic() - t0, 3)
            log_latency(timing)
            return {
                "ok": False,
                "reason": "premarket_error",
                "assistant_text": reply,
                "conversation_id": cid,
                "timing": timing,
            }
        timing["premarket_s"] = round(time.monotonic() - t_pm, 3)
        timing["path"] = "premarket_review"
        timing["premarket_skipped"] = bool(pm.get("skipped"))
        data = pm.get("data") or {}
        reply = format_advisor_reply(str(pm.get("text") or pm.get("assistant_text") or "盘前复盘完成。"))
        _persist_turn(
            cid,
            user=query,
            assistant=reply,
            extra={
                "intent": "premarket_review",
                "capability_id": "premarket_review",
                "path": "premarket_review",
                "mode": mode,
                "as_of": data.get("as_of") or pm.get("as_of"),
                "previous_trading_day": data.get("previous_trading_day"),
            },
        )
        timing["total_s"] = round(time.monotonic() - t0, 3)
        log_latency(timing)
        return {
            "ok": True,
            "assistant_text": reply,
            "conversation_id": cid,
            "intent": "premarket_review",
            "mode": mode,
            "path": "premarket_review",
            "elapsed_s": timing["total_s"],
            "timing": timing,
            "premarket": {
                "as_of": data.get("as_of"),
                "skipped": pm.get("skipped"),
                "paths": data.get("paths"),
                "gate_change": data.get("gate_change"),
            },
        }

    t_outer = time.monotonic()
    try:
        from .outer_agent import run_outer_agent

        outer = run_outer_agent(
            query,
            profile="interactive",
            owner=owner,
            image_session_id=image_session_id,
            history=history,
            pending_update=None if schedule_trigger else pending,
            schedule_trigger=bool(schedule_trigger),
        )
    except Exception as e:  # noqa: BLE001
        timing["outer_s"] = round(time.monotonic() - t_outer, 3)
        timing["path"] = "outer_failed"
        reply = format_advisor_reply(f"分析失败：{str(e)[:160]}")
        _persist_turn(cid, user=query, assistant=reply, extra={"error": str(e)[:200]})
        timing["total_s"] = round(time.monotonic() - t0, 3)
        log_latency(timing)
        return {
            "ok": False,
            "reason": "outer_failed",
            "assistant_text": reply,
            "conversation_id": cid,
            "timing": timing,
        }
    timing["outer_s"] = round(time.monotonic() - t_outer, 3)
    timing["outer_action"] = outer.get("action")
    timing["outer_intent"] = outer.get("intent")
    timing["outer_reason"] = str(outer.get("reason") or "")[:120]

    # 确认语 + 仍有 pending，但外层没写入：确定性补刀，避免再问「你有哪些持仓」
    applied_pending = False
    if (
        _looks_like_confirm(query)
        and pending
        and pending.get("positions")
        and not _portfolio_updated_ok(outer)
    ):
        apply_res = _apply_pending_update(owner=owner, pending=pending)
        lookups = (outer.setdefault("facts", {}).setdefault("lookups", []))
        lookups.append(
            {
                "tool": "update_portfolio",
                "arguments": {
                    "action": pending.get("action") or "replace",
                    "confirmed": True,
                    "reason": "confirm_pending_fallback",
                },
                "result": apply_res,
            }
        )
        if apply_res.get("ok") and apply_res.get("summary_text"):
            outer["action"] = "reply"
            outer["reply"] = str(apply_res["summary_text"])
            applied_pending = True
            timing["pending_applied"] = True
        elif apply_res.get("message"):
            outer["action"] = "reply"
            outer["reply"] = str(apply_res.get("message"))
            timing["pending_apply_error"] = str(apply_res.get("error") or "")[:120]

    # 同步 pending：写入成功则清；否则从本轮工具/识图刷新
    if _portfolio_updated_ok(outer):
        clear_pending_portfolio_update(cid)
        pending = None
    else:
        extracted = _extract_pending_from_outer(outer, owner=owner)
        if extracted:
            set_pending_portfolio_update(cid, extracted)
            pending = extracted
        # 保留旧 pending（确认失败时）

    t_ans = time.monotonic()
    raw_reply, path, meta = _weixin_fast_answer(
        query,
        outer,
        owner=owner,
        has_images=has_images,
        has_history=bool(history),
        has_pending=bool(pending) or applied_pending,
    )
    if applied_pending and path.startswith("tool_"):
        path = "confirm_pending_apply"
    elif applied_pending and path == "outer_reply":
        path = "confirm_pending_apply"
    timing["answer_s"] = round(time.monotonic() - t_ans, 3)
    timing["path"] = path
    timing["intent"] = meta.get("intent") or outer.get("intent")

    reply = format_advisor_reply(
        raw_reply,
        intent=str(meta.get("intent") or ""),
        gate=meta.get("gate"),
        gate_note=meta.get("gate_note"),
        include_gate_supplement=bool(meta.get("include_gate_supplement")),
    )

    user_log = query
    if has_images:
        user_log = f"{query}\n[附图]"
        vision_log = _vision_extract_for_log(outer)
        if vision_log:
            user_log = f"{user_log}\n[识图提取]\n{vision_log}"
    if pending and not _portfolio_updated_ok(outer):
        # 把待确认方案也写进本轮 assistant 附加上下文，下一轮 history 可读
        pass

    _persist_turn(
        cid,
        user=user_log,
        assistant=reply,
        extra={
            "intent": outer.get("intent"),
            "path": path,
            "mode": mode,
            "outer_action": outer.get("action"),
            "outer_reason": str(outer.get("reason") or "")[:120],
            "has_images": has_images,
            "history_msgs": len(history),
            "had_pending": bool(get_pending_portfolio_update(cid)) or applied_pending,
            "pending_applied": applied_pending,
        },
    )
    timing["total_s"] = round(time.monotonic() - t0, 3)
    log_latency(timing)
    return {
        "ok": True,
        "assistant_text": reply,
        "conversation_id": cid,
        "intent": outer.get("intent"),
        "mode": mode,
        "path": path,
        "elapsed_s": timing["total_s"],
        "timing": timing,
    }


def send_chunked_weixin_text(
    *,
    text: str,
    to_user_id: str,
    token: str,
    base_url: str,
    context_token: str | None,
) -> list[dict[str, Any]]:
    from .weixin_clawbot import send_text_message

    results: list[dict[str, Any]] = []
    for part in _chunk_text(text, size=_CHUNK):
        results.append(
            send_text_message(
                text=part,
                to_user_id=to_user_id,
                token=token,
                base_url=base_url,
                context_token=context_token,
            )
        )
    return results
