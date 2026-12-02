"""关注标的（股票/基金/ETF）：Postgres 优先，文件镜像可迁移。"""

from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from . import paths

TZ = ZoneInfo("Asia/Shanghai")
STORE = paths.INTERNAL / "follow_symbols.json"
_CODE_RE = re.compile(r"^\d{6}(\.(SH|SZ|BJ))?$", re.I)


def _ts() -> str:
    return datetime.now(TZ).strftime("%Y-%m-%dT%H:%M:%S%z")


def normalize_code(raw: str) -> str:
    s = (raw or "").strip().upper().replace(" ", "")
    if not s:
        raise ValueError("代码不能为空")
    if "." in s:
        if not _CODE_RE.match(s):
            raise ValueError("代码格式无效，例：600519.SH / 513310.SH")
        return s
    if not re.fullmatch(r"\d{6}", s):
        raise ValueError("请输入 6 位代码或带交易所后缀")
    if s.startswith(("5", "6", "9")):
        return f"{s}.SH"
    if s.startswith(("0", "1", "2", "3")):
        return f"{s}.SZ"
    if s.startswith(("4", "8")):
        return f"{s}.BJ"
    return f"{s}.SH"


def infer_kind(code: str) -> str:
    num = code.split(".", 1)[0]
    if num.startswith(("51", "56", "58", "15", "16", "18")):
        return "etf"
    if num.startswith(("5", "1")):
        return "fund"
    return "stock"


def _read_file() -> list[dict[str, Any]]:
    if not STORE.exists():
        return []
    try:
        data = json.loads(STORE.read_text(encoding="utf-8")) or {}
        rows = data.get("symbols") if isinstance(data, dict) else data
        out = []
        for r in rows or []:
            if isinstance(r, dict) and r.get("code"):
                out.append(r)
        return out
    except Exception:  # noqa: BLE001
        return []


def _write_file(rows: list[dict[str, Any]]) -> None:
    paths.INTERNAL.mkdir(parents=True, exist_ok=True)
    STORE.write_text(
        json.dumps({"symbols": rows, "updated_at": _ts()}, ensure_ascii=False, indent=2)
        + "\n",
        encoding="utf-8",
    )


def list_follow_symbols() -> list[dict[str, Any]]:
    from .db.safe import db_read

    def _read(session):  # noqa: ANN001
        from sqlalchemy import select

        from .db.models import FollowSymbol

        rows = session.scalars(
            select(FollowSymbol).order_by(FollowSymbol.updated_at.desc())
        ).all()
        return [
            {
                "code": r.code,
                "name": r.name,
                "kind": r.kind,
                "note": r.note,
                "created_at": r.created_at.isoformat() if r.created_at else None,
                "updated_at": r.updated_at.isoformat() if r.updated_at else None,
            }
            for r in rows
        ]

    db_rows = db_read(_read, default=None)
    if db_rows is not None:
        try:
            _write_file(db_rows)
        except Exception:  # noqa: BLE001
            pass
        return db_rows
    rows = _read_file()
    rows.sort(key=lambda r: str(r.get("updated_at") or ""), reverse=True)
    return rows


def add_follow_symbol(
    code: str, *, name: str | None = None, kind: str | None = None, note: str | None = None
) -> dict[str, Any]:
    code = normalize_code(code)
    kind = (kind or infer_kind(code)).strip().lower()
    if kind not in ("stock", "etf", "fund"):
        kind = infer_kind(code)
    name = (name or "").strip() or code
    note = (note or "").strip() or None
    now = _ts()
    row = {
        "code": code,
        "name": name[:80],
        "kind": kind,
        "note": note,
        "created_at": now,
        "updated_at": now,
    }

    from .db.safe import db_write

    def _write(session):  # noqa: ANN001
        from .db.models import FollowSymbol

        existing = session.get(FollowSymbol, code)
        if existing is None:
            session.add(
                FollowSymbol(code=code, name=row["name"], kind=kind, note=note)
            )
        else:
            existing.name = row["name"]
            existing.kind = kind
            existing.note = note

    db_write(_write)

    rows = [r for r in _read_file() if str(r.get("code")) != code]
    rows.insert(0, row)
    _write_file(rows)
    return row


def remove_follow_symbol(code: str) -> dict[str, Any]:
    code = normalize_code(code)
    from .db.safe import db_write

    def _write(session):  # noqa: ANN001
        from .db.models import FollowSymbol

        row = session.get(FollowSymbol, code)
        if row is not None:
            session.delete(row)

    db_write(_write)
    rows = [r for r in _read_file() if str(r.get("code")) != code]
    _write_file(rows)
    return {"code": code, "removed": True}


def follow_codes() -> list[str]:
    return [str(r["code"]) for r in list_follow_symbols() if r.get("code")]


def load_follow_codes() -> list[str]:
    """盯盘 / T-54 复用：关注码列表。"""
    return follow_codes()


def analysis_universe_codes(portfolio: dict[str, Any] | None = None) -> list[str]:
    """持仓 ∪ 关注，去重保序。"""
    codes: list[str] = []
    seen: set[str] = set()
    if portfolio is None:
        try:
            from .portfolio_view import load_portfolio

            portfolio = load_portfolio()
        except Exception:  # noqa: BLE001
            portfolio = {}
    for pos in (portfolio or {}).get("positions") or []:
        c = str((pos or {}).get("code") or "").strip()
        if c and c not in seen:
            seen.add(c)
            codes.append(c)
    for c in follow_codes():
        if c not in seen:
            seen.add(c)
            codes.append(c)
    return codes
