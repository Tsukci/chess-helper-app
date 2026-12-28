"""节奏/难度刻度（app/chess/pace.py）的纯逻辑测试。"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.chess.pace import (
    adaptive_think_ms,
    count_pieces,
    estimate_difficulty,
    gap_to_difficulty,
    phase_factor,
)

START_FEN = "rnbakabnr/9/1c5c1/p1p1p1p1p/9/9/P1P1P1P1P/1C5C1/9/RNBAKABNR"


def start_board():
    rows = ["rnbakabnr", ".........", ".c.....c.", "p.p.p.p.p", ".........",
            ".........", "P.P.P.P.P", ".C.....C.", ".........", "RNBAKABNR"]
    return [list(r.replace(".", "-")) for r in rows]


class PieceCountTests(unittest.TestCase):
    def test_count_from_board_and_fen(self):
        self.assertEqual(count_pieces(start_board()), 32)
        self.assertEqual(count_pieces(fen=START_FEN), 32)
        self.assertEqual(count_pieces(fen="3k5/9/9/9/9/9/9/9/9/4K4 w"), 2)
        self.assertEqual(count_pieces(None, None), 0)


class PhaseFactorTests(unittest.TestCase):
    def test_phase_order(self):
        self.assertAlmostEqual(phase_factor(32), 0.25)
        self.assertLess(phase_factor(32), phase_factor(24))
        self.assertAlmostEqual(phase_factor(15), 1.0)
        self.assertLess(phase_factor(6), 1.0)
        self.assertGreater(phase_factor(6), phase_factor(32))


class GapToDifficultyTests(unittest.TestCase):
    def test_forced_move_is_easiest(self):
        self.assertLessEqual(gap_to_difficulty(None, lines=1), 0.05)
        self.assertLessEqual(gap_to_difficulty(0, lines=1), 0.05)

    def test_big_gap_is_easy_small_gap_is_hard(self):
        self.assertEqual(gap_to_difficulty(300), 0.0)
        self.assertEqual(gap_to_difficulty(-300), 0.0)   # 绝对值
        self.assertEqual(gap_to_difficulty(0), 1.0)
        self.assertAlmostEqual(gap_to_difficulty(134), 0.5, places=2)
        self.assertLess(gap_to_difficulty(200), gap_to_difficulty(50))
        self.assertEqual(gap_to_difficulty(None), 0.5)


class EstimateDifficultyTests(unittest.TestCase):
    def test_opening_is_capped_low(self):
        # 开局即使候选着法分差很小（可选很多），也因阶段系数而很快出手
        d_start = estimate_difficulty(start_board(), {"lines": 3, "gap": 5})
        d_mid = estimate_difficulty(start_board(), {"lines": 3, "gap": 5})
        self.assertLessEqual(d_start, 0.35)
        self.assertEqual(d_start, d_mid)  # 同一输入稳定

    def test_midgame_hard_vs_easy(self):
        board = start_board()
        # 中局：拿掉若干棋子（剩 20 个左右）
        for r, c in [(0, 0), (0, 1), (0, 7), (0, 8), (1, 2), (1, 6), (3, 0), (3, 8), (6, 0), (6, 8), (9, 0), (9, 8)]:
            board[r][c] = "-"
        self.assertLessEqual(count_pieces(board), 23)
        hard = estimate_difficulty(board, {"lines": 3, "gap": 5})
        easy = estimate_difficulty(board, {"lines": 3, "gap": 400})
        forced = estimate_difficulty(board, {"lines": 1, "gap": None})
        self.assertGreater(hard, 0.8)
        self.assertLess(easy, 0.1)
        self.assertLess(forced, 0.1)
        self.assertGreater(hard, easy)

    def test_without_probe_uses_neutral_base(self):
        board = start_board()
        d = estimate_difficulty(board, None)
        self.assertAlmostEqual(d, round(0.5 * phase_factor(count_pieces(board)), 3))
        self.assertTrue(0.0 <= d <= 1.0)

    def test_bounds_with_extreme_inputs(self):
        for probe in ({"lines": 0, "gap": None}, {"lines": 3, "gap": None}, {"gap": "bad"}, {}):
            d = estimate_difficulty(start_board(), probe)
            self.assertGreaterEqual(d, 0.02)
            self.assertLessEqual(d, 0.97)


class AdaptiveThinkTests(unittest.TestCase):
    PARAMS = {"depth": "20", "goParam": "depth", "movetime": "3000"}

    def test_easy_short_hard_long(self):
        easy = adaptive_think_ms(self.PARAMS, 0.0)
        mid = adaptive_think_ms(self.PARAMS, 0.5)
        hard = adaptive_think_ms(self.PARAMS, 1.0)
        # factor = 0.55 + 1.2 * 难度 → 0.55 / 1.15 / 1.75 × 基础 3000ms
        self.assertEqual(easy, 1650)
        self.assertEqual(mid, 3450)
        self.assertEqual(hard, 5250)
        self.assertLess(easy, mid)
        self.assertLess(mid, hard)

    def test_clamps_and_bad_inputs(self):
        self.assertEqual(adaptive_think_ms({"depth": "200", "goParam": "depth"}, 1.0), 9000)
        self.assertEqual(adaptive_think_ms({"depth": "1", "goParam": "depth"}, 0.0), 1200)
        # 无配置/非法难度都按默认基础 3000ms 处理，不抛异常
        self.assertEqual(adaptive_think_ms(None, None), 1650)
        self.assertEqual(adaptive_think_ms(self.PARAMS, "oops"), 1650)
        self.assertEqual(adaptive_think_ms(self.PARAMS, 7), 5250)  # 进位到 1.0


if __name__ == "__main__":
    unittest.main()
