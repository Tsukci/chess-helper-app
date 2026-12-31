"""应用内巡查（卡住自愈阶梯 L1→L4）单元测试。"""
import json
import os
import tempfile
import unittest

import cv2
import numpy as np

from app.chess.patrol import PatrolController
from app.tools.utils import resource_path

WIN = {
    "title": "JJ象棋",
    "region": {"left": 1741, "top": 129, "width": 757, "height": 1369},
}


class FakeClock:
    def __init__(self, t=1000.0):
        self.t = float(t)

    def now(self):
        return self.t

    def advance(self, seconds):
        self.t += float(seconds)


class FakeAPI:
    def __init__(self, foreground="JJ象棋", title_at="JJ象棋", minimized=False, activate_ok=True):
        self.available = True
        self.foreground = foreground
        self.title_at = title_at
        self.minimized = minimized
        self.activate_ok = activate_ok
        self.activated = 0

    def find_windows(self, titles):
        return [111]

    def foreground_title(self):
        return self.foreground

    def window_title_at(self, x, y):
        return self.title_at

    def is_minimized(self, hwnd):
        return bool(self.minimized)

    def activate_window(self, hwnd):
        self.activated += 1
        if not self.activate_ok:
            return False
        self.foreground = "JJ象棋"
        self.minimized = False
        return True


class FakeClicker:
    def __init__(self):
        self.clicks = []
        self.pos = (0, 0)

    def get_position(self):
        return self.pos

    def move_to(self, x, y):
        self.pos = (int(x), int(y))

    def press(self):
        pass

    def release(self):
        self.clicks.append(tuple(self.pos))


class FakeKimi:
    configured = True

    def __init__(self, reply='{"cause":"弹窗","action":{"type":"click","x":100,"y":200},"confidence":0.9}',
                 balance=10.0, error=None):
        self.reply = reply
        self.balance_value = balance
        self.error = error
        self.calls = 0
        self.prompts = []
        self.kwargs = []
        self.images = []

    def balance(self):
        if self.error and "balance" in self.error:
            raise RuntimeError(self.error)
        return {"available": self.balance_value, "voucher": 0.0, "cash": self.balance_value}

    def analyze_image(self, prompt, image_bytes, **kwargs):
        self.calls += 1
        self.prompts.append(prompt)
        self.kwargs.append(kwargs)
        self.images.append(image_bytes)
        if self.error and "balance" not in self.error:
            raise RuntimeError(self.error)
        return self.reply


class PatrolTestBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmpdir = self._tmp.name
        self.clock = FakeClock(1000.0)
        self.api = FakeAPI()
        self.clicker = FakeClicker()
        self.kimi = FakeKimi()
        self.window = dict(WIN)
        self.shot_img = np.zeros((1369, 757, 3), dtype=np.uint8)
        self.notifications = []
        self.detections = {}
        self.flags = {"enabled": True, "active": True, "auto_play": True, "interval": None}
        self.kimi_enabled = True

    def tearDown(self):
        self._tmp.cleanup()

    def make_patrol(self):
        p = PatrolController(
            enabled_check=lambda: self.flags["enabled"],
            active_check=lambda: self.flags["active"],
            auto_play_check=lambda: self.flags["auto_play"],
            window_provider=lambda: self.window,
            game_titles_provider=lambda: ["JJ象棋"],
            shot_fn=lambda region: self.shot_img,
            full_shot_fn=lambda: self.shot_img[:120, :120].copy(),
            classifier=lambda shot, region: self.detections,
            clicker_factory=lambda: self.clicker,
            input_api=self.api,
            kimi_client_factory=lambda: self.kimi,
            kimi_enabled=self.kimi_enabled,
            kimi_usage_path=os.path.join(self.tmpdir, "usage.json"),
            ticket_dir=os.path.join(self.tmpdir, "patrol_root"),
            notify=self.notifications.append,
            now_fn=self.clock.now,
            interval_provider=lambda: self.flags["interval"],
            date_fn=lambda: "2026-12-30",
        )
        return p

    def run_until(self, p, end_abs_t, step=2.0):
        while self.clock.t < end_abs_t:
            self.clock.advance(step)
            p.tick()


class TestPatrolBasics(PatrolTestBase):
    def test_no_escalation_while_board_changes(self):
        p = self.make_patrol()
        board = np.zeros((10, 9), dtype=object)
        p.tick()
        p.note_board(board)
        for _ in range(20):
            self.clock.advance(20)
            board = board.copy()
            board[0, 0] = _
            p.note_board(board)
            p.tick()
        self.assertEqual(p.status()["stage"], 0)
        self.assertEqual(self.clicker.clicks, [])
        self.assertEqual(self.kimi.calls, 0)
        self.assertEqual(self.notifications, [])

    def test_paused_when_disabled_or_auto_play_off(self):
        p = self.make_patrol()
        p.tick()
        self.clock.advance(80)
        self.flags["enabled"] = False
        p.tick()
        self.flags["enabled"] = True
        p.tick()  # 重新武装：停滞从此刻重新计时
        self.clock.advance(20)
        p.tick()
        self.assertEqual(p.status()["stage"], 0)
        self.flags["auto_play"] = False
        self.clock.advance(500)
        p.tick()
        self.assertEqual(p.status()["stage"], 0)
        self.assertEqual(self.api.activated, 0)
        self.assertEqual(self.kimi.calls, 0)

    def test_different_board_resets_incident(self):
        p = self.make_patrol()
        p.tick()
        self.clock.advance(160)
        self.detections = {"match_ended": (400.0, 670.0, 0.99, 1.0)}
        p.tick()
        self.assertEqual(p.status()["stage"], 2)
        b1 = [["" for _ in range(9)] for _ in range(10)]
        p.note_board(b1)
        st = p.status()
        self.assertEqual(st["stage"], 0)
        self.assertEqual(st["screen_actions"], 0)
        self.assertIn("巡查: 对局已恢复", self.notifications)
        # 同一个棋盘重复上报不算进度
        self.clock.advance(80)
        p.tick()
        self.assertEqual(p.status()["stage"], 1)
        p.note_board([row[:] for row in b1])
        self.assertEqual(p.status()["stage"], 1)

    def test_activity_note_resets_incident(self):
        p = self.make_patrol()
        p.tick()
        self.clock.advance(160)
        self.detections = {"match_ended": (400.0, 670.0, 0.99, 1.0)}
        p.tick()
        self.assertEqual(p.status()["stage"], 2)
        p.note_activity("已确认落子")
        self.assertEqual(p.status()["stage"], 0)
        self.assertEqual(p.status()["screen_actions"], 0)

    def test_rematch_clicks_do_not_starve_l2_modal_handling(self):
        """盲点「再来一局」（按钮被比赛结束弹窗挡住）不能重置停滞计时，L2 必须照常点「确定」。"""
        p = self.make_patrol()
        self.detections = {"match_ended": (400.0, 670.0, 0.99, 1.0)}
        p.tick()
        # 模拟续局每 10 秒点一次「再来一局」，但弹窗一直没被关掉
        for _ in range(16):
            self.clock.advance(10)
            p.note_rematch_click()
            p.tick()
        st = p.status()
        self.assertGreaterEqual(st["screen_actions"], 1)  # 已进入 L2 并点击「确定」
        self.assertTrue(self.clicker.clicks)  # 实际发出了屏幕点击
        self.assertNotIn("巡查: 对局已恢复", self.notifications)  # 不是被盲点重置掉

    def test_interval_provider_applied_and_derives_thresholds(self):
        p = self.make_patrol()
        self.flags["interval"] = 30
        p.tick()
        p.tick()
        self.assertEqual(p.SOFT_STALL_SEC, 30.0)
        self.assertEqual(p.HARD_STALL_SEC, 60.0)
        self.assertAlmostEqual(p.KIMI_MIN_STALL_SEC, 96.0, places=3)
        self.assertAlmostEqual(p.TICKET_AFTER_SEC, 240.0, places=3)
        self.clock.advance(31)
        p.tick()
        self.assertEqual(p.status()["stage"], 1)

    def test_set_interval_clamps(self):
        p = self.make_patrol()
        p.set_interval(1)
        self.assertEqual(p.SOFT_STALL_SEC, 10.0)
        p.set_interval(999999)
        self.assertEqual(p.SOFT_STALL_SEC, 7200.0)
        p.set_interval(75)
        self.assertEqual(p.SOFT_STALL_SEC, 75.0)
        self.assertEqual(p.HARD_STALL_SEC, 150.0)


class TestPatrolL1Window(PatrolTestBase):
    def test_soft_stage_brings_background_window_to_front(self):
        self.api = FakeAPI(foreground="WorkBuddy")
        p = self.make_patrol()
        p.tick()
        self.clock.advance(80)
        p.tick()
        self.assertEqual(p.status()["stage"], 1)
        self.assertEqual(self.api.activated, 1)
        self.assertTrue(any("已置前" in n for n in self.notifications))
        self.assertEqual(self.clicker.clicks, [])

    def test_soft_stage_restores_minimized_window(self):
        self.api = FakeAPI(minimized=True)
        p = self.make_patrol()
        p.tick()
        self.clock.advance(80)
        p.tick()
        self.assertEqual(self.api.activated, 1)
        self.assertTrue(any("已恢复" in n for n in self.notifications))
        self.assertEqual(p.status()["soft_attempts"], 1)

    def test_soft_stage_does_nothing_when_window_normal(self):
        p = self.make_patrol()
        p.tick()
        self.clock.advance(80)
        p.tick()
        self.assertEqual(self.api.activated, 0)
        self.assertEqual(self.notifications, [])
        self.assertEqual(p.status()["soft_attempts"], 1)

    def test_soft_stage_retries_every_interval(self):
        self.api = FakeAPI(minimized=True, activate_ok=False)
        p = self.make_patrol()
        p.tick()
        self.clock.advance(80)
        p.tick()
        self.assertEqual(self.api.activated, 1)
        self.clock.advance(20)
        p.tick()  # 未到 SOFT_RETRY(30s)
        self.assertEqual(self.api.activated, 1)
        self.clock.advance(15)
        p.tick()
        self.assertEqual(self.api.activated, 2)


class TestPatrolL2Screen(PatrolTestBase):
    def test_unknown_screen_never_clicks(self):
        self.kimi_enabled = False
        p = self.make_patrol()
        p.tick()
        self.run_until(p, 1000.0 + 400)
        self.assertEqual(self.clicker.clicks, [])
        self.assertGreaterEqual(p.status()["unknown_screen_seen"], 2)
        self.assertEqual(p.status()["screen_actions"], 0)

    def test_match_ended_popup_click_then_lobby_10min(self):
        p = self.make_patrol()
        p.tick()
        self.clock.advance(160)
        self.detections = {"match_ended": (400.0, 670.0, 0.99, 1.0)}
        p.tick()
        # 模板中心(400,670)+偏移(-22,115) → 窗口内(378,785) → 屏幕(1741+378, 129+785)
        self.assertEqual(self.clicker.clicks, [(2119, 914)])
        self.assertTrue(any("比赛已经结束" in n for n in self.notifications))
        st = p.status()
        self.assertEqual(st["stage"], 2)
        self.assertEqual(st["screen_actions"], 1)
        # 4 秒内不重复动作
        self.clock.advance(2)
        p.tick()
        self.assertEqual(len(self.clicker.clicks), 1)
        # 大厅出现后点「10分钟」
        self.detections = {"lobby_10min": (301.0, 1032.0, 0.98, 1.0)}
        self.clock.advance(3)
        p.tick()
        self.assertEqual(self.clicker.clicks[-1], (1741 + 301, 129 + 1032))
        self.assertTrue(any("10分钟" in n for n in self.notifications))
        self.assertEqual(p.status()["screen_actions"], 2)

    def test_screen_actions_capped(self):
        self.kimi_enabled = False  # 只看 L2 确定性点击的上限
        p = self.make_patrol()
        p.tick()
        self.detections = {"match_ended": (400.0, 670.0, 0.99, 1.0)}
        self.run_until(p, 1000.0 + 500, step=1.0)
        self.assertEqual(p.status()["screen_actions"], p.MAX_SCREEN_ACTIONS)
        self.assertEqual(len(self.clicker.clicks), p.MAX_SCREEN_ACTIONS)

    def test_blocked_click_is_skipped(self):
        self.api = FakeAPI(foreground="WorkBuddy", title_at="WorkBuddy", activate_ok=False)
        p = self.make_patrol()
        p.VISIBLE_RETRY_TIMEOUT_SEC = 0.0
        p.tick()
        self.clock.advance(160)
        self.detections = {"match_ended": (400.0, 670.0, 0.99, 1.0)}
        p.tick()
        self.assertEqual(self.clicker.clicks, [])
        self.assertEqual(p.status()["screen_actions"], 0)

    def test_real_templates_exist_and_classify(self):
        p = self.make_patrol()
        tpl_popup = p._get_template("match_ended")
        tpl_lobby = p._get_template("lobby_10min")
        self.assertIsNotNone(tpl_popup)
        self.assertIsNotNone(tpl_lobby)
        self.assertEqual(tpl_popup.shape[:2], (104, 480))
        self.assertEqual(tpl_lobby.shape[:2], (60, 142))

        # 用模板本身贴到合成截图里，验证默认分类器能找到它们
        p._classifier = None
        canvas = np.full((1369, 757, 3), 30, dtype=np.uint8)
        h, w = tpl_popup.shape[:2]
        canvas[618:618 + h, 160:160 + w] = tpl_popup
        dets = p._classify(canvas, WIN["region"])
        self.assertIn("match_ended", dets)
        cx, cy, score, _sc = dets["match_ended"]
        self.assertAlmostEqual(cx, 160 + w / 2.0, delta=3)
        self.assertAlmostEqual(cy, 618 + h / 2.0, delta=3)
        self.assertGreater(score, 0.95)

        canvas2 = np.full((1369, 757, 3), 30, dtype=np.uint8)
        h2, w2 = tpl_lobby.shape[:2]
        canvas2[1002:1002 + h2, 230:230 + w2] = tpl_lobby
        dets2 = p._classify(canvas2, WIN["region"])
        self.assertIn("lobby_10min", dets2)
        self.assertAlmostEqual(dets2["lobby_10min"][0], 230 + w2 / 2.0, delta=3)

        noise = np.random.RandomState(7).randint(0, 255, (1369, 757, 3), dtype=np.uint8)
        self.assertEqual(p._classify(noise, WIN["region"]), {})


class TestPatrolL3Kimi(PatrolTestBase):
    def _reach_stage3(self, p, extra=260):
        p.tick()
        self.run_until(p, 1000.0 + extra)

    def test_kimi_click_maps_sent_image_coordinates(self):
        p = self.make_patrol()
        self._reach_stage3(p)
        self.assertEqual(self.kimi.calls, 1)
        self.assertEqual(len(self.clicker.clicks), 1)
        px, py = self.clicker.clicks[0]
        self.assertEqual(px, 1921)  # 1741 + round(100 * 757/420)
        self.assertEqual(py, 489)
        imgs = self.kimi.images[0]
        self.assertTrue(imgs[:3] == b"\xff\xd8\xff")  # JPEG
        self.assertEqual(self.kimi.kwargs[0].get("reasoning_effort"), "low")
        self.assertEqual(self.kimi.kwargs[0].get("max_tokens"), p.KIMI_MAX_TOKENS)
        self.assertIn("只输出一行 JSON", self.kimi.prompts[0])
        st = p.status()
        self.assertEqual(st["kimi_calls_incident"], 1)
        self.assertEqual(st["stage"], 3)
        self.assertEqual(st["kimi_last_result"]["action"], "click")
        self.assertTrue(any("Kimi 诊断" in n for n in self.notifications))

    def test_kimi_none_action_does_not_click(self):
        self.kimi = FakeKimi(reply='{"cause":"正常等待对方思考","action":{"type":"none"},"confidence":0.8}')
        p = self.make_patrol()
        self._reach_stage3(p, extra=300)
        self.assertEqual(self.kimi.calls, 1)
        self.assertEqual(self.clicker.clicks, [])
        self.assertEqual(p.status()["kimi_last_result"]["action"], "none")

    def test_kimi_respects_incident_interval_and_daily_limits(self):
        p = self.make_patrol()
        self._reach_stage3(p, extra=260)
        self.assertEqual(self.kimi.calls, 1)
        self.run_until(p, 1000.0 + 320)
        self.assertEqual(self.kimi.calls, 1)  # 120s 间隔未到
        self.run_until(p, 1000.0 + 400)
        self.assertEqual(self.kimi.calls, 2)
        self.run_until(p, 1000.0 + 560)
        self.assertEqual(self.kimi.calls, 2)  # 每次停滞最多 2 次
        st = p.status()
        self.assertEqual(st["kimi_calls_incident"], 2)
        self.assertEqual(st["kimi_daily"], 2)
        with open(os.path.join(self.tmpdir, "usage.json"), encoding="utf-8") as f:
            usage = json.load(f)
        self.assertEqual(usage, {"date": "2026-12-30", "count": 2})

    def test_kimi_skipped_when_balance_low(self):
        self.kimi = FakeKimi(balance=1.0)
        p = self.make_patrol()
        self._reach_stage3(p, extra=400)
        self.assertEqual(self.kimi.calls, 0)
        self.assertEqual(self.clicker.clicks, [])

    def test_kimi_skipped_when_daily_limit_reached(self):
        p = self.make_patrol()
        p._kimi_daily_count = p.KIMI_DAILY_LIMIT
        self._reach_stage3(p, extra=400)
        self.assertEqual(self.kimi.calls, 0)

    def test_kimi_skipped_when_disabled_or_unconfigured(self):
        self.kimi_enabled = False
        p = self.make_patrol()
        self._reach_stage3(p, extra=400)
        self.assertEqual(self.kimi.calls, 0)

        self.kimi_enabled = True
        fake = FakeKimi()
        fake.configured = False
        self.kimi = fake
        p2 = self.make_patrol()
        self._reach_stage3(p2, extra=400)
        self.assertEqual(self.kimi.calls, 0)

    def test_kimi_error_counts_and_backs_off(self):
        self.kimi = FakeKimi(error="HTTP 500: oops")
        p = self.make_patrol()
        self._reach_stage3(p, extra=260)
        self.assertEqual(self.kimi.calls, 1)
        self.assertEqual(self.clicker.clicks, [])
        self.assertTrue(any("Kimi" in n and "失败" in n for n in self.notifications))
        self.assertIsNotNone(p.status()["kimi_last_result"]["error"])

    def test_kimi_usage_persisted_across_instances(self):
        p = self.make_patrol()
        self._reach_stage3(p, extra=260)
        self.assertEqual(self.kimi.calls, 1)
        self.clock2 = FakeClock(5000.0)
        self.clock = self.clock2
        self.kimi2 = FakeKimi()
        self.kimi = self.kimi2
        p2 = self.make_patrol()
        self.assertEqual(p2._kimi_daily_count, 1)

    def test_parse_kimi_reply_variants(self):
        parse = PatrolController._parse_kimi_reply
        r = parse('```json\n{"cause":"广告","action":{"type":"click","x":"12","y":34.6},"confidence":"0.7"}\n```')
        self.assertEqual(r["action_type"], "click")
        self.assertEqual((r["x"], r["y"]), (12, 35))
        self.assertEqual(r["confidence"], 0.7)
        self.assertIsNone(parse("not json"))
        self.assertIsNone(parse(""))
        r2 = parse('前缀 {"cause":"没动作"} 后缀')
        self.assertEqual(r2["action_type"], "none")
        r3 = parse('{"action":{"type":"click","x":"bad","y":1}}')
        self.assertEqual(r3["action_type"], "none")
        r4 = parse('{"action":{"type":"scroll","x":1,"y":2}}')
        self.assertEqual(r4["action_type"], "scroll")


class TestPatrolL4Ticket(PatrolTestBase):
    def test_ticket_written_after_threshold_with_evidence(self):
        self.kimi_enabled = False
        p = self.make_patrol()
        p.tick()
        self.run_until(p, 1000.0 + 580)
        self.assertFalse(p.status()["ticket_written"])
        self.run_until(p, 1000.0 + 610)
        st = p.status()
        self.assertTrue(st["ticket_written"])
        tdir = st["last_ticket_dir"]
        self.assertTrue(os.path.isdir(tdir))
        self.assertTrue(any("WorkBuddy 工单" in n for n in self.notifications))
        for name in ("ticket.json", "README.md", "log_tail.txt", "game.png", "full.png"):
            self.assertTrue(os.path.exists(os.path.join(tdir, name)), name)
        with open(os.path.join(tdir, "ticket.json"), encoding="utf-8") as f:
            ticket = json.load(f)
        self.assertEqual(ticket["schema"], "chess-patrol-ticket/1")
        self.assertGreaterEqual(ticket["stall_seconds"], 600)
        self.assertEqual(ticket["window_title"], "JJ象棋")
        self.assertEqual(ticket["attempts"]["L2_unknown_screens"] >= 2, True)
        self.assertIsNone(ticket["kimi"])
        self.assertTrue(len(ticket["recent_events"]) >= 2)
        self.assertEqual(ticket["files"]["game"], "game.png")
        self.assertEqual(ticket["files"]["full"], "full.png")

    def test_ticket_not_duplicated_same_incident(self):
        p = self.make_patrol()
        p.tick()
        self.run_until(p, 1000.0 + 620)
        st = p.status()
        first = st["last_ticket_dir"]
        self.assertTrue(st["ticket_written"])
        n_before = len(self.notifications)
        self.run_until(p, 1000.0 + 2500)
        self.assertEqual(p.status()["last_ticket_dir"], first)
        tickets = os.listdir(os.path.join(self.tmpdir, "patrol_root", "tickets"))
        self.assertEqual(len(tickets), 1)
        self.assertEqual(sum(1 for n in self.notifications if "工单" in n), 1)

    def test_ticket_includes_kimi_result_after_calls(self):
        p = self.make_patrol()
        p.tick()
        self.run_until(p, 1000.0 + 610)
        st = p.status()
        self.assertTrue(st["ticket_written"])
        with open(os.path.join(st["last_ticket_dir"], "ticket.json"), encoding="utf-8") as f:
            ticket = json.load(f)
        self.assertIsNotNone(ticket["kimi"])
        self.assertEqual(ticket["kimi"]["cause"], "弹窗")
        self.assertEqual(ticket["attempts"]["kimi_calls"], 2)

    def test_recovered_incident_can_write_new_ticket_later(self):
        self.kimi_enabled = False
        p = self.make_patrol()
        p.tick()
        self.run_until(p, 1000.0 + 610)
        self.assertTrue(p.status()["ticket_written"])
        # 恢复
        p.note_board([[1]])
        self.assertFalse(p.status()["ticket_written"])
        self.assertEqual(p.status()["stage"], 0)
        # 再次停滞 600s 以上 → 新工单
        self.run_until(p, p._last_progress + 620 if False else 1000.0 + 610 + 620)
        tickets = os.listdir(os.path.join(self.tmpdir, "patrol_root", "tickets"))
        self.assertGreaterEqual(len(tickets), 2)


if __name__ == "__main__":
    unittest.main()
