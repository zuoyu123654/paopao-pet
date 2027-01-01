#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""歌词区间人声门（2026-12-28）。

RVC 换声是从原唱干声复制唱法，原曲里没写进歌词表的哼唱、气声、反复 ad-lib 也会被一起换声。
这个模块按歌词行 [start, end] 生成一条平滑的增益包络：

    lyrics 开始前 PRE_PAD 秒淡入，歌词结束后 POST_PAD 秒淡出；
    歌词行之间的长空档（前奏、间奏、尾奏、没有歌词的哼唱）增益为 0。

只做“什么时候出声”，不改音高、不改每个字的唱法。prepare.py 会把人声（换声后）和和声
都用同一条包络压一遍；没人声的区间只剩伴奏，不再有原曲和声/哼唱漏出来。
找不到歌词（lines 少于 MIN_LINES）时完全不门，保持旧行为。
"""

from __future__ import annotations

import numpy as np

SR = 44100
PRE_PAD = 0.12       # 歌词开始前提前开多少秒（给起音/气口留位置）
POST_PAD = 0.35      # 歌词结束后多留多少秒（长音尾巴、换气）
FADE_IN = 0.03       # 0→1 淡入，避免“咔”一下
FADE_OUT = 0.08      # 1→0 淡出
MIN_LINES = 4        # 太少的歌词多半是没对上，不拿来门人声


def intervals(lines, duration: float) -> list[tuple[float, float]]:
    """把歌词行变成合并后的出声区间（已加前后留白、夹在 [0, duration] 内）。"""
    out: list[tuple[float, float]] = []
    for line in lines or []:
        if not isinstance(line, dict):
            continue
        try:
            s = float(line.get("start"))
            e = float(line.get("end"))
        except (TypeError, ValueError):
            continue
        if not (e > s):
            continue
        s = max(0.0, s - PRE_PAD)
        e = min(float(duration), e + POST_PAD)
        if e > s:
            out.append((s, e))
    out.sort()
    merged: list[tuple[float, float]] = []
    for s, e in out:
        if merged and s <= merged[-1][1] + 1e-6:
            merged[-1] = (merged[-1][0], max(merged[-1][1], e))
        else:
            merged.append((s, e))
    return merged


def envelope(n: int, sr: int, ivs: list[tuple[float, float]]) -> np.ndarray:
    """长度 n 的 0/1 增益包络，带淡入淡出。"""
    g = np.zeros(n, dtype=np.float32)
    if not n or not ivs:
        return g
    fin = max(1, int(round(FADE_IN * sr)))
    fout = max(1, int(round(FADE_OUT * sr)))
    for s, e in ivs:
        a = max(0, min(n, int(round(s * sr)) - fin))
        b = max(0, min(n, int(round(s * sr))))
        c = max(0, min(n, int(round(e * sr))))
        d = max(0, min(n, int(round(e * sr)) + fout))
        if b > a:
            g[a:b] = np.maximum(g[a:b], np.linspace(0.0, 1.0, b - a, endpoint=False, dtype=np.float32))
        if c > b:
            g[b:c] = 1.0
        if d > c:
            g[c:d] = np.maximum(g[c:d], np.linspace(1.0, 0.0, d - c, endpoint=False, dtype=np.float32))
    return g


def gate_array(audio: np.ndarray, sr: int, ivs: list[tuple[float, float]]) -> np.ndarray:
    """对数组（1D 或 2D）乘包络，返回新数组。"""
    x = np.asarray(audio, dtype=np.float32)
    n = len(x)
    g = envelope(n, sr, ivs)
    if x.ndim == 1:
        return x * g
    return x * g[:, None]


def apply_gate_file(path: str, lines, subtype: str | None = None) -> dict:
    """原地把音频文件里非歌词区间压成静音，返回统计。找不到可用歌词就原样不动。"""
    import soundfile as sf
    info = sf.info(path)
    x, sr = sf.read(path, dtype="float32", always_2d=True)
    n = len(x)
    dur = n / float(sr)
    ivs = intervals(lines, dur)
    usable = [ln for ln in (lines or []) if isinstance(ln, dict) and line_ok(ln)]
    if len(usable) < MIN_LINES or not ivs:
        return {"applied": False, "reason": "没有足够的歌词时间，不门", "lines": len(usable), "intervals": len(ivs)}
    y = x * envelope(n, sr, ivs)[:, None]
    sf.write(path, y, sr, subtype=subtype or info.subtype or "PCM_16")
    gated_sec = sum(max(0.0, min(dur, e) - max(0.0, s)) for s, e in ivs)
    return {"applied": True, "lines": len(usable), "intervals": len(ivs),
            "prePadSec": PRE_PAD, "postPadSec": POST_PAD, "fadeInSec": FADE_IN, "fadeOutSec": FADE_OUT,
            "gatedSec": round(dur - gated_sec, 2), "durationSec": round(dur, 2)}


def line_ok(line: dict) -> bool:
    try:
        return float(line.get("end")) > float(line.get("start"))
    except (TypeError, ValueError):
        return False
