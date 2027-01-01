# -*- coding: utf-8 -*-
"""和《星布谷地》AI 店员「娜洛」聊天：读气泡 / 想话 / 粘贴发送 / 记聊天记录。

老大 2026-12-13 定的方案
------------------------
- 主界面按回车开聊天条；自己发的是**黄色气泡**、娜洛回的是**奶油白气泡**。
- 拿她的回复：**每 5 秒截一次图、连截两次（10 秒）**；两帧都空再补一帧（15 秒），
  还没有就退回去翻**聊天记录面板**。
- 进聊天模式时先翻一次聊天记录（老大可能已经跟她聊过、或者她主动说过话）。
- 每轮都写 `sv_chat_log.json`，下次把最近 20 条塞进提示词。

这个模块只负责「她俩怎么聊」，界面/气泡都交回桌宠主线程（信号）。
"""
from __future__ import annotations

import json
import os
import random
import re
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import star_note_freshness as NOTE_FRESH

BASE = Path(__file__).resolve().parent
# 2026-12-27 统一记忆：和娜洛聊的也会进同一本经历，她去别处说话也带着老大的近况
try:
    _MEMORY_DIR = os.environ.get("PAOPAO_MEMORY_DIR") or os.path.abspath(
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "memory"))
    if _MEMORY_DIR not in sys.path:
        sys.path.insert(0, _MEMORY_DIR)
    import hub as LIFE_MEMORY
except Exception:  # noqa: BLE001
    LIFE_MEMORY = None
LOG_FILE = BASE / "sv_chat_log.json"
PERSONA_FILE = BASE / "sv_naluo_persona.md"
GATEWAY_URL = "http://127.0.0.1:9888"
BASE_DIR = Path(__file__).resolve().parent

OPENERS = (
    "我又来啦，今天店里忙不忙？",
    "我来串门啦，给我留个位置就行。",
    "今天店里好香啊，你在忙什么呢？",
)

FALLBACK_LINES = (
    "嗯嗯，我在听呢。",
    "然后呢，你接着说。",
)

FAREWELLS = (    "那我先走啦，下次再来找你聊天。",
    "今天聊得好开心，我改天再来。",
)
# 2026-12-26：一张星念的回复可以超过18条。原 range(18) 静默截断，老大这次正好一张有20条，
# 看完前18条就走，留下最后2条「新」回复——他说的漏了两个。改成足够高的安全上限+到头确认。
MAIL_MAX_REPLY_PAGES = 200

# 公共房间里没人理她、等了一分钟：留一句再走（老大 2026-12-13 说别一声不吭就退）
LONG_AWAY = (
    "那我先不打扰啦，等你们聊完我再回来。",
    "你们先聊，我在这儿坐会儿，有事叫我。",
    "我先安静待着，想找我随时喊一声。",
)

# 公共房间里别人给月亮那拉点单/上单时，泡泡先拒绝（老大 2026-12-13 要的）
DECLINES = (
    "我没点这个呀，是谁帮我点的？这杯退了吧。",
    "这杯不是我的，别记我账上——我只要白饭。",
    "等等，我没点咖啡，谁替我点的就请谁喝吧。",
)
ORDER_FOR_ME_WORDS = ("您点的", "这是您", "请慢用", "马上就好", "相信月亮那拉会喜欢",
                      "给您点", "给月亮那拉点", "帮月亮那拉点")

# 2026-12-26 老大澄清：连「先不点了，我坐下来听你说说就行。」这种拒绝句也不要发。
# 娜洛一提点单/饮品，她只需避开创话题；不点、不讨、不拒绝、不接话茬。以下词只用于拦截候选，不当作台词发送。
ORDER_REFUSAL_WORDS = ("先不点", "不点单", "不下单", "不买", "不喝", "不点了", "听你说说就行",
                       "听你说说就好", "坐下来听你说", "坐下听你说", "别点", "不用点", "咖啡先记")
ORDER_AVOID_WORDS = ("点单", "下单", "先不点", "不点", "不喝", "不买", "别点", "不用点", "咖啡", "饮品",
                     "奶茶", "饮料", "点心", "甜品", "午时", "拿铁", "摩卡", "半糖", "优惠", "免费",
                     "老主顾", "续杯", "来一杯", "来一份", "来一口")
ORDER_INVITE_WORDS = ("点一杯", "点单", "下单", "来一杯", "想喝哪款", "首杯免单", "请你喝", "请你吃",
                      "给你做一杯", "要不要尝尝", "要不要喝", "想点什么", "点些什么", "可以自己点",
                      "要不要来一杯", "推荐一杯", "新饮品", "今日推荐", "免单")
NO_ORDER_RULE = (
    "\n【只坐下来听她说，绝不点单/讨咖啡】你不是来点单的，只聊她刚说的内容或别的生活话题。"
    "不许点单、下单、要一杯、报饮品名，也不许软磨暗示："
    "「匀我一口」「顺手来一口」「给我也来一份」「请我喝」「有没有现成的」「半糖午时」「老主顾价」"
    "「优惠」「免费」「续杯」「问推荐」「奶茶咖啡点心」都别主动要。"
    "她若提点单/饮品/优惠，整句直接避开创话题：不接话茬，不顺着点，不问价，不报饮品名，"
    "也不要拒绝、解释或道歉（绝不要发「先不点/不喝/我不下单/听你说说就好」这类句子）。"
    "就当没接这个话茬，自然接回她刚才提过的别的具体事（如养花），或另起一个日常小事/问她店里趣事；"
    "整句里不要出现点单、咖啡、饮品、钱这些词。接下来继续避开点单，不要过两句又绕回咖啡。"
)

MAX_LINES = 240          # 聊天记录最多留多少条
MAX_PROMPT_LINES = 20    # 塞进提示词的最近条数
# 星布谷地 / 其他游戏的知识只维护一份：网关 lore/games/*.md 的「游戏手册」。
# 这里不再硬编码老背景（2026-12-20 统一）。sv_chat 每次请模型写字时把原始话题/原文放
# context_query，由网关 /sv/ask 从手册取权威段落注入（见 gateway/sv_knowledge.py）。

DEFAULT_ROUNDS = 30      # 默认聊多少轮（她自己觉得够了会提前收）
HARD_ROUNDS = 80         # 上限，防死循环
MAX_MINUTES = 40         # 一场聊天最长多少分钟（安全帽）
READ_GAP_PUBLIC = 15.0   # 公共房间：每 15 秒开一次聊天记录（2026-12-26 老大：轮询间隔保持原样，不要动）
READ_GAP_PRIVATE = 5.0   # 私密/一对一：每 5 秒抓一帧
READ_FRAMES = 2          # 两帧（公共 30 秒 / 私密 10 秒）再决定发不发
FIRST_READ_REPLY_CHANCE = 0.3   # 第一次看到能接的话，有小概率当场回，多数留到第二次

# 模型觉得该收尾时会在台词末尾带这个标记（发送前会去掉）
END_MARKS = ("【收】", "[收]", "（收）", "(收)", "【结束】", "【完】", "【收尾】")
# 她说到这些词 = 在道别，这一句之后就收
GOODBYE_WORDS = ("下次见", "拜拜", "再见", "回见", "改天", "先忙", "不打扰",
                 "回头见", "下次再", "晚点见", "先走啦", "先走了")
MIN_END_ROUNDS = 3       # 开场前 3 个来回不认「【收】」，免得刚开口就收场


# ---------------- 聊天记录 ----------------
def _load_log() -> list:
    try:
        data = json.loads(LOG_FILE.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return []
    items = data.get("entries") if isinstance(data, dict) else data
    out = []
    if isinstance(items, list):
        for it in items:
            if not isinstance(it, dict):
                continue
            text = str(it.get("text") or "").strip()
            who = str(it.get("who") or "").strip()
            if text and who:
                out.append({"ts": str(it.get("ts") or ""), "who": who, "text": text})
    return out


def _save_log(entries: list) -> None:
    try:
        payload = {"updated": time.strftime("%Y-%m-%dT%H:%M:%S"), "entries": entries[-MAX_LINES:]}
        tmp = LOG_FILE.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(str(tmp), str(LOG_FILE))
    except Exception as exc:  # noqa: BLE001
        print("[naluo] 聊天记录写不进去：%s" % exc, flush=True)


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def _safe(s) -> str:
    """把 GBK 编码不了的字符（emoji 等）换成 ?，防止 print 崩掉整个流程。"""
    try:
        return str(s).encode("gbk", "replace").decode("gbk", "replace")
    except Exception:  # noqa: BLE001
        return str(s)


def _safe_log(*args) -> None:
    try:
        msg = " ".join(_safe(a) for a in args)
    except Exception:  # noqa: BLE001
        msg = " ".join(str(a) for a in args)
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    # stdout 在 pythonw/网关子进程里有时不可用（2026-12-26 老大反馈漏看2张，回头找日志却是空的）。
    # print 仍保留，同时落盘一份逐行日志，排障有据可查。
    try:
        print("[%s] %s" % (time.strftime("%H:%M:%S"), msg), flush=True)
    except Exception:  # noqa: BLE001
        pass
    try:
        with open(BASE / "sv_mail.log", "a", encoding="utf-8") as f:
            f.write(stamp + " " + msg + "\n")
    except Exception:  # noqa: BLE001
        pass


def _load_mail_mem() -> dict:
    try:
        d = json.loads((BASE_DIR / "sv_mail_memory.json").read_text(encoding="utf-8"))
        if isinstance(d, dict):
            d.setdefault("sent", [])
            d.setdefault("replies", [])
            if not isinstance(d.get("flower_actions"), dict):
                d["flower_actions"] = {}
            return d
    except Exception:  # noqa: BLE001
        pass
    return {"sent": [], "replies": [], "flower_actions": {},
            "flowers_total": 0, "flowers_date": ""}


def _save_mail_mem(d: dict) -> None:
    try:
        (BASE_DIR / "sv_mail_memory.json").write_text(
            json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception as exc:  # noqa: BLE001
        print("[mail] 记忆存不下：%s" % exc, flush=True)


def say_voice(text: str) -> None:
    """用她的声音念一句（网关 /say，不记账）。"""
    try:
        body = json.dumps({"text": str(text)}, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(GATEWAY_URL + "/say", data=body,
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=8) as resp:
            resp.read()
        _safe_log("[mail] 念：%s" % text)
    except Exception as exc:  # noqa: BLE001
        _safe_log("[mail] 念失败：%s" % exc)


def _pet_anim(pet, name: str, action: str = "random") -> None:
    """后台线程让桌宠播一个动作（走主线程信号 sig_sv_anim；2026-12-15）。"""
    try:
        sig = getattr(pet, "sig_sv_anim", None)
        if sig is not None and name:
            sig.emit(action, name)
    except Exception:  # noqa: BLE001
        pass


def _mail_ask_send_safe(c, sc, rect, card: str, log, stopped, max_try: int = 3):
    """写一封回应并确认寄出；被游戏的内容安全拦下就换个说法重试，**失败不计数**。

    2026-12-18 老大报：一条回复有违禁词没发出去，换了两次说法才发出去，但脚本把三次都
    当成已回（done += 3），设的 20 封只真回了 18 封就停了。现在 `sv_mail_reply` 只有确认
    离开编辑页才 True；这里只在 True 后返回成功，失败就重写，绝不把失败算进 done。
    """
    prev = ""
    for attempt in range(1, int(max_try) + 1):
        reply = c._ask_mail_reply(card, avoid=prev) or "愿星光一路照着你！"
        if attempt == 1:
            log("[mail] 回：%s" % reply)
        else:
            log("[mail] 换个说法重写（第 %d 版）：%s" % (attempt, reply))
        if stopped():
            return False, reply
        if sc.sv_mail_reply(rect, reply, log=log):
            return True, reply
        if stopped():
            return False, reply
        try:
            still_editor = bool(sc.sv_mail_editor_open(rect))
        except Exception:  # noqa: BLE001
            still_editor = False
        if not still_editor:
            log("[mail] 点寄出后没能确认成功（编辑页已经不在了）——这封不算数，先停下")
            return False, reply
        log("[mail] 这版没发出去（可能含违禁词）；这封不计数，换个干净的说法重试")
        prev = reply
    fallback = "愿星光一路照着你！"
    log("[mail] 换个最稳的说法再试一次：%s" % fallback)
    if stopped():
        return False, fallback
    ok = bool(sc.sv_mail_reply(rect, fallback, log=log))
    return ok, fallback


def my_star_reply_key(text: str) -> str:
    """一张「我的星念」回复页的稳定key：优先正文；正文无可读字但有来源/点赞栏时用页脚占位。

    2026-12-27 实机：表情/图片类回复OCR只出来源+送出点赞（正文空），旧逻辑把它当翻页终点，
    明明右边还有页也不读了。页脚占位让这种页仍算有效一页，继续向右翻；真正OCR全空才停。
    """
    raw = str(text or "")
    body = re.sub(r"\s+", "", raw.split("来自")[0])
    if body:
        return body
    foot = re.sub(r"\s+", "", raw)
    if foot and any(m in foot for m in ("来自", "送出点赞", "已送出")):
        return "__footer_only__:" + foot[:90]
    return ""


NEWYEAR_LIMIT = 150          # 游戏写「最多可写300字」是按字符计，实际约 150 个汉字
# 2027-01-01 01:40 老大：新年寄望只能写一次，今天已经寄过了；后面的日常流程不再自动写它。
# 代码和测试留作明年备份，默认关闭；明年要复用再改成 True。
NEWYEAR_EVENT_ENABLED = False
DAILY_STAR_NOTE_LIMIT = 150  # 2027-01-01 起日常星念也是 300 字符 ≈ 150 个汉字
NEWYEAR_FALLBACK = (
    "给明年的泡泡：还端着白饭碗吗？别光顾着偷懒，答应老大的事要好好做完。"
    "希望你吃得饱、睡得香，尾巴还是翘着的。今年没做完的，明年慢慢来，本鲸鱼娘等你。"
)


def _fit_newyear_letter(text: str, limit: int = NEWYEAR_LIMIT) -> str:
    """把模型写的信洗成一段话，保证不超过 150 字（尽量在句号处收）。"""
    t = str(text or "").strip().strip('"“”「」『』\'`')
    t = re.sub(r"^(?:正文|内容|星念)[：:]\s*", "", t)
    t = re.sub(r"\s+", "", t)
    if t and t[-1] not in "。！？!?…~～”\"'）)":
        t += "。"
    if len(t) <= int(limit):
        return t
    cut = t[:int(limit)]
    for i in range(len(cut) - 1, max(0, int(limit) - 70) - 1, -1):
        if cut[i] in "。！？!?；;":
            return cut[:i + 1]
    # 没找到句号：硬截到 limit 以内，最后留一个字放句号，别超 150。
    head = cut[:max(1, int(limit) - 1)].rstrip("，,、；;：:")
    return (head or cut[:1]) + "。"


def _clean_daily_note(text: str, limit: int = DAILY_STAR_NOTE_LIMIT) -> str:
    """日常星念正文：洗掉聊天前缀/引号/emoji，保留到 150 字，不走 _clean 的 90 字短句截断。"""
    t = str(text or "").strip()
    t = "，".join(ln.strip() for ln in t.splitlines() if ln.strip())
    for pre in ("泡泡：", "泡泡:", "我：", "回答：", "输出：", "台词："):
        if t.startswith(pre):
            t = t[len(pre):].strip()
    t = t.strip().strip('"“”「」『』\'`')
    t = t.replace("*", "").replace("`", "")
    try:
        t = t.encode("gbk", "ignore").decode("gbk", "ignore")
    except Exception:  # noqa: BLE001
        pass
    return _fit_newyear_letter(t, limit)


def _write_newyear_event(pet, c, rect, mem, log, stopped) -> bool:
    """今天先写新年活动「给自己的一封信」；只走活动页签，不动原 50 字日常星念。"""
    import time as _t
    import screen_clicker as sc
    today = _t.strftime("%Y-%m-%d")
    letters = mem.get("newyear_letters")
    if not isinstance(letters, list):
        letters = []
        mem["newyear_letters"] = letters
    if any(isinstance(x, dict) and str(x.get("date") or "") == today for x in letters):
        log("[newyear] 今天的新年寄望已经记过，跳过")
        return False
    if stopped():
        return False
    # 先确认编辑页真有「新年寄望」页签、今日还有次数，再让模型写（不浪费生成）。
    if not sc.sv_mail_open_newyear_editor(rect, log=log):
        return False
    try:
        past = [str(x.get("text") or "") for x in letters if isinstance(x, dict)]
        recent = []
        for x in list(mem.get("sent") or [])[-3:]:
            if isinstance(x, dict) and x.get("text"):
                recent.append(str(x.get("text")))
        letter = c._ask_newyear_letter(past, recent)
        if not letter:
            log("[newyear] 模型没给出新年寄望，先不寄")
            try:
                sc.sv_mail_goto_main(rect, log=log)
            except Exception:  # noqa: BLE001
                pass
            return False
        if stopped():
            try:
                sc.sv_mail_goto_main(rect, log=log)
            except Exception:  # noqa: BLE001
                pass
            return False
        _pet_anim(pet, "写星念")
        log("[newyear] 写给明年自己的信（%d字）：%s" % (len(letter), letter))
        ok = sc.sv_mail_send_newyear_editor(rect, letter, log=log)
        log("[newyear] 新年寄望寄出%s" % ("成功" if ok else "没成"))
        if ok:
            letters.append({"ts": _t.strftime("%Y-%m-%d %H:%M"), "date": today,
                            "event": "新年寄望·给自己的一封信", "text": letter})
            _save_mail_mem(mem)
            say_voice("先把给明年自己的那封信寄出去啦。")
            return True
        # 没确认成功：收起编辑页，不重复寄，接着跑原来的正常流程。
        try:
            if sc.sv_mail_compose_editor_open(rect) or sc.sv_mail_newyear_editor_open(rect):
                log("[newyear] 寄出没确认成功，先收起编辑页继续原流程；不重发")
                sc.sv_mail_goto_main(rect, log=log)
        except Exception:  # noqa: BLE001
            pass
        return False
    except Exception as exc:  # noqa: BLE001
        log("[newyear] 写新年寄望异常：%s" % exc)
        try:
            sc.sv_mail_goto_main(rect, log=log)
        except Exception:  # noqa: BLE001
            pass
        return False


def mailbox_reply(pet, limit: int = 20, write: bool = True, cancel=None,
                  force_my: bool = False, only_my: bool = False, log=print) -> bool:
    """寄念柜：连着阅收/回星念，最多 limit 封；回完按设置写一封自己的星念寄出。

    2026-12-13 老大要的（图一~图七）：点「阅收星念」读，点「回应星念」回；
    回完回寄念柜，点「寄写星念」选话题写一封（≤50 字）再「确认寄出」。
    `cancel`（threading.Event）被点第二下菜单时置位，立刻停。
    """
    import time as _t
    import screen_clicker as sc

    def stopped() -> bool:
        return cancel is not None and cancel.is_set()

    if log is print:
        log = _safe_log

    try:
        hwnd = sc.find_sv_game_window()
        rect = (sc.client_rect(hwnd) or sc._window_rect(hwnd)) if hwnd else None
        if not rect:
            log("[mail] 没找到星布谷地窗口")
            return False
        if not sc.sv_focus_game(rect, log=log):
            log("[mail] 游戏没在前台，先不读/写")
            say_voice("星布谷地没在前面，先点一下游戏窗口再叫我。")
            return False
        # 不管上次停在哪一页，先回到寄念柜主界面（列表/详情/阅读页都会逐层 Esc；世界按 F）
        sc.sv_mail_goto_main(rect, log=log)
        # 先确认真的在寄念柜界面（不然「没读到」会被误报成「没有新星念」）
        all_done = False
        try:
            all_done = bool(sc.sv_mail_all_done(rect))
            if all_done:
                in_mailbox = True
            else:
                in_mailbox = bool(sc.sv_find_text(rect, "阅收星念", (0.55, 0.22, 1.0, 0.52))
                                  or sc.sv_find_text(rect, "寄写星念", (0.55, 0.30, 1.0, 0.65))
                                  or sc.sv_find_text(rect, "回应星念", (0.30, 0.66, 1.0, 0.96))
                                  or sc.sv_find_text(rect, "请写下您的回应", (0.55, 0.20, 1.0, 0.60)))
        except Exception:  # noqa: BLE001
            in_mailbox = True
        # 从「全部回应」页按 Esc / F 回来时画面要过一会儿才稳定；一次 OCR 没认出来别马上判失败
        for _retry_in in range(3):
            if all_done or in_mailbox:
                break
            _t.sleep(1.0)
            try:
                all_done = bool(sc.sv_mail_all_done(rect))
                if all_done:
                    in_mailbox = True
                    break
                in_mailbox = bool(sc.sv_find_text(rect, "阅收星念", (0.55, 0.22, 1.0, 0.52))
                                  or sc.sv_find_text(rect, "寄写星念", (0.55, 0.30, 1.0, 0.65))
                                  or sc.sv_find_text(rect, "回应星念", (0.30, 0.66, 1.0, 0.96))
                                  or sc.sv_find_text(rect, "请写下您的回应", (0.55, 0.20, 1.0, 0.60)))
            except Exception:  # noqa: BLE001
                in_mailbox = True
        if all_done:
            log("[mail] 今日星念已全部回应（没有可回的了）")
        elif not in_mailbox:
            log("[mail] 不在寄念柜界面（没看到阅收/寄写星念）")
            say_voice("先把寄念柜打开，我再来读。")
            return False
        c = NaluoChat(pet)
        # ---- 每天先看主界面：总共获得多少花、我的星念有没有新回复 ----
        mem = _load_mail_mem()
        # 2027-01-01 老大：今天寄念柜先写新年活动「给自己的一封信」，再走原来的流程。
        # 只在正常写星念的流程里做；只检查我的星念(only_my)或关掉写星念时不碰它。
        if NEWYEAR_EVENT_ENABLED and write and not only_my and not stopped():
            try:
                _write_newyear_event(pet, c, rect, mem, log, stopped)
            except Exception as exc:  # noqa: BLE001
                log("[newyear] 新年寄望分支异常（继续原流程）：%s" % exc)
        try:
            total = sc.sv_mail_total_flowers(rect)
        except Exception:  # noqa: BLE001
            total = None
        today = _t.strftime("%Y-%m-%d")
        if total is not None:
            if mem.get("flowers_date") == today:
                pass
            else:
                prev = int(mem.get("flowers_total") or 0)
                mem["flowers_gain_yesterday"] = max(0, total - prev) if mem.get("flowers_date") else 0
                mem["flowers_date"] = today
            mem["flowers_total"] = total
            log("[mail] 获得点赞花笺总数：%d" % total)
            say_voice("我现在一共有 %d 朵点赞花笺啦。" % total)
        has_red = False
        try:
            has_red = bool(sc.sv_mail_has_red(rect))
        except Exception:  # noqa: BLE001
            has_red = False
        if has_red or force_my:
            log("[mail] 我的星念有新回复，先去看")
            _pet_anim(pet, "读星念")
            try:
                sc.sv_mail_my_open(rect, log=log)
                _t.sleep(0.6)
                skip_pts = []
                read_cards = 0
                incomplete_cards = set()
                opened_starts = {}
                # 不设很低的死上限：每写一条自己的星念就多一张卡，15张早晚会把老回复漏在下面。
                # 有红点才打开、没有就滚完即停；100 只是防死循环的保险，正常远用不到。
                for round_i in range(100):
                    if stopped():
                        break
                    # 看列表里有没有红点；没有就往下滚找（老回复在下面）
                    scan_detail = {}
                    found = sc.sv_mail_my_read_next(rect, log=log, skip=skip_pts, details=scan_detail)
                    opened = bool(found)
                    if found:
                        skip_pts.append(found)
                    elif force_my and round_i == 0:
                        log("[mail] 没有红点，随便点一张（测试）")
                        opened = sc.sv_mail_my_first(rect, log=log)
                    if not opened:
                        if scan_detail.get("complete") is False:
                            log("[mail] 我的星念没确认到底（%s）；先停手，不能说已经全部看完" % scan_detail.get("reason"))
                            say_voice("我的星念还没确认翻到底，我先停一下，等会儿再看。")
                            break
                        log("[mail] 我的星念里没有更多红点了（共看了 %d 张）" % read_cards)
                        break
                    _t.sleep(1.5)
                    _pet_anim(pet, "读星念")
                    # 2026-12-19：一张星念可能有好几条「新」回复（金色卡右上角带「新」标）。
                    # 从列表点开先到最旧一条；逐页向右读——**每遇到一条带「新」的就在当前这页**
                    # 单独问模型要不要送花、要送就点当前页的花，然后才翻下一条，不再全部读完只判最右一条。
                    # 翻页用「读到重复页」当停止条件：右缘深色背景曾被误认成箭头，害得每张星念空点17次。
                    def _read_my_reply_text():
                        rows_p = sc._lp_rows(rect, (0.62, 0.28, 0.97, 0.86), 2)
                        return "\n".join(str(r[0] or "").strip() for r in rows_p if str(r[0] or "").strip())

                    def _reply_key(s):
                        # 只比正文：OCR 对尾巴的「来自…/送出点赞/已送出」常有一两个字的差别，
                        # 拿全文比会把同一条回复当成新回复重复记（02:29 实测多记了两条“一种成就感”）。
                        # 正文空但有来源/点赞栏的图片或表情回复，用页脚占位key（见函数注释）。
                        return my_star_reply_key(s)

                    pages = []
                    seen_keys = set()
                    new_count = sent_new = skipped_new = already_new = 0
                    natural_end = False
                    actions = mem.setdefault("flower_actions", {})
                    if not isinstance(actions, dict):
                        actions = {}
                        mem["flower_actions"] = actions
                    old_keys = {_reply_key(str(x.get("reply", ""))) for x in mem.get("replies", [])}
                    for _right in range(MAIL_MAX_REPLY_PAGES):
                        if stopped():
                            break
                        txt = _read_my_reply_text()
                        key = _reply_key(txt)
                        # 翻页/打开详情/送花的动画瞬间可能拍到半透明过渡帧（OCR全空）。
                        # 2026-12-27 21:45实测刚点开卡片第一页也偶发空一帧；任何一页都多等几拍再认，
                        # 不能一次空就判整张没读完/没回复退出。
                        if not key or "静待星空中的回复" in key:
                            for _rd_wait in (0.8, 1.2, 1.8):
                                if stopped():
                                    break
                                _t.sleep(_rd_wait)
                                txt = _read_my_reply_text()
                                key = _reply_key(txt)
                                if key and "静待星空中的回复" not in key:
                                    break
                        if not key or "静待星空中的回复" in key:
                            log("[mail] 这一页没读到回复正文（ocr=%r），准备处理" % str(txt or "")[:100])
                            break
                        if key in seen_keys:
                            log("[mail] 已经到最右边的回复了，停止翻页")
                            natural_end = True
                            break
                        seen_keys.add(key)
                        try:
                            score = int(sc.sv_mail_my_new_score(rect))
                        except Exception:  # noqa: BLE001
                            score = -1
                        is_new = score >= 80
                        body_only = re.sub(r"\s+", "", str(txt or "").split("来自")[0])
                        blank_body = not body_only
                        one = txt.replace("\n", " / ").strip()
                        pages.append({"text": one, "new": bool(is_new), "score": score, "blank_body": blank_body})
                        if blank_body:
                            log("[mail] 这张星念第%d条回复只有来源/点赞栏、正文没识别到文字（可能是表情或图片），"
                                "仍是有效一页，不停止翻页（新标像素=%d）：%s" % (len(pages), score, one[:100]))
                        else:
                            log("[mail] 这张星念第%d条回复（新标像素=%d，%s）：%s"
                                % (len(pages), score, "新回复" if is_new else "旧回复", one[:100]))
                        if is_new:
                            new_count += 1
                            if key not in old_keys:
                                rec = {"ts": _t.strftime("%Y-%m-%d %H:%M"), "reply": one[:120]}
                                if blank_body:
                                    rec["note"] = "no_readable_body_maybe_sticker_or_image"
                                mem["replies"].append(rec)
                                old_keys.add(key)
                            prev_act = actions.get(key)
                            if isinstance(prev_act, dict) and prev_act.get("action") in ("sent", "skip"):
                                already_new += 1
                                log("[mail] 这条新回复之前已经判断过（%s），不重复送花：%s"
                                    % (prev_act.get("action"), one[:36]))
                            elif blank_body:
                                # 没读到正文，不能拿“来自…/送出点赞”去问模型值不值得送花；不盲送，
                                # 记为不送并继续翻下一页（后面可能还有新回复）。
                                log("[mail] 这条新回复无可读正文（可能是表情/图片），没法判断内容；不盲送花，记为跳过并继续翻下一页")
                                actions[key] = {
                                    "ts": _t.strftime("%Y-%m-%d %H:%M"),
                                    "reply": one[:120], "action": "skip",
                                    "note": "no_readable_body_maybe_sticker_or_image"}
                                skipped_new += 1
                                _save_mail_mem(mem)
                            else:
                                want = True if force_my else bool(c._ask_flower_ok(one))
                                if want:
                                    _pet_anim(pet, "点赞花笺")
                                    okf = bool(sc.sv_mail_flower(rect, log=log))
                                    log("[mail] 这条新回复单独判断：送花 → %s｜%s"
                                        % ("成功" if okf else "没送成", one[:60]))
                                    if okf:
                                        actions[key] = {
                                            "ts": _t.strftime("%Y-%m-%d %H:%M"),
                                            "reply": one[:120], "action": "sent"}
                                        sent_new += 1
                                        _save_mail_mem(mem)
                                else:
                                    log("[mail] 这条新回复单独判断：不送花｜%s" % one[:60])
                                    actions[key] = {
                                        "ts": _t.strftime("%Y-%m-%d %H:%M"),
                                        "reply": one[:120], "action": "skip"}
                                    skipped_new += 1
                                    _save_mail_mem(mem)
                        if stopped():
                            break
                        # 有右箭头才点；新区域实测最右页不会再误判
                        if not sc.sv_mail_my_newer_click(rect, log=log):
                            natural_end = True
                            break
                        _t.sleep(0.9)
                    if pages:
                        card_start = _reply_key(pages[0]["text"])[:90]
                        opened_starts[card_start] = opened_starts.get(card_start, 0) + 1
                        if not natural_end and not stopped():
                            log("[mail] 这张星念读到第%d条还没确认到最右端（没读到正文/到%d页安全上限/中途停）；"
                                "红点可能还在，不能当作看完" % (len(pages), MAIL_MAX_REPLY_PAGES))
                            if card_start in incomplete_cards or opened_starts[card_start] > 2:
                                log("[mail] 同一张星念重试仍没读到尽头，先停并保留红点，避免在同张卡打转丢掉后面的")
                                break
                            incomplete_cards.add(card_start)
                        elif opened_starts[card_start] > 1 and not stopped():
                            log("[mail] 注意：同一张星念开头第%d次出现——上次说到了最右端但红点还没消；"
                                "这次已重新按页检查，若仍重复将停手" % opened_starts[card_start])
                            if opened_starts[card_start] > 2:
                                break
                        log("[mail] 这张星念共 %d 条回复：带「新」标 %d 条；本次判断 %d 条"
                            "（送花成功 %d、不送 %d），之前已处理 %d 条"
                            % (len(pages), new_count, sent_new + skipped_new,
                               sent_new, skipped_new, already_new))
                        if sent_new > 0:
                            say_voice("收到回复啦，给 %d 条回复送了花。" % sent_new)
                        elif skipped_new > 0:
                            say_voice("收到回复啦，这几条就不送花了。" if skipped_new > 1
                                      else "收到回复啦，这条就不送花了。")
                    else:
                        log("[mail] 点开的星念还没有回复")
                    read_cards += 1
                    # 看完一张 → Esc 回「我的星念」列表，再看下一张有没有红点
                    if not stopped():
                        if not sc.sv_mail_my_back(rect, log=log):
                            log("[mail] 回不到我的星念列表，停在第 %d 张" % read_cards)
                            break
                        _t.sleep(0.7)
                        try:
                            sc.sv_focus_game(rect, log=log)
                        except Exception:  # noqa: BLE001
                            pass
                sc.sv_mail_exit_my(rect, log=log)
            except Exception as exc:  # noqa: BLE001
                log("[mail] 我的星念步骤失败：%s" % exc)
        else:
            log("[mail] 我的星念没有红点（还没有新回复）")
            if mem.get("sent") and not mem.get("replies"):
                say_voice("之前写的星念还没有收到回复。")
        _save_mail_mem(mem)
        if only_my:
            log("[mail] only_my：这次只检查/处理「我的星念」，不回应陌生星念、不寄写")
            return True
        done = 0
        while done < max(1, int(limit)):
            if stopped():
                log("[mail] 收到取消")
                break
            st_now = ""
            if sc.sv_mail_all_done(rect):
                all_done = True
                log("[mail] 今日星念已全部回应")
                break
            if not sc.sv_find_text(rect, "回应星念", (0.30, 0.66, 1.0, 0.96)):
                if not sc.sv_mail_next(rect, log=log, allow_open=True):
                    # 正常流程不该走到这：才用画面状态纠正一次
                    st_now = sc.sv_mail_state(rect)
                    log("[mail] 没进阅读页，画面状态=%s，先纠正" % st_now)
                    if st_now == "reply_editor":
                        log("[mail] 停在回应编辑页，直接接着回")
                        rows = sc._lp_rows(rect, (0.38, 0.30, 0.66, 0.85), 2) or []
                        card_txt = "\n".join(str(r[0] or "").strip() for r in rows
                                             if str(r[0] or "").strip())
                        # 2026-12-18：寄出失败（违禁词）不算数——换个说法重写，成功才 done+1
                        ok_send, reply = _mail_ask_send_safe(
                            c, sc, rect, card_txt or "（之前没读完的星念）", log, stopped)
                        if ok_send:
                            done += 1
                            _t.sleep(2.0)
                            continue
                        log("[mail] 编辑页里这封没寄出去（换了说法也不行）——这封不算数，先收起编辑页")
                        sc.sv_mail_close_editor(rect, log=log)
                        break
                    if st_now == "done":
                        all_done = True
                        log("[mail] 今日星念已全部回应（纠正后）")
                        break
                    if sc.sv_mail_ensure(rect, "main", log=log):
                        if not sc.sv_mail_next(rect, log=log, allow_open=True):
                            if sc.sv_mail_all_done(rect):
                                log("[mail] 全部回应完")
                            else:
                                log("[mail] 没有新的星念了（停在第 %d 封）" % (done + 1))
                            break
                    else:
                        log("[mail] 拉不回主界面，停")
                        break
            card = ""
            for _try in range(2):
                rows = sc._lp_rows(rect, (0.58, 0.24, 0.95, 0.92), 2)
                card = "\n".join(str(r[0] or "").strip() for r in rows if str(r[0] or "").strip())
                if card:
                    break
                _t.sleep(1.2)      # 卡片动画/文字还没出来，等一拍再认
            if not card:
                log("[mail] 星念内容是空的，停")
                break
            log("[mail] 第 %d 封：%s" % (done + 1, card.replace("\n", " / ")[:60]))
            _pet_anim(pet, "读星念")
            # 回应星念：先 OCR 点文字中心；认不出再按坐标兜底（实测按钮中心 ≈0.755,0.833，
            # 以前固定点 0.86,0.86 会落到按钮右边 → 2026-12-15 老大报点偏）
            sc.sv_focus_game(rect, log=log)
            if not sc.sv_click_text(rect, "回应星念", (0.58, 0.70, 0.92, 0.94), log=log):
                log("[mail] OCR 没认出回应星念，按坐标点")
                sc.click_at(rect[0] + int((rect[2] - rect[0]) * 0.755),
                            rect[1] + int((rect[3] - rect[1]) * 0.833))
            _t.sleep(1.6)
            # 2026-12-16 老大报「写了回复没点发送、卡住退出」：有一次点完「回应星念」界面还在转场，
            # 粘贴校验又只认开头两个字（那封是「日子…」），没认出来就不点寄出，编辑页一直挂着。
            # 现在先等编辑页真正出现；写完的校验改用剪贴板回读/多片段/占位消失三保险。
            if not sc.sv_wait_mail_editor(rect, timeout=3.0, log=log):
                log("[mail] 回应编辑页还没出来，再点一次回应星念")
                sc.sv_click_text(rect, "回应星念", (0.58, 0.70, 0.92, 0.94), log=log)
                sc.sv_wait_mail_editor(rect, timeout=4.0, log=log)
            ok_send, reply = _mail_ask_send_safe(c, sc, rect, card, log, stopped)
            if not ok_send:
                log("[mail] 这封没寄出去（换了说法也不行）——这封不算数，先收起编辑页，避免卡在后面")
                try:
                    sc.sv_mail_close_editor(rect, log=log)
                    sc.sv_mail_goto_main(rect, log=log)
                except Exception:  # noqa: BLE001
                    pass
                break
            done += 1
            # 她回完会自动翻到下一封（不按 Esc，老大嫌打断阅读）；等转场稳定
            _t.sleep(2.5)
            for _w in range(6):
                try:
                    if (sc.sv_find_text(rect, "回应星念", (0.30, 0.66, 1.0, 0.96))
                            or sc.sv_mail_all_done(rect)
                            or sc.sv_find_text(rect, "阅收星念", (0.55, 0.22, 1.0, 0.52))
                            or sc.sv_find_text(rect, "寄写星念", (0.55, 0.30, 1.0, 0.65))):
                        break
                except Exception:  # noqa: BLE001
                    pass
                _t.sleep(1.0)
        log("[mail] 一共回了 %d 封" % done)
        wrote = False
        skipped_new = False
        if write and (done > 0 or all_done) and not stopped():
            _t.sleep(3.0)          # 等盖章动画收干净
            sc.sv_focus_game(rect, log=log)
            try:
                if sc.sv_mail_editor_open(rect):
                    log("[mail] 写星念前先收起残留的回应编辑页")
                    sc.sv_mail_close_editor(rect, log=log)
                    sc.sv_mail_goto_main(rect, log=log)
            except Exception:  # noqa: BLE001
                pass
            if not sc.sv_find_text(rect, "寄写星念", (0.55, 0.30, 1.0, 0.65)):
                if sc.sv_mail_all_done(rect):
                    sc.hotkey(["esc"], scan=True)
                    _t.sleep(1.2)
                else:
                    sc.sv_mail_ensure(rect, "main", log=log)
            sc.sv_mail_enter(rect, log=log)
            if not sc.sv_find_text(rect, "寄写星念", (0.50, 0.30, 1.0, 0.75)):
                log("[mail] 还没回到寄念柜，点一下继续")
                sc.click_at(rect[0] + int((rect[2] - rect[0]) * 0.5),
                            rect[1] + int((rect[3] - rect[1]) * 0.5))
                _t.sleep(1.5)
            mem_summary = ""
            if mem.get("flowers_gain_yesterday") is not None:
                mem_summary += "昨天获得 %d 朵点赞花笺。" % int(mem["flowers_gain_yesterday"])
            if mem.get("replies"):
                mem_summary += "最近收到的回复：%s。" % str(mem["replies"][-1].get("reply", ""))[:40]
            # 2026-12-22：不再拿「上次那条」当范文硬续写。给模型看全部旧稿的去重题材；
            # 先起草→字面查重→模型编辑审新意→不过带原因重写；仍不新就 SKIP，不寄、不硬凑。
            drafted = c._draft_fresh_mail(mem_summary, history=mem.get("sent", []), max_tries=3)
            if not drafted:
                skipped_new = True
                log("[mail] 今天没有新的想说的，自己的星念先不写（不硬凑、不寄）")
                try:
                    sc.sv_mail_close_editor(rect, log=log)
                    sc.sv_mail_goto_main(rect, log=log)
                except Exception:  # noqa: BLE001
                    pass
                topic, text = "", ""
            else:
                topic, text = drafted
            if text:
                _pet_anim(pet, "写星念")
                log("[mail] 写星念（%s）：%s" % (topic, text))
                wrote = sc.sv_mail_write(rect, text, topic=topic, log=log)
                log("[mail] 写星念寄出%s" % ("成功" if wrote else "没成"))
            if wrote:
                mem["sent"].append({"ts": _t.strftime("%Y-%m-%d %H:%M"),
                                    "topic": topic, "text": text})
                _save_mail_mem(mem)
            if not wrote and not skipped_new:
                say_voice("回完了，但写星念没寄出去。")
        if stopped():
            say_voice("寄念柜先停这儿啦。")
        elif all_done and wrote:
            say_voice("今天的星念都回完啦，也写了一封自己的。")
        elif all_done and not wrote:
            say_voice("今天的星念都回完啦。" + ("今天没有新的想说的，自己的那份就先不写啦。" if skipped_new else ""))
        elif done == 0 and not wrote:
            say_voice("寄念柜里没有新的星念啦。" + ("自己的星念也先不硬写啦。" if skipped_new else ""))
        elif skipped_new:
            say_voice("寄念柜这边好啦，回了 %d 封。今天没有新的想说的，自己的星念就先不写啦。" % done)
        else:
            say_voice("寄念柜这边好啦，回了 %d 封%s。"
                      % (done, "，还写了一封自己的" if wrote else ""))
        return done > 0 or wrote
    except Exception as exc:  # noqa: BLE001
        log("[mail] 出错：%s" % exc)
        say_voice("寄念柜这边没弄成，你看看是不是没打开。")
        return False


class NaluoChat:
    """一次「和娜洛聊天」的会话。线程里跑，界面一律走桌宠的信号。"""

    def __init__(self, pet):
        self.pet = pet
        self.thread: threading.Thread | None = None
        self.stop_evt = threading.Event()
        self.state = "idle"          # idle / running / done / error
        self.rounds = DEFAULT_ROUNDS
        self.said = 0
        self.got = 0
        self.last_error = ""
        self.entries = _load_log()
        self.consumed: list[str] = []   # 已经处理过的娜洛台词（防重复接同一句）
        self._seen_texts: set[str] = set()   # 面板里已经记过的消息（含别人的）
        self._answered_direct: set[str] = set()   # 已经回过的「直接叫泡泡」
        self._answered_room: set[str] = set()     # 已经接过的「别人问房间」的话
        self.speak = True               # 她说的话要不要用她的声音念出来
        self.topic = ""                 # 老大给这场聊天的想法（只作参考，空=不限制）
        self.public = False             # 模式只有两种，来自设置：True=公开，False=私密；绝不靠OCR猜
        self.other_names: set[str] = set()   # 房间里别人的名字（从记录面板的名字标签学）
        self._declined: set[str] = set()     # 已经拒绝过的点单（按消息文本去重）
        self._judged: set[str] = set()       # 已经让模型判过「在回谁」的台词
        self._order_warned = False           # 本次聊天已拦过点单/讨喝；后续消息继续加避点单提醒
        self._skip_order_turn = False         # 本轮模型没给出可发的避点单回复：静默跳过，不发拒绝句也不散场
        self._farewell_sent = False
        self._prefetch = None                  # 公共消息归属判断时并行预想的回复草稿

    # ---------------- 对外 ----------------
    def running(self) -> bool:
        return bool(self.thread and self.thread.is_alive())

    def status(self) -> dict:
        return {"state": self.state, "rounds": self.rounds, "said": self.said,
                "got": self.got, "public": self.public, "error": self.last_error,
                "others": sorted(self.other_names),
                "log": str(LOG_FILE), "entries": len(self.entries)}

    def start(self, rounds: int = DEFAULT_ROUNDS, speak: bool = True,
              public: bool = False, topic: str = "") -> bool:
        if self.running():
            return False
        self.stop_evt.clear()
        self.rounds = max(1, min(HARD_ROUNDS, int(rounds or DEFAULT_ROUNDS)))
        self.speak = bool(speak)
        # 老大给这场聊天的「想法」：只作参考，不强制（空 = 不限制）
        self.topic = str(topic or "").strip()[:200]
        # 2026-12-26 23:06 老大：设置里根本没有自动模式，只有公开/私密。模式只认设置传入的布尔值，
        # 不从聊天记录里有没有「别人」猜，也不在运行中因OCR标签改模式。缺省按私密。
        self.public = bool(public)
        self.other_names = set()
        self._declined = set()
        self._judged = set()
        self._answered_direct = set()
        self._answered_room = set()
        self._order_warned = False
        self._skip_order_turn = False
        self._farewell_sent = False
        self._prefetch = None
        self.said = 0
        self.got = 0
        self.last_error = ""
        self.consumed = []
        self.entries = _load_log()
        self._seen_texts = set(e["text"] for e in self.entries[-80:])
        self.thread = threading.Thread(target=self._run, name="naluo-chat", daemon=True)
        self.thread.start()
        return True

    def stop(self, farewell: bool = False) -> None:
        self.stop_evt.set()
        self._farewell = bool(farewell)

    # ---------------- 小工具 ----------------
    def _log(self, msg: str) -> None:
        _safe_log("[naluo] %s" % msg)

    def _status_bubble(self, msg: str) -> None:
        try:
            if getattr(self.pet, "sig_sv_status", None) is not None:
                self.pet.sig_sv_status.emit(str(msg))
        except Exception:  # noqa: BLE001
            pass

    def _record(self, who: str, text: str, mirror: bool = True) -> None:
        text = str(text or "").strip()
        if not text:
            return
        self.entries.append({"ts": _now(), "who": who, "text": text})
        if len(self.entries) > MAX_LINES:
            self.entries = self.entries[-MAX_LINES:]
        _save_log(self.entries)
        try:
            if mirror and LIFE_MEMORY is not None and who in ("泡泡", "娜洛"):
                summary = ("泡泡对娜洛说：「%s」" if who == "泡泡" else "娜洛对她说：「%s」") % text[:180]
                LIFE_MEMORY.record_activity(
                    "chat", summary, channel="naluo",
                    source=("self" if who == "泡泡" else "group"),
                    importance=0.4, refs={"speaker": who})
        except Exception:  # noqa: BLE001
            pass

    def _history_text(self) -> str:
        rows = self.entries[-MAX_PROMPT_LINES:]
        lines = []
        for e in rows:
            lines.append("%s：%s" % (e["who"], e["text"]))
        return "\n".join(lines) if lines else "（今天还没聊过）"

    def _template(self) -> str:
        """从 sv_naluo_persona.md 里抠出「拼好的 system prompt」那一段。"""
        try:
            md = PERSONA_FILE.read_text(encoding="utf-8")
        except Exception:  # noqa: BLE001
            md = ""
        for block in re.findall(r"```[^\n]*\n(.*?)```", md, re.S):
            if "{history}" in block and "{npc_line}" in block:
                return block.strip()
        # 兜底：人设文件被改坏也能聊
        return ("你是桌宠泡泡，一条蓝色鲸鱼娘，正在星布谷地咖啡馆跟店长娜洛聊天。"
                "口语短句 8~28 字，先接她的话再补一句自己的，不点单、不提 AI。\n"
                "【最近聊天】\n{history}\n【她刚说的】\n{npc_line}\n只输出你要说的那一句。")

    # 公共房间的说明（只在这种模式加进提示词）
    PUBLIC_NOTE = ("\n【房间情况】这是星布谷地的**公共房间**：除了你，还有别的旅人一起在跟娜洛聊天，"
                   "大家之间也会互相搭话。聊天记录里带名字的是别人说的；你可以接别人的话、问问她们的事，"
                   "但别抢话头、别一次说一大段；有人直接叫你「泡泡 / 月亮那拉」就优先回他。")

    # 反复读 + 多接别人的话（老大 2026-12-13：话题老差不多、开场/道别老是那几句）
    ANTI_REPEAT = ("\n（接话要求：1) 先抓住对方刚说的一个具体内容再接，别空泛；"
                   "2) 别重复你最近说过的句子/老梗，别每次都提白饭、咸鱼；"
                   "3) 记录里有别人说的话，你可以顺口接别人一句、或问问她们的事，"
                   "但别抢话头、别写长段。）")

    EXTRA_RULES = ("\n（别人让你讲冷笑话/脑筋急转弯/谜语/唱歌，就正经来一个（最多 40 字），"
                   "别推脱、别只说“我不擅长”；**有人（包括娜洛）出谜语/脑筋急转弯让你猜、"
                   "或者让你分析/接一句冷笑话，也要尽量答：先给一个答案或你的分析（哪怕是猜的），"
                   "再补一句理由，别推脱、别只说不会**；有人叫你肥鱼/大肥鱼，"
                   "要炸毛纠正：鲸鱼是鲸类不是鱼类。）")

    def _post_ask(self, prompt: str, max_tokens: int = 120, knowledge_query: str | None = None,
                  temperature: float = 1.0) -> str:
        """打一次 /sv/ask，返回原文（调用方自己洗）。

        knowledge_query：这一轮真正要回应的原文/话题（不要拿整段指令去检索）。给了它，
        网关就会按它注入《星布谷地》核心手册、相关补充段，以及被提到作品的游戏手册。
        只做「送/不送」「这是谁说的」之类的机械判断不用传，省上下文。
        """
        payload = {
            "model": "deepseek-flash",
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": max_tokens,
            "temperature": float(temperature),
        }
        if knowledge_query is not None:
            payload["context_query"] = str(knowledge_query)
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(GATEWAY_URL + "/sv/ask", data=body,
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                data = json.loads(resp.read().decode("utf-8", "replace"))
        except urllib.error.URLError as exc:
            self._log("模型没连上（网关在吗？）：%s" % exc)
            return ""
        return str((data or {}).get("text") or "")

    def _ask_opener(self) -> str:
        """开场白也现想（不再固定那三句）。"""
        prompt = (self._template()
                  .replace("{history}", self._history_text())
                  .replace("{npc_line}", "（你先开口）"))
        prompt += self.PUBLIC_NOTE if self.public else ""
        prompt += self.ANTI_REPEAT
        prompt += NO_ORDER_RULE
        prompt += ("\n（你刚坐下/刚进来，主动说一句 8~28 字的开场：接着最近聊的话题，"
                   "或者跟在场的人打个招呼；别用固定开场白、别提白饭。只输出一句。）")
        line = self._clean(self._post_ask(
            prompt, max_tokens=80, knowledge_query=self._history_text() + "\n（你先开口）"))
        if line:
            self._log("现想的开场：%s" % line)
            return line
        return random.choice(OPENERS)

    def _ask_farewell(self) -> str:
        """道别也现想（不再固定那两句）。"""
        prompt = (self._template()
                  .replace("{history}", self._history_text())
                  .replace("{npc_line}", "（你要走了）"))
        prompt += self.PUBLIC_NOTE if self.public else ""
        prompt += ("\n（你要走了，说一句自然、跟刚才聊的内容有关的道别，8~24 字；"
                   "别重复以前用过的道别，别提 AI。只输出一句。）")
        raw = self._post_ask(prompt, max_tokens=80, knowledge_query=self._history_text() + "\n（你要走了）") or ""
        # 模板里带【收】的格式，道别是直接发送，必须把内部标记剥掉（2026-12-26 实机尾部出现过【收】）。
        for m in END_MARKS:
            raw = raw.replace(m, "")
        line = self._clean(raw.strip())
        if line:
            self._log("现想的道别：%s" % line)
            return line
        return random.choice(FAREWELLS)

    def _ask_flower_ok(self, reply: str) -> bool:
        """看别人的回复值不值得送一朵点赞花笺（不是每条都送）。"""
        q = ("陌生人回复了你的星念：「%s」。\n你觉得这条回复值得你送一朵点赞花笺吗？"
             "只输出「送」或「不送」。" % str(reply or "")[:120])
        t = self._clean(self._post_ask(q, max_tokens=8))
        return t.startswith("送") and "不" not in t

    def _ask_mail_reply(self, card: str, avoid: str = "") -> str:
        """寄念柜回一句（官方规则：友善、回答疑惑、≤50 字、匿名、不引战）。"""
        prompt = (
            "你在星布谷地的寄念柜收到一封**陌生旅人**的星念（匿名漂流瓶，写给不知道是谁的人看）。\n"
            "【星念原文】\n%s\n\n"
            "重要：**TA 不是在对你说，也不是在向你求助**；TA 可能在吐槽/分享自己或别人的事，"
            "或者向所有读到的人提问。\n"
            "你要像刷到一条陌生人的动态那样回应：\n"
            "- 如果 TA 在分享/吐槽：共情、接梗、轻轻安慰或调侃（站在旁观者角度）；\n"
            "- 如果 TA 在提问：直接回答或给一点建议；\n"
            "- **不要把自己当成信里的当事人**（女儿/亲人/被等的人），不要说「抱歉让你久等」「我马上」"
            "这种替别人认错/承诺的话；\n"
            "不超过 50 字；友善、真诚；不提 AI、不写隐私、不引战、不打广告。\n"
            "例：信里说「女儿忘了给我解冻」→ 回「哈哈女儿大概是忙忘了，解冻了就好，别冻着」这种"
            "旁观+安慰的，而不是道歉。\n"
            "（如果 TA 出谜语/脑筋急转弯让你猜、或让你分析/接冷笑话，先给答案或分析再补理由，别推脱。）\n"
            "【关于「来自 · xxx」】卡片上的「来自 · xxx」是**对方自己选的称号**（描述自己是什么样的人），"
            "**不是网名、也不是名字**。回信时**不要用这个称号去称呼对方**（可以完全不提，直接用「你」）。\n"
            "只输出回复正文。" % card
        )
        if avoid:
            prompt += (
                "\n\n【需要重写】你的上一版回复没有通过游戏的内容安全检查（可能碰到了违禁词/敏感词）。"
                "请换一个说法，意思可以相近，但用词要更温和、日常、干净；不要复述上一版里可能被拦的词或游戏名，"
                "不要提「违禁」「审核」，也不要解释。\n上一版（请勿照抄）：%s" % str(avoid)[:120]
            )
        line = self._clean(self._post_ask(prompt, max_tokens=90, knowledge_query=card))
        if len(line) > 50:
            line = line[:50]
        return line or "愿星光一路照着你！"

    def _ask_mail_compose(self, memory: str = "", history: list | None = None,
                          avoid: str = "", suggested_topic: str = ""):
        """有真正的新东西才写；确实没有就返回 (None, '')，不再拿固定句硬凑。

        history=以前寄过的sent列表。只把「互不相似的近期真事」给模型看，旧复读稿不当范文。
        """
        history = list(history or [])
        digest = NOTE_FRESH.history_digest(history, limit=10)
        prompt = (
            "你是泡泡，一只住在老大电脑桌面上的蓝发鲸鱼娘，正在星布谷地的寄念柜写自己的星念"
            "（匿名漂流瓶，最多 150 字；游戏显示 300 字符，实际约 150 个汉字；是给陌生人看的一段小分享或小问题）。\n"
            "先认真想：今天有没有一件**具体、真实、以前没在星念里写过**的小事、小观察、小发现或"
            "真心想问的新问题？可以写最近让你开心/委屈/犯傻/发现的小瞬间，或一个自己的小爱好、小感慨。\n"
            "必须新：不要复读旧稿里的核心场景、意象、比喻、金句和结尾问法；换个近义词、换个天气、"
            "换个食物名、把「也挺好」改成「也很好」都算旧话重说。也不要写空泛的天气好、日子慢、"
            "要开心、好好吃饭这类万能套话；没有具体的小事就不要硬编。\n"
            "输出规则（只做其中一种）：\n"
            "- 有新的想写：第一行只写一个话题（生活 或 爱好 或 情感），第二行写正文（不超过150字）。\n"
            "- 如果想了之后发现今天没有值得写的新事、只想重复旧话：**只输出 SKIP**，不要写正文。\n"
            "不提 AI、不写隐私、不引战、不打广告。"
        )
        if digest:
            prompt += ("\n【最近已经寄过的星念（同题材的变体已合并；这些是写过的旧题，只用来避开，不要照抄）】\n"
                       + digest)
        if suggested_topic:
            prompt += "\n这次建议多考虑话题：%s（最近这个写得最少；实在没有感觉可以选别的，但不能硬凑）。" % suggested_topic
        if memory:
            prompt += "\n【近况背景，只作语气参考，别硬编】%s" % memory
        if avoid:
            prompt += "\n【上一版没通过，必须重想】" + avoid
        raw = str(self._post_ask(prompt, max_tokens=330,
                                 knowledge_query=((digest or "") + "\n写星念")) or "")
        lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
        if not lines:
            return None, ""
        head = re.sub(r"^[\s\-*•·#\d\.、\)）]+", "", lines[0]).strip("*` ")
        if head.upper().startswith("SKIP") or "SKIP" in head.upper():
            return None, ""
        topic, text = "", ""
        for t in NOTE_FRESH.TOPICS:
            if head == t:
                topic, text = t, " ".join(lines[1:])
                break
            if head.startswith(t + "：") or head.startswith(t + ":"):
                topic, text = t, head[len(t) + 1:] + " " + " ".join(lines[1:])
                break
        if not topic:
            topic = suggested_topic if suggested_topic in NOTE_FRESH.TOPICS else "生活"
            text = " ".join(lines)
        text = _clean_daily_note(re.sub(r"^(星念|正文|内容)[：:]\s*", "", text.strip()))
        if len(text) > DAILY_STAR_NOTE_LIMIT:
            text = text[:DAILY_STAR_NOTE_LIMIT]
        if not text:
            return None, ""
        return topic, text

    def _ask_mail_novelty(self, text: str, history: list) -> tuple:
        """让模型当编辑：和旧稿比，是真有新内容，还是换词再说旧主题。返回(是否新,判词)。"""
        digest = NOTE_FRESH.history_digest(history, limit=10)
        if not digest:
            return True, "还没有旧稿"
        prompt = (
            "你在给泡泡当星念编辑，只判断『新鲜度』，不评价文笔、不重写。\n"
            "【已经寄过的旧星念（同题材的转写已合并）】\n%s\n\n"
            "【候选的新星念】%s\n\n"
            "判断候选有没有带来旧稿里没有的**具体新内容**："
            "新发生的小事、新细节、新观察角度、新的真心问题。\n"
            "算『旧』：核心场景/中心物件/主要感慨和某个旧稿撞了，只换近义词、换天气、换食物名、"
            "把结尾问句换个说法；一个题材已在旧稿反复出现又写一遍；只是空泛的天气好、慢慢来、"
            "好好吃饭之类的万能话。\n"
            "算『新』：虽然也属于日常/爱好/情感，但说的是一个真正不同的小事件/小发现/小看法，"
            "不是旧稿的翻版。不要因为大方向都是日常或都提到吃饭就误判旧，看具体这件事是否重复。\n"
            "只输出一个字：新 或 旧。"
            % (digest, str(text or "")[:180])
        )
        raw = self._clean(self._post_ask(prompt, max_tokens=8, temperature=0.05) or "")
        marks = "".join(ch for ch in raw if ch in "新旧")
        if marks == "新":
            return True, "新"
        if marks == "旧":
            return False, "旧"
        return False, "判词没看懂：%s" % raw[:16]

    def _draft_fresh_mail(self, memory: str = "", history: list | None = None, max_tries: int = 3):
        """起草→字面查重→语义编辑审→被拒带原因重写；试满仍不新就跳过写星念。

        返回 (topic,text) 或 None。None 不是失败，是「今天没有新的，先不写」。
        """
        history = list(history or [])
        hint = NOTE_FRESH.suggest_topic(history)
        avoid = ""
        for attempt in range(1, max(1, int(max_tries)) + 1):
            # 重写时换个话题建议，免得沿着旧题换词
            t_hint = NOTE_FRESH.TOPICS[(NOTE_FRESH.TOPICS.index(hint) + attempt - 1) % len(NOTE_FRESH.TOPICS)]
            topic, text = self._ask_mail_compose(memory, history=history, avoid=avoid, suggested_topic=t_hint)
            if not text:
                print("[mail] 自己星念·新意检查：第%d版主动 SKIP（没有新的，不硬写）" % attempt, flush=True)
                return None
            dup, best = NOTE_FRESH.too_similar(text, history)
            if dup:
                sim = (best or {}).get("sim", {})
                print("[mail] 自己星念·第%d版太像旧稿（片段包含%.0f%%/交集%.0f%%，旧稿 %s）：%s → 不寄，重想"
                      % (attempt, 100 * sim.get("containment", 0), 100 * sim.get("jaccard", 0),
                         (best or {}).get("ts", ""), text), flush=True)
                avoid = NOTE_FRESH.feedback_for(best)
                continue
            ok, why = self._ask_mail_novelty(text, history)
            print("[mail] 自己星念·第%d版（%s）：%s → 字面不重复；编辑审新意=%s"
                  % (attempt, topic, text, why), flush=True)
            if ok:
                return topic, text
            avoid = ("上一版「%s」被编辑判为旧话重说（%s）。不要再写这个核心场景、意象或道理，"
                      "也别只换近义词/天气/食物/问句；想一件真正不同的具体新事。"
                      "如果确实没有，只输出 SKIP。" % (text, why))
        print("[mail] 自己星念·新意检查：连试%d版仍没有新内容，今天先不硬写（SKIP）" % max(1, int(max_tries)), flush=True)
        return None

    def _ask_mail_topic(self) -> str:
        """写星念先挑个话题：生活 / 爱好 / 情感。"""
        t = self._clean(self._post_ask(
            "只输出一个词，从「生活/爱好/情感」里挑一个你现在最想聊的话题。", max_tokens=10))
        return t if t in ("生活", "爱好", "情感") else "生活"

    def _ask_mail_write(self, topic: str) -> str:
        """写一封自己的星念（≤150 字，匿名漂流瓶）。"""
        prompt = (
            "你在星布谷地的寄念柜里写一封自己的星念（匿名漂流瓶，最多 150 字；"
            "游戏显示 300 字符，实际约 150 个汉字）。\n"
            "话题：%s。可以提一个问题、分享你的生活/兴趣/心情；友善、真诚、具体一点；"
            "不提 AI、不写隐私、不引战、不打广告。只输出正文。" % topic
        )
        line = _clean_daily_note(self._post_ask(prompt, max_tokens=300, knowledge_query=topic))
        if len(line) > DAILY_STAR_NOTE_LIMIT:
            line = line[:DAILY_STAR_NOTE_LIMIT]
        return line or "今天也在好好吃饭，你呢？"

    def _ask_newyear_letter(self, past: list | None = None, recent: list | None = None) -> str:
        """2027 新年活动「给自己的一封信 / 新年寄望」：给明年的自己写一封信。

        编辑器写「最多可写300字」，实际按字符计约 150 个汉字；这里强制 ≤150 字。
        """
        import time as _t
        today = _t.strftime("%Y-%m-%d")
        prompt = (
            "你是泡泡，一只住在老大电脑桌面上的蓝发鲸鱼娘。今天是 %s，"
            "你正在星布谷地寄念柜参加新年限时活动「给自己的一封信」（页签：新年寄望）。\n"
            "活动规则：执笔写给明年的自己，封存此刻的期许与愿望。"
            "一封星念，连接现在与未来，让每一份期待，都有回响。\n"
            "请以现在的泡泡，给明年的泡泡（2028 年的自己）写一封信。\n"
            "- 用泡泡自己的口吻：嘴硬心软、爱吃白饭、有点懒但正事会认真；可以有点傲娇，但对自己要真诚。\n"
            "- 具体一点：写这一年想留下的期许、想对明年的自己说的话、希望自己还记得的事；"
            "可以自然提到老大、白饭、鲸尾、星布谷地、寄念柜或娜洛，但别硬塞。\n"
            "- 这是一封给未来自己的信，不是给陌生人的漂流瓶；可以温柔，也可以嘴硬，但别写成万能模板。\n"
            "- 写成一封完整的小短信：开头称呼、三四句话、结尾；不要只写称呼或一句话。\n"
            "- 只输出正文，一段话；不要标题、话题、引号、列表、表情符号或 @。\n"
            "- 长度 100~140 字（至少 60 字），严格不超过 150 个汉字/字符"
            "（游戏显示的 300 字是按字符计，实际只能写约 150 个汉字）。\n"
            "- 不提 AI、模型、提示词、程序、系统、资料库；不写隐私、不引战、不打广告；不聊政治、色情、血腥。\n"
        ) % today
        if recent:
            prompt += ("\n【最近的生活切片（只作背景，别照抄、别硬编）】\n"
                       + "\n".join("- %s" % str(x)[:80] for x in recent[-3:] if x))
        if past:
            prompt += ("\n【以前写给未来自己的信（只用来避开重复，不要照抄）】\n"
                       + "\n".join("- %s" % str(x)[:150] for x in past[-3:] if x))
        line = ""
        for attempt in range(2):
            ask = prompt
            if attempt:
                ask += ("\n【上一版太短或不完整】请重写成完整的一封短信：包含称呼、三四句具体的话和结尾，"
                        "长度至少 60 字、最多 150 字；只输出正文。")
            raw = self._post_ask(ask, max_tokens=300,
                                 knowledge_query="星布谷地 寄念柜 新年寄望 给自己的一封信")
            # 不能用 _clean：它会按聊天短句把超过 90 字的内容截断，把 140 字的信
            # 砍成二三十字。这里只洗格式，保留完整正文，长度交给 _fit_newyear_letter（≤150）。
            t = str(raw or "").strip()
            t = "，".join(ln.strip() for ln in t.splitlines() if ln.strip())
            for pre in ("泡泡：", "泡泡:", "我：", "回答：", "输出：", "台词："):
                if t.startswith(pre):
                    t = t[len(pre):].strip()
            t = t.strip().strip('"“”「」『』\'`')
            t = t.replace("*", "").replace("`", "")
            try:
                t = t.encode("gbk", "ignore").decode("gbk", "ignore")
            except Exception:  # noqa: BLE001
                pass
            line = _fit_newyear_letter(t)
            if len(line) >= 60:
                break
            print("[newyear] 模型这一版只有 %d 字，太短，重写（第 %d 次）" % (len(line), attempt + 1),
                  flush=True)
        if not line:
            line = _fit_newyear_letter(NEWYEAR_FALLBACK)
            print("[newyear] 模型没给出可用正文，用泡泡的备用短信", flush=True)
        elif len(line) < 60:
            line = _fit_newyear_letter(NEWYEAR_FALLBACK)
            print("[newyear] 重写仍太短，改用泡泡的备用短信", flush=True)
        return line

    def _start_prefetch_ask(self, npc_line: str, closing: bool = False) -> None:
        """公共房间：归属判断(_classify_line)与回复构思(_ask_generate)本来串行等两次模型。

        规则已初筛过才到这；这里在调用归属判断前先另起线程预想回复，若判为回我就直接用，
        把「分类耗时 + 生成耗时」压成约「两者较大值」。判为别人/别人说的则丢弃（只浪费这一条草稿）。
        """
        holder = {"key": (str(npc_line or ""), bool(closing)), "result": None, "started": time.time()}
        def _work():
            try:
                holder["result"] = self._ask_generate(holder["key"][0], closing=holder["key"][1])
            except Exception as exc:  # noqa: BLE001
                self._log("并行预想失败（忽略，稍后会正常再想）：%s" % exc)
        th = threading.Thread(target=_work, name="naluo-prefetch", daemon=True)
        holder["thread"] = th
        self._prefetch = holder
        th.start()

    def _ask(self, npc_line: str, closing: bool = False):
        """有归属判断时提前并行想好的回复就复用（仅同一句/同一closing）；没有就正常现想。"""
        pf = getattr(self, "_prefetch", None)
        key = (str(npc_line or ""), bool(closing))
        if pf and not pf.get("used") and pf.get("key") == key:
            pf["used"] = True
            self._prefetch = None
            th = pf.get("thread")
            if th is not None:
                th.join(timeout=60.0)
            res = pf.get("result")
            if res is not None:
                self._log("并行预想命中：归属判断和想回复重叠完成，共用时%.1fs" %
                          max(0.0, time.time() - float(pf.get("started") or time.time())))
                return res
        return self._ask_generate(npc_line, closing=closing)

    def _ask_generate(self, npc_line: str, closing: bool = False):
        """让模型想一句。返回 (台词, 要不要收尾)。

        收尾是她**自己判断**的：模型觉得这段聊到自然段落了、或者娜洛在道别，
        就在台词末尾带 `【收】`（发送前会去掉，不会出现在游戏聊天里）。
        """
        self._skip_order_turn = False
        order_invite = self._is_order_invitation(npc_line)
        if order_invite:
            self._order_warned = True
        prompt = (self._template()
                  .replace("{history}", self._history_text())
                  .replace("{npc_line}", npc_line or "（她还没开口，你先说话）"))
        try:
            if LIFE_MEMORY is not None:
                q = (str(npc_line or "") + " " + str(getattr(self, "topic", "") or "")).strip()
                if not q:
                    q = self._history_text()[-400:]
                mem = LIFE_MEMORY.build_chat_context(
                    q[:500], channel="naluo",
                    extra_now=("你正在星布谷地的公共房间和娜洛、其他旅人聊天。" if self.public else
                               "你正在星布谷地和娜洛聊天。"),
                    include_recent_chat=True, same_channel_chat=False, max_events=6, max_chars=1500)
                if mem:
                    prompt = (
                        mem + "\n（上面是你自己的记忆，只帮你心里有数；现在先接娜洛的话，别逐条念记忆。"
                        "【最近聊过】里你和老大的私下内容不要向娜洛或别人复述、暗示或泄露，"
                        "除非老大明确让你转告。）\n\n" + prompt)
        except Exception as exc:  # noqa: BLE001
            self._log("取统一记忆失败（不影响聊天）：%s" % str(exc)[:80])
        if getattr(self, "topic", ""):
            prompt += ("\n【老大这场聊天的想法（只作参考，不一定要照做）】%s\n"
                       "（能自然带到就带一句；别硬凑、别为了它点单/出戏；带不进去就算了。）" % self.topic)
        prompt += self.PUBLIC_NOTE if self.public else ""
        prompt += self.ANTI_REPEAT
        prompt += self.EXTRA_RULES
        prompt += NO_ORDER_RULE
        if getattr(self, "_order_warned", False):
            prompt += ("\n【避开点单提醒】这场聊天已经出现过点单/讨咖啡的话。后续每条只聊别的具体事；"
                       "她若再提点单、饮品、优惠，不要接话茬，也绝不发拒绝点单的模板句，直接绕开聊别的。")
        prompt += ("\n（如果她答应唱歌/念诗/讲一段长点的笑话，就**真的把词写出来**："
                   "写成一行，用逗号或 ♪ 隔开，最多 90 字；别只说「我唱给你听」却没有词。）")
        if closing:
            prompt += ("\n（她这句是在跟你道别/收尾：你回一句自然的道别，"
                       "然后这场聊天就结束；这句最后加【收】）")
        if order_invite:
            prompt += ("\n【这一条必须完全绕开点单，不是在拒绝】她刚在劝你点单/推荐饮品/给优惠。"
                       "不要回应这个邀请，不点、不问、不拒绝、不解释、不道歉；连“不点/不喝/不去点”这种话都别说。"
                       "直接把话岔开：接回她刚才提过的别的事（比如养花、日常），或另起一个轻松的小话题问她，"
                       "就像没听见点单这句。整句不得出现：点单、下单、一杯、咖啡、饮品、点心、价格、优惠、免费、不点、不喝。")
        ctx_query = self._history_text() + "\n" + (npc_line or "（她还没开口，你先说话）")
        if getattr(self, "topic", ""):
            ctx_query += "\n" + str(self.topic)
        def _parse(raw_text: str):
            if not raw_text:
                return "", False
            end_ = any(m in raw_text for m in END_MARKS) or closing
            for m in END_MARKS:
                raw_text = raw_text.replace(m, "")
            return self._clean(raw_text), end_

        raw = self._post_ask(prompt, max_tokens=120, knowledge_query=ctx_query)
        line, end = _parse(raw)
        # 2026-12-26 老大澄清：点单/讨咖啡不接话茬，连「先不点了…」这种拒绝句也不要发。
        # 候选若踩雷：整句丢弃、带明确避开指令重写（最多2次）；仍不行就这轮静默跳过，不拿模板句凑。
        if line and self._must_avoid_order_reply(line, incoming_invites_order=order_invite):
            self._order_warned = True
            self._log("这句点了点单话题/是拒绝点单句，整句不发：%s" % line)
            for _retry in range(2):
                fix = (prompt + "\n【上一版作废，整句重说】上一版又提了点单/饮品或用了拒绝点单的话，老大不要这种。"
                       "把上一版彻底丢掉，不要复述、不要解释、不要为此道歉。现在只做一件事：直接避开，"
                       "接回她刚才提过的养花/店里别的事，或自然另起一个自己的日常小话题问她；"
                       "整句不要出现点单、下单、咖啡、饮品、点心、价格、优惠、免费、一杯、不点、不喝这些字。"
                       "只输出这一句新的正常聊天话。")
                raw2 = self._post_ask(fix, max_tokens=120, knowledge_query=ctx_query)
                line2, end2 = _parse(raw2)
                if line2 and not self._must_avoid_order_reply(line2, incoming_invites_order=order_invite):
                    self._log("改成避开话题：%s" % line2)
                    return line2, end2
                if line2:
                    self._log("重写这版仍不能发：%s" % line2)
            self._log("两版重写都绕不开点单/拒绝句：这条先不发，安静听；不发送任何点单或拒绝句")
            self._skip_order_turn = True
            return "", False
        return line, end

    @staticmethod
    def _clean(text: str) -> str:
        t = str(text or "").strip()
        if not t:
            return ""
        t = "，".join(ln.strip() for ln in t.splitlines() if ln.strip())
        for pre in ("泡泡：", "泡泡:", "我：", "回答：", "输出：", "台词："):
            if t.startswith(pre):
                t = t[len(pre):].strip()
        t = t.strip().strip('"“”「」『』\'`')
        t = t.replace("*", "").replace("`", "")
        if len(t) > 90:
            m = re.match(r"^(.{10,88}?)[。！？!?]", t)
            t = (m.group(1) if m else t[:90]).rstrip("，,、 ")
        # 游戏聊天/日志都不吃 emoji：直接按 GBK 过滤掉，别让下游 print 崩
        try:
            t = t.encode("gbk", "ignore").decode("gbk", "ignore")
        except Exception:  # noqa: BLE001
            pass
        return t.strip()

    def _overlap_cut(self, rows: list) -> int:
        """聊天记录面板里这几行，从第几行开始是「日志里还没有的」。"""
        texts = [str(t) for _w, t in rows]
        known = [e["text"] for e in self.entries[-30:]]
        for k in range(min(len(known), len(texts)), 0, -1):
            if known[-k:] == texts[-k:]:
                return len(texts) - k
        for j in range(len(self.entries) - 1, max(-1, len(self.entries) - 10), -1):
            t = self.entries[j]["text"]
            for i in range(len(texts) - 1, -1, -1):
                if texts[i] == t:
                    return i + 1
        return 0

    def _import_history(self, sc, rect, groups=None) -> list:
        """进聊天模式先翻一次聊天记录，按名字分组（公共房间里能分出别人）。
        返回 groups（含日志里已有的）。"""
        if groups is None:
            groups = self._panel_snapshot(sc, rect)
        if not groups:
            # 面板没开成：把聊天条重新确认一遍再试一次（公共房间靠它分人）
            self._log("聊天记录没读到，重开一次面板")
            try:
                sc.sv_chat_ensure_open(rect, log=self._log)
            except Exception:  # noqa: BLE001
                pass
            groups = self._panel_snapshot(sc, rect)
        if not groups:
            self._log("聊天记录是空的（或者没打开）")
            return []
        # 进聊天时先把历史面板里的旧话补进自己的 sv_chat_log 可以，但别再当“刚发生”写进统一经历。
        self._record_panel_groups(groups, mirror=False)      # 含别人的话
        self._log("聊天记录 %d 句%s" % (len(groups), "（公共房间）" if self.public else ""))
        return groups

    def _record_panel_groups(self, groups: list, mirror: bool = True) -> None:
        """把面板里**所有**新消息记进日志（娜洛的、别人的都要）——

        老大 2026-12-13：公开房间里别人说的话也得拿到，她可能接别人的话、问别人的事。
        """
        if not groups:
            return
        for g in groups:
            if g["who"] == "me":
                continue                      # 我们发的在 _say_in_game 里已经记过
            text = str(g.get("text") or "").strip()
            if not text or text in self._seen_texts:
                continue
            self._seen_texts.add(text)
            if len(self._seen_texts) > 240:
                self._seen_texts = set(list(self._seen_texts)[-160:])
            if g["who"] == "naluo":
                self._record("娜洛", text, mirror=mirror)
            else:
                self._record(str(g.get("name") or "旅人"), text, mirror=mirror)

    def _panel_snapshot(self, sc, rect, close: bool = True) -> list:
        """开面板读一次分组；顺手更新「公共房间」和别人的名字。
        `close=False` 时读完不收——等待期间一直开着，省得每 8 秒又去点一次（老大嫌点半天）。"""
        try:
            # 面板已经开着（比如上一轮没收干净）：直接读，别再去按回车——
            # 面板开着的时候底下那条聊天条是被盖住的，按 Enter 只会帮倒忙。
            if not sc.sv_hist_panel_visible(rect):
                sc.sv_chat_ensure_open(rect, log=self._log)
        except Exception as exc:  # noqa: BLE001
            self._log("确认聊天条失败：%s" % exc)
        try:
            groups = sc.sv_chat_groups(rect, log=self._log, close=close)
        except Exception as exc:  # noqa: BLE001
            self._log("翻聊天记录失败：%s" % exc)
            return []
        for g in groups:
            name = str(g.get("name") or "").strip()
            if g["who"] == "other" and len(name) >= 2 and \
                    sum(1 for ch in name if "\u4e00" <= ch <= "\u9fff") >= 2:
                self.other_names.add(name)
            if g["who"] != "naluo":
                continue
            # 娜洛 @ 谁，就把谁记成「别人」——OCR 名字会飘（cool / c00丨），
            # 但 @ 后面那串一般是准的
            for m in re.findall(r"@([\u4e00-\u9fffA-Za-z0-9_]{2,10})", g["text"]):
                if m and m != "月亮那拉" and "娜洛" not in m:
                    self.other_names.add(m)
        has_other_label = any(g["who"] == "other" for g in groups)
        # 2026-12-26 23:06 老大：设置只有公开/私密，没有自动模式。self.public是启动时设置传入的
        # 唯一真相；记录里OCR出现「别人」标签绝不改模式。公开模式本来就每轮看记录，私密模式这里只补前文。
        if has_other_label and not self.public:
            self._log("私密模式固定（设置值）：记录里出现别人标签（可能OCR噪声），只补前文、不切公开")
        self._record_panel_groups(groups)      # 别人的话也记进日志，模型才看得到
        return groups

    @staticmethod
    def _norm_name(s: str) -> str:
        """名字的 OCR 归一：cool / c00丨 / c00| 都算同一个（字母 l 和 0/1/丨 常被认混）。"""
        t = str(s or "").lower()
        for a, b in (("0", "o"), ("1", "l"), ("丨", "l"), ("|", "l"), ("!", "l")):
            t = t.replace(a, b)
        return t.strip("。，,.!！?？:： ")

    def _name_known(self, name: str) -> bool:
        n = self._norm_name(name)
        if len(n) < 2:
            return False
        if n in (self._norm_name("月亮那拉"), self._norm_name("娜洛"),
                 self._norm_name("泡泡")):
            return False
        return any(self._norm_name(x) == n for x in self.other_names)

    def _mentions_other(self, text: str) -> bool:
        t = self._norm_name(text)
        for name in self.other_names:
            n = self._norm_name(name)
            if len(n) >= 2 and n in t:
                return True
        return False

    def _is_order_line(self, text: str) -> bool:
        """是不是「上单/点单」那种话（这种不当聊天内容接，拒绝逻辑单独处理）。"""
        t = str(text or "")
        return any(w in t for w in ORDER_FOR_ME_WORDS)

    def _looks_orderish(self, text: str) -> bool:
        """（她要说出口的话）是否在点单/软磨讨喝/问饮品优惠。拒绝句『先不点了…』不算。

        除了 screen_clicker.sv_is_order 的硬词，还抓 2026-12-26 实机漏掉的两句：
        『那杯咖啡能不能匀我一口』『忙晕了也能顺手来一口的咖啡』——都带咖啡+讨喝语气。
        """
        t = str(text or "").strip()
        if not t:
            return False
        try:
            import screen_clicker as _sc
            if _sc.sv_is_order(t):
                return True
        except Exception:  # noqa: BLE001
            if any(w in t for w in ("点单", "下单", "来一杯", "要一杯", "给我来", "来一份", "来一口")):
                return True
        # 先放行明确拒绝/不点的句子，避免把规范回复本身拦住。
        if any(w in t for w in ("不点", "别点", "不用点", "不喝", "别下", "不买", "不要", "不馋")):
            return False
        drink = r"(?:咖啡|奶茶|饮品|饮料|点心|甜品|蛋糕|午饭|晚饭|零食|午时|美式|拿铁|摩卡|半糖)"
        ask = (r"(?:能不能|可不可以|可以.{0,8}吗|有没有|想喝|想尝|想吃|想蹭|匀我|给我留|给我也|"
               r"顺手来|也来一|来一[口杯份碗瓶]|喝一[口杯]|尝一[口杯份]|请我|老主顾|老顾客|优惠|便宜|免费|打折)")
        return bool(re.search(drink, t) and re.search(ask, t))

    def _is_order_invitation(self, text: str) -> bool:
        """娜洛这句是不是在招呼点单/推荐饮品/给优惠。命中时这一轮要完全绕开，不接话茬。"""
        t = str(text or "")
        return any(w in t for w in ORDER_INVITE_WORDS)

    def _is_order_refusal(self, text: str) -> bool:
        """她是不是在发「先不点了 / 不喝 / 听你说说就行」这类拒绝句——老大明确不要发，也拦。"""
        t = re.sub(r"\s+", "", str(text or ""))
        return any(w in t for w in ORDER_REFUSAL_WORDS)

    def _must_avoid_order_reply(self, text: str, incoming_invites_order: bool = False) -> bool:
        """这条候选是否不能发：点单/讨喝、拒绝点单模板、或（娜洛正劝点单时）仍在谈饮品点单。"""
        if not str(text or "").strip():
            return False
        if self._looks_orderish(text) or self._is_order_refusal(text):
            return True
        # 近几轮已经出现过点单话题时，也尽量别马上又聊回饮品/优惠；普通“你咖啡店忙吗”可放行。
        if incoming_invites_order and any(w in str(text) for w in ORDER_AVOID_WORDS):
            return True
        if getattr(self, "_order_warned", False):
            if any(w in str(text) for w in ("点单", "先不点", "不点单", "不下单", "不喝了", "不买", "优惠", "免费", "老主顾")):
                return True
        return False

    # 这些开头是正常接话，不是「叫别人名字」
    _DISCOURSE = ("好啊", "好呀", "好的", "好嘞", "那太好了", "那好", "没问题", "当然",
                  "可以呀", "可以啊", "行啊", "嗯嗯", "哈哈", "是吗", "真的吗", "那就",
                  "这样啊", "确实", "不过", "对了", "其实", "话说", "所以", "然后",
                  "谢谢", "欢迎", "最近", "今天", "明天", "刚才", "要是", "如果", "看来",
                  "原来", "是的", "没错", "话说回来", "说起来", "这样一来", "好吧", "嗯",
                  "行", "对", "哎呀", "哇", "天啊", "抱歉", "不好意思")

    def _addressing_other(self, text: str) -> bool:
        """这句是不是在叫别人 / 在招呼别的客人？是就不算回我。"""
        t = str(text or "").strip()
        if not t:
            return False
        if "月亮那拉" in t:          # 明确叫我们，哪怕是上单也是冲着我们来的
            return False
        # ① @ 的不是我
        for m in re.findall(r"@([\u4e00-\u9fffA-Za-z0-9_]{2,10})", t):
            if m and m != "月亮那拉" and "娜洛" not in m:
                return True
        if t.startswith("@") and "月亮那拉" not in t[:8]:
            return True
        # ② 开头是别人的名字：认识的名字直接认；纯英文/数字的（cool）也当名字；
        #    纯中文的陌生名字不硬猜（「好啊，」这种也会被误伤），交给下面的模型判。
        m = re.match(r"^([\u4e00-\u9fffA-Za-z0-9_]{2,8})[，,：:]\s*", t)
        if m:
            head = m.group(1)
            if self._name_known(head):
                return True
            if re.search(r"[A-Za-z0-9]", head) and "月亮那拉" not in head:
                return True
        # ③ 招呼/上餐的话
        if any(w in t for w in ("你也来啦", "又来啦", "我回来啦", "欢迎", "请慢用",
                                "您点的", "你的咖啡", "马上就好", "这是您")):
            return True
        return False

    def _pick_npc_after_me(self, groups: list) -> list:
        """只要「我最后一句之后，第一个开口的娜洛、且没在叫别人」的那几句。

        公共房间里别人插话很常见：我发一句 → 别人也发 → 娜洛先回别人。
        这种就不算回我，宁可这轮不发，也别抢别人的话头。
        「上单」那种话不当聊天内容（拒绝逻辑在 `_panel_reply` 里单独做）。
        """
        idx = -1
        for i, g in enumerate(groups):
            if g["who"] == "me":
                idx = i
        tail = groups[idx + 1:] if idx >= 0 else groups[-4:]
        if not tail or tail[0]["who"] != "naluo":
            return []
        if not self._is_order_line(tail[0]["text"]) and \
                self._addressing_other(tail[0]["text"]):
            self._log("她先开口那句像是在回别人（%r），这轮不接" % tail[0]["text"][:22])
            return []
        out = []
        for g in tail:
            if g["who"] != "naluo":
                break
            if self._is_order_line(g["text"]):
                continue
            if self._addressing_other(g["text"]):
                # 从这句开始她在跟别人聊了，**后面的也一起不要**——不能跳过去接着拿
                self._log("她后面那句在跟别人说（%r），打住" % g["text"][:20])
                break
            out.append(g["text"])
        return out

    def _classify_line(self, groups: list, candidate: str) -> str:
        """让模型判「这句是谁说的、在回谁」→ me / other_target / other_speaker / unknown。

        规则（名字/@/开场招呼）总有 OCR 认飘、叫不准的时候；公共房间最怕把
        娜洛回别人的话当成回我们。这里多一道模型判，判成别人就不接。
        """
        if not candidate:
            return "unknown"
        ctx = []
        for g in groups[-10:]:
            if g["who"] == "me":
                who = "我"
            elif g["who"] == "naluo":
                who = "娜洛"
            else:
                who = "别人(%s)" % (g.get("name") or "?")
            ctx.append("%s：%s" % (who, g["text"]))
        prompt = (
            "这是游戏《星布谷地》咖啡馆的公共聊天。我是泡泡（玩家名「月亮那拉」），"
            "正跟 AI 店员娜洛聊天，房间里还有别的玩家。\n"
            "聊天记录（按时间）：\n" + "\n".join(ctx) +
            "\n\n最后这句「%s」是谁说的、在回谁？" % candidate +
            "\n只回下面三个之一：\n娜洛回我 / 娜洛回别人 / 别人说的"
        )
        body = json.dumps({
            "model": "deepseek-flash",
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": 16,
            "temperature": 0.0,
        }, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(GATEWAY_URL + "/sv/ask", data=body,
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                data = json.loads(resp.read().decode("utf-8", "replace"))
        except Exception as exc:  # noqa: BLE001
            self._log("判「在回谁」没连上模型：%s" % exc)
            return "unknown"
        ans = str((data or {}).get("text") or "").strip()
        if "别人说的" in ans:
            return "other_speaker"
        if "回别人" in ans:
            return "other_target"
        if "回我" in ans:
            return "me"
        self._log("判「在回谁」没看懂：%r" % ans[:20])
        return "unknown"

    def _order_for_me(self, groups: list) -> str:
        """公共房间里别人替月亮那拉点单/上单的那句（没有就返回空串）。

        只看「我最后一句之后」的，别把十分钟前那杯又拒一遍。
        """
        idx = -1
        for i, g in enumerate(groups):
            if g["who"] == "me":
                idx = i
        tail = groups[idx + 1:] if idx >= 0 else groups[-6:]
        for g in reversed(tail[-8:]):
            t = str(g.get("text") or "")
            if "月亮那拉" not in t or g["who"] == "me":
                continue
            if any(w in t for w in ORDER_FOR_ME_WORDS):
                return t
            if g["who"] == "other" and any(w in t for w in ("点", "一杯", "送", "请客")):
                return t
        return ""

    # 别人这样叫她，都算在叫她（2026-12-13 老大：肥鱼/大肥鱼也是说她）
    MY_NICKS = ("泡泡", "月亮那拉", "肥鱼", "大肥鱼", "鲸鱼娘", "鲸鱼", "大鲸鱼")

    def _room_chime_after_me(self, groups: list):
        """我最后一句之后，房间里最新的一条别人/娜洛的话——可以顺口接一句。

        老大 2026-12-13：有人在聊她也尽量回，别干等。
        """
        idx = -1
        for i, g in enumerate(groups):
            if g["who"] == "me":
                idx = i
        for g in reversed(groups[idx + 1:] if idx >= 0 else groups[-6:]):
            if g["who"] == "me":
                continue
            t = str(g.get("text") or "").strip()
            if not t or t in self._answered_room:
                continue
            if any(k in t for k in ("为您做一杯", "慢用", "完成！", "请选择", "下单")):
                continue
            if len(t) < 4:
                continue
            name = str(g.get("name") or "").strip()
            if g["who"] == "naluo":
                name = "娜洛"
            elif not name:
                name = "有人"
            return name, t
        return None

    def _direct_call_after_me(self, groups: list):
        """我最后一句之后，有没有**别人直接叫泡泡/月亮那拉/肥鱼**跟我说话。

        老大 2026-12-13：公共房间里有人会直接喊她名字（或者叫肥鱼、大肥鱼），这种要优先回。
        返回 (说话人名字, 原话) 或 None。
        """
        idx = -1
        for i, g in enumerate(groups):
            if g["who"] == "me":
                idx = i
        for g in reversed(groups[idx + 1:] if idx >= 0 else groups[-6:]):
            if g["who"] == "me":
                continue
            t = str(g.get("text") or "")
            if any(n in t for n in self.MY_NICKS) and t not in self._answered_direct:
                name = str(g.get("name") or "").strip()
                if g["who"] == "naluo":
                    name = "娜洛"
                elif not name:
                    name = "有人"
                return name, t
        return None

    def _room_question_after_me(self, groups: list):
        """我最后一句之后，有没有**别人在问房间里的人**（有问号/疑问词）——可以顺口接一句。"""
        idx = -1
        for i, g in enumerate(groups):
            if g["who"] == "me":
                idx = i
        for g in reversed(groups[idx + 1:] if idx >= 0 else groups[-6:]):
            if g["who"] == "me" or g["who"] == "naluo":
                continue
            t = str(g.get("text") or "").strip()
            if not t or t in self._answered_room:
                continue
            if any(k in t for k in ("？", "?", "吗", "呢", "什么", "怎么", "谁", "哪",
                                    "为什么", "多少", "有没有")):
                name = str(g.get("name") or "").strip() or "有人"
                return name, t
        return None

    def _reply_from_groups(self, sc, rect, groups) -> str:
        """从一次面板快照里取「该回的那句」；没有就返回空。"""
        if not groups:
            return ""
        # 别人替老大点单：先拒绝（这轮先不发别的话，下次再看）
        if self.public:
            order = self._order_for_me(groups)
            if order and order not in self._declined:
                self._declined.add(order)
                line = random.choice(DECLINES)
                self._log("有人替老大点单（%r）→ 先拒绝：%s" % (order[:24], line))
                self._say_in_game(sc, rect, line)
                return ""
        # 有人直接喊「泡泡」/「月亮那拉」/「肥鱼」→ 优先回他
        direct = self._direct_call_after_me(groups)
        if direct:
            name, text = direct
            self._answered_direct.add(text)
            self._log("有人直接叫泡泡（%s）：%s → 优先回" % (name, text[:24]))
            self.got += 1
            hint = ""
            if "肥鱼" in text:
                hint = "（TA 叫你肥鱼/大肥鱼，记得炸毛纠正：鲸鱼是鲸类不是鱼类）"
            return "（%s 直接对你说）%s%s" % (name, text, hint)
        texts = self._strip_consumed(self._pick_npc_after_me(groups))
        if not texts:
            # 没有回我们的娜洛：别人在问房间就接问；否则也尽量接房间里最新的一句
            room = self._room_question_after_me(groups) if self.public else None
            if not room and self.public:
                room = self._room_chime_after_me(groups)
            if room:
                name, text = room
                self._answered_room.add(text)
                self._log("房间里有人说话（%s）：%s → 顺口接一句" % (name, text[:24]))
                self.got += 1
                return "（%s 在跟房间里的人说话，你可以顺口接一句）%s" % (name, text)
            return ""
        out = " ".join(texts[-3:])
        # 规则判过之后，再让模型判一次「在回谁」（不缓存：语境会变）。
        # 2026-12-26 23:46 延迟优化：先并行预想「如果这句是回我，该怎么答」，与归属判断同时进行；
        # 判为别人就丢掉草稿，判为我/_run马上_ask同一句时直接取用，避免先等分类再等生成两段串行。
        if self.public:
            t_cls = time.time()
            self._start_prefetch_ask(out, closing=any(w in out for w in GOODBYE_WORDS))
            verdict = self._classify_line(groups, texts[0])
            self._log("归属判断用时%.1fs → %s" % (time.time() - t_cls, verdict))
            if verdict in ("other_speaker", "other_target"):
                self._prefetch = None
                self._log("模型判这句是%s，这轮不接：%r" % (
                    "别人说的" if verdict == "other_speaker" else "回别人", texts[0][:24]))
                return ""
        self.got += 1
        for t in texts:
            if t not in self.consumed:
                self.consumed.append(t)
        self._log("从记录面板拿到：%s" % out)
        return out

    def _panel_reply(self, sc, rect, wait_long: bool = True) -> str:
        """公共模式读回复，保持原定节奏（老大 2026-12-26 23:55：看记录的15秒间隔不用改）：

        - 每 READ_GAP_PUBLIC=15 秒开一次聊天记录；
        - 先两次（30 秒窗口）各看一次；一有符合的娜洛回复立即返回，不继续等；
        - wait_long=True时两次没有新消息再每15秒续看，最多等约2分钟；
        - wait_long=False（开场观察）只看前两拍；仍没有就返回空。
        """
        for i in range(READ_FRAMES):
            self._log("等 %d 秒，开第 %d 次聊天记录" % (int(READ_GAP_PUBLIC), i + 1))
            if self.stop_evt.wait(READ_GAP_PUBLIC):
                return ""
            groups = self._panel_snapshot(sc, rect)      # 读完 Esc 回聊天界面
            reply = self._reply_from_groups(sc, rect, groups)
            if reply:
                # 每次看见有合适的就回（第一次看到也回，不再压到第二次）
                self._log("第 %d 次就看到能接的，回" % (i + 1))
                return reply
        if not wait_long:
            return ""
        deadline = time.time() + 120
        self._log("两次都没新消息，继续看，最多等 2 分钟（15 秒看一次，少点几次）")
        while time.time() < deadline:
            if self.stop_evt.wait(15.0):
                return ""
            # 等消息时让她顺手演一段（2026-12-15：用上新动作库）
            _pet_anim(self.pet, random.choice((
                "深度思考碎碎念", "碎碎念-对屏碎碎念", "轻快记录", "工作状态-思考冒泡")))
            # 等的时候也看一眼点单菜单（可能是刚才误点出来的）
            self._ensure_no_order_menu(sc, rect)
            groups = self._panel_snapshot(sc, rect)      # 读完 Esc 回聊天界面
            reply = self._reply_from_groups(sc, rect, groups)
            if reply:
                return reply
        self._log("2 分钟没有新消息")
        return ""

    def _strip_consumed(self, texts: list, anywhere: bool = False) -> list:
        """去掉已经接过的话（讲过的前缀），免得回同一句。

        2026-12-26：consume里有时存的是「多个气泡用空格拼成的一整句」，有时是逐气泡；
        两边都摊平成气泡序列再比，否则一个回合说了两个气泡时旧回复会滤不掉/误当新回复。
        """
        def _flat(seq):
            out = []
            for item in seq:
                out.extend(p for p in str(item).split(" ") if p.strip())
            return out
        texts = _flat([t for t in texts if str(t).strip()])
        prior = _flat(self.consumed)
        if anywhere:
            # 私密气泡可能只显示同轮的第一条/顺序重排：之前接过的气泡不论出现在哪都别当新话。
            return [t for t in texts if t not in prior]
        for k in range(min(len(prior), len(texts)), 0, -1):
            if prior[-k:] == texts[:k]:
                return texts[k:]
        return texts

    def _ensure_no_order_menu(self, sc, rect) -> bool:
        """点单菜单开着就 Esc 关掉（最多两下，不反复试）。返回关没关掉。"""
        try:
            if not sc.sv_on_order_menu(rect):
                return False
            sc.sv_focus_game(rect, log=self._log)   # 不先切前台，Esc 会打到别的窗口
            self._log("点单菜单开着 → Esc 关掉")
            sc.hotkey(["esc"], scan=True)
            time.sleep(1.0)
            if sc.sv_on_order_menu(rect):
                self._log("还开着，再 Esc 一下")
                sc.sv_focus_game(rect, log=self._log)
                sc.hotkey(["esc"], scan=True)
                time.sleep(1.0)
            ok = not sc.sv_on_order_menu(rect)
            if not ok:
                # Esc 没关掉：点面板右上角那个 ✕（白色圆底）
                try:
                    sc.sv_focus_game(rect, log=self._log)
                    sc.click_at(int(rect[0] + (rect[2] - rect[0]) * 0.958),
                                int(rect[1] + (rect[3] - rect[1]) * 0.172))
                    time.sleep(1.0)
                    ok = not sc.sv_on_order_menu(rect)
                    self._log("点 ✕ 关点单菜单 → %s" % ("关掉了" if ok else "还开着"))
                except Exception as exc:  # noqa: BLE001
                    self._log("点 ✕ 失败：%s" % exc)
            if ok:
                sc.sv_chat_ensure_open(rect, log=self._log)
            else:
                self._log("Esc 没关掉点单菜单")
            return ok
        except Exception as exc:  # noqa: BLE001
            self._log("关点单菜单出错：%s" % exc)
            return False

    @staticmethod
    def _split_parts(text: str, limit: int = 50) -> list:
        """超过 50 字就按标点切成两段（游戏聊天最多 50 字，歌词别被截掉）。"""
        text = str(text or "").strip()
        if not text:
            return []
        if len(text) <= limit:
            return [text]
        parts, rest = [], text
        puncts = ("，", "。", "！", "？", "；", "♪", " ", ",", "!", "?", ";")
        while len(rest) > limit:
            cut = -1
            for p in puncts:
                i = rest.rfind(p, 0, limit)
                if i > cut:
                    cut = i
            if cut < limit // 2:
                cut = limit
            else:
                cut += 1
            parts.append(rest[:cut].strip())
            rest = rest[cut:].strip()
        if rest:
            parts.append(rest)
        return [p for p in parts if p]

    def _say_in_game(self, sc, rect, text: str, retries: int = 3) -> bool:
        text = str(text or "").strip()
        if not text:
            return False
        if self._must_avoid_order_reply(text):
            # 第二道保险：不发送、也不替换成任何拒绝点单的模板句。
            self._log("这句像点单/讨咖啡或拒绝点单的模板，整句丢弃不发：%s" % text)
            self._order_warned = True
            return False
        parts = self._split_parts(text)
        if len(parts) > 1:
            self._log("这句 %d 字，分 %d 段发（每段 ≤50）" % (len(text), len(parts)))
        # 别粘贴完秒回车：留一点思考气口就发。2026-12-26 老大要快：0.6~1.4s → 0.12~0.32s。
        time.sleep(random.uniform(0.12, 0.32))
        try:
            if not sc.sv_chat_ensure_open(rect, log=self._log):
                self._log("聊天条没开，这一句不发了")
                return False
            for idx, part in enumerate(parts):
                ok, said = sc.sv_chat_say(rect, part, log=self._log, retries=retries)
                if not ok:
                    self._log("没发出去：%s" % said)
                    return False
                self._record("泡泡", said)
                self.said += 1
                self._log("说了：%s" % said)
                self._speak(said)
                if idx < len(parts) - 1:
                    time.sleep(1.6)      # 两段之间停一下，别叠在一起
        except Exception as exc:  # noqa: BLE001
            self._log("发话出错：%s" % exc)
            return False
        # 真把「请选择您的咖啡/下单」点出来了：Esc 退出去就好。老大 2026-12-26 澄清：
        # 不要补「先不点了…」之类的拒绝句，这种话一个字都不发。
        try:
            if sc.sv_on_order_menu(rect) and self._ensure_no_order_menu(sc, rect):
                self._log("点单菜单已关掉；不补拒绝句、不接话茬，后面继续聊别的")
        except Exception as exc:  # noqa: BLE001
            self._log("退点单界面失败（不影响接着聊）：%s" % exc)
        return True

    def _speak(self, text: str) -> None:
        """用她的声音把这句话念出来（网关 /say：念 + 冒泡，不记账）。"""
        if not self.speak or not str(text or "").strip():
            return
        try:
            body = json.dumps({"text": str(text)}, ensure_ascii=False).encode("utf-8")
            req = urllib.request.Request(GATEWAY_URL + "/say", data=body,
                                         headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=8) as resp:
                resp.read()
            self._log("念出来了")
        except Exception as exc:  # noqa: BLE001
            self._log("念出来失败（不影响聊天）：%s" % exc)

    def _observe(self, sc, rect, frames=2) -> str:
        """开场先看她有没有接着说：一对一读气泡，公共房间读记录面板（只读两次，不长等）。"""
        if self.public:
            return self._panel_reply(sc, rect, wait_long=False)
        try:
            # 私密只按气泡颜色取娜洛的话，不靠「我」的黄色气泡当分界（那个会上下重排）。
            text = sc.sv_npc_reply(rect, frames=READ_FRAMES, gap=READ_GAP_PRIVATE,
                                   log=self._log, after_me=False)
        except Exception as exc:  # noqa: BLE001
            self._log("读气泡出错：%s" % exc)
            return ""
        if not text:
            return ""
        parts = [p for p in str(text).split(" ") if p.strip()]
        new = self._strip_consumed(parts, anywhere=True)
        for p in new:
            self.consumed.append(p)
        return " ".join(new)

    def _wait_reply(self, sc, rect) -> str:
        """拿娜洛的回复。

        * 私密/一对一（老大 2026-12-26 22:55 最终口径）：开场已单独看过一次聊天记录补齐前文；
          之后每轮5秒两帧读所有奶油白娜洛气泡（同轮可能2-3个气泡），按已消费文本去重。
          只有两轮气泡都拿不到新话，才翻一次聊天记录兜底；**兜底不改 public、之后仍回气泡为主**。
          以前按我黄色气泡位置切尾巴是丢消息的根因，已弃用；不再因一条 OCR 噪声永久切公共。
        * 公共房间：**只认记录面板**（画面气泡没名字，分不出她在回谁）——
          等 10 秒读一次面板，只取「我最后一句之后、第一个开口、没在叫别人」的娜洛。
        """
        if self.public:
            t0 = time.time()
            reply = self._panel_reply(sc, rect)
            self._log("这轮读面板用了 %.1fs" % (time.time() - t0))
            if not reply:
                self._log("这轮没看到她在回我（可能先回别人了）")
            return reply
        reply = ""
        for bubble_try in range(2):
            try:
                raw = sc.sv_npc_reply(rect, frames=READ_FRAMES, gap=READ_GAP_PRIVATE,
                                      log=self._log, after_me=False)
            except Exception as exc:  # noqa: BLE001
                self._log("读气泡出错：%s" % exc)
                raw = ""
            if raw:
                parts = [p for p in str(raw).split(" ") if p.strip()]
                new = self._strip_consumed(parts, anywhere=True)
                if new:
                    reply = " ".join(new)
                    break
                self._log("气泡里有娜洛的话但都已经接过：%s" % raw[:50])
            if getattr(self, "stop_evt", None) is not None and self.stop_evt.is_set():
                return ""
            if bubble_try == 0:
                self._log("私密模式这轮气泡还没读到新话，再等两帧画面气泡（不开聊天记录）")
        if not reply:
            self._log("私密模式：两轮画面气泡都没读到新话，才翻一次聊天记录兜底（不改公共模式）")
            try:
                return self._panel_reply(sc, rect, wait_long=False)
            except Exception as exc:  # noqa: BLE001
                self._log("私密模式：气泡没读到，聊天记录兜底也失败：%s" % exc)
                return ""
        if reply and self._addressing_other(reply):
            # 走到这里 self.public 必为 False（公开模式上面早走面板分支）。私密模式绝不因OCR的
            # 「像叫别人」词把设置切掉；仍按当前气泡原文处理。模式只由设置决定。
            self._log("私密模式固定（设置值）：气泡里虽有像叫别人的词（%r），仍只读画面气泡、不切公开" % reply[:20])
        if reply and "月亮那拉" in reply and self._is_order_line(reply):
            # 主界面气泡里也认得出「给月亮那拉点单/上单」这种话：先拒绝，不接
            if reply not in self._declined:
                self._declined.add(reply)
                line = random.choice(DECLINES)
                self._log("气泡里看到给老大点单（%r）→ 先拒绝：%s" % (reply[:24], line))
                self._say_in_game(sc, rect, line)
            return ""
        if reply:
            self.got += 1
            self._record("娜洛", reply)
            self._log("读到娜洛：%s" % reply)
            return reply
        # 走到这里说明命中了「像叫别人」但私密锁定、或订单拒答分支并已处理，不再开记录。
        return ""

    # ---------------- 主循环 ----------------
    def _deliver_farewell(self, sc, hwnd, rect, reason: str = "结束") -> bool:
        """2026-12-26 老大：不管轮次到、她判断说完、等不到消息、手动停还是出错，都必须发结束语。

        这是统一出口：每条结束路径都会走到这里且只发一次。模型想不出时用固定的 FAREWELLS。
        """
        if getattr(self, "_farewell_sent", False):
            return False
        self._farewell_sent = True
        try:
            sc.focus_hwnd(hwnd)
            time.sleep(0.4)
            try:
                if sc.sv_hist_panel_visible(rect):
                    sc.sv_hist_close(rect, log=self._log)
                    time.sleep(0.5)
            except Exception:  # noqa: BLE001
                pass
            try:
                self._ensure_no_order_menu(sc, rect)
            except Exception:  # noqa: BLE001
                pass
            sc.sv_chat_ensure_open(rect, log=self._log)
            line = self._ask_farewell()
            if not line or self._looks_orderish(line):
                line = random.choice(FAREWELLS)
            self._log("结束语（%s）：%s" % (reason, line))
            ok = self._say_in_game(sc, rect, line, retries=3)
            self._log("结束语%s" % ("已发送" if ok else "没发出去"))
            return ok
        except Exception as exc:  # noqa: BLE001
            self._log("结束语没发出去：%s" % exc)
            return False

    def _run(self) -> None:
        """会话总入口：内层无论怎么结束，finally 一律送一句结束语再收工。"""
        import screen_clicker as sc
        ctx = {"hwnd": None, "rect": None, "reason": "聊到这儿自然结束"}
        try:
            self._run_session(ctx)
        except Exception as exc:  # noqa: BLE001
            self.state = "error"
            self.last_error = str(exc)
            self._log("外层出错：%r" % exc)
            ctx["reason"] = "出错（%s）也先道别" % str(exc)[:40]
            import traceback
            traceback.print_exc()
        finally:
            ctx["reason"] = ctx.get("reason") or "聊到这儿自然结束"
            if ctx.get("rect"):
                try:
                    self._deliver_farewell(sc, ctx.get("hwnd"), ctx["rect"], ctx["reason"])
                except Exception as exc:  # noqa: BLE001
                    self._log("结束语环节异常：%s" % exc)
                try:
                    if sc.sv_hist_panel_visible(ctx["rect"]):
                        sc.sv_hist_close(ctx["rect"], log=self._log)
                    self._ensure_no_order_menu(sc, ctx["rect"])
                except Exception:  # noqa: BLE001
                    pass
            self._log("收工：发了 %d 句，读到她 %d 段（结束语%s）" % (
                getattr(self, "said", 0), getattr(self, "got", 0),
                "已尝试发送" if self._farewell_sent else "未发送（无游戏窗口）"))
            try:
                if LIFE_MEMORY is not None:
                    LIFE_MEMORY.clear_live("social")
            except Exception:  # noqa: BLE001
                pass

    def _run_session(self, ctx: dict) -> None:
        import screen_clicker as sc

        self.state = "running"
        self._log("开始：和娜洛聊天（最多 %d 轮）" % self.rounds)
        try:
            if LIFE_MEMORY is not None:
                LIFE_MEMORY.set_live("social", {
                    "active": True, "kind": "naluo",
                    "name": "和娜洛聊天", "detail": "在星布谷地咖啡馆"})
        except Exception:  # noqa: BLE001
            pass
        try:
            hwnd = sc.find_sv_game_window()
            if not hwnd:
                raise RuntimeError("没找到《星布谷地》窗口")
            rect = sc.client_rect(hwnd) or sc._window_rect(hwnd)
            ctx["hwnd"], ctx["rect"] = hwnd, rect
            self._log("窗口 %s 客户区 %r" % (hex(hwnd), rect))
            sc.focus_hwnd(hwnd)
            time.sleep(0.5)
            # 2026-12-26 老大明确：不用先跑到边上/边缘探头，正常站姿就好。
            # 以前这里 sig_sv_walk.emit("right")+等2秒；已删除，气泡读不到时的兜底也不挪。
            self._log("正常站姿开聊，不走边不探头")

            # 聊天记录面板的入口键长在聊天条上：先把聊天条开开，再翻记录。
            # 面板本来就开着（老大手动翻着看）就直接读，别去动它。
            try:
                opened = bool(sc.sv_hist_panel_visible(rect))
            except Exception:  # noqa: BLE001
                opened = False
            if not opened:
                for _try in range(3):
                    if sc.sv_chat_ensure_open(rect, log=self._log):
                        opened = True
                        break
                    time.sleep(2)
            if not opened:
                self._log("聊天条打不开（游戏不在前台 / 被别的窗口挡着），先不聊了")
                self._status_bubble("聊天条打不开——先让游戏里的人物在柜台坐下，我再去找娜洛。")
                self.state = "error"
                self.last_error = "聊天条打不开"
                ctx["reason"] = "聊天条打不开"
                return
            # 2026-12-26 23:06 老大：设置里只有公开/私密两个按钮，没有自动模式。self.public完全由
            # 启动时保存的设置为 True/False；下面两条互斥，不存在从聊天记录猜模式/运行中切换。
            if self.public:
                self._log("公开模式（设置值）：开场读聊天记录；之后每轮按记录面板分人回复")
                history = self._import_history(sc, rect)
            else:
                # 2026-12-26 22:55 老大更正：私密模式刚开也先看一次聊天记录，知道前面聊了什么再发话；
                # 之后就只在画面气泡拿娜洛的话，拿不到才兜底翻记录。开场这一次是唯一固定读记录。
                # 开场记录也只用来补全上下文，后面气泡读到就不碰面板；模式值永不改。
                self._log("私密模式：开场先看这一次聊天记录了解前文，之后只读画面气泡；拿不到才兜底")
                history = self._import_history(sc, rect)
            # 开场要是点单菜单正开着，先关掉
            self._ensure_no_order_menu(sc, rect)
            last = self.entries[-1] if self.entries else None
            # 把已经知道的娜洛台词记为「处理过」，别把老话当新话回
            for e in self.entries[-20:]:
                if e["who"] == "娜洛":
                    self.consumed.append(e["text"])

            # 开场也守老大的规矩：**5 秒两帧（10 秒）**，先看她有没有接着说
            observed = ""
            if last:
                self._log("开场先看她有没有接着说（5 秒 × 2 帧）")
                observed = self._observe(sc, rect, frames=2)
            npc_line = observed or (last["text"] if (
                (not self.public) and last and last["who"] == "娜洛") else "")
            if npc_line:
                self._log("接她的话：%s" % npc_line)
                closing = any(w in npc_line for w in GOODBYE_WORDS)
                line, end = self._ask(npc_line, closing=closing)
                if line and not self._say_in_game(sc, rect, line):
                    self._log("第一句没发出去，收工")
                    self.state = "error"
                    self.last_error = "第一句没发出去"
                    ctx["reason"] = "第一句没发出去"
                    return
                if end and closing:
                    self._log("开场这句就是道别，聊完")
                    self.state = "done"
                    self._log("聊完了：发了 %d 句，读到她 %d 段" % (self.said, self.got))
                    ctx["reason"] = "开场她道别，聊完"
                    return
                if end:
                    self._log("模型开场就想收（不认），接着聊")
            else:
                # 没聊过 / 她没接话：自己起个头
                line = self._ask_opener()
                self._log("自己起头：%s" % line)
                if not self._say_in_game(sc, rect, line):
                    self._log("第一句就没发出去，收工")
                    self.state = "error"
                    self.last_error = "第一句没发出去"
                    ctx["reason"] = "第一句就没发出去"
                    return

            started = time.time()
            for i in range(self.rounds):
                if self.stop_evt.is_set():
                    ctx["reason"] = "收到停止"
                    break
                # 每轮先看一眼有没有点单菜单开着（可能是上一步误点出来的）
                self._ensure_no_order_menu(sc, rect)
                if (time.time() - started) > MAX_MINUTES * 60:
                    self._log("聊了 %d 分钟，太久了，收工" % MAX_MINUTES)
                    ctx["reason"] = "聊满%d分钟自动结束" % MAX_MINUTES
                    break
                reply = self._wait_reply(sc, rect)
                if self.stop_evt.is_set():
                    ctx["reason"] = "收到停止"
                    break
                if not reply:
                    # 等不到新消息也要道别；统一由外层 finally 的 _deliver_farewell 发送。
                    self._log("等不到新消息，准备道别收工")
                    ctx["reason"] = "等不到新消息"
                    break
                self.consumed.append(reply)
                closing = any(w in reply for w in GOODBYE_WORDS)
                line, end = self._ask(reply, closing=closing)
                if not line:
                    if getattr(self, "_skip_order_turn", False):
                        self._log("这轮只聊到点单/没想出别的，按新规静默避开不发言（不发拒绝句），继续听")
                        time.sleep(0.8)
                        continue
                    self._log("模型没给出话，收工")
                    ctx["reason"] = "模型没给出话"
                    break
                self._log("回她：%s" % line)
                if not self._say_in_game(sc, rect, line):
                    self._log("没发出去，收工")
                    ctx["reason"] = "回复没发出去"
                    break
                if end and (closing or (i + 1) >= MIN_END_ROUNDS):
                    self._log("她自己觉得聊到这儿正好（%s），收尾"
                              % ("她道别了" if closing else "模型标了收"))
                    ctx["reason"] = "她道别了" if closing else "她自己判断聊完了"
                    break
                if end:
                    self._log("模型想收，但才第 %d 个来回，再聊两句" % (i + 1))
                if self.stop_evt.is_set():
                    ctx["reason"] = "收到停止"
                    break
                # 2026-12-26 23:46 延迟优化：发送后原来固定睡1秒再开始听，纯浪费；几乎立即进下一轮读取。
                time.sleep(0.08)

            if self.stop_evt.is_set():
                self._log("收到停止")
                ctx["reason"] = "收到停止"
            if ctx.get("reason") == "聊到这儿自然结束":
                ctx["reason"] = "到达轮次上限%d轮" % self.rounds
            self.state = "done"
            self._log("聊完了：发了 %d 句，读到她 %d 段" % (self.said, self.got))
        except Exception as exc:  # noqa: BLE001
            self.state = "error"
            self.last_error = str(exc)
            self._log("出错：%r" % exc)
            ctx["reason"] = "出错（%s）也先道别" % str(exc)[:40]
            import traceback
            traceback.print_exc()
