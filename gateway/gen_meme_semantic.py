# -*- coding: utf-8 -*-
"""给表情包逐张生成中文描述（图片级语义），存进 表情包/语义.json。

跑法：python gen_meme_semantic.py        # 断点续跑，已经描述过的会跳过
"""
from __future__ import annotations

import json
import os
import sys
import time

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
import webgame_host as W  # noqa: E402
from roomfs import ROOM_DIR  # noqa: E402

D = os.path.join(ROOM_DIR, "表情包")
OUT = os.path.join(D, "语义.json")
PROMPT = ("这是表情包里的一张图。用一句中文说清它画的是什么、什么情绪/梗、"
          "适合在什么场合发；25~45 字，不要客套，只描述看到的。")


def main() -> None:
    g = W.Game.__new__(W.Game)
    sem = {}
    try:
        with open(OUT, "r", encoding="utf-8") as f:
            sem = json.load(f) or {}
    except (OSError, ValueError):
        sem = {}
    idx = g._emoji_index()
    cats = idx.get("_cats") or {}
    files = [f for f in os.listdir(D)
             if os.path.isfile(os.path.join(D, f)) and not f.endswith((".json", ".txt"))]
    todo = [f for f in sorted(files) if f not in sem]
    print("共 %d 张，待描述 %d 张" % (len(files), len(todo)))
    for i, fn in enumerate(todo, 1):
        path = os.path.join(D, fn)
        desc = g._describe_media(path, PROMPT)
        if desc:
            sem[fn] = {"cat": cats.get(fn, ""), "desc": desc}
            if i % 5 == 0 or i == len(todo):
                with open(OUT, "w", encoding="utf-8") as f:
                    json.dump(sem, f, ensure_ascii=False, indent=1)
                print("[%d/%d] %s -> %s" % (i, len(todo), fn[:24], desc[:30]))
        else:
            print("[%d/%d] 跳过 %s" % (i, len(todo), fn[:30]))
        time.sleep(0.2)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(sem, f, ensure_ascii=False, indent=1)
    print("完成，共 %d 条描述 -> %s" % (len(sem), OUT))


if __name__ == "__main__":
    main()
