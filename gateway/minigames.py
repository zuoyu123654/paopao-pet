# -*- coding: utf-8 -*-
"""小游戏：猜拳、猜数字、掷骰子/硬币。文本/语音都能玩，状态只保留一局。

不碰桌宠动作/点击，只负责“这一句怎么回”；由网关在进模型之前拦下来。
"""
from __future__ import annotations

import random
import re
import sys
import time

from boardgames import BoardGames

try:
    _MEMORY_DIR = os.environ.get("PAOPAO_MEMORY_DIR") or os.path.abspath(
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "memory"))
    if _MEMORY_DIR not in sys.path:
        sys.path.insert(0, _MEMORY_DIR)
    import hub as LIFE_MEMORY
except Exception:  # noqa: BLE001
    LIFE_MEMORY = None


# 2026-11-26：**语音说数字，ASR 给的是中文**（「五十」不是「50」）。
# 以前猜数字只认 `\d`，按住说「五十」→ handle 返回空 → 小游戏一句话都不回，
# 老大看到的就是「按住说话没反应」。这里补一个中文数字解析（0~999 够猜数字用）。
_CN_DIGITS = {"零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
              "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
_CN_NUM_RE = re.compile(r"[零〇一二两三四五六七八九十百]+")


def _cn_number(text: str) -> int | None:
    """从一句话里抠出中文数字（「我猜是五十」→ 50）；抠不出返回 None。"""
    m = _CN_NUM_RE.search(str(text or ""))
    if not m:
        return None
    total = 0
    num = 0
    for ch in m.group(0):
        if ch in _CN_DIGITS:
            num = _CN_DIGITS[ch]
        elif ch == "十":
            total += (num or 1) * 10
            num = 0
        elif ch == "百":
            total += (num or 1) * 100
            num = 0
        else:            # 千/万 这类不猜（1~100 用不上）
            return None
    return total + num


def _guess_number(text: str, allow_cn: bool = True) -> int | None:
    """抠猜的数字。`allow_cn` 只给小游戏窗口开：

    网关聊天那一路**不认中文数字**——「一起玩吧」「十点见」「一点儿」里全是
    中文数字，认了就会把普通聊天当成猜数（回一句「小了。」），那更糟。
    小游戏窗口里就是明着在猜数，才认中文。
    """
    m = re.search(r"\d{1,3}", str(text or ""))
    if m:
        return int(m.group(0))
    if not allow_cn:
        return None
    return _cn_number(text)


class MiniGames:
    def __init__(self, gateway):
        self.gateway = gateway
        self.kind = ""          # rps / guess / dice
        self.state: dict = {}
        self.updated = 0.0
        self.last_speak = True
        self.board = BoardGames(self)

    def _reset(self) -> None:
        self.kind = ""
        self.state = {}
        self.board.reset()

    def _say(self, text: str) -> str:
        # 由调用方统一发声/记日志；这里只返回文本
        self.updated = time.time()
        return text

    def handle(self, text: str) -> str:
        """聊天/语音里的小游戏（猜拳/猜数字/骰子/井字棋/五子棋）统一入口：
        每次真的处理了一句话，就自动记进经历；以后在这里加新玩法不用另写记录代码。"""
        before = str(self.kind or getattr(self.board, "kind", "") or "")
        out = self._handle_impl(text)
        if out and LIFE_MEMORY is not None:
            try:
                after = str(self.kind or getattr(self.board, "kind", "") or "")
                game = before or after
                names = {"rps": "猜拳", "guess": "猜数字", "dice": "掷骰子",
                         "ttt": "井字棋", "gomoku": "五子棋"}
                name = names.get(game, "")
                if not name:
                    name = "掷骰子/抛硬币" if any(w in str(text) for w in ("骰子", "硬币")) else "小游戏"
                LIFE_MEMORY.record_activity(
                    "minigame", "和老大在聊天里玩%s：老大说「%s」→ %s" % (
                        name, str(text or "")[:80], str(out)[:140]),
                    detail=str(out)[:800], channel="minigame", source="self",
                    importance=0.5, refs={"game": game})
            except Exception:  # noqa: BLE001
                pass
        return out

    def _handle_impl(self, text: str) -> str:
        t = str(text or "").strip()
        low = t.lower()
        if not t:
            return ""
        # 退出
        if any(w in t for w in ("不玩了", "不玩啦", "结束游戏", "退出游戏")):
            if self.kind or self.board.kind:
                self._reset()
                self.last_speak = True
                return "行吧，不玩了。"
            return ""
        # 棋盘类先看（井字棋/五子棋）；棋盘长，默认不念出来
        board_text = self.board.handle(t)
        if board_text:
            self.last_speak = bool(self.board.last_speak)
            return board_text
        if self.board.active:
            return ""
        self.last_speak = True
        # 猜拳
        if any(w in t for w in ("猜拳", "石头剪刀布", "剪刀石头布")):
            self.kind = "rps"
            self.state = {"win": 0, "lose": 0, "draw": 0, "done": False}
            return random.choice([
                "来，石头、剪刀、布——你出哪个？",
                "猜拳是吧？三局两胜，你先出。",
                "行，石头剪刀布，我可不让着你。",
            ])
        if self.kind == "rps":
            if any(w in t for w in ("再来", "再玩", "继续")):
                self.state = {"win": 0, "lose": 0, "draw": 0, "done": False}
                return "再来，三局两胜。你出哪个？"
            choice = ""
            for name, key in (("石头", "rock"), ("剪刀", "scissors"), ("布", "paper")):
                if name in t:
                    choice = key
                    break
            if choice:
                return self._rps(choice)
            if any(w in t for w in ("几比几", "比分", "战绩")):
                s = self.state
                return "现在 %d 胜 %d 负 %d 平。" % (s.get("win", 0), s.get("lose", 0), s.get("draw", 0))
            # 说了话但没听出手势：回一句，别静默（语音转写经常会带别的词）
            # 只在**小游戏窗口**里这么回；网关聊天那一路要留白，不然会把闲聊吞掉
            if self.gateway is None and not self.state.get("done"):
                return "石头、剪刀、布——你出哪个？"
        # 猜数字
        if any(w in t for w in ("猜数字", "猜个数字", "玩猜数")):
            self.kind = "guess"
            self.state = {"n": random.randint(1, 100), "tries": 0}
            return "1 到 100，我藏了一个数，你猜。"
        if self.kind == "guess":
            n = _guess_number(t, allow_cn=(self.gateway is None))
            if n is None:
                # 说了话但没听出数字：小游戏窗口里必须回一句，不能静默（以前什么都不回）；
                # 网关聊天那一路留白，让闲聊继续走模型。
                return ("没听出数字，说 1 到 100 的数就行。"
                        if self.gateway is None else "")
            self.state["tries"] = self.state.get("tries", 0) + 1
            target = int(self.state["n"])
            if n == target:
                tries = self.state["tries"]
                self._reset()
                return "对，就是 %d！你猜了 %d 次。" % (target, tries)
            if self.state["tries"] >= 8:
                self._reset()
                return "八次了，是 %d。再来一局？" % target
            return "大了。" if n > target else "小了。"
        # 骰子/硬币
        if any(w in t for w in ("掷骰子", "扔骰子", "摇骰子")):
            return "掷了个 %d 点。" % random.randint(1, 6)
        if any(w in t for w in ("抛硬币", "扔硬币", "正反面")):
            return "正面。" if random.random() < 0.5 else "反面。"
        return ""

    def _rps(self, user: str) -> str:
        beats = {"rock": "scissors", "scissors": "paper", "paper": "rock"}
        names = {"rock": "石头", "scissors": "剪刀", "paper": "布"}
        cpu = random.choice(list(beats))
        s = self.state
        if s.get("done"):
            return "这局已经完了。想继续就说「再来」。"
        if user == cpu:
            s["draw"] = s.get("draw", 0) + 1
            return random.choice([
                "都是%s，平局，再来。" % names[cpu],
                "巧了，我也%s。这局不算。" % names[cpu],
                "啧，撞上了，%s对%s。" % (names[cpu], names[user]),
            ])
        if beats[user] == cpu:
            # 老大赢这一局
            s["lose"] = s.get("lose", 0) + 1
            if s["lose"] >= 2 and s["win"] < 2:
                s["done"] = True
                return random.choice([
                    "我出%s，你出%s——三局两胜，你赢了。" % (names[cpu], names[user]),
                    "行吧，%s克%s，2 比 %d，你厉害。" % (names[user], names[cpu], s["win"]),
                ])
            return random.choice([
                "我出%s，你出%s，这局你赢。现在 %d 比 %d。" % (names[cpu], names[user], s["win"], s["lose"]),
                "啧，被你%s吃住了，%d 比 %d。" % (names[user], s["win"], s["lose"]),
                "这局算你的（%s对%s），%d 比 %d。" % (names[cpu], names[user], s["win"], s["lose"]),
            ])
        # 她赢这一局
        s["win"] = s.get("win", 0) + 1
        if s["win"] >= 2 and s["lose"] < 2:
            s["done"] = True
            return random.choice([
                "我出%s，你出%s——三局两胜，我赢啦。" % (names[cpu], names[user]),
                "%s吃%s，2 比 %d，本鲸鱼娘拿下。" % (names[cpu], names[user], s["lose"]),
            ])
        return random.choice([
            "我出%s，你出%s，这局我的。现在 %d 比 %d。" % (names[cpu], names[user], s["win"], s["lose"]),
            "哈，%s吃%s，%d 比 %d。" % (names[cpu], names[user], s["win"], s["lose"]),
            "这局我拿下了（%s对%s），%d 比 %d。" % (names[cpu], names[user], s["win"], s["lose"]),
        ])
