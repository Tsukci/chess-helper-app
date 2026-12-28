import os
import sys
import threading
import unittest
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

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


if __name__ == "__main__":
    unittest.main()
