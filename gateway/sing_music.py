# -*- coding: utf-8 -*-
"""小游戏「唱歌」模式的后端（2026-12-28）。

只做四件事：
1. 读 DSH 唱歌插件的歌库（%USERPROFILE%\\.dsh\\dsh-singinglab\\songs），给唱片架和播放器用。
2. 把网页播放器的当前歌曲/进度写进 pet_now.json —— 桌宠本来就会读它进入唱歌模式，
   所以小游戏放歌和桌宠唱歌动作、歌名、歌词、进度是同一份状态。
3. 通过 cmd.jsonl 让桌宠内置学歌引擎去学歌；读它发布的 study_native_state.json 看进度。
4. 给音频接口提供文件路径，由 webgame_host 做 Range 流式响应。

这个模块不下载/不转码/不占用音频设备，真正的学和唱仍由桌宠负责。
"""
from __future__ import annotations

import html
import json
import os
import re
import sys
import threading
import time
import urllib.request
from pathlib import Path

HOME = Path(os.environ.get("SINGLAB_HOME") or (Path.home() / ".dsh" / "dsh-singinglab"))
SONGS_DIR = HOME / "songs"
COVERS_DIR = HOME / "covers"
VOICES_DIR = HOME / "voices"
SETTINGS_FILE = HOME / "settings.json"
NOW_FILE = HOME / "pet_now.json"
STUDY_STATE_FILE = HOME / "study_native_state.json"
PET_CMD_FILE = Path(
    os.environ.get("PAOPAO_PET_CMD_FILE")
    or os.environ.get("PAOPAO_PET_CMD")
    or os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                    "..", "pet", "cmd.jsonl")))

OWNER = "paopao-webgame"       # pet_now.json 里标记是本小游戏在放，避免误停 DSH 唱歌插件
LOCAL_OWNER = "paopao-pet-local"  # 2026-12-28：桌宠右键本地 MCI 在唱；网页只读跟随，不抢心跳
STUDY_STALE_SEC = 15.0           # 学歌中心跳超过这么久没更新，就不再显示成“正在学”
NOW_FRESH_SEC = 4.5              # 判断上一次上报还算不算新鲜（桌宠那边是 5 秒）
_ID_RE = re.compile(r"^[0-9A-Za-z_-]+$")

_LOCK = threading.RLock()
_LAST_ORDER = {"client": "", "sent_at": 0.0}   # 防旧的心跳包晚到，把刚点的暂停又盖回“在播”
_SEEK_STATE = {"song": "", "tag": ""}          # seekTag 要留到桌宠读到为止，不能被下一拍普通心跳马上覆盖

_SEARCH_LOCK = threading.Lock()
_SEARCH_CACHE = {}
_SEARCH_TTL = 300.0
_STUDIO = None
_STUDIO_LOCK = threading.Lock()
_COVER_LOCKS = {}
_COVER_LOCKS_GUARD = threading.Lock()
_COVER_FAILED = {}
_COVER_FAILED_TTL = 300.0
_BVID_RE = re.compile(r"^BV[0-9A-Za-z]{10}$")
UA_BILI = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"


def _load_json(path: Path):
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f)
    except (OSError, ValueError, TypeError):
        return None


def _write_json(path: Path, obj) -> bool:
    """原子写：先写同目录临时文件，再 os.replace。"""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name("%s.tmp.%d.%d" % (path.name, os.getpid(), threading.get_ident()))
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False)
        os.replace(tmp, path)
        return True
    except OSError:
        return False


def _song_dir(song_id: str):
    sid = str(song_id or "").strip()
    if not sid or not _ID_RE.match(sid):
        return None
    d = SONGS_DIR / sid
    try:
        if d.is_dir() and (d / "song.json").is_file() and (d / "mix.mp3").is_file():
            return d
    except OSError:
        return None
    return None


def _normalize_lyrics(raw) -> list:
    out = []
    for ln in (raw or []):
        if not isinstance(ln, dict):
            continue
        try:
            text = str(ln.get("text") or "").strip()
            if not text:
                continue
            st = float(ln.get("start") or 0.0)
            en = float(ln.get("end") or (st + 5.0))
            if en <= st:
                en = st + 5.0
            out.append({"start": round(st, 3), "end": round(en, 3), "text": text})
        except (TypeError, ValueError):
            continue
    out.sort(key=lambda x: x["start"])
    return out


def _cover_file(song_id: str):
    bvid = str(song_id or "").split("-p")[0]
    for ext in (".jpg", ".jpeg", ".png", ".webp"):
        p = COVERS_DIR / (bvid + ext)
        try:
            if p.is_file():
                return p
        except OSError:
            pass
    return None


def _brief(sid: str, d: Path) -> dict:
    sj = _load_json(d / "song.json") or {}
    try:
        learned_at = int((d / "song.json").stat().st_mtime * 1000)
    except OSError:
        learned_at = 0
    lyrics = sj.get("lyrics") or []
    return {
        "id": sid,
        "title": str(sj.get("title") or sid),
        "artist": str(sj.get("artist") or ""),
        "durationSec": float(sj.get("durationSec") or 0.0),
        "learnedAt": learned_at,
        # 刚学会的歌可能还没缓存封面，但只要有 B站 bvid 就能按需补，先让前端来取。
        "cover": bool(_cover_file(sid)) or bool(_BVID_RE.match(sid.split("-p")[0])),
        "hasLyrics": len(lyrics) > 0,
        "lyricCount": len(lyrics),
        "bpm": sj.get("bpm") or None,
        "sections": len(sj.get("sections") or []),
        "source": str(sj.get("source") or ""),
    }


def songs_index() -> list:
    out = []
    try:
        dirs = sorted(SONGS_DIR.iterdir(), key=lambda p: p.name)
    except OSError:
        dirs = []
    for d in dirs:
        sid = d.name
        if not _ID_RE.match(sid):
            continue
        try:
            if not d.is_dir():
                continue
        except OSError:
            continue
        if not (d / "song.json").is_file():
            continue
        try:
            if not (d / "mix.mp3").is_file():
                continue
        except OSError:
            continue
        out.append(_brief(sid, d))
    out.sort(key=lambda s: (s.get("learnedAt") or 0), reverse=True)
    return out


def library_payload() -> dict:
    songs = songs_index()
    settings = _load_json(SETTINGS_FILE) or {}
    voice_id = str(settings.get("voice") or "")
    voice_ready = bool(voice_id and (VOICES_DIR / voice_id).is_dir())
    return {
        "ok": True,
        "songs": songs,
        "count": len(songs),
        "voiceReady": voice_ready,
        "voice": voice_id,
        "home": str(HOME),
    }


def detail(song_id: str):
    d = _song_dir(song_id)
    if d is None:
        return None
    sid = d.name
    sj = _load_json(d / "song.json") or {}
    out = _brief(sid, d)
    out.update({
        "ok": True,
        "lyrics": _normalize_lyrics(sj.get("lyrics")),
        "lyricsFrom": str(sj.get("lyricsFrom") or ""),
        "keyShift": sj.get("keyShift"),
        "quality": sj.get("quality") or None,
        "audioUrl": "/api/music/audio?id=%s" % sid,
        "coverUrl": "/api/music/cover?id=%s" % sid,
    })
    return out


def audio_file(song_id: str):
    d = _song_dir(song_id)
    return (d / "mix.mp3") if d is not None else None


def cover_file(song_id: str):
    """歌曲封面：本地缓存没有时按 bvid 去 B站补一次（新学会的歌也能拿到封面）。"""
    fp = _cover_file(song_id)
    if fp is not None:
        return fp
    return bili_cover_file(str(song_id or "").split("-p")[0])


def search(query: str) -> dict:
    q = str(query or "").strip().lower()
    songs = songs_index()
    if not q:
        matches = songs
    else:
        tokens = [t for t in re.split(r"\s+", q) if t]
        matches = []
        for s in songs:
            hay = (" ".join([s.get("title") or "", s.get("artist") or "", s.get("id") or ""])).lower()
            if all(t in hay for t in tokens):
                matches.append(s)
    return {
        "ok": True,
        "query": str(query or "").strip(),
        "songs": matches,
        "count": len(matches),
        "total": len(songs),
        "canLearn": bool(q),
    }


def _pet_studio():
    """懒加载桌宠自己的搜歌工具（paopao_sing_studio）；不碰 Qt。"""
    global _STUDIO
    if _STUDIO is not None:
        return _STUDIO
    with _STUDIO_LOCK:
        if _STUDIO is not None:
            return _STUDIO
        candidates = []
        env_dir = os.environ.get("PAOPAO_PET_SRC")
        if env_dir:
            candidates.append(Path(env_dir))
        candidates.append(Path.home() / "Documents" / "deepseek-harness" / "default-workspace" / "paopao_pet")
        for d in candidates:
            if not (d / "paopao_sing_studio.py").is_file():
                continue
            try:
                if str(d) not in sys.path:
                    sys.path.insert(0, str(d))
                import paopao_sing_studio as studio  # noqa: PLC0415
                _STUDIO = studio.NativeSingStudio(HOME)
                return _STUDIO
            except Exception as exc:  # noqa: BLE001
                raise RuntimeError("搜歌组件没加载起来：%s" % str(exc)[:160])
        raise RuntimeError("找不到桌宠的搜歌组件 paopao_sing_studio.py")


def _clean_bili_title(studio, raw) -> str:
    try:
        text = html.unescape(studio._strip_html(raw))  # noqa: SLF001
    except Exception:  # noqa: BLE001
        text = html.unescape(re.sub(r"<[^>]*>", "", str(raw or "")))
    text = re.sub(r"\s+", " ", text).strip()
    return text[:160]


def _bili_hit(studio, it, *, page: int = 1, views=None, duration=None):
    author = it.get("author")
    if isinstance(author, dict):
        up = str(author.get("name") or "")
    else:
        up = str(author or "")
    try:
        if duration is None:
            import paopao_sing_studio as studio_mod  # noqa: PLC0415
            duration = studio_mod._clock_sec(it.get("duration") or 0)  # noqa: SLF001
        dur = float(duration)
    except (TypeError, ValueError):
        dur = 0.0
    if views is None:
        try:
            views = int(it.get("play") or 0)
        except (TypeError, ValueError):
            views = 0
    return {
        "bvid": str(it.get("bvid") or ""),
        "page": int(page or 1),
        "title": _clean_bili_title(studio, it.get("title")),
        "up": up[:80],
        "durationSec": round(max(0.0, dur), 2),
        "views": int(views or 0),
    }


def search_bili(query: str, limit: int = 20) -> dict:
    """B站找歌（只出搜索结果，不开始学）。搜到后由前端点“学这首”再调 start_learn。"""
    q = " ".join(str(query or "").split())[:80]
    if not q:
        return {"ok": False, "error": "要搜哪首歌呀？先输入歌名或 B站链接"}
    try:
        studio = _pet_studio()
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)[:220]}

    # 直接贴 BV / 视频链接：只返回这一条，别去全文搜索。
    try:
        bvid, page = studio._parse_bv(q)  # noqa: SLF001
    except Exception:  # noqa: BLE001
        bvid, page = None, 1
    if bvid:
        try:
            j = studio._bili("video", "info", bvid, timeout=25)  # noqa: SLF001
            if not j.get("ok"):
                msg = ((j.get("error") or {}).get("message") if isinstance(j.get("error"), dict)
                       else j.get("error")) or "B站查不到这个视频"
                return {"ok": False, "error": str(msg)[:200]}
            d = j.get("data") or {}
            pages = d.get("pages") or []
            pg = next((p for p in pages if int(p.get("page") or 0) == int(page)), pages[0] if pages else {})
            stat = d.get("stat") or {}
            hit = {
                "bvid": bvid,
                "page": int(pg.get("page") or page or 1),
                "title": _clean_bili_title(studio, d.get("title")),
                "up": str(((d.get("owner") or {}).get("name") if isinstance(d.get("owner"), dict) else "") or "")[:80],
                "durationSec": round(float(pg.get("duration") or d.get("duration") or 0.0), 2),
                "views": int(stat.get("view") or 0),
            }
            return {"ok": True, "query": q, "hits": [hit], "total": 1, "cached": False}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": "B站查这个视频没成功：%s" % str(exc)[:180]}

    key = q.lower()
    now = time.time()
    with _SEARCH_LOCK:
        cached = _SEARCH_CACHE.get(key)
        if cached and now - cached[0] <= _SEARCH_TTL:
            return dict(cached[1], cached=True)
        try:
            j = studio._bili("search", "video", q, timeout=45)  # noqa: SLF001
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": "B站搜索没成功：%s" % str(exc)[:180]}
        if not j.get("ok"):
            msg = (j.get("error") or {})
            if isinstance(msg, dict):
                msg = msg.get("message") or "B站搜索没有返回"
            return {"ok": False, "error": str(msg)[:200]}
        data = j.get("data") or {}
        items = data.get("items") or []
        hits = []
        for it in items:
            if not isinstance(it, dict) or not it.get("bvid"):
                continue
            hit = _bili_hit(studio, it)
            if hit["bvid"]:
                hits.append(hit)
            if len(hits) >= max(1, int(limit or 20)):
                break
        result = {"ok": True, "query": q, "hits": hits, "total": len(hits),
                  "available": int(data.get("total") or len(items)), "cached": False}
        if hits:
            _SEARCH_CACHE[key] = (now, result)
        return result


def _bili_fetch(url: str, timeout: float = 15.0) -> bytes:
    req = urllib.request.Request(url, headers={
        "User-Agent": UA_BILI,
        "Referer": "https://www.bilibili.com/",
    })
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def _bili_cover_lock(bvid: str):
    with _COVER_LOCKS_GUARD:
        lock = _COVER_LOCKS.get(bvid)
        if lock is None:
            lock = threading.Lock()
            _COVER_LOCKS[bvid] = lock
        return lock


def bili_cover_file(bvid: str):
    """B站搜索结果封面：按 bvid 取 view 接口的 pic，缓存进 covers/（和插件共用封面缓存）。"""
    sid = str(bvid or "").strip()
    if not _BVID_RE.match(sid):
        return None
    path = COVERS_DIR / (sid + ".jpg")
    try:
        if path.is_file() and path.stat().st_size > 500:
            return path
    except OSError:
        pass
    if time.time() - float(_COVER_FAILED.get(sid, 0.0) or 0.0) < _COVER_FAILED_TTL:
        return None
    lock = _bili_cover_lock(sid)
    with lock:
        try:
            if path.is_file() and path.stat().st_size > 500:
                return path
        except OSError:
            pass
        try:
            info = json.loads(_bili_fetch(
                "https://api.bilibili.com/x/web-interface/view?bvid=" + sid, timeout=12).decode("utf-8", "replace"))
            pic = str(((info.get("data") or {}).get("pic")) or "")
            if info.get("code") != 0 or not pic:
                raise RuntimeError("no pic")
            pic = pic.replace("http:", "https:", 1)
            raw = _bili_fetch(pic + "@960w_600h_1c.jpg", timeout=18)
            if len(raw) < 500:
                raise RuntimeError("empty cover")
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name("%s.tmp.%d.%d" % (path.name, os.getpid(), threading.get_ident()))
            with open(tmp, "wb") as f:
                f.write(raw)
            os.replace(tmp, path)
            _COVER_FAILED.pop(sid, None)
            return path
        except Exception:  # noqa: BLE001
            _COVER_FAILED[sid] = time.time()
            return None


def study_state() -> dict:
    raw = _load_json(STUDY_STATE_FILE)
    if not isinstance(raw, dict):
        return {"status": "idle", "phase": "idle", "progress": 0.0, "label": "",
                "fresh": False, "running": False, "staleRunning": False, "ageSec": None}
    now = time.time()
    try:
        updated = float(raw.get("updatedAt") or 0.0)
    except (TypeError, ValueError):
        updated = 0.0
    if updated > 1e12:       # 兼容毫秒时间戳
        updated /= 1000.0
    age = max(0.0, now - updated) if updated else 999999.0
    st = str(raw.get("status") or "idle")
    out = dict(raw)
    out["ageSec"] = round(age, 1)
    out["fresh"] = age <= STUDY_STALE_SEC
    out["running"] = st == "running" and out["fresh"]
    out["staleRunning"] = st == "running" and not out["fresh"]
    return out


def _append_pet_cmd(payload: dict) -> bool:
    try:
        PET_CMD_FILE.parent.mkdir(parents=True, exist_ok=True)
        line = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
        fd = os.open(str(PET_CMD_FILE), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o666)
        try:
            os.write(fd, line)
        finally:
            os.close(fd)
        return True
    except OSError:
        return False


def start_learn(query: str) -> dict:
    q = str(query or "").strip()
    if not q:
        return {"ok": False, "error": "要学哪首呀？先告诉我歌名或 B 站链接", "busy": False}
    cur = study_state()
    if cur.get("running"):
        return {"ok": False, "busy": True, "error": "本鲸鱼娘还在学《%s》，等这首学完再学下一首～" % (
            cur.get("title") or cur.get("query") or "歌"), "state": cur}
    ok = _append_pet_cmd({"sing_learn": q, "autoplay": False})
    if not ok:
        return {"ok": False, "busy": False, "error": "学歌指令没送进桌宠的命令通道", "state": cur}
    return {"ok": True, "busy": False, "accepted": True, "query": q, "state": cur}


def _read_now():
    raw = _load_json(NOW_FILE)
    return raw if isinstance(raw, dict) else None


def _now_age(raw) -> float:
    if not isinstance(raw, dict):
        return 999.0
    try:
        updated = float(raw.get("updatedAt") or 0.0)
    except (TypeError, ValueError):
        return 999.0
    if updated > 1e12:
        updated /= 1000.0
    return max(0.0, time.time() - updated)


def _write_playing(song_id: str, title: str, playing: bool, position: float = 0.0,
                   duration: float = 0.0, seek: bool = False, seek_tag: str = "") -> None:
    _write_json(NOW_FILE, {
        "playing": bool(playing),
        "songId": song_id,
        "title": title,
        "position": round(max(0.0, float(position or 0.0)), 3),
        "duration": round(max(0.0, float(duration or 0.0)), 3),
        "updatedAt": int(time.time() * 1000),
        "owner": OWNER,
        # 小游戏进度条拖动：把“这一拍是 seek”明确告诉桌宠，避免只靠位置差猜、把普通心跳误判成跳转。
        "seek": bool(seek),
        "seekTag": str(seek_tag or "")[:100],
    })


def publish_playing(body: dict) -> dict:
    """网页播放器上报当前状态。playing=True 时写 pet_now，桌宠自动进入/保持唱歌模式。

    force_sync=True 表示这是一次明确的“开始/切歌/从暂停恢复”，先让桌宠停一下自己
    本地的 MCI 唱歌（桌宠本地在唱时会忽略外部同步），再写新状态。
    """
    body = body if isinstance(body, dict) else {}
    playing = bool(body.get("playing"))
    sid = str(body.get("songId") or "").strip()
    seek = bool(body.get("seek"))
    seek_tag = str(body.get("seekTag") or "")[:100]
    client = str(body.get("client") or "")
    try:
        sent_at = float(body.get("clientSentAt") or 0.0)
    except (TypeError, ValueError):
        sent_at = 0.0
    with _LOCK:
        if client and sent_at and client == _LAST_ORDER["client"] and sent_at < _LAST_ORDER["sent_at"]:
            cur = _read_now()
            return {"ok": True, "ignored": True,
                    "playing": bool((cur or {}).get("playing")),
                    "songId": str((cur or {}).get("songId") or "")}
        if client and sent_at:
            _LAST_ORDER["client"] = client
            _LAST_ORDER["sent_at"] = sent_at
        cur = _read_now()
        cur_owner = str((cur or {}).get("owner") or "")
        cur_playing = bool((cur or {}).get("playing")) and _now_age(cur) <= NOW_FRESH_SEC
        # 2026-12-28：桌宠右键菜单直接放歌（本地 MCI）先占了 pet_now。网页如果这时还在播，
        # 它每 0.9 秒的普通心跳不能把 owner 抢回去；只有用户明确点播放/切歌（force_sync）
        # 才算网页接管，后面会下发 sing_stop 停掉本地 MCI。
        if playing and not bool(body.get("force_sync")) and cur_owner == LOCAL_OWNER and cur_playing:
            return {"ok": True, "ignored": True, "playing": True, "local": True,
                    "songId": str((cur or {}).get("songId") or "")}
        if not playing:
            _SEEK_STATE["song"] = ""
            _SEEK_STATE["tag"] = ""
            # 只关自己上报的那一份；如果现在是 DSH 插件在放，别把插件状态盖掉。
            if cur_owner == OWNER:
                _write_playing(str((cur or {}).get("songId") or ""),
                               str((cur or {}).get("title") or ""), False,
                               body.get("position") or (cur or {}).get("position") or 0.0,
                               body.get("duration") or (cur or {}).get("duration") or 0.0)
                return {"ok": True, "playing": False, "synced": True}
            return {"ok": True, "playing": False, "synced": False, "note": "当前不是小游戏在放歌"}
        d = _song_dir(sid)
        if d is None:
            return {"ok": False, "error": "歌库里没有这首歌：%s" % sid, "playing": False}
        meta = _brief(sid, d)
        dur = float(body.get("duration") or meta.get("durationSec") or 0.0)
        try:
            pos = float(body.get("position") or 0.0)
        except (TypeError, ValueError):
            pos = 0.0
        if dur > 0:
            pos = max(0.0, min(pos, dur))
        else:
            pos = max(0.0, pos)
        # seekTag：前端拖动进度条时只发一次，这里一直保留到暂停/换歌；桌宠自己记 last_seek_tag，只处理一次。
        if _SEEK_STATE.get("song") != sid:
            _SEEK_STATE["song"] = sid
            _SEEK_STATE["tag"] = ""
        if seek_tag:
            _SEEK_STATE["tag"] = seek_tag
        else:
            seek_tag = str(_SEEK_STATE.get("tag") or "")
        # 只有上一份状态不是“小游戏正在放”时才去清桌宠本地唱歌：
        # - 初次播放 / 桌宠自己用 MCI 在唱 / DSH 唱歌插件在放：清一下
        # - 小游戏已经在放（切歌/继续跟唱）：只改 pet_now，桌宠会按 songId 自己换歌，不打断动作
        if not (cur_owner == OWNER and cur_playing):
            # 先清掉桌宠自己本地的唱歌；随后它下一次轮询就会读 pet_now 进入跟唱。
            _append_pet_cmd({"sing_stop": True})
        _write_playing(sid, str(meta.get("title") or ""), True, pos, dur, seek=seek, seek_tag=seek_tag)
        return {"ok": True, "playing": True, "synced": True, "songId": sid,
                "title": meta.get("title") or "", "position": pos, "duration": dur}


def stop_owned() -> bool:
    """离开小游戏/关窗口时，只清掉本小游戏写的那份同步状态。"""
    with _LOCK:
        _SEEK_STATE["song"] = ""
        _SEEK_STATE["tag"] = ""
        cur = _read_now()
        if not isinstance(cur, dict) or str(cur.get("owner") or "") != OWNER:
            return False
        _write_playing(str(cur.get("songId") or ""), str(cur.get("title") or ""), False,
                       cur.get("position") or 0.0, cur.get("duration") or 0.0)
        return True


def current() -> dict:
    cur = _read_now()
    if not isinstance(cur, dict):
        return {"playing": False, "owner": "", "ageSec": None}
    out = dict(cur)
    out["ageSec"] = round(_now_age(cur), 2)
    return out
