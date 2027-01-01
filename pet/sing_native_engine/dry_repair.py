#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""修复去混响(dereverb)把真人声当混响误砍的干声。

背景：推荐配方的 dereverb(去混响)模型对长高音、哼唱、气声特别狠。2026-12-20 老大反馈
《昔涟》1:40 左右有杂音、像把背景音乐也唱了一点：实测那段 `dry` 被压了 30~95dB，
而 `lead`（去混响前的主唱）还是 -20dB 的正常人声；dereverb 留下的碎屑+空洞被 RVC
换声后就成了断续的“鬼唱/杂音”。起风了 4:43 尾段、雨爱/后来也有少量类似空洞。

做法：以去混响结果为主；只在主唱确实在唱、却被 dereverb 压得过多(>5~10dB)的帧，
平滑地换回去混响前的 lead。正常的地方一点不动，保留去混响的干净。
输入 dry/lead 44100 单声道（WAV/FLAC/MP3 都行），输出与 dry 同长度同采样率的单声道 FLAC/WAV。
"""
from __future__ import annotations

import numpy as np

SR = 44100
HOP = 441  # 10 ms
FRAME = 1323  # 30 ms


def _smoothstep(x, a, b):
    t = np.clip((x - a) / (b - a), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def repair_arrays(dry: np.ndarray, lead: np.ndarray, sr: int = SR, att_lo: float = 5.0, att_hi: float = 10.0, active_below_peak_db: float = 35.0):
    """返回 (clean, weight_per_frame, stats)。dry/lead 同采样率单声道 float。"""
    import librosa
    from scipy.ndimage import gaussian_filter1d

    n = min(len(dry), len(lead))
    dry = dry[:n].astype(np.float32)
    lead = lead[:n].astype(np.float32)
    hop = max(1, int(round(sr * HOP / SR)))
    frame = max(8, int(round(sr * FRAME / SR)))
    rd = librosa.feature.rms(y=dry, frame_length=frame, hop_length=hop, center=True)[0]
    rl = librosa.feature.rms(y=lead, frame_length=frame, hop_length=hop, center=True)[0]
    ld = 20 * np.log10(rl + 1e-9)
    dd = 20 * np.log10(rd + 1e-9)
    m = min(len(ld), len(dd))
    ld, dd = ld[:m], dd[:m]
    peak = float(np.percentile(ld, 95)) if m else -99.0
    active = ld > peak - active_below_peak_db
    atten = ld - dd
    w = _smoothstep(atten, att_lo, att_hi) * active.astype(np.float32)
    if m:
        w = gaussian_filter1d(w, sigma=2.0, mode="nearest").astype(np.float32)
    # 帧中心在 i*hop；插值到采样点
    times = np.arange(m, dtype=np.float64) * hop
    wav_w = np.interp(np.arange(n, dtype=np.float64), times, w).astype(np.float32)
    clean = dry * (1.0 - wav_w) + lead * wav_w
    bad = active & (atten > att_hi)
    return clean, w, {"repaired_frames": int((w > 0.05).sum()), "full_lead_frames": int(bad.sum()), "seconds_full_lead": round(float(bad.sum()) * hop / sr, 2), "seconds_blended": round(float((w > 0.05).sum()) * hop / sr, 2)}


def repair_file(dry_path: str, lead_path: str, out_path: str, sr: int = SR, **kw) -> dict:
    import librosa, soundfile as sf
    dry, _ = librosa.load(dry_path, sr=sr, mono=True)
    lead, _ = librosa.load(lead_path, sr=sr, mono=True)
    clean, w, stats = repair_arrays(dry, lead, sr, **kw)
    subtype = "PCM_24" if str(out_path).lower().endswith(".flac") else "FLOAT"
    sf.write(out_path, clean.astype(np.float32), sr, subtype=subtype)
    return stats


if __name__ == "__main__":
    import argparse, json
    ap = argparse.ArgumentParser(); ap.add_argument("dry"); ap.add_argument("lead"); ap.add_argument("out"); ap.add_argument("--sr", type=int, default=SR)
    a = ap.parse_args()
    print(json.dumps(repair_file(a.dry, a.lead, a.out, a.sr), ensure_ascii=False))
