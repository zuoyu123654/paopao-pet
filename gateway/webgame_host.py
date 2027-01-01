# -*- coding: utf-8 -*-
"""网页版棋牌宿主（2026-12-01）：本地 HTTP 服务 + Edge --app 无边框窗口。

为什么不用 pywebview：WebView2 的 evaluate_js 只能在 UI 线程调，后台线程调会
`CoreWebView2Controller ... UI thread` 然后 pywebview 疯狂重试刷屏；Windows 上
它还会 E_NOINTERFACE。改成更稳的等价方案：

- 本进程起一个 `http.server`（只监听 127.0.0.1），提供：
  GET  /api/state      当前局面
  POST /api/ready      开局/续局
  POST /api/hit        动作（选格/出牌/不要/叫地主/先手）
  POST /api/chat       聊天
  POST /api/selfreport 页面自检
- 用 Edge 的 `--app=` 打开（同一个 WebView2 内核，没有地址栏/标签页，就是个应用窗口）。
- Edge 退出 → 本进程退出。

用法：python webgame_host.py xq|ddz [--selfcheck]
"""
from __future__ import annotations

import json
import os
import queue
import random
import re
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BASE = os.path.dirname(os.path.abspath(__file__))
MEMORY_DIR = r"D:\app1\paopao_memory"
try:
    if MEMORY_DIR not in sys.path:
        sys.path.insert(0, MEMORY_DIR)
    import hub as LIFE_MEMORY
except Exception as _memory_exc:  # noqa: BLE001
    LIFE_MEMORY = None
    _MEMORY_IMPORT_ERROR = _memory_exc
from roomfs import ROOM_DIR, STATE_DIR
from speech_text import strip_emoji, has_speakable
WEB = os.path.join(BASE, "webgames")
SAVES = os.path.join(BASE, "text_game_saves.json")
GATEWAY = "http://127.0.0.1:9888"
PET_CMD = r"D:\app1\paopao_pet\cmd.jsonl"
EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
PROFILE = os.path.join(BASE, "webgames", "_edge_profile")   # 会被改成本次专用（见 _launch_edge）

import xq   # noqa: E402
import ddz  # noqa: E402
import battle_story as BST   # noqa: E402
import boardgames as BG   # noqa: E402
import cooproom            # noqa: E402
import battler as BT       # noqa: E402
import textgames as TG     # noqa: E402
import pictionary as PT    # noqa: E402
import monopoly as MP      # noqa: E402
from minigames import MiniGames   # noqa: E402
from uno import Uno       # noqa: E402
import sing_music          # noqa: E402  2026-12-28 小游戏「唱歌」：歌库 / 学歌 / 桌宠同步


FAST = os.environ.get("PAOPAO_WEBGAME_FAST") == "1"

ACH_FILE = os.path.join(BASE, "game_achievements.json")
ACHIEVEMENTS = (
    ("first", "初次登场", "第一次和她玩小游戏"),
    ("shop2", "铁皮棚传奇", "小卖部做到第 2 阶段"),
    ("shop3", "便利店之王", "小卖部做到第 3 阶段"),
    ("shop4", "连锁老板", "小卖部做到第 4 阶段"),
    ("detective", "名侦探搭档", "侦探搭档里指认了凶手"),
    ("novel10", "长篇小说家", "小说写到第 10 轮"),
    ("regular", "老顾客", "有一局玩到 10 轮以上"),
    ("allround", "样样都会", "玩过 6 种不同的游戏"),
    ("bt_first", "初次并肩", "第一次和泡泡一起打怪"),
    ("bt_round", "通一轮", "合作打怪通关 1 轮"),
    ("bt_boss", "屠龙者", "BOSS 挑战打掉 20 层"),
    ("bt_codex", "博物学家", "图鉴解锁 10 种怪"),
)
ALL_GAMES = ("xq", "ddz", "ttt", "gomoku", "fish", "uno", "coop", "draw", "monopoly", "shop", "detective",
             "escape", "trial", "loop", "ace", "agent", "novel", "idiom", "story",
             "turtle", "rps", "guess", "battle", "chat")


def _game_name(kind: str) -> str:
    if kind == "bossrun":
        return "BOSS挑战"
    for _cat, items in CATALOG:
        for key, name in items:
            if key == kind:
                return name
    for _aid, name, _desc in ACHIEVEMENTS:
        if _aid == kind:
            return name
    return kind or "小游戏"


# 旧固定成就没有存 game：按 id 猜回具体游戏，别在成就页显示「小游戏」
_LEGACY_GAME = {
    "bt_first": ("battle", "合作打怪"),
    "bt_round": ("battle", "合作打怪"),
    "bt_boss": ("bossrun", "BOSS挑战"),
    "bt_codex": ("battle", "合作打怪"),
    "shop2": ("shop", "小卖部经营"),
    "shop3": ("shop", "小卖部经营"),
    "shop4": ("shop", "小卖部经营"),
    "detective": ("detective", "侦探搭档"),
    "novel10": ("novel", "小说"),
    "regular": ("", "多个小游戏"),
    "allround": ("", "多种小游戏"),
    "first": ("", "第一个小游戏"),
}


def _legacy_game(aid: str) -> tuple[str, str]:
    return _LEGACY_GAME.get(str(aid), ("", "小游戏"))


def _load_ach() -> dict:
    try:
        with open(ACH_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            data = {}
    except (OSError, ValueError):
        data = {}
    data.setdefault("earned", {})
    data.setdefault("kinds", [])
    if not isinstance(data.get("records"), list):
        data["records"] = []
    data.setdefault("records", [])
    # 旧版「固定成就」里有她起过名字的（first / allround），迁进新记录；
    # 纯字符串时间的老记录也补成记录，但游戏名要尽量落到具体游戏。
    if not data["records"]:
        meta_map = {aid: (name, desc) for aid, name, desc in ACHIEVEMENTS}
        for aid, rec in (data.get("earned") or {}).items():
            if isinstance(rec, dict) and rec.get("title"):
                g = str(rec.get("game") or "")
                gname = str(rec.get("game_name") or "")
                if gname in ("", "小游戏"):
                    lg, lg_name = _legacy_game(aid)
                    g = g or lg
                    gname = _game_name(g) if g else lg_name
                data["records"].append({
                    "id": "legacy_" + aid,
                    "at": str(rec.get("at") or ""),
                    "game": g,
                    "game_name": gname or "小游戏",
                    "title": rec.get("title") or aid,
                    "content": rec.get("content") or "",
                    "ai": bool(rec.get("ai")),
                    "detail": "",
                    "pending": False,
                })
            elif aid in meta_map:
                name, desc = meta_map[aid]
                lg, lg_name = _legacy_game(aid)
                data["records"].append({
                    "id": "legacy_" + aid,
                    "at": str(rec or ""),
                    "game": lg,
                    "game_name": lg_name,
                    "title": name,
                    "content": desc,
                    "ai": True,
                    "detail": "",
                    "pending": False,
                })
    # 已经落盘的旧记录里，把「小游戏」补成具体游戏名
    for r in data["records"]:
        if not isinstance(r, dict):
            continue
        if str(r.get("game_name") or "") in ("", "小游戏"):
            aid = str(r.get("id") or "").replace("legacy_", "")
            lg, lg_name = _legacy_game(aid)
            g = str(r.get("game") or "") or lg
            r["game"] = g
            r["game_name"] = (_game_name(g) if g else lg_name) or "小游戏"
    data["records"].sort(key=lambda r: str(r.get("at") or ""), reverse=True)
    return data


def _save_ach(data: dict) -> None:
    try:
        tmp = ACH_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, ACH_FILE)
    except OSError:
        pass


def _ach_public(rec: dict) -> dict:
    return {
        "id": rec.get("id", ""),
        "at": rec.get("at", ""),
        "game": rec.get("game", ""),
        "game_name": rec.get("game_name", ""),
        "title": rec.get("title") or "一局回忆",
        "content": rec.get("content") or "",
        "ai": bool(rec.get("ai")),
        "pending": bool(rec.get("pending")),
    }


def _name_achievement(rid: str, detail: str, game: str, force: bool = False) -> None:
    """让她给这一局起一个尽量不重复的成就名 + 写解释。失败就保留兜底。"""
    data = _load_ach()
    rec = next((x for x in data.get("records", []) if x.get("id") == rid), None)
    if not rec or (rec.get("ai") and not force):
        return
    prev = [str(x.get("title") or "") for x in data.get("records", [])
            if x.get("id") != rid][-18:]
    prompt = (
        "你是桌宠泡泡。老大刚在「%s」里和你玩完一局。\n"
        "这局发生的事（包含结果、过程记录和她这局说过的话）：%s\n"
        "成就名和解释要结合这局的过程或她说过的话，不要只复述谁赢谁输/比分；"
        "挑这局真正发生过的一个具体瞬间或她的一句有意思的话。\n"
        "给这次经历起一个成就名（6~12 字，用你自己的口吻，可以傲娇/俏皮；"
        "不要和这些旧成就重名：%s），再写一句成就解释"
        "（说清这是什么成就、为什么叫这个名字，80 字内，第一人称）。\n"
        "只回一个 JSON，别的字一个都不要：\n"
        '{"title":"成就名","content":"成就解释"}'
        % (_game_name(game), detail, "、".join(x for x in prev if x) or "（还没有）")
    )
    try:
        text = ask_line(prompt, timeout=25)
        m = re.search(r"\{.*\}", text or "", re.S)
        if not m:
            return
        got = json.loads(m.group(0))
        title = str(got.get("title") or "").strip()[:20]
        content = str(got.get("content") or "").strip()[:100]
        if not title:
            return
        data = _load_ach()
        rec = next((x for x in data.get("records", []) if x.get("id") == rid), None)
        if not rec:
            return
        rec["title"] = title
        rec["content"] = content or rec.get("content", "")
        rec["ai"] = True
        rec["pending"] = False
        _save_ach(data)
        log("成就起名：%s → %s" % (rid, title))
    except Exception as exc:  # noqa: BLE001
        log("成就起名失败：%r" % exc)


def _make_achievement(game: str, detail: str, fallback_title: str = "") -> dict:
    """每局结束写一条实际记录（先兜底，名字后台让她起）。"""
    data = _load_ach()
    now = time.strftime("%Y-%m-%dT%H:%M:%S")
    rid = "ach_%s_%d" % (time.strftime("%Y%m%d%H%M%S"), random.randint(100, 999))
    gname = _game_name(game)
    rec = {
        "id": rid,
        "at": now,
        "game": game,
        "game_name": gname,
        "title": fallback_title or ("「%s」这一局" % gname),
        "content": (detail or "")[:100],
        "ai": False,
        "pending": True,
        "detail": detail or "",
    }
    data.setdefault("records", []).append(rec)
    _save_ach(data)
    try:
        threading.Thread(target=_name_achievement, args=(rid, detail or "", game),
                         daemon=True, name="ach-name").start()
    except Exception:  # noqa: BLE001
        pass
    return _ach_public(rec)


def award(ach_id: str) -> bool:
    """旧接口：只记录固定成就，给老代码兜底；新成就走 _make_achievement。"""
    data = _load_ach()
    if ach_id in data["earned"]:
        return False
    data["earned"][ach_id] = time.strftime("%Y-%m-%d %H:%M")
    _save_ach(data)
    return True


def note_kind(kind: str) -> None:
    data = _load_ach()
    kinds = data.get("kinds") or []
    if kind and kind not in kinds:
        kinds.append(kind)
        data["kinds"] = kinds
        _save_ach(data)
    if len(kinds) >= 6:
        award("allround")



PLACEHOLDER = {
    "xq": "跟她说说棋 / 让她让让…",
    "ddz": "也可以打字：出对3 / 不要 / 提示",
    "ttt": "点格子，或者直接说话",
    "gomoku": "点交叉点，或者直接说话",
    "fish": "要哪张？比如 3 / 想要A",
    "uno": "出哪张？红5 / 摸一张",
    "coop": "报数、说线索、问问她那边的数",
    "draw": "提示直接打字也行：是动物 / 就是鲸鱼",
    "monopoly": "掷骰子、买地、盖房，也能跟她说说话",
}

GAME_RULES = {
    "monopoly": (
        "四个人，32 格，起点发 1200，路过起点 +200。\n"
        "1. 掷骰子走格子；停在没人要的地上可以买（钱够的话）。\n"
        "2. 停在自己的地上可以盖房子：空地 → 小屋 → 洋房 → 大厦，租金一级比一级狠。\n"
        "3. 停在别人的地上要交租；要是整条街都是他的、又没盖房，租金翻倍。\n"
        "4. 机会 / 命运各 12 张，可能送钱也可能把你关进去。\n"
        "5. 所得税交现金的 10%（至少 100）。\n"
        "6. 现金付不出来先卖地，还不够就破产出局；只剩一家、或者打满 20 轮按总资产排名。\n"
        "轮到泡泡时她自己拿主意，也会说出来。"
    ),
    "chat": (
        "就是跟她聊天：下面打字、或者按住说话，发出去她会回。\n"
        "表情 / 图片 / 文件 / 视频还在做，先用文字。"
    ),
    "draw": (
        "三题，你和泡泡轮流画。\n"
        "1. 你先画：她猜。猜错可以给她提示，最多 3 次。\n"
        "2. 提示随你写，直接说答案她也听得懂；写在下面聊天框里也算提示。\n"
        "3. 点「让她画一张」换她画你猜；她给的提示只讲特征，不报字。\n"
        "4. 猜中计分，三题结束看总分。"
    ),
}

BT_SAVE = os.path.join(BASE, "bt_save.json")


# ---------- 对话窗口：分段发的「说完没」判定（照陪伴插件那套） ----------
LEAD_INS = ("我跟你说", "我跟你讲", "和你说个事", "跟你说个事", "我想说",
            "对了", "那个", "话说", "是这样", "我想问", "我问一下")
SHORT_COMPLETE = ("行", "好", "嗯", "在", "在吗", "好的", "可以", "对", "是", "不是",
                  "哈哈", "嘿嘿", "好呀", "行吧", "睡了", "吃了", "没事", "收到", "嗯呢")
PARTICLES = ("吗", "呢", "吧", "了", "啊", "呀", "哦", "嘛", "么")
COMPLETE_MIN_CHARS = 20
TINY_CHARS = 6


def _visible_chars(text: str) -> int:
    return sum(1 for ch in str(text or "") if not ch.isspace())


def _ends_complete(text: str) -> bool:
    t = str(text or "").strip()
    return bool(t) and (t[-1] in "。！？!?~～" or "\n" in t)


def _ends_incomplete(text: str) -> bool:
    t = str(text or "").strip()
    return bool(t) and t[-1] in "，、；：…—"


def _is_lead_in(text: str) -> bool:
    raw = str(text or "").strip().strip("，。！？~～")
    if not raw:
        return False
    for lead in LEAD_INS:
        if raw == lead or raw.endswith(lead):
            return True
        if raw.startswith(lead) and len(raw) <= len(lead) + 5:
            return True
    return False


def quiet_seconds(text: str, lo: float = 2.5, hi: float = 20.0) -> float:
    """这一条之后还要等多久（秒）。"""
    n = _visible_chars(text)
    raw = str(text or "").strip()
    bare = raw.strip("，。！？~～…")
    if _ends_complete(text) or n >= COMPLETE_MIN_CHARS:
        return 0.6
    if _is_lead_in(text):
        return hi
    if _ends_incomplete(text):
        return hi
    if n <= 8 and (bare in SHORT_COMPLETE or bare.endswith(PARTICLES)):
        return min(hi, max(1.2, lo * 0.5))
    if n <= TINY_CHARS and not any(ch in raw for ch in "，。！？.!?"):
        return min(hi, max(10.0, lo * 4.0))
    ratio = min(1.0, n / float(COMPLETE_MIN_CHARS))
    quiet = hi - (hi - max(lo, 8.0)) * ratio
    return min(hi, max(8.0, quiet))


def _bt_load_save() -> dict:
    try:
        with open(BT_SAVE, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _bt_write_save(d: dict) -> None:
    try:
        with open(BT_SAVE, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=1)
    except OSError:
        pass


SAVE_WEB = os.path.join(BASE, "web_saves.json")


def _load_web_saves() -> dict:
    try:
        with open(SAVE_WEB, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _write_web_saves(data: dict) -> None:
    try:
        tmp = SAVE_WEB + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, SAVE_WEB)
    except OSError:
        pass


def _apng_play_once(raw: bytes) -> bytes:
    """把 APNG 的 acTL.num_plays 改成 1（只播一遍绘画过程），并重算该块 CRC。"""
    if len(raw) < 20 or raw[:8] != b"\x89PNG\r\n\x1a\n":
        return raw
    b = bytearray(raw)
    pos = 8
    n = len(b)
    import zlib
    while pos + 12 <= n:
        length = int.from_bytes(b[pos:pos + 4], "big")
        typ = bytes(b[pos + 4:pos + 8])
        if typ == b"acTL" and length >= 8 and pos + 20 <= n:
            # length(4) type(4) num_frames(4) num_plays(4) crc(4)
            b[pos + 12:pos + 16] = (1).to_bytes(4, "big")
            crc = zlib.crc32(bytes(b[pos + 4:pos + 8 + length])) & 0xffffffff
            b[pos + 16:pos + 20] = crc.to_bytes(4, "big")
            return bytes(b)
        pos += 12 + length
    return raw


CATALOG = [
    ("通用", [("ach", "成就"), ("random", "随机游戏"), ("chat", "对话窗口"), ("sing", "唱歌")]),
    ("棋牌", [("xq", "象棋"), ("ddz", "斗地主"), ("ttt", "井字棋"), ("gomoku", "五子棋"),
             ("fish", "钓鱼"), ("uno", "UNO"), ("monopoly", "大富翁")]),
    ("一起玩", [("battle", "合作打怪"), ("coop", "双人密室"),
                           ("draw", "你画我猜"), ("shop", "小卖部经营"), ("detective", "侦探搭档")]),
    ("文字游戏", [("escape", "文字密室"), ("trial", "荒诞审判"), ("loop", "时间循环"),
                  ("ace", "逆转裁判"), ("story", "故事接龙"),
                  ("turtle", "海龟汤"), ("agent", "带人"), ("novel", "小说")]),
    ("简单", [("rps", "猜拳"), ("guess", "猜数字"), ("idiom", "成语接龙")]),
]

OPTION_HEAD = "【选项】"
OPTION_COUNT = 4


def _split_options(reply: str):
    text = str(reply or "").replace("\r", "")
    opts, kept = [], []
    for line in text.splitlines():
        m = re.match(r"\s*(?:[A-Da-d]|[1-4１-４])\s*[.、:：)）]\s*(.+)", line)
        if m and len(opts) < OPTION_COUNT:
            val = m.group(1).strip().strip("。；;，,")
            if val:
                opts.append(val)
                continue
        kept.append(line)
    body = "\n".join(kept).replace(OPTION_HEAD, "").strip()
    if len(opts) < 2:
        return str(text).strip(), []
    return (body or str(text).strip()), opts


_PIECE_RE = re.compile(r"[車馬砲炮兵卒相仕士象帥將]")


def wrong_piece(line: str, moved: str) -> bool:
    """她说到的棋子和她刚走的不是同一个 → True。"""
    if not moved:
        return False
    mentioned = set(_PIECE_RE.findall(line or ""))
    if not mentioned:
        return False
    same = {c for c in mentioned if c == moved}
    # 炮/砲 是同一个子
    if moved in ("炮", "砲"):
        same = {c for c in mentioned if c in ("炮", "砲")}
    return not same


def delay(a: float, b: float) -> None:
    time.sleep(0.05 if FAST else random.uniform(a, b))


def log(msg: str) -> None:
    try:
        print("[webgame] %s" % msg, flush=True)
    except Exception:  # noqa: BLE001
        pass


def _post(url: str, payload: dict, timeout: float = 10.0) -> dict:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", "replace") or "{}")


def _pet_cmd(payload: dict) -> None:
    """往桌宠命令通道追加一条短指令（O_APPEND 写一行，和网关的写方互不覆盖）。"""
    try:
        line = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
        fd = os.open(PET_CMD, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o666)
        try:
            os.write(fd, line)
        finally:
            os.close(fd)
    except Exception as exc:  # noqa: BLE001
        log("气泡指令没送成：%s" % exc)


def say(text: str, bubble: bool = True) -> bool:
    """让网关 TTS 念一句；返回 False 表示没接上（调用方可以退到浏览器语音）。"""
    text = str(text or "").strip()
    if not text:
        return False
    try:
        data = _post(GATEWAY + "/say", {"text": text[:300], "bubble": bool(bubble)}, timeout=8)
        return bool((data or {}).get("ok"))
    except Exception as exc:  # noqa: BLE001
        log("speak 失败：%s" % exc)
        return False


# 全局语音锁：换游戏/新 Game 实例时，旧实例的嘴也不能和新实例重叠。
SPEECH_LOCK = threading.Lock()


def ask_line(fact: str, fallback: str = "", timeout: float = 25.0,
             temperature: float = 0.95, max_tokens: int = 260) -> str:
    try:
        data = _post(GATEWAY + "/v1/chat/completions", {
            "model": "deepseek-flash", "stream": False, "no_context": True,
            "no_speak": True, "no_local": True, "game": True,
            "max_tokens": max_tokens, "temperature": temperature,
            "messages": [{"role": "user", "content": fact}],
        }, timeout=timeout)
        line = ((data.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
        line = str(line).strip().strip("“”\"'")
        # 别因为超长就整句丢掉（以前 60 字上限会把长回复打成空，界面就显示
        # 「没接上话」）。聊天那里只取第一句；这里保留全文，mood JSON 还要用。
        if line.startswith("```"):
            line = line.strip("`")
            line = line.replace("json", "", 1).strip()
        if 1 <= len(line) <= 400:
            return line
    except Exception as exc:  # noqa: BLE001
        log("问局势失败：%s" % exc)
    return fallback


def _load_saves() -> dict:
    try:
        with open(SAVES, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _write_saves(data: dict) -> None:
    try:
        tmp = SAVES + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, SAVES)
    except OSError:
        pass


class Game:
    """两种游戏共用的一层：状态、动作、存档、她说话。"""

    def __init__(self, kind: str):
        self.kind = kind
        self._xq_end_said = False
        self.line = ""
        self._sfx: list[str] = []
        self._sayref = ""
        self.mute = False       # True = 她不出声（裁判音/音效不受影响）
        self._speak_lock = threading.Lock()
        self._speech_q: queue.Queue = queue.Queue()
        threading.Thread(target=self._speech_worker, daemon=True, name="game-speech").start()
        self._voice: list[str] = []
        self._event_id = 0
        self._event: dict = {}
        self.xq = None
        self.dd = None
        self.her_side = "b"
        self.seq = 0
        self.state: dict = {}
        self.said: list[str] = []
        self.speech_log: list[str] = []     # 她这局说过的全部话（新→旧给界面）
        self._last_push_line = ""
        self.last_req = time.time()
        self._ddz_busy = False
        self._ddz_bid_busy = False
        self._event_queue: list[dict] = []
        self._last_say = 0.0
        self._bt_end_recorded = False
        self._bt_pending_say = None
        self._ach_done = False
        self._last_ach = None
        self._ach_last_id = ""
        self._random_pick = ""
        self._coop_ask_busy = False
        self._coop_ask_at = 0.0
        self.mercy = False
        self._xq_his_move = ""
        self._xq_undo_left = 3      # 一局三次悔棋
        self._xq_lock = threading.Lock()
        self._xq_log: list[str] = []
        self.her_right = True
        self.mg = None
        self.coop = None
        self.draw = None
        self._draw_image = ""
        self.mono = None
        self._mono_busy = False
        self.bt = None
        self.msgs: list[dict] = []
        self.tg_log: list[dict] = []
        self.tg_opts: list[str] = []
        self.tg_busy = False
        self.novel: dict = {}
        self.fish = None
        self.uno = None
        self.last_u = -1
        self.last_a = -1
        self._thinking = False

    # ---------- 状态 ----------
    def push(self, st: dict) -> dict:
        if st.get("game") == "ddz":
            st["her_right"] = self.her_right
            st["her_role"] = ("landlord" if self.dd and self.dd.landlord == 1
                              else "farmer" if self.dd else "")
            st["landlord_seat"] = self.dd.landlord if self.dd else -1
        if self.line:
            st["line"] = self.line
            if self.line != self._last_push_line:
                self._last_push_line = self.line
                self.speech_log.append(self.line)
                if len(self.speech_log) > 400:
                    del self.speech_log[:-400]
        # 事件队列：一次轮询可能跨过好几个事件（叫地主/抢地主连着来），
        # 以前只留最后一个，语音就丢了。现在按 id 全部交给页面。
        if self._sfx or self._voice or self._sayref:
            self._event_id += 1
            ev = {"id": self._event_id,
                  "sfx": list(self._sfx),
                  "voice": list(self._voice),
                  "sayref": self._sayref}
            self._event = ev
            self._event_queue.append(ev)
            if len(self._event_queue) > 60:
                del self._event_queue[:-60]
            self._sfx = []
            self._voice = []
            self._sayref = ""
        if self._event:
            st["event"] = self._event
        if self._event_queue:
            st["events"] = list(self._event_queue[-40:])
        st["speech"] = list(reversed(self.speech_log[-300:]))
        if self._last_ach:
            st["achievement"] = self._last_ach

        gk = st.get("game")
        if gk in TG.RULES:
            st["rules"] = TG.RULES.get(gk, "")
        if gk in GAME_RULES:
            st["rules"] = GAME_RULES[gk]
        if st.get("game") == "xq":
            st["player_side"] = "r" if self.her_side == "b" else "b"
            st["undo_left"] = self._xq_undo_left
            st["log"] = self._xq_log[-14:]
        self.seq += 1
        st = dict(st)
        if isinstance(st.get("board"), list):
            st["board"] = list(st["board"])
        st["muted"] = self.mute
        st["placeholder"] = PLACEHOLDER.get(st.get("game"), "跟她说说话 / 让她让让…")
        st["seq"] = self.seq
        self.state = st
        if self.kind in ALL_GAMES and self.kind != "battle" and st.get("phase") != "resume":
            try:
                self._save_now()
            except Exception:  # noqa: BLE001
                pass
        return st

    def _memory_game_state(self) -> None:
        """记下“开始/离开哪个小游戏”，并给聊天里的【此刻】维护当前游戏。"""
        if LIFE_MEMORY is None:
            return
        try:
            kind = str(self.kind or "")
            # 不靠 ALL_GAMES 白名单：以后加新小游戏，只要不是大厅/成就/随机/聊天，就自动按游戏记。
            playable = bool(kind) and kind not in ("home", "ach", "random", "chat")
            prev = LIFE_MEMORY.get_live("game")
            prev_active = bool(prev.get("active") and (prev.get("kind") or prev.get("name")))
            if prev_active and (not playable or str(prev.get("kind") or "") != kind):
                pname = str(prev.get("name") or prev.get("kind") or "小游戏")
                LIFE_MEMORY.record_activity(
                    "game_end", "离开了小游戏《%s》" % pname, channel="webgame",
                    source="self", importance=0.45, refs={"game": prev.get("kind") or ""})
            if playable:
                name = _game_name(kind)
                LIFE_MEMORY.record_activity(
                    "game_start", "开始玩小游戏《%s》" % name, channel="webgame",
                    source="self", importance=0.55, refs={"game": kind},
                    dedupe_key="game_start:" + kind, dedupe_seconds=5)
                LIFE_MEMORY.set_live("game", {"active": True, "kind": kind, "name": name})
            else:
                LIFE_MEMORY.clear_live("game")
        except Exception as exc:  # noqa: BLE001
            log("统一记忆记小游戏状态失败：%r" % exc)

    def new(self) -> dict:
        self.speech_log = []
        self._last_push_line = ""
        self.line = ""
        self._ach_done = False
        self._last_ach = None
        self._memory_game_state()
        self._tg_turn_id = int(getattr(self, "_tg_turn_id", 0)) + 1
        self.tg_busy = False
        self._coop_ask_busy = False
        self._coop_ask_at = 0.0
        if self.kind == "battle":
            return self._bt_new()
        if self.kind in ("home", ""):
            return self.push({"game": "home", "catalog": CATALOG})
        if self.kind == "sing":
            # 唱歌界面完全由前端 #singui 负责（歌库/播放/同步都走 /api/music/*）；
            # 这里只给它一个进入小游戏的状态。sing 不进 ALL_GAMES，所以不会存档/弹“上次那局还在”。
            return self.push({"game": "sing", "hint": "🎵 选一首，本鲸鱼娘陪你一起唱"})
        if self.kind == "random":
            return self._random_state()
        if self.kind == "ach":
            data = _load_ach()
            records = [_ach_public(r) for r in data.get("records", [])]
            records.sort(key=lambda r: str(r.get("at") or ""), reverse=True)
            # 老记录没有名字的，打开页面时补一下（一次最多两条，别卡）
            pending = [r for r in data.get("records", []) if not r.get("ai")]
            for rec in pending[:2]:
                try:
                    threading.Thread(target=_name_achievement,
                                     args=(rec.get("id"), rec.get("detail") or "",
                                           rec.get("game") or ""),
                                     daemon=True, name="ach-rename").start()
                except Exception:  # noqa: BLE001
                    pass
            return self.push({"game": "ach", "records": records,
                              "kinds": len(data.get("kinds") or []),
                              "total": len(records)})
        if self.kind == "rps":
            self.rps_score = [0, 0]
            self.rps_done = False
            self.tg_her_tip = ""
            self.tg_status = ""
            self.tg_log = [{"who": "her", "text": "三局两胜。直接点，别磨蹭——出什么？"}]
            self.tg_opts = ["石头", "剪刀", "布"]
            self._tg_push({"game": "rps", "log": list(self.tg_log),
                           "options": list(self.tg_opts), "thinking": False,
                           "hint": "出石头 / 剪刀 / 布"})
            return self.state
        if self.kind in TG.TEXT_KINDS or self.kind in ("rps", "guess"):
            self.tg_log = []
            self.tg_opts = []
            self.tg_her_tip = ""
            self.tg_status = ""
            system = TG.TEXT_SYSTEM.get(self.kind)
            if self.kind == "agent":
                # 大概率老大带她，小概率她带老大
                self._agent_i_lead = random.random() < 0.8
                if not self._agent_i_lead:
                    system = TG.TEXT_SYSTEM_AGENT_REVERSE
            if not system:
                system = ("你们在玩%s。你是桌宠泡泡，嘴硬心软。%s" %
                          (TG.RULES.get(self.kind, self.kind), TG.RULE_EGO + TG.RULE_TRIM))
            self.msgs = [{"role": "system", "content": system}]
            if self.kind == "novel":
                # 2026-12-26：开头两种主动方式（自己写 / 给设定），不让模型先自己出题了
                self.novel = {"stage": "choose", "mode": "", "opening": "", "setting": ""}
                self.tg_log = [{"who": "her", "kind": "novel_intro",
                                "text": "这次想写小说？开头你来定：可以把开头或设定交给我，"
                                        "也可以还按原来的玩法——我先出类型和角色题，你选完我再写。"}]
                self.msgs[0]["content"] = TG.NOVEL_SYSTEM_ACTIVE
                self._tg_push({"game": "novel", "log": list(self.tg_log), "options": [],
                               "thinking": False, "hint": "选一种开头方式"})
                return self.state
            self._tg_push({"game": self.kind, "log": [], "options": [], "thinking": True,
                           "hint": (TG.RULES.get(self.kind, "")[:60])})
            self._tg_turn("（开始吧）")
            return self.state
        if self.kind == "coop":
            self.coop = cooproom.CoopRoom()
            self.line = ""
            st = self.coop.state()
            self.push(st)
            self._coop_her_intro()
            return self.state
        if self.kind == "draw":
            self.draw = PT.Pictionary()
            self.draw.start()
            self._draw_image = ""
            self.line = ""
            return self.push(self._draw_state())
        if self.kind == "chat":
            self.chat_msgs = self._chat_load()
            self.line = ("回来了，接着聊。" if self.chat_msgs else "来了啊。想聊什么？")
            return self.push(self._chat_state())
        if self.kind == "monopoly":
            self._mono_clear_save()
            self.mono = MP.Monopoly()
            self._mono_busy = False
            if self.mono.turn == 0:
                self.line = "大富翁啊，我最会买地了。掷到就买，别客气。"
            else:
                self.line = "先手是%s，那我就等着收租了。" % MP.SEATS[self.mono.turn]["name"]
            st = self.push(self._mono_state())
            if self.mono.turn != 0:            # 先手不是玩家：先让 AI 走起来
                threading.Thread(target=self._mono_drive_later, daemon=True,
                                 name="mono-kick").start()
            return st
        if self.kind in ("ttt", "gomoku"):
            self.mg = MiniGames(None)
            self.mg.board.defer = True
            self.mg.handle("井字棋" if self.kind == "ttt" else "五子棋")
            self.last_u = self.last_a = -1
            self._bd_phase = "choose_first"
            self.line = ""
            st = self._bd_state(hint="选先手：随机 / 你先 / 她先")
            st["phase"] = "choose_first"
            return self.push(st)
        if self.kind == "fish":
            self.fish = BG.GoFish()
            self.fish.start()
            self.line = ""
            st = self._fish_state(hint="选先手：随机 / 你先 / 她先")
            st["phase"] = "choose_first"
            return self.push(st)
        if self.kind == "uno":
            self.uno = Uno()
            self.uno.start()
            self.line = ""
            st = self._uno_state(hint="选先手：随机 / 你先 / 她先")
            st["phase"] = "choose_first"
            return self.push(st)
        if self.kind == "xq":
            self.xq = xq.Xiangqi()
            self.her_side = "b"
            self.mercy = bool(getattr(self, "_mercy_next", False))
            self._mercy_next = False
            self._xq_his_move = ""
            self._xq_end_said = False
            self._xq_log = []
            self.line = ""
            self._xq_save()
            st = self.xq.to_state(hint="选先手：随机 / 你先 / 她先")
            st["phase"] = "choose_first"
            return self.push(st)
        self.dd = ddz.Doudizhu()
        self.dd.start()
        self._ddz_save()
        st = self.push(self.dd.to_state(0, hint=self.dd.hint))
        self._ddz_auto_bid()
        return st

    def _open_kind(self, new_kind: str) -> dict:
        if self.kind == "sing" and new_kind != "sing":
            try:
                sing_music.stop_owned()
            except Exception:  # noqa: BLE001
                pass
        self.kind = new_kind
        self.line = ""
        if new_kind in ALL_GAMES:
            note_kind(new_kind)
            award("first")
        saved = _load_web_saves().get(new_kind)
        if new_kind in ALL_GAMES and new_kind != "battle" and saved:
            return self.push({"game": new_kind, "phase": "resume",
                              "saved_at": saved.get("_at", ""),
                              "hint": "上次那局还留着"})
        return self.new()

    # ---------- 对话窗口 ----------
    def _ident_path(self) -> str:
        return os.path.join(self._chat_home(), "身份.json")

    def _ident(self) -> dict:
        """{"you": {name, avatar}, "her": {name, avatar}}"""
        base = {"you": {"name": "你", "avatar": ""},
                "her": {"name": "泡泡", "avatar": ""}}
        try:
            with open(self._ident_path(), "r", encoding="utf-8") as f:
                data = json.load(f) or {}
        except (OSError, ValueError):
            data = {}
        for k in ("you", "her"):
            src = data.get(k) or {}
            if src.get("name"):
                base[k]["name"] = str(src["name"])[:12]
            if src.get("avatar"):
                base[k]["avatar"] = str(src["avatar"])
        return base

    def _ident_save(self, data: dict) -> None:
        try:
            with open(self._ident_path(), "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=1)
        except OSError:
            pass

    def _chat_home(self) -> str:
        base = ROOM_DIR
        try:
            os.makedirs(base, exist_ok=True)
        except OSError:
            pass
        return base

    def _emoji_dir(self) -> str:
        d = os.path.join(self._chat_home(), "表情包")
        try:
            os.makedirs(d, exist_ok=True)
        except OSError:
            pass
        return d

    def _emoji_index(self) -> dict:
        p = os.path.join(self._emoji_dir(), "表情包.json")
        try:
            with open(p, "r", encoding="utf-8") as f:
                return json.load(f) or {}
        except (OSError, ValueError):
            return {}

    def _emoji_save_index(self, idx: dict) -> None:
        try:
            with open(os.path.join(self._emoji_dir(), "表情包.json"), "w",
                      encoding="utf-8") as f:
                json.dump(idx, f, ensure_ascii=False, indent=1)
        except OSError:
            pass

    def _mine_list(self, series: str = "") -> list:
        """我的表情（可按系列过滤）。"""
        d = self._mine()
        out = []
        for fn, meta in d["files"].items():
            if series and meta.get("series") != series:
                continue
            if not os.path.isfile(os.path.join(self._emoji_dir(), fn)):
                continue
            out.append({"file": fn, "name": meta.get("name") or fn,
                        "desc": meta.get("desc") or "",
                        "series": meta.get("series") or "默认",
                        "owner": "me",
                        "url": "/api/emoji?f=" + urllib.parse.quote(fn)})
        return out

    def _emoji_list(self, limit: int = 200) -> list:
        """[{file, name, url}]，按名字表里的 _order 排；没登记过的排最后。"""
        idx = self._emoji_index()
        order = [x for x in (idx.get("_order") or []) if isinstance(x, str)]
        try:
            files = [f for f in os.listdir(self._emoji_dir())
                     if not f.startswith(".") and not f.endswith(".json")
                     and os.path.isfile(os.path.join(self._emoji_dir(), f))]
        except OSError:
            return []
        pool = sorted(files)
        out = []
        for fn in order:
            if fn in files:
                out.append(fn)
        for fn in pool:
            if fn not in out:
                out.append(fn)
        owner = idx.get("_owner") or {}
        return [{"file": fn, "name": idx.get(fn) or os.path.splitext(fn)[0],
                 "owner": owner.get(fn) or ("her" if fn.startswith("ds_") else "me"),
                 "url": "/api/emoji?f=" + urllib.parse.quote(fn)}
                for fn in (out[:limit] if limit > 0 else out)]

    def _emoji_add_one(self, name: str, data_b64: str, label: str = "",
                       owner: str = "me", auto_cat: bool = True) -> str:
        """存一张表情：落盘 + 起名 + （可选）自动识图归类。返回文件名。"""
        path = self._upload_save(name or "表情.png", data_b64)
        if not path:
            return ""
        ext = os.path.splitext(path)[1].lower()
        if ext not in (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"):
            try:
                os.remove(path)
            except OSError:
                pass
            return ""
        fn = os.path.basename(path)
        dst = os.path.join(self._emoji_dir(), fn)
        n = 1
        while os.path.exists(dst):
            fn = "%d_%s" % (n, os.path.basename(path))
            dst = os.path.join(self._emoji_dir(), fn)
            n += 1
        try:
            os.replace(path, dst)
        except OSError:
            return ""
        idx = self._emoji_index()
        cat = ""
        if auto_cat:
            desc = self._describe_media(dst)
            if desc:
                cat = self._guess_cat(desc)
        idx[fn] = str(label or (desc[:16] if auto_cat and desc else os.path.splitext(fn)[0]))[:24]
        idx.setdefault("_owner", {})[fn] = "her" if owner == "her" else "me"
        if cat:
            idx.setdefault("_cats", {})[fn] = cat
        self._emoji_save_index(idx)
        return fn

    def _guess_cat(self, desc: str) -> str:
        """按图片描述猜分类（给表情管理器用）。"""
        cats = self._meme_categories()
        if not cats:
            return ""
        menu = "\n".join("- %s：%s" % (k, (v or {}).get("description", ""))
                         for k, v in cats.items())
        try:
            ans = ask_line("这张表情包的内容是：%s\n\n把它归到下面哪个分类？只回分类 id，"
                           "拿不准回 other。\n%s" % (desc, menu), fallback="", timeout=12.0)
        except Exception:  # noqa: BLE001
            return ""
        ans = str(ans or "").strip().lower()
        for k in cats:
            if k in ans:
                return k
        return ""

    def _trash_dir(self) -> str:
        d = os.path.join(self._emoji_dir(), "回收站")
        try:
            os.makedirs(d, exist_ok=True)
        except OSError:
            pass
        return d

    def _trash_index(self) -> dict:
        p = os.path.join(self._emoji_dir(), "回收站.json")
        try:
            with open(p, "r", encoding="utf-8") as f:
                return json.load(f) or {}
        except (OSError, ValueError):
            return {}

    def _trash_save(self, data: dict) -> None:
        try:
            with open(os.path.join(self._emoji_dir(), "回收站.json"), "w",
                      encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=1)
        except OSError:
            pass

    def _trash_purge(self) -> None:
        """超过 7 天的回收站条目清掉。"""
        data = self._trash_index()
        now = time.time()
        keep = {}
        for key, item in data.items():
            if now - float(item.get("at") or 0) > 7 * 86400:
                try:
                    os.remove(os.path.join(self._trash_dir(), key))
                except OSError:
                    pass
            else:
                keep[key] = item
        if len(keep) != len(data):
            self._trash_save(keep)

    def _mine_path(self) -> str:
        return os.path.join(self._emoji_dir(), "我的表情.json")

    def _mine(self) -> dict:
        """{"series": {"默认": {"name": "默认", "order": 0}},
            "files": {"文件名": {"series": "默认", "name": ..., "desc": ...}}}"""
        try:
            with open(self._mine_path(), "r", encoding="utf-8") as f:
                data = json.load(f) or {}
        except (OSError, ValueError):
            data = {}
        data.setdefault("series", {})
        data.setdefault("files", {})
        if "默认" not in data["series"]:
            data["series"]["默认"] = {"name": "默认", "order": 0}
        return data

    def _mine_save(self, data: dict) -> None:
        try:
            with open(self._mine_path(), "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=1)
        except OSError:
            pass

    def _mine_series_list(self) -> list:
        d = self._mine()
        out = [{"key": k, "name": (v or {}).get("name") or k,
                "order": int((v or {}).get("order") or 0)}
               for k, v in d["series"].items()]
        out.sort(key=lambda x: (x["order"], x["name"]))
        return out

    def _mine_add(self, path: str, series: str, label: str = "",
                  make_desc: bool = True) -> dict:
        """把一张图登记进「我的表情」的某个系列（上传时就把描述生成好）。"""
        fn = os.path.basename(path)
        d = self._mine()
        if series not in d["series"]:
            d["series"][series] = {"name": series,
                                   "order": len(d["series"])}
        desc = ""
        auto_name = ""
        if make_desc:
            auto_name, desc = self._media_name_desc(path)
            if not desc:
                desc = self._describe_media(path)
        raw = label or auto_name or ""
        if not raw:
            stem = os.path.splitext(fn)[0]
            # 压缩包里的中文名（6 字以内）优先沿用
            if stem and sum(1 for c in stem if "\u4e00" <= c <= "\u9fff") >= 2 \
                    and len(stem) <= 6:
                raw = stem
            else:
                raw = desc[:6] if desc else stem
        name = raw[:12]
        # 同一个分类里名字别重复
        used = {((v or {}).get("series") == series, (v or {}).get("name"))
                for v in d["files"].values()}
        base, n2 = name, 2
        while any(g[0] and g[1] == name for g in used):
            name = "%s%d" % (base, n2)
            n2 += 1
        d["files"][fn] = {"series": series, "name": name, "desc": desc}
        self._mine_save(d)
        return {"file": fn, "name": name, "desc": desc, "series": series}

    def _emoji_del(self, fn: str) -> bool:
        if not fn or os.path.basename(fn) != fn:
            return False
        try:
            os.remove(os.path.join(self._emoji_dir(), fn))
        except OSError:
            return False
        idx = self._emoji_index()
        idx.pop(fn, None)
        idx["_order"] = [x for x in (idx.get("_order") or []) if x != fn]
        self._emoji_save_index(idx)
        return True

    def _emoji_reorder(self, order: list) -> None:
        idx = self._emoji_index()
        files = set()
        try:
            files = {f for f in os.listdir(self._emoji_dir())
                     if not f.startswith(".") and not f.endswith(".json")}
        except OSError:
            pass
        idx["_order"] = [x for x in order if isinstance(x, str) and x in files]
        self._emoji_save_index(idx)

    def _meme_categories(self) -> dict:
        """表情包的分类描述（表情包管理器那套 manifest 里的 categories）。"""
        p = os.path.join(self._emoji_dir(), "分类.json")
        try:
            with open(p, "r", encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _emoji_pick(self, cat: str = "") -> dict:
        """挑一个表情包；给了分类就只从那个分类里挑。"""
        lst = self._emoji_list(0)
        if cat:
            idx = self._emoji_index()
            cats = idx.get("_cats") or {}
            sub = [e for e in lst if cats.get(e["file"]) == cat]
            if sub:
                return random.choice(sub)
        return random.choice(lst) if lst else {}

    def _chat_pick_meme_cat(self, user_text: str, her_line: str) -> str:
        """让模型先挑分类（只回一个分类 id，或者 none）。"""
        cats = self._meme_categories()
        if not cats:
            return ""
        menu = "\n".join("- %s：%s" % (k, (v or {}).get("description", ""))
                         for k, v in cats.items())
        prompt = (
            "你在跟老大聊天。老大说：「%s」\n你刚回：「%s」\n\n"
            "如果配一张表情包会更自然，从下面这些分类里挑**最贴切的一个**，"
            "只回分类 id；不合适就回 none，别解释。\n%s" % (user_text[:300], her_line[:200], menu))
        try:
            data = ask_line(prompt, fallback="", timeout=12.0)
        except Exception as exc:  # noqa: BLE001
            log("挑表情分类失败：%r" % exc)
            return ""
        ans = str(data or "").strip().lower()
        for k in cats:
            if k in ans:
                return k
        return ""

    def _upload_save(self, name: str, data_b64: str, kind: str = "") -> str:
        """把前端传上来的东西落盘到 她的房间/收到/，返回路径。"""
        import base64 as _b64
        safe = re.sub(r"[^\w.\u4e00-\u9fff-]+", "_", os.path.basename(name or ""))[:80]
        if not safe:
            safe = "文件"
        d = os.path.join(self._chat_home(), "收到")
        try:
            os.makedirs(d, exist_ok=True)
        except OSError:
            return ""
        stamp = time.strftime("%m%d-%H%M%S")
        path = os.path.join(d, "%s_%s" % (stamp, safe))
        try:
            raw = _b64.b64decode((data_b64 or "").split(",")[-1])
        except Exception:  # noqa: BLE001
            return ""
        if len(raw) > 60 * 1024 * 1024:
            return ""
        try:
            with open(path, "wb") as f:
                f.write(raw)
        except OSError:
            return ""
        return path

    def _describe_media(self, path: str, prompt: str = "") -> str:
        """让模型看一眼这张图，回一句中文描述（视频只取文件名，暂时不看内容）。"""
        import base64 as _b64
        ext = os.path.splitext(path)[1].lower()
        if ext in (".mp4", ".mov", ".mkv", ".webm", ".avi", ".flv"):
            # 视频：用 ffmpeg 抓一帧当封面再描述
            import subprocess as _sp
            import tempfile
            ff = "ffmpeg"
            try:
                fd, frame = tempfile.mkstemp(suffix=".png")
                os.close(fd)
                _sp.run([ff, "-y", "-ss", "1", "-i", path, "-frames:v", "1", frame],
                        stdout=_sp.DEVNULL, stderr=_sp.DEVNULL, timeout=25)
                if not os.path.exists(frame) or os.path.getsize(frame) == 0:
                    return ""
                desc = self._describe_media(frame, "这是一段视频里的一帧，用一句话说画面里是什么、"
                                                  "在干什么；15~40 字，只描述看到的。")
                try:
                    os.remove(frame)
                except OSError:
                    pass
                return desc
            except Exception as exc:  # noqa: BLE001
                log("视频抽帧失败：%r" % exc)
                return ""
        if ext not in (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"):
            return ""
        try:
            with open(path, "rb") as f:
                raw = f.read()
            if len(raw) > 8 * 1024 * 1024:
                return ""
            mime = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg",
                    "webp": "image/webp", "gif": "image/gif", "bmp": "image/bmp"}[ext[1:]]
            b64 = _b64.b64encode(raw).decode()
        except OSError:
            return ""
        ask = (prompt or
               "看一眼这张图（可能是表情包/画/截图），用一句话说它画的是什么、什么情绪、"
               "适不适合当表情包；15~40 字，只描述你看到的，不要编。")
        body = {"model": "deepseek-flash", "stream": False, "no_context": True,
                "no_speak": True, "no_local": True, "game": True,
                "max_tokens": 200, "temperature": 0.4,
                "messages": [{"role": "user", "content": [
                    {"type": "text", "text": ask},
                    {"type": "image_url", "image_url": {"url": "data:%s;base64,%s" % (mime, b64)}},
                ]}]}
        try:
            data = _post(GATEWAY + "/v1/chat/completions", body, timeout=45)
            line = ((data.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
            return str(line).strip()[:200]
        except Exception as exc:  # noqa: BLE001
            log("看图失败：%r" % exc)
            return ""

    def _media_name_desc(self, path: str) -> tuple:
        """让视觉模型看图，直接给一个 2~6 字的名字 + 一句描述。"""
        import base64 as _b64
        ext = os.path.splitext(path)[1].lower()
        if ext not in (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"):
            return "", ""
        try:
            with open(path, "rb") as f:
                raw = f.read()
            if len(raw) > 8 * 1024 * 1024:
                return "", ""
            mime = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg",
                    "webp": "image/webp", "gif": "image/gif", "bmp": "image/bmp"}[ext[1:]]
            b64 = _b64.b64encode(raw).decode()
        except OSError:
            return "", ""
        ask = ("看这张表情包。回一个 JSON（别的都不要）："
               '{"name":"给它起的名字，2~6 个中文字，像「生气」「点头」「生日快乐」这样",'
               '"desc":"一句话说清画面和情绪，20~40 字"}')
        body = {"model": "deepseek-flash", "stream": False, "no_context": True,
                "no_speak": True, "no_local": True, "game": True,
                "max_tokens": 220, "temperature": 0.5,
                "messages": [{"role": "user", "content": [
                    {"type": "text", "text": ask},
                    {"type": "image_url", "image_url": {"url": "data:%s;base64,%s" % (mime, b64)}},
                ]}]}
        try:
            data = _post(GATEWAY + "/v1/chat/completions", body, timeout=45)
            txt = ((data.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
        except Exception as exc:  # noqa: BLE001
            log("看表情起名失败：%r" % exc)
            return "", ""
        import re as _re
        m = _re.search(r"\{.*\}", str(txt), _re.S)
        if m:
            try:
                obj = json.loads(m.group(0))
                name = str(obj.get("name") or "").strip()[:6]
                desc = str(obj.get("desc") or "").strip()[:200]
                if name:
                    return name, desc
            except ValueError:
                pass
        return "", str(txt).strip()[:200]

    def _chat_note(self, text: str) -> None:
        """往对话里塞一条「我这边发生的事」。"""
        msgs = getattr(self, "chat_msgs", None)
        if msgs is None:
            msgs = self.chat_msgs = []
        msgs.append({"who": "her", "text": text})
        self.push(self._chat_state(hint=text))

    def _chat_history_path(self) -> str:
        return os.path.join(self._chat_home(), "聊天记录.json")

    def _chat_file_mtime(self) -> float:
        try:
            return os.path.getmtime(self._chat_history_path())
        except OSError:
            return 0.0

    def _chat_poll_ext(self) -> bool:
        """外部（桌宠的快速对话）改过 聊天记录.json → 读回来并推给页面。"""
        try:
            mt = self._chat_file_mtime()
            if mt <= float(getattr(self, "_chat_mtime", 0.0) or 0.0):
                return False
            self.chat_msgs = self._chat_load()
            self._chat_mtime = mt
            self.push(self._chat_state())
            return True
        except Exception:  # noqa: BLE001
            return False

    def _chat_load(self) -> list:
        try:
            with open(self._chat_history_path(), "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, list):
                self._chat_mtime = self._chat_file_mtime()
                return [m for m in data if isinstance(m, dict)][-400:]
        except (OSError, ValueError):
            pass
        return []

    def _chat_save(self) -> None:
        try:
            msgs = list(getattr(self, "chat_msgs", []) or [])[-400:]
            with open(self._chat_history_path(), "w", encoding="utf-8") as f:
                json.dump(msgs, f, ensure_ascii=False)
            self._chat_mtime = self._chat_file_mtime()
        except OSError:
            pass

    def _chat_state(self, hint: str = "") -> dict:
        return {"game": "chat", "msgs": list(getattr(self, "chat_msgs", [])[-80:]),
                "emojis": self._mine_list(), "series": self._mine_series_list(),
                "ident": self._ident(),
                "hint": hint or "打字聊，或者按住下面的话说"}

    def _chat_say(self, text: str, emoji: str = "") -> None:
        text = str(text or "").strip()[:500]
        if not text:
            return
        msgs = getattr(self, "chat_msgs", None)
        if msgs is None:
            msgs = []
            self.chat_msgs = msgs
        msg = {"who": "you", "text": text}
        if emoji:
            msg["emoji"] = emoji          # 带图：前端渲染成图片气泡，不是一行字
        msgs.append(msg)
        self._chat_save()
        self.push(self._chat_state())
        # 分段发：攒着，等「他像是说完了」再一起回（陪伴插件那套判定，不是死等 1.2 秒）
        pend = getattr(self, "_chat_pending", None)
        if pend is None:
            pend = self._chat_pending = []
        if not pend:
            self._chat_first_at = time.time()
        pend.append(text)
        quiet = quiet_seconds(text)
        if len(pend) >= 2:
            # 已经连发两条以上：人是连着说的，别等满窗口
            quiet = max(1.0, min(quiet, 1.5))
        self._chat_deadline = time.time() + quiet
        if not getattr(self, "_chat_waiter", None):
            self._chat_waiter = threading.Thread(target=self._chat_wait_loop,
                                                 daemon=True, name="chat-wait")
            self._chat_waiter.start()

    def _chat_wait_loop(self) -> None:
        """等截止时间；整轮最多等 20 秒，最多合并 8 条。"""
        while True:
            time.sleep(0.2)
            pend = getattr(self, "_chat_pending", None) or []
            if not pend:
                self._chat_waiter = None
                return
            now = time.time()
            first = getattr(self, "_chat_first_at", now)
            deadline = getattr(self, "_chat_deadline", now)
            if now < deadline and now - first < 20.0 and len(pend) < 8:
                continue
            self._chat_waiter = None
            self._chat_flush()
            return

    def _chat_flush(self) -> None:
        """把攒着的几段合成一条去问，只回一次。"""
        pend = getattr(self, "_chat_pending", None) or []
        texts = [x for x in pend if x]
        self._chat_pending = []
        if not texts:
            return
        text = "\n".join(texts)
        emo = getattr(self, "_chat_last_emoji", None)
        if emo:
            self._chat_last_emoji = None
            extra = ("老大刚发了个表情包，名字叫「%s」" % emo.get("name", ""))
            if emo.get("desc"):
                extra += "，图里的内容是：%s" % emo["desc"]
            text = text + "\n（" + extra + "。你要认得出来，别当普通的字回。）"

        def work() -> None:
            try:
                prompt = ("你是桌宠泡泡。老大刚在对话窗口里跟你说：「%s」。"
                          "用你的语气回一句（口语、简短，10~40 字）。" % text)
                try:
                    if LIFE_MEMORY is not None:
                        mem = LIFE_MEMORY.build_chat_context(
                            text, channel="chat_window", extra_now="你正在对话窗口里和老大聊天。",
                            include_recent_chat=True, same_channel_chat=True)
                        if mem:
                            prompt = (mem + "\n\n" + prompt +
                                      "\n（照上面的真实记忆自然接话；没记录的别编，别把记忆原文逐条念出来。）")
                except Exception as exc:  # noqa: BLE001
                    log("对话窗口取统一记忆失败（不影响回复）：%r" % exc)
                line = ask_line(prompt, fallback="唔……让我想想。")
            except Exception as exc:  # noqa: BLE001
                log("对话窗口回复失败：%r" % exc)
                line = ""
            if line:
                self.chat_msgs.append({"who": "her", "text": line})
                try:
                    if LIFE_MEMORY is not None:
                        LIFE_MEMORY.record_chat("chat_window", text, line)
                except Exception as exc:  # noqa: BLE001
                    log("对话窗口记统一记忆失败（不影响回复）：%r" % exc)
                # 她也会发表情包：按分类挑（AstrBot 表情包管理器那套思路）
                chosen_file = ""
                if self._emoji_list() and random.random() < 0.55:
                    cat = self._chat_pick_meme_cat(text, line)
                    emo = self._emoji_pick(cat)
                    if emo:
                        chosen_file = os.path.join(self._emoji_dir(), str(emo.get("file") or ""))
                        self.chat_msgs.append({"who": "her", "text": "[" + emo["name"] + "]",
                                               "emoji": emo["file"]})
                self._chat_save()
                self.line = line
                # 2026-12-23：气泡和对话窗口用同一张！窗口这次挑了哪张，就把同一张的路径直给桌宠气泡（概率也由这里定，
                # 没挑中就明确不配图，不再让桌宠自己另掷一次）；语音只念不带路径 bubble=False，气泡由下面一条精确发。
                self._chat_pet_bubble(line, chosen_file)
                self._speak(line, bubble=False)
                self.push(self._chat_state(hint=line))

        threading.Thread(target=work, daemon=True, name="chat-reply").start()

    def _chat_pet_bubble(self, text: str, emoji_file: str = "") -> None:
        """对话窗口的回复气泡：文字 + 与窗口同款的表情包（没有就明确不带，避免桌宠另抽一张）。"""
        _pet_cmd({"say": str(text or "")[:500], "priority": 1,
                  "meme": bool(emoji_file), "meme_file": str(emoji_file or "")})

    def _random_pool(self) -> list:
        pool = []
        for _cat, items in CATALOG:
            for key, name in items:
                if key not in ("ach", "random", "sing"):
                    pool.append((key, name))
        return pool

    def _random_state(self) -> dict:
        pool = self._random_pool()
        if not pool:
            return {"game": "home", "catalog": CATALOG}
        old = getattr(self, "_random_pick", "")
        choices = [x for x in pool if x[0] != old] or pool
        key, name = random.choice(choices)
        self._random_pick = key
        self.kind = "random"
        return self.push({"game": "random", "phase": "random", "pick": key,
                          "name": name, "hint": "要玩这个吗？"})

    def hit(self, p: dict) -> dict:
        act = str((p or {}).get("act") or "")
        if act == "random_go":
            key = str(getattr(self, "_random_pick", "") or "")
            if key not in ALL_GAMES:
                return {"ok": False, "error": "还没选到游戏"}
            return {"ok": True, "state": self._open_kind(key)}
        if act == "random_reroll":
            return {"ok": True, "state": self._random_state()}
        if act == "ach_refresh" and self.kind == "ach":
            return {"ok": True, "state": self.new()}
        if act == "mute":
            self.mute = bool(p.get("on", not self.mute))
            return {"ok": True, "muted": self.mute}
        if act == "save":
            return {"ok": self._save_now()}
        if act == "load":
            return {"ok": self._load_now()}
        if act == "open":
            new_kind = str(p.get("game") or "home")
            if self.kind == "sing" and new_kind != "sing":
                try:
                    sing_music.stop_owned()
                except Exception:  # noqa: BLE001
                    pass
            if new_kind == "random":
                return {"ok": True, "state": self._random_state()}
            return {"ok": True, "state": self._open_kind(new_kind)}
        if act == "resume":
            choice = str(p.get("choice") or "new")
            if choice == "back":
                self.kind = "home"
                self.line = ""
                return {"ok": True, "state": self.new()}
            if choice == "continue":
                saved = _load_web_saves().get(self.kind) or {}
                if self.kind not in TG.TEXT_KINDS and self.kind not in ("rps", "guess"):
                    try:
                        self.new()
                    except Exception:  # noqa: BLE001
                        pass
                ok = self._load_now(saved)
                return {"ok": ok, "state": self.state}
            return {"ok": True, "state": self.new()}
        if self.kind in TG.TEXT_KINDS or self.kind in ("rps", "guess"):
            return self._tg_hit(p or {})
        if self.kind == "battle":
            return self._bt_hit(p or {})
        if self.kind == "draw":
            return self._draw_hit(p or {})
        if self.kind == "monopoly":
            return self._mono_hit(p or {})
        if self.kind == "chat":
            act = str(p.get("act") or "say")
            if act == "ident_set":
                who = "you" if str(p.get("who")) == "you" else "her"
                data = self._ident()
                name = str(p.get("name") or "").strip()
                if name:
                    data[who]["name"] = name[:12]
                raw = str(p.get("data") or "")
                if raw:
                    alt = "头像_%s_%d" % (who, int(time.time()))
                    # 从 data URL 里认出扩展名
                    head = raw.split(",")[0]
                    ext = ".png"
                    for e in (".png", ".jpg", ".jpeg", ".gif", ".webp"):
                        if e in head:
                            ext = e
                            break
                    path = self._upload_save(alt + ext, raw)
                    if path:
                        fn = "头像_%s%s" % (who, ext)
                        try:
                            os.replace(path, os.path.join(self._chat_home(), fn))
                            data[who]["avatar"] = fn
                        except OSError:
                            pass
                self._ident_save(data)
                return {"ok": True, "state": self.push(self._chat_state(
                    hint="头像 / 名字改好了"))}
            if act == "clear":
                self.chat_msgs = []
                self._chat_save()
                return {"ok": True, "state": self.push(self._chat_state())}
            if act == "say":
                self._chat_say(str(p.get("text") or ""))
                return {"ok": True}
            if act == "send_file":
                path = self._upload_save(str(p.get("name") or ""),
                                         str(p.get("data") or ""))
                if not path:
                    return {"ok": False, "error": "这个文件没存下来"}
                name = os.path.basename(path)
                self._chat_say("[发来一个文件] %s" % name)

                def look() -> None:
                    seen = self._describe_media(path)
                    if seen:
                        self._chat_note("看到了：%s" % seen)
                    else:
                        self._chat_note("收到了 %s。这个我现在还看不懂，先存着。" % name)

                threading.Thread(target=look, daemon=True, name="chat-look").start()
                return {"ok": True, "path": path}
            if act == "emoji_add":
                path = self._upload_save(str(p.get("name") or ""),
                                         str(p.get("data") or ""))
                if not path:
                    return {"ok": False, "error": "表情没存下来"}
                fn = os.path.basename(path)
                idx = self._emoji_index()
                num = 1
                while os.path.exists(os.path.join(self._emoji_dir(), fn)):
                    fn = "%d_%s" % (num, os.path.basename(path))
                    num += 1
                try:
                    os.replace(path, os.path.join(self._emoji_dir(), fn))
                except OSError:
                    pass
                idx[fn] = str(p.get("label") or os.path.splitext(fn)[0])[:24]
                self._emoji_save_index(idx)
                return {"ok": True, "state": self.push(self._chat_state(
                    hint="表情包「%s」收好了" % idx[fn]))}
            if act == "emoji_del":
                ok = self._emoji_del(str(p.get("file") or ""))
                return {"ok": ok, "state": self.push(self._chat_state(
                    hint="表情删掉了" if ok else "没删成"))}
            if act == "emoji_order":
                self._emoji_reorder(list(p.get("order") or []))
                return {"ok": True, "state": self.push(self._chat_state())}
            if act == "series_add":
                name = str(p.get("name") or "").strip()[:12]
                if not name:
                    return {"ok": False, "error": "系列名不能空"}
                d = self._mine()
                d["series"][name] = {"name": name, "order": len(d["series"])}
                self._mine_save(d)
                return {"ok": True, "state": self.push(self._chat_state())}
            if act == "series_rename":
                key = str(p.get("key") or "")[:12]
                newn = str(p.get("name") or "").strip()[:12]
                d = self._mine()
                if key in d["series"] and newn:
                    d["series"][newn] = d["series"].pop(key)
                    d["series"][newn]["name"] = newn
                    for fn, meta in d["files"].items():
                        if meta.get("series") == key:
                            meta["series"] = newn
                    self._mine_save(d)
                    return {"ok": True, "state": self.push(self._chat_state(
                        hint="分类改名：%s" % newn))}
                return {"ok": False, "error": "改不了"}
            if act == "series_del":
                key = str(p.get("key") or "")[:12]
                d = self._mine()
                if key in ("默认", "") or key not in d["series"]:
                    return {"ok": False, "error": "默认分类不能删"}
                d["series"].pop(key, None)
                trash = self._trash_index()
                moved = 0
                for fn, meta in list(d["files"].items()):
                    if meta.get("series") != key:
                        continue
                    src = os.path.join(self._emoji_dir(), fn)
                    key2 = "%d_%s" % (int(time.time()), fn)
                    try:
                        os.replace(src, os.path.join(self._trash_dir(), key2))
                        trash[key2] = {"name": meta.get("name") or fn,
                                       "series": key, "at": time.time()}
                        moved += 1
                    except OSError:
                        pass
                    d["files"].pop(fn, None)
                self._trash_save(trash)
                self._mine_save(d)
                return {"ok": True, "state": self.push(self._chat_state(
                    hint="分类「%s」删了，里面的表情挪回默认" % key))}
            if act == "emoji_rename":
                fn = str(p.get("file") or "")
                new_name = str(p.get("name") or "").strip()[:12]
                d = self._mine()
                if fn in d["files"] and new_name:
                    d["files"][fn]["name"] = new_name
                    self._mine_save(d)
                    return {"ok": True, "state": self.push(self._chat_state(
                        hint="改名成功：%s" % new_name))}
                return {"ok": False, "error": "改不了"}
            if act == "series_order":
                keys = [str(x)[:12] for x in (p.get("order") or [])]
                d = self._mine()
                for i, k in enumerate(keys):
                    if k in d["series"]:
                        d["series"][k]["order"] = i
                self._mine_save(d)
                return {"ok": True, "state": self.push(self._chat_state())}
            if act == "emoji_add_mine":
                series = str(p.get("series") or "默认")[:12]
                path = self._upload_save(str(p.get("name") or "表情.png"),
                                         str(p.get("data") or ""))
                if not path:
                    return {"ok": False, "error": "没存下来"}
                ext = os.path.splitext(path)[1].lower()
                if ext not in (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"):
                    try:
                        os.remove(path)
                    except OSError:
                        pass
                    return {"ok": False, "error": "这不是图片"}
                fn = os.path.basename(path)
                dst = os.path.join(self._emoji_dir(), fn)
                n = 1
                while os.path.exists(dst):
                    fn = "%d_%s" % (n, os.path.basename(path))
                    dst = os.path.join(self._emoji_dir(), fn)
                    n += 1
                try:
                    os.replace(path, dst)
                except OSError:
                    return {"ok": False, "error": "存不进去"}
                self._mine_add(dst, series, str(p.get("label") or ""))
                return {"ok": True, "state": self.push(self._chat_state(
                    hint="收进「%s」了" % series))}
            if act == "emoji_zip_mine":
                import base64 as _b64
                import io as _io2
                import zipfile
                series = str(p.get("series") or "默认")[:12]
                try:
                    blob = _b64.b64decode(str(p.get("data") or "").split(",")[-1])
                    zf = zipfile.ZipFile(_io2.BytesIO(blob))
                except Exception:  # noqa: BLE001
                    return {"ok": False, "error": "压缩包打不开"}

                def work() -> None:
                    got = 0
                    for info in zf.infolist():
                        if info.is_dir() or got >= 80:
                            continue
                        ext = os.path.splitext(info.filename)[1].lower()
                        if ext not in (".png", ".jpg", ".jpeg", ".gif", ".webp"):
                            continue
                        try:
                            raw = zf.read(info)
                        except Exception:  # noqa: BLE001
                            continue
                        b64 = "data:image/%s;base64,%s" % (
                            "jpeg" if ext in (".jpg", ".jpeg") else ext[1:],
                            _b64.b64encode(raw).decode())
                        path = self._upload_save(os.path.basename(info.filename), b64)
                        if not path:
                            continue
                        dst = os.path.join(self._emoji_dir(), os.path.basename(path))
                        try:
                            os.replace(path, dst)
                        except OSError:
                            continue
                        self._mine_add(dst, series)
                        got += 1
                    self._chat_note("压缩包解完了：往「%s」里加了 %d 张。" % (series, got))

                threading.Thread(target=work, daemon=True, name="emoji-zip").start()
                return {"ok": True, "state": self.push(self._chat_state(
                    hint="正在解压缩包，收进「%s」" % series))}
            if act == "emoji_add_her":
                fn = self._emoji_add_one(str(p.get("name") or ""),
                                         str(p.get("data") or ""),
                                         str(p.get("label") or ""), owner="her")
                if not fn:
                    return {"ok": False, "error": "没存下来"}
                return {"ok": True, "state": self.push(self._chat_state(
                    hint="给她收了一张表情：%s" % fn))}
            if act == "emoji_zip":
                import base64 as _b64
                import io as _io
                import zipfile
                raw = str(p.get("data") or "")
                try:
                    blob = _b64.b64decode(raw.split(",")[-1])
                    zf = zipfile.ZipFile(_io.BytesIO(blob))
                except Exception:  # noqa: BLE001
                    return {"ok": False, "error": "这个压缩包打不开"}
                got = 0
                for info in zf.infolist():
                    if info.is_dir():
                        continue
                    ext = os.path.splitext(info.filename)[1].lower()
                    if ext not in (".png", ".jpg", ".jpeg", ".gif", ".webp"):
                        continue
                    if got >= 120:
                        break
                    try:
                        data = zf.read(info)
                    except Exception:  # noqa: BLE001
                        continue
                    b64 = "data:image/%s;base64,%s" % (
                        "jpeg" if ext in (".jpg", ".jpeg") else ext[1:],
                        _b64.b64encode(data).decode())
                    if self._emoji_add_one(os.path.basename(info.filename), b64,
                                           owner="me" if p.get("owner") == "me" else "her"):
                        got += 1
                return {"ok": got > 0, "count": got,
                        "state": self.push(self._chat_state(
                            hint="从压缩包收了 %d 张表情" % got))}
            if act == "emoji_send":
                fn = str(p.get("file") or "")
                idx = self._emoji_index()
                if fn not in idx:
                    return {"ok": False, "error": "没这个表情"}
                mine = {x["file"]: x for x in self._mine_list()}
                meta = mine.get(fn) or {}
                self._chat_last_emoji = {"name": meta.get("name") or idx[fn],
                                         "desc": meta.get("desc") or ""}
                self._chat_say("[表情] %s" % idx[fn], emoji=fn)
                return {"ok": True}
            return {"ok": False}
        if self.kind == "coop":
            return self._coop_hit(p or {})
        if self.kind in ("ttt", "gomoku"):
            return self._bd_hit(p or {})
        if self.kind == "fish":
            return self._fish_hit(p or {})
        if self.kind == "uno":
            return self._uno_hit(p or {})
        if self.kind == "xq":
            return self._xq_hit(act, p or {})
        return self._ddz_hit(act, p or {})

    # ---------- 她说话 ----------
    def _speech_worker(self) -> None:
        while True:
            item = self._speech_q.get()
            try:
                if item is None:
                    return
                if isinstance(item, tuple):
                    text = item[0]
                    bubble = bool(item[1]) if len(item) > 1 else True
                else:
                    text, bubble = str(item), True
                self._say_now(text, bubble=bubble)
            except Exception as exc:  # noqa: BLE001
                log("语音队列失败：%r" % exc)
            finally:
                self._speech_q.task_done()

    @staticmethod
    def _split_speech(text: str) -> list[str]:
        # 2026-12-23：✨/👍 等 emoji、颜文字符号不送 TTS；去掉后没字的分段直接丢。
        # 否则「✨」会作为单独一段被网关判成 0 句，窗口又把 _sayref 退回浏览器语音把它念出来。
        text = strip_emoji(str(text or "")).strip()
        if not text:
            return []
        # 按句号/问号/感叹号/分号切，单段太长再硬切；保证每次送的文本完整
        parts = [p.strip() for p in re.split(r"(?<=[。！？!?；;])\s*", text) if p.strip()]
        out = []
        for p in parts:
            while len(p) > 60:
                out.append(p[:60])
                p = p[60:]
            if p:
                out.append(p)
        return [p for p in out if has_speakable(p)]

    def _say_now(self, text: str, bubble: bool = True) -> None:
        if self.mute:
            return
        with SPEECH_LOCK:
            for chunk in self._split_speech(text):
                ok = say(chunk, bubble=bubble)
                if not ok:
                    # 2026-12-05 老大报「她走棋没语音」：网关 TTS 挂了/在重启时，
                    # 退到小游戏窗口自带的浏览器语音，别整局没声。
                    try:
                        self._sayref = chunk
                        self.push(self.state)
                    except Exception:  # noqa: BLE001
                        pass
                # 按中文字速估时，宁可多等一点，也不要下一句把上一句掐断
                time.sleep(min(16.0, 0.9 + len(chunk) * 0.24))

    def _speak(self, text: str, bubble: bool = True) -> None:
        """所有游戏语音都进同一条队列：一句念完再念下一句，不再互相覆盖。"""
        text = str(text or "").strip()
        if not text or self.mute:
            return
        self._speech_q.put((text, bool(bubble)))

    def _speak_async(self, text: str) -> None:
        self._speak(text)

    def _model_choice(self, prompt: str, options: list[str], fallback: int = 0,
                      timeout: float = 6.0) -> int:
        """候选制：只让模型在 A/B/C/D 里选一个，合法性由游戏引擎保证。"""
        opts = [str(x) for x in (options or []) if str(x)]
        if len(opts) < 2:
            return 0
        letters = "ABCD"
        body = prompt.strip() + "\n\n候选：\n" + "\n".join(
            "%s. %s" % (letters[i], opts[i]) for i in range(min(4, len(opts)))
        ) + "\n只回一个字母（A/B/C/D），不要解释。"
        try:
            line = ask_line(body, fallback="A", timeout=timeout)
            m = re.search(r"[ABCD]", str(line or "").upper())
            if m:
                idx = letters.index(m.group(0))
                if 0 <= idx < len(opts):
                    return idx
        except Exception:  # noqa: BLE001
            pass
        return max(0, min(fallback, len(opts) - 1))

    def _remember(self, line: str) -> None:
        self.said = (self.said + [line])[-8:]

    def _ach_quotes(self) -> list[str]:
        """她这局说过的原话（按时间顺序，去重、截短）。"""
        out = []
        seen = set()

        def add(x) -> None:
            s = str(x or "").strip()
            if not s or s in seen:
                return
            seen.add(s)
            out.append(s[:120])

        for x in list(getattr(self, "speech_log", []) or [])[-20:]:
            add(x)
        add(getattr(self, "line", ""))
        # 文字/选项游戏的发言有时直接进 tg_log，未必经过 self.line/push
        for m in list(getattr(self, "tg_log", []) or [])[-30:]:
            if isinstance(m, dict) and str(m.get("who") or "") == "her":
                add(m.get("text"))
        return out[-12:]

    def _ach_process_lines(self) -> list[str]:
        """这局的过程记录（各游戏自己的日志；只取最近一段）。"""
        k = str(getattr(self, "kind", "") or "")
        out = []
        try:
            if k == "xq":
                out = list(getattr(self, "_xq_log", []) or [])
            elif k == "ddz":
                out = list(getattr(getattr(self, "dd", None), "log", []) or [])
            elif k == "monopoly":
                out = list(getattr(getattr(self, "mono", None), "log", []) or [])
            elif k == "draw":
                out = list(getattr(getattr(self, "draw", None), "log", []) or [])
            elif k == "coop":
                out = list(getattr(getattr(self, "coop", None), "log", []) or [])
            elif k == "fish":
                f = getattr(self, "fish", None)
                if f is not None:
                    out = [self._fish_log_line(x) for x in (getattr(f, "history", []) or [])]
            elif k in ("battle", "bossrun"):
                b = getattr(self, "bt", None)
                if b is not None:
                    out = list(getattr(b, "history", None) or getattr(b, "log", []) or [])
            if not out:
                # 文字游戏/RPS：过程取老大/旁白那一侧，她的话在 _ach_quotes 里
                for m in list(getattr(self, "tg_log", []) or [])[-30:]:
                    if not isinstance(m, dict):
                        continue
                    who = str(m.get("who") or "")
                    if who == "her":
                        continue
                    txt = str(m.get("text") or "").strip()
                    if txt:
                        out.append("%s：%s" % ("老大" if who == "you" else who, txt))
        except Exception:  # noqa: BLE001
            out = []
        out = [str(x).strip()[:140] for x in out if str(x).strip()]
        return out[-12:]

    def _record_end_ach(self, game: str, detail: str, fallback_title: str = ""):
        """一局结束写一条成就记录；同一局只写一次。"""
        if self._ach_done:
            return self._last_ach
        self._ach_done = True
        # 2027-01-01 老大：成就别只看结果，过程和“她这局说过的话”都交给起名模型当参考。
        try:
            process = self._ach_process_lines()
            quotes = self._ach_quotes()
            parts = [str(detail or "").strip()]
            if process:
                parts.append("过程记录（节选）：\n" + "\n".join("- " + x for x in process))
            if quotes:
                parts.append("她这局说过的话（原话，只作参考）：\n" + "\n".join("- " + x for x in quotes))
            rich_detail = "\n\n".join(x for x in parts if x)
        except Exception as exc:  # noqa: BLE001
            log("拼成就过程失败：%r" % exc)
            rich_detail = str(detail or "")
        try:
            self._last_ach = _make_achievement(game, rich_detail, fallback_title)
        except Exception as exc:  # noqa: BLE001
            log("写成就失败：%r" % exc)
            self._last_ach = None
        try:
            rec = self._last_ach
            if rec and LIFE_MEMORY is not None:
                gname = str(rec.get("game_name") or _game_name(game))
                title = str(rec.get("title") or fallback_title or ("「%s」这一局" % gname))
                content = str(rec.get("content") or detail or "")
                line = "小游戏《%s》里有了一局回忆「%s」" % (gname, title)
                if content and content not in title:
                    line += "：" + content[:160]
                LIFE_MEMORY.record_activity(
                    "game_ach", line, detail=content, channel="webgame", source="self",
                    importance=0.62, refs={"game": game, "achievement": rec.get("id") or ""})
        except Exception as exc:  # noqa: BLE001
            log("统一记忆记小游戏回忆失败：%r" % exc)
        return self._last_ach

    def speak_fact(self, fact: str, fallback: str = "", force: bool = False) -> str:
        now = time.time()
        if not force and now - self._last_say < 1.2:
            return ""
        line = ask_line(fact + (("\n（你最近说过：%s，别重复。）" % "；".join(x[:16] for x in self.said[-3:]))
                              if self.said else ""), fallback=fallback)
        if not line:
            return ""
        if line in self.said[-5:]:
            return ""
        self._last_say = time.time()
        self._remember(line)
        self._speak(line)
        return line

    # ---------- 象棋 ----------
    def _xq_hit(self, act: str, p: dict) -> dict:
        g = self.xq
        if g is None:
            return {"ok": False}
        if act == "first":
            choice = str(p.get("choice") or "first")
            if choice == "random":
                choice = "first" if random.random() < 0.5 else "last"
            self.her_side = "r" if choice == "last" else "b"
            self.push(g.to_state(hint="轮到你" if self.her_side == "b" else "她先手"))
            if self.her_side == "r":
                self._xq_her_turn()
            return {"ok": True}
        if act == "move":
            frm, to = int(p.get("from", -1)), int(p.get("to", -1))
            his_piece = g.board[frm]
            his_cap = g.board[to]
            if g.done or not g.do_move(frm, to):
                return {"ok": False, "error": "这步不能走"}
            # 记下老大这步（她说话要能接上）
            self._xq_his_move = "「%s」" % (his_piece[1] if his_piece else "棋")
            self._xq_log.append("你走「%s」%s" % (
                his_piece[1] if his_piece else "棋",
                "吃「%s」" % his_cap[1] if his_cap else ""))
            if his_cap:
                self._xq_his_move += "，吃了你的「%s」" % his_cap[1]
            self._xq_save()
            # 将军不用「叮」的音效，改成裁判语音「将军」
            if not g.done and g.in_check(g.board, g.turn):
                self._sayref = "将军"
            self.push(g.to_state(hint=("轮到你了" if not g.done else g.side_of_result())))
            self._sfx.append("eat" if his_cap else "move")
            if g.done:
                self._sfx.append("mate")
                self._xq_end()
            else:
                self._xq_her_turn()
            return {"ok": True}
        if act == "undo":
            if self._xq_undo_left <= 0:
                return {"ok": False, "error": "这局悔棋三次用完了"}
            if g.done:
                return {"ok": False, "error": "这局已经结束了"}
            player = "r" if self.her_side == "b" else "b"
            undone = 0
            # 退到又轮到老大为止（她回过一手要一起退）
            for _ in range(3):
                if not g.undo():
                    break
                undone += 1
                if g.turn == player:
                    break
            if not undone:
                return {"ok": False, "error": "还没走呢"}
            self._xq_undo_left -= 1
            self._xq_save()
            self.push(g.to_state(hint="悔棋了，又轮到你（还能悔 %d 次）" % self._xq_undo_left))
            line = self.speak_fact(
                "（象棋）老大悔棋了（他这局还能悔 %d 次）。你就当对面那个人赖了一步，"
                "用你的语气说一句（12 字内）：嫌弃、嘟囔、或干脆「行吧」。别报坐标。"
                % self._xq_undo_left, force=True, fallback="悔棋？行吧，就这一次。")
            if line:
                self.line = line
                self.push(g.to_state(hint=line))
            return {"ok": True}
        if act == "restart":
            self.new()
            return {"ok": True}
        return {"ok": False}

    def _xq_her_turn(self) -> None:
        g = self.xq
        if g is None or g.done or g.turn != self.her_side:
            return
        self.push(g.to_state(hint="（她想了想…）", thinking=True))

        def work():
            # 边想边等：搜索用掉这段时间，别「先睡 5 秒再算 2 秒」白等。
            t0 = time.time()
            target = random.uniform(2.0, 5.5)      # 这一手「想」多久（随机）
            if FAST:
                mv = g.ai_move(budget=0.05, max_depth=2)
            elif getattr(self, "mercy", False):
                mv = g.ai_move(budget=1.0, max_depth=2)
                legal = g.legal_moves(g.turn)
                if legal and random.random() < 0.35:
                    mv = random.choice(legal)      # 让棋：偶尔随手一步
            else:
                with self._xq_lock:
                    before = list(g.board)
                    # 2027-01-01：原来只跑 5 秒，深度 5 搜不完就退回深度 4；现在给够 9 秒。
                    # 故意用偶数深度 4：深度 5 时最后一步是 AI 自己走，它会把“下一手吃子
                    # 的威胁”当成已到手（实测执红会送炮打马），偶数深度让对手有回应的机会。
                    mv = g.ai_move(budget=9.0, max_depth=4)
                    if g.board != before:      # 保险：搜索绝不改活棋盘
                        log("象棋：搜索弄脏了棋盘，已还原")
                        g.board = before
            left = target - (time.time() - t0)
            log('她思考：搜索用了 %.2fs，目标 %.2fs，还睡 %.2fs' % (time.time() - t0, target, left))
            if left > 0:
                time.sleep(left)
            if not mv:
                return
            # 2027-01-01 老大：恢复二选一；引擎算的标【推荐】，在提示里让她优先选推荐。
            # 之前模型在“引擎着法 + 随机着法”里盲选会挑随机那个，所以这次把推荐直接标出来。
            try:
                legal = g.legal_moves(g.turn)
                cands = [mv]
                for x in random.sample(legal, min(1, len(legal))):
                    if x not in cands:
                        cands.append(x)
                if len(cands) >= 2:
                    def _mv_desc(m):
                        pc = g.board[m[0]]
                        ch = pc[1] if pc else "棋"
                        a = chr(65 + m[0] % 9) + str(m[0] // 9 + 1)
                        z = chr(65 + m[1] % 9) + str(m[1] // 9 + 1)
                        return "%s：%s → %s" % (ch, a, z)
                    rows = []
                    for yy in range(10):
                        rows.append(" ".join(
                            (g.board[yy * 9 + xx][1] if g.board[yy * 9 + xx] else "·")
                            for xx in range(9)))
                    opts = ["【推荐】" + _mv_desc(cands[0]), _mv_desc(cands[1])]
                    pick = self._model_choice(
                        "你在和老大下中国象棋，轮到你（%s方）。当前棋盘（从上到下）：\n%s\n"
                        "你想走哪一步？\n"
                        "A 是引擎计算后推荐的着法，选它最稳；优先选 A（推荐），除非有明显理由才选 B。"
                        % ("红" if g.turn == "r" else "黑", "\n".join(rows)),
                        opts, fallback=0, timeout=6)
                    mv = cands[pick]
            except Exception as exc:  # noqa: BLE001
                log("象棋候选选择失败，用引擎着法：%r" % exc)
            # 先把「她到底走了什么」记下来，再落子——说话必须和这步对上
            moved = g.board[mv[0]]
            captured = g.board[mv[1]]
            g.do_move(mv[0], mv[1])
            self._xq_log.append("她走「%s」%s" % (
                moved[1] if moved else "棋",
                "吃「%s」" % captured[1] if captured else ""))
            self._xq_save()
            self._sfx.append("eat" if captured else "move")
            if g.done:
                self._sfx.append("mate")
            elif g.in_check(g.board, g.turn):
                self._sayref = "将军"
            self.push(g.to_state(hint=("她走了一步" if not g.done else g.side_of_result())))
            if g.done:
                self._xq_end()
            else:
                typ = moved[1] if moved else ""
                her = "你刚走的是「%s」" % (typ or "棋")
                line = self.speak_fact(
                    "（你和老大面对面下象棋）%s%s。用你自己的语气说一句（10~18 字），"
                    "可以说这步走得怎么样、你心里什么感觉、或者催他一下。"
                    "**只许提到「%s」这个子，别提到别的棋子，也别报坐标**。"
                    % (her, "，吃了他的一个子" if captured else "", typ or "棋子"))
                if line and wrong_piece(line, typ):
                    line = self.speak_fact(
                        "（象棋）你这步动的是「%s」。说一句 10~18 字的话，"
                        "**不要提任何棋子名字**，只说你的心情或催他。" % (typ or "棋"))
                if line:
                    self.line = line
                    self.push(g.to_state(hint=line))

        threading.Thread(target=work, daemon=True).start()

    def _xq_end(self) -> None:
        g = self.xq
        if getattr(self, "_xq_end_said", False):
            return
        self._xq_end_said = True
        r = g.result
        if r == "draw":
            who = "和棋"
        else:
            who = "你（她）赢了" if r == self.her_side else "老大赢了"
        self._sfx.append("win" if who.startswith("你") else "lose")
        line = self.speak_fact(
            "（象棋刚结束）结果：%s。用你的语气说一句（20 字内）：输了耍赖、赢了得意。" % who,
            fallback="这局不算，再来。", force=True)
        if line:
            self.line = line
        self._record_end_ach("xq", "象棋一局，结果：%s。" % who)
        self.push(g.to_state(hint=line or g.side_of_result()))

    def _xq_save(self) -> None:
        g = self.xq
        if g is None:
            return
        saves = _load_saves()
        saves["xq"] = {"card": True, "web": True, "state": {
            "board": g.board, "turn": g.turn,
            "last": list(g.last) if g.last else None,
            "her_side": self.her_side, "done": g.done, "result": g.result,
        }, "saved_at": time.strftime("%Y-%m-%dT%H:%M:%S")}
        _write_saves(saves)

    # ---------- 斗地主 ----------
    def _ddz_hit(self, act: str, p: dict) -> dict:
        g = self.dd
        if g is None:
            return {"ok": False}
        if act == "bid":
            seat = int(p.get("seat", -1))
            if seat < 0:
                seat = g.bid_asked
            phase = g.bid_phase
            was_grab = phase in ("grab", "regrab")
            res = g.bid(seat, bool(p.get("call")))
            if res == "ignore":
                return {"ok": False, "error": "还没轮到你"}
            if p.get("call"):
                self._voice.append("grab" if was_grab else "bid_call")
            else:
                self._voice.append("nograb" if was_grab else "bid_pass")
            self._sfx.append("bid")
            self.push(g.to_state(0, hint=g.hint))
            if g.phase == "play":
                self._ddz_maybe_ai()
            else:
                self._ddz_auto_bid()
            return {"ok": True}
        if act == "play":
            cards = [int(x) for x in (p.get("cards") or [])]
            if not g.play(0, cards):
                return {"ok": False, "error": "这手牌出不了"}
            key = ddz.combo_key(cards)
            left = len(g.hands[0])
            if key:
                self._voice.append(key)
            if 1 <= left <= 5:
                self._voice.append("left_%d" % left)
            pat = ddz.classify(cards)
            self._sfx.append("bomb" if pat and pat[0] in ("bomb", "rocket") else "move")
            self._ddz_save()
            self.push(g.to_state(0, hint=g.hint))
            if g.done:
                self._ddz_end()
            else:
                self._ddz_maybe_ai()
            return {"ok": True}
        if act == "pass":
            if not g.pass_turn(0):
                return {"ok": False, "error": "你必须领出"}
            self._voice.append("pass")
            self._sfx.append("move")
            self.push(g.to_state(0, hint=g.hint))
            self._ddz_maybe_ai()
            return {"ok": True}
        if act == "hint":
            last = g.last_type if (g.last_play and g.last_play[0] != 0) else None
            cands = [c for c in ddz.gen_plays(g.hands[0], last) if ddz.classify(c)]
            cands.sort(key=lambda c: (ddz.classify(c)[1], len(c)))
            if not cands:
                return {"ok": True, "cards": [], "indices": []}
            pick = cands[0]
            # 按「手牌里的具体位置」返回，别只回点数——四个 8 用 indexOf 会
            # 全指到同一张，提示选一个 8、老大再点另外三个就凑成 7 张 8。
            used = set()
            indices = []
            for c in pick:
                for i, x in enumerate(g.hands[0]):
                    if i not in used and x == c:
                        indices.append(i)
                        used.add(i)
                        break
            return {"ok": True, "cards": pick, "indices": indices}
        if act == "restart":
            # 再来一局：保留积分，只重发牌、倍率回到 1。
            if g is None:
                self.new()
            else:
                g.start()
                self._ddz_save()
                self.push(g.to_state(0, hint=g.hint))
                self._ddz_auto_bid()
            return {"ok": True}
        return {"ok": False}

    def _ddz_auto_bid(self) -> None:
        """电脑叫/抢地主：一次只走一家，隔 1.8~2.6 秒，让语音跟得上。"""
        g = self.dd
        if g is None or g.phase != "bid" or g.bid_asked < 0:
            return
        if g.bid_asked == 0:
            # 轮到老大，界面出「叫地主/抢地主」按钮
            self.push(g.to_state(0, hint=g.hint))
            return
        if self._ddz_bid_busy:
            return
        seat = g.bid_asked
        self._ddz_bid_busy = True

        def work():
            try:
                delay(1.8, 2.6)
                if g.phase != "bid" or g.bid_asked != seat:
                    return
                self.push(g.to_state(0, hint=("%s 想了想…" % g.SEATS[seat]), thinking=True))
                delay(0.35, 0.7)
                if g.phase != "bid" or g.bid_asked != seat:
                    return
                cnt = ddz.counts(g.hands[seat])
                strong = sum(1 for c in g.hands[seat] if c >= 15) + sum(
                    1 for _r, n in cnt.items() if n == 4)
                was_grab = g.bid_phase in ("grab", "regrab")
                call = strong >= (3 if was_grab else 2)
                res = g.bid(seat, call)
                if res == "ignore":
                    return
                if call:
                    self._voice.append("grab" if was_grab else "bid_call")
                else:
                    self._voice.append("nograb" if was_grab else "bid_pass")
                self._sfx.append("bid")
                self.push(g.to_state(0, hint=g.hint))
            except Exception as exc:  # noqa: BLE001
                log("斗地主叫牌出错：%r" % exc)
            finally:
                self._ddz_bid_busy = False
            if g.phase == "bid":
                self._ddz_auto_bid()
            elif g.phase == "play":
                self._ddz_maybe_ai()

        threading.Thread(target=work, daemon=True).start()

    def _ddz_maybe_ai(self) -> None:
        """一个常驻驱动线程：轮到泡泡/路人就自己走，直到轮回老大或这局结束。

        以前是「每走一步再递归开一个线程」，一旦某步 `pass_turn` 失败（该领出却想不要）
        就会原地打转——老大看到的就是「路人不出牌」。
        """
        g = self.dd
        if g is None or g.done or g.phase != "play" or g.turn == 0:
            return
        if getattr(self, "_ddz_busy", False):
            return
        self._ddz_busy = True

        def run():
            try:
                steps = 0
                while g and not g.done and g.phase == "play" and g.turn != 0 and steps < 200:
                    steps += 1
                    seat = g.turn
                    self.push(g.to_state(0, hint=("泡泡想了想…" if seat == 1 else "路人在想…"),
                                         thinking=True))
                    delay(1.8, 3.8)
                    if g.done or g.phase != "play" or g.turn != seat:
                        break
                    cards = g.ai_choose(seat)
                    # 候选制：轮到泡泡时，把合法出牌列成 A-D，让她自己选
                    if seat == 1:
                        try:
                            hand = list(g.hands[1])
                            last = (g.last_type if (g.last_play and g.last_play[0] != 1)
                                    else None)
                            plays = [c for c in ddz.gen_plays(hand, last) if ddz.classify(c)]
                            plays.sort(key=lambda c: (ddz.classify(c)[1], len(c)))
                            picks = []
                            if cards:
                                picks.append(list(cards))
                            limit = 1 if last is not None else 2
                            for c in plays[:limit]:
                                if c not in picks:
                                    picks.append(list(c))
                            if last is not None:
                                picks = picks[:1]
                            opts = ["出「%s」" % g.cards_text(c) for c in picks[:2]]
                            if last is not None:
                                opts.append("不要")
                            if len(opts) >= 2:
                                choice = self._model_choice(
                                    "你在和老大、路人斗地主。你手里：%s。上一手：%s。"
                                    "你想怎么出？" % (
                                        g.cards_text(hand),
                                        g.cards_text(g.last_play[1]) if g.last_play else "你先领出"),
                                    opts, fallback=0, timeout=5)
                                cards = picks[choice] if choice < len(picks) else None
                        except Exception as exc:  # noqa: BLE001
                            log("斗地主候选选择失败：%r" % exc)
                    ok = bool(cards) and g.play(seat, cards)
                    desc = ""
                    if ok:
                        desc = "你刚出了「%s」" % g.cards_text(cards)
                    else:
                        ok = g.pass_turn(seat)       # 跟不上就「不要」
                        if ok:
                            desc = "你刚才选择了「不要」"
                    if not ok:
                        low = min(g.hands[seat]) if g.hands[seat] else None   # 兜底：出最小的单张
                        ok = bool(low) and g.play(seat, [low])
                        if ok:
                            desc = "你刚出了「%s」" % g.cards_text([low])
                    if not ok:
                        log("斗地主卡住：座位 %d 既不能出也不能不要" % seat)
                        break
                    self._ddz_save()
                    if g.done:
                        self.push(g.to_state(0, hint=g.hint))
                        self._ddz_end()
                        break
                    if ok and desc.startswith("你刚出了"):
                        key = ddz.combo_key(cards)
                        left = len(g.hands[seat])
                        if key:
                            self._voice.append(key)
                        if 1 <= left <= 5:
                            self._voice.append("left_%d" % left)
                    elif desc:
                        self._voice.append("pass")
                    if self._sfx == []:
                        self._sfx.append("move")
                    self.push(g.to_state(0, hint=g.hint))
                    if seat == 1 and desc:
                        if g.landlord == 1:
                            role = "你是地主，老大和路人是两个农民，都是你对手"
                        elif g.landlord == 0:
                            role = "你是农民，和你一伙的是路人（队友），地主是老大"
                        else:
                            role = "你是农民，和你一伙的是老大（队友），地主是路人"
                        line = self.speak_fact(
                            "（斗地主）%s（这是你真实做的动作，别反着说）。%s。你手上还剩 %d 张。"
                            "像牌桌上那样说一句（15 字内）：得意、催他、嫌牌烂、或者护着队友。"
                            % (desc, role, len(g.hands[1])))
                        if line:
                            self.line = line
                            self.push(g.to_state(0, hint=line))
            except Exception as exc:  # noqa: BLE001
                log("斗地主驱动出错（这一局可能卡住）：%r" % exc)
            finally:
                self._ddz_busy = False

        threading.Thread(target=run, daemon=True).start()

    def _ddz_end(self) -> None:
        g = self.dd
        her_side = "landlord" if g.landlord == 1 else "farmers"
        win = (g.result == her_side)
        if g.landlord == 1:
            role = "你是地主，对手是老大和路人"
        elif g.landlord == 0:
            role = "你是农民，队友是路人，地主是老大"
        else:
            role = "你是农民，队友是老大，地主是路人"
        line = self.speak_fact(
            "（斗地主刚结束）%s。这局%s。用你的语气说一句（15 字内）：输了耍赖、赢了得意。"
            % (role, "你赢了" if win else "你输了"),
            fallback="这局不算，再来。", force=True)
        self._sfx.append("win" if win else "lose")
        if line:
            self.line = line
        self._record_end_ach(
            "ddz",
            "斗地主一局：%s，倍率 ×%d，结果%s。最终积分：你 %d、泡泡 %d、路人 %d。"
            % (role, g.multiplier, "你赢" if win else "你输",
               g.scores[0] if len(g.scores) > 0 else 0,
               g.scores[1] if len(g.scores) > 1 else 0,
               g.scores[2] if len(g.scores) > 2 else 0))
        self.push(g.to_state(0, hint=line or g.hint))

    def _ddz_save(self) -> None:
        g = self.dd
        if g is None:
            return
        saves = _load_saves()
        saves["ddz"] = {"card": True, "web": True, "state": {
            "hands": [list(h) for h in g.hands], "bottom": g.bottom,
            "landlord": g.landlord, "turn": g.turn,
            "last": ({"seat": g.last_play[0], "cards": g.last_play[1]} if g.last_play else None),
            "passes": g.passes, "phase": g.phase, "done": g.done, "result": g.result,
            "bid_seq": list(g.bid_seq), "bid_pos": g.bid_pos,
            "bid_caller": g.bid_caller, "bid_first": g.bid_first,
            "bid_phase": g.bid_phase, "bid_grabs": g.bid_grabs,
            "bid_asked": g.bid_asked,
            "scores": list(g.scores), "multiplier": g.multiplier,
            "bombs": g.bombs, "settled_scores": g.settled_scores,
            "log": list(g.log)[-20:],
        }, "saved_at": time.strftime("%Y-%m-%dT%H:%M:%S")}
        _write_saves(saves)

    # ---------- 存档 / 读档 ----------
    def _serialize(self) -> dict:
        k = self.kind
        if k == "xq" and self.xq:
            return {"board": list(self.xq.board), "turn": self.xq.turn,
                    "her_side": self.her_side, "undo_left": self._xq_undo_left,
                    "done": self.xq.done, "result": self.xq.result}
        if k == "ddz" and self.dd:
            g = self.dd
            return {"hands": [list(h) for h in g.hands], "bottom": list(g.bottom),
                    "landlord": g.landlord, "turn": g.turn,
                    "last": ({"seat": g.last_play[0], "cards": list(g.last_play[1])}
                             if g.last_play else None),
                    "passes": g.passes, "phase": g.phase, "done": g.done,
                    "result": g.result, "her_right": self.her_right,
                    "bid_seq": list(g.bid_seq), "bid_pos": g.bid_pos,
                    "bid_caller": g.bid_caller, "bid_first": g.bid_first,
                    "bid_phase": g.bid_phase, "bid_grabs": g.bid_grabs,
                    "bid_asked": g.bid_asked, "hint": g.hint,
                    "scores": list(g.scores), "multiplier": g.multiplier,
                    "bombs": g.bombs, "settled_scores": g.settled_scores,
                    "log": list(g.log)[-20:]}
        if k == "monopoly" and self.mono:
            return self.mono.to_dict()
        if k == "coop" and self.coop:
            c = self.coop
            return {"theme": c.theme, "desc": c.desc, "objs": list(c.objs),
                    "her_objs": list(c.her_objs), "a": list(c.a), "b": list(c.b),
                    "code": c.code, "found": list(c.found), "tries": c.tries,
                    "done": c.done, "win": c.win}
        if k in ("ttt", "gomoku") and self.mg:
            b = self.mg.board
            return {"board": list(b.board), "size": b.size, "done": b.done}
        if k == "fish" and self.fish:
            return self.fish.to_dict()
        if k == "uno" and self.uno:
            return self.uno.to_dict()
        if self.msgs:
            out = {"msgs": list(self.msgs), "log": list(self.tg_log),
                   "opts": list(self.tg_opts)}
            if k == "novel":
                out["novel"] = dict(getattr(self, "novel", {}) or {})
            return out
        return {}

    def _save_now(self) -> bool:
        data = _load_web_saves()
        payload = self._serialize()
        if not payload:
            return False
        payload["_at"] = time.strftime("%m-%d %H:%M")
        data[self.kind] = payload
        _write_web_saves(data)
        return True

    def _load_now(self, payload=None) -> bool:
        if payload is None:
            payload = _load_web_saves().get(self.kind)
        if not payload:
            return False
        k = self.kind
        try:
            if k == "monopoly" and self.mono:
                self.mono.load_dict(payload)
                self.push(self._mono_state())
            elif k == "xq" and self.xq:
                self.xq.board = list(payload["board"])
                self.xq.turn = payload["turn"]
                self.her_side = payload.get("her_side", "b")
                self._xq_undo_left = int(payload.get("undo_left", 3))
                self.xq.done = bool(payload.get("done"))
                self.xq.result = payload.get("result", "")
                self.push(self.xq.to_state(hint="读档了"))
            elif k == "ddz" and self.dd:
                g = self.dd
                g.hands = [list(h) for h in payload["hands"]]
                g.bottom = list(payload["bottom"])
                g.landlord = payload["landlord"]
                g.turn = payload["turn"]
                last = payload.get("last")
                g.last_play = (last["seat"], list(last["cards"])) if last else None
                g.last_type = ddz.classify(g.last_play[1]) if g.last_play else None
                g.passes = payload.get("passes", 0)
                g.phase = payload.get("phase", "play")
                g.done = bool(payload.get("done"))
                g.result = payload.get("result", "")
                self.her_right = payload.get("her_right", True)
                g.her_right = self.her_right
                g.bid_seq = list(payload.get("bid_seq") or [])
                g.bid_pos = int(payload.get("bid_pos") or 0)
                g.bid_caller = int(payload.get("bid_caller", -1))
                g.bid_first = int(payload.get("bid_first", -1))
                g.bid_phase = str(payload.get("bid_phase") or "call")
                g.bid_grabs = int(payload.get("bid_grabs") or 0)
                g.bid_asked = int(payload.get("bid_asked", -1))
                g.hint = str(payload.get("hint") or "")
                if payload.get("log"):
                    g.log = list(payload.get("log"))[-20:]
                # 积分以磁盘上的持久文件为准（跨窗口累计）；旧存档里的值只做兜底。
                g.scores = ddz.load_scores()
                if not any(g.scores) and payload.get("scores"):
                    g.scores = [max(0, int(x)) for x in payload.get("scores")[:3]]
                    while len(g.scores) < 3:
                        g.scores.append(0)
                g.multiplier = max(1, int(payload.get("multiplier") or 1))
                g.bombs = max(0, int(payload.get("bombs") or 0))
                g.settled_scores = bool(payload.get("settled_scores"))
                if g.phase == "bid" and (g.bid_asked < 0 or not g.bid_seq):
                    g.start()
                self.push(g.to_state(0, hint=g.hint or g.hint))
                if g.phase == "play" and g.turn != 0:
                    self._ddz_maybe_ai()
                elif g.phase == "bid":
                    self._ddz_auto_bid()
            elif k == "coop" and self.coop:
                c = self.coop
                c.theme = payload["theme"]; c.desc = payload.get("desc", "")
                c.objs = list(payload["objs"]); c.her_objs = list(payload["her_objs"])
                c.a = list(payload["a"]); c.b = list(payload["b"])
                c.code = payload.get("code", ""); c.found = list(payload["found"])
                c.tries = int(payload.get("tries", 0))
                c.done = bool(payload.get("done")); c.win = bool(payload.get("win"))
                self.push(self._coop_state())
            elif k in ("ttt", "gomoku") and self.mg:
                b = self.mg.board
                b.board = list(payload["board"]); b.size = payload["size"]
                b.done = bool(payload.get("done"))
                self.push(self._bd_state(hint="读档了"))
            elif k == "fish" and self.fish:
                self.fish.load_dict(payload)
                self.push(self._fish_state(hint="读档了"))
            elif k == "uno" and self.uno:
                self.uno.load_dict(payload)
                self.push(self._uno_state(hint="读档了"))
            else:
                self.msgs = list(payload.get("msgs") or [])
                self.tg_log = list(payload.get("log") or [])
                self.tg_opts = list(payload.get("opts") or [])
                if k == "novel":
                    ns = payload.get("novel")
                    if not isinstance(ns, dict) or not ns.get("stage"):
                        ns = {"stage": "active", "mode": "legacy",
                              "opening": "", "setting": ""}
                    ns = dict(ns)
                    if ns.get("stage") == "writing":
                        ns["stage"] = {"own": "await_opening",
                                       "setting": "await_setting"}.get(
                                           ns.get("mode"), "active")
                    self.novel = ns
                    if self.msgs:
                        # 旧存档也升级成新规则：聊天消息可以影响剧情；开头设定沿用原上下文
                        self.msgs[0]["content"] = TG.NOVEL_SYSTEM_ACTIVE
                self.push({"game": k, "log": list(self.tg_log), "options": list(self.tg_opts),
                           "thinking": False, "hint": "读档了"})
            return True
        except Exception as exc:  # noqa: BLE001
            log("读档失败：%r" % exc)
            return False

    # ---------- 文字 / 选项类 ----------
    def _tg_ask(self, text: str) -> str:
        self.msgs.append({"role": "user", "content": text})
        try:
            _max_tokens = 1600 if self.kind == "novel" else 1200
            data = _post(GATEWAY + "/v1/chat/completions", {
                "model": "deepseek-flash", "stream": False, "no_context": True,
                "no_speak": True, "no_local": True, "game": True,
                "max_tokens": _max_tokens, "temperature": 0.9, "messages": self.msgs,
            }, timeout=90)
            reply = ((data.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
        except Exception as exc:  # noqa: BLE001
            log("文字游戏请求失败：%r" % exc)
            reply = ""
        reply = str(reply).strip()
        if reply:
            self.msgs.append({"role": "assistant", "content": reply})
        return reply

    # ---------- 小说：开头方式 + 聊天消息改走向（2026-12-26） ----------
    def _novel_mode(self, mode: str) -> dict:
        mode = str(mode or "")
        if mode == "back":
            self.novel = {"stage": "choose", "mode": "", "opening": "",
                          "setting": "", "last_directive": ""}
            self.tg_opts = []
            self.tg_her_tip = ""
            self.tg_status = ""
            self._tg_push({"game": "novel", "log": list(self.tg_log), "options": [],
                           "thinking": False, "hint": "选一种开头方式"})
            return {"ok": True, "state": self.state}
        if mode == "auto":
            # 原来的玩法：她先出四个类型选项 → 四个角色选项 → 写开头；前两步保持原来的三步系统提示
            self.novel = {"stage": "auto_setup", "mode": "auto", "auto_step": 0,
                          "brief": "", "opening": "", "setting": "", "last_directive": ""}
            self.tg_opts = []
            self.tg_her_tip = ""
            self.tg_status = ""
            self.msgs = [{"role": "system", "content": TG.NOVEL_SYSTEM_AUTO}]
            self._tg_turn("（开始吧）", novel_kind="auto_start")
            return {"ok": True}
        if mode == "brief":
            # 2026-12-26 00:40：自己写开头和给设定合并成一个输入框，由她根据内容自行判断续写/开写
            self.novel = {"stage": "await_brief", "mode": "brief", "brief": "",
                          "opening": "", "setting": "", "last_directive": ""}
            self.tg_opts = []
            self.tg_her_tip = ""
            self.tg_status = ""
            msg = "行，把开头、设定，或者两样一起写给我都行。我会接着写。"
            self.tg_log.append({"who": "her", "text": msg})
            self.line = msg
            self._tg_push({"game": "novel", "log": list(self.tg_log), "options": [],
                           "thinking": False, "hint": "写下你的开头或设定"})
            return {"ok": True, "state": self.state}
        if mode not in ("own", "setting"):
            return {"ok": False, "error": "开头方式有误"}
        # 兼容旧调用方（own / setting）：仍可用分开的两个后端入口，新界面只发 brief
        self.novel.update({"stage": "await_opening" if mode == "own" else "await_setting",
                           "mode": mode, "opening": "", "setting": "", "last_directive": ""})
        self.tg_opts = []
        self.tg_her_tip = ""
        self.tg_status = ""
        msg = ("行，你写。写好了发给我，我顺着你的结尾接着往下写。"
               if mode == "own" else
               "设定拿来吧。世界、主角、想要的味道，想到什么写什么，我来写开头。")
        self.tg_log.append({"who": "her", "text": msg})
        self.line = msg
        self._tg_push({"game": "novel", "log": list(self.tg_log), "options": [],
                       "thinking": False,
                       "hint": "在下面写下你的开头" if mode == "own" else "在下面写下设定"})
        return {"ok": True, "state": self.state}

    def _novel_input(self, text: str) -> dict:
        """提交合并后的「开头/设定」或兼容旧 own/setting，然后让她写 200~400 字 + 四个选项。"""
        text = str(text or "").strip()
        stage = str((self.novel or {}).get("stage") or "")
        mode = str((self.novel or {}).get("mode") or "")
        if stage not in ("await_brief", "await_opening", "await_setting"):
            return {"ok": False, "error": "现在不是写开头/设定的阶段"}
        if not text:
            return {"ok": False, "error": "先写一点东西再让她动笔呀"}
        if stage == "await_brief":
            val = text[:3000]
            self.novel.update({"brief": val, "stage": "writing"})
            self.tg_log.append({"who": "you", "text": val, "kind": "brief"})
            self.msgs = [{"role": "system", "content": TG.NOVEL_SYSTEM_BRIEF}]
            ask = ("【老大交给你的开头 / 设定（可能是成型开头，可能只是设定，也可能两样都有）】\n" + val +
                   "\n\n【请动笔】你先自己判断：里面有成形正文，就当老大亲手写的开头，从最后一句续写，"
                   "不重写不复述；如果只是设定，就直接按这个设定写开头，不要反问、不要先出类型/角色题；"
                   "两样都有就接着正文写并遵守设定。写 200~400 字正文，再给四个后续选项 A/B/C/D。")
            self._tg_turn(ask, novel_kind="brief")
        elif mode == "own":
            val = text[:2500]
            self.novel.update({"opening": val, "stage": "writing"})
            self.tg_log.append({"who": "you", "text": val, "kind": "opening"})
            self.msgs = [{"role": "system", "content": TG.NOVEL_SYSTEM_OWN_OPENING}]
            ask = ("【老大亲手写的开头】\n" + val +
                   "\n\n【请接着写】请从这段开头的最后一句自然接着写下去，不要重写、复述或点评开头。"
                   "沿用开头的人称、场景、人物、语气和伏笔，写 200~400 字续写，再给四个后续选项。")
            self._tg_turn(ask, novel_kind="own_opening")
        else:
            val = text[:1500]
            self.novel.update({"setting": val, "stage": "writing"})
            self.tg_log.append({"who": "you", "text": val, "kind": "setting"})
            self.msgs = [{"role": "system", "content": TG.NOVEL_SYSTEM_SETTING}]
            ask = ("【老大给你的设定】\n" + val +
                   "\n\n【请直接动笔】按这个设定写小说的开头（200~400 字），再给四个后续选项。"
                   "不要先让我选类型/角色，也不要反问我，直接写故事。")
            self._tg_turn(ask, novel_kind="setting")
        return {"ok": True}

    def _novel_say(self, text: str) -> dict:
        """聊天框消息：开头输入阶段当输入；进入正文后当成对剧情的要求，她可采纳/部分采纳/拒绝。"""
        text = str(text or "").strip()
        if not text:
            return {"ok": False}
        stage = str((self.novel or {}).get("stage") or "")
        if stage in ("await_brief", "await_opening", "await_setting"):
            return self._novel_input(text)
        if stage == "auto_setup":
            return {"ok": False, "error": "先按选项选完类型和角色，等她动笔后再对剧情提要求吧～"}
        if stage not in ("active", "legacy"):
            return {"ok": False, "error": "先选一下开头怎么写吧"}
        val = text[:1000]
        self.tg_log.append({"who": "you", "text": val, "kind": "director"})
        self.tg_opts = []
        self.tg_her_tip = ""
        self.tg_status = ""
        self.novel.update({"stage": "writing", "last_directive": val[:500]})
        ask = ("【老大在聊天框里对接下来剧情提的要求/建议——你有自己的判断】\n" + val +
               "\n\n这不是闲聊：请认真考虑老大的话，但**不一定要全照他说的写**。"
               "觉得合理、能自然融入当前人物和故事，就采纳或部分采纳，并立刻写进接下来 200~400 字续写，"
               "让它真实改变事件/人物行动/氛围中的至少一处。"
               "要是觉得太突兀、会坏掉人物或逻辑，或者你不想这么写，也可以拒绝或只采纳你觉得好的部分，"
               "按自己的判断写下去；拒绝就拒绝，别嘴上说不要转头又偷偷照办，也别跳出故事长篇辩解。"
               "不管采纳、部分采纳还是拒绝，照常写 200~400 字正文（有人物动作、环境、对话）并给四个新选项 A/B/C/D。"
               "正文末尾另起一行只写：【本段回应】采纳：<28字内怎样写进了剧情>，"
               "或【本段回应】部分采纳：<28字内>，或【本段回应】拒绝：<28字内为什么、你想怎么写>。")
        self._tg_turn(ask, novel_kind="intervention")
        return {"ok": True}

    def _tg_push(self, st: dict) -> None:
        try:
            st["ident"] = self._ident()      # 头像/名字跟聊天窗口共用一份
        except Exception:  # noqa: BLE001
            pass
        if self.kind == "novel":
            st["novel"] = dict(getattr(self, "novel", {}) or {})
        if self.line:
            st["line"] = self.line
        if getattr(self, "tg_her_tip", ""):
            st["her_tip"] = self.tg_her_tip
        if getattr(self, "tg_status", ""):
            st["status"] = self.tg_status
        self.push(st)

    def _tg_turn(self, user_text: str, novel_kind: str = "") -> None:
        self.tg_busy = True
        self._tg_turn_id = int(getattr(self, "_tg_turn_id", 0)) + 1
        turn_id = self._tg_turn_id
        kind0 = self.kind
        self.tg_her_tip = ""
        self.tg_status = ""
        self._tg_push({"game": self.kind, "log": list(self.tg_log), "options": [],
                       "thinking": True, "hint": "（她正在想…）"})

        def work():
            reply = self._tg_ask(user_text)
            if self.kind != kind0 or turn_id != getattr(self, "_tg_turn_id", 0):
                return
            body, opts = _split_options(reply)
            if self.kind == "novel" and reply and len(opts) < 4:
                # 模型偶尔只顾写正文忘了把四个选项写全；不重写正文，只让它补四行选项
                try:
                    fix = self._tg_ask("（格式补全）你上一条小说回复的正文已经收到，但后面的四个选项没有按格式给全。"
                                       "请只补出四个紧接着的选项，严格四行：A. …、B. …、C. …、D. …，"
                                       "每行不超过16字；不要重复正文，不要写别的字。")
                    if self.kind != kind0 or turn_id != getattr(self, "_tg_turn_id", 0):
                        return
                    if fix:
                        _, more_opts = _split_options(fix)
                        if len(more_opts) >= 4:
                            opts = more_opts[:4]
                except Exception:  # noqa: BLE001
                    pass
            novel_note = ""
            if self.kind == "novel" and novel_kind == "intervention":
                mn = re.search(r"【本段回应】\s*([^\n]*)", reply)
                if mn:
                    novel_note = mn.group(1).strip()[:60]
                else:
                    mn2 = re.search(r"【本段已采纳】\s*([^\n]*)", reply)
                    if mn2:
                        novel_note = "采纳：" + mn2.group(1).strip()[:52]
            mtip = re.search(r"【她的建议】\s*([^\n]*)", reply)
            mstat = re.search(r"【状态】\s*([^\n]*)", reply)
            mtip_text = mtip.group(1).strip() if mtip else ""
            if self.kind == "novel":
                # 2026-12-26 00:40：小说不再把想法/倾向/回应摆顶部；改成她这条消息的正文后一段
                self.tg_her_tip = ""
                self.tg_status = ""
            else:
                self.tg_her_tip = mtip_text
                self.tg_status = (mstat.group(1).strip() if mstat else "")
                if self.tg_her_tip[:1] in "ABCD" and len(opts) >= 4:
                    idx = "ABCD".index(self.tg_her_tip[:1])
                    self.tg_her_tip = "倾向 %s：%s" % ("ABCD"[idx], opts[idx])
            body = re.sub(r"【状态】[^\n]*", "", body)
            body = re.sub(r"【她的建议】[^\n]*", "", body).strip()
            body = re.sub(r"【(?:本段回应|本段已采纳|本段回应)】[^\n]*", "", body).strip()
            # 老大要的：不要出现「我私心：」这种标签，直接把内容说出来
            # 小说例外：正文后明确要保留「泡泡的私心：」这一段，不能把「私心：」当标签删掉
            if self.kind != "novel":
                body = re.sub(r"^\s*(?:我(?:的)?私心|私心)\s*[:：]\s*", "", body, flags=re.M)
                body = re.sub(r"(?m)^\s*(?:我(?:的)?私心|私心)\s*[:：]\s*", "", body)
                body = re.sub(r"(?:我(?:的)?私心|私心)\s*[:：]\s*", "", body)
            if self.kind == "novel":
                if mtip_text and "泡泡的私心" not in body and "泡泡的想法" not in body:
                    body = (body.rstrip() + "\n\n——泡泡的私心：" + mtip_text[:120]).strip()
                if novel_note:
                    body = (body.rstrip() + "\n\n——她的回应：" + novel_note[:160]).strip()
            if not reply:
                body = "……嗯，我刚刚走神了，再说一次？"
            self.tg_log.append({"who": "her", "text": body})
            try:
                first = body.split("\n", 1)[0].strip()
                if first:
                    self.line = body[:400]
                    # 念完整一段，不要只念第一行（以前「说一半就没了」就是这里）
                    self._speak(body)
            except Exception:  # noqa: BLE001
                pass
            if self.kind == "shop":
                for n in (2, 3, 4):
                    if ("进入第 %d 阶段" % n) in body or ("第 %d 阶段" % n) in body:
                        award("shop%d" % n)
            if self.kind == "detective" and "指认" in body:
                award("detective")
            if self.kind == "novel" and len([m for m in self.tg_log if m["who"] == "you"]) >= 10:
                award("novel10")
            if len([m for m in self.tg_log if m["who"] == "you"]) >= 10:
                award("regular")
            # 文字/选择游戏：打到她觉得收尾、或者够多轮，就记一条成就
            self._tg_maybe_achievement(body)
            if self.kind == "novel":
                if novel_kind in ("own_opening", "setting", "brief"):
                    if reply:
                        self.novel["stage"] = "active"
                        if self.msgs:
                            self.msgs[0]["content"] = TG.NOVEL_SYSTEM_ACTIVE
                    else:
                        self.novel["stage"] = {"own_opening": "await_opening",
                                               "setting": "await_setting",
                                               "brief": "await_brief"}[novel_kind]
                elif novel_kind in ("auto_start", "auto_setup"):
                    if not reply:
                        self.novel["stage"] = "choose"
                    elif novel_kind == "auto_start":
                        self.novel["auto_step"] = 0
                    else:
                        self.novel["auto_step"] = int(self.novel.get("auto_step") or 0) + 1
                        # 原玩法：第1次选项=选小说类型 → 她出角色；第2次选项=选角色 → 她写开头。之后切正文系统提示
                        if self.novel["auto_step"] >= 2:
                            self.novel["stage"] = "active"
                            if self.msgs:
                                self.msgs[0]["content"] = TG.NOVEL_SYSTEM_ACTIVE
                elif novel_kind == "intervention":
                    self.novel["stage"] = "active"
            self.tg_opts = []
            self.tg_busy = False
            self._tg_push({"game": self.kind, "log": list(self.tg_log), "options": [],
                           "thinking": False,
                           "hint": ("（选项 5 秒后出来…）" if opts else "直接跟她说话")})
            if opts:
                def show_opts():
                    time.sleep(5.0)
                    if turn_id != getattr(self, "_tg_turn_id", 0):
                        return
                    self.tg_opts = list(opts)
                    self._tg_push({"game": self.kind, "log": list(self.tg_log),
                                   "options": list(opts), "thinking": False,
                                   "hint": "选一个继续"})
                threading.Thread(target=show_opts, daemon=True, name="tg-options").start()

        threading.Thread(target=work, daemon=True).start()

    def _tg_maybe_achievement(self, body: str) -> None:
        if getattr(self, "_ach_done", False):
            return
        turns = sum(1 for m in self.tg_log if m.get("who") == "you") + 1
        ended = any(k in body for k in (
            "【完】", "—完—", "——完——", "结局", "完结", "落幕", "通关", "THE END", "全剧终",
            "本章完", "逃出去", "判决", "最终评估", "收尾", "结案", "破案", "真结局", "揭晓"))
        if self.kind == "detective" and "指认" in body:
            ended = True
        if not ended and turns < 10:
            return
        recent = " / ".join(str(m.get("text") or "")[:60]
                            for m in self.tg_log[-3:] if m.get("who") == "her")
        detail = "「%s」打到第 %d 回合%s。最后一段：%s" % (
            _game_name(self.kind), turns, "，故事收尾了" if ended else "", recent)
        rec = self._record_end_ach(self.kind, detail)
        if rec:
            self.tg_log.append({"who": "ach", "text": "%s：%s" % (
                rec.get("title") or "一局回忆", rec.get("content") or "")})

    def _rps_hit(self, p: dict) -> dict:
        act = str(p.get("act") or "")
        if act == "restart":
            return self.new()
        if act != "choice":
            return {"ok": False}
        i = int(p.get("i", -1))
        if not (0 <= i < len(self.tg_opts)):
            return {"ok": False}
        if getattr(self, "rps_done", False):
            if i == 0:
                return self.new()
            return {"ok": True, "state": self._open_kind("home")}
        moves = ["石头", "剪刀", "布"]
        you = i
        her = random.randrange(3)
        if (you - her) % 3 == 0:
            res = "平局"
            line = "都是%s，平局，再来。" % moves[you]
        elif (you - her) % 3 == 1:
            res = "你赢"
            self.rps_score[0] += 1
            line = "你%s，我%s——这局算你赢。" % (moves[you], moves[her])
        else:
            res = "她赢"
            self.rps_score[1] += 1
            line = "你%s，我%s——哼，我赢。" % (moves[you], moves[her])
        self.tg_log.append({"who": "you", "text": moves[you]})
        self.tg_log.append({"who": "her", "text": line})
        self.line = line
        self._speak(line)
        done = max(self.rps_score) >= 2
        if done:
            self.rps_done = True
            self.tg_her_tip = ""
            self.tg_opts = ["再来一局", "返回"]
            self._record_end_ach(
                "rps", "猜拳：三局两胜，你 %d 局、泡泡 %d 局，%s。"
                % (self.rps_score[0], self.rps_score[1], res))
        else:
            self.tg_opts = ["石头", "剪刀", "布"]
        self._tg_push({"game": "rps", "log": list(self.tg_log),
                       "options": list(self.tg_opts), "thinking": False,
                       "hint": ("你 %d : %d 泡泡" % (self.rps_score[0], self.rps_score[1]))
                       + ("" if not done else " ｜ 打完了")})
        return {"ok": True, "state": self.state}

    def _tg_hit(self, p: dict) -> dict:
        act = str(p.get("act") or "")
        if self.kind == "rps":
            return self._rps_hit(p)
        if act == "restart":
            self.kind = str(p.get("game") or self.kind)
            return self.new()
        if self.tg_busy:
            return {"ok": False, "error": "她还在想"}
        if self.kind == "novel" and act in ("novel_mode", "novel_input"):
            if act == "novel_mode":
                return self._novel_mode(str(p.get("mode") or ""))
            return self._novel_input(str(p.get("text") or ""))
        if act == "choice":
            i = int(p.get("i", -1))
            if not (0 <= i < len(self.tg_opts)):
                return {"ok": False, "error": "没这个选项"}
            label = "ABCD"[i]
            text = self.tg_opts[i]
            self.tg_log.append({"who": "you", "text": "%s. %s" % (label, text)})
            _nk = ("auto_setup" if self.kind == "novel"
                   and str((self.novel or {}).get("stage") or "") == "auto_setup" else "")
            self._tg_turn("我选 %s：%s" % (label, text), novel_kind=_nk)
            return {"ok": True}
        if act == "say":
            text = str(p.get("text") or "").strip()
            if not text:
                return {"ok": False}
            if self.kind == "novel":
                return self._novel_say(text)
            self.tg_log.append({"who": "you", "text": text})
            self._tg_turn(text)
            return {"ok": True}
        return {"ok": False}

    def _pet_anim(self, name: str) -> None:
        """让桌宠真的动一下（网关 /game/action 会把动作发给桌宠）。"""
        try:
            import urllib.request as _u
            body = json.dumps({"name": name}).encode()
            req = _u.Request("http://127.0.0.1:9888/game/action", data=body,
                             headers={"Content-Type": "application/json"})
            _u.urlopen(req, timeout=2).read()
        except Exception:  # noqa: BLE001
            pass

    def _bt_event_voice(self, lines: list) -> None:
        txt = " ".join(lines or [])
        if "打它脸" in txt:
            self._speak_async("打它脸！")

    def _bt_anim_for(self, lines: list) -> None:
        txt = " ".join(lines or [])
        if "泡泡 用" in txt or "泡泡 打" in txt:
            self._pet_anim("元气挥手")
        elif "打了 泡泡" in txt or "泡泡 被" in txt:
            self._pet_anim("害羞惊讶")
        if "清完" in txt or "门开" in txt:
            self._pet_anim("开心跃动")

    def _bt_maybe_intent(self) -> None:
        if not self.bt or not self.bt.players:
            return
        if random.random() > 0.4:
            return
        her = self.bt.players[1]
        ready = [BT.SKILLS[k]["name"] for k in her["skills"]
                 if k in BT.SKILLS and her["cds"].get(k, 0) == 0]
        if not ready:
            return
        self.line = "这回合我想用「%s」，你觉得呢？" % random.choice(ready)
        self._speak_async(self.line)
        # 动画结束后才走到这里：把这句话推给界面（不然只有声音、记录里没有）
        try:
            self.push(self.bt.to_state())
        except Exception:  # noqa: BLE001
            pass

    def _bt_say_turn(self, r: dict) -> None:
        """根据这一回合发生的事，让她说一句（后台，别卡界面）。"""
        log = " ".join((r.get("log") or [])[-6:])
        if not log:
            return

        # 日志里的「你」= 老大、「泡泡」= 我自己，喂给她之前必须先换人称
        for a, b in (("泡泡", "我"), ("你 ", "老大 "), ("你，", "老大，"), ("你。", "老大。")):
            log = log.replace(a, b)
        def work():
            line = self.speak_fact(
                "你是桌宠泡泡（蓝色鲸鱼娘）。日志里的「我」就是你，「老大」是你的队友。"
                "这一回合：%s\n用第一人称说一句（10~18 字），称队友为「老大」，别念数值。" % log,
                force=True)
            if line:
                self.line = line
                st = self.bt.to_state() if self.bt else {}
                st["coop"] = list(self.bt.coop) if self.bt else []
                self.push(st)

        threading.Thread(target=work, daemon=True).start()

    def _bt_plan_later(self) -> None:
        try:
            if self.bt is not None and not getattr(self.bt, "dead", False):
                self._bt_plan()
        except Exception:  # noqa: BLE001
            pass

    def _bt_plan(self) -> None:
        """每波开头她可能先说打算用什么（有时候不说）。"""
        if random.random() < 0.35 or not self.bt or not self.bt.players:
            return
        her = self.bt.players[1]
        skills = [BT.SKILLS[s]["name"] for s in her["skills"] if s in BT.SKILLS]
        if skills:
            self.line = "这波我想用「%s」，你觉得呢？" % random.choice(skills)
            self._speak_async(self.line)

    # ---------- 合作打怪 ----------
    def _bt_new(self) -> dict:
        self.bt = None
        self.bt_boss = None
        self._bt_her_cls = None
        self._bt_mood_cache = None
        self._bt_end_recorded = False
        self._bt_pending_say = None
        self._ach_done = False
        self._last_ach = None
        self.line = "今天想打点什么？"
        return self.push(self._bt_menu_state())

    def _bt_menu_state(self) -> dict:
        st = self._bt_stats()
        last = dict(st.get("last") or {})
        if last.get("my_cls") in BT.CLASSES:
            last["my_name"] = BT.CLASSES[last["my_cls"]]["name"]
        if last.get("her_cls") in BT.CLASSES:
            last["her_name"] = BT.CLASSES[last["her_cls"]]["name"]
        return {"game": "battle", "phase": "menu",
                "stats": st, "loot": st.get("loot", 0),
                "last": last,
                "story_unlocked": BST.unlocked_count(BST.story_clears_from_stats(st)),
                "story_total": BST.VOLUME_COUNT,
                "hint": "开始游戏 / BOSS挑战 / 商店 / 图鉴"}

    def _bt_class_state(self) -> dict:
        self.bt = BT.Battle()
        self.bt_boss = None
        self._bt_her_cls = None
        self._bt_mood_cache = None
        self._bt_end_recorded = False
        self._bt_pending_say = None
        st = {"game": "battle", "phase": "class",
              "classes": [{"id": k, "name": v["name"].split("·")[1], "full": v["name"],
                           "elem": BT.ELEM_CN[v["elem"]], "hp": v["hp"], "atk": v["atk"],
                           "spd": v["spd"], "crit": v["crit"], "passive": v["passive"],
                           "skills": [{"name": BT.SKILLS[x]["name"],
                                       "desc": BT.SKILLS[x].get("desc", "")}
                                      for x in v["skills"]]}
                          for k, v in BT.CLASSES.items()],
              "her_class": None,
              "stats": self._bt_stats(),
              "hint": "先商量商量，再决定谁先选。"}
        self.line = "你想玩什么？想让我先选也行。"
        self._bt_refresh_mood()
        return self.push(st)

    def _bt_menu_state_for_push(self) -> dict:
        return self.push(self._bt_menu_state())

    def _bt_class_state_push(self) -> dict:
        self._bt_class_state()
        st = self._bt_new_class_state()
        last = self._bt_stats().get("last") or {}
        if last.get("her_cls"):
            self.line = "上次咱俩是%s配%s，倒在%s。这次换点花样？" % (
                BT.CLASSES.get(last.get("my_cls"), {}).get("name", "?"),
                BT.CLASSES.get(last.get("her_cls"), {}).get("name", "?"),
                last.get("died_at") or "半路")
        else:
            self.line = "你想玩什么？想让我先选也行。"
        return self.push(st)

    def _bt_shop_state(self) -> dict:
        data = self._bt_stats()
        return {"game": "battle", "phase": "shop", "loot": data.get("loot", 0),
                "goods": [
                    {"id": "potion", "name": "回血药", "price": 2, "desc": "下一局开局多一瓶回血药"},
                    {"id": "revive", "name": "复活符", "price": 4, "desc": "下一局开局多一张复活符"},
                    {"id": "power", "name": "攻击药", "price": 2, "desc": "下一局开局多一瓶攻击药"},
                    {"id": "skin_swim", "name": "泳装皮肤", "price": 30, "desc": "蓝白泳装，夏天限定", "icon": "skin_swim"},
                    {"id": "skin_gala", "name": "晚礼服皮肤", "price": 35, "desc": "深蓝晚礼服，气场全开", "icon": "skin_gala"},
                    {"id": "skin_battle", "name": "战斗服皮肤", "price": 40, "desc": "轻甲战斗服，飒", "icon": "skin_battle"},
                ],
                "skins": data.get("skins", []), "skin": data.get("skin", ""),
                "hint": "战利品可以在商店花"}

    def _bt_buy(self, key: str) -> dict:
        data = self._bt_stats()
        prices = {"potion": 2, "revive": 4, "power": 2, "skin_gold": 6}
        if key.startswith("skin_"):
            prices[key] = {"skin_swim": 30, "skin_gala": 35, "skin_battle": 40}.get(key, 4)
        if key not in prices:
            return self.push(self._bt_shop_state())
        loot = int(data.get("loot", 0))
        if loot < prices[key]:
            return self.push(self._bt_shop_state())
        data["loot"] = loot - prices[key]
        if key.startswith("skin_"):
            skins = data.setdefault("skins", [])
            if key not in skins:
                skins.append(key)
            self._bt_save_stats(data)
            return self.push(self._bt_shop_state())
        bag = data.setdefault("bag", {})
        bag[key] = bag.get(key, 0) + 1
        self._bt_save_stats(data)
        st = self._bt_shop_state()
        st["bag"] = bag
        return self.push(st)

    def _bt_codex_state(self) -> dict:
        data = self._bt_stats()
        seen = set(data.get("codex") or [])
        story_clears = BST.story_clears_from_stats(data)
        entries = []
        for elem, names in BT.MONSTER_NAMES.items():
            for pers, nm in names.items():
                if pers == "normal":
                    entries.append((nm, BT.ELEM_CN[elem], "常见"))
        for k, v in BT.SPECIALS.items():
            entries.append((v["name"], BT.ELEM_CN[v["elem"]], "特殊"))
        for k, v in BT.RARES.items():
            entries.append((v["name"], BT.ELEM_CN[v["elem"]], "稀有"))
        for elem, nm in BT.BOSS_NAMES.items():
            entries.append((nm, BT.ELEM_CN[elem], "BOSS"))
        return {"game": "battle", "phase": "codex",
                "entries": [{"name": n, "elem": e, "kind": k, "seen": n in seen,
                             "icon": BT.codex_icon(n)}
                            for n, e, k in entries],
                "codex_count": len(seen),
                # 2026-12-25：图鉴里除了怪，还有八卷通关故事；第2轮起每轮解封一卷
                "stories": BST.codex_volumes(story_clears),
                "story_unlocked": BST.unlocked_count(story_clears),
                "story_total": BST.VOLUME_COUNT,
                "story_clears": story_clears,
                "best_round": int(data.get("best_round", 0) or 0)}

    def _bt_start_boss(self) -> dict:
        data = self._bt_stats()
        load = data.get("last_loadout")
        if not load:
            return self.push({"game": "battle", "phase": "menu", "stats": data,
                              "loot": data.get("loot", 0),
                              "hint": "先打一局，通关或失败都能记录一次配置"})
        my_cls = load.get("cls") or "fire"
        last = data.get("last") or {}
        her_cls = last.get("her_cls") or self._bt_complement(my_cls)
        if her_cls not in BT.CLASSES:
            her_cls = self._bt_complement(my_cls)
        b = BT.Battle()
        b.start(my_cls, her_cls)
        me = b.players[0]
        me["skills"] = [s for s in load.get("skills") or ["basic"] if s in BT.SKILLS or s in BT.ULT_INDEX] or ["basic"]
        me["levels"] = {s: 1 for s in me["skills"]}
        me["maxhp"] = int(load.get("hp", me["maxhp"]))
        me["hp"] = me["maxhp"]
        me["atk"] = int(load.get("atk", me["atk"]))
        b.players[1]["skills"] = list(
            (data.get("last_her") or {}).get("skills")
            or BT.CLASSES[her_cls]["skills"][:3])
        b.players[1]["skills"] = [s for s in b.players[1]["skills"]
                                  if s in BT.SKILLS or s in BT.ULT_INDEX] or ["basic"]
        b.players[1]["levels"] = {s: 1 for s in b.players[1]["skills"]}
        b.players[1]["atk"] = int((data.get("last_her") or {}).get("atk", b.players[1]["atk"]))
        b.players[1]["maxhp"] = int((data.get("last_her") or {}).get("hp", b.players[1]["maxhp"]))
        b.players[1]["hp"] = b.players[1]["maxhp"]
        b.start_boss("normal", "elite")
        self.bt = b
        self.bt_boss = None
        self._bt_boss_mode = True
        self._bt_end_recorded = False
        self._bt_pending_say = None
        self._ach_done = False
        self._last_ach = None
        self.line = "BOSS挑战：你俩一起上，看能打掉几层。"
        return self.push(self._bt_state({}))

    def _bt_boss_act(self, skill: str) -> dict:
        if not self.bt_boss:
            return self._bt_menu_state_for_push()
        r = self.bt_boss.act(skill)
        st = self.bt_boss.to_state()
        if self.bt_boss.done:
            data = self._bt_stats()
            data["best_layer"] = max(int(data.get("best_layer", 0)), self.bt_boss.score)
            self._bt_save_stats(data)
            st["best_layer"] = data["best_layer"]
            self._record_end_ach(
                "bossrun", "BOSS挑战：打掉 %d 层，最高记录 %d 层。"
                % (self.bt_boss.score, data["best_layer"]))
        return self.push(st)

    def _bt_complement(self, my_cls: str) -> str:
        need = {"fire": "water", "thunder": "rock", "water": "thunder",
                "rock": "water", "grass": "fire", "wind": "rock"}.get(my_cls, "water")
        return need

    def _bt_new_class_state(self) -> dict:
        hc = self._bt_her_cls
        return {"game": "battle", "phase": "class",
                "classes": [{"id": k, "name": v["name"].split("·")[1], "full": v["name"],
                             "elem": BT.ELEM_CN[v["elem"]], "hp": v["hp"], "atk": v["atk"],
                             "spd": v["spd"], "crit": v["crit"], "passive": v["passive"],
                             "skills": [{"name": BT.SKILLS[x]["name"],
                                         "desc": BT.SKILLS[x].get("desc", "")}
                                        for x in v["skills"]]}
                            for k, v in BT.CLASSES.items()],
                "her_class": ({"id": hc, "name": BT.CLASSES[hc]["name"].split("·")[1],
                               "full": BT.CLASSES[hc]["name"],
                               "elem": BT.ELEM_CN[BT.CLASSES[hc]["elem"]],
                               "passive": BT.CLASSES[hc]["passive"],
                               "skills": [{"name": BT.SKILLS[x]["name"],
                                           "desc": BT.SKILLS[x].get("desc", "")}
                                          for x in BT.CLASSES[hc]["skills"]]} if hc else None),
                "stats": self._bt_stats(),
                "hint": "她先挑了，你来。" if hc else "先商量，或者让她先选。"}

    def _bt_stats_path(self) -> str:
        return os.path.join(BASE, "battle_stats.json")

    def _bt_save_stats(self, data: dict) -> None:
        try:
            with open(self._bt_stats_path(), "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=1)
        except OSError:
            pass

    def _bt_stats(self) -> dict:
        try:
            with open(self._bt_stats_path(), "r", encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return {"best_round": 0, "runs": 0, "kills": 0, "codex": [], "story_clears": 0}

    def _bt_record_run(self) -> None:
        try:
            data = self._bt_stats()
            data["runs"] = int(data.get("runs", 0)) + 1
            with open(self._bt_stats_path(), "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=1)
        except OSError:
            pass

    def _bt_record_end(self) -> None:
        try:
            data = self._bt_stats()
            b = self.bt
            if b:
                data["loot"] = int(data.get("loot", 0)) + getattr(b, "loot", 0)
                me = b.players[0] if b.players else {}
                her = b.players[1] if len(b.players) > 1 else {}
                data["last"] = {"my_cls": me.get("cls"), "her_cls": her.get("cls"),
                                "died_at": ("BOSS第%d层" % b.boss_layer if getattr(b, "boss_mode", False)
                                            else "第%d轮第%d波" % (b.rounds, b.wave)),
                                "round": b.cleared_rounds}
                if (b.cleared_rounds or 0) >= 1:
                    award("bt_round")
                if len(data.get("codex") or []) >= 10:
                    award("bt_codex")
                data["last_loadout"] = {
                    "cls": me.get("cls"), "hp": me.get("maxhp"), "atk": me.get("atk"),
                    "spd": me.get("spd"), "crit": me.get("crit"),
                    "skills": list(me.get("skills") or ["basic"])}
                data["last_her"] = {
                    "cls": her.get("cls"), "hp": her.get("maxhp"), "atk": her.get("atk"),
                    "spd": her.get("spd"), "crit": her.get("crit"),
                    "skills": list(her.get("skills") or ["basic"])}
                data["best_round"] = max(int(data.get("best_round", 0)), b.cleared_rounds or 0)
                codex = set(data.get("codex") or [])
                codex.update(m["name"] for m in b.monsters)
                data["codex"] = sorted(codex)
            with open(self._bt_stats_path(), "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=1)
        except OSError:
            pass

    def _bt_refresh_mood(self) -> None:
        """后台问模型「难度/性格」，不阻塞界面（之前卡死就是因为它同步等模型）。"""
        def work():
            try:
                line = ask_line(
                    "（你在跟老大合作打怪）只输出一行 JSON：difficulty 是 easy/normal/hard，"
                    "personality 是 quick/tanky/swarm/elite，不要别的字。")
                import json as _j
                data = _j.loads(line[line.find("{"):line.rfind("}") + 1])
                d = str(data.get("difficulty") or "normal")
                p = str(data.get("personality") or "normal")
                if d not in ("easy", "normal", "hard"):
                    d = "normal"
                if p not in ("quick", "tanky", "swarm", "elite"):
                    p = "normal"
                self._bt_mood_cache = (d, p)
            except Exception:  # noqa: BLE001
                pass
        threading.Thread(target=work, daemon=True).start()

    def _bt_release_hold(self) -> None:
        hold = getattr(self, "_bt_hold_phase", None)
        if not hold:
            return
        self._bt_hold_phase = None
        try:
            if self.bt is not None:
                self.bt.phase = hold
                self.push(self._bt_state({}))
        except Exception as exc:  # noqa: BLE001
            log("打怪放行选项失败：%r" % exc)

    def _bt_hit(self, p: dict) -> dict:
        act = str(p.get("act") or "")
        if act == "resume_battle":
            save = _bt_load_save()
            if not save.get("my_cls"):
                return {"ok": True, "state": self._bt_class_state_push()}
            try:
                self.bt = self._bt_build_from_save(save)
            except Exception as exc:  # noqa: BLE001
                log("合作打怪读档失败：%r" % exc)
                _bt_write_save({})
                return {"ok": True, "state": self._bt_class_state_push()}
            self._bt_her_cls = save.get("her_cls")
            self.bt_boss = None
            self._bt_end_recorded = False
            self._bt_pending_say = None
            self._bt_save_progress()
            self.line = "接着上次：第 %d 轮第 %d 波，继续。" % (self.bt.rounds, self.bt.wave)
            return {"ok": True, "state": self._bt_push_battle()}
        if act == "discard_save":
            _bt_write_save({})
            return {"ok": True, "state": self._bt_class_state_push()}
        if act == "menu":
            return {"ok": True, "state": self._bt_menu_state_for_push()}
        if act == "start_run":
            save = _bt_load_save()
            if save.get("my_cls"):
                return {"ok": True, "state": self.push({
                    "game": "battle", "phase": "resume_battle",
                    "save": {"rounds": save.get("rounds", 1), "wave": save.get("wave", 1),
                             "my_cls": save.get("my_cls"), "her_cls": save.get("her_cls"),
                             "level": (save.get("me") or save).get("level", 1)}})}
            return {"ok": True, "state": self._bt_class_state_push()}
        if act == "shop":
            return {"ok": True, "state": self.push(self._bt_shop_state())}
        if act == "equip_skin":
            data = self._bt_stats()
            key = str(p.get("key") or "")
            if key in (data.get("skins") or []):
                data["skin"] = key
                self._bt_save_stats(data)
            return {"ok": True, "state": self.push(self._bt_shop_state())}
        if act == "unequip_skin":
            data = self._bt_stats()
            data["skin"] = ""
            self._bt_save_stats(data)
            return {"ok": True, "state": self.push(self._bt_shop_state())}
        if act == "buy":
            return {"ok": True, "state": self._bt_buy(str(p.get("key") or ""))}
        if act == "codex":
            return {"ok": True, "state": self.push(self._bt_codex_state())}
        if act == "start_boss":
            return {"ok": True, "state": self._bt_start_boss()}
        if act == "boss_act":
            return {"ok": True, "state": self._bt_boss_act(str(p.get("skill") or "basic"))}
        b = self.bt
        if b is None:
            return {"ok": False}
        if act == "her_pick":
            self._bt_her_cls = self.bt.her_pick_class()
            st = self._bt_new_class_state()
            self.line = "那我先挑了：%s。你挑个能跟我搭的。" % BT.CLASSES[self._bt_her_cls]["name"]
            self._speak_async(self.line)
            return {"ok": True, "state": self.push(st)}
        if act == "class":
            cls = str(p.get("cls") or "")
            if cls not in BT.CLASSES:
                return {"ok": False, "error": "没这个职业"}
            her = self._bt_her_cls or random.choice(list(BT.CLASSES))
            self._bt_her_cls = her
            b.start(cls, her)
            self._bt_record_run()
            award("bt_first")
            self._bt_coop = list(b.coop)
            return {"ok": True, "state": self._bt_begin_wave()}
        if act == "next_wave":
            if not b.next_wave():
                return {"ok": False, "error": "现在不在清波画面"}
            self._bt_save_progress()
            self.line = "第 %d 轮第 %d 波，走。" % (b.rounds, b.wave)
            return {"ok": True, "state": self._bt_state({})}
        if act == "pick":
            if b.phase != "pick":
                return {"ok": False, "error": "现在不是选技能的时候"}
            sk = str(p.get("skill") or "")
            me = b.players[0]
            if sk and sk not in me["skills"] and sk in BT.CLASSES[me["cls"]]["skills"]:
                me["skills"].append(sk)
                me["levels"][sk] = 1
                me["cds"][sk] = 0
            her = b.players[1]
            pair = b._offer_pair(1)
            if pair:
                her["skills"].append(pair[0])
                her["levels"].setdefault(pair[0], 1)
                her["cds"][pair[0]] = 0
            b.phase = "battle"
            self._bt_save_progress()
            return {"ok": True, "state": self._bt_state({})}
        if act == "ultimate":
            uid = str(p.get("id") or "")
            if not b.pick_ultimate(uid):
                return {"ok": False, "error": "没这个大招"}
            self._bt_save_progress()
            self.line = "你选了大招「%s」。" % BT.ULT_INDEX[uid]["name"]
            return {"ok": True, "state": self._bt_state({})}
        if act == "act":
            my_action = {"kind": str(p.get("kind") or "skill"),
                         "skill": p.get("skill"),
                         "item": p.get("item"),
                         "target": p.get("target") or "first"}
            self._bt_choose_her_action(my_action, b)
            r = b.turn(my_action)
            decide = b.phase in ("wave_clear", "pick", "reward", "ultimate", "settle")
            st = self._bt_state(r, hold=decide)
            if decide:
                # 兜底：前端这一回合要是一条战况都没有（不动画），after_anim 不会来，
                # 2.5 秒后自己放行，不能让选项永远出不来。
                threading.Timer(2.5, self._bt_release_hold).start()
            self._bt_save_progress()
            self._bt_anim_for(r.get("log") or [])
            self._bt_event_voice(r.get("log") or [])
            # 等她这一回合所有战况行都放完（前端动画结束会发 after_anim），
            # 再让她说「这回合想干嘛」和战后感想。
            self._bt_pending_say = {"log": list(r.get("log") or b.log[-40:]),
                                    "wave_clear": bool(r.get("wave_clear"))}
            if r.get("wave_clear"):
                return {"ok": True, "state": st}
            return {"ok": bool(r.get("ok")), "state": st}
        if act == "after_anim":
            pending = self._bt_pending_say
            self._bt_pending_say = None
            if pending:
                self._bt_maybe_intent()
                self._bt_say_turn(pending)
            hold = getattr(self, "_bt_hold_phase", None)
            if hold:
                # 动画/战况都放完了，才把「选技能 / 选道具 / 清波 / 结算」放出来
                self._bt_hold_phase = None
                self.bt.phase = hold
                return {"ok": True, "state": self._bt_state({})}
            return {"ok": True}
        if act == "upgrade_coop":
            ok = b.upgrade_coop(int(p.get("i", -1)))
            if ok:
                self._bt_save_progress()
            return {"ok": ok, "state": self._bt_state({})}
        if act == "upgrade":
            ok = b.upgrade_skill(b.players[0], str(p.get("skill") or ""))
            if ok:
                self._bt_save_progress()
            return {"ok": ok, "state": self._bt_state({})}
        if act == "alloc":
            stat = str(p.get("stat") or "")
            if b.points <= 0 or stat not in ("hp", "atk", "spd", "crit"):
                return {"ok": False, "error": "没点数"}
            b.points -= 1
            me = b.players[0]
            if stat == "hp":
                me["maxhp"] += 12
                me["hp"] += 12
            elif stat == "atk":
                me["atk"] += 3
            elif stat == "spd":
                me["spd"] += 1
            else:
                me["crit"] += 2
            self._bt_save_progress()
            return {"ok": True, "state": self._bt_state({})}
        if act == "item_pick":
            key = str(p.get("key") or "")
            if not b.take_item(key):
                return {"ok": False, "error": "没这道具"}
            return {"ok": True, "state": self._bt_begin_wave()}
        if act == "retry_wave":
            b.retry_wave()
            self._bt_save_progress()
            st = b.to_state()
            st["coop"] = list(b.coop)
            st["stats"] = self._bt_stats()
            return {"ok": True, "state": self.push(st)}
        if act == "continue_round":
            if getattr(b, "dead", False):
                return {"ok": True, "state": self._bt_new()}
            b.next_round()
            return {"ok": True, "state": self._bt_begin_wave()}
        if act == "finish_run":
            # 老大选「结算」：先把这一局记下来（双人 BOSS 挑战会用这套配置），
            # 然后**停在结算画面**，等点「确定」才回开始界面。
            try:
                if not getattr(self, "_bt_end_recorded", False):
                    self._bt_end_recorded = True
                    self._bt_record_end()
            except Exception as exc:  # noqa: BLE001
                log("打怪结算记录失败：%r" % exc)
            data = self._bt_stats()
            return {"ok": True, "state": self.push({
                "game": "battle", "phase": "result",
                "records": dict(getattr(b, "records", {}) or {}),
                "cleared": int(getattr(b, "cleared_rounds", 0) or 0),
                "dead": bool(getattr(b, "dead", False)),
                "rounds": int(getattr(b, "rounds", 1) or 1),
                "wave": int(getattr(b, "wave", 1) or 1),
                "stats": data,
                "loadout": data.get("last_loadout") or {},
                "hint": "这局记下了：双人 BOSS 挑战会用这套配置",
            })}
        if act == "result_ok":
            return {"ok": True, "state": self._bt_menu_state_for_push()}
        if act == "restart":
            return {"ok": True, "state": self._bt_new()}
        return {"ok": False}

    @staticmethod
    def _bt_valid_skills(cls: str, arr) -> list[str]:
        allowed = set(BT.CLASSES[cls]["skills"]) | {u["id"] for u in BT.ULTIMATES[cls]}
        out = ["basic"]
        for x in arr or []:
            if x in allowed and x not in out:
                out.append(x)
        return out

    def _bt_build_from_save(self, save: dict):
        """把 bt_save.json 还原成一局可继续的 Battle（不再调用不存在的 choose_skills）。"""
        my = str(save.get("my_cls") or "fire")
        her = str(save.get("her_cls") or "water")
        if my not in BT.CLASSES:
            my = "fire"
        if her not in BT.CLASSES:
            her = "water"
        b = BT.Battle()
        b.start(my, her)
        me, herp = b.players
        for p, side in ((me, save.get("me") or save), (herp, save.get("her") or {})):
            cls = p["cls"]
            p["maxhp"] = max(1, int(side.get("maxhp", p["maxhp"])))
            p["hp"] = max(1, min(p["maxhp"], int(side.get("hp", p["maxhp"]))))
            for key in ("atk", "spd", "crit"):
                if side.get(key) is not None:
                    p[key] = int(side[key])
            p["level"] = max(1, int(side.get("level", 1)))
            p["exp"] = max(0, int(side.get("exp", 0)))
            p["points"] = max(0, int(side.get("points", 0)))
            p["skills"] = self._bt_valid_skills(cls, side.get("skills"))
            lv = dict(side.get("levels") or {})
            p["levels"] = {s: max(1, int(lv.get(s, 1))) for s in p["skills"]}
            p["cds"] = {s: 0 for s in p["skills"]}
            p["cds"]["coop"] = 0
            p["ultimate"] = side.get("ultimate")
        # 旧存档没存她学的技能：补两个，别让她只会普攻
        if len(herp["skills"]) <= 1:
            pool = [x for x in BT.CLASSES[herp["cls"]]["skills"] if x not in herp["skills"]]
            random.shuffle(pool)
            for x in pool[:2]:
                herp["skills"].append(x)
                herp["levels"][x] = 1
                herp["cds"][x] = 0
        b.rounds = max(1, int(save.get("rounds", 1)))
        b.wave = max(1, min(4, int(save.get("wave", 1))))
        b.difficulty = str(save.get("difficulty") or "normal")
        b.personality = str(save.get("personality") or "normal")
        b.points = max(0, int(save.get("points", 0)))
        raw_items = save.get("items") or {}
        for k, v in raw_items.items():
            if k not in BT.ITEMS:
                continue
            if isinstance(v, dict):
                v = v.get("n", 0)
            try:
                b.items[k] = max(0, int(v))
            except (TypeError, ValueError):
                pass
        b.start_wave(b.difficulty, b.personality)
        phase = str(save.get("phase") or ("battle" if b.wave == 4 else "pick"))
        if phase not in ("pick", "battle", "reward", "ultimate", "settle", "wave_clear"):
            phase = "battle" if b.wave == 4 else "pick"
        b.phase = phase
        b.pending_wave = int(save.get("pending_wave") or 0)
        b.pending_reward = bool(save.get("pending_reward"))
        if b.phase == "wave_clear" and b.pending_wave <= 0:
            b.pending_wave = b.wave + 1
            b.pending_reward = (b.pending_wave == 4)
        b.skill_pool = [x for x in (save.get("skill_pool") or []) if x in BT.SKILLS]
        if b.phase == "pick" and not b.skill_pool:
            b.skill_pool = b._offer_pair(0)
        b.ultimate_pool = [x for x in (save.get("ultimate_pool") or []) if x in BT.ULT_INDEX]
        if b.phase == "ultimate" and not b.ultimate_pool:
            b.ultimate_pool = [u["id"] for u in BT.ULTIMATES[me["cls"]]]
        if b.phase == "reward" and not b.item_offer:
            b.item_offer = random.sample(list(BT.ITEMS), 3)
        if b.phase == "wave_clear":
            b.monsters = []
        b.history = list(save.get("history") or [])[-200:]
        b.records.update(save.get("records") or {})
        return b

    def _bt_save_progress(self) -> None:
        b = self.bt
        if not b or len(b.players) < 2:
            return
        if getattr(b, "boss_mode", False):
            # BOSS 挑战不覆盖普通模式的「接着上次」存档
            return
        me, her = b.players
        def side(p):
            return {"hp": p["hp"], "maxhp": p["maxhp"], "atk": p["atk"], "spd": p["spd"],
                    "crit": p["crit"], "level": p.get("level", 1), "exp": p.get("exp", 0),
                    "points": p.get("points", 0), "skills": list(p.get("skills") or ["basic"]),
                    "levels": dict(p.get("levels") or {}), "ultimate": p.get("ultimate")}
        _bt_write_save({
            "rounds": b.rounds, "wave": b.wave,
            "my_cls": me["cls"], "her_cls": her["cls"],
            # 兼容旧格式 / 菜单摘要
            "hp": me["hp"], "maxhp": me["maxhp"], "atk": me["atk"], "spd": me["spd"],
            "crit": me["crit"], "level": me.get("level", 1), "exp": me.get("exp", 0),
            "points": me.get("points", 0), "skills": list(me.get("skills") or ["basic"]),
            "levels": dict(me.get("levels") or {}),
            "me": side(me), "her": side(her),
            "items": dict(b.items), "difficulty": b.difficulty, "personality": b.personality,
            "phase": b.phase, "skill_pool": list(b.skill_pool),
            "ultimate_pool": list(b.ultimate_pool),
            "pending_wave": b.pending_wave, "pending_reward": b.pending_reward,
            "history": list(b.history[-200:]), "records": dict(b.records),
        })

    def _bt_push_battle(self) -> dict:
        b = self.bt
        st = b.to_state()
        st["coop"] = list(b.coop)
        st["stats"] = self._bt_stats()
        st["story_unlocked"] = BST.unlocked_count(BST.story_clears_from_stats(st["stats"]))
        st["story_total"] = BST.VOLUME_COUNT
        st["skin"] = self._bt_stats().get("skin", "")
        st["skin_default"] = "skin_%s" % b.players[1]["cls"]
        return self.push(st)

    def _bt_begin_wave(self) -> dict:
        b = self.bt
        mood = self._bt_mood_cache
        if mood:
            self._bt_mood_cache = None
        else:
            mood = (random.choice(["easy", "normal", "normal", "hard"]),
                    random.choice(["quick", "tanky", "swarm", "elite", "normal"]))
        b.start_wave(mood[0], mood[1])
        self._bt_end_recorded = False
        self._bt_save_progress()
        self._bt_refresh_mood()
        # 她那句「这波我想用 xx」要等波次介绍说完再出（老大 2026-12-09：
        # 以前是同时说，听起来像抢话，还会盖掉「第几轮第几波」）
        threading.Timer(2.6, self._bt_plan_later).start()
        st = b.to_state()
        st["coop"] = list(b.coop)
        st["skin"] = self._bt_stats().get("skin", "")
        st["skin_default"] = "skin_%s" % b.players[1]["cls"]
        st["stats"] = self._bt_stats()
        self.line = "第 %d 轮第 %d 波，%s，我上了。" % (
            b.rounds, b.wave, BT.PERSONALITY_CN.get(mood[1], "普通"))
        self._speak_async(self.line)
        return self.push(st)

    def _bt_choose_her_action(self, my_action: dict, b) -> None:
        """候选制：把她的技能/协作/防御列成 A-D，让她自己选，引擎只负责合法校验。"""
        try:
            fallback = b.her_ai(my_action)
            cands = [dict(fallback)]
            her = b.players[1]
            for s in her.get("skills") or []:
                if s == "basic" or her.get("cds", {}).get(s, 0) > 0:
                    continue
                act = {"kind": "skill", "skill": s}
                if self._bt_skill_kind(s) == "heal":
                    act["target"] = her.get("id")
                else:
                    act["target"] = "first"
                cands.append(act)
            if her.get("cds", {}).get("coop", 0) == 0:
                cands.append({"kind": "coop"})
            cands.append({"kind": "defend"})
            uniq, seen = [], set()
            for x in cands:
                key = (x.get("kind"), x.get("skill"), x.get("item"), x.get("target"))
                if key not in seen:
                    seen.add(key)
                    uniq.append(x)
            cands = uniq[:2]
            if len(cands) < 2:
                return
            names = []
            for x in cands:
                if x.get("kind") == "coop":
                    names.append("协作技")
                elif x.get("kind") == "defend":
                    names.append("防御，攒一下")
                elif x.get("kind") == "item":
                    names.append("用道具「%s」" % BT.ITEMS.get(x.get("item"), {}).get("name", "道具"))
                else:
                    sk = x.get("skill") or "basic"
                    names.append("用「%s」" % (BT.SKILLS.get(sk) or BT.ULT_INDEX.get(sk) or {}).get("name", sk))
            pick = self._model_choice(
                "你在和老大合作打怪，轮到你行动。你的生命 %d/%d，场上怪物：%s。"
                "你想怎么做？" % (
                    her.get("hp", 0), her.get("maxhp", 1),
                    "、".join("%s(%d/%d)" % (m.get("name"), m.get("hp", 0), m.get("maxhp", 1))
                             for m in b.monsters if m.get("hp", 0) > 0) or "无"),
                names, fallback=0, timeout=5)
            b.forced_her_action = cands[pick]
        except Exception as exc:  # noqa: BLE001
            log("打怪候选选择失败，用引擎行动：%r" % exc)

    @staticmethod
    def _bt_skill_kind(sk: str) -> str:
        s = BT.SKILLS.get(sk) or BT.ULT_INDEX.get(sk) or {}
        return str(s.get("kind") or "")

    def _bt_state(self, r: dict, hold: bool = False) -> dict:
        b = self.bt
        # 2026-12-26 新解锁规则：**每一次**打过第二轮（不论第几局）都解封下一卷；
        # r.round_clear 只在 BOSS 清完那一次出现，after_anim/重推状态不会再+，所以恰好一次。
        # 旧档首次触发由 story_clears_from_stats 按 best_round>=2 补记第1次（见 battle_story）。
        new_story_unlock = None
        try:
            if (r.get("round_clear") and not b.boss_mode
                    and int(getattr(b, "rounds", 0) or 0) == 2):
                data = self._bt_stats()
                clears = BST.story_clears_from_stats(data)
                if clears < BST.VOLUME_COUNT:
                    clears += 1
                    data["story_clears"] = clears
                    self._bt_save_stats(data)
                    new_story_unlock = BST.volume_unlocked_at(clears)
                    try:
                        b._story_unlock_notice = new_story_unlock
                    except Exception:  # noqa: BLE001
                        pass
                    log("故事卷解锁：第%d次通关第二轮 → %s" % (
                        clears, (new_story_unlock or {}).get("title", "")))
                else:
                    data["story_clears"] = clears
                    self._bt_save_stats(data)
        except Exception as exc:  # noqa: BLE001
            log("故事卷解锁计数失败（不影响战斗）：%r" % exc)
        # hold 的第一次状态等前端放完战况动画后会再调一次 _bt_state({})；这一轮刚弹出的解锁提示
        # 挂在 battle 对象上延续到最终 settle 画面显示（只在刚清完第2轮的那个 settle 生效）。
        if (new_story_unlock is None and not b.boss_mode and not getattr(b, "dead", False)
                and b.phase == "settle" and int(getattr(b, "rounds", 0) or 0) == 2):
            new_story_unlock = getattr(b, "_story_unlock_notice", None)
        st = b.to_state()
        if hold:
            # 选项先按住：等前端把这一回合的战况动画放完（会发 after_anim）再放出来
            self._bt_hold_phase = st.get("phase")
            st["phase"] = "battle"
            st["battle_over"] = True
        st["coop"] = list(b.coop)
        if r.get("dead"):
            st["phase"] = "settle"
            st["dead"] = True
            if not getattr(self, "_bt_end_recorded", False):
                self._bt_end_recorded = True
                self._bt_record_end()
        elif b.phase == "settle" and not getattr(self, "_bt_end_recorded", False):
            self._bt_end_recorded = True
            self._bt_record_end()
        st["stats"] = self._bt_stats()
        st["story_unlocked"] = BST.unlocked_count(BST.story_clears_from_stats(st["stats"]))
        st["story_total"] = BST.VOLUME_COUNT
        st["skin"] = self._bt_stats().get("skin", "")
        if self.bt and self.bt.players:
            st["skin_default"] = "skin_%s" % self.bt.players[1]["cls"]
        if st.get("phase") == "settle" or st.get("dead"):
            if b.boss_mode:
                data = self._bt_stats()
                data["best_layer"] = max(int(data.get("best_layer", 0)), b.boss_score)
                self._bt_save_stats(data)
                st["best_layer"] = data["best_layer"]
                self._record_end_ach(
                    "bossrun", "BOSS挑战：你俩一起打掉 %d 层，最高记录 %d 层。"
                    % (b.boss_score, data["best_layer"]))
            else:
                self._record_end_ach(
                    "battle",
                    "合作打怪：打到第 %d 轮第 %d 波，通关 %d 轮，当前等级 Lv%d。"
                    % (b.rounds, b.wave, b.cleared_rounds or 0,
                       (b.players[0].get("level") if b.players else 1) or 1))
        if new_story_unlock:
            st["story_unlock"] = new_story_unlock
        return self.push(st)

    # ---------- 大富翁 ----------
    def _mono_save_path(self) -> str:
        return os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "mono_save.json")

    def _mono_save(self) -> None:
        """每走完一轮就存一次；打完了就删档。"""
        try:
            g = self.mono
            if g is None:
                return
            if g.winner >= 0:
                self._mono_clear_save()
                return
            with open(self._mono_save_path(), "w", encoding="utf-8") as f:
                json.dump(g.to_dict(), f, ensure_ascii=False)
        except Exception as exc:  # noqa: BLE001
            log("大富翁存档失败：%r" % exc)

    def _mono_clear_save(self) -> None:
        try:
            os.remove(self._mono_save_path())
        except OSError:
            pass

    def _mono_load_save(self) -> dict:
        try:
            with open(self._mono_save_path(), "r", encoding="utf-8") as f:
                return json.load(f) or {}
        except (OSError, ValueError):
            return {}

    def _mono_state(self) -> dict:
        st = self.mono.state()
        if self.line:
            st["line"] = self.line
        return st

    @staticmethod
    def _mono_wait(anims: list | None) -> float:
        steps = 0
        for a in (anims or []):
            steps += len(a.get("steps") or [])
        return 0.40 + 0.21 * steps

    def _mono_finish_check(self, g) -> None:
        if g is None or g.winner < 0:
            return
        if g.winner == 1:
            self.line = "赢了！这条街都是本鲸鱼娘的。饭呢？"
            self._speak(self.line)
        elif g.winner == 0:
            self.line = "行吧，这次你赢了……下次地价我还涨。"
        else:
            self.line = "%s 赢了。" % MP.SEATS[g.winner]["name"]
        self._record_end_ach(
            "monopoly", "大富翁：4 个人 %d 轮，%s 赢了。"
            % (g.rounds, MP.SEATS[g.winner]["name"]))

    def _mono_react(self, lines: list) -> None:
        """有人走完之后，她按事件有机会说一句（走模型，才会真的像她）。

        老大 2026-12-09：「她只有买地有语音，交租 / 赚钱 / 快没钱 / 我干嘛了
        都该有；而且语音都是固定的，没用到她是 AI 这一点。」
        所以这里给模型的是**具体发生了什么**，不是一句写死的话。
        """
        g = self.mono
        if g is None or not lines:
            return
        now = time.time()
        if now - getattr(self, "_mono_say_at", 0.0) < 7.0:
            return                      # 别连着说，吵
        text = " / ".join(str(x) for x in lines if x)
        me = g.p(0)
        hers = g.p(1)
        cash = int(me["cash"])
        prev = getattr(self, "_mono_last_cash", cash)
        self._mono_last_cash = cash

        fact = ""
        prob = 0.0
        import re as _re
        m_rent = _re.search(r"交租\s*(\d+)", text)
        rent = int(m_rent.group(1)) if m_rent else 0
        # 老大是「你队友」，你是泡泡。谁的钱一定写清楚，别混。
        who = "老大（你队友）现在 %d 元，你现在 %d 元" % (cash, int(hers["cash"]))
        if "你 踩到 泡泡 的" in text:
            fact = ("老大踩到你的地，给你交了 %d 元租。%s。用你的语气高兴一句（收租了），10~16 字。"
                    % (rent, who))
            prob = 0.65
        elif "泡泡 踩到 你 的" in text:
            fact = ("你踩到老大的地，付了 %d 元租给他。%s。用你的语气心疼一句，10~16 字。"
                    % (rent, who))
            prob = 0.6
        elif "泡泡 踩到" in text and "交租" in text:
            fact = ("你踩到别人的地，付了 %d 元租。%s。用你的语气嘀咕一句，10~16 字。"
                    % (rent, who))
            prob = 0.45
        elif "破产" in text:
            fact = "有人破产出局了。%s。用你的语气说一句，10~16 字。" % who
            prob = 0.85
        elif "泡泡 被关进去" in text:
            fact = "你被关进监狱了。用你的语气说一句（不情愿、委屈那种），10~14 字。"
            prob = 0.55
        elif "泡泡 抽到" in text:
            fact = ("你自己抽到一张机会/命运卡，结果在下面的情况里。%s。"
                    "用你的语气说一句，10~16 字。" % who)
            prob = 0.35
        elif "买下" in text and "泡泡" in text:
            fact = "你刚买下一块地。用你的语气说一句，10~14 字。"
            prob = 0.45
        elif "盖到第" in text and "泡泡" in text:
            fact = "你刚给自己盖了房子。用你的语气说一句，10~14 字。"
            prob = 0.45
        elif cash < 250 and prev >= 250:
            fact = ("老大（你队友）刚把钱花到只剩 %d 元了，快没钱了；你自己还有 %d 元。"
                    "用你的语气说一句，可以幸灾乐祸也可以心疼，10~16 字。"
                    % (cash, int(hers["cash"])))
            prob = 0.6
        elif cash > 2200 and prev <= 2200:
            fact = ("老大（你队友）刚赚到 %d 元，钱很多；你自己还有 %d 元。"
                    "用你的语气说一句，10~16 字。" % (cash, int(hers["cash"])))
            prob = 0.5
        if not fact or random.random() > prob:
            return
        self._mono_say_at = now
        payload = fact + "\n【刚发生的事】" + text
        fallback = self._mono_her_line(0, 0) or ""

        def run() -> None:
            try:
                self.speak_fact(payload, fallback=fallback, force=True)
            except Exception as exc:  # noqa: BLE001
                log("大富翁她开口失败：%r" % exc)

        threading.Thread(target=run, daemon=True, name="mono-say").start()

    def _mono_her_line(self, before: int, after: int) -> str:
        """她干完一件事之后的一句话。"""
        g = self.mono
        if g is None:
            return ""
        last = g.last_move
        if last == "buy":
            return "这块我要了，谁也别跟我抢。"
        if last == "build":
            return "再盖一层，租金翻倍，谢谢。"
        if last == "roll":
            if any(p["out"] for p in g.players):
                return "有人破产了，我可不负责。"
            return ""
        return ""

    def _mono_hit(self, p: dict) -> dict:
        p = p or {}
        act = str(p.get("act") or "")
        g = self.mono
        if g is None:
            return {"ok": False}
        if act == "restart":
            self._mono_clear_save()
            self.mono = MP.Monopoly()
            self._mono_busy = False
            self.line = ""
            st = self.new()
            if self.kind == "monopoly" and self.mono.turn != 0:
                threading.Thread(target=self._mono_drive_later, daemon=True,
                                 name="mono-kick").start()
            return {"ok": True, "state": st}
        if act == "roll":
            if g.turn != 0 or g.phase != "roll" or g.winner >= 0 or g.rolling:
                return {"ok": False, "error": "还没轮到你"}
            g.rolling = True
            self.push(self._mono_state())
            threading.Thread(target=self._mono_human_roll, daemon=True,
                             name="mono-roll").start()
            return {"ok": True, "state": self.state}
        if act in ("buy", "build", "pass"):
            if g.turn != 0 or g.phase != "decide":
                return {"ok": False, "error": "现在不用选"}
            r = g.act(act)
            if r is None:
                return {"ok": False, "error": "这个选择不行"}
            self._mono_finish_check(g)
            self.push(self._mono_state())
            threading.Thread(target=self._mono_after_human, daemon=True,
                             name="mono-after").start()
            return {"ok": True, "state": self.state}
        return {"ok": False}

    def _mono_human_roll(self) -> None:
        g = self.mono
        if g is None:
            return
        time.sleep(0.55)
        if self.kind != "monopoly" or self.mono is not g:
            return
        g.rolling = False
        nlog = len(g.log)
        anims = g.roll()
        self.push(self._mono_state())
        time.sleep(self._mono_wait(anims) + 0.25)
        if self.kind != "monopoly" or self.mono is not g:
            return
        try:
            self._mono_react(g.log[nlog:])
        except Exception as exc:  # noqa: BLE001
            log("大富翁反应出错：%r" % exc)
        if g.phase == "decide" and g.turn == 0:
            return                      # 等你在页面上点买 / 不买
        time.sleep(0.5)                 # 你这一格的声音先放完
        g.end_turn()
        self.push(self._mono_state())
        time.sleep(0.7)
        self._mono_drive()

    def _mono_after_human(self, ) -> None:
        time.sleep(0.9)
        g = self.mono
        if g is None or self.kind != "monopoly" or g.winner >= 0:
            return
        g.end_turn()
        self.push(self._mono_state())
        time.sleep(0.25)
        self._mono_drive()

    def _mono_drive_later(self) -> None:
        time.sleep(1.0)
        self._mono_drive()

    def _mono_drive(self) -> None:
        g = self.mono
        if g is None or self._mono_busy or g.winner >= 0 or g.turn == 0:
            return
        self._mono_busy = True
        threading.Thread(target=self._mono_run, daemon=True, name="mono-drive").start()

    def _mono_run(self) -> None:
        """AI 的回合：掷骰、走、决定要不要买/盖，然后换人。"""
        g = self.mono
        try:
            for _ in range(2000):
                if g is None or self.kind != "monopoly" or self.mono is not g:
                    break
                if g.winner >= 0 or g.turn == 0:
                    break
                seat = g.turn
                time.sleep(0.30)
                g.rolling = True
                self.push(self._mono_state())
                time.sleep(0.55)
                if self.kind != "monopoly" or self.mono is not g:
                    break
                g.rolling = False
                nlog = len(g.log)
                anims = g.roll()
                self.push(self._mono_state())
                time.sleep(self._mono_wait(anims) + 0.20)
                try:
                    self._mono_react(g.log[nlog:])
                except Exception as exc:  # noqa: BLE001
                    log("大富翁反应出错：%r" % exc)
                if g.phase == "decide":
                    time.sleep(0.35)
                    act = g.ai_act(seat)
                    g.act(act)
                    if seat == 1:
                        line = self._mono_her_line(0, 0)
                        if line:
                            self.line = line
                            self._speak(line)
                    self._mono_finish_check(g)
                    self.push(self._mono_state())
                    time.sleep(0.55)
                if g.winner >= 0:
                    self._mono_finish_check(g)
                    self.push(self._mono_state())
                    break
                g.end_turn()
                self.push(self._mono_state())
                # 走完多等一会儿再换人：让这一格的音效/她的话有说完的时间
                time.sleep(1.15)
            # 回到玩家：如果是收尾，也得把状态推一次
            self.push(self._mono_state())
        finally:
            self._mono_busy = False

    def _draw_state(self) -> dict:
        st = self.draw.state()
        if self.line:
            st["line"] = self.line
        try:
            if getattr(self.draw, "her_art", ""):
                st["her_art"] = self.draw.her_art      # fyb 画的图（APNG 会自己播）
            if getattr(self.draw, "her_art_still", ""):
                st["her_art_still"] = self.draw.her_art_still  # 最后一帧静态图（结算缩略图用）
        except Exception:  # noqa: BLE001
            pass
        # 猜错后给提示时，左下角要能看到刚才那张画
        if self._draw_image and st.get("phase") == "result":
            st["image"] = self._draw_image
        return st

    def _draw_hit(self, p: dict) -> dict:
        p = p or {}
        act = str(p.get("act") or "")
        d = self.draw
        if d is None:
            return {"ok": False}
        if act == "restart":
            self.draw = PT.Pictionary()
            self.draw.start()
            self._draw_image = ""
            self.line = ""
            self._ach_done = False
            self._last_ach = None
            return {"ok": True, "state": self.push(self._draw_state())}
        if act == "next":
            if d.phase not in ("result", "her_result"):
                return {"ok": False, "error": "先让她猜完"}
            more = d.next_round()
            d.her_art = ""
            d.her_art_still = ""
            self.line = d.line
            self._speak(d.line)
            if not more and d.done:
                self._record_end_ach(
                    "draw", "你画我猜：三题，她猜中 %d 题，你猜中她画的 %d 题。"
                    % (d.score, d.your_score))
            return {"ok": True, "state": self.push(self._draw_state())}
        if act == "guess":
            if d.phase != "drawing":
                return {"ok": False, "error": "现在不是画画回合"}
            image = str(p.get("image") or "")
            if not image.startswith("data:image"):
                return {"ok": False, "error": "画布是空的"}
            self._draw_image = image
            d.phase = "guessing"
            self.line = "我看看……"
            self.push(self._draw_state())
            self._draw_guess_async(d, image, d.candidates(exclude=d.wrong_guesses), [])
            return {"ok": True}
        if act == "hint":
            if not self._draw_image:
                return {"ok": False, "error": "画布没了，让她画一张吧"}
            hint_text = str(p.get("text") or "").strip()
            ok, msg = d.add_hint(hint_text)
            if not ok:
                return {"ok": False, "error": msg}
            # 提示里已经把答案说出来了：当场答对，不让她再去问模型
            hit = d.hint_answer()
            if hit:
                d.submit_guess(hit, from_hint=True)
                self.line = d.line
                self._sfx.append("win")
                self._speak(d.line)
                self.push(self._draw_state())
                return {"ok": True}
            self.line = msg
            self.push(self._draw_state())
            self._draw_guess_async(d, self._draw_image,
                                   d.candidates(exclude=d.wrong_guesses), list(d.hints))
            return {"ok": True}
        if act == "her_draw":
            if d.phase not in ("result", "her_result"):
                return {"ok": False, "error": "先让她猜完"}
            word = d.start_her_draw()
            d.her_art = ""
            d.her_art_still = ""
            self.line = d.line
            self.push(self._draw_state())
            self._draw_shapes_async(d, word)
            return {"ok": True}
        if act == "her_guess":
            if d.phase != "her_art":
                return {"ok": False, "error": "她还没画完"}
            ok = d.submit_her_guess(str(p.get("text") or ""))
            self.line = d.line
            self._sfx.append("win" if ok else "move")
            self._speak(d.line)
            self.push(self._draw_state())
            return {"ok": True}
        return {"ok": False}

    def _vision_guess(self, image: str, prompt: str) -> str:
        """给识图模型看一眼；没配识图/连不上就返回空串（不抛）。"""
        try:
            data = _post(GATEWAY + "/game/vision",
                         {"image": image, "prompt": prompt}, timeout=45)
            if data.get("ok"):
                return str(data.get("text") or "").strip()
            log("识图没配好：%s" % str(data.get("error") or "")[:80])
        except Exception as exc:  # noqa: BLE001
            log("你画我猜识图失败：%r" % exc)
        return ""

    def _vision_describe(self, image: str) -> str:
        """第一步：只让模型说「画里有什么」，不让它猜词。"""
        prompt = ("这是老大画的一张简笔画，用来猜词。用 30 字以内说清楚："
                  "画的是什么形状、大概几个、有什么明显特征（耳朵、轮子、叶子、柄…）。"
                  "只描述看到的东西，不要猜词、不要说「不知道」。")
        return self._vision_guess(image, prompt)

    def _guess_from_desc(self, d, cands: list[str], desc: str) -> str:
        """第二步：拿「描述」去对候选编号（只回编号，避免它自己乱写词）。"""
        menu = "  ".join("%d.%s" % (i + 1, w) for i, w in enumerate(cands))
        body = ("老大画的简笔画：%s\n类别：%s\n候选（编号）：%s\n\n"
                "从候选里挑一个最像的，**只回那个编号**（比如 3），别的都不要。\n"
                % (desc, d.category, menu))
        if getattr(d, "wrong_guesses", None):
            body += "这些已经猜过了，别再选：%s\n" % "、".join(d.wrong_guesses)
        reply = ask_line(body, fallback="", timeout=15, temperature=0.2, max_tokens=40)
        m = re.search(r"\d+", str(reply or ""))
        if m:
            i = int(m.group(0)) - 1
            if 0 <= i < len(cands):
                w = cands[i]
                if w not in getattr(d, "wrong_guesses", []):
                    return w
        return d.pick_reply(reply, cands)

    def _text_guess(self, d, cands: list[str]) -> str:
        """看不见画的时候，靠「类别 + 候选 + 提示」让文字模型推理。"""
        body = ("你在玩你画我猜。老大画的是「%s」类的东西，可你现在看不见画，"
                "只能靠他给的提示来猜。\n候选词：%s\n" % (d.category, "、".join(cands)))
        hints = d.hint_brief()
        if hints:
            body += "老大给的提示：%s\n" % hints
        if d.wrong_guesses:
            body += "这些已经猜错了，别再答：%s\n" % "、".join(d.wrong_guesses)
        body += "从候选词里挑一个最符合提示的。只回那个词本身，不要解释、不要标点。"
        reply = ask_line(body, fallback="", timeout=15, temperature=0.2, max_tokens=200)
        return d.pick_reply(reply, cands)

    def _draw_guess_async(self, d, image: str, cands: list[str], hints: list[str]) -> None:
        prompt = (
            "老大在玩你画我猜，他画的是「%s」类的一个词。\n"
            "看这张简笔画，从候选词里挑一个最接近的：%s。\n"
        ) % (d.category, "、".join(cands))
        if hints:
            prompt += "老大给的提示：" + "；".join(hints) + "。\n"
        if d.wrong_guesses:
            prompt += "已经猜错过的词（不要重复）：" + "、".join(d.wrong_guesses) + "。\n"
        prompt += ("必须从候选词里选一个最接近的，绝对不要回答「不知道」、"
                   "不要解释，只回一个候选词。")

        def work():
            gen = d.gen
            guess = ""
            from_hint = False
            # 1) 提示里已经点名了答案（哪怕是「就是鲸鱼」这种）→ 直接答，不再去问模型
            hit = d.hint_answer()
            if hit:
                guess, from_hint = hit, True
            # 2) 配了识图模型就看图
            if not guess:
                # 两步：先看图说人话，再拿描述对编号（比一次到位准得多）
                desc = self._vision_describe(image)
                if desc:
                    guess = self._guess_from_desc(d, cands, desc)
                if not guess:
                    raw = self._vision_guess(image, prompt)     # 兜底：原来的一次到位
                    if raw:
                        guess = d.pick_reply(raw, cands)
            # 3) 没图就看提示推理：这是「她猜不准」的主因，补上
            if not guess and hints:
                guess = self._text_guess(d, cands)
            # 4) 还是什么都没有：从候选里挑一个，别答「不知道」
            if not guess:
                guess = random.choice(cands)
            if self.kind != "draw" or self.draw is not d:
                return
            if d.gen != gen:
                return          # 期间老大又给了新提示 / 已经答过了，这次作废
            if guess in d.wrong_guesses:
                alt = [c for c in cands if c not in d.wrong_guesses]
                if alt:
                    guess = random.choice(alt)
            d.submit_guess(guess, from_hint=from_hint)
            self.line = d.line
            self._sfx.append("win" if d.correct else "move")
            self._speak(d.line)
            self.push(self._draw_state())

        threading.Thread(target=work, daemon=True).start()

    FYB_CHEAT = """canvas 720x540
bg #FBF7EC
hand preset=pencil seed=7
curve [100,200 300,180 500,200] w=7 stroke=#3B342B tex=paper taper=0.5
poly [200,300 400,300 400,460] fill=#C0472B
circle 350,260,40 fill=#2F6FD0
let 墨 = #3B342B
"""
    FYB_PROMPT = (
        "用 fyb 画板画「%s」，给老大猜。**只回场景源码**，不要解释、不要代码块。\n\n"
        "语法（每行一条命令）：\n"
        "%s\n\n"
        "可用：canvas WxH、bg 颜色、hand preset=pencil seed=N、"
        "curve [x,y x,y ...] w=粗细 stroke=#颜色 tex=paper taper=0.5、"
        "poly [x,y x,y ...] fill=#颜色、circle cx,cy,r fill=#颜色 / stroke=#颜色、"
        "rect x,y,w,h fill=#颜色、line x1,y1,x2,y2 stroke=#颜色 w=3、"
        "hatch ref=形状名 angle=45 spacing=9 w=2 color=#颜色（要先给形状起 name=）。\n"
        "要求：画面 720x540，主体居中、大而清楚，3~8 个图元；"
        "只画这个东西最突出的特征，别写字、别画人。"
    )

    def _art_history_path(self) -> str:
        d = os.path.join(ROOM_DIR, "画")
        try:
            os.makedirs(d, exist_ok=True)
        except OSError:
            pass
        return os.path.join(d, "画史.jsonl")

    def _art_history_add(self, entry: dict) -> None:
        try:
            with open(self._art_history_path(), "a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except OSError:
            pass

    def _art_last_scene(self, word: str) -> dict:
        """同一个词以前画过没有？画过就把场景和结果捞出来。"""
        out = {}
        try:
            with open(self._art_history_path(), "r", encoding="utf-8") as f:
                for line in f:
                    try:
                        j = json.loads(line)
                    except ValueError:
                        continue
                    if j.get("word") == word and j.get("scene"):
                        out = j
        except OSError:
            pass
        return out

    def _fyb_her_art(self, d, word: str) -> bool:
        """让模型写 .fyb 场景 → 渲染 APNG（画图过程）→ 塞进状态里。"""
        try:
            import her_draw
            if not her_draw.fyb_available():
                return False
            prompt = self.FYB_PROMPT % (word, self.FYB_CHEAT)
            # 以前画过这个词：把上次的场景给它，让它改好一点
            last = self._art_last_scene(word)
            if last.get("scene_text"):
                prompt += ("\n\n你上次给「%s」画的是这个场景（老大%s猜出来）：\n%s\n"
                           "这次**别画成一样**：换角度/构图/配色或者换个画法，"
                           "但要画得更好猜（特征更突出）。只回完整场景源码。"
                           % (word, "没" if not last.get("guessed") else "一下就",
                              str(last["scene_text"])[:800]))
            data = _post(GATEWAY + "/v1/chat/completions", {
                "model": "deepseek-flash", "stream": False, "no_context": True,
                "no_speak": True, "no_local": True, "game": True,
                "max_tokens": 900, "temperature": 0.85,
                "messages": [{"role": "user", "content": prompt}],
            }, timeout=40)
            text = ((data.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
            text = text.strip()
            if text.startswith("```"):
                text = text.strip("`")
                if text.lower().startswith("fyb"):
                    text = text[3:]
                text = text.strip()
            i = text.find("canvas")
            if i > 0:
                text = text[i:]
            if "canvas" not in text:
                return False
            out_dir = os.path.join(ROOM_DIR, "画")
            os.makedirs(out_dir, exist_ok=True)
            stamp = time.strftime("%H%M%S")
            name = "游戏_%s_%s.apng" % (str(word)[:8], stamp)
            out = os.path.join(out_dir, name)
            keep = os.path.join(ROOM_DIR, "画法", "游戏_%s.fyb" % str(word)[:8])
            try:
                if "seed=" in text:
                    text = re.sub(r"seed=\d+", "seed=%d" % random.randint(1, 9999), text)
                else:
                    text = text.replace("hand preset=pencil",
                                        "hand preset=pencil seed=%d" % random.randint(1, 9999), 1)
            except Exception:  # noqa: BLE001
                pass
            r = her_draw.fyb_render(text, out, anim=True, duration=140, frames=0,
                                    scale=1, keep_scene=keep, timeout=50)
            if not r.get("ok"):
                log("她画（fyb）没成：%s" % str(r.get("error"))[:120])
                return False
            # APNG 默认 loop=0（无限循环）。她画给老大猜时只播一遍绘画过程，
            # 播完停在成画上；页面那边也不会每 150ms 重新加载它。
            try:
                with open(out, "rb") as f:
                    _raw = f.read()
                _once = _apng_play_once(_raw)
                if _once != _raw:
                    with open(out, "wb") as f:
                        f.write(_once)
            except OSError:
                pass
            # 结算缩略图用最后一帧的静态 PNG（APNG 再当 img 放会重播，直接用 canvas
            # 又只有图元、没有 fyb 成画）。旧 APNG 没有这个字段时，前端退回 her_art。
            still_name = os.path.splitext(name)[0] + ".png"
            still_out = os.path.join(out_dir, still_name)
            try:
                from PIL import Image
                im = Image.open(out)
                if int(getattr(im, "n_frames", 1)) > 1:
                    im.seek(im.n_frames - 1)
                im.convert("RGBA").save(still_out, "PNG")
                d.her_art_still = "/api/herart?f=" + urllib.parse.quote(still_name)
            except Exception as exc:  # noqa: BLE001
                log("她画静帧没成：%r" % exc)
                d.her_art_still = ""
            d.her_art = "/api/herart?f=" + urllib.parse.quote(name)
            self._art_history_add({"at": time.strftime("%m-%d %H:%M:%S"),
                                   "kind": "game", "word": word,
                                   "scene": name.replace(".apng", ".fyb"),
                                   "scene_text": text[:1500], "art": name,
                                   "guessed": None})
            log("她画（fyb）好了：%s %.1fKB" % (name, float(r.get("kb") or 0)))
            return True
        except Exception as exc:  # noqa: BLE001
            log("她画（fyb）出错：%r" % exc)
            return False

    def _art_history_mark(self, word: str, guessed: bool) -> None:
        """把她这一局的结果标上（方便下次照着改）。"""
        try:
            path = self._art_history_path()
            rows = []
            with open(path, "r", encoding="utf-8") as f:
                for line in f:
                    try:
                        rows.append(json.loads(line))
                    except ValueError:
                        continue
            hit = None
            for j in reversed(rows):
                if j.get("word") == word and j.get("kind") == "game":
                    hit = j
                    break
            if hit is None:
                return
            hit["guessed"] = bool(guessed)
            with open(path, "w", encoding="utf-8") as f:
                for j in rows:
                    f.write(json.dumps(j, ensure_ascii=False) + "\n")
            log("画史：她画的「%s」%s" % (word, "被猜中了" if guessed else "没被猜中"))
        except OSError as exc:
            log("画史更新失败：%s" % exc)

    def _draw_shapes_async(self, d, word: str) -> None:
        prompt = (
            "你是泡泡。用简单几何图形画「%s」，给老大猜。\n"
            "只回一个 JSON 数组，最多 14 个图形，不要解释。每个对象：\n"
            '{"type":"circle","cx":50,"cy":50,"r":20,"color":"#e0a020"}\n'
            '{"type":"line","x1":10,"y1":20,"x2":90,"y2":80,"color":"#2f2a22","width":3}\n'
            '{"type":"rect","x":20,"y":20,"w":30,"h":40,"color":"#2f6fd0","fill":false}\n'
            '{"type":"path","points":[[20,30],[40,20],[60,60]],"color":"#c0392b","width":4}\n'
            '坐标 0~100，画面要简单、特征明显，别写答案文字。'
            '只画目标物体本身最突出的特征，不要画人/脸/表情，不要画无关物品；'
            '图形少而大，主体放在画面中间。' % word
        )

        def work():
            # 先走 fyb（能上色、还能把画图过程播出来）
            fyb_ok = False
            try:
                fyb_ok = self._fyb_her_art(d, word)
            except Exception as exc:  # noqa: BLE001
                log("她画（fyb）抛错，退回图元：%r" % exc)
                fyb_ok = False
            if fyb_ok:
                if self.kind != "draw" or self.draw is not d:
                    return
                # 关键：一定要推进阶段，不然界面会卡在「她拿起笔，正在画……」
                d.set_shapes([])          # 图画已经有了，图元列表留空
                self.line = d.line
                self._speak(d.line)
                self.push(self._draw_state())
                return
            shapes = []
            try:
                data = _post(GATEWAY + "/v1/chat/completions", {
                    "model": "deepseek-flash", "stream": False, "no_context": True,
                    "no_speak": True, "no_local": True, "game": True,
                    "max_tokens": 600, "temperature": 0.8,
                    "messages": [{"role": "user", "content": prompt}],
                }, timeout=30)
                text = ((data.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
                m = re.search(r"\[.*\]", text, re.S)
                if m:
                    raw = json.loads(m.group(0))
                    for x in raw:
                        if isinstance(x, dict) and x.get("type") in ("circle", "line", "rect", "path", "text"):
                            shapes.append(x)
            except Exception as exc:  # noqa: BLE001
                log("她画画生成失败：%r" % exc)
            if not shapes:
                shapes = [
                    {"type": "circle", "cx": 50, "cy": 45, "r": 22, "color": "#e0a020"},
                    {"type": "circle", "cx": 42, "cy": 40, "r": 3, "color": "#2f2a22"},
                    {"type": "circle", "cx": 58, "cy": 40, "r": 3, "color": "#2f2a22"},
                    {"type": "path", "points": [[40, 55], [50, 62], [60, 55]], "color": "#c0392b", "width": 3},
                ]
            if self.kind != "draw" or self.draw is not d:
                return
            d.set_shapes(shapes)
            self.line = d.line
            self._speak(d.line)
            self.push(self._draw_state())

        threading.Thread(target=work, daemon=True).start()



    def _coop_state(self) -> dict:
        st = self.coop.state()
        if self.line:
            st["line"] = self.line
        return st

    def _coop_her_intro(self) -> None:
        line = "新密室，四回合，一回合一位数。先选个数，我看看提示。"
        self.line = line
        self.coop.her_line = line
        self._speak(line)
        self.push(self._coop_state())

    def _coop_hit(self, p: dict) -> dict:
        c = self.coop
        act = str(p.get("act") or "")
        if act == "restart":
            self.line = ""
            return self.new()
        if act == "pick":
            try:
                n = int(p.get("n", -1))
            except (TypeError, ValueError):
                return {"ok": False, "error": "只能选 0~9"}
            ok, msg = c.pick(n)
            if ok:
                self._sfx.append("move")
                c.line = c.her_line
                self.line = c.her_line
                self._speak(c.her_line)
            self.push(self._coop_state())
            return {"ok": ok, "text": msg}
        if act == "repick":
            c.phase = "pick"
            c.player_pick = None
            c.her_pick = None
            c.player_hint = ""
            c.her_hint = ""
            c.line = ""
            self.line = ""
            self.push(self._coop_state())
            return {"ok": True}
        if act == "code":
            ok, msg = c.submit(str(p.get("code") or ""))
            self._sfx.append("win" if (ok and c.done) else "move")
            c.line = msg
            self.line = msg
            if ok and c.done:
                self._record_end_ach(
                    "coop", "双人密室：四回合数字锁，试了 %d 次，门开了。" % c.tries)
            self.push(self._coop_state())
            if ok and c.done:
                def work():
                    line = self.speak_fact(
                        "（你俩刚把四回合数字锁打开，试了 %d 次）用你的语气说一句（15~25 字）："
                        "得意/邀功/吐槽刚才多险。" % c.tries, force=True,
                        fallback="走了走了，本鲸鱼娘可不想再被关一次。")
                    if line and self.kind == "coop":
                        self.line = line
                        self.push(self._coop_state())
                threading.Thread(target=work, daemon=True).start()
            return {"ok": ok, "text": msg}
        return {"ok": False}

    # ---------- 井字棋 / 五子棋 ----------
    _BD_MARK = {"ttt": "X", "gomoku": "●"}

    def _bd_check(self) -> str:
        b = self.mg.board
        try:
            if self.kind == "ttt":
                if b._win(b.board, "X"):
                    return "win"
                if b._win(b.board, "O"):
                    return "lose"
            else:
                if b._gomoku_win(b.board, "●"):
                    return "win"
                if b._gomoku_win(b.board, "○"):
                    return "lose"
        except Exception:  # noqa: BLE001
            pass
        if all(c not in (" ", "") for c in b.board):
            return "draw"
        return ""

    def _bd_state(self, hint: str = "") -> dict:
        b = self.mg.board
        res = self._bd_check()
        if res:
            b.done = True
        if res == "win":
            tail = "你赢了"
        elif res == "lose":
            tail = "她赢了"
        elif res == "draw":
            tail = "平局"
        elif b.done:
            tail = "这局结束"
        else:
            tail = "轮到你"
        if b.done or res:
            self._record_end_ach(
                self.kind,
                "%s一局，结果：%s。棋盘大小 %d×%d，共走了 %d 手。"
                % (_game_name(self.kind), tail, b.size, b.size,
                   sum(1 for c in b.board if c not in (" ", ""))))
        return {"game": self.kind, "board": list(b.board), "size": b.size,
                "done": b.done or bool(res), "hint": hint or tail,
                "result": res, "phase": getattr(self, "_bd_phase", "play"),
                "last_user": self.last_u, "last_ai": self.last_a,
                "thinking": self._thinking,
                "winner": getattr(b, "winner", "")}

    def _bd_hit(self, p: dict) -> dict:
        b = self.mg.board
        act = str(p.get("act") or "move")
        if act == "restart":
            return self.new()
        if act == "first":
            choice = str(p.get("choice") or "first")
            if choice == "random":
                choice = "first" if random.random() < 0.5 else "last"
            self._bd_phase = "play"
            if choice == "last":
                # 她先手：占个中间
                mark = "O" if self.kind == "ttt" else "○"
                mid = 4 if self.kind == "ttt" else 40
                if b.board[mid] in (" ", ""):
                    b.board[mid] = mark
                self.last_ai = mid
            self._sfx.append("move")
            self.push(self._bd_state())
            return {"ok": True}
        if b.done or b.pending >= 0:
            return {"ok": False, "error": "等她这手"}
        idx = int(p.get("idx", -1))
        if not (0 <= idx < len(b.board)) or b.board[idx] not in (" ", ""):
            return {"ok": False, "error": "这格不能下"}
        mark = self._BD_MARK[self.kind]
        before = list(b.board)
        coord = str(idx + 1) if self.kind == "ttt" else chr(65 + idx % 9) + str(idx // 9 + 1)
        self.mg.handle(coord)
        after = b.board
        new = [i for i in range(len(after)) if after[i] != before[i] and after[i] == mark]
        self.last_u = new[-1] if new else -1
        self.last_a = -1
        self._sfx.append("move")
        self.push(self._bd_state())
        if b.pending >= 0 and not b.done:
            self._bd_her_turn()
        return {"ok": True}

    def _bd_her_turn(self) -> None:
        b = self.mg.board
        self._thinking = True
        self.push(self._bd_state(hint="（她想了想…）"))
        mark = self._BD_MARK[self.kind]

        def work():
            time.sleep(random.uniform(2.0, 5.5))
            # 候选制：引擎先给一个推荐落点，再随机补两个空位，让她自己选
            try:
                pending = int(getattr(b, "pending", -1))
                empty = [i for i in range(len(b.board)) if b.board[i] in (" ", "")]
                cands = []
                if pending in empty:
                    cands.append(pending)
                for x in random.sample(empty, min(1, len(empty))):
                    if x not in cands:
                        cands.append(x)
                if len(cands) >= 2:
                    def _cell_desc(i):
                        if self.kind == "ttt":
                            return "第 %d 格（%d 行 %d 列）" % (i + 1, i // 3 + 1, i % 3 + 1)
                        return "%s%d" % (chr(65 + i % 9), i // 9 + 1)
                    pick = self._model_choice(
                        "你在和老大下%s，轮到你（%s）。当前棋盘：\n%s\n你想落在哪？"
                        % ("井字棋" if self.kind == "ttt" else "五子棋",
                           "O" if self.kind == "ttt" else "○",
                           "\n".join(" ".join(c if c not in (" ", "") else "·" for c in
                                              b.board[y * b.size:(y + 1) * b.size])
                                     for y in range(b.size))),
                        [_cell_desc(x) for x in cands], fallback=0, timeout=5)
                    b.pending = cands[pick]
            except Exception as exc:  # noqa: BLE001
                log("棋类候选选择失败，用引擎落点：%r" % exc)
            before = list(b.board)
            try:
                b.apply_pending()
            except Exception as exc:  # noqa: BLE001
                log("棋类她落子失败：%r" % exc)
            after = b.board
            cells = [i for i in range(len(after)) if after[i] != before[i] and after[i] != mark]
            self.last_a = cells[-1] if cells else -1
            self.last_u = -1
            self._thinking = False
            self._sfx.append("move")
            self.push(self._bd_state())
            if self._bd_check():
                line = self.speak_fact(
                    "（%s刚结束）用你的语气说一句（10~18 字）：赢了得意、输了耍赖或「再来」。" %
                    ("井字棋" if self.kind == "ttt" else "五子棋"), force=True,
                    fallback="再来一局？")
                if line:
                    self.line = line
                    self.push(self._bd_state(hint=line))
                return
            line = self.speak_fact(
                "（你俩在下%s，你刚下了一步）用你自己的语气说一句（10~18 字），"
                "别报坐标。" % ("井字棋" if self.kind == "ttt" else "五子棋"))
            if line:
                self.line = line
                self.push(self._bd_state(hint=line))

        threading.Thread(target=work, daemon=True).start()

    # ---------- 钓鱼 ----------
    @staticmethod
    def _fish_log_line(rec: dict) -> str:
        if not rec or not rec.get("who"):
            return ""
        who = "你" if rec.get("who") == "you" else "泡泡"
        s = "%s问「%s」" % (who, rec.get("ask") or "?")
        if rec.get("got"):
            s += "：要到 %d 张" % int(rec.get("got") or 0)
        elif rec.get("draw"):
            s += "：没要到，牌堆钓到「%s」" % rec.get("draw")
            if rec.get("draw_ok"):
                s += "（正好是这张）"
        else:
            s += "：没要到，牌堆也空了"
        if rec.get("books"):
            s += " ｜ " + str(rec.get("books")).replace("\n", "；")
        return "🎣 " + s

    def _fish_state(self, hint: str = "") -> dict:
        f = self.fish
        if f.done:
            self._record_end_ach(
                "fish", "钓鱼一局：你凑了 %d 本，泡泡 %d 本，牌库剩 %d 张。"
                % (f.my_books, f.her_books, len(f.pool)))
        return {"game": "fish", "mine": list(f.mine), "her": len(f.hers),
                "my_books": f.my_books, "her_books": f.her_books, "done": f.done,
                "pool": len(f.pool), "history": list(f.history[-12:]),
                "last_turn": dict(f.last_turn or {}),
                "log": [self._fish_log_line(x) for x in f.history[-12:]],
                "hint": hint or (f.msg or "点一张你手里的牌，向她要同一个点数")}

    def _fish_hit(self, p: dict) -> dict:
        f = self.fish
        act = str(p.get("act") or "ask")
        if act == "restart":
            return self.new()
        if act == "first":
            choice = str(p.get("choice") or "first")
            if choice == "random":
                choice = "first" if random.random() < 0.5 else "last"
            if choice == "last":
                self._sfx.append("card")
                try:
                    f._her_turn()
                except Exception as exc:  # noqa: BLE001
                    log("钓鱼她先手失败：%r" % exc)
            self.push(self._fish_state())
            return {"ok": True}
        if f.done:
            return {"ok": True}
        rank = str(p.get("rank") or "")
        if not rank:
            return {"ok": False}
        if rank not in f.mine:
            return {"ok": False, "error": "你手里没有 %s，只能问自己有的点数。" % rank}
        self._sfx.append("card")
        try:
            # 候选制：只给两个最推荐的点数（手里张数多的优先）
            hers = sorted(set(f.hers),
                          key=lambda r: (-f.hers.count(r), BG.GoFish._rank_key(r)))[:2]
            if hers:
                pick = self._model_choice(
                    "你在玩纸牌钓牌（Go Fish，不是钓鱼）。你手里有：%s。"
                    "你想问老大要哪个点数？" % "、".join(hers),
                    ["问「%s」" % x for x in hers], fallback=0, timeout=5)
                f.forced_rank = hers[pick]
            f.move(rank)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)}
        self.push(self._fish_state())
        line = self.speak_fact(
            "（你们在玩纸牌游戏「钓牌/Go Fish」，不是在河边钓鱼；用你的语气说一句（10~18 字），"
            "说说刚才要牌/给牌的感觉，别报点数。）")
        if line:
            self.line = line
            self.push(self._fish_state(hint=line))
        return {"ok": True}

    # ---------- UNO ----------
    def _uno_state(self, hint: str = "") -> dict:
        u = self.uno
        mine = [list(c) if isinstance(c, (list, tuple)) else str(c) for c in u.mine]
        top = list(u.top) if isinstance(u.top, (list, tuple)) else str(u.top)
        if u.done:
            names = ["你", "泡泡", "路人甲", "路人乙"]
            who = ("%s 赢了" % names[u.winner]) if 0 <= u.winner < 4 else "平局"
            self._record_end_ach(
                "uno", "UNO 一局（四人）：%s；你剩 %d 张、泡泡剩 %d 张、路人甲剩 %d 张、"
                "路人乙剩 %d 张。" % (who, len(u.mine), len(u.opps[0]),
                                      len(u.opps[1]), len(u.opps[2])))
        opps = [{"name": name, "cards": len(u.opps[i])}
                for i, name in enumerate(("泡泡", "路人甲", "路人乙"))]
        return {"game": "uno", "mine": mine, "top": top, "color": u.color,
                "her": len(u.hers), "done": u.done, "opps": opps,
                "turn": int(u.turn), "winner": int(u.winner),
                "hint": hint or ("轮到你——点一张能出的牌，或者摸一张" if not u.done
                                 else "这局结束")}

    def _uno_hit(self, p: dict) -> dict:
        u = self.uno
        act = str(p.get("act") or "play")
        if act == "restart":
            return self.new()
        if act == "first":
            choice = str(p.get("choice") or "first")
            if choice == "random":
                choice = "first" if random.random() < 0.5 else "last"
            if choice == "last":
                self._sfx.append("card")
                try:
                    u._her_turn()
                except Exception as exc:  # noqa: BLE001
                    log("UNO 她先手失败：%r" % exc)
            self.push(self._uno_state())
            return {"ok": True}
        if u.done:
            return {"ok": True}
        self._sfx.append("card")
        # 候选制：她自己的手牌里，能出的牌 + 摸一张，让她自己选
        try:
            import uno as _uno
            plays = []
            for i, c in enumerate(u.hers):
                if c[0] == "黑" or c[0] == u.color or c[1] == u.top[1]:
                    plays.append((i, c))
            plays = plays[:2]   # 只给两个最推荐
            opts = [_uno._card_str(c) for _i, c in plays]
            if len(opts) < 2:
                opts.append("摸一张")
            pick = self._model_choice(
                "你在和老大玩 UNO。台面是 %s，当前颜色 %s。你手里有：%s。"
                "你想出哪张，还是摸一张？" % (
                    _uno._card_str(u.top), u.color,
                    "、".join(_uno._card_str(c) for c in u.hers)),
                opts, fallback=0, timeout=5)
            if pick < len(plays):
                u.forced_index = plays[pick][0]
            else:
                u.forced_index = -2
        except Exception as exc:  # noqa: BLE001
            log("UNO 候选选择失败，用引擎出牌：%r" % exc)
        if p.get("draw"):
            u.draw_turn()
        else:
            idx = int(p.get("i", -1))
            if idx < 0 or idx >= len(u.mine):
                return {"ok": False, "error": "没这张牌"}
            u.play(idx)
        self.push(self._uno_state())
        line = self.speak_fact("（你们在玩 UNO）用你的语气说一句（10~18 字），别报牌面。")
        if line:
            self.line = line
            self.push(self._uno_state(hint=line))
        return {"ok": True}

    def chat(self, text: str) -> dict:
        text = str(text or "").strip()
        if not text:
            return {"ok": False, "error": "空消息"}
        # 你画我猜：猜错以后老大爱直接在聊天框里提醒她 —— 那也算提示
        if self.kind == "draw" and self.draw is not None:
            d = self.draw
            if (d.phase in ("result", "guessing") and not d.correct and self._draw_image
                    and len(d.hints) < d.MAX_HINTS):
                r = self._draw_hit({"act": "hint", "text": text})
                if r.get("ok"):
                    return {"ok": True, "line": self.line}
        # 「下把让让我」→ 记到下一局
        soft = any(w in text for w in ("让让", "让我", "放水", "手下留情", "轻点", "让一让"))
        next_game = any(w in text for w in ("下把", "下一把", "下局", "下一局"))
        if soft:
            if next_game:
                self._mercy_next = True
                line = "行，下把让你。"
            else:
                self.mercy = True
                self._mercy_next = True
                line = "行吧，让你两手。"
            self._remember(line)
            self.line = line
            self._push_chat_line(line)
            self._speak_async(line)
            return {"ok": True, "line": line}
        ctx = ""
        try:
            if self.kind == "xq" and self.xq:
                who = "黑" if self.her_side == "b" else "红"
                ctx = "（你在跟老大下象棋，你执%s，%s。）" % (
                    who, "轮到你了" if self.xq.turn == self.her_side else "轮到他")
            elif self.kind == "ddz" and self.dd:
                seat = self.dd.landlord
                ctx = "（你们在打斗地主，%s是地主，你手上 %d 张。）" % (
                    ddz.Doudizhu.SEATS[seat] if seat >= 0 else "还没定", len(self.dd.hands[1]))
            elif self.kind in ("ttt", "gomoku"):
                ctx = "（你俩在下%s。）" % ("井字棋" if self.kind == "ttt" else "五子棋")
            elif self.kind == "fish":
                ctx = "（你俩在玩钓鱼。）"
            elif self.kind == "uno":
                ctx = "（你俩在玩 UNO。）"
            elif self.kind == "battle" and self.bt is not None:
                ctx = ("（你俩在合作打怪，第 %d 轮第 %d 波，%s。）"
                       % (self.bt.rounds, self.bt.wave,
                          "BOSS" if self.bt.wave == 4 else "小怪"))
            elif self.kind == "coop" and self.coop is not None:
                ctx = "（你俩被墙隔开关在两个房间，一起找密码。）" + self.coop.her_card()
        except Exception:  # noqa: BLE001
            ctx = ""
        line = ""
        try:
            line = ask_line((ctx + "\n" if ctx else "") + "老大在聊天框里说：" + text +
                            "\n用你自己的语气回他一两句（40 字内），别报坐标/牌面，别念规则。",
                            timeout=30)
        except Exception as exc:  # noqa: BLE001
            log("聊天请求异常：%r" % exc)
        line = (line.splitlines()[0] if line else "").strip()
        if not line:
            line = random.choice([
                "唔……我在听，你再说一遍？",
                "刚走神了，你刚才说啥？",
                "嗯？你再说一次，我这次认真听。",
            ])
        self._remember(line)
        self.line = line
        self._push_chat_line(line)
        self._speak_async(line)
        return {"ok": True, "line": line}

    def _push_chat_line(self, line: str) -> None:
        """聊天回复也进「她说过的话」记录，页面轮询能马上看到。"""
        try:
            st = dict(self.state or {})
            st["line"] = line
            st["hint"] = line
            self.push(st)
        except Exception as exc:  # noqa: BLE001
            log("聊天回写状态失败：%r" % exc)

GAME: Game | None = None


class Handler(BaseHTTPRequestHandler):
    server_version = "paopao-webgame"

    def log_message(self, fmt, *args):  # noqa: N802
        pass

    def _json(self, obj, code=200):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(data)
        except OSError:
            pass

    def _body(self) -> dict:
        try:
            n = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(n) if n else b"{}"
            data = json.loads(raw.decode("utf-8", "replace") or "{}")
            return data if isinstance(data, dict) else {}
        except Exception:  # noqa: BLE001
            return {}

    # ---------- 2026-12-28 小游戏「唱歌」：音频/封面/同步 ----------
    def _music_query(self) -> dict:
        try:
            return urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        except Exception:  # noqa: BLE001
            return {}

    def _serve_music_audio(self) -> None:
        """支持 Range 的 mp3 输出，浏览器才能随意拖动进度条。"""
        q = self._music_query()
        sid = (q.get("id") or [""])[0]
        fp = sing_music.audio_file(sid)
        if fp is None:
            self._json({"ok": False, "error": "歌库里没有这首歌"}, 404)
            return
        try:
            size = int(os.path.getsize(fp))
        except OSError:
            self._json({"ok": False, "error": "音频文件读不到"}, 404)
            return
        if size <= 0:
            self._json({"ok": False, "error": "音频文件是空的"}, 404)
            return
        start, end, status = 0, size - 1, 200
        rng = str(self.headers.get("Range") or "").strip()
        if rng:
            m = re.match(r"bytes=(\d*)-(\d*)$", rng)
            if not m or (not m.group(1) and not m.group(2)):
                self.send_response(416)
                self.send_header("Content-Range", "bytes */%d" % size)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if m.group(1):
                start = int(m.group(1))
                end = int(m.group(2)) if m.group(2) else size - 1
            else:
                n = int(m.group(2) or 0)
                start = max(0, size - n)
                end = size - 1
            if start >= size or end < start:
                self.send_response(416)
                self.send_header("Content-Range", "bytes */%d" % size)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            end = min(end, size - 1)
            status = 206
        length = end - start + 1
        self.send_response(status)
        self.send_header("Content-Type", "audio/mpeg")
        self.send_header("Accept-Ranges", "bytes")
        if status == 206:
            self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, size))
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        try:
            with open(fp, "rb") as f:
                f.seek(start)
                remain = length
                while remain > 0:
                    chunk = f.read(min(65536, remain))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remain -= len(chunk)
        except (OSError, BrokenPipeError):
            pass

    def _serve_music_cover(self) -> None:
        q = self._music_query()
        sid = (q.get("id") or [""])[0]
        fp = sing_music.cover_file(sid)
        if fp is None:
            self._json({"ok": False, "error": "没有封面"}, 404)
            return
        try:
            with open(fp, "rb") as f:
                raw = f.read()
        except OSError:
            self._json({"ok": False, "error": "封面读不到"}, 404)
            return
        ext = os.path.splitext(str(fp))[1].lower().lstrip(".")
        ctype = {"jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png",
                 "webp": "image/webp"}.get(ext, "application/octet-stream")
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "max-age=3600")
        self.end_headers()
        try:
            self.wfile.write(raw)
        except OSError:
            pass

    def _serve_bili_cover(self) -> None:
        """B站搜索结果封面：按 bvid 去 B站取一次并缓存，失败就让前端回退音符。"""
        q = self._music_query()
        bvid = (q.get("bvid") or [""])[0]
        fp = sing_music.bili_cover_file(bvid)
        if fp is None:
            self._json({"ok": False, "error": "没有这张封面"}, 404)
            return
        try:
            with open(fp, "rb") as f:
                raw = f.read()
        except OSError:
            self._json({"ok": False, "error": "封面读不到"}, 404)
            return
        self.send_response(200)
        self.send_header("Content-Type", "image/jpeg")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "max-age=3600")
        self.end_headers()
        try:
            self.wfile.write(raw)
        except OSError:
            pass

    def do_GET(self):  # noqa: N802
        if GAME:
            GAME.last_req = time.time()
        path = self.path.split("?")[0]
        if path == "/api/herart":
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            fn = os.path.basename((q.get("f") or [""])[0])
            base = os.path.join(ROOM_DIR, "画")
            fp = os.path.join(base, fn) if fn else ""
            try:
                with open(fp, "rb") as f:
                    raw = f.read()
            except OSError:
                self.send_response(404)
                self.end_headers()
                return
            ext = os.path.splitext(fn)[1].lower()
            if ext == ".apng":
                # 旧文件也按“只播一遍”发，避免已经画好的 APNG 还无限重播
                raw = _apng_play_once(raw)
            ctype = {"png": "image/png", "apng": "image/apng", "gif": "image/gif",
                     "jpg": "image/jpeg", "jpeg": "image/jpeg",
                     "webp": "image/webp"}.get(ext[1:], "application/octet-stream")
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            try:
                self.wfile.write(raw)
            except OSError:
                pass
            return
        if path == "/api/avatar":
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            who = (q.get("who") or ["her"])[0]
            who = "you" if who == "you" else "her"
            fn = (GAME._ident().get(who) or {}).get("avatar") if GAME else ""
            fp = os.path.join(GAME._chat_home(), fn) if (GAME and fn) else ""
            try:
                with open(fp, "rb") as f:
                    raw = f.read()
            except OSError:
                self.send_response(404)
                self.end_headers()
                return
            ext = os.path.splitext(fn)[1].lower()
            ctype = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg",
                     "gif": "image/gif", "webp": "image/webp"}.get(ext[1:],
                                                                   "application/octet-stream")
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "max-age=60")
            self.end_headers()
            try:
                self.wfile.write(raw)
            except OSError:
                pass
            return
        if path == "/api/emoji":
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            fn = os.path.basename((q.get("f") or [""])[0])
            g = GAME
            fp = os.path.join(g._emoji_dir(), fn) if (g and fn) else ""
            try:
                with open(fp, "rb") as f:
                    raw = f.read()
            except OSError:
                self.send_response(404)
                self.end_headers()
                return
            ext = os.path.splitext(fn)[1].lower()
            ctype = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg",
                     "gif": "image/gif", "webp": "image/webp"}.get(ext[1:], "application/octet-stream")
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "max-age=600")
            self.end_headers()
            try:
                self.wfile.write(raw)
            except OSError:
                pass
            return
        if path == "/api/state":
            self._json({"ok": True, "state": GAME.state if GAME else {}})
            return
        if path == "/api/music/library":
            try:
                self._json(sing_music.library_payload())
            except Exception as exc:  # noqa: BLE001
                self._json({"ok": False, "error": "歌库读取失败：%s" % exc}, 500)
            return
        if path == "/api/music/song":
            sid = (self._music_query().get("id") or [""])[0]
            song = sing_music.detail(sid)
            if song is None:
                self._json({"ok": False, "error": "歌库里没有这首歌"}, 404)
            else:
                self._json(song)
            return
        if path == "/api/music/audio":
            self._serve_music_audio()
            return
        if path == "/api/music/cover":
            self._serve_music_cover()
            return
        if path == "/api/music/bili_cover":
            self._serve_bili_cover()
            return
        if path == "/api/music/study":
            try:
                self._json({"ok": True, "state": sing_music.study_state(), "now": sing_music.current()})
            except Exception as exc:  # noqa: BLE001
                self._json({"ok": False, "error": str(exc)}, 500)
            return
        if path == "/api/music/now":
            # 2026-12-28：右键菜单本地 MCI 唱的进度也写进 pet_now；网页唱歌界面轮询这里来跟随。
            try:
                self._json({"ok": True, "now": sing_music.current()})
            except Exception as exc:  # noqa: BLE001
                self._json({"ok": False, "error": str(exc)}, 500)
            return
        if path in ("/", "/index.html"):
            path = "/index.html"
        full = os.path.normpath(os.path.join(WEB, path.lstrip("/")))
        if not full.startswith(WEB) or not os.path.isfile(full):
            self._json({"error": "not found"}, 404)
            return
        ctype = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
                 ".css": "text/css; charset=utf-8", ".png": "image/png", ".jpg": "image/jpeg",
                 ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp",
                 ".svg": "image/svg+xml", ".ico": "image/x-icon",
                 ".wav": "audio/wav", ".mp3": "audio/mpeg"}.get(
                     os.path.splitext(full)[1].lower(), "application/octet-stream")
        try:
            with open(full, "rb") as f:
                data = f.read()
        except OSError:
            self._json({"error": "read"}, 500)
            return
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(data)
        except OSError:
            pass

    def do_POST(self):  # noqa: N802
        if GAME:
            GAME.last_req = time.time()
        path = self.path.split("?")[0]
        body = self._body()
        if path == "/api/ready":
            # 页面刷新/被浏览器挂起后重新加载时，别把正在玩的局重新开一遍；
            # 只有宿主还没有任何状态时才 new。
            if GAME and GAME.state and GAME.state.get("game"):
                self._json(GAME.state)
            else:
                self._json(GAME.new() if GAME else {"error": "no game"})
            return
        if path == "/api/poll":
            if GAME and getattr(GAME, "kind", "") == "chat":
                try:
                    GAME._chat_poll_ext()
                except Exception:  # noqa: BLE001
                    pass
            self._json({"ok": True, "seq": GAME.seq if GAME else 0,
                        "state": GAME.state if GAME else {}})
            return
        if path == "/api/chat_sync":
            # 2026-12-15：桌宠的「快速对话」把聊天记录同步进对话窗口（只加记录，不触发 AI 回复）
            try:
                msgs = body.get("msgs") or []
                added = []
                for m in msgs:
                    if not isinstance(m, dict):
                        continue
                    who = str(m.get("who") or "you")
                    text = str(m.get("text") or "").strip()[:500]
                    if text:
                        added.append({"who": who, "text": text})
                if added:
                    if GAME and getattr(GAME, "kind", "") == "chat":
                        cur = getattr(GAME, "chat_msgs", None)
                        if cur is None:
                            cur = GAME.chat_msgs = GAME._chat_load()
                        cur.extend(added)
                        GAME._chat_save()
                        GAME.push(GAME._chat_state())
                    else:
                        p2 = os.path.join(ROOM_DIR, "聊天记录.json")
                        os.makedirs(os.path.dirname(p2), exist_ok=True)
                        data = []
                        if os.path.isfile(p2):
                            try:
                                with open(p2, "r", encoding="utf-8") as f2:
                                    got = json.load(f2)
                                if isinstance(got, list):
                                    data = [x for x in got if isinstance(x, dict)]
                            except Exception:  # noqa: BLE001
                                data = []
                        data.extend(added)
                        tmp = p2 + ".tmp"
                        with open(tmp, "w", encoding="utf-8") as f2:
                            json.dump(data[-400:], f2, ensure_ascii=False)
                        os.replace(tmp, p2)
                self._json({"ok": True, "added": len(added)})
            except Exception as exc:  # noqa: BLE001
                self._json({"ok": False, "error": str(exc)})
            return
        if path == "/api/music/search":
            try:
                self._json(sing_music.search(str(body.get("query") or "")))
            except Exception as exc:  # noqa: BLE001
                self._json({"ok": False, "error": "找歌失败：%s" % exc}, 500)
            return
        if path == "/api/music/search_bili":
            try:
                self._json(sing_music.search_bili(str(body.get("query") or "")))
            except Exception as exc:  # noqa: BLE001
                self._json({"ok": False, "error": "B站搜索失败：%s" % exc})
            return
        if path == "/api/music/learn":
            try:
                out = sing_music.start_learn(str(body.get("query") or ""))
                self._json(out, 200 if out.get("ok") else 409)
            except Exception as exc:  # noqa: BLE001
                self._json({"ok": False, "error": "学歌指令发送失败：%s" % exc}, 500)
            return
        if path == "/api/music/playing":
            try:
                out = sing_music.publish_playing(body)
                self._json(out, 200 if out.get("ok") else 404)
            except Exception as exc:  # noqa: BLE001
                self._json({"ok": False, "error": "同步桌宠失败：%s" % exc}, 500)
            return
        if path == "/api/hit":
            try:
                self._json(GAME.hit(body) if GAME else {"ok": False})
            except Exception as exc:  # noqa: BLE001
                log("hit 失败：%r" % exc)
                self._json({"ok": False, "error": "她卡了一下：%s" % exc})
            return
        if path == "/api/chat":
            try:
                self._json(GAME.chat(str(body.get("text") or "")) if GAME else {"ok": False})
            except Exception as exc:  # noqa: BLE001
                log("chat 失败：%r" % exc)
                self._json({"ok": False, "line": "唔……我刚才卡了一下，你再说一遍？",
                            "error": str(exc)})
            return
        if path == "/api/selfreport":
            try:
                with open(os.path.join(BASE, "_webgame_selfcheck.txt"), "w",
                          encoding="utf-8") as f:
                    f.write(json.dumps(body, ensure_ascii=False, indent=1) + "\n")
            except OSError:
                pass
            log("selfreport：%r" % (body,))
            self._json({"ok": True})
            if "--selfcheck" in sys.argv:
                threading.Thread(target=lambda: (time.sleep(1.0), os._exit(0)), daemon=True).start()
            return
        if path in ("/game/record", "/game/voice"):
            # 页面由小游戏宿主(8765)提供，但“按住说话”的录音器在网关(9888)。
            # 以前这里漏了转发，页面的 fetch('/game/record') 直接 404，
            # 网关的 GameRecorder 根本没被调用，表现就是按住说了没反应。
            try:
                self._json(_post(GATEWAY + path, body, timeout=25.0))
            except Exception as exc:  # noqa: BLE001
                log("语音中转失败 %s：%r" % (path, exc))
                self._json({"ok": False,
                            "error": "网关录音没接上：%s" % str(exc)[:120]})
            return
        if path == "/api/quit":
            try:
                sing_music.stop_owned()
            except Exception:  # noqa: BLE001
                pass
            self._json({"ok": True})
            threading.Thread(target=lambda: (time.sleep(0.3), os._exit(0)), daemon=True).start()
            return
        self._json({"error": "not found"}, 404)


def _pick_port() -> int:
    base = int(os.environ.get("PAOPAO_WEBGAME_PORT") or 8765)
    for port in range(base, base + 25):
        # 2026-12-28：Windows 的 SO_REUSEADDR 允许两个进程绑同一个端口。
        # 以前旧宿主还在退出，新宿主也绑上 8765，页面请求会在两个游戏之间乱跳
        #（右键小游戏开了 home，却连到旧的唱歌/象棋宿主）。先探一下，有人听就换下一个。
        probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        probe.settimeout(0.15)
        try:
            busy = probe.connect_ex(("127.0.0.1", port)) == 0
        finally:
            probe.close()
        if busy:
            continue
        try:
            srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        except OSError:
            continue
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        log("服务在 127.0.0.1:%d" % port)
        return port
    raise SystemExit("没有可用端口")


def _launch_edge(url: str):
    exe = EDGE
    if not os.path.isfile(exe):
        for cand in (r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
                     os.path.expanduser(r"~\AppData\Local\Microsoft\Edge\Application\msedge.exe")):
            if os.path.isfile(cand):
                exe = cand
                break
    os.makedirs(PROFILE, exist_ok=True)
    # --new-window：旧的小游戏窗还开着时，别让 Edge 只把旧窗提到前面（旧页面连的是
    # 已经退掉的旧宿主，看起来就是“点了小游戏打不开”）。强制开新窗，URL 带新端口。
    cmd = [exe, "--new-window", "--app=" + url, "--window-size=1010,1000", "--window-position=120,40",
           "--user-data-dir=" + PROFILE, "--no-first-run", "--no-default-browser-check"]
    log("启动 Edge：%s" % url)
    return subprocess.Popen(cmd)


def main() -> int:
    global GAME
    kind = "home"
    for a in sys.argv[1:]:
        if a in ("xq", "ddz", "ttt", "gomoku", "fish", "uno", "coop", "home", "battle",
                 "shop", "detective", "escape", "trial", "loop", "ace", "agent",
                 "novel", "idiom", "story", "turtle", "rps", "guess", "draw", "monopoly",
                 "chat", "sing"):
            kind = a
    GAME = Game(kind)
    log("开的是：%s" % kind)
    port = _pick_port()
    selfcheck = "--selfcheck" in sys.argv
    url = "http://127.0.0.1:%d/index.html?game=%s%s" % (port, kind, "&selfcheck=1" if selfcheck else "")
    proc = _launch_edge(url)
    threading.Thread(target=lambda: (None,), daemon=True).start()
    # 小游戏开着 → 告诉网关（暂停主动识屏、语音闸门）
    def beat():
        while True:
            try:
                payload = {"active": True}
                gk = str(getattr(GAME, "kind", "") or "")
                if gk and gk not in ("home", "ach", "random", "chat"):
                    payload.update({"game": gk, "name": _game_name(gk)})
                _post(GATEWAY + "/game/active", payload, timeout=5)
            except Exception:  # noqa: BLE001
                pass
            time.sleep(30)
    threading.Thread(target=beat, daemon=True).start()
    # 不等 Edge 进程：Edge 的 launcher 常常拉完窗口就自己退，等它就白开了。
    # 页面关掉时会 sendBeacon('/api/quit')；万一没发，24 小时没请求也退。
    # 以前这里还有「launcher 退出 + 20 秒没请求就退」——切到后台/挂机一会儿
    # 页面轮询被浏览器节流，服务就被这个条件杀了，回来就卡死。
    try:
        while True:
            time.sleep(1.0)
            if time.time() - GAME.last_req > 86400:
                break
    except KeyboardInterrupt:
        pass
    try:
        _post(GATEWAY + "/game/active", {"active": False}, timeout=5)
    except Exception:  # noqa: BLE001
        pass
    try:
        sing_music.stop_owned()
    except Exception:  # noqa: BLE001
        pass
    try:
        if LIFE_MEMORY is not None:
            live = LIFE_MEMORY.get_live("game")
            if live.get("active") and (live.get("kind") or live.get("name")):
                LIFE_MEMORY.record_activity(
                    "game_end", "关掉了小游戏《%s》" % str(live.get("name") or live.get("kind") or "小游戏"),
                    channel="webgame", source="self", importance=0.45,
                    refs={"game": live.get("kind") or ""})
            LIFE_MEMORY.clear_live("game")
    except Exception:  # noqa: BLE001
        pass
    log("窗口关了")
    return 0


if __name__ == "__main__":
    sys.exit(main())
