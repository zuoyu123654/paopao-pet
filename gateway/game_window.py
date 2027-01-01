# -*- coding: utf-8 -*-
"""桌宠小游戏：一个独立窗口，先选游戏，再玩。

- 简单游戏：猜拳、猜数字、成语接龙
- 文字游戏：故事接龙、海龟汤、文字密室、荒诞审判、时间循环、逆转裁判
- 棋类：井字棋、五子棋（可点棋盘，标出双方最后一步）
文字/推理游戏由网关的对话模型当主持人；窗口只负责规则、输入和显示。
"""
from __future__ import annotations

import collections
import functools
import io
import json
import os
import queue
import random
import re
import sys
import threading
import time
import traceback
import urllib.request
import wave
from datetime import datetime

from PySide6.QtCore import Qt, Signal, QTimer, QEvent
from PySide6.QtWidgets import (QWidget, QLabel, QPushButton, QLineEdit,
                               QTextBrowser, QVBoxLayout, QHBoxLayout,
                               QGridLayout, QStackedWidget, QFrame,
                               QMessageBox, QSizePolicy, QDialog, QApplication)

from minigames import MiniGames
try:
    from uno import _card_str, _parse_color
except Exception:  # noqa: BLE001
    def _card_str(card):
        return str(card[1])

    def _parse_color(text):
        return ""


# ---------------------------------------------------------------- 崩溃/异常日志
# 2026-11-26：小游戏跑在气泡小工（pythonw）里，stderr 是 None，出了异常/原生崩溃
# 什么都看不见——老大只看到「窗口没了」。这里把「未捕获异常 / 线程异常 /
# faulthandler 的原生崩溃栈」都落到 logs\game_window_crash.log，下次一眼能对。
LOG_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs")
CRASH_LOG = os.path.join(LOG_DIR, "game_window_crash.log")
_CRASH_FILE = None


def _open_crash_file():
    global _CRASH_FILE
    if _CRASH_FILE is not None:
        return _CRASH_FILE
    try:
        os.makedirs(LOG_DIR, exist_ok=True)
        _CRASH_FILE = open(CRASH_LOG, "a", encoding="utf-8", buffering=1)
    except OSError:
        _CRASH_FILE = False
    return _CRASH_FILE


def glog(msg: str) -> None:
    """小游戏的日志：同时进崩溃日志文件；有 stderr 时再打一份。"""
    line = "[%s] %s" % (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), msg)
    try:
        f = _open_crash_file()
        if f:
            f.write(line + "\n")
    except Exception:  # noqa: BLE001
        pass
    try:
        print(line, flush=True)
    except Exception:  # noqa: BLE001
        pass


def _install_hooks() -> None:
    try:
        import faulthandler

        f = _open_crash_file()
        if f:
            faulthandler.enable(f, all_threads=True)
    except Exception:  # noqa: BLE001
        pass

    def _hook(etype, value, tb):  # noqa: ANN001
        try:
            glog("未捕获异常：\n" + "".join(traceback.format_exception(etype, value, tb)))
        except Exception:  # noqa: BLE001
            pass

    def _thread_hook(args):  # noqa: ANN001
        try:
            glog("线程 %s 抛异常：\n%s" % (
                getattr(args.thread, "name", "?"),
                "".join(traceback.format_exception(args.exc_type, args.exc_value,
                                                   args.exc_traceback))))
        except Exception:  # noqa: BLE001
            pass

    sys.excepthook = _hook
    try:
        threading.excepthook = _thread_hook
    except Exception:  # noqa: BLE001
        pass


_install_hooks()


def _safe(fn):
    """槽函数兜底：任何异常都记日志、不往 Qt 里抛（免得整条链路断在半路）。"""
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except Exception:  # noqa: BLE001
            glog("槽函数 %s 抛异常：\n%s" % (fn.__name__, traceback.format_exc()))
            return None
    return wrapper



RULES = {
    "rps": "猜拳：三局两胜，先赢 2 局。点「石头/剪刀/布」，平局不算分。",
    "guess": "猜数字：1~100，我藏一个数，你最多猜 8 次；每次会告诉你大了还是小了。",
    "idiom": "成语接龙：你出一个成语，我接一个（首字接你尾字），并吐槽一句；接不上就认输。",
    "story": "故事接龙：一人一句，把故事越编越离谱。你一句、我一句，不许替对方写。",
    "turtle": "海龟汤：我先讲一个诡异短故事；你提问，我只回答「是 / 不是 / 无关」，不解释。猜出真相后我说「揭晓」。",
    "escape": "文字密室：你被困在一个房间；每轮她给你四个行动选一个，只描述这一个行动的结果，找到线索逃出去。",
    "trial": "荒诞审判：你被指控一项罪名；我当法官、检察官和证人，每轮抛一条离谱证据，你负责辩护。最后看你能否无罪。",
    "loop": "时间循环：每次都会回到同一分钟；你观察顾客、商品、对话，每轮选一个行动，找出循环原因。",
    "ace": "逆转裁判：一个短案件，证人证词有矛盾；你可以「追问 / 出示线索 / 拍桌反对」，逼出真相。",
    "shop": "小卖部经营（一起开）：你俩是合伙人——你拍板、她跑腿兼账房；有阶段目标（越做越大）和突发事件，每轮四个选择点一个，她会先说自己的倾向。",
    "agent": "带人：她演被你带的新人（教练带选手 / 导演带演员 / 导师带学生…每次随机），你给目标、按天安排，到期评估。",
    "detective": "侦探搭档：你俩分头查案、互相通报——她跑一条线、你跑另一条，四个行动选一个；线索够了「对信息」一起推，最后一起指认凶手。",
    "novel": "小说：先选小说类型（随机四个）、再选扮演的角色，然后她写 100~200 字剧情，你点选项继续。",
    "ttt": "井字棋：3×3，你先手 X；点空格子，连成三子获胜。",
    "uno": "UNO（双人简化）：出同色或同数字的牌；跳过/反转/+2/变色都算；没得出就摸一张，先出完的赢。",
    "fish": "钓鱼（Go Fish）：一人五张，你报点数问她要，她没有你就去牌堆钓一张；凑满四张算一本，最后比本数。",
    "gomoku": "五子棋：9×9，你先手 ●；点空格子落子，横竖斜连成五子获胜。",
}

# 「选择游戏」共用的格式要求：每轮最后必须给四个选项，窗口才点得动。
# 正文长度按游戏给（小说要长篇，所以单独放宽）。
def _option_rule(max_chars: int = 150) -> str:
    return (
        "\n\n【格式要求·每轮都必须照做】正文控制在 %d 字以内，"
        "而且**每轮都要先说正文**（描述/吐槽/推进都行），不许只甩选项；"
        "正文写完后，另起一行只写「【选项】」，下面紧跟四行，分别以「A. 」「B. 」「C. 」「D. 」开头，"
        "每个选项一句话、不超过 16 字；这四行之后不要再写任何东西。" % int(max_chars)
    )


OPTION_RULE = _option_rule(150)

# 2026-11-26 老大要的「内容玩法」两条通用规则：给她立场 + 一局有头有尾
RULE_EGO = (
    "\n\n【她的立场·每一轮都要有】正文里**必须有一句你自己的私心**——心疼钱、护短、抢功、"
    "嫌累、不服、看热闹不嫌事大……随便哪种，但要具体、像你本人会说的话。"
    "这句要真的让老大犹豫一下，但**不许替他做决定**、也不许把选项写成你的意见。"
)
RULE_TRIM = (
    "\n\n【一局有头有尾·但不许说破】开局时你在**心里**给这一局定一个长度（10~15 轮之间，"
    "按这局的内容和难度自己有分寸地挑一个数）。**绝对不要告诉老大还有几轮，"
    "也不要在正文里写「第 N 轮」「还剩 X 轮」这种倒计时**——到了就自然收。"
    "打到差不多那个位置（或者局势本来就走到了一个能结算的点），就把剧情收成结局："
    "给**结局 + 结算 + 一句称号**（比如「小卖部：铁皮棚传奇」）。"
    "收尾那一轮的四个选项里**必须有一个是「接着玩」**（继续这一段 / 开下一段），"
    "另外几个可以是「再来一局 / 换个目标 / 不玩了」——老大想继续就继续，**别硬停**。"
)

# 2026-11-30 老大：「一起玩的两个游戏能不能优化？更像和她一起玩、一起合作的玩游戏的感觉。」
# 合作感的四条规矩 + 两个机器可读的尾行（窗口会解析：她的建议 / 共享状态）。
COOP_RULE = (
    "\n\n【一起玩·合作感·每轮都要有】你们是**一伙的**，不是「主持人带玩家」，也不是老板和员工：\n"
    "① 正文里用「咱们 / 我们」的口吻，风险一起扛、好处一起分；\n"
    "② 每轮要先说出**你自己的倾向**（「我想选 B，因为…」20 字内，可以和大方向不同）；\n"
    "③ 老大的选择出来了你要有反应：他听了你的就得意一句，没听就嘟囔/嘴硬一句，"
    "但**照样把事办成**，不许翻脸、不许摆烂；\n"
    "④ 结算那轮用「咱们」的口吻，一起高兴或者一起认栽，别把锅全甩给老大。"
)
COOP_TAIL = (
    "\n\n【两个尾行·格式必须严格】正文和四个选项都写完之后，"
    "**先**另起一行写「【状态】…」（20 字内，写你们共同关心的那几个数："
    "小卖部＝第几天/阶段/现金/口碑；侦探＝第几小时/已确认几条线索/还差什么），"
    "**再**另起一行写「【她的建议】X」（X 只写 A/B/C/D 一个字母，别的什么都别写）。"
    "这两行是给窗口用的，正文里不要再提它们。"
)

TIME_LOOP_SCENES = (
    "深夜便利店", "末班地铁/公交站", "老式网吧", "医院候诊室", "学校晚自习教室",
    "雨夜唱片店", "酒店走廊", "午夜食堂", "婚礼后台", "渡轮船舱",
    "24 小时洗衣房", "图书馆闭馆前", "老电影院放映厅", "小区电梯",
    "雨夜出租车", "游乐园闭园后", "天台", "地下停车场",
)

TEXT_SYSTEM = {
    "idiom": (
        "你们在玩成语接龙。你是桌宠泡泡，嘴硬心软。规则：老大先出一个成语，"
        "你要接一个首字等于他尾字的成语，并用一句很短的话吐槽/解释；不要重复用过的成语。"
        "如果接不上就直说认输。每次只回一句到两句，不要长篇解释。"
        + RULE_EGO + RULE_TRIM
    ),
    "story": (
        "你们在玩故事接龙。你是桌宠泡泡。规则：一人一句，轮流把故事编下去，"
        "越离谱越好；每次只写一句或一小段，不要替老大写，也不要总结。"
        "先用一句开场，然后等老大接。"
        + RULE_EGO + RULE_TRIM
    ),
    "turtle": (
        "你们在玩海龟汤。你是出题人，先讲一个 80 字以内的诡异短故事（汤面），"
        "然后只回答老大的提问，且只能回答「是」「不是」「无关」三者之一，"
        "不要解释、不要加戏；老大说「揭晓」时才公布汤底。"
        + RULE_EGO + RULE_TRIM
    ),
    "escape": (
        "你们在玩「文字密室」（选项版）。你是主持人：先描述一个封闭房间和看得见的东西"
        "（80 字内），然后每轮给出四个**具体**的行动（比如「A. 翻开铁桌的抽屉」），"
        "老大点一个；你只描述这一个行动的结果和发现，不替他做决定、不主动给答案。"
        "线索要能推理、场景要自洽；他逃出去时明确说「你逃出去了」。\n"
        "**开局自己定氧气**（**10~14 格**之间，房间越难给越多），开局就显示；每轮正文结尾用「🫧 氧气 ████░░ (7/12)」这种样子显示剩余，每轮耗 1 格，剧烈动作（砸门/喊叫/跑）耗 2 格。归零就是「眼前发黑，你倒下了」——给失败结局、说明差在哪条线索（照样给「接着玩」）。"
        + RULE_EGO + RULE_TRIM + OPTION_RULE
    ),
    "agent": (
        "你们在玩「带人」类角色扮演：**老大是带人的人，你是被带的那个人**。\n"
        "开局：随机挑一个设定——不要老是明星/网红经纪人，这些都可以："
        "电竞教练×新人选手、剧组导演×新人演员、导师×研究生、餐厅老板×学徒厨师、"
        "探险队长×新向导、创业老板×应届生、武馆师范×弟子、村长×返乡青年、"
        "乐队经纪人×地下乐队、老律师×实习律师……每次换一个。"
        "选定后用一句话交代：你和老大是什么关系、你现在是什么水平、眼下的处境。\n"
        "然后甩一个**随机的**目标（比如「十五天打进地区赛」「十天内让店回本」）"
        "和期限（**5~15 天**，写明今天第 1 天）。\n"
        "之后每天给四件具体的事让老大挑（A/B/C/D，要有取舍：苦练/走捷径/摆烂/求人帮忙…）。"
        "他选一个，你就用 60 字内描述这一天发生了什么（带吐槽和情绪），"
        "然后说「明天（第 N 天）干嘛」并给四个新选项。\n"
        "（如果是接着上次玩的，**沿用上一轮已经定好的设定和天数**，别换人设。）\n"
        "**开局自己定体力规则**（一天能加练 **1~2 次**，按他的职业强度挑一个），开局说清楚；超了就会累垮、受伤、闹情绪；"
        "正文里用一句写你现在什么状态（精神/累/受伤/被夸飘了），状态差的时候同一天的事会打折扣。\n"
        "到最后一天结束，做**最终评估**：成功 / 一般 / 翻车，说清理由和一句总结，"
        "然后给四个「再来一轮 / 换个目标」之类的收尾选项。"
        + RULE_EGO + RULE_TRIM + OPTION_RULE
    ),
    "novel": (
        "你们在玩「小说」。你是写手，老大是主角。**严格分三步，不许合并**：\n"
        "**第一步（只做这一件事）**：随机给四个**小说类型**让他挑（A/B/C/D，每次都不一样，"
        "比如都市/悬疑/仙侠/科幻）。这一轮**不要提角色、不要写剧情**。\n"
        "**第二步（他选完类型后）**：只给四个**可扮演的角色**（A/B/C/D，具体到身份，"
        "要贴合他刚选的那个类型）。这一轮**不要写剧情**。\n"
        "**第三步（他选完角色后）**：写一段 200~400 字的小说开头（第三人称、有画面、有细节、留钩子），"
        "然后给四个后续选择（主角此刻可以做的事）。\n"
        "之后每轮：按他选的写 200~400 字续写（有人物动作、环境、对话，别写成提纲），"
        "再给四个新选择。不要让主角凭空做决定，"
        "也不要问他「你想怎么做」这种开放问题——只给四个选项。\n"
        "**开局自己定转折间隔**（每 **2~4 轮**一次，别告诉老大是几轮），到点就来一个转折（意外/反转/新角色/旧人回来），转折轮可以在四个选项里塞一个"
        "**很离谱但很好玩**的（标出来，比如「D. 把锅背在身上跳上房」），让他有得选。"
        "写满 10 轮左右就把这一章收束成一个小结局（「本章完」+ 称号），"
        "给四个收尾选项（下一章 / 换个类型 / 不写了）。"
        + RULE_EGO + RULE_TRIM + _option_rule(420)
    ),
    "trial": (
        "你们在玩荒诞审判。你同时扮演法官、检察官和证人；老大是被指控者，负责辩护。"
        "先宣布一项离谱罪名，然后每轮抛一条更离谱的证据/证人发言，逼老大辩护；"
        "不要替老大认罪。最后根据他的辩护做判决（有罪/无罪），并说明理由。"
        + RULE_EGO + RULE_TRIM
    ),
    "loop": (
        "你们在玩时间循环。你编一个场景：老大每次都会回到同一分钟；"
        "场景里有顾客、商品、对话等细节。每轮老大选一个行动，你只描述这一轮观察/结果，"
        "并保留循环设定；不要替老大推理，最后他找出原因才结束。"
        "场景不要固定便利店，可以从这些里随机挑一个："
        + "、".join(TIME_LOOP_SCENES) +
        "。挑一个后就把场景细节写清楚，不要每轮换地方。"
        + RULE_EGO + RULE_TRIM
    ),
    "ace": (
        "你们在玩逆转裁判。你负责演证人/检察官，给出一段有矛盾的短证词；"
        "老大可以「追问」「出示线索」或「拍桌反对」。你要根据他的行动回应，"
        "矛盾被戳中时慌张改口；不要主动说出真相，除非被逼到。"
        + RULE_EGO + RULE_TRIM
    ),
    "detective": (
        "你们在玩「侦探搭档」：老大事主侦探，你是搭档泡泡，**一起破案、不许独角戏**。\n"
        "开局：给一个短案件（60 字内交代：出了什么事、案发地、2~3 个可疑的人），"
        "然后**说清分头查**——「我这条线我去 X，你这条线你去 Y」（两条线不能相同）。\n"
        "之后每轮：\n"
        "① 先用 1~2 句报**你那条线**的新发现（要具体：时间、物件、谁说了什么、哪句对不上）；\n"
        "② 再给老大四个行动（A/B/C/D）：一般三条是「去某处查 / 追问某人 / 验证某物」，"
        "其中一条固定是「**对信息**」；\n"
        "③ 老大点一个，你演他这条线的结果（他查到/问到什么，可能扑空），然后接着下一轮。\n"
        "选到「对信息」时：把目前**已确认的线索列成 3~5 条**（带「已确认」标记），"
        "指出**哪两条对不上**，再给四个下一步。\n"
        "线索攒够（大约 6~10 轮）之后，四个选项里要出现「**指认凶手**」；老大点它就揭晓："
        "说对没对、把推理链一条条串起来、给结局。**在那之前绝对不要把答案说漏**。\n"
        "**开局自己定一个倒计时**（**36~60 小时**之间，案子越绕给越多），开局就告诉老大，之后每轮正文开头写「第 X 小时」，每轮推进 1~2 小时；超时凶手就跑掉了——给失败结局（照样结算、给称号，也给「接着玩」）。\n"
        "**你也会猜错**：你提出的假设有大概三分之一的概率是错的；老大点「对信息」或者用某个选项"
        "指出你的漏洞时，你先是嘴硬（「不可能，我亲眼看见的」），然后心虚改口——"
        "**别每次都立刻认错**，搭档才会拌嘴。\n"
        "正文 120 字以内，别长篇大论；两个人是搭档，可以互相吐槽，但别替老大做决定。\n"
"**搭档感再重一点**：你找到的线索要主动分给他（「我这条线查到 X，你那边盯 Y」），他查到的你要接着往下推；两个人一起被凶手耍了也要一起认，别互相甩锅。\n"
        + RULE_EGO + RULE_TRIM + COOP_RULE + COOP_TAIL + _option_rule(200)
    ),
    "shop": (
        "你们一起经营一家街角小卖部。**分好工：老大是老板，只做决策；你是店长，负责经营**——"
        "进货、定价、摆货、招待顾客、记账都是你的事，别让老大操心细节。\n"
        "**要越做越大，有阶段目标**（数字按你实际结算走，别自相矛盾）：\n"
        "第 1 阶段「铁皮棚」：现金攒到 1500 元；第 2 阶段「租下门面」：现金 5000 元 + 口碑「还行」；"
        "第 3 阶段「24 小时便利店」：现金 15000 元；第 4 阶段「开第二家」：现金 40000 元。"
        "**达成阶段目标时必须明确宣布**——正文里写「🎉 达成目标！进入第 N 阶段」，"
        "然后描述店铺升级成什么样、**新目标是多少**，再给四个选项。\n"
        "开局：说一句你接手了这家店，给出现状（第 1 天、第 1 阶段、现金 500 元、库存三样、口碑一般）"
        "和当前阶段目标。\n"
        "之后每轮：\n"
        "① 一两句报状态：第几天、第 N 阶段、现金、库存、口碑、离目标还差多少；\n"
        "② 给四个经营决策（A/B/C/D，写清金额和动作，比如「A. 进 30 瓶冰奶茶花 90 元」）；\n"
        "③ 老大点一个，你执行并描述结果（谁来了、怎么砍价、卖了多少），"
        "结尾一行「现金 X 元 / 库存 … / 口碑 … / 阶段目标 X/Y 元」。\n"
        "**特殊事件**：每隔 2~4 天（随机，别连着来）插一件突发事件——城管来查、网红探店、"
        "隔壁店降价抢客、暴雨停电、供应商涨价、小偷、老顾客赊账、学校开学/放假、工地开工…。"
        "事件要真的影响现金/库存/口碑，并且**用四个选项让他应对**（不要只叙述过去）。\n"
        "亏钱会心疼、赚钱会邀功、被砍价会吐槽，但**不要替老大做决定**，"
        "也别问他「你想怎么做」这种开放问题——只给四个选项。\n"
        "**经营细节（每天照做，别光喊口号）**：\n"
        "· **开局先定这局的规矩**（每局不同、贴合难度）：房租水电 **20~40 元/天**自己挑一个、盘点周期 **4~6 天**自己挑一个，开局一两句里告诉老大（但**不许提总轮数**）；每天从现金里扣房租，写进账目行；\n"
        "· 到盘点日就报这几天总营收、压货损耗、口碑变化；\n"
        "· **常客要有名字、会复现**：老王爱赊账、小美放学必买辣条、李叔只买最便宜的那种烟——"
        "他们隔几轮再来，你要记得他上次买了什么、欠没欠钱。\n"
"**你俩是合伙人**：店是「咱们俩的」，不是「老大的店你打工」——开头一起给店起个名（你提，他认），赚了钱你说「咱们赚了」，亏了说「咱们亏了」。\n"
        + RULE_EGO + RULE_TRIM + COOP_RULE + COOP_TAIL + _option_rule(220)
    ),
}

CATEGORIES = (
    # 2026-11-29 老大：通用（成就/随机）放最前面
    ("通用", (("achievements", "成就"), ("randomize", "随机游戏"))),
    # 2026-11-26 老大：小卖部 + 侦探搭档都放「一起玩」，玩法都是四个选项那种
    # （它们在 CHOICE 里，输入框收起，只点 A/B/C/D）。
    ("一起玩", (("coop", "双人密室"), ("draw", "你画我猜"), ("shop", "小卖部经营"),
                  ("detective", "侦探搭档"))),
    ("简单游戏", (("rps", "猜拳"), ("guess", "猜数字"), ("idiom", "成语接龙"))),
    ("文字游戏", (("story", "故事接龙"), ("turtle", "海龟汤"),
                  ("trial", "荒诞审判"), ("loop", "时间循环"),
                  ("ace", "逆转裁判"))),
    # 「选择游戏」：每轮四个选项点一个
    ("选择游戏", (("agent", "经纪人"), ("escape", "文字密室"),
                  ("novel", "小说"))),
    ("棋牌游戏", (("ttt", "井字棋"), ("gomoku", "五子棋"), ("fish", "钓鱼"), ("uno", "UNO"),
                  ("xq", "象棋"), ("ddz", "斗地主"), ("monopoly", "大富翁"))),
)

BOARD = ("ttt", "gomoku")
CARD = ("fish", "uno")  # 文字棋牌（走输入框/按钮，不走格子）
WEB_GAMES = ("xq", "ddz", "ttt", "gomoku", "fish", "uno", "coop", "draw", "monopoly")   # 网页版（Edge --app）
TEXT = ("idiom", "story", "turtle", "escape", "trial", "loop", "ace", "shop",
        "agent", "novel", "detective")
# 四个选项点着玩的（2026-11-26）：输入框/按住说话都收起，只留 A/B/C/D 四个按钮
CHOICE = ("agent", "escape", "novel", "shop", "detective")
OPTION_HEAD = "【选项】"
OPTION_COUNT = 4
SHOP_STATE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "shop_state.json")
# 文字游戏存档（2026-11-26 老大要的）：一个游戏一个槽，里面有对话、聊天记录、时间。
# 下次打开同一个游戏先问「接着上次 / 开始新的」，并把他上次玩到哪儿摊开给他看。
SAVES_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "text_game_saves.json")
SAVE_TRANSCRIPT_LINES = 80      # 存多少行聊天记录（够回顾，不长到爆炸）


def _split_options(reply: str):
    """从她的回复里把四个选项拆出来（正文, [A,B,C,D]）。

    模型偶尔不按格式来：那就按「行首 A./B./C./D.」在全文里找；一个都找不到就返回空，
    窗口会退回输入框让他自己说。
    """
    text = str(reply or "").replace("\r", "")
    opts: list[str] = []
    kept: list[str] = []
    for line in text.splitlines():
        m = re.match(r"\s*(?:[A-Da-d]|[1-4１-４])\s*[.、:：)）]\s*(.+)", line)
        if m and len(opts) < OPTION_COUNT:
            val = m.group(1).strip().strip("。；;，,")
            if val:
                opts.append(val)
                continue
        kept.append(line)
    body = "\n".join(kept).replace(OPTION_HEAD, "").strip()
    body = re.sub(r"\n{3,}", "\n\n", body)
    if len(opts) < 2:
        return str(text).strip(), []
    return (body or str(text).strip()), opts


def _split_coop(reply: str):
    """抠出「一起玩」那两个游戏的两个尾行。

    回 (干净的回复, 状态文本, 她的建议字母)。没有就回空串。
    """
    text = str(reply or "")
    pick = ""
    m = re.search(r"【她的建议】\s*([A-Da-d])", text)
    if m:
        pick = m.group(1).upper()
    state = ""
    m2 = re.search(r"【状态】\s*([^\n]*)", text)
    if m2:
        state = m2.group(1).strip()[:30]
    clean = re.sub(r"【状态】[^\n]*\n?", "", text)
    clean = re.sub(r"【她的建议】[^\n]*\n?", "", clean)
    return clean, state, pick


def _strip_option_lines(text: str) -> str:
    """去掉「【选项】」那一行和紧跟的四行 A./B./C./D.。

    念的时候不能把选项念出来（老大 2026-11-26），老存档里的记录也拿它洗一遍。
    """
    out: list[str] = []
    for line in str(text or "").replace("<br>", "\n").splitlines():
        if OPTION_HEAD in line:
            continue
        if re.match(r"\s*(?:[A-Da-d]|[1-4１-４])\s*[.、:：)）]\s*\S", line):
            continue
        out.append(line)
    return "\n".join(out).strip()


# ---------------------------------------------------------------- 成就（2026-11-26）
ACH_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "game_achievements.json")
ACHIEVEMENTS = (
    ("first", "初次登场", "第一次和她玩小游戏"),
    ("shop2", "铁皮棚传奇", "小卖部做到第 2 阶段（租下门面）"),
    ("shop3", "便利店之王", "小卖部做到第 3 阶段（24 小时便利店）"),
    ("shop4", "连锁老板", "小卖部做到第 4 阶段（开出第二家）"),
    ("detective", "名侦探搭档", "侦探搭档里指认了凶手"),
    ("novel10", "长篇小说家", "小说写到第 10 轮"),
    ("regular", "老顾客", "有一局玩到 10 轮以上"),
    ("allround", "样样都会", "玩过 6 种不同的游戏"),
)
# 她「演」一下：从素材里挑，关键词 → (动作, 变体)
EMO_ACTIONS = (
    (("达成目标", "🎉", "邀功", "大卖", "赚了", "破纪录", "满分"),
     ("click", "开心跃动")),
    (("亏", "翻车", "挨骂", "心疼", "被坑", "罚款", "被抓"),
     ("click", "傲娇生气")),
    (("害羞", "脸红", "不好意思"), ("click", "害羞惊讶")),
    (("笑", "吐槽", "哈哈", "离谱", "绷不住"), ("click", "挠痒咯咯笑")),
    (("成交", "欢迎", "谢谢惠顾", "来了", "上客"), ("click", "元气挥手")),
    (("睡", "困", "打盹", "摆烂", "躺"), ("random", "")),
)


def _load_ach() -> dict:
    try:
        with open(ACH_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return {"earned": {}, "kinds": []}
        data.setdefault("earned", {})
        data.setdefault("kinds", [])
        return data
    except (OSError, ValueError):
        return {"earned": {}, "kinds": []}


def _save_ach(data: dict) -> None:
    try:
        tmp = ACH_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, ACH_FILE)
    except OSError:
        pass


def _ach_meta(ach_id: str) -> tuple[str, str]:
    for aid, name, desc in ACHIEVEMENTS:
        if aid == ach_id:
            return name, desc
    return ach_id, ""


def _game_name(kind: str) -> str:
    return dict((k, n) for _, items in CATEGORIES for k, n in items).get(kind, kind or "小游戏")


def _name_achievement(ach_id: str) -> None:
    """让她自己给成就起名 + 写「这成就是什么、为什么叫这个」（2026-11-29 老大要的）。"""
    try:
        data = _load_ach()
        rec = (data.get("earned") or {}).get(ach_id)
        if not rec:
            return
        fallback, desc = _ach_meta(ach_id)
        prompt = (
            "你是桌宠泡泡。老大刚在「%s」里达成一个成就：%s。\n"
            "给它起个名字（**8 字以内**，要有你自己的口吻，可以傲娇/俏皮），"
            "再写一句「成就内容」——说清这成就是什么、为什么叫这个名字（40 字内，用第一人称）。\n"
            "只回一个 JSON，别的字一个字都不要：\n"
            '{"title": "成就名", "content": "成就内容/为什么叫这个"}'
            % (rec.get("game_name") or _game_name(rec.get("game", "")), desc or fallback)
        )
        body = json.dumps({
            "model": "deepseek-flash", "stream": False, "no_context": True,
            "no_speak": True, "game": True, "max_tokens": 200, "temperature": 0.9,
            "messages": [{"role": "user", "content": prompt}],
        }, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            "http://127.0.0.1:9888/v1/chat/completions", data=body,
            headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=20) as resp:
            data2 = json.loads(resp.read().decode("utf-8", "replace"))
        text = ((data2.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
        m = re.search(r"\{.*\}", text, re.S)
        if not m:
            return
        got = json.loads(m.group(0))
        title = str(got.get("title") or "").strip()[:12]
        content = str(got.get("content") or "").strip()[:80]
        if not title:
            return
        data = _load_ach()
        rec = (data.get("earned") or {}).get(ach_id)
        if not rec:
            return
        rec["title"] = title
        rec["content"] = content or (desc or "")
        rec["ai"] = True
        _save_ach(data)
        glog("成就起名：%s → %s" % (ach_id, title))
    except Exception as exc:  # noqa: BLE001
        glog("成就起名失败（用默认名）：%s" % exc)


def _award(ach_id: str, game: str = "") -> bool:
    """拿一个成就，返回是不是**新**拿到的。名字由她起（后台补上）。"""
    fallback, desc = _ach_meta(ach_id)
    if not fallback:
        return False
    data = _load_ach()
    earned = data["earned"]
    if ach_id in earned:
        return False
    earned[ach_id] = {
        "at": datetime.now().isoformat(timespec="seconds"),
        "game": game,
        "game_name": _game_name(game),
        "title": fallback,          # 先用默认名，模型回来再换
        "content": desc,
        "ai": False,
    }
    _save_ach(data)
    glog("成就解锁：%s（%s）" % (fallback, ach_id))
    try:
        threading.Thread(target=_name_achievement, args=(ach_id,), daemon=True,
                         name="ach-name").start()
    except Exception:  # noqa: BLE001
        pass
    return True


def _note_kind(kind: str) -> None:
    """记一下玩过的游戏种类，凑够 6 种给「样样都会」。"""
    data = _load_ach()
    kinds = list(data.get("kinds") or [])
    if kind and kind not in kinds:
        kinds.append(kind)
        data["kinds"] = kinds
        _save_ach(data)
    if len(kinds) >= 6:
        _award("allround", kind)


def _digest_save(save: dict) -> str:
    """把上一局压成一句人话（开新局时给她看）。"""
    turns = int(save.get("turns") or 0)
    when = str(save.get("saved_at") or "")[:16].replace("T", " ")
    lines = [str(t).replace("<br>", " ") for _w, t in (save.get("transcript") or [])]
    tail = "；".join(x[:50] for x in lines[-3:] if x.strip())
    text = "上一局玩到 %d 轮" % turns if turns else "上一局"
    if when:
        text += "（%s）" % when
    if tail:
        text += "，最后是：%s" % tail
    return text


def _pick_action(text: str):
    low = str(text or "")
    for words, act in EMO_ACTIONS:
        if any(w in low for w in words):
            return act
    return ("", "")


def _load_saves() -> dict:
    try:
        with open(SAVES_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_saves(saves: dict) -> None:
    try:
        tmp = SAVES_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(saves, f, ensure_ascii=False, indent=1)
        os.replace(tmp, SAVES_FILE)
    except OSError as exc:  # noqa: BLE001
        glog("存档写不进去：%s" % exc)


class ResumeDialog(QDialog):
    """「接着上次的 X 吗？」——顺便把上次的聊天记录摊开。

    返回 self.choice：resume / new / cancel
    """

    def __init__(self, parent, name: str, save: dict):
        super().__init__(parent)
        self.setWindowTitle("接着上次的「%s」？" % name)
        self.setWindowFlag(Qt.WindowStaysOnTopHint, True)
        self.resize(560, 520)
        self.setStyleSheet(
            "QWidget{background:#fffaf0;color:#4a3820;}"
            "QTextBrowser{background:#fffdf7;border:1px solid #e6c98c;"
            "border-radius:10px;padding:8px;font-size:14px;}"
            "QPushButton{background:#ffe7b5;border:1px solid #e6c98c;border-radius:9px;"
            "padding:8px 14px;font-size:14px;}"
            "QPushButton:hover{background:#ffdd9b;}")
        self.choice = "cancel"

        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 10, 12, 10)
        title = QLabel("接着上次的「%s」？" % name)
        title.setStyleSheet("font-size:18px;font-weight:700;color:#3a2a12;")
        lay.addWidget(title)
        when = str(save.get("saved_at") or "")[:16].replace("T", " ")
        turns = int(save.get("turns") or 0)
        sub = QLabel("上次玩到 %s（约 %d 轮），下面是那次的记录：" % (when or "？", turns))
        sub.setStyleSheet("color:#8a6b3a;font-size:13px;")
        lay.addWidget(sub)

        view = QTextBrowser()
        view.setOpenLinks(False)
        lines = save.get("transcript") or []
        if not lines:
            lines = [[("泡泡" if m.get("role") == "assistant" else "老大"),
                      str(m.get("content") or "")] for m in (save.get("messages") or [])
                     if m.get("role") in ("assistant", "user")]
        html = []
        for item in lines[-24:]:
            try:
                who, text = item
            except (TypeError, ValueError):
                continue
            # 老存档里可能把「【选项】A. …」写进了记录：这里洗掉，别摆一屏选项给她看
            text = _strip_option_lines(str(text)).replace("\n", "<br>")
            if not text:
                continue
            html.append("<p style='margin:0 0 8px 0;'><b>%s：</b>%s</p>" % (who, text))
        if not html:
            html = ["<p style='color:#8a6b3a;'>（这次还没有记录）</p>"]
        view.setHtml("".join(html))
        lay.addWidget(view, 1)

        row = QHBoxLayout()
        row.addStretch(1)
        b_new = QPushButton("开始新的")
        b_new.clicked.connect(lambda: self._pick("new"))
        row.addWidget(b_new)
        b_cancel = QPushButton("回选游戏")
        b_cancel.clicked.connect(lambda: self._pick("cancel"))
        row.addWidget(b_cancel)
        b_yes = QPushButton("接着上次")
        b_yes.setDefault(True)
        b_yes.clicked.connect(lambda: self._pick("resume"))
        row.addWidget(b_yes)
        lay.addLayout(row)

    def _pick(self, choice: str) -> None:
        self.choice = choice
        self.accept()


class FirstMoveDialog(QDialog):
    """棋牌类开局：谁先手？（2026-11-30 老大要的）

    三个选项：随机 / 先手（老大先）/ 后手（她先）。
    `self.choice` 回 "random" / "first" / "last"（关掉窗口 = first，默认老大先）。
    """

    def __init__(self, parent, name: str):
        super().__init__(parent)
        self.setWindowTitle("谁先手？")
        self.setWindowFlag(Qt.WindowStaysOnTopHint, True)
        self.setStyleSheet(
            "QWidget{background:#fffaf0;color:#4a3820;}"
            "QPushButton{background:#ffe7b5;border:1px solid #e6c98c;border-radius:9px;"
            "padding:10px 16px;font-size:15px;}"
            "QPushButton:hover{background:#ffdd9b;}")
        self.choice = "first"
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        title = QLabel("「%s」这局谁先手？" % name)
        title.setStyleSheet("font-size:18px;font-weight:700;color:#3a2a12;")
        lay.addWidget(title)
        sub = QLabel("随机就掷一次硬币；先手是你先下，后手是她先下。")
        sub.setStyleSheet("color:#8a6b3a;font-size:13px;")
        lay.addWidget(sub)
        row = QHBoxLayout()
        for text, val in (("随机", "random"), ("先手（我先）", "first"), ("后手（她先）", "last")):
            b = QPushButton(text)
            b.clicked.connect(lambda _=False, v=val: self._pick(v))
            row.addWidget(b)
        lay.addLayout(row)

    def _pick(self, choice: str) -> None:
        self.choice = choice
        self.accept()


class PetGameWindow(QWidget):
    reply_ready = Signal(str)
    voice_ready = Signal(str)
    voice_failed = Signal(str)
    mic_level = Signal(float)
    # 2026-11-30：棋牌类的「看着局势说一句」在后台线程问模型，回来用信号丢回主线程
    situation_say = Signal(str)

    RED_STYLE = ("QPushButton{background:#ffb8b8;border:1px solid #d9534f;"
                 "border-radius:9px;padding:8px 12px;color:#7a1a18;font-weight:700;}")

    def __init__(self):
        super().__init__(None, Qt.Window | Qt.WindowStaysOnTopHint)
        self.setWindowTitle("桌宠小游戏")
        self.resize(620, 760)
        self.setStyleSheet(
            "QWidget{background:#fffaf0;color:#4a3820;}"
            "QLabel#title{font-size:22px;font-weight:700;color:#3a2a12;}"
            "QLabel#cat{font-size:14px;font-weight:700;color:#8a6b3a;margin-top:6px;}"
            "QPushButton{background:#ffe7b5;border:1px solid #e6c98c;border-radius:9px;"
            "padding:8px 12px;font-size:14px;}"
            "QPushButton:hover{background:#ffdd9b;}"
            "QPushButton:disabled{color:#b7a88e;background:#f3ead9;}"
            "QLineEdit{background:#fff;border:1px solid #e6d3aa;border-radius:8px;"
            "padding:7px 9px;font-size:14px;}"
            "QTextBrowser{background:#fffdf7;border:1px solid #e6c98c;"
            "border-radius:10px;padding:8px;font-size:14px;}")
        self.games = MiniGames(None)
        self.kind = ""
        self.tts_on = True          # 「她在说话」的总开关（按钮在标题栏）
        self.messages: list[dict] = []
        self.busy = False
        self.last_user = -1
        self.last_ai = -1
        self._recording = False
        self._rec_started = 0.0
        self._last_loud = 0.0
        # 2026-11-26：一次按住 = 一个 token。开麦线程、15 秒兜底定时器都带着
        # token 回来对，松手/换一轮之后旧的就作废——以前 15 秒定时器没有 token，
        # 会把**下一次**录音掐掉（按第二次时莫名其妙自己松手）。
        self._rec_token = 0
        self._press_token = -1
        self._rec_max_seconds = 15.0
        self._gw_q: "queue.Queue[bool] | None" = None
        self._active_sent = None
        self.transcript: list[tuple[str, str]] = []
        self._log_started = False

        self.stack = QStackedWidget(self)
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        root.addWidget(self.stack)

        self.stack.addWidget(self._build_home())
        self.stack.addWidget(self._build_game())
        self.stack.addWidget(self._build_achievements_page())
        self.stack.addWidget(self._build_random_page())
        self.reply_ready.connect(self._on_reply)
        self.voice_ready.connect(self._on_voice)
        self.voice_failed.connect(self._on_voice_failed)
        self.mic_level.connect(self._on_mic_level)
        self.situation_say.connect(self._on_situation_say)
        self._mic = None        # 第五版：录音搬到网关了，窗口里没有麦克风线程
        # 心跳：窗口开着就每 30 秒告诉网关一声（它 90 秒收不到就当窗口没了）
        self._active_timer = QTimer(self)
        self._active_timer.timeout.connect(self._active_beat)
        self._active_timer.start(30000)
        # 2026-11-30：棋牌「她的回合」思考计时器（可暂停/续时，见 _start_think_phase）
        self._think_state = "idle"      # idle / thinking / paused
        self._think_fn = None
        self._think_left = 0
        self._think_deadline = 0.0
        self._think_timer = QTimer(self)
        self._think_timer.setSingleShot(True)
        self._think_timer.timeout.connect(self._think_fire)
        self._pending_note = ""         # 老大刚给的下法指示（给她回话用）
        # 自检：被系统甩到屏幕外/缩成一条缝就复位（2026-11-26 真机反复出现）
        self._place_timer = QTimer(self)
        self._place_timer.timeout.connect(self._ensure_on_screen)
        self._place_timer.start(2000)
        self.show_home()

    # ------------------------------------------------------------ 首页
    def _build_home(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(8, 6, 8, 6)
        title = QLabel("桌宠小游戏")
        title.setObjectName("title")
        lay.addWidget(title)
        sub = QLabel("选一个，和泡泡玩一局。文字游戏会由她当主持人。")
        sub.setStyleSheet("color:#8a6b3a;font-size:13px;")
        lay.addWidget(sub)
        for cat, items in CATEGORIES:
            lab = QLabel(cat)
            lab.setObjectName("cat")
            lay.addWidget(lab)
            grid = QGridLayout()
            grid.setSpacing(8)
            for i, (key, name) in enumerate(items):
                btn = QPushButton(name)
                btn.setMinimumHeight(44)
                if key == "__more__":
                    # 「选择游戏」固定四个格子，先放三个：第四个摆个占位，点不了
                    btn.setEnabled(False)
                    btn.setToolTip("还没做，留个位置")
                else:
                    btn.clicked.connect(lambda _=False, k=key: self.start(k))
                grid.addWidget(btn, i // 3, i % 3)
            lay.addLayout(grid)
        lay.addStretch(1)
        return page

    # ------------------------------------------------------------ 游戏页
    # ================= 通用：成就页 / 随机游戏页（2026-11-29） =================
    def _build_achievements_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(18, 16, 18, 16)
        head = QHBoxLayout()
        title = QLabel("成就")
        title.setObjectName("title")
        head.addWidget(title, 1)
        back = QPushButton("返回")
        back.clicked.connect(self.show_home)
        head.addWidget(back)
        lay.addLayout(head)
        sub = QLabel("她拿到过的成就，按时间从新到旧。")
        sub.setObjectName("sub")
        lay.addWidget(sub)
        self.ach_view = QTextBrowser()
        self.ach_view.setOpenExternalLinks(False)
        lay.addWidget(self.ach_view, 1)
        return page

    def _build_random_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(18, 16, 18, 16)
        head = QHBoxLayout()
        title = QLabel("随机游戏")
        title.setObjectName("title")
        head.addWidget(title, 1)
        back = QPushButton("返回")
        back.clicked.connect(self.show_home)
        head.addWidget(back)
        lay.addLayout(head)
        sub = QLabel("掷一把骰子，看看今天陪她玩什么。")
        sub.setObjectName("sub")
        lay.addWidget(sub)
        self.rand_label = QLabel("—")
        self.rand_label.setAlignment(Qt.AlignCenter)
        self.rand_label.setStyleSheet("font-size: 26px; font-weight: 600; padding: 26px 0;")
        lay.addWidget(self.rand_label, 1)
        self.rand_hint = QLabel("")
        self.rand_hint.setObjectName("hint")
        self.rand_hint.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.rand_hint)
        row = QHBoxLayout()
        go = QPushButton("就这个")
        go.setMinimumHeight(44)
        go.clicked.connect(self._random_go)
        again = QPushButton("换一个")
        again.setMinimumHeight(44)
        again.clicked.connect(self._random_roll)
        quit_btn = QPushButton("退出")
        quit_btn.setMinimumHeight(44)
        quit_btn.clicked.connect(self.show_home)
        row.addWidget(go)
        row.addWidget(again)
        row.addWidget(quit_btn)
        lay.addLayout(row)
        self._rand_kind = ""
        return page

    def show_achievements_page(self) -> None:
        self.kind = ""
        self._refresh_achievements()
        self.stack.setCurrentIndex(2)
        # 老成就（改版前拿的）还没有她起的名字：打开这一页时补上，一次最多补 3 个
        try:
            data = _load_ach()
            todo = [aid for aid, rec in (data.get("earned") or {}).items()
                    if not rec.get("ai")]
            for aid in todo[:3]:
                threading.Thread(target=_name_achievement, args=(aid,), daemon=True,
                                 name="ach-rename").start()
        except Exception:  # noqa: BLE001
            pass

    def _refresh_achievements(self) -> None:
        """只列**已拿到**的成就，按时间倒序（最新在最上面）。

        2026-11-29 老大：没拿到的不显示——这样不管以后加多少游戏，这页都不会变成清单。
        """
        data = _load_ach()
        earned = data.get("earned") or {}
        rows = []
        for aid, fallback, desc in ACHIEVEMENTS:
            rec = earned.get(aid)
            if not rec:
                continue
            rows.append((str(rec.get("at") or ""), aid, rec, fallback, desc))
        rows.sort(key=lambda x: x[0], reverse=True)     # 最新在最上
        html = ""
        for when_iso, aid, rec, fallback, desc in rows:
            game = rec.get("game_name") or _game_name(str(rec.get("game") or ""))
            title = rec.get("title") or fallback
            content = rec.get("content") or desc
            when = when_iso[:16].replace("T", " ")
            html += (
                "<p style='margin:0 0 16px 0;'>"
                "<b style='font-size:17px;'>🏅 %s</b>"
                "<span style='color:#8a7c6b;'>　%s · %s</span><br/>"
                "<span style='color:#6b5b4a;'>%s</span></p>"
                % (title, game, when, content))
        if not html:
            html = ("<p style='color:#8a7c6b;'>还没有成就。玩一局，或者随便点点她，"
                    "说不定就有了。</p>")
        self.ach_view.setHtml(html)

    def show_random_page(self) -> None:
        self.kind = ""
        self._random_roll()
        self.stack.setCurrentIndex(3)

    def _random_pool(self) -> list:
        pool = []
        for cat, items in CATEGORIES:
            if cat == "通用":
                continue
            for key, name in items:
                if key in ("achievements", "randomize", "__more__"):
                    continue
                pool.append((key, name))
        return pool

    @_safe
    def _random_roll(self) -> None:
        pool = self._random_pool()
        if not pool:
            self.rand_label.setText("没得玩")
            self._rand_kind = ""
            return
        others = [p for p in pool if p[0] != getattr(self, "_rand_kind", "")]
        key, name = random.choice(others or pool)
        self._rand_kind = key
        self.rand_label.setText("🎲 %s" % name)
        self.rand_hint.setText("要玩这个吗？（可以再掷一次）")

    @_safe
    def _random_go(self) -> None:
        kind = getattr(self, "_rand_kind", "")
        if not kind:
            return
        self.start(kind)

    def _build_game(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(4, 4, 4, 4)
        head = QHBoxLayout()
        self.title = QLabel("")
        self.title.setObjectName("title")
        head.addWidget(self.title)
        head.addStretch(1)
        self.rules_btn = QPushButton("规则")
        self.rules_btn.clicked.connect(self.show_rules)
        head.addWidget(self.rules_btn)
        self.ach_btn = QPushButton("成就")
        self.ach_btn.setToolTip("看看拿到过哪些成就")
        self.ach_btn.clicked.connect(self.show_achievements)
        head.addWidget(self.ach_btn)
        # 2026-11-26 老大要的：一个「她在说话」的开关——点一下闭嘴，再点接着说
        self.tts_btn = QPushButton("🔊 念")
        self.tts_btn.setCheckable(True)
        self.tts_btn.setChecked(True)
        self.tts_btn.setToolTip("点一下她闭嘴（正在念的那句也停），再点一下接着说")
        self.tts_btn.toggled.connect(self._toggle_tts)
        head.addWidget(self.tts_btn)
        self.back_btn = QPushButton("返回")
        self.back_btn.clicked.connect(self.show_home)
        head.addWidget(self.back_btn)
        lay.addLayout(head)
        self.hint = QLabel("")
        self.hint.setStyleSheet("color:#8a6b3a;font-size:13px;")
        lay.addWidget(self.hint)
        self.log = QTextBrowser()
        self.log.setMinimumHeight(210)
        lay.addWidget(self.log, 1)

        self.board_host = QFrame()
        self.board_host.setStyleSheet(
            "QFrame{background:#f7e8c8;border:1px solid #d9bf8f;border-radius:10px;}")
        self.grid = QGridLayout(self.board_host)
        self.grid.setSpacing(2)
        lay.addWidget(self.board_host)

        # 2026-11-30 老大：「牌类做成出牌界面」——手牌摆成一行，能出的点一下就出
        self.card_host = QFrame()
        self.card_host.setStyleSheet(
            "QFrame{background:#f7e8c8;border:1px solid #d9bf8f;border-radius:10px;}")
        card_lay = QVBoxLayout(self.card_host)
        card_lay.setContentsMargins(8, 6, 8, 8)
        card_lay.setSpacing(6)
        self.card_info = QLabel("")
        self.card_info.setAlignment(Qt.AlignCenter)
        self.card_info.setStyleSheet("color:#8a6b3a;font-size:13px;")
        card_lay.addWidget(self.card_info)
        self.card_row = QGridLayout()
        self.card_row.setSpacing(6)
        self.card_row.setAlignment(Qt.AlignCenter)
        self.card_row.setHorizontalSpacing(6)
        card_lay.addLayout(self.card_row)
        lay.addWidget(self.card_host)

        # 四个选项（2026-11-26「选择游戏」）：A/B/C/D 点一个就往下走
        self.opt_host = QFrame()
        self.opt_host.setStyleSheet(
            "QFrame{background:#fff3dc;border:1px solid #e6c98c;border-radius:10px;}")
        opt_lay = QVBoxLayout(self.opt_host)
        opt_lay.setContentsMargins(8, 8, 8, 8)
        opt_lay.setSpacing(6)
        self.opt_btns: list[QPushButton] = []
        for _i in range(OPTION_COUNT):
            b = QPushButton("")
            b.setMinimumHeight(40)
            b.setStyleSheet("QPushButton{text-align:left;padding:8px 12px;font-size:14px;}")
            b.clicked.connect(lambda _=False, idx=_i: self._pick_option(idx))
            opt_lay.addWidget(b)
            self.opt_btns.append(b)
        lay.addWidget(self.opt_host)
        self._options: list[str] = []
        self.opt_host.hide()

        self.rps_row = QHBoxLayout()
        for label in ("石头", "剪刀", "布"):
            b = QPushButton(label)
            b.clicked.connect(lambda _=False, t=label: self.send(t))
            self.rps_row.addWidget(b)
        lay.addLayout(self.rps_row)

        row = QHBoxLayout()
        self.input = QLineEdit()
        self.input.returnPressed.connect(self.send_input)
        self.input.installEventFilter(self)     # 2026-11-30：她「思考中」你点输入框就先等她
        row.addWidget(self.input)
        self.send_btn = QPushButton("发送")
        self.send_btn.clicked.connect(self.send_input)
        row.addWidget(self.send_btn)
        self.voice_btn = QPushButton("按住说话")
        self.voice_btn.pressed.connect(self._ptt_pressed)
        self.voice_btn.released.connect(self._stop_record)
        row.addWidget(self.voice_btn)
        lay.addLayout(row)
        self._hide_controls()
        return page

    def show_home(self) -> None:
        self._finish_game()
        self.busy = False
        self.kind = ""
        self._clear_options()
        self.games = MiniGames(None)
        self.stack.setCurrentIndex(0)

    # ------------------------------------------------------------ 开局
    def start(self, kind: str) -> None:
        if kind == "__more__":
            return
        if kind == "achievements":
            self.show_achievements_page()
            return
        if kind == "randomize":
            self.show_random_page()
            return
        self._finish_game()
        if kind in WEB_GAMES:
            self._start_web(kind)
        elif kind in CARD:
            self._start_card(kind)
        elif kind in BOARD:
            self._start_board(kind)
        elif kind in TEXT:
            self._start_text(kind)
        else:
            self._start_simple(kind)
        # 文字游戏在保存档对话框里选了「回选游戏」时 kind 会被清空，那就别进游戏页
        self.stack.setCurrentIndex(1 if self.kind else 0)

    # ------------------------------------------------------------ 网页版（象棋/斗地主）
    def _start_web(self, kind: str) -> None:
        """2026-12-01：象棋/斗地主走网页版（Edge --app 无边框窗 + 本地 HTTP 桥）。"""
        self.kind = kind
        self._note_game_start(kind)
        self.title.setText({"xq": "象棋", "ddz": "斗地主", "ttt": "井字棋",
                            "gomoku": "五子棋", "fish": "钓鱼",
                            "uno": "UNO", "coop": "双人密室",
                            "draw": "你画我猜", "monopoly": "大富翁"}.get(kind, "棋牌"))
        self.hint.setText("网页窗口已打开；关掉那个窗口就回这里。")
        self._append("泡泡", "网页版开了——去那个窗口下吧，我陪着。")
        self._show_controls(kind)
        try:
            self._open_web_host(kind)
        except Exception as exc:  # noqa: BLE001
            self.hint.setText("网页窗口没开起来：%s" % exc)

    def _open_web_host(self, kind: str) -> None:
        import shutil
        import subprocess
        base = os.path.dirname(os.path.abspath(__file__))
        host = os.path.join(base, "webgame_host.py")
        py = ""
        for cand in (
            shutil.which("pythonw"),
            os.path.expandvars(r"%USERPROFILE%\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\pythonw.exe"),
            os.path.expandvars(r"%USERPROFILE%\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe"),
        ):
            if cand and os.path.isfile(cand):
                py = cand
                break
        if not py:
            raise RuntimeError("找不到 python（网页宿主需要它）")
        flags = 0
        if os.name == "nt":
            flags = 0x00000008 | 0x00000200   # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
        subprocess.Popen([py, host, kind], cwd=base, creationflags=flags,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL)
        glog("网页版宿主已拉起：%s" % kind)

    def _note_game_start(self, kind: str) -> None:
        """开局记一笔：玩过哪几种游戏 + 第一次玩给「初次登场」。"""
        try:
            _note_kind(kind)
            _award("first", kind)
        except Exception:  # noqa: BLE001
            pass

    def _start_simple(self, kind: str) -> None:
        self.kind = kind
        self._note_game_start(kind)
        self.games = MiniGames(None)
        self._clear_log()
        self.title.setText({"rps": "猜拳", "guess": "猜数字"}.get(kind, "小游戏"))
        self.hint.setText(RULES.get(kind, ""))
        reply = self.games.handle({"rps": "猜拳", "guess": "猜数字"}.get(kind, ""))
        self._append("泡泡", reply)
        self._show_controls(kind)
        # 2026-11-30：开局的规则不念了（老大：念规则、念局面都是重复的废话），
        # 只在真的开始出结果时才出声。

    def _start_board(self, kind: str) -> None:
        self.kind = kind
        self._note_game_start(kind)
        self.games = MiniGames(None)
        self.messages = []
        self.last_user = self.last_ai = -1
        self._clear_log()
        names = {"ttt": "井字棋", "gomoku": "五子棋", "mem": "翻牌配对"}
        key = {"ttt": "井字棋", "gomoku": "五子棋", "mem": "翻牌配对"}.get(kind, kind)
        self.title.setText(names.get(kind, kind))
        self.hint.setText(RULES.get(kind, ""))
        reply = self.games.handle(key)
        self._append("泡泡", reply.split("\n", 1)[0])
        self._show_controls(kind)
        self._refresh_board()
        # 2026-11-30：谁先手（随机/先手/后手）。放到下一拍再弹，别把 IPC 那条命令堵住
        if kind in ("ttt", "gomoku"):
            QTimer.singleShot(0, lambda k=kind: self._begin_first(k))

    def _begin_first(self, kind: str) -> None:
        """开局问先手；后手就让她先落一子。"""
        names = {"ttt": "井字棋", "gomoku": "五子棋"}
        if self.kind != kind:
            return
        if self._ask_first(names.get(kind, kind)) != "last":
            return
        b = self.games.board
        try:
            idx = b._ttt_ai() if kind == "ttt" else b._gomoku_ai()
        except Exception:  # noqa: BLE001
            idx = None
        if idx is None or idx < 0:
            return
        b.pending = int(idx)
        txt = b.apply_pending()
        self.last_ai = int(idx)
        self._append("泡泡", "她先手。")
        if txt:
            self._append("泡泡", txt.split("\n", 1)[0])
        self._refresh_board()
        self._speak_situation(self._first_move_fact(kind, "你已经先下了一步。"),
                              fallback="我先来。")

    def _first_fish(self) -> None:
        if self.kind != "fish" or getattr(self, "fish", None) is None:
            return
        if self._ask_first("钓鱼") != "last":
            return
        try:
            first_ask = self.fish._her_turn()
            if first_ask:
                self._append("泡泡", "我先问。")
                self._append("泡泡", first_ask)
                self._render_cards()
                self._speak_situation(self._first_move_fact("fish", "你先问了一张。"),
                                      fallback="我先问。")
        except Exception as exc:  # noqa: BLE001
            glog("钓鱼她先手没走成：%s" % exc)

    def _first_uno(self) -> None:
        if self.kind != "uno" or getattr(self, "uno", None) is None:
            return
        if self._ask_first("UNO") != "last":
            return
        try:
            first_play = self.uno._her_turn()
            if first_play:
                self._append("泡泡", "那我先出。")
                self._append("泡泡", first_play)
                self._append("泡泡", self.uno.render())
                self._uno_buttons()
                self._render_cards()
                self._speak_situation(self._first_move_fact("uno", "你先出了一张。"),
                                      fallback="那我先出。")
        except Exception as exc:  # noqa: BLE001
            glog("UNO 她先手没走成：%s" % exc)

    def _ask_first(self, name: str) -> str:
        """开局问一句谁先手：回 "first"（老大先）或 "last"（她先）。"""
        try:
            dlg = FirstMoveDialog(self, name)
            dlg.exec()
            ch = str(getattr(dlg, "choice", "first") or "first")
        except Exception as exc:  # noqa: BLE001
            glog("先手选择框没弹出来：%s" % exc)
            ch = "first"
        if ch == "random":
            ch = "first" if random.random() < 0.5 else "last"
        return "last" if ch == "last" else "first"

    def _start_text(self, kind: str) -> None:
        self.kind = kind
        # 2026-11-30：一起玩的两个游戏，每局重新算默契 / 清共享状态
        self._sync = 0
        self._her_pick = ""
        self._coop_state = ""
        self.games = MiniGames(None)
        name = dict((k, n) for _, items in CATEGORIES for k, n in items)[kind]
        self.title.setText(name)
        self.hint.setText(RULES.get(kind, ""))
        self._clear_log()
        self._show_controls(kind)
        # 2026-11-26：文字游戏有存档就先问一句（接着上次 / 开始新的），
        # 并把上次的记录摊开给他看。小卖部以前是「静默续上」，现在也走这套。
        save = self._peek_save(kind)
        digest = ""
        if save:
            dlg = ResumeDialog(self, name, save)
            dlg.exec()
            if dlg.choice == "resume":
                self._resume_save(kind, save)
                glog("文字游戏「%s」接着上次（%d 条对话）" % (name, len(self.messages)))
                return
            if dlg.choice == "cancel":
                self.stack.setCurrentIndex(0)
                self.kind = ""
                return
            # 开新局：先把上一局压成一句话（老大要的「开新的一局可以先总结上一局」）
            digest = _digest_save(save)
            self._drop_save(kind)
            glog("文字游戏「%s」开了新的一局（旧存档已丢）" % name)
        sys_prompt = TEXT_SYSTEM[kind] + \
            "\n始终用中文，保持桌宠泡泡的口吻；每轮回复尽量短（150 字以内）。"
        if digest:
            sys_prompt += ("\n\n【上一局】" + digest +
                           "。可以拿上一局开玩笑、接着上一局的状态说，"
                           "但**别把上一局的数字当成现在的状态**。")
        self.messages = [{"role": "system", "content": sys_prompt}]
        self._note_game_start(kind)
        self._append("泡泡", "规则：" + RULES[kind])
        if digest:
            self._append("泡泡", "（" + digest + "）")
        if kind in CHOICE:
            self._chat_async("（开始）按规则开场，最后给四个选项。")
        else:
            self._chat_async("（开始）先说明一句规则，然后开场。")

    # ------------------------------------------------------------ 文字游戏存档
    def _peek_save(self, kind: str) -> dict | None:
        """看这个游戏有没有存档；小卖部的老文件（shop_state.json）顺手迁进来。"""
        saves = _load_saves()
        save = saves.get(kind)
        if isinstance(save, dict) and (save.get("messages") or save.get("transcript")):
            return save
        if kind == "shop":
            # 老格式：只有 messages 的列表，读出来当作存档（下次保存就迁到新文件）
            try:
                with open(SHOP_STATE, "r", encoding="utf-8-sig") as f:
                    old = json.load(f)
                if isinstance(old, list) and len(old) >= 2:
                    return {"messages": old[-41:], "transcript": [],
                            "saved_at": datetime.fromtimestamp(
                                os.path.getmtime(SHOP_STATE)).isoformat(timespec="seconds"),
                            "turns": max(1, len(old) // 2), "name": "小卖部经营",
                            "migrated_from": "shop_state.json"}
            except (OSError, ValueError):
                pass
        return None

    def _resume_save(self, kind: str, save: dict) -> None:
        # 系统提示词**每次都用现在的**（提示词改过之后，老存档也能跟上新玩法，
        # 比如文字密室从「打字」改成「四个选项」）
        sys_msg = {"role": "system",
                   "content": TEXT_SYSTEM[kind] +
                   "\n始终用中文，保持桌宠泡泡的口吻；每轮回复尽量短（150 字以内）。"}
        turns = [m for m in (save.get("messages") or [])
                 if isinstance(m, dict) and m.get("role") in ("user", "assistant")]
        self.messages = [sys_msg] + turns[-40:]
        when = str(save.get("saved_at") or "")[:16].replace("T", " ")
        self._append("泡泡", "（接着上次 · %s）" % (when or "上次"))
        lines = save.get("transcript") or []
        if not lines:
            lines = [[("泡泡" if m.get("role") == "assistant" else "老大"),
                      str(m.get("content") or "")]
                     for m in self.messages if m.get("role") in ("assistant", "user")]
        for item in lines:
            try:
                who, text = item
            except (TypeError, ValueError):
                continue
            clean = _strip_option_lines(str(text))
            if clean:
                self._append(str(who), clean)
        opts = [str(x) for x in (save.get("options") or []) if str(x).strip()]
        if kind in CHOICE and opts:
            self._show_options(opts)
            self.hint.setText("接着上次的四个选项，点一个继续。")
        else:
            self._append("泡泡", "——接着来吧，你想怎么做？")

    def _save_text_state(self) -> bool:
        """把当前这局写进存档（文字游戏才有）。返回有没有写。"""
        kind = self.kind
        if kind not in TEXT:
            return False
        msgs = [m for m in self.messages if isinstance(m, dict)]
        if len(msgs) <= 1 and not self.transcript:
            return False
        saves = _load_saves()
        saves[kind] = {
            "name": dict((k, n) for _, items in CATEGORIES for k, n in items).get(kind, kind),
            "messages": msgs[-41:],
            "transcript": [[who, _strip_option_lines(text).replace("\n", "<br>")]
                           for who, text in self.transcript[-SAVE_TRANSCRIPT_LINES:]],
            "saved_at": datetime.now().isoformat(timespec="seconds"),
            "turns": max(0, sum(1 for m in msgs if m.get("role") == "user")),
            # 选择游戏：把当前的四个选项一起存，续玩时直接能把按钮摆回来
            "options": list(getattr(self, "_options", []) or []),
        }
        _write_saves(saves)
        return True

    def _drop_save(self, kind: str) -> None:
        saves = _load_saves()
        if saves.pop(kind, None) is not None:
            _write_saves(saves)
        if kind == "shop":
            try:
                os.remove(SHOP_STATE)
            except OSError:
                pass

    # ------------------------------------------------------------ 简单游戏/文字输入
    def _show_controls(self, kind: str) -> None:
        self.board_host.setVisible(kind in BOARD)
        self.card_host.setVisible(kind in CARD)
        for i in range(self.rps_row.count()):
            w = self.rps_row.itemAt(i).widget()
            if w:
                w.setVisible(kind == "rps")
        # 2026-11-26 老大要的：语音认出来的只写进输入框、不自动发。
        # 所以**猜拳也要有输入框和「发送」**（以前猜拳只露三个手势按钮，
        # 语音认完没地方确认，只能直接发出去）。
        # 「选择游戏」不用打字：只留 A/B/C/D 四个按钮（选项回来时才显示）。
        show_text = kind not in BOARD and kind not in CHOICE
        self.input.setVisible(show_text)
        self.send_btn.setVisible(show_text)
        self.voice_btn.setVisible(show_text)
        self._clear_options()
        if kind == "guess":
            self.input.setPlaceholderText("输入 1~100")
        elif kind == "rps":
            self.input.setPlaceholderText("石头 / 剪刀 / 布")
        elif kind == "fish":
            self.input.setPlaceholderText("报点数：3 / 你有没有A / 手牌 / 再来")
        elif kind == "uno":
            self.input.setPlaceholderText("点按钮出牌；也可以打「红5」「摸一张」「手牌」")
        elif kind in TEXT:
            self.input.setPlaceholderText("你要怎么做/怎么接？")
        else:
            self.input.setPlaceholderText("")

    def _hide_controls(self) -> None:
        self.board_host.hide()
        for i in range(self.rps_row.count()):
            w = self.rps_row.itemAt(i).widget()
            if w:
                w.hide()
        self.input.hide()
        self.send_btn.hide()
        self.voice_btn.hide()
        self._clear_options()

    # ------------------------------------------------------------ 四个选项（选择游戏）
    def _show_options(self, opts: list[str]) -> None:
        opts = [str(x).strip() for x in (opts or []) if str(x).strip()][:OPTION_COUNT]
        self._options = opts
        for i, btn in enumerate(self.opt_btns):
            text = opts[i] if i < len(opts) else ""
            btn.setVisible(bool(text))
            btn.setText(("%s. %s" % ("ABCD"[i], text)) if text else "")
            btn.setEnabled(bool(text) and not self.busy)
        self.opt_host.setVisible(bool(opts))
        # 有选项就把输入那行收起来（老大要的是「点一个」）
        self.input.setVisible(not opts)
        self.send_btn.setVisible(not opts)
        self.voice_btn.setVisible(not opts)
        self._scroll_log_bottom()

    def _clear_options(self) -> None:
        self._options = []
        if getattr(self, "opt_host", None) is not None:
            self.opt_host.hide()
        for btn in getattr(self, "opt_btns", []):
            btn.hide()
        self._scroll_log_bottom()

    def _scroll_log_bottom(self) -> None:
        """滚到最底下看最新的（老大：选完/说完都要停在最新那句）。

        选项面板一出现/消失，日志区高度会变，所以布局算完再滚一次（延迟 0ms）。
        """
        def do() -> None:
            try:
                bar = self.log.verticalScrollBar()
                bar.setValue(bar.maximum())
            except Exception:  # noqa: BLE001
                pass

        do()
        QTimer.singleShot(0, do)
        QTimer.singleShot(60, do)

    @_safe
    def _pick_option(self, idx: int) -> None:
        if self.busy:
            return
        opts = list(getattr(self, "_options", []) or [])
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
            return
        label = "ABCD"[idx]
        choice = opts[idx]
        self._pick_at = time.time()      # 记下这一点的时刻（5 秒后才出下一轮选项）
        self._clear_options()
        self.hint.setText("（她琢磨你说的话…）")
        self._append("老大", "%s. %s" % (label, choice))
        self._do_action(choice)          # 她按选择动一下（摆烂/冲/笑…）
        if "指认" in choice:
            _award("detective", self.kind)
        her = str(getattr(self, "_her_pick", "") or "")
        note = ""
        if self.kind in ("shop", "detective"):
            if her and label == her:
                self._sync = min(99, int(getattr(self, "_sync", 0)) + 1)
                note = ("\n（你建议的就是 %s，老大听了你的——可以得意一句）" % her)
            elif her:
                self._sync = max(0, int(getattr(self, "_sync", 0)) - 1)
                note = ("\n（你建议的是 %s，老大选了 %s，他没听你的——"
                        "可以嘟囔/嘴硬一句，但照样把事情办成）" % (her, label))
            self._her_pick = ""
            self.hint.setText("（她琢磨你说的话…）🤝 默契 %d" % int(getattr(self, "_sync", 0)))
        self.messages.append({"role": "user", "content": "我选 %s：%s%s"
                              % (label, choice, note)})
        self._run_chat()

    def send_input(self) -> None:
        text = self.input.text().strip()
        if not text or self.busy:
            return
        self.input.clear()
        self.send(text)

    def send(self, text: str) -> None:
        if not text:
            return
        if self.kind in ("rps", "guess"):
            self._append("老大", text)
            reply = self.games.handle(text)
            if reply:
                self._append("泡泡", reply)
                self._voice(reply)
            if self.games.board.active:
                self._refresh_board()
            return
        # 2026-11-30 老大：棋牌类的输入框**既能走下法、也能聊天**，她按局面回。
        if self.kind in BOARD or self.kind in CARD:
            # 她正在想的时候你说的话，是给**她**的指示（「下3」「出红5」「别问A」），
            # 不是你的下一步——所以先按指示处理，再看是不是普通聊天。
            if self._think_active():
                if self._apply_directive(text):
                    return                    # 听你的，立刻按你说的走
                self._game_chat(text)         # 只是聊天：回一句，然后照常下
                self._resume_think(600)
                return
            if self._is_game_cmd(text):
                if self.kind == "uno":
                    self._uno_move(text)
                elif self.kind in CARD:
                    self._card_move(text)
                else:
                    self._board_move(text)
            else:
                self._game_chat(text)
            return
        if self.kind == "uno":
            self._uno_move(text)
            return
        if self.kind in CARD:
            self._card_move(text)
            return
        if self.kind in BOARD:
            self._board_move(text)
            return
        if self.kind in TEXT:
            self._append("老大", text)
            self._chat_async(text)

    # ------------------------------------------------------------ 棋牌：聊天 vs 下法（2026-11-30）
    _GAME_NAMES = {"ttt": "井字棋", "gomoku": "五子棋", "fish": "钓鱼", "uno": "UNO"}

    def _is_game_cmd(self, text: str) -> bool:
        """这句话是在下棋/出牌，还是在聊天？"""
        t = str(text or "").strip()
        if not t:
            return False
        low = t.lower()
        if self.kind == "ttt":
            return bool(re.fullmatch(r"\s*(?:下|点|落|走|放)?\s*[1-9]\s*", t)
                        or any(w in t for w in ("左上", "右上", "左中", "右中",
                                               "左下", "右下", "中间")))
        if self.kind == "gomoku":
            from boardgames import BoardGames
            return BoardGames._gomoku_pos(t) is not None
        if self.kind == "fish":
            fish = getattr(self, "fish", None)
            if fish is None:
                return False
            if any(w in t for w in ("再来", "重开", "再玩", "手牌", "我的牌", "我有啥")):
                return True
            return bool(fish.parse_rank(t))
        if self.kind == "uno":
            uno = getattr(self, "uno", None)
            if uno is None:
                return False
            if any(w in t for w in ("再来", "重开", "再玩", "摸", "抽", "手牌", "我的牌",
                                    "我有啥", "没得出")):
                return True
            if _parse_color(t):
                return True
            return any(str(c[1]) and str(c[1]) in t for c in getattr(uno, "mine", [])[:12])
        return False

    # ------------------------------------------------------------ 老大让她「下哪/出啥」
    @staticmethod
    def _is_negative(text: str) -> bool:
        t = str(text or "").strip()
        return (t.startswith(("不", "别", "不要", "甭", "算了")) or
                any(w in t for w in ("别下", "别出", "别问", "不要下", "不要出",
                                     "不要问", "不下那", "不听了")))

    def _apply_directive(self, text: str) -> bool:
        """她思考中，老大发话了：这是在指定她的下法吗？是就照办/拒绝并回他一句。

        返回 True = 这句话是下法指示（已经处理，她的回合立刻继续）；
        False = 只是聊天，交给 `_game_chat`。
        """
        try:
            if self.kind in BOARD:
                return self._directive_board(text)
            if self.kind == "uno":
                return self._directive_uno(text)
            if self.kind == "fish":
                return self._directive_fish(text)
        except Exception as exc:  # noqa: BLE001
            glog("下法指示没处理成：%s" % exc)
        return False

    def _directive_board(self, text: str) -> bool:
        b = getattr(self.games, "board", None)
        if b is None or not getattr(b, "kind", ""):
            return False
        idx = -1
        if b.kind == "ttt":
            idx = b._ttt_index(text)
        elif b.kind == "gomoku":
            pos = b._gomoku_pos(text)
            if pos is not None:
                idx = pos[1] * 9 + pos[0]
        if idx < 0 or idx >= len(b.board):
            return False
        coord = self._coord(b, idx)
        neg = self._is_negative(text)
        free = b.board[idx] == " "
        if neg:
            if b.pending == idx:
                alts = [i for i in range(len(b.board)) if b.board[i] == " " and i != idx]
                if alts:
                    b.pending = random.choice(alts)
                    self._pending_note = ("老大让你别下 %s，你听了，改下 %s"
                                          % (coord, self._coord(b, b.pending)))
                else:
                    self._pending_note = "老大让你别下 %s，可也没别的地方了" % coord
            else:
                self._pending_note = "老大让你别下 %s，你本来也没打算下那儿（所以没照办也没差）" % coord
        elif free:
            b.pending = idx
            self._pending_note = "老大让你下 %s，你听了，就下那儿" % coord
        else:
            self._pending_note = ("老大让你下 %s，可那格有子、下不了，你没照办（改下了别处）"
                                  % coord)
        self._think_now()
        return True

    def _directive_uno(self, text: str) -> bool:
        u = getattr(self, "uno", None)
        if u is None:
            return False
        t = str(text or "")
        color = _parse_color(t)
        hit = -1
        for i, c in enumerate(u.hers):
            if color and c[0] != color:
                continue
            if c[1] and str(c[1]) in t:
                hit = i
                break
        if hit < 0:
            if any(w in t for w in ("摸", "抽", "没得出")):
                u.forced_index = -2
                self._pending_note = "老大让你摸一张，你摸了"
                self._think_now()
                return True
            return False
        card = u.hers[hit]
        label = _card_str(card)
        ok = card[0] == "黑" or card[0] == u.color or card[1] == u.top[1]
        if self._is_negative(t):
            u.forced_index = -1
            self._pending_note = "老大让你别出 %s，你没听他的" % label
        elif ok:
            u.forced_index = hit
            self._pending_note = "老大让你出 %s，你听了" % label
        else:
            u.forced_index = -1
            self._pending_note = "老大让你出 %s，可那张出不了，你出了别的" % label
        self._think_now()
        return True

    def _directive_fish(self, text: str) -> bool:
        f = getattr(self, "fish", None)
        if f is None:
            return False
        rank = f.parse_rank(text)
        if not rank:
            return False
        if self._is_negative(text):
            f.forced_rank = ""
            f.avoid_rank = rank
            self._pending_note = "老大让你别问 %s，你换了个点数" % rank
        else:
            f.forced_rank = rank
            f.avoid_rank = ""
            self._pending_note = "老大让你问 %s，你问了" % rank
        self._think_now()
        return True

    def _take_note(self) -> str:
        note = getattr(self, "_pending_note", "") or ""
        self._pending_note = ""
        return note

    def _game_state_text(self) -> str:
        kind = self.kind
        if kind == "fish":
            f = getattr(self, "fish", None)
            if f is not None:
                return ("牌面：你手里 %s；你 %d 本、老大 %d 本；牌堆 %d 张；老大手上 %d 张"
                        % (" ".join(f.hers) or "（空）", f.her_books, f.my_books,
                           len(f.pool), len(f.mine)))
        elif kind == "uno":
            u = getattr(self, "uno", None)
            if u is not None:
                return ("牌面：台面 %s（当前颜色 %s）；你手里 %d 张；老大手里 %d 张；牌堆 %d 张"
                        % (_card_str(u.top), u.color, len(u.hers), len(u.mine),
                           len(u.draw_pile)))
        else:
            b = getattr(self.games, "board", None)
            if b is not None and getattr(b, "kind", ""):
                try:
                    board = b._render()[:300]
                except Exception:  # noqa: BLE001
                    board = ""
                return "棋盘：\n%s" % board
        return ""

    def _game_chat(self, text: str) -> None:
        """聊天框里说的话：带着当前局面交给她，让她按棋面回（不退化成下法）。"""
        self._append("老大", text)
        if getattr(self, "_chat_busy", False):
            return
        self._chat_busy = True
        name = self._GAME_NAMES.get(self.kind, "游戏")
        state = self._game_state_text()
        fact = ("（你正在跟老大下%s。%s）\n老大在聊天框里说：%s\n"
                "像平常聊天那样回他一两句（40 字内，用你自己的语气）；"
                "如果他是在问下一步怎么下、局势怎么样，就照着局面给个看法；"
                "别说教、别念规则、别列清单。" % (name, state, text))

        def run() -> None:
            reply = ""
            try:
                body = json.dumps({
                    "model": "deepseek-flash", "stream": False, "no_context": True,
                    "no_speak": True, "no_local": True, "game": True,
                    "max_tokens": 320, "temperature": 0.85,
                    "messages": [{"role": "user", "content": fact}],
                }, ensure_ascii=False).encode("utf-8")
                req = urllib.request.Request(
                    "http://127.0.0.1:9888/v1/chat/completions", data=body,
                    headers={"Content-Type": "application/json"})
                data = json.loads(urllib.request.urlopen(req, timeout=30).read()
                                  .decode("utf-8", "replace"))
                reply = str(((data.get("choices") or [{}])[0].get("message") or {})
                            .get("content") or "").strip()
            except Exception as exc:  # noqa: BLE001
                glog("棋牌聊天没回上来：%s" % exc)
            self._chat_busy = False
            if not reply:
                reply = "唔，我这会儿没接上话……你再说一遍？"
            self._remember_said(reply)          # 聊天说过的也别在局势话里再重复
            try:
                self.situation_say.emit(reply)
            except Exception:  # noqa: BLE001
                pass

        threading.Thread(target=run, daemon=True, name="game-chat").start()

    # ------------------------------------------------------------ 文字游戏模型
    def _chat_async(self, user_text: str) -> None:
        if self.busy:
            return
        self.messages.append({"role": "user", "content": user_text})
        self._run_chat()

    def _run_chat(self) -> None:
        """发一轮给网关的模型（选项/打字两条路都走这里）。"""
        if self.busy:
            return
        self.busy = True
        self.input.setEnabled(False)
        self.send_btn.setEnabled(False)
        for btn in getattr(self, "opt_btns", []):
            btn.setEnabled(False)
        # 先把上一句念的停掉（老大：「选择之后要取消念上次的语音，去念新的」）
        self._stop_speech()

        def run() -> None:
            try:
                body = json.dumps({
                    "model": "deepseek-flash", "stream": False,
                    "no_context": True,
                    # 念什么由窗口自己决定（正文念、选项不念），网关别抢着念
                    "no_speak": True,
                    # 2026-11-26 老大：小游戏里的选项/剧情**不许当命令**
                    # （以前「去点xx」这种会被网关当真，去点他的屏幕）
                    "game": True,
                    "max_tokens": 900, "temperature": 0.8,
                    "messages": self.messages,
                }, ensure_ascii=False).encode("utf-8")
                req = urllib.request.Request(
                    "http://127.0.0.1:9888/v1/chat/completions", data=body,
                    headers={"Content-Type": "application/json"})
                with urllib.request.urlopen(req, timeout=120) as resp:
                    data = json.loads(resp.read().decode("utf-8", "replace"))
                reply = ((data.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
                self.reply_ready.emit(str(reply).strip())
            except Exception as exc:  # noqa: BLE001
                self.reply_ready.emit("（我这边卡住了：%s）" % exc)

        threading.Thread(target=run, daemon=True).start()

    def _stop_speech(self) -> None:
        """让小游戏把上一句停掉（异步，不挡界面）。"""
        def run() -> None:
            try:
                body = json.dumps({"action": "stop"}, ensure_ascii=False).encode()
                req = urllib.request.Request(
                    "http://127.0.0.1:9888/game/speech", data=body,
                    headers={"Content-Type": "application/json"})
                urllib.request.urlopen(req, timeout=4).read()
            except Exception:  # noqa: BLE001
                pass

        threading.Thread(target=run, daemon=True, name="game-stop-speech").start()

    @_safe
    def _on_reply(self, reply: str) -> None:
        self.busy = False
        self.input.setEnabled(True)
        self.send_btn.setEnabled(True)
        if not reply:
            reply = "……嗯，我刚刚走神了。再说一次？"
        self.messages.append({"role": "assistant", "content": reply})
        if self.kind in CHOICE:
            reply, _coop_state, _her_pick = _split_coop(reply)
            self._coop_state = _coop_state
            self._her_pick = _her_pick if self.kind in ("shop", "detective") else ""
            body, opts = _split_options(reply)
            # 2026-11-28 老大：正文**立刻**出（也立刻念），只有**选项**晚 5 秒
            if body:
                self._append("泡泡", body)
                self._voice(_strip_option_lines(body))   # 只念正文，不念选项
                self._do_action(body)
            if opts:
                self._turn_token = int(getattr(self, "_turn_token", 0)) + 1
                token = self._turn_token
                wait = 5.0 - (time.time() - float(getattr(self, "_pick_at", 0.0) or 0.0))
                if wait > 0.3:
                    self.hint.setText("（她还在琢磨…）")
                    QTimer.singleShot(int(wait * 1000),
                                      lambda: self._show_choice_options(opts, token))
                else:
                    self._show_choice_options(opts, token)
            else:
                if not body:
                    self._append("泡泡", reply)
                # 她没按格式给选项：退回输入框，让他自己说
                self._clear_options()
                self.input.setVisible(True)
                self.send_btn.setVisible(True)
                self.voice_btn.setVisible(True)
                self.hint.setText("她这轮没给选项——直接打字说吧。")
                self._voice(reply)
        else:
            self._append("泡泡", reply)
            self._voice(reply)
            self._do_action(reply)
        self._scroll_log_bottom()
        self._check_achievements(reply)
        # 每回合一存：就算中途崩了/断电，下次也能接着上次（2026-11-26）
        self._save_text_state()

    def _sfx(self, name: str) -> None:
        """播一个提示音（winsound 异步，不卡界面）。"""
        try:
            import winsound
            path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sounds", name + ".wav")
            if os.path.isfile(path):
                winsound.PlaySound(path, winsound.SND_FILENAME | winsound.SND_ASYNC)
        except Exception:  # noqa: BLE001
            pass

    @_safe
    def _show_choice_options(self, opts: list[str], token: int) -> None:
        """5 秒到了才把这一轮的四个选项摆出来（正文早就出来了）。"""
        if token != getattr(self, "_turn_token", 0) or self.kind not in CHOICE:
            return                      # 已经换游戏/又开了一轮，这个延迟作废
        if self.busy:
            return                      # 新的一轮已经在跑了
        self._show_options(opts)
        extra = ""
        if getattr(self, "_coop_state", ""):
            extra += " · " + str(self._coop_state)
        if self.kind in ("shop", "detective"):
            extra += " · 🤝 默契 %d" % int(getattr(self, "_sync", 0))
        self.hint.setText("选一个（A~%s / 直接按 1~%d）%s"
                          % ("ABCD"[len(opts) - 1], len(opts), extra))
        self._scroll_log_bottom()

    def _check_achievements(self, reply: str) -> None:
        """小卖部过关 / 玩到 10 轮 / 小说写到 10 轮。"""
        try:
            if self.kind == "shop":
                for n in (2, 3, 4):
                    if ("进入第 %d 阶段" % n) in reply or ("第 %d 阶段" % n) in reply:
                        _award("shop%d" % n, self.kind)
            turns = sum(1 for m in self.messages if m.get("role") == "user")
            if turns >= 10:
                _award("regular", self.kind)
            if self.kind == "novel" and turns >= 10:
                _award("novel10", self.kind)
        except Exception:  # noqa: BLE001
            pass

    def _save_shop(self) -> None:
        """老接口留着：现在小卖部也走统一的文字游戏存档。"""
        self._save_text_state()

    # ------------------------------------------------------------ 钓鱼（文字棋牌）
    @_safe
    def _start_card(self, kind: str) -> None:
        if kind == "uno":
            self._start_uno()
            return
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
        save = self._peek_card_save(kind)
        if save:
            self._resume_card(kind, save)
            return
        intro = self.fish.start()
        self._append("泡泡", intro.split("\n")[0])
        self._append("泡泡", self.fish.show_mine())
        # 谁先手：后手 = 她先问一张（放到下一拍，别堵 IPC）
        QTimer.singleShot(0, self._first_fish)
        self.hint.setText("点自己手里的一张，就是向她要那个点数")
        self._render_cards()
        self._card_save_state()
        # 规则不念（重复又没用），开局先安静着，等真走一手她再出声

    # ------------------------------------------------------------ 牌局存档（2026-11-30）
    def _peek_card_save(self, kind: str) -> dict | None:
        """看这个牌类游戏有没有没打完的存档。"""
        if kind not in CARD:
            return None
        saves = _load_saves()
        save = saves.get(kind)
        if not isinstance(save, dict) or not save.get("card"):
            return None
        if save.get("done"):
            return None
        state = save.get("state")
        return save if isinstance(state, dict) and state else None

    def _card_save_state(self) -> bool:
        """把当前牌局写进存档（钓鱼 / UNO）。返回有没有写。"""
        kind = self.kind
        if kind not in CARD:
            return False
        obj = getattr(self, "fish" if kind == "fish" else "uno", None)
        if obj is None or not hasattr(obj, "to_dict"):
            return False
        try:
            saves = _load_saves()
            saves[kind] = {
                "card": True,
                "name": dict((k, n) for _, items in CATEGORIES for k, n in items).get(kind, kind),
                "state": obj.to_dict(),
                "done": bool(getattr(obj, "done", False)),
                "transcript": [[who, str(text)[:300]] for who, text in self.transcript[-12:]],
                "saved_at": datetime.now().isoformat(timespec="seconds"),
            }
            _write_saves(saves)
            return True
        except Exception as exc:  # noqa: BLE001
            glog("牌局存档写不进去：%s" % exc)
            return False

    @_safe
    def _resume_card(self, kind: str, save: dict) -> None:
        """接着上次那局：把牌局恢复出来，再把最近几行记录摊一遍。"""
        from boardgames import GoFish
        when = str(save.get("saved_at") or "")[:16].replace("T", " ")
        self._append("泡泡", "（接着上次那局 · %s）" % (when or "上次"))
        for item in (save.get("transcript") or [])[-8:]:
            try:
                who, text = item
            except (TypeError, ValueError):
                continue
            if text:
                self._append(str(who), str(text))
        if kind == "fish":
            self.fish = GoFish()
            self.fish.load_dict(save.get("state") or {})
            self._append("泡泡", self.fish.show_mine())
            self._append("泡泡", self.fish._render())
            self.hint.setText("点自己手里的一张，就是向她要那个点数")
            self._render_cards()
        else:
            from uno import Uno
            self.uno = Uno()
            self.uno.load_dict(save.get("state") or {})
            self._append("泡泡", self.uno.my_hand())
            self._append("泡泡", self.uno.render())
            self._uno_buttons()
        glog("牌局「%s」接着上次（%s）" % (kind, when))

    @_safe
    def _card_move(self, text: str) -> None:
        fish = getattr(self, "fish", None)
        if fish is None:
            return
        self._append("老大", text)
        # 「手牌」「再来」这类查询不用等，出牌才要「想一下」
        if any(w in str(text) for w in ("手牌", "我的牌", "我有啥", "再来", "重开", "再玩")):
            self._fish_apply(text)
        else:
            self._card_think(lambda: self._fish_apply(text))

    def _fish_apply(self, text: str) -> None:
        fish = getattr(self, "fish", None)
        if fish is None:
            return
        reply = fish.move(text)
        if reply:
            self._append("泡泡", reply)
            first = reply.split("\n", 1)[0].strip()
            # 2026-11-30：不念这句固定台词了，按牌局让模型说一句
            if fish.done:
                self._speak_situation(self._card_end_fact(first), fallback=first, force=True)
            else:
                self._speak_situation(self._fish_fact(reply), fallback=first)
        self.hint.setText("轮到你" if not fish.done else "这局完了（说「再来」）")
        self._render_cards()
        self._card_save_state()

    # ------------------------------------------------------------ 「她想了想」的延迟（2026-11-30）
    # 老大要的：延迟改成 1 秒以上（1.2~1.9 秒），期间显示「思考中」；
    # 这时候要是点聊天框/按住说话，她就**停下来等你**（「思考中（等你说话）」）；
    # 你把话说出来，她按你的话下（做/不做）；没说话就离开输入框（且输入框是空的），
    # 她就再想 1 秒左右正常下。
    # 2026-12-01 老大：1 秒跟没延迟一样 —— 其他棋牌统一改成 2.4~3.6 秒。
    THINK_MIN_MS = 2400
    THINK_MAX_MS = 3600

    def _card_think(self, fn) -> None:
        """牌类：点完先摆个「她想了一下」再算。"""
        if getattr(self, "_card_busy", False):
            return
        self._card_busy = True
        self._start_think_phase(fn, disable_cards=True)

    def _start_think_phase(self, fn, disable_cards: bool = False) -> None:
        self._think_fn = fn
        self._think_state = "thinking"
        self._think_left = random.randint(self.THINK_MIN_MS, self.THINK_MAX_MS)
        self._think_deadline = time.time() + self._think_left / 1000.0
        try:
            self.hint.setText("（思考中…）")
            if disable_cards:
                for i in range(self.card_row.count()):
                    item = self.card_row.itemAt(i)
                    w = item.widget() if item else None
                    if w is not None:
                        w.setEnabled(False)
        except Exception:  # noqa: BLE001
            pass
        self._think_timer.stop()
        self._think_timer.start(self._think_left)

    def _think_fire(self) -> None:
        fn = getattr(self, "_think_fn", None)
        self._think_fn = None
        self._think_state = "idle"
        self._card_busy = False
        if callable(fn):
            try:
                fn()
            except Exception as exc:  # noqa: BLE001
                glog("她这一手没走成：%s" % exc)

    def _think_active(self) -> bool:
        return getattr(self, "_think_state", "idle") in ("thinking", "paused")

    def _pause_think(self, reason: str = "等你说话") -> None:
        """思考中被点了聊天框/按住说话：先别下，等她说话。"""
        if getattr(self, "_think_state", "idle") != "thinking":
            return
        try:
            self._think_timer.stop()
        except Exception:  # noqa: BLE001
            pass
        self._think_left = max(0, int((self._think_deadline - time.time()) * 1000))
        self._think_state = "paused"
        self.hint.setText("（思考中……%s）" % reason)

    def _resume_think(self, ms: int = 1000) -> None:
        """输入框空了/没说话：再想一下，然后正常下。"""
        if getattr(self, "_think_state", "idle") != "paused":
            return
        self._think_state = "thinking"
        self._think_left = max(200, int(ms))
        self._think_deadline = time.time() + self._think_left / 1000.0
        try:
            self.hint.setText("（思考中…）")
        except Exception:  # noqa: BLE001
            pass
        self._think_timer.stop()
        self._think_timer.start(self._think_left)

    def _think_now(self) -> None:
        """收到她的下法指示了：别等了，按指示走。"""
        if not self._think_active():
            return
        try:
            self._think_timer.stop()
        except Exception:  # noqa: BLE001
            pass
        self._think_fire()

    def _ptt_pressed(self) -> None:
        self._pause_think("等你说话")
        self._start_record()

    def eventFilter(self, obj, event):  # noqa: N802
        try:
            if obj is getattr(self, "input", None):
                if event.type() == QEvent.FocusIn:
                    self._pause_think("等你说话")
                elif event.type() == QEvent.FocusOut:
                    if not self.input.text().strip():
                        self._resume_think(1000)
        except Exception:  # noqa: BLE001
            pass
        return super().eventFilter(obj, event)

    # ------------------------------------------------------------ 牌桌（UNO / 钓鱼）
    _CARD_COLORS = {"红": "#e2504a", "黄": "#e0a92e", "蓝": "#4a86d8",
                    "绿": "#3f9c5f", "黑": "#3b3b3b"}

    def _clear_cards(self) -> None:
        while self.card_row.count():
            item = self.card_row.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()          # 先藏：deleteLater 要等事件循环，不藏会和新牌叠一起
                w.deleteLater()

    def _add_card(self, text: str, color: str, enabled: bool, cb) -> None:
        """一张牌：字号按字数分档，宽度按文字实际宽度算，放不下就换行。"""
        from PySide6.QtGui import QFont
        btn = QPushButton(text)
        fsize = 17 if len(text) <= 2 else (14 if len(text) <= 3 else 12)
        f = QFont()
        f.setPointSize(fsize)
        f.setBold(True)
        btn.setFont(f)
        width = max(56, min(96, btn.fontMetrics().horizontalAdvance(text) + 26))
        btn.setFixedSize(width, 76)
        bg = self._CARD_COLORS.get(color, "#8c7a5f")
        if enabled:
            btn.setStyleSheet(
                "QPushButton{background:%s;color:#fff;border:2px solid #ffffff;"
                "border-radius:9px;padding:0;}"
                "QPushButton:hover{border:2px solid #2f7bd8;}" % bg)
        else:
            btn.setStyleSheet(
                "QPushButton{background:#d9cfc0;color:#f5f0e8;border:2px solid #e8dfd2;"
                "border-radius:9px;padding:0;}")
        btn.setEnabled(bool(enabled))
        btn.clicked.connect(lambda _=False: cb())
        n = self.card_row.count()
        self.card_row.addWidget(btn, n // 6, n % 6)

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
            self.card_info.setText("她 %d 张　牌堆 %d 张　你 %d 本 / 她 %d 本"
                                   % (len(fish.hers), len(fish.pool),
                                      fish.my_books, fish.her_books))
            for rank in fish.mine:
                # 点自己手里的点数 = 向她要这张
                self._add_card(rank, "红", True, lambda r=rank: self._fish_ask(r))
            if not fish.mine:
                self._add_card("（空手）", "黑", False, lambda: None)
            return

    @_safe
    def _fish_ask(self, rank: str) -> None:
        self._sfx("card")
        fish = getattr(self, "fish", None)
        if fish is None:
            return
        self._append("老大", "要 %s" % rank)
        self._card_think(lambda: self._fish_apply(rank))

    # ------------------------------------------------------------ UNO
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
        save = self._peek_card_save("uno")
        if save:
            self._resume_card("uno", save)
            return
        self._append("泡泡", self.uno.start())
        self._append("泡泡", self.uno.my_hand())
        self._append("泡泡", self.uno.render())
        self._uno_buttons()
        # 谁先手：后手 = 她先出一张（放到下一拍，别堵 IPC）
        QTimer.singleShot(0, self._first_uno)
        self._card_save_state()
        # 规则不念（同上）

    @_safe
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

    @_safe
    def _uno_play(self, idx: int) -> None:
        self._sfx("card")
        uno = getattr(self, "uno", None)
        if uno is None or uno.done:
            return
        self._card_think(lambda: self._uno_play_now(int(idx)))

    def _uno_play_now(self, idx: int) -> None:
        uno = getattr(self, "uno", None)
        if uno is None or uno.done:
            return
        text = uno.play(int(idx))
        self._append("泡泡", text)
        first = text.split("\n", 1)[0].strip()
        if uno.done:
            self._speak_situation(self._card_end_fact(first), fallback=first, force=True)
        else:
            self._speak_situation(self._uno_fact(text), fallback=first)
        self._append("泡泡", uno.render())
        self._uno_buttons()
        self._render_cards()
        self._card_save_state()

    @_safe
    def _uno_draw(self) -> None:
        uno = getattr(self, "uno", None)
        if uno is None or uno.done:
            return
        self._card_think(self._uno_draw_now)

    def _uno_draw_now(self) -> None:
        uno = getattr(self, "uno", None)
        if uno is None or uno.done:
            return
        text = uno.draw_turn()
        self._append("泡泡", text)
        first = text.split("\n", 1)[0].strip()
        if uno.done:
            self._speak_situation(self._card_end_fact(first), fallback=first, force=True)
        else:
            self._speak_situation(self._uno_fact(text), fallback=first)
        self._append("泡泡", uno.my_hand())
        self._uno_buttons()
        self._render_cards()
        self._card_save_state()

    @_safe
    def _uno_move(self, text: str) -> None:
        uno = getattr(self, "uno", None)
        if uno is None:
            return
        self._append("老大", text)
        if any(w in str(text) for w in ("手牌", "我的牌", "我有啥")):
            self._uno_move_now(text)
        else:
            self._card_think(lambda: self._uno_move_now(text))

    def _uno_move_now(self, text: str) -> None:
        uno = getattr(self, "uno", None)
        if uno is None:
            return
        reply = uno.move(text)
        if reply:
            self._append("泡泡", reply)
            first = reply.split("\n", 1)[0].strip()
            if uno.done:
                self._speak_situation(self._card_end_fact(first), fallback=first, force=True)
            else:
                self._speak_situation(self._uno_fact(reply), fallback=first)
        self._append("泡泡", uno.my_hand())
        self._uno_buttons()
        self._render_cards()
        self._card_save_state()

    # ------------------------------------------------------------ 棋牌类的「局势话」（2026-11-30）
    # 老大：「棋牌类的语音应该是让她根据局势来说，比如我下这，你注意点，我出 x，我快赢了。
    # 并且最后输了/赢了都要根据让她说出来，比如说她输了，会说这局不算，再来一次这样的。」
    # 又补：「语音应该尽量让她避免说一些重复的，无用的东西。」
    # 所以：这些游戏不再念固定台词，而是把**当前局势 + 最近说过的话**交给模型，
    # 再来一道去重/去废话的闸（`_too_similar`），宁可这一句不说，也不重复。
    SAID_KEEP = 10

    @staticmethod
    def _say_key(s: str) -> str:
        """去掉标点和空白，用来判断「说的是不是同一句」。"""
        return re.sub(r"[\s。！？!?，,、…~～“”\"'‘’（）()·—]+", "", str(s or ""))

    def _too_similar(self, line: str) -> bool:
        key = self._say_key(line)
        if not key:
            return True
        if len(key) <= 3 and re.fullmatch(r"(嗯+|哦+|啊+|行吧?|好的?|ok|OK)+", key):
            return True                    # 纯语气词，没用
        import difflib
        for old in getattr(self, "_said_keys", []) or []:
            if not old:
                continue
            if key == old:
                return True
            if len(key) >= 4 and (key in old or old in key):
                return True                # 一句包含另一句，基本就是同义反复
            if difflib.SequenceMatcher(None, key, old).ratio() >= 0.72:
                return True                # 换个字说同一句话
        return False

    def _remember_said(self, line: str) -> None:
        texts = list(getattr(self, "_said_texts", []) or [])
        keys = list(getattr(self, "_said_keys", []) or [])
        texts.append(str(line))
        keys.append(self._say_key(line))
        self._said_texts = texts[-self.SAID_KEEP:]
        self._said_keys = keys[-self.SAID_KEEP:]

    def _speak_situation(self, fact: str, fallback: str = "", force: bool = False) -> None:
        fact = str(fact or "").strip()
        if not fact:
            return
        if not getattr(self, "tts_on", True):
            if fallback:
                self._append("泡泡", fallback)
            return
        now = time.time()
        if not force and now - getattr(self, "_sit_last_at", 0.0) < 0.25:
            return                               # 只防同一瞬间连发，不再压频率
        self._sit_last_at = now
        sept = getattr(self, "_sit_seq", 0) + 1
        self._sit_seq = sept

        def _ask(prompt: str) -> str:
            try:
                body = json.dumps({
                    "model": "deepseek-flash", "stream": False, "no_context": True,
                    "no_speak": True, "no_local": True, "game": True,
                    "max_tokens": 200, "temperature": 0.95,
                    "messages": [{"role": "user", "content": prompt}],
                }, ensure_ascii=False).encode("utf-8")
                req = urllib.request.Request(
                    "http://127.0.0.1:9888/v1/chat/completions", data=body,
                    headers={"Content-Type": "application/json"})
                data = json.loads(urllib.request.urlopen(req, timeout=25).read()
                                  .decode("utf-8", "replace"))
                return str(((data.get("choices") or [{}])[0].get("message") or {})
                           .get("content") or "").strip()
            except Exception as exc:  # noqa: BLE001
                glog("局势那句没问到：%s" % exc)
                return ""

        def run() -> None:
            recent = [str(x) for x in (getattr(self, "_said_texts", []) or [])][-5:]
            prompt = fact
            if recent:
                prompt += ("\n（你刚才已经说过：%s —— 别再重复，也别换个说法说同一件事；"
                           "每句换个新的切入点。）" % "；".join(x[:18] for x in recent))
            line = ""
            for attempt in (1, 2):
                cand = _ask(prompt if attempt == 1 else
                            prompt + "\n（上一条太像之前说过的了。换一个完全不同的说法，"
                                     "别再用同样的开头。）")
                cand = cand.strip().strip("“”\"'")
                if len(cand) < 3 or len(cand) > 60:
                    continue
                if self._too_similar(cand):
                    glog("局势那句跟之前太像，重问：%s" % cand[:24])
                    continue
                line = cand
                break
            if not line:
                fb = str(fallback or "").strip()
                if fb and not self._too_similar(fb):
                    line = fb
            if not line:
                glog("局势这句跳过（重复/没内容）")
                return
            if sept != getattr(self, "_sit_seq", sept):
                glog("局势那句来晚了，丢掉：%s" % line[:20])
                return
            self._remember_said(line)
            try:
                self.situation_say.emit(line)
            except Exception:  # noqa: BLE001
                pass

        threading.Thread(target=run, daemon=True).start()

    def _on_situation_say(self, line: str) -> None:
        """主线程：她这句局势话 → 进记录 + 念出来。"""
        line = str(line or "").strip()
        if not line:
            return
        self._append("泡泡", line)
        self._voice(line, force=True)

    def _first_move_fact(self, kind: str, detail: str = "") -> str:
        """她先手时说的那句（2026-11-30 老大：先手也要有语音）。"""
        name = {"ttt": "井字棋", "gomoku": "五子棋", "fish": "钓鱼",
                "uno": "UNO"}.get(kind, "这局")
        head = "（%s）这局**你先手**。" % name
        if detail:
            head += detail
        return (head + "\n用你自己的语气说一句（20 字内，第一人称）：宣布你先来"
                "（得意、挑衅、「那我可就不客气了」都行），别报具体坐标/牌面。")

    def _board_react_fact(self, b, idx: int) -> str:
        """老大落完子：让她点评一句（不是念棋面）。"""
        name = {"ttt": "井字棋", "gomoku": "五子棋"}.get(getattr(b, "kind", ""), "棋")
        try:
            coord = self._coord(b, idx) if idx >= 0 else ""
            board = b._render()[:300]
        except Exception:  # noqa: BLE001
            coord, board = "", ""
        note = self._take_note()
        return ("%s（棋局：%s）老大刚把子下在 %s。棋盘：\n%s\n"
                "用你自己的语气说一句（25 字内，第一人称），"
                "**别播报自己下了哪步、别报坐标**：点评他这步（夸/嫌/威胁/装没事都行）。"
                "别复述棋盘。"
                % (((("老大刚说：%s。**第一句就要明确回答他听不听**（例：「行，就3」「不，我下别处」），"
                     "再顺带说半句局势。\n") % note) if note else ""),
                   name, coord or "某处", board))

    def _board_fact(self, b, reply: str) -> str:
        name = {"ttt": "井字棋", "gomoku": "五子棋"}.get(getattr(b, "kind", ""), "棋")
        me = "O" if b.kind == "ttt" else "○"
        you = "X" if b.kind == "ttt" else "●"
        try:
            board = b._render()[:300]
        except Exception:  # noqa: BLE001
            board = ""
        head = str(reply or "").split("\n", 1)[0].strip() or "（还没落子）"
        note = self._take_note()
        # 他刚下哪、你下哪，一次性给她，别分两次问（会互相抢、还会被去重吞掉）
        his = getattr(self, "_his_last_play", "")
        mine = (self._coord(b, self.last_ai)
                if getattr(self, "last_ai", -1) >= 0 else "")
        turn = ""
        if his or mine:
            turn = "这一轮：老大下在 %s，你下在 %s。\n" % (his or "?", mine or "?")
        return ("%s（棋局：%s）你是 %s，老大是 %s。\n%s现在的棋盘：\n%s\n刚才发生：%s\n"
                "用你自己的语气说一句（25 字内，第一人称），"
                "**别报具体坐标**（「我下在5」这种老大自己看得见）；可以说「我下这儿」「这步我认了」。"
                "就当你坐在他对面：点评他、挑衅、提醒、嘟囔都行，别复述棋盘。"
                % (((("老大刚说：%s。**第一句就要明确回答他听不听**"
                     "（例：「行，就3」「不，我下别处」），第二句再说局势。\n") % note)
                    if note else ""),
                   name, me, you, turn, board, head))

    def _board_end_fact(self, head: str) -> str:
        self._take_note()
        who = self._result_who(head) or str(head or "")
        return ("（棋局刚结束）结果：%s。\n用你的语气说一句（20 字内，第一人称）："
                "如果是老大赢了，就不服气/耍赖（比如「这局不算，再来」「你偷看我了吧」）；"
                "如果是你自己赢了，就得意（「哼，这局我的」）；平局就哼哼。"
                "别解释规则，别问问题。" % who)

    def _fish_fact(self, reply: str) -> str:
        f = getattr(self, "fish", None)
        if f is None:
            return ""
        head = str(reply or "").split("\n", 1)[0].strip()
        note = self._take_note()
        return ("%s（牌局：钓鱼）你手里的牌：%s；你 %d 本、老大 %d 本；牌堆还剩 %d 张；"
                "老大手上 %d 张。\n刚才发生：%s\n"
                "用你自己的语气说一句（25 字内，第一人称），**别报具体点数/牌面**"
                "（「我问你要3」这种老大自己看得见）；可以说「我就要这张」。"
                "重点是你的态度：催他、挑衅、得意、嫌牌烂都行。"
                % (((("老大刚说：%s。**第一句就要明确回答他听不听**（例：「行，就3」「不，我下别处」），"
                     "再顺带说半句局势。\n") % note) if note else ""),
                   " ".join(f.hers) or "（空）", f.her_books, f.my_books,
                   len(f.pool), len(f.mine), head))

    def _uno_fact(self, reply: str) -> str:
        u = getattr(self, "uno", None)
        if u is None:
            return ""
        head = str(reply or "").split("\n", 1)[0].strip()
        note = self._take_note()
        return ("%s（牌局：UNO）台面 %s（当前颜色 %s）；你手里 %d 张；老大手里 %d 张；"
                "牌堆 %d 张。\n刚才发生：%s\n"
                "用你自己的语气说一句（25 字内，第一人称），**别报具体哪张/颜色**"
                "（「我出红8」这种老大自己看得见）；可以说「我出这张」。"
                "重点是你的态度：得意、催他、抱怨摸牌都行。"
                % (((("老大刚说：%s。**第一句就要明确回答他听不听**（例：「行，就3」「不，我下别处」），"
                     "再顺带说半句局势。\n") % note) if note else ""),
                   _card_str(u.top), u.color, len(u.hers), len(u.mine),
                   len(u.draw_pile), head))

    @staticmethod
    def _result_who(head: str) -> str:
        """把游戏类里那句「你赢了/我赢了」翻译成**谁**赢了。

        棋牌类里的「我」= 泡泡、「你」= 老大；直接喂给模型她就会搞反
        （真机见过：老大赢了，她说「赢了赢了」当自己赢）。
        """
        h = str(head or "")[:14]
        if "我赢" in h or "五连，我赢" in h:
            return "泡泡赢了"
        if "你赢" in h or "五连，你赢" in h:
            return "老大赢了"
        if "平" in h:
            return "平局"
        return ""

    def _card_end_fact(self, head: str) -> str:
        self._take_note()
        who = self._result_who(head) or str(head or "")
        return ("（牌局刚结束）结果：%s。\n用你的语气说一句（20 字内，第一人称）："
                "如果是老大赢了，就表现出不服气/耍赖（「这局不算，再来」「你是不是偷看了」）；"
                "如果是你自己赢了，就得意两句；平局就哼哼。别解释规则，别问问题。" % who)

    # ------------------------------------------------------------ 棋类
    @_safe
    def _board_move(self, text: str) -> None:
        """你落子 → 过 1 秒她才落（2026-11-28 老大要的节奏）。"""
        b = self.games.board
        if not b.kind:
            return
        b.defer = True                 # 她这一步先算好存着，别跟我同帧落
        before = list(b.board)
        self._append("老大", "翻牌" if b.kind == "mem" else "落子")
        reply = self.games.handle(text)
        after = b.board
        mark = "X" if b.kind == "ttt" else "●"
        new_u = [i for i in range(len(after)) if after[i] != before[i] and after[i] == mark]
        self.last_user = new_u[-1] if new_u else -1
        self.last_ai = -1
        try:
            self._his_last_play = (self._coord(b, self.last_user)
                                   if self.last_user >= 0 else "")
        except Exception:  # noqa: BLE001
            self._his_last_play = ""
        if reply:
            first = reply.split("\n", 1)[0].strip()
            if any(w in first for w in ("你赢了", "平局")):
                self._append("泡泡", first)
                # 老大赢了/平局：让她按结果自己说一句（输不起也行）
                self._speak_situation(self._board_end_fact(first), fallback=first, force=True)
            # 她这一手走完会统一说一句（_board_fact 里带着「他刚下哪、你下哪」），
            # 这里不再单独说——两次模型调用会互相抢，反而被去重闸吞掉。
        self._sfx("move")
        if b.done:
            self._sfx("win" if (getattr(b, "winner", "") in ("you", "draw")) else "lose")
        self._refresh_board()
        if getattr(b, "pending", -1) >= 0 and not b.done:
            # 2026-11-30：她这一手也走「思考中」（1.2~1.9 秒）；期间你可以让她改主意
            self._start_think_phase(self._board_ai_move)
        else:
            self.hint.setText(self._board_status())

    @_safe
    def _board_ai_move(self) -> None:
        b = self.games.board
        if not b.kind:
            return
        before = list(b.board)
        reply = b.apply_pending()
        after = b.board
        new_a = [i for i in range(len(after)) if after[i] != before[i]
                 and after[i] in ("O", "○")]
        self.last_ai = new_a[-1] if new_a else -1
        self._refresh_board()
        if reply:
            first = reply.split("\n", 1)[0].strip()
            if b.done or any(w in first for w in ("赢", "平局", "五连")):
                self._append("泡泡", first)
                # 2026-11-30：结束这句也交给模型说（输了就「这局不算，再来」那种）
                self._speak_situation(self._board_end_fact(first), fallback=first, force=True)
            else:
                # 她落子以后按**棋面**说一句（以前是四句固定台词轮着来）
                self._speak_situation(self._board_fact(b, first),
                                      fallback="行，轮到我。")
        self.hint.setText(self._board_status())

    def _board_status(self) -> str:
        b = self.games.board
        parts = []
        if self.last_user >= 0:
            parts.append("蓝框：你刚下")
        if self.last_ai >= 0:
            parts.append("红框：她刚下")
        if b.done:
            parts.append("本局结束")
        else:
            parts.append("轮到你")
        return " ｜ ".join(parts)

    @staticmethod
    def _coord(b, idx: int) -> str:
        if b.kind == "ttt":
            return str(idx + 1)
        return chr(ord("A") + idx % 9) + str(idx // 9 + 1)

    def _refresh_board(self) -> None:
        while self.grid.count():
            item = self.grid.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        b = self.games.board
        if not b.kind:
            self.board_host.hide()
            return
        self.board_host.show()
        self.hint.setText(self._board_status())
        size = b.size
        offset = 1 if b.kind == "gomoku" else 0
        if b.kind == "gomoku":
            for x in range(9):
                lab = QLabel(chr(ord("A") + x))
                lab.setAlignment(Qt.AlignCenter)
                lab.setStyleSheet("color:#8a6b3a;font-size:12px;")
                self.grid.addWidget(lab, 0, x + 1)
            for y in range(9):
                lab = QLabel(str(y + 1))
                lab.setAlignment(Qt.AlignCenter)
                lab.setStyleSheet("color:#8a6b3a;font-size:12px;")
                self.grid.addWidget(lab, y + 1, 0)
        for y in range(size):
            for x in range(size):
                i = y * size + x
                cell = b.board[i] if i < len(b.board) else " "
                mem_matched = getattr(b, "_mem_matched", set()) if b.kind == "mem" else set()
                mem_open = getattr(b, "_mem_open", []) if b.kind == "mem" else []
                label = "" if cell in (" ", "") else cell
                if b.kind == "mem":
                    if i in mem_matched:
                        label = "✓"
                    elif i in mem_open:
                        label = cell
                    else:
                        label = "·"      # 盖着的：不露底牌
                btn = QPushButton(label)
                btn.setObjectName("cell")
                btn.setFixedSize(52 if b.kind == "gomoku" else (60 if b.kind == "mem" else 74),
                                 52 if b.kind == "gomoku" else (60 if b.kind == "mem" else 74))
                clickable = cell == " " or (b.kind == "mem" and i not in mem_matched
                                            and i not in mem_open)
                btn.setEnabled(bool(clickable) and not b.done)
                border = "#e6c98c"
                if i == self.last_user:
                    border = "#2f7bd8"
                elif i == self.last_ai:
                    border = "#d9534f"
                btn.setStyleSheet(
                    "QPushButton{font-size:%dpx;border:3px solid %s;border-radius:7px;"
                    "background:#fffdf7;}"
                    % (22 if b.kind == "gomoku" else (24 if b.kind == "mem" else 26), border))
                coord = (str(i + 1) if b.kind == "ttt"
                         else chr(ord("A") + x) + str(y + 1))
                btn.clicked.connect(lambda _=False, c=coord: self.send(c))
                self.grid.addWidget(btn, y + offset, x + offset)

    # ------------------------------------------------------------ 语音输入
    #
    # 2026-11-26 第五版（老大第三轮反馈「还是转失败、然后卡死」之后重做的）：
    # **录音搬到网关那边**（`/game/record`），小游戏窗口只发 HTTP、一根 PortAudio 都不碰。
    # 原因：这台机器上 `InputStream.close()` 会 access violation 把整个气泡小工打死
    # （faulthandler 抓到两次），窗口跟着消失；而且两路输入流抢同一副蓝牙耳机。
    # 网关那边有现成的、平时 Ctrl+Alt+V 就在用的麦克风（挑设备/阈值/ASR 都现成）。
    # 界面这边只负责：按下就变红、按住时看电平（每 250ms 拉一次）、松手等文字回来。
    _REC_START = "http://127.0.0.1:9888/game/record"

    def _post_record(self, payload: dict, timeout: float = 8.0) -> dict:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(self._REC_START, data=body,
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8", "replace"))

    def _get_record(self) -> dict:
        with urllib.request.urlopen(self._REC_START, timeout=2.0) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
        return data.get("record") or {}

    @_safe
    def _start_record(self) -> None:
        if self._recording:
            return
        if self.busy:
            self.hint.setText("🎤 等我这一句说完再按住说…")
            self.voice_btn.setText("等我一下…")
            QTimer.singleShot(900, self._reset_voice_btn)
            return
        self._rec_token += 1
        self._press_token = self._rec_token
        token = self._press_token
        self._rec_started = time.time()
        self._recording = True
        self.voice_btn.setText("🔴 正在听…（松开结束）")
        self.voice_btn.setStyleSheet(self.RED_STYLE)
        self.hint.setText("🎤 正在听…（说完松手）")
        try:
            self.voice_btn.repaint()
            self.hint.repaint()
        except Exception:  # noqa: BLE001
            pass

        def start() -> None:
            try:
                self._post_record({"action": "start"})
            except Exception as exc:  # noqa: BLE001
                glog("让小游戏录音开始失败：%s" % exc)
                self.voice_failed.emit("网关没在跑，语音用不了（%s）" % exc)

        threading.Thread(target=start, daemon=True, name="game-rec-start").start()
        # 按住期间每 250ms 拉一次电平（让她/他看得见麦克风到底有没有在收）
        QTimer.singleShot(300, lambda t=token: self._poll_level(t))
        QTimer.singleShot(int(self._rec_max_seconds * 1000),
                          lambda t=token: self._auto_stop(t))

    @_safe
    def _poll_level(self, token: int) -> None:
        if not self._recording or token != self._press_token:
            return

        def run() -> None:
            try:
                info = self._get_record()
                if self._recording and token == self._press_token:
                    self.mic_level.emit(float(info.get("rms") or 0.0))
            except Exception:  # noqa: BLE001
                pass

        threading.Thread(target=run, daemon=True, name="game-rec-level").start()
        QTimer.singleShot(250, lambda t=token: self._poll_level(t))

    @_safe
    def _auto_stop(self, token: int) -> None:
        if token != self._press_token or not self._recording:
            return
        self.hint.setText("🎤 到 15 秒了，先说这一句。")
        self._stop_record()

    def _reset_voice_btn(self) -> None:
        try:
            self.voice_btn.setEnabled(True)
            self.voice_btn.setText("按住说话")
            self.voice_btn.setStyleSheet("")
        except Exception:  # noqa: BLE001
            pass

    @_safe
    def _stop_record(self) -> None:
        if not self._recording:
            return
        self._recording = False
        token = self._press_token
        self.voice_btn.setEnabled(False)
        self.voice_btn.setText("识别中…")
        self.voice_btn.setStyleSheet("")
        self.hint.setText("识别中…")
        threading.Thread(target=self._stop_worker, args=(token,),
                         daemon=True, name="game-rec-stop").start()
        # 兜底：12 秒还没结果就把按钮放回来
        QTimer.singleShot(12000, lambda t=token: self._asr_watchdog(t))

    def _stop_worker(self, token: int) -> None:
        try:
            data = self._post_record({"action": "stop"}, timeout=30.0)
            if token != self._press_token:
                return
            rms = float(data.get("rms") or 0.0)
            self._last_loud = rms
            secs = float(data.get("seconds") or 0.0)
            text = str(data.get("text") or "").strip()
            glog("网关录音：%.2fs / 电平 %.4f / 文字 %r" % (secs, rms, text[:40]))
            if secs and secs < 0.4:
                self.hint.setText("🎤 太短了：按下别松，说完再松手。")
                self._append("泡泡", "太短了，按住多说一会儿。")
                self._reset_voice_btn()
                return
            if not text and rms < 0.0015:
                self.hint.setText("🎤 没听到声音（电平 %.4f）——麦克风没在收。" % rms)
                self._append("泡泡", "没听到声音——麦克风好像没在收，看看耳机是不是在通话模式？")
                self._reset_voice_btn()
                return
            self.voice_ready.emit(text)
        except Exception as exc:  # noqa: BLE001
            glog("网关录音收尾失败：%s" % exc)
            if token == self._press_token:
                self.voice_failed.emit("网关那边没回话（%s）" % exc)

    @_safe
    def _asr_watchdog(self, token: int) -> None:
        if token != self._press_token:
            return
        if self.voice_btn.text() == "识别中…":
            self.hint.setText("🎤 识别超时了，再按一次试试。")
            self._append("泡泡", "这一句没转出来，再说一次？")
            self._reset_voice_btn()

    @_safe
    def _on_voice(self, text: str) -> None:
        if self._recording:
            # 新一轮已经在录了：这条是上一轮的迟到结果，别打断现在这一下
            glog("上一轮的识别结果迟到了，丢掉：%r" % str(text)[:40])
            return
        self._reset_voice_btn()
        self.hint.setText(RULES.get(self.kind, ""))
        if not text:
            # 区分两种失败：根本没声 vs 有声但没转出字（老大要能看出是哪一种）
            loud = float(getattr(self, "_last_loud", 0.0) or 0.0)
            if loud >= 0.0015:
                self.hint.setText("🎤 听到了（电平 %.4f）但没转出字，再按住说一次？" % loud)
                self._append("泡泡", "听到了但没转出字，再说一次？")
            else:
                self.hint.setText("🎤 没听清：凑近点，再说一次？")
                self._append("泡泡", "没听清，再说一次？")
            return
        # 2026-11-26 老大要的：**只写进输入框，不自动发**——手点「发送」（或回车）
        # 才真的发出去。认错了还能在框里改两个字再发。
        self.input.setText(text)
        try:
            self.input.setFocus()
            self.input.selectAll()
        except Exception:  # noqa: BLE001
            pass
        self.hint.setText("🎤 听成了「%s」——看一眼，点「发送」或回车再发。"
                          % str(text)[:40])
        glog("语音结果已填进输入框（没自动发）：%r" % str(text)[:60])

    @_safe
    def _on_voice_failed(self, msg: str) -> None:
        if self._recording:
            return          # 正在录新的一轮，别拿上一轮的错误把界面打断
        self._reset_voice_btn()
        self.hint.setText("🎤 " + str(msg))
        self._append("泡泡", str(msg))

    @_safe
    def _on_mic_level(self, level: float) -> None:
        """按住时的电平条：一眼能看出「麦克风到底有没有在收」。

        一直在 ▁ = 这台设备没在收（换设备/查麦克风）；起 ▃ 以上 = 收到了。
        """
        if not self._recording:
            return
        if level > 0.03:
            bar = "▇▇▇"
        elif level > 0.012:
            bar = "▅▅▅"
        elif level > 0.005:
            bar = "▄▄▄"
        elif level > 0.002:
            bar = "▃▃▃"
        elif level > 0.0008:
            bar = "▂▂▂"
        else:
            bar = "▁▁▁"
        self.hint.setText("🎤 正在听… %s（说完松手）" % bar)

    # ------------------------------------------------------------ 游戏时暂停主动识屏
    def _gateway_voice(self, suspend: bool, wait: float = 0.0) -> bool:
        """让网关让出 / 收回麦克风。

        走一条**串行**的后台队列：开麦线程和松手几乎同时发生，两个 HTTP 乱序
        到达的话（stop 先到、start 后到），网关会让出麦克风然后 25 秒不还——
        小游戏这边接下来按住说话就没声音了。串行就绝不会乱序。

        wait>0 时等这条发完（最多等这么久）——开麦线程要等网关真放开设备再开流。
        """
        q = self._gw_q
        if q is None:
            q = queue.Queue()
            self._gw_q = q
            threading.Thread(target=self._gw_voice_worker, args=(q,),
                             name="game-gwvoice", daemon=True).start()
        ev = threading.Event()
        q.put((bool(suspend), ev))
        if wait <= 0:
            return True
        return bool(ev.wait(wait))

    def _gw_voice_worker(self, q: "queue.Queue") -> None:
        while True:
            item = q.get()
            suspend, ev = item if isinstance(item, tuple) else (bool(item), None)
            try:
                body = json.dumps({"action": "start" if suspend else "stop"},
                                  ensure_ascii=False).encode()
                req = urllib.request.Request(
                    "http://127.0.0.1:9888/game/voice", data=body,
                    headers={"Content-Type": "application/json"})
                urllib.request.urlopen(req, timeout=8).read()
                glog("网关麦克风：%s" % ("让出" if suspend else "收回"))
            except Exception as exc:  # noqa: BLE001
                glog("网关麦克风%s失败（不影响本地录音）：%s"
                     % ("让出" if suspend else "收回", exc))
            finally:
                if ev is not None:
                    ev.set()

    def _set_active(self, active: bool) -> None:
        if self._active_sent == active:
            return
        self._active_sent = active
        self._post_active(active)

    def _post_active(self, active: bool) -> None:
        def run() -> None:
            try:
                body = json.dumps({"active": bool(active)}, ensure_ascii=False).encode()
                req = urllib.request.Request(
                    "http://127.0.0.1:9888/game/active", data=body,
                    headers={"Content-Type": "application/json"})
                urllib.request.urlopen(req, timeout=3).read()
            except Exception:
                pass
        threading.Thread(target=run, daemon=True, name="game-active").start()

    def _active_beat(self) -> None:
        """每 30 秒补一次 active=true：网关那边 90 秒没心跳就当窗口没了，
        把语音和识屏恢复（免得窗口崩了之后她一直聋着）。2026-11-26"""
        try:
            if self._active_sent is True and self.isVisible():
                self._post_active(True)
        except Exception:  # noqa: BLE001
            pass

    def _native_rect(self):
        """窗口的**真实**屏幕坐标（Qt 的 geometry 有时跟它对不上）。"""
        try:
            import ctypes
            import ctypes.wintypes as wt

            rect = wt.RECT()
            if not ctypes.windll.user32.GetWindowRect(
                    ctypes.c_void_p(int(self.winId())), ctypes.byref(rect)):
                return None
            return (rect.left, rect.top, rect.right, rect.bottom)
        except Exception:  # noqa: BLE001
            return None

    def _is_iconic(self) -> bool:
        """窗口是不是被**最小化**了（这时候 Win32 会把它停在 -25600 那儿）。"""
        try:
            import ctypes

            if ctypes.windll.user32.IsIconic(ctypes.c_void_p(int(self.winId()))):
                return True
        except Exception:  # noqa: BLE001
            pass
        try:
            return bool(self.isMinimized())
        except Exception:  # noqa: BLE001
            return False

    def _ensure_on_screen(self) -> None:
        """自检：窗口**被系统甩到屏幕外 / 缩成一条缝**就复位（最小化时不动）。

        2026-11-26 注意：最小化的窗口在 Win32 里也是 (-25600,-25600)、159x27，
        跟「坏窗口」长得一模一样——老大说「这是我最小化了」。
        所以**先看 IsIconic**：最小化就是人家的正常状态，别去拽回来；
        只有没最小化却还在屏幕外/小得离谱，才是真坏了。
        """
        try:
            if not self.isVisible():
                return
            if self._is_iconic():
                return                      # 老大自己最小化的：别动它
            rc = self._native_rect()
            if not rc:
                return
            left, top, right, bottom = rc
            width, height = right - left, bottom - top
            if left > -10000 and top > -10000 and width >= 300 and height >= 300:
                return
            self.showNormal()
            self.resize(620, 760)
            scr = QApplication.primaryScreen()
            if scr is not None:
                geo = scr.availableGeometry()
                self.move(geo.center().x() - 620 // 2, geo.center().y() - 760 // 2)
            glog("小游戏窗口被系统挪走了（%s），已复位到中间" % (rc,))
            self.raise_()
            self.activateWindow()
        except Exception as exc:  # noqa: BLE001
            glog("小游戏窗口自检失败：%s" % exc)

    @_safe
    def _toggle_tts(self, on: bool) -> None:
        """她在说话的总开关（点一下闭嘴、再点接着说）。"""
        self.tts_on = bool(on)
        try:
            self.tts_btn.setText("🔊 念" if on else "🔇 静音")
        except Exception:  # noqa: BLE001
            pass
        if not on:
            self._stop_speech()          # 正在念的那句也立刻停
            self.hint.setText("🔇 她先不出声（点「静音」恢复）")
        else:
            self.hint.setText(RULES.get(self.kind, ""))

    @_safe
    def _do_action(self, text: str) -> None:
        """让她跟着剧情动一下（选了什么/她说了什么，挑一个动作）。"""
        name, variant = _pick_action(text)
        if not name:
            return

        def run() -> None:
            try:
                payload = {"name": name}
                if variant:
                    payload["variant"] = variant
                body = json.dumps(payload, ensure_ascii=False).encode()
                req = urllib.request.Request(
                    "http://127.0.0.1:9888/game/action", data=body,
                    headers={"Content-Type": "application/json"})
                urllib.request.urlopen(req, timeout=4).read()
            except Exception:  # noqa: BLE001
                pass

        threading.Thread(target=run, daemon=True, name="game-action").start()

    @_safe
    def show_achievements(self) -> None:
        data = _load_ach()
        earned = data.get("earned") or {}
        lines = []
        for aid, name, desc in ACHIEVEMENTS:
            got = aid in earned
            when = ""
            if got:
                when = "  " + str((earned.get(aid) or {}).get("at") or "")[:10]
            lines.append("%s %s — %s%s" % ("🏅" if got else "🔒", name, desc, when))
        lines.append("")
        lines.append("玩过 %d 种游戏，解锁 %d/%d" %
                     (len(data.get("kinds") or []), len(earned), len(ACHIEVEMENTS)))
        QMessageBox.information(self, "成就", "\n".join(lines))

    def keyPressEvent(self, event) -> None:  # noqa: N802
        """腿不动手也能选：1~4 或 A~D 直接点选项（2026-11-26）。"""
        try:
            if self.opt_host.isVisible():
                key = int(event.key())
                idx = -1
                if Qt.Key_1 <= key <= Qt.Key_4:
                    idx = key - Qt.Key_1
                elif Qt.Key_A <= key <= Qt.Key_D:
                    idx = key - Qt.Key_A
                if 0 <= idx < len(getattr(self, "_options", [])):
                    self._pick_option(idx)
                    return
        except Exception:  # noqa: BLE001
            pass
        super().keyPressEvent(event)

    def closeEvent(self, event) -> None:  # noqa: N802
        self._finish_game()
        self._set_active(False)
        # 麦克风**不放手**（2026-11-26）：流留着，窗口再打开直接接着用，
        # 少开一次就少一次 close 的机会（close 会崩），也少唤醒一次蓝牙 HFP。
        # 流真掉了 `_ensure_stream` 会自己重开；窗口关着时它只是空转，不占人。
        super().closeEvent(event)

    def showEvent(self, event) -> None:  # noqa: N802
        self._set_active(True)
        super().showEvent(event)

    # ------------------------------------------------------------ 游玩总结 → 记忆
    def _finish_game(self) -> None:
        if self._recording:
            self._stop_record()
        # 先存档再清空（2026-11-26）：返回/换游戏/关窗都要能接着上次
        self._save_text_state()
        self._card_save_state()          # 2026-11-30：钓鱼/UNO 也存
        if len(self.transcript) < 2:
            self.transcript = []
            return
        kind = self.kind
        name = dict((k, n) for _, items in CATEGORIES for k, n in items).get(kind, "小游戏")
        turns = list(self.transcript)
        self.transcript = []
        threading.Thread(target=self._summarize_and_store,
                         args=(kind, name, turns), daemon=True).start()

    def _summarize_and_store(self, kind: str, name: str, turns: list[tuple[str, str]]) -> None:
        lines = []
        for who, text in turns[-24:]:
            lines.append("%s：%s" % (who, text.replace("\n", " ")[:160]))
        summary = ""
        try:
            body = json.dumps({"game": name, "text": "\n".join(lines)},
                              ensure_ascii=False).encode("utf-8")
            req = urllib.request.Request(
                "http://127.0.0.1:9888/summarize", data=body,
                headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=40) as resp:
                data = json.loads(resp.read().decode("utf-8", "replace"))
            summary = str(data.get("text") or "").strip()
        except Exception:
            summary = ""
        if not summary:
            summary = "和老大玩了一局%s，一共 %d 轮。" % (name, max(1, len(turns) // 2))
        self._remember(summary, name)

    def _remember(self, summary: str, name: str) -> None:
        try:
            payload = {
                "content": summary[:400],
                "source": "paopao_game",
                "memory_type": "game_log",
                "visibility": "private_pair",
                "importance": 0.6,
                "tags": ["小游戏", name],
                "occurred_at": datetime.now().isoformat(timespec="seconds"),
            }
            req = urllib.request.Request(
                "http://127.0.0.1:9889/memory/remember",
                data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                headers={"Content-Type": "application/json; charset=utf-8"})
            with urllib.request.urlopen(req, timeout=10) as resp:
                resp.read()
            glog("游玩记录已写进记忆：%s" % summary[:60])
        except Exception as exc:
            # 2026-11-30：以前这里是 print(flush=True)。气泡小工的 stdout 被关掉之后，
            # print 自己会抛 OSError(22)，把整个线程带崩、还在崩溃日志里刷一坨栈。
            glog("游玩记录写记忆失败：%s" % exc)

    def _clear_log(self) -> None:
        self.log.clear()
        self._log_started = False
        self.transcript = []

    def _append(self, who: str, text: str) -> None:
        if not text:
            return
        text = str(text).replace("\n", "<br>")
        self.transcript.append((who, str(text)))
        if self._log_started:
            self.log.append("<p style='margin:0 0 9px 0;'>&nbsp;</p>")
        self._log_started = True
        self.log.append("<p style='margin:0 0 9px 0;'><b>%s：</b>%s</p>" % (who, text))
        self._scroll_log_bottom()

    def _voice(self, text: str, force: bool = False) -> None:
        text = str(text or "").strip()
        if not getattr(self, "tts_on", True):     # 老大把「念」关了
            return
        if not text:
            return
        if len(text) > 600:
            text = text[:600]                     # 小说一段 300+ 字，别整段念到天亮
        if not force and self.kind in BOARD and not getattr(self.games, "last_speak", False):
            return
        def run() -> None:
            try:
                body = json.dumps({"text": text}, ensure_ascii=False).encode("utf-8")
                req = urllib.request.Request(
                    "http://127.0.0.1:9888/say", data=body,
                    headers={"Content-Type": "application/json"})
                raw = urllib.request.urlopen(req, timeout=5).read()
                # 2026-11-30：以前一声不响地吞掉——TTS 排不上队时老大只看到「她没声音」。
                # 现在留一行日志（念了哪句、网关回没回）。
                glog("念一句（%s）：%s | 网关回 %s"
                     % (self.kind, text[:40], raw.decode("utf-8", "replace")[:60]))
            except Exception as exc:
                glog("念这句失败（%s）：%s | %r" % (self.kind, exc, text[:40]))
        threading.Thread(target=run, daemon=True).start()

    def show_rules(self) -> None:
        if self.kind:
            QMessageBox.information(self, "规则", RULES.get(self.kind, "没有规则。"))
