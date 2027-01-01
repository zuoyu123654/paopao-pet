# -*- coding: utf-8 -*-
"""存在感调度：两分钟一拍、识屏为主、碎碎念补位、身体一直在动。

设计原则（2026-11-25 定稿）：
- 识屏管线完全不动：它说过了就算这一拍说过了，这里只补“没人说话”的拍。
- 每拍只出一句：语音 + 气泡一起走 speech.say()，不另起气泡通道。
- 事件（DSH/游戏）由各自的模块直接说，这里只负责“安静太久”的补位。
- 身体动作单独一条线：每 15~40 秒挑一个现有动作，软执行（忙的时候桌宠会忽略）。
"""
from __future__ import annotations

import json
import logging
import os
import random
import sys
import threading
import time

log = logging.getLogger("petgw")

APP_DIR = os.path.dirname(os.path.abspath(__file__))
try:
    _MEMORY_DIR = os.environ.get("PAOPAO_MEMORY_DIR") or os.path.abspath(
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "memory"))
    if _MEMORY_DIR not in sys.path:
        sys.path.insert(0, _MEMORY_DIR)
    import hub as LIFE_MEMORY
except Exception:  # noqa: BLE001
    LIFE_MEMORY = None


def _now() -> float:
    return time.time()


class GameResultWatcher(threading.Thread):
    """看游戏结算：OCR 关键词 → 死亡/胜利一句。认不准就不说。

    只在模式是 game（或前台有真游戏）时跑；区域/关键词都在 config.game_result。
    """

    def __init__(self, cfg: dict, gateway):
        super().__init__(name="game-result", daemon=True)
        conf = cfg.get("game_result") or {}
        self.cfg = cfg
        self.gateway = gateway
        self.enabled = bool(conf.get("enabled", False))
        self.interval = max(1.0, float(conf.get("interval", 3.0)))
        self.cooldown = max(10.0, float(conf.get("cooldown", 90)))
        self.region = conf.get("region") or [0.15, 0.45, 0.85, 0.92]
        self.death = [str(x) for x in (conf.get("death") or
                                       ["战斗失败", "挑战失败", "队伍全灭", "复苏", "重新挑战"])]
        self.win = [str(x) for x in (conf.get("win") or
                                     ["挑战成功", "战斗胜利", "获得奖励", "结算"])]
        self.last_fire = 0.0
        self.last_kind = ""

    def run(self) -> None:
        if not self.enabled:
            return
        time.sleep(8)
        while True:
            try:
                self._tick()
            except Exception as exc:  # noqa: BLE001
                log.debug("游戏结算检测失败：%s", exc)
            time.sleep(self.interval)

    def _tick(self) -> None:
        try:
            game = self.gateway.current_game() or ""
        except Exception:
            game = ""
        try:
            mode = str(self.gateway.mode.get() or "")
        except Exception:
            mode = ""
        if mode != "game":
            return
        now = _now()
        if now - self.last_fire < self.cooldown:
            return
        text = self._ocr()
        if not text:
            return
        kind = ""
        for w in self.death:
            if w and w in text:
                kind = "death"
                break
        if not kind:
            for w in self.win:
                if w and w in text:
                    kind = "win"
                    break
        if not kind:
            return
        self.last_fire = now
        self.last_kind = kind
        line = ("哎——这波可惜" if kind == "death" else "赢啦！")
        if kind == "death" and random.random() < 0.35:
            line = "又没了…"
        log.info("游戏结算：%s（%s）→ %s", kind, game or mode, line)
        try:
            self.gateway.speech.say(line, tag="game", bubble_ms=5000)
            presence = getattr(self.gateway, "presence", None)
            if presence is not None:
                presence.note_spoken()
        except Exception as exc:  # noqa: BLE001
            log.info("游戏结算那句没说出来：%s", exc)

    def _ocr(self) -> str:
        try:
            import ctypes
            import sys
            pet_dir = os.environ.get("PAOPAO_PET_DIR") or os.path.join(
                os.path.dirname(APP_DIR), "pet")
            # 桌宠目录优先（screen_clicker.py 在那儿）
            alt = pet_dir
            if os.path.isdir(alt) and alt not in sys.path:
                sys.path.insert(0, alt)
            import screen_clicker as sc
            u = ctypes.windll.user32
            w, h = u.GetSystemMetrics(0), u.GetSystemMetrics(1)
            r = self.region
            region = (int(w * float(r[0])), int(h * float(r[1])),
                      int(w * float(r[2])), int(h * float(r[3])))
            rows = sc.ocr_rows(region=region, scale=1)
            return " ".join(str(x[0]) for x in rows if x and str(x[0]).strip())
        except Exception as exc:  # noqa: BLE001
            log.debug("结算 OCR 失败：%s", exc)
            return ""


class Presence(threading.Thread):
    """两分钟一拍：识屏为主、碎碎念补位；另有身体动作调度。"""

    def __init__(self, cfg: dict, gateway):
        super().__init__(name="presence", daemon=True)
        conf = cfg.get("presence") or {}
        self.cfg = cfg
        self.gateway = gateway
        self.enabled = bool(conf.get("enabled", False))
        self.beat = max(20.0, float(conf.get("beat_seconds", 120)))
        self.min_gap = max(10.0, float(conf.get("min_gap", 40)))
        self.max_gap = max(self.beat, float(conf.get("max_gap", 240)))
        self.mutter_on = bool(conf.get("mutter", True))
        self.actions_on = bool(conf.get("actions", True))
        self.action_min = max(8.0, float(conf.get("action_min_gap", 16)))
        self.action_max = max(self.action_min, float(conf.get("action_max_gap", 36)))
        self.afterglow_chance = max(0.0, min(1.0, float(conf.get("afterglow_chance", 0.6))))
        self.afterglow_min = max(20.0, float(conf.get("afterglow_min", 45)))
        self.afterglow_max = max(self.afterglow_min, float(conf.get("afterglow_max", 75)))
        self._afterglow: dict = {}
        care = cfg.get("care") or {}
        self.care_on = bool(care.get("enabled", False))
        self.care_water = max(20.0, float(care.get("water_minutes", 60))) * 60
        self.care_stand = max(20.0, float(care.get("stand_minutes", 70))) * 60
        self.care_eyes = max(15.0, float(care.get("eyes_minutes", 45))) * 60
        self.care_max = max(1, int(care.get("max_per_day", 8)))
        self._care_last = {k: _now() for k in ("water", "stand", "eyes", "meal", "sleep")}
        self._care_day = ""
        self._care_count = 0
        self.lines = self._load_lines()
        self.last_any = _now()          # 最近一次“她说话了”（任何来源）
        self.last_vision_at = 0.0
        self.last_vision_text = ""
        self.vision_pending_at = 0.0    # 识屏请求已发出、回复还没回来
        self._next_try = 0.0            # 模型说 <skip>/失败后，过一会儿再试
        self._pregen: dict = {}         # 提前生成的碎碎念
        self._gen_busy = False
        self.recent_lines: list[str] = []
        self._last_seen_feed = 0.0
        self._last_state = {}
        self._talk = False
        self._next_action = _now() + random.uniform(6, 14)
        self._used: dict[str, float] = {}
        self._ctx_at = 0.0
        self._ctx: dict = {"kind": "idle", "profile": "unknown", "app": "", "title": "",
                           "game": "", "hour": 0, "profile_since": 0.0}
        self._profile_last = ""
        self._profile_since = 0.0
        self.all_actions = self._scan_actions()
        try:
            self.game_result = GameResultWatcher(cfg, gateway)
            self.game_result.start()
        except Exception as exc:  # noqa: BLE001
            self.game_result = None
            log.warning("游戏结算检测没起来（不影响别的）：%s", exc)

    # ------------------------------------------------------------ 台词库
    def _load_lines(self) -> dict:
        path = os.path.join(APP_DIR, "presence_lines.json")
        try:
            with open(path, "r", encoding="utf-8-sig") as f:
                data = json.load(f)
            if isinstance(data, dict):
                return {str(k): [str(x) for x in (v or []) if str(x).strip()]
                        for k, v in data.items()}
        except Exception:
            pass
        return {
            "coding": ["这行又红了？", "你盯这个文件挺久了", "写累了就歇会儿",
                       "这段我上次见你改过", "键盘敲得挺响啊"],
            "dsh": ["还在跑呢，我盯着", "这任务有点久啊", "跑完记得叫我",
                    "你忙你的，我不吵"],
            "game": ["这图你熟啊", "又死这儿了？", "手速可以嘛", "这波有点亏",
                     "打完这把你歇会儿吧"],
            "video": ["这段我看过", "后面有刀，小心", "你笑点真低", "这字幕翻得一般",
                      "看半天了，眼睛不酸？"],
            "live": ["主播今天挺能说", "这弹幕刷得", "你送礼物了没", "这波节目效果"],
            "idle": ["好无聊啊", "你忙你的，我趴会儿", "有点想吃白饭",
                     "今天天气怎么样", "你是不是把我忘了"],
            "morning": ["早上好，吃饭了没", "又早起干活啊", "先喝口水吧"],
            "noon": ["到饭点了", "先吃饭吧，别拖", "我闻到饭味了"],
            "evening": ["天黑了", "今天过得挺快", "晚上吃点好的"],
            "night": ["困了……", "还不睡啊", "陪你一会儿我就去睡", "这个点该休息了"],
            "general": ["嗯哼", "我在呢", "你说", "怎么了", "看你这表情"],
        }

    # ------------------------------------------------------------ 外部事件
    def note_vision_start(self) -> None:
        """桌宠的主动识屏请求已经发出：碎碎念先闭嘴，等它回来。"""
        self.vision_pending_at = _now()
        log.info("存在感：识屏请求发出，碎碎念让路")

    def note_vision_end(self) -> None:
        self.vision_pending_at = 0.0

    def note_vision(self, text: str) -> None:
        """识屏说过了：这一拍算有内容，碎碎念让路。"""
        now = _now()
        self.vision_pending_at = 0.0
        self.last_vision_at = now
        self.last_vision_text = str(text or "")[:160]
        self.last_any = now
        self.recent_lines = []
        text = str(text or "").strip()
        if len(text) >= 12 and random.random() < self.afterglow_chance:
            self._afterglow = {
                "at": now + random.uniform(self.afterglow_min, self.afterglow_max),
                "seed": text[:240],
            }
            log.info("存在感：这条识屏排了一句回响（%.0fs 后）",
                     self._afterglow["at"] - now)

    def note_spoken(self) -> None:
        """任何来源说了话（DSH/事件/语音）都算一拍。"""
        self.last_any = max(self.last_any, _now())

    def force_mutter(self) -> str:
        """调试/手动触发一句（POST /presence）。"""
        now = _now()
        text = self._generate_line(now, force=True)
        if not text:
            text = "我在呢"
        self._say(text, now)
        return text

    # ------------------------------------------------------------ 主循环
    def run(self) -> None:
        if not self.enabled:
            return
        while True:
            try:
                self._tick()
            except Exception as exc:  # noqa: BLE001
                log.warning("存在感 tick 失败：%s", exc)
            time.sleep(0.5)

    def _tick(self) -> None:
        now = _now()
        self._sync_spoken(now)
        self._sync_talk(now)
        self._maybe_action(now)
        if not self.enabled or not self.mutter_on:
            return
        # 2026-11-26 老大：小游戏窗口开着的时候**连碎碎念也关掉**。
        # 识屏已经用 vision_pause 停了，但存在感的碎碎念是另一条路（她自己计时开口），
        # 还会在游戏旁边冒一句，吵。这里整条停：不关照、不回响、不生成碎碎念。
        if getattr(self.gateway, "game_active", False):
            return
        if self._mode_off():
            return
        if self._busy_speaking():
            return
        if self._maybe_care(now):
            return
        if self._maybe_afterglow(now):
            return
        if self._vision_waiting(now):
            return
        self._maybe_pregen(now)
        gap = now - self.last_any
        if gap < self.min_gap:
            return
        if gap < self.beat and gap < self.max_gap:
            return
        if now < self._next_try:
            return
        text = self._take_pregen(now)
        if not text:
            if self._gen_busy:
                return                 # 提前那句还在生成，等它一下，别重复调模型
            text = self._generate_line(now)
        if not text:
            self._next_try = now + 60  # <skip> / 模型失败：别每 0.5 秒重试
            return
        self._say(text, now)

    def _maybe_care(self, now: float) -> bool:
        """主动关照：喝水/起身/护眼/饭点/睡觉。只做本地计时，不上传。"""
        if not self.care_on:
            return False
        if self.vision_pending_at:
            return False
        lt = time.localtime(now)
        day = time.strftime("%Y-%m-%d", lt)
        if day != self._care_day:
            self._care_day = day
            self._care_count = 0
        if self._care_count >= self.care_max:
            return False
        hour = lt.tm_hour
        if hour < 7:
            return False
        try:
            if str(self.gateway.mode.get() or "") in ("off", "game"):
                return False
        except Exception:
            return False
        ctx = self._context(now)
        if not ctx.get("app") or ctx.get("profile") == "self":
            return False
        # 饭点/睡觉：一天一次
        if 11 * 60 + 30 <= hour * 60 + lt.tm_min <= 13 * 60 and now - self._care_last["meal"] > 4 * 3600:
            return self._care("饭点了，先吃饭吧", "meal", now)
        if 17 * 60 + 30 <= hour * 60 + lt.tm_min <= 19 * 60 + 30 and now - self._care_last["meal"] > 4 * 3600:
            return self._care("晚上吃点好的，别拖", "meal", now)
        if (hour * 60 + lt.tm_min >= 23 * 60 + 5 or hour < 2) and now - self._care_last["sleep"] > 6 * 3600:
            return self._care("这个点该睡了，别熬太晚", "sleep", now)
        if now - self._care_last["water"] >= self.care_water:
            return self._care("喝口水吧", "water", now)
        if now - self._care_last["stand"] >= self.care_stand:
            return self._care("起来走两步", "stand", now)
        if now - self._care_last["eyes"] >= self.care_eyes:
            return self._care("看远处歇 20 秒", "eyes", now)
        return False

    def _care(self, text: str, kind: str, now: float) -> bool:
        log.info("关照：%s（%s）", text, kind)
        try:
            self.gateway.speech.say(text, tag="care", bubble_ms=6000)
        except Exception as exc:  # noqa: BLE001
            log.info("关照那句没说出来：%s", exc)
            return False
        self._care_last[kind] = now
        self._care_count += 1
        self.last_any = now
        try:
            if LIFE_MEMORY is not None:
                LIFE_MEMORY.record_activity(
                    "care", "主动关照老大：%s" % text, channel="presence",
                    source="self", importance=0.4, refs={"kind": kind})
        except Exception:  # noqa: BLE001
            pass
        return True

    def _maybe_afterglow(self, now: float) -> bool:
        """识屏结果的“回响”：同一条观察，隔 45~75 秒变成一句短嘀咕。"""
        a = self._afterglow or {}
        if not a:
            return False
        if now < float(a.get("at") or 0):
            return False
        if self.vision_pending_at:
            return False
        if self._busy_speaking():
            a["at"] = now + 8.0
            return True
        if now - float(a.get("at") or 0) > 120:
            self._afterglow = {}
            return False
        seed = str(a.get("seed") or "")
        self._afterglow = {}
        text = self._generate_line(now, seed=seed)
        if not text:
            return False
        self._say(text, now)
        log.info("存在感：识屏回响（%d 字）", len(text))
        return True

    def _frames_new_since(self, ts: float) -> bool:
        try:
            items = self.gateway.frames.snapshot(1)
            return bool(items and float(items[-1][0]) > float(ts) + 1.0)
        except Exception:
            return False

    def _vision_waiting(self, now: float) -> bool:
        """识屏在路上/马上要发请求：碎碎念让路，别抢在它前面说。"""
        pending = float(getattr(self, "vision_pending_at", 0.0) or 0.0)
        if pending:
            if now - pending < 90.0:
                return True
            self.vision_pending_at = 0.0
        # 画面有新帧，且识屏的 120 秒周期快到了（±15 秒内）：先等着，
        # 别在识屏请求发出前 10 秒抢先说一句（2026-11-25 真机踩过）。
        if self.last_vision_at > 0:
            due = self.last_vision_at + self.beat
            if due - 15.0 <= now < due + 15.0 and self._frames_new_since(self.last_vision_at):
                return True
        return False

    def _sig(self, now: float) -> tuple:
        ctx = self._context(now)
        return (ctx.get("profile"), ctx.get("app"), ctx.get("title", "")[:40],
                ctx.get("game"), ctx.get("hour"), int(self.last_vision_at))

    def _maybe_pregen(self, now: float) -> None:
        """到点前 30 秒先把那句问出来，到点直接念，别现想。"""
        if now - self.last_any < self.beat - 30.0 or self._gen_busy:
            return
        if self.vision_pending_at:
            return
        sig = self._sig(now)
        old = self._pregen or {}
        if old.get("sig") == sig and (old.get("text") or ""):
            return
        if old.get("busy_sig") == sig and now - float(old.get("at") or 0) < 60.0:
            return
        self._pregen = {"busy_sig": sig, "sig": sig, "text": "", "at": now}
        threading.Thread(target=self._pregen_worker, args=(sig,),
                         name="presence-gen", daemon=True).start()

    def _pregen_worker(self, sig: tuple) -> None:
        self._gen_busy = True
        try:
            text = self._generate_line(_now())
            if text and (self._pregen or {}).get("sig") == sig:
                self._pregen = {"sig": sig, "text": text, "at": _now()}
            elif not text:
                self._pregen = {"busy_sig": sig, "sig": sig, "text": "", "at": _now()}
                self._next_try = _now() + 60.0
        finally:
            self._gen_busy = False

    def _take_pregen(self, now: float) -> str:
        p = self._pregen or {}
        if p.get("sig") == self._sig(now) and p.get("text"):
            if now - float(p.get("at") or 0) < 120.0:
                text = str(p["text"])
                self._pregen = {}
                return text
        return ""

    def _generate_line(self, now: float, force: bool = False, seed: str = "") -> str:
        """给模型一小包信息，让它说一句具体的；不随机抽词库。

        `seed` 非空 = 识屏结果的回响：基于刚才看到的内容，说一句短嘀咕，不要复述。
        """
        ctx = self._context(now)
        prof = ctx.get("profile") or "unknown"
        dur = max(0, int((now - float(ctx.get("profile_since") or now)) / 60))
        recent = " / ".join(self.recent_lines[-3:]) or "（还没有）"
        vision = self.last_vision_text or "（最近没识屏）"
        diary = str(getattr(getattr(self.gateway, "diary", None), "last_text", "") or "")[:240]
        info = (
            "时间：%s\n前台：%s｜%s｜profile=%s｜已持续 %d 分钟\n"
            "当前活动：%s\n最近识屏：%s\n昨天日记：%s\n最近她说过：%s\n"
            "最近一次真正说话：%.0f 秒前\n"
            % (time.strftime("%H:%M"), ctx.get("app") or "?", ctx.get("title") or "?",
               prof, dur, ctx.get("kind") or "idle", vision, diary or "（还没有）", recent,
               max(0.0, now - self.last_any))
        )
        if seed:
            info = ("刚才这条识屏：%s\n（只基于它，换一句更短、更主观的嘀咕，"
                    "不要复述识屏原句，不要解释）\n" % seed) + info
        body = {
            "model": self.cfg.get("model") or "deepseek-flash",
            "stream": False,
            "max_tokens": 160,
            "temperature": 0.8,
            "messages": [
                {"role": "system",
                 "content": "你是桌宠「泡泡」，一只有点懒、嘴硬心软的鲸鱼娘。"
                            "现在根据下面这包信息，说她此刻会嘀咕的一句话："
                            "20~45 个汉字（至少 20 个），具体、口语、像人；只能使用信息里的事实，"
                            "不许编造看不到的东西；不要重复「最近她说过」的那几句；"
                            "不要解释、不要问问题、不要报流水账。"
                            "如果确实没有值得说的，只输出 <skip>。"},
                {"role": "user", "content": info},
            ],
        }
        try:
            data = self.gateway.post_once(body)
            text = ((data.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
            text = str(text).strip().strip("「」\"'。 ")
            if not text or text.startswith("<skip>"):
                return ""
            if len(text) > 80:
                text = text[:80]
            log.info("存在感生成：%s（%s）", text, prof)
            return text
        except Exception as exc:  # noqa: BLE001
            log.info("存在感生成失败：%s", str(exc)[:80])
            return ""

    def _say(self, text: str, now: float) -> None:
        log.info("存在感：%s（距上次 %.0fs）", text, now - self.last_any)
        try:
            self.gateway.speech.say(text, tag="presence",
                                    bubble_ms=max(5000, min(12000, 2500 + len(text) * 160)))
        except Exception as exc:  # noqa: BLE001
            log.info("存在感那句没说出来：%s", exc)
        self.last_any = now
        self.recent_lines.append(text)
        self.recent_lines = self.recent_lines[-6:]

    def _mode_off(self) -> bool:
        try:
            return str(self.gateway.mode.get() or "").lower() == "off"
        except Exception:
            return False

    def _sync_spoken(self, now: float) -> None:
        """把网关里任何一条“正在说/刚说完”同步成 last_any。"""
        sp = getattr(self.gateway, "speech", None)
        if sp is None:
            return
        feed = float(getattr(sp, "last_feed_at", 0.0) or 0.0)
        said = float(getattr(sp, "last_at", 0.0) or 0.0)
        newest = max(feed, said)
        if newest > self._last_seen_feed:
            self._last_seen_feed = newest
            self.last_any = max(self.last_any, newest)

    def _busy_speaking(self) -> bool:
        sp = getattr(self.gateway, "speech", None)
        if sp is not None and bool(getattr(sp, "busy", lambda: False)()):
            return True
        if bool(getattr(self.gateway, "turn_active", False)):
            return True
        voice = getattr(self.gateway, "voice", None)
        try:
            if voice is not None and voice.mode == "call" and voice.is_speaking():
                return True
        except Exception:
            pass
        return False

    # ------------------------------------------------------------ 身体动作
    def _scan_actions(self) -> list[str]:
        """把素材里所有 random 动作名字扫出来，低频轮换用（不浪费那 90 多段）。"""
        root = os.path.join(
            os.environ.get("APPDATA", ""), "dsh-pet-standalone-webm-chat",
            "characters", "shenshen", "2.0.0-base-640x360", "anim", "random")
        try:
            return sorted(d for d in os.listdir(root)
                          if os.path.isdir(os.path.join(root, d)))
        except OSError:
            return []
    def _sync_talk(self, now: float) -> None:
        sp = getattr(self.gateway, "speech", None)
        if sp is None:
            return
        playing = bool(getattr(sp, "_playing", False))
        if playing and not self._talk:
            self._talk = True
            # 2026-12-15 晚：把正在念的这句一起递过去 → 桌宠按说话内容挑动作
            try:
                _txt = str(getattr(sp, "last_text", "") or "")
            except Exception:  # noqa: BLE001
                _txt = ""
            self._send({"talk": True, "text": _txt})
        elif not playing and self._talk:
            self._talk = False
            self._send({"talk": False})

    def _maybe_action(self, now: float) -> None:
        if not self.actions_on or self._talk or self._mode_off():
            return
        if now < self._next_action:
            return
        self._next_action = now + random.uniform(self.action_min, self.action_max)
        if self._busy_speaking() or self._busy_task():
            return
        act = self._pick_action(now)
        if not act:
            return
        action, variant, end = act
        log.info("存在感动作：%s/%s（%d 帧）", action, variant, end)
        self._send({"soft_action": action, "variant": variant,
                    "start": 0, "end": int(end), "loop": False})

    def _busy_task(self) -> bool:
        try:
            tasks = getattr(self.gateway, "tasks", None)
            return bool(tasks and tasks.busy)
        except Exception:
            return False

    def _pick_action(self, now: float):
        ctx = self._context(now)
        hour = ctx["hour"]
        kind = ctx["kind"]
        prof = ctx["profile"]
        if prof in ("vscode", "pycharm", "terminal", "office", "dsh"):
            groups = ["work", "fidget"]
        elif prof in ("jianying", "photoshop", "premiere", "blender"):
            groups = ["fidget", "relax"]
        elif prof in ("bili", "browser"):
            groups = ["relax", "snack"]
        elif prof == "music":
            groups = ["music", "relax"]
        elif kind == "game":
            groups = ["game_watch", "relax"]
        elif kind in ("video", "live"):
            groups = ["relax", "snack"]
        elif kind in ("coding", "dsh"):
            groups = ["work", "fidget"]
        elif 6 <= hour < 10:
            groups = ["morning", "eat"]
        elif 11 <= hour < 14:
            groups = ["eat", "relax"]
        elif 18 <= hour < 21:
            groups = ["eat", "play"]
        elif hour >= 23 or hour < 3:
            groups = ["sleepy", "fidget"]
        else:
            groups = ["play", "relax"]
        # 偶尔来一段表演/大动作（1~2 小时一次），别在工作时变鸽子
        if prof in ("unknown", "self", "idle") and random.random() < 0.06:
            groups = ["perform"]
        # 剩下那些没编进分类的动作：空闲时低频轮换，保证 106 段都用得到
        if prof in ("unknown", "self", "idle") and self.all_actions and random.random() < 0.18:
            known = {v for items in ACTIONS.values() for _a, v, _e in items}
            left = [a for a in self.all_actions if a not in known]
            if left:
                name = random.choice(left)
                return ("random", name, 60)
        pool = []
        for g in groups:
            pool.extend(ACTIONS.get(g, []))
        if not pool:
            return None
        # 最近用过的降权
        weighted = []
        for item in pool:
            key = item[0] + "/" + item[1]
            last = self._used.get(key, 0.0)
            weight = 1.0 if now - last > 1800 else 0.15
            weighted.append((weight, item, key))
        total = sum(w for w, _, _ in weighted)
        r = random.random() * total
        acc = 0.0
        for w, item, key in weighted:
            acc += w
            if acc >= r:
                self._used[key] = now
                return item
        item = weighted[-1][1]
        self._used[weighted[-1][2]] = now
        return item

    # ------------------------------------------------------------ 上下文
    def _profile(self, app: str, title: str, game: str) -> str:
        """前台应用 → 碎碎念/动作的具体身份（避免在剪映里说“这行又红了”）。"""
        a = str(app or "").lower()
        t = str(title or "").lower()
        if game:
            return "game"
        if "泡泡" in t or "paopao" in a:
            return "self"
        if any(x in a for x in ("pycharm", "idea64", "goland", "webstorm")):
            return "pycharm"
        if any(x in a for x in ("code.exe", "code - insiders", "cursor", "devenv", "sublime")):
            return "vscode"
        if any(x in a for x in ("windowsterminal", "powershell", "pwsh", "cmd.exe", "conhost")):
            return "terminal"
        if any(x in a for x in ("spotify", "cloudmusic", "qqmusic", "kugou",
                                "foobar", "aimp", "musicbee")):
            return "music"
        if "jianying" in a:
            return "jianying"
        if "photoshop" in a:
            return "photoshop"
        if "premiere" in a:
            return "premiere"
        if "blender" in a:
            return "blender"
        if any(x in a for x in ("msedge", "chrome", "firefox", "brave", "opera")):
            if any(x in t for x in ("bilibili", "哔哩哔哩", "youtube", "弹幕")):
                return "bili"
            return "browser"
        if "剪映" in t:
            return "jianying"
        if "photoshop" in t:
            return "photoshop"
        if "premiere" in t:
            return "premiere"
        if "blender" in t:
            return "blender"
        if any(x in a for x in ("winword", "excel", "powerpnt", "wps", "notepad")):
            return "office"
        if "explorer.exe" in a:
            return "explorer"
        return "unknown"

    def _context(self, now: float) -> dict:
        if now - self._ctx_at < 3.0 and self._ctx:
            return self._ctx
        self._ctx_at = now
        kind = "idle"
        app = title = game = ""
        try:
            from video_watch import foreground
            app, title = foreground()
        except Exception:
            pass
        try:
            game = self.gateway.current_game() or ""
        except Exception:
            game = ""
        try:
            mode = str(self.gateway.mode.get() or "").lower()
        except Exception:
            mode = ""
        profile = self._profile(app, title, game)
        if profile == "game":
            kind = "game"
        elif mode in ("video", "anime"):
            kind = "video"
        elif mode == "live":
            kind = "live"
        elif mode == "course":
            kind = "video"
        elif profile in ("vscode", "pycharm", "terminal"):
            kind = "coding"
        elif mode in ("coding", "dsh"):
            kind = "coding"
        elif profile in ("jianying", "photoshop", "premiere", "blender"):
            kind = "editing"
        if profile != getattr(self, "_profile_last", ""):
            self._profile_last = profile
            self._profile_since = now
        self._ctx = {"kind": kind, "profile": profile, "app": app, "title": title,
                     "game": game, "hour": time.localtime().tm_hour,
                     "profile_since": getattr(self, "_profile_since", now)}
        return self._ctx

    def _send(self, payload: dict) -> None:
        try:
            self.gateway._write_pet_cmd(payload)
        except Exception as exc:  # noqa: BLE001
            log.warning("存在感指令没写进去（%s）：%r", exc, payload)


# 动作表：都用现有素材；end 是截到第几帧（24fps，48≈2 秒，72≈3 秒）
ACTIONS = {
    "work": [
        ("random", "工作状态-思考冒泡", 60),
        ("random", "工作状态-忙碌点按", 60),
        ("random", "工作状态-原地踱步张望", 72),
        ("random", "工作状态-清点归档", 60),
        ("random", "写代码", 72),
        ("random", "深度思考碎碎念", 60),
    ],
    "fidget": [
        ("random", "碎碎念-发呆碎碎念", 48),
        ("random", "工作状态-原地踱步张望", 48),
        ("random", "超大伸懒腰", 72),
        ("random", "照镜子", 60),
    ],
    "relax": [
        ("random", "撸猫", 72),
        ("random", "摇扇纳凉", 60),
        ("random", "照镜子", 60),
        ("random", "荡秋千", 72),
        ("random", "骑木马", 60),
    ],
    "play": [
        ("random", "三球抛接", 72),
        ("random", "下五子棋", 72),
        ("random", "原地专心玩魔方", 72),
        ("random", "原地敲击桌面互动", 60),
        ("random", "原地蹲下玩玩具汽车", 72),
        ("random", "踢毽子", 60),
    ],
    "eat": [
        ("random", "吃早餐", 72),
        ("random", "吃午餐", 72),
        ("random", "吃晚餐", 72),
        ("random", "吃零食", 60),
        ("random", "吃冰淇淋融化", 72),
        ("random", "吃糖葫芦", 60),
    ],
    "snack": [
        ("random", "吃零食", 60),
        ("random", "吃冰淇淋融化", 72),
        ("random", "吃糖葫芦", 60),
    ],
    "sleepy": [
        ("random", "哈欠连天", 72),
        ("random", "打瞌睡被惊醒", 72),
        ("random", "原地小憩沉眠", 72),
    ],
    "game_watch": [
        ("random", "工作状态-原地踱步张望", 48),
        ("random", "碎碎念-发呆碎碎念", 48),
        ("random", "原地敲击桌面互动", 48),
    ],
    "morning": [
        ("random", "晨间刷牙", 72),
        ("random", "吃早餐", 72),
        ("random", "超大伸懒腰", 60),
    ],
    "perform": [
        ("random", "轻快摇摆舞", 120),
        ("random", "可爱宅舞", 120),
        ("random", "小提琴演奏", 120),
        ("random", "扑克魔术", 120),
        ("random", "吹笛子", 120),
        ("random", "小幅度原地360度旋转展示", 96),
    ],
    "music": [
        ("random", "悠闲哼歌", 96),
        ("random", "吹笛子", 96),
        ("random", "小提琴演奏", 120),
        ("random", "轻快摇摆舞", 72),
        ("random", "摇扇纳凉", 72),
    ],
}
