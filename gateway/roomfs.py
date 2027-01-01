# -*- coding: utf-8 -*-
"""泡泡自己的房间：只在这一个目录里有写权限的文件工具（2026-12-23）。

- ROOM_DIR 是她的私人数据目录（默认 `%USERPROFILE%\\paopao_home`，可由 `PAOPAO_ROOM` 或 config.json 的 room.home 改）。
- 所有操作只接受「房间里的相对路径」，解析后必须仍在房间根内；符号链接/junction 解析后跑出去也拒绝。
- 写文本是原子替换；删除先进 .回收站/<时间>/，不直接永久删。
- 不执行、不打开任何文件；可执行/快捷方式类扩展名禁止写入（源码文本可当作品写，但不会自动运行）。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import time
from pathlib import Path

BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def _load_cfg() -> dict:
    try:
        with open(os.path.join(BASE_DIR, "config.json"), "r", encoding="utf-8-sig") as f:
            return json.load(f) or {}
    except Exception:  # noqa: BLE001
        return {}


def room_dir() -> str:
    env = os.environ.get("PAOPAO_ROOM", "").strip()
    if env:
        return os.path.abspath(env)
    cfg = _load_cfg()
    room = cfg.get("room") if isinstance(cfg.get("room"), dict) else {}
    old = cfg.get("selfplay") if isinstance(cfg.get("selfplay"), dict) else {}
    raw = str(room.get("home") or old.get("home")
              or os.path.join(os.path.expanduser("~"), "paopao_home")).strip()
    return os.path.abspath(raw)


def state_dir() -> str:
    env = os.environ.get("PAOPAO_ROOM_STATE", "").strip()
    if env:
        return os.path.abspath(env)
    cfg = _load_cfg()
    room = cfg.get("room") if isinstance(cfg.get("room"), dict) else {}
    raw = str(room.get("state_dir") or "").strip()
    if not raw:
        raw = os.path.join(BASE_DIR, "room_state")
    return os.path.abspath(raw)


ROOM_DIR = room_dir()
STATE_DIR = state_dir()


class RoomError(Exception):
    pass


_BLOCKED_EXT = {
    ".exe", ".com", ".bat", ".cmd", ".scr", ".pif", ".cpl", ".msi", ".msp", ".mst",
    ".ps1", ".psm1", ".psd1", ".vbs", ".vbe", ".jse", ".wsf", ".wsh", ".hta",
    ".lnk", ".url", ".scf", ".reg", ".inf", ".dll", ".pyd", ".sys", ".msc",
    ".jar", ".gadget", ".application", ".appref-ms", ".vb", ".vba", ".xll",
}
_BINARY_EXT = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".ico", ".tif", ".tiff", ".apng",
    ".mp3", ".wav", ".flac", ".ogg", ".m4a", ".mp4", ".webm", ".mov", ".avi", ".mkv",
    ".zip", ".7z", ".rar", ".gz", ".tar", ".pdf", ".docx", ".xlsx", ".pptx",
    ".ttf", ".otf", ".woff", ".woff2", ".npy", ".npz", ".pkl", ".pyc",
}
MAX_WRITE_CHARS = 120_000
MAX_READ_CHARS = 7000
MAX_TEXT_SCAN_BYTES = 600_000


def _fmt_size(n: int) -> str:
    n = int(n or 0)
    if n < 1024:
        return "%dB" % n
    if n < 1024 * 1024:
        return "%.1fKB" % (n / 1024.0)
    return "%.1fMB" % (n / 1024.0 / 1024.0)


class RoomFS:
    def __init__(self, root: str | None = None):
        self.root = Path(root or ROOM_DIR).expanduser().resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    # ---------- path safety ----------
    def _resolve(self, rel: str, allow_root: bool = False, must_exist: bool = False) -> Path:
        raw = str(rel if rel is not None else "").strip().replace("\\", "/")
        if "\x00" in raw:
            raise RoomError("路径里有非法字符")
        if raw.startswith("//") or raw.startswith("/") or re.match(r"^[A-Za-z]:", raw):
            raise RoomError("只能用房间里的相对路径，不能用绝对路径或盘符")
        parts = [p for p in raw.split("/") if p not in ("", ".")]
        if any(p == ".." for p in parts):
            raise RoomError("路径不能夹着 .. 往外跳")
        if any(":" in p for p in parts):
            raise RoomError("文件名里不能带冒号")
        if any(any(ch in p for ch in '<>|"?*') for p in parts):
            raise RoomError("文件名里有 Windows 不允许的字符")
        if any(p.startswith("_tmp_") and p.endswith(".tmp") for p in parts):
            raise RoomError("这是临时文件")
        if not parts:
            if not allow_root:
                raise RoomError("要在房间里给出一个相对路径")
            return self.root
        cand = self.root.joinpath(*parts)
        try:
            real = cand.resolve(strict=False)
        except OSError as exc:
            raise RoomError("路径解析失败：%s" % exc)
        try:
            if os.path.commonpath([str(real), str(self.root)]) != str(self.root):
                raise RoomError("想跑出房间？不行，只能动你自己房间里的东西")
        except ValueError:
            raise RoomError("想跑出房间？不行")
        if must_exist and not real.exists():
            raise RoomError("找不到：%s" % "/".join(parts))
        return real

    def _rel(self, p: Path) -> str:
        try:
            return p.relative_to(self.root).as_posix()
        except Exception:  # noqa: BLE001
            return p.name

    @staticmethod
    def _is_binary(p: Path) -> bool:
        ext = p.suffix.lower()
        if ext in _BINARY_EXT:
            return True
        try:
            if p.stat().st_size == 0:
                return False
            with open(p, "rb") as f:
                chunk = f.read(4096)
            return b"\x00" in chunk
        except OSError:
            return False

    @staticmethod
    def _check_ext(p: Path):
        if p.suffix.lower() in _BLOCKED_EXT:
            raise RoomError("不能往房间里放可执行文件或系统快捷方式（%s）；文字/图片/源码可以" % p.suffix.lower())
        if p.suffix.lower() in _BINARY_EXT:
            raise RoomError("%s 是图片/音视频/压缩包之类的二进制文件，不能直接当文字写；可以改名、移动或删掉" % p.suffix.lower())

    def _in_trash(self, p: Path) -> bool:
        try:
            return p.relative_to(self.root).parts[0] == ".回收站"
        except Exception:  # noqa: BLE001
            return False

    # ---------- read/list ----------
    def list(self, rel: str = "", depth: int = 1) -> dict:
        target = self._resolve(rel, allow_root=True, must_exist=True)
        if not target.is_dir():
            raise RoomError("这不是文件夹：%s" % self._rel(target))
        try:
            depth = max(1, min(4, int(depth or 1)))
        except Exception:  # noqa: BLE001
            depth = 1
        entries = []

        def walk(d: Path, level: int):
            try:
                items = list(os.scandir(d))
            except OSError as exc:
                entries.append({"path": self._rel(d), "type": "error", "error": str(exc)})
                return
            items.sort(key=lambda e: (not e.is_dir(follow_symlinks=False), e.name.casefold()))
            for e in items:
                if level == 1 and d == self.root and e.name == ".回收站":
                    continue
                p = Path(e.path)
                st = e.stat(follow_symlinks=False)
                row = {"path": self._rel(p), "type": "dir" if e.is_dir(follow_symlinks=False) else "file",
                       "size": _fmt_size(st.st_size), "mtime": time.strftime("%m-%d %H:%M", time.localtime(st.st_mtime))}
                entries.append(row)
                if row["type"] == "dir" and level < depth and len(entries) < 240:
                    walk(p, level + 1)

        walk(target, 1)
        return {"ok": True, "path": self._rel(target) if target != self.root else "", "entries": entries[:240], "truncated": len(entries) > 240}

    def tree(self, rel: str = "", depth: int = 2, limit: int = 140) -> dict:
        row = self.list(rel, depth)
        out, count = [], 0
        for e in row["entries"]:
            if count >= limit:
                break
            if e["type"] == "dir":
                out.append("📁 %s/" % e["path"])
            elif e["type"] == "file":
                out.append("📄 %s (%s, %s)" % (e["path"], e["size"], e["mtime"]))
                count += 1
        return {"ok": True, "text": "\n".join(out) or "（房间现在是空的）", "entries": row["entries"][:limit], "truncated": row.get("truncated") or len(row["entries"]) > limit}

    def recent(self, limit: int = 8) -> list:
        out = []
        try:
            for root, dirs, files in os.walk(self.root):
                dirs[:] = [d for d in dirs if d != ".回收站" and not d.startswith("_tmp_")]
                for fn in files:
                    if fn.startswith("_tmp_") and fn.endswith(".tmp"):
                        continue
                    p = Path(root) / fn
                    try:
                        st = p.stat()
                        if st.st_size == 0:
                            continue
                        out.append((st.st_mtime, self._rel(p), _fmt_size(st.st_size)))
                    except OSError:
                        pass
        except OSError:
            pass
        out.sort(reverse=True)
        return out[:limit]

    def read(self, rel: str) -> dict:
        p = self._resolve(rel, must_exist=True)
        if p.is_dir():
            tree = self.tree(rel, 2, 120)
            return {"ok": True, "path": self._rel(p), "is_dir": True, "content": tree["text"][:MAX_READ_CHARS], "truncated": tree["truncated"]}
        if self._is_binary(p):
            return {"ok": True, "path": self._rel(p), "is_binary": True, "size": _fmt_size(p.stat().st_size),
                    "content": "（这是图片/音视频之类的二进制文件，不能当文字读；可以移动、重命名、删除或写进笔记引用它）"}
        size = p.stat().st_size
        try:
            raw = p.read_bytes()[:MAX_TEXT_SCAN_BYTES]
        except OSError as exc:
            raise RoomError("读不了：%s" % exc)
        txt = raw.decode("utf-8-sig", "replace")
        cut = len(txt) > MAX_READ_CHARS or size > len(raw)
        if cut:
            txt = txt[:MAX_READ_CHARS] + "\n…（后面还很长，省略）"
        return {"ok": True, "path": self._rel(p), "content": txt, "size": _fmt_size(size), "truncated": cut}

    def search(self, query: str, limit: int = 20) -> dict:
        q = str(query or "").strip()
        if not q:
            raise RoomError("要搜什么？")
        ql = q.casefold()
        hits = []
        scanned = 0
        for root, dirs, files in os.walk(self.root):
            dirs[:] = [d for d in dirs if d != ".回收站" and not d.startswith("_tmp_")]
            for fn in files:
                if fn.startswith("_tmp_") and fn.endswith(".tmp"):
                    continue
                p = Path(root) / fn
                rel = self._rel(p)
                if ql in fn.casefold() or ql in rel.casefold():
                    hits.append({"path": rel, "why": "文件名"})
                else:
                    try:
                        if p.stat().st_size > MAX_TEXT_SCAN_BYTES or self._is_binary(p):
                            continue
                        txt = p.read_text(encoding="utf-8-sig", errors="replace")
                    except OSError:
                        continue
                    scanned += 1
                    i = txt.casefold().find(ql)
                    if i >= 0:
                        snip = txt[max(0, i - 25):i + len(q) + 45].replace("\n", " ")
                        hits.append({"path": rel, "why": "内容", "snippet": snip})
                if len(hits) >= limit:
                    break
            if len(hits) >= limit:
                break
        return {"ok": True, "hits": hits[:limit], "scanned": scanned}

    # ---------- write ----------
    def write(self, rel: str, text: str, append: bool = False) -> dict:
        p = self._resolve(rel)
        if p == self.root or self._in_trash(p):
            raise RoomError("这个位置不能写")
        self._check_ext(p)
        txt = "" if text is None else str(text)
        if len(txt) > MAX_WRITE_CHARS:
            raise RoomError("一次写太多了（最多 %d 字），分几次写吧" % MAX_WRITE_CHARS)
        if p.is_dir():
            raise RoomError("那里是文件夹，要给一个文件名")
        existed = p.exists()
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            # 再解析一次，防创建父目录/符号链接后位置变化
            if os.path.commonpath([str(p.resolve(strict=False)), str(self.root)]) != str(self.root):
                raise RoomError("想写出去？不行")
            if append:
                with open(p, "a", encoding="utf-8", newline="") as f:
                    f.write(txt)
            else:
                fd, tmp = tempfile.mkstemp(prefix="_tmp_", suffix=".tmp", dir=str(p.parent))
                try:
                    with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
                        f.write(txt)
                    os.replace(tmp, p)
                finally:
                    try:
                        if os.path.exists(tmp):
                            os.unlink(tmp)
                    except OSError:
                        pass
        except RoomError:
            raise
        except OSError as exc:
            raise RoomError("写不了：%s" % exc)
        return {"ok": True, "path": self._rel(p), "chars": len(txt), "created": not existed, "appended": append}

    def mkdir(self, rel: str) -> dict:
        p = self._resolve(rel)
        if p == self.root or self._in_trash(p):
            raise RoomError("这个位置不能建")
        if p.exists():
            if p.is_dir():
                return {"ok": True, "path": self._rel(p), "existed": True}
            raise RoomError("那里已经有个文件叫这个名字")
        try:
            p.mkdir(parents=True, exist_ok=False)
        except OSError as exc:
            raise RoomError("建文件夹失败：%s" % exc)
        return {"ok": True, "path": self._rel(p), "created": True}

    def move(self, src: str, dst: str) -> dict:
        s = self._resolve(src, must_exist=True)
        d = self._resolve(dst)
        if s == self.root or d == self.root or self._in_trash(s) or self._in_trash(d):
            raise RoomError("根目录和回收站不能这么搬")
        self._check_ext(d)
        if d.exists():
            raise RoomError("目标已经存在：%s（要覆盖就先删它）" % self._rel(d))
        try:
            d.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(s), str(d))
        except OSError as exc:
            raise RoomError("搬不动：%s" % exc)
        return {"ok": True, "from": self._rel(s), "to": self._rel(d)}

    def copy(self, src: str, dst: str) -> dict:
        s = self._resolve(src, must_exist=True)
        d = self._resolve(dst)
        if d == self.root or self._in_trash(d):
            raise RoomError("不能复制到这里")
        self._check_ext(d)
        if not s.exists():
            raise RoomError("源不存在")
        if d.exists():
            raise RoomError("目标已经存在：%s" % self._rel(d))
        try:
            d.parent.mkdir(parents=True, exist_ok=True)
            if s.is_dir():
                shutil.copytree(s, d)
            else:
                shutil.copy2(s, d)
        except OSError as exc:
            raise RoomError("复制不了：%s" % exc)
        return {"ok": True, "from": self._rel(s), "to": self._rel(d)}

    def delete(self, rel: str) -> dict:
        p = self._resolve(rel, must_exist=True)
        if p == self.root:
            raise RoomError("房间根目录不能删")
        if self._in_trash(p):
            raise RoomError("回收站里的东西不再用这里删；真不要了可以让老大清理")
        trash_root = self.root / ".回收站"
        stamp = time.strftime("%Y%m%d-%H%M%S")
        base = trash_root / stamp
        try:
            trash_root.mkdir(parents=True, exist_ok=True)
            dest = base / self._rel(p)
            i = 2
            while dest.exists():
                dest = trash_root / ("%s-%d" % (stamp, i)) / self._rel(p)
                i += 1
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(p), str(dest))
        except OSError as exc:
            raise RoomError("删不了：%s" % exc)
        return {"ok": True, "path": self._rel(p), "trash": self._rel(dest), "recoverable": True}
