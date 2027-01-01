# -*- coding: utf-8 -*-
"""她画画：打开「画图」，用真鼠标拖出线条，再把画布截下来存成 PNG。

不依赖画图自己的保存对话框（新版是 UWP 选择器，不好驱动），
画完直接截画布——存下来的就是她画的那张。
"""
from __future__ import annotations

from roomfs import ROOM_DIR, STATE_DIR

import ctypes
import ctypes.wintypes as wt
import math
import os
import subprocess
import time

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32

SW_MAXIMIZE = 3
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004


def _window_rect(hwnd: int):
    r = wt.RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(r)):
        return None
    return (r.left, r.top, r.right - r.left, r.bottom - r.top)


def _class_name(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buf, 256)
    return buf.value


def _title(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(256)
    user32.GetWindowTextW(hwnd, buf, 256)
    return buf.value


def find_paint():
    """找「画图」窗口（新版是 ApplicationFrameWindow + 标题里有「画图」）。"""
    found = []

    def cb(hwnd, _):
        if not user32.IsWindowVisible(hwnd):
            return True
        cls = _class_name(hwnd)
        # 只认画图本体；ApplicationFrameWindow 之类的壳一个都不碰
        if cls == "MSPaintApp":
            found.append((hwnd, "paint"))
        return True

    proto = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    user32.EnumWindows(proto(cb), 0)
    return found[0] if found else (0, "")


def open_paint(wait: float = 6.0):
    """打开画图并最大化，返回 (hwnd, 画布矩形)。"""
    hwnd, kind = find_paint()
    if not hwnd:
        for cmd in (["cmd", "/c", "start", "", "ms-paint:"], ["mspaint"]):
            try:
                subprocess.Popen(cmd, close_fds=True)
                break
            except OSError:
                continue
        deadline = time.time() + wait
        while time.time() < deadline:
            time.sleep(0.4)
            hwnd, kind = find_paint()
            if hwnd:
                break
    if not hwnd:
        return 0, None
    try:
        user32.ShowWindow(hwnd, SW_MAXIMIZE)
        user32.SetForegroundWindow(hwnd)
    except Exception:  # noqa: BLE001
        pass
    time.sleep(1.2)
    rect = _window_rect(hwnd)
    if not rect:
        return hwnd, None
    x, y, w, h = rect
    # 新画图：上面有一条工具栏，画布在下半边
    top = y + int(h * 0.22)
    return hwnd, (x + 8, top, w - 16, y + h - top - 8)


MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_ABSOLUTE = 0x8000


def _move(x: int, y: int) -> None:
    """绝对坐标移动（比 SetCursorPos 更容易被画图认成拖动）。"""
    sw = user32.GetSystemMetrics(0) or 1920
    sh = user32.GetSystemMetrics(1) or 1080
    nx = int(max(0, min(x, sw - 1)) * 65535 / (sw - 1))
    ny = int(max(0, min(y, sh - 1)) * 65535 / (sh - 1))
    user32.mouse_event(MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE, nx, ny, 0, 0)


def _down() -> None:
    user32.mouse_event(MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)


def _up() -> None:
    user32.mouse_event(MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)


def stroke(points, step: float = 6.0) -> None:
    """按一串点画一条线（点之间插值，别画成折线跳点）。"""
    if not points:
        return
    _move(*points[0])
    time.sleep(0.05)
    _up()                 # 先把可能卡住的左键松开
    time.sleep(0.03)
    _down()
    for (x1, y1), (x2, y2) in zip(points, points[1:]):
        dist = math.hypot(x2 - x1, y2 - y1)
        n = max(1, int(dist / step))
        for i in range(1, n + 1):
            _move(x1 + (x2 - x1) * i / n, y1 + (y2 - y1) * i / n)
            time.sleep(0.018)
    time.sleep(0.06)
    _up()
    time.sleep(0.05)


def _shape_fish(cx, cy, s):
    """一条小鱼：身体 + 尾巴 + 眼睛。"""
    body = []
    for i in range(41):
        a = 2 * math.pi * i / 40
        body.append((cx + s * math.cos(a), cy + s * 0.62 * math.sin(a)))
    tail = [(cx - s * 0.95, cy), (cx - s * 1.55, cy - s * 0.5),
            (cx - s * 1.55, cy + s * 0.5), (cx - s * 0.95, cy)]
    eye = []
    for i in range(13):
        a = 2 * math.pi * i / 12
        eye.append((cx + s * 0.45 + s * 0.09 * math.cos(a),
                    cy - s * 0.15 + s * 0.09 * math.sin(a)))
    mouth = [(cx + s * 0.75, cy + s * 0.05), (cx + s * 0.98, cy + s * 0.12)]
    return [body, tail, eye, mouth]


def _shape_whale(cx, cy, s):
    body = []
    for i in range(41):
        a = 2 * math.pi * i / 40
        body.append((cx + s * 1.15 * math.cos(a), cy + s * 0.7 * math.sin(a)))
    tail = [(cx - s * 1.05, cy), (cx - s * 1.6, cy - s * 0.55),
            (cx - s * 1.6, cy + s * 0.55), (cx - s * 1.05, cy)]
    spout = [(cx + s * 0.15, cy - s * 0.62), (cx + s * 0.1, cy - s * 1.05),
             (cx + s * 0.35, cy - s * 1.25)]
    eye = []
    for i in range(13):
        a = 2 * math.pi * i / 12
        eye.append((cx + s * 0.6 + s * 0.08 * math.cos(a),
                    cy - s * 0.12 + s * 0.08 * math.sin(a)))
    return [body, tail, spout, eye]


def _shape_star(cx, cy, s):
    pts = []
    for i in range(11):
        a = -math.pi / 2 + math.pi * i / 5
        r = s if i % 2 == 0 else s * 0.45
        pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    return [pts]


def _shape_house(cx, cy, s):
    box = [(cx - s, cy + s * 0.9), (cx - s, cy - s * 0.1),
           (cx + s, cy - s * 0.1), (cx + s, cy + s * 0.9), (cx - s, cy + s * 0.9)]
    roof = [(cx - s * 1.1, cy - s * 0.1), (cx, cy - s * 0.95), (cx + s * 1.1, cy - s * 0.1)]
    door = [(cx - s * 0.25, cy + s * 0.9), (cx - s * 0.25, cy + s * 0.25),
            (cx + s * 0.25, cy + s * 0.25), (cx + s * 0.25, cy + s * 0.9)]
    return [box, roof, door]


def _shape_heart(cx, cy, s):
    pts = []
    for i in range(41):
        t = 2 * math.pi * i / 40
        x = 16 * math.sin(t) ** 3
        y = 13 * math.cos(t) - 5 * math.cos(2 * t) - 2 * math.cos(3 * t) - math.cos(4 * t)
        pts.append((cx + x * s / 16.0, cy - y * s / 16.0))
    return [pts]


SHAPES = {"鱼": _shape_fish, "鲸": _shape_whale, "星": _shape_star,
          "房": _shape_house, "心": _shape_heart}


def pick_shape(what: str):
    what = str(what or "")
    for k, fn in SHAPES.items():
        if k in what:
            return fn, k
    return _shape_fish, "鱼"


def snapshot(rect, path: str) -> bool:
    """把画布那块截下来存成 PNG。"""
    from PIL import ImageGrab
    x, y, w, h = rect
    try:
        img = ImageGrab.grab(bbox=(x, y, x + w, y + h))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        img.save(path)
        return True
    except Exception:  # noqa: BLE001
        return False



# ---------------- 后台画（PostMessage，不动真鼠标） ----------------
WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
MK_LBUTTON = 0x0001


def _child_by_class(parent: int, want: str) -> int:
    child = user32.GetWindow(parent, 5)          # GW_CHILD
    while child:
        if _class_name(child) == want:
            return child
        child = user32.GetWindow(child, 2)       # GW_HWNDNEXT
    return 0


def _client_origin(hwnd: int):
    r = wt.RECT()
    if not user32.GetClientRect(hwnd, ctypes.byref(r)):
        return 0, 0
    pt = wt.POINT(0, 0)
    user32.ClientToScreen(hwnd, ctypes.byref(pt))
    return pt.x, pt.y


def _post_stroke(hwnd: int, ox: int, oy: int, points, step: float = 4.0) -> None:
    """把屏幕坐标换成窗口客户区坐标，用消息发进去。"""
    def lp(x, y):
        return (int(y) << 16) | (int(x) & 0xFFFF)

    if not points:
        return
    x0, y0 = int(points[0][0] - ox), int(points[0][1] - oy)
    user32.PostMessageW(hwnd, WM_MOUSEMOVE, 0, lp(x0, y0))
    time.sleep(0.02)
    user32.PostMessageW(hwnd, WM_LBUTTONDOWN, MK_LBUTTON, lp(x0, y0))
    for (x1, y1), (x2, y2) in zip(points, points[1:]):
        dist = math.hypot(x2 - x1, y2 - y1)
        n = max(1, int(dist / step))
        for i in range(1, n + 1):
            x = int(x1 + (x2 - x1) * i / n - ox)
            y = int(y1 + (y2 - y1) * i / n - oy)
            user32.PostMessageW(hwnd, WM_MOUSEMOVE, MK_LBUTTON, lp(x, y))
            time.sleep(0.008)
    xl, yl = int(points[-1][0] - ox), int(points[-1][1] - oy)
    user32.PostMessageW(hwnd, WM_LBUTTONUP, 0, lp(xl, yl))
    time.sleep(0.05)



# ---------------- 桌宠让路 ----------------
SWP_NOSIZE = 0x0001
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010


def _proc_name(pid: int) -> str:
    try:
        import subprocess
        out = subprocess.run(["tasklist", "/FI", "PID eq %d" % pid, "/FO", "CSV", "/NH"],
                             capture_output=True, text=True, timeout=8).stdout
        return out.strip().split(",")[0].strip('"')
    except Exception:  # noqa: BLE001
        return ""


def find_pet_window():
    """找桌宠的窗口：小、在屏幕上、进程是 python。"""
    cands = []

    def cb(hwnd, _):
        if not user32.IsWindowVisible(hwnd) or not user32.IsWindowEnabled(hwnd):
            return True
        r = wt.RECT()
        if not user32.GetWindowRect(hwnd, ctypes.byref(r)):
            return True
        w, h = r.right - r.left, r.bottom - r.top
        if not (120 <= w <= 700 and 120 <= h <= 700):
            return True
        if _class_name(hwnd) in ("MSPaintApp", "ApplicationFrameWindow"):
            return True
        pid = wt.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        nm = _proc_name(pid.value).lower()
        if "python" not in nm:
            return True
        cands.append((hwnd, (r.left, r.top, w, h)))
        return True

    proto = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    user32.EnumWindows(proto(cb), 0)
    if not cands:
        return 0, None
    cands.sort(key=lambda x: -(x[1][2] * x[1][3]))
    return cands[0]


def park_pet(rect):
    """把桌宠挪到屏幕外面去，免得她画的时候点到它自己。"""
    hwnd, on = find_pet_window()
    if not hwnd or not on:
        return 0, None
    x, y, w, h = on
    if rect:
        rx, ry, rw, rh = rect
        if x + w < rx or y + h < ry or x > rx + rw or y > ry + rh:
            return 0, None            # 没挡着，不用挪
    try:
        user32.SetWindowPos(hwnd, 0, -4000, -4000, 0, 0,
                            SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE)
        time.sleep(0.3)
        return hwnd, on
    except Exception:  # noqa: BLE001
        return 0, None


def unpark_pet(hwnd: int, on) -> None:
    if not hwnd or not on:
        return
    try:
        x, y, _w, _h = on
        user32.SetWindowPos(hwnd, 0, x, y, 0, 0,
                            SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE)
    except Exception:  # noqa: BLE001
        pass


def _diff_ink(before: str, after: str) -> bool:
    """两张图差得多不多（判有没有画上）。"""
    try:
        from PIL import Image, ImageChops
        a = Image.open(before).convert("L")
        b = Image.open(after).convert("L")
        if a.size != b.size:
            return True
        d = ImageChops.difference(a, b)
        changed = sum(1 for p in d.resize((160, 90)).getdata() if p > 40)
        return changed > 25
    except Exception:  # noqa: BLE001
        return True


def draw_post(what: str = "鱼", out_path: str = "") -> dict:
    """后台画：不碰真鼠标，所以点不到桌宠。"""
    hwnd, rect = open_paint()
    if not hwnd or not rect:
        return {"ok": False, "error": "画图打不开"}
    view = _child_by_class(hwnd, "MSPaintView")
    target = view or hwnd
    ox, oy = _client_origin(target)
    x, y, w, h = rect
    cx, cy = x + w * 0.46, y + h * 0.52
    s2 = min(w, h) * 0.22
    fn, kind = pick_shape(what)
    try:
        for line in fn(cx, cy, s2):
            _post_stroke(target, ox, oy, line)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": "画的时候出岔子：%s" % str(exc)[:80]}
    time.sleep(0.5)
    if not out_path:
        out_path = os.path.join(ROOM_DIR, "画", "画_%s.png" % time.strftime("%m%d_%H%M%S"))
    ok = snapshot((x + 4, y + 4, w - 8, h - 8), out_path)
    return {"ok": ok, "path": out_path if ok else "", "shape": kind, "how": "post"}






# ---------------- 画得好看一点 ----------------
import random as _random


def smooth_path(points, per_seg: int = 6):
    """Catmull-Rom 平滑：把折线变成顺滑的曲线。"""
    pts = [(float(x), float(y)) for x, y in points]
    if len(pts) < 3:
        return pts
    # 闭合的话首尾接上
    closed = (abs(pts[0][0] - pts[-1][0]) < 0.02 and abs(pts[0][1] - pts[-1][1]) < 0.02)
    src = pts[:-1] if closed else pts
    n = len(src)
    out = []
    for i in range(n if closed else n - 1):
        p0 = src[(i - 1) % n]
        p1 = src[i % n]
        p2 = src[(i + 1) % n]
        p3 = src[(i + 2) % n]
        for k in range(per_seg):
            t = k / float(per_seg)
            t2, t3 = t * t, t * t * t
            x = 0.5 * ((2 * p1[0]) + (-p0[0] + p2[0]) * t +
                       (2 * p0[0] - 5 * p1[0] + 4 * p2[0] - p3[0]) * t2 +
                       (-p0[0] + 3 * p1[0] - 3 * p2[0] + p3[0]) * t3)
            y = 0.5 * ((2 * p1[1]) + (-p0[1] + p2[1]) * t +
                       (2 * p0[1] - 5 * p1[1] + 4 * p2[1] - p3[1]) * t2 +
                       (-p0[1] + 3 * p1[1] - 3 * p2[1] + p3[1]) * t3)
            out.append((x, y))
    if closed:
        out.append(out[0])
    else:
        out.append(src[-1])
    return out


def vary_strokes(strokes, rng=None, jitter: float = 0.012):
    """每次画都换点样子：整体缩放、位置漂移、点上的轻微抖动。"""
    rng = rng or _random.Random()
    if not strokes:
        return []
    scale = rng.uniform(0.93, 1.06)
    dx = rng.uniform(-0.035, 0.035)
    dy = rng.uniform(-0.03, 0.03)
    mirror = rng.random() < 0.5
    out = []
    for line in strokes:
        nl = []
        for x, y in line:
            nx = (1 - x) if mirror else x
            nx = 0.5 + (nx - 0.5) * scale + dx + rng.uniform(-jitter, jitter)
            ny = 0.5 + (y - 0.5) * scale + dy + rng.uniform(-jitter, jitter)
            nl.append([max(0.02, min(0.98, nx)), max(0.02, min(0.98, ny))])
        if len(nl) >= 2:
            out.append(nl)
    return out


def _circle(cx, cy, r, n: int = 10, squash: float = 1.0):
    return [[cx + r * math.cos(2 * math.pi * i / n),
             cy + r * squash * math.sin(2 * math.pi * i / n)] for i in range(n + 1)]




def _inside(poly, x, y) -> bool:
    """点是不是在多边形里（判断哪里能涂）。"""
    inside = False
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        if (y1 > y) != (y2 > y):
            xin = (x2 - x1) * (y - y1) / (y2 - y1 + 1e-9) + x1
            if x < xin:
                inside = not inside
    return inside


def hatch_fill(poly, spacing: float = 0.022, angle: float = 0.35):
    """把一个闭合区域涂满：拿一排斜线来回扫（不用颜料桶，不会点歪）。"""
    if not poly or len(poly) < 3:
        return []
    import math as _m
    ys = [p[1] for p in poly]
    y0, y1 = min(ys), max(ys)
    out = []
    y = y0 + spacing
    while y < y1:
        xs = []
        step = 0.004
        x = min(p[0] for p in poly) - 0.02
        xmax = max(p[0] for p in poly) + 0.02
        while x < xmax:
            if _inside(poly, x, y):
                xs.append(x)
            x += step
        if len(xs) >= 2:
            # 每段单独一条线，来回画显得自然
            seg = [[xs[0], y], [xs[-1], y]]
            out.append(seg)
        y += spacing
    return out[:80]


def shade(strokes, level: int = 1):
    """等级够了就给自己画的轮廓涂上颜色（现在用画笔的墨色，斜着扫）。"""
    if level < 4 or not strokes:
        return []
    body = max(strokes, key=lambda line: len(line))
    if len(body) < 8:
        return []
    return hatch_fill(body, spacing=0.020 if level >= 5 else 0.028)


def decorate(strokes, level: int = 1, rng=None):
    """等级越高，点缀越多：高光 → 气泡 → 水波 → 星星。"""
    rng = rng or _random.Random()
    out = [list(x) for x in strokes]
    if level >= 2:
        # 眼睛里点个高光
        out.append(_circle(0.62 + rng.uniform(-0.02, 0.02),
                           0.44 + rng.uniform(-0.02, 0.02), 0.008, 8))
    if level >= 3:
        for _ in range(rng.randint(1, 2)):
            bx = rng.uniform(0.72, 0.92)
            by = rng.uniform(0.24, 0.46)
            out.append(_circle(bx, by, rng.uniform(0.012, 0.02), 10))
    if level >= 4:
        y0 = rng.uniform(0.80, 0.88)
        for k in range(2):
            yy = y0 + k * 0.05
            wave = [[0.08 + t * 0.84, yy + 0.018 * math.sin(t * 9.0)] for t in
                    [i / 24.0 for i in range(25)]]
            out.append(wave)
    if level >= 5:
        sx = rng.uniform(0.12, 0.24)
        sy = rng.uniform(0.16, 0.24)
        star = []
        for i in range(11):
            a = -math.pi / 2 + math.pi * i / 5
            r = 0.035 if i % 2 == 0 else 0.015
            star.append([sx + r * math.cos(a), sy + r * math.sin(a)])
        out.append(star)
    return out


def log_draw(msg: str) -> None:
    try:
        with open(os.path.join(STATE_DIR, "_画图日志.txt"), "a", encoding="utf-8") as f:
            f.write("%s %s\n" % (time.strftime("%m-%d %H:%M:%S"), msg))
    except OSError:
        pass


def press_key(vk: int) -> None:
    user32.keybd_event(vk, 0, 0, 0)
    time.sleep(0.02)
    user32.keybd_event(vk, 0, 2, 0)
    time.sleep(0.06)


def click_tool(rect, index: int = 0) -> None:
    """点工具栏左列第 index 个工具（0 = 铅笔）。只在画图在前台时才调。"""
    x, y, w, h = rect
    cx = x + 18 + index * 34
    cy = y + 74
    try:
        user32.SetCursorPos(int(cx), int(cy))
        time.sleep(0.06)
        user32.mouse_event(MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
        time.sleep(0.04)
        user32.mouse_event(MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
        time.sleep(0.15)
    except Exception:  # noqa: BLE001
        pass


def ensure_brush() -> None:
    """把工具切回画笔：P=铅笔、B=刷子（画图里这两个都能画线）。"""
    for vk in (0x50, 0x42):
        try:
            press_key(vk)
        except Exception:  # noqa: BLE001
            pass
    time.sleep(0.1)


def ensure_visible_top(hwnd: int) -> bool:
    """保证画图在最上层（抢不到「前台」也能让点击落在它身上）。"""
    try:
        user32.ShowWindow(hwnd, SW_MAXIMIZE)
        user32.SetWindowPos(hwnd, -1, 0, 0, 0, 0, 0x0003)   # HWND_TOPMOST
        time.sleep(0.3)
        r = wt.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(r))
        return (r.right - r.left) > 200 and (r.bottom - r.top) > 200
    except Exception:  # noqa: BLE001
        return False


def bring_to_front(hwnd: int) -> bool:
    """把画图弄到最前面（后台进程直接 SetForegroundWindow 常被系统拒，
       这里借用前台窗口的线程输入权限）。"""
    try:
        if in_front(hwnd):
            return True
        fg = user32.GetForegroundWindow()
        tid_fg = user32.GetWindowThreadProcessId(fg, None)
        tid_me = ctypes.windll.kernel32.GetCurrentThreadId()
        attached = False
        if tid_fg and tid_fg != tid_me:
            attached = bool(user32.AttachThreadInput(tid_me, tid_fg, True))
        try:
            user32.ShowWindow(hwnd, SW_MAXIMIZE)
            user32.SetWindowPos(hwnd, -1, 0, 0, 0, 0, 0x0003)   # HWND_TOPMOST + NOSIZE/NOMOVE
            user32.SetForegroundWindow(hwnd)
            user32.BringWindowToTop(hwnd)
            time.sleep(0.45)
        finally:
            if attached:
                user32.AttachThreadInput(tid_me, tid_fg, False)
        return in_front(hwnd)
    except Exception as exc:  # noqa: BLE001
        log_draw("拉到前台失败：%s" % exc)
        return False


def in_front(hwnd: int) -> bool:
    try:
        return user32.GetForegroundWindow() == hwnd
    except Exception:  # noqa: BLE001
        return False


def clear_canvas(hwnd: int) -> None:
    """用一连串撤销把画布清干净（不切工具、不弹框，比 Ctrl+A 删安全）。"""
    try:
        if not in_front(hwnd):
            user32.SetForegroundWindow(hwnd)
            time.sleep(0.3)
        if not in_front(hwnd):
            log_draw("画图不在前台，清屏跳过")
            return
        for _ in range(25):
            user32.keybd_event(0x11, 0, 0, 0)      # Ctrl down
            user32.keybd_event(0x5A, 0, 0, 0)      # Z
            user32.keybd_event(0x5A, 0, 2, 0)
            user32.keybd_event(0x11, 0, 2, 0)
            time.sleep(0.03)
        time.sleep(0.3)
    except Exception:  # noqa: BLE001
        pass




# ---------------- 用 fyb 画（离屏渲染，零键鼠） ----------------
import subprocess as _sp
import sys as _sys

FYB_DIR = r"D:\app1\tools\fyb"


def fyb_available() -> bool:
    return os.path.isfile(os.path.join(FYB_DIR, "fyb.py"))


def fyb_render(scene_text: str, out_path: str, anim: bool = False,
               duration: int = 140, frames: int = 0, scale: int = 1,
               keep_scene: str = "", timeout: float = 180.0) -> dict:
    """把一段 .fyb 场景渲染成 PNG（或 APNG 动画 = 画图过程）。

    scene_text: 场景源码
    out_path:   输出路径（.png / .apng）
    keep_scene: 场景源码另存到哪（留着自己改、下次复用）
    """
    if not fyb_available():
        return {"ok": False, "error": "fyb 没装"}
    if not scene_text or not str(scene_text).strip():
        return {"ok": False, "error": "场景是空的"}
    tmp = os.path.join(ROOM_DIR, "画法")
    os.makedirs(tmp, exist_ok=True)
    scene_path = keep_scene or os.path.join(
        tmp, "_tmp_%s.fyb" % time.strftime("%H%M%S"))
    try:
        with open(scene_path, "w", encoding="utf-8") as f:
            f.write(scene_text if str(scene_text).endswith("\n") else str(scene_text) + "\n")
    except OSError as exc:
        return {"ok": False, "error": "场景写不进去：%s" % exc}
    cmd = [_sys.executable, "-m", "fyb", "anim" if anim else "render", scene_path,
           "--out", out_path]
    if anim:
        cmd += ["--duration", str(int(duration)), "--frames", str(int(frames))]
    if scale and scale != 1:
        cmd += ["--scale", str(int(scale))]
    try:
        r = _sp.run(cmd, cwd=FYB_DIR, capture_output=True, text=True,
                    encoding="utf-8", errors="replace", timeout=timeout)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": "渲染没跑起来：%s" % str(exc)[:100]}
    if not os.path.exists(out_path) or os.path.getsize(out_path) == 0:
        msg = (r.stdout or "") + (r.stderr or "")
        bad = [ln for ln in msg.splitlines() if "error" in ln.lower() or "错误" in ln]
        return {"ok": False, "error": ("场景有错：" + bad[0][:120]) if bad else "渲染没出图",
                "raw": msg[-400:]}
    return {"ok": True, "path": out_path, "scene": scene_path,
            "kb": round(os.path.getsize(out_path) / 1024.0, 1)}


def draw_strokes(strokes, out_path: str = "") -> dict:
    """按归一化坐标（0~1）画任意笔画：桌宠先让开，画完自己存。"""
    hwnd, rect = open_paint()
    if not hwnd or not rect:
        return {"ok": False, "error": "画图打不开"}
    if not out_path:
        out_path = os.path.join(ROOM_DIR, "画", "画_%s.png" % time.strftime("%m%d_%H%M%S"))
    # 只认「画图真的在前台」：不在前台就一个字都不发。
    # （之前试过置顶硬画，结果笔画和快捷键落到了别的窗口上——游戏就吃过这亏）
    if not bring_to_front(hwnd):
        log_draw("画图不在前台，这次不画（不发任何键鼠）")
        return {"ok": False, "skipped": True,
                "error": "画图不在前台，这次先不画"}
    clear_canvas(hwnd)
    ensure_brush()
    click_tool(rect, 0)      # 先点画笔，别让工具卡在选择/填充上
    x, y, w, h = rect
    pad = 0.10
    side = min(w, h) * (1 - pad * 2)          # 正方形画区，别把画拉扁
    cw = ch = side
    ox = x + (w - side) / 2.0
    oy = y + (h - side) / 2.0
    before = out_path.replace(".png", "_before.png")
    snapshot((x + 4, y + 4, w - 8, h - 8), before)
    pet, pet_rect = park_pet(rect)
    try:
        for line in (strokes or []):
            pts = [(ox + float(px) * cw, oy + float(py) * ch) for px, py in line
                   if isinstance(px, (int, float)) and isinstance(py, (int, float))]
            if len(pts) >= 2:
                stroke(smooth_path(pts))
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": "画的时候出岔子：%s" % str(exc)[:80]}
    finally:
        time.sleep(0.3)
        unpark_pet(pet, pet_rect)
    ok = snapshot((x + 4, y + 4, w - 8, h - 8), out_path)
    if ok and not _diff_ink(before, out_path):
        # 一笔都没落上：多半是工具卡在「选择」了，点一下铅笔再画一遍
        log_draw("画不出来，切回铅笔重试")
        try:
            click_tool(rect, 0)
            user32.SetForegroundWindow(hwnd)
            time.sleep(0.2)
            for line in (strokes or []):
                pts = [(ox + float(px) * cw, oy + float(py) * ch) for px, py in line
                       if isinstance(px, (int, float)) and isinstance(py, (int, float))]
                if len(pts) >= 2:
                    stroke(smooth_path(pts))
            time.sleep(0.4)
            snapshot((x + 4, y + 4, w - 8, h - 8), out_path)
            ok = _diff_ink(before, out_path)
            if ok:
                log_draw("切回铅笔后画上了")
        except Exception as exc:  # noqa: BLE001
            log_draw("切铅笔重试失败：%s" % exc)
        if not ok:
            ok = False
    try:
        os.remove(before)
    except OSError:
        pass
    return {"ok": ok, "path": out_path if ok else "", "how": "strokes"}


def draw(what: str = "鱼", out_path: str = "") -> dict:
    """开画图 → 把桌宠挪开 → 画 → 截图 → 挪回来。"""
    hwnd, rect = open_paint()
    if not hwnd or not rect:
        return {"ok": False, "error": "画图打不开"}
    if not out_path:
        out_path = os.path.join(ROOM_DIR, "画", "画_%s.png" % time.strftime("%m%d_%H%M%S"))
    before = out_path.replace(".png", "_before.png")
    snap_rect = (rect[0] + 4, rect[1] + 4, rect[2] - 8, rect[3] - 8)
    snapshot(snap_rect, before)
    pet, pet_rect = park_pet(rect)          # 别让她点到桌宠
    try:
        r = _draw_with_mouse(what, out_path)
    finally:
        time.sleep(0.2)
        unpark_pet(pet, pet_rect)
    if r.get("ok") and not _diff_ink(before, out_path):
        r = {"ok": False, "error": "画布上没出现笔迹"}
    try:
        os.remove(before)
    except OSError:
        pass
    return r


def _canvas_has_ink(path: str) -> bool:
    """截图里有没有画上的东西（全白就说明没画上）。"""
    try:
        from PIL import Image
        im = Image.open(path).convert("L")
        im = im.resize((160, 90))
        dark = sum(1 for p in im.getdata() if p < 160)
        return dark > 30
    except Exception:  # noqa: BLE001
        return False


def _draw_with_mouse(what: str = "鱼", out_path: str = "") -> dict:
    """动真鼠标那条老路（可能会点到桌宠，所以只在后台法子失败时用）。"""
    hwnd, rect = open_paint()
    if not hwnd or not rect:
        return {"ok": False, "error": "画图打不开"}
    # 必须确认画图在前台，不然宁可不动手
    if user32.GetForegroundWindow() != hwnd:
        try:
            user32.SetForegroundWindow(hwnd)
            time.sleep(0.6)
        except Exception:  # noqa: BLE001
            pass
    if user32.GetForegroundWindow() != hwnd:
        return {"ok": False, "error": "画图没到前台，我不敢乱画"}
    # 只认「画图真的在前台」：不在前台就一个字都不发。
    # （之前试过置顶硬画，结果笔画和快捷键落到了别的窗口上——游戏就吃过这亏）
    if not bring_to_front(hwnd):
        log_draw("画图不在前台，这次不画（不发任何键鼠）")
        return {"ok": False, "skipped": True,
                "error": "画图不在前台，这次先不画"}
    clear_canvas(hwnd)
    ensure_brush()
    click_tool(rect, 0)      # 先点画笔，别让工具卡在选择/填充上
    x, y, w, h = rect
    cx, cy = x + w * 0.46, y + h * 0.52
    s = min(w, h) * 0.22
    fn, kind = pick_shape(what)
    try:
        for line in fn(cx, cy, s):
            stroke(line)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": "画的时候出岔子：%s" % str(exc)[:80]}
    time.sleep(0.4)
    if not out_path:
        out_path = os.path.join(ROOM_DIR, "画", "画_%s.png" % time.strftime("%m%d_%H%M%S"))
    ok = snapshot((x + 4, y + 4, w - 8, h - 8), out_path)
    return {"ok": ok, "path": out_path if ok else "", "shape": kind}


if __name__ == "__main__":
    print(draw("一条小鱼"))
