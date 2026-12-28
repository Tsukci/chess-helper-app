"""自动走子（自动点击棋盘）的纯逻辑与流程测试（离线，不真正移动鼠标）。"""
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.chess.auto_player import (
    AutoPlayer,
    boards_equal,
    cell_to_screen,
    move_to_cells,
    validate_move_on_board,
)

# 棋盘数组坐标下的简单局面：红炮在 (7,7)，其余为空
def make_board(with_cannon=True):
    board = [["-"] * 9 for _ in range(10)]
    if with_cannon:
        board[7][7] = "C"
    return board


def make_coords():
    return {
        "x": [40 + i * 90 for i in range(9)],
        "y": [50 + j * 90 for j in range(10)],
    }


REGION = {"left": 100, "top": 200, "width": 400, "height": 450}


class FakeClicker:
    def __init__(self, on_click=None, start_pos=(10, 20)):
        self._pos = start_pos
        self.moves = []
        self.clicks = []
        self.on_click = on_click

    def get_position(self):
        return self._pos

    def move_to(self, x, y):
        self._pos = (int(x), int(y))
        self.moves.append(self._pos)

    def press(self):
        pass

    def release(self):
        self.clicks.append(self._pos)
        if self.on_click is not None:
            self.on_click(len(self.clicks), self._pos)


class FakeApi:
    def __init__(self, blocked=False, background=False, activate_ok=True, activate_fail_times=0):
        self.available = True
        self.blocked = blocked            # 点击点被别的窗口挡住
        self.background = background      # 游戏窗口不在前台
        self.activate_ok = activate_ok
        self.activate_fail_times = activate_fail_times  # 前 N 次置前尝试失败（模拟瞬时弹窗抢焦点）
        self.activated = []
        self.title = "JJ象棋"

    def window_title_at(self, x, y):
        return "别的窗口" if self.blocked else self.title

    def foreground_title(self):
        return "别的窗口" if self.background else self.title

    def find_windows(self, titles):
        return [1234]

    def activate_window(self, hwnd):
        self.activated.append(hwnd)
        if len(self.activated) <= self.activate_fail_times:
            return False
        if self.activate_ok:
            self.blocked = False
            self.background = False
        return self.activate_ok


class MoveCellsTests(unittest.TestCase):
    def test_red_move(self):
        # h2 -> (row 9-2=7, col 7)；e2 -> (row 7, col 4)
        self.assertEqual(move_to_cells("h2e2", True), (7, 7, 7, 4))

    def test_black_move(self):
        # a0 -> (row 0, col 8-0=8)；a1 -> (row 1, col 8)
        self.assertEqual(move_to_cells("a0a1", False), (0, 8, 1, 8))

    def test_invalid_moves(self):
        for bad in ("", "h2e", "z2e2", "a0aX", "h2e2x", None, 123):
            self.assertIsNone(move_to_cells(bad, True), bad)


class CellToScreenTests(unittest.TestCase):
    def test_mapping_matches_canvas_ratio(self):
        x, y = cell_to_screen(7, 7, REGION, make_coords())
        self.assertEqual(x, int(round(100 + 670 / 800 * 400)))
        self.assertEqual(y, int(round(200 + 680 / 900 * 450)))

    def test_out_of_range_or_bad_inputs(self):
        self.assertIsNone(cell_to_screen(10, 0, REGION, make_coords()))
        self.assertIsNone(cell_to_screen(0, 9, REGION, make_coords()))
        self.assertIsNone(cell_to_screen(0, 0, None, make_coords()))
        self.assertIsNone(cell_to_screen(0, 0, {"left": 0}, make_coords()))


class ValidateMoveTests(unittest.TestCase):
    def test_valid_move(self):
        cells, err = validate_move_on_board("h2e2", True, make_board())
        self.assertEqual(cells, (7, 7, 7, 4))
        self.assertEqual(err, "")

    def test_empty_source(self):
        _, err = validate_move_on_board("b2e2", True, make_board())
        self.assertIn("没有棋子", err)

    def test_wrong_side_piece(self):
        board = make_board(with_cannon=False)
        board[7][7] = "c"  # 黑炮
        _, err = validate_move_on_board("h2e2", True, board)
        self.assertIn("不属于我方", err)

    def test_own_piece_on_target(self):
        board = make_board()
        board[7][4] = "P"
        _, err = validate_move_on_board("h2e2", True, board)
        self.assertIn("己方棋子", err)

    def test_boards_equal(self):
        self.assertTrue(boards_equal(make_board(), make_board()))
        board2 = make_board()
        board2[0][0] = "R"
        self.assertFalse(boards_equal(make_board(), board2))
        self.assertFalse(boards_equal(None, make_board()))


class AutoPlayerTests(unittest.TestCase):
    def _make_player(self, *, state, clicker=None, api=None, enabled=True, active=True, notify=None, rng=None):
        board_coords = make_coords()
        notify_calls = []
        active_check = active if callable(active) else (lambda: active)
        player = AutoPlayer(
            enabled=enabled,
            active_check=active_check,
            board_provider=lambda: state["board"],
            region_provider=lambda: REGION,
            board_coords_provider=lambda: board_coords,
            game_titles_provider=lambda: ["JJ象棋"],
            clicker_factory=lambda: clicker,
            input_api=api if api is not None else FakeApi(),
            notify=notify or notify_calls.append,
            rng=rng,
        )
        player.CLICK_DELAY_MIN_SEC = 0.0
        player.CLICK_DELAY_MAX_SEC = 0.0
        player.CLICK_DELAY_HARD_MIN_SEC = 0.0
        player.CLICK_DELAY_HARD_MAX_SEC = 0.0
        player.MOVE_SETTLE_MIN_SEC = 0.0
        player.MOVE_SETTLE_MAX_SEC = 0.0
        player.CLICK_HOLD_MIN_SEC = 0.0
        player.CLICK_HOLD_MAX_SEC = 0.0
        player.BETWEEN_CLICKS_MIN_SEC = 0.0
        player.BETWEEN_CLICKS_MAX_SEC = 0.0
        player.RESTORE_DELAY_SEC = 0.0
        player.VERIFY_TIMEOUT_SEC = 0.08
        player.VERIFY_INTERVAL_SEC = 0.01
        player.ACTIVATE_WAIT_SEC = 0.0
        player.VISIBLE_RETRY_TIMEOUT_SEC = 0.0
        player.VISIBLE_RETRY_INTERVAL_SEC = 0.0
        self.addCleanup(player.shutdown)
        return player, notify_calls

    def test_disabled_or_not_auto_execute_rejected(self):
        clicker = FakeClicker()
        state = {"board": make_board()}
        player, _ = self._make_player(state=state, clicker=clicker, enabled=False)
        self.assertFalse(player.submit("h2e2", True, state["board"]))
        player.set_enabled(True)
        self.assertFalse(player.submit("h2e2", True, state["board"], auto_execute=False))
        time.sleep(0.05)
        self.assertEqual(clicker.clicks, [])

    def test_inactive_check_rejected(self):
        clicker = FakeClicker()
        state = {"board": make_board()}
        player, _ = self._make_player(state=state, clicker=clicker, active=False)
        self.assertFalse(player.submit("h2e2", True, state["board"]))
        time.sleep(0.05)
        self.assertEqual(clicker.clicks, [])

    def test_successful_click_sequence(self):
        state = {"board": make_board()}

        def on_click(count, _pos):
            if count == 2:  # 点完终点后，识别到的局面变成新局面
                state["board"] = make_board(with_cannon=False)

        clicker = FakeClicker(on_click=on_click)
        player, notify_calls = self._make_player(state=state, clicker=clicker)
        self.assertTrue(player.submit("h2e2", True, state["board"]))
        self.assertTrue(player.wait_idle(2.0))
        expected_src = cell_to_screen(7, 7, REGION, make_coords())
        expected_dst = cell_to_screen(7, 4, REGION, make_coords())
        self.assertEqual(clicker.clicks, [expected_src, expected_dst])
        # 光标最终回到原位
        self.assertEqual(clicker.moves[-1], (10, 20))
        self.assertEqual(notify_calls, [])
        # 同一局面同一着法重复推送会被去重
        self.assertFalse(player.submit("h2e2", True, make_board()))

    def test_stale_board_before_click_is_skipped(self):
        state = {"board": make_board()}
        clicker = FakeClicker()
        player, _ = self._make_player(state=state, clicker=clicker)
        player.CLICK_DELAY_MIN_SEC = 0.05
        player.CLICK_DELAY_MAX_SEC = 0.05
        player.BOARD_CHANGE_CONFIRM_SEC = 0.02
        self.assertTrue(player.submit("h2e2", True, state["board"]))
        state["board"] = make_board(with_cannon=False)  # 推荐过期：局面已变
        self.assertTrue(player.wait_idle(1.0))
        self.assertEqual(clicker.clicks, [])

    def test_blocked_window_aborts(self):
        state = {"board": make_board()}
        clicker = FakeClicker()
        api = FakeApi(blocked=True, activate_ok=False)
        player, notify_calls = self._make_player(state=state, clicker=clicker, api=api)
        self.assertTrue(player.submit("h2e2", True, state["board"]))
        self.assertTrue(player.wait_idle(1.0))
        self.assertEqual(clicker.clicks, [])
        self.assertTrue(any("自动走子" in m for m in notify_calls))
        self.assertEqual(api.activated, [1234])

    def test_background_window_is_activated_before_click(self):
        state = {"board": make_board()}

        def on_click(count, _pos):
            if count == 2:
                state["board"] = make_board(with_cannon=False)

        clicker = FakeClicker(on_click=on_click)
        api = FakeApi(background=True, activate_ok=True)
        player, notify_calls = self._make_player(state=state, clicker=clicker, api=api)
        self.assertTrue(player.submit("h2e2", True, state["board"]))
        self.assertTrue(player.wait_idle(2.0))
        self.assertEqual(api.activated, [1234])
        self.assertEqual(len(clicker.clicks), 2)
        self.assertEqual(notify_calls, [])

    def test_blocked_window_retries_until_unblocked(self):
        """瞬时被抢焦点（如外部弹窗）：前两次置前失败，第三次成功 → 正常点击，不误报失败。"""
        state = {"board": make_board()}

        def on_click(count, _pos):
            if count == 2:
                state["board"] = make_board(with_cannon=False)

        clicker = FakeClicker(on_click=on_click)
        api = FakeApi(blocked=True, activate_ok=True, activate_fail_times=2)
        player, notify_calls = self._make_player(state=state, clicker=clicker, api=api)
        player.VISIBLE_RETRY_TIMEOUT_SEC = 1.0
        player.VISIBLE_RETRY_INTERVAL_SEC = 0.01
        self.assertTrue(player.submit("h2e2", True, state["board"]))
        self.assertTrue(player.wait_idle(2.0))
        self.assertEqual(len(clicker.clicks), 2)
        self.assertEqual(api.activated, [1234, 1234, 1234])
        self.assertFalse(any("遮挡" in m or "不可用" in m for m in notify_calls), notify_calls)

    def test_persistent_occlusion_gives_up_after_retry_budget_without_clicking(self):
        """持续被遮挡：多次重试后仍失败 → 绝不点击，并提示窗口不可用。"""
        state = {"board": make_board()}
        clicker = FakeClicker()
        api = FakeApi(blocked=True, activate_ok=False)
        player, notify_calls = self._make_player(state=state, clicker=clicker, api=api)
        player.VISIBLE_RETRY_TIMEOUT_SEC = 0.12
        player.VISIBLE_RETRY_INTERVAL_SEC = 0.01
        started = time.monotonic()
        self.assertTrue(player.submit("h2e2", True, state["board"]))
        self.assertTrue(player.wait_idle(2.0))
        elapsed = time.monotonic() - started
        self.assertEqual(clicker.clicks, [])
        self.assertGreaterEqual(len(api.activated), 3)
        self.assertGreaterEqual(elapsed, 0.10)
        self.assertTrue(any("游戏窗口不可用" in m for m in notify_calls), notify_calls)

    def test_retry_wait_aborts_when_disabled(self):
        """重试等待期间自动走子被关闭 → 立刻停止重试且不点击。"""
        state = {"board": make_board()}
        clicker = FakeClicker()
        api = FakeApi(background=True, activate_ok=False)
        active = {"on": True}
        player, _ = self._make_player(state=state, clicker=clicker, api=api, active=lambda: active["on"])
        player.VISIBLE_RETRY_TIMEOUT_SEC = 3.0
        player.VISIBLE_RETRY_INTERVAL_SEC = 0.05
        self.assertTrue(player.submit("h2e2", True, state["board"]))
        time.sleep(0.12)
        active["on"] = False
        time.sleep(0.15)
        self.assertTrue(player.wait_idle(1.0))
        self.assertEqual(clicker.clicks, [])
        self.assertLessEqual(len(api.activated), 4)

    def test_activation_allows_click(self):
        state = {"board": make_board()}

        def on_click(count, _pos):
            if count == 2:
                state["board"] = make_board(with_cannon=False)

        clicker = FakeClicker(on_click=on_click)
        api = FakeApi(blocked=True, activate_ok=True)
        player, _ = self._make_player(state=state, clicker=clicker, api=api)
        self.assertTrue(player.submit("h2e2", True, state["board"]))
        self.assertTrue(player.wait_idle(2.0))
        self.assertEqual(len(clicker.clicks), 2)
        self.assertEqual(api.activated, [1234])

    def test_no_board_change_retries_then_notifies(self):
        state = {"board": make_board()}
        clicker = FakeClicker()  # 点击后棋盘一直不变
        player, notify_calls = self._make_player(state=state, clicker=clicker)
        self.assertTrue(player.submit("h2e2", True, state["board"]))
        self.assertTrue(player.wait_idle(2.0))
        self.assertEqual(len(clicker.clicks), 4)  # 两次尝试 × (起点+终点)
        self.assertTrue(any("未生效" in m for m in notify_calls))

    def test_stops_clicking_when_disabled(self):
        state = {"board": make_board()}
        clicker = FakeClicker()
        player, _ = self._make_player(state=state, clicker=clicker)
        player.CLICK_DELAY_MIN_SEC = 0.05
        player.CLICK_DELAY_MAX_SEC = 0.05
        self.assertTrue(player.submit("h2e2", True, state["board"]))
        player.set_enabled(False)
        time.sleep(0.15)
        self.assertEqual(clicker.clicks, [])

    def test_stale_board_during_wait_aborts_early(self):
        """等待期间画面持续变成别的局面 → 不等满随机时长就放弃，不点击。"""
        state = {"board": make_board()}
        clicker = FakeClicker()
        player, _ = self._make_player(state=state, clicker=clicker)
        player.CLICK_DELAY_MIN_SEC = 0.8
        player.CLICK_DELAY_MAX_SEC = 0.8
        player.VERIFY_INTERVAL_SEC = 0.02
        player.BOARD_CHANGE_CONFIRM_SEC = 0.12
        started = time.monotonic()
        self.assertTrue(player.submit("h2e2", True, state["board"]))
        time.sleep(0.08)
        state["board"] = make_board(with_cannon=False)
        self.assertTrue(player.wait_idle(1.5))
        elapsed = time.monotonic() - started
        self.assertEqual(clicker.clicks, [])
        self.assertLess(elapsed, 0.7)  # 在 0.8s 等待结束前就放弃

    def test_single_frame_glitch_does_not_cancel_wait(self):
        """单帧抖动（一闪而过、很快恢复一致）不应导致放弃等待。"""
        state = {"board": make_board()}
        clicker = FakeClicker()

        def on_click(count, _pos):
            if count == 2:
                state["board"] = make_board(with_cannon=False)

        clicker = FakeClicker(on_click=on_click)
        player, notify_calls = self._make_player(state=state, clicker=clicker)
        player.CLICK_DELAY_MIN_SEC = 0.3
        player.CLICK_DELAY_MAX_SEC = 0.3
        player.VERIFY_INTERVAL_SEC = 0.02
        player.BOARD_CHANGE_CONFIRM_SEC = 0.12
        self.assertTrue(player.submit("h2e2", True, state["board"]))
        time.sleep(0.06)
        good = state["board"]
        state["board"] = make_board(with_cannon=False)  # 只闪一下
        time.sleep(0.03)
        state["board"] = good
        self.assertTrue(player.wait_idle(2.0))
        self.assertEqual(len(clicker.clicks), 2)
        self.assertEqual(notify_calls, [])

    def test_random_delay_pause_varies_within_range(self):
        import random

        state = {"board": make_board()}
        clicker = FakeClicker()
        player, _ = self._make_player(state=state, clicker=clicker, rng=random.Random(20261229))
        recorded = []
        player._sleep = lambda s: recorded.append(s)
        samples = []
        for low, high in ((0.2, 0.9), (0.08, 0.22), (0.03, 0.06)):
            # 直接验证区间与随机性（每个区间取 20 次，不应全相同）
            vals = [player._pause(low, high) for _ in range(20)]
            self.assertTrue(all(low - 1e-9 <= v <= high + 1e-9 for v in vals), vals)
            self.assertGreater(len({round(v, 6) for v in vals}), 3, vals)
            samples.extend(vals)
        self.assertEqual(recorded, samples)

    def test_click_flow_waits_random_delay_before_clicking(self):
        import random

        state = {"board": make_board()}
        first_click_at = {}

        def on_click(count, _pos):
            if count == 1:
                first_click_at["t"] = time.monotonic()
            if count == 2:
                state["board"] = make_board(with_cannon=False)

        clicker = FakeClicker(on_click=on_click)
        player, _ = self._make_player(state=state, clicker=clicker, rng=random.Random(7))
        player.CLICK_DELAY_MIN_SEC = 0.25
        player.CLICK_DELAY_MAX_SEC = 0.35
        player.VERIFY_INTERVAL_SEC = 0.02
        started = time.monotonic()
        self.assertTrue(player.submit("h2e2", True, state["board"]))
        self.assertTrue(player.wait_idle(2.0))
        self.assertEqual(len(clicker.clicks), 2)
        # 第一段等待（点击前的随机延迟）确实发生在首次点击之前
        waited = first_click_at["t"] - started
        self.assertGreaterEqual(waited, 0.24)
        self.assertLessEqual(waited, 0.9)

    def test_default_delay_ranges_are_longer_and_difficulty_scaled(self):
        # 两个随机时间都比之前更长：落子前等待（简单 0.9–1.8 / 困难 2.0–3.5）与提子→落子间隔（0.22–0.62）
        self.assertGreaterEqual(AutoPlayer.CLICK_DELAY_MIN_SEC, 0.9)
        self.assertGreaterEqual(AutoPlayer.CLICK_DELAY_HARD_MAX_SEC, 3.0)
        self.assertGreater(AutoPlayer.CLICK_DELAY_HARD_MIN_SEC, AutoPlayer.CLICK_DELAY_MIN_SEC)
        self.assertGreaterEqual(AutoPlayer.BETWEEN_CLICKS_MIN_SEC, 0.2)
        self.assertGreaterEqual(AutoPlayer.BETWEEN_CLICKS_MAX_SEC, 0.5)
        state = {"board": make_board()}
        player, _ = self._make_player(state=state)
        player.CLICK_DELAY_MIN_SEC = AutoPlayer.CLICK_DELAY_MIN_SEC
        player.CLICK_DELAY_MAX_SEC = AutoPlayer.CLICK_DELAY_MAX_SEC
        player.CLICK_DELAY_HARD_MIN_SEC = AutoPlayer.CLICK_DELAY_HARD_MIN_SEC
        player.CLICK_DELAY_HARD_MAX_SEC = AutoPlayer.CLICK_DELAY_HARD_MAX_SEC
        easy = player._click_delay_range(0.0)
        mid = player._click_delay_range(0.5)
        hard = player._click_delay_range(1.0)
        self.assertEqual(easy, (AutoPlayer.CLICK_DELAY_MIN_SEC, AutoPlayer.CLICK_DELAY_MAX_SEC))
        self.assertEqual(hard, (AutoPlayer.CLICK_DELAY_HARD_MIN_SEC, AutoPlayer.CLICK_DELAY_HARD_MAX_SEC))
        self.assertTrue(easy[0] < mid[0] < hard[0])
        self.assertTrue(easy[1] < mid[1] < hard[1])
        # 越界难度被钳制
        self.assertEqual(player._click_delay_range(-1.0), easy)
        self.assertEqual(player._click_delay_range(9.0), hard)

    def test_submit_passes_difficulty_and_confirm_to_wait(self):
        state = {"board": make_board()}
        player, _ = self._make_player(state=state)
        player.CLICK_DELAY_MIN_SEC = 0.9
        player.CLICK_DELAY_MAX_SEC = 1.8
        player.CLICK_DELAY_HARD_MIN_SEC = 2.0
        player.CLICK_DELAY_HARD_MAX_SEC = 3.5
        captured = {}

        def fake_wait(board, low, high, confirm_sec=0.0):
            captured.update(low=low, high=high, confirm=confirm_sec)
            return 0.0, False  # 放弃点击

        player._wait_before_click = fake_wait
        self.assertTrue(player.submit("h2e2", True, state["board"], difficulty=0.8, confirm_sec=1.0))
        self.assertTrue(player.wait_idle(1.0))
        self.assertAlmostEqual(captured["low"], 0.9 + (2.0 - 0.9) * 0.8, places=6)
        self.assertAlmostEqual(captured["high"], 1.8 + (3.5 - 1.8) * 0.8, places=6)
        self.assertAlmostEqual(captured["confirm"], 1.0)

    def test_confirm_sec_extends_wait_before_click(self):
        state = {"board": make_board()}
        first_click_at = {}

        def on_click(count, _pos):
            if count == 1:
                first_click_at["t"] = time.monotonic()
            if count == 2:
                state["board"] = make_board(with_cannon=False)

        clicker = FakeClicker(on_click=on_click)
        player, _ = self._make_player(state=state, clicker=clicker)
        player.VERIFY_INTERVAL_SEC = 0.02
        player.CLICK_DELAY_MIN_SEC = 0.05
        player.CLICK_DELAY_MAX_SEC = 0.05
        started = time.monotonic()
        self.assertTrue(player.submit("h2e2", True, state["board"], confirm_sec=0.25))
        self.assertTrue(player.wait_idle(2.0))
        self.assertEqual(len(clicker.clicks), 2)
        self.assertGreaterEqual(first_click_at["t"] - started, 0.24)


if __name__ == "__main__":
    unittest.main()
