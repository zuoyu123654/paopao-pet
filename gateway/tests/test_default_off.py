# -*- coding: utf-8 -*-
"""公开仓库的默认配置：核心聊天可用，可选模块全关，且不含本机隐私。"""
import ast
import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if HERE not in sys.path:
    sys.path.insert(0, HERE)


def gateway_defaults():
    with open(os.path.join(HERE, "gateway.py"), encoding="utf-8") as fh:
        tree = ast.parse(fh.read())
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
                isinstance(target, ast.Name) and target.id == "DEFAULTS"
                for target in node.targets):
            return ast.literal_eval(node.value)
    raise AssertionError("DEFAULTS not found")


def disabled_nodes(value):
    bad = []
    if isinstance(value, dict):
        for key, child in value.items():
            if key == "enabled" and child is not False:
                bad.append(key)
            else:
                bad.extend(disabled_nodes(child))
    elif isinstance(value, list):
        for child in value:
            bad.extend(disabled_nodes(child))
    return bad


class DefaultOffTest(unittest.TestCase):
    def test_source_defaults_have_every_feature_gate_off(self):
        defaults = gateway_defaults()
        for path in ("vision", "host", "tts", "voice", "bubble", "video_watch",
                     "player_watch", "game_watch", "host", "dsh", "lore",
                     "facts", "asr_guard", "presence", "game_result", "care",
                     "diary", "selfplay", "room", "title_learner",
                     "game_versions", "bili_previews", "ledger_digest"):
            self.assertIs(defaults[path]["enabled"], False, path)
        self.assertIs(defaults["tts"]["guard"]["enabled"], False)
        self.assertEqual(disabled_nodes(defaults), [])

    def test_example_config_has_every_gate_off(self):
        path = os.path.join(HERE, "config.example.json")
        with open(path, encoding="utf-8") as fh:
            cfg = json.load(fh)
        self.assertEqual(disabled_nodes(cfg), [])
        self.assertEqual(cfg["host"]["room_id"], 0)
        self.assertEqual(cfg["api_key"], "")
        self.assertEqual(cfg["tts"]["backend"], "")
        self.assertEqual(cfg["tts"]["ref_audio_path"], "")
        self.assertIn("custom", cfg["tts"])
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        for private in ("C:\\\\Users\\\\", "D:\\\\app1", "GPT-SoVITS-v2pro"):
            self.assertNotIn(private, text, private)

    def test_six_voice_choices_are_known(self):
        import tts_backends
        self.assertEqual(set(tts_backends.KNOWN), {
            "gpt-sovits", "edge", "sapi", "doubao", "mimo", "custom"})


if __name__ == "__main__":
    unittest.main(verbosity=2)
