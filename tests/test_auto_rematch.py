"""自动续局（结算画面自动点「再来一局」）单元测试。"""
import random
import unittest

import cv2
import numpy as np

from app.chess.auto_rematch import RematchController, locate_rematch_button
from app.tools.utils import resource_path

TEMPLATE_PATH = resource_path("images", "rematch_button.png")
POPUP_TEMPLATE_PATH = resource_path("images", "ranked_upgrade_popup.png")
PROMO_TEMPLATE_PATH = resource_path("images", "ranked_promotion.png")
REGION = {"left": 100, "top": 50, "width": 748, "height": 1362}
POPUP_POS = (107, 482)      # 弹窗模板在 748 宽窗口截图中的左上角（取自 2026-12-29 实局）
POPUP_CLOSE_OFFSET = (283.0, -12.5)
PROMO_POS = (155, 65)       # 「段位提升」模板在 748 宽窗口截图中的左上角（取自 2026-12-29 实局）
PROMO_CLICK_OFFSET = (-308.0, 1152.0)
BLANK = None


def load_template():
    img = cv2.imread(TEMPLATE_PATH, cv2.IMREAD_COLOR)
    assert img is not None, TEMPLATE_PATH
    return img


def load_popup_template():
    img = cv2.imread(POPUP_TEMPLATE_PATH, cv2.IMREAD_COLOR)
    assert img is not None, POPUP_TEMPLATE_PATH
    return img


def load_promo_template():
    img = cv2.imread(PROMO_TEMPLATE_PATH, cv2.IMREAD_COLOR)
    assert img is not None, PROMO_TEMPLATE_PATH
    return img


def make_promo_shot(promo_bgr, promo_pos=PROMO_POS, size=(748, 1362)):
    """排位赛升段后的「段位提升」整屏页：没有「再来一局」，只有左下角返回箭头。"""
    canvas = np.full((size[1], size[0], 3), (120, 90, 60), dtype=np.uint8)
    x, y = promo_pos
    h, w = promo_bgr.shape[:2]
    canvas[y:y + h, x:x + w] = promo_bgr
    return canvas


def make_shot(template_bgr, pos=(226, 1130), size=(748, 1362), bg=(40, 30, 70), scale=1.0):
    canvas = np.full((size[1], size[0], 3), bg, dtype=np.uint8)
    tpl = template_bgr
    if scale != 1.0:
        tpl = cv2.resize(tpl, (int(round(tpl.shape[1] * scale)), int(round(tpl.shape[0] * scale))))
    x, y = pos
    h, w = tpl.shape[:2]
    canvas[y:y + h, x:x + w] = tpl
    return canvas


def make_shot_with_popup(rematch_bgr, popup_bgr, rematch_pos=(226, 1130),
                         popup_pos=POPUP_POS, size=(748, 1362)):
    """结算画面上同时有「再来一局」与排位赛「快速升级」弹窗。"""
    canvas = make_shot(rematch_bgr, pos=rematch_pos, size=size)
    x, y = popup_pos
    h, w = popup_bgr.shape[:2]
    canvas[y:y + h, x:x + w] = popup_bgr
    return canvas


def blank_shot(size=(748, 1362)):
    return np.full((size[1], size[0], 3), 30, dtype=np.uint8)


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
        self.assertIsNone(locate_rematch_button(blank_shot(), self.template, threshold=0.8))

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
              clock=None, window=None, popup_template_path=None, promo_template_path=None):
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
            popup_template_path=(POPUP_TEMPLATE_PATH if popup_template_path is None
                                 else popup_template_path),
            promo_template_path=(PROMO_TEMPLATE_PATH if promo_template_path is None
                                 else promo_template_path),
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
        c.RESET_AFTER_ABSENT_SEC = 3.0
        c.VISIBLE_RETRY_TIMEOUT_SEC = 0.0
        c.VISIBLE_RETRY_INTERVAL_SEC = 0.0
        c.ACTIVATE_WAIT_SEC = 0.0
        c.HOLD_MIN_SEC = 0.0
        c.HOLD_MAX_SEC = 0.0
        c.MOVE_SETTLE_SEC = 0.0
        c.RESTORE_DELAY_SEC = 0.0
        return c

    def test_no_click_without_button(self):
        c = self._make(shot=blank_shot())
        for _ in range(5):
            self.clock.t += 10
            self.assertIsNone(c.tick())
        self.assertEqual(self.clicker.presses, 0)
        self.assertFalse(c.button_visible)

    def test_button_requires_confirm_sec(self):
        c = self._make()
        self.clock.t += 100  # 按钮此时才出现
        self.assertIsNone(c.tick())
        self.assertTrue(c.button_visible)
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
        c.tick()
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
        c.tick()                                # 发现按钮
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
        c.tick()
        self.clock.t += 2.0
        self.assertIsNotNone(c.tick())
        c.note_game_active()
        self.assertFalse(c.button_visible)
        self.assertEqual(c.clicks_in_settlement, 0)
        # 即使按钮还在，也需要重新确认 CONFIRM_SEC
        self.clock.t += 0.5
        self.assertIsNone(c.tick())
        self.clock.t += 1.0
        self.assertIsNone(c.tick())
        self.clock.t += 1.0
        self.assertIsNotNone(c.tick())

    def test_disabled_or_inactive_does_not_click(self):
        c = self._make()
        c.tick()
        self.clock.t += 2.0
        self.enabled[0] = False
        self.assertIsNone(c.tick())
        self.assertFalse(c.button_visible)      # 关闭时重置
        self.enabled[0] = True
        self.clock.t += 1.0
        self.assertIsNone(c.tick())             # 重新发现按钮
        self.clock.t += 2.0
        self.active[0] = False
        self.assertIsNone(c.tick())
        self.assertEqual(self.clicker.presses, 0)
        self.active[0] = True

    def test_no_window_does_not_click(self):
        c = self._make()
        c._window_provider = lambda: None
        self.clock.t += 5.0
        self.assertIsNone(c.tick())
        self.assertEqual(self.clicker.presses, 0)
        self.assertFalse(c.button_visible)

    def test_blocked_point_activates_then_clicks(self):
        api = FakeApi(blocked=True, foreground=False)
        c = self._make(api=api)
        c.tick()
        self.clock.t += 2.0
        result = c.tick()
        self.assertIsNotNone(result)
        self.assertEqual(api.activated, [1234])
        self.assertEqual(self.clicker.presses, 1)

    def test_blocked_and_cannot_activate_no_click(self):
        api = FakeApi(blocked=True, foreground=False, activate_ok=False)
        c = self._make(api=api)
        c.tick()
        self.clock.t += 2.0
        self.assertIsNone(c.tick())
        self.assertEqual(self.clicker.presses, 0)
        self.assertTrue(api.activated)          # 尝试过置前
        self.assertEqual(c.clicks_in_settlement, 0)

    def test_clicker_failure_does_not_count(self):
        clicker = FakeClicker(fail_on_press=True)
        c = self._make(clicker=clicker)
        c.tick()
        self.clock.t += 2.0
        self.assertIsNone(c.tick())
        self.assertEqual(c.clicks_in_settlement, 0)

    def test_absent_resets_clicks_after_seconds(self):
        c = self._make()
        c.tick()
        self.clock.t += 2.0
        self.assertIsNotNone(c.tick())          # 点击 1 次
        self.assertEqual(c.clicks_in_settlement, 1)
        # 按钮消失（进入新对局）：短暂消失不重置计数
        self.shot = blank_shot()
        self.clock.t += 10.0
        self.assertIsNone(c.tick())             # 第 1 秒（absent_since 起）
        self.clock.t += 1.0
        self.assertIsNone(c.tick())             # 第 2 秒
        self.assertEqual(c.clicks_in_settlement, 1)
        self.clock.t += 1.0
        self.assertIsNone(c.tick())             # 第 3 秒：仍不够（距首次消失 2 秒）
        self.assertEqual(c.clicks_in_settlement, 1)
        self.clock.t += 1.0
        self.assertIsNone(c.tick())             # 第 4 秒：距首次消失 3 秒 → 重置
        self.assertEqual(c.clicks_in_settlement, 0)
        self.shot = make_shot(self.template)
        self.clock.t += 1.0
        self.assertIsNone(c.tick())             # 发现
        self.clock.t += 2.0
        self.assertIsNotNone(c.tick())
        self.assertEqual(c.clicks_in_settlement, 1)

    def test_note_game_active_during_io_does_not_block_or_click(self):
        """回归：后台 tick 做窗口查询/截图时主线程通知"对局开始"不能等锁（会与跨线程窗口消息死锁）。"""
        import threading
        import time
        c = self._make()
        c.tick()                       # 发现按钮
        self.clock.t += 2.0            # 已满足确认时间
        gate = threading.Event()
        release = threading.Event()
        orig_shot = self.shot

        def slow_shot(region):
            gate.set()
            release.wait(2.0)
            return orig_shot

        c._shot_fn = slow_shot
        result = {}
        th = threading.Thread(target=lambda: result.setdefault("r", c.tick()))
        th.start()
        self.assertTrue(gate.wait(2.0))
        t0 = time.monotonic()
        c.note_game_active()           # 绝不能被 tick 的 I/O 阻塞
        dt = time.monotonic() - t0
        release.set()
        th.join(3.0)
        self.assertLess(dt, 0.2)
        self.assertIsNone(result.get("r"))   # I/O 期间重置 → 本次放弃点击
        self.assertEqual(self.clicker.presses, 0)
        self.assertFalse(c.button_visible)

    def test_popup_close_clicked_before_rematch_then_rematch_works(self):
        """排位赛「快速升级」弹窗：先点右上角关闭（X），关掉后立即点「再来一局」。"""
        popup_tpl = load_popup_template()
        c = self._make(shot=make_shot_with_popup(self.template, popup_tpl))
        self.assertIsNone(c.tick())             # 弹窗刚出现：确认中，不点
        self.assertEqual(self.clicker.presses, 0)
        self.clock.t += 1.0                     # 超过 POPUP_CONFIRM_SEC(0.8s)
        result = c.tick()
        self.assertIsNotNone(result)
        pw, ph = popup_tpl.shape[1], popup_tpl.shape[0]
        expect_x = REGION["left"] + POPUP_POS[0] + pw / 2.0 + POPUP_CLOSE_OFFSET[0]
        expect_y = REGION["top"] + POPUP_POS[1] + ph / 2.0 + POPUP_CLOSE_OFFSET[1]
        self.assertAlmostEqual(result[0], expect_x, delta=2)
        self.assertAlmostEqual(result[1], expect_y, delta=2)
        self.assertEqual(c.clicks_in_settlement, 0)   # 关弹窗不计入「再来一局」次数
        # 弹窗关掉后只剩「再来一局」：下一轮立刻点（不受 20s 慢速重试拖累）
        self.shot = make_shot(self.template)
        self.clock.t += 1.0
        result2 = c.tick()
        self.assertIsNotNone(result2)
        th, tw = self.template.shape[:2]
        self.assertAlmostEqual(result2[0], REGION["left"] + 226 + tw // 2, delta=1)
        self.assertAlmostEqual(result2[1], REGION["top"] + 1130 + th // 2, delta=1)
        self.assertEqual(c.clicks_in_settlement, 1)

    def test_popup_visible_does_not_click_rematch_under_mask(self):
        """弹窗在时绝不能去点被遮罩吞掉的「再来一局」。"""
        popup_tpl = load_popup_template()
        c = self._make(shot=make_shot_with_popup(self.template, popup_tpl))
        for _ in range(6):                      # t0+0.5 .. t0+3.0（弹窗关闭冷却 4s 内）
            self.clock.t += 0.5
            res = c.tick()
            if res is not None:
                # 任何点击都只能是弹窗关闭点，且只在第一次关弹窗后冷却
                pw, ph = popup_tpl.shape[1], popup_tpl.shape[0]
                self.assertAlmostEqual(
                    res[0], REGION["left"] + POPUP_POS[0] + pw / 2.0 + POPUP_CLOSE_OFFSET[0], delta=2
                )
        self.assertEqual(c.clicks_in_settlement, 0)
        self.assertEqual(self.clicker.presses, 1)   # 冷却(4s)内只点一次关闭

    def test_missing_popup_template_still_clicks_rematch(self):
        """弹窗模板缺失时退化为原行为：只找「再来一局」。"""
        c = self._make(popup_template_path="no_such_popup_template.png")
        self.assertIsNone(c.tick())
        self.clock.t += 2.0
        self.assertIsNotNone(c.tick())
        self.assertEqual(self.clicker.presses, 1)
        self.assertEqual(c.clicks_in_settlement, 1)

    def test_promotion_screen_back_arrow_clicked_then_rematch_works(self):
        """排位赛升段「段位提升」整屏页：先点左下角返回箭头，回到普通结算屏后再点「再来一局」。"""
        promo_tpl = load_promo_template()
        c = self._make(shot=make_promo_shot(promo_tpl))
        self.assertIsNone(c.tick())             # 页面刚出现：确认中，不点
        self.assertEqual(self.clicker.presses, 0)
        self.clock.t += 1.0                     # 超过 PROMO_CONFIRM_SEC(1.0s)
        result = c.tick()
        self.assertIsNotNone(result)
        ph, pw = promo_tpl.shape[:2]
        expect_x = REGION["left"] + PROMO_POS[0] + pw / 2.0 + PROMO_CLICK_OFFSET[0]
        expect_y = REGION["top"] + PROMO_POS[1] + ph / 2.0 + PROMO_CLICK_OFFSET[1]
        self.assertAlmostEqual(result[0], expect_x, delta=2)
        self.assertAlmostEqual(result[1], expect_y, delta=2)
        self.assertEqual(c.clicks_in_settlement, 0)   # 点返回不计入「再来一局」次数
        # 返回普通结算屏后只剩「再来一局」：确认 2 秒后点击
        self.shot = make_shot(self.template)
        self.clock.t += 1.0
        self.assertIsNone(c.tick())             # 按钮首次出现，确认中
        self.clock.t += 1.0
        self.assertIsNone(c.tick())             # 只确认了 1.0s
        self.clock.t += 1.0
        result2 = c.tick()
        self.assertIsNotNone(result2)
        th, tw = self.template.shape[:2]
        self.assertAlmostEqual(result2[0], REGION["left"] + 226 + tw // 2, delta=1)
        self.assertAlmostEqual(result2[1], REGION["top"] + 1130 + th // 2, delta=1)
        self.assertEqual(c.clicks_in_settlement, 1)

    def test_promotion_screen_does_not_trigger_rematch(self):
        """段位提升页没有「再来一局」，冷却期内只能点一次返回箭头。"""
        promo_tpl = load_promo_template()
        c = self._make(shot=make_promo_shot(promo_tpl))
        clicks = 0
        for _ in range(6):                      # t0+0.5 .. t0+3.0（返回冷却 5s 内）
            self.clock.t += 0.5
            if c.tick() is not None:
                clicks += 1
        self.assertEqual(clicks, 1)
        self.assertEqual(c.clicks_in_settlement, 0)

    def test_missing_promotion_template_still_clicks_rematch(self):
        """段位提升模板缺失时退化为原行为：只找「再来一局」。"""
        c = self._make(promo_template_path="no_such_promotion_template.png")
        self.assertIsNone(c.tick())
        self.clock.t += 2.0
        self.assertIsNotNone(c.tick())
        self.assertEqual(self.clicker.presses, 1)
        self.assertEqual(c.clicks_in_settlement, 1)

    def test_real_template_exists(self):
        self.assertTrue(cv2.imread(TEMPLATE_PATH) is not None)
        self.assertTrue(cv2.imread(POPUP_TEMPLATE_PATH) is not None)
        self.assertTrue(cv2.imread(PROMO_TEMPLATE_PATH) is not None)


if __name__ == "__main__":
    unittest.main()
