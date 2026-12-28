import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.chess.engine import describe_engine_budget, resolve_go_command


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
        self.assertIn("8.0 秒", describe_engine_budget({"movetime": "8000", "depth": "20", "goParam": "movetime"}))
        hint = describe_engine_budget({"movetime": "3000", "depth": "20", "goParam": "depth"})
        self.assertIn("depth 20", hint)
        self.assertIn("3.0 秒", hint)
        self.assertIn("2–8 秒", hint)


if __name__ == "__main__":
    unittest.main()
