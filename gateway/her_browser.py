# -*- coding: utf-8 -*-
"""她自己的浏览器（抄 evolution-computer-use 的思路，用 Python 重写 CDP）。

- 用系统 Edge 的**独立 profile**，不碰日常那个浏览器；
- 只走 DevTools 协议，不模拟鼠标键盘；
- 提供 open / read / click / type / press / eval 这几个动作。

不依赖第三方库：WebSocket 自己实现（RFC6455 的最小实现，够 CDP 用）。
"""
from __future__ import annotations

from roomfs import STATE_DIR

import base64
import json
import os
import random
import socket
import ssl
import struct
import subprocess
import tempfile
import time
import urllib.request

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Edge/120"

EDGE_CANDIDATES = (
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
)


def _edge_exe() -> str:
    for p in EDGE_CANDIDATES:
        if os.path.isfile(p):
            return p
    return ""


class _WS:
    """极简 WebSocket 客户端：只管发文本/读文本，够 CDP 用。"""

    def __init__(self, url: str, timeout: float = 20.0):
        assert url.startswith("ws://")
        rest = url[5:]
        hostport, path = rest.split("/", 1)
        path = "/" + path
        host, port = hostport.split(":")
        self.sock = socket.create_connection((host, int(port)), timeout=timeout)
        self.sock.settimeout(timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        req = ("GET %s HTTP/1.1\r\nHost: %s\r\nUpgrade: websocket\r\n"
               "Connection: Upgrade\r\nSec-WebSocket-Key: %s\r\n"
               "Sec-WebSocket-Version: 13\r\n\r\n" % (path, hostport, key))
        self.sock.sendall(req.encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise RuntimeError("握手失败")
            buf += chunk
        head, _, self._rest = buf.partition(b"\r\n\r\n")
        if b"101" not in head.split(b"\r\n")[0]:
            raise RuntimeError("WebSocket 握手没通过：%r" % head[:120])
        self._buf = self._rest

    # --- 底层 ---
    def _read(self, n: int) -> bytes:
        while len(self._buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise RuntimeError("连接断了")
            self._buf += chunk
        out, self._buf = self._buf[:n], self._buf[n:]
        return out

    def send(self, text: str) -> None:
        data = text.encode()
        header = bytearray([0x81])
        ln = len(data)
        if ln < 126:
            header.append(0x80 | ln)
        elif ln < 65536:
            header.append(0x80 | 126)
            header += struct.pack(">H", ln)
        else:
            header.append(0x80 | 127)
            header += struct.pack(">Q", ln)
        mask = os.urandom(4)
        header += mask
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
        self.sock.sendall(bytes(header) + masked)

    def recv(self) -> str:
        while True:
            b1, b2 = self._read(2)
            op = b1 & 0x0F
            ln = b2 & 0x7F
            if ln == 126:
                ln = struct.unpack(">H", self._read(2))[0]
            elif ln == 127:
                ln = struct.unpack(">Q", self._read(8))[0]
            payload = self._read(ln)
            if op == 0x8:
                raise RuntimeError("对端关了连接")
            if op == 0x9:          # ping -> pong
                continue
            if op in (0x1, 0x2):
                return payload.decode("utf-8", "replace")

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass


class HerBrowser:
    """她的浏览器：独立 profile + CDP。"""

    def __init__(self, data_dir: str = "", port: int = 0):
        base = data_dir or os.path.join(STATE_DIR, "浏览器")
        self.data_dir = base
        self.profile = os.path.join(base, "profile")
        os.makedirs(self.profile, exist_ok=True)
        self.port = port or random.randint(9300, 9890)
        self.proc: subprocess.Popen | None = None
        self.ws: _WS | None = None
        self._id = 0

    # ---------- 生命周期 ----------
    def start(self) -> bool:
        exe = _edge_exe()
        if not exe:
            return False
        if self.proc is not None and self.proc.poll() is None:
            return True
        args = [exe,
                "--remote-debugging-port=%d" % self.port,
                "--user-data-dir=" + self.profile,
                "--no-first-run", "--no-default-browser-check",
                "--disable-features=Translate",
                "--autoplay-policy=no-user-gesture-required",  # 让她点进 B 站后视频真的能播，而不是停在那里摆着
                "about:blank"]
        try:
            self.proc = subprocess.Popen(args, close_fds=True)
        except OSError:
            return False
        for _ in range(60):
            if self._targets():
                return True
            time.sleep(0.25)
        return False

    def stop(self) -> None:
        try:
            if self.ws:
                self.ws.close()
        except Exception:  # noqa: BLE001
            pass
        self.ws = None
        try:
            if self.proc and self.proc.poll() is None:
                self.proc.terminate()
                try:
                    self.proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    self.proc.kill()
        except Exception:  # noqa: BLE001
            pass
        self.proc = None

    def running(self) -> bool:
        return bool(self.proc and self.proc.poll() is None)

    # ---------- CDP ----------
    def _targets(self) -> list:
        try:
            with urllib.request.urlopen(
                    "http://127.0.0.1:%d/json/list" % self.port, timeout=2) as r:
                return json.loads(r.read().decode("utf-8", "replace"))
        except Exception:  # noqa: BLE001
            return []

    def _connect(self, want_page: bool = True) -> bool:
        if self.ws is not None:
            return True
        for t in self._targets():
            if want_page and t.get("type") not in ("page", "tab"):
                continue
            url = t.get("webSocketDebuggerUrl")
            if not url:
                continue
            try:
                self.ws = _WS(url)
                self.call("Page.enable")
                self.call("Runtime.enable")
                return True
            except Exception:  # noqa: BLE001
                self.ws = None
        return False

    def call(self, method: str, params: dict | None = None, timeout: float = 25.0) -> dict:
        if self.ws is None:
            raise RuntimeError("还没连上浏览器")
        self._id += 1
        mid = self._id
        self.ws.send(json.dumps({"id": mid, "method": method, "params": params or {}}))
        deadline = time.time() + timeout
        while time.time() < deadline:
            msg = self.ws.recv()
            try:
                obj = json.loads(msg)
            except ValueError:
                continue
            if obj.get("id") == mid:
                if "error" in obj:
                    raise RuntimeError(str(obj["error"])[:200])
                return obj.get("result") or {}
        raise TimeoutError(method)

    def eval(self, expr: str, timeout: float = 25.0):
        r = self.call("Runtime.evaluate",
                      {"expression": expr, "returnByValue": True, "awaitPromise": True},
                      timeout=timeout)
        res = r.get("result") or {}
        if r.get("exceptionDetails"):
            raise RuntimeError(str(r["exceptionDetails"])[:200])
        return res.get("value")

    # ---------- 动作 ----------
    def open(self, url: str) -> str:
        if not url.startswith(("http://", "https://")):
            return "只能开 http/https 的地址"
        if not self.running() and not self.start():
            return "浏览器没起来"
        if not self._connect():
            return "连不上浏览器的调试口"
        self.call("Page.navigate", {"url": url})
        # 等页面真的加载完，别急着读（不然只读到导航条）
        for _ in range(30):
            time.sleep(0.3)
            try:
                if self.eval("document.readyState") == "complete":
                    break
            except Exception:  # noqa: BLE001
                pass
        time.sleep(1.2)
        return self.title()

    def login_bili_from_cli(self) -> bool:
        """把她 B 站账号（bili CLI 同一个，泡泡在加载）的登录 cookie 同步进她的专用 Edge profile。
        只写到 .bilibili.com，不打印/返回凭证内容；只为浏览器播放和页面状态，点赞/评论仍走 CLI 的闸门。"""
        try:
            import os as _os
            p = _os.path.join(_os.environ.get("APPDATA", ""), "bili-cli", "credential.json")
            with open(p, "r", encoding="utf-8-sig") as f:
                cred = json.load(f) or {}
            if not self._connect():
                return False
            pairs = {"sessdata": "SESSDATA", "bili_jct": "bili_jct", "dedeuserid": "DedeUserID", "buvid3": "buvid3", "buvid4": "buvid4"}
            self.call("Network.enable")
            ok = False
            for k, name in pairs.items():
                val = cred.get(k)
                if not val:
                    continue
                try:
                    self.call("Network.setCookie", {"name": name, "value": str(val), "domain": ".bilibili.com", "path": "/", "secure": True, "httpOnly": False, "sameSite": "Lax"})
                    ok = True
                except Exception:  # noqa: BLE001
                    pass
            return ok
        except Exception:  # noqa: BLE001
            return False

    def title(self) -> str:
        try:
            return str(self.eval("document.title") or "")
        except Exception:  # noqa: BLE001
            return ""

    READ_JS = r"""
(() => {
  const out = [];
  const seen = new Set();
  const name = (el) => {
    let s = (el.innerText || el.value || el.getAttribute('aria-label')
             || el.getAttribute('placeholder') || el.getAttribute('title') || '').trim();
    return s.replace(/\s+/g, ' ').slice(0, 60);
  };
  const role = (el) => {
    const t = (el.getAttribute('role') || '').toLowerCase();
    if (t) return t;
    const tag = el.tagName.toLowerCase();
    if (tag === 'a') return 'link';
    if (tag === 'button') return 'button';
    if (tag === 'input') return (el.type === 'submit' || el.type === 'button') ? 'button' : 'textbox';
    if (tag === 'textarea') return 'textbox';
    if (tag === 'select') return 'combobox';
    if (tag === 'img') return 'img';
    return '';
  };
  let idx = 0;
  document.querySelectorAll('a,button,input,textarea,select,[role],[onclick]').forEach((el) => {
    const r = role(el);
    if (!r) return;
    const n = name(el);
    if (!n) return;
    const box = el.getBoundingClientRect();
    if (box.width < 4 || box.height < 4) return;
    const key = r + '|' + n;
    if (seen.has(key)) return;
    seen.add(key);
    out.push(`[${idx}] ${r} ${n}`);
    el.setAttribute('data-her-ref', String(idx));
    idx++;
    if (idx >= 200) return;
  });
  const text = (document.body ? document.body.innerText : '').replace(/\n{3,}/g, '\n\n').trim();
  return {items: out, text: text.slice(0, 4000), title: document.title, url: location.href};
})()
"""

    def read(self) -> dict:
        if not self._connect():
            return {"ok": False, "error": "连不上浏览器"}
        try:
            data = self.eval(self.READ_JS) or {}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)[:200]}
        return {"ok": True, **(data or {})}

    def _ref_js(self, ref: int) -> str:
        return "document.querySelector('[data-her-ref=\"%d\"]')" % int(ref)

    def click(self, ref: int) -> str:
        if not self._connect():
            return "连不上浏览器"
        el = self._ref_js(ref)
        try:
            self.eval("(() => { const el = %s; if(!el) return 'no';"
                      " el.scrollIntoView({block:'center'}); el.click(); return 'ok'; })()" % el)
            time.sleep(0.6)
            return "点了"
        except Exception as exc:  # noqa: BLE001
            return "点不动：%s" % str(exc)[:120]

    def type(self, ref: int, text: str, submit: bool = False) -> str:
        if not self._connect():
            return "连不上浏览器"
        el = self._ref_js(ref)
        js = ("(() => { const el = %s; if(!el) return 'no'; el.focus();"
              " el.value = %s; el.dispatchEvent(new Event('input', {bubbles:true}));"
              " el.dispatchEvent(new Event('change', {bubbles:true})); return 'ok'; })()"
              % (el, json.dumps(text)))
        try:
            self.eval(js)
            if submit:
                self.eval("(() => { const el = %s; if(!el) return 'no'; "
                          "el.dispatchEvent(new KeyboardEvent('keydown',"
                          "{key:'Enter',keyCode:13,bubbles:true})); return 'ok'; })()" % el)
            time.sleep(0.4)
            return "输入了"
        except Exception as exc:  # noqa: BLE001
            return "打不进去：%s" % str(exc)[:120]


if __name__ == "__main__":
    b = HerBrowser()
    print("启动:", b.start())
    print("打开:", b.open("https://www.bilibili.com"))
    r = b.read()
    print("标题:", r.get("title"), "元素:", len(r.get("items") or []))
    print("\n".join((r.get("items") or [])[:8]))
    b.stop()
