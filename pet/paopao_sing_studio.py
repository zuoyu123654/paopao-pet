# -*- coding: utf-8 -*-
"""桌宠内置学歌引擎（2026-12-22）。

不依赖 DSH 唱歌插件页面/进程：桌宠自己用 bili CLI 搜歌或解析 B 站链接 → yt-dlp 取音频 →
自己的 prepare.py（sing_native_engine，含 dry_repair / 音色设置 / pitchLift）→ 歌曲包写进
%USERPROFILE%\\.dsh\\dsh-singinglab\\songs\\<bvid>-p<page>\\。前台 GUI 只轮询 snapshot()。
"""
from __future__ import annotations

import copy
import glob
import json
import math
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.request
import urllib.parse
from pathlib import Path

STEP_LABELS = {
    "load": "读入音频",
    "separate": "把人声和伴奏分开",
    "karaoke": "找出主唱",
    "dereverb": "擦干净人声",
    "dryrepair": "修补被误伤的真声",
    "gate": "检查这首歌对不对",
    "lyrics": "对歌词",
    "pitch": "听准每个音",
    "key": "找适合她的调",
    "quality": "检查学得好不好",
    "rvc": "换成她的声音",
    "polish": "人声打磨",
    "analyze": "找节拍",
    "mix": "混音",
}
STEP_ORDER = ["separate", "karaoke", "dereverb", "gate", "lyrics", "pitch", "key", "quality", "rvc", "analyze", "mix"]
STEP_WEIGHT = {"separate": 11, "karaoke": 21, "dereverb": 9, "gate": 1, "lyrics": 24, "pitch": 20, "key": 1, "quality": 1, "rvc": 9, "analyze": 1, "mix": 4}
TOTAL_WEIGHT = sum(STEP_WEIGHT.values())

# 与唱歌插件 `lib/index.js` 里 learner 的 bad 过滤器逐字一致（老大 2026-12-22：搜歌过滤直接用原来的）。
# 不要再自己加“录音棚 / 大声听 / Hi-Res / MV”等拉黑——那会误伤 JLRS-LeoFM 等干净音源。
BAD_TITLE = re.compile(r"伴奏|纯音乐|教学|教程|吉他|钢琴|弹唱|指弹|乐谱|曲谱|翻奏|演奏|直播|片段|剪辑|串烧|合集|贝斯|鼓谱|尤克里里|翻跳|舞蹈|卡点|变速|鬼畜|音源|歌单|电台|晚安曲|动画短片|预告|解说|reaction|配音|访谈|发布会|混剪", re.I)
PREFERRED_UP = "jlrs-leofm"   # 老大指定的优先 UP：JLRS-LeoFM（百万豪装录音棚大声听 / Hi-Res）
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"


def _find_exe(*names):
    known = {
        "bili": [r"C:\QQBot\Python312\Scripts\bili.exe", str(Path.home() / "AppData/Roaming/Python/Python312/Scripts/bili.exe")],
        "yt-dlp": [r"C:\QQBot\Python312\Scripts\yt-dlp.exe", r"C:\QQBot\Python312\Scripts\yt-dlp.exe"],
    }
    for n in names:
        p = shutil.which(n)
        if p:
            return p
        for c in known.get(n, []):
            if Path(c).exists():
                return c
    return None


def _clock_sec(text):
    try:
        if isinstance(text, (int, float)):
            return float(text)
        parts = str(text).split(":")
        return sum(float(x) * (60 ** i) for i, x in enumerate(reversed(parts)))
    except Exception:  # noqa: BLE001
        return 0.0


def _clean_title(text, query=""):
    q = str(query or "").strip()
    vt = str(text or "")
    if q and len(q) <= 20 and q.lower() in vt.lower():
        return q
    t = re.sub(r"【[^】]*】|\[[^\]]*\]|（[^）]*）|\([^)]*\)", " ", vt)
    t = re.sub(r"\b(MV|PV|Official|Lyrics?|Video|Audio|HD|4K|Hi-?Res)\b", " ", t, flags=re.I)
    t = re.sub(r"官方|高音质|无损|完整版|动态歌词|歌词版|中文字幕|中字|修复版|重制版|\d{3,4}[Pp]|\d+FPS|音质", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    m = re.search(r"《([^》]{1,40})》", vt) or re.search(r"「([^」]{1,40})」", vt)
    return ((m.group(1) if m else t) or vt)[:40].strip()


def _strip_html(s):
    return re.sub(r"<[^>]*>", "", str(s or "")).strip()


def _query_fits_title(query, title):
    """搜歌名时别把 Let Me Go 配到 Letting Go 上。

    英文按整词比对：查询里所有 ≥2 个字母的词都得在标题里出现；中文仍按原来的子串/分词。
    """
    ql, tl = str(query or "").strip().lower(), str(title or "").strip().lower()
    if not ql or not tl:
        return False
    words = [w for w in re.findall(r"[a-z0-9]+", ql) if len(w) >= 2]
    if words:
        title_words = set(re.findall(r"[a-z0-9]+", tl))
        return all(w in title_words for w in words)
    # 纯中文（或中英混合）：保留原来“歌名任一词出现在标题里”的宽松规则
    toks = [t for t in ql.split() if len(t) >= 2]
    return not toks or any(t in tl for t in toks)


def _hidden_process_kwargs():
    """Windows 下给控制台子进程加隐藏窗口，别在学歌时弹黑色 python/命令框。"""
    if os.name != "nt":
        return {}
    try:
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = subprocess.SW_HIDE
    except Exception:  # noqa: BLE001
        si = None
    kw = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)}
    if si is not None:
        kw["startupinfo"] = si
    return kw


class NativeSingStudio:
    def __init__(self, home):
        self.home = Path(home)
        self.songs_dir = self.home / "songs"
        self.engine_dir = Path(__file__).resolve().parent / "sing_native_engine"
        self.state_file = self.home / "study_native_state.json"
        self._lock = threading.Lock()
        self._last_publish_at = 0.0
        self._state = {"status": "idle", "serial": 0, "query": "", "title": "", "artist": "", "who": "", "bvid": "", "page": 1,
                       "phase": "", "label": "", "progress": 0.0, "error": "", "songId": "", "autoplay": False, "startedAt": 0.0}
        self._thread = None

    # ---------- state ----------
    def _write_state_locked(self):
        """给外部（小游戏网页）看的一份学歌状态；调用方必须已持有 self._lock。"""
        try:
            data = dict(self._state)
            data["updatedAt"] = time.time()
            self.home.mkdir(parents=True, exist_ok=True)
            tmp = self.state_file.with_name("study_native_state.json.tmp.%d.%d" % (
                os.getpid(), threading.get_ident()))
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False)
            os.replace(tmp, self.state_file)
        except Exception:  # noqa: BLE001
            pass

    def publish_state(self):
        """心跳：学歌线程跑着的时候由桌宠主循环定时调，让网页知道它还在学。"""
        with self._lock:
            if self._state.get("status") == "running":
                now = time.time()
                if now - self._last_publish_at >= 0.9:
                    self._last_publish_at = now
                    self._write_state_locked()

    def snapshot(self):
        with self._lock:
            return dict(self._state)

    def busy(self):
        return self.snapshot().get("status") == "running"

    def _set(self, serial, **kw):
        with self._lock:
            if int(self._state.get("serial") or 0) != serial:
                return
            self._state.update(kw)
            self._write_state_locked()

    def start(self, query: str, autoplay: bool = True) -> bool:
        q = str(query or "").strip()
        if not q:
            return False
        with self._lock:
            if self._state.get("status") == "running":
                return False
            serial = int(self._state.get("serial") or 0) + 1
            self._state = {"status": "running", "serial": serial, "query": q, "title": "", "artist": "", "who": "", "bvid": "", "page": 1,
                           "phase": "resolving", "label": "找这首歌", "progress": 0.01, "error": "", "songId": "", "autoplay": bool(autoplay), "startedAt": time.time()}
            self._write_state_locked()
        self._thread = threading.Thread(target=self._work, args=(serial, q, bool(autoplay)), name="paopao-sing-study", daemon=True)
        self._thread.start()
        return True

    # ---------- tools ----------
    def _env(self):
        env = dict(os.environ)
        env.update({"PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8", "KMP_DUPLICATE_LIB_OK": "TRUE", "HF_HUB_OFFLINE": "1"})
        b = self.home / "engine" / "bin"
        if b.is_dir():
            env["PATH"] = str(b) + os.pathsep + env.get("PATH", "")
        return env

    def _bili(self, *args, timeout=45):
        exe = _find_exe("bili")
        if not exe:
            raise RuntimeError("找不到 bili 工具")
        r = subprocess.run([exe, *map(str, args)], capture_output=True, timeout=timeout, env=self._env(),
                           **_hidden_process_kwargs())
        out = (r.stdout or b"").decode("utf-8", "replace").strip()
        try:
            return json.loads(out)
        except Exception:  # noqa: BLE001
            raise RuntimeError("B站查询失败：%s" % ((r.stderr or b"").decode("utf-8", "replace").strip()[-120:] or out[-120:] or "无返回"))

    def _artist_hint(self, title: str) -> str:
        """歌名没带歌手时（如只打“暖暖”），去网易云搜同名最热那版拿歌手，免得 B 站搜到同名游戏/儿歌。"""
        try:
            q = str(title or "").strip()
            url = "https://music.163.com/api/search/get?s=%s&type=1&limit=8" % urllib.parse.quote(q)
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Referer": "https://music.163.com/"})
            data = json.loads(urllib.request.urlopen(req, timeout=8).read())
            for s in (data.get("result") or {}).get("songs") or []:
                nm = re.sub(r"[（(【\[].*?[）)】\]]", "", str(s.get("name") or "")).strip().lower()
                if nm != q.lower():
                    continue
                names = [str(a.get("name") or "").strip() for a in (s.get("artists") or []) if a.get("name")]
                if not names:
                    continue
                aname = "/".join(names)
                if re.search(r"翻唱|cover|翻弹|翻奏|伴奏|remix|dj|小迷妹|群星|合唱|女声|男声|纯音乐|钢琴|吉他", aname, re.I):
                    continue
                return names[0]
        except Exception:  # noqa: BLE001
            pass
        return ""

    @staticmethod
    def _parse_bv(text):
        s = str(text or "")
        m = re.search(r"BV[0-9A-Za-z]{10}", s)
        if not m and ("b23.tv" in s or "bili2233" in s):
            try:
                u = re.search(r"https?://[^\s]+", s).group(0)
                req = urllib.request.Request(u, headers={"User-Agent": UA})
                with urllib.request.urlopen(req, timeout=10) as r:
                    final = r.geturl()
                m = re.search(r"BV[0-9A-Za-z]{10}", final)
            except Exception:  # noqa: BLE001
                m = None
        if not m:
            return None, 1
        bvid = m.group(0)
        pm = re.search(r"[?&]p=(\d+)", s)
        return bvid, int(pm.group(1)) if pm else 1

    def resolve(self, query: str) -> dict:
        query = str(query or "").strip()
        bvid, page = self._parse_bv(query)
        if bvid:
            j = self._bili("video", "info", bvid)
            if not j.get("ok"):
                raise RuntimeError("B站查不到这个视频：%s" % str((j.get("error") or {}).get("message") or "")[:80])
            d = j["data"]
            pages = d.get("pages") or []
            pg = next((p for p in pages if int(p.get("page") or 0) == int(page)), pages[0] if pages else None)
            dur = float((pg or {}).get("duration") or d.get("duration") or 0)
            title = _clean_title(d.get("title") or "", "")
            owner = d.get("owner") or {}
            who = str(owner.get("name") or "") if isinstance(owner, dict) else str(owner or "")
            return {"bvid": bvid, "page": int((pg or {}).get("page") or page or 1), "title": title, "artist": who, "who": who, "durationSec": dur,
                    "url": "https://www.bilibili.com/video/%s%s" % (bvid, ("?p=%d" % page) if page and page > 1 else "")}
        # 2026-12-22 老大：搜歌过滤直接用唱歌插件原来的那套（同样的 bad 正则 + 同样的打分）；
        # 只额外加一条偏好：JLRS-LeoFM 发的歌排最前。不再自创“官方音频/修復/MV”等过滤。
        ql = query.lower()
        artist_hint = ""
        if " " not in query and "　" not in query and len(query) <= 12 and not re.search(r"[A-Za-z0-9]", query):
            artist_hint = self._artist_hint(query)   # 只用来补歌名元数据，不改原插件的搜索/过滤/打分

        def collect(qq: str, preferred_only: bool = False):
            j = self._bili("search", "video", qq)
            if not j.get("ok"):
                raise RuntimeError("B站搜索失败：%s" % str((j.get("error") or {}).get("message") or "")[:80])
            rows = []
            for it in ((j.get("data") or {}).get("items") or []):
                if not it or not it.get("bvid"):
                    continue
                title = _strip_html(it.get("title") or "")
                dur = _clock_sec(it.get("duration"))
                if dur < 45 or dur > 600 or BAD_TITLE.search(title):
                    continue
                author = it.get("author")
                who = str(author.get("name") if isinstance(author, dict) else (author or ""))
                if preferred_only:
                    if who.strip().lower() != PREFERRED_UP:
                        continue
                    if not _query_fits_title(query, title):
                        continue
                elif who.strip().lower() == PREFERRED_UP:
                    # 主搜索里优先 UP 的结果也要求跟歌名沾边（防同名搜索串到频道里别的歌）
                    if not _query_fits_title(query, title):
                        continue
                sc = math.log10(float(it.get("play") or 0) + 1.0)
                if 90 <= dur <= 390:
                    sc += 2.5
                if ql and ql in title.lower():
                    sc += 2.0
                # 用户没点名要 Live/对唱/翻唱时，别自动挑这种版本：对唱里的另一把嗓子
                # 不好分开，会被当成和声一起混进去，学出来效果明显差一截。
                if not re.search(r"live|现场|演唱会|合唱|对唱|翻唱|cover|feat|[&×]|伴奏", ql, re.I) and \
                        re.search(r"live|现场|演唱会|合唱|对唱|翻唱|cover|feat\.?|[&×]", title, re.I):
                    sc -= 3.0
                if dur < 70:
                    sc -= 2.0
                rows.append((sc, it, title, dur, who))
            return rows

        scored = collect(query)
        preferred = [r for r in scored if r[4].strip().lower() == PREFERRED_UP]
        if not preferred:
            # 主搜索结果没有 JLRS-LeoFM 时，再专门搜一遍这位 UP 的歌；没唱过这首就不硬选他。
            try:
                preferred = collect(query + " JLRS-LeoFM", preferred_only=True)
            except Exception:  # noqa: BLE001
                preferred = []
        chosen = preferred if preferred else scored
        if not chosen:
            raise RuntimeError("B站没搜到合适的有人声版本")
        chosen.sort(key=lambda x: x[0], reverse=True)
        _, it, raw_title, dur, who = chosen[0]
        bvid = str(it["bvid"]); page = 1
        title = _clean_title(raw_title, query)
        if who.strip().lower() == PREFERRED_UP and not artist_hint:
            artist_hint = self._artist_hint(title)
        # JLRS-LeoFM 是音源 UP 不是原唱歌手：只在选中他时用网易云同名歌手补 artist；别的情况 uploader 可能是官方本人，也可能只是搬运号
        artist_out = (artist_hint if (who.strip().lower() == PREFERRED_UP and artist_hint) else who)
        return {"bvid": bvid, "page": page, "title": title, "artist": artist_out, "who": who, "durationSec": dur,
                "url": "https://www.bilibili.com/video/%s" % bvid}

    def _download(self, outdir: Path, meta: dict, serial: int):
        bvid, page = meta["bvid"], int(meta.get("page") or 1)
        existing = sorted(outdir.glob("source.*"))
        existing = [p for p in existing if p.is_file() and p.stat().st_size > 200000]
        if existing:
            return existing[0]
        yt = _find_exe("yt-dlp")
        if not yt:
            raise RuntimeError("找不到 yt-dlp，没法下载B站音频")
        url = "https://www.bilibili.com/video/%s?p=%d" % (bvid, page)
        outdir.mkdir(parents=True, exist_ok=True)
        tmpbase = str(outdir / "source_dl.%(ext)s")
        cmd = [yt, "--no-playlist", "-f", "bestaudio/best", "--extractor-args", "bilibili:try_look=1", "--no-warnings", "-o", tmpbase, url]
        r = subprocess.run(cmd, capture_output=True, timeout=240, env=self._env(),
                           **_hidden_process_kwargs())
        if r.returncode != 0:
            err = (r.stderr or b"").decode("utf-8", "replace").strip().splitlines()
            raise RuntimeError("下载音频失败：%s" % ((err[-1] if err else "yt-dlp error")[:160]))
        files = sorted(outdir.glob("source_dl.*"), key=lambda p: p.stat().st_mtime, reverse=True)
        if not files:
            raise RuntimeError("下载完了但没找到音频文件")
        ext = files[0].suffix or ".m4a"
        dst = outdir / ("source" + ext)
        try:
            if dst.exists():
                dst.unlink()
            os.replace(str(files[0]), str(dst))
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError("保存音频失败：%s" % exc)
        return dst

    def _build_recipe(self):
        settings = {}
        try:
            settings = json.loads((self.home / "settings.json").read_text(encoding="utf-8-sig"))
        except Exception:  # noqa: BLE001
            pass
        vid = settings.get("voice") or ""
        vdir = self.home / "voices" / vid
        vmeta = {}
        try:
            vmeta = json.loads((vdir / "voice.json").read_text(encoding="utf-8-sig"))
        except Exception:  # noqa: BLE001
            vid = ""
        template = None
        for rp in sorted(self.songs_dir.glob("*/recipe.json")):
            try:
                r = json.loads(rp.read_text(encoding="utf-8-sig"))
                if r.get("dereverb") and r.get("karaoke") and r.get("whisperModel"):
                    template = r
                    break
            except Exception:  # noqa: BLE001
                continue
        if template is None:
            # 歌库是空的也能学第一首：推荐配方的模型都在本机 data 目录里（与插件包无关）
            m = self.home / "models"
            py = str(self.home / "engine" / "venv" / "Scripts" / "python.exe")
            template = {"recipe": "recommended", "msstPython": py, "msstDir": str(self.home / "engine" / "code" / "msst"),
                        "separator": {"type": "bs_roformer", "config": str(m / "sep-polarformer" / "model_bs_polarformer_float16.yaml"), "checkpoint": str(m / "sep-polarformer" / "model_bs_polarformer_float16.ckpt")},
                        "karaoke": {"type": "mel_band_roformer", "config": str(m / "kara-becruily" / "config_karaoke_becruily.yaml"), "checkpoint": str(m / "kara-becruily" / "mel_band_roformer_karaoke_becruily.ckpt")},
                        "dereverb": {"type": "mel_band_roformer", "config": str(m / "derev-anvuew" / "dereverb_mel_band_roformer_anvuew.yaml"), "checkpoint": str(m / "derev-anvuew" / "dereverb.ckpt")},
                        "rvcPython": py, "applioDir": str(self.home / "engine" / "code" / "applio"), "whisperModel": str(m / "whisper-large-v3")}
        cfg = copy.deepcopy(template)
        voice_name = str(vmeta.get("name") or vid or "泡泡")
        cfg.update({"recipe": (settings.get("recipe") or {}).get("id") or "recommended", "voice": voice_name,
                    "rvcModel": str(vdir / "model.pth"), "rvcIndex": str(vdir / "model.index") if (vdir / "model.index").exists() else "",
                    "pitchFix": True,
                    "indexRate": vmeta.get("indexRate", 0.3), "protect": vmeta.get("protect", 0.33), "volumeEnvelope": vmeta.get("volumeEnvelope", 0.25),
                    "autotuneStrength": vmeta.get("autotuneStrength", 0.0), "vocalPolish": bool(vmeta.get("vocalPolish", True)),
                    "comfortTopMidi": vmeta.get("comfortTopMidi"), "pitchLift": int(vmeta.get("pitchLift") or 0)})
        maxsec = float(settings.get("maxSec") or 600)
        return cfg, maxsec

    # ---------- worker ----------
    def _work(self, serial, query, autoplay):
        try:
            print("[study] 开始学歌：%r" % query, flush=True)
            self._set(serial, phase="resolving", label="去 B 站找这首歌", progress=0.01)
            meta = self.resolve(query)
            title = meta["title"] or query
            self._set(serial, title=title, artist=meta.get("artist") or "", who=meta.get("who") or "", bvid=meta.get("bvid") or "", page=meta.get("page") or 1,
                      phase="downloading", label="去 B 站取这首歌", progress=0.03)
            print("[study] 找到：%s (%s p%s) %s %.0fs" % (title, meta.get("bvid"), meta.get("page"), meta.get("artist"), meta.get("durationSec") or 0), flush=True)
            maxsec_check = 600.0
            try:
                maxsec_check = float(json.loads((self.home / "settings.json").read_text(encoding="utf-8-sig")).get("maxSec") or 600)
            except Exception:  # noqa: BLE001
                pass
            if meta.get("durationSec") and float(meta["durationSec"]) > maxsec_check:
                raise RuntimeError("这首 %.0f 秒，超过最长 %.0f 秒" % (float(meta["durationSec"]), maxsec_check))
            sid = "%s-p%d" % (meta["bvid"], int(meta.get("page") or 1))
            outdir = self.songs_dir / sid
            outdir.mkdir(parents=True, exist_ok=True)
            # already learned from a previous interrupted process?
            if (outdir / "song.json").is_file() and (outdir / "mix.mp3").is_file():
                sj = json.loads((outdir / "song.json").read_text(encoding="utf-8-sig"))
                self._set(serial, status="done", phase="done", label="学会了", progress=1.0, title=sj.get("title") or title, songId=sid, autoplay=autoplay)
                print("[study] 已经会了：%s" % (sj.get("title") or title), flush=True)
                return
            audio = self._download(outdir, meta, serial)
            cfg, maxsec = self._build_recipe()
            (outdir / "recipe.json").write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
            py = str(self.home / "engine" / "venv" / "Scripts" / "python.exe")
            prepare = str(self.engine_dir / "prepare.py")
            cmd = [py, prepare, "--config", str(outdir / "recipe.json"), "--audio", str(audio), "--out", str(outdir), "--title", title, "--artist", meta.get("artist") or "",
                   "--source", meta.get("url") or "", "--who", meta.get("who") or "", "--max-sec", str(maxsec)]
            log_path = outdir / "study_native.log"
            self._set(serial, phase="preparing", label="把人声和伴奏分开", progress=0.08)
            print("[study] prepare: %s" % " ".join(cmd), flush=True)
            with open(log_path, "ab") as errf:
                proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=errf, env=self._env(), cwd=str(self.engine_dir),
                                        **_hidden_process_kwargs())
                assert proc.stdout is not None
                try:
                    for raw in proc.stdout:
                        line = raw.decode("utf-8", "replace").strip()
                        if not line:
                            continue
                        try:
                            ev = json.loads(line)
                        except Exception:  # noqa: BLE001
                            continue
                        step = str(ev.get("step") or "")
                        state = str(ev.get("state") or "")
                        if step in STEP_LABELS:
                            if state in ("start",):
                                self._set(serial, phase=step, label=STEP_LABELS[step])
                                print("[study] %s…" % STEP_LABELS[step], flush=True)
                            elif state in ("done", "cached", "skipped", "report"):
                                passed = sum(STEP_WEIGHT.get(s, 0) for s in STEP_ORDER[:STEP_ORDER.index(step)]) if step in STEP_ORDER else 0
                                w = STEP_WEIGHT.get(step, 0)
                                nxt_i = STEP_ORDER.index(step) + 1 if step in STEP_ORDER else len(STEP_ORDER)
                                nxt = STEP_LABELS.get(STEP_ORDER[nxt_i], "收尾") if nxt_i < len(STEP_ORDER) else "收尾"
                                prog = 0.08 + 0.90 * (passed + w) / TOTAL_WEIGHT
                                self._set(serial, phase="preparing", label=nxt, progress=round(min(0.98, prog), 3))
                                print("[study] %s 完成（%s）" % (STEP_LABELS[step], state), flush=True)
                        elif step == "done" and state == "done":
                            print("[study] prepare 全部完成", flush=True)
                        elif state == "failed":
                            self._set(serial, error=str(ev.get("reason") or "学歌检查没通过")[:200])
                    rc = proc.wait()
                except Exception:
                    try:
                        proc.kill()
                    except Exception:  # noqa: BLE001
                        pass
                    raise
            if rc != 0:
                err = self.snapshot().get("error") or ""
                if not err:
                    try:
                        tail = log_path.read_text(encoding="utf-8", errors="replace")[-250:].strip()
                    except Exception:  # noqa: BLE001
                        tail = ""
                    err = tail or ("学歌程序出错（%s）" % rc)
                raise RuntimeError(err)
            sjp = outdir / "song.json"
            if not sjp.is_file() or not (outdir / "mix.mp3").is_file():
                raise RuntimeError("学歌跑完了，却没有生成歌曲文件")
            sj = json.loads(sjp.read_text(encoding="utf-8"))
            try:
                if audio.exists() and audio.name.startswith("source"):
                    audio.unlink()
            except Exception:  # noqa: BLE001
                pass
            self._set(serial, status="done", phase="done", label="学会了", progress=1.0, title=sj.get("title") or title, artist=sj.get("artist") or meta.get("artist") or "", songId=sid, autoplay=autoplay)
            print("[study] 学会：%s (%s)" % (sj.get("title"), sid), flush=True)
        except Exception as exc:  # noqa: BLE001
            msg = str(exc) or type(exc).__name__
            self._set(serial, status="failed", phase="failed", error=msg[:300])
            print("[study] 失败：%s" % msg[:400], flush=True)
