# -*- coding: utf-8 -*-
"""象棋（中国象棋）：规则 + 走法生成 + negamax AI（2026-12-01）。

坐标：idx = y * 9 + x，y=0 是黑方底线（上），y=9 是红方底线（下）。
棋子存两字符："r車"/"b馬"（红黑车马字形相同，靠前缀分阵营）。
搜索里只生成伪合法着法（吃将=赢），`ai_move` 返回前再用 legal_moves 校验一次。
"""
from __future__ import annotations

import random
import time

COLS, ROWS = 9, 10


def _init_board() -> list[str]:
    b = [""] * 90
    for x, ch in enumerate("車馬象士將士象馬車"):
        b[0 * 9 + x] = "b" + ch
    for x, ch in enumerate("車馬相仕帥仕相馬車"):
        b[9 * 9 + x] = "r" + ch
    b[2 * 9 + 1] = "b砲"
    b[2 * 9 + 7] = "b砲"
    b[7 * 9 + 1] = "r炮"
    b[7 * 9 + 7] = "r炮"
    for x in (0, 2, 4, 6, 8):
        b[3 * 9 + x] = "b卒"
        b[6 * 9 + x] = "r兵"
    return b


INIT = _init_board()

# 子力**绝对值**（阵营靠 piece_side 决定正负；以前这里写死负数，車馬同字就全成红方的了）
VALUE = {"車": 900, "馬": 400, "炮": 450, "相": 200, "仕": 200, "兵": 100,
         "帥": 10000, "將": 10000, "士": 200, "象": 200, "砲": 450,
         "卒": 100, "": 0}


PST_MACHINE = [
    [4, 8, 12, 16, 18, 16, 12, 8, 4],
    [4, 8, 12, 16, 18, 16, 12, 8, 4],
    [4, 8, 12, 16, 18, 16, 12, 8, 4],
    [8, 12, 16, 20, 24, 20, 16, 12, 8],
    [8, 12, 16, 20, 24, 20, 16, 12, 8],
    [8, 12, 16, 20, 24, 20, 16, 12, 8],
    [4, 8, 12, 16, 18, 16, 12, 8, 4],
    [4, 8, 12, 16, 18, 16, 12, 8, 4],
    [4, 8, 12, 16, 18, 16, 12, 8, 4],
    [4, 8, 12, 16, 18, 16, 12, 8, 4],
]
PST_HORSE = [
    [2, 4, 6, 8, 8, 8, 6, 4, 2],
    [4, 8, 12, 14, 14, 14, 12, 8, 4],
    [6, 12, 18, 22, 24, 22, 18, 12, 6],
    [8, 14, 22, 28, 30, 28, 22, 14, 8],
    [8, 16, 24, 30, 32, 30, 24, 16, 8],
    [8, 14, 22, 28, 30, 28, 22, 14, 8],
    [6, 12, 18, 22, 24, 22, 18, 12, 6],
    [4, 8, 12, 14, 14, 14, 12, 8, 4],
    [2, 4, 6, 8, 8, 8, 6, 4, 2],
    [0, 2, 4, 6, 6, 6, 4, 2, 0],
]
PST_CANNON = [
    [2, 2, 4, 6, 6, 6, 4, 2, 2],
    [2, 4, 6, 8, 10, 8, 6, 4, 2],
    [4, 6, 10, 14, 16, 14, 10, 6, 4],
    [4, 8, 12, 16, 18, 16, 12, 8, 4],
    [4, 8, 12, 16, 18, 16, 12, 8, 4],
    [4, 8, 12, 16, 18, 16, 12, 8, 4],
    [4, 6, 10, 14, 16, 14, 10, 6, 4],
    [2, 4, 6, 8, 10, 8, 6, 4, 2],
    [2, 2, 4, 6, 6, 6, 4, 2, 2],
    [0, 0, 2, 4, 4, 4, 2, 0, 0],
]

# 兵/卒位置表（红方视角，y=9 红方底线；黑方用 9-y 镜像）。
# 2027-01-01：旧表在过河后（y<=3）反而归 0，黑卒还因为写成了“v -=”被反向扣分，
# 相当于黑方一开局白丢 200 分——她执黑时自然下得稀烂。改成过河/靠前逐步加分。
PAWN_PST = [
    [0, 0, 0, 10, 10, 10, 0, 0, 0],
    [0, 0, 0, 20, 30, 20, 0, 0, 0],
    [10, 15, 20, 30, 40, 30, 20, 15, 10],
    [20, 25, 30, 40, 50, 40, 30, 25, 20],
    [15, 20, 25, 30, 35, 30, 25, 20, 15],
    [10, 10, 15, 20, 20, 20, 15, 10, 10],
    [0, 0, 5, 5, 5, 5, 5, 0, 0],
    [0, 0, 0, 0, 0, 0, 0, 0, 0],
    [0, 0, 0, 0, 0, 0, 0, 0, 0],
    [0, 0, 0, 0, 0, 0, 0, 0, 0],
]


def piece_side(ch: str) -> str:
    if not ch:
        return ""
    return ch[0] if ch[0] in "rb" else ""


def piece_type(ch: str) -> str:
    return ch[1] if ch and ch[0] in "rb" else ""


def in_palace(x: int, y: int, side: str) -> bool:
    if not (3 <= x <= 5):
        return False
    return (7 <= y <= 9) if side == "r" else (0 <= y <= 2)


class Xiangqi:
    def __init__(self):
        self.board: list[str] = list(INIT)
        self.turn = "r"
        self.last: tuple[int, int] | None = None
        self.done = False
        self.result = ""
        self.moves = 0
        self.history: list[tuple[list[str], str, tuple | None]] = []
        self.quiet = 0

    # ---------------- 状态 ----------------
    def to_state(self, hint: str = "", thinking: bool = False) -> dict:
        return {
            "game": "xq",
            "board": self.board,
            "turn": self.turn,
            "last": list(self.last) if self.last else None,
            "done": self.done,
            "result": self.result or "",
            "in_check": self.in_check(self.board, self.turn),
            "thinking": thinking,
            "hint": hint,
            "legal": self.legal_moves(self.turn) if not self.done else [],
            "moves": self.moves,
        }

    def side_of_result(self) -> str:
        if self.result == "draw":
            return "和棋"
        if self.result == "r":
            return "红方胜"
        if self.result == "b":
            return "黑方胜"
        return ""

    # ---------------- 走法 ----------------
    def moves_from(self, idx: int) -> list[int]:
        board = self.board
        ch = board[idx]
        side = piece_side(ch)
        if not side:
            return []
        typ = piece_type(ch)
        x, y = idx % 9, idx // 9
        out: list[int] = []

        def add(nx, ny):
            if 0 <= nx < 9 and 0 <= ny < 10:
                t = board[ny * 9 + nx]
                if t == "":
                    out.append(ny * 9 + nx)
                elif piece_side(t) != side:
                    out.append(ny * 9 + nx)

        if typ in ("帥", "將"):
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                nx, ny = x + dx, y + dy
                if in_palace(nx, ny, side):
                    add(nx, ny)
            # 飞将：同纵线、中间无子 → 可以「吃」对面的将（照面判负靠它）
            ek = "b將" if side == "r" else "r帥"
            for j, c2 in enumerate(board):
                if c2 == ek and j % 9 == x:
                    lo, hi = sorted((j // 9, y))
                    if all(board[k * 9 + x] == "" for k in range(lo + 1, hi)):
                        out.append(j)
        elif typ in ("仕", "士"):
            for dx, dy in ((1, 1), (1, -1), (-1, 1), (-1, -1)):
                nx, ny = x + dx, y + dy
                if in_palace(nx, ny, side):
                    add(nx, ny)
        elif typ in ("相", "象"):
            for dx, dy in ((2, 2), (2, -2), (-2, 2), (-2, -2)):
                nx, ny = x + dx, y + dy
                if not (0 <= nx < 9 and 0 <= ny < 10):
                    continue
                if side == "r" and ny < 5:
                    continue
                if side == "b" and ny > 4:
                    continue
                if board[(y + dy // 2) * 9 + (x + dx // 2)] != "":
                    continue
                add(nx, ny)
        elif typ == "馬":
            for dx, dy, lx, ly in ((2, 1, 1, 0), (2, -1, 1, 0), (-2, 1, -1, 0),
                                   (-2, -1, -1, 0), (1, 2, 0, 1), (-1, 2, 0, 1),
                                   (1, -2, 0, -1), (-1, -2, 0, -1)):
                nx, ny = x + dx, y + dy
                if not (0 <= nx < 9 and 0 <= ny < 10):
                    continue
                if board[(y + ly) * 9 + (x + lx)] != "":
                    continue
                add(nx, ny)
        elif typ == "車":
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                nx, ny = x + dx, y + dy
                while 0 <= nx < 9 and 0 <= ny < 10:
                    t = board[ny * 9 + nx]
                    if t == "":
                        out.append(ny * 9 + nx)
                    else:
                        if piece_side(t) != side:
                            out.append(ny * 9 + nx)
                        break
                    nx += dx
                    ny += dy
        elif typ in ("炮", "砲"):
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                nx, ny = x + dx, y + dy
                screen = False
                while 0 <= nx < 9 and 0 <= ny < 10:
                    t = board[ny * 9 + nx]
                    if not screen:
                        if t == "":
                            out.append(ny * 9 + nx)
                        else:
                            screen = True
                    else:
                        if t != "":
                            if piece_side(t) != side:
                                out.append(ny * 9 + nx)
                            break
                    nx += dx
                    ny += dy
        elif typ in ("兵", "卒"):
            fwd = -1 if side == "r" else 1
            add(x, y + fwd)
            crossed = (y <= 4) if side == "r" else (y >= 5)
            if crossed:
                add(x - 1, y)
                add(x + 1, y)
        return out

    def in_check(self, board, side: str) -> bool:
        k = "r帥" if side == "r" else "b將"
        ks = [i for i, c in enumerate(board) if c == k]
        if not ks:
            return True
        kp = ks[0]
        other = "b將" if side == "r" else "r帥"
        os_ = [i for i, c in enumerate(board) if c == other]
        if os_:
            ox, oy = os_[0] % 9, os_[0] // 9
            kx, ky = kp % 9, kp // 9
            if ox == kx:
                lo, hi = sorted((oy, ky))
                if all(board[y * 9 + kx] == "" for y in range(lo + 1, hi)):
                    return True
        save = self.board
        self.board = board
        try:
            opp = "b" if side == "r" else "r"
            for i, c in enumerate(board):
                if piece_side(c) != opp:
                    continue
                if kp in self.moves_from(i):
                    return True
        finally:
            self.board = save
        return False

    def legal_moves(self, side: str) -> list[tuple[int, int]]:
        out = []
        for i, c in enumerate(self.board):
            if piece_side(c) != side:
                continue
            for t in self.moves_from(i):
                b2 = list(self.board)
                b2[t] = b2[i]
                b2[i] = ""
                if not self.in_check(b2, side):
                    out.append((i, t))
        return out

    def do_move(self, frm: int, to: int) -> bool:
        if self.done:
            return False
        if (frm, to) not in self.legal_moves(self.turn):
            return False
        self.history.append((list(self.board), self.turn, self.last))
        cap = self.board[to] != ""
        self.board[to] = self.board[frm]
        self.board[frm] = ""
        self.last = (frm, to)
        self.moves += 1
        self.quiet = 0 if cap else self.quiet + 1
        self.turn = "b" if self.turn == "r" else "r"
        self._check_end()
        return True

    def _check_end(self) -> None:
        if self.done:
            return
        if not self.legal_moves(self.turn):
            self.done = True
            self.result = "b" if self.turn == "r" else "r"
            return
        if self.quiet >= 60:
            self.done = True
            self.result = "draw"

    def undo(self) -> bool:
        if not self.history:
            return False
        board, turn, last = self.history.pop()
        self.board = board
        self.turn = turn
        self.last = last
        self.done = False
        self.result = ""
        self.moves = max(0, self.moves - 1)
        return True

    # ---------------- AI ----------------
    @staticmethod
    def evaluate(board) -> int:
        score = 0
        for i, c in enumerate(board):
            if not c:
                continue
            typ = piece_type(c)
            side = piece_side(c)
            v = VALUE.get(typ, 0)
            y = i // 9
            x = i % 9
            # 位置表统一按红方视角写；黑方上下镜像（9-y）后用同一张表，保证红黑同阵同分。
            py = y if side == "r" else 9 - y
            if typ in ("兵", "卒"):
                v += PAWN_PST[py][x]
            elif typ == "馬":
                v += PST_HORSE[py][x]
            elif typ == "車":
                v += PST_MACHINE[py][x]
            elif typ in ("炮", "砲"):
                v += PST_CANNON[py][x]
            elif typ in ("帥", "將"):
                v += (4 - abs(x - 4)) * 6
                # 别一开局就把老将往前拱：留在底线/九宫更安全
                if typ == "帥":
                    v -= max(0, 8 - y) * 10
                else:
                    v -= max(0, y - 1) * 10
            score += v if side == "r" else -v
        return score

    def _order(self, side, moves):
        hist = getattr(self, "_hist", None) or {}
        def key(mv):
            cap = VALUE.get(piece_type(self.board[mv[1]]), 0)
            return -(cap * 10 + hist.get(mv, 0))
        # 同分着法别每次按同一个顺序排：先洗一遍，再按吃子/历史排序。
        moves = list(moves)
        random.shuffle(moves)
        return sorted(moves, key=key)

    def pseudo_moves(self, side: str) -> list[tuple[int, int]]:
        out = []
        for i, c in enumerate(self.board):
            if piece_side(c) != side:
                continue
            for t in self.moves_from(i):
                out.append((i, t))
        return out

    def _king(self, side: str) -> int:
        k = "r帥" if side == "r" else "b將"
        for i, c in enumerate(self.board):
            if c == k:
                return i
        return -1

    def ai_move(self, budget: float = 2.0, max_depth: int = 3):
        t0 = time.time()
        side = self.turn
        self._hist = {}
        best = None
        for depth in range(1, max_depth + 1):
            try:
                _, mv = self._search(depth, side, -10 ** 9, 10 ** 9, t0, budget)
            except TimeoutError:
                break
            if mv:
                best = mv
            if time.time() - t0 > budget * 0.5:
                break
        legal = self.legal_moves(side)
        if best in legal:
            return best
        return legal[0] if legal else None

    def _quiesce(self, side, alpha, beta, t0, budget, qdepth=0):
        """只搜吃子，避免「刚吃完就被反吃」的地平线效应。"""
        if time.time() - t0 > budget:
            raise TimeoutError
        sign = 1 if side == "r" else -1
        stand = self.evaluate(self.board) * sign
        if stand >= beta:
            return beta
        if stand > alpha:
            alpha = stand
        if qdepth >= 4:
            return alpha
        other = "b" if side == "r" else "r"
        caps = [(f, t) for (f, t) in self.pseudo_moves(side) if self.board[t]]
        caps.sort(key=lambda mv: -VALUE.get(piece_type(self.board[mv[1]]), 0))
        for frm, to in caps:
            cap = self.board[to]
            self.board[to] = self.board[frm]
            self.board[frm] = ""
            try:
                val = -self._quiesce(other, -beta, -alpha, t0, budget, qdepth + 1)
            finally:
                self.board[frm] = self.board[to]
                self.board[to] = cap
            if val >= beta:
                return beta
            if val > alpha:
                alpha = val
        return alpha

    def _search(self, depth, side, alpha, beta, t0, budget):
        if time.time() - t0 > budget:
            raise TimeoutError
        if self._king(side) < 0:
            return -100000 - depth, None
        if depth <= 0:
            return self._quiesce(side, alpha, beta, t0, budget), None
        moves = self._order(side, self.pseudo_moves(side))
        best, best_mv = -10 ** 9, None
        other = "b" if side == "r" else "r"
        for frm, to in moves:
            cap = self.board[to]
            self.board[to] = self.board[frm]
            self.board[frm] = ""
            try:
                # 2027-01-01 修：这里原来查的是 self.board[to]（走过去的那个子），
                # 结果“帅/将吃子”被当成赢棋（+100000），搜索深度一深就出鬼着。
                # 应该看被吃的 cap 是不是对方的帅/将。
                if cap and piece_type(cap) in ("帥", "將"):
                    val = 100000 - depth
                else:
                    val, _ = self._search(depth - 1, other, -beta, -alpha, t0, budget)
                    val = -val
            finally:
                self.board[frm] = self.board[to]
                self.board[to] = cap
            if val > best:
                best, best_mv = val, (frm, to)
            if best > alpha:
                alpha = best
            if alpha >= beta:
                hist = getattr(self, "_hist", None)
                if hist is None:
                    hist = self._hist = {}
                hist[(frm, to)] = hist.get((frm, to), 0) + depth * depth
                break
        return best, best_mv


if __name__ == "__main__":
    g = Xiangqi()
    print("开局红方着法数：", len(g.legal_moves("r")))
    t = time.time()
    mv = g.ai_move(budget=3.0, max_depth=3)
    print("AI 第一步：", mv, g.board[mv[0]] if mv else None, "%.2fs" % (time.time() - t))
    print("state keys:", sorted(g.to_state().keys()))
