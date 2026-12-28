"""看门狗进程逻辑 + 引擎 position 命令的单元测试。"""
import os
import tempfile
import unittest
from unittest import mock

from app.tools import restart_watchdog as wd


class WatchdogRunTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.req = os.path.join(self._tmp.name, "restart_request.txt")

    def tearDown(self):
        self._tmp.cleanup()

    def test_idle_exit_when_app_gone_and_no_request(self):
        spawns = []
        out = wd.run_watchdog(
            1234, ".", request_path=self.req,
            is_alive=lambda pid: False, terminate=lambda pid: None,
            spawn=lambda: spawns.append(1), poll_interval=0.001, max_loops=5,
        )
        self.assertEqual(out, "idle_exit")
        self.assertEqual(spawns, [])

    def test_timeout_without_request(self):
        out = wd.run_watchdog(
            99, ".", request_path=self.req,
            is_alive=lambda pid: True, terminate=lambda pid: None,
            spawn=lambda: 1, poll_interval=0.001, max_loops=3,
        )
        self.assertEqual(out, "timeout")

    def test_restart_waits_for_app_exit_then_spawns(self):
        with open(self.req, "w", encoding="utf-8") as fh:
            fh.write("引擎连续启动失败")
        checks = {"n": 0, "spawn": 0, "terminate": 0}

        def is_alive(pid):
            checks["n"] += 1
            return checks["n"] <= 2  # 前两次存活，之后已退出

        def spawn():
            checks["spawn"] += 1
            return 42

        out = wd.run_watchdog(
            99, ".", request_path=self.req, is_alive=is_alive,
            terminate=lambda pid: checks.__setitem__("terminate", checks["terminate"] + 1),
            spawn=spawn, poll_interval=0.001,
        )
        self.assertEqual(out, "restarted")
        self.assertEqual(checks["spawn"], 1)
        self.assertEqual(checks["terminate"], 0)  # 正常退出，无需强杀
        self.assertFalse(os.path.exists(self.req))  # 请求文件已清理

    def test_terminates_stuck_app_then_spawns(self):
        with open(self.req, "w", encoding="utf-8") as fh:
            fh.write("x")
        state = {"alive": True, "terminated": False}
        spawns = []

        def is_alive(pid):
            return state["alive"]

        def terminate(pid):
            state["terminated"] = True
            state["alive"] = False

        out = wd.run_watchdog(
            99, ".", request_path=self.req, is_alive=is_alive, terminate=terminate,
            spawn=lambda: spawns.append(1) or 7, wait_exit_sec=0.15, poll_interval=0.001,
        )
        self.assertEqual(out, "restarted")
        self.assertTrue(state["terminated"])
        self.assertEqual(len(spawns), 1)
        self.assertFalse(os.path.exists(self.req))

    def test_spawn_failure_propagates(self):
        with open(self.req, "w", encoding="utf-8") as fh:
            fh.write("x")

        def bad_spawn():
            raise OSError("boom")

        with self.assertRaises(OSError):
            wd.run_watchdog(
                99, ".", request_path=self.req, is_alive=lambda pid: False,
                terminate=lambda pid: None, spawn=bad_spawn, wait_exit_sec=0.05,
            )
        self.assertFalse(os.path.exists(self.req))  # 失败前已清理请求文件


class SpawnNewAppTests(unittest.TestCase):
    """新助手拉起失败（秒退 exit=5）时换解释器候选重试。"""

    def test_retries_after_early_exit_and_succeeds(self):
        calls = []

        def fake_spawn_once(exe):
            calls.append(exe)
            if len(calls) == 1:
                return 111, 5   # 第一次秒退
            return 222, None    # 第二次存活

        logs = []
        with mock.patch.object(wd, "log", side_effect=logs.append):
            pid = wd.spawn_new_app(".", attempts=3, retry_delay=0.0, spawn_once=fake_spawn_once)
        self.assertEqual(pid, 222)
        self.assertEqual(len(calls), 2)
        self.assertTrue(any("exited early" in m and "exit=5" in m for m in logs))
        self.assertTrue(any("spawned app alive: pid=222" in m for m in logs))

    def test_returns_last_pid_when_all_attempts_fail(self):
        calls = []

        def fake_spawn_once(exe):
            calls.append(exe)
            return 700 + len(calls), 5

        logs = []
        with mock.patch.object(wd, "log", side_effect=logs.append):
            pid = wd.spawn_new_app(".", attempts=3, retry_delay=0.0, spawn_once=fake_spawn_once)
        self.assertEqual(pid, 703)
        self.assertEqual(len(calls), 3)
        self.assertTrue(any("spawn failed after 3 attempts" in m for m in logs))

    def test_candidates_alternate_between_pythonw_and_python(self):
        root = tempfile.mkdtemp()
        try:
            scripts = os.path.join(root, ".venv", "Scripts")
            os.makedirs(scripts)
            for name in ("pythonw.exe", "python.exe"):
                open(os.path.join(scripts, name), "wb").close()
            cands = wd._python_candidates(root)
            self.assertEqual([os.path.basename(c) for c in cands], ["pythonw.exe", "python.exe"])
        finally:
            import shutil
            shutil.rmtree(root, ignore_errors=True)

    def test_candidates_fallback_to_current_interpreter(self):
        self.assertEqual(wd._python_candidates(os.path.join(tempfile.gettempdir(), "nonexistent-chess-root")),
                         [wd.sys.executable])


class PositionCommandTests(unittest.TestCase):
    def test_position_ignores_moves(self):
        from app.chess.engine import ChessEngine

        eng = ChessEngine(engine_path="/nonexistent/pikafish.exe")
        sent = []
        eng._send_command = lambda cmd: sent.append(cmd) or True
        fen = "rnbakabnr/9/1c5c1/p1p1p1p1p/9/9/P1P1P1P1P/1C5C1/9/RNBAKABNR w"
        eng._position(fen, use_startpos=False, moves="a0a5 h9g7")
        self.assertEqual(sent, [f"position fen {fen}"])
        self.assertNotIn("moves", sent[0])

    def test_position_startpos_ignores_moves(self):
        from app.chess.engine import ChessEngine

        eng = ChessEngine(engine_path="/nonexistent/pikafish.exe")
        sent = []
        eng._send_command = lambda cmd: sent.append(cmd) or True
        eng._position("", use_startpos=True, moves="a0a1")
        self.assertEqual(sent, ["position startpos"])


if __name__ == "__main__":
    unittest.main()
