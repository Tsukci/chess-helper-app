"""引擎不可恢复时自动重启助手的自愈逻辑测试。"""
import os
import tempfile
import unittest

from app.chess import context as context_mod
from app.chess.context import (
    APP_RESTART_COOLDOWN_SEC,
    consume_app_restart_request,
    request_app_restart,
    reset_app_restart_state_for_tests,
)
from app.chess.engine import ChessEngine, RESTART_AFTER_START_FAILURES


class AppRestartRequestTests(unittest.TestCase):
    def setUp(self):
        reset_app_restart_state_for_tests()
        self._tmp = tempfile.TemporaryDirectory()
        self._marker = os.path.join(self._tmp.name, "last_app_restart.txt")
        self._orig_marker = context_mod._restart_marker_path
        context_mod._restart_marker_path = lambda: self._marker

    def tearDown(self):
        context_mod._restart_marker_path = self._orig_marker
        self._tmp.cleanup()
        reset_app_restart_state_for_tests()

    def test_none_when_no_request(self):
        self.assertIsNone(consume_app_restart_request())

    def test_request_then_consume_once(self):
        self.assertTrue(request_app_restart("引擎启动失败"))
        self.assertEqual(consume_app_restart_request(), "引擎启动失败")
        self.assertIsNone(consume_app_restart_request())

    def test_repeated_request_while_pending_is_idempotent(self):
        self.assertTrue(request_app_restart("第一次"))
        self.assertTrue(request_app_restart("第二次"))
        self.assertEqual(consume_app_restart_request(), "第一次")
        self.assertIsNone(consume_app_restart_request())

    def test_cooldown_blocks_second_request(self):
        self.assertTrue(request_app_restart("第一次"))
        consume_app_restart_request()
        # 冷却期内（同一进程内刚请求过）不再接受
        self.assertFalse(request_app_restart("马上又来"))
        self.assertIsNone(consume_app_restart_request())

    def test_cooldown_uses_marker_file_across_processes(self):
        # 模拟上一个进程刚重启过：marker 文件时间戳就是现在
        with open(self._marker, "w", encoding="utf-8") as fh:
            import time
            fh.write(f"{time.time():.0f}")
        self.assertFalse(request_app_restart("新进程里立刻又失败"))
        # 把 marker 调到冷却期之外后允许
        import time
        with open(self._marker, "w", encoding="utf-8") as fh:
            fh.write(f"{time.time() - APP_RESTART_COOLDOWN_SEC - 5:.0f}")
        self.assertTrue(request_app_restart("冷却期外"))
        self.assertEqual(consume_app_restart_request(), "冷却期外")

    def test_write_and_clear_restart_request(self):
        path = os.path.join(self._tmp.name, "restart_request.txt")
        orig = context_mod.restart_request_path
        context_mod.restart_request_path = lambda: path
        try:
            self.assertTrue(context_mod.write_restart_request("原因A"))
            self.assertTrue(os.path.exists(path))
            with open(path, "r", encoding="utf-8") as fh:
                self.assertEqual(fh.read(), "原因A")
            context_mod.clear_restart_request()
            self.assertFalse(os.path.exists(path))
            context_mod.clear_restart_request()  # 幂等：文件不存在也不报错
        finally:
            context_mod.restart_request_path = orig


class EngineRestartTriggerTests(unittest.TestCase):
    def setUp(self):
        reset_app_restart_state_for_tests()
        self._tmp = tempfile.TemporaryDirectory()
        self._marker = os.path.join(self._tmp.name, "last_app_restart.txt")
        self._orig_marker = context_mod._restart_marker_path
        context_mod._restart_marker_path = lambda: self._marker
        self._orig_exists = os.path.exists

    def tearDown(self):
        context_mod._restart_marker_path = self._orig_marker
        os.path.exists = self._orig_exists
        self._tmp.cleanup()
        reset_app_restart_state_for_tests()

    def _engine(self, path="/fake/pikafish.exe"):
        eng = ChessEngine(engine_path=path)
        return eng

    def test_no_restart_before_threshold(self):
        eng = self._engine()
        eng._ever_started = True
        eng._consecutive_start_failures = RESTART_AFTER_START_FAILURES - 1
        self.assertFalse(eng._maybe_request_app_restart())
        self.assertIsNone(consume_app_restart_request())

    def test_no_restart_if_never_started(self):
        # 引擎一次都没成功过（例如文件坏了）→ 不应请求重启，避免重启风暴
        eng = self._engine()
        eng._ever_started = False
        eng._consecutive_start_failures = RESTART_AFTER_START_FAILURES
        os.path.exists = lambda p: True
        self.assertFalse(eng._maybe_request_app_restart())
        self.assertIsNone(consume_app_restart_request())

    def test_no_restart_if_engine_file_missing(self):
        eng = self._engine()
        eng._ever_started = True
        eng._consecutive_start_failures = RESTART_AFTER_START_FAILURES
        os.path.exists = lambda p: False
        self.assertFalse(eng._maybe_request_app_restart())
        self.assertIsNone(consume_app_restart_request())

    def test_requests_restart_after_repeated_failures(self):
        eng = self._engine()
        eng._ever_started = True
        eng._consecutive_start_failures = RESTART_AFTER_START_FAILURES
        os.path.exists = lambda p: True
        self.assertTrue(eng._maybe_request_app_restart())
        reason = consume_app_restart_request()
        self.assertIsNotNone(reason)
        self.assertIn("启动失败", reason)


if __name__ == "__main__":
    unittest.main()
