# -*- coding: utf-8 -*-
"""提醒/约定：说「提醒我 明天 9 点交表」就记下来，到点用她的声音提醒。

只做本地 JSON，一行一条；不依赖模型。解析不出来的时间会追问一次。
"""
from __future__ import annotations

import json
import logging
import os
import random
import re
import sys
import threading
import time
from datetime import datetime, timedelta

log = logging.getLogger("petgw")
APP_DIR = os.path.dirname(os.path.abspath(__file__))
try:
    _MEMORY_DIR = os.environ.get("PAOPAO_MEMORY_DIR") or os.path.abspath(
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "memory"))
    if _MEMORY_DIR not in sys.path:
        sys.path.insert(0, _MEMORY_DIR)
    import hub as LIFE_MEMORY
except Exception:  # noqa: BLE001
    LIFE_MEMORY = None


class ReminderBook(threading.Thread):
    def __init__(self, cfg: dict, gateway):
        super().__init__(name="reminders", daemon=True)
        self.cfg = cfg
        self.gateway = gateway
        self.path = os.path.join(APP_DIR, "reminders.json")
        self.lock = threading.Lock()
        self.items: list[dict] = []
        self.pending = ""          # 等用户补时间的提醒内容
        self._load()

    def _load(self) -> None:
        try:
            with open(self.path, "r", encoding="utf-8-sig") as f:
                data = json.load(f)
            if isinstance(data, list):
                self.items = [x for x in data if isinstance(x, dict)]
        except Exception:
            self.items = []

    def _save(self) -> None:
        try:
            with open(self.path, "w", encoding="utf-8") as f:
                json.dump(self.items[-80:], f, ensure_ascii=False, indent=1)
        except OSError:
            pass

    def _remember(self, summary: str, due: float = 0.0, importance: float = 0.5) -> None:
        try:
            if LIFE_MEMORY is not None and summary:
                LIFE_MEMORY.record_activity(
                    "reminder", summary, channel="reminder", source="self",
                    importance=importance, refs={"due": due})
        except Exception:  # noqa: BLE001
            pass

    def run(self) -> None:
        while True:
            try:
                self._tick()
            except Exception as exc:  # noqa: BLE001
                log.info("提醒检查失败：%s", exc)
            time.sleep(15)

    def _tick(self) -> None:
        now = time.time()
        due = []
        with self.lock:
            keep = []
            for it in self.items:
                if float(it.get("due") or 0) <= now and not it.get("done"):
                    due.append(it)
                else:
                    keep.append(it)
            self.items = keep
        for it in due:
            text = str(it.get("text") or "")
            if text:
                line = self._due_line(text)
                try:
                    self.gateway.speech.say(line, tag="care", bubble_ms=8000)
                except Exception as exc:  # noqa: BLE001
                    log.info("提醒没说出来：%s", exc)
                log.info("提醒到点：%s → %s", text, line)
                self._remember("提醒到点了：%s" % text, float(it.get("due") or 0), 0.55)
        if due:
            self._save()

    # ------------------------------------------------------------ 解析
    def _due_line(self, text: str) -> str:
        """到点那句：先用模型说一句，失败再用几条不机械的兜底。"""
        body = {
            "model": self.cfg.get("model") or "deepseek-flash",
            "stream": False,
            "max_tokens": 80,
            "temperature": 0.8,
            "messages": [
                {"role": "system",
                 "content": "你是桌宠「泡泡」。现在到点提醒老大一件事：用一句 15~30 字的中文"
                            "口语说出来，像人提醒，不要用「提醒你」开头，不要解释、不要问。"},
                {"role": "user", "content": "要提醒的事：%s" % text},
            ],
        }
        try:
            data = self.gateway.post_once(body)
            line = ((data.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
            line = str(line).strip().strip("「」\"'。 ")
            if line:
                return line
        except Exception:
            pass
        return random.choice([
            "老大，%s，别忘了。" % text,
            "到点了——%s。" % text,
            "喂，%s，该动了。" % text,
        ])

    def _when_text(self, due: float) -> str:
        """把时间说成人话：明天早上九点 / 今天晚上十一点半，不念 11-26 09:00。"""
        dt = datetime.fromtimestamp(due)
        today = datetime.now().date()
        delta = (dt.date() - today).days
        if delta == 0:
            day = "今天"
        elif delta == 1:
            day = "明天"
        elif delta == 2:
            day = "后天"
        else:
            day = "%d月%d日" % (dt.month, dt.day)
        h = dt.hour
        if h < 6:
            period, hh = "凌晨", (12 if h == 0 else h)
        elif h < 9:
            period, hh = "早上", h
        elif h < 12:
            period, hh = "上午", h
        elif h < 14:
            period, hh = "中午", (h - 12 if h > 12 else 12)
        elif h < 18:
            period, hh = "下午", h - 12
        else:
            period, hh = "晚上", (h - 12 if h > 12 else 12)
        if dt.minute == 0:
            tail = ""
        elif dt.minute == 30:
            tail = "半"
        else:
            tail = "%d分" % dt.minute
        return "%s%s%d点%s" % (day, period, hh, tail)

    def _created_line(self, content: str, due: float) -> str:
        if due - time.time() < 300:
            return random.choice(["好，马上叫你：%s" % content, "行，%s，我盯着。" % content])
        when = self._when_text(due)
        return random.choice([
            "好，%s我叫你%s。" % (when, content),
            "记下了，%s叫你%s。" % (when, content),
            "行，%s叫你%s，跑不了。" % (when, content),
        ])

    def _parse_due(self, text: str) -> float:
        now = datetime.now()
        m = re.search(r"(\d+)\s*(分钟|分)\s*(?:后|以后)", text)
        if m:
            return time.time() + int(m.group(1)) * 60
        m = re.search(r"(\d+)\s*(小时|钟头)\s*(?:后|以后)", text)
        if m:
            return time.time() + int(m.group(1)) * 3600
        day = 0
        if "后天" in text:
            day = 2
        elif "明天" in text:
            day = 1
        m = re.search(r"(\d{1,2})\s*[点:：]\s*(半|\d{0,2})?", text)
        if not m:
            return 0.0
        hour = int(m.group(1))
        minute = 30 if m.group(2) == "半" else int(m.group(2) or 0)
        if ("下午" in text or "晚上" in text or "今晚" in text) and hour < 12:
            hour += 12
        hour = max(0, min(23, hour))
        minute = max(0, min(59, minute))
        due = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        due += timedelta(days=day)
        if due.timestamp() <= time.time() and day == 0:
            due += timedelta(days=1)
        return due.timestamp()

    def handle(self, text: str) -> str:
        t = str(text or "").strip()
        if not t:
            return ""
        # 补时间
        if self.pending:
            due = self._parse_due(t)
            if due:
                with self.lock:
                    self.items.append({"text": self.pending, "due": due,
                                       "created": time.time()})
                self._save()
                content, self.pending = self.pending, ""
                self._remember("老大让我记个提醒：%s（%s）" % (content, self._when_text(due)), due, 0.55)
                return self._created_line(content, due)
            return "几点？说「9点」「明天10点」都行。"
        # 看提醒
        if any(w in t for w in ("有什么提醒", "我的提醒", "待办", "提醒列表")):
            with self.lock:
                items = sorted(self.items, key=lambda x: float(x.get("due") or 0))
            if not items:
                return "现在没有提醒。"
            bits = []
            for it in items[:5]:
                bits.append("%s %s" % (
                    self._when_text(float(it.get("due") or 0)),
                    str(it.get("text") or "")))
            return "记着这些：" + "；".join(bits)
        # 取消
        if any(w in t for w in ("取消提醒", "不用提醒", "删掉提醒", "别提醒了")):
            with self.lock:
                if self.items:
                    it = self.items.pop()
                else:
                    it = None
            if it:
                self._save()
                self._remember("取消了提醒：%s" % str(it.get("text") or ""), float(it.get("due") or 0), 0.45)
                return "好，取消了：%s" % str(it.get("text") or "")
            return "现在没有提醒可取消。"
        # 新建
        if "提醒我" in t or "叫我" in t or "记得提醒" in t:
            body = t
            for w in ("记得提醒我", "提醒我", "叫我"):
                if w in body:
                    body = body.split(w, 1)[1].strip(" ：:，,")
                    break
            if not body:
                return "提醒你什么？"
            # 把时间词从内容里去掉：「9点交表」→「交表」
            body = re.sub(r"(今天|明天|后天|今晚|上午|下午|晚上)?\s*\d{1,2}\s*[点:：]\s*(半|\d{0,2})\s*(分)?", " ", body)
            body = re.sub(r"\d+\s*(分钟|分|小时|钟头)\s*(后|以后)?", " ", body)
            body = body.strip(" ，,。:：")
            if not body:
                return "提醒你什么？"
            due = self._parse_due(t)
            if not due:
                self.pending = body
                return "几点？说「9点」「明天10点」都行。"
            with self.lock:
                self.items.append({"text": body, "due": due, "created": time.time()})
            self._save()
            self._remember("老大让我记个提醒：%s（%s）" % (body, self._when_text(due)), due, 0.55)
            return self._created_line(body, due)
        return ""
