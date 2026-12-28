import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.chess.engine import (
    describe_engine_budget,
    parse_multipv_scores,
    resolve_go_command,
    think_range_ms,
)


class TestEngineBudget(unittest.TestCase):
    def test_depth_maps_to_bounded_movetime(self):
        # depth 20 -> 20 * 150 = 3000 ms（3 秒，实测约可搜到 depth 27）
        self.assertEqual(
            resolve_go_command({"movetime": "3000", "depth": "20", "goParam": "depth"}),
            ("movetime", "3000"),
        )

    def test_depth_clamped_low_and_high(self):
        self.assertEqual(resolve_go_command({"depth": "1", "goParam": "depth"}), ("movetime", "2000"))
        self.assertEqual(resolve_go_command({"depth": "25", "goParam": "depth"}), ("movetime", "3750"))
        self.assertEqual(resolve_go_command({"depth": "200", "goParam": "depth"}), ("movetime", "8000"))

    def test_bad_values_fall_back_safely(self):
        self.assertEqual(resolve_go_command({"depth": "abc", "goParam": "depth"}), ("movetime", "3000"))
        self.assertEqual(resolve_go_command({"movetime": "abc", "goParam": "movetime"}), ("movetime", "3000"))
        self.assertEqual(resolve_go_command({}), ("movetime", "3000"))
        self.assertEqual(resolve_go_command(None), ("movetime", "3000"))

    def test_movetime_passthrough_and_clamp(self):
        self.assertEqual(resolve_go_command({"movetime": "5000", "goParam": "movetime"}), ("movetime", "5000"))
        self.assertEqual(resolve_go_command({"movetime": "100", "goParam": "movetime"}), ("movetime", "1000"))
        self.assertEqual(resolve_go_command({"movetime": "999999", "goParam": "movetime"}), ("movetime", "60000"))

    def test_unknown_go_param_treated_as_depth(self):
        self.assertEqual(resolve_go_command({"goParam": "bogus", "depth": "10"}), ("movetime", "2000"))

    def test_describe_budget(self):
        # movetime 8000 → 简单 4.4s / 困难封顶 9.0s
        hint = describe_engine_budget({"movetime": "8000", "depth": "20", "goParam": "movetime"})
        self.assertIn("4.4–9.0 秒", hint)
        self.assertIn("简单快、困难慢", hint)
        # depth 20 基础预算 3000ms → 1.65s ~ 5.25s
        hint = describe_engine_budget({"movetime": "3000", "depth": "20", "goParam": "depth"})
        self.assertIn("depth 20", hint)
        self.assertIn("1.6–5.2 秒", hint)

    def test_think_range_scales_with_base_and_clamps(self):
        self.assertEqual(think_range_ms({"depth": "20", "goParam": "depth"}), (1650, 5250))
        # 基础预算很小时下限钳到 1200ms
        self.assertEqual(think_range_ms({"depth": "1", "goParam": "depth"}), (1200, 3500))
        # 基础预算很大时上限钳到 9000ms
        self.assertEqual(think_range_ms({"depth": "200", "goParam": "depth"}), (4400, 9000))


class TestParseMultipvScores(unittest.TestCase):
    def test_gap_between_best_and_second(self):
        lines = [
            "info depth 10 seldepth 12 multipv 1 score cp 45 nodes 100 pv h2e2 h9g7",
            "info depth 10 seldepth 12 multipv 2 score cp 15 nodes 100 pv b2e2 h9g7",
            "info depth 10 seldepth 12 multipv 3 score cp 5 nodes 100 pv h0g2 h9g7",
            "bestmove h2e2",
        ]
        out = parse_multipv_scores(lines, 3)
        self.assertEqual(out["lines"], 3)
        self.assertEqual(out["scores"], [45, 15, 5])
        self.assertEqual(out["gap"], 30)

    def test_mate_scores_and_forced_move(self):
        lines = [
            "info depth 8 multipv 1 score mate 3 pv h2e2",
            "info depth 8 multipv 2 score cp -900 pv b2e2",
        ]
        out = parse_multipv_scores(lines, 3)
        self.assertEqual(out["lines"], 2)
        self.assertGreater(out["gap"], 1000)
        # 只有一条候选（唯一应着）
        only = parse_multipv_scores(["info depth 5 multipv 1 score cp 12 pv a0a1"], 3)
        self.assertEqual(only["lines"], 1)
        self.assertIsNone(only["gap"])
        # 无有效行
        self.assertEqual(parse_multipv_scores([], 3), {"lines": 0, "scores": [], "gap": None})
        self.assertEqual(parse_multipv_scores(["info string multipv 1 score cp 5"], 3)["lines"], 0)


if __name__ == "__main__":
    unittest.main()
