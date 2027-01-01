# -*- coding: utf-8 -*-
"""她的事实日志：计划了什么、真的播了什么、被打断/失败，分开记（2026-11-28）。

学的是 so1lab/so1_dafeiyu 的「连续经历与共同事实」：被问「你刚才在干什么」时，
**直接拿确认过的事实答**，不让模型瞎编。存 `file_inbox/experiences.jsonl`，
一行一条，最多两千条，重启后接着读。
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
from datetime import datetime

try:
    _MEMORY_DIR = r"D:\app1\paopao_memory"
    if _MEMORY_DIR not in sys.path:
        sys.path.insert(0, _MEMORY_DIR)
    import hub as LIFE_MEMORY
except Exception:  # noqa: BLE001
    LIFE_MEMORY = None

BASE = os.path.dirname(os.path.abspath(__file__))
_DIR = os.path.join(BASE, "file_inbox")
PATH = os.path.join(_DIR, "experiences.jsonl")
MAX_LINES = 2000
_lock = threading.Lock()


def _now_hms() -> str:
    return datetime.now().strftime("%H:%M:%S")


def log(kind: str, what: str = "", detail: str = "", **extra) -> None:
    """记一条事实。kind 建议：task_start / task_end / action / interrupted / fed / desk。"""
    rec = {
        "ts": round(time.time(), 3),
        "at": datetime.now().isoformat(timespec="seconds"),
        "kind": str(kind)[:24],
        "what": str(what)[:160],
        "detail": str(detail)[:400],
    }
    for key, val in extra.items():
        if val is not None:
            try:
                json.dumps(val)          # 只存能序列化的
                rec[str(key)[:24]] = val
            except (TypeError, ValueError):
                rec[str(key)[:24]] = str(val)[:120]
    with _lock:
        try:
            os.makedirs(_DIR, exist_ok=True)
            with open(PATH, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            _trim_locked()
        except OSError:
            pass
        _mirror_to_memory(rec)


def _mirror_to_memory(rec: dict) -> None:
    """旧的事实日志照旧写；顺手投进统一经历流，让聊天知道她刚做完什么。"""
    if LIFE_MEMORY is None:
        return
    try:
        kind = str(rec.get("kind") or "")
        what = str(rec.get("what") or "")
        detail = str(rec.get("detail") or "")
        importance = 0.5
        if kind in ("task_start", "task_end"):
            # click 有精确的“点到了/没找着”事件；feed/desk 后面有具体收件/桌面事件，避免重复刷屏。
            if not what.startswith("task:"):
                return
            summary = ("开始：" if kind == "task_start" else "任务卡结束：") + (detail or what[5:])
            importance = 0.55
        elif kind == "fed":
            summary = "收下了「%s」" % (what or "东西")
            detail = detail or ""
            importance = 0.5
        elif kind == "desk":
            summary = "看了桌面：「%s」" % (what or "桌面上的东西")
            importance = 0.35
        elif kind == "interrupted":
            summary = "被打断：%s" % (detail or what or "被中止")
            importance = 0.45
        elif kind == "fail":
            summary = "没做成：%s" % (what or detail or "一件事")
            importance = 0.48
        elif kind == "action":
            summary = "做了个动作：%s" % (what or detail or "动作")
            importance = 0.42
        else:
            return
        LIFE_MEMORY.record_activity(kind, summary, detail=detail, channel="pet", source="self",
                                    importance=importance, refs={"what": what})
    except Exception:  # noqa: BLE001
        pass


def _trim_locked() -> None:
    try:
        if os.path.getsize(PATH) < 1_500_000:
            return
        with open(PATH, "r", encoding="utf-8") as f:
            lines = f.readlines()[-MAX_LINES:]
        with open(PATH, "w", encoding="utf-8") as f:
            f.writelines(lines)
    except OSError:
        pass


def recent(n: int = 10, kinds: tuple[str, ...] = ()) -> list[dict]:
    out: list[dict] = []
    try:
        with open(PATH, "r", encoding="utf-8") as f:
            for line in f.readlines()[-600:]:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if kinds and rec.get("kind") not in kinds:
                    continue
                out.append(rec)
    except OSError:
        return []
    return out[-max(1, int(n)):]


_KIND_CN = {
    "task_start": "开始",
    "task_end": "做完",
    "action": "做了个动作",
    "interrupted": "被打断",
    "fed": "收下文件",
    "desk": "看桌面",
    "fail": "没做成",
}


def summary(n: int = 4) -> str:
    """一句人话：「收下了清单.md，之前去点了取消」。"""
    recs = recent(n, kinds=("task_start", "task_end", "action", "fed", "desk",
                            "interrupted", "fail"))
    if not recs:
        return "刚才就待着，什么都没干。"
    bits = []
    for rec in recs:
        what = str(rec.get("what") or "")
        detail = str(rec.get("detail") or "")
        kind = str(rec.get("kind") or "")
        if ":" in what and what.split(":", 1)[0] in ("task", "click", "feed", "desk"):
            what = ""
        if kind == "action":
            continue                       # 随机小动作不往这句里塞
        if kind == "fed":
            bits.append("收下了「%s」" % (what or "东西"))
        elif kind == "desk":
            bits.append("看了看「%s」" % (what or "桌面"))
        elif kind == "interrupted":
            bits.append("被打断了一下")
        elif kind == "fail":
            bits.append("有件事没做成")
        elif kind == "task_start":
            # what 很多时候是内部令牌（feed/click/desk），有中文才当人话用
            if not any("\u4e00" <= ch <= "\u9fff" for ch in what):
                what = ""
            bits.append(what or detail or "忙了会儿")
    if not bits:
        return "刚才就待着，什么都没干。"
    out = []
    for b in bits[-3:]:
        if not out or out[-1] != b:
            out.append(b)
    return "，".join(out) + "。"
