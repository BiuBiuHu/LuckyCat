"""Postgres 持久化单测。

无 LUCKYCAT_DATABASE_URL / DATABASE_URL 或连不上库时整模块跳过，并在 skip 原因中标明。
有库时：跑 alembic upgrade（若需）后验证 runs / signals / messages 双读写。
"""

from __future__ import annotations

import os
import subprocess
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def _db_url() -> str | None:
    return (os.environ.get("LUCKYCAT_DATABASE_URL") or os.environ.get("DATABASE_URL") or "").strip() or None


def _can_connect() -> bool:
    url = _db_url()
    if not url:
        return False
    try:
        from sqlalchemy import create_engine, text

        eng = create_engine(url, pool_pre_ping=True)
        with eng.connect() as conn:
            conn.execute(text("SELECT 1"))
        eng.dispose()
        return True
    except Exception:  # noqa: BLE001
        return False


_SKIP_REASON = (
    "no Postgres: set LUCKYCAT_DATABASE_URL or DATABASE_URL to a reachable test DB "
    "(e.g. docker compose -f deploy/postgres/docker-compose.yml up -d)"
)

_HAS_DB = _can_connect()


@unittest.skipUnless(_HAS_DB, _SKIP_REASON)
class TestPostgresPersist(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        env = os.environ.copy()
        env["PYTHONPATH"] = str(REPO / "src") + os.pathsep + env.get("PYTHONPATH", "")
        r = subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"],
            cwd=str(REPO),
            env=env,
            capture_output=True,
            text=True,
        )
        if r.returncode != 0:
            raise unittest.SkipTest(f"alembic upgrade failed: {r.stderr or r.stdout}")

        # 强制双写关文件、只用 DB，便于断言
        os.environ["LUCKYCAT_DUAL_WRITE"] = "false"
        os.environ["LUCKYCAT_DB"] = "true"
        from luckycat.db.engine import reset_engine

        reset_engine()

    def test_run_and_signal_roundtrip(self) -> None:
        from luckycat.db.engine import reset_engine
        from luckycat.run_store import RunRecorder, load_run, list_runs, append_message, list_messages
        from luckycat.db.safe import db_write
        from luckycat.db import repos as db_repos

        reset_engine()
        rec = RunRecorder(source="test", conversation_id="conv-test-db", as_of="2099-01-01", mode="dry_run")
        rec.emit_step({"step": "hello", "status": "start", "label": "单元测试"})
        rec.begin_llm_call(step="judge", system_prompt="sys", user_prompt="user", model="test-model")
        rec.emit_llm_delta({"seq": 1, "type": "content_delta", "text": "hi", "step": "judge"})
        rec.emit_llm_delta({"seq": 1, "type": "done", "text": "", "step": "judge", "elapsed_ms": 12})
        rec.save_node_snapshot("600519.SH", {"action": "持有"})
        rec.finish(status="done")

        bundle = load_run(rec.run_id)
        self.assertEqual(bundle["meta"]["run_id"], rec.run_id)
        self.assertTrue(any(s.get("step") == "hello" for s in bundle["steps"]))
        self.assertIn("600519_SH", bundle["nodes"])
        self.assertTrue(bundle["llm"])

        listed = list_runs(limit=10, conversation_id="conv-test-db")
        self.assertTrue(any(x.get("run_id") == rec.run_id for x in listed))

        append_message("conv-test-db", role="user", content="ping", run_id=rec.run_id)
        append_message("conv-test-db", role="assistant", content="pong", run_id=rec.run_id)
        msgs = list_messages("conv-test-db", limit=50)
        self.assertGreaterEqual(len(msgs), 2)
        self.assertEqual(msgs[-1]["content"], "pong")

        db_write(
            lambda s: db_repos.upsert_signal(
                s,
                code="600519.SH",
                as_of="2099-01-01",
                payload={"code": "600519.SH", "as_of": "2099-01-01", "action": "持有", "run_id": rec.run_id},
            )
        )
        from luckycat.board_view import load_signals

        packed = load_signals("2099-01-01")
        self.assertIn("600519.SH", packed["signals"])
        self.assertEqual(packed["signals"]["600519.SH"]["action"], "持有")

    def test_secret_scrubbed_in_meta(self) -> None:
        from luckycat.db.engine import session_scope
        from luckycat.db import repos as db_repos

        with session_scope() as s:
            db_repos.upsert_run_meta(
                s,
                {
                    "run_id": "20990101-000000-scrub01",
                    "status": "done",
                    "api_key": "should-not-persist",
                    "nested": {"LLM_API_KEY": "nope"},
                },
            )
            bundle = db_repos.load_run_bundle(s, "20990101-000000-scrub01")
        self.assertIsNotNone(bundle)
        meta = bundle["meta"]  # type: ignore[index]
        self.assertEqual(meta.get("api_key"), "[redacted]")
        self.assertEqual((meta.get("nested") or {}).get("LLM_API_KEY"), "[redacted]")


class TestDbConfigWithoutUrl(unittest.TestCase):
    def test_disabled_without_url(self) -> None:
        # 不依赖真实库：仅测开关逻辑
        old = {k: os.environ.pop(k, None) for k in ("DATABASE_URL", "LUCKYCAT_DATABASE_URL", "LUCKYCAT_DB")}
        try:
            from luckycat.db.config import db_enabled, database_url, dual_write_enabled

            self.assertIsNone(database_url())
            self.assertFalse(db_enabled())
            self.assertFalse(dual_write_enabled())
        finally:
            for k, v in old.items():
                if v is not None:
                    os.environ[k] = v


if __name__ == "__main__":
    unittest.main()
