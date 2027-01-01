# -*- coding: utf-8 -*-
r"""拖放代理（普通权限）：替桌宠接住从资源管理器 / 浏览器拖过来的文件、文件夹、链接、文字。

为什么需要它
------------
桌宠是**管理员权限**跑的，而 Windows 的 UIPI 规定「低权限进程不能往高权限窗口拖东西」——
Explorer / Edge 是普通权限，所以文件拖到她身上一个消息都到不了（`[drag-in]` 一行都没有）。
这是系统限制，换多少种拖放写法都没用（2026-11-29 早上折腾了半天就是这个原因）。

所以：这个代理窗口用**普通权限**跑（由 key_helper 拉起来，key_helper 也是普通权限），
盖在她身上、平时穿透；左键按住拖东西时它才「变实」接住，然后把路径/链接写进
`cmd.jsonl` 交给桌宠去归档。

日志
----
`<网关目录>\logs\drop_proxy.log`（UTF-8，带时间，超过 2MB 自己轮转）。
拖了没反应就翻这个日志：`[enter]` = 有东西进到代理窗口；`[drop]` = 松手拿到了什么；
`[取]->` = 已经写进 cmd.jsonl。一行都没有 = 代理窗口没被当成拖放目标（见 `[top]`）。
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as w
import json
import os
import sys
import time

from PySide6.QtCore import Qt, QTimer, QAbstractNativeEventFilter
from PySide6.QtWidgets import QApplication, QWidget

BASE = os.path.dirname(os.path.abspath(__file__))
CMD_FILE = os.environ.get("PAOPAO_PET_CMD_FILE") or os.path.abspath(
    os.path.join(BASE, "..", "pet", "cmd.jsonl"))
LOCK_FILE = os.path.join(BASE, "drop_proxy.pid")
LOG_FILE = os.path.join(BASE, "logs", "drop_proxy.log")
PAUSE_FILE = os.path.join(BASE, "drop_proxy.pause")
PET_TITLE = "泡泡桌宠"
GWL_EXSTYLE = -20
WS_EX_TRANSPARENT = 0x00000020
WS_EX_LAYERED = 0x00080000
WS_EX_TOOLWINDOW = 0x00000080
VK_LBUTTON = 0x01

user32 = ctypes.windll.user32

# --- 64 位下不声明 argtypes 会被截断成 32 位（HWND 是 64 位）----------------
user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.GetWindowLongPtrW.argtypes = [w.HWND, ctypes.c_int]
user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.SetWindowLongPtrW.argtypes = [w.HWND, ctypes.c_int, ctypes.c_ssize_t]
user32.SetWindowPos.argtypes = [w.HWND, w.HWND, ctypes.c_int, ctypes.c_int,
                                ctypes.c_int, ctypes.c_int, ctypes.c_uint]
user32.GetWindowRect.argtypes = [w.HWND, ctypes.POINTER(w.RECT)]
user32.GetAncestor.argtypes = [w.HWND, ctypes.c_uint]
user32.GetAncestor.restype = w.HWND
user32.WindowFromPoint.argtypes = [w.POINT]
user32.WindowFromPoint.restype = w.HWND
user32.GetWindowTextW.argtypes = [w.HWND, w.LPWSTR, ctypes.c_int]
user32.GetWindowTextLengthW.argtypes = [w.HWND]
user32.IsWindowVisible.argtypes = [w.HWND]
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short
user32.GetCursorPos.argtypes = [ctypes.POINTER(w.POINT)]
user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]


def _log(msg: str) -> None:
    line = "%s [drop-proxy] %s" % (time.strftime("%H:%M:%S"), msg)
    print(line, flush=True)
    try:
        try:
            if os.path.getsize(LOG_FILE) > 2 * 1024 * 1024:
                os.replace(LOG_FILE, LOG_FILE + ".1")
        except OSError:
            pass
        os.makedirs(os.path.dirname(LOG_FILE), exist_ok=True)
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def _title(h) -> str:
    n = user32.GetWindowTextLengthW(h)
    if n <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(h, buf, n + 1)
    return buf.value


def pet_rect():
    """桌宠窗口的真实屏幕矩形（按标题找，跟着她走）。物理像素。"""
    found = []
    CB = ctypes.WINFUNCTYPE(ctypes.c_bool, w.HWND, w.LPARAM)

    def cb(h, _l):
        if _title(h) == PET_TITLE and user32.IsWindowVisible(h):
            r = w.RECT()
            if user32.GetWindowRect(h, ctypes.byref(r)):
                found.append((r.left, r.top, r.right - r.left, r.bottom - r.top))
        return True

    user32.EnumWindows(CB(cb), 0)
    return found[0] if found else None


def top_window_at(x: int, y: int):
    """光标底下真正会被拖放命中的人是谁（跳过穿透窗口）。"""
    h = user32.WindowFromPoint(w.POINT(int(x), int(y)))
    root = user32.GetAncestor(h, 2) if h else 0      # GA_ROOT
    return int(root or 0), _title(root) if root else ""


class _ShellDrop(QAbstractNativeEventFilter):
    """接 shell 的 WM_DROPFILES。Qt 的 OLE 在透明分层窗口上不一定投递，这条更稳。"""

    WM_DROPFILES = 0x0233

    def __init__(self, proxy):
        super().__init__()
        self.proxy = proxy

    def nativeEventFilter(self, event_type, message):  # noqa: N802
        try:
            if event_type in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
                msg = w.MSG.from_address(int(message))
                if msg.message == self.WM_DROPFILES:
                    self.proxy.on_shell_drop(msg.wParam)
                    return True, 0
        except Exception as exc:  # noqa: BLE001
            _log("原生过滤器出错：%s" % exc)
        return False, 0


class Proxy(QWidget):
    def __init__(self):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_NoSystemBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAcceptDrops(True)
        self._down_since = 0.0
        self._down_pt = None
        self._armed = False
        self._armed_at = 0.0
        self._rect = None
        self.resize(8, 8)
        self.show()
        self._set_through(True)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(50)

    # ---------------- 穿透 ----------------
    def _set_through(self, on: bool) -> None:
        try:
            h = w.HWND(int(self.winId()))
            ex = int(user32.GetWindowLongPtrW(h, GWL_EXSTYLE))
            if on:
                ex |= WS_EX_TRANSPARENT | WS_EX_LAYERED
            else:
                ex = (ex & ~WS_EX_TRANSPARENT) | WS_EX_LAYERED
            user32.SetWindowLongPtrW(h, GWL_EXSTYLE, ex)
        except Exception as exc:  # noqa: BLE001
            _log("设穿透失败：%s" % exc)

    def _raise_top(self) -> None:
        try:
            user32.SetWindowPos(w.HWND(int(self.winId())), w.HWND(-1), 0, 0, 0, 0,
                                0x0001 | 0x0002 | 0x0010)   # NOSIZE|NOMOVE|NOACTIVATE
        except Exception:  # noqa: BLE001
            pass

    # ---------------- 每 50ms ----------------
    def _tick(self) -> None:
        rc = pet_rect()
        if not rc:
            if self.isVisible():
                self.hide()
            return
        # GetWindowRect 给物理像素，Qt 的 setGeometry 要逻辑像素（屏幕 125% 缩放）
        dpr = float(self.devicePixelRatioF() or 1.0)
        x, y, ww, hh = (int(round(rc[0] / dpr)), int(round(rc[1] / dpr)),
                        int(round(rc[2] / dpr)), int(round(rc[3] / dpr)))
        if self.geometry().getRect() != (x, y, ww, hh):
            self.setGeometry(x, y, ww, hh)
            self._rect = (x, y, ww, hh)
        self._raise_top()      # 她每 3 秒会自己置顶一次，代理得跟着压回去
        if not self.isVisible():
            self.show()

        # 2027-01-01：饭碗/抚摸手是桌宠**内部**拖拽（自定义 MIME）；如果代理还盖在最上面
        # 抢成 OLE 落点，会把这两个拖放吃掉。内部拖拽开始时桌宠放一个 pause 文件，
        # 这里看到就保持穿透让开；拖完文件删掉。超过 30 秒的旧文件当作崩溃残留忽略。
        paused = False
        try:
            paused = bool(os.path.exists(PAUSE_FILE)
                          and time.time() - os.path.getmtime(PAUSE_FILE) < 30.0)
        except OSError:
            paused = False
        if paused and self._armed:
            self._armed = False
            self._set_through(True)
            _log("[pause] 内部拖拽进行中，代理让开")

        try:
            down = bool(user32.GetAsyncKeyState(VK_LBUTTON) & 0x8000)
        except Exception:  # noqa: BLE001
            down = False
        now = time.time()
        pt = w.POINT()
        try:
            user32.GetCursorPos(ctypes.byref(pt))
        except Exception:  # noqa: BLE001
            pt.x = pt.y = 0
        if down:
            if not self._down_since:
                self._down_since = now
                self._down_pt = (pt.x, pt.y)
        else:
            self._down_since = 0.0
            self._down_pt = None
        # 只按鼠标左键还不算拖：**还要真的移动过 8 个像素**。
        # 不然老大在她身上按住 0.2 秒（想聊天、想摸她）也会被判成拖放，
        # 代理一「变实」，松手那一下就被代理吃掉，她会以为按键还按着（2026-11-29 加）。
        moved = 0
        if self._down_pt:
            moved = max(abs(pt.x - self._down_pt[0]), abs(pt.y - self._down_pt[1]))
        arm = bool(not paused and down and self._down_since and now - self._down_since >= 0.12
                   and moved >= 8)
        if arm != self._armed:
            self._armed = arm
            self._set_through(not arm)
            if arm:
                self._armed_at = now
                top, ttl = top_window_at(pt.x, pt.y)
                mine = int(self.winId())
                _log("[arm] 接住（窗口 %s，已移动 %dpx）光标底下是 hwnd=%s %r %s"
                     % ((x, y, ww, hh), moved, hex(top), ttl,
                        "＝就是我自己" if top == mine else "≠ 不是我（可能被盖住了）"))
            else:
                _log("[arm] 让开")

    def showEvent(self, e) -> None:  # noqa: N802
        super().showEvent(e)
        try:
            ctypes.windll.shell32.DragAcceptFiles(w.HWND(int(self.winId())), True)
            _log("[init] 已登记接文件（DragAcceptFiles）")
        except Exception as exc:  # noqa: BLE001
            _log("[init] DragAcceptFiles 失败：%s" % exc)

    def paintEvent(self, e) -> None:  # noqa: N802
        """必须画一层 alpha=1 的底色（2026-11-29 找到的真凶）。

        分层窗口（WA_TranslucentBackground）里 **alpha=0 的像素不参与命中测试**：
        整块窗都是 0 alpha 时，OLE 拖放问「这一点底下是谁」根本看不见它，
        拖到她身上就落回桌面 —— 表现就是「拖了没反应」，日志里连 `[enter]` 都没有。
        画 1/255 的黑谁也看不出来，但它变成「实心」的一层，拖放才认得它。
        """
        from PySide6.QtGui import QColor, QPainter

        p = QPainter(self)
        p.fillRect(self.rect(), QColor(0, 0, 0, 1))

    # ---------------- shell 那条路（WM_DROPFILES） ----------------
    def on_shell_drop(self, hdrop) -> None:
        shell32 = ctypes.windll.shell32
        shell32.DragQueryFileW.restype = ctypes.c_uint
        shell32.DragQueryFileW.argtypes = [ctypes.c_void_p, ctypes.c_uint,
                                           ctypes.c_wchar_p, ctypes.c_uint]
        shell32.DragFinish.argtypes = [ctypes.c_void_p]
        try:
            h = ctypes.c_void_p(int(hdrop))
            n = int(shell32.DragQueryFileW(h, 0xFFFFFFFF, None, 0))
            paths = []
            for i in range(n):
                ln = int(shell32.DragQueryFileW(h, i, None, 0))
                if ln <= 0:
                    continue
                buf = ctypes.create_unicode_buffer(ln + 1)
                got = int(shell32.DragQueryFileW(h, i, buf, ln + 1))
                if got:
                    paths.append(buf.value)
            shell32.DragFinish(h)
            _log("[drop-shell] 拿到 %d 个：%s" % (len(paths), paths[:3]))
            self._forward(paths, [], "")
        except Exception as exc:  # noqa: BLE001
            _log("[drop-shell] 失败：%s" % exc)

    # ---------------- OLE 那条路（Qt） ----------------
    def dragEnterEvent(self, e) -> None:  # noqa: N802
        try:
            md = e.mimeData()
            kinds = []
            if md.hasUrls():
                kinds.append("urls=%d" % len(md.urls()))
            if md.hasText():
                kinds.append("text=%d" % len(str(md.text() or "")))
            _log("[enter] %s" % (" ".join(kinds) or "空负载"))
            if md.hasUrls() or md.hasText():
                e.acceptProposedAction()
        except Exception as exc:  # noqa: BLE001
            _log("[enter] 出错：%s" % exc)

    def dragMoveEvent(self, e) -> None:  # noqa: N802
        e.acceptProposedAction()

    def dropEvent(self, e) -> None:  # noqa: N802
        paths, links, text = [], [], ""
        try:
            md = e.mimeData()
            for url in md.urls():
                p = url.toLocalFile()
                if p:
                    paths.append(p)
                elif url.scheme() in ("http", "https"):
                    links.append(url.toString())
            if not paths and not links and md.hasText():
                text = str(md.text() or "").strip()[:2000]
            e.acceptProposedAction()
        except Exception as exc:  # noqa: BLE001
            _log("[drop] 取内容失败：%s" % exc)
        _log("[drop] 文件 %d / 链接 %d / 文字 %d" % (len(paths), len(links), len(text)))
        self._forward(paths, links, text)
        self._disarm()

    def _disarm(self) -> None:
        self._armed = False
        self._down_since = 0.0
        self._set_through(True)

    @staticmethod
    def _forward(paths, links, text) -> None:
        lines = []
        for p in paths:
            lines.append({"diag": "feed", "path": p})
        for u in links:
            lines.append({"diag": "link", "url": u})
        if text and not paths and not links:
            # 2026-12-15 晚：文字统一交给桌宠的 _on_drop_text 判断——
            # 以前固定转成 note，拖「白饭」会被当笔记收下（「这段我记下了」），不喂饭。
            lines.append({"diag": "drop_text", "text": text})
        if not lines:
            _log("[取]-> 没东西可交")
            return
        try:
            with open(CMD_FILE, "a", encoding="utf-8") as f:
                for ln in lines:
                    f.write(json.dumps(ln, ensure_ascii=False) + "\n")
            _log("[取]-> 已交给桌宠 %d 条" % len(lines))
        except OSError as exc:
            _log("[取]-> 写 cmd.jsonl 失败：%s" % exc)


def _single_instance() -> bool:
    """已经有一个在跑就不再起第二个。"""
    try:
        if os.path.exists(LOCK_FILE):
            with open(LOCK_FILE, "r", encoding="utf-8") as f:
                pid = int((f.read() or "0").strip() or 0)
            if pid:
                h = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)
                if h:
                    ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(h))
                    return False
    except Exception:  # noqa: BLE001
        pass
    try:
        with open(LOCK_FILE, "w", encoding="utf-8") as f:
            f.write(str(os.getpid()))
    except OSError:
        pass
    return True


def main() -> int:
    if not _single_instance():
        _log("已经有一个在跑了，这第二个退出")
        return 0
    app = QApplication(sys.argv)
    proxy = Proxy()
    try:
        # 必须留着引用！PySide 的过滤器被回收后就不生效了（踩过）
        proxy._shell_filter = _ShellDrop(proxy)
        app.installNativeEventFilter(proxy._shell_filter)
        _log("[init] 原生过滤器装好了")
    except Exception as exc:  # noqa: BLE001
        _log("[init] 装原生过滤器失败：%s" % exc)
    _log("[init] 起来了（pid=%s）" % os.getpid())
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
