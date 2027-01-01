# -*- coding: utf-8 -*-
"""UNO（四人版）：108 张、各 7 张，出同色或同数字/符号，没得出就摸一张，先出完的赢。

四人规则（老大 2026-12-09 要的：你 + 泡泡 + 路人甲 + 路人乙）：
- 顺序按座位走（你 → 泡泡 → 路人甲 → 路人乙 → 你）；
- 反转 = 换方向（四个人时等于跳到你上家）；
- 跳过 = 下一位停一轮；
- +2 / +4 = 下一位摸 2/4 张并停一轮；
- 变色 / 变色+4 由出牌的人指定颜色；
- 你出完一张、或摸一张之后，三个 AI 依次行动，轮到你就停。
"""
from __future__ import annotations

import random

COLORS = ["红", "黄", "蓝", "绿"]
SYMBOLS = ["跳过", "反转", "+2"]
EMOJI = {"红": "🟥", "黄": "🟨", "蓝": "🟦", "绿": "🟩"}
SEATS = ["你", "泡泡", "路人甲", "路人乙"]


def _card_str(card) -> str:
    """卡片 -> 给人看的字符串。card = (颜色 or '黑', 面值)"""
    color, face = card
    if color == "黑":
        return "🎨" + face            # 变色 / 变色+4
    return EMOJI.get(color, color) + face


def _parse_color(text: str) -> str:
    for c in COLORS:
        if c in text:
            return c
    for k, c in (("red", "红"), ("yellow", "黄"), ("blue", "蓝"), ("green", "绿")):
        if k in str(text).lower():
            return c
    return ""


class Uno:
    """四人 UNO。玩家用「点按钮」出牌，逻辑全在本地。"""

    def __init__(self):
        self.kind = "uno"
        self.done = False
        self.last_speak = False
        self.size = 0
        self.board: list[str] = []
        self.mine: list = []              # 你的手牌
        self.opps: list[list] = [[], [], []]   # 泡泡 / 路人甲 / 路人乙
        self.draw_pile: list = []
        self.discard: list = []
        self.color = ""            # 台面当前颜色
        self.top = ("", "")        # 台面顶牌
        self.pending_wild = False  # 等你选颜色
        self.log_text = ""
        self.turn = 0              # 该谁了（0=你）
        self.dir = 1               # 顺时针 1 / 逆时针 -1
        self.winner = -1
        self.forced_index = -1     # 聊天框里让她出某张（-1=没指定，-2=让她摸牌）
        self._passes = 0           # 连续几个人都没得出（四个人都过 = 平局，防死循环）

    # `hers` 还是「泡泡那一手」，老代码/界面引用了它，保个兼容
    @property
    def hers(self) -> list:
        return self.opps[0] if self.opps else []

    @hers.setter
    def hers(self, value) -> None:
        while len(self.opps) < 3:
            self.opps.append([])
        self.opps[0] = value

    # ---------- 存档 ----------
    def to_dict(self) -> dict:
        def _cards(lst):
            return [[c[0], c[1]] for c in lst]

        return {
            "mine": _cards(self.mine),
            "opps": [_cards(h) for h in self.opps],
            "draw_pile": _cards(self.draw_pile), "discard": _cards(self.discard),
            "color": self.color, "top": [self.top[0], self.top[1]],
            "done": bool(self.done), "pending_wild": bool(self.pending_wild),
            "turn": int(self.turn), "dir": int(self.dir), "winner": int(self.winner),
        }

    def load_dict(self, data: dict) -> None:
        d = data or {}

        def _cards(lst):
            out = []
            for c in lst or []:
                try:
                    out.append((str(c[0]), str(c[1])))
                except (IndexError, TypeError):
                    continue
            return out

        self.mine = _cards(d.get("mine"))
        opps = d.get("opps") or []
        self.opps = [_cards(h) for h in opps[:3]]
        while len(self.opps) < 3:
            self.opps.append([])
        self.draw_pile = _cards(d.get("draw_pile"))
        self.discard = _cards(d.get("discard"))
        self.color = str(d.get("color") or "")
        top = d.get("top") or ["", ""]
        self.top = (str(top[0]), str(top[1])) if len(top) >= 2 else ("", "")
        self.done = bool(d.get("done"))
        self.pending_wild = bool(d.get("pending_wild"))
        try:
            self.turn = int(d.get("turn") or 0)
        except (TypeError, ValueError):
            self.turn = 0
        try:
            self.dir = -1 if int(d.get("dir") or 1) < 0 else 1
        except (TypeError, ValueError):
            self.dir = 1
        try:
            self.winner = int(d.get("winner") if d.get("winner") is not None else -1)
        except (TypeError, ValueError):
            self.winner = -1
        self.log_text = ""

    # ---------- 牌堆 ----------
    def _new_deck(self) -> list:
        deck = []
        for c in COLORS:
            deck.append((c, "0"))
            for n in range(1, 10):
                deck.append((c, str(n)))
                deck.append((c, str(n)))
            for s in SYMBOLS:
                deck.append((c, s))
                deck.append((c, s))
        for _ in range(4):
            deck.append(("黑", "变色"))
            deck.append(("黑", "变色+4"))
        random.shuffle(deck)
        return deck

    # ---------- 开局 ----------
    def start(self) -> str:
        self.draw_pile = self._new_deck()
        self.forced_index = -1
        self.mine = [self.draw_pile.pop() for _ in range(7)]
        self.opps = [[self.draw_pile.pop() for _ in range(7)] for _ in range(3)]
        while True:
            card = self.draw_pile.pop()
            if card[1].isdigit():
                self.discard = [card]
                self.top = card
                self.color = card[0]
                break
            self.draw_pile.insert(0, card)
        self.done = False
        self.pending_wild = False
        self.turn = 0
        self.dir = 1
        self.winner = -1
        self._passes = 0
        self.log_text = ""
        return ("UNO 四人局：每人七张，出**同色或同数字**的牌；没得出就摸一张。先出完的赢。"
                "（变色牌可以指定颜色）")

    # ---------- 渲染 ----------
    def hand_of(self, seat: int) -> list:
        if seat == 0:
            return self.mine
        idx = seat - 1
        return self.opps[idx] if 0 <= idx < len(self.opps) else []

    def render(self) -> str:
        others = "　".join("%s %d 张" % (SEATS[i + 1], len(h))
                           for i, h in enumerate(self.opps))
        who = SEATS[self.turn] if 0 <= self.turn < 4 else "?"
        return ("台面：%s（当前颜色 %s）　%s　牌堆 %d 张　轮到%s"
                % (_card_str(self.top), self.color, others,
                   len(self.draw_pile), who))

    def my_hand(self) -> str:
        return "你的牌：" + " ".join(_card_str(c) for c in self.mine)

    # ---------- 能不能出 ----------
    def playable(self) -> list:
        out = []
        for c in self.mine:
            if c[0] == "黑":
                out.append(c)
            elif c[0] == self.color or c[1] == self.top[1]:
                out.append(c)
        return out

    def playable_labels(self) -> list[tuple]:
        opts = []
        for i, c in enumerate(self.mine):
            if c[0] == "黑" or c[0] == self.color or c[1] == self.top[1]:
                opts.append((i, _card_str(c)))
        return opts

    # ---------- 回合推进 ----------
    def _advance(self, step: int = 1) -> None:
        n = 4
        for _ in range(max(1, step)):
            self.turn = (self.turn + self.dir) % n

    def _reshuffle(self) -> bool:
        """牌堆空了：把台面底下的牌洗回来（留顶牌）。"""
        if len(self.discard) <= 1:
            return False
        top = self.discard[-1]
        rest = self.discard[:-1]
        random.shuffle(rest)
        self.draw_pile = rest
        self.discard = [top]
        return True

    def _draw_into(self, seat: int, n: int) -> int:
        got = 0
        for _ in range(n):
            if not self.draw_pile and not self._reshuffle():
                break
            if not self.draw_pile:
                break
            self.hand_of(seat).append(self.draw_pile.pop())
            got += 1
        return got

    def _pick_color(self, seat: int) -> str:
        counts = {}
        for c in self.hand_of(seat):
            if c[0] != "黑":
                counts[c[0]] = counts.get(c[0], 0) + 1
        return max(counts, key=lambda k: counts[k]) if counts else random.choice(COLORS)

    # ---------- 你出牌 ----------
    def play(self, index: int, color: str = "") -> str:
        if self.done:
            return "这局完了。"
        if self.turn != 0:
            return "还没轮到你。"
        if not (0 <= index < len(self.mine)):
            return "没有那张牌。"
        card = self.mine[index]
        if not (card[0] == "黑" or card[0] == self.color or card[1] == self.top[1]):
            return "这张出不了：要同色（%s）或者同面值（%s）。" % (self.color, self.top[1])
        self.mine.pop(index)
        self.discard.append(card)      # 摆到台面上（漏了这句牌就凭空少了）
        self.top = card
        self._passes = 0
        parts = ["你出了 %s。" % _card_str(card)]
        parts += self._settle(0, card, color or self._pick_color(0))
        if self._check_end():
            return "\n".join(parts) + "\n" + self._after_my_win()
        parts.append(self._ai_round())
        if self._check_end():
            return "\n".join(parts) + "\n" + self._after_my_win()
        return "\n".join(parts) + "\n" + self.render()

    def draw_turn(self) -> str:
        """你「摸一张」：摸完这回合就算过（简化，不强制出）。"""
        if self.done:
            return "这局完了。"
        if self.turn != 0:
            return "还没轮到你。"
        got = self._draw_into(0, 1)
        self._passes += 1
        parts = ["你摸了一张。" if not got else
                 "你摸到 %s。" % _card_str(self.mine[-1])]
        self._advance(1)
        parts.append(self._ai_round())
        if self._check_end():
            return "\n".join(parts) + "\n" + self._after_my_win()
        return "\n".join(parts) + "\n" + self.render()

    def _settle(self, seat: int, card, color: str) -> list:
        """出完这张牌之后的结算：改色、+2/+4、跳过、反转、换人。"""
        parts = []
        face = card[1]
        if card[0] == "黑":
            self.color = color
            parts.append("颜色改成 %s。" % self.color)
            if face == "变色+4":
                victim = (self.turn + self.dir) % 4
                self._draw_into(victim, 4)
                parts.append("%s 摸 4 张、停一轮。" % SEATS[victim])
                self._advance(2)
                return parts
            self._advance(1)
            return parts
        self.color = card[0]
        if face == "+2":
            victim = (self.turn + self.dir) % 4
            self._draw_into(victim, 2)
            parts.append("%s 摸 2 张、停一轮。" % SEATS[victim])
            self._advance(2)
        elif face == "跳过":
            victim = (self.turn + self.dir) % 4
            parts.append("%s 停一轮。" % SEATS[victim])
            self._advance(2)
        elif face == "反转":
            self.dir = -self.dir
            parts.append("方向反过来了。")
            self._advance(1)
        else:
            self._advance(1)
        return parts

    # ---------- AI 回合 ----------
    def _ai_round(self) -> str:
        """三个 AI 依次行动，直到轮回你（或者分出胜负）。"""
        lines = []
        guard = 0
        while not self.done and self.turn != 0 and guard < 12:
            guard += 1
            lines.append(self._ai_turn(self.turn))
            if self._check_end():
                break
        return "\n".join(x for x in lines if x)

    def _ai_turn(self, seat: int) -> str:
        hand = self.hand_of(seat)
        name = SEATS[seat]
        # 老大在聊天框里点名让她出哪张（只有泡泡听这个）
        forced, self.forced_index = getattr(self, "forced_index", -1), -1
        card = None
        if seat == 1 and forced == -2:
            self._draw_into(seat, 1)
            self.turn = (self.turn + self.dir) % 4
            return "%s 摸了一张。" % name
        if seat == 1 and 0 <= forced < len(hand):
            c = hand[forced]
            if c[0] == "黑" or c[0] == self.color or c[1] == self.top[1]:
                card = c
        if card is None:
            card = self._ai_pick(seat)
        if card is None:
            if not self.draw_pile and not self._reshuffle():
                self._passes += 1
                self.turn = (self.turn + self.dir) % 4
                return "%s 没得出，牌堆也空了。" % name
            hand.append(self.draw_pile.pop())
            card = self.draw_pile and hand[-1] or None
            picked = card if (card and (card[0] == "黑" or card[0] == self.color
                                        or card[1] == self.top[1])) else None
            if picked is None:
                self._passes += 1
                self.turn = (self.turn + self.dir) % 4
                return "%s 没得出，摸了一张。" % name
            card = picked
        hand.remove(card)
        self.discard.append(card)      # 摆到台面上
        self.top = card
        self._passes = 0
        out = "%s 出 %s。" % (name, _card_str(card))
        out += "".join(self._settle(seat, card, self._pick_color(seat)))
        return out

    def _playable(self, c, color: str = "", top=("", "")) -> bool:
        color = color or self.color
        top = top if top[1] else self.top
        return c[0] == "黑" or c[0] == color or c[1] == top[1]

    def _ai_pick(self, seat: int):
        """AI 选牌：先挑能出的，再优先 +4 / +2 / 同色数字。

        （2026-12-09 修：原来优先挑 +2/+4 时没看颜色，会挑出一张根本出不了的牌。）
        """
        hand = self.hand_of(seat)
        cand = [c for c in hand if self._playable(c)]
        if not cand:
            return None
        for c in cand:
            if c[1] == "变色+4":
                return c
        for c in cand:
            if c[1] == "+2":
                return c
        for c in cand:
            if c[0] == self.color and c[1].isdigit():
                return c
        return cand[0]

    def _her_turn(self, depth: int = 0) -> str:
        """兼容老接口：让 AI 那一轮跑起来（「她先手」用）。"""
        if self.done:
            return "这局完了。"
        if self.turn == 0:
            self._advance(1)
        return self._ai_round()

    def _draw(self, hand: list, n: int) -> None:
        for _ in range(n):
            if not self.draw_pile and not self._reshuffle():
                return
            if not self.draw_pile:
                return
            hand.append(self.draw_pile.pop())

    def _her_pick_color(self) -> str:
        return self._pick_color(1)

    def _check_end(self) -> bool:
        if self.done:
            return True
        if not self.mine:
            self.done, self.winner, self.last_speak = True, 0, True
        else:
            for i, h in enumerate(self.opps):
                if not h:
                    self.done, self.winner, self.last_speak = True, i + 1, True
                    break
        if not self.done and self._passes >= 4:
            # 四个人轮流都出不了、牌也摸不动了：平局，别死循环
            self.done, self.winner = True, -1
        return self.done

    def _after_my_win(self) -> str:
        if self.winner == 0:
            return "你先出完了——这局你赢。想再来一局就说「再来」。"
        if self.winner > 0:
            return "%s 出完了，这局%s赢。想再来就说「再来」。" % (
                SEATS[self.winner], "她" if self.winner == 1 else "路人")
        return "牌都摸完了，没分出胜负，算平局。想再来就说「再来」。"

    # ---------- 文本命令（打字也能玩） ----------
    def move(self, text: str) -> str:
        t = str(text or "").strip()
        if any(w in t for w in ("再来", "重开", "再玩")):
            return self.start() + "\n" + self.render()
        if any(w in t for w in ("摸", "抽", "没得出")):
            return self.draw_turn()
        if any(w in t for w in ("手牌", "我的牌", "我有啥")):
            return self.my_hand()
        color = _parse_color(t)
        for i, c in enumerate(self.mine):
            if _card_str(c) in t or (c[1] in t and (not color or c[0] == color)):
                if not (c[0] == "黑" or c[0] == self.color or c[1] == self.top[1]):
                    return "这张出不了。"
                return self.play(i, color)
        return "认不出这张牌。点按钮吧，或者打「摸一张」「手牌」「再来」。"
