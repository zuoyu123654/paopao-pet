# -*- coding: utf-8 -*-
"""棋类→棋牌、加翻牌配对、清掉成就页的遗留文字（2026-11-29 早）。"""
from __future__ import annotations

import io
import os

# ---------------- 1) boardgames：翻牌配对 ----------------
B = os.path.join(os.path.dirname(os.path.abspath(__file__)), "boardgames.py")
b = io.open(B, encoding="utf-8").read()

old = '''    def handle(self, text: str) -> str:
        t = str(text or "").strip()'''
new = '''    def handle(self, text: str) -> str:
        t = str(text or "").strip()
        if any(w in t for w in ("翻牌", "记忆翻牌", "配对")):
            return self._start_mem()
        if self.kind == "mem":
            return self._mem_move(t)'''
assert old in b
b = b.replace(old, new, 1)

old2 = '''    @staticmethod
    def _ttt_index(text: str) -> int:'''
new2 = '''    # ------------------------------------------------------------ 翻牌配对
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
        return ("翻牌配对：4×4、八对，点格子翻两张，一样就成对。\\n"
                "点「A1」这种位置就行。\\n" + self._render())

    def _mem_move(self, text: str) -> str:
        t = str(text or "").strip().upper()
        m = re.search(r"([A-D])\\s*([1-4])", t)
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
                return "八对全配上了——你记性还行嘛。\\n" + self._render()
            return "对上了：%s。\\n" % self.board[a] + self._render()
        return "「%s」和「%s」不一样，翻回去。\\n" % (self.board[a], self.board[bb]) + self._render()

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
        return "\\n".join(lines)

    @staticmethod
    def _ttt_index(text: str) -> int:'''
assert old2 in b
b = b.replace(old2, new2, 1)
io.open(B, "w", encoding="utf-8").write(b)
print("boardgames mem ok")

# ---------------- 2) game_window：分类改名 + 加翻牌 + 渲染适配 + 成就页清理 ----------------
G = os.path.join(os.path.dirname(os.path.abspath(__file__)), "game_window.py")
s = io.open(G, encoding="utf-8").read()

s = s.replace('    ("棋类游戏", (("ttt", "井字棋"), ("gomoku", "五子棋"))),',
              '    ("棋牌游戏", (("ttt", "井字棋"), ("gomoku", "五子棋"), ("mem", "翻牌配对"))),', 1)
s = s.replace('BOARD = ("ttt", "gomoku")', 'BOARD = ("ttt", "gomoku", "mem")', 1)

# 渲染：翻牌配对要能点「盖着」的格子
s = s.replace("                btn.setEnabled(cell == \" \" and not b.done)",
              "                clickable = cell == \" \" or (b.kind == \"mem\" and cell not in\n"
              "                                               getattr(b, \"_mem_matched\", set())\n"
              "                                               and cell not in getattr(b, \"_mem_open\", []))\n"
              "                btn.setEnabled(bool(clickable) and not b.done)", 1)
s = s.replace('                label = cell if cell != " " else ""',
              '                label = "" if cell in (" ", "") else cell\n'
              '                if b.kind == "mem":\n'
              '                    label = cell\n'
              '                    if i in getattr(b, "_mem_matched", set()):\n'
              '                        label = "✓" + cell\n'
              '                    elif i in getattr(b, "_mem_open", []):\n'
              '                        label = cell', 1)
# 棋盘区尺寸：4x4 用 60px 的格子
s = s.replace("52 if b.kind == \"gomoku\" else 74,", "52 if b.kind == \"gomoku\" else (60 if b.kind == \"mem\" else 74),", 1)
s = s.replace("52 if b.kind == \"gomoku\" else 74)", "52 if b.kind == \"gomoku\" else (60 if b.kind == \"mem\" else 74))", 1)
s = s.replace("22 if b.kind == \"gomoku\" else 26", "22 if b.kind == \"gomoku\" else (24 if b.kind == \"mem\" else 26)", 1)
# 「落子」对翻牌来说说「翻牌」
s = s.replace('        self._append("老大", "落子")',
              '        self._append("老大", "翻牌" if b.kind == "mem" else "落子")', 1)

# 成就页：去掉「没解锁的也列在下面」提示 + 去掉底部统计
s = s.replace('''        hint = QLabel("没解锁的也列在下面——玩到了她会自己给成就起名。")
        hint.setObjectName("hint")
        lay.addWidget(hint)
''', "", 1)
s = s.replace('''        html += "<p style='color:#9a8c7b;margin-top:12px;'>玩过 %d 种游戏，解锁 %d/%d</p>" % (
            len(data.get("kinds") or []), len(earned), len(ACHIEVEMENTS))
''', "", 1)
s = s.replace('''        sub = QLabel("她按每一件事记下来的：哪个游戏、成就叫什么、这成就是什么。")''',
              '''        sub = QLabel("她拿到过的成就，按时间从新到旧。")''', 1)
io.open(G, "w", encoding="utf-8").write(s)
print("game_window ok")
