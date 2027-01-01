# -*- coding: utf-8 -*-
"""你画我猜：老大画一张，泡泡看画猜词；猜不出可以给她提示，或者让她也画一张。

网页版最小闭环：
- 3 回合，词库按类别；
- 老大画完点「画好了」，前端把 canvas 压成 JPEG dataURL 交给宿主；
- 宿主先看图（配了识图模型时），再靠「候选词 + 老大的提示」推理；
- 猜错可以给提示（最多 3 次），也可以点「让她画」进入她画你猜；
- 她画由模型输出简单几何图形（圆/线/矩形/路径），前端逐笔渲染。

2026-12-05 修：
- 老大把答案写在提示里（甚至只说「就是鲸鱼」）→ 直接答对，不再去问模型；
- 提示里点了某个候选词 → 优先答那个词；
- 光靠提示也能猜：把类别 + 候选 + 提示交给文字模型推理，不再只靠识图；
- 她给老大的提示改成「特征线索」，不再报「第一个字是 X」。
"""
from __future__ import annotations

import random
import re

from pictionary_words import WORDS  # 词库单独一个文件，方便往里加词


COLORS = ["#2f2a22", "#c0392b", "#2f6fd0", "#2e8b57", "#e0a020", "#7a4fb3"]

_CLUE = {w: (c1, c2) for w, _cat, c1, c2 in WORDS}
_CAT = {w: cat for w, cat, _c1, _c2 in WORDS}

_BAD = ("不知道", "无法", "看不清", "猜不出", "不确定", "猜不到", "没看出来")


def _clean(s: str) -> str:
    return re.sub(r"[\s“”\"'「」『』。，、！？：；:,.!?()（）]+", "", str(s or "")).strip()


class Pictionary:
    ROUNDS = 3
    MAX_HINTS = 3

    def __init__(self):
        self.round = 0
        self.score = 0            # 她猜中
        self.your_score = 0       # 你猜中她画的
        self.phase = "ready"
        self.word = ""
        self.category = ""
        self.guess = ""
        self.correct = False
        self.done = False
        self.used: list[str] = []
        self.log: list[str] = []
        self.line = ""
        self.hints: list[str] = []
        self.wrong_guesses: list[str] = []
        self.from_hint = False
        self.gen = 0
        self.her_word = ""
        self.her_category = ""
        self.her_len = 0
        self.her_guess = ""
        self.her_correct = False
        self.her_attempts = 0
        self.her_hint = ""
        self.her_hints: list[str] = []
        self.shapes: list[dict] = []

    def start(self) -> None:
        self.round = 1
        self.score = 0
        self.your_score = 0
        self.done = False
        self.used = []
        self.log = []
        self._new_word()

    def _new_word(self) -> None:
        pool = [x for x in WORDS if x[0] not in self.used] or list(WORDS)
        self.word, self.category = pool[random.randrange(len(pool))][:2]
        self.used.append(self.word)
        self.phase = "drawing"
        self.guess = ""
        self.correct = False
        self.line = ""
        self.hints = []
        self.wrong_guesses = []
        self.from_hint = False
        self.gen += 1
        self.her_word = ""
        self.her_category = ""
        self.her_len = 0
        self.her_guess = ""
        self.her_correct = False
        self.her_attempts = 0
        self.her_hint = ""
        self.her_hints = []
        self.shapes = []

    def candidates(self, n: int = 8, exclude: list[str] | None = None) -> list[str]:
        """给她看的候选词；答案一定在里面，已经猜错的先拿掉。"""
        bad = set(exclude or [])
        same = [w for w, c, _1, _2 in WORDS
                if c == self.category and w != self.word and w not in bad]
        random.shuffle(same)
        out = [self.word] + same[:max(0, n - 1)]
        if len(out) < n:
            rest = [x[0] for x in WORDS if x[0] not in out and x[0] not in bad]
            random.shuffle(rest)
            out.extend(rest[:n - len(out)])
        random.shuffle(out)
        return out

    # ---------- 提示 ----------
    def add_hint(self, text: str) -> tuple[bool, str]:
        raw = str(text or "").strip()
        text = _clean(raw)
        if self.phase not in ("result", "guessing") or self.correct:
            return False, "现在不用给提示。"
        if len(self.hints) >= self.MAX_HINTS:
            return False, "三次提示用完了，让她画吧。"
        if not text:
            return False, "提示不能是空的。"
        if text in self.hints:
            return False, "这条提示给过了。"
        self.hints.append(text)
        # 「她正在想上一句」的时候也能接着给提示：旧的那次推理作废
        self.gen += 1
        self.phase = "guessing"
        self.line = "提示收到：%s。我再看看。" % text
        self.log.append("第 %d 题提示 %d：%s" % (self.round, len(self.hints), text))
        return True, self.line

    def hint_answer(self) -> str:
        """提示里已经点名了某个候选词，就答那个（这就是「直接把答案给她」）。"""
        joined = "".join(self.hints)
        if not joined:
            return ""
        # 先看答案本身有没有被说出来；再找候选里出现过的最长那个词
        if self.word and self.word in joined:
            return self.word
        cands = self.candidates(exclude=[])
        hits = [c for c in cands if c and c in joined]
        if hits:
            return max(hits, key=len)
        return ""

    def pick_reply(self, reply: str, cands: list[str]) -> str:
        """把模型的一段话收敛成一个候选词；认不出来就返回空串。"""
        text = _clean(reply)
        if not text:
            return ""
        if any(b in text for b in _BAD):
            return ""
        # 完全相等的优先
        for c in cands:
            if text == _clean(c):
                return c
        # 其次是最长的、出现在回复里的候选词
        hits = [c for c in cands if _clean(c) and _clean(c) in text]
        if hits:
            return max(hits, key=len)
        return ""

    def hint_brief(self) -> str:
        """给模型看的提示串（去掉空项）。"""
        return "；".join(h for h in self.hints if h)

    def submit_guess(self, guess: str, from_hint: bool = False) -> bool:
        self.guess = _clean(guess)
        self.from_hint = bool(from_hint)
        self.gen += 1
        self.correct = bool(self.guess and
                            (self.word in self.guess or self.guess in self.word))
        self.phase = "result"
        if self.correct:
            self.score += 1
            if from_hint:
                self.line = "提示都说到这份上了……那我猜「%s」！" % self.word
            else:
                self.line = "我猜是「%s」！画得还挺像。" % self.guess
            self.log.append("第 %d 题「%s」：她猜「%s」，中了。" % (self.round, self.word, self.guess))
        else:
            if self.guess and self.guess not in self.wrong_guesses:
                self.wrong_guesses.append(self.guess)
            if not self.hints:
                self.line = "我猜是「%s」……不太对？给我点提示呗。" % (
                    self.guess or "最像的那个")
            else:
                self.line = "我猜是「%s」……还不对吗？" % (self.guess or "最像的那个")
            self.log.append("第 %d 题「%s」：她猜「%s」，没中。" % (self.round, self.word, self.guess or "最像的那个"))
        return self.correct

    # ---------- 她画你猜 ----------
    def start_her_draw(self) -> str:
        pool = [x for x in WORDS if x[0] != self.word]
        word, cat, _c1, _c2 = pool[random.randrange(len(pool))]
        self.her_word, self.her_category = word, cat
        self.her_len = len(word)
        self.her_guess = ""
        self.her_correct = False
        self.her_attempts = 0
        self.her_hint = ""
        self.her_hints = []
        self.shapes = []
        self.phase = "her_draw_wait"
        self.line = "换我画一张，你猜。"
        return self.her_word

    def _make_her_hint(self) -> str:
        """给老大的提示：只讲特征，绝不报字。
        第 1 次最轻，第 2 次再具体一点，第 3 次把两条线索合起来。"""
        c1, c2 = _CLUE.get(self.her_word, ("", ""))
        n = self.her_attempts
        if n <= 1:
            body = c1 or ("是%s类的东西" % self.her_category)
            return "给个提示：%s。" % body
        if n == 2:
            body = c2 or ("再多想一点，跟%s有关" % self.her_category)
            return "再提示一句：%s。" % body
        if c1 and c2:
            return "最后提示：%s，而且%s。" % (c1, c2)
        return "最后提示：%s。" % (c1 or c2 or "往%s那边想" % self.her_category)

    def set_shapes(self, shapes: list[dict]) -> None:
        self.shapes = shapes[:18]
        self.phase = "her_art"
        self.line = "画好了，猜猜我画的是什么？"

    def submit_her_guess(self, guess: str) -> bool:
        self.her_guess = _clean(guess)
        self.her_correct = bool(self.her_guess and
                                (self.her_word in self.her_guess or self.her_guess in self.her_word))
        self.her_attempts += 1
        if self.her_correct:
            self.your_score += 1
            self.phase = "her_result"
            self.line = "对，就是「%s」！你居然看出来了。" % self.her_word
            self.log.append("她画「%s」：你猜「%s」，中了。" % (self.her_word, self.her_guess))
            return True
        if self.her_attempts < 3:
            self.her_hint = self._make_her_hint()
            self.her_hints.append(self.her_hint)
            self.phase = "her_art"
            self.line = "不对。%s" % self.her_hint
            self.log.append("她画「%s」：你猜「%s」，没中，给提示。" % (self.her_word, self.her_guess))
            return False
        self.phase = "her_result"
        self.line = "不对，我画的是「%s」。" % self.her_word
        self.log.append("她画「%s」：你猜「%s」，没中。" % (self.her_word, self.her_guess))
        return False

    def next_round(self) -> bool:
        if self.round >= self.ROUNDS:
            self.done = True
            self.phase = "done"
            self.line = "三题完了：她猜中 %d 题，你猜中 %d 题。" % (self.score, self.your_score)
            return False
        self.round += 1
        self._new_word()
        return True

    def state(self) -> dict:
        return {
            "game": "draw",
            "phase": self.phase,
            "round": self.round,
            "rounds": self.ROUNDS,
            "word": self.word,
            "category": self.category,
            "guess": self.guess,
            "correct": self.correct,
            "score": self.score,
            "your_score": self.your_score,
            "hints": list(self.hints),
            "hints_left": max(0, self.MAX_HINTS - len(self.hints)),
            "wrong_guesses": list(self.wrong_guesses),
            "her_guess": self.her_guess,
            "her_correct": self.her_correct,
            "her_category": self.her_category,
            "her_len": self.her_len,
            "her_hint": self.her_hint,
            "her_hints": list(self.her_hints),
            "her_attempts_left": max(0, 3 - self.her_attempts),
            "shapes": list(self.shapes),
            "done": self.done,
            "line": self.line,
            "log": list(self.log[-12:]),
            "hint": (("画：%s（%s）" % (self.word, self.category)) if self.phase == "drawing"
                     else "（她正在看你的画…）" if self.phase == "guessing"
                     else "（她正在画…）" if self.phase == "her_draw_wait"
                     else "猜猜她画的是什么…" if self.phase == "her_art"
                     else self.line),
        }
