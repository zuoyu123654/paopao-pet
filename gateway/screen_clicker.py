# -*- coding: utf-8 -*-
"""在屏幕上找按钮并点它。

找的顺序：
1. UI 自动化（uiautomation）：按控件名精确匹配，再按「名字里包含」模糊匹配；
2. 都不行就返回 None，由调用方决定怎么交代。

坐标一律用 UIA 给的物理像素，不做 DPI 换算（UIA 本身就是物理坐标）。
"""
from __future__ import annotations

import ctypes
import time

try:
    import uiautomation as auto
except Exception:  # noqa: BLE001
    auto = None

_user32 = ctypes.windll.user32


def _center(rect):
    try:
        return int(rect.xcenter()), int(rect.ycenter())
    except Exception:  # noqa: BLE001
        left, top = int(rect.left), int(rect.top)
        return left + max(1, int(rect.width()) // 2), top + max(1, int(rect.height()) // 2)


def _walk(node, depth=0, limit=14):
    if depth > limit:
        return None
    try:
        children = node.GetChildren()
    except Exception:  # noqa: BLE001
        return None
    for child in children:
        yield child
        yield from _walk(child, depth + 1, limit)


def find_target(label: str, timeout: float = 2.0, buttons_only: bool = True):
    """在当前前台窗口里找名字含 label 的控件。

    返回 (x, y, 控件名)；找不到返回 None。
    """
    label = str(label or "").strip()
    if not label or auto is None:
        return None
    try:
        root = auto.GetForegroundControl()
    except Exception:  # noqa: BLE001
        return None
    if root is None:
        return None

    # 1) 精确名
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            ctrl = root.Control(Name=label, searchDepth=15)
            if ctrl is not None and ctrl.Exists(0.2):
                rect = ctrl.BoundingRectangle
                if rect.width() > 0 and rect.height() > 0:
                    x, y = _center(rect)
                    return x, y, label
        except Exception:  # noqa: BLE001
            pass
        time.sleep(0.15)

    # 2) 名字里包含（优先按钮）
    try:
        for ctrl in _walk(root):
            try:
                name = (ctrl.Name or "").strip()
                if not name or label not in name:
                    continue
                ctype = str(getattr(ctrl, "ControlTypeName", "") or "")
                if buttons_only and "Button" not in ctype:
                    continue
                rect = ctrl.BoundingRectangle
                if rect.width() <= 0 or rect.height() <= 0:
                    continue
                x, y = _center(rect)
                return x, y, name
            except Exception:  # noqa: BLE001
                continue
    except Exception:  # noqa: BLE001
        pass
    return None


def is_foreground_alive() -> bool:
    try:
        return auto is not None and auto.GetForegroundControl() is not None
    except Exception:  # noqa: BLE001
        return False


def click_at(x: int, y: int, settle: float = 0.08) -> bool:
    """真实鼠标点一下（物理像素）。"""
    try:
        _user32.SetCursorPos(int(x), int(y))
        time.sleep(settle)
        _user32.mouse_event(0x0002, 0, 0, 0, 0)  # left down
        time.sleep(0.04)
        _user32.mouse_event(0x0004, 0, 0, 0, 0)  # left up
        return True
    except Exception:  # noqa: BLE001
        return False


def window_rect():
    """前台窗口的物理像素矩形 (left, top, right, bottom)，给桌宠选落点用。"""
    try:
        root = auto.GetForegroundControl()
        if root is None:
            return None
        rect = root.BoundingRectangle
        return int(rect.left), int(rect.top), int(rect.right), int(rect.bottom)
    except Exception:  # noqa: BLE001
        return None


# ---------------- 键盘（照 dsh-screen 的 KEYEVENTF_UNICODE 做法） ----------------
KEYEVENTF_UNICODE = 0x0004
KEYEVENTF_KEYUP = 0x0002
INPUT_KEYBOARD = 1


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", ctypes.c_ushort),
        ("wScan", ctypes.c_ushort),
        ("dwFlags", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("dwExtraInfo", ctypes.c_void_p),
    ]


class _INPUT(ctypes.Structure):
    class _U(ctypes.Union):
        _fields_ = [("ki", _KEYBDINPUT), ("pad", ctypes.c_byte * 32)]

    _anonymous_ = ("u",)
    _fields_ = [("type", ctypes.c_ulong), ("u", _U)]


def _send_key_event(vk=0, scan=0, flags=0) -> None:
    inp = _INPUT(type=INPUT_KEYBOARD)
    inp.ki = _KEYBDINPUT(vk, scan, flags, 0, None)
    _user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(_INPUT))


def type_text(text: str, char_delay: float = 0.0) -> bool:
    """逐字打进去。走 KEYEVENTF_UNICODE，中文不依赖输入法。"""
    try:
        for ch in str(text or ""):
            code = ord(ch)
            _send_key_event(0, code, KEYEVENTF_UNICODE)
            _send_key_event(0, code, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP)
            if char_delay > 0:
                time.sleep(char_delay)
        return True
    except Exception:  # noqa: BLE001
        return False


_VK = {
    "enter": 0x0D, "return": 0x0D, "tab": 0x09, "esc": 0x1B, "escape": 0x1B,
    "space": 0x20, "backspace": 0x08, "delete": 0x2E, "del": 0x2E,
    "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
    "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22,
    "ctrl": 0x11, "control": 0x11, "shift": 0x10, "alt": 0x12, "win": 0x5B,
    "f1": 0x70, "f2": 0x71, "f3": 0x72, "f4": 0x73, "f5": 0x74, "f6": 0x75,
    "f7": 0x76, "f8": 0x77, "f9": 0x78, "f10": 0x79, "f11": 0x7A, "f12": 0x7B,
}


def _vk_of(key: str) -> int:
    k = str(key or "").strip().lower()
    if k in _VK:
        return _VK[k]
    if len(k) == 1:
        return ord(k.upper())
    return 0


def hotkey(keys) -> bool:
    """按组合键，比如 ["ctrl","s"] 或 ["enter"]。"""
    vks = [v for v in (_vk_of(k) for k in keys) if v]
    if not vks:
        return False
    try:
        for vk in vks:
            _send_key_event(vk, 0, 0)
        for vk in reversed(vks):
            _send_key_event(vk, 0, KEYEVENTF_KEYUP)
        return True
    except Exception:  # noqa: BLE001
        return False


def press_key(key: str) -> bool:
    return hotkey([key])


# ---------------- OCR 兜底（UIA 看不到的按钮靠它找） ----------------
_OCR_OK = False
try:
    from winsdk.windows.media.ocr import OcrEngine  # noqa: F401
    from winsdk.windows.storage import StorageFile, FileAccessMode
    from winsdk.windows.graphics.imaging import BitmapDecoder

    _OCR_OK = True
except Exception:  # noqa: BLE001
    _OCR_OK = False


async def _ocr_words_async(path: str):
    from winsdk.windows.media.ocr import OcrEngine
    from winsdk.windows.storage import StorageFile, FileAccessMode
    from winsdk.windows.graphics.imaging import BitmapDecoder

    f = await StorageFile.get_file_from_path_async(path)
    stream = await f.open_async(FileAccessMode.READ)
    decoder = await BitmapDecoder.create_async(stream)
    bmp = await decoder.get_software_bitmap_async()
    engine = OcrEngine.try_create_from_user_profile_languages()
    if engine is None:
        return []
    result = await engine.recognize_async(bmp)
    rows = []
    for line in result.lines:
        ws = list(line.words)
        if not ws:
            continue
        text = "".join(w.text for w in ws)
        rs = [w.bounding_rect for w in ws]
        left = min(int(r.x) for r in rs)
        top = min(int(r.y) for r in rs)
        right = max(int(r.x + r.width) for r in rs)
        bottom = max(int(r.y + r.height) for r in rs)
        rows.append((text, left, top, right - left, bottom - top))
    return rows


def ocr_find(label: str, region=None):
    """截图 OCR 找文字。返回 (x, y, 匹配文字)；找不到 None。

    region 是 (left, top, right, bottom) 物理像素；不传就整屏。
    """
    if not _OCR_OK or not label:
        return None
    import asyncio
    import tempfile
    from pathlib import Path

    from PIL import ImageGrab

    off_x, off_y = 0, 0
    try:
        if region:
            im = ImageGrab.grab(bbox=tuple(int(v) for v in region))
            off_x, off_y = int(region[0]), int(region[1])
        else:
            im = ImageGrab.grab()
    except Exception:  # noqa: BLE001
        return None
    tmp = Path(tempfile.gettempdir()) / "paopao_ocr.png"
    try:
        im.convert("RGB").save(tmp, "PNG")
        words = asyncio.run(_ocr_words_async(str(tmp)))
    except Exception:  # noqa: BLE001
        return None
    # 只认「整行就是这几个字」的：按钮文字短，避免把聊天里提到「保存」的那句当真
    want = label.strip().replace(" ", "")
    for text, x, y, w, h in words:
        got = str(text or "").strip().replace(" ", "").rstrip(":：")
        if not got or len(got) > 12:
            continue
        if got == want:
            return off_x + x + w // 2, off_y + y + h // 2, text
    return None


if __name__ == "__main__":
    import sys

    sys.stdout.reconfigure(encoding="utf-8")
    print("foreground:", window_rect())
    print("find 确定:", find_target("确定"))
