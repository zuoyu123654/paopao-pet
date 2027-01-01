# -*- coding: utf-8 -*-
"""把 UNO 接进小游戏：棋牌游戏里加一项，按钮出牌。"""
from __future__ import annotations

import io
import os

G = os.path.join(os.path.dirname(os.path.abspath(__file__)), "game_window.py")
s = io.open(G, encoding="utf-8").read()


def sub(old: str, new: str, why: str) -> None:
    global s
    assert old in s, "没找到锚点：" + why
    s = s.replace(old, new, 1)


sub('    ("棋牌游戏", (("ttt", "井字棋"), ("gomoku", "五子棋"), ("fish", "钓鱼"))),',
    '    ("棋牌游戏", (("ttt", "井字棋"), ("gomoku", "五子棋"), ("fish", "钓鱼"), ("uno", "UNO"))),',
    "category")
sub('CARD = ("fish",)        # 文字棋牌（走输入框，不走格子）',
    'CARD = ("fish", "uno")  # 文字棋牌（走输入框/按钮，不走格子）',
    "card tuple")
sub('    "fish": "钓鱼（Go Fish）',
    '    "uno": "UNO（双人简化）：出同色或同数字的牌；跳过/反转/+2/变色都算；没得出就摸一张，先出完的赢。",\n'
    '    "fish": "钓鱼（Go Fish）',
    "rule")

# 开局：uno 走自己的入口
sub('''    @_safe
    def _start_card(self, kind: str) -> None:
        from boardgames import GoFish
        self.kind = kind''',
    '''    @_safe
    def _start_card(self, kind: str) -> None:
        if kind == "uno":
            self._start_uno()
            return
        from boardgames import GoFish
        self.kind = kind''',
    "start card branch")

# 新方法：UNO 开局 / 摆按钮 / 出牌
sub("    # ------------------------------------------------------------ 棋类\n    @_safe\n    def _board_move(self, text: str) -> None:",
    '''    # ------------------------------------------------------------ UNO
    @_safe
    def _start_uno(self) -> None:
        from uno import Uno
        self.kind = "uno"
        self._note_game_start("uno")
        self.uno = Uno()
        self.messages = []
        self.last_user = self.last_ai = -1
        self._clear_log()
        self.title.setText("UNO")
        self.hint.setText(RULES.get("uno", ""))
        self._show_controls("uno")
        self._append("泡泡", self.uno.start())
        self._append("泡泡", self.uno.my_hand())
        self._append("泡泡", self.uno.render())
        self._uno_buttons()

    @_safe
    def _uno_buttons(self) -> None:
        """把手牌里能出的挑出来做成按钮（最多 3 张），第 4 格永远是「摸一张」。"""
        uno = getattr(self, "uno", None)
        if uno is None:
            return
        if uno.done:
            self._options = ["再来一局"]
            self._show_options(["再来一局"])
            self.hint.setText("这局完了——点「再来一局」，或者返回。")
            return
        opts = uno.playable_labels()[:3]
        labels = [t for _i, t in opts]
        labels.append("摸一张")
        self._options = [("card", i) for _i, _t in opts] + [("draw", 0)]
        for k, btn in enumerate(self.opt_btns):
            text = labels[k] if k < len(labels) else ""
            btn.setVisible(bool(text))
            btn.setText(text)
            btn.setEnabled(bool(text))
        self.opt_host.setVisible(True)
        self.input.setVisible(True)          # 打字也能出（红5 / 摸一张）
        self.send_btn.setVisible(True)
        self.voice_btn.setVisible(True)
        self.input.setPlaceholderText("也可以打字：红5 / 摸一张 / 手牌 / 再来")
        self.hint.setText("轮到你了——点一张出，或者「摸一张」")
        self._scroll_log_bottom()

    @_safe
    def _uno_play(self, idx: int) -> None:
        uno = getattr(self, "uno", None)
        if uno is None or uno.done:
            return
        text = uno.play(int(idx))
        self._append("泡泡", text)
        self._voice(text.splitlines()[0])
        self._append("泡泡", uno.render())
        self._uno_buttons()

    @_safe
    def _uno_draw(self) -> None:
        uno = getattr(self, "uno", None)
        if uno is None or uno.done:
            return
        text = uno.draw_turn()
        self._append("泡泡", text)
        self._voice(text.splitlines()[0])
        self._append("泡泡", uno.my_hand())
        self._uno_buttons()

    @_safe
    def _uno_move(self, text: str) -> None:
        uno = getattr(self, "uno", None)
        if uno is None:
            return
        self._append("老大", text)
        reply = uno.move(text)
        if reply:
            self._append("泡泡", reply)
            self._voice(reply.splitlines()[0])
        self._append("泡泡", uno.my_hand())
        self._uno_buttons()

    # ------------------------------------------------------------ 棋类
    @_safe
    def _board_move(self, text: str) -> None:''',
    "uno methods")

# _pick_option 里分派 UNO（按钮点的是索引或「摸一张」）
sub('''        opts = list(getattr(self, "_options", []) or [])
        if idx < 0 or idx >= len(opts) or not opts[idx]:
            return''',
    '''        opts = list(getattr(self, "_options", []) or [])
        if idx < 0 or idx >= len(opts) or not opts[idx]:
            return
        if self.kind == "uno":
            item = opts[idx]
            if isinstance(item, tuple) and item[0] == "card":
                self._uno_play(int(item[1]))
            elif isinstance(item, tuple) and item[0] == "draw":
                self._uno_draw()
            else:
                self._start_uno()       # 「再来一局」
            return''',
    "pick option uno")

# send()：kind == uno 走 _uno_move
sub('''        if self.kind in CARD:
            self._card_move(text)
            return''',
    '''        if self.kind == "uno":
            self._uno_move(text)
            return
        if self.kind in CARD:
            self._card_move(text)
            return''',
    "send uno")

# 输入框提示
sub('''        elif kind == "fish":
            self.input.setPlaceholderText("报点数：3 / 你有没有A / 手牌 / 再来")''',
    '''        elif kind == "fish":
            self.input.setPlaceholderText("报点数：3 / 你有没有A / 手牌 / 再来")
        elif kind == "uno":
            self.input.setPlaceholderText("点按钮出牌；也可以打「红5」「摸一张」「手牌」")''',
    "placeholder")

io.open(G, "w", encoding="utf-8").write(s)
print("uno wired")
