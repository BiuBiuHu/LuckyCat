import json
import sqlite3

import pytest

from luckycat.signal_ledger import Signal, SignalLedger, import_signal_dir, signal_from_card


def test_direction_score_and_validation():
    s = Signal(code="600519.SH", as_of="2026-12-10", action="卖出", confidence="高")
    assert s.direction == -1 and s.score == -3
    assert Signal(code="x", as_of="2026-12-10", action="持有").score == 0
    with pytest.raises(ValueError):
        Signal(code="x", as_of="2026-12-10", action="梭哈")
    with pytest.raises(ValueError):
        Signal(code="x", as_of="2026-12-10", action="买入", confidence="极高")
    with pytest.raises(ValueError):
        Signal(code="x", as_of="2026-12-10", action="买入", source_type="bot")


def test_first_signal_wins(tmp_path):
    led = SignalLedger(tmp_path / "s.sqlite")
    a = Signal(code="600519.SH", as_of="2026-12-10", action="买入",
               source_type="expert", source_name="老王")
    b = Signal(code="600519.SH", as_of="2026-12-10", action="卖出",
               source_type="expert", source_name="老王")
    assert led.record(a) is True
    assert led.record(b) is False
    rows = led.rows(source_name="老王")
    assert len(rows) == 1 and rows[0]["action"] == "买入"
    # 不同来源同一天同一票可以共存
    assert led.record(Signal(code="600519.SH", as_of="2026-12-10", action="卖出"))
    assert len(led) == 2


def test_append_only(tmp_path):
    led = SignalLedger(tmp_path / "s.sqlite")
    led.record(Signal(code="600519.SH", as_of="2026-12-10", action="买入"))
    conn = sqlite3.connect(led.path)
    with pytest.raises(sqlite3.DatabaseError):
        conn.execute("UPDATE signals SET action='卖出'")
    with pytest.raises(sqlite3.DatabaseError):
        conn.execute("DELETE FROM signals")


def test_versions_are_part_of_identity(tmp_path):
    led = SignalLedger(tmp_path / "s.sqlite")
    base = dict(code="600519.SH", as_of="2026-12-10", action="买入")
    assert led.record(Signal(**base, strategy_version="1"))
    assert led.record(Signal(**base, strategy_version="2"))
    assert {r["strategy_version"] for r in led.rows()} == {"1", "2"}


def _card(code="600519.SH", as_of="2026-12-01", action="持有"):
    return {
        "code": code, "name": "贵州茅台", "as_of": as_of, "action": action, "confidence": "低",
        "horizon": "中线", "position_context": {"last": 1471.17},
        "evidence": [{"type": "FACT", "text": "f"}, {"type": "INFERENCE", "text": "裁决倾向=中性"}],
    }


def test_signal_from_card():
    s = signal_from_card(_card(), strategy_id="dry_run_heuristic", strategy_version="0.1.0",
                         mode="dry_run", data_cutoff="2026-11-28")
    assert s.ref_price == 1471.17 and s.rationale == "裁决倾向=中性"
    assert s.payload["name"] == "贵州茅台" and s.data_cutoff == "2026-11-28"


def test_import_signal_dir(tmp_path):
    d = tmp_path / "signals" / "600519_SH"
    d.mkdir(parents=True)
    (d / "2026-12-01.json").write_text(json.dumps(_card(), ensure_ascii=False), encoding="utf-8")
    (d / "bad.json").write_text("{}", encoding="utf-8")
    led = SignalLedger(tmp_path / "s.sqlite")
    assert import_signal_dir(led, tmp_path / "signals", strategy_id="h", strategy_version="0") == (1, 1)
    assert import_signal_dir(led, tmp_path / "signals", strategy_id="h", strategy_version="0") == (0, 2)
    assert led.rows()[0]["recorded_at"] == "2026-12-01T15:30:00+08:00"


def test_repo_signal_cards_import(tmp_path):
    """仓库里已有的 docs/signals 能被导入。"""
    from luckycat import paths

    led = SignalLedger(tmp_path / "s.sqlite")
    added, _ = import_signal_dir(led, paths.SIGNALS, strategy_id="h", strategy_version="0")
    assert added >= 1
