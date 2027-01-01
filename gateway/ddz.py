# -*- coding: utf-8 -*-
"""斗地主：牌型判定 + 比较 + 简化叫地主 + 拆牌型 AI（2026-12-01）。

给 `webgame_host.py` 用（纯 Python，可单测）。牌用整数：3..15 = 3..A/2，
16 = 小王，17 = 大王。花色不参与比较，只用来显示。
"""
from __future__ import annotations

import json
import os
import random
import time

NAMES = {3: "3", 4: "4", 5: "5", 6: "6", 7: "7", 8: "8", 9: "9", 10: "10",
         11: "J", 12: "Q", 13: "K", 14: "A", 15: "2", 16: "小王", 17: "大王"}
SUITS = ["♠", "♥", "♣", "♦"]

SCORES_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ddz_scores.json")


def load_scores() -> list[int]:
    """读持久积分（重开窗口也不清零）。"""
    try:
        with open(SCORES_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        arr = data.get("scores") if isinstance(data, dict) else data
        scores = [max(0, int(x)) for x in (arr or [])[:3]]
        while len(scores) < 3:
            scores.append(0)
        return scores
    except (OSError, ValueError, TypeError):
        return [0, 0, 0]


def save_scores(scores: list[int]) -> None:
    try:
        tmp = SCORES_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"scores": [max(0, int(x)) for x in scores[:3]],
                       "updated": time.strftime("%Y-%m-%dT%H:%M:%S")},
                      f, ensure_ascii=False, indent=1)
        os.replace(tmp, SCORES_PATH)
    except (OSError, ValueError, TypeError):
        pass


def new_deck() -> list[int]:
    deck = []
    for r in range(3, 16):
        deck.extend([r] * 4)
    deck.extend([16, 17])
    random.shuffle(deck)
    return deck


def counts(cards: list[int]) -> dict[int, int]:
    c: dict[int, int] = {}
    for x in cards:
        c[x] = c.get(x, 0) + 1
    return c


def classify(cards: list[int]):
    """返回 (type, rank, length)；认不出回 None。

    type: single/pair/trio/trio1/trio2/straight/pairseq/plane/plane1/plane2/
          four2/four2pair/bomb/rocket
    """
    n = len(cards)
    if n == 0:
        return None
    c = counts(cards)
    ranks = sorted(c)
    vals = sorted(c.values())
    if n == 2 and set(cards) == {16, 17}:
        return ("rocket", 100, 2)
    if n == 1:
        return ("single", cards[0], 1)
    if n == 2 and vals == [2]:
        return ("pair", ranks[0], 2)
    if n == 3 and vals == [3]:
        return ("trio", ranks[0], 3)
    if n == 4 and vals == [4]:
        return ("bomb", ranks[0], 4)
    if n == 4 and vals == [1, 3]:
        return ("trio1", [k for k in c if c[k] == 3][0], 4)
    if n == 5 and vals == [2, 3]:
        return ("trio2", [k for k in c if c[k] == 3][0], 5)
    if n == 6 and vals == [1, 1, 4]:
        return ("four2", [k for k in c if c[k] == 4][0], 6)
    if n == 8 and sorted(vals) == [2, 2, 4]:
        return ("four2pair", [k for k in c if c[k] == 4][0], 8)
    # 顺子（>=5，3..A，不含 2/王）
    if n >= 5 and all(v == 1 for v in c.values()) and max(c) <= 14 and ranks == list(range(ranks[0], ranks[0] + n)):
        return ("straight", ranks[0], n)
    # 连对（>=3 对，3..A）
    if n >= 6 and n % 2 == 0 and all(v == 2 for v in c.values()) and max(c) <= 14:
        rs = sorted(c)
        if rs == list(range(rs[0], rs[0] + len(rs))):
            return ("pairseq", rs[0], n)
    # 飞机 / 飞机带单 / 飞机带对
    trios = sorted(k for k in c if c[k] == 3)
    if len(trios) >= 2:
        run = _longest_run(trios)
        if run and len(run) == len(trios):
            k = len(trios)
            if n == 3 * k:
                return ("plane", run[0], n)
            if n == 4 * k:
                # 带单：剩余牌恰好 k 张、且没有四张同点
                rest = [x for x in cards if x not in run]
                if len(rest) == k and max(counts(rest).values() or [0]) <= 2:
                    return ("plane1", run[0], n)
            if n == 5 * k:
                rest = [x for x in cards if x not in run]
                if len(rest) == 2 * k and all(v == 2 for v in counts(rest).values()):
                    return ("plane2", run[0], n)
    return None


def _longest_run(rs: list[int]) -> list[int] | None:
    rs = sorted(rs)
    best = []
    cur = [rs[0]]
    for x in rs[1:]:
        if x == cur[-1] + 1:
            cur.append(x)
        else:
            if len(cur) > len(best):
                best = cur
            cur = [x]
    if len(cur) > len(best):
        best = cur
    return best if len(best) >= 2 else None


def beats(a, b) -> bool:
    """a 能不能压 b。"""
    if not a or not b:
        return False
    ta, ra, la = a
    tb, rb, lb = b
    if ta == "rocket":
        return True
    if tb == "rocket":
        return False
    if ta == "bomb" and tb != "bomb":
        return True
    if tb == "bomb" and ta != "bomb":
        return False
    if ta != tb or la != lb:
        return False
    return ra > rb


CN_NUM = {3: "三", 4: "四", 5: "五", 6: "六", 7: "七", 8: "八", 9: "九", 10: "十",
          11: "勾", 12: "圈", 13: "K", 14: "尖", 15: "二", 16: "小王", 17: "大王"}


def combo_name(cards: list[int]) -> str:
    """给音效/朗读用的牌型名：对三、顺子、炸弹、王炸…"""
    pat = classify(cards)
    if not pat:
        return "出牌"
    t, r, n = pat
    if t == "single":
        return CN_NUM.get(r, str(r))
    if t == "pair":
        return "对" + CN_NUM.get(r, "")
    if t == "trio":
        return "三个" + CN_NUM.get(r, "")
    if t == "trio1":
        return "三带一"
    if t == "trio2":
        return "三带二"
    if t == "straight":
        return "顺子"
    if t == "pairseq":
        return "连对"
    if t == "plane":
        return "飞机"
    if t in ("plane1", "plane2"):
        return "飞机带牌"
    if t == "four2":
        return "四带二"
    if t == "four2pair":
        return "四带两对"
    if t == "bomb":
        return "炸弹"
    if t == "rocket":
        return "王炸"
    return "出牌"


def combo_key(cards: list[int]) -> str:
    """返回裁判音的文件名（webgames/sounds/<key>.wav）。"""
    pat = classify(cards)
    if not pat:
        return ""
    t, r, n = pat
    if t == "single":
        return "num_%d" % r
    if t == "pair":
        return "pair_%d" % r
    if t == "trio":
        return "trio_%d" % r
    m = {"trio1": "trio1", "trio2": "trio2", "straight": "straight", "pairseq": "pairseq",
         "plane": "plane", "plane1": "plane1", "plane2": "plane1", "four2": "four2",
         "four2pair": "four2pair", "bomb": "bomb", "rocket": "rocket"}
    return m.get(t, "")


def gen_plays(hand: list[int], last=None) -> list[list[int]]:
    """暴力生成能压 last 的候选出牌（或先手时的候选）。

    只生成「常用牌型」，够 AI 用了；不追求全枚举。
    """
    c = counts(hand)
    ranks = sorted(c)
    out: list[list[int]] = []
    if last is None:
        # 先手：单、对、三、三带一、顺子、连对、炸弹、王炸都可当候选
        for r in ranks:
            out.append([r] * c[r] if c[r] <= 4 else [r] * 4)
        # 顺子
        for start in range(3, 11):
            seq = list(range(start, start + 5))
            if all(x in c for x in seq):
                out.append(seq)
        return out
    t, rank, ln = last
    # 同型压
    if t == "single":
        out.extend([[r] for r in ranks if r > rank])
    elif t == "pair":
        out.extend([[r, r] for r in ranks if r > rank and c[r] >= 2])
    elif t == "trio":
        out.extend([[r] * 3 for r in ranks if r > rank and c[r] >= 3])
    elif t == "trio1":
        for r in ranks:
            if c[r] >= 3 and r > rank:
                kick = [x for x in ranks if x != r][:1]
                if kick:
                    out.append([r] * 3 + kick)
    elif t == "trio2":
        for r in ranks:
            if c[r] >= 3 and r > rank:
                for k in ranks:
                    if k != r and c[k] >= 2:
                        out.append([r] * 3 + [k, k])
                        break
    elif t == "straight":
        for start in range(3, 15 - ln + 1):
            if start <= rank:
                continue
            seq = list(range(start, start + ln))
            if all(x in c for x in seq) and max(seq) <= 14:
                out.append(seq)
    elif t == "pairseq":
        need = ln // 2
        for start in range(3, 15 - need + 1):
            if start <= rank:
                continue
            seq = list(range(start, start + need))
            if all(c.get(x, 0) >= 2 for x in seq) and max(seq) <= 14:
                bad = []
                for x in seq:
                    bad.extend([x, x])
                out.append(bad)
    elif t == "bomb":
        out.extend([[r] * 4 for r in ranks if c[r] == 4 and r > rank])
    # 炸弹 / 王炸 压任何非炸
    if t not in ("bomb", "rocket"):
        out.extend([[r] * 4 for r in ranks if c[r] == 4])
        if 16 in c and 17 in c:
            out.append([16, 17])
    elif t == "bomb":
        if 16 in c and 17 in c:
            out.append([16, 17])
    return out


class Doudizhu:
    """三家：0 = 老大（你），1 = 泡泡（她），2 = 老张。"""

    SEATS = ["你", "泡泡", "路人"]

    def __init__(self):
        self.hands: list[list[int]] = [[], [], []]
        self.bottom: list[int] = []
        self.landlord = -1
        self.turn = 0
        self.last_play = None      # (seat, [cards])
        self.last_type = None
        self.passes = 0
        self.done = False
        self.result = ""           # "landlord" / "farmers"
        self.phase = "bid"         # bid / play / over
        self.bid_asked = -1
        self.her_right = True              # 泡泡在右？(决定出牌方向的逆时针)
        self.bid_seq: list[int] = []       # 当前阶段依次问谁
        self.bid_pos = 0
        self.bid_caller = -1               # 现在叫/抢到的人是哪个座位
        self.bid_first = -1                # 第一个叫地主的人（被抢后有反抢权）
        self.bid_phase = "call"            # call（叫地主）/ grab（抢地主）/ regrab（反抢）
        self.bid_grabs = 0                 # 这一轮有几个人抢过
        self.hint = ""
        self.log: list[str] = []
        # 积分：每个人从 0 开始；一把底分 1，炸弹/王炸让本场倍率翻倍。
        # 地主赢：地主 +2×倍率，两个农民各 -1×倍率；农民赢反过来。
        # 负分不会低于 0。积分写在 ddz_scores.json 里，重开游戏也不会清零。
        self.base_score = 1
        self.scores: list[int] = load_scores()
        self.multiplier = 1
        self.bombs = 0
        self.settled_scores = False

    # ---------------- 发牌 / 叫地主 ----------------
    def start(self) -> None:
        deck = new_deck()
        self.hands = [sorted(deck[0:17]), sorted(deck[17:34]), sorted(deck[34:51])]
        self.bottom = sorted(deck[51:54])
        self.landlord = -1
        self.turn = random.randint(0, 2)
        self.last_play = None
        self.last_type = None
        self.passes = 0
        self.done = False
        self.result = ""
        self.phase = "bid"
        # 新的一把：倍率回到 1；积分从 ddz_scores.json 来，跨局、跨窗口都保留。
        self.multiplier = 1
        self.bombs = 0
        self.settled_scores = False
        # 2026-12-03 老大：按正常斗地主来——
        # 先随机一个人「叫地主」，叫了之后另外两个人依次「抢」；
        # 只要有人抢，最初叫的人还有一次「反抢」；最后停在谁身上谁当地主。
        # 三家都不叫就重发。
        first = random.randint(0, 2)
        self.turn = first
        self.bid_seq = [first, (first + 1) % 3, (first + 2) % 3]
        self.bid_pos = 0
        self.bid_caller = -1
        self.bid_first = -1
        self.bid_phase = "call"
        self.bid_grabs = 0
        self.bid_asked = self.bid_seq[0]
        self.hint = "叫地主：%s 先叫" % self.SEATS[self.bid_asked]
        self.log = ["发牌完成，底牌 3 张"]

    def bid(self, seat: int, call: bool) -> str:
        """叫/抢/反抢。返回 ok / landlord / redeal / ignore。"""
        if self.phase != "bid" or seat != self.bid_asked:
            return "ignore"
        call = bool(call)
        name = self.SEATS[seat]

        if self.bid_phase == "call":
            if call:
                self.bid_caller = seat
                self.bid_first = seat
                self.bid_phase = "grab"
                self.bid_seq = [(seat + 1) % 3, (seat + 2) % 3]
                self.bid_pos = 0
                self.bid_asked = self.bid_seq[0]
                self.log.append("%s 叫地主" % name)
                self.hint = "抢地主：%s（%s 叫了）" % (
                    self.SEATS[self.bid_asked], name)
            else:
                self.log.append("%s 不叫" % name)
                self.bid_pos += 1
                if self.bid_pos >= len(self.bid_seq):
                    self.start()
                    self.log.append("三家都不叫，重发")
                    return "redeal"
                self.bid_asked = self.bid_seq[self.bid_pos]
                self.hint = "叫地主：%s" % self.SEATS[self.bid_asked]
            return "ok"

        if self.bid_phase == "grab":
            if call:
                self.bid_caller = seat
                self.bid_grabs += 1
                self.log.append("%s 抢地主" % name)
            else:
                self.log.append("%s 不抢" % name)
            self.bid_pos += 1
            if self.bid_pos < len(self.bid_seq):
                self.bid_asked = self.bid_seq[self.bid_pos]
                self.hint = "抢地主：%s（%s 叫了）" % (
                    self.SEATS[self.bid_asked], self.SEATS[self.bid_caller])
                return "ok"
            if self.bid_grabs == 0:
                self._be_landlord(self.bid_caller)
                return "landlord"
            self.bid_phase = "regrab"
            self.bid_asked = self.bid_first
            self.hint = "反抢：%s（被抢了，反不反抢）" % self.SEATS[self.bid_first]
            return "ok"

        # regrab
        if call:
            self.bid_caller = self.bid_first
            self.log.append("%s 反抢" % name)
        else:
            self.log.append("%s 不反抢" % name)
        self._be_landlord(self.bid_caller)
        return "landlord"

    def _be_landlord(self, seat: int) -> None:
        self.landlord = seat
        self.hands[seat].extend(self.bottom)
        self.hands[seat].sort()
        self.phase = "play"
        self.turn = seat
        self.bid_asked = -1
        self.hint = "%s 当地主" % self.SEATS[seat]
        self.log.append("%s 当地主" % self.SEATS[seat])

    # ---------------- 出牌 ----------------
    def play(self, seat: int, cards: list[int]) -> bool:
        if self.phase != "play" or self.turn != seat or self.done:
            return False
        cards = sorted(cards)
        hand = list(self.hands[seat])
        for x in cards:
            if x not in hand:
                return False
            hand.remove(x)
        pat = classify(cards)
        if not pat:
            return False
        if self.last_play and self.last_play[0] != seat:
            if not beats(pat, self.last_type):
                return False
        self.hands[seat] = hand
        self.last_play = (seat, cards)
        self.last_type = pat
        self.passes = 0
        self.log.append("%s 出 %s" % (self.SEATS[seat], self.cards_text(cards)))
        if pat[0] in ("bomb", "rocket"):
            self.bombs += 1
            self.multiplier *= 2
            self.log.append("%s！本场倍率 ×%d" % (
                "王炸" if pat[0] == "rocket" else "炸弹", self.multiplier))
        self._advance(seat)
        return True

    def pass_turn(self, seat: int) -> bool:
        if self.phase != "play" or self.turn != seat or self.done:
            return False
        if not self.last_play or self.last_play[0] == seat:
            return False            # 必须领出，不能不要
        self.passes += 1
        self.log.append("%s 不要" % self.SEATS[seat])
        if self.passes >= 2:
            lead = self.last_play[0]
            self.turn = lead
            self.last_play = None
            self.last_type = None
            self.passes = 0
            self.hint = "%s 领出" % self.SEATS[lead]
        else:
            self.turn = self.next_seat(seat)
        return True

    def next_seat(self, seat: int) -> int:
        """逆时针：从「我」出发先到右边的人，再到左边的人。

        泡泡在右 → 0→1(泡泡)→2(路人)→0；泡泡在左 → 0→2(路人)→1(泡泡)→0。
        """
        right = 1 if self.her_right else 2
        left = 2 if self.her_right else 1
        if seat == 0:
            return right
        if seat == right:
            return left
        return 0

    def _advance(self, seat: int) -> None:
        if not self.hands[seat]:
            self.done = True
            side = "landlord" if seat == self.landlord else "farmers"
            self.result = side
            self.phase = "over"
            self.hint = ("地主赢" if side == "landlord" else "农民赢")
            self._settle_scores()
            return
        self.turn = self.next_seat(seat)
        if self.turn == self.last_play[0]:
            # 转回自己：领出
            self.last_play = None
            self.last_type = None
            self.passes = 0

    def _settle_scores(self) -> None:
        """按本场倍率结算；负分最低到 0。"""
        if self.settled_scores or self.landlord < 0:
            return
        self.settled_scores = True
        m = max(1, int(self.multiplier))
        lord = self.landlord
        if self.result == "landlord":
            self.scores[lord] = max(0, self.scores[lord] + 2 * m)
            for s in range(3):
                if s != lord:
                    self.scores[s] = max(0, self.scores[s] - 1 * m)
            self.log.append("地主赢：地主 +%d，两个农民各 -%d。" % (2 * m, m))
        else:
            self.scores[lord] = max(0, self.scores[lord] - 2 * m)
            for s in range(3):
                if s != lord:
                    self.scores[s] = max(0, self.scores[s] + 1 * m)
            self.log.append("农民赢：地主 -%d，两个农民各 +%d。" % (2 * m, m))
        save_scores(self.scores)

    def cards_text(self, cards: list[int]) -> str:
        return " ".join(NAMES.get(x, "?") for x in cards)

    # ---------------- AI ----------------
    def ai_choose(self, seat: int):
        """返回要出的牌（list）或 None（不要）。

        2026-12-01 加强：
        - 所有候选都先过一遍 `classify`，认不出的直接丢掉（以前某个候选认不出会
          在 `classify(c)[1]` 抛 TypeError，宿主线程一死，她就整局不出牌了）；
        - 能一把走完就走；
        - 队友领出时不压（除非能一把走完）；
        - 对手只剩 1~2 张时，尽量压大的；
        - 领出时先出小的单/对/顺子，把大牌留手里；
        - 不拆炸弹/王炸（除非只剩它）。
        """
        hand = list(self.hands[seat])
        last = None
        if self.last_play and self.last_play[0] != seat:
            last = self.last_type
        cands = [c for c in gen_plays(hand, last) if classify(c)]
        if not cands:
            return None
        # 能一把走完就直接走（队友出牌也压，因为自己走完就赢）
        for c in cands:
            if len(c) == len(hand):
                return c
        # 队友（农民之间）领出 → 不压
        if (self.landlord != seat and last is not None
                and self.last_play and self.landlord != self.last_play[0]):
            return None
        safe = [c for c in cands if classify(c)[0] not in ("bomb", "rocket")]
        pool = safe or cands
        # 对手快走完了：能压就压最大的（炸弹也认）
        danger = False
        if self.landlord == seat:
            danger = any(len(self.hands[s]) <= 2 for s in (0, 1, 2) if s != seat)
        else:
            danger = len(self.hands[self.landlord]) <= 2
        if danger and last is not None:
            pool.sort(key=lambda c: (-classify(c)[1], len(c)))
            return pool[0]
        if last is None:
            # 领出：优先把「长的」甩出去（顺子/连对/飞机/三带），手牌才拆得最少；
            # 没有长的，再走最小的单/对。
            long_types = ("straight", "pairseq", "plane", "plane1", "plane2",
                          "trio1", "trio2", "four2")
            longs = [c for c in pool if classify(c)[0] in long_types]
            if longs:
                longs.sort(key=lambda c: (-len(c), classify(c)[1]))
                return longs[0]
            small = [c for c in pool if classify(c)[0] in ("single", "pair")]
            pool = small or pool
            pool.sort(key=lambda c: (classify(c)[1], -len(c)))
            return pool[0]
        pool.sort(key=lambda c: (classify(c)[1], len(c)))
        return pool[0]

    # ---------------- 状态 ----------------
    def to_state(self, seat: int = 0, thinking: bool = False, hint: str = "") -> dict:
        me = self.hands[seat]
        return {
            "game": "ddz",
            "phase": self.phase,
            "turn": self.turn,
            "seat": seat,
            "landlord": self.landlord,
            "bottom": self.bottom if self.phase != "bid" else [],
            "hands": [len(h) for h in self.hands],
            "mine": me,
            "last": ({"seat": self.last_play[0],
                      "cards": self.last_play[1]} if self.last_play else None),
            "hint": hint or self.hint,
            "thinking": thinking,
            "done": self.done,
            "result": self.result,
            "log": self.log[-6:],
            "bid_asked": self.bid_asked,
            "bid_caller": self.bid_caller,
            "bid_first": self.bid_first,
            "bid_phase": self.bid_phase,
            "bid_grabs": self.bid_grabs,
            "base_score": self.base_score,
            "multiplier": self.multiplier,
            "bombs": self.bombs,
            "scores": list(self.scores),
            "settled_scores": self.settled_scores,
        }
