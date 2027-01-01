# -*- coding: utf-8 -*-
"""开场问候的纯逻辑：从 open_greetings.json 选一个动画/条目。

语音条目绑着预存 wav；运行时只选已经存在的音频，不在开场现场调 TTS。
动画用洗牌袋：一轮里每个可用变体各出现一次，顺序随机，跨轮也不会连着重复。
"""
from __future__ import annotations

import json
import random
from pathlib import Path


def load_catalog(base_dir):
    p = Path(base_dir) / "open_greetings.json"
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(d, dict):
            return d
    except Exception:  # noqa: BLE001
        pass
    return {"animations": [], "voices": []}


def slot_for(now, gap):
    """gap = 距上次见到她的秒数；0/未知不算久别。时段同老规则。"""
    if float(gap or 0.0) >= 3 * 86400.0:
        return "away"
    hour = int(__import__("time").localtime(now).tm_hour)
    if 5 <= hour < 11:
        return "morning"
    if 11 <= hour < 13:
        return "noon"
    if 13 <= hour < 18:
        return "afternoon"
    if 18 <= hour < 23:
        return "evening"
    return "late"


def choose_voice(catalog, slot, base_dir, recent=None, rng=None):
    """返回 (voice_entry_or_None, new_recent)。只挑 wav 已存在且>1KB 的条目。"""
    rng = rng or random
    recent = list(recent or [])
    valid = []
    for v in catalog.get("voices") or []:
        if not isinstance(v, dict) or v.get("slot") != slot:
            continue
        rel = str(v.get("file") or "")
        if not rel or not v.get("text"):
            continue
        path = Path(base_dir) / rel
        try:
            if path.is_file() and path.stat().st_size > 1024:
                valid.append(v)
        except OSError:
            pass
    if not valid:
        return None, recent[-2:]
    # 最近两次在这个时段说过的先避开；如果种类很少，就只在没说过的那部分里挑。
    fresh = [v for v in valid if str(v.get("id") or v.get("text")) not in recent]
    pick = rng.choice(fresh or valid)
    key = str(pick.get("id") or pick.get("text"))
    new_recent = [x for x in recent if x != key] + [key]
    return pick, new_recent[-2:]


def choose_animation(animations, available, last="", bag=None, rng=None):
    """返回 (name, new_bag)。available 是当前实际找得到的动作名集合。

    洗牌袋一轮把每个可用动作都演一遍再重洗；重洗后若第一个碰巧是上一轮最后一个，
    和另一个位置交换，保证跨轮也不连续重复。
    """
    rng = rng or random
    avail = [a for a in animations if a in set(available)]
    if not avail:
        return None, []
    bag = [x for x in (bag or []) if x in avail]
    if not bag:
        bag = list(avail)
        rng.shuffle(bag)
        if len(bag) > 1 and bag[0] == last:
            j = next((i for i in range(1, len(bag)) if bag[i] != last), None)
            if j is not None:
                bag[0], bag[j] = bag[j], bag[0]
    name = bag.pop(0)
    return name, bag
