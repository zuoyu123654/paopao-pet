# -*- coding: utf-8 -*-
"""桌宠泡泡在《崩坏：星穹铁道》活动「列车贪吃派对」里和 AI 角色聊天（火花 / 花火）。

和 NaluoChat 分开的一份会话，避免两边的游戏坐标、记录、提示词串味：
- 开场读游戏右侧「对话回顾」，把之前的话当背景，不把老消息当新话回；
- 之后每 4 秒读一次面板，只回「目标角色」新说的话；
- 在底部输入框发送，消息前自动带 `@角色名`，游戏里显示成「开拓者：」；
- 生成用网关 /sv/ask（带 context_game=train，跳过星布谷地手册），
  人设用 train_sparxie_persona.md / train_hanabi_persona.md；发完可用她的声音念出来（/say）。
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

import train_screen as TS
from train_screen import reply_is_meaningful

BASE = Path(__file__).resolve().parent
LOG_FILE = BASE / "train_chat_log.json"
PERSONA_FILE = BASE / "train_sparxie_persona.md"
HANABI_LOG_FILE = BASE / "train_chat_hanabi_log.json"
HANABI_PERSONA_FILE = BASE / "train_hanabi_persona.md"
BOTH_LOG_FILE = BASE / "train_chat_both_log.json"
BOTH_PERSONA_FILE = BASE / "train_both_persona.md"
GATEWAY_URL = "http://127.0.0.1:9888"
TARGET_NAME = "火花"
BOTH_TARGET = "花火+火花"
TARGET_NAMES = ("火花", "花火", BOTH_TARGET)

MAX_LINES = 240
MAX_PROMPT_LINES = 20
MAX_SEND_CHARS = 60
DEFAULT_ROUNDS = 20
HARD_ROUNDS = 40
MAX_MINUTES = 30
READ_GAP = 4.0
REPLY_POLL_SECONDS = 1.0       # 已经有人在回话后，等第二个人/等对方说完时的轮询间隔
GROUP_WAIT_OTHER_SECONDS = 12.0  # 同时 @ 两人时，先回的那个出现后最多再等另一个多久
# 2026-12-29 07:4x 老大：发送后先等 5 秒再去确认有没有回复；两次发送间隔也别太短。
REPLY_CHECK_DELAY_SECONDS = 5.0  # 成功发出后，至少等这么久才第一次读对话回顾
MIN_SEND_INTERVAL_SECONDS = 5.0  # 任意两次成功发送之间的最小间隔
READY_WAIT_SECONDS = 30.0   # 游戏聊天框被弹窗/回合/草稿占着时，最多等它空出来
WAIT_REPLY_SECONDS = 90.0
NUDGE_WAIT_SECONDS = 60.0
NUDGE_LIMIT = 1
MIN_END_ROUNDS = 3
MAX_SEND_REWRITES = 3
# 2026-12-29 实机确认：含「喷水」的句子会被游戏当违禁词拦下（输入框清空但不进对话）。
# 07:12~07:16 又连续被拦：「蓝鲸娘」「蓝鲸快活精」都被拦，改成「蓝色鲸鱼」那句发成功。
# 5 条被拦句共同点就是「蓝鲸」，所以「蓝鲸」基本确定；「快活」只出现过一次、和「蓝鲸」
# 同句被拦，先保守一起避开。「大肥鱼」35 次都正常发出，不能禁。
# 其它未知词靠发送后“对话回顾里没出现这句”兜底；这个表用于提前避开已知/高疑词。
KNOWN_BLOCKED_WORDS = ("喷水", "蓝鲸", "快活")
# 改写时给模型的替代说法（别让模型为了避开「蓝鲸」又把「大肥鱼」改没了）。
SAFE_WORD_HINTS = "蓝色鲸鱼、本鲸、鲸鱼尾巴、甩尾巴、翻浪花"

END_MARKS = ("【收】", "[收]", "（收）", "(收)", "【结束】", "【完】", "【收尾】")
GOODBYE_WORDS = ("下次见", "拜拜", "再见", "回见", "改天", "先忙", "不打扰",
                 "回头见", "下次再", "晚点见", "先走啦", "先走了", "下播")

OPENERS = {
    "火花": (
        "今天直播间又有什么好玩的呀？",
        "我来串门啦，火花这儿今天热闹吗？",
        "小火花，今天又要带大家整什么活？",
    ),
    "花火": (
        "花火，今天又在导什么好戏呀？",
        "我来串门啦，剧场今天开场吗？",
        "戏剧大师，今天想拉我演哪一出？",
    ),
    BOTH_TARGET: (
        "花火、火花都在呀，今天这桌这么热闹？",
        "两位都在，今天谁先说说直播的事？",
        "旧型号和新款都在，今天是要唱双簧吗？",
    ),
}
FALLBACK_LINES = (
    "嗯嗯，然后呢？",
    "被你逗笑了，再来点！",
)
FAREWELLS = {
    "火花": (
        "那我先去忙啦，火花，下次直播见～",
        "今天聊得好开心，改天再来找你玩～",
    ),
    "花火": (
        "那我先撤啦，花火，下回再陪你演～",
        "今天这出戏不错，改天再来找你玩～",
    ),
    BOTH_TARGET: (
        "那我先撤啦，花火、火花，下回再听你们斗嘴～",
        "两位慢慢聊，本鲸鱼娘先走一步～",
    ),
}


def _paths_for_target(target: str):
    """目标角色 → (人设 md, 专属聊天记录)。火花沿用旧常量，测试可单独替换 LOG_FILE。"""
    if str(target or "") == BOTH_TARGET:
        return BOTH_PERSONA_FILE, BOTH_LOG_FILE
    if str(target or "") == "花火":
        return HANABI_PERSONA_FILE, HANABI_LOG_FILE
    return PERSONA_FILE, LOG_FILE

try:
    _MEMORY_DIR = os.environ.get("PAOPAO_MEMORY_DIR") or os.path.abspath(
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "memory"))
    if _MEMORY_DIR not in sys.path:
        sys.path.insert(0, _MEMORY_DIR)
    import hub as LIFE_MEMORY
except Exception:  # noqa: BLE001
    LIFE_MEMORY = None


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def _safe_log(*args) -> None:
    try:
        print(*args, flush=True)
    except Exception:  # noqa: BLE001
        try:
            print(" ".join(str(x) for x in args).encode("ascii", "replace").decode("ascii"), flush=True)
        except Exception:  # noqa: BLE001
            pass


def _load_log(path=None) -> list:
    path = Path(path or LOG_FILE)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return []
    if not isinstance(data, list):
        return []
    out = []
    for e in data:
        if isinstance(e, dict) and str(e.get("who") or "").strip() and str(e.get("text") or "").strip():
            out.append({"ts": str(e.get("ts") or ""), "who": str(e.get("who") or ""),
                        "text": str(e.get("text") or ""), "game": "列车贪吃派对"})
    return out[-MAX_LINES:]


def _save_log(entries: list, path=None) -> None:
    path = Path(path or LOG_FILE)
    try:
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(entries[-MAX_LINES:], ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)
    except Exception as exc:  # noqa: BLE001
        _safe_log("[train] 写聊天记录失败：%s" % exc)


_MSG_PUNCT_RE = re.compile(r"[\s，,。.!！?？、…~～：:；;·•“”\"'‘’（）()【】\[\]]+")


def _msg_key(m: dict):
    """同一句话的 OCR 指纹：说话人 + 去空白/标点的正文（句尾标点常被认成不同符号）。"""
    who = re.sub(r"\s+", "", str((m or {}).get("who") or ""))
    text = _MSG_PUNCT_RE.sub("", str((m or {}).get("text") or ""))
    return who, text


def diff_messages(known: list, visible: list):
    """按面板滚动取「相对已知多出来的消息」→ (新消息, 更新后的已知列表)。

    面板只显示最近一屏，新一屏通常是上一屏的尾巴 + 新消息，所以找已知列表的
    最长后缀与可见列表开头重合。一次涌进来太多、完全接不上时，整屏都当新的。
    """
    known = list(known or [])
    visible = list(visible or [])
    if not visible:
        return [], known
    if not known:
        return visible, known + visible
    known_keys = [_msg_key(x) for x in known]
    visible_keys = [_msg_key(x) for x in visible]
    overlap = 0
    for k in range(min(len(known), len(visible)), 0, -1):
        if known_keys[-k:] == visible_keys[:k]:
            overlap = k
            break
    if overlap:
        new = visible[overlap:]
        return new, (known + new)[-2000:]
    # 完全没有重合：如果可见整屏其实已在 known 中（用户往上翻了），不重复记；
    # 否则认为新消息多到把旧窗口全顶掉了，整屏当新。
    n = len(visible)
    for i in range(len(known) - n + 1):
        if known_keys[i:i + n] == visible_keys:
            return [], known
    return visible, (known + visible)[-2000:]


class TrainChat:
    """一次和火花/花火的聊天会话，后台线程跑，界面/气泡走桌宠信号。"""

    def __init__(self, pet):
        self.pet = pet
        self.thread: threading.Thread | None = None
        self.stop_evt = threading.Event()
        self.state = "idle"
        self.rounds = DEFAULT_ROUNDS
        self.said = 0
        self.got = 0
        self.last_error = ""
        self.known: list[dict] = []
        self.speak = True
        self.topic = ""
        self.target = TARGET_NAME
        self.persona_file, self.log_file = _paths_for_target(self.target)
        self.entries = _load_log(self.log_file)
        self._last_out_targets: list[str] = []
        self._last_incoming_text = ""
        self._last_sent_at = 0.0
        self._reply_check_after = 0.0
        self._farewell_sent = False
        self._want_farewell = True
        self._nudges_sent = 0

    # ---------------- 对外 ----------------
    def running(self) -> bool:
        return bool(self.thread and self.thread.is_alive())

    def _reply_names(self):
        # 2026-12-29 05:53 老大澄清：不要开局选死跟谁聊。聊天过程中谁搭话都能接，
        # 每次回话再按「刚谁说了话」决定 @ 花火、@ 火花还是两个一起 @。
        return ("花火", "火花")

    def _default_mentions(self):
        if self.target == BOTH_TARGET:
            return ["花火", "火花"]
        return [str(self.target or TARGET_NAME)]

    def _target_label(self) -> str:
        return "花火和火花" if self.target == BOTH_TARGET else str(self.target or TARGET_NAME)

    def status(self) -> dict:
        return {"state": self.state, "rounds": self.rounds, "said": self.said,
                "got": self.got, "target": self.target, "topic": self.topic,
                "target_label": self._target_label(),
                "error": self.last_error, "log": str(self.log_file), "entries": len(self.entries)}

    def start(self, rounds: int = DEFAULT_ROUNDS, speak: bool = True,
              topic: str = "", target: str = TARGET_NAME) -> bool:
        if self.running():
            return False
        want_target = str(target or "").strip() or TARGET_NAME
        if want_target not in TARGET_NAMES:
            # 这版补了火花和花火的资料；别的角色等以后各自补人设再接。
            self.last_error = "目前只会和火花、花火或她们两个一起聊天"
            return False
        self.stop_evt.clear()
        self.rounds = max(1, min(HARD_ROUNDS, int(rounds or DEFAULT_ROUNDS)))
        self.speak = bool(speak)
        self.topic = str(topic or "").strip()[:200]
        self.target = want_target
        self.persona_file, self.log_file = _paths_for_target(self.target)
        self.said = 0
        self.got = 0
        self.last_error = ""
        self.entries = _load_log(self.log_file)
        self.known = []
        self._last_out_targets = []
        self._last_incoming_text = ""
        # 不清 _last_sent_at：新开一场也要和上一场最后一句隔够最小发送间隔。
        self._reply_check_after = 0.0
        self._farewell_sent = False
        self._want_farewell = True
        self._nudges_sent = 0
        self.thread = threading.Thread(target=self._run, name="train-chat-%s" % self.target, daemon=True)
        self.thread.start()
        return True

    def stop(self, farewell: bool = True) -> None:
        self.stop_evt.set()
        self._want_farewell = bool(farewell)

    # ---------------- 小工具 ----------------
    def _log(self, msg: str) -> None:
        _safe_log("[trainchat] %s" % msg)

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
        self.entries.append({"ts": _now(), "who": who, "text": text, "game": "列车贪吃派对"})
        if len(self.entries) > MAX_LINES:
            self.entries = self.entries[-MAX_LINES:]
        _save_log(self.entries, self.log_file)
        try:
            if mirror and LIFE_MEMORY is not None and (who == "泡泡" or who in self._reply_names()):
                summary = ("泡泡对%s说：「%s」" % (self._target_label(), text[:180])
                           if who == "泡泡" else
                           "%s对她说：「%s」" % (who, text[:180]))
                LIFE_MEMORY.record_activity(
                    "chat", summary, channel="train_chat",
                    source=("self" if who == "泡泡" else "group"),
                    importance=0.4, refs={"speaker": who, "game": "列车贪吃派对",
                                          "target": self.target})
        except Exception:  # noqa: BLE001
            pass

    def _history_text(self) -> str:
        rows = self.entries[-MAX_PROMPT_LINES:]
        lines = ["%s：%s" % (e["who"], e["text"]) for e in rows]
        return "\n".join(lines) if lines else "（今天还没聊过）"

    def _template(self) -> str:
        """从当前目标的人设 md 里抠出拼好的 system prompt 块。"""
        persona_file = getattr(self, "persona_file", PERSONA_FILE)
        try:
            md = persona_file.read_text(encoding="utf-8")
        except Exception:  # noqa: BLE001
            md = ""
        for block in re.findall(r"```[^\n]*\n(.*?)```", md, re.S):
            if "{history}" in block and "{npc_line}" in block:
                return block.strip()
        target = getattr(self, "target", TARGET_NAME)
        if target == "火花":
            who = "火花：俏皮高能的直播分身/主播，爱热度和节目效果；和花火同源、互怼。"
        elif target == BOTH_TARGET:
            who = ("花火和火花：花火是危险的假面愚者戏剧大师，火花是她过去做直播的虚拟形象，"
                   "后来自我意识实体化；两人同源、互称旧型号/冒牌货，爱抢戏但又脱不开关系。")
        else:
            who = ("花火：危险又爱玩的假面愚者、戏剧大师，千张假面，只图乐子；"
                   "火花是她过去做直播的虚拟形象，后来有了自我意识，两人互称旧型号/冒牌货。")
        return (
            "你是桌宠泡泡，一条蓝色鲸鱼娘，用游戏里的「开拓者」账号和《崩坏：星穹铁道》"
            "活动「列车贪吃派对」的 AI 角色%s聊天。%s"
            "这局是 1 名玩家+5 名 AI、无初始阵营、最后活下来的人赢；小点心就是血量，"
            "自由对话和搭伙是玩法。口语短句 8~32 字，先接她的话再补一句；"
            "不提 AI/模型/提示词，动作不写、表情不写；只输出一句，自然聊够时加【收】。\n"
            "【最近聊天】\n{history}\n【她刚说的】\n{npc_line}\n只输出一句。" % (target, who))

    def _topic_note(self) -> str:
        if not self.topic:
            return ""
        # 2026-12-29 06:2x 老大纠正：不要“只开场提一次”这种过度收紧，和娜洛差不多就行。
        # 照 sv_chat.py 的原文：老大这场聊天的想法只作参考，不一定要照做；
        # 能自然带到就带一句，别硬凑、别为了它出戏，带不进去就算了。
        return ("\n【老大这场聊天的想法（只作参考，不一定要照做）】%s\n"
                "（能自然带到就带一句；别硬凑、别为了它出戏；带不进去就算了。）" % self.topic)

    def _post_ask(self, prompt: str, max_tokens: int = 120, temperature: float = 1.0) -> str:
        payload = {
            "model": "deepseek-flash",
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": max_tokens,
            "temperature": float(temperature),
            "context_game": "train",       # 网关据此跳过《星布谷地》手册
        }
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
        prompt = (self._template()
                  .replace("{history}", self._history_text())
                  .replace("{npc_line}", "（这场你先开口，跟%s打个招呼）" % self._target_label()))
        prompt += self._topic_note()
        prompt += ("\n（你刚打开聊天框，主动说一句 8~32 字的开场：先接着上次的话头或"
                   "正常问句近况；老大的想法只是参考，合适就自然带一句，不合适就正常开场。"
                   "别用固定开场白，别自称 AI。只输出一句。）")
        line, _end = self._clean(self._post_ask(
            prompt, max_tokens=90))
        if line:
            self._log("现想的开场：%s" % line)
            return line
        return random.choice(OPENERS.get(self.target, OPENERS[TARGET_NAME]))

    def _ask_nudge(self) -> str:
        prompt = (self._template()
                  .replace("{history}", self._history_text())
                  .replace("{npc_line}", "（%s刚才还没接你的话，你轻轻补一句）" % self._target_label()))
        prompt += self._topic_note()
        prompt += ("\n（她刚才没接话，不要催、不要质问、不要重复上一句；可以换个轻松的小问题，"
                   "或接着自己上一句补个具体细节。8~28 字，只输出一句。）")
        line, _end = self._clean(self._post_ask(prompt, max_tokens=80))
        return line

    def _ask_reply(self, npc_line: str, closing: bool = False):
        prompt = (self._template()
                  .replace("{history}", self._history_text())
                  .replace("{npc_line}", str(npc_line or "")))
        prompt += self._topic_note()
        if closing:
            prompt += ("\n（%s这句话像在道别或收尾：自然回一句道别，8~24 字，"
                       "并在最后加【收】；发送前会去掉标记。）" % self._target_label())
        else:
            # 和娜洛的 ANTI_REPEAT 一样：先接对方刚说的，别复读；不把参考话题当任务。
            prompt += ("\n（接话要求：1) 先抓住对方刚说的一个具体内容再接，别空泛；"
                       "2) 别重复你最近说过的句子/老梗，也别追着问已经问过的问题；"
                       "3) 老大给的想法只是参考，跟当前话头接不上就先放下，别为了它硬转；"
                       "一次只回一句。）")
            prompt += ("\n（先接住她刚说的一个具体点，再补一句自己的或问个小问题，"
                       "8~32 字；别复读最近说过的句子，别每句都喊直播口号/演剧本。只输出一句。）")
        return self._clean(self._post_ask(prompt, max_tokens=110))

    def _ask_farewell(self):
        prompt = (self._template()
                  .replace("{history}", self._history_text())
                  .replace("{npc_line}", "（你要先走啦，跟%s道别）" % self._target_label()))
        prompt += ("\n（你要走了，说一句自然、跟刚才聊的内容有关的道别，8~24 字；"
                   "别重复以前用过的道别，别提 AI，不加@。只输出一句。）")
        line, _end = self._clean(self._post_ask(prompt, max_tokens=80))
        return line

    def _clean(self, text: str):
        """洗成游戏里能发的一句 → (台词, 是否带收尾标记)。"""
        t = str(text or "").strip()
        end = False
        if not t:
            return "", False
        for m in END_MARKS:
            if m in t:
                t = t.replace(m, "")
                end = True
        t = "，".join(ln.strip() for ln in t.splitlines() if ln.strip())
        for pre in ("泡泡：", "泡泡:", "我：", "我:", "回答：", "回答:", "输出：", "输出:", "台词：", "台词:"):
            if t.startswith(pre):
                t = t[len(pre):].strip()
        t = t.strip().strip('"“”「」『』\'`')
        t = t.replace("*", "").replace("`", "")
        # 模型偶尔把一句台词写成 Markdown 标题/列表（如「# 嗯…」），别把符号发进游戏。
        t = re.sub(r"^[#＃>＞\-\s]+", "", t).strip()
        # 模型有时会自己写「@花火 花火，…」/「火花：…」；每次发话要 @ 谁由本轮实际
        # 跟谁说话决定（见 _say 的 targets），这里只剥模型写的开头称呼，统一由程序补 @。
        # 要有分隔符才剥（「火花花…」不会当成火花；「火花最近…」也不会被剥掉主语）。
        for _ in range(3):
            t = re.sub(r"^[@＠]?(?:花火|火花)(?:[\s，,：:、]+|$)", "", t).strip()
        if len(t) > MAX_SEND_CHARS:
            m = re.match(r"^(.{8,%d}?)[。！？!?]" % (MAX_SEND_CHARS - 2), t)
            t = (m.group(1) if m else t[:MAX_SEND_CHARS]).rstrip("，,、 ")
        try:
            t = t.encode("gbk", "ignore").decode("gbk", "ignore")
        except Exception:  # noqa: BLE001
            pass
        return t.strip(), end

    def _say_text(self, line: str, targets=None) -> str:
        line = str(line or "").strip()
        if not line:
            return ""
        if not targets:
            targets = (list(getattr(self, "_last_out_targets", None) or [])
                       or self._default_mentions())
        names = [n for n in ("花火", "火花") if n in list(targets)]
        if len(names) >= 2:
            return "@花火 @火花 " + line
        if names:
            return "@%s %s" % (names[0], line)
        return "@%s %s" % (self._default_mentions()[0], line)

    def _ask_rewrite(self, failed_line: str, tag: str = "回复") -> str:
        """被游戏拦下/含已知违禁词时，让模型换一句意思能接上的说法。"""
        label = self._target_label()
        if tag == "开场":
            npc_line = "（你先开口，跟%s打个招呼）" % label
        elif tag == "结束语":
            npc_line = "（你要先走啦，跟%s道别）" % label
        elif tag == "追问":
            npc_line = "（%s刚才还没接你的话，你轻轻补一句）" % label
        else:
            npc_line = self._last_incoming_text or "（接上面的最近聊天）"
        prompt = (self._template().replace("{history}", self._history_text())
                  .replace("{npc_line}", npc_line))
        prompt += self._topic_note()
        extra = "这是结束语，要自然道别。" if tag == "结束语" else ""
        prompt += ("\n（你刚才想发的那句「%s」被游戏拒绝了，没有发到对话里，可能含违禁词/敏感词。"
                   "请换一句意思相近、能接上当前对话但措辞完全不同的；不要原样重试，"
                   "别用上一句里的露骨词或可能敏感的词。已知游戏会拦的词：%s"
                   "（含在更长的词里也算，比如「蓝鲸娘」「小蓝鲸」「快活精」）。"
                   "可以改用：%s。「大肥鱼」本身能正常发，不用改掉。%s只输出一句 8~32 字。）"
                   % (str(failed_line)[:60], "、".join(KNOWN_BLOCKED_WORDS),
                      SAFE_WORD_HINTS, extra))
        line, _end = self._clean(self._post_ask(prompt, max_tokens=120))
        if line and line.strip() != str(failed_line).strip():
            self._log("换一句（上一句被拒/含已知违禁词）：%s → %s"
                      % (str(failed_line)[:40], line[:60]))
            return line
        if tag == "结束语":
            return random.choice(FAREWELLS.get(self.target, FAREWELLS[TARGET_NAME]))
        return ""

    def _say(self, hwnd, rect, line: str, tag: str = "聊天", targets=None) -> bool:
        line = str(line or "").strip()
        if not line:
            return False
        targets = list(targets) if targets else (
            list(getattr(self, "_last_out_targets", None) or []) or self._default_mentions())
        rewrite_left = MAX_SEND_REWRITES
        while True:
            # 已知会犯禁的词不用发出去试：直接让模型换一句。
            if any(w in line for w in KNOWN_BLOCKED_WORDS):
                if rewrite_left <= 0:
                    self._log("这句含已知违禁词且改写次数用完了，不发：%s" % line)
                    return False
                new_line = self._ask_rewrite(line, tag)
                if not new_line:
                    self._log("含已知违禁词但模型没给出可替换的句子，不发：%s" % line)
                    return False
                line = new_line
                rewrite_left -= 1
                continue
            # 2026-12-29 07:4x 老大：两次发送间隔不用太短，至少隔 5 秒。
            last_sent = float(getattr(self, "_last_sent_at", 0.0) or 0.0)
            wait_left = MIN_SEND_INTERVAL_SECONDS - (time.time() - last_sent)
            if wait_left > 0:
                self._log("两条消息至少隔 %.1f 秒，先等 %.1f 秒再发" %
                          (MIN_SEND_INTERVAL_SECONDS, wait_left))
                if self.stop_evt.wait(wait_left):
                    self._log("等发送间隔时收到停止，这句不发了：%s" % line)
                    return False
            # 2026-12-29 05:36 实机：聊到一半游戏输入框被弹窗/回合暂时占住，
            # `say_in_game` 会直接返回失败并把整场收掉。发送前也像开场一样等一等，
            # 等聊天框空出来再发；仍然不空才放弃。每次等 30 秒，绝不动老大的草稿。
            try:
                ready_deadline = time.time() + READY_WAIT_SECONDS
                st = TS.input_status(hwnd, rect)
                while not st.get("ok") and time.time() < ready_deadline and not self.stop_evt.is_set():
                    self._log("要发%s时聊天框暂时不可用（弹窗/回合/草稿），等它空出来…" % tag)
                    time.sleep(1.5)
                    st = TS.input_status(hwnd, rect)
            except Exception as exc:  # noqa: BLE001
                self._log("发送前等聊天框时读状态失败：%s" % exc)
            outgoing = self._say_text(line, targets)
            ok, detail = TS.say_in_game(hwnd, rect, outgoing, log=self._log)
            if ok:
                now = time.time()
                self._last_sent_at = now
                # 发完先等 5 秒再读面板确认回复（不是等回复齐了之后再等）。
                self._reply_check_after = now + REPLY_CHECK_DELAY_SECONDS
                self._record("泡泡", line)
                self.said += 1
                self._last_out_targets = list(targets)
                self._log("说了（%s）：%s" % (tag, line))
                self._speak(line)
                return True
            self._log("没发出去（%s）：%s" % (tag, detail))
            # 2026-12-29 06:4x 老大：碰上违禁词（实机是「喷水」）游戏发送失败时不能就此收工，
            # 要换一句发。say_in_game 用 blocked: 前缀表示“面板里没出现新消息”，这里重写后重试。
            if str(detail).startswith("blocked:") and rewrite_left > 0:
                new_line = self._ask_rewrite(line, tag)
                if new_line:
                    line = new_line
                    rewrite_left -= 1
                    continue
            return False

    def _speak(self, text: str) -> None:
        """用她的声音念（网关 /say：念 + 冒泡，不记账）。"""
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

    def _snapshot(self, hwnd, rect) -> list[dict]:
        try:
            return TS.read_messages(hwnd, rect, log=self._log) or []
        except Exception as exc:  # noqa: BLE001
            self._log("读对话回顾失败：%s" % exc)
            return []

    def _wait_reply(self, hwnd, rect, timeout: float = WAIT_REPLY_SECONDS):
        """等花火/火花的新消息 → (带说话人标签的文本, 本轮说话人列表)。

        2026-12-29 05:53 老大：同时 @ 两个人时她回得太快，一个人的话还没说完就回了。
        现在：本轮如果 @ 了两个人，先回的那个出现后还继续等另一个（最多 12 秒）；
        该回的人都出现后立刻把两人的话一起拿去生成回复，不再额外等 3 秒——这个游戏
        每个角色每轮只说一句。
        回复只 @ 本轮真正说了话的人：只有花火说就 @花火，只有火花说就 @火花，
        两个都说了才 @ 两个。

        2026-12-29 07:4x 老大：发送后先等 5 秒再去确认有没有回复。这里在第一次读
        面板之前强制等满 REPLY_CHECK_DELAY_SECONDS；该回的人回复齐了仍立刻返回，
        不再额外等安静期。
        """
        settle_left = float(getattr(self, "_reply_check_after", 0.0) or 0.0) - time.time()
        if settle_left > 0:
            self._log("刚发完，先等 %.1f 秒再确认回复…" % settle_left)
            if self.stop_evt.wait(settle_left):
                return "", []
        deadline = time.time() + float(timeout)
        expected = set(self._last_out_targets or self._default_mentions())
        first_at = 0.0
        last_at = 0.0
        got_any = False
        responders: list[str] = []
        target_lines: list[tuple[str, str]] = []
        while not self.stop_evt.is_set() and time.time() < deadline:
            visible = self._snapshot(hwnd, rect)
            if visible:
                new, self.known = diff_messages(self.known, visible)
                for m in new:
                    who = str(m.get("who") or "").strip()
                    text = str(m.get("text") or "").strip()
                    if not who or not text or who == "开拓者":
                        continue
                    # 2026-12-29 实机抓到「花火：'」「火花：0」这种 OCR 残片被当成回复
                    # 提前开口。只有真读到对方的汉字内容才算；空壳/纯标点/单个数字一律
                    # 当噪声跳过，不记录、不触发回复。
                    if not reply_is_meaningful(text):
                        self._log("忽略没内容的 OCR 残片（%s：%r）" % (who, text[:20]))
                        continue
                    self._record(who, text)
                    if who in self._reply_names():
                        self.got += 1
                        got_any = True
                        now = time.time()
                        if not first_at:
                            first_at = now
                        last_at = now
                        if who not in responders:
                            responders.append(who)
                        target_lines.append((who, text))
                        self._log("读到%s：%s" % (who, text))
            now = time.time()
            if got_any:
                missing = expected - set(responders)
                if len(expected) >= 2 and missing:
                    left_other = GROUP_WAIT_OTHER_SECONDS - (now - first_at)
                    if left_other > 0:
                        self.stop_evt.wait(max(0.05, min(REPLY_POLL_SECONDS, left_other,
                                                          max(0.05, deadline - now))))
                        continue
                break
            if self.stop_evt.wait(READ_GAP):
                break
        if not got_any:
            return "", []
        order = [n for n in ("花火", "火花") if n in responders]
        text = "\n".join("%s：%s" % (w, t) for w, t in target_lines)
        return text, order

    # ---------------- 主循环 ----------------
    def _run(self) -> None:
        ctx = {"hwnd": 0, "rect": None, "reason": "聊到这儿自然结束"}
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
            if ctx.get("rect") and self.said > 0 and not self._farewell_sent and self._want_farewell:
                try:
                    self._deliver_farewell(ctx.get("hwnd"), ctx["rect"], ctx["reason"])
                except Exception as exc:  # noqa: BLE001
                    self._log("结束语环节异常：%s" % exc)
            self._log("收工：发了 %d 句，读到%s %d 段（结束语%s）" % (
                getattr(self, "said", 0), self._target_label(), getattr(self, "got", 0),
                "已尝试发送" if self._farewell_sent else "未发送"))
            try:
                if LIFE_MEMORY is not None:
                    LIFE_MEMORY.clear_live("social")
            except Exception:  # noqa: BLE001
                pass

    def _run_session(self, ctx: dict) -> None:
        self.state = "running"
        self._log("开始：和%s聊天（最多 %d 轮）" % (self._target_label(), self.rounds))
        try:
            if LIFE_MEMORY is not None:
                LIFE_MEMORY.set_live("social", {
                    "active": True, "kind": "train_chat",
                    "name": "和%s聊天" % self._target_label(), "detail": "在《列车贪吃派对》"})
        except Exception:  # noqa: BLE001
            pass
        try:
            hwnd = TS.find_game_window()
            if not hwnd:
                raise RuntimeError("没找到《列车贪吃派对》窗口（Edge/Chrome 里要开着这一局）")
            rect = TS.rect_for(hwnd)
            if not rect:
                raise RuntimeError("拿不到《列车贪吃派对》的窗口位置")
            ctx["hwnd"], ctx["rect"] = hwnd, rect
            self._log("窗口 %s 客户区 %r" % (hex(hwnd), rect))
            TS.focus_game(hwnd)
            time.sleep(0.5)
            st = TS.input_status(hwnd, rect)
            ready_deadline = time.time() + READY_WAIT_SECONDS
            while not st.get("ok") and time.time() < ready_deadline and not self.stop_evt.is_set():
                self._log("聊天框还没空出来（可能有草稿/弹窗/回合中），再等等…")
                time.sleep(1.5)
                st = TS.input_status(hwnd, rect)
            if not st.get("ok"):
                raise RuntimeError("没找到空着的聊天输入框（先把输入框里的草稿发掉/删掉，或等弹窗、回合结束再说）")

            baseline = self._snapshot(hwnd, rect)
            self.known = list(baseline)
            self._log("开场读对话回顾 %d 条（旧话只当背景，不当作新消息回）" % len(baseline))

            line = self._ask_opener()
            if not line:
                line = random.choice(OPENERS.get(self.target, OPENERS[TARGET_NAME]))
            if not self._say(hwnd, rect, line, tag="开场"):
                raise RuntimeError("第一句没发出去")

            started = time.time()
            for i in range(self.rounds):
                if self.stop_evt.is_set():
                    ctx["reason"] = "收到停止"
                    break
                if (time.time() - started) > MAX_MINUTES * 60:
                    self._log("聊了 %d 分钟，太久了，收工" % MAX_MINUTES)
                    ctx["reason"] = "聊满%d分钟自动结束" % MAX_MINUTES
                    break
                reply, responders = self._wait_reply(hwnd, rect, WAIT_REPLY_SECONDS)
                if self.stop_evt.is_set():
                    ctx["reason"] = "收到停止"
                    break
                if not reply:
                    # 对方可能只是这阵子没被触发：轻轻补一句，再等一小会儿。
                    if self._nudges_sent < NUDGE_LIMIT:
                        self._nudges_sent += 1
                        line = self._ask_nudge()
                        if line and self._say(hwnd, rect, line, tag="追问"):
                            reply, responders = self._wait_reply(hwnd, rect, NUDGE_WAIT_SECONDS)
                    if not reply:
                        self._log("等不到%s的新消息，准备收工" % self._target_label())
                        ctx["reason"] = "%s没接话" % self._target_label()
                        break
                self._last_incoming_text = reply
                closing = any(w in reply for w in GOODBYE_WORDS)
                line, end = self._ask_reply(reply, closing=closing)
                if not line:
                    self._log("模型没给出话，收工")
                    ctx["reason"] = "模型没给出话"
                    break
                reply_label = "和".join(responders) or self._target_label()
                self._log("回%s：%s" % (reply_label, line))
                if not self._say(hwnd, rect, line, tag="回复", targets=responders):
                    ctx["reason"] = "回复没发出去"
                    break
                if end and (closing or (i + 1) >= MIN_END_ROUNDS):
                    self._log("她/我觉得聊到这儿正好（%s），收尾"
                              % ("%s道别了" % self._target_label() if closing else "模型标了收"))
                    ctx["reason"] = ("%s道别了" % self._target_label()) if closing else "她自己判断聊完了"
                    break
                if end:
                    self._log("模型想收，但才第 %d 个来回，再聊两句" % (i + 1))
                if self.stop_evt.is_set():
                    ctx["reason"] = "收到停止"
                    break
                time.sleep(0.08)

            if ctx.get("reason") == "聊到这儿自然结束":
                ctx["reason"] = "到达轮次上限%d轮" % self.rounds
            self.state = "done"
            self._log("聊完了：发了 %d 句，读到%s %d 段" % (self.said, self._target_label(), self.got))
        except Exception as exc:  # noqa: BLE001
            self.state = "error"
            self.last_error = str(exc)
            self._log("出错：%r" % exc)
            ctx["reason"] = "出错（%s）也先道别" % str(exc)[:40]
            self._status_bubble("和%s聊天没聊起来：%s" % (self._target_label(), str(exc)[:46]))

    def _deliver_farewell(self, hwnd, rect, reason: str = "结束") -> bool:
        """收尾统一出口：除非已经发过结束语，否则自然道一句再见。"""
        if self._farewell_sent or self.said <= 0 or not self._want_farewell:
            return False
        if not hwnd or not TS.find_game_window():
            self._log("游戏窗口不在了，结束语不发了")
            return False
        self._farewell_sent = True
        try:
            TS.focus_game(hwnd)
            time.sleep(0.35)
            line = self._ask_farewell()
            if not line:
                line = random.choice(FAREWELLS.get(self.target, FAREWELLS[TARGET_NAME]))
            self._log("结束语（%s）：%s" % (reason, line))
            ok = self._say(hwnd, rect, line, tag="结束语")
            self._log("结束语%s" % ("已发送" if ok else "没发出去"))
            return ok
        except Exception as exc:  # noqa: BLE001
            self._log("结束语没发出去：%s" % exc)
            return False
