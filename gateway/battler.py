# -*- coding: utf-8 -*-
"""合作打怪 v2（2026-12-02）：普攻/选目标/奶队友/速度加成/道具/协作技/随机事件/波间回血。

规则：
- 6 职业 = 6 属性，克制环 火→草→风→雷→水→岩→火（1.5 / 0.7 / 同属性 0.9）；
- 属性 HP/ATK/SPD/CRIT；速度排序，先手伤害 +20%，怪最后一个行动伤害 -20%（只怪）；
- 每波开始 2 选 1 技能（前三波），第 4 波 BOSS 不再选；
- 普攻人人有（basic），奶只能奶队友；
- 协作技按两人职业缺口生成，冷却 3 回合；
- 道具：回血药 / 攻击药 / 复活符，可从清波奖励拿到；
- 每回合 10% 随机事件：补给箱 / 她的歪招 / 怪被嘲讽。
"""
from __future__ import annotations

import random

ELEMENTS = ["fire", "grass", "wind", "thunder", "water", "rock"]
ELEM_CN = {"fire": "火", "grass": "草", "wind": "风", "thunder": "雷", "water": "水", "rock": "岩"}
BEAT = {"fire": "grass", "grass": "wind", "wind": "thunder",
        "thunder": "water", "water": "rock", "rock": "fire"}

CLASSES = {
    "fire": {"name": "火·狂战", "elem": "fire", "hp": 100, "atk": 14, "spd": 10, "crit": 6,
             "passive": "血越少攻越高（最多 +30%）",
             "skills": ["flame_slash", "double_hit", "burn", "charge", "ember_guard"]},
    "water": {"name": "水·药师", "elem": "water", "hp": 108, "atk": 10, "spd": 9, "crit": 5,
              "passive": "治疗溢出转护盾",
              "skills": ["heal_spring", "water_veil", "tide", "purify", "mist"]},
    "grass": {"name": "草·守林", "elem": "grass", "hp": 115, "atk": 10, "spd": 8, "crit": 5,
              "passive": "挨打回能（每 3 次清一次 CD）",
              "skills": ["vine_bind", "bark", "drain", "spore", "root"]},
    "thunder": {"name": "雷·刺客", "elem": "thunder", "hp": 92, "atk": 13, "spd": 13, "crit": 10,
                "passive": "先手时暴击 +10%",
                "skills": ["bolt", "paralyze", "chain", "blink", "spark"]},
    "rock": {"name": "岩·守卫", "elem": "rock", "hp": 125, "atk": 9, "spd": 7, "crit": 4,
             "passive": "每波开局有护盾",
             "skills": ["taunt", "quake", "stone_wall", "bulwark", "shard"]},
    "wind": {"name": "风·游侠", "elem": "wind", "hp": 98, "atk": 12, "spd": 12, "crit": 8,
             "passive": "队友暴击时你回能",
             "skills": ["tailwind", "inspire", "cleanse", "gust", "feather"]},
}

SKILLS = {
    "basic": {"name": "普攻", "kind": "attack", "mult": 1.0, "cd": 0, "desc": "普通攻击"},
    "flame_slash": {"name": "烈焰斩", "kind": "attack", "mult": 1.5, "cd": 1, "desc": "单体高伤"},
    "double_hit": {"name": "连击", "kind": "attack", "mult": 0.85, "hits": 2, "cd": 1, "desc": "两段"},
    "burn": {"name": "燃烧", "kind": "attack", "mult": 1.1, "dot": 1, "cd": 2, "desc": "附带灼烧（火系大招会引爆）"},
    "charge": {"name": "蓄力", "kind": "buff", "buff": "atk_up", "cd": 2, "desc": "下次伤害 +60%（火系大招吃满）"},
    "ember_guard": {"name": "余烬护体", "kind": "shield", "mult": 0.33, "cd": 1, "desc": "自身护盾"},
    "heal_spring": {"name": "治愈之泉", "kind": "heal", "mult": 1.2, "cd": 1, "desc": "奶队友"},
    "water_veil": {"name": "水幕", "kind": "shield", "mult": 0.39, "cd": 1, "desc": "给队友护盾"},
    "tide": {"name": "潮汐", "kind": "heal_attack", "mult": 0.6, "cd": 2, "desc": "奶 + 小伤害"},
    "purify": {"name": "净化", "kind": "cleanse", "cd": 2, "desc": "清除异常"},
    "mist": {"name": "迷雾", "kind": "buff", "buff": "dodge", "cd": 2, "desc": "一回合闪避 +30%"},
    "vine_bind": {"name": "藤蔓束缚", "kind": "cc", "cd": 2, "desc": "定身一回合"},
    "bark": {"name": "树皮", "kind": "shield", "mult": 0.45, "cd": 1, "desc": "自身减伤"},
    "drain": {"name": "吸取", "kind": "attack", "mult": 1.0, "leech": 0.5, "cd": 1, "desc": "吸血"},
    "spore": {"name": "孢子", "kind": "debuff", "debuff": "slow", "cd": 2, "desc": "降速"},
    "root": {"name": "生根", "kind": "heal", "mult": 0.8, "cd": 2, "desc": "自愈"},
    "bolt": {"name": "闪电突袭", "kind": "attack", "mult": 1.4, "cd": 1, "desc": "先制"},
    "paralyze": {"name": "麻痹", "kind": "debuff", "debuff": "slow", "cd": 1, "desc": "降速"},
    "chain": {"name": "连锁", "kind": "attack", "mult": 0.8, "aoe": 1, "cd": 2, "desc": "打全部"},
    "blink": {"name": "闪现", "kind": "buff", "buff": "dodge", "cd": 1, "desc": "闪避 +30%"},
    "spark": {"name": "电花", "kind": "attack", "mult": 1.15, "cd": 1, "desc": "低耗"},
    "taunt": {"name": "嘲讽", "kind": "taunt", "cd": 2, "desc": "怪下回合只打我"},
    "quake": {"name": "地裂", "kind": "attack", "mult": 0.7, "aoe": 1, "cd": 2, "desc": "群伤"},
    "stone_wall": {"name": "岩壁", "kind": "shield", "mult": 0.33, "team": 1, "cd": 2, "desc": "全队护盾"},
    "bulwark": {"name": "壁垒", "kind": "shield", "mult": 0.52, "cd": 1, "desc": "自身大盾"},
    "shard": {"name": "碎岩", "kind": "attack", "mult": 1.2, "cd": 1, "desc": "低耗"},
    "tailwind": {"name": "顺风", "kind": "buff", "buff": "spd_up", "team": 1, "cd": 2, "desc": "全队加速"},
    "inspire": {"name": "鼓舞", "kind": "buff", "buff": "atk_up", "team": 1, "cd": 2, "desc": "全队增伤"},
    "cleanse": {"name": "清风", "kind": "cleanse", "team": 1, "cd": 2, "desc": "全队净化"},
    "gust": {"name": "疾风", "kind": "attack", "mult": 1.15, "cd": 1, "desc": "低耗"},
    "feather": {"name": "羽毛", "kind": "heal", "mult": 0.7, "cd": 1, "desc": "小奶"},
}

# ---------------------------------------------------------------------------
# 大招（第一轮第 4 波 BOSS 打完二选一，代表这个职业的两条流派）
# 每个职业两个；只能选一个；CD 长（5~6 回合），可以用点数升级（最多 5 级）。
# 设计上都和本职业的普通技能有配合：灼烧引爆、蓄力吃满、闪现刷新、嘲讽延长……
# ---------------------------------------------------------------------------
ULTIMATES = {
    "fire": [
        {"id": "fire_ult_inferno", "name": "焚天·烬灭", "kind": "attack", "ult": 1,
         "mult": 3.4, "cd": 5, "maxlv": 5,
         "desc": "单体爆发；身上有蓄力/增伤时全部吃满，目标灼烧则引爆（额外 50%）",
         "fx": "inferno"},
        {"id": "fire_ult_warband", "name": "不灭·战魂", "kind": "buff", "ult": 1,
         "cd": 6, "maxlv": 5,
         "desc": "3 回合攻击 +45%、伤害吸血 30%；期间倒地会免死一次",
         "fx": "warband"},
    ],
    "water": [
        {"id": "water_ult_tide", "name": "潮生·万象", "kind": "heal", "ult": 1,
         "cd": 5, "maxlv": 5,
         "desc": "全队回 40% 生命，净化并加 20% 盾；血越少治疗越高",
         "fx": "tide_all"},
        {"id": "water_ult_abyss", "name": "深渊·回响", "kind": "attack", "ult": 1,
         "mult": 1.9, "aoe": 1, "cd": 5, "maxlv": 5,
         "desc": "全场伤害并治疗全队；命中越多，治疗越高",
         "fx": "abyss"},
    ],
    "grass": [
        {"id": "grass_ult_forest", "name": "万木·回春", "kind": "heal", "ult": 1,
         "cd": 6, "maxlv": 5,
         "desc": "全队持续回复 3 回合，清除异常并加护盾",
         "fx": "forest"},
        {"id": "grass_ult_thorns", "name": "荆棘·王座", "kind": "shield", "ult": 1,
         "cd": 5, "maxlv": 5,
         "desc": "嘲讽全场 2 回合，反弹 50% 伤害，并大幅自愈",
         "fx": "thorns"},
    ],
    "thunder": [
        {"id": "thunder_ult_raijin", "name": "雷神·天罚", "kind": "attack", "ult": 1,
         "mult": 4.0, "cd": 5, "maxlv": 5,
         "desc": "必中必暴的单体一击；先手额外 +30%，并刷新闪现",
         "fx": "raijin"},
        {"id": "thunder_ult_prison", "name": "万雷·天牢", "kind": "attack", "ult": 1,
         "mult": 2.2, "aoe": 1, "cd": 6, "maxlv": 5,
         "desc": "全场雷击并定身 1 回合，自身获得闪避",
         "fx": "prison"},
    ],
    "rock": [
        {"id": "rock_ult_landslide", "name": "山崩·地裂", "kind": "attack", "ult": 1,
         "mult": 2.5, "aoe": 1, "cd": 5, "maxlv": 5,
         "desc": "消耗当前护盾追加伤害，全场击晕 1 回合",
         "fx": "landslide"},
        {"id": "rock_ult_fortress", "name": "不动·如山", "kind": "shield", "ult": 1,
         "cd": 6, "maxlv": 5,
         "desc": "全队大盾 + 2 回合减伤 50%，并强制怪只打你",
         "fx": "fortress"},
    ],
    "wind": [
        {"id": "wind_ult_blades", "name": "千刃·疾风", "kind": "attack", "ult": 1,
         "mult": 0.85, "hits": 5, "cd": 5, "maxlv": 5,
         "desc": "五段随机斩击，每段暴击率 +20%，命中越多越痛",
         "fx": "blades"},
        {"id": "wind_ult_anthem", "name": "风之·诗篇", "kind": "buff", "ult": 1,
         "team": 1, "cd": 6, "maxlv": 5,
         "desc": "全队 3 回合攻/速/暴提升，并立即再普攻一次",
         "fx": "anthem"},
    ],
}

# 所有大招 id -> 定义
ULT_INDEX = {u["id"]: dict(u, cls=cls) for cls, arr in ULTIMATES.items() for u in arr}

# 合击：两个人同一回合都放协作技时触发。每个组合（含同职业）都不一样。
# aoe/hit/heal/shield/buff/regen/stun/cleanse/dodge/extra 这些键由 _combo_resolve 处理。
COMBO_EFFECTS = {
    ("fire", "fire"): {"name": "双炎·烬灭", "desc": "全场爆燃并附加灼烧，全队攻击提升",
                       "aoe": 2.4, "burn": 2, "buff": {"atk": 0.25, "turns": 2}},
    ("fire", "water"): {"name": "蒸云·爆", "desc": "蒸汽爆炸重创全场，同时治疗并净化全队",
                        "aoe": 2.6, "heal": 0.15, "cleanse": 1},
    ("fire", "grass"): {"name": "燎原·生", "desc": "野火燎原并点燃所有敌人，全队持续回血",
                        "aoe": 1.7, "burn": 2, "regen": {"pct": 0.07, "turns": 2}},
    ("fire", "thunder"): {"name": "雷火·轰", "desc": "雷火贯穿单体，造成巨额伤害并击晕",
                          "hit": 4.6, "stun": 1},
    ("fire", "rock"): {"name": "熔岩·壁垒", "desc": "岩浆护住全队，同时灼烧全场",
                       "shield": 0.25, "aoe": 1.8, "burn": 1},
    ("fire", "wind"): {"name": "风火·轮", "desc": "六段风火连斩，全队速度提升",
                       "hits": 6, "hit": 0.8, "buff": {"spd": 0.25, "turns": 2}},
    ("water", "water"): {"name": "双潮·涌", "desc": "双潮叠加，全队大幅回血并获护盾",
                         "heal": 0.35, "shield": 0.2},
    ("water", "grass"): {"name": "生生·不息", "desc": "生命之潮，全队回血、净化并持续回复",
                         "heal": 0.25, "cleanse": 1, "regen": {"pct": 0.08, "turns": 3}},
    ("water", "thunder"): {"name": "雷雨·暴", "desc": "雷暴雨轰击全场，雨水回复全队",
                           "aoe": 2.2, "heal": 0.2},
    ("water", "rock"): {"name": "温泉·固", "desc": "温泉护体，全队获得厚盾并回血",
                        "shield": 0.3, "heal": 0.2},
    ("water", "wind"): {"name": "雾雨·行", "desc": "雾雨掩护全队，回血、净化并提升闪避",
                        "heal": 0.15, "cleanse": 1, "dodge": 1},
    ("grass", "grass"): {"name": "林海·葬", "desc": "林海吞没全场，并让全队持续回血",
                         "aoe": 2.0, "regen": {"pct": 0.07, "turns": 2}},
    ("grass", "thunder"): {"name": "雷木·生", "desc": "雷击木生，重创全场并回复全队、定身",
                           "aoe": 1.8, "heal": 0.25, "stun": 1},
    ("grass", "rock"): {"name": "山森·守", "desc": "山林结界，全队厚盾并持续回血",
                        "shield": 0.35, "regen": {"pct": 0.08, "turns": 2}},
    ("grass", "wind"): {"name": "风林·舞", "desc": "风林起舞，全队攻速提升并席卷全场",
                        "aoe": 1.5, "buff": {"atk": 0.2, "spd": 0.2, "turns": 2}},
    ("thunder", "thunder"): {"name": "万雷·狱", "desc": "万雷落下，全场巨额伤害并全部定身",
                             "aoe": 3.0, "stun": 1},
    ("thunder", "rock"): {"name": "雷岩·破", "desc": "雷岩贯穿单体，并为全队附上护盾",
                          "hit": 5.0, "shield": 0.2},
    ("thunder", "wind"): {"name": "雷风·疾", "desc": "雷风四连击，全队暴击率提升",
                          "hits": 4, "hit": 1.15, "buff": {"crit": 20, "turns": 2}},
    ("rock", "rock"): {"name": "双山·压", "desc": "双山压顶，全场重创并给全队护盾",
                       "aoe": 2.2, "shield": 0.25},
    ("rock", "wind"): {"name": "风岩·舞", "desc": "风卷岩石，全场受伤并给全队护盾",
                        "aoe": 1.8, "shield": 0.2},
    ("wind", "wind"): {"name": "风暴·眼", "desc": "八段风暴连斩，全队获得闪避",
                       "hits": 8, "hit": 0.7, "dodge": 1},
}


def combo_key(a: str, b: str) -> tuple:
    return tuple(sorted((a, b)))


# 统一成无序 key，查表不用管职业先后
COMBO_INDEX = {combo_key(a, b): eff for (a, b), eff in COMBO_EFFECTS.items()}


MONSTER_NAMES = {
    "fire": {"normal": "火苗怪", "quick": "火蜥·疾行", "tanky": "熔岩墩", "swarm": "火星群", "elite": "烈焰兽"},
    "water": {"normal": "水泡怪", "quick": "水箭鱼", "tanky": "深潭龟", "swarm": "水滴群", "elite": "潮汐兽"},
    "grass": {"normal": "豆芽怪", "quick": "藤鞭精", "tanky": "老树桩", "swarm": "孢子群", "elite": "林妖"},
    "thunder": {"normal": "电花球", "quick": "雷纹雀", "tanky": "蓄电兽", "swarm": "电弧群", "elite": "霹雳兽"},
    "rock": {"normal": "小石墩", "quick": "碎岩虫", "tanky": "岩壁兽", "swarm": "石砾群", "elite": "山岩兽"},
    "wind": {"normal": "风絮", "quick": "疾风隼", "tanky": "厚云兽", "swarm": "风团群", "elite": "飓风兽"},
}
SPECIALS = {
    "thief": {"name": "怪盗团·夜鸦", "elem": "wind", "count": 3,
              "desc": "每回合偷你们一点攻击力，加到自己身上"},
    "slime": {"name": "分裂史莱姆", "elem": "water", "count": 1,
              "desc": "血量低于一半会分裂成两只"},
    "mirror": {"name": "镜面怪", "elem": "rock", "count": 1,
               "desc": "挨打会反弹 30% 伤害"},
    "leech": {"name": "寄生魔", "elem": "grass", "count": 1,
              "desc": "打你们会给自己回血"},
    "bat": {"name": "吸血蝠群", "elem": "wind", "count": 2,
            "desc": "每回合吸你们一点血补自己"},
    "bomber": {"name": "自爆蘑菇", "elem": "grass", "count": 1,
               "desc": "被打到一半会自爆，对双方造成伤害"},
    "twin": {"name": "双子石像", "elem": "rock", "count": 2,
             "desc": "两只共享生命，打一只另一只也掉血"},
    "mimic": {"name": "宝箱怪", "elem": "thunder", "count": 1,
              "desc": "打死会掉额外道具，但会咬人"},
}

RARES = {
    "dragon": {"name": "古龙·烬", "elem": "fire", "hp": 2.0, "atk": 1.6, "spd": 1.1,
               "desc": "稀有：每三回合喷一次火，全队受伤"},
    "titan": {"name": "泰坦·山", "elem": "rock", "hp": 2.4, "atk": 1.4, "spd": 0.8,
              "desc": "稀有：血厚，挨打会给自身加攻"},
    "wraith": {"name": "怨灵·啸", "elem": "thunder", "hp": 1.5, "atk": 1.8, "spd": 1.3,
               "desc": "稀有：会闪避，且攻击带穿透"},
}

RARE_CHANCE = 0.04      # 第 2 轮之后才可能出现
BOSS_NAMES = {
    "fire": "炎心魔", "water": "深渊潮主", "grass": "千年树妖",
    "thunder": "雷罚兽", "rock": "山崩巨像", "wind": "天风之影",
}

ITEMS = {
    "potion": {"name": "回血药", "desc": "回 30% 生命"},
    "power": {"name": "攻击药", "desc": "这回合伤害 +40%"},
    "revive": {"name": "复活符", "desc": "救起倒下的队友"},
}


def coop_skills(my_cls: str, her_cls: str) -> list[dict]:
    """（保留给旧调用方；真正的定义在文件上方，见 COMBO_EFFECTS。）"""
    pair = {my_cls, her_cls}
    has_heal = bool(pair & {"water", "grass", "wind"})
    has_tank = bool(pair & {"rock", "grass"})
    has_dps = bool(pair & {"fire", "thunder"})
    a = {"name": "协作·同心", "kind": "attack", "mult": 1.7, "cd": 3,
         "desc": "合力一击（两人有一人奶/坦时更痛）"}
    b = dict(a, name="协作·护佑")
    if not has_heal:
        a.update(kind="heal", mult=0.9, name="协作·同生", desc="互相回血")
    if not has_tank:
        b.update(kind="shield", mult=0.36, team=1, name="协作·铁壁", desc="全队加盾")
    if not has_dps:
        b.update(name="协作·借势", kind="attack", mult=2.0, desc="把你的增益转成伤害")
    cb = COMBO_INDEX.get(combo_key(my_cls, her_cls))
    if cb:
        for s in (a, b):
            s["combo_name"] = cb["name"]
            s["combo_desc"] = cb["desc"]
    # 2026-12-09 老大：协作技一开始不能太强，要能升级。
    # Lv1 = 原来的 62%，每升一级 +9.5%，Lv5 回到原强度。
    for s in (a, b):
        s["base_mult"] = float(s.get("mult") or 1.0)
        s["lv"] = 1
        s["maxlv"] = 5
        s["mult"] = round(s["base_mult"] * COOP_LV1, 3)
    return [a, b]


NAME2ID = {v["name"]: k for k, v in SKILLS.items()}


def elem_mult(a: str, d: str) -> float:
    if not a or not d:
        return 1.0
    if BEAT.get(a) == d:
        return 1.5
    if BEAT.get(d) == a:
        return 0.7
    return 0.9 if a == d else 1.0


PERSONALITY_CN = {"quick": "快而脆", "tanky": "慢而厚", "swarm": "群小怪",
                  "elite": "单体精英", "normal": "普通"}
DIFF_CN = {"easy": "简单", "normal": "中等", "hard": "困难"}


COOP_LV1 = 0.62          # 协作技 Lv1 的强度系数（每级 +0.095）
COOP_LV_STEP = 0.095

BASE_DODGE = 5      # %
BASE_COMBO = 10     # %


class _BattleLog(list):
    """逐行日志 + 每行出现时的单位血量/护盾快照（给前端做逐行动画）。"""

    def __init__(self, battle, initial=None):
        super().__init__()
        self.battle = battle
        self.frames: list[dict] = []
        for x in (initial or []):
            self.append(x)

    def append(self, text) -> None:
        super().append(text)
        self.frames.append(self.battle._frame())


class Battle:
    def __init__(self):
        self.reset()

    def reset(self) -> None:
        self.rounds = 0
        self.wave = 0
        self.turn_no = 0
        self.phase = "class"
        self.players: list[dict] = []
        self.monsters: list[dict] = []
        self.log: list[str] = []
        self.log_frames: list[dict] = []
        self.points = 0
        self.next_id = 1
        self.records = {"wave_taken": 0, "max_heal": 0, "wave_dmg": 0, "turn_dmg": 0}
        self.wave_taken = 0
        self.wave_dmg = 0
        self.wave_heal = 0
        self.difficulty = "normal"
        self.personality = "normal"
        self.settled = False
        self.dead = False
        self.cleared_rounds = 0
        self.items = {"potion": 1, "power": 0, "revive": 0}
        self.coop: list[dict] = []
        self.skill_pool: list[str] = []
        self.history: list[str] = []
        self.item_offer: list[str] = []
        self.loot = 0
        self.ultimate_pool: list[str] = []
        self.pending_wave = 0
        self.pending_reward = False
        self.boss_mode = False
        self.boss_layer = 1
        self.boss_score = 0
        self.forced_her_action = None

    # ---------- 建人 ----------
    def make(self, cls: str, name: str) -> dict:
        c = CLASSES[cls]
        p = {"id": self.next_id, "name": name, "cls": cls, "elem": c["elem"],
             "maxhp": c["hp"], "hp": c["hp"], "atk": c["atk"], "spd": c["spd"],
             "crit": c["crit"], "skills": ["basic"], "shield": 0,
             "buffs": {}, "status": {}, "down": False, "passive": c["passive"],
             "level": 1, "exp": 0, "points": 0,
             "levels": {"basic": 1}, "cds": {"basic": 0, "coop": 0},
             "ultimate": None}
        self.next_id += 1
        return p

    def her_pick_class(self, avoid: str = "") -> str:
        pool = [c for c in CLASSES if c != avoid] or list(CLASSES)
        return random.choice(pool)

    MAX_SKILL_LV = 10

    @staticmethod
    def _skill_def(sk: str) -> dict:
        return SKILLS.get(sk) or ULT_INDEX.get(sk) or SKILLS["basic"]

    def _skill_mult(self, p: dict, sk: str) -> float:
        lv = int(p.get("levels", {}).get(sk, 1))
        step = 0.18 if self._skill_def(sk).get("ult") else 0.12
        return 1 + step * (lv - 1)

    def _skill_cd(self, p: dict, sk: str) -> int:
        s = self._skill_def(sk)
        base = int(s.get("cd", 0))
        if s.get("ult") and int(p.get("levels", {}).get(sk, 1)) >= 3:
            base = max(3, base - 1)
        return base

    def gain_exp(self, p: dict, amount: int) -> list:
        p["exp"] = int(p.get("exp", 0)) + amount
        ups = []
        while p["exp"] >= p["level"] * 30:
            p["exp"] -= p["level"] * 30
            p["level"] += 1
            p["points"] = int(p.get("points", 0)) + 1
            ups.append(p["level"])
        return ups

    def start(self, my_cls: str, her_cls: str) -> None:
        self.players = [self.make(my_cls, "你"), self.make(her_cls, "泡泡")]
        self.coop = coop_skills(my_cls, her_cls)
        self.rounds = 1
        self.wave = 1

    def start_boss(self, difficulty: str = "normal", personality: str = "elite") -> None:
        """双人 BOSS 挑战：同一套战斗引擎，BOSS 一层层刷，成绩 = 打掉几层。"""
        self.boss_mode = True
        self.boss_layer = 1
        self.boss_score = 0
        self.rounds = 1
        self.wave = 4
        self.start_wave(difficulty, personality)

    # ---------- 波次 ----------
    def start_wave(self, difficulty: str = "normal", personality: str = "normal") -> None:
        self.difficulty = difficulty
        self.personality = personality
        self.turn_no = 0
        self.wave_taken = 0
        self.wave_dmg = 0
        self.wave_heal = 0
        self.log = []
        self.log_frames = []
        self.pending_wave = 0
        self.pending_reward = False
        self.skill_pool = []
        self.forced_her_action = None
        # 新的一波：所有技能/协作/大招冷却都刷新（老大要的）
        for p in self.players:
            for s in p.get("skills", []):
                p["cds"][s] = 0
            p["cds"]["coop"] = 0
            p["buffs"] = {}
            for key in ("ult_buff", "regen", "dmg_reduce", "reflect", "combo_buff", "undying"):
                p.pop(key, None)
        boss = (self.wave == 4)
        hp_ratio = sum(p["hp"] for p in self.players) / max(1, sum(p["maxhp"] for p in self.players))
        pw = scale_for(self.rounds, hp_ratio, difficulty, personality)
        self.monsters = self._gen(pw, boss)
        self.log.append("第 %d 轮 · 第 %d 波%s ｜ %s ｜ %s" % (
            self.rounds, self.wave, "（BOSS关）" if boss else "",
            DIFF_CN.get(difficulty, "中等"), PERSONALITY_CN.get(personality, "普通")))
        for p in self.players:
            p["shield"] = 0
            if p["cls"] == "rock":
                p["shield"] = int(p["maxhp"] * 0.15)
        # 2026-12-09 老大：技能只给第 1 轮；第二轮之后不再给，靠升级
        self.phase = "pick" if (not boss and self.rounds <= 1) else "battle"
        if self.phase == "pick":
            self.skill_pool = self._offer_pair(0)
        else:
            self.phase = "battle"

    def _offer_pair(self, idx: int) -> list[str]:
        p = self.players[idx]
        pool = [s for s in CLASSES[p["cls"]]["skills"] if s not in p["skills"]]
        random.shuffle(pool)
        pair = pool[:2]
        if not pair:
            pair = ["basic"]
        return pair

    def _gen(self, pw: float, boss: bool) -> list[dict]:
        self.special = ""
        if boss and random.random() < 0.15:
            self.special = "leech"
        elif not boss and self.wave >= 2 and random.random() < 0.12:
            self.special = random.choice(["thief", "slime", "mirror"])
        rare = ""
        if not boss and self.rounds >= 2 and random.random() < RARE_CHANCE:
            rare = random.choice(list(RARES))
        if rare:
            r = RARES[rare]
            hp = int(104 * pw * r["hp"])
            m = {"id": self.next_id, "name": r["name"], "elem": r["elem"],
                 "maxhp": hp, "hp": hp, "atk": int(10 * pw * r["atk"]),
                 "spd": int(9 * r["spd"]), "crit": 8, "boss": False, "rare": rare,
                 "stun": 0, "slow": 0, "buffs": {}, "shield": 0, "charge": 0,
                 "taunt_by": None}
            self.next_id += 1
            return [m]
        if self.special:
            spec = SPECIALS[self.special]
            n = spec["count"] if not boss else 1
            n_scale = max(1, n) ** 0.9
            out = []
            for _ in range(n):
                hp = int(81 * pw)
                out.append({"id": self.next_id, "name": spec["name"],
                            "elem": spec["elem"], "maxhp": hp, "hp": hp,
                            "atk": int(10 * pw / n_scale), "spd": int(9 * pw), "crit": 5,
                            "boss": boss, "special": self.special,
                            "stun": 0, "slow": 0, "buffs": {}, "shield": 0,
                            "charge": 0, "taunt_by": None})
                self.next_id += 1
            return out
        n = 1 if boss else {"swarm": random.choice([2, 2, 3]), "elite": 1}.get(self.personality, 1)
        out = []
        for _ in range(n):
            elem = random.choice(ELEMENTS)
            hp = int((70 if not boss else 300) * pw)
            n_scale = max(1, n) ** 0.9
            atk = int((9 if not boss else 16) * pw / n_scale)
            atk = max(2, atk)
            spd = int((9 if not boss else 11) * (1.3 if self.personality == "quick" else 1.0))
            name = BOSS_NAMES.get(elem, "凶兽") if boss else MONSTER_NAMES[elem].get(
                self.personality, MONSTER_NAMES[elem]["normal"])
            out.append({"id": self.next_id, "name": name,
                        "elem": elem, "maxhp": hp, "hp": hp, "atk": atk, "spd": spd,
                        "crit": 5, "boss": boss, "stun": 0, "slow": 0, "buffs": {}, "shield": 0,
                        "charge": 0, "taunt_by": None})
            self.next_id += 1
        return out

    # ---------- 回合 ----------
    def turn(self, my_action: dict) -> dict:
        if self.phase != "battle":
            return {"ok": False}
        me, her = self.players
        if me["down"] and her["down"]:
            self.dead = True
            self.settled = True
            self.phase = "settle"
            return {"ok": True, "dead": True}
        self.turn_no += 1
        for p in self.players:
            p.pop("_coop_used", None)
            p.pop("_ult_used", None)
            for k in list(p["cds"]):
                p["cds"][k] = max(0, p["cds"][k] - 1)
        her_action = self.her_ai(my_action)
        actors = []
        for p in self.players:
            if not p["down"]:
                actors.append(("p", p, my_action if p is me else her_action))
        for m in self.monsters:
            if m["hp"] > 0:
                actors.append(("m", m, None))
        actors.sort(key=lambda x: (-self._spd(x[1]), random.random()))
        dmg_turn = 0
        lines = _BattleLog(self, ["第 %d 回合：" % self.turn_no])
        for i, (kind, unit, action) in enumerate(actors):
            if unit.get("hp", 1) <= 0 or unit.get("down"):
                continue
            first = (i == 0)
            last = (i == len(actors) - 1)
            if kind == "p":
                dmg_turn += self._player_act(unit, action, lines, first)
            else:
                self._monster_act(unit, lines, last)
        # 两个人同一回合都放了协作技 → 合击
        if me.get("_coop_used") and her.get("_coop_used"):
            self._combo_effect(lines)
        self._special_turn(lines)
        # 随机事件
        self._maybe_event(lines)
        self._tick_statuses(lines)
        self.records["turn_dmg"] = max(self.records["turn_dmg"], dmg_turn)
        self.wave_dmg += dmg_turn
        self.records["wave_dmg"] = max(self.records["wave_dmg"], self.wave_dmg)
        self.records["wave_taken"] = max(self.records["wave_taken"], self.wave_taken)
        self.log = lines
        self.log_frames = list(lines.frames)
        self.history.extend(lines)
        if all(m["hp"] <= 0 for m in self.monsters):
            if self.boss_mode:
                return self._boss_next_layer(lines)
            for p in self.players:
                ups = self.gain_exp(p, 6)
                if ups:
                    p["ups"] = ups
            return self._wave_clear()
        if all(p["down"] for p in self.players):
            self.dead = True
            self.settled = True
            self.phase = "settle"
            return {"ok": True, "dead": True, "log": lines}
        return {"ok": True, "log": lines, "records": dict(self.records)}

    def _boss_next_layer(self, lines) -> dict:
        self.boss_score += 1
        self.boss_layer = self.boss_score + 1
        for p in self.players:
            if not p["down"]:
                p["hp"] = min(p["maxhp"], p["hp"] + int(p["maxhp"] * 0.10))
        hp_ratio = sum(p["hp"] for p in self.players) / max(1, sum(p["maxhp"] for p in self.players))
        pw = scale_for(1, hp_ratio, self.difficulty, self.personality) * (1 + 0.16 * self.boss_score)
        self.monsters = self._gen(pw, True)
        extra = "🎉 第 %d 层击破！回一点血，下一层 BOSS 来了。" % self.boss_score
        lines.append(extra)
        self.log = lines
        self.log_frames = list(lines.frames)
        self.history.append(extra)
        self.phase = "battle"
        return {"ok": True, "log": lines, "boss_layer": self.boss_layer,
                "boss_score": self.boss_score, "records": dict(self.records)}

    def _frame(self) -> dict:
        return {
            "players": [{"id": p["id"], "hp": p["hp"], "maxhp": p["maxhp"],
                         "shield": int(p.get("shield", 0) or 0),
                         "down": bool(p.get("down"))} for p in self.players],
            "monsters": [{"id": m["id"], "hp": m["hp"], "maxhp": m["maxhp"],
                          "shield": int(m.get("shield", 0) or 0),
                          "down": bool(m.get("down"))} for m in self.monsters],
        }

    def _spd(self, u: dict) -> int:
        extra = 0
        cb = u.get("combo_buff") or {}
        try:
            extra = int(u.get("spd", 0) * float(cb.get("spd", 0) or 0))
        except (TypeError, ValueError):
            extra = 0
        return u["spd"] + extra - int(u.get("slow", 0))

    def _player_act(self, p: dict, act: dict, lines: list, first: bool) -> int:
        kind = act.get("kind")
        if kind == "defend":
            p["buffs"]["defend"] = 1
            lines.append("%s 防御，本回合减伤。" % p["name"])
            return 0
        if kind == "item":
            return self._use_item(p, act.get("item"), lines, act.get("target"))
        if kind == "coop":
            if p["cds"].get("coop", 0) > 0:
                lines.append("%s 的协作技还在冷却（%d 回合）。" % (p["name"], p["cds"]["coop"]))
                return 0
            p["cds"]["coop"] = 3
            p["_coop_used"] = True
            sk = self.coop[0] if p is self.players[0] else self.coop[1]
            return self._apply_skill(p, sk, self._target(act.get("target")), lines, first)
        sk_id = act.get("skill") or "basic"
        if sk_id != "basic" and (p["cds"].get(sk_id, 0) > 0 or sk_id not in p["skills"]):
            sk_id = "basic"
        s = self._skill_def(sk_id)
        p["cds"][sk_id] = self._skill_cd(p, sk_id)
        if s.get("ult"):
            p["_ult_used"] = True
        return self._apply_skill(p, s, self._target(act.get("target")), lines, first)

    def _use_item(self, p: dict, item: str | None, lines: list, target=None) -> int:
        if not item or self.items.get(item, 0) <= 0:
            lines.append("%s 想用道具，包里没有。" % p["name"])
            return 0
        if item == "potion":
            # 回血药只能奶活着的人；没指定目标时优先奶自己（老大用「给我回血」）。
            living = [q for q in self.players if not q.get("down")]
            t = None
            if target is not None:
                t = next((q for q in living if str(q["id"]) == str(target)), None)
            if t is None or t["hp"] >= t["maxhp"]:
                if p["hp"] < p["maxhp"]:
                    t = p
                else:
                    hurt = [q for q in living if q["hp"] < q["maxhp"]]
                    t = min(hurt, key=lambda q: q["hp"] / max(1, q["maxhp"])) if hurt else None
            if t is None or t["hp"] >= t["maxhp"]:
                lines.append("%s 想用回血药，但活着的人血都是满的。" % p["name"])
                return 0
            self.items[item] -= 1
            heal = int(t["maxhp"] * 0.3)
            before = t["hp"]
            t["hp"] = min(t["maxhp"], t["hp"] + heal)
            healed = t["hp"] - before
            self.records["max_heal"] = max(self.records["max_heal"], healed)
            lines.append("%s 给 %s 喝了回血药，+%d。" % (p["name"], t["name"], healed))
        elif item == "power":
            self.items[item] -= 1
            p["buffs"]["atk_up"] = 1
            lines.append("%s 喝了攻击药，这回合更痛。" % p["name"])
        elif item == "revive":
            ally = None
            if target is not None:
                ally = next((q for q in self.players if str(q["id"]) == str(target) and q.get("down")), None)
            if ally is None:
                ally = next((q for q in self.players if q is not p and q.get("down")), None)
            if not ally:
                lines.append("%s 想用复活符，但没人倒下。" % p["name"])
                return 0
            self.items[item] -= 1
            ally["down"] = False
            ally["hp"] = max(1, int(ally["maxhp"] * 0.4))
            ally["buffs"] = {}
            ally["shield"] = 0
            for key in ("ult_buff", "regen", "dmg_reduce", "reflect", "combo_buff"):
                ally.pop(key, None)
            lines.append("%s 用复活符把 %s 拉了起来！" % (p["name"], ally["name"]))
        return 0

    def _target(self, hint) -> dict | None:
        alive = [m for m in self.monsters if m["hp"] > 0]
        if not alive:
            return None
        if hint in (None, "", "first"):
            return alive[0]
        for m in alive:
            if str(m["id"]) == str(hint):
                return m
        return alive[0]

    def _apply_skill(self, p: dict, s: dict, target: dict | None, lines: list,
                     first: bool = False) -> int:
        if "base_mult" in s:
            # 协作技：按等级算实际强度
            s = dict(s)
            lv = max(1, int(s.get("lv") or 1))
            s["mult"] = round(float(s["base_mult"]) * min(
                1.0, COOP_LV1 + COOP_LV_STEP * (lv - 1)), 3)
        if s.get("ult"):
            return self._apply_ult(p, s, target, lines, first)
        kind = s["kind"]
        dmg = 0
        buff = 1.0
        if first:
            buff *= 1.2
        cb = p.get("combo_buff") or {}
        try:
            buff *= 1 + float(cb.get("atk", 0) or 0)
        except (TypeError, ValueError):
            pass
        ub = p.get("ult_buff") or {}
        try:
            buff *= 1 + float(ub.get("atk", 0) or 0)
        except (TypeError, ValueError):
            pass
        if p["buffs"].get("atk_up"):
            buff *= 1.6
            p["buffs"].pop("atk_up", None)
        if kind in ("attack", "heal_attack"):
            targets = self.monsters if s.get("aoe") else ([target] if target else [])
            for t in targets:
                if not t or t["hp"] <= 0:
                    continue
                d, crit = self._deal(p, t, s.get("mult", 1.0) * buff * self._skill_mult(p, NAME2ID.get(s["name"], "basic")), lines)
                dmg += d
                lines.append("%s 用「%s」打 %s %d%s。" % (
                    p["name"], s["name"], t["name"], d, "（暴击）" if crit else ""))
                if random.random() * 100 < BASE_COMBO:
                    d2, c2 = self._deal(p, t, s.get("mult", 1.0) * buff * 0.6, lines)
                    dmg += d2
                    lines.append("连击！再补 %d%s。" % (d2, "（暴击）" if c2 else ""))
                if s.get("leech"):
                    heal = int(d * s["leech"])
                    p["hp"] = min(p["maxhp"], p["hp"] + heal)
                    self.records["max_heal"] = max(self.records["max_heal"], heal)
                ub = p.get("ult_buff") or {}
                if ub.get("leech") and d:
                    heal = int(d * float(ub["leech"]))
                    p["hp"] = min(p["maxhp"], p["hp"] + heal)
                    self.records["max_heal"] = max(self.records["max_heal"], heal)
                if s.get("dot"):
                    t["dot"] = 2
            if kind == "heal_attack":
                ally = self.players[1] if p is self.players[0] else self.players[0]
                if ally.get("down"):
                    lines.append("%s 倒着，治疗救不起来，得用复活符。" % ally["name"])
                else:
                    heal = int(p["atk"] * s.get("mult", 1.0) * 1.5)
                    ally["hp"] = min(ally["maxhp"], ally["hp"] + heal)
                    self.records["max_heal"] = max(self.records["max_heal"], heal)
                    self.wave_heal += heal
                    lines.append("%s 顺手给 %s 回了 %d。" % (p["name"], ally["name"], heal))
        elif kind == "heal":
            ally = self.players[1] if p is self.players[0] else self.players[0]
            if ally.get("down"):
                lines.append("%s 倒着，治疗救不起来，得用复活符。" % ally["name"])
                return 0
            heal = int(p["atk"] * s.get("mult", 1.0) * 2)
            ally["hp"] = min(ally["maxhp"], ally["hp"] + heal)
            self.records["max_heal"] = max(self.records["max_heal"], heal)
            self.wave_heal += heal
            lines.append("%s 用「%s」给 %s 回了 %d。" % (p["name"], s["name"], ally["name"], heal))
        elif kind == "shield":
            targets = self.players if s.get("team") else [p]
            for t in targets:
                sh = int(t["maxhp"] * s.get("mult", 0.5))
                t["shield"] = max(t["shield"], sh)
                lines.append("%s 给 %s 加了 %d 的盾。" % (p["name"], t["name"], sh))
        elif kind == "buff":
            targets = self.players if s.get("team") else [p]
            for t in targets:
                t["buffs"][s.get("buff", "atk_up")] = 1
            lines.append("%s 用「%s」加了状态。" % (p["name"], s["name"]))
        elif kind == "cc":
            if target:
                target["stun"] = 1
                lines.append("%s 定住了 %s。" % (p["name"], target["name"]))
        elif kind == "debuff":
            if target:
                target["slow"] = 1
                lines.append("%s 拖慢了 %s。" % (p["name"], target["name"]))
        elif kind == "taunt":
            for m in self.monsters:
                m["taunt_by"] = p["id"]
            lines.append("%s 嘲讽了怪。" % p["name"])
        elif kind == "cleanse":
            for t in self.players:
                t["buffs"].pop("slow", None)
            lines.append("%s 清了状态。" % p["name"])
        return dmg

    # ---------------- 大招 ----------------
    def _heal_pct(self, t: dict, pct: float, lines: list) -> int:
        if not t or t.get("down"):
            return 0
        heal = max(1, int(t["maxhp"] * pct))
        before = t["hp"]
        t["hp"] = min(t["maxhp"], t["hp"] + heal)
        healed = t["hp"] - before
        if healed:
            self.records["max_heal"] = max(self.records["max_heal"], healed)
            self.wave_heal += healed
            lines.append("%s 回了 %d 血。" % (t["name"], healed))
        return healed

    def _add_shield(self, t: dict, pct: float, lines: list) -> int:
        if not t or t.get("down"):
            return 0
        sh = max(1, int(t["maxhp"] * pct))
        t["shield"] = max(t.get("shield", 0), sh)
        lines.append("%s 获得 %d 护盾。" % (t["name"], sh))
        return sh

    def _apply_ult(self, p: dict, s: dict, target: dict | None, lines: list,
                   first: bool = False) -> int:
        fx = s.get("fx")
        sk = s.get("id", "")
        mult = self._skill_mult(p, sk)
        if first:
            mult *= 1.2
        cb = p.get("combo_buff") or {}
        try:
            mult *= 1 + float(cb.get("atk", 0) or 0)
        except (TypeError, ValueError):
            pass
        ub = p.get("ult_buff") or {}
        try:
            mult *= 1 + float(ub.get("atk", 0) or 0)
        except (TypeError, ValueError):
            pass
        if p["buffs"].get("atk_up"):
            mult *= 1.6
            p["buffs"].pop("atk_up", None)
        dmg = 0
        lines.append("🌟 %s 放出大招「%s」！" % (p["name"], s["name"]))

        if fx == "inferno":
            t = target
            if t and t["hp"] > 0:
                if t.get("dot"):
                    mult *= 1.5
                    t["dot"] = 0
                    lines.append("💥 %s 身上的灼烧被引爆了！" % t["name"])
                d, crit = self._deal(p, t, s.get("mult", 3.4) * mult, lines, 0.7)
                dmg += d
                lines.append("焚天一击打 %s %d%s。" % (t["name"], d, "（暴击）" if crit else ""))
        elif fx == "warband":
            p["ult_buff"] = {"atk": 0.45, "leech": 0.3, "turns": 3}
            p["undying"] = True
            self._heal_pct(p, 0.2, lines)
            lines.append("🔥 %s 进入不灭战魂：攻击大涨、吸血，倒下也能硬撑一次。" % p["name"])
        elif fx == "tide_all":
            for t in self.players:
                pct = 0.4
                if t["hp"] / max(1, t["maxhp"]) < 0.5:
                    pct = 0.55
                self._heal_pct(t, pct, lines)
                t["buffs"].pop("slow", None)
                self._add_shield(t, 0.2, lines)
            lines.append("🌊 潮水把两个人都托住了。")
        elif fx == "abyss":
            hits = 0
            for m in self.monsters:
                if m["hp"] > 0:
                    d, _c = self._deal(p, m, s.get("mult", 1.9) * mult, lines, 0.7)
                    dmg += d
                    hits += 1
                    lines.append("深渊回响打 %s %d。" % (m["name"], d))
            for t in self.players:
                self._heal_pct(t, min(0.35, 0.08 * max(1, hits)), lines)
        elif fx == "forest":
            for t in self.players:
                t["regen"] = {"pct": 0.09, "turns": 3}
                t["buffs"].pop("slow", None)
                self._add_shield(t, 0.15, lines)
            lines.append("🌳 万木回春：全队 3 回合持续回复。")
        elif fx == "thorns":
            self._add_shield(p, 0.3, lines)
            p["reflect"] = {"pct": 0.5, "turns": 2}
            for m in self.monsters:
                m["taunt_by"] = p["id"]
            self._heal_pct(p, 0.25, lines)
            lines.append("🌵 %s 坐上荆棘王座：嘲讽、反伤、自愈。" % p["name"])
        elif fx == "raijin":
            t = target
            if t and t["hp"] > 0:
                p["_force_crit"] = True
                d, _c = self._deal(p, t, s.get("mult", 4.0) * mult, lines, 0.75)
                p["_force_crit"] = False
                dmg += d
                lines.append("⚡ 雷神天罚落下，%s 吃了 %d 点。" % (t["name"], d))
            p["cds"]["blink"] = 0
            lines.append("闪现的冷却被雷光刷新了。")
        elif fx == "prison":
            for m in self.monsters:
                if m["hp"] > 0:
                    d, _c = self._deal(p, m, s.get("mult", 2.2) * mult, lines, 0.6)
                    dmg += d
                    m["stun"] = 1
                    lines.append("万雷劈中 %s %d，并把它定住。" % (m["name"], d))
            p["buffs"]["dodge"] = 1
        elif fx == "landslide":
            bonus = 1 + min(1.5, p.get("shield", 0) / max(1, p["maxhp"]) * 3)
            p["shield"] = 0
            for m in self.monsters:
                if m["hp"] > 0:
                    d, _c = self._deal(p, m, s.get("mult", 2.5) * mult * bonus, lines, 0.7)
                    dmg += d
                    m["stun"] = 1
                    lines.append("山崩砸中 %s %d，并击晕。" % (m["name"], d))
            lines.append("护盾被山崩吃掉了，伤害更狠。")
        elif fx == "fortress":
            for t in self.players:
                self._add_shield(t, 0.45, lines)
                t["dmg_reduce"] = {"pct": 0.5, "turns": 2}
            for m in self.monsters:
                m["taunt_by"] = p["id"]
            lines.append("🗿 不动如山：全队减伤，怪只能打 %s。" % p["name"])
        elif fx == "blades":
            old_crit = p.get("crit", 0)
            p["crit"] = old_crit + 20
            for _ in range(int(s.get("hits", 5))):
                alive = [m for m in self.monsters if m["hp"] > 0]
                if not alive:
                    break
                t = random.choice(alive)
                d, crit = self._deal(p, t, s.get("mult", 0.85) * mult, lines, 0.5)
                dmg += d
                lines.append("千刃斩 %s %d%s。" % (t["name"], d, "（暴击）" if crit else ""))
            p["crit"] = old_crit
        elif fx == "anthem":
            for t in self.players:
                t["ult_buff"] = {"atk": 0.3, "spd": 0.3, "crit": 15, "turns": 3}
            lines.append("🎵 风之诗篇：全队攻速暴提升，并立刻再普攻一次。")
            for t in self.players:
                if not t["down"]:
                    self._apply_skill(t, SKILLS["basic"], target, lines, False)
        return dmg

    def _tick_statuses(self, lines: list) -> None:
        for p in self.players:
            reg = p.get("regen")
            if reg and not p.get("down"):
                self._heal_pct(p, float(reg.get("pct", 0) or 0), lines)
            for key in ("ult_buff", "regen", "dmg_reduce", "reflect", "combo_buff"):
                st = p.get(key)
                if not st:
                    continue
                try:
                    st["turns"] = int(st.get("turns", 0)) - 1
                except (TypeError, ValueError):
                    st["turns"] = 0
                if st["turns"] <= 0:
                    p.pop(key, None)

    # ---------------- 合击 ----------------
    def _combo_effect(self, lines: list) -> None:
        a, b = self.players
        key = combo_key(a["cls"], b["cls"])
        eff = COMBO_INDEX.get(key)
        if not eff:
            return
        lines.append("✨ 合击·%s！%s" % (eff["name"], eff.get("desc", "")))
        src = {"name": "合击", "atk": int((a["atk"] + b["atk"]) * 0.9) + 8,
               "crit": 20, "elem": "", "combo_buff": {}}
        # 范围伤害
        if eff.get("aoe"):
            for m in self.monsters:
                if m["hp"] > 0:
                    d, _c = self._deal(src, m, float(eff["aoe"]), lines, 0.65)
                    self.wave_dmg += d
                    lines.append("合击波及 %s，%d 点。" % (m["name"], d))
                    if eff.get("burn"):
                        m["dot"] = max(int(m.get("dot") or 0), int(eff["burn"]))
                    if eff.get("stun"):
                        m["stun"] = max(int(m.get("stun") or 0), int(eff["stun"]))
        # 单体/多段
        if eff.get("hit"):
            for _ in range(int(eff.get("hits", 1))):
                alive = [m for m in self.monsters if m["hp"] > 0]
                if not alive:
                    break
                m = random.choice(alive)
                d, _c = self._deal(src, m, float(eff["hit"]), lines, 0.65)
                self.wave_dmg += d
                lines.append("合击命中 %s，%d 点。" % (m["name"], d))
                if eff.get("stun"):
                    m["stun"] = max(int(m.get("stun") or 0), int(eff["stun"]))
        if eff.get("heal"):
            for p in self.players:
                self._heal_pct(p, float(eff["heal"]), lines)
        if eff.get("shield"):
            for p in self.players:
                self._add_shield(p, float(eff["shield"]), lines)
        if eff.get("buff"):
            bf = eff["buff"]
            for p in self.players:
                cb = dict(p.get("combo_buff") or {})
                for k in ("atk", "spd"):
                    if bf.get(k):
                        cb[k] = max(float(cb.get(k, 0) or 0), float(bf[k]))
                if bf.get("crit"):
                    cb["crit"] = max(int(cb.get("crit", 0) or 0), int(bf["crit"]))
                cb["turns"] = max(int(cb.get("turns", 0) or 0), int(bf.get("turns", 2)))
                p["combo_buff"] = cb
        if eff.get("regen"):
            for p in self.players:
                p["regen"] = dict(eff["regen"])
        if eff.get("cleanse"):
            for p in self.players:
                p["buffs"].pop("slow", None)
            lines.append("合击顺手清了异常。")
        if eff.get("dodge"):
            for p in self.players:
                p["buffs"]["dodge"] = 1
        if eff.get("extra"):
            for p in self.players:
                if not p.get("down"):
                    self._apply_skill(p, SKILLS["basic"], self._target("first"), lines, False)

    def _deal(self, src: dict, dst: dict, mult: float, lines: list,
              cap_ratio: float = 0.45) -> tuple[int, bool]:
        dst.setdefault("buffs", {})
        # 闪避：我们这边是「完全躲掉」，怪这边是「擦到，只吃 70%」
        if dst.get("buffs", {}).get("dodge"):
            dodge = 30
        else:
            dodge = BASE_DODGE
        if random.random() * 100 < dodge:
            if dst.get("down") is not None and "cls" in dst:   # 玩家
                lines.append("%s 闪开了！" % dst["name"])
                return 0, False
            lines.append("%s 被擦了一下（伤害 70%%）。" % dst["name"])
            mult = mult * 0.7
        is_player = ("cls" in dst)
        if is_player:
            dr = dst.get("dmg_reduce") or {}
            try:
                mult *= max(0.1, 1 - float(dr.get("pct", 0) or 0))
            except (TypeError, ValueError):
                pass
            if dst.get("buffs", {}).get("defend"):
                mult *= 0.5
        cb = src.get("combo_buff") or {}
        crit_base = int(src.get("crit", 0)) + int(cb.get("crit", 0) or 0)
        crit = random.randint(1, 100) <= max(0, min(90, crit_base))
        force_crit = bool(src.get("_force_crit"))
        if force_crit:
            crit = True
        d = src["atk"] * mult * elem_mult(src.get("elem", ""), dst.get("elem", "")) * (1.8 if crit else 1)
        d = max(1, int(d))
        d = min(d, int(dst["maxhp"] * cap_ratio))
        if dst.get("shield"):
            used = min(dst["shield"], d)
            dst["shield"] -= used
            dst["hp"] = max(0, dst["hp"] - (d - used))
        else:
            used = 0
            dst["hp"] = max(0, dst["hp"] - d)
        if used:
            # 先扣血/盾再打日志，逐行动画才能在「盾挡了」这句出现时同步减盾
            lines.append("（%s 的盾挡了 %d）" % (dst["name"], used))
        dst["buffs"].pop("defend", None)
        if dst.get("special") == "mirror" and "cls" in src:
            back = max(1, int(d * 0.3))
            src["hp"] = max(0, src["hp"] - back)
            lines.append("🪞 %s 反弹了 %d 点伤害给 %s。" % (dst["name"], back, src["name"]))
        # 荆棘/岩系大招的反伤
        rf = dst.get("reflect") or {}
        if is_player and rf and "cls" not in src:
            try:
                back = max(1, int(d * float(rf.get("pct", 0) or 0)))
            except (TypeError, ValueError):
                back = 0
            if back:
                src["hp"] = max(0, src["hp"] - back)
                lines.append("🌵 %s 的荆棘反弹了 %d 点给 %s。" % (dst["name"], back, src["name"]))
        if dst["hp"] <= 0:
            if is_player and dst.get("undying"):
                dst["undying"] = False
                dst["hp"] = 1
                lines.append("🔥 %s 靠「不灭战魂」硬撑着没倒下！" % dst["name"])
            else:
                dst["down"] = True
        return d, crit

    def _monster_act(self, m: dict, lines: list, last: bool) -> None:
        if m.get("stun"):
            m["stun"] = 0
            lines.append("%s 被定住了。" % m["name"])
            return
        alive = [p for p in self.players if not p["down"]]
        if not alive:
            return
        if m.get("dot"):
            m["dot"] -= 1
            m["hp"] = max(0, m["hp"] - int(m["maxhp"] * 0.04))
            if m["hp"] <= 0:
                lines.append("%s 被灼烧拖垮了。" % m["name"])
                return
        if m.get("rare") == "dragon" and random.random() < 0.35:
            lines.append("🐉 %s 喷出龙息！" % m["name"])
            for p in alive:
                d, _c = self._deal(m, p, 0.9, lines)
                lines.append("   %s 被烧了 %d。" % (p["name"], d))
            return
        if m.get("rare") == "titan":
            m["atk"] += 1
            lines.append("🗿 %s 越打越硬（攻 +1）。" % m["name"])
        if m["boss"] and random.random() < 0.3:
            m["charging"] = True
            lines.append("%s 开始蓄力，下回合放大招——先防！" % m["name"])
            return
        tgt = random.choice(alive)
        if m.get("taunt_by"):
            for p in self.players:
                if p["id"] == m["taunt_by"] and not p["down"]:
                    tgt = p
        mult = 2.2 if m.get("charging") else 1.0
        m["charging"] = False
        if last:
            mult *= 0.8
        if tgt["buffs"].get("defend"):
            mult *= 0.4
        d, crit = self._deal(m, tgt, mult, lines)
        if m.get("special") == "leech" and d:
            heal = int(d * 0.5)
            m["hp"] = min(m["maxhp"], m["hp"] + heal)
            lines.append("🩸 %s 吸了 %d 点血。" % (m["name"], heal))
        self.wave_taken += d
        lines.append("%s 打了 %s %d%s%s。" % (
            m["name"], tgt["name"], d, "（暴击）" if crit else "", "（最后行动，弱）" if last else ""))

    EVENTS = ["supply", "trick", "taunt", "rain", "shield", "flee",
              "ambush", "spore", "sabotage", "inspire",
              "gale", "storm", "fog", "quake", "bloom"]

    def _special_turn(self, lines: list) -> None:
        alive_players = [p for p in self.players if not p["down"]]
        for m in self.monsters:
            if m["hp"] <= 0:
                continue
            sp = m.get("special")
            if sp == "thief" and alive_players:
                target = random.choice(alive_players)
                steal = min(2, max(0, target["atk"] - 1))
                if steal:
                    target["atk"] -= steal
                    m["atk"] += steal
                    lines.append("🦅 %s 偷走了 %s 的 %d 点攻击力。" % (m["name"], target["name"], steal))
            elif sp == "leech":
                pass  # 在 _monster_act 结算
            elif sp == "bat" and alive_players:
                tgt = random.choice(alive_players)
                steal = int(tgt["maxhp"] * 0.04)
                tgt["hp"] = max(1, tgt["hp"] - steal)
                m["hp"] = min(m["maxhp"], m["hp"] + steal)
                lines.append("🦇 %s 吸了 %s %d 点血。" % (m["name"], tgt["name"], steal))
            elif sp == "bomber" and 0 < m["hp"] <= m["maxhp"] * 0.5 and not m.get("boom"):
                m["boom"] = True
                boom = int(m["maxhp"] * 0.35)
                for u in self.players + self.monsters:
                    if u["hp"] > 0:
                        u["hp"] = max(1, u["hp"] - boom)
                lines.append("💥 %s 自爆了！全场掉 %d 血。" % (m["name"], boom))
        # 双子共享生命
        twins = [m for m in self.monsters if m.get("special") == "twin" and m["hp"] > 0]
        if len(twins) == 2:
            avg = (twins[0]["hp"] + twins[1]["hp"]) // 2
            for t in twins:
                t["hp"] = max(1, min(t["maxhp"], avg))
        # 史莱姆分裂
        for m in list(self.monsters):
            if m.get("special") == "slime" and 0 < m["hp"] <= m["maxhp"] * 0.5 and not m.get("split"):
                m["split"] = True
                child = dict(m)
                child["id"] = self.next_id
                child["hp"] = max(1, m["hp"] // 2)
                child["maxhp"] = max(1, m["maxhp"] // 2)
                m["hp"] = max(1, m["hp"] // 2)
                m["maxhp"] = max(1, m["maxhp"] // 2)
                child["name"] = m["name"] + "·小"
                child["split"] = True
                self.next_id += 1
                self.monsters.append(child)
                lines.append("🫧 %s 分裂了！场上多了一只。" % m["name"])

    def _maybe_event(self, lines: list) -> None:
        if random.random() > 0.10:
            return
        ev = random.choice(self.EVENTS)
        if ev == "supply":
            it = random.choice(list(ITEMS))
            self.items[it] = self.items.get(it, 0) + 1
            lines.append("🎁 地上掉了个补给箱：%s +1。" % ITEMS[it]["name"])
        elif ev == "trick":
            self.players[0]["buffs"]["atk_up"] = 1
            lines.append("💡 她突然想到个歪招：「这回合你打，我给你垫！」你下次伤害 +50%。")
        elif ev == "taunt":
            m = next((x for x in self.monsters if x["hp"] > 0), None)
            if m:
                m["slow"] = 1
                lines.append("🌀 她冲怪做了个鬼脸，%s 被气得慢了半拍。" % m["name"])
        elif ev == "rain":
            for p in self.players:
                if not p["down"]:
                    p["hp"] = min(p["maxhp"], p["hp"] + int(p["maxhp"] * 0.08))
            lines.append("🌧 顶上漏了点水，你俩各回了一点血。")
        elif ev == "shield":
            for p in self.players:
                p["shield"] = max(p["shield"], int(p["maxhp"] * 0.12))
            lines.append("🛡 她顺手抄起块木板挡在你前面，全队小盾。")
        elif ev == "flee":
            m = next((x for x in self.monsters if x["hp"] > 0), None)
            if m:
                m["stun"] = 1
                lines.append("😱 %s 犹豫了一下（下回合少动一次）。" % m["name"])
        elif ev == "ambush":
            for m in self.monsters:
                if m["hp"] > 0:
                    m["atk"] = int(m["atk"] * 1.2)
            lines.append("⚠️ 怪发狠了，攻击力上涨（负面事件）。")
        elif ev == "spore":
            for p in self.players:
                if not p["down"]:
                    p["hp"] = max(1, p["hp"] - int(p["maxhp"] * 0.05))
            lines.append("☠️ 空气里有股怪味，全队掉了一点血（负面事件）。")
        elif ev == "sabotage":
            self.players[0]["spd"] = max(1, self.players[0]["spd"] - 2)
            lines.append("🧱 你的鞋底粘上了东西，速度 -2（负面事件）。")
        elif ev == "inspire":
            for p in self.players:
                p["crit"] += 2
            lines.append("✨ 她喊了句「打它脸！」，全队暴击 +2%。")
        elif ev == "gale":
            for u in self.players + self.monsters:
                u["spd"] += 2
            lines.append("🌪 一阵大风，全场速度 +2。")
        elif ev == "storm":
            for u in self.players + self.monsters:
                if u["hp"] > 0:
                    u["hp"] = max(1, u["hp"] - int(u["maxhp"] * 0.05))
            lines.append("⛈ 雷暴落下，两边各掉 5% 血。")
        elif ev == "fog":
            for u in self.players + self.monsters:
                u["buffs"]["dodge"] = 1
            lines.append("🌫 起雾了，两边都更容易闪开。")
        elif ev == "quake":
            for m in self.monsters:
                if m["hp"] > 0:
                    m["hp"] = max(1, m["hp"] - int(m["maxhp"] * 0.06))
            for p in self.players:
                if not p["down"]:
                    p["hp"] = min(p["maxhp"], p["hp"] + int(p["maxhp"] * 0.05))
            lines.append("🪨 地动了一下：怪掉 6% 血，你们回 5%。")
        elif ev == "bloom":
            for u in self.players + self.monsters:
                if u["hp"] > 0:
                    u["hp"] = min(u["maxhp"], u["hp"] + int(u["maxhp"] * 0.06))
            lines.append("🌸 空气暖了一下，全场回 6% 血。")

    # ---------- 她 ----------
    def her_ai(self, my_action: dict | None = None) -> dict:
        forced = getattr(self, "forced_her_action", None)
        if forced:
            self.forced_her_action = None
            return dict(forced)
        her, me = self.players[1], self.players[0]
        # 老大这回合放协作 → 她跟着放，触发合击
        if ((my_action or {}).get("kind") == "coop"
                and me["cds"].get("coop", 0) == 0
                and her["cds"].get("coop", 0) == 0
                and not her["down"]):
            return {"kind": "coop"}
        # 倒下的队友只能靠复活符；回血药/治疗一律不往死人身上丢
        down_ally = next((q for q in self.players if q is not her and q.get("down")), None)
        if down_ally is not None and self.items.get("revive", 0) > 0:
            return {"kind": "item", "item": "revive", "target": down_ally["id"]}
        alive = [q for q in self.players if not q.get("down")]
        low = min(alive, key=lambda p: p["hp"] / max(1, p["maxhp"])) if alive else her
        low_ratio = low["hp"] / max(1, low["maxhp"])
        # 大招：BOSS 场、残血或随机想秀
        ults = [s for s in her["skills"]
                if self._skill_def(s).get("ult") and her["cds"].get(s, 0) == 0]
        if ults and not her["down"]:
            boss_on = any(m.get("boss") and m["hp"] > 0 for m in self.monsters)
            if boss_on or low_ratio < 0.55 or random.random() < 0.35:
                return {"kind": "skill", "skill": random.choice(ults), "target": "first"}
        if low_ratio < 0.4 and low is not her and not low.get("down"):
            for sk in her["skills"]:
                if self._skill_def(sk).get("kind") == "heal" and her["cds"].get(sk, 0) == 0:
                    return {"kind": "skill", "skill": sk}
        if (self.items.get("potion", 0) > 0 and low_ratio < 0.3
                and not low.get("down") and low["hp"] < low["maxhp"]):
            return {"kind": "item", "item": "potion", "target": low["id"]}
        atk = [s for s in her["skills"]
               if self._skill_def(s).get("kind") in ("attack", "heal_attack", "cc", "debuff")
               and her["cds"].get(s, 0) == 0]
        picked = random.choice(atk) if atk else "basic"
        return {"kind": "skill", "skill": picked, "target": "first"}

    # ---------- 清波 ----------
    def _wave_clear(self) -> dict:
        self.records["wave_taken"] = max(self.records["wave_taken"], self.wave_taken)
        self.records["wave_dmg"] = max(self.records["wave_dmg"], self.wave_dmg)
        for p in self.players:
            if not p["down"]:
                p["hp"] = min(p["maxhp"], p["hp"] + int(p["maxhp"] * 0.35))
        self.points += 2 if self.rounds < 2 else 3
        exp = 30 if self.wave >= 4 else 12
        for p in self.players:
            ups = self.gain_exp(p, exp)
            p["ups"] = ups
        if self.wave >= 4:
            # 打完一轮：全员满血复活，清掉护盾/临时状态，下一轮从满状态开始
            for p in self.players:
                p["down"] = False
                p["hp"] = p["maxhp"]
                p["shield"] = 0
                p["buffs"] = {}
                for key in ("ult_buff", "regen", "dmg_reduce", "reflect", "combo_buff", "undying"):
                    p.pop(key, None)
            self.cleared_rounds = self.rounds
            self.loot += 5
            me = self.players[0]
            # 第一轮 BOSS 打完：大招二选一（代表这个职业的流派）。
            # 老存档如果错过了，后面任意一轮 BOSS 打完也补给他，不会永远没有。
            if not me.get("ultimate"):
                self.phase = "ultimate"
                self.settled = False
                self.ultimate_pool = [u["id"] for u in ULTIMATES[me["cls"]]]
                return {"ok": True, "wave_clear": True, "round_clear": True,
                        "ultimate": True, "records": dict(self.records)}
            self.settled = True
            self.phase = "settle"
            return {"ok": True, "wave_clear": True, "round_clear": True,
                    "records": dict(self.records)}
        # 一波打完之后先停在「清波」画面；点「进入下一波」才开下一波，
        # 下一波的技能二选一在 start_wave 里出（不会拿上一波的选技去顶）。
        self.pending_wave = self.wave + 1
        self.pending_reward = (self.pending_wave == 4)
        self.phase = "wave_clear"
        self.skill_pool = []
        return {"ok": True, "wave_clear": True, "points": self.points,
                "records": dict(self.records), "next_wave": self.pending_wave,
                "pending_reward": self.pending_reward}

    def next_wave(self) -> bool:
        """清波画面 → 进入下一波；BOSS 波前先给道具三选一。"""
        if self.phase != "wave_clear" or self.pending_wave <= 0:
            return False
        self.wave = self.pending_wave
        if self.pending_reward:
            self.pending_wave = 0
            self.pending_reward = False
            self.phase = "reward"
            self.item_offer = random.sample(list(ITEMS), 3)
            return True
        self.pending_wave = 0
        self.pending_reward = False
        self.start_wave(self.difficulty, self.personality)
        return True

    def pick_ultimate(self, uid: str) -> bool:
        if self.phase != "ultimate":
            return False
        me = self.players[0]
        pool = [u["id"] for u in ULTIMATES[me["cls"]]]
        if uid not in pool or uid in me["skills"]:
            return False
        me["skills"].append(uid)
        me["levels"][uid] = 1
        me["cds"][uid] = 0
        me["ultimate"] = uid
        her = self.players[1]
        hpool = [u["id"] for u in ULTIMATES[her["cls"]] if u["id"] not in her["skills"]]
        if hpool:
            hid = random.choice(hpool)
            her["skills"].append(hid)
            her["levels"][hid] = 1
            her["cds"][hid] = 0
            her["ultimate"] = hid
        self.log.append("你领悟了大招「%s」。" % self._skill_def(uid)["name"])
        if her.get("ultimate"):
            self.log.append("泡泡领悟了大招「%s」。" % self._skill_def(her["ultimate"])["name"])
        self.ultimate_pool = []
        self.phase = "settle"
        self.settled = True
        self.history.extend(self.log[-2:])
        return True

    def take_item(self, key: str) -> bool:
        if self.phase != "reward" or key not in ITEMS:
            return False
        self.items[key] = self.items.get(key, 0) + 1
        self.item_offer = []
        self.phase = "pick" if (self.wave < 4 and self.rounds <= 1) else "battle"
        if self.phase == "pick":
            self.skill_pool = self._offer_pair(0)
        return True

    def upgrade_skill(self, p: dict, sk: str) -> bool:
        if sk not in p["skills"]:
            return False
        if int(p.get("points", 0)) <= 0:
            return False
        lv = int(p["levels"].get(sk, 1))
        maxlv = int(self._skill_def(sk).get("maxlv", self.MAX_SKILL_LV))
        if lv >= maxlv:
            return False
        p["points"] -= 1
        p["levels"][sk] = lv + 1
        return True

    def upgrade_coop(self, idx: int = -1) -> bool:
        """用点数升协作技（Lv1→Lv5）。idx=-1 表示哪一档低就升哪一档。"""
        if not self.coop:
            return False
        me = self.players[0] if self.players else None
        if me is None or int(me.get("points", 0)) <= 0:
            return False
        if idx < 0:
            cand = [(int(c.get("lv", 1)), i) for i, c in enumerate(self.coop)
                    if int(c.get("lv", 1)) < int(c.get("maxlv", 5))]
            if not cand:
                return False
            idx = min(cand)[1]
        if not (0 <= idx < len(self.coop)):
            return False
        sk = self.coop[idx]
        lv = int(sk.get("lv", 1))
        if lv >= int(sk.get("maxlv", 5)):
            return False
        me["points"] -= 1
        sk["lv"] = lv + 1
        return True

    def retry_wave(self) -> None:
        for p in self.players:
            p["down"] = False
            p["hp"] = p["maxhp"]
            p["shield"] = 0
        self.dead = False
        self.settled = False
        self.log = []
        self.turn_no = 0
        self.start_wave(self.difficulty, self.personality)

    def next_round(self) -> None:
        self.rounds += 1
        self.wave = 1
        self.pending_wave = 0
        self.pending_reward = False
        self.phase = "pick"
        self.skill_pool = self._offer_pair(0)

    def _order(self) -> list:
        units = []
        for p in self.players:
            if not p["down"]:
                units.append((self._spd(p), p["name"]))
        for m in self.monsters:
            if m["hp"] > 0:
                units.append((self._spd(m), m["name"]))
        units.sort(key=lambda x: -x[0])
        return [n for _s, n in units]

    def to_state(self) -> dict:
        me = self.players[0] if self.players else None
        combo = {}
        if len(self.players) >= 2:
            combo = COMBO_INDEX.get(combo_key(self.players[0]["cls"], self.players[1]["cls"])) or {}
        return {
            "game": "battle", "phase": self.phase,
            "rounds": self.rounds, "wave": self.wave, "turn_no": self.turn_no,
            "difficulty": self.difficulty, "personality": self.personality,
            "boss_mode": self.boss_mode, "boss_layer": self.boss_layer,
            "boss_score": self.boss_score,
            "points": self.points, "records": dict(self.records),
            "cleared_rounds": self.cleared_rounds, "dead": self.dead,
            "pending_wave": self.pending_wave, "pending_reward": self.pending_reward,
            "log": self.log[-40:],
            "log_detail": [{"t": self.log[i], "sfx": sfx_of(self.log[i]),
                            "frame": (self.log_frames[i] if i < len(self.log_frames) else None)}
                           for i in range(max(0, len(self.log) - 40), len(self.log))],
            "items": {k: {"n": v, "name": ITEMS[k]["name"], "desc": ITEMS[k]["desc"]}
                      for k, v in self.items.items()},
            "history": self.history[-80:],
            "order": self._order(),
            "skill_pool_detail": [{"id": x, "name": self._skill_def(x)["name"],
                                   "desc": self._skill_def(x).get("desc", "")}
                                  for x in self.skill_pool],
            "ultimate_pool_detail": [{"id": x, "name": self._skill_def(x)["name"],
                                      "desc": self._skill_def(x).get("desc", ""),
                                      "cd": self._skill_def(x).get("cd", 0)}
                                     for x in self.ultimate_pool],
            "ultimate": (me or {}).get("ultimate"),
            "combo": {"name": combo.get("name", ""), "desc": combo.get("desc", "")},
            "coop": self.coop,
            "skill_pool": self.skill_pool,
            "item_offer": [{"id": k, "name": ITEMS[k]["name"], "desc": ITEMS[k]["desc"]}
                           for k in self.item_offer],
            "players": [
                {"id": p["id"], "name": p["name"], "cls": CLASSES[p["cls"]]["name"], "cls_id": p["cls"],
                 "elem": ELEM_CN.get(p["elem"], ""), "hp": p["hp"], "maxhp": p["maxhp"],
                 "shield": p["shield"], "atk": p["atk"], "spd": p["spd"], "crit": p["crit"],
                 "down": p["down"], "passive": p["passive"], "cds": dict(p.get("cds") or {}),
                 "level": p.get("level", 1), "exp": p.get("exp", 0),
                 "next_exp": p.get("level", 1) * 30, "points": p.get("points", 0),
                 "ultimate": p.get("ultimate"),
                 "skills": [{"id": s, "name": self._skill_def(s).get("name", s),
                             "cd": p["cds"].get(s, 0),
                             "lv": int(p.get("levels", {}).get(s, 1)),
                             "maxlv": int(self._skill_def(s).get("maxlv", self.MAX_SKILL_LV)),
                             "ult": bool(self._skill_def(s).get("ult")),
                             "desc": self._skill_def(s).get("desc", "")}
                            for s in p["skills"]]}
                for p in self.players
            ],
            "monsters": [
                {"id": m["id"], "name": m["name"], "elem": ELEM_CN.get(m["elem"], ""),
                 "hp": m["hp"], "maxhp": m["maxhp"], "boss": m["boss"],
                 "charging": bool(m.get("charging")), "atk": m["atk"], "spd": m["spd"],
                 "shield": int(m.get("shield", 0)),
                 "elem_id": m["elem"], "special": m.get("special", ""),
                 "rare": m.get("rare", ""),
                 "icon": (("sp_%s" % m["special"]) if m.get("special")
                           else (("rare_%s" % m["rare"]) if m.get("rare")
                                 else (("boss_%s" % m["elem"]) if m["boss"] else ("mon_%s" % m["elem"]))))}
                for m in self.monsters
            ],
        }


SFX_RULES = [
    # 先匹配更具体的，再匹配泛化的「打」；保证每一行动作都有不同的音
    ("合击", "combo"), ("大招", "ultimate"), ("领悟了大招", "ultimate"),
    ("自爆", "bomb"), ("炸弹", "bomb"), ("王炸", "bomb"),
    ("暴击", "crit"), ("连击", "combo"),
    ("闪开", "dodge"), ("被擦", "dodge"), ("闪", "dodge"),
    ("护盾", "shield"), ("盾", "shield"), ("防御", "defend"),
    ("拉了起来", "revive"), ("复活", "revive"),
    ("倒下", "down"),
    ("回血药", "item"), ("攻击药", "item"), ("喝了", "item"),
    ("用了", "item"), ("用道具", "item"),
    ("回了", "heal"), ("回血", "heal"), ("再生", "heal"),
    ("持续回复", "heal"), ("治疗", "heal"),
    ("定住", "stun"), ("晕住", "stun"),
    ("拖慢", "debuff"), ("减速", "debuff"),
    ("嘲讽", "taunt"),
    ("灼烧", "poison"), ("燃烧", "poison"), ("中毒", "poison"),
    ("分裂", "summon"),
    ("偷走", "steal"), ("偷了", "steal"),
    ("吸了", "drain"), ("吸取", "drain"),
    ("反弹", "reflect"),
    ("净化", "cleanse"), ("清除", "cleanse"), ("清了状态", "cleanse"),
    ("加了状态", "buff"), ("状态", "buff"),
    ("蓄力", "charge"),
    ("地裂", "aoe"), ("连锁", "aoe"), ("群伤", "aoe"), ("全场", "aoe"),
    ("普攻", "basic"),
    ("回合", "turn"),
    ("用「", "attack"), ("打了", "attack"), ("打 ", "attack"),
]


class BossRun:
    """BOSS 挑战：用记录下来的配置打一只多层血条的 BOSS，成绩 = 打掉几层。"""

    LAYERS = 999

    def __init__(self, loadout: dict):
        self.loadout = loadout or {}
        self.hp = int(self.loadout.get("hp", 100))
        self.maxhp = self.hp
        self.atk = int(self.loadout.get("atk", 12))
        self.spd = int(self.loadout.get("spd", 10))
        self.crit = int(self.loadout.get("crit", 5))
        self.cls = self.loadout.get("cls", "fire")
        self.skills = list(self.loadout.get("skills", ["basic"]))
        self.cds = {s: 0 for s in self.skills}
        self.boss_hp = 100 * self.LAYERS
        self.per_layer = 100
        self.boss_max = self.boss_hp
        self.layers = self.LAYERS
        self.turn = 0
        self.done = False
        self.log: list[str] = []
        self.score = 0

    def boss_layer(self) -> int:
        return max(0, self.layers - (self.boss_hp + self.per_layer - 1) // self.per_layer)

    def act(self, skill: str) -> dict:
        if self.done:
            return {"ok": False}
        self.turn += 1
        lines = ["第 %d 回合：" % self.turn]
        sk = skill if skill in self.skills else "basic"
        if self.cds.get(sk, 0) > 0:
            sk = "basic"
        sdef = SKILLS.get(sk) or ULT_INDEX.get(sk) or SKILLS["basic"]
        self.cds[sk] = sdef.get("cd", 0)
        for k in list(self.cds):
            if k != sk:
                self.cds[k] = max(0, self.cds[k] - 1)
        dmg = max(1, int(self.atk * sdef.get("mult", 1.0) * (1.8 if random.randint(1, 100) <= self.crit else 1)))
        dmg = min(dmg, self.boss_hp)
        self.boss_hp -= dmg
        lines.append("你用「%s」打了 BOSS %d。" % (sdef["name"], dmg))
        hit = max(1, int(12 * (1 + self.turn * 0.04)))
        self.hp = max(0, self.hp - hit)
        lines.append("BOSS 反手打了你 %d。" % hit)
        if self.boss_hp <= 0:
            self.done = True
            self.score = self.layers
            lines.append("🎉 打穿了 %d 层！" % self.layers)
        elif self.hp <= 0:
            self.done = True
            self.score = self.boss_layer()
            lines.append("🪦 倒下了，打掉 %d 层。" % self.score)
        self.log = lines
        return {"ok": True, "log": lines}

    def to_state(self) -> dict:
        return {"game": "battle", "phase": "done" if self.done else "fight",
                "hp": self.hp, "maxhp": self.maxhp, "atk": self.atk, "spd": self.spd,
                "crit": self.crit, "cls": self.cls, "skills": self.skills,
                "boss_hp": self.boss_hp, "boss_max": self.boss_max, "layers": self.layers,
                "layer": self.boss_layer(), "turn": self.turn, "score": self.score,
                "done": self.done, "log": self.log[-8:]}


def codex_icon(name: str) -> str:
    for elem, names in MONSTER_NAMES.items():
        for _pers, nm in names.items():
            if nm == name:
                return "mon_%s" % elem
    for key, v in SPECIALS.items():
        if v["name"] == name:
            return "sp_%s" % key
    for key, v in RARES.items():
        if v["name"] == name:
            return "rare_%s" % key
    for elem, nm in BOSS_NAMES.items():
        if nm == name:
            return "boss_%s" % elem
    return ""


def sfx_of(text: str) -> str:
    t = str(text or "").strip()
    if not t:
        return ""
    for key, name in SFX_RULES:
        if key in t:
            return name
    return "move"


def scale_for(rounds: int, hp_ratio: float, difficulty: str, personality: str) -> float:
    # 2026-12-04 老大：整体降难度，尤其别再「第 1 轮打得过、第 2 轮必输」。
    # 轮数增长变缓；残血不再额外把怪抬得很高。
    base = 0.82 + 0.06 * max(0, rounds - 1) + 0.12 * max(0.0, min(1.0, hp_ratio))
    diff = {"easy": 0.80, "normal": 0.95, "hard": 1.08}.get(difficulty, 0.95)
    pers = {"quick": 0.98, "tanky": 1.05, "swarm": 0.90, "elite": 1.06}.get(personality, 1.0)
    return max(0.45, min(2.2, base * diff * pers))
