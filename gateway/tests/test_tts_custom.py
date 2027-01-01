# -*- coding: utf-8 -*-
"""第六种语音后端（自定义 OpenAI 兼容 /audio/speech）的离线回归。"""
import base64
import io
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import tts_backends  # noqa: E402


class _Reply(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False


class CustomTtsTest(unittest.TestCase):
    def cfg(self):
        return {
            "backend": "custom",
            "custom": {
                "endpoint": "https://tts.example.test/v1/audio/speech",
                "model": "demo-tts",
                "voice": "demo-voice",
                "response_format": "wav",
                "speed": 1.25,
                "instructions": "轻一点",
                "api_key_env": "TEST_TTS_KEY",
            },
        }

    def test_alias_selects_custom_and_describes_it(self):
        cfg = self.cfg()
        cfg["backend"] = "openai"
        with mock.patch.dict(os.environ, {"TEST_TTS_KEY": "test-secret"}):
            backend = tts_backends.TtsBackend(cfg)
        self.assertEqual(backend.name, "custom")
        self.assertFalse(backend.streams)
        self.assertIn("demo-tts", backend.describe())
        self.assertIn("demo-voice", backend.describe())

    def test_request_contract_and_key_is_not_in_flavor(self):
        cfg = self.cfg()
        cfg["custom"]["headers"] = {"X-Extra": "{api_key}"}
        captured = {}

        def fake_urlopen(req, timeout=0):
            captured["url"] = req.full_url
            captured["headers"] = dict(req.headers)
            captured["body"] = json.loads(req.data.decode("utf-8"))
            return _Reply(b"RIFF" + b"x" * 4096)

        with mock.patch.dict(os.environ, {"TEST_TTS_KEY": "test-secret"}), \
                mock.patch.object(tts_backends.urllib.request, "urlopen",
                                  side_effect=fake_urlopen):
            backend = tts_backends.TtsBackend(cfg)
            with tempfile.TemporaryDirectory() as tmp:
                out = os.path.join(tmp, "out.raw")
                backend._custom("你好，泡泡", out)
                self.assertGreater(os.path.getsize(out), 1024)
            flavor = backend.flavor()
        self.assertEqual(captured["url"], "https://tts.example.test/v1/audio/speech")
        self.assertEqual(captured["headers"]["Authorization"], "Bearer test-secret")
        self.assertEqual(captured["headers"]["X-extra"], "test-secret")
        self.assertEqual(captured["body"], {
            "model": "demo-tts", "input": "你好，泡泡", "voice": "demo-voice",
            "response_format": "wav", "speed": 1.25, "instructions": "轻一点",
        })
        self.assertNotIn("test-secret", flavor)
        self.assertIn("demo-voice", flavor)

    def test_base_url_and_path_are_joined(self):
        cfg = self.cfg()
        cfg["custom"].pop("endpoint")
        cfg["custom"]["base_url"] = "https://tts.example.test/v1/"
        cfg["custom"]["path"] = "/audio/speech"
        with mock.patch.dict(os.environ, {"TEST_TTS_KEY": "test-secret"}):
            backend = tts_backends.TtsBackend(cfg)
        self.assertEqual(backend._custom_url(cfg["custom"]),
                         "https://tts.example.test/v1/audio/speech")

    def test_missing_key_is_actionable(self):
        cfg = self.cfg()
        cfg["custom"].pop("api_key_env")
        saved = os.environ.pop("PAOPAO_TTS_API_KEY", None)
        try:
            with mock.patch.object(tts_backends, "read_secret", return_value=""):
                backend = tts_backends.TtsBackend(cfg)
                with tempfile.TemporaryDirectory() as tmp:
                    with self.assertRaises(tts_backends.TtsUnavailable) as ctx:
                        backend._custom("测试", os.path.join(tmp, "x.raw"))
            self.assertIn("API Key", str(ctx.exception))
        finally:
            if saved is not None:
                os.environ["PAOPAO_TTS_API_KEY"] = saved

    def test_other_five_backends_remain_known(self):
        for name in ("gpt-sovits", "doubao", "edge", "mimo", "sapi", "custom"):
            self.assertIn(name, tts_backends.KNOWN)
        self.assertEqual(len(tts_backends.KNOWN), 6)


if __name__ == "__main__":
    unittest.main(verbosity=2)
