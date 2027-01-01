# -*- coding: utf-8 -*-
"""把收件库里的东西「拿出来」：最近一件、分类过滤、复制内容、拖出文件。

不依赖 Qt：纯逻辑给测试/桌宠主程序用。收件库仍由 file_inbox.py 维护，
这里只读 index.jsonl 记录，不改它的归档结构。
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass

IMAGE_EXT = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg", ".ico",
    ".tif", ".tiff", ".heic", ".avif",
}
VIDEO_EXT = {
    ".mp4", ".mkv", ".webm", ".mov", ".avi", ".m4v", ".wmv", ".flv", ".mpg", ".mpeg",
}
DOCUMENT_EXT = {
    ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx",
    ".txt", ".md", ".markdown", ".rtf", ".csv", ".tsv", ".odt", ".ods", ".odp",
}

CATEGORY_LABEL = {
    "note": "文字",
    "link": "链接",
    "image": "图片",
    "video": "视频",
    "document": "文档",
    "file": "文件",
}

_CATEGORY_ALIASES = {
    "": "", "all": "", "最近": "", "最新": "", "东西": "", "全部": "", "所有": "",
    "note": "note", "text": "note", "文字": "note", "文本": "note", "笔记": "note",
    "文字消息": "note", "一条文字": "note", "一段文字": "note",
    "link": "link", "url": "link", "链接": "link", "网址": "link", "网页": "link",
    "image": "image", "img": "image", "pic": "image", "图片": "image", "图像": "image",
    "照片": "image", "相片": "image", "一张图": "image", "一张图片": "image",
    "video": "video", "视频": "video", "影片": "video", "片子": "video",
    "media": "media", "音视频": "media", "媒体": "media", "图片视频": "media",
    "图片和视频": "media", "图片或视频": "media", "图片/视频": "media",
    "图或视频": "media", "图视频": "media",
    "document": "document", "doc": "document", "文档": "document", "文件文档": "document",
    "一份文档": "document", "一份文件": "file",
    "file": "file", "文件": "file", "资料": "file",
}


def normalize_category(value: str) -> str:
    """中文/英文分类 → note/link/image/video/document/file/media（或空=全部）。"""
    s = re.sub(r"\s+", "", str(value or "")).lower()
    if s in _CATEGORY_ALIASES:
        return _CATEGORY_ALIASES[s]
    if "图片" in s and "视频" in s:
        return "media"
    if "音视频" in s or "媒体" in s:
        return "media"
    if "图片" in s or "照片" in s or "图像" in s:
        return "image"
    if "视频" in s or "影片" in s:
        return "video"
    if "文档" in s:
        return "document"
    if "链接" in s or "网址" in s:
        return "link"
    if "文字" in s or "文本" in s or "笔记" in s:
        return "note"
    if "文件" in s or "资料" in s:
        return "file"
    return s


@dataclass(frozen=True)
class HandoverView:
    category: str
    name: str
    display: str
    copy_text: str
    drag_paths: tuple[str, ...]
    drag_emoji: str
    auto_copy: bool


def _looks_url(path: str) -> bool:
    return str(path or "").strip().lower().startswith(("http://", "https://"))


def classify_item(rec: dict) -> str:
    """判断一条收件记录能不能拿出来、属于哪类；拿不出来返回空串。"""
    if not isinstance(rec, dict):
        return ""
    path = str(rec.get("path") or "").strip()
    source = str(rec.get("source") or "").strip().lower()
    ext = str(rec.get("ext") or os.path.splitext(path)[1] or "").lower()
    if _looks_url(path):
        return "link"
    if source == "link":
        return "link" if _looks_url(path) else ""
    if source == "note":
        return "note" if (rec.get("text") or rec.get("summary") or rec.get("name")) else ""
    if not path:
        return "note" if rec.get("text") else ""
    if not os.path.exists(path):
        return ""
    if ext in IMAGE_EXT:
        return "image"
    if ext in VIDEO_EXT:
        return "video"
    if ext in DOCUMENT_EXT:
        return "document"
    return "file"


def category_match(kind: str, wanted: str) -> bool:
    wanted = normalize_category(wanted)
    if not wanted:
        return True
    if wanted == "file":
        return kind in ("image", "video", "document", "file")
    if wanted == "media":
        return kind in ("image", "video")
    return kind == wanted


HANDOVER_LIMIT = 5


def recent_valid(items, category: str = "",
                 limit: int | None = HANDOVER_LIMIT) -> list[dict]:
    """按收件顺序从新到旧，过滤出能拿出来的（文件必须还在磁盘上）。

    2027-01-01 老大：拿东西只给最近 5 件（HANDOVER_LIMIT）；收件库本身照旧
    归档，不在取物这一层删历史。limit=None 给排障/旧逻辑看全量用。
    """
    out: list[dict] = []
    for rec in reversed(list(items or [])):
        kind = classify_item(rec)
        if kind and category_match(kind, category):
            out.append(rec)
            if limit is not None and len(out) >= max(0, int(limit)):
                break
    return out


def latest(items, category: str = ""):
    got = recent_valid(items, category)
    return got[0] if got else None


def _human_size(n) -> str:
    try:
        n = float(n)
    except (TypeError, ValueError):
        return ""
    if n <= 0:
        return ""
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return ("%d %s" % (int(n), unit)) if unit == "B" else ("%.1f %s" % (n, unit))
        n /= 1024.0
    return ""


def _short_time(rec: dict) -> str:
    at = str(rec.get("at") or "").strip()
    if at:
        at = at.replace("T", " ")
        if len(at) >= 16 and at[4] == "-":
            return at[5:16]
    try:
        import time
        return time.strftime("%m-%d %H:%M", time.localtime(float(rec.get("ts") or 0.0)))
    except Exception:  # noqa: BLE001
        return ""


def _one_line(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def batch_key(rows, category: str = "") -> tuple:
    """一批取物记录的指纹：新收件挤进最近 5 件，指纹就变，算新的一批。"""
    parts = []
    for rec in rows or []:
        parts.append((str(rec.get("path") or ""), str(rec.get("at") or ""),
                      str(rec.get("ts") or "")))
    return (str(category or ""), tuple(parts))


def view_for(rec: dict, index: int | None = None, total: int | None = None):
    """把一条记录变成气泡要显示的文字、要复制的文字、要拖出的文件。

    2027-01-01 老大嫌气泡太杂：只留「名字（i/n） · 日期 ｜ 提示」。
    类别、文件大小、URL、正文都从气泡里拿掉；复制/拖出/自动复制照旧。
    """
    kind = classify_item(rec)
    if not kind:
        return None
    path = str(rec.get("path") or "").strip()
    name = str(rec.get("name") or (os.path.basename(path) if path else "")).strip()
    raw = ""
    if kind == "note":
        raw = str(rec.get("text") or rec.get("summary") or "").strip()
        if not name:
            name = _one_line(raw)
    if not name:
        name = "一段文字" if kind == "note" else "这个东西"
    when = _short_time(rec)
    shown_name = _one_line(name)
    if len(shown_name) > 60:
        shown_name = shown_name[:60].rstrip() + "…"
    title = shown_name
    if total and index is not None:
        title += "（%d/%d）" % (index + 1, total)
    if when:
        title += " · " + when

    copy_text = ""
    drag_paths: tuple[str, ...] = ()
    drag_emoji = "📄"
    auto_copy = False
    if kind == "note":
        raw = str(rec.get("text") or rec.get("summary") or name or "").strip()
        copy_text = raw
        auto_copy = True
        hint = "已复制 · 点气泡再复制"
    elif kind == "link":
        copy_text = path
        auto_copy = True
        hint = "已复制 · 点气泡再复制链接"
    else:
        copy_text = path
        drag_paths = (path,)
        drag_emoji = {"image": "🖼", "video": "🎬", "document": "📄", "file": "📎"}.get(kind, "📄")
        hint = "拖到桌面/文件夹 · 点气泡复制路径"
    if total and index is not None and total > 1:
        # 2027-01-01 老大改回 5 件循环：最后一件再按中键会回到第 1 件。
        hint += " · 中键换一件"
    display = title + " ｜ （" + hint + "）"
    return HandoverView(category=kind, name=name, display=display,
                        copy_text=copy_text, drag_paths=drag_paths,
                        drag_emoji=drag_emoji, auto_copy=auto_copy)


def _category_in_text(compact: str) -> str:
    if any(w in compact for w in ("图片/视频", "图片或视频", "图片和视频", "图片视频",
                                  "图或视频", "音视频", "媒体")):
        return "media"
    if any(w in compact for w in ("视频", "影片", "video")):
        return "video"
    if any(w in compact for w in ("图片", "照片", "图像", "相片", "image", "img", "pic")):
        return "image"
    if any(w in compact for w in ("文档", "document", ".pdf", "pdf", "docx")):
        return "document"
    if any(w in compact for w in ("链接", "网址", "网页", "url", "link")):
        return "link"
    if any(w in compact for w in ("文字", "文本", "笔记", "note")):
        return "note"
    if any(w in compact for w in ("文件", "资料", "file")):
        return "file"
    return ""


def parse_latest_request(text: str):
    """识别「帮我找一下最新的图片/视频」这类明确的取货请求 → (是否, 分类)。

    只认明确请求 + 最新/最近/刚收 + 具体分类；问「最新图片是什么」、
    「你收了最新图片吗」不触发，避免把普通聊天当成拿东西。
    """
    raw = str(text or "").strip()
    if not raw:
        return False, ""
    compact = re.sub(r"[\s，,。.!！?？、…~～：:；;\"'“”‘’（）()]+", "", raw)
    if "?" in raw or "？" in raw:
        return False, ""
    bad = ("吗", "什么", "怎么", "为什么", "哪", "是不是", "有没有", "好看", "在哪",
           "多少", "谁", "多久", "呢")
    if any(w in compact for w in bad):
        return False, ""
    if compact.startswith(("别", "不要", "不用", "先别", "先不", "不想", "不必",
                           "我", "你收", "这是", "那是", "刚才你")):
        return False, ""
    if any(w in compact for w in ("别找", "不要找", "别拿", "不要拿", "不用找", "不用拿",
                                  "别给", "不要给", "删掉", "删除", "不用给")):
        return False, ""
    cat = _category_in_text(compact)
    if not cat:
        return False, ""
    if not any(w in compact for w in ("最新", "最近", "刚才", "刚刚", "刚收", "收的",
                                      "收着", "新收", "新来")):
        return False, ""
    # 明确请求的动作/交付词；避免把「这是最新图片」之类陈述当成指令。
    if not any(w in compact for w in ("找", "翻", "拿", "递", "给我", "发给我",
                                      "拿来", "拿出", "拿来", "拿给我")):
        return False, ""
    prefixes = ("帮我", "给我", "请", "麻烦", "把", "将", "拿", "递", "找", "翻",
                "你帮我", "你去", "快去", "现在去", "发给我")
    suffix_ok = ("给我", "拿来", "拿出来", "递给我", "拿给我", "发给我")
    if not (compact.startswith(prefixes) or compact.endswith(suffix_ok)):
        return False, ""
    return True, cat
