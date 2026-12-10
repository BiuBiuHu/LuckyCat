import json

from luckycat import nodes, paths
from luckycat.signal_ledger import SignalLedger, pipeline_signal


def _card(**extra):
    return {"code": "600519.SH", "name": "贵州茅台", "as_of": "2026-12-10", "action": "持有",
            "confidence": "低", "position_context": {"last": 1400.0}, "evidence": [], **extra}


def _isolate(monkeypatch, tmp_path):
    for name in ("LUCKYCAT_DATABASE_URL", "DATABASE_URL", "LUCKYCAT_DB", "LUCKYCAT_LEDGER"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(paths, "SIGNALS", tmp_path / "signals")
    db = tmp_path / "ledger.sqlite"
    monkeypatch.setattr(paths, "LEDGER_DB", db)
    return db


def test_accumulate_signal_records_to_ledger(tmp_path, monkeypatch):
    db = _isolate(monkeypatch, tmp_path)
    state = {"current_code": "600519.SH", "signal": _card(), "audit": {}, "mode": "dry_run",
             "as_of": "2026-12-10", "signals": {}, "audits": {}, "errors": []}
    nodes.accumulate_signal(state)
    rows = SignalLedger(db).rows()
    assert len(rows) == 1
    r = rows[0]
    assert (r["source_type"], r["strategy_id"], r["mode"]) == ("agent", "dry_run_heuristic", "dry_run")
    assert json.loads(r["payload_json"])["name"] == "贵州茅台"
    # 同日重跑不重复
    nodes.accumulate_signal(state)
    assert len(SignalLedger(db).rows()) == 1


def test_persist_signal_llm_metadata(tmp_path, monkeypatch):
    db = _isolate(monkeypatch, tmp_path)
    card = _card(models={"trader": "m-trader", "judge": "m-judge"}, profile="balanced",
                 generated_at="2026-12-10T15:40:00+08:00")
    nodes.persist_signal("600519.SH", card, "2026-12-10", mode="llm")
    r = SignalLedger(db).rows()[0]
    assert r["strategy_id"] == "llm_pipeline:balanced"
    assert r["model"] == "judge=m-judge,trader=m-trader"
    assert r["prompt_version"]  # 提示词哈希
    assert r["recorded_at"] == "2026-12-10T15:40:00+08:00"


def test_pipeline_signal_infers_mode():
    assert pipeline_signal(_card()).strategy_id == "dry_run_heuristic"
    assert pipeline_signal(_card(models={"trader": "x"})).mode == "llm"


def test_ledger_can_be_disabled(tmp_path, monkeypatch):
    db = _isolate(monkeypatch, tmp_path)
    monkeypatch.setenv("LUCKYCAT_LEDGER", "off")
    nodes.accumulate_signal({"current_code": "600519.SH", "signal": _card(), "as_of": "2026-12-10"})
    assert not db.exists()


def test_cli_ledger_add_and_eval(tmp_path, monkeypatch, days):
    from a_share_data.bars import BENCHMARK, BarStore
    from market_helpers import make_bars
    from luckycat.cli import main

    _isolate(monkeypatch, tmp_path)
    monkeypatch.setenv("LUCKYCAT_MARKET_DIR", str(tmp_path / "market"))
    store = BarStore(tmp_path / "market")
    store.write(BENCHMARK, make_bars(days[:10], [4000] * 10))
    store.write("600519.SH", make_bars(days[:10], [1400 + 10 * i for i in range(10)]))

    assert main(["ledger", "add", "600519.SH", "买入", "--who", "老王", "--confidence", "高",
                 "--as-of", days[0].isoformat(), "--note", "回踩20日线",
                 "--recorded-at", f"{days[0]}T20:00:00+08:00"]) == 0
    out = tmp_path / "report.md"
    assert main(["eval", "--horizons", "1,5", "--out", str(out)]) == 0
    md = out.read_text(encoding="utf-8")
    assert "老王" in md and "| T+5 | 1 | 1 |" in md
