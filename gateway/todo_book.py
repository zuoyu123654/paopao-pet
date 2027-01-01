# -*- coding: utf-8 -*-
"""泡泡自己的待办清单（2026-12-28）。

- 机器状态：<room_state>/todos.json（待办 id / 来源 / 做了几次 / 结果）。
- 她房间里看到的是 <room>/待办清单.md，每次变动自动重写。
- 日常：聊天里说「记个待办：…」「你的待办」「把待办 #3 做完了」；
  房间时间/自己玩里也能通过 room_todo_* / todo_add 记；她自己玩时优先挑待办当目标。
- 只做她的个人待办；老大自己的定时提醒仍归 reminders.py。

这个模块只读写自己的两个文件，不碰键盘鼠标，也不打开程序。
"""
from __future__ import annotations

import json
import os
import re
import sys
import threading
import time

try:
    import roomfs
except Exception:  # noqa: BLE001
    roomfs = None

try:
    _MEMORY_DIR = os.environ.get("PAOPAO_MEMORY_DIR") or os.path.abspath(
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "memory"))
    if _MEMORY_DIR not in sys.path:
        sys.path.insert(0, _MEMORY_DIR)
    import hub as LIFE_MEMORY
except Exception:  # noqa: BLE001
    LIFE_MEMORY = None

_LOCK = threading.RLock()
DONE_KEEP = 80
MAX_TITLE = 160
MD_NAME = "待办清单.md"
_ARCHIVE_NOTE = "> 这份清单由待办系统自动生成：用「记个待办：…」「把待办 #3 做完了」或她自己玩时改；手改这个文件不会同步。\n"


def _room_home() -> str:
    if roomfs is not None:
        try:
            return roomfs.room_dir()
        except Exception:  # noqa: BLE001
            pass
    return os.path.abspath(os.path.join(os.path.dirname(__file__), "她的房间"))


def _state_dir() -> str:
    if roomfs is not None:
        try:
            return roomfs.state_dir()
        except Exception:  # noqa: BLE001
            pass
    return os.path.abspath(os.path.join(os.path.dirname(__file__), "room_state"))


def _now() -> float:
    return time.time()


def _clean(text) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip().strip("\"'“”‘’")


def _day(ts) -> str:
    try:
        return time.strftime("%m-%d %H:%M", time.localtime(float(ts)))
    except Exception:  # noqa: BLE001
        return "?"


def _norm(text) -> str:
    return re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", str(text or "").lower())


class TodoBook:
    def __init__(self, home: str | None = None, state_dir: str | None = None):
        self.home = os.path.abspath(home or _room_home())
        self.state_dir = os.path.abspath(state_dir or _state_dir())
        self.path = os.path.join(self.state_dir, "todos.json")
        self.markdown_path = os.path.join(self.home, MD_NAME)
        with _LOCK:
            data = self._load()
            if not os.path.exists(self.path):
                self._save(data)
            elif not os.path.exists(self.markdown_path):
                self._write_markdown(data)

    # ---------- 存储 ----------
    def _load(self) -> dict:
        try:
            with open(self.path, "r", encoding="utf-8-sig") as f:
                raw = json.load(f)
        except Exception:  # noqa: BLE001
            raw = {}
        if not isinstance(raw, dict):
            raw = {}
        items = []
        for x in (raw.get("items") or []):
            if not isinstance(x, dict):
                continue
            try:
                iid = int(x.get("id") or 0)
            except (TypeError, ValueError):
                iid = 0
            title = _clean(x.get("title") or "")
            if iid <= 0 or not title:
                continue
            st = str(x.get("status") or "open")
            if st not in ("open", "doing", "done"):
                st = "open"
            items.append({
                "id": iid, "title": title[:MAX_TITLE], "detail": _clean(x.get("detail"))[:1000],
                "source": _clean(x.get("source"))[:40] or "自己", "created": float(x.get("created") or 0),
                "updated": float(x.get("updated") or 0), "status": st,
                "attempts": int(x.get("attempts") or 0), "last_attempt": float(x.get("last_attempt") or 0),
                "last_result": _clean(x.get("last_result"))[:800],
                "started_at": float(x.get("started_at") or 0), "done_at": float(x.get("done_at") or 0),
                "done_note": _clean(x.get("done_note"))[:1000], "done_by": _clean(x.get("done_by"))[:40],
                "due": float(x.get("due") or 0),
            })
        try:
            nxt = int(raw.get("next") or 0)
        except (TypeError, ValueError):
            nxt = 0
        nxt = max(nxt, max((it["id"] for it in items), default=0) + 1, 1)
        return {"version": 1, "next": nxt, "items": items, "updated": float(raw.get("updated") or 0)}

    def _write_markdown(self, data: dict) -> None:
        items = data.get("items") or []
        doing = [it for it in items if it["status"] == "doing"]
        opn = [it for it in items if it["status"] == "open"]
        done = sorted([it for it in items if it["status"] == "done"], key=lambda x: x["done_at"], reverse=True)
        lines = ["# 泡泡的待办", "", _ARCHIVE_NOTE.rstrip("\n"), ""]
        if doing:
            lines.append("## 正在做（%d）" % len(doing))
            for it in sorted(doing, key=lambda x: x["created"]):
                lines.append("- [ ] #%d %s  · %s · 试了 %d 次" % (it["id"], it["title"], it["source"], it["attempts"]))
            lines.append("")
        if opn:
            lines.append("## 还没做（%d）" % len(opn))
            for it in sorted(opn, key=lambda x: x["created"]):
                lines.append("- [ ] #%d %s  · %s" % (it["id"], it["title"], it["source"]))
            lines.append("")
        if not (doing or opn):
            lines.append("现在没有未完成的待办。想到什么，说一句「记个待办：…」我就记下。\n")
        if done:
            lines.append("## 做完了（最近 %d 条）" % len(done[:20]))
            for it in done[:20]:
                note = (" — " + it["done_note"]) if it.get("done_note") else ""
                lines.append("- [x] #%d %s%s  · %s" % (it["id"], it["title"], note, _day(it["done_at"])))
            lines.append("")
        try:
            os.makedirs(self.home, exist_ok=True)
            tmp = self.markdown_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                f.write("\n".join(lines).rstrip() + "\n")
            os.replace(tmp, self.markdown_path)
        except OSError:
            pass

    def _save(self, data: dict) -> None:
        data["updated"] = _now()
        # 只保留最近 DONE_KEEP 条完成记录；未完成的全留。
        done = sorted([it for it in data["items"] if it["status"] == "done"],
                      key=lambda x: x["done_at"], reverse=True)
        keep_done = {it["id"] for it in done[:DONE_KEEP]}
        data["items"] = [it for it in data["items"] if it["status"] != "done" or it["id"] in keep_done]
        try:
            os.makedirs(self.state_dir, exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=1)
            os.replace(tmp, self.path)
        except OSError:
            pass
        self._write_markdown(data)

    # ---------- 基础操作 ----------
    def _find(self, data: dict, key) -> dict | None:
        k = str(key or "").strip().lstrip("#＃")
        if not k:
            return None
        if k.isdigit():
            for it in data["items"]:
                if int(it["id"]) == int(k):
                    return it
            return None
        nk = _norm(k)
        if not nk:
            return None
        cands = [it for it in data["items"] if nk in _norm(it["title"])]
        cands.sort(key=lambda x: (0 if x["status"] != "done" else 1, -x["created"]))
        return cands[0] if cands else None

    def _remember(self, text: str, importance: float = 0.45, refs: dict | None = None) -> None:
        if LIFE_MEMORY is None:
            return
        try:
            LIFE_MEMORY.record_activity(
                "todo", text, detail=text[:600], channel="todo", source="self",
                importance=importance, refs=refs or {})
        except Exception:  # noqa: BLE001
            pass

    def add(self, text: str, source: str = "自己", detail: str = "", due: float = 0.0,
            by: str = "") -> tuple[dict | None, bool]:
        title = _clean(text)[:MAX_TITLE]
        if not title:
            return None, False
        with _LOCK:
            data = self._load()
            ntitle = _norm(title)
            for it in data["items"]:
                if it["status"] != "done" and _norm(it["title"]) == ntitle:
                    return dict(it), False
            iid = int(data["next"])
            data["next"] = iid + 1
            now = _now()
            item = {"id": iid, "title": title, "detail": _clean(detail)[:1000],
                    "source": _clean(source)[:40] or "自己", "created": now, "updated": now,
                    "status": "open", "attempts": 0, "last_attempt": 0.0, "last_result": "",
                    "started_at": 0.0, "done_at": 0.0, "done_note": "", "done_by": "",
                    "due": float(due or 0)}
            data["items"].append(item)
            self._save(data)
            self._remember("记了一条待办 #%d：%s" % (iid, title), 0.42,
                           {"id": iid, "action": "add", "by": by or source})
            return dict(item), True

    def start(self, key, by: str = "selfplay") -> dict | None:
        with _LOCK:
            data = self._load()
            it = self._find(data, key)
            if it is None or it["status"] == "done":
                return None
            changed = False
            if it["status"] != "doing":
                it["status"] = "doing"
                it["started_at"] = _now()
                it["attempts"] = int(it["attempts"]) + 1
                it["last_attempt"] = _now()
                changed = True
            if changed:
                it["updated"] = _now()
                it["last_result"] = "自己玩时领了这条" if by == "selfplay" else "开始做"
                self._save(data)
            return dict(it)

    def finish(self, key, note: str = "", by: str = "selfplay") -> dict | None:
        with _LOCK:
            data = self._load()
            it = self._find(data, key)
            if it is None:
                return None
            if it["status"] != "done":
                it["status"] = "done"
                it["done_at"] = _now()
                it["updated"] = _now()
                it["done_note"] = _clean(note)[:1000]
                it["done_by"] = str(by or "selfplay")[:40]
                self._save(data)
                self._remember("把待办 #%d 做完了：%s%s" % (
                    it["id"], it["title"], ("；" + _clean(note)[:200]) if note else ""), 0.5,
                    {"id": it["id"], "action": "done", "by": by})
            return dict(it)

    def defer(self, key, why: str = "", by: str = "selfplay") -> dict | None:
        with _LOCK:
            data = self._load()
            it = self._find(data, key)
            if it is None:
                return None
            if it["status"] == "done":
                return dict(it)
            it["status"] = "open"
            it["updated"] = _now()
            it["last_result"] = ("先搁着：" + _clean(why)[:600]) if why else "先搁着"
            it["attempts"] = max(1, int(it["attempts"]))
            it["last_attempt"] = _now()
            self._save(data)
            return dict(it)

    def note(self, key, text: str) -> dict | None:
        """给正在做的待办记一句进展（不改状态，不算完成）。"""
        with _LOCK:
            data = self._load()
            it = self._find(data, key)
            if it is None or it["status"] == "done":
                return dict(it) if it is not None else None
            it["status"] = "doing" if it["status"] == "open" else it["status"]
            it["updated"] = _now()
            it["last_result"] = _clean(text)[:800]
            if not it["started_at"]:
                it["started_at"] = _now()
            self._save(data)
            return dict(it)

    def reopen(self, key) -> dict | None:
        with _LOCK:
            data = self._load()
            it = self._find(data, key)
            if it is None:
                return None
            it["status"] = "open"
            it["done_at"] = 0.0
            it["updated"] = _now()
            self._save(data)
            return dict(it)

    def remove(self, key) -> dict | None:
        with _LOCK:
            data = self._load()
            it = self._find(data, key)
            if it is None:
                return None
            data["items"] = [x for x in data["items"] if x["id"] != it["id"]]
            self._save(data)
            self._remember("把待办 #%d 从清单里拿掉了：%s" % (it["id"], it["title"]), 0.4,
                           {"id": it["id"], "action": "remove"})
            return dict(it)

    def list(self, status: str | None = None, limit: int = 100) -> list[dict]:
        with _LOCK:
            data = self._load()
        items = data["items"]
        if status in ("open", "doing", "done"):
            items = [it for it in items if it["status"] == status]
        doing = sorted([it for it in items if it["status"] == "doing"], key=lambda x: x["created"])
        opn = sorted([it for it in items if it["status"] == "open"], key=lambda x: x["created"])
        done = sorted([it for it in items if it["status"] == "done"], key=lambda x: x["done_at"], reverse=True)
        out = doing + opn + done
        return [dict(it) for it in out[:max(1, int(limit))]]

    def pending(self) -> list[dict]:
        return [it for it in self.list(limit=200) if it["status"] != "done"]

    def pick_for_play(self, current: int = 0) -> dict | None:
        """自己玩时挑一条：正在做的那条优先（上次没做完），否则最早记下的未完成那条。"""
        with _LOCK:
            data = self._load()
            now = _now()
            if current:
                cur = self._find(data, current)
                if cur is not None and cur["status"] != "done":
                    return dict(cur)
            open_items = [it for it in data["items"] if it["status"] != "done"]
            if not open_items:
                return None
            # 到期的排前；然后做过没做完的、再按记下的时间
            open_items.sort(key=lambda x: (
                0 if x.get("due") and x["due"] <= now else 1,
                0 if x["status"] == "doing" else 1,
                x["created"]))
            return dict(open_items[0])

    def payload(self, include_done: bool = True) -> dict:
        items = self.list(limit=200)
        if not include_done:
            items = [it for it in items if it["status"] != "done"]
        return {
            "ok": True, "items": items,
            "open": sum(1 for it in items if it["status"] == "open"),
            "doing": sum(1 for it in items if it["status"] == "doing"),
            "done": sum(1 for it in self.list(limit=500) if it["status"] == "done"),
            "markdown": self.markdown_path, "home": self.home, "state": self.path,
        }

    def summary_text(self, include_done: bool = False, limit: int = 8) -> str:
        items = self.list(limit=200)
        doing = [it for it in items if it["status"] == "doing"]
        opn = [it for it in items if it["status"] == "open"]
        done = [it for it in items if it["status"] == "done"]
        if not doing and not opn:
            return "我的待办现在是空的。想到什么，说「记个待办：…」我就会记进房间。"
        lines = ["我的待办（%d 件没做完）：" % (len(doing) + len(opn))]
        for it in (doing + opn)[:limit]:
            extra = "（正在做）" if it["status"] == "doing" else ""
            extra += ("（来源：%s）" % it["source"]) if it.get("source") else ""
            lines.append("- #%d %s%s" % (it["id"], it["title"], extra))
        if len(doing) + len(opn) > limit:
            lines.append("…还有 %d 件，房间里的《%s》能看全。" % (len(doing) + len(opn) - limit, MD_NAME))
        if include_done and done:
            lines.append("最近做完：" + "、".join("#%d %s" % (it["id"], it["title"]) for it in done[:3]))
        return "\n".join(lines)

    # ---------- 聊天口令 ----------
    def handle(self, text: str, prefer_self: bool = False) -> str:
        """接住聊天里的待办口令；不是待办就返回空字符串。"""
        t = str(text or "").strip()
        if not t or ("待办" not in t and "想做的事" not in t and "todo" not in t.lower()):
            return ""
        low = t.lower()
        is_her = prefer_self or bool(re.search(r"(你|她|泡泡|房间|小窝|自己|清单|列表)", t))
        # 完成 / 删除
        if re.search(r"(做完|完成|搞定|办完|划掉|标为完成|删掉|删除|去掉|取消)", t):
            key = self._extract_key(t)
            if key:
                removing = bool(re.search(r"(删掉|删除|去掉|取消)", t))
                if removing:
                    it = self.remove(key)
                    return ("把 #%d 从清单里拿掉了：%s" % (it["id"], it["title"])) if it else "待办里没找到「%s」。" % key
                it = self.finish(key, note="聊天里标的完成", by="chat")
                return ("好，#%d 做完了：%s" % (it["id"], it["title"])) if it else "待办里没找到「%s」。" % key
        # 看清单
        if (re.search(r"(有什么|有啥|哪些|多少|看看|看下|列一下|列出来|清单|列表|呢[？?]*$)", t)
                or t.rstrip("？?。! ").lower() in ("待办", "todo", "想做的事")):
            if is_her:
                return self.summary_text(include_done=True)
        # 记一条
        m = (re.match(r"^(?:泡泡[，,：:\s]*)?(?:请|麻烦|帮我|给我|给|帮|替)?(?:我|你|她|泡泡)?(?:记|加|添|写|放)(?:一下|一个|个|一条|条)?(?:到|进|在)?(?:你|她|自己|房间)?(?:的)?(?:待办|想做的事)(?:清单|列表)?(?:里|里面)?(?:去)?[：:，,\s]+(.+)$", t)
             or re.match(r"^(?:给|帮|替)?(?:你|她|泡泡)(?:的)?(?:待办|想做的事)(?:清单|列表)?(?:里|里面)?[：:，,\s]+(.+)$", t)
             or re.match(r"^(?:待办|想做的事)[：:]\s*(.+)$", t))
        if m:
            content = m.group(1).strip()
            if not content:
                return "要记什么待办呀？说「记个待办：内容」就好～"
            it, created = self.add(content, source="聊天", by="chat")
            if not it:
                return ""
            if created:
                return "记到我的待办里啦，#%d：%s" % (it["id"], it["title"])
            return "这条已经在待办里了，#%d：%s" % (it["id"], it["title"])
        if is_her and re.search(r"(待办|想做的事)", t):
            # 是她在问待办，但没说清要干嘛
            return self.summary_text(include_done=True)
        return ""

    @staticmethod
    def _extract_key(t: str) -> str:
        s = str(t or "")
        m = re.search(r"[#＃]\s*(\d+)", s)
        if m:
            return m.group(1)
        m = re.search(r"第\s*(\d+)\s*(?:条|个|件)", s)
        if m:
            return m.group(1)
        m = re.search(r"(?:待办|想做的事)\s*[：:\s]*(\d+)", s)
        if m:
            return m.group(1)
        # 按标题找：「把待办 整理房间 做完了」/「完成待办：整理房间」
        m = re.search(r"(?:待办|想做的事)\s*(?:[#＃]?\d+\s*)?[：:\s]*(.+?)\s*(?:这条|这个)?\s*(?:做完了|完成了|搞定了|办完了|已办|标为完成|删掉|删除|去掉|取消)", s)
        if m:
            k = m.group(1).strip(" ：:，,。")
            if k and not re.fullmatch(r"\d+", k):
                return k
        m = re.search(r"(?:完成|做完|搞定|删掉|删除|取消)\s*(?:待办|想做的事)\s*[：:\s]*(.+?)[。!！\s]*$", s)
        if m:
            k = m.group(1).strip(" ：:，,。")
            if k:
                return k
        return ""
