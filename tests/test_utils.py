import os
import sys
import unittest

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.chess.checker import PositionChecker
from app.tools import utils


class TestFenAndMove(unittest.TestCase):
    START_FEN = "rnbakabnr/9/1c5c1/p1p1p1p1p/9/9/P1P1P1P1P/1C5C1/9/RNBAKABNR"

    def test_start_fen_red_bottom(self):
        fen, _ = utils.convert_array_to_fen(PositionChecker.START_RED, True)
        self.assertEqual(fen, self.START_FEN)

    def test_start_fen_black_bottom_is_flipped(self):
        fen, _ = utils.convert_array_to_fen(PositionChecker.START_RED, False)
        self.assertEqual(fen, "RNBAKABNR/9/1C5C1/P1P1P1P1P/9/9/p1p1p1p1p/1c5c1/9/rnbakabnr")

    def test_convert_coords_to_move(self):
        # 红方在下：左下角 (9,0) 是 a0
        self.assertEqual(utils.convert_coords_to_move((9, 0), (8, 0), True), "a0a1")
        # 黑方在下：左上角 (0,0) 是 i0（文件号从黑方右手边数起）
        self.assertEqual(utils.convert_coords_to_move((0, 0), (1, 0), False), "i0i1")
        self.assertEqual(utils.convert_coords_to_move(None, (1, 0), True), "")
        self.assertEqual(utils.convert_coords_to_move("bad", (1, 0), True), "")

    def test_convert_move_to_chinese(self):
        # 红方左车（九路）从底线进一步
        self.assertEqual(utils.convert_move_to_chinese("a0a1", PositionChecker.START_RED, True), "俥九进一")
        # 起点是空点 / 对方棋子时返回 None
        self.assertIsNone(utils.convert_move_to_chinese("a4a5", PositionChecker.START_RED, True))
        self.assertIsNotNone(utils.convert_move_to_chinese("a0a1", PositionChecker.START_RED, True))


class TestImageHash(unittest.TestCase):
    def test_fast_hash_is_deterministic_hex(self):
        rng = np.random.default_rng(0)
        img = rng.integers(0, 256, size=(80, 80, 3), dtype=np.uint8)
        h1 = utils.compute_image_hash(img)
        h2 = utils.compute_image_hash(img.copy())
        self.assertIsInstance(h1, str)
        self.assertEqual(len(h1), 16)
        self.assertEqual(h1, h2)
        img2 = img.copy()
        img2[10:30, 10:30] = 255 - img2[10:30, 10:30]
        self.assertNotEqual(h1, utils.compute_image_hash(img2))

    def test_hash_rejects_bad_shape(self):
        self.assertIsNone(utils.compute_image_hash(np.zeros((4, 4, 5), dtype=np.uint8)))

    def test_hash_accepts_pil_image(self):
        from PIL import Image
        img = np.zeros((80, 80, 3), dtype=np.uint8)
        img[20:60, 20:60] = 200
        h = utils.compute_image_hash(Image.fromarray(img))
        self.assertIsInstance(h, str)


if __name__ == "__main__":
    unittest.main()
