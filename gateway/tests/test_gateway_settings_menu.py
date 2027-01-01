# -*- coding: utf-8 -*-
"""桌宠右键「网关设置」的离线行为测试。

用离屏 Qt 建同一份菜单，验证：
- 子菜单名称和网关托盘一致；
- /status 能同步勾选状态；
- 点击后写回网关的路径和 payload 与托盘一致；
- 桌宠菜单确实挂上了这个子菜单。
"""
import os
import sys
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
PET = os.path.join(REPO, "pet")
if PET not in sys.path:
    sys.path.insert(0, PET)

from PySide6.QtWidgets import QApplication, QMenu  # noqa: E402
import gateway_settings_menu as gsm  # noqa: E402

APP = QApplication.instance() or QApplication([])


class FakeGateway:
    def __init__(self):
        self.posts = []
        self.status = {
            "mode": "auto",
            "mode_source": "tray",
            "mode_lock_forever": False,
            "voice": {"mode": "off"},
            "host": {
                "enabled": False,
                "speak": True,
                "welcome": True,
                "thanks_follow": True,
                "thanks_fans": True,
                "thanks_guard": True,
                "thanks_gift": True,
                "thanks_sc": True,
                "gift_min_value": 0.0,
            },
        }

    def fetch(self):
        return self.status

    def post(self, path, payload):
        self.posts.append((path, payload))


def make_menu(fake):
    parent = QMenu()
    menu = gsm.add_gateway_settings_menu(
        parent,
        base_url="http://127.0.0.1:1",
        fetch_status_fn=fake.fetch,
        post_json_fn=fake.post,
        async_post=False,
    )
    return parent, menu, parent._gateway_controller


class GatewaySettingsMenuTest(unittest.TestCase):
    def setUp(self):
        self.fake = FakeGateway()
        self.parent, self.menu, self.ctl = make_menu(self.fake)

    def test_watch_key_maps_like_gateway_tray(self):
        self.assertEqual(gsm.watch_key("off", "tray"), "off")
        self.assertEqual(gsm.watch_key("auto", ""), "auto")
        self.assertEqual(gsm.watch_key("video", "auto-bili"), "video")
        self.assertEqual(gsm.watch_key("video", "tray-generic"), "generic")
        self.assertEqual(gsm.watch_key("anime", "x"), "anime")
        self.assertEqual(gsm.watch_key("live", "x"), "anime")
        self.assertEqual(gsm.watch_key("course", "x"), "anime")
        self.assertEqual(gsm.watch_key("game", "x"), "game")

    def test_menu_structure(self):
        self.assertEqual(self.menu.title(), "网关设置")
        labels = [a.text() for a in self.menu.actions() if a.text()]
        joined = " | ".join(labels)
        for expected in ("观看模式", "手动锁", "语音", "直播助手", "直播设置"):
            self.assertIn(expected, joined)
        self.assertEqual([a.text() for a in self.ctl.watch_menu.actions()],
                         [label for _key, label in gsm.WATCH_ITEMS])
        self.assertEqual([a.text() for a in self.ctl.voice_menu.actions()],
                         [label for _key, label in gsm.VOICE_ITEMS])
        self.assertEqual(self.ctl.host_menu.menuAction().text(), "直播设置")
        self.assertEqual(self.ctl.gift_min_menu.menuAction().text(), "礼物门槛（电池）")

    def test_refresh_syncs_checks_and_status(self):
        self.fake.status.update({
            "mode": "game",
            "mode_source": "tray",
            "mode_lock_forever": True,
            "voice": {"mode": "ptt"},
            "host": {
                "enabled": True, "speak": False, "welcome": True,
                "thanks_follow": False, "thanks_fans": True,
                "thanks_guard": True, "thanks_gift": False, "thanks_sc": True,
                "gift_min_value": 30,
            },
        })
        self.ctl.refresh()
        self.assertIn("游戏模式", self.ctl.status_act.text())
        self.assertIn("按键说话", self.ctl.status_act.text())
        self.assertIn("锁一直", self.ctl.status_act.text())
        self.assertTrue(self.ctl.watch_actions["game"].isChecked())
        self.assertTrue(self.ctl.lock_actions["forever"].isChecked())
        self.assertTrue(self.ctl.voice_actions["ptt"].isChecked())
        self.assertTrue(self.ctl.host_actions["enabled"].isChecked())
        self.assertFalse(self.ctl.host_actions["speak"].isChecked())
        self.assertFalse(self.ctl.host_actions["thanks_follow"].isChecked())
        self.assertTrue(self.ctl.gift_min_actions[30.0].isChecked())

    def test_refresh_handles_gateway_offline(self):
        def boom():
            raise OSError("offline")
        self.ctl.fetch_status_fn = boom
        self.ctl.refresh()
        self.assertIn("网关未连接", self.ctl.status_act.text())

    def test_clicks_post_same_payload_as_tray(self):
        self.ctl.watch_actions["generic"].trigger()
        self.assertIn(("/mode", {"mode": "video", "source": "tray-generic"}), self.fake.posts)
        self.ctl.watch_actions["off"].trigger()
        self.assertIn(("/mode", {"mode": "off", "source": "tray"}), self.fake.posts)
        self.ctl.lock_actions["forever"].trigger()
        self.assertIn(("/mode-lock", {"forever": True}), self.fake.posts)
        self.ctl.voice_actions["call"].trigger()
        self.assertIn(("/voice", {"action": "set_mode", "mode": "call"}), self.fake.posts)
        self.ctl.host_actions["enabled"].trigger()
        self.assertIn(("/host", {"enabled": True, "persist": True}), self.fake.posts)
        self.ctl.host_actions["speak"].trigger()
        self.assertIn(("/host", {"speak": False, "persist": True}), self.fake.posts)
        self.ctl.gift_min_actions[10.0].trigger()
        self.assertIn(("/host", {"gift_min_value": 10.0, "persist": True}), self.fake.posts)

    def test_pet_menu_uses_the_submenu(self):
        with open(os.path.join(PET, "paopao_pet.py"), encoding="utf-8") as fh:
            source = fh.read()
        self.assertIn("from gateway_settings_menu import add_gateway_settings_menu", source)
        self.assertIn("add_gateway_settings_menu(menu)", source)


if __name__ == "__main__":
    unittest.main(verbosity=2)
