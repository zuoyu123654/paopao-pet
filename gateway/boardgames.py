# -*- coding: utf-8 -*-
"""棋盘小游戏：井字棋、五子棋。文本棋盘，适合聊天窗/托盘小窗；不念棋盘。"""
from __future__ import annotations

import random
import re


class BoardGames:
    def __init__(self, owner):
        self.owner = owner
        self.kind = ""          # ttt / gomoku
        self.board: list[str] = []
        self.size = 0
        self.done = False
        self.last_speak = False
        # 2026-11-28 老大：棋类「我下完过 1 秒左右她再下」——她这一步先算好存着，
        # 由窗口延迟调用 apply_pending() 落子（网关那边的文字小游戏不设 defer，行为不变）
        self.defer = False
        self.pending = -1

    @property
    def active(self) -> bool:
        return bool(self.kind and not self.done)

    def reset(self) -> None:
        self.kind = ""
        self.board = []
        self.size = 0
        self.done = False

    # ------------------------------------------------------------ 入口
    def handle(self, text: str) -> str:
        t = str(text or "").strip()
        if any(w in t for w in ("翻牌", "记忆翻牌", "配对")):
            return self._start_mem()
        if self.kind == "mem":
            return self._mem_move(t)
        if not t:
            return ""
        if any(w in t for w in ("不玩了", "不玩啦", "结束游戏", "退出游戏")):
            if self.kind:
                self.reset()
                return "行吧，不下了。"
            return ""
        if any(w in t for w in ("井字棋", "三子棋", "tic tac toe", "tic-tac-toe")):
            return self._start_ttt()
        if any(w in t for w in ("五子棋", "连珠", "五连")):
            return self._start_gomoku()
        if any(w in t for w in ("下棋", "来盘棋", "棋盘")):
            if self.active:
                return "这盘还没完呢。\n" + self._render()
            return "想下哪个？井字棋，还是五子棋？"
        if not self.active:
            return ""
        if self.kind == "ttt":
            return self._ttt_move(t)
        if self.kind == "gomoku":
            return self._gomoku_move(t)
        return ""

    # ------------------------------------------------------------ 井字棋
    def _start_ttt(self) -> str:
        self.kind = "ttt"
        self.size = 3
        self.board = [" "] * 9
        self.done = False
        self.last_speak = False
        return "井字棋，你先手（X）。点空格子，先连成三子。\n" + self._render()

    def _ttt_move(self, text: str) -> str:
        idx = self._ttt_index(text)
        if idx < 0:
            # 2026-11-30：认不出落点时**别回「报 1~9…」**。
            # 以前网关聊天里只要有一盘棋是 active，任何一句闲聊/识屏请求都被当成落子，
            # 她就隔一会儿念一遍「报 1~9，或者「左上/中间/右下」」（真机症状）。
            # 认不出就还空串，让模型正常接话。
            return ""
        if self.board[idx] != " ":
            return "这格已经有人了，换一个。"
        self.board[idx] = "X"
        if self._win(self.board, "X"):
            self.done = True
            self.last_speak = True
            return "你赢了。\n" + self._render()
        if all(c != " " for c in self.board):
            self.done = True
            self.last_speak = True
            return "平局。\n" + self._render()
        ai = self._ttt_ai()
        if ai >= 0 and self.defer:
            self.pending = ai
            return self._render()
        if ai >= 0:
            self.board[ai] = "O"
        if self._win(self.board, "O"):
            self.done = True
            self.last_speak = True
            return "我赢了。\n" + self._render()
        if all(c != " " for c in self.board):
            self.done = True
            self.last_speak = True
            return "平局。\n" + self._render()
        return self._render()

    def apply_pending(self) -> str:
        """把「存着的那一步」落下来（窗口延迟 1 秒后调）。"""
        if self.pending < 0 or self.done:
            self.pending = -1
            return ""
        idx, self.pending = self.pending, -1
        mark = "O" if self.kind == "ttt" else "○"
        if 0 <= idx < len(self.board) and self.board[idx] == " ":
            self.board[idx] = mark
        win = (self._win(self.board, mark) if self.kind == "ttt"
               else self._gomoku_win(self.board, mark))
        if win:
            self.done = True
            self.last_speak = True
            return ("我赢了。\n" if self.kind == "ttt" else "五连，我赢了。\n") + self._render()
        if all(c != " " for c in self.board):
            self.done = True
            self.last_speak = True
            return "平局。\n" + self._render()
        return self._render()

    # ------------------------------------------------------------ 翻牌配对
    def _start_mem(self) -> str:
        self.kind = "mem"
        self.size = 4
        letters = "ABCDEFGH"
        deck = [c for c in letters] * 2
        random.shuffle(deck)
        self.board = deck
        self.done = False
        self.last_speak = False
        self._mem_open: list[int] = []
        self._mem_matched: set[int] = set()
        return ("翻牌配对：4×4、八对，点格子翻两张，一样就成对。\n"
                "点「A1」这种位置就行。\n" + self._render())

    def _mem_move(self, text: str) -> str:
        t = str(text or "").strip().upper()
        m = re.search(r"([A-D])\s*([1-4])", t)
        if not m:
            m2 = re.search(r"([1-9]|1[0-6])", t)
            if m2:
                idx = int(m2.group(1)) - 1
            else:
                return "报位置，比如 B3（列 A~D、行 1~4）。"
        else:
            idx = (int(m.group(2)) - 1) * 4 + (ord(m.group(1)) - ord("A"))
        if not (0 <= idx < 16):
            return "那不在板子上，A~D 列、1~4 行。"
        if idx in self._mem_matched:
            return "这张已经配上了，换一张。"
        if idx in self._mem_open:
            return "这张正翻着呢，点另一张。"
        self._mem_open.append(idx)
        if len(self._mem_open) < 2:
            return self._render()
        a, bb = self._mem_open[0], self._mem_open[1]
        self._mem_open = []
        if self.board[a] == self.board[bb]:
            self._mem_matched.update((a, bb))
            if len(self._mem_matched) >= 16:
                self.done = True
                self.last_speak = True
                return "八对全配上了——你记性还行嘛。\n" + self._render()
            return "对上了：%s。\n" % self.board[a] + self._render()
        return "「%s」和「%s」不一样，翻回去。\n" % (self.board[a], self.board[bb]) + self._render()

    def _render_mem(self) -> str:
        lines = []
        for y in range(4):
            cells = []
            for x in range(4):
                i = y * 4 + x
                if i in self._mem_matched:
                    cells.append(" %s " % self.board[i])
                elif i in self._mem_open:
                    cells.append("[%s]" % self.board[i])
                else:
                    cells.append(" · ")
            lines.append("%d %s" % (y + 1, "".join(cells)))
        lines.append("   A  B  C  D")
        return "\n".join(lines)

    @staticmethod
    def _ttt_index(text: str) -> int:
        m = re.search(r"[1-9]", text)
        if m:
            return int(m.group(0)) - 1
        words = {"左上": 0, "上": 1, "右上": 2, "左中": 3, "中": 4,
                 "右中": 5, "左下": 6, "下": 7, "右下": 8}
        for w, i in words.items():
            if w in text:
                return i
        return -1

    def _ttt_ai(self) -> int:
        for who in ("O", "X"):
            for i in range(9):
                if self.board[i] == " ":
                    self.board[i] = who
                    if self._win(self.board, who):
                        self.board[i] = " "
                        return i
                    self.board[i] = " "
        if self.board[4] == " ":
            return 4
        corners = [0, 2, 6, 8]
        random.shuffle(corners)
        for i in corners:
            if self.board[i] == " ":
                return i
        free = [i for i, c in enumerate(self.board) if c == " "]
        return random.choice(free) if free else -1

    @staticmethod
    def _win(b: list[str], p: str) -> bool:
        lines = ((0, 1, 2), (3, 4, 5), (6, 7, 8),
                 (0, 3, 6), (1, 4, 7), (2, 5, 8),
                 (0, 4, 8), (2, 4, 6))
        return any(b[a] == b[c] == b[d] == p for a, c, d in lines)

    # ------------------------------------------------------------ 五子棋
    def _start_gomoku(self) -> str:
        self.kind = "gomoku"
        self.size = 9
        self.board = [" "] * 81
        self.done = False
        self.last_speak = False
        return ("五子棋，9×9，你先手（●）。点空格子落子，先连成五子。\n"
                + self._render())

    def _gomoku_move(self, text: str) -> str:
        pos = self._gomoku_pos(text)
        if pos is None:
            return ""       # 同上：认不出坐标就别拦话
        idx = pos[1] * 9 + pos[0]
        if self.board[idx] != " ":
            return "那儿有子了，换一个。"
        self.board[idx] = "●"
        if self._gomoku_win(self.board, "●"):
            self.done = True
            self.last_speak = True
            return "五连，你赢了。\n" + self._render()
        ai = self._gomoku_ai()
        if ai is not None and self.defer:
            self.pending = ai
            return self._render()
        if ai is not None:
            self.board[ai] = "○"
        if self._gomoku_win(self.board, "○"):
            self.done = True
            self.last_speak = True
            return "五连，我赢了。\n" + self._render()
        return self._render()

    @staticmethod
    def _gomoku_pos(text: str):
        m = re.search(r"([A-Ia-i])\s*[,，]?\s*([1-9])", text)
        if m:
            return (ord(m.group(1).upper()) - ord("A"), int(m.group(2)) - 1)
        m = re.search(r"([1-9])\s*[,，]\s*([1-9])", text)
        if m:
            return (int(m.group(1)) - 1, int(m.group(2)) - 1)
        return None

    def _gomoku_ai(self):
        best, best_score = None, -1.0
        for y in range(9):
            for x in range(9):
                idx = y * 9 + x
                if self.board[idx] != " ":
                    continue
                if not self._near(x, y):
                    continue
                mine = self._line_score(x, y, "○")
                theirs = self._line_score(x, y, "●")
                score = mine * 1.15 + theirs + random.random() * 0.01
                if score > best_score:
                    best, best_score = idx, score
        return best

    def _near(self, x: int, y: int) -> bool:
        for dy in range(-2, 3):
            for dx in range(-2, 3):
                nx, ny = x + dx, y + dy
                if 0 <= nx < 9 and 0 <= ny < 9 and self.board[ny * 9 + nx] != " ":
                    return True
        return False

    def _line_score(self, x: int, y: int, p: str) -> float:
        total = 0.0
        for dx, dy in ((1, 0), (0, 1), (1, 1), (1, -1)):
            count = 1
            for sign in (1, -1):
                nx, ny = x + dx * sign, y + dy * sign
                while 0 <= nx < 9 and 0 <= ny < 9 and self.board[ny * 9 + nx] == p:
                    count += 1
                    nx += dx * sign
                    ny += dy * sign
            if count >= 5:
                total += 10000
            elif count == 4:
                total += 800
            elif count == 3:
                total += 100
            elif count == 2:
                total += 12
            else:
                total += 1
        return total

    def _gomoku_win(self, b: list[str], p: str) -> bool:
        for y in range(9):
            for x in range(9):
                if b[y * 9 + x] != p:
                    continue
                for dx, dy in ((1, 0), (0, 1), (1, 1), (1, -1)):
                    n = 1
                    nx, ny = x + dx, y + dy
                    while 0 <= nx < 9 and 0 <= ny < 9 and b[ny * 9 + nx] == p:
                        n += 1
                        nx += dx
                        ny += dy
                    if n >= 5:
                        return True
        return False

    # ------------------------------------------------------------ 渲染
    def _render(self) -> str:
        if self.kind == "ttt":
            b = [c if c != " " else str(i + 1) for i, c in enumerate(self.board)]
            return (" %s│%s│%s\n──┼─┼──\n %s│%s│%s\n──┼─┼──\n %s│%s│%s"
                    % tuple(b))
        if self.kind == "mem":
            return self._render_mem()
        if self.kind == "gomoku":
            head = "   " + " ".join("ABCDEFGHI") + "\n"
            rows = []
            for y in range(9):
                cells = [c if c != " " else "·" for c in self.board[y * 9:(y + 1) * 9]]
                rows.append("%d  %s" % (y + 1, " ".join(cells)))
            return head + "\n".join(rows)
        return ""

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

    @classmethod
    def _rank_key(cls, rank: str) -> int:
        try:
            return cls.RANKS.index(str(rank))
        except ValueError:
            return 99

    @classmethod
    def _sort_hand(cls, hand: list[str]) -> None:
        hand.sort(key=cls._rank_key)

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
        self._last_ask = ""        # 上一次向老大要的点数（别老举同一张）
        self.forced_rank = ""      # 老大让她要的点数（2026-11-30：「你问3」）
        self.avoid_rank = ""       # 老大让她别问的点数
        self.history: list[dict] = []
        self.last_turn: dict = {}

    # ---------- 存档 ----------
    def to_dict(self) -> dict:
        return {"mine": list(self.mine), "hers": list(self.hers), "pool": list(self.pool),
                "my_books": self.my_books, "her_books": self.her_books,
                "done": bool(self.done), "last_ask": self._last_ask,
                "history": list(self.history[-24:])}

    def load_dict(self, data: dict) -> None:
        d = data or {}
        self.mine = [str(x) for x in (d.get("mine") or [])]
        self.hers = [str(x) for x in (d.get("hers") or [])]
        self.pool = [str(x) for x in (d.get("pool") or [])]
        self.my_books = int(d.get("my_books") or 0)
        self.her_books = int(d.get("her_books") or 0)
        self.done = bool(d.get("done"))
        self._last_ask = str(d.get("last_ask") or "")
        self.forced_rank = ""
        self.avoid_rank = ""
        self.history = [x for x in (d.get("history") or []) if isinstance(x, dict)][-24:]
        self.last_turn = dict(self.history[-1]) if self.history else {}
        self._sort_hand(self.mine)
        self._sort_hand(self.hers)
        self.msg = ""

    # ---------- 开局 ----------
    def start(self) -> str:
        deck = [r for r in self.RANKS for _ in range(4)]
        random.shuffle(deck)
        self.mine, deck = deck[:5], deck[5:]
        self.hers, deck = deck[:5], deck[5:]
        self._sort_hand(self.mine)
        self._sort_hand(self.hers)
        self.pool = deck
        self.my_books = self.her_books = 0
        self.done = False
        self._last_ask = ""
        self.forced_rank = ""
        self.avoid_rank = ""
        self.history = []
        self.last_turn = {}
        self._take_books(silent=True)
        self.msg = ("钓牌（Go Fish）：一人五张，你报个点数问我要（「3」「你有没有A」都行），"
                    "我这儿没有你就去牌堆钓一张。凑满四张算一本。")
        return self.msg + "\n" + self._render()

    # ---------- 文本 ----------
    def _render(self) -> str:
        # 我这边的牌**不给老大看**（他的牌用 show_mine 单独给）
        return ("我这 %d 张牌　牌堆 %d 张　我 %d 本 / 你 %d 本"
                % (len(self.hers), len(self.pool), self.her_books, self.my_books))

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
        return "" if silent else "\n".join(out)

    # ---------- 你的回合 ----------
    def move(self, text: str) -> str:
        if self.done:
            return "这局完了。想再来一局说「再来」。"
        if any(w in str(text) for w in ("再来", "重开", "再玩")):
            return self.start()
        if any(w in str(text) for w in ("手牌", "我有啥", "我的牌")):
            return self.show_mine() + "\n" + self._render()
        rank = self.parse_rank(text)
        if not rank:
            return "报个点数（A、2~10、J、Q、K），或者问「你有没有3」。"
        # 标准规则：只能问**自己手里有**的点数（点自己的牌就是这个意思）
        if rank not in self.mine:
            return "你手里没有 %s，只能问自己有的点数。" % rank
        got = [r for r in self.hers if r == rank]
        parts = []
        drawn = ""
        if got:
            for _ in got:
                self.hers.remove(rank)
            self.mine.extend(got)
            self._sort_hand(self.mine)
            parts.append("有有有，%d 张 %s 都给你。" % (len(got), rank))
        else:
            parts.append("没有 %s…钓一张吧。" % rank)
            if self.pool:
                card = self.pool.pop()
                self.mine.append(card)
                self._sort_hand(self.mine)
                drawn = card
                parts.append("你钓到一张 %s。" % card)
                if card == rank:
                    parts.append("嘿，还真钓着了，接着问。")
        book = self._take_books()
        if book:
            parts.append(book)
        self._add_history({
            "who": "you", "ask": rank, "got": len(got), "draw": drawn,
            "draw_ok": bool(drawn and drawn == rank),
            "books": book, "pool": len(self.pool),
        })
        if self._check_end():
            return "\n".join(parts) + "\n" + self._final()
        # 轮到她
        parts.append(self._her_turn())
        if self._check_end():
            return "\n".join(parts) + "\n" + self._final()
        return "\n".join(parts) + "\n" + self._render()

    def _add_history(self, rec: dict) -> None:
        self.history.append(rec)
        if len(self.history) > 24:
            del self.history[:-24]
        self.last_turn = rec

    # ---------- 她的回合 ----------
    def _her_turn(self) -> str:
        if not self.hers:
            self._draw_for_her()
        if not self.hers:
            self._add_history({"who": "her", "ask": "", "got": 0, "draw": "",
                               "draw_ok": False, "books": "", "pool": len(self.pool)})
            return "我手上没牌了。"
        counts = {}
        for r in self.hers:
            counts[r] = counts.get(r, 0) + 1
        # 2026-11-30 老大：「钓鱼她不能全部要同一张吧，加点随机性」。
        # 以前是 max(手里最多的那张)——手里一直有 2 张 A 就一直问 A，听着像复读机。
        # 现在：手里多的优先（权重 = 张数平方），但**上一次问过的那张排到后面**，
        # 剩下的每次随机抽一张，既有章法又不重复。
        cands = [r for r in self.RANKS if r in counts]
        last = str(getattr(self, "_last_ask", "") or "")
        # 2026-11-30：老大在聊天框里点名「你问 3 / 别问 A」→ 照办
        forced = str(getattr(self, "forced_rank", "") or "")
        avoid = str(getattr(self, "avoid_rank", "") or "")
        self.forced_rank = ""
        if forced and forced in counts:
            rank = forced
        else:
            fresh = [r for r in cands if r != last and r != avoid] or \
                    [r for r in cands if r != avoid] or cands
            pick_from = fresh
            weights = [counts[r] * counts[r] + 1 for r in pick_from]
            rank = random.choices(pick_from, weights=weights, k=1)[0]
        self._last_ask = rank
        mine_hit = [r for r in self.mine if r == rank]
        if mine_hit:
            for _ in mine_hit:
                self.mine.remove(rank)
            self.hers.extend(mine_hit)
            self._sort_hand(self.hers)
            book = self._take_books()
            self._add_history({
                "who": "her", "ask": rank, "got": len(mine_hit), "draw": "",
                "draw_ok": False, "books": book, "pool": len(self.pool),
            })
            return "我问你要 %s —— 你有 %d 张，交出来。" % (rank, len(mine_hit))
        drawn = ""
        if self.pool:
            card = self.pool.pop()
            self.hers.append(card)
            self._sort_hand(self.hers)
            drawn = card
            book = self._take_books()
            self._add_history({
                "who": "her", "ask": rank, "got": 0, "draw": drawn,
                "draw_ok": bool(drawn == rank), "books": book, "pool": len(self.pool),
            })
            return "我问你要 %s，你没有？那我去钓一张…钓到 %s。" % (rank, card)
        self._add_history({
            "who": "her", "ask": rank, "got": 0, "draw": "",
            "draw_ok": False, "books": "", "pool": len(self.pool),
        })
        return "我问你要 %s，你没有，牌堆也空了。" % rank

    def _draw_for_her(self) -> None:
        if self.pool:
            self.hers.append(self.pool.pop())
            self._sort_hand(self.hers)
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
