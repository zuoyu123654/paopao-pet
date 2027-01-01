# -*- coding: utf-8 -*-
"""投喂归档：把文件拖到她身上 → 她「啊呜」吃掉 → 分析是什么 → 归到资料库 → 以后能搜。

设计照 so1lab/so1_dafeiyu 的「投喂 → 归档 → 记忆」那套，但只做最要紧的一段：
- 只读**元数据 + 文本样本**（≤800 字），图片/二进制不读内容，不截图；
- 判断优先问网关的 DeepSeek（8 秒超时），拿不到就用扩展名兜底，绝不卡住她；
- 索引存 `file_inbox/index.jsonl`，一行一份，重启还在；原文**不动**（不搬不删）。

2026-11-28 老大要的。
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.request
import zlib
from datetime import datetime

BASE = os.path.dirname(os.path.abspath(__file__))
_DIR = os.path.join(BASE, "file_inbox")
INDEX = os.path.join(_DIR, "index.jsonl")
GATEWAY = "http://127.0.0.1:9888"
_lock = threading.Lock()

TEXT_EXT = {
    ".txt", ".md", ".markdown", ".json", ".jsonl", ".csv", ".tsv", ".log", ".ini",
    ".cfg", ".conf", ".yaml", ".yml", ".py", ".pyw", ".js", ".cjs", ".mjs", ".ts",
    ".tsx", ".jsx", ".html", ".htm", ".css", ".scss", ".c", ".h", ".cpp", ".hpp",
    ".cs", ".java", ".go", ".rs", ".bat", ".cmd", ".ps1", ".sh", ".sql", ".xml",
}
OFFICE_EXT = {".docx", ".doc", ".xlsx", ".xls", ".pptx", ".ppt", ".pdf"}
MEDIA_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg", ".ico",
             ".mp4", ".mkv", ".webm", ".mov", ".avi", ".mp3", ".wav", ".flac",
             ".m4a", ".ogg", ".zip", ".7z", ".rar", ".tar", ".gz"}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".ico"}
CODE_EXT = {".py", ".pyw", ".js", ".cjs", ".mjs", ".ts", ".tsx", ".jsx", ".c",
            ".h", ".cpp", ".hpp", ".cs", ".java", ".go", ".rs", ".ps1", ".bat",
            ".cmd", ".sh", ".sql", ".html", ".css"}

_LOCAL = {
    ".pdf": ("工作/文档", "一份 PDF 文档"),
    ".docx": ("工作/文档", "一份 Word 文档"),
    ".doc": ("工作/文档", "一份 Word 文档"),
    ".xlsx": ("工作/表格", "一份 Excel 表格"),
    ".xls": ("工作/表格", "一份 Excel 表格"),
    ".csv": ("工作/表格", "一份 CSV 表格"),
    ".pptx": ("工作/文档", "一份演示文稿"),
    ".ppt": ("工作/文档", "一份演示文稿"),
    ".md": ("学习/笔记", "一份 Markdown 笔记"),
    ".txt": ("学习/笔记", "一份文本"),
    ".json": ("代码/配置", "一份 JSON 配置"),
    ".log": ("代码/日志", "一份日志"),
}


def _human_size(n: int) -> str:
    try:
        n = int(n)
    except (TypeError, ValueError):
        return "?"
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return ("%d %s" % (n, unit)) if unit == "B" else ("%.1f %s" % (n, unit))
        n /= 1024.0
    return "?"


def read_sample(path: str, limit: int = 800) -> str:
    """文本文件才读前 800 字；其它一律不给内容（图片/二进制不读）。"""
    ext = os.path.splitext(path)[1].lower()
    if ext not in TEXT_EXT:
        return ""
    try:
        if os.path.getsize(path) > 4 * 1024 * 1024:
            return ""
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return f.read(limit).strip()
    except OSError:
        return ""


def local_guess(path: str) -> tuple[str, str, list[str]]:
    """扩展名兜底：不问模型也能给个说法。"""
    ext = os.path.splitext(path)[1].lower()
    name = os.path.basename(path)
    if ext in _LOCAL:
        kind, desc = _LOCAL[ext]
        return kind, desc, [ext.lstrip(".")]
    if ext in CODE_EXT:
        return "代码/源码", "一份 %s 代码" % ext.lstrip(".").upper(), [ext.lstrip(".")]
    if ext in MEDIA_EXT:
        if ext in (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg", ".ico"):
            return "媒体/图片", "一张图片", ["图片"]
        if ext in (".zip", ".7z", ".rar", ".tar", ".gz"):
            return "其他/压缩包", "一个压缩包", ["压缩包"]
        return "媒体/音视频", "一个音视频文件", ["音视频"]
    if ext in OFFICE_EXT:
        return "工作/文档", "一份文档", [ext.lstrip(".")]
    return "其他", "一个文件", [ext.lstrip(".") or "无扩展名"]


# ---------------------------------------------------------------- 正文抽取（2026-11-29）
# 老大：「不是拖给她、她收好，是要她还能根据文档、链接内容回复」。
# 只存名字和 20 字摘要她当然说不出内容，所以这里把正文抠出来（文本上限 4000 字）
# 交给模型做「要点」，存进 index 的 digest 字段；聊天时网关会把它摊给模型。
def extract_text(path: str, limit: int = 4000) -> str:
    """尽量把文档正文抽出来：纯文本 / docx / xlsx / pptx / pdf。抽不到就回空串。"""
    ext = os.path.splitext(path)[1].lower()
    try:
        if ext in TEXT_EXT:
            if os.path.getsize(path) > 8 * 1024 * 1024:
                return ""
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                return f.read(limit).strip()
        if ext == ".docx":
            import docx

            d = docx.Document(path)
            parts = [p.text.strip() for p in d.paragraphs if p.text.strip()]
            for t in d.tables[:3]:
                for row in t.rows[:25]:
                    cells = [c.text.strip() for c in row.cells if c.text.strip()]
                    if cells:
                        parts.append(" | ".join(cells))
            return "\n".join(parts)[:limit].strip()
        if ext == ".xlsx":
            import openpyxl

            wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
            out: list[str] = []
            try:
                for ws in wb.worksheets[:2]:
                    out.append("[表：%s]" % ws.title)
                    for i, row in enumerate(ws.iter_rows(values_only=True)):
                        if i >= 25:
                            break
                        cells = [str(c) for c in row if c is not None and str(c).strip()]
                        if cells:
                            out.append(" | ".join(cells))
            finally:
                try:
                    wb.close()
                except Exception:  # noqa: BLE001
                    pass
            return "\n".join(out)[:limit].strip()
        if ext == ".pptx":
            from pptx import Presentation

            prs = Presentation(path)
            out = []
            for i, slide in enumerate(prs.slides):
                if i >= 20:
                    break
                texts = [sh.text_frame.text.strip() for sh in slide.shapes
                         if getattr(sh, "has_text_frame", False) and sh.text_frame.text.strip()]
                if texts:
                    out.append("[第 %d 页] %s" % (i + 1, " / ".join(texts)))
            return "\n".join(out)[:limit].strip()
        if ext == ".pdf":
            from pypdf import PdfReader     # 2026-11-29 装进桌宠运行时（纯 python）

            reader = PdfReader(path)
            out = []
            for pg in reader.pages[:10]:
                try:
                    out.append(pg.extract_text() or "")
                except Exception:  # noqa: BLE001
                    continue
            return "\n".join(out)[:limit].strip()
    except Exception as exc:  # noqa: BLE001
        # 别静默吞：抽不出正文她就只能看着文件名猜（2026-11-29 老大那份 xlsx 就是这样）
        print("[inbox] 抽正文失败（%s）：%s: %s"
              % (os.path.basename(path)[:40], type(exc).__name__, str(exc)[:120]), flush=True)
        return ""
    return ""


def _strip_html(raw: str, limit: int = 4000) -> str:
    """HTML → 可读正文（不装 bs4，正则够用了）。"""
    import html as _html

    text = re.sub(r"(?is)<(script|style|noscript|svg)[^>]*>.*?</\1>", " ", raw)
    text = re.sub(r"(?is)<!--.*?-->", " ", text)
    text = re.sub(r"(?is)<br\s*/?>|</p>|</div>|</li>|</h[1-6]>", "\n", text)
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    text = _html.unescape(text)
    text = re.sub(r"[ \t\u3000]+", " ", text)
    text = re.sub(r"\n{2,}", "\n", text)
    return text.strip()[:limit]


def _http_get(url: str, timeout: float = 8.0, limit_bytes: int = 400_000) -> str:
    headers = {
        "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                       "(KHTML, like Gecko) Chrome/126.0 Safari/537.36"),
        "Accept-Language": "zh-CN,zh;q=0.9"}
    # 2027-01-01：B站接口没 Referer 会回错误/空数据；网页还常回 gzip，旧代码
    # 直接把压缩字节当 HTML，分析出一大段乱码（老大的 B 站链接打不开就是这个）。
    if "bilibili.com" in str(url or "").lower():
        headers["Referer"] = "https://www.bilibili.com/"
        headers["Accept"] = "application/json, text/html;q=0.9, */*;q=0.8"
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read(limit_bytes)
        enc = str(resp.headers.get("Content-Encoding") or "").lower()
        try:
            if "gzip" in enc:
                raw = zlib.decompressobj(16 + zlib.MAX_WBITS).decompress(raw, limit_bytes * 4)
            elif "deflate" in enc:
                raw = zlib.decompressobj().decompress(raw, limit_bytes * 4)
        except Exception:  # noqa: BLE001
            pass
        return raw.decode("utf-8", "replace")


def _bili_video(bvid: str) -> tuple[str, str]:
    """B站视频：走公开 API 拿标题/简介/UP/播放量，比扒网页稳。回 (标题, 正文)。"""
    try:
        # 2027-01-01：B 站视频接口 JSON 可能超过 200KB（分P/合集等），旧上限把 JSON
        # 截断在半截，json.loads 抛异常被吞掉 → 之前总判成「API 拿不到」。
        raw = _http_get("https://api.bilibili.com/x/web-interface/view?bvid=%s" % bvid,
                        timeout=8.0, limit_bytes=2_000_000)
        data = (json.loads(raw) or {}).get("data") or {}
        if not data:
            return "", ""
        stat = data.get("stat") or {}
        title = str(data.get("title") or "").strip()
        bits = [
            "标题：%s" % title,
            "UP：%s" % ((data.get("owner") or {}).get("name") or ""),
            "简介：%s" % (str(data.get("desc") or "").strip()[:600]),
            "数据：播放 %s / 点赞 %s / 弹幕 %s" % (stat.get("view"), stat.get("like"),
                                                stat.get("danmaku")),
        ]
        return title, "\n".join(b for b in bits if not b.endswith("："))
    except Exception:  # noqa: BLE001
        return "", ""


def _bili_live(room_id: str) -> tuple[str, str]:
    try:
        raw = _http_get("https://api.live.bilibili.com/room/v1/Room/get_info?room_id=%s" % room_id,
                        timeout=8.0, limit_bytes=500_000)
        data = (json.loads(raw) or {}).get("data") or {}
        if not data:
            return "", ""
        title = str(data.get("title") or "").strip()
        return title, ("直播间标题：%s\n分区：%s / %s\n简介：%s\n状态：%s 在线 %s" % (
            title, data.get("parent_area_name", ""), data.get("area_name", ""),
            str(data.get("description") or "")[:400],
            "直播中" if int(data.get("live_status") or 0) == 1 else "没开播",
            data.get("online")))
    except Exception:  # noqa: BLE001
        return "", ""


def link_content(url: str, limit: int = 4000) -> tuple[str, str]:
    """链接 → (标题, 正文)。B站视频/直播间走 API，其它网页扒正文。"""
    u = str(url or "")
    m = re.search(r"(BV[0-9A-Za-z]{10})", u)
    if m:
        title, got = _bili_video(m.group(1))
        if got:
            return title, got[:limit]
    m = re.search(r"live\.bilibili\.com/(\d+)", u)
    if m:
        title, got = _bili_live(m.group(1))
        if got:
            return title, got[:limit]
    try:
        raw = _http_get(u)
        return _strip_html_title(raw), _strip_html(raw, limit)
    except Exception:  # noqa: BLE001
        return "", ""


def link_text(url: str, limit: int = 4000) -> str:
    return link_content(url, limit)[1]


def _strip_html_title(raw: str) -> str:
    m = re.search(r"(?is)<title[^>]*>(.*?)</title>", raw)
    if not m:
        return ""
    import html as _html

    return re.sub(r"\s+", " ", _html.unescape(m.group(1))).strip()[:90]


def _ask_model(name: str, meta: str, content: str, timeout: float = 15.0,
               is_link: bool = False):
    """问网关的 DeepSeek：类别 + 一句话 + 内容要点；回 dict 或 None。

    模型偶尔会「忘了只回 JSON」（她的聊天人格会抢话），所以：解析失败就重试一次，
    还不行就给一行日志 + 调用方用扩展名兜底。
    """
    for attempt in (1, 2):
        got = _ask_model_once(name, meta, content, timeout=timeout, is_link=is_link)
        if got:
            return got
        if attempt == 1:
            time.sleep(0.3)
    return None


def _ask_model_once(name: str, meta: str, content: str, timeout: float = 15.0,
                    is_link: bool = False):
    prompt = (
        "你在帮桌宠看老大刚给她的东西。只回一个 JSON，别的话一个字都不要：\n"
        '{"kind": "类别（工作/报价、工作/合同、学习/笔记、生活/账单、代码/项目、'
        '媒体/图片、媒体/视频、链接/网页、其他）", "summary": "一句话说这是什么东西，20 字内",'
        ' "digest": "内容要点：2~3 句，写清楚讲的是什么事、关键的数目/名字/结论（120 字内）",'
        ' "tags": ["3 个关键词"]}\n\n'
        "%s：%s\n%s\n" % ("网页" if is_link else "文件", name, meta)
    )
    if content:
        prompt += "内容节选（可能不全）：\n" + content + "\n"
    body = json.dumps({
        "model": "deepseek-flash", "stream": False, "no_context": True,
        "no_speak": True, "no_local": True, "no_command": True,
        "max_tokens": 500, "temperature": 0.2,
        "messages": [{"role": "user", "content": prompt}],
    }, ensure_ascii=False).encode("utf-8")
    try:
        req = urllib.request.Request(GATEWAY + "/v1/chat/completions", data=body,
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
        text = ((data.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
        m = re.search(r"\{.*\}", text, re.S)
        if not m:
            print("[inbox] 模型没回 JSON（%s）：%r" % (name[:30], text[:80]), flush=True)
            return None
        got = json.loads(m.group(0))
        kind = str(got.get("kind") or "").strip()[:20]
        summ = str(got.get("summary") or "").strip()[:40]
        digest = str(got.get("digest") or "").strip()[:300]
        tags = [str(t)[:12] for t in (got.get("tags") or []) if str(t).strip()][:5]
        if not summ:
            print("[inbox] 模型 JSON 缺 summary（%s）：%r" % (name[:30], text[:80]), flush=True)
            return None
        return {"kind": kind or "其他", "summary": summ, "digest": digest or summ, "tags": tags}
    except Exception as exc:  # noqa: BLE001
        # 拿不到要点就只能在答案里用扩展名兜底了；留一行日志，别静默
        print("[inbox] 模型判断没拿到（%s）：%s" % (name[:40], str(exc)[:120]), flush=True)
        return None


def _image_data_url(path: str) -> str:
    """把图片转成 data URL（≤1280、JPEG）。失败返回空串。"""
    try:
        import base64 as _b64
        import io as _io

        from PIL import Image
        im = Image.open(path)
        if im.mode in ("RGBA", "LA", "P"):
            im = im.convert("RGBA")
            bg = Image.new("RGB", im.size, (255, 255, 255))
            bg.paste(im, mask=im.split()[3])
            im = bg
        else:
            im = im.convert("RGB")
        im.thumbnail((1280, 1280))
        buf = _io.BytesIO()
        im.save(buf, "JPEG", quality=85)
        return "data:image/jpeg;base64," + _b64.b64encode(buf.getvalue()).decode()
    except Exception as exc:  # noqa: BLE001
        print("[inbox] 读图片失败（%s）：%s" % (os.path.basename(path), exc), flush=True)
        return ""


def _ask_model_image(name: str, meta: str, path: str, timeout: float = 45.0):
    """图片：把图真的发给模型看（以前只给名字+类型，模型只能回「图片是空的」）。"""
    url = _image_data_url(path)
    if not url:
        return None
    prompt = (
        "你在帮桌宠看老大刚给她的图片。只回一个 JSON，别的话一个字都不要：\n"
        '{"kind": "媒体/图片", "summary": "一句话说这张图是什么，20 字内",'
        ' "digest": "图里内容要点：2~3 句，写清楚画面里有什么、关键文字/人物/数字（120 字内）",'
        ' "tags": ["3 个关键词"]}\n\n'
        "图片：%s（%s）\n" % (name, meta)
    )
    body = json.dumps({
        "model": "deepseek-flash", "stream": False, "no_context": True,
        "no_speak": True, "no_local": True, "no_command": True,
        "max_tokens": 500, "temperature": 0.2,
        "messages": [{"role": "user", "content": [
            {"type": "text", "text": prompt},
            {"type": "image_url", "image_url": {"url": url}},
        ]}],
    }, ensure_ascii=False).encode("utf-8")
    try:
        req = urllib.request.Request(GATEWAY + "/v1/chat/completions", data=body,
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
        text = ((data.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
        m = re.search(r"\{.*\}", text, re.S)
        if not m:
            print("[inbox] 看图模型没回 JSON（%s）：%r" % (name[:30], text[:80]), flush=True)
            return None
        got = json.loads(m.group(0))
        kind = str(got.get("kind") or "").strip()[:20] or "媒体/图片"
        summ = str(got.get("summary") or "").strip()[:40]
        digest = str(got.get("digest") or "").strip()[:300]
        tags = [str(t)[:12] for t in (got.get("tags") or []) if str(t).strip()][:5]
        if not summ:
            return None
        return {"kind": kind, "summary": summ, "digest": digest or summ, "tags": tags}
    except Exception as exc:  # noqa: BLE001
        print("[inbox] 看图模型没拿到（%s）：%s" % (name[:40], str(exc)[:120]), flush=True)
        return None


def analyze(path: str, timeout: float = 15.0) -> dict:
    """分析一份文件，返回要进索引的那条记录（不落盘）。

    2026-11-29：不只猜扩展名了——把正文抽出来（≤4000 字）让模型写「要点」，
    存进 `digest`；她之后被问「这东西讲什么」就有货可答。
    """
    path = os.path.abspath(path)
    name = os.path.basename(path)
    try:
        st = os.stat(path)
        size, mtime = st.st_size, st.st_mtime
    except OSError:
        size, mtime = 0, time.time()
    ext = os.path.splitext(path)[1].lower()
    meta = "类型：%s　大小：%s　修改：%s" % (
        ext or "（无扩展名）", _human_size(size),
        datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M"))
    text = extract_text(path)
    got = None
    if ext in IMAGE_EXT:
        # 2026-12-15 老大：拖图片给她一直回「图片是空的」——以前只发文件名+类型，
        # 没把图发过去。现在真的把图放进请求里让模型看。
        got = _ask_model_image(name, meta, path, timeout=max(timeout, 45.0))
    if not got:
        got = _ask_model(name, meta, text, timeout=timeout)
    src = "model"
    if not got:
        kind, summ, tags = local_guess(path)
        # 模型没回成：正文还在就直接截一段当要点，别让她「什么也说不出」
        got = {"kind": kind, "summary": summ,
               "digest": ("正文开头：%s" % re.sub(r"\s+", " ", text)[:180]) if text else "",
               "tags": tags}
        src = "local"
    rec = {
        "ts": round(time.time(), 3),
        "at": datetime.now().isoformat(timespec="seconds"),
        "name": name,
        "path": path,
        "ext": ext,
        "size": int(size),
        "kind": got["kind"],
        "summary": got["summary"],
        "digest": got.get("digest") or "",
        "chars": len(text),
        "tags": got.get("tags") or [],
        "source": src,
    }
    return rec


def quick_record(path: str, kind: str, summary: str, digest: str = "") -> dict:
    """不解内容的一条：软件快捷方式/安装包/文件夹这种，只看名字和类型就够。"""
    path = os.path.abspath(path)
    try:
        size = os.stat(path).st_size
    except OSError:
        size = 0
    return {
        "ts": round(time.time(), 3),
        "at": datetime.now().isoformat(timespec="seconds"),
        "name": os.path.basename(path),
        "path": path,
        "ext": os.path.splitext(path)[1].lower(),
        "size": int(size),
        "kind": kind,
        "summary": str(summary or "")[:60],
        "digest": digest,
        "chars": 0,
        "tags": [kind],
        "source": "desk",
    }


def add(rec: dict) -> dict:
    """写进索引。同一个 path 只留最新一份（重新拖一次 = 更新，不是又来一份）。"""
    with _lock:
        try:
            os.makedirs(_DIR, exist_ok=True)
            path = str(rec.get("path") or "")
            olds = []
            if path:
                for old in load_all():
                    if str(old.get("path") or "") != path:
                        olds.append(json.dumps(old, ensure_ascii=False))
            olds.append(json.dumps(rec, ensure_ascii=False))
            tmp = INDEX + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                f.write("\n".join(olds) + "\n")
            os.replace(tmp, INDEX)      # 原子换，网关那边读不到半截文件
        except OSError:
            try:
                with open(INDEX, "a", encoding="utf-8") as f:
                    f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            except OSError:
                pass
    return rec


def load_all() -> list[dict]:
    out: list[dict] = []
    try:
        with open(INDEX, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    out.append(json.loads(line))
                except ValueError:
                    continue
    except OSError:
        return []
    return out


def recent(n: int = 40) -> list[dict]:
    return load_all()[-max(1, int(n)):][::-1]


def search(q: str, limit: int = 30) -> list[dict]:
    q = str(q or "").strip().lower()
    items = load_all()
    if not q:
        return items[-limit:][::-1]
    hits = []
    for rec in items:
        hay = " ".join([
            str(rec.get("name") or ""), str(rec.get("summary") or ""),
            str(rec.get("digest") or ""), str(rec.get("kind") or ""),
            " ".join(rec.get("tags") or []),
        ]).lower()
        if q in hay:
            hits.append(rec)
    return hits[-limit:][::-1]


def stats() -> tuple[int, int]:
    """(份数, 占用字节)"""
    items = load_all()
    return len(items), sum(int(r.get("size") or 0) for r in items)

# ---------------------------------------------------------------- 链接 / 笔记 / 批量
def _fetch_title(url: str, timeout: float = 6.0) -> str:
    """抓网页标题（失败就退回域名）。"""
    try:
        text = _http_get(url, timeout=timeout, limit_bytes=200_000)
        m = re.search(r"<title[^>]*>(.*?)</title>", text, re.I | re.S)
        if m:
            title = re.sub(r"\s+", " ", m.group(1)).strip()
            if title:
                return title[:80]
    except Exception:  # noqa: BLE001
        pass
    try:
        from urllib.parse import urlparse
        return urlparse(url).netloc or url[:60]
    except Exception:  # noqa: BLE001
        return url[:60]


def add_link(url: str, title: str = "") -> dict:
    """收一条链接（拖进来的 / 复制里的网址）。

    2026-11-29：除了标题，还把正文/API 简介抠出来做要点（`digest`）——
    老大要的是「她能根据链接内容回复」，光存个标题她什么也说不出。
    """
    url = str(url or "").strip()
    page_title, text = link_content(url)
    title = (title or page_title or _fetch_title(url)).strip() or url[:60]
    got = _ask_model(title, "链接：%s" % url, text, timeout=12.0, is_link=True)
    try:
        from urllib.parse import urlparse
        host = urlparse(url).netloc
    except Exception:  # noqa: BLE001
        host = ""
    rec = {
        "ts": round(time.time(), 3),
        "at": datetime.now().isoformat(timespec="seconds"),
        "name": (got or {}).get("title") or title,
        "path": url,
        "ext": ".url",
        "size": 0,
        "kind": (got or {}).get("kind") or "链接/网页",
        "summary": (got or {}).get("summary") or title,
        "digest": ((got or {}).get("digest")
                   or (("正文开头：%s" % re.sub(r"\s+", " ", text)[:180]) if text else "")),
        "chars": len(text),
        "tags": [t for t in ((got or {}).get("tags") or [host, "链接"]) if t],
        "source": "link",
    }
    return add(rec)


def add_note(text: str, title: str = "") -> dict:
    """收一段文字（拖进来的选中文字 / 剪贴板里那一段）。"""
    text = str(text or "").strip()
    first = (title or (text.splitlines()[0] if text else "一段文字")).strip()[:60]
    rec = {
        "ts": round(time.time(), 3),
        "at": datetime.now().isoformat(timespec="seconds"),
        "name": first or "一段文字",
        "path": "",
        "ext": ".txt",
        "size": len(text.encode("utf-8")),
        "kind": "学习/笔记",
        "summary": (text[:120].replace("\n", " ") or first),
        "tags": ["笔记"],
        "source": "note",
        # 2026-12-29：中键取物要把收下的整段文字原样还回去；旧记录可能只存了前2000字，
        # 新收的放宽到 20000 字（够用又不至于让 index 太大）。链接/文件不存到 text。
        "text": text[:20000],
    }
    return add(rec)


def expand_dirs(paths: list[str], limit: int = 12) -> list[str]:
    """拖进来的如果是文件夹，把里面的文件摊开（只摊一层，别乱翻）。"""
    out: list[str] = []
    for p in paths:
        try:
            # 2027-01-01：外部拖放只该给绝对路径；相对路径（尤其是 "."、"\"
            # 这种单个字符）绝不能被当成目录展开，否则会把当前目录/盘根整个吃进收件库。
            p = str(p)
            if (not os.path.isabs(p)
                    or not (os.path.splitdrive(p)[0] or p.startswith("\\\\"))):
                continue
            if os.path.isdir(p):
                for name in sorted(os.listdir(p)):
                    full = os.path.join(p, name)
                    if os.path.isfile(full):
                        out.append(full)
                    if len(out) >= limit:
                        return out
            elif os.path.isfile(p):
                out.append(p)
        except OSError:
            continue
        if len(out) >= limit:
            break
    return out
