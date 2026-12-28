import copy
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.chess.checker import PositionChecker


class TestChecker(unittest.TestCase):
    def setUp(self):
        self.checker = PositionChecker()

    def test_start_boards_are_rule_valid(self):
        ok, msg = self.checker.check_pieces_position(PositionChecker.START_RED, True)
        self.assertTrue(ok, msg)
        ok, msg = self.checker.check_pieces_position(PositionChecker.START_BLACK, False)
        self.assertTrue(ok, msg)
        # 红方在下：红帅在九宫底线，黑将在顶线
        self.assertEqual(PositionChecker.START_RED[9][4], 'K')
        self.assertEqual(PositionChecker.START_RED[0][4], 'k')

    def test_pawn_forward_legal_sideways_illegal_before_river(self):
        after = copy.deepcopy(PositionChecker.START_RED)
        after[5][0] = 'P'
        after[6][0] = '-'
        self.assertTrue(self.checker.is_step_legal(PositionChecker.START_RED, after, True))

        sideways = copy.deepcopy(PositionChecker.START_RED)
        sideways[6][1] = 'P'
        sideways[6][0] = '-'
        self.assertFalse(self.checker.is_step_legal(PositionChecker.START_RED, sideways, True))

    def test_position_validity_rules(self):
        # 红仕只能在九宫内
        self.assertTrue(self.checker.is_position_valid('A', 3, 7, True))
        self.assertFalse(self.checker.is_position_valid('A', 2, 7, True))
        # 红象只能在己方 5/7/9 行偶数格
        self.assertTrue(self.checker.is_position_valid('B', 2, 5, True))
        self.assertFalse(self.checker.is_position_valid('B', 2, 4, True))
        # 红兵过河前只能在 6 行的偶数格
        self.assertTrue(self.checker.is_position_valid('P', 4, 6, True))
        self.assertFalse(self.checker.is_position_valid('P', 4, 7, True))

    def test_piece_counts_accept_start_position(self):
        ok, _, counts = self.checker.check_pieces_count(PositionChecker.START_RED)
        self.assertTrue(ok)
        self.assertEqual(counts.get('R'), 2)
        self.assertEqual(counts.get('p'), 5)


if __name__ == "__main__":
    unittest.main()
