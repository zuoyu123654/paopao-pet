# -*- coding: utf-8 -*-
"""Repository defaults mirror the owner's current state.

Off: hover quick bar, pet capture window, active screen watching, microphone
voice mode, live assistant. Also preserved from the current machine: the
dedicated vision model route and self-play. Other feature gates stay on.
"""
import ast
import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)


def gateway_defaults():
    with open(os.path.join(HERE, "gateway.py"), encoding="utf-8") as fh:
        source = fh.read()
    tree = ast.parse(source)
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
                isinstance(target, ast.Name) and target.id == "DEFAULTS"
                for target in node.targets):
            return ast.literal_eval(node.value), source
    raise AssertionError("DEFAULTS not found")


class DefaultProfileTest(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(HERE, "config.example.json"), encoding="utf-8") as fh:
            self.cfg = json.load(fh)
        self.defaults, self.gateway_source = gateway_defaults()

    def test_reference_config_matches_current_off_and_on_gates(self):
        cfg = self.cfg
        self.assertIs(cfg["tts"]["enabled"], True)
        self.assertEqual(cfg["tts"]["backend"], "gpt-sovits")
        self.assertIs(cfg["voice"]["enabled"], False)
        self.assertIs(cfg["host"]["enabled"], False)
        # The owner chose to keep these two as they actually are on this machine.
        self.assertIs(cfg["vision"]["enabled"], False)
        self.assertIs(cfg["selfplay"]["enabled"], False)
        for key in ("presence", "game_result", "care", "diary", "bubble",
                    "video_watch", "player_watch", "game_watch", "dsh",
                    "title_learner", "game_versions", "bili_previews",
                    "ledger_digest", "lore", "facts", "asr_guard", "room"):
            self.assertIs(cfg[key]["enabled"], True, key)
        for key in ("speak_chat", "speak_vision", "inject_vision_ledger",
                    "chat_screen_look", "inject_vision_context"):
            self.assertIs(cfg[key], True, key)
        self.assertIs(cfg["tts"]["guard"]["enabled"], True)
        self.assertIs(cfg["lore"]["auto_learn"], True)
        self.assertIs(cfg["lore"]["moegirl"]["enabled"], True)
        self.assertIs(cfg["lore"]["bili"]["enabled"], True)
        self.assertIs(cfg["lore"]["progress"]["enabled"], True)

    def test_source_defaults_match_the_reference_profile(self):
        d = self.defaults
        self.assertIs(d["tts"]["enabled"], True)
        self.assertEqual(d["tts"]["backend"], "gpt-sovits")
        self.assertIs(d["voice"]["enabled"], False)
        self.assertIs(d["host"]["enabled"], False)
        self.assertIs(d["vision"]["enabled"], False)
        self.assertIs(d["selfplay"]["enabled"], False)
        for section in ("bubble", "video_watch", "player_watch", "game_watch",
                        "lore", "title_learner", "game_versions", "bili_previews",
                        "ledger_digest", "facts", "asr_guard", "presence",
                        "game_result", "care", "diary", "room", "dsh"):
            self.assertIs(d[section]["enabled"], True, section)
        for section in ("speak_chat", "speak_vision", "inject_vision_ledger",
                        "chat_screen_look", "inject_vision_context"):
            self.assertIs(d[section], True, section)
        self.assertIs(d["tts"]["guard"]["enabled"], True)

    def test_reference_config_is_safe_and_public(self):
        cfg = self.cfg
        self.assertEqual(cfg["api_key"], "")
        self.assertEqual(cfg["host"]["room_id"], 0)
        self.assertEqual(cfg["tts"]["ref_audio_path"], "")
        self.assertIn("custom", cfg["tts"])
        with open(os.path.join(HERE, "config.example.json"), encoding="utf-8") as fh:
            text = fh.read()
        for private in ("C:\\\\Users\\\\", "D:\\\\app1", "GPT-SoVITS-v2pro"):
            self.assertNotIn(private, text, private)

    def test_pet_shell_defaults_off_for_hoverbar_capture_and_active_vision(self):
        with open(os.path.join(REPO, "pet", "paopao_pet.py"), encoding="utf-8") as fh:
            pet = fh.read()
        self.assertIn("self._hover_enabled = False", pet)
        self.assertIn('st.get("capture", False)', pet)
        self.assertIn('st.get("hoverbar", False)', pet)
        self.assertIn('getattr(pet, "_capture_want", False)', pet)
        self.assertIn("def _proactive_screen_enabled() -> bool:", pet)
        start = pet.index("def _proactive_screen_enabled()")
        end = pet.index("def gateway_up()", start)
        self.assertIn("return False", pet[start:end])
        # Active vision must check the base app's switch.
        self.assertIn("if not _proactive_screen_enabled():", pet)

    def test_default_persona_is_the_two_line_bubble_example(self):
        path = os.path.join(REPO, "DEFAULT_PERSONA.md")
        with open(path, encoding="utf-8") as fh:
            lines = [line.strip() for line in fh if line.strip()
                     and not line.startswith("#") and not line.startswith(">")]
        self.assertEqual(len(lines), 2)
        self.assertTrue(lines[0].startswith("你是泡泡，一只住在用户电脑里的蓝色鲸鱼娘"))
        self.assertEqual(lines[1], "只称呼用户为「老大」。说话短、像随手打字，不用客服腔。")

    def test_six_voice_choices_are_known(self):
        import tts_backends
        self.assertEqual(set(tts_backends.KNOWN), {
            "gpt-sovits", "edge", "sapi", "doubao", "mimo", "custom"})


if __name__ == "__main__":
    unittest.main(verbosity=2)
