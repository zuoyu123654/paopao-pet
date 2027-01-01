# -*- coding: utf-8 -*-
"""语音模式：按一下热键开始录，停顿够久自动结束，转写 → 模型 → 她说 + 头顶气泡。

会话（2026-11-16 定稿）：
- 热键按一下开录，再按一下取消；停顿 `vad_silence`（默认 1.2 秒）自动结束；
- 最长 `max_record`（30 秒）强制结束；短于 `min_record`（0.3 秒）当咳嗽丢掉；
- **没有提示音**（看视频时很吵），状态全靠头顶气泡：
    在录 → 「我在听」；录完 → 「唔……我想想」；开口 → 回答正文（跟 TTS 一起出）
- 半双工：她说话时不听（没有回声消除，听自己的声音会自激）；
- `call` 模式：她说完自动再开一个 `call_window`（8 秒）的听音窗，没声就安静等着。

素材：麦克风 16k 单声道 → 能量 VAD → 9881 转写。
要不要看屏：话里带「这个/看看/屏幕上/我这样」这种指示词才顺手带一张当前帧
（默认不看，每次强制截屏要多花 2~5 秒）。
"""
from __future__ import annotations

import io
import json
import logging
import os
import queue
import threading
import time
import urllib.request
import wave

log = logging.getLogger("petgw")

from phrases import HEARD_NOTHING, LISTENING, STUCK, THINKING, VOICE_OFF_HINT

SAMPLE_RATE = 16000
BLOCK_SECONDS = 0.03
VK_CONTROL = 0x11
VK_MENU = 0x12

# 话里出现这些词，就顺手看她一眼再回答
LOOK_HINTS = ("这个", "看看", "看一眼", "屏幕", "我这样", "我这样儿", "你看", "上面")

# 她头顶的话（「我在听」只是提示，不出声）
BUBBLE_LISTENING = LISTENING
BUBBLE_THINKING = THINKING


class HotkeyThread(threading.Thread):
    """用 RegisterHotKey 注册热键（而不是轮询 GetAsyncKeyState）。

    为什么不用轮询：游戏（原神这类）前台窗口的完整性级别比我们高，
    `GetAsyncKeyState` 在这种时候**读不到按键**（Windows 故意这么做的），
    而 RegisterHotKey 是系统级注册，游戏里也能收到 WM_HOTKEY。
    """

    HOTKEY_ID = 0x5056  # 'PV'

    def __init__(self, on_hotkey, vk: int = 0x56, mods: int = 0x0001 | 0x0002 | 0x4000,
                 hotkey_id: int = 0x5056, label: str = "语音"):
        super().__init__(name="voice-hotkey", daemon=True)
        self.on_hotkey = on_hotkey
        self.vk = vk                  # 0x56 = V
        self.mods = mods              # Alt | Ctrl | NoRepeat
        self.hotkey_id = hotkey_id
        self.label = label
        self.ready = threading.Event()
        self.ok = False
        self.error = ""
        self.tid = 0

    def run(self) -> None:
        try:
            import ctypes
            from ctypes import wintypes
        except Exception as exc:  # noqa: BLE001
            self.error = str(exc)
            self.ready.set()
            return
        user32 = ctypes.windll.user32
        self.tid = int(ctypes.windll.kernel32.GetCurrentThreadId())
        try:
            if not user32.RegisterHotKey(None, self.hotkey_id, self.mods, self.vk):
                self.error = "RegisterHotKey 失败（多半被别的程序占了这个组合）"
                self.ready.set()
                return
        except Exception as exc:  # noqa: BLE001
            self.error = str(exc)
            self.ready.set()
            return
        self.ok = True
        self.ready.set()
        log.info("%s热键：已注册（vk=%#x，系统级）", self.label, self.vk)
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) != 0:
            if msg.message == 0x0312:      # WM_HOTKEY
                try:
                    self.on_hotkey()
                except Exception as exc:  # noqa: BLE001
                    log.warning("热键回调出错：%s", exc)
        try:
            user32.UnregisterHotKey(None, self.hotkey_id)
        except Exception:  # noqa: BLE001
            pass


def send_hotkey_for_test(vk: int = 0x56) -> int:
    """测试用：注入一次 Ctrl+Alt+<vk>（验证 RegisterHotKey 真能收到）。

    返回 SendInput 真塞进去的条数（0 = 没塞进去，结构体尺寸多半不对）。
    """
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    KEYEVENTF_KEYUP = 0x0002
    ULONG_PTR = ctypes.POINTER(ctypes.c_ulong)

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD),
                    ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD),
                    ("dwExtraInfo", ULONG_PTR)]

    class MOUSEINPUT(ctypes.Structure):
        _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG),
                    ("mouseData", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
                    ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]

    class HARDWAREINPUT(ctypes.Structure):
        _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD),
                    ("wParamH", wintypes.WORD)]

    class INPUT(ctypes.Structure):
        class _U(ctypes.Union):
            _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]
        _anonymous_ = ("u",)
        _fields_ = [("type", wintypes.DWORD), ("u", _U)]

    seq = ((0x11, False), (0x12, False), (vk, False), (vk, True), (0x12, True), (0x11, True))
    arr = (INPUT * len(seq))()
    for i, (code, up) in enumerate(seq):
        arr[i].type = 1
        arr[i].ki = KEYBDINPUT(code, 0, KEYEVENTF_KEYUP if up else 0, 0, None)
    return int(user32.SendInput(len(seq), arr, ctypes.sizeof(INPUT)))


def _to_wav_bytes(pcm, rate: int = SAMPLE_RATE) -> bytes:
    import numpy as np

    data = np.clip(pcm, -1.0, 1.0)
    ints = (data * 32767.0).astype(np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(ints.tobytes())
    return buf.getvalue()


def _multipart_wav(wav_bytes: bytes, language: str = "auto") -> tuple[bytes, str]:
    boundary = "----paopao" + os.urandom(8).hex()
    body = b""
    body += ("--%s\r\nContent-Disposition: form-data; name=\"model\"\r\n\r\nwhisper-1\r\n" % boundary).encode()
    # 2026-11-25 18:xx：带上语言。auto = 让服务端自己判（中文走 paraformer，日/英走 SenseVoice）
    body += ("--%s\r\nContent-Disposition: form-data; name=\"language\"\r\n\r\n%s\r\n"
             % (boundary, str(language or "auto"))).encode()
    body += ("--%s\r\nContent-Disposition: form-data; name=\"file\"; filename=\"a.wav\"\r\n"
             "Content-Type: audio/wav\r\n\r\n" % boundary).encode()
    body += wav_bytes + b"\r\n"
    body += ("--%s--\r\n" % boundary).encode()
    return body, "multipart/form-data; boundary=" + boundary


class VoiceMode(threading.Thread):
    """麦克风录音 + VAD + 转写；真正“回答”的部分交给网关。"""

    def __init__(self, cfg: dict, gateway):
        super().__init__(name="voice-mode", daemon=True)
        conf = dict(cfg.get("voice") or {})
        self.cfg = cfg
        self.conf = conf
        self.gateway = gateway
        self.enabled = bool(conf.get("enabled", False))
        self.mode = str(conf.get("mode", "ptt")).lower()      # off / ptt / call
        self.hotkey = str(conf.get("hotkey", "ctrl+alt+v")).lower()
        self.vad_silence = float(conf.get("vad_silence", 1.2))
        self.max_record = float(conf.get("max_record", 30.0))
        self.min_record = float(conf.get("min_record", 0.3))
        self.threshold = float(conf.get("energy_threshold", 0.012))
        # 电话模式防咳嗽：至少连续出声这么久才算一句话；「我在听」也要撑够 onset
        self.call_min_voiced = float(conf.get("call_min_voiced", 0.45))
        self.onset_voiced = float(conf.get("onset_voiced", 0.25))
        self.call_window = float(conf.get("call_window", 8.0))
        self.asr_url = str(conf.get("asr_url") or "http://127.0.0.1:9881/v1/audio/transcriptions")
        # auto = 中文走 paraformer、日/英/韩/粤走 SenseVoice（2026-11-25）
        self.asr_language = str(conf.get("asr_language") or "auto").strip().lower() or "auto"
        self.barge_in = bool(conf.get("barge_in", False))
        self.no_speech_timeout = float(conf.get("no_speech_timeout", 3.0))
        self.device = conf.get("device", "")      # "" = 自动挑；也可以写设备序号或名字片段
        # 候选设备顺序（默认输入 → 像麦克风/耳机的 → 其它）。录音时一块数据都没有
        # 就往后换一个，不用等下一次按键（2026-11-18 修：设备序号变了会一直录 0 块）
        self._device_candidates: list[int] = []
        self._device_names: dict[int, str] = {}
        # 设备序号会随拔插/蓝牙切换漂移：记「哪台最近打不开/不出数据」，冷却期内别再试，
        # 否则电话模式会每 1～2 秒开一次麦再关（每开一次就是一声 pop，老大听到的噪音）。
        self._dev_bad: dict[int, float] = {}
        self._bad_cooldown = 60.0
        # 一台麦都打不开时**彻底停手**：不反复开麦（每次开都是一声 pop），
        # 只盯着「输入设备列表有没有变」；变了再重新检测（老大 2026-11-19 要的）。
        self._mic_dead = False
        self._mic_dead_at = 0.0
        self._dev_sig: tuple = ()
        # 2026-11-25 18:xx：没麦时**退避**重试。以前 call 模式每秒查一次设备表、
        # 每 12 秒 Pa_Terminate/Pa_Initialize 一次，蓝牙耳机一抖就把网关整个搞崩
        # （WER: pythonw.exe / ntdll 0xc0000005 / 0xc0000374，17:32~17:36 连崩三次）。
        self._mic_wait_until = 0.0
        self._mic_fail = 0
        # 设备序号先给个占位：`_pick_device()` 有可能直接抛（一台输入设备都没有），
        # 那时候 status() / begin() 不该因为缺属性再炸一次
        self._device_index = -1
        self._device_name = ""
        self.state = "idle"          # idle / listening / thinking / speaking
        self.hotkey_ok = False
        self.lock = threading.Lock()
        self.recording = threading.Event()
        self.cancel = threading.Event()
        self.last_text = ""
        self.last_error = ""
        self.turns = 0
        self._last_rms = 0.0
        self._last_voiced = 0.0
        self._last_voiced_at = 0.0
        self._last_hotkey_at = 0.0
        self._listening_shown = False
        # 这一次「开口」的时间戳（第一个超过阈值的音频块）：语音问答要拿这一刻的屏幕
        self.last_onset_at = 0.0

    # ------------------------------------------------------------ 对外
    def start(self) -> None:
        if not self.enabled:
            log.info("语音模式：配置里关着")
            return
        super().start()
        log.info("语音模式：%s（热键 %s，静音 %.1fs 结束）", self.mode, self.hotkey, self.vad_silence)

    def begin(self) -> bool:
        """开始录一句（热键 / HTTP）。已经在录就取消；语音关着就不理。"""
        # 2026-11-26：小游戏窗口开着的时候，她整段时间都不听（网关把语音关成 off）。
        # 热键这时候也一定是关的，这里再兜一道：绝不抢小游戏的麦克风、也别冒气泡。
        if getattr(self.gateway, "game_active", False):
            log.info("语音：小游戏开着，这次不听（小游戏自己录）")
            return False
        # 只有「语音关」才关麦。按键说话也**保持麦克风开着**（老大 2026-11-19 要的：
        # 按一下拉起来之后别一会儿又掉回去，第二次按还得重新唤醒蓝牙耳机）。
        if self.mode == "off":
            self._close_mic()
        if self.mode != "call":
            # 按键说话是「按一下试一次」：每次按都重新给设备一次机会，
            # 不能被电话模式那套「没麦就停着」的状态卡住。
            was_dead = self._mic_dead
            self._mic_dead = False
            self._dev_bad.clear()
            if was_dead:
                # 上一轮判定「一台都没有」：多半是耳机刚回来、设备表还是旧的，
                # 重新枚举一次再试（2026-11-24 老大要的「按快捷键必须能拉起来」）
                try:
                    import sounddevice as _sd

                    self._refresh_devices(_sd)
                    self._device_index, self._device_name = self._pick_device(_sd)
                except Exception as exc:  # noqa: BLE001
                    log.info("语音：按键说话重新枚举设备失败（继续用当前设备）：%s", exc)
        if self.mode == "off":
            # 按键说话被关掉 = 热键不干活，只提醒一句
            self._bubble(VOICE_OFF_HINT, 3200)
            return False
        with self.lock:
            if self.recording.is_set():
                if self.mode == "call":
                    # 电话模式：别把当前这轮掐掉（掐了 _reopen_call 看到 cancel 就不续听了，
                    # 看起来就像「电话被关掉」——老大 2026-11-19 报的）
                    log.info("语音：电话模式在听，忽略这次触发（不取消）")
                    return False
                self.cancel.set()
                self._hide_listening()
                self._hide_bubble()
                return False
            self.recording.set()
            self.cancel.clear()
            self._listening_shown = False
            self.state = "listening"
        if self.mode != "call":
            # 按键说话：按下去就冒「我在听」，别等麦克风真检测到声音——
            # 老大按了热键就是要说话，气泡晚半秒或不冒都像没反应。
            self._show_listening()
        log.info("语音：开始录（%s）", self.mode)
        return True

    def status(self) -> dict:
        return {"enabled": self.enabled, "mode": self.mode, "state": self.state,
                "hotkey": self.hotkey, "hotkey_ok": self.hotkey_ok, "turns": self.turns,
                "device": getattr(self, "_device_name", ""),
                "device_index": getattr(self, "_device_index", -1),
                "rms": round(float(getattr(self, "_last_rms", 0.0)), 4),
                "threshold": round(float(getattr(self, "_last_thr", self.threshold)), 4),
                "last_blocks": int(getattr(self, "_last_blocks", 0)),
                "last_text": self.last_text[:80], "error": self.last_error}

    def is_speaking(self) -> bool:
        """这一刻是不是正在出声：不拿几十秒前的残留人声当「还在说」。"""
        if not self.recording.is_set() or getattr(self, "_last_voiced", 0.0) <= 0:
            return False
        return (time.time() - float(getattr(self, "_last_voiced_at", 0.0) or 0.0)) < 0.8

    # ------------------------------------------------------------ 内部
    def _bubble(self, text: str, duration_ms: int = 0) -> None:
        try:
            bridge = getattr(self.gateway, "bubble", None)
            if bridge is not None:
                bridge.show(text, duration_ms or None)
        except Exception as exc:  # noqa: BLE001
            log.debug("气泡没弹出来：%s", exc)

    def _hide_bubble(self) -> None:
        try:
            bridge = getattr(self.gateway, "bubble", None)
            if bridge is not None:
                bridge.hide()
        except Exception:  # noqa: BLE001
            pass

    def _show_listening(self) -> None:
        """真的检测到出声才冒「我在听」，一直留到这一句说完。"""
        if self._listening_shown:
            return
        self._listening_shown = True
        self._bubble(BUBBLE_LISTENING, int(self.max_record * 1000))

    def _hide_listening(self) -> None:
        if not self._listening_shown:
            return
        self._listening_shown = False
        self._hide_bubble()

    def _set_state(self, state: str) -> None:
        with self.lock:
            self.state = state

    # ------------------------------------------------------------ 主循环
    def run(self) -> None:
        try:
            import numpy as np
            import sounddevice as sd
        except Exception as exc:  # noqa: BLE001
            self.last_error = "sounddevice 不可用：%s" % exc
            log.warning("语音模式关闭：%s", self.last_error)
            return

        # 系统级热键：游戏（高完整性级别前台窗）里轮询读不到，必须用 RegisterHotKey。
        # **先注册热键、再挑麦克风**（2026-11-24）：挑麦失败时以前直接 return，
        # 热键根本没注册上——老大按 Ctrl+Alt+V 一点反应都没有，只能说「拉不起麦克风」。
        # 现在热键一定在，按一下就会走 manual_retry（重新枚举设备）再试。
        self.hotkey_thread = HotkeyThread(self._on_hotkey)
        self.hotkey_thread.start()
        self.hotkey_thread.ready.wait(2.0)
        self.hotkey_ok = bool(self.hotkey_thread.ok)
        if not self.hotkey_ok:
            log.warning("系统热键注册失败（%s），退回按键轮询（游戏里可能不灵）",
                        self.hotkey_thread.error or "未知原因")

        try:
            self._device_index, self._device_name = self._pick_device(sd)
            log.info("麦克风：%s（#%s）", self._device_name, self._device_index)
        except Exception as exc:  # noqa: BLE001
            self.last_error = "没有可用麦克风：%s" % exc
            self._mic_dead = True
            self._mic_dead_at = time.time()
            log.warning("语音：现在挑不出麦克风（%s）——热键还在，按一下会重新枚举再试",
                        exc)

        hotkey_was_down = False
        if self.mode == "call" and not self._mic_dead:
            # 2026-11-19：先把耳机麦克风拉起来（HFP 要 1~3 秒），再开听音窗，
            # 不然第一句永远录不到（以前就是这样）
            try:
                self._ensure_mic(sd, self._device_index)
            except Exception as exc:  # noqa: BLE001
                log.info("语音：预热麦克风失败（不影响后面重试）：%s", exc)
            self.begin()          # 电话模式：进来就先开一个听音窗
        while True:
            time.sleep(0.05)
            # 热键：按一下开，再按一下取消
            try:
                down = self._hotkey_down()
                if down and not hotkey_was_down:
                    # 系统热键回调没来（被别的钩子吞了/游戏抢了）时，轮询兜底；
                    # 回调刚来过就跳过，避免一次按键开两次。
                    if not self.hotkey_ok or time.time() - self._last_hotkey_at > 1.5:
                        self._on_hotkey()
                        log.info("语音热键：系统回调没来，轮询兜底触发")
                hotkey_was_down = down
            except Exception:  # noqa: BLE001
                pass
            if self.mode == "off":
                self._close_mic()
            if self._mic_dead and self.mode == "call":
                # 只有电话模式才「停着等设备变化」；按键说话每次按都要真试一次。
                self._check_mic_back(sd)
                time.sleep(1.0)
                continue
            if not self.recording.is_set():
                continue
            pcm = self._record_any(sd, np)
            self.recording.clear()
            too_short_voice = (self.mode == "call"
                               and getattr(self, "_last_voiced", 0.0) < self.call_min_voiced)
            if self.cancel.is_set() or pcm is None or len(pcm) / SAMPLE_RATE < self.min_record \
                    or too_short_voice:
                self._set_state("idle")
                log.info("语音：这次没录到有效内容（%.2fs，有效人声 %.2fs）",
                         (len(pcm) if pcm is not None else 0) / SAMPLE_RATE,
                         getattr(self, "_last_voiced", 0.0))
                self._reopen_call()
                continue
            self._set_state("thinking")
            self._bubble(BUBBLE_THINKING, 8000)
            # 2026-11-24 20:4x 老大：「都已经出声了，还在显示 唔……我想想」——
            # 一旦这边真的开始出声（预读的「嗯」也算），就把思考气泡收掉；
            # 只用 only_prefix 收「唔」开头的，不会误伤刚出来的回答气泡。
            self._hide_thinking_when_speaking()
            text = ""
            try:
                text = self._transcribe(pcm)
            except Exception as exc:  # noqa: BLE001
                self.last_error = str(exc)
                log.warning("语音转写失败：%s", exc)
            if not text.strip():
                self._bubble(HEARD_NOTHING, 3200)
                self._set_state("idle")
                self._reopen_call()
                continue
            self.last_text = text
            self.turns += 1
            log.info("语音：听到「%s」", text[:40])
            # 2026-11-24 老大交代：「我在听 / 唔……我想想」是**语音功能的一部分，不许删**。
            # 所以命令回合也不再藏它们——要减气泡就减别处（每点一下报一次那种）。
            try:
                self.gateway.voice_reply(text)
            except Exception as exc:  # noqa: BLE001
                self.last_error = str(exc)
                log.warning("语音回答失败：%s", exc)
                self._bubble(STUCK, 3200)
            self._set_state("idle")
            if self.mode == "call":
                self._reopen_call()

    def _hide_thinking_when_speaking(self) -> None:
        """一出声就把「唔……我想想」收掉（老大 2026-11-24 20:4x 报的）。

        以前思考气泡按 8 秒挂，模型/预读的「嗯」已经开口了它还赖在头上。
        这里盯着语音流水线：`speech.busy()` 一为真就发 `hide_say` + `only_prefix`
        ——桌宠那边只收开头是「唔」的气泡，回答气泡不受影响。
        """
        def _wait() -> None:
            base = 0
            try:
                base = int(getattr(getattr(self.gateway, "speech", None),
                                   "spoken_sentences", 0) or 0)
            except Exception:  # noqa: BLE001
                base = 0
            deadline = time.time() + 12.0
            while time.time() < deadline:
                try:
                    speech = getattr(self.gateway, "speech", None)
                    busy = bool(speech and (speech.busy()
                                            or int(getattr(speech, "spoken_sentences", 0) or 0) > base))
                except Exception:  # noqa: BLE001
                    busy = False
                if busy:
                    try:
                        self.gateway._write_pet_cmd(
                            {"hide_say": True, "only_prefix": BUBBLE_THINKING[:1]})
                    except Exception:  # noqa: BLE001
                        pass
                    return
                time.sleep(0.1)

        try:
            threading.Thread(target=_wait, daemon=True, name="hide-thinking").start()
        except Exception:  # noqa: BLE001
            pass

    def _reopen_call(self) -> None:
        """电话模式：没听到/没转出来也继续听；等她这一轮的话念完再开麦。"""
        if self.mode != "call" or self.cancel.is_set():
            return
        speech = getattr(self.gateway, "speech", None)
        deadline = time.time() + 90
        while (self.mode == "call" and not self.cancel.is_set()
               and speech is not None
               and (speech.busy() or bool(getattr(speech, "deferred", [])))):
            if time.time() > deadline:
                break
            time.sleep(0.2)
        if self.mode == "call" and not self.recording.is_set():
            self.begin()

    def _hotkey_down(self) -> bool:
        import ctypes

        u = ctypes.windll.user32
        ctrl = u.GetAsyncKeyState(VK_CONTROL) & 0x8000
        alt = u.GetAsyncKeyState(VK_MENU) & 0x8000
        key = u.GetAsyncKeyState(ord("V")) & 0x8000
        return bool(ctrl and alt and key)

    def manual_retry(self) -> bool:
        """手动再拉一次麦（电话模式的热键 / HTTP start）。

        电话模式平时「没麦就停着等设备变化」，但人按键就是明确的「现在再试一次」，
        所以这里把停着的状态清掉、重新挑一台设备，再开听（老大 2026-11-19 要的）。
        """
        was_dead = self._mic_dead
        self._mic_dead = False
        self._dev_bad.clear()
        if was_dead:
            # 2026-11-24：**只有「真没麦」时才重新枚举 + 重挑**。没麦 = 耳机刚连回来，
            # 旧设备表可能还没有它，这时候重枚举才有意义。
            # 平时按键只是想「现在开始听」，别关麦重开——老大要的是「拉起来就一直有麦」，
            # 每次按键都关一次开一次，耳机还会 A2DP↔HFP 切一下（pop 一声）。
            try:
                import sounddevice as sd

                self._refresh_devices(sd)
                self._device_index, self._device_name = self._pick_device(sd)
            except Exception as exc:  # noqa: BLE001
                log.info("语音：手动重试挑设备失败（继续用当前设备）：%s", exc)
        return self.begin()

    def _on_hotkey(self) -> None:
        """系统回调和轮询共用一个入口，1 秒内只认一次。"""
        now = time.time()
        if now - self._last_hotkey_at < 1.0:
            return
        self._last_hotkey_at = now
        if self.mode == "call":
            # 2026-11-19：电话模式是**常听**的，快捷键不该把电话挂掉。
            # 没在听、或者正处在「没麦停着」时，按一下 = 明确要求把麦再拉起来。
            if self._mic_dead or not self.recording.is_set():
                if self._mic_dead:
                    log.info("语音热键：电话模式重新拉起麦克风")
                self.manual_retry()
            else:
                log.info("语音热键：电话模式在听，忽略（不会挂断）")
            return
        self.begin()

    def _probe_device(self, sd, idx: int) -> int:
        """开一小会儿看看这个设备到底出不出数据；返回收到的采样数。

        2026-11-19：蓝牙耳麦要 HFP 唤醒，1～3 秒才出数据；以前只等 0.35 秒，
        永远探不到 → 判成「这台没数据」→ 戴上耳机就拉不起麦克风。
        名字像蓝牙/耳机的等 3 秒，其它还是 0.35 秒（别人的设备别变慢）。
        """
        got = [0]
        wait = 3.0 if self._is_bluetooth(self._device_names.get(idx, "")) else 0.35

        def cb(indata, frames, time_info, status):  # noqa: ANN001
            got[0] += len(indata)

        for rate in (SAMPLE_RATE, None):
            try:
                kw = {"samplerate": rate} if rate else {}
                with sd.InputStream(device=idx, channels=1, dtype="float32",
                                    blocksize=480, callback=cb, **kw):
                    time.sleep(wait)
                return got[0]
            except Exception:  # noqa: BLE001
                continue
        return 0

    BAD_INPUT = ("立体声混音", "stereo mix", "line input", "线路输入", "what u hear")
    GOOD_INPUT = ("麦克风", "microphone", "mic", "耳机", "headset", "airpods")

    BT_HINTS = ("hands-free", "handsfree", "bthhfenum", "bluetooth", "蓝牙", "airpods",
                "headset", "耳机", "wh-1000", "buds", "freebuds", "enco")

    def _is_bluetooth(self, name: str) -> bool:
        """蓝牙耳麦要靠 HFP 唤醒，要 1～3 秒才出数据，探针时间得给够（2026-11-19）。"""
        low = str(name or "").lower()
        return any(k in low for k in self.BT_HINTS)

    def _device_order(self, sd) -> list[int]:
        """候选顺序：系统默认输入 → 名字像麦克风/耳机的 → 其它；混音/线路输入排最后。"""
        try:
            default_idx = int(sd.default.device[0])
        except Exception:  # noqa: BLE001
            default_idx = -1
        inputs = [(i, d) for i, d in enumerate(sd.query_devices())
                  if d.get("max_input_channels", 0) > 0]
        if not inputs:
            return []
        self._device_names = {i: str(d["name"]) for i, d in inputs}

        def rank(item):
            i, d = item
            name = str(d["name"]).lower()
            if any(b in name for b in self.BAD_INPUT):
                return 3
            if i == default_idx:
                return 0
            if any(g in name for g in self.GOOD_INPUT):
                return 1
            return 2

        return [i for i, _d in sorted(inputs, key=rank)]

    def _pick_device(self, sd):
        """挑一个真能出声的麦克风，并把候选顺序排好。

        别选「立体声混音/线路输入」（那是系统声音，不是人说话）。挑的时候顺手试
        0.35 秒，能收到数据才算数（插孔没插麦 / 蓝牙耳机不在通话模式会一块都不给）。
        全都没数据时不报错停下 —— 按默认输入先顶着，录音那一刻还会往后再换。
        """
        want = self.device
        order = self._device_order(sd)
        if not order:
            raise RuntimeError("系统里没有输入设备")
        if want not in ("", None):
            if str(want).isdigit():
                idx = int(want)
                if idx not in order:
                    raise RuntimeError("配置的输入设备 #%d 不存在（或不是输入）" % idx)
                self._device_candidates = [idx] + [i for i in order if i != idx]
                return idx, self._device_names[idx]
            text = str(want).lower()
            for i in order:
                if text in self._device_names[i].lower():
                    self._device_candidates = [i] + [j for j in order if j != i]
                    return i, self._device_names[i]
            log.warning("语音：配置的麦克风「%s」没找到，按默认挑", want)
        for i in order:
            if any(b in self._device_names[i].lower() for b in self.BAD_INPUT):
                continue
            got = self._probe_device(sd, i)
            log.info("  试设备 #%d %s → %d 采样", i, self._device_names[i], got)
            if got > 0:
                self._device_candidates = [i] + [j for j in order if j != i]
                return i, self._device_names[i]
        log.warning(
            "语音：%d 个输入设备全都没数据——先看 Windows「设置→隐私→麦克风」有没有允许"
            "桌面应用，再看蓝牙耳机是不是在通话模式；现在按默认输入 #%d %s 顶着，"
            "录音时还会自动往后换", len(order), order[0], self._device_names.get(order[0], "?"))
        self._device_candidates = order
        return order[0], self._device_names[order[0]]

    def _ensure_mic(self, sd, dev: int):
        """电话模式：整通电话只开一路输入流（2026-11-19）。

        每次开麦/关麦都会让蓝牙耳机在 A2DP 和 HFP 之间切一次，
        切换瞬间就有 pop/滋滋，还会把她说话的音质一起拖成免提档。
        所以电话模式进来开一次，退出才关。
        """
        mic = getattr(self, "_mic", None)
        # 设备序号会漂（拔插耳机、蓝牙切 A2DP/HFP、Windows 重排顺序）。旧序号直接开流会报
        # `Invalid device`，电话模式就会「开→失败→关→换下一台」每 1～2 秒循环一次，
        # 每一下都是一声 pop —— 老大听到的「隔一会一个噪音」就是这个（2026-11-19 修）。
        try:
            inputs = {i for i, d in enumerate(sd.query_devices())
                      if d.get("max_input_channels", 0) > 0}
        except Exception:  # noqa: BLE001
            inputs = set()
        if inputs and int(dev) not in inputs:
            log.info("语音：设备 #%s 已经不在了，重新挑一台麦克风", dev)
            try:
                dev, name = self._pick_device(sd)
                self._device_index, self._device_name = dev, name
            except Exception as exc:  # noqa: BLE001
                log.warning("语音：重新挑麦克风失败：%s", exc)
                dev = min(inputs)
        if mic and mic["dev"] == dev:
            if mic["stream"].active:
                return mic["stream"], mic["q"], mic["rate"]
            try:  # 流被系统暂停过：先就地重启，别关掉重开（又会 pop 一下）
                mic["stream"].start()
                if mic["stream"].active:
                    return mic["stream"], mic["q"], mic["rate"]
            except Exception:  # noqa: BLE001
                pass
        self._close_mic()
        q: "queue.Queue" = queue.Queue(maxsize=600)

        def cb(indata, frames, time_info, status):  # noqa: ANN001
            try:
                q.put_nowait(indata.copy().reshape(-1))
            except queue.Full:
                pass

        def _open(r):
            return sd.InputStream(samplerate=r, channels=1, dtype="float32",
                                  blocksize=int(r * BLOCK_SECONDS),
                                  callback=cb, device=dev)

        rate = SAMPLE_RATE
        try:
            stream = _open(rate)
        except Exception:
            info = sd.query_devices(dev)
            rate = int(info.get("default_samplerate") or 48000)
            stream = _open(rate)
        stream.start()
        self._mic = {"stream": stream, "q": q, "rate": rate, "dev": dev}
        log.info("语音：电话模式常开麦克风 #%s（%s，%d Hz）",
                 dev, self._device_names.get(dev, "?"), rate)
        return stream, q, rate

    def warm_asr(self) -> None:
        """给 ASR 发一小段静音，让它先把模型加载好。

        2026-11-24：ASR 跑的是 faster-whisper，**第一次转写要现加载模型**（实测好几秒），
        老大听到的就是「第一句话特别慢」。开机先空转一次，之后按快捷键就是热的。
        """
        try:
            import numpy as np

            pcm = np.zeros(int(SAMPLE_RATE * 0.2), dtype="float32")
            body, ctype = _multipart_wav(_to_wav_bytes(pcm), "zh")
            req = urllib.request.Request(self.asr_url, data=body,
                                         headers={"Content-Type": ctype})
            with urllib.request.urlopen(req, timeout=180) as resp:
                resp.read()
            log.info("语音：ASR 预热完成（第一句不用再等模型加载）")
        except Exception as exc:  # noqa: BLE001
            log.info("语音：ASR 预热没成（不影响用）：%s", exc)

    def prewarm(self) -> None:
        """电话模式的「拉起麦克风」：先把流开起来，别等第一句才唤醒耳机。"""
        try:
            import sounddevice as sd
        except Exception as exc:  # noqa: BLE001
            log.info("语音：预热麦克风失败（sounddevice 不可用）：%s", exc)
            return
        # 重新进电话模式 = 用户可能刚接了麦，给它一次机会
        self._mic_dead = False
        self._dev_bad.clear()
        try:
            self._ensure_mic(sd, self._device_index)
        except Exception as exc:  # noqa: BLE001
            log.info("语音：预热麦克风失败（等录音时再试）：%s", exc)

    @staticmethod
    def _device_signature(sd) -> tuple:
        """当前输入设备列表的指纹（名字 + hostapi）。只查表，不开麦，没有 pop。"""
        try:
            return tuple(sorted((str(d.get("name")), int(d.get("hostapi", -1)))
                                for d in sd.query_devices()
                                if d.get("max_input_channels", 0) > 0))
        except Exception:  # noqa: BLE001
            return ()

    def _mark_mic_dead(self, sd) -> None:
        """一台都打不开：先停着，别再反复开麦（每次都是一声 pop）。"""
        if self._mic_dead:
            return
        self._mic_dead = True
        self._mic_dead_at = time.time()
        self._dev_sig = self._device_signature(sd)
        self._set_state("idle")
        self.recording.clear()
        self.last_error = "麦克风都没数据，已暂停检测；设备变化后自动重试"
        log.warning("语音：没有可用的麦克风，暂停检测（等输入设备变化再试）")

    def _refresh_devices(self, sd) -> bool:
        """重新枚举输入设备（PortAudio 只在初始化时枚举一次，之后一直用那张旧表）。

        2026-11-24 老大报「又拉不起麦克风了」：网关启动那会儿蓝牙耳机还在 A2DP/没连上，
        PortAudio 只枚举到 4 台（全是 WDM-KS），之后**一直用这张旧表**——耳机明明在，
        表里就是没有，于是「设备变化」永远检测不到、麦克风永远拉不起来。
        重新 Pa_Terminate + Pa_Initialize 就能拿到完整的 9 台。
        """
        try:
            self._close_mic()          # 重初始化会把所有流一起干掉，先好好关掉
        except Exception:  # noqa: BLE001
            pass
        # 输出流也会被 Pa_Terminate 干掉；先丢掉引用，下一次播报重建（不 close，close 会崩）
        try:
            speech = getattr(self.gateway, "speech", None)
            drop = getattr(speech, "drop_out_stream", None)
            if callable(drop):
                drop()
        except Exception:  # noqa: BLE001
            pass
        try:
            sd._terminate()
            sd._initialize()
            log.info("语音：重新枚举输入设备（现在 %d 台）", len(self._device_signature(sd)))
            return True
        except Exception as exc:  # noqa: BLE001
            log.info("语音：重新枚举输入设备失败：%s", exc)
            return False

    def _check_mic_back(self, sd) -> None:
        """没麦的时候**退避着**再试（2026-11-25 18:xx 重写）。

        以前 call 模式每秒 `query_devices()`、每 12 秒 `Pa_Terminate/Pa_Initialize`，
        蓝牙耳机（iKF-King）一抖，整个网关进程直接崩（WER：pythonw.exe / ntdll
        0xc0000005、0xc0000374，17:32~17:36 连崩三次，重启时打游戏就卡）。
        现在：30s 起、翻倍到最多 300s；游戏在前台时起手 120s。
        等设备变化再重试的思路没变，只是别把 PortAudio 当玩具捏。
        """
        now = time.time()
        if now < float(getattr(self, "_mic_wait_until", 0.0) or 0.0):
            return
        sig = self._device_signature(sd)
        stale = (now - float(getattr(self, "_mic_dead_at", 0.0) or 0.0)) > 12.0
        if stale and (len(sig) < 6 or sig == self._dev_sig):
            old_n = len(sig)
            if self._refresh_devices(sd):
                sig2 = self._device_signature(sd)
                if sig2 and sig2 != sig:
                    log.info("语音：重新枚举后设备表变了（%d → %d 台），重新试麦克风",
                             old_n, len(sig2))
                    sig = sig2
                    self._dev_sig = None          # 逼下面那步「重新挑设备」跑起来
            # 重枚举过就把计时器重置；接下来按退避等（不再每秒/每 12 秒捏一次）
            self._mic_dead_at = now
            self._mic_fail = int(getattr(self, "_mic_fail", 0)) + 1
            base = 120.0 if self._game_running() else 30.0
            self._mic_wait_until = now + min(300.0, base * (2 ** min(self._mic_fail, 3)))
        if not sig or sig == self._dev_sig:
            return
        log.info("语音：输入设备变了，重新检测麦克风")
        self._mic_dead = False
        self._dev_bad.clear()
        try:
            self._device_index, self._device_name = self._pick_device(sd)
        except Exception as exc:  # noqa: BLE001
            log.warning("语音：重新挑麦克风失败：%s", exc)
            self._mic_dead = True
            self._mic_dead_at = time.time()
            self._dev_sig = sig
            self._mic_fail = int(getattr(self, "_mic_fail", 0)) + 1
            self._mic_wait_until = time.time() + 30.0 * (2 ** min(self._mic_fail, 3))
            return
        self._mic_fail = 0
        self._mic_wait_until = 0.0
        if self.mode == "call":
            self.begin()

    def _game_running(self) -> bool:
        """前台是不是游戏（退避时游戏里更保守，少碰 PortAudio）。"""
        try:
            gw = getattr(self, "gateway", None)
            return bool(gw and gw.current_game())
        except Exception:  # noqa: BLE001
            return False

    def _close_mic(self) -> None:
        mic = getattr(self, "_mic", None)
        self._mic = None
        if not mic:
            return
        try:
            mic["stream"].stop()
            mic["stream"].close()
        except Exception:  # noqa: BLE001
            pass
        log.info("语音：关掉常开麦克风")

    def _record_once(self, sd, np, device: int | None = None):
        """录到「静音够久 / 到上限 / 被取消」为止，返回 float32 单声道。

        ``device`` 不传就用当前设备；一块数据都收不到时 0.8 秒就收工，
        让上层（`_record_any`）换下一台候选设备。
        """
        dev = self._device_index if device is None else int(device)
        blocks: "queue.Queue" = queue.Queue()
        self._last_blocks = 0
        self._last_voiced = 0.0
        self._last_voiced_at = 0.0

        def cb(indata, frames, time_info, status):  # noqa: ANN001
            if self.cancel.is_set():
                return
            blocks.put(indata.copy().reshape(-1))

        frames = []
        heard = False
        silence = 0.0
        started = time.time()
        rate = SAMPLE_RATE
        calib: list[float] = []
        peak_rms = 0.0
        # 校准前先宽松一点（按配置的一半，最低 0.004），免得第一句话被卡掉
        thr = max(0.004, self.threshold * 0.4)
        self._last_thr = thr
        # 电话模式 / 按键说话都复用一路常开流（按键模式也保持开着，别一会儿掉回没麦状态）
        use_shared = self.mode in ("call", "ptt")
        try:
            if use_shared:
                stream, blocks, rate = self._ensure_mic(sd, dev)
                try:
                    while True:
                        blocks.get_nowait()   # 清掉上一轮残留（否则会读到旧话）
                except queue.Empty:
                    pass
            else:
                # 有些设备不吃 16k（WASAPI 会直接拒），那就按它的默认采样率录，事后再降
                def _open(r):
                    return sd.InputStream(samplerate=r, channels=1, dtype="float32",
                                          blocksize=int(r * BLOCK_SECONDS), callback=cb,
                                          device=dev)

                try:
                    stream = _open(SAMPLE_RATE)
                except Exception:
                    info = sd.query_devices(dev)
                    rate = int(info.get("default_samplerate") or 48000)
                    stream = _open(rate)
                if not stream.active:
                    stream.start()
            try:
                while True:
                    if self.cancel.is_set():
                        return None
                    try:
                        block = blocks.get(timeout=0.5)
                    except queue.Empty:
                        if time.time() - started > self.max_record:
                            break
                        # 一块都没有：多半是这台设备不出数据，早点收工换下一台
                        grace = (5.0 if self._is_bluetooth(self._device_names.get(dev, ""))
                                 else 1.5)
                        if not frames and time.time() - started > grace:
                            log.info("语音：设备 #%s 一块数据都没有，收工", dev)
                            self._last_blocks = 0
                            return None
                        # 设备根本不出数据时也要收工，别干等 30 秒
                        if not heard and time.time() - started > (
                                self.call_window if self.mode == "call" else self.no_speech_timeout):
                            log.info("语音：没听到人声（收到 %d 块），收工", len(frames))
                            self._last_blocks = len(frames)
                            return None
                        continue
                    rms = float(np.sqrt((block ** 2).mean()))
                    self._last_rms = rms
                    if rms > peak_rms:
                        peak_rms = rms
                    # 开头的几块先估环境噪声：蓝牙耳麦增益常常很低（实测静音 RMS 0.0002），
                    # 固定 0.012 的阈值会「一直听不到人声」。自适应阈值 = 噪声×6，
                    # 夹在 [0.003, 配置值] 之间——吵的麦还是按配置走，安静的就放低。
                    if not heard and len(calib) < 8:
                        calib.append(rms)
                        if len(calib) == 8:
                            noise = min(calib) if calib else 0.0
                            thr = max(0.003, min(self.threshold, noise * 6.0))
                            self._last_thr = thr
                            log.info("语音：环境噪声 %.4f → 判定阈值 %.4f（配置 %.4f）",
                                     noise, thr, self.threshold)
                    if rms >= thr:
                        self._last_voiced += BLOCK_SECONDS
                        self._last_voiced_at = time.time()
                        if not heard:
                            self.last_onset_at = time.time()
                            heard = True
                        # 电话模式要等够「有效人声」才冒，短促一声不显示也不回复
                        show_at = (self.call_min_voiced if self.mode == "call"
                                   else self.onset_voiced)
                        if self._last_voiced >= show_at:
                            self._show_listening()
                        silence = 0.0
                    elif heard:
                        silence += BLOCK_SECONDS
                    frames.append(block)
                    if time.time() - started > self.max_record:
                        break
                    if heard and silence >= self.vad_silence:
                        break
                    # 一直没人说话：别干等到 30 秒（电话模式给 call_window，按键模式给 3 秒）
                    if not heard and time.time() - started > (
                            self.call_window if self.mode == "call" else self.no_speech_timeout):
                        log.info("语音：没听到人声（收到 %d 块，最大 rms %.4f，阈值 %.4f）",
                                 len(frames), peak_rms, thr)
                        self._last_blocks = len(frames)
                        return None
            finally:
                self._hide_listening()
                if not use_shared:
                    try:
                        stream.stop()
                        stream.close()
                    except Exception:  # noqa: BLE001
                        pass
        except Exception as exc:  # noqa: BLE001
            self.last_error = str(exc)
            log.warning("录音失败：%s", exc)
            return None
        if not frames:
            self._last_blocks = 0
            return None
        self._last_blocks = len(frames)
        pcm = np.concatenate(frames)
        if rate != SAMPLE_RATE and len(pcm) > 1:
            # 设备默认采样率不是 16k：线性插值降到 16k（够 ASR 用，不引额外依赖）
            n_out = int(len(pcm) * SAMPLE_RATE / float(rate))
            pcm = np.interp(
                np.linspace(0, len(pcm) - 1, n_out, dtype="float32"),
                np.arange(len(pcm), dtype="float32"),
                pcm,
            ).astype("float32")
            log.info("语音：设备 %dHz → 16000Hz", rate)
        return pcm

    def _record_any(self, sd, np):
        """按候选顺序录：当前设备一块数据都不给就立刻换下一台，不用再按一次键。

        2026-11-18 修：设备序号会随耳机插拔/蓝牙切换变，启动时挑中的那台可能已经
        死了（Windows 里还留着名字，开流却一块数据都不给）。以前只在「0 块 + 没配
        设备 + 默认输入跟当前不一样」时才换一次，实际经常换不动；现在无条件往后试，
        一次按键内就能落到真能出声的那台。
        """
        order = list(self._device_candidates) or [self._device_index]
        # 设备表一变，候选里的**序号就全错位**（拔插耳机后 #16 从 WDM-KS 变成别的东西）。
        # 每次录音前对一遍名字表，对不上就重新挑——否则会一直拿旧序号撞空设备。
        try:
            live = {i: str(d.get("name")) for i, d in enumerate(sd.query_devices())
                    if d.get("max_input_channels", 0) > 0}
        except Exception:  # noqa: BLE001
            live = {}
        if live and (any(i not in live for i in order)
                     or any(self._device_names.get(i) != live.get(i) for i in order)):
            log.info("语音：设备表变了，重新挑麦克风")
            try:
                self._device_index, self._device_name = self._pick_device(sd)
                self._dev_bad.clear()
            except Exception as exc:  # noqa: BLE001
                log.warning("语音：重新挑麦克风失败：%s", exc)
            order = list(self._device_candidates) or [self._device_index]
        now = time.time()
        # 最近打不开/不出数据的设备先别碰（冷却 60 秒）。否则电话模式会每 1～2 秒
        # 开一次麦再关一次，每一下都是一声噪音。
        fresh = [i for i in order if now - self._dev_bad.get(i, 0.0) >= self._bad_cooldown]
        if not fresh:
            # 全部都在冷却 = 上一轮已经确定一台都不行：直接停手，等设备变化。
            self._mark_mic_dead(sd)
            return None
        order = fresh
        for n, idx in enumerate(order):
            if self.cancel.is_set():
                return None
            try:
                pcm = self._record_once(sd, np, device=idx)
            except Exception as exc:  # noqa: BLE001
                log.warning("语音：设备 #%s 录音出错（%s）", idx, exc)
                self._dev_bad[idx] = time.time()
                continue
            if pcm is not None and len(pcm):
                self._dev_bad.pop(idx, None)
                if idx != self._device_index:
                    self._device_index = idx
                    self._device_name = self._device_names.get(idx, str(idx))
                    log.info("语音：改用设备 #%s %s 录", idx, self._device_name)
                return pcm
            if getattr(self, "_last_blocks", 0) > 0:
                # 有数据，只是没听到人声/太短 —— 不用再换设备
                return pcm
            self._dev_bad[idx] = time.time()
            if n + 1 < len(order):
                log.info("语音：换下一台输入设备试试")
        # 全都试过了还不行：**停手**，等输入设备变化再试。
        # 不能「过 60 秒再试一轮」——那正好是老大听到的「每分钟一声噪音」。
        self._mark_mic_dead(sd)
        return None

    def _transcribe(self, pcm) -> str:
        wav = _to_wav_bytes(pcm)
        body, ctype = _multipart_wav(wav, self.asr_language)
        req = urllib.request.Request(self.asr_url, data=body,
                                     headers={"Content-Type": ctype})
        with urllib.request.urlopen(req, timeout=90) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
        return str(data.get("text") or "").strip()
