# -*- coding: utf-8 -*-
"""泡泡的统一记忆入口（2026-12-27）。

三层各司其职：
  L0 人设：仍由现有 AGENT.md / 角色提示词负责（本文件不碰）。
  L1 识海：长期事实、偏好、约定、决定，使用 little-whale-memory V2.0.2 的识海算法
           （vendor/little_whale_memory.py，MIT，稀疏标签图 + 单跳召回 + 权重/衰减）。
  L2 实时经历：activity.jsonl，只追加的时间线。由桌宠、网关、小游戏、识屏等真实功能写入。
  L3 此刻/会话：live/*.json + 各宿主自己的对话历史；每次聊天时临时拼一小块上下文，不落盘成事实。

关键原则：经历是“发生过什么”，识海是“她记住/认定什么”；不要把每一局棋盘和每个动作都塞进 L1，
也不要把所有经历每轮都注入。聊天只拿：此刻 + 最近几条经历 + 少量相关旧事。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
import threading
import time
import uuid
from collections import Counter, defaultdict
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VENDOR = ROOT / "vendor"
if str(VENDOR) not in sys.path:
    sys.path.insert(0, str(VENDOR))
import little_whale_memory as lwm  # noqa: E402

STATE = Path(os.environ.get("PAOPAO_MEMORY_STATE_DIR") or (ROOT / "state"))
CORE_DIR = STATE / "core"
ACTIVITY_FILE = STATE / "activity.jsonl"
LIVE_DIR = STATE / "live"
CORE_LOCK_FILE = STATE / "core.lock"
LONGTERM_FILE = STATE / "longterm_memory.json"
PET_ACTIVITY_FILE = Path(os.environ.get("PAOPAO_PET_ACTIVITY_FILE") or
                         (ROOT.parent / "gateway" / "room_state" / "pet_activity.json"))
_ACTIVITY_LOCK = threading.RLock()
_CORE_LOCK = threading.RLock()

KIND_LABEL = {
    "action": "动作", "click": "帮她点按钮", "open": "开程序", "task_start": "开始忙",
    "task_end": "忙完", "fed": "收东西", "desk": "看桌面", "interrupted": "被打断",
    "fail": "没做成", "game_start": "小游戏", "game_ach": "小游戏成就",
    "vision": "识屏", "room": "房间", "selfplay": "自己玩", "chat": "聊天",
}
CHANNEL_LABEL = {
    "chat": "和老大聊天", "voice": "和老大语音", "chat_window": "对话窗口",
    "naluo": "和娜洛聊天", "game": "小游戏", "vision": "识屏", "selfplay": "自己玩",
}
_OWNER_CHANNELS = {"", "chat", "voice", "chat_window", "vision"}
SENSITIVE_RE = re.compile(
    r"(?:密码|口令|验证码|银行卡|卡号|身份证|护照号|私钥|助记词|api[\s_-]*key|access[\s_-]*token)",
    re.I)


# ---------------------------------------------------------------- 小工具
def _clip(value, limit: int) -> str:
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)].rstrip() + "…"


def looks_sensitive(text: str) -> bool:
    """粗筛凭证类内容：不写进识海、不在经历流里存原文（宁可少记一次）。"""
    return bool(SENSITIVE_RE.search(str(text or "")))


def _atomic_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
            f.write("\n")
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


@contextmanager
def _cross_process_lock(path: Path, timeout: float = 6.0):
    """同一台机器上多个进程写 mind_graph.json 时用；Windows 用 msvcrt 锁一个字节。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    f = open(path, "a+b")
    try:
        f.seek(0, os.SEEK_END)
        if f.tell() == 0:
            f.write(b"0")
            f.flush()
        if os.name == "nt":
            import msvcrt
            t0 = time.time()
            while True:
                try:
                    f.seek(0)
                    msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    if time.time() - t0 > timeout:
                        raise TimeoutError("识海文件锁超时: %s" % path)
                    time.sleep(0.03)
            try:
                yield
            finally:
                try:
                    f.seek(0)
                    msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass
        else:
            import fcntl
            fcntl.flock(f.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(f.fileno(), fcntl.LOCK_UN)
    finally:
        f.close()


# ---------------------------------------------------------------- L1 识海
def remember_fact(text: str, level: str = "normal", tags=None, raw: str = "",
                  source: str = "owner") -> dict:
    """写一条长期事实。source: owner=老大说的 / self=她自己说的 / group / web。"""
    with _CORE_LOCK, _cross_process_lock(CORE_LOCK_FILE):
        g = lwm.load(CORE_DIR)
        clean = str(text or "").strip()
        if not clean:
            raise ValueError("fact text is empty")
        if looks_sensitive(clean):
            raise ValueError("疑似密码/凭证的内容不写进识海")
        for n in g.get("nodes") or []:
            if str(n.get("text") or "").strip() == clean:
                return n
        node = lwm.add_node(g, clean, level=level, tags=list(tags or []), source=source, raw=raw,
                            state_dir_hint=str(CORE_DIR))
        lwm.save(CORE_DIR, g)
        return node


def _is_private_memory(item: dict) -> bool:
    tags = set(str(t) for t in (item.get("tags") or []))
    return (str(item.get("source") or "") == "owner"
            or bool(tags & {"主人", "老大私聊", "私密"}))


def recall_core(query: str, top: int = 5, *, exclude_private: bool = False) -> list[dict]:
    """召回并像上游一样强化直接命中的节点；返回带 score/via 的条目。"""
    with _CORE_LOCK, _cross_process_lock(CORE_LOCK_FILE):
        g = lwm.load(CORE_DIR)
        want = max(1, int(top)) * (3 if exclude_private else 1)
        items = lwm.recall(g, str(query or ""), top=want)
        if exclude_private:
            items = [x for x in items if not _is_private_memory(x)][:max(1, int(top))]
        lwm.save(CORE_DIR, g)
        return items


def core_block(query: str, top: int = 5, max_chars: int = 400, *,
               exclude_private: bool = False) -> str:
    try:
        items = recall_core(query, top=top, exclude_private=exclude_private)
        return lwm.render(items, max_chars=max_chars, max_items=max(1, top))
    except Exception:
        return ""


def core_stats() -> dict:
    with _cross_process_lock(CORE_LOCK_FILE):
        g = lwm.load(CORE_DIR)
        try:
            st = lwm.stats(g)
        except Exception:
            st = {"nodes": len(g.get("nodes") or []), "edges": len(g.get("edges") or [])}
        st["algo_version"] = getattr(lwm, "ALGO_VERSION", "")
        return st


def consolidate_core(abstract: bool = False) -> dict:
    with _CORE_LOCK, _cross_process_lock(CORE_LOCK_FILE):
        g = lwm.load(CORE_DIR)
        result = lwm.consolidate(g, abstract=bool(abstract))
        lwm.save(CORE_DIR, g)
        return result


# ---------------------------------------------------------------- 此刻 / 实时
def set_live(name: str, data: dict) -> None:
    obj = dict(data or {})
    obj["updated_at"] = time.time()
    _atomic_json(LIVE_DIR / ("%s.json" % re.sub(r"[^a-zA-Z0-9_-]", "_", str(name))), obj)


def get_live(name: str, max_age: float | None = None) -> dict:
    p = LIVE_DIR / ("%s.json" % re.sub(r"[^a-zA-Z0-9_-]", "_", str(name)))
    try:
        obj = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {}
    if not isinstance(obj, dict):
        return {}
    if max_age is not None and time.time() - float(obj.get("updated_at") or 0) > max_age:
        return {}
    return obj


def clear_live(name: str) -> None:
    set_live(name, {"active": False})


def pet_live_state(max_age: float = 12.0) -> dict:
    try:
        st = json.loads(PET_ACTIVITY_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}
    if not isinstance(st, dict):
        return {}
    if max_age and time.time() - float(st.get("at") or 0) > max_age:
        return {}
    return st


def describe_pet_state(st: dict | None = None) -> str:
    st = pet_live_state() if st is None else (st or {})
    if not st:
        return ""
    if not st.get("visible"):
        return "她现在隐藏着，没在桌面上露面"
    bits = []
    tasks = []
    for item in st.get("active_tasks") or []:
        if isinstance(item, dict):
            note = str(item.get("note") or item.get("token") or "").strip()
        else:
            note = str(item).strip()
        if note and note not in tasks:
            tasks.append(note)
    if tasks:
        bits.append("手上正在忙：%s" % "、".join(_clip(x, 40) for x in tasks[:3]))
    if st.get("exercise"):
        bits.append("正在陪老大锻炼")
    if st.get("singing"):
        bits.append("正在唱歌")
    if st.get("studying"):
        bits.append("正在学歌")
    if st.get("talking"):
        bits.append("正在说话")
    cur = str(st.get("current") or "")
    label = str(st.get("current_label") or st.get("action_label") or "").strip()
    if not bits and cur:
        if cur == "idle":
            bits.append("现在空闲着，待在桌面上")
        elif cur in ("move", "walk"):
            bits.append("正在走来走去")
        elif cur == "drag":
            bits.append("正被老大拖着")
        elif cur == "turn":
            bits.append("正在转身")
        elif label:
            bits.append("当前的动作是「%s」" % _clip(label, 40))
        elif cur:
            bits.append("当前动作：%s" % _clip(cur, 30))
    elif not bits:
        bits.append("在桌面上待着")
    return "；".join(bits)


# ---------------------------------------------------------------- L2 经历流
def _read_events(tail_lines: int = 6000) -> list[dict]:
    if not ACTIVITY_FILE.exists():
        return []
    out = []
    try:
        with open(ACTIVITY_FILE, "r", encoding="utf-8") as f:
            lines = f.readlines()[-tail_lines:]
    except OSError:
        return []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if isinstance(rec, dict):
            out.append(rec)
    return out


def record_activity(kind: str, summary: str = "", detail: str = "", *, channel: str = "",
                    source: str = "self", importance: float = 0.5, tags=None, refs=None,
                    ts: float | None = None, dedupe_key: str = "", dedupe_seconds: float = 0,
                    **extra) -> dict:
    """追加一条“真的发生过”的经历。写入失败不能影响宿主功能，调用方自行包 try/except。"""
    now = time.time() if ts is None else float(ts)
    rec = {
        "id": "a%013d_%s" % (int(now * 1000), uuid.uuid4().hex[:4]),
        "ts": round(now, 3),
        "at": datetime.fromtimestamp(now).isoformat(timespec="seconds"),
        "kind": _clip(kind, 32),
        "summary": _clip(summary, 300),
        "detail": _clip(detail, 1000),
        "channel": _clip(channel, 32),
        "source": _clip(source, 32),
        "importance": max(0.0, min(1.0, float(importance))),
        "tags": [str(t)[:32] for t in (tags or []) if str(t).strip()][:12],
        "refs": refs if isinstance(refs, dict) else {},
    }
    for key, value in extra.items():
        if value is not None:
            rec[str(key)[:32]] = value
    with _ACTIVITY_LOCK:
        if dedupe_key and dedupe_seconds > 0:
            for old in reversed(_read_events(80)):
                if old.get("dedupe_key") == dedupe_key and now - float(old.get("ts") or 0) <= dedupe_seconds:
                    return old
        if dedupe_key:
            rec["dedupe_key"] = dedupe_key
        ACTIVITY_FILE.parent.mkdir(parents=True, exist_ok=True)
        data = (json.dumps(rec, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
        fd = os.open(str(ACTIVITY_FILE), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
        try:
            os.write(fd, data)
        finally:
            os.close(fd)
    return rec


def record_chat(channel: str, user_text: str, reply: str = "", *, source: str = "owner",
                importance: float = 0.45, extra: str = "") -> dict:
    if looks_sensitive(user_text) or looks_sensitive(reply):
        return record_activity(
            "chat", "老大聊了一件涉及密码/凭证的事（原文没有落盘）", channel=channel,
            source=source, importance=min(float(importance), 0.3), tags=["敏感已省略"],
            detail="")
    summary = "老大说：「%s」" % _clip(user_text, 110)
    if reply:
        summary += "；你回：「%s」" % _clip(reply, 150)
    if extra:
        summary += "（%s）" % _clip(extra, 60)
    return record_activity("chat", summary, channel=channel, source=source, importance=importance,
                           detail=_clip(reply, 1000), refs={"user": _clip(user_text, 600),
                                                            "assistant": _clip(reply, 900)})


def _as_set(v) -> set:
    if v is None:
        return set()
    if isinstance(v, str):
        return {v}
    return set(v)


def recent_events(limit: int = 20, minutes: float | None = 240, kinds=None, exclude_kinds=None,
                  channels=None, exclude_channels=None, min_importance: float | None = None,
                  now: float | None = None) -> list[dict]:
    now = time.time() if now is None else float(now)
    include = _as_set(kinds)
    exclude = _as_set(exclude_kinds)
    ch_include = _as_set(channels)
    ch_exclude = _as_set(exclude_channels)
    rows = []
    for rec in _read_events():
        ts = float(rec.get("ts") or 0)
        if minutes is not None and now - ts > float(minutes) * 60:
            continue
        k = str(rec.get("kind") or "")
        if include and k not in include:
            continue
        if k in exclude:
            continue
        ch = str(rec.get("channel") or "")
        if ch_include and ch not in ch_include:
            continue
        if ch in ch_exclude:
            continue
        if min_importance is not None and float(rec.get("importance") or 0) < float(min_importance):
            continue
        rows.append(rec)
    rows.sort(key=lambda r: float(r.get("ts") or 0))
    return rows[-max(1, int(limit)):]


def _rel_time(ts: float, now: float) -> str:
    delta = max(0.0, now - float(ts or 0))
    if delta < 90:
        return "刚刚"
    if delta < 3600:
        return "%d分钟前" % max(1, int(delta // 60))
    dt = datetime.fromtimestamp(ts)
    today = datetime.fromtimestamp(now).date()
    days = (today - dt.date()).days
    if days == 0:
        return "今天 %s" % dt.strftime("%H:%M")
    if days == 1:
        return "昨天 %s" % dt.strftime("%H:%M")
    return dt.strftime("%m-%d %H:%M")


def format_recent(events: list[dict], now: float | None = None, max_items: int = 8,
                  max_chars: int = 900) -> str:
    now = time.time() if now is None else float(now)
    picked = list(events or [])[-max(1, int(max_items)):]
    lines = []
    for rec in reversed(picked):
        line = "- %s：%s" % (_rel_time(float(rec.get("ts") or 0), now),
                            _clip(rec.get("summary") or rec.get("detail") or "", 150))
        lines.append(line)
    lines.reverse()
    # 超长时从最旧的开始删
    while len(lines) > 1 and sum(len(x) + 1 for x in lines) > max_chars:
        lines.pop(0)
    return "\n".join(lines)


def recent_chats(limit: int = 4, minutes: float = 720, channel: str | None = None,
                 include_same_channel: bool = True, now: float | None = None) -> list[dict]:
    excl = None if include_same_channel or not channel else channel
    return recent_events(limit=limit, minutes=minutes, kinds=("chat",),
                         exclude_channels=excl, now=now)


def _chat_speaker(rec: dict) -> str:
    """聊天记录里说话的人名（refs.speaker，退而解析「XX对她说」）。"""
    try:
        sp = str((rec.get("refs") or {}).get("speaker") or "").strip()
        if sp:
            return sp
    except Exception:  # noqa: BLE001
        pass
    s = str(rec.get("summary") or "").strip()
    for sep in ("对她说", "对他说"):
        i = s.find(sep)
        if 0 < i <= 12:
            return s[:i].strip("「」\"' ")
    return ""


def _chat_partner_names(records: list[dict]) -> list[str]:
    names = set()
    for rec in records:
        if rec.get("kind") != "chat":
            continue
        sp = _chat_speaker(rec)
        if len(sp) >= 2 and sp != "泡泡":
            names.add(sp)
        ch = str(rec.get("channel") or "")
        label = CHANNEL_LABEL.get(ch, "")
        if label.startswith("和") and label.endswith("聊天"):
            nm = label[1:-2]
            if len(nm) >= 2 and nm != "老大":
                names.add(nm)
    return sorted(names, key=len, reverse=True)


# 旧事检索用：这些词只表示“在回忆/在问”，不拿它们去匹配内容。
_RECALL_STOP_PHRASES = (
    "聊过", "聊了", "聊啥", "聊什么", "聊天记录", "和谁聊", "跟谁聊", "和谁", "跟谁",
    "说过", "说啥", "说什么", "做过", "做啥", "做什么", "玩过", "玩啥", "玩什么",
    "什么", "怎么", "怎样", "怎么样", "为什么", "是不是", "有没有", "哪里", "哪个", "叫什么",
    "上次", "上回", "以前", "之前", "过去", "曾经", "刚才", "最近", "现在",
    "今天", "昨天", "前天", "明天", "还记得", "记得", "回忆", "一起", "我们", "咱俩", "咱们",
    "后来", "玩的", "看的", "说的", "做的", "干的", "经历的", "发生的",
)
_RECALL_STOP = set()
for _p in _RECALL_STOP_PHRASES:
    _RECALL_STOP.add(_p)
    for _n in (2, 3, 4):
        for _i in range(max(0, len(_p) - _n + 1)):
            _RECALL_STOP.add(_p[_i:_i + _n])

_OLD_MARKERS = ("以前", "上次", "上回", "之前", "曾经", "过去", "那回", "那次", "早先",
                "从前", "聊过", "聊了", "说过", "做过", "玩过", "发生过", "还记得",
                "记得", "回忆", "和谁聊", "跟谁聊", "和谁说过", "跟谁说过")
_CHAT_RECALL_WORDS = ("聊过", "聊了", "聊什么", "聊啥", "聊天记录", "说过什么",
                      "和谁聊", "跟谁聊", "和谁说过", "跟谁说过")
_EVENT_RECALL_WORDS = ("做过什么", "干了什么", "玩过什么", "做过啥", "干了啥",
                       "玩过啥", "做过哪些", "干过什么", "干过啥")
_TOPIC_STOP = {
    "接下来", "接下", "下来", "出来", "起来", "一首", "首歌", "一声", "时候",
    "现在", "知道", "觉得", "可以", "一个", "这个", "那个", "没有", "不是",
    "就是", "还是", "真的", "好像", "已经", "然后", "可是", "所以", "因为",
    "如果", "但是", "样子", "声音", "大家", "谢谢", "一起", "帮我把", "跟我说",
    "聊天",
}
_SEARCH_CHAR_STOP = set(lwm._STOP_CHARS) | set("过么什怎样哪谁次以前后")


def _visible_event(rec: dict, channel: str) -> bool:
    """和娜洛/游戏角色聊天时，不把老大和她的私聊内容带进检索结果。"""
    if channel in _OWNER_CHANNELS:
        return True
    return str(rec.get("channel") or "") not in _OWNER_CHANNELS


def _group_chat_sessions(chats: list[dict]) -> list[list[dict]]:
    """按频道切场：同频道里相邻两句空档超过 1 小时就算另一场。"""
    by = defaultdict(list)
    for rec in chats:
        by[str(rec.get("channel") or "")].append(rec)
    sessions = []
    for _ch, rows in by.items():
        rows.sort(key=lambda r: float(r.get("ts") or 0))
        if not rows:
            continue
        cur = [rows[0]]
        for rec in rows[1:]:
            if float(rec.get("ts") or 0) - float(cur[-1].get("ts") or 0) > 3600:
                sessions.append(cur)
                cur = [rec]
            else:
                cur.append(rec)
        sessions.append(cur)
    sessions.sort(key=lambda s: float(s[0].get("ts") or 0))
    return sessions


def _session_people(sess: list[dict]) -> list[str]:
    ch = str(sess[0].get("channel") or "")
    if ch in _OWNER_CHANNELS:
        return ["老大"]
    if ch == "naluo":
        return ["娜洛"]
    names = []
    for rec in sess:
        sp = _chat_speaker(rec)
        if len(sp) >= 2 and sp != "泡泡" and sp not in names:
            names.append(sp)
        if len(names) >= 6:
            break
    if not names:
        label = CHANNEL_LABEL.get(ch, "")
        if label.startswith("和") and label.endswith("聊天"):
            names.append(label[1:-2])
    return names


def _session_title(sess: list[dict]) -> str:
    ch = str(sess[0].get("channel") or "")
    if ch in _OWNER_CHANNELS:
        return "和老大聊天"
    names = _session_people(sess)
    if ch == "naluo" and "娜洛" not in names:
        names.insert(0, "娜洛")
    if names:
        if len(names) <= 2:
            return "和%s聊天" % "、".join(names)
        return "和%s等人聊天" % "、".join(names[:2])
    return CHANNEL_LABEL.get(ch, ch or "聊天")


def _pick_session_lines(sess: list[dict], head: int = 2, mid: int = 10,
                        tail: int = 12) -> list[dict]:
    """长场次采样：留开头、均匀抽中间、留结尾，避免只有开头或只有结尾。"""
    n = len(sess)
    if n <= head + mid + tail:
        return list(sess)
    idxs = set(range(0, min(head, n)))
    tail_start = max(0, n - tail)
    idxs.update(range(tail_start, n))
    span = max(1, tail_start - head)
    for k in range(mid):
        idxs.add(min(n - 1, head + int(k * span / max(1, mid))))
    return [sess[i] for i in sorted(idxs) if 0 <= i < n]


def _is_recall_stop_token(tok: str) -> bool:
    if not tok:
        return True
    if tok in _RECALL_STOP:
        return True
    for p in _RECALL_STOP_PHRASES:
        if p in tok or (len(tok) >= 2 and tok in p):
            return True
    return False


def _query_tokens(text: str) -> list[str]:
    stripped = _strip_recall_phrases(text)
    compact = re.sub(r"[的了着过吗呢吧啊哦嗯]", "", stripped)
    out = []
    raw = lwm.tokens(stripped) + lwm.tokens(compact)
    for tok in lwm.expand_tokens(raw):
        if not _is_recall_stop_token(tok) and tok not in out:
            out.append(tok)
    return out


def _strip_recall_phrases(text: str) -> str:
    """把“上次/聊过/什么”这类只表示在回忆的词先拿掉，再拿去匹配内容。"""
    s = str(text or "")
    for p in sorted(_RECALL_STOP_PHRASES, key=len, reverse=True):
        if p and p in s:
            s = s.replace(p, " ")
    return s


def _meaningful_chars(text: str) -> set:
    return {ch for ch in str(text or "")
            if "\u4e00" <= ch <= "\u9fff" and ch not in _SEARCH_CHAR_STOP}


def _query_chars(text: str) -> set:
    return _meaningful_chars(_strip_recall_phrases(text))


def _informative_token(tok: str) -> bool:
    """整词都由实词字组成（如「娜洛」「小游戏」「捞星歌」）才拿来当强匹配。"""
    if not tok:
        return False
    if tok.isascii():
        return len(tok) >= 2
    if any("\u4e00" <= ch <= "\u9fff" for ch in tok):
        return all(ch not in lwm._STOP_CHARS for ch in tok)
    return True


def _old_intent(text: str) -> bool:
    q = str(text or "")
    return any(w in q for w in _OLD_MARKERS)


# ---------------------------------------------------------------- L2→L1 长期提炼
def _load_longterm_state() -> dict:
    try:
        data = json.loads(LONGTERM_FILE.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        data = {}
    if not isinstance(data, dict):
        data = {}
    if not isinstance(data.get("sessions"), dict):
        data["sessions"] = {}
    return data


def _session_token_df(sessions: list[list[dict]]) -> Counter:
    df = Counter()
    for sess in sessions:
        text = " ".join(str(r.get("summary") or r.get("detail") or "") for r in sess)
        for tok in set(lwm.tokens(text)):
            df[tok] += 1
    return df


def _session_topics(sess: list[dict], people: set, df: Counter,
                    n_sessions: int) -> list[str]:
    cnt = Counter()
    quoted = []
    for rec in sess:
        content = _chat_content(rec)
        for tok in set(lwm.tokens(content)):
            cnt[tok] += 1
        for m in re.finditer(r"《([^》]{2,12})》|“([^”]{2,12})”", content):
            t = str(m.group(1) or m.group(2) or "").strip()
            if t and t not in quoted:
                quoted.append(t)
    scored = []
    if len(sess) >= 12:
        for tok, c in cnt.items():
            if len(tok) < 2 or c < 2 or tok in _TOPIC_STOP:
                continue
            if not _informative_token(tok) or _is_recall_stop_token(tok):
                continue
            if any(ch.isdigit() for ch in tok):
                continue
            if (tok in people or tok in ("泡泡", "老大", "娜洛", "鲸鱼", "鲸鱼娘")
                    or any(p in tok or tok in p for p in people)):
                continue
            d = int(df.get(tok, 1))
            if d > max(3, int(n_sessions * 0.35)):
                continue
            # 2 字词比 3 字碎片更像话题（「守灯」比「里自己」可靠）
            len_w = 1.0 if len(tok) == 2 else (0.75 if len(tok) == 3 else 0.6)
            score = c * (1.0 + 1.0 / max(1, d)) * len_w
            scored.append((score, tok))
    scored.sort(reverse=True)
    picked = [t for t in quoted if t not in _TOPIC_STOP][:2]
    for _score, tok in scored:
        if any(tok in p or p in tok for p in picked):
            continue
        picked.append(tok)
        if len(picked) >= 7:
            break
    return picked[:7]


def _chat_content(rec: dict) -> str:
    """聊天记录正文：去掉「某某对她说：」这层壳，只留说过的话。"""
    s = str(rec.get("summary") or rec.get("detail") or "")
    parts = re.findall(r"「([^」]*)」", s)
    return " ".join(parts) if parts else s


def _session_digest_text(sess: list[dict], title: str, topics: list[str]) -> str:
    started = time.strftime("%Y-%m-%d %H:%M", time.localtime(float(sess[0].get("ts") or 0)))
    ended = time.strftime("%H:%M", time.localtime(float(sess[-1].get("ts") or 0)))
    head = "%s~%s %s（%d句" % (started, ended, title, len(sess))
    if topics:
        head += "，话题：%s" % "、".join(topics[:3])
    head += "）："
    parts = [head]
    for rec in _pick_session_lines(sess, head=1, mid=2, tail=2):
        parts.append(_clip(rec.get("summary") or rec.get("detail") or "", 55))
    text = parts[0] + "；".join(parts[1:])
    return text[:200]


def consolidate_longterm(now: float | None = None, *, min_gap_minutes: float = 30.0) -> dict:
    """把已经聊完的旧聊天场次提炼成一条长期记忆（L1 识海节点）。

    只提炼闭场（最后一句至少隔了 30 分钟）且幂等；完整记录仍在 L2 经历流，
    聊天时用通用旧事检索把对应的原始节选捞出来。这样 12 小时/4 小时窗口
    之外的旧聊天不只是靠某个人名特判，而会变成正常的长期记忆被召回。
    """
    now = time.time() if now is None else float(now)
    events = _read_events(tail_lines=20000)
    chats = [r for r in events if r.get("kind") == "chat"]
    sessions = _group_chat_sessions(chats)
    closed = [s for s in sessions
              if now - float(s[-1].get("ts") or 0) >= max(0.0, float(min_gap_minutes)) * 60]
    df = _session_token_df(sessions)
    added = updated = 0
    with _CORE_LOCK, _cross_process_lock(CORE_LOCK_FILE):
        g = lwm.load(CORE_DIR)
        state = _load_longterm_state()
        index = {str(n.get("id")): n for n in g.get("nodes") or []}
        for sess in closed:
            ch = str(sess[0].get("channel") or "")
            first_id = str(sess[0].get("id") or "")
            key = "%s|%s" % (ch, first_id)
            people = _session_people(sess)
            title = _session_title(sess)
            topics = _session_topics(sess, set(people), df, len(sessions))
            text = _session_digest_text(sess, title, topics)
            # 不放「长期记忆」「聊天」这种所有摘要共用的标签：
            # 小鲸鱼识海会把同标签节点连边，共用一个泛标签会让所有旧聊天被一起带出来。
            tags = []
            if ch in _OWNER_CHANNELS:
                tags.append("老大私聊")
            tags += people[:2] + topics[:7]
            tags = tags[:8]
            raw = "；".join(
                _clip(r.get("summary") or r.get("detail") or "", 40)
                for r in _pick_session_lines(sess, head=1, mid=1, tail=1))[:150]
            excerpt = "\n".join(
                "- " + _clip(r.get("summary") or r.get("detail") or "", 120)
                for r in _pick_session_lines(sess, head=2, mid=10, tail=12))
            ent = state["sessions"].get(key) or {}
            node = index.get(str(ent.get("node_id") or ""))
            if node is None:
                node = lwm.add_node(
                    g, text, level="important", tags=tags, source="self", raw=raw,
                    state_dir_hint=str(CORE_DIR))
                index[str(node.get("id"))] = node
                added += 1
            else:
                sig_old = (node.get("text"), tuple(node.get("tags") or []), node.get("event_count"))
                sig_new = (text, tuple(tags), len(sess))
                if sig_old != sig_new:
                    node["text"] = text[:200]
                    node["tags"] = list(tags)
                    node["raw"] = raw[:150]
                    updated += 1
            node.update({
                "memory_type": "chat_digest", "session_key": key, "channel": ch,
                "participants": list(people), "event_count": len(sess),
                "start_ts": float(sess[0].get("ts") or 0),
                "end_ts": float(sess[-1].get("ts") or 0),
                "excerpt": excerpt[:2000], "consolidated_at": now,
            })
            state["sessions"][key] = {
                "node_id": node.get("id"), "channel": ch, "first_id": first_id,
                "last_id": str(sess[-1].get("id") or ""), "n": len(sess),
                "updated": now, "start_ts": float(sess[0].get("ts") or 0),
                "end_ts": float(sess[-1].get("ts") or 0),
            }
        if added or updated:
            lwm.rebuild_edges(g)
            lwm.save(CORE_DIR, g)
        state["last_run"] = now
        _atomic_json(LONGTERM_FILE, state)
    return {"sessions": len(closed), "added": added, "updated": updated,
            "skipped": len(sessions) - len(closed)}


def maybe_consolidate_longterm(now: float | None = None, *,
                               min_interval: float = 300.0) -> dict:
    """聊天取记忆前顺手做一次；节流，失败不影响聊天。"""
    now = time.time() if now is None else float(now)
    try:
        st = _load_longterm_state()
        if now - float(st.get("last_run") or 0) < float(min_interval):
            return {"throttled": True}
    except Exception:  # noqa: BLE001
        pass
    try:
        return consolidate_longterm(now=now)
    except Exception as exc:  # noqa: BLE001
        return {"error": str(exc)[:120]}


# ---------------------------------------------------------------- 通用旧事检索（L2 原始经历）
def _event_search_text(rec: dict) -> str:
    bits = [
        rec.get("summary"), rec.get("detail"), rec.get("kind"), rec.get("channel"),
        KIND_LABEL.get(str(rec.get("kind") or ""), ""),
        CHANNEL_LABEL.get(str(rec.get("channel") or ""), ""),
        " ".join(str(t) for t in (rec.get("tags") or [])),
    ]
    refs = rec.get("refs") or {}
    if isinstance(refs, dict):
        for k in ("speaker", "user", "assistant", "title", "app", "game"):
            if refs.get(k):
                bits.append(str(refs[k]))
    return " ".join(str(x) for x in bits if x)


def _build_search_units(events: list[dict], channel: str, now: float, *,
                        recent_minutes: float = 240.0,
                        chat_recent_minutes: float = 720.0) -> list[dict]:
    units = []
    chats = [r for r in events if r.get("kind") == "chat" and _visible_event(r, channel)]
    for sess in _group_chat_sessions(chats):
        end_ts = float(sess[-1].get("ts") or 0)
        if now - end_ts <= chat_recent_minutes * 60:
            continue
        title = _session_title(sess)
        text = title + "\n" + "\n".join(
            str(r.get("summary") or r.get("detail") or "") for r in sess)
        units.append({
            "type": "chat", "key": "chat|%s|%s" % (str(sess[0].get("channel") or ""),
                                                   str(sess[0].get("id") or "")),
            "records": sess, "ts": end_ts, "text": text,
            "channel": str(sess[0].get("channel") or ""), "title": title,
        })
    skip_kinds = {"chat", "naluo", "feature"}
    for rec in events:
        if str(rec.get("kind") or "") in skip_kinds:
            continue
        if not _visible_event(rec, channel):
            continue
        ts = float(rec.get("ts") or 0)
        if now - ts <= recent_minutes * 60:
            continue
        units.append({
            "type": "event", "key": "ev|%s" % str(rec.get("id") or ""),
            "ts": ts, "text": _event_search_text(rec), "record": rec,
            "channel": str(rec.get("channel") or ""),
        })
    return units


def _event_dedupe_key(rec: dict) -> tuple:
    """同一个游戏反复开/关、同一句感慨重复记，只留最相关的一条。"""
    kind = str(rec.get("kind") or "")
    summary = str(rec.get("summary") or rec.get("detail") or "")
    ts = float(rec.get("ts") or 0)
    day = time.strftime("%Y-%m-%d", time.localtime(ts)) if ts else ""
    if kind in ("game_start", "game_end"):
        m = re.search(r"《([^》]+)》", summary)
        return (day, "game", m.group(1) if m else summary[:60])
    if kind == "game_ach":
        return (day, "ach", summary[:100])
    return (kind, summary[:100])


def _dedupe_event_units(units: list[dict]) -> list[dict]:
    seen = set()
    out = []
    for unit in units:
        key = _event_dedupe_key(unit.get("record") or {})
        if key in seen:
            continue
        seen.add(key)
        out.append(unit)
    return out


def _score_search_units(query: str, units: list[dict]) -> list[tuple]:
    qtoks = [t for t in _query_tokens(query) if _informative_token(t)]
    qchars = _query_chars(query)
    prepared = []
    tok_df = Counter()
    char_df = Counter()
    for unit in units:
        toks = set(lwm.tokens(unit.get("text") or ""))
        chars = _meaningful_chars(unit.get("text") or "")
        prepared.append((unit, toks, chars))
        for t in qtoks:
            if t in toks:
                tok_df[t] += 1
        for c in qchars:
            if c in chars:
                char_df[c] += 1
    n = max(1, len(units))

    def _w(d: int) -> float:
        if d <= 2:
            return 3.0
        if d <= 5:
            return 2.0
        if d <= max(6, n * 0.2):
            return 1.2
        return 0.5

    tok_w = {t: _w(tok_df.get(t, 0)) for t in qtoks}
    char_w = {c: _w(char_df.get(c, 0)) for c in qchars}
    tw_total = sum(tok_w.values()) or 1.0
    cw_total = sum(char_w.values()) or 1.0
    scored = []
    for unit, toks, chars in prepared:
        mt = [t for t in qtoks if t in toks]
        mc = [c for c in qchars if c in chars]
        if not mt and not mc:
            continue
        tcov = sum(tok_w[t] for t in mt) / tw_total if qtoks else 0.0
        ccov = sum(char_w[c] for c in mc) / cw_total if qchars else 0.0
        combined = tcov + 0.65 * ccov
        distinctive = (any(tok_df.get(t, 0) <= 2 for t in mt)
                       or any(char_df.get(c, 0) <= 2 for c in mc))
        scored.append((combined, distinctive, unit, mt, mc))
    scored.sort(key=lambda x: (x[0], float(x[2].get("ts") or 0)), reverse=True)
    return scored


def _format_chat_session_block(sess: list[dict], *, max_chars: int = 1300,
                               max_lines: int = 24) -> str:
    started = time.strftime("%Y-%m-%d %H:%M", time.localtime(float(sess[0].get("ts") or 0)))
    ended = time.strftime("%H:%M", time.localtime(float(sess[-1].get("ts") or 0)))
    if max_lines <= 8:
        picked = _pick_session_lines(sess, head=1, mid=2, tail=2)
    else:
        picked = _pick_session_lines(sess, head=2, mid=8, tail=12)
    lines = ["- " + _clip(r.get("summary") or r.get("detail") or "", 100)
             for r in picked[:max_lines]]
    text = ("【旧事检索：%s（%s ~ %s，共 %d 句，节选；这是真实记录，聊到以前的事就照这些说）】\n%s"
            % (_session_title(sess), started, ended, len(sess), "\n".join(lines)))
    return text if len(text) <= max_chars else text[: max_chars - 1].rstrip() + "…"


def _format_chat_index_block(sessions: list[list[dict]], *, max_chars: int = 450) -> str:
    rows = sorted(sessions, key=lambda s: float(s[-1].get("ts") or 0), reverse=True)
    df = _session_token_df(rows)
    lines = []
    for sess in rows[:6]:
        started = time.strftime("%Y-%m-%d %H:%M", time.localtime(float(sess[0].get("ts") or 0)))
        topics = _session_topics(sess, set(_session_people(sess)), df, len(rows))
        line = "- %s「%s」共 %d 句" % (started, _session_title(sess), len(sess))
        if topics:
            line += "；话题：%s" % "、".join(topics[:3])
        lines.append(line)
    text = "【旧聊天索引（全部是真实聊过的，按时间从新到旧）】\n" + "\n".join(lines)
    return text if len(text) <= max_chars else text[: max_chars - 1].rstrip() + "…"


def _format_event_block(units: list[dict], *, max_chars: int = 550) -> str:
    lines = []
    for unit in units:
        rec = unit.get("record") or {}
        at = time.strftime("%Y-%m-%d %H:%M", time.localtime(float(rec.get("ts") or 0)))
        kind = KIND_LABEL.get(str(rec.get("kind") or ""), str(rec.get("kind") or ""))
        summary = _clip(rec.get("summary") or rec.get("detail") or "", 150)
        lines.append("- %s [%s] %s" % (at, kind, summary))
    text = "【旧事检索：相关经历（这是真实发生过的事）】\n" + "\n".join(lines)
    return text if len(text) <= max_chars else text[: max_chars - 1].rstrip() + "…"


def _old_memory_block(user_text: str, *, channel: str, now: float,
                      max_chars: int = 1500) -> str:
    """不管问的是谁/什么，都按当前这句话去旧经历里找相关的一点原文。

    只找超出【最近经历】【最近聊过】窗口的旧事；靠词面+字面相关度，不靠人名或
    “聊过”这类固定说法。命中很弱就什么都不加，不拿无关旧事污染上下文。
    """
    q = str(user_text or "").strip()
    if not q:
        return ""
    events = _read_events(tail_lines=20000)
    units = _build_search_units(events, channel, now)
    if not units:
        return ""
    scored = _score_search_units(q, units)
    old_intent = _old_intent(q)
    picked = [x for x in scored if x[0] >= 0.48 and (old_intent or x[1])]
    top_score = float(picked[0][0]) if picked else 0.0
    chat_units = [x[2] for x in picked
                  if x[2].get("type") == "chat" and float(x[0]) >= max(0.48, top_score * 0.8)]
    event_units = _dedupe_event_units(
        [x[2] for x in picked if x[2].get("type") == "event"])[:3]
    extra_blocks = []
    if not picked and old_intent:
        # 只在“怎么也想不起来”的纯回忆问法下兜底：没点名时给最近一场旧聊天/旧经历
        if any(w in q for w in _CHAT_RECALL_WORDS):
            chats = [u for u in units if u.get("type") == "chat"]
            all_chats = [r for r in events if r.get("kind") == "chat"]
            known_names = _chat_partner_names(all_chats)
            has_name = any(n in q for n in known_names if n not in ("老大",))
            prefer_owner = (("我" in q and not has_name)
                            or any(w in q for w in ("咱俩", "我们", "和我", "跟我")))
            if prefer_owner:
                own = [u for u in chats if u.get("channel") in _OWNER_CHANNELS]
                chats = own or chats
            if chats:
                chat_units = sorted(chats, key=lambda u: float(u.get("ts") or 0), reverse=True)[:1]
                if not has_name and any(w in q for w in ("和谁聊", "跟谁聊", "和谁说过",
                                                        "跟谁说过", "都和谁", "跟谁")):
                    extra_blocks.append(_format_chat_index_block(
                        [u.get("records") or [] for u in chats]))
        elif any(w in q for w in _EVENT_RECALL_WORDS):
            evs = [u for u in units if u.get("type") == "event"]
            evs.sort(key=lambda u: (float((u.get("record") or {}).get("importance") or 0),
                                    float(u.get("ts") or 0)), reverse=True)
            event_units = _dedupe_event_units(evs)[:4]
    blocks = []
    blocks.extend(extra_blocks)
    if chat_units:
        if extra_blocks:
            blocks.append(_format_chat_session_block(
                chat_units[0].get("records") or [], max_chars=700, max_lines=8))
        else:
            blocks.append(_format_chat_session_block(chat_units[0].get("records") or []))
    if event_units:
        blocks.append(_format_event_block(event_units))
    if not blocks:
        return ""
    text = "\n\n".join(blocks)
    return text if len(text) <= max_chars else text[: max_chars - 1].rstrip() + "…"


def build_chat_context(user_text: str, *, channel: str = "chat", extra_now: str = "",
                       include_recent_chat: bool = True, same_channel_chat: bool = False,
                       recent_minutes: float = 240, max_events: int = 8, core_top: int = 5,
                       max_chars: int = 2000) -> str:
    """拼聊天时的记忆小块：此刻 + 最近经历 + 其他入口最近聊过 + 相关旧事。

    user_text 只用来召回旧事，不拿整段系统提示做查询（沿用上游建议）。
    """
    now = time.time()
    # 先把已经聊完的旧场次提炼进 L1（节流；只在第一次/隔几分钟时做）
    try:
        maybe_consolidate_longterm(now=now)
    except Exception:  # noqa: BLE001
        pass
    blocks = []
    now_lines = [extra_now or "你正在和老大对话。"]
    desc = describe_pet_state()
    if desc:
        now_lines.append("桌宠这边：%s" % _clip(desc, 180))
    game = get_live("game", max_age=120)
    if game.get("active"):
        name = str(game.get("name") or game.get("kind") or "小游戏")
        line = "小游戏：正在玩《%s》" % _clip(name, 36)
        if game.get("detail"):
            line += "（%s）" % _clip(game.get("detail"), 70)
        now_lines.append(line)
    social = get_live("social", max_age=180)
    if social.get("active"):
        now_lines.append("正在做的事：%s" % _clip(social.get("name") or "和娜洛聊天", 50))
    blocks.append("【此刻】\n" + "\n".join("- " + x for x in now_lines[:4]))

    # 通用旧事检索：不依赖某个人名/固定问法，按当前这句话找相关旧经历
    try:
        past = _old_memory_block(user_text, channel=channel, now=now)
        if past:
            blocks.append(past)
    except Exception:  # noqa: BLE001
        pass

    evs = recent_events(limit=40, minutes=recent_minutes, exclude_kinds=("chat",), min_importance=0.3, now=now)
    recent_txt = format_recent(evs, now=now, max_items=max_events, max_chars=850)
    if recent_txt:
        blocks.append("【最近经历】\n" + recent_txt)

    if include_recent_chat:
        chats = recent_chats(limit=6, minutes=720, channel=channel,
                             include_same_channel=same_channel_chat, now=now)
        chat_lines = []
        for rec in chats[-3:]:
            label = CHANNEL_LABEL.get(str(rec.get("channel") or ""), str(rec.get("channel") or "聊天"))
            chat_lines.append("- %s（%s）：%s" % (
                _rel_time(float(rec.get("ts") or 0), now), label, _clip(rec.get("summary") or "", 190)))
        if chat_lines:
            blocks.append("【最近聊过】\n" + "\n".join(chat_lines))

    core = core_block(_strip_recall_phrases(user_text) or user_text,
                      top=core_top, max_chars=400,
                      exclude_private=(channel not in _OWNER_CHANNELS))
    if core:
        blocks.append(core)
    blocks.append("【记忆使用规则】以上是真实的此刻/经历记录；聊到现在和最近时照实接，没记录的别编。"
                  "旧事只作参考，别把旧印象盖过眼前事实。")
    text = "\n\n".join(blocks)
    return text if len(text) <= max_chars else text[: max_chars - 1].rstrip() + "…"


def snapshot() -> dict:
    return {
        "now": time.strftime("%Y-%m-%d %H:%M:%S"),
        "pet": pet_live_state(max_age=0),
        "pet_description": describe_pet_state(pet_live_state(max_age=0)),
        "game": get_live("game"),
        "social": get_live("social"),
        "core": core_stats(),
        "recent": recent_events(limit=12, minutes=24 * 60),
    }


def _main(argv=None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    ap = argparse.ArgumentParser(description="泡泡统一记忆（此刻/经历 + little-whale L1）")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("current", help="看此刻状态")
    p_recent = sub.add_parser("recent", help="看最近经历")
    p_recent.add_argument("--limit", type=int, default=12)
    p_recent.add_argument("--minutes", type=float, default=24 * 60)
    p_recent.add_argument("--kind", default="", help="只看某种 kind")
    p_rem = sub.add_parser("remember", help="写进 L1 识海的事实")
    p_rem.add_argument("text")
    p_rem.add_argument("--level", choices=("core", "important", "normal"), default="important")
    p_rem.add_argument("--tags", default="")
    p_rem.add_argument("--source", choices=("owner", "self", "group", "web"), default="owner")
    p_rec = sub.add_parser("recall", help="从 L1 识海召回")
    p_rec.add_argument("query")
    p_rec.add_argument("--top", type=int, default=5)
    p_con = sub.add_parser("consolidate", help="夜间巩固：合并/淘汰/重建边")
    p_con.add_argument("--abstract", action="store_true")
    sub.add_parser("consolidate-longterm", help="把旧聊天场次提炼进 L1 识海（幂等）")
    p_search = sub.add_parser("search", help="按一句话看会捞出哪些旧经历")
    p_search.add_argument("query")
    p_search.add_argument("--channel", default="chat")
    p_search.add_argument("--max-chars", type=int, default=1500)
    sub.add_parser("stats", help="识海统计")
    args = ap.parse_args(argv)

    if args.cmd == "current":
        snap = snapshot()
        print("此刻：%s" % (snap.get("pet_description") or "（桌宠状态未知）"))
        if snap.get("game", {}).get("active"):
            print("小游戏：%s" % snap["game"].get("name"))
        if snap.get("social", {}).get("active"):
            print("社交：%s" % snap["social"].get("name"))
        return 0
    if args.cmd == "recent":
        rows = recent_events(limit=args.limit, minutes=args.minutes,
                             kinds=(args.kind,) if args.kind else None)
        for r in rows:
            print("%s [%s] %s" % (r.get("at"), r.get("kind"), r.get("summary")))
        return 0
    if args.cmd == "remember":
        node = remember_fact(args.text, level=args.level,
                             tags=[x.strip() for x in args.tags.split(",") if x.strip()],
                             source=args.source)
        print(json.dumps(node, ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "recall":
        items = recall_core(args.query, top=args.top)
        print(json.dumps(items, ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "consolidate":
        print(json.dumps(consolidate_core(args.abstract), ensure_ascii=False, indent=2, default=str))
        return 0
    if args.cmd == "consolidate-longterm":
        print(json.dumps(consolidate_longterm(), ensure_ascii=False, indent=2, default=str))
        return 0
    if args.cmd == "search":
        print(_old_memory_block(args.query, channel=args.channel, now=time.time(),
                                max_chars=args.max_chars) or "（没有命中）")
        return 0
    if args.cmd == "stats":
        print(json.dumps(core_stats(), ensure_ascii=False, indent=2))
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(_main())
