# -*- coding: utf-8 -*-
"""陪伴记忆：每天一篇日记，写进共用的记忆信箱（9889）。

只做一件事：23:30 之后，把今天的对话/识屏压成 3~5 句日记，写进记忆中枢；
第二天她生成碎碎念时能带上“昨天你们干了什么”。不碰关系阶段/生活模拟。
"""
from __future__ import annotations

import json
import logging
import os
import sys
import threading
import time
import urllib.request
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


class DiaryKeeper(threading.Thread):
    def __init__(self, cfg: dict, gateway):
        super().__init__(name="diary-keeper", daemon=True)
        conf = cfg.get("diary") or {}
        self.cfg = cfg
        self.gateway = gateway
        self.enabled = bool(conf.get("enabled", False))
        self.hour = max(0, min(23, int(conf.get("hour", 23))))
        self.minute = max(0, min(59, int(conf.get("minute", 30))))
        self.min_rows = max(3, int(conf.get("min_rows", 5)))
        self.state_path = os.path.join(APP_DIR, "companion_state.json")
        self.last_text = ""
        self.last_date = ""
        self._load()

    def _load(self) -> None:
        try:
            with open(self.state_path, "r", encoding="utf-8-sig") as f:
                data = json.load(f)
            self.last_date = str(data.get("diary_date") or "")
            self.last_text = str(data.get("diary_text") or "")
        except Exception:
            pass

    def _save(self) -> None:
        try:
            with open(self.state_path, "w", encoding="utf-8") as f:
                json.dump({"diary_date": self.last_date, "diary_text": self.last_text},
                          f, ensure_ascii=False)
        except OSError:
            pass

    def run(self) -> None:
        if not self.enabled:
            return
        time.sleep(20)
        while True:
            try:
                self._tick()
            except Exception as exc:  # noqa: BLE001
                log.info("日记检查失败：%s", exc)
            time.sleep(60)

    def _tick(self) -> None:
        now = time.time()
        now_dt = datetime.now()
        today = now_dt.date()
        today_at = now_dt.replace(hour=self.hour, minute=self.minute,
                                  second=0, microsecond=0)
        if now >= today_at.timestamp():
            if self.last_date >= today.isoformat():
                return
            day = today
        else:
            # 23:00 之前：如果昨天没写，开机后补写昨天
            yesterday = today - timedelta(days=1)
            if self.last_date >= yesterday.isoformat():
                return
            day = yesterday
        rows = self._day_rows(day)
        if len(rows) < self.min_rows:
            log.info("日记：%s 只有 %d 条记录，先不写", day, len(rows))
            return
        text = self._summarize(rows, day)
        if not text:
            return
        if not self._write_memory(text, day.isoformat()):
            return
        self.last_date = day.isoformat()
        self.last_text = text
        self._save()
        log.info("日记已写（%s）：%s", day, text[:60])
        try:
            if LIFE_MEMORY is not None:
                LIFE_MEMORY.record_activity(
                    "diary", "写了%s的日记：%s" % (day.isoformat(), text[:180]),
                    detail=text[:800], channel="companion", source="self", importance=0.5)
        except Exception:  # noqa: BLE001
            pass

    def _day_rows(self, day) -> list[dict]:
        path = str(self.cfg.get("ledger_path") or "")
        if not os.path.isabs(path):
            path = os.path.join(APP_DIR, path)
        start = datetime(day.year, day.month, day.day).timestamp()
        end = start + 86400
        out = []
        try:
            with open(path, "r", encoding="utf-8") as f:
                for line in f:
                    try:
                        row = json.loads(line)
                    except ValueError:
                        continue
                    epoch = int(row.get("epoch") or 0)
                    if epoch < start or epoch >= end:
                        continue
                    if not str(row.get("assistant") or "").strip():
                        continue
                    out.append(row)
        except OSError:
            return []
        return out[-150:]

    def _summarize(self, rows: list[dict], day=None) -> str:
        bits = []
        for r in rows:
            u = str(r.get("user") or "").strip().replace("\n", " ")[:120]
            a = str(r.get("assistant") or "").strip().replace("\n", " ")[:160]
            sc = str(r.get("scenario") or "")
            bits.append("【%s】老大：%s｜我：%s" % (sc, u, a))
        info = "\n".join(bits)
        label = day.isoformat() if day is not None else "今天"
        body = {
            "model": self.cfg.get("model") or "deepseek-flash",
            "stream": False,
            "max_tokens": 220,
            "temperature": 0.7,
            "messages": [
                {"role": "system",
                 "content": "你在帮她写 %s 的日记。只根据下面记录，用 3~5 句中文写"
                            "「那天老大做了什么、我陪他做了什么」；只写真实发生的事，"
                            "不编、不推测、不写建议；100~200 字，像日记，不要分点。" % label},
                {"role": "user", "content": info},
            ],
        }
        try:
            data = self.gateway.post_once(body)
            text = ((data.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
            return str(text).strip()[:400]
        except Exception as exc:  # noqa: BLE001
            log.info("日记总结失败：%s", exc)
            return ""

    def _write_memory(self, text: str, day: str) -> bool:
        base = str(self.cfg.get("memory_inbox_url") or "")
        if base.endswith("/pet/inbox"):
            base = base[: -len("/pet/inbox")]
        if not base:
            return False
        payload = {
            "content": text,
            "source": "paopao_pet",
            "memory_type": "diary",
            "visibility": "private_pair",
            "importance": 0.7,
            "tags": ["日记"],
            "occurred_at": day + "T23:00:00",
        }
        try:
            req = urllib.request.Request(
                base.rstrip("/") + "/memory/remember",
                data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                headers={"Content-Type": "application/json; charset=utf-8"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode("utf-8", "replace"))
            if data.get("ok") is False:
                log.info("日记没写进记忆：%s", str(data)[:100])
                return False
            return True
        except Exception as exc:  # noqa: BLE001
            log.info("日记写记忆失败：%s", str(exc)[:80])
            return False
