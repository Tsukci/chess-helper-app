import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.chess.processor import ChessProcess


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


if __name__ == "__main__":
    unittest.main()
