"""信号卡要写进这次运行，切回会话才能再看到。"""

from luckycat.run_store import RunRecorder, load_run


def test_emit_card_is_replayable(monkeypatch, tmp_path) -> None:  # noqa: ANN001
    monkeypatch.setattr("luckycat.paths.INTERNAL", tmp_path / "internal")
    rec = RunRecorder(source="test", conversation_id="conv-cards", mode="dry_run")
    card = {"code": "600519.SH", "name": "贵州茅台", "action": "持有", "depth": "full"}
    rec.emit_card("600519.SH", card)
    rec.finish(status="done")
    loaded = load_run(rec.run_id)
    cards = [row for row in loaded["steps"] if row.get("kind") == "card"]
    assert len(cards) == 1
    assert cards[0]["code"] == "600519.SH"
    assert cards[0]["card"]["action"] == "持有"
