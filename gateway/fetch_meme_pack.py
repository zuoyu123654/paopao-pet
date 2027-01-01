# -*- coding: utf-8 -*-
"""下载 AstrBot 的表情包（按它那套 pack 协议），存到 她的房间/表情包/<包名>/<分类>/。

用法：python fetch_meme_pack.py            # 默认下 DeepSeek 二创那套
      python fetch_meme_pack.py <repo> <ref> <本地文件夹名>
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.request

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) paopao-pet"
BASE = os.path.dirname(os.path.abspath(__file__))
from roomfs import ROOM_DIR
ROOT = os.path.join(ROOM_DIR, "表情包")

DEFAULT = ("anka-afk/deepseek-fanart-meme-pack", "v1.0.0", "deepseek-fanart")


def _get(url: str, binary: bool = False, timeout: int = 30):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read()
    return raw if binary else json.loads(raw.decode("utf-8", "replace"))


def fetch(repo: str, ref: str, folder: str) -> dict:
    print("[pack] %s@%s -> %s" % (repo, ref, folder))
    manifest = _get("https://raw.githubusercontent.com/%s/%s/manifest.json" % (repo, ref))
    cats = manifest.get("categories") or {}
    print("[pack] %s：%d 个分类" % (manifest.get("name"), len(cats)))

    tree = _get("https://api.github.com/repos/%s/git/trees/%s?recursive=1" % (repo, ref))
    files = [x["path"] for x in (tree.get("tree") or [])
             if x.get("type") == "blob" and x["path"].startswith("memes/")]
    print("[pack] 图片 %d 张" % len(files))

    dest = os.path.join(ROOT, folder)
    got, failed = 0, 0
    for i, path in enumerate(files, 1):
        # memes/<分类>/<文件名>
        parts = path.split("/")
        cat = parts[1] if len(parts) > 2 else "other"
        name = parts[-1]
        outdir = os.path.join(dest, cat)
        os.makedirs(outdir, exist_ok=True)
        out = os.path.join(outdir, name)
        if os.path.exists(out) and os.path.getsize(out) > 0:
            got += 1
            continue
        url = "https://raw.githubusercontent.com/%s/%s/%s" % (repo, ref, path)
        try:
            raw = _get(url, binary=True, timeout=60)
            with open(out, "wb") as f:
                f.write(raw)
            got += 1
        except Exception as exc:  # noqa: BLE001
            failed += 1
            print("[pack] 失败 %s：%s" % (path, exc))
        if i % 20 == 0:
            print("[pack] %d/%d（成功 %d 失败 %d）" % (i, len(files), got, failed))
        time.sleep(0.05)

    meta = {"id": manifest.get("id") or folder, "name": manifest.get("name") or folder,
            "version": manifest.get("version"), "author": manifest.get("author"),
            "license": manifest.get("license"), "categories": cats,
            "count": got, "at": time.strftime("%Y-%m-%d %H:%M")}
    os.makedirs(dest, exist_ok=True)
    with open(os.path.join(dest, "pack.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=1)
    print("[pack] 完成：%d 张，失败 %d，落在 %s" % (got, failed, dest))
    return meta


if __name__ == "__main__":
    args = sys.argv[1:]
    repo, ref, folder = (args + list(DEFAULT))[:3] if args else DEFAULT
    fetch(repo, ref, folder)
