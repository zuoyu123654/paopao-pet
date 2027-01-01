#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""用已经留下的分轨重新学她的声音（不重新分离原曲）。

2026-12-28：老大说高音唱不清楚、失声破音，要把歌的高音降下来；没歌词的地方也别唱。
已有歌曲的 edit/ 里留着干声、伴奏、和声和修好的音高，可以按新的声音高音上限重新选调，
只重跑 RVC→打磨→歌词门→移调→混音，比整首重学快很多。

用法（用唱歌引擎的 venv python 跑）：
    python revoice.py --voice voice-mxs1w42c
    python revoice.py --voice voice-mxs1w42c BV118411B7XU-p1
    python revoice.py --voice voice-mxs1w42c --no-install --key 0 雨爱
只写两处：songs/<id>/mix.mp3，以及 song.json / recipe.json / edit/edit.json 里的记录。
旧文件首次重渲前备份到 backup 目录。
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import prepare  # noqa: E402
from vocal_polish import polish_file  # noqa: E402
from lyric_gate import apply_gate_file  # noqa: E402

DEFAULT_HOME = Path(os.path.expanduser("~")) / ".dsh" / "dsh-singinglab"
DEFAULT_BACKUP = Path(__file__).resolve().parents[1] / "_diag" / "highclarity_20261228" / "backup"


def jload(path: Path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def jdump_atomic(path: Path, obj) -> None:
    tmp = Path(path).with_name(Path(path).name + ".tmp.%d" % os.getpid())
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _hidden_kwargs():
    if os.name != "nt":
        return {}
    kw = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)}
    try:
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = subprocess.SW_HIDE
        kw["startupinfo"] = si
    except Exception:  # noqa: BLE001
        pass
    return kw


def find_song(home: Path, query: str) -> str:
    q = str(query or "").strip()
    songs = home / "songs"
    if (songs / q / "song.json").is_file():
        return q
    key = "".join(ch for ch in q if ch not in " \t《》「」【】()（）\"'!！?？，,。.·—-").casefold()
    for d in sorted(songs.iterdir()):
        if not d.is_dir() or not (d / "song.json").is_file():
            continue
        sj = jload(d / "song.json")
        if str(sj.get("title") or "").casefold() == q.casefold():
            return d.name
        if key and key in "".join(ch for ch in str(sj.get("title") or "") if ch.isalnum()).casefold():
            return d.name
    raise RuntimeError("歌库里找不到：%s" % q)


def key_for_song(song: dict, edit: Path, dry: Path, voice: dict, override: int | None) -> tuple[int, dict]:
    plan = edit / "plan.npy"
    if override is not None:
        return int(override), {"source": "manual"}
    f0 = None
    if plan.is_file():
        f0 = np.load(plan)
    else:
        import librosa
        y, _ = librosa.load(str(dry), sr=prepare.SR, mono=True)
        f0 = prepare.sung_f0(y)
    key, median, scores = prepare.choose_key(f0, voice.get("comfortTopMidi"), int(voice.get("pitchLift") or 0))
    sung = f0[f0 > 0]
    top99 = float(np.percentile(12 * np.log2(sung / 440) + 69, 99)) if len(sung) else 0.0
    return int(key), {"source": "plan" if plan.is_file() else "dry-f0", "medianHz": round(median, 1),
                      "top99Midi": round(top99, 2), "scores": scores}


def revoice_song(home: Path, sid: str, voice: dict, out_root: Path, backup_root: Path,
                 install: bool = True, gate: bool = True, force_key: int | None = None) -> dict:
    sd = home / "songs" / sid
    edit = sd / "edit"
    song_p, recipe_p, edit_p = sd / "song.json", sd / "recipe.json", edit / "edit.json"
    song, recipe = jload(song_p), jload(recipe_p)
    edit_meta = jload(edit_p) if edit_p.exists() else {}
    dry = edit / "dry.flac"
    if not dry.is_file() or not (edit / "inst.mp3").is_file():
        raise RuntimeError("缺少 edit/dry.flac 或 edit/inst.mp3，不能只重渲")
    title = str(song.get("title") or sid)
    work = out_root / sid
    work.mkdir(parents=True, exist_ok=True)

    key, key_info = key_for_song(song, edit, dry, voice, force_key)
    old_key = int(song.get("keyShift") or 0)
    # 每首歌 recipe 里现有的 RVC 参数保留（《昔涟》indexRate=0.8 是单独调好的），只改调。
    rvc_params = {
        "indexRate": recipe.get("indexRate", voice.get("indexRate", 0.3)),
        "protect": recipe.get("protect", voice.get("protect", 0.33)),
        "volumeEnvelope": recipe.get("volumeEnvelope", voice.get("volumeEnvelope", 0.25)),
        "autotuneStrength": recipe.get("autotuneStrength", voice.get("autotuneStrength", 0.0)),
        "vocalPolish": bool(recipe.get("vocalPolish", voice.get("vocalPolish", True))),
    }
    t0 = time.time()
    raw_cover = work / "cover_raw.wav"
    cmd = [sys.executable, str(Path(__file__).resolve().with_name("rvc_convert.py")),
           "--applio", recipe["applioDir"], "--model", str(voice["model"]),
           "--index", str(voice.get("index") or ""), "--input", str(dry), "--output", str(raw_cover),
           "--key", str(key), "--index-rate", str(rvc_params["indexRate"]), "--protect", str(rvc_params["protect"]),
           "--volume-envelope", str(rvc_params["volumeEnvelope"]), "--autotune-strength", str(rvc_params["autotuneStrength"])]
    plan = edit / "plan.npy"
    if plan.is_file():
        cmd += ["--f0-npy", str(plan)]
    with open(work / "rvc.log", "wb") as logf:
        r = subprocess.run(cmd, stdout=logf, stderr=subprocess.STDOUT, **_hidden_kwargs())
    if r.returncode != 0 or not raw_cover.is_file():
        raise RuntimeError("RVC 失败 rc=%s，看 %s" % (r.returncode, work / "rvc.log"))
    rvc_sec = round(time.time() - t0, 1)

    voice_path = work / "cover_voice.wav"
    if rvc_params["vocalPolish"]:
        polish_file(str(raw_cover), str(voice_path))
    else:
        shutil.copyfile(raw_cover, voice_path)

    gate_info = {"applied": False, "reason": "未启用"}
    if gate:
        gate_info = apply_gate_file(str(voice_path), song.get("lyrics") or [])
    def decode(src: Path, dst: Path) -> Path:
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(src), "-ar", str(prepare.SR), "-ac", "2",
                        "-c:a", "pcm_s16le", str(dst)], check=True, **_hidden_kwargs())
        return dst

    inst_w = decode(edit / "inst.mp3", work / "inst.wav")
    back_w = None
    if (edit / "back.mp3").is_file():
        back_w = decode(edit / "back.mp3", work / "back.wav")
        if gate_info.get("applied") and gate:
            apply_gate_file(str(back_w), song.get("lyrics") or [])
    sh = prepare.backing_shift(key)
    if sh:
        prepare.shift_backing(inst_w, sh)
        if back_w is not None:
            prepare.shift_backing(back_w, sh)

    new_mp3 = work / "mix_new.mp3"
    prepare.mix_song(voice_path, inst_w, back_w, new_mp3)
    elapsed = round(time.time() - t0, 1)

    mouth = []
    try:
        import librosa
        mouth = prepare.mouth_of(librosa.load(str(voice_path), sr=prepare.SR, mono=True)[0])
    except Exception:  # noqa: BLE001
        pass

    note = "2026-12-28 high-note comfort: comfortTopMidi=%s pitchLift=%s key %+d->%+d; lyric gate %s" % (
        voice.get("comfortTopMidi"), voice.get("pitchLift"), old_key, key, gate_info.get("applied"))
    result = {"songId": sid, "title": title, "oldKey": old_key, "newKey": key, "keyInfo": key_info,
              "gate": gate_info, "rvcSec": rvc_sec, "totalSec": elapsed,
              "mix": str(new_mp3), "mixBytes": new_mp3.stat().st_size, "installed": False,
              "vocalPolish": rvc_params["vocalPolish"], "backingShift": sh,
              "rvcParams": rvc_params, "note": note}

    if install:
        bak = backup_root / sid
        bak.mkdir(parents=True, exist_ok=True)
        for name in ("mix.mp3", "song.json", "recipe.json"):
            src = sd / name
            if src.is_file() and not (bak / name).exists():
                shutil.copy2(src, bak / name)
        if edit_p.exists() and not (bak / "edit.json").exists():
            shutil.copy2(edit_p, bak / "edit.json")
        # 先把所有元数据准备好，再原子替换 mix；任何一步失败都不会留下半套
        new_song = dict(song)
        new_song.update({"keyShift": key, "keyScores": key_info.get("scores", song.get("keyScores", {})),
                         "comfortTopMidi": voice.get("comfortTopMidi"), "pitchLift": int(voice.get("pitchLift") or 0),
                         "voiceId": voice["id"], "lyricGate": gate_info, "mouth": mouth,
                         "indexRate": rvc_params["indexRate"], "protect": rvc_params["protect"],
                         "volumeEnvelope": rvc_params["volumeEnvelope"], "autotuneStrength": rvc_params["autotuneStrength"],
                         "vocalPolish": rvc_params["vocalPolish"],
                         "revoiceNote": note})
        new_recipe = dict(recipe)
        new_recipe.update({"voice": voice.get("name") or voice["id"], "rvcModel": str(voice["model"]),
                           "rvcIndex": str(voice.get("index") or ""), **rvc_params,
                           "comfortTopMidi": voice.get("comfortTopMidi"), "pitchLift": int(voice.get("pitchLift") or 0),
                           "lyricGate": gate})
        new_edit = dict(edit_meta)
        new_edit.update({"autoKey": key, "key": key, "keyScores": key_info.get("scores", edit_meta.get("keyScores", {})),
                         "comfortTopMidi": voice.get("comfortTopMidi"), "pitchLift": int(voice.get("pitchLift") or 0)})
        tmp_dst = sd / "mix.mp3.new"
        shutil.copyfile(new_mp3, tmp_dst)
        os.replace(tmp_dst, sd / "mix.mp3")
        jdump_atomic(song_p, new_song)
        jdump_atomic(recipe_p, new_recipe)
        if edit_p.exists():
            jdump_atomic(edit_p, new_edit)
        result["installed"] = True
    jdump_atomic(work / "revoice_report.json", result)
    return result


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("songs", nargs="*", help="歌库 id 或歌名；省略=所有有 edit 分轨的歌")
    ap.add_argument("--home", default=str(DEFAULT_HOME))
    ap.add_argument("--voice", default="")
    ap.add_argument("--out-root", default=str(DEFAULT_BACKUP.parent / "work"))
    ap.add_argument("--backup-dir", default=str(DEFAULT_BACKUP))
    ap.add_argument("--key", type=int, default=None, help="强制定某个调（不填=按声音上限自动选）")
    ap.add_argument("--no-install", action="store_true", help="只渲到工作目录，不替换歌库")
    ap.add_argument("--no-gate", action="store_true")
    a = ap.parse_args()

    home = Path(a.home)
    settings = jload(home / "settings.json")
    vid = a.voice or settings.get("voice") or ""
    vdir = home / "voices" / vid
    meta = jload(vdir / "voice.json")
    voice = {"id": vid, "name": meta.get("name", vid), "model": str(vdir / "model.pth"),
             "index": str(vdir / "model.index") if (vdir / "model.index").is_file() else "",
             **{k: meta[k] for k in ("comfortTopMidi", "pitchLift", "indexRate", "protect", "volumeEnvelope",
                                     "autotuneStrength", "vocalPolish") if k in meta}}
    ids = [find_song(home, s) for s in a.songs] if a.songs else [
        d.name for d in sorted((home / "songs").iterdir())
        if d.is_dir() and (d / "song.json").is_file() and (d / "mix.mp3").is_file()
        and (d / "edit" / "dry.flac").is_file() and (d / "edit" / "inst.mp3").is_file()]
    print("voice", voice["id"], voice["name"], "comfort", voice.get("comfortTopMidi"), "lift", voice.get("pitchLift"),
          "songs", len(ids), "install", not a.no_install, flush=True)
    failures = []
    reports = []
    for sid in ids:
        try:
            r = revoice_song(home, sid, voice, Path(a.out_root), Path(a.backup_dir),
                             install=not a.no_install, gate=not a.no_gate, force_key=a.key)
            reports.append(r)
            print(json.dumps(r, ensure_ascii=False), flush=True)
        except Exception as exc:  # noqa: BLE001
            failures.append({"songId": sid, "error": "%s: %s" % (type(exc).__name__, exc)})
            print("FAILED", sid, repr(exc), flush=True)
    out_path = Path(a.out_root) / ("revoice_batch_%s.json" % time.strftime("%Y%m%d_%H%M%S"))
    jdump_atomic(out_path, {"reports": reports, "failures": failures})
    print("BATCH", out_path, "ok", len(reports), "failed", len(failures), flush=True)
    if failures:
        sys.exit(1)


if __name__ == "__main__":
    main()
