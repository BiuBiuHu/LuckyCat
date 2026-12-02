"""流水线运行锁：正常结束 / 异常 / cancel 都必须清 running。"""

from __future__ import annotations

import unittest

from luckycat.run_lock import PipelineRunLock


class TestPipelineRunLock(unittest.TestCase):
    def test_acquire_release_clears_running(self):
        lock = PipelineRunLock()
        gen = lock.acquire()
        self.assertTrue(lock.running)
        lock.release(gen)
        self.assertFalse(lock.running)

    def test_release_after_error_path(self):
        lock = PipelineRunLock()
        gen = lock.acquire()
        try:
            raise RuntimeError("boom")
        except RuntimeError as e:
            lock.set_error(str(e))
        finally:
            lock.release(gen)
        self.assertFalse(lock.running)
        self.assertEqual(lock.last_error, "boom")

    def test_double_acquire_rejected(self):
        lock = PipelineRunLock()
        lock.acquire()
        with self.assertRaises(RuntimeError):
            lock.acquire()
        lock.force_release()
        self.assertFalse(lock.running)
        # 清锁后可再 acquire
        gen2 = lock.acquire()
        lock.release(gen2)
        self.assertFalse(lock.running)

    def test_cancel_and_unlock_clears_running_not_only_flag(self):
        lock = PipelineRunLock()
        gen = lock.acquire()
        self.assertTrue(lock.running)
        out = lock.cancel_and_unlock("cid-1")
        self.assertFalse(lock.running)
        self.assertTrue(out["cancel_requested"])
        self.assertTrue(lock.is_cancelled("cid-1"))
        # 旧 generation 的 release 不能把锁“复活”或干扰新任务
        lock.release(gen)
        self.assertFalse(lock.running)
        gen2 = lock.acquire()
        self.assertTrue(lock.running)
        lock.release(gen2)
        self.assertFalse(lock.running)

    def test_stale_release_does_not_clear_new_owner(self):
        lock = PipelineRunLock()
        old = lock.acquire()
        lock.force_release()
        new = lock.acquire()
        lock.release(old)  # stale
        self.assertTrue(lock.running)
        lock.release(new)
        self.assertFalse(lock.running)

    def test_force_release_sets_optional_error(self):
        lock = PipelineRunLock()
        lock.acquire()
        lock.force_release(error="operator cleared")
        self.assertFalse(lock.running)
        self.assertEqual(lock.last_error, "operator cleared")


class TestChatCancelClearsRunning(unittest.TestCase):
    """FastAPI cancel 路径必须 force 清 running（回归：曾只标 conversation）。"""

    def setUp(self):
        from luckycat import run_lock as rl

        self._orig = rl.pipeline_lock
        self.lock = PipelineRunLock()
        rl.pipeline_lock = self.lock
        # main 模块在 import 时绑定了 pipeline_lock 名
        import app.main as main

        self.main = main
        self._main_orig = main.pipeline_lock
        main.pipeline_lock = self.lock

    def tearDown(self):
        from luckycat import run_lock as rl

        rl.pipeline_lock = self._orig
        self.main.pipeline_lock = self._main_orig

    def test_cancel_endpoint_clears_global_running(self):
        from fastapi.testclient import TestClient

        self.lock.acquire()
        self.assertTrue(self.lock.running)
        client = TestClient(self.main.app)
        r = client.post("/api/chat/cancel", json={"conversation_id": "c-abc"})
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertTrue(body.get("ok"))
        self.assertTrue(body.get("cancel_requested"))
        self.assertFalse(body.get("running"))
        self.assertFalse(self.lock.running)
        self.assertTrue(self.lock.is_cancelled("c-abc"))


if __name__ == "__main__":
    unittest.main()
