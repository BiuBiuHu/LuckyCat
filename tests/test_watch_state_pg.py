"""盯盘 state / heartbeat / watch_runs 双写（无库时仍写文件）。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

TZ = timezone(timedelta(hours=8))


def test_save_state_writes_file_and_db_keys(tmp_path, monkeypatch) -> None:  # noqa: ANN001
    from luckycat import paths
    from luckycat import intraday_watch as iw

    monkeypatch.setattr(paths, "INTERNAL", tmp_path)
    calls: list[tuple[str, dict]] = []

    def fake_write(fn):  # noqa: ANN001
        class Sess:
            pass

        s = Sess()

        def upsert(_s, key, payload):  # noqa: ANN001
            calls.append((key, dict(payload)))

        import luckycat.db.repos as repos

        monkeypatch.setattr(repos, "upsert_watch_state", upsert)
        fn(s)
        return True

    monkeypatch.setattr("luckycat.db.safe.db_write", fake_write)
    monkeypatch.setattr("luckycat.db.config.write_files_enabled", lambda: True)
    monkeypatch.setattr("luckycat.db.config.db_enabled", lambda: True)

    today = datetime.now(TZ).date().isoformat()
    state = iw._fresh_day(today)
    state["last_run_at"] = "2026-12-02T10:00:00+0800"
    state["last_run_ok"] = True
    state["last_summary"] = {"alerts": 1}
    iw.save_state(state)

    assert (tmp_path / "watch" / "state.json").exists()
    keys = {k for k, _ in calls}
    assert f"state:{today}" in keys
    assert "last_run" in keys


def test_heartbeat_dual_write(tmp_path, monkeypatch) -> None:  # noqa: ANN001
    from luckycat import paths
    from luckycat import intraday_watch as iw

    monkeypatch.setattr(paths, "INTERNAL", tmp_path)
    calls: list[str] = []

    def fake_write(fn):  # noqa: ANN001
        class Sess:
            pass

        def upsert(_s, key, payload):  # noqa: ANN001
            calls.append(key)

        import luckycat.db.repos as repos

        monkeypatch.setattr(repos, "upsert_watch_state", upsert)
        fn(Sess())
        return True

    monkeypatch.setattr("luckycat.db.safe.db_write", fake_write)
    monkeypatch.setattr("luckycat.db.config.write_files_enabled", lambda: True)

    cfg = iw.WatchConfig()
    iw._heartbeat(None, cfg)
    assert "heartbeat" in calls
    assert (tmp_path / "watch" / "heartbeat.json").exists()


def test_record_watch_run_calls_insert(monkeypatch) -> None:  # noqa: ANN001
    from luckycat import intraday_watch as iw

    seen: dict = {}

    def fake_write(fn):  # noqa: ANN001
        class Sess:
            pass

        def insert(_s, **kwargs):  # noqa: ANN001
            seen.update(kwargs)
            return 1

        import luckycat.db.repos as repos

        monkeypatch.setattr(repos, "insert_watch_run", insert)
        fn(Sess())
        return True

    monkeypatch.setattr("luckycat.db.safe.db_write", fake_write)
    iw._record_watch_run(
        ok=True,
        force=True,
        username="ops",
        summary={
            "date": "2026-12-02",
            "new_triggers": 1,
            "alerts": [{"a": 1}],
            "pushes": [{"ok": True}],
            "errors": [],
            "llm_calls": 0,
            "llm_buy_calls": 0,
        },
        ran_at=datetime(2026, 12, 2, 10, 0, tzinfo=TZ),
    )
    assert seen.get("ok") is True
    assert seen.get("force") is True
    assert seen.get("username") == "ops"
    assert seen["summary"]["new_triggers"] == 1


def test_sell_push_link_points_to_watch() -> None:
    from luckycat.intraday_watch import format_intraday_push_message

    title, text = format_intraday_push_message(
        {
            "code": "600519",
            "name": "贵州茅台",
            "action": "卖出",
            "last": 100,
            "chg_pct": -5,
            "triggers": ["止损"],
            "at": "2026-12-02T10:00:00+0800",
            "judged_by": "rule",
        }
    )
    assert "盘中卖出提醒" in title
    assert "view=watch" in text or "盯盘页" in text
