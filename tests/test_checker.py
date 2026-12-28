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


class TestSettlementExit(unittest.TestCase):
    """结算锁存退出条件：必须将帅齐全，避免胜利结算屏终局棋盘（漏读将帅）掉回非法风暴。"""

    def setUp(self):
        self.checker = PositionChecker()

    def _win_screen_board(self):
        # 模拟胜利结算屏：盘面还有不少棋子（>6），但黑将漏读成 '-'
        rows = [".........", "...AKAB..", "..c.B...N", "P.....P.P", ".........",
                "pC..n....", "....c....", "....a....", ".........", "........."]
        return [list(r) for r in rows]

    def test_empty_board_enters_settlement(self):
        empty = [list("---------") for _ in range(10)]
        self.assertTrue(self.checker.check_settlement(empty, False))
        self.assertTrue(self.checker.in_settlement_screen)

    def test_win_screen_with_missing_king_stays_settlement(self):
        empty = [list("---------") for _ in range(10)]
        self.assertTrue(self.checker.check_settlement(empty, False))
        # 空盘后出现终局画面（但缺黑将）→ 不能当成活局恢复
        self.assertTrue(self.checker.check_settlement(self._win_screen_board(), True))
        self.assertTrue(self.checker.in_settlement_screen)
        self.assertEqual(self.checker.consecutive_drops, 0)

    def test_valid_board_with_both_kings_exits_settlement(self):
        empty = [list("---------") for _ in range(10)]
        self.assertTrue(self.checker.check_settlement(empty, False))
        self.assertFalse(self.checker.check_settlement(PositionChecker.START_RED, True))
        self.assertFalse(self.checker.in_settlement_screen)


if __name__ == "__main__":
    unittest.main()
