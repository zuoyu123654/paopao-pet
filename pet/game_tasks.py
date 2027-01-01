# -*- coding: utf-8 -*-
"""场景卡：把「点开始匹配 → 等准备出现 → 点准备」这种多步操作写成 JSON，让她按步跑。

设计要点
--------
- **点按钮一定要她跑过去**：每步 `click_text` 都是「OCR 认字 → 找到坐标 → 让她跑过去点」，
  不是背后偷偷发点击（老大要的就是这个表演感）。
- **开软件不用跑**：`open` 步直接 ShellExecute。
- **识别放后台线程**：OCR 一次几百毫秒，塞主线程会把 24fps 的动画卡住。
- **每一步都有超时**：找不到就停，别让她傻等；停的时候说清楚停在哪一步。

卡片文件：同目录 `game_tasks.json`，格式见文件里自带的例子。
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal

BASE_DIR = Path(__file__).resolve().parent
TASKS_FILE = BASE_DIR / "game_tasks.json"

# 星铁联动/多卡池页里「第几格 → 这一格叫什么」（进程内记，切成功一次就记下）
_HSR_SEEN = {}


def _flag(v) -> bool:
    """卡里传进来的布尔开关：没给时占位符会剩成 "{next}"，别把它当 True。"""
    return v in (True, 1, "1", "true", "True", "yes", "on")

DEFAULT_TASKS = {
    "打一把": {
        "say_start": "来了来了，帮你点匹配",
        "steps": [
            {"focus": ""},
            {"click_text": "开始匹配", "timeout": 8},
            # 1.5 小时还没匹配上就别傻等了：取消排队、收工（老大 2026-11-24 定的）
            {"wait_text": "准备", "timeout": 5400, "interval": 25, "say": "匹配到了",
             "on_timeout": [
                 {"say": "等了一个半小时还没匹配上，我先帮你取消排队"},
                 {"click_text": ["取消匹配", "取消排队", "停止匹配", "取消"], "timeout": 10},
                 {"say": "取消好了，不排了"},
                 {"stop": True},
             ]},
            {"click_text": "准备", "timeout": 6},
            {"say": "准备完了，放心打"},
        ],
    }
}


def load_tasks() -> dict:
    if not TASKS_FILE.is_file():
        try:
            TASKS_FILE.write_text(
                json.dumps(DEFAULT_TASKS, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError:
            pass
        return dict(DEFAULT_TASKS)
    try:
        data = json.loads(TASKS_FILE.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def fill_args(obj, args: dict):
    """把卡里的 {item} 这类占位符换成真值（`{"task": "打开菜单", "args": {"item": "背包"}}`）。

    2026-11-24 加的：同一步操作要按「背包/任务/地图…」变，总不能一个词写一张卡。
    """
    if not args:
        return obj
    if isinstance(obj, str):
        out = obj
        for k, v in args.items():
            out = out.replace("{%s}" % k, str(v))
        return out
    if isinstance(obj, list):
        return [fill_args(x, args) for x in obj]
    if isinstance(obj, dict):
        return {k: fill_args(v, args) for k, v in obj.items()}
    return obj


class TaskRunner(QObject):
    """跑一张场景卡。所有异步结果都通过 sig_done 回主线程。"""

    sig_done = Signal(object)     # {"ok": bool, "step": {...}, "data": ...}

    def __init__(self, pet):
        super().__init__(pet)
        self.pet = pet
        self.task_name = ""
        self.task: dict = {}
        self.steps: list = []
        self.idx = 0
        self.busy = False
        self._deadline = 0.0
        self.sig_done.connect(self._on_async)

    # ---------------- 对外 ----------------
    def start(self, name: str, args: dict | None = None) -> bool:
        tasks = load_tasks()
        task = tasks.get(name)
        if not isinstance(task, dict):
            self.pet.say("没有「%s」这张任务卡。" % name)
            print("[task] 没有这张卡：%s" % name, flush=True)
            return False
        task = fill_args(task, dict(args or {}))
        if self.busy:
            self.pet.say("手上还有一单没跑完呢。")
            return False
        self.task_name = name
        self.task = task
        self.steps = list(task.get("steps") or [])
        self.idx = 0
        self.busy = True
        # 2026-11-28：场景卡也是「一段系列任务」——占住身体，
        # 随机动作/碎碎念/说话动画/网关动作都别来插队（老大要的）
        try:
            self.pet.begin_task("task:%s" % name, "跑任务卡 %s" % name, ttl=180)
        except Exception:  # noqa: BLE001
            pass
        start_say = str(task.get("say_start") or "")
        if start_say:
            self.pet.say(start_say, priority=1)
        print("[task] 开始：%s（%d 步）" % (name, len(self.steps)), flush=True)
        QTimer.singleShot(400, self._next)
        return True

    def stop(self, why: str = "") -> None:
        if not self.busy:
            return
        self.busy = False
        try:
            self.pet.end_task("task:%s" % self.task_name)
            import experiences as XLOG
            XLOG.log("interrupted", "任务卡 %s" % self.task_name, why or "被中止")
        except Exception:  # noqa: BLE001
            pass
        print("[task] 中止：%s" % why, flush=True)
        if why:
            self.pet.say(why, priority=1)

    def status(self) -> dict:
        return {"busy": self.busy, "task": self.task_name,
                "step": self.idx, "total": len(self.steps)}

    # ---------------- 步进 ----------------
    def _next(self) -> None:
        if not self.busy:
            return
        if self.idx >= len(self.steps):
            self.busy = False
            try:
                self.pet.end_task("task:%s" % self.task_name)
            except Exception:  # noqa: BLE001
                pass
            # 卡里写 say_done: "" 就是**别再说「办完了」**——老大 2026-11-24 定的：
            # 游戏命令只留「答应去做」和「成功/失败」两句，收尾那句多余的别冒。
            done = self.task["say_done"] if "say_done" in self.task else "办完了。"
            if done:
                self.pet.say(str(done), priority=1)
            print("[task] 完成：%s" % self.task_name, flush=True)
            return
        step = self.steps[self.idx]
        self.idx += 1
        try:
            self._run_step(step)
        except Exception as exc:  # noqa: BLE001
            self.stop("卡在第 %d 步：%s" % (self.idx, exc))

    def _run_step(self, step: dict) -> None:
        if not isinstance(step, dict):
            QTimer.singleShot(0, self._next)
            return
        print("[task] 第 %d 步 %s" % (self.idx, json.dumps(step, ensure_ascii=False)[:120]),
              flush=True)

        if "say" in step:
            # 2026-11-25 02:1x 老大：切完卡池「气泡出得慢、而且不出声」
            # 1) immediate=True：立刻顶掉还在飘的旧气泡，不排队；
            # 2) 同时让网关用她的声音念一句（气泡 + 出声）。
            txt = str(step["say"])
            # 结果也交给模型说（它会把「切好了」这类事实说成一句短的口语）
            try:
                if hasattr(self.pet, "say_result"):
                    self.pet.say_result(txt)
                else:
                    self.pet.say(txt, priority=1, immediate=True)
            except Exception:  # noqa: BLE001
                try:
                    self.pet.say(txt, priority=1, immediate=True)
                except Exception:  # noqa: BLE001
                    pass
            QTimer.singleShot(120, self._next)
            return

        if "stop" in step:
            # 卡里用 {"stop": true} 收工（比如等匹配超时、取消完了就结束这一单）
            why = step["stop"]
            self.stop(str(why) if isinstance(why, str) else "")
            return

        if "sleep" in step:
            QTimer.singleShot(int(float(step["sleep"]) * 1000), self._next)
            return

        if "warp_guard" in step:
            # 抽卡前先确认真的在抽卡页（底下有「跃迁/祈愿/调频 N 次」）
            self._thread(self._do_warp_guard, step)
            return

        if "open" in step:
            self._thread(self._do_open, step)
            return

        if "focus" in step:
            self._thread(self._do_focus, step)
            return

        if "key" in step:
            self._thread(self._do_key, step)
            return

        if "pad_banner" in step:
            self._thread(self._do_pad_banner, step)
            return

        # 2026-12-12：《蓝色星原》观测（第五款游戏）
        if "lp_here" in step:
            self._thread(self._do_lp_here, step)
            return

        if "lp_key" in step:
            self._thread(self._do_lp_key, step)
            return

        if "lp_wait" in step:
            self._thread(self._do_lp_wait, step)
            return

        if "lp_start" in step:
            self._thread(self._do_lp_start, step)
            return

        if "lp_pick" in step:
            self._thread(self._do_lp_pick, step)
            return

        if "lp_after" in step:
            self._thread(self._do_lp_after, step)
            return

        # 2026-12-13：《星布谷地》星海唤舟
        if "sv_start" in step:
            self._thread(self._do_sv_start, step)
            return

        if "sv_pick" in step:
            self._thread(self._do_sv_pick, step)
            return

        if "sv_after" in step:
            self._thread(self._do_sv_after, step)
            return

        if "sv_result_ok" in step:
            self._thread(self._do_sv_result_ok, step)
            return

        if "sv_escape_order" in step:
            self._thread(self._do_sv_escape_order, step)
            return

        if "sv_say" in step:
            self._thread(self._do_sv_say, step)
            return

        if "sv_confirm" in step:
            self._thread(self._do_sv_confirm, step)
            return

        if "sv_close" in step:
            self._thread(self._do_sv_close, step)
            return

        if "lp_pull" in step:
            self._thread(self._do_lp_pull, step)
            return

        if "lp_skip" in step:
            self._thread(self._do_lp_skip, step)
            return

        if "lp_menu" in step:
            self._thread(self._do_lp_menu, step)
            return

        if "lp_close" in step:
            self._thread(self._do_lp_close, step)
            return

        if "pull" in step:
            self._thread(self._do_pull, step)
            return

        if "skip_cutscene" in step:
            self._thread(self._do_skip, step)
            return

        if "press_confirm" in step:
            self._thread(self._do_confirm, step)
            return

        if "press_key" in step:
            self._thread(self._do_press_key, step)
            return

        if "click_fx" in step:
            self._thread(self._do_click_fx, step)
            return

        if "nh_switch" in step:
            self._thread(self._do_nh_switch, step)
            return

        if "nh_banner" in step:
            self._thread(self._do_nh_banner, step)
            return

        if "gi_epi_cancel_ok" in step:
            self._thread(self._do_gi_epi_cancel_ok, step)
            return

        if "gi_epi_cancel" in step:
            self._thread(self._do_gi_epi_cancel, step)
            return

        if "gi_epi_open" in step:
            self._thread(self._do_gi_epi_open, step)
            return

        if "gi_epi" in step:
            self._thread(self._do_gi_epi, step)
            return

        if "gi_epi_ok" in step:
            self._thread(self._do_gi_epi_ok, step)
            return

        if "hsr_period" in step:
            self._thread(self._do_hsr_period, step)
            return

        if "hsr_check" in step:
            self._thread(self._do_hsr_check, step)
            return

        if "hsr_cut" in step:
            self._thread(self._do_hsr_cut, step)
            return

        if "gi_cut" in step:
            self._thread(self._do_gi_cut, step)
            return

        if "gi_banner" in step:
            self._thread(self._do_gi_banner, step)
            return

        if "nh_pull_route" in step:
            self._thread(self._do_nh_pull_route, step)
            return

        if "nh_pull_finish" in step:
            self._thread(self._do_nh_pull_finish, step)
            return

        if "nh_roll" in step:
            self._thread(self._do_nh_roll, step)
            return

        if "nh_roll_pull" in step:
            self._thread(self._do_nh_roll_pull, step)
            return

        if "nh_arc" in step:
            self._thread(self._do_nh_arc, step)
            return

        if "nh_arc_shop" in step:
            self._thread(self._do_nh_arc_shop, step)
            return

        if "nh_role" in step:
            self._thread(self._do_nh_role, step)
            return

        if "nh_open" in step:
            self._thread(self._do_nh_open, step)
            return

        if "nh_pull" in step:
            self._thread(self._do_nh_pull, step)
            return

        if "skip_scene" in step:
            self._thread(self._do_skip_scene, step)
            return

        if "skip_verify" in step:
            # 点完再看一眼：动画还在就补点一次（2026-11-24 老大说「跳过点偏了」——
            # 多半是第一下落在了没激活的窗口上，游戏只是把它切到前台，没收到点击）
            self._thread(self._do_skip_verify, step)
            return

        if "close_or_esc" in step:
            self._thread(self._do_close_or_esc, step)
            return

        if "close_results" in step:
            self._thread(self._do_close_results, step)
            return

        if "start_game" in step:
            self._thread(self._do_start_game, step)
            return

        if "random_click" in step:
            self._thread(self._do_random_click, step)
            return

        if "pad_menu" in step:
            self._thread(self._do_pad_menu, step)
            return

        if "pad" in step:
            self._thread(self._do_pad, step)
            return

        if "wait_text" in step:
            self._thread(self._do_wait_text, step)
            return

        if "click_text" in step:
            self._thread(self._do_find_text, step)
            return

        print("[task] 看不懂这一步：%s" % step, flush=True)
        QTimer.singleShot(0, self._next)

    # ---------------- 每个动作（在后台线程跑） ----------------
    def _thread(self, fn, step: dict) -> None:
        def _work() -> None:
            try:
                ok, data = fn(step)
            except Exception as exc:  # noqa: BLE001
                ok, data = False, str(exc)
            self.sig_done.emit({"ok": ok, "step": step, "data": data})
        threading.Thread(target=_work, daemon=True).start()

    def _do_open(self, step):
        import screen_clicker as sc
        ok, info = sc.open_app(str(step["open"]))
        return ok, info

    def _do_focus(self, step):
        """尽力切前台。切不过去不算失败——鼠标点一下本来就是「激活窗口」，
        真点的时候第一下会把它提到前面来（第二下才落到按钮上）。"""
        import screen_clicker as sc
        title = str(step.get("focus") or "")
        if not title:
            return True, "用当前前台窗口"
        hit = sc.find_window(title)
        ok = sc.focus_window(title)
        fg = sc.foreground_info() or {}
        print("[focus] 目标=%r 找到=%s 切过去=%s 现在前台=%r(%s)" % (
            title, hit and hex(hit[0]), ok, (fg.get("title") or "")[:30], fg.get("class")),
            flush=True)
        return True, ("切到 %s" % title) if ok else ("没切过去（可能在后面），接着点试试")

    def _game_rect(self):
        """游戏**客户区**的屏幕矩形。

        2026-11-24 19:5x：以前给的是窗口矩形（含边框+标题栏 38 像素），
        所有相对坐标都矮了一截——点「跳过」时落到标题栏的最小化按钮上（真机踩过）。
        """
        import screen_clicker as sc
        try:
            hwnd = sc.find_game_window()
            if hwnd:
                return sc.client_rect(hwnd) or sc._window_rect(hwnd)
        except Exception:  # noqa: BLE001
            pass
        return None

    def _do_pad_banner(self, step):
        """在调频页挑卡池：先扫一遍列表现场认，再走到底，最后 OCR 标题确认。

        step 形如：{"pad_banner": {"kind": "音擎", "name": "塞维里安", "slot": 1}}
        """
        import screen_clicker as sc
        spec = step.get("pad_banner") or {}
        if not isinstance(spec, dict):
            spec = {"kind": str(spec)}
        rect = self._game_rect()
        if not rect:
            return False, "没找到游戏窗口"
        # 「换个卡池 / 切换池」不带池名 = 往后切一个（2026-11-25 08:0x 统一口径）
        if _flag(spec.get("next")):
            scan = sc.zzz_banner_scan(rect, log=lambda m: print(m, flush=True))
            items = scan.get("items") or []
            if not items:
                return False, scan.get("error") or "扫不出卡池列表"
            cur = int(scan.get("cur") or 0)
            n = len(items)
            idx = (cur + 1) % n
            ok = sc.zzz_banner_goto(rect, idx, cur=cur, n=n,
                                    log=lambda m: print(m, flush=True))
            if not ok:
                return False, "没走到下一个池子"
            got = sc.zzz_gacha_title(rect)
            return True, "切到下一个卡池（%s）" % (got or "?")
        # 常驻/邦布：位置固定（最后两个），不用认字，直接按位置切
        kind0 = str(spec.get("kind") or "")
        if kind0 in ("常驻", "邦布") and not spec.get("name"):
            if not sc.zzz_on_gacha(rect):
                return False, "现在不在调频页（左侧没有卡池列表），先打开抽卡界面"
            if not sc.zzz_banner_goto_by_title(rect, kind0,
                                               log=lambda m: print(m, flush=True)):
                return False, "切不到%s池（标题一直对不上）" % kind0
            return True, "切到%s池" % kind0
        scan = sc.zzz_banner_scan(rect, log=lambda m: print(m, flush=True))
        items = scan.get("items") or []
        if not items:
            return False, scan.get("error") or "扫不出卡池列表"
        idx = sc.zzz_resolve_banner(items, kind=spec.get("kind"), name=spec.get("name"),
                                    slot=spec.get("slot"))
        if idx < 0:
            names = "、".join("%s(%s)" % (it["title"], it["type"]) for it in items)
            return False, "认不出要哪个池子（现在是：%s）" % names
        ok = sc.zzz_banner_goto(rect, idx, cur=int(scan.get("cur") or 0),
                                n=len(items), log=lambda m: print(m, flush=True))
        if not ok:
            return False, "没走到那个池子"
        got = sc.zzz_gacha_title(rect)
        want = items[idx]["title"]
        print("[banner] 停在：%s（目标：%s）" % (got, want), flush=True)
        # 安全闸：认出来的标题跟目标对不上就**别抽**（点错池子是要花抽数的）
        if want and got and want not in got and got not in want:
            return False, "停在「%s」，不是要的「%s」，没敢抽" % (got, want)
        return True, "选到卡池 %s" % (got or want)

    def _menu_bar_region(self):
        """绝区零菜单底部那排图标的区域（从游戏窗口算）。"""
        import screen_clicker as sc
        try:
            for hwnd, title, rect, mini in sc.list_windows():
                if hwnd == sc.find_game_window():
                    l, t, r, b = rect
                    return (l + 100, b - 280, r - 60, b - 10)
        except Exception:  # noqa: BLE001
            pass
        return None

    def _do_pad_menu(self, step):
        """用虚拟手柄打开绝区零菜单里的某一项：START → 按当前焦点补右/左 → A。

        为什么不能写死「右×3」：菜单会记住上次停在哪一页，从别的页开始右三下就点到别处了
        （2026-11-24 老大报的「按错了」）。所以先看**黄色高亮框**落在哪一项上，再算差几步。
        """
        import screen_clicker as sc
        name = str(step.get("pad_menu") or "").strip()
        if name not in sc.ZZZ_MENU:
            return False, "菜单里没「%s」这一项" % name
        target = sc.ZZZ_MENU.index(name)
        bar = self._menu_bar_region()
        rect = self._game_rect()
        # 已经在目标页面就别退出去重进
        if name == "调频" and rect and sc.zzz_on_gacha(rect):
            print("[pad] 已经在调频页了，不再重进", flush=True)
            return True, "已经在调频页"
        if name == "调频":
            sc.focus_window("绝区零")
            time.sleep(0.4)
            sc.pad_warmup()
            if sc.zzz_enter_gacha(rect, bar, log=lambda m: print(m, flush=True)):
                return True, "进了调频页"
            return False, "打不开调频页（右 2/3/1/4 下都试过了）"
        # 开菜单（按完回读确认，第一次 START 常被游戏吞掉），失败就别乱按
        sc.focus_window("绝区零")
        time.sleep(0.4)
        if not sc.zzz_open_menu(rect, bar, log=lambda m: print(m, flush=True)):
            return False, "菜单没开出来（START 按了没反应）"
        cur = sc.zzz_menu_focus(bar)
        # 焦点偶尔会差一格：按推算挪完再回读一次，不对就再补
        for _ in range(3):
            if cur == name:
                break
            if not cur:
                break
            delta = (target - sc.ZZZ_MENU.index(cur)) % len(sc.ZZZ_MENU)
            key = "right" if delta <= len(sc.ZZZ_MENU) / 2 else "left"
            n = delta if key == "right" else len(sc.ZZZ_MENU) - delta
            print("[pad] 焦点=%s 目标=%s → %s×%d" % (cur, name, key, n), flush=True)
            for _ in range(n):
                sc.pad_press(key, hold=0.09)
                time.sleep(0.24)
            cur = sc.zzz_menu_focus(bar)
        if cur and cur != name:
            print("[pad] 挪完焦点是 %s，不是 %s" % (cur, name), flush=True)
        sc.pad_press("a")
        time.sleep(1.6)
        return True, "打开了%s" % name

    def _do_pad(self, step):
        """按虚拟手柄（游戏过滤键鼠注入时的唯一办法）。"""
        import screen_clicker as sc
        names = step.get("pad")
        ok = sc.pad_press(names, hold=float(step.get("hold") or 0.12))
        return ok, "手柄 %s" % (names,)

    # ---------------- 《蓝色星原》观测（2026-12-12 加的第五款游戏） ----------------
    # 规矩（老大 2026-12-12）：**鼠标点的一定是她跑过去点**，不许在后台偷偷 click_at。
    # 所以切卡池拆成「规划 → 她点 → 读 → 不对再规划下一格」几步，点在主线程那套
    # `_click_screen`（跑过去、抬手、点）里完成。
    def _lp_arg(self, v):
        s = str(v or "").strip()
        return "" if "{" in s else s        # 没填的占位符（{name}）当没给

    def _do_lp_here(self, step):
        """已经在观测页就别再按 F3（按了可能是开关，会把页面关掉）。→ 跳过后面 2 步。"""
        import screen_clicker as sc
        if sc.lp_on_gacha(self._game_rect()):
            print("[lp] 已经在观测页，不用再开", flush=True)
            return True, {"skip": 2, "msg": "已经在观测界面"}
        return True, "不在观测页，按 F3 开"

    def _do_lp_key(self, step):
        """在游戏里按一个键（扫描码，游戏才认）。`{"lp_key": "f3"}`"""
        import screen_clicker as sc
        key = str(step.get("lp_key") or "").strip()
        ok = sc.hotkey([key], scan=True)
        print("[lp] 按 %s -> %s" % (key, ok), flush=True)
        return bool(ok), "按了 %s" % key

    def _do_lp_wait(self, step):
        """等观测页出来（开界面有动画）；一直不出来就插一段「Esc → 点观测」。"""
        import screen_clicker as sc
        rect = self._game_rect()
        if sc.lp_wait_page(rect, timeout=6.0):
            return True, {"done": True, "msg": "到观测界面了"}
        if _flag(step.get("retry", True)):
            print("[lp] F3 没开出来，改走 Esc 菜单点「观测」", flush=True)
            more = [{"key": "esc", "scan": True}, {"sleep": 1.2},
                    {"click_text": ["观测"], "timeout": 8}, {"sleep": 1.8},
                    {"lp_wait": True, "retry": False}]
            return True, {"more": more}
        return False, "没打开观测界面"

    # ---------------- 切卡池：规划 → 她点 → 读 ----------------
    def _lp_next_point(self, i):
        """算第 i 个卡池卡片的坐标（真正点由主线程让她跑过去）。"""
        import screen_clicker as sc
        rect = self._game_rect()
        if not rect:
            return False, "没找到游戏窗口"
        i = max(1, min(int(i), sc.LP_TAB_MAX))
        x, y = sc.lp_pool_point(rect, i)
        sc._LP_CUR[0] = i
        st = getattr(self, "_lp", None)
        if st is not None:
            st["i"] = i                 # ⚠ 一定要记下来：lp_after 靠它算「下一个点第几格」
        print("[lp] 这趟点第%d个卡池 (%d,%d)" % (i, x, y), flush=True)
        return True, {"x": int(x), "y": int(y), "label": "第%d个卡池" % i,
                      "hwnd": sc.find_game_window()}

    # ---------------- 《星布谷地》星海唤舟（2026-12-13） ----------------
    def _do_sv_start(self, step):
        """切卡池第一步：读主标题 + 扫左边一列，算出要点哪一个（坐标交回去让她点）。

        优先级：编号 > 名字 > 家具池（=上新奇物第三个）> 下一个。
        名字都写在卡片上，所以**先扫再点**，不用一格一格点开看。
        """
        import screen_clicker as sc
        rect = self._game_rect()
        if not rect:
            return False, "没找到游戏窗口"
        if not sc.sv_on_gacha(rect):
            if _flag(step.get("open_first", True)):
                again = {"game": self._lp_arg(step.get("sv_start") if isinstance(step.get("sv_start"), dict)
                                              else {}),
                         "index": (step.get("sv_start") or {}).get("index", 0)
                         if isinstance(step.get("sv_start"), dict) else 0,
                         "name": (step.get("sv_start") or {}).get("name", "")
                         if isinstance(step.get("sv_start"), dict) else "",
                         "next": (step.get("sv_start") or {}).get("next", False)
                         if isinstance(step.get("sv_start"), dict) else False}
                print("[sv] 不在唤舟页，先按 F3 打开", flush=True)
                return True, {"more": [{"key": "f3", "scan": True}, {"sleep": 1.6},
                                      {"sv_start": again, "open_first": False}]}
            return False, "现在不在星海唤舟页（先说「打开抽卡」）"
        spec = step.get("sv_start") or {}
        if not isinstance(spec, dict):
            spec = {}
        try:
            idx = int(self._lp_arg(spec.get("index")) or 0)
        except Exception:  # noqa: BLE001
            idx = 0
        name = self._lp_arg(spec.get("name"))
        nxt = _flag(spec.get("next"))
        kind = self._lp_arg(spec.get("kind"))
        cur = sc.sv_title(rect, known=[c[0] for c in sc.sv_cards(rect)])
        print("[sv] 现在这页：%r" % cur, flush=True)
        if name and sc.sv_same_pool(name, cur):
            return True, {"done": True, "skip": 1, "msg": "本来就在「%s」这一池" % name}
        if kind == "家具" and not idx and not name:
            idx = 3          # 上新奇物的家具池就是第三个
            print("[sv] 「家具池」= 上新奇物第三个", flush=True)
        self._sv = {"expect": "", "index": idx, "name": name, "next": nxt}
        if idx:
            ok, data = sc.sv_card_point(rect, idx, log=lambda m: print(m, flush=True))
        elif name:
            ok, data = sc.sv_card_point_by_name(rect, name, log=lambda m: print(m, flush=True))
        elif nxt:
            ok, data = sc.sv_next_point(rect, cur_name=cur, log=lambda m: print(m, flush=True))
        else:
            ok, data = sc.sv_card_point(rect, 1, log=lambda m: print(m, flush=True))
        if not ok:
            return False, str(data)
        if isinstance(data, dict):
            self._sv["expect"] = str(data.get("name") or "")
            try:
                self._sv["index"] = int([c[0] for c in sc.sv_cards(rect)].index(
                    str(data.get("name") or ""))) + 1
            except Exception:  # noqa: BLE001
                pass
        return True, data

    def _do_sv_pick(self, step):
        """接着点第 N 个（翻页用）。"""
        import screen_clicker as sc
        rect = self._game_rect()
        try:
            i = int(step.get("sv_pick") or 1)
        except Exception:  # noqa: BLE001
            i = 1
        st = getattr(self, "_sv", None)
        if st is not None:
            st["index"] = i
        ok, data = sc.sv_card_point(rect, i, log=lambda m: print(m, flush=True))
        if ok and isinstance(data, dict) and st is not None:
            st["expect"] = str(data.get("name") or "")
        return ok, data

    def _do_sv_after(self, step):
        """她点完了：等换池动画，读主标题验证。"""
        import screen_clicker as sc
        import time as _t
        rect = self._game_rect()
        st = getattr(self, "_sv", None)
        if not rect:
            return True, {"done": True, "msg": "收工"}
        _t.sleep(0.9)
        cur = ""
        for _ in range(4):
            cur = sc.sv_title(rect, known=[c[0] for c in sc.sv_cards(rect)])
            if cur:
                break
            _t.sleep(0.4)
        print("[sv] 换完这页：%r（期望 %r）" % (cur, (st or {}).get("expect")), flush=True)
        if not st:
            return True, {"done": True, "msg": "切好了"}
        expect = str(st.get("expect") or "")
        if expect and (sc.sv_same_pool(expect, cur) or sc._lp_name_hit(expect, cur)):
            # 记住「这个名字是第几个」，下次直接跳（换季对不上会自己删）
            try:
                sc.sv_remember(cur, int(st.get("index") or 0) or sc.SV_CUR[0])
            except Exception:  # noqa: BLE001
                pass
            return True, {"done": True, "skip": 1, "msg": "切到「%s」了" % expect}
        if st.get("next") and cur:
            return True, {"done": True, "skip": 1, "msg": "切到下一个了（%s）" % cur}
        return True, {"done": True, "skip": 1, "msg": "切好了"}

    def _do_sv_confirm(self, step):
        """抽卡确认弹窗的「确定」：按颜色找那颗深色药丸（认字会偏，真机点空过）。"""
        import screen_clicker as sc
        return sc.sv_dialog_ok(self._game_rect(), log=lambda m: print(m, flush=True))

    def _do_sv_escape_order(self, step):
        """点单界面兜底：Esc 回主界面 → Enter 开聊天 → 补一句「我不点了」。"""
        import time as _t
        import screen_clicker as sc
        rect = self._game_rect()
        if not rect:
            return False, "没找到游戏窗口"
        if not sc.sv_on_order_menu(rect):
            return True, {"done": True, "msg": "现在不在点单界面"}
        print("[sv] 在点单界面，Esc 退出去", flush=True)
        sc.hotkey(["esc"], scan=True)
        _t.sleep(1.3)
        sc.hotkey(["enter"], scan=True)
        _t.sleep(1.0)
        ok, said = sc.sv_chat_say(rect, "我不点了，就是来找你聊聊天的。",
                                  log=lambda m: print(m, flush=True))
        return True, {"done": True, "msg": "退出来了，也说了不点" if ok else "退出来了"}

    def _do_sv_say(self, step):
        """在游戏聊天框里说一句（剪贴板 + Ctrl+V + 随机延迟 + 回车）。"""
        import screen_clicker as sc
        text = self._lp_arg(step.get("sv_say"))
        return sc.sv_chat_say(self._game_rect(), text, log=lambda m: print(m, flush=True))

    def _do_sv_result_ok(self, step):
        """结果页点「确认」（按颜色找金色药丸）。"""
        import screen_clicker as sc
        return sc.sv_result_ok(self._game_rect(), log=lambda m: print(m, flush=True))

    def _do_sv_close(self, step):
        import screen_clicker as sc
        return sc.sv_close(self._game_rect(), log=lambda m: print(m, flush=True))

    def _do_lp_start(self, step):
        """切卡池第一步：读现在这一页，决定「本来就在 / 点第几格」，算好坐标交回去让她点。

        优先级：编号 > 名字（查记忆：第几格）> 类型（查记忆：哪一格是这个类型）> 下一个 > 从头翻。
        2026-12-12 二改：名字/类型都先查 `lp_pools.json`，**记得就直接跳那一格**——老大抱怨
        「每次都要一个一个点」，就是因为以前只记名字、不记每格是什么池。
        """
        import screen_clicker as sc
        rect = self._game_rect()
        if not rect:
            return False, "没找到游戏窗口"
        spec_raw = step.get("lp_start") if isinstance(step.get("lp_start"), dict) else {}
        if not sc.lp_on_gacha(rect):
            # 2026-12-13：不在观测页就别直接判失败——先按 F3 开出来再接着切
            # （老大常在大世界里直接说「切到花之舞卡池」）
            if _flag(step.get("open_first", True)):
                again = {"index": spec_raw.get("index", 0), "kind": spec_raw.get("kind", ""),
                         "name": spec_raw.get("name", ""), "next": spec_raw.get("next", False)}
                print("[lp] 不在观测页，先开界面再切", flush=True)
                return True, {"more": [{"lp_here": True}, {"lp_key": "f3"}, {"sleep": 1.5},
                                      {"lp_wait": True, "retry": False},
                                      {"lp_start": again, "open_first": False}]}
            return False, "现在不在观测界面（先说「打开抽卡界面」）"
        spec = spec_raw
        spec = {"index": self._lp_arg(spec.get("index")) or 0,
                "kind": self._lp_arg(spec.get("kind")),
                "name": self._lp_arg(spec.get("name")),
                "next": _flag(spec.get("next"))}
        try:
            spec["index"] = int(spec["index"] or 0)     # 卡里传进来的可能是 "0" 这种字符串
        except Exception:  # noqa: BLE001
            spec["index"] = 0
        name, kind = str(spec["name"]), str(spec["kind"])
        hint = {}
        if name:
            hint = sc.lp_mem_lookup(name) or {}
            if not kind and hint.get("kind"):
                kind = str(hint["kind"])
                print("[lp] 记忆里「%s」是%s池（%s）" % (name, kind, hint.get("banner") or "?"),
                      flush=True)
        want = sc.LP_KIND_ALIASES.get(kind, ()) if kind else ()
        before = sc.lp_read_settled(rect)
        print("[lp] 现在这页：%r（类型 %s）" % ((before.get("text") or "")[:26],
                                              before.get("kind") or "?"), flush=True)
        if name:
            txt = (before.get("text") or "") + "|" + sc.lp_feat_text(rect)
            if sc._lp_name_hit(name, txt):
                # 屏幕上就有这名字 → 本来就在这一页
                if sc._LP_CUR[0]:
                    sc.lp_remember(name, sc._LP_CUR[0],
                                   sc.LP_KIND_CN.get(before.get("kind") or "",
                                                     before.get("kind") or ""),
                                   before.get("name"))
                return True, {"done": True, "skip": 1, "msg": "本来就在「%s」这一池" % name}
        # ⚠ 按名字找的时候**不能用「类型对上了」当本来就在**：限定角色池可能有两个，
        #   老大要的是「屏幕上有涂山小玉这几个字」才算（2026-12-12 二改）。
        if not name and want and before.get("kind") in want:
            return True, {"done": True, "skip": 1,
                          "msg": "本来就在%s池（%s）" % (sc.LP_KINDS.get(before["kind"], ""),
                                                     before.get("name") or "?")}
        self._lp = {"spec": spec, "kind": kind, "want": want,
                    "before": before, "i": 0, "tried": 0, "hint_index": 0,
                    "hint_banner": str(hint.get("banner") or "")}
        idx = int(spec["index"] or 0)
        if idx:
            i = max(1, min(idx, sc.LP_TAB_MAX))
        elif spec["next"]:
            i = (sc._LP_CUR[0] % sc.LP_TAB_MAX) + 1
        elif name:
            # 记忆里「小玉」在第几格 → 直接点过去（没有记忆才从头翻）
            i = sc.lp_slot_by_name(name)
            self._lp["hint_index"] = i
            if i:
                print("[lp] 记忆里「%s」在第%d格，直接点它" % (name, i), flush=True)
            else:
                print("[lp] 记忆里没有「%s」，从第1格开始认" % name, flush=True)
        else:
            i = sc.lp_slot_by_kind(kind) if kind else 0
            self._lp["hint_index"] = i
            if i:
                print("[lp] 记忆里%s池在第%d格，直接点它" % (kind or "?", i), flush=True)
        if not i:
            i = 1
        self._lp["tried"] = 1
        return self._lp_next_point(i)

    def _do_lp_pick(self, step):
        """接着点第 N 个（按名字/类型找的时候一格一格翻）。"""
        st = getattr(self, "_lp", None)
        if st is not None:
            st["tried"] = int(st.get("tried", 0)) + 1
        try:
            i = int(step.get("lp_pick") or 1)
        except Exception:  # noqa: BLE001
            i = 1
        return self._lp_next_point(max(1, min(i, 4)))

    def _do_lp_after(self, step):
        """她点完了：等换池动画 → 读右上角 → 对上了收工；没对上接着点下一格。

        读到的每一格都记进 `lp_pools.json` 的 `slots`（第几格是什么池），下次按类型/名字能直接跳。
        """
        import screen_clicker as sc
        import time as _t
        rect = self._game_rect()
        st = getattr(self, "_lp", None)
        if not st or not rect:
            return True, {"done": True, "msg": "收工"}
        _t.sleep(sc.LP_ANIM_WAIT)          # 换池动画约 1 秒，动画完右上角才是新池
        info = sc.lp_read_settled(rect)
        spec = st["spec"]
        i = int(st.get("i") or 0)
        kind_cn = sc.LP_KIND_CN.get(info.get("kind") or "", info.get("kind") or "")
        print("[lp] 第%d个：%r（类型 %s）" % (i, (info.get("text") or "")[:26],
                                            info.get("kind") or "?"), flush=True)
        feat = ""
        if spec.get("name"):
            feat = sc.lp_feat_text(rect)
            print("[lp] 第%d个 主推名候选：%r" % (i, feat[:60]), flush=True)
        # 不管对没对上，先把这一格记下来（下次按类型切就不用翻）
        if info.get("kind") or info.get("name"):
            sc.lp_remember_slot(i, info.get("name"), kind_cn, feat)
        honest = True                      # 这一格能不能算「就是老大要的那个名字」
        if spec.get("name"):
            if sc._lp_name_hit(spec["name"], (info.get("text") or "") + "|" + feat):
                sc.lp_remember(spec["name"], i, kind_cn, info.get("name"), feat)
                return True, {"done": True, "msg": "切到「%s」了" % spec["name"]}
            if i and i == int(st.get("hint_index") or 0):
                # 记忆里那一格：名字没认出来时，只有**还是原来那个池**（池名没变）才允许按类型认。
                # 池名变了 = 限定池换了 → 旧名字过期，删掉，接着一格一格认（老大要的「以屏幕为准」）。
                hb = str(st.get("hint_banner") or "")
                nb = str(info.get("name") or "")
                same_pool = bool(hb and nb and sc._lp_name_hit(hb, nb))
                if same_pool and st["want"] and info.get("kind") in st["want"]:
                    print("[lp] 「%s」这名字屏幕上没认出来，但第%d格还是原来那个池（%s）→ 按类型认"
                          % (spec["name"], i, nb), flush=True)
                else:
                    print("[lp] 记忆里「%s」在第%d格，但池名/类型对不上（现在 %r）→ 删掉旧记忆，接着翻"
                          % (spec["name"], i, nb or None), flush=True)
                    sc.lp_forget(spec["name"])
                    honest = False
        if st["want"] and info.get("kind") in st["want"] and honest:
            if spec.get("name"):
                sc.lp_remember(spec["name"], i, kind_cn, info.get("name"), feat)
            return True, {"done": True,
                          "msg": "切到%s池了（%s）" % (sc.LP_KINDS.get(info["kind"], ""),
                                                 info.get("name") or "?")}
        if spec.get("next"):
            if (info.get("text") or "") and (info.get("text") != (st["before"].get("text") or "")):
                return True, {"done": True,
                              "msg": "切到下一个了（%s）" % (info.get("name") or
                                                       info.get("kind") or "?")}
        if spec.get("index"):
            return True, {"done": True, "msg": "切到第%d个卡池" % i}
        if int(st.get("tried") or 0) >= sc.LP_TAB_MAX:
            return False, "四个卡池都翻遍了，没找到%s" % (spec.get("name") or st["kind"] or "那个池")
        nxt = (i % sc.LP_TAB_MAX) + 1
        print("[lp] 不是这一个，接着点第%d个" % nxt, flush=True)
        return True, {"more": [{"lp_pick": nxt}, {"lp_after": True}]}

    def _do_lp_pull(self, step):
        """抽：算出「观测十次 / 观测一次」的位置，交回主线程让她跑过去点。"""
        import screen_clicker as sc
        spec = step.get("lp_pull")
        times = spec.get("times", 10) if isinstance(spec, dict) else (spec or 10)
        try:
            times = int(times)
        except Exception:  # noqa: BLE001
            times = 10
        return sc.lp_pull_target(self._game_rect(), times=times,
                                 log=lambda m: print(m, flush=True))

    def _do_lp_skip(self, step):
        """抽卡演出里的「跳过」：右上角深色圆底 「>>」（没字，按颜色找）。坐标交回去让她点。"""
        import screen_clicker as sc
        return sc.lp_skip_target(self._game_rect(), log=lambda m: print(m, flush=True))

    def _do_lp_menu(self, step):
        """玩家菜单（Esc 那页）里的一项：有快捷键就直接按，没有就 OCR 点。"""
        import screen_clicker as sc
        item = str(step.get("lp_menu") or "").strip()
        return sc.lp_menu_target(self._game_rect(), item,
                                 log=lambda m: print(m, flush=True))

    def _do_lp_close(self, step):
        """关掉观测页（找 ✕，没有就 ESC）。"""
        import screen_clicker as sc
        return sc.lp_close_page(self._game_rect(), log=lambda m: print(m, flush=True))

    def _do_pull(self, step):
        """抽十连：按 Y → **抽开头就停**（跳动画/关结果页等老大的口令）。

        卡里写 `{"pull": true}`；`{"pull": {"dry_run": true}}` 只验到确认框。
        """
        import screen_clicker as sc
        spec = step.get("pull")
        dry = bool(isinstance(spec, dict) and spec.get("dry_run"))
        rect = self._game_rect()
        if not rect:
            return False, "没找到游戏窗口"
        ok, why = sc.zzz_pull_once(rect, log=lambda m: print(m, flush=True), dry_run=dry)
        return ok, why

    def _do_skip(self, step):
        """老大说「跳过」：只在真看到「跳过」时按 START。"""
        import screen_clicker as sc
        rect = self._game_rect()
        return sc.zzz_skip_now(rect, log=lambda m: print(m, flush=True))

    def _do_confirm(self, step):
        """老大说「确认/关闭」：有确认框或「调频结果」页才按 A。"""
        import screen_clicker as sc
        rect = self._game_rect()
        return sc.zzz_press_confirm(rect, log=lambda m: print(m, flush=True))

    def _do_press_key(self, step):
        """按一下键（Esc 开/关菜单用）。`{"press_key": "esc"}`"""
        import screen_clicker as sc
        key = str(step.get("press_key") or "")
        ok = sc.press_key(key)
        print("[key] 按下 %r -> %s" % (key, ok), flush=True)
        return bool(ok), "按了 %s" % key

    def _do_click_fx(self, step):
        """按**客户区比例**点一下：`{"click_fx": [0.655, 0.706]}`。

        认不出字的按钮（异环的「研募」、图三那个盒盒）就用这个。
        """
        import screen_clicker as sc
        fx, fy = step["click_fx"]
        rect = self._game_rect()
        if not rect:
            return False, "没找到游戏窗口"
        x = int(rect[0] + (rect[2] - rect[0]) * float(fx))
        y = int(rect[1] + (rect[3] - rect[1]) * float(fy))
        print("[click] 按比例点 (%.3f,%.3f) -> (%d,%d)" % (float(fx), float(fy), x, y), flush=True)
        return True, {"x": x, "y": y, "label": str(step.get("label") or "那个按钮")}

    def _do_nh_switch(self, step):
        """《异环》切卡池：先确认在哪一页（进了池子先 ESC 退出），再按名字或序号切。

        老大 2026-11-24 22:0x 的规则：
          * 在角色卡池页说「切换卡池」就切角色池；在弧盘页说「切换卡池」就切弧盘池；
          * 已经在池子里面（掷骰/研募）要先按 ESC 退回列表；
          * 支持说名字：「切换到真红卡池」「切换到回音池」。
        按名字切是**这里自己点**（点完还要等 2 秒读名字验证），按序号切交回主线程跑过去点。
        """
        import screen_clicker as sc
        import time as _t

        spec = step.get("nh_switch") or {}
        if not isinstance(spec, dict):
            spec = {}
        rect = self._game_rect()
        if not rect:
            return False, "没找到游戏窗口"
        name = str(spec.get("name") or "").strip()
        kind = str(spec.get("kind") or "auto")
        index = spec.get("index") or 0
        log = lambda m: print(m, flush=True)   # noqa: E731

        # kind=auto 时**跟着当前页面走**（在弧盘页说「切换卡池」就切弧盘，别 ESC 退出去）
        page = sc.nh_ensure_list(rect, kind=(kind if kind in ("role", "arc") else "auto"),
                                 log=log)
        if page not in ("role", "arc"):
            return False, "没认出在哪个卡池页（按了 ESC 也没退回列表）"
        log("[nh] 当前在 %s 卡池页" % ("角色" if page == "role" else "弧盘"))
        if kind not in ("role", "arc"):
            kind = page

        if name:
            ok, msg = sc.nh_switch_by_name(rect, name, kind=kind, log=log)
            if ok:
                return True, msg
            # 名字不在这一页（比如在角色页说「回音」——那是弧盘池）→ 换到另一边再找一次
            if str(spec.get("kind") or "auto") == "auto":
                other = "arc" if page == "role" else "role"
                log("[nh] 这页没对上「%s」，去%s卡池页再找一次" % (
                    name, "弧盘" if other == "arc" else "角色"))
                page2 = sc.nh_ensure_list(rect, kind=other, log=log)
                if page2 in ("role", "arc"):
                    ok2, msg2 = sc.nh_switch_by_name(rect, name, kind=other, log=log)
                    return bool(ok2), msg2
            return False, msg
        try:
            idx = int(index or 1)
        except Exception:  # noqa: BLE001
            idx = 1
        ok, info = sc.nh_banner_target(rect, index=idx, kind=kind, log=log)
        return ok, info

    def _do_nh_banner(self, step):
        """《异环》切卡池：算第 N 个卡池的位置（真正点交回主线程跑过去点）。"""
        import screen_clicker as sc
        spec = step.get("nh_banner") or {}
        index = spec.get("index", 1)
        kind = str(spec.get("kind") or "role")
        rect = self._game_rect()
        return sc.nh_banner_target(rect, index=index, kind=kind,
                                   log=lambda m: print(m, flush=True))

    def _do_gi_epi_cancel_ok(self, step):
        """取消定轨的二次确认：点弹窗里的「确认」。"""
        import screen_clicker as sc
        return sc.gi_epi_cancel_ok(self._game_rect(), log=lambda m: print(m, flush=True))

    def _do_gi_epi_cancel(self, step):
        """取消定轨：点那页底下的「取消定轨」。"""
        import screen_clicker as sc
        return sc.gi_epi_cancel(self._game_rect(), log=lambda m: print(m, flush=True))

    def _do_gi_epi_open(self, step):
        """只把定轨界面打开（已经开着就不点）。"""
        import screen_clicker as sc
        return sc.gi_epi_open(self._game_rect(), log=lambda m: print(m, flush=True))

    def _do_gi_epi(self, step):
        """原神武器池定轨第一步：没开对话框就点「神铸定轨」，开着了就选第 N 把武器。"""
        import screen_clicker as sc
        spec = step.get("gi_epi") or {}
        which = spec.get("which", 0) if isinstance(spec, dict) else spec
        return sc.gi_epi_target(self._game_rect(), which=which,
                                log=lambda m: print(m, flush=True))

    def _do_gi_epi_ok(self, step):
        """原神武器池定轨第二步：点「定轨」确认。"""
        import screen_clicker as sc
        return sc.gi_epi_confirm(self._game_rect(), log=lambda m: print(m, flush=True))

    def _do_hsr_period(self, step):
        """联动卡池：点上面的「第1期 / 第2期」——**先确认真的在联动页**再点。

        2026-11-25 08:0x：以前不管在哪一页都盲点 (716,706)，在别的卡池页会点到角色图。
        现在先读抬头，认不到「联动/Fate/UBW」就直接说不在联动页，不乱点。
        """
        import screen_clicker as sc
        spec = step.get("hsr_period") or {}
        period = spec.get("period", 1) if isinstance(spec, dict) else 1
        rect = self._game_rect()
        if not rect:
            return False, "没找到游戏窗口"
        try:
            if not sc.hsr_is_fate(rect):
                return False, "现在不在联动卡池页，没找到「第1期/第2期」，没敢点"
        except Exception as exc:  # noqa: BLE001
            print("[hsr] 判联动页出错（照常点）：%s" % exc, flush=True)
        return sc.hsr_period_target(rect, which=period,
                                    log=lambda m: print(m, flush=True))

    def _hsr_nudge(self, sc, rect, idx, before, want_name):
        """上下各挪 12 像素再点一次，看能不能对上名字（坐标偏一点时自愈）。"""
        import time as _t
        try:
            x, y = sc.hsr_tab_point(rect, idx)
        except Exception:  # noqa: BLE001
            return False
        for dy in (-12, 12):
            try:
                sc.click_at(x, y + dy)
                _t.sleep(0.5)
                t2 = sc.hsr_header_text(rect)
            except Exception:  # noqa: BLE001
                continue
            print("[hsr] 微调 dy=%d → %s" % (dy, (t2 or "?")[:18]), flush=True)
            if sc._name_hit(want_name, t2):
                return True
        return False

    def _do_hsr_check(self, step):
        """星铁切完读一下牌子，把「这个池子在第几格」记下来；不对就报失败（别假报成功）。"""
        import screen_clicker as sc
        spec = step.get("hsr_check") or {}
        if not isinstance(spec, dict):
            spec = {}
        rect = self._game_rect()
        # 读之前把游戏切到前台（不在前台会截到别的窗口，OCR 全是别人的字）
        try:
            hw = sc.find_game_window()
            if hw:
                sc.focus_hwnd(hw)
        except Exception:  # noqa: BLE001
            pass
        # 2026-11-25 06:0x：检查也得用**新读法**（含中间名牌），
        # 不然明明切到了「星神★阿哈」还会判成「不是阿哈那一池」
        text = sc.hsr_header_text(rect) or sc.hsr_badge(rect)
        kind = sc.hsr_kind(text)
        want_kind = str(spec.get("kind") or "")
        try:
            idx = int(spec.get("index") or 0)
        except Exception:  # noqa: BLE001
            idx = 0
        print("[hsr] 现在这页：%r（%s）" % (text[:40], kind or "?"), flush=True)
        # 名字记下来：同一个池子下次直接跳
        # 2026-11-25 07:2x：记**左上角那个干净卡池名**（神代金扉/魔石赤染流光），
        # 别再把「Fate[UBW]联动跃迁…」这种整段 OCR 噪声当 key 塞进 hsr_pools.json。
        # ⚠ 多卡池页/联动页**不记**：这里的 idx 是「里面第几格」，
        # 而 hsr_find_by_name 查记忆时点的是**外面那一列**——记进去下次会点错层。
        multi = any(w in text for w in ("·", "•", "・", "．", "联动", "Fate", "UBW"))
        if idx and not multi:
            clean = sc.hsr_page_name(rect)
            if clean:
                sc.hsr_remember(clean[:20], idx)
            elif text:
                sc.hsr_remember(text[:20], idx)
        want_name = str(spec.get("name") or "").strip()
        # 2026-11-25 06:0x 老大报「三偏下、四偏上」：点歪了就**上下微调再点一次**
        if want_name and text and want_name not in text and idx:
            ok2 = self._hsr_nudge(sc, rect, idx, text, want_name)
            if ok2:
                return True, {"done": True, "msg": "微调后切到了"}
        if want_name and text and want_name not in text:
            return False, "切到的不是「%s」那一池" % want_name
        if want_kind and kind and kind != want_kind:
            return False, "切到的不是%s那一池" % want_kind
        if not text:
            # 认不出这页是什么：别急着说成功，自己往下微调再点一次
            import screen_clicker as sc
            try:
                idx = int(spec.get("index") or 0)
            except Exception:  # noqa: BLE001
                idx = 0
            if idx:
                ok, info = sc.hsr_verify(rect, index=idx, before="",
                                         log=lambda m: print(m, flush=True))
                if ok and isinstance(info, dict) and info.get("x") is not None:
                    return False, "认不出，重试中"
        return True, {"done": True, "msg": "切好了"}

    def _do_hsr_cut(self, step):
        """星铁切卡池：给了序号就点第 N 个；给了类型就按牌子翻。"""
        import screen_clicker as sc
        spec = step.get("hsr_cut") or {}
        if not isinstance(spec, dict):
            spec = {}
        rect = self._game_rect()
        log = lambda m: print(m, flush=True)   # noqa: E731
        # 2026-11-25 07:4x：先确认真的停在跃迁页。登录/加载/公告页上乱点会点到别处，
        # 而且 OCR 会把弹窗字当成「这页的名字」，假报切好了（真机踩过）。
        try:
            if rect and not sc.warp_page_visible(rect):
                return False, "现在不在跃迁页（可能在登录/加载），先打开抽卡界面"
        except Exception as exc:  # noqa: BLE001
            print("[hsr] 判跃迁页出错（照常继续）：%s" % exc, flush=True)
        kind = str(spec.get("kind") or "")
        name = str(spec.get("name") or "")
        if _flag(spec.get("next")):
            # 「换个卡池 / 切换池」不带编号 = 往后切一个（2026-11-25 08:0x 统一口径）
            return sc.hsr_next_target(rect, log=log)
        if name:
            # 2026-11-25 05:5x：以前这里调的是**老的** hsr_target_by_name（没有行为判断），
            # 新写的 hsr_find_by_name 才是带「外面翻 + 里面点」的那套
            fn = getattr(sc, "hsr_find_by_name", None) or sc.hsr_target_by_name
            return fn(rect, name, log=log)
        if kind:
            return sc.hsr_switch_kind(rect, kind, log=log)
        try:
            idx = int(spec.get("index") or 1)
        except Exception:  # noqa: BLE001
            idx = 1
        # 2026-11-25 05:5x 老大：**在这种多卡池的页面**说「切卡池几」= 切里面第几個
        # 2026-11-25 07:2x 修「点卡池4点到卡池3」：
        #   1) 坐标现在按实机量的是**卡片中心**（联动四张：0.521/0.611/0.703/0.792）；
        #   2) 以前 hsr_inner_target 按 3 张夹 index，说 4 会被夹成 3 —— 已在 screen_clicker 修掉；
        #   3) 以前点歪了会 dy=±34/±68 挨着再点——那已经跨到相邻卡片了（点4点到3的另一半原因）；
        #      现在只点目标卡片中心一次，名字没变就判「本来就在这一格」。
        try:
            # 一次 OCR 同时判「里面还有没有卡池」「是不是联动四格」，
            # 后面算坐标直接用这个 fate，别再来回读（读一次要一两秒）
            has_inner, fate = sc.hsr_inner_layout(rect)
            inner_ys = sc.HSR_FATE_INNER_Y if fate else sc.HSR_INNER_Y
            # 「卡池N」的歧义在这里解决：这一页既有里面又有外面时，
            # N 在里面的范围内就点里面（多角色页=第 N 个角色），
            # N 超过里面张数（比如 3 个角色的页说「卡池4」）就点**外面第 N 格**，
            # 不再把它夹成里面第 3 个（那就是「想切第4个池、结果切到第3个角色」）。
            if has_inner and 1 <= idx <= len(inner_ys):
                import time as _t
                before = sc.hsr_page_name(rect) or sc.hsr_header_text(rect)
                target = sc.hsr_inner_target(rect, index=idx, log=log, fate=fate)
                if target and target[0] and isinstance(target[1], dict) and target[1].get("x") is not None:
                    info = target[1]
                    tx, ty = int(info["x"]), int(info["y"])
                    hwnd = info.get("hwnd") or 0
                    # 本来就在这一格（重启后第一次可能不知道，那就照点一下，不变也算在）
                    if before and _HSR_SEEN.get(idx) == before:
                        log("[hsr] 现在就在第%d个（%s），不用动" % (idx, before[:12]))
                        return True, {"done": True, "msg": "本来就在第%d个" % idx}
                    ok_click = sc.click_at(tx, ty, expect_hwnd=hwnd)
                    _t.sleep(0.7)
                    after = sc.hsr_page_name(rect) or sc.hsr_header_text(rect)
                    if not ok_click:
                        # 目标点被别的窗口压着（她的窗/浏览器），这一下不算数
                        log("[hsr] 第%d个那点被挡住了，没点成" % idx)
                    elif after and after != before:
                        _HSR_SEEN[idx] = after
                        log("[hsr] 里面第%d个点动了（%s → %s），收工" % (idx, before[:8], after[:12]))
                        return True, {"done": True, "msg": "切到里面第%d个" % idx}
                    elif after:
                        # 点下去页面名字没变 = 本来就在这一格（点同一张卡不会换页）。
                        # 但要先排掉「她那扇窗压在卡片上把点击吃了」——那不是「已经在」。
                        try:
                            _root, _pid = sc.point_owner(tx, ty)
                        except Exception:  # noqa: BLE001
                            _pid = 0
                        if _pid and _pid == sc._own_pid:
                            log("[hsr] 她那扇窗正压在那一格上，点击被吃了（不是已经在这一格）")
                            return False, "她挡着第%d格，没点成" % idx
                        _HSR_SEEN[idx] = after
                        log("[hsr] 里面第%d个点了没变化，本来就在这一格（%s）" % (idx, after[:12]))
                        return True, {"done": True, "msg": "本来就在第%d个" % idx}
                    else:
                        log("[hsr] 里面第%d个点完认不出这页，再点一下试试" % idx)
                        sc.click_at(tx, ty, expect_hwnd=hwnd)
                        _t.sleep(0.7)
                        after = sc.hsr_page_name(rect) or sc.hsr_header_text(rect)
                        if after:
                            _HSR_SEEN[idx] = after
                            return True, {"done": True, "msg": "切到里面第%d个" % idx}
                    log("[hsr] 里面点了没反应，改点外面第%d格" % idx)
        except Exception as exc:  # noqa: BLE001
            print("[hsr] 里面试的时候出错（不影响）：%s" % exc, flush=True)
        # 2026-11-25 06:0x：外面这一列也**点了自己看看动没动**，偏了就上下挪着再点
        import time as _t
        before = sc.hsr_page_name(rect) or sc.hsr_header_text(rect)
        x, y = sc.hsr_tab_point(rect, idx)
        for dy in (0, -14, 14, -28, 28):
            sc.click_at(x, y + dy)
            _t.sleep(0.6)
            after = sc.hsr_page_name(rect) or sc.hsr_header_text(rect)
            if after and after != before:
                log("[hsr] 第%d格 dy=%d 点动了（%s → %s）" % (idx, dy, before[:8], after[:8]))
                return True, {"done": True, "msg": "切到第%d格" % idx}
        return False, "第%d格点了没反应" % idx

    def _do_gi_cut(self, step):
        """原神切卡池总入口：能用「第几个」就用格子点；给了名字就按名字翻；否则按池子类型按 E。"""
        import screen_clicker as sc
        spec = step.get("gi_cut") or {}
        if not isinstance(spec, dict):
            spec = {}
        rect = self._game_rect()
        index = spec.get("index") or 0
        name = str(spec.get("name") or "").strip()
        pool = str(spec.get("pool") or "").strip()
        log = lambda m: print(m, flush=True)   # noqa: E731
        try:
            idx = int(index)
        except Exception:  # noqa: BLE001
            idx = 0
        if idx > 0:
            return sc.gi_switch_to_index(rect, index=idx, log=log)
        if name:
            return sc.gi_switch_by_name(rect, name, log=log)
        if _flag(spec.get("next")):
            # 「换个卡池 / 切换池」不带编号 = 往后切一个（2026-11-25 08:0x 统一口径）
            return sc.gi_next_banner(rect, log=log)
        return sc.gi_switch_banner(rect, want=pool or "role", log=log)

    def _do_gi_banner(self, step):
        """原神切卡池：按 E 循环，每按一次认一下固定文字（老大 2026-11-25 给的规则）。"""
        import screen_clicker as sc
        spec = step.get("gi_banner")
        want = spec if isinstance(spec, str) else (spec or {}).get("pool", "role")
        return sc.gi_switch_banner(self._game_rect(), want=str(want),
                                   log=lambda m: print(m, flush=True))

    def _do_nh_pull_route(self, step):
        """异环抽卡第一步：按**当前页面**决定抽角色（进棋盘）还是抽弧盘（点研募）。"""
        import screen_clicker as sc
        spec = step.get("nh_pull_route") or {}
        times = spec.get("times", 1) if isinstance(spec, dict) else 1
        try:
            times = int(times)
        except Exception:  # noqa: BLE001
            times = 1
        self._nh_times = times
        return sc.nh_pull_route(self._game_rect(), times=times,
                                log=lambda m: print(m, flush=True))

    def _do_nh_pull_finish(self, step):
        """异环抽卡第二步：角色那条路再点「掷骰 N 次」；弧盘那条路已经抽了。"""
        import screen_clicker as sc
        times = int(getattr(self, "_nh_times", 1) or 1)
        return sc.nh_pull_finish(self._game_rect(), times=times,
                                 log=lambda m: print(m, flush=True))

    def _do_nh_roll(self, step):
        """《异环》抽角色第一步：进棋盘（已经在棋盘就不点）。"""
        import screen_clicker as sc
        return sc.nh_roll_target(self._game_rect(), log=lambda m: print(m, flush=True))

    def _do_nh_roll_pull(self, step):
        """《异环》抽角色第二步：点「掷骰 1 次 / 10 次」。"""
        import screen_clicker as sc
        spec = step.get("nh_roll_pull") or {}
        times = spec.get("times", 1) if isinstance(spec, dict) else 1
        return sc.nh_roll_pull_target(self._game_rect(), times=times,
                                      log=lambda m: print(m, flush=True))

    def _do_nh_arc(self, step):
        """打开弧盘研募第一步：算出下一个要点的位置（让她跑过去点）。"""
        import screen_clicker as sc
        return sc.nh_arc_target(self._game_rect(), log=lambda m: print(m, flush=True))

    def _do_nh_arc_shop(self, step):
        """打开弧盘研募第二步：在商城页点「弧盘商店」。"""
        import screen_clicker as sc
        return sc.nh_arc_shop_target(self._game_rect(), log=lambda m: print(m, flush=True))

    def _do_nh_role(self, step):
        """《异环》打开**集市**（角色抽卡）：先把手机菜单叫出来，再把「集市」坐标交回主线程，
        让她**跑过去点**（老大 2026-11-24：不要直接点）。"""
        import screen_clicker as sc
        rect = self._game_rect()
        return sc.nh_role_target(rect, log=lambda m: print(m, flush=True))

    def _do_nh_open(self, step):
        """《异环》走到抽弧盘界面（商城 → 弧盘商店 → 回音特刊），自己点，不走主线程表演。"""
        import screen_clicker as sc
        rect = self._game_rect()
        return sc.nh_open_gacha(rect, log=lambda m: print(m, flush=True))

    def _do_nh_pull(self, step):
        """《异环》抽弧盘：确认在抽卡界面 → 算「研募」按钮的位置（真正点交回主线程）。"""
        import screen_clicker as sc
        rect = self._game_rect()
        return sc.nh_pull_target(rect, log=lambda m: print(m, flush=True))

    def _do_warp_guard(self, step):
        """抽卡前先确认真的在抽卡页：底下那排「跃迁1次/10次、祈愿、调频」在不在。

        不在（登录/加载/菜单/剧情）就别去点——通用卡的 `click_text` 会白等 25 秒，
        还可能点到长得像的按钮。直接说一句，让老大先打开抽卡界面。
        """
        import screen_clicker as sc
        rect = self._game_rect()
        if not rect:
            return False, "没找到游戏窗口"
        try:
            if sc.warp_page_visible(rect):
                return True, "在抽卡页"
        except Exception as exc:  # noqa: BLE001
            print("[warp] 判断卡页出错（照常抽）：%s" % exc, flush=True)
            return True, "判断卡页出错，照常抽"
        return False, "现在不在抽卡页（先打开抽卡界面）"

    def _do_skip_scene(self, step):
        """算出「跳过」该点哪儿（真正点由主线程让她跑过去点，见 `_on_async`）。

        老大 2026-11-24：**只点一次**，不连点、不兜底点屏幕。
        """
        import screen_clicker as sc
        rect = self._game_rect()
        return sc.skip_target(rect, log=lambda m: print(m, flush=True))

    def _do_skip_verify(self, step):
        """点完再确认一下：抽卡动画还在就补点一次。

        2026-11-24 老大说「跳过点偏了」：她的第一下经常只是把游戏窗口**切到前台**
        （点没传进去），动画照样在放。这里等 0.9 秒再看一眼，还认得到「跳过」就补一下
        （直接点，不再走一整趟过去；仍然**最多两下**）。
        """
        import screen_clicker as sc
        import time as _t

        _t.sleep(0.9)
        rect = self._game_rect()
        if not rect:
            return True, "没游戏窗口了"
        ok, info = sc.skip_target(rect, log=lambda m: print(m, flush=True))
        if not ok or not isinstance(info, dict) or "x" not in info:
            return True, "已经跳过去了"
        try:
            sc.focus_hwnd(sc.find_game_window())
            _t.sleep(0.2)
        except Exception:  # noqa: BLE001
            pass
        print("[skip] 动画还在，补点一次 (%d,%d)" % (info["x"], info["y"]), flush=True)
        sc.click_at(int(info["x"]), int(info["y"]))
        return True, "补点了一次"

    def _do_close_or_esc(self, step):
        """关闭/退出：有那个白圆底 ✕ 就点它；**没有就按 ESC 兜底**（老大 2026-11-24 23:2x）。

        ESC 在游戏里几乎永远是「返回/关闭」，比到处找 ✕ 稳。
        2026-12-12：蓝色星原一律走 ESC（观测页没有 ✕），而且要发**扫描码**这游戏才收。
        """
        import screen_clicker as sc
        rect = self._game_rect()
        ok, info = sc.close_target(rect, log=lambda m: print(m, flush=True))
        if ok and isinstance(info, dict) and info.get("x") is not None:
            return True, info
        print("[close] 没找到 叉，改用 ESC 兜底", flush=True)
        try:
            hwnd = sc.find_game_window()
            title = sc.window_title(hwnd) if hwnd else ""
        except Exception:  # noqa: BLE001
            title = ""
        if any(w in title for w in ("AzurPromilia", "蓝色星原")):
            # 2026-12-13：抽完在「观测结果」那页时，右上角没有 ✕，底部中间是「确认」——
            # 先认字点「确认」（关掉结果页回到卡池），不在结果页才按 ESC。
            try:
                ok2, info2 = sc.lp_result_close(rect, log=lambda m: print(m, flush=True))
            except Exception:  # noqa: BLE001
                ok2, info2 = False, ""
            if ok2 and isinstance(info2, dict) and info2.get("x") is not None:
                return True, info2
            sc.hotkey(["esc"], scan=True)
        else:
            sc.press_key("esc")
        return True, {"done": True, "msg": "按 ESC 关了"}

    def _do_close_results(self, step):
        """「关闭/点关闭」：**找右上角那个 ✕** 再点（老大 2026-11-24 要的）。

        这里自己算，不绕 `close_target()`——那个函数在真机上查了半天没查出为什么
        打印不出来，索性把「找按钮」直接用起来（`find_close_button` 实测在桌宠进程里
        是好的：返回 (1941,276)）。
        """
        import screen_clicker as sc
        import time as _t
        rect = self._game_rect()
        print("[close] 游戏客户区=%r" % (rect,), flush=True)
        if not rect:
            return False, "没找到游戏窗口"
        btn = None
        for i in range(3):
            btn = sc.find_close_button(rect)
            print("[close] 第 %d 次找 叉 -> %r" % (i + 1, btn), flush=True)
            if btn:
                break
            _t.sleep(0.25)
        if btn:
            return True, {"x": btn[0], "y": btn[1], "label": "关闭"}
        return False, "没找到右上角那个 ✕"

    def _do_random_click(self, step):
        """「随便点一下」：点在最前面那个窗口里（不是她自己的窗、也不是固定哪款游戏）。"""
        import screen_clicker as sc
        spec = step.get("random_click")
        times = int(spec) if isinstance(spec, (int, float, str)) and str(spec).isdigit() else 1
        return sc.random_click_front(times=times, log=lambda m: print(m, flush=True))

    def _do_start_game(self, step):
        """「开始游戏」：先找「开始游戏/进入游戏」这类按钮，没有就在最前面窗口里随便点一下。

        返回坐标就交给主线程让她跑过去点；返回 `{"random": True}` 说明已经随便点过了。
        """
        import screen_clicker as sc
        return sc.start_game_target(log=lambda m: print(m, flush=True))

    def _do_key(self, step):
        import screen_clicker as sc
        keys = step.get("key") or []
        if isinstance(keys, str):
            keys = [keys]
        fg = sc.foreground_info() or {}
        print("[key] 发 %s%s 给前台 %r(%s)" % (
            keys, "（扫描码）" if step.get("scan") else "",
            (fg.get("title") or "")[:30], fg.get("class")), flush=True)
        # 游戏窗口：PostMessage 对绝区零实测无效（2026-11-24 验过），还是走扫描码
        ok = sc.hotkey(list(keys), scan=bool(step.get("scan")))
        # 按完截一张图：游戏到底有没有反应（菜单开没开）一眼就能看出来
        if step.get("shot"):
            try:
                import time as _t

                from PIL import ImageGrab

                _t.sleep(1.0)
                p = BASE_DIR / "_diag" / "after_key.png"
                ImageGrab.grab().save(str(p))
                print("[key] 截图 → %s" % p, flush=True)
            except Exception as exc:  # noqa: BLE001
                print("[key] 截图没成：%s" % exc, flush=True)
        fg2 = sc.foreground_info() or {}
        if (fg2.get("hwnd") != fg.get("hwnd")):
            print("[key] 前台变成 %r" % ((fg2.get("title") or "")[:30],), flush=True)
        return ok, "按键 %s%s" % (keys, "（扫描码）" if step.get("scan") else "")

    def _game_region(self):
        """任务卡识别只看游戏窗口那块（有游戏窗口时）。

        2026-11-24 老大报的「我说确定，她就去点我发的确定」：OCR 认的是整屏，
        把**她聊天窗里老大打的那句「确定」**认成了按钮。这里改成只认游戏窗口区域，
        再补一条「认到的字是她自己的窗口就不要」。
        """
        import screen_clicker as sc
        try:
            game = sc.find_game_window()
            if not game:
                return None
            for hwnd, title, rect, mini in sc.list_windows():
                if hwnd == game:
                    l, t, r, b = rect
                    if r - l > 100 and b - t > 100:
                        return (l, t, r, b)
        except Exception:  # noqa: BLE001
            pass
        return None

    def _do_wait_text(self, step):
        """轮询等某个词出现在屏幕上（可以给一串候选词）。

        2026-11-24 老大定的：
        - **默认 25 秒看一次**（以前 1.2 秒一次，纯浪费；匹配/准备本来就是几十秒级的事）；
        - 超时不等于失败：卡里可以写 `on_timeout`（一串步骤），到点先干那串（比如点「取消」），
          那串里再用 `{"stop": true}` 收工。

        同一天第二处修：有游戏窗口时**只认游戏窗口自己的截图**（`ocr_find_in_game`）。
        以前这里截屏幕，老大把聊天窗盖在游戏上就永远等不到「确认」（抽卡卡在等确认框）。
        """
        import screen_clicker as sc
        raw = step["wait_text"]
        labels = [str(v) for v in raw] if isinstance(raw, list) else [str(raw)]
        timeout = float(step.get("timeout") or 60)
        interval = float(step.get("interval") or 25)
        region = self._game_region()
        t0 = time.time()
        while time.time() - t0 < timeout:
            for label in labels:
                hit = (sc.ocr_find_in_game(label, region, scale=2) if region
                       else sc.ocr_find_proc(label, region=region, scale=2))
                if hit:
                    return True, {"text": label, "x": hit[0], "y": hit[1],
                                  "waited": round(time.time() - t0, 1)}
            time.sleep(interval)
        return False, "等了 %.0f 秒也没看到「%s」" % (timeout, "/".join(labels))

    def _do_find_text(self, step):
        """找字，返回坐标 + 那个字所在的窗口（真正点由主线程跑过去做）。候选词按顺序试。

        两轮：先放大 2 倍认一遍，认不出再 3 倍——小按钮（"准备""确定"这种 20px 以内的字）
        不放大经常认不出（老大 2026-11-23 报的；2026-11-24 又发现 2 倍也不够的字体）。
        带上 hwnd：主线程点的时候才知道该拎哪扇窗、被挡着要不要改走 Invoke。
        """
        import screen_clicker as sc
        raw = step["click_text"]
        labels = [str(v) for v in raw] if isinstance(raw, list) else [str(raw)]
        timeout = float(step.get("timeout") or 5)
        region = self._game_region()
        for scale in (2, 3):
            t0 = time.time()
            while time.time() - t0 < timeout / 2.0:
                for label in labels:
                    hit = sc.ocr_find_proc(label, region=region, scale=scale)
                    if hit:
                        owner = sc.point_owner(int(hit[0]), int(hit[1]))[0]
                        if sc.window_pid(owner) == os.getpid():
                            continue        # 她自己的聊天窗/气泡，不是按钮
                        return True, {"text": label, "x": hit[0], "y": hit[1],
                                      "scale": scale, "hwnd": owner}
                time.sleep(0.4)
        return False, "没找到「%s」（放大 2/3 倍两轮都试了）" % "/".join(labels)

    # ---------------- 回主线程 ----------------
    def _on_async(self, payload: dict) -> None:
        if not self.busy:
            return
        step = payload.get("step") or {}
        ok = bool(payload.get("ok"))
        data = payload.get("data")
        if not ok:
            # 可选步骤（卡里写 "optional": true）：没找到就跳过，别把整张卡停在这儿。
            # 典型是抽卡的「原石不足 → 确认」——钱够的时候根本不会弹这个框。
            if step.get("optional"):
                print("[task] 可选步骤没成，跳过：%s"
                      % json.dumps(step, ensure_ascii=False)[:70], flush=True)
                QTimer.singleShot(100, self._next)
                return
            # 等匹配超时不是「失败」：卡里要是给了 on_timeout（一串步骤），
            # 把它插到当前位置接着跑（比如点「取消」再收工），别直接停在这儿
            if "wait_text" in step and step.get("on_timeout"):
                extra = step["on_timeout"]
                extra = [extra] if isinstance(extra, dict) else list(extra)
                self.steps[self.idx:self.idx] = extra
                print("[task] 等待超时，转去处理：%s" % json.dumps(extra, ensure_ascii=False)[:100],
                      flush=True)
                QTimer.singleShot(200, self._next)
                return
            # 卡里可以写 "say_fail"：这一步注定可能「没东西可做」（比如老大说「跳过」但屏幕上
            # 没有跳过按钮），这时别念成「没办成：…」，直接说他给的那句话
            fail_line = step.get("say_fail")
            if fail_line:
                self.stop(str(fail_line))
            else:
                self.stop("没办成：%s" % (data if isinstance(data, str) else "这一步失败了"))
            return
        if "wait_text" in step and step.get("say") and not step.get("optional"):
            self.pet.say(str(step["say"]), priority=1)
        info0 = data if isinstance(data, dict) else {}
        # 2026-12-12：两张「条件卡」用的通用口子
        #   {"skip": N}  → 跳过后面 N 步（比如「已经在观测页」就不用再按 F3）
        #   {"more": [..]} → 把这几步插到当前位置接着跑（切卡池一格一格翻、F3 失败改走菜单）
        if info0.get("skip"):
            try:
                n = int(info0.get("skip") or 0)
            except Exception:  # noqa: BLE001
                n = 0
            if n > 0:
                self.idx = min(len(self.steps), self.idx + n)
                print("[task] 跳过 %d 步（%s）" % (n, info0.get("msg") or ""), flush=True)
            QTimer.singleShot(80, self._next)
            return
        if info0.get("more"):
            more = info0["more"]
            more = [more] if isinstance(more, dict) else list(more)
            self.steps[self.idx:self.idx] = more
            print("[task] 插进来 %d 步接着跑：%s"
                  % (len(more), json.dumps(more, ensure_ascii=False)[:100]), flush=True)
            QTimer.singleShot(120, self._next)
            return
        if "click_text" in step:
            # 认到字了：让她跑过去点，点完（_send_click 收尾）再走下一步
            info = data if isinstance(data, dict) else {}
            x, y = int(info.get("x", 0)), int(info.get("y", 0))
            # 可选步骤不冒泡：钱够的时候「原石不够，把确认点掉」这句话根本不该出现
            if step.get("say") and not step.get("optional"):
                self.pet.say(str(step["say"]), priority=1)
            self.pet._click_cb = self._next
            # announce=False：卡片自己会说「来了/抽十连了」，别再每步都「这就去点X」
            # report=False：点完也别再报「点到了X」——一张卡点好几下，每下都报就是一串气泡
            self.pet._click_screen(x, y, str(info.get("text") or step["click_text"]),
                                   announce=False, hwnd=int(info.get("hwnd") or 0),
                                   found_by="task-ocr", report=False)
            return
        if "skip_scene" in step or "close_results" in step or "start_game" in step \
                or "nh_pull" in step or "nh_banner" in step or "nh_switch" in step \
                or "nh_role" in step or "nh_arc" in step or "nh_arc_shop" in step \
                or "nh_roll" in step or "nh_roll_pull" in step or "close_or_esc" in step \
                or "nh_pull_route" in step or "nh_pull_finish" in step \
                or "gi_banner" in step or "gi_cut" in step \
                or "gi_epi" in step or "gi_epi_ok" in step or "gi_epi_cancel" in step \
                or "gi_epi_cancel_ok" in step or "gi_epi_open" in step \
                or "hsr_cut" in step or "hsr_check" in step or "hsr_period" in step \
                or "sv_start" in step or "sv_pick" in step or "sv_after" in step \
                or "sv_close" in step or "sv_confirm" in step or "sv_result_ok" in step \
                or "sv_say" in step or "sv_escape_order" in step \
                or "lp_start" in step or "lp_pick" in step or "lp_after" in step \
                or "lp_pull" in step or "lp_menu" in step or "lp_skip" in step \
                or "lp_close" in step:
            # 「跳过 / 关闭 / 开始游戏」：算好坐标就**让她真的跑过去点**（老大 2026-11-24 说
            # 「跳过啥的没跑过去点」）——不直接 click_at，交给她那套走过去点的流程
            info = data if isinstance(data, dict) else {}
            if info.get("done"):
                self._next()      # 已经在目标页面了，不用点
                return
            if info.get("random"):
                self._next()      # 已经随便点过了（窗口里没有「开始游戏」按钮）
                return
            if info.get("x") is None:
                self._next()
                return
            self.pet._click_cb = self._next
            # hwnd 给上：点之前会先把游戏窗口**激活**再按下去——
            # 不然那一下只是把游戏切到前台，按钮根本没吃到（2026-11-24「跳过点偏了」的另一种表现）
            hwnd = int(info.get("hwnd") or 0)
            if not hwnd:
                try:
                    import screen_clicker as _sc
                    hwnd = int(_sc.find_game_window() or 0)
                except Exception:  # noqa: BLE001
                    hwnd = 0
            self.pet._click_screen(int(info["x"]), int(info["y"]),
                                   str(info.get("label") or info.get("text") or "跳过"),
                                   announce=False, hwnd=hwnd, found_by="task-skip",
                                   report=False)
            return
        self._next()
