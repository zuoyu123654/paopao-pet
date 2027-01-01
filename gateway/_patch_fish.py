# -*- coding: utf-8 -*-
"""钓鱼（Go Fish）：你要牌、她给牌或让你去抽，凑满四张算一本，最后比本数。
2026-11-29 老大要的（同时把翻牌配对从菜单里拿掉）。
"""
from __future__ import annotations

import io
import os

# ---------------- 1) boardgames：GoFish 规则 ----------------
B = os.path.join(os.path.dirname(os.path.abspath(__file__)), "boardgames.py")
b = io.open(B, encoding="utf-8").read()

GF = '''

class GoFish:
    """两人钓鱼：一副 52 张（A-K 各 4），各 5 张，剩下的当牌堆。

    - 你：报一个点数（「3」「你有没有 A」都认）→ 她手里有就全给你，没有你就「钓」一张；
    - 她：自动挑一张她手里多的点数问你 → 你有就交出来（也可以连着问同一张）；
    - 谁凑满四张算一本；牌堆和手牌都空了就比本数。
    2026-11-29 老大要的。
    """

    RANKS = ["A", "2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K"]
    CN = {"A": "A", "J": "J", "Q": "Q", "K": "K",
          "尖": "A", "钩": "J", "圈": "Q", "凯": "K", "老K": "K"}

    def __init__(self):
        self.kind = "fish"
        self.done = False
        self.last_speak = False
        self.size = 0
        self.board: list[str] = []
        self.mine: list[str] = []
        self.hers: list[str] = []
        self.pool: list[str] = []
        self.my_books: int = 0
        self.her_books: int = 0
        self.msg = ""

    # ---------- 开局 ----------
    def start(self) -> str:
        deck = [r for r in self.RANKS for _ in range(4)]
        random.shuffle(deck)
        self.mine, deck = sorted(deck[:5]), deck[5:]
        self.hers, deck = sorted(deck[:5]), deck[5:]
        self.pool = deck
        self.my_books = self.her_books = 0
        self.done = False
        self._take_books(silent=True)
        self.msg = ("钓鱼：一人五张，你报个点数问我要（「3」「你有没有A」都行），"
                    "我这儿没有你就去牌堆钓一张。凑满四张算一本。")
        return self.msg + "\\n" + self._render()

    # ---------- 文本 ----------
    def _render(self) -> str:
        return ("我的手牌：%s\\n牌堆：%d 张　我 %d 本 / 你 %d 本"
                % (" ".join(self.hers) or "（空）", len(self.pool),
                   self.her_books, self.my_books))

    def show_mine(self) -> str:
        return "你的手牌：%s" % (" ".join(self.mine) or "（空）")

    # ---------- 解析点数 ----------
    def parse_rank(self, text: str) -> str:
        t = str(text or "").strip().upper()
        if not t:
            return ""
        for r in sorted(self.RANKS, key=len, reverse=True):
            if t == r or ("有没有" in text and r in t) or (r in t and len(t) <= 4):
                return r
        for cn, r in self.CN.items():
            if cn in text:
                return r
        return ""

    # ---------- 收书 ----------
    def _take_books(self, silent: bool = False) -> str:
        out = []
        for who, hand, attr in (("你", self.mine, "my_books"), ("我", self.hers, "her_books")):
            for r in self.RANKS:
                if hand.count(r) == 4:
                    for _ in range(4):
                        hand.remove(r)
                    setattr(self, attr, getattr(self, attr) + 1)
                    out.append("%s凑齐了四张 %s，一本！" % (who, r))
        return "" if silent else "\\n".join(out)

    # ---------- 你的回合 ----------
    def move(self, text: str) -> str:
        if self.done:
            return "这局完了。想再来一局说「再来」。"
        if any(w in str(text) for w in ("再来", "重开", "再玩")):
            return self.start()
        if any(w in str(text) for w in ("手牌", "我有啥", "我的牌")):
            return self.show_mine() + "\\n" + self._render()
        rank = self.parse_rank(text)
        if not rank:
            return "报个点数（A、2~10、J、Q、K），或者问「你有没有3」。"
        if rank in self.mine:
            return "你自己手里就有 %s 呀，问点别的。" % rank
        got = [r for r in self.hers if r == rank]
        parts = []
        if got:
            for _ in got:
                self.hers.remove(rank)
            self.mine.extend(got)
            self.mine.sort()
            parts.append("有有有，%d 张 %s 都给你。" % (len(got), rank))
        else:
            parts.append("没有 %s…钓一张吧。" % rank)
            if self.pool:
                card = self.pool.pop()
                self.mine.append(card)
                self.mine.sort()
                parts.append("你钓到一张 %s。" % card)
                if card == rank:
                    parts.append("嘿，还真钓着了，接着问。")
        book = self._take_books()
        if book:
            parts.append(book)
        if self._check_end():
            return "\\n".join(parts) + "\\n" + self._final()
        # 轮到她
        parts.append(self._her_turn())
        if self._check_end():
            return "\\n".join(parts) + "\\n" + self._final()
        return "\\n".join(parts) + "\\n" + self._render()

    # ---------- 她的回合 ----------
    def _her_turn(self) -> str:
        if not self.hers:
            self._draw_for_her()
        if not self.hers:
            return "我手上没牌了。"
        counts = {}
        for r in self.hers:
            counts[r] = counts.get(r, 0) + 1
        rank = max(counts, key=lambda k: counts[k])
        mine_hit = [r for r in self.mine if r == rank]
        if mine_hit:
            for _ in mine_hit:
                self.mine.remove(rank)
            self.hers.extend(mine_hit)
            self.hers.sort()
            self._take_books()
            return "我问你要 %s —— 你有 %d 张，交出来。" % (rank, len(mine_hit))
        if self.pool:
            card = self.pool.pop()
            self.hers.append(card)
            self.hers.sort()
            self._take_books()
            return "我问你要 %s，你没有？那我去钓一张…钓到 %s。" % (rank, card)
        return "我问你要 %s，你没有，牌堆也空了。" % rank

    def _draw_for_her(self) -> None:
        if self.pool:
            self.hers.append(self.pool.pop())
            self.hers.sort()
            self._take_books()

    def _check_end(self) -> bool:
        if (not self.pool) and (not self.mine) and (not self.hers):
            self.done = True
            self.last_speak = True
        return self.done

    def _final(self) -> str:
        if self.my_books > self.her_books:
            head = "你赢了：%d 本 对 %d 本。" % (self.my_books, self.her_books)
        elif self.my_books < self.her_books:
            head = "我赢了：%d 本 对 %d 本，哼。" % (self.her_books, self.my_books)
        else:
            head = "平手，%d 本对 %d 本。" % (self.my_books, self.her_books)
        return head + " 想再来一局就说「再来」。"
'''
if "class GoFish" not in b:
    b = b.rstrip() + GF
io.open(B, "w", encoding="utf-8").write(b)
print("GoFish added")

# ---------------- 2) game_window：拿掉翻牌配对，接上钓鱼 ----------------
G = os.path.join(os.path.dirname(os.path.abspath(__file__)), "game_window.py")
s = io.open(G, encoding="utf-8").read()
s = s.replace('    ("棋牌游戏", (("ttt", "井字棋"), ("gomoku", "五子棋"), ("mem", "翻牌配对"))),',
              '    ("棋牌游戏", (("ttt", "井字棋"), ("gomoku", "五子棋"), ("fish", "钓鱼"))),', 1)
s = s.replace('BOARD = ("ttt", "gomoku", "mem")', 'BOARD = ("ttt", "gomoku")\nCARD = ("fish",)        # 文字棋牌（走输入框，不走格子）', 1)
s = s.replace('    "mem": "翻牌配对：4×4 十六张、八对。点两张，一样就成对；全配上就赢。",',
              '    "fish": "钓鱼（Go Fish）：一人五张，你报点数问她要，她没有你就去牌堆钓一张；凑满四张算一本，最后比本数。",', 1)
# start() 里加一条：钓鱼走自己的入口
s = s.replace('''        if kind in BOARD:
            self._start_board(kind)''',
              '''        if kind in CARD:
            self._start_card(kind)
        elif kind in BOARD:
            self._start_board(kind)''', 1)
# send() 里加一条
s = s.replace('''        if self.kind in BOARD:
            self._board_move(text)
            return''',
              '''        if self.kind in CARD:
            self._card_move(text)
            return
        if self.kind in BOARD:
            self._board_move(text)
            return''', 1)
# 输入框显示（CARD 也要有输入框）
s = s.replace('        show_text = kind not in BOARD and kind not in CHOICE',
              '        show_text = kind not in BOARD and kind not in CHOICE', 1)
s = s.replace('''        elif kind in TEXT:
            self.input.setPlaceholderText("你要怎么做/怎么接？")''',
              '''        elif kind == "fish":
            self.input.setPlaceholderText("报点数：3 / 你有没有A / 手牌 / 再来")
        elif kind in TEXT:
            self.input.setPlaceholderText("你要怎么做/怎么接？")''', 1)

# 新方法：钓鱼的开局与每手
s = s.replace('''    # ------------------------------------------------------------ 棋类
    @_safe
    def _board_move(self, text: str) -> None:''',
              '''    # ------------------------------------------------------------ 钓鱼（文字棋牌）
    @_safe
    def _start_card(self, kind: str) -> None:
        from boardgames import GoFish
        self.kind = kind
        self._note_game_start(kind)
        self.games = MiniGames(None)
        self.fish = GoFish()
        self.messages = []
        self.last_user = self.last_ai = -1
        self._clear_log()
        self.title.setText("钓鱼")
        self.hint.setText(RULES.get(kind, ""))
        self._show_controls(kind)
        intro = self.fish.start()
        self._append("泡泡", intro.split("\\n")[0])
        self._append("泡泡", self.fish.show_mine())
        self.hint.setText("报点数就行（3 / 你有没有 A / 手牌 / 再来）")

    @_safe
    def _card_move(self, text: str) -> None:
        fish = getattr(self, "fish", None)
        if fish is None:
            return
        self._append("老大", text)
        reply = fish.move(text)
        if reply:
            self._append("泡泡", reply)
            self._voice(reply.split("\\n")[0])
        self.hint.setText("轮到你" if not fish.done else "这局完了（说「再来」）")

    # ------------------------------------------------------------ 棋类
    @_safe
    def _board_move(self, text: str) -> None:''', 1)
io.open(G, "w", encoding="utf-8").write(s)
print("window wired for fish")
