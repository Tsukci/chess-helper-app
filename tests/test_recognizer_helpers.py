import os
import sys
import unittest

import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.chess.recognizer import ChessRecognizer, map_grid_centers


class TestGridMapping(unittest.TestCase):
    def test_identity_on_canvas_size(self):
        xs = [48, 135, 222, 309, 396, 483, 570, 657, 744]
        ys = [53, 141, 229, 317, 406, 494, 583, 671, 759, 847]
        mx, my = map_grid_centers(xs, ys, 800, 900)
        self.assertEqual(mx, xs)
        self.assertEqual(my, ys)

    def test_scaled_mapping_with_pad(self):
        xs = [48, 135, 222, 309, 396, 483, 570, 657, 744]
        ys = [53, 141, 229, 317, 406, 494, 583, 671, 759, 847]
        mx, my = map_grid_centers(xs, ys, 679, 754, pad=48)
        self.assertEqual(mx[0], int(round(48 / 800.0 * 679)) + 48)
        self.assertEqual(my[0], int(round(53 / 900.0 * 754)) + 48)
        self.assertEqual(len(mx), 9)
        self.assertEqual(len(my), 10)
        # 单调递增
        self.assertTrue(all(a < b for a, b in zip(mx, mx[1:])))
        self.assertTrue(all(a < b for a, b in zip(my, my[1:])))


class TestCreamMask(unittest.TestCase):
    def test_matches_numpy_reference(self):
        rng = np.random.default_rng(7)
        img = rng.integers(0, 256, size=(120, 160, 3), dtype=np.uint8)
        # 画一些奶油色/边缘色块，覆盖阈值上下
        img[10:40, 10:50] = (150, 205, 230)   # BGR cream -> r>200,g>185,b>140
        img[50:80, 10:50] = (140, 200, 230)   # b=140 不满足 >140
        img[10:40, 60:100] = (160, 190, 225)  # g=190, r-b=65, g-b=30
        mask = ChessRecognizer._cream_mask(img)
        b, g, r = img[:, :, 0].astype(np.int16), img[:, :, 1].astype(np.int16), img[:, :, 2].astype(np.int16)
        ref = (r > 200) & (g > 185) & (b > 140) & (r - b > 40) & (g - b > 25)
        np.testing.assert_array_equal(mask > 0, ref)
        # 确认参考块本身非空且有正例
        self.assertTrue(ref.any())
        self.assertTrue((~ref).any())


class TestDiscAndSnap(unittest.TestCase):
    def test_disc_center_recenters_on_cream_blob(self):
        mask = np.zeros((200, 200), dtype=np.uint8)
        cv2.circle(mask, (100, 100), 25, 255, -1)
        cx, cy = ChessRecognizer._disc_center(mask, 104, 97, 40)
        self.assertAlmostEqual(cx, 100, delta=1)
        self.assertAlmostEqual(cy, 100, delta=1)

    def test_disc_center_empty_and_full_mask_untouched(self):
        empty = np.zeros((200, 200), dtype=np.uint8)
        self.assertEqual(ChessRecognizer._disc_center(empty, 90, 90, 25), (90, 90))
        full = np.full((200, 200), 255, dtype=np.uint8)
        self.assertEqual(ChessRecognizer._disc_center(full, 90, 90, 25), (90, 90))

    def test_snap_edge_center_finds_cream_band(self):
        mask = np.zeros((160, 220), dtype=np.uint8)
        mask[40:120, 80:140] = 255  # 奶油色竖带，中心 x=110
        best = ChessRecognizer._snap_edge_center(mask, 95, 80)
        self.assertEqual(best, 111)

    def test_snap_edge_center_no_disc_keeps_position(self):
        mask = np.zeros((120, 120), dtype=np.uint8)
        self.assertEqual(ChessRecognizer._snap_edge_center(mask, 60, 60), 60)


class TestMaskHintOverlay(unittest.TestCase):
    def setUp(self):
        # _mask_hint_overlay 不依赖实例状态，绕过 __init__ 避免加载模型
        self.rec = ChessRecognizer.__new__(ChessRecognizer)

    def test_no_hint_returns_same_object(self):
        img = np.full((120, 160, 3), 120, dtype=np.uint8)
        self.assertIs(self.rec._mask_hint_overlay(img), img)

    def test_green_and_pink_hints_are_replaced(self):
        img = np.full((200, 200, 3), 120, dtype=np.uint8)
        # 真实提示是小圆点/细圈：绿色 3x3 点 + 粉色 2px 粗圆环（BGR）
        img[28:31, 28:31] = (0, 220, 0)
        cv2.circle(img, (130, 120), 18, (140, 60, 230), 2)

        def is_green(px):
            b, g, r = int(px[0]), int(px[1]), int(px[2])
            return g > 140 and g - r > 50 and g - b > 40

        def is_pink(px):
            b, g, r = int(px[0]), int(px[1]), int(px[2])
            return r > 190 and r - g > 70 and b > 60 and g > 50

        self.assertTrue(is_green(img[29, 29]))
        out = self.rec._mask_hint_overlay(img)
        self.assertIsNot(out, img)
        # 提示区域应被替换为非提示色
        self.assertFalse(is_green(out[29, 29]))
        ring_pixels = [(120, 130 - 18), (120, 130 + 18), (120 - 18, 130), (120 + 18, 130)]
        self.assertFalse(any(is_pink(out[y, x]) for y, x in ring_pixels))
        # 非提示区域保持原值
        np.testing.assert_array_equal(out[160:190, 160:190], img[160:190, 160:190])


if __name__ == "__main__":
    unittest.main()
