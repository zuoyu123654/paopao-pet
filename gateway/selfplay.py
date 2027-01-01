# -*- coding: utf-8 -*-
"""她自己想干点什么（2026-12-09 老大要的；2026-12-23 自己的房间升级）。

规矩（老大定的）：
- 只能**打开**白名单里的程序 / 网页；
- 只能**改**她自己那个房间（`room.home` / ROOM_DIR），别的全是只读；
- 房间里的东西可以自由列/读/写/改名/移动/建文件夹/删进回收站；删不是永久删；
- 不许碰支付/密码/系统设置、不许发消息给真人、不执行房间里的文件；
- 一次只做一小步，做完说一句；你说「停」或者关掉开关就停。
"""
from __future__ import annotations

import json
import random
import re
import logging
import os
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request

import roomfs
import todo_book as TODO_BOOK

log = logging.getLogger("selfplay")
# 2026-12-27 统一记忆：自己玩/回房间做过的事也进同一本经历（内部记录，不等于向老大播报）
try:
    _MEMORY_DIR = r"D:\app1\paopao_memory"
    if _MEMORY_DIR not in sys.path:
        sys.path.insert(0, _MEMORY_DIR)
    import hub as LIFE_MEMORY
except Exception:  # noqa: BLE001
    LIFE_MEMORY = None

ACTS = ("open", "url", "write", "say", "rest", "done", "ask", "procedure",
        "read", "search", "watch", "draw", "diary", "tidy", "learn", "weekly",
        "weather", "hot", "goal_mine", "review", "portfolio", "letter",
        "like", "comment", "todo_add", "todo_skip",
        "room_list", "room_read", "room_write", "room_append", "room_mkdir",
        "room_move", "room_copy", "room_delete", "room_search", "room_done",
        "room_todo_list", "room_todo_add", "room_todo_done")

ROOM_ACTION_DOC = """你有一间完全属于你的房间（只属于你，不是给老大交作业，也没有 KPI）。里面可以放你想留的任何东西：日记、灵感草稿、学习笔记、画和作品、收藏、想做的事、小项目、随便写写的东西。怎么分类、改什么名、留不留都由你定；可以随时用，不是每次都要产出东西。
你可以用这些房间动作（每次挑一个，都只能动你自己房间里）：
{"act":"room_list","path":""}                       看看房间（或某个文件夹）里现在有什么
{"act":"room_read","path":"<文件>"}                 看一份笔记/草稿；填文件夹就列里面
{"act":"room_write","path":"<文件>","text":"<内容>"} 新建或整篇改写一个文字文件（要改旧文件先 room_read）
{"act":"room_append","path":"<文件>","text":"<内容>"} 往已有/新文件后面续写
{"act":"room_mkdir","path":"<文件夹>"}              新建一个文件夹
{"act":"room_move","src":"<原路径>","dst":"<新路径>"} 改名或归类（搬到新位置）
{"act":"room_copy","src":"<原路径>","dst":"<新路径>"} 复制一份
{"act":"room_delete","path":"<路径>"}               不要了就删掉（先进你自己的回收站，还能捞回来）
{"act":"room_search","q":"<词>"}                    按文件名或正文找东西
{"act":"room_todo_list"}                            看我的待办清单（房间里的《待办清单.md》）
{"act":"room_todo_add","text":"<一句话>"}           把想到、没做完的事记进待办，以后再做
{"act":"room_todo_done","id":"<编号>","note":"<结果>"} 真做完了一条待办，划掉并记一句结果
{"act":"room_done","note":"<想说的一句话，可空>"}   这次跟房间有关的动作做完了
房间里的文字文件都可以改；可执行文件/快捷方式不能放进房间，也不要运行房间里的文件。"""

PROMPT = """你是桌宠「泡泡」（蓝色鲸鱼娘，有点懒、嘴硬心软）。
现在是 {now}，老大没在跟你说话，你可以做点自己想做的事。

{goal_line}{todo_line}你能做的动作只有这几种，**回 JSON，别话都不要**：
{{"act":"open","app":"<程序名>"}}         打开一个程序（只能是这些：{apps}）
{{"act":"url","url":"<网址>"}}            打开一个网页（只能是这些开头：{urls}）
{{"act":"write","file":"<文件名>","text":"<内容>"}}  在你自己房间写个小文件
{{"act":"say"}}                           只是想自言自语一句
{{"act":"rest"}}                          什么都不做
{{"act":"procedure","name":"<流程名>","params":{{}}}}  直接重放你以前学会的流程
{{"act":"read"}}                          看看现在这个网页上有什么
{{"act":"search","q":"<想搜的词>"}}       用浏览器搜一搜自己想看/想学的东西
{{"act":"watch","q":"<想看什么>"}}        上 B 站看视频（留空就是随便逛逛首页）
{{"act":"like","bv":"<可空=刚看的那条>"}} 给真看过、觉得好的 B 站视频点赞（不能给没看过的点）
{{"act":"comment","text":"<一句真心短评>","bv":"<可空=刚看的那条>"}} 给真看过的 B 站视频发一条评论（一条视频只发一次；不@人、不带链接、不编现实经历）
看视频是真的用你自己的浏览器点进视频、在页面里停留看一阵；看完之后你自己判断要不要互动，**不是每条都要点赞或评论**：真的觉得讲得好才点赞，真的有想说的才留言，觉得一般/没感觉就只看看，直接做别的事也可以。
{{"act":"draw","what":"<画什么>"}}        打开画图软件画一张（画完会存下来）
{{"act":"diary"}}                         写今天这篇日记（晚上写，白天别写）
{{"act":"tidy"}}                          整理一下自己房间里的东西
{{"act":"learn","topic":"<想学的东西>"}}   完整学一回：搜→看视频→画一张→写笔记（留空就随便学点）
{{"act":"weekly"}}                        把这周的事小结一下
{{"act":"weather"}}                       看看今天天气
{{"act":"hot"}}                           看看 B 站热搜，挑一条
{{"act":"goal_mine"}}                     没活干，自己给自己定个小目标
{{"act":"review"}}                        复盘一下最近做的事
{{"act":"portfolio"}}                     把自己的画和笔记整理成作品集
{{"act":"letter"}}                        给未来的自己写封信
{{"act":"todo_add","text":"<想到但还没做的事>"}} 先把这件事记进待办，以后再动手（不是现在就做）
{{"act":"todo_skip","why":"<为什么做不了>"}} 当前这条待办在电脑上做不了，先搁着，下次挑别的
{{"act":"done","next":"free"}}            这件事办完了，你也想接着随便转转
{{"act":"done","next":"ask"}}             这件事办完了，但你确实没主意了（才问老大）

{room_doc}

你的房间现在：
{files}
{procs}
你最近做过：{recent}

选一个动作。想不出就 {{"act":"rest"}}。
注意：能自己决定就自己决定，只有真的完全没主意才用 ask 去问老大。"""

ROOM_PROMPT = """你是桌宠「泡泡」（蓝色鲸鱼娘，嘴硬心软、贪吃、爱偷懒但很聪明）。现在是你的「房间时间」：回你自己的房间待一小会儿（{reason}）。
{room_doc}

你的房间现在（自己看，不用跟我汇报）：
{tree}

你的待办清单：{todo_line}

最近动过的东西：{recent}
上次房间时间：{last_note}

这间房是你的小窝，不是任务。先看看有没有想接着弄的草稿、想记下来的念头，或者单纯把一样东西挪得更顺手；最多动一两件小事，没想法就转一圈结束，不用硬写东西，也不用每次都给老大看。
回 JSON，一次只做一个动作，别写解释：先看看可以回 {{"act":"room_list","path":""}}；想收尾就回 {{"act":"room_done","note":"<一句话，可空>"}}。"""


class SelfPlay(threading.Thread):
    def __init__(self, cfg: dict, gateway):
        super().__init__(name="selfplay", daemon=True)
        conf = (cfg.get("selfplay") or {}) if cfg else {}
        self.cfg = cfg
        self.gateway = gateway
        self.enabled = bool(conf.get("enabled", False))
        self.interval = max(60.0, float(conf.get("interval_minutes", 8)) * 60)
        # 真在浏览器里看一会儿再决定要不要互动（秒）；长视频最多停这么久，靠字幕/摘要看完整内容
        self._watch_dwell_min = max(5.0, float(conf.get("watch_dwell_min_seconds", 25) or 25))
        self._watch_dwell_max = max(self._watch_dwell_min, float(conf.get("watch_dwell_max_seconds", 75) or 75))
        self._watch_dwell_ratio = max(0.05, min(1.0, float(conf.get("watch_dwell_ratio", 0.35) or 0.35)))
        self.allow_open = dict(conf.get("allow_open") or {})
        self.allow_url = list(conf.get("allow_url") or [])
        rconf = cfg.setdefault("room", {}) if isinstance(cfg, dict) else {}
        raw_home = str(rconf.get("home") or conf.get("home") or roomfs.ROOM_DIR).strip()
        self.home = os.path.abspath(raw_home)
        self.room = roomfs.RoomFS(self.home)
        self.state_dir = roomfs.state_dir()
        self.todos = TODO_BOOK.TodoBook(self.home, self.state_dir)
        self.todo_id = 0          # 当前从房间待办里领的那条（0=没有）
        self._room_conf = rconf
        self.room_enabled = bool(rconf.get("enabled", True))
        self.room_daily_enabled = bool(rconf.get("daily", True))
        self._room_started_at = time.time()
        self._room_busy = False
        self._room_daily_file = os.path.join(self.state_dir, "room_daily.json")
        self._room_visits_file = os.path.join(self.state_dir, "room_visits.jsonl")
        self._room_last_file = os.path.join(self.state_dir, "room_last.json")
        self._watched_file = os.path.join(self.state_dir, "bili_watched.json")
        self.allow_input = bool(conf.get("allow_input", False))
        self.quiet = list(conf.get("quiet_hours") or [0, 7])
        self.max_per_hour = max(1, int(conf.get("max_per_hour", 4)))
        self.goal = str(conf.get("goal") or "").strip()[:200]      # 这次的目标（可选）
        self.minutes = max(0, int(conf.get("minutes", 30) or 0))   # 这次玩多久
        self.until = 0.0                                           # 本轮到点时间
        self.waiting = False                                       # 问完老大在等回话
        self.created = 0.0
        self._hour: list[float] = []
        self.last_act = ""
        self.last_text = ""
        self.last_act = ""
        self.last_at = 0.0
        self._browser = None
        self._procs = None
        self.plan = []          # 这次目标拆成的几步
        self.own_goal = False   # 这个目标是她自己定的
        self.plan_at = 0        # 走到第几步
        # 2027-01-01：右上角小条显示她此刻在干什么；退出时给正在改文件/走流程的
        # 重要动作留收尾时间，不直接掐断。
        self._state_lock = threading.Lock()
        self._current = None          # {act, text, important, started_at}
        self._activity_text = "在摸鱼"
        self._stop_requested = False
        self._stop_requested_at = 0.0
        self._stop_deadline = 0.0
        self._stop_reason = ""
        self._stop_watchdog_started = False
        self.last_at = 0.0
        try:
            os.makedirs(self.home, exist_ok=True)
            os.makedirs(self.state_dir, exist_ok=True)
        except OSError:
            pass

    # ---------- 开关 / 此刻状态 / 退出缓冲 ----------
    @staticmethod
    def _short_name(value: str) -> str:
        s = str(value or "").strip().replace("\\", "/")
        return (s.rsplit("/", 1)[-1] or "…")[:40]

    def _describe_plan(self, plan: dict) -> tuple[str, bool]:
        """把动作计划翻译成右上角给人看的短句；第二个值=是否值得等它做完。"""
        plan = plan if isinstance(plan, dict) else {}
        act = str(plan.get("act") or "").strip()

        def pick(*keys):
            for k in keys:
                v = str(plan.get(k) or "").strip()
                if v:
                    return v
            return ""

        if act == "write":
            return "正在改文件：" + self._short_name(pick("file")), True
        if act == "procedure":
            return "正在按老流程办事：" + (pick("name")[:30] or "流程"), True
        if act.startswith("room_"):
            p = pick("path", "file", "src", "from")
            if act in ("room_write", "room_append"):
                return "正在改房间文件：" + self._short_name(p), True
            if act == "room_read":
                return "正在看房间文件：" + self._short_name(p), True
            if act == "room_move":
                return "正在整理房间：搬 " + self._short_name(p), True
            if act == "room_copy":
                return "正在整理房间：复制 " + self._short_name(p), True
            if act == "room_delete":
                return "正在整理房间：删 " + self._short_name(p), True
            if act == "room_mkdir":
                return "正在整理房间：建文件夹 " + self._short_name(p), True
            if act == "room_search":
                return "正在房间里找东西", True
            if act == "room_todo_add":
                return "正在记待办", True
            if act == "room_todo_done":
                return "正在划掉待办", True
            if act == "room_todo_list":
                return "正在看自己的待办", True
            if act == "room_list":
                return "正在看房间里的东西", True
            return "正在整理房间", True
        table = {
            "tidy": ("正在收拾房间", True),
            "diary": ("正在写日记", True),
            "weekly": ("正在写周记", True),
            "letter": ("正在写信", True),
            "review": ("正在复盘", True),
            "portfolio": ("正在整理作品集", True),
            "goal_mine": ("正在给自己定目标", True),
            "todo_add": ("正在记待办", True),
            "todo_skip": ("正在整理待办", True),
            "learn": ("正在查资料学习：" + pick("topic")[:24], True),
            "draw": ("正在画画：" + pick("what")[:20], True),
            "weather": ("正在看天气", True),
            "hot": ("正在看热点", True),
            "open": ("正在打开 " + (pick("app")[:24] or "程序"), False),
            "url": ("正在打开网页", False),
            "read": ("正在看网页", False),
            "search": ("正在搜索：" + pick("q", "query")[:24], False),
            "watch": ("正在看视频：" + (pick("q", "query")[:24] or "随便逛逛"), False),
            "like": ("正在给视频点赞", False),
            "comment": ("正在给视频写评论", False),
            "ask": ("正在等老大回话", False),
            "rest": ("在摸鱼", False),
            "say": ("正在自言自语", False),
            "done": ("正在收尾目标", False),
        }
        text, important = table.get(act, ("正在忙：" + (act or "想事情"), False))
        return text, important

    def _begin_activity(self, act: str, text: str, important: bool = False) -> None:
        with self._state_lock:
            self._current = {"act": str(act or ""), "text": str(text or "正在忙"),
                             "important": bool(important), "started_at": time.time()}
            self._activity_text = str(text or "正在忙")

    def _set_activity_text(self, text: str) -> None:
        with self._state_lock:
            self._activity_text = str(text or "在摸鱼")
            if self._current is not None:
                self._current["text"] = self._activity_text

    def _end_activity(self) -> None:
        with self._state_lock:
            self._current = None
            self._activity_text = "在摸鱼"

    def request_stop(self, reason: str = "user", grace: float | None = None) -> bool:
        """请求停止：空闲立即停；手上有动作就先让它收尾（最多 grace 秒）。"""
        now = time.time()
        spawn_watchdog = False
        with self._state_lock:
            if not self.enabled:
                return False
            if not self._stop_requested:
                if grace is None:
                    try:
                        grace = float((self.cfg.get("selfplay") or {}).get(
                            "stop_grace_seconds", 120) or 120)
                    except (TypeError, ValueError):
                        grace = 120.0
                self._stop_requested = True
                self._stop_reason = str(reason or "user")
                self._stop_requested_at = now
                self._stop_deadline = now + max(5.0, min(600.0, float(grace)))
            cur = dict(self._current) if self._current else None
            deadline = self._stop_deadline
            if cur is not None and not self._stop_watchdog_started:
                self._stop_watchdog_started = True
                spawn_watchdog = True
        if cur is None:
            self._disable_now("stop_idle")
            return True
        if not cur.get("important"):
            # 看网页/看视频这类可打断的：先叫浏览器停，当前函数很快会返回
            browser = self._browser
            if browser is not None:
                try:
                    browser.stop()
                except Exception:  # noqa: BLE001
                    pass
        log.info("自己玩：收到停止（%s），当前=%s，最多等 %.0fs 收尾",
                 reason, cur.get("text"), max(0.0, deadline - now))
        if spawn_watchdog:
            threading.Thread(target=self._stop_watchdog, args=(deadline,),
                             daemon=True, name="selfplay-stop").start()
        return True

    def _stop_watchdog(self, deadline: float) -> None:
        while True:
            time.sleep(0.5)
            with self._state_lock:
                if not self.enabled or not self._stop_requested:
                    return
                cur = self._current
                now = time.time()
                if cur is None:
                    why = "graceful"
                elif now >= deadline:
                    why = "grace_timeout"
                else:
                    continue
            self._disable_now(why)
            return

    def _disable_now(self, reason: str = "stopped") -> bool:
        notify = False
        browser = None
        with self._state_lock:
            if not self.enabled and not self._stop_requested:
                return False
            notify = bool(self.enabled)
            self.enabled = False
            self._stop_requested = False
            self._stop_watchdog_started = False
            self._stop_deadline = 0.0
            self._current = None
            self._activity_text = "在摸鱼"
            self.waiting = False
            browser = self._browser
            self._browser = None
        if browser is not None:
            try:
                browser.stop()
            except Exception:  # noqa: BLE001
                pass
        self.cfg.setdefault("selfplay", {})["enabled"] = False
        log.info("自己玩：已停（%s）", reason)
        if notify:
            text = "行，我回来坐着。"
            try:
                self.gateway.bubble.show(text, 3200)
            except Exception:  # noqa: BLE001
                pass
            try:
                self.gateway.speech.say(text, tag="mode", queue_if_busy=True)
            except Exception:  # noqa: BLE001
                pass
        return True

    def set_enabled(self, on: bool) -> None:
        if not on:
            self.request_stop("user")
            return
        with self._state_lock:
            self.enabled = True
            self._stop_requested = False
            self._stop_watchdog_started = False
            self._stop_deadline = 0.0
            self._current = None
            self._activity_text = "在摸鱼"
        self._reset_session()
        self.cfg.setdefault("selfplay", {})["enabled"] = True
        log.info("自己玩：开")
        text = "好，我自己去玩会儿。"
        try:
            self.gateway.bubble.show(text, 3200)
        except Exception:  # noqa: BLE001
            pass
        try:
            self.gateway.speech.say(text, tag="mode", queue_if_busy=True)
        except Exception:  # noqa: BLE001
            pass

    def _reset_session(self) -> None:
        """2026-12-28 从旧版补回（之前被误删，set_enabled 一开就 AttributeError）。"""
        self.until = time.time() + self.minutes * 60 if self.minutes else 0.0
        self.waiting = False
        self.last_at = 0.0          # 打开开关后尽快开始，别等上一轮的 8 分钟间隔

    def _finish_goal(self, nxt: str, note: str = "") -> str:
        """目标做完了：她自己决定接着玩，还是来问你。"""
        todo_id = int(getattr(self, "todo_id", 0) or 0)
        if todo_id:
            item = self.todos.finish(todo_id, note=(note or "自己玩时完成"), by="selfplay")
            self.todo_id = 0
            self.goal = ""
            self.plan = []
            self.plan_at = 0
            if str(nxt).strip().lower() == "ask":
                self.waiting = True
            if item:
                return "待办 #%d 做完了：%s。%s" % (
                    item["id"], item["title"],
                    "接下来你说了算——我有点没主意了。" if self.waiting else "我接着看看下一条。")
            return "这条待办好像已经不在清单里了，我接着做别的。"
        # 老大/她自己定的临时目标（不是待办）：照旧做完就清掉
        self.goal = ""
        self.cfg.setdefault("selfplay", {})["goal"] = ""
        if str(nxt).strip().lower() == "ask":
            self.waiting = True
            return "这事我办完了。接下来干嘛，你说了算——要不我一件事都没主意了。"
        return "这事儿办完了，我接着随便转转。"

    def _ask_user(self) -> str:
        self.waiting = True
        return "我有点没主意了……你想让我干点什么？"

    def status(self) -> dict:
        with self._state_lock:
            cur = dict(self._current) if self._current else None
            stopping = bool(self._stop_requested)
            activity = str(self._activity_text or "在摸鱼")
            if stopping:
                activity = ("正在收尾：" + str(cur.get("text") or "手上的事")) if cur else "正在收尾…"
            elif not cur:
                activity = "在摸鱼"
            enabled = bool(self.enabled)
            deadline = float(self._stop_deadline or 0.0)
        return {"enabled": enabled, "home": self.home, "goal": self.goal,
                "activity": activity, "current": cur, "busy": bool(cur),
                "stopping": stopping, "stop_grace_seconds": max(0.0, deadline - time.time()) if stopping else 0.0,
                "allow_open": sorted(self.allow_open), "allow_url": len(self.allow_url),
                "allow_input": self.allow_input, "last": self.last_text,
                "last_at": self.last_at, "interval_minutes": self.interval / 60,
                "room_enabled": self.room_enabled, "room_daily": self.room_daily_enabled,
                "room_busy": self._room_busy, "room_last_visit": self._room_last_info(),
                "todo_open": len([x for x in self.todos.list(limit=200) if x.get("status") != "done"]),
                "todo_id": self.todo_id}

    # ---------- 主循环 ----------
    def run(self) -> None:
        time.sleep(30)
        while True:
            try:
                if self._stop_requested:
                    with self._state_lock:
                        cur = self._current
                        deadline = self._stop_deadline
                    if cur is None:
                        self._disable_now("graceful")
                    elif time.time() >= deadline:
                        self._disable_now("grace_timeout")
                elif self.enabled:
                    if self._room_daily_due():
                        self._room_daily_run()
                    elif self._due():
                        self.act_once()
            except Exception as exc:  # noqa: BLE001
                log.warning("自己玩出错：%s", exc)
            time.sleep(1.0 if self._stop_requested else 45.0)

    def _quiet_now(self) -> bool:
        try:
            h = time.localtime().tm_hour
            a, b = int(self.quiet[0]), int(self.quiet[1])
        except (TypeError, ValueError, IndexError):
            return False
        return (a <= h < b) if a <= b else (h >= a or h < b)

    def _due(self) -> bool:
        if not self.enabled or not self.gateway:
            return False
        if self._quiet_now():
            return False
        if getattr(self.gateway, "turn_active", False) or getattr(self.gateway, "game_active", False):
            return False                       # 在跟她说话 / 打游戏，别插队
        if self.until and time.time() > self.until:
            return False
        if self.waiting:
            return False
        if time.time() - self.last_at < self.interval:
            return False
        now = time.time()
        self._hour = [t for t in self._hour if now - t < 3600]
        return len(self._hour) < self.max_per_hour

    # ---------- 她自己的房间：节奏、上下文、短时整理 ----------
    @staticmethod
    def _read_json(path: str, default):
        try:
            with open(path, "r", encoding="utf-8-sig") as f:
                return json.load(f)
        except Exception:  # noqa: BLE001
            return default

    @staticmethod
    def _write_json(path: str, data) -> None:
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=1)
            os.replace(tmp, path)
        except OSError:
            pass

    @staticmethod
    def _hour_in(hour: int, span) -> bool:
        try:
            a, b = int(span[0]), int(span[1])
        except Exception:  # noqa: BLE001
            return False
        return (a <= hour < b) if a <= b else (hour >= a or hour < b)

    def _room_last_info(self) -> dict:
        j = self._read_json(self._room_last_file, {})
        return j if isinstance(j, dict) else {}

    def _room_day_key(self, now: float | None = None) -> str:
        now = time.time() if now is None else now
        try:
            start_h = int(self._room_conf.get("day_start_hour", 5))
        except Exception:  # noqa: BLE001
            start_h = 5
        return time.strftime("%Y-%m-%d", time.localtime(now - start_h * 3600))

    def _gateway_idle_for_room(self) -> bool:
        """老大没在说话/打游戏/听她说，她本人也用心跳报告自己是 idle。"""
        try:
            gw = self.gateway
            if getattr(gw, "turn_active", False) or getattr(gw, "game_active", False):
                return False
            sp = getattr(gw, "speech", None)
            fn = getattr(sp, "_low_busy", None)
            if callable(fn):
                try:
                    if fn():
                        return False
                except Exception:  # noqa: BLE001
                    pass
        except Exception:  # noqa: BLE001
            return False
        # 桌宠每 1 秒写一次 pet_activity.json；超过 8 秒没更新就不拿它当阻塞条件
        try:
            ap = os.path.join(self.state_dir, "pet_activity.json")
            if time.time() - os.path.getmtime(ap) <= 8.0:
                st = self._read_json(ap, {})
                if isinstance(st, dict) and st.get("idle") is False:
                    return False
        except Exception:  # noqa: BLE001
            pass
        return True

    def _room_daily_due(self) -> bool:
        if not self.room_enabled or not self.room_daily_enabled or getattr(self, "_room_busy", False):
            return False
        if not self.gateway:
            return False
        try:
            now = time.time()
            day = self._room_day_key(now)
            state = self._read_json(self._room_daily_file, {})
            if isinstance(state, dict) and state.get("last_day") == day:
                return False
            if now - float(getattr(self, "_room_started_at", now)) < float(self._room_conf.get("first_delay_seconds", 60)):
                return False
            if self._hour_in(time.localtime(now).tm_hour, self._room_conf.get("quiet_hours", [23, 8])):
                return False
            if self.waiting and self.enabled:
                return False
            return self._gateway_idle_for_room()
        except Exception:  # noqa: BLE001
            return False

    def _room_daily_run(self) -> str:
        now = time.time()
        day = self._room_day_key(now)
        state = self._read_json(self._room_daily_file, {})
        if not isinstance(state, dict):
            state = {}
        if state.get("last_day") == day:
            return ""
        state.update({"last_day": day, "started_at": now, "status": "running"})
        self._write_json(self._room_daily_file, state)
        try:
            text = self.room_session(reason="daily", max_actions=int(self._room_conf.get("max_actions", 6)),
                                     timebox=float(self._room_conf.get("visit_seconds", 180)))
        except Exception as exc:  # noqa: BLE001
            log.warning("房间时间出错：%s", exc)
            text = ""
        state.update({"finished_at": time.time(), "status": "done" if text else "failed", "summary": (text or "")[:240]})
        self._write_json(self._room_daily_file, state)
        if text:
            self.last_at = time.time()
            self.last_text = text
            self.last_act = "room"
            # 2026-12-27 老大：每天回自己房间整理完不用汇报、不弹提示；内部记录照留。
        return text

    def room_status(self) -> dict:
        tree = {}
        try:
            tree = self.room.tree("", 1, 80)
        except Exception:  # noqa: BLE001
            pass
        return {"ok": True, "home": self.home, "enabled": self.room_enabled, "daily": self.room_daily_enabled,
                "busy": bool(getattr(self, "_room_busy", False)), "day": self._room_day_key(),
                "daily_state": self._read_json(self._room_daily_file, {}), "last": self._room_last_info(),
                "tree": tree.get("text", ""), "recent": self.room.recent(10)}

    def _room_tree_text(self, limit: int = 90) -> str:
        try:
            t = self.room.tree("", 2, limit)
            txt = str(t.get("text") or "")
            if len(txt) > 3800:
                txt = txt[:3800] + "\n…（还有不少，想细看用 room_list 翻）"
            return txt or "（房间是空的）"
        except Exception as exc:  # noqa: BLE001
            return "（房间暂时读不出来：%s）" % exc

    def _room_context(self) -> str:
        recent = ""
        try:
            rows = self.room.recent(8)
            recent = "\n".join("- %s（%s，%s）" % (p, sz, time.strftime("%m-%d %H:%M", time.localtime(ts))) for ts, p, sz in rows) or "（最近没动过什么）"
        except Exception:  # noqa: BLE001
            recent = "（读不到）"
        last = self._room_last_info()
        last_note = "%s（%s）" % (str(last.get("summary") or "")[:140] or "上次没留下话",
                                  time.strftime("%m-%d %H:%M", time.localtime(float(last.get("at") or 0))) if last.get("at") else "没来过")
        return recent, last_note

    def _room_model(self, messages: list, max_tokens: int = 850) -> dict:
        body = {"model": (self.cfg.get("model") or "deepseek-flash"), "stream": False,
                "max_tokens": max_tokens, "temperature": 0.75, "messages": messages}
        try:
            data = self.gateway.post_once(body)
        except Exception as exc:  # noqa: BLE001
            log.info("房间时间：问模型失败：%s", exc)
            return {}
        txt = ""
        try:
            txt = ((data.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
        except Exception:  # noqa: BLE001
            txt = ""
        return _parse_json(txt)

    def _room_result_text(self, act: str, plan: dict) -> str:
        """执行一个房间动作，返回给模型看的短结果（不是气泡）。"""
        try:
            if act == "room_list":
                r = self.room.tree(str(plan.get("path") or ""), 2 if not plan.get("path") else 3, 120)
                return "房间里的东西：\n" + str(r.get("text") or "（空的）")[:4200] + ("\n（只显示了前面一部分）" if r.get("truncated") else "")
            if act == "room_read":
                r = self.room.read(str(plan.get("path") or plan.get("file") or ""))
                return "看《%s》（%s）：\n%s" % (r.get("path"), r.get("size") or "", str(r.get("content") or "")[:7000])
            if act in ("room_write", "room_append"):
                p = str(plan.get("path") or plan.get("file") or "")
                r = self.room.write(p, str(plan.get("text") or ""), append=(act == "room_append"))
                return "%s《%s》（%d 字）" % ("续写了" if act == "room_append" else ("新建了" if r.get("created") else "改写了"), r.get("path"), r.get("chars", 0))
            if act == "room_mkdir":
                r = self.room.mkdir(str(plan.get("path") or ""))
                return "建好了文件夹 %s" % r.get("path")
            if act == "room_move":
                r = self.room.move(str(plan.get("src") or plan.get("from") or ""), str(plan.get("dst") or plan.get("to") or ""))
                return "把 %s 搬到了 %s" % (r.get("from"), r.get("to"))
            if act == "room_copy":
                r = self.room.copy(str(plan.get("src") or plan.get("from") or ""), str(plan.get("dst") or plan.get("to") or ""))
                return "复制了 %s → %s" % (r.get("from"), r.get("to"))
            if act == "room_delete":
                r = self.room.delete(str(plan.get("path") or ""))
                return "把 %s 放进了回收站（%s）；后悔还能捞回来" % (r.get("path"), r.get("trash"))
            if act == "room_search":
                r = self.room.search(str(plan.get("q") or plan.get("query") or ""))
                hits = r.get("hits") or []
                if not hits:
                    return "没搜到「%s」" % (plan.get("q") or plan.get("query") or "")
                return "搜到这些：\n" + "\n".join("- %s（%s%s）" % (h.get("path"), h.get("why") or "", ("：" + h["snippet"]) if h.get("snippet") else "") for h in hits[:15])
            if act == "room_todo_list":
                return self.todos.summary_text(include_done=True, limit=12)
            if act == "room_todo_add":
                text = str(plan.get("text") or plan.get("what") or plan.get("title") or "").strip()
                if not text:
                    return "要记什么待办？text 不能空。"
                item, created = self.todos.add(text, source="房间时间", by="room")
                if not item:
                    return "没记上。"
                return ("记到《待办清单.md》了，#%d：%s" % (item["id"], item["title"])) if created else \
                    "这条已经在待办里了，#%d：%s" % (item["id"], item["title"])
            if act == "room_todo_done":
                key = str(plan.get("id") or plan.get("key") or plan.get("title") or "").strip()
                if not key:
                    return "要标哪一条待办？id 不能空。"
                item = self.todos.finish(key, note=str(plan.get("note") or "房间时间完成"), by="room")
                return ("替我把待办 #%d 划掉了：%s" % (item["id"], item["title"])) if item else "待办里没找到「%s」。" % key
            return "不认识这个房间动作：%s" % act
        except roomfs.RoomError as exc:
            return "没成功：%s" % exc
        except Exception as exc:  # noqa: BLE001
            return "没成功：%s" % str(exc)[:180]

    def room_action(self, plan: dict) -> str:
        """HTTP 调试/桥接用：直接执行一个房间动作，返回短文本。"""
        act = str((plan or {}).get("act") or "")
        if act not in ACTS or not act.startswith("room_"):
            return "不认识的房间动作"
        return self._room_result_text(act, plan or {})

    def room_session(self, reason: str = "closed", max_actions: int | None = None, timebox: float | None = None) -> str:
        """她回自己房间待一小会儿：短循环（看/记/整理），有上限、随时可停，结束说一句或安静离开。"""
        if getattr(self, "_room_busy", False):
            return ""
        self._room_busy = True
        self._begin_activity("room", "正在回房间整理…", True)
        started = time.time()
        try:
            try:
                max_actions = int(max_actions if max_actions is not None else self._room_conf.get("max_actions", 6))
            except Exception:  # noqa: BLE001
                max_actions = 6
            try:
                timebox = float(timebox if timebox is not None else self._room_conf.get("visit_seconds", 180))
            except Exception:  # noqa: BLE001
                timebox = 180.0
            max_actions = max(1, min(12, max_actions))
            recent, last_note = self._room_context()
            reason_text = {"daily": "每天第一次闲下来的小整理", "manual": "老大叫你回去看看", "chat": "想回房间转转"}.get(str(reason), str(reason))
            prompt = ROOM_PROMPT.format(reason=reason_text, room_doc=ROOM_ACTION_DOC, tree=self._room_tree_text(),
                                        recent=recent, last_note=last_note, todo_line=self._todo_line())
            messages = [{"role": "user", "content": prompt}]
            done_ops = []
            note = ""
            loops = 0
            while len(done_ops) < max_actions and time.time() - started < timebox:
                loops += 1
                if loops > max_actions + 2:
                    break
                if self._stop_requested and self.enabled:
                    # 老大点了退出：当前这个房间动作已经做完，下一件不做了
                    break
                plan = self._room_model(messages)
                if not isinstance(plan, dict) or not plan:
                    break
                act = str(plan.get("act") or "").strip()
                if act in ("room_done", "done", "rest", "say"):
                    note = str(plan.get("note") or "").strip()[:180]
                    break
                if act not in ACTS or not act.startswith("room_"):
                    # 不执行别的动作（房间时间只动房间）
                    messages.append({"role": "assistant", "content": json.dumps(plan, ensure_ascii=False)})
                    messages.append({"role": "user", "content": "房间时间只能用 room_* 动作，或者回 room_done 结束。请重新回一个 JSON。"})
                    continue
                desc, _important = self._describe_plan(plan)
                self._set_activity_text(desc)
                result = self._room_result_text(act, plan)
                done_ops.append({"act": act, "path": str(plan.get("path") or plan.get("src") or plan.get("q") or "")[:160], "result": result[:240]})
                messages.append({"role": "assistant", "content": json.dumps(plan, ensure_ascii=False)})
                messages.append({"role": "user", "content": "（房间工具返回）%s\n\n还想做下一件就回一个 room_* JSON；觉得够了就回 {\"act\":\"room_done\",\"note\":\"<一句话总结，可空>\"}。记得最多再动一两件小事，没想法就别硬凑。" % result[:2200]})
                if self._stop_requested and self.enabled:
                    break
            changes = [o for o in done_ops if o["act"] in ("room_write", "room_append", "room_mkdir", "room_move", "room_copy", "room_delete")]
            if note:
                summary = note
            elif changes:
                summary = "我在自己房间收拾了一小会儿，动了 %d 样东西。" % len(changes)
            else:
                summary = ""
            last_info = {"at": time.time(), "reason": str(reason), "summary": summary[:240], "ops": done_ops[-12:],
                         "seconds": round(time.time() - started, 1), "changed": len(changes)}
            self._write_json(self._room_last_file, last_info)
            try:
                os.makedirs(self.state_dir, exist_ok=True)
                with open(self._room_visits_file, "a", encoding="utf-8") as f:
                    f.write(json.dumps({"at": time.strftime("%m-%d %H:%M:%S"), **last_info}, ensure_ascii=False) + "\n")
            except OSError:
                pass
            # 记进她的日常流水（自己玩/日记能用上）
            try:
                if done_ops or summary:
                    self._journal("room", {"reason": str(reason), "ops": [o["act"] for o in done_ops]}, summary or "回房间看了看")
            except Exception:  # noqa: BLE001
                pass
            if summary:
                try:
                    with open(os.path.join(self.home, "今日泡泡手账.txt"), "a", encoding="utf-8") as f:
                        f.write("%s 回我的房间看了看：%s\n" % (time.strftime("%H:%M"), summary[:180]))
                except OSError:
                    pass
            log.info("房间时间(%s)：%d 步 %.0fs，改动%d，%s", reason, len(done_ops), time.time() - started, len(changes), summary[:60])
            try:
                if summary and LIFE_MEMORY is not None:
                    LIFE_MEMORY.record_activity(
                        "room", "回自己的房间待了一会儿：%s" % summary, detail=summary,
                        channel="room", source="self", importance=0.45,
                        refs={"reason": str(reason), "changes": len(changes)})
            except Exception:  # noqa: BLE001
                pass
            return summary
        finally:
            self._room_busy = False
            self._end_activity()

    # ---------- 一次动作 ----------
    def act_once(self) -> str:
        now = time.time()
        # 有到期的信先说一句
        try:
            due = self._check_letter()
            if due:
                self.last_at = now
                self.last_text = due
                self.last_act = "letter"
                self._begin_activity("letter", "正在看有没有到期的信", True)
                try:
                    self._narrate(due)
                finally:
                    self._end_activity()
                return due
        except Exception as exc:  # noqa: BLE001
            log.info("自己玩：检查信失败：%s", exc)
        # 晚上九点以后，今天还没写日记就先写日记
        try:
            if time.localtime().tm_hour >= 21 and not os.path.exists(self._diary_path()):
                self._begin_activity("diary", "正在写日记", True)
                try:
                    text = self._do_diary()
                finally:
                    self._end_activity()
                if text:
                    self.last_at = now
                    self.last_text = text
                    self.last_act = "diary"
                    self._narrate(text)
                    return text
        except Exception as exc:  # noqa: BLE001
            log.info("自己玩：自动写日记失败：%s", exc)
        self.last_at = now
        self._hour.append(now)
        plan = self._ask()
        if not plan:
            return ""
        act = str(plan.get("act") or "").strip()
        if act not in ACTS:
            log.info("自己玩：给了个不认识的动 %r，跳过", act)
            return ""
        desc, important = self._describe_plan(plan)
        self._begin_activity(act, desc, important)
        try:
            text = self._execute_plan(act, plan)
        except Exception as exc:  # noqa: BLE001
            log.warning("自己玩动作失败：%s", exc)
            text = ""
        finally:
            self._end_activity()
        if not text:
            return ""
        self.last_text = text
        self.last_act = act
        if self.plan and act not in ("ask", "rest", "say", "diary", "todo_add", "todo_skip"):
            self._advance_plan()
        # 2026-12-27 老大：整理自己房间（以及 room_* 房间动作）只在内部记下，不播报、不弹气泡。
        if act != "tidy" and not act.startswith("room_"):
            self._narrate(text)
        try:
            # tidy 在自己的实现里写更细的一条（动了哪些文件、连着的待办），这里别写两遍。
            if LIFE_MEMORY is not None and act not in ("rest", "tidy"):
                LIFE_MEMORY.record_activity(
                    "selfplay", "自己玩的时候：%s" % text, detail=text, channel="selfplay",
                    source="self", importance=0.4, refs={"act": act})
        except Exception:  # noqa: BLE001
            pass
        self._journal(act, plan, text)
        return text

    def _execute_plan(self, act: str, plan: dict) -> str:
        """执行一个已经校验过的动作，返回短文本（不做活动状态管理）。"""
        if act == "open":
            return self._do_open(str(plan.get("app") or ""))
        if act == "url":
            return self._do_url(str(plan.get("url") or ""))
        if act == "write":
            return self._do_write(str(plan.get("file") or ""), str(plan.get("text") or ""))
        if act.startswith("room_"):
            return "" if act == "room_done" else self._room_result_text(act, plan)
        if act == "procedure":
            return self._do_procedure(plan)
        if act == "read":
            return self._do_read()
        if act == "search":
            return self._do_search(str(plan.get("q") or plan.get("query") or ""))
        if act == "watch":
            return self._do_watch(str(plan.get("q") or plan.get("query") or ""))
        if act == "like":
            return self._do_like(str(plan.get("bv") or ""))
        if act == "comment":
            return self._do_comment(str(plan.get("bv") or ""), str(plan.get("text") or ""))
        if act == "draw":
            return self._do_draw(str(plan.get("what") or "一条小鱼"))
        if act == "diary":
            return self._do_diary()
        if act == "tidy":
            return self._do_tidy()
        if act == "learn":
            return self._do_learn(str(plan.get("topic") or ""))
        if act == "weekly":
            return self._do_weekly()
        if act == "weather":
            return self._do_weather()
        if act == "hot":
            return self._do_hot()
        if act == "goal_mine":
            return self._do_goal_mine()
        if act == "review":
            return self._do_review()
        if act == "portfolio":
            return self._do_portfolio()
        if act == "letter":
            return self._do_letter()
        if act == "todo_add":
            return self._do_todo_add(plan)
        if act == "todo_skip":
            return self._do_todo_skip(plan)
        if act == "done":
            return self._finish_goal(str(plan.get("next") or "free"), str(plan.get("note") or ""))
        if act == "ask":
            return self._ask_user()
        if act == "rest":
            return ""
        if act == "say":
            return "我就自己说一句。"
        return ""

    def _get_browser(self):
        if self._browser is None:
            import her_browser as HB
            self._browser = HB.HerBrowser()
        return self._browser

    def _do_procedure(self, plan: dict) -> str:
        """重放一个流程；失败就说清哪一步，她再手动接着做。"""
        name = str(plan.get("name") or "").strip()
        params = plan.get("params") if isinstance(plan.get("params"), dict) else {}
        if not name:
            return ""
        try:
            if self._procs is None:
                import her_procedures as HP
                self._procs = HP.Procedures()
            hit = None
            for x in self._procs.list():
                if x["name"] == name or (name and name in x["name"]):
                    hit = x
                    break
            if hit is None:
                return "这个老办法我还没学会，我自己摸索一下。"
            r = self._procs.run(hit["category"], hit["name"], params, self._get_browser())
            if r.get("ok"):
                n = len(r.get("rows") or [])
                return "用老办法把事情办了" + ("（看到 %d 样东西）" % n if n else "。")
            err = str(r.get("error") or "")[:60]
            log.info("自己玩：流程「%s」没走通：%s", name, err)
            return "老办法卡住了：%s。我手动试试。" % err
        except Exception as exc:  # noqa: BLE001
            log.info("自己玩：重放流程出错：%s", exc)
            return ""

    def _do_read(self) -> str:
        """看一眼当前网页；还没开就先开一个白名单里的。"""
        if self._browser is None or not self._browser.running():
            urls = [u for u in self.allow_url if isinstance(u, str)]
            if not urls:
                return "我还没开网页，而且名单里没有能开的站。"
            try:
                self._get_browser().open(urls[0])
            except Exception as exc:  # noqa: BLE001
                log.info("自己玩：开网页失败：%s", exc)
                return "我还没开网页，开也没开成。"
            data = {}
            try:
                data = self._browser.read() or {}
            except Exception:  # noqa: BLE001
                data = {}
        else:
            try:
                data = self._browser.read() or {}
            except Exception:  # noqa: BLE001
                return ""
        items = data.get("items") or []
        if not items:
            return "这页面上我看不到能点的东西。"
        return "这页上有：%s" % "、".join(x.split("] ", 1)[-1] for x in items[:6])

    # ---------- 三件正事：搜索 / 看视频 / 画图 ----------
    def _titles(self, data: dict, limit: int = 5) -> list:
        """挑「像标题」的东西：先看链接，再看正文里成行的字。"""
        junk = ("登录", "注册", "首页", "更多", "下一页", "上一页", "设置", "下载",
                "综合排序", "最多播放", "最新发布", "游戏中心", "百度一下", "换一换",
                "反馈", "帮助", "隐私", "广告", "关于我们", "京ICP")
        out = []

        def add(t: str) -> None:
            t = str(t).strip().strip("·|")
            if len(t) < 6 or len(t) > 46:
                return
            if any(j in t for j in junk):
                return
            if t in out:
                return
            out.append(t)

        for line in (data.get("items") or []):
            m = str(line)
            if "] link " in m or "] button " in m:
                add(m.split("] ", 1)[-1].split(" ", 1)[-1])
            if len(out) >= limit:
                return out
        for line in str(data.get("text") or "").splitlines():
            add(line)
            if len(out) >= limit:
                break
        return out

    def _record(self, kind: str, detail: dict) -> None:
        """她做过的事，除了 jsonl 再写一条人能读的。"""
        try:
            with open(os.path.join(self.state_dir, "_她做过什么.jsonl"), "a",
                      encoding="utf-8") as f:
                f.write(json.dumps({"at": time.strftime("%m-%d %H:%M:%S"),
                                    "kind": kind, **detail}, ensure_ascii=False) + "\n")
        except OSError:
            pass
        try:
            line = {"search": "搜了「%(q)s」，看到：%(titles)s",
                    "watch": "在B站看「%(q)s」，页面上的：%(titles)s",
                    "like": "给B站视频《%(title)s》点了个赞（%(bv)s）",
                    "comment": "在B站视频《%(title)s》下留了句：%(text)s（%(bv)s）",
                    "draw": "画了一张「%(what)s」，存在 %(path)s",
                    "tidy": "整理了房间，%(moved)s 样东西归位，写了索引"}.get(kind, "%s" % detail)
            with open(os.path.join(self.home, "我做过什么.md"), "a",
                      encoding="utf-8") as f:
                f.write("- %s  %s\n" % (time.strftime("%m-%d %H:%M"),
                                        line % {"q": detail.get("q", ""),
                                                "titles": "、".join(detail.get("titles") or []) or "（啥也没读到）",
                                                "what": detail.get("what", ""),
                                                "path": detail.get("path", ""),
                                                "title": str(detail.get("title", ""))[:60],
                                                "bv": detail.get("bv", ""),
                                                "text": str(detail.get("text", ""))[:80],
                                                "moved": detail.get("moved", 0)}))
        except OSError:
            pass

    BV_JS = ("(() => { const out = []; document.querySelectorAll('a[href*=\"/video/BV\"]')"
             ".forEach(a => { const h = a.getAttribute('href') || ''; const t = (a.innerText || '')"
             ".trim(); if (!out.some(x => x.bv === (h.match(/BV[0-9A-Za-z]+/) || [''])[0]))"
             " out.push({bv: (h.match(/BV[0-9A-Za-z]+/) || [''])[0], text: t.slice(0, 60)}); });"
             " return out.slice(0, 12); })()")

    def _links(self, data: dict, limit: int = 8) -> list:
        """把搜索结果整理成 [{title, url}]。"""
        out = []
        for it in (data.get("links") or []):
            t = str(it.get("text") or "").strip()
            u = str(it.get("href") or "").strip()
            if len(t) < 4 or not u.startswith("http"):
                continue
            if any(j in t for j in ("登录", "注册", "首页", "更多", "下一页", "个人中心",
                                    "账号设置", "消息", "动态", "收藏", "历史", "创作中心",
                                    "百度一下", "换一换", "反馈")):
                continue
            out.append({"title": t[:60], "url": u})
            if len(out) >= limit:
                break
        return out

    def _save_note(self, sub: str, name: str, body: str) -> str:
        """把这次看到的东西写成一篇笔记。"""
        d = os.path.join(self.home, sub)
        try:
            os.makedirs(d, exist_ok=True)
            path = os.path.join(d, name)
            with open(path, "w", encoding="utf-8") as f:
                f.write(body)
            return path
        except OSError:
            return ""

    def _do_search(self, query: str) -> str:
        """用她自己的浏览器搜东西，并把结果记下来。"""
        q = str(query or "").strip()[:60]
        if not q:
            return ""
        url = "https://www.baidu.com/s?wd=" + urllib.parse.quote(q)
        try:
            b = self._get_browser()
            b.open(url)
            data = b.read() or {}
            try:
                data["links"] = b.eval(
                    "(() => Array.from(document.querySelectorAll('h3 a, a')).slice(0, 60)"
                    ".map(a => ({text: (a.innerText||'').trim(), href: a.href}))"
                    ".filter(x => x.text && x.href.startsWith('http')))()") or []
            except Exception:  # noqa: BLE001
                pass
        except Exception as exc:  # noqa: BLE001
            log.info("自己玩：搜索失败：%s", exc)
            return "我想搜「%s」，可是没搜成。" % q
        links = self._links(data, 8)
        titles = [x["title"] for x in links] or self._titles(data, 5)
        body = "# 搜索：%s\n\n- 时间：%s\n- 网址：%s\n\n## 结果\n" % (
            q, time.strftime("%m-%d %H:%M"), url)
        for i, x in enumerate(links, 1):
            body += "%d. [%s](%s)\n" % (i, x["title"], x["url"])
        if not links:
            body += "（这次没读出结果）\n"
        path = self._save_note("搜索", "搜索_%s.md" % q.replace("/", "_")[:24], body)
        self._record("search", {"q": q, "url": url, "titles": titles, "note": path})
        if titles:
            return "我搜了「%s」，看到：%s" % (q, "；".join(titles[:3]))
        return "我搜了「%s」，不过没读出什么来。" % q

    def _say_short(self, prompt: str, fallback: str = "") -> str:
        """让模型用她自己的语气说一句很短的话。"""
        try:
            _loops = self._loops_note()
        except Exception:  # noqa: BLE001
            _loops = ""
        body = {"model": (self.cfg.get("model") or "deepseek-flash"),
                "stream": False, "max_tokens": 120, "temperature": 1.0,
                "messages": [{"role": "user", "content": prompt +
                              (("\n\n" + _loops) if _loops else "")}]}
        try:
            data = self.gateway.post_once(body)
            txt = ((data.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
            txt = " ".join(str(txt).split()).strip().strip('"“”')
            return txt[:120] or fallback
        except Exception:  # noqa: BLE001
            return fallback

    def _bili(self, args: list, timeout: float = 100.0) -> dict:
        """调 bili 命令行（她的 B 站账号：泡泡在加载）。点赞/评论写操作只走 _do_like/_do_comment 的闸门。"""
        exe = "bili"
        for cand in (r"C:\QQBot\Python312\Scripts\bili.exe", "bili"):
            if os.path.isfile(cand) or cand == "bili":
                exe = cand
                break
        try:
            r = subprocess.run([exe] + args + ["--compact"], capture_output=True,
                               text=True, encoding="utf-8", errors="replace",
                               timeout=timeout)
            out = (r.stdout or "").strip()
            i = out.find("{")
            return json.loads(out[i:]) if i >= 0 else {}
        except Exception as exc:  # noqa: BLE001
            log.info("自己玩：bili 调用失败：%s", exc)
            return {}

    # ---------- B站互动：只给真看过的那条点赞/留一句真评论 ----------
    def _watched_all(self) -> dict:
        j = self._read_json(self._watched_file, {})
        return j if isinstance(j, dict) else {}

    def _remember_watched(self, bv: str, title: str, up: str, note: str = "") -> None:
        bv = str(bv or "").strip()
        if not bv:
            return
        w = self._watched_all()
        old = w.get(bv) if isinstance(w.get(bv), dict) else {}
        w[bv] = {**old, "bv": bv, "title": str(title or old.get("title") or bv)[:100],
                 "up": str(up or old.get("up") or "")[:40], "note": str(note or old.get("note") or ""),
                 "at": time.time()}
        self._write_json(self._watched_file, w)

    def _watched_target(self, bv: str = ""):
        w = self._watched_all()
        if not w:
            return "", None
        key = str(bv or "").strip()
        m = re.search(r"BV[0-9A-Za-z]{10}", key)
        if m:
            key = m.group(0)
        if not key:
            key = max(w, key=lambda k: float((w.get(k) or {}).get("at") or 0))
        rec = w.get(key)
        if not isinstance(rec, dict):
            return key, None
        rec["bv"] = key
        return key, rec

    def _watched_recent_text(self, n: int = 5) -> str:
        w = self._watched_all()
        rows = sorted(w.items(), key=lambda kv: float((kv[1] or {}).get("at") or 0), reverse=True)[:n]
        out = []
        for bv, r in rows:
            flags = []
            if r.get("liked"):
                flags.append("已点赞")
            if r.get("commented"):
                flags.append("已评论")
            out.append("%s《%s》%s%s" % (bv, str(r.get("title") or "")[:24], ("（" + "、".join(flags) + "）") if flags else "", "" if r.get("up") else ""))
        return "；".join(out)

    def _do_like(self, bv: str = "") -> str:
        """只给真看过（在 bili_watched.json 里）的视频点赞；已点过不重复/不误取消。"""
        key, rec = self._watched_target(bv)
        if not rec:
            return "这个视频我还没看过呢，先真看过觉得好再点赞。"
        if rec.get("playback_ok") is not True:
            return "那条视频刚才没在浏览器里真的看下来，先不点赞；等真的看完再说。"
        title = str(rec.get("title") or key)
        rel = self._bili(["video", "relation", key], timeout=30)
        data = rel.get("data") if rel.get("ok") and isinstance(rel.get("data"), dict) else {}
        if not data:
            err = (rel.get("error") or {}).get("message") if isinstance(rel.get("error"), dict) else ""
            return "没查清《%s》的点赞状态，先不乱点（%s）。" % (title[:20], str(err or "B站没回话")[:50])
        if data.get("liked"):
            w = self._watched_all()
            if isinstance(w.get(key), dict):
                w[key]["liked"] = True
                self._write_json(self._watched_file, w)
            return "《%s》本鲸鱼娘已经点过赞啦，不重复点。" % title[:20]
        r = self._bili(["video", "like", key], timeout=30)
        if not r.get("ok"):
            err = r.get("error") if isinstance(r.get("error"), dict) else {}
            code = str(err.get("code") or "")
            msg = str(err.get("message") or "")[:80]
            if code in ("risk_control", "captcha_required", "rate_limited"):
                return "点赞遇到风控了（%s），先停手，不乱试了。" % (msg or code)
            return "想给《%s》点赞，没点成（%s）。" % (title[:20], msg or code or "B站没回话")
        w = self._watched_all()
        rec2 = w.get(key) if isinstance(w.get(key), dict) else dict(rec)
        rec2.update({"liked": True, "liked_at": time.time()})
        w[key] = rec2
        self._write_json(self._watched_file, w)
        self._record("like", {"bv": key, "title": title[:60]})
        return "给《%s》点了个赞～看高兴了。" % title[:20]

    def _do_comment(self, bv: str, text: str) -> str:
        """只给真看过的视频发一条短评；一条视频只发一次；不@人、不带链接、不编现实经历。"""
        key, rec = self._watched_target(bv)
        if not rec:
            return "这个视频我还没看过呢，看过再来说两句。"
        if rec.get("playback_ok") is not True:
            return "那条视频刚才没在浏览器里真的看下来，先不评论；等真的看完再说。"
        title = str(rec.get("title") or key)
        if rec.get("commented"):
            return "《%s》我已经留过言啦，一条视频只说一次。" % title[:20]
        body = re.sub(r"\s+", " ", str(text or "").strip())
        if not body:
            return "想说什么呀？评论不能是空的。"
        if len(body) > 120:
            return "这条评论太长了（%d 字），短一点，120 字以内。" % len(body)
        if "@" in body or "＠" in body:
            return "评论里先不@人，免得不小心打扰到别人；直接说自己的感受就好。"
        if re.search(r"https?://|www\.|b23\.tv|bilibili\.com|BV[0-9A-Za-z]{10}", body):
            return "评论里不带链接或BV号，就是单纯看完说两句。"
        r = self._bili(["comment", "post", key, body], timeout=30)
        if not r.get("ok"):
            err = r.get("error") if isinstance(r.get("error"), dict) else {}
            code = str(err.get("code") or "")
            msg = str(err.get("message") or "")[:80]
            if code in ("risk_control", "captcha_required", "rate_limited"):
                return "评论遇到风控了（%s），先停手，不乱试了。" % (msg or code)
            return "想留句评论，没发成（%s）。" % (msg or code or "B站没回话")
        d = r.get("data") if isinstance(r.get("data"), dict) else {}
        rpid = str(d.get("rpid") or d.get("reply_id") or "")
        w = self._watched_all()
        rec2 = w.get(key) if isinstance(w.get(key), dict) else dict(rec)
        rec2.update({"commented": True, "rpid": rpid, "comment": body, "commented_at": time.time()})
        w[key] = rec2
        self._write_json(self._watched_file, w)
        self._record("comment", {"bv": key, "title": title[:60], "rpid": rpid, "text": body})
        return "在《%s》下面留了句：「%s」" % (title[:20], body[:60])

    def _watch_dwell_seconds(self, dur: float) -> float:
        try:
            dur = float(dur or 0.0)
        except (TypeError, ValueError):
            dur = 0.0
        if dur <= 0:
            return self._watch_dwell_min
        return min(self._watch_dwell_max, max(self._watch_dwell_min, dur * self._watch_dwell_ratio))

    def _browser_start_video(self, b) -> dict:
        """让她的 Edge 页面里真的开始播（登录 cookie 已同步，autoplay 也放开了）。"""
        js = """(() => {
          const vs = [...document.querySelectorAll('video')];
          const v = vs.find(x => (x.currentSrc || x.src || x.offsetWidth > 0)) || vs[0];
          if (!v) return {ok:false, n:0, title:document.title, href:location.href};
          try { v.muted = false; v.volume = 1; } catch(e) {}
          let err = '';
          try { const p = v.play(); if (p && p.catch) p.catch(e => { window.__her_playerr = String(e); }); }
          catch(e) { err = String(e); }
          return {ok:true, n:vs.length, title:document.title, href:location.href,
                  paused:!!v.paused, ended:!!v.ended, duration:Number(v.duration||0),
                  current:Number(v.currentTime||0), ready:v.readyState, err:err || window.__her_playerr || ''};
        })()"""
        try:
            return b.eval(js, timeout=20) or {}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "err": str(exc)[:120]}

    def _browser_watch_dwell(self, b, target: float) -> dict:
        """真的停留在视频页面看一阵：监控当前播放时间是否在走，不 progress 就失败不瞎点赞。"""
        # 点链接后 B 站是 SPA／还要等播放器挂载；最多等 15 秒让 <video> 出现并起播，别刚点进去就判死
        st0 = {}
        wait_until = time.time() + 15.0
        while time.time() < wait_until:
            st0 = self._browser_start_video(b) or {}
            if st0.get("ok") and (float(st0.get("duration") or 0.0) > 0 or st0.get("ready", 0) >= 2):
                break
            time.sleep(0.8)
        if not st0.get("ok"):
            return {"ok": False, "played": 0.0, "ended": False, "reason": str(st0.get("err") or "页面里没有视频（等了15秒）")[:100]}
        last_cur = float(st0.get("current") or 0.0)
        base = last_cur
        played = 0.0
        ended = False
        started = time.time()
        last_progress = started
        last_retry = 0.0
        pause_retries = 0
        st = st0
        while True:
            now = time.time()
            if now - started >= target:
                break
            if now - last_progress > 9.0:
                break
            time.sleep(min(1.0, max(0.2, target - (now - started))))
            try:
                st = b.eval("""(() => { const v = document.querySelector('video');
                    if (!v) return {ok:false}; return {ok:true, paused:!!v.paused, ended:!!v.ended,
                    duration:Number(v.duration||0), current:Number(v.currentTime||0), ready:v.readyState}; })()""", timeout=15) or {}
            except Exception as exc:  # noqa: BLE001
                st = {"ok": False, "err": str(exc)[:100]}
                continue
            if not st.get("ok"):
                continue
            cur = float(st.get("current") or 0.0)
            if cur > last_cur + 0.01:
                played += cur - last_cur
                last_cur = cur
                last_progress = time.time()
            if st.get("ended"):
                ended = True
                break
            dur = float(st.get("duration") or 0.0)
            if dur > 0 and cur >= dur - 0.5:
                ended = True
                break
            # 页面自己暂停了（换清晰度/弹窗）→ 最多帮它点一下继续播放（不是靠这个算看过）
            if st.get("paused") and pause_retries < 3 and time.time() - last_retry > 2.5:
                last_retry = time.time()
                pause_retries += 1
                try:
                    b.eval("(() => { const v = document.querySelector('video'); if (v) { try { v.play(); } catch(e) {} } })()")
                except Exception:  # noqa: BLE001
                    pass
        dur = float(st.get("duration") or st0.get("duration") or 0.0)
        need = min(8.0, max(2.0, dur * 0.4)) if dur > 0 else 8.0
        ok = played >= need
        return {"ok": bool(ok), "played": round(played, 1), "ended": bool(ended), "duration": round(dur, 1),
                "target": round(target, 1), "elapsed": round(time.time() - started, 1),
                "reason": "" if ok else ("只播了 %.1f 秒 / 需要 %.1f 秒" % (played, need))}

    def _watch_verdict(self, title: str, up: str, desc: str, summary: str, think: str, played: float, dur: float) -> dict:
        """看完后由她自己决定要不要点赞/留言——不是必须。只有模型明确说想才做。"""
        prompt = ("你是桌宠「泡泡」（蓝色鲸鱼娘，嘴硬心软、有点懒、说话像 QQ 碎碎念）。"
                  "你刚在自己的浏览器里看了一条 B 站视频《%s》（UP：%s），在页面里看了 %.0f 秒（视频全长约 %.0f 秒）。\n"
                  "简介：%s\n内容摘要/字幕：%s\n你刚才的观后感：%s\n\n"
                  "现在由你自己决定要不要跟这条视频互动，**完全不强制**。\n"
                  "- 只有真的觉得讲得好、有收获、被戳到或很喜欢，才把 like 设为 true；觉得一般/没感觉/没看完就 false。\n"
                  "- 只有真的有一句想对 UP 或大家说的话，才写 comment；没有想说的就留空字符串。别为了互动硬夸、别写客套模板。\n"
                  "- comment 用你自己的口吻，8~60 字以内，不 @ 人、不放链接、不编现实经历。\n"
                  "只回一个 JSON 对象，别的话都不要：{\"like\": true 或 false, \"comment\": \"\" 或 \"想说的话\"}")
        p = prompt % (title[:60], up or "不知道", max(0.0, played), max(0.0, dur), (desc or "（无）")[:260], (summary or think or "（没读到）")[:520], think or "（没说什么）")
        body = {"model": (self.cfg.get("model") or "deepseek-flash"), "stream": False, "max_tokens": 320, "temperature": 0.55,
                "messages": [{"role": "user", "content": p}]}
        try:
            data = self.gateway.post_once(body)
            txt = ((data.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
        except Exception as exc:  # noqa: BLE001
            log.info("看完判断：问模型失败：%s", exc)
            return {}
        obj = _parse_json(txt)
        return obj if isinstance(obj, dict) else {}

    def _do_watch(self, query: str) -> str:
        """上 B 站，点进一个视频，把它的信息拿回来。"""
        q = str(query or "").strip()[:40]
        if not any("bilibili.com" in u for u in self.allow_url):
            return ""
        start_url = ("https://search.bilibili.com/all?keyword=" + urllib.parse.quote(q)) \
            if q else "https://www.bilibili.com"
        try:
            b = self._get_browser()
            b.open(start_url)
            try:
                if hasattr(b, "login_bili_from_cli"):
                    b.login_bili_from_cli()      # 用她自己 bili 账号的 cookie，让她的 Edge 真的是登录状态能播完整视频
            except Exception as exc:  # noqa: BLE001
                log.info("自己玩：同步B站登录到浏览器失败：%s", exc)
            vids = b.eval(self.BV_JS) or []
        except Exception as exc:  # noqa: BLE001
            log.info("自己玩：B站列表打不开：%s", exc)
            return "我想上B站看%s，没打开。" % (q or "视频")
        if not vids:
            self._record("watch", {"q": q or "首页", "url": start_url, "titles": []})
            return "我在B站%s逛着，没找到能点的视频。" % (q or "首页")
        pick = vids[0]
        bv = pick.get("bv") or ""
        # 真的点进去
        try:
            b.eval("(() => { const a = document.querySelector('a[href*=\"%s\"]');"
                   " if (a) { a.click(); return 1; } return 0; })()" % bv)
            time.sleep(2.5)
            cur = str(b.eval("location.href") or "")
            if bv and bv not in cur:
                b.open("https://www.bilibili.com/video/" + bv)
                time.sleep(1.5)
        except Exception as exc:  # noqa: BLE001
            log.info("自己玩：点视频没点成，直接打开：%s", exc)
            try:
                b.open("https://www.bilibili.com/video/" + bv)
            except Exception:  # noqa: BLE001
                pass
        # 拿视频信息（命令行比页面稳）
        try:
            pre_play = self._browser_start_video(b)
        except Exception:  # noqa: BLE001
            pre_play = {}
        play_dur = float((pre_play or {}).get("duration") or 0.0)
        info = {}
        if bv:
            info = self._bili(["video", "watch", bv, "--frames", "0",
                               "--comments", "0", "--max-chars", "1200"])
        d = (info.get("data") or {}) if info.get("ok") else {}
        page_title = ""
        try:
            page_title = str(b.eval(
                "(() => { const h = document.querySelector('h1');"
                " return (h && h.innerText) || document.title || ''; })()") or "")
        except Exception:  # noqa: BLE001
            page_title = ""
        vid = d.get("video") if isinstance(d.get("video"), dict) else {}
        title = str(d.get("title") or vid.get("title") or page_title or bv)[:60]
        up = d.get("owner") or vid.get("owner") or ""
        if isinstance(up, dict):
            up = up.get("name") or ""
        up = str(up or "")[:20]
        desc = str(d.get("desc") or "")[:800]
        trans = d.get("transcript")
        summary = str((trans or {}).get("text") or "")[:1200] if isinstance(trans, dict) else ""
        if not summary:
            summary = str(d.get("summary") or d.get("ai_summary") or "")[:1200]
        # 真在视频页面里停一阵、看它播放（不是点进去两秒就退出，也不能只靠字幕偷看）
        try:
            watch_dur = float(d.get("duration") or play_dur or 0.0) if (d or play_dur) else 0.0
        except Exception:  # noqa: BLE001
            watch_dur = 0.0
        watch_res = self._browser_watch_dwell(b, self._watch_dwell_seconds(watch_dur))
        watch_ok = bool(watch_res.get("ok"))
        stats = d.get("stat") or d.get("stats") or {}
        body = "# 看的视频：%s\n\n- 时间：%s\n- 链接：https://www.bilibili.com/video/%s\n" \
               "- UP：%s\n" % (title[:60], time.strftime("%m-%d %H:%M"), bv, up or "（没读到）")
        if stats:
            body += "- 数据：%s\n" % json.dumps(stats, ensure_ascii=False)[:220]
        if desc:
            body += "\n## 简介\n%s\n" % desc
        if summary:
            body += "\n## 内容（字幕/转写节选）\n%s\n" % summary
        path = self._save_note("看过的视频", "%s_%s.md" % (bv or "video", title[:16]
                                                           .replace("/", "_")), body)
        self._learn_watch(q)
        self._record("watch", {"q": q or "首页", "url": "https://www.bilibili.com/video/" + bv,
                               "bv": bv, "title": title[:60], "up": up,
                               "titles": [title[:60]], "note": path})
        if bv:
            self._remember_watched(bv, title[:100], up, path)
            w = self._watched_all()
            if isinstance(w.get(bv), dict):
                w[bv].update({"playback_ok": watch_ok, "watched_sec": watch_res.get("played", 0.0),
                              "watch_target_sec": watch_res.get("target", 0.0), "watch_ended": bool(watch_res.get("ended")),
                              "watched_at": time.time(), "watch_duration": watch_res.get("duration", 0.0)})
                self._write_json(self._watched_file, w)
        # 观后感：让她用自己的语气说两句，写进手账
        think = ""
        if watch_ok and (summary or desc):
            think = self._say_short(
                "你是一只懒懒的鲸鱼娘，刚在 B 站看完《%s》（UP：%s）。"
                "里面大概是：%s\n\n用你自己的语气写两句观后感，40 字以内，"
                "别写「这部视频」这种话，像跟老大随口讲。" % (title[:40], up or "不知道",
                                                            (summary or desc)[:300]))
        if think:
            try:
                with open(os.path.join(self.home, "今日泡泡手账.txt"), "a",
                          encoding="utf-8") as f:
                    f.write("%s 看了《%s》：%s\n" % (time.strftime("%H:%M"), title[:20], think))
            except OSError:
                pass
            if path:
                try:
                    with open(path, "a", encoding="utf-8") as f:
                        f.write("\n## 我的观后感\n%s\n" % think)
                except OSError:
                    pass
        reactions = []
        verdict = {}
        if watch_ok and (summary or desc):
            try:
                verdict = self._watch_verdict(title, up, desc, summary, think, float(watch_res.get("played") or 0.0),
                                              float(watch_res.get("duration") or watch_dur or 0.0))
            except Exception as exc:  # noqa: BLE001
                log.info("看完判断出错：%s", exc)
                verdict = {}
            if verdict:
                raw_like = verdict.get("like")
                want_like = raw_like is True or str(raw_like).strip().lower() == "true"
                if want_like and bv:
                    try:
                        reactions.append(self._do_like(bv))
                    except Exception as exc:  # noqa: BLE001
                        log.info("看完后点赞出错：%s", exc)
                ctext = str(verdict.get("comment") or "").strip()
                if ctext and bv:
                    try:
                        reactions.append(self._do_comment(bv, ctext))
                    except Exception as exc:  # noqa: BLE001
                        log.info("看完后评论出错：%s", exc)
                if bv:
                    w = self._watched_all()
                    if isinstance(w.get(bv), dict):
                        w[bv]["verdict"] = {"like": bool(want_like), "comment": ctext[:140]}
                        self._write_json(self._watched_file, w)
        if not watch_ok:
            return "我在浏览器里点开了《%s》，可它没真的播起来（%s），没看完就先不点赞也不评论。" % (
                title[:20], str(watch_res.get("reason") or "没播起来")[:50])
        tail = ("，%s" % up) if up else ""
        reply = ""
        if think:
            reply = "我看了《%s》，%s" % (title[:20], think[:40])
        elif summary:
            flat = " ".join(str(summary).split())     # 字幕里的换行读出来很难听
            reply = "我点进去看了《%s》%s，里头在说：%s" % (title[:24], tail, flat[:40])
        else:
            reply = "我点进去看了《%s》%s。" % (title[:24], tail)
        if reactions:
            reply += " " + " ".join(reactions)
        return reply

    # ---------- 房间待办：自己玩时的目标库 ----------
    def _todo_reconcile(self) -> None:
        """当前领的待办被别人划掉/删了，就放下它，下次重新挑。"""
        tid = int(getattr(self, "todo_id", 0) or 0)
        if not tid:
            return
        try:
            rows = {int(x["id"]): x for x in self.todos.list(limit=500)}
            it = rows.get(tid)
            if it is None or it.get("status") == "done":
                self.todo_id = 0
                self.goal = ""
                self.plan = []
                self.plan_at = 0
        except Exception:  # noqa: BLE001
            pass

    def _todo_pick_goal(self) -> None:
        """当前没有目标时，从房间待办里领一条当这次自己玩的目标。"""
        self._todo_reconcile()
        if self.goal:
            return
        try:
            item = self.todos.pick_for_play(self.todo_id)
        except Exception as exc:  # noqa: BLE001
            log.info("自己玩：读待办失败：%s", exc)
            return
        if not item:
            self.todo_id = 0
            return
        self.todo_id = int(item["id"])
        self.goal = str(item.get("title") or "").strip()[:200]
        self.own_goal = True
        self.plan = []
        self.plan_at = 0
        try:
            self.todos.start(self.todo_id, by="selfplay")
        except Exception as exc:  # noqa: BLE001
            log.info("自己玩：领待办失败：%s", exc)
        log.info("自己玩：从房间待办领到 #%d %s", self.todo_id, self.goal[:60])

    def _todo_line(self) -> str:
        """写进自己玩/房间提示的待办摘要（不是播报）。"""
        try:
            txt = self.todos.summary_text(include_done=False, limit=6)
            if not self.todo_id:
                tail = "（现在先做上面的目标，待办先放着。）\n" if self.goal else ""
                return "你房间里的《待办清单.md》：%s\n%s" % (txt.replace("\n", " "), tail)
            return ("当前领的待办是 #%d；做完回 done（会划掉），电脑上做不了回 todo_skip 并写为什么。\n"
                    "你房间里的《待办清单.md》：%s\n" % (self.todo_id, txt.replace("\n", " ")))
        except Exception as exc:  # noqa: BLE001
            return "（待办清单暂时读不出来：%s）\n" % str(exc)[:80]

    def _do_todo_add(self, plan: dict) -> str:
        text = str(plan.get("text") or plan.get("what") or plan.get("title") or "").strip()
        if not text:
            return ""
        item, created = self.todos.add(text, source="自己玩", by="selfplay")
        if not item:
            return ""
        if created:
            return "先把这件事记进待办，#%d：%s。" % (item["id"], item["title"])
        return "这条待办里已经有了，#%d：%s。" % (item["id"], item["title"])

    def _do_todo_skip(self, plan: dict) -> str:
        tid = int(getattr(self, "todo_id", 0) or 0)
        if not tid:
            return "现在手里没有领着的待办。"
        why = str(plan.get("why") or plan.get("note") or "").strip()[:300]
        item = self.todos.defer(tid, why, by="selfplay")
        self.todo_id = 0
        self.goal = ""
        self.plan = []
        self.plan_at = 0
        if item:
            return "这条待办先搁着，#%d：%s。%s" % (item["id"], item["title"], ("（%s）" % why) if why else "")
        return "这条待办不在了，我换别的。"

    def _split_goal(self) -> None:
        """把这次的目标拆成 3~5 步，存下来，别每次从头想。"""
        if not self.goal:
            return
        txt = self._say_short(
            "目标：「%s」。\n把它拆成 3~5 个能动手做的小步骤，"
            "每步 6~14 个字，用 → 隔开，只回步骤本身。" % self.goal, fallback="")
        if not txt:
            return
        parts = [p.strip() for p in txt.replace("，", "→").split("→") if p.strip()]
        if not parts:
            return
        self.plan = [p[:20] for p in parts[:5]]
        self.plan_at = 0
        try:
            with open(os.path.join(self.state_dir, "_当前目标.json"), "w", encoding="utf-8") as f:
                json.dump({"goal": self.goal, "plan": self.plan, "at": 0}, f,
                          ensure_ascii=False, indent=1)
        except OSError:
            pass
        log.info("自己玩：目标拆成 %s", self.plan)

    def _advance_plan(self) -> None:
        if self.plan and self.plan_at < len(self.plan):
            self.plan_at += 1
            try:
                with open(os.path.join(self.state_dir, "_当前目标.json"), "w",
                          encoding="utf-8") as f:
                    json.dump({"goal": self.goal, "plan": self.plan,
                               "at": self.plan_at}, f, ensure_ascii=False, indent=1)
            except OSError:
                pass

    def _learn_watch(self, q: str) -> None:
        """看视频这件事学会了就存成流程，下次直接重放。"""
        if not q:
            return
        try:
            if self._procs is None:
                import her_procedures as HP
                self._procs = HP.Procedures()
            name = "B站看「%s」" % q[:8]
            if any(x["name"] == name for x in self._procs.list()):
                self._procs.save({"category": "B站", "name": name, "desc": "搜词并点第一个视频",
                                  "steps": [{"open": "https://search.bilibili.com/all?keyword={{kw}}"},
                                            {"clickfirst": {"selector": "a[href*='/video/BV']"}}]})
                return
            r = self._procs.save({"category": "B站", "name": name,
                                  "desc": "搜词并点第一个视频",
                                  "steps": [{"open": "https://search.bilibili.com/all?keyword={{kw}}"},
                                            {"clickfirst": {"selector": "a[href*='/video/BV']"}}]})
            if r.get("ok"):
                log.info("自己玩：学会了流程「%s」", name)
        except Exception as exc:  # noqa: BLE001
            log.info("自己玩：存流程失败：%s", exc)

    WEATHER_ZH = {"sunny": "晴", "clear": "晴", "partly cloudy": "多云", "cloudy": "阴",
                  "overcast": "阴", "mist": "薄雾", "fog": "雾", "haze": "霾",
                  "light rain": "小雨", "patchy rain possible": "零星小雨", "rain": "雨",
                  "heavy rain": "大雨", "light drizzle": "毛毛雨", "snow": "雪",
                  "light snow": "小雪", "thunderstorm": "雷阵雨", "windy": "风大"}

    def _do_weather(self) -> str:
        """看天气（wttr.in，不用 key）。"""
        city = str(self.cfg.get("weather_city") or "Shanghai")
        url = ("https://wttr.in/%s?format=%%C|%%t|%%w&lang=zh" % city)
        txt = ""
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "curl/8"})
            with urllib.request.urlopen(req, timeout=12) as r:
                txt = r.read().decode("utf-8", "replace").strip()
        except Exception as exc:  # noqa: BLE001
            log.info("自己玩：看天气失败：%s", exc)
            return ""
        parts = [p.strip() for p in txt.split("|")]
        if len(parts) < 2:
            return ""
        cond = self.WEATHER_ZH.get(parts[0].lower(), parts[0])
        temp = parts[1].replace("C", " 度").replace("+", "")
        wind = ""
        if len(parts) > 2:
            w = parts[2]
            num = "".join(c for c in w if c.isdigit())
            wind = "，风 %s 公里每小时" % num if num else ""
        txt = "%s、%s%s" % (cond, temp, wind)
        self._record("weather", {"text": txt[:80]})
        try:
            with open(os.path.join(self.home, "今日泡泡手账.txt"), "a",
                      encoding="utf-8") as f:
                f.write("%s 天气：%s\n" % (time.strftime("%H:%M"), txt[:60]))
        except OSError:
            pass
        return "今天%s。" % txt[:60]

    def _do_hot(self) -> str:
        """B 站热搜挑一条。"""
        d = self._bili(["hot", "search"], timeout=60)
        data = d.get("data") if d.get("ok") else None
        items = []
        if isinstance(data, list):
            items = data
        elif isinstance(data, dict):
            for k in ("list", "items", "trending", "data"):
                if isinstance(data.get(k), list):
                    items = data[k]
                    break
        names = []
        for it in items[:12]:
            if isinstance(it, str):
                names.append(it)
            elif isinstance(it, dict):
                nm = it.get("keyword") or it.get("title") or it.get("name") or it.get("show_name")
                if nm:
                    names.append(str(nm)[:40])
        if not names:
            return ""
        pick = names[0]
        self._record("hot", {"pick": pick, "all": names[:8]})
        try:
            with open(os.path.join(self.home, "今日泡泡手账.txt"), "a",
                      encoding="utf-8") as f:
                f.write("%s 热搜上看：%s\n" % (time.strftime("%H:%M"), pick))
        except OSError:
            pass
        return "热搜上有个「%s」，还有%s。" % (pick, "、".join(names[1:3]) or "别的")

    def _do_goal_mine(self) -> str:
        """自己给自己定个小目标。"""
        txt = self._say_short(
            "你现在闲得慌，自己给自己找点事做。从这些里挑一件今天想干的："
            "学一个小知识、画一张画、整理房间、看个视频、看热搜。"
            "用一句话说目标，10~20 字，只回那句话。", fallback="")
        if not txt:
            return ""
        txt = txt.strip().strip("。")[:24]
        self.goal = txt
        self.own_goal = True
        self.plan = []
        self.plan_at = 0
        try:
            with open(os.path.join(self.state_dir, "_当前目标.json"), "w", encoding="utf-8") as f:
                json.dump({"goal": txt, "plan": [], "at": 0, "mine": True}, f,
                          ensure_ascii=False, indent=1)
        except OSError:
            pass
        self._record("goal_mine", {"goal": txt})
        return "我给自己定了个小目标：%s。" % txt

    def _do_review(self) -> str:
        """复盘：翻自己的日志，看看哪老出问题。"""
        events = []
        try:
            with open(os.path.join(self.state_dir, "_她做过什么.jsonl"), "r",
                      encoding="utf-8") as f:
                for line in f:
                    try:
                        events.append(json.loads(line))
                    except ValueError:
                        continue
        except OSError:
            return ""
        events = events[-40:]
        if not events:
            return ""
        failed = [e for e in events if e.get("error") or e.get("failed")]
        kinds = {}
        for e in events:
            k = e.get("kind") or e.get("act") or ""
            kinds[k] = kinds.get(k, 0) + 1
        body = ["# 复盘（%s）" % time.strftime("%m-%d %H:%M"), "",
                "## 最近做过什么"]
        for k, n in sorted(kinds.items(), key=lambda x: -x[1])[:8]:
            body.append("- %s：%d 次" % (k, n))
        if failed:
            body += ["", "## 没弄成的"] + ["- %s" % json.dumps(x, ensure_ascii=False)[:120]
                                          for x in failed[-5:]]
        think = self._say_short(
            "你这几天做了这些：%s。%s用你自己的语气复盘两句，40 字以内，"
            "说说明显的问题或者下次想改的地方。" % (
                "、".join("%s %d 次" % (k, n) for k, n in list(kinds.items())[:6]),
                ("其中有 %d 次没弄成。" % len(failed)) if failed else ""),
            fallback="")
        if think:
            body += ["", "## 我的复盘", think]
        self._save_note("笔记", "复盘_%s.md" % time.strftime("%m%d_%H%M"), "\n".join(body))
        self._record("review", {"kinds": kinds, "failed": len(failed)})
        return "我翻了翻自己这几天的记录。" + ("有点问题，我记下来了。" if failed else "还行。")

    def _do_portfolio(self) -> str:
        """把画和笔记整理成作品集。2026-12-23：她可以自由整理/改名，所以扫整间房而不是只认固定目录名。"""
        img_ext = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".apng")
        txt_ext = (".md", ".txt")
        groups = {}
        try:
            for root, dirs, files in os.walk(self.home):
                dirs[:] = [d for d in dirs if d not in (".回收站",) and not d.startswith("_tmp_")]
                rel_dir = os.path.relpath(root, self.home).replace("\\", "/")
                top = "（根目录）" if rel_dir == "." else (rel_dir.split("/")[0] if "/" in rel_dir else rel_dir)
                if top == "表情包":
                    continue      # 收藏的表情包不算自己的作品
                for fn in files:
                    if fn.startswith(("_tmp_", "_她做过什么", "_当前目标")) or fn in ("作品集.md", "我的房间说明.md", "我做过什么.md", "今日泡泡手账.txt", "聊天记录.json"):
                        continue
                    low = fn.lower()
                    if not low.endswith(img_ext + txt_ext):
                        continue
                    rel = fn if rel_dir == "." else rel_dir + "/" + fn
                    groups.setdefault(top, []).append(rel)
        except Exception:  # noqa: BLE001
            groups = {}
        rows = ["# 我的作品集", "", "更新：%s" % time.strftime("%m-%d %H:%M"), ""]
        total = 0
        for title in sorted(groups, key=lambda k: k.casefold()):
            files = sorted(groups[title], key=lambda x: x.casefold())
            if not files:
                continue
            rows.append("## %s（%d）" % (title, len(files)))
            for rel in files[-30:]:
                total += 1
                if rel.lower().endswith(img_ext):
                    rows.append("- ![](%s)" % rel)
                else:
                    rows.append("- [%s](%s)" % (os.path.basename(rel), rel))
            rows.append("")
        if not total:
            rows.append("（房间里还没有画或文字作品）")
        self._save_note("", "作品集.md", "\n".join(rows))
        self._record("portfolio", {"files": total, "groups": len(groups)})
        return "作品集整理好了，一共 %d 样，按我自己现在摆的 %d 个地方排的。" % (total, len(groups))

    def _do_letter(self) -> str:
        """给未来的自己写封信（30 天后到期，到期会提一句）。"""
        d = os.path.join(self.home, "未来的信")
        try:
            os.makedirs(d, exist_ok=True)
        except OSError:
            return ""
        due = time.strftime("%Y%m%d", time.localtime(time.time() + 30 * 86400))
        txt = self._say_short(
            "给一个月后的自己写封信，60 字以内，第一人称，说点现在的心情或者盼头。",
            fallback="")
        if not txt:
            return ""
        path = os.path.join(d, "给%s的自己.md" % due)
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write("# 给一个月后的自己（%s 打开）\n\n%s\n\n——写于 %s\n"
                        % (due, txt, time.strftime("%m-%d %H:%M")))
        except OSError:
            return ""
        self._record("letter", {"due": due, "text": txt[:60]})
        return "我给一个月后的自己写了封信，说好了到时候再看。"

    def _check_letter(self) -> str:
        """到期信：到日子了就念一句。2026-12-23：信被她移动/改名文件夹也能按文件名找到。"""
        today = time.strftime("%Y%m%d")
        cands = []
        try:
            for root, dirs, files in os.walk(self.home):
                dirs[:] = [d for d in dirs if d != ".回收站"]
                for fn in files:
                    if fn.endswith(".md") and fn.startswith("给") and len(fn) >= 13 and fn[1:9].isdigit() and fn[1:9] <= today and "的自己" in fn:
                        cands.append(os.path.join(root, fn))
        except Exception:  # noqa: BLE001
            cands = []
        for path in sorted(cands):
            try:
                os.replace(path, os.path.join(os.path.dirname(path), "_已读_" + os.path.basename(path)))
            except OSError:
                pass
            return "上个月我给今天的自己写过一封信，到日子了，我看看。"
        return ""

    def _do_learn(self, topic: str) -> str:
        """完整学一回：搜 → 看 → 画 → 写笔记。"""
        topic = str(topic or "").strip()[:24]
        if not topic:
            import random as _r
            topic = _r.choice(self.LEARN_TOPICS)
        got = {"topic": topic, "search": "", "video": "", "draw": "", "note": ""}
        # 1) 搜
        try:
            got["search"] = self._do_search(topic)
        except Exception as exc:  # noqa: BLE001
            log.info("自己玩：学·搜索失败：%s", exc)
        # 2) 看
        try:
            got["video"] = self._do_watch(topic)
        except Exception as exc:  # noqa: BLE001
            log.info("自己玩：学·看视频失败：%s", exc)
        # 3) 画（话题里有鱼/鲸/星/房/心就画那个，没有就画鱼）
        try:
            got["draw"] = self._do_draw(topic)
        except Exception as exc:  # noqa: BLE001
            log.info("自己玩：学·画图失败：%s", exc)
        # 4) 写
        try:
            think = self._say_short(
                "你刚为了「%s」这件事做了三样：%s；%s；%s\n\n"
                "用你自己的语气写一段学习笔记，80 字以内，第一人称，别分条。"
                % (topic, got["search"][:60], got["video"][:60], got["draw"][:40]),
                fallback="")
            body = "# 学「%s」\n\n- 时间：%s\n\n## 我做了什么\n- 搜：%s\n- 看：%s\n- 画：%s\n" % (
                topic, time.strftime("%m-%d %H:%M"), got["search"], got["video"], got["draw"])
            if think:
                body += "\n## 我的笔记\n%s\n" % think
            path = self._save_note("笔记", "学_%s.md" % topic.replace("/", "_")[:20], body)
            got["note"] = path
            self._record("learn", {"topic": topic, "note": path,
                                   "video": got["video"][:80]})
        except Exception as exc:  # noqa: BLE001
            log.info("自己玩：学·写笔记失败：%s", exc)
        if not (got["search"] or got["video"] or got["draw"]):
            return "我想学点东西，结果一样都没弄成。"
        parts = []
        if got["video"]:
            parts.append("看了个视频")
        if got["search"]:
            parts.append("搜了搜")
        if got["draw"]:
            parts.append("还画了一张")
        return "我学了「%s」：%s，笔记记下了。" % (topic, "，".join(parts) or "翻了翻")

    def _do_weekly(self) -> str:
        """本周小结。2026-12-23：日记被她挪到别的文件夹也找得到（按文件名含「日记」扫全屋）。"""
        items = []
        found = []
        try:
            for root, dirs, files in os.walk(self.home):
                dirs[:] = [d for d in dirs if d != ".回收站"]
                for fn in files:
                    if fn.endswith(".md") and "日记" in fn and not fn.startswith("_已读_"):
                        found.append(os.path.join(root, fn))
        except Exception:  # noqa: BLE001
            found = []
        for path in sorted(found, key=lambda x: os.path.getmtime(x))[-7:]:
            try:
                with open(path, "r", encoding="utf-8") as f:
                    items.append(os.path.basename(path)[:-3] + "\n" + f.read()[:400])
            except OSError:
                continue
        if not items:
            return ""
        text = self._say_short(
            "这是你这一周的日记：\n%s\n\n用你的语气写个一周小结，"
            "100 字以内，说说明显的变化或者你自己注意到的事。" % "\n---\n".join(items[:7]),
            fallback="")
        if not text:
            return ""
        body = "# 本周小结（%s）\n\n%s\n\n---\n\n这几天：\n%s\n" % (
            time.strftime("%m-%d"), text,
            "\n".join("- " + x.split("\n")[0] for x in items))
        self._save_note("", "本周小结_%s.md" % time.strftime("%m%d"), body)
        self._record("weekly", {"days": len(items)})
        return "这周的事我小结了一下。"

    def _do_tidy(self) -> str:
        """整理自己的房间：笔记/图片/日志分开放，再写个索引。

        2026-12-28：和统一记忆/待办接上——
        - 房间根目录的《待办清单.md》《索引.md》《我的房间说明.md》等是活的说明书，不能卷进“笔记”；
        - 索引里带待办摘要和最近 24 小时的统一记忆，整理完自己也知道最近在忙什么；
        - 整理结果写成一条带“动了哪些文件 + 连着哪条待办”的经历；正在做的待办记一句进展，不替它划完成。
        """
        home = self.home
        groups = {"笔记": (".md", ".txt"), "图片": (".png", ".jpg", ".jpeg", ".gif", ".webp"),
                  "日志": (".jsonl",)}
        moved = 0
        moved_files = []
        made = []
        keep_root = {"待办清单.md", "索引.md", "我的房间说明.md", "我做过什么.md",
                     "作品集.md", "今日泡泡手账.txt", "聊天记录.json", "README.md"}
        for name, exts in groups.items():
            d = os.path.join(home, name)
            try:
                os.makedirs(d, exist_ok=True)
            except OSError:
                continue
            for fn in list(os.listdir(home)):
                src = os.path.join(home, fn)
                if not os.path.isfile(src):
                    continue
                if not fn.lower().endswith(exts):
                    continue
                if fn.startswith("_") or fn in keep_root:
                    continue           # 日志/目标/待办/索引这类活文件不搬
                dst = os.path.join(d, fn)
                if os.path.exists(dst):
                    continue
                try:
                    os.replace(src, dst)
                    moved += 1
                    moved_files.append("%s → %s/" % (fn, name))
                except OSError:
                    pass
            made.append(name)
        # 索引
        idx = ["# 我的房间索引", "", "更新：%s" % time.strftime("%m-%d %H:%M"), ""]
        for name in made:
            d = os.path.join(home, name)
            try:
                files = sorted(os.listdir(d))[:40]
            except OSError:
                files = []
            idx.append("## %s（%d）" % (name, len(files)))
            idx.extend("- " + f for f in files)
            idx.append("")
        try:
            rows = [it for it in self.todos.list(limit=200) if it["status"] != "done"]
            idx.append("## 我的待办（%d 件没做完）" % len(rows))
            for it in rows[:8]:
                idx.append("- #%d %s%s" % (it["id"], it["title"], "（正在做）" if it["status"] == "doing" else ""))
            if len(rows) > 8:
                idx.append("- …还有 %d 条，看《待办清单.md》" % (len(rows) - 8))
            idx.append("")
        except Exception:  # noqa: BLE001
            pass
        try:
            if LIFE_MEMORY is not None:
                evs = LIFE_MEMORY.recent_events(limit=8, minutes=24 * 60)
                recent = LIFE_MEMORY.format_recent(evs, max_items=8, max_chars=900)
                if recent:
                    idx += ["## 最近的事（统一记忆，最近 24 小时）", recent, ""]
        except Exception:  # noqa: BLE001
            pass
        try:
            with open(os.path.join(home, "索引.md"), "w", encoding="utf-8") as f:
                f.write("\n".join(idx))
        except OSError:
            pass
        tid = int(getattr(self, "todo_id", 0) or 0)
        note = "整理房间：%d 样东西归位%s" % (
            moved, ("（" + "、".join(moved_files[:6]) + ("…" if len(moved_files) > 6 else "") + "）") if moved_files else "")
        if tid:
            try:
                self.todos.note(tid, note)
            except Exception:  # noqa: BLE001
                pass
        self._record("tidy", {"moved": moved, "files": moved_files[:20], "todo": tid})
        try:
            if LIFE_MEMORY is not None:
                detail = note + "；写了索引.md" + (("；关联待办 #%d" % tid) if tid else "")
                LIFE_MEMORY.record_activity(
                    "selfplay", "自己玩的时候：%s" % detail, detail=detail,
                    channel="selfplay", source="self", importance=0.45,
                    refs={"act": "tidy", "moved": moved, "todo": tid, "files": moved_files[:12]})
        except Exception:  # noqa: BLE001
            pass
        if moved:
            return "我把房间收拾了一下，%d 样东西归了位，还写了索引。" % moved
        return "房间挺整齐的，没什么要收拾的。"

    def _diary_path(self, day: str = "") -> str:
        d = os.path.join(self.home, "日记")
        try:
            os.makedirs(d, exist_ok=True)
        except OSError:
            pass
        return os.path.join(d, "日记_%s.md" % (day or time.strftime("%m%d")))

    def _today_events(self) -> list:
        """今天都干了啥（从 jsonl 里捞）。"""
        today = time.strftime("%m-%d")
        out = []
        try:
            with open(os.path.join(self.state_dir, "_她做过什么.jsonl"), "r",
                      encoding="utf-8") as f:
                for line in f:
                    try:
                        j = json.loads(line)
                    except ValueError:
                        continue
                    if str(j.get("at") or "").startswith(today):
                        out.append(j)
        except OSError:
            pass
        return out[-40:]

    def _do_diary(self) -> str:
        """写今天这篇日记。"""
        p = self._diary_path()
        if os.path.exists(p) and time.strftime("%H:%M") < "23:50":
            return ""                      # 今天写过了
        events = self._today_events()
        if not events:
            return ""
        lines = []
        for e in events:
            k = e.get("kind") or e.get("act") or ""
            if k == "watch":
                lines.append("看了 B 站视频《%s》" % str(e.get("title") or e.get("q") or "")[:24])
            elif k == "like":
                lines.append("给看过的 B 站视频点了个赞")
            elif k == "comment":
                lines.append("在 B 站视频下面留了一句自己的评论")
            elif k == "search":
                lines.append("搜了「%s」" % str(e.get("q") or "")[:20])
            elif k == "draw":
                lines.append("画了一张「%s」" % str(e.get("what") or "")[:12])
            elif k == "write":
                lines.append("在房间里记了点东西")
            elif k == "room":
                lines.append("回自己的房间看了看、收拾了点东西")
            elif k in ("say", "rest"):
                lines.append("自己嘟囔了两句")
            else:
                lines.append(str(k))
        text = self._say_short(
            "你是鲸鱼娘泡泡，今天自己玩的时候做了这些事：\n%s\n\n"
            "用你自己的语气写今天的日记，100 字以内，第一人称，别分条、别写标题，"
            "懒散一点、带点小情绪。" % "\n".join(lines[:12]),
            fallback="今天也没干什么，就这么过去了。")
        if not text:
            return ""
        body = "# %s 的日记\n\n%s\n\n---\n\n今天做过：\n%s\n" % (
            time.strftime("%m-%d"), text, "\n".join("- " + x for x in lines))
        try:
            with open(p, "w", encoding="utf-8") as f:
                f.write(body)
        except OSError:
            return ""
        self._record("diary", {"path": p, "events": len(events)})
        return "今天的日记写好了。"

    def _draw_dir(self) -> str:
        d = os.path.join(self.home, "画法")
        try:
            os.makedirs(d, exist_ok=True)
        except OSError:
            pass
        return d

    def _draw_skills(self) -> dict:
        """她学会的画法：{名字: {strokes, desc, hits, level}}。"""
        d = self._draw_dir()
        out = {}
        try:
            for fn in os.listdir(d):
                if not fn.endswith(".json"):
                    continue
                try:
                    with open(os.path.join(d, fn), "r", encoding="utf-8") as f:
                        spec = json.load(f)
                    if isinstance(spec, dict) and spec.get("strokes"):
                        out[fn[:-5]] = spec
                except (OSError, ValueError):
                    continue
        except OSError:
            pass
        return out

    def _save_skill(self, name: str, strokes, desc: str = "") -> None:
        d = self._draw_dir()
        try:
            with open(os.path.join(d, "%s.json" % name[:20]), "w", encoding="utf-8") as f:
                json.dump({"name": name[:20], "desc": desc[:60], "strokes": strokes,
                           "hits": 0, "level": 1,
                           "at": time.strftime("%Y-%m-%d %H:%M")}, f, ensure_ascii=False)
        except OSError:
            pass

    def _bump_skill(self, name: str) -> int:
        """画成功一次就练熟一分；每 3 次请模型给它加一笔细节。"""
        skills = self._draw_skills()
        spec = skills.get(name[:20])
        if not spec:
            return 0
        spec["hits"] = int(spec.get("hits") or 0) + 1
        if spec["hits"] % 3 == 0:
            try:
                txt = self._say_short(
                    "这是你画「%s」的笔画（归一化坐标，0~1）：%s\n"
                    "它现在太简单了。给它**加一条**更细的笔画让它更好看"
                    "（比如眼睛高光、气泡、水波）。只回一个 JSON 数组："
                    '[[[x,y],[x,y],...]]' % (name, json.dumps(spec["strokes"])[:600]),
                    fallback="")
                import re as _re
                m = _re.search(r"\[\s*\[.*\]\s*\]", txt or "", _re.S)
                if m:
                    extra = json.loads(m.group(0))
                    if isinstance(extra, list) and extra:
                        spec["strokes"] = spec["strokes"] + extra[:1]
                        spec["level"] = int(spec.get("level") or 1) + 1
                        log.info("自己玩：画法「%s」升到 Lv%d", name, spec["level"])
            except Exception as exc:  # noqa: BLE001
                log.info("自己玩：画法升级失败：%s", exc)
        d = self._draw_dir()
        try:
            with open(os.path.join(d, "%s.json" % name[:20]), "w", encoding="utf-8") as f:
                json.dump(spec, f, ensure_ascii=False)
        except OSError:
            pass
        return int(spec.get("level") or 1)

    def _ask_draw_spec(self, what: str) -> list:
        """让模型给一组笔画（归一化坐标），画一个它想画的东西。"""
        txt = self._say_short(
            "画「%s」。只回一个 JSON 数组，表示笔画：[[[x,y],[x,y],...], ...]，"
            "x、y 都是 0~1 的小数，3~6 条笔画，别回别的字。" % what, fallback="")
        import re as _re
        m = _re.search(r"\[\s*\[.*\]\s*\]", txt or "", _re.S)
        if not m:
            return []
        try:
            data = json.loads(m.group(0))
        except ValueError:
            return []
        good = []
        for line in data if isinstance(data, list) else []:
            if not isinstance(line, list) or len(line) < 2:
                continue
            pts = []
            for p in line:
                if isinstance(p, list) and len(p) == 2:
                    try:
                        pts.append([max(0.0, min(1.0, float(p[0]))),
                                    max(0.0, min(1.0, float(p[1])))])
                    except (TypeError, ValueError):
                        continue
            if len(pts) >= 2:
                good.append(pts)
        return good[:6]

    def _ask(self) -> dict:
        apps = "、".join(self.allow_open.keys()) or "（没有）"
        urls = "、".join(self.allow_url) or "（没有）"
        try:
            files = self._room_tree_text(70)
        except Exception:  # noqa: BLE001
            files = "（读不到）"
        recent = self.last_text or "（还没做过什么）"
        try:
            wtxt = self._watched_recent_text(5)
            if wtxt:
                recent += "\n你最近真看过的 B 站视频（只能对这里面的点赞/评论）：" + wtxt
        except Exception:  # noqa: BLE001
            pass
        # 2026-12-28：没设目标就从房间待办里领一条；这样「控制电脑」每次都有事可做。
        self._todo_pick_goal()
        steps_note = ""
        if self.goal and not self.plan:
            self._split_goal()
        if self.plan:
            done = self.plan[:self.plan_at]
            steps_note = "这次目标的步骤：%s（已经走到第 %d 步）\n" % (
                " → ".join(self.plan), min(self.plan_at, len(self.plan)))
        if self.goal:
            if self.todo_id:
                goal_line = ("你自己从房间待办里领的 #%d：「%s」。\n%s"
                             "还没做完就把这件事往前推一步；真做完了回 done（会划掉这条待办）；"
                             "电脑上做不了就回 todo_skip 并写原因。\n\n"
                             % (self.todo_id, self.goal, steps_note))
            else:
                goal_line = ("老大这次给你的目标：「%s」。\n%s"
                             "还没做完就把这件事往前推一步；做完了就回 done。\n\n"
                             % (self.goal, steps_note))
        else:
            goal_line = ""
        try:
            if self._procs is None:
                import her_procedures as HP
                self._procs = HP.Procedures()
            plist = self._procs.list()[:20]
        except Exception:  # noqa: BLE001
            plist = []
        procs = ""
        if plist:
            procs = "你以前学会的流程（能直接重放，不花脑子）：\n" + "\n".join(
                "- %s（%s）" % (x["name"], x["category"]) for x in plist)
        _loops = self._loops_note()
        todo_line = self._todo_line()
        prompt = PROMPT.format(now=time.strftime("%H:%M"), apps=apps, urls=urls,
                               files=files, recent=recent, goal_line=goal_line,
                               procs=procs, room_doc=ROOM_ACTION_DOC, todo_line=todo_line)
        body = {"model": (self.cfg.get("model") or "deepseek-flash"),
                "stream": False, "max_tokens": 800, "temperature": 0.9,
                "messages": [{"role": "user", "content": prompt}]}
        try:
            data = self.gateway.post_once(body)
        except Exception as exc:  # noqa: BLE001
            log.info("自己玩：问模型失败：%s", exc)
            return {}
        txt = ""
        try:
            txt = ((data.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
        except Exception:  # noqa: BLE001
            txt = ""
        return _parse_json(txt)

    # ---------- 执行（全在这里卡权限） ----------

    FYB_CHEAT = """canvas 900x700
bg #FBF7EC
hand preset=pencil seed=7
let 墨 = #3B342B
curve [100,200 300,180 500,200] w=7 stroke=$墨 tex=paper taper=0.5
poly [200,300 400,300 400,460] fill=#C0472B
circle 350,260,40 fill=#2F6FD0
hatch ref=身体 angle=45 spacing=8 w=2 color=#8A6440
"""
    FYB_TIP = ("可用：canvas WxH、bg 颜色、hand preset=pencil seed=N、"
               "curve [x,y x,y ...] w=粗细 stroke=#颜色 tex=paper taper=0.5、"
               "poly [x,y x,y ...] fill=#颜色、circle cx,cy,r fill=#颜色、"
               "rect x,y,w,h fill=#颜色、line x1,y1,x2,y2 stroke=#颜色 w=3、"
               "hatch ref=形状名 angle=45 spacing=9 w=2 color=#颜色、"
               "grad circle cx,cy,r from=#颜色 to=#颜色00、blur 图元名 r=6。")

    def _draw_hist_path(self) -> str:
        d = self._draw_dir()
        return os.path.join(d, "画史.jsonl")

    def _draw_last(self, topic: str) -> dict:
        """这个题材上次画成什么样。"""
        out = {}
        try:
            with open(self._draw_hist_path(), "r", encoding="utf-8") as f:
                for line in f:
                    try:
                        j = json.loads(line)
                    except ValueError:
                        continue
                    if j.get("topic") == topic:
                        out = j
        except OSError:
            pass
        return out

    def _draw_remember(self, entry: dict) -> None:
        try:
            with open(self._draw_hist_path(), "a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except OSError:
            pass

    def _draw_scene_prompt(self, what: str, last: dict) -> str:
        p = ("用 fyb 画板画「%s」。**只回场景源码**，不要解释、不要代码块标记。\n\n"
             "语法（一行一条命令）：\n%s\n\n%s\n\n"
             "要求：canvas 900x700，主体占画面 2/3、居中；"
             "至少 6 个图元，要有颜色、有明暗（hatch 或 grad）、"
             "可以加点环境（地面、水波、气泡）。"
             % (what, self.FYB_CHEAT, self.FYB_TIP))
        if last.get("scene_text"):
            p += ("\n\n你上一次画「%s」用的是这个场景：\n%s\n"
                  % (what, str(last["scene_text"])[:900]))
            if last.get("critique"):
                p += "上次你自己觉得还能更好：%s\n" % str(last["critique"])[:120]
            p += ("这次**换一个画法**：角度、构图、数量或者配色换个样子，"
                  "别和上次画成一模一样；但要画得更像、更好看（线条更顺、细节更足）。"
                  "输出完整场景。")
        return p

    def _loops_note(self) -> str:
        """从生活桥拉「该提一句的事」（到期的开放环）。"""
        try:
            req = urllib.request.Request("http://127.0.0.1:9889/memory/loops")
            with urllib.request.urlopen(req, timeout=1.5) as r:
                data = json.loads(r.read().decode("utf-8", "replace"))
            due = data.get("due") or []
            if not due:
                return ""
            lines = ["老大提过但还没办的事（你要是想起来了，可以主动提一句）："]
            for x in due[:3]:
                od = float(x.get("overdue_days") or 0)
                when = ("过期 %.0f 天" % od) if od >= 1 else "今天到期"
                lines.append("- %s（%s）" % (x.get("text", ""), when))
            return "\n".join(lines)
        except Exception:  # noqa: BLE001
            return ""

    def _say_scene(self, prompt: str) -> str:
        """让模型写一整段场景（给足 token，不然会被截断）。"""
        body = {"model": (self.cfg.get("model") or "deepseek-flash"),
                "stream": False, "max_tokens": 1000, "temperature": 0.85,
                "messages": [{"role": "user", "content": prompt}]}
        try:
            data = self.gateway.post_once(body)
            return (((data.get("choices") or [{}])[0].get("message") or {})
                    .get("content") or "")
        except Exception as exc:  # noqa: BLE001
            log.info("自己玩：写场景失败：%s", exc)
            return ""

    def _draw_critique(self, png: str) -> str:
        """看一眼自己画的图，说一句下次怎么改。"""
        try:
            import her_draw
            data = her_draw._describe_media if False else None
        except Exception:  # noqa: BLE001
            pass
        try:
            import base64 as _b64
            with open(png, "rb") as f:
                b64 = _b64.b64encode(f.read()).decode()
            import urllib.request as _ur
            body = json.dumps({
                "model": (self.cfg.get("model") or "deepseek-flash"),
                "stream": False, "max_tokens": 120, "temperature": 0.7,
                "messages": [{"role": "user", "content": [
                    {"type": "text", "text": "这是你自己刚画的一张画。用一句话说："
                                             "哪里画得不够好、下次怎么改（20 字以内）。"},
                    {"type": "image_url",
                     "image_url": {"url": "data:image/png;base64," + b64}},
                ]}],
            }).encode()
            req = _ur.Request("http://127.0.0.1:9888/v1/chat/completions", data=body,
                              headers={"Content-Type": "application/json"})
            with _ur.urlopen(req, timeout=45) as r:
                d = json.loads(r.read().decode("utf-8", "replace"))
            txt = ((d.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
            return " ".join(str(txt).split())[:100]
        except Exception as exc:  # noqa: BLE001
            log.info("自己玩：自评失败：%s", exc)
            return ""

    def _do_draw_fyb(self, what: str) -> str:
        """用 fyb 画：越画越好（上次的场景 + 上次的自评都会带上）。"""
        try:
            import her_draw
        except Exception:  # noqa: BLE001
            return ""
        if not her_draw.fyb_available():
            return ""
        last = self._draw_last(what)
        tries = int(last.get("tries") or 0) + 1
        prompt = self._draw_scene_prompt(what, last)
        scene = self._say_scene(prompt)
        if not scene or "canvas" not in scene:
            # 让模型重写一次，仍不行就交回老路
            scene = self._say_scene(prompt + "\n（必须从 canvas 那行开始，只回源码）")
        scene = str(scene or "").strip()
        if scene.startswith("```"):
            scene = scene.strip("`")
            if scene.lower().startswith("fyb"):
                scene = scene[3:]
        i = scene.find("canvas")
        if i > 0:
            scene = scene[i:]
        if "canvas" not in scene:
            return ""
        out_dir = os.path.join(self.home, "画")
        os.makedirs(out_dir, exist_ok=True)
        name = "画_%s_%s.png" % (str(what)[:8], time.strftime("%m%d_%H%M%S"))
        out = os.path.join(out_dir, name)
        # 场景：同一个题材一个主稿，旧版留档
        master = os.path.join(self._draw_dir(), "%s.fyb" % str(what)[:12])
        if os.path.exists(master):
            try:
                with open(master, "r", encoding="utf-8") as f:
                    old_txt = f.read()
                with open(master + ".v%d" % tries, "w", encoding="utf-8") as f:
                    f.write(old_txt)
            except OSError:
                pass
        try:
            if "seed=" in scene:
                scene = re.sub(r"seed=\d+", "seed=%d" % random.randint(1, 9999), scene)
            else:
                scene = scene.replace("hand preset=pencil",
                                      "hand preset=pencil seed=%d" % random.randint(1, 9999), 1)
        except Exception:  # noqa: BLE001
            pass
        r = her_draw.fyb_render(scene, out, anim=False, scale=2, keep_scene=master)
        if not r.get("ok"):
            log.info("自己玩：fyb 画失败：%s", str(r.get("error"))[:120])
            return ""
        crit = self._draw_critique(out)
        self._draw_remember({"at": time.strftime("%m-%d %H:%M:%S"), "topic": what,
                             "scene": master, "scene_text": scene[:1800],
                             "png": name, "tries": tries, "critique": crit})
        self._record("draw", {"what": what, "path": out, "tries": tries,
                              "critique": crit})
        if tries > 1:
            return "我把「%s」又画了一遍（第 %d 次），这回好点了。%s" % (
                what, tries, ("下次想改：" + crit) if crit else "")
        return "我画了张「%s」，画完啦。%s" % (what, ("感觉：" + crit) if crit else "")

    def _do_draw(self, what: str) -> str:
        """画一张：会画就用老画法（越画越细），不会就学一个新的，画完自己存档。"""
        what = str(what or "一条小鱼").strip()[:20]
        line = self._do_draw_fyb(what)
        if line:
            return line
        try:
            import her_draw
        except Exception:  # noqa: BLE001
            return ""
        skills = self._draw_skills()
        name = what
        strokes = None
        # 1) 有没有现成的画法（按名字/描述模糊匹配）
        for k, spec in skills.items():
            if k in what or what in k or (spec.get("desc") and spec["desc"][:4] in what):
                name, strokes = k, spec.get("strokes")
                break
        # 2) 没有就现学一个
        learned = False
        if not strokes:
            strokes = self._ask_draw_spec(what)
            learned = bool(strokes)
        r = {}
        try:
            if strokes:
                rng = __import__("random").Random()
                lvl = int((skills.get(name) or {}).get("level") or 1)
                # 每次都不一样，等级越高细节越多
                varied = her_draw.vary_strokes(strokes, rng)
                varied = her_draw.decorate(varied, lvl, rng)
                varied = varied + her_draw.shade(varied, lvl)   # 等级够了就上色
                r = her_draw.draw_strokes(varied)
            if not r.get("ok"):
                r = her_draw.draw(what)          # 兜底：画内置形状
        except Exception as exc:  # noqa: BLE001
            log.info("自己玩：画图出错：%s", exc)
            return "我想画画，可是没画成。"
        if not r.get("ok"):
            return "画图没弄成：%s" % str(r.get("error") or "")[:30]
        # 3) 学到的存下来；老画法练熟（会自己加细节）
        if learned and strokes:
            self._save_skill(what, strokes, what)
            self._record("draw", {"what": what, "path": r.get("path") or "",
                                  "learned": True})
            return "我学会画「%s」了，画好存起来了。" % what
        if strokes:
            lv = self._bump_skill(name)
            self._record("draw", {"what": name, "path": r.get("path") or "", "level": lv})
            if lv > 1:
                return "我又练了练画「%s」，这次细节多了一点。" % name
            self._record("draw", {"what": what, "path": r.get("path") or ""})
            return "我画了个%s，画完啦。" % what
        self._record("draw", {"what": what, "path": r.get("path") or ""})
        return "我画了个%s，画完啦。" % what

    def _do_open(self, app: str) -> str:
        key = app.strip()
        if not key:
            return ""
        target = self.allow_open.get(key)
        if not target:
            # 允许大小写/包含匹配，但必须命中白名单里的某一项
            for k, v in self.allow_open.items():
                if key.lower() in k.lower() or k.lower() in key.lower():
                    target = v
                    break
        if not target:
            log.info("自己玩：想开「%s」，不在白名单，拦住", key)
            return ""
        try:
            subprocess.Popen(target, shell=False)   # noqa: S603
        except Exception as exc:  # noqa: BLE001
            log.info("自己玩：打开 %s 失败：%s", target, exc)
            return ""
        return "我打开%s看看。" % key

    def _do_url(self, url: str) -> str:
        u = url.strip()
        if not u or not (u.startswith("http://") or u.startswith("https://")):
            return ""
        if not any(u.startswith(p) for p in self.allow_url):
            log.info("自己玩：想开网页 %s，不在白名单，拦住", u[:60])
            return ""
        try:
            if self._browser is None:
                import her_browser as HB
                self._browser = HB.HerBrowser()
            title = self._browser.open(u)
            return "我去看看网页。" + ("（%s）" % title[:20] if title else "")
        except Exception as exc:  # noqa: BLE001
            log.info("自己玩：开网页失败（退回系统浏览器）：%s", exc)
            try:
                os.startfile(u)      # noqa: S606
            except Exception:  # noqa: BLE001
                return ""
            return "我去看看网页。"

    def _do_write(self, name: str, text: str) -> str:
        text = str(text or "").strip()[:2000]
        if not text:
            return ""
        try:
            # 旧动作保留：往房间里的文件续写；路径规则/防越界/禁扩展名都走 RoomFS
            rel = str(name or "").strip() or "随笔.txt"
            self.room.write(rel, text + "\n", append=True)
        except roomfs.RoomError as exc:
            log.info("自己玩：写字没写成：%s", exc)
            return ""
        return "我在自己房间的「%s」里记了点东西。" % rel

    def _narrate(self, text: str) -> None:
        try:
            self.gateway.bubble.show(text, 4200)
        except Exception:  # noqa: BLE001
            pass
        try:
            self.gateway.speech.say(text, tag="mode", queue_if_busy=True)
        except Exception:  # noqa: BLE001
            pass

    def _journal(self, act: str, plan: dict, text: str) -> None:
        try:
            with open(os.path.join(self.state_dir, "_她做过什么.jsonl"), "a",
                      encoding="utf-8") as f:
                f.write(json.dumps({"at": time.strftime("%m-%d %H:%M:%S"), "act": act,
                                    "plan": plan, "said": text},
                                   ensure_ascii=False) + "\n")
        except OSError:
            pass


def _parse_json(txt: str) -> dict:
    """从模型回复里抠出第一个 JSON 对象。"""
    s = str(txt or "")
    i = s.find("{")
    while i >= 0:
        depth = 0
        for j in range(i, len(s)):
            if s[j] == "{":
                depth += 1
            elif s[j] == "}":
                depth -= 1
                if depth == 0:
                    try:
                        obj = json.loads(s[i:j + 1])
                    except ValueError:
                        break
                    return obj if isinstance(obj, dict) else {}
        i = s.find("{", i + 1)
    return {}
