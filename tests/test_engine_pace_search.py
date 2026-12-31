"""一次搜索完成「探测难度 + 正式思考」（ChessEngine.analyze_with_pace）的离线测试。

用假引擎队列模拟 Pikafish 输出，不依赖真实引擎进程。
"""
import os
import queue
import sys
import threading
import time
import types
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.chess.engine import ChessEngine

PROBE_LINES = [
    "info depth 10 seldepth 12 multipv 1 score cp 120 pv h2e2 h9g7",
    "info depth 10 seldepth 12 multipv 2 score cp 40 pv h0g2 h9g7",
    "info depth 10 seldepth 12 multipv 3 score cp 20 pv b2e2 h9g7",
]
FEN = "rnbakabnr/9/1c5c1/p1p1p1p1p/9/9/P1P1P1P1P/1C5C1/9/RNBAKABNR"


class _FakeEngine(ChessEngine):
    """最小假引擎：记录命令，go 时吐出预置 info 行，stop 时吐 bestmove。"""

    def __init__(self, info_lines=PROBE_LINES, bestmove="bestmove h2e2 ponder h9g7",
                 early_bestmove=None, eof_on_go=0):
        super().__init__(engine_path="dummy.exe")
        self.sent = []
        self.plan_calls = []
        self.alive_checks = 0
        self.process = types.SimpleNamespace(poll=lambda: None, returncode=None)
        self._eof_event = threading.Event()
        self._line_queue = queue.Queue()
        self.is_initialized = True
        self._info_lines = list(info_lines)
        self._bestmove = bestmove
        self._early_bestmove = early_bestmove
        self._eof_on_go = int(eof_on_go)
        self._go_count = 0

    def _send_command(self, command):
        self.sent.append(command)
        if command.startswith("go"):
            self._go_count += 1
            for line in self._info_lines:
                self._line_queue.put(line)
            if self._early_bestmove:
                self._line_queue.put(self._early_bestmove)
            if self._go_count <= self._eof_on_go:
                self._eof_event.set()
                self._line_queue.put(None)
        elif command == "stop":
            if self._bestmove:
                self._line_queue.put(self._bestmove)
        return True

    def _ensure_alive(self):
        self.alive_checks += 1
        return True

    def new_game(self):
        self.sent.append("ucinewgame")


class AnalyzeWithPaceTests(unittest.TestCase):
    def test_probe_and_think_share_one_search(self):
        eng = _FakeEngine()

        def plan(probe):
            eng.plan_calls.append(probe)
            return 80

        t0 = time.monotonic()
        res = eng.analyze_with_pace(
            FEN, True, use_startpos=False, probe_ms=25, multipv=3,
            max_ms=500, plan=plan,
        )
        elapsed_wall = (time.monotonic() - t0) * 1000

        # 探测信息在搜索中途解析出来，gap = 120-40 = 80
        self.assertEqual(len(eng.plan_calls), 1)
        self.assertEqual(eng.plan_calls[0]["lines"], 3)
        self.assertEqual(eng.plan_calls[0]["gap"], 80)
        # 只发了一次 go，movetime 用最大预算；计划时间到了才发 stop
        go_cmds = [c for c in eng.sent if c.startswith("go ")]
        self.assertEqual(go_cmds, ["go movetime 500"])
        self.assertEqual(res["move"], "h2e2")
        self.assertEqual(res["pvs"], ["h2e2", "h0g2", "b2e2"])
        self.assertEqual(res["think_ms"], 80)
        # 实际耗时 ≈ 计划时间（而不是 探测 + 计划）
        self.assertGreaterEqual(elapsed_wall, 55)
        self.assertLess(elapsed_wall, 450)
        # MultiPV 先设为探测档，结束时恢复为 1
        self.assertIn("setoption name MultiPV value 3", eng.sent)
        self.assertEqual(eng.sent[-1], "setoption name MultiPV value 1")
        self.assertFalse(res["aborted"])
        self.assertFalse(res["unsupported"])

    def test_early_bestmove_skips_plan(self):
        eng = _FakeEngine(early_bestmove="bestmove b2e2")
        res = eng.analyze_with_pace(
            FEN, True, use_startpos=False, probe_ms=500, multipv=3,
            max_ms=500, plan=lambda probe: self.fail("不应调用 plan"),
        )
        self.assertEqual(res["move"], "b2e2")
        self.assertIsNone(res["probe"])
        self.assertEqual(res["think_ms"], res["elapsed_ms"])
        self.assertLess(res["elapsed_ms"], 300)

    def test_abort_skips_search(self):
        eng = _FakeEngine()
        res = eng.analyze_with_pace(
            FEN, True, use_startpos=False, probe_ms=20, multipv=3,
            max_ms=500, plan=lambda p: 60, abort_check=lambda: True,
        )
        self.assertTrue(res["aborted"])
        self.assertEqual(res["move"], "")
        self.assertEqual([c for c in eng.sent if c.startswith("go ")], [])

    def test_unsupported_position_is_flagged(self):
        eng = _FakeEngine(info_lines=[
            "info string CRITICAL ERROR: Unsupported position. King can be captured."
        ], bestmove="bestmove h2e2")
        res = eng.analyze_with_pace(
            FEN, True, use_startpos=False, probe_ms=10, multipv=3,
            max_ms=60, plan=lambda p: 30,
        )
        self.assertTrue(res["unsupported"])
        self.assertEqual(res["move"], "")

    def test_engine_death_retries_once(self):
        eng = _FakeEngine(info_lines=[], bestmove="", eof_on_go=5)
        res = eng.analyze_with_pace(
            FEN, True, use_startpos=False, probe_ms=10, multipv=3,
            max_ms=60, plan=lambda p: 30,
        )
        self.assertTrue(res["engine_died"])
        self.assertEqual(res["move"], "")
        # 外层包装会 ensure_alive 后重试一次：共 2 次 go
        self.assertEqual(eng._go_count, 2)


if __name__ == "__main__":
    unittest.main()
