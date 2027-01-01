# -*- coding: utf-8 -*-
"""桌宠右键菜单里的「网关设置」子菜单。

桌宠的右键菜单和网关托盘的设置项共用同一套网关 HTTP API；这里把
网关托盘里的设置镜像到桌宠侧，让用户不用去系统托盘也能切观看模式、
语音模式、直播助手和直播设置。
"""
from __future__ import annotations

import json
import os
import threading
import time
import urllib.request

from PySide6.QtCore import QObject
from PySide6.QtGui import QAction, QActionGroup

DEFAULT_BASE_URL = os.environ.get("PAOPAO_GATEWAY", "http://127.0.0.1:9888").rstrip("/")

# 与 gateway/bubble_host.py 的 TrayMenu 保持一致。网关对 source 的处理认
# "tray" / "tray-generic"，所以这里也带这两个来源，行为才和托盘一致。
WATCH_ITEMS = (
    ("off", "关闭"),
    ("auto", "自动模式"),
    ("video", "B站视频"),
    ("anime", "B站看番"),
    ("game", "游戏模式"),
    ("generic", "通用视频"),
)
VOICE_ITEMS = (
    ("off", "语音关"),
    ("ptt", "按键说话"),
    ("call", "语音电话"),
)
LOCK_ITEMS = (
    ("5m", "5 分钟（默认）"),
    ("forever", "一直保持"),
)
GIFT_MIN_ITEMS = (
    (0, "不限（所有礼物都谢）"),
    (1, "1 电池"),
    (5, "5 电池"),
    (10, "10 电池（默认，约 1 元）"),
    (30, "30 电池"),
    (50, "50 电池"),
    (100, "100 电池"),
)
HOST_ITEMS = (
    # field, pending key, label, initial checked
    ("enabled", "host", "直播助手", False),
    ("speak", "host_speak", "回弹幕出声（Ctrl+Alt+B）", True),
    ("welcome", "host_welcome", "欢迎进场（新观众）", True),
    ("thanks_follow", "host_thanks_follow", "感谢关注", True),
    ("thanks_fans", "host_thanks_fans", "感谢加粉丝团", True),
    ("thanks_guard", "host_thanks_guard", "感谢上舰（舰长/提督/总督）", True),
    ("thanks_gift", "host_thanks_gift", "感谢礼物", True),
    ("thanks_sc", "host_thanks_sc", "醒目留言（SC）", True),
)


def watch_key(mode: str, source: str) -> str:
    """把网关的 (mode, source) 映射到观看模式菜单项。"""
    mode = str(mode or "auto").lower()
    source = str(source or "").lower()
    if mode == "off":
        return "off"
    if mode in ("anime", "live", "course"):
        return "anime"
    if mode == "game":
        return "game"
    if mode == "video":
        if "generic" in source:
            return "generic"
        if "bili" in source:
            return "video"
        if source == "auto-video":
            return "generic"
        return "video"
    return "auto"


def fetch_status(base_url: str | None = None, timeout: float = 0.8) -> dict:
    url = (base_url or DEFAULT_BASE_URL).rstrip("/") + "/status"
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", "replace"))


def post_json(base_url: str | None, path: str, payload: dict, timeout: float = 2.0) -> None:
    url = (base_url or DEFAULT_BASE_URL).rstrip("/") + path
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        resp.read()


class GatewaySettingsController(QObject):
    """建菜单、同步勾选、把点击写回网关。非阻塞：POST 放到后台线程。"""

    def __init__(self, menu, *, base_url=None, fetch_status_fn=None, post_json_fn=None,
                 log=None, async_post=True):
        super().__init__(menu)
        self.menu = menu
        self.base_url = (base_url or DEFAULT_BASE_URL).rstrip("/")
        self.fetch_status_fn = fetch_status_fn or (lambda: fetch_status(self.base_url))
        self.post_json_fn = post_json_fn or (
            lambda path, payload: post_json(self.base_url, path, payload))
        self.log = log or (lambda msg: print(msg, flush=True))
        self.async_post = async_post
        self._pending_toggle = {}
        self._pending_choice = {}

        self.status_act = menu.addAction("当前：自动模式 · 语音关 · 锁 5 分钟")
        self.status_act.setEnabled(False)
        menu.addSeparator()

        self.watch_menu = menu.addMenu("观看模式")
        self.watch_group = QActionGroup(self.watch_menu)
        self.watch_group.setExclusive(True)
        self.watch_actions: dict[str, QAction] = {}
        for key, label in WATCH_ITEMS:
            act = self.watch_menu.addAction(label)
            act.setCheckable(True)
            self.watch_group.addAction(act)
            act.triggered.connect(lambda _=False, k=key: self._set_watch(k))
            self.watch_actions[key] = act
        self.watch_actions["auto"].setChecked(True)

        self.lock_menu = menu.addMenu("手动锁")
        self.lock_group = QActionGroup(self.lock_menu)
        self.lock_group.setExclusive(True)
        self.lock_actions: dict[str, QAction] = {}
        for key, label in LOCK_ITEMS:
            act = self.lock_menu.addAction(label)
            act.setCheckable(True)
            self.lock_group.addAction(act)
            act.triggered.connect(lambda _=False, k=key: self._set_lock(k))
            self.lock_actions[key] = act
        self.lock_actions["5m"].setChecked(True)

        self.voice_menu = menu.addMenu("语音")
        self.voice_group = QActionGroup(self.voice_menu)
        self.voice_group.setExclusive(True)
        self.voice_actions: dict[str, QAction] = {}
        for key, label in VOICE_ITEMS:
            act = self.voice_menu.addAction(label)
            act.setCheckable(True)
            self.voice_group.addAction(act)
            act.triggered.connect(lambda _=False, k=key: self._set_voice(k))
            self.voice_actions[key] = act
        self.voice_actions["off"].setChecked(True)

        menu.addSeparator()
        self.host_actions: dict[str, QAction] = {}
        # 总开关单独一项；细分开关下面放进「直播设置」。
        field, pending_key, label, initial = HOST_ITEMS[0]
        act = menu.addAction(label)
        act.setCheckable(True)
        act.setChecked(bool(initial))
        act.triggered.connect(lambda on=False, f=field: self._set_host(f, bool(on)))
        self.host_actions[field] = act
        self.host_act = self.host_actions["enabled"]

        self.host_menu = menu.addMenu("直播设置")
        # 直播设置里只放细分开关（和网关托盘同名同序）；总开关「直播助手」在上方。
        for field, pending_key, label, initial in HOST_ITEMS[1:]:
            act = self.host_menu.addAction(label)
            act.setCheckable(True)
            act.setChecked(bool(initial))
            act.triggered.connect(lambda on=False, f=field: self._set_host(f, bool(on)))
            self.host_actions[field] = act
        self.gift_min_menu = self.host_menu.addMenu("礼物门槛（电池）")
        self.gift_min_group = QActionGroup(self.gift_min_menu)
        self.gift_min_group.setExclusive(True)
        self.gift_min_actions: dict[float, QAction] = {}
        for value, label in GIFT_MIN_ITEMS:
            act = self.gift_min_menu.addAction(label)
            act.setCheckable(True)
            self.gift_min_group.addAction(act)
            act.triggered.connect(lambda _=False, v=value: self._set_gift_min(v))
            self.gift_min_actions[float(value)] = act
        self.gift_min_actions[0.0].setChecked(True)

        self.menu.aboutToShow.connect(self.refresh)

    # ---------------------------------------------------------------- 写网关
    def _dispatch(self, path: str, payload: dict) -> None:
        if self.async_post:
            threading.Thread(target=self._post_quiet, args=(path, payload),
                             daemon=True, name="pet-gateway-menu").start()
        else:
            self._post_quiet(path, payload)

    def _post_quiet(self, path: str, payload: dict) -> None:
        try:
            self.post_json_fn(path, payload)
        except Exception as exc:  # noqa: BLE001
            self.log("[gateway-menu] POST %s 失败：%s" % (path, exc))

    def _set_watch(self, key: str) -> None:
        self._mark_choice("watch", key)
        if key == "generic":
            payload = {"mode": "video", "source": "tray-generic"}
        elif key == "off":
            payload = {"mode": "off", "source": "tray"}
        else:
            payload = {"mode": "auto" if key == "auto" else key, "source": "tray"}
        self._dispatch("/mode", payload)

    def _set_lock(self, key: str) -> None:
        forever = key == "forever"
        self._mark_choice("lock", "forever" if forever else "5m")
        self._dispatch("/mode-lock", {"forever": forever})

    def _set_voice(self, key: str) -> None:
        self._mark_choice("voice", key)
        self._dispatch("/voice", {"action": "set_mode", "mode": key})

    def _set_host(self, field: str, on: bool) -> None:
        pending_key = next((k for f, k, _l, _i in HOST_ITEMS if f == field), "host_" + field)
        self._mark_toggle(pending_key, on)
        self._dispatch("/host", {field: bool(on), "persist": True})

    def _set_gift_min(self, value) -> None:
        try:
            num = float(value)
        except (TypeError, ValueError):
            return
        self._mark_choice("gift_min", "%g" % num)
        self._dispatch("/host", {"gift_min_value": num, "persist": True})

    # ---------------------------------------------------------------- 勾选状态
    def _mark_toggle(self, key: str, want: bool) -> None:
        self._pending_toggle[key] = (bool(want), time.time() + 4.0)

    def _mark_choice(self, key: str, want: str) -> None:
        self._pending_choice[key] = (str(want), time.time() + 4.0)

    def _toggle_blocks(self, key: str, server_on: bool) -> bool:
        pend = self._pending_toggle.get(key)
        if not pend:
            return False
        want, deadline = pend
        if bool(server_on) == want:
            self._pending_toggle.pop(key, None)
            return False
        if time.time() > deadline:
            self._pending_toggle.pop(key, None)
            return False
        return True

    def _choice_blocks(self, key: str, server_choice: str) -> bool:
        pend = self._pending_choice.get(key)
        if not pend:
            return False
        want, deadline = pend
        if server_choice == want:
            self._pending_choice.pop(key, None)
            return False
        if time.time() > deadline:
            self._pending_choice.pop(key, None)
            return False
        return True

    def refresh(self) -> None:
        try:
            data = self.fetch_status_fn()
        except Exception:  # noqa: BLE001
            self.status_act.setText("当前：网关未连接（先启动网关）")
            return
        if not isinstance(data, dict):
            data = {}
        mode = str(data.get("mode") or "auto")
        source = str(data.get("mode_source") or "")
        watch = watch_key(mode, source)
        voice = str(((data.get("voice") or {}).get("mode")) or "off")
        lock_forever = bool(data.get("mode_lock_forever"))
        labels = dict(WATCH_ITEMS)
        voice_labels = dict(VOICE_ITEMS)
        self.status_act.setText("当前：%s · %s · %s" % (
            labels.get(watch, watch),
            voice_labels.get(voice, voice),
            "锁一直" if lock_forever else "锁 5 分钟",
        ))
        if not self._choice_blocks("watch", watch):
            self._check_one(self.watch_actions, watch)
        lock_choice = "forever" if lock_forever else "5m"
        if not self._choice_blocks("lock", lock_choice):
            self._check_one(self.lock_actions, lock_choice)
        if not self._choice_blocks("voice", voice):
            self._check_one(self.voice_actions, voice)
        host = data.get("host") or {}
        for field, pending_key, _label, initial in HOST_ITEMS:
            on = bool(host.get(field, initial if field != "enabled" else False))
            if self._toggle_blocks(pending_key, on):
                continue
            act = self.host_actions.get(field)
            if act is not None:
                act.blockSignals(True)
                act.setChecked(on)
                act.blockSignals(False)
        if host.get("error"):
            self.host_act.setToolTip(str(host.get("error"))[:120])
        try:
            gmin = float(host.get("gift_min_value") or 0)
        except (TypeError, ValueError):
            gmin = 0.0
        if not self._choice_blocks("gift_min", "%g" % gmin):
            for value, act in self.gift_min_actions.items():
                act.blockSignals(True)
                act.setChecked(abs(float(value) - gmin) < 0.5)
                act.blockSignals(False)

    @staticmethod
    def _check_one(actions: dict, key: str) -> None:
        for k, act in actions.items():
            act.blockSignals(True)
            act.setChecked(k == key)
            act.blockSignals(False)


def add_gateway_settings_menu(parent_menu, **kwargs):
    """在桌宠右键菜单上加「网关设置」并返回子菜单。"""
    menu = parent_menu.addMenu("网关设置")
    controller = GatewaySettingsController(menu, **kwargs)
    parent_menu._gateway_menu = menu
    parent_menu._gateway_controller = controller
    return menu
