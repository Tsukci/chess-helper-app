"""非法/不成立盘面的拦截测试（2026-12-29 实局：残缺盘面让 Pikafish 退出并陷入重启风暴）。

覆盖：
  * opponent_king_attacked：行棋方是否可直接吃对方将帅（车/炮/马/兵/将帅照面，含蹩马腿/炮架/过河）
  * ChessProcess._fen_plausible(fen, side_red=...)：带行棋方的局面合理性
  * ChessProcess._board_plausible_for_side：强制同步前的底线校验（将帅齐全且行棋方不能吃将）
  * ChessEngine：识别 "Unsupported position" 错误并记住被拒绝的 FEN，后续直接跳过不重启引擎
"""
import os
import sys
import threading
import unittest
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.chess.engine import ChessEngine
from app.chess.processor import ChessProcess, opponent_king_attacked, pawn_positions_valid


def empty_board():
    return [['-'] * 9 for _ in range(10)]


def board_with(**pieces):
    """board_with(K='e0', k='e9', ...) —— 用国际象棋坐标风格：列 a-i → 0-8，行 0-9 自黑方底线起。

    这里为简单起见用 (row, col) 元组：board_with(a=((0, 0), 'R')) 逐个写入。
    """
    board = empty_board()
    for _name, (pos, ch) in pieces.items():
        r, c = pos
        board[r][c] = ch
    return board


class TestOpponentKingAttacked(unittest.TestCase):
    """opponent_king_attacked(board, by_red)"""

    def test_no_attack_in_start_position(self):
        start = [
            list("rnbakabnr"),
            list("-" * 9),
            list("-c-----c-"),
            list("p-p-p-p-p"),
            list("-" * 9),
            list("-" * 9),
            list("P-P-P-P-P"),
            list("-C-----C-"),
            list("-" * 9),
            list("RNBAKABNR"),
        ]
        self.assertFalse(opponent_king_attacked(start, True))
        self.assertFalse(opponent_king_attacked(start, False))

    def test_bad_board_or_missing_king_is_false(self):
        self.assertFalse(opponent_king_attacked(None, True))
        self.assertFalse(opponent_king_attacked([], True))
        self.assertFalse(opponent_king_attacked([['-'] * 9] * 3, True))
        # 黑将不存在（被识别残缺时）→ 谈不上吃将
        b = board_with(K=((9, 4), 'K'), R=((0, 0), 'R'))
        self.assertFalse(opponent_king_attacked(b, True))

    def test_rook_attacks_king_on_file_and_rank(self):
        b = board_with(K=((9, 3), 'K'), k=((0, 4), 'k'), R=((0, 0), 'R'))
        self.assertTrue(opponent_king_attacked(b, True))
        b = board_with(K=((9, 3), 'K'), k=((5, 4), 'k'), R=((5, 8), 'R'))
        self.assertTrue(opponent_king_attacked(b, True))
        # 中间有子挡住 → 不是车在攻击
        b = board_with(K=((9, 3), 'K'), k=((0, 4), 'k'), R=((0, 0), 'R'))
        b[0][2] = 'P'  # 红兵挡住自己的车
        self.assertFalse(opponent_king_attacked(b, True))
        # 竖向：红车 (5,4) 对黑将 (0,4)，中间隔一个子则不算车攻击
        b = board_with(K=((9, 3), 'K'), k=((0, 4), 'k'), R=((5, 4), 'R'))
        self.assertTrue(opponent_king_attacked(b, True))
        b[2][4] = 'p'
        self.assertFalse(opponent_king_attacked(b, True))

    def test_cannon_attacks_with_exactly_one_screen(self):
        # 红炮 (0,0)，黑将 (0,4)，中间恰好隔一个炮架 (0,2)
        b = board_with(K=((9, 3), 'K'), k=((0, 4), 'k'), C=((0, 0), 'C'))
        self.assertFalse(opponent_king_attacked(b, True))  # 无炮架 → 炮不吃
        b[0][2] = 'P'  # 一个炮架
        self.assertTrue(opponent_king_attacked(b, True))
        b[0][1] = 'p'  # 两个炮架（隔子）→ 不攻击
        self.assertFalse(opponent_king_attacked(b, True))

    def test_horse_attack_and_blocked_leg(self):
        # 黑将 (0,4)，红马在 (2,5)：马腿在 (1,5)
        b = board_with(K=((9, 3), 'K'), k=((0, 4), 'k'), N=((2, 5), 'N'))
        self.assertTrue(opponent_king_attacked(b, True))
        b[1][5] = 'p'  # 蹩马腿
        self.assertFalse(opponent_king_attacked(b, True))
        # 马在 (2,3) 也攻击 (0,4)，马腿 (1,3)
        b = board_with(K=((9, 3), 'K'), k=((0, 4), 'k'), N=((2, 3), 'N'))
        self.assertTrue(opponent_king_attacked(b, True))
        b[1][3] = 'P'
        self.assertFalse(opponent_king_attacked(b, True))
        # 马在 (1,6) 攻击 (0,4)，马腿 (1,5)
        b = board_with(K=((9, 3), 'K'), k=((0, 4), 'k'), N=((1, 6), 'N'))
        self.assertTrue(opponent_king_attacked(b, True))
        b[1][5] = 'p'
        self.assertFalse(opponent_king_attacked(b, True))

    def test_red_pawn_attacks_forward_and_sideways_after_river(self):
        # 红兵在 (1,4) 向上吃黑将 (0,4)
        b = board_with(K=((9, 3), 'K'), k=((0, 4), 'k'), P=((1, 4), 'P'))
        self.assertTrue(opponent_king_attacked(b, True))
        # 黑将在红方半场（row<=4）时，横着的红兵也能吃
        b = board_with(K=((9, 3), 'K'), k=((3, 4), 'k'), P=((3, 5), 'P'))
        self.assertTrue(opponent_king_attacked(b, True))
        # 黑将在黑方半场（row>4）时，横着的红兵够不着
        b = board_with(K=((9, 3), 'K'), k=((5, 4), 'k'), P=((5, 5), 'P'))
        self.assertFalse(opponent_king_attacked(b, True))

    def test_black_pawn_attacks_red_king(self):
        # 黑卒在 (8,4) 向下吃红帅 (9,4)
        b = board_with(K=((9, 4), 'K'), k=((0, 3), 'k'), p=((8, 4), 'p'))
        self.assertTrue(opponent_king_attacked(b, False))
        # 红帅在红方半场（row>=5）时，与之同排的黑卒（已过河）可横吃
        b = board_with(K=((5, 4), 'K'), k=((0, 3), 'k'), p=((5, 3), 'p'))
        self.assertTrue(opponent_king_attacked(b, False))
        # 红帅在黑方半场（row<=4）时，同排的黑卒（未过河）不能横吃
        b = board_with(K=((4, 4), 'K'), k=((0, 3), 'k'), p=((4, 3), 'p'))
        self.assertFalse(opponent_king_attacked(b, False))

    def test_facing_kings_count_as_attack(self):
        b = board_with(k=((0, 4), 'k'), K=((9, 4), 'K'))
        self.assertTrue(opponent_king_attacked(b, True))
        self.assertTrue(opponent_king_attacked(b, False))
        # 中间隔一个子 → 不相照面
        b[5][4] = 'P'
        self.assertFalse(opponent_king_attacked(b, True))
        self.assertFalse(opponent_king_attacked(b, False))

    def test_opponent_pieces_do_not_count(self):
        # 黑方自己的车“指着”黑将不算红方攻击
        b = board_with(K=((9, 3), 'K'), k=((0, 4), 'k'), r=((0, 0), 'r'))
        self.assertFalse(opponent_king_attacked(b, True))


class TestFenPlausibleWithSide(unittest.TestCase):
    def test_start_fen_ok_for_either_side(self):
        start = "rnbakabnr/9/1c5c1/p1p1p1p1p/9/9/P1P1P1P1P/1C5C1/9/RNBAKABNR"
        self.assertTrue(ChessProcess._fen_plausible(start))
        self.assertTrue(ChessProcess._fen_plausible(start, side_red=True))
        self.assertTrue(ChessProcess._fen_plausible(start, side_red=False))

    def test_rejects_side_that_can_capture_opponent_king(self):
        # 实局出现过的残缺盘面：红方行棋但红车正对着黑将且中间无子（真实对局不可能）
        # 黑将 e0 (row0,col4)，红车 a0 (row0,col0)，红帅 d9 (row9,col3)（不同列，不照面）
        fen = "R3k4/9/9/9/9/9/9/9/9/3K5 w"
        self.assertTrue(ChessProcess._fen_plausible(fen))          # 不带行棋方：只查结构
        self.assertTrue(ChessProcess._fen_plausible(fen, side_red=False))  # 黑方行棋：黑将被将军合法
        self.assertFalse(ChessProcess._fen_plausible(fen, side_red=True))  # 红方行棋却能直接吃黑将 → 非法

    def test_facing_kings_rejected_even_without_side(self):
        fen = "4k4/9/9/9/9/9/9/9/9/4K4 w"
        self.assertFalse(ChessProcess._fen_plausible(fen))


class TestBoardPlausibleForSide(unittest.TestCase):
    def _processor(self, is_red):
        proc = ChessProcess.__new__(ChessProcess)
        proc.checker = SimpleNamespace(is_red=is_red)
        return proc

    def test_requires_both_kings(self):
        proc = self._processor(True)
        b = empty_board()
        b[9][4] = 'K'
        self.assertFalse(proc._board_plausible_for_side(b))  # 缺黑将
        b[0][4] = 'k'
        b[9][3] = 'K'
        self.assertFalse(proc._board_plausible_for_side(b))  # 两个红帅
        self.assertFalse(proc._board_plausible_for_side(None))
        self.assertFalse(proc._board_plausible_for_side([['-'] * 9] * 5))

    def test_rejects_position_where_side_to_move_can_take_king(self):
        # 红方行棋：红车 (0,0) 正对黑将 (0,4) 且无遮挡 → 不可能成立
        b = empty_board()
        b[0][4] = 'k'
        b[9][3] = 'K'
        b[0][0] = 'R'
        self.assertFalse(self._processor(True)._board_plausible_for_side(b))
        # 黑方行棋（红方刚走完形成将军，黑将可被吃 → 等等：黑方行棋时红车指黑将=黑方被将军，合法）
        # 这里 by_red=False 检查的是「黑方是否在吃红帅」：黑方没有棋子指着红帅 → 成立
        self.assertTrue(self._processor(False)._board_plausible_for_side(b))

    def test_accepts_normal_position(self):
        b = [
            list("rnbakabnr"),
            list("-" * 9),
            list("-" * 9),
            list("-" * 9),
            list("-" * 9),
            list("-" * 9),
            list("-" * 9),
            list("-" * 9),
            list("-" * 9),
            list("RNBAKABNR"),
        ]
        # 去掉一个黑车，避免被自己底线将帅照面？此处将帅同列 4 且中间为空 → 照面
        b[0][0] = '-'
        b[0][8] = '-'
        b[0][4] = 'k'
        b[9][4] = 'K'
        self.assertFalse(self._processor(True)._board_plausible_for_side(b))  # 照面 → False
        b[5][4] = 'P'  # 中间放一个兵挡着
        self.assertTrue(self._processor(True)._board_plausible_for_side(b))


class TestEngineRejectedFens(unittest.TestCase):
    def test_detects_unsupported_position_error(self):
        yes = [
            ["info string CRITICAL ERROR: Command position fen rnbakabnr/9/9/p1p1p1p1p/9/9/P7P/2N1C2C1/9/1RBAKABNR w failed. Reason: Unsupported position. King can be captured."],
            ["info depth 1 score cp 10 pv h2e2", "info string Unsupported position"],
            ["info string CRITICAL ERROR: something else"],
        ]
        no = [
            [],
            ["info depth 10 score cp 20 pv h2e2"],
            ["bestmove h2e2"],
        ]
        for lines in yes:
            self.assertTrue(ChessEngine._is_unsupported_position_error(lines), lines)
        for lines in no:
            self.assertFalse(ChessEngine._is_unsupported_position_error(lines), lines)

    def _bare_engine(self):
        eng = ChessEngine.__new__(ChessEngine)
        eng.analysis_lock = threading.Lock()
        eng._rejected_fens = set()
        eng._commands = []
        eng._send_command = lambda cmd: eng._commands.append(cmd) or True
        eng._ensure_alive = lambda: True
        eng._position = lambda fen_string, use_startpos=True, moves=None: None
        eng._eof_event = threading.Event()
        eng.process = None
        return eng

    def test_remember_rejected_fen_dedups_and_caps(self):
        eng = self._bare_engine()
        eng._remember_rejected_fen("a w")
        eng._remember_rejected_fen("a w")
        self.assertEqual(eng._rejected_fens, {"a w"})
        for i in range(127):
            eng._remember_rejected_fen(f"f{i} w")
        self.assertEqual(len(eng._rejected_fens), 128)
        eng._remember_rejected_fen("overflow w")  # 达到上限后清空重建，避免无限增长
        self.assertEqual(eng._rejected_fens, {"overflow w"})

    def test_get_bestmove_skips_known_rejected_fen(self):
        eng = self._bare_engine()
        fen = "4k4/R8/9/9/9/9/9/9/9/4K4"
        eng._rejected_fens.add(fen + " w")
        move, fen_string, pvs = eng.get_bestmove(fen, True, movetime_ms=500)
        self.assertEqual((move, fen_string, pvs), ('', fen + " w", []))
        self.assertFalse(eng.analysis_lock.locked())
        # 只发了 stop，没有 position / go
        self.assertTrue(all(c == 'stop' for c in eng._commands), eng._commands)

    def test_get_bestmove_learns_rejected_fen_from_engine_output(self):
        eng = self._bare_engine()
        fen = "4k4/R8/9/9/9/9/9/9/9/4K4"
        crashed = ["info string CRITICAL ERROR: Command position fen " + fen
                   + " w failed. Reason: Unsupported position. King can be captured."]
        eng._go = lambda param, value: (crashed, "", [])
        move, fen_string, pvs = eng.get_bestmove(fen, True, movetime_ms=500)
        self.assertEqual((move, pvs), ('', []))
        self.assertIn(fen + " w", eng._rejected_fens)
        self.assertFalse(eng.analysis_lock.locked())
        # 第二次直接跳过，不再调用 _go
        calls = []
        eng._go = lambda param, value: calls.append(1) or ([], "", [])
        self.assertEqual(eng.get_bestmove(fen, True, movetime_ms=500), ('', fen + " w", []))
        self.assertEqual(calls, [])
        # 黑方行棋的同一盘面不同 key，不受影响
        eng._go = lambda param, value: (["info depth 1 score cp 0"], "bestmove a0a1", [])
        move, fen_string, _ = eng.get_bestmove(fen, False, movetime_ms=500)
        self.assertEqual(fen_string, fen + " b")
        self.assertEqual(len(calls), 0)

    def test_probe_position_skips_known_rejected_fen(self):
        eng = self._bare_engine()
        fen = "4k4/R8/9/9/9/9/9/9/9/4K4"
        eng._rejected_fens.add(fen + " w")
        out = eng.probe_position(fen, True, probe_ms=200)
        self.assertEqual(out, {})
        self.assertFalse(eng.analysis_lock.locked())

    def test_probe_position_learns_rejected_fen(self):
        eng = self._bare_engine()
        fen = "4k4/R8/9/9/9/9/9/9/9/4K4"
        eng._drain_line_queue = lambda: None
        eng._process = None
        eng.process = None
        eng._read_output_with_timeout = lambda timeout: (
            ["info string CRITICAL ERROR: Unsupported position. King can be captured."], "", []
        )
        out = eng.probe_position(fen, True, probe_ms=200)
        self.assertEqual(out, {})
        self.assertIn(fen + " w", eng._rejected_fens)
        self.assertFalse(eng.analysis_lock.locked())


class TestPawnPositions(unittest.TestCase):
    """未过河兵/卒只能在偶数列（引擎报 pawn(s) on invalid positions 并退出的实局案例）。"""

    def test_real_rejected_fen_is_implausible(self):
        # 实局新开局过渡帧：黑卒出现在 (3,3) 奇数列 → Pikafish 报 BLACK pawn(s) on invalid positions 并退出
        fen = "rnbakabnr/9/1c5c1/p1pp2p1p/9/9/P1P1P1P1P/1C5C1/9/RNBAKABNR w"
        self.assertFalse(ChessProcess._fen_plausible(fen))
        self.assertFalse(ChessProcess._fen_plausible(fen, side_red=True))
        # 把那个卒挪回偶数列（真实开局结构）则合法
        ok = "rnbakabnr/9/1c5c1/p1p1p1p1p/9/9/P1P1P1P1P/1C5C1/9/RNBAKABNR w"
        self.assertTrue(ChessProcess._fen_plausible(ok, side_red=True))

    def test_pawn_positions_valid_helper(self):
        def board_with(**kw):
            b = [['-'] * 9 for _ in range(10)]
            for ch, rc in kw.items():
                for r, c in rc:
                    b[r][c] = ch
            return b

        # 合法：黑卒未过河偶数列、过河后任意列；红兵对称
        self.assertTrue(pawn_positions_valid(board_with(p=[(3, 4), (4, 0)], P=[(6, 2), (5, 8)])))
        self.assertTrue(pawn_positions_valid(board_with(p=[(5, 3), (9, 1)], P=[(4, 7), (0, 3)])))
        # 非法：黑卒在奇数列未过河、行 <3；红兵奇数列未过河、行 >6
        self.assertFalse(pawn_positions_valid(board_with(p=[(3, 3)])))
        self.assertFalse(pawn_positions_valid(board_with(p=[(4, 1)])))
        self.assertFalse(pawn_positions_valid(board_with(p=[(2, 2)])))
        self.assertFalse(pawn_positions_valid(board_with(P=[(5, 3)])))
        self.assertFalse(pawn_positions_valid(board_with(P=[(6, 1)])))
        self.assertFalse(pawn_positions_valid(board_with(P=[(7, 2)])))
        self.assertTrue(pawn_positions_valid(None) is False)


if __name__ == "__main__":
    unittest.main()
