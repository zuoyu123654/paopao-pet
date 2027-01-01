# -*- coding: utf-8 -*-
"""气泡桥：网关 → 气泡小工（bubble_host.py）。

为什么单独一个进程：气泡要 Qt 事件循环，网关是纯 http 线程池；Qt 崩了不能
把语音一起带走。小工按需拉起，网关退出时它读到 stdin EOF 自己退。

协议：stdin 一行一个 JSON 命令（带自增 id），stdout 一行一个 ack（带回同一个
id）。日志走小工的 stderr，落到 logs\\bubble.log，不会和 ack 混。
"""
from __future__ import annotations

import json

_CNW = 0x08000000   # CREATE_NO_WINDOW：子进程别弹黑窗（2026-11-25）
import logging
import os
import queue
import socket
import subprocess
import sys
import threading
import time
import urllib.request

log = logging.getLogger("petgw")

APP_DIR = os.path.dirname(os.path.abspath(__file__))
IPC_PORT = 9894


def _port_listening(port: int = IPC_PORT) -> bool:
    """端口上有没有人在听（= 小工那个 IPC 服务还活着）。"""
    try:
        with socket.create_connection(("127.0.0.1", int(port)), timeout=0.3):
            return True
    except OSError:
        return False


class BubbleBridge:
    def __init__(self, cfg: dict):
        conf = cfg.get("bubble") or {}
        self.cfg_tts = cfg.get("tts") or {}
        self.enabled = bool(conf.get("enabled", True))
        # 2026-11-22：气泡现在由新桌宠自己画，这里只需要它那块托盘图标。
        # tray_only = 小工照起（托盘在它里面），但不再弹浮层气泡。
        self.tray_only = bool(conf.get("tray_only", False))
        self.script = os.path.join(APP_DIR, "bubble_host.py")
        self.duration_ms = int(conf.get("duration_ms", 3200) or 3200)
        self.max_chars = int(conf.get("max_chars", 60) or 60)
        self.capture_window = bool(conf.get("capture_window", False))
        # 气泡跟着桌宠往下挪多少（直播捕获给气泡留的空间，跟分辨率/缩放有关）
        self.capture_offset = int(conf.get("capture_offset_px", 70) or 70)
        self.ack_timeout = float(conf.get("ack_timeout", 3.0) or 3.0)
        self.lock = threading.Lock()
        self.proc: subprocess.Popen | None = None
        self.ipc: socket.socket | None = None
        self.ipc_file = None
        self.acks: "queue.Queue[dict]" = queue.Queue()
        self._seq = 0
        self.last_error = ""
        self.shown = 0
        self.last_reason = ""
        # 气泡桥拿不到语音流水线（构造时还没有），由 gateway 注入两个 getter：
        # 直播大气泡靠它们判断「这段话念完了没」，念完就收（2026-11-23）。
        self.speech_provider = None
        self.speak_provider = None

    # ------------------------------------------------------------ 进程
    def _stale_pid(self) -> tuple[int, int]:
        """pid 文件里记的是「pid 和当时 bubble_host.py 的修改时间」。"""
        path = os.path.join(APP_DIR, "logs", "bubble_host.pid")
        try:
            with open(path, "r", encoding="utf-8") as f:
                parts = (f.read() or "").split()
        except OSError:
            return 0, 0
        try:
            pid = int(parts[0]) if parts else 0
        except ValueError:
            pid = 0
        try:
            ver = int(parts[1]) if len(parts) > 1 else 0
        except ValueError:
            ver = 0
        return pid, ver

    def _kill_stale(self, drop_outdated: bool = False) -> None:
        """网关重启后，上一任气泡小工可能还活着（stdin 没断干净），先收掉。

        2026-11-26：**9894 还在听就别杀**。以前只看 pid 文件就 taskkill，
        文件里那只可能正是此刻好好干活的小工——杀了它等于把小游戏窗口和托盘
        一起干掉（老大报的「转完就崩」就是这个观感）。

        2026-12-05：但**改动过 bubble_host.py 之后**，旧托盘跑的还是老代码
        （菜单里连退出都没有）。pid 文件里记了启动时的脚本修改时间，启动时
        对不上就把旧的收掉、换新的；同一份代码就不动，OBS 的窗口句柄还在。
        """
        path = os.path.join(APP_DIR, "logs", "bubble_host.pid")
        pid, ver = self._stale_pid()
        if pid <= 0 or pid == os.getpid():
            return
        try:
            now_ver = int(os.path.getmtime(self.script))
        except OSError:
            now_ver = 0
        outdated = bool(drop_outdated and now_ver and (ver == 0 or ver < now_ver))
        if not outdated and _port_listening(9894):
            log.info("旧气泡小工（pid %s）还活着而且在听 9894，不动它", pid)
            return
        try:
            subprocess.run(["taskkill", "/PID", str(pid), "/F"],
                           capture_output=True, timeout=5, creationflags=_CNW)
            log.info("收掉旧气泡小工（pid %s）", pid)
        except Exception:  # noqa: BLE001
            pass
        try:
            os.remove(path)
        except OSError:
            pass

    def _spawn(self) -> None:
        self._kill_stale()
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        env = dict(os.environ)
        env["PYTHONIOENCODING"] = "utf-8"
        if self.capture_window:
            env["PAOPAO_BUBBLE_CAPTURE"] = "1"
            env["PAOPAO_CAPTURE_OFFSET"] = str(self.capture_offset)
        log_path = os.path.join(APP_DIR, "logs", "bubble.log")
        try:
            stderr = open(log_path, "a", encoding="utf-8", buffering=1)
        except OSError:
            stderr = subprocess.DEVNULL
        self.proc = subprocess.Popen(
            [sys.executable, self.script],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=stderr,
            text=True, encoding="utf-8", errors="replace", env=env,
            cwd=APP_DIR, creationflags=flags,
        )
        threading.Thread(target=self._read_acks, args=(self.proc,), daemon=True).start()
        log.info("气泡小工已拉起（pid %s）", self.proc.pid)

    def _read_acks(self, proc: subprocess.Popen) -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            line = line.strip()
            if not line:
                continue
            try:
                self.acks.put(json.loads(line))
            except ValueError:
                continue

    def _connect_ipc(self) -> bool:
        """先连已经活着的气泡小工；这样网关重启不会换窗口句柄。"""
        if self.ipc is not None:
            return True
        try:
            s = socket.create_connection(("127.0.0.1", 9894), timeout=0.4)
            s.settimeout(max(1.0, self.ack_timeout))
            self.ipc = s
            self.ipc_file = s.makefile("rwb")
            return True
        except OSError:
            self.ipc = None
            self.ipc_file = None
            return False

    def _ensure(self) -> bool:
        if self._connect_ipc():
            return True
        if self.proc is not None and self.proc.poll() is None:
            # 进程还活着：多试几次重连就完了，**别杀它也不再拉第二只**
            # （2026-11-26：小游戏窗口和托盘都住在它里面，杀一下等于让窗口消失）
            for _ in range(20):
                if self._connect_ipc():
                    return True
                time.sleep(0.05)
            return False
        try:
            self._spawn()
            for _ in range(20):
                if self._connect_ipc():
                    return True
                time.sleep(0.1)
            return False
        except Exception as exc:  # noqa: BLE001
            self.last_error = str(exc)
            log.warning("气泡小工拉不起来：%s", exc)
            return False

    def warm(self) -> None:
        """启动时就把气泡窗口拉起来，OBS 一开始就能选到“泡泡气泡”。"""
        if self.enabled:
            self._ensure()

    def _request(self, payload: dict) -> dict | None:
        """发一条命令，等它自己那个 id 的 ack（超时返回 None）。"""
        if not self.enabled:
            return None
        with self.lock:
            if not self._ensure():
                return None
            self._seq += 1
            payload = {**payload, "id": self._seq}
            if self.ipc_file is not None:
                try:
                    self.ipc_file.write(
                        (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8"))
                    self.ipc_file.flush()
                    line = self.ipc_file.readline()
                    if line:
                        return json.loads(line.decode("utf-8", "replace"))
                except Exception as exc:  # noqa: BLE001
                    self.last_error = str(exc)
                    log.warning("气泡 IPC 断了（%s），下一句重连", exc)
                    try:
                        self.ipc_file.close()
                    except Exception:  # noqa: BLE001
                        pass
                    self.ipc_file = None
                    self.ipc = None
                return None
            try:
                assert self.proc is not None and self.proc.stdin is not None
                self.proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
                self.proc.stdin.flush()
            except Exception as exc:  # noqa: BLE001
                self.last_error = str(exc)
                log.warning("气泡指令发不出去（%s），下一句重拉", exc)
                self.proc = None
                return None
            want = self._seq
        deadline = self.ack_timeout
        while deadline > 0:
            try:
                ack = self.acks.get(timeout=min(0.5, deadline))
            except queue.Empty:
                deadline -= 0.5
                continue
            if ack.get("id") == want:
                return ack
            deadline -= 0.1
        return None

    # ------------------------------------------------------------ 对外
    def start(self) -> None:
        """开机就把小工拉起来：托盘菜单住在它里面，不能等到第一次弹气泡。"""
        if not self.enabled:
            return
        # 脚本改过就把旧托盘换掉（旧代码可能连退出菜单都没有）
        try:
            self._kill_stale(drop_outdated=True)
        except Exception as exc:  # noqa: BLE001
            log.info("清理旧托盘失败（不影响别的）：%s", exc)
        threading.Thread(target=self._ensure, name="bubble-spawn", daemon=True).start()
        threading.Thread(target=self._watch, name="bubble-watch", daemon=True).start()

    def _ping(self) -> bool:
        """给气泡小工发个 ping，确认 IPC 那头真的活着。

        socket 在进程死掉后不一定立刻报错（`self.ipc is not None` 还会骗人），
        所以托盘看护必须真发一条、真等 ack。
        """
        if self.ipc_file is None and not self._connect_ipc():
            return False
        if self.ipc_file is None:
            return False
        try:
            with self.lock:
                self._seq += 1
                # 心跳的等待比普通指令宽一点：小工那会儿可能正忙着弹窗/开麦，
                # 3 秒太紧（一超时就判「死了」，代价是整个窗口消失）。2026-11-26
                sock = self.ipc
                old_timeout = None
                if sock is not None:
                    try:
                        old_timeout = sock.gettimeout()
                        sock.settimeout(6.0)
                    except OSError:
                        old_timeout = None
                try:
                    self.ipc_file.write(
                        (json.dumps({"cmd": "ping", "id": self._seq}) + "\n").encode("utf-8"))
                    self.ipc_file.flush()
                    line = self.ipc_file.readline()
                finally:
                    if sock is not None and old_timeout is not None:
                        try:
                            sock.settimeout(old_timeout)
                        except OSError:
                            pass
            return bool(line)
        except Exception as exc:  # noqa: BLE001
            self.last_error = str(exc)
            return False

    def _watch(self) -> None:
        """托盘和小游戏窗口都住在小工里：死了要重新拉，**但活着绝不能杀**。

        2026-11-26 真机事故（老大报「小游戏按住说话，转完就崩」）：
        以前这里 ping 一次不通就 `proc.kill()`。ping 以前要等小工那边的 Qt 主线程
        从队列里取到才回，而小游戏窗口一按「按住说话」就在主线程里同步 POST
        `/game/voice` + 开麦（最坏 3 秒），正好把心跳顶掉——20 秒一次的心跳一旦
        撞上，整个小工被杀，小游戏窗口连着托盘一起瞬间消失，看着就是「崩溃」。
        现在两道保险：
          ① 小工那边 ping 在 IPC 线程直接回，不再受 UI 阻塞（bubble_host.py）；
          ② 这里分开处理两种情况：
             a. **连不上 9894**（没人监听）= 真的没了 → 拉一只（进程还在就再等一会）；
             b. **连上了但不回话** = 进程活着只是僵住 → 只重置 socket，连续几次
                都不回才动手，绝不在它「忙」的时候杀。
        """
        fails = 0
        while True:
            time.sleep(20.0)
            try:
                proc = self.proc
                alive = proc is not None and proc.poll() is None
                if proc is not None and not alive:
                    log.warning("气泡小工没了（pid %s，退出码 %s），重新拉一只",
                                getattr(proc, "pid", "?"), getattr(proc, "returncode", "?"))
                    self.proc = None
                    self.ipc = None
                    self.ipc_file = None
                    self._ensure()
                    fails = 0
                    continue
                if self._connect_ipc():
                    if self._ping():
                        fails = 0
                        continue
                    fails += 1
                    # 端口通、进程也在，但一直不回话：只是僵住，先只重连
                    self.ipc = None
                    self.ipc_file = None
                    if fails < 5:
                        log.warning("气泡小工这次没应声（连续第 %d 次），它还在跑（pid=%s），"
                                    "只重连不杀", fails, getattr(proc, "pid", "?"))
                        continue
                    log.warning("气泡小工连续 %d 次不应声（pid=%s），判定僵死，重拉",
                                fails, getattr(proc, "pid", "?"))
                    if proc is not None:
                        try:
                            proc.kill()
                        except Exception:  # noqa: BLE001
                            pass
                    self.proc = None
                    self.ipc = None
                    self.ipc_file = None
                    self._ensure()
                    fails = 0
                    continue
                # 连不上 9894：没人监听
                if alive:
                    # 进程还在但没在听（刚开始起/端口被占）：再给它几拍，别杀也别重复拉
                    fails += 1
                    if fails < 3:
                        continue
                self.proc = None
                self.ipc = None
                self.ipc_file = None
                self._ensure()
                fails = 0
            except Exception as exc:  # noqa: BLE001
                self.last_error = str(exc)

    # ------------------------------------------------------------ 新桌宠气泡
    def _write_pet(self, payload: dict) -> None:
        """往新桌宠的 cmd.jsonl 递一条气泡指令。"""
        import json as _json

        path = r"D:\app1\paopao_pet\cmd.jsonl"
        if os.path.exists(path) and os.path.getsize(path) > 65536:
            os.remove(path)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(_json.dumps(payload, ensure_ascii=False) + "\n")

    def _live_ms(self, text: str) -> int:
        """直播大气泡的**上限**时长：按字数 × 语速估，比实际念的略长一点。

        真收气泡靠 `_hide_bubble_when_spoken`（念完就收），这个只是兜底：
        语音没起来 / 看护线程没跑起来时，也不至于像以前那样挂 13 秒。
        """
        n = len("".join(str(text or "").split()))
        try:
            speed = float((self.cfg_tts or {}).get("speed", 1.2) or 1.2)
        except (TypeError, ValueError):
            speed = 1.2
        est = 3200 + n * 270.0 / max(0.6, speed)
        return int(max(4000, min(18000, est)))

    def _hide_bubble_when_spoken(self, cap_ms: int, linger_ms: int = 0) -> None:
        """等这段话念完再让桌宠收气泡（比按字数估准得多）。

        只在**出声模式**才起这个看护：只冒泡（speak=False）时语音队列永远是空的，
        立刻收会把气泡秒掉。语音迟迟没起来（TTS 关/失败）也不干等，交给 `ms` 上限。
        """
        speech = None
        try:
            speech = self.speech_provider() if callable(self.speech_provider) else None
        except Exception:  # noqa: BLE001
            speech = None
        if speech is None:
            return
        try:
            speak_on = bool(self.speak_provider()) if callable(self.speak_provider) else True
        except Exception:  # noqa: BLE001
            speak_on = True
        if not speak_on:
            return

        def _watch() -> None:
            started = False
            start_deadline = time.time() + 4.0     # 4 秒还没开声就不等了
            deadline = time.time() + cap_ms / 1000.0 + 5.0
            idle = 0
            finished_at = None
            while time.time() < deadline:
                time.sleep(0.25)
                try:
                    busy = speech.busy()
                except Exception:  # noqa: BLE001
                    return
                if busy:
                    started = True
                    idle = 0
                    finished_at = None
                    continue
                if not started:
                    if time.time() > start_deadline:
                        return      # 压根没在念，交给 ms 上限
                    continue
                idle += 1
                if idle >= 2:       # 念完之后连续两次空 → 真的收工了
                    if finished_at is None:
                        finished_at = time.time()
                    # 出声结束不等于马上收：再留 linger_ms 给老大/观众看完
                    # （老大反馈直播回弹幕气泡太短；以前念完 0.5 秒就收）。
                    if time.time() - finished_at < max(0, int(linger_ms)) / 1000.0:
                        continue
                    try:
                        self._write_pet({"hide_bubble": True})
                        log.info("直播气泡：念完了，再留 %.1fs 收掉（上限 %.1fs）",
                                 max(0, int(linger_ms)) / 1000.0, cap_ms / 1000.0)
                    except Exception:  # noqa: BLE001
                        pass
                    return

        threading.Thread(target=_watch, name="bubble-hide", daemon=True).start()

    def show(self, text: str, duration_ms: int | None = None,
             scale: float | None = None, offset_y: int = 0) -> dict:
        if self.tray_only:
            # 气泡交给新桌宠（它读 cmd.jsonl），这里只负责托盘图标
            try:
                # scale 大 = 直播回弹幕那种放大气泡
                big = bool(scale and float(scale) >= 1.5)
                payload = {"say": str(text or "")[:200]}
                linger_ms = 0
                if big:
                    payload["live"] = True
                    # duration_ms 现在当“念完后再留多久”；ms 是宠物的兜底上限：
                    # 估的说话时长 + 念完后停留 + 3 秒余量（最长 45 秒）。
                    # 2027-01-01 老大反馈回弹幕气泡太短：以前念完 0.5 秒就收，
                    # 而且 ms 没算这层停留，短句很容易刚看就没了。
                    linger_ms = int(duration_ms or self.duration_ms or 0)
                    payload["ms"] = int(min(45000, max(
                        12000, self._live_ms(text) + max(0, linger_ms) + 3000)))
                self._write_pet(payload)
                if big:
                    self._hide_bubble_when_spoken(payload["ms"], linger_ms=linger_ms)
            except Exception:
                pass
            return {"shown": False, "reason": "tray-only"}
        text = str(text or "").strip()
        if not text:
            return {"shown": False, "reason": "empty"}
        if len(text) > self.max_chars:
            text = text[: self.max_chars]
        req = {"cmd": "show", "text": text,
               "duration_ms": int(duration_ms or self.duration_ms)}
        if scale is not None:
            req["scale"] = max(0.5, min(3.0, float(scale)))
        if offset_y:
            req["offset_y"] = int(offset_y)
        ack = self._request(req)
        if ack is None:
            self.last_reason = "no-ack"
            return {"shown": False, "reason": "no-ack"}
        shown = bool(ack.get("shown"))
        self.last_reason = str(ack.get("reason") or "")
        if shown:
            self.shown += 1
        return ack

    def hide(self) -> bool:
        ack = self._request({"cmd": "hide"})
        return bool(ack)

    def _request_fresh(self, payload: dict, timeout: float = 5.0) -> dict | None:
        """单开一条 TCP：发一条、读一条回执、关掉。

        共用那条 socket 是「一个连接排队处理」的——每个命令要等 Qt 线程处理完
        （最多 8 秒），前面挂一条 show/hide 后面就得等，等超了（3 秒）还会把整条
        IPC 重置。2026-11-26 的 `/game/open` 就是这么超时的（还连累小工被当成
        僵尸重拉，把小游戏窗口杀了）。一次性命令单开一条最省事，实测 10~30ms。
        """
        try:
            s = socket.create_connection(("127.0.0.1", IPC_PORT), timeout=2.0)
        except OSError as exc:
            self.last_error = str(exc)
            return None
        try:
            s.settimeout(float(timeout))
            # id 用时间戳，不跟共用那条抢 self._seq
            payload = {**payload, "id": int(time.time() * 1000) % 1000000}
            s.sendall((json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8"))
            buf = b""
            while b"\n" not in buf:
                chunk = s.recv(4096)
                if not chunk:
                    break
                buf += chunk
            line = buf.split(b"\n", 1)[0].strip()
            if not line:
                return None
            data = json.loads(line.decode("utf-8", "replace"))
            return data if isinstance(data, dict) else None
        except Exception as exc:  # noqa: BLE001
            self.last_error = str(exc)
            return None
        finally:
            try:
                s.close()
            except Exception:  # noqa: BLE001
                pass

    def open_game(self, kind: str = "") -> bool:
        """让小工自己开小游戏窗口（窗口住在它那个进程里，2026-11-26）。

        以前只有托盘自己点得到（`TrayMenu._open_game` 直接 new 窗口）；
        桌宠的右键菜单也要这一项，就多一条 IPC 命令，两边开的是同一个窗口。
        """
        # 2026-12-28：先让旧的网页小游戏宿主全部退出，再让小工开新窗。
        # 旧宿主退出要 0.3 秒；以前只发一次 /api/quit，若端口上叠了多个宿主就关不干净，
        # 新窗口会连到旧宿主（游戏对不上 / 页面像打不开）。这里多轮清，直到端口没人听。
        try:
            for _round in range(5):
                alive = 0
                for port in range(8765, 8771):
                    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                    probe.settimeout(0.06)
                    try:
                        if probe.connect_ex(("127.0.0.1", port)) != 0:
                            continue
                    finally:
                        probe.close()
                    try:
                        req = urllib.request.Request(
                            "http://127.0.0.1:%d/api/quit" % port, data=b"{}",
                            headers={"Content-Type": "application/json"})
                        urllib.request.urlopen(req, timeout=0.35).read()
                        alive += 1
                    except Exception:  # noqa: BLE001
                        pass
                if not alive:
                    break
                time.sleep(0.3)
        except Exception:  # noqa: BLE001
            pass
        payload = {"cmd": "game"}
        if kind:
            payload["kind"] = str(kind)
        # 2026-12-28：网关重启后的头几秒，旧小工可能刚被收掉、新小工还没把 9894 监听起来；
        # 一次发不出去就清掉断开的连接、等它重连/重拉再试，不要直接回“没打开”。
        for _attempt in range(4):
            try:
                if self._ensure():
                    ack = self._request_fresh(payload)
                    if ack is None:
                        ack = self._request(payload)
                    if ack:
                        return bool(ack)
                with self.lock:
                    for obj in (self.ipc_file, self.ipc):
                        try:
                            if obj is not None:
                                obj.close()
                        except Exception:  # noqa: BLE001
                            pass
                    self.ipc_file = None
                    self.ipc = None
                    if self.proc is not None and self.proc.poll() is not None:
                        self.proc = None
            except Exception as exc:  # noqa: BLE001
                self.last_error = str(exc)
            time.sleep(0.7)
        return False

    def status(self) -> dict:
        alive = bool(self.ipc is not None
                     or (self.proc is not None and self.proc.poll() is None))
        return {"enabled": self.enabled, "alive": alive, "shown": self.shown,
                "error": self.last_error, "last_reason": self.last_reason}
