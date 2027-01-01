# -*- coding: utf-8 -*-
"""《崩坏：星穹铁道》活动「列车贪吃派对」网页版的屏幕读写。

只做这一款网页游戏的事，不碰星布谷地的函数和坐标：
- 找 Edge/Chrome 里标题带「列车贪吃派对」的窗口；
- 截窗口客户区，读右侧「对话回顾」面板（金色角色名 + 白色正文）；
- 定位底部「随时发言，可以@对应玩家」输入框和「发送」按钮；
- 用剪贴板粘贴一句，点发送，并回读面板确认发出。

浏览器是 Chromium，PrintWindow(PW_CLIENTONLY|PW_RENDERFULLCONTENT) 正常能截到，
截不到时才在目标窗口真的在前台的情况下退回屏幕抓取。
"""
from __future__ import annotations

import os
import random
import re
import time
import ctypes
from collections import Counter
from difflib import SequenceMatcher
from typing import Iterable

import screen_clicker as sc

GAME_TITLE_HINTS = ("列车贪吃派对", "列车吃货派对")
OWN_TITLE_HINTS = ("泡泡", "菜单", "桌宠")

# 游戏画面（不含浏览器标签栏之外的桌面）的比例；来自老大 2026-12-29 05:02 的实机截图。
# 略留边，纵向把右侧面板标题和底部输入条包住。
TRAIN_PANEL_BOX = (0.755, 0.13, 0.92, 0.66)     # 右边留掉滚动条，别把滑块上的数字认进最后一句
TRAIN_INPUT_BOX = (0.18, 0.88, 0.66, 0.945)     # 只看底部输入条，不把上面紫色推荐语混进来
SEND_CONFIRM_SECONDS = 8.0                       # 点发送后等面板真出现这句的最长时间
SEND_POLL_SECONDS = 0.4

# 当前模式/将来其他 AI 的固定称呼。解析时优先按已知名字切，不把正文里的冒号误当说话人。
SPEAKER_NAMES = (
    "开拓者", "火花", "流萤", "银狼", "三月七", "爻光", "丹恒", "星期日",
    "刃", "卡芙卡", "砂金", "归寂", "花火", "桑博",
)


def _norm_text(s) -> str:
    return re.sub(r"\s+", "", str(s or ""))


def find_game_window() -> int:
    """找正在开「列车贪吃派对」的浏览器主窗口；没有返回 0。"""
    try:
        wins = sc.list_windows(min_w=700, min_h=400)
    except Exception:  # noqa: BLE001
        return 0
    for item in wins:
        try:
            hwnd, title = int(item[0]), str(item[1] or "")
        except Exception:  # noqa: BLE001
            continue
        if any(w in title for w in OWN_TITLE_HINTS):
            continue
        if any(w in title for w in GAME_TITLE_HINTS):
            return hwnd
    return 0


def rect_for(hwnd: int):
    """窗口客户区的屏幕矩形 (l, t, r, b)。"""
    if not hwnd:
        return None
    return sc.client_rect(hwnd) or sc._window_rect(hwnd)


def focus_game(hwnd: int) -> bool:
    """把《列车贪吃派对》窗口拉到前台，但**不改它的最大化/正常窗口状态**。

    2026-12-29 老大反馈每次开聊都把 Edge 从最大化变成窗口化。根因是
    screen_clicker.focus_hwnd 无条件 ShowWindow(SW_RESTORE)；SW_RESTORE 对
    已经最大化的窗口会把它还原成普通窗口。这里只在窗口最小化（IsIconic）时
    恢复，已经最大化/普通窗口只做前台切换。
    """
    try:
        hwnd = int(hwnd or 0)
        if not hwnd:
            return False
        u, k = sc._user32, sc._kernel32
        if not bool(u.IsWindowVisible(ctypes.c_void_p(hwnd))):
            return False
        if bool(u.IsIconic(ctypes.c_void_p(hwnd))):
            u.ShowWindow(ctypes.c_void_p(hwnd), 9)       # 仅最小化时还原到之前状态
            time.sleep(0.15)
        if int(u.GetForegroundWindow() or 0) == hwnd:
            return True
        fg = int(u.GetForegroundWindow() or 0)
        tid_fg = u.GetWindowThreadProcessId(ctypes.c_void_p(fg), None) if fg else 0
        tid_me = k.GetCurrentThreadId()
        attached = False
        try:
            if fg and tid_fg and tid_fg != tid_me:
                attached = bool(u.AttachThreadInput(tid_me, tid_fg, True))
            u.SetForegroundWindow(ctypes.c_void_p(hwnd))
            u.BringWindowToTop(ctypes.c_void_p(hwnd))
        finally:
            if attached:
                u.AttachThreadInput(tid_me, tid_fg, False)
        time.sleep(0.2)
        if int(u.GetForegroundWindow() or 0) == hwnd:
            return True
        try:
            u.SwitchToThisWindow(ctypes.c_void_p(hwnd), True)
            time.sleep(0.25)
        except Exception:  # noqa: BLE001
            pass
        return int(u.GetForegroundWindow() or 0) == hwnd
    except Exception:  # noqa: BLE001
        return False


def _client_image(hwnd: int, rect):
    """只要客户区；尽量从窗口截图拿（被别的窗口挡着也能读），拿不到再看前台。"""
    img = None
    try:
        img = sc.grab_window(hwnd)
    except Exception:  # noqa: BLE001
        img = None
    if img is not None:
        cw, ch = int(rect[2] - rect[0]), int(rect[3] - rect[1])
        if cw > 0 and ch > 0:
            # PrintWindow(PW_CLIENTONLY) 把客户区画在整窗位图的左上角；多出来的右边/下边不要。
            img = img.crop((0, 0, min(img.width, cw), min(img.height, ch)))
        try:
            lo, hi = img.convert("L").getextrema()
            if hi - lo < 8:       # 黑图/纯色图，PrintWindow 这次没拿到内容
                img = None
        except Exception:  # noqa: BLE001
            pass
    if img is None:
        # 只有目标窗口真的在前台才抓屏幕，绝不把别的窗口文字当游戏内容。
        try:
            if int(sc.foreground_hwnd() or 0) != int(hwnd):
                return None
            from PIL import ImageGrab
            img = ImageGrab.grab(bbox=rect)
        except Exception:  # noqa: BLE001
            return None
    return img


def _row_name_is_yellow(img, row) -> bool:
    """这一行左边是不是游戏里那种金黄色的说话人名字。

    2026-12-29 老大：只有左边黄色的名字才是她们发的。白色正文里就算出现
    「花火：」也不能当成新发言人。真实截图量过：名字行左侧黄像素很多，
    正文/标题/滚动条碎片一个都没有。读不到颜色时交给调用方兜底。
    """
    try:
        left, top, w, h = (float(row[i]) for i in (1, 2, 3, 4))
        if w <= 0 or h <= 0:
            return False
        # 只看一行的左段（名字 + 冒号）；不扫整行，避免正文里的黄字干扰。
        scan_w = min(w, max(100.0, h * 4.5))
        box = (max(0, int(left)), max(0, int(top)),
               min(img.width, int(left + scan_w)), min(img.height, int(top + h)))
        if box[2] <= box[0] or box[3] <= box[1]:
            return False
        px = img.crop(box).convert("RGB").getdata()
        yellow = 0
        total = 0
        for r, g, b in px:
            total += 1
            if r >= 170 and g >= 120 and b <= 175 and (r - b) >= 45:
                yellow += 1
        return yellow >= 60 and total > 0 and (yellow / total) >= 0.03
    except Exception:  # noqa: BLE001
        return False


def _ocr_region(hwnd: int, rect, box, scale: int = 2, annotate_names: bool = False):
    """认一个按客户区比例给的区域，返回 (rows, 区域屏幕左上角坐标)。

    rows 是 screen_clicker.ocr_rows_in_image 的 (文字, left, top, w, h)；
    left/top 是相对这个区域裁剪图的坐标。
    annotate_names=True 时每行多第 6 项：左侧名字是否为黄色（说话人）。
    """
    if not hwnd or not rect:
        return [], None
    img = _client_image(hwnd, rect)
    if img is None:
        return [], None
    l, t, r, b = sc._win_frac(rect, *box)
    cw, ch = int(rect[2] - rect[0]), int(rect[3] - rect[1])
    lx0, ly0 = max(0, int(l - rect[0])), max(0, int(t - rect[1]))
    lx1, ly1 = min(img.width, int(r - rect[0]), cw), min(img.height, int(b - rect[1]), ch)
    if lx1 <= lx0 or ly1 <= ly0:
        return [], None
    crop = img.crop((lx0, ly0, lx1, ly1))
    rows = sc.ocr_rows_in_image(crop, None, int(scale or 2))
    if annotate_names:
        rows = [tuple(r[:5]) + (_row_name_is_yellow(crop, r),) for r in rows]
    return rows, (int(rect[0] + lx0), int(rect[1] + ly0))


def parse_messages(rows: Iterable) -> list[dict]:
    """把右侧「对话回顾」的 OCR 行拼成 [{"who","text"}]。

    名字与第一行正文通常在同一条 OCR 里（如「火花：@开拓者没错没」），
    后续换行是没有名字的，接到上一条后面。面板顶部被滚出半截的残行直接忽略。
    """
    names = sorted(SPEAKER_NAMES, key=len, reverse=True)
    pat = re.compile(r"^(" + "|".join(re.escape(n) for n in names) + r")\s*[:：]\s*(.*)$")
    rows = sorted(list(rows or []), key=lambda r: (float(r[2]), float(r[1])))
    out: list[dict] = []
    cur = None
    cur_left = 0.0
    last_top = 0.0
    for row in rows:
        try:
            txt = _norm_text(row[0])
            left = float(row[1])
            top = float(row[2])
            h = float(row[4])
        except Exception:  # noqa: BLE001
            continue
        if not txt:
            continue
        m = pat.match(txt)
        # read_messages 会给每行附上颜色判断（第 6 项）。第 6 项为 False 说明这行左边
        # 不是黄色名字（白色正文里出现「花火：」之类），只能接到上一条，不能开新发言。
        # 没有第 6 项时（测试/静态样例）沿用原来的文字规则。
        name_ok = True
        try:
            if len(row) > 5:
                name_ok = bool(row[5])
        except Exception:  # noqa: BLE001
            name_ok = True
        if m and name_ok:
            cur = {"who": m.group(1), "text": m.group(2).strip()}
            out.append(cur)
            cur_left = left
            last_top = top
        elif cur is not None:
            # 只接同一条消息的换行：文字列要和名字对齐，而且紧挨着上一行。
            # 2026-12-29 实机：滚动条被 OCR 成「0」、左边栏的「已/伙」也混进正文，
            # 让每次读到的句子都不一样，进而把旧消息当新消息重复触发回复。
            same_col = abs(left - cur_left) <= max(30.0, h * 1.2)
            near_line = (top - last_top) <= max(60.0, h * 2.4)
            if same_col and near_line:
                cur["text"] = (cur.get("text") or "") + txt
                last_top = top
    return [x for x in out if _message_has_content(x)]


_MENTION_RE = re.compile(
    r"[@＠](?:开拓者|火花|流萤|银狼|三月七|爻光|丹恒|星期日|刃|卡芙卡|砂金|归寂|花火|桑博)")


def reply_is_meaningful(text: str) -> bool:
    """对方回复去掉 @提到的人之后，至少要有 2 个汉字，才算一条真回复。"""
    clean = _MENTION_RE.sub("", str(text or ""))
    return len(re.findall(r"[\u4e00-\u9fff]", clean)) >= 2


def _message_has_content(m: dict) -> bool:
    """过滤 OCR 残片：只有标点/单个数字的不算一条消息。

    2026-12-29 实机抓到「花火：'」这类碎片被当成回复。对方 AI 的回复至少要
    有 2 个汉字；自己（开拓者）的「111」这类数字消息保留，方便发送确认。
    """
    text = str((m or {}).get("text") or "")
    if not text.strip():
        return False
    if str((m or {}).get("who") or "") == "开拓者":
        return bool(re.search(r"[\u4e00-\u9fffA-Za-z0-9]", text))
    return reply_is_meaningful(text)


def read_messages(hwnd: int | None = None, rect=None, log=None) -> list[dict]:
    """读右侧对话回顾。窗口没了/没认出来返回 []（不抛异常）。"""
    try:
        hwnd = int(hwnd or find_game_window() or 0)
        rect = rect or rect_for(hwnd)
        if not hwnd or not rect:
            return []
        rows, _origin = _ocr_region(hwnd, rect, TRAIN_PANEL_BOX, annotate_names=True)
        msgs = parse_messages(rows)
        if log:
            log("[train] 读面板 %d 条%s" % (len(msgs), "" if msgs else "（空/没认出）"))
        return msgs
    except Exception as exc:  # noqa: BLE001
        if log:
            log("[train] 读面板失败：%s" % exc)
        return []


def _row_point(rows, origin, needles):
    for row in rows or []:
        try:
            txt, left, top, w, h = str(row[0] or ""), float(row[1]), float(row[2]), float(row[3]), float(row[4])
        except Exception:  # noqa: BLE001
            continue
        if any(n in _norm_text(txt) for n in needles):
            return int(origin[0] + left + w / 2.0), int(origin[1] + top + h / 2.0)
    return None


def input_status(hwnd: int | None = None, rect=None) -> dict:
    """聊天输入条状态：占位提示还在 = 空框且可发言。

    发送键的 OCR 在 2 倍时偶尔认不到，所以发送键不参与「能不能发」的判断；
    发送键位置认不到时由调用方按固定比例兜底。输入框里有草稿时占位提示消失，
    ok=False，绝不覆盖或发出去。
    """
    out = {"ok": False, "placeholder": False, "send": False,
           "input_point": None, "send_point": None, "text": ""}
    try:
        hwnd = int(hwnd or find_game_window() or 0)
        rect = rect or rect_for(hwnd)
        if not hwnd or not rect:
            return out
        rows, origin = _ocr_region(hwnd, rect, TRAIN_INPUT_BOX, scale=3)
        if not rows or origin is None:
            return out
        joined = "".join(_norm_text(r[0]) for r in rows)
        out["text"] = joined
        out["placeholder"] = ("随时发言" in joined) or ("对应玩家" in joined)
        out["send"] = ("发送" in joined)
        out["input_point"] = _row_point(rows, origin, ("随时发言", "对应玩家"))
        out["send_point"] = _row_point(rows, origin, ("发送",))
        out["ok"] = bool(out["placeholder"])
        return out
    except Exception:  # noqa: BLE001
        return out


def _input_has_text(hwnd, rect, expect: str) -> bool:
    try:
        rows, _origin = _ocr_region(hwnd, rect, TRAIN_INPUT_BOX, scale=3)
        got = "".join(_norm_text(r[0]) for r in rows)
        want = _norm_text(expect)
        if not want:
            return False
        # 只核对开头几个字；@ 有时会被 OCR 认成 ＠ 或漏掉，所以也拿后面的字对。
        pieces = [want[:4], want[:3], want[1:5], want[2:6]]
        if any(p and p in got for p in pieces):
            return True
        # OCR 把字认花了也兜一层：占位提示已经消失，且输入条里确实还有一条
        # 不是「发送」的文字（至少 4 个字），说明字已经进去了。
        if "随时发言" in got or "对应玩家" in got:
            return False
        meaningful = [ _norm_text(r[0]) for r in rows
                       if "发送" not in _norm_text(r[0])
                       and len(_norm_text(r[0])) >= 4 ]
        return bool(meaningful)
    except Exception:  # noqa: BLE001
        return False


def _match_form(s) -> str:
    """比对用：去空白、@、标点、表情；只留中文/字母/数字。"""
    t = re.sub(r"\s+", "", str(s or ""))
    return re.sub(r"[\W_]+", "", t)


def _new_sent_matches(before_msgs, after_msgs, sent_text: str) -> bool:
    """发送后「新出现的开拓者消息」里有没有我们这句话（容忍 OCR 错字）。"""
    want = _match_form(sent_text)
    if not want:
        return False
    before_own = Counter(_match_form(m.get("text")) for m in (before_msgs or [])
                         if m.get("who") == "开拓者")
    seen_own = Counter()
    for m in (after_msgs or []):
        if m.get("who") != "开拓者":
            continue
        got = _match_form(m.get("text"))
        seen_own[got] += 1
        if not got or seen_own[got] <= before_own.get(got, 0):
            continue  # 这条开聊前就在面板里，不算“新发出去的”
        if want in got or got in want:
            return True
        if SequenceMatcher(None, want, got).ratio() >= 0.55:
            return True
    return False


def _sent_in_panel(hwnd, rect, sent_text: str, before_msgs=None) -> bool:
    """回读右侧面板，确认刚才那句真的成了新的「开拓者」消息。"""
    try:
        msgs = read_messages(hwnd, rect)
    except Exception:  # noqa: BLE001
        return False
    if before_msgs is not None:
        return _new_sent_matches(before_msgs, msgs, sent_text)
    return _new_sent_matches([], msgs[-8:], sent_text)


def _clear_input_text(hwnd, rect, log=print) -> bool:
    """发送失败后把输入框里我们自己粘进去的那句清掉（只在确认输入框里有字时调用）。"""
    try:
        st = input_status(hwnd, rect)
        if st.get("placeholder"):
            return True
        x = int(rect[0] + (rect[2] - rect[0]) * 0.36)
        y = int(rect[1] + (rect[3] - rect[1]) * 0.905)
        if not sc.click_at(x, y, expect_hwnd=hwnd):
            return False
        time.sleep(0.2)
        sc.hotkey(["ctrl", "a"], scan=True)
        time.sleep(0.1)
        sc.hotkey(["backspace"], scan=True)
        time.sleep(0.35)
        return bool(input_status(hwnd, rect).get("placeholder"))
    except Exception as exc:  # noqa: BLE001
        log("[train] 清掉没发出去的输入失败：%s" % exc)
        return False


def say_in_game(hwnd: int, rect, text: str, log=print, retries: int = 2):
    """在聊天输入框为空时：点击→粘贴→核对→点发送→核对。

    不覆盖老大已经打了半截的草稿：输入框不是空的（没有占位提示）就直接放弃。
    返回 (是否发出, 说明)。
    """
    text = str(text or "").strip()
    if not text:
        return False, "没话可说"
    try:
        hwnd = int(hwnd or find_game_window() or 0)
        rect = rect or rect_for(hwnd)
        if not hwnd or not rect:
            return False, "没找到列车贪吃派对窗口"
        if int(sc.foreground_hwnd() or 0) != hwnd:
            focus_game(hwnd)       # 不会把最大化的 Edge 还原成窗口
            time.sleep(0.35)
        if int(sc.foreground_hwnd() or 0) != hwnd:
            return False, "游戏窗口没切到前台，没敢发"

        before = input_status(hwnd, rect)
        if not before.get("ok"):
            return False, "聊天输入框不空、没找到，或游戏不是可发言状态"
        pt = before.get("input_point") or (int(rect[0] + (rect[2] - rect[0]) * 0.36),
                                           int(rect[1] + (rect[3] - rect[1]) * 0.905))
        if not sc.click_at(int(pt[0]), int(pt[1]), expect_hwnd=hwnd):
            return False, "点不到聊天输入框"
        time.sleep(0.28)
        if not sc.set_clipboard_text(text):
            return False, "剪贴板写不进去"
        time.sleep(0.12)
        sc.hotkey(["ctrl", "v"], scan=True)
        time.sleep(0.38)
        if not _input_has_text(hwnd, rect, text):
            log("[train] 粘贴后输入框里没认到字，先不发送")
            return False, "字没进聊天框"

        # 留一点气口，不要粘贴完立刻点发送。
        time.sleep(random.uniform(0.7, 1.5))
        send_pt = input_status(hwnd, rect).get("send_point")
        if not send_pt:
            send_pt = (int(rect[0] + (rect[2] - rect[0]) * 0.585),
                       int(rect[1] + (rect[3] - rect[1]) * 0.905))
        panel_before = read_messages(hwnd, rect)
        if not sc.click_at(int(send_pt[0]), int(send_pt[1]), expect_hwnd=hwnd):
            return False, "点不到发送键"
        # 2026-12-29 06:4x 老大：含「喷水」的句子被游戏判定违禁词，游戏把输入框清空、
        # 但对话回顾里没有这句；旧逻辑一看到输入框清空就当成功。现在只认“发送后
        # 面板里新出现一条开拓者消息”，输入框清空不再算成功；等一会儿没出现就判
        # blocked（可能被违禁词拦了），让上层换一句重发。给慢一点的面板刷新留 8 秒。
        clicked_at = time.time()
        deadline = clicked_at + SEND_CONFIRM_SECONDS
        enter_tried = False
        while time.time() < deadline:
            time.sleep(SEND_POLL_SECONDS)
            if _sent_in_panel(hwnd, rect, text, before_msgs=panel_before):
                log("[train] 说了：%s" % text)
                return True, text
            if not enter_tried and (time.time() - clicked_at) >= 2.0:
                # 点发送没生效时（字还在输入框）按一次回车兜底；已清空就不按了。
                now = input_status(hwnd, rect)
                if now.get("placeholder") is False and _input_has_text(hwnd, rect, text):
                    sc.hotkey(["enter"], scan=True)
                    enter_tried = True
        # 等满了还没在对话回顾里看到我们这句：可能是违禁词/敏感词被游戏拦下。
        now = input_status(hwnd, rect)
        if now.get("placeholder") is False and _input_has_text(hwnd, rect, text):
            _clear_input_text(hwnd, rect, log=log)
        log("[train] 发送后没在对话回顾里看到这句，可能被游戏拦截（如违禁词）：%s" % text)
        return False, "blocked: 发送后对话回顾里没有这句（可能含违禁词/敏感词）"
    except Exception as exc:  # noqa: BLE001
        return False, "说话出错：%s" % exc


def debug_status(hwnd: int | None = None, rect=None) -> str:
    """给排障命令用的一段文本。"""
    hwnd = int(hwnd or find_game_window() or 0)
    rect = rect or rect_for(hwnd)
    lines = ["hwnd=%#x rect=%r" % (hwnd, rect)]
    st = input_status(hwnd, rect)
    lines.append("input=%r" % (st,))
    msgs = read_messages(hwnd, rect)
    lines.append("messages(%d):" % len(msgs))
    for m in msgs:
        lines.append("  %s：%s" % (m.get("who"), m.get("text")))
    return "\n".join(lines)
