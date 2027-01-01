# -*- coding: utf-8 -*-
"""牌类（UNO / 钓鱼）做出牌界面 + 语音按钮接好（2026-11-30）。"""
from __future__ import annotations

import io
import os

G = os.path.join(os.path.dirname(os.path.abspath(__file__)), "game_window.py")
s = io.open(G, encoding="utf-8").read()


def sub(old: str, new: str, why: str) -> None:
    global s
    assert old in s, "没找到锚点：" + why
    s = s.replace(old, new, 1)


# ---------- 1) 牌桌控件：一行牌 + 一句台面信息 ----------
sub('''        self.grid = QGridLayout(self.board_host)
        self.grid.setSpacing(2)
        lay.addWidget(self.board_host)''',
    '''        self.grid = QGridLayout(self.board_host)
        self.grid.setSpacing(2)
        lay.addWidget(self.board_host)

        # 2026-11-30 老大：「牌类做成出牌界面」——手牌摆成一行，能出的点一下就出
        self.card_host = QFrame()
        self.card_host.setStyleSheet(
            "QFrame{background:#fbf3e2;border:1px solid #d9bf8f;border-radius:10px;}")
        card_lay = QVBoxLayout(self.card_host)
        card_lay.setContentsMargins(8, 6, 8, 8)
        card_lay.setSpacing(6)
        self.card_info = QLabel("")
        self.card_info.setAlignment(Qt.AlignCenter)
        self.card_info.setStyleSheet("color:#7a6440;font-size:13px;")
        card_lay.addWidget(self.card_info)
        self.card_row = QHBoxLayout()
        self.card_row.setSpacing(6)
        self.card_row.setAlignment(Qt.AlignCenter)
        card_lay.addLayout(self.card_row)
        lay.addWidget(self.card_host)''',
    "card host")

# ---------- 2) 显示开关：牌类才显示牌桌 ----------
sub('''    def _show_controls(self, kind: str) -> None:
        self.board_host.setVisible(kind in BOARD)''',
    '''    def _show_controls(self, kind: str) -> None:
        self.board_host.setVisible(kind in BOARD)
        self.card_host.setVisible(kind in CARD)''',
    "show controls")

# ---------- 3) 牌桌渲染 + 点牌就出 ----------
sub("    # ------------------------------------------------------------ UNO\n    @_safe\n    def _start_uno(self) -> None:",
    '''    # ------------------------------------------------------------ 牌桌（UNO / 钓鱼）
    _CARD_COLORS = {"红": "#e2504a", "黄": "#e0a92e", "蓝": "#4a86d8",
                    "绿": "#3f9c5f", "黑": "#3b3b3b"}

    def _clear_cards(self) -> None:
        while self.card_row.count():
            item = self.card_row.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

    def _add_card(self, text: str, color: str, enabled: bool, cb) -> None:
        btn = QPushButton(text)
        btn.setFixedSize(62, 84)
        bg = self._CARD_COLORS.get(color, "#8c7a5f")
        if enabled:
            btn.setStyleSheet(
                "QPushButton{background:%s;color:#fff;border:2px solid #ffffff;"
                "border-radius:9px;font-size:16px;font-weight:600;}"
                "QPushButton:hover{border:2px solid #2f7bd8;}" % bg)
        else:
            btn.setStyleSheet(
                "QPushButton{background:#d9cfc0;color:#f5f0e8;border:2px solid #e8dfd2;"
                "border-radius:9px;font-size:16px;font-weight:600;}")
        btn.setEnabled(bool(enabled))
        btn.clicked.connect(lambda _=False: cb())
        self.card_row.addWidget(btn)

    @_safe
    def _render_cards(self) -> None:
        """按当前局把牌桌画出来（UNO 出牌 / 钓鱼报点数）。"""
        self._clear_cards()
        if self.kind == "uno":
            uno = getattr(self, "uno", None)
            if uno is None:
                return
            self.card_info.setText("台面 %s　当前颜色 %s　她 %d 张　牌堆 %d 张"
                                   % (_card_str(uno.top), uno.color, len(uno.hers),
                                      len(uno.draw_pile)))
            playable = {i for i, _t in uno.playable_labels()}
            for i, card in enumerate(uno.mine):
                color = card[0] if card[0] != "黑" else "黑"
                self._add_card(_card_str(card), color, i in playable,
                               lambda idx=i: self._uno_play(idx))
            self._add_card("摸一张", "黑", not uno.done, self._uno_draw)
            return
        if self.kind in CARD:
            fish = getattr(self, "fish", None)
            if fish is None:
                return
            self.card_info.setText("她的手牌 %d 张　牌堆 %d 张　我 %d 本 / 你 %d 本"
                                   % (len(fish.hers), len(fish.pool),
                                      fish.her_books, fish.my_books))
            for rank in fish.mine:
                # 点自己手里的点数 = 向她要这张
                self._add_card(rank, "红", True, lambda r=rank: self._fish_ask(r))
            if not fish.mine:
                self._add_card("（空手）", "黑", False, lambda: None)
            return

    @_safe
    def _fish_ask(self, rank: str) -> None:
        fish = getattr(self, "fish", None)
        if fish is None:
            return
        self._append("老大", "要 %s" % rank)
        reply = fish.move(rank)
        if reply:
            self._append("泡泡", reply)
            self._voice(reply.splitlines()[0])
        self._render_cards()
        self.hint.setText("轮到你" if not fish.done else "这局完了（说「再来」）")

    # ------------------------------------------------------------ UNO
    @_safe
    def _start_uno(self) -> None:''',
    "card render")

# ---------- 4) UNO 出牌/摸牌/打字之后都重画牌桌；语音按钮也要露出来 ----------
sub('''        self._append("泡泡", self.uno.start())
        self._append("泡泡", self.uno.my_hand())
        self._append("泡泡", self.uno.render())
        self._uno_buttons()''',
    '''        self._append("泡泡", self.uno.start())
        self._append("泡泡", self.uno.my_hand())
        self._append("泡泡", self.uno.render())
        self._uno_buttons()''',
    "uno start (unchanged)")

old_uno_buttons = s[s.index("    @_safe\n    def _uno_buttons(self) -> None:"):s.index("    @_safe\n    def _uno_play(self, idx: int) -> None:")]
new_uno_buttons = '''    @_safe
    def _uno_buttons(self) -> None:
        """这里只管「输入框/语音」这一排和提示；牌桌交给 _render_cards。"""
        uno = getattr(self, "uno", None)
        if uno is None:
            return
        if uno.done:
            self._options = ["再来一局"]
            self._show_options(["再来一局"])
            self.hint.setText("这局完了——点「再来一局」，或者返回。")
            self._render_cards()
            return
        self._options = []
        self._clear_options()
        self.input.setVisible(True)
        self.send_btn.setVisible(True)
        self.voice_btn.setVisible(True)          # 2026-11-30：语音按钮也要在
        self.input.setPlaceholderText("也可以打字：红5 / 摸一张 / 手牌 / 再来")
        self.hint.setText("轮到你了——点一张出，或者「摸一张」")
        self._render_cards()
        self._scroll_log_bottom()

'''
s = s.replace(old_uno_buttons, new_uno_buttons, 1)

# 出牌/摸牌后重画牌桌
s = s.replace('''        self._append("泡泡", text)
        self._voice(text.splitlines()[0])
        self._append("泡泡", uno.render())
        self._uno_buttons()''',
              '''        self._append("泡泡", text)
        self._voice(text.splitlines()[0])
        self._append("泡泡", uno.render())
        self._uno_buttons()
        self._render_cards()''', 1)
s = s.replace('''        self._append("泡泡", text)
        self._voice(text.splitlines()[0])
        self._append("泡泡", uno.my_hand())
        self._uno_buttons()''',
              '''        self._append("泡泡", text)
        self._voice(text.splitlines()[0])
        self._append("泡泡", uno.my_hand())
        self._uno_buttons()
        self._render_cards()''', 1)

# 钓鱼开局：画牌桌 + 语音按钮
s = s.replace('''        self._append("泡泡", self.fish.start().split("\\n")[0])
        self._append("泡泡", self.fish.show_mine())
        self.hint.setText("报点数就行（3 / 你有没有 A / 手牌 / 再来）")''',
              '''        self._append("泡泡", self.fish.start().split("\\n")[0])
        self._append("泡泡", self.fish.show_mine())
        self.hint.setText("点自己手里的一张，就是向她要那个点数")
        self._render_cards()''', 1)
io.open(G, "w", encoding="utf-8").write(s)
print("card table wired")
