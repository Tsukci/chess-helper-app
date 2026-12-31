import os
import sys
import threading
import time
import unittest
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.chess import processor as processor_mod
from app.chess.message import MessageType
from app.chess.message_bus import message_bus
from app.chess.processor import ChessProcess
from app.tools import utils


class TestFenPlausible(unittest.TestCase):
    def test_valid_start_and_simple_positions(self):
        self.assertTrue(ChessProcess._fen_plausible(
            "rnbakabnr/9/1c5c1/p1p1p1p1p/9/9/P1P1P1P1P/1C5C1/9/RNBAKABNR"))
        self.assertTrue(ChessProcess._fen_plausible("3k5/9/9/9/9/9/9/9/9/4K4"))

    def test_rejects_missing_king_or_bad_row_width(self):
        self.assertFalse(ChessProcess._fen_plausible(
            "3k5/9/9/9/9/9/9/9/9/9"))          # 缺红帅
        self.assertFalse(ChessProcess._fen_plausible(
            "3k5/8/9/9/9/9/9/9/9/4K4"))        # 行宽不是 9
        self.assertFalse(ChessProcess._fen_plausible("not a fen"))

    def test_rejects_pawn_on_back_rank_and_facing_kings(self):
        self.assertFalse(ChessProcess._fen_plausible("3k5/9/9/9/9/9/9/9/9/P3K4"))
        self.assertFalse(ChessProcess._fen_plausible("3k5/9/9/9/9/9/9/9/9/3K5"))

    def test_rejects_too_many_rooks(self):
        # 三个黑车
        self.assertFalse(ChessProcess._fen_plausible("r1rk5/9/9/9/9/9/9/9/9/r3K4"))


def _start_rows():
    rows = ["rnbakabnr", ".........", ".c.....c.", "p.p.p.p.p", ".........",
            ".........", "P.P.P.P.P", ".C.....C.", ".........", "RNBAKABNR"]
    return [list(r.replace(".", "-")) for r in rows]


class _FakeChecker:
    START_RED = _start_rows()
    side_flipped = False
    is_red = False
    last_fen_str = None
    last_board_array_for_engine = None


class _FakeEngine:
    def __init__(self):
        self.calls = []
        self.done = threading.Event()

    def get_bestmove(self, fen, side, callback=None, **kwargs):
        self.calls.append({"fen": fen, "side": side, **kwargs})
        self.done.set()
        return "", "", []

    def stop_analysis(self):
        pass


class TestEnginePositionInput(unittest.TestCase):
    """引擎必须拿到「当前局面」的裸 FEN，而不是 anchor + 被忽略的历史 moves。"""

    def _run(self, board, fen_str, moves, base_fen=None):
        proc = ChessProcess.__new__(ChessProcess)
        engine = _FakeEngine()
        proc.checker = _FakeChecker()
        proc.engine = engine
        proc.history = None
        if base_fen is None and board is not None:
            base_fen = utils.convert_array_to_fen(_FakeChecker.START_RED, True)[0]
        proc.context = SimpleNamespace(base_fen=base_fen)
        proc._analysis_seq = 0
        proc.recognizer = None
        state = SimpleNamespace(board_array=board, board_status=SimpleNamespace(is_new_game=False))
        proc._get_engine_move(fen_str, moves, state, None)
        self.assertTrue(engine.done.wait(3.0))
        return engine.calls[0]

    def test_current_position_fen_is_passed_instead_of_anchor(self):
        # 黑方视角的初始棋盘：红方在上（大写）、黑方在下（小写）
        board = [list(r.replace(".", "-")) for r in
                 ["RNBAKABNR", ".........", ".C.....C.", "P.P.P.P.P", ".........",
                  ".........", "p.p.p.p.p", ".c.....c.", ".........", "rnbakabnr"]]
        # 红方炮二平五之后的局面（黑方行棋），历史里带 h2e2
        board[2][7] = "-"
        board[2][4] = "C"
        current_fen, _ = utils.convert_array_to_fen(board, False)
        start_fen = utils.convert_array_to_fen(_FakeChecker.START_RED, True)[0]
        self.assertEqual(current_fen, "rnbakabnr/9/1c5c1/p1p1p1p1p/9/9/P1P1P1P1P/4C2C1/9/RNBAKABNR")
        call = self._run(board, current_fen, "h2e2")
        self.assertFalse(call["use_startpos"])
        self.assertEqual(call["fen"], current_fen)
        self.assertNotEqual(call["fen"], start_fen)
        self.assertIsNone(call["moves"])
        self.assertFalse(call["side"])

    def test_empty_fen_falls_back_to_full_start_fen_not_startpos_command(self):
        # 无当前 FEN、无 base_fen：也送完整开局 FEN（按 is_red 追加 w/b），不能只发 position startpos
        call = self._run(None, "", None, base_fen=None)
        self.assertFalse(call["use_startpos"])
        self.assertEqual(call["fen"], utils.convert_array_to_fen(_FakeChecker.START_RED, True)[0])


class TestStabilityGate(unittest.TestCase):
    """引擎分析前的局面稳定闸门（原始识别帧跟踪）。"""

    def setUp(self):
        processor_mod.reset_stability()
        self.addCleanup(processor_mod.reset_stability)

    def test_no_frames_passes_immediately(self):
        # 跟踪器没有任何帧（未运行识别/离线测试）→ 直接放行，不阻塞分析
        started = time.monotonic()
        self.assertTrue(processor_mod.wait_for_board_stable(_start_rows(), timeout=1.0))
        self.assertLess(time.monotonic() - started, 0.2)

    def test_requires_consecutive_frames_and_duration(self):
        board = _start_rows()
        t0 = time.time() - 0.8
        processor_mod.update_stability(board, t0)
        # 只有 1 帧：等一小段时间也确认不了
        self.assertFalse(processor_mod.wait_for_board_stable(board, min_frames=3, min_sec=0.42, timeout=0.08))
        # 补足连续 3 帧（时间跨度已 >0.42s）→ 立即确认
        processor_mod.update_stability(board, t0 + 0.1)
        processor_mod.update_stability(board, t0 + 0.2)
        self.assertTrue(processor_mod.wait_for_board_stable(board, min_frames=3, min_sec=0.42, timeout=0.1))
        st = processor_mod.get_stable_board_state()
        self.assertEqual(st["frames"], 3)
        self.assertEqual(st["board"], board)
        self.assertTrue(st["fresh"])

    def test_other_board_does_not_confirm_snapshot(self):
        board = _start_rows()
        other = [row[:] for row in board]
        other[0][0] = "-"
        t0 = time.time() - 1.0
        for i in range(5):
            processor_mod.update_stability(other, t0 + i * 0.1)
        self.assertFalse(processor_mod.wait_for_board_stable(board, min_frames=3, min_sec=0.3, timeout=0.12))
        self.assertTrue(processor_mod.wait_for_board_stable(other, min_frames=3, min_sec=0.3, timeout=0.1))

    def test_changing_board_resets_frames(self):
        board = _start_rows()
        other = [row[:] for row in board]
        other[0][0] = "-"
        t0 = time.time() - 1.0
        processor_mod.update_stability(board, t0)
        processor_mod.update_stability(board, t0 + 0.05)
        processor_mod.update_stability(other, t0 + 0.1)  # 画面变了 → 重新计数
        st = processor_mod.get_stable_board_state()
        self.assertEqual(st["frames"], 1)
        self.assertEqual(st["board"], other)

    def test_nanosecond_capture_timestamps_are_normalized(self):
        # 截图时间戳是 time.time_ns()（纳秒）；若直接与 time.time() 相减，
        # seconds 会是巨大负数，稳定闸门每次都会超时（实局复测发现）。
        board = _start_rows()
        t0_ns = time.time_ns() - int(0.5 * 1e9)
        processor_mod.update_stability(board, t0_ns)
        processor_mod.update_stability(board, t0_ns + int(0.1 * 1e9))
        processor_mod.update_stability(board, t0_ns + int(0.2 * 1e9))
        st = processor_mod.get_stable_board_state()
        self.assertEqual(st["frames"], 3)
        self.assertGreater(st["seconds"], 0.4)
        self.assertLess(st["seconds"], 2.0)
        self.assertTrue(st["fresh"])
        self.assertTrue(processor_mod.wait_for_board_stable(board, min_frames=3, min_sec=0.42, timeout=0.1))


class TestRetryThrottle(unittest.TestCase):
    """非法帧风暴时 RETRY_CAPTURE 必须节流，否则重试线程积压会形成死循环。"""

    def setUp(self):
        processor_mod._RETRY_STATE["last"] = 0.0
        self.addCleanup(lambda: processor_mod._RETRY_STATE.__setitem__("last", 0.0))

    def test_repeated_requests_are_throttled(self):
        published = []
        orig = message_bus.publish
        message_bus.publish = lambda msg: published.append(msg)
        self.addCleanup(lambda: setattr(message_bus, "publish", orig))

        self.assertTrue(processor_mod.request_retry_capture("非法将帅数量"))
        self.assertFalse(processor_mod.request_retry_capture("非法将帅数量"))
        self.assertFalse(processor_mod.request_retry_capture("非法将帅数量"))
        retry = [m for m in published if m.type == MessageType.RETRY_CAPTURE]
        self.assertEqual(len(retry), 1)

    def test_request_allowed_again_after_gap(self):
        published = []
        orig = message_bus.publish
        message_bus.publish = lambda msg: published.append(msg)
        self.addCleanup(lambda: setattr(message_bus, "publish", orig))

        processor_mod.RETRY_PUBLISH_GAP_SEC = 0.0
        self.addCleanup(lambda: setattr(processor_mod, "RETRY_PUBLISH_GAP_SEC", 1.5))
        self.assertTrue(processor_mod.request_retry_capture("a"))
        self.assertTrue(processor_mod.request_retry_capture("b"))
        self.assertEqual(len(published), 2)


class _ProbeEngine:
    """带难度探测的假引擎：记录 get_bestmove 的 movetime_ms 并返回合法着法。"""

    def __init__(self, probe, move="h2e2"):
        self.probe = probe
        self.move = move
        self.calls = []
        self.probe_calls = []
        self.done = threading.Event()

    def probe_position(self, fen, side, **kwargs):
        self.probe_calls.append({"fen": fen, "side": side, **kwargs})
        return dict(self.probe)

    def get_bestmove(self, fen, side, callback=None, **kwargs):
        self.calls.append({"fen": fen, "side": side, **kwargs})
        self.done.set()
        return self.move, fen, []

    def stop_analysis(self):
        pass


class TestAdaptiveThinkingInProcessor(unittest.TestCase):
    """processor 按探测难度决定思考时间，并把难度传给自动走子。"""

    def setUp(self):
        processor_mod.reset_stability()
        processor_mod.reset_illegal_storm()
        self.addCleanup(processor_mod.reset_stability)
        self.addCleanup(processor_mod.reset_illegal_storm)
        self.published = []
        orig = message_bus.publish
        message_bus.publish = lambda msg: self.published.append(msg)
        self.addCleanup(setattr, message_bus, "publish", orig)

    def _run(self, probe, *, forced_sync=False):
        self.published.clear()
        board = _start_rows()
        fen, _ = utils.convert_array_to_fen(board, True)
        checker = _FakeChecker()
        checker.is_red = True
        checker.side_flipped = False
        checker.in_settlement_screen = False
        checker.last_pvs = None
        engine = _ProbeEngine(probe)
        proc = ChessProcess.__new__(ChessProcess)
        proc.checker = checker
        proc.engine = engine
        proc.history = SimpleNamespace(clear=lambda: None, get_moves_str=lambda: "")
        proc.context = SimpleNamespace(
            base_fen=None,
            get_engine_params=lambda: {"depth": "20", "goParam": "depth", "movetime": "3000"},
        )
        proc._analysis_seq = 0
        proc.recognizer = None
        state = SimpleNamespace(board_array=board, board_status=SimpleNamespace(is_new_game=False))
        proc._get_engine_move(fen, "", state, None, forced_sync=forced_sync)
        self.assertTrue(engine.done.wait(3.0))
        deadline = time.time() + 2.0
        move_msg = None
        while time.time() < deadline:
            for msg in self.published:
                if msg.type == MessageType.MOVE_CODE:
                    move_msg = msg
            if move_msg is not None:
                break
            time.sleep(0.01)
        return engine, move_msg, board

    def test_hard_position_thinks_longer_than_easy(self):
        easy_engine, easy_msg, _ = self._run({"lines": 3, "gap": 400})
        hard_engine, hard_msg, _ = self._run({"lines": 3, "gap": 5})
        easy_ms = easy_engine.calls[0]["movetime_ms"]
        hard_ms = hard_engine.calls[0]["movetime_ms"]
        # 开局（32 子）阶段系数 0.25：明显着法 ~1.7s，候选接近 ~2.6s，困难应更长
        self.assertLess(easy_ms, hard_ms)
        self.assertLessEqual(easy_ms, 2000)
        self.assertGreaterEqual(hard_ms, 2400)
        for msg in (easy_msg, hard_msg):
            self.assertIsNotNone(msg)
            self.assertEqual(msg.content, "h2e2")
            self.assertEqual(msg.kwargs["auto_execute"], True)
        self.assertLess(easy_msg.kwargs["difficulty"], hard_msg.kwargs["difficulty"])
        self.assertEqual(easy_msg.kwargs["think_ms"], easy_ms)
        self.assertEqual(hard_msg.kwargs["think_ms"], hard_ms)
        self.assertEqual(easy_msg.kwargs["confirm_sec"], 0.0)

    def test_forced_sync_requires_confirmation_and_probes(self):
        engine, msg, board = self._run({"lines": 1, "gap": None}, forced_sync=True)
        self.assertGreaterEqual(len(engine.probe_calls), 1)
        self.assertIsNotNone(msg)
        # 唯一应着 → 难度极低（但仍受 1.2s 下限约束）
        self.assertLessEqual(msg.kwargs["difficulty"], 0.05)
        self.assertGreaterEqual(engine.calls[0]["movetime_ms"], 1200)
        # 强制同步后的推荐要求自动走子点击前额外复核 1 秒
        self.assertEqual(msg.kwargs["confirm_sec"], processor_mod.FORCE_SYNC_STABLE_SEC)
        self.assertEqual(msg.kwargs["board_array"], board)

    def test_probe_failure_falls_back_to_default_difficulty(self):
        class _NoProbeEngine(_ProbeEngine):
            def probe_position(self, *a, **k):
                raise RuntimeError("probe boom")

        board = _start_rows()
        fen, _ = utils.convert_array_to_fen(board, True)
        checker = _FakeChecker()
        checker.is_red = True
        checker.in_settlement_screen = False
        checker.last_pvs = None
        engine = _NoProbeEngine({"lines": 3, "gap": 5})
        proc = ChessProcess.__new__(ChessProcess)
        proc.checker = checker
        proc.engine = engine
        proc.history = SimpleNamespace(clear=lambda: None, get_moves_str=lambda: "")
        proc.context = SimpleNamespace(base_fen=None, get_engine_params=lambda: {})
        proc._analysis_seq = 0
        proc.recognizer = None
        state = SimpleNamespace(board_array=board, board_status=SimpleNamespace(is_new_game=False))
        proc._get_engine_move(fen, "", state, None)
        self.assertTrue(engine.done.wait(3.0))
        # 探测异常不致命：仍按默认难度（0.5 × 开局系数 0.35）给出思考时间
        ms = engine.calls[0]["movetime_ms"]
        self.assertTrue(1200 <= ms <= 3500, ms)


class TestIllegalStormBecomesSettlement(unittest.TestCase):
    """结算屏仍在显示终局棋盘（将帅漏读）时，持久非法局面应转为结算锁存而不是无限风暴。"""

    def setUp(self):
        processor_mod.reset_illegal_storm()
        processor_mod.reset_stability()
        self.addCleanup(processor_mod.reset_illegal_storm)
        self.addCleanup(processor_mod.reset_stability)
        self.published = []
        orig = message_bus.publish
        message_bus.publish = lambda msg: self.published.append(msg)
        self.addCleanup(setattr, message_bus, "publish", orig)

    def test_persistent_illegal_board_enters_settlement(self):
        board = [list(r) for r in [".........", "...AKAB..", "..c.B...N", "P.....P.P",
                                   ".........", "pC..n....", "....c....", "....a....",
                                   ".........", "........."]]
        checker = _FakeChecker()
        checker.consecutive_drops = 0
        checker.in_settlement_screen = False
        checker.is_red = False
        proc = ChessProcess.__new__(ChessProcess)
        proc.checker = checker
        proc.recognizer = None
        proc.history = SimpleNamespace(clear=lambda: None, get_moves_str=lambda: "")
        proc.context = SimpleNamespace(base_fen=None, discard_before_timestamp=0.0)
        status = SimpleNamespace(
            message="非法将帅数量: 检测到0个将,1个帅",
            is_illegal_board=True, is_illegal_change=False,
            is_history_mismatch=False, is_multi_step=False, step_info={},
        )
        state = SimpleNamespace(board_array=board, board_status=status)

        # 模拟该非法候选已稳定 5 秒、风暴已持续远超阈值
        now = time.time()
        with processor_mod._ILLEGAL_LOCK:
            processor_mod._ILLEGAL_STATE["prev"] = [r[:] for r in board]
            processor_mod._ILLEGAL_STATE["same_since"] = now - 5.0
            processor_mod._ILLEGAL_STATE["storm_start"] = now - 10.0
        for _ in range(3):
            proc._handle_illegal_board(state)

        self.assertTrue(checker.in_settlement_screen)
        self.assertEqual(checker.consecutive_drops, 0)
        types = [m.type for m in self.published]
        self.assertIn(MessageType.NON_GAME_SCREEN, types)
        self.assertIn(MessageType.MOVE_TEXT, types)

    def _state_and_proc(self):
        board = [list(r) for r in [".........", "...AKAB..", "..c.B...N", "P.....P.P",
                                   ".........", "pC..n....", "....c....", "....a....",
                                   ".........", "........."]]
        checker = _FakeChecker()
        checker.consecutive_drops = 0
        checker.in_settlement_screen = False
        checker.is_red = False
        proc = ChessProcess.__new__(ChessProcess)
        proc.checker = checker
        proc.recognizer = None
        proc.history = SimpleNamespace(clear=lambda: None, get_moves_str=lambda: "")
        proc.context = SimpleNamespace(base_fen=None, discard_before_timestamp=0.0)
        status = SimpleNamespace(
            message="棋子P在位置(3,3)不合法",
            is_illegal_board=True, is_illegal_change=False,
            is_history_mismatch=False, is_multi_step=False, step_info={},
        )
        return proc, checker, SimpleNamespace(board_array=board, board_status=status)

    def test_stale_storm_from_previous_screen_does_not_settle_fresh_frames(self):
        """结算屏丢帧 30 s 后新开局第一帧残缺盘面：旧 storm_start 不能直接触发结算误判。"""
        proc, checker, state = self._state_and_proc()
        now = time.time()
        with processor_mod._ILLEGAL_LOCK:
            processor_mod._ILLEGAL_STATE.update(
                prev=None, same_since=0.0, storm_start=now - 60.0,
                last_log=0.0, last_seen=now - 30.0,
            )
        for _ in range(3):
            proc._handle_illegal_board(state)
        self.assertFalse(checker.in_settlement_screen)
        self.assertNotIn(MessageType.NON_GAME_SCREEN, [m.type for m in self.published])

        # 之后若非法帧真的连续持续 >3 秒（同一候选稳定），仍应正常锁存为结算
        with processor_mod._ILLEGAL_LOCK:
            processor_mod._ILLEGAL_STATE["storm_start"] = time.time() - 5.0
            processor_mod._ILLEGAL_STATE["same_since"] = time.time() - 5.0
            processor_mod._ILLEGAL_STATE["last_seen"] = time.time()
        proc._handle_illegal_board(state)
        self.assertTrue(checker.in_settlement_screen)
        self.assertIn(MessageType.NON_GAME_SCREEN, [m.type for m in self.published])


class TestCrossInstanceStaleInvalidation(unittest.TestCase):
    """ChessProcess 每结果新建实例时，新请求仍必须让旧请求的 is_stale() 立即失效。"""

    def test_second_request_aborts_first_across_instances(self):
        processor_mod.reset_stability()
        self.addCleanup(processor_mod.reset_stability)
        published = []
        orig_publish = message_bus.publish
        message_bus.publish = lambda msg: published.append(msg)
        self.addCleanup(setattr, message_bus, "publish", orig_publish)

        board1 = _start_rows()
        board2 = [row[:] for row in board1]
        board2[6][0] = "-"
        board2[5][0] = "P"
        fen1, _ = utils.convert_array_to_fen(board1, True)
        fen2, _ = utils.convert_array_to_fen(board2, True)
        checker = _FakeChecker()
        checker.is_red = True
        checker.in_settlement_screen = False
        checker.last_pvs = None

        state_lock = threading.Lock()
        shared = {"calls": 0, "first_started": threading.Event(),
                  "aborted_fens": [], "second_done": threading.Event()}

        class _Engine:
            def analyze_with_pace(self, fen, side, *, abort_check=None, **kwargs):
                with state_lock:
                    shared["calls"] += 1
                    idx = shared["calls"]
                if idx == 1:
                    shared["first_started"].set()
                    deadline = time.monotonic() + 2.0
                    while time.monotonic() < deadline:
                        if abort_check and abort_check():
                            shared["aborted_fens"].append(fen)
                            return {"move": "", "fen": fen, "pvs": [], "aborted": True}
                        time.sleep(0.01)
                    return {"move": "h2e2", "fen": fen, "pvs": ["h2e2"], "aborted": False}
                shared["second_done"].set()
                return {"move": "b2e2", "fen": fen, "pvs": ["b2e2"], "aborted": False}

            def stop_analysis(self):
                pass

        engine = _Engine()

        def make_proc():
            p = ChessProcess.__new__(ChessProcess)
            p.checker = checker
            p.engine = engine
            p.history = SimpleNamespace(clear=lambda: None, get_moves_str=lambda: "")
            p.context = SimpleNamespace(base_fen=None, get_engine_params=lambda: {"depth": "13", "goParam": "depth"})
            p._analysis_seq = 0
            p.recognizer = None
            return p

        st1 = SimpleNamespace(board_array=board1, board_status=SimpleNamespace(is_new_game=False))
        st2 = SimpleNamespace(board_array=board2, board_status=SimpleNamespace(is_new_game=False))
        make_proc()._get_engine_move(fen1, "", st1, None)
        self.assertTrue(shared["first_started"].wait(2.0))
        make_proc()._get_engine_move(fen2, "", st2, None)
        self.assertTrue(shared["second_done"].wait(2.0))

        # 若 is_stale 跨实例失效，第一条调用会卡满 2.0s 而不是立刻 abort
        deadline = time.time() + 1.0
        while time.time() < deadline and fen1 not in shared["aborted_fens"]:
            time.sleep(0.02)
        self.assertIn(fen1, shared["aborted_fens"])
        move_codes = [m for m in published if m.type == MessageType.MOVE_CODE]
        self.assertEqual(len(move_codes), 1)
        self.assertEqual(move_codes[0].kwargs["board_array"], board2)


if __name__ == "__main__":
    unittest.main()
