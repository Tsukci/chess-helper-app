"""自动续局（结算画面自动点「再来一局」）单元测试。"""
import random
import unittest

import cv2
import numpy as np

from app.chess.auto_rematch import RematchController, locate_rematch_button
from app.tools.utils import resource_path

TEMPLATE_PATH = resource_path("images", "rematch_button.png")
REGION = {"left": 100, "top": 50, "width": 748, "height": 1362}


def load_template():
    img = cv2.imread(TEMPLATE_PATH, cv2.IMREAD_COLOR)
    assert img is not None, TEMPLATE_PATH
    return img


def make_shot(template_bgr, pos=(226, 1130), size=(748, 1362), bg=(40, 30, 70), scale=1.0):
    canvas = np.full((size[1], size[0], 3), bg, dtype=np.uint8)
    tpl = template_bgr
    if scale != 1.0:
        tpl = cv2.resize(tpl, (int(round(tpl.shape[1] * scale)), int(round(tpl.shape[0] * scale))))
    x, y = pos
    h, w = tpl.shape[:2]
    canvas[y:y + h, x:x + w] = tpl
    return canvas


class FakeClock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t


class FakeApi:
    def __init__(self, blocked=False, foreground=True, activate_ok=True):
        self.available = True
        self.blocked = blocked
        self.foreground = foreground
        self.activate_ok = activate_ok
        self.activated = []
        self.title = "JJ象棋"

    def window_title_at(self, x, y):
        return "别的窗口" if self.blocked else self.title

    def foreground_title(self):
        return "别的窗口" if not self.foreground else self.title

    def find_windows(self, titles):
        return [1234]

    def activate_window(self, hwnd):
        self.activated.append(hwnd)
        if self.activate_ok:
            self.blocked = False
            self.foreground = True
        return self.activate_ok


class FakeClicker:
    def __init__(self, fail_on_press=False):
        self.fail_on_press = fail_on_press
        self.pos = (10, 20)
        self.moves = []
        self.presses = 0
        self.releases = 0

    def get_position(self):
        return self.pos

    def move_to(self, x, y):
        self.pos = (x, y)
        self.moves.append((x, y))

    def press(self):
        if self.fail_on_press:
            raise RuntimeError("press failed")
        self.presses += 1

    def release(self):
        self.releases += 1


class TestLocateRematchButton(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.template = load_template()

    def test_finds_button_at_expected_center(self):
        shot = make_shot(self.template)
        found = locate_rematch_button(shot, self.template, threshold=0.8)
        self.assertIsNotNone(found)
        cx, cy, score, _scale = found
        th, tw = self.template.shape[:2]
        self.assertAlmostEqual(cx, 226 + tw / 2.0, delta=2.0)
        self.assertAlmostEqual(cy, 1130 + th / 2.0, delta=2.0)
        self.assertGreater(score, 0.95)

    def test_returns_none_on_blank_screen(self):
        blank = np.full((1362, 748, 3), 30, dtype=np.uint8)
        self.assertIsNone(locate_rematch_button(blank, self.template, threshold=0.8))

    def test_returns_none_on_none_input(self):
        self.assertIsNone(locate_rematch_button(None, self.template))
        self.assertIsNone(locate_rematch_button(np.zeros((10, 10, 3), np.uint8), None))

    def test_scaled_window_matches_with_scale_list(self):
        scale = 0.85
        tpl_small = cv2.resize(
            self.template,
            (int(round(self.template.shape[1] * scale)), int(round(self.template.shape[0] * scale))),
        )
        bw, bh = tpl_small.shape[1], tpl_small.shape[0]
        shot = make_shot(tpl_small, pos=(200, 1000), size=(636, 1163), scale=1.0)
        found = locate_rematch_button(shot, self.template, threshold=0.8,
                                      scales=(scale * 0.95, scale, scale * 1.05))
        self.assertIsNotNone(found)
        cx, cy, score, used = found
        self.assertAlmostEqual(cx, 200 + bw / 2.0, delta=3.0)
        self.assertAlmostEqual(cy, 1000 + bh / 2.0, delta=3.0)
        self.assertGreater(score, 0.9)
        self.assertAlmostEqual(used, scale, delta=0.06)


class TestRematchController(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.template = load_template()

    def _make(self, *, shot=None, clicker=None, api=None, enabled=True, active=True,
              clock=None, window=None):
        self.clock = clock or FakeClock()
        self.clicker = clicker if clicker is not None else FakeClicker()
        self.api = api if api is not None else FakeApi()
        self.shot = shot if shot is not None else make_shot(self.template)
        self.window = {"title": "JJ象棋", "region": dict(REGION)} if window is None else window
        self.enabled = [enabled]
        self.active = [active]
        self.notified = []
        c = RematchController(
            enabled_check=lambda: self.enabled[0],
            active_check=lambda: self.active[0],
            window_provider=lambda: self.window,
            game_titles_provider=lambda: ["JJ象棋"],
            shot_fn=lambda region: self.shot,
            template_path=TEMPLATE_PATH,
            clicker_factory=lambda: self.clicker,
            input_api=self.api,
            notify=self.notified.append,
            rng=random.Random(0),
            now_fn=self.clock,
        )
        c.CONFIRM_SEC = 2.0
        c.CLICK_COOLDOWN_SEC = 10.0
        c.SLOW_RETRY_SEC = 20.0
        c.MAX_CLICKS_PER_SETTLEMENT = 4
        c.VISIBLE_RETRY_TIMEOUT_SEC = 0.0
        c.VISIBLE_RETRY_INTERVAL_SEC = 0.0
        c.ACTIVATE_WAIT_SEC = 0.0
        c.HOLD_MIN_SEC = 0.0
        c.HOLD_MAX_SEC = 0.0
        c.MOVE_SETTLE_SEC = 0.0
        c.RESTORE_DELAY_SEC = 0.0
        return c

    def test_no_click_without_settlement(self):
        c = self._make()
        self.clock.t += 100
        self.assertIsNone(c.tick())
        self.assertEqual(self.clicker.presses, 0)

    def test_requires_confirm_sec_before_click(self):
        c = self._make()
        c.note_settlement()
        self.clock.t += 1.9
        self.assertIsNone(c.tick())
        self.assertEqual(self.clicker.presses, 0)
        self.clock.t += 0.1
        result = c.tick()
        self.assertIsNotNone(result)
        self.assertEqual(self.clicker.presses, 1)
        self.assertEqual(self.clicker.releases, 1)
        self.assertEqual(c.clicks_in_settlement, 1)

    def test_click_coordinates_and_cursor_restore(self):
        c = self._make()
        c.note_settlement()
        self.clock.t += 2.0
        result = c.tick()
        th, tw = self.template.shape[:2]
        expect_x = REGION["left"] + 226 + tw // 2
        expect_y = REGION["top"] + 1130 + th // 2
        self.assertIsNotNone(result)
        self.assertAlmostEqual(result[0], expect_x, delta=1)
        self.assertAlmostEqual(result[1], expect_y, delta=1)
        # 点击后光标复位到原位置
        self.assertEqual(self.clicker.pos, (10, 20))
        self.assertTrue(self.notified)

    def test_cooldown_between_clicks_then_slow_retry(self):
        c = self._make()
        c.note_settlement()
        self.clock.t += 2.0
        self.assertIsNotNone(c.tick())          # 第 1 次
        self.clock.t += 9.9
        self.assertIsNone(c.tick())             # 冷却中
        self.clock.t += 0.1
        self.assertIsNotNone(c.tick())          # 第 2 次
        self.clock.t += 10.0
        self.assertIsNotNone(c.tick())          # 第 3 次
        self.clock.t += 10.0
        self.assertIsNotNone(c.tick())          # 第 4 次（达到上限）
        self.clock.t += 10.0
        self.assertIsNone(c.tick())             # 改用慢速重试间隔
        self.clock.t += 10.0
        self.assertIsNotNone(c.tick())          # 第 5 次
        self.assertEqual(c.clicks_in_settlement, 5)

    def test_game_active_resets_state(self):
        c = self._make()
        c.note_settlement()
        self.clock.t += 2.0
        self.assertIsNotNone(c.tick())
        c.note_game_active()
        self.assertFalse(c.settlement_active)
        self.assertEqual(c.clicks_in_settlement, 0)
        self.clock.t += 100
        self.assertIsNone(c.tick())
        # 再次结算需要重新等待确认时间
        c.note_settlement()
        self.clock.t += 1.0
        self.assertIsNone(c.tick())
        self.clock.t += 1.0
        self.assertIsNotNone(c.tick())

    def test_disabled_or_inactive_does_not_click(self):
        c = self._make()
        c.note_settlement()
        self.clock.t += 2.0
        self.enabled[0] = False
        self.assertIsNone(c.tick())
        self.assertFalse(c.settlement_active)   # 关闭时重置
        self.enabled[0] = True
        c.note_settlement()
        self.clock.t += 2.0
        self.active[0] = False
        self.assertIsNone(c.tick())
        self.assertEqual(self.clicker.presses, 0)
        self.active[0] = True

    def test_missing_button_does_not_click(self):
        blank = np.full((1362, 748, 3), 30, dtype=np.uint8)
        c = self._make(shot=blank)
        c.note_settlement()
        self.clock.t += 5.0
        self.assertIsNone(c.tick())
        self.assertEqual(self.clicker.presses, 0)
        self.assertEqual(c.clicks_in_settlement, 0)

    def test_no_window_does_not_click(self):
        c = self._make(window=None)
        c._window_provider = lambda: None
        c.note_settlement()
        self.clock.t += 5.0
        self.assertIsNone(c.tick())
        self.assertEqual(self.clicker.presses, 0)

    def test_blocked_point_activates_then_clicks(self):
        api = FakeApi(blocked=True, foreground=False)
        c = self._make(api=api)
        c.note_settlement()
        self.clock.t += 2.0
        result = c.tick()
        self.assertIsNotNone(result)
        self.assertEqual(api.activated, [1234])
        self.assertEqual(self.clicker.presses, 1)

    def test_blocked_and_cannot_activate_no_click(self):
        api = FakeApi(blocked=True, foreground=False, activate_ok=False)
        c = self._make(api=api)
        c.note_settlement()
        self.clock.t += 2.0
        self.assertIsNone(c.tick())
        self.assertEqual(self.clicker.presses, 0)
        self.assertTrue(api.activated)          # 尝试过置前
        self.assertEqual(c.clicks_in_settlement, 0)

    def test_clicker_failure_does_not_count(self):
        clicker = FakeClicker(fail_on_press=True)
        c = self._make(clicker=clicker)
        c.note_settlement()
        self.clock.t += 2.0
        self.assertIsNone(c.tick())
        self.assertEqual(c.clicks_in_settlement, 0)

    def test_real_template_exists(self):
        self.assertTrue(cv2.imread(TEMPLATE_PATH) is not None)


if __name__ == "__main__":
    unittest.main()
