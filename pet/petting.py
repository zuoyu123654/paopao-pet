# -*- coding: utf-8 -*-
"""抚摸桌宠的纯逻辑：身体分区、反应池、洗牌袋防重复。

坐标都是「常驻待机轮廓」里的归一化坐标 (u, v)：左上 (0, 0)、右下 (1, 1)。
屏幕上的左右镜像由桌宠主程序先换算好，这里不管朝向，也不碰 Qt。
"""
from __future__ import annotations

import math
import random
from collections import deque
from dataclasses import dataclass


@dataclass(frozen=True)
class Reaction:
    """一段可播的动作 + 配套台词。"""

    action: str
    variant: str
    lines: tuple[str, ...]


@dataclass(frozen=True)
class Zone:
    id: str
    label: str
    touch: str
    reactions: tuple[Reaction, ...]


@dataclass(frozen=True)
class Pick:
    action: str
    variant: str
    line: str
    zone: Zone


def _r(action: str, variant: str, *lines: str) -> Reaction:
    return Reaction(action=action, variant=variant, lines=tuple(lines))


GENERIC_LINES = (
    "唔……被老大摸到了。",
    "再摸一下也不是不行啦。",
    "本鲸鱼娘就在这里，手轻一点。",
)

# 每个部位都尽量放 5~6 个动作；同一部位的袋子抽空才重新洗牌，
# 相邻两次不会立刻重复，跨部位也避开最近用过的动作。台词另有一层小袋子。
ZONES: tuple[Zone, ...] = (
    Zone(
        id="head_top",
        label="头顶",
        touch="摸了摸她的头顶",
        reactions=(
            _r(
                "random", "悠闲哼歌",
                "唔……摸头的手别停嘛，正是最舒服的地方。",
                "哼～本鲸鱼娘才没有舒服到眯眼睛。",
                "再顺一下呆毛，就、就准你多摸一会儿。",
                "头顶被摸得暖乎乎的……饭都差点忘了吃。",
            ),
            _r(
                "random", "害羞捂脸偷看",
                "别、别一直盯着看啦，摸头就摸头嘛。",
                "呆毛都被你摸乱了……本鲸鱼娘的脸才没红。",
                "唔，这样摸的话，尾巴会不听话的。",
            ),
            _r(
                "random", "得意炫耀转圈",
                "看吧，本鲸鱼娘连被摸头都是最好摸的那条鱼！",
                "哼哼，摸完是不是觉得手感特别棒？那是当然的。",
                "再多夸两句，本鲸鱼娘就勉强让你再摸一下。",
            ),
            _r(
                "click", "点击回应-开心跃动",
                "嘿嘿，老大的手正好落在呆毛上！",
                "开心！不过才不是因为被摸头开心，是、是因为今天饭好吃。",
                "再摸再摸，本鲸鱼娘今天心情好，不跟你计较。",
            ),
            _r(
                "random", "超大伸懒腰",
                "唔哇……被摸得骨头都酥了，伸个懒腰。",
                "摸头摸到犯困……本鲸鱼娘先赖在你手边一小会儿。",
                "伸个大懒腰……呆毛都精神了，手可以继续。",
            ),
        ),
    ),
    Zone(
        id="cheek",
        label="脸颊",
        touch="捏了捏她的脸颊",
        reactions=(
            _r(
                "click", "点击回应-害羞惊讶",
                "呀——脸、脸不能乱捏啦！",
                "唔…脸颊上的肉才不是给你捏的。",
                "轻一点轻一点，本鲸鱼娘又不是糯米团子。",
            ),
            _r(
                "click", "点击回应-傲娇生气",
                "哼！再捏本鲸鱼娘就咬你手里的白饭！",
                "脸给你捏扁了怎么办？你赔一顿鱼片我就原谅你。",
                "别得寸进尺啊，本鲸鱼娘只是今天脾气好。",
            ),
            _r(
                "random", "害羞捂脸偷看",
                "都被你捏红了…不许笑，也不许盯着看。",
                "脸热热的，本鲸鱼娘把脸挡住，看你还怎么捏。",
                "唔…再捏一下就要躲到饭碗后面了。",
            ),
            _r(
                "random", "生气鼓腮跺脚",
                "唔——别捏啦！本鲸鱼娘鼓给你看，这样够圆了吧？",
                "再捏一下？再捏一下本鲸鱼娘就真的生气了……大概。",
                "哼，本鲸鱼娘鼓腮是在抗议，不是在给你当包子捏。",
            ),
            _r(
                "click", "点击回应-开心跃动",
                "嘿嘿，虽然嘴上说不让捏，其实……再轻轻碰一下也行。",
                "被捏脸也开心？才、才没有，本鲸鱼娘只是刚好心情好。",
                "唔，左脸右脸都给你摸到了，今天算你厉害。",
            ),
        ),
    ),
    Zone(
        id="ear_fin",
        label="耳鳍",
        touch="碰了碰她的耳鳍",
        reactions=(
            _r(
                "random", "被吓一跳",
                "哇！耳、耳鳍很敏感的，别突然碰啦！",
                "呀——那里不行，会、会弹起来的！",
                "吓本鲸鱼娘一跳！还以为是哪条小鱼游过来了。",
            ),
            _r(
                "click", "点击回应-害羞惊讶",
                "耳鳍不可以乱碰…会痒得说不出话的。",
                "唔，手指一碰到耳鳍，本鲸鱼娘就没力气了。",
                "别、别往耳鳍后面摸，鲸鱼娘的耳朵会红的。",
            ),
            _r(
                "click", "点击回应-傲娇生气",
                "哼，耳鳍不是装饰品！虽然确实很漂亮。",
                "再戳这条鳍，本鲸鱼娘就拿尾巴甩你。",
                "轻点啦！本鲸鱼娘的耳鳍可是很金贵的。",
            ),
            _r(
                "random", "害羞捂脸偷看",
                "被摸耳鳍也太羞人了…本鲸鱼娘先捂一会儿脸。",
                "别、别看我，耳鳍红起来很明显的。",
                "唔……手先拿开，本鲸鱼娘还没想好怎么嘴硬。",
            ),
            _r(
                "random", "悠闲哼歌",
                "顺着耳鳍轻轻顺，唔…鲸鱼娘的耳朵会记住这个手势。",
                "这样可以，像海风掠过耳鳍，本鲸鱼娘勉强哼首歌给你听。",
                "耳鳍被顺得服服帖帖…今天的本鲸鱼娘很乖吧。",
            ),
            _r(
                "click", "点击回应-挠痒咯咯笑",
                "咯…咯咯，别挠耳鳍，本鲸鱼娘要笑漏气了！",
                "哈哈…耳鳍、耳鳍根最痒了，快停一下！",
                "不行不行，再挠本鲸鱼娘笑得连饭碗都端不住。",
            ),
        ),
    ),
    Zone(
        id="chin",
        label="下巴",
        touch="挠了挠她的下巴",
        reactions=(
            _r(
                "random", "悠闲哼歌",
                "唔…下巴再托高一点点，本鲸鱼娘舒服得想哼歌。",
                "顺着下巴挠过来，尾巴都跟着晃了。",
                "哼哼～这一下挠到心坎里了。",
            ),
            _r(
                "click", "点击回应-挠痒咯咯笑",
                "噗…痒！下巴不能这么挠啦，咯咯…停一下。",
                "嗷呜…你、你这是挠下巴还是在逗鲸鱼？",
                "别挠那里，一挠本鲸鱼娘就只会傻笑了。",
            ),
            _r(
                "click", "点击回应-开心跃动",
                "嘿嘿，下巴被摸得很满意！奖励你多看两眼。",
                "再挠一下，本鲸鱼娘就把今天最好听的一句话分给你。",
                "下巴都抬起来了，本鲸鱼娘这是配合，不是讨摸。",
            ),
            _r(
                "random", "打滚-原地",
                "舒服到想就地打个滚…别笑，鲸鱼也喜欢被挠下巴。",
                "唔～一被挠下巴就躺平了，本鲸鱼娘今天不起来了。",
                "打个滚给老大看，当作挠下巴的回礼。",
            ),
            _r(
                "random", "害羞捂脸偷看",
                "别、别这么专业嘛，本鲸鱼娘都被挠得不好意思了。",
                "下巴抬成这样，不就显得本鲸鱼娘很想被摸吗…才没有。",
                "唔…你手一托，本鲸鱼娘就不知道该往哪看了。",
            ),
        ),
    ),
    Zone(
        id="belly",
        label="肚子",
        touch="摸了摸她的小肚子",
        reactions=(
            _r(
                "click", "点击回应-挠痒咯咯笑",
                "呀哈哈——肚子不行！本鲸鱼娘怕痒，真的怕！",
                "咯咯…住手啦，再挠本鲸鱼娘笑得饭碗都端不稳了！",
                "别、别挠围裙下面…不是，别挠肚子！哈哈…",
                "老大的手一过来，本鲸鱼娘就笑得尾巴都卷起来了。",
            ),
            _r(
                "random", "狂喜原地跳",
                "嘿！被摸肚子开心到想原地蹦两下！",
                "摸摸小肚子，今天的白饭都变香了！",
                "本鲸鱼娘一跳三尺高…好吧，三寸，不能再多了。",
            ),
            _r(
                "random", "打滚-原地",
                "肚子被顺毛了，舒服得想滚来滚去。",
                "唔～别停，本鲸鱼娘要在这块地板上滚到晚饭。",
                "滚一圈表示很满意，再摸就再滚一圈。",
            ),
            _r(
                "random", "生气鼓腮跺脚",
                "不许偷袭肚子！本鲸鱼娘鼓脸警告一次！",
                "哼，摸肚子要提前打招呼，不然本鲸鱼娘会跳起来的。",
                "再挠肚子就跺脚给你看，本鲸鱼娘说到做到。",
            ),
            _r(
                "click", "点击回应-害羞惊讶",
                "呀…肚子、肚子很软的，别那么突然嘛。",
                "围裙都被你按出褶子了…轻一点啦。",
                "唔，本鲸鱼娘的小肚子又不是靠垫…虽然靠着确实软。",
            ),
        ),
    ),
    Zone(
        id="tail",
        label="鲸尾",
        touch="顺了顺她的鲸尾",
        reactions=(
            _r(
                "random", "梳理鲸鱼尾巴",
                "唔…顺着鳞片慢慢梳的话，尾巴会自己靠过去的。",
                "本鲸鱼娘的尾巴很好摸吧？别太用力，顺着来。",
                "尾巴被顺得整整齐齐，今天的本鲸鱼娘特别有面子。",
            ),
            _r(
                "random", "用鲸鱼尾巴拍打地面",
                "啪嗒啪嗒…尾巴被你逗得停不下来。",
                "别碰尾尖！那里一碰，本鲸鱼娘的尾巴自己就会拍地。",
                "哼，尾巴拍地不是高兴，是、是在催你继续摸。",
            ),
            _r(
                "random", "被吓一跳",
                "呀！尾巴最敏感了，突然摸下去会吓到本鲸鱼娘的！",
                "哇——还以为是哪只小鱼咬尾巴！",
                "尾、尾鳍别乱抓啦，本鲸鱼娘差点蹦起来。",
            ),
            _r(
                "click", "点击回应-挠痒咯咯笑",
                "咯…咯咯，尾根不行，痒得本鲸鱼娘尾巴要打结了！",
                "别挠尾巴根…哈哈…本鲸鱼娘要笑到没力气端碗了。",
                "尾巴一被挠就自己摇，本鲸鱼娘真的控制不住。",
            ),
            _r(
                "click", "点击回应-傲娇生气",
                "尾巴不是给你随便抓的！要先打报告！",
                "哼，再乱碰尾巴，本鲸鱼娘就一尾巴把你扫到饭桌那边去。",
                "尾鳍是鲸鱼娘的宝贝，摸可以，捏不行。",
            ),
            _r(
                "random", "害羞捂脸偷看",
                "尾巴都被你摸得卷起来了…这种事不要说出来啦。",
                "呜，鲸尾一高兴就会自己摇，才不是本鲸鱼娘害羞。",
                "别盯着尾巴看…它、它只是刚好心情好。",
            ),
        ),
    ),
    Zone(
        id="hair_side",
        label="长发",
        touch="顺了顺她的长发",
        reactions=(
            _r(
                "random", "悠闲哼歌",
                "长发被顺着摸下来，唔…本鲸鱼娘都快睡着了。",
                "这样慢慢顺才对嘛，海风都没老大的手温柔。",
                "哼哼～头发被顺得服服帖帖，本鲸鱼娘很满意。",
            ),
            _r(
                "random", "害羞捂脸偷看",
                "头发都被你顺到耳朵后面了…不许看，本鲸鱼娘害羞。",
                "别、别从后面顺头发啦，像在给鲸鱼梳毛一样。",
                "唔…发梢被碰了一下，本鲸鱼娘的脸就跟着热了。",
            ),
            _r(
                "random", "得意炫耀转圈",
                "本鲸鱼娘的发质是不是很棒？摸完要给好评哦。",
                "看，蓝头发被顺一下都会发光，这可不是谁都能摸到的。",
                "再多顺两下，本鲸鱼娘就转个圈给你看。",
            ),
            _r(
                "click", "点击回应-开心跃动",
                "嘿嘿，连头发丝都开心得翘起来了。",
                "老大摸头发的手法不错嘛，本鲸鱼娘批准你继续。",
                "头发被摸得轻飘飘的，今天也是开心的一条鱼。",
            ),
            _r(
                "click", "点击回应-害羞惊讶",
                "呀，别从后面顺头发啦，会痒的。",
                "头发、头发可以摸，但别这么快嘛。",
                "唔…发卡都被你碰到了，本鲸鱼娘要重新别一下。",
            ),
        ),
    ),
)


ZONE_BY_ID = {z.id: z for z in ZONES}


def zone_for_point(u: float, v: float) -> str:
    """按归一化坐标判部位；不在常驻待机轮廓内就返回空串。

    真实坐标框是「待机呼吸休闲」的可见框（约 x=212..432、y=65..330，素材 640x360）。
    规则铺满这个框，框里真正透明的空白由主程序用当前显示帧的 alpha 再挡一次。
    顺序有讲究：尾巴先认（压在裙摆/右侧头发上），随后头顶、耳鳍/脸、下巴，
    再是两侧长发，最后才是中间的围裙肚子。
    """
    try:
        u, v = float(u), float(v)
    except (TypeError, ValueError):
        return ""
    if not (math.isfinite(u) and math.isfinite(v)):
        return ""
    if not (0.0 <= u <= 1.0 and 0.0 <= v <= 1.0):
        return ""
    # 鲸尾：右下的大尾巴（朝右时主程序会先把 x 镜像回素材方向）
    if v >= 0.79 and ((u - 0.82) / 0.20) ** 2 + ((v - 0.91) / 0.11) ** 2 <= 1.0:
        return "tail"
    # 头顶/发带/呆毛（框上半截全部归头顶）
    if v <= 0.36:
        return "head_top"
    # 两侧耳鳍（薄片往外伸，包含耳边的鳍根和旁边的侧发）
    if v <= 0.52 and (u <= 0.30 or u >= 0.75):
        return "ear_fin"
    # 下巴/嘴周（先于脸颊认，避免正下巴被判成脸）
    if 0.56 < v <= 0.68 and 0.35 <= u <= 0.68:
        return "chin"
    # 脸颊和脸
    if v <= 0.60 and 0.30 < u < 0.75:
        return "cheek"
    # 两边的长发（垂到腰侧）
    if 0.52 < v <= 0.985 and (u <= 0.30 or u >= 0.75):
        return "hair_side"
    # 围裙/肚子/裙摆
    if 0.60 < v <= 0.985 and 0.20 <= u < 0.75:
        return "belly"
    return ""


FALLBACK_REACTIONS: tuple[Reaction, ...] = (
    _r(
        "click", "点击回应-开心跃动",
        "唔…被老大摸到了，本鲸鱼娘就开心一下。",
        "虽然没找到合适的动作，但这一下本鲸鱼娘收到啦。",
    ),
    _r(
        "random", "悠闲哼歌",
        "唔…再摸一下也不是不行。",
        "先这样哼首歌，摸摸头的手可以继续。",
    ),
    _r(
        "random", "害羞捂脸偷看",
        "别、别一直盯着看啦。",
        "被摸得有点不好意思了……但可以再摸一下。",
    ),
)


def available_keys(actions: dict) -> set[tuple[str, str]]:
    """从桌宠的 actions 表里列出当前真正装了的 (动作, 变体名)。"""
    out: set[tuple[str, str]] = set()
    for act in ("random", "click"):
        for item in (actions.get(act) or []):
            try:
                name = str(item[0])
            except Exception:  # noqa: BLE001
                continue
            if name:
                out.add((act, name))
    return out


class PettingDeck:
    """每个部位一只洗牌袋，外加跨部位最近动作队列；避免连续撞同一个反应。"""

    def __init__(
        self,
        zones: tuple[Zone, ...] = ZONES,
        available: set[tuple[str, str]] | None = None,
        rng: random.Random | None = None,
    ):
        self._zones = {z.id: z for z in zones}
        self._rng = rng or random.Random()
        if available is None:
            available = {
                (r.action, r.variant)
                for z in zones for r in z.reactions
            } | {(r.action, r.variant) for r in FALLBACK_REACTIONS}
        self._available = set(available)
        self._bags: dict[str, list[Reaction]] = {}
        self._line_bags: dict[tuple, list[str]] = {}
        self._last_anim: dict[str, tuple[str, str]] = {}
        self._last_line: dict[tuple, str] = {}
        self._recent: deque[tuple[str, str]] = deque(maxlen=5)

    @staticmethod
    def _anim_key(r: Reaction) -> tuple[str, str]:
        return (r.action, r.variant)

    def _eligible(self, candidates: tuple[Reaction, ...]) -> list[Reaction]:
        return [
            r for r in candidates
            if (r.action, r.variant) in self._available and r.action and r.variant
        ]

    def _refill_anim_bag(self, key: str, candidates: list[Reaction]) -> list[Reaction]:
        bag = list(candidates)
        self._rng.shuffle(bag)
        # 抽的时候从末尾取；重新洗牌后尽量不让末尾和上一次一样。
        last = self._last_anim.get(key)
        if len(bag) > 1 and last is not None and self._anim_key(bag[-1]) == last:
            for i, item in enumerate(bag[:-1]):
                if self._anim_key(item) != last:
                    bag[i], bag[-1] = bag[-1], bag[i]
                    break
        return bag

    def _take_anim(self, key: str, candidates: list[Reaction]) -> Reaction | None:
        if not candidates:
            return None
        bag = [
            r for r in (self._bags.get(key) or [])
            if (r.action, r.variant) in self._available
        ]
        if not bag:
            bag = self._refill_anim_bag(key, candidates)
        # 从最近没演过的里面挑；都在最近记录里就退而求其次。
        recent = set(self._recent)
        pick_i = None
        for i in range(len(bag) - 1, -1, -1):
            if self._anim_key(bag[i]) not in recent:
                pick_i = i
                break
        if pick_i is None:
            # 整个池子刚巧都在最近记录里时，至少避开紧挨着的上一段，
            # 不然跨部位摸会出现「同一个动作连着演两次」。
            last_global = self._recent[-1] if self._recent else None
            for i in range(len(bag) - 1, -1, -1):
                if self._anim_key(bag[i]) != last_global:
                    pick_i = i
                    break
            if pick_i is None:
                # 袋里只剩「刚演完的那一个」时，宁可提前用本部位池里另一个，
                # 也不要让用户连着看到同一个动作。袋里那个留着下次抽。
                alts = [r for r in candidates
                        if (not last_global) or self._anim_key(r) != last_global]
                if alts:
                    fresh = [r for r in alts if self._anim_key(r) not in recent]
                    chosen = self._rng.choice(fresh or alts)
                    k = self._anim_key(chosen)
                    self._last_anim[key] = k
                    self._recent.append(k)
                    return chosen
                pick_i = len(bag) - 1
        chosen = bag.pop(pick_i)
        self._bags[key] = bag
        k = self._anim_key(chosen)
        self._last_anim[key] = k
        self._recent.append(k)
        return chosen

    def _take_line(self, key: tuple, lines: tuple[str, ...]) -> str:
        if not lines:
            lines = GENERIC_LINES
        bag = self._line_bags.get(key)
        if not bag:
            bag = list(lines)
            self._rng.shuffle(bag)
            last = self._last_line.get(key)
            if len(bag) > 1 and last and bag[-1] == last:
                for i, item in enumerate(bag[:-1]):
                    if item != last:
                        bag[i], bag[-1] = bag[-1], bag[i]
                        break
        line = bag.pop() if bag else self._rng.choice(lines)
        self._line_bags[key] = bag
        self._last_line[key] = line
        return line

    def draw(self, zone_id: str) -> Pick | None:
        """从某个部位抽一份反应；动作缺失时退到通用动作池。"""
        zone = self._zones.get(str(zone_id))
        if zone is None:
            return None
        candidates = self._eligible(zone.reactions)
        key = zone.id
        if not candidates:
            candidates = self._eligible(FALLBACK_REACTIONS)
            key = "__fallback__"
        if not candidates:
            return None
        chosen = self._take_anim(key, candidates)
        if chosen is None:
            return None
        line_key = (key, chosen.action, chosen.variant)
        line = self._take_line(line_key, chosen.lines)
        return Pick(action=chosen.action, variant=chosen.variant, line=line, zone=zone)


MISS_LINES = (
    "唔…摸到空气了，手要落在本鲸鱼娘身上呀。",
    "那里空空的，本鲸鱼娘在下面一点啦。",
    "手滑进透明的地方了…再往本鲸鱼娘身上靠一点嘛。",
    "没摸到肉，不算不算。手要对准本鲸鱼娘哦。",
)


BUSY_LINES = (
    "等本鲸鱼娘把这一下弄完嘛，别挠了。",
    "正忙着呢，手里的事放下了再让老大摸。",
)
