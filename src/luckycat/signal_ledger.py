"""信号台账：所有信号（流水线 / 专家 / 手工）只追加、不修改，带完整版本信息。

- 主键 signal_id = hash(来源类型, 来源名, 策略, 策略版本, 代码, 信号日)：
  同一来源同一天同一票只保留第一条，防止看完行情再改信号。
- recorded_at 是真正写入时间；评估时从 max(信号日, 录入日) 之后的交易日开始算，补录不占便宜。
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Iterable, Iterator
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

TZ = timezone(timedelta(hours=8))

ACTION_DIRECTION = {"买入": 1, "加仓": 1, "持有": 0, "观望": 0, "减仓": -1, "卖出": -1}
CONFIDENCE_WEIGHT = {"低": 1, "中": 2, "高": 3}
SOURCE_TYPES = ("agent", "expert", "manual")


def now_iso() -> str:
    return datetime.now(TZ).isoformat(timespec="seconds")


@dataclass
class Signal:
    code: str
    as_of: str  # 信号日 YYYY-MM-DD（基于该日收盘及之前的信息）
    action: str
    confidence: str = "低"
    source_type: str = "agent"
    source_name: str = "luckycat"
    strategy_id: str = "default"
    strategy_version: str = "0"
    prompt_version: str | None = None
    model: str | None = None
    mode: str | None = None
    name: str | None = None
    ref_price: float | None = None
    data_cutoff: str | None = None  # 生成信号时可见的最后一根日线日期
    horizon: str | None = None
    rationale: str | None = None
    payload: dict[str, Any] = field(default_factory=dict)
    recorded_at: str = field(default_factory=now_iso)

    def __post_init__(self) -> None:
        if self.action not in ACTION_DIRECTION:
            raise ValueError(f"未知动作: {self.action}（可选 {list(ACTION_DIRECTION)}）")
        if self.confidence not in CONFIDENCE_WEIGHT:
            raise ValueError(f"未知置信度: {self.confidence}（可选 低/中/高）")
        if self.source_type not in SOURCE_TYPES:
            raise ValueError(f"未知来源类型: {self.source_type}（可选 {SOURCE_TYPES}）")
        self.as_of = str(self.as_of)[:10]

    @property
    def direction(self) -> int:
        return ACTION_DIRECTION[self.action]

    @property
    def score(self) -> int:
        """方向 × 置信度权重：-3..3，用于 IC。"""
        return self.direction * CONFIDENCE_WEIGHT[self.confidence]

    @property
    def signal_id(self) -> str:
        key = "|".join([self.source_type, self.source_name, self.strategy_id,
                        self.strategy_version, self.code, self.as_of])
        return hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]


_SCHEMA = """
CREATE TABLE IF NOT EXISTS signals (
    signal_id TEXT PRIMARY KEY,
    recorded_at TEXT NOT NULL,
    as_of TEXT NOT NULL,
    code TEXT NOT NULL,
    name TEXT,
    action TEXT NOT NULL,
    direction INTEGER NOT NULL,
    confidence TEXT NOT NULL,
    score INTEGER NOT NULL,
    source_type TEXT NOT NULL,
    source_name TEXT NOT NULL,
    strategy_id TEXT NOT NULL,
    strategy_version TEXT NOT NULL,
    prompt_version TEXT,
    model TEXT,
    mode TEXT,
    ref_price REAL,
    data_cutoff TEXT,
    horizon TEXT,
    rationale TEXT,
    payload_json TEXT
);
CREATE INDEX IF NOT EXISTS ix_signals_code_date ON signals(code, as_of);
CREATE INDEX IF NOT EXISTS ix_signals_source ON signals(source_type, source_name, strategy_id);
CREATE TRIGGER IF NOT EXISTS signals_no_update BEFORE UPDATE ON signals
BEGIN SELECT RAISE(ABORT, 'signals ledger is append-only'); END;
CREATE TRIGGER IF NOT EXISTS signals_no_delete BEFORE DELETE ON signals
BEGIN SELECT RAISE(ABORT, 'signals ledger is append-only'); END;
"""

_COLS = ["signal_id", "recorded_at", "as_of", "code", "name", "action", "direction",
         "confidence", "score", "source_type", "source_name", "strategy_id",
         "strategy_version", "prompt_version", "model", "mode", "ref_price",
         "data_cutoff", "horizon", "rationale", "payload_json"]


class SignalLedger:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as c:
            c.executescript(_SCHEMA)

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        return conn

    def record(self, sig: Signal) -> bool:
        """写入；已存在同 signal_id 返回 False（保留第一条）。"""
        d = asdict(sig)
        row = {
            **{k: d.get(k) for k in _COLS if k in d},
            "signal_id": sig.signal_id,
            "direction": sig.direction,
            "score": sig.score,
            "payload_json": json.dumps(sig.payload, ensure_ascii=False, sort_keys=True),
        }
        sql = f"INSERT OR IGNORE INTO signals ({','.join(_COLS)}) VALUES ({','.join('?' * len(_COLS))})"
        with self._conn() as c:
            cur = c.execute(sql, [row.get(k) for k in _COLS])
            return cur.rowcount == 1

    def record_many(self, sigs: Iterable[Signal]) -> int:
        return sum(1 for s in sigs if self.record(s))

    def rows(
        self,
        *,
        code: str | None = None,
        source_type: str | None = None,
        source_name: str | None = None,
        strategy_id: str | None = None,
        since: str | None = None,
    ) -> list[dict[str, Any]]:
        where, args = [], []
        for col, val in (("code", code), ("source_type", source_type),
                         ("source_name", source_name), ("strategy_id", strategy_id)):
            if val:
                where.append(f"{col} = ?")
                args.append(val)
        if since:
            where.append("as_of >= ?")
            args.append(since)
        sql = "SELECT * FROM signals"
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY as_of, code, source_type, source_name"
        with self._conn() as c:
            return [dict(r) for r in c.execute(sql, args)]

    def __iter__(self) -> Iterator[dict[str, Any]]:
        return iter(self.rows())

    def __len__(self) -> int:
        with self._conn() as c:
            return c.execute("SELECT COUNT(*) FROM signals").fetchone()[0]


def signal_from_card(
    card: dict[str, Any],
    *,
    strategy_id: str,
    strategy_version: str,
    mode: str | None = None,
    prompt_version: str | None = None,
    model: str | None = None,
    data_cutoff: str | None = None,
    recorded_at: str | None = None,
) -> Signal:
    """把流水线的 Signal Card 转为台账信号。"""
    pc = card.get("position_context") or {}
    rationale = "；".join(e.get("text", "") for e in (card.get("evidence") or [])
                         if e.get("type") == "INFERENCE") or None
    kw: dict[str, Any] = {}
    if recorded_at:
        kw["recorded_at"] = recorded_at
    return Signal(
        code=card["code"],
        as_of=card["as_of"],
        action=card.get("action") or "观望",
        confidence=card.get("confidence") or "低",
        source_type="agent",
        source_name="luckycat",
        strategy_id=strategy_id,
        strategy_version=strategy_version,
        prompt_version=prompt_version,
        model=model,
        mode=mode,
        name=card.get("name"),
        ref_price=pc.get("last"),
        data_cutoff=data_cutoff,
        horizon=card.get("horizon"),
        rationale=rationale,
        payload=card,
        **kw,
    )


STRATEGY_BY_MODE = {"dry_run": "dry_run_heuristic", "llm": "llm_pipeline"}

_PROMPT_HASH: str | None = None


def prompt_version() -> str | None:
    """docs/prompts/signal/*.md 内容的短哈希：提示词一改，版本就变。"""
    global _PROMPT_HASH
    if _PROMPT_HASH is None:
        from . import paths

        h = hashlib.sha1()
        files = sorted(Path(paths.PROMPTS).glob("*.md"))
        for f in files:
            h.update(f.name.encode())
            h.update(f.read_bytes())
        _PROMPT_HASH = h.hexdigest()[:10] if files else ""
    return _PROMPT_HASH or None


def pipeline_signal(card: dict[str, Any], *, mode: str | None = None) -> Signal:
    """流水线卡片 → 台账信号：策略 = 模式(+profile)，版本 = 包版本，附提示词哈希与模型。"""
    from . import __version__

    mode = mode or ("llm" if card.get("models") else "dry_run")
    strategy = STRATEGY_BY_MODE.get(mode, mode)
    if mode == "llm" and card.get("profile"):
        strategy = f"{strategy}:{card['profile']}"
    models = card.get("models") or {}
    model = ",".join(f"{k}={v}" for k, v in sorted(models.items())) or None
    return signal_from_card(
        card,
        strategy_id=strategy,
        strategy_version=__version__,
        mode=mode,
        prompt_version=prompt_version() if mode == "llm" else None,
        model=model,
        recorded_at=card.get("generated_at"),
    )


def import_signal_dir(ledger: SignalLedger, signals_dir: Path, *, strategy_id: str,
                      strategy_version: str, mode: str = "dry_run") -> tuple[int, int]:
    """导入 docs/signals/{CODE}/{date}.json。返回（新增，跳过）。

    历史文件没有录入时间，按信号日 15:30（北京时间）作为 recorded_at。
    """
    added = skipped = 0
    for f in sorted(Path(signals_dir).glob("*/*.json")):
        card = json.loads(f.read_text(encoding="utf-8"))
        if not card.get("code") or not card.get("as_of"):
            skipped += 1
            continue
        sig = signal_from_card(card, strategy_id=strategy_id, strategy_version=strategy_version,
                               mode=mode, recorded_at=f"{card['as_of']}T15:30:00+08:00")
        if ledger.record(sig):
            added += 1
        else:
            skipped += 1
    return added, skipped
