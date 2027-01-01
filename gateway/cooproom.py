# -*- coding: utf-8 -*-
"""双人密室（回合制数字锁）。

玩法（2026-12-05 老大要的回合制）：
- 密码 4 位，分 4 回合；每回合只锁一位。
- 每回合你和泡泡各选一个 0~9 的数字，系统根据你们选的数和这一位的答案，
  各给一条提示；提示会随着回合越来越清楚：
  第 1 回合给 4 个连续候选、第 2 回合 3 个、第 3 回合 2 个、第 4 回合直接给答案。
- 看完提示，输入这一位（第 4 回合输入完整 4 位）才能进下一回合。
- 第 4 位输对就开门。
"""
from __future__ import annotations

import random

THEMES = [
    ("老地板", "一股潮味，墙角堆着酒桶和旧箱子。"),
    ("旧图书馆", "书架高到天花板，梯子歪在一边。"),
    ("化学实验室", "烧杯还热着，灯管一闪一闪。"),
    ("游乐园后台", "镜子裂了一道，地上散着彩带。"),
    ("末班火车餐车", "窗外全黑，桌上的杯子还在轻轻晃。"),
    ("雨夜唱片店", "门口的风铃早停了，唱针卡在最后一圈。"),
]

OBJECTS = {
    "老地板": ["酒桶", "木箱", "挂着的煤油灯", "墙上的旧日历"],
    "旧图书馆": ["摊开的书", "梯子第三级", "借阅卡盒", "窗台的盆栽"],
    "化学实验室": ["贴着标签的烧瓶", "黑板", "抽屉里的笔记本", "水槽边"],
    "游乐园后台": ["镜子背面", "化妆台抽屉", "衣架上的玩偶", "地上的彩带"],
    "末班火车餐车": ["菜单夹", "杯子底下", "座位缝里", "车窗玻璃"],
    "雨夜唱片店": ["唱片封套", "柜台下的账本", "挂钟背面", "墙上的海报"],
}

OUR = ["壁灯", "铁门", "通风口", "地上的毯子"]


class CoopRoom:
    ROUNDS = 4

    def __init__(self):
        self.start()

    def start(self) -> None:
        self.theme, self.desc = random.choice(THEMES)
        pool = list(OBJECTS[self.theme])
        random.shuffle(pool)
        self.objs = pool[:4]
        self.her_objs = random.sample(OUR, 4)
        self.secret = [random.randint(0, 9) for _ in range(self.ROUNDS)]
        self.round = 1
        self.unlocked: list[str | None] = [None] * self.ROUNDS
        self.phase = "pick"
        self.player_pick: int | None = None
        self.her_pick: int | None = None
        self.player_hint = ""
        self.her_hint = ""
        self.tries = 0
        self.done = False
        self.win = False
        self.her_line = ""
        self.line = ""
        self.hint = "每回合各选一个数字，看提示，再输入这一位密码。"
        self.log: list[str] = []

    @property
    def answer(self) -> int:
        return int(self.secret[self.round - 1])

    def _span(self) -> int:
        # 1→4 个候选，2→3 个，3→2 个，4→1 个（第 4 回合直接给答案）
        return max(1, 5 - self.round)

    def _range_hint(self, pick: int, who: str = "你") -> str:
        answer = self.answer
        span = self._span()
        lo = max(0, min(10 - span, answer - random.randint(0, span - 1)))
        hi = lo + span - 1
        if span <= 1:
            text = "答案就是 %d。" % answer
        else:
            text = "答案在 %d~%d 之间（%d 个候选）。" % (lo, hi, span)
        if pick < answer:
            text += "%s选的 %d 偏小，答案在右边。" % (who, pick)
        elif pick > answer:
            text += "%s选的 %d 偏大，答案在左边。" % (who, pick)
        else:
            text += "%s选的 %d 正好是答案！" % (who, pick)
        return text

    def _make_pick(self, n: int) -> None:
        answer = self.answer
        self.player_pick = n
        self.her_pick = random.randint(0, 9)
        self.player_hint = self._range_hint(self.player_pick, "你")
        self.her_hint = self._range_hint(self.her_pick, "我")
        self.her_line = "我选 %d。%s" % (self.her_pick, self.her_hint)
        self.phase = "hint"
        self.log.append("第 %d 位 · 你选 %d：%s" % (self.round, n, self.player_hint))
        self.log.append("第 %d 位 · 泡泡选 %d：%s" % (self.round, self.her_pick, self.her_hint))

    def pick(self, n: int) -> tuple[bool, str]:
        if self.done:
            return False, "门已经开了。"
        if not (0 <= int(n) <= 9):
            return False, "只能选 0~9。"
        if self.phase not in ("pick", "hint"):
            return False, "先把这一位密码输完。"
        self._make_pick(int(n))
        return True, "这一位，你觉得是多少？"

    def submit(self, text: str) -> tuple[bool, str]:
        if self.done:
            return False, "门已经开了。"
        if self.phase != "hint":
            return False, "先选一个数字拿提示。"
        digits = "".join(ch for ch in str(text or "") if ch.isdigit())
        self.tries += 1
        if self.round < self.ROUNDS:
            if len(digits) != 1:
                return False, "这一回合只要输入 1 位数字。"
            if int(digits) == self.answer:
                self.unlocked[self.round - 1] = digits
                self.log.append("第 %d 位解开：%s" % (self.round, digits))
                self.round += 1
                self.phase = "pick"
                self.player_pick = None
                self.her_pick = None
                self.player_hint = ""
                self.her_hint = ""
                self.hint = "第 %d 位解开了，继续下一位。" % (self.round - 1)
                return True, self.hint
            self.hint = "不是 %s。再选一个数字，拿新提示。" % digits
            self.phase = "pick"
            self.player_pick = None
            self.her_pick = None
            self.player_hint = ""
            self.her_hint = ""
            return False, self.hint
        # 最后一回合：输入完整 4 位
        if len(digits) != 4:
            return False, "最后要输入完整 4 位密码。"
        if digits == "".join(str(x) for x in self.secret):
            self.unlocked = [str(x) for x in self.secret]
            self.done = True
            self.win = True
            self.phase = "done"
            self.hint = "咔哒——门开了。"
            self.log.append("密码正确：%s" % digits)
            return True, self.hint
        right = sum(1 for i, ch in enumerate(digits) if ch == str(self.secret[i]))
        self.hint = "不对。%d 位对，%d 位不对。" % (right, 4 - right)
        self.phase = "pick"
        self.player_pick = None
        self.her_pick = None
        self.player_hint = ""
        self.her_hint = ""
        return False, self.hint

    # 兼容旧接口：现在不再翻东西，但保留调用不报错
    def look(self, idx: int) -> str:
        return ""

    def her_card(self) -> str:
        return "第 %d 位答案：%d" % (self.round, self.answer)

    def her_numbers(self) -> str:
        return "第 %d 位是 %d" % (self.round, self.answer)

    def try_code(self, code: str) -> tuple[bool, str]:
        return self.submit(code)

    def state(self) -> dict:
        return {
            "game": "coop",
            "theme": self.theme,
            "desc": self.desc,
            "objs": list(self.objs),
            "her_objs": list(self.her_objs),
            "round": self.round,
            "rounds": self.ROUNDS,
            "unlocked": list(self.unlocked),
            "phase": self.phase,
            "player_pick": self.player_pick,
            "her_pick": self.her_pick,
            "player_hint": self.player_hint,
            "her_hint": self.her_hint,
            "tries": self.tries,
            "done": self.done,
            "win": self.win,
            "hint": self.hint,
            "line": self.her_line,
            "log": list(self.log[-14:]),
        }
