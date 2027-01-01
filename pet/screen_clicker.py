# -*- coding: utf-8 -*-
"""在屏幕上找按钮并点它。

找的顺序：
1. UI 自动化（uiautomation）：按控件名精确匹配，再按「名字里包含」模糊匹配；
2. 都不行就返回 None，由调用方决定怎么交代。

坐标一律用 UIA 给的物理像素，不做 DPI 换算（UIA 本身就是物理坐标）。
"""
from __future__ import annotations

import ctypes
import os
import re
import threading
import time

try:
    import uiautomation as auto
except Exception:  # noqa: BLE001
    auto = None

_user32 = ctypes.windll.user32
# GetCurrentThreadId 在 kernel32，不在 user32 —— 写成 _user32 会 AttributeError，
# 整段「切前台」静默失败（2026-11-24 查了半天就是它）
_kernel32 = ctypes.windll.kernel32
_own_pid = os.getpid()

# 2026-12-19：寄念柜专用「钉住游戏窗口」。整个信封处理在后台线程里跑，期间用户可能切去
# DSH/浏览器；以前 crop_game() 只按全局 find_game_window() 找窗口，找不到就退回抓**整个
# 桌面**，OCR 会把老大正在打的字/网页当成星念回复，按键也会发到别的窗口。处理寄念柜时
# 由 pet 把开始时确认的星布谷地 hwnd 钉在当前线程，截图只抓这个窗口、不再退回桌面，
# 键鼠注入前也只认这个前台窗口（必要时用已有的 focus_hwnd 还原它）。
_SV_PIN = threading.local()


def sv_pin_window(hwnd=None) -> None:
    """把当前线程的寄念柜操作钉到指定窗口；传 None 解除。"""
    if hwnd:
        _SV_PIN.hwnd = int(hwnd)
    else:
        try:
            del _SV_PIN.hwnd
        except AttributeError:
            pass


def _sv_pinned_hwnd() -> int:
    try:
        return int(getattr(_SV_PIN, "hwnd", 0) or 0)
    except Exception:  # noqa: BLE001
        return 0


def _sv_pinned_front() -> bool:
    """钉住窗口时：确认它真的在前台，不在就恢复它；没钉住直接放行。"""
    h = _sv_pinned_hwnd()
    if not h:
        return True
    try:
        if int(_user32.GetForegroundWindow() or 0) == h and not _user32.IsIconic(h):
            return True
        # focus_hwnd 的最后兜底会点标题栏（走 click_at）；这里防它回调自己造成递归。
        if getattr(_SV_PIN, "focusing", False):
            return False
        _SV_PIN.focusing = True
        try:
            focus_hwnd(h)       # ShowWindow(SW_RESTORE) + 前台，已有实现
        finally:
            _SV_PIN.focusing = False
        time.sleep(0.25)
        return (int(_user32.GetForegroundWindow() or 0) == h
                and bool(_user32.IsWindowVisible(h)) and not bool(_user32.IsIconic(h)))
    except Exception:  # noqa: BLE001
        return False


# ---------------- Win32 小工具：窗口是谁的、这一点上最顶层是谁 ----------------
# 64 位下 HWND 是指针，argtypes/restype 必须声明成 c_void_p，否则会被截成 c_int
# （句柄一大就「这个窗口不存在」——2026-11-23 查了半天就是这个）


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


# ⚠ WindowFromPoint 收的是**按值**的 POINT（不是指针）：argtypes 写成 POINTER 的话，
# 系统会把指针当坐标读，永远返回 NULL —— 表现成「这一点上没有窗口」。
_user32.WindowFromPoint.argtypes = [_POINT]
_user32.WindowFromPoint.restype = ctypes.c_void_p
_user32.GetAncestor.argtypes = [ctypes.c_void_p, ctypes.c_uint]
_user32.GetAncestor.restype = ctypes.c_void_p
_user32.GetClassNameW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
_user32.GetClassNameW.restype = ctypes.c_int
_user32.IsWindowVisible.argtypes = [ctypes.c_void_p]
_user32.IsWindowVisible.restype = ctypes.c_bool
_user32.GetForegroundWindow.restype = ctypes.c_void_p
_user32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
_user32.GetWindowThreadProcessId.restype = ctypes.c_ulong


def root_hwnd(hwnd: int) -> int:
    """给任意子窗口句柄，返回它的顶层窗口（点别人家控件前先看是哪扇窗）。"""
    try:
        return int(_user32.GetAncestor(ctypes.c_void_p(int(hwnd)), 2) or 0)
    except Exception:  # noqa: BLE001
        return 0


def window_at(x: int, y: int):
    """屏幕这一点上「最顶层」是哪个窗口，返回 (hwnd, 顶层hwnd)。"""
    try:
        h = _user32.WindowFromPoint(_POINT(int(x), int(y)))
        if not h:
            return 0, 0
        return int(h), root_hwnd(int(h))
    except Exception:  # noqa: BLE001
        return 0, 0


def window_pid(hwnd: int) -> int:
    try:
        pid = ctypes.c_ulong(0)
        _user32.GetWindowThreadProcessId(ctypes.c_void_p(int(hwnd)), ctypes.byref(pid))
        return int(pid.value)
    except Exception:  # noqa: BLE001
        return 0


def window_class(hwnd: int) -> str:
    try:
        buf = ctypes.create_unicode_buffer(256)
        _user32.GetClassNameW(ctypes.c_void_p(int(hwnd)), buf, 256)
        return (buf.value or "").strip()
    except Exception:  # noqa: BLE001
        return ""


def window_title(hwnd: int) -> str:
    try:
        n = _user32.GetWindowTextLengthW(ctypes.c_void_p(int(hwnd)))
        buf = ctypes.create_unicode_buffer(max(1, n + 1))
        _user32.GetWindowTextW(ctypes.c_void_p(int(hwnd)), buf, max(1, n + 1))
        return (buf.value or "").strip()
    except Exception:  # noqa: BLE001
        return ""


def foreground_hwnd() -> int:
    try:
        return int(_user32.GetForegroundWindow() or 0)
    except Exception:  # noqa: BLE001
        return 0


# ---------------- 标签清洗：老大嘴里说的是人话，控件名是机器话 ----------------
# 「点一下那个取消按钮」→ 控件名其实叫「取消」；「保存(S)」→「保存」。
# 不清洗就会拿着「那个取消按钮」去比控件名，永远比不中（2026-11-24 老大报的「看不见」）。
_LABEL_PREFIXES = (
    "图中", "图上", "截图里", "截图上的", "截图中的", "屏幕上", "屏幕上的", "屏幕里",
    "界面上", "界面里", "界面上的", "画面里", "画面上的", "对话框里", "对话框上的",
    "对话框中的", "窗口里", "窗口上的", "最下面的", "最上面的", "最左边的", "最右边的",
    "左边那个", "右边那个", "左边的", "右边的", "上面的", "下面的", "里面的",
    "当前那个", "当前的", "那个", "这个", "那个叫", "叫做",
)
_LABEL_SUFFIXES = (
    "按钮", "按键", "按纽", "钮", "键", "那个", "这个", "一下下", "一下", "一下吧",
    "吧", "呀", "啊", "呢", "哦", "嘛", "呗", "哒", "啦", "了", "的",
)


def normalize_label(label: str) -> str:
    """把「那个取消按钮」「保存(S)」「取消(&C)」洗成控件名里的那个词。"""
    raw = str(label or "").strip()
    s = raw.strip("「」“”\"'【】[]<>《》 \t\r\n")
    if not s:
        return ""
    s = s.replace("（", "(").replace("）", ")")
    s = re.sub(r"\(\s*&?[A-Za-z]\s*\)", "", s)      # 去掉 (S) / (&H) 这种快捷键后缀
    s = s.replace("&", "").strip()
    # 前后缀反复剥（「图中那个取消按钮」要剥三层）
    for _ in range(6):
        before = s
        for p in _LABEL_PREFIXES:
            if s.startswith(p) and len(s) >= len(p) + 2:
                s = s[len(p):]
        for q in _LABEL_SUFFIXES:
            if s.endswith(q) and len(s) >= len(q) + 2:
                s = s[: -len(q)]
        s = s.strip("的 \t")
        if s == before:
            break
    return s or raw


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


def _point_covered(ctrl_rect, ctrl_hwnd: int) -> bool:
    """这一点上是不是被**别的程序**的窗压着。"""
    try:
        x, y = _center(ctrl_rect)
    except Exception:  # noqa: BLE001
        return False
    if not ctrl_hwnd:
        return False
    want_pid = window_pid(root_hwnd(ctrl_hwnd) or ctrl_hwnd)
    tip_hwnd, tip_root = window_at(x, y)
    got_pid = window_pid(tip_root or tip_hwnd)
    return bool(want_pid and got_pid and got_pid != want_pid and got_pid != _own_pid)


def _clickable_point(ctrl_rect, ctrl_hwnd: int, allow_focus: bool = False,
                     allow_covered: bool = False):
    """控件中心点：先确认这一点上最顶层不是**别的程序**的窗（她自己的窗可以，点之前会收起来）。

    不确认会怎样：后台/被挡的窗口里也有个叫「取消」的按钮，坐标拿到手、点下去落在
    别的窗口上 —— 她自以为点到了，屏幕一点反应没有（老大说的「不会去点」）。

    `allow_focus=True`（她真要动手时）：被别的程序压着就**把那扇窗拎到前面**再确认一次。
    `allow_covered=True`：拎不上来也认，返回 (x, y, True)，由调用方改走 UIA Invoke
    （对话框弹在别的窗口后头时，物理点击永远点不到，但控件自己能执行）。
    返回 (x, y, covered) / None。
    """
    try:
        x, y = _center(ctrl_rect)
    except Exception:  # noqa: BLE001
        return None
    if not _point_covered(ctrl_rect, ctrl_hwnd):
        return x, y, False
    if allow_focus and ctrl_hwnd:
        focus_hwnd(root_hwnd(ctrl_hwnd) or ctrl_hwnd)
        time.sleep(0.15)
        if not _point_covered(ctrl_rect, ctrl_hwnd):
            return x, y, False
    if allow_covered:
        return x, y, True
    return None


def _score_name(name: str, want: str) -> int:
    """名字和想要的词越像分越高：完全一样 > 开头一样 > 只是一截。"""
    if want not in name:
        return -1
    score = 100
    if name == want:
        score += 60
    elif name.startswith(want):
        score += 30
    score -= min(25, max(0, len(name) - len(want)))
    return score


def _collect(win, want: str, buttons_only: bool, deadline: float, depth: int = 9,
             allow_focus: bool = False, allow_covered: bool = False):
    """翻一个窗口的控件树，返回里面对得上的候选（带分数，不排）。"""
    out = []
    try:
        base_hwnd = int(getattr(win, "NativeWindowHandle", 0) or 0)
        for ctrl in _walk(win, limit=depth):
            if time.time() > deadline:
                break
            try:
                name = (ctrl.Name or "").strip()
                if not name:
                    continue
                score = _score_name(name, want)
                if score < 0:
                    continue
                ctype = str(getattr(ctrl, "ControlTypeName", "") or "")
                is_button = "Button" in ctype
                if buttons_only and not is_button:
                    continue
                rect = ctrl.BoundingRectangle
                if rect.width() < 3 or rect.height() < 3:
                    continue
                ctrl_hwnd = int(getattr(ctrl, "NativeWindowHandle", 0) or 0) or base_hwnd
                pt = _clickable_point(rect, ctrl_hwnd, allow_focus=allow_focus,
                                      allow_covered=allow_covered)
                if pt is None:
                    continue
                out.append({
                    "score": score + (15 if is_button else 0) + (-5 if pt[2] else 0),
                    "name": name, "x": int(pt[0]), "y": int(pt[1]),
                    "hwnd": root_hwnd(ctrl_hwnd) or ctrl_hwnd,
                    "type": ctype,
                    "covered": bool(pt[2]),
                })
            except Exception:  # noqa: BLE001
                continue
    except Exception:  # noqa: BLE001
        pass
    return out


def _top_windows():
    """所有看得见的顶层窗口（z 序），排除她自己的窗、排除最小化的。"""
    out = []
    try:
        root = auto.GetRootControl()
        for win in root.GetChildren():
            try:
                hwnd = int(getattr(win, "NativeWindowHandle", 0) or 0)
                if hwnd:
                    if window_pid(hwnd) == _own_pid:
                        continue          # 自己的桌宠/气泡/聊天窗，别拿她自己的话当按钮
                    if not _user32.IsWindowVisible(ctypes.c_void_p(hwnd)):
                        continue
                    if bool(_user32.IsIconic(ctypes.c_void_p(hwnd))):
                        continue
                out.append(win)
            except Exception:  # noqa: BLE001
                continue
    except Exception:  # noqa: BLE001
        pass
    return out


def find_target_ex(label: str, timeout: float = 2.5, buttons_only: bool = True,
                   allow_focus: bool = False, allow_covered: bool = False) -> dict | None:
    """找按钮，返回 {x, y, name, hwnd, type}；找不到 None。

    顺序：前台窗口 → 对话框类窗口 → 其余窗口（z 序）。每个窗口中意就收，
    但**必须先确认那一点上最顶层就是它自己**（见 `_clickable_point`）。

    2026-11-24：**在时限内反复扫几遍**。刚弹出来的对话框，窗口有了、按钮还没进
    UIA 树（实测 `MessageBox` 弹出来那一瞬间就是空的），扫一遍就放弃的话会误报
    「没找着」——老大按「帮我点否」时撞过这个。
    """
    want = normalize_label(label)
    if not want or auto is None:
        return None
    deadline = time.time() + max(0.5, float(timeout))
    for attempt in range(6):
        hit = _scan_windows(want, buttons_only, deadline, allow_focus=allow_focus,
                            allow_covered=allow_covered)
        if hit:
            return hit
        if time.time() >= deadline:
            break
        time.sleep(0.12 if attempt < 3 else 0.25)
    return None


def _scan_windows(want: str, buttons_only: bool, deadline: float,
                  allow_focus: bool = False, allow_covered: bool = False):
    fg_hwnd = foreground_hwnd()
    ranked = []
    for i, win in enumerate(_top_windows()):
        try:
            hwnd = int(getattr(win, "NativeWindowHandle", 0) or 0)
        except Exception:  # noqa: BLE001
            hwnd = 0
        cls = window_class(hwnd) if hwnd else ""
        title = window_title(hwnd) if hwnd else ""
        is_dlg = ("32770" in cls) or title in (
            "另存为", "打开", "保存", "确认", "提示", "警告", "错误", "询问", "重命名", "替换")
        rank = 0 if hwnd == fg_hwnd else (1 if is_dlg else 2)
        ranked.append((rank, i, win))
    ranked.sort()
    for _rank, _i, win in ranked:
        if time.time() > deadline:
            break
        cands = _collect(win, want, buttons_only, deadline, allow_focus=allow_focus,
                         allow_covered=allow_covered)
        if not cands:
            continue
        cands.sort(key=lambda c: -c["score"])
        best = cands[0]
        best["by"] = "uia"
        return best
    return None


def _find_named_control(hwnd: int, want: str):
    """在某个窗口里找名字最像的**按钮**控件（拿控件对象本身，不是坐标）。"""
    if not hwnd or auto is None:
        return None
    try:
        root = auto.ControlFromHandle(int(hwnd))
    except Exception:  # noqa: BLE001
        return None
    best = None
    for ctrl in _walk(root, limit=10):
        try:
            if "Button" not in str(getattr(ctrl, "ControlTypeName", "") or ""):
                continue
            name = (ctrl.Name or "").strip()
            score = _score_name(name, want)
            if score < 0:
                continue
            if best is None or score > best[0]:
                best = (score, ctrl)
        except Exception:  # noqa: BLE001
            continue
    return best[1] if best else None


def invoke_by_name(hwnd: int, label: str) -> bool:
    """绕开鼠标，让控件自己执行（UIA Invoke）。

    什么时候用：对话框弹在别的窗口后头，物理点击只会点到挡着它的那个窗口。
    控件自己有 InvokePattern，等于「替它按了一下」，窗口被盖着也认。
    """
    want = normalize_label(label)
    if not want:
        return False
    ctrl = _find_named_control(hwnd, want)
    if ctrl is None:
        return False
    try:
        pat = ctrl.GetInvokePattern()
        if pat:
            pat.Invoke()
            print("[click] Invoke 成功：%s" % want, flush=True)
            return True
        print("[click] 这个按钮没有 InvokePattern：%s" % want, flush=True)
    except Exception as exc:  # noqa: BLE001
        print("[click] Invoke 失败：%s" % exc, flush=True)
    # 别拿「焦点+回车」当兜底：焦点抢不到就敲到别的窗口上了，
    # 还会误报成功（2026-11-24 实测：WinForms 消息框 Invoke 报 COM 错，回车打在前台别的窗上）
    return False


def is_window(hwnd: int) -> bool:
    """这个窗口还在不在（还看得见）。点完拿它判断「是不是已经关掉了」。"""
    if not hwnd:
        return False
    try:
        h = ctypes.c_void_p(int(hwnd))
        return bool(_user32.IsWindow(h)) and bool(_user32.IsWindowVisible(h))
    except Exception:  # noqa: BLE001
        return False


def find_target(label: str, timeout: float = 2.5, buttons_only: bool = True):
    """找名字含 label 的控件，返回 (x, y, 控件名)；找不到返回 None。（老接口，别删）"""
    hit = find_target_ex(label, timeout=timeout, buttons_only=buttons_only)
    if not hit:
        return None
    return hit["x"], hit["y"], hit["name"]


def is_foreground_alive() -> bool:
    try:
        return auto is not None and auto.GetForegroundControl() is not None
    except Exception:  # noqa: BLE001
        return False


MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
INPUT_MOUSE = 0


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", ctypes.c_long), ("dy", ctypes.c_long),
                ("mouseData", ctypes.c_ulong), ("dwFlags", ctypes.c_ulong),
                ("time", ctypes.c_ulong), ("dwExtraInfo", ctypes.c_void_p)]


class _INPUT_MOUSE(ctypes.Structure):
    class _U(ctypes.Union):
        _fields_ = [("mi", _MOUSEINPUT), ("pad", ctypes.c_byte * 32)]

    _anonymous_ = ("u",)
    _fields_ = [("type", ctypes.c_ulong), ("u", _U)]


def _send_mouse(flags: int) -> None:
    """SendInput 发鼠标事件。

    以前用的是 mouse_event —— 老 API，不少游戏（Raw Input / DirectInput）压根不认，
    表现就是「鼠标移过去了、就是点不下去」（老大 2026-11-23 报的）。
    """
    inp = _INPUT_MOUSE(type=INPUT_MOUSE)
    inp.mi = _MOUSEINPUT(0, 0, 0, flags, 0, None)
    _user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(_INPUT_MOUSE))


MOUSEEVENTF_WHEEL = 0x0800


def mouse_wheel(clicks: int, x: int = 0, y: int = 0) -> bool:
    """滚轮：`clicks` 正 = 往上滚，负 = 往下滚（一格 120）。

    2026-12-13 为《星布谷地》加的：它左侧卡池列表第六个要滚下去才点得到。
    """
    try:
        if not _sv_pinned_front():
            return False
        if x or y:
            smooth_move(int(x), int(y))
            time.sleep(0.12)
        n = abs(int(clicks))
        data = 120 if clicks > 0 else -120
        for _ in range(max(1, n)):
            inp = _INPUT_MOUSE(type=INPUT_MOUSE)
            inp.mi = _MOUSEINPUT(0, 0, data & 0xFFFFFFFF, MOUSEEVENTF_WHEEL, 0, None)
            _user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(_INPUT_MOUSE))
            time.sleep(0.06)
        return True
    except Exception:  # noqa: BLE001
        return False


# ---------------- 游戏窗口：PostMessage 投递（学 better-genshin-impact） ----------------
# 原神/绝区零这类游戏走 Raw Input，**SendInput 的注入它们当没看见**（实测：前台明明是它，
# 点/按全都没反应）。BGI 的做法是直接往窗口 PostMessage：
#   * 按键：WM_KEYDOWN / WM_CHAR / WM_KEYUP，lParam 里带扫描码，先补一条 WM_ACTIVATE；
#   * 点击：WM_LBUTTONDOWN / WM_LBUTTONUP，lParam 是**客户区**坐标（ScreenToClient 换算）。
# 实测对绝区零有效（按 Esc 能开菜单），所以游戏里一律走这条通道。
GAME_TITLES = ("原神", "genshin", "绝区零", "zenless", "崩坏", "星穹铁道", "star rail",
               "starrail", "异环", "neverness", "鸣潮", "wuthering",
               # 2026-12-12：蓝色星原国服窗口标题就叫 AzurPromilia（UnityWndClass）。
               # ⚠ 中文名「蓝色星原」**不能**放这儿：DSH/浏览器的窗口标题里也有这四个字
               #   （比如这次的会话标题），放进来会把编辑器窗口当成游戏（真机上撞过）。
               "azurpromilia", "azur promilia",
               # 2026-12-13：星布谷地（窗口标题中文，类名 UnityWndClass，进程 PetitPlanet）
               "petitplanet", "petit planet")
# 中文名单独一列：只有「类名像 Unity/Unreal」的窗口才认（真机游戏窗口类名就是 UnityWndClass）
GAME_TITLES_CN = ("蓝色星原", "蓝原", "旅谣", "星布谷地", "星布谷")

_user32.PostMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p]
_user32.PostMessageW.restype = ctypes.c_bool
_user32.ScreenToClient.argtypes = [ctypes.c_void_p, ctypes.POINTER(_POINT)]
_user32.ScreenToClient.restype = ctypes.c_bool


def window_proc_name(hwnd: int) -> str:
    """窗口所属进程的 exe 名（如 PetitPlanet.exe）。"""
    try:
        pid = window_pid(hwnd)
        if not pid:
            return ""
        k32 = ctypes.windll.kernel32
        h = k32.OpenProcess(0x1000, False, pid)      # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(1024)
            n = ctypes.c_ulong(1024)
            if k32.QueryFullProcessImageNameW(ctypes.c_void_p(h), 0, buf, ctypes.byref(n)):
                return (buf.value.split("\\")[-1] or "").strip()
            return ""
        finally:
            k32.CloseHandle(ctypes.c_void_p(h))
    except Exception:  # noqa: BLE001
        return ""


def find_sv_game_window() -> int:
    """只找星布谷地（进程 PetitPlanet / 标题带星布谷地且是 Unity 窗口）；别的游戏不算。

    2026-12-15 老大：蓝色星原开着、星布谷地关了时，之前 find_game_window 会认成蓝色星原，
    右上角星布谷地菜单也跟着一直开着。菜单的开关只跟星布谷地走。
    """
    try:
        for hwnd, title, rect, mini in list_windows():
            t = title or ""
            if "泡泡" in t or "菜单" in t:
                continue
            proc = window_proc_name(hwnd).lower()
            if "petitplanet" in proc or "petit planet" in proc:
                return hwnd
            if "星布谷" in t and any(k in (window_class(hwnd) or "") for k in ("Unity", "Unreal")):
                return hwnd
    except Exception:  # noqa: BLE001
        pass
    return 0


def _is_game_title(title: str) -> bool:
    low = (title or "").lower()
    return any(k in low for k in GAME_TITLES)


def find_game_window(x: int | None = None, y: int | None = None) -> int:
    """找一款当前开着的游戏窗口；给了坐标就要求**那一点上最顶层就是它**。

    为什么要查最顶层：游戏开着、但上面压着一个对话框时，那一下得用真鼠标点对话框，
    不能把消息投给后面的游戏。
    """
    try:
        for hwnd, title, rect, mini in list_windows():
            if mini or not _is_game_title(title):
                # 2026-12-12：标题是中文名（蓝色星原）时，只有类名像 Unity/Unreal 才算——
                # 不然 DSH/浏览器那种标题里带「蓝色星原」的窗口会被当成游戏
                if mini:
                    continue
                if not any(k in (title or "") for k in GAME_TITLES_CN):
                    continue
                if not any(k in (window_class(hwnd) or "") for k in ("Unity", "Unreal")):
                    continue
            if x is not None and y is not None:
                l, t, r, b = rect
                if not (l <= x <= r and t <= y <= b):
                    continue
                _child, root = window_at(int(x), int(y))
                if root and root_hwnd(root) != root_hwnd(hwnd):
                    continue        # 被别的窗口压着（对话框/浏览器），别投给游戏
            return hwnd
    except Exception:  # noqa: BLE001
        pass
    return 0


def _post(hwnd: int, msg: int, wparam: int, lparam: int) -> bool:
    try:
        return bool(_user32.PostMessageW(ctypes.c_void_p(int(hwnd)), msg,
                                         ctypes.c_void_p(wparam & 0xFFFFFFFF),
                                         ctypes.c_void_p(lparam & 0xFFFFFFFF)))
    except Exception:  # noqa: BLE001
        return False


def post_activate(hwnd: int) -> None:
    """BGI 的经验：窗口不在前台时先补 WM_ACTIVATE，按键/点击才会被游戏收下。"""
    _post(hwnd, 0x0006, 1, 0)      # WM_ACTIVATE


def post_key(hwnd: int, key: str) -> bool:
    """往游戏窗口投一个按键（不走 SendInput）。"""
    vk = _vk_of(key)
    if not vk or not hwnd:
        return False
    scan = int(_user32.MapVirtualKeyW(vk, 0)) & 0xFF
    down = 1 | (scan << 16)
    up = down | (1 << 30) | (1 << 31)
    post_activate(hwnd)
    ok = _post(hwnd, 0x0100, vk, down)          # WM_KEYDOWN
    time.sleep(0.03)
    _post(hwnd, 0x0102, vk, down)               # WM_CHAR（BGI 也发这一条）
    ok = _post(hwnd, 0x0101, vk, up) or ok      # WM_KEYUP
    return ok


def post_click(hwnd: int, x: int, y: int) -> bool:
    """往游戏窗口投一次左键点击；(x, y) 是屏幕物理坐标，内部换算成客户区。"""
    if not hwnd:
        return False
    try:
        pt = _POINT(int(x), int(y))
        if not _user32.ScreenToClient(ctypes.c_void_p(int(hwnd)), ctypes.byref(pt)):
            return False
        lp = ((pt.y & 0xFFFF) << 16) | (pt.x & 0xFFFF)
        post_activate(hwnd)
        ok = _post(hwnd, 0x0201, 1, lp)         # WM_LBUTTONDOWN（wParam=1 = MK_LBUTTON）
        time.sleep(0.08)
        ok = _post(hwnd, 0x0202, 0, lp) or ok   # WM_LBUTTONUP
        return ok
    except Exception:  # noqa: BLE001
        return False


# ---------------- 虚拟手柄（vgamepad + ViGEmBus）：游戏过滤注入时的最后一条路 ----------------
# 原神/绝区零这类游戏会过滤 SendInput / PostMessage（实测「前台是它、点了没反应」），
# 但虚拟手柄在系统里就是一台**真实的 HID 设备**（OneDragon 就是这么绕过去的）：
#   pad.press_button(START) → 打开菜单；DPAD 移动焦点；A 确认。
# 依赖：vgamepad（pip）+ ViGEmBus 驱动。没装就 import 失败 → 返回 False，不影响别的功能。
_pad = None
_pad_failed = False

_PAD_BUTTONS = {
    "start": "XUSB_GAMEPAD_START", "menu": "XUSB_GAMEPAD_START",
    "back": "XUSB_GAMEPAD_BACK", "view": "XUSB_GAMEPAD_BACK",
    "guide": "XUSB_GAMEPAD_GUIDE",
    "a": "XUSB_GAMEPAD_A", "b": "XUSB_GAMEPAD_B",
    "x": "XUSB_GAMEPAD_X", "y": "XUSB_GAMEPAD_Y",
    "up": "XUSB_GAMEPAD_DPAD_UP", "down": "XUSB_GAMEPAD_DPAD_DOWN",
    "left": "XUSB_GAMEPAD_DPAD_LEFT", "right": "XUSB_GAMEPAD_DPAD_RIGHT",
    "lb": "XUSB_GAMEPAD_LEFT_SHOULDER", "rb": "XUSB_GAMEPAD_RIGHT_SHOULDER",
    "lt": "XUSB_GAMEPAD_LEFT_TRIGGER", "rt": "XUSB_GAMEPAD_RIGHT_TRIGGER",
}


def gamepad_available() -> bool:
    global _pad, _pad_failed
    if _pad is not None:
        return True
    if _pad_failed:
        return False
    try:
        import vgamepad as vg
    except Exception:  # noqa: BLE001
        _pad_failed = True
        return False
    try:
        _pad = vg.VX360Gamepad()
        print("[pad] 虚拟手柄已就绪", flush=True)
        return True
    except Exception as exc:  # noqa: BLE001
        print("[pad] 建不出虚拟手柄（ViGEmBus 驱动没装？）：%s" % exc, flush=True)
        _pad_failed = True
        return False


def pad_press(names, hold: float = 0.12) -> bool:
    """按虚拟手柄的按钮（可给一串，按顺序按）。

        names: ["start"] / "a" / ["down","down","a"]
    """
    if not gamepad_available():
        return False
    try:
        import vgamepad as vg
    except Exception:  # noqa: BLE001
        return False
    seq = [names] if isinstance(names, str) else list(names or [])
    ok = False
    for name in seq:
        attr = _PAD_BUTTONS.get(str(name).strip().lower())
        if not attr:
            print("[pad] 不认识这个键：%s" % name, flush=True)
            continue
        btn = getattr(vg.XUSB_BUTTON, attr, None)
        if btn is None:
            continue
        try:
            _pad.press_button(button=btn)
            _pad.update()
            time.sleep(hold)
            _pad.release_button(button=btn)
            _pad.update()
            ok = True
            print("[pad] 按了 %s" % name, flush=True)
        except Exception as exc:  # noqa: BLE001
            print("[pad] 按 %s 失败：%s" % (name, exc), flush=True)
        time.sleep(0.15)
    return ok


def _ocr_rows_local(region=None, scale: int = 2):
    """真的去跑 OCR（只能在**子进程**里跑：Qt 进程里再来一次 COM 会炸 python311.dll）。"""
    if not _OCR_OK:
        return []
    import asyncio
    import tempfile
    from pathlib import Path

    from PIL import ImageGrab

    try:
        im = ImageGrab.grab(bbox=region) if region else ImageGrab.grab()
        ox, oy = (region[0], region[1]) if region else (0, 0)
        if scale != 1:
            im = im.resize((im.width * scale, im.height * scale), 1)
        tmp = Path(tempfile.gettempdir()) / "paopao_ocr_rows.png"
        im.convert("RGB").save(str(tmp))
        rows = asyncio.run(_ocr_words_async(str(tmp)))
        out = []
        for text, l, t, w, h in rows:
            out.append([text, ox + l / scale, oy + t / scale, w / scale, h / scale])
        return out
    except Exception:  # noqa: BLE001
        return []


def ocr_rows(region=None, scale: int = 2):
    """OCR 出每一行（走子进程，避免 Qt 进程里 COM 冲突）。返回 [(文字, left, top, w, h)]。"""
    import json
    import subprocess
    import sys as _sys

    args = [_sys.executable, os.path.abspath(__file__), "--rows", "1",
            "--scale", str(max(1, int(scale or 1)))]
    if region:
        args += ["--region", ",".join(str(int(v)) for v in region)]
    try:
        p = subprocess.run(args, capture_output=True, timeout=15,
                           creationflags=_CREATE_NO_WINDOW)
        for line in reversed((p.stdout or b"").decode("utf-8", "ignore").splitlines()):
            line = line.strip()
            if line.startswith("{"):
                rows = json.loads(line).get("rows") or []
                return [tuple(r) for r in rows]
    except Exception:  # noqa: BLE001
        pass
    return []


# 绝区零 ESC 菜单底部那排图标（左→右）。手柄十字键在它上面左右移动焦点。
ZZZ_MENU = ["更多", "勘域编队", "邮件", "设置", "公告", "成就",
            "绳网", "仓库", "代理人", "商城", "丽都招募", "调频"]


def zzz_menu_focus(region=None) -> str:
    """菜单现在停在哪个图标上：**高亮块是黄色的**，找黄色块的中心 x，再和 OCR 出来的
    各项标签对最近的。字的大小靠不住（第一版按「字最大」判断，结果全是 16px）。
    """
    rows = ocr_rows(region, scale=2)
    items = []
    for text, l, t, w, h in rows:
        t = (text or "").strip()
        for name in ZZZ_MENU:
            if t == name or (name in t and len(t) <= len(name) + 2):
                items.append((name, l + w / 2.0))
                break
    if not items:
        return ""
    try:
        from PIL import ImageGrab

        im = ImageGrab.grab(bbox=region) if region else ImageGrab.grab()
        im = im.convert("RGB")
        w, h = im.size
        ox = region[0] if region else 0
        px = im.load()
        best_x, best_n = None, 0
        counts = {}
        step = max(1, w // 400)
        xs = []
        for y in range(0, h, max(1, h // 200)):
            for x in range(0, w, step):
                r, g, b = px[x, y]
                if r > 170 and g > 140 and b < 120 and (r + g) > 380:
                    counts[x] = counts.get(x, 0) + 1
                    xs.append(x)
        if counts:
            # 用**黄色块的中心**，不要用「计数最多的那一列」——那一列常在框的边缘，
            # 会整体偏一格（2026-11-24：焦点判成商城，实际是丽都招募，一按 A 就跑偏）
            xs.sort()
            if len(xs) > 8:
                lo = xs[int(len(xs) * 0.05)]
                hi = xs[int(len(xs) * 0.95)]
            else:
                lo, hi = xs[0], xs[-1]
            best_x = (lo + hi) / 2.0 + ox
        if best_x is None:
            return ""
        name, _cx = min(items, key=lambda it: abs(it[1] - best_x))
        return name
    except Exception:  # noqa: BLE001
        return ""


BANNER_TYPES = {"独家频段": "角色", "音擎频段": "音擎", "常驻频段": "常驻", "邦布频段": "邦布"}


def _win_frac(rect, x0, y0, x1, y1):
    l, t, r, b = rect
    w, h = r - l, b - t
    return (int(l + w * x0), int(t + h * y0), int(l + w * x1), int(t + h * y1))


def zzz_banner_name(rect) -> str:
    """当前卡池的主角/音擎名 —— 认**下方那个名字框**（白字黑底，好认）。

    别去啃右上那行艺术字标题：那是带描边的大字，OCR 基本认不出（2026-11-24 实测：
    「天才不等式」一行都出不来，反而把「剩余07天」认成乱码）。
    """
    if not rect:
        return ""
    l, t, r, b = rect
    w, h = r - l, b - t
    # 2026-11-24 实测（_diag/game_grab.png）：名字框在 y≈0.58~0.62、x≈0.24~0.35，
    # 以前算的 0.68~0.90 是底下那条「信源清单/详情」按钮栏——一直认错地方。
    region = (int(l + w * 0.22), int(t + h * 0.54), int(l + w * 0.46), int(t + h * 0.66))
    # 从**游戏窗口**的截图里认（聊天窗盖住也不影响）
    rows = [x for x in ocr_rows_in_image(crop_game(region), None, 3) if x[4] >= 16]
    rows = [x for x in rows if (x[0] or "").strip() and not (x[0].strip().isdigit())]
    rows.sort(key=lambda z: -z[4])
    return rows[0][0].strip() if rows else ""


def zzz_gacha_title(rect) -> str:
    """调频页右上那行大标题（角色名/音擎名）。现在的可靠办法是下面的名字框。"""
    return zzz_banner_name(rect)


def _zzz_banner_icon_rows(rect) -> list:
    """左侧卡池列表有几行、每行的中心 y —— **看图标**，不看字。

    OCR 会把最上面两行「独家频段」并成一行或者认成乱码（2026-11-24 实测），
    但图标是实打实的亮块：按行统计亮像素，出现一段连续的就是一行。
    """
    if not rect:
        return []
    try:
        from PIL import ImageGrab

        region = _win_frac(rect, 0.015, 0.10, 0.10, 0.86)
        im = crop_game(region).convert("RGB")
        w, h = im.size
        px = im.load()
        counts = []
        for y in range(h):
            n = 0
            for x in range(0, w, 2):
                r, g, b = px[x, y]
                if max(r, g, b) > 105:
                    n += 1
            counts.append(n)
        thresh = max(4, int(w / 2 * 0.22))
        rows, run = [], None
        for y, n in enumerate(counts):
            if n >= thresh:
                run = y if run is None else run
            elif run is not None:
                if y - run >= 25:
                    rows.append(region[1] + (run + y) // 2)
                run = None
        if run is not None and h - run >= 25:
            rows.append(region[1] + (run + h) // 2)
        return rows
    except Exception:  # noqa: BLE001
        return []


_BANNER_LABEL_KEYS = (("常驻", "常驻"), ("邦布", "邦布"), ("音擎", "音擎"))


def zzz_banner_labels(rect) -> list:
    """左列那排标签（独家频段/音擎频段/常驻频段/邦布频段）：[(类型, 屏幕 y 中心)]，从上到下。

    2026-11-24 真机截图（_diag/game_grab.png）确认：这几个字是**白色粗体普通字**，
    但 OCR 会把「独家」认成「然家/狈家/巛家」——只有 音擎/常驻/邦布 是稳的。
    所以：认得出 音擎/常驻/邦布 就按它算；只要还带着「频…段」的，一律当**角色池**。
    以前按「图标亮块」数行，图标和标签上下挤着，行会被并成 5 行甚至 2 行
    （日志里「共 2 个卡池」「共 5 个卡池」就是这么来的）。
    """
    if not rect:
        return []
    region = _win_frac(rect, 0.030, 0.06, 0.200, 0.64)
    rows = ocr_rows_in_image(crop_game(region), None, 4)
    cand = []
    for text, _l, t, _w, h in rows:
        tx = str(text or "")
        if not tx:
            continue
        kind = next((k for key, k in _BANNER_LABEL_KEYS if key in tx), "")
        if not kind:
            if "频" in tx or ("段" in tx and len(tx) >= 3):
                kind = "角色"
            else:
                continue
        cand.append((kind, region[1] + t + h / 2.0, h))
    # 同一行被 OCR 认出两次的，留一个（y 差 30 以内算同一行）
    cand.sort(key=lambda z: z[1])
    out = []
    for kind, y, h in cand:
        if out and abs(y - out[-1][1]) < 30:
            if out[-1][0] == "角色" and kind != "角色":
                out[-1] = (kind, y, h)
            continue
        out.append((kind, y, h))
    return [(k, y) for k, y, _h in out]


def zzz_banner_rows(rect) -> list:
    """左侧卡池列表：[(类型, y), ...] 从上到下。

    先按**标签文字**认（准，还能知道是哪种池子）；标签一个都认不出才退回按图标亮块数行，
    类型按顺序补（音擎上面的是角色、音擎下面到常驻之间还是音擎）。
    """
    labels = zzz_banner_labels(rect)
    if len(labels) >= 2:
        return labels
    icons = _zzz_banner_icon_rows(rect)
    if not icons:
        return [(k, y) for k, y in labels]
    out = []
    for y in icons:
        kind = ""
        best = 1e9
        for k, ly in labels:
            d = abs(ly - y)
            if d < best and d < 55:
                best, kind = d, k
        out.append((kind, y))
    # 没认出来的按顺序补：碰到的第一个「音擎」之前的都是角色
    first_qt = next((i for i, (k, _y) in enumerate(out) if k == "音擎"), None)
    first_cz = next((i for i, (k, _y) in enumerate(out) if k == "常驻"), None)
    for i, (k, y) in enumerate(out):
        if k:
            continue
        if first_qt is not None and i < first_qt:
            out[i] = ("角色", y)
        elif first_cz is not None and first_qt is not None and first_qt < i < first_cz:
            out[i] = ("音擎", y)
        elif first_qt is not None and i > first_qt and first_cz is None:
            out[i] = ("音擎", y)
        else:
            out[i] = ("角色" if first_qt is None else "音擎", y)
    return out


def zzz_banner_current(rect, rows) -> int:
    """当前选中第几个卡池：**选中那一行的药丸是黄色描边**，别的行都是灰白边。

    2026-11-24 改（真机截图 _diag/game_grab.png 量的）：
      * 以前找「白色高亮」——未选中的行也有白边，数白像素经常数错行；
      * 现在只看**药丸最左边那一竖条**（窗口宽 0.025~0.060）：那里除了选中行的黄边，
        只有图标本身（常驻的电视图标是黄的），所以按「够长的一整条黄线」计数，
        图标那点零碎黄像素凑不出一条线。找不到返回 -1。
    """
    if not rect or not rows:
        return -1
    try:
        region = _win_frac(rect, 0.025, 0.045, 0.060, 0.66)
        im = crop_game(region).convert("RGB")
        w, h = im.size
        px = im.load()
        need = max(4, int(w * 0.45))          # 一条「线」至少要这么宽
        lines = [0] * h
        for y in range(h):
            n = 0
            for x in range(w):
                r, g, b = px[x, y]
                if r > 185 and g > 140 and b < 115 and (r + g) > 350:
                    n += 1
            lines[y] = n if n >= need else 0

        def score(cy_screen):
            y0 = max(0, int(cy_screen - region[1] - 62))
            y1 = min(h, int(cy_screen - region[1] + 26))
            return sum(lines[y0:y1])

        scores = [(score(y), i) for i, (_k, y) in enumerate(rows)]
        scores.sort(reverse=True)
        top, idx = scores[0]
        second = scores[1][0] if len(scores) > 1 else 0
        if top < 20 or top <= second * 1.5:
            return -1
        return idx
    except Exception:  # noqa: BLE001
        return -1


def zzz_banner_scan(rect, log=print):
    """把卡池列表扫一遍：先认有几行、当前在哪一行，再一格一格读标题。

    返回 {"items": [{"type","title"}...], "cur": 下标}；读不出来就 error。
    """
    rows = zzz_banner_rows(rect)
    if not rows:
        return {"items": [], "cur": 0, "error": "认不出左侧卡池列表"}
    n = len(rows)
    cur = zzz_banner_current(rect, rows)
    log("[banner] 共 %d 个卡池：%s；当前第 %d 个" % (n, [r[0] for r in rows], cur + 1))
    if cur < 0:
        # 认不出高亮就先按到顶：一路 up，标题不变说明到顶了
        for _ in range(n + 2):
            before = zzz_gacha_title(rect)
            pad_press("up", hold=0.09)
            time.sleep(0.75)
            if zzz_gacha_title(rect) == before:
                break
        cur = 0
    items = [{"type": rows[i][0], "title": ""} for i in range(n)]
    idx = cur
    for _ in range(n):
        t = zzz_gacha_title(rect)
        if not t:
            break
        items[idx]["title"] = t
        log("[banner] #%d %s %s" % (idx + 1, items[idx]["type"], t))
        pad_press("down", hold=0.09)
        time.sleep(0.8)
        idx = (idx + 1) % n
    return {"items": items, "cur": (cur + n - 1) % n, "rows": n}


def _banner_thumb(rect):
    """左列表的小缩略图（用来比较「有没有换池子」，完全不依赖 OCR）。"""
    try:
        from PIL import ImageGrab

        region = _win_frac(rect, 0.01, 0.08, 0.22, 0.92)
        return crop_game(region).convert("L").resize((24, 40)).tobytes()
    except Exception:  # noqa: BLE001
        return b""


def zzz_banner_goto_by_position(rect, kind: str, log=print) -> bool:
    """按**位置**切到常驻/邦布，全程不认字。

    列表顺序固定：角色… 音擎… 常驻 邦布（最后两个）。所以：
      邦布 = 最后一行；常驻 = 倒数第二行。
    做法：一路按「下」到 底（画面不再变 / 绕回起点），再按「上」补需要的次数。
    """
    if kind not in ("常驻", "邦布"):
        return False
    up_steps = 1 if kind == "常驻" else 0
    cur = _banner_thumb(rect)
    seen = {cur}
    for i in range(14):
        pad_press("down", hold=0.10)
        time.sleep(0.7)
        nxt = _banner_thumb(rect)
        if nxt == cur:
            log("[banner] 到底了（按了 %d 下）" % (i + 1))
            break
        if nxt in seen:
            log("[banner] 列表是循环的，转回来了")
            break
        seen.add(nxt)
        cur = nxt
    for _ in range(up_steps):
        pad_press("up", hold=0.10)
        time.sleep(0.7)
    log("[banner] 按位置切到 %s（%s）" % (kind, "倒数第二" if up_steps else "最后一行"))
    return True


def zzz_banner_goto(rect, target: int, cur: int, n: int, want_title: str = "", log=print) -> bool:
    """从当前第 cur 个走到第 target 个（按下标差值按 down），最后确认标题。"""
    if n <= 0:
        return False
    steps = (int(target) - int(cur)) % n
    for _ in range(steps):
        pad_press("down", hold=0.09)
        time.sleep(0.8)
    got = zzz_gacha_title(rect)
    log("[banner] 走到第 %d 个：%s（目标：%s）" % (target + 1, got, want_title))
    if want_title and got and want_title not in got and got not in want_title:
        return False
    return True


def zzz_resolve_banner(items, kind=None, name=None, slot=None) -> int:
    """在扫描结果里找目标卡池的下标。找不到返回 -1（调用方该问一句，别瞎按）。

    规则（老大 2026-11-24 定的）：
      1. 说了名字 → 直接按标题匹配；
      2. 说「XX 的专武/音擎」→ 在**角色段**里找 XX，再取**音擎段同序号**那个；
      3. 说「第几个音擎/角色」→ 按段内序号；
      4. 只剩一个（比如音擎只有一个）→ 就是它。
    """
    if not items:
        return -1
    name = str(name or "").strip().strip("{}")
    kind = str(kind or "").strip().strip("{}")
    try:
        slot = int(slot) if slot not in (None, "", 0) else None
    except (TypeError, ValueError):
        slot = None
    if name.startswith("{") or name in ("", "name"):
        name = ""
    if kind.startswith("{") or kind in ("", "kind"):
        kind = ""
    if name:
        pool = [i for i, it in enumerate(items) if not kind or it["type"] == kind]
        for i in pool:
            t = items[i]["title"]
            if name in t or t in name:
                return i
        if kind == "音擎":
            chars = [i for i, it in enumerate(items) if it["type"] == "角色"]
            weapons = [i for i, it in enumerate(items) if it["type"] == "音擎"]
            for k, idx in enumerate(chars):
                t = items[idx]["title"]
                if name in t or t in name:
                    return weapons[k] if k < len(weapons) else -1
    if kind:
        same = [i for i, it in enumerate(items) if it["type"] == kind]
        if slot is not None and 1 <= int(slot) <= len(same):
            return same[int(slot) - 1]
        if len(same) == 1:
            return same[0]
    return -1


def zzz_on_gacha(rect) -> bool:
    """现在是不是在调频页。

    第一判据是**左侧那一列卡池图标**（≥3 行）——只有调频页有这个；底部按钮文字当补充。
    2026-11-24：以前按底部文字判，OCR 认不出就误判成「不在」，于是每次都退出去重进
    （老大说的「她老是退出去重进」）。
    """
    if not rect:
        return False
    try:
        if len(zzz_banner_labels(rect)) >= 3:
            return True
    except Exception:  # noqa: BLE001
        pass
    try:
        if len(_zzz_banner_icon_rows(rect)) >= 3:
            return True
    except Exception:  # noqa: BLE001
        pass
    l, t, r, b = rect
    region = (l, int(t + (b - t) * 0.86), r, b)
    for want in ("调频10次", "调频1次", "信源清单"):
        for scale in (3, 2):
            if ocr_find_proc(want, region=region, timeout=10, scale=scale):
                return True
    return False


def zzz_ensure_gacha(rect, bar=None, tries: int = 14, log=print) -> bool:
    """保证人在调频页：开菜单 → 右挪一格 → A → 看是不是调频页，不是就 B 出来再来。

    不去猜「焦点停在哪一项」（那个判断会差一格），改成**打开后验证**：
    验证通过就停；不对就退回菜单、再右挪一格重试。
    """
    if zzz_on_gacha(rect):
        return True
    for i in range(tries):
        pad_press("b")
        time.sleep(0.7)          # 从子页面退回菜单/世界
        if not sc_zzz_menu_open(rect, bar):
            pad_press("start")
            time.sleep(1.5)
            if not sc_zzz_menu_open(rect, bar):
                continue
        pad_press("right", hold=0.09)
        time.sleep(0.35)
        pad_press("a")
        time.sleep(1.8)
        if zzz_on_gacha(rect):
            log("[banner] 第 %d 次右移后进了调频页" % (i + 1))
            return True
        log("[banner] 第 %d 次没进（继续）" % (i + 1))
    return False


def zzz_open_menu(rect, bar=None, tries: int = 4, log=print) -> bool:
    """把菜单打开并**确认**开着了。

    2026-11-24 实测：新建的手柄第一次按 START 经常被游戏吞掉（要等它认设备），
    所以不能「按一下就当开了」——按完要回读，没开就再按，开成子页面就先 B 退回来。
    """
    if sc_zzz_menu_open(rect, bar):
        return True
    for i in range(tries):
        pad_press("start", hold=0.16)
        time.sleep(1.7)
        if sc_zzz_menu_open(rect, bar):
            log("[menu] 第 %d 次 START 打开了菜单" % (i + 1))
            return True
        log("[menu] 第 %d 次 START 没开出来，退一下再试" % (i + 1))
        pad_press("b")
        time.sleep(0.7)
    return False


def sc_zzz_menu_open(rect, bar=None) -> bool:
    """菜单开着没有：底栏里认出**至少 4 个不同的菜单项**。

    注意：OCR 常把相邻几个标签并成一行（"更多 勘域编队 邮件…"），所以不能按整行相等来判，
    要用「包含」并数**不重复的名字**（2026-11-24：按相等判导致菜单明明开着还判 False，
    然后一直按 START 把菜单开关开关…）。
    """
    if not rect:
        return False
    if bar is None:
        l, t, r, b = rect
        bar = (l + 100, b - 280, r - 60, b - 10)
    rows = ocr_rows(bar, 2)
    found = set()
    for text, _l, _t, _w, _h in rows:
        tx = (text or "").strip()
        for name in ZZZ_MENU:
            if name in tx or tx in name:
                found.add(name)
    return len(found) >= 4


_gdi32 = ctypes.windll.gdi32
_gdi32.CreateCompatibleDC.argtypes = [ctypes.c_void_p]
_gdi32.CreateCompatibleDC.restype = ctypes.c_void_p
_gdi32.CreateCompatibleBitmap.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int]
_gdi32.CreateCompatibleBitmap.restype = ctypes.c_void_p
_gdi32.SelectObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
_gdi32.SelectObject.restype = ctypes.c_void_p
_gdi32.GetDIBits.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint, ctypes.c_uint,
                             ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint]
_gdi32.GetDIBits.restype = ctypes.c_int
_gdi32.DeleteObject.argtypes = [ctypes.c_void_p]
_gdi32.DeleteDC.argtypes = [ctypes.c_void_p]
_user32.GetWindowDC.argtypes = [ctypes.c_void_p]
_user32.GetWindowDC.restype = ctypes.c_void_p
_user32.ReleaseDC.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
_user32.PrintWindow.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint]
_user32.PrintWindow.restype = ctypes.c_bool


_user32.GetDC.argtypes = [ctypes.c_void_p]
_user32.GetDC.restype = ctypes.c_void_p
_gdi32.CreateDIBSection.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint,
                                    ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p,
                                    ctypes.c_uint]
_gdi32.CreateDIBSection.restype = ctypes.c_void_p


def grab_window(hwnd: int):
    """直接截某个窗口的内容（被别的窗口挡着也能截到）。

    照 OneDragon 的 PrintWindow 实现写的（2026-11-24）：
      * 内存 DC 和位图都从**屏幕 DC** 创建（跟窗口 DC 建会 SelectObject 失败）；
      * 位图用 **CreateDIBSection**，直接读指针里的像素（CreateCompatibleBitmap + GetDIBits
        拿不到数据，我第一版就是栽在这）；
      * PrintWindow 用 PW_CLIENTONLY | PW_RENDERFULLCONTENT（=3），DX 游戏才给内容。
    """
    try:
        from PIL import Image

        u, g = _user32, _gdi32
        rect = _RECT()
        u.GetWindowRect(ctypes.c_void_p(int(hwnd)), ctypes.byref(rect))
        w, h = rect.right - rect.left, rect.bottom - rect.top
        if w <= 0 or h <= 0:
            return None
        screen_dc = u.GetDC(None)
        if not screen_dc:
            return None
        mfc = g.CreateCompatibleDC(ctypes.c_void_p(screen_dc))
        if not mfc:
            u.ReleaseDC(None, ctypes.c_void_p(screen_dc))
            return None
        bmi = ctypes.create_string_buffer(40)
        ctypes.c_uint32.from_address(ctypes.addressof(bmi)).value = 40
        ctypes.c_int32.from_address(ctypes.addressof(bmi) + 4).value = w
        ctypes.c_int32.from_address(ctypes.addressof(bmi) + 8).value = -h
        ctypes.c_uint16.from_address(ctypes.addressof(bmi) + 12).value = 1
        ctypes.c_uint16.from_address(ctypes.addressof(bmi) + 14).value = 32
        ctypes.c_uint32.from_address(ctypes.addressof(bmi) + 16).value = 0     # BI_RGB
        bits = ctypes.c_void_p()
        dib = g.CreateDIBSection(ctypes.c_void_p(screen_dc), ctypes.byref(bmi), 0,
                                 ctypes.byref(bits), None, 0)
        img = None
        if dib and bits:
            old = g.SelectObject(ctypes.c_void_p(mfc), ctypes.c_void_p(dib))
            ok = u.PrintWindow(ctypes.c_void_p(int(hwnd)), ctypes.c_void_p(mfc), 3)
            if ok:
                buf = ctypes.string_at(bits, w * h * 4)
                img = Image.frombuffer("RGBA", (w, h), buf, "raw", "BGRA", 0, 1).convert("RGB")
            g.SelectObject(ctypes.c_void_p(mfc), ctypes.c_void_p(old))
            g.DeleteObject(ctypes.c_void_p(dib))
        g.DeleteDC(ctypes.c_void_p(mfc))
        u.ReleaseDC(None, ctypes.c_void_p(screen_dc))
        return img
    except Exception:  # noqa: BLE001
        return None


def ocr_rows_in_image(img, region=None, scale: int = 2, timeout: float = 25.0):
    """对一张 PIL 图做 OCR，返回 [(文字, left, top, w, h)]（坐标是图内的）。

    2026-11-24 修（老大报「不切卡池也不抽」的真凶）：以前这里是**进程内**直接跑 winsdk，
    桌宠是 Qt 进程、COM 已经被 Qt/OLE 初始化过，再初始化一次就抛
    `Module use of python311.dll conflicts with this version of Python.`
    → `pad_banner` 当场异常 → 整张卡中止，于是不切池、也不抽。
    现在跟 `ocr_rows()`/`ocr_find_proc()` 一样**走子进程**（`--image`），认图不再炸。
    """
    if img is None or not _OCR_OK:
        return []
    import json
    import subprocess
    import sys as _sys
    import tempfile
    from pathlib import Path

    from PIL import Image

    try:
        im = img.crop(region) if region else img
        ox, oy = (region[0], region[1]) if region else (0, 0)
        sc = max(1, int(scale or 1))
        if sc != 1:
            im = im.resize((im.width * sc, im.height * sc), Image.LANCZOS)
        tmp = Path(tempfile.gettempdir()) / ("paopao_ocr_img_%d.png" % os.getpid())
        im.convert("RGB").save(str(tmp))
        args = [_sys.executable, os.path.abspath(__file__), "--image", str(tmp)]
        p = subprocess.run(args, capture_output=True, timeout=timeout,
                           creationflags=_CREATE_NO_WINDOW)
        for line in reversed((p.stdout or b"").decode("utf-8", "ignore").splitlines()):
            line = line.strip()
            if not line.startswith("{"):
                continue
            rows = json.loads(line).get("rows") or []
            return [(t, ox + float(l) / sc, oy + float(top) / sc,
                     float(w) / sc, float(h) / sc) for t, l, top, w, h in rows]
    except Exception as exc:  # noqa: BLE001
        print("[ocr] 认图失败：%s" % exc, flush=True)
    return []


def ocr_rows_in_game(rect, region=None, scale: int = 2):
    """认**游戏窗口**里的一块（rect 是游戏窗口，region 是屏幕坐标；都给就按 region 裁）。

    2026-11-24：认标题/认对话框一律走这里——聊天窗盖在游戏上也能认。
    """
    if not rect:
        return []
    box = region or rect
    return ocr_rows_in_image(crop_game(box), None, scale)


def _match_rows(rows, label: str, loose_extra: int = 3):
    """在一堆 OCR 行里找一个按钮词，返回 (x, y, 原文)（图内坐标）；找不到 None。

    规则和 `ocr_find()` 一致：先洗标签（保存(S) → 保存）再比；整行相等优先，
    其次「包含且没多出几个字」（避免把聊天里提到「确认」的那句话当成按钮）。
    """
    want = normalize_label(label).replace(" ", "")
    if not want:
        return None
    best = None
    for text, l, t, w, h in rows:
        got = normalize_label(str(text or "")).replace(" ", "")
        if not got or len(got) > 14:
            continue
        exact = got == want
        loose = (not exact) and len(want) >= 2 and want in got and len(got) <= len(want) + loose_extra
        if not (exact or loose):
            continue
        score = (2 if exact else 1) * 100 - len(got)
        if best is None or score > best[0]:
            best = (score, text, l + w / 2.0, t + h / 2.0)
    if best is None:
        return None
    return (float(best[2]), float(best[3]), best[1])


def ocr_find_in_game(label: str, rect, scale: int = 2):
    """在游戏窗口的截图里找字，返回**屏幕坐标** (x, y, 原文)；找不到 None。"""
    if not rect:
        return None
    for sc_ in (scale, max(1, int(scale) + 1)):
        hit = _match_rows(ocr_rows_in_game(rect, None, sc_), label)
        if hit:
            return (rect[0] + hit[0], rect[1] + hit[1], hit[2])
    return None


def ocr_find_in_game_part(label: str, rect, box, scale: int = 2):
    """在游戏窗口的**某一块**里找字（box 是相对窗口的比例 (x0, y0, x1, y1)）。

    2026-11-24：整窗 OCR 有个坑——1938x1127 窗口放大 2 倍是 3876x2254，
    WinRT 那边会自己缩，**右上角那个小小的「跳过」就认不出来了**；
    量好位置只认那一小块，又快又准。
    """
    if not rect:
        return None
    region = _win_frac(rect, *(tuple(box) + (0, 0, 0))[:4])
    for sc_ in (scale, max(1, int(scale) + 1)):
        hit = _match_rows(ocr_rows_in_image(crop_game(region), None, sc_), label)
        if hit:
            return (region[0] + hit[0], region[1] + hit[1], hit[2])
    return None


# 抽卡动画右上角那块「跳过」（真机位置：窗口右上 0.78~1.0 宽、0~0.10 高）
ZZZ_SKIP_BOX = (0.78, 0.0, 1.0, 0.10)
# 确认框一般在屏幕中间
ZZZ_DIALOG_BOX = (0.22, 0.30, 0.82, 0.82)


def crop_game(region):
    """按屏幕坐标裁一块图：**优先从游戏窗口的截图里裁**（被聊天窗挡住也不怕），
    截不到才退回截屏幕。

    ⚠ 从截图里裁的是**客户区**（`grab_window` 是 PW_CLIENTONLY，图从客户区左上角开始），
    所以这里减的是客户区原点，不是窗口原点——差一个标题栏（38 像素）就会点偏
    （2026-11-24 「点跳过点成最小化」就是这么来的）。
    """
    pinned = _sv_pinned_hwnd()
    hwnd = pinned or find_game_window()
    if hwnd:
        img = grab_window(hwnd)
        if img is None and pinned:
            # 窗口被最小化/切走后，PrintWindow 可能暂时截不到：先还原它再试一次。
            _sv_pinned_front()
            time.sleep(0.3)
            img = grab_window(hwnd)
        if img is not None:
            # ⚠ grab_window 用 PW_CLIENTONLY 截的，图里内容从**客户区左上角**开始，
            # 所以这里减的必须是客户区原点（窗口原点会差一圈边框/标题栏，实测 (9,38) 物理像素，
            # 表现就是「鼠标落在按钮左上方」——老大 2026-12-13 亲眼看到的）。
            base = client_rect(hwnd) or _window_rect(hwnd)
            if base:
                l, t = base[0], base[1]
                box = (int(region[0] - l), int(region[1] - t),
                       int(region[2] - l), int(region[3] - t))
                box = (max(0, box[0]), max(0, box[1]),
                       min(img.width, box[2]), min(img.height, box[3]))
                if box[2] > box[0] and box[3] > box[1]:
                    return img.crop(box)
        if pinned:
            # 实测这个 Unity 窗口 PrintWindow 常返回失败/空图。钉住窗口时**只允许**
            # 在确认目标游戏就在前台、没被最小化时退回屏幕抓取；被别的程序压着就返回
            # None，绝不把 DSH/浏览器文字当成游戏内容。
            if not _sv_pinned_front():
                return None
            time.sleep(0.15)
            try:
                from PIL import ImageGrab
                return ImageGrab.grab(bbox=region)
            except Exception:  # noqa: BLE001
                return None
    try:
        from PIL import ImageGrab

        return ImageGrab.grab(bbox=region)
    except Exception:  # noqa: BLE001
        return None


# 常驻池/邦布池的大标题是固定的（老大 2026-11-24 给的），按标题认比按位置稳
ZZZ_FIXED_TITLES = {"常驻": ("热门卡司",), "邦布": ("卓越搭档",)}


def zzz_title_rows(rect, scale: int = 3) -> list:
    """调频页右上那行标题所在的几条 OCR 行（排障用：把原始行打出来看认成什么）。"""
    if not rect:
        return []
    l, t, r, b = rect
    w, h = r - l, b - t
    # 2026-11-24：原来 0.06~0.20 把「答案在风中」的下半截切掉了（只认到半个字），
    # 往上放宽到 0.23、左边从 0.55 起，标题整行才进画面。
    region = (int(l + w * 0.55), int(t + h * 0.07), int(r - 3), int(t + h * 0.23))
    img = crop_game(region)
    return [x for x in ocr_rows_in_image(img, None, scale) if x[4] >= 14]


def _title_score(text: str) -> tuple:
    """一行字有多像「卡池标题」：汉字多、够高、别是数字/「剩余07天」这种。"""
    tx = (text or "").strip()
    if not tx:
        return (0, 0)
    cjk = sum(1 for ch in tx if "\u4e00" <= ch <= "\u9fff")
    bad = any(k in tx for k in ("剩余", "天", "%", "UP", "概率", "07"))
    return (cjk - (5 if bad else 0), len(tx))


def zzz_title_text(rect) -> str:
    """调频页右上那行标题的文字（热门卡司/卓越搭档这种是普通字，能认）。"""
    rows = zzz_title_rows(rect)
    if not rows:
        return ""
    rows.sort(key=lambda z: (-_title_score(z[0])[0], -z[4]))
    best = (rows[0][0] or "").strip()
    return best if _title_score(best)[0] > 0 else ""


def zzz_banner_goto_by_title(rect, kind: str, max_steps: int = 8, log=print) -> bool:
    """按**固定标题**切到常驻/邦布：一下一下按方向键，每下都读标题，命中就停。

    2026-11-24 重写（老大报「说不切就不切」）：
      * **一次只按一下**再读标题。以前是「按一下 → 用像素比有没有变 → 没变就再按」，
        而那块像素里有动态背景，永远「变了」，实际一口气按三下，单数的序号永远读不到
        （真机日志里就是按了 14 下才停）；
      * **先往下扫，按不动就改成往上扫**。真机实测：列表走到最后一行时再按「下」
        标题就不动了（不是文档里写的「循环」），所以在邦布池那一刻一直按「下」永远
        到不了上面的常驻池——这正是老大那次「切不过去」的第二层原因。
    """
    names = ZZZ_FIXED_TITLES.get(kind)
    if not names:
        return False

    def match(t: str) -> bool:
        return bool(t and any(n in t or t in n for n in names))

    state = {"prev": None}

    def scan(direction: str, steps: int) -> str:
        """扫一段：'found' / 'stuck' / 'no'。"""
        for i in range(steps):
            title = zzz_title_text(rect)
            log("[banner] 按%s第 %d 次读到标题：%r" % (direction, i + 1, title))
            if match(title):
                log("[banner] 就是 %s 池（%s）" % (kind, title))
                return "found"
            if title and title == state["prev"]:
                log("[banner] 按「%s」不动了（到头了）" % direction)
                return "stuck"
            state["prev"] = title
            pad_press(direction, hold=0.11)
            time.sleep(1.05)
        return "no"

    if scan("down", max_steps) == "found":
        return True
    state["prev"] = None
    if scan("up", max_steps) == "found":
        return True
    log("[banner] 上下来回都扫过，没读到 %s 的标题（最后读到 %r）"
        % (kind, zzz_title_text(rect)))
    return False


def pad_warmup() -> None:
    """新建虚拟手柄后游戏要先认设备，**第一下按键经常被吞**（实测）。先空按一下。"""
    if not gamepad_available():
        return
    time.sleep(0.3)
    pad_press("back", hold=0.05)
    time.sleep(0.35)


def _ocr_passes(img):
    """同一块小图，几种预处理**各认一遍**（生成器，一种一 yield，方便边认边判）。

    2026-11-24 真机踩出来的结论：**没有哪一档是万能的**——
      * 有的帧原图 scale=2 就能认（`跳过`）；
      * 有的帧要原图 scale=3（认成「趾过」）；
      * 还有的帧只有「灰度 + 放大 2 倍 + scale=3」能认（认成「跷过」）。
    所以别「第一趟有结果就收工」，逐档试、命中就停。
    """
    yield ocr_rows_in_image(img, None, 2)
    yield ocr_rows_in_image(img, None, 3)
    try:
        from PIL import ImageOps

        # 放大**必须用默认重采样**（BICUBIC）：LANCZOS 会把这些字的笔画锐化成 OCR 认不出的样子
        big = ImageOps.grayscale(img).resize((img.width * 2, img.height * 2))
        # ⚠ 这一档是 2 倍图，坐标要**除回 2**（2026-11-24 发现的：这一档给的坐标是图内 2 倍，
        # 用它去点会飞出好几十像素——「点跳过点成最小化」很可能也有它一份）
        rows = ocr_rows_in_image(big, None, 3)
        yield [(t, x / 2.0, y / 2.0, w / 2.0, h / 2.0) for (t, x, y, w, h) in rows]
    except Exception:  # noqa: BLE001
        return


def ocr_rows_boosted(img):
    """小字/艺术字专用：把 `_ocr_passes()` 几档结果并成一份（给「整段认出来再判断」用）。"""
    rows = []
    for part in _ocr_passes(img):
        rows.extend(part or [])
    return rows


def zzz_skip_visible(rect) -> bool:
    """抽卡动画右上角有没有「跳过」。

    只认那一小块（ZZZ_SKIP_BOX），**而且必须带「过」字**——真机 OCR 会把「跳过」
    认成「跷过」「趾过」（就差一个字），所以别拿整词去等它；那一块平时只有货币数字，
    没有汉字，出现个「过」就一定是它。
    """
    if not rect:
        return False
    region = _win_frac(rect, *ZZZ_SKIP_BOX)
    crop = crop_game(region)
    for rows in _ocr_passes(crop):
        for text, _l, _t, _w, _h in rows or []:
            tx = str(text or "").strip()
            if "过" in tx or "跳" in tx or "趄" in tx:
                return True
    return False


def zzz_dialog_text(rect) -> str:
    """中间那块弹出框里认到的所有字（拼成一句），没有返回 ""。

    2026-11-24 老大说明的真实规则：**抽数够 → 按 Y 直接进动画（不弹框）；抽数不够 →
    弹确认框，要点一下确认才抽**。所以这里认到的框大概率就是「道具不够」那个，
    具体是什么交给 `zzz_dialog_kind()` 分，按不按 A 归老大的「确认」口令。
    """
    if not rect:
        return ""
    region = _win_frac(rect, *ZZZ_DIALOG_BOX)
    parts = []
    for text, _l, _t, _w, _h in ocr_rows_boosted(crop_game(region)):
        tx = str(text or "").strip()
        if tx:
            parts.append(tx)
    return " ".join(parts)


_ZZZ_CONFIRM_WORDS = ("确认", "確認", "确定", "確定", "是否")


def zzz_dialog_kind(rect) -> str:
    """弹出框是哪一种：'pull'(带调频字样) / 'buy'(带购买/菲林) / 'other' / ''(没有框)。

    只判「有没有框、像哪种」，**不替老大按 A**——按 A 是「确认」口令那一步的事。
    """
    txt = zzz_dialog_text(rect)
    if not txt:
        return ""
    if not any(w in txt for w in _ZZZ_CONFIRM_WORDS):
        return ""
    if any(w in txt for w in ("调频", "調頻")):
        return "pull"
    if any(w in txt for w in ("购买", "購買", "充值", "商店", "菲林", "支付", "补给")):
        return "buy"
    if any(w in txt for w in _ZZZ_CONFIRM_WORDS):
        return "other"
    return ""


# 结果页底部那条「A 确认」（真机在窗口 x≈0.43、y≈0.75 一带）
ZZZ_RESULT_BOX = (0.30, 0.66, 0.72, 0.86)
# 结果页最底下那行小字：「RS 道具详情」「点击空白处关闭」「社群分享」——普通字，OCR 认得
ZZZ_RESULT_HINT_BOX = (0.15, 0.76, 1.0, 0.96)
_ZZZ_RESULT_HINTS = ("道具详情", "道具詳情", "空白处", "空白處", "分享", "点击关闭")


def zzz_result_page(rect) -> bool:
    """现在是不是「调频结果」页。

    2026-11-24 实测：那行大字「调频结果」是艺术字，OCR 认不出来；按钮「A 确认」也时灵时不灵。
    但底部那几行小字（「RS 道具详情」「点击空白处关闭」「社群分享」）是**普通字体**，认得稳
    ——就拿它们当指纹，再加一条「左侧卡池列表已经不在了」。
    """
    if not rect:
        return False
    if len(zzz_banner_labels(rect)) >= 2:
        return False
    region = _win_frac(rect, *ZZZ_RESULT_HINT_BOX)
    text = " ".join(str(r[0] or "").strip() for r in ocr_rows_boosted(crop_game(region)))
    return any(w in text for w in _ZZZ_RESULT_HINTS)


def zzz_confirm_button(rect) -> bool:
    """结果页/确认框上有没有可点的「确认」按钮（按钮字认不出时还有 zzz_result_page 兜底）。"""
    if not rect:
        return False
    region = _win_frac(rect, *ZZZ_RESULT_BOX)
    for text, _l, _t, _w, _h in ocr_rows_boosted(crop_game(region)):
        tx = str(text or "").strip()
        if ("确" in tx or "確" in tx) and len(tx) <= 8:
            return True
    return False


def zzz_skip_cutscene(rect, tries: int = 4, log=print) -> bool:
    """抽卡动画有「跳过」就按 **START（三个横杠/菜单键）** 跳掉。

    2026-11-24 老大指正的：跳过就是三个横杠那个键（截图里「跳过」前面画的就是它）。
    老大又补了一条：**他不说「跳过」，她不许自己跳**——所以这个函数只给「跳过」口令用，
    抽卡那张卡不会自动调它。
    """
    skipped = False
    for _ in range(tries):
        if not zzz_skip_visible(rect):
            break
        log("[skip] 有「跳过」，按 START 跳掉")
        pad_press("start", hold=0.12)
        time.sleep(1.6)
        skipped = True
    return skipped


def zzz_skip_now(rect, log=print) -> tuple:
    """老大说「跳过」：只在真看到「跳过」时按 START（没有就不按，免开菜单）。"""
    if not rect:
        return False, "没找到游戏窗口"
    if not zzz_skip_visible(rect):
        return False, "现在没看到「跳过」（不在抽卡动画里）"
    zzz_skip_cutscene(rect, log=log)
    return True, "跳过了"


def zzz_press_confirm(rect, log=print, tries: int = 3) -> tuple:
    """老大说「确认 / 关闭」：有确认框就按 A，在「调频结果」页也按 A，别的页面一律不按。

    Why 这么小心：A 在调频页上是「定制调频」，乱按一下画面就跑了。
    Why 要**按完再验一遍**：新建的虚拟手柄，游戏第一下按键经常被吞（Y 上已经踩过一次）。
    所以按完看结果页/确认框还在不在，还在就再按一次（最多 tries 次）。
    """
    if not rect:
        return False, "没找到游戏窗口"
    for i in range(max(1, int(tries))):
        kind = zzz_dialog_kind(rect)
        if kind:
            log("[confirm] 有确认框（%s），按 A（第 %d 次）" % (kind, i + 1))
            pad_press("a", hold=0.12)
            time.sleep(1.4)
            if not zzz_dialog_kind(rect):
                return True, "确认了"
            continue
        if zzz_confirm_button(rect) or zzz_result_page(rect):
            log("[confirm] 是「调频结果」页，按 A 关掉（第 %d 次）" % (i + 1))
            pad_press("a", hold=0.12)
            time.sleep(1.2)
            if not (zzz_confirm_button(rect) or zzz_result_page(rect)):
                return True, "把调频结果关了"
            continue
        break
    return False, "屏幕上没有要确认的东西"


def zzz_pull_once(rect, log=print, dry_run: bool = False) -> tuple:
    """在调频页按 Y 抽十连（调频10次）：**只负责按开头，跳动画/关结果页都等老大发话**。

    2026-11-24 老大更正的完整流程：
      * 抽数够 → 按 Y **直接进动画**，不弹确认框；
      * 抽数不够 → 弹确认框，**要点一下确认才抽**（这一步归老大的「确认」口令，这边不点）；
      * 动画右上角的「跳过」（三个横杠 = START）要老大说「跳过」才按；
      * 结果页的「确认」也要老大说「确认/关闭」才按 A。
    所以这函数看到「跳过」就回来报一句「抽了，要跳就说跳过」，**不自己往下做**。

    dry_run=True：只在「本来就该等确认」的时候有意义（这里不再自动按任何键）。
    """
    if not rect:
        return False, "没找到游戏窗口"
    if len(zzz_banner_labels(rect)) < 2:
        return False, "现在不在调频页（左侧没有卡池列表）"
    # 按 Y，没反应就再按一次：**新建的虚拟手柄，游戏第一下按键经常直接吞掉**
    # （2026-11-24 实测：这轮切池是「一进来就命中」，Y 成了整个进程的第一下按键 → 啥也没发生）。
    # 不敢用 pad_warmup() 里那下 `back` 热身：B 在调频页上会退回上一层，比被吞更糟。
    for attempt in range(1, 4):
        pad_press("y", hold=0.14)
        t0 = time.time()
        while time.time() - t0 < 6.0:
            time.sleep(0.8)
            if zzz_skip_visible(rect):
                log("[pull] 动画出来了（看到「跳过」，第 %d 次按 Y，%.1fs）→ 停这儿，等老大发话"
                    % (attempt, time.time() - t0))
                return True, "抽了（动画在放；说「跳过」我就按 START）"
            kind = zzz_dialog_kind(rect)
            if kind:
                txt = zzz_dialog_text(rect)
                log("[pull] 弹了确认框（%s：%r）→ 停这儿，等老大说「确认」" % (kind, txt[:40]))
                return False, "弹了确认框（多半是抽数不够），你说「确认」我才点"
        log("[pull] 第 %d 次按 Y 没反应，再按一次" % attempt)
    return False, "按了 Y 没反应（不在调频页，或者抽卡道具不够）"


# ---------------- 通用：抽卡动画「跳过」/ 随便点（2026-11-24 傍晚，老大给星铁截图） ----------------
# 星铁抽卡动画右上角那个「▶|」跳过：真机量出来在窗口 **右边留 3.1%、上边留 5.3%** 的位置
# （1938x1127 的窗口 → (1975, 274) 屏幕坐标）。点一下就直接跳到「结果展示」页，实测有效。
HSR_SKIP_MARGIN_X = 0.031
HSR_SKIP_MARGIN_Y = 0.053


def _game_rect_now() -> tuple:
    """当前游戏窗口的屏幕矩形（没有就 None）。"""
    try:
        hwnd = find_game_window()
        if not hwnd:
            return None
        for h, _title, rect, _mini in list_windows():
            if h == hwnd:
                return rect
    except Exception:  # noqa: BLE001
        pass
    return None


def results_page_visible(rect) -> bool:
    """是不是抽卡的「结果展示」页：左上角那四个字（普通字体，OCR 认得）。

    2026-11-24 19:1x 老大报「让她关闭还是关不掉」——根因就在这块裁图：
    游戏窗口**带一条 40 像素左右的标题栏**（`崩坏：星穹铁道`），
    以前只裁到窗口高度的 9%（≈101px），标题栏吃完只剩 60px，把「结果展示」四个字切掉一半，
    OCR 一个都认不出来 → 她以为没在结果页，当然就不点 ✕。
    现在裁到 20%（≈225px），标题栏 + 头部都进来。
    """
    if not rect:
        return False
    region = _win_frac(rect, 0.0, 0.0, 0.35, 0.20)
    for rows in _ocr_passes(crop_game(region)):
        for text, *_rest in rows or []:
            tx = str(text or "")
            if "结果展示" in tx or "結果展示" in tx:
                return True
    return False


def warp_page_visible(rect) -> bool:
    """是不是还停在抽卡（跃迁/调频）页面上——底下一排按钮：「跃迁1次/10次」「查看详情」…

    为什么要判这个：抽卡动画和结果页都会**盖住整屏**，底下那排按钮就没了。
    有了它才敢做「点不动就点 10 下屏幕」的兜底——停在跃迁页上乱点，很容易点到「跃迁1次」
    真抽出去一张（2026-11-24 差点踩到，幸好没抽）。
    """
    if not rect:
        return False
    region = _win_frac(rect, 0.20, 0.84, 1.0, 0.99)
    for rows in _ocr_passes(crop_game(region)):
        for text, *_rest in rows or []:
            tx = str(text or "")
            if any(w in tx for w in ("跃迁", "祈愿", "查看详情", "角色试用", "调频1次", "调频10次")):
                return True
    return False


def _skip_corner(rect) -> tuple:
    """抽卡动画右上角那个「跳过」/结果页右上角那个「✕」的屏幕坐标（同一个位置）。"""
    w, h = rect[2] - rect[0], rect[3] - rect[1]
    return (int(rect[2] - w * HSR_SKIP_MARGIN_X), int(rect[1] + h * HSR_SKIP_MARGIN_Y))


def close_results_page(rect, log=print, tries: int = 2) -> bool:
    """结果展示页右上角的 ✕：点掉，回到抽卡界面（老大 2026-11-24 补的）。"""
    if not rect:
        return False
    sx, sy = _skip_corner(rect)
    for i in range(max(1, int(tries))):
        if not results_page_visible(rect):
            return True
        log("[skip] 结果页右上角 叉 点掉（第 %d 次）" % (i + 1))
        click_at(sx, sy)
        time.sleep(1.0)
    return not results_page_visible(rect)


def screen_mean_brightness(rect) -> float:
    """游戏窗口中间那块的**平均亮度**（0-255）。抽卡动画是黑星空 ≈60，跃迁页有大图 ≈160。"""
    if not rect:
        return 255.0
    try:
        region = _win_frac(rect, 0.15, 0.15, 0.85, 0.85)
        im = crop_game(region).convert("L")
        from PIL import ImageStat

        return float(ImageStat.Stat(im).mean[0])
    except Exception:  # noqa: BLE001
        return 255.0


def find_close_button(rect):
    """在窗口右上角**找那个白色圆底的 ✕** → 屏幕坐标 (x, y)；找不到返回 None。

    老大 2026-11-24：*「可不可以让她点叉就去找 x 呀」*——以前是按固定比例算坐标，
    换个游戏（原神 ✕ 在 4.9%、星铁在 3.1%）就点空。这里直接按像素找：
    右上角那块里，**一坨亮的、方方正正的东西**（白圆底 + 深色 ✕）就是它。
    做法：二值化 → 连通块 → 挑「大小像 20~80 像素、差不多是正方形」的那一坨。
    """
    if not rect:
        return None
    try:
        region = _win_frac(rect, 0.86, 0.0, 1.0, 0.09)
        im = crop_game(region)
        if im is None:
            print("[close-btn] 截不到图：%s" % (region,), flush=True)
            return None
        img_size = im.size
        im = im.convert("L")
        w, h = im.size
        if w < 40 or h < 25:
            return None
        px = im.load()
        seen = bytearray(w * h)
        best = None
        for y0 in range(h):
            for x0 in range(w):
                if px[x0, y0] <= 195 or seen[y0 * w + x0]:
                    continue
                stack = [(x0, y0)]
                seen[y0 * w + x0] = 1
                xs = []
                ys = []
                while stack:
                    x, y = stack.pop()
                    xs.append(x)
                    ys.append(y)
                    for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                        nx, ny = x + dx, y + dy
                        if 0 <= nx < w and 0 <= ny < h and not seen[ny * w + nx] \
                                and px[nx, ny] > 195:
                            seen[ny * w + nx] = 1
                            stack.append((nx, ny))
                if len(xs) < 150:
                    continue
                bw = max(xs) - min(xs) + 1
                bh = max(ys) - min(ys) + 1
                if not (16 <= bw <= 90 and 16 <= bh <= 90):
                    continue
                if abs(bw - bh) > 14:          # 圆的 / 方的；长条是文字
                    continue
                if len(xs) / float(bw * bh) < 0.35:   # 太稀（描边字）不算
                    continue
                best = ((min(xs) + max(xs)) / 2.0, (min(ys) + max(ys)) / 2.0)
                break
            if best:
                break
        if not best:
            return None
        return int(region[0] + best[0]), int(region[1] + best[1])
    except Exception as exc:  # noqa: BLE001
        print("[close-btn] 出错：%r" % (exc,), flush=True)
        return None


def genshin_results_visible(rect) -> bool:
    """原神的抽卡结果页：一排十张、**没有「结果展示」那行字**，但左边那张卡上有「转化」。"""
    if not rect:
        return False
    try:
        for rows in _ocr_passes(crop_game(rect)):
            for row in rows or []:
                text = str(row[0] or "")
                if "转化" in text or "轉化" in text:
                    return True
    except Exception:  # noqa: BLE001
        pass
    return False


def close_target(rect, log=print):
    """算「关闭/点关闭」该点哪儿：抽卡结果页右上角那个 ✕。

    老大 2026-11-24：*「抽卡跳过之后，我让她关闭/点关闭没反应。」*
    结果页只有个 ✕ 图标，没有「关闭」两个字，所以 `click_text(关闭)` 永远找不到——
    这里直接按「结果页 → 右上角同一个角」的坐标给她。

    原神和星铁的 ✕ 位置不一样（原神在右边留 8% 的地方，星铁贴边留 3%），按游戏分开算。
    """
    if not rect:
        return False, "没找到游戏窗口"
    gw = find_game_window()
    # 2026-12-12：蓝色星原的观测页**没有**右上角那个白圆底 ✕（那一带是货币和花纹），
    # `find_close_button` 会把花纹当 ✕ 点下去（真机踩过：说关了其实没关）。
    # 这游戏反正 ESC 就退，直接交回给 ESC 兜底。
    if gw and any(w in (_window_title(gw) or "") for w in ("AzurPromilia", "蓝色星原")):
        log("[close] 蓝色星原没有 叉 图标，交给 ESC 退")
        return False, "蓝色星原用 ESC 退"
    if gw and foreground_hwnd() != gw:
        focus_hwnd(gw)
        time.sleep(0.3)
    # ① **找那个 ✕**（老大 2026-11-24：「点叉就去找 x」）——不再按固定比例猜
    #    原神结果页没有「转化」以外的特征（而且「转化」只有出重复角色才有），
    #    所以这里只认「右上角那个白圆底 ✕」，跟页面是什么无关。
    #    截图偶尔会截到她自己压在上面的气泡 → 试三次，别一次没认到就放弃。
    btn = None
    for _try in range(3):
        btn = find_close_button(rect)
        if btn:
            break
        time.sleep(0.25)
    if btn:
        log("[close] 找到右上角那个 叉 在 (%d,%d)" % btn)
        return True, {"x": btn[0], "y": btn[1], "label": "关闭"}
    # ② 图标没认到时：确认「这确实是结果页」（星铁那行字 / 原神那张卡的「转化」）就按老位置点
    sx, sy = _skip_corner(rect)
    if results_page_visible(rect):
        log("[close] 没认到 叉 图标，按星铁结果页的位置点 (%d,%d)" % (sx, sy))
        return True, {"x": sx, "y": sy, "label": "关闭"}
    if genshin_results_visible(rect):
        gx = int(rect[2] - (rect[2] - rect[0]) * 0.049)
        gy = int(rect[1] + (rect[3] - rect[1]) * 0.042)
        log("[close] 没认到 叉 图标，按原神结果页的位置点 (%d,%d)" % (gx, gy))
        return True, {"x": gx, "y": gy, "label": "关闭"}
    log("[close] 这一屏没找到 叉，也没认出是结果页")
    return False, "没找到右上角那个 ✕"


def nh_open_gacha(rect, log=print):
    """《异环》走到「抽弧盘界面」：ESC → 商城 → 弧盘商店 → 回音特刊。

    老大 2026-11-24 21:0x 真机一步步验过：这三下都是 OCR 认字点的，
    点完就进到「奇迹盒盒 + ×10 + 研募」那一屏。已经在那屏就什么都不点。
    """
    if not rect:
        return False, "没找到游戏窗口"

    def on_pull_page() -> bool:
        for w in ("奇迹盒", "可随机获得", "研募", "已获得"):
            try:
                if ocr_find_proc(w, region=rect, scale=2):
                    return True
            except Exception:  # noqa: BLE001
                pass
        return False

    def click_word(words, tries: int = 3, wait: float = 0.9) -> str:
        for _ in range(max(1, tries)):
            for w in words:
                try:
                    hit = ocr_find_proc(w, region=rect, scale=2)
                except Exception:  # noqa: BLE001
                    hit = None
                if hit:
                    log("[nh] 点「%s」(%d,%d)" % (w, hit[0], hit[1]))
                    click_at(int(hit[0]), int(hit[1]))
                    time.sleep(wait)
                    return w
            time.sleep(0.4)
        return ""

    if on_pull_page():
        return True, "已经在抽卡界面"
    if not click_word(("商城",), tries=1):
        # 商店没开：按 ESC 叫出手机菜单，再点商城
        log("[nh] 没看到商城入口，按 ESC 打开菜单")
        press_key("esc")
        time.sleep(1.2)
        click_word(("商城",), tries=2)
    if on_pull_page():
        return True, "到抽卡界面了"
    if not click_word(("弧盘商店",), tries=2):
        return False, "没找到「弧盘商店」"
    if on_pull_page():
        return True, "到抽卡界面了"
    if not click_word(("回音特刊", "弧盘研募计划"), tries=2):
        return False, "没找到「回音特刊」"
    if on_pull_page():
        return True, "到抽卡界面了"
    return False, "点了「回音特刊」但没进抽卡界面"


def nh_pull_target(rect, log=print):
    """《异环》抽弧盘：确认在抽卡界面，再算出「研募」按钮的位置。

    老大 2026-11-24 给的流程：集市 → 点金商店 → 弧盘商店 → 弧盘研募 → 选弧盘
    → 奇迹盒盒 → 抽弧盘界面（右下角「×10」+「研募」，点研募就抽）。

    「研募」两个大字在按钮上是灰底白字，OCR 认不出来（实测只认出正文里的「研募」），
    所以：先用正文里的关键词确认**现在就是那一屏**，再按固定比例点按钮
    （1920x1080 客户区实测：按钮中心 ≈ (1257, 762) → (0.655, 0.706)）。
    """
    if not rect:
        return False, "没找到游戏窗口"
    page_ok = False
    for word in ("研募", "奇迹盒", "可随机获得", "已获得"):
        try:
            hit = ocr_find_proc(word, region=rect, scale=2)
        except Exception:  # noqa: BLE001
            hit = None
        if hit:
            page_ok = True
            log("[nh] 认出「%s」在 (%d,%d)，确认是抽弧盘界面" % (word, hit[0], hit[1]))
            break
    if not page_ok:
        return False, "看着不在抽弧盘界面（没认出研募/奇迹盒）"
    # 2026-11-24 21:0x 真机实测（1920x1080 客户区）：研募按钮中心 = (0.828, 0.784)
    x = int(rect[0] + (rect[2] - rect[0]) * 0.828)
    y = int(rect[1] + (rect[3] - rect[1]) * 0.784)
    log("[nh] 点研募 (%d,%d)" % (x, y))
    return True, {"x": x, "y": y, "label": "研募"}


# ---------------- 《异环》卡池切换（2026-11-24 老大要的） ----------------
# 角色卡池（集市页）左边一列三行：从上到下 = 卡池一/二/三（前两个限定、第三个「世间奇遇」常驻）
NH_ROLE_FX = 0.112
NH_ROLE_FY = (0.206, 0.355, 0.479)
# 弧盘卡池（弧盘研募页）底下一排两个：从左到右 = 卡池一/二（回音特刊、决意特刊）
NH_ARC_FY = 0.521
NH_ARC_FX = (0.273, 0.424)


def nh_banner_target(rect, index=1, kind="role", log=print):
    """算《异环》第 N 个卡池该点哪儿 → (ok, {"x","y","label"} 或一句话)。

    `kind="role"`：集市页左边那列（竖排，从上到下 1/2/3）；
    `kind="arc"` ：弧盘研募页底下那排（横排，从左到右 1/2）。
    先认一下「确实在这类卡池界面」，认不到就不点（集市里也有别的按钮，点错就买东西了）。
    """
    if not rect:
        return False, "没找到游戏窗口"
    try:
        n = int(index)
    except Exception:  # noqa: BLE001
        n = 1
    if kind == "arc":
        words = ("弧盘研募计划", "回音特刊", "决意特刊", "弧盘选购", "弧盘精选")
    else:
        words = ("进入棋盘", "世间奇遇", "电子人之梦", "破晓前")
    page_ok = False
    for w in words:
        try:
            if ocr_find_proc(w, region=rect, scale=2):
                page_ok = True
                log("[nh] 认得「%s」，确认在卡池页" % w)
                break
        except Exception:  # noqa: BLE001
            pass
    if not page_ok:
        log("[nh] 没认出卡池页的关键字（%s）" % "/".join(words))
    if kind == "arc":
        xs = NH_ARC_FX
        n = max(1, min(n, len(xs)))
        x = rect[0] + int((rect[2] - rect[0]) * xs[n - 1])
        y = rect[1] + int((rect[3] - rect[1]) * NH_ARC_FY)
    else:
        ys = NH_ROLE_FY
        n = max(1, min(n, len(ys)))
        x = rect[0] + int((rect[2] - rect[0]) * NH_ROLE_FX)
        y = rect[1] + int((rect[3] - rect[1]) * ys[n - 1])
    log("[nh] 切到卡池%d（%s）(%d,%d)" % (n, kind, x, y))
    return True, {"x": x, "y": y, "label": "卡池%d" % n}


# ---------------- 《异环》卡池：认页面 / 读名字 / 按名字切 ----------------
# 角色池（集市页）右边那行大字是卡池名，比如「电子人之梦」「破晓前」「真红」
NH_ROLE_TITLE = (0.72, 0.08, 1.0, 0.24)
# 角色池中间那个「S 真红」徽章：切换后等两秒才会出角色名（老大 2026-11-24 22:1x 指的）
# 角色名徽章「S 某某」不是固定位置：每个角色旁边一个，池子里几个角色就有几个
NH_ROLE_BADGE = (0.18, 0.34, 0.80, 0.86)
# 弧盘池（弧盘商店）左边那个大标题是卡池名，比如「回音特刊」「决意特刊」
NH_ARC_TITLE = (0.14, 0.26, 0.50, 0.42)


def _rows_text(rect, region) -> str:
    """把一块区域里认到的字拼起来（去空格）。"""
    try:
        crop = crop_game(_win_frac(rect, *region))
        if crop is None:
            return ""
        best = ""
        for rows in _ocr_passes(crop):
            txt = "".join(str(r[0] or "") for r in (rows or [])).replace(" ", "")
            if len(txt) > len(best):
                best = txt
        return best
    except Exception:  # noqa: BLE001
        pass
    return ""


# 手机菜单里「集市」「商城」两个图标的位置（1920x1080 客户区真机量的）
NH_ICON_JISHI = (1540, 1070)
NH_ICON_SHANGCHENG = (1540, 760)


def nh_ensure_list(rect, kind="role", log=print):
    """确保停在**卡池列表页**：在池子里面就 ESC，在街上就 ESC→集市/商城（→弧盘商店）。"""
    page = nh_page_kind(rect)
    want = kind if kind in ("role", "arc") else ""
    for _ in range(3):
        if want and page == want:
            return page
        if page in ("role", "arc") and not want:
            return page
        if page == "role" and want == "arc":
            # 角色页左下角「弧盘研募」直接进弧盘页
            x = rect[0] + int((rect[2] - rect[0]) * 0.055)
            y = rect[1] + int((rect[3] - rect[1]) * 0.864)
            log("[nh] 角色页左下角「弧盘研募」(%d,%d)" % (x, y))
            click_at(x, y)
            time.sleep(1.8)
            page = nh_page_kind(rect)
            continue
        log("[nh] 不在列表页（%s），试着退回/进去" % (page or "没认出来"))
        if page == "inside":
            press_key("esc")
            time.sleep(1.3)
        else:
            # 可能在大世界：先叫手机菜单；**只有确认是手机菜单（认得到「商城」）才盲点图标**——
            # 2026-11-24 22:5x 真机教训：在商店里盲点位置，点开了一个「购买」对话框（幸好没买成）
            press_key("esc")
            time.sleep(1.4)
            menu_ok = False
            try:
                menu_ok = bool(ocr_find_proc("商城", region=rect, scale=2))
            except Exception:  # noqa: BLE001
                menu_ok = False
            if not menu_ok:
                log("[nh] 没认出手机菜单，不敢盲点（免得点开购买框）")
                page = nh_page_kind(rect)
                continue
            click_at(*NH_ICON_JISHI if kind == "role" else NH_ICON_SHANGCHENG)
            time.sleep(1.6)
            if kind == "arc":
                # 在角色卡池页：左下角那个「弧盘研募」直接能进弧盘页（老大教的）
                if nh_page_kind(rect) == "role":
                    btn = (0.055, 0.864)
                    x = rect[0] + int((rect[2] - rect[0]) * btn[0])
                    y = rect[1] + int((rect[3] - rect[1]) * btn[1])
                    log("[nh] 在角色页，点左下角「弧盘研募」(%d,%d)" % (x, y))
                    click_at(x, y)
                    time.sleep(1.6)
                try:
                    hit = ocr_find_proc("弧盘商店", region=rect, scale=2)
                except Exception:  # noqa: BLE001
                    hit = None
                if hit:
                    log("[nh] 点弧盘商店 (%d,%d)" % (hit[0], hit[1]))
                    click_at(int(hit[0]), int(hit[1]))
                    time.sleep(1.4)
        page = nh_page_kind(rect)
    return page


def _ocr_has(rect, word, region=None) -> bool:
    """看有没有这个词。给了 
egion（客户区比例）就只认那一块，多档放大去认。

    小字（棋盘上那个「x1/x10」）整屏 OCR 认不到，必须裁出来放大才认得出。
    """
    try:
        if region:
            crop = crop_game(_win_frac(rect, *region))
            if crop is None:
                return False
            for rows in _ocr_passes(crop):
                for r in rows or []:
                    if word.lower() in str(r[0] or "").replace(" ", "").lower():
                        return True
            return False
        return bool(ocr_find_proc(word, region=rect, scale=2))
    except Exception:  # noqa: BLE001
        return False


# ---------------- 《异环》抽卡统一入口 ----------------
_NH_PULLED = False   # 这一轮是不是已经点过「研募」了（防抽两次）
# 老大确认的固定锚点：
#   角色页：左边一直有「世间奇遇」（常驻池）；左上角滚动的是「斯卡布罗市集」
#   弧盘页：「弧盘选购」「弧盘兑换」固定
#   抽弧盘界面：「奇迹盒盒」固定，右下角「研募」点一下就能抽
NH_ARC_PULL_FX = 0.780
NH_ARC_PULL_FY = 0.690


def _nh_yanmu_point(rect, log=print):
    """「研募」按钮的位置：**先 OCR 认字**，认不到再用实测比例兜底。"""
    try:
        hit = ocr_find_proc("研募", region=rect, scale=2)
        if hit:
            log("[nh] OCR 认到「研募」(%d,%d)" % (hit[0], hit[1]))
            return int(hit[0]), int(hit[1])
    except Exception:  # noqa: BLE001
        pass
    return (int(rect[0] + (rect[2] - rect[0]) * NH_ARC_PULL_FX),
            int(rect[1] + (rect[3] - rect[1]) * NH_ARC_PULL_FY))


def nh_on_arc_pull_page(rect) -> bool:
    """是不是「奇迹盒盒 / 抽弧盘」那一屏。"""
    return _ocr_has(rect, "奇迹盒") or _ocr_has(rect, "可随机获得") or _ocr_has(rect, "研募")


def nh_pull_route(rect, times=1, log=print):
    """异环抽卡第一步：按页面决定点哪儿。

    - 抽弧盘的界面（奇迹盒盒）→ 返回「研募」坐标（这一下就算抽了）；
    - 弧盘**列表**页（弧盘选购）→ 返回第一个卡池的坐标（点进去才是研募界面）；
    - 角色页（世间奇遇）→ 返回「进入棋盘」坐标；已经在棋盘 → done（直接掷骰）；
    - 认不出在哪 → 不点，让老大先开界面。
    """
    global _NH_PULLED
    if not rect:
        return False, "没找到游戏窗口"
    _NH_PULLED = False
    if nh_on_arc_pull_page(rect):
        _NH_PULLED = True
        x, y = _nh_yanmu_point(rect, log=log)
        log("[nh] 抽弧盘界面，点「研募」(%d,%d)" % (x, y))
        return True, {"x": x, "y": y, "label": "研募", "hwnd": find_game_window()}
    if nh_page_kind(rect) == "arc":
        x = int(rect[0] + (rect[2] - rect[0]) * NH_ARC_FX[0])
        y = int(rect[1] + (rect[3] - rect[1]) * NH_ARC_FY)
        log("[nh] 弧盘列表页，先点开第一个卡池(%d,%d)" % (x, y))
        return True, {"x": x, "y": y, "label": "卡池", "hwnd": find_game_window()}
    if nh_page_kind(rect) == "role" or _ocr_has(rect, "掷", region=(0.45, 0.78, 1.0, 0.98)):
        return nh_roll_target(rect, log=log)
    return False, "认不出在哪一页（先开到集市或弧盘界面）"


def nh_pull_finish(rect, times=1, log=print):
    """异环抽卡第二步：弧盘页点「研募」；角色页点「掷骰 N 次」。"""
    if not rect:
        return False, "没找到游戏窗口"
    if nh_on_arc_pull_page(rect):
        if _NH_PULLED:
            return True, {"done": True, "msg": "刚才那下就是抽了"}
        x, y = _nh_yanmu_point(rect, log=log)
        log("[nh] 抽弧盘界面，点「研募」(%d,%d)" % (x, y))
        return True, {"x": x, "y": y, "label": "研募", "hwnd": find_game_window()}
    return nh_roll_pull_target(rect, times=times, log=log)


def nh_roll_target(rect, log=print):
    """《异环》抽角色第一步：进棋盘。**已经在棋盘就不点**（老大 2026-11-24 23:2x）。"""
    if not rect:
        return False, "没找到游戏窗口"
    # 棋盘页的「掷骰」两个字 OCR 常认不出，但它上面那两个「x1 / x10」小牌子认得出
    _btm = (0.45, 0.78, 1.0, 0.98)
    if _ocr_has(rect, "掷", region=_btm) or _ocr_has(rect, "骰", region=_btm) \
            or _ocr_has(rect, "x10", region=_btm) or _ocr_has(rect, "x1", region=_btm):
        return True, {"done": True, "msg": "已经在棋盘里了"}
    # 「进入棋盘」这四个字 OCR 常认成「进入樨盘」，所以只认前两个字「进入」
    hit = None
    for word in ("进入", "棋盘", "樨盘"):
        try:
            hit = ocr_find_proc(word, region=rect, scale=2)
        except Exception:  # noqa: BLE001
            hit = None
        if hit:
            break
    if hit:
        log("[nh] 点「进入棋盘」(%d,%d)" % (hit[0], hit[1]))
        return True, {"x": int(hit[0]), "y": int(hit[1]), "label": "进入棋盘",
                      "hwnd": find_game_window()}
    # 没有「进入棋盘」按钮：多半是**已经在棋盘里**了（那边按钮文字 OCR 认不出来）
    return True, {"done": True, "msg": "没有进入棋盘按钮，当成已经在棋盘"}


def nh_roll_pull_target(rect, times=1, log=print):
    """《异环》抽角色第二步：点「掷骰 1 次」或「掷骰 10 次」。

    那两个字 OCR 认不出来（实测只认得上面的「x1/x10」小牌子），所以用**固定比例**：
    客户区（1920x1080）实测 —— 掷骰1次 (0.721, 0.929)、掷骰10次 (0.910, 0.929)。
    先确认确实在棋盘（认得 x1/x10 或 掷骰），认不到就什么都不点。
    """
    if not rect:
        return False, "没找到游戏窗口"
    want10 = False
    try:
        want10 = int(times) >= 10
    except Exception:  # noqa: BLE001
        want10 = False
    # 认不出「掷骰」也不能不动：上一步刚确认过「进棋盘」，这里按固定位置点就行

    fx, fy = (0.910, 0.929) if want10 else (0.721, 0.929)
    x = int(rect[0] + (rect[2] - rect[0]) * fx)
    y = int(rect[1] + (rect[3] - rect[1]) * fy)
    log("[nh] 点「%s」(%d,%d)" % ("掷骰10次" if want10 else "掷骰1次", x, y))
    return True, {"x": x, "y": y, "label": "掷骰10次" if want10 else "掷骰1次",
                  "hwnd": find_game_window()}


def nh_arc_target(rect, log=print):
    """「打开抽武器界面」第一步：算下一个该点的位置（主线程负责跑过去点）。

    优先级：
      1. 已经在弧盘研募 → done；
      2. 在集市（角色）页 → **左下角那个「弧盘研募」**（老大指的路，一下就到）；
      3. 在手机菜单 / 商城 → 点「商城」；
      4. 啥都不认得 → 先 ESC 再试一次。
    """
    if not rect:
        return False, "没找到游戏窗口"
    for attempt in range(2):
        if _ocr_has(rect, "弧盘研募计划") or _ocr_has(rect, "弧盘选购"):
            return True, {"done": True, "msg": "已经在弧盘研募"}
        if _ocr_has(rect, "进入棋盘") or _ocr_has(rect, "集市分福") or _ocr_has(rect, "世间奇遇"):  # 集市（角色池）页
            x = rect[0] + int((rect[2] - rect[0]) * 0.055)
            y = rect[1] + int((rect[3] - rect[1]) * 0.864)
            log("[nh] 集市页左下角「弧盘研募」(%d,%d)" % (x, y))
            return True, {"x": x, "y": y, "label": "弧盘研募"}
        hit = None
        try:
            hit = ocr_find_proc("商城", region=rect, scale=2)
        except Exception:  # noqa: BLE001
            hit = None
        if hit:
            log("[nh] 点「商城」(%d,%d)" % (hit[0], hit[1]))
            return True, {"x": int(hit[0]), "y": int(hit[1]), "label": "商城",
                          "hwnd": find_game_window()}
        if attempt == 0:
            log("[nh] 这一屏认不出，先 ESC 退一层再看")
            press_key("esc")
            time.sleep(1.3)
    return False, "认不出现在在哪一页"


def nh_arc_shop_target(rect, log=print):
    """「打开抽武器界面」第二步：在商城页点「弧盘商店」；已经到弧盘页就直接 done。"""
    if not rect:
        return False, "没找到游戏窗口"
    if _ocr_has(rect, "弧盘研募计划") or _ocr_has(rect, "弧盘选购"):
        return True, {"done": True, "msg": "到弧盘研募了"}
    try:
        hit = ocr_find_proc("弧盘商店", region=rect, scale=2)
    except Exception:  # noqa: BLE001
        hit = None
    if hit:
        log("[nh] 点「弧盘商店」(%d,%d)" % (hit[0], hit[1]))
        return True, {"x": int(hit[0]), "y": int(hit[1]), "label": "弧盘商店",
                      "hwnd": find_game_window()}
    return True, {"done": True, "msg": "没看到弧盘商店（可能已经在弧盘页）"}


# ---------------- 《蓝色星原》观测（第五款游戏，2026-12-12） ----------------
# 窗口标题是英文 **AzurPromilia**（UnityWndClass），界面全中文；抽卡叫「观测」，快捷键 F3。
# 观测页结构（按老大给的 1920x1080 截图量的比例）：
#   * 左边一竖列**卡池卡片**：从上往下 = 第 1/2/3/4 个。限定池会变、也不一定有两个；
#     常驻池永远是最後两个（角色常驻、灵子常驻）；
#   * **右上角**才是「池名 + 类型牌」，而且**点完卡池要等约 1 秒动画**才出来：
#       弦定观测 = 限定角色池 / 羁点观测 = 限定武器池（武器这里叫「灵子」）
#       角色常驻 = 常驻角色池 / 灵子常驻 = 常驻武器池
#     池名（涂山小玉、花之舞…）位置不固定，跟着立绘走；类型牌位置固定 → 优先信类型牌。
#   * 右下角「观测一次 / 观测十次」；左下「观测详情 / 试玩」；左上角一个「观测」标。
LP_HOTKEYS = {"任务": "j", "编队": "l", "旅录": "y", "活动": "f1", "游记": "f2",
              "观测": "f3", "活跃": "f5", "奇波": "p", "角色": "c"}

LP_TAB_X = 0.062                          # 左边那一列卡片的中心 x
LP_TAB_Y = (0.181, 0.285, 0.389, 0.493)   # 第 1~4 个卡片的中心 y
LP_TAB_MAX = 4
LP_TITLE_BOX = (0.76, 0.10, 1.0, 0.30)    # 右上角：池名 + 类型牌（整块，排障用）
LP_NAME_BOX = (0.78, 0.145, 1.0, 0.222)   # 池名那行（艺术字，够呛能认全）
LP_KIND_BOX = (0.78, 0.228, 1.0, 0.272)   # 类型牌那行（正体字，好认）
# ⚠ 这两块留了很大余量：`crop_game()` 是按**窗口**原点裁的，而 PrintWindow 画的是**客户区**，
#   中间差一圈边框（这台机器 8px）；框卡太紧就把字切掉，OCR 一个字都认不出（2026-12-12 真机踩的）
LP_BOTTOM_BOX = (0.65, 0.86, 1.0, 0.998)  # 右下角：观测一次 / 观测十次
LP_LOGO_BOX = (0.004, 0.004, 0.14, 0.11)  # 左上角那个「观测」标
LP_ANIM_WAIT = 1.35                        # 点完卡池等换池动画（老大：要等 1 秒）

# 类型牌 → 老大嘴里的叫法
LP_KINDS = {"弦定观测": "限定角色", "羁点观测": "限定武器",
            "角色常驻": "常驻角色", "灵子常驻": "常驻武器"}
# 老大说的「角色池 / 武器池 / 灵子池 / 常驻池…」→ 认哪几个类型牌
LP_KIND_ALIASES = {
    "限定角色": ("弦定观测",), "限定角色池": ("弦定观测",), "角色": ("弦定观测",),
    "限定武器": ("羁点观测",), "限定武器池": ("羁点观测",),
    "角色常驻": ("角色常驻",), "常驻角色": ("角色常驻",), "常驻角色池": ("角色常驻",),
    "灵子常驻": ("灵子常驻",), "常驻武器": ("灵子常驻",), "常驻武器池": ("灵子常驻",),
    "灵子": ("羁点观测", "灵子常驻"), "武器": ("羁点观测", "灵子常驻"),
    "常驻": ("角色常驻", "灵子常驻"),
    "role": ("弦定观测",), "weapon": ("羁点观测",),
    "std_role": ("角色常驻",), "std_weapon": ("灵子常驻",),
    # ⚠ 记忆里存的是**类型牌原文**（弦定观测/羁点观测/角色常驻/灵子常驻），
    # 这里必须也认，不然「小玉」第二次切就找不到类型了（2026-12-12 真机踩的）
    "弦定观测": ("弦定观测",), "羁点观测": ("羁点观测",),
}
LP_KIND_CN = {  # 类型牌 → 老大嘴里的叫法（记忆里存这个更好懂）
    "弦定观测": "限定角色", "羁点观测": "限定武器",
    "角色常驻": "常驻角色", "灵子常驻": "常驻武器",
}
_LP_CUR = [0]          # 上一次切到第几个（进程内记忆，给「下一个」用）
_LP_MEM_PATH = None    # lp_pools.json

_LP_MEM_HEAD = {
    "_说明": "蓝色星原的卡池记忆（她自己写、也会自己纠）。"
             "slots = 第几格现在是什么池（banner 池名 / kind 类型牌 / feat 主推名）；"
             "names = 老大怎么叫 → 第几格。限定池换了：过期的行删掉就行，"
             "她切过去发现名字对不上也会自己删。",
    "_类型": "弦定观测=限定角色 / 羁点观测=限定武器（灵子）/ 角色常驻 / 灵子常驻",
}


def _lp_mem_path():
    global _LP_MEM_PATH
    if _LP_MEM_PATH is None:
        from pathlib import Path
        _LP_MEM_PATH = Path(__file__).with_name("lp_pools.json")
    return _LP_MEM_PATH


def lp_mem() -> dict:
    """读记忆：{"slots": {格: {...}}, "names": {名字: {...}}}；老格式（一层名字）自动迁移。"""
    try:
        import json
        p = _lp_mem_path()
        data = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}
        if not isinstance(data, dict):
            data = {}
        if "slots" not in data and "names" not in data:
            names = {k: v for k, v in data.items()
                     if isinstance(v, dict) and not str(k).startswith("_")}
            data = {"slots": {}, "names": names}
        if not isinstance(data.get("slots"), dict):
            data["slots"] = {}
        if not isinstance(data.get("names"), dict):
            data["names"] = {}
        return data
    except Exception:  # noqa: BLE001
        return {"slots": {}, "names": {}}


def lp_mem_save(data: dict) -> None:
    try:
        import json
        p = _lp_mem_path()
        out = dict(_LP_MEM_HEAD)
        out["slots"] = data.get("slots") or {}
        out["names"] = data.get("names") or {}
        p.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass


def lp_mem_slot(index) -> dict:
    """第 N 格上次记下来是什么池（没有就空 dict）。"""
    try:
        v = (lp_mem().get("slots") or {}).get(str(int(index)))
    except Exception:  # noqa: BLE001
        v = None
    return dict(v) if isinstance(v, dict) else {}


def _lp_feat_clean(text, maxlen=20) -> str:
    """把候选串收拾一下再存：只留「像名字的」（2~8 个汉字、没数字、不含按钮/说明词），
    别把整句 OCR 垃圾写进 JSON（「对猛攻」「35次观测必定获得」这种一律不留）。"""
    keep = []
    bad = ("猛攻", "观测", "必定", "获得", "概率", "指定", "试玩", "详情", "兑换")
    for part in str(text or "").split("|"):
        p = part.strip()
        if not (2 <= len(p) <= 8) or any(c.isdigit() for c in p):
            continue
        if any(w in p for w in bad):
            continue
        if all("\u4e00" <= ch <= "\u9fff" for ch in p):
            keep.append(p)
    return "|".join(keep)[:maxlen]


def lp_remember_slot(index, banner="", kind="", feat="") -> None:
    """记下「第 N 格现在是什么池」——按类型/名字切就不用一格一格翻了。"""
    try:
        d = lp_mem()
        slots = d.setdefault("slots", {})
        old = slots.get(str(int(index))) if isinstance(slots.get(str(int(index))), dict) else {}
        new_feat = _lp_feat_clean(feat)
        slots[str(int(index))] = {
            "banner": str(banner or old.get("banner") or ""),
            "kind": str(kind or old.get("kind") or ""),
            "feat": new_feat or str(old.get("feat") or ""),
        }
        lp_mem_save(d)
    except Exception:  # noqa: BLE001
        pass


def lp_remember(name, index, kind="", banner="", feat="") -> None:
    """记下「老大这么叫 = 第几格」，顺手把那格的信息也记上。"""
    try:
        d = lp_mem()
        d.setdefault("names", {})[str(name)] = {
            "index": int(index), "kind": str(kind or ""), "banner": str(banner or "")}
        slots = d.setdefault("slots", {})
        slots[str(int(index))] = {
            "banner": str(banner or ""), "kind": str(kind or ""),
            "feat": _lp_feat_clean(feat)}
        lp_mem_save(d)
    except Exception:  # noqa: BLE001
        pass


def lp_forget(name) -> None:
    """这个名字对不上了（限定池换了 / 记错了）→ 删掉，别再拿旧格子乱跳。"""
    try:
        d = lp_mem()
        names = d.get("names") or {}
        name = str(name or "").strip()
        drop = [k for k in names if k == name or (name and (name in k or k in name))]
        for k in drop:
            names.pop(k, None)
        if drop:
            lp_mem_save(d)
    except Exception:  # noqa: BLE001
        pass


def lp_mem_lookup(name) -> dict:
    """按名字查记忆：先精确，再互相包含（「小玉」↔「涂山小玉」），最后拼音容一字。"""
    name = str(name or "").strip()
    if not name:
        return {}
    names = (lp_mem().get("names") or {})
    hit = names.get(name)
    if isinstance(hit, dict):
        return dict(hit)
    for k, v in names.items():
        if isinstance(v, dict) and (name in str(k) or str(k) in name):
            return dict(v)
    for k, v in names.items():
        if isinstance(v, dict) and _name_hit(name, str(k)):
            return dict(v)
    return {}


def lp_slot_by_name(name) -> int:
    """记忆里「这个名字」在第几格（名字表 + 每格的池名/主推名都看一遍）；没有返回 0。"""
    name = str(name or "").strip()
    if not name:
        return 0
    hint = lp_mem_lookup(name)
    if hint.get("index"):
        try:
            return int(hint["index"])
        except Exception:  # noqa: BLE001
            pass
    slots = (lp_mem().get("slots") or {})
    for k, v in slots.items():
        if not isinstance(v, dict):
            continue
        if _lp_name_hit(name, "%s%s" % (v.get("banner") or "", v.get("feat") or "")):
            try:
                return int(k)
            except Exception:  # noqa: BLE001
                continue
    return 0


def lp_slot_by_kind(kind) -> int:
    """记忆里「哪一格是这一类池」→ 格号（没有就 0）。"""
    want = LP_KIND_ALIASES.get(str(kind or ""), ())
    if not want:
        return 0
    slots = (lp_mem().get("slots") or {})
    for k, v in slots.items():
        if not isinstance(v, dict):
            continue
        if lp_kind_of(str(v.get("kind") or "")) in want:
            try:
                return int(k)
            except Exception:  # noqa: BLE001
                continue
    return 0


def _lp_name_hit(want: str, text: str) -> bool:
    """蓝原版的名字比对：比 `_name_hit` 更宽容——池名/主推名是艺术字，OCR 十次九歪。

    * 先走通用 `_name_hit`（原样 / 拼音 / 两字名容一字）；
    * 再看「字对上了几个」：至少 2 个字、且过半。「涂山小玉」vs「涂山小压/涂山珏」都能中，
      而「小玉」vs「35次观测必定获得」不会误中。
    """
    want = str(want or "").strip()
    text = str(text or "")
    if not want or not text:
        return False
    try:
        if _name_hit(want, text):
            return True
    except Exception:  # noqa: BLE001
        pass
    hit = sum(1 for ch in want if ch in text)
    return hit >= 2 and hit * 2 >= len(want)


def lp_kind_of(text: str) -> str:
    """从一段 OCR 文字里认类型牌（弦定观测/羁点观测/角色常驻/灵子常驻）。认不出返回空串。"""
    t = str(text or "").replace(" ", "")
    if "灵子" in t and ("常驻" in t or "常註" in t):
        return "灵子常驻"
    if "角色" in t and ("常驻" in t or "常註" in t):
        return "角色常驻"
    if "弦定" in t or "弦頂" in t or "弦订" in t:
        return "弦定观测"
    if "羁点" in t or "羈點" in t or "羁點" in t or "覊点" in t:
        return "羁点观测"
    if "弦定观测" in t:
        return "弦定观测"
    return ""


def _lp_rows(rect, box, scale=2):
    """认游戏窗口里的一块（客户区比例 → 屏幕坐标），返回图内行。"""
    if _sv_pinned_hwnd():
        _sv_pinned_front()
    crop = crop_game(_win_frac(rect, *box))
    if crop is None:
        return []
    try:
        return ocr_rows_in_image(crop, None, scale)
    except Exception:  # noqa: BLE001
        return []


def lp_on_gacha(rect) -> bool:
    """在不在「观测」页：左上角有「观测」标，或者右下角有「观测一次/十次」。"""
    if not rect:
        return False
    for word in ("观测一次", "观测十次", "观测详情"):
        try:
            if _ocr_has(rect, word, region=LP_BOTTOM_BOX):
                return True
        except Exception:  # noqa: BLE001
            pass
    try:
        if _ocr_has(rect, "观测", region=LP_LOGO_BOX):
            return True
    except Exception:  # noqa: BLE001
        pass
    return False


def lp_wait_page(rect, timeout=6.0, step=0.45) -> bool:
    """等观测页出来（开界面有动画，不是按完就到位）。"""
    t0 = time.time()
    while time.time() - t0 < timeout:
        if lp_on_gacha(rect):
            return True
        time.sleep(step)
    return lp_on_gacha(rect)


def lp_page_info(rect) -> dict:
    """读当前这一页的卡池：{"text","kind"(类型牌),"name"(池名),"rows"}。

    池名和类型牌**都在右上角那一块**，但池名是艺术字、位置跟着立绘走：
    整块认下来再按行分开——带「弦定/羁点/常驻」的那行是类型牌；
    在它**上面**、不带数字/天数/概率的那行是池名（涂山小玉、花之舞…）。
    """
    info = {"text": "", "kind": "", "name": "", "rows": []}
    if not rect:
        return info
    rows = []
    for scale in (2, 3):
        rows = _lp_rows(rect, LP_TITLE_BOX, scale)
        if rows:
            break
    info["rows"] = [(str(t or ""), l, tp, w, h) for (t, l, tp, w, h) in (rows or [])]
    lines = [(str(r[0] or "").replace(" ", ""), float(r[2])) for r in (rows or [])]
    kind_y = None
    for txt, y in lines:
        k = lp_kind_of(txt)
        if k:
            info["kind"] = k
            kind_y = y
            break
    # 池名：类型牌上面那几行里最靠上、且不含数字/天数的那行
    cand = []
    for txt, y in lines:
        if not txt or len(txt) < 2:
            continue
        if any(k in txt for k in LP_KINDS) or lp_kind_of(txt):
            continue
        if any(w in txt for w in ("观测", "天", "小时", "概率", "指定", "必得", "获得", "剩余")):
            continue
        if any(ch.isdigit() for ch in txt):
            continue
        if kind_y is not None and y > kind_y:
            continue
        cand.append((y, txt))
    cand.sort()
    info["name"] = cand[0][1] if cand else ""
    info["text"] = "".join(t for t, _y in lines)
    return info


def lp_title_text(rect) -> str:
    """整块右上角一口气认下来（排障/兜底用）。"""
    if not rect:
        return ""
    rows = _lp_rows(rect, LP_TITLE_BOX, 2)
    return "".join(str(r[0] or "") for r in (rows or [])).replace(" ", "")


# 「这一池主推的角色/武器名」（涂山小玉、花之舞…）位置**不固定**，跟着立绘走：
#   武器池在右中（花之舞 ~0.80,0.60），角色池在左下中（涂山小玉 ~0.24,0.73），
# 所以两片都扫一遍，拼起来再比名字。
LP_FEAT_BANDS = ((0.72, 0.50, 1.0, 0.74), (0.08, 0.60, 0.56, 0.86))
# 找名字用的大条（盖住：角色名 + 猛攻 + 保底那句 + 右下角的武器名）
LP_FEAT_BAND = (0.05, 0.50, 0.97, 0.94)


def _lp_ocr_rows(img, scale=2):
    try:
        return ocr_rows_in_image(img, None, scale)
    except Exception:  # noqa: BLE001
        return []


def _lp_looks_like_name(text: str) -> bool:
    """像不像一个角色/武器名：2~6 个汉字、没有数字/符号。"""
    t = str(text or "").strip()
    if not (2 <= len(t) <= 6):
        return False
    if any(ch.isdigit() for ch in t):
        return False
    return all("\u4e00" <= ch <= "\u9fff" for ch in t)


def lp_feat_text(rect) -> str:
    """读当前池子主推的角色名 / 武器名（认不到就是空串，不影响按类型切）。

    ⚠ 屏幕上**字最大的是池名**（桃笺为契 / 绯影入怀，在右上角），不是角色名。
    角色/武器名在屏幕中下部，白色艺术字 + 发光描边，整块认几乎必歪（「涂山刁珏」）。
    所以**两条来源都跑**，谁认出来都算：
      A. 两块区域整块 `_ocr_passes`（武器池的「花之舞」就是这一路稳）；
      B. 「猛攻/次观测」当锚 → 往上按大条固定比例裁带子 → 灰度→阈值 210→最大滤波加粗
         → 认 2/3 倍（角色池的「涂山小玉」靠这一路）。
    2026-12-13 真机踩过：只跑 B 且「有字就收工」→ 武器池被锚点那路的垃圾挡住，名字永远读不到。
    """
    if not rect:
        return ""
    parts = []

    def _add(t):
        t = str(t or "").replace(" ", "")
        if len(t) >= 2 and t not in parts:
            parts.append(t)

    # ---- A. 两块区域整块认（老办法，武器池靠它） ----
    for box in LP_FEAT_BANDS:
        crop_a = crop_game(_win_frac(rect, *box))
        if crop_a is None:
            continue
        for rows in _ocr_passes(crop_a):
            _add("".join(str(r[0] or "") for r in (rows or [])))

    # ---- B. 锚点带子（角色池靠它） ----
    crop = crop_game(_win_frac(rect, *LP_FEAT_BAND))
    if crop is not None:
        try:
            from PIL import ImageFilter
            from PIL import ImageOps

            rows = _lp_ocr_rows(crop, 2)
            anchors = []
            for text, _l, t, _w, h in (rows or []):
                tx = str(text or "")
                if "猛攻" in tx or "次观测" in tx:
                    anchors.append((float(t), float(h)))
            anchors.sort(key=lambda z: -z[1])      # 字高的更像真的那一行
            print("[lp] 名字锚点=%r（整块行数 %d）" % (anchors[:3], len(rows or [])), flush=True)
            for atp, _ah in anchors[:2]:
                for frac in (0.30, 0.34):
                    y0 = max(0, int(atp - crop.height * frac))
                    y1 = max(0, int(atp - 4))
                    if y1 - y0 < 12:
                        continue
                    strip = crop.crop((0, y0, crop.width, y1))
                    gray = ImageOps.grayscale(strip)
                    for th in (210, 190):
                        mask = gray.point(lambda v, t=th: 255 if v > t else 0)
                        for im in (mask.filter(ImageFilter.MaxFilter(3)), mask):
                            for scale in (2, 3):
                                for r in _lp_ocr_rows(im.convert("RGB"), scale) or []:
                                    _add(str(r[0] or ""))
                    # 这一条带子里已经认出像名字的就不用再挪了
                    if any(_lp_looks_like_name(t) for t in parts):
                        break
                if any(_lp_looks_like_name(t) for t in parts):
                    break
        except Exception as exc:  # noqa: BLE001
            print("[lp] 读主推名出错（不影响切池）：%s" % exc, flush=True)

    if parts:
        # 每档认出来的都留着：外面用 `_lp_name_hit` 挨个比
        print("[lp] 主推名候选：%r" % (parts[:10],), flush=True)
    return "|".join(parts)


def lp_pool_point(rect, index=1):
    """第 N 个卡池卡片（从上往下）该点哪儿。"""
    try:
        n = int(index)
    except Exception:  # noqa: BLE001
        n = 1
    n = max(1, min(n, len(LP_TAB_Y)))
    x = int(rect[0] + (rect[2] - rect[0]) * LP_TAB_X)
    y = int(rect[1] + (rect[3] - rect[1]) * LP_TAB_Y[n - 1])
    return x, y


def lp_read_settled(rect, tries=4, wait=0.55) -> dict:
    """读右上角；第一次读不出类型牌就再等一会儿再读（1 秒动画的尾巴/字太小）。"""
    info = lp_page_info(rect)
    for _ in range(max(0, tries)):
        if info.get("kind"):
            break
        time.sleep(wait)
        info = lp_page_info(rect)
    return info


# 玩家菜单（Esc）里那排「站在那儿才看得见」的字：认到任意一个就算菜单开着
LP_MENU_MARKS = ("帮助", "心得", "家园中枢", "背包", "星临图志", "星源之庭", "成就")
# 那排字的区域（客户区比例）。2026-12-12 真机量的：菜单里 y≈0.887，大世界的
# Enter/Tab/Shift 那排更低（≈0.93~0.97），所以框到 0.925 为止，两边不会串。
LP_MENU_BOX = (0.02, 0.825, 0.99, 0.925)


def lp_menu_marks(rect) -> str:
    """认 Esc 菜单底下那排的字（拼成一行）。"""
    if not rect:
        return ""
    for scale in (2, 3):
        rows = _lp_rows(rect, LP_MENU_BOX, scale)
        txt = "".join(str(r[0] or "") for r in (rows or [])).replace(" ", "")
        if txt:
            return txt
    return ""


def lp_menu_open(rect, log=print) -> bool:
    """确保玩家菜单（Esc）是开着的（已经开着就不再按，免得按一下又关掉）。

    2026-12-12 实测：在观测页上按 Esc 是**退回大世界**，不是开菜单——所以要多按几次：
    观测页 →（Esc）大世界 →（Esc）菜单。
    """
    if not rect:
        return False
    for _ in range(3):
        txt = lp_menu_marks(rect)
        if any(w in txt for w in LP_MENU_MARKS):
            return True
        # ⚠ 这游戏只认**扫描码**：`press_key("esc")` 那种纯 VK 的它当没看见（真机踩过）
        hotkey(["esc"], scan=True)
        time.sleep(1.0)
    txt = lp_menu_marks(rect)
    return any(w in txt for w in LP_MENU_MARKS)


def lp_menu_target(rect, item, log=print):
    """点开玩家菜单里的某一项 → (ok, {"done"} 或 {"x","y","label"})。

    顶部那排图标有快捷键（任务 J / 编队 L / 旅录 Y / 活动 F1 / 游记 F2 / 观测 F3 /
    活跃 F5 / 奇波 P / 角色 C），能按就直接按——比认字点图标准得多；
    底下那排（帮助/心得/家园中枢/家园/背包/星临图志/星源之庭/成就）没有快捷键，走 OCR。
    """
    if not rect:
        return False, "没找到游戏窗口"
    item = str(item or "").strip()
    key = LP_HOTKEYS.get(item)
    if key:
        if item == "观测" and lp_on_gacha(rect):
            return True, {"done": True, "msg": "已经在观测界面"}
        hwnd = find_game_window()
        if hwnd:
            try:
                focus_hwnd(hwnd)
                time.sleep(0.2)
            except Exception:  # noqa: BLE001
                pass
        hotkey([key], scan=True)
        log("[lp] 按 %s 直接开「%s」" % (key.upper(), item))
        return True, {"done": True, "msg": "按 %s 开了%s" % (key.upper(), item)}
    if not lp_menu_open(rect, log=log):
        return False, "玩家菜单没开出来（Esc 按了没反应）"
    # 先在那排字里找（快、准），找不到再整窗认
    region = _win_frac(rect, *LP_MENU_BOX)
    for scale in (2, 3):
        rows = _lp_rows(rect, LP_MENU_BOX, scale)
        for text, l, t, w, h in (rows or []):
            if item and item in str(text or "").replace(" ", ""):
                x = int(region[0] + float(l) + float(w) / 2)
                y = int(region[1] + float(t) + float(h) / 2)
                log("[lp] 菜单里点「%s」(%d,%d)" % (item, x, y))
                return True, {"x": x, "y": y, "label": item}
    hit = None
    for scale in (2, 3):
        try:
            hit = ocr_find_proc(item, region=rect, scale=scale)
        except Exception:  # noqa: BLE001
            hit = None
        if hit:
            break
    if not hit:
        return False, "菜单里没找到「%s」" % item
    return True, {"x": int(hit[0]), "y": int(hit[1]), "label": item}


# 抽卡演出右上角那个「>>」：深色圆底，没有字（2026-12-13 真机截图量的框）
LP_SKIP_BOX = (0.92, 0.00, 1.00, 0.11)
# 结果页底部中间那个「确认」
LP_RESULT_BOX = (0.18, 0.78, 0.62, 0.96)


def lp_skip_target(rect, log=print):
    """抽卡演出里的「跳过」：右上角深色圆底「>>」（没有文字，只能按颜色找）。

    找不到就按比例兜底——但**先确认画面上像演出页**（背景很暗/全是星星），
    不然在卡池页盲点右上角会点到别的按钮。
    """
    if not rect:
        return False, "没找到游戏窗口"
    region = _win_frac(rect, *LP_SKIP_BOX)
    crop = crop_game(region)
    if crop is None:
        return False, "截不到图"
    try:
        px = crop.load()
        xs, ys = [], []
        for y in range(crop.height):
            for x in range(crop.width):
                r, g, b = px[x, y]
                if r < 105 and g < 105 and b < 110:
                    xs.append(x)
                    ys.append(y)
    except Exception:  # noqa: BLE001
        xs, ys = [], []
    # 背景整块都暗（演出开场的星空）时，扫到的「暗像素」是背景不是按钮——别拿它算中心
    if crop.width * crop.height and len(xs) > crop.width * crop.height * 0.5:
        xs, ys = [], []
    if len(xs) >= 60:
        cx = sum(xs) / float(len(xs))
        cy = sum(ys) / float(len(ys))
        x = int(region[0] + cx)
        y = int(region[1] + cy)
        log("[lp] 跳过按钮（右上角深色圆）(%d,%d)" % (x, y))
        return True, {"x": x, "y": y, "label": "跳过", "hwnd": find_game_window()}
    # 兜底：只在「画面整体很暗」时按比例点（演出页是星空，卡池页是亮底）
    try:
        if screen_mean_brightness(rect) < 80:
            x = int(rect[0] + (rect[2] - rect[0]) * 0.965)
            y = int(rect[1] + (rect[3] - rect[1]) * 0.055)
            log("[lp] 没扫到跳过圆钮（画面偏暗），按比例点 (%d,%d)" % (x, y))
            return True, {"x": x, "y": y, "label": "跳过", "hwnd": find_game_window()}
    except Exception:  # noqa: BLE001
        pass
    return False, "现在没看到跳过按钮（不在抽卡演出里）"


def lp_on_result_page(rect) -> bool:
    """在不在「观测结果」那一页：左上角写着 FATE RESONANCE / 观测结果。"""
    if not rect:
        return False
    for w in ("观测结果", "FATE", "RESONANCE"):
        try:
            if _ocr_has(rect, w, region=(0.0, 0.03, 0.40, 0.12)):
                return True
        except Exception:  # noqa: BLE001
            pass
    return False


def lp_result_close(rect, log=print):
    """结果页的「确认」（有字，认字点）→ 坐标；不在结果页/认不到就 False。"""
    if not rect:
        return False, "没找到游戏窗口"
    if not lp_on_result_page(rect):
        return False, "不在观测结果页"
    region = _win_frac(rect, *LP_RESULT_BOX)
    for scale in (2, 3):
        try:
            hit = ocr_find_proc("确认", region=region, scale=scale)
        except Exception:  # noqa: BLE001
            hit = None
        if hit:
            log("[lp] 结果页「确认」(%d,%d)" % (hit[0], hit[1]))
            return True, {"x": int(hit[0]), "y": int(hit[1]), "label": "确认",
                          "hwnd": find_game_window()}
    return False, "结果页上没找到「确认」"


def _lp_btn_blob(rect, box, pick="gold", log=print):
    """在 box 那块里按颜色找按钮，返回屏幕坐标 (x,y) 或 None。

    `pick`：`gold` 找金色（观测十次）/ `white` 找近白（观测一次）。
    """
    region = _win_frac(rect, *box)
    crop = crop_game(region)
    if crop is None:
        return None
    try:
        px = crop.load()
        w, h = crop.size
        xs, ys = [], []
        for y in range(int(h * 0.15), h):
            for x in range(w):
                r, g, b = px[x, y]
                if pick == "gold":
                    if r > 175 and g > 130 and b < 125 and (r - b) > 70 and x > w * 0.40:
                        xs.append(x)
                        ys.append(y)
                else:
                    if r >= 240 and g >= 240 and b >= 240 and x < w * 0.52:
                        xs.append(x)
                        ys.append(y)
        if len(xs) < 150:
            return None
        # 用「出现最多的那一列/那一行」当中位数，避免被旁边的零碎高光拉偏
        xs.sort()
        ys.sort()
        cx = xs[len(xs) // 2]
        cy = ys[len(ys) // 2]
        x = int(region[0] + cx)
        y = int(region[1] + cy)
        log("[lp] 按颜色找到%s按钮 (%d,%d)（%d 个像素）" % ("金色" if pick == "gold" else "白色", x, y, len(xs)))
        return x, y
    except Exception as exc:  # noqa: BLE001
        log("[lp] 按颜色找按钮出错：%s" % exc)
        return None


# ---------------- 《星布谷地》星海唤舟（第六款游戏，2026-12-13） ----------------
# 玩法：F3 开「星海唤舟」；左边一竖列卡池，分两组——
#   上新奇物：① 寻梦星河 ② 寻梦星辰 ③ 花野栖居（家具）
#   当季好礼：④ 云摇晴空 ⑤ 乌有雨 ⑥ 家具池（要往下滚才看得到）
# 卡池名写在**卡片底部**，右边主标题也写一遍（带「剩余 N 天」）。
SV_HOTKEYS = {"沐雪季": "f1", "冰雪季": "f1", "活动中心": "f2", "星海唤舟": "f3",
              "星湾": "x", "络米足迹": "l", "星球建设": "k", "背包": "e"}
SV_TITLE_BOX = (0.17, 0.085, 0.40, 0.19)    # 主标题（池名 + 剩余天数）
SV_LIST_BOX = (0.015, 0.09, 0.235, 1.0)     # 左边那一列（组标题 + 卡池卡片）
SV_CARD_X = 0.10                            # 卡片中心 x（比例）
SV_GROUPS = ("上新奇物", "当季好礼")
SV_PULL_BOX = (0.60, 0.84, 1.0, 0.95)       # 右下 唤舟1次 / 唤舟10次
SV_CUR = [0]                            # 上次切到第几个（给「下一个」兜底）


def sv_on_gacha(rect) -> bool:
    """在不在「星海唤舟」页：左上角标题 / 右下「唤舟 N 次」。"""
    if not rect:
        return False
    # 家具池底下写的是「奇造1次 / 奇造10次」，不是唤舟（2026-12-13 真机：切到家具池后
    # on_gacha 判 False，下一步就说「不在唤舟页」）
    for w, box in (("星海唤舟", (0.015, 0.02, 0.24, 0.09)),
                   ("唤舟10次", SV_PULL_BOX), ("唤舟1次", SV_PULL_BOX),
                   ("奇造10次", SV_PULL_BOX), ("奇造1次", SV_PULL_BOX)):
        try:
            if _ocr_has(rect, w, region=box):
                return True
        except Exception:  # noqa: BLE001
            pass
    return False


def _lp_rows_img(img, scale=2):
    try:
        return ocr_rows_in_image(img, None, scale)
    except Exception:  # noqa: BLE001
        return []


def sv_title(rect, known=()) -> str:
    """读右边主标题那个池名（比如「寻梦星河」）。

    白色大字压在深蓝星空上，直接认会糊（实测「一寻穸虽河」「的夭小时」）；走
    「灰度 → 阈值 170/190/210 → 最大滤波加粗」多认几档，再只留汉字。

    `known`：左边卡片上读到的池名列表。**标题糊了就用它兜**——候选里谁跟卡片名
    对得上就用谁（同一个池，名字必须一样）；一个都对不上才返回字最高的那个。
    """
    if not rect:
        return ""
    try:
        from PIL import ImageFilter
        from PIL import ImageOps

        crop = crop_game(_win_frac(rect, *SV_TITLE_BOX))
        if crop is None:
            return ""
        cands = []
        gray = ImageOps.grayscale(crop)
        for th in (190, 210, 170):
            mask = gray.point(lambda v, t=th: 255 if v > t else 0)
            for im in (mask.filter(ImageFilter.MaxFilter(3)), mask):
                for scale in (2, 3):
                    for r in _lp_rows_img(im.convert("RGB"), scale):
                        t = "".join(ch for ch in str(r[0] or "")
                                    if "\u4e00" <= ch <= "\u9fff")
                        # 池名里不会出现 天/小时/剩余——这是「剩余 31 天 4 小时」那行的碎片
                        if 3 <= len(t) <= 6 and not any(w in t for w in ("剩余", "天", "小时")):
                            cands.append((float(r[4]), t))
        if not cands:
            return ""
        # ① 先看有没有跟卡片名单完全一致的
        kn = [str(k).strip() for k in (known or ()) if str(k).strip()]
        for _h, t in cands:
            if t in kn:
                return t
        # ② 再看互相包含的
        for _h, t in cands:
            for k in kn:
                if len(t) >= 3 and (t in k or k in t):
                    return k
        # ③ 都没有：按字高取最大的
        cands.sort(key=lambda z: -z[0])
        return cands[0][1]
    except Exception:  # noqa: BLE001
        return ""


def sv_cards(rect, scale=2):
    """扫左边那一列，返回当前**看得见**的卡池：[(名字, 屏幕x, 屏幕y)]，从上到下。

    名字都写在卡片底部，所以不用点开就知道每个池叫什么（比蓝原省事）。
    """
    if not rect:
        return []
    region = _win_frac(rect, *SV_LIST_BOX)
    rows = _lp_rows(rect, SV_LIST_BOX, scale) or []
    out = []
    for text, l, t, w, h in rows:
        txt = str(text or "").replace(" ", "").strip()
        if not (2 <= len(txt) <= 6):
            continue
        if any(ch.isdigit() for ch in txt):
            continue
        if any(g in txt or txt in g for g in SV_GROUPS):
            continue
        if "星海" in txt or "唤舟" in txt:
            continue
        # 点卡片上半部分（缩略图），别点名字条：名字条有时点不动
        out.append((txt, int(region[0] + float(l) + float(w) / 2),
                    int(region[1] + float(t) + float(h) / 2)))
    out.sort(key=lambda z: z[2])
    return out


_SV_MEM_PATH = None


def _sv_mem_path():
    global _SV_MEM_PATH
    if _SV_MEM_PATH is None:
        from pathlib import Path as _P
        _SV_MEM_PATH = _P(__file__).with_name("sv_pools.json")
    return _SV_MEM_PATH


def sv_mem() -> dict:
    """读记忆：{"名字": 第几个}。"""
    try:
        import json
        p = _sv_mem_path()
        d = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}
        return {k: v for k, v in d.items() if not str(k).startswith("_")} if isinstance(d, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def sv_remember(name, index) -> None:
    try:
        import json
        m = sv_mem()
        m[str(name)] = int(index)
        out = {"_说明": "星布谷地：卡池名 → 第几个（从上往下数）。换季对不上会自动删/改，"
                       "也可以直接删这个文件。",
               "_类型": "上新奇物：① ② 服装 ③ 家具；当季好礼：④ ⑤ 服装 ⑥ 家具"}
        out.update(m)
        _sv_mem_path().write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass


def sv_forget(name) -> None:
    try:
        import json
        m = sv_mem()
        name = str(name or "").strip()
        drops = [k for k in m if k == name or (name and (name in k or k in name))]
        if not drops:
            return
        for k in drops:
            m.pop(k, None)
        out = {"_说明": "星布谷地：卡池名 → 第几个（从上往下数）"}
        out.update(m)
        _sv_mem_path().write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass


def sv_mem_index(name) -> int:
    """记忆里这个名字是第几个（没有就 0）。"""
    name = str(name or "").strip()
    if not name:
        return 0
    m = sv_mem()
    if name in m:
        try:
            return int(m[name])
        except Exception:  # noqa: BLE001
            return 0
    for k, v in m.items():
        if name in str(k) or str(k) in name:
            try:
                return int(v)
            except Exception:  # noqa: BLE001
                return 0
    return 0


def sv_scroll_to_top(rect, log=print) -> None:
    """回到列表顶部：**滚一下就行**（老大 2026-12-13：不用一直滑）。"""
    box = _win_frac(rect, *SV_LIST_BOX)
    mouse_wheel(3, box[0] + 200, box[1] + 400)
    time.sleep(0.55)


def sv_scroll_to_bottom(rect, log=print) -> None:
    """滚到列表底部：同样**一下**（列表就 6 个，一格能翻过去）。"""
    box = _win_frac(rect, *SV_LIST_BOX)
    mouse_wheel(-2, box[0] + 200, box[1] + 400)
    time.sleep(0.55)


def _sv_click_payload(rect, name, cy):
    x = int(rect[0] + (rect[2] - rect[0]) * SV_CARD_X)
    y = int(cy - (rect[3] - rect[1]) * 0.055)      # 名字上方 = 缩略图
    return {"x": x, "y": y, "label": name, "hwnd": find_game_window(), "name": name}


def sv_card_point(rect, index, log=print):
    """第 N 个卡池（自上而下）：1~5 在顶端屏，第 6 个要滚到底。"""
    try:
        n = int(index)
    except Exception:  # noqa: BLE001
        n = 1
    if not rect:
        return False, "没找到游戏窗口"
    if n >= 6:
        sv_scroll_to_bottom(rect)
        cards = sv_cards(rect)
        if not cards:
            return False, "滚到底也没认出卡池"
        name, _cx, cy = cards[-1]
        SV_CUR[0] = n
        log("[sv] 第%d个（底屏最后一张）=%s" % (n, name))
        return True, _sv_click_payload(rect, name, cy)
    sv_scroll_to_top(rect)
    cards = sv_cards(rect)
    if not cards:
        return False, "顶端屏一个卡池都没认出"
    if n <= len(cards):
        name, _cx, cy = cards[n - 1]
        SV_CUR[0] = n
        log("[sv] 第%d个（顶屏）=%s" % (n, name))
        return True, _sv_click_payload(rect, name, cy)
    return False, "顶屏只认出 %d 个卡池" % len(cards)


def sv_same_pool(a, b) -> bool:
    """两个池名是不是同一个池：**只认精确或互相包含**。

    ⚠ 这游戏的池名只差一个字（寻梦星河 / 寻梦星辰），用「容一字」会把隔壁当成自己
    （2026-12-13 真机：说切寻梦星辰，她看一眼 寻梦星河 就说「本来就在」）。
    """
    a = str(a or "").replace(" ", "").strip()
    b = str(b or "").replace(" ", "").strip()
    if not a or not b:
        return False
    if a == b:
        return True
    return len(a) >= 2 and len(b) >= 2 and (a in b or b in a)


def sv_match_card(cards, name):
    """在「看得见的卡池」里挑出要的那个：精确 → 包含 → 拼音容一字（仅当唯一）。

    ⚠ 这游戏的池名经常只差一个字（寻梦星河 / 寻梦星辰），
    所以**绝不能在第一步就用容错匹配**，不然会点到隔壁。
    """
    name = str(name or "").strip()
    if not name or not cards:
        return None
    # ① 精确
    for txt, cx, cy in cards:
        if str(txt) == name:
            return (txt, cx, cy)
    # ② 互相包含（「寻梦」→「寻梦星河」；「寻梦星河卡池」→「寻梦星河」）
    hits = [(t, cx, cy) for t, cx, cy in cards
            if (name in str(t) or str(t) in name) and len(str(t)) >= 2]
    if len(hits) == 1:
        return hits[0]
    # ③ 拼音/容一字——只在唯一命中时认
    hits2 = [(t, cx, cy) for t, cx, cy in cards if _lp_name_hit(name, t)]
    if len(hits2) == 1:
        return hits2[0]
    return None


def sv_card_point_by_name(rect, name, log=print):
    """按名字找卡池：先看顶屏，找不到滚到底屏再看。"""
    name = str(name or "").strip()
    if not name:
        return False, "没说池名"
    # 记忆里记过「这名字是第几个」→ 先按序号跳一版（快），不行再扫
    mem_i = sv_mem_index(name)
    if mem_i:
        ok, data = sv_card_point(rect, mem_i, log=log)
        if ok and isinstance(data, dict) and sv_same_pool(name, str(data.get("name") or "")):
            log("[sv] 记忆里「%s」在第%d个" % (name, mem_i))
            return True, data
    for tag in ("顶屏", "底屏"):
        if tag == "顶屏":
            sv_scroll_to_top(rect)
        else:
            sv_scroll_to_bottom(rect)
        cards = sv_cards(rect)
        hit = sv_match_card(cards, name)
        if hit:
            txt, _cx, cy = hit
            log("[sv] %s认到「%s」" % (tag, txt))
            return True, _sv_click_payload(rect, txt, cy)
        log("[sv] %s没「%s」（看到 %r）" % (tag, name, [c[0] for c in cards]))
    return False, "列表里没找到「%s」" % name


def sv_next_point(rect, cur_name="", log=print):
    """「下一个」：当前这一屏里排在后面那个；已经是这一屏最后一个就滚到底屏第一个。"""
    cards = sv_cards(rect)
    if not cards:
        return False, "左边一列卡池一个都没认出来"
    idx = -1
    if cur_name:
        hit = sv_match_card(cards, cur_name)
        if hit:
            idx = [c[0] for c in cards].index(hit[0])
    if idx < 0:
        last = int(SV_CUR[0])
        idx = (last - 1) if 1 <= last <= len(cards) else 0
        log("[sv] 标题没对上，按上次第 %d 个往后找" % (idx + 1))
    if idx + 1 < len(cards):
        name, _cx, cy = cards[idx + 1]
        SV_CUR[0] = idx + 2
        log("[sv] 下一个 = %s（这一屏）" % name)
        return True, _sv_click_payload(rect, name, cy)
    # 这一屏最后一个 → 回到顶屏第一个（「下一个」到底了就从头轮）
    sv_scroll_to_top(rect)
    cards2 = sv_cards(rect)
    if not cards2:
        return False, "滚回顶也没认出卡池"
    name, _cx, cy = cards2[0]
    SV_CUR[0] = 1
    log("[sv] 下一个 = %s（轮回到第一个）" % name)
    return True, _sv_click_payload(rect, name, cy)


SV_DIALOG_BOX = (0.28, 0.26, 0.75, 0.62)   # 屏幕中间那块（确认弹窗就在这）


def sv_dialog_ok(rect, log=print):
    """抽卡确认弹窗（「缺少 N 个…是否消耗…购买」）里的**右边那颗**（确定/确认）。

    按颜色找（这游戏 OCR 文字框偏得厉害，真机点空过）：弹窗米色、按钮深色药丸；
    只在**下半屏**找（上面那条深色是标题栏，算进去会把中心拉高）。
    """
    if not rect:
        return False, "没找到游戏窗口"
    region = _win_frac(rect, *SV_DIALOG_BOX)
    crop = crop_game(region)
    if crop is None:
        return False, "截不到图"
    try:
        px = crop.load()
        w, h = crop.size
        pts = []
        for y in range(int(h * 0.45), h):
            for x in range(w):
                r, g, b = px[x, y]
                if r < 85 and g < 80 and b < 75:
                    pts.append((x, y))
        if len(pts) < 300:
            return False, "没看到弹窗按钮"
        xs = sorted(set(p[0] for p in pts))
        groups = []
        cur = [xs[0]]
        for x in xs[1:]:
            if x - cur[-1] <= 15:
                cur.append(x)
            else:
                groups.append(cur)
                cur = [x]
        groups.append(cur)
        # 只留够宽的（整颗药丸），取最右边那坨
        wide = [g for g in groups if len(g) > w * 0.10]
        if not wide:
            return False, "弹窗按钮没聚成块"
        right = wide[-1]
        sel = [(x, y) for x, y in pts if right[0] <= x <= right[-1]]
        cx = int(sum(p[0] for p in sel) / float(len(sel)))
        ys = sorted(p[1] for p in sel)
        cy = int(ys[len(ys) // 2])
        x = int(region[0] + cx)
        y = int(region[1] + cy)
        log("[sv] 弹窗「确定」按颜色找到 (%d,%d)（%d 个像素）" % (x, y, len(sel)))
        return True, {"x": x, "y": y, "label": "确定", "hwnd": find_game_window()}
    except Exception as exc:  # noqa: BLE001
        return False, "找弹窗按钮出错：%s" % exc


SV_RESULT_BOX = (0.70, 0.76, 1.00, 0.94)   # 结果页右下：唤舟10次 / 确认


def sv_result_ok(rect, log=print):
    """结果页右下角那个「确认」（金色药丸，右数第一个）。

    按颜色找、走 crop→屏幕 的坐标（跟卡池卡片同一条路），别手算。
    """
    if not rect:
        return False, "没找到游戏窗口"
    # 只在**结果页**才点（池页右下也有金色药丸「唤舟10次」，点错就白抽一发）
    try:
        if not (_ocr_has(rect, "确认", region=SV_RESULT_BOX)
                or _ocr_has(rect, "重复转换", region=(0.03, 0.30, 1.0, 0.92))):
            return False, "不在抽卡结果页"
    except Exception:  # noqa: BLE001
        pass
    region = _win_frac(rect, *SV_RESULT_BOX)
    crop = crop_game(region)
    if crop is None:
        return False, "截不到图"
    try:
        px = crop.load()
        w, h = crop.size
        xs, ys = [], []
        for y in range(h):
            for x in range(w):
                r, g, b = px[x, y]
                if r > 215 and 160 < g < 220 and b < 130:      # 金色药丸
                    xs.append(x)
                    ys.append(y)
        if len(xs) < 300:
            return False, "没看到「确认」按钮"
        # 右边那一坨
        cut = (min(xs) + max(xs)) / 2.0
        rx = [x for x in xs if x >= cut]
        ry = [ys[i] for i, x in enumerate(xs) if x >= cut]
        cx = int(sum(rx) / float(len(rx)))
        cy = int(sum(ry) / float(len(ry)))
        x = int(region[0] + cx)
        y = int(region[1] + cy)
        log("[sv] 结果页「确认」(%d,%d)（%d 像素）" % (x, y, len(rx)))
        return True, {"x": x, "y": y, "label": "确认", "hwnd": find_game_window()}
    except Exception as exc:  # noqa: BLE001
        return False, "找「确认」出错：%s" % exc


SV_CHAT_BOX = (0.20, 0.90, 0.90, 1.00)   # 底部聊天输入条


def set_clipboard_text(text: str) -> bool:
    """把文字放进剪贴板（CF_UNICODETEXT）。中文只能靠粘贴。"""
    try:
        import ctypes
        from ctypes import wintypes

        u = ctypes.windll.user32
        k = ctypes.windll.kernel32
        u.OpenClipboard.argtypes = [wintypes.HWND]
        u.OpenClipboard.restype = wintypes.BOOL
        u.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
        u.SetClipboardData.restype = wintypes.HANDLE
        u.EmptyClipboard.restype = wintypes.BOOL
        u.CloseClipboard.restype = wintypes.BOOL
        # 64 位下这几个 API 的返回值/参数必须声明成 64 位，不然 GlobalAlloc 的句柄被截成负数、
        # GlobalLock 拿到 NULL、memmove 直接崩（2026-12-13 真机踩过）
        k.GlobalAlloc.restype = ctypes.c_void_p
        k.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
        k.GlobalLock.restype = ctypes.c_void_p
        k.GlobalLock.argtypes = [ctypes.c_void_p]
        k.GlobalUnlock.argtypes = [ctypes.c_void_p]
        u.SetClipboardData.argtypes = [wintypes.UINT, ctypes.c_void_p]
        if not u.OpenClipboard(None):
            return False
        try:
            u.EmptyClipboard()
            data = str(text or "")
            buf = ctypes.create_unicode_buffer(data, len(data) + 1)
            size = ctypes.sizeof(buf)
            h = k.GlobalAlloc(0x0042, size)          # GMEM_MOVEABLE | GMEM_ZEROINIT
            if not h:
                return False
            ptr = k.GlobalLock(h)
            ctypes.memmove(ptr, ctypes.byref(buf), size)
            k.GlobalUnlock(h)
            if not u.SetClipboardData(13, h):        # CF_UNICODETEXT
                return False
            return True
        finally:
            u.CloseClipboard()
    except Exception:  # noqa: BLE001
        return False


def get_clipboard_text() -> str:
    """读剪贴板里的文字（CF_UNICODETEXT）；读不到返回空串。"""
    try:
        import ctypes
        from ctypes import wintypes

        u = ctypes.windll.user32
        k = ctypes.windll.kernel32
        u.OpenClipboard.argtypes = [wintypes.HWND]
        u.OpenClipboard.restype = wintypes.BOOL
        u.GetClipboardData.argtypes = [wintypes.UINT]
        u.GetClipboardData.restype = ctypes.c_void_p
        u.CloseClipboard.restype = wintypes.BOOL
        k.GlobalLock.restype = ctypes.c_void_p
        k.GlobalLock.argtypes = [ctypes.c_void_p]
        k.GlobalUnlock.argtypes = [ctypes.c_void_p]
        if not u.OpenClipboard(None):
            return ""
        try:
            h = u.GetClipboardData(13)      # CF_UNICODETEXT
            if not h:
                return ""
            p = k.GlobalLock(ctypes.c_void_p(h))
            if not p:
                return ""
            try:
                return str(ctypes.wstring_at(p) or "")
            finally:
                k.GlobalUnlock(h)
        finally:
            u.CloseClipboard()
    except Exception:  # noqa: BLE001
        return ""


KEYEVENTF_UNICODE = 0x0004


class _INPUT_KEY(ctypes.Structure):
    class _U(ctypes.Union):
        _fields_ = [("ki", ctypes.c_void_p * 6), ("pad", ctypes.c_byte * 32)]


def type_unicode(text: str, per_char: float = 0.03) -> bool:
    """逐字发 Unicode（不经过剪贴板），中文/emoji 都能进输入框。"""
    try:
        import ctypes
        from ctypes import wintypes

        u = ctypes.windll.user32

        class KEYBDINPUT(ctypes.Structure):
            _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD),
                        ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD),
                        ("dwExtraInfo", ctypes.c_void_p)]

        class _INPUT(ctypes.Structure):
            class _U(ctypes.Union):
                _fields_ = [("ki", KEYBDINPUT), ("pad", ctypes.c_byte * 32)]

            _anonymous_ = ("u",)
            _fields_ = [("type", ctypes.c_ulong), ("u", _U)]

        u.SendInput.argtypes = [ctypes.c_ulong, ctypes.c_void_p, ctypes.c_int]
        for ch in str(text or ""):
            for flags in (KEYEVENTF_UNICODE, KEYEVENTF_UNICODE | 0x0002):   # 按下 / 抬起
                inp = _INPUT(type=1)
                inp.ki = KEYBDINPUT(0, ord(ch), flags, 0, None)
                u.SendInput(1, ctypes.byref(inp), ctypes.sizeof(_INPUT))
                time.sleep(0.008)
            time.sleep(per_char)
        return True
    except Exception:  # noqa: BLE001
        return False


SV_CHATBAR_BOX = (0.26, 0.74, 0.76, 0.90)   # 底部那条聊天输入条

# 聊天记录面板**自己的**输入条（面板开着的时候，底下那条世界聊天条是被盖住的）。
# 面板左边那一溜：x 2%~30%，输入条在面板底部 y 86%~100%。
SV_PANEL_INPUT_BOX = (0.02, 0.80, 0.30, 1.00)
SV_PANEL_INPUT_PT = (0.15, 0.92)


SV_HIST_BOX = (0.015, 0.030, 0.300, 0.900)   # 聊天记录面板（左边那块）

_SV_POINTS = None


def _sv_points_path():
    from pathlib import Path as _P
    return _P(__file__).with_name("sv_points.json")


def sv_points() -> dict:
    """坐标本：{"名字": [x, y]}（屏幕物理像素，实测的）。"""
    global _SV_POINTS
    try:
        import json
        if _SV_POINTS is None:
            p = _sv_points_path()
            _SV_POINTS = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}
        return dict(_SV_POINTS or {})
    except Exception:  # noqa: BLE001
        return {}


def sv_save_point(name, x, y) -> None:
    """记一个实测点（以后 name 就用它）。"""
    global _SV_POINTS
    try:
        import json
        d = sv_points()
        d[str(name)] = [int(x), int(y)]
        _sv_points_path().write_text(json.dumps(d, ensure_ascii=False, indent=2),
                                     encoding="utf-8")
        _SV_POINTS = d
    except Exception:  # noqa: BLE001
        pass


def sv_point(name):
    """取实测点，没有就 None。"""
    v = sv_points().get(str(name))
    try:
        return int(v[0]), int(v[1])
    except Exception:  # noqa: BLE001
        return None


def sv_chatbar_rect(rect, log=print):
    """找聊天条：返回 (crop_region, bbox_in_crop) 或 (None, None)。"""
    region = _win_frac(rect, *SV_CHATBAR_BOX)
    crop = crop_game(region)
    if crop is None:
        return None, None
    try:
        px = crop.load()
        w, h = crop.size
        xs, ys = [], []
        for y in range(h):
            for x in range(w):
                r, g, b = px[x, y]
                if r < 95 and g < 90 and b < 80:      # 条子的深色底
                    xs.append(x)
                    ys.append(y)
        if len(xs) < 400:
            return region, None
        return region, (min(xs), min(ys), max(xs), max(ys))
    except Exception:  # noqa: BLE001
        return region, None


def sv_hist_btn_point(rect, log=print):
    """聊天条最左边那个「聊天记录」键的屏幕坐标。

    优先用实测点（`sv_points.json` 的 chat_hist_btn）；但窗口挪过/换过大小就失效了，
    所以还要求它落在客户区里、并且纵向在聊天条那一带（85%~100%）。都不满足就按
    客户区比例算：实测聊天条最左那个键在 (0.273, 0.930)。（2026-12-13 真机量的）
    """
    pt = sv_point("chat_hist_btn")
    if pt:
        if not rect:
            log("[sv] 聊天记录键用实测点 (%d,%d)" % pt)
            return True, {"x": pt[0], "y": pt[1], "label": "聊天记录",
                          "hwnd": find_game_window()}
        rel_x = (pt[0] - rect[0]) / float(max(1, rect[2] - rect[0]))
        rel_y = (pt[1] - rect[1]) / float(max(1, rect[3] - rect[1]))
        if 0.15 <= rel_x <= 0.40 and 0.85 <= rel_y <= 1.0:
            log("[sv] 聊天记录键用实测点 (%d,%d)（客户区 %.3f,%.3f）" % (pt[0], pt[1], rel_x, rel_y))
            return True, {"x": pt[0], "y": pt[1], "label": "聊天记录",
                          "hwnd": find_game_window()}
        log("[sv] 实测点 (%d,%d) 不在聊天条上（窗口挪过了），按比例算" % pt)
    if not rect:
        return False, "没找到游戏窗口"
    x = int(rect[0] + (rect[2] - rect[0]) * 0.273)
    y = int(rect[1] + (rect[3] - rect[1]) * 0.930)
    log("[sv] 聊天记录键（按客户区比例）(%d,%d)" % (x, y))
    return True, {"x": x, "y": y, "label": "聊天记录", "hwnd": find_game_window()}


def sv_hist_panel_visible(rect) -> bool:
    """聊天记录面板开没开：面板是一大块**奶油底色**（左边那一溜）。

    比认「聊天记录」四个字稳：世界画面里也有各种字，OCR 偶尔会把别的行认成它，
    结果对着游戏画面读了一堆地形字（2026-12-13 公共房间踩过）。
    """
    if not rect:
        return False
    try:
        im = crop_game(rect)
        if im is None:
            return False
        px = im.load()
        w, h = im.size
        pts = ((0.05, 0.20), (0.10, 0.45), (0.15, 0.70), (0.25, 0.30), (0.30, 0.60))
        cream = 0
        for fx, fy in pts:
            cx, cy = int(w * fx), int(h * fy)
            r = g = b = 0
            n = 0
            for dx in (-3, 0, 3):
                for dy in (-3, 0, 3):
                    try:
                        rr, gg, bb = px[min(max(cx + dx, 0), w - 1),
                                         min(max(cy + dy, 0), h - 1)]
                    except Exception:  # noqa: BLE001
                        continue
                    r += rr
                    g += gg
                    b += bb
                    n += 1
            if not n:
                continue
            r, g, b = r / n, g / n, b / n
            # 面板底色实测是**暖灰奶油**（约 230,229,207），不是气泡那种亮奶油（244,241,213）；
            # 卡 >232 会一个点都过不了（2026-12-13 真机踩的）。
            if r > 215 and g > 210 and b > 185 and (r - b) < 45 and (g - b) < 35:
                cream += 1
        return cream >= 3
    except Exception:  # noqa: BLE001
        return False


def _sv_hist_open(rect, log=print):
    """打开聊天记录面板（已经在就返回 True）。"""
    if not rect:
        return False
    if sv_hist_panel_visible(rect):
        return True
    ok, data = sv_hist_btn_point(rect, log=log)
    if not ok:
        return False
    if not sv_focus_game(rect, log=log):      # 游戏不在前台就绝不点，免得点到别的窗口
        return False
    click_at(int(data["x"]), int(data["y"]))
    time.sleep(0.9)
    return sv_hist_panel_visible(rect)


def sv_hist_close(rect, log=print) -> bool:
    """关掉聊天记录面板（Esc）。游戏不在前台先切回来，不然 Esc 打到别处。"""
    try:
        gh = find_game_window()
        if gh and int(gh) != int(foreground_hwnd() or 0):
            focus_hwnd(int(gh))
            time.sleep(0.3)
        hotkey(["esc"], scan=True)
        time.sleep(0.5)
        log("[sv] 关聊天记录（Esc）")
        return True
    except Exception as exc:  # noqa: BLE001
        log("[sv] 关聊天记录失败：%s" % exc)
        return False


SV_BUBBLE_BOX = (0.28, 0.06, 0.78, 0.38)   # 画面上部：气泡基本都在这


def sv_bubble_read(rect, log=print):
    """读画面上的白色气泡（娜洛刚说的那句）。没有就返回空串。"""
    if not rect:
        return ""
    region = _win_frac(rect, *SV_BUBBLE_BOX)
    crop = None
    # 游戏在前台：直接抓屏幕（跟人眼一致）；不在前台才退回 PrintWindow
    try:
        gh = find_game_window()
        if gh and int(foreground_hwnd() or 0) == int(gh):
            from PIL import ImageGrab
            crop = ImageGrab.grab(bbox=(int(region[0]), int(region[1]),
                                        int(region[2]), int(region[3])))
    except Exception:  # noqa: BLE001
        crop = None
    if crop is None:
        crop = crop_game(region)
    if crop is None:
        return ""
    try:
        px = crop.load()
        w, h = crop.size
        xs, ys = [], []
        for y in range(h):
            for x in range(w):
                r, g, b = px[x, y]
                # 气泡是**奶油白**（实测偏黄，b 只有 220 左右），不是纯白：b 卡 228 会一个都框不到
                if r > 228 and g > 222 and b > 195 and (r - b) < 50:
                    xs.append(x)
                    ys.append(y)
        if len(xs) < 400:
            return ""
        l, t = min(xs), min(ys)
        r2, b2 = max(xs), max(ys)
        if (r2 - l) < 60 or (b2 - t) < 24:
            return ""
        sub = crop.crop((l, t, r2 + 1, b2 + 1))
        txt = ""
        for scale in (2, 3):
            for row in _lp_rows_img(sub.convert("RGB"), scale):
                s = str(row[0] or "").strip()
                if len(s) >= 2:
                    txt += s
            if txt:
                break
        if txt:
            log("[sv] 气泡读到：%s" % txt)
        return txt
    except Exception as exc:  # noqa: BLE001
        log("[sv] 读气泡出错：%s" % exc)
        return ""


def sv_chat_read(rect, log=print, close=False):
    """读聊天记录，返回 [(说话人, 内容)]，说话人 = 'me' / 'naluo'。

    只认气泡里的正文：面板标题、输入框提示、右下角 AI 声明这些都过滤掉。
    **谁说的先看气泡底色**（自己黄、娜洛奶油白），颜色分不清才退回「靠右=自己」。
    `close=True` 读完顺手 Esc 关掉面板。
    """
    if not rect:
        return []
    if not _sv_hist_open(rect, log=log):
        log("[sv] 聊天记录打不开")
        return []
    rows = _lp_rows(rect, SV_HIST_BOX, 2) or []
    region = _win_frac(rect, *SV_HIST_BOX)
    crop = crop_game(region)
    if crop is None:
        return []
    px = crop.load()
    skip_words = ("聊天记录", "输入聊天信息", "将对所有人可见", "部分街市旅人",
                  "AI 生成", "AI生成", "点到了")       # 最后一个是桌宠自己的点击提示气泡
    rows = sorted(rows, key=lambda z: float(z[2]))
    picked = []
    for text, l, t, w, h in rows:
        txt = str(text or "").strip()
        if not txt or any(w in txt for w in skip_words):
            continue
        # 「娜洛 AI」这个绿色小标签会被认成一句话，别把它当聊天内容
        if len(txt) <= 8 and ("AI" in txt or "Ai" in txt or "阿尔" in txt):
            continue
        # 采**气泡底色**：文字左边一点（字是深色，采字上会把所有气泡都判成一边）
        cy = int(float(t) + float(h) / 2)
        cols = []
        for dx in (-26, -18, -12):
            for dy in (-6, 0, 6):
                xx = int(float(l) + dx)
                yy = cy + dy
                xx = min(max(xx, 0), crop.width - 1)
                yy = min(max(yy, 0), crop.height - 1)
                try:
                    cols.append(px[xx, yy])
                except Exception:  # noqa: BLE001
                    pass
        if not cols:
            continue
        r = sum(c[0] for c in cols) / float(len(cols))
        g = sum(c[1] for c in cols) / float(len(cols))
        b = sum(c[2] for c in cols) / float(len(cols))
        # 先按颜色：自己黄底、娜洛奶油白；分不出来才看位置（靠左=娜洛、靠右=自己）
        if r > 222 and g > 180 and b < 190 and (r - b) > 58 and (g - b) > 28:
            who = "me"
        elif r > 215 and g > 208 and b > 188 and (r - b) < 46 and (g - b) < 34:
            who = "naluo"
        else:
            who = "me" if float(l) > crop.width * 0.33 else "naluo"
        picked.append({"who": who, "text": txt, "l": float(l), "t": float(t),
                       "h": float(h)})
    # 同一个气泡里换行的两段：说话人相同、左边对齐（差 ≤8px）、行距 ≤10px → 并成一句
    merged = []
    for it in picked:
        if merged:
            prev = merged[-1]
            gap = it["t"] - (prev["t"] + prev["h"])
            if it["who"] == prev["who"] and abs(it["l"] - prev["l"]) <= 8 and -2 <= gap <= 10:
                prev["text"] += it["text"]
                prev["h"] = it["t"] + it["h"] - prev["t"]
                continue
        merged.append(dict(it))
    out = [(m["who"], m["text"]) for m in merged]
    log("[sv] 聊天记录读到 %d 行（合并后 %d 句）" % (len(picked), len(out)))
    if close:
        sv_hist_close(rect, log=log)
    return out


def sv_chat_last_npc(rect, log=print, close=True):
    """只要娜洛最后说的那几句（从最后一条自己的发言之后开始）。"""
    rows = sv_chat_read(rect, log=log, close=close)
    if not rows:
        return ""
    idx = -1
    for i, (who, _t) in enumerate(rows):
        if who == "me":
            idx = i
    tail = [t for who, t in rows[idx + 1:] if who == "naluo"]
    return "".join(tail[-3:]) if tail else ""


def sv_chat_groups(rect, log=print, close=False):
    """读聊天记录面板，**按发送人名字分组**。

    返回 [{"who": "me"|"naluo"|"other", "name": str, "text": str}]，按时间顺序，换行已合并。

    公共房间的关键：面板左边会有一列**发送人名**（「柯罗伊」「娜洛 AI」「月亮那拉」），
    别人的话和娜洛的话都是米白气泡，光看颜色分不出来（2026-12-13 真机）。
    名字标签的位置很稳：标签 l≈64、气泡正文 l≈90（客户区比例下差 20 多像素），
    所以「l 靠左 + 短文本 + 没有标点」= 名字标签；标签下面跟着的气泡就是这个人说的。
    """
    if not rect:
        return []
    if not _sv_hist_open(rect, log=log):
        log("[sv] 聊天记录打不开")
        return []
    rows = sorted(_lp_rows(rect, SV_HIST_BOX, 2) or [], key=lambda z: float(z[2]))
    region = _win_frac(rect, *SV_HIST_BOX)
    crop = crop_game(region)
    if crop is None:
        return []
    px = crop.load()
    skip_words = ("聊天记录", "输入聊天信息", "将对所有人可见", "部分街市旅人",
                  "AI 生成", "AI生成", "点到了")
    label_x = 82.0          # 名字标签的左边线（气泡正文从 ~90 起）
    cur = {"who": "other", "name": ""}
    groups = []
    for text, l, t, w, h in rows:
        txt = str(text or "").strip()
        if not txt or any(x in txt for x in skip_words):
            continue
        cjk = sum(1 for ch in txt if "\u4e00" <= ch <= "\u9fff")
        has_punct = any(x in txt for x in "。！？!?，,、；;：:")
        # 名字标签：靠左、短、不带标点、不是 @ 开头（玩家名可能是纯英文/数字，比如 cool）
        if float(l) <= label_x and 2 <= len(txt) <= 14 and not has_punct and not txt.startswith("@") \
                and (cjk >= 2 or re.search(r"[A-Za-z0-9]", txt)):
            if "娜洛" in txt or "AI" in txt or "Ai" in txt:
                cur = {"who": "naluo", "name": "娜洛"}
            elif _sv_is_player_name(txt):
                cur = {"who": "me", "name": txt}
            else:
                cur = {"who": "other", "name": txt}
            continue
        if cjk == 0:
            continue
        # 气泡正文：先看底色（黄=自己），再看属于哪个名字组
        cy = int(float(t) + float(h) / 2)
        cols = []
        for dx in (-26, -18, -12):
            for dy in (-6, 0, 6):
                xx = min(max(int(float(l) + dx), 0), crop.width - 1)
                yy = min(max(cy + dy, 0), crop.height - 1)
                cols.append(px[xx, yy])
        r = sum(c[0] for c in cols) / float(len(cols))
        g = sum(c[1] for c in cols) / float(len(cols))
        b = sum(c[2] for c in cols) / float(len(cols))
        if r > 222 and g > 180 and b < 190 and (r - b) > 58 and (g - b) > 28:
            who, name = "me", "我"
        else:
            who, name = cur["who"], cur["name"]
        if groups and groups[-1]["who"] == who and groups[-1].get("_t") is not None:
            prev = groups[-1]
            gap = float(t) - (prev["_t"] + prev["_h"])
            if abs(float(l) - prev["_l"]) <= 8 and -2 <= gap <= 10:
                prev["text"] += txt
                prev["_h"] = float(t) + float(h) - prev["_t"]
                continue
        groups.append({"who": who, "name": name, "text": txt,
                       "_t": float(t), "_h": float(h), "_l": float(l)})
    for grp in groups:
        grp.pop("_t", None)
        grp.pop("_h", None)
        grp.pop("_l", None)
    log("[sv] 记录分组：%s" % " / ".join(
        "%s:%s" % ({"me": "我", "naluo": "娜洛"}.get(g["who"], g["name"] or "别人"), g["text"][:10])
        for g in groups[-8:]))
    if close:
        sv_hist_close(rect, log=log)
    return groups


def sv_chat_open(rect) -> bool:
    """输入框在不在（面板开着就认面板的输入条，否则认底下那条世界聊天条）。"""
    if not rect:
        return False
    try:
        box = SV_PANEL_INPUT_BOX if sv_hist_panel_visible(rect) else SV_CHAT_BOX
    except Exception:  # noqa: BLE001
        box = SV_CHAT_BOX
    for w in ("输入聊天信息", "将对所有人可见", "聊天信息"):
        try:
            if _ocr_has(rect, w, region=box):
                return True
        except Exception:  # noqa: BLE001
            pass
    return False


def sv_focus_game(rect, log=print) -> bool:
    """把游戏拎到前台并确认真的在前台。没有游戏窗口/切不过去就返回 False。

    ⚠ 这个检查是**安全闸**：她按住键就是往「当前前台」发，游戏不在前面的话，
    字会打进别的窗口（老大 2026-12-13 亲眼见过一次：聊天条没开，字差点打到终端里）。
    """
    gh = _sv_pinned_hwnd() or find_game_window()
    if not gh:
        log("[sv] 没找到游戏窗口")
        return False
    if (int(foreground_hwnd() or 0) == int(gh)
            and bool(_user32.IsWindowVisible(int(gh))) and not bool(_user32.IsIconic(int(gh)))):
        return True
    focus_hwnd(int(gh))
    time.sleep(0.35)
    if (int(foreground_hwnd() or 0) == int(gh)
            and bool(_user32.IsWindowVisible(int(gh))) and not bool(_user32.IsIconic(int(gh)))):
        return True
    log("[sv] 游戏没切到前台（前台=%#x），不操作" % int(foreground_hwnd() or 0))
    return False


def sv_chatbar_visible(rect) -> bool:
    """聊天条在不在（看那条金色描边 / 金色发送键），**不依赖占位提示**。

    为什么要这条：输入框里有字的时候占位提示会消失，`sv_chat_open` 就判成「没开」——
    这时再按 Enter 会把框里剩的半句直接发出去。先用颜色确认条子还在。
    """
    if not rect:
        return False
    try:
        crop = crop_game(_win_frac(rect, *SV_CHAT_BOX))
        if crop is None:
            return False
        px = crop.load()
        gold_rows = 0
        dark_rows = 0
        for y in range(0, crop.height, 3):
            gold = dark = 0
            for x in range(0, crop.width, 3):
                r, g, b = px[x, y]
                if r > 215 and g > 165 and b < 165 and (r - b) > 55:
                    gold += 1
                elif r < 95 and g < 95 and b < 95:
                    dark += 1
            if gold > 150:          # 聊天条那条横向金边
                gold_rows += 1
            if dark > 250:          # 聊天条那条深色底
                dark_rows += 1
        # 必须同时有「一条横向金边」+「多行深色底」：地上的黄花/烛光只有零散金色，没有这一条
        return gold_rows >= 1 and dark_rows >= 6
    except Exception:  # noqa: BLE001
        return False


def sv_chat_ensure_open(rect, log=print) -> bool:
    """聊天条没开就按 Enter 打开（已经开着就别按——空的按回车会「不可发送空白聊天内容」然后关掉）。"""
    if not rect:
        return False
    # 聊天记录面板开着：老大定的——面板只读，发话先 Esc 退回正常聊天界面
    try:
        if sv_hist_panel_visible(rect):
            log("[sv] 先把聊天记录面板 Esc 收掉")
            hotkey(["esc"], scan=True)
            time.sleep(0.8)
    except Exception:  # noqa: BLE001
        pass
    if sv_chatbar_visible(rect):
        return True
    if sv_chat_open(rect):
        return True
    if not sv_focus_game(rect, log=log):
        return False
    try:
        hotkey(["enter"], scan=True)
    except Exception as exc:  # noqa: BLE001
        log("[sv] 开聊天条失败：%s" % exc)
        return False
    time.sleep(0.8)
    ok = sv_chat_open(rect)
    log("[sv] 开聊天条 → %s" % ("开好了" if ok else "没开成"))
    return ok


# ---------------- 主界面气泡（她俩平时看的就这块） ----------------
# 2026-12-13：聊天气泡叠在画面中间偏上，自己说的**黄底**、娜洛说的**奶油白底**。
# 只认「横向宽条 + 深色文字」的圆角块：墙面/台面也是白的，靠形状和文字像素排掉。
SV_AIR_BOX = (0.26, 0.02, 0.64, 0.72)
SV_AIR_ME = "me"
SV_AIR_NPC = "naluo"
# 玩家头顶那个名字牌会被当成一个「白/黄气泡」读进来，看到就丢掉
SV_PLAYER_NAMES = ("月亮那拉", "月亮那拉。")


def _sv_is_player_name(txt) -> bool:
    t = str(txt or "").strip().strip("：:")
    return any(t == n or (n in t and len(t) <= len(n) + 2) for n in SV_PLAYER_NAMES)


def _sv_air_kind(r, g, b):
    """一个像素属于哪种气泡底色：黄=自己，奶油白=娜洛，其它=不是气泡。"""
    if r > 222 and g > 180 and b < 190 and (r - b) > 58 and (g - b) > 28:
        return SV_AIR_ME
    if r > 215 and g > 208 and b > 188 and (r - b) < 46 and (g - b) < 34:
        return SV_AIR_NPC
    return ""


def _sv_air_clean_text(txt) -> str:
    """洗掉气泡边角被认出来的垃圾（`0“`、`一曱` 这种），只留像人话的部分。"""
    t = str(txt or "").strip()
    if not t:
        return ""
    t = re.sub(r"^[0-9A-Za-z]{1,2}[“”\"'`~]+", "", t).strip()
    t = t.strip("“”\"'`~|丨")
    cjk = sum(1 for ch in t if "\u4e00" <= ch <= "\u9fff")
    if cjk == 0:
        return ""
    if len(t) <= 2 and cjk < 2:
        return ""
    if len(t) < 8 and cjk < len(t) * 0.4:
        return ""
    return t


def _sv_air_components(crop, step=3):
    """在截图里找气泡色块（连通域），返回 [{"who","box"(图内)}]。"""
    from collections import deque

    px = crop.load()
    w, h = crop.size
    gw, gh = (w + step - 1) // step, (h + step - 1) // step
    grid = [[0] * gw for _ in range(gh)]
    for gy in range(gh):
        y = min(h - 1, gy * step + step // 2)
        for gx in range(gw):
            x = min(w - 1, gx * step + step // 2)
            kind = _sv_air_kind(*px[x, y])
            if kind:
                grid[gy][gx] = 1 if kind == SV_AIR_ME else 2
    seen = [[False] * gw for _ in range(gh)]
    out = []
    for y0 in range(gh):
        for x0 in range(gw):
            kind = grid[y0][x0]
            if not kind or seen[y0][x0]:
                continue
            seen[y0][x0] = True
            q = deque([(x0, y0)])
            xs = ys = 0
            minx, maxx, miny, maxy = x0, x0, y0, y0
            n = 0
            while q:
                x, y = q.popleft()
                n += 1
                minx, maxx = min(minx, x), max(maxx, x)
                miny, maxy = min(miny, y), max(maxy, y)
                for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    nx, ny = x + dx, y + dy
                    if 0 <= nx < gw and 0 <= ny < gh and not seen[ny][nx] and grid[ny][nx] == kind:
                        seen[ny][nx] = True
                        q.append((nx, ny))
            box = (minx * step, miny * step, (maxx + 1) * step, (maxy + 1) * step)
            bw, bh = box[2] - box[0], box[3] - box[1]
            if bw < 120 or bh < 34 or bw > 560 or bh > 360:
                continue
            if n / float(max(1, (maxx - minx + 1) * (maxy - miny + 1))) < 0.45:
                continue
            out.append({"who": SV_AIR_ME if kind == 1 else SV_AIR_NPC, "box": box, "n": n})
    return out


def sv_air_bubbles(rect, log=print):
    """读主界面上的聊天气泡，按从上到下排序：[{"who","text","box"}]。

    who: "me" = 黄色（我们发的），"naluo" = 奶油白（娜洛说的）。
    只收画面中间那一列（聊天气泡都叠在那儿）：太靠左的是桌宠自己的气泡，不要。
    """
    if not rect:
        return []
    region = _win_frac(rect, *SV_AIR_BOX)
    crop = crop_game(region)
    if crop is None:
        return []
    try:
        comps = _sv_air_components(crop)
    except Exception as exc:  # noqa: BLE001
        log("[sv] 找气泡出错：%s" % exc)
        return []
    if not comps:
        return []
    # 聊天气泡这一列的位置（客户区比例）：中心 0.34~0.64
    rcw = float(rect[2] - rect[0])
    keep = []
    for c in comps:
        x0, y0, x1, y1 = c["box"]
        cx = region[0] + (x0 + x1) / 2.0          # 屏幕坐标
        rel = (cx - rect[0]) / max(1.0, rcw)
        if not (0.34 <= rel <= 0.64):
            continue
        keep.append(c)
    if not keep:
        return []
    rows = ocr_rows_in_image(crop, None, 2)
    px = crop.load()
    out = []
    for c in keep:
        x0, y0, x1, y1 = c["box"]
        # 块里必须有深色文字像素，否则就是墙/台面/灯光
        dark = 0
        tot = 0
        for y in range(y0, y1, 2):
            for x in range(x0, x1, 2):
                tot += 1
                rr, gg, bb = px[min(x, crop.width - 1), min(y, crop.height - 1)]
                if rr < 120 and gg < 120 and bb < 120:
                    dark += 1
        area = max(1, (x1 - x0) * (y1 - y0))
        if dark < 20 and dark / float(max(1, tot)) < 0.01:
            continue
        inside = []
        for text, l, t, ww, hh in rows:
            cxx, cyy = l + ww / 2.0, t + hh / 2.0
            if x0 - 4 <= cxx <= x1 + 4 and y0 - 4 <= cyy <= y1 + 4:
                cleaned = _sv_air_clean_text(text)
                if cleaned and not _sv_is_player_name(cleaned):
                    inside.append((t, cleaned))
        inside.sort()
        txt = "".join(t for _t, t in inside).replace(" ", "")
        if len(txt) < 2 or _sv_is_player_name(txt):
            continue
        out.append({"who": c["who"], "text": txt, "box": c["box"]})
    out.sort(key=lambda z: z["box"][1])
    if out:
        log("[sv] 画面气泡 %d 个：%s" % (
            len(out), " / ".join("%s:%s" % ("我" if b["who"] == "me" else "娜洛", b["text"][:12])
                                 for b in out)))
    return out


def sv_npc_tail(rect, log=print, after_me=True):
    """娜洛在前台聊天气泡里说的话（按从上到下）。

    2026-12-26：私密模式原来只取「最后一条黄色我后面」的NPC气泡；实机这个气泡列会重排，
    自己的黄色残影有时跑最底（日志22:35:55 娜洛新回复在上面、我在下面），按位置切会把手头
    两条新回复全丢掉，逼上层开聊天记录。after_me=False 时只按颜色取所有娜洛气泡（不要我），
    由上层按已消费文本去重，和气泡排列无关。
    """
    bubbles = sv_air_bubbles(rect, log=log)
    if not bubbles:
        return []
    if not after_me:
        return [b["text"] for b in bubbles if b["who"] == SV_AIR_NPC]
    idx = -1
    for i, b in enumerate(bubbles):
        # 太短/像垃圾的黄色块不当分界线（OCR 偶尔把气泡角认成「一曱」）
        if b["who"] == SV_AIR_ME and len(b["text"]) >= 3:
            idx = i
    return [b["text"] for b in bubbles[idx + 1:] if b["who"] == SV_AIR_NPC]


def sv_npc_reply(rect, frames=2, gap=5.0, log=print, after_me=True):
    """每 gap 秒抓一帧、连抓 frames 帧（默认 5 秒 × 2 = 10 秒），返回娜洛新说的话。

    老大 2026-12-13 定的：**就 10 秒**，两次截图。
      * 第 2 帧有字 → 用第 2 帧（后一帧更全）；
      * 第 2 帧空   → 说明她**没再往下说**，用第 1 帧，不补拍、不再等；
      * 两帧都空   → 这轮没读到，返回空串。after_me=False（私密新模式）上层只会再试气泡，
        由上层按已消费文本去重，绝不再翻聊天记录；旧的 after_me=True 仅保留给兼容调用。
    """
    shots = []
    total = max(1, int(frames))
    for i in range(total):
        time.sleep(gap)
        try:
            tail = sv_npc_tail(rect, log=log, after_me=after_me)
        except Exception as exc:  # noqa: BLE001
            log("[sv] 读气泡出错：%s" % exc)
            tail = []
        shots.append(list(tail))
        log("[sv] 第 %d 帧（%.0fs）：%s" % (i + 1, gap * (i + 1),
                                          " / ".join(t[:24] for t in tail) or "（没读到）"))
    best = shots[-1] if shots[-1] else (shots[0] if shots else [])
    if best and not shots[-1]:
        log("[sv] 第 2 帧空 = 她没再往下说，用第 1 帧那句")
    return " ".join(best[-3:]) if best else ""


# 点单相关的词：只拦**明确要点单**的说法（2026-12-13 老大：别管太死，她不主动点就行；
# 真点出菜单了还有 Esc 兜底）
SV_ORDER_WORDS = ("我要一杯", "我要来一杯", "给我来一杯", "给我一杯", "来一杯", "再来一杯",
                  "要一杯", "点单", "点一杯", "下单", "买一杯", "帮我点", "帮我买", "续杯",
                  # 2026-12-26：实机里她没明说「点单」，而是软磨「那杯咖啡能不能匀我一口 / 顺手来一口」
                  # 又把娜洛引去让她点一杯，之后才生成点单词。软磨、讨喝、讨价、要推荐也一律拦。
                  "也来一杯", "也来一份", "来一份", "来一口", "喝一口", "尝一口", "匀我一口", "匀我一杯",
                  "请我喝", "请我吃", "蹭一杯", "蹭一杯咖啡", "给我留一", "给我也来", "给我也弄", "给我也倒",
                  "老主顾价", "老顾客价", "算我便宜", "打个折", "有没有优惠", "能不能便宜", "免费送我")
# 带这些词的就是「不点/退掉」，不能反过来被当成点单
SV_NOT_ORDER = ("不点", "别点", "不用点", "不喝", "退", "不是我的", "别下", "记着")


def sv_fix_order(text) -> str:
    """不再把点单改写成「先不点…」之类的拒绝句。

    2026-12-26 老大澄清：娜洛提点单时她避开话题就好，连拒绝点单的话也不用发。
    返回空字符串表示这句应当整句丢弃；调用者不要拿它当可发送台词。
    """
    t = str(text or "").strip()
    refusal = ("先不点", "不点单", "不下单", "听你说说就行", "听你说说就好", "坐下来听你说", "咖啡先记")
    if not sv_is_order(t) and not any(w in t for w in refusal):
        return t
    return ""


SV_ORDER_BOX = (0.55, 0.06, 1.00, 0.98)       # 点单面板整块
SV_ORDER_BTN = (0.55, 0.72, 1.00, 0.98)       # 右下「下单」那颗（放宽：面板位置会飘）
SV_ORDER_TITLE = (0.60, 0.06, 1.00, 0.24)     # 顶上「请选择您的咖啡」


def _sv_frame_sig(rect):
    """整块游戏画面的 32x18 灰度指纹（判断画面是不是冻住了）。"""
    try:
        img = crop_game(_win_frac(rect, 0.0, 0.0, 1.0, 1.0))
        if img is None:
            return None
        small = img.resize((32, 18)).convert("L")
        return list(small.getdata())
    except Exception:  # noqa: BLE001
        return None


_ALLDONE_CACHE = {"sig": None, "t": 0.0, "val": False}


def sv_mail_all_done(rect) -> bool:
    """是不是「今日星念已全部回应」那页。

    2026-12-15 老大：**只认那行字**，不要用「奶油色卡片 + 没有按钮」的像素兜底——
    翻页/转场那一瞬间也会像那样，结果回一封就误判成"全部回应"、整个流程提前结束。
    那行字很淡：灰度 → 自动对比度 → 二值化（200 / 215 两档）→ 放大到约 1200px 宽 → OCR，
    认出「全部回应」或「星念已全部」才算。结果按画面指纹缓存 3 秒，免得每步都重复 OCR。
    """
    try:
        sig = _sv_frame_sig(rect)
        now = time.time()
        if sig is not None and _ALLDONE_CACHE.get("sig") == sig \
                and now - float(_ALLDONE_CACHE.get("t") or 0) < 3.0:
            return bool(_ALLDONE_CACHE.get("val"))
    except Exception:  # noqa: BLE001
        sig = None
    val = False
    try:
        from PIL import ImageOps
        img = crop_game(_win_frac(rect, 0.62, 0.46, 0.92, 0.68))
        if img is not None:
            g0 = ImageOps.autocontrast(img.convert("L"))
            up = min(6.0, max(1.0, 1200.0 / max(1, g0.width)))
            size = (max(1, int(g0.width * up)), max(1, int(g0.height * up)))
            for th in (200, 215):
                g = g0.point(lambda v, _t=th: 0 if v < _t else 255).resize(size)
                rows = ocr_rows_in_image(g, None, 1) or []
                text = "".join(str(r[0] or "") for r in rows).replace(" ", "")
                if "全部回应" in text or "星念已全部" in text:
                    val = True
                    break
    except Exception:  # noqa: BLE001
        val = False
    if sig is not None:
        _ALLDONE_CACHE["sig"] = sig
        _ALLDONE_CACHE["t"] = time.time()
        _ALLDONE_CACHE["val"] = bool(val)
    return bool(val)


def sv_mail_next(rect, log=print, allow_open: bool = True) -> bool:
    """寄念柜主界面 → 点「阅收星念」（固定坐标，不先 OCR）→ 等一张星念打开。"""
    # 全部回应页（没有可回的）先认出来，别再去点阅收
    if sv_mail_all_done(rect):
        log("[mail] 今日星念已全部回应")
        return False
    if sv_find_text(rect, "回应星念", (0.30, 0.66, 1.0, 0.96)):
        return True
    if allow_open:
        if not sv_focus_game(rect, log=log):
            log("[mail] 游戏没在前台，先不点阅收")
            return False
        # 主界面的阅收星念海报牌位置很固定，直接点，省一次 OCR
        click_at(rect[0] + int((rect[2] - rect[0]) * 0.79),
                 rect[1] + int((rect[3] - rect[1]) * 0.38))
        time.sleep(2.2)
        if sv_find_text(rect, "回应星念", (0.30, 0.66, 1.0, 0.96)):
            return True
        click_at(rect[0] + int((rect[2] - rect[0]) * 0.82),
                 rect[1] + int((rect[3] - rect[1]) * 0.41))
        time.sleep(2.2)
        if sv_find_text(rect, "回应星念", (0.30, 0.66, 1.0, 0.96)):
            return True
    if sv_mail_all_done(rect):
        return False
    log("[mail] 没看到回应星念")
    return False


def _sv_debug_grab(rect, name: str) -> None:
    """把整块游戏画面存到 _diag/<name>.png（排障寄写界面用）。"""
    try:
        from pathlib import Path as _P
        from PIL import Image as _I
        img = crop_game(_win_frac(rect, 0.0, 0.0, 1.0, 1.0))
        if img is not None:
            out = _P(__file__).parent / "_diag" / (name + ".png")
            out.parent.mkdir(parents=True, exist_ok=True)
            img.save(str(out))
    except Exception:  # noqa: BLE001
        pass


# 以交换键 (0.697,0.346) 为锚：生活左上、爱好左边、情感左下（老大 2026-12-14 指的位置）
SV_TOPIC_PTS = {"生活": (0.583, 0.213), "爱好": (0.562, 0.364), "情感": (0.604, 0.524)}


def sv_mail_pick_topic(rect, topic: str, log=print) -> bool:
    """点话题交换键（0.612,0.324）→ 左边出现 生活/爱好/情感（固定位置）→ 点目标。"""
    if not sv_focus_game(rect, log=log):
        log("[mail] 游戏没在前台，先不换话题")
        return False
    w = rect[2] - rect[0]
    h = rect[3] - rect[1]
    click_at(rect[0] + int(w * 0.697), rect[1] + int(h * 0.346))
    time.sleep(1.4)
    pt = SV_TOPIC_PTS.get(topic)
    if not pt:
        log("[mail] 不认识的话题：%s" % topic)
        return False
    click_at(rect[0] + int(w * pt[0]), rect[1] + int(h * pt[1]))
    time.sleep(1.4)
    try:
        rows = _lp_rows(rect, (0.62, 0.26, 0.92, 0.42), 2) or []
        label = "".join(str(r[0] or "") for r in rows)
    except Exception:  # noqa: BLE001
        label = ""
    log("[mail] 选话题 %s → 卡片标签=%r" % (topic, label))
    return True


def sv_mail_write(rect, text, topic: str = "", log=print) -> bool:
    """寄写星念：点「寄写星念」→（可选换话题）→ 点正文 → 粘贴 → 确认寄出。

    2026-12-13 老大给的图三~图七：卡片右边、占位「最多可写100字」、
    左边黑色交换按钮换话题（生活/爱好/情感）、底部「确认寄出」。
    """
    try:
        text = str(text or "").strip()
        if not text:
            return False
        # 2027-01-01：日常星念游戏上限 300 字符 ≈ 150 个汉字（老大确认）。
        if len(text) > 150:
            log("[mail] 超 150 字，截断")
            text = text[:150]
        if not sv_focus_game(rect, log=log):
            log("[mail] 游戏没在前台，先不写")
            return False
        # 如果还在「阅收星念」阅读页，先 Esc 回寄念柜主界面（老大 2026-12-13 纠正的）
        try:
            if sv_find_text(rect, "回应星念", (0.30, 0.66, 1.0, 0.96)):
                log("[mail] 还在阅读页，先 Esc 回寄念柜")
                hotkey(["esc"], scan=True)
                time.sleep(1.2)
        except Exception:  # noqa: BLE001
            pass
        # 「今日星念已全部回应」页：Esc 回寄念柜主界面
        try:
            if sv_mail_all_done(rect):
                log("[mail] 全部回应完，先 Esc 回寄念柜")
                hotkey(["esc"], scan=True)
                time.sleep(1.3)
        except Exception:  # noqa: BLE001
            pass
        # 确认真的退回主界面了才点「寄写星念」（老大：别在阅读页里直接进下一步）
        try:
            def _main() -> bool:
                return bool(sv_mail_main_pixels(rect)
                            or sv_find_text(rect, "阅收星念", (0.55, 0.22, 1.0, 0.52))
                            or sv_find_text(rect, "寄写星念", (0.55, 0.30, 1.0, 0.65)))
            if not _main():
                sv_mail_enter(rect, log=log)
            if not _main():
                log("[mail] 没回到寄念柜主界面，先不写")
                return False
        except Exception:  # noqa: BLE001
            pass
        # 寄写星念的位置固定，直接点；只在没进界面时才重试
        click_at(rect[0] + int((rect[2] - rect[0]) * 0.676),
                 rect[1] + int((rect[3] - rect[1]) * 0.675))
        time.sleep(2.5)
        if not sv_find_text(rect, "确认寄出", (0.50, 0.76, 1.0, 0.96)):
            log("[mail] 没进寄写界面，再点一次")
            click_at(rect[0] + int((rect[2] - rect[0]) * 0.676),
                     rect[1] + int((rect[3] - rect[1]) * 0.675))
            time.sleep(2.2)
        _sv_debug_grab(rect, "mail_write_open")
        # 确认真的进了寄写界面（有「确认寄出」或「最多可写」）
        entered = bool(sv_find_text(rect, "确认寄出", (0.50, 0.76, 1.0, 0.96))
                       or sv_find_text(rect, "最多可写", (0.55, 0.18, 1.0, 0.95)))
        if not entered:
            log("[mail] 没进寄写界面，再点一次")
            click_at(rect[0] + int((rect[2] - rect[0]) * 0.69),
                     rect[1] + int((rect[3] - rect[1]) * 0.62))
            time.sleep(2.2)
        # 寄写有每日次数（图三「今日剩余N次」）；0 次就别硬写
        try:
            rows = _lp_rows(rect, (0.55, 0.74, 1.0, 0.94), 2) or []
            left = None
            for r in rows:
                m = re.search(r"剩余\s*(\d+)", str(r[0] or ""))
                if m:
                    left = int(m.group(1))
                    break
            if left is not None:
                log("[mail] 今日寄写剩余 %d 次" % left)
                if left <= 0:
                    log("[mail] 今日寄写次数用完了，不写了")
                    return False
        except Exception:  # noqa: BLE001
            pass
        # 换话题：点左边黑色交换键，每次 +1，最多转三圈
        if topic:
            label = ""
            try:
                rows = _lp_rows(rect, (0.58, 0.16, 0.98, 0.42), 2) or []
                label = "".join(str(r[0] or "") for r in rows)
            except Exception:  # noqa: BLE001
                pass
            log("[mail] 当前话题：%s" % label)
            if topic not in label:
                sv_mail_pick_topic(rect, topic, log=log)
                try:
                    rows = _lp_rows(rect, (0.58, 0.16, 0.98, 0.42), 2) or []
                    label = "".join(str(r[0] or "") for r in rows)
                except Exception:  # noqa: BLE001
                    pass
                log("[mail] 选完话题：%s" % label)
        # 点正文
        w = rect[2] - rect[0]
        h = rect[3] - rect[1]
        ok_paste = False
        for _try, (fx, fy) in enumerate(((0.77, 0.50), (0.77, 0.34), (0.75, 0.60))):
            click_at(rect[0] + int(w * fx), rect[1] + int(h * fy))
            time.sleep(0.5)
            hotkey(["ctrl", "a"], scan=True)
            time.sleep(0.1)
            hotkey(["backspace"], scan=True)
            time.sleep(0.15)
            if not set_clipboard_text(text):
                return False
            hotkey(["ctrl", "v"], scan=True)
            time.sleep(1.2)
            pt = sv_find_text(rect, text[:2], (0.55, 0.15, 1.0, 0.95))
            log("[mail] 写星念粘贴校验 %r → %s" % (text[:2], "看到" if pt else "没看到"))
            if pt:
                ok_paste = True
                break
        if not ok_paste:
            return False
        click_at(rect[0] + int(w * 0.70), rect[1] + int(h * 0.20))   # 失焦提交
        time.sleep(2.5)   # 让老大看清她写的星念
        if not sv_click_text(rect, "确认寄出", (0.50, 0.78, 1.0, 0.96), log=log):
            log("[mail] OCR 没认出确认寄出，按坐标点")
            click_at(rect[0] + int(w * 0.735), rect[1] + int(h * 0.845))
        time.sleep(2.0)
        return True
    except Exception as exc:  # noqa: BLE001
        log("[mail] 写星念失败：%s" % exc)
        return False


def sv_mail_tab_visible(rect) -> bool:
    """寄写编辑页顶部有没有「新年寄望 / 日常」两个页签（活动期间才有）。"""
    try:
        rows = _lp_rows(rect, (0.60, 0.06, 0.95, 0.24), 2) or []
        text = "".join(str(r[0] or "") for r in rows)
        return ("新年" in text or "寄望" in text) and "日常" in text
    except Exception:  # noqa: BLE001
        return False


def sv_mail_switch_daily_tab(rect, log=print) -> bool:
    """活动期间把寄写编辑页切到「日常」（原 50 字普通星念页）。"""
    if not (sv_mail_tab_visible(rect) or sv_mail_newyear_editor_open(rect)):
        return False
    w, h = rect[2] - rect[0], rect[3] - rect[1]
    for _try in range(2):
        pt = sv_find_text(rect, "日常", (0.60, 0.06, 0.95, 0.24))
        if pt:
            click_at(rect[0] + pt[0], rect[1] + pt[1])
        else:
            click_at(rect[0] + int(w * 0.82), rect[1] + int(h * 0.14))
        time.sleep(1.6)
        try:
            if not sv_mail_newyear_editor_open(rect):
                log("[mail] 已切到「日常」页签（原50字星念）")
                return True
        except Exception:  # noqa: BLE001
            pass
    log("[mail] 点了日常页签但还看到新年寄望的活动说明")
    return False


def sv_mail_compose_editor_open(rect) -> bool:
    """在寄写编辑页（新年寄望或日常都算）。"""
    try:
        return bool(sv_find_text(rect, "确认寄出", (0.50, 0.78, 1.0, 0.97))
                    or sv_find_text(rect, "最多可写", (0.60, 0.30, 0.93, 0.72)))
    except Exception:  # noqa: BLE001
        return False


def sv_mail_newyear_editor_open(rect) -> bool:
    """当前选中的是「新年寄望（给自己的一封信）」编辑页。"""
    try:
        # 2027-01-01 实机：日常页签也显示「最多可写300字」，不能再靠 300 字占位判活动页。
        # 只认活动页独有的底部说明「写下给自己 / 仅限新年期间 / 新年，写下」。
        event_desc = bool(
            sv_find_text(rect, "写下给自己", (0.60, 0.68, 0.97, 0.87))
            or sv_find_text(rect, "仅限新年期间", (0.60, 0.68, 0.97, 0.87))
            or sv_find_text(rect, "新年，写下", (0.60, 0.68, 0.97, 0.87)))
        return bool(event_desc and sv_find_text(rect, "确认寄出", (0.50, 0.78, 1.0, 0.97)))
    except Exception:  # noqa: BLE001
        return False


def sv_mail_newyear_remaining(rect):
    """新年寄望「今日剩余 N 次」；没识别到返回 None。"""
    try:
        rows = _lp_rows(rect, (0.55, 0.66, 1.0, 0.92), 2) or []
        text = "".join(str(r[0] or "") for r in rows)
        m = re.search(r"剩余\s*(\d+)", text)
        if m:
            return int(m.group(1))
    except Exception:  # noqa: BLE001
        pass
    return None


def sv_mail_open_newyear_editor(rect, log=print) -> bool:
    """从寄念柜打开寄写编辑页，切到「新年寄望」并确认今天还有次数。

    只在活动页签真的存在时返回 True；找不到就退回主界面，返回 False。
    """
    try:
        if not sv_focus_game(rect, log=log):
            return False
        if not sv_mail_goto_main(rect, log=log):
            log("[newyear] 回不到寄念柜主界面")
            return False
        w, h = rect[2] - rect[0], rect[3] - rect[1]
        pt = None
        try:
            pt = sv_find_text(rect, "寄写星念", (0.50, 0.30, 1.0, 0.82))
        except Exception:  # noqa: BLE001
            pt = None
        if pt:
            click_at(rect[0] + pt[0], rect[1] + pt[1])
        else:
            click_at(rect[0] + int(w * 0.676), rect[1] + int(h * 0.675))
        time.sleep(2.8)
        if not sv_mail_compose_editor_open(rect):
            log("[newyear] 没进寄写界面，再点一次图标中间")
            click_at(rect[0] + int(w * 0.70), rect[1] + int(h * 0.60))
            time.sleep(2.5)
        if not sv_mail_compose_editor_open(rect):
            log("[newyear] 没进寄写界面")
            return False
        if not sv_mail_tab_visible(rect):
            log("[newyear] 没看到新年寄望/日常页签，活动不在")
            try:
                sv_mail_goto_main(rect, log=log)
            except Exception:  # noqa: BLE001
                pass
            return False
        if not sv_mail_newyear_editor_open(rect):
            log("[newyear] 切到「新年寄望」页签")
            try:
                sv_click_text(rect, "新年寄望", (0.60, 0.06, 0.95, 0.24), log=log)
            except Exception:  # noqa: BLE001
                pass
            time.sleep(1.6)
        if not sv_mail_newyear_editor_open(rect):
            log("[newyear] 新年寄望页没打开（可能活动已结束）")
            try:
                sv_mail_goto_main(rect, log=log)
            except Exception:  # noqa: BLE001
                pass
            return False
        left = sv_mail_newyear_remaining(rect)
        if left is not None:
            log("[newyear] 今日寄望剩余 %d 次" % left)
            if left <= 0:
                log("[newyear] 今日次数用完了，不写")
                try:
                    sv_mail_goto_main(rect, log=log)
                except Exception:  # noqa: BLE001
                    pass
                return False
        return True
    except Exception as exc:  # noqa: BLE001
        log("[newyear] 打开新年寄望编辑页失败：%s" % exc)
        return False


def sv_mail_send_newyear_editor(rect, text, log=print) -> bool:
    """在已经打开的「新年寄望」编辑页里粘贴正文、确认寄出并等回主界面。

    游戏写「最多可写300字」，但实际汉字按 2 个字符计（约 150 个汉字），这里硬上限 150。
    """
    try:
        text = str(text or "").strip()
        if not text:
            return False
        if len(text) > 150:
            log("[newyear] 超过 150 字，截断")
            text = text[:150]
        if not sv_focus_game(rect, log=log):
            return False
        w, h = rect[2] - rect[0], rect[3] - rect[1]
        region = (0.62, 0.33, 0.93, 0.72)
        sentinel = "__paopao_newyear_clip_check__"
        pasted = False
        for _try, (fx, fy) in enumerate(((0.77, 0.50), (0.77, 0.42), (0.78, 0.58))):
            click_at(rect[0] + int(w * fx), rect[1] + int(h * fy))
            time.sleep(0.5)
            hotkey(["ctrl", "a"], scan=True)
            time.sleep(0.1)
            hotkey(["backspace"], scan=True)
            time.sleep(0.15)
            if not set_clipboard_text(text):
                return False
            hotkey(["ctrl", "v"], scan=True)
            time.sleep(1.2)
            got = ""
            try:
                set_clipboard_text(sentinel)
                hotkey(["ctrl", "a"], scan=True)
                time.sleep(0.12)
                hotkey(["ctrl", "c"], scan=True)
                time.sleep(0.25)
                got = get_clipboard_text() or ""
                try:
                    set_clipboard_text(text)
                except Exception:  # noqa: BLE001
                    pass
            except Exception:  # noqa: BLE001
                got = ""
            got_norm = "".join(got.split())
            if got and got != sentinel and "".join(text[:6].split()) in got_norm:
                log("[newyear] 粘贴校验（剪贴板回读）→ 看到")
                pasted = True
                break
            probes = [text[:4], text[2:6], text[len(text) // 2:len(text) // 2 + 4], text[-4:]]
            for p in probes:
                p = str(p or "").strip()
                if len(p) < 2:
                    continue
                try:
                    if sv_find_text(rect, p, region):
                        log("[newyear] 粘贴校验 %r → 看到" % p)
                        pasted = True
                        break
                except Exception:  # noqa: BLE001
                    pass
            if pasted:
                break
            try:
                if not sv_find_text(rect, "最多可写300", (0.60, 0.30, 0.93, 0.72)):
                    log("[newyear] 粘贴校验：占位已消失 → 当作写进去了")
                    pasted = True
                    break
            except Exception:  # noqa: BLE001
                pass
            log("[newyear] 第 %d 次没贴进去，再试" % (_try + 1))
        if not pasted:
            return False
        # 失焦提交
        click_at(rect[0] + int(w * 0.70), rect[1] + int(h * 0.20))
        time.sleep(2.2)
        if not sv_click_text(rect, "确认寄出", (0.50, 0.78, 1.0, 0.96), log=log):
            log("[newyear] OCR 没认出确认寄出，按坐标点")
            click_at(rect[0] + int(w * 0.765), rect[1] + int(h * 0.850))
        # 等寄出动画结束，确认回到寄念柜（避免把“点了”当“寄成功”）
        for _i in range(15):
            time.sleep(1.0)
            try:
                if sv_mail_main_pixels(rect):
                    log("[newyear] 寄出后回到寄念柜主界面")
                    return True
                if not sv_find_text(rect, "确认寄出", (0.50, 0.78, 1.0, 0.97)):
                    if (sv_find_text(rect, "寄写星念", (0.50, 0.30, 1.0, 0.85))
                            or sv_find_text(rect, "阅收星念", (0.55, 0.22, 1.0, 0.58))):
                        log("[newyear] 寄出后回到寄念柜")
                        return True
            except Exception:  # noqa: BLE001
                pass
        log("[newyear] 点了确认寄出，但 15 秒内没确认回到寄念柜")
        return False
    except Exception as exc:  # noqa: BLE001
        log("[newyear] 粘贴/寄出失败：%s" % exc)
        return False


def sv_mail_fill(rect, text, log=print) -> bool:
    """寄念柜回应框：点框 → 清空 → 粘贴 → 校验字进去了（不点寄出）。

    2026-12-16 老大报「写了回复没点发送，卡住退出」：
    原来只拿 text[:2] 去 OCR 校验，那封开头是「日子」，OCR 没认出来 → 判定没贴进去 →
    sv_mail_fill 返回 False，sv_mail_reply 直接返回、不点寄出，编辑页就一直挂在那。
    现在三保险：先 Ctrl+A/C 回读剪贴板（游戏支持复制时最准），再 OCR 多个片段，
    最后看占位「请写下您的回应」还在不在（占位消失就说明框里有字了）。
    """
    try:
        text = str(text or "").strip()
        if not text:
            return False
        if len(text) > 50:
            log("[mail] 超 50 字，截断")
            text = text[:50]
        if not sv_focus_game(rect, log=log):
            return False
        w = rect[2] - rect[0]
        h = rect[3] - rect[1]
        region = (0.55, 0.26, 1.0, 0.86)
        probes = []
        for s in (text[:2], text[2:4], text[len(text) // 2: len(text) // 2 + 2]):
            s = str(s or "").strip()
            if len(s) >= 2 and s not in probes:
                probes.append(s)
        sentinel = "__paopao_clip_check__"
        for _try, (fx, fy) in enumerate(((0.78, 0.45), (0.80, 0.55), (0.78, 0.60))):
            click_at(rect[0] + int(w * fx), rect[1] + int(h * fy))
            time.sleep(0.45)
            hotkey(["ctrl", "a"], scan=True)
            time.sleep(0.1)
            hotkey(["backspace"], scan=True)
            time.sleep(0.15)
            if not set_clipboard_text(text):
                return False
            hotkey(["ctrl", "v"], scan=True)
            time.sleep(1.1)
            # 1) 剪贴板回读：先换成哨兵，再全选复制；复制回来是我们的字 = 确实在框里
            got = ""
            try:
                set_clipboard_text(sentinel)
                hotkey(["ctrl", "a"], scan=True)
                time.sleep(0.12)
                hotkey(["ctrl", "c"], scan=True)
                time.sleep(0.25)
                got = get_clipboard_text() or ""
                try:
                    set_clipboard_text(text)      # 回读完把剪贴板换回回复内容，别留哨兵
                except Exception:  # noqa: BLE001
                    pass
            except Exception:  # noqa: BLE001
                got = ""
            got_norm = "".join(got.split())
            if got and got != sentinel and "".join(text[:6].split()) in got_norm:
                log("[mail] 粘贴校验（剪贴板回读）→ 看到")
                return True
            # 2) OCR 多个片段（别只认开头两个字）
            for p in probes:
                pt = sv_find_text(rect, p, region)
                if pt:
                    log("[mail] 粘贴校验 %r → 看到" % p)
                    return True
            # 3) 占位消失 → 框里已经有字（OCR 没认出也放行）
            try:
                placeholder = sv_find_text(rect, "请写下您的回应", (0.45, 0.15, 1.0, 0.92))
            except Exception:  # noqa: BLE001
                placeholder = True
            if not placeholder:
                log("[mail] 粘贴校验：占位已消失 → 当作写进去了")
                return True
            log("[mail] 粘贴校验 %r → 没看到" % text[:2])
        return False
    except Exception as exc:  # noqa: BLE001
        log("[mail] 填写失败：%s" % exc)
        return False


def sv_mail_editor_open(rect) -> bool:
    """在「回应星念」编辑页吗（占位「请写下您的回应」或「已回应！寄出」按钮）。"""
    try:
        return bool(sv_find_text(rect, "请写下您的回应", (0.40, 0.15, 1.0, 0.92))
                    or sv_find_text(rect, "已回应", (0.45, 0.70, 1.0, 0.98)))
    except Exception:  # noqa: BLE001
        return False


def sv_wait_mail_editor(rect, timeout: float = 4.0, log=print) -> bool:
    """等回应编辑页真正出来（以前点完「回应星念」边转场边粘贴，会贴到空处）。"""
    t0 = time.time()
    while time.time() - t0 < timeout:
        if sv_mail_editor_open(rect):
            return True
        time.sleep(0.4)
    log("[mail] 等回应编辑页超时（%.1fs）" % timeout)
    return False


def sv_mail_close_editor(rect, log=print) -> bool:
    """离开/收起回应编辑页（最多 Esc 三次）；失败时不至于把后面写星念卡死。"""
    for _ in range(3):
        try:
            if not sv_mail_editor_open(rect):
                return True
        except Exception:  # noqa: BLE001
            pass
        hotkey(["esc"], scan=True)
        time.sleep(0.9)
    try:
        return not sv_mail_editor_open(rect)
    except Exception:  # noqa: BLE001
        return False


def sv_mail_my_open(rect, log=print) -> bool:
    """从寄念柜主界面点「我的星念」（右下角，带红点）。"""
    w = rect[2] - rect[0]
    h = rect[3] - rect[1]
    if not sv_click_text(rect, "我的星念", (0.72, 0.80, 1.0, 1.0), log=log):
        log("[mail] OCR 没认出我的星念，按坐标点")
        click_at(rect[0] + int(w * 0.93), rect[1] + int(h * 0.90))
    time.sleep(1.8)
    return True


def sv_mail_my_first(rect, log=print) -> bool:
    """在「我的星念」列表里点第一张星念卡（有红点的排在最上面）。"""
    w = rect[2] - rect[0]
    h = rect[3] - rect[1]
    click_at(rect[0] + int(w * 0.80), rect[1] + int(h * 0.32))
    time.sleep(1.8)
    return True


def sv_mail_in_my_list(rect) -> bool:
    """在不在「我的星念」列表页（标题/「每个星念都将保留7天」）。"""
    try:
        return bool(sv_find_text(rect, "我的星念", (0.58, 0.06, 0.95, 0.26))
                    or sv_find_text(rect, "每个星念", (0.58, 0.10, 0.98, 0.30))
                    or sv_find_text(rect, "保留7天", (0.58, 0.10, 0.98, 0.30)))
    except Exception:  # noqa: BLE001
        return False


def sv_mail_my_back(rect, log=print) -> bool:
    """从星念详情页 Esc 回「我的星念」列表；如果退过头回主界面就重新点开。"""
    for _ in range(2):
        hotkey(["esc"], scan=True)
        time.sleep(1.1)
        if sv_mail_in_my_list(rect):
            return True
        try:
            if sv_find_text(rect, "阅收星念", (0.55, 0.22, 1.0, 0.52)):
                sv_mail_my_open(rect, log=log)
                time.sleep(1.2)
                if sv_mail_in_my_list(rect):
                    return True
        except Exception:  # noqa: BLE001
            pass
    log("[mail] 回不到我的星念列表")
    return False


def sv_mail_red_find(rect, skip=None):
    """在「我的星念」列表里找红色的「N」角标，返回客户区坐标 (x,y) 或 None。skip 里的点跳过。"""
    try:
        # 2026-12-16 老大报「只有一个新的，她看完还去点别的」：
        # 原来扫描区域从 0.62 开始，把左边桌子背景上的红色摆件也当成红点
        # （_diag\mail_my_list.png 上实测会误报 (1193,422)/(1193,464)/(1193,506) 三个），
        # 结果多开两张卡。卡片列在 x≥0.70，把左界收到 0.70 就不会扫到桌面红物。
        box = (0.70, 0.08, 1.0, 0.92)
        img = crop_game(_win_frac(rect, *box))
        if img is None:
            return None
        img = img.convert("RGB")
        w, h = img.size
        ox = int(box[0] * (rect[2] - rect[0]))
        oy = int(box[1] * (rect[3] - rect[1]))
        clusters = []
        for y in range(0, h, 3):
            for x in range(0, w, 3):
                r, g, b = img.getpixel((x, y))
                if not (r > 195 and 45 < g < 135 and b < 100 and (r - g) > 85):
                    continue
                # 徽章是小圆点：18x18 里红像素要够多，排除杂色
                cnt = 0
                for dy in range(-9, 10, 2):
                    for dx in range(-9, 10, 2):
                        xx, yy = x + dx, y + dy
                        if 0 <= xx < w and 0 <= yy < h:
                            r2, g2, b2 = img.getpixel((xx, yy))
                            if r2 > 195 and 45 < g2 < 135 and b2 < 100 and (r2 - g2) > 85:
                                cnt += 1
                if cnt >= 18:
                    bx, by = ox + x, oy + y
                    if any(abs(bx - c[0]) < 40 and abs(by - c[1]) < 40 for c in clusters):
                        continue
                    clusters.append((bx, by))
        skip_pts = list(skip or [])
        cands = [c for c in clusters
                 if not any(abs(c[0] - s[0]) < 55 and abs(c[1] - s[1]) < 55 for s in skip_pts)]
        if not cands:
            return None
        return max(cands, key=lambda p: p[1])    # 最下面那个（老的回复在下面）
    except Exception:  # noqa: BLE001
        return None


def sv_mail_red_click(rect, log=print, skip=None) -> bool:
    """「我的星念」列表里找红色「N」角标（卡片右上角），点**那张卡片**打开它。"""
    try:
        found = sv_mail_red_find(rect, skip=skip)
        if not found:
            log("[mail] 列表里没找到红点")
            return False
        bx, by = found
        w = rect[2] - rect[0]
        h = rect[3] - rect[1]
        ox = int(0.70 * w)
        oy = int(0.08 * h)
        cw = int(0.30 * w)      # 红点扫描区域的宽/高（按裁剪图算偏移，扫描框从 0.70 起）
        ch = int(0.84 * h)
        lx, ly = bx - ox, by - oy
        # 红点在卡片右上角：点卡片身上（dot 靠左缘就点右边，否则点左下）
        if lx < 0.12 * cw:
            tx = lx + int(cw * 0.16)
        else:
            tx = max(10, lx - int(cw * 0.10))
        ty = min(ch - 10, ly + int(ch * 0.10))
        cx = rect[0] + ox + tx
        cy = rect[1] + oy + ty
        log("[mail] 红点@(%d,%d) → 点卡片(%d,%d)" % (bx, by, ox + tx, oy + ty))
        click_at(cx, cy)
        time.sleep(1.8)
        return True
    except Exception as exc:  # noqa: BLE001
        log("[mail] 找红点失败：%s" % exc)
        return False


def sv_mail_my_read_next(rect, log=print, skip=None, max_scrolls=40, details=None):
    """在我的星念列表找红点并打开下一张；当前屏没有就往下滚（老回复在下面）。

    返回点开的红点客户区坐标 (x,y)；没有更多红点返回 None。
    2026-12-26 修漏读：skip 原先记的是「上一屏的屏幕坐标」，往下滚以后仍拿旧坐标排除，
    新滚上来的红点只要落在之前点过的位置附近(±55px)就被当成已读跳过——老大这轮因此漏了2张。
    skip 现在由调用方传同一个 list；**一旦列表真的滚动，就清空上一屏坐标**（滚后是另一批卡）。
    滚动查找上限也从8放到40并明确写日志，避免卡数多/下方隔几张才有红点时误报没有更多。
    """
    # 调用方给 list 时直接改它，滚动后清空才能把「上屏已读坐标」同步到调用方。
    skip_pts = skip if isinstance(skip, list) else list(skip or [])
    def _done(complete: bool, reason: str) -> None:
        # 返回值仍兼容旧的「坐标或 None」；details 让调用方分清「真的到底」和「没确认/到上限」，
        # 不再把后者错说成『没有更多红点了』。
        if details is not None:
            details.clear(); details.update({"complete": bool(complete), "reason": reason})

    for scroll_try in range(max(1, int(max_scrolls))):
        found = sv_mail_red_find(rect, skip=skip_pts)
        if found:
            if not sv_mail_red_click(rect, log=log, skip=skip_pts):
                log("[mail] 红点找到了但没点开：%s，先停，不误报读完" % (found,))
                _done(False, "click_failed"); return None
            _done(True, "found"); return found
        # 当前屏没有「本轮未处理」的红点 → 向下滚动找下面的卡
        try:
            if not sv_focus_game(rect, log=log):
                log("[mail] 滚动我的星念前 game 焦点没抢到，先停")
                _done(False, "no_focus"); return None
            w = rect[2] - rect[0]
            h = rect[3] - rect[1]
            before = _sv_frame_sig(rect)
            okwheel = mouse_wheel(-4, rect[0] + int(w * 0.78), rect[1] + int(h * 0.5))
            if not okwheel:
                log("[mail] 滚动我的星念：滚轮输入没发出去，先停")
                _done(False, "wheel_failed"); return None
            time.sleep(1.1)
            after = _sv_frame_sig(rect)
            if before is None or after is None or len(before) != len(after):
                log("[mail] 滚动我的星念后读不到稳定画面（截图失败），先停")
                _done(False, "frame_unreadable"); return None
            # 2026-12-26 实测：精确相等会把底部的微小呼吸/高光动画当「还在滚」，40次全空转。
            # 32x18 灰度平均差≤1.5 视为这格没滚动（真滚一张卡的差远大于此）。
            delta = sum(abs(int(a) - int(b)) for a, b in zip(before, after)) / float(len(before))
            if delta <= 1.5:
                log("[mail] 我的星念已经滚到底了，没有更多红点（找过%d次，画面差=%.2f）" % (scroll_try + 1, delta))
                _done(True, "bottom"); return None
            log("[mail] 我的星念向下滚了一格（画面差=%.2f）" % delta)
            if skip_pts:
                log("[mail] 列表向下滚了：清掉上一屏%d个已读红点坐标，继续找新滚上来的红点" % len(skip_pts))
                skip_pts.clear()
        except Exception as exc:  # noqa: BLE001
            log("[mail] 滚动我的星念失败：%s" % exc)
            _done(False, "exception"); return None
    log("[mail] 我的星念滚动查找到上限%d次，仍没到底——先停下回报，不当作没有更多" % int(max_scrolls))
    _done(False, "max_scrolls"); return None


def sv_order_menu_pixels(rect) -> bool:
    """点单菜单开着吗（不 OCR，纯像素：底部「下单」深色药丸 + 下面一排选项药丸）。"""
    try:
        full = crop_game(_win_frac(rect, 0.0, 0.0, 1.0, 1.0))
        if full is None:
            return False
        full = full.convert("RGB")
        fw, fh = full.size

        def dark(fx, fy):
            r, g, b = full.getpixel((int(fw * fx), int(fh * fy)))
            return r < 100 and g < 100 and b < 100

        return (dark(0.75, 0.835) and dark(0.79, 0.835) and dark(0.72, 0.72))
    except Exception:  # noqa: BLE001
        return False


def sv_mail_main_pixels(rect) -> bool:
    """寄念柜主界面：右下两个金色徽章的外圈色（阅收/寄写）。纯像素，快且不怕 OCR 飘。"""
    try:
        full = crop_game(_win_frac(rect, 0.0, 0.0, 1.0, 1.0))
        if full is None:
            return False
        full = full.convert("RGB")
        fw, fh = full.size

        def gold(fx, fy):
            r, g, b = full.getpixel((int(fw * fx), int(fh * fy)))
            return abs(r - 203) < 30 and abs(g - 187) < 30 and abs(b - 133) < 40

        return gold(0.79, 0.32) and gold(0.69, 0.62)
    except Exception:  # noqa: BLE001
        return False


def sv_mail_state(rect) -> str:
    """看画面判断当前在哪一步：world / main / reading / writing / mystars / done / order。"""
    try:
        if sv_mail_all_done(rect):
            return "done"
        if sv_mail_main_pixels(rect):
            return "main"
    except Exception:  # noqa: BLE001
        pass
    checks = (
        ("reply_editor", ("请写下您的回应", "已回应！寄出")),
        ("writing", ("确认寄出", "最多可写")),
        ("reading", ("回应星念",)),
        ("done", ("今日星念已全部回应", "已全部回应")),
        ("order", ("下单", "请选择您的咖啡")),
        ("main", ("阅收星念", "寄写星念")),
        ("world", ("打开寄念柜",)),
        ("mystars", ("我的星念",)),
    )
    for name, words in checks:
        for w in words:
            try:
                if sv_find_text(rect, w):
                    return name
            except Exception:  # noqa: BLE001
                pass
    return "unknown"


def sv_mail_ensure(rect, wanted: str, log=print) -> bool:
    """根据画面把状态拉回想要的步骤（最多试两轮），失败才返回 False。"""
    for _ in range(2):
        st = sv_mail_state(rect)
        if st == wanted:
            return True
        log("[mail] 当前状态=%s，想回到 %s" % (st, wanted))
        if st == "world":
            sv_mail_enter(rect, log=log)
        elif st in ("unknown",):
            sv_mail_enter(rect, log=log)
        elif st == "order":
            sv_mail_enter(rect, log=log)   # 先按 F/点提示，点单菜单由 _ensure_no_order_menu 处理
        elif st in ("mystars",):
            sv_mail_exit_my(rect, log=log)
        elif st in ("reading", "writing", "done", "reply_editor"):
            hotkey(["esc"], scan=True)
            time.sleep(1.2)
        elif st == "main":
            # 在主界面但想要别的（reading/writing）：由调用方点按钮
            return False
        time.sleep(0.6)
    st = sv_mail_state(rect)
    log("[mail] 拉状态结束，当前=%s（目标 %s）" % (st, wanted))
    return st == wanted


def sv_mail_goto_main(rect, log=print) -> bool:
    """不管现在在寄念柜哪一页（我的星念列表/详情/阅读页/写作页/全部回应页/世界），回到主界面。"""
    def _main() -> bool:
        try:
            return bool(sv_mail_main_pixels(rect)
                        or sv_find_text(rect, "阅收星念", (0.55, 0.22, 1.0, 0.52))
                        or sv_find_text(rect, "寄写星念", (0.55, 0.30, 1.0, 0.65)))
        except Exception:  # noqa: BLE001
            return False

    for _ in range(6):
        if _main():
            return True
        hotkey(["esc"], scan=True)
        time.sleep(1.1)
        if _main():
            return True
        # Esc 退到世界的话，画面里会有「打开寄念柜」提示
        try:
            if sv_find_text(rect, "打开寄念柜", (0.40, 0.40, 0.98, 0.90)):
                sv_mail_enter(rect, log=log)
                time.sleep(0.6)
                if _main():
                    return True
        except Exception:  # noqa: BLE001
            pass
    sv_mail_enter(rect, log=log)
    time.sleep(0.6)
    return _main()


def sv_mail_enter(rect, log=print) -> bool:
    """确保寄念柜界面开着：不在就按 F 打开（老大 2026-12-14：Esc 按多了会退出去）。"""
    def _in() -> bool:
        try:
            if sv_mail_main_pixels(rect):
                return True
            return bool(sv_find_text(rect, "阅收星念", (0.55, 0.22, 1.0, 0.52))
                        or sv_find_text(rect, "寄写星念", (0.55, 0.30, 1.0, 0.65))
                        or sv_find_text(rect, "回应星念", (0.30, 0.66, 1.0, 0.96)))
        except Exception:  # noqa: BLE001
            return False
    if _in():
        return True
    log("[mail] 不在寄念柜界面，按 F 打开")
    hotkey(["f"], scan=True)
    time.sleep(2.2)
    if _in():
        return True
    # 点画面中间的「打开寄念柜」提示
    pt = sv_find_text(rect, "打开寄念柜", (0.45, 0.45, 0.98, 0.85))
    if pt:
        click_at(rect[0] + pt[0], rect[1] + pt[1])
        time.sleep(1.8)
    return _in()


def sv_mail_exit_my(rect, log=print) -> bool:
    """从「我的星念」退回寄念柜主界面：最多 Esc 两次，退回主界面就停，别多按。

    主界面用**金徽章像素**判（OCR 有时候认不出「阅收星念」→ 多按一下 Esc 就退到世界了）。
    """
    def _main() -> bool:
        try:
            return bool(sv_mail_main_pixels(rect)
                        or sv_find_text(rect, "阅收星念", (0.55, 0.22, 1.0, 0.52))
                        or sv_find_text(rect, "寄写星念", (0.55, 0.30, 1.0, 0.65)))
        except Exception:  # noqa: BLE001
            return False

    for _ in range(2):
        if _main():
            return True
        hotkey(["esc"], scan=True)
        time.sleep(1.1)
    if _main():
        return True
    return sv_mail_enter(rect, log=log)


def sv_mail_my_new_score(rect) -> int:
    """「我的星念」金色回复卡右上角的「新」标暗像素计数（没有标≈0~5，有标≈296）。

    2026-12-19 老大再次指出：右上角写「新」的才是新回复，同一张星念可以有好几条。
    旧框 (0.84,0.16)-(0.94,0.28) 太靠右，把卡片右缘外的深色背景也算进来（每页都 1600+），
    所以它把旧回复也全当「新」。新框只圈**卡面右上角那块**（1680..1730 × 215..260@1920×1080），
    实测挖到的 my_walk 四页：无「新」3页=2/2/2，有「新」1页=296，完全分开。
    """
    try:
        img = crop_game(_win_frac(rect, 0.875, 0.199, 0.901, 0.241))
        if img is None:
            return -1
        im = img.convert("RGB")
        w, h = im.size
        dark = 0
        for y in range(h):
            for x in range(w):
                r, g, b = im.getpixel((x, y))
                # 「新」= 亮黄字 + 深色描边；只看描边暗像素
                if r < 125 and g < 115 and b < 100:
                    dark += 1
        return int(dark)
    except Exception:  # noqa: BLE001
        return -1


def sv_mail_my_has_new(rect) -> bool:
    """「我的星念」详情右侧的金色回复卡右上角有没有「新」标（= 这条是未读新回复）。"""
    return sv_mail_my_new_score(rect) >= 80


def sv_mail_my_older_click(rect, log=print) -> bool:
    """详情页左缘凹口里的白色左箭头 → 上一条更旧的回复。有就点一下并返回 True。

    2026-12-18：要看完同一条星念的所有新回复，得先从最右一路向左走到最旧，再向右读回来。
    """
    try:
        img = crop_game(_win_frac(rect, 0.660, 0.485, 0.680, 0.535))
        if img is None:
            return False
        im = img.convert("RGB")
        w, h = im.size
        white = 0
        for y in range(0, h, 2):
            for x in range(0, w, 2):
                r, g, b = im.getpixel((x, y))
                if r > 225 and g > 215 and b > 180:
                    white += 1
        if white < 25:
            return False
        log("[mail] 点左箭头看更旧一条")
        click_at(rect[0] + int((rect[2] - rect[0]) * 0.662),
                 rect[1] + int((rect[3] - rect[1]) * 0.505))
        time.sleep(1.4)
        return True
    except Exception:  # noqa: BLE001
        return False


def sv_mail_my_newer_click(rect, log=print) -> bool:
    """星念详情页右缘的深色圆箭头（图二）→ 切到更新的回复。有就点并返回 True。

    多个回复时详情页先显示一条旧的，右边有这条箭头；点到没有这条箭头 = 已经是最新的了。
    左缘折叠处那个箭头是「更旧的回复」，这里不点它。
    """
    try:
        # 2026-12-19：旧框 (0.86,0.42)-(0.94,0.58) 把卡片右侧的深色背景也算成「箭头」，
        # 每到最右边仍一直点（实测空点 17 次、每张星念拖 60 秒）。新框只圈深色圆箭头本身：
        # my_walk 四页实测暗点 [416,440,440,4]（前三页有右箭头，最右一页没有）。
        img = crop_game(_win_frac(rect, 0.875, 0.444, 0.922, 0.556))
        if img is None:
            return False
        im = img.convert("RGB")
        w, h = im.size
        dark = 0
        for y in range(0, h, 3):
            for x in range(0, w, 3):
                r, g, b = im.getpixel((x, y))
                if r < 95 and g < 90 and b < 85:
                    dark += 1
        total = max(1, ((w + 2)//3) * ((h + 2)//3))
        try:
            dbg = Path(__file__).resolve().parent / "_diag" / "mail_arrow_last.png"
            im.save(str(dbg))
        except Exception:  # noqa: BLE001
            pass
        log("[mail] 右箭头检测：dark=%d/%d(%.1f%%,阈值60) crop=%dx%d → %s" %
            (dark, total, 100.0 * dark / total, w, h, "有，点下一页" if dark >= 60 else "无，最右"))
        if dark < 60:
            return False
        click_at(rect[0] + int((rect[2] - rect[0]) * 0.896),
                 rect[1] + int((rect[3] - rect[1]) * 0.50))
        time.sleep(1.6)
        return True
    except Exception:  # noqa: BLE001
        return False


def sv_mail_total_flowers(rect):
    """读寄念柜主界面左下角「获得点赞花笺 N」的 N。"""
    import re as _re
    for box, sc_ in (((0.04, 0.82, 0.18, 0.98), 2), ((0.02, 0.78, 0.35, 1.0), 4)):
        try:
            rows = _lp_rows(rect, box, sc_) or []
            text = "".join(str(r[0] or "") for r in rows)
            m = _re.findall(r"\d+", text)
            if m:
                return int(m[-1])
        except Exception:  # noqa: BLE001
            pass
    return None


def sv_mail_has_red(rect) -> bool:
    """右下角「我的星念」按钮上有没有红色「1」角标（有=有新回复）。"""
    try:
        box = (0.86, 0.82, 1.0, 0.99)
        img = crop_game(_win_frac(rect, *box))
        if img is None:
            return False
        img = img.convert("RGB")
        w, h = img.size
        cnt = 0
        for y in range(0, h, 2):
            for x in range(0, w, 2):
                r, g, b = img.getpixel((x, y))
                if r > 195 and 45 < g < 135 and b < 100 and (r - g) > 85:
                    cnt += 1
        if cnt >= 8:
            return True
    except Exception:  # noqa: BLE001
        pass
    return False


def sv_mail_flower(rect, log=print) -> bool:
    """点右下角的花，给回复她的人送点赞花笺。"""
    w = rect[2] - rect[0]
    h = rect[3] - rect[1]
    # 送花键是**右下角那束花**（不是书页上的心形收藏键！）
    click_at(rect[0] + int(w * 0.949), rect[1] + int(h * 0.764))
    time.sleep(2.2)
    ok = False
    for _ in range(2):
        try:
            ok = bool(sv_find_text(rect, "已送出", (0.70, 0.80, 1.0, 1.0)))
        except Exception:  # noqa: BLE001
            ok = False
        if ok:
            break
        time.sleep(1.0)
    log("[mail] 送花%s" % ("成功" if ok else "点了，没看到已送出"))
    return ok


def sv_mail_reply(rect, text, log=print) -> bool:
    """寄念柜「回应星念」：填好回应 → 点「已回应！寄出！」。

    2026-12-13 老大给的流程（图八/九/十）：回应框占位是「请写下您的回应。」，
    粘成功后占位变成正文；右下按钮是「已回应！寄出！」。板上字数上限 20（1/20）。
    """
    try:
        if not sv_mail_fill(rect, text, log=log):
            return False
        w = rect[2] - rect[0]
        h = rect[3] - rect[1]
        # 粘好先停几秒，让老大看清她回了什么再寄（老大 2026-12-13）
        log("[mail] 等她看完再寄（停 4 秒）")
        time.sleep(4.0)
        # 先点一下「回应」标题那块（中性），让输入框失焦/提交，再点寄出——
        # 老大 2026-12-13 说上一封「没写内容就寄出了」：粘完直接点寄出，字还没提交。
        click_at(rect[0] + int(w * 0.78), rect[1] + int(h * 0.15))
        time.sleep(0.5)
        # 点「已回应！寄出！」
        ok = sv_click_text(rect, "寄出", (0.50, 0.76, 1.0, 0.96), log=log)
        if not ok:
            ok = sv_click_text(rect, "已回应", (0.50, 0.76, 1.0, 0.96), log=log)
        if not ok:
            log("[mail] OCR 没认出寄出，按坐标点")
            click_at(rect[0] + int(w * 0.79), rect[1] + int(h * 0.85))
            ok = True
        if not ok:
            return False
        # 2026-12-18：点下去了 ≠ 发出去了。回复里有违禁词时游戏会拦下，编辑页还留着。
        # 只有确认离开编辑页（翻到下一封 / 全部回应 / 主界面）才算寄出成功；
        # 失败不能返回 True，否则调用方会把它算成「已经回了一封」。
        t0 = time.time()
        while time.time() - t0 < 7.0:
            time.sleep(0.7)
            try:
                if not sv_mail_editor_open(rect):
                    return True
            except Exception:  # noqa: BLE001
                pass
        log("[mail] 点了寄出但还停在编辑页：这封没发出去（可能含违禁词）")
        return False
    except Exception as exc:  # noqa: BLE001
        log("[mail] 回应失败：%s" % exc)
        return False


def sv_find_text(rect, word, region=(0.0, 0.0, 1.0, 1.0), scale: int = 2):
    """在客户区某块里 OCR，找包含 word 的那行，返回**客户区坐标** (x, y)；找不到 None。"""
    if not rect:
        return None
    try:
        box = _win_frac(rect, *region)
        rows = _lp_rows(rect, region, scale)
        if not rows:
            return None
        ox = box[0] - rect[0]
        oy = box[1] - rect[1]
        for r in rows:
            text = str(r[0] or "").replace(" ", "")
            if word in text:
                x, y, w, h = float(r[1]), float(r[2]), float(r[3]), float(r[4])
                return int(ox + x + w / 2), int(oy + y + h / 2)
    except Exception:  # noqa: BLE001
        return None
    return None


def sv_click_text(rect, word, region=(0.0, 0.0, 1.0, 1.0), log=print) -> bool:
    """找到文字就点它（客户区坐标）。点之前先把游戏拎前台，**切不过去就不点**（免得点到别的窗口）。"""
    if not sv_focus_game(rect, log=log):
        log("[mail] 游戏没在前台，先不点「%s」" % word)
        return False
    pt = sv_find_text(rect, word, region)
    if not pt:
        log("没找到「%s」" % word)
        return False
    log("点「%s」@客户区(%d,%d)" % (word, pt[0], pt[1]))
    click_at(rect[0] + pt[0], rect[1] + pt[1])
    return True


def sv_on_order_menu(rect) -> bool:
    """在不在「请选择您的咖啡 / 下单」那个点单界面。

    只跑**一次** OCR：把右边整块认一遍，看有没有「下单 / 请选择您的咖啡 / 无糖」。
    （以前分区域认好几次，一次要好几秒；在聊天循环里每轮都查太慢。）
    """
    if not rect:
        return False
    try:
        rows = _lp_rows(rect, SV_ORDER_BOX, 2) or []
        text = "".join(str(r[0] or "") for r in rows).replace(" ", "")
        return any(w in text for w in ("下单", "请选择您的咖啡", "无糖", "半糖"))
    except Exception:  # noqa: BLE001
        return False


def sv_is_order(text) -> bool:
    """这句话是不是**明确在点单**（不点/退掉那类不算）。"""
    t = str(text or "")
    if any(w in t for w in SV_NOT_ORDER):
        return False
    return any(w in t for w in SV_ORDER_WORDS)


def sv_world_input_text_px(rect) -> int:
    """世界聊天条输入框里的**白字**像素数：空框≈0，粘进去字以后会涨。

    比 OCR 快得多（不用开子进程），用来在「粘贴→发送」的 0.7~1.5 秒里做个校验。
    """
    if not rect:
        return 0
    try:
        im = crop_game(_win_frac(rect, *SV_CHAT_BOX))
        if im is None:
            return 0
        px = im.load()
        w, h = im.size
        n = 0
        for y in range(int(h * 0.20), int(h * 0.80)):
            for x in range(int(w * 0.22), int(w * 0.62)):
                r, g, b = px[x, y]
                if r > 225 and g > 222 and b > 215:
                    n += 1
        return n
    except Exception:  # noqa: BLE001
        return 0


def sv_input_has(rect, expect, log=print) -> bool:
    """聊天输入条里有没有这几个字（判断粘贴到底进没进去）。"""
    if not rect or not expect:
        return False
    want = str(expect)[:4].replace(" ", "")
    try:
        box = SV_PANEL_INPUT_BOX if sv_hist_panel_visible(rect) else SV_CHAT_BOX
        rows = _lp_rows(rect, box, 2) or []
        got = "".join(str(r[0] or "") for r in rows).replace(" ", "")
        return want in got
    except Exception:  # noqa: BLE001
        return False


def sv_panel_input_text_px(rect) -> int:
    """面板输入条里「亮色文字」的像素数：空框 ≈ 0，粘进去字以后会涨上来。

    面板的占位提示在**聚焦时会消失**（真机截图踩过），所以不能靠占位判断空不空；
    这里直接数输入框里有没有白字。
    """
    if not rect:
        return 0
    try:
        im = crop_game(_win_frac(rect, *SV_PANEL_INPUT_BOX))
        if im is None:
            return 0
        px = im.load()
        w, h = im.size
        n = 0
        for y in range(int(h * 0.30), int(h * 0.78)):
            for x in range(int(w * 0.18), int(w * 0.66)):
                r, g, b = px[x, y]
                # 只数**白字**：面板底色是 (230,229,207)，b 只有 207，卡 b>218 就排掉了
                if r > 225 and g > 222 and b > 218:
                    n += 1
        return n
    except Exception:  # noqa: BLE001
        return 0


def sv_input_empty(rect) -> bool:
    """输入框是不是空的。

    世界聊天条：占位提示「输入聊天信息，将对所有人可见」还在 = 空的；
    聊天记录面板：占位提示聚焦时会消失，改成数输入框里的白字（≈0 = 空的）。
    """
    try:
        if sv_hist_panel_visible(rect):
            return sv_panel_input_text_px(rect) < 20
        return sv_chat_open(rect)
    except Exception:  # noqa: BLE001
        return True


def sv_chat_say(rect, text, log=print, retries: int = 3):
    """点输入条 → 清空 → 粘贴 → 确认字进去了 → 随机延迟 → 回车发送。

    2026-12-13 真机踩的两个坑（老大补的）：
      * 聊天记录面板用 Esc 关掉以后，底下那条聊天条**还在但不聚焦**，直接 Ctrl+V 一个字都进不去，
        回车只弹「不可发送空白聊天内容」；老大说「要按一下回车才会进聊天框」→
        粘贴没进字时，按一下回车再粘一次。
      * 粘贴前先 Ctrl+A + 退格清一下，免得上一句没发出去留在里面、两句粘在一起。
    """
    import random
    try:
        text = str(text or "").strip()
        if not text:
            return False, "没话可说"
        if sv_is_order(text):
            fixed = sv_fix_order(text)
            log("[sv] 这句像点单，改成聊天向：%s → %s" % (text, fixed))
            text = fixed
        if len(text) > 90:
            text = text[:90]
            log("[sv] 话太长，截到 90 字：%s" % text)
        # 先把游戏拉到前台：不然 Ctrl+V / 回车全打到编辑器上了（真机踩过：字没进聊天框）
        if not sv_focus_game(rect, log=log):
            return False, "游戏不在前台，没敢发"
        # 老大定的规矩：聊天记录面板只用来**读**；要发话就 Esc 退回正常聊天界面再输入
        # （面板自己的输入框不好粘，而且她站在面板上会挡住点击）
        try:
            if sv_hist_panel_visible(rect):
                log("[sv] 先 Esc 退回聊天界面")
                hotkey(["esc"], scan=True)
                time.sleep(0.8)
        except Exception:  # noqa: BLE001
            pass
        if not sv_chat_open(rect):
            if not sv_chat_ensure_open(rect, log=log):
                return False, "聊天条没开"
        cx = int(rect[0] + (rect[2] - rect[0]) * 0.50)
        cy = int(rect[1] + (rect[3] - rect[1]) * 0.93)
        ok_in = False
        for attempt in range(max(1, int(retries))):
            if not sv_focus_game(rect, log=log):
                return False, "游戏不在前台，没敢发"
            # 点一下输入条：面板关掉后它可能没聚焦
            click_at(cx, cy)
            time.sleep(0.3)
            # 清空输入框（上一句没发出去时别叠在一起）
            hotkey(["ctrl", "a"], scan=True)
            time.sleep(0.1)
            hotkey(["backspace"], scan=True)
            time.sleep(0.15)
            if not set_clipboard_text(text):
                return False, "剪贴板写不进去"
            time.sleep(0.15)
            hotkey(["ctrl", "v"], scan=True)
            t_paste = time.time()
            time.sleep(0.35)
            # 先数白字（快，不开 OCR）；实在没有再看占位提示/认字
            npx = sv_world_input_text_px(rect)
            ok_in = npx > 25
            if not ok_in:
                ok_in = (not sv_input_empty(rect)) or sv_input_has(rect, text, log=log)
            if ok_in:
                break
            log("[sv] 第 %d 次粘贴没进输入条，按一下回车再试" % (attempt + 1))
            hotkey(["enter"], scan=True)      # 老大说的：回车一下才进输入状态
            time.sleep(0.6)
            if not sv_chat_open(rect):
                sv_chat_ensure_open(rect, log=log)
        if not ok_in:
            return False, "字没进聊天框（不按回车，免得弹空白提示）"
        if not sv_focus_game(rect, log=log):
            return False, "游戏跑到后台了，这句先不发"
        # 老大定的：粘贴完 **0.7~1.5 秒**再回车，别粘贴完秒发（防封/看着像人）
        target = random.uniform(0.7, 1.5)
        remain = target - (time.time() - t_paste)
        if remain > 0:
            time.sleep(remain)
        hotkey(["enter"], scan=True)
        log("[sv] 说了：%s（粘贴后 %.2fs 回车）" % (text, time.time() - t_paste))
        return True, text
    except Exception as exc:  # noqa: BLE001
        return False, "说话出错：%s" % exc


def sv_close(rect, log=print):
    """关掉唤舟页：右上角那个 ✕。"""
    if not rect:
        return False, "没找到游戏窗口"
    x = int(rect[0] + (rect[2] - rect[0]) * 0.866)
    y = int(rect[1] + (rect[3] - rect[1]) * 0.045)
    log("[sv] 关页面 → 点 ✕ (%d,%d)" % (x, y))
    return True, {"x": x, "y": y, "label": "关闭", "hwnd": find_game_window()}


def lp_pull_target(rect, times=10, log=print):
    """算「观测十次 / 观测一次」该点哪儿（真正点交回主线程，她跑过去点）。

    ⚠ 别用 OCR 的文字框：实测它给的坐标 x 偏 90、y 偏 32（点过两次空）。
    按颜色找：金色 = 观测十次，近白 = 观测一次；找不到再按实机比例兜底。
    """
    if not rect:
        return False, "没找到游戏窗口"
    if not lp_on_gacha(rect):
        return False, "现在不在观测界面（先说「打开抽卡界面」）"
    try:
        n = int(times)
    except Exception:  # noqa: BLE001
        n = 1
    box = (0.60, 0.84, 1.0, 1.0)
    if n >= 10:
        hit = _lp_btn_blob(rect, box, "gold", log=log)
        label = "观测十次"
        fx, fy = 0.909, 0.915
    else:
        hit = _lp_btn_blob(rect, box, "white", log=log)
        label = "观测一次"
        fx, fy = 0.749, 0.915
    if hit:
        return True, {"x": int(hit[0]), "y": int(hit[1]), "label": label,
                      "hwnd": find_game_window()}
    # 兜底比例：按真机量的 1920x1080 客户区（十次 1768/1252、一次 1534/1252）
    x = int(rect[0] + (rect[2] - rect[0]) * fx)
    y = int(rect[1] + (rect[3] - rect[1]) * fy)
    log("[lp] 没扫到按钮，按比例点「%s」(%d,%d)" % (label, x, y))
    return True, {"x": x, "y": y, "label": label, "hwnd": find_game_window()}


def lp_close_page(rect, log=print):
    """关掉观测页：这游戏没有右上角 ✕（找 ✕ 会点到花纹），一律 ESC 扫描码。"""
    hotkey(["esc"], scan=True)
    time.sleep(0.5)
    return True, {"done": True, "msg": "按 ESC 退了"}


# ---------------- 原神卡池切换 ----------------
GI_BANNERS = {
    "role": ("角色活动祈愿", "角色祈愿", "获取概率提升"),
    "weapon": ("武器活动祈愿", "神铸赋形", "武器祈愿"),
    "mix": ("集录祈愿", "炎天铸名", "定轨目标"),
    "standard": ("常驻祈愿", "奔行世间"),
}
GI_BANNER_CN = {"role": "角色池", "weapon": "武器池", "mix": "集录（混）池", "standard": "常驻池"}


# 顶部卡池那排：从左往右五个格子的中心（客户区比例，1920x1080 量的）
GI_TAB_X = (0.307, 0.406, 0.504, 0.602, 0.664)
GI_TAB_Y = 0.035


def gi_tab_point(rect, index=1):
    """第 N 个卡池格子的坐标（从左往右数，1 开始）。"""
    try:
        n = int(index)
    except Exception:  # noqa: BLE001
        n = 1
    n = max(1, min(n, len(GI_TAB_X)))
    x = int(rect[0] + (rect[2] - rect[0]) * GI_TAB_X[n - 1])
    y = int(rect[1] + (rect[3] - rect[1]) * GI_TAB_Y)
    return x, y


def sc_ocr_rows(img):
    """对一张 PIL 图跑 OCR，返回行（给需要自己处理图像的地方用）。"""
    try:
        return ocr_rows_in_image(img)
    except Exception:  # noqa: BLE001
        return []


def gi_banner_text(rect) -> str:
    """把卡池卡片上的字读出来（找角色名用）。

    实测（2026-11-25 00:4x）：角色名「莉奈娅」压在卡片下半那块深色条上，
    比例 **(0.48, 0.57) ~ (0.68, 0.67)**，_ocr_passes 的**第 2 档**能读出「莉奈娅」
    （常被认成「莉柰娅」——拼音一样，_name_hit 能对上）。
    所以：**每一档的结果都要收**，不能只取一遍。
    """
    parts = []
    for box in ((0.48, 0.57, 0.68, 0.67), (0.08, 0.18, 0.92, 0.86)):
        try:
            crop = crop_game(_win_frac(rect, *box))
        except Exception:  # noqa: BLE001
            crop = None
        if crop is None:
            continue
        for rows in _ocr_passes(crop):
            for r in rows or []:
                t = str(r[0] or "").replace(" ", "")
                if t and t not in parts:
                    parts.append(t)
    return "".join(parts)


def gi_goto_tab(rect, index=1, log=print):
    """走到**从左往右第 N 个卡池**（老大 2026-11-25 03:1x 说慢，这里只认小标签、往左用 Q）。

    小标签 0.4 秒一次；以前这里会调 `gi_current_banner()`，标签认不出就退回**整屏 OCR**
    （一次 2~4 秒），一来一回就慢成十几秒。
    """
    try:
        n = max(1, int(index))
    except Exception:  # noqa: BLE001
        n = 1
    t0 = time.time()

    def chip():
        try:
            return gi_pool_from_chip(gi_chip_text(rect))
        except Exception:  # noqa: BLE001
            return ("", 0)

    kind, num = chip()
    if not kind:
        # 卡池页被对话框挡住（比如定轨那个）→ 先 ESC 退出来再看
        log("[gi] 认不出卡池页，先按 ESC 退一层")
        press_key("esc")
        time.sleep(0.8)
        kind, num = chip()
    if not kind:
        return False, "认不出卡池页（可能被对话框挡住了）"
    # 用 Q 往左走回「角色活动祈愿（不带 -2）」：最多 3 次就够绕回来
    for _ in range(3):
        if kind == "role" and num == 1:
            break
        press_key("q")
        time.sleep(0.32)
        kind, num = chip()
    for _ in range(n - 1):
        press_key("e")
        time.sleep(0.32)
    kind2, num2 = chip()
    log("[gi] 回角色池再 E×%d → 第%d个（现在：%s%d，%.1fs）"
        % (n - 1, n, kind2 or "?", num2, time.time() - t0))
    if not kind2:
        # 切页动画刚结束那一帧标签常认不出，补读一次再下结论（别误报失败）
        time.sleep(0.7)
        kind2, num2 = chip()
    if not kind2:
        return False, "切完认不出卡池（可能被挡住了）"
    if kind2 == "role" and num2 == 1 and n > 1:
        return False, "按了没反应（还停在第一格）"
    return True, {"done": True, "msg": "切到第%d个卡池" % n}


def gi_switch_to_index(rect, index=1, log=print):
    """按「第几个卡池」切（键鼠导航，不依赖格子坐标）。"""
    if not rect:
        return False, "没找到游戏窗口"
    return gi_goto_tab(rect, index=index, log=log)


def gi_banner_rows(rect):
    """卡池卡片上认到的**每一行**字（逐行判断名字，别拼成一大段——拼起来容易假匹配）。"""
    out = []
    for box in ((0.48, 0.57, 0.68, 0.67), (0.08, 0.18, 0.92, 0.86)):
        try:
            crop = crop_game(_win_frac(rect, *box))
        except Exception:  # noqa: BLE001
            crop = None
        if crop is None:
            continue
        for rows in _ocr_passes(crop):
            for r in rows or []:
                t = str(r[0] or "").replace(" ", "")
                if t and t not in out:
                    out.append(t)
    return out


# 记住「名字 → 第几个格子」（同一个卡池喊第二次就直接跳，不再一格一格读）
_GI_NAME_POS = {}
_GI_EPI_CANCEL_AT = [0.0]   # 刚点过「取消定轨」的时间（弹窗认不出也能点确认）
_GI_EPI_LAST = [0, 0.0]   # [which, 时间]：同一把刚点过就别再点（点两下会弹介绍）


def gi_name_text(rect, wide=False) -> str:
    """读卡池名字（只读名字那一小块，约 1 秒）。

    wide=True 时才连整张卡片一起读（贵，只在前面几格都没认到时用）。
    """
    parts = []
    try:
        band = crop_game(_win_frac(rect, 0.48, 0.57, 0.68, 0.67))
    except Exception:  # noqa: BLE001
        band = None
    if band is not None:
        for rows in _ocr_passes(band):
            for r in rows or []:
                t = str(r[0] or "").replace(" ", "")
                if t and t not in parts:
                    parts.append(t)
    if not parts and wide:
        try:
            card = crop_game(_win_frac(rect, 0.10, 0.20, 0.90, 0.84))
        except Exception:  # noqa: BLE001
            card = None
        if card is not None:
            for rows in _ocr_passes(card):
                for r in rows or []:
                    t = str(r[0] or "").replace(" ", "")
                    if t and t not in parts:
                        parts.append(t)
    return "".join(parts)


def gi_switch_by_name(rect, name, log=print):
    """按角色名切：**先看当前这页**，不是就从第一格起一格一格往右找。

    老大 2026-11-25 01:4x 说「很慢」——之前每格都整张卡片读两遍（还带补读），
    6 格下来要一分钟。现在：先只读名字那一小块，读不到才退回整卡；一般不补读。
    """
    name = str(name or "").strip()
    if not name:
        return False, "没说切到哪个卡池"
    t0 = time.time()
    if _name_hit(name, gi_name_text(rect)):
        return True, {"done": True, "msg": "本来就在「%s」" % name}
    # 之前记住过它在第几格 → 直接跳过去，只读一次确认（快很多）
    known = _GI_NAME_POS.get(name)
    if known:
        log("[gi] 上次「%s」在第%d格，直接跳" % (name, known))
        gi_goto_tab(rect, index=known, log=log)
        time.sleep(0.9)
        if _name_hit(name, gi_name_text(rect)):
            log("[gi] 切「%s」用了 %.1fs（跳的）" % (name, time.time() - t0))
            return True, {"done": True, "msg": "切到「%s」了" % name}
        _GI_NAME_POS.pop(name, None)      # 卡池换了，记忆作废，老实重新找
    # 不是角色池就先转到角色池（最左边那格）
    for _ in range(6):
        if gi_current_banner(rect) == "role":
            break
        press_key("e")
        time.sleep(0.7)
    for i in range(6):
        time.sleep(0.75)
        txt = gi_name_text(rect, wide=(i >= 2))
        log("[gi] 第%d格读到「%s」（想找「%s」）" % (i + 1, txt[-24:], name))
        if _name_hit(name, txt):
            _GI_NAME_POS[name] = i + 1
            log("[gi] 切「%s」用了 %.1fs（第%d格）" % (name, time.time() - t0, i + 1))
            return True, {"done": True, "msg": "切到「%s」了" % name}
        press_key("e")
        time.sleep(0.7)
    return False, "六个格子都翻过了，没找到「%s」" % name


# 卡片左上角的小标签（「角色活动祈愿」「角色活动祈愿-2」「武器活动祈愿」「集录祈愿」「常驻祈愿」）
GI_CHIP_BOX = (0.145, 0.170, 0.44, 0.240)
# 这个标签 → 类型 + 是不是第二个角色池
_GI_CHIP_KIND = (
    ("常驻", "standard", 0),
    ("集录", "mix", 0),
    ("武器", "weapon", 0),
    ("角色", "role", 0),
)


# ---------------- 原神武器池：定轨 ----------------
GI_EPI_BTN = (0.203, 0.600)                  # 主界面左下「神铸定轨」
GI_EPI_OK = (0.614, 0.742)                   # 对话框底部「定轨」/「取消定轨」（按实机重量的）
GI_EPI_PROMPT_OK = (0.612, 0.700)           # 「是否确认取消当前的定轨？」弹窗里的「确认」（往下一点才中）
GI_EPI_WEAPONS = ((0.635, 0.391), (0.696, 0.391))   # 第1把 / 第2把（按实机重量的）


def _frac_point(rect, fx, fy):
    return (int(rect[0] + (rect[2] - rect[0]) * fx),
            int(rect[1] + (rect[3] - rect[1]) * fy))


def gi_epi_dialog(rect) -> bool:
    """定轨对话框开着吗？（右边写着「选择定轨武器」/「命定值」）"""
    return _ocr_has(rect, "选择定轨武器") or _ocr_has(rect, "定轨武器") \
        or _ocr_has(rect, "命定值")


def gi_epi_already(rect) -> bool:
    """已经定过轨了？（那一页底下是「取消定轨」——这时候千万别再点「定轨」）"""
    return _ocr_has(rect, "取消定轨")


def gi_epi_open(rect, log=print):
    """只把定轨界面打开（已经开着就什么都不做）。"""
    if not rect:
        return False, "没找到游戏窗口"
    if gi_epi_dialog(rect):
        return True, {"done": True, "msg": "定轨界面已经开着"}
    x, y = _frac_point(rect, *GI_EPI_BTN)
    log("[gi] 开定轨界面：点「神铸定轨」(%d,%d)" % (x, y))
    return True, {"x": x, "y": y, "label": "神铸定轨", "hwnd": find_game_window()}


def gi_epi_target(rect, which=0, log=print):
    """定轨第一步：没开对话框就去点「神铸定轨」；开着了就点第 which 把武器。"""
    if not rect:
        return False, "没找到游戏窗口"
    if not gi_epi_dialog(rect):
        x, y = _frac_point(rect, *GI_EPI_BTN)
        log("[gi] 点「神铸定轨」(%d,%d)" % (x, y))
        return True, {"x": x, "y": y, "label": "神铸定轨", "hwnd": find_game_window()}
    try:
        n = int(which)
    except Exception:  # noqa: BLE001
        n = 0
    if n in (1, 2):
        # 已经定好轨了就别乱点（那一页左下角是「取消定轨」）
        if gi_epi_already(rect):
            return True, {"done": True, "msg": "本来就已经定好轨了"}
        # 先看看有没有武器介绍弹着没关（点已选中的那把会弹出来），有就先关掉
        if gi_epi_weapon_popup(rect):
            log("[gi] 有武器介绍弹着，先按 ESC 关掉")
            press_key("esc")
            time.sleep(0.8)
        x, y = _frac_point(rect, *GI_EPI_WEAPONS[n - 1])
        log("[gi] 选第%d把武器(%d,%d)" % (n, x, y))
        return True, {"x": x, "y": y, "label": "第%d把武器" % n, "hwnd": find_game_window()}
    return True, {"done": True, "msg": "对话框开着，没说选哪把"}


def gi_epi_cancel(rect, log=print):
    """取消定轨：点那页底下的「取消定轨」（老大 2026-11-25 02:3x 要的）。"""
    if not rect:
        return False, "没找到游戏窗口"
    if not gi_epi_dialog(rect):
        return False, "定轨界面没开（先说「点定轨」）"
    # 「选择定轨武器」这一页没有取消按钮（只有选武器 + 定轨），得在「已定轨武器」那页才有
    if _ocr_has(rect, "选择定轨武器"):
        return False, "这一页是「选择定轨武器」，没有取消按钮（先点定轨确认，再点开才有）"
    if not gi_epi_already(rect):
        return False, "现在还没定轨，没什么可取消的"
    x, y = _frac_point(rect, *GI_EPI_OK)
    _GI_EPI_CANCEL_AT[0] = time.time()
    log("[gi] 点「取消定轨」(%d,%d)" % (x, y))
    return True, {"x": x, "y": y, "label": "取消定轨", "hwnd": find_game_window()}


def gi_epi_cancel_prompt(rect) -> bool:
    """取消定轨后弹的「是否确认取消当前的定轨？」确认框。"""
    return _ocr_has(rect, "是否确认取消") or _ocr_has(rect, "确认取消")


def gi_epi_cancel_ok(rect, log=print):
    """点掉那个「确认」——真正取消定轨（老大 2026-11-25 02:4x 指的）。"""
    if not rect:
        return False, "没找到游戏窗口"
    # 弹窗是浅底深字，普通 OCR 经常认不出「是否确认取消」——所以只要刚点过取消（8 秒内）
    # 就照位置点「确认」，别光靠认字（老大 2026-11-25 02:4x 的弹窗就认不出来）
    fresh = time.time() - _GI_EPI_CANCEL_AT[0] < 8.0
    if not (gi_epi_cancel_prompt(rect) or fresh):
        return True, {"done": True, "msg": "没看到确认框（可能已经取消了）"}
    x, y = _frac_point(rect, *GI_EPI_PROMPT_OK)
    log("[gi] 点确认（真的取消）(%d,%d)" % (x, y))
    return True, {"x": x, "y": y, "label": "确认", "hwnd": find_game_window()}


def gi_epi_weapon_popup(rect) -> bool:
    """点武器卡片会不会弹出介绍？（介绍里有「精炼」「基础攻击力」）"""
    return _ocr_has(rect, "基础攻击力") or _ocr_has(rect, "精炼")


def gi_epi_confirm(rect, log=print):
    """定轨第二步：点对话框底部的「定轨」确认。"""
    if not rect:
        return False, "没找到游戏窗口"
    if gi_epi_already(rect):
        return True, {"done": True, "msg": "本来就已经定好轨了，不动它"}
    if not gi_epi_dialog(rect):
        return True, {"done": True, "msg": "对话框不在了（可能已经定好了）"}
    # 点「已经选中的那把」会弹出武器介绍，把「定轨」按钮挡住了——先关掉再点
    if gi_epi_weapon_popup(rect):
        log("[gi] 武器介绍弹着，先按 ESC 关掉再确认")
        press_key("esc")
        time.sleep(0.9)
    x, y = _frac_point(rect, *GI_EPI_OK)
    log("[gi] 点「定轨」确认(%d,%d)" % (x, y))
    return True, {"x": x, "y": y, "label": "定轨", "hwnd": find_game_window()}


# ---------------- 星穹铁道：卡池切换 ----------------
HSR_BADGE_BOX = (0.140, 0.130, 0.420, 0.200)     # 左上角那块类型牌子（角色活动跃迁…）
HSR_NAME_BOX = (0.160, 0.185, 0.440, 0.270)      # 牌子下面的大标题（池子名）
HSR_TAB_X = 0.050                                 # 左边一列缩略图的 x
HSR_TAB_Y0 = 0.178                                # 第一个缩略图的 y（按实机重量的）
HSR_TAB_DY = 0.096                                # 每个之间的间距（老大 2026-11-25 04:4x 定的）
# 实测这列**不是等距**（越往下越挤），按实机量的比例来；老大 2026-11-25 06:0x 报「三偏下、四偏上」
# 2026-11-25 07:1x：**在桌宠进程里扫出来的真值**（屏幕 y 480/560/640/720/800/880，间距 80）
HSR_TAB_Y = (0.233, 0.307, 0.381, 0.456, 0.530, 0.604, 0.678, 0.752)
HSR_TAB_MAX = 7                                   # 最多 7 个（第 8 下会点进「商店兑换」，老大 2026-11-25 05:0x）
HSR_TAB_YMAX = 0.860                              # y 不许超过这里，不然会点进「商店兑换」

HSR_KINDS = (
    ("联动", "fate"), ("Fate", "fate"), ("UBW", "fate"),
    ("光锥", "lightcone"),
    ("常驻", "standard"),
    ("角色", "role"),
)


# 记住「星铁哪个池子在第几格」——写在 hsr_pools.json，重启也在。
# ⚠ 2026-11-25 07:2x：上一轮改坐标时把这段整块删掉了（_hsr_mem / hsr_remember / hsr_target
# 全没定义），于是每次切完卡池走到 hsr_check 就报
# 「module 'screen_clicker' has no attribute 'hsr_remember'」。补回来。
_HSR_MEM_PATH = None


def _hsr_mem() -> dict:
    global _HSR_MEM_PATH
    try:
        import json
        from pathlib import Path
        if _HSR_MEM_PATH is None:
            _HSR_MEM_PATH = Path(__file__).with_name("hsr_pools.json")
        if _HSR_MEM_PATH.is_file():
            return json.loads(_HSR_MEM_PATH.read_text(encoding="utf-8")) or {}
    except Exception:  # noqa: BLE001
        pass
    return {}


def hsr_remember(name, index) -> None:
    """记下「这个名字在第几格」；index 可以是 2，也可以是 "2:3"（外第2格 + 里面第3个）。"""
    try:
        import json
        m = _hsr_mem()
        # 别 int()——"2:3" 会抛异常，之前就是这样一条都存不进去（静默失败）
        m[str(name)] = index
        _HSR_MEM_PATH.write_text(json.dumps(m, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass


def hsr_target(rect, index=1, log=print):
    """只算坐标不点（主线程跑过去点）——**外面那一列**第 N 格。"""
    if not rect:
        return False, "没找到游戏窗口"
    try:
        n = int(str(index).split(":")[0])
    except Exception:  # noqa: BLE001
        n = 1
    x, y = hsr_tab_point(rect, n)
    log("[hsr] 第 %d 格 → (%d,%d)" % (n, x, y))
    return True, {"x": x, "y": y, "label": "卡池%d" % n, "hwnd": find_game_window()}


def hsr_badge(rect) -> str:
    """读左上角那块类型牌子 + 大标题（认卡池类型/名字用）。"""
    out = []
    # 左上角顶上那行小字（「跃迁 铭心之萃·银狼LV.999」）——池子名在这儿，牌子那儿只有类型
    for box in ((0.04, 0.015, 0.42, 0.10), HSR_BADGE_BOX, HSR_NAME_BOX):
        try:
            crop = crop_game(_win_frac(rect, *box))
        except Exception:  # noqa: BLE001
            crop = None
        if crop is None:
            continue
        for rows in _ocr_passes(crop):
            for r in rows or []:
                t = str(r[0] or "").replace(" ", "")
                if t and t not in out:
                    out.append(t)
    return "".join(out)


def hsr_kind(text: str) -> str:
    """牌子文字 → 类型（role/lightcone/fate/standard/空）。"""
    t = str(text or "")
    for word, kind in HSR_KINDS:
        if word in t:
            return kind
    return ""


def hsr_tab_rows(rect, log=print):
    """在左边那一列里**找卡片**：返回每张卡片中心的 y（客户区像素），从上往下。

    做法：裁 x 0.004~0.085 的竖条，逐行数「亮像素」，连续亮的就是一张卡片。
    """
    try:
        crop = crop_game(_win_frac(rect, 0.004, 0.100, 0.085, 0.900))
    except Exception:  # noqa: BLE001
        crop = None
    if crop is None or crop.height < 50:
        return []
    rows = []
    step = 4
    for y in range(crop.height):
        cnt = 0
        for x in range(0, crop.width, step):
            try:
                r, g, b = crop.getpixel((x, y))[:3]
            except Exception:  # noqa: BLE001
                continue
            if r + g + b > 300:
                cnt += 1
        rows.append(cnt)
    if not rows:
        return []
    th = max(rows) * 0.45
    bands, start = [], None
    for i, v in enumerate(rows):
        if v > th and start is None:
            start = i
        elif v <= th and start is not None:
            if i - start >= 14:          # 太薄的当噪声
                bands.append((start, i))
            start = None
    if start is not None and len(rows) - start >= 14:
        bands.append((start, len(rows)))
    top = rect[1] + (rect[3] - rect[1]) * 0.100
    lo = rect[1] + (rect[3] - rect[1]) * 0.120
    hi = rect[1] + (rect[3] - rect[1]) * 0.850      # 低于这里的是「商店兑换」，别当卡片
    ys = [int(top + (a + b) / 2.0) for a, b in bands]
    ys = [y for y in ys if lo <= y <= hi]
    log("[hsr] 左边找到 %d 格：%s" % (len(ys), ys[:8]))
    return ys


def hsr_tab_point(rect, index=1):
    """第 N 格卡池的坐标：**先看图里第 N 条亮带**，找不到才退回按比例。"""
    try:
        n = max(1, min(int(index), 8))
    except Exception:  # noqa: BLE001
        n = 1
    x = int(rect[0] + (rect[2] - rect[0]) * HSR_TAB_X)
    # ⚠ 2026-11-25 06:5x：自动找亮条那套**撤了**——它把「商店兑换」也当成卡片，
    # 结果我调 HSR_TAB_Y 完全不起作用（老大看到的就是「位置没动」）。
    # 现在老老实实按 HSR_TAB_Y 这张表来。
    fy = HSR_TAB_Y[n - 1] if n <= len(HSR_TAB_Y) else HSR_TAB_Y0 + (n - 1) * HSR_TAB_DY
    fy = min(fy, HSR_TAB_YMAX)
    return x, int(rect[1] + (rect[3] - rect[1]) * fy)


def hsr_verify(rect, index=1, before="", log=print):
    """点完读一下牌子：**读不出/跟点之前一样 = 没点动**，自己往上下微调再试一次。

    老大 2026-11-25 04:2x：「不能自己找吗？」——这里就是她自己校准的地方。
    """
    try:
        now = hsr_badge(rect)
    except Exception:  # noqa: BLE001
        now = ""
    log("[hsr] 点完这页：%s" % (now[:24] or "认不出"))
    changed = bool(now) and now != before
    if changed:
        return True, {"done": True, "msg": "切到了"}
    # 没变/认不出：往下 10 像素再点一次（位置差一点点的情况）
    try:
        x, y = hsr_tab_point(rect, index)
    except Exception:  # noqa: BLE001
        return False, "认不出现在在哪一页"
    if y + 10 < rect[1] + (rect[3] - rect[1]) * HSR_TAB_YMAX:
        log("[hsr] 没点动，往下 10 像素再试")
        return True, {"x": x, "y": y + 10, "label": "卡池%d(微调)" % index,
                      "hwnd": find_game_window()}
    return False, "点了两次都没反应"


def hsr_goto_tab(rect, index=1, log=print):
    """切到**从上往下第 N 个**卡池：给出坐标（主线程跑过去点）。"""
    return hsr_target(rect, index=index, log=log)


def hsr_target_by_name(rect, name, log=print):
    """按名字切星铁卡池：**先查记忆**（名字→第几格）直接跳；没记忆就一格一格找。"""
    if not rect:
        return False, "没找到游戏窗口"
    # ⚠ 2026-11-25 05:2x 找到「认不出阿哈」的真凶：
    # 游戏不在前台 → grab_window 失败 → crop_game 退回**截整个屏幕**，截到的是别的窗口，
    # OCR 读到一堆别的软件的字。所以读之前先把她切回游戏。
    try:
        hw = find_game_window()
        if hw:
            focus_hwnd(hw)
            time.sleep(0.4)
    except Exception:  # noqa: BLE001
        pass
    name = str(name or "").strip()
    if not name:
        return False, "没说切哪个池"
    m = _hsr_mem()
    for key, idx in m.items():
        if name in key or key in name:
            log("[hsr] 记忆里「%s」在第%s格，直接跳" % (key, idx))
            return hsr_target(rect, index=idx, log=log)
    # 没记忆：一格一格点着找（点完读牌子），找到就把位置记下来
    for i in range(1, HSR_TAB_MAX + 1):
        x, y = hsr_tab_point(rect, i)
        click_at(x, y)
        time.sleep(0.8)
        text = hsr_badge(rect)
        log("[hsr] 第%d格：%s" % (i, text[:20]))
        if name in text:
            hsr_remember(name, i)
            return True, {"done": True, "msg": "找到「%s」了" % name}
    return False, "翻遍了也没找到「%s」" % name


# 星铁：左上角那行小字（「跃迁 / 铭心之萃·银狼LV.999」）——池子名和角色名都在这
HSR_HEADER_BOX = (0.030, 0.020, 0.320, 0.105)
# 角色名牌（图二「星神★阿哈」那种，在画面中间偏右，带放大镜）
HSR_CHAR_BOX = (0.410, 0.500, 0.590, 0.620)
# 第二个角色池里面那列角色缩略图（点一下换角色），三个
HSR_INNER_X = 0.270
HSR_INNER_Y = (0.550, 0.660, 0.745)   # 里面三个页签（第1个是默认，只需点第2、第3）

# 2026-11-25 07:4x 老大给的「愚戏众星」实机截图：这种页面的三个角色是**三张竖卡横排**
# （铭心之萃那种是三条横条竖排，两套布局不一样！）。按截图量的卡片中心：
#   x = 0.237 / 0.297 / 0.356，y = 0.647
# 以前只按 HSR_INNER_X(0.270) 一竖列点，在这页上三个点全落在**中间那张卡**上。
HSR_CARD_X = (0.237, 0.297, 0.356)
HSR_CARD_Y = 0.647



# 老大 2026-11-25 06:4x：判断「换没换页」**只看左上角那个卡池名字**（神代金扉/愚戏众星…），
# 那块「Fate[UBW]联动跃迁」是类型牌子，永远不变，拿它判断永远看不出变化。
HSR_PAGENAME_BOX = (0.030, 0.018, 0.290, 0.100)


def hsr_page_name(rect) -> str:
    """只读**左上角的卡池名字**（含「跃迁」两个字，会去掉）。"""
    try:
        crop = crop_game(_win_frac(rect, *HSR_PAGENAME_BOX))
    except Exception:  # noqa: BLE001
        crop = None
    if crop is None:
        return ""
    out = []
    for rows in _ocr_passes(crop):
        for r in rows or []:
            t = str(r[0] or "").replace(" ", "")
            if t and t not in out:
                out.append(t)
    txt = "".join(out)
    return txt.replace("跃迁", "").strip("，,。、")


def hsr_header_text(rect) -> str:
    """读池子名/角色名：左上角那行小字 + 中间那块角色名牌（图二「星神★阿哈」）。"""
    out = []
    # 2026-11-25 05:0x：学异环那套——**整块大区域读、每一档都收**，别只框那一小块
    for box in ((0.300, 0.440, 0.780, 0.700), HSR_BADGE_BOX if False else (0.140, 0.130, 0.420, 0.200)):
        try:
            crop = crop_game(_win_frac(rect, *box))
        except Exception:  # noqa: BLE001
            crop = None
        if crop is None:
            continue
        for rows in _ocr_passes(crop):
            for r in rows or []:
                t = str(r[0] or "").replace(" ", "")
                if t and t not in out:
                    out.append(t)
    for box, scale in ((HSR_HEADER_BOX, None), (HSR_CHAR_BOX, 2)):
        try:
            crop = crop_game(_win_frac(rect, *box))
        except Exception:  # noqa: BLE001
            crop = None
        if crop is None:
            continue
        if scale:
            # 角色名牌是白字压在深色长条上，_ocr_passes 认不出，**放大两倍直接认**才行
            try:
                rows = ocr_rows_in_image(crop.resize((crop.width * scale, crop.height * scale)))
            except Exception:  # noqa: BLE001
                rows = []
            for r in rows or []:
                t = str(r[0] or "").replace(" ", "")
                if t and t not in out:
                    out.append(t)
            continue
        for rows in _ocr_passes(crop):
            for r in rows or []:
                t = str(r[0] or "").replace(" ", "")
                if t and t not in out:
                    out.append(t)
    return "".join(out)


def hsr_char_name(rect) -> str:
    """只读**中间那块角色名牌**（「星神★阿哈」「爻光」那种），读不到返回空。

    老大 2026-11-25 07:4x：愚戏众星这种页面，卡池名（愚戏众星）跟角色没关系，
    **唯一认得出「阿哈」的就是这块名牌上的「星神★阿哈」**。所以单独抽出来读，
    比 `hsr_header_text()`（连左上角一起读）快，也不会把别的字混进来。
    """
    try:
        crop = crop_game(_win_frac(rect, *HSR_CHAR_BOX))
    except Exception:  # noqa: BLE001
        crop = None
    if crop is None:
        return ""
    out = []
    for rows in _ocr_passes(crop):
        for r in rows or []:
            t = str(r[0] or "").replace(" ", "")
            if t and t not in out:
                out.append(t)
    if not out:
        # 白字压深条，_ocr_passes 常认不出——放大两倍直接认（和 hsr_header_text 里一样）
        try:
            big = crop.resize((crop.width * 2, crop.height * 2))
            for r in ocr_rows_in_image(big) or []:
                t = str(r[0] or "").replace(" ", "")
                if t and t not in out:
                    out.append(t)
        except Exception:  # noqa: BLE001
            pass
    return "".join(out)



HSR_INNER_HINT_BOX = (0.200, 0.750, 0.400, 0.820)   # 那行「点击页签切换不同跃迁」（按实机重量的）


def hsr_has_inner(rect) -> bool:
    """这个池子里面还有页签吗？——**只认「点击页签切换不同跃迁」这行字**。

    老大 2026-11-25 04:5x：池子名（铭心之萃/愚戏众星）每期都换，拿它当锚点下期就废了；
    这行操作提示是**固定的**，用它判断「这池子里面还能切」。
    """
    try:
        crop = crop_game(_win_frac(rect, *HSR_INNER_HINT_BOX))
    except Exception:  # noqa: BLE001
        crop = None
    if crop is not None:
        for rows in _ocr_passes(crop):
            for r in rows or []:
                t = str(r[0] or "").replace(" ", "")
                if "页签" in t or "切换不同" in t or "不同跃迁" in t:
                    return True
        # 那行字又小又灰，_ocr_passes 常认不出——放大两倍再认一次
        try:
            big = crop.resize((crop.width * 2, crop.height * 2))
            for r in ocr_rows_in_image(big) or []:
                t = str(r[0] or "").replace(" ", "")
                if "页签" in t or "切换不同" in t or "不同跃迁" in t:
                    return True
        except Exception:  # noqa: BLE001
            pass
    return False


def hsr_inner_point(rect, i=1, ys=None):
    """池子里面第 i 个缩略图（**联动池四个、普通多角色池三个**，坐标不一样）。

    `ys` 可以由调用方先算好传进来（省一次 `hsr_is_fate()` 的 OCR）。
    """
    if ys is None:
        ys = HSR_FATE_INNER_Y if hsr_is_fate(rect) else HSR_INNER_Y
    n = max(1, min(int(i or 1), len(ys)))
    x = int(rect[0] + (rect[2] - rect[0]) * HSR_INNER_X)
    y = int(rect[1] + (rect[3] - rect[1]) * ys[n - 1])
    return x, y


def hsr_inner_layout(rect, fate=None):
    """这一页**里面还有没有卡池**、以及**是不是联动那种「四格」**。

    返回 (有没有内层, 是不是联动四格)。只读一次左上角那行字，两个判断一起做——
    上层说「卡池4」时要靠第二个值决定是 4 张卡还是 3 个角色页签
    （夹错了就会把 4 夹成 3，就是老大报的「点4点到3」）。
    """
    if fate is None:
        try:
            fate = hsr_is_fate(rect)
        except Exception:  # noqa: BLE001
            fate = False
    if fate:
        return True, True
    # ⚠ 只读**左上角那行**（别把中间名牌也算进来，那会把「．」的噪声带进来）
    try:
        crop = crop_game(_win_frac(rect, *HSR_HEADER_BOX))
    except Exception:  # noqa: BLE001
        crop = None
    t = ""
    if crop is not None:
        parts = []
        for rows in _ocr_passes(crop):
            for r in rows or []:
                x = str(r[0] or "").replace(" ", "")
                if x and x not in parts:
                    parts.append(x)
        t = "".join(parts)
    # 联动池的名字（魔石赤染流光）里没有「·」，但左上角那行一定带「联动 / Fate / UBW」
    if ("联动" in t) or ("Fate" in t) or ("UBW" in t):
        return True, True
    if not t:
        return False, False
    dots = ("·", "•", "・", "．")
    if not any(d in t for d in dots):
        return False, False
    core = t
    for d in dots + ("跃迁",):
        core = core.replace(d, "")
    core = "".join(ch for ch in core if ch.isalnum() or "\u4e00" <= ch <= "\u9fff")
    return (len(core) > 4), False


def hsr_has_inner_by_name(rect, fate=None) -> bool:
    """**看卡池名里有没有「·」判断里面还有没有卡池**（老大 2026-11-25 05:1x 教的，最省事）。

    多卡池的名字长这样：「铭心之萃·火花」——中间一个「·」，去掉「·」字数大于 4；
    单卡池的只有一个名字（「愚戏众星」「流光定影」）。
    `fate` 由调用方先算好传进来：联动池一定是多卡池，直接 True，**不用再读一遍 OCR**。
    """
    return hsr_inner_layout(rect, fate=fate)[0]


def hsr_has_inner_by_click(rect, log=print):
    """**行为判断**这个池子里面还有没有页签：点一下里面第 2 个，看左上角那行字变没变。

    那行「点击页签切换不同跃迁」太小太灰，OCR 认不出（2026-11-25 04:5x 实测），
    所以改用「点一下看反应」——比认字稳。
    """
    before = hsr_header_text(rect)
    try:
        x, y = hsr_inner_point(rect, 2)
    except Exception:  # noqa: BLE001
        return False
    click_at(x, y)
    time.sleep(0.8)
    after = hsr_header_text(rect)
    # OCR 每次都有点小噪声，「字不一样」不等于「换了角色」——要求**相似度低于 0.9** 才算变了
    try:
        import difflib
        sim = difflib.SequenceMatcher(None, before or "", after or "").ratio()
    except Exception:  # noqa: BLE001
        sim = 1.0 if before == after else 0.0
    log("[hsr] 内部页签试探：%s → %s（相似度 %.2f）"
        % ((before or '?')[:12], (after or '?')[:12], sim))
    return bool(after) and sim < 0.90


# 联动卡池（Fate）：上面有「第2期 / 第1期」两个页签，下面是 4 个可选卡池
HSR_PERIOD_XY = ((0.318, 0.443), (0.242, 0.443))     # 第1期 / 第2期（2026-11-25 06:2x 按实机截图量的）
# 联动里面四个：2026-11-25 07:1x 按 6:59 那张实机截图（1920x1080 客户区）量的**卡片中心**。
# 四张卡片是等距的（每张高 ~70px、间隔 ~27px），中心分别 563/660/759/855 像素：
#   0.521 / 0.611 / 0.703 / 0.792 —— 第 4 张正好比第 3 张低一格（0.089）。
HSR_FATE_INNER_Y = (0.521, 0.611, 0.703, 0.792)


def hsr_period_target(rect, which=1, log=print):
    """点联动卡池上面的「第1期 / 第2期」。"""
    if not rect:
        return False, "没找到游戏窗口"
    try:
        n = 1 if int(which) <= 1 else 2
    except Exception:  # noqa: BLE001
        n = 1
    fx, fy = HSR_PERIOD_XY[n - 1]
    x = int(rect[0] + (rect[2] - rect[0]) * fx)
    y = int(rect[1] + (rect[3] - rect[1]) * fy)
    log("[hsr] 点「第%d期」(%d,%d)" % (n, x, y))
    return True, {"x": x, "y": y, "label": "第%d期" % n, "hwnd": find_game_window()}


def hsr_is_fate(rect) -> bool:
    try:
        t = hsr_header_text(rect)
    except Exception:  # noqa: BLE001
        return False
    return ("联动" in t) or ("Fate" in t) or ("UBW" in t)


def hsr_inner_target(rect, index=1, log=print, fate=None):
    """在**多卡池**这一页里切第 N 个（卡池几 = 里面第几个）。

    ⚠ 2026-11-25 07:2x：原来这里按 `len(HSR_INNER_Y)`（只有 3 个）夹 index，
    联动池说「卡池4」会被夹成 3 → 点的永远是第三格（老大报的就是这个：
    「点卡池4，她点的是卡池3，需要往下一格」）。现在按**当前页真实有几张卡**来夹：
    联动池 4 张、普通多角色池 3 张。
    `fate` 可以由调用方先算好传进来（省一次 OCR）。
    """
    if not rect:
        return False, "没找到游戏窗口"
    if fate is None:
        try:
            fate = hsr_is_fate(rect)
        except Exception:  # noqa: BLE001
            fate = False
    ys = HSR_FATE_INNER_Y if fate else HSR_INNER_Y
    try:
        n = max(1, min(int(index), len(ys)))
    except Exception:  # noqa: BLE001
        n = 1
    x, y = hsr_inner_point(rect, n, ys=ys)
    log("[hsr] 多卡池页 → 里面第%d个 (%d,%d)" % (n, x, y))
    return True, {"x": x, "y": y, "label": "里面第%d个" % n, "hwnd": find_game_window()}


def hsr_inner_style(rect) -> str:
    """这一页的「里面几个角色」是哪种布局：

    - `"strip"`：**铭心之萃**那种——三条横条**竖着**排（x 固定 HSR_INNER_X，y 三个）；
    - `"card"` ：**愚戏众星**那种——三张竖卡**横着**排（y 固定 HSR_CARD_Y，x 三个）。

    判据用那行「点击页签切换不同跃迁」：读得到 = strip；
    读不到 = 当 card（单角色页也走 card，点中间那块立绘不会出事）。
    """
    try:
        return "strip" if hsr_has_inner(rect) else "card"
    except Exception:  # noqa: BLE001
        return "strip"


def hsr_inner_points(rect, style="strip"):
    """这个布局里三个角色/页签的点击点：[(序号, x, y), ...]。"""
    if not rect:
        return []
    w, h = rect[2] - rect[0], rect[3] - rect[1]
    if style == "card":
        y = int(rect[1] + h * HSR_CARD_Y)
        return [(i + 1, int(rect[0] + w * fx), y) for i, fx in enumerate(HSR_CARD_X)]
    return [(i + 1, int(rect[0] + w * HSR_INNER_X), int(rect[1] + h * fy))
            for i, fy in enumerate(HSR_INNER_Y)]


def _hsr_pos_parse(pos):
    """"2" / "2:3" / "2:s3" / "2:c3" → (外面第几格, 布局, 里面第几个)。"""
    outer, _, rest = str(pos).partition(":")
    try:
        o = int(outer)
    except Exception:  # noqa: BLE001
        return None
    if not rest:
        return o, "", 0
    style = ""
    if rest[:1] in ("s", "c") and rest[1:].isdigit():
        style = "strip" if rest[0] == "s" else "card"
        rest = rest[1:]
    if not rest.isdigit():
        return o, "", 0
    return o, (style or "strip"), int(rest)


def _hsr_click_pos(rect, pos, log=print):
    """按记忆里的位置点过去：外面第几格 +（里面第几个，可无）。"""
    parsed = _hsr_pos_parse(pos)
    if not parsed:
        return False
    outer_i, style, n = parsed
    x, y = hsr_tab_point(rect, outer_i)
    click_at(x, y)
    time.sleep(0.8)
    if style and n:
        for idx, ix, iy in hsr_inner_points(rect, style):
            if idx == n:
                click_at(ix, iy)
                time.sleep(0.8)
                break
    return True


def hsr_next_target(rect, log=print):
    """「换个卡池 / 切下一个」：找到**现在这一格**，点它下面那一格。

    2026-11-25 08:0x 老大要的统一语义：不带编号的「换个卡池」= 往后切一个。
    先查记忆（页名 → 第几格），命中就直接点下一格；没命中就从第 1 格往下点，
    点到页名跟现在一样的那格再点下一格。最多 7 格，慢一点但不会瞎切回第一格。
    """
    if not rect:
        return False, "没找到游戏窗口"
    cur = hsr_page_name(rect) or hsr_header_text(rect)
    if not cur:
        return False, "认不出现在在哪一页"
    # ① 记忆：当前页名在第几格
    mem = _hsr_mem()
    for key, pos in mem.items():
        if not key or len(str(key)) > 12:
            continue
        if cur in key or key in cur:
            parsed = _hsr_pos_parse(pos)
            if not parsed or not parsed[0]:
                continue
            idx = parsed[0]
            log("[hsr] 记忆里这页在第%d格，往后切一格" % idx)
            if idx >= HSR_TAB_MAX:
                return False, "已经在最后一格了"
            x, y = hsr_tab_point(rect, idx + 1)
            click_at(x, y)
            time.sleep(0.7)
            after = hsr_page_name(rect) or hsr_header_text(rect)
            if after and after != cur:
                return True, {"done": True, "msg": "切到下一个卡池了"}
            log("[hsr] 记忆那格不对，从头找")
            break
    # ② 从头点，找到当前页再点下一格
    for i in range(1, HSR_TAB_MAX + 1):
        x, y = hsr_tab_point(rect, i)
        click_at(x, y)
        time.sleep(0.6)
        name = hsr_page_name(rect) or hsr_header_text(rect)
        if name and (name == cur or _name_hit(cur, name) or _name_hit(name, cur)):
            if i >= HSR_TAB_MAX:
                return False, "已经在最后一格了"
            log("[hsr] 现在在第%d格，往后切一格" % i)
            x2, y2 = hsr_tab_point(rect, i + 1)
            click_at(x2, y2)
            time.sleep(0.8)
            after = hsr_page_name(rect) or hsr_header_text(rect)
            if after and after != name:
                hsr_remember(name, i)
                return True, {"done": True, "msg": "切到下一个卡池了"}
            return False, "点了下一格没变化"
    return False, "翻了一圈没找到现在这一页"


def hsr_find_by_name(rect, name, log=print):
    """按名字找池子：外面翻一遍 → 没找到就把里面那列也点一遍。找到就记住位置。"""
    if not rect:
        return False, "没找到游戏窗口"
    name = str(name or "").strip()
    if not name:
        return False, "没说切哪个池"
    mem = _hsr_mem()
    for key, pos in mem.items():
        if name in key or key in name:
            # 记忆里可能是「2」/「2:3」/「2:s3」/「2:c3」
            parsed = _hsr_pos_parse(pos)
            if not parsed:
                continue
            outer_i, style, inner_i = parsed
            log("[hsr] 记忆里「%s」在第%d格（%s%s）"
                % (key[:12], outer_i, "内" if style else "", inner_i or "-"))
            _hsr_click_pos(rect, pos, log=log)
            # 验证一下：不对就把这条记忆删掉，走完整扫描
            head = hsr_char_name(rect) or hsr_header_text(rect)
            if _name_hit(name, head):
                return True, {"done": True, "msg": "切到「%s」了" % name}
            log("[hsr] 记忆不对（%s），删掉重找" % (head or "?")[:16])
            try:
                mem.pop(key, None)
                import json as _j
                _HSR_MEM_PATH.write_text(_j.dumps(mem, ensure_ascii=False, indent=2), encoding="utf-8")
            except Exception:  # noqa: BLE001
                pass
    # 外面那一列
    for i in range(1, HSR_TAB_MAX + 1):
        x, y = hsr_tab_point(rect, i)
        click_at(x, y)
        time.sleep(0.55)
        head = hsr_header_text(rect)
        log("[hsr] 外第%d格：%s" % (i, head[:22]))
        if _name_hit(name, head):
            # 用**老大说的那个名字**当 key（「阿哈」→1），别再塞整段 OCR 噪声
            hsr_remember(name, i)
            return True, {"done": True, "msg": "找到「%s」了" % name}
        # 角色池里面可能还有角色（铭心之萃那种「三条横条竖排」）。
        # ⚠ 2026-11-25 07:3x 真机验过：愚戏众星那三张**竖卡**只是展示/多角色同池，
        #   点它们页面页名和名牌都不变（（561/676/789, 926）三个点都点了，没反应），
        #   所以这种页面不用点里面——左上角名牌直接就是「星神★阿哈」，读它就行。
        if "角色" not in head:
            continue
        if not (hsr_has_inner(rect) or hsr_has_inner_by_name(rect)):
            continue
        for idx, ix, iy in hsr_inner_points(rect, "strip"):
            click_at(ix, iy)
            time.sleep(0.65)
            head2 = hsr_page_name(rect) or hsr_header_text(rect)
            log("[hsr]   竖条%d：%s" % (idx, head2[:22]))
            if _name_hit(name, head2):
                hsr_remember(name, "%d:s%d" % (i, idx))
                return True, {"done": True, "msg": "找到「%s」了" % name}
    return False, "翻遍了也没找到「%s」" % name


def hsr_switch_kind(rect, want, log=print):
    """按类型切（常驻/联动/光锥/角色）：从头往下翻，读到对应牌子就停。"""
    if not rect:
        return False, "没找到游戏窗口"
    cur = hsr_kind(hsr_badge(rect))
    if cur == want:
        return True, {"done": True, "msg": "本来就在这一池"}
    # 从第一个往下试（最多 8 个）
    for i in range(1, 9):
        x, y = hsr_tab_point(rect, i)
        click_at(x, y)
        time.sleep(0.55)
        cur = hsr_kind(hsr_badge(rect))
        log("[hsr] 第%d格 → %s" % (i, cur or "认不出"))
        if cur == want:
            return True, {"done": True, "msg": "切到了"}
    return False, "翻到底也没找到%s那一池" % want


def gi_chip_text(rect) -> str:
    """读卡片左上角那块小标签（很快，约 0.4 秒）。"""
    try:
        crop = crop_game(_win_frac(rect, *GI_CHIP_BOX))
    except Exception:  # noqa: BLE001
        return ""
    if crop is None:
        return ""
    try:
        crop = crop.resize((crop.width * 2, crop.height * 2))
        rows = ocr_rows_in_image(crop) or []
    except Exception:  # noqa: BLE001
        return ""
    return "".join(str(r[0] or "") for r in rows).replace(" ", "")


def gi_pool_from_chip(txt: str):
    """标签文字 → (类型, 第几个角色池)。认不出就 ("", 0)。"""
    t = str(txt or "")
    for word, kind, _ in _GI_CHIP_KIND:
        if word in t:
            if kind == "role":
                two = ("-2" in t or "－2" in t or "—2" in t or "二" in t
                       or "2" in t)
                return "role", (2 if two else 1)
            return kind, 0
    return "", 0


def gi_current_banner(rect) -> str:
    """认现在在哪个池：role / weapon / mix / standard / 空。先读卡片左上角的小标签，认得就秒回。"""
    try:
        kind, _num = gi_pool_from_chip(gi_chip_text(rect))
        if kind:
            return kind
    except Exception:  # noqa: BLE001
        pass
    # 混池和武器池都有「获取概率提升」，先认更独特的
    order = ("mix", "weapon", "role", "standard")
    for key in order:
        for w in GI_BANNERS[key]:
            if key == "role" and w == "获取概率提升":
                continue
            if key == "mix" and w == "定轨目标":
                continue          # 「定轨」武器池也有
            if _ocr_has(rect, w):
                return key
    return ""


def gi_switch_banner(rect, want="role", log=print):
    """切原神卡池：按 **E（下一个）** 循环，每按一次认一下当前池，最多 6 次。

    老大说 Q 上一个 / E 下一个，两个都能循环；只用 E 就够转一圈。
    """
    cur = gi_current_banner(rect)
    log("[gi] 现在在：%s" % (GI_BANNER_CN.get(cur) or "认不出"))
    if want not in GI_BANNERS:
        return True, {"done": True, "msg": "没说清哪个池"}
    if cur == want:
        return True, {"done": True, "msg": "本来就在%s" % GI_BANNER_CN[want]}
    for i in range(6):
        press_key("e")
        time.sleep(0.95)
        cur = gi_current_banner(rect)
        log("[gi] 第%d次 E → %s" % (i + 1, GI_BANNER_CN.get(cur) or "认不出"))
        if cur == want:
            return True, {"done": True, "msg": "切到%s了" % GI_BANNER_CN[want]}
    return False, "按了几次 E 也没到%s" % GI_BANNER_CN[want]


def gi_next_banner(rect, log=print):
    """「换个卡池 / 切下一个」：在当前页按**一次 E**，认一下确实换了。

    2026-11-25 08:0x 老大统一口径：不带编号的「换个卡池」= 往后切一个。
    原神顶部那排 Q/E 循环，E 就是下一个；按一次不换（动画没完）就补一次，最多两下。
    """
    if not rect:
        return False, "没找到游戏窗口"
    before = gi_current_banner(rect)
    if not before:
        return False, "认不出现在在哪个卡池页"
    for i in range(2):
        press_key("e")
        time.sleep(1.0)
        after = gi_current_banner(rect)
        log("[gi] 下一个 → %s（原来 %s）" % (GI_BANNER_CN.get(after) or "认不出",
                                          GI_BANNER_CN.get(before) or "认不出"))
        if after and after != before:
            return True, {"done": True, "msg": "切到下一个卡池了"}
    return False, "按了 E 没换页"


def nh_role_target(rect, log=print):
    """算「打开角色抽卡（集市）」要点哪儿 → (ok, {"x","y","label"} / {"done":True} / 一句话)。

    老大 2026-11-24：「打开抽卡界面」= **集市**（抽角色），不是弧盘研募。
    这里只把「手机菜单叫出来」这件事干完，**不替她点**——把坐标交回主线程，
    她跑过去再点（她要的是这个表演感）。
    """
    if not rect:
        return False, "没找到游戏窗口"
    if _ocr_has(rect, "进入棋盘"):
        return True, {"done": True, "msg": "已经在集市了"}
    for _ in range(2):
        try:
            if ocr_find_proc("商城", region=rect, scale=2):     # 手机菜单开着
                log("[nh] 手机菜单开着，点「集市」")
                return True, {"x": NH_ICON_JISHI[0], "y": NH_ICON_JISHI[1],
                              "label": "集市", "hwnd": find_game_window()}
        except Exception:  # noqa: BLE001
            pass
        log("[nh] 先退出当前界面（ESC）")
        press_key("esc")
        time.sleep(1.2)
        if _ocr_has(rect, "进入棋盘"):
            return True, {"done": True, "msg": "已经在集市了"}
    return False, "没打开手机菜单，没敢点"


def nh_page_kind(rect) -> str:
    """现在在哪一页：`role`（集市卡池列表）/ `arc`（弧盘商店）/ `inside`（进池子了）/ `""`。"""
    if not rect:
        return ""
    def has(*words) -> bool:
        for w in words:
            try:
                if ocr_find_proc(w, region=rect, scale=2):
                    return True
            except Exception:  # noqa: BLE001
                pass
        return False
    # 先认弧盘页：**「集市分福」是个活动按钮，两边都有**（角色页在底部、弧盘页在右上），
    # 拿它当角色页的锚点会把弧盘页认成角色页（2026-11-24 22:2x 真机踩的），而且这活动过几天就没了。
    if has("弧盘选购", "弧盘兑换", "弧盘研募计划", "弧盘精选", "回音特刊", "决意特刊",
           "回音", "决意"):
        return "arc"
    # 角色页：左边「世间奇遇」是常驻池，**一直在**（老大 2026-11-24 确认）；左上角那个市集名字会滚动
    if has("世间奇遇", "进入棋盘", "电子人之梦", "破晓前", "集市分福"):
        return "role"
    if has("掷骰", "研募", "奇迹盒", "可随机获得"):
        return "inside"
    return ""


def nh_pool_title(rect, kind="role") -> str:
    """读当前卡池的名字。

    * 角色池：右上角大字（卡池名）+ 中间那个「S 真红」徽章（**角色名**）——
      切换后要等两秒才出角色名，两个都读进来，说「真红」还是说「破晓前」都能对上；
    * 弧盘池：左上那个大标题（回音特刊 / 决意特刊）。
    """
    if kind == "role":
        return _rows_text(rect, NH_ROLE_TITLE) + _rows_text(rect, NH_ROLE_BADGE)
    return _rows_text(rect, NH_ARC_TITLE)


def _name_hit(want: str, text: str) -> bool:
    """名字对没对上：先比字，再比拼音，最后容一个字之差（OCR 常把「厄尔沐」认成「曳尔沐」）。"""
    want = str(want or "").strip()
    text = str(text or "")
    if not want or not text:
        return False
    if want in text:
        return True
    try:
        from pypinyin import lazy_pinyin
        w = "".join(lazy_pinyin(want)).lower()
        t = "".join(lazy_pinyin(text)).lower()
        if w and w in t:
            return True
    except Exception:  # noqa: BLE001
        pass
    # 「容一个字」只对**短文本**（就是一个名字）生效。
    # 长文本（整张卡片几百字）里凑巧撞上两个字太容易——那会假匹配（老大 2026-11-25 报：
    # 在常驻池说切莉奈娅，她读到一堆卡片字就说「切好了」）
    # 只对**两个字**的名字在短文本里容一个字（三个字以上要求精确/拼音整串，
    # 不然「莉奈娅」会撞到别的卡池文字上，误报切好了）
    if len(want) == 2 and len(text) <= 8:
        hit = sum(1 for ch in want if ch in text)
        if hit >= 1:
            return True
    return False


def nh_switch_by_name(rect, name, kind="role", count=None, log=print):
    """按名字切卡池：挨个点，等 2 秒动画，再读名字对不对得上。

    返回 (ok, 用了第几个 / 或一句话)。名字比对用「互相包含」——「回音」也算对上「回音特刊」。
    """
    name = str(name or "").strip()
    if not name:
        return False, "没说切到哪个池子"
    n = int(count or (2 if kind == "arc" else 3))
    for idx in range(1, n + 1):
        ok, info = nh_banner_target(rect, index=idx, kind=kind, log=log)
        if not ok:
            return False, info
        click_at(int(info["x"]), int(info["y"]))
        time.sleep(2.6)          # 老大说的：切过去有两秒动画，之后才出名字
        title = nh_pool_title(rect, kind)
        if not title:
            time.sleep(1.0)
            title = nh_pool_title(rect, kind)
        log("[nh] 第%d个点完，标题读到「%s」（想切「%s」）" % (idx, title[:16], name))
        if _name_hit(name, title) or (title and title in name):
            return True, "切到「%s」了" % title
    return False, "三个都点过了，没对上「%s」" % name


def skip_target(rect, log=print):
    """算「跳过」该点哪儿：返回 (ok, {"x","y","label"} 或 一句错误话)。

    2026-11-24 老大定死的两条：
      * **只点一次**——再点一下就把结果页/界面退出去了，所以不做「连点三次」；
      * 「点不动就点 10 下屏幕」那个兜底**不要了**（用处不大，还容易误点）。
    真正点由桌宠完成（她会跑过去、抬手点下去），这里只负责「点哪儿」。

    **先认字、再按图标位置兜底**（2026-11-24 19:3x 老大报的）：
    原神右上角写的是「跳过 ▸」三个字（在右边留 18% 的地方），星铁只有一个 ▶| 图标
    （贴右边留 3%）。以前一律按星铁的图标位置点，在原神里就点到旁边去了。
    """
    if not rect:
        return False, "没找到游戏窗口"
    # 游戏不在前台就别认字了：截屏会截到上面的窗口（比如聊天窗里的「跳过」），
    # 认错点歪（2026-11-24 真机踩过）
    gw = find_game_window()
    if gw and foreground_hwnd() != gw:
        log("[skip] 游戏不在前台，先拎上来")
        focus_hwnd(gw)
        time.sleep(0.35)
        if foreground_hwnd() != gw:
            return False, "游戏不在前台，没敢点"
    sx, sy = _skip_corner(rect)
    if results_page_visible(rect):
        btn = find_close_button(rect)
        if btn:
            log("[skip] 已经在结果页，找到 叉 在 (%d,%d)，点它" % btn)
            return True, {"x": btn[0], "y": btn[1], "label": "关闭"}
        return True, {"x": sx, "y": sy, "label": "关闭"}
    # ① 窗口上方有没有「跳过」两个字（原神就有）——**先认字**，
    #    别再用「画面亮度」当闸：原神抽卡动画中间那团白光经常让平均亮度到 120 多，
    #    2026-11-24 20:0x 就是被这条闸挡下来的（她说「没找到抽卡动画」）。
    #    ⚠ 只信 **scale=2 那一档**的坐标：`_ocr_passes` 的第 2/3 档返回的是放大图里的坐标
    #    （实测同一行字，第 1 档 t=39、第 2 档 t=81）——拿它去点就会「点偏」。
    try:
        region = _win_frac(rect, 0.55, 0.0, 1.0, 0.16)
        for word in ("跳过", "跳過"):
            hit = ocr_find_proc(word, region=region, scale=2)
            if hit:
                cx, cy = int(hit[0]), int(hit[1])
                log("[skip] 认出「%s」在 (%d,%d)，点它" % (word, cx, cy))
                return True, {"x": cx, "y": cy, "label": "跳过"}
    except Exception as exc:  # noqa: BLE001
        log("[skip] 认「跳过」两个字失败（退回图标位置）：%s" % exc)
    if warp_page_visible(rect):
        return False, "现在停在跃迁页，没在抽卡动画里"
    # ② 没有「跳过」两个字，但右上角有那个白圆底 ✕ → 动画已经放完了（原神的结果页
    #    没有「结果展示」那行字，以前这条路直接判「没找到」，其实该点的就是这个 ✕）
    btn = find_close_button(rect)
    if btn:
        log("[skip] 没看到「跳过」，但右上角有结果页的 叉 (%d,%d)，点它" % btn)
        return True, {"x": btn[0], "y": btn[1], "label": "关闭"}
    # ③ 没字没叉（星铁那种纯图标）→ 按右上角图标的位置点
    #    原神是**写字**的那种：认不到就说明现在不在抽卡动画里，别瞎点右上角（会点到菜单）
    title = _window_title(gw) if gw else ""
    # 2026-12-12：蓝色星原也一样——认不到「跳过」就说明不在抽卡动画里，
    # 别按右上角图标盲点（那一带是「观测」页的功能图标，点到就换页了）
    if any(w in title for w in ("原神", "Genshin", "AzurPromilia", "蓝色星原")):
        return False, "没看到「跳过」两个字，现在应该不在抽卡动画里"
    # 星铁那种纯图标的：动画是黑星空（亮度 60 上下），画面很亮多半是菜单/商店，别瞎点
    if screen_mean_brightness(rect) > 150:
        return False, "画面太亮，不像抽卡动画，没敢点"
    log("[skip] 没认到字，按右上角图标位置点 (%d,%d)" % (sx, sy))
    return True, {"x": sx, "y": sy, "label": "跳过"}


def client_rect(hwnd: int):
    """窗口**客户区**的屏幕矩形 (l, t, r, b)；拿不到返回 None。

    2026-11-24 19:5x 老大报「点跳过点成最小化了」——根因就在这：
    游戏是 1920x1080 的客户区 + 一圈边框和标题栏（窗口 1938x1127，客户区从 (108,260) 开始）。
    以前按**窗口**矩形算坐标，y 就比真实内容低 38 像素 → 点「跳过」的时候落到标题栏上，
    正好按到最小化。所有游戏坐标现在都必须走客户区。
    """
    if not hwnd:
        return None
    try:
        import ctypes
        import ctypes.wintypes as wt

        u = ctypes.windll.user32
        cr = wt.RECT()
        if not u.GetClientRect(ctypes.c_void_p(int(hwnd)), ctypes.byref(cr)):
            return None
        pt = wt.POINT(0, 0)
        if not u.ClientToScreen(ctypes.c_void_p(int(hwnd)), ctypes.byref(pt)):
            return None
        w, h = cr.right - cr.left, cr.bottom - cr.top
        if w <= 0 or h <= 0:
            return None
        return (pt.x, pt.y, pt.x + w, pt.y + h)
    except Exception:  # noqa: BLE001
        return None


def _window_rect(hwnd: int):
    """某个窗口的屏幕矩形（拿不到返回 None）。"""
    if not hwnd:
        return None
    for h, _t, rect, _m in list_windows():
        if h == int(hwnd):
            return rect
    return None


def _window_title(hwnd: int) -> str:
    if not hwnd:
        return ""
    for h, t, _r, _m in list_windows():
        if h == int(hwnd):
            return str(t or "")
    return ""


def _is_own_window(hwnd: int, title: str) -> bool:
    """是不是她自己的窗口（气泡/桌宠/采集窗）——这些永远在最上面，不能当点击目标。"""
    return "泡泡" in str(title or "")


def front_real_window():
    """**最前面那个「不是她自己」的窗口** → (hwnd, rect, title)。

    老大 2026-11-24：*「随便点一下……要点在最前面的窗口里面，不点到其他地方
    （如果是她的对话窗口就需要找）」*——她的气泡/桌宠永远置顶，所以前台要是她自己的窗，
    就往下找第一个真正的应用窗口。
    """
    fg = foreground_hwnd()
    fg_title = _window_title(fg)
    if fg and not _is_own_window(fg, fg_title):
        r = client_rect(fg) or _window_rect(fg)
        if r and (r[2] - r[0]) > 120 and (r[3] - r[1]) > 80:
            return fg, r, fg_title
    for h, title, rect, mini in list_windows():
        if mini or _is_own_window(h, title):
            continue
        low = str(title or "").lower()
        if not title or "nvidia" in low or title == "Program Manager":
            continue
        r = client_rect(h) or rect
        if (r[2] - r[0]) < 120 or (r[3] - r[1]) < 80:
            continue
        return h, r, str(title)
    return 0, None, ""


def random_click_front(times: int = 1, log=print, rect=None) -> tuple:
    """「随便点一下」：在最前面那个窗口里随便点几下（不碰四角，免点进菜单/设置）。

    给了 `rect` 就点那块（「开始游戏」找不到按钮时，要在**游戏窗口**里点，不是最前窗口）。
    """
    if rect is None:
        hwnd, rect, title = front_real_window()
    else:
        title = "指定窗口"
    if not rect:
        return False, "没找到可以点的窗口"
    log("[click] 随便点：窗口「%s」" % str(title)[:18])
    import random as _random
    w, h = rect[2] - rect[0], rect[3] - rect[1]
    n = max(1, int(times))
    for _ in range(n):
        x = rect[0] + int(w * (0.28 + 0.44 * _random.random()))
        y = rect[1] + int(h * (0.28 + 0.44 * _random.random()))
        log("[click] 随便点 (%d,%d)" % (x, y))
        click_at(x, y)
        time.sleep(0.3)
    return True, "随便点了 %d 下" % n


# 「开始游戏」认这些字（一次 OCR 全认，别一个词跑一遍）
START_GAME_WORDS = ("开始游戏", "进入游戏", "点击开始", "开始游玩", "开始冒险",
                    "开始旅程", "进入", "开始", "出发")


def start_game_target(log=print):
    """「开始游戏」：窗口里**有没有「开始游戏 / 进入游戏」这种按钮**？

    有 → 返回那个按钮的坐标（让她跑过去点）；没有 → 就在最前面窗口里随便点一下。
    老大 2026-11-24：*「开始游戏先有没有进入游戏、开始游戏类似的按钮，没有再随便点一下。」*
    """
    # 有游戏窗口就认游戏那个（「开始游戏」按钮基本都在游戏/启动器里），
    # 没有再退回「最前面那个窗口」
    game_hwnd = find_game_window()
    if game_hwnd:
        if foreground_hwnd() != game_hwnd:
            focus_hwnd(game_hwnd)
            time.sleep(0.35)
        if foreground_hwnd() != game_hwnd:
            return False, "游戏拎不到前台，怕点错地方，没敢点"
        hwnd, rect, title = game_hwnd, _window_rect(game_hwnd), _window_title(game_hwnd)
    else:
        hwnd, rect, title = front_real_window()
    if not rect:
        return False, "没找到可以点的窗口"
    try:
        for rows in _ocr_passes(crop_game(rect)):
            for row in rows or []:
                text = str(row[0] or "")
                for word in START_GAME_WORDS:
                    if word in text:
                        # 行里只认出半行也能用：按行中心点
                        cx = row[1] + int(getattr(row[3], "x", 0) or 0) + rect[0]
                        cy = rect[1] + (
                            getattr(row[1], "x", None) and 0 or 0)
                        log("[start] 窗口「%s」里有「%s」，点它" % (title[:18], word))
                        return True, {"x": int(row[1] + rect[0]), "y": int(row[2] + rect[1]),
                                      "text": word, "hwnd": hwnd}
    except Exception as exc:  # noqa: BLE001
        log("[start] 认按钮失败（改成随便点）：%s" % exc)
    log("[start] 没看到「开始游戏」这类按钮，随便点一下")
    random_click_front(1, log=log, rect=rect)
    return True, {"random": True}


def zzz_enter_gacha(rect, bar=None, log=print) -> bool:
    """打开调频页：菜单里往右挪几下再 A，**每开一次都验证**。

    老大 2026-11-24 更正：进抽卡**就是右三下**（她之前老点两下所以点错）。
    所以先按 3，不对再试 2/4/1，每次开完都验证。
    """
    if zzz_on_gacha(rect):
        log("[gacha] 已经在调频页")
        return True
    for n in (3, 2, 4, 1):
        pad_press("b")
        time.sleep(0.6)
        if not zzz_open_menu(rect, bar, log=log):
            continue
        for _ in range(n):
            pad_press("right", hold=0.09)
            time.sleep(0.24)
        pad_press("a")
        time.sleep(1.9)
        if zzz_on_gacha(rect):
            log("[gacha] 右 %d 下 + A 进了调频页" % n)
            return True
        log("[gacha] 右 %d 下不对，换一个次数" % n)
    return False


def pad_stick(dx: float = 0.0, dy: float = 0.0, hold: float = 0.15) -> bool:
    """推左摇杆（dx/dy 取 -1~1，dy 正数是上）。十字键不认的时候用它兜底。"""
    if not gamepad_available():
        return False
    try:
        import vgamepad as vg  # noqa: F401

        _pad.left_joystick(int(max(-1.0, min(1.0, dx)) * 32767),
                           int(max(-1.0, min(1.0, dy)) * 32767))
        _pad.update()
        time.sleep(hold)
        _pad.left_joystick(0, 0)
        _pad.update()
        time.sleep(0.2)
        return True
    except Exception as exc:  # noqa: BLE001
        print("[pad] 摇杆失败：%s" % exc, flush=True)
        return False


def zzz_banner_next(rect, direction: str = "down", log=print) -> bool:
    """切到下一个卡池，并**确认画面真的变了**。

    2026-11-24 改：判断「换没换」从「左边一小块图的像素」换成「右上标题文字」——
    那块图里有动态背景/悬停动画，永远不相等，所以以前每次都说「变了」，
    调用方以为按一下够了，其实白白多按两下（常驻池就是这么被跳过去的）。
    """
    before = zzz_title_text(rect)
    pad_press(direction, hold=0.12)
    time.sleep(1.0)
    after = zzz_title_text(rect)
    if after and after != before:
        return True
    log("[banner] 十字键「%s」后标题还是 %r，试摇杆" % (direction, after))
    pad_stick(0, -1 if direction == "down" else 1)
    time.sleep(1.0)
    after2 = zzz_title_text(rect)
    return bool(after2) and after2 != before


def focus_hwnd(hwnd: int) -> bool:
    """把某个窗口弄到前台（点之前用：不然点击会落到挡在前面的窗口上）。

    2026-11-24：光 AttachThreadInput 有时还是切不过去（前台锁定）。先敲一下 Alt
    解锁，再 SetForegroundWindow；还不行用 SwitchToThisWindow 兜底。
    """
    if not hwnd:
        return False
    try:
        front = int(_user32.GetForegroundWindow() or 0)
        if front == int(hwnd):
            return True
        _user32.ShowWindow(ctypes.c_void_p(int(hwnd)), 9)   # SW_RESTORE（最小化的先还原）
        try:
            _user32.keybd_event(0x12, 0, 0, 0)              # 敲一下 Alt，解前台锁定
            _user32.keybd_event(0x12, 0, 2, 0)
        except Exception:  # noqa: BLE001
            pass
        tid_f = _user32.GetWindowThreadProcessId(ctypes.c_void_p(front), None)
        tid_m = _kernel32.GetCurrentThreadId()
        attached = False
        try:
            if tid_f and tid_m and tid_f != tid_m:
                attached = bool(_user32.AttachThreadInput(tid_m, tid_f, True))
            _user32.SetForegroundWindow(ctypes.c_void_p(int(hwnd)))
            _user32.BringWindowToTop(ctypes.c_void_p(int(hwnd)))
        finally:
            if attached:
                _user32.AttachThreadInput(tid_m, tid_f, False)
        time.sleep(0.2)
        if int(_user32.GetForegroundWindow() or 0) == int(hwnd):
            return True
        try:
            _user32.SwitchToThisWindow(ctypes.c_void_p(int(hwnd)), True)   # 未文档化但好使
            time.sleep(0.25)
        except Exception:  # noqa: BLE001
            pass
        if int(_user32.GetForegroundWindow() or 0) == int(hwnd):
            return True
        # 最后一招：点一下它的标题栏。窗口模式下这是最像人的激活方式，
        # 而且比 SetForegroundWindow 可靠（前台锁挡不住真实鼠标点击）。
        try:
            r = _RECT()
            _user32.GetWindowRect(ctypes.c_void_p(int(hwnd)), ctypes.byref(r))
            if (r.right - r.left) > 100 and (r.bottom - r.top) > 60:
                click_at((r.left + r.right) // 2, r.top + 12)
                time.sleep(0.3)
        except Exception:  # noqa: BLE001
            pass
        if int(_user32.GetForegroundWindow() or 0) == int(hwnd):
            return True
        # 还不行就用 AttachThreadInput 硬挂到**目标线程**上再设一次前台
        try:
            tid_t = _user32.GetWindowThreadProcessId(ctypes.c_void_p(int(hwnd)), None)
            tid_m = _kernel32.GetCurrentThreadId()
            attached = False
            if tid_t and tid_m and tid_t != tid_m:
                attached = bool(_user32.AttachThreadInput(tid_m, tid_t, True))
            try:
                _user32.SetForegroundWindow(ctypes.c_void_p(int(hwnd)))
                _user32.BringWindowToTop(ctypes.c_void_p(int(hwnd)))
            finally:
                if attached:
                    _user32.AttachThreadInput(tid_m, tid_t, False)
            time.sleep(0.25)
        except Exception:  # noqa: BLE001
            pass
        return int(_user32.GetForegroundWindow() or 0) == int(hwnd)
    except Exception:  # noqa: BLE001
        return False


_focus_hwnd = focus_hwnd   # 老名字，别的地方可能还在用


def point_owner(x: int, y: int):
    """屏幕上这一点归谁：返回 (顶层hwnd, 进程号)。"""
    _child, root = window_at(x, y)
    return root, window_pid(root)


def smooth_move(x: int, y: int, steps: int = 0, delay: float = 0.0) -> None:
    """把光标**滑**到 (x, y)：从当前位置分几步插值，别一下闪现过去。

    老大 2026-11-25 06:3x：别固定 14 步——**按距离算，再加点随机**，
    不然每次一模一样，看着还是「程序在动」。
    """
    try:
        from ctypes import byref
        pt = _POINT()
        _user32.GetCursorPos(byref(pt))
        sx, sy = int(pt.x), int(pt.y)
    except Exception:  # noqa: BLE001
        try:
            _user32.SetCursorPos(int(x), int(y))
        except Exception:  # noqa: BLE001
            pass
        return
    dx, dy = int(x) - sx, int(y) - sy
    if abs(dx) < 3 and abs(dy) < 3:
        _user32.SetCursorPos(int(x), int(y))
        return
    if not steps:
        import math
        import random
        dist = math.hypot(dx, dy)
        # 大约每 40 像素一步，夹在 6~28 步之间，再 ±2 步抖动
        steps = int(dist / 40.0) + random.randint(-2, 3)
        steps = max(6, min(28, steps))
    if not delay:
        import random as _r
        delay = 0.009 + _r.random() * 0.006      # 每步 9~15ms，快慢不完全一样
    for i in range(1, steps + 1):
        t = i / float(steps)
        e = 1 - (1 - t) * (1 - t)          # ease-out：先快后慢
        try:
            _user32.SetCursorPos(int(sx + dx * e), int(sy + dy * e))
        except Exception:  # noqa: BLE001
            break
        time.sleep(delay)


def click_at(x: int, y: int, settle: float = 0.08, button: str = "left",
             expect_hwnd: int = 0) -> bool:
    """真实鼠标点一下（物理像素）。走 SendInput，游戏才认。

    点之前先确认「这一点现在归目标窗口」：
    - 还是她自己的窗（隐藏/穿透还没生效）→ 等一下重试；
    - 被别的程序压着（expect_hwnd 给了的话）→ 不点，返回 False，让她照实说。
    """
    try:
        pinned = _sv_pinned_hwnd()
        if pinned:
            if not _sv_pinned_front():
                print("[click] 寄念柜的目标游戏窗口切不到前台，不点", flush=True)
                return False
            expect_hwnd = pinned
        x, y = int(x), int(y)
        smooth_move(x, y)          # 2026-11-25 06:0x：滑过去，不瞬移
        time.sleep(settle)
        for _ in range(6):
            root, pid = point_owner(x, y)
            if not root or (pid != _own_pid and (not expect_hwnd or pid == window_pid(expect_hwnd))):
                break
            if pid != _own_pid and expect_hwnd:
                print("[click] 点(%d,%d)被别的窗口(%#x)挡住了，不点" % (x, y, root), flush=True)
                return False
            time.sleep(0.05)
        down = MOUSEEVENTF_RIGHTDOWN if button == "right" else MOUSEEVENTF_LEFTDOWN
        up = MOUSEEVENTF_RIGHTUP if button == "right" else MOUSEEVENTF_LEFTUP
        _send_mouse(down)
        time.sleep(0.06)
        _send_mouse(up)
        time.sleep(0.05)
        return True
    except Exception:  # noqa: BLE001
        return False


# 取消 = Esc：对话框里这个键永远认（UIA/OCR 都瞎了也能兜住）
_DIALOG_TITLES = ("另存为", "打开", "保存", "确认", "提示", "警告", "错误", "询问",
                  "重命名", "替换", "属性", "删除", "选择文件夹", "浏览文件夹")


def window_at_point(x: int, y: int) -> int:
    """这一点底下最外层的那个窗口（给「只给坐标的点击」补 hwnd 用）。"""
    try:
        h = int(_user32.WindowFromPoint(_POINT(int(x), int(y))) or 0)
    except Exception:  # noqa: BLE001
        return 0
    if not h:
        return 0
    try:
        root = int(_user32.GetAncestor(h, 2))     # GA_ROOT
        return root or h
    except Exception:  # noqa: BLE001
        return h


def find_dialog() -> int:
    """z 序里最靠前的那个对话框窗口（#32770 / 常见对话框标题）；没有返回 0。

    为什么不信「前台」：她自己的窗是置顶的，人在聊天窗里打字时前台是她、不是对话框；
    还有前台是桌面（Progman）的时候。按标题/类名在可见窗里找更靠谱。
    """
    try:
        for w in list_windows():
            hwnd, title = w[0], w[1]
            if not hwnd or window_pid(hwnd) == _own_pid:
                continue
            if "32770" in window_class(hwnd):
                return hwnd
            if title in _DIALOG_TITLES:
                return hwnd
    except Exception:  # noqa: BLE001
        pass
    return 0


def dialog_rect():
    """对话框的物理像素矩形；没有返回 None。"""
    hwnd = find_dialog()
    if not hwnd:
        return None
    try:
        rr = _RECT()
        _user32.GetWindowRect(ctypes.c_void_p(hwnd), ctypes.byref(rr))
        return (rr.left, rr.top, rr.right, rr.bottom)
    except Exception:  # noqa: BLE001
        return None


def looks_like_dialog() -> bool:
    """有没有对话框：前台是对话框，或者可见窗里有个像对话框的（Esc 才有「取消」的意思）。"""
    hwnd = foreground_hwnd()
    if hwnd and window_pid(hwnd) != _own_pid:
        if "32770" in window_class(hwnd):
            return True
        if any(w in window_title(hwnd) for w in _DIALOG_TITLES):
            return True
    return bool(find_dialog())


def foreground_info():
    """前台窗口：{hwnd, title, class, rect}；拿不到返回 None。"""
    hwnd = foreground_hwnd()
    if not hwnd:
        return None
    rect = None
    try:
        rr = _RECT()
        _user32.GetWindowRect(ctypes.c_void_p(hwnd), ctypes.byref(rr))
        rect = (rr.left, rr.top, rr.right, rr.bottom)
    except Exception:  # noqa: BLE001
        rect = None
    return {"hwnd": hwnd, "title": window_title(hwnd),
            "class": window_class(hwnd), "rect": rect}


def click_target_region():
    """OCR 应该看哪块：优先对话框，其次前台窗口，都没有就整屏（返回 None）。"""
    rect = dialog_rect()
    if rect:
        l, t, r, b = rect
        return (l - 8, t - 8, r + 8, b + 8)
    fg = foreground_info()
    if fg and fg.get("rect") and window_pid(fg["hwnd"]) != _own_pid:
        l, t, r, b = fg["rect"]
        if (r - l) > 60 and (b - t) > 40:
            return (l - 8, t - 8, r + 8, b + 8)
    return None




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


def _send_key_event(vk=0, scan=0, flags=0) -> int:
    inp = _INPUT(type=INPUT_KEYBOARD)
    inp.ki = _KEYBDINPUT(vk, scan, flags, 0, None)
    return int(_user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(_INPUT)) or 0)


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


KEYEVENTF_SCANCODE = 0x0008


def hotkey(keys, scan: bool = False) -> bool:
    """按组合键，比如 ["ctrl","s"] 或 ["enter"]。

    `scan=True`：发**硬件扫描码**而不是虚拟键。不少游戏（原神/绝区零这类）用的是
    Raw Input，只认扫描码；纯 VK 的 SendInput 它们当没看见——表现就是「她按了 Esc，
    游戏一点反应都没有」（2026-11-24 老大报的）。
    普通程序两种都认（系统会把扫描码翻成 VK），所以游戏里统一走 `scan=True`。
    """
    vks = [v for v in (_vk_of(k) for k in keys) if v]
    if not vks:
        return False
    try:
        if not _sv_pinned_front():
            print("[key] 寄念柜的目标游戏窗口切不到前台，不按键", flush=True)
            return False
        for vk in vks:
            if scan:
                sc = int(_user32.MapVirtualKeyW(vk, 0))   # MAPVK_VK_TO_VSC
                # VK 和扫描码一起发：读 Raw Input 的游戏认扫描码，读 WM_KEYDOWN 的
                # 程序认 VK——只发 wVk=0 的话，Ctrl+V 这种组合键在聊天框里没反应
                _send_key_event(vk, sc, KEYEVENTF_SCANCODE)
                time.sleep(0.012)
            else:
                _send_key_event(vk, 0, 0)
                time.sleep(0.012)
        time.sleep(0.01)
        for vk in reversed(vks):
            if scan:
                sc = int(_user32.MapVirtualKeyW(vk, 0))
                _send_key_event(vk, sc, KEYEVENTF_SCANCODE | KEYEVENTF_KEYUP)
                time.sleep(0.008)
            else:
                _send_key_event(vk, 0, KEYEVENTF_KEYUP)
                time.sleep(0.008)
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


def ocr_find(label: str, region=None, scale: int = 2):
    """截图 OCR 找文字。返回 (x, y, 匹配文字)；找不到 None。

    region 是 (left, top, right, bottom) 物理像素；不传就整屏。
    **scale**：先把图放大再 OCR。小按钮/小字（"确定""准备"这种 20px 以内）不放大基本认不出，
    放大 2 倍命中率明显上去（2026-11-23 老大报的「太小了识别不出来」）。
    """
    if not _OCR_OK or not label:
        return None
    import asyncio
    import tempfile
    from pathlib import Path

    from PIL import Image, ImageGrab

    off_x, off_y = 0, 0
    try:
        if region:
            im = ImageGrab.grab(bbox=tuple(int(v) for v in region))
            off_x, off_y = int(region[0]), int(region[1])
        else:
            im = ImageGrab.grab()
    except Exception:  # noqa: BLE001
        return None
    sc = max(1, int(scale or 1))
    if sc > 1:
        im = im.resize((im.width * sc, im.height * sc), Image.LANCZOS)
    tmp = Path(tempfile.gettempdir()) / "paopao_ocr.png"
    try:
        im.convert("RGB").save(tmp, "PNG")
        words = asyncio.run(_ocr_words_async(str(tmp)))
    except Exception:  # noqa: BLE001
        return None
    # 只认「整行就是这几个字」的：按钮文字短，避免把聊天里提到「保存」的那句当真。
    # 但控件上写的常常是「保存(S)」「取消(&C)」——先洗一遍再比，不然永远不相等
    # （2026-11-24 实测：图放大 2 倍能认出「取消」，认「保存(S)」整行还是比不中）。
    want = normalize_label(label).replace(" ", "")
    if not want:
        return None
    best = None
    for text, x, y, w, h in words:
        got = normalize_label(str(text or "")).replace(" ", "")
        if not got or len(got) > 12:
            continue
        exact = got == want
        loose = (not exact) and len(want) >= 2 and want in got and len(got) <= len(want) + 3
        if not (exact or loose):
            continue
        score = (2 if exact else 1) * 100 - len(got)
        if best is None or score > best[0]:
            best = (score, text, x + w // 2, y + h // 2)
    if best is None:
        return None
    return (off_x + best[2] / sc, off_y + best[3] / sc, best[1])



# ---------------- 开程序 / 激活窗口（2026-11-23 加的，给「帮我开个软件 / 点游戏按钮」用） ----------------

_shell32 = ctypes.windll.shell32


class _RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


# 64 位下 HWND 是指针，不声明 argtypes 会被 ctypes 当 c_int 截断 —— 句柄一大就
# 「这个窗口不存在」，列表直接空掉（2026-11-23 查了半天就是这个）
_WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
_user32.EnumWindows.argtypes = [_WNDENUMPROC, ctypes.c_void_p]
_user32.EnumWindows.restype = ctypes.c_bool
_user32.IsWindowVisible.argtypes = [ctypes.c_void_p]
_user32.IsWindowVisible.restype = ctypes.c_bool
_user32.GetWindowTextLengthW.argtypes = [ctypes.c_void_p]
_user32.GetWindowTextLengthW.restype = ctypes.c_int
_user32.GetWindowTextW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
_user32.GetWindowTextW.restype = ctypes.c_int
_user32.GetWindowRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(_RECT)]
_user32.GetWindowRect.restype = ctypes.c_bool
_user32.GetClassNameW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
_user32.GetClassNameW.restype = ctypes.c_int
_user32.IsIconic.argtypes = [ctypes.c_void_p]
_user32.IsIconic.restype = ctypes.c_bool
_user32.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
_user32.SetForegroundWindow.argtypes = [ctypes.c_void_p]
_user32.BringWindowToTop.argtypes = [ctypes.c_void_p]
_user32.SwitchToThisWindow.argtypes = [ctypes.c_void_p, ctypes.c_bool]
_user32.GetForegroundWindow.restype = ctypes.c_void_p
_user32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
_user32.GetWindowThreadProcessId.restype = ctypes.c_ulong


_SKIP_CLASSES = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd",
                 "Windows.UI.Core.CoreWindow", "ApplicationFrameWindow"}


def list_windows(min_w: int = 80, min_h: int = 40):
    """所有带标题的可见顶层窗口：[(hwnd, 标题, (l, t, r, b), 是否最小化)]，按 z 序从前到后。"""
    out = []
    proc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def _cb(hwnd, _lparam):
        try:
            if not _user32.IsWindowVisible(hwnd):
                return True
            n = _user32.GetWindowTextLengthW(hwnd)
            if n <= 0:
                return True
            buf = ctypes.create_unicode_buffer(n + 1)
            _user32.GetWindowTextW(hwnd, buf, n + 1)
            title = (buf.value or "").strip()
            if not title:
                return True
            r = _RECT()
            _user32.GetWindowRect(hwnd, ctypes.byref(r))
            if (r.right - r.left) < min_w or (r.bottom - r.top) < min_h:
                return True
            cls = ctypes.create_unicode_buffer(256)
            _user32.GetClassNameW(hwnd, cls, 256)
            if (cls.value or "") in _SKIP_CLASSES:
                return True
            out.append((int(hwnd), title, (r.left, r.top, r.right, r.bottom),
                        bool(_user32.IsIconic(hwnd))))
        except Exception:  # noqa: BLE001
            pass
        return True

    _user32.EnumWindows(proc(_cb), 0)
    return out


class _LVITEMW(ctypes.Structure):
    """ListView 的 LVITEMW（64 位 x64 布局，88 字节）。"""
    _fields_ = [
        ("mask", ctypes.c_uint), ("iItem", ctypes.c_int), ("iSubItem", ctypes.c_int),
        ("state", ctypes.c_uint), ("stateMask", ctypes.c_uint),
        ("pszText", ctypes.c_void_p), ("cchTextMax", ctypes.c_int),
        ("iImage", ctypes.c_int), ("lParam", ctypes.c_void_p),
        ("iIndent", ctypes.c_int), ("iGroupId", ctypes.c_int),
        ("cColumns", ctypes.c_uint), ("puColumns", ctypes.c_void_p),
        ("piColFmt", ctypes.c_void_p), ("iGroup", ctypes.c_int),
    ]


def _desktop_listview_hwnds() -> list:
    """桌面的图标列表窗（SysListView32）句柄。贴纸/壁纸软件下可能挂在 WorkerW 里。"""
    _user32.FindWindowW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p]
    _user32.FindWindowW.restype = ctypes.c_void_p
    _user32.FindWindowExW.argtypes = [ctypes.c_void_p, ctypes.c_void_p,
                                      ctypes.c_wchar_p, ctypes.c_wchar_p]
    _user32.FindWindowExW.restype = ctypes.c_void_p
    out = []

    def _pick(parent) -> None:
        dv = _user32.FindWindowExW(ctypes.c_void_p(parent), None, "SHELLDLL_DefView", None)
        if dv:
            lv = _user32.FindWindowExW(ctypes.c_void_p(dv), None, "SysListView32", None)
            if lv:
                out.append(int(lv))

    prog = _user32.FindWindowW("Progman", None)
    if prog:
        _pick(prog)
    if not out:
        proc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

        def _cb(hwnd, _lp):
            try:
                cls = ctypes.create_unicode_buffer(64)
                _user32.GetClassNameW(hwnd, cls, 64)
                if cls.value == "WorkerW":
                    _pick(hwnd)
            except Exception:  # noqa: BLE001
                pass
            return True

        _user32.EnumWindows(proc(_cb), 0)
    return out


def desktop_icon_positions() -> dict:
    """桌面图标显示名 → 图标格子中心（物理像素坐标）。

    2026-12-15 晚：老大要「桌面有新东西，她跑过去看一看」。
    图标位置只有 explorer 的桌面 SysListView32 知道；这里跨进程读它的
    LVITEM 文本 + LVM_GETITEMPOSITION，所以**桌面被窗口盖住也照样能定位**。
    拿不到（权限/桌面图标关着/不是资源管理器桌面）就返回 {}，调用方自行兜底。
    """
    out: dict = {}
    try:
        k32 = ctypes.windll.kernel32
        k32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_bool, ctypes.c_uint32]
        k32.OpenProcess.restype = ctypes.c_void_p
        k32.VirtualAllocEx.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t,
                                       ctypes.c_uint32, ctypes.c_uint32]
        k32.VirtualAllocEx.restype = ctypes.c_void_p
        k32.WriteProcessMemory.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                                           ctypes.c_size_t, ctypes.c_void_p]
        k32.WriteProcessMemory.restype = ctypes.c_bool
        k32.ReadProcessMemory.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                                          ctypes.c_size_t, ctypes.c_void_p]
        k32.ReadProcessMemory.restype = ctypes.c_bool
        k32.VirtualFreeEx.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t,
                                      ctypes.c_uint32]
        k32.VirtualFreeEx.restype = ctypes.c_bool
        k32.CloseHandle.argtypes = [ctypes.c_void_p]
        _user32.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t,
                                         ctypes.c_void_p]
        _user32.SendMessageW.restype = ctypes.c_ssize_t
        _user32.ClientToScreen.argtypes = [ctypes.c_void_p, ctypes.POINTER(_POINT)]
        _user32.ClientToScreen.restype = ctypes.c_bool
        lvitem_sz = ctypes.sizeof(_LVITEMW)
        text_chars = 512
        for lv in _desktop_listview_hwnds():
            pid = ctypes.c_ulong(0)
            _user32.GetWindowThreadProcessId(ctypes.c_void_p(lv), ctypes.byref(pid))
            h = k32.OpenProcess(0x0008 | 0x0010 | 0x0020, False, int(pid.value))
            if not h:
                continue
            remote_item = remote_text = remote_pt = 0
            try:
                n = int(_user32.SendMessageW(ctypes.c_void_p(lv), 0x1004, 0, None) or 0)
                if n <= 0 or n > 400:
                    continue
                remote_item = k32.VirtualAllocEx(h, None, lvitem_sz, 0x3000, 0x04)
                remote_text = k32.VirtualAllocEx(h, None, text_chars * 2, 0x3000, 0x04)
                remote_pt = k32.VirtualAllocEx(h, None, 8, 0x3000, 0x04)
                if not (remote_item and remote_text and remote_pt):
                    continue
                for i in range(n):
                    it = _LVITEMW()
                    it.mask = 0x0001          # LVIF_TEXT
                    it.iItem = i
                    it.iSubItem = 0
                    it.pszText = remote_text
                    it.cchTextMax = text_chars
                    k32.WriteProcessMemory(h, remote_item, ctypes.byref(it), lvitem_sz, None)
                    if _user32.SendMessageW(ctypes.c_void_p(lv), 0x1073, i,
                                            remote_item) <= 0:
                        continue
                    buf = ctypes.create_unicode_buffer(text_chars)
                    k32.ReadProcessMemory(h, remote_text, buf, text_chars * 2, None)
                    name = (buf.value or "").strip()
                    if not name:
                        continue
                    _user32.SendMessageW(ctypes.c_void_p(lv), 0x1010, i, remote_pt)
                    pt = _POINT()
                    k32.ReadProcessMemory(h, remote_pt, ctypes.byref(pt), 8, None)
                    _user32.ClientToScreen(ctypes.c_void_p(lv), ctypes.byref(pt))
                    # 图标格子中心（125% 缩放时约 93x122，取半个格子；走位用它当目标点）
                    out.setdefault(name, (int(pt.x) + 46, int(pt.y) + 60))
            finally:
                for addr in (remote_item, remote_text, remote_pt):
                    if addr:
                        k32.VirtualFreeEx(h, addr, 0, 0x8000)
                k32.CloseHandle(h)
    except Exception:  # noqa: BLE001
        pass
    return out


# 游戏名 → 窗口标题里可能出现的写法（2026-12-12：蓝色星原国服窗口标题是英文 AzurPromilia，
# 卡片里写 `{"focus": "蓝色星原"}` 按标题找不到窗口，得先翻一下这张表）
_WINDOW_ALIASES = (
    ("蓝色星原", ("azurpromilia", "azur promilia", "蓝色星原", "蓝原", "旅谣")),
    ("原神", ("原神", "genshin")),
    ("崩坏", ("崩坏", "星穹铁道", "star rail", "starrail")),
    ("绝区零", ("绝区零", "zenless")),
    ("异环", ("异环", "neverness")),
    ("鸣潮", ("鸣潮", "wuthering")),
    ("星布谷地", ("petitplanet", "petit planet", "星布谷地", "星布谷")),
)


def _window_keys(want: str) -> list:
    """把「蓝色星原」这种游戏名翻成窗口标题里可能出现的几个词。"""
    keys = [want]
    for canon, alts in _WINDOW_ALIASES:
        if canon in want or (len(want) >= 2 and want in canon):
            keys.extend(a for a in alts if a not in keys)
    return keys


def find_window(title: str):
    """按标题模糊找窗口（不区分大小写），返回 (hwnd, 标题, rect) 或 None。

    2026-12-12 加了一步：直名找不到就按 `_WINDOW_ALIASES` 把游戏名翻成标题关键词再找
    （蓝色星原 → AzurPromilia）。
    2026-12-13 修「切前台切错窗」：DSH 自己的窗口标题里也有「蓝色星原」四个字，
    以前只要标题包含就收，结果 `focus: 蓝色星原` 把编辑器切到前台了（真机：
    `[focus] 找到=0x1e075e ... 现在前台='蓝色星原桌宠抽卡切换 — DeepSeek Harness'`）。
    现在**优先认别名表里的专有词**（azurpromilia），只命中中文名的排后面。
    """
    want = str(title or "").strip().lower()
    if not want:
        return None
    keys = [k for k in _window_keys(str(title or "").strip()) if k]
    scored = []
    for w in list_windows():
        t = (w[1] or "").lower()
        best = None
        for k in keys:
            kl = k.lower()
            if kl and kl in t:
                # 0 = 命中别名专有词（azurpromilia/genshin…）；1 = 只是中文名对得上
                best = 0 if kl != want else 1
                break
        if best is None:
            continue
        scored.append((best, len(w[1]), w))
    if not scored:
        return None
    scored.sort(key=lambda z: (z[0], z[1]))
    w = scored[0][2]
    return w[0], w[1], w[2]


_SHELL_APP = None


def _app_activate(title: str) -> bool:
    """用系统自带的 AppActivate 切前台（比 SetForegroundWindow 好使，不受前台锁定）。"""
    global _SHELL_APP
    try:
        if _SHELL_APP is None:
            import comtypes.client
            _SHELL_APP = comtypes.client.CreateObject("WScript.Shell")
        return bool(_SHELL_APP.AppActivate(str(title)))
    except Exception:  # noqa: BLE001
        return False


def focus_window(title: str, wait: float = 0.45) -> bool:
    """把窗口切到前台（最小化的先还原）。

    顺序：AppActivate（系统逻辑，最稳）→ Alt 解锁 + AttachThreadInput + SetForegroundWindow
    → SwitchToThisWindow 兜底。切不成功就返回 False，调用方**不要**盲点——
    点到别的窗口上比不点更糟。
    """
    hit = find_window(title)
    if not hit:
        return False
    hwnd, real_title = hit[0], hit[1]
    try:
        if _user32.IsIconic(hwnd):
            _user32.ShowWindow(hwnd, 9)   # SW_RESTORE
        else:
            _user32.ShowWindow(hwnd, 5)   # SW_SHOW
        # 敲一下 Alt 解锁前台锁定，再把本线程挂到前台线程上（纯 ctypes，不碰 COM）
        _user32.keybd_event(0x12, 0, 0, 0)
        _user32.keybd_event(0x12, 0, 2, 0)
        front = _user32.GetForegroundWindow()
        tid_f = _user32.GetWindowThreadProcessId(front, None)
        tid_m = _kernel32.GetCurrentThreadId()
        attached = False
        try:
            if tid_f and tid_m and tid_f != tid_m:
                attached = bool(_user32.AttachThreadInput(tid_m, tid_f, True))
            _user32.SetForegroundWindow(hwnd)
            _user32.BringWindowToTop(hwnd)
        finally:
            if attached:
                _user32.AttachThreadInput(tid_m, tid_f, False)
        time.sleep(max(0.0, float(wait)))
        if int(_user32.GetForegroundWindow()) == int(hwnd):
            return True
        _user32.SwitchToThisWindow(hwnd, True)   # 未文档化，但对「死活切不过去」有效
        time.sleep(max(0.0, float(wait)))
        return int(_user32.GetForegroundWindow()) == int(hwnd)
    except Exception:  # noqa: BLE001
        return False


def _lnk_dirs():
    up = os.environ.get("USERPROFILE", "")
    pub = os.environ.get("PUBLIC", r"C:\Users\Public")
    appdata = os.environ.get("APPDATA", "")
    progdata = os.environ.get("PROGRAMDATA", r"C:\ProgramData")
    return [os.path.join(up, "Desktop"),
            os.path.join(pub, "Desktop"),
            os.path.join(appdata, "Microsoft", "Windows", "Start Menu", "Programs"),
            os.path.join(progdata, "Microsoft", "Windows", "Start Menu", "Programs")]


def find_shortcut(name: str) -> str:
    """在桌面 / 开始菜单里按文件名找 .lnk（先精确再包含）。"""
    want = str(name or "").strip().lower()
    if not want:
        return ""
    loose = []
    for d in _lnk_dirs():
        if not os.path.isdir(d):
            continue
        for root, _dirs, files in os.walk(d):
            for f in files:
                if not f.lower().endswith(".lnk"):
                    continue
                stem = os.path.splitext(f)[0]
                full = os.path.join(root, f)
                if stem.lower() == want:
                    return full
                if want in stem.lower():
                    loose.append((len(stem), full))
    loose.sort()
    return loose[0][1] if loose else ""


_APP_ALIASES = {
    "记事本": "notepad.exe",
    "文本编辑器": "notepad.exe",
    "计算器": "calc.exe",
    "画图": "mspaint.exe",
    "资源管理器": "explorer.exe",
    "文件管理器": "explorer.exe",
    "我的电脑": "explorer.exe",
    "任务管理器": "taskmgr.exe",
    "控制面板": "control.exe",
    "命令提示符": "cmd.exe",
    "终端": "wt.exe",
    "设置": "ms-settings:",
    "系统设置": "ms-settings:",
    "浏览器": "msedge.exe",
    "edge": "msedge.exe",
    "chrome": "chrome.exe",
}


def open_app(name: str):
    """开一个程序（不让她跑过去）：桌面/开始菜单快捷方式 → 常用别名 → 交给 shell。

    返回 (ok, 说明)。说明里带真实路径，出问题时能看出来开的是什么。
    """
    name = str(name or "").strip().strip('"“”')
    if not name:
        return False, "没说开哪个"
    if os.path.isfile(name):
        target = name
    else:
        lnk = find_shortcut(name)
        if lnk:
            target = lnk
        else:
            target = _APP_ALIASES.get(name, name)
    try:
        h = int(_shell32.ShellExecuteW(
            None, "open", target, None,
            os.path.dirname(target) if os.path.isfile(target) else None, 1))
        if h > 32:
            time.sleep(1.2)   # 等它把窗口开出来，后面要点按钮才不会扑空
            return True, target
        return False, "系统返回 %d" % h
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)


_CREATE_NO_WINDOW = 0x08000000


def ocr_find_proc(label: str, region=None, timeout: float = 12.0, scale: int = 2):
    """在**干净的子进程**里跑 OCR。默认放大 2 倍——对话框按钮的字 14~16px，
    原尺寸 OCR 基本认不出（2026-11-24 实测：`取消` scale=1 是 None、scale=2 才命中）。

    为什么不在进程内跑：桌宠是 Qt 进程，Qt 自己会初始化 COM/OLE；winsdk（WinRT OCR）
    在同进程的后台线程里再初始化一次就会炸（"python311.dll conflicts"）。
    子进程每次多花 ~150ms 启动，换的是不打架。
    """
    import json
    import subprocess
    import sys as _sys

    args = [_sys.executable, os.path.abspath(__file__), "--ocr", str(label),
            "--scale", str(max(1, int(scale or 1)))]
    if region:
        args += ["--region", ",".join(str(int(v)) for v in region)]
    try:
        p = subprocess.run(args, capture_output=True, timeout=timeout,
                           creationflags=_CREATE_NO_WINDOW)
        for line in reversed((p.stdout or b"").decode("utf-8", "ignore").splitlines()):
            line = line.strip()
            if line.startswith("{"):
                hit = json.loads(line).get("hit")
                return tuple(hit) if hit else None
    except Exception:  # noqa: BLE001
        pass
    return None


if __name__ == "__main__":
    import json
    import sys

    sys.stdout.reconfigure(encoding="utf-8")
    if "--rows" in sys.argv:
        # 整片 OCR 的所有行（给「看菜单焦点」这种用），同样在子进程里跑
        region = None
        if "--region" in sys.argv:
            j = sys.argv.index("--region")
            region = tuple(int(v) for v in sys.argv[j + 1].split(","))
        sc_scale = 2
        if "--scale" in sys.argv:
            j = sys.argv.index("--scale")
            sc_scale = int(sys.argv[j + 1])
        print(json.dumps({"rows": _ocr_rows_local(region, sc_scale)}, ensure_ascii=False))
        raise SystemExit(0)
    if "--image" in sys.argv:
        # 认**一张已经存好的图**（桌宠把游戏窗口截下来存盘，再叫子进程来认）
        idx = sys.argv.index("--image")
        path = sys.argv[idx + 1] if len(sys.argv) > idx + 1 else ""
        rows = []
        if path and _OCR_OK:
            import asyncio as _aio

            try:
                rows = [list(r) for r in _aio.run(_ocr_words_async(path))]
            except Exception as exc:  # noqa: BLE001
                print("[ocr] 子进程认图失败：%s" % exc, flush=True)
                rows = []
        print(json.dumps({"rows": rows}, ensure_ascii=False))
        raise SystemExit(0)
    if "--ocr" in sys.argv:
        idx = sys.argv.index("--ocr")
        label = sys.argv[idx + 1] if len(sys.argv) > idx + 1 else ""
        region = None
        if "--region" in sys.argv:
            j = sys.argv.index("--region")
            region = tuple(int(v) for v in sys.argv[j + 1].split(","))
        sc_scale = 2
        if "--scale" in sys.argv:
            j = sys.argv.index("--scale")
            sc_scale = int(sys.argv[j + 1])
        hit = ocr_find(label, region, scale=sc_scale)
        print(json.dumps({"hit": list(hit) if hit else None}, ensure_ascii=False))
        raise SystemExit(0)
    if "--find" in sys.argv:
        idx = sys.argv.index("--find")
        label = sys.argv[idx + 1] if len(sys.argv) > idx + 1 else ""
        print(json.dumps(find_target_ex(label), ensure_ascii=False))
        raise SystemExit(0)
    print("foreground:", foreground_info())
    print("find 确定:", find_target("确定"))
