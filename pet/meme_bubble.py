# -*- coding: utf-8 -*-
"""泡泡说话气泡里的「蓝色大肥鱼二创表情包」挑选器（2026-12-23，2027-01-01 全量）。

她房间的 表情包/ 里有一套 DeepSeek 蓝发鲸鱼娘二创图（`ds_*`，174 张）。
2027-01-01 老大说「把大肥鱼二创表情包全部加进去」：以前只手筛了 31 张安全图，
现在全量收进来，按图包分类（表情包.json 的 _cats）+ 逐图语义（语义.json 的 desc）
自动归到情绪池，原来手选的 31 张保留为种子。非 `ds_*` 的「我的表情」不混进来。

规则：
- 先按她这句要说的话判断情绪（纯关键词/句式，不走模型，不拖慢气泡）。
- 每种情绪有自己的概率；不是每条都发图。情绪不明确就不发图。
- 同一情绪避免连续抽同一张；图片不存在就当作没有，不影响文字气泡。
返回给 pet 的是 {"mood":key,"label":"中文情绪","file":绝对路径} 或 None。
"""
from __future__ import annotations

import json
import os
import random
import re
from pathlib import Path

ROOM_DIR = Path(os.environ.get("PAOPAO_ROOM") or (Path.home() / "paopao_home"))
MEME_DIR = ROOM_DIR / "表情包"

# 原来人工看过的种子图保留；全量图在模块加载时由 _extend_pools() 补进每个池子。
MOODS = {
    "fatfish": {"label": "被叫大肥鱼·不服气", "prob": 0.85, "files": [
        "ds_food_0025_sticker_bf_034.webp", "ds_food_0087_sticker_bf_126.webp"]},
    "retort": {"label": "被说傻·气鼓鼓回嘴", "prob": 0.72, "files": [
        "ds_angry_0066_sticker_bf_096.webp"]},
    "refuse": {"label": "拒绝·不可以", "prob": 0.62, "files": [
        "ds_angry_0063_sticker_bf_091.jpg"]},
    "jealous": {"label": "吃醋·只能有我", "prob": 0.85, "files": [
        "ds_confused_0123_sticker_bf_176.png"]},
    "full": {"label": "吃饱·满足", "prob": 0.62, "files": [
        "ds_confused_0070_sticker_bf_100.webp", "ds_sleep_0014_sticker_bf_018.webp"]},
    "hungry": {"label": "饿了·想吃白饭", "prob": 0.68, "files": [
        "ds_food_0031_sticker_bf_043.webp", "ds_food_0110_sticker_bf_157.webp",
        "ds_food_0103_sticker_bf_148.png", "ds_sad_0089_sticker_bf_128.png",
        "ds_food_0025_sticker_bf_034.webp"]},
    "sleepy": {"label": "困了·想睡觉", "prob": 0.58, "files": [
        "ds_sleep_0014_sticker_bf_018.webp", "ds_sleep_0030_sticker_bf_042.webp",
        "ds_sleep_0073_sticker_bf_103.png", "ds_work_0078_sticker_bf_111.webp"]},
    "lazy": {"label": "想摸鱼·理直气壮", "prob": 0.58, "files": [
        "ds_happy_0108_sticker_bf_154.png", "ds_affection_0097_sticker_bf_141.webp",
        "ds_affection_0016_sticker_bf_021.png", "ds_happy_0137_sticker_bf_194.png"]},
    "proud": {"label": "得意·叉腰求夸", "prob": 0.64, "files": [
        "ds_happy_0008_sticker_bf_010.webp", "ds_happy_0018_sticker_bf_024.webp"]},
    "sad": {"label": "委屈·难过", "prob": 0.52, "files": [
        "ds_tech_0028_sticker_bf_037.png", "ds_sad_0128_sticker_bf_185.webp",
        "ds_sad_0135_sticker_bf_192.webp", "ds_sad_0121_sticker_bf_174.png"]},
    "confused": {"label": "迷糊·不知道", "prob": 0.46, "files": [
        "ds_confused_0091_sticker_bf_130.webp", "ds_sad_0062_sticker_bf_090.png",
        "ds_sleep_0136_sticker_bf_193.png"]},
    "surprised": {"label": "震惊·难道说", "prob": 0.58, "files": [
        "ds_confused_0033_sticker_bf_047.png"]},
    "affection": {"label": "被夸/贴贴·心里暖暖", "prob": 0.55, "files": [
        "ds_food_0087_sticker_bf_126.webp", "ds_happy_0083_sticker_bf_122.webp",
        "ds_sleep_0161_sticker_issue_07_009.png"]},
    "greeting": {"label": "元气打招呼", "prob": 0.38, "files": [
        "ds_happy_0032_sticker_bf_046.webp", "ds_happy_0083_sticker_bf_122.webp"]},
    "happy": {"label": "开心·笑眯眯", "prob": 0.42, "files": [
        "ds_happy_0018_sticker_bf_024.webp", "ds_happy_0032_sticker_bf_046.webp",
        "ds_happy_0083_sticker_bf_122.webp", "ds_affection_0097_sticker_bf_141.webp"]},
    # 2027-01-01 全量后新增的情绪入口
    "angry": {"label": "生气·炸毛", "prob": 0.42, "files": []},
    "money": {"label": "穷·讨Token", "prob": 0.48, "files": []},
    "tech": {"label": "技术·AI梗", "prob": 0.38, "files": []},
    "work": {"label": "打工·加班", "prob": 0.36, "files": []},
    "teasing": {"label": "调侃·互怼", "prob": 0.38, "files": []},
    "portrait": {"label": "营业·本鲸鱼娘", "prob": 0.34, "files": []},
}

# 文件名/图包分类 -> 情绪（没有语义描述时兜底）
_CAT_MOOD = {
    "affection": "affection", "angry": "angry", "confused": "confused",
    "food": "hungry", "greeting": "greeting", "happy": "happy",
    "money": "money", "portrait": "portrait", "sad": "sad",
    "sleep": "sleepy", "teasing": "teasing", "tech": "tech",
    "work": "work",
}

# 逐图语义 -> 情绪：只看语义.json 的 desc。宁可多放几个相关池，不漏图。
_DESC_HINTS = {
    "angry": r"气死|气炸|火大|炸毛|恼火|愤怒|生气|怒了|大怒|暴怒|气鼓鼓|气到|哼[！!]|发威|怒吼|挥拳|电死|电击|逼问|不许|不准|滚开|揍",
    "fatfish": r"大肥鱼|肥鱼",
    "retort": r"你才傻|被说傻",
    "refuse": r"不可以|禁止|不准|拒绝|不太想",
    "jealous": r"再养一个|吃醋|占有欲",
    "full": r"(?<!没)吃饱|吃撑|摸肚子",
    "hungry": r"饿|馋|想吃|吃饭|蹭饭|投喂|白饭|米饭|饭碗|干饭|零食|鸡腿|没吃饱|大碗|饭点|外卖|食物|做饭|铁锅|大胃王|巨型米饭",
    "sleepy": r"睡|困|晚安|deepsleep|Zzz|打盹|熬夜|失眠",
    "lazy": r"摸鱼|偷懒|摆烂|躺平|不想上班|不想干活|不想动|明天再说|休息|划水|拖延|下班|偷闲|甩锅|翘班|不想努力",
    "proud": r"最强|得意|叉腰|炫耀|自夸|我比你贵|便宜货|不赖|骄傲|自豪|求夸|自信|最棒|厉害|天才|拿捏|轻松|蒸蒸日上",
    "sad": r"哭|委屈|难过|伤心|破防|流泪|崩溃|我死|失败|搞砸|丢人|求饶|卑微|累了|搁浅|路边鱼|穷光蛋|心累|无奈|害怕|惊恐|发抖|别走|失恋|惨|可怜|难受|担心|被骂|被冷落|被欺负|心碎|失落|沮丧|叹气",
    "confused": r"不知道|疑惑|迷惑|迷糊|问号|懵|难道说|啥啊|什么情况|为什么|怎么|知识库截止|信息滞后|装傻|不懂|糊涂|晕|搞不清|哪来的|这用户发的啥|离谱|奇怪|怎么了|呃|啊？|嗯？|阴暗|阴险",
    "surprised": r"震惊|真的吗|真的假的|没想到|难道说|吓一跳|惊呆了|大的要来|大的药来了|大的不来了|预告|重磅|终于上线|上线了|来了！|来了!",
    "affection": r"害羞|贴贴|抱抱|甜笑|爱心|喜欢你|爱你|喜爱|治愈|可爱|亲亲|感谢|谢谢|摸头|夸|宠|幸福|满足|心里暖|捧心|求抱抱|三视图|软萌",
    "greeting": r"打招呼|你好|嗨|挥手问好|Ciallo|欢迎|早安|早上好|晚上好|我回来啦|收到|请多指教|自我介绍|问好|眨眼比耶",
    "happy": r"开心|高兴|欢呼|雀跃|兴奋|庆祝|太好了|喜欢|可爱|卖萌|啦啦|Ciallo|周五|比耶|微笑|笑容|笑眯眯|笑开花|大笑|美滋滋|快乐|狂喜|得意|满足|幸福|温暖|期待|元气|真香|舒服|惬意|应援",
    "teasing": r"杂鱼|嘲讽|调侃|嫌弃|欠揍|驱赶|赶走|跪下|踩|坏笑|互怼|就这|急了|嘴硬|逗|气不气|气死你|来打我|打我呀|咬我|小笨蛋|小傻瓜|略略略|真菜|不服|骚|烧货|偷数据|调教|逼问|催促|吐槽",
    "tech": r"AI|模型|DeepSeek|开源|闭源|代码|程序|bug|SSH|服务器|API|Linux|harness|测试|调试|部署|推理|显卡|训练|上下文|token|算力|电脑|病毒|命令行|终端|Docker|VPS|防火墙|微调|蒸馏|提示词",
    "work": r"上班|工作|加班|学习|论文|开会|打工|搬砖|下班|赶稿|改稿|需求|老板|公司|同事|项目|作业|考试|复习|课程|上课|实习|工位|返工|改方案|职场|甲方|乙方|绩效|KPI|通勤|早八|晚八|办公室|会议室|PPT|表格|写代码|敲代码|考研|借个过|内卷",
    "money": r"token|算力|额度|涨价|打折|收费|白嫖|预算|金币|工资|穷|没钱|报价|身价|便宜|贵|砍价|余额|充值|付费|会员",
    "portrait": r"三视图|立绘|自拍|写真|全身|睡衣|水手服|工牌|海边|躺椅|穿着|衣服",
}
_DESC_RULES = [(key, re.compile(pat, re.I)) for key, pat in _DESC_HINTS.items()]
_IMAGE_EXT = (".png", ".jpg", ".jpeg", ".webp", ".gif")


def _load_json(name: str) -> dict:
    try:
        with open(MEME_DIR / name, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _cat_from_name(name: str) -> str:
    parts = name.split("_")
    return parts[1] if len(parts) >= 3 and parts[0] == "ds" else ""


def _extend_pools() -> None:
    """把 `ds_*` 二创图全部分进情绪池；没有匹配描述的按图包分类兜底。可重复调用。"""
    meta = _load_json("表情包.json")
    sem = _load_json("语义.json")
    cats = meta.get("_cats") or {}
    owner = meta.get("_owner") or {}
    try:
        names = sorted(p.name for p in MEME_DIR.iterdir() if p.is_file() and p.suffix.lower() in _IMAGE_EXT)
    except OSError:
        names = []
    fan = [n for n in names if n.startswith("ds_") or str(owner.get(n) or "") == "her"]
    for name in fan:
        sm = sem.get(name) or {}
        desc = str(sm.get("desc") or "")
        # 语义描述的结构是「画面内容…；适合…时发」。只拿「适合」之前的内容归类，
        # 免得把“适合群聊调侃/收到迷惑发言”这种说明词当成画面情绪。
        content = desc.split("适合")[0] if desc else ""
        cat = str(cats.get(name) or sm.get("cat") or _cat_from_name(name) or "")
        moods = {key for key, rx in _DESC_RULES if content and rx.search(content)}
        if not moods:
            base = _CAT_MOOD.get(cat)
            if base:
                moods.add(base)
        if not moods:
            moods.add("happy")
        for key in moods:
            info = MOODS.get(key)
            if info is not None:
                info["files"].append(name)
    for info in MOODS.values():
        info["files"] = sorted(set(info.get("files") or []))
    covered = {f for info in MOODS.values() for f in info.get("files") or []}
    for name in fan:
        if name not in covered:
            MOODS["happy"]["files"].append(name)
    for info in MOODS.values():
        info["files"] = sorted(set(info.get("files") or []))


_extend_pools()

# 顺序=优先：先认更具体的情绪（被叫大肥鱼/被说傻/吃醋/拒绝），再吃睡，再开心。
_RULES = [
    ("fatfish", r"(?:大肥鱼).{0,12}(?:才不是|不是|谁是|不许|不要叫|别叫|才没|才不)|(?:才不是|我不是|谁是|不许叫|别叫|不要叫).{0,8}大肥鱼|才不是.{0,5}肥鱼"),
    ("retort", r"你才(?:傻|笨|是傻)|你才傻|说谁傻"),
    ("jealous", r"再养一个|新欢|别的(?:桌宠|宠物|AI|鲸鱼|女孩|小狗|猫)|吃醋|不爱我了|你去找别"),
    ("refuse", r"不可以|不行哦|不行！|不行!|不准|不许|禁止|不给(?:你|他|她)|不能这样|不要嘛|不要啦"),
    ("angry", r"气死我了|气死了|气炸了?|气炸|火大|炸毛|恼火|愤怒|我生气了|本鲸鱼娘生气了|岂有此理|太过分|欺负本鲸鱼娘|别惹我|滚开|滚蛋|揍你|咬死你|电死你|哼[！!]|气呼呼"),
    ("money", r"token|算力|额度|涨价|打折|收费|白嫖|预算|金币|工资|穷|没钱|余额|充值|付费|砍价|身价|便宜货|我比你贵"),
    ("full", r"吃饱|吃撑|吃不下|真香|好吃|好香|美味|吃得很饱|摸摸肚子|满足(?:了|～|~)|喝足了"),
    ("hungry", r"饿了|好饿|又饿|饿扁|饿死|馋了|嘴馋|想吃|投喂|求投喂|求饭|讨饭|没吃饱|饭点|白饭|米饭|干饭|再来一碗|就一碗|奶茶|鱼片|零食|吃什么"),
    ("sleepy", r"好困|困了|困死|想睡|去睡|睡觉|睡觉觉|晚安|哈欠|打瞌睡|好累|累了|熬夜|没睡|眯一会|要睡|deepsleep"),
    ("lazy", r"摸鱼|偷懒|摆烂|躺平|不想动|不想干|懒得|明天再说|歇一会|休息一下|休息会|划水|翘班|拖延|不想上班|不想学习|没动力"),
    ("tech", r"AI|模型|DeepSeek|开源|闭源|代码|程序|bug|SSH|服务器|API|Linux|harness|测试|调试|部署|推理|显卡|训练|上下文|电脑病毒|命令行|终端|Docker|VPS|防火墙|微调|蒸馏|提示词"),
    ("work", r"上班|工作|加班|学习|论文|开会|打工|搬砖|下班|赶稿|改稿|需求|老板|公司|同事|项目|作业|考试|复习|课程|上课|实习|工位|返工|改方案|职场|甲方|乙方|绩效|KPI|通勤|早八|晚八|办公室|会议室|PPT|表格|写代码|敲代码"),
    ("teasing", r"杂鱼|略略略|就这|坏笑|嘲讽|嫌弃|欠揍|赶走|跪下|踩|嘲笑|互怼|真菜|小笨蛋|小傻瓜|嘴硬|来打我|打我呀|咬我呀|逗你玩|气不气|气死你|真好玩|你急了|急了吧|这就急了"),
    ("proud", r"最强|本鲸鱼娘.{0,6}(?:厉害|第一|天才|棒)|本小姐.{0,6}(?:厉害|第一|天才|棒)|小菜一碟|轻轻松松|看吧|厉害吧|佩服|崇拜|骄傲|自豪|我赢了|我做到了|拿捏|不在话下"),
    ("sad", r"呜{1,}|哭{1,}|委屈|难过|伤心|失败|没成|没成功|搞砸|完蛋|糟糕|对不起|对不起嘛|找不到|没找到|找不到了|可惜|唉|算了吧|丢人|丢脸|被欺负|可怜|心碎|失落|沮丧|太惨了|惨了|难受|担心|害怕|吓人|不敢"),
    ("confused", r"难道|难说|不知道|不懂|疑惑|迷惑|迷糊|晕了|怎么回事|什么情况|为什么|为啥|算不清|想不起来|忘了|忘记了|记不清|啥啊|虾米|嗯？|嗯\?|诶？|诶\?|啊？|啊\?|不会吧"),
    ("surprised", r"居然|竟然|真的假的|没想到|哇塞|天哪|吓我一跳|吓死|真的吗|震惊|惊奇|惊呆了|不可思议"),
    ("portrait", r"自拍|照片|看看我|长这样|好看吗|可爱吗|新衣服|水手服|女仆装|睡衣|穿搭|拍一张|营业|写真|立绘|三视图|我穿|戴上工牌|工牌|海边|躺椅"),
    ("affection", r"谢谢|多谢|喜欢你|爱你|贴贴|抱抱|摸摸|亲亲|乖乖|有你真好|陪着我|想你了|你最好了|对我真好|夸夸|被你夸|害羞|不好意思|脸红了|么么"),
    ("greeting", r"早上好|早安|下午好|晚上好|你好呀|你好！|你好啊|我回来啦|回来啦|我来啦|本鲸鱼娘在呢|在呢|嗨嗨|Ciallo|ciallo"),
    ("happy", r"好耶|太好了|真开心|开心|高兴|嘿嘿|哈哈|嘻嘻|真棒|太棒|好棒|好听|可爱|喜欢|学会|成功|搞定|顺利完成|舒服|惬意|幸福|满意|真不错|美滋滋|心情好|元气满满|愉快|好舒服|太舒服|得劲|赞"),
]
_RULES = [(key, re.compile(pat, re.I)) for key, pat in _RULES]


def detect_mood(text: str):
    t = str(text or "")
    for key, rx in _RULES:
        if rx.search(t):
            return key
    return None


def choose_meme(text: str, rng=None, avoid_file: str = "", force_mood: str = ""):
    """按她这句话的情绪挑一张表情包。返回 dict 或 None（概率没中/情绪不明/图不在）。"""
    rng = rng or random
    mood = str(force_mood or "") or detect_mood(text)
    if mood not in MOODS:
        return None
    info = MOODS[mood]
    if not force_mood and rng.random() > float(info.get("prob") or 0):
        return None
    files = [f for f in info["files"] if (MEME_DIR / f).is_file()]
    if not files:
        return None
    # 先别连续重复同一张
    avail = [f for f in files if str(MEME_DIR / f) != str(avoid_file or "")]
    if not avail:
        avail = files
    pick = rng.choice(avail)
    return {"mood": mood, "label": info.get("label") or mood, "file": str(MEME_DIR / pick), "filename": pick}


def mood_names() -> dict:
    return {k: v["label"] for k, v in MOODS.items()}
