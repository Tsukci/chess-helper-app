import os
import sys
import unittest
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.chess import board_locator as bl

# 本机 JJ 窗口（实局 2026-12-29 01:15 快照）：748x1362
WIN = {'left': 1695, 'top': 85, 'width': 748, 'height': 1362}
GOOD = {'left': 1715, 'top': 406, 'width': 708, 'height': 765}


class TestRegionPlausible(unittest.TestCase):
    """JJ 棋盘区域几何合理性：拒绝结算屏缩小棋盘与残局漂移检测。"""

    def test_accepts_normal_board_region(self):
        self.assertTrue(bl._region_plausible(GOOD, WIN))
        self.assertTrue(bl._region_plausible({'left': 1714, 'top': 404, 'width': 708, 'height': 765}, WIN))

    def test_rejects_settlement_shrunken_board(self):
        # 胜利结算屏 / 启动时在结算屏检测到的缩小棋盘
        self.assertFalse(bl._region_plausible({'left': 1792, 'top': 367, 'width': 561, 'height': 854}, WIN))

    def test_rejects_drifted_endgame_detections(self):
        # 残局棋子稀少时实局出现过的漂移结果（01:15 复测日志）
        self.assertFalse(bl._region_plausible({'left': 1702, 'top': 367, 'width': 728, 'height': 854}, WIN))
        self.assertFalse(bl._region_plausible({'left': 1713, 'top': 367, 'width': 728, 'height': 854}, WIN))
        self.assertFalse(bl._region_plausible({'left': 1899, 'top': 431, 'width': 528, 'height': 674}, WIN))


class TestCalibrationLock(unittest.TestCase):
    def setUp(self):
        bl.reset_grid_calibration()
        self.addCleanup(bl.reset_grid_calibration)

    def test_calibration_follows_window_translation_only(self):
        bl._lock_calibration(WIN, GOOD)
        moved = dict(WIN, left=1500, top=60)
        r = bl._calibrated_region_for(moved)
        # 窗口左移 195、上移 25 → 区域同步平移，尺寸不变
        self.assertEqual(r, {'left': 1520, 'top': 381, 'width': 708, 'height': 765})
        # 窗口尺寸变化（缩放）→ 不沿用旧标定，需要重新检测
        resized = dict(WIN, width=900, height=1500)
        self.assertIsNone(bl._calibrated_region_for(resized))

    def test_no_calibration_returns_none(self):
        self.assertIsNone(bl._calibrated_region_for(WIN))

    def test_single_detection_does_not_lock_until_confirmed(self):
        # 单次检测（可能来自过场/开局动画帧）不锁存
        self.assertFalse(bl._note_grid_detection(WIN, GOOD))
        self.assertIsNone(bl._calibrated_region_for(WIN))
        # 第二次一致 → 锁存
        self.assertTrue(bl._note_grid_detection(WIN, dict(GOOD)))
        self.assertEqual(bl._calibrated_region_for(WIN), GOOD)

    def test_inconsistent_detections_do_not_lock(self):
        drifted = {'left': 1704, 'top': 439, 'width': 739, 'height': 765}
        self.assertFalse(bl._note_grid_detection(WIN, drifted))
        # 第二次变成正常标定：与上一次差距过大 → 不锁存，改为以新值作为待确认候选
        self.assertFalse(bl._note_grid_detection(WIN, GOOD))
        self.assertIsNone(bl._calibrated_region_for(WIN))
        # 再来一次一致的正常标定 → 锁存
        self.assertTrue(bl._note_grid_detection(WIN, dict(GOOD, left=1716)))
        self.assertEqual(bl._calibrated_region_for(WIN)['left'], 1716)

    def test_confirmation_survives_window_move(self):
        self.assertFalse(bl._note_grid_detection(WIN, GOOD))
        moved = dict(WIN, left=1500, top=60)
        shifted = {'left': GOOD['left'] - 195, 'top': GOOD['top'] - 25,
                   'width': GOOD['width'], 'height': GOOD['height']}
        self.assertTrue(bl._note_grid_detection(moved, shifted))
        self.assertIsNotNone(bl._calibrated_region_for(moved))


class TestResolveUsesLockedCalibration(unittest.TestCase):
    """连续截图每帧解析区域：首次检测后锁存，不再每 3 秒重跑格线检测（残局漂移根因）。"""

    def setUp(self):
        bl.reset_grid_calibration()
        self.addCleanup(bl.reset_grid_calibration)

    def _make_locator(self, win):
        loc = bl.BoardLocator.__new__(bl.BoardLocator)
        loc.context = SimpleNamespace(platform='JJ')
        loc.board_fractions = None
        loc.base_window_bounds = None
        loc.detect_calls = []

        def find_game_window(platform):
            return {'region': dict(win), 'left': win['left'], 'top': win['top']}

        def fake_detect(w):
            loc.detect_calls.append((w['left'], w['top']))
            reg = {'left': w['left'] + 20, 'top': w['top'] + 321, 'width': 708, 'height': 765}
            bl._note_grid_detection(w, reg)  # 模拟真实 _detect_jj_grid 的成功登记
            return reg

        loc.find_game_window = find_game_window
        loc._detect_jj_grid = fake_detect
        return loc

    def test_detects_twice_then_locks_and_reuses(self):
        loc = self._make_locator(WIN)
        first = loc.resolve_current_board_region()
        second = loc.resolve_current_board_region()
        self.assertEqual(first, GOOD)
        self.assertEqual(second, GOOD)
        # 两次一致后锁存：之后不再调用检测
        for _ in range(5):
            self.assertEqual(loc.resolve_current_board_region(), GOOD)
        self.assertEqual(len(loc.detect_calls), 2)

    def test_follows_window_move_after_lock(self):
        loc = self._make_locator(WIN)
        loc.resolve_current_board_region()
        loc.resolve_current_board_region()
        moved = dict(WIN, left=1500, top=60)
        loc.find_game_window = lambda platform: {'region': dict(moved)}
        r = loc.resolve_current_board_region()
        self.assertEqual(r, {'left': 1520, 'top': 381, 'width': 708, 'height': 765})
        self.assertEqual(len(loc.detect_calls), 2)

    def test_recalibrates_after_window_resize(self):
        loc = self._make_locator(WIN)
        loc.resolve_current_board_region()
        loc.resolve_current_board_region()
        bigger = {'left': 1500, 'top': 60, 'width': 900, 'height': 1500}
        loc.find_game_window = lambda platform: {'region': dict(bigger)}
        r = loc.resolve_current_board_region()
        self.assertEqual(len(loc.detect_calls), 3)
        self.assertEqual((r['left'], r['top']), (1520, 381))


class TestScheduleBoardRelocate(unittest.TestCase):
    """后台重定位：不阻塞识别线程、防并发/频率限制、JJ 已有锁存标定时跳过慢速检测。"""

    def setUp(self):
        bl.reset_grid_calibration()
        self._reset_state()
        self.addCleanup(bl.reset_grid_calibration)
        self.addCleanup(self._reset_state)

    @staticmethod
    def _reset_state():
        with bl._RELOCATE_LOCK:
            bl._RELOCATE_STATE.update(running=False, last_start=0.0)

    @staticmethod
    def _wait_not_running(timeout=2.0):
        import time
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with bl._RELOCATE_LOCK:
                if not bl._RELOCATE_STATE["running"]:
                    return True
            time.sleep(0.005)
        return False

    def _fake_locator_cls(self, platform_name):
        calls = []
        done = bl.threading.Event()

        class _FakeLocator:
            def __init__(self):
                self.context = SimpleNamespace(platform=platform_name)

            def find_game_window(self, p):
                return {'region': dict(WIN)}

            def handle_locating_board_tasks(self):
                calls.append(1)
                done.set()

        return _FakeLocator, calls, done

    def test_runs_in_background_and_is_throttled(self):
        import time
        from unittest import mock

        fake_cls, calls, _done = self._fake_locator_cls('XX')
        with mock.patch.object(bl, 'BoardLocator', fake_cls):
            self.assertTrue(bl.schedule_board_relocate('test', min_interval=8.0))
            self.assertTrue(self._wait_not_running())
            self.assertEqual(len(calls), 1)
            # 频率限制：紧接着再请求被拒绝
            self.assertFalse(bl.schedule_board_relocate('test', min_interval=8.0))
            self.assertEqual(len(calls), 1)
            # 模拟间隔已过 → 允许再次调度
            with bl._RELOCATE_LOCK:
                bl._RELOCATE_STATE['last_start'] = time.time() - 100.0
            self.assertTrue(bl.schedule_board_relocate('test', min_interval=8.0))
            self.assertTrue(self._wait_not_running())
            self.assertEqual(len(calls), 2)

    def test_rejects_concurrent_schedule(self):
        with bl._RELOCATE_LOCK:
            bl._RELOCATE_STATE['running'] = True
        self.assertFalse(bl.schedule_board_relocate('test', min_interval=0.0))

    def test_skips_slow_detection_when_jj_calibration_locked(self):
        from unittest import mock

        bl._lock_calibration(WIN, GOOD)
        fake_cls, calls, _done = self._fake_locator_cls('JJ')
        with mock.patch.object(bl, 'BoardLocator', fake_cls):
            self.assertTrue(bl.schedule_board_relocate('settlement_exit', min_interval=0.0))
            self.assertTrue(self._wait_not_running())
            self.assertEqual(calls, [])

    def test_runs_for_jj_without_calibration(self):
        from unittest import mock

        fake_cls, calls, done = self._fake_locator_cls('JJ')
        with mock.patch.object(bl, 'BoardLocator', fake_cls):
            self.assertTrue(bl.schedule_board_relocate('settlement_exit', min_interval=0.0))
            self.assertTrue(done.wait(2.0))
            self.assertTrue(self._wait_not_running())
            self.assertEqual(len(calls), 1)

    def test_failure_does_not_leave_running_flag_set(self):
        from unittest import mock

        class _BoomLocator:
            def __init__(self):
                self.context = SimpleNamespace(platform='XX')

            def handle_locating_board_tasks(self):
                raise RuntimeError('boom')

        with mock.patch.object(bl, 'BoardLocator', _BoomLocator):
            self.assertTrue(bl.schedule_board_relocate('test', min_interval=0.0))
            self.assertTrue(self._wait_not_running())
        # 失败后状态复位，下一次调度不被永久卡死
        with bl._RELOCATE_LOCK:
            bl._RELOCATE_STATE['last_start'] = 0.0
        fake_cls, calls, _done = self._fake_locator_cls('XX')
        with mock.patch.object(bl, 'BoardLocator', fake_cls):
            self.assertTrue(bl.schedule_board_relocate('test', min_interval=0.0))
            self.assertTrue(self._wait_not_running())
            self.assertEqual(len(calls), 1)


if __name__ == '__main__':
    unittest.main()
