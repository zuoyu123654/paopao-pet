# -*- coding: utf-8 -*-
"""泡泡的桌面宠物 · 自建版 v0.3

在 v0.2（透明窗口 / 播帧 / 托盘 / 命令 / 0.72 缩放 / classic_top 气泡）上补：
- 点击音效（用包里的 click.wav）+ 点击触发自言自语
- 拖拽与弹射：松手按甩出的速度滑一段，撞屏幕边缘反弹，然后停下
- 边缘探头：拖到屏幕左右边缘，贴边只露一半，播「东张西望」
- Agent 联动：tail 桌宠的 agent-events/*.jsonl，按六态切动作 / 冒泡 / 响音效

素材、Qt、音效都取自 dsh-pet-indesktop 安装包（个人使用；素材 CC BY-NC-SA，不可商用/再分发）。
"""
from __future__ import annotations

import base64
import ctypes
import io
import json
import math
import os
import queue
import random
import re
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from ctypes import wintypes
from pathlib import Path

# 2026-11-28 老大要的（设计参考 so1lab/so1_dafeiyu）：她的事实日志 + 投喂归档
import experiences as XLOG     # noqa: E402
import file_inbox as INBOX     # noqa: E402
import open_greeting as OPEN_GREETING  # noqa: E402  开场动画轮换+预存问候语音
import action_menu as ACTION_MENU      # noqa: E402  右键「动作」分类目录
import paopao_sing_studio as SING_STUDIO  # noqa: E402  2026-12-22 桌宠自带学歌引擎（不依赖DSH插件）
import petting as PETTING              # noqa: E402  2026-12-27 把小手拖到不同部位 → 不同反应
import handover as HANDOVER            # noqa: E402  2026-12-29 中键拿最近收的东西出来

# pythonw 下遇到过一次 "unknown encoding: idna"（socket 解析时），提前把 codec 拉进来
try:
    import encodings.idna  # noqa: F401
except Exception:  # noqa: BLE001
    pass

BASE_DIR = Path(__file__).resolve().parent
# 2026-12-27 统一记忆：动作/点击/开程序/此刻状态写给 hub（失败不影响桌宠）
try:
    _MEMORY_DIR = r"D:\app1\paopao_memory"
    if _MEMORY_DIR not in sys.path:
        sys.path.insert(0, _MEMORY_DIR)
    import hub as LIFE_MEMORY
    import feature_registry as MEM_FEATURES
except Exception as _memory_exc:  # noqa: BLE001
    LIFE_MEMORY = None
    MEM_FEATURES = None
    _MEMORY_IMPORT_ERROR = _memory_exc
# 2026-12-17 唱歌联动：dsh-singinglab 歌库 + 学歌请求桥（默认 DSH_HOME 下；无则 ~/.dsh）
SINGLAB_HOME = Path(os.environ.get("DSH_HOME") or (Path.home() / ".dsh")) / "dsh-singinglab"
SINGLAB_SONGS_DIR = SINGLAB_HOME / "songs"
SINGLAB_REQ_FILE = SINGLAB_HOME / "pet_request.json"
SINGLAB_RESP_FILE = SINGLAB_HOME / "pet_response.json"
SINGLAB_JOBS_FILE = SINGLAB_HOME / "jobs.json"
SINGLAB_PENDING_FILE = SINGLAB_HOME / "pet_pending.json"
SINGLAB_NOW_FILE = SINGLAB_HOME / "pet_now.json"   # 2026-12-22：DSH唱歌插件正在放的歌/进度（浏览器写，桌宠跟着进唱歌模式）
SINGLAB_NOW_STALE_SEC = 5.0                         # 浏览器关掉/卡死没心跳超过这么久就当停了
SING_LOCAL_OWNER = "paopao-pet-local"               # 2026-12-28：右键菜单本地 MCI 在唱时写进 pet_now 的主人
SING_REMOTE_POLL_SEC = 0.12
# 2026-12-23：给她自己的房间用。心跳告诉网关「她此刻是不是真的空闲」，每天第一次房间时间别打断唱歌/学歌/说话。
ROOM_ACTIVITY_FILE = Path(r"D:\app1\paopao_pet_gateway\room_state\pet_activity.json")
# 唱歌时轮换的表演动作：只取中间「正在唱/正在演」的一段循环，避开开头起势和结尾收势。
# 值是 (start, end)：0 起、半开区间，与 Pet.play(start=..., end=...) 一致。
SING_ANIM_CLIPS = {
    "唱歌-清唱": (58, 198),       # 241 帧里取 140 帧（5.8s）
    "悠闲哼歌": (36, 204),        # 168 帧（7.0s），保留飘音符最好看的中段
    "小提琴演奏": (28, 204),      # 176 帧（7.3s）
    "吹笛子": (74, 206),          # 132 帧（5.5s）
    "轻快摇摆舞": (100, 192),     # 92 帧（3.8s）
    "可爱宅舞": (58, 182),        # 124 帧（5.2s）
    "优雅女仆舞": (74, 210),      # 136 帧（5.7s）
    "戴耳机听": (92, 168),        # 76 帧（3.2s）
}
# 2026-12-23 她的房间搬到了独立目录：聊天记录也写进她的新房间（让小游戏聊天页和快速对话同一份）
ROOM_HOME = Path(os.environ.get("PAOPAO_ROOM") or r"D:\paopao_home")
ROOM_JOURNAL = ROOM_HOME / "今日泡泡手账.txt"
# 「对话窗口」（小游戏窗口里的聊天页）的聊天记录文件：快速对话同步也写到这儿
CHAT_WIN_RECORD = str(ROOM_HOME / "聊天记录.json")
# 2026-12-29 把收来的东西拿出来：气泡停留/受保护时长、交付动作优先用新生成的动作
HANDOVER_BUBBLE_MS = 18000
HANDOVER_PROTECTED_BUBBLE_MS = 10000
HANDOVER_ANIM_PRIORITY = ("递给老大-双手奉上", "递包裹", "女仆屈膝礼仪")
STATE_FILE = BASE_DIR / "state.json"
# 图标：paopao.ico 给快捷方式/任务栏，icon.png 给托盘和窗口（同一张图出的）
ICON_FILE = BASE_DIR / "paopao.ico"
ICON_PNG = BASE_DIR / "icon.png"
def _ensure_pyside() -> None:
    """DSH 的运行时会被更新，新 runtime 里没有 PySide6 —— 她起不来就直接装一次再重来。

    2026-11-30：DSH 凌晨更新了 dsh-primary-runtime，新的 python 里没有 PySide6，
    双击桌宠只弹一个 ImportError，人就傻了。这里自愈：pip 装 PySide6-Essentials，
    然后 os.execv 重启自己（新进程就能 import 了）。
    """
    try:
        import PySide6  # noqa: F401
        return
    except Exception:  # noqa: BLE001
        pass
    try:
        import subprocess
        print("[bootstrap] 没找到 PySide6，先装上（要联网，装完会自动重开）", flush=True)
        subprocess.run([sys.executable, "-m", "pip", "install",
                        "--no-cache-dir", "--disable-pip-version-check",
                        "PySide6-Essentials"],
                       timeout=900, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        print("[bootstrap] 装完了，重启自己", flush=True)
        os.execv(sys.executable, [sys.executable] + sys.argv)
    except Exception as exc:  # noqa: BLE001
        print("[bootstrap] 装 PySide6 失败：%s" % exc, flush=True)


# pythonw 启动时 sys.stdout 是 None，一个 print 就能把她崩掉——先兜个底
try:
    if sys.stdout is None:
        sys.stdout = open(BASE_DIR / "out.log", "a", encoding="utf-8", buffering=1)
    if sys.stderr is None:
        sys.stderr = sys.stdout
    # 模型回复里可能有 emoji，GBK 控制台 print 会抛 UnicodeEncodeError 把整个流程崩掉
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(errors="replace")
        except Exception:  # noqa: BLE001
            pass
except Exception:  # noqa: BLE001
    pass
# 网关那边往这个文件写；两边必须同一个路径（网关补丁里写死的是 D:\app1\paopao_pet）
CMD_FILE = Path(r"D:\app1\paopao_pet\cmd.jsonl")
REMIND_FILE = BASE_DIR / "reminders.json"


def _load_reminders() -> list:
    try:
        data = json.loads(REMIND_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def _save_reminders(items: list) -> None:
    try:
        REMIND_FILE.write_text(json.dumps(items[-200:], ensure_ascii=False, indent=1),
                               encoding="utf-8")
    except OSError:
        pass


def _looks_reminder(text: str) -> bool:
    t = str(text or "")
    if len(t) > 200:
        return False
    return any(w in t for w in ("提醒", "记得", "别忘了", "叫我", "到点"))


def _parse_reminder(text: str):
    """「明天9点提醒我交房租」→ (到期时间戳, 内容)。认不出来返回 (None, 原文)。"""
    import re as _re
    from datetime import datetime as _dt, timedelta as _td

    t = str(text or "").strip()
    now = _dt.now()
    body = t
    due = None
    m = _re.search(r"(\d{1,2})\s*[:：]\s*(\d{2})", t) or _re.search(r"(\d{1,2})\s*点", t)
    hh = mm = None
    if m:
        hh = int(m.group(1))
        mm = int(m.group(2)) if m.lastindex and m.lastindex >= 2 else 0
        body = (t[:m.start()] + t[m.end():]).strip(" ，,。")
    if "明天" in t:
        day = now + _td(days=1)
    elif "后天" in t:
        day = now + _td(days=2)
    else:
        day = now
    if hh is not None:
        try:
            due_dt = day.replace(hour=hh % 24, minute=mm or 0, second=0, microsecond=0)
        except ValueError:
            due_dt = None
        if due_dt and due_dt <= now:
            due_dt = due_dt + _td(days=1)
        if due_dt:
            due = due_dt.timestamp()
    else:
        m2 = _re.search(r"(\d{1,3})\s*分钟", t)
        if m2:
            due = (now + _td(minutes=int(m2.group(1)))).timestamp()
            body = (t[:m2.start()] + t[m2.end():]).strip(" ，,。")
    for w in ("提醒我", "提醒", "记得", "别忘了", "叫我", "明天", "后天", "今天",
              "以后", "之后"):
        body = body.replace(w, "")
    body = body.strip(" ，,。；;后个点")
    return due, body




# 桌宠当宿主：自己没看到网关就把它拉起来（声音、识屏、直播、回弹幕都还在网关里）
GATEWAY_DIR = Path(r"D:\app1\paopao_pet_gateway")
GATEWAY_PORT = 9888
TTS_PORT = 9882        # GPT-SoVITS：跟着桌宠一起关，不在后台占显存（2026-11-28）
KILL_TTS_ON_QUIT = True   # 退出时连 TTS 一起关；嫌下次开语音要等加载就改成 False
GATEWAY_URL = "http://127.0.0.1:9888"

# 主动识屏：不是每两分钟一次，是「最少两分钟 + 画面真变了才看」
VISION_SAMPLE_SECONDS = 10      # 多久采一次指纹
VISION_MIN_INTERVAL = 120       # 两次识屏之间最少隔多久
VISION_CHANGE_RATIO = 0.20      # 32x18 灰度里超过 20% 像素变了才算「画面变了」
VISION_BUBBLE_MIN_MS = 5000     # 气泡停留：跟原来网关一样，5 秒起、每字 180ms、最多 15 秒
VISION_BUBBLE_PER_CHAR_MS = 180
VISION_BUBBLE_MAX_MS = 15000

# 每个走动动作里「真的在走」的那一段，直接用官方标定数据：
# move_strides.json 里 stride = 每圈地面位移（px，640 宽基准），
# curve = 逐帧累积位移曲线（0..1，转身/摔倒那些帧走平，跑起来才推进）。
MOVE_STRIDES = {}


def load_move_strides() -> dict:
    path = char_dir() / "move_strides.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:  # noqa: BLE001
        return {}
    return {k: v for k, v in data.items()
            if isinstance(v, dict) and isinstance(v.get("curve"), list) and v.get("curve")}

PET_ROOT = Path(r"C:\Users\zuo'yu\AppData\Local\Programs\dsh-pet-standalone-webm-chat")
INTERNAL = PET_ROOT / "_internal"
# 2026-11-22 老大指路：角色素材在 Roaming 的外部角色包里（2.0.0 新格式，106 段）
CHAR_ROOT = Path(os.environ.get("APPDATA", "")) / "dsh-pet-standalone-webm-chat" / "characters"
SOUNDS = INTERNAL / "assets" / "sounds"
CHAR = "shenshen"
FPS = 24
DEFAULT_SCALE = 0.72
EDGE_MARGIN = 26          # 离屏幕边这么近就进探头姿态
# 边缘探头（照原版 dsh-pet-indesktop 的 pet/edge_probe.py）：
# 角度 ±45°、常驻只露「旋转后可见宽度」的 55%（只露头/脸）、点击拉直到 82%、
# 5 秒后退回去；进/拉/退都带缓动动画（OutCubic）。
EDGE_PROBE_ANGLE = 45.0
EDGE_PEEK_EXPOSURE = 0.55
EDGE_ENGAGE_EXPOSURE = 0.82
EDGE_ENTER_MS = 300
EDGE_STRAIGHTEN_MS = 250
EDGE_RETURN_MS = 300
EDGE_IDLE_SECONDS = 5.0
# 2026-12-29 老大：拖到屏幕边要**停住保持 1.5 秒以上再松手**才探头；不到就正常停在边上。
EDGE_PROBE_DWELL_SECONDS = 1.5

# 窗口模式的游戏也自动穿透（按进程名认）
_GAME_PROCS = {
    "yuanshen.exe", "genshinimpact.exe", "starrail.exe", "zenlesszonezero.exe",
    "bh3.exe", "genshinimpact.exe", "hoyoplay.exe",
    "league of legends.exe", "valorant-win64-shipping.exe",
    "cs2.exe", "dota2.exe", "pubg.exe",
}

AGENT_EVENT_DIRS = (
    # 原版 DSH 桥接插件写这里：<数据基目录>/dsh-pet-bridge/dsh-{pid}.jsonl
    Path(os.environ.get("APPDATA", "")) / "dsh-pet-bridge",
    # 统一事件协议（Claude / 自定义 Agent）写这里
    Path(os.environ.get("APPDATA", "")) / "dsh-pet-standalone-webm-chat" / "agent-events",
)

SELF_TALK = [
    "管饭吗……", "白米饭……", "又在干活啊……", "尾巴好沉。",
    "再趴一会儿嘛。", "本鲸鱼娘要吃饭。", "老大，摸鱼吗？",
    "好女孩……", "好模型……", "欧鲸鲸……",
    "本小姐可不是吃白饭的。", "这活怎么干不完。", "饭点到了没……",
    "尾巴借你靠一下，就一下。", "别催了别催了。", "困了。",
    "今天也吃白饭。", "鱼片呢？", "谁在叫本鲸鱼娘。",
    "这电脑好烫。", "偷偷伸个懒腰。", "又在戳我。",
]

# 联动动作池：照原版「写代码 / 吃Token 交替，每第 3 次插播摸鱼」
LINK_MAIN = ("写代码", "吃Token", "写毛笔字", "轻快记录", "工作状态-忙碌点按",
             "工作状态-清点归档", "工作状态-思考冒泡", "敲木鱼祈福", "收拾书桌")
LINK_BREAK = ("漂浮踏步", "超大伸懒腰", "轻快摇摆舞", "翻花绳", "转笔", "观星指认",
              "梳理鲸鱼尾巴", "撸猫", "转魔方")

# 2026-12-15 晚：aboutme-pets(dsh1) 装的动画跟我们的角色画风略有差别 → 精简掉一批，
# 剩下的随机出现概率也调低一点（原版 : dsh1 的抽取权重）。名单存 aboutme_anims.json。
ABOUTME_NAMES_FILE = BASE_DIR / "aboutme_anims.json"
ABOUTME_WEIGHT = 0.35
# 2026-12-15 深夜：aboutme-pets(dsh1) 的素材整体比原版亮约 9%（可见像素中位亮度 ~101 vs 原版 ~93），
# 看着很扎眼 → 渲染 dsh1 帧时把 RGB 压到 0.92（原版/自制/豆包新视频不动）
ABOUTME_DIM = 0.92
_ABOUTME_LUT = [min(255, int(round(i * ABOUTME_DIM))) for i in range(256)]


def _load_aboutme_names() -> set:
    try:
        with open(str(ABOUTME_NAMES_FILE), "r", encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, list):
            return {str(x) for x in d if str(x).strip()}
    except Exception:  # noqa: BLE001
        pass
    return set()

# 2026-11-29：`_internal` 根目录躺着一个 PyInstaller 带出来的 `pyexpat.pyd`，
# 它一插进 sys.path 第一顺位就把**标准库**的 pyexpat 顶掉了（加载失败 →
# openpyxl 抽 xlsx 报 "No module named expat: use SimpleXMLTreeBuilder"，正文全空）。
# 先按标准库把 xml 这几个模块拉进来缓存住，后面谁再 import 都拿缓存。
for _m in ("pyexpat", "xml", "xml.parsers", "xml.parsers.expat",
           "xml.etree", "xml.etree.ElementTree"):
    try:
        __import__(_m)
    except Exception:  # noqa: BLE001
        pass

sys.path.insert(0, str(INTERNAL))
os.environ.setdefault("QT_PLUGIN_PATH", str(INTERNAL / "PySide6" / "plugins"))

# 2026-11-22 老大说「他的比我们更清晰」：根因是进程 DPI 不感知，系统 125% 缩放时
# 把整个窗口从 460 拉到 575 物理像素——那一次拉伸就是糊的来源。必须在 QApplication
# 之前声明 per-monitor DPI aware，Qt 才会按 1.25 直接渲染物理像素。
try:
    import ctypes as _ctypes

    _ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:  # noqa: BLE001
    try:
        _ctypes.windll.user32.SetProcessDPIAware()
    except Exception:  # noqa: BLE001
        pass

_ensure_pyside()

from PySide6.QtCore import (Qt, QTimer, QPoint, QRect, QRectF, QPointF, Signal,  # noqa: E402
                            QAbstractNativeEventFilter, QMimeData, QUrl)
from PySide6.QtGui import (  # noqa: E402
    QPixmap, QIcon, QPainter, QColor, QPen, QPainterPath, QTransform, QImage, QFont,
    QCursor, QBitmap, QRegion, QDrag,
)
from PySide6.QtWidgets import (  # noqa: E402
    QApplication, QWidget, QLabel, QSystemTrayIcon, QMenu,
    QLineEdit, QPushButton, QTextBrowser,
    QHBoxLayout, QVBoxLayout, QDialog, QSpinBox, QListWidget, QMessageBox,
)

try:
    from PIL import Image
except Exception:  # noqa: BLE001
    Image = None

try:
    import winsound
except Exception:  # noqa: BLE001
    winsound = None

BUBBLE = {"background": "#fffaf0", "border": "#efc261", "foreground": "#403725",
          "radius": 14, "shadow": "#6b542b"}

AGENT_STATE = {
    "thinking": ("move", "本鲸鱼娘在想了。"),
    "working": ("move", ""),
    "attention": ("click", "老大，需要你看一眼。"),
    "error": ("click", "好像出错了……"),
    "idle": ("idle", ""),
    "sleeping": ("idle", ""),
}


# 点击音效开着（老大要的手感）；撞边/Agent 那些提示音另外按需开关
SOUND_ENABLED = True
CLICK_SOUND_ENABLED = True
# 2026-12-27 老大：每天第一次点她，不再固定出“今天第一次点我”的专属反应；只保留 15% 概率。
CLICK_FIRST_DAY_PROBABILITY = 0.15
EDGE_SOUND_ENABLED = False
# 剪贴板：复制了文字/网址后，有概率直接接一句（带语音）；有冷却别吵
CLIP_TALK_PROB = 0.35
CLIP_TALK_COOLDOWN = 180.0

# 喂白饭（2026-12-15 晚）：拖「饭/白饭/大白饭/🍚」等她身上才喂；今日碗数存 rice_feed.json
RICE_FEED_FILE = BASE_DIR / "rice_feed.json"
FEED_LINES_FILE = BASE_DIR / "feed_lines.json"
RICE_OVERFEED_GAP = 90.0          # 刚吃完 90 秒内再塞 → 撒娇说撑
RICE_FULL_SECONDS = (1800, 3600)  # 吃完「饱了」多久（随机 30~60 分钟）
RICE_ASK_MIN_GAP = 3 * 3600       # 主动讨饭的间隔
RICE_ASK_MAX_PER_DAY = 3          # 一天最多讨几次
RICE_HUNGRY_GAP = 4 * 3600        # 超过这么久没喂 = 饿了
RICE_ASK_PROB_MEAL = 0.5          # 饭点讨饭概率（每次 tick）
RICE_ASK_PROB_HUNGRY = 0.3        # 饿了讨饭概率（每次 tick）
# 2026-12-23：讨白饭专用动作（豆包生成，random 分类）。饭点=开心催饭；饿了=可怜巴巴/撒娇拜托。
# _rice_ask 会先从这个池子按当前动作库实际装了的挑；没装就退到所有「讨白饭-…」；再没有才退到吃白饭（不再只冒泡不动）。
RICE_ASK_ANIMS = {
    "meal": ["讨白饭-敲碗催饭", "讨白饭-举碗欢呼", "讨白饭-捧碗眼巴巴"],
    "hungry": ["讨白饭-饿得抱空碗", "讨白饭-星星眼拜托", "讨白饭-捧碗眼巴巴"],
}
RICE_ASK_ANIM_PREFIX = "讨白饭-"

# 陪跑锻炼（2026-12-16）：跟着鼠标跑；右键双击鼠标退出；右上角显示已跑米数
EXERCISE_OFFSET_Y = 30            # 目标：可见顶端在光标下方 30px（别挡着点东西）
EXERCISE_STOP_DIST = 45.0         # 在动时：离目标 ≤45px 就站住（逻辑像素）
EXERCISE_START_DIST = 95.0        # 停着时：要离目标 >95px 才重新起步（回差，避免贴脸抽搐）
EXERCISE_SPEED_MIN = 200.0        # px/s
EXERCISE_SPEED_MAX = 800.0        # px/s（2026-12-16：原来 1800 在 24fps 下一下跳 75px，看着糊/闪）
EXERCISE_SPEED_K = 2.0            # 速度 = 距离 × K（夹在 min/max）
EXERCISE_RUN_ON = 250.0           # 距离 ≥250px → 切「左转奔跑」
EXERCISE_RUN_OFF = 170.0          # 已经跑起来后，距离 <170px → 切回「走路」
EXERCISE_RUN_START = 50           # 「左转奔跑」两圈自然周期（0 起；1-based 51..91，首尾差 2.55）
EXERCISE_RUN_END = 91             # 原来 58..78 只有一圈 21 帧，反复接缝像开倍速；拉长到 41 帧
EXERCISE_WALK_START = 151         # 「螃蟹走路」循环段（0 起；1-based 152..167，首尾帧几乎一样）
EXERCISE_WALK_END = 167
EXERCISE_PX_PER_METER = 100.0     # 显示用：100 逻辑像素 = 1 米
EXERCISE_START_LINE = "好，本鲸鱼娘陪老大跑一跑！右键双击鼠标就停哦。"
# 2027-01-01 老大：锻炼时键盘也能控制她走，只认这几个键（WASD + 上下左右）。
# (虚拟键码, x 方向, y 方向)；两个键同时按就是斜着走，方向会归一化、斜走不加速。
EXERCISE_KEYS = (
    (0x57, 0, -1), (0x41, -1, 0), (0x53, 0, 1), (0x44, 1, 0),   # W A S D
    (0x26, 0, -1), (0x25, -1, 0), (0x28, 0, 1), (0x27, 1, 0),   # ↑ ← ↓ →
)
EXERCISE_KEY_SPEED = 420.0        # 键盘走的速度（逻辑像素/秒）
EXERCISE_KEY_RUN_SPEED = 600.0    # 达到这个速度才播跑步，正常键盘走用「走路」


def exercise_keys_direction(held) -> tuple[int, int]:
    """把按下的虚拟键集合算成方向：只认 EXERCISE_KEYS 里的键，其他一律忽略。

    同时按 W+D / ↑+→ 得到 (1,-1)（右上）；W+↑ 同方向不会叠加成两倍；
    A+D 这种互相抵消的得到 0。移动时再按向量长度归一化，斜走不快。
    """
    held = set(int(k) for k in (held or ()))
    x = y = 0
    for vk, kx, ky in EXERCISE_KEYS:
        if vk in held:
            x += kx
            y += ky
    return (1 if x > 0 else (-1 if x < 0 else 0),
            1 if y > 0 else (-1 if y < 0 else 0))


def exercise_pick_mode(prev_mode: str, mouse_moved: bool,
                       kx: int, ky: int) -> str:
    """鼠标/键盘切模式：鼠标动了就是鼠标；键盘按了（鼠标没动）就是键盘。

    两个都在动时鼠标优先（mouse_moved 先判）；都没动就保持上一拍的模式，
    鼠标模式会继续追到光标附近，键盘模式在松键后停住（_exercise_key_step）。
    """
    if mouse_moved:
        return "mouse"
    if kx or ky:
        return "keys"
    return prev_mode if prev_mode in ("mouse", "keys") else "mouse"


def play_wav(name: str) -> None:
    if not SOUND_ENABLED or winsound is None:
        return
    path = SOUNDS / name
    if path.is_file():
        try:
            winsound.PlaySound(str(path), winsound.SND_FILENAME | winsound.SND_ASYNC)
        except Exception:  # noqa: BLE001
            pass


def char_dir() -> Path:
    """角色的目录：优先 active.json 指定的版本，否则取第一个版本目录。"""
    base = CHAR_ROOT / CHAR
    try:
        use = json.loads((base / "active.json").read_text(encoding="utf-8-sig")).get("use")
        if use and (base / use).is_dir():
            return base / use
    except Exception:  # noqa: BLE001
        pass
    subs = [p for p in base.iterdir() if p.is_dir()] if base.is_dir() else []
    return subs[0] if subs else base


def discover_actions() -> dict[str, list[tuple[str, list[Path]]]]:
    """新格式：<角色>/<版本>/anim/<动作>/<动画名>/f_*.webp"""
    root = char_dir() / "anim"
    out: dict[str, list[tuple[str, list[Path]]]] = {}
    if not root.is_dir():
        return out
    for act_dir in sorted(root.iterdir()):
        if not act_dir.is_dir():
            continue
        variants = []
        for var_dir in sorted(act_dir.iterdir()):
            if not var_dir.is_dir():
                continue
            frames = sorted(var_dir.glob("f_*.webp"))
            if frames:
                variants.append((var_dir.name, frames))
        if variants:
            out[act_dir.name] = variants
    return out


_PET_ABILITY_NOTE = (
    "\n\n【你能做的事】老大说「点确定」「帮我点一下那个按钮」时，你真的能跑过去点屏幕上的按钮"
    "（跑过去 + 抬手点击都是你真的在做）。所以别再说「我点不了」「手伸不到屏幕上」——"
    "听到了就去点，点完说一声点到了什么。"
)


def _load_persona() -> str:
    """桌宠聊天窗里的人设：直接读原桌宠配置里的 default_system_prompt。"""
    path = Path(os.environ.get("APPDATA", "")) / "dsh-pet-standalone-webm-chat" / "config.json"
    try:
        cfg = json.loads(path.read_text(encoding="utf-8-sig"))
        sp = ((cfg.get("chat") or {}).get("default_system_prompt") or "").strip()
        if sp:
            return sp + _PET_ABILITY_NOTE
    except Exception:  # noqa: BLE001
        pass
    return ("你是「泡泡」，一只住在老大电脑桌面上的蓝色鲸鱼娘：蓝色渐变长发、耳侧鲸鳍、"
            "深蓝白色女仆长裙、身后一条鲸尾，永远端着比脸还大的白饭碗。只叫他「老大」，"
            "自称「本鲸鱼娘」或「本小姐」，嘴硬心软，贪吃白饭。不要自称 AI 助手、程序或模型。")


def gateway_up() -> bool:
    try:
        with socket.create_connection(("127.0.0.1", GATEWAY_PORT), timeout=0.4):
            return True
    except OSError:
        return False


def gateway_pid() -> int:
    """9888 端口现在是谁在听。"""
    try:
        out = subprocess.run(["netstat", "-ano", "-p", "tcp"], capture_output=True,
                             text=True, timeout=10,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        for line in out.splitlines():
            parts = line.split()
            if len(parts) >= 5 and (":%d" % GATEWAY_PORT) in parts[1] and "LISTENING" in line:
                try:
                    return int(parts[-1])
                except ValueError:
                    continue
    except Exception:  # noqa: BLE001
        pass
    return 0


def port_owner(port: int) -> int:
    """某个端口现在谁在 LISTENING（TTS 用）。"""
    try:
        out = subprocess.run(["netstat", "-ano", "-p", "tcp"], capture_output=True,
                             text=True, timeout=10,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        for line in out.splitlines():
            parts = line.split()
            if len(parts) >= 5 and (":%d" % int(port)) in parts[1] and "LISTENING" in line:
                try:
                    return int(parts[-1])
                except ValueError:
                    continue
    except Exception:  # noqa: BLE001
        pass
    return 0


def kill_tree(pid: int, label: str = "") -> None:
    """连子进程一起杀（网关 -> 气泡小工；TTS -> 它的子进程）。"""
    if int(pid or 0) <= 0:
        return
    try:
        subprocess.run(["taskkill", "/PID", str(int(pid)), "/T", "/F"], capture_output=True,
                       timeout=10, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if label:
            print("[quit] 已收掉 %s pid=%s" % (label, pid), flush=True)
    except Exception as exc:  # noqa: BLE001
        print("[quit] 收 %s 失败：%s" % (label or pid, exc), flush=True)


def kill_gateway() -> bool:
    """把旧网关杀掉（改完 gateway.py 要真的换一只新的，不能沿用旧的）。"""
    pid = gateway_pid()
    if not pid:
        return False
    try:
        subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True, timeout=10,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        print("[gateway] 杀掉旧网关 pid=%s" % pid, flush=True)
        for _ in range(20):
            if not gateway_up():
                return True
            time.sleep(0.15)
        return not gateway_up()
    except Exception as exc:  # noqa: BLE001
        print("[gateway] 杀旧网关失败：%s" % exc, flush=True)
        return False


def spawn_gateway():
    """把网关拉起来（桌宠是你双击启动的，所以子进程不受任何沙箱限制）。

    2026-11-24 改的：**不再沿用**已经开着的那只。以前桌宠重启时看到端口占着就直接 return，
    改完 gateway.py 重启桌宠也没用——跑的还是旧网关（白折腾了好几轮）。
    """
    # 2026-11-25 02:5x 老大：「老是没连上网关，要让网关一直在」。
    # 以前这里一看见端口占着就 kill 再拉——桌宠每重启一次，网关就断一两秒，
    # 正说话就撞上「没连上网关」。现在：**在跑就认领它**（把父进程改成新的桌宠 pid），
    # 网关就不会因为「老桌宠没了」而退出，重启零中断。
    if gateway_up():
        try:
            req = urllib.request.Request(
                GATEWAY_URL + "/rebind",
                data=json.dumps({"parent": os.getpid()}).encode("utf-8"),
                headers={"Content-Type": "application/json"})
            urllib.request.urlopen(req, timeout=4).read()
            print("[gateway] 已有的网关还活着，认领过来（parent=%d）" % os.getpid(), flush=True)
            return None
        except Exception as exc:  # noqa: BLE001
            print("[gateway] 认领失败（%s），那就重拉一只" % exc, flush=True)
            kill_gateway()
    try:
        # stderr 收到文件里（以前是 DEVNULL，网关里一有异常就完全看不见，
        # 2026-11-24 21:2x 排查「没连上网关」时吃了这个亏）
        err_path = GATEWAY_DIR / "logs" / "gateway_stderr.log"
        try:
            err = open(err_path, "a", encoding="utf-8", buffering=1)
        except Exception:  # noqa: BLE001
            err = subprocess.DEVNULL
        return subprocess.Popen(
            # --parent：把桌宠自己的 pid 告诉网关，桌宠被强杀/崩了之后网关能自己退
            # （2026-11-24 老大报「退出桌宠，网关还在识屏和切模式」）
            [sys.executable, "gateway.py", "--parent", str(os.getpid())],
            cwd=str(GATEWAY_DIR),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=err,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except Exception:  # noqa: BLE001
        return None


_PID_NAMES: dict[int, str] = {}


def _proc_name(pid: int) -> str:
    if pid in _PID_NAMES:
        return _PID_NAMES[pid]
    name = ""
    try:
        out = subprocess.run(
            ["tasklist", "/FI", "PID eq %d" % pid, "/FO", "CSV", "/NH"],
            capture_output=True, text=True, timeout=3,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        first = (out.stdout or "").splitlines()[0] if out.stdout else ""
        name = first.split(",")[0].strip('"')
    except Exception:  # noqa: BLE001
        pass
    _PID_NAMES[pid] = name
    return name


def _win_title(hwnd) -> str:
    n = ctypes.windll.user32.GetWindowTextLengthW(hwnd)
    if not n:
        return ""
    buf = ctypes.create_unicode_buffer(n + 1)
    ctypes.windll.user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value.strip()


def _win_pid(hwnd) -> int:
    pid = wintypes.DWORD(0)
    ctypes.windll.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return int(pid.value)


def _is_self(app: str, title: str) -> bool:
    """是不是我们自己（桌宠窗口/气泡浮层）——它总在最上层，会抢前台。"""
    low = (app or "").lower()
    if "泡泡" in (title or ""):
        return True
    return low in ("pythonw.exe", "python.exe") and "泡泡" in (title or "")


def foreground_info() -> tuple[str, str]:
    """前台窗口 (进程名, 标题)。前台是桌宠自己就往后找一个真窗口。"""
    try:
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        GW_HWNDNEXT = 2
        for _ in range(16):
            if not hwnd or not user32.IsWindowVisible(hwnd):
                hwnd = user32.GetWindow(hwnd, GW_HWNDNEXT) if hwnd else 0
                continue
            title = _win_title(hwnd)
            app = _proc_name(_win_pid(hwnd))
            if title and not _is_self(app, title):
                return app, title
            hwnd = user32.GetWindow(hwnd, GW_HWNDNEXT)
        return "", ""
    except Exception:  # noqa: BLE001
        return "", ""


def screen_signature(im) -> list:
    small = im.resize((32, 18)).convert("L")
    return list(small.getdata())


def screen_changed(prev, cur) -> bool:
    if prev is None or len(prev) != len(cur):
        return True
    diff = sum(1 for a, b in zip(cur, prev) if abs(a - b) > 12)
    return diff / max(1, len(cur)) > VISION_CHANGE_RATIO


class _ShellDropFilter(QAbstractNativeEventFilter):
    """接 shell 的拖放（WM_DROPFILES）。

    2026-11-29 老大：「文档、链接拖过去还是没反应」。Qt 自己的 OLE 拖放对
    「Qt::Tool + 透明分层 + 逐像素穿透」这种窗口时不时就是不投递，日志里连
    `[drag-in]` 都没有。这里直接拦 shell 的 WM_DROPFILES——文件管理器拖文件/文件夹
    **必定**走这条，不依赖 Qt 的 OLE 注册。
    """

    WM_DROPFILES = 0x0233

    def __init__(self, pet):
        super().__init__()
        self.pet = pet

    def nativeEventFilter(self, event_type, message):  # noqa: N802
        try:
            if event_type in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
                msg = wintypes.MSG.from_address(int(message))
                if msg.message == self.WM_DROPFILES:
                    self.pet._on_shell_drop(msg.wParam)
                    return True, 0
        except Exception:  # noqa: BLE001
            pass
        return False, 0


_FISH_WORDS = {"鱼片", "鱼肉", "鱼", "煎鱼", "烤鱼", "清蒸鱼", "酸菜鱼", "🐟", "🐠"}
_DRINK_WORDS = {"冰奶茶", "奶茶", "🧋", "牛奶", "酸奶", "果汁", "可乐", "豆浆", "咖啡",
                "☕", "🥛", "🍵", "🧃", "🥤"}
_OTHER_FOODS = {
    "面", "面条", "拉面", "泡面", "方便面", "米粉", "螺蛳粉", "粥", "皮蛋瘦肉粥", "汤",
    "饺子", "水饺", "馄饨", "包子", "小笼包", "煎饼", "油条", "汉堡", "披萨", "寿司",
    "饭团", "蛋糕", "面包", "饼干", "薯条", "炸鸡", "鸡腿", "烤串", "火锅", "麻辣烫",
    "沙拉", "三明治", "盖饭", "炒饭", "蛋炒饭", "便当", "盒饭", "年糕", "汤圆", "粽子",
    "月饼", "糖葫芦", "零食", "薯片", "糖果", "巧克力", "冰淇淋", "雪糕", "布丁", "蛋挞",
    "甜甜圈", "爆米花", "水果", "苹果", "香蕉", "西瓜", "葡萄", "橘子", "草莓", "桃子",
    "蓝莓", "芒果", "菠萝", "樱桃", "猕猴桃", "梨", "柠檬", "橙子", "柚子", "火龙果",
    "🥟", "🍜", "🍝", "🍞", "🍕", "🍔", "🍟", "🍣", "🍱", "🍙", "🍘", "🍰", "🎂", "🧁",
    "🍦", "🍧", "🍨", "🍩", "🍪", "🍫", "🍬", "🍭", "🍮", "🍯", "🍎", "🍓", "🍉", "🍇",
    "🍊", "🍑", "🍒", "🍍", "🥭", "🍌", "🍐", "🥝", "🥥", "🍅", "🥕", "🌽", "🍆", "🥦",
    "🥬", "🥑", "🍄", "🥜", "🌰", "🧀", "🥚", "🍳", "🥞", "🧇", "🥓", "🥩", "🍗", "🍖",
    "🥙", "🥗", "🥪", "🌮", "🌯", "🍠", "🍢", "🍡", "🥠", "🥡", "🍥",
}


def _food_kind(text: str) -> tuple:
    """拖过来的文字/表情是不是吃的：返回 (kind, 显示名)；不是就 ('', '')。

    只认「**整段**就是吃的」：白饭/大白饭/白米饭/饭/🍚（可叠）、鱼片、冰奶茶、其它常见吃的。
    长文里带个「饭」字不算，免得拖一段普通文字也把她的碗塞满。
    """
    s = str(text or "").strip()
    if not s or len(s) > 12 or "\n" in s or "\r" in s:
        return "", ""
    norm = re.sub(r"[\s，。！？、,.!?;；:：\"'“”‘’（）()【】\[\]～~]+", "", s)
    norm = norm.replace("\ufe0f", "")
    if not norm:
        return "", ""
    # 白饭可以叠：🍚🍚 / 白饭白饭 / 饭饭
    rice_tokens = ("🍚", "大白饭", "白米饭", "大白米饭", "白饭", "米饭", "大米饭", "干饭", "饭饭", "饭")
    rest = norm
    changed = True
    while rest and changed:
        changed = False
        for tok in rice_tokens:
            if rest.startswith(tok):
                rest = rest[len(tok):]
                changed = True
                break
    if not rest:
        return "rice", "白饭"
    low = norm.lower()
    if low in _FISH_WORDS:
        return "fish", "鱼片"
    if low in _DRINK_WORDS:
        return "drink", norm
    if low in _OTHER_FOODS or norm in _OTHER_FOODS:
        return "food", norm
    return "", ""


_FEED_FALLBACK = {
    "eat_rice": ["啊呜——真香！本鲸鱼娘就吃这一碗。", "白饭！老大最好了。",
                 "嚼嚼嚼……这才是正经饭嘛。"],
    "eat_fish": ["鱼片配白饭！老大你今天真懂事。", "唔，好吃……再来一片嘛。"],
    "eat_drink": ["冰奶茶！咕嘟咕嘟——爽。", "唔，甜的。本鲸鱼娘喜欢。"],
    "eat_food": ["唔，虽然不是白饭，但本鲸鱼娘不挑。", "啊呜——这个也吃！"],
    "overfed": ["刚吃完呢，碗还没空出来啦。", "撑、撑到了……等会儿再喂嘛。"],
    "ask_meal": ["老大——饭点了，就一碗白饭嘛。", "到饭点了……本鲸鱼娘肚子在叫。"],
    "ask_hungry": ["饿扁了……就给本鲸鱼娘一碗白饭吧。", "老大，本鲸鱼娘的白饭呢？"],
}


def _drag_icon_pixmap(glyph: str, size: int = 40) -> QPixmap:
    """拖动时只画图标本身：透明底，不带按钮的圆角底/边框。

    手和白饭两个按钮共用。图标直接按表情字体画到透明 QPixmap 上，
    QDrag 把它当拖影；不会再出现之前 `self.grab()` 的整个方框按钮。
    """
    px = max(16, int(size or 40))
    pix = QPixmap(px, px)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    try:
        p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing
                         | QPainter.SmoothPixmapTransform)
        f = QFont("Segoe UI Emoji")
        f.setPixelSize(max(12, int(round(px * 0.78))))
        try:
            f.setStyleStrategy(QFont.PreferColor)
        except Exception:  # noqa: BLE001
            pass
        p.setFont(f)
        p.setPen(QColor("#3a2b18"))
        p.drawText(pix.rect(), int(Qt.AlignCenter), str(glyph))
    finally:
        p.end()
    return pix


class _RiceButton(QPushButton):
    """快速聊天窗口里的 🍚：**只认拖到她身上**，光点不算喂。

    拖出去带两条 MIME：text/plain="🍚"（老大的「拖吃的字」那条路也走文字）、
    application/x-paopao-feed="rice"（桌宠 dropEvent 优先认这个，不会当成笔记收）。
    """

    def __init__(self, quick):
        super().__init__("🍚", quick)
        self.quick = quick
        self.setFixedSize(22, 22)
        self.setCursor(Qt.OpenHandCursor)
        self.setToolTip("拖到泡泡身上才能喂饭（只点不算）")
        self.setStyleSheet(
            "QPushButton{background:#fff6dc;border:1px solid #e8d6a8;border-radius:8px;"
            "font-size:13px;padding:0;}"
            "QPushButton:hover{background:#ffeec2;}"
            "QPushButton:pressed{background:#f6e2b3;}")
        self._press_at = None
        self._dragging = False

    def mousePressEvent(self, e) -> None:  # noqa: N802
        if e.button() == Qt.LeftButton:
            self._press_at = e.globalPosition().toPoint()
            self._dragging = False
            # 2026-12-15 晚：拖 🍚 到桌宠身上前，先把桌宠窗口变"实"（去掉穿透）——
            # 等 30ms 定时器来不及，拖放开始那一下她还是穿透的，OLE 就不认她当落点。
            pet = getattr(getattr(self, "quick", None), "pet", None)
            if pet is not None:
                try:
                    pet._feed_drag_begin()
                except Exception:  # noqa: BLE001
                    pass
            e.accept()
            return
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e) -> None:  # noqa: N802
        if self._press_at is None or self._dragging:
            return
        if not (e.buttons() & Qt.LeftButton):
            return
        if (e.globalPosition().toPoint() - self._press_at).manhattanLength() < 8:
            return
        self._dragging = True
        try:
            drag = QDrag(self)
            md = QMimeData()
            md.setText("🍚")
            md.setData("application/x-paopao-feed", b"rice")
            drag.setMimeData(md)
            try:
                pix = _drag_icon_pixmap("🍚")
                if not pix.isNull():
                    drag.setPixmap(pix)
                    drag.setHotSpot(pix.rect().center())
            except Exception:  # noqa: BLE001
                pass
            print("[rice] 从饭碗按钮拖出去了", flush=True)
            drag.exec(Qt.CopyAction)
        except Exception as exc:  # noqa: BLE001
            print("[rice] 拖动失败：%s" % exc, flush=True)
        finally:
            self._press_at = None
            self._dragging = False
            pet = getattr(getattr(self, "quick", None), "pet", None)
            if pet is not None:
                try:
                    pet._feed_drag_end()
                except Exception:  # noqa: BLE001
                    pass

    def mouseReleaseEvent(self, e) -> None:  # noqa: N802
        was_drag = self._dragging
        had_press = self._press_at is not None
        self._press_at = None
        self._dragging = False
        if e.button() == Qt.LeftButton and had_press and not was_drag:
            # 只点了一下不算喂：提醒她拖过去（气泡，不出声）
            pet = getattr(self.quick, "pet", None)
            if pet is not None:
                try:
                    pet._feed_drag_end()
                    pet.say("拖到本鲸鱼娘身上才算喂啦。", priority=0, immediate=True)
                except Exception:  # noqa: BLE001
                    pass
            return
        pet = getattr(getattr(self, "quick", None), "pet", None)
        if pet is not None:
            try:
                pet._feed_drag_end()
            except Exception:  # noqa: BLE001
                pass
        super().mouseReleaseEvent(e)


class _PettingHandButton(QPushButton):
    """快速聊天窗口里的 ✋：拖到桌宠不同部位有不同反应（只点不算）。"""

    MIME = "application/x-paopao-pet"

    def __init__(self, quick):
        super().__init__("✋", quick)
        self.quick = quick
        self.setFixedSize(22, 22)
        self.setCursor(Qt.OpenHandCursor)
        # 拖完松手别在手图标周围留虚线焦点框（保留输入框原来的焦点）。
        self.setFocusPolicy(Qt.NoFocus)
        self.setToolTip("拖到泡泡身上摸摸，不同部位反应不一样（只点不算）")
        self.setAccessibleName("抚摸桌宠")
        self.setStyleSheet(
            "QPushButton{background:#fff0f3;border:1px solid #ecc9d2;border-radius:8px;"
            "font-size:13px;padding:0;}"
            "QPushButton:hover{background:#ffe3eb;}"
            "QPushButton:pressed{background:#f6d1dc;}")
        self._press_at = None
        self._dragging = False

    @classmethod
    def _make_mime(cls):
        """只带自定义 MIME，不带文字：免得被别的落点当成笔记或喂饭。"""
        md = QMimeData()
        md.setData(cls.MIME, b"hand")
        return md

    def _pet(self):
        return getattr(getattr(self, "quick", None), "pet", None)

    def mousePressEvent(self, e) -> None:  # noqa: N802
        if e.button() == Qt.LeftButton:
            self._press_at = e.globalPosition().toPoint()
            self._dragging = False
            # 和饭碗按钮一样：拖放开始前先让桌宠窗口不穿透，OLE 才肯认她当落点。
            pet = self._pet()
            if pet is not None:
                try:
                    pet._pet_drag_begin()
                except Exception:  # noqa: BLE001
                    pass
            e.accept()
            return
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e) -> None:  # noqa: N802
        if self._press_at is None or self._dragging:
            return
        if not (e.buttons() & Qt.LeftButton):
            return
        if (e.globalPosition().toPoint() - self._press_at).manhattanLength() < 8:
            return
        self._dragging = True
        try:
            drag = QDrag(self)
            drag.setMimeData(self._make_mime())
            try:
                pix = _drag_icon_pixmap("✋")
                if not pix.isNull():
                    drag.setPixmap(pix)
                    drag.setHotSpot(pix.rect().center())
            except Exception:  # noqa: BLE001
                pass
            print("[petting] 从手按钮拖出去了", flush=True)
            drag.exec(Qt.CopyAction)
        except Exception as exc:  # noqa: BLE001
            print("[petting] 拖动失败：%s" % exc, flush=True)
        finally:
            self._press_at = None
            self._dragging = False
            pet = self._pet()
            if pet is not None:
                try:
                    pet._pet_drag_end()
                except Exception:  # noqa: BLE001
                    pass

    def mouseReleaseEvent(self, e) -> None:  # noqa: N802
        was_drag = self._dragging
        had_press = self._press_at is not None
        self._press_at = None
        self._dragging = False
        if e.button() == Qt.LeftButton and had_press and not was_drag:
            pet = self._pet()
            if pet is not None:
                try:
                    pet._pet_drag_end()
                    pet.say("光点可不行，把本鲸鱼娘的手拖到身上来摸嘛。",
                            priority=0, immediate=True)
                except Exception:  # noqa: BLE001
                    pass
            return
        pet = self._pet()
        if pet is not None:
            try:
                pet._pet_drag_end()
            except Exception:  # noqa: BLE001
                pass
        super().mouseReleaseEvent(e)


class _ExternalWindow:
    """z-order 栈里的跨进程窗口（网关的「泡泡气泡（全屏）」）。"""

    def __init__(self, hwnd: int):
        self._hwnd = int(hwnd)
        self.name = "external_bubble"

    def winId(self):  # noqa: N802
        return self._hwnd

    def isVisible(self):  # noqa: N802
        return True


class Bubble(QWidget):
    """照原版 classic_top：圆角卡片 + 底部小尖角 + 三层软阴影，边框 1px。"""

    PADX = 10
    PADY = 8
    EDGE = 4          # 左右留白
    TOP = 3           # 上留白
    BOTTOM = 10       # 下留白（尾巴区）
    TAIL_HALF = 6
    RADIUS = 14
    SHADOW = ((4.0, 6, 1.5), (2.5, 10, 1.25), (1.0, 18, 1.0))  # (宽, alpha, y 偏移)

    def __init__(self):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.pet = None
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.label = QLabel(self)
        self.label.setWordWrap(True)
        self.label.setStyleSheet(
            "background: transparent; border: none; color: %s; font-size: 14px;"
            % BUBBLE["foreground"])
        # 气泡自己接鼠标（文字一起可拖动/可点击复制）；QLabel 不拦截。
        self.label.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        # 2026-12-23：有的气泡会在文字上方带一张蓝色大肥鱼二创表情包（情绪到了才发，不是每条都有）
        self.meme_label = QLabel(self)
        self.meme_label.setStyleSheet("background: transparent; border: none;")
        self.meme_label.setAlignment(Qt.AlignCenter)
        self.meme_label.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.meme_label.hide()
        self._img_path = ""
        self._img_key = ""
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.hide)
        self.chat_cb = None
        self._tail_x = -1
        self._tail_dir = "down"
        self._tail_pos = -1
        self._click_cb = None
        self._drag_urls: list[str] = []
        self._drag_emoji = "📄"
        self._dur_ms = 2600
        self._item_mode = False
        self._press_at = None
        self._dragging = False

    def mousePressEvent(self, e) -> None:
        # 普通气泡：按下去不立刻弹聊天，等松开才点（这样收件气泡才能左键拖出文件）。
        if e.button() == Qt.LeftButton:
            self._press_at = e.globalPosition().toPoint()
            self._dragging = False
            e.accept()
            return
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e) -> None:  # noqa: N802
        if self._press_at is None or self._dragging or not self._drag_urls:
            return
        if not (e.buttons() & Qt.LeftButton):
            return
        if (e.globalPosition().toPoint() - self._press_at).manhattanLength() < 8:
            return
        self._dragging = True
        self.timer.stop()
        try:
            drag = QDrag(self)
            md = QMimeData()
            md.setUrls([QUrl.fromLocalFile(str(p)) for p in self._drag_urls])
            drag.setMimeData(md)
            try:
                pix = _drag_icon_pixmap(self._drag_emoji or "📄")
                if not pix.isNull():
                    drag.setPixmap(pix)
                    drag.setHotSpot(pix.rect().center())
            except Exception:  # noqa: BLE001
                pass
            print("[handover] 从气泡拖出文件：%s" % self._drag_urls, flush=True)
            drag.exec(Qt.CopyAction)
        except Exception as exc:  # noqa: BLE001
            print("[handover] 气泡拖出失败：%s" % exc, flush=True)
        finally:
            self._press_at = None
            self._dragging = False
            if self.isVisible():
                try:
                    self.timer.start(int(self._dur_ms or 2600))
                except Exception:  # noqa: BLE001
                    pass

    def mouseReleaseEvent(self, e) -> None:  # noqa: N802
        if e.button() == Qt.LeftButton:
            had_press = self._press_at is not None
            was_drag = self._dragging
            self._press_at = None
            self._dragging = False
            e.accept()
            if had_press and not was_drag:
                if callable(self._click_cb):
                    try:
                        self._click_cb()
                    except Exception as exc:  # noqa: BLE001
                        print("[handover] 气泡点击回调失败：%s" % exc, flush=True)
                elif callable(self.chat_cb):
                    self.chat_cb()
            return
        super().mouseReleaseEvent(e)

    def _surface_path(self) -> QPainterPath:
        body = QRectF(self.EDGE, self.TOP,
                      self.width() - 2 * self.EDGE,
                      self.height() - self.TOP - self.BOTTOM)
        path = QPainterPath()
        path.addRoundedRect(body, self.RADIUS, self.RADIUS)
        # 尾巴真的指向她：place() 会按「她的可见中心 - 气泡左边」算 _tail_pos；
        # 贴屏幕边、气泡被整体往里夹时，尾巴仍能偏到她那边，不再傻傻固定在气泡正中。
        pos = float(getattr(self, "_tail_pos", -1) or -1)
        if getattr(self, "_tail_dir", "down") != "down":
            pos = -1
        cx = pos if pos >= 0 else self.width() / 2.0
        cx = max(body.left() + self.TAIL_HALF + 2,
                 min(body.right() - self.TAIL_HALF - 2, cx))
        base_y = body.bottom() - 2
        tail = QPainterPath()
        tail.moveTo(cx - self.TAIL_HALF, base_y)
        tail.lineTo(cx, self.height() - 4)
        tail.lineTo(cx + self.TAIL_HALF, base_y)
        tail.closeSubpath()
        return path.united(tail).simplified()

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        path = self._surface_path()
        base = QColor(BUBBLE["shadow"])
        for width, alpha, offset_y in self.SHADOW:
            color = QColor(base)
            color.setAlpha(alpha)
            p.setBrush(color)
            p.setPen(QPen(color, width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.drawPath(QTransform.fromTranslate(0, offset_y).map(path))
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(BUBBLE["background"]))
        p.drawPath(path)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor(BUBBLE["border"]), 1.0))
        p.drawPath(path)

    def place(self, pet_x: int, pet_y: int, pet_w: int, head_top: int,
              pet_bottom: int | None = None) -> None:
        """按原版 bubble_rect_for_anchor 选位（say 和拖动跟随共用）。"""
        # 照原版 bubble_rect_for_anchor：按「贴头顶 → 头顶左/右 → 她左右两侧 → 脚下」
        # 依次试，取第一个「在屏幕内且不压到她」的位置；都不行才 clamp 到重叠最小。
        screen = QApplication.primaryScreen().availableGeometry()
        w, h = self.width(), self.height()
        gap = 12
        # 她的可见轮廓（不是整个透明窗口，否则左右永远压着她）
        vx0, vy0, vx1, vy1 = self._vb_for_bubble()
        ax, ay, aw, ah = pet_x + vx0, pet_y + vy0, max(1, vx1 - vx0), max(1, vy1 - vy0)
        anchor = QRect(ax, ay, aw, ah)
        cx = anchor.center().x() - w // 2
        left_x = anchor.left() - w + max(24, aw // 3)
        right_x = anchor.right() - max(24, aw // 3)
        above_y = head_top - h - gap
        below_y = anchor.bottom() + gap
        mid_y = anchor.center().y() - h // 2
        # 2026-12-19：优先「正上方」。以前要求整只气泡都在屏幕内，贴右边缘时正上方只差几像素
        # 就被判不合格，转去试 (left_x, above_y)——气泡被整只甩到她左边，尾巴还对着空气。
        # 现在正上方放不下时只把 x 夹进屏幕（最小横移，右边缘就贴齐屏幕右边），只要还在她
        # 头顶上方（不与她的可见轮廓相交）就用它；尾巴位置下面另算，会指向她。
        chosen = None
        if w <= screen.width() and above_y >= screen.top() and above_y + h - 1 <= screen.bottom():
            top_x = min(max(int(cx), int(screen.left())),
                        int(screen.right()) - w + 1)
            top_r = QRect(int(top_x), int(above_y), w, h)
            if not top_r.intersects(anchor):
                chosen = top_r
        candidates = [
            (cx, above_y), (left_x, above_y), (right_x, above_y),
            (anchor.right() + gap, mid_y), (anchor.left() - w - gap, mid_y),
            (cx, below_y),
        ]
        if chosen is None:
            for px, py in candidates:
                r = QRect(int(px), int(py), w, h)
                if screen.contains(r) and not r.intersects(anchor):
                    chosen = r
                    break
        if chosen is None:
            best, best_area = None, None
            for px, py in candidates:
                x = min(max(int(px), screen.left()), screen.right() - w + 1)
                y = min(max(int(py), screen.top()), screen.bottom() - h + 1)
                r = QRect(x, y, w, h)
                ov = r.intersected(anchor)
                area = max(0, ov.width()) * max(0, ov.height())
                if best is None or area < best_area:
                    best, best_area = r, area
            chosen = best
        # 尾巴朝着她那一侧
        acx, acy = anchor.center().x(), anchor.center().y()
        if chosen.y() + chosen.height() <= anchor.top():
            self._tail_dir, self._tail_pos = "down", acx - chosen.x()
        elif chosen.y() >= anchor.bottom():
            self._tail_dir, self._tail_pos = "up", acx - chosen.x()
        elif chosen.x() >= anchor.right():
            self._tail_dir, self._tail_pos = "left", acy - chosen.y()
        else:
            self._tail_dir, self._tail_pos = "right", acy - chosen.y()
        self.move(chosen.x(), chosen.y())

    def _vb_for_bubble(self):
        return getattr(self, "_pet_vb", (153, 46, 306, 238))

    def _meme_pixmap(self, path: str):
        """读表情包并缩成气泡里合适的大小；圆角裁一下，不让白底方角显得突兀。"""
        try:
            if not path or not os.path.isfile(path):
                return QPixmap()
            pm = QPixmap(path)
            if pm.isNull():
                return pm
            # 2026-12-26：按屏幕缩放比生成物理像素图。之前只缩到 210 逻辑像素（125%/150% 屏上
            # 又被 Qt/Windows 放大一遍）所以糊；现在 210×190 是逻辑上限，按 dpr 准备 262×238 物理像素，
            # 再 setDevicePixelRatio，显示尺寸不变但像素够了。
            try:
                dpr = float(self.devicePixelRatioF() or 1.0)
            except Exception:  # noqa: BLE001
                dpr = 1.0
            dpr = max(1.0, min(3.0, dpr))
            maxw, maxh = (210, 190) if not getattr(self, "_say_big", False) else (260, 220)
            limit_w, limit_h = int(round(maxw * dpr)), int(round(maxh * dpr))
            if pm.width() > limit_w or pm.height() > limit_h:
                pm = pm.scaled(limit_w, limit_h, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            elif dpr > 1.0 and (pm.width() < limit_w or pm.height() < limit_h):
                # 小图也别在放大屏上被二次插值：直接平滑缩放到物理像素上限
                pm = pm.scaled(limit_w, limit_h, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            out = QPixmap(pm.size())
            out.fill(Qt.transparent)
            pp = QPainter(out)
            pp.setRenderHint(QPainter.Antialiasing)
            rp = QPainterPath()
            rr = min(14.0 * dpr, pm.width() / 10.0, pm.height() / 10.0)
            rp.addRoundedRect(QRectF(0.5, 0.5, pm.width() - 1.0, pm.height() - 1.0), rr, rr)
            pp.setClipPath(rp)
            pp.drawPixmap(0, 0, pm)
            pp.end()
            out.setDevicePixelRatio(dpr)
            try:
                print("[meme] 高清渲染 %dx%d物理px dpr=%.2f → %.0fx%.0f逻辑px"
                      % (out.width(), out.height(), dpr, out.width() / dpr, out.height() / dpr), flush=True)
            except Exception:  # noqa: BLE001
                pass
            return out
        except Exception:  # noqa: BLE001
            return QPixmap()

    def say(self, text: str, pet_x: int, pet_y: int, pet_w: int, head_top: int,
            sticky: bool = False, duration_ms: int | None = None,
            pet_bottom: int | None = None, big: bool = False, image: str = "",
            click_cb=None, drag_urls=None, drag_emoji: str = "📄",
            plain_text: bool = False) -> None:
        # 把换行和连续空白压成单个空格：免得气泡里出现一行空行
        text = " ".join(str(text or "").split())
        if not text:
            return
        self._click_cb = click_cb
        self._drag_urls = [str(p) for p in (drag_urls or []) if str(p)]
        self._drag_emoji = str(drag_emoji or "📄")
        self._item_mode = bool(click_cb is not None or self._drag_urls)
        self._dur_ms = int(duration_ms or 2600)
        self._press_at = None
        self._dragging = False
        self.label.setTextFormat(Qt.PlainText if plain_text else Qt.AutoText)
        self._say_big = bool(big)
        # 直播回弹幕：字放大一倍（14px → 28px）。label 的字体走样式表，
        # 光 setFont 会被样式表里的 font-size 盖掉，所以这里直接改样式。
        self.label.setStyleSheet(
            "background: transparent; border: none; color: %s; font-size: %dpx;"
            % (BUBBLE["foreground"], 28 if big else 14))
        self.label.setText(text)
        # 2026-12-23：表情包在文字上方，短边不超过 210/190 逻辑像素；没有图就完全走旧尺寸
        img_path = str(image or "") if not big else ""
        pm = self._meme_pixmap(img_path) if img_path else QPixmap()
        has_img = not pm.isNull()
        if has_img:
            img_dpr = float(pm.devicePixelRatio() or 1.0)
            iw = max(1, int(round(pm.width() / img_dpr)))
            ih = max(1, int(round(pm.height() / img_dpr)))
            self.meme_label.setPixmap(pm)
            self.meme_label.setFixedSize(iw, ih)
            self.meme_label.show()
            self._img_path = img_path
            try:
                self._img_key = "%s|%.0f|%.2f" % (img_path, os.path.getmtime(img_path), img_dpr)
            except OSError:
                self._img_key = img_path
        else:
            iw = ih = 0
            self.meme_label.clear()
            self.meme_label.hide()
            self._img_path = ""
            self._img_key = ""
        fm = self.label.fontMetrics()
        need = fm.horizontalAdvance(text) + 8
        # 直播回弹幕：框也跟着放大（原版 bubble_scale=2.0 是整框放大，不只字）
        limit = 620 if big else 300
        if has_img:
            limit = min(limit, 240)
        lw = int(max(70, min(limit, need)))
        self.label.setFixedWidth(lw)
        lh = self.label.heightForWidth(lw)
        if lh <= 0:
            lh = fm.height()
        gap = 7 if has_img else 0
        total_w = max(lw, iw) + 2 * (self.EDGE + self.PADX)
        img_y = self.TOP + self.PADY
        text_y = img_y + (ih + gap if has_img else 0)
        if has_img:
            self.meme_label.setGeometry((total_w - iw) // 2, img_y, iw, ih)
        self.label.setGeometry((total_w - lw) // 2, text_y, lw, lh)
        self.resize(total_w, text_y + lh + self.PADY + self.BOTTOM)
        self.place(pet_x, pet_y, pet_w, head_top, pet_bottom)
        self.show()
        # 统一层级：桌宠 < 气泡 < 快速对话 < 菜单 < 右键菜单
        try:
            if self.pet is not None and hasattr(self.pet, "_raise_stack"):
                self.pet._raise_stack()
            else:
                self.raise_()
        except Exception:  # noqa: BLE001
            self.raise_()
        if sticky:
            self.timer.stop()
        else:
            self.timer.start(int(self._dur_ms or 2600))


class SelfPlayBar(QWidget):
    """她自己玩的时候，屏幕右上角的小条：设置 + 退出。"""

    def __init__(self, pet):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.pet = pet
        self.on = False
        self.goal = ""
        wrap = QWidget(self)
        wrap.setObjectName("spwrap")
        wrap.setStyleSheet(
            "#spwrap{background:rgba(255,252,244,.94);border:1px solid #e3d3ae;"
            "border-radius:12px;}")
        lay = QHBoxLayout(wrap)
        lay.setContentsMargins(10, 6, 10, 6)
        lay.setSpacing(8)
        self.label = QLabel("她自己玩中")
        self.label.setStyleSheet("color:#7a5c1e;font-size:12px;font-weight:600;")
        btn_set = QPushButton("设置")
        btn_out = QPushButton("退出")
        for b in (btn_set, btn_out):
            b.setCursor(Qt.PointingHandCursor)
            b.setStyleSheet(
                "QPushButton{background:#f6e2b3;border:1px solid #e3c98c;border-radius:8px;"
                "color:#7a5c1e;padding:2px 10px;font-size:12px;}"
                "QPushButton:hover{background:#f0d49a;}")
        btn_set.clicked.connect(self._settings)
        btn_out.clicked.connect(self._quit)
        lay.addWidget(self.label)
        lay.addWidget(btn_set)
        lay.addWidget(btn_out)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(wrap)
        self.resize(230, 44)

    def show_for(self, status: dict) -> None:
        status = status or {}
        self.goal = str(status.get("goal") or self.goal or "")
        text = str(status.get("activity") or "").strip() or "在摸鱼"
        if len(text) > 34:
            text = text[:33] + "…"
        self.label.setText(text)
        self.label.setToolTip(text)
        try:
            self.layout().activate()
            self.resize(max(230, min(560, self.sizeHint().width())), 44)
        except Exception:  # noqa: BLE001
            self.resize(230, 44)
        scr = QApplication.primaryScreen().availableGeometry()
        self.move(scr.right() - self.width() - 16, scr.top() + 16)
        self.show()
        self.on = True

    def hide_bar(self) -> None:
        self.hide()
        self.on = False

    def _settings(self) -> None:
        dlg = QDialog(self)
        dlg.setWindowTitle("她自己玩 · 设置")
        dlg.setMinimumWidth(420)
        lay = QVBoxLayout(dlg)
        lay.addWidget(QLabel("这次的目标（可以留空）："))
        goal = QLineEdit(dlg)
        goal.setText(self.goal)
        goal.setPlaceholderText("比如：整理一下我的文件夹")
        lay.addWidget(goal)
        row = QHBoxLayout()
        row.addWidget(QLabel("玩多久（分钟，0 = 不限）："))
        mins = QSpinBox(dlg)
        mins.setRange(0, 240)
        mins.setValue(30)
        row.addWidget(mins)
        lay.addLayout(row)
        lay.addWidget(QLabel("她能打开的程序："))
        progs = QListWidget(dlg)
        progs.setMinimumHeight(120)
        allow = {}
        try:
            import urllib.request as _u
            with _u.urlopen(GATEWAY_URL + "/selfplay", timeout=2) as r:
                st = json.loads(r.read().decode("utf-8", "replace"))
            allow = dict(st.get("allow_open") or {})
        except Exception:  # noqa: BLE001
            pass
        for nm in sorted(allow):
            progs.addItem("%s  →  %s" % (nm, allow[nm]))
        lay.addWidget(progs)
        rows = QHBoxLayout()
        add_b = QPushButton("添加程序…")
        del_b = QPushButton("删除选中")
        rows.addWidget(add_b)
        rows.addWidget(del_b)
        rows.addStretch(1)
        lay.addLayout(rows)

        def add_prog() -> None:
            from PySide6.QtWidgets import QFileDialog
            path, _f = QFileDialog.getOpenFileName(
                dlg, "选一个程序（exe）", "", "程序 (*.exe);;所有文件 (*.*)")
            if not path:
                return
            name = os.path.splitext(os.path.basename(path))[0]
            import re as _re
            name = _re.sub(r"[^\w\u4e00-\u9fff]+", "", name)[:16] or "程序"
            allow[name] = path
            progs.addItem("%s  →  %s" % (name, path))

        def del_prog() -> None:
            it = progs.currentItem()
            if it is None:
                return
            nm = it.text().split("  →  ")[0]
            allow.pop(nm, None)
            progs.takeItem(progs.row(it))

        add_b.clicked.connect(add_prog)
        del_b.clicked.connect(del_prog)
        bar = QHBoxLayout()
        ok = QPushButton("保存")
        cancel = QPushButton("取消")
        bar.addStretch(1)
        bar.addWidget(cancel)
        bar.addWidget(ok)
        lay.addLayout(bar)
        cancel.clicked.connect(dlg.reject)

        def save() -> None:
            try:
                import urllib.request as _u
                body = json.dumps({"goal": goal.text(), "minutes": mins.value(),
                                   "allow_open": allow}).encode()
                req = _u.Request(GATEWAY_URL + "/selfplay/config", data=body,
                                 headers={"Content-Type": "application/json"})
                _u.urlopen(req, timeout=3).read()
            except Exception as exc:  # noqa: BLE001
                print("[selfplay] 保存设置失败：%s" % exc, flush=True)
            dlg.accept()

        ok.clicked.connect(save)
        dlg.exec()

    def _quit(self) -> None:
        st = {}
        try:
            import urllib.request as _u
            with _u.urlopen(GATEWAY_URL + "/selfplay?enabled=0", timeout=3) as r:
                st = json.loads(r.read().decode("utf-8", "replace"))
        except Exception:  # noqa: BLE001
            st = {}
        if st.get("stopping") or st.get("enabled"):
            # 她正改文件/走流程：这次只是请求收尾，等当前这步做完再真正关
            self.show_for(st)
            try:
                self.pet.say("好，等本鲸鱼娘把手上这步收个尾就回来。", priority=1)
            except Exception:  # noqa: BLE001
                pass
            return
        self.hide_bar()
        try:
            self.pet.say("行，我回来坐着。", priority=1)
        except Exception:  # noqa: BLE001
            pass


def _mci_send(cmd: str):
    """WinMM MCI 一句话命令。成功返回状态字符串（可能为空），失败返回 None。"""
    try:
        buf = ctypes.create_unicode_buffer(512)
        rc = ctypes.windll.winmm.mciSendStringW(str(cmd), buf, 511, 0)
        return buf.value if rc == 0 else None
    except Exception:  # noqa: BLE001
        return None


class _QuickChatInput(QLineEdit):
    """快速对话输入框：输入法组词或刚选字时的回车只归输入法，不能当“发送”。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._ime_preedit = ""
        self._ime_commit_at = 0.0

    def inputMethodEvent(self, event) -> None:  # noqa: N802
        try:
            pre = event.preeditString() or ""
            self._ime_preedit = pre
            if event.commitString():
                self._ime_commit_at = time.monotonic()
        except Exception:  # noqa: BLE001
            pass
        super().inputMethodEvent(event)
        try:
            if not (event.preeditString() or ""):
                self._ime_preedit = ""
        except Exception:  # noqa: BLE001
            pass

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            # Windows 中文输入法选候选字也用回车；这时绝不能触发 returnPressed。
            if self._ime_preedit or (time.monotonic() - self._ime_commit_at) < 0.20:
                event.ignore()
                return
        super().keyPressEvent(event)


class QuickChat(QWidget):
    """点气泡弹出来的快速对话：上面是历史，下面输入发送，叉掉只是藏起来。

    和原版那个「快速对话」一个意思：再点开还能看到上次聊到哪儿。
    """

    PAD = 10
    TAIL = 10
    reply_ready = Signal(str)

    def __init__(self, pet):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.pet = pet
        self.history: list[tuple[str, str]] = []
        self._load_history()
        self._sync_lock = threading.Lock()
        self._sync_q: queue.Queue = queue.Queue()
        self._sync_host_port = 0
        self._sync_probe_at = 0.0
        threading.Thread(target=self._sync_worker, daemon=True,
                         name="pet-chat-sync").start()

        self.title = QLabel("快速对话", self)
        self.title.setStyleSheet("color:%s;font-size:13px;font-weight:600;" % BUBBLE["foreground"])

        self.close_btn = QPushButton("×", self)
        self.close_btn.setFixedSize(22, 22)
        self.close_btn.setCursor(Qt.PointingHandCursor)
        self.close_btn.setStyleSheet(
            "QPushButton{background:#f6e2b3;border:none;border-radius:6px;color:#7a5c1e;font-size:14px;}"
            "QPushButton:hover{background:#f0d49a;}")
        self.close_btn.clicked.connect(self.hide)

        self.view = QTextBrowser(self)
        self.view.setStyleSheet(
            "QTextBrowser{background:transparent;border:none;color:%s;font-size:13px;}" % BUBBLE["foreground"])

        self.input = _QuickChatInput(self)
        self.input.setPlaceholderText("输入消息，回车发送…")
        self.input.setStyleSheet(
            "QLineEdit{background:#ffffff;border:1px solid #e8d6a8;border-radius:8px;"
            "padding:4px 8px;color:%s;}" % BUBBLE["foreground"])
        self.input.returnPressed.connect(self.send_text)

        self.send_btn = QPushButton("发送", self)
        self.send_btn.setCursor(Qt.PointingHandCursor)
        self.send_btn.setStyleSheet(
            "QPushButton{background:#f6e2b3;border:1px solid #e3c98c;border-radius:8px;"
            "color:#7a5c1e;padding:4px 10px;}QPushButton:hover{background:#f0d49a;}")
        self.send_btn.clicked.connect(self.send_text)

        # 2026-12-15 晚：饭碗按钮 🍚——**拖到她身上才算喂**（只点提醒一下）
        self.rice_btn = _RiceButton(self)
        # 2026-12-27：抚摸按钮 ✋——放在饭碗左边，拖到她身上不同部位才有反应
        self.hand_btn = _PettingHandButton(self)

        self.expand_btn = QPushButton("⤢", self)
        self.expand_btn.setFixedSize(22, 22)
        self.expand_btn.setToolTip("展开成对话窗口")
        self.expand_btn.setCursor(Qt.PointingHandCursor)
        self.expand_btn.setStyleSheet(
            "QPushButton{background:#f6e2b3;border:none;border-radius:6px;color:#7a5c1e;font-size:13px;}"
            "QPushButton:hover{background:#f0d49a;}")
        self.expand_btn.clicked.connect(self._expand)
        self.reply_ready.connect(self._on_reply)
        self.resize(340, 250)
        self._render()

    def _expand(self) -> None:
        """展开：打开小游戏窗口里的「对话窗口」整页。"""
        self.hide()
        try:
            self.pet._menu_chat()
        except Exception as exc:  # noqa: BLE001
            print("[chat] 展开失败：%s" % exc, flush=True)

    # ---------------- 快速对话的记录：存盘 + 同步到「对话窗口」（2026-12-15 晚） ----------------
    HIST_FILE = BASE_DIR / "quick_chat_history.json"
    HIST_MAX = 20

    def _load_history(self) -> None:
        """读上次的快速对话记录（存文件，重启也还在；最多 20 条）。"""
        try:
            with open(str(self.HIST_FILE), "r", encoding="utf-8") as f:
                data = json.load(f)
            out = []
            for m in (data if isinstance(data, list) else []):
                if not isinstance(m, dict):
                    continue
                who = str(m.get("who") or m.get("role") or "")
                text = str(m.get("text") or "")
                if not text:
                    continue
                if who in ("you", "user"):
                    out.append(("user", text))
                elif who in ("her", "pet", "assistant"):
                    out.append(("assistant", text))
            self.history = out[-self.HIST_MAX:]
        except Exception:  # noqa: BLE001
            self.history = []

    def _save_history(self) -> None:
        try:
            data = [{"who": "you" if role == "user" else "her",
                     "text": str(text or "")[:500]}
                    for role, text in self.history[-self.HIST_MAX:]]
            tmp = str(self.HIST_FILE) + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False)
            os.replace(tmp, str(self.HIST_FILE))
        except Exception as exc:  # noqa: BLE001
            print("[chat] 保存快速对话记录失败：%s" % exc, flush=True)

    def _add_history(self, role: str, text: str) -> None:
        self.history.append((role, str(text or "")))
        self.history = self.history[-self.HIST_MAX:]
        self._save_history()
        try:
            # 2026-12-15 晚：同步对话窗口要顺序试 8765~8789 一堆端口，以前是在主线程里做的——
            # 端口都不通时能卡十几秒（喂饭拖到她身上「会卡」就是这里堵住了）。
            # 丢给后台一个队列按顺序写，不堵界面，也不会两条记录乱序。
            self._sync_q.put((role, text))
        except Exception as exc:  # noqa: BLE001
            print("[chat] 同步对话窗口失败：%s" % exc, flush=True)

    def _sync_worker(self) -> None:
        """后台按顺序同步聊天记录（端口探测慢也没关系）。"""
        while True:
            try:
                role, text = self._sync_q.get()
            except Exception:  # noqa: BLE001
                return
            try:
                self._sync_to_chat_window(role, text)
            except Exception as exc:  # noqa: BLE001
                print("[chat] 同步对话窗口失败：%s" % exc, flush=True)
            finally:
                try:
                    self._sync_q.task_done()
                except Exception:  # noqa: BLE001
                    pass

    def _sync_to_chat_window(self, role: str, text: str) -> None:
        """把这条也写进「对话窗口」（小游戏窗口里的聊天页）的聊天记录。

        对话窗口开着（小游戏宿主在 8765~8789）就走它的 /api/chat_sync（只加记录、不触发 AI 回复）；
        没开着就直接写它的 聊天记录.json，下次打开对话窗口能接着看到。
        """
        txt = str(text or "").strip()[:500]
        if not txt:
            return
        payload = {"who": "you" if role == "user" else "her", "text": txt}
        body = json.dumps({"msgs": [payload]}, ensure_ascii=False).encode("utf-8")
        # 2026-12-15 晚：顺序试 25 个端口每个都要等超时的话很慢；扫过一次没开就 20 秒内别再扫，
        # 直接落 聊天记录.json（下次打开对话窗口照样能看到）。
        now = time.time()
        found_port = int(getattr(self, "_sync_host_port", 0) or 0)
        if found_port:
            probe_ports = [found_port]
        elif now - float(getattr(self, "_sync_probe_at", 0.0) or 0.0) >= 20.0:
            probe_ports = list(range(8765, 8790))
        else:
            probe_ports = []
        if probe_ports:
            self._sync_probe_at = now
        for port in probe_ports:
            try:
                req = urllib.request.Request(
                    "http://127.0.0.1:%d/api/chat_sync" % port, data=body,
                    headers={"Content-Type": "application/json"})
                with urllib.request.urlopen(req, timeout=0.3) as resp:
                    if int(getattr(resp, "status", 200) or 200) == 200:
                        resp.read()
                        self._sync_host_port = port
                        return
            except Exception:  # noqa: BLE001
                if port == found_port:
                    self._sync_host_port = 0
                continue
        try:
            # 后台线程可能同时写（喂饭一次加两条）：串行化读-改-写，别互相盖或抢同一个 .tmp
            with self._sync_lock:
                data = []
                if os.path.exists(CHAT_WIN_RECORD):
                    try:
                        with open(CHAT_WIN_RECORD, "r", encoding="utf-8") as f:
                            got = json.load(f)
                        if isinstance(got, list):
                            data = [m for m in got if isinstance(m, dict)]
                    except Exception:  # noqa: BLE001
                        data = []
                data.append(payload)
                tmp = CHAT_WIN_RECORD + ".tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(data[-400:], f, ensure_ascii=False)
                os.replace(tmp, CHAT_WIN_RECORD)
        except Exception as exc:  # noqa: BLE001
            print("[chat] 写对话窗口记录失败：%s" % exc, flush=True)

    # ---------------- 外观 ----------------
    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        body = QRectF(self.PAD, self.PAD,
                      self.width() - 2 * self.PAD,
                      self.height() - 2 * self.PAD - self.TAIL)
        path = QPainterPath()
        path.addRoundedRect(body, 14, 14)
        d = getattr(self, "_tail_dir", "down")
        pos = getattr(self, "_tail_pos", -1)
        tail = QPainterPath()
        if d == "down":
            cx = pos if pos >= 0 else self.width() / 2.0
            cx = max(body.left() + 8, min(body.right() - 8, cx))
            tail.moveTo(cx - 8, body.bottom() - 1)
            tail.lineTo(cx, body.bottom() + self.TAIL)
            tail.lineTo(cx + 8, body.bottom() - 1)
        elif d == "up":
            cx = pos if pos >= 0 else self.width() / 2.0
            cx = max(body.left() + 8, min(body.right() - 8, cx))
            tail.moveTo(cx - 8, body.top() + 1)
            tail.lineTo(cx, body.top() - self.TAIL)
            tail.lineTo(cx + 8, body.top() + 1)
        elif d == "left":
            cy = pos if pos >= 0 else self.height() / 2.0
            cy = max(body.top() + 8, min(body.bottom() - 8, cy))
            tail.moveTo(body.left() + 1, cy - 8)
            tail.lineTo(body.left() - self.TAIL, cy)
            tail.lineTo(body.left() + 1, cy + 8)
        else:
            cy = pos if pos >= 0 else self.height() / 2.0
            cy = max(body.top() + 8, min(body.bottom() - 8, cy))
            tail.moveTo(body.right() - 1, cy - 8)
            tail.lineTo(body.right() + self.TAIL, cy)
            tail.lineTo(body.right() - 1, cy + 8)
        tail.closeSubpath()
        path = path.united(tail).simplified()
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(BUBBLE["background"]))
        p.drawPath(path)
        p.setPen(QPen(QColor(BUBBLE["border"]), 1.0))
        p.setBrush(Qt.NoBrush)
        p.drawPath(path)

    def _layout(self) -> None:
        w = self.width()
        # 顶栏从右往左：× / 展开 / 饭碗 / 抚摸手；标题缩一点，别和手按钮撞上。
        self.title.setGeometry(self.PAD + 10, self.PAD + 8, max(80, w - 2 * self.PAD - 136), 20)
        self._update_title()
        self.close_btn.setGeometry(w - self.PAD - 32, self.PAD + 8, 22, 22)
        self.rice_btn.setGeometry(w - self.PAD - 88, self.PAD + 8, 22, 22)
        self.hand_btn.setGeometry(w - self.PAD - 116, self.PAD + 8, 22, 22)
        if getattr(self, 'expand_btn', None) is not None:
            self.expand_btn.setGeometry(w - self.PAD - 60, self.PAD + 8, 22, 22)
            self.expand_btn.show()
        top = self.PAD + 38
        bottom = self.height() - self.PAD - self.TAIL - 44
        self.view.setGeometry(self.PAD + 10, top, w - 2 * (self.PAD + 10), max(60, bottom - top))
        row_y = self.height() - self.PAD - self.TAIL - 34
        self.input.setGeometry(self.PAD + 10, row_y,
                               w - 2 * (self.PAD + 10) - 62, 30)
        self.send_btn.setGeometry(w - self.PAD - 62 + 8, row_y, 52, 30)

    def _update_title(self) -> None:
        """标题上带今天的白饭碗数（喂了就有存在感）。"""
        n = 0
        try:
            n = int(self.pet._rice_count_today())
        except Exception:  # noqa: BLE001
            n = 0
        self.title.setText("快速对话" + (" · 今日白饭 ×%d" % n if n > 0 else ""))

    def show_near(self, pet_x: int, pet_y: int, pet_w: int, head_top: int) -> None:
        self._layout()
        x = pet_x + pet_w // 2 - self.width() // 2
        y = head_top - self.height() - 8
        screen = QApplication.primaryScreen().availableGeometry()
        x = max(screen.left() + 4, min(x, screen.right() - self.width() - 4))
        y = max(screen.top() + 4, y)
        self.move(x, y)
        self.show()
        try:
            self.pet._raise_stack()
        except Exception:  # noqa: BLE001
            self.raise_()
        self.input.setFocus()
        self._scroll_to_bottom()
        QTimer.singleShot(0, self._scroll_to_bottom)
        QTimer.singleShot(60, self._scroll_to_bottom)
        QTimer.singleShot(160, self._scroll_to_bottom)

    # ---------------- 说话 ----------------
    def _todo_quick_command(self, text: str) -> bool:
        """2026-12-28 她的待办：聊天里说「记个待办：…」「你的待办」「待办 #3 做完了」。
        先让网关的待办账本判断（同一条口令语音也能用）；不是待办口令就回到普通聊天。"""
        t = str(text or "").strip()
        if not t or not re.search(r"(待办|想做的事|todo)", t, re.I):
            return False
        self._add_history("user", t)
        self._render()
        def _work():
            handled = False
            try:
                body = json.dumps({"act": "chat", "text": t}, ensure_ascii=False).encode("utf-8")
                req = urllib.request.Request(GATEWAY_URL + "/todo/op", data=body,
                                             headers={"Content-Type": "application/json"})
                with urllib.request.urlopen(req, timeout=15) as r:
                    data = json.loads(r.read().decode("utf-8", "replace"))
                handled = bool(data.get("handled"))
                reply = str(data.get("result") or "")
            except Exception as exc:  # noqa: BLE001
                reply = "待办本本没翻开…%s" % str(exc)[:40]
            if handled:
                self.reply_ready.emit(reply)
            else:
                # 只是聊到“待办”两个字，别吞掉正常聊天
                self._ask(t)
        threading.Thread(target=_work, daemon=True, name="todo-quick").start()
        return True

    def _room_quick_command(self, text: str) -> bool:
        """2026-12-23 她的房间：在聊天里直接说「记到我房间：…」「去你房间看看/整理一下房间」时不用绕模型。
        返回 True=已经接住并写进聊天记录。"""
        t = str(text or "").strip()
        if not t or "房间" not in t and "小窝" not in t:
            return False
        m = re.match(r"^(?:泡泡[，, ]*)?(?:请|麻烦|帮我|给我)?(?:把|将)?(?:这个|这条|刚才(?:说)?的|下面(?:这段)?)?(?:记|写|存|放)(?:一下|下来)?(?:到|进|在)(?:(?:你|我)(?:自己)?的?)?(?:房间|小窝)(?:里|里面)?(?:去)?[\s:：,，]*(.*)$", t, re.S)
        if m:
            content = m.group(1).strip()
            self._add_history("user", t)
            self._render()
            if not content:
                self.reply_ready.emit("要记什么呀？说「记到我房间：内容」就好～")
                return True
            def _note_work():
                try:
                    body = json.dumps({"act": "room_append", "path": "随手记.md",
                                       "text": "\n\n## %s\n%s\n" % (time.strftime("%m-%d %H:%M"), content)},
                                      ensure_ascii=False).encode("utf-8")
                    req = urllib.request.Request(GATEWAY_URL + "/room/op", data=body,
                                                 headers={"Content-Type": "application/json"})
                    with urllib.request.urlopen(req, timeout=20) as r:
                        data = json.loads(r.read().decode("utf-8", "replace"))
                    reply = "记到我的《随手记.md》里啦～" if data.get("ok") else "唔，没记上…"
                except Exception as exc:  # noqa: BLE001
                    reply = "房间门没敲开…%s" % str(exc)[:40]
                self.reply_ready.emit(reply)
            threading.Thread(target=_note_work, daemon=True).start()
            return True
        # 「你房间里有什么」→ 直接报个目录，不进模型
        if len(t) <= 40 and re.search(r"(有什么|有啥|有些什么)", t) and not re.search(r"(为什么|怎么|在哪|哪去)", t):
            self._add_history("user", t)
            self._render()
            def _list_work():
                try:
                    with urllib.request.urlopen(GATEWAY_URL + "/room", timeout=10) as r:
                        data = json.loads(r.read().decode("utf-8", "replace"))
                    if data.get("ok"):
                        tree = str(data.get("tree") or "").strip() or "（空的）"
                        reply = "我房间里现在有这些：\n" + tree[:1800]
                        if len(tree) > 1800:
                            reply += "\n…还有一些，回头我自己翻。"
                    else:
                        reply = "唔，房间现在打不开…"
                except Exception as exc:  # noqa: BLE001
                    reply = "房间门没敲开…%s" % str(exc)[:40]
                self.reply_ready.emit(reply)
            threading.Thread(target=_list_work, daemon=True).start()
            return True
        # 看看/整理房间：排除问句，只接明确的动作口令
        if (len(t) <= 40 and ("房间时间到" in t or (
                re.search(r"(回|去|整理|收拾|看看|转转|待一会|待会儿|呆一会|呆会儿|打扫)", t)
                and not re.search(r"(为什么|怎么|吗[？?]?$|在哪|哪去)", t)))):
            self._add_history("user", t)
            self._render()
            def _visit_work():
                try:
                    with urllib.request.urlopen(GATEWAY_URL + "/room/visit?reason=chat", timeout=8) as r:
                        data = json.loads(r.read().decode("utf-8", "replace"))
                    reply = "好，我回自己的房间待一会儿～" if data.get("started") else "我刚还在房间里呢，等我一下～"
                except Exception as exc:  # noqa: BLE001
                    reply = "房间门没敲开…%s" % str(exc)[:40]
                self.reply_ready.emit(reply)
            threading.Thread(target=_visit_work, daemon=True).start()
            return True
        return False

    def _handover_quick_command(self, text: str) -> bool:
        """快速对话里的取货口令：帮我找一下最新的图片/视频 → 直接亮在气泡里。"""
        ok, cat = HANDOVER.parse_latest_request(text)
        if not ok:
            return False
        t = str(text or "").strip()
        self._add_history("user", t)
        self._render()
        try:
            shown = bool(self.pet._show_recent_handover(cat, cycle=False))
        except Exception as exc:  # noqa: BLE001
            print("[handover] 快速对话取物失败：%s" % exc, flush=True)
            shown = False
        if shown:
            reply = "找到啦，放在气泡里了，拿去用吧。"
        else:
            reply = "我这还没收过%s呢，先拿一份给我吧。" % (
                HANDOVER.CATEGORY_LABEL.get(cat, "") or "能拿出来的东西")
        self._add_history("assistant", reply)
        self._render()
        return True

    def send_text(self) -> None:
        if getattr(self.input, "_ime_preedit", ""):
            return
        text = self.input.text().strip()
        if not text:
            return
        self.input.clear()
        # 2026-12-13 老大定的暗号：在聊天框里输入「打开星布谷地菜单」把右上角菜单叫回来
        if "星布谷地菜单" in text:
            self._add_history("user", text)
            try:
                self.pet.show_svalbard_menu()
                self._add_history("pet", "菜单给你打开啦，在右上角。")
            except Exception as exc:  # noqa: BLE001
                self._add_history("pet", "菜单没打开：%s" % exc)
            self._render()
            return
        try:
            if self._todo_quick_command(text):
                return
        except Exception as exc:  # noqa: BLE001
            print("[todo] 快速对话待办命令失败：%s" % exc, flush=True)
        try:
            if self._room_quick_command(text):
                return
        except Exception as exc:  # noqa: BLE001
            print("[room] 快速对话房间命令失败：%s" % exc, flush=True)
        try:
            if self._handover_quick_command(text):
                return
        except Exception as exc:  # noqa: BLE001
            print("[handover] 快速对话取物命令失败：%s" % exc, flush=True)
        # 2026-12-15 晚：停在星念界面（阅收星念的「回应星念」页 / 已经点开的回应编辑页）时，
        # 说「回应这个星念 / 回这封星念 / 写个回应」→ 她读这封星念、写一句回应、填进回应框，
        # **不点寄出**（填完让老大看一眼，确认再自己按寄出）。
        try:
            if self.pet.is_mail_reply_command(text):
                self._add_history("user", text)
                self._render()
                threading.Thread(target=self.pet.start_sv_quick_reply, daemon=True).start()
                return
        except Exception:  # noqa: BLE001
            pass
        try:
            song_q = self.pet._song_parse(text)
            if song_q is not None:
                self._add_history("user", text)
                self._render()
                reply = self.pet.start_song_request(text)
                if reply:
                    self._add_history("assistant", reply)
                    self._render()
                    self.pet.say(reply, priority=1, immediate=True)
                return
        except Exception as exc:  # noqa: BLE001
            print("[sing] 快速对话唱歌失败：%s" % exc, flush=True)
        try:
            self.pet.play_from_text(text)      # 说到动作名/同义词就顺手演一段（2026-12-15）
        except Exception:  # noqa: BLE001
            pass
        self._add_history("user", text)
        self._render()
        threading.Thread(target=self._ask, args=(text,), daemon=True).start()

    def _ask(self, text: str) -> None:
        try:
            persona = _load_persona()
            msgs = []
            if persona:
                msgs.append({"role": "system", "content": persona})
            msgs.append({"role": "user", "content": text})
            body = json.dumps({
                "model": "deepseek-flash",
                "stream": False,
                "messages": msgs,
            }, ensure_ascii=False).encode("utf-8")
            req = urllib.request.Request(
                GATEWAY_URL + "/v1/chat/completions", data=body,
                headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=120) as resp:
                data = json.loads(resp.read().decode("utf-8", "replace"))
            reply = str((data.get("choices") or [{}])[0].get("message", {}).get("content", "") or "").strip()
        except Exception as exc:  # noqa: BLE001
            # 网关正好在重启时也会走到这儿：等它一下再试一次，别马上甩一句「没连上网关」
            try:
                time.sleep(1.5)
                with urllib.request.urlopen(req, timeout=120) as resp:
                    data = json.loads(resp.read().decode("utf-8", "replace"))
                reply = str((data.get("choices") or [{}])[0].get("message", {}).get("content", "") or "").strip()
            except Exception:  # noqa: BLE001
                reply = "（没连上网关：%s）" % exc
        self.reply_ready.emit(reply)

    def _on_reply(self, reply: str) -> None:
        self._add_history("assistant", reply)
        self._render()
        if reply:
            self.pet.say(reply)

    def _render(self) -> None:
        parts = []
        for role, text in self.history[-self.HIST_MAX:]:
            safe = (text.replace("&", "&amp;").replace("<", "&lt;")
                    .replace(">", "&gt;").replace("\n", "<br>"))
            if role == "user":
                parts.append(
                    '<p style="text-align:right;margin:5px 0;">'
                    '<span style="background:#dcebff;color:#20304a;padding:4px 9px;'
                    'border-radius:9px;">%s</span></p>' % safe)
            else:
                parts.append(
                    '<p style="text-align:left;margin:5px 0;">'
                    '<span style="background:#fffdf7;color:#403725;padding:4px 9px;'
                    'border-radius:9px;">%s</span></p>' % safe)
        self.view.setHtml("".join(parts) or '<p style="color:#b0a68f;">还没聊过，说点啥吧。</p>')
        # setHtml 后 document 高度要等排版才更新；只设一次 maximum 会停在旧位置（看着像“不是最新消息”）。
        self._scroll_to_bottom()
        QTimer.singleShot(0, self._scroll_to_bottom)
        QTimer.singleShot(60, self._scroll_to_bottom)

    def _scroll_to_bottom(self) -> None:
        try:
            bar = self.view.verticalScrollBar()
            bar.setValue(bar.maximum())
        except Exception:  # noqa: BLE001
            pass


class SvalbardMenu(QWidget):
    """《星布谷地》小菜单：游戏在前台时出现在屏幕右上角（2026-12-13 老大要的）。

    - 半透明小卡片：一个「娜洛聊天」开关 + 「隐藏」+ 齿轮进设置；
    - 设置里选**公开/私密房间**（公开=每轮读聊天记录分人，私密=只看画面气泡）和**轮次上限**；
    - 「隐藏」第一次先确认（提示以后在聊天框输入「打开星布谷地菜单」），确认后才消失；
    - 游戏切走/关掉自动收；关游戏时顺手停掉正在聊的会话。
    """

    W = 196
    H = 36
    W_SET = 178
    H_SET = 236
    H_CONFIRM = 150
    SHOW_CONFIRM = 3            # 连续确认拍到第几次才自动显示（1s 一拍）

    CFG_FILE = BASE_DIR / "sv_menu_settings.json"

    def __init__(self, pet):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setWindowTitle("泡泡·星布谷地菜单")
        self.setWindowOpacity(0.86)
        self.pet = pet
        self.cfg = self._load_cfg()
        self.hidden_by_user = False
        self._confirmed_once = False
        self._stopping = False
        self.page = "main"          # main / settings / confirm
        self._alive_streak = 0      # 连续几拍确认星布谷地窗口在（防单拍误报闪一秒）

        # ---- 主页（只有一行） ----
        self.grip = QLabel("⠿", self)
        self.grip.setStyleSheet("color:#b8a37a;font-size:11px;")
        self.grip.setAttribute(Qt.WA_TransparentForMouseEvents)   # 拖拽交给菜单自己
        self.grip.setCursor(Qt.SizeAllCursor)
        self.gear = QPushButton("设置", self)
        self.gear.setCursor(Qt.PointingHandCursor)
        self.gear.setToolTip("设置（公开/私密、轮次、寄念柜）")
        self.gear.setStyleSheet(
            "QPushButton{background:rgba(255,255,255,150);border:1px solid #e3c98c;"
            "border-radius:7px;color:#7a5c1e;font-size:11px;}"
            "QPushButton:hover{background:rgba(255,244,214,220);}")
        self.gear.clicked.connect(self._open_settings)
        self.mail_btn = QPushButton("寄念柜", self)
        self.mail_btn.setCursor(Qt.PointingHandCursor)
        self.mail_btn.setToolTip("寄念柜：读星念、回信，再写一封自己的")
        self.mail_btn.setStyleSheet(
            "QPushButton{background:rgba(255,255,255,150);border:1px solid #e3c98c;"
            "border-radius:7px;color:#7a5c1e;font-size:10px;}"
            "QPushButton:hover{background:rgba(255,244,214,220);}")
        self.mail_btn.clicked.connect(self._mail_clicked)
        self.toggle = QPushButton("娜洛聊天", self)
        self.toggle.setCursor(Qt.PointingHandCursor)
        self.toggle.clicked.connect(self._toggle)
        self.hide_btn = QPushButton("隐藏", self)
        self.hide_btn.setCursor(Qt.PointingHandCursor)
        self.hide_btn.setStyleSheet(
            "QPushButton{background:rgba(255,255,255,150);border:1px solid #e3c98c;"
            "border-radius:7px;color:#7a5c1e;font-size:11px;}"
            "QPushButton:hover{background:rgba(255,244,214,220);}")
        self.hide_btn.clicked.connect(self._hide_clicked)

        # ---- 设置页 ----
        self.st_title = QLabel("设置", self)
        self.st_title.setStyleSheet("color:#5a4320;font-size:12px;font-weight:700;")
        self.st_close = QPushButton("×", self)
        self.st_close.setCursor(Qt.PointingHandCursor)
        self.st_close.setStyleSheet(
            "QPushButton{background:transparent;border:none;color:#8a7550;font-size:15px;}"
            "QPushButton:hover{color:#5a4320;}")
        self.st_close.clicked.connect(self._close_settings)
        self.st_room_lbl = QLabel("房间", self)
        self.st_room_lbl.setStyleSheet("color:#6b5530;font-size:11px;")
        self.btn_public = QPushButton("公开", self)
        self.btn_private = QPushButton("私密", self)
        for b in (self.btn_public, self.btn_private):
            b.setCursor(Qt.PointingHandCursor)
        self.btn_public.clicked.connect(lambda: self._set_public(True))
        self.btn_private.clicked.connect(lambda: self._set_public(False))
        self.st_round_lbl = QLabel("轮次", self)
        self.st_round_lbl.setStyleSheet("color:#6b5530;font-size:11px;")
        self.spin = QSpinBox(self)
        self.spin.setRange(1, 80)
        self.spin.setValue(int(self.cfg["rounds"]))
        self.spin.setStyleSheet(
            "QSpinBox{background:rgba(255,255,255,170);border:1px solid #d8c7a0;"
            "border-radius:6px;color:#5a4320;font-size:11px;padding:0px 3px;}")
        self.spin.valueChanged.connect(self._set_rounds)
        self.st_hint = QLabel("公开：每轮读聊天记录分人\n私密：只看画面气泡（一对一）", self)
        self.st_hint.setWordWrap(True)
        self.st_hint.setStyleSheet("color:#9a845c;font-size:9px;")
        self.st_done = QPushButton("完成", self)
        self.st_done.setCursor(Qt.PointingHandCursor)
        self.st_done.setStyleSheet(
            "QPushButton{background:#f6e2b3;border:1px solid #e3c98c;border-radius:7px;"
            "color:#7a5c1e;font-size:11px;}"
            "QPushButton:hover{background:#f0d49a;}")
        self.st_done.clicked.connect(self._close_settings)

        # 寄念柜设置
        self.st_mail_lbl = QLabel("寄念柜", self)
        self.st_mail_lbl.setStyleSheet("color:#5a4320;font-size:11px;font-weight:600;")
        self.mail_limit_lbl = QLabel("回复上限", self)
        self.mail_limit_lbl.setStyleSheet("color:#6b5530;font-size:11px;")
        self.mail_spin = QSpinBox(self)
        self.mail_spin.setRange(1, 20)
        self.mail_spin.setValue(int(self.cfg["mail_limit"]))
        self.mail_spin.setStyleSheet(
            "QSpinBox{background:rgba(255,255,255,170);border:1px solid #d8c7a0;"
            "border-radius:6px;color:#5a4320;font-size:11px;padding:0px 3px;}")
        self.mail_spin.valueChanged.connect(self._set_mail_limit)
        self.write_lbl = QLabel("写完再寄一封", self)
        self.write_lbl.setStyleSheet("color:#6b5530;font-size:11px;")
        self.btn_write_on = QPushButton("开", self)
        self.btn_write_off = QPushButton("关", self)
        for b in (self.btn_write_on, self.btn_write_off):
            b.setCursor(Qt.PointingHandCursor)
            b.setStyleSheet(
                "QPushButton{background:rgba(255,255,255,150);border:1px solid #d8c7a0;"
                "border-radius:6px;color:#7a5c1e;font-size:11px;}")
        self.btn_write_on.clicked.connect(lambda: self._set_mail_write(True))
        self.btn_write_off.clicked.connect(lambda: self._set_mail_write(False))

        # ---- 隐藏确认页 ----
        self.tip = QLabel("隐藏后，要在泡泡的聊天框里输入「打开星布谷地菜单」才能再打开。", self)
        self.tip.setWordWrap(True)
        self.tip.setStyleSheet("color:#6b5530;font-size:10px;")
        self.ok_btn = QPushButton("确认隐藏", self)
        self.ok_btn.setCursor(Qt.PointingHandCursor)
        self.ok_btn.clicked.connect(self._confirm_hide)
        self.cancel_btn = QPushButton("取消", self)
        self.cancel_btn.setCursor(Qt.PointingHandCursor)
        self.cancel_btn.clicked.connect(self._cancel_hide)
        for b in (self.ok_btn, self.cancel_btn):
            b.setStyleSheet(
                "QPushButton{background:#f6e2b3;border:1px solid #e3c98c;border-radius:7px;"
                "color:#7a5c1e;font-size:11px;padding:2px 6px;}"
                "QPushButton:hover{background:#f0d49a;}")

        # 寄念柜确认页（不用 QMessageBox：弹窗卡过主线程）
        self.mail_tip = QLabel("要开始读/写星念了。\n请先确认游戏里已经打开寄念柜界面"
                               "（有「阅收星念」「寄写星念」那一页）。", self)
        self.mail_tip.setWordWrap(True)
        self.mail_tip.setStyleSheet("color:#6b5530;font-size:10px;")
        self.mail_ok = QPushButton("确定", self)
        self.mail_cancel = QPushButton("取消", self)
        for b in (self.mail_ok, self.mail_cancel):
            b.setCursor(Qt.PointingHandCursor)
            b.setStyleSheet(
                "QPushButton{background:#f6e2b3;border:1px solid #e3c98c;border-radius:7px;"
                "color:#7a5c1e;font-size:11px;padding:2px 6px;}"
                "QPushButton:hover{background:#f0d49a;}")
        self.mail_ok.clicked.connect(self._mail_go)
        self.mail_cancel.clicked.connect(self._mail_cancel)

        # 娜洛聊天前：问一下这场想聊什么（可留空 = 不限制）
        self.topic_tip = QLabel("这场想跟娜洛聊点什么？\n留空就不限制，让她自己看着聊。", self)
        self.topic_tip.setWordWrap(True)
        self.topic_tip.setStyleSheet("color:#6b5530;font-size:10px;")
        self.topic_edit = QLineEdit(self)
        self.topic_edit.setPlaceholderText("例如：让她请我喝一杯免费咖啡（只作参考）")
        self.topic_edit.setStyleSheet(
            "QLineEdit{background:rgba(255,255,255,180);border:1px solid #d8c7a0;"
            "border-radius:6px;color:#5a4320;font-size:10px;padding:2px 4px;}")
        self.topic_ok = QPushButton("确定", self)
        self.topic_cancel = QPushButton("取消", self)
        for b in (self.topic_ok, self.topic_cancel):
            b.setCursor(Qt.PointingHandCursor)
            b.setStyleSheet(
                "QPushButton{background:#f6e2b3;border:1px solid #e3c98c;border-radius:7px;"
                "color:#7a5c1e;font-size:11px;padding:2px 6px;}"
                "QPushButton:hover{background:#f0d49a;}")
        self.topic_ok.clicked.connect(self._topic_go)
        self.topic_cancel.clicked.connect(self._topic_cancel)

        self._apply_page()
        self._place()

        self._drag_off = None
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(1000)

    # ---------------- 设置存取 ----------------
    @classmethod
    def _load_cfg(cls) -> dict:
        try:
            d = json.loads(cls.CFG_FILE.read_text(encoding="utf-8"))
            out = {"public": bool(d.get("public", True)),
                   "rounds": max(1, min(80, int(d.get("rounds", 30)))),
                   "mail_limit": max(1, min(20, int(d.get("mail_limit", 20)))),
                   "mail_write": bool(d.get("mail_write", True))}
            for k in ("x", "y"):
                if isinstance(d.get(k), (int, float)):
                    out[k] = int(d[k])
            return out
        except Exception:  # noqa: BLE001
            return {"public": True, "rounds": 30, "mail_limit": 20, "mail_write": True}

    def _save_cfg(self) -> None:
        try:
            self.CFG_FILE.write_text(json.dumps(self.cfg, ensure_ascii=False, indent=1),
                                     encoding="utf-8")
        except Exception as exc:  # noqa: BLE001
            print("[svmenu] 设置存不下：%s" % exc, flush=True)

    # ---------------- 外观 ----------------
    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        body = QRectF(2, 2, self.width() - 4, self.height() - 4)
        path = QPainterPath()
        path.addRoundedRect(body, 11, 11)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(252, 247, 232, 226))
        p.drawPath(path)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor(228, 200, 140, 235), 1.2))
        p.drawPath(path)

    def _style_room_buttons(self) -> None:
        on = ("QPushButton{background:#bfe3b0;border:1px solid #8fbf7a;border-radius:6px;"
              "color:#2f5a22;font-size:11px;font-weight:600;}")
        off = ("QPushButton{background:rgba(255,255,255,150);border:1px solid #d8c7a0;"
               "border-radius:6px;color:#7a5c1e;font-size:11px;}")
        self.btn_public.setStyleSheet(on if self.cfg["public"] else off)
        self.btn_private.setStyleSheet(off if self.cfg["public"] else on)

    def _style_write_buttons(self) -> None:
        on = ("QPushButton{background:#bfe3b0;border:1px solid #8fbf7a;border-radius:6px;"
              "color:#2f5a22;font-size:11px;font-weight:600;}")
        off = ("QPushButton{background:rgba(255,255,255,150);border:1px solid #d8c7a0;"
               "border-radius:6px;color:#7a5c1e;font-size:11px;}")
        self.btn_write_on.setStyleSheet(on if self.cfg["mail_write"] else off)
        self.btn_write_off.setStyleSheet(off if self.cfg["mail_write"] else on)

    def _apply_page(self) -> None:
        main = self.page == "main"
        st = self.page == "settings"
        cf = self.page == "confirm"
        mc = self.page == "mail_confirm"
        tp = self.page == "chat_topic"
        if main:
            self.setFixedSize(self.W, self.H)
            self.grip.setGeometry(3, 4, 10, 28)
            self.toggle.setGeometry(14, 4, 48, 28)
            self.mail_btn.setGeometry(66, 4, 48, 28)
            self.gear.setGeometry(118, 4, 40, 28)
            self.hide_btn.setGeometry(162, 4, 30, 28)
        elif st:
            self.setFixedSize(self.W_SET, self.H_SET)
            self.st_title.setGeometry(8, 4, 100, 18)
            self.st_close.setGeometry(self.W_SET - 24, 2, 18, 18)
            self.st_room_lbl.setGeometry(8, 30, 34, 18)
            self.btn_public.setGeometry(44, 27, 56, 24)
            self.btn_private.setGeometry(103, 27, 62, 24)
            self.st_round_lbl.setGeometry(8, 62, 34, 18)
            self.spin.setGeometry(44, 59, 56, 26)
            self.st_hint.setGeometry(8, 88, self.W_SET - 16, 30)
            self.st_mail_lbl.setGeometry(8, 118, 80, 18)
            self.mail_limit_lbl.setGeometry(8, 144, 52, 18)
            self.mail_spin.setGeometry(64, 141, 46, 24)
            self.write_lbl.setGeometry(8, 172, 90, 18)
            self.btn_write_on.setGeometry(98, 169, 32, 24)
            self.btn_write_off.setGeometry(134, 169, 32, 24)
            self.st_done.setGeometry(8, self.H_SET - 30, 70, 24)
        elif mc:
            self.setFixedSize(self.W, self.H_CONFIRM)
            self.mail_tip.setGeometry(8, 6, self.W - 16, 92)
            self.mail_ok.setGeometry(8, self.H_CONFIRM - 36, 74, 26)
            self.mail_cancel.setGeometry(96, self.H_CONFIRM - 36, 74, 26)
        elif tp:
            self.setFixedSize(self.W, self.H_CONFIRM)
            self.topic_tip.setGeometry(8, 6, self.W - 16, 34)
            self.topic_edit.setGeometry(8, 44, self.W - 16, 26)
            self.topic_ok.setGeometry(8, self.H_CONFIRM - 36, 74, 26)
            self.topic_cancel.setGeometry(96, self.H_CONFIRM - 36, 74, 26)
        else:
            self.setFixedSize(self.W, self.H_CONFIRM)
            self.tip.setGeometry(8, 6, self.W - 16, 92)
            self.ok_btn.setGeometry(8, self.H_CONFIRM - 36, 74, 26)
            self.cancel_btn.setGeometry(88, self.H_CONFIRM - 36, 60, 26)

        for w in (self.grip, self.gear, self.mail_btn, self.toggle, self.hide_btn):
            w.setVisible(main)
        for w in (self.st_title, self.st_close, self.st_room_lbl, self.btn_public,
                  self.btn_private, self.st_round_lbl, self.spin, self.st_hint, self.st_done,
                  self.st_mail_lbl, self.mail_limit_lbl, self.mail_spin,
                  self.write_lbl, self.btn_write_on, self.btn_write_off):
            w.setVisible(st)
        if st:
            self._style_room_buttons()
            self._style_write_buttons()
        for w in (self.tip, self.ok_btn, self.cancel_btn):
            w.setVisible(cf)
        for w in (self.mail_tip, self.mail_ok, self.mail_cancel):
            w.setVisible(mc)
        for w in (self.topic_tip, self.topic_edit, self.topic_ok, self.topic_cancel):
            w.setVisible(tp)
        if st:
            self._style_room_buttons()
        try:
            self.pet._raise_stack()
        except Exception:  # noqa: BLE001
            pass

    def _place(self) -> None:
        """默认贴右上角；老大拖过就记住那个位置（拖出屏幕就夹回来）。"""
        screen = QApplication.primaryScreen().availableGeometry()
        w, h = self.width(), self.height()
        x = self.cfg.get("x")
        y = self.cfg.get("y")
        if x is None or y is None:
            x = screen.right() - w - 18
            y = screen.top() + 96
        x = max(screen.left(), min(int(x), screen.right() - w))
        y = max(screen.top(), min(int(y), screen.bottom() - h))
        self.move(int(x), int(y))

    # ---------------- 拖动 ----------------
    def mousePressEvent(self, e) -> None:
        if e.button() == Qt.LeftButton:
            self._drag_off = e.globalPosition().toPoint() - self.pos()
            self.setCursor(Qt.SizeAllCursor)
            e.accept()
            return
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e) -> None:
        if self._drag_off is not None and (e.buttons() & Qt.LeftButton):
            self.move(e.globalPosition().toPoint() - self._drag_off)
            e.accept()
            return
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e) -> None:
        if self._drag_off is not None:
            self._drag_off = None
            self.unsetCursor()
            self.cfg["x"], self.cfg["y"] = int(self.x()), int(self.y())
            self._save_cfg()
            e.accept()
            return
        super().mouseReleaseEvent(e)

    # ---------------- 状态 ----------------
    def _running(self) -> bool:
        n = getattr(self.pet, "naluo", None)
        return bool(n is not None and n.running())

    def _sync_state(self) -> None:
        if self._stopping:
            return                     # 正在退出：别把按钮改回「开」，免得又点成开始
        on = self._running()
        green = ("QPushButton{background:#bfe3b0;border:1px solid #8fbf7a;border-radius:7px;"
                 "color:#2f5a22;font-size:10px;font-weight:600;}"
                 "QPushButton:hover{background:#aad79a;}")
        normal = ("QPushButton{background:rgba(255,255,255,150);border:1px solid #d8c7a0;"
                  "border-radius:7px;color:#7a5c1e;font-size:10px;}"
                  "QPushButton:hover{background:rgba(255,244,214,220);}")
        self.toggle.setText("娜洛聊天")     # 不带「：关」
        self.toggle.setStyleSheet(green if on else normal)
        busy = bool(getattr(self.pet, "_mail_busy", False))
        self.mail_btn.setText("寄念柜")
        self.mail_btn.setStyleSheet(green if busy else normal)

    def _game_alive(self) -> bool:
        """星布谷地还开着吗（最小化也算开着；只认星布谷地，别的游戏/自己的菜单不算）。"""
        try:
            import screen_clicker as _sc
            return bool(_sc.find_sv_game_window())
        except Exception:  # noqa: BLE001
            # 2027-01-01：以前异常时返回 True（当作开着），检测一抖菜单就闪出来。
            # 没开/看不准的时候宁可不显示，只有确认游戏窗口在才显示。
            return False

    def refresh(self) -> None:
        """一秒一次：只要**星布谷地还开着**菜单就一直在（切到别的窗口也不收，
        点了菜单/它自己变成前台也不会消失）；只有游戏整个关掉才收并停掉聊天。
        """
        if self.hidden_by_user:
            self._alive_streak = 0
            if self.isVisible():
                self.hide()
            return
        if not self._game_alive():
            self._alive_streak = 0
            if self._running():
                print("[svmenu] 游戏关了，顺手停掉娜洛聊天", flush=True)
                try:
                    self.pet._sv_chat_cmd({"sv_chat": "stop"})
                except Exception:  # noqa: BLE001
                    pass
            if self.isVisible():
                self.hide()
                print("[svmenu] 隐藏（没有星布谷地窗口）", flush=True)
            return
        self._alive_streak = int(getattr(self, "_alive_streak", 0) or 0) + 1
        self._sync_state()
        # 2027-01-01 老大：星布谷地没开时菜单经常闪出来一秒又消失。
        # 连续 3 拍（约 3 秒）都检测到游戏窗口才自动显示；单拍/短暂误报不显示。
        if not self.isVisible() and self._alive_streak >= getattr(self, "SHOW_CONFIRM", 3):
            self._place()
            self.show()
            print("[svmenu] 显示（星布谷地窗口连续确认 %d 拍）" % self._alive_streak,
                  flush=True)

    def reveal(self) -> bool:
        self.hidden_by_user = False
        self.page = "main"
        self._apply_page()
        self._sync_state()
        if not self._game_alive():
            # 2027-01-01：以前 reveal 不管游戏开没开都会 show() 一下，下一拍刷新
            # 才 hide → 老大看到的「显示一秒消失」。没开星布谷地就直接不显示。
            self._alive_streak = 0
            if self.isVisible():
                self.hide()
            print("[svmenu] 不显示（星布谷地没开着）", flush=True)
            return False
        self._alive_streak = max(int(getattr(self, "_alive_streak", 0) or 0),
                                 int(getattr(self, "SHOW_CONFIRM", 3)))
        if not self.isVisible():
            self._place()
            self.show()
        try:
            self.pet._raise_stack()
        except Exception:  # noqa: BLE001
            self.raise_()
        return True

    def showEvent(self, e) -> None:  # noqa: N802
        super().showEvent(e)
        # 兜底：任何别处直接 show() 的路径（排障/旧代码）在游戏没开时也立刻收掉。
        try:
            if not self._game_alive():
                QTimer.singleShot(0, self._hide_if_no_game)
        except Exception:  # noqa: BLE001
            pass

    def _hide_if_no_game(self) -> None:
        try:
            if not self._game_alive() and self.isVisible():
                self._alive_streak = 0
                self.hide()
                print("[svmenu] 隐藏（显示时确认没有星布谷地窗口）", flush=True)
        except Exception:  # noqa: BLE001
            pass

    # ---------------- 交互 ----------------
    def _mail_clicked(self) -> None:
        # 正在跑：再点一下 = 取消（老大 2026-12-13）
        if getattr(self.pet, "_mail_busy", False):
            self.pet.cancel_sv_mailbox()
            return
        # 先确认已经进了寄念柜界面（老大 2026-12-13 要的）——用菜单自己的确认页，不弹框
        self.page = "mail_confirm"
        self._apply_page()
        self._place()

    def _mail_go(self) -> None:
        self.page = "main"
        self._apply_page()
        self._place()
        try:
            self.pet.start_sv_mailbox()
        except Exception as exc:  # noqa: BLE001
            print("[svmenu] 寄念柜失败：%s" % exc, flush=True)

    def _mail_cancel(self) -> None:
        self.page = "main"
        self._apply_page()
        self._place()

    def _open_settings(self) -> None:
        self.page = "settings"
        self.spin.setValue(int(self.cfg["rounds"]))
        self.mail_spin.setValue(int(self.cfg["mail_limit"]))
        self._apply_page()
        self._place()

    def _close_settings(self) -> None:
        self.page = "main"
        self._apply_page()
        self._place()

    def _set_public(self, val: bool) -> None:
        self.cfg["public"] = bool(val)
        self._save_cfg()
        self._style_room_buttons()
        print("[svmenu] 房间设为：%s" % ("公开" if val else "私密"), flush=True)

    def _set_rounds(self, val) -> None:
        self.cfg["rounds"] = max(1, min(80, int(val)))
        self._save_cfg()

    def _set_mail_limit(self, val) -> None:
        self.cfg["mail_limit"] = max(1, min(20, int(val)))
        self._save_cfg()

    def _set_mail_write(self, val: bool) -> None:
        self.cfg["mail_write"] = bool(val)
        self._save_cfg()
        self._style_write_buttons()

    def _toggle(self) -> None:
        if self._stopping:
            return                     # 正在退出，别理第二次点击
        running = self._running()
        if running:
            # 关：只试一次——立刻锁住按钮，等它真的停下来再恢复；失败也不重试
            self._stopping = True
            self.toggle.setEnabled(False)
            self.toggle.setText("正在退出…")
            try:
                self.pet._sv_chat_cmd({"sv_chat": "stop"})
            except Exception as exc:  # noqa: BLE001
                print("[svmenu] 停止失败：%s" % exc, flush=True)
            self._poll_stopped()
        else:
            # 先问一句这场想聊什么（留空 = 不限制）
            self.topic_edit.clear()
            self.page = "chat_topic"
            self._apply_page()
            self._place()

    def _topic_go(self) -> None:
        topic = self.topic_edit.text().strip()
        self.page = "main"
        self._apply_page()
        self._place()
        try:
            self.pet.start_sv_chat(topic)
        except Exception as exc:  # noqa: BLE001
            print("[svmenu] 开始失败：%s" % exc, flush=True)
        QTimer.singleShot(1200, self._sync_state)

    def _topic_cancel(self) -> None:
        self.page = "main"
        self._apply_page()
        self._place()

    def _poll_stopped(self, ticks: int = 0) -> None:
        """等「关」真的完成：会话线程停了（或者超过 15 秒）就解锁按钮。"""
        if not self._stopping:
            return
        if not self._running() or ticks > 30:
            self._stopping = False
            self.toggle.setEnabled(True)
            self._sync_state()
            return
        QTimer.singleShot(500, lambda: self._poll_stopped(ticks + 1))

    def _hide_clicked(self) -> None:
        if self._confirmed_once:
            self.hidden_by_user = True
            self.hide()
            return
        self.page = "confirm"
        self._apply_page()
        self._place()

    def _confirm_hide(self) -> None:
        self._confirmed_once = True
        self.hidden_by_user = True
        self.page = "main"
        self._apply_page()
        self.hide()
        print("[svmenu] 已隐藏（聊天框输入「打开星布谷地菜单」可再打开）", flush=True)

    def _cancel_hide(self) -> None:
        self.page = "main"
        self._apply_page()
        self._place()


class StreamStage(QWidget):
    """直播采集层：一整块全屏透明画布，按桌面真实坐标把她和气泡重画一遍。

    为什么要它：OBS / 直播姬的「窗口采集」一次只抓一个窗口，而她是 460×259 的小窗、
    气泡是另一个窗口，抓哪个都只有一半；她一走动窗口就在动，采集源也跟着跳。
    这里给一块**固定满屏、不跟着任何窗口移动**的画布，里面按桌面坐标把她 + 气泡画进去：
    采集这个窗口 = 桌面上看到的那一层，位置和桌面**逐像素一样**，气泡也在同一个窗口里。

    画布本身对鼠标完全透明（WS_EX_TRANSPARENT + WA_TransparentForMouseEvents），
    不挡拖她、不挡点气泡、不挡下面任何操作；也不进任务栏（WindowDoesNotAcceptFocus）。

    注意：她本人还在原来那个小窗里跑（所有拖拽/贴边逻辑一个像素都没改），
    这块画布只是「同内容的第二份」——所见即所得，OBS 抓的就是桌面上这一层。
    """

    TITLE = "泡泡桌宠（全屏采集）"

    def __init__(self, pet):
        # 2026-12-27：以前用 Qt.Tool，Windows 会给窗口 WS_EX_TOOLWINDOW；
        # OBS 的窗口采集（check_window_valid）会直接跳过工具窗口，选它也只是 0x0/全透明。
        # 改成普通顶层窗口，再用 Win32 把 owner 设成桌宠主窗（不进任务栏/Alt-Tab），
        # 并清掉可能的 WS_EX_APPWINDOW。鼠标穿透、置顶、不抢焦点都不变。
        super().__init__(None, Qt.Window | Qt.FramelessWindowHint |
                         Qt.WindowStaysOnTopHint | Qt.WindowTransparentForInput |
                         Qt.WindowDoesNotAcceptFocus)
        self.pet = pet
        self.setWindowTitle(self.TITLE)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_NoSystemBackground)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self._geo = QRect()
        self._pet_pix = QPixmap()
        self._pet_key = 0
        self._pet_rect = QRect()
        self._pet_src = QRect()
        self._b_pix = QPixmap()
        self._b_key = 0
        self._b_rect = QRect()
        self._b_grab_key = None
        # 和气泡小工那套一样：别的窗口一抢前景就把画布拎回最上层
        self.top_timer = QTimer(self)
        self.top_timer.timeout.connect(self._keep_top)
        self.top_timer.start(800)
        self._make_capture_friendly()

    def showEvent(self, e) -> None:
        super().showEvent(e)
        # show 时 Qt 可能重刷一次原生样式；显示后再确认/修正一遍。
        QTimer.singleShot(0, self._make_capture_friendly)

    def _make_capture_friendly(self) -> None:
        """让 OBS 能枚举到这块透明画布，同时保持“不在任务栏/Alt-Tab、不抢焦点”。

        OBS 的窗口采集不认 WS_EX_TOOLWINDOW。Qt.Tool 正好会带这个样式，所以这里用
        普通顶层窗 + owner=桌宠主窗来隐藏任务栏按钮；保留 WS_EX_LAYERED 供 WGC 抓透明通道。
        """
        try:
            u = _ctypes.windll.user32
            get_long = getattr(u, "GetWindowLongPtrW", u.GetWindowLongW)
            set_long = getattr(u, "SetWindowLongPtrW", u.SetWindowLongW)
            get_long.argtypes = [_ctypes.c_void_p, _ctypes.c_int]
            get_long.restype = _ctypes.c_ssize_t
            set_long.argtypes = [_ctypes.c_void_p, _ctypes.c_int, _ctypes.c_ssize_t]
            set_long.restype = _ctypes.c_ssize_t
            u.SetWindowPos.argtypes = [_ctypes.c_void_p, _ctypes.c_void_p,
                                       _ctypes.c_int, _ctypes.c_int, _ctypes.c_int, _ctypes.c_int,
                                       _ctypes.c_uint]
            u.SetWindowPos.restype = _ctypes.c_bool
            hwnd = _ctypes.c_void_p(int(self.winId()))
            GWL_EXSTYLE, GWLP_HWNDPARENT = -20, -8
            WS_EX_TOOLWINDOW, WS_EX_APPWINDOW = 0x00000080, 0x00040000
            ex = int(get_long(hwnd, GWL_EXSTYLE))
            fixed = ex & ~WS_EX_TOOLWINDOW & ~WS_EX_APPWINDOW
            if fixed != ex:
                set_long(hwnd, GWL_EXSTYLE, fixed)
            owner = int(self.pet.winId()) if self.pet is not None else 0
            if owner and int(get_long(hwnd, GWLP_HWNDPARENT) or 0) != owner:
                set_long(hwnd, GWLP_HWNDPARENT, owner)
            # 不挪、不改大小、不改层级、不抢焦点；只让样式变更即时生效。
            u.SetWindowPos(hwnd, None, 0, 0, 0, 0,
                           0x0001 | 0x0002 | 0x0004 | 0x0010 | 0x0020)
        except Exception as exc:  # noqa: BLE001
            print("[capture] 采集窗样式调整失败：%s" % exc, flush=True)

    # ---------------- 位置/内容同步 ----------------
    def _screen_rect(self) -> QRect:
        scr = QApplication.primaryScreen()
        return scr.geometry() if scr is not None else QRect(0, 0, 1920, 1080)

    def sync(self) -> None:
        """跟她、跟气泡对齐：有变化才重画变化的那块，不是每帧刷整屏。"""
        geo = self._screen_rect()
        if geo != self._geo:
            self._geo = QRect(geo)
            self.setGeometry(geo)
            print("[capture] 采集画布 %dx%d @ (%d,%d)（逻辑像素）"
                  % (geo.width(), geo.height(), geo.x(), geo.y()), flush=True)
        pet = self.pet
        # ---- 她：直接拿 QLabel 里那张 pixmap，按 QLabel 居中规则换成全局坐标；
        #      再按她窗口的边界裁一刀——她窗口比 pixmap 小的那一两拍（旋转/缩放瞬间），
        #      画布上也不能多露出去一块，否则桌面上会看见「两个她」。
        pix = QPixmap()
        rect = QRect()
        src = QRect()
        if pet.isVisible():
            label = pet.label
            p = label.pixmap()
            if p is not None and not p.isNull():
                pix = p
                # pixmap 是物理像素（1.25 倍），画布坐标是逻辑的：尺寸按 deviceIndependent
                size = pix.deviceIndependentSize()
                iw, ih = int(round(size.width())), int(round(size.height()))
                lw, lh = label.width(), label.height()
                ox = label.x() + (lw - iw) // 2
                oy = label.y() + (lh - ih) // 2
                dst = QRect(pet.x() + ox - self.x(), pet.y() + oy - self.y(), iw, ih)
                win = QRect(pet.x() - self.x(), pet.y() - self.y(),
                            max(1, pet.width()), max(1, pet.height()))
                clip = dst.intersected(win)
                if not clip.isNull():
                    dpr = float(pix.devicePixelRatio() or 1.0)
                    rect = clip
                    # 源矩形是 pixmap 自己的像素空间，要乘回 dpr
                    src = QRect(int(round((clip.x() - dst.x()) * dpr)),
                                int(round((clip.y() - dst.y()) * dpr)),
                                int(round(clip.width() * dpr)),
                                int(round(clip.height() * dpr)))
        # ---- 气泡：整窗抓一张（含阴影/圆角/尖角），位置同样按桌面坐标
        bpix = QPixmap()
        brect = QRect()
        b = pet.bubble
        if b.isVisible() and b.width() > 4 and b.height() > 4:
            bkey = (b.x(), b.y(), b.width(), b.height(), b.label.text(),
                    getattr(b, "_tail_dir", ""), getattr(b, "_tail_pos", -1),
                    b.label.styleSheet(), getattr(b, "_img_key", ""))
            if bkey != self._b_grab_key:
                grabbed = b.grab()
                if not grabbed.isNull():
                    self._b_pix = grabbed
                    self._b_grab_key = bkey
            if not self._b_pix.isNull():
                bpix = self._b_pix
                bsize = bpix.deviceIndependentSize()
                brect = QRect(b.x() - self.x(), b.y() - self.y(),
                              int(round(bsize.width())), int(round(bsize.height())))
        # ---- 只刷「旧位置 ∪ 新位置」
        dirty = QRect()
        key = pix.cacheKey() if not pix.isNull() else 0
        if key != self._pet_key or rect != self._pet_rect or src != self._pet_src:
            dirty = dirty.united(self._pet_rect).united(rect)
        bkey2 = bpix.cacheKey() if not bpix.isNull() else 0
        if bkey2 != self._b_key or brect != self._b_rect:
            dirty = dirty.united(self._b_rect).united(brect)
        self._pet_pix, self._pet_key, self._pet_rect, self._pet_src = pix, key, rect, src
        self._b_pix, self._b_key, self._b_rect = bpix, bkey2, brect
        if dirty.isNull():
            return
        dirty = dirty.adjusted(-4, -4, 4, 4).intersected(self.rect())
        if not dirty.isNull():
            self.update(dirty)

    # ---------------- 画 ----------------
    def paintEvent(self, e) -> None:
        p = QPainter(self)
        # 透明画布：先把这次要重画的区域擦成全透明，不然旧像素会留成一圈影子
        p.setCompositionMode(QPainter.CompositionMode_Source)
        # PySide6 的 QRegion 没绑 rects()：直接擦这一拍的包围盒，
        # 反正两块内容都会按当前状态重画一遍，多擦一点不会错。
        p.fillRect(e.rect(), QColor(0, 0, 0, 0))
        p.setCompositionMode(QPainter.CompositionMode_SourceOver)
        if not self._pet_pix.isNull() and not self._pet_rect.isNull():
            if self._pet_src.isNull():
                p.drawPixmap(self._pet_rect.topLeft(), self._pet_pix)
            else:
                p.drawPixmap(self._pet_rect, self._pet_pix, self._pet_src)
        if not self._b_pix.isNull() and not self._b_rect.isNull():
            p.drawPixmap(self._b_rect.topLeft(), self._b_pix)
        p.end()

    def _keep_top(self) -> None:
        """采集画布每 0.8 秒的置顶：走桌宠的统一层级栈。

        2027-01-01 老大报菜单/气泡/快速对话反复抢置顶。这个全屏采集窗是桌宠的
        owned 窗口，以前它自己 SetWindowPos(HWND_TOPMOST) 会连同 owner 这一组
        顶到右键菜单上面，把菜单压下去。现在它只请求桌宠按统一顺序重摆，
        画布、桌宠、气泡、快速对话、菜单不会再互相抢。
        """
        if not self.isVisible():
            return
        try:
            pet = getattr(self, "pet", None)
            if pet is not None and hasattr(pet, "_keep_on_top"):
                pet._keep_on_top()
                return
            _ctypes.windll.user32.SetWindowPos(
                _ctypes.c_void_p(int(self.winId())), _ctypes.c_void_p(-1),
                0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)
        except Exception:  # noqa: BLE001
            self.raise_()


class HoverBar(QWidget):
    """鼠标停在她身上时浮出的小快捷条：聊天/喂饭/摸摸/取物/静音。

    独立顶层小窗（不抢焦点、不激活），只在鼠标停在她身上约 0.4 秒后显示，
    鼠标离开她或快捷条 0.3 秒后收起。全部自绘，不用子按钮，点击不会把焦点
    从老大的游戏/编辑器里抢走；z-order 走桌宠统一层级栈（在桌宠之上、气泡之下）。
    """

    sig_action = Signal(str)
    BUTTONS = (
        ("chat", "聊天"),
        ("feed", "喂饭"),
        ("pat", "摸摸"),
        ("handover", "取物"),
        ("mute", "静音"),
    )
    PAD = 6
    BTN_W = 58
    BTN_GAP = 4
    HEIGHT = 40

    def __init__(self):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
                         | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setWindowTitle("泡泡快捷条")
        self.setMouseTracking(True)
        self._hover = -1
        self._pressed = -1
        self._muted = False
        self.font = QFont("Microsoft YaHei UI", 9)
        self.setFixedSize(2 * self.PAD + len(self.BUTTONS) * self.BTN_W
                          + (len(self.BUTTONS) - 1) * self.BTN_GAP, self.HEIGHT)

    def set_muted(self, muted: bool) -> None:
        self._muted = bool(muted)
        self.update()

    def button_label(self, idx: int) -> str:
        key, label = self.BUTTONS[idx]
        if key == "mute" and self._muted:
            return "恢复声音"
        return label

    def _button_rect(self, idx: int) -> QRect:
        return QRect(self.PAD + idx * (self.BTN_W + self.BTN_GAP), 5,
                     self.BTN_W, self.HEIGHT - 10)

    def _index_at(self, pos: QPoint) -> int:
        for idx in range(len(self.BUTTONS)):
            if self._button_rect(idx).contains(pos):
                return idx
        return -1

    def enterEvent(self, e) -> None:  # noqa: N802
        self.update()
        super().enterEvent(e)

    def leaveEvent(self, e) -> None:  # noqa: N802
        self._hover = -1
        self.update()
        super().leaveEvent(e)

    def mouseMoveEvent(self, e) -> None:  # noqa: N802
        idx = self._index_at(e.position().toPoint())
        if idx != self._hover:
            self._hover = idx
            self.update()
        super().mouseMoveEvent(e)

    def mousePressEvent(self, e) -> None:  # noqa: N802
        if e.button() == Qt.LeftButton:
            self._pressed = self._index_at(e.position().toPoint())
            self.update()
            e.accept()
            return
        super().mousePressEvent(e)

    def mouseReleaseEvent(self, e) -> None:  # noqa: N802
        if e.button() == Qt.LeftButton:
            idx = self._index_at(e.position().toPoint())
            pressed, self._pressed = self._pressed, -1
            self.update()
            if idx >= 0 and idx == pressed:
                self.sig_action.emit(self.BUTTONS[idx][0])
            e.accept()
            return
        super().mouseReleaseEvent(e)

    def paintEvent(self, e) -> None:  # noqa: N802
        try:
            p = QPainter(self)
            p.setRenderHint(QPainter.Antialiasing)
            p.setPen(QPen(QColor(130, 165, 255, 190), 1.2))
            p.setBrush(QColor(20, 24, 44, 224))
            p.drawRoundedRect(QRectF(0.7, 0.7, self.width() - 1.4,
                                     self.height() - 1.4), 14, 14)
            p.setFont(self.font)
            for idx in range(len(self.BUTTONS)):
                r = self._button_rect(idx)
                if idx == self._hover or idx == self._pressed:
                    p.setPen(Qt.NoPen)
                    p.setBrush(QColor(96, 136, 246, 150 if idx == self._pressed else 105))
                    p.drawRoundedRect(QRectF(r), 9, 9)
                p.setPen(QColor(255, 255, 255))
                p.drawText(r, Qt.AlignCenter, self.button_label(idx))
            p.end()
        except Exception:  # noqa: BLE001
            pass


class ExerciseHudClose(QWidget):
    """锻炼提示右上角的「×」隐藏键：单独一块 24×24 可点的小窗。

    2027-01-01 老大：锻炼右上角提示加个隐藏键，点了提示就不显示。
    提示条本体 ExerciseHUD 整块保持点击穿透（不挡游戏），只有这个小按钮收鼠标；
    只在本次锻炼里收起，下次再开锻炼会重新显示。
    """

    def __init__(self, on_close):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
                         | Qt.WindowDoesNotAcceptFocus)
        self._on_close = on_close
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setFixedSize(24, 24)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("隐藏锻炼提示")

    def mouseReleaseEvent(self, e) -> None:  # noqa: N802
        if e.button() == Qt.LeftButton and self.rect().contains(e.position().toPoint()):
            try:
                self._on_close()
            except Exception:  # noqa: BLE001
                pass
            e.accept()
            return
        super().mouseReleaseEvent(e)

    def paintEvent(self, e) -> None:  # noqa: N802
        try:
            p = QPainter(self)
            p.setRenderHint(QPainter.Antialiasing)
            p.setPen(QPen(QColor(150, 180, 255, 190), 1.2))
            p.setBrush(QColor(36, 42, 74, 235))
            p.drawEllipse(QRectF(1.0, 1.0, self.width() - 2.0, self.height() - 2.0))
            p.setPen(QColor(255, 255, 255))
            f = QFont("Microsoft YaHei UI", 10, QFont.Bold)
            p.setFont(f)
            p.drawText(self.rect(), Qt.AlignCenter, "×")
            p.end()
        except Exception:  # noqa: BLE001
            pass


class ExerciseHUD(QWidget):
    """锻炼时右上角的小提示条：已跑多少米 + 右键双击退出。

    点击穿透、不抢焦点；只在锻炼模式显示，退出就 hide（2026-12-16 老大要的）。
    2027-01-01：右上角的「×」隐藏键是独立的 ExerciseHudClose（只有它收鼠标），
    本提示条仍然整块穿透，不挡游戏操作。
    """

    def __init__(self):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
                         | Qt.WindowTransparentForInput | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setFixedSize(238, 64)
        self._meters = 0.0
        self._shown = ""
        self.font_main = QFont("Microsoft YaHei UI", 13, QFont.Bold)
        self.font_sub = QFont("Microsoft YaHei UI", 9)

    def set_distance(self, meters: float) -> None:
        self._meters = float(meters or 0.0)
        s = "%.1f" % self._meters
        if s != self._shown:
            self._shown = s
            self.update()

    def show_at_top_right(self, cursor_pos=None) -> None:
        try:
            scr = None
            if cursor_pos is not None:
                scr = QApplication.screenAt(cursor_pos)
            if scr is None:
                scr = QApplication.primaryScreen()
            g = scr.availableGeometry() if scr is not None else QRect(0, 0, 1920, 1080)
            self.move(g.right() - self.width() - 18, g.top() + 18)
        except Exception:  # noqa: BLE001
            pass
        self.show()
        self.raise_()

    def paintEvent(self, e) -> None:  # noqa: N802
        try:
            p = QPainter(self)
            p.setRenderHint(QPainter.Antialiasing)
            p.setPen(QPen(QColor(130, 165, 255, 175), 1.4))
            p.setBrush(QColor(22, 26, 46, 208))
            p.drawRoundedRect(QRectF(0.7, 0.7, self.width() - 1.4, self.height() - 1.4), 16, 16)
            p.setPen(QColor(255, 255, 255))
            p.setFont(self.font_main)
            p.drawText(QRect(0, 7, self.width(), 30), Qt.AlignCenter,
                       "锻炼中 · 已跑 %.1f 米" % self._meters)
            p.setPen(QColor(190, 205, 255))
            p.setFont(self.font_sub)
            p.drawText(QRect(0, 36, self.width(), 22), Qt.AlignCenter,
                       "WASD/方向键走 · 右键双击退出")
            p.end()
        except Exception:  # noqa: BLE001
            pass


class Pet(QWidget):
    sig_open_done = Signal(str, bool)   # 开程序的结果回主线程
    sig_click_text = Signal(str, object, object)   # 按文字找按钮（后台线程 -> 主线程）
    # 2026-11-25 04:0x：场景卡的结果在**后台线程**里拿到，不能直接动界面（Qt 会卡死），
    # 用信号丢回主线程再说气泡、再念
    sig_say_result = Signal(str)
    sig_chat_text = Signal(str)
    sig_feed_done = Signal(list)   # 投喂归档完（后台线程 -> 主线程）
    sig_desk_info = Signal(dict)   # 桌面新文件分析完（后台线程 -> 主线程，2026-11-29）
    # 2026-12-13：和娜洛聊天（后台线程 -> 主线程）：走开 / 冒一句状态
    sig_sv_walk = Signal(str)
    sig_sv_status = Signal(str)
    sig_sv_anim = Signal(str, str)   # 后台线程让桌宠播一个动作（2026-12-15：寄念柜/娜洛聊天联动）
    sig_click_line = Signal(str)     # 点她时模型现编的那句（后台线程 → 主线程冒泡/出声）

    def __init__(self):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_NoSystemBackground)
        self.setWindowTitle("泡泡桌宠")

        self.actions = discover_actions()
        if not self.actions:
            raise SystemExit("没找到素材：%s" % (char_dir() / "anim"))
        self._aboutme_names = _load_aboutme_names()
        global MOVE_STRIDES
        MOVE_STRIDES = load_move_strides()

        first = self.actions["idle"][0] if "idle" in self.actions else next(iter(self.actions.values()))[0]
        probe = QPixmap(str(first[1][0]))
        self.src_w, self.src_h = probe.width(), probe.height()
        # 素材是 640x360，但她只占中间那一块（左右各有三分之一是透明）。
        # 拖拽/贴边都得按「可见轮廓」算，不然窗口贴边了人还离屏幕老远。
        self._bbox_ratio = (0.0, 0.0, 1.0, 1.0)
        self._compute_bbox(first[1][0])
        self.scale = DEFAULT_SCALE
        self.label = QLabel(self)
        self.label.setAlignment(Qt.AlignCenter)

        self.bubble = Bubble()
        self.bubble.pet = self
        self.bubble.chat_cb = self.open_chat
        # 直播采集层（全屏透明画布）：开了 OBS/直播姬用「窗口采集」抓它，她 + 气泡一次全出
        self.capture_on = False
        self.stage = None
        self._say_queue: list[tuple[str, int]] = []
        self._say_lock = threading.Lock()
        self._current_priority = -1
        self._live_bubble = False   # 现在显示的是不是直播大气泡（念完要收）
        self._last_sig = None
        self._last_vision_at = 0.0
        self._vision_busy = False
        self.vision_paused = False
        self.frames: list[Path] = []
        self.frame_idx = 0
        self._clip_start = 0
        self._clip_end = 0
        self._clip_loop = True
        self._talk_active = False
        # 2026-11-25 18:xx：帧缓存。以前 _tick 每帧都 Image.open + LANCZOS（24fps 下
        # 每秒几十毫秒白烧在硬盘解码上，打游戏时更明显）。按「文件+尺寸」缓存缩好的
        # QPixmap，播放同一个动作时直接取；动作/尺寸变了太多就整块清掉。
        self._pix_cache: dict = {}
        self.current = ""
        self.return_to_idle = False
        self.edge_angle = 0.0
        self.edge_side = 0
        self.edge_mode = "off"      # off / entering / peeking / straightening / straightened / returning
        self.edge_exposure = 1.0
        self._edge_anim = None      # {t0,dur,a0,a1,e0,e1}
        self._edge_vis0 = None      # 进探头前的「可见框」（窗口坐标），投影用
        self._edge_center = None    # 她的可见中心（屏幕坐标），转的时候别上下窜
        self._edge_restore_x = None  # 进探头前的窗口位置（存档用，别把探头位存进去）
        self._edge_restore_y = None
        self._edge_idle_until = 0.0
        # 拖拽贴边停留计时（只有拖拽才用；走路/命令到边仍按旧逻辑直接探头）
        self._edge_dwell_side = 0
        self._edge_dwell_started = 0.0
        self._press_was_probe = False
        self._drag_from = None
        self._press_global = None
        self._trail: list[tuple[float, QPoint]] = []
        self._fling = None

        self._load_state()
        self._apply_scale()

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(int(1000 / FPS))

        self.cmd_timer = QTimer(self)
        self.cmd_timer.timeout.connect(self._poll_cmd)
        # 2026-11-24 老大说「说完到开始跑有点慢」：轮询从 500ms 缩到 200ms。
        # 一次轮询就是一个 exists() + 偶尔一次 rename，开销可以忽略；
        # 换来的是「指令一到就动」，而不是最多干等半秒。
        self.cmd_timer.start(200)

        self.fling_timer = QTimer(self)
        self.fling_timer.timeout.connect(self._fling_step)

        self.agent_timer = QTimer(self)
        self.agent_timer.timeout.connect(self._poll_agents)
        self.agent_timer.start(1000)
        self._agent_files: dict[str, int] = {}

        # 2026-11-24 22:5x：网关挂了以后**没人把它拉回来**，老大就吃到「没连上网关」。
        # 这里每 8 秒看一眼，端口不通就重新拉一只（桌宠是宿主，本来就该管这事）。
        self._gw_down_since = 0.0
        self._gw_last_spawn_at = 0.0
        self.gw_timer = QTimer(self)
        self.gw_timer.timeout.connect(self._watch_gateway)
        self.gw_timer.start(8000)

        self.play("idle")
        if ICON_FILE.is_file():
            self.setWindowIcon(QIcon(str(ICON_FILE)))
        # 场景卡（打一把 / 抽十连…）：多步操作，点按钮时她一定跑过去
        from game_tasks import TaskRunner
        self.tasks = TaskRunner(self)
        self._click_cb = None
        self.sig_open_done.connect(self._on_open_done)
        self.sig_say_result.connect(self._on_say_result)
        self.sig_chat_text.connect(self._on_chat_text)
        self.sig_click_text.connect(self._on_click_text)
        self.sig_sv_walk.connect(self._goto)
        self.sig_sv_status.connect(self._on_sv_status)
        self.sig_sv_anim.connect(self._on_sv_anim)
        self.sig_click_line.connect(self._on_click_line)
        self.naluo = None          # 和娜洛聊天的会话（第一次用时建）
        self.sparxie = None        # 和《列车贪吃派对》火花聊天的会话（第一次用时建）
        # 星布谷地右上角小菜单（前台是游戏才出现；聊天框可叫回来）
        self.svmenu = SvalbardMenu(self)
        # 2027-01-01：鼠标悬停快捷条（聊天/喂饭/摸摸/取物/静音）与静音状态
        self.hoverbar = None
        self._hover_enabled = True       # 右键菜单「悬停快捷条」开关，state.json 持久化
        self._voice_muted = False
        self._hover_since = 0.0
        self._hover_hide_since = 0.0
        self._hover_suppress_until = 0.0
        self._build_tray()
        self._rice_refresh_ui()

        # 新素材包里 random 有 89 段，闲着的时候自己抽一段演
        self.random_timer = QTimer(self)
        self.random_timer.timeout.connect(self._maybe_random)
        # 2026-11-28：任务占用令牌（①②③④ 的地基）
        self._occ: dict[str, tuple[float, str]] = {}
        self._occ_lock = threading.Lock()
        self.sig_feed_done.connect(self._on_feed_done)
        self.sig_desk_info.connect(self._on_desk_info)
        # 投喂：把文件拖到她身上（Qt 的 OLE + shell 的 WM_DROPFILES 双保险）
        self.setAcceptDrops(True)
        self._drop_filter = _ShellDropFilter(self)
        try:
            QApplication.instance().installNativeEventFilter(self._drop_filter)
        except Exception:  # noqa: BLE001
            self._drop_filter = None
        # 桌面变化：每 2 秒看一眼（只看目录条目，不读内容、不截图）
        # 2026-11-29 晚：判据从「文件修改时间在 4 分钟内」改成「**路径集合**变了」——
        # 老大把一个 10 月的老文件**拖**到桌面（移动会保留修改时间），按时间判永远看不见。
        self._desk_seen = self._desk_load_seen()     # None = 头一回，先记快照不吭声
        self._desk_pending: list[str] = []
        self._desk_cur = None       # 正在「跑过去看」的那个桌面新东西（2026-12-15 晚）
        self._desk_timer = QTimer(self)
        self._desk_timer.timeout.connect(self._desk_scan)
        self._desk_timer.start(2000)
        # 剪贴板观察（默认开，菜单里能关）+ 提醒
        self._clip_watch = True       # 菜单里能关；_load_state() 会按 state.json 覆盖
        self._clip_self_pasting = False   # 寄写/回应星念往游戏粘字期间，临时关掉剪贴板观察
        self._clip_last = ""
        self._clip_pending = ""
        self._clip_pending_at = 0.0
        self._clip_candidate = ""
        self._clip_at = 0.0
        self._clip_talk_at = 0.0
        self._clip_timer = QTimer(self)
        self._clip_timer.timeout.connect(self._clip_tick)
        self._clip_timer.start(1200)
        self._rem_timer = QTimer(self)
        self._rem_timer.timeout.connect(self._reminder_tick)
        self._rem_timer.start(30000)
        # 喂白饭（2026-12-15 晚）：她饿了自己会讨（冷却/每天上限/安静时段见 _rice_tick）
        self._feed_recent: list[str] = []
        self._rice_timer = QTimer(self)
        self._rice_timer.timeout.connect(self._rice_tick)
        self._rice_timer.start(60000)
        self.random_timer.start(random.randint(25000, 60000))

        # 空闲时偶尔走两步：人跟着跑步动画一帧帧移动（见 _walk_step）
        self._walk_dir = 0
        self._walk_intent = ""
        self._probe_on_arrive = True   # goto 跑到边要不要扒边探头（默认要，原版手感）
        self._facing = -1   # 素材本身朝左：-1 左、1 右（原版 sprite.facing 那套）
        self._goal_x = None
        self._goal_y = None
        self._goal_reached = False
        self._goal_dir = 0
        self._click_target = None
        self._click_through = False
        self._click_at = 0.0
        # 2026-12-15 晚：点她的丰富反应状态（语音保护 / 连点窗口 / 今天第一次 / 最近台词 / 模型现编）
        self._click_voice_at = 0.0
        self._click_times: list[float] = []
        self._click_day = ""
        self._click_streak_voice = False
        self._click_recent: list[str] = []
        self._last_pet_click_at = 0.0
        self._click_model_busy = False
        self._click_model_at = 0.0
        self._click_invite_at = 0.0
        self._last_click_local = None
        self._click_greet_token = None
        self._cur_variant = ""
        # 联动动作（读星念/写星念/点赞花笺…）一次性播完，不被说话/随机/别的联动动作打断；
        # 期间进来的联动动作先排队，等这段播完再接（2026-12-15 晚 老大：送花笺没播完就被打断）
        self._anim_hold = False
        # 2026-12-27：当前这段 _anim_hold 是不是抚摸反应（抚摸时允许连续摸，别的联动仍排队）
        self._petting_anim_active = False
        # 2026-12-29：当前这段 _anim_hold 是不是「把收来的东西递给老大」的动作
        self._handover_anim_active = False
        self._handover_items_cache: list[dict] = []
        self._handover_index = -1
        self._handover_category = ""
        # 2027-01-01：取物一批最多 5 件，从新到旧循环翻（第 5 件之后回第 1 件）；
        # 记住这一批及其进度，气泡超时收掉后再按中键也接着往下换，不重头来。
        self._handover_batch_key = None
        self._handover_batch_rows: list[dict] = []
        self._handover_batch_pos = -1
        self._sv_anim_queue: list[tuple[str, str]] = []
        # 2026-12-17 唱歌联动（dsh-singinglab）：正在唱的歌 / 等插件学歌的请求
        self._sing = None
        self._sing_pending = None
        self._sing_req_seq = 0
        self._sing_mci_open = False
        self._sing_remote_poll_at = 0.0
        # 2026-12-22 桌宠自带学歌：状态由后台线程写，主线程 _study_tick 轮询冒泡/自动开唱
        self._study_engine = None
        self._study_shown_phase = None
        self._study_seen_serial = 0
        self._room_activity_next = 0.0
        try:
            if SINGLAB_PENDING_FILE.is_file():
                self._sing_pending = json.loads(SINGLAB_PENDING_FILE.read_text(encoding="utf-8-sig"))
        except Exception:  # noqa: BLE001
            self._sing_pending = None

        # 置顶自检：别的窗口一抢前景就把她压下去，每 3 秒拎回最上层
        self.top_timer = QTimer(self)
        self.top_timer.timeout.connect(self._keep_on_top)
        self.top_timer.start(3000)

        # 点单菜单看门狗：先彻底停用（老大 2026-12-14：轮询会让游戏黑屏/卡住）
        self.order_timer = QTimer(self)
        self.order_timer.timeout.connect(self._sv_order_watch)
        # self.order_timer.start(8000)

        # 拖放代理看护（2026-11-29）：起来 8 秒后查一次，之后每 2 分钟查一次；
        # 没在跑就叫 key_helper（普通权限）拉起来，不然拖文件/链接会静默失效
        self.proxy_timer = QTimer(self)
        self.proxy_timer.timeout.connect(self._ensure_drop_proxy)
        self.proxy_timer.start(120000)
        QTimer.singleShot(8000, self._ensure_drop_proxy)
        # 上次崩溃若留下“暂停代理”标记，启动时清掉（代理自身也有 30 秒过期兜底）
        try:
            Path(r"D:\app1\paopao_pet_gateway\drop_proxy.pause").unlink()
        except OSError:
            pass

        # 气泡排队：多个来源同一时间都想说话时，一句一句来，不互相盖掉
        self.say_timer = QTimer(self)
        self.say_timer.timeout.connect(self._drain_say)
        self.say_timer.start(300)

        # 主动识屏：每 10 秒采一次指纹，画面真变了且离上次够 2 分钟才发请求
        self.vision_timer = QTimer(self)
        self.vision_timer.timeout.connect(self._vision_tick)
        self.vision_timer.start(VISION_SAMPLE_SECONDS * 1000)

        # 逐像素穿透：30ms 看一眼光标在不在她身上（比 50ms 更不容易「移过去就点空」）
        self.sp_bar = None
        self.sp_timer = QTimer(self)
        self.sp_timer.timeout.connect(self._selfplay_tick)
        self.sp_timer.start(3000)
        self.through_timer = QTimer(self)
        self.through_timer.timeout.connect(self._through_tick)
        self.through_timer.start(30)
        # 悬停快捷条：70ms 看一眼光标，停在她身上 0.38s 才出，离开 0.30s 收起
        self.hover_timer = QTimer(self)
        self.hover_timer.timeout.connect(self._hover_tick)
        self.hover_timer.start(70)
        # 2026-12-09 老大：「打游戏的时候拖不动她」。
        # 根因：她把「光标在她身上」做成逐像素穿透——透明处加了 WS_EX_TRANSPARENT，
        # 那一刻左键按下会直接落到**下面的窗口**（全屏游戏 / 小游戏窗），
        # 她根本收不到 mousePressEvent，于是拖拽整条链都没启动。
        # 兜底：自己用 GetAsyncKeyState 轮询，按下那一刻只要光标落在她身上，
        # 就把这一下接过来自己拖（参考 dsh-pet-indesktop 的 click-only grab 看门狗）。
        # 只认「按在她身上」且「真的拖出去 6px」，所以单击游戏、拖动窗口都不受影响。
        self._fb_anchor = None      # 按下时的光标位置（落在她身上才记）
        self._fb_off = None         # 光标 - 窗口左上角
        self._fb_active = False     # 已经接管成拖拽
        self._fb_prev_down = False  # 上一拍左键是不是按着（只在「刚按下」那一下记锚点）
        self._dnd_hold = False      # 从快速聊天拖 🍚：按住到拖完期间别让她变回穿透
        # 陪跑锻炼（2026-12-16）：跟着鼠标跑，右键双击退出，右上角显示已跑米数
        self._exercise = False
        self._ex_distance = 0.0
        self._ex_started_at = 0.0
        self._ex_last_t = 0.0
        self._ex_anim_kind = ""
        self._ex_bubble_t = 0.0
        self._ex_moving = False
        self._ex_vb = None
        self._ex_hud = None
        self._ex_hud_close = None
        self._ex_hud_hidden = False
        self._ex_move_mode = "mouse"
        self._ex_last_cursor = None
        self._ex_rbtn_down = False
        self._ex_rclick_t = 0.0
        self._ex_rclick_pos = QPoint(0, 0)
        self._exercise_timer = QTimer(self)
        self._exercise_timer.timeout.connect(self._exercise_tick)

        # Agent 忙的时候只演一段（状态一变演一次），不连续轮换——演完回待机待着
        QTimer.singleShot(1000, self._maybe_random)

    def _busy_tick(self) -> None:
        # 保留空实现：联动不再靠定时器轮换，只在状态变化时演一段
        return

    # ---------------- 网关托管 ----------------
    def start_gateway(self) -> None:
        self._gw = spawn_gateway()
        if self._gw is not None:
            print("[gateway] spawned pid=%s" % self._gw.pid, flush=True)
        # 网关重启后 SpeechPipeline.muted 回到 False；桌宠这边也跟着解除静音，免得按钮显示错
        self._voice_muted = False
        try:
            if getattr(self, "hoverbar", None) is not None:
                self.hoverbar.set_muted(False)
        except Exception:  # noqa: BLE001
            pass
        self.gw_timer = QTimer(self)
        self.gw_timer.timeout.connect(self._gw_watch)
        self.gw_timer.start(60000)

    def _gw_watch(self) -> None:
        if gateway_up():
            return
        # 上一次拉起来的那只还活着就等它起，别每 60 秒再拉一个新的（会互抢端口）
        gw = getattr(self, "_gw", None)
        if gw is not None and gw.poll() is None:
            return
        self._gw = spawn_gateway()
        if self._gw is not None:
            print("[gateway] respawned pid=%s" % self._gw.pid, flush=True)

    # ---------------- 拖放代理的看护（2026-11-29） ----------------
    # 她是管理员权限，Explorer/浏览器的拖放被 UIPI 挡在门外，得由普通权限的
    # drop_proxy 替她接住。代理要是挂了，拖文件/链接就一点反应都没有 —— 这里补一脚。
    @staticmethod
    def _process_image_path(pid: int) -> str:
        """pid 对应进程的 exe 路径；权限不够/进程没了返回空串。"""
        try:
            # 私有的 WinDLL：ctypes.windll 的函数原型是全进程共享的，桌宠里有多个
            # 线程分别改 argtypes 时会互相踩，代理存活检查就偶发误判（2027-01-01）。
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_bool, ctypes.c_uint32]
            k32.OpenProcess.restype = ctypes.c_void_p
            k32.QueryFullProcessImageNameW.argtypes = [
                ctypes.c_void_p, ctypes.c_uint32, ctypes.c_wchar_p,
                ctypes.POINTER(ctypes.c_uint32)]
            k32.QueryFullProcessImageNameW.restype = ctypes.c_bool
            k32.CloseHandle.argtypes = [ctypes.c_void_p]
            k32.CloseHandle.restype = ctypes.c_bool
            h = k32.OpenProcess(0x1000, False, int(pid))
            if not h:
                return ""
            try:
                buf = ctypes.create_unicode_buffer(1024)
                size = ctypes.c_uint32(1024)
                ok = k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size))
                return buf.value if ok else ""
            finally:
                k32.CloseHandle(h)
        except Exception:  # noqa: BLE001
            return ""

    @staticmethod
    def _pid_has_qt_window(pid: int) -> bool:
        """这个 pid 名下有没有 Qt 顶层窗口（drop_proxy 的窗口类名以 Qt 开头）。"""
        try:
            u = ctypes.WinDLL("user32", use_last_error=True)
            u.GetWindowThreadProcessId.argtypes = [
                wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
            u.GetWindowThreadProcessId.restype = wintypes.DWORD
            u.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
            u.GetClassNameW.restype = ctypes.c_int
            found = []
            CB = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

            def _cb(h, _l):
                try:
                    p = wintypes.DWORD(0)
                    u.GetWindowThreadProcessId(h, ctypes.byref(p))
                    if int(p.value) == int(pid):
                        cls = ctypes.create_unicode_buffer(128)
                        u.GetClassNameW(h, cls, 128)
                        if cls.value.startswith("Qt"):
                            found.append(1)
                            return False
                except Exception:  # noqa: BLE001
                    pass
                return True

            u.EnumWindows(CB(_cb), 0)
            return bool(found)
        except Exception:  # noqa: BLE001
            return False

    def _proxy_alive(self) -> bool:
        """真代理还活着吗：pid 必须仍是 python(w).exe + 有 Qt 窗口。

        2027-01-01 老大报拖东西全没反应：旧检查只 OpenProcess(pid) 看还活着吗。
        代理早退了，pid 被 Windows 复用给 SecurityHealthSystray.exe，检查仍然 True，
        于是桌宠以为代理在、永远不拉新的——drop_proxy 窗口根本没起来。
        """
        try:
            pid_file = Path(r"D:\app1\paopao_pet_gateway\drop_proxy.pid")
            pid = int(pid_file.read_text(encoding="utf-8").strip() or 0)
        except (OSError, ValueError):
            return False
        if not pid:
            return False
        try:
            if not self._process_image_path(pid):
                return False
            img = self._process_image_path(pid).lower()
            if "pythonw.exe" not in img and "python.exe" not in img:
                return False
            return self._pid_has_qt_window(pid)
        except Exception:  # noqa: BLE001
            return False

    def _find_proxy_window_pid(self) -> int:
        """已经在盖着桌宠的 pythonw/Qt 窗口（拖放代理）的 pid；没有返回 0。

        防止代理窗口其实还在、但 pid 文件没对上时又拉起第二个，形成两个重叠代理。
        """
        try:
            u = ctypes.WinDLL("user32", use_last_error=True)
            r0 = wintypes.RECT()
            u.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
            u.GetWindowRect.restype = wintypes.BOOL
            u.IsWindowVisible.argtypes = [wintypes.HWND]
            u.IsWindowVisible.restype = wintypes.BOOL
            u.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
            u.GetClassNameW.restype = ctypes.c_int
            u.GetWindowThreadProcessId.argtypes = [
                wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
            u.GetWindowThreadProcessId.restype = wintypes.DWORD
            u.GetWindowRect(wintypes.HWND(int(self.winId())), ctypes.byref(r0))
            me = os.getpid()
            found = []
            CB = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

            def _cb(h, _l):
                try:
                    if not u.IsWindowVisible(h):
                        return True
                    cls = ctypes.create_unicode_buffer(128)
                    u.GetClassNameW(h, cls, 128)
                    if not cls.value.startswith("Qt"):
                        return True
                    p = wintypes.DWORD(0)
                    u.GetWindowThreadProcessId(h, ctypes.byref(p))
                    pid = int(p.value)
                    if not pid or pid == me:
                        return True
                    img = self._process_image_path(pid).lower()
                    if "pythonw.exe" not in img and "python.exe" not in img:
                        return True
                    rr = wintypes.RECT()
                    u.GetWindowRect(h, ctypes.byref(rr))
                    if (abs(rr.left - r0.left) <= 3 and abs(rr.top - r0.top) <= 3
                            and abs(rr.right - r0.right) <= 3
                            and abs(rr.bottom - r0.bottom) <= 3):
                        found.append(pid)
                        return False
                except Exception:  # noqa: BLE001
                    pass
                return True

            u.EnumWindows.argtypes = [CB, wintypes.LPARAM]
            u.EnumWindows.restype = wintypes.BOOL
            u.EnumWindows(CB(_cb), 0)
            return found[0] if found else 0
        except Exception:  # noqa: BLE001
            return 0

    def _ensure_drop_proxy(self) -> None:
        if self._proxy_alive():
            return
        # 已经有代理窗口盖在桌宠上（pid 文件丢了/写错了）就接管它，别再拉第二个。
        existing = self._find_proxy_window_pid()
        if existing:
            try:
                Path(r"D:\app1\paopao_pet_gateway\drop_proxy.pid").write_text(
                    str(existing), encoding="utf-8")
            except OSError:
                pass
            print("[proxy] 发现已有拖放代理窗口 pid=%s，直接接管，不再拉新的" % existing,
                  flush=True)
            return
        # 旧 pid 文件可能是被系统复用给别的进程的僵尸记录。先清掉它，免得
        # 普通权限的 key_helper 也只按「pid 还在」误判、不肯重新拉代理。
        try:
            pid_file = Path(r"D:\app1\paopao_pet_gateway\drop_proxy.pid")
            old = pid_file.read_text(encoding="utf-8").strip()
            if old:
                print("[proxy] 旧代理 pid %s 已不是 drop_proxy（或窗口没了），清掉旧 pid"
                      % old, flush=True)
            pid_file.unlink()
        except OSError:
            pass
        except Exception as exc:  # noqa: BLE001
            print("[proxy] 清理旧代理 pid 失败：%s" % exc, flush=True)
        # 自己 spawn 出来的是管理员权限（等于白拉），让普通权限的 key_helper 去拉
        try:
            s = socket.create_connection(("127.0.0.1", 9893), 2.0)
            s.sendall(b"proxy\n")
            s.settimeout(3.0)
            s.recv(64)
            s.close()
            print("[proxy] 拖放代理不在，已叫 key_helper 拉起", flush=True)
            XLOG.log("action", "拖放代理", "不在，叫 key_helper 拉起")
        except Exception as exc:  # noqa: BLE001
            print("[proxy] 叫 key_helper 拉代理失败：%s" % exc, flush=True)

    # ---------------- 逐像素穿透（游戏里也能点她、又不挡操作） ----------------
    def _set_one_through(self, w, on: bool) -> None:
        if w is None:
            return
        try:
            user32 = ctypes.windll.user32
            GWL_EXSTYLE = -20
            WS_EX_TRANSPARENT = 0x00000020
            WS_EX_LAYERED = 0x00080000
            user32.GetWindowLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int]
            user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
            user32.SetWindowLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_ssize_t]
            user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
            user32.SetWindowPos.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int,
                                            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint]
            user32.SetWindowPos.restype = ctypes.c_bool
            hwnd = int(w.winId())
            ex = user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
            if on:
                want = ex | WS_EX_TRANSPARENT | WS_EX_LAYERED
            else:
                want = (ex & ~WS_EX_TRANSPARENT) | WS_EX_LAYERED
            if want != ex:
                user32.SetWindowLongPtrW(hwnd, GWL_EXSTYLE, want)
                # 2026-12-15 晚 老大：不拖她之后东西就落不进来了。Win32 会缓存窗口数据，
                # 只改 EXSTYLE 不清缓存——鼠标点击看的是实时样式，但 OLE 拖放命中测试
                # 要 SetWindowPos(FRAMECHANGED) 把新样式刷一遍才认（以前她跟着拖、每帧 move
                # 顺带刷新了，所以看起来"跟着拖才落得进"）。改动后立刻刷一次。
                user32.SetWindowPos(ctypes.c_void_p(hwnd), None, 0, 0, 0, 0,
                                    0x0001 | 0x0002 | 0x0004 | 0x0010 | 0x0020)
            w._through_on = bool(on)
        except Exception:  # noqa: BLE001
            pass

    def _left_button_down(self, need_hold: float = 0.2) -> bool:
        """左键**按着超过 0.2 秒**才算拖拽。

        拖拽期间不能给她设 WS_EX_TRANSPARENT，否则 Windows 的拖放命中测试跳过她；
        但单纯「点一下屏幕」也按着左键，那种不需要让路——所以加个按住时长的门槛。
        """
        try:
            down = bool(_ctypes.windll.user32.GetAsyncKeyState(0x01) & 0x8000)
        except Exception:  # noqa: BLE001
            return False
        now = time.time()
        if not down:
            self._lbtn_since = 0.0
            return False
        if need_hold <= 0:
            return True
        if not getattr(self, "_lbtn_since", 0.0):
            self._lbtn_since = now
            return False
        return (now - self._lbtn_since) >= need_hold

    def _hit_region(self):
        """当前这帧「真的有她」的区域（窗口坐标），用来判「光标在不在她身上」。

        为什么不按矩形：贴边探头时窗口会放大到旋转后的外接矩形（约 508×508），
        她整个人转了 ±45°，`vb` 那套是按没转的 W×H 算的，跟真实像素错开一大截——
        结果是**看得见她、点下去却穿透**，反过来点空气里又会被吃掉。
        这里直接拿 pixmap 的 alpha 掩码抠出真有像素的地方。
        2026-11-23 老大说「探头时容易点不到」，就是这个。

        区域是**窗口坐标**，她走动/被拖动时不用重建；按 120ms 缓存，省得每帧抠图。
        """
        pix = self.label.pixmap() if hasattr(self, "label") else None
        if pix is None or pix.isNull():
            return None
        try:
            key = int(pix.cacheKey())
        except Exception:  # noqa: BLE001
            key = 0
        cache = getattr(self, "_hit_cache", None)
        if cache is not None and cache[0] == key:
            return cache[1]
        now = time.time()
        if cache is not None and now - cache[2] < 0.12:
            return cache[1]
        region = None
        lw, lh = self.label.width(), self.label.height()
        img = None
        try:
            img = pix.toImage()
            # pixmap 是物理像素（见 _tick 的 dpr 处理），区域要按**逻辑**尺寸算，
            # 否则鼠标坐标（逻辑）和掩码（物理）差 1.25 倍，边缘全判错
            if img.width() != lw or img.height() != lh:
                img = img.scaled(lw, lh, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
            mask = img.createAlphaMask()
            if mask is not None and not mask.isNull():
                region = QRegion(QBitmap.fromImage(mask))
        except Exception:  # noqa: BLE001
            region = None
        if region is None or region.isEmpty():
            # 兜底：抠不出来就退回整块（老行为，至少不会完全点不到）
            region = QRegion(0, 0, lw, lh)
        # QLabel 是居中画的：pixmap 比 label 小时要先挪到中间，坐标才对得上
        iw = img.width() if img is not None else lw
        ih = img.height() if img is not None else lh
        ox = max(0, (lw - iw) // 2)
        oy = max(0, (lh - ih) // 2)
        region = region.translated(ox, oy)
        # 发丝、尾巴尖、腿缝这些细地方：外扩 2 像素，手抖一点也点得中
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1), (2, 0), (-2, 0), (0, 2), (0, -2)):
            region = region.united(region.translated(dx, dy))
        self._hit_cache = (key, region, now)
        return region

    # ---------------- 兜底拖拽（按下被别人吃掉时） ----------------
    def _fb_left_down(self) -> bool:
        try:
            return bool(_ctypes.windll.user32.GetAsyncKeyState(0x01) & 0x8000)
        except Exception:  # noqa: BLE001
            return False

    def _fb_drag_tick(self, pos: QPoint) -> None:
        """左键按在她身上、但按下事件被下面的窗口吃掉了 → 自己接过这一下。

        `_through_tick` 每 30ms 调一次。只在「按下起点落在她的不透明像素上」
        且「拖出去超过 6px」时才接管，所以：
          * 点游戏、拖别的窗口 —— 跟她没关系，不动；
          * 把光标停在她身上单击 —— 不接管（交给正常那条链 / 让下面的窗口收）；
          * 按住她拖 —— 不管谁偷走了按下，都跟着走。
        """
        try:
            down = self._fb_left_down()
            was_down = bool(getattr(self, "_fb_prev_down", False))
            self._fb_prev_down = down
            if not down:
                if self._fb_active:
                    self._fb_finish()
                self._fb_anchor = None
                self._fb_off = None
                self._fb_active = False
                return
            # 她自己收到了按下（原生拖拽在跑），不要重复搬窗口
            if getattr(self, "_drag_from", None) is not None:
                self._fb_anchor = None
                self._fb_off = None
                self._fb_active = False
                return
            if self._fb_active:
                self._fb_move(pos)
                return
            if not was_down:
                # 2026-12-15 晚 老大：只在「这一下真的是按在她身上」的那一瞬间记锚点。
                # 从桌面/浏览器拖图标、图片、链接经过她身体时左键早就按着了（was_down=True），
                # 以前光标一进来就被当成「拖她」，东西还没放下先把桌宠拖跑了。
                if self.isVisible() and self._hit_at(pos):
                    self._fb_anchor = QPoint(pos)
                    self._fb_off = pos - self.pos()
                else:
                    self._fb_anchor = None
                    self._fb_off = None
                return
            if self._fb_anchor is None:
                return
            if (pos - self._fb_anchor).manhattanLength() < 6:
                return
            # 真的拖起来了：接管
            print("[fb-drag] 按下被别的窗口吃掉，接管拖拽（光标 %d,%d）"
                  % (pos.x(), pos.y()), flush=True)
            self._fb_active = True
            self._reset_drag_edge_dwell()
            try:
                self._stop_fling()
            except Exception:  # noqa: BLE001
                pass
            self._through_forced_off = True
            try:
                self._set_one_through(self, False)
            except Exception:  # noqa: BLE001
                pass
            self._fb_move(pos)
        except Exception as exc:  # noqa: BLE001
            print("[fb-drag] err %s" % exc, flush=True)

    def _fb_move(self, pos: QPoint) -> None:
        if self._fb_off is None:
            self._fb_off = pos - self.pos()
        try:
            screen = QApplication.primaryScreen().geometry()
            vx0, vy0, vx1, vy1 = self._current_vb()
            x = max(screen.left() - vx0, min(pos.x() - self._fb_off.x(),
                                             screen.right() - vx1))
            y = max(screen.top() - vy0, min(pos.y() - self._fb_off.y(),
                                            screen.bottom() - vy1))
            self.move(int(x), int(y))
        except Exception:  # noqa: BLE001
            return
        try:
            if self.current != "drag" and "drag" in self.actions:
                self.play("drag")
        except Exception:  # noqa: BLE001
            pass
        try:
            self._drag_edge_dwell_tick()
        except Exception:  # noqa: BLE001
            pass
        try:
            if getattr(self, "bubble", None) is not None and self.bubble.isVisible():
                self._follow_bubble()
        except Exception:  # noqa: BLE001
            pass
        try:
            self._stage_sync()
        except Exception:  # noqa: BLE001
            pass

    def _fb_finish(self) -> None:
        """松手：跟原生 mouseReleaseEvent 一样的收尾（贴边 / 探头 / 存档）。"""
        self._fb_active = False
        self._fb_anchor = None
        self._fb_off = None
        self._through_forced_off = False
        try:
            if not self._probe_active():
                self._update_edge_pose()
                if self.edge_side:
                    self._stop_fling()
                else:
                    self._start_fling()
            self._settle_edge(require_dwell=True)
            if not self._probe_active():
                self.play("idle")
            self._save_state()
        except Exception as exc:  # noqa: BLE001
            print("[fb-drag] 收尾出错 %s" % exc, flush=True)
        print("[fb-drag] 放下 pos=(%d,%d)" % (self.x(), self.y()), flush=True)

    def _hit_at(self, pos: QPoint) -> bool:
        region = self._hit_region()
        if region is None:
            return False
        return bool(region.contains(pos - self.pos()))

    def _hit_dirty(self) -> None:
        """姿势/尺寸变了：下一拍重抠区域（不然会拿旧姿势的区域判一两拍）。"""
        self._hit_cache = None

    def _through_tick(self) -> None:
        """光标在她身上/气泡上才吃事件，其余地方一律让给下面（游戏照常点）。

        「在不在她身上」按 alpha 像素算（见 `_hit_region`），不按矩形——
        贴边转 45° 时矩形完全对不上。
        """
        try:
            pos = QCursor.pos()
            if getattr(self, "_exercise", False):
                # 2026-12-16 陪跑锻炼：她到处跑，整体鼠标穿透、别挡老大点东西；
                # 也不接管拖拽/逐像素命中（退出锻炼后下一拍自动恢复）
                self._set_one_through(self, True)
                b = getattr(self, "bubble", None)
                if b is not None:
                    self._set_one_through(b, True)
                c = getattr(self, "chat", None)
                if c is not None and c.isVisible():
                    self._set_one_through(c, True)
                return
            self._fb_drag_tick(pos)     # 兜底拖拽：按下被别人吃掉也拖得动
            if getattr(self, "sp_bar", None) is not None and self.sp_bar.on:
                self._esc_stop_tick()   # 自己玩的时候：连按两下 Esc 停手
            # 2026-11-29 老大：「文档、链接拖不到她身上」。
            # 根因：她身上是「逐像素穿透」——透明处加了 WS_EX_TRANSPARENT，
            # 而 Windows 的拖放命中测试**直接跳过**这种窗口，文件就落到桌面上了。
            # 现在只要左键按着（不管是拖文件还是一段文字），一律不设穿透，
            # 让拖进来的东西能落在这块窗口上（`dropEvent` 会接住）。
            # 2026-12-15 晚：这里不能再等 0.2 秒——从快速聊天拖 🍚 到她是同一个进程内拖放，
            # 按住后马上拖过来了；等 0.2 秒再取消穿透，拖放命中时她还是"穿透"的，
            # Windows 就不会把她当落点（外部拖文件慢，所以一直没事）。
            dragging = (self._left_button_down(need_hold=0.0)
                        or bool(getattr(self, "_dnd_hold", False)))
            if dragging != getattr(self, "_drag_last", False):
                self._drag_last = dragging
                print("[drag-guard] 左键%s 光标(%d,%d) 窗口(%d,%d %dx%d)"
                      % ("按着→不设穿透" if dragging else "松开了",
                         pos.x(), pos.y(), self.x(), self.y(), self.width(), self.height()),
                      flush=True)
            if dragging:
                # 拖东西的时候整块窗口都要能接住：一次设好就别再每 30ms 抖它，
                # 反复改 EXSTYLE 会让 shell 的拖放悬停状态来回重置
                if not getattr(self, "_through_forced_off", False):
                    self._set_one_through(self, False)
                    self._through_forced_off = True
                return
            if getattr(self, "_through_forced_off", False):
                self._through_forced_off = False
            pet_hit = self.isVisible() and self._hit_at(pos)
            # 「到底点不点得到」是这台机器上最常出问题的地方，命中状态一变就打一行，
            # 点空了直接翻日志就能看出是她没认到、还是被别的窗口盖住。
            # （以前每 20 拍打一行 [through]，一天 3MB 日志全是它，删了，只留状态变化）
            if pet_hit != getattr(self, "_hit_last", None):
                self._hit_last = pet_hit
                print("[hit] %s edge=%s pos=(%d,%d) win=(%d,%d %dx%d)"
                      % ("她" if pet_hit else "透", self.edge_side, pos.x(), pos.y(),
                         self.x(), self.y(), self.width(), self.height()), flush=True)
            self._set_one_through(self, not (pet_hit or dragging))
            b = getattr(self, "bubble", None)
            if b is not None:
                b_hit = b.isVisible() and b.frameGeometry().contains(pos)
                self._set_one_through(b, not b_hit)
            c = getattr(self, "chat", None)
            if c is not None and c.isVisible():
                c_hit = c.frameGeometry().contains(pos)
                self._set_one_through(c, not c_hit)
        except Exception:  # noqa: BLE001
            pass

    def showEvent(self, e) -> None:  # noqa: N802
        super().showEvent(e)
        # 窗口真正建起来之后：① 再设一次 acceptDrops（Qt 有些版本要等原生窗口存在）
        # ② 向 shell 登记「我接文件拖放」
        try:
            self.setAcceptDrops(True)
        except Exception:  # noqa: BLE001
            pass
        if not getattr(self, "_shell_drop_ready", False):
            self._shell_drop_ready = True
            QTimer.singleShot(0, self._enable_shell_drop)

    def _esc_stop_tick(self) -> None:
        '''连按两下 Esc 就让她停手（只在她自己玩的时候认）。'''
        try:
            down = bool(_ctypes.windll.user32.GetAsyncKeyState(0x1B) & 0x8000)
        except Exception:  # noqa: BLE001
            return
        now = time.time()
        if down and not getattr(self, "_esc_down", False):
            last = getattr(self, "_esc_last", 0.0)
            if now - last < 1.0:
                self._esc_last = 0.0
                self._esc_down = True
                self._selfplay_stop()
                return
            self._esc_last = now
        self._esc_down = down

    def _selfplay_stop(self) -> None:
        st = {}
        try:
            import urllib.request as _u
            with _u.urlopen(GATEWAY_URL + "/selfplay?enabled=0", timeout=3) as r:
                st = json.loads(r.read().decode("utf-8", "replace"))
        except Exception:  # noqa: BLE001
            st = {}
        if st.get("stopping") or st.get("enabled"):
            if self.sp_bar is None:
                self.sp_bar = SelfPlayBar(self)
            self.sp_bar.show_for(st)
            try:
                self.say("好，等本鲸鱼娘把手上这步收个尾就停。", priority=1)
            except Exception:  # noqa: BLE001
                pass
            return
        if getattr(self, "sp_bar", None) is not None:
            self.sp_bar.hide_bar()
        try:
            self.say("行，我停手了。", priority=1)
        except Exception:  # noqa: BLE001
            pass

    def _selfplay_tick(self) -> None:
        """她自己在玩就挂小条，关了就把小条收走。"""
        try:
            import urllib.request as _u
            with _u.urlopen(GATEWAY_URL + "/selfplay", timeout=2) as r:
                st = json.loads(r.read().decode("utf-8", "replace"))
        except Exception:  # noqa: BLE001
            return
        if st.get("enabled"):
            if self.sp_bar is None:
                self.sp_bar = SelfPlayBar(self)
            self.sp_bar.show_for(st)
        elif self.sp_bar is not None and self.sp_bar.on:
            self.sp_bar.hide_bar()

    def _external_bubble_hwnd(self) -> int:
        """网关 bubble_host 的全屏气泡窗 hwnd；没开着返回 0。"""
        try:
            u = ctypes.WinDLL("user32", use_last_error=True)
            u.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
            u.FindWindowW.restype = wintypes.HWND
            u.IsWindowVisible.argtypes = [wintypes.HWND]
            u.IsWindowVisible.restype = wintypes.BOOL
            h = u.FindWindowW(None, "泡泡气泡（全屏）")
            return int(h) if h and u.IsWindowVisible(h) else 0
        except Exception:  # noqa: BLE001
            return 0

    def _stack_layers(self) -> list:
        """所有会抢置顶的窗口，从**下到上**的唯一顺序：
        桌宠 < 悬停快捷条 < 气泡 < 采集画布 < 快速对话 < 菜单（星布谷地/锻炼HUD）< 右键菜单。

        2027-01-01 老大：别再各 raise 各的反复抢。所有显示/定时检查都走这里，
        并且右键菜单弹出期间暂停定时置顶，菜单自然在最上面。
        """
        layers = [self]
        hb = getattr(self, "hoverbar", None)
        if hb is not None and hb.isVisible():
            layers.append(hb)
        b = getattr(self, "bubble", None)
        if b is not None and b.isVisible():
            layers.append(b)
        st = getattr(self, "stage", None)
        if st is not None and st.isVisible():
            layers.append(st)
        # 网关 bubble_host 的「泡泡气泡（全屏）」是另一个进程的窗口，也必须排进来，
        # 否则它自己的旧 force_topmost 会永远压在快速对话/菜单上面。
        try:
            bh = self._external_bubble_hwnd()
        except Exception:  # noqa: BLE001
            bh = 0
        if bh:
            layers.append(_ExternalWindow(bh))
        chat = getattr(self, "chat", None)
        if chat is not None and chat.isVisible():
            layers.append(chat)
        m = getattr(self, "svmenu", None)
        if m is not None and m.isVisible():
            layers.append(m)
        ex = getattr(self, "_ex_hud", None)
        if getattr(self, "_exercise", False) and ex is not None and ex.isVisible():
            layers.append(ex)
            exx = getattr(self, "_ex_hud_close", None)
            if exx is not None and exx.isVisible():
                layers.append(exx)
        ctx = getattr(self, "_ctx_menu", None)
        if ctx is not None and ctx.isVisible():
            layers.append(ctx)
        return layers

    def _raise_stack(self) -> None:
        """按 _stack_layers 的顺序从下往上 SetWindowPos(HWND_TOPMOST)。

        顺序调用的最后一次在最上面；全程 SWP_NOACTIVATE，不抢焦点/不碰输入法。
        """
        try:
            u = ctypes.WinDLL("user32", use_last_error=True)
            u.SetWindowPos.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int,
                                       ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint]
            u.SetWindowPos.restype = ctypes.c_bool
            flags = 0x0001 | 0x0002 | 0x0010   # NOSIZE|NOMOVE|NOACTIVATE
            for w in self._stack_layers():
                try:
                    u.SetWindowPos(ctypes.c_void_p(int(w.winId())), ctypes.c_void_p(-1),
                                   0, 0, 0, 0, flags)
                except Exception:  # noqa: BLE001
                    pass
        except Exception:  # noqa: BLE001
            try:
                self.raise_()
            except Exception:  # noqa: BLE001
                pass

    def _keep_on_top(self) -> None:
        _dbg = bool(getattr(self, "_zorder_debug", False))
        if _dbg:
            _tm = getattr(self, "top_timer", None)
            print("[zorder-keep] enter visible=%s timer=%s"
                  % (self.isVisible(), bool(_tm.isActive()) if _tm is not None else "?"),
                  flush=True)
        if not self.isVisible():
            return
        if self._left_button_down():
            if _dbg:
                print("[zorder-keep] skip left_button_down", flush=True)
            return          # 正在拖拽/拖着东西：别在这时候改窗口顺序，免得 OLE 拖放悬停被重置
        # 右键菜单开着时不要每 3 秒再把它下面的窗口往上拎（会闪、还会盖住菜单）。
        try:
            if QApplication.activePopupWidget() is not None:
                if _dbg:
                    print("[zorder-keep] skip activePopupWidget", flush=True)
                return
        except Exception:  # noqa: BLE001
            pass
        ctx = getattr(self, "_ctx_menu", None)
        try:
            if ctx is not None and ctx.isVisible():
                if _dbg:
                    print("[zorder-keep] skip ctx visible", flush=True)
                return
        except Exception:  # noqa: BLE001
            pass
        # 2026-12-17：快速对话里正在打拼音时，绝对不能动置顶/z 序。
        # 以前每 3 秒对 chat 调一次 SetWindowPos（且没带 SWP_NOACTIVATE），中文输入法的组词会被打断。
        chat = getattr(self, "chat", None)
        chat_typing = False
        if chat is not None and chat.isVisible():
            try:
                chat_typing = bool(chat.input.hasFocus() or QApplication.activeWindow() is chat)
            except Exception:  # noqa: BLE001
                chat_typing = False
        if chat_typing:
            if _dbg:
                print("[zorder-keep] skip chat typing", flush=True)
            return
        if _dbg:
            print("[zorder-keep] layers=%r"
                  % [(type(w).__name__, w.isVisible()) for w in self._stack_layers()],
                  flush=True)
        self._raise_stack()

    def _sv_order_watch(self) -> None:
        """看到游戏里点单菜单开着就顺手 Esc 关掉（OCR 认「下单」，后台线程，不卡界面）。"""
        try:
            if getattr(self, "_order_watch_busy", False):
                return
            if time.time() - getattr(self, "_order_last", 0.0) < 20:
                return          # 刚关过，20 秒内别再动
            import screen_clicker as sc
            hwnd = sc.find_game_window()
            rect = (sc.client_rect(hwnd) or sc._window_rect(hwnd)) if hwnd else None
            if not rect:
                return
            # 游戏不在前台就不动键（免得 Esc 打到别的窗口）
            try:
                fg = ctypes.windll.user32.GetForegroundWindow()
            except Exception:  # noqa: BLE001
                fg = 0
            if fg != hwnd:
                return
            self._order_watch_busy = True

            def _run() -> None:
                try:
                    if not sc.sv_on_order_menu(rect):
                        return
                    import screen_clicker as sc2
                    if not sc2.sv_focus_game(rect, log=lambda *a: None):
                        return
                    sc2.hotkey(["esc"], scan=True)
                    time.sleep(1.0)
                    if sc2.sv_on_order_menu(rect):
                        sc2.hotkey(["esc"], scan=True)
                        time.sleep(1.0)
                    if sc2.sv_on_order_menu(rect):
                        w = rect[2] - rect[0]
                        h = rect[3] - rect[1]
                        sc2.click_at(rect[0] + int(w * 0.944), rect[1] + int(h * 0.169))
                        time.sleep(0.8)
                    self._order_last = time.time()
                    print("[order] 点单菜单开着，顺手关掉（还开着=%s）"
                          % sc2.sv_on_order_menu(rect), flush=True)
                    self.say("菜单帮你关掉啦，我们不点单。", priority=1, immediate=True)
                finally:
                    self._order_watch_busy = False

            import threading as _th
            _th.Thread(target=_run, daemon=True).start()
        except Exception:  # noqa: BLE001
            self._order_watch_busy = False

    def _maybe_random(self) -> None:
        if getattr(self, "_exercise", False):
            return              # 锻炼中：不插随机动作
        if getattr(self, "_sing", None):
            return              # 唱歌中：动作留给「唱歌-清唱」，不插随机
        self.random_timer.setInterval(random.randint(25000, 60000))
        if self.is_busy_body():
            return          # 她正忙着（投喂/点击/看桌面），别拿随机动作插队
        if self.current != "idle" or not self.isVisible():
            return
        if getattr(self, "_agent_prev", "") in ("thinking", "working"):
            return
        if time.time() - getattr(self, "_click_at", 0.0) < 8:
            return  # 刚点过她，先安静待会儿，别接着跳
        if self.edge_side:
            return  # 探头呢，别拉她走
        if random.random() < 0.3 and "move" in self.actions:
            self._walk_once(random.choice([-1, 1]))
        elif "random" in self.actions:
            name = self._pick_time_random_name()
            if self._is_full() and random.random() < 0.3:
                # 吃饱了：更容易演悠闲/消食的
                relaxed = [n for n, _f in self.actions.get("random", [])
                           if n in ("悠闲哼歌", "沙发打瞌睡", "吃白饭",
                                    "梳理鲸鱼尾巴", "哈欠连天")]
                if relaxed:
                    name = random.choice(relaxed)
            self.play("random", variant=name, once=True)

    # 2026-12-15：动作库从 106 涨到 270+，随机动作按「时段 + 不重复」挑，别老播那几个
    TIME_ANIM_KEYWORDS = {
        "morning": ("刷牙", "早餐", "洗脸", "晨", "哈欠", "伸懒腰", "咖啡", "茶", "围裙"),
        "noon": ("午餐", "吃", "饺子", "火锅", "面", "饭", "奶茶", "咖啡", "汤", "包子"),
        "afternoon": ("茶", "咖啡", "奶茶", "画画", "手冲", "写", "书", "拼", "积木", "魔方",
                      "游戏", "钓鱼", "观星", "读", "手工"),
        "evening": ("晚餐", "烟花", "孔明灯", "河灯", "赏月", "散步", "舞", "唱", "电影", "剧",
                    "烤", "火锅", "灯"),
        "night": ("睡", "打瞌睡", "哈欠", "熬夜", "刷手机", "观星", "星", "伸懒腰", "月亮", "晚安"),
    }

    def _weighted_pick(self, pool: list[str]) -> str:
        """从候选里抽一个：原版动作权重 1，aboutme-pets(dsh1) 的动作权重 ABOUTME_WEIGHT。"""
        try:
            if not pool:
                return ""
            about = getattr(self, "_aboutme_names", None) or set()
            orig = [n for n in pool if n not in about]
            az = [n for n in pool if n in about]
            if orig and az:
                w = len(orig) + len(az) * float(ABOUTME_WEIGHT)
                if random.random() < len(orig) / max(1e-6, w):
                    return random.choice(orig)
                return random.choice(az)
            if az:
                return random.choice(az)
            return random.choice(pool)
        except Exception:  # noqa: BLE001
            return random.choice(pool) if pool else ""

    def _pick_time_random_name(self) -> str:
        items = self.actions.get("random") or []
        names = [n for n, _f in items]
        if not names:
            return ""
        hour = time.localtime().tm_hour
        if 5 <= hour < 10:
            key = "morning"
        elif 10 <= hour < 14:
            key = "noon"
        elif 14 <= hour < 18:
            key = "afternoon"
        elif 18 <= hour < 23:
            key = "evening"
        else:
            key = "night"
        hist = list(getattr(self, "_anim_hist", []) or [])[-25:]
        kws = self.TIME_ANIM_KEYWORDS.get(key, ())
        pool = [n for n in names if any(k in n for k in kws) and n not in hist]
        if not pool or random.random() < 0.35:
            pool = [n for n in names if n not in hist] or names
        return self._weighted_pick(pool)

    _ANIM_SYNONYMS = {
        "写星念": ("写星念",), "读星念": ("读星念",), "看星念": ("读星念",),
        # 2026-12-15 晚：豆包新做的两段——识屏时用「看屏幕」、DSH 干活摸鱼用「转笔」
        "看屏幕": ("看屏幕",), "识屏": ("看屏幕",), "盯屏幕": ("看屏幕",), "看画面": ("看屏幕",),
        "看这个": ("看屏幕",), "看一下": ("看屏幕",), "看看这个": ("看屏幕",), "帮我看看": ("看屏幕",),
        "转笔": ("转笔",),
        # 2026-12-15 晚·二批：看书 / 戴耳机听 / 盖被子睡
        "看书": ("看书",), "读书": ("看书",), "阅读": ("看书",), "看文档": ("看书",),
        "读文档": ("看书",), "看小说": ("看书",),
        "戴耳机": ("戴耳机听",), "戴上耳机": ("戴耳机听",), "耳机": ("戴耳机听",),
        "听我讲": ("戴耳机听",), "听我说": ("戴耳机听",),
        "听一下": ("戴耳机听",), "听你说话": ("戴耳机听",),
        "盖被子": ("盖被子睡",), "晚安": ("盖被子睡",),
        "点赞花笺": ("点赞花笺",), "送花": ("点赞花笺",), "花笺": ("点赞花笺",),
        "跳舞": ("优雅女仆舞", "可爱宅舞", "轻快摇摆舞", "跳街舞"),
        "唱歌": ("唱歌-清唱", "悠闲哼歌"), "哼歌": ("悠闲哼歌", "唱歌-清唱"),
        "咖啡": ("手冲咖啡",),
        "睡觉": ("盖被子睡", "原地小憩沉眠", "沙发打瞌睡"),
        "睡": ("盖被子睡", "原地小憩沉眠", "沙发打瞌睡"),
        "观星": ("观星指认", "中秋赏月吃月饼"), "看星星": ("观星指认", "中秋赏月吃月饼"),
        "梳尾巴": ("梳理鲸鱼尾巴",), "尾巴": ("梳理鲸鱼尾巴",),
        "钓鱼": ("钓鱼",), "功夫": ("中国功夫",), "打拳": ("中国功夫",),
        "画画": ("水彩作画",), "毛笔": ("写毛笔字",), "写字": ("写毛笔字",),
        "伸懒腰": ("超大伸懒腰",), "打扫": ("吸尘器吸地", "擦窗户", "收拾书桌"),
        "跳舞吧": ("优雅女仆舞", "可爱宅舞", "轻快摇摆舞"),
        "洗碗": ("洗碗",), "刷牙": ("晨间刷牙",), "洗脸": ("洗脸",),
        "买花": ("花艺师包花",), "魔术": ("魔术师变出花",),
        "红包": ("收红包", "举杯敬酒"), "烟花": ("放烟花",),
    }

    def _match_anim_for_text(self, text: str):
        """按一段话挑一个合适的动作，返回 (动作, 变体名) 或 None（只挑不播）。"""
        t = str(text or "").strip()
        if not t or not getattr(self, "actions", None):
            return None
        randoms = [n for n, _f in self.actions.get("random", [])]
        if not randoms:
            return None
        # 1) 同义词（按长度优先）
        for key in sorted(self._ANIM_SYNONYMS, key=len, reverse=True):
            if key in t:
                cands = [n for n in self._ANIM_SYNONYMS[key] if n in randoms]
                if not cands:
                    cands = [n for n in self._ANIM_SYNONYMS[key] if self._find_anim(n)]
                if cands:
                    return ("random", self._weighted_pick(cands))
        # 2) 吃 / 喝 这种泛词走池子
        if "吃" in t or "饭" in t:
            pool = [n for n in randoms if n.startswith("吃") or "餐" in n]
            if pool:
                return ("random", self._weighted_pick(pool))
        if "喝" in t:
            pool = [n for n in randoms if any(k in n for k in ("咖啡", "奶茶", "茶", "汤", "可可"))]
            if pool:
                return ("random", self._weighted_pick(pool))
        # 3) 直接命中动作名（取最长匹配）
        best = ""
        for name in randoms:
            if len(name) >= 2 and name in t and len(name) > len(best):
                best = name
        if best:
            return ("random", best)
        return None

    def play_from_text(self, text: str) -> bool:
        """老大在聊天框里说到动作名/同义词 → 顺手播一段（2026-12-15）。"""
        if getattr(self, "_exercise", False):
            return False
        try:
            if self.is_busy_body():
                return False
        except Exception:  # noqa: BLE001
            pass
        try:
            if self._sv_anim_running():
                return False      # 联动动作（读星念/点赞花笺/看屏幕…）正播着，别被聊天词打断
        except Exception:  # noqa: BLE001
            pass
        got = self._match_anim_for_text(text)
        if not got:
            return False
        act, name = got
        self.play(act, variant=name, once=True)
        return True

    # ---------------- 溜达 ----------------
    def _goto(self, where: str, probe: bool = True) -> None:
        """去左/右/角落/边缘：设目标点，一段「左转奔跑」一口气跑过去。

        跑到边默认就扒边探头（原版手感，老大认这个）。
        `probe=False` 只是给「走到边上但别探头」的场合留个口子。
        """
        if getattr(self, "_exercise", False):
            return
        if self._probe_active():
            # 先退出探头姿态，否则 _tick 的守卫会一直把动作按回 turn
            self._exit_probe()
        screen = QApplication.primaryScreen().geometry()
        v = self._current_vb()
        left_x = screen.left() - v[0]
        right_x = screen.right() - v[2]
        if where in ("left", "corner"):
            target = left_x
        elif where in ("right", "corner_right"):
            target = right_x
        elif where == "edge":
            target = left_x if abs(self.x() - left_x) < abs(self.x() - right_x) else right_x
        elif where == "center":
            target = (screen.width() - self.W) // 2
        else:
            return
        self._goal_dir = 0
        self._goal_x = int(target)
        self._goal_y = None          # 去边上只动横坐标，别带上一次点按钮的纵向目标
        self._walk_intent = "goto"
        self._probe_on_arrive = bool(probe)
        self._walk()

    # ---------------- 帮老大点屏幕 ----------------
    def _watch_gateway(self) -> None:
        """网关没了就把它拉回来（老大 2026-11-24：「又显示没连上网关」）。

        2026-11-25 18:xx：网关 17:32~17:36 连崩三次（WER: pythonw.exe / ntdll
        0xc0000005 / 0xc0000374，原生崩溃，不是普通异常）→ 每崩一次就重拉，
        重拉要重新热 TTS/ASR/资料库，打游戏就卡一下。
        这里改成**先确认它真的没了再拉**：
          * 端口不通但进程还在（可能只是卡住/忙）→ 多等 30 秒；
          * 10 分钟内刚重拉过 → 至少等 60 秒，别连环拉；
          * 真要重拉，先把卡死的旧进程清掉，免得两只抢 9888。
        """
        try:
            if gateway_up():
                self._gw_down_since = 0.0
                return
        except Exception:  # noqa: BLE001
            pass
        now = time.time()
        if not self._gw_down_since:
            self._gw_down_since = now
            return
        pid = gateway_pid()          # 端口不通时看进程还在不在
        need = 30.0 if pid else 15.0
        last = float(getattr(self, "_gw_last_spawn_at", 0.0) or 0.0)
        if last and now - last < 600:
            need = max(need, 60.0)
        if now - self._gw_down_since < need:
            return
        print("[gateway] 端口 %d 秒不通（pid=%s），重新拉一只"
              % (int(now - self._gw_down_since), pid or "没了"), flush=True)
        try:
            if pid:
                kill_gateway()       # 卡死的旧进程先清掉，不然两只抢 9888
            self._gw = spawn_gateway()
            self._gw_last_spawn_at = time.time()
        except Exception as exc:  # noqa: BLE001
            print("[gateway] 重拉失败：%s" % exc, flush=True)
        self._gw_down_since = 0.0

    def _kill_stale_pets(self) -> None:
        """清掉还在偷偷跑着的**旧桌宠**进程（不是自己）。

        2026-11-24 19:58 真机发现：17:54 启动的那只桌宠一直活着，气泡窗口还是它的，
        指令文件（cmd.jsonl）也被它抢着读——于是新版怎么改都「还是不好使」，
        因为干活的根本不是新进程。靠「泡泡」窗口的归属找进程，taskkill 掉。
        """
        me = os.getpid()
        pids = set()
        try:
            import ctypes

            import screen_clicker as sc

            for h, title, _r, _m in sc.list_windows():
                if "泡泡" not in str(title or ""):
                    continue
                # 2026-11-26：气泡小工（bubble_host.py）的窗口叫「泡泡气泡（全屏）」，
                # 小游戏窗口也住在那个进程里。它不是旧桌宠——杀了它=小游戏窗口和托盘
                # 一起消失（老大报的「转完就崩」）。只清真正的桌宠窗。
                if "气泡" in str(title or "") or "小游戏" in str(title or ""):
                    continue
                pid = ctypes.c_ulong(0)
                ctypes.windll.user32.GetWindowThreadProcessId(
                    ctypes.c_void_p(int(h)), ctypes.byref(pid))
                if pid.value and int(pid.value) != me:
                    pids.add(int(pid.value))
        except Exception as exc:  # noqa: BLE001
            print("[stale] 找旧桌宠失败：%s" % exc, flush=True)
        for pid in pids:
            try:
                subprocess.run(["taskkill", "/PID", str(pid), "/F"],
                               capture_output=True, timeout=10)
                print("[stale] 清掉旧桌宠 pid=%d" % pid, flush=True)
            except Exception as exc:  # noqa: BLE001
                print("[stale] 清 %d 失败：%s" % (pid, exc), flush=True)

    def _click_screen(self, x: int, y: int, label: str, announce: bool = True,
                      hwnd: int = 0, found_by: str = "", invoke: bool = False,
                      report: bool = True) -> None:
        """跑到按钮**旁边**（左右挨着、高度对齐），再抬手点它。

        老大 2026-11-23 说的：「不是只会横着跑」——所以她站的位置 x、y 都要动，
        站到按钮左边（放不下就右边），可见中心对齐按钮中心，然后播点击动作。
        `hwnd` 是目标窗口：点之前会先把这扇窗提到跟前，并确认那一点真的归它。
        `invoke=True`：按钮被别的窗口盖住（拎不上来），抬手那一下改成控件自己的 Invoke。
        `report=False`：点完**不往网关报「点到了X」**——场景卡里一次任务点好几下，
        每下都报就是一堆多余气泡（2026-11-24 老大嫌气泡多）。卡自己会在最后说结果。
        """
        if getattr(self, "_exercise", False):
            print("[exercise] 锻炼中忽略点击请求：%s" % (label or "?"), flush=True)
            return
        if self._probe_active():
            self._exit_probe()
        x, y = int(x), int(y)          # 物理像素（UIA / OCR 给的都是物理）
        self._click_report = bool(report)
        self._click_target = (x, y, label or "那个按钮", int(hwnd or 0), bool(invoke))
        if announce:
            self.say("这就去点%s。" % (label or "它"), priority=1)
        print("[click] 目标 %s @(%d,%d) hwnd=%#x 来源=%s%s" % (
            label or "那个按钮", x, y, int(hwnd or 0), found_by or "?",
            "（被挡着，用 Invoke）" if invoke else ""), flush=True)
        screen = QApplication.primaryScreen().geometry()
        # 站位（窗口 move）用逻辑坐标，点击用物理坐标——不换算就差 1.25 倍，这就是「位置偏」
        dpr = float(self.devicePixelRatioF() or 1.0)
        lx, ly = x / dpr, y / dpr
        v = self._current_vb()
        vis_w = max(1, v[2] - v[0])
        vis_cy = (v[1] + v[3]) / 2.0
        gap = 40
        # 站哪边要看**可见像素**：她的窗口 460 宽、人只占中间一窄条，按窗口边缘算会
        # 让按钮落进她的窗口里 —— 点击时鼠标一移过去就吃她的拖拽事件（人被拖走、点也丢了）
        stand_x = int(lx - v[2] - gap)         # 可见右边缘离按钮 gap
        lo, hi = screen.left() - v[0], screen.right() - v[2]
        if stand_x < lo:                        # 左边放不下就换右边
            stand_x = int(lx - v[0] + gap)      # 可见左边缘离按钮 gap
        stand_x = int(max(lo, min(hi, stand_x)))
        stand_y = int(ly - vis_cy)              # 高度对齐按钮中心
        stand_y -= self._stand_lift()           # 2026-12-12 老大：人站高一点（往上 1/4 她的高度）
        stand_y = int(max(screen.top(), min(stand_y, screen.bottom() - self.H)))
        print("[click] go stand=(%d,%d) btn=(%d,%d) label=%s from=(%d,%d)"
              % (stand_x, stand_y, x, y, label, self.x(), self.y()), flush=True)
        dx, dy = abs(stand_x - self.x()), abs(stand_y - self.y())
        if dx < 120 and dy < 90:
            # 就在旁边：挪一小步就抬手，别播十秒动画让人干等
            self._goal_x = None
            self._goal_y = None
            self._walk_dir = 0
            self.move(stand_x, stand_y)
            QTimer.singleShot(280, self._do_click)
            return
        self._goal_x = stand_x
        self._goal_y = stand_y
        self._walk_intent = "click"   # 不是 goto：跑去点东西，别顺带判定「贴边探头」
        self._probe_on_arrive = False
        self._walk()

    def _type_before_click(self, text: str) -> None:
        """先跑到前台窗口中间，再打字。"""
        self._pending_type = text
        try:
            import screen_clicker as sc
            r = sc.window_rect()
        except Exception:  # noqa: BLE001
            r = None
        if r:
            self._click_screen((r[0] + r[2]) // 2, (r[1] + r[3]) // 2, "__type__")
        else:
            self._send_click(0, 0, "__type__")

    def _key_before_click(self, keys) -> None:
        self._pending_keys = keys
        try:
            import screen_clicker as sc
            r = sc.window_rect()
        except Exception:  # noqa: BLE001
            r = None
        if r:
            self._click_screen((r[0] + r[2]) // 2, (r[1] + r[3]) // 2, "__key__")
        else:
            self._send_click(0, 0, "__key__")

    def _do_click(self) -> None:
        if getattr(self, "_exercise", False):
            self._click_target = None
            return
        t = getattr(self, "_click_target", None)
        print("[click] do_click %s" % (t,), flush=True)
        if not t:
            return
        # 站到哪边就朝哪边（她只能整帧镜像，别背对着按钮抬手）
        center_x = self.x() + self.W // 2
        tgt_left = int(t[0]) < center_x
        self._facing = -1 if tgt_left else 1
        # 抬手之前把「这就去点X」那条回答收掉：不然点完了它还挂着好几秒（老大 2026-11-24 说的）
        self.hide_say_bubble()
        # 跑到位先演「伸手点一下」（2026-12-15 新动作）：目标在她左边 → 点左边，右边 → 点右边。
        # 这两段画面本身就是左右两个方向的，**不要再按朝向镜像**（不然方向会反过来）；
        # 没有这两段时才退回原来的「点击回应」动作。
        played_point = False
        try:
            if "point" in self.actions:
                self._facing = -1
                self.play("point", variant=("点左边" if tgt_left else "点右边"), once=True)
                played_point = True
        except Exception:  # noqa: BLE001
            played_point = False
        if not played_point:
            self.play("click", once=True)
        # 伸手动画里手指点到位的那一下：左 8 帧≈0.33s、右 10 帧≈0.42s（2 倍速素材），点鼠标对在这一帧
        delay = (330 if tgt_left else 420) if played_point else 330
        # 摆正要在**点击动作的帧出来之后**再算：click 帧比待机帧宽，早算就差几十像素
        QTimer.singleShot(130, self._snap_click_stand)
        QTimer.singleShot(delay, lambda: self._send_click(*t))

    def _snap_click_stand(self) -> None:
        """把站位对齐到按钮旁边（按当前 pixmap 的 alpha 框算，不是按窗口）。"""
        t = getattr(self, "_click_target", None)
        if not t:
            return
        x, y = int(t[0]), int(t[1])            # 物理像素
        dpr = float(self.devicePixelRatioF() or 1.0)
        lx, ly = x / dpr, y / dpr              # 站位用逻辑坐标（窗口 move 是逻辑的）
        r = self._visible_local_rect()
        if r.isNull():
            return
        self._hit_dirty()                      # 换姿势后掩码缓存要作废，不然拿旧框算
        r = self._visible_local_rect()
        screen = QApplication.primaryScreen().geometry()
        gap = 40
        stand_x = lx - r.right() - gap         # 可见右边缘离按钮 gap
        lo = screen.left() - r.left()
        hi = screen.right() - r.right() - 1
        if stand_x < lo:                        # 左边放不下就换右边
            stand_x = lx - r.left() + gap
        stand_x = int(max(lo, min(hi, stand_x)))
        cy = (r.top() + r.bottom()) // 2
        stand_y = int(ly - cy) - self._stand_lift()
        stand_y = int(max(screen.top(), min(stand_y, screen.bottom() - self.H)))
        if (stand_x, stand_y) != (self.x(), self.y()):
            print("[click] snap (%d,%d) -> (%d,%d)" % (self.x(), self.y(), stand_x, stand_y),
                  flush=True)
            self.move(stand_x, stand_y)

    def _stand_lift(self) -> int:
        """站位比按钮中心**高多少**（逻辑像素）。

        老大 2026-12-12 两次调：先说「偏下，往上四分之一个她的高度」，抬了 1/4 之后又说
        「又高了一点，往下一点」——所以现在按 **1/7** 来（H≈259 → 37px）。
        点的还是按钮本身（点击坐标不变），只是人站得高一点，看着像抬手去按。
        """
        try:
            return int(round(float(self.H) * 0.14))
        except Exception:  # noqa: BLE001
            return 36

    def _send_click(self, x: int, y: int, label: str, hwnd: int = 0,
                     invoke: bool = False) -> None:
        if getattr(self, "_exercise", False):
            return
        self._click_target = None
        # 点的那一下先把自己藏起来：只要她窗口盖住按钮，真实鼠标点击就会被她的窗口吃掉
        # （表现成「被点了」+ 播个傲娇生气，按钮纹丝不动）。藏一下只有 100 多毫秒，看不出来。
        was_visible = self.isVisible()
        if was_visible and label not in ("__type__", "__key__"):
            self.hide()
        ok = False
        covered = []      # 点之前临时变穿透的自家窗口（气泡 / 聊天窗），点完恢复
        try:
            import screen_clicker as sc
            if label == "__type__":
                ok = sc.type_text(getattr(self, "_pending_type", ""))
                label = "打字"
            elif label == "__key__":
                ok = sc.hotkey(getattr(self, "_pending_keys", []))
                label = "按键"
            else:
                # 目标窗口不在前台就先拎上来：第一下点击很可能只是「激活窗口」，落不到按钮上
                focused = True
                if not hwnd:
                    # 只给了坐标（diag / 手点）：补上窗口，不然不会切前台，
                    # 表现就是「鼠标移过去了、就是没点进去」（老大 2026-12-13 报的）。
                    # 顺序：这一点落在**游戏客户区**就认游戏（编辑器/聊天窗盖在上面也要先切游戏）；
                    # 不在游戏里才用「这一点底下的窗口」。
                    try:
                        gh = sc.find_game_window()
                        gr = sc.client_rect(gh) if gh else None
                        if gh and gr and gr[0] <= int(x) <= gr[2] and gr[1] <= int(y) <= gr[3]:
                            hwnd = int(gh)
                        else:
                            hwnd = sc.window_at_point(int(x), int(y)) or 0
                    except Exception:  # noqa: BLE001
                        hwnd = 0
                if hwnd and int(hwnd) != sc.foreground_hwnd():
                    focused = sc.focus_hwnd(int(hwnd))
                    if not focused or int(sc.foreground_hwnd() or 0) != int(hwnd):
                        # 2026-12-13 老大提醒：点之前一定要把游戏拉到前台，前台可能是别的窗口。
                        # 再按标题切一次（前台锁/被抢走时这条常有用），还不行就明说。
                        try:
                            t = sc.window_title(int(hwnd)) or ""
                            if t:
                                sc.focus_window(t)
                        except Exception:  # noqa: BLE001
                            pass
                        time.sleep(0.2)
                        focused = int(sc.foreground_hwnd() or 0) == int(hwnd)
                    if not focused:
                        print("[click] 游戏没切到前台（现在前台=%#x），还是点一下试试"
                              % int(sc.foreground_hwnd() or 0), flush=True)
                # 气泡/聊天窗要是正好盖住这一点，先让它们对鼠标透明——不然点击落在自己身上，
                # 看着她「点了一下」，按钮纹丝不动（这次排查里最阴的一条）
                for w in (getattr(self, "bubble", None), getattr(self, "chat", None)):
                    if w is not None and w.isVisible() and w.frameGeometry().contains(int(x), int(y)):
                        self._set_one_through(w, True)
                        covered.append(w)
                # 被挡着 / 前台锁死拎不上来：先让控件自己执行（UIA Invoke，精确一下）；
                # 控件不支持 Invoke 再退回真鼠标点——窗口没激活时第一下会被系统拿去激活，
                # 所以窗口还在就补一下（不然「看着她点了、按钮没动」）
                # 游戏窗口：PostMessage 那条路实测绝区零也不收（2026-11-24 验过），
                # 所以还是走真鼠标；真要投消息的地方用 sc.post_click 显式调
                if invoke or (hwnd and not focused):
                    ok = sc.invoke_by_name(int(hwnd or 0), label)
                    if not ok:
                        ok = sc.click_at(x, y, expect_hwnd=int(hwnd or 0))
                        if hwnd and sc.is_window(int(hwnd)):
                            time.sleep(0.12)
                            ok = sc.click_at(x, y, expect_hwnd=int(hwnd)) or ok
                else:
                    ok = sc.click_at(x, y, expect_hwnd=int(hwnd or 0))
        except Exception as exc:  # noqa: BLE001
            print("[click] err %s" % exc, flush=True)
            ok = False
        finally:
            self.end_task("click")
            for w in covered:
                self._set_one_through(w, False)
        if was_visible and not self.isVisible():
            self.show()
            self._raise_stack()
        msg = ("点到了：" + label) if ok else ("没点到：" + label)
        print("[click] 结果 %s @(%d,%d)" % (msg, int(x), int(y)), flush=True)
        # 成了就开心跃动，砸了就害羞惊讶（都是固定动作，老大要的）。
        # 如果刚才播的是「点左边/点右边」的伸手动作：先让它把手收回去/播完，再播结果反应，
        # 别把「伸手点一下」砍半截（2026-12-15 晚）
        try:
            react = ("开心跃动" if ok else "害羞惊讶")
            wait_ms = 0
            if self.current == "point" and self.frames:
                ce = int(self._clip_end or len(self.frames))
                remain = max(0, ce - int(self.frame_idx or 0))
                wait_ms = int(remain * 1000 / 24.0)
            if wait_ms > 0:
                QTimer.singleShot(wait_ms, lambda _r=react: self.play("click", variant=_r, once=True))
            else:
                self.play("click", variant=react, once=True)
        except Exception:  # noqa: BLE001
            pass
        # 结果交给网关：它会叫模型用自己的话说一句（气泡+语音都由那边出），顺便记进她的记忆
        report = bool(getattr(self, "_click_report", True))
        self._click_report = True
        if report:
            self._speak_result(msg)
        # 场景卡等着「点完了」再走下一步
        cb = getattr(self, "_click_cb", None)
        if cb:
            self._click_cb = None
            try:
                cb()
            except Exception:  # noqa: BLE001
                pass

    def _on_say_result(self, line: str) -> None:
        """主线程：把结果气泡弹出来，再用她的声音念一句。"""
        line = str(line or "").strip()
        if not line:
            return
        try:
            self.say(line, priority=1, immediate=True)
        except Exception as exc:  # noqa: BLE001
            print("[say] 结果气泡失败：%s" % exc, flush=True)
        try:
            self._speak_result(line)
        except Exception as exc:  # noqa: BLE001
            print("[say] 结果发声失败：%s" % exc, flush=True)

    def say_result(self, fact: str, fallback: str = "") -> None:
        """场景卡做完了：先把事实交给网关，让**模型**说成一句短的，再弹气泡 + 出声。

        老大 2026-11-25 03:2x：结果也交给模型说，别用死板的固定台词。
        拿不到模型的话就退回原话（不能让老大干等）。
        `fallback`：给「原话是给模型看的指令、不能直接念」的场合用（2026-11-29 桌面新文件）。
        """
        fact = str(fact or "").strip()
        if not fact:
            return

        def _work() -> None:
            line = ""
            try:
                req = urllib.request.Request(
                    GATEWAY_URL + "/game_result",
                    data=json.dumps({"text": fact}, ensure_ascii=False).encode("utf-8"),
                    headers={"Content-Type": "application/json"})
                data = json.loads(urllib.request.urlopen(req, timeout=8).read().decode("utf-8", "replace"))
                line = str((data or {}).get("text") or "").strip()
            except Exception as exc:  # noqa: BLE001
                print("[say] 结果改写失败：%s" % exc, flush=True)
            line = line or str(fallback or "").strip() or fact
            # ⚠ 这里是**后台线程**：不能直接碰 Qt 控件（会让整个桌宠卡死）。
            # 用信号丢回主线程，由 _on_say_result 去弹气泡 + 念。
            try:
                self.sig_say_result.emit(line)
            except Exception:  # noqa: BLE001
                pass

        threading.Thread(target=_work, daemon=True).start()

    def say_about(self, fact: str, fallback: str = "") -> None:
        """让她**看着内容**说一两句（2026-11-29 老大要的「根据文档/链接内容回复」）。

        走网关的 `/v1/chat/completions` + `no_context`：那边会带上她的人格提示词，
        所以回来的就是她的口气；`no_speak` 让网关别自己念，气泡和声音都由桌宠这边做。
        """
        fact = str(fact or "").strip()
        if not fact:
            return

        def _ask_once(prompt: str) -> str:
            try:
                body = json.dumps({
                    "model": "deepseek-flash", "stream": False, "no_context": True,
                    "no_speak": True, "no_command": True,
                    "max_tokens": 320, "temperature": 0.75,
                    "messages": [{"role": "system", "content": _load_persona() or ""},
                                 {"role": "user", "content": prompt}],
                }, ensure_ascii=False).encode("utf-8")
                req = urllib.request.Request(
                    GATEWAY_URL + "/v1/chat/completions", data=body,
                    headers={"Content-Type": "application/json"})
                data = json.loads(urllib.request.urlopen(req, timeout=30).read()
                                  .decode("utf-8", "replace"))
                return str(((data.get("choices") or [{}])[0].get("message") or {})
                           .get("content") or "").strip()
            except Exception as exc:  # noqa: BLE001
                print("[say] 看着内容说话失败：%s" % exc, flush=True)
                return ""

        def _looks_cut(s: str) -> bool:
            """半截话：太短、或结尾是逗号/冒号/破折号，或没句末标点又不够长。"""
            s = s.strip().strip("“”\"'")
            if len(s) < 8:
                return True
            if s[-1] in "：:，,、—-":
                return True
            return len(s) < 24 and s[-1] not in "。！？!?～~…）)」”"

        def _work() -> None:
            line = _ask_once(fact)
            if line:
                print("[say] 内容回复原文：%r" % line[:80], flush=True)
            if _looks_cut(line):
                # 模型偶尔只吐个开头（「装修报价单：」「想问这合同能不能签吧——退租」），
                # 补一句要求重来一次；还不行就退回 fallback，别让半截话挂在气泡上。
                again = _ask_once(fact + "\n（上一句被截断了。这次只说**一句完整的话**，"
                                         "30 字以内，句号结尾。）")
                if again and not _looks_cut(again):
                    print("[say] 重说一次：%r" % again[:80], flush=True)
                    line = again
                else:
                    line = ""
            line = line or str(fallback or "").strip() or fact
            try:
                self.sig_say_result.emit(line)
            except Exception:  # noqa: BLE001
                pass

        threading.Thread(target=_work, daemon=True, name="pet-say-about").start()

    def speak_result(self, text: str) -> None:
        """给场景卡用的公开入口：让网关用她的声音念一句。"""
        self._speak_result(text)

    def _speak_result(self, text: str) -> None:
        """让网关用她的声音说一句结果（气泡之外再出声，老大要的「做完告诉我一声」）。"""
        def _work() -> None:
            try:
                req = urllib.request.Request(
                    GATEWAY_URL + "/say",
                    # 2027-01-01：这里只负责出声，bubble=False 让网关别再回灌一条气泡
                    # （气泡由调用方 self.say 已经弹过；喂饭/抚摸台词带动作括号，
                    #  网关清洗后的回声文本和原句不同，旧去重匹配不上，会多弹一次）。
                    data=json.dumps({"text": text, "bubble": False},
                                    ensure_ascii=False).encode("utf-8"),
                    headers={"Content-Type": "application/json"})
                urllib.request.urlopen(req, timeout=6).read()
            except Exception as exc:  # noqa: BLE001
                print("[say] 语音回话失败：%s" % exc, flush=True)

        threading.Thread(target=_work, daemon=True).start()

    # ---------------- 开程序（不跑过去，直接开） ----------------
    def _open_app(self, name: str) -> None:
        # 先说后开以前有个坑：`say()` 会**堵着主线程**（一条气泡十几秒），
        # 后台线程要等 say 返回才启动——用她自己的 {"open": "重启.bat"} 重启时，
        # 就等于「先站那儿说 15 秒再动手」，外面等 20 秒看不见动静就以为失败了
        # （2026-11-24 真机踩到）。所以先起线程，再慢慢说。

        def _work() -> None:
            try:
                import screen_clicker as sc
                ok, info = sc.open_app(name)
                print("[open] %s -> %s (%s)" % (name, ok, info), flush=True)
            except Exception as exc:  # noqa: BLE001
                ok = False
                print("[open] %s 失败：%s" % (name, exc), flush=True)
            self.sig_open_done.emit(str(name), bool(ok))

        threading.Thread(target=_work, daemon=True).start()
        self.say("这就去开%s。" % name, priority=1)

    def _click_by_text(self, text: str, keys=None, quiet: bool = False) -> None:
        """按文字找按钮再点。

        quiet=True 时不说「这就去」——网关直连那条线已经用固定台词应过一声了，
        再说一遍就重复。

        找的顺序（2026-11-24 加固，老大报的「看不见 / 不去点」）：
        1. UIA 控件树：前台窗 → 对话框 → 其它窗，逐个确认「那一点真的归这扇窗」；
        2. OCR 放大 2 倍，只在**前台窗口那块**里认（快、准，不会被聊天里的字骗到）；
        3. 还不行再整屏 OCR 放大 2 倍（窗口找不到 / 自绘界面）。
        """
        if not quiet:
            self.say("这就去点%s。" % text, priority=1)

        # 2026-12-12 修：这里原来写的是 `label or text`——`label` 在本函数里压根没定义，
        # 每点一次就 NameError（cmd_err.log 里 04:16 那条），「点XX」整条链路直接废掉
        self.begin_task("click", "去点 %s" % text)

        def _work() -> None:
            import screen_clicker as sc
            hit = None
            want = sc.normalize_label(text)
            t0 = time.time()
            # 2026-11-24：游戏里的按钮是画在画布上的，UIA 根本找不到——以前还硬等它 2.5 秒，
            # 老大看到的就是「说完半天才动」。前台是游戏就直接跳到 OCR，省下这 2.5 秒。
            is_game = False
            try:
                fg = sc.foreground_hwnd()
                title = next((t for h, t, _r, _m in sc.list_windows() if h == fg), "")
                is_game = bool(sc._is_game_title(title))
            except Exception:  # noqa: BLE001
                is_game = False
            try:
                # allow_focus：她真要动手，按钮被别的窗口压着就把那扇窗拎到前面来点
                if not is_game:
                    hit = sc.find_target_ex(want, timeout=2.5, allow_focus=True)
                    if hit:
                        hit["by"] = "uia"
                    print("[click_text] UIA %r -> %s (%.2fs)" % (
                        want, hit, time.time() - t0), flush=True)
                else:
                    print("[click_text] 前台是游戏，跳过 UIA，直接 OCR：%r" % want, flush=True)
                if not hit and not is_game:
                    # 拎不上来（前台锁定）也认：点的时候改用控件自己的 Invoke，
                    # 窗口被盖着照样按得下去（MessageBox 常躲别的窗口后头）
                    hit = sc.find_target_ex(want, timeout=1.2, allow_covered=True)
                    if hit:
                        hit["by"] = "uia-covered"
                        hit["covered"] = True
                        print("[click_text] 被挡着，改用 Invoke：%r -> %s" % (
                            want, hit), flush=True)
                if not hit:
                    # OCR 只看「该看的那块」：有对话框就看对话框，没有就看前台窗口。
                    # 对话框要是躲在别的窗口后面，先拎上来——不然 OCR 拍到的全是挡着的那个窗
                    dlg = sc.find_dialog()
                    if dlg and dlg != sc.foreground_hwnd():
                        sc.focus_hwnd(dlg)
                        time.sleep(0.15)
                    region = sc.click_target_region()
                    got = sc.ocr_find_proc(want, region=region, scale=2)
                    print("[click_text] OCR(窗口) %r -> %s (%.2fs)" % (
                        want, got, time.time() - t0), flush=True)
                    if got:
                        owner = sc.point_owner(int(got[0]), int(got[1]))[0]
                        dlg = sc.find_dialog()
                        # 被别的程序挡着就别点；被**她自己的窗**挡着没关系，点之前会收起来
                        if dlg or sc.window_pid(owner) != os.getpid():
                            hit = {"x": int(got[0]), "y": int(got[1]), "name": got[2],
                                   "hwnd": dlg or owner, "by": "ocr-win"}
                    if not hit and region:
                        # 2 倍还认不出：小字/细字体在 2 倍下会糊，3 倍常常就认出来了
                        got = sc.ocr_find_proc(want, region=region, scale=3)
                        print("[click_text] OCR(3倍) %r -> %s" % (want, got), flush=True)
                        if got:
                            owner = sc.point_owner(int(got[0]), int(got[1]))[0]
                            dlg = sc.find_dialog()
                            if dlg or sc.window_pid(owner) != os.getpid():
                                hit = {"x": int(got[0]), "y": int(got[1]), "name": got[2],
                                       "hwnd": dlg or owner, "by": "ocr-win3"}
                if not hit:
                    got = sc.ocr_find_proc(want, scale=2)
                    print("[click_text] OCR(整屏) %r -> %s (%.2fs)" % (
                        want, got, time.time() - t0), flush=True)
                    if got:
                        owner = sc.point_owner(int(got[0]), int(got[1]))[0]
                        if sc.window_pid(owner) != os.getpid():   # 别把自己气泡里的字当按钮
                            hit = {"x": int(got[0]), "y": int(got[1]), "name": got[2],
                                   "hwnd": owner, "by": "ocr"}
            except Exception as exc:  # noqa: BLE001
                print("[click_text] 找 %s 出错：%s" % (text, exc), flush=True)
            self.sig_click_text.emit(str(text), hit, keys)

        threading.Thread(target=_work, daemon=True).start()

    def _on_click_text(self, text: str, hit, keys) -> None:
        if hit:
            try:
                if LIFE_MEMORY is not None:
                    by = str(hit.get("by") or "") if isinstance(hit, dict) else ""
                    LIFE_MEMORY.record_activity(
                        "click", "帮老大点了「%s」" % text, detail=("识别方式：" + by) if by else "",
                        channel="pet", source="self", importance=0.62, refs={"label": str(text)})
            except Exception:  # noqa: BLE001
                pass
            if isinstance(hit, dict):
                self._click_screen(int(hit.get("x", 0)), int(hit.get("y", 0)), text,
                                   announce=False, hwnd=int(hit.get("hwnd") or 0),
                                   found_by=str(hit.get("by") or ""),
                                   invoke=bool(hit.get("covered")))
            else:   # 老格式 (x, y, name)
                self._click_screen(int(hit[0]), int(hit[1]), text, announce=False)
            return
        try:
            import screen_clicker as sc
            norm = sc.normalize_label(text)
            # 取消类：UIA/OCR 都瞎了，Esc 在对话框里永远等于「取消」。
            # 但 Esc 是发给**当前焦点**的——对话框拎不到前台就别按，不然会按到别的窗口上
            # （2026-11-24 实测：MessageBox 躲在 Edge 后面，Esc 全打到浏览器里了）。
            if norm in ("取消", "关闭", "否", "放弃", "返回") and sc.looks_like_dialog():
                dlg = sc.find_dialog()
                if dlg and sc.focus_hwnd(dlg):
                    print("[click_text] 兜底：Esc 取消（对话框=%#x）" % dlg, flush=True)
                    try:
                        if LIFE_MEMORY is not None:
                            LIFE_MEMORY.record_activity(
                                "click", "没认出「%s」，用 Esc 取消了对话框" % text,
                                channel="pet", source="self", importance=0.5, refs={"label": str(text)})
                    except Exception:  # noqa: BLE001
                        pass
                    self.say("屏幕上没认出来，我用 Esc 取消。", priority=1)

                    def _esc() -> None:
                        sc.hotkey(["esc"])

                    QTimer.singleShot(150, _esc)
                    return
        except Exception as exc:  # noqa: BLE001
            print("[click_text] 兜底失败：%s" % exc, flush=True)
        if keys:
            try:
                if LIFE_MEMORY is not None:
                    LIFE_MEMORY.record_activity(
                        "click", "没找着「%s」，改用快捷键" % text, channel="pet",
                        source="self", importance=0.5, refs={"label": str(text)})
            except Exception:  # noqa: BLE001
                pass
            self.say("屏幕上没找着「%s」，我用快捷键。" % text, priority=1)
            self._key_before_click(list(keys))
            return
        try:
            if LIFE_MEMORY is not None:
                LIFE_MEMORY.record_activity(
                    "click", "没找着「%s」这个按钮" % text, channel="pet",
                    source="self", importance=0.5, refs={"label": str(text)})
        except Exception:  # noqa: BLE001
            pass
        self.say("没找着「%s」这个按钮。" % text, priority=1)
        self._speak_result("没找着%s这个按钮" % text)

    def _on_open_done(self, name: str, ok: bool) -> None:
        msg = ("开好了：" + name) if ok else ("没开成：" + name)
        try:
            if LIFE_MEMORY is not None:
                LIFE_MEMORY.record_activity(
                    "open", ("打开了程序：%s" % name) if ok else ("没开成程序：%s" % name),
                    channel="pet", source="self", importance=0.55, refs={"name": str(name), "ok": bool(ok)})
        except Exception:  # noqa: BLE001
            pass
        self.say(msg, priority=1)
        self._speak_result(msg)

    def _walk_once(self, direction: int) -> None:
        """走一小步：只播一段走动动画，不设目标，播完就停。"""
        variants = self.actions.get("move") or []
        if not variants or not direction:
            return
        if self._probe_active():
            self._exit_probe()   # 挂探头姿态被平移出去会很难看，先拉直
        self._goal_x = None
        self._goal_y = None
        self._goal_dir = 0
        name = self._weighted_pick([n for n, _ in variants]) or variants[0][0]
        self._walk_name = name
        self._walk_start_x = self.x()
        self._walk_start_y = self.y()
        plan = MOVE_STRIDES.get(name) or {}
        self._walk_stride = float(plan.get("stride") or 200) * (self.W / 640.0)
        self._walk_dir = direction
        self._walk_intent = "random"
        self._facing = direction
        self.play("move", variant=name, once=True)

    def _walk(self) -> None:
        variants = self.actions.get("move") or []
        if not variants:
            return
        names = [n for n, _ in variants]
        if getattr(self, "_goal_x", None) is not None and "左转奔跑" in names:
            name = "左转奔跑"   # 有目标时用跑得最远那段，别拿踏步磨蹭
        else:
            name = self._weighted_pick([n for n, _ in variants]) or variants[0][0]
        self._walk_name = name
        self._walk_start_x = self.x()
        self._walk_start_y = self.y()
        plan = MOVE_STRIDES.get(name) or {}
        stride = float(plan.get("stride") or 200)
        # stride 是 640 宽素材上的像素，显示出来要按当前缩放换算
        self._walk_stride = stride * (self.W / 640.0)
        if getattr(self, "_goal_x", None) is not None:
            # stride 走的是 curve 的 0→1 段，曲线尾巴有平台，乘个系数把差距补回来
            # 有纵向目标时按直线距离算，免得「横着没多远、竖着差很多」走一半就停
            gy = getattr(self, "_goal_y", None)
            dist = abs(self._goal_x - self.x())
            if gy is not None:
                dist = math.hypot(self._goal_x - self.x(), gy - self.y())
            self._walk_stride = dist * 1.35
            self._walk_dir = 1 if self._goal_x > self.x() else -1
        else:
            goal_dir = getattr(self, "_goal_dir", 0)
            if goal_dir:
                self._walk_dir = goal_dir
            else:
                screen = QApplication.primaryScreen().geometry()
                self._walk_dir = 1 if (self.x() + self.W // 2) < screen.center().x() else -1
        self._facing = self._walk_dir   # 往右走就把画面水平镜像（素材只有朝左的）
        self.play("move", variant=name, once=True)

    def _walk_step(self) -> None:
        screen = QApplication.primaryScreen().geometry()
        vx0, _vy0, vx1, _vy1 = self._current_vb()
        # 按官方 curve 走：转身/摔倒那几帧 curve 是平的，人就不动；跑起来才推进
        curve = (MOVE_STRIDES.get(getattr(self, "_walk_name", "")) or {}).get("curve") or []
        total = max(1, len(self.frames))
        idx = max(0, min(total - 1, self.frame_idx))
        if curve:
            ratio = float(curve[idx]) if idx < len(curve) else float(curve[-1])
        else:
            ratio = idx / float(total)
        x = self._walk_start_x + self._walk_dir * self._walk_stride * ratio
        # 纵向目标：跟着同一段动画的 ratio 斜着挪过去（老大要的「不是只会横着跑」）。
        # 素材没有上下走的动画，按 ratio 插值看起来就是「斜着跑过去」，比瞬移自然。
        gy = getattr(self, "_goal_y", None)
        y_now = self.y()
        if gy is not None:
            y_now = int(round(self._walk_start_y + (gy - self._walk_start_y) * min(1.0, ratio)))
        # 边界用固定余量（她站在窗口中间那块），不跟着当前动作的宽窄飘
        lo, hi = screen.left() - 120, screen.right() - self.W + 120
        goal = getattr(self, "_goal_x", None)
        if goal is not None and ((self._walk_dir > 0 and x >= goal) or (self._walk_dir < 0 and x <= goal)):
            self.move(int(goal), int(gy) if gy is not None else y_now)
            self._goal_x = None
            self._goal_y = None
            self._walk_dir = 0
            self._goal_dir = 0
            # 跑到就收：这段「左转奔跑」后半截是摔倒，让她站着别演出来
            self.play("idle")
            if getattr(self, "_click_target", None):
                QTimer.singleShot(120, self._do_click)
            elif getattr(self, "_walk_intent", "") == "look":
                # 2026-12-15 晚：跑到桌面新东西旁边了 → 看一眼再说
                self._walk_intent = ""
                QTimer.singleShot(120, self._desk_arrived)
            elif getattr(self, "_sv_anim_queue", None):
                QTimer.singleShot(150, self._next_sv_anim)
            elif getattr(self, "_probe_on_arrive", True):
                QTimer.singleShot(80, self._settle_edge)
            return
        # 只有「正朝那边走」才判撞边：从边上起步往反方向走，不能一抬脚就被按回去
        hit_edge = (self._walk_dir < 0 and x <= lo) or (self._walk_dir > 0 and x >= hi)
        if hit_edge:
            self.move(int(max(lo, min(x, hi))), y_now)
            self._walk_dir = 0
            self._goal_dir = 0
            remain = max(0.0, (len(self.frames) - self.frame_idx) / 24.0)
            if getattr(self, "_walk_intent", "") == "goto" and getattr(self, "_probe_on_arrive", True):
                # 「老大让她去边上」才扒边探头；自己溜达到边就站住
                QTimer.singleShot(int(remain * 1000) + 80, self._settle_edge)
            return
        self.move(int(x), y_now)
        if not getattr(self, "_walk_dbg", False):
            self._walk_dbg = True
            print("[walk] name=%s stride=%.1f dir=%s ratio=%.3f x=%.1f start=%.1f"
                  % (getattr(self, "_walk_name", "?"), getattr(self, "_walk_stride", 0),
                     self._walk_dir, ratio, x, getattr(self, "_walk_start_x", 0)), flush=True)
        if self.bubble.isVisible():
            self._follow_bubble()

    # ---------------- 鼠标悬停快捷条（2027-01-01） ----------------
    def _hover_get_bar(self):
        bar = getattr(self, "hoverbar", None)
        if bar is None:
            bar = HoverBar()
            bar.sig_action.connect(self._hover_action)
            self.hoverbar = bar
        return bar

    def _position_hoverbar(self) -> None:
        """放在她可见轮廓的正下方；下面放不下就放头顶上方，并夹回屏幕内。"""
        bar = getattr(self, "hoverbar", None)
        if bar is None:
            return
        try:
            vb = self._bubble_anchor_vb()
            cx = self.x() + (vb[0] + vb[2]) // 2
            cy = self.y() + (vb[1] + vb[3]) // 2
            scr = QApplication.screenAt(QPoint(cx, cy)) or QApplication.primaryScreen()
            geo = scr.availableGeometry() if scr is not None else QRect(0, 0, 1920, 1080)
            bx = cx - bar.width() // 2
            by = self.y() + vb[3] + 6
            if by + bar.height() > geo.bottom() - 4:
                by = self.y() + vb[1] - bar.height() - 6
            bx = max(geo.left() + 4, min(bx, geo.right() - bar.width() - 3))
            by = max(geo.top() + 4, min(by, geo.bottom() - bar.height() - 3))
            bar.move(int(bx), int(by))
        except Exception as exc:  # noqa: BLE001
            print("[hover] 定位失败：%s" % exc, flush=True)

    def _show_hoverbar(self) -> None:
        if not bool(getattr(self, "_hover_enabled", True)):
            return
        try:
            bar = self._hover_get_bar()
            bar.set_muted(bool(getattr(self, "_voice_muted", False)))
            self._position_hoverbar()
            bar.show()
            try:
                bar.raise_()
            except Exception:  # noqa: BLE001
                pass
            self._raise_stack()
            print("[hover] 快捷条显示（聊天/喂饭/摸摸/取物/静音）", flush=True)
        except Exception as exc:  # noqa: BLE001
            print("[hover] 显示失败：%s" % exc, flush=True)

    def _hide_hoverbar(self, reason: str = "") -> None:
        bar = getattr(self, "hoverbar", None)
        try:
            if bar is not None and bar.isVisible():
                bar.hide()
                if reason:
                    print("[hover] 快捷条隐藏（%s）" % reason, flush=True)
        except Exception:  # noqa: BLE001
            pass
        self._hover_since = 0.0
        self._hover_hide_since = 0.0

    def _set_hoverbar_enabled(self, on: bool) -> None:
        """右键菜单「悬停快捷条」开关：关掉就完全不再显示（不是只藏当前那一下）。"""
        self._hover_enabled = bool(on)
        if not self._hover_enabled:
            self._hover_suppress_until = 0.0
            self._hide_hoverbar("已关闭")
        try:
            self._save_state()
        except Exception as exc:  # noqa: BLE001
            print("[hover] 保存开关失败：%s" % exc, flush=True)
        print("[hover] 悬停快捷条=%s" % ("开" if self._hover_enabled else "关"), flush=True)

    def _hover_tick(self) -> None:
        """光标停在她（不透明像素）上 0.38s 出条；离开她/条 0.30s 收起。"""
        try:
            bar = getattr(self, "hoverbar", None)
            now = time.time()
            if not bool(getattr(self, "_hover_enabled", True)):
                self._hide_hoverbar("")
                return
            pos = QCursor.pos()
            # 鼠标已经在快捷条上（或正按住某个按钮）时绝不因为"左键按着"把它收掉，
            # 否则 mousePress 之后到 mouseRelease 之间的 70ms 巡检会把条藏了，
            # 点按钮就永远等不到松开事件。按住按钮拖动出条外才收。
            if bar is not None and bar.isVisible() and bar.frameGeometry().contains(pos):
                self._hover_hide_since = 0.0
                return
            _pressed = getattr(bar, "_pressed", -1) if bar is not None else -1
            if _pressed is not None and int(_pressed) >= 0:
                self._hover_hide_since = 0.0
                return
            blocked = (
                not self.isVisible()
                or getattr(self, "_exercise", False)
                or getattr(self, "_sing", None) is not None
                or getattr(self, "_fb_active", False)
                or getattr(self, "_drag_from", None) is not None
                or getattr(self, "_dnd_hold", False)
                or self._left_button_down(need_hold=0.0)
            )
            try:
                if QApplication.activePopupWidget() is not None:
                    blocked = True
            except Exception:  # noqa: BLE001
                pass
            ctx = getattr(self, "_ctx_menu", None)
            try:
                if ctx is not None and ctx.isVisible():
                    blocked = True
            except Exception:  # noqa: BLE001
                pass
            if blocked:
                self._hide_hoverbar("")
                return
            if now < float(getattr(self, "_hover_suppress_until", 0.0) or 0.0):
                self._hide_hoverbar("")
                return
            if self._hit_at(pos):
                self._hover_hide_since = 0.0
                if bar is not None and bar.isVisible():
                    return
                if not self._hover_since:
                    self._hover_since = now
                elif now - self._hover_since >= 0.38:
                    self._hover_since = 0.0
                    self._show_hoverbar()
                return
            self._hover_since = 0.0
            if bar is not None and bar.isVisible():
                if not self._hover_hide_since:
                    self._hover_hide_since = now
                elif now - self._hover_hide_since >= 0.30:
                    self._hide_hoverbar("光标离开")
        except Exception as exc:  # noqa: BLE001
            print("[hover] tick 异常：%s" % exc, flush=True)

    def _hover_action(self, action: str) -> None:
        """快捷条按钮（主线程）：动作做完收起条，并短暂冷却防止立刻又弹出来。"""
        print("[hover] 快捷条按钮：%s" % action, flush=True)
        self._hover_suppress_until = time.time() + 0.8
        self._hide_hoverbar("")
        try:
            if action == "chat":
                self.open_chat()
            elif action == "feed":
                self._feed_rice("hoverbar", kind_override="rice")
            elif action == "pat":
                self._hover_pat()
            elif action == "handover":
                self._show_recent_handover()
            elif action == "mute":
                self._toggle_voice_mute()
        except Exception as exc:  # noqa: BLE001
            print("[hover] 快捷条动作失败 %s：%s" % (action, exc), flush=True)

    def _hover_pat(self) -> None:
        """快捷条「摸摸」：不用拖手，直接在她头顶/脸颊找一块不透明像素摸一下。"""
        try:
            vb = self._bubble_anchor_vb()
            x0, y0, x1, y1 = (float(v) for v in vb)
            cands = ((0.50, 0.16), (0.50, 0.22), (0.46, 0.26), (0.54, 0.26),
                     (0.50, 0.32), (0.50, 0.42))
            for fx, fy in cands:
                pt = QPoint(int(round(x0 + (x1 - x0) * fx)),
                            int(round(y0 + (y1 - y0) * fy)))
                try:
                    if self._petting_pixel_visible(pt.x(), pt.y()):
                        self._petting_drop(pt)
                        return
                except Exception:  # noqa: BLE001
                    continue
            self._petting_drop(QPoint(int(round((x0 + x1) / 2.0)),
                                      int(round(y0 + (y1 - y0) * 0.22))))
        except Exception as exc:  # noqa: BLE001
            print("[hover] 摸摸失败：%s" % exc, flush=True)

    def _toggle_voice_mute(self) -> None:
        """快捷条「静音」：让网关只弹气泡不念；再点一次恢复出声。"""
        want = not bool(getattr(self, "_voice_muted", False))
        ok = False
        try:
            req = urllib.request.Request(
                GATEWAY_URL + "/mute",
                data=json.dumps({"muted": want}).encode("utf-8"),
                headers={"Content-Type": "application/json"})
            raw = urllib.request.urlopen(req, timeout=2.5).read()
            res = json.loads(raw.decode("utf-8", "replace"))
            ok = bool(res.get("ok")) and bool(res.get("muted")) == want
        except Exception as exc:  # noqa: BLE001
            print("[mute] 网关静音切换失败：%s" % exc, flush=True)
        if not ok:
            self.say("网关没应声，静音没切换成功。", priority=1, immediate=True)
            return
        self._voice_muted = want
        bar = getattr(self, "hoverbar", None)
        if bar is not None:
            bar.set_muted(want)
        print("[mute] 语音静音=%s（%s）"
              % (want, "只弹气泡不念" if want else "恢复出声"), flush=True)
        msg = "好，本鲸鱼娘先不出声了。" if want else "好啦，本鲸鱼娘又开口啦。"
        self.say(msg, priority=1, immediate=True)
        if not want:
            try:
                self._speak_result(msg)
            except Exception:  # noqa: BLE001
                pass

    # ---------------- 陪跑锻炼（2026-12-16） ----------------
    def _right_button_down(self) -> bool:
        try:
            return bool(_ctypes.windll.user32.GetAsyncKeyState(0x02) & 0x8000)
        except Exception:  # noqa: BLE001
            return False

    def _exercise_check_rclick(self) -> bool:
        """右键双击（两次右键按下间隔 ≤ 系统双击时间、位置几乎不动）→ 退出锻炼。"""
        down = self._right_button_down()
        now = time.time()
        if down and not self._ex_rbtn_down:
            pos = QCursor.pos()
            try:
                dbl = max(0.2, min(1.5, _ctypes.windll.user32.GetDoubleClickTime() / 1000.0))
            except Exception:  # noqa: BLE001
                dbl = 0.5
            if (self._ex_rclick_t and now - self._ex_rclick_t <= dbl
                    and (pos - self._ex_rclick_pos).manhattanLength() <= 14):
                self._ex_rclick_t = 0.0
                self._ex_rbtn_down = down
                return True
            self._ex_rclick_t = now
            self._ex_rclick_pos = pos
        self._ex_rbtn_down = down
        return False

    def _close_menu_popup(self) -> None:
        """锻炼里右键双击会先让下层窗口弹出右键菜单；退出后顺手按 Esc 关掉它。"""
        try:
            u = _ctypes.windll.user32
            if u.FindWindowW("#32768", None):
                u.keybd_event(0x1B, 0, 0, 0)
                u.keybd_event(0x1B, 0, 2, 0)
        except Exception:  # noqa: BLE001
            pass

    def _set_exercise(self, on: bool, reason: str = "menu") -> None:
        on = bool(on)
        if on == bool(getattr(self, "_exercise", False)):
            return
        if on:
            self._exercise_start()
        else:
            self._exercise_stop(reason)

    def _exercise_start(self) -> None:
        self._exercise = True
        self._ex_started_at = time.time()
        self._ex_distance = 0.0
        self._ex_last_t = 0.0
        self._ex_anim_kind = ""
        self._ex_bubble_t = 0.0
        self._ex_moving = False
        self._ex_vb = None
        self._ex_move_mode = "mouse"
        self._ex_last_cursor = QPoint(QCursor.pos())
        self._ex_rbtn_down = self._right_button_down()
        self._ex_rclick_t = 0.0
        self._ex_rclick_pos = QCursor.pos()
        # 清掉会抢动作/抢位置的旧状态
        try:
            self._clear_pet_drag()
        except Exception:  # noqa: BLE001
            pass
        try:
            self._stop_fling()
        except Exception:  # noqa: BLE001
            pass
        try:
            if self._probe_active():
                self._exit_probe()
        except Exception:  # noqa: BLE001
            pass
        self._click_target = None
        self._goal_x = None
        self._goal_y = None
        self._goal_dir = 0
        self._walk_dir = 0
        self._walk_intent = ""
        self._desk_cur = None
        self._desk_pending = []
        self._sv_anim_queue = []
        self._anim_hold = False
        self._talk_active = False
        self._facing = -1
        try:
            self._hide_hoverbar("")
        except Exception:  # noqa: BLE001
            pass
        if not self.isVisible():
            self.show()
            self._raise_stack()
        if self._ex_hud is None:
            self._ex_hud = ExerciseHUD()
        self._ex_hud.set_distance(0.0)
        self._ex_hud.show_at_top_right(QCursor.pos())
        # 2027-01-01：右上角「×」隐藏键（独立小窗，每轮锻炼重新显示提示）
        self._ex_hud_hidden = False
        if self._ex_hud_close is None:
            self._ex_hud_close = ExerciseHudClose(self._exercise_hide_hud)
        try:
            self._ex_hud_close.move(
                self._ex_hud.x() + self._ex_hud.width() - self._ex_hud_close.width() - 2,
                self._ex_hud.y() + 2)
            self._ex_hud_close.show()
            self._ex_hud_close.raise_()
            self._raise_stack()
        except Exception as exc:  # noqa: BLE001
            print("[exercise] 隐藏键显示失败：%s" % exc, flush=True)
        try:
            self._set_one_through(self._ex_hud, True)
        except Exception:  # noqa: BLE001
            pass
        try:
            self._set_one_through(self, True)
        except Exception:  # noqa: BLE001
            pass
        self.play("idle")
        smart_vb = self._current_vb()
        self._ex_vb = smart_vb
        self._exercise_timer.start(30)
        print("[exercise] 开始 光标(%d,%d) pos(%d,%d)"
              % (QCursor.pos().x(), QCursor.pos().y(), self.x(), self.y()), flush=True)
        try:
            if LIFE_MEMORY is not None:
                LIFE_MEMORY.record_activity(
                    "exercise", "开始陪老大锻炼", channel="pet", source="self",
                    importance=0.5)
        except Exception:  # noqa: BLE001
            pass
        self.say(EXERCISE_START_LINE, priority=1, immediate=True)
        self._speak_result(EXERCISE_START_LINE)

    def _exercise_stop(self, reason: str = "menu") -> None:
        if not self._exercise:
            return
        self._exercise = False
        self._exercise_timer.stop()
        self._ex_anim_kind = ""
        self._ex_moving = False
        self._ex_vb = None
        self._ex_last_t = 0.0
        self._ex_rclick_t = 0.0
        self._ex_move_mode = "mouse"
        self._ex_hud_hidden = False
        if self._ex_hud is not None:
            self._ex_hud.hide()
        if self._ex_hud_close is not None:
            self._ex_hud_close.hide()
        dist_m = self._ex_distance / EXERCISE_PX_PER_METER
        try:
            self.play("idle")
        except Exception:  # noqa: BLE001
            pass
        print("[exercise] 停止 reason=%s 距离=%.1fm 用时=%.0fs pos=(%d,%d)"
              % (reason, dist_m, max(0.0, time.time() - self._ex_started_at),
                 self.x(), self.y()), flush=True)
        msg = "锻炼结束～今天陪老大跑了 %.1f 米，晚饭要加一碗！" % dist_m
        try:
            if LIFE_MEMORY is not None:
                LIFE_MEMORY.record_activity(
                    "exercise", "陪老大锻炼结束：跑了 %.1f 米，用时 %.0f 秒" % (
                        dist_m, max(0.0, time.time() - self._ex_started_at)),
                    channel="pet", source="self", importance=0.5)
        except Exception:  # noqa: BLE001
            pass
        self.say(msg, priority=1, immediate=True)
        self._speak_result(msg)
        if reason == "rclick":
            QTimer.singleShot(180, self._close_menu_popup)

    def _exercise_hide_hud(self) -> None:
        """锻炼提示右上角「×」：本次锻炼里把提示和隐藏键一起收掉。"""
        self._ex_hud_hidden = True
        try:
            if self._ex_hud is not None:
                self._ex_hud.hide()
            if self._ex_hud_close is not None:
                self._ex_hud_close.hide()
        except Exception:  # noqa: BLE001
            pass
        print("[exercise] 点了隐藏键：右上角锻炼提示已隐藏", flush=True)

    def _exercise_tick(self) -> None:
        """30ms 定时只负责「右键双击退出」；移动放进 _tick 里跟动画/采集层同一拍。"""
        if not self._exercise:
            return
        if self._exercise_check_rclick():
            print("[exercise] 右键双击 → 退出", flush=True)
            self._set_exercise(False, reason="rclick")

    def _exercise_move_step(self) -> None:
        """陪跑移动：鼠标/键盘二选一动态切换，由 _tick（24fps）调用。

        2027-01-01 老大：WASD + 方向键也能指挥她走；同时按两个就是斜走；
        鼠标动了就跟鼠标（鼠标优先），鼠标不动按了键就按键盘，两个都动还是跟鼠标。
        """
        if not self._exercise:
            return
        try:
            pos = QCursor.pos()
            last_pos = getattr(self, "_ex_last_cursor", None)
            mouse_moved = bool(last_pos is not None and pos != last_pos)
            self._ex_last_cursor = QPoint(pos)
            kx, ky = self._exercise_keys()
            mode = exercise_pick_mode(
                str(getattr(self, "_ex_move_mode", "mouse") or "mouse"),
                mouse_moved, kx, ky)
            self._ex_move_mode = mode
            if mode == "keys":
                self._exercise_key_step(kx, ky)
                return
            scr = QApplication.screenAt(pos) or QApplication.primaryScreen()
            geo = scr.geometry() if scr is not None else QRect(0, 0, 1920, 1080)
            # 用起始时 idle 的可见轮廓，不随当前动画变（走路/待机 bbox 不一样，
            # 以前每次切换目标点都会跳几像素 → 贴脸时走路/停下抽搐）。2026-12-16 修。
            vb = getattr(self, "_ex_vb", None) or self._current_vb()
            vis_cx = (vb[0] + vb[2]) / 2.0
            # 目标窗口位置：可见中心对光标 x；可见顶端在光标下方 EXERCISE_OFFSET_Y
            tx = pos.x() - vis_cx
            ty = pos.y() + EXERCISE_OFFSET_Y - vb[1]
            tx = max(geo.left() - vb[0], min(tx, geo.right() - vb[2]))
            ty = max(geo.top() - vb[1], min(ty, geo.bottom() - vb[3]))
            dx = tx - self.x()
            dy = ty - self.y()
            dist = math.hypot(dx, dy)
            now = time.time()
            dt = (1.0 / float(FPS)) if not self._ex_last_t else max(0.010, min(0.080, now - self._ex_last_t))
            self._ex_last_t = now
            # 停/走回差：在动时 ≤45px 才停；停着时 >95px 才重新起步，别在边界来回抽
            moving = bool(getattr(self, "_ex_moving", False))
            if moving:
                if dist <= EXERCISE_STOP_DIST:
                    moving = False
            else:
                moving = dist > EXERCISE_START_DIST
            self._ex_moving = moving
            if not moving:
                if self._ex_anim_kind != "idle":
                    self._ex_anim_kind = "idle"
                    self._walk_dir = 0
                    if self.current != "idle":
                        self.play("idle")
                return
            if abs(dx) >= 6:
                self._facing = 1 if dx > 0 else -1
            # 越快越远：距离越远速度越快；远处播「跑」，靠近播「走路」
            speed = max(EXERCISE_SPEED_MIN,
                        min(EXERCISE_SPEED_MAX, dist * EXERCISE_SPEED_K))
            kind = self._ex_anim_kind
            if kind == "run":
                if dist < EXERCISE_RUN_OFF:
                    kind = "walk"
            elif kind == "walk":
                if dist > EXERCISE_RUN_ON:
                    kind = "run"
            else:
                kind = "run" if dist > EXERCISE_RUN_ON else "walk"
            step = min(dist, speed * dt)
            if step > 0:
                ox, oy = self.x(), self.y()
                nx = int(round(ox + dx / dist * step))
                ny = int(round(oy + dy / dist * step))
                if nx != ox or ny != oy:
                    self.move(nx, ny)
                    self._ex_distance += math.hypot(nx - ox, ny - oy)
                    if self._ex_hud is not None:
                        self._ex_hud.set_distance(self._ex_distance / EXERCISE_PX_PER_METER)
                    if self.bubble.isVisible() and now - self._ex_bubble_t >= 0.12:
                        self._ex_bubble_t = now
                        self._follow_bubble()
            if kind != self._ex_anim_kind or self.current != "move":
                self._ex_anim_kind = kind
                self._walk_dir = 0
                self._goal_x = None
                self._goal_y = None
                self._goal_dir = 0
                move_names = [n for n, _f in self.actions.get("move", [])]
                if kind == "run" and "左转奔跑" in move_names:
                    self.play("move", variant="左转奔跑", start=EXERCISE_RUN_START,
                              end=EXERCISE_RUN_END, loop=True)
                elif "螃蟹走路" in move_names:
                    # 2026-12-16 老大：走路用「螃蟹走路」中间的走路段；
                    # 取 152..167 这段自然循环（首尾帧几乎相同，差 2.5/255），
                    # 新做的「走路」素材站着不动，没走路。
                    self.play("move", variant="螃蟹走路", start=EXERCISE_WALK_START,
                              end=EXERCISE_WALK_END, loop=True)
                else:
                    self.play("move", variant="走路", once=False, loop=True)
        except Exception as exc:  # noqa: BLE001
            print("[exercise] move 异常：%s" % exc, flush=True)

    def _exercise_keys(self) -> tuple[int, int]:
        """读全局键盘：只认 WASD/上下左右，其他键（Shift、空格、字母等）一概不认。"""
        try:
            u = ctypes.WinDLL("user32", use_last_error=True)
            u.GetAsyncKeyState.argtypes = [ctypes.c_int]
            u.GetAsyncKeyState.restype = ctypes.c_short
        except Exception as exc:  # noqa: BLE001
            print("[exercise] 键盘读取失败：%s" % exc, flush=True)
            return 0, 0
        held = []
        for vk, _kx, _ky in EXERCISE_KEYS:
            try:
                if u.GetAsyncKeyState(vk) & 0x8000:
                    held.append(vk)
            except Exception:  # noqa: BLE001
                pass
        return exercise_keys_direction(held)

    def _exercise_key_step(self, kx: int, ky: int) -> None:
        """键盘控制：按方向向量走（斜走已归一化，速度不翻倍），到屏幕边夹住。"""
        try:
            now = time.time()
            dt = (1.0 / float(FPS)) if not self._ex_last_t else max(
                0.010, min(0.080, now - self._ex_last_t))
            self._ex_last_t = now
            if not (kx or ky):
                # 键盘松开了：停住、回待机；鼠标再动会立刻切回鼠标模式。
                self._ex_moving = False
                if self._ex_anim_kind != "idle":
                    self._ex_anim_kind = "idle"
                    self._walk_dir = 0
                    if self.current != "idle":
                        self.play("idle")
                return
            vb = getattr(self, "_ex_vb", None) or self._current_vb()
            cxp, cyp = self.x() + self.width() // 2, self.y() + self.height() // 2
            scr = QApplication.screenAt(QPoint(cxp, cyp)) or QApplication.primaryScreen()
            geo = scr.geometry() if scr is not None else QRect(0, 0, 1920, 1080)
            norm = math.hypot(kx, ky) or 1.0
            step = EXERCISE_KEY_SPEED * dt
            ox, oy = self.x(), self.y()
            minx, maxx = int(geo.left() - vb[0]), int(geo.right() - vb[2])
            miny, maxy = int(geo.top() - vb[1]), int(geo.bottom() - vb[3])
            nx = max(minx, min(maxx, int(round(ox + kx / norm * step))))
            ny = max(miny, min(maxy, int(round(oy + ky / norm * step))))
            self._ex_moving = True
            if kx > 0:
                self._facing = 1
            elif kx < 0:
                self._facing = -1
            if nx != ox or ny != oy:
                self.move(nx, ny)
                self._ex_distance += math.hypot(nx - ox, ny - oy)
                if self._ex_hud is not None:
                    self._ex_hud.set_distance(self._ex_distance / EXERCISE_PX_PER_METER)
                if self.bubble.isVisible() and now - self._ex_bubble_t >= 0.12:
                    self._ex_bubble_t = now
                    self._follow_bubble()
            kind = "run" if EXERCISE_KEY_SPEED >= EXERCISE_KEY_RUN_SPEED else "walk"
            if kind != self._ex_anim_kind or self.current != "move":
                self._ex_anim_kind = kind
                self._walk_dir = 0
                self._goal_x = None
                self._goal_y = None
                self._goal_dir = 0
                move_names = [nm for nm, _f in self.actions.get("move", [])]
                if kind == "run" and "左转奔跑" in move_names:
                    self.play("move", variant="左转奔跑", start=EXERCISE_RUN_START,
                              end=EXERCISE_RUN_END, loop=True)
                elif "螃蟹走路" in move_names:
                    self.play("move", variant="螃蟹走路", start=EXERCISE_WALK_START,
                              end=EXERCISE_WALK_END, loop=True)
                else:
                    self.play("move", variant="走路", once=False, loop=True)
        except Exception as exc:  # noqa: BLE001
            print("[exercise] 键盘走异常：%s" % exc, flush=True)

    def _print_exercise_state(self) -> None:
        print("[exercise] state=%s 距离=%.1fm 用时=%.0fs pos=(%d,%d) cursor=(%d,%d) hud=%s mode=%s"
              % (self._exercise, self._ex_distance / EXERCISE_PX_PER_METER,
                 max(0.0, time.time() - self._ex_started_at) if self._exercise else 0.0,
                 self.x(), self.y(), QCursor.pos().x(), QCursor.pos().y(),
                 bool(self._ex_hud is not None and self._ex_hud.isVisible()),
                 getattr(self, "_ex_move_mode", "?")), flush=True)

    # ---------------- 尺寸 ----------------
    def _compute_bbox(self, _frame: Path) -> None:
        """可见轮廓取「所有动作的并集」：drag/move 的时候她跑得比 idle 更靠上、更靠左，
        只按待机帧算边界，拖起来就会顶出屏幕。"""
        if Image is None:
            return
        lo_x = lo_y = 10 ** 9
        hi_x = hi_y = -1
        w = h = 640
        try:
            for act in ("idle", "drag", "move", "turn", "click"):
                for _name, frames in self.actions.get(act, [])[:3]:
                    for f in (frames[0], frames[len(frames) // 2], frames[-1]):
                        img = Image.open(f).convert("RGBA")
                        bb = img.getbbox()
                        if not bb:
                            continue
                        w, h = img.size
                        lo_x, lo_y = min(lo_x, bb[0]), min(lo_y, bb[1])
                        hi_x, hi_y = max(hi_x, bb[2]), max(hi_y, bb[3])
            if hi_x > lo_x:
                self._bbox_ratio = (lo_x / w, lo_y / h, hi_x / w, hi_y / h)
        except Exception:  # noqa: BLE001
            pass

    def _apply_scale(self) -> None:
        self.W = max(120, int(self.src_w * self.scale))
        self.H = max(80, int(self.src_h * self.scale))
        self.resize(self.W, self.H)
        self.label.setGeometry(0, 0, self.W, self.H)
        self._recompute_vb()
        self._hit_dirty()
        self._stage_sync()

    def _recompute_vb(self) -> None:
        r = self._bbox_ratio
        self.vb = (int(self.W * r[0]), int(self.H * r[1]),
                   int(self.W * r[2]), int(self.H * r[3]))
        # 气泡用的「常驻轮廓」单独留一份（idle 的），不随拖动/点击的临时姿势跳。
        rr = getattr(self, "_bubble_rest_ratio", None)
        if rr is not None:
            self._bubble_rest_vb = (int(self.W * rr[0]), int(self.H * rr[1]),
                                    int(self.W * rr[2]), int(self.H * rr[3]))

    def _bubble_anchor_vb(self) -> tuple[int, int, int, int]:
        """气泡锚点（窗口内逻辑坐标）。

        正常站立/拖动/走路：一直用 idle 的常驻可见框——否则一拖动，drag 动画会换
        `self.vb`（悬空帧顶比 idle 高 23px）且逐帧轮廓上下晃，气泡就跟着往上跳，
        松手后还悬在半空。贴边探头时：用当前旋转后的真实像素框（头确实在那边）。
        """
        if self._probe_active():
            return self._visible_local_vb()
        v = getattr(self, "_bubble_rest_vb", None)
        if v is None:
            return self._visible_local_vb()
        if getattr(self, "_facing", -1) > 0:
            return (self.W - v[2], v[1], self.W - v[0], v[3])
        return v

    def _current_vb(self) -> tuple[int, int, int, int]:
        """当前朝向下的可见轮廓。往右走时整帧镜像了，左右边界要跟着对调。"""
        v = self.vb
        if getattr(self, "_facing", -1) > 0:
            return (self.W - v[2], v[1], self.W - v[0], v[3])
        return v

    def _update_action_bbox(self, frames: list[Path]) -> None:
        """按当前动作重算可见轮廓：idle 用 idle 的，drag 用 drag 的——
        否则用并集钳制，待机时她就永远贴不到屏幕边（差 50 多像素）。"""
        if Image is None or not frames:
            return
        lo_x = lo_y = 10 ** 9
        hi_x = hi_y = -1
        w = h = 640
        try:
            for f in (frames[0], frames[len(frames) // 2], frames[-1]):
                img = Image.open(f).convert("RGBA")
                bb = img.getbbox()
                if not bb:
                    continue
                w, h = img.size
                lo_x, lo_y = min(lo_x, bb[0]), min(lo_y, bb[1])
                hi_x, hi_y = max(hi_x, bb[2]), max(hi_y, bb[3])
        except Exception:  # noqa: BLE001
            return
        if hi_x <= lo_x:
            return
        self._bbox_ratio = (lo_x / w, lo_y / h, hi_x / w, hi_y / h)
        self._recompute_vb()

    def set_scale(self, value: float) -> None:
        self.scale = max(0.35, min(1.6, round(float(value), 3)))
        self._apply_scale()
        self._save_state()

    # ---------------- 帧播放 ----------------
    def play(self, action: str, *, variant: str = "", once: bool = False,
             start: int = 0, end: int | None = None, loop: bool | None = None) -> None:
        variants = self.actions.get(action)
        if not variants:
            return
        if action != "move":
            self._walk_dir = 0
        chosen = variants[0]
        if variant:
            # 先按全名精确找：不然「走路」会先匹配到排序靠前的「螃蟹走路」（2026-12-16 发现自己踩的坑）
            for item in variants:
                if item[0] == variant:
                    chosen = item
                    break
            else:
                for item in variants:
                    if variant in item[0]:
                        chosen = item
                        break
        elif action in ("click", "random"):
            chosen = random.choice(variants)
        frames = chosen[1]
        n = len(frames)
        s = max(0, min(int(start or 0), max(0, n - 1)))
        e = n if end is None else max(s + 1, min(int(end), n))
        self.frames = frames
        self.frame_idx = s
        self.current = action
        self._cur_variant = chosen[0]
        try:
            h = getattr(self, "_anim_hist", None)
            if h is None:
                h = []
                self._anim_hist = h
            h.append(chosen[0])
            del h[:-60]
        except Exception:  # noqa: BLE001
            pass
        self.return_to_idle = once
        self._clip_start, self._clip_end = s, e
        self._clip_loop = (not once) if loop is None else bool(loop)
        self._update_action_bbox(frames[s:e])
        if action == "idle":
            # 记住常驻站姿的可见框（第一次 idle play 就会设）。气泡锚点专用，不跟临时动作变。
            self._bubble_rest_ratio = self._bbox_ratio
            self._bubble_rest_vb = self.vb
        # 换了动作 = 换姿势：点不点得到她的那块区域要重抠
        if hasattr(self, "_hit_cache"):
            self._hit_dirty()
        print("[anim] %s%s once=%s clip=%d..%d loop=%s" % (
            action, ("/" + chosen[0]) if variant or action != chosen[0] else "",
            once, s, e, self._clip_loop), flush=True)
        # 任何不是经 _start_sv_anim 起的播放都清掉「联动动作保护」（拖拽/点击/说话等用户动作优先）
        self._anim_hold = False
        # 换动作（含播完回 idle）就清掉「正在抚摸反应」标记；抚摸方法 play 后会重新置真。
        self._petting_anim_active = False
        # 换动作同样清掉「正在交付」标记；_play_handover_anim 播完会重新置真。
        self._handover_anim_active = False

    def _can_soft_action(self) -> bool:
        """存在感的小动作只在“闲着”时插：任务/拖动/探头/走路/点击/说话都不抢。"""
        if getattr(self, "_exercise", False):
            return False
        if getattr(self, "_sing", None):
            return False
        try:
            if getattr(self.tasks, "busy", False):
                return False
        except Exception:
            pass
        if self.is_busy_body():
            return False
        if self._talk_active or self._probe_active():
            return False
        if getattr(self, "_press_was_probe", False):
            return False
        if self._sv_anim_running():
            return False
        if self.current in ("click", "drag", "move", "turn", "point"):
            return False
        return True

    def _set_talk(self, on: bool, text: str = "") -> None:
        """TTS 出声时切「说话」动作（2026-12-15 晚：按说的内容挑动作，挑不到再碎碎念）。

        说完不立刻切走：让这一段动作自然播完再回 idle；期间存在感的小动作
        会被 `_talk_active` 挡住，不会把说话动作打断。
        """
        if getattr(self, "_exercise", False):
            return          # 锻炼中说话（开始/结束语音回灌）不抢跑步动作
        if on and getattr(self, "_sing", None) is not None:
            self._talk_active = True
            return          # 唱歌中不让说话配动作把「唱歌-清唱」切走
        if on:
            if self.is_busy_body():
                self._talk_active = True
                return          # 她正在演一段任务动作：只说"在说话"，不换动作
            if self._sv_anim_running():
                self._talk_active = True
                return          # 联动动作（读星念/写星念/点赞花笺/看屏幕…）正播着：只说在说话，不换动作
            if getattr(self.tasks, "busy", False) or self._probe_active():
                self._talk_active = False
                return
            # 2026-11-28 老大：「点完不该只开心一下就没」——她那 10 秒的
            # 「点击回应-开心跃动」正播着，TTS 一开始说话就切「碎碎念」把它一刀剁了。
            # 现在：她正在演庆祝/事件动作时只说"在说话"，**不换动作**，让它播完。
            if self.current in ("click", "events", "point") and self.frame_idx < (self._clip_end or 0):
                self._talk_active = True
                return
            self._talk_active = True
            said = str(text or "").strip() or str(getattr(self, "_last_say_text", "") or "").strip()
            got = None
            if said:
                try:
                    got = self._match_anim_for_text(said)
                except Exception:  # noqa: BLE001
                    got = None
            if got:
                act, name = got
                print("[talk] 说话配动作：%s/%s ← %s" % (act, name, said[:24]), flush=True)
                self.play(act, variant=name, once=True)
                return
            self.play("random", variant="碎碎念-对屏碎碎念",
                      start=0, end=None, loop=False, once=True)
            return
        # 说完了：不切动作，等它自己播完（_tick 收尾时会清 _talk_active）
        return

    def _tick(self) -> None:
        if not self.frames:
            return
        try:
            self._sing_tick()
        except Exception as exc:  # noqa: BLE001
            print("[sing] tick 外层 err：%s" % exc, flush=True)
        try:
            self._study_tick()
        except Exception as exc:  # noqa: BLE001
            print("[study] tick 外层 err：%s" % exc, flush=True)
        # 残留拖拽自愈：外部拖放可能让 mouseRelease 丢掉，`_drag_from` 还在的话
        # 鼠标一动她就被拖着跑（老大 2026-12-15 晚：拖完东西后移不开桌宠）
        if (getattr(self, "_drag_from", None) is not None
                and not (QApplication.mouseButtons() & Qt.LeftButton)):
            self._clear_pet_drag()
        # 探头动画：角度/露出比例每帧推进（缓存驱动的缓动，和素材 24fps 同步）
        if self._probe_active():
            self._tick_edge()
        # 探头姿态只准「东张西望」：别的动作（走路/摔倒/随机/点击）都不许插进来，
        # 否则朝向和角度就乱了
        if self._probe_active() and self.current != "turn" and "turn" in self.actions:
            self.play("turn")
        clip_end = self._clip_end or len(self.frames)
        if self.frame_idx >= clip_end:
            if self.return_to_idle:
                self._walk_dir = 0
                self._talk_active = False
                self.play("idle")
                if getattr(self, "_goal_x", None) is not None or getattr(self, "_goal_dir", 0):
                    # 还没到目标 / 还没走到边：接着下一段（中间不断）
                    QTimer.singleShot(120, self._walk)
                elif getattr(self, "_sv_anim_queue", None):
                    # 联动动作排着队：上一段播完了，接下一段（2026-12-15 晚）
                    QTimer.singleShot(150, self._next_sv_anim)
            elif self._clip_loop:
                self.frame_idx = self._clip_start
            else:
                self.frame_idx = self._clip_start
        # 2026-11-23 老大说「桌宠这么糊」：屏幕是 125% 缩放，窗口 460x259 是**逻辑**尺寸，
        # 实际要 575x324 个物理像素。以前只缩到 460x259，Qt 再按 1.25 插值放大一遍 →
        # 糊。现在直接缩到物理尺寸，再 setDevicePixelRatio，1:1 贴到屏幕上。
        dpr = float(self.devicePixelRatioF() or 1.0)
        pw = max(1, int(round(self.W * dpr)))
        ph = max(1, int(round(self.H * dpr)))
        path = self.frames[self.frame_idx]
        dim = str(getattr(self, "_cur_variant", "") or "") in getattr(self, "_aboutme_names", ())
        ckey = (str(path), pw, ph, dim)
        pix = self._pix_cache.get(ckey)
        if pix is None:
            # 2026-11-22：Qt 的 SmoothTransformation 是双线性，缩 28% 会软掉；
            # 用 Pillow 的 LANCZOS（单帧几毫秒，24fps 扛得住）。
            # 2026-11-25：结果缓存起来，同一帧只解码/缩放一次。
            pix = QPixmap(str(path))
            if pix.isNull():
                return
            if Image is not None:
                try:
                    img = Image.open(path).convert("RGBA")
                    if (img.width, img.height) != (pw, ph):
                        img = img.resize((pw, ph), Image.LANCZOS)
                    if dim:
                        # aboutme 素材压暗，和原版观感一致（alpha 不动）
                        r, g, b, a = img.split()
                        img = Image.merge("RGBA", (r.point(_ABOUTME_LUT), g.point(_ABOUTME_LUT),
                                                  b.point(_ABOUTME_LUT), a))
                    qimg = QImage(img.tobytes("raw", "RGBA"), pw, ph,
                                  QImage.Format_RGBA8888).copy()
                    pix = QPixmap.fromImage(qimg)
                except Exception:  # noqa: BLE001
                    pass
            else:
                pix = pix.scaled(pw, ph, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
            pix.setDevicePixelRatio(dpr)
            if len(self._pix_cache) > 120:
                self._pix_cache.clear()
            self._pix_cache[ckey] = pix
        if self.edge_angle:
            # 探头：先把窗口按旋转后的画布放大，再按露出比例贴边（见 _layout_probe）
            pix = pix.transformed(QTransform().rotate(self.edge_angle), Qt.SmoothTransformation)
            pix.setDevicePixelRatio(dpr)
        if getattr(self, "_facing", -1) > 0:
            # 素材只有朝左的：往右走时整帧水平镜像（原版 sprite.facing=right 就这么干）
            _t = QTransform()
            _t.translate(pix.width(), 0)
            _t.scale(-1, 1)
            pix = pix.transformed(_t)
            pix.setDevicePixelRatio(dpr)
        self.label.setPixmap(pix)
        if self._probe_active() and self.edge_angle:
            # 窗口/贴边用的是**逻辑**尺寸，不是 pixmap 的物理像素；
            # 注意要用旋转之后那张的尺寸（旋转会把画布撑到外接矩形）
            self._layout_probe(int(round(pix.width() / dpr)),
                               int(round(pix.height() / dpr)))
        self.frame_idx += 1
        # 跑步动作播到哪，人就走到哪；动画停了人自然停（current 变回 idle）
        if self.current == "move" and getattr(self, "_walk_dir", 0):
            self._walk_step()
        if not getattr(self, "_dbg", False):
            self._dbg = True
            print("[tick] frames=%d pix_null=%s W=%d H=%d visible=%s" % (
                len(self.frames), pix.isNull(), self.W, self.H, self.isVisible()), flush=True)
        if getattr(self, "_exercise", False):
            # 锻炼移动放在这里（跟动画同一拍），紧接着 _stage_sync 同步采集层：
            # 以前 30ms 定时器和采集层不同步 → 残影；24fps 一次最多走 37px → 不再糊
            self._exercise_move_step()
        try:
            self._room_activity_tick()
        except Exception:  # noqa: BLE001
            pass
        self._stage_sync()

    def _room_activity_tick(self) -> None:
        """每秒写 pet_activity.json：网关的「每日第一次房间时间」等真正空闲再叫她，不打断唱歌/学歌/说话。"""
        now = time.monotonic()
        if now < float(getattr(self, "_room_activity_next", 0.0) or 0.0):
            return
        self._room_activity_next = now + 1.0
        try:
            studying = False
            eng = getattr(self, "_study_engine", None)
            if eng is not None:
                try:
                    studying = eng.snapshot().get("status") == "running"
                except Exception:  # noqa: BLE001
                    pass
            singing = bool(getattr(self, "_sing", None))
            talk = bool(getattr(self, "_talk_active", False))
            exercise = bool(getattr(self, "_exercise", False))
            probe = bool(self._probe_active())
            busy_body = bool(self.is_busy_body())
            idle = (self.isVisible() and str(getattr(self, "current", "")) == "idle" and not singing and not studying
                    and not talk and not exercise and not probe and not busy_body and not self._sv_anim_running())
            tasks = []
            try:
                now_wall = time.time()
                with self._occ_lock:
                    for tok, (started, note, ttl) in list(self._occ.items()):
                        if now_wall - started <= ttl:
                            tasks.append({"token": str(tok), "note": str(note or tok),
                                          "age": round(now_wall - started, 1)})
            except Exception:  # noqa: BLE001
                tasks = []
            data = {"at": time.time(), "idle": bool(idle), "visible": bool(self.isVisible()),
                    "current": str(getattr(self, "current", "") or ""),
                    "current_label": str(getattr(self, "_cur_variant", "") or ""),
                    "singing": singing, "studying": studying,
                    "exercise": exercise, "talking": talk, "busy_body": busy_body,
                    "active_tasks": tasks}
            ROOM_ACTIVITY_FILE.parent.mkdir(parents=True, exist_ok=True)
            tmp = ROOM_ACTIVITY_FILE.with_name("pet_activity.tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, ROOM_ACTIVITY_FILE)
        except Exception:  # noqa: BLE001
            pass

    def _room_jot(self, text: str) -> None:
        """2026-12-23：把桌宠日常里有意思的小事顺手记进她房间的今日手账（不抢不刷屏，失败不影响主流程）。"""
        try:
            s = " ".join(str(text or "").split())
            if not s:
                return
            ROOM_HOME.mkdir(parents=True, exist_ok=True)
            with open(str(ROOM_JOURNAL), "a", encoding="utf-8") as f:
                f.write("%s %s\n" % (time.strftime("%H:%M"), s[:180]))
        except Exception:  # noqa: BLE001
            pass

    # ---------------- 交互 ----------------
    def _clear_pet_drag(self) -> None:
        """丢掉「正在拖她」的残留状态。

        2026-12-15 晚 老大：拖东西到她身上后，再动桌宠她也跟着被拖走/移不开——
        外部拖放进来时可能没收到 mouseRelease，`_drag_from` 一直留着，鼠标一动就拖她。
        （之前误把这段塞进了 Bubble 类，Pet 调不到它 → dragEnterEvent 抛异常被吞、拖放被拒，
        所以 🍚 一直显示禁止光标、拖不进去，2026-12-15 深夜移回来了。）
        """
        self._press_was_probe = False
        self._drag_from = None
        self._press_global = None
        try:
            self._stop_fling()
        except Exception:  # noqa: BLE001
            pass

    def _drop_proxy_pause(self, on: bool) -> None:
        """内部拖拽（饭碗/抚摸手）时让外部拖放代理暂时让开，别抢成 OLE 落点。"""
        try:
            p = Path(r"D:\app1\paopao_pet_gateway\drop_proxy.pause")
            if on:
                p.write_text(str(time.time()), encoding="utf-8")
            else:
                try:
                    p.unlink()
                except FileNotFoundError:
                    pass
        except OSError:
            pass

    def _feed_drag_begin(self) -> None:
        """从快速聊天饭碗按钮开始拖：先把桌宠窗口立刻变"实"（不穿透），
        保证 OLE 拖放一开始就把她当落点；按住期间 _through_tick 也不把她变回穿透。"""
        self._dnd_hold = True
        self._drop_proxy_pause(True)
        try:
            self._set_one_through(self, False)
        except Exception:  # noqa: BLE001
            pass

    def _feed_drag_end(self) -> None:
        self._dnd_hold = False
        self._drop_proxy_pause(False)

    def _pet_drag_begin(self) -> None:
        """从快速对话的 ✋ 开始拖：同样先让桌宠窗口变实，别再穿透漏掉落点。"""
        self._feed_drag_begin()

    def _pet_drag_end(self) -> None:
        self._feed_drag_end()

    def mousePressEvent(self, e) -> None:
        self._sing_touch()
        if e.button() == Qt.MiddleButton:
            # 中键 = 把最近收的东西拿出来（左键/右键的点击、拖动、菜单行为都不动）。
            e.accept()
            return
        if e.button() == Qt.LeftButton:
            self._stop_fling()
            # 探头姿态下先别动她：按下只是记录，真拖出去（移动超过阈值）才退出探头；
            # 点一下 = 拉直（原版就是这套，按下就缩回去会显得很跳）
            self._press_was_probe = self._probe_active()
            self._press_global = e.globalPosition().toPoint()
            self._drag_from = self._press_global - self.pos()
            self._trail = [(time.time(), self._press_global)]
            self._reset_drag_edge_dwell()

    def mouseMoveEvent(self, e) -> None:
        if self._drag_from is None:
            return
        if not (e.buttons() & Qt.LeftButton):
            # 左键已经松了（可能刚被外部拖放吃掉 release）：别再拖她
            self._clear_pet_drag()
            return
        now = time.time()
        pos = e.globalPosition().toPoint()
        if self._press_was_probe:
            # 手上真的在拖了：退出探头，接着按普通拖拽走（锚点重算，别让她在光标下瞬移）
            if (pos - self._press_global).manhattanLength() <= 4:
                return
            self._press_was_probe = False
            self._exit_probe()
            self._drag_from = pos - self.pos()
        # 按「可见轮廓」钳制：素材左右各有三分之一透明，按窗口算会拖不到屏幕边。
        # 用整块屏幕（geometry）而不是 availableGeometry，不然下边被任务栏挡住一截。
        screen = QApplication.primaryScreen().geometry()
        vx0, vy0, vx1, vy1 = self._current_vb()
        tx = pos.x() - self._drag_from.x()
        ty = pos.y() - self._drag_from.y()
        x = max(screen.left() - vx0, min(tx, screen.right() - vx1))
        y = max(screen.top() - vy0, min(ty, screen.bottom() - vy1))
        self.move(x, y)
        self._trail.append((now, pos))
        self._trail = [(t, p) for t, p in self._trail if now - t < 0.25][-8:]
        if self.current != "drag" and "drag" in self.actions:
            self.play("drag")
        try:
            self._drag_edge_dwell_tick(now=now)
        except Exception:  # noqa: BLE001
            pass
        if self.bubble.isVisible():
            self._follow_bubble()
        self._stage_sync()

    def mouseReleaseEvent(self, e) -> None:
        self._sing_touch()
        if e.button() == Qt.MiddleButton:
            try:
                self._show_recent_handover()
            except Exception as exc:  # noqa: BLE001
                print("[handover] 中键取物失败：%s" % exc, flush=True)
                self.say("刚才那一下没拿出来，再点我一下试试。", priority=1, immediate=True)
            e.accept()
            return
        moved = 0
        if self._press_global is not None:
            moved = (e.globalPosition().toPoint() - self._press_global).manhattanLength()
        was_probe = self._press_was_probe
        self._press_was_probe = False
        self._drag_from = None
        self._press_global = None
        if moved < 6:
            try:
                _p = e.position().toPoint()
                self._last_click_local = (int(_p.x()), int(_p.y()))
            except Exception:  # noqa: BLE001
                self._last_click_local = None
            if was_probe or self._probe_active():
                # 探头时点一下 = 拉直（不响点击音、不自言自语，纯界面动作）
                self._on_clicked()
            else:
                self._on_clicked()
        else:
            # 贴边的这一下不要再弹射：一弹就响撞边音、还会把她从边缘弹开
            if not self._probe_active():
                self._update_edge_pose()
                if self.edge_side:
                    self._stop_fling()
                else:
                    self._start_fling()
        self._settle_edge(require_dwell=True)
        if not self._probe_active():
            # 松手没贴边：拖拽动作是循环播的，不切回待机她就会一直蹬腿/跳
            self.play("idle")
        print("[drop] pos=(%d,%d) edge=%s mode=%s angle=%.1f" % (
            self.x(), self.y(), self.edge_side, self.edge_mode, self.edge_angle), flush=True)
        self._save_state()

    # ---------------- 点她（2026-12-15 晚 丰富版） ----------------
    def _click_lines(self):
        try:
            if not hasattr(self, "_click_lines_cache"):
                p = BASE_DIR / "click_lines.json"
                with open(str(p), "r", encoding="utf-8") as f:
                    d = json.load(f)
                self._click_lines_cache = d if isinstance(d, dict) else {}
            return self._click_lines_cache
        except Exception:  # noqa: BLE001
            self._click_lines_cache = {}
            return {}

    def _pick_click_line(self, key: str):
        """从分类里抽一句（避开最近说过的）。返回 (text, anim, voice) 或 None。"""
        try:
            lines = self._click_lines().get(key) or []
            if not lines:
                return None
            recent = list(getattr(self, "_click_recent", []) or [])[-8:]
            pool = [x for x in lines if str((x or {}).get("t") or "") not in recent]
            if not pool:
                pool = list(lines)
            x = random.choice(pool)
            t = str(x.get("t") or "").strip()
            if not t:
                return None
            return t, str(x.get("a") or ""), bool(x.get("v"))
        except Exception:  # noqa: BLE001
            return None

    def _click_anim(self, variant: str = "") -> None:
        try:
            if variant and any(variant in n for n, _f in self.actions.get("click", [])):
                self.play("click", variant=variant, once=True)
            else:
                self.play("click", once=True)
        except Exception:  # noqa: BLE001
            pass

    def _click_say(self, text: str, voice: bool = False) -> None:
        self._click_recent = (list(getattr(self, "_click_recent", []) or []) + [text])[-12:]
        try:
            if LIFE_MEMORY is not None and text:
                LIFE_MEMORY.record_activity(
                    "click_self", "老大点了点她，她回：%s" % str(text)[:140],
                    detail=str(text), channel="pet", source="self", importance=0.3)
        except Exception:  # noqa: BLE001
            pass
        try:
            self.say(text, priority=(1 if voice else 0), immediate=True)
        except Exception:  # noqa: BLE001
            pass
        if voice:
            try:
                self._click_voice_at = time.time()
                self._speak_result(text)
            except Exception:  # noqa: BLE001
                pass

    def _on_clicked(self) -> None:
        if getattr(self, "_exercise", False):
            return          # 锻炼中不响应点击
        self._sing_touch()
        # 2026-11-28：剪贴板里有候选时，点她一下 = 「收下」
        if self._clip_accept():
            return
        now = time.time()
        # 2026-12-15 晚 老大：出了语音之后 10 秒内再点就没反应（免得连点把语音/动作搞乱）
        if now - float(getattr(self, "_click_voice_at", 0.0) or 0.0) < 10.0:
            print("[click] 语音保护中（10s 内不响应点击）", flush=True)
            return
        self._click_at = now
        print("[click] 被点了 edge=%s mode=%s" % (self.edge_side, self.edge_mode), flush=True)
        if self._probe_active():
            if self.edge_mode == "straightened":
                self._edge_idle_until = time.time() + EDGE_IDLE_SECONDS
            elif self.edge_mode in ("peeking", "returning"):
                self._straighten_probe()
            return
        if CLICK_SOUND_ENABLED:
            play_wav("click.wav")
        try:
            self._click_react(now)
        except Exception as exc:  # noqa: BLE001
            print("[click] 新反应出错，回退旧逻辑：%s" % exc, flush=True)
            self._click_anim("")
            self.say(random.choice(SELF_TALK), priority=0, immediate=True)

    def _click_react(self, now: float) -> None:
        """点她的反应：分情况（连点/双击/摸头/在忙/今天第一次/久违/时段/偶尔猜拳/偶尔模型现编）。"""
        times = [t for t in (getattr(self, "_click_times", None) or []) if now - t <= 2.5]
        times.append(now)
        self._click_times = times[-12:]
        n = len(times)
        if n <= 1:
            self._click_streak_voice = False
        gap_prev = (now - times[-2]) if n >= 2 else 99.0
        # 点在哪：头顶算摸头
        on_head = False
        try:
            local = getattr(self, "_last_click_local", None)
            r = self._visible_local_rect()
            if local and not r.isNull() and r.height() > 0:
                ry = (float(local[1]) - r.top()) / float(r.height())
                rx = (float(local[0]) - r.left()) / max(1.0, float(r.width()))
                on_head = (0.0 <= ry <= 0.36 and 0.12 <= rx <= 0.88)
        except Exception:  # noqa: BLE001
            on_head = False
        day = time.strftime("%Y-%m-%d")
        first_day = getattr(self, "_click_day", "") != day
        last_seen = float(getattr(self, "_last_pet_click_at", 0.0) or 0.0)
        long_gap = bool(last_seen) and (now - last_seen) >= 1800.0
        self._last_pet_click_at = now
        if first_day:
            self._click_day = day
            self._click_streak_voice = False
        key = ""
        if n >= 5 and not getattr(self, "_click_streak_voice", False):
            self._click_streak_voice = True
            key = "sulk"
            self._click_greet_token = None
        elif n >= 3:
            key = "angry"
            self._click_greet_token = None
        elif n == 2 and gap_prev <= 0.45:
            # 双击延迟判定：等 0.42s，没有第三下才当双击（有第三下就当连点）
            tok = time.time()
            self._click_greet_token = tok
            QTimer.singleShot(420, lambda _t=tok: self._fire_click_greet(_t))
            return
        elif on_head:
            key = "headpat"
        if not key:
            key = self._click_scene_key(now, first_day, long_gap)
        time_keys = ("morning", "noon", "afternoon", "evening", "night")
        if key in time_keys:
            try:
                if (now - float(getattr(self, "_click_invite_at", 0.0) or 0.0)) > 3600 and random.random() < 0.06:
                    self._click_invite_at = now
                    key = "invite"
                elif random.random() < 0.05:
                    key = "rare"
            except Exception:  # noqa: BLE001
                pass
        got = self._pick_click_line(key) if key else None
        if got is None and key not in time_keys and key != "angry":
            got = self._pick_click_line("afternoon") or self._pick_click_line("evening")
        if got is None:
            self._click_anim("")
            self.say(random.choice(SELF_TALK), priority=0, immediate=True)
            return
        text, anim, voice = got
        print("[click] react key=%s n=%d voice=%s" % (key, n, voice), flush=True)
        self._click_anim(anim)
        self._click_say(text, voice)
        if n <= 2 and key in time_keys and not voice:
            # 普通单点偶尔让模型现编一句（12% 概率）
            try:
                if (random.random() < 0.12 and not getattr(self, "_click_model_busy", False)
                        and not (time.time() - float(getattr(self, "_click_model_at", 0.0) or 0.0) < 45.0)):
                    self._click_model_busy = True
                    self._click_model_at = time.time()
                    threading.Thread(target=self._click_model_worker,
                                     args=(key, n, on_head), daemon=True,
                                     name="pet-click-model").start()
            except Exception:  # noqa: BLE001
                pass

    def _fire_click_greet(self, tok: float) -> None:
        """双击落定（0.42s 内没有第三下）：元气挥手打招呼 + 出声。"""
        try:
            if getattr(self, "_click_greet_token", None) != tok:
                return          # 已经被连点接管 / 重置了
            self._click_greet_token = None
            if time.time() - float(getattr(self, "_click_voice_at", 0.0) or 0.0) < 10.0:
                return
            got = self._pick_click_line("greet")
            if not got:
                return
            text, anim, voice = got
            print("[click] react key=greet voice=%s" % voice, flush=True)
            self._click_anim(anim)
            self._click_say(text, voice)
        except Exception as exc:  # noqa: BLE001
            print("[click] 双击回话出错：%s" % exc, flush=True)

    def _click_scene_key(self, now: float, first_day: bool, long_gap: bool) -> str:
        # 在忙/被吵到
        try:
            cur = str(self.current or "")
            cur_name = str(getattr(self, "_cur_variant", "") or "")
            if self._sv_anim_running():
                return "busy"
            if cur == "random" and any(k in cur_name for k in (
                    "看书", "看屏幕", "戴耳机听", "盖被子睡", "原地小憩沉眠", "沙发打瞌睡")):
                return "busy"
            if cur == "random" and any(k in cur_name for k in (
                    "写代码", "吃Token", "工作状态-", "写毛笔字", "轻快记录", "敲木鱼祈福", "收拾书桌")):
                return "work"
        except Exception:  # noqa: BLE001
            pass
        if first_day:
            # 15% 才用“今天第一次点我”的专属反应；没抽中就走普通时段，
            # 也不判“久违”（否则第一次点还是会固定变成 long_time 专属反应）。
            if random.random() < CLICK_FIRST_DAY_PROBABILITY:
                return "first_day"
        elif long_gap:
            return "long_time"
        h = time.localtime(now).tm_hour
        if 5 <= h < 10:
            return "morning"
        if 10 <= h < 14:
            return "noon"
        if 14 <= h < 18:
            return "afternoon"
        if 18 <= h < 23:
            return "evening"
        return "night"

    def _click_model_worker(self, key: str, n: int, on_head: bool) -> None:
        """偶尔让模型按上下文现编一句点她反应（≤20 字），回来再冒泡+出声。"""
        try:
            hour = time.localtime().tm_hour
            period = ("清晨" if 5 <= hour < 10 else "上午" if hour < 14 else
                      "下午" if hour < 18 else "傍晚" if hour < 23 else "深夜")
            cur = str(getattr(self, "_cur_variant", "") or "")
            ctx = "现在是%s（%d 点）；你刚才在演「%s」；老大刚%s了你一下（2.5 秒内第 %d 下）。" % (
                period, hour, cur or "待机", "摸头" if on_head else "戳", n)
            prompt = ("（系统事件）%s 用泡泡的口吻对这个动作回一句，20 字以内，只输出这一句话，"
                      "不要解释、不要引号、不要加表情符号。" % ctx)
            body = json.dumps({"model": "deepseek-flash", "stream": False,
                               "no_context": True, "no_speak": True,
                               "no_local": True, "no_command": True,
                               "messages": [{"role": "system", "content": _load_persona() or ""},
                                            {"role": "user", "content": prompt}]},
                              ensure_ascii=False).encode("utf-8")
            req = urllib.request.Request(
                GATEWAY_URL + "/v1/chat/completions", data=body,
                headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=30) as resp:
                data = json.loads(resp.read().decode("utf-8", "replace"))
            reply = str((data.get("choices") or [{}])[0].get("message", {}).get("content", "") or "").strip()
            reply = reply.strip("「」“”\"' \n")
            if len(reply) > 40:
                reply = reply[:40]
            if reply:
                self.sig_click_line.emit(reply)
        except Exception as exc:  # noqa: BLE001
            print("[click] 模型现编失败：%s" % exc, flush=True)
        finally:
            self._click_model_busy = False

    def _on_click_line(self, text: str) -> None:
        """模型现编的那句回来了（主线程）：冒泡 + 出声。"""
        try:
            if not text:
                return
            if time.time() - float(getattr(self, "_click_voice_at", 0.0) or 0.0) < 10.0:
                return
            self._click_anim("点击回应-害羞惊讶" if random.random() < 0.4 else "")
            self._click_say(text, True)
        except Exception as exc:  # noqa: BLE001
            print("[click] 模型现编回话出错：%s" % exc, flush=True)

    def contextMenuEvent(self, e) -> None:
        # 2026-11-26 老大要的：桌面右键 和 桌宠托盘 用**同一份**菜单（见 _build_pet_menu）
        if getattr(self, "_ctx_menu", None) is None:
            self._ctx_menu = self._build_pet_menu()
        # 菜单最上层：弹出后的下一拍把整套层级摆好（菜单放最后 = 最上）；
        # 弹出期间 _keep_on_top 会暂停，不再和它抢。
        QTimer.singleShot(0, self._raise_stack)
        self._ctx_menu.exec(e.globalPos())

    # ---------------- 弹射 ----------------
    def _velocity(self) -> QPointF:
        if len(self._trail) < 2:
            return QPointF(0, 0)
        (t0, p0), (t1, p1) = self._trail[0], self._trail[-1]
        dt = max(0.016, t1 - t0)
        return QPointF((p1.x() - p0.x()) / dt, (p1.y() - p0.y()) / dt)

    def _start_fling(self) -> None:
        v = self._velocity()
        if abs(v.x()) < 120 and abs(v.y()) < 120:
            return
        self._fling = {"vx": v.x() * 0.35, "vy": v.y() * 0.35}
        self.fling_timer.start(16)

    def _stop_fling(self) -> None:
        if self._fling is not None:
            self._fling = None
            self.fling_timer.stop()

    def _fling_step(self) -> None:
        if not self._fling:
            self.fling_timer.stop()
            return
        screen = QApplication.primaryScreen().availableGeometry()
        vx, vy = self._fling["vx"], self._fling["vy"]
        x = self.x() + vx * 0.016
        y = self.y() + vy * 0.016
        if x < screen.left() or x + self.W > screen.right():
            vx = -vx * 0.55
            x = max(screen.left(), min(x, screen.right() - self.W))
        if y < screen.top() or y + self.H > screen.bottom():
            vy = -vy * 0.55
            y = max(screen.top(), min(y, screen.bottom() - self.H))
        self._fling["vx"], self._fling["vy"] = vx * 0.9, vy * 0.9
        self.move(int(x), int(y))
        self._stage_sync()
        if abs(vx) < 30 and abs(vy) < 30:
            self._stop_fling()

    # ---------------- 边缘探头（照原版 dsh-pet-indesktop：pet/edge_probe.py） ----------------
    # 状态机：off → entering(300ms) → peeking →（点一下）straightening(250ms) →
    # straightened（5 秒）→ returning(300ms) → peeking。拖动/离开边缘 → off。
    # 露出比例按「旋转后可见宽度的投影」算，不是按画布宽——按画布算会露出来一大半，
    # 看着像被钉在边上，而不是「探头」。
    def _probe_active(self) -> bool:
        return self.edge_mode != "off"

    def _visible_local_rect(self) -> QRect:
        """她此刻真的有像素的地方（窗口坐标）。转了多少度都算得准。"""
        region = self._hit_region()
        if region is not None:
            br = region.boundingRect()
            if not br.isNull():
                return br
        return QRect(0, 0, max(1, self.width()), max(1, self.height()))

    def _visible_local_vb(self) -> tuple[int, int, int, int]:
        r = self._visible_local_rect()
        return (r.left(), r.top(), r.right() + 1, r.bottom() + 1)

    def _start_edge_transition(self, mode: str, dur_ms: int,
                               to_angle: float, to_exposure: float) -> None:
        self.edge_mode = mode
        self._edge_anim = {
            "t0": time.time(),
            "dur": max(1, int(dur_ms)) / 1000.0,
            "a0": float(self.edge_angle), "a1": float(to_angle),
            "e0": float(self.edge_exposure), "e1": float(to_exposure),
        }

    def _tick_edge(self) -> None:
        """推进探头动画（跟着 24fps 的 _tick 跑，够顺，也不用再养一个定时器）。"""
        anim = self._edge_anim
        if anim is not None:
            t = min(1.0, max(0.0, (time.time() - anim["t0"]) / anim["dur"]))
            p = 1.0 - (1.0 - t) ** 3          # OutCubic，和原版一致
            self.edge_angle = anim["a0"] + (anim["a1"] - anim["a0"]) * p
            self.edge_exposure = anim["e0"] + (anim["e1"] - anim["e0"]) * p
            if t >= 1.0:
                self._edge_anim = None
                if self.edge_mode == "entering":
                    self.edge_mode = "peeking"
                elif self.edge_mode == "straightening":
                    self.edge_mode = "straightened"
                    self._edge_idle_until = time.time() + EDGE_IDLE_SECONDS
                elif self.edge_mode == "returning":
                    self.edge_mode = "peeking"
        elif self.edge_mode == "straightened" and time.time() >= self._edge_idle_until:
            self._begin_edge_return()

    def _projected_vis(self, ew: int, eh: int) -> QRect:
        """进探头前那块「可见框」按当前角度投影到窗口里（和她本人对齐，不受逐帧轮廓抖动影响）。"""
        r = self._edge_vis0 or QRect(0, 0, self.W, self.H)
        ang = math.radians(self.edge_angle)
        cos_a, sin_a = math.cos(ang), math.sin(ang)
        cx, cy = self.W / 2.0, self.H / 2.0
        xs: list[float] = []
        ys: list[float] = []
        for px, py in ((r.left(), r.top()), (r.right() + 1, r.top()),
                       (r.left(), r.bottom() + 1), (r.right() + 1, r.bottom() + 1)):
            dx, dy = px - cx, py - cy
            xs.append(dx * cos_a - dy * sin_a + ew / 2.0)
            ys.append(dx * sin_a + dy * cos_a + eh / 2.0)
        left, right = math.floor(min(xs)), math.ceil(max(xs))
        top, bottom = math.floor(min(ys)), math.ceil(max(ys))
        return QRect(left, top, max(1, right - left), max(1, bottom - top))

    def _layout_probe(self, ew: int, eh: int) -> None:
        """按「露出比例」把她贴到屏幕边上：左边缘只露右边那一条，右边缘只露左边那一条。"""
        if not self._probe_active():
            return
        # 窗口要跟着旋转后的画布放大，否则 QLabel 会把转过的她裁掉一半
        if self.width() != ew or self.height() != eh:
            self.label.setGeometry(0, 0, ew, eh)
            self.resize(ew, eh)
            self._hit_dirty()
            if self._edge_anim is not None:
                print("[edge] 角度 %.1f° 露出 %.2f 窗口 %dx%d"
                      % (self.edge_angle, self.edge_exposure, ew, eh), flush=True)
        vis = self._projected_vis(ew, eh)
        avail = QApplication.primaryScreen().availableGeometry()
        show_w = max(8, int(round(self.edge_exposure * vis.width())))
        if self.edge_side < 0:
            x = avail.left() + show_w - (vis.left() + vis.width())
        else:
            x = avail.right() + 1 - show_w - vis.left()
        if self._edge_center is not None:
            y = int(round(self._edge_center.y() - (vis.top() + vis.height() / 2.0)))
        else:
            y = self.y()
        screen = QApplication.primaryScreen().geometry()
        y = max(screen.top(), min(y, screen.bottom() - eh))
        if self.x() != int(x) or self.y() != int(y):
            self.move(int(x), int(y))
            # 窗口变大/旋转/挪位时，气泡跟着重新锚到新的真实可见轮廓（探头时尤其重要）
            try:
                if getattr(self, "bubble", None) is not None and self.bubble.isVisible():
                    self._follow_bubble()
            except Exception:  # noqa: BLE001
                pass

    def _enter_probe(self, side: int) -> None:
        if not side:
            return
        # 她跑过来时可能是镜像状态（朝右），镜像会把旋转方向也翻个面——
        # 于是「自己跑到边上探头」和「被拖到边上探头」方向不一样（老大 2026-11-23 报的）。
        # 探头时统一回原图方向，角度只由 side 决定，两边就一致了。
        if getattr(self, "_facing", -1) > 0:
            self._facing = -1
        self._edge_restore_x, self._edge_restore_y = self.x(), self.y()
        self.edge_side = int(side)
        self._edge_vis0 = QRect(self._visible_local_rect())
        self._edge_center = QPointF(
            self.x() + self._edge_vis0.left() + self._edge_vis0.width() / 2.0,
            self.y() + self._edge_vis0.top() + self._edge_vis0.height() / 2.0)
        self._stop_fling()
        if "turn" in self.actions:
            self.play("turn")
        # 左边缘要「朝屏幕里探」：+45°（头朝右上）。右边缘 -45°。
        # 2026-11-23 老大说方向还是反的，把符号掉过来了（原版那套坐标系是相反的）
        sign = 1.0 if side < 0 else -1.0
        self.edge_angle = 0.0
        self._start_edge_transition("entering", EDGE_ENTER_MS,
                                    sign * EDGE_PROBE_ANGLE, EDGE_PEEK_EXPOSURE)
        print("[edge] 进探头 side=%d 可见框=%s 中心=(%.0f,%.0f)"
              % (side, self._edge_vis0.getRect(), self._edge_center.x(), self._edge_center.y()),
              flush=True)

    def _straighten_probe(self) -> None:
        """点一下：从「只露头」拉直到 82%，停 5 秒再缩回去。"""
        if not self._probe_active():
            return
        self._start_edge_transition("straightening", EDGE_STRAIGHTEN_MS,
                                    0.0, EDGE_ENGAGE_EXPOSURE)
        print("[edge] 点击拉直（%.0f%%）" % (EDGE_ENGAGE_EXPOSURE * 100), flush=True)

    def _begin_edge_return(self) -> None:
        sign = 1.0 if self.edge_side < 0 else -1.0
        self._start_edge_transition("returning", EDGE_RETURN_MS,
                                    sign * EDGE_PROBE_ANGLE, EDGE_PEEK_EXPOSURE)
        print("[edge] 缩回探头", flush=True)

    def _exit_probe(self) -> None:
        was = self._probe_active()
        self.edge_mode = "off"
        self.edge_side = 0
        self.edge_angle = 0.0
        self.edge_exposure = 1.0
        self._edge_anim = None
        self._edge_vis0 = None
        self._edge_center = None
        self._edge_restore_x = None
        self._edge_restore_y = None
        self._edge_idle_until = 0.0
        self._restore_size()
        if was:
            print("[edge] 退出探头", flush=True)

    def _restore_size(self) -> None:
        self.resize(self.W, self.H)
        self.label.setGeometry(0, 0, self.W, self.H)
        self._hit_dirty()
        self._stage_sync()

    def _update_edge_pose(self) -> None:
        """按窗口跑到头来判贴边：和走路用的 ±120 余量同一把尺子。"""
        screen = QApplication.primaryScreen().geometry()
        if self.x() <= screen.left() - 120:
            self.edge_side = -1
        elif self.x() + self.W >= screen.right() + 120:
            self.edge_side = 1
        else:
            self.edge_side = 0

    def _reset_drag_edge_dwell(self) -> None:
        self._edge_dwell_side = 0
        self._edge_dwell_started = 0.0

    def _drag_edge_dwell_tick(self, now=None) -> float:
        """拖拽中每动一下/每 30ms 记一次贴边计时，返回已停留秒数。

        必须连续贴在屏幕上那个边上才算；离开边（side=0）或换了另一侧会清零重计。
        """
        now = time.time() if now is None else float(now)
        self._update_edge_pose()
        side = int(self.edge_side or 0)
        if not side:
            self._reset_drag_edge_dwell()
            return 0.0
        if (side != int(getattr(self, "_edge_dwell_side", 0) or 0)
                or not getattr(self, "_edge_dwell_started", 0.0)):
            self._edge_dwell_side = side
            self._edge_dwell_started = now
            return 0.0
        return max(0.0, now - float(self._edge_dwell_started))

    def _drag_edge_dwell_seconds(self, now=None, side=None) -> float:
        side = int(side if side is not None else (self.edge_side or 0))
        started = float(getattr(self, "_edge_dwell_started", 0.0) or 0.0)
        if not side or not started or side != int(getattr(self, "_edge_dwell_side", 0) or 0):
            return 0.0
        now = time.time() if now is None else float(now)
        return max(0.0, now - started)

    def _settle_edge(self, require_dwell: bool = False, now=None) -> None:
        """松手/跑到位之后结算：贴边就（重新）进探头，没贴边就退出探头。

        2026-12-29：拖拽松手（require_dwell=True）必须在边上连续停够 1.5 秒才探头；
        不够就保持正常站姿留在边上。走路/命令到边（require_dwell=False）维持原行为。
        """
        was_probe = self._probe_active()
        side = 0
        if not was_probe:
            self._update_edge_pose()
            side = self.edge_side
        else:
            side = self.edge_side
        print("[settle] x=%d edge=%s mode=%s vis=%d"
              % (self.x(), side, self.edge_mode, self.x() + self._visible_local_rect().left()),
              flush=True)
        if side:
            if require_dwell and not was_probe:
                held = self._drag_edge_dwell_seconds(now=now, side=side)
                if held + 1e-9 < float(EDGE_PROBE_DWELL_SECONDS):
                    print("[edge] 拖到边上只停了 %.2fs（需≥%gs），不探头，正常留在边上"
                          % (held, EDGE_PROBE_DWELL_SECONDS), flush=True)
                    self._reset_drag_edge_dwell()
                    return
                print("[edge] 拖到边上停稳 %.2fs（≥%gs），松手进探头"
                      % (held, EDGE_PROBE_DWELL_SECONDS), flush=True)
            self._stop_fling()
            if not was_probe or side != self.edge_side:
                self._enter_probe(side)
        elif self._probe_active():
            self._exit_probe()
        self._reset_drag_edge_dwell()

    # ---------------- 直播采集层（全屏透明画布） ----------------
    def set_capture(self, on: bool) -> None:
        """开/关全屏采集窗。OBS/直播姬「窗口采集」里选 `泡泡桌宠（全屏采集）`，勾「允许透明度」。"""
        on = bool(on)
        if on == self.capture_on and (self.stage is not None or not on):
            return
        self.capture_on = on
        if on:
            if self.stage is None:
                self.stage = StreamStage(self)
            self.stage.sync()
            self.stage.show()
            self.stage._keep_top()
            self._stage_sync()
            print("[capture] 采集窗已开：窗口列表里选「%s」（抓的是整块 %dx%d，位置=桌面）"
                  % (StreamStage.TITLE, self.stage.width(), self.stage.height()), flush=True)
        else:
            if self.stage is not None:
                self.stage.hide()
            print("[capture] 采集窗已关", flush=True)
        act = getattr(self, "cap_act", None)
        if act is not None and act.isChecked() != on:
            act.blockSignals(True)
            act.setChecked(on)
            act.blockSignals(False)
        self._save_state()

    def _stage_sync(self) -> None:
        # 整个函数都包起来：退出/切采集开关时 StreamStage 的 C++ 对象可能已经销毁，
        # `stage.isVisible()` 会抛 "Internal C++ object already deleted"，
        # 那样每 40ms 刷一条 traceback（2026-11-24 见到的刷屏）
        try:
            stage = getattr(self, "stage", None)
            if stage is None or not self.capture_on or not stage.isVisible():
                return
            stage.sync()
        except Exception as exc:  # noqa: BLE001
            if not getattr(self, "_stage_err_logged", False):
                self._stage_err_logged = True
                print("[capture] sync err %s" % exc, flush=True)

    # ---------------- 气泡（带优先级） ----------------
    # 0 = 自言自语/点击，随便丢；1 = 聊天回复；2 = 识屏/出错/需要你看一眼，不能被普通气泡顶掉
    def say(self, text: str, priority: int = 1, immediate: bool = False,
            live: bool = False, ms: int | None = None, meme: bool = True,
            meme_file: str = "") -> None:
        if not text:
            return
        # 2026-11-29：同一句话 25 秒内不重复弹。
        # 网关 `say()` 会把「已经念过的那句」再回灌成 {"say": ...} 给桌宠做气泡——
        # 凡是我们自己先说过再调 /say 的场合（场景卡结果、桌面新文件、链接），
        # 就会被她说两遍。这里按文本去重一次，念的声音不受影响。
        now = time.time()
        prev = getattr(self, "_said_recent", [])
        prev = [(t, at) for (t, at) in prev if now - at < 25]
        if priority <= 1 and any(t == text for (t, _at) in prev):
            print("[say] 同一句刚说过，跳过重复：%r" % text[:24], flush=True)
            return
        prev.append((text, now))
        self._said_recent = prev[-8:]
        if immediate and (not self.bubble.isVisible() or self._current_priority < 2):
            # 点击自言自语：立刻接话，把正在显示的普通气泡换掉；只有重要气泡（识屏/出错）不打断
            with self._say_lock:
                self._say_queue = [it for it in self._say_queue if it[1] > priority]
            self._show_say(text, priority, bool(live), ms, meme, "", meme_file)
            return
        self._push_say(text, priority, bool(live), ms, meme, meme_file)

    def _push_say(self, text: str, priority: int, live: bool = False,
                  ms: int | None = None, meme: bool = True, meme_file: str = "") -> None:
        # meme/meme_file 也随队列走：对话窗口挑了哪张，气泡排队后仍用同一张；meme=False 明确不带图
        item = (text, priority, live, ms, bool(meme), str(meme_file or ""))
        with self._say_lock:
            if priority >= 2:
                # 重要：清掉还没播的低优先级，但 2 档之间按先来后到排队，不互相顶
                self._say_queue = [it for it in self._say_queue if it[1] >= 2]
                self._say_queue.append(item)
            else:
                if any(it[1] == priority for it in self._say_queue):
                    if priority == 0:
                        return  # 自言自语已经在排队了，这条直接丢，别堆积
                    self._say_queue = [it for it in self._say_queue if it[1] != priority]
                self._say_queue.append(item)

    def _follow_bubble(self) -> None:
        """拖拽/走动时气泡跟着走：位置走同一套选位逻辑，但不重置计时。"""
        b = self.bubble
        if not b.isVisible():
            return
        b._pet_vb = self._bubble_anchor_vb()
        b.place(self.x(), self.y(), self.W, self._head_top(), self.y() + self.height())
        b.update()
        self._stage_sync()

    def _head_top(self) -> int:
        """气泡要贴的「头顶」：探头时窗口放大+旋转了，按旧轮廓算会飘太高，
        直接取「当前这帧真的有像素」的最上面那条边。"""
        return self.y() + self._bubble_anchor_vb()[1]

    def _show_say(self, text: str, priority: int, live: bool = False,
                  ms: int | None = None, meme: bool = True, force_mood: str = "",
                  meme_file: str = "") -> None:
        if self.bubble.isVisible() and self.bubble.label.text() == text:
            return
        # 2026-12-15 晚：记住刚冒出来的这句，说话配动作时用（_set_talk）
        try:
            self._last_say_text = str(text or "")
        except Exception:  # noqa: BLE001
            pass
        if ms:
            # 网关算好的时长（直播大气泡）——按字数估的上限，
            # 真收气泡靠网关那条「念完就收」的 hide_bubble
            dur = max(1200, int(ms))
        elif live:
            dur = min(15000, max(10000, 10000 + 150 * len(text)))
        elif priority >= 2:
            # 识屏这类重要的话：9 秒起、每字 220ms、最多 20 秒，看得完
            dur = min(20000, max(9000, 9000 + 220 * len(text)))
        else:
            dur = min(VISION_BUBBLE_MAX_MS,
                      max(VISION_BUBBLE_MIN_MS,
                          VISION_BUBBLE_MIN_MS + VISION_BUBBLE_PER_CHAR_MS * len(text)))
        print("[say] %r p=%d %dms" % (text[:24], priority, dur), flush=True)
        self._current_priority = priority
        self._live_bubble = bool(live)
        # 2026-12-23：普通情绪气泡按概率配一张她自己房间里的蓝色大肥鱼二创表情包；
        # 直播大气泡/识屏出错等重要气泡/歌词（meme=False）不配，别拿怪图糟蹋正经话。
        img_path = ""
        if meme and not live and priority < 2:
            if meme_file:
                # 对话窗口已经挑好了：必须用同一张，不重新判情绪/掷骰；文件不在就空着，不偷偷换别的图
                try:
                    cand = str(meme_file)
                    if os.path.isfile(cand):
                        img_path = cand
                        self._last_meme_file = img_path
                        self._last_meme_mood = "chat_window"
                        print("[meme] 对话窗口同款 图=%s" % os.path.basename(img_path), flush=True)
                    else:
                        print("[meme] 对话窗口同款图找不到了（气泡不配图）：%s" % cand[:140], flush=True)
                except Exception as exc:  # noqa: BLE001
                    print("[meme] 对话窗口同款图加载失败（忽略，不影响气泡）：%s" % str(exc)[:120], flush=True)
            else:
                try:
                    import meme_bubble
                    pick = meme_bubble.choose_meme(
                        text, avoid_file=str(getattr(self, "_last_meme_file", "") or ""),
                        force_mood=str(force_mood or ""))
                    if pick:
                        img_path = str(pick.get("file") or "")
                        self._last_meme_file = img_path
                        self._last_meme_mood = str(pick.get("mood") or "")
                        print("[meme] 情绪=%s(%s) 图=%s" % (
                            pick.get("label", ""), pick.get("mood", ""), os.path.basename(img_path)), flush=True)
                except Exception as exc:  # noqa: BLE001
                    print("[meme] 选图/加载失败（忽略，不影响气泡）：%s" % str(exc)[:120], flush=True)
        self.bubble._pet_vb = self._bubble_anchor_vb()
        self.bubble.say(text, self.x(), self.y(), self.W, self._head_top(), False, dur,
                        self.y() + self.height(), big=bool(live), image=img_path)
        self._stage_sync()

    def hide_say_bubble(self, only_prefix: str = "") -> None:
        """不管什么气泡，立刻收掉。

        2026-11-24 老大要的：她跑去点按钮的时候，「这就去点取消」这种回答气泡不能一直挂着
        （普通气泡按字数能挂 6~15 秒，点完了它还杵在那儿）。抬手点之前收掉，点完再说结果。

        `only_prefix` 给上时**只收开头是这几个字的气泡**——用来收「唔……我想想」这种思考提示，
        不能误伤刚出来的回答气泡（2026-11-24 20:4x：话都念上了，思考气泡还挂着）。
        """
        b = getattr(self, "bubble", None)
        if b is None:
            return
        if getattr(self, "_current_priority", -1) >= 2:
            return          # 识屏/出错那种重要气泡别误伤
        if only_prefix:
            if not b.isVisible():
                return
            try:
                if not str(b.label.text()).startswith(only_prefix):
                    return
            except Exception:  # noqa: BLE001
                return
        try:
            b.timer.stop()
        except Exception:  # noqa: BLE001
            pass
        was = b.isVisible()
        if was:
            b.hide()
            print("[hide] 气泡：点按钮前收掉", flush=True)
        self._current_priority = -1
        self._live_bubble = False
        try:
            self._stage_sync()
        except Exception:  # noqa: BLE001
            pass

    def hide_bubble(self) -> None:
        """把正在显示的**直播**气泡收掉（网关念完那句后会递这条）。

        只收直播气泡：识屏/聊天那些按自己的时长走，别被误伤。
        """
        b = getattr(self, "bubble", None)
        if b is None or not b.isVisible():
            return
        if not getattr(self, "_live_bubble", False):
            return
        try:
            b.timer.stop()
        except Exception:  # noqa: BLE001
            pass
        b.hide()
        self._current_priority = -1
        self._live_bubble = False
        print("[hide] 直播气泡：念完了，收", flush=True)
        self._stage_sync()

    def _drain_say(self) -> None:
        with self._say_lock:
            if not self._say_queue:
                return
            item = self._say_queue[0]
            text, pri = item[0], item[1]
            live = bool(item[2]) if len(item) > 2 else False
            ms = item[3] if len(item) > 3 else None
            meme = bool(item[4]) if len(item) > 4 else True
            meme_file = str(item[5] or "") if len(item) > 5 else ""
            if self.bubble.isVisible():
                # 只有更重要的话能顶掉正在显示的：识屏不会被点击自言自语盖掉
                if pri <= self._current_priority:
                    return
            self._say_queue.pop(0)
        self._show_say(text, pri, live, ms, meme, "", meme_file)

    # ---------------- 唱歌联动（dsh-singinglab 的歌库 + 学歌桥） ----------------
    @staticmethod
    def _song_parse(text: str):
        """「唱XX / 唱首XX / 想听XX / 来一首XX」→ 歌名；不是唱歌口令返回 None；纯「唱首歌」返回 ''。"""
        t = str(text or "").strip()
        if not t:
            return None
        t = re.sub(r"^[\s，。,.!！?？~～]+", "", t)
        m = re.match(
            r"^(?:(?:请|麻烦|帮我|给我|你|那|嗯|哎|诶|喂|对了|泡泡|本鲸鱼娘|那就|再)\s*)*"
            r"(?:唱(?:一首|首|一下|一个|个|一曲)?|来(?:一首|首|一个|一曲)|想听|我要听|给我听)\s*(.+?)\s*$",
            t,
        )
        if not m:
            return None
        q = m.group(1).strip(" \t\r\n《》“”\"'「」【】")
        q = re.sub(r"(?:吧|呀|啊|嘛|哦|呗|啦|好不好|好吗|行吗|可以吗|听听|给我听听)+[!！。.？?～~\s]*$", "", q).strip()
        if q in ("什么", "什么歌", "什么呀", "哪首", "哪一首", "哪个"):
            return None
        if q in ("歌", "首歌", "一首歌", "一曲", "一首", "歌吧", "歌呀", "歌啊", ""):
            return ""
        return q

    def _sing_songs(self):
        """读 dsh-singinglab 歌库里现成的歌（song.json + mix.mp3）。"""
        out = []
        try:
            dirs = sorted(SINGLAB_SONGS_DIR.iterdir())
        except Exception:  # noqa: BLE001
            return out
        for d in dirs:
            try:
                if not d.is_dir() or d.name.startswith("."):
                    continue
                sj_p, mix_p = d / "song.json", d / "mix.mp3"
                if not sj_p.is_file() or not mix_p.is_file():
                    continue
                sj = json.loads(sj_p.read_text(encoding="utf-8"))
                out.append({"id": d.name, "dir": str(d), "title": str(sj.get("title") or d.name),
                            "artist": str(sj.get("artist") or ""), "song": sj})
            except Exception:  # noqa: BLE001
                continue
        return out

    @staticmethod
    def _sing_norm(s: str) -> str:
        return re.sub(r"[\s《》「」【】“”\"'!！?？，,。.·—\-]+", "", str(s or "")).casefold()

    def _sing_find(self, q: str):
        songs = self._sing_songs()
        if q == "":
            return random.choice(songs) if songs else None
        key = self._sing_norm(q)
        if not key:
            return None
        best, best_score = None, 0
        for s in songs:
            nt, na, nid = self._sing_norm(s["title"]), self._sing_norm(s["artist"]), self._sing_norm(s["id"])
            score = 0
            if nt:
                if key == nt:
                    score = 100
                elif key in nt or nt in key:
                    score = 60 + min(len(nt), len(key))
            if na and (key == na or key in na or na in key):
                score = max(score, 40 if key == na else 25)
            if nid and key == nid:
                score = max(score, 80)
            if score > best_score:
                best, best_score = s, score
        return best

    def _sing_stop_audio(self) -> None:
        try:
            _mci_send("stop paopao_sing")
            _mci_send("close paopao_sing")
        except Exception:  # noqa: BLE001
            pass
        self._sing_mci_open = False

    def _sing_now_write(self, st: dict | None, playing: bool, position: float | None = None,
                        force: bool = False) -> bool:
        """把本地 MCI 唱的进度写进 pet_now（owner=paopao-pet-local）。

        网页唱歌界面会读这份状态来跟歌；web 主动点歌时（force_sync）会覆盖它并下发
        sing_stop，桌宠本地就停下改跟网页。非强制写入只在当前 owner 是本地（或没文件）时写，
        所以网页接管后，本地退出不会把网页刚写的状态抹回去。
        """
        try:
            try:
                cur = json.loads(SINGLAB_NOW_FILE.read_text(encoding="utf-8-sig"))
            except Exception:  # noqa: BLE001
                cur = {}
            owner = str((cur or {}).get("owner") or "") if isinstance(cur, dict) else ""
            if not force and owner and owner != SING_LOCAL_OWNER:
                return False
            if not st:
                return False
            now = time.monotonic()
            dur = float(st.get("duration") or 0.0)
            pos = (now - float(st.get("start") or now)) if position is None else float(position)
            if dur > 0:
                pos = max(0.0, min(pos, dur))
            else:
                pos = max(0.0, pos)
            data = {
                "playing": bool(playing),
                "songId": str(st.get("id") or ""),
                "title": str(st.get("title") or ""),
                "position": round(pos, 3), "duration": round(max(0.0, dur), 3),
                "updatedAt": int(time.time() * 1000),
                "owner": SING_LOCAL_OWNER,
                "seek": False, "seekTag": str(st.get("now_tag") or ""),
                "client": "paopao-pet-local", "clientSentAt": int(time.time() * 1000),
            }
            SINGLAB_HOME.mkdir(parents=True, exist_ok=True)
            tmp = SINGLAB_NOW_FILE.with_name("%s.tmp.pet.%d.%d" % (
                SINGLAB_NOW_FILE.name, os.getpid(), time.time_ns()))
            tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            os.replace(str(tmp), str(SINGLAB_NOW_FILE))
            return True
        except Exception:  # noqa: BLE001
            return False

    def _sing_pick_anim(self) -> dict:
        """唱歌时的表演动作：两种真唱 + 乐器/舞蹈/戴耳机轮着来，并只取主动作中段。"""
        # 老大：aboutme-pets 的动作先不要放进唱歌池（里面的弹钢琴/弹尤克里里/跳街舞等）
        aboutme = set(getattr(self, "_aboutme_names", ()) or ())
        have = [n for n, _frames in (self.actions.get("random") or []) if n not in aboutme]
        pure = [n for n in ("唱歌-清唱", "悠闲哼歌") if n in have]
        perform = [n for n in ("小提琴演奏", "吹笛子", "轻快摇摆舞",
                               "可爱宅舞", "优雅女仆舞", "戴耳机听") if n in have]
        last = str(getattr(self, "_sing_last_act", "") or "")
        if pure and perform:
            pool = pure if random.random() < 0.5 else perform
        else:
            pool = pure or perform or [n for n in SING_ANIM_CLIPS if n in have]
        choices = [n for n in pool if n != last] or pool
        if not choices:
            # 素材包没这些名字时退回原来那个（至少能唱）
            name = "唱歌-清唱" if "唱歌-清唱" in have else (have[0] if have else "")
            return {"name": name, "start": 0, "end": 0}
        name = random.choice(choices)
        self._sing_last_act = name
        start, end = SING_ANIM_CLIPS.get(name, (0, 0))
        total = next((len(frames) for n, frames in (self.actions.get("random") or []) if n == name), 0)
        if total and not (0 <= start < end <= total):
            start, end = 0, total
        return {"name": name, "start": int(start), "end": int(end)}

    def _sing_apply_anim(self, st: dict | None = None, why: str = "rotate") -> None:
        """把当前唱歌动作换成新抽到的那种（只播中段、循环），并安排下一次换动作。"""
        st = self._sing if st is None else st
        if not st:
            return
        anim = self._sing_pick_anim()
        st["anim"] = str(anim.get("name") or "")
        st["clip"] = (int(anim.get("start") or 0), int(anim.get("end") or 0))
        st["anim_next_at"] = time.monotonic() + random.uniform(18.0, 28.0)
        try:
            self.play("random", variant=st["anim"], once=False,
                      start=st["clip"][0], end=st["clip"][1] or None, loop=True)
        except Exception:  # noqa: BLE001
            pass
        if why != "start":
            print("[sing] 换动作：%s clip=%d..%d" % (st["anim"], st["clip"][0], st["clip"][1]), flush=True)

    def _sing_touch(self) -> None:
        """老大点她/拖她：先让她的回应动作演一会儿；停手一段时间后唱歌动作自动接回。"""
        st = getattr(self, "_sing", None)
        if st is not None:
            st["resume_at"] = time.monotonic() + 2.0

    def _sing_start(self, hit: dict) -> bool:
        try:
            d = Path(hit["dir"])
            sj = hit.get("song") or json.loads((d / "song.json").read_text(encoding="utf-8"))
            mp3 = d / "mix.mp3"
            if not mp3.is_file():
                return False
            self._sing_stop_audio()
            _mci_send("close paopao_sing")
            if _mci_send('open "%s" type mpegvideo alias paopao_sing' % str(mp3)) is None:
                return False
            self._sing_mci_open = True
            if _mci_send("play paopao_sing") is None:
                self._sing_stop_audio()
                return False
            lyrics = []
            for ln in (sj.get("lyrics") or []):
                try:
                    text = str(ln.get("text") or "").strip()
                    if text:
                        st_s = float(ln.get("start"))
                        lyrics.append({"start": st_s, "end": float(ln.get("end") or st_s + 5), "text": text})
                except Exception:  # noqa: BLE001
                    continue
            lyrics.sort(key=lambda x: x["start"])
            dur = float(sj.get("durationSec") or 180.0)
            self._sing = {"dir": str(d), "id": hit.get("id", d.name),
                          "title": hit.get("title") or str(sj.get("title") or ""),
                          "start": time.monotonic(), "duration": dur, "lyrics": lyrics,
                          "next_idx": 0, "last_status": 0.0,
                          "now_tag": "pet-%d" % int(time.time() * 1000), "last_now_write": 0.0}
            self._sing_apply_anim(self._sing, why="start")
            # 2026-12-28：本地 MCI 开唱先占下 pet_now，网页播放器会跟着显示同一首/同一进度。
            self._sing_now_write(self._sing, True, 0.0, force=True)
            self._show_say("♪ 《%s》" % (self._sing["title"] or "唱歌"), 1, False, 4500)
            print("[sing] 开唱：%s（%.0fs，歌词 %d 行，动作 %s clip=%d..%d）" % (
                self._sing["title"], dur, len(lyrics), self._sing["anim"],
                self._sing["clip"][0], self._sing["clip"][1]), flush=True)
            self._room_jot("唱了《%s》。" % (self._sing["title"] or "歌"))
            try:
                if LIFE_MEMORY is not None:
                    LIFE_MEMORY.record_activity(
                        "sing", "开始唱歌：《%s》" % (self._sing["title"] or "歌"),
                        channel="pet", source="self", importance=0.5,
                        refs={"song": self._sing.get("id") or ""})
            except Exception:  # noqa: BLE001
                pass
            return True
        except Exception as exc:  # noqa: BLE001
            print("[sing] 开播失败：%s" % exc, flush=True)
            self._sing_stop_audio()
            self._sing = None
            return False

    def _sing_finish(self) -> None:
        st = self._sing or {}
        title = str(st.get("title") or "")
        anim = str(st.get("anim") or "")
        # 只在 pet_now 的 owner 还是本地时清掉；网页已经接管时别把网页的状态盖掉。
        self._sing_now_write(st, False)
        self._sing_stop_audio()
        self._sing = None
        try:
            if self.current == "random" and self._cur_variant == anim:
                self.play("idle")
        except Exception:  # noqa: BLE001
            pass
        try:
            self.hide_say_bubble()
        except Exception:  # noqa: BLE001
            pass
        print("[sing] 唱完：%s" % title, flush=True)
        try:
            if LIFE_MEMORY is not None:
                LIFE_MEMORY.record_activity(
                    "sing", "唱完了：《%s》" % (title or "歌"), channel="pet",
                    source="self", importance=0.45)
        except Exception:  # noqa: BLE001
            pass
        try:
            self.say("唱完啦～", priority=1, immediate=True)
        except Exception:  # noqa: BLE001
            pass

    # ---- 2026-12-22 外部播放同步：在 DSH「唱歌」页里听歌，桌宠也进入唱歌模式（不占音频设备，只跟节拍/歌词）----
    def _sing_remote_exit(self, why: str = "") -> None:
        """结束由 DSH 唱歌插件带动的那一轮唱歌模式（不碰 MCI，也不说话抢歌）。"""
        st = self._sing or {}
        if not st.get("remote"):
            return
        title = str(st.get("title") or "")
        anim = str(st.get("anim") or "")
        self._sing = None
        try:
            if self.current == "random" and self._cur_variant == anim:
                self.play("idle")
        except Exception:  # noqa: BLE001
            pass
        try:
            self.hide_say_bubble()
        except Exception:  # noqa: BLE001
            pass
        print("[sing] 插件停唱：%s（%s）" % (title, why or "stop"), flush=True)
        try:
            if LIFE_MEMORY is not None:
                LIFE_MEMORY.record_activity(
                    "sing", "停止跟唱：《%s》%s" % (title or "歌", ("（%s）" % why) if why else ""),
                    channel="pet", source="self", importance=0.4)
        except Exception:  # noqa: BLE001
            pass

    def _sing_remote_enter(self, hit: dict, raw: dict, pos: float, now: float) -> None:
        """按插件上报的当前歌曲/进度进入唱歌模式：同一套随机动作轮换 + 逐句歌词气泡。"""
        try:
            d = Path(hit["dir"])
            sj = hit.get("song") or json.loads((d / "song.json").read_text(encoding="utf-8"))
            lyrics = []
            for ln in (sj.get("lyrics") or []):
                try:
                    text = str(ln.get("text") or "").strip()
                    if text:
                        st_s = float(ln.get("start"))
                        lyrics.append({"start": st_s, "end": float(ln.get("end") or st_s + 5), "text": text})
                except Exception:  # noqa: BLE001
                    continue
            lyrics.sort(key=lambda x: x["start"])
            # 中途加入/刷新页面：跳过已经唱过的句子，不把前面的词一下全冒出来
            lead = 0.55
            idx = 0
            while idx < len(lyrics) and float(lyrics[idx]["start"]) + lead <= pos:
                idx += 1
            if idx > 0:
                prev = lyrics[idx - 1]
                if pos <= float(prev.get("end") or 0.0) + 0.3:
                    idx -= 1  # 这句还在唱：把它显示出来
            dur = float(raw.get("duration") or sj.get("durationSec") or 180.0)
            title = str(hit.get("title") or raw.get("title") or sj.get("title") or "")
            self._sing = {"remote": True, "dir": str(d), "id": hit.get("id", raw.get("songId") or d.name),
                          "title": title, "start": now - max(0.0, pos), "duration": dur, "lyrics": lyrics,
                          "next_idx": idx, "last_status": 0.0}
            self._sing_apply_anim(self._sing, why="start")
            self._show_say("♪ 《%s》" % (title or "唱歌"), 1, False, 4500)
            print("[sing] 插件开唱：%s（%.0fs，歌词 %d 行，动作 %s clip=%d..%d，从 %.1fs 跟入）" % (
                title, dur, len(lyrics), self._sing["anim"], self._sing["clip"][0], self._sing["clip"][1], max(0.0, pos)), flush=True)
            try:
                if LIFE_MEMORY is not None:
                    LIFE_MEMORY.record_activity(
                        "sing", "开始跟着唱歌：《%s》" % (title or "歌"), channel="pet",
                        source="self", importance=0.45, refs={"song": str(self._sing.get("id") or "")})
            except Exception:  # noqa: BLE001
                pass
        except Exception as exc:  # noqa: BLE001
            print("[sing] 插件跟唱进入失败：%s" % exc, flush=True)
            self._sing = None

    def _sing_sync_remote(self) -> None:
        """读 DSH 唱歌插件上报的 pet_now.json：浏览器在播→桌宠进入/保持唱歌模式；暂停/结束/心跳断了→退出。"""
        now_m = time.monotonic()
        if now_m < float(getattr(self, "_sing_remote_poll_at", 0.0) or 0.0):
            return
        self._sing_remote_poll_at = now_m + SING_REMOTE_POLL_SEC
        cur = getattr(self, "_sing", None)
        if cur is not None and not cur.get("remote"):
            return  # 她自己在用 MCI 唱（点歌/学歌完成）：本地那套照旧，不和外部状态抢
        raw = None
        try:
            raw = json.loads(SINGLAB_NOW_FILE.read_text(encoding="utf-8-sig"))
        except Exception:  # noqa: BLE001
            raw = None
        playing = False
        age = 999.0
        if isinstance(raw, dict):
            age = max(0.0, time.time() - float(raw.get("updatedAt") or 0) / 1000.0)
            playing = bool(raw.get("playing")) and bool(raw.get("songId")) and age <= SINGLAB_NOW_STALE_SEC
        if not playing:
            if cur is not None and cur.get("remote"):
                self._sing_remote_exit("暂停/结束/心跳断了")
            return
        sid = str(raw.get("songId") or "")
        pos = max(0.0, float(raw.get("position") or 0.0) + age)  # 心跳之间按时钟外推，歌词照样贴着走
        if cur is not None and cur.get("remote"):
            if str(cur.get("id") or "") != sid:
                self._sing_remote_exit("换歌")
            else:
                old_pos = now_m - float(cur.get("start") or now_m)
                jump = pos - old_pos
                cur["start"] = now_m - pos
                lyrics = cur.get("lyrics") or []
                # 老大拖/点网页进度条：位置会突然跳。原来 next_idx 还停在旧位置，
                # 往回拖时后面每一句都“已经唱过”，气泡就不再冒歌词了。
                # 现在小游戏还会带 seekTag 明确说“这一拍是拖动”；外部插件则用 >=2.5s 的大跳兜底。
                seek_tag = str(raw.get("seekTag") or "")
                new_seek = bool(seek_tag and seek_tag != str(cur.get("last_seek_tag") or ""))
                if new_seek:
                    cur["last_seek_tag"] = seek_tag
                jump_seek = bool(lyrics and abs(jump) >= 2.5)
                if lyrics and (new_seek or jump_seek):
                    lead = 0.55
                    ni = 0
                    while ni < len(lyrics) and pos + lead >= float(lyrics[ni].get("start") or 0.0):
                        ni += 1
                    if ni > 0:
                        prev = lyrics[ni - 1]
                        if pos <= float(prev.get("end") or 0.0) + 0.3:
                            ni -= 1
                    cur["next_idx"] = ni
                    try:
                        self.hide_say_bubble()
                    except Exception:  # noqa: BLE001
                        pass
                    print("[sing] 跟唱进度跳 %.1fs（%s）：歌词对齐到第 %d 句（共 %d 句）" % (
                        jump, "进度条" if new_seek else "位置跳", ni, len(lyrics)), flush=True)
                return
        hit = next((s for s in self._sing_songs() if s["id"] == sid), None)
        if hit is None:
            return
        self._sing_remote_enter(hit, raw, pos, now_m)

    def _sing_tick(self) -> None:
        if getattr(self, "_sing_pending", None):
            self._sing_poll_pending()
        try:
            self._sing_sync_remote()
        except Exception as exc:  # noqa: BLE001
            print("[sing] 插件同步 err：%s" % exc, flush=True)
        st = getattr(self, "_sing", None)
        if not st:
            return
        try:
            now = time.monotonic()
            pos = now - float(st.get("start") or now)
            remote = bool(st.get("remote"))
            if not remote and now - float(st.get("last_status") or 0.0) >= 0.5:
                st["last_status"] = now
                if now - float(st.get("last_now_write") or 0.0) >= 0.85:
                    st["last_now_write"] = now
                    self._sing_now_write(st, True, pos)
                mode = _mci_send("status paopao_sing mode")
                if mode is None and pos > 1.5:
                    self._sing_finish()
                    return
                if mode == "stopped" and pos > 1.5:
                    self._sing_finish()
                    return
            if pos >= float(st.get("duration") or 180.0) + (0.8 if remote else 0.4):
                if remote:
                    self._sing_remote_exit("放到尾巴")
                else:
                    self._sing_finish()
                return
            lyrics = st.get("lyrics") or []
            # 老大说气泡出来晚了一点：提前 0.55s 冒出来，让它贴着人声走
            lead = 0.55
            while int(st.get("next_idx", 0)) < len(lyrics) and pos + lead >= float(lyrics[int(st["next_idx"])]["start"]):
                ln = lyrics[int(st["next_idx"])]
                st["next_idx"] = int(st.get("next_idx", 0)) + 1
                txt = str(ln.get("text") or "").strip()
                if txt:
                    dur_ms = int((float(ln.get("end") or 0) - float(ln.get("start") or 0)) * 1000)
                    # 停留多给 0.7s，别下一句还没唱完就收了
                    self._show_say(txt, 1, False, max(1800, min(12000, dur_ms + 700)), meme=False)
            # 动作轮换 + 被点/拖走后接回（只在整首歌还在播时管）
            anim = str(st.get("anim") or "")
            if anim:
                if self.current == "random" and self._cur_variant == anim:
                    if now >= float(st.get("anim_next_at") or 0.0):
                        self._sing_apply_anim(st, why="rotate")
                else:
                    touching = (getattr(self, "_drag_from", None) is not None
                                or getattr(self, "_fb_active", False)
                                or self._left_button_down())
                    # 用户点/拖时让她的回应动作先演完；不抢、不打断。停手回归 idle 后再接回唱歌动作。
                    if (not touching and self.current == "idle"
                            and now >= float(st.get("resume_at") or 0.0)):
                        try:
                            st["anim_next_at"] = now + random.uniform(18.0, 28.0)
                            self.play("random", variant=anim, once=False,
                                      start=st["clip"][0], end=st["clip"][1] or None, loop=True)
                            print("[sing] 接回动作：%s clip=%d..%d" % (
                                anim, st["clip"][0], st["clip"][1]), flush=True)
                        except Exception:  # noqa: BLE001
                            pass
        except Exception as exc:  # noqa: BLE001
            print("[sing] tick err：%s" % exc, flush=True)

    def _sing_save_pending(self) -> None:
        try:
            if self._sing_pending is None:
                try:
                    SINGLAB_PENDING_FILE.unlink()
                except FileNotFoundError:
                    pass
            else:
                SINGLAB_HOME.mkdir(parents=True, exist_ok=True)
                SINGLAB_PENDING_FILE.write_text(json.dumps(self._sing_pending, ensure_ascii=False), encoding="utf-8")
        except Exception as exc:  # noqa: BLE001
            print("[sing] pending 保存失败：%s" % exc, flush=True)

    def _sing_poll_pending(self) -> None:
        p = getattr(self, "_sing_pending", None)
        if not p:
            return
        now = time.time()
        if now < float(p.get("next_poll_at") or 0.0):
            return
        p["next_poll_at"] = now + 1.0
        try:
            resp = json.loads(SINGLAB_RESP_FILE.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            resp = {}
        if str(resp.get("id") or "") == str(p.get("id")):
            status = str(resp.get("status") or "")
            if status == "found":
                hit = next((s for s in self._sing_songs() if s["id"] == str(resp.get("songId") or "")), None)
                self._sing_pending = None
                self._sing_save_pending()
                if hit and self._sing_start(hit):
                    self._show_say("《%s》来啦～" % hit["title"], 1, False, 3500)
                else:
                    self.say("《%s》的音频打不开呢…" % str(resp.get("title") or p.get("query") or ""),
                             priority=1, immediate=True)
                return
            if status == "learning" and p.get("jobId") != resp.get("jobId"):
                p["jobId"] = resp.get("jobId")
                p["bvid"] = resp.get("bvid")
                p["title"] = str(resp.get("title") or p.get("query") or "")
                self._sing_save_pending()
                self.say("《%s》正在学，学会就唱给你听～" % p["title"], priority=1, immediate=True)
            elif status == "error":
                self._sing_pending = None
                self._sing_save_pending()
                self.say("《%s》没学成：%s" % (p.get("query"), str(resp.get("error") or "没搜到合适的版本")),
                         priority=1, immediate=True)
                return
        job_id = p.get("jobId")
        if job_id:
            try:
                jobs = json.loads(SINGLAB_JOBS_FILE.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                jobs = []
            job = next((j for j in jobs if str(j.get("id") or "") == str(job_id)), None)
            if job:
                state = str(job.get("state") or "")
                if state == "done":
                    hit = next((s for s in self._sing_songs() if s["id"] == str(job_id)), None)
                    self._sing_pending = None
                    self._sing_save_pending()
                    if hit and self._sing_start(hit):
                        self._show_say("学会啦～《%s》来啦" % hit["title"], 1, False, 3500)
                    else:
                        self.say("《%s》学完了，但歌文件没找到…" % str(p.get("title") or ""),
                                 priority=1, immediate=True)
                elif state == "failed":
                    self._sing_pending = None
                    self._sing_save_pending()
                    self.say("《%s》没学成：%s" % (str(p.get("title") or p.get("query") or ""),
                                                 str(job.get("reason") or "学歌失败")),
                             priority=1, immediate=True)

    def start_song_request(self, text: str) -> str:
        """老大说唱XX：会就开唱，不会就由桌宠内置学歌自己去 B 站搜+学（不再依赖 DSH 唱歌插件桥）。"""
        q = self._song_parse(text)
        if q is None:
            return ""
        hit = self._sing_find(q)
        if hit:
            if self._sing_start(hit):
                return "《%s》来啦～" % hit["title"]
            return "《%s》的音频打不开呢…" % hit["title"]
        if not q:
            return "歌库还空着，先点一首歌名给我吧～"
        # 2026-12-22：不再写 pet_request.json 等插件学；桌宠自己的 NativeSingStudio 直接学
        return self.start_native_learn(q, autoplay=True, source="chat")

    # ---------------- 快速对话 ----------------
    def _on_chat_text(self, text: str) -> None:
        try:
            with open(r"D:\app1\paopao_pet\tray_state.txt", "a", encoding="utf-8") as f:
                f.write("chat_text %s\n" % text)
        except OSError:
            pass
        self.open_chat()
        chat = getattr(self, "chat", None)
        if chat is None:
            return
        chat.input.setText(str(text or ""))
        chat.send_text()

    def open_chat(self) -> None:
        chat = getattr(self, "chat", None)
        if chat is None:
            chat = QuickChat(self)
            self.chat = chat
        chat.show_near(self.x(), self.y(), self.W, self.y() + self.vb[1])

    # ---------------- 主动识屏 ----------------
    def _vision_tick(self) -> None:
        if getattr(self, "_exercise", False):
            return
        if getattr(self, "_sing", None):
            return
        if getattr(self, "vision_paused", False):
            return
        if self._vision_busy:
            return
        try:
            from PIL import ImageGrab
            im = ImageGrab.grab()
        except Exception:  # noqa: BLE001
            return
        sig = screen_signature(im)
        # 开机第一下只**记基线**，不当成「画面变了」——不然打开桌宠 10 秒就会识屏一次
        # （2026-11-24 老大报的「一开桌宠就识屏一次」）
        if self._last_sig is None:
            self._last_sig = sig
            self._last_vision_at = time.time()
            return
        changed = screen_changed(self._last_sig, sig)
        self._last_sig = sig
        if not changed:
            return
        now = time.time()
        if now - self._last_vision_at < VISION_MIN_INTERVAL:
            return
        self._last_vision_at = now
        self._vision_busy = True
        # 2026-12-15 晚：主动识屏时播「凑近看屏幕」（走联动动作：正在播别的联动动作就排队）
        try:
            self._on_sv_anim("random", "看屏幕")
        except Exception:  # noqa: BLE001
            pass
        threading.Thread(target=self._ask_vision, args=(im,), daemon=True).start()

    def _ask_vision(self, im) -> None:
        try:
            shot = im.copy()
            shot.thumbnail((1280, 1280))
            buf = io.BytesIO()
            shot.convert("RGB").save(buf, "JPEG", quality=85)
            b64 = base64.b64encode(buf.getvalue()).decode()
            app, title = foreground_info()
            text = ("（参考元数据：老大当前前台应用为 %s | %s）\n"
                    "这是老大当前的屏幕截图。用你的人设口吻回应一两句就好（关心、吐槽、好奇都可以）。"
                    % (app or "?", title or "?"))
            body = json.dumps({
                "model": "deepseek-flash",
                "stream": False,
                "messages": [{"role": "user", "content": [
                    {"type": "text", "text": text},
                    {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + b64}},
                ]}],
            }, ensure_ascii=False).encode("utf-8")
            req = urllib.request.Request(
                GATEWAY_URL + "/v1/chat/completions", data=body,
                headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=150) as resp:
                data = json.loads(resp.read().decode("utf-8", "replace"))
            reply = (data.get("choices") or [{}])[0].get("message", {}).get("content", "")
            reply = str(reply or "").strip()
            print("[vision] %s" % (reply[:40].replace("\n", " "),), flush=True)
            # 识屏是重要气泡：不能被点击自言自语挤掉
            if reply:
                self._push_say(reply, 2, False)
        except Exception as exc:  # noqa: BLE001
            print("[vision] err %s" % exc, flush=True)
        finally:
            self._vision_busy = False

    # ---------------- Agent 联动 ----------------
    def _poll_agents(self) -> None:
        for folder in AGENT_EVENT_DIRS:
            if not folder.is_dir():
                continue
            for path in folder.glob("*.jsonl"):
                try:
                    size = path.stat().st_size
                except OSError:
                    continue
                key = str(path)
                offset = self._agent_files.get(key)
                if offset is None:
                    # 第一次看到这个文件：从末尾开始，别把几百条历史一口气补一遍
                    self._agent_files[key] = size
                    continue
                if size < offset:
                    offset = 0
                if size == offset:
                    continue
                try:
                    with path.open("r", encoding="utf-8-sig", errors="replace") as fh:
                        fh.seek(offset)
                        chunk = fh.read()
                    self._agent_files[key] = size
                except OSError:
                    continue
                for line in chunk.splitlines():
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        self._apply_agent_event(json.loads(line))
                    except Exception:  # noqa: BLE001
                        continue

    def _find_anim(self, keyword: str):
        """在 random / move / click 里按名字找一段动画，返回 (动作, 变体名)。"""
        for act in ("random", "move", "click", "turn"):
            for name, _frames in self.actions.get(act, []):
                if keyword in name:
                    return act, name
        return None

    def _play_link_anim(self) -> None:
        """照原版：写代码 / 吃Token 交替，每第 3 次插播摸鱼。"""
        if getattr(self, "_exercise", False):
            return
        if getattr(self, "_sing", None):
            return
        if self.edge_side:
            return
        if self._sv_anim_running():
            return          # 联动动作（读星念/写星念/点赞花笺）正播着，别换
 
        self._link_seq = getattr(self, "_link_seq", 0) + 1
        if self._link_seq % 3 == 0:
            pool = [self._find_anim(n) for n in LINK_BREAK]
        else:
            pool = [self._find_anim(n) for n in LINK_MAIN]
        pool = [p for p in pool if p]
        if not pool:
            pool = [p for p in (self._find_anim(n) for n in LINK_MAIN + LINK_BREAK) if p]
        if pool:
            act, name = pool[(self._link_seq - 1) % len(pool)]
            print("[link] %s / %s" % (act, name), flush=True)
            self.play(act, variant=name, once=True)

    def _apply_agent_event(self, ev: dict) -> None:
        if getattr(self, "_exercise", False):
            return
        state = str(ev.get("state") or "").strip().lower()
        if not state:
            name = str(ev.get("event") or "")
            # 照原版 dsh_state 的映射：DSH 桥写的是 turn/start、tool/call 这类富事件
            state = {"UserPromptSubmit": "thinking", "turn/start": "thinking",
                     "user/message": "thinking",
                     "PreToolUse": "working", "PostToolUse": "working",
                     "tool/call": "working", "assistant/message": "working",
                     "step/start": "working", "step/end": "working",
                     "PostToolUseFailure": "error", "error": "error",
                     "Stop": "attention", "SubagentStop": "attention",
                     "turn/end": "idle", "SessionStart": "idle",
                     "SessionEnd": "idle"}.get(name, "")
        if state not in AGENT_STATE:
            return
        if getattr(self, "_sing", None):
            # 唱歌中 DSH 的 thinking/working/idle 事件不许把「唱歌-清唱」切走
            self._agent_state = state
            self._agent_prev = state
            return
        # 同一条状态不重复处理：DSH 一秒能刷几十条 step/start、tool/call，
        # 每条都切动作会抽筋。只有状态真的变了才动。
        if state == getattr(self, "_agent_state", ""):
            return
        self._agent_state = state
        prev = getattr(self, "_agent_prev", "")
        self._agent_prev = state
        if state in ("thinking", "working"):
            # DSH 干活的时候只换动作，不冒泡（老大明确说过不要这个提示）
            self._play_link_anim()
            return
        if state == "attention":
            if prev not in ("thinking", "working"):
                self.say("老大，需要你看一眼。", priority=2)
            return
        if state == "error":
            self.say("好像出错了……", priority=2)
            return
        # idle / sleeping：回待机
        if "idle" in self.actions:
            self.play("idle")
        # 2027-01-01 老大：DSH 干完活会多出一个「干完活啦」气泡。
        # 网关 DshWatcher 已经在 turn/end 时用她的声音说并弹了「收工/这轮干完了」，
        # 这里只把动作切回待机，不再自己补气泡，免得同一件事出现两条气泡。

    # ---------------- 命令 ----------------
    def _poll_cmd(self) -> None:
        """每 0.5 秒收一次指令。

        2026-11-24 傍晚的坑（老大报「星铁让她抽十连没反应」）：网关**明明派了活**
        （日志 `桌宠场景卡：抽十连`），可桌宠一条都没收到，9 分钟里 `[cmd] 收到` 是 0——
        原因是「先 read 再 unlink」，中间任何一步失败（文件被占/被杀毒扫/和网关的写撞上）
        就**整批丢**，异常还被 `except: pass` 吞了，日志里一点痕都没有。
        现在：`os.replace()` **原子抢占**成 cmd.claim，再读它、删它；
        抢不到（网关正在写）就下个 0.5 秒再来，最多重试到抢到为止，不会再丢批次。
        """
        if not CMD_FILE.exists():
            return
        claim = CMD_FILE.parent / "cmd.claim"
        try:
            os.replace(str(CMD_FILE), str(claim))      # 原子：要么整批拿到，要么网关还在写
        except OSError:
            return                                     # 下一拍再来，不丢
        try:
            lines = claim.read_text(encoding="utf-8-sig").splitlines()
        except Exception as exc:  # noqa: BLE001
            print("[cmd] 读指令失败（%s），这批丢掉" % exc, flush=True)
            lines = []
        finally:
            try:
                claim.unlink()
            except OSError:
                pass
        for line in lines:
            line = line.lstrip("\ufeff").strip()
            if not line:
                continue
            try:
                cmd = json.loads(line)
            except Exception as exc:  # noqa: BLE001
                print("[cmd] 解析失败 %s | %r" % (exc, line[:100]), flush=True)
                continue
            print("[cmd] 收到 %s" % (json.dumps(cmd, ensure_ascii=False)[:140]), flush=True)
            try:
                with open(CMD_FILE.parent / "cmd_seen.log", "a", encoding="utf-8") as _f:
                    _f.write(json.dumps(cmd, ensure_ascii=False) + "\n")
            except Exception:  # noqa: BLE001
                pass
            try:
                self._apply_cmd(cmd)
            except Exception:  # noqa: BLE001
                import traceback
                try:
                    with open(CMD_FILE.parent / "cmd_err.log", "a", encoding="utf-8") as _f:
                        _f.write(time.strftime("%H:%M:%S ") + json.dumps(cmd, ensure_ascii=False) + "\n")
                        _f.write(traceback.format_exc() + "\n")
                except Exception:  # noqa: BLE001
                    pass

    def _memory_trace_unknown_cmd(self, cmd: dict) -> None:
        """兜底：以后新加的 cmd.jsonl 功能 key 如果忘了专门记，也自动留一条经历。"""
        try:
            if LIFE_MEMORY is None or MEM_FEATURES is None:
                return
            key = MEM_FEATURES.unknown_pet_command(cmd)
            if key:
                LIFE_MEMORY.record_activity(
                    "feature", "试了新功能：%s" % key,
                    detail="桌宠收到未登记的新指令 key=%s；请给它补专门记录或登记为 technical。" % key,
                    channel="pet", source="auto", importance=0.45, refs={"key": key},
                    dedupe_key="pet_cmd:" + key, dedupe_seconds=10)
                print("[memory] 未登记的新指令已兜底记录：%s" % key, flush=True)
        except Exception:  # noqa: BLE001
            pass

    def _apply_cmd(self, cmd: dict) -> None:
        self._memory_trace_unknown_cmd(cmd)
        try:
            act_key = str(cmd.get("act") or "")
            if LIFE_MEMORY is not None and act_key in ("click", "type", "key"):
                if act_key == "click":
                    label = str(cmd.get("label") or "").strip()
                    summary = ("帮老大点了「%s」" % label) if label else "帮老大在屏幕上点了一下"
                elif act_key == "type":
                    summary = "帮老大输入了一段文字"
                else:
                    summary = "帮老大按了一组快捷键"
                LIFE_MEMORY.record_activity(
                    "action", summary, channel="pet", source="self", importance=0.42,
                    refs={"act": act_key, "label": str(cmd.get("label") or "")})
        except Exception:  # noqa: BLE001
            pass
        if "exercise" in cmd:
            self._set_exercise(bool(cmd.get("exercise")), reason="cmd")
        if cmd.get("sing_request"):
            try:
                reply = self.start_song_request(str(cmd.get("sing_request") or ""))
                if reply:
                    self.say(reply, priority=1, immediate=True)
            except Exception as exc:  # noqa: BLE001
                print("[sing] cmd 唱歌失败：%s" % exc, flush=True)
        if cmd.get("sing_play") is not None:
            # 2026-12-22 内置唱歌 / 托盘「唱歌」子菜单：直接放歌库里的歌（""=随机）
            try:
                QTimer.singleShot(0, lambda q=str(cmd.get("sing_play") or ""): self._menu_sing_start(q))
            except Exception as exc:  # noqa: BLE001
                print("[sing] cmd sing_play 失败：%s" % exc, flush=True)
        if cmd.get("sing_stop"):
            try:
                QTimer.singleShot(0, self._menu_sing_stop)
            except Exception as exc:  # noqa: BLE001
                print("[sing] cmd sing_stop 失败：%s" % exc, flush=True)
        if cmd.get("sing_learn"):
            def _native_learn_cmd(q=str(cmd.get("sing_learn") or "")):
                msg = self.start_native_learn(q, autoplay=bool(cmd.get("autoplay", True)), source="cmd")
                if msg:
                    try:
                        self.say(msg, priority=1, immediate=True)
                    except Exception:  # noqa: BLE001
                        pass
            try:
                QTimer.singleShot(0, _native_learn_cmd)
            except Exception as exc:  # noqa: BLE001
                print("[study] cmd sing_learn 失败：%s" % exc, flush=True)
        if cmd.get("sing_learn_dialog"):
            try:
                QTimer.singleShot(0, self._menu_study_dialog)
            except Exception as exc:  # noqa: BLE001
                print("[study] cmd sing_learn_dialog 失败：%s" % exc, flush=True)
        if cmd.get("quit"):
            # 2026-12-05：这条命令是从轮询线程进来的，Qt 的对象别在别的线程里动。
            # 交给主线程排队执行，退出和收网关都能正常跑完。
            QTimer.singleShot(0, self._quit)
            return
        if cmd.get("scale"):
            self.set_scale(float(cmd["scale"]))
        if cmd.get("toggle"):
            if self.isVisible():
                self.hide()
            else:
                self.show()
                self._raise_stack()
                self.greet_on_open(delay_ms=0)
        if "capture" in cmd:
            val = cmd.get("capture")
            self.set_capture((not self.capture_on) if val == "toggle" else bool(val))
        if "vision_pause" in cmd:
            self.vision_paused = bool(cmd.get("vision_pause"))
            if not self.vision_paused:
                self._last_sig = None
                self._last_vision_at = time.time()
        if cmd.get("hide"):
            self.hide()
        if cmd.get("show"):
            self.show()
            self._raise_stack()
            self.greet_on_open(delay_ms=0)
        if cmd.get("action") and not getattr(self, "_exercise", False) and not getattr(self, "_sing", None):
            if cmd.get("protect"):
                # 受保护的联动动作（戴耳机听这类要完整播的）：走 _on_sv_anim 的排队/不打断保护
                self._on_sv_anim(str(cmd["action"]), str(cmd.get("variant") or ""))
            else:
                # 2026-11-28：除了「被任务占用」，她正在走路/被你拖着时也不许换动作，
                # 不然一步没走完就被切成别的姿势，看着一顿一顿的
                blocked = (self.is_busy_body() or self.current in ("move", "drag")
                           or self._sv_anim_running())
                if blocked and not cmd.get("force"):
                    XLOG.log("interrupted", str(cmd["action"]),
                             "忙或正在走/被拖/联动动作没播完，这条动作没切")
                else:
                    self.play(str(cmd["action"]), variant=str(cmd.get("variant") or ""),
                              once=not cmd.get("loop", False),
                              start=int(cmd.get("start") or 0),
                              end=cmd.get("end"),
                              loop=cmd.get("loop"))
                    try:
                        act = str(cmd.get("action") or "")
                        label = str(getattr(self, "_cur_variant", "") or cmd.get("variant") or act)
                        if LIFE_MEMORY is not None and act and act != "idle":
                            LIFE_MEMORY.record_activity(
                                "action", "换了个动作：%s" % label, channel="pet",
                                source="self", importance=0.42,
                                refs={"action": act, "variant": label})
                    except Exception:  # noqa: BLE001
                        pass
                    if cmd.get("menu_action"):
                        print("[menu-action] 托盘立即播放：%s/%s" % (
                            cmd.get("action"), cmd.get("variant") or ""), flush=True)
        if cmd.get("soft_action"):
            # 存在感的身体小动作：忙（任务/拖动/探头/走路/点击/说话）就忽略，不抢正事
            if self._can_soft_action():
                self.play(str(cmd["soft_action"]),
                          variant=str(cmd.get("variant") or ""),
                          once=True,
                          start=int(cmd.get("start") or 0),
                          end=cmd.get("end"),
                          loop=False)
        if "talk" in cmd:
            self._set_talk(bool(cmd.get("talk")), str(cmd.get("text") or ""))
        if cmd.get("poke"):
            loc = cmd.get("local")
            if isinstance(loc, (list, tuple)) and len(loc) == 2:
                self._last_click_local = (int(loc[0]), int(loc[1]))
            self._on_clicked()
        if cmd.get("walk"):
            if self.is_busy_body():
                return
            where = str(cmd.get("walk"))
            if where in ("left", "right"):
                self._walk_once(-1 if where == "left" else 1)
            elif where == "aside":
                # 「到一边去 / 让开」：朝离屏幕中心远的那边挪一小步就停
                # （不跑到底、不探头——那是拖动松手才有的姿态）
                screen = QApplication.primaryScreen().geometry()
                self._walk_once(-1 if self.x() + self.W // 2 < screen.center().x() else 1)
            else:
                self._walk()
        if cmd.get("goto"):
            self._goto(str(cmd["goto"]), probe=bool(cmd.get("probe", True)))
        if cmd.get("act") == "click_text" and cmd.get("text"):
            self._click_by_text(str(cmd["text"]), cmd.get("key"), quiet=bool(cmd.get("quiet")))
        if cmd.get("act") == "click" and cmd.get("x") is not None:
            try:
                with open(CMD_FILE.parent / "cmd_seen.log", "a", encoding="utf-8") as _f:
                    _f.write("click-branch %s %s\n" % (cmd.get("x"), cmd.get("y")))
            except Exception:
                pass
            self._click_screen(int(cmd["x"]), int(cmd["y"]), str(cmd.get("label") or ""))
        if cmd.get("act") == "type":
            self._type_before_click(str(cmd.get("text") or ""))
        if cmd.get("act") == "key":
            self._key_before_click(list(cmd.get("keys") or []))
        if cmd.get("chat"):
            self.open_chat()
        if cmd.get("chat_text"):
            self.sig_chat_text.emit(str(cmd.get("chat_text") or ""))
        if cmd.get("handover_latest") is not None:
            # 网关（聊天/语音）识别到「帮我找一下最新的图片/视频」→ 把收件库里最新的亮出来。
            self._show_recent_handover(str(cmd.get("handover_latest") or ""),
                                       cycle=False, protect=True)
        if cmd.get("sv_quick_reply"):
            # 网关（语音/文字那条线）认出「回这封星念」→ 读屏幕星念、写回应填进去（不寄）
            self.start_sv_quick_reply()
        if cmd.get("say"):
            self.say(str(cmd["say"]), priority=int(cmd.get("priority") or 1),
                     live=bool(cmd.get("live")), ms=cmd.get("ms"),
                     meme=bool(cmd.get("meme", True)), meme_file=str(cmd.get("meme_file") or ""))
        if cmd.get("meme_preview"):
            # 自测/预览：{"meme_preview":"……","mood":"hungry"}，强制指定情绪并保证出图（正常说是按概率的）
            try:
                self.hide_say_bubble()
                self._show_say(str(cmd["meme_preview"]), 1, False, int(cmd.get("ms") or 9000),
                               True, str(cmd.get("mood") or ""))
            except Exception as exc:  # noqa: BLE001
                print("[meme] 预览失败：%s" % str(exc)[:120], flush=True)
        if cmd.get("hide_bubble"):
            # 直播大气泡：网关那边「念完了」就递这条过来，别按固定时长干等
            self.hide_bubble()
        if cmd.get("hide_say"):
            # 语音念完了：普通回答气泡立刻收（老大 2026-11-24「说完后气泡就消失」）；
            # 识屏/出错那种重要气泡（priority≥2）不误伤
            self.hide_say_bubble(str(cmd.get("only_prefix") or ""))
        if cmd.get("kill_gateway"):
            # 只用来测看门狗：杀掉网关、**不重拉**，等 15 秒后应该自己回来
            try:
                kill_gateway()
                print("[gateway] 手动杀掉（测看门狗）", flush=True)
            except Exception as exc:  # noqa: BLE001
                print("[gateway] 杀失败：%s" % exc, flush=True)

        if cmd.get("kill_stale"):
            # 清掉还在偷偷跑着的旧桌宠（2026-11-24 19:58 真机发现的：
            # 17:54 那只一直活着、气泡窗口还是它的，指令被它抢走用**旧代码**执行 →
            # 新版怎么改都「还是不好使」）
            self._kill_stale_pets()
        if cmd.get("open"):
            self._open_app(str(cmd["open"]))
        if cmd.get("pad"):
            # 手动手柄测试/兜底：{"pad": "start"} / {"pad": ["down","down","a"]}
            try:
                import screen_clicker as sc
                print("[pad] cmd %s -> %s" % (cmd.get("pad"),
                                              sc.pad_press(cmd.get("pad"))), flush=True)
            except Exception as exc:  # noqa: BLE001
                print("[pad] cmd 失败：%s" % exc, flush=True)
        if cmd.get("restart_gateway"):
            # 改完 gateway.py 不想重启桌宠时用：{"restart_gateway": true}
            try:
                kill_gateway()
                time.sleep(0.3)
                gw = spawn_gateway()
                print("[gateway] 手动重启 → %s" % (gw.pid if gw else "失败"), flush=True)
            except Exception as exc:  # noqa: BLE001
                print("[gateway] 手动重启失败：%s" % exc, flush=True)
        if cmd.get("restart_self"):
            self._restart_self()
        if cmd.get("task"):
            self.tasks.start(str(cmd["task"]), cmd.get("args"))
        if cmd.get("diag") == "inbox":
            self._open_inbox_dialog()
        if cmd.get("diag") == "handover":
            # 排障：{"diag":"handover","kind":"image"}，可带 cycle/protect
            self._show_recent_handover(str(cmd.get("kind") or ""),
                                       cycle=bool(cmd.get("cycle", True)),
                                       protect=bool(cmd.get("protect", False)))
        if cmd.get("diag") == "hoverbar":
            # 排障：{"diag":"hoverbar","action":"show|hide|enable|disable"}
            _ha = str(cmd.get("action") or "show")
            if _ha == "hide":
                self._hover_suppress_until = time.time() + 0.6
                self._hide_hoverbar("diag")
            elif _ha == "enable":
                self._set_hoverbar_enabled(True)
            elif _ha == "disable":
                self._set_hoverbar_enabled(False)
            else:
                self._show_hoverbar()
        if cmd.get("diag") == "voice_mute":
            # 排障：{"diag":"voice_mute","on":true/false} 或省略 on 表示切换
            if "on" in cmd:
                _want = bool(cmd.get("on"))
                if bool(getattr(self, "_voice_muted", False)) != _want:
                    self._toggle_voice_mute()
            else:
                self._toggle_voice_mute()
        if cmd.get("diag") == "set_pos":
            # 排障/验收：{"diag":"set_pos","x":863,"y":838} 把桌宠挪回指定位置并落盘
            try:
                self.move(int(cmd.get("x")), int(cmd.get("y")))
                self._save_state()
                print("[diag] set_pos (%d,%d)" % (self.x(), self.y()), flush=True)
            except Exception as exc:  # noqa: BLE001
                print("[diag] set_pos 失败：%s" % exc, flush=True)
        if cmd.get("diag") == "zorder_probe":
            # 排障：打印当前置顶层级并主动按顺序摆一次（不弹菜单/不发消息）
            try:
                self._zorder_debug = True
                QTimer.singleShot(9000, lambda: setattr(self, "_zorder_debug", False))
                layers = self._stack_layers()
                print("[zorder] layers=%r" % [(type(w).__name__, w.isVisible())
                                             for w in layers], flush=True)
                try:
                    u = ctypes.WinDLL("user32", use_last_error=True)
                    u.SetWindowPos.argtypes = [ctypes.c_void_p, ctypes.c_void_p,
                                               ctypes.c_int, ctypes.c_int,
                                               ctypes.c_int, ctypes.c_int, ctypes.c_uint]
                    u.SetWindowPos.restype = ctypes.c_bool
                    u.GetTopWindow.argtypes = [wintypes.HWND]
                    u.GetTopWindow.restype = wintypes.HWND
                    u.GetWindow.argtypes = [wintypes.HWND, ctypes.c_uint]
                    u.GetWindow.restype = wintypes.HWND
                    _pet_hwnd = int(self.winId())
                    _menu = getattr(self, "svmenu", None)
                    _menu_hwnd = int(_menu.winId()) if _menu is not None else 0

                    def _snap():
                        hh = u.GetTopWindow(None)
                        out = []
                        idx = 0
                        while hh and idx < 200:
                            if int(hh) == _pet_hwnd:
                                out.append(("pet", idx))
                            if _menu_hwnd and int(hh) == _menu_hwnd:
                                out.append(("menu", idx))
                            hh = u.GetWindow(hh, 2)
                            idx += 1
                        return out

                    print("[zorder] chain before=%r" % (_snap(),), flush=True)
                    for w in layers:
                        hwnd = int(w.winId())
                        ok = u.SetWindowPos(ctypes.c_void_p(hwnd), ctypes.c_void_p(-1),
                                            0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)
                        print("[zorder] set %s hwnd=%#x ok=%s err=%s"
                              % (type(w).__name__, hwnd, bool(ok),
                                 ctypes.get_last_error()), flush=True)
                    print("[zorder] chain after topmost=%r" % (_snap(),), flush=True)
                    if _menu_hwnd:
                        fl = 0x0001 | 0x0002 | 0x0010
                        u.SetWindowPos(ctypes.c_void_p(_menu_hwnd), ctypes.c_void_p(0),
                                       0, 0, 0, 0, fl)
                        print("[zorder] chain after menu HWND_TOP=%r" % (_snap(),), flush=True)
                        u.SetWindowPos(ctypes.c_void_p(_menu_hwnd), ctypes.c_void_p(-2),
                                       0, 0, 0, 0, fl)
                        u.SetWindowPos(ctypes.c_void_p(_menu_hwnd), ctypes.c_void_p(-1),
                                       0, 0, 0, 0, fl)
                        print("[zorder] chain after menu notopmost+topmost=%r"
                              % (_snap(),), flush=True)
                except Exception as exc:  # noqa: BLE001
                    print("[zorder] direct set 失败：%s" % exc, flush=True)
                self._raise_stack()
                print("[zorder] raise_stack done", flush=True)
            except Exception as exc:  # noqa: BLE001
                print("[zorder] 失败：%s" % exc, flush=True)
        if cmd.get("diag") == "facts":
            self._show_facts()
        if cmd.get("diag") == "feed":
            # 排障用：{"diag":"feed","path":"D:\\x.txt"} → 直接走投喂归档那套
            p = str(cmd.get("path") or "")
            if p and os.path.exists(p):
                self._feed_files(INBOX.expand_dirs([p]))
            else:
                self.say("那个路径我找不到。", priority=1, immediate=True)
        if cmd.get("diag") == "link" and cmd.get("url"):
            self._archive_links([str(cmd["url"])])
        if cmd.get("diag") == "note" and cmd.get("text"):
            self._archive_note(str(cmd["text"]))
        if cmd.get("diag") == "drop_text" and cmd.get("text"):
            # 2026-12-15 晚：drop_proxy 接到的文字转过来，和直接拖到她身上走同一套判断（吃的要喂饭）
            self._on_drop_text(str(cmd["text"]))
        if cmd.get("diag") == "exercise_state":
            self._print_exercise_state()
        if cmd.get("diag") == "exercise":
            self._set_exercise(bool(cmd.get("on", True)), reason="diag")
        if cmd.get("diag") == "exercise_hud":
            # 排障：{"diag":"exercise_hud","action":"hide"} → 等同点右上角隐藏键
            if str(cmd.get("action") or "hide") == "hide":
                self._exercise_hide_hud()
        if cmd.get("diag") == "clip":
            if not self._clip_accept():
                self.say("现在没有刚复制的东西。", priority=1, immediate=True)
        if cmd.get("diag") == "clip_talk":
            # 排障：直接走一次「剪贴板接话」（不看概率/冷却）
            txt = str(cmd.get("text") or "")
            if txt:
                k, u = self._clip_kind(txt)
                print("[clip-test] talk kind=%s" % (k or "raw"), flush=True)
                self._clip_direct(txt, u)
        if cmd.get("diag") == "clip_reset":
            # 排障：清掉剪贴板去重/冷却，方便反复试
            self._clip_last = ""
            self._clip_pending = ""
            self._clip_pending_at = 0.0
            self._clip_ask_at = 0.0
            self._clip_talk_at = 0.0
            self._clip_candidate = ""
            print("[clip-test] reset", flush=True)
        if cmd.get("diag") == "desk_icons":
            try:
                import screen_clicker as _sc_di
                _pos = _sc_di.desktop_icon_positions()
                _p = BASE_DIR / "_diag" / "desk_icons.json"
                _p.parent.mkdir(parents=True, exist_ok=True)
                _p.write_text(json.dumps(_pos, ensure_ascii=False, indent=1),
                              encoding="utf-8")
                print("[desk-test] icons=%d" % len(_pos), flush=True)
            except Exception as exc:  # noqa: BLE001
                print("[desk-test] icons err %s" % exc, flush=True)
        if cmd.get("diag") == "desk_visit":
            # 排障：{"diag":"desk_visit","path":"C:\\...\\x.txt"} → 直接走「跑过去看」
            p = str(cmd.get("path") or "")
            if p and os.path.exists(p):
                self._desk_cur = None
                self.end_task("desk")
                self._desk_visit(p)
                print("[desk-test] visit %s" % p, flush=True)
            else:
                self.say("那个路径我找不到。", priority=1, immediate=True)
        if cmd.get("diag") == "rice_feed":
            # 排障：{"diag":"rice_feed","kind":"rice"} → 直接走一次喂饭（不看拖放）
            self._feed_rice("diag", kind_override=str(cmd.get("kind") or "rice"))
        if cmd.get("diag") == "rice_ask":
            # 排障：{"diag":"rice_ask","kind":"meal"} → 强制讨一次饭
            ok = self._rice_ask(str(cmd.get("kind") or "hungry"), force=bool(cmd.get("force", True)))
            print("[rice-test] ask -> %s" % ok, flush=True)
        if cmd.get("diag") == "rice_state":
            print("[rice-test] state %s" % json.dumps(self._rice_data(), ensure_ascii=False),
                  flush=True)
        if cmd.get("diag") == "rice_reset":
            try:
                RICE_FEED_FILE.unlink()
            except OSError:
                pass
            self._feed_recent = []
            self._rice_refresh_ui()
            print("[rice-test] reset", flush=True)
        if cmd.get("feed_rice"):
            # 网关/其它入口想直接喂也行：{"feed_rice": true, "kind": "rice"}
            self._feed_rice(str(cmd.get("source") or "cmd"),
                            kind_override=str(cmd.get("kind") or "rice"))
        if cmd.get("diag") == "reminders":
            self._reminders_dialog()
        if cmd.get("diag") == "todos":
            self._todos_dialog()
        if "clip_watch" in cmd:
            self._set_clip_watch(bool(cmd.get("clip_watch")))
        if cmd.get("diag") == "play_anim":
            # 排障：直接播一个动作（比如新做的「读星念」）
            self.play(str(cmd.get("act") or "random"),
                      variant=str(cmd.get("variant") or ""),
                      once=bool(cmd.get("once", True)))
            print("[anim-test] play %s / %s" % (cmd.get("act"), cmd.get("variant")), flush=True)
        if cmd.get("diag") == "play_text":
            # 排障：模拟聊天里说到动作名/同义词（写星念、跳舞…）
            ok = self.play_from_text(str(cmd.get("text") or ""))
            print("[anim-test] play_text %r ok=%s" % (cmd.get("text"), ok), flush=True)
        if cmd.get("diag") == "sv_anim":
            # 排障：模拟后台线程发来的联动动作（走 _on_sv_anim 的排队/不打断保护）
            self._on_sv_anim(str(cmd.get("act") or "random"),
                             str(cmd.get("variant") or ""))
            print("[anim-test] sv_anim %s / %s" % (cmd.get("act"), cmd.get("variant")),
                  flush=True)
        if cmd.get("diag") == "click_reset":
            # 排障：清掉点她的状态（语音保护/连点/最近台词/模型现编）
            self._click_voice_at = 0.0
            self._click_times = []
            self._click_streak_voice = False
            self._click_recent = []
            self._click_model_busy = False
            self._click_greet_token = None
            self._click_invite_at = 0.0
            # 默认把今天当已打过招呼（方便测普通单点）；first_day=true 才回到「今天第一次」
            self._click_day = "" if cmd.get("first_day") else time.strftime("%Y-%m-%d")
            self._last_pet_click_at = 0.0
            print("[click-test] reset first_day=%s" % bool(cmd.get("first_day")), flush=True)
        if cmd.get("diag") == "click_model":
            # 排障：直接跑一次「点她时模型现编」线程（不经点击概率）
            try:
                if not getattr(self, "_click_model_busy", False):
                    import threading as _th_cm
                    self._click_model_busy = True
                    _th_cm.Thread(
                        target=self._click_model_worker,
                        args=(str(cmd.get("key") or "evening"), int(cmd.get("n") or 1),
                              bool(cmd.get("on_head"))),
                        daemon=True, name="pet-click-model").start()
                print("[click-test] model thread", flush=True)
            except Exception as exc:  # noqa: BLE001
                print("[click-test] model err %s" % exc, flush=True)
        if cmd.get("diag") == "click_seq":
            # 排障：模拟连点（主线程 QTimer 连发）；local=[x,y] 可指定点在哪
            try:
                nseq = max(1, min(12, int(cmd.get("n") or 1)))
                gseq = max(0.01, float(cmd.get("gap") or 0.15))
                loc = cmd.get("local")
                if isinstance(loc, (list, tuple)) and len(loc) == 2:
                    self._last_click_local = (int(loc[0]), int(loc[1]))
                for _k in range(nseq):
                    QTimer.singleShot(int(_k * gseq * 1000), self._on_clicked)
                print("[click-test] seq n=%d gap=%.2f local=%r" % (nseq, gseq, loc), flush=True)
            except Exception as exc:  # noqa: BLE001
                print("[click-test] seq err %s" % exc, flush=True)
        if cmd.get("diag") == "grab":
            self._diag_grab()
        if cmd.get("diag") == "cursor":
            import threading as _th5
            _th5.Thread(target=self._diag_cursor, daemon=True).start()
        if cmd.get("diag") == "sv_bubble_watch":
            import threading as _th4
            _th4.Thread(target=self._diag_sv_bubble_watch, daemon=True).start()
        if cmd.get("diag") == "sv_chat":
            import threading as _th3
            _th3.Thread(target=self._diag_sv_chat, daemon=True).start()
        if cmd.get("diag") == "sv_naluo":
            # 2026-12-13：和娜洛聊天的排障口子：开聊天条 → 读画面气泡 → 翻聊天记录
            import threading as _th6
            _th6.Thread(target=self._diag_sv_naluo, daemon=True).start()
        if cmd.get("diag") == "sv_menu":
            # 排障：手动把右上角菜单亮出来看位置（同时停掉自动刷新，免得又被收掉）
            self.svmenu.timer.stop()
            self.svmenu.reveal()
            print("[svmenu] 手动显示（自动刷新已停）", flush=True)
        if cmd.get("diag") == "sv_menu_hide":
            # 排障：等价于点「隐藏」（第一次会进确认页）
            self.svmenu.timer.stop()
            self.svmenu.reveal()
            self.svmenu._hide_clicked()
            print("[svmenu] 点了隐藏，confirm=%s" % self.svmenu._confirm_mode, flush=True)
        if cmd.get("diag") == "sv_menu_confirm":
            self.svmenu._confirm_hide()
            print("[svmenu] 点了确认隐藏 hidden=%s" % self.svmenu.hidden_by_user, flush=True)
        if cmd.get("diag") == "sv_menu_settings":
            # 排障：直接翻到设置页
            self.svmenu.timer.stop()
            self.svmenu.reveal()
            self.svmenu._open_settings()
            print("[svmenu] 翻到设置页", flush=True)
        if cmd.get("diag") == "sv_menu_cfg":
            # 排障：直接改设置并存盘
            self.svmenu._set_public(bool(cmd.get("public", True)))
            self.svmenu._set_rounds(int(cmd.get("rounds") or 30))
            print("[svmenu] cfg=%r" % (self.svmenu.cfg,), flush=True)
        if cmd.get("diag") == "sv_escape":
            # 排障：点单菜单开着就 Esc 关掉（真机验「认不认得出、关不关得掉」）
            import threading as _th8
            _th8.Thread(target=self._diag_sv_escape, daemon=True).start()
        if cmd.get("diag") == "sv_click_text":
            # 排障：按文字点客户区里的按钮（寄念柜用）
            import threading as _th9
            _th9.Thread(target=self._diag_click_text,
                        args=(str(cmd.get("word") or ""),
                              tuple(cmd.get("box") or (0.0, 0.0, 1.0, 1.0))),
                        daemon=True).start()
        if cmd.get("diag") == "sv_mail_reply":
            # 排障：在「回应星念」编辑页粘贴一句并寄出
            import threading as _th10
            _th10.Thread(target=self._diag_sv_mail_reply,
                         args=(str(cmd.get("text") or ""),), daemon=True).start()
        if cmd.get("diag") == "sv_click_at":
            # 排障：按客户区比例点一下（先切游戏前台）
            import threading as _th14
            def _c():
                import screen_clicker as sc
                hwnd = sc.find_game_window()
                rect = (sc.client_rect(hwnd) or sc._window_rect(hwnd)) if hwnd else None
                if not rect:
                    print("[click] 没找到游戏窗口", flush=True)
                    return
                if not sc.sv_focus_game(rect, log=print):
                    print("[click] 游戏没在前台", flush=True)
                    return
                fx = float(cmd.get("fx", 0.5)); fy = float(cmd.get("fy", 0.5))
                sc.click_at(rect[0] + int((rect[2] - rect[0]) * fx),
                            rect[1] + int((rect[3] - rect[1]) * fy))
                print("[click] (%.3f,%.3f)" % (fx, fy), flush=True)
            _th14.Thread(target=_c, daemon=True).start()
        if cmd.get("diag") == "sv_key":
            # 排障：先切游戏前台，再按键（Esc 退星念界面）
            import threading as _th13
            def _k():
                import screen_clicker as sc
                hwnd = sc.find_game_window()
                rect = (sc.client_rect(hwnd) or sc._window_rect(hwnd)) if hwnd else None
                if not rect:
                    print("[key] 没找到游戏窗口", flush=True)
                    return
                ok = sc.sv_focus_game(rect, log=print)
                keys = cmd.get("keys") or ["esc"]
                sc.hotkey(keys, scan=True)
                print("[key] focus=%s keys=%s" % (ok, keys), flush=True)
            _th13.Thread(target=_k, daemon=True).start()
        if cmd.get("diag") == "sv_topic_go":
            # 排障：等价于点「娜洛聊天」确认页的「确定」（留空）
            self.svmenu.timer.stop()
            self.svmenu.page = "chat_topic"
            self.svmenu.topic_edit.clear()
            self.svmenu._apply_page()
            self.svmenu.show()
            self.svmenu._topic_go()
        if cmd.get("diag") == "sv_mailbox":
            # 排障：跑一遍寄念柜「读一封 + 回一句 + 寄出」（limit 可临时改）
            self.start_sv_mailbox(limit=cmd.get("limit"),
                                  force_my=bool(cmd.get("force_my")),
                                  write=cmd.get("write"),
                                  only_my=bool(cmd.get("only_my")))
        if cmd.get("diag") == "sv_mail_topic_test":
            # 排障：只切话题，不写不发
            import threading as _th16
            _th16.Thread(target=self._diag_sv_mail_topic_test, daemon=True).start()
        if cmd.get("diag") == "sv_newyear_ui_probe":
            # 排障：只打开寄写编辑页、切新年寄望/日常并截图，不输入不寄
            import threading as _th17
            _th17.Thread(target=self._diag_sv_newyear_ui, daemon=True).start()
        if cmd.get("diag") == "sv_mail_my":
            # 排障：打开我的星念 → 点第一张 → 送花
            import threading as _th15
            _th15.Thread(target=self._diag_sv_mail_my, daemon=True).start()
        if cmd.get("diag") == "sv_mail_confirm":
            # 排障：看寄念柜确认页
            self.svmenu.timer.stop()
            self.svmenu.page = "mail_confirm"
            self.svmenu._apply_page()
            self.svmenu.show()
            self._raise_stack()
        if cmd.get("diag") == "sv_menu_topic":
            # 排障：看「聊什么」确认页
            self.svmenu.timer.stop()
            self.svmenu.page = "chat_topic"
            self.svmenu._apply_page()
            self.svmenu.show()
            self._raise_stack()
        if cmd.get("diag") == "sv_focus":
            # 排障：把游戏拎到前台（动画/倒计时要在前台才走）
            import threading as _th12
            def _f():
                import screen_clicker as sc
                hwnd = sc.find_game_window()
                rect = (sc.client_rect(hwnd) or sc._window_rect(hwnd)) if hwnd else None
                print("[focus] %s" % sc.sv_focus_game(rect), flush=True)
            _th12.Thread(target=_f, daemon=True).start()
        if cmd.get("diag") == "sv_mail_fill":
            # 排障：只粘贴、不寄出（看编辑页里字进没进）
            import threading as _th11
            _th11.Thread(target=self._diag_sv_mail_fill,
                         args=(str(cmd.get("text") or ""),), daemon=True).start()
        if cmd.get("diag") == "sv_paste":
            # 排障：面板/聊天条里粘贴到底进不进（click=1 先点输入条再粘）
            import threading as _th7
            _th7.Thread(target=self._diag_sv_paste,
                        args=(str(cmd.get("text") or "测试粘贴"),
                              bool(int(cmd.get("click") or 0))), daemon=True).start()
        if "sv_chat" in cmd:
            # {"sv_chat":"start","rounds":8} / {"sv_chat":"stop"} / {"sv_chat":"status"}
            self._sv_chat_cmd(cmd)
        if "train_chat" in cmd:
            # {"train_chat":"start","npc":"火花","topic":"..."} / stop / status
            self._train_chat_cmd(cmd)
        if cmd.get("diag") == "train_read":
            # 这个函数后面还有 `import threading`（会整函数当局部名），必须用别名。
            import threading as _th_train
            _th_train.Thread(target=self._diag_train_read, daemon=True).start()
        if cmd.get("diag") == "sv_scan":
            # 2026-12-13：星布谷地唤舟页的排障口子（主标题 / 左边一列卡池）
            import threading as _th2
            _th2.Thread(target=self._diag_sv_scan, daemon=True).start()
        if cmd.get("diag") == "lp_probe":
            # 2026-12-12：蓝色星原观测页的判据/读池名探针
            # ⚠ 这个函数里别处有 `import threading`（局部名），直接用 threading 会 UnboundLocalError
            import threading as _th
            self._lp_probe_esc = int(cmd.get("esc") or 0)
            _th.Thread(target=self._diag_lp_probe, daemon=True).start()
        if cmd.get("diag") == "hsr_scan":
            # 2026-11-25 07:0x：**她有管理员权限，点击才生效**（我这边非管理员注入不了）
            # 用法：{"diag": "hsr_scan"} → 扫一遍左边那一列，结果写 _diag/hsr_scan.txt
            try:
                import threading

                threading.Thread(target=self._diag_hsr_scan, daemon=True).start()
            except Exception as exc:  # noqa: BLE001
                print("[diag] 扫描起不来：%s" % exc, flush=True)
        if cmd.get("diag") == "hsr_cards":
            # 验证「三张竖卡横排」（愚戏众星）的点：外1 → 三张卡 → 三条竖条，读名牌
            try:
                import threading

                threading.Thread(target=self._diag_hsr_cards, daemon=True).start()
            except Exception as exc:  # noqa: BLE001
                print("[diag] 卡点扫描起不来：%s" % exc, flush=True)
        if cmd.get("diag") == "asr_restart":
            # 杀掉 9881 的 ASR 转写服务，让网关的 AsrGuard 用新代码/新配置拉起来
            # （ASR 是管理员权限起的，普通进程杀不动，只能让她代杀）
            try:
                import threading

                threading.Thread(target=self._diag_asr_restart, daemon=True).start()
            except Exception as exc:  # noqa: BLE001
                print("[diag] ASR 重启起不来：%s" % exc, flush=True)
        if "capture" in cmd:
            # {"capture": true} 开全屏采集窗 / {"capture": false} 关掉
            self.set_capture(bool(cmd.get("capture")))

    def _diag_grab(self) -> None:
        """排障用：把**游戏窗口自己的画面**存一张（她跑在管理员下，才截得到）。

        用法：往 cmd.jsonl 写 `{"diag": "grab"}` → `_diag/game_grab.png`。
        游戏被聊天窗盖住也截得到（PrintWindow），所以能直接看「她到底在哪一页」。
        """
        try:
            import screen_clicker as sc

            out = BASE_DIR / "_diag"
            out.mkdir(exist_ok=True)
            hwnd = sc.find_game_window()
            print("[diag] 游戏窗口=%s" % (hex(hwnd) if hwnd else None), flush=True)
            if not hwnd:
                return
            img = sc.grab_window(hwnd)
            if img is None:
                print("[diag] 游戏窗口截不到（PrintWindow 失败）", flush=True)
                return
            img.save(str(out / "game_grab.png"))
            print("[diag] 游戏窗口截图 → %s (%dx%d)"
                  % (out / "game_grab.png", img.width, img.height), flush=True)
        except Exception as exc:  # noqa: BLE001
            print("[diag] 截图失败：%s" % exc, flush=True)

    def _diag_cursor(self) -> None:
        """连读 15 秒鼠标位置（物理像素），供「量坐标」用。"""
        try:
            import time as _t
            import screen_clicker as sc
            import ctypes
            from ctypes import wintypes

            class _P(ctypes.Structure):
                _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

            last = None
            for i in range(60):
                p = _P()
                ctypes.windll.user32.GetCursorPos(ctypes.byref(p))
                cur = (int(p.x), int(p.y))
                if cur != last:
                    print("[cursor] %d %s" % (i, cur), flush=True)
                    last = cur
                else:
                    print("[cursor] %d %s (没动)" % (i, cur), flush=True)
                _t.sleep(0.25)
        except Exception as exc:  # noqa: BLE001
            print("[cursor] 失败：%s" % exc, flush=True)

    def _diag_sv_bubble_watch(self) -> None:
        """盯 20 秒气泡：每 1.5 秒看一次，打印白块的框 + 认到的字。"""
        try:
            import time as _t
            import screen_clicker as sc
            hwnd = sc.find_game_window()
            rect = (sc.client_rect(hwnd) or sc._window_rect(hwnd)) if hwnd else None
            print("[bub] rect=%r" % (rect,), flush=True)
            for i in range(14):
                txt = sc.sv_bubble_read(rect, log=lambda m: None)
                print("[bub] %2d %r" % (i, txt), flush=True)
                if txt:
                    break
                _t.sleep(1.5)
        except Exception as exc:  # noqa: BLE001
            print("[bub] 失败：%s" % exc, flush=True)

    def _diag_sv_chat(self) -> None:
        """聊天排障：打开记录、读对话、打印最后几句。"""
        try:
            import screen_clicker as sc
            hwnd = sc.find_game_window()
            rect = (sc.client_rect(hwnd) or sc._window_rect(hwnd)) if hwnd else None
            print("[chatdiag] rect=%r" % (rect,), flush=True)
            rows = sc.sv_chat_read(rect, log=lambda m: print(m, flush=True))
            for who, txt in rows[-15:]:
                print("[chatdiag] %s | %s" % (who, txt), flush=True)
            print("[chatdiag] last_npc=%r" % (sc.sv_chat_last_npc(rect),), flush=True)
            print("[chatdiag] bubble=%r" % (sc.sv_bubble_read(rect, log=lambda m: print(m, flush=True)),), flush=True)
        except Exception as exc:  # noqa: BLE001
            print("[chatdiag] 失败：%s" % exc, flush=True)

    # ---------------- 和娜洛聊天（2026-12-13） ----------------
    def _on_sv_status(self, text: str) -> None:
        """主线程：聊天线程要求冒一句状态（不念，别吵到游戏里的对话）。"""
        txt = str(text or "")
        # 2026-12-18 老大：快速对话里发「回这封星念」，只有他发的消息、没有她的回复。
        # sig_sv_status 是星念快回 worker 专用的，这里除了冒泡，也写进快速对话记录。
        try:
            chat = getattr(self, "chat", None)
            if chat is not None and txt:
                chat._add_history("assistant", txt)
                chat._render()
        except Exception as exc:  # noqa: BLE001
            print("[chat] 星念快回写快速对话失败：%s" % exc, flush=True)
        try:
            self.say(txt, priority=1, immediate=True)
        except Exception as exc:  # noqa: BLE001
            print("[naluo] 状态气泡失败：%s" % exc, flush=True)

    def _sv_anim_running(self) -> bool:
        """联动动作（读星念/写星念/点赞花笺…）是不是还在播（没到剪辑尾）。"""
        try:
            if not getattr(self, "_anim_hold", False):
                return False
            if not self.frames:
                return False
            clip_end = self._clip_end or len(self.frames)
            return self.frame_idx < clip_end
        except Exception:  # noqa: BLE001
            return False

    def _start_sv_anim(self, action: str, variant: str) -> None:
        if getattr(self, "_exercise", False):
            return
        if action not in self.actions:
            action = "random"
        if variant and not any(variant in name for name, _f in self.actions.get(action, [])):
            # 指定了变体但动作库里没有（还没做/被精简掉）→ 不播，别乱播成别的动作
            return
        if variant:
            self.play(action, variant=variant, once=True)
        else:
            self.play(action, once=True)
        self._anim_hold = True

    def _next_sv_anim(self) -> None:
        """上一段联动动作播完了，接排队的下一段。"""
        try:
            q = getattr(self, "_sv_anim_queue", None)
            if not q:
                return
            action, variant = q.pop(0)
            self._start_sv_anim(action, variant)
        except Exception as exc:  # noqa: BLE001
            print("[anim] 联动排队动作失败：%s" % exc, flush=True)

    def _on_sv_anim(self, action: str, variant: str) -> None:
        """主线程：后台线程让桌宠播一个动作（读星念/写星念/点赞花笺…）。

        正在播一段联动动作时**不打断**：排进队列，等这段播完再接上
        （2026-12-15 晚 老大：送花笺点完送花没播完就被说话/下一段读星念打断了）。
        """
        if getattr(self, "_exercise", False):
            return
        if getattr(self, "_sing", None):
            return
        try:
            if action not in self.actions:
                action = "random"
            if self._sv_anim_running():
                self._sv_anim_queue.append((action, variant))
                print("[anim] 联动动作排队：%s/%s" % (action, variant), flush=True)
                return
            self._sv_anim_queue = []
            self._start_sv_anim(action, variant)
        except Exception as exc:  # noqa: BLE001
            print("[anim] 联动动作失败：%s" % exc, flush=True)

    def start_sv_chat(self, topic: str = "") -> None:
        """菜单「娜洛聊天」→ 带上老大填的主题（可空）开聊。"""
        cfg = self.svmenu.cfg
        self._sv_chat_cmd({"sv_chat": "start",
                           "rounds": int(cfg.get("rounds", 30)),
                           "public": bool(cfg.get("public", True)),
                           "topic": str(topic or "")})

    # ---------------- 星念：老大喊一句，她写回应（只填不寄，2026-12-15 晚） ----------------
    _MAIL_REPLY_CMDS = (
        "回应这个星念", "回应这封星念", "回应一下这个星念", "回应一下这封星念", "回应这封",
        "回这个星念", "回这封星念", "回一下这个星念", "回一下这封星念", "回这一封星念",
        "回复这个星念", "回复这封星念", "回复这封", "回一下这封",
        "给这个星念回", "给这封星念回", "帮这个星念回应", "帮她回应这个", "帮老大回这个星念",
        "写个回应", "写一个回应", "写个回复", "写一个回复", "替她回应", "帮她回这封", "回一下它",
        "回星念", "回应星念", "回复星念",
    )
    _MAIL_REPLY_SHORT = ("回这个", "回这封", "回应这个", "回应这封", "回复这个", "回复这封",
                         "回一下", "帮回一下", "写回应")

    def is_mail_reply_command(self, text: str) -> bool:
        """老大发的是不是「让桌宠回应屏幕上的星念」这句。"""
        t = str(text or "").strip().replace(" ", "")
        if not t:
            return False
        if any(k in t for k in self._MAIL_REPLY_CMDS):
            return True
        core = t.strip("，。！？!?、,.…~～ ")
        return core in self._MAIL_REPLY_SHORT

    def start_sv_quick_reply(self) -> None:
        """读当前屏幕上的星念 → 想一句回应 → 填进回应框（**不寄出**）。"""
        if getattr(self, "_mail_quick_busy", False):
            self.sig_sv_status.emit("我还在写上一封星念呢。")
            return
        self._mail_quick_busy = True
        self._clip_mute_for_mail("星念回应")
        try:
            threading.Thread(target=self._sv_quick_reply_worker, daemon=True,
                             name="pet-mail-quick").start()
        except Exception:  # noqa: BLE001
            self._mail_quick_busy = False
            self.sig_sv_status.emit("星念回应没开起来。")

    def _sv_quick_reply_worker(self) -> None:
        def _bubble(msg: str) -> None:
            try:
                self.sig_sv_status.emit(msg)
            except Exception:  # noqa: BLE001
                pass

        try:
            import screen_clicker as sc
            import sv_chat
            if getattr(self, "_mail_busy", False):
                _bubble("寄念柜还在跑，等它跑完再叫我写。")
                return
            hwnd = sc.find_sv_game_window()
            rect = (sc.client_rect(hwnd) or sc._window_rect(hwnd)) if hwnd else None
            if not rect:
                _bubble("没找到星布谷地窗口，先把游戏打开。")
                return
            if not sc.sv_focus_game(rect, log=lambda *a: None):
                _bubble("星布谷地没在前台，先点一下游戏窗口再叫我。")
                return
            _bubble("好，我看看这封星念……")
            in_editor = bool(sc.sv_find_text(rect, "请写下您的回应", (0.55, 0.20, 1.0, 0.60))
                             or sc.sv_find_text(rect, "已回应！寄出", (0.55, 0.76, 1.0, 0.96)))
            reading = bool(sc.sv_find_text(rect, "回应星念", (0.58, 0.70, 0.95, 0.96)))
            if not in_editor and not reading:
                _bubble("现在没停在星念界面——先点开一封星念，或者点「回应星念」再叫我。")
                return
            if reading and not in_editor:
                # 点「回应星念」进编辑页（OCR 点字中心；认不出按坐标 0.755,0.833 兜底）
                if not sc.sv_click_text(rect, "回应星念", (0.58, 0.70, 0.95, 0.96),
                                        log=lambda *a: None):
                    sc.click_at(rect[0] + int((rect[2] - rect[0]) * 0.755),
                                rect[1] + int((rect[3] - rect[1]) * 0.833))
                time.sleep(1.6)
                in_editor = bool(sc.sv_find_text(rect, "请写下您的回应", (0.55, 0.20, 1.0, 0.60))
                                 or sc.sv_find_text(rect, "已回应！寄出", (0.55, 0.76, 1.0, 0.96)))
                if not in_editor:
                    _bubble("点「回应星念」没进到回应页，先不写了。")
                    return
            # 读卡片文字：回应编辑页在左页；「回应星念」阅读页在右页
            if in_editor:
                rows = sc._lp_rows(rect, (0.38, 0.28, 0.66, 0.88), 2) or []
            else:
                rows = sc._lp_rows(rect, (0.58, 0.24, 0.95, 0.92), 2) or []
            card = "\n".join(str(r[0] or "").strip() for r in rows if str(r[0] or "").strip())
            if not card:
                _bubble("星念上的字我没认出来，先不写了。")
                return
            c = sv_chat.NaluoChat(self)
            reply = c._ask_mail_reply(card)
            if not reply:
                _bubble("没想出回应，等会儿再叫我。")
                return
            ok = sc.sv_mail_fill(rect, reply, log=lambda *a: None)
            if ok:
                print("[mailquick] 写好了（没寄）：%s" % reply[:60], flush=True)
                try:
                    if LIFE_MEMORY is not None:
                        LIFE_MEMORY.record_activity(
                            "starnote", "帮老大写了一封星念回应（填好了，没寄出去）",
                            detail=reply[:300], channel="pet", source="self", importance=0.5)
                except Exception:  # noqa: BLE001
                    pass
                msg = "写好回应了，没寄出去——你看看行不行。\n「%s」" % reply
                _bubble(msg)
                try:
                    sv_chat.say_voice("写好回应啦，没有寄出去，你看看行不行。")
                except Exception:  # noqa: BLE001
                    pass
            else:
                _bubble("回应没填进去（粘贴后没看到字），先不写了。")
        except Exception as exc:  # noqa: BLE001
            print("[mailquick] 失败：%s" % exc, flush=True)
            _bubble("星念回应没弄成，待会儿再试。")
        finally:
            self._mail_quick_busy = False

    def start_sv_mailbox(self, limit=None, force_my=False, write=None, only_my=False) -> None:
        """寄念柜：读一封星念、按官方要求回一句、寄出（右上角 ✉ 按钮）。"""
        if getattr(self, "_mail_busy", False):
            self.say("寄念柜这边还在忙，等我弄完这封。", priority=1, immediate=True)
            return
        self._mail_busy = True
        self._mail_cancel = threading.Event()
        self._clip_mute_for_mail("寄念柜")
        # 2026-12-19：寄念柜运行期间要一直盯住星布谷地。先给老大一个即时回应，
        # 后台线程把窗口钉住（截图不会再退化成抓桌面，按键也不会发去别的程序）。
        self.say("收到，我去翻翻寄念柜。", priority=1, immediate=True)

        def _run() -> None:
            ok = False
            try:
                try:
                    if LIFE_MEMORY is not None:
                        LIFE_MEMORY.record_activity(
                            "starnote", "去寄念柜翻星念、准备回应", channel="pet",
                            source="self", importance=0.42)
                except Exception:  # noqa: BLE001
                    pass
                import sv_chat
                import screen_clicker as _sc
                _sc.sv_pin_window(_sc.find_sv_game_window() or None)
                cfg = self.svmenu.cfg
                lim = int(limit) if limit else int(cfg.get("mail_limit", 20))
                wflag = bool(cfg.get("mail_write", True)) if write is None else bool(write)
                ok = sv_chat.mailbox_reply(
                    self, limit=lim,
                    write=wflag,
                    force_my=bool(force_my),
                    only_my=bool(only_my),
                    cancel=self._mail_cancel, log=print)
                try:
                    if ok and LIFE_MEMORY is not None:
                        LIFE_MEMORY.record_activity(
                            "starnote", "去寄念柜回应星念，完成了", channel="pet",
                            source="self", importance=0.5)
                except Exception:  # noqa: BLE001
                    pass
            except Exception as exc:  # noqa: BLE001
                print("[mail] 出错：%s" % exc, flush=True)
            finally:
                try:
                    import screen_clicker as _sc
                    _sc.sv_pin_window(None)
                except Exception:
                    pass
                self._mail_busy = False
            # 冒泡/语音统一由 mailbox_reply 里的 say_voice 出，这里不再重复发（老大：别两个气泡）

        threading.Thread(target=_run, daemon=True).start()

    def cancel_sv_mailbox(self) -> None:
        """再点一下寄念柜 = 停下。"""
        ev = getattr(self, "_mail_cancel", None)
        if ev is not None:
            ev.set()
        self.say("寄念柜先停这儿啦。", priority=1, immediate=True)

    def show_svalbard_menu(self) -> None:
        """聊天框里说「打开星布谷地菜单」→ 右上角菜单重新出来。"""
        try:
            ok = bool(self.svmenu.reveal())
            if ok:
                self.say("菜单给你打开啦，在右上角。", priority=1, immediate=True)
            else:
                self.say("星布谷地没开着，菜单先不显示。", priority=1, immediate=True)
        except Exception as exc:  # noqa: BLE001
            print("[svmenu] 打开失败：%s" % exc, flush=True)

    def _sv_chat_cmd(self, cmd: dict) -> None:
        action = str(cmd.get("sv_chat") or "")
        try:
            if self.naluo is None:
                from sv_chat import NaluoChat
                self.naluo = NaluoChat(self)
        except Exception as exc:  # noqa: BLE001
            print("[naluo] 模块起不来：%s" % exc, flush=True)
            return
        if action == "start":
            if self.naluo.running():
                self.say("已经在跟她聊啦。", priority=1, immediate=True)
                print("[naluo] 已经在聊，忽略重复 start", flush=True)
                return
            if getattr(self, "sparxie", None) is not None and self.sparxie.running():
                _cur = str(self.sparxie.target or "火花")
                _cur_label = "花火和火花" if _cur == "花火+火花" else _cur
                self.say("先等我和%s聊完嘛。" % _cur_label, priority=1, immediate=True)
                print("[naluo] 游戏角色聊天进行中，不重复开一场", flush=True)
                return
            # 模式只有公开/私密两种，严格以设置为准；直接调用若没带 public，就沿用设置面板保存值，绝不自动猜。
            pub = cmd.get("public")
            if pub is None:
                try:
                    pub = bool(self.svmenu.cfg.get("public", False))
                except Exception:  # noqa: BLE001
                    pub = False
            ok = self.naluo.start(int(cmd.get("rounds") or 30),
                                  speak=bool(cmd.get("speak", True)),
                                  public=bool(pub),
                                  topic=str(cmd.get("topic") or ""))
            print("[naluo] 开始聊天：%s（念=%s，模式=%s）" % (
                ok, bool(cmd.get("speak", True)), "公开" if bool(pub) else "私密"), flush=True)
            if ok:
                # 2026-12-26 老大：娜洛聊天整场都用剪贴板粘她的话，不能反被她自己的回复触发。
                self._clip_mute_for_mail("娜洛聊天")
                try:
                    if LIFE_MEMORY is not None:
                        LIFE_MEMORY.record_activity(
                            "naluo", "开始和娜洛聊天（%s）" % ("公开" if bool(pub) else "私密"),
                            channel="naluo", source="self", importance=0.42)
                except Exception:  # noqa: BLE001
                    pass
                self.say("我去找娜洛聊会儿。", priority=1, immediate=True)
        elif action == "stop":
            if self.naluo.running():
                self.naluo.stop(farewell=True)
                try:
                    if LIFE_MEMORY is not None:
                        LIFE_MEMORY.record_activity(
                            "naluo", "和娜洛聊天结束", channel="naluo",
                            source="self", importance=0.4)
                except Exception:  # noqa: BLE001
                    pass
                self.say("好，那我不聊了。", priority=1, immediate=True)
                print("[naluo] 停止聊天", flush=True)
            else:
                # 没在聊就别乱插一句（老大可能只是在跟桌宠说话）
                print("[naluo] 收到停止，但本来就没在聊", flush=True)
        elif action == "status":
            st = self.naluo.status()
            print("[naluo] 状态：%s" % json.dumps(st, ensure_ascii=False), flush=True)
            self.say("聊了 %d 句，读到她 %d 段。" % (st.get("said", 0), st.get("got", 0)),
                     priority=1, immediate=True)

    def _train_chat_cmd(self, cmd: dict) -> None:
        """《列车贪吃派对》火花/花火聊天：{"train_chat":"start|stop|status","npc":"..."}。"""
        action = str(cmd.get("train_chat") or "")
        try:
            if self.sparxie is None:
                from train_chat import TrainChat
                self.sparxie = TrainChat(self)
        except Exception as exc:  # noqa: BLE001
            print("[trainchat] 模块起不来：%s" % exc, flush=True)
            self.say("游戏聊天模块没起来…", priority=1, immediate=True)
            return
        if action == "start":
            if self.sparxie.running():
                _cur = str(self.sparxie.target or "火花")
                _cur_label = "花火和火花" if _cur == "花火+火花" else _cur
                self.say("已经在跟%s聊啦。" % _cur_label, priority=1, immediate=True)
                print("[trainchat] 已经在聊，忽略重复 start", flush=True)
                return
            if self.naluo is not None and self.naluo.running():
                self.say("先等我和娜洛聊完嘛。", priority=1, immediate=True)
                print("[trainchat] 娜洛聊天进行中，不重复开一场", flush=True)
                return
            target = str(cmd.get("npc") or "火花")
            label = "花火和火花" if target == "花火+火花" else target
            ok = self.sparxie.start(int(cmd.get("rounds") or 20),
                                    speak=bool(cmd.get("speak", True)),
                                    topic=str(cmd.get("topic") or ""),
                                    target=target)
            print("[trainchat] 开始聊天：%s（念=%s，目标=%s）" % (
                ok, bool(cmd.get("speak", True)), target), flush=True)
            if ok:
                self._clip_mute_for_mail("和%s聊天" % label)
                try:
                    if LIFE_MEMORY is not None:
                        LIFE_MEMORY.record_activity(
                            "train_chat", "开始在《列车贪吃派对》和%s聊天" % label,
                            channel="train_chat", source="self", importance=0.42,
                            refs={"target": target, "game": "列车贪吃派对"})
                except Exception:  # noqa: BLE001
                    pass
                self.say("我去找%s聊会儿。" % label, priority=1, immediate=True)
            else:
                self.say(self.sparxie.last_error or "现在没开起来。", priority=1, immediate=True)
        elif action == "stop":
            if self.sparxie.running():
                _cur = str(self.sparxie.target or "火花")
                _cur_label = "花火和火花" if _cur == "花火+火花" else _cur
                self.sparxie.stop(farewell=True)
                try:
                    if LIFE_MEMORY is not None:
                        LIFE_MEMORY.record_activity(
                            "train_chat", "和%s聊天结束" % _cur_label, channel="train_chat",
                            source="self", importance=0.4, refs={"target": _cur})
                except Exception:  # noqa: BLE001
                    pass
                self.say("好，不跟%s聊了。" % _cur_label, priority=1, immediate=True)
                print("[trainchat] 停止聊天", flush=True)
            else:
                print("[trainchat] 收到停止，但本来就没在聊", flush=True)
        elif action == "status":
            st = self.sparxie.status()
            print("[trainchat] 状态：%s" % json.dumps(st, ensure_ascii=False), flush=True)
            st_label = st.get("target_label") or ("花火和火花" if st.get("target") == "花火+火花" else st.get("target") or "火花")
            self.say("和%s聊了 %d 句，读到她 %d 段。" % (
                st_label, st.get("said", 0), st.get("got", 0)),
                     priority=1, immediate=True)

    def _diag_train_read(self) -> None:
        """排障：只读当前《列车贪吃派对》的输入框和对话回顾，不发消息。"""
        try:
            import train_screen as ts
            print("[train] %s" % ts.debug_status().replace("\n", "\n[train] "), flush=True)
        except Exception as exc:  # noqa: BLE001
            print("[train] 读窗口状态失败：%s" % exc, flush=True)

    def _diag_sv_mail_fill(self, text: str) -> None:
        try:
            import screen_clicker as sc
            hwnd = sc.find_game_window()
            rect = (sc.client_rect(hwnd) or sc._window_rect(hwnd)) if hwnd else None
            if not rect:
                print("[mail] 没找到游戏窗口", flush=True)
                return
            ok = sc.sv_mail_fill(rect, text, log=print)
            print("[mail] 粘贴完成 → %s" % ok, flush=True)
        except Exception as exc:  # noqa: BLE001
            print("[mail] 失败：%s" % exc, flush=True)

    def _diag_sv_mail_topic_test(self) -> None:
        import time as _t
        import screen_clicker as sc
        hwnd = sc.find_game_window()
        rect = (sc.client_rect(hwnd) or sc._window_rect(hwnd)) if hwnd else None
        if not rect:
            print("[mail] 没找到游戏窗口", flush=True)
            return
        if not sc.sv_focus_game(rect, log=print):
            print("[mail] 游戏没在前台", flush=True)
            return
        # 若在阅读页先退出
        if sc.sv_find_text(rect, "回应星念", (0.30, 0.66, 1.0, 0.96)):
            sc.hotkey(["esc"], scan=True)
            _t.sleep(1.2)
        # 进寄写（不写）
        if not sc.sv_click_text(rect, "寄写星念", (0.55, 0.30, 1.0, 0.65), log=print):
            sc.click_at(rect[0] + int((rect[2] - rect[0]) * 0.676),
                        rect[1] + int((rect[3] - rect[1]) * 0.675))
        _t.sleep(2.5)
        sc._sv_debug_grab(rect, "topic_before")
        # 每个话题由 sv_mail_pick_topic 自己点交换键展开（这里不要再预开，会把它关掉）
        for topic in ("生活", "爱好", "情感"):
            ok = sc.sv_mail_pick_topic(rect, topic, log=print)
            print("[topic] 选 %s ok=%s" % (topic, ok), flush=True)
            sc._sv_debug_grab(rect, "topic_%s" % {"生活": "life", "爱好": "hobby", "情感": "emo"}[topic])
            _t.sleep(0.8)
        sc.hotkey(["esc"], scan=True)
        print("[topic] 测完，已退出（没写没发）", flush=True)

    def _diag_sv_newyear_ui(self) -> None:
        """2027-01-01 排障：在宠物进程里打开编辑页并切页签，只截图/OCR，不写不发。"""
        import time as _t
        import screen_clicker as sc
        hwnd = sc.find_sv_game_window()
        rect = (sc.client_rect(hwnd) or sc._window_rect(hwnd)) if hwnd else None
        if not hwnd or not rect:
            print("[newyear-diag] 没找到星布谷地窗口", flush=True)
            return
        if not sc.sv_focus_game(rect, log=print):
            print("[newyear-diag] 游戏没在前台", flush=True)
            return
        try:
            opened = sc.sv_mail_open_newyear_editor(rect, log=print)
            print("[newyear-diag] 打开新年寄望编辑页=%s" % opened, flush=True)
            sc._sv_debug_grab(rect, "diag_newyear_event_editor_20270101")
            switched = sc.sv_mail_switch_daily_tab(rect, log=print)
            print("[newyear-diag] 切日常=%s" % switched, flush=True)
            _t.sleep(1.0)
            sc._sv_debug_grab(rect, "diag_newyear_daily_editor_20270101")
            try:
                tabs = sc._lp_rows(rect, (0.60, 0.06, 0.95, 0.24), 2) or []
                print("[newyear-diag] 顶部OCR=%r" % "".join(str(r[0] or "") for r in tabs),
                      flush=True)
                body = sc._lp_rows(rect, (0.60, 0.30, 0.95, 0.75), 2) or []
                print("[newyear-diag] 正文OCR=%r"
                      % " | ".join(str(r[0] or "") for r in body), flush=True)
                print("[newyear-diag] newyear_editor_open=%s compose_editor_open=%s tab_visible=%s"
                      % (sc.sv_mail_newyear_editor_open(rect),
                         sc.sv_mail_compose_editor_open(rect), sc.sv_mail_tab_visible(rect)),
                      flush=True)
            except Exception as exc:  # noqa: BLE001
                print("[newyear-diag] OCR 失败：%s" % exc, flush=True)
            sc.sv_mail_goto_main(rect, log=print)
            sc._sv_debug_grab(rect, "diag_newyear_after_close_20270101")
            print("[newyear-diag] 测完，已回主界面（没写没发）", flush=True)
        except Exception as exc:  # noqa: BLE001
            print("[newyear-diag] 失败：%s" % exc, flush=True)

    def _diag_sv_mail_my(self) -> None:
        try:
            import time as _t
            import screen_clicker as sc
            hwnd = sc.find_game_window()
            rect = (sc.client_rect(hwnd) or sc._window_rect(hwnd)) if hwnd else None
            if not rect:
                print("[mail] 没找到游戏窗口", flush=True)
                return
            if not sc.sv_focus_game(rect, log=print):
                print("[mail] 游戏没在前台", flush=True)
                return
            sc.sv_mail_my_open(rect, log=print)
            sc._sv_debug_grab(rect, "mail_my_list")
            if not sc.sv_mail_red_click(rect, log=print):
                sc.sv_mail_my_first(rect, log=print)
            _t.sleep(1.5)
            sc._sv_debug_grab(rect, "mail_my_read")
            sc.sv_mail_flower(rect, log=print)
            _t.sleep(1.0)
            sc._sv_debug_grab(rect, "mail_my_done")
        except Exception as exc:  # noqa: BLE001
            print("[mail] 我的星念失败：%s" % exc, flush=True)

    def _diag_sv_mail_reply(self, text: str) -> None:
        try:
            import screen_clicker as sc
            hwnd = sc.find_game_window()
            rect = (sc.client_rect(hwnd) or sc._window_rect(hwnd)) if hwnd else None
            if not rect:
                print("[mail] 没找到游戏窗口", flush=True)
                return
            ok = sc.sv_mail_reply(rect, text, log=print)
            print("[mail] 回应寄出 → %s" % ok, flush=True)
        except Exception as exc:  # noqa: BLE001
            print("[mail] 失败：%s" % exc, flush=True)

    def _diag_click_text(self, word: str, box) -> None:
        try:
            import screen_clicker as sc
            hwnd = sc.find_game_window()
            rect = (sc.client_rect(hwnd) or sc._window_rect(hwnd)) if hwnd else None
            if not rect:
                print("[mail] 没找到游戏窗口", flush=True)
                return
            sc.sv_focus_game(rect, log=print)
            ok = sc.sv_click_text(rect, word, box, log=print)
            print("[mail] 点 %s → %s" % (word, ok), flush=True)
        except Exception as exc:  # noqa: BLE001
            print("[mail] 失败：%s" % exc, flush=True)

    def _diag_sv_escape(self) -> None:
        try:
            import time as _t
            import screen_clicker as sc
            from sv_chat import NaluoChat
            hwnd = sc.find_game_window()
            rect = (sc.client_rect(hwnd) or sc._window_rect(hwnd)) if hwnd else None
            if not rect:
                print("[escape] 没找到游戏窗口", flush=True)
                return
            print("[escape] before=%s" % sc.sv_on_order_menu(rect), flush=True)
            c = NaluoChat(self)
            ok = c._ensure_no_order_menu(sc, rect)
            _t.sleep(0.5)
            print("[escape] closed=%s after=%s" % (ok, sc.sv_on_order_menu(rect)), flush=True)
        except Exception as exc:  # noqa: BLE001
            print("[escape] 失败：%s" % exc, flush=True)

    def _diag_sv_paste(self, text: str, do_click: bool) -> None:
        """排障：面板开着时，粘贴到底进不进输入框（可先点一下 / 不点）。"""
        try:
            import time as _t
            import screen_clicker as sc
            hwnd = sc.find_game_window()
            rect = (sc.client_rect(hwnd) or sc._window_rect(hwnd)) if hwnd else None
            if not rect:
                print("[paste] 没找到游戏窗口", flush=True)
                return
            sc.focus_hwnd(hwnd)
            _t.sleep(0.3)
            panel = sc.sv_hist_panel_visible(rect)
            print("[paste] 面板=%s 文本=%r click=%s" % (panel, text, do_click), flush=True)
            before = sc.sv_panel_input_text_px(rect) if panel else -1
            if do_click:
                if panel:
                    fx, fy = sc.SV_PANEL_INPUT_PT
                else:
                    fx, fy = 0.50, 0.93
                sc.click_at(int(rect[0] + (rect[2] - rect[0]) * fx),
                            int(rect[1] + (rect[3] - rect[1]) * fy))
                _t.sleep(0.4)
            sc.hotkey(["ctrl", "a"], scan=True)
            _t.sleep(0.1)
            sc.hotkey(["backspace"], scan=True)
            _t.sleep(0.2)
            sc.set_clipboard_text(text)
            _t.sleep(0.2)
            sc.hotkey(["ctrl", "v"], scan=True)
            _t.sleep(1.0)
            after = sc.sv_panel_input_text_px(rect) if panel else -1
            img = sc.crop_game(rect)
            if img is not None:
                img.save(str(BASE_DIR / "_diag" / "sv_paste_probe.png"))
            print("[paste] 白字像素 前=%s 后=%s 进去=%s" % (
                before, after, (after > before + 20) if panel else "?"), flush=True)
        except Exception as exc:  # noqa: BLE001
            print("[paste] 失败：%s" % exc, flush=True)
            import traceback
            traceback.print_exc()

    def _diag_sv_naluo(self) -> None:
        """排障：开聊天条、读画面气泡、翻聊天记录（结果打日志 + 存 _diag/sv_naluo_probe.png）。"""
        try:
            import time as _t
            import screen_clicker as sc
            hwnd = sc.find_game_window()
            rect = (sc.client_rect(hwnd) or sc._window_rect(hwnd)) if hwnd else None
            print("[svprobe] hwnd=%s rect=%r" % (hex(hwnd or 0), rect), flush=True)
            if not rect:
                print("[svprobe] 没找到游戏窗口", flush=True)
                return
            sc.focus_hwnd(hwnd)
            _t.sleep(0.4)
            print("[svprobe] 聊天条开着=%s" % sc.sv_chat_open(rect), flush=True)
            if not sc.sv_chat_ensure_open(rect, log=lambda m: print(m, flush=True)):
                print("[svprobe] 聊天条没开成", flush=True)
            img = sc.crop_game(rect)
            if img is not None:
                p = BASE_DIR / "_diag" / "sv_naluo_probe.png"
                img.save(str(p))
                print("[svprobe] 截图 → %s" % p, flush=True)
            bubbles = sc.sv_air_bubbles(rect, log=lambda m: print(m, flush=True))
            for b in bubbles:
                print("[svprobe] %s | %s | %r" % (b["who"], b["box"], b["text"]), flush=True)
            print("[svprobe] tail=%r" % (sc.sv_npc_tail(rect, log=lambda m: None),), flush=True)
            # 面板也存一张（公共房间里别人的话长什么样，靠这张看）
            if sc._sv_hist_open(rect, log=lambda m: print(m, flush=True)):
                p2 = BASE_DIR / "_diag" / "sv_naluo_hist.png"
                img2 = sc.crop_game(rect)
                if img2 is not None:
                    img2.save(str(p2))
                    print("[svprobe] 记录面板截图 → %s" % p2, flush=True)
            rows = sc.sv_chat_read(rect, log=lambda m: print(m, flush=True), close=True)
            for who, txt in rows[-12:]:
                print("[svprobe] hist %s | %s" % (who, txt), flush=True)
        except Exception as exc:  # noqa: BLE001
            print("[svprobe] 失败：%s" % exc, flush=True)
            import traceback
            traceback.print_exc()

    def _diag_sv_scan(self) -> None:
        """星布谷地：把「主标题那一块」的原始 OCR 行和「左边一列卡池」都打出来。"""
        try:
            import screen_clicker as sc
            hwnd = sc.find_game_window()
            rect = (sc.client_rect(hwnd) or sc._window_rect(hwnd)) if hwnd else None
            print("[svdiag] hwnd=%s rect=%r title=%r" % (
                hex(hwnd or 0), rect, sc.window_title(hwnd) if hwnd else ""), flush=True)
            print("[svdiag] on_gacha=%s title=%r" % (sc.sv_on_gacha(rect),
                                                     sc.sv_title(rect)), flush=True)
            for _s in (2, 3):
                _rows = sc._lp_rows(rect, sc.SV_TITLE_BOX, _s) if rect else []
                print("[svdiag] title rows x%d = %r" % (_s, _rows[:8]), flush=True)
            print("[svdiag] cards=%r" % (sc.sv_cards(rect),), flush=True)
        except Exception as exc:  # noqa: BLE001
            print("[svdiag] 失败：%s" % exc, flush=True)

    def _diag_lp_probe(self) -> None:
        """蓝色星原：现在在不在观测页、这一页是哪个池（2026-12-12 加的排障口子）。

        用法：往 cmd.jsonl 写 `{"diag": "lp_probe"}` → out.log 里出现
        `[lpdiag] on_gacha=… info=…`。
        """
        try:
            import screen_clicker as sc
            hwnd = sc.find_game_window()
            rect = (sc.client_rect(hwnd) or sc._window_rect(hwnd)) if hwnd else None
            print("[lpdiag] hwnd=%s rect=%r title=%r" % (
                hex(hwnd or 0), rect, sc.window_title(hwnd) if hwnd else ""), flush=True)
            # `{"diag": "lp_probe", "esc": 1}`：先按一下 Esc（扫描码）再探，直接在菜单页上量坐标
            _esc = int(self._lp_probe_esc or 0)
            print("[lpdiag] before_marks=%r" % (sc.lp_menu_marks(rect),), flush=True)
            if _esc and rect:
                for _ in range(_esc):
                    sc.hotkey(["esc"], scan=True)
                    time.sleep(1.3)
                print("[lpdiag] after_esc_marks=%r" % (sc.lp_menu_marks(rect),), flush=True)
            else:
                print("[lpdiag] after_esc_marks=（没按 Esc）", flush=True)
            print("[lpdiag] on_gacha=%s" % sc.lp_on_gacha(rect), flush=True)
            print("[lpdiag] menu_marks=%r" % (sc.lp_menu_marks(rect),), flush=True)
            if rect:
                try:
                    _m = sc.crop_game(sc._win_frac(rect, *sc.LP_MENU_BOX))
                    if _m is not None:
                        _m.save(str(BASE_DIR / "_diag" / "lp_menu_box.png"))
                except Exception:  # noqa: BLE001
                    pass
            for _w, _box in (("观测一次", sc.LP_BOTTOM_BOX), ("观测十次", sc.LP_BOTTOM_BOX),
                             ("观测", sc.LP_LOGO_BOX)):
                try:
                    _crop = sc.crop_game(sc._win_frac(rect, *_box)) if rect else None
                    if _crop is not None:
                        try:
                            _crop.save(str(BASE_DIR / "_diag" / (
                                "lp_crop_%s.png" % ("logo" if _w == "观测" else "bottom"))))
                        except Exception:  # noqa: BLE001
                            pass
                    _rows = sc.ocr_rows_in_image(_crop, None, 2) if _crop is not None else []
                    print("[lpdiag] %r box=%r crop=%r rows=%r has=%s" % (
                        _w, _box, None if _crop is None else _crop.size, _rows,
                        sc._ocr_has(rect, _w, region=_box)), flush=True)
                except Exception as _e:  # noqa: BLE001
                    print("[lpdiag] %r 出错：%s" % (_w, _e), flush=True)
            print("[lpdiag] info=%r" % (sc.lp_page_info(rect),), flush=True)
            print("[lpdiag] title=%r" % (sc.lp_title_text(rect),), flush=True)
            # 抽按钮的位置（只算不点：抽一次要花钱，真机验证交给老大点头）
            for _n in (10, 1):
                try:
                    print("[lpdiag] pull_target(%d)=%r" % (
                        _n, sc.lp_pull_target(rect, times=_n)), flush=True)
                except Exception as _e:  # noqa: BLE001
                    print("[lpdiag] pull_target(%d) 出错：%s" % (_n, _e), flush=True)
            # 直接按颜色找那个金色「观测十次」按钮，量它的屏幕位置（排障用）
            try:
                _box = sc._win_frac(rect, *sc.LP_BOTTOM_BOX)
                _crop = sc.crop_game(_box)
                if _crop is not None:
                    _crop.save(str(BASE_DIR / "_diag" / "lp_btn_crop.png"))
                    _px = _crop.load()
                    _xs, _ys = [], []
                    for _y in range(_crop.height):
                        for _x in range(_crop.width):
                            _r, _g, _b = _px[_x, _y]
                            if _r > 175 and _g > 130 and _b < 120 and (_r - _b) > 70:
                                _xs.append(_x)
                                _ys.append(_y)
                    if _xs:
                        _bx = (min(_xs), min(_ys), max(_xs), max(_ys))
                        print("[lpdiag] 金色按钮 bbox(crop)=%r size=%r 屏幕中心=(%d,%d)" % (
                            _bx, _crop.size,
                            _box[0] + (_bx[0] + _bx[2]) // 2,
                            _box[1] + (_bx[1] + _bx[3]) // 2), flush=True)
                    else:
                        print("[lpdiag] 没扫到金色（crop=%r）" % (_crop.size,), flush=True)
            except Exception as _e:  # noqa: BLE001
                print("[lpdiag] 找金色按钮出错：%s" % _e, flush=True)
        except Exception as exc:  # noqa: BLE001
            print("[lpdiag] 失败：%s" % exc, flush=True)

    def _diag_hsr_scan(self) -> None:
        """在**她自己的进程里**扫星铁左边那列卡池（只有她的点击才进得去游戏）。

        用法：`{"diag": "hsr_scan"}` → 结果写 `_diag/hsr_scan.txt`。
        """
        try:
            import screen_clicker as sc

            out = BASE_DIR / "_diag"
            out.mkdir(exist_ok=True)
            hwnd = sc.find_game_window()
            if not hwnd:
                print("[diag] 没找到游戏窗口", flush=True)
                return
            sc.focus_hwnd(hwnd)
            time.sleep(0.8)
            rect = sc.client_rect(hwnd)
            lines = []
            base = sc.hsr_page_name(rect)
            lines.append("起点: %s  client=%s" % (base, rect))
            print("[diag] 起点 %s" % base, flush=True)
            # 老大 2026-11-25 07:4x：**别乱点**——只点「卡池4」，看它落在哪一格
            x5, y5 = sc.hsr_tab_point(rect, 5)
            sc.click_at(x5, y5)
            time.sleep(1.0)
            lines.append("  先到联动页：%s" % sc.hsr_page_name(rect))
            x4, y4 = sc.hsr_inner_point(rect, 4)
            sc.click_at(x4, y4)
            time.sleep(1.0)
            lines.append("  点卡池4 (%d,%d) -> %s" % (x4, y4, sc.hsr_page_name(rect)))
            img = sc.grab_window(sc.find_game_window()) if False else None
            from PIL import ImageGrab
            cr = sc.client_rect(sc.find_game_window())
            ImageGrab.grab(bbox=(cr[0], cr[1], cr[2], cr[3])).resize((960, 540)).save(
                str(out / "hsr_inner4.png"))
            (out / "hsr_scan.txt").write_text("\n".join(lines), encoding="utf-8")
            print("[diag] 扫描写完：%s" % (out / "hsr_scan.txt"), flush=True)
        except Exception as exc:  # noqa: BLE001
            print("[diag] hsr_scan 失败：%s" % exc, flush=True)

    def _diag_hsr_cards(self) -> None:
        """验证「三张竖卡横排」（愚戏众星）的卡点：外1 → 三张竖卡 → 三条竖条，各读一遍名牌。

        用法：`{"diag": "hsr_cards"}` → 结果写 `_diag/hsr_cards.txt`。
        """
        try:
            import screen_clicker as sc

            out = BASE_DIR / "_diag"
            out.mkdir(exist_ok=True)
            hwnd = sc.find_game_window()
            if not hwnd:
                print("[diag] 没找到游戏窗口", flush=True)
                return
            sc.focus_hwnd(hwnd)
            time.sleep(0.8)
            rect = sc.client_rect(hwnd)
            lines = []

            def _snap() -> str:
                return "页名=%s | 名牌=%s" % (sc.hsr_page_name(rect), sc.hsr_char_name(rect))

            lines.append("起点: " + _snap())
            lines.append("  抬头: %s" % sc.hsr_header_text(rect)[:28])
            x, y = sc.hsr_tab_point(rect, 1)
            sc.click_at(x, y)
            time.sleep(1.0)
            lines.append("外1 (%d,%d) -> %s" % (x, y, _snap()))
            for idx, cx, cy in sc.hsr_inner_points(rect, "card"):
                sc.click_at(cx, cy)
                time.sleep(1.0)
                lines.append("竖卡%d (%d,%d) -> %s" % (idx, cx, cy, _snap()))
            for idx, cx, cy in sc.hsr_inner_points(rect, "strip"):
                sc.click_at(cx, cy)
                time.sleep(1.0)
                lines.append("竖条%d (%d,%d) -> %s" % (idx, cx, cy, _snap()))
            (out / "hsr_cards.txt").write_text("\n".join(lines), encoding="utf-8")
            for ln in lines:
                print("[diag] " + ln, flush=True)
        except Exception as exc:  # noqa: BLE001
            print("[diag] hsr_cards 失败：%s" % exc, flush=True)

    def _diag_asr_restart(self) -> None:
        """杀掉 9881 上的旧 ASR 服务（换引擎/换模型后用）。

        用法：`{"diag": "asr_restart"}` → 找到 LISTENING 9881 的 PID，taskkill /F。
        网关的 AsrGuard 会在 20 秒内按 `asr_guard.launch`（新配置）重新拉起来。
        """
        import subprocess

        try:
            out = subprocess.run(["netstat", "-ano"], capture_output=True, text=True,
                                 timeout=10).stdout or ""
        except Exception as exc:  # noqa: BLE001
            print("[diag] netstat 失败：%s" % exc, flush=True)
            return
        pids = set()
        for line in out.splitlines():
            if ":9881" in line and "LISTENING" in line.upper():
                parts = line.split()
                if parts and parts[-1].isdigit():
                    pids.add(parts[-1])
        if not pids:
            print("[diag] 9881 上没有在听的服务（不用杀）", flush=True)
            return
        for pid in pids:
            r = subprocess.run(["taskkill", "/F", "/PID", pid],
                               capture_output=True, text=True)
            print("[diag] taskkill %s -> %s %s" % (pid, r.returncode,
                                                  (r.stdout or r.stderr).strip()[:80]),
                  flush=True)

    def _restart_self(self) -> None:
        """她自己重启自己（改完 py 用）：`{"restart_self": true}`。

        走过的弯路，别再来一遍：
          1. `{"open": "…\\restart_pet.bat"}` → ShellExecute 起 .bat，Windows 弹
             「打开文件 - 安全警告（无法验证发布者）」，要人手点「运行」，点之前线程一直堵着
             → 看着就是「她答应了但没动」；
          2. 改成 `Popen(["cmd","/c",bat], DETACHED_PROCESS|NO_WINDOW)` → cmd 没控制台，
             直接 exit 1，bat 一个字都没执行。
        所以现在**不起 bat**：直接起一个新的 python（继承管理员），自己等 1.5 秒退出。
        新进程那边的 `_single_instance()` 会等旧进程死掉再接手。
        """
        import subprocess

        self._restarting = True      # 重启不算「关掉」，网关和 TTS 别跟着死
        log_path = str(BASE_DIR / "out.log")
        try:
            # 用 pythonw 起，别弹控制台窗口（老大 2026-12-13 报「一直跳 python 窗口」）
            exe = sys.executable
            if exe.lower().endswith("python.exe"):
                cand = exe[:-len("python.exe")] + "pythonw.exe"
                if os.path.exists(cand):
                    exe = cand
            out = open(log_path, "a", encoding="utf-8", errors="replace")
            subprocess.Popen([exe, str(BASE_DIR / "paopao_pet.py")],
                             cwd=str(BASE_DIR),
                             stdin=subprocess.DEVNULL, stdout=out, stderr=out,
                             close_fds=True,
                             creationflags=0x00000008 | 0x00000200)   # DETACHED|NEW_GROUP
            out.close()
            # 事件循环要是被卡住，QTimer 不会触发——2 秒后让系统强杀自己，保证新进程能接手
            try:
                subprocess.Popen(
                    ["cmd", "/c", "ping -n 3 127.0.0.1 >nul & taskkill /f /pid %d" % os.getpid()],
                    creationflags=0x08000000)          # CREATE_NO_WINDOW
            except Exception:  # noqa: BLE001
                pass
            print("[restart] 起了新进程，自己 1.5 秒后退出", flush=True)
        except Exception as exc:  # noqa: BLE001
            print("[restart] 重启失败：%s" % exc, flush=True)
            return
        QTimer.singleShot(1500, self._quit_hard)

    def _quit_hard(self) -> None:
        """老老实实退出（重启时用：要保证 pid 锁文件被清掉，新进程才接得上）。"""
        try:
            self._quit()
        finally:
            QApplication.quit()

    # ---------------- 菜单（桌面右键 / 桌宠托盘 共用一份） ----------------
    #
    # 2026-11-26 老大要的：「在桌面右键桌宠的选项和桌宠托盘的选项同步一下」。
    # 所以两处**不再是两份手写菜单**，都调 `_build_pet_menu()`。
    # 网关托盘的「桌宠」子菜单是另一份（bubble_host.TrayMenu），名字/顺序/动作
    # 跟这里必须一模一样（改一边记得改另一边；两边都写了同样的注释）。
    MENU_SCALES = (50, 60, 72, 85, 100, 125)

    def _menu_play_action(self, action: str, name: str) -> None:
        """右键「动作 → 分类 → 具体动作」：点一下直接播这个变体，不等随机、不被忙状态挡住。"""
        try:
            act = str(action or "")
            nm = str(name or "")
            if not any(vn == nm for vn, _frames in self.actions.get(act, []) or []):
                print("[menu-action] 动作不在了：%s/%s" % (act, nm), flush=True)
                return
            if self._probe_active():
                self._exit_probe()
            # 手动预览优先：直接 play，不经过 _apply_cmd 的忙时拦截；once 播完自然回待机。
            self.play(act, variant=nm, once=True)
            print("[menu-action] 立即播放：%s/%s" % (act, nm), flush=True)
        except Exception as exc:  # noqa: BLE001
            print("[menu-action] 播放失败：%s" % exc, flush=True)

    def _add_actions_menu(self, parent_menu: QMenu) -> QMenu:
        """在右键菜单加「动作」子菜单：分类 → 具体动作（当前真正装了的才列）。"""
        cat = ACTION_MENU.load_catalog()
        root = parent_menu.addMenu(str(cat.get("label") or "动作"))
        parent_menu._action_root = root
        try:
            groups = ACTION_MENU.groups_for(self.actions)
        except Exception as exc:  # noqa: BLE001
            groups = []
            print("[menu-action] 读分类失败：%s" % exc, flush=True)
        submenus, leaf_actions = [], []
        for group in groups:
            sub = root.addMenu(str(group["name"]))
            submenus.append(sub)
            for it in group["items"]:
                act_name, variant = str(it["act"]), str(it["name"])
                a = sub.addAction(variant)
                leaf_actions.append(a)
                a.triggered.connect(lambda _checked=False, ac=act_name, nm=variant: self._menu_play_action(ac, nm))
        # PySide 的 addMenu/addAction 返回的 Python wrapper 必须保活；否则临时 wrapper 被回收后
        # 对应 C++ 菜单会被一起删掉（离屏测试实测：只剩空分类名，点不到具体动作）。
        parent_menu._action_submenus = submenus
        parent_menu._action_leaves = leaf_actions
        return root

    # 2026-12-22 老大：把唱歌内置进桌宠，不依赖 DSH 唱歌插件页面。
    # 歌库仍是 %USERPROFILE%\.dsh\dsh-singinglab\songs（学歌的成果），但播放/歌词气泡/表演动作全由桌宠自己的 MCI + _sing_tick 完成。
    def _add_sing_menu(self, parent_menu: QMenu) -> QMenu:
        root = parent_menu.addMenu("唱歌")
        parent_menu._sing_menu = root
        root.aboutToShow.connect(lambda r=root: self._fill_sing_menu(r))
        self._fill_sing_menu(root)
        return root

    def _fill_sing_menu(self, root: QMenu) -> None:
        try:
            root.clear()
            acts = []
            a = root.addAction("🎤 唱歌界面")
            a.triggered.connect(lambda _=False: self._menu_sing_ui())
            acts.append(a)
            a = root.addAction("学一首新歌…")
            a.triggered.connect(lambda _=False: self._menu_study_dialog())
            acts.append(a)
            st = self._study_snapshot()
            if st.get("status") == "running":
                a = root.addAction("⏳ 正在学：《%s》 %s…" % (st.get("title") or st.get("query") or "?", st.get("label") or "准备"))
                a.setEnabled(False)
                acts.append(a)
            root.addSeparator()
            a = root.addAction("♪ 随便唱一首")
            a.triggered.connect(lambda _=False: self._menu_sing_start(""))
            acts.append(a)
            root.addSeparator()
            songs = self._sing_songs()
            if not songs:
                a = root.addAction("（歌库还没有歌）")
                a.setEnabled(False)
                acts.append(a)
            for s in songs:
                title = str(s.get("title") or s.get("id") or "唱歌")
                artist = str(s.get("artist") or "").strip()
                a = root.addAction("《%s》%s" % (title, ("  · " + artist) if artist else ""))
                a.triggered.connect(lambda _=False, sid=str(s.get("id") or title): self._menu_sing_start(sid))
                acts.append(a)
            root.addSeparator()
            a = root.addAction("⏹ 停止唱歌")
            a.setEnabled(bool(getattr(self, "_sing", None)))
            a.triggered.connect(lambda _=False: self._menu_sing_stop())
            acts.append(a)
            root._sing_actions = acts  # PySide wrapper 保活
        except Exception as exc:  # noqa: BLE001
            print("[menu-sing] 填唱歌菜单失败：%s" % exc, flush=True)

    def _menu_sing_ui(self) -> None:
        """右键「唱歌」→ 唱歌界面：打开小游戏里的唱片架/播放器/学歌页（不是桌宠本地 MCI 唱歌）。"""
        def run() -> None:
            try:
                body = json.dumps({"kind": "sing"}, ensure_ascii=False).encode()
                req = urllib.request.Request(
                    GATEWAY_URL + "/game/open", data=body,
                    headers={"Content-Type": "application/json"})
                with urllib.request.urlopen(req, timeout=5) as resp:
                    data = json.loads((resp.read().decode("utf-8", "replace") or "{}"))
                if data.get("ok"):
                    print("[menu] 唱歌界面：请网关打开", flush=True)
                else:
                    print("[menu] 唱歌界面没打开：%s" % (data.get("error") or data), flush=True)
                    self.say("唱歌界面没打开，网关那边没回话…", priority=1)
            except Exception as exc:  # noqa: BLE001
                print("[menu] 唱歌界面没打开：%s" % exc, flush=True)
                self.say("网关没在跑，唱歌界面开不了。", priority=1)

        threading.Thread(target=run, daemon=True, name="menu-sing-ui").start()

    def _menu_sing_start(self, q: str = "") -> None:
        """右键「唱歌」→ 直接让桌宠内置播放：MCI 出歌 + 唱歌动作轮换 + 歌词气泡，不需要 DSH 页面在放。"""
        try:
            if getattr(self, "_probe_active", lambda: False)():
                self._exit_probe()
            hit = self._sing_find(str(q or ""))
            if not hit:
                self.say("歌库里还没找到能唱的歌…先去学一首吧。" if q else "歌库还是空的，先让我学一首嘛。", priority=1, immediate=True)
                return
            cur = getattr(self, "_sing", None)
            if cur and cur.get("remote"):
                self._sing_remote_exit("本地点歌")
            ok = self._sing_start(hit)
            if not ok:
                self.say("这首今天嗓子打不开…换一首试试？", priority=1, immediate=True)
        except Exception as exc:  # noqa: BLE001
            print("[menu-sing] 开唱失败：%s" % exc, flush=True)

    def _menu_sing_stop(self) -> None:
        try:
            st = getattr(self, "_sing", None)
            if not st:
                return
            if st.get("remote"):
                self._sing_remote_exit("老大点了停止")
                return
            anim = str(st.get("anim") or "")
            self._sing_now_write(st, False)
            self._sing_stop_audio()
            self._sing = None
            if self.current == "random" and self._cur_variant == anim:
                self.play("idle")
            self.hide_say_bubble()
            print("[sing] 手动停止：%s" % str(st.get("title") or ""), flush=True)
            try:
                if LIFE_MEMORY is not None:
                    LIFE_MEMORY.record_activity(
                        "sing", "停止唱歌：《%s》" % (st.get("title") or "歌"),
                        channel="pet", source="self", importance=0.4)
            except Exception:  # noqa: BLE001
                pass
        except Exception as exc:  # noqa: BLE001
            print("[menu-sing] 停止失败：%s" % exc, flush=True)

    # ---- 2026-12-22 内置学歌（不依赖 DSH 唱歌插件）：bili 搜歌/解析链接 → yt-dlp → sing_native_engine/prepare.py ----
    def _study_get_engine(self):
        eng = getattr(self, "_study_engine", None)
        if eng is None:
            eng = SING_STUDIO.NativeSingStudio(SINGLAB_HOME)
            self._study_engine = eng
        return eng

    def _study_snapshot(self) -> dict:
        try:
            return self._study_get_engine().snapshot()
        except Exception:  # noqa: BLE001
            return {}

    def start_native_learn(self, query: str, autoplay: bool = True, source: str = "menu") -> str:
        """老大给歌名/链接：桌宠自己后台学。返回马上要说的话。"""
        q = str(query or "").strip()
        if not q:
            return "要学哪首呀？告诉我歌名，或者贴个B站链接～"
        eng = self._study_get_engine()
        cur = eng.snapshot()
        if cur.get("status") == "running":
            return "本鲸鱼娘还在学《%s》呢，等这首学完再学下一首～" % (cur.get("title") or cur.get("query") or "歌")
        try:
            ok = eng.start(q, autoplay=bool(autoplay))
        except Exception as exc:  # noqa: BLE001
            print("[study] 启动失败：%s" % exc, flush=True)
            return "学歌没开起来…%s" % str(exc)[:80]
        if not ok:
            return "现在学不了歌，等一会儿再试试～"
        self._study_shown_phase = "resolving"
        self._study_seen_serial = 0
        print("[study] 桌宠内置学歌：%r（source=%s，autoplay=%s）" % (q, source, autoplay), flush=True)
        try:
            if LIFE_MEMORY is not None:
                LIFE_MEMORY.record_activity(
                    "study", "开始学新歌：%s" % q[:100], channel="pet", source="self",
                    importance=0.45)
        except Exception:  # noqa: BLE001
            pass
        return "好，本鲸鱼娘自己去学《%s》啦…学会就唱给你听～" % q

    def _menu_study_dialog(self) -> None:
        try:
            from PySide6.QtWidgets import QInputDialog
            text, ok = QInputDialog.getText(self, "学一首新歌", "输入歌名，或者粘贴 B 站视频链接（BV号也行）：", QLineEdit.Normal, "")
            if not ok:
                return
            q = str(text or "").strip()
            if not q:
                return
            # 已经会的歌不必再学：直接开唱
            hit = self._sing_find(q) if not re.search(r"BV[0-9A-Za-z]{10}|https?://", q) else None
            if hit:
                self._menu_sing_start(str(hit.get("id") or ""))
                return
            reply = self.start_native_learn(q, autoplay=True, source="menu")
            if reply:
                self.say(reply, priority=1, immediate=True)
        except Exception as exc:  # noqa: BLE001
            print("[study] 学歌对话框失败：%s" % exc, flush=True)

    def _study_tick(self) -> None:
        """主线程轮询内置学歌状态：阶段变了冒个气泡；学会→报喜并按设置自动开唱；失败→说明原因。"""
        try:
            eng = getattr(self, "_study_engine", None)
            if eng is None:
                return
            st = eng.snapshot()
            status = st.get("status")
            if status == "idle":
                return
            serial = int(st.get("serial") or 0)
            if status == "running":
                try:
                    # 2026-12-28：小游戏「唱歌」通过 study_native_state.json 看学歌进度，
                    # 每一步之间可能几十秒，主循环在这里刷新心跳，网页就不会误判成失联。
                    eng.publish_state()
                except Exception:  # noqa: BLE001
                    pass
                ph = str(st.get("phase") or "")
                if ph != getattr(self, "_study_shown_phase", None):
                    self._study_shown_phase = ph
                    title = str(st.get("title") or st.get("query") or "这首歌")
                    label = str(st.get("label") or "准备")
                    if ph == "resolving":
                        self._show_say("🔎 去找《%s》…" % title, 1, False, 3500)
                    elif ph == "downloading":
                        self._show_say("📥 找到《%s》啦，正在把歌带回来…" % title, 1, False, 3500)
                    elif ph == "preparing":
                        self._show_say("🎵 学歌中：%s…" % label, 1, False, 4000)
                return
            if serial == getattr(self, "_study_seen_serial", 0):
                return
            self._study_seen_serial = serial
            if status == "done":
                title = str(st.get("title") or "新歌")
                sid = str(st.get("songId") or "")
                print("[study] 主线程收到学会：%s (%s)" % (title, sid), flush=True)
                try:
                    if LIFE_MEMORY is not None:
                        LIFE_MEMORY.record_activity(
                            "study", "学会了新歌《%s》" % title, channel="pet", source="self",
                            importance=0.55, refs={"song": sid})
                except Exception:  # noqa: BLE001
                    pass
                self._show_say("🎉 学会《%s》啦～" % title, 1, False, 5000)
                self._room_jot("学会了一首新歌《%s》。" % title)
                if st.get("autoplay"):
                    hit = self._sing_find(sid or title)
                    if hit:
                        self._sing_start(hit)
            elif status == "failed":
                title = str(st.get("title") or st.get("query") or "这首歌")
                err = str(st.get("error") or "不知道哪里卡住了")
                print("[study] 主线程收到失败：%s / %s" % (title, err), flush=True)
                try:
                    if LIFE_MEMORY is not None:
                        LIFE_MEMORY.record_activity(
                            "study", "没学会《%s》：%s" % (title, err[:100]), channel="pet",
                            source="self", importance=0.4)
                except Exception:  # noqa: BLE001
                    pass
                self._show_say("😵 《%s》没学成…%s" % (title, err[:90]), 1, False, 7000)
                try:
                    self.say("《%s》没学成…%s" % (title, err[:60]), priority=1, immediate=True)
                except Exception:  # noqa: BLE001
                    pass
        except Exception as exc:  # noqa: BLE001
            print("[study] tick err：%s" % exc, flush=True)

    def _build_pet_menu(self) -> QMenu:
        menu = QMenu(self)
        menu.addAction("打开聊天", self._menu_chat)
        menu.addAction("小游戏", self._menu_games)
        self._add_sing_menu(menu)
        # 2026-12-09 老大：收的东西 / 刚才在干什么 / 我的提醒，合成一个「记录」
        rec = menu.addMenu("记录")
        rec.addAction("她收的东西…", self._open_inbox_dialog)
        rec.addAction("刚才在干什么…", self._show_facts)
        rec.addAction("我的提醒…", self._reminders_dialog)
        rec.addAction("她的待办…", self._todos_dialog)
        menu._rec_menu = rec
        # 她自己玩（控制电脑）：开关走网关 /selfplay
        selfplay_act = menu.addAction("她自己玩（控制电脑）")
        selfplay_act.setCheckable(True)
        selfplay_act.setChecked(self._selfplay_on())
        selfplay_act.toggled.connect(self._set_selfplay)
        menu._selfplay_act = selfplay_act
        ex_act = menu.addAction("陪本鲸鱼娘锻炼")
        ex_act.setCheckable(True)
        ex_act.setChecked(bool(getattr(self, "_exercise", False)))
        ex_act.toggled.connect(lambda on: self._set_exercise(bool(on), reason="menu"))
        menu._ex_act = ex_act
        hb_act = menu.addAction("悬停快捷条")
        hb_act.setCheckable(True)
        hb_act.setChecked(bool(getattr(self, "_hover_enabled", True)))
        hb_act.toggled.connect(self._set_hoverbar_enabled)
        menu._hoverbar_act = hb_act
        self._add_actions_menu(menu)
        size_menu = menu.addMenu("大小")
        size_acts = {}
        for pct in self.MENU_SCALES:
            act = size_menu.addAction("%d%%" % pct)
            act.setCheckable(True)
            act.setChecked(abs(self.scale - pct / 100.0) < 0.005)
            act.triggered.connect(lambda _=False, v=pct / 100.0: self.set_scale(v))
            size_acts[pct] = act
        menu.addSeparator()
        cap = menu.addAction("直播采集窗（全屏透明）")
        cap.setCheckable(True)
        cap.setChecked(bool(self.capture_on))
        cap.toggled.connect(self.set_capture)
        menu.addSeparator()
        menu.addAction("显示 / 隐藏", self._toggle)
        menu.addSeparator()
        menu.addAction("退出桌宠", self._quit)
        # 打开之前把勾选对齐当前状态（采集窗可能被指令改过、大小可能被 state 改过）
        menu._cap_act = cap
        menu._size_acts = size_acts
        menu.aboutToShow.connect(lambda m=menu: self._refresh_pet_menu(m))
        return menu

    def _selfplay_on(self) -> bool:
        try:
            import urllib.request as _u
            with _u.urlopen(GATEWAY_URL + "/selfplay", timeout=1.2) as r:
                return bool(json.loads(r.read().decode("utf-8", "replace")).get("enabled"))
        except Exception:  # noqa: BLE001
            return False

    def _set_selfplay(self, on: bool) -> None:
        try:
            import urllib.request as _u
            url = GATEWAY_URL + "/selfplay?enabled=" + ("1" if on else "0")
            with _u.urlopen(url, timeout=3) as r:
                st = json.loads(r.read().decode("utf-8", "replace"))
            if not on and (st.get("stopping") or st.get("enabled")):
                self.say("好，等本鲸鱼娘把手上这步收个尾就回来坐着。", priority=1)
            else:
                self.say("好，我自己去玩会儿。" if on else "行，我回来坐着。", priority=1)
            # 马上刷新一下右上角小条：请求收尾时它还应该显示“正在收尾：…”
            self._selfplay_tick()
        except Exception as exc:  # noqa: BLE001
            print("[selfplay] 切换失败：%s" % exc, flush=True)

    def _refresh_pet_menu(self, menu: QMenu) -> None:
        sp_act = getattr(menu, "_selfplay_act", None)
        if sp_act is not None:
            sp_act.blockSignals(True)
            sp_act.setChecked(self._selfplay_on())
            sp_act.blockSignals(False)
        ex_act = getattr(menu, "_ex_act", None)
        if ex_act is not None:
            ex_act.blockSignals(True)
            ex_act.setChecked(bool(getattr(self, "_exercise", False)))
            ex_act.blockSignals(False)
        hb_act = getattr(menu, "_hoverbar_act", None)
        if hb_act is not None:
            hb_act.blockSignals(True)
            hb_act.setChecked(bool(getattr(self, "_hover_enabled", True)))
            hb_act.blockSignals(False)
        cap = getattr(menu, "_cap_act", None)
        if cap is not None:
            cap.blockSignals(True)
            cap.setChecked(bool(self.capture_on))
            cap.blockSignals(False)
        clip_act = getattr(menu, "_clip_act", None)
        if clip_act is not None:
            clip_act.setEnabled(bool(getattr(self, "_clip_candidate", "")))
        for pct, act in getattr(menu, "_size_acts", {}).items():
            act.blockSignals(True)
            act.setChecked(abs(self.scale * 100.0 - pct) < 1.0)
            act.blockSignals(False)

    def _menu_say(self) -> None:
        self.say("本鲸鱼娘在呢。")

    def _menu_chat(self) -> None:
        """打开对话窗口（小游戏窗口里的「对话窗口」页）。"""
        def run() -> None:
            try:
                body = json.dumps({"kind": "chat"}, ensure_ascii=False).encode()
                req = urllib.request.Request(
                    GATEWAY_URL + "/game/open", data=body,
                    headers={"Content-Type": "application/json"})
                urllib.request.urlopen(req, timeout=3).read()
                print("[menu] 对话窗口：请网关打开", flush=True)
            except Exception as exc:  # noqa: BLE001
                print("[menu] 对话窗口没打开：%s" % exc, flush=True)
                self.say("网关没在跑，聊天窗口开不了。", priority=1)

        threading.Thread(target=run, daemon=True, name="menu-chat").start()

    def _menu_games(self) -> None:
        """打开小游戏窗口。

        窗口住在气泡小工（网关那个进程）里，桌宠这边只能请网关去开：
        POST /game/open → 网关经 IPC 让小工 `{"cmd":"game"}`。
        放后台线程，别在右键菜单里卡住界面（3 秒超时够用了）。
        """
        def run() -> None:
            try:
                body = json.dumps({"kind": ""}, ensure_ascii=False).encode()
                req = urllib.request.Request(
                    GATEWAY_URL + "/game/open", data=body,
                    headers={"Content-Type": "application/json"})
                with urllib.request.urlopen(req, timeout=15) as resp:
                    data = json.loads((resp.read().decode("utf-8", "replace") or "{}"))
                if data.get("ok"):
                    print("[menu] 小游戏窗口：请网关打开", flush=True)
                else:
                    print("[menu] 小游戏没打开：%s" % (data.get("error") or data), flush=True)
                    self.say("小游戏界面没打开，网关那边没回话…", priority=1)
            except Exception as exc:  # noqa: BLE001
                print("[menu] 小游戏没打开：%s" % exc, flush=True)
                self.say("小游戏界面没打开，网关那边没回话…", priority=1)

        threading.Thread(target=run, daemon=True, name="menu-game").start()

    # ---------------- 托盘 / 状态 ----------------
    def _tray_pixmap(self) -> QPixmap:
        # 先用专门的图标；没有才退回素材帧
        if ICON_PNG.is_file():
            pix = QPixmap(str(ICON_PNG))
            if not pix.isNull():
                return pix.scaled(64, 64, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        if not self.frames:
            return QPixmap()
        pix = QPixmap(str(self.frames[0]))
        return pix.scaled(64, 64, Qt.KeepAspectRatio, Qt.SmoothTransformation) if not pix.isNull() else pix

    def _tray_icon(self) -> QIcon:
        # 优先用 ICO：里面有多档尺寸，1.25 倍缩放下 Qt 能自己挑 24/32 那档
        if ICON_FILE.is_file():
            ic = QIcon(str(ICON_FILE))
            if not ic.isNull():
                return ic
        pix = self._tray_pixmap()
        return QIcon(pix) if not pix.isNull() else QIcon()

    def _build_tray(self) -> None:
        self.tray = QSystemTrayIcon(self._tray_icon(), self)
        self.tray.setToolTip("泡泡桌宠")
        # 跟桌面右键同一份（2026-11-26 同步）
        menu = self._build_pet_menu()
        self.cap_act = getattr(menu, "_cap_act", None)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(
            lambda reason: self._toggle() if reason == QSystemTrayIcon.Trigger else None)
        self.tray.show()
        self._tray_timer = QTimer(self)
        self._tray_timer.timeout.connect(self._sync_tray_visibility)
        self._tray_timer.start(10000)
        QTimer.singleShot(600, self._sync_tray_visibility)

    def _gateway_alive(self) -> bool:
        try:
            with urllib.request.urlopen("http://127.0.0.1:9888/health", timeout=0.35) as resp:
                return int(getattr(resp, "status", 0)) == 200
        except Exception:
            return False

    def _sync_tray_visibility(self) -> None:
        """网关活着时用网关那个托盘（它带模式/语音/桌宠入口），自己隐藏；
        网关没起时露出来，保证桌宠还能单独用。"""
        alive = self._gateway_alive()
        state = "gateway" if alive else "self"
        if alive and self.tray.isVisible():
            self.tray.hide()
        elif not alive and not self.tray.isVisible():
            self.tray.show()
        if state != getattr(self, "_tray_state", ""):
            self._tray_state = state
            print("[tray] 网关%s，托盘交给%s" % ("在线" if alive else "离线",
                                              "网关" if alive else "桌宠"), flush=True)
            try:
                with open(r"D:\app1\paopao_pet\tray_state.txt", "w", encoding="utf-8") as f:
                    f.write("%s %s\n" % (state, "visible" if self.tray.isVisible() else "hidden"))
            except OSError:
                pass

    def _toggle(self) -> None:
        if self.isVisible():
            if getattr(self, "_exercise", False):
                self._set_exercise(False, reason="hide")
            self.hide()
            self.bubble.hide()
            self._stage_sync()
        else:
            self.show()
            self._raise_stack()
            self._stage_sync()
            self.greet_on_open(delay_ms=0)

    # ---------------- 每次打开：轮换出场动画 + 按时段/好久不见的预存语音（1 小时防重复） ----------------
    OPEN_GREET_ANIM = "出场问好"      # 旧默认，目录缺失时兼容
    OPEN_GREET_FILE = BASE_DIR / "open_greeting.json"
    OPEN_GREET_ASSET_DIR = BASE_DIR / "open_greetings"   # 其中 audio/*.wav 是预存音频
    OPEN_GREET_COOLDOWN_SEC = 3600.0
    OPEN_GREET_AWAY_SEC = 3 * 86400.0

    def _open_greet_load(self) -> dict:
        try:
            d = json.loads(self.OPEN_GREET_FILE.read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else {}
        except Exception:  # noqa: BLE001
            return {}

    def _open_greet_save(self, d: dict) -> None:
        try:
            tmp = str(self.OPEN_GREET_FILE) + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(d, f, ensure_ascii=False, indent=1)
            os.replace(tmp, str(self.OPEN_GREET_FILE))
        except Exception as exc:  # noqa: BLE001
            print("[greet] 存问候状态失败：%s" % exc, flush=True)

    def _open_greeting_anim_pool(self) -> list:
        """开场的候选动画（目录清单 ∩ 现在真实装了的动作；精确同名，别子串串台）。"""
        cat = OPEN_GREETING.load_catalog(BASE_DIR)
        wanted = [str(x) for x in (cat.get("animations") or [])]
        acts = getattr(self, "actions", {}) or {}
        have = {str(name) for act in ("random", "move", "click", "turn")
                for name, _frames in (acts.get(act) or [])}
        return [n for n in wanted if n in have]

    def _pick_open_greeting_anim(self):
        """洗牌袋随机：每轮把可用出场动画各演一次，跨轮也不连着重复。"""
        pool = self._open_greeting_anim_pool()
        if not pool:
            anim = self._find_anim(self.OPEN_GREET_ANIM)
            return anim
        st = self._open_greet_load()
        name, bag = OPEN_GREETING.choose_animation(
            pool, set(pool), str(st.get("last_greet_anim") or ""),
            st.get("greet_anim_bag") if isinstance(st.get("greet_anim_bag"), list) else [], random)
        if not name:
            return None
        st["greet_anim_bag"] = bag
        st["last_greet_anim"] = name
        st["last_greet_anim_at"] = time.time()
        self._open_greet_save(st)
        acts = getattr(self, "actions", {}) or {}
        for act in ("random", "move", "click", "turn"):
            for aname, _frames in (acts.get(act) or []):
                if aname == name:
                    return act, aname
        return None

    def _pick_open_greeting(self, now: float) -> tuple[str, str]:
        """按上次打开时间决定「好久不见」还是时段问候；同一个小时只发一次气泡/语音。

        文本和语音都来自 open_greetings.json 的同一批条目；返回 (text, 预存wav绝对路径)。
        这里只读已经落盘的音频，不调用任何在线/现场 TTS。
        """
        st = self._open_greet_load()
        try:
            prev_seen = float(st.get("last_seen_at") or 0.0)
        except Exception:  # noqa: BLE001
            prev_seen = 0.0
        gap = (now - prev_seen) if prev_seen > 0 else 0.0
        st["last_seen_at"] = float(now)
        st["last_seen_local"] = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now))
        try:
            last_greet = float(st.get("last_greet_at") or 0.0)
        except Exception:  # noqa: BLE001
            last_greet = 0.0
        if last_greet > 0 and now - last_greet < self.OPEN_GREET_COOLDOWN_SEC:
            self._open_greet_save(st)
            print("[greet] 1 小时内已问候过（%.0f 秒前），这次只放出现动画" % (now - last_greet), flush=True)
            return "", ""
        slot = OPEN_GREETING.slot_for(now, gap)
        cat = OPEN_GREETING.load_catalog(BASE_DIR)
        recent = st.get("recent_greet_voice_ids") if isinstance(st.get("recent_greet_voice_ids"), list) else []
        entry, recent = OPEN_GREETING.choose_voice(cat, slot, self.OPEN_GREET_ASSET_DIR, recent, random)
        if not entry:
            self._open_greet_save(st)
            print("[greet] 预存问候语音缺失（%s 档没有可播的 wav）——不现场合成，这次只放动画" % slot, flush=True)
            return "", ""
        text = str(entry.get("text") or "")
        audio_path = str((self.OPEN_GREET_ASSET_DIR / str(entry.get("file"))).resolve())
        voice_id = str(entry.get("id") or "")
        st["last_greet_at"] = float(now)
        st["last_greet_text"] = text
        st["last_greet_voice_id"] = voice_id
        st["recent_greet_voice_ids"] = recent
        self._open_greet_save(st)
        print("[greet] 问候（上次 %.1f 小时前，%s 档）：%s" % ((gap / 3600.0) if prev_seen else 0.0, slot, text), flush=True)
        return text, audio_path

    def _open_greeting_play_audio(self, seq: int, path: str) -> None:
        """直接播预存的 wav（异步立即出声）；绝不在这里调 TTS/网关 /say 现场合成。"""
        if seq != getattr(self, "_open_greet_seq", 0) or not path:
            return
        try:
            if not os.path.isfile(path) or os.path.getsize(path) <= 1024:
                print("[greet] 预存语音文件不可用（不现场合成）：%s" % path, flush=True)
                return
            if winsound is None:
                print("[greet] winsound 不可用，预存语音没播成：%s" % path, flush=True)
                return
            winsound.PlaySound(str(path), winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
            print("[greet] 预存语音直接播放：%s" % os.path.basename(path), flush=True)
        except Exception as exc:  # noqa: BLE001
            print("[greet] 预存语音播放失败：%s" % exc, flush=True)

    def greet_on_open(self, delay_ms: int = 0) -> None:
        """每次打开都要调用：轮换一个出场动画；预存气泡/语音 1 小时内最多一次。

        2026-12-22 老大：一出现就立马播开场，别先做个别的动作一半再被打断。
        delay_ms<=0 时当场同步起动画（不再经QTimer排队），调用发生在 show() 之后、
        事件循环/随机小动作定时器之前；首帧就是开场动画的第0帧。正延时仍留给特殊调用。
        """
        seq = int(getattr(self, "_open_greet_seq", 0) or 0) + 1
        self._open_greet_seq = seq

        def _fire() -> None:
            if seq != getattr(self, "_open_greet_seq", 0):
                return
            if getattr(self, "_exercise", False):
                return
            # 1) 出场动画每次都放：从候选里洗牌袋随机选，一轮不重复、跨轮不连播同一个
            anim = self._pick_open_greeting_anim()
            if anim:
                try:
                    self._start_sv_anim(anim[0], anim[1])
                    print("[greet] 出场动画：%s" % anim[1], flush=True)
                except Exception as exc:  # noqa: BLE001
                    print("[greet] 出场动画失败：%s" % exc, flush=True)
            else:
                print("[greet] 没找到「%s」动作，先跳过动画" % self.OPEN_GREET_ANIM, flush=True)
            # 2) 按时间/几天没见选预存语音和同一句气泡；1小时冷却只挡气泡+语音，不挡动画
            try:
                text, audio_path = self._pick_open_greeting(time.time())
            except Exception as exc:  # noqa: BLE001
                print("[greet] 选问候失败：%s" % exc, flush=True)
                text, audio_path = "", ""
            if text:
                self.say(text, priority=1, immediate=True)
                self._open_greeting_play_audio(seq, audio_path)

        if int(delay_ms) <= 0:
            _fire()
        else:
            QTimer.singleShot(int(delay_ms), _fire)

    def _load_state(self) -> None:
        try:
            st = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            self.scale = float(st.get("scale", DEFAULT_SCALE))
            self._pos = (int(st["x"]), int(st["y"]))
            # 直播采集窗默认开着：它不可见、穿透鼠标，只是给 OBS 一个能抓的整屏画布
            self._capture_want = bool(st.get("capture", True))
            self._clip_watch = bool(st.get("clip_watch", getattr(self, "_clip_watch", True)))
            self._hover_enabled = bool(st.get("hoverbar", True))
        except Exception:
            self._pos = None
            self._capture_want = True

    def _place_initial(self) -> None:
        if getattr(self, "_pos", None):
            self.move(*self._pos)
        else:
            screen = QApplication.primaryScreen().availableGeometry()
            self.move(screen.right() - self.vb[2] - 40, screen.bottom() - self.vb[3] - 20)
        # 上一次可能是在探头姿态里关掉的：别让她一开机就大半在屏幕外
        screen = QApplication.primaryScreen().geometry()
        v = self._current_vb()
        x = max(screen.left() - v[0] + 40, min(self.x(), screen.right() - v[2] - 40))
        if x != self.x():
            self.move(int(x), self.y())

    def _save_state(self) -> None:
        try:
            # 探头时窗口是被「推出去」的，存那个位置下次开机她会有一半在屏外
            x, y = self.x(), self.y()
            if self._probe_active() and self._edge_restore_x is not None:
                x, y = self._edge_restore_x, self._edge_restore_y
            STATE_FILE.write_text(json.dumps({
                "x": int(x), "y": int(y), "scale": self.scale,
                "capture": bool(self.capture_on),
                "clip_watch": bool(getattr(self, "_clip_watch", True)),
                "hoverbar": bool(getattr(self, "_hover_enabled", True)),
            }, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass

    # ================= 2026-11-28 老大要的四件套 =================
    # ① 任务占用令牌：一段"系列任务"（点击/投喂/看桌面）期间，随机动作、碎碎念、
    #    说话动画、游戏动作都不许插队；用户拖动/菜单仍可打断（Qt 事件优先）。
    def begin_task(self, token: str, note: str = "", ttl: float = 90.0) -> None:
        with self._occ_lock:
            self._occ[str(token)] = (time.time(), str(note or ""), float(ttl))
        XLOG.log("task_start", str(token), str(note or ""))

    def end_task(self, token: str) -> None:
        with self._occ_lock:
            gone = self._occ.pop(str(token), None)
        if gone:
            XLOG.log("task_end", str(token), str(gone[1]))

    def is_busy_body(self) -> bool:
        """身上有任务占着吗（过期的自动作废，免得卡死）。"""
        now = time.time()
        with self._occ_lock:
            for tok, (started, _note, ttl) in list(self._occ.items()):
                if now - started > ttl:
                    self._occ.pop(tok, None)
                    XLOG.log("interrupted", tok, "超时自动释放")
            return bool(self._occ)

    # ② 投喂：把文件拖到她身上
    def dragEnterEvent(self, e) -> None:  # noqa: N802
        try:
            self._clear_pet_drag()      # 外部东西拖进来了：别把「拖她」的旧状态留着
            md = e.mimeData()
            if (md.hasUrls() or md.hasText()
                    or md.hasFormat("application/x-paopao-feed")
                    or md.hasFormat("application/x-paopao-pet")):
                if md.hasUrls():
                    print("[drag-in] 有东西拖进来了：%s" % [
                        u.toString()[:60] for u in md.urls()][:3], flush=True)
                else:
                    print("[drag-in] 拖进来了：%s"
                          % ("饭碗按钮" if md.hasFormat("application/x-paopao-feed")
                             else ("抚摸手" if md.hasFormat("application/x-paopao-pet")
                                   else "文字 %d 字" % len(str(md.text() or "")))), flush=True)
                e.acceptProposedAction()
                return
        except Exception:  # noqa: BLE001
            pass
        super().dragEnterEvent(e)

    def dragMoveEvent(self, e) -> None:  # noqa: N802
        try:
            self._clear_pet_drag()
            md = e.mimeData()
            if (md.hasUrls() or md.hasText()
                    or md.hasFormat("application/x-paopao-feed")
                    or md.hasFormat("application/x-paopao-pet")):
                e.acceptProposedAction()
                return
        except Exception:  # noqa: BLE001
            pass
        super().dragMoveEvent(e)

    def dropEvent(self, e) -> None:  # noqa: N802
        """拖进来的可能是文件、文件夹、链接、一段文字——都接住（2026-11-28）。"""
        self._clear_pet_drag()
        paths: list[str] = []
        links: list[str] = []
        text = ""
        rice_btn = False
        hand_btn = False
        drop_pos = None
        try:
            md = e.mimeData()
            rice_btn = md.hasFormat("application/x-paopao-feed")
            hand_btn = md.hasFormat("application/x-paopao-pet")
            if hand_btn:
                try:
                    drop_pos = e.position().toPoint()
                except Exception:  # noqa: BLE001
                    drop_pos = None
            for url in md.urls():
                p = url.toLocalFile()
                if p and os.path.exists(p):
                    paths.append(p)
                elif not p and url.scheme() in ("http", "https"):
                    links.append(url.toString())
            if not paths and not links and md.hasText():
                text = str(md.text() or "").strip()
            e.acceptProposedAction()
        except Exception:  # noqa: BLE001
            pass
        print("[drop] 松手：文件 %d 个 / 链接 %d 个 / 文字 %d 字"
              % (len(paths), len(links), len(text)), flush=True)
        if hand_btn:
            # 快速聊天窗口的 ✋：按落点判部位，再抽一个不重复的反应
            print("[drop] 抚摸手", flush=True)
            self._petting_drop(drop_pos)
            return
        if rice_btn:
            # 快速聊天窗口的 🍚 按钮拖过来了：只认「落在我身上」这一下
            print("[drop] 饭碗按钮", flush=True)
            self._feed_rice("rice_btn", kind_override="rice")
            return
        if paths:
            files = INBOX.expand_dirs(paths)
            if files:
                self._feed_files(files)
            return
        if links:
            self._archive_links(links)
            return
        if text:
            self._on_drop_text(text)

    def _on_drop_text(self, text: str) -> None:
        """送进来的一段文字统一走这里：吃的→喂饭；提醒→记提醒；链接→收链接；其它→收笔记。

        2026-12-15 晚：外部拖文字实际是被普通权限的 drop_proxy 接住、以 cmd 转给桌宠的
        （`diag: drop_text`），不是在 dropEvent 里；以前它转发成 `diag: note` 直接收成笔记，
        所以拖「白饭」只冒「这段我记下了」不喂饭。现在两条路都走这里。
        """
        text = str(text or "").strip()
        if not text:
            return
        food_kind, _food_name = _food_kind(text)
        if food_kind:
            print("[drop] 拖来的是吃的：%r -> %s" % (text[:12], food_kind), flush=True)
            self._feed_rice("drag_text", kind_override=food_kind)
            return
        if _looks_reminder(text):
            self._make_reminder(text)
        elif text.lower().startswith(("http://", "https://")):
            self._archive_links([text.split()[0]])
        else:
            self._archive_note(text)

    # ---------------- 抚摸：把 ✋ 拖到不同部位 ----------------
    def _petting_deck_get(self):
        deck = getattr(self, "_petting_deck", None)
        if deck is None:
            deck = PETTING.PettingDeck(available=PETTING.available_keys(self.actions))
            self._petting_deck = deck
        return deck

    def _petting_uv(self, x: float, y: float):
        """窗口内逻辑坐标 → 待机常驻轮廓的归一化 (u, v)；朝右时先镜像回来。"""
        box = getattr(self, "_bubble_rest_vb", None)
        if not box:
            return None
        try:
            x0, y0, x1, y1 = (float(v) for v in box)
            if x1 <= x0 or y1 <= y0:
                return None
            ax = (float(self.W) - float(x)) if getattr(self, "_facing", -1) > 0 else float(x)
            u = (ax - x0) / (x1 - x0)
            v = (float(y) - y0) / (y1 - y0)
            if not (0.0 <= u <= 1.0 and 0.0 <= v <= 1.0):
                return None
            return u, v
        except Exception:  # noqa: BLE001
            return None

    def _petting_pixel_visible(self, x: float, y: float) -> bool:
        """落点必须真的压在「当前显示的那一帧」上，透明空白不算。

        不直接拿动作文件算，是因为 QLabel 上显示的是按窗口缩放、可能镜像过的图；
        看它正在显示的 pixmap 最准，也自动跟临时动作的姿势走。
        """
        try:
            pm = self.label.pixmap()
            if pm is None or pm.isNull():
                return False
            img = pm.toImage()
            iw, ih = int(img.width()), int(img.height())
            if iw <= 0 or ih <= 0:
                return False
            px = int(float(x) * iw / max(1, int(self.W)))
            py = int(float(y) * ih / max(1, int(self.H)))
            if not (0 <= px < iw and 0 <= py < ih):
                return False
            return img.pixelColor(px, py).alpha() >= 24
        except Exception:  # noqa: BLE001
            return False

    def _petting_drop(self, pos) -> None:
        """✋ 落在桌宠窗口里：判部位 → 抽反应（动画+台词）→ 回一句。"""
        try:
            if getattr(self, "_exercise", False):
                self.say("跑步呢，等本鲸鱼娘跑完这一圈再摸嘛！",
                         priority=1, immediate=True)
                print("[petting] 锻炼中，不收", flush=True)
                return
            sv_busy = False
            try:
                sv_busy = bool(self._sv_anim_running()
                               and not getattr(self, "_petting_anim_active", False))
            except Exception:  # noqa: BLE001
                sv_busy = False
            tasks_busy = False
            try:
                tasks = getattr(self, "tasks", None)
                tasks_busy = bool(tasks is not None and getattr(tasks, "busy", False))
            except Exception:  # noqa: BLE001
                tasks_busy = False
            probe = False
            try:
                probe = bool(self._probe_active())
            except Exception:  # noqa: BLE001
                probe = False
            busy = (sv_busy or tasks_busy
                    or self.is_busy_body()
                    or getattr(self, "_click_target", None) is not None
                    or getattr(self, "_sing", None) is not None)
            if busy:
                self.say(random.choice(PETTING.BUSY_LINES), priority=1, immediate=True)
                print("[petting] 正在忙，先不摸 sv=%s tasks=%s body=%s click=%s sing=%s talk=%s"
                      % (sv_busy, tasks_busy, self.is_busy_body(),
                         getattr(self, "_click_target", None) is not None,
                         getattr(self, "_sing", None) is not None,
                         bool(getattr(self, "_talk_active", False))), flush=True)
                return

            if pos is None:
                self.say(random.choice(PETTING.MISS_LINES), priority=1, immediate=True)
                print("[petting] 没有落点坐标", flush=True)
                return
            if probe:
                # 探头是贴边歪着的：先把窗口站正，等一拍刷新画面再按同一落点判部位。
                try:
                    self._exit_probe()
                    print("[petting] 先站好再摸（原落点稍后处理）", flush=True)
                    QTimer.singleShot(160, lambda _pos=pos: self._petting_drop(_pos))
                    return
                except Exception as exc:  # noqa: BLE001
                    print("[petting] 退出探头失败：%s" % exc, flush=True)
            x, y = float(pos.x()), float(pos.y())
            uv = self._petting_uv(x, y)
            if uv is None or not self._petting_pixel_visible(x, y):
                self.say(random.choice(PETTING.MISS_LINES), priority=1, immediate=True)
                print("[petting] 落空 pos=(%.0f,%.0f) uv=%s" % (
                    x, y, ("(%.2f,%.2f)" % uv) if uv is not None else "None"), flush=True)
                return
            zone_id = PETTING.zone_for_point(uv[0], uv[1])
            zone = PETTING.ZONE_BY_ID.get(zone_id) if zone_id else None
            if zone is None:
                self.say(random.choice(PETTING.MISS_LINES), priority=1, immediate=True)
                print("[petting] 落点不在部位里 pos=(%.0f,%.0f) uv=(%.2f,%.2f)" % (
                    x, y, uv[0], uv[1]), flush=True)
                return

            pick = self._petting_deck_get().draw(zone.id)
            if pick is None:
                self.say("唔…这次没找到能演给老大看的动作。", priority=1, immediate=True)
                print("[petting] 没有可用的反应动作（部位=%s）" % zone.id, flush=True)
                return

            # 用户主动来摸：停下闲逛/探头，站好演这段。忙的活前面已经挡住了。
            try:
                if self._probe_active():
                    self._exit_probe()
                self._goal_x = None
                self._goal_y = None
                self._walk_dir = 0
                self._goal_dir = 0
            except Exception:  # noqa: BLE001
                pass
            self.play(pick.action, variant=pick.variant, once=True)
            # 演抚摸反应时别被后台 TTS 的「说话」动作一刀切走；
            # 允许再次摸（_petting_anim_active 为真时不算忙），新反应会直接接上。
            self._anim_hold = True
            self._petting_anim_active = True
            self.say(pick.line, priority=1, immediate=True)
            # 2027-01-01 老大：抚摸没语音。抚摸同样是他亲手来的互动，反应台词也出声。
            try:
                self._speak_result(pick.line)
            except Exception as exc:  # noqa: BLE001
                print("[petting] 语音回话失败：%s" % exc, flush=True)
            try:
                if LIFE_MEMORY is not None:
                    LIFE_MEMORY.record_activity(
                        "petting", "老大%s：%s" % (zone.touch, str(pick.line)[:140]),
                        detail=str(pick.line), channel="pet", source="self",
                        importance=0.35, refs={"zone": zone.id})
            except Exception:  # noqa: BLE001
                pass
            print("[petting] 部位=%s(%s) 动作=%s/%s 台词=%s pos=(%.0f,%.0f) uv=(%.2f,%.2f)"
                  % (zone.label, zone.id, pick.action, pick.variant, pick.line,
                     x, y, uv[0], uv[1]), flush=True)
            try:
                chat = getattr(self, "chat", None)
                if chat is not None:
                    chat._add_history("user", "✋ " + zone.touch)
                    chat._add_history("assistant", pick.line)
                    chat._render()
            except Exception as exc:  # noqa: BLE001
                print("[petting] 写快速对话记录失败：%s" % exc, flush=True)
        except Exception as exc:  # noqa: BLE001
            print("[petting] 出错：%s" % exc, flush=True)

    # ---------------- 把收来的东西拿出来（2026-12-29） ----------------
    def _copy_text_for_user(self, text: str, why: str = "") -> bool:
        """给老大复制内容；先把自己剪贴板监听喂饱，免得她当成新复制又来问收不收。"""
        text = str(text or "")
        if not text:
            return False
        try:
            QApplication.clipboard().setText(text)
        except Exception as exc:  # noqa: BLE001
            print("[handover] 复制到剪贴板失败：%s" % exc, flush=True)
            return False
        try:
            self._clip_last = text.strip()
            self._clip_pending = ""
            self._clip_pending_at = 0.0
            self._clip_candidate = ""
        except Exception:  # noqa: BLE001
            pass
        print("[handover] %s：已复制 %d 字" % (why or "复制", len(text)), flush=True)
        return True

    def _copy_handover_view(self, view) -> bool:
        ok = self._copy_text_for_user(view.copy_text, why="点气泡复制")
        if ok:
            try:
                b = self.bubble
                if b.isVisible() and getattr(b, "_item_mode", False):
                    b.timer.start(int(getattr(b, "_dur_ms", HANDOVER_BUBBLE_MS) or HANDOVER_BUBBLE_MS))
            except Exception:  # noqa: BLE001
                pass
        return ok

    def _show_handover_bubble(self, view, duration_ms: int | None = None,
                              protected: bool = False) -> bool:
        try:
            self._current_priority = 2 if protected else 1
            self._live_bubble = False
            self.bubble._pet_vb = self._bubble_anchor_vb()
            cb = lambda _v=view: self._copy_handover_view(_v)  # noqa: E731
            dur = int(duration_ms or (HANDOVER_PROTECTED_BUBBLE_MS if protected
                                      else HANDOVER_BUBBLE_MS))
            self.bubble.say(
                view.display, self.x(), self.y(), self.W, self._head_top(), False, dur,
                self.y() + self.height(), big=False, image="",
                click_cb=cb, drag_urls=list(view.drag_paths),
                drag_emoji=view.drag_emoji, plain_text=True)
            self._last_say_text = view.display
            self._stage_sync()
            print("[handover] 气泡展示：%s" % view.display[:150], flush=True)
            return True
        except Exception as exc:  # noqa: BLE001
            print("[handover] 气泡展示失败：%s" % exc, flush=True)
            return False

    def _play_handover_anim(self) -> None:
        """把东西递出去时演一段；有豆包新动作优先用，没装就退到现成的递包裹。"""
        try:
            if getattr(self, "_exercise", False):
                return
            if self.is_busy_body() or getattr(self, "_sing", None):
                return
            try:
                tasks = getattr(self, "tasks", None)
                if tasks is not None and getattr(tasks, "busy", False):
                    return
            except Exception:  # noqa: BLE001
                pass
            try:
                sv_busy = self._sv_anim_running() and not getattr(self, "_handover_anim_active", False)
            except Exception:  # noqa: BLE001
                sv_busy = False
            if sv_busy:
                return
            names = {str(n) for n, _frames in (self.actions.get("random", []) or [])}
            pick = next((n for n in HANDOVER_ANIM_PRIORITY if n in names), "")
            if not pick:
                return
            if self._probe_active():
                self._exit_probe()
            self._goal_x = None
            self._goal_y = None
            self._walk_dir = 0
            self._goal_dir = 0
            self.play("random", variant=pick, once=True)
            self._anim_hold = True
            self._handover_anim_active = True
            print("[handover] 播放交付动作：%s" % pick, flush=True)
        except Exception as exc:  # noqa: BLE001
            print("[handover] 交付动作失败：%s" % exc, flush=True)

    def _show_recent_handover(self, category: str = "", cycle: bool = True,
                              protect: bool = False) -> bool:
        """中键/口令取物：展示最近一件；再按中键在同一批里换更早一件。

        文字/链接自动复制；文件只展示为可拖出的气泡（点气泡可选复制路径）。
        protect=True 给网关口令用：气泡优先级拉高，模型回复排队等气泡收掉再冒，
        免得刚拿出来的东西被一句“找好啦”的气泡顶没了。

        2027-01-01 老大：最多 5 件（HANDOVER.recent_valid 默认上限），从新到旧
        一件件换；**5 件循环**，第 5 件再按中键回第 1 件。新收的东西进来
        （批次指纹变了）开新的一批，从最新一件重新数，收件库照旧一直存。
        """
        try:
            cat = HANDOVER.normalize_category(category)
            try:
                rows_now = HANDOVER.recent_valid(INBOX.load_all(), cat)
            except Exception as exc:  # noqa: BLE001
                print("[handover] 读收件库失败：%s" % exc, flush=True)
                rows_now = []
            if not rows_now:
                label = HANDOVER.CATEGORY_LABEL.get(cat, "") or "能拿出来的东西"
                self.say("我这还没收过%s，先拿一件给我吧。" % label,
                         priority=1, immediate=True)
                print("[handover] 没有可拿出的%s" % (cat or "东西"), flush=True)
                return False
            key_now = HANDOVER.batch_key(rows_now, cat)
            same_batch = bool(
                key_now == getattr(self, "_handover_batch_key", None)
                and getattr(self, "_handover_batch_rows", None))
            if cycle and same_batch:
                rows = list(self._handover_batch_rows)
                pos = getattr(self, "_handover_batch_pos", -1)
                # 注意别写 `pos or -1`：pos=0（刚亮出最新一件）会被当成假值，
                # 下一次按中键又回到第 0 件，永远换不到第 2 件。
                idx = ((int(pos) if pos is not None else -1) + 1) % len(rows)
            else:
                rows = rows_now
                idx = 0
                self._handover_batch_key = key_now
                self._handover_batch_rows = list(rows)
                self._handover_batch_pos = -1
            view = HANDOVER.view_for(rows[idx], index=idx, total=len(rows))
            if view is None:
                return False
            self._handover_items_cache = rows
            self._handover_index = idx
            self._handover_category = cat
            self._handover_batch_pos = idx
            if view.auto_copy and view.copy_text:
                self._copy_text_for_user(view.copy_text, why="自动复制")
            dur = HANDOVER_PROTECTED_BUBBLE_MS if protect else HANDOVER_BUBBLE_MS
            if not self._show_handover_bubble(view, duration_ms=dur, protected=bool(protect)):
                return False
            print("[handover] 展示第%d/%d件 cat=%s name=%s"
                  % (idx + 1, len(rows), view.category, view.name[:60]), flush=True)
            self._play_handover_anim()
            return True
        except Exception as exc:  # noqa: BLE001
            print("[handover] 取物失败：%s" % exc, flush=True)
            return False

    def _on_shell_drop(self, hdrop) -> None:
        """WM_DROPFILES 进来：把路径抠出来，走投喂那套。"""
        try:
            shell32 = ctypes.windll.shell32
            count = int(shell32.DragQueryFileW(ctypes.c_void_p(hdrop), 0xFFFFFFFF, None, 0))
            paths = []
            for i in range(count):
                n = int(shell32.DragQueryFileW(ctypes.c_void_p(hdrop), i, None, 0))
                buf = ctypes.create_unicode_buffer(n + 1)
                shell32.DragQueryFileW(ctypes.c_void_p(hdrop), i, buf, n + 1)
                if buf.value:
                    paths.append(buf.value)
            shell32.DragFinish(ctypes.c_void_p(hdrop))
            print("[drop-shell] 拖进来 %d 个：%s" % (len(paths), paths[:3]), flush=True)
            if not paths:
                return
            files = INBOX.expand_dirs(paths)
            if files:
                QTimer.singleShot(0, lambda: self._feed_files(files))
            else:
                self.say("拖过来的东西我一个都没认出来。", priority=1, immediate=True)
        except Exception as exc:  # noqa: BLE001
            print("[drop-shell] 失败了：%s" % exc, flush=True)

    def _enable_shell_drop(self) -> None:
        try:
            ctypes.windll.shell32.DragAcceptFiles(ctypes.c_void_p(int(self.winId())), True)
            print("[drop-shell] 已登记接文件（DragAcceptFiles）", flush=True)
        except Exception as exc:  # noqa: BLE001
            print("[drop-shell] DragAcceptFiles 失败：%s" % exc, flush=True)

    def _archive_links(self, urls: list[str]) -> None:
        urls = [u for u in dict.fromkeys(urls) if str(u).startswith(("http://", "https://"))][:5]
        if not urls:
            return
        self.begin_task("feed", "收链接", ttl=120)
        self._eat_once()
        try:
            self.say("这个链接我收着，看看是什么。", priority=1, immediate=True)
        except Exception:  # noqa: BLE001
            pass

        def work() -> None:
            # 抓 <title> 是网络活（6 秒超时），**不能**在主线程做：一堵就是她整个人僵住
            recs = []
            for url in urls:
                try:
                    rec = INBOX.add_link(url)
                    XLOG.log("fed", rec.get("name", ""), "链接 %s" % url[:80])
                    recs.append(rec)
                except Exception as exc:  # noqa: BLE001
                    XLOG.log("fail", url[:60], str(exc)[:100])
            try:
                self.sig_feed_done.emit(recs)
            except Exception:  # noqa: BLE001
                pass

        threading.Thread(target=work, daemon=True, name="pet-link").start()

    def _archive_note(self, text: str) -> None:
        # 2026-11-29：拖/复制过来的其实是个网址（可能带标题），按链接收，别存成"笔记"
        try:
            import re as _re
            m = _re.search(r"https?://\S+", str(text or ""))
        except Exception:  # noqa: BLE001
            m = None
        if m:
            rest = (str(text)[:m.start()] + str(text)[m.end():]).strip(" \n，,。")
            if len(rest) <= 40:
                self._archive_links([m.group(0)])
                return
        try:
            rec = INBOX.add_note(text)
            XLOG.log("fed", rec.get("name", ""), "收了一段文字 %d 字" % len(text))
            self.say("这段我记下了：%s" % rec.get("summary", "")[:40], priority=1,
                     immediate=True)
            self.begin_task("feed", "收文字", ttl=20)
            self._eat_once()
            QTimer.singleShot(1200, lambda: self.end_task("feed"))
        except Exception as exc:  # noqa: BLE001
            XLOG.log("fail", "收文字", str(exc)[:100])

    # ---------------- 剪贴板：有时直接接一句，否则问一句要不要收 ----------------
    def _clip_mute_for_mail(self, why: str) -> None:
        """寄写/回应星念时她要往剪贴板塞字再 Ctrl+V：这段剪贴板不是老大复制的，先静音。

        必须等 `_clip_tick` 把静音期间（含她最后一次粘贴）的剪贴板记成 `_clip_last` 再恢复，
        否则结束后会把她自己写的星念当『刚复制的』拿来冒泡/问要不要收。
        """
        self._clip_self_pasting = True
        self._clip_mute_reason = str(why or "粘贴")
        self._clip_pending = ""
        self._clip_pending_at = 0.0
        print("[clip] %s：剪贴板观察暂时关闭（她要用剪贴板往游戏里粘字）" % why, flush=True)

    @staticmethod
    def _clip_kind(text: str) -> tuple:
        """剪贴板这段是什么：('url', 网址) / ('text', '') / ('', '')（太短太长不管）。"""
        s = str(text or "").strip()
        if not s:
            return "", ""
        m = re.search(r"https?://[^\s<>\"']+", s)
        if m and len(s) <= 600:
            rest = (s[:m.start()] + s[m.end():]).strip(" \n\t，,。；;（()）")
            if len(rest) <= 40:
                return "url", m.group(0).rstrip("，,。；;）)】]")
        if 30 <= len(s) <= 3000:
            return "text", ""
        return "", ""

    def _clip_tick(self) -> None:
        """每 1.2 秒看一眼剪贴板：有概率直接接一句，没开口就问一句要不要收。

        2026-12-15 晚：复制那一下她要是正忙/正演动作，先记着等 20 秒——
        空闲了再处理，别因为「复制时她不在发呆」就把这次直接丢掉。
        """
        if getattr(self, "_exercise", False):
            return
        if getattr(self, "_sing", None):
            return
        try:
            _naluo_busy = bool(self.naluo is not None and self.naluo.running())
        except Exception:  # noqa: BLE001
            _naluo_busy = False
        try:
            _sparxie_busy = bool(self.sparxie is not None and self.sparxie.running())
        except Exception:  # noqa: BLE001
            _sparxie_busy = False
        # 游戏里聊天全程（直到线程真正结束、结束语也粘完）静音；主循环每轮粘字都不会被自己触发。
        paused = bool(getattr(self, "_mail_busy", False) or getattr(self, "_mail_quick_busy", False)
                      or _naluo_busy or _sparxie_busy)
        was_paused = bool(getattr(self, "_clip_self_pasting", False))
        if paused or was_paused:
            # 寄写/回应星念整个期间暂时不看剪贴板：把当前内容（包括她自己写进去的星念）记为已见，
            # 并清掉待处理的旧内容。结束后第一拍也走这里吞掉最后一次粘贴，之后才恢复正常。
            try:
                from PySide6.QtWidgets import QApplication
                cur = str(QApplication.clipboard().text() or "").strip()
            except Exception:  # noqa: BLE001
                cur = ""
            self._clip_last = cur
            self._clip_pending = ""
            self._clip_pending_at = 0.0
            self._clip_self_pasting = paused
            if not paused:
                print("[clip] %s结束：忽略她刚才自己写进剪贴板的内容，继续看新复制"
                      % (getattr(self, "_clip_mute_reason", "") or "星念粘贴"), flush=True)
                self._clip_mute_reason = ""
            return
        if not getattr(self, "_clip_watch", True):
            return
        try:
            from PySide6.QtWidgets import QApplication
            text = str(QApplication.clipboard().text() or "").strip()
        except Exception:  # noqa: BLE001
            return
        if not text or len(text) > 6000:
            return
        now = time.time()
        if text != getattr(self, "_clip_last", ""):
            self._clip_last = text
            kind, _url = self._clip_kind(text)
            if kind:
                self._clip_pending = text
                self._clip_pending_at = now
            else:
                self._clip_pending = ""     # 太短（可能密码）/ 太长，都不管
        pend = getattr(self, "_clip_pending", "")
        if not pend:
            return
        if now - float(getattr(self, "_clip_pending_at", 0.0) or 0.0) > 20.0:
            self._clip_pending = ""
            return
        if self.is_busy_body() or self.current != "idle" or not self.isVisible():
            return                       # 等她闲着再看（最多等 20 秒）
        self._clip_pending = ""
        kind, url = self._clip_kind(pend)
        if not kind:
            return
        text = pend
        # 2026-12-15 晚 老大：复制了文字或网址，有概率直接接一句（带语音）。
        # 有冷却，别每复制一次都吵；没开口的场合还是老规矩，问一句要不要收。
        if (now - float(getattr(self, "_clip_talk_at", 0.0) or 0.0) >= CLIP_TALK_COOLDOWN
                and random.random() < CLIP_TALK_PROB):
            self._clip_talk_at = now
            self._clip_candidate = ""
            print("[clip] 直接接话 kind=%s len=%d" % (kind, len(text)), flush=True)
            self._clip_direct(text, url)
            return
        # 别烦：5 分钟内只问一次（真收下的话会在 _clip_accept 里清掉候选）
        if now - float(getattr(self, "_clip_ask_at", 0.0) or 0.0) < 300:
            return
        self._clip_ask_at = now
        self._clip_candidate = text
        self._clip_at = now
        try:
            if kind == "url":
                self.say("复制了个链接，要收着吗？点我一下就行。",
                         priority=0, immediate=True)
            else:
                self.say("复制了 %d 个字，要收着吗？点我一下就行。" % len(text),
                         priority=0, immediate=True)
        except Exception:  # noqa: BLE001
            pass

    def _clip_direct(self, text: str, url: str = "") -> None:
        """剪贴板里刚复制的文字/网址：看着内容随口接一句（气泡 + 语音）。不自动收。"""
        style = ("**像群里随口搭腔**：你的看法/吐槽/判断，或者猜他想干嘛都行，30 字内；"
                 "别复述、别做内容简介、别念网址、别问「要收着吗」、别说「已复制」。"
                 "用你自己的口吻，只输出这一句话。")
        if url:
            def work() -> None:
                title, body = "", ""
                try:
                    title, body = INBOX.link_content(str(url))
                except Exception as exc:  # noqa: BLE001
                    print("[clip] 链接内容抓取失败：%s" % exc, flush=True)
                title = str(title or "").strip()
                snippet = re.sub(r"\s+", " ", str(body or "")).strip()[:600]
                fact = ("（系统事件）老大刚复制了一个网址，没说要存：\n%s\n"
                        "网页标题：%s\n正文开头：%s\n%s"
                        % (url, title or "（没抓到标题）", snippet or "（没抓到正文）", style))
                fallback = "这个链接「%s」…我瞄了一眼。" % ((title or url)[:30])
                try:
                    self.say_about(fact, fallback=fallback)
                except Exception as exc:  # noqa: BLE001
                    print("[clip] 链接接话失败：%s" % exc, flush=True)

            threading.Thread(target=work, daemon=True, name="pet-clip-url").start()
            return
        snippet = str(text or "").strip().replace("\r", "")[:1200]
        fact = ("（系统事件）老大刚复制了一段文字（%d 字），没说要存还是要你看。内容：\n%s\n%s"
                % (len(str(text or "")), snippet, style))
        fallback = "「%s」…你复制这个干嘛呀。" % snippet.replace("\n", " ")[:18]
        try:
            self.say_about(fact, fallback=fallback)
        except Exception as exc:  # noqa: BLE001
            print("[clip] 文字接话失败：%s" % exc, flush=True)

    def _clip_accept(self) -> bool:
        """点她一下 = 「收下」。返回有没有真的收。"""
        text = getattr(self, "_clip_candidate", "")
        at = float(getattr(self, "_clip_at", 0.0) or 0.0)
        if not text or time.time() - at > 120:
            self._clip_candidate = ""
            return False
        self._clip_candidate = ""
        # 复制的是链接就明确走链接归档（抓标题/正文），别靠正文判断里 40 字余量。
        kind, url = self._clip_kind(text)
        if kind == "url" and url:
            self._archive_links([url])
        else:
            self._archive_note(text)
        return True

    # ---------------- 待办：拖一段带时间的字给她 ----------------
    def _make_reminder(self, text: str) -> None:
        due, body = _parse_reminder(text)
        if due is None:
            self.say("这个我记不住时间…说「几点」或者「明天」吧。", priority=1,
                     immediate=True)
            return
        items = _load_reminders()
        items.append({"due": due, "text": body or text[:80],
                      "at": time.strftime("%Y-%m-%d %H:%M")})
        _save_reminders(items)
        XLOG.log("fed", "记了提醒", "%s · %s" % (time.strftime("%m-%d %H:%M", time.localtime(due)),
                                                (body or text)[:40]))
        when = time.strftime("%H:%M" if due - time.time() < 86400 else "%m-%d %H:%M",
                             time.localtime(due))
        self.say("好，%s 提醒你：%s" % (when, (body or text)[:30]), priority=1,
                 immediate=True)

    def _reminder_tick(self) -> None:
        items = _load_reminders()
        if not items:
            return
        now = time.time()
        keep, fire = [], []
        for it in items:
            try:
                due = float(it.get("due") or 0)
            except (TypeError, ValueError):
                continue
            if due and due <= now:
                fire.append(it)
            else:
                keep.append(it)
        if fire:
            _save_reminders(keep)
            for it in fire:
                txt = str(it.get("text") or "")
                try:
                    self.say("老大，该%s啦。" % txt, priority=2, immediate=True)
                    XLOG.log("desk", "提醒到点", txt[:60])
                except Exception:  # noqa: BLE001
                    pass

    def _reminders_dialog(self) -> None:
        from PySide6.QtWidgets import QMessageBox

        items = _load_reminders()
        if not items:
            QMessageBox.information(self, "我的提醒", "没有待办的提醒。")
            return
        lines = []
        for it in items:
            try:
                due = time.strftime("%m-%d %H:%M", time.localtime(float(it.get("due"))))
            except (TypeError, ValueError):
                due = "?"
            lines.append("%s  %s" % (due, it.get("text")))
        QMessageBox.information(self, "我的提醒（%d）" % len(items), "\n".join(lines))

    def _todos_dialog(self) -> None:
        """2026-12-28：看泡泡房间《待办清单.md》里她自己攒的待办。"""
        from PySide6.QtWidgets import QMessageBox
        try:
            with urllib.request.urlopen(GATEWAY_URL + "/todo", timeout=6) as r:
                data = json.loads(r.read().decode("utf-8", "replace"))
        except Exception as exc:  # noqa: BLE001
            QMessageBox.information(self, "她的待办", "待办本本没翻开：%s" % str(exc)[:80])
            return
        items = data.get("items") or []
        if not items:
            QMessageBox.information(self, "她的待办", "她的待办清单现在是空的。\n聊天里说「记个待办：…」就能给她记一条。")
            return
        label = {"open": "没做", "doing": "正在做", "done": "做完了"}
        lines = []
        for it in items[:60]:
            lines.append("#%s [%s] %s%s" % (
                it.get("id"), label.get(str(it.get("status") or "open"), it.get("status")),
                it.get("title") or "",
                ("  — " + it.get("done_note")) if it.get("done_note") else ""))
        if len(items) > 60:
            lines.append("……还有 %d 条，房间里的《待办清单.md》能看全。" % (len(items) - 60))
        lines.append("\n清单在：%s" % (data.get("markdown") or "她的房间\\待办清单.md"))
        QMessageBox.information(self, "她的待办（%d）" % len(items), "\n".join(lines))


    # ---------------- 喂白饭（2026-12-15 晚） ----------------
    def _rice_data(self) -> dict:
        """今天的白饭状态：跨天把碗数/讨饭次数清零，但保留上次时间好算『饿了多久』。"""
        today = time.strftime("%Y-%m-%d")
        d = {}
        try:
            got = json.loads(RICE_FEED_FILE.read_text(encoding="utf-8"))
            if isinstance(got, dict):
                d = got
        except (OSError, ValueError):
            d = {}
        if d.get("day") != today:
            d = {"day": today, "count": 0, "rice": 0,
                 "last_at": d.get("last_at", 0.0),
                 "last_ask_at": d.get("last_ask_at", 0.0),
                 "ask_count": 0,
                 "full_until": d.get("full_until", 0.0)}
        for k in ("count", "rice", "ask_count"):
            try:
                d[k] = int(d.get(k) or 0)
            except (TypeError, ValueError):
                d[k] = 0
        for k in ("last_at", "last_ask_at", "full_until"):
            try:
                d[k] = float(d.get(k) or 0.0)
            except (TypeError, ValueError):
                d[k] = 0.0
        d["day"] = today
        return d

    def _rice_save(self, d: dict) -> None:
        try:
            RICE_FEED_FILE.parent.mkdir(parents=True, exist_ok=True)
            tmp = RICE_FEED_FILE.with_suffix(".tmp")
            tmp.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
            os.replace(str(tmp), str(RICE_FEED_FILE))
        except OSError:
            pass

    def _rice_count_today(self) -> int:
        try:
            return int(self._rice_data().get("count") or 0)
        except Exception:  # noqa: BLE001
            return 0

    def _is_full(self) -> bool:
        try:
            return time.time() < float(self._rice_data().get("full_until") or 0.0)
        except Exception:  # noqa: BLE001
            return False

    @staticmethod
    def _is_quiet_hour(now: float | None = None) -> bool:
        h = time.localtime(now if now is not None else time.time()).tm_hour
        return h >= 23 or h < 8

    @staticmethod
    def _is_meal_time(now: float | None = None) -> bool:
        lt = time.localtime(now if now is not None else time.time())
        mins = lt.tm_hour * 60 + lt.tm_min
        return (11 * 60 + 30 <= mins <= 13 * 60 + 30) or (17 * 60 + 30 <= mins <= 19 * 60 + 30)

    def _pick_feed_line(self, cat: str) -> str:
        """从 feed_lines.json 抽一句吃的台词，避开最近说过的（文件没有就用内置兜底）。"""
        lines = []
        try:
            data = json.loads(FEED_LINES_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                lines = [str(x).strip() for x in (data.get(cat) or []) if str(x).strip()]
        except (OSError, ValueError):
            lines = []
        if not lines:
            lines = list(_FEED_FALLBACK.get(cat) or ["啊呜——"])
        recent = list(getattr(self, "_feed_recent", []) or [])[-6:]
        pool = [x for x in lines if x not in recent] or lines
        line = random.choice(pool)
        self._feed_recent = (recent + [line])[-12:]
        return line

    def _rice_refresh_ui(self) -> None:
        """把今日白饭碗数露出来：托盘提示 + 快速聊天标题（喂了就有存在感）。"""
        n = self._rice_count_today()
        try:
            tray = getattr(self, "tray", None)
            if tray is not None:
                tray.setToolTip("泡泡桌宠" + (" · 今日白饭 ×%d" % n if n > 0 else ""))
        except Exception:  # noqa: BLE001
            pass
        try:
            chat = getattr(self, "chat", None)
            if chat is not None:
                chat._update_title()
        except Exception:  # noqa: BLE001
            pass

    def _feed_rice(self, source: str = "drop", kind_override: str = "") -> None:
        """喂饭：拖来的吃的 / 🍚 按钮落在她身上。吃白饭→冒泡→有概率出声→记碗数。"""
        if getattr(self, "_exercise", False):
            return
        try:
            if self.is_busy_body() or getattr(self, "_click_target", None) is not None:
                self.say("等我这一下弄完嘛。", priority=0, immediate=True)
                return
            now = time.time()
            kind = str(kind_override or "rice")
            d = self._rice_data()
            last_at = float(d.get("last_at") or 0.0)
            if last_at and 0 < now - last_at < RICE_OVERFEED_GAP:
                line = self._pick_feed_line("overfed")
                print("[rice] 吃撑了，不收（上次 %.0fs 前）" % (now - last_at), flush=True)
                self.say(line, priority=1, immediate=True)
                return
            labels = {"rice": "白饭", "fish": "鱼片", "drink": "喝的", "food": "吃的"}
            label = labels.get(kind, "吃的")
            d["day"] = time.strftime("%Y-%m-%d")
            d["count"] = int(d.get("count") or 0) + 1
            if kind == "rice":
                d["rice"] = int(d.get("rice") or 0) + 1
            d["last_at"] = now
            d["full_until"] = now + random.uniform(*RICE_FULL_SECONDS)
            self._rice_save(d)
            # 停下走路/探头，好好吃饭
            try:
                if self._probe_active():
                    self._exit_probe()
                self._goal_x = None
                self._goal_y = None
                self._walk_dir = 0
                self._goal_dir = 0
            except Exception:  # noqa: BLE001
                pass
            ate = False
            try:
                names = [n for n, _f in self.actions.get("random", [])]
                if kind == "rice" and "吃白饭" in names:
                    self.play("random", variant="吃白饭", once=True)
                    ate = True
            except Exception:  # noqa: BLE001
                ate = False
            if not ate:
                self._eat_once()
            # 吃饭这段别被 TTS 的「说话」动作一刀切走（_set_talk 认 _sv_anim_running）
            self._anim_hold = True
            cat = {"rice": "eat_rice", "fish": "eat_fish",
                   "drink": "eat_drink"}.get(kind, "eat_food")
            line = self._pick_feed_line(cat)
            self.say(line, priority=1, immediate=True)
            # 2027-01-01 老大：给她喂饭没语音了。喂饭是老大亲手拖过来/点饭碗的
            # 明确互动，不再用安静时段（23:00–8:00）或 40% 概率把声音吞掉；
            # 安静时段只该管她自己主动开口打扰。
            voice = True
            try:
                self._speak_result(line)
            except Exception as exc:  # noqa: BLE001
                print("[rice] 语音回话失败：%s" % exc, flush=True)
            self._rice_refresh_ui()
            try:
                XLOG.log("fed", label, "老大喂了%s（%s），今天第 %d 碗"
                         % (label, source, d["count"]))
            except Exception:  # noqa: BLE001
                pass
            print("[rice] 喂了 kind=%s source=%s count=%d voice=%s"
                  % (kind, source, d["count"], voice), flush=True)
            self._room_jot("吃了老大喂的%s，今天第 %d 碗。" % (label, d["count"]))
            # 聊天记录也留一笔（快速对话开着/下次打开能看到）
            try:
                chat = getattr(self, "chat", None)
                if chat is not None:
                    chat._add_history("user", "🍚" if kind == "rice" else "🍚（%s）" % label)
                    chat._add_history("assistant", line)
                    chat._render()
            except Exception:  # noqa: BLE001
                pass
            if random.random() < 0.35:
                QTimer.singleShot(int(random.uniform(2800, 3800)), self._rice_after_eat)
        except Exception as exc:  # noqa: BLE001
            print("[rice] 喂饭出错：%s" % exc, flush=True)

    def _rice_after_eat(self) -> None:
        """吃完有概率接一段消食/满足的小动作（只在她闲着时）。"""
        try:
            if self.is_busy_body() or self.current != "idle" or self._talk_active:
                return
            pool = [n for n, _f in self.actions.get("random", [])
                    if n in ("打嗝不停", "悠闲哼歌", "沙发打瞌睡", "吃白饭",
                             "梳理鲸鱼尾巴", "哈欠连天")]
            if not pool:
                return
            name = self._weighted_pick(pool)
            self.play("random", variant=name, once=True)
            print("[rice] 吃完接动作 %s" % name, flush=True)
        except Exception:  # noqa: BLE001
            pass

    def _rice_tick(self) -> None:
        """她饿了/饭点会主动讨白饭（冷却、每天上限、安静时段、吃饱了都不讨）。"""
        if getattr(self, "_exercise", False):
            return
        try:
            if not self.isVisible() or self._probe_active():
                return
            if self.is_busy_body() or self.current != "idle" or self._talk_active:
                return
            now = time.time()
            if self._is_quiet_hour(now):
                return
            d = self._rice_data()
            if now < float(d.get("full_until") or 0.0):
                return
            if int(d.get("ask_count") or 0) >= RICE_ASK_MAX_PER_DAY:
                return
            if now - float(d.get("last_ask_at") or 0.0) < RICE_ASK_MIN_GAP:
                return
            gap = now - float(d.get("last_at") or 0.0)
            if self._is_meal_time(now):
                kind, prob = "meal", RICE_ASK_PROB_MEAL
            elif (not d.get("last_at")) or gap >= RICE_HUNGRY_GAP:
                kind, prob = "hungry", RICE_ASK_PROB_HUNGRY
            else:
                return
            if random.random() > prob:
                return
            self._rice_ask(kind, now=now)
        except Exception as exc:  # noqa: BLE001
            print("[rice] tick err %s" % exc, flush=True)

    def _rice_ask(self, kind: str = "hungry", now: float = 0.0, force: bool = False) -> bool:
        """讨饭（kind: done / meal / hungry）。条件不够就不开口，返回有没有开口。"""
        try:
            now = float(now or time.time())
            if not self.isVisible() or self._probe_active():
                return False
            if not force:
                if self.is_busy_body() or self.current != "idle" or self._talk_active:
                    return False
                if self._is_quiet_hour(now):
                    return False
            d = self._rice_data()
            if not force:
                if now < float(d.get("full_until") or 0.0):
                    return False
                if int(d.get("ask_count") or 0) >= RICE_ASK_MAX_PER_DAY:
                    return False
                if now - float(d.get("last_ask_at") or 0.0) < RICE_ASK_MIN_GAP:
                    return False
            cat = {"meal": "ask_meal"}.get(kind, "ask_hungry")
            line = self._pick_feed_line(cat)
            d["day"] = time.strftime("%Y-%m-%d")
            d["last_ask_at"] = now
            d["ask_count"] = int(d.get("ask_count") or 0) + 1
            self._rice_save(d)
            anim = self._rice_ask_anim(kind)
            self.say(line, priority=1, immediate=True)
            # 饭点必出声，饿了 60% 出声（不打扰）
            voice = (kind == "meal") or random.random() < 0.6
            if voice:
                try:
                    self._speak_result(line)
                except Exception:  # noqa: BLE001
                    pass
            print("[rice] 讨饭 kind=%s anim=%s line=%r" % (kind, anim or "-", line[:24]), flush=True)
            return True
        except Exception as exc:  # noqa: BLE001
            print("[rice] ask err %s" % exc, flush=True)
            return False

    def _rice_ask_anim(self, kind: str) -> str:
        """2026-12-23 老大：讨白饭不能只冒泡，要有请求动作。
        按 meal/hungry 从豆包新做的讨白饭动作里挑（避开上次那条）；动画库没有专用素材才退到吃白饭兜底。"""
        try:
            installed = [str(n) for n, _frames in (self.actions.get("random") or [])]
            have = set(installed)
            pool = [n for n in RICE_ASK_ANIMS.get(str(kind), []) if n in have]
            if not pool:
                pool = sorted(n for n in installed if n.startswith(RICE_ASK_ANIM_PREFIX))
            if not pool:
                pool = [n for n in ("吃白饭",) if n in have]
            if not pool:
                print("[rice] 讨饭动作库里没有可用动作", flush=True)
                return ""
            last = str(getattr(self, "_rice_ask_last_anim", "") or "")
            choices = [n for n in pool if n != last] or pool
            pick = random.choice(choices)
            self._rice_ask_last_anim = pick
            if self._probe_active():
                self._exit_probe()
            self._start_sv_anim("random", pick)   # play once + _anim_hold=True，防 TTS 说话把讨饭动作抢掉
            print("[rice] 讨饭动作：%s（kind=%s）" % (pick, kind), flush=True)
            return pick
        except Exception as exc:  # noqa: BLE001
            print("[rice] 讨饭动作播放失败：%s" % exc, flush=True)
            return ""



    def _feed_files(self, paths: list[str]) -> None:
        paths = list(dict.fromkeys(paths))[:8]
        if not paths:
            return
        self.begin_task("feed", "收下 %d 个文件" % len(paths), ttl=180)
        # 2026-12-15 晚：按文件类型挑动作——文档/文本 → 看书；图片 → 看屏幕；其余 → 吃一个
        try:
            exts = {os.path.splitext(p)[1].lower() for p in paths}
            if exts & (INBOX.TEXT_EXT | INBOX.OFFICE_EXT):
                self._on_sv_anim("random", "看书")
            elif exts & INBOX.IMAGE_EXT:
                self._on_sv_anim("random", "看屏幕")
            else:
                self._eat_once()
        except Exception:  # noqa: BLE001
            self._eat_once()
        try:
            self.say("啊呜——我看看这是什么。", priority=1, immediate=True)
        except Exception:  # noqa: BLE001
            pass
        threading.Thread(target=self._feed_worker, args=(paths,), daemon=True,
                         name="pet-feed").start()

    def _eat_once(self) -> None:
        """挑一个「吃」的动作来演（她有一堆吃的东西）。"""
        try:
            eats = [n for n, _f in self.actions.get("random", []) if n.startswith("吃")]
            if eats:
                self.play("random", variant=random.choice(eats), once=True)
            else:
                self.play("random", once=True)
        except Exception:  # noqa: BLE001
            pass

    def _feed_worker(self, paths: list[str]) -> None:
        recs = []
        for path in paths:
            # 2026-11-29：分三段各自兜底——以前整段一个 try，
            # 「记事实」那一步一炸，索引里明明收了、她却说「没吃下去」。
            try:
                rec = INBOX.analyze(path)
            except Exception as exc:  # noqa: BLE001
                print("[feed] 分析失败 %s：%s" % (path, exc), flush=True)
                XLOG.log("fail", os.path.basename(path), str(exc)[:120])
                continue
            try:
                INBOX.add(rec)
            except Exception as exc:  # noqa: BLE001
                print("[feed] 写索引失败 %s：%s" % (path, exc), flush=True)
            try:
                # 注意：不能再写 kind= —— log() 的第一个位置参数就叫 kind，会撞
                XLOG.log("fed", rec.get("name", ""), rec.get("summary", ""),
                         file_kind=rec.get("kind"), source=rec.get("source"))
            except Exception as exc:  # noqa: BLE001
                print("[feed] 记事实失败：%s" % exc, flush=True)
            recs.append(rec)
        try:
            self.sig_feed_done.emit(recs)
        except Exception:  # noqa: BLE001
            pass

    def _on_feed_done(self, recs) -> None:
        recs = list(recs or [])
        try:
            if not recs:
                self.say("没吃下去，这文件我碰不开。", priority=1, immediate=True)
                return
            first = recs[0]
            more = "" if len(recs) == 1 else "（另外 %d 份也收好了）" % (len(recs) - 1)
            name = str(first.get("name") or "这个东西")
            kind = str(first.get("kind") or "文件")
            summ = str(first.get("summary") or "")
            digest = str(first.get("digest") or "").strip() or summ
            # 2026-11-29 老大：「不是拖给她、她收好，是要她还能根据内容回复」，
            # 而且「不应该只是给我描述里面的内容」——所以提示词里明说：别复述，接一句你的反应。
            if all(str(r.get("source")) == "link" for r in recs):
                fact = ("（系统事件）老大甩了个网页给你：《%s》，你看过了。里头是：%s\n"
                        "**别复述内容、别念链接、别做简介**——就当他把网页递到你眼前，"
                        "你接一句：你的看法/判断/吐槽都行（40 字内，说人话）。"
                        % (name, digest))
                self.say_about(fact, fallback="这个链接我看了：「%s」%s。" % (name, more))
                return
            fact = ("（系统事件）老大把《%s》甩给你了，是一份%s，你看过了。里头是：%s\n"
                    "**别复述、别做内容简介**——那是档案不是回话。就当他把东西推到你面前，"
                    "你接一句：你的判断/意见/提醒/吐槽，或者直接说他大概想问的那件事"
                    "（40 字内，说人话）。" % (name, kind, digest))
            self.say_about(fact, fallback="看完了：%s，%s。" % (name, summ or kind))
        finally:
            self.end_task("feed")

    # ③ 桌面变化：她那块桌面多了东西就得有反应
    def _desk_seen_path(self) -> Path:
        return BASE_DIR / "file_inbox" / "desk_seen.json"

    def _desk_load_seen(self):
        """上次她记下的桌面清单（路径集合）。没有这份文件 = 头一回跑。"""
        try:
            data = json.loads(self._desk_seen_path().read_text(encoding="utf-8"))
            if isinstance(data, list):
                return set(str(x) for x in data)
        except (OSError, ValueError):
            pass
        return None

    def _desk_save_seen(self) -> None:
        try:
            p = self._desk_seen_path()
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix(".tmp")
            tmp.write_text(json.dumps(sorted(self._desk_seen or set()), ensure_ascii=False),
                           encoding="utf-8")
            os.replace(tmp, p)
        except OSError:
            pass

    def _desk_scan(self) -> None:
        """看桌面变了没有：**按路径集合比**，不按修改时间。

        2026-11-29：老大的「蓝色星原三测.xlsx」是 10 月的老文件，拖到桌面时
        修改时间原样保留（Windows 移动同一块盘就是这么干的），按「4 分钟内新改过」
        永远看不见。改成：上次记的清单里没有的路径 = 新东西；清单落
        `file_inbox/desk_seen.json`，重启也记得，不会把一桌子文件重播一遍。
        """
        if getattr(self, "_exercise", False):
            return
        if getattr(self, "_sing", None):
            return
        try:
            st = getattr(self, "_desk_cur", None)
            if st and (time.time() - float(st.get("at") or 0.0)) > 50:
                # 中途被打断（被拖走/点走）没走完：清掉，别把后面排队的新东西堵死
                self._desk_cur = None
                self.end_task("desk")
            desk = Path(os.environ.get("USERPROFILE", "")) / "Desktop"
            if not desk.is_dir():
                return
            cur: dict[str, float] = {}
            for p in desk.iterdir():
                try:
                    name = p.name
                    if name.startswith(".") or name.lower() == "desktop.ini":
                        continue
                    cur[str(p)] = 1.0 if p.is_dir() else float(p.stat().st_size)
                except OSError:
                    continue
            if self._desk_seen is None:
                # 头一回：只记快照，别把一桌子东西全念一遍
                self._desk_seen = set(cur)
                self._desk_save_seen()
                print("[desk] 第一次记账：桌面 %d 样东西" % len(cur), flush=True)
                return
            new_paths = [p for p in cur if p not in self._desk_seen]
            if set(cur) != self._desk_seen:
                # 删掉/挪走的也从清单里去掉：不然「删了再放回来」她会当没这回事
                self._desk_seen = set(cur)
                self._desk_save_seen()
            if new_paths:
                # 先排队：她正在走路/说话时这一拍不能吞掉（以前就是这么丢的）
                q = list(getattr(self, "_desk_pending", []) or [])
                q.extend(p for p in new_paths if p not in q)
                self._desk_pending = q[-6:]
                print("[desk] 桌面多了 %d 样：%s" % (len(new_paths), new_paths[:3]), flush=True)
            pending = list(getattr(self, "_desk_pending", []) or [])
            if not pending:
                return
            if getattr(self, "_desk_cur", None) is not None:
                return          # 上一个新东西还没看完/说完呢
            if self.is_busy_body() or self.current != "idle" or not self.isVisible():
                return
            path = pending.pop(0)
            self._desk_pending = pending
            self._desk_visit(path)
        except Exception:  # noqa: BLE001
            pass

    @staticmethod
    def _desk_kind(path: str) -> tuple[str, str]:
        """桌面新东西是什么：('软件快捷方式', '一句给人看的说明')；文档返回 ('', '')。"""
        p = Path(path)
        ext = p.suffix.lower()
        stem = p.stem
        try:
            if p.is_dir():
                return "文件夹", "桌面上新出现的文件夹「%s」" % p.name
        except OSError:
            pass
        if ext == ".lnk":
            return "软件快捷方式", ("桌面上多了个程序图标「%s」，一般是他刚装上/刚下的软件" % stem)
        if ext in (".url", ".website"):
            return "网址快捷方式", "桌面上多了个网址快捷方式「%s」" % stem
        if ext in (".exe", ".msi", ".msix"):
            return "安装包", "桌面上多了个安装程序「%s」，是刚下载的" % p.name
        if ext in (".zip", ".7z", ".rar", ".iso", ".tar", ".gz"):
            return "压缩包", "桌面上多了个压缩包「%s」，八成是刚下载的" % p.name
        return "", ""

    def _desk_locate_icon(self, path: str):
        """桌面新东西的图标在哪（物理像素，图标格子中心）；找不到返回 None。"""
        try:
            import screen_clicker as sc
            pos = sc.desktop_icon_positions()
            if not pos:
                return None
            name = os.path.basename(path)
            stem = os.path.splitext(name)[0]
            cands = [c for c in (name, stem) if c]
            lower = {str(k).lower(): v for k, v in pos.items()}
            for c in cands:
                hit = lower.get(c.lower())
                if hit:
                    return int(hit[0]), int(hit[1])
            # 桌面显示名可能隐藏扩展名 / 带「- 快捷方式」/ 被截断
            for k, v in pos.items():
                kl = str(k).lower()
                if not kl:
                    continue
                for c in cands:
                    cl = c.lower()
                    if len(cl) >= 3 and (kl in cl or cl in kl):
                        return int(v[0]), int(v[1])
        except Exception as exc:  # noqa: BLE001
            print("[desk] 找图标位置失败：%s" % exc, flush=True)
        return None

    def _desk_walk_to(self, x: int, y: int) -> None:
        """跑到桌面图标左边（放不下就右边）站好，准备看它。"""
        if self._probe_active():
            self._exit_probe()
        x, y = int(x), int(y)
        screen = QApplication.primaryScreen().geometry()
        dpr = float(self.devicePixelRatioF() or 1.0)
        lx, ly = x / dpr, y / dpr
        v = self._current_vb()
        gap = 40
        stand_x = int(lx - v[2] - gap)
        lo, hi = screen.left() - v[0], screen.right() - v[2]
        if stand_x < lo:
            stand_x = int(lx - v[0] + gap)
        stand_x = int(max(lo, min(hi, stand_x)))
        vis_cy = (v[1] + v[3]) / 2.0
        stand_y = int(ly - vis_cy) - self._stand_lift()
        stand_y = int(max(screen.top(), min(stand_y, screen.bottom() - self.H)))
        dx, dy = abs(stand_x - self.x()), abs(stand_y - self.y())
        print("[desk] 走位 -> (%d,%d) 图标=(%d,%d) 从 (%d,%d)"
              % (stand_x, stand_y, x, y, self.x(), self.y()), flush=True)
        if dx < 120 and dy < 90:
            self._goal_x = None
            self._goal_y = None
            self._walk_dir = 0
            self.move(stand_x, stand_y)
            QTimer.singleShot(280, self._desk_arrived)
            return
        self._goal_dir = 0
        self._goal_x = stand_x
        self._goal_y = stand_y
        self._walk_intent = "look"      # 跑去「看东西」：到站不探头
        self._probe_on_arrive = False
        self._walk()

    def _desk_arrived(self) -> None:
        """走到新东西旁边了：演一小段「看屏幕」（2.5 秒）再看，然后才说话。"""
        st = getattr(self, "_desk_cur", None)
        if not st or st.get("arrived"):
            return
        st["arrived"] = True
        try:
            names = [n for n, _f in self.actions.get("random", [])]
            if "看屏幕" in names:
                # 整段 241 帧≈10 秒，站着盯太久；只演前 60 帧（≈2.5 秒）
                self.play("random", variant="看屏幕", once=True, end=60)
                QTimer.singleShot(2600, self._desk_look_done)
                return
        except Exception:  # noqa: BLE001
            pass
        QTimer.singleShot(900, self._desk_look_done)

    def _desk_look_done(self) -> None:
        st = getattr(self, "_desk_cur", None)
        if not st:
            return
        st["look_done"] = True
        self._desk_try_speak()

    def _desk_finish(self) -> None:
        self._desk_cur = None
        self.end_task("desk")

    def _desk_analyze(self, path: str) -> None:
        """把新东西收进她的库（认得东西就分析内容）；结果经 sig_desk_info 回主线程。"""
        name = os.path.basename(path)
        kind_cn, hint = self._desk_kind(path)
        if kind_cn:
            # 软件/快捷方式/文件夹/压缩包：不用分析内容，直接收一条
            try:
                rec = INBOX.quick_record(path, kind_cn, hint)
                INBOX.add(rec)
                XLOG.log("desk", name, hint, file_kind=kind_cn)
            except Exception as exc:  # noqa: BLE001
                print("[desk] 收下 %s 失败：%s" % (path, exc), flush=True)
            self.sig_desk_info.emit({"name": name, "kind": kind_cn, "hint": hint,
                                     "digest": "", "summary": hint, "is_item": True})
            return

        def work() -> None:
            rec = None
            try:
                # 只读元数据 + 正文样本（≤4000 字），图片/二进制不读内容
                rec = INBOX.analyze(path)
            except Exception as exc:  # noqa: BLE001
                print("[desk] 分析失败 %s：%s" % (path, exc), flush=True)
            if rec:
                try:
                    INBOX.add(rec)
                except Exception as exc:  # noqa: BLE001
                    print("[desk] 写索引失败 %s：%s" % (path, exc), flush=True)
                try:
                    XLOG.log("fed", rec.get("name", ""), rec.get("summary", ""),
                             file_kind=rec.get("kind"), source="desk")
                except Exception:  # noqa: BLE001
                    pass
            try:
                self.sig_desk_info.emit(rec or {})
            except Exception:  # noqa: BLE001
                pass

        threading.Thread(target=work, daemon=True, name="pet-desk").start()

    def _desk_visit(self, path: str) -> None:
        """桌面多了东西：跑过去站到它旁边 → 看一眼 → 再就这个事回一句。"""
        name = os.path.basename(path)
        self.begin_task("desk", "看桌面新东西", ttl=60)
        self._desk_cur = {"path": path, "name": name, "at": time.time(),
                          "rec": None, "arrived": False, "look_done": False, "spoke": False}
        pt = self._desk_locate_icon(path)
        if pt:
            print("[desk] 新东西「%s」图标在 (%d,%d)，跑过去看" % (name, pt[0], pt[1]),
                  flush=True)
            self._desk_walk_to(pt[0], pt[1])
        else:
            print("[desk] 没找到「%s」的桌面图标位置，原地东张西望" % name, flush=True)
            try:
                self.play("turn", once=True, end=36)
            except Exception:  # noqa: BLE001
                pass
            QTimer.singleShot(1300, self._desk_arrived)
        self._desk_analyze(path)

    def _desk_try_speak(self) -> None:
        """到了、看了、也分析完了 → 就这件事回一句（气泡 + 语音）。"""
        st = getattr(self, "_desk_cur", None)
        if not st or st.get("spoke") or not st.get("arrived") or not st.get("look_done"):
            return
        if st.get("rec") is None:
            return
        st["spoke"] = True
        try:
            rec = st.get("rec") or {}
            name = str(rec.get("name") or "")
            if not name:
                self.say("桌上好像多了个东西，我碰不开。", priority=1, immediate=True)
                return
            kind = str(rec.get("kind") or "文件")
            summ = str(rec.get("summary") or "")
            digest = str(rec.get("digest") or "").strip() or summ
            hint = str(rec.get("hint") or "")
            if rec.get("is_item"):
                # 老大要的是「你下载了 xx 软件啊」这种——**名字得说出来**，不能泛泛「又折腾新玩意儿」
                fact = ("（系统事件）%s。用你自己的语气接一句（30 字内），"
                        "**把那东西的名字说进句子里**：像「哟，下了个 obs 啊」「又建了个文件夹」"
                        "「这不微信嘛」这种；别只泛泛说「又折腾新东西」，也别列清单。"
                        % (hint or ("桌面上多了个「%s」" % name)))
                self.say_about(fact, fallback="诶，桌上多了个「%s」。" % name)
            else:
                fact = ("（系统事件）桌面上刚出现《%s》，你刚走过去看过了。里头是这样的：%s\n"
                        "**别复述、别做内容简介**——那是档案不是回话。就当老大把东西推到你面前，"
                        "你接一句：你的判断/看法/提醒/吐槽都行（40 字内，说人话）。"
                        % (name, digest))
                self.say_about(fact, fallback="桌上多了个「%s」，%s。" % (name, summ or kind))
        except Exception as exc:  # noqa: BLE001
            print("[desk] 说话失败：%s" % exc, flush=True)
        finally:
            # 先松开任务占用，让 TTS 的「说话」动作能切进来；状态等话说完再清
            self.end_task("desk")
            QTimer.singleShot(10000, self._desk_finish)

    def _on_desk_info(self, rec) -> None:
        """主线程：桌面新东西分析完了 → 先记着，等她走到/看完再开口。"""
        st = getattr(self, "_desk_cur", None)
        if not st:
            return
        st["rec"] = rec or {}
        self._desk_try_speak()

    # ④ 事实日志 / 收件库的入口
    def _show_facts(self) -> None:
        from PySide6.QtWidgets import QMessageBox

        recs = XLOG.recent(14)
        if not recs:
            QMessageBox.information(self, "她刚才在干什么", "还没记下什么。")
            return
        # 2026-11-29 老大说看不懂：把内部 kind 翻成人话，内部 token（task:xxx）别露出来
        labels = {"task_start": "开始忙", "task_end": "忙完了", "action": "做了个动作",
                  "interrupted": "被打断", "fed": "收下东西", "desk": "看了看",
                  "fail": "没做成"}
        lines = []
        for rec in recs:
            when = str(rec.get("at") or "")[11:19]
            kind = str(rec.get("kind") or "")
            what = str(rec.get("what") or "")
            detail = str(rec.get("detail") or "")
            if ":" in what and what.split(":")[0] in ("task", "click", "feed", "desk"):
                what = ""            # 内部令牌，别给老大看
            head = labels.get(kind, kind)
            extra = what or detail
            lines.append("%s  %s%s" % (when, head, ("：" + extra[:40]) if extra else ""))
        lines.append("")
        lines.append("（一句话：%s）" % XLOG.summary(4))
        QMessageBox.information(self, "她刚才在干什么", "\n".join(lines))

    def _open_inbox_dialog(self) -> None:
        from PySide6.QtWidgets import QInputDialog, QMessageBox

        try:
            n, total = INBOX.stats()
            q, ok = QInputDialog.getText(
                self, "她收的东西",
                "搜一下（文件名/说明/标签都行，留空看最近的）：\n已经收了 %d 份，共 %.1f MB"
                % (n, total / 1024.0 / 1024.0))
            if not ok:
                return
            items = INBOX.search(q or "", 20)
            if not items:
                QMessageBox.information(self, "她收的东西", "没翻到。")
                return
            lines = []
            for it in items:
                lines.append("%s  [%s]  %s\n    %s" % (
                    str(it.get("at") or "")[5:16], it.get("kind"),
                    it.get("name"), it.get("summary")))
            QMessageBox.information(self, "她收的东西（%d）" % len(items), "\n".join(lines))
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "她收的东西", "打不开：%s" % exc)

    def _set_clip_watch(self, on: bool) -> None:
        self._clip_watch = bool(on)
        try:
            self._save_state()          # 位置/大小/采集窗 + clip_watch 一起落盘
        except Exception:  # noqa: BLE001
            pass
        if not on:
            self._clip_candidate = ""
            self._clip_pending = ""

    def _quit(self) -> None:
        if getattr(self, "_quitting", False):
            return
        self._quitting = True
        self._save_state()
        if self.stage is not None:
            try:
                self.stage.hide()
                self.stage.deleteLater()
            except Exception:  # noqa: BLE001
                pass
        gw = getattr(self, "_gw", None)
        if gw is not None and gw.poll() is None:
            try:
                gw.terminate()
            except Exception:  # noqa: BLE001
                pass
        # 2026-11-28 老大：网关跟桌宠一起开关，别在后台占性能。
        # 开机自启已经拿掉了（启动项和计划任务都备份在 D:\app1\paopao_pet_gateway\_nostart），
        # 现在只剩这条路：桌宠起 -> 网关起；桌宠关 -> 网关 + 它带起来的 TTS/气泡小工一起关。
        if getattr(self, "_restarting", False):
            print("[quit] 这是重启，不动网关和 TTS", flush=True)
        else:
            # 2026-12-05：先跟网关打个招呼，让它停语音、自己退（比直接 taskkill 干净）。
            # 网关可能是别的进程拉起来的（不是 _gw），所以后面还要按端口补一刀。
            try:
                req = urllib.request.Request(
                    GATEWAY_URL + "/quit", data=b"{}",
                    headers={"Content-Type": "application/json"})
                urllib.request.urlopen(req, timeout=1.2).read()
            except Exception:  # noqa: BLE001
                pass
            try:
                pid = gateway_pid()
                if pid:
                    kill_tree(pid, "网关")
                if KILL_TTS_ON_QUIT:
                    tts = port_owner(TTS_PORT)
                    if tts and tts != pid:
                        kill_tree(tts, "TTS")
                # 气泡小工（网关托盘）是网关的子进程，网关被单杀时它可能留着；
                # 它自己也有 pid 文件，顺手收掉，别在右下角留个没主的鲸鱼图标。
                try:
                    bpid_path = GATEWAY_DIR / "logs" / "bubble_host.pid"
                    _parts = (bpid_path.read_text(encoding="utf-8") or "").split()
                    bpid = int((_parts[0] if _parts else "0") or 0)
                    if bpid and bpid != os.getpid() and _pid_alive(bpid):
                        kill_tree(bpid, "气泡小工")
                    try:
                        bpid_path.unlink()
                    except OSError:
                        pass
                except (OSError, ValueError):
                    pass
            except Exception as exc:  # noqa: BLE001
                print("[quit] 收尾失败：%s" % exc, flush=True)
            # 自己的单实例锁也拿掉，下次双击能立刻起来
            try:
                _ONE_LOCK.unlink()
            except OSError:
                pass
        QApplication.quit()


_ONE_LOCK = Path(r"D:\app1\paopao_pet\paopao_pet.pid")


def _pid_alive(pid: int) -> bool:
    """锁文件里的 pid 还活着、而且还是个 python 吗。

    只看 pid 会被系统复用坑死：旧 pid 被别的程序占了，桌宠就永远起不来
    （2026-11-24 老大说「现在让她点她都不点了」，就是进程根本没跑起来）。
    """
    try:
        out = subprocess.run(
            ["tasklist", "/FI", "PID eq %d" % int(pid), "/FO", "CSV", "/NH"],
            capture_output=True, text=True, timeout=4).stdout or ""
        return "python" in out.lower()
    except Exception:  # noqa: BLE001
        return False


def _single_instance() -> bool:
    """只允许一个桌宠。多开会抢同一条 cmd 通道，表现就是「指令时灵时不灵、位置乱跑」。

    2026-11-24 加：**先等一会儿旧的退出去**。`{"restart_self": true}` 是「先起新的、旧的
    1.5 秒后再退」，新进程一上来旧的可能还在——不等就自己退出了，重启等于没成。
    """
    for _ in range(30):
        try:
            if not _ONE_LOCK.exists():
                break
            old = int((_ONE_LOCK.read_text(encoding="utf-8") or "0").strip() or 0)
        except Exception:  # noqa: BLE001
            break
        if not old or old == os.getpid() or not _pid_alive(old):
            break
        print("[single] 旧桌宠（pid %d）还在，等它退…" % old, flush=True)
        time.sleep(0.5)
    else:
        # 等满 15 秒还活着 = 真的是多开（不是重启），那就别抢
        print("[single] 已经有桌宠在跑，这个退出", flush=True)
        return False
    try:
        _ONE_LOCK.write_text(str(os.getpid()), encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    return True


def main() -> int:
    if not _single_instance():
        return 0
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    # 主线程先把 screen_clicker 导进来：它里面的 winsdk（OCR）在后台线程首次 import
    # 会报 "python311.dll conflicts"，必须在主线程预加载
    try:
        import screen_clicker  # noqa: F401
    except Exception:  # noqa: BLE001
        pass
    if ICON_FILE.is_file():
        app.setWindowIcon(QIcon(str(ICON_FILE)))
    pet = Pet()
    pet.show()
    pet._place_initial()
    # 2026-12-22：开场不再等网关/1400ms——show 后当场切到开场动画首帧，预存语音直接播，
    # 然后才做采集/网关等启动杂事，保证一露面就是开场，不会先演半个随机动作再被打断。
    pet.greet_on_open(delay_ms=0)
    if getattr(pet, "_capture_want", True):
        pet.set_capture(True)
    pet.start_gateway()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
