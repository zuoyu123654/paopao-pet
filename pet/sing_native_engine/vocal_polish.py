#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""人声打磨（泡泡 · 空灵清晰版）：把 RVC 换声后的干声做一层轻量的均衡。

目标是把干声从“偏暗、偏厚、鼻音/箱声重”调得更通透：
  - 削掉 200Hz 附近的胸腔/闷声、~1kHz 和 ~1.5kHz 的箱音/鼻音；
  - 给 450Hz 一点温度，2.7kHz 一点存在感（咬字清楚但不刺）；
  - 4kHz 往上两段高频搁架把“空气感”提起来（原来 4–8kHz 比参考翻唱弱 6~12 dB）。
不加混响（2026-12-18 05:30 老大说「加一点点亮的混响，感觉不用」→ 混响已关；要尝鲜可把 preset reverb 填回参数）。
参数是拿参考翻唱（雨爱·即梦版）分离出来的干声/人声做三分之一倍频程 + 清晰度对比后调的，
见 _diag/voice_opt_20261218/。
"""

from __future__ import annotations

import os

PRESET = {
    "highpass_hz": 90.0,
    # (中心频率 Hz, 增益 dB, Q)
    "peaks": [
        (200.0, -4.0, 1.3),    # 胸腔/闷
        (450.0, 2.0, 0.9),     # 一点温柔的温度
        (1000.0, -4.0, 0.7),   # 箱声/鼻音
        (1500.0, -2.0, 1.0),   # 压住“粗”的中高频
        (2700.0, 2.5, 1.2),    # 清晰度 / 咬字
    ],
    # (截止频率 Hz, 增益 dB, Q)
    "high_shelves": [
        (4000.0, 6.0, 0.7),    # 通透
        (7000.0, 5.0, 0.7),    # 空气感
    ],
    # 2026-12-18 05:30 老大反馈不需要那一点混响 → 关（None）。想开就把原来的
    # {"room_size": 0.72, "damping": 0.30, "wet_level": 0.15, "dry_level": 0.85, "width": 1.0} 填回来。
    "reverb": None,
    # pedalboard 的 Freeverb 输出整体约 +6dB，补一个固定衰减保住余量
    "reverb_comp_gain_db": -6.02,
}


def build_board():
    from pedalboard import Gain, HighpassFilter, HighShelfFilter, PeakFilter, Pedalboard, Reverb

    p = PRESET
    plugs = [HighpassFilter(cutoff_frequency_hz=p["highpass_hz"])]
    for f, g, q in p["peaks"]:
        plugs.append(PeakFilter(cutoff_frequency_hz=f, gain_db=g, q=q))
    for f, g, q in p["high_shelves"]:
        plugs.append(HighShelfFilter(cutoff_frequency_hz=f, gain_db=g, q=q))
    r = p.get("reverb")
    if r:
        plugs.append(Reverb(room_size=r["room_size"], damping=r["damping"], wet_level=r["wet_level"], dry_level=r["dry_level"], width=r["width"]))
        plugs.append(Gain(gain_db=p["reverb_comp_gain_db"]))
    return Pedalboard(plugs)


def polish_array(audio, sample_rate):
    """对 float32 数组（mono 1D；stereo 当 (channels, samples) 或 (samples, channels)）做打磨，返回 float32。"""
    import numpy as np
    board = build_board()
    y = board(np.asarray(audio, dtype=np.float32), sample_rate)
    return np.asarray(y, dtype=np.float32)


def polish_file(src: str, dst: str) -> None:
    """读 src（RVC 换声后的干声 WAV）→ 打磨 → 写 dst（WAV, PCM_16）。"""
    import soundfile as sf
    x, sr = sf.read(src, dtype="float32", always_2d=False)
    y = polish_array(x, sr)
    peak = float(abs(y).max()) if len(y) else 0.0
    if peak > 0.97:
        y = y * (0.97 / peak)
    sf.write(dst, y, sr, subtype="PCM_16")


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("src"); ap.add_argument("dst")
    a = ap.parse_args()
    polish_file(a.src, a.dst)
    print("polished", os.path.basename(a.src), "->", os.path.basename(a.dst))
