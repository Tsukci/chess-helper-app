import copy
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.chess.context import DEFAULT_ENGINE_PARAMS, merge_config

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class TestConfigMerge(unittest.TestCase):
    def setUp(self):
        self.default = {
            "JJ": {"board_coords": {"x": [1], "y": [2]}, "regions": {"board": {"left": 10}}},
            "TT": {"board_coords": {"x": [3], "y": [4]}, "regions": {"board": {"left": 20}}},
            "platform": "JJ",
            "theme": "dark",
            "engine_params": {"movetime": "8000", "depth": "20", "goParam": "movetime"},
        }

    def test_empty_runtime_returns_defaults(self):
        merged = merge_config(self.default, {})
        self.assertEqual(merged, self.default)

    def test_runtime_scalar_and_engine_override(self):
        runtime = {"theme": "light", "engine_params": {"movetime": "4000", "depth": "10", "goParam": "depth"}}
        merged = merge_config(self.default, runtime)
        self.assertEqual(merged["theme"], "light")
        self.assertEqual(merged["engine_params"]["goParam"], "depth")
        # 未改动的默认值保留
        self.assertEqual(merged["platform"], "JJ")
        self.assertEqual(merged["TT"]["regions"]["board"]["left"], 20)

    def test_platform_block_merged_per_field(self):
        runtime = {"JJ": {"regions": {"board": {"left": 99}}}}
        merged = merge_config(self.default, runtime)
        # JJ 的 regions 被运行时覆盖，board_coords 仍来自默认配置
        self.assertEqual(merged["JJ"]["regions"]["board"]["left"], 99)
        self.assertEqual(merged["JJ"]["board_coords"], {"x": [1], "y": [2]})
        # 默认配置未被修改
        self.assertEqual(self.default["JJ"]["regions"]["board"]["left"], 10)

    def test_none_values_are_ignored(self):
        merged = merge_config(self.default, {"theme": None, "JJ": None})
        self.assertEqual(merged["theme"], "dark")
        self.assertEqual(merged["JJ"]["board_coords"], {"x": [1], "y": [2]})

    def test_defaults_do_not_alias(self):
        merged = merge_config(self.default, {})
        merged["TT"]["regions"]["board"]["left"] = 12345
        self.assertEqual(self.default["TT"]["regions"]["board"]["left"], 20)

    def test_repo_config_engine_defaults_aligned(self):
        with open(os.path.join(REPO_ROOT, "app", "json", "game_config.json"), "r", encoding="utf-8") as f:
            cfg = json.load(f)
        self.assertEqual(cfg["engine_params"], DEFAULT_ENGINE_PARAMS)
        self.assertEqual(cfg["engine_params"]["goParam"], "depth")
        self.assertEqual(cfg["engine_params"]["depth"], "20")
        self.assertEqual(cfg["engine_params"]["movetime"], "8000")
        for platform in ("JJ", "TT"):
            self.assertEqual(len(cfg[platform]["board_coords"]["x"]), 9)
            self.assertEqual(len(cfg[platform]["board_coords"]["y"]), 10)


if __name__ == "__main__":
    unittest.main()
