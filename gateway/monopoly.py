# -*- coding: utf-8 -*-
"""大富翁（桌宠版，4 人 / 32 格经典环）。

棋盘是 9×9 的方框，最外圈 32 格顺时针排：
    0 起点（右下角） → 沿底边往左走 → 8 监狱（左下角） → 沿左边往上 → 16 免费停车（左上角）
    → 沿顶边往右 → 24 进监狱（右上角） → 沿右边往下 → 回到起点。

规则（轻量版，砍掉了拍卖 / 抵押 / 自由交易）：
- 起始现金 1500，路过或停在起点 +200；
- 停在没人要的地上可以直接买（钱够的话）；停在自己地上、而且整组都是自己的，可以盖房子
  （空地 → 小屋 → 洋房 → 大厦，四级租金）；
- 停在别人的地上交租；整组都是他的、又没盖房子时租金翻倍；
- 机会 / 命运各 12 张；所得税交现金的 10%（至少 100）；
- 进监狱：挪到 8 号格、停一回合；
- 现金付不出来就破产出局，地产收回银行；
- 只剩一家、或者打满 20 轮按总资产排名，谁多谁赢。

状态机接口跟别的棋牌游戏一样：`roll()` / `act()` / `ai_act()` / `state()`。
"""
from __future__ import annotations

import random
import time

BOARD = 32
ROUNDS_MAX = 100
START_CASH = 1200
GO_BONUS = 200
JAIL_TILE = 8
GOJAIL_TILE = 24
TAX_RATE = 0.10
TAX_MIN = 100
JAIL_SKIP = 1
MAX_LEVEL = 3

# 颜色组：(底色, 名字)
GROUPS = {
    "brown": ("#8a5a3b", "老城"),
    "sky": ("#79c3e8", "江边"),
    "pink": ("#ec6ea8", "闹市"),
    "orange": ("#f0952a", "夜市"),
    "red": ("#e0473f", "城区"),
    "yellow": ("#f2c81e", "海景"),
    "green": ("#3aa757", "金融"),
    "blue": ("#2b5fb0", "云端"),
}


def _prop(i, name, group, price, rent, build):
    return {"i": i, "name": name, "kind": "prop", "group": group,
            "price": price, "rent": rent, "build": build}


# 32 格
TILES = [
    {"i": 0, "name": "起点", "kind": "go"},
    _prop(1, "老城巷", "brown", 60, [12, 60, 180, 540], 50),
    _prop(2, "旧货市场", "brown", 60, [12, 60, 180, 540], 50),
    {"i": 3, "name": "机会", "kind": "chance", "icon": "❓"},
    _prop(4, "江边路", "sky", 100, [20, 100, 300, 900], 50),
    _prop(5, "雨巷", "sky", 100, [20, 100, 300, 900], 50),
    _prop(6, "糖水铺", "sky", 120, [24, 120, 360, 1000], 50),
    {"i": 7, "name": "所得税", "kind": "tax", "icon": "💰"},
    {"i": 8, "name": "监狱", "kind": "jail"},
    _prop(9, "电影院", "pink", 140, [28, 140, 400, 1100], 100),
    _prop(10, "游乐场", "pink", 140, [28, 140, 400, 1100], 100),
    _prop(11, "冰室", "pink", 160, [32, 160, 440, 1200], 100),
    {"i": 12, "name": "机会", "kind": "chance", "icon": "❓"},
    _prop(13, "步行街", "orange", 180, [36, 180, 500, 1400], 100),
    _prop(14, "百货楼", "orange", 180, [36, 180, 500, 1400], 100),
    _prop(15, "夜市", "orange", 200, [40, 200, 600, 1500], 100),
    {"i": 16, "name": "免费停车", "kind": "free"},
    _prop(17, "电视台", "red", 220, [44, 220, 660, 1600], 150),
    _prop(18, "体育场", "red", 220, [44, 220, 660, 1600], 150),
    _prop(19, "写字楼", "red", 240, [48, 240, 720, 1700], 150),
    {"i": 20, "name": "命运", "kind": "fate", "icon": "❗"},
    _prop(21, "游艇码头", "yellow", 260, [52, 260, 780, 1950], 150),
    _prop(22, "海洋馆", "yellow", 260, [52, 260, 780, 1950], 150),
    _prop(23, "温泉乡", "yellow", 280, [56, 280, 840, 2000], 150),
    {"i": 24, "name": "进监狱", "kind": "gojail"},
    _prop(25, "金融街", "green", 300, [60, 300, 900, 2200], 200),
    _prop(26, "科技园", "green", 300, [60, 300, 900, 2200], 200),
    _prop(27, "机场", "green", 320, [64, 320, 960, 2300], 200),
    {"i": 28, "name": "命运", "kind": "fate", "icon": "❗"},
    _prop(29, "云端塔", "blue", 350, [70, 350, 1000, 2400], 200),
    _prop(30, "海湾别墅", "blue", 350, [70, 350, 1000, 2400], 200),
    _prop(31, "小岛", "blue", 400, [80, 400, 1200, 2800], 200),
]
assert len(TILES) == BOARD, len(TILES)

for _t in TILES:
    if _t["kind"] == "prop":
        assert _t["group"] in GROUPS

# 每组的格子
GROUP_TILES: dict[str, list[int]] = {}
for _t in TILES:
    if _t["kind"] == "prop":
        GROUP_TILES.setdefault(_t["group"], []).append(_t["i"])

SEATS = [
    {"name": "你", "color": "#d8343f"},
    {"name": "泡泡", "color": "#2f8fd6"},
    {"name": "路人甲", "color": "#3aa757"},
    {"name": "路人乙", "color": "#e0a11a"},
]
ORDER = [0, 1, 2, 3]          # 顺时针坐，从你先

CHANCE = [
    {"text": "捡到一只钱包，+150", "cash": 150},
    {"text": "手机屏幕摔了，-120", "cash": -120},
    {"text": "股票小赚一笔，+300", "cash": 300},
    {"text": "请客吃饭，-200", "cash": -200},
    {"text": "回起点重新出发", "move_to": 0},
    {"text": "搭顺风车去免费停车", "move_to": 16},
    {"text": "乱闯马路被抓，进监狱", "jail": True},
    {"text": "中了个小奖，+500", "cash": 500},
    {"text": "被贴罚单，-80", "cash": -80},
    {"text": "往前进 3 格", "move": 3},
    {"text": "往后退 2 格", "move": -2},
    {"text": "手里的免检卡，留着坐牢时用", "getout": True},
]

FATE = [
    {"text": "房子涨租了，+250", "cash": 250},
    {"text": "水管爆了，-180", "cash": -180},
    {"text": "收到一笔房租，+400", "cash": 400},
    {"text": "生病住院，-150", "cash": -150},
    {"text": "直接回起点", "move_to": 0},
    {"text": "被约谈，进监狱", "jail": True},
    {"text": "退税，+220", "cash": 220},
    {"text": "朋友借钱不还，-100", "cash": -100},
    {"text": "旧货卖了个好价，+180", "cash": 180},
    {"text": "前进 2 格", "move": 2},
    {"text": "倒着走 3 格", "move": -3},
    {"text": "捡到一张免检卡", "getout": True},
]


def tile_desc(t: dict, owner: int | None = None, level: int = 0,
              rent_now: int = 0) -> str:
    """这个格子是干嘛的（点格子时弹出来的那段话）。"""
    kind = t.get("kind")
    if kind == "go":
        return "起点。每次路过或停在这儿，领 %d 元。" % GO_BONUS
    if kind == "jail":
        return ("监狱。路过只是探监，不花钱；被关进来的话停一回合，"
                "掷出双数可以提前出来。")
    if kind == "free":
        return "免费停车。什么都不发生，歇一脚。"
    if kind == "gojail":
        return "进监狱。被送进监狱，停一回合。"
    if kind == "tax":
        return "所得税。交现金的 %d%%（至少 %d 元）。" % (int(TAX_RATE * 100), TAX_MIN)
    if kind == "chance":
        return "机会。抽一张卡：可能送钱、扣钱、前进后退、甚至被关进去。"
    if kind == "fate":
        return "命运。抽一张卡：可能是好事也可能是坏事，看运气。"
    if kind == "prop":
        gname = GROUPS.get(t.get("group"), ("", "?"))[1]
        lines = ["%s 组地产，地价 %d 元。" % (gname, t["price"])]
        if owner is None:
            lines.append("还没人买。停在这格可以买下它。")
        else:
            lines.append("现在是 %s 的。" % SEATS[owner]["name"])
            if level:
                lines.append("已经盖到第 %d 级，租金 %d 元。" % (level, rent_now))
                lines.append("空地 %d / 小屋 %d / 洋房 %d / 大厦 %d。"
                             % (t["rent"][0], t["rent"][1], t["rent"][2], t["rent"][3]))
            else:
                lines.append("没盖房子，现在租金 %d 元。" % rent_now)
                lines.append("盖一次房子 %d 元。" % t["build"])
        return "\n".join(lines)
    return ""


def _path(frm: int, to: int) -> list[int]:
    """从 frm 走到 to（顺时针），返回经过的格子（不含 frm，含 to）。"""
    out = []
    p = frm
    for _ in range(BOARD + 1):
        p = (p + 1) % BOARD
        out.append(p)
        if p == to:
            return out
    return out


class Monopoly:
    def __init__(self):
        self.start()

    # ---------- 生命周期 ----------
    def start(self) -> None:
        self.players = [{"seat": s, "name": SEATS[s]["name"], "color": SEATS[s]["color"],
                         "cash": START_CASH, "pos": 0, "props": {}, "jail": 0,
                         "getout": 0, "out": False}
                        for s in range(4)]
        self.turn = random.choice(ORDER)      # 谁先手随机
        self.dice = [0, 0]
        self.phase = "roll"            # roll | decide | none | done
        self.pending: dict | None = None
        self.winner = -1
        self.rounds = 0
        self.rolling = False
        self.roll_seq = 0
        self.doubles = 0
        self.anims: list[dict] = []
        self._anim_id = 0
        self.last_card = ""
        self.log: list[str] = ["大富翁：掷骰子走格子，买地盖房收租，破产就出局，"
                               "打满 20 轮按总资产排名，或者把别人全熬破产就赢。"]
        self.last_move = ""
        self._turn_anims: list[dict] = []

    # ---------- 存档 ----------
    def to_dict(self) -> dict:
        return {
            "players": [{"cash": int(p["cash"]), "pos": int(p["pos"]),
                         "props": {str(k): int(v) for k, v in p["props"].items()},
                         "jail": int(p["jail"]), "getout": int(p["getout"]),
                         "out": bool(p["out"])} for p in self.players],
            "turn": int(self.turn), "rounds": int(self.rounds),
            "winner": int(self.winner), "log": list(self.log[-40:]),
            "at": time.time(),
        }

    def load_dict(self, d: dict) -> None:
        d = d or {}
        self.start()
        for i, src in enumerate((d.get("players") or [])[:4]):
            p = self.players[i]
            p["cash"] = max(0, int(src.get("cash", p["cash"])))
            p["pos"] = int(src.get("pos", 0)) % BOARD
            props = {}
            for k, v in (src.get("props") or {}).items():
                try:
                    ti = int(k)
                except (TypeError, ValueError):
                    continue
                if 0 <= ti < BOARD and TILES[ti]["kind"] == "prop":
                    props[ti] = max(0, min(MAX_LEVEL, int(v)))
            p["props"] = props
            p["jail"] = max(0, int(src.get("jail", 0)))
            p["getout"] = max(0, int(src.get("getout", 0)))
            p["out"] = bool(src.get("out", False))
        self.turn = max(0, min(3, int(d.get("turn", 0))))
        self.rounds = max(0, int(d.get("rounds", 0)))
        self.winner = int(d.get("winner", -1))
        self.phase = "roll" if self.winner < 0 else "done"
        self.dice = [0, 0]
        self.log = [str(x) for x in (d.get("log") or [])][-40:] or self.log
        if self.players[self.turn]["out"]:
            self.turn = 0

    # ---------- 小工具 ----------
    def p(self, seat: int) -> dict:
        return self.players[seat]

    def tile(self, i: int) -> dict:
        return TILES[i % BOARD]

    def owner_of(self, tile_i: int) -> int | None:
        for s in range(4):
            if tile_i in self.p(s)["props"]:
                return s
        return None

    def level_of(self, tile_i: int) -> int:
        for s in range(4):
            if tile_i in self.p(s)["props"]:
                return self.p(s)["props"][tile_i]
        return -1

    def group_owned(self, seat: int, group: str) -> int:
        """这一组里他占了几块。"""
        return sum(1 for i in GROUP_TILES.get(group, []) if i in self.p(seat)["props"])

    def group_complete(self, seat: int, group: str) -> bool:
        tiles = GROUP_TILES.get(group, [])
        return bool(tiles) and all(i in self.p(seat)["props"] for i in tiles)

    def rent_of(self, tile_i: int) -> int:
        t = TILES[tile_i]
        lv = max(0, self.level_of(tile_i))
        base = t["rent"][min(lv, MAX_LEVEL)]
        own = self.owner_of(tile_i)
        if own is not None and lv == 0 and self.group_complete(own, t["group"]):
            base *= 2
        return base

    def assets(self, seat: int) -> int:
        p = self.p(seat)
        v = p["cash"]
        for i, lv in p["props"].items():
            v += TILES[i]["price"] + TILES[i]["build"] * lv
        return v

    def alive(self) -> list[int]:
        return [s for s in range(4) if not self.p(s)["out"]]

    # ---------- 回合 ----------
    def roll(self) -> list[dict]:
        """掷骰子并走。返回动画段（可能为空：比如坐牢）。"""
        if self.phase != "roll":
            return []
        seat = self.turn
        p = self.p(seat)
        if p["out"]:
            self._next()
            return []
        self.dice = [random.randint(1, 6), random.randint(1, 6)]
        self.roll_seq += 1
        total = self.dice[0] + self.dice[1]
        self.log.append("%s 掷出 %d + %d = %d。"
                        % (p["name"], self.dice[0], self.dice[1], total))
        anims = []

        if p["jail"] > 0:
            if self.dice[0] == self.dice[1]:
                p["jail"] = 0
                self.log.append("%s 掷出双数，出狱了。" % p["name"])
            else:
                p["jail"] = max(0, p["jail"] - 1)
                self.log.append("%s 还在监狱里，这回合过了。" % p["name"])
                self.phase = "none"
                return []

        frm = p["pos"]
        to = (frm + total) % BOARD
        passed_go = (frm + total) >= BOARD
        p["pos"] = to
        if passed_go:
            p["cash"] += GO_BONUS
            self.log.append("%s 路过起点，+%d。" % (p["name"], GO_BONUS))
        anims.append({"id": self._anim_id + 1, "seat": seat, "dice": list(self.dice),
                      "steps": _path(frm, to), "passed_go": passed_go})
        self._anim_id += 1
        self.anims = (self.anims + anims)[-8:]      # 让前端一格一格播
        self._turn_anims = list(anims)              # 这一轮的全部动画（含卡片带走的那段）

        self._resolve(seat, to)
        return self._turn_anims

    def _resolve(self, seat: int, tile_i: int) -> None:
        p = self.p(seat)
        t = TILES[tile_i]
        kind = t["kind"]
        self.pending = None

        if kind == "go":
            p["cash"] += GO_BONUS
            self.log.append("%s 停在起点，再拿 %d。" % (p["name"], GO_BONUS))
            self.phase = "none"
        elif kind == "free":
            self.log.append("%s 停在免费停车，啥事没有。" % p["name"])
            self.phase = "none"
        elif kind == "jail":
            self.log.append("%s 只是路过监狱，探个监。" % p["name"])
            self.phase = "none"
        elif kind == "gojail":
            p["pos"] = JAIL_TILE
            p["jail"] = JAIL_SKIP
            self.log.append("%s 被关进去了，停一回合。" % p["name"])
            self.phase = "none"
        elif kind == "tax":
            amount = max(TAX_MIN, int(p["cash"] * TAX_RATE))
            self._pay(seat, amount, None)
            self.log.append("%s 交所得税 %d。" % (p["name"], amount))
            self.phase = "none"
        elif kind in ("chance", "fate"):
            self._draw_card(seat, kind)
        elif kind == "prop":
            own = self.owner_of(tile_i)
            if own is None:
                if p["cash"] >= t["price"]:
                    self.pending = {"kind": "buy", "tile": tile_i}
                    self.phase = "decide"
                    return
                self.log.append("%s 想买 %s，钱不够。" % (p["name"], t["name"]))
                self.phase = "none"
            elif own == seat:
                if p["props"][tile_i] < MAX_LEVEL and p["cash"] >= t["build"]:
                    self.pending = {"kind": "build", "tile": tile_i}
                    self.phase = "decide"
                    return
                self.log.append("%s 回到自己的 %s。" % (p["name"], t["name"]))
                self.phase = "none"
            else:
                rent = self.rent_of(tile_i)
                self._pay(seat, rent, own)
                self.log.append("%s 踩到 %s 的 %s，交租 %d。"
                                % (p["name"], SEATS[own]["name"], t["name"], rent))
                self.phase = "none"

    def _draw_card(self, seat: int, kind: str) -> None:
        pool = CHANCE if kind == "chance" else FATE
        card = random.choice(pool)
        p = self.p(seat)
        self.last_card = "%s：%s" % ("机会" if kind == "chance" else "命运", card["text"])
        self.log.append("%s 抽到%s" % (p["name"], self.last_card))
        if card.get("cash"):
            if card["cash"] > 0:
                p["cash"] += card["cash"]
            else:
                self._pay(seat, -card["cash"], None)
        if card.get("getout"):
            p["getout"] += 1
        if card.get("jail"):
            p["pos"] = JAIL_TILE
            p["jail"] = JAIL_SKIP
            self.log.append("%s 被关进去了，停一回合。" % p["name"])
        if card.get("move_to") is not None:
            to = int(card["move_to"])
            frm = p["pos"]
            steps = _path(frm, to)
            p["pos"] = to
            # 起点那 200 元交给 _resolve_nested 的 "go" 分支统一发，
            # 这里再加一次就变成 +400 了（2026-12-09 修）
            anim = {"id": self._anim_id + 1, "seat": seat, "dice": list(self.dice),
                    "steps": steps, "passed_go": False, "card": True}
            self._anim_id += 1
            self.anims = (self.anims + [anim])[-8:]
            self._turn_anims.append(anim)
            self._resolve_nested(seat, to)
            return
        if card.get("move"):
            step = int(card["move"])
            frm = p["pos"]
            to = (frm + step) % BOARD
            steps = []
            pcur = frm
            for _ in range(abs(step)):
                pcur = (pcur + (1 if step > 0 else -1)) % BOARD
                steps.append(pcur)
            p["pos"] = to
            anim2 = {"id": self._anim_id + 1, "seat": seat, "dice": list(self.dice),
                     "steps": steps, "passed_go": False, "card": True}
            self._anim_id += 1
            self.anims = (self.anims + [anim2])[-8:]
            self._turn_anims.append(anim2)
            self._resolve_nested(seat, to)
            return
        self.phase = "none"

    def _resolve_nested(self, seat: int, tile_i: int) -> None:
        """卡片让棋子又动了：再结算一次落点（但别再抽卡片套娃）。"""
        t = TILES[tile_i]
        kind = t["kind"]
        p = self.p(seat)
        self.pending = None
        if kind == "prop":
            own = self.owner_of(tile_i)
            if own is None:
                if p["cash"] >= t["price"]:
                    self.pending = {"kind": "buy", "tile": tile_i}
                    self.phase = "decide"
                    return
                self.phase = "none"
            elif own == seat:
                self.phase = "none"
            else:
                rent = self.rent_of(tile_i)
                self._pay(seat, rent, own)
                self.log.append("%s 踩到 %s 的 %s，交租 %d。"
                                % (p["name"], SEATS[own]["name"], t["name"], rent))
                self.phase = "none"
            return
        if kind == "tax":
            amount = max(TAX_MIN, int(p["cash"] * TAX_RATE))
            self._pay(seat, amount, None)
            self.log.append("%s 交所得税 %d。" % (p["name"], amount))
        elif kind == "gojail":
            p["pos"] = JAIL_TILE
            p["jail"] = JAIL_SKIP
            self.log.append("%s 被关进去了。" % p["name"])
        elif kind == "go":
            p["cash"] += GO_BONUS
        self.phase = "none"

    def _pay(self, seat: int, amount: int, to: int | None) -> int:
        """付钱；付不起就把地卖了、还不够就破产。返回实际付出去的。"""
        p = self.p(seat)
        amount = max(0, int(amount))
        if p["cash"] >= amount:
            p["cash"] -= amount
            if to is not None:
                self.p(to)["cash"] += amount
            return amount
        # 现金不够：先把地卖掉（原价回收，房子按半价）
        need = amount - p["cash"]
        for i in sorted(p["props"], key=lambda k: TILES[k]["price"], reverse=True):
            if need <= 0:
                break
            t = TILES[i]
            got = t["price"] + t["build"] * p["props"][i] // 2
            del p["props"][i]
            p["cash"] += got
            need -= got
            self.log.append("%s 抵掉 %s，拿回 %d。" % (p["name"], t["name"], got))
        paid = min(amount, p["cash"])
        p["cash"] -= paid
        if to is not None:
            self.p(to)["cash"] += paid
        if p["cash"] <= 0 and paid < amount:
            p["cash"] = 0
            p["out"] = True
            for i in list(p["props"]):
                del p["props"][i]
            self.log.append("%s 破产出局。" % p["name"])
        return paid

    def _next(self) -> None:
        """换下一位；转回第一个人的时候算过了一轮。"""
        self.pending = None
        start_idx = ORDER.index(self.turn)
        for k in range(1, 5):
            nxt = ORDER[(start_idx + k) % 4]
            if not self.p(nxt)["out"]:
                self.turn = nxt
                break
        if ORDER.index(self.turn) <= start_idx:
            self.rounds += 1
        self.phase = "roll"
        self._check_end()

    def end_turn(self) -> None:
        """这回合结束了（没双数就换人）。"""
        self._next()

    def _check_end(self) -> None:
        alive = self.alive()
        if len(alive) <= 1:
            self.winner = alive[0] if alive else -1
            self.phase = "done"
            if self.winner >= 0:
                self.log.append("%s 把别人全熬破产了，赢！" % self.p(self.winner)["name"])
            return
        if self.rounds >= ROUNDS_MAX:
            best = max(alive, key=lambda s: self.assets(s))
            self.winner = best
            self.phase = "done"
            self.log.append("打满 %d 轮，%s 总资产最高，赢！"
                            % (ROUNDS_MAX, self.p(best)["name"]))

    # ---------- 决策 ----------
    def acts(self, seat: int | None = None) -> list[str]:
        seat = self.turn if seat is None else seat
        if self.phase == "roll" and seat == self.turn:
            return ["roll"]
        if self.phase == "decide" and seat == self.turn and self.pending:
            kind = self.pending["kind"]
            return ["buy", "pass"] if kind == "buy" else ["build", "pass"]
        return []

    def act(self, act: str) -> dict | None:
        if self.phase not in ("roll", "decide"):
            return None
        seat = self.turn
        p = self.p(seat)
        if act == "roll":
            if self.phase != "roll":
                return None
            anims = self.roll()
            self.last_move = "roll"
            return {"act": "roll", "anims": anims, "dice": list(self.dice)}
        if not self.pending:
            return None
        tile_i = self.pending["tile"]
        t = TILES[tile_i]
        if act == "buy" and self.pending["kind"] == "buy":
            if p["cash"] < t["price"]:
                return None
            p["cash"] -= t["price"]
            p["props"][tile_i] = 0
            self.log.append("%s 买下 %s（%d），还剩 %d。"
                            % (p["name"], t["name"], t["price"], p["cash"]))
            self.pending = None
            self.phase = "none"
            self.last_move = "buy"
            return {"act": "buy", "tile": tile_i}
        if act == "build" and self.pending["kind"] == "build":
            if p["cash"] < t["build"] or tile_i not in p["props"]:
                return None
            p["cash"] -= t["build"]
            p["props"][tile_i] = min(MAX_LEVEL, p["props"][tile_i] + 1)
            self.log.append("%s 把 %s 盖到第 %d 级（- %d）。"
                            % (p["name"], t["name"], p["props"][tile_i], t["build"]))
            self.pending = None
            self.phase = "none"
            self.last_move = "build"
            return {"act": "build", "tile": tile_i}
        if act == "pass":
            if self.pending["kind"] == "buy":
                self.log.append("%s 没买 %s。" % (p["name"], t["name"]))
            else:
                self.log.append("%s 没继续盖 %s。" % (p["name"], t["name"]))
            self.pending = None
            self.phase = "none"
            self.last_move = "pass"
            return {"act": "pass"}
        return None

    def ai_act(self, seat: int | None = None) -> str:
        seat = self.turn if seat is None else seat
        if self.phase != "decide" or not self.pending:
            return "roll"
        p = self.p(seat)
        t = TILES[self.pending["tile"]]
        if self.pending["kind"] == "buy":
            rest = p["cash"] - t["price"]
            if rest < 80:
                return "pass"
            # 凑整组、或者地价便宜，就买
            near = self.group_owned(seat, t["group"]) == len(GROUP_TILES[t["group"]]) - 1
            if near and rest >= 150:
                return "buy"
            if t["price"] <= 200 and rest >= 200:
                return "buy"
            if rest >= 400:
                return "buy"
            return "pass"
        # 盖房
        if p["cash"] - t["build"] >= 350:
            return "build"
        return "pass"

    # ---------- 输出 ----------
    def state(self) -> dict:
        seat = self.turn
        cur = self.p(seat)
        if self.phase == "done":
            hint = "%s 赢了！" % self.p(self.winner)["name"] if self.winner >= 0 else "结束了"
        elif self.phase == "roll" and seat == 0:
            hint = "轮到你了：掷骰子"
        elif self.phase == "decide" and seat == 0:
            hint = ("买下 %s 吗？" % TILES[self.pending["tile"]]["name"]) \
                if self.pending and self.pending["kind"] == "buy" \
                else "要盖房子吗？"
        elif self.phase == "none":
            hint = "这回合过"
        else:
            hint = "等 %s 掷骰…" % cur["name"]
        return {
            "game": "monopoly",
            "board": BOARD,
            "phase": self.phase,
            "turn": self.turn,
            "dice": list(self.dice),
            "rolling": self.rolling,
            "roll_seq": self.roll_seq,
            "winner": self.winner,
            "rounds": self.rounds,
            "rounds_max": ROUNDS_MAX,
            "pending": self.pending,
            "players": [{"seat": s, "name": SEATS[s]["name"], "color": SEATS[s]["color"],
                         "cash": self.p(s)["cash"], "pos": self.p(s)["pos"],
                         "jail": self.p(s)["jail"], "getout": self.p(s)["getout"],
                         "out": self.p(s)["out"],
                         "properties": len(self.p(s)["props"]),
                         "props": [{"i": i, "level": lv, "name": TILES[i]["name"],
                                    "group": TILES[i]["group"],
                                    "rent": self.rent_of(i)}
                                   for i, lv in sorted(self.p(s)["props"].items())],
                         "assets": self.assets(s) if not self.p(s)["out"] else 0}
                        for s in range(4)],
            "tiles": [dict(t, owner=self.owner_of(t["i"]), level=self.level_of(t["i"]),
                           rent_now=(self.rent_of(t["i"]) if t["kind"] == "prop"
                                     and self.owner_of(t["i"]) is not None else 0),
                           desc=tile_desc(t, self.owner_of(t["i"]),
                                          max(0, self.level_of(t["i"])),
                                          self.rent_of(t["i"])
                                          if t["kind"] == "prop" else 0))
                      for t in TILES],
            "groups": {k: list(v) for k, v in GROUP_TILES.items()},
            "group_meta": {k: {"color": v[0], "name": v[1]} for k, v in GROUPS.items()},
            "acts": self.acts(seat),
            "anims": list(self.anims),
            "log": list(self.log[-16:]),
            "log_seq": len(self.log),
            "last_card": self.last_card,
            "order": list(ORDER),
            "hint": hint,
        }
