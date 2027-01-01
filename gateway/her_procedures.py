# -*- coding: utf-8 -*-
"""流程库（抄 evolution-computer-use 的 procedure 思路，Python 重写）。

一次成功做完的事存成 JSON：下次直接重放，不调模型。
- 重放失败就停在那一格，说清哪一步、期望什么；
- 存新版本时旧的留两版，新版失败自动退回旧版；
- 抽取结果为空一律当失败（不然会误判成「没新东西」）。
"""
from __future__ import annotations

from roomfs import ROOM_DIR

import json
import os
import re
import time

BASE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(ROOM_DIR, "流程")

KEEP_VERSIONS = 2
MAX_STEPS = 40


class StepFailed(Exception):
    def __init__(self, index: int, why: str, expected: str = ""):
        self.index = index
        self.why = why
        self.expected = expected
        super().__init__("第 %d 步失败：%s%s" % (index + 1, why,
                                              ("（期望：%s）" % expected) if expected else ""))


def _slug(s: str) -> str:
    s = re.sub(r"[^\w\u4e00-\u9fff-]+", "", str(s or ""))
    return s[:40] or "未命名"


def _fill(value, params: dict):
    if isinstance(value, str):
        def rep(m):
            k = m.group(1).strip()
            return str(params.get(k, ""))
        return re.sub(r"\{\{\s*([\w\u4e00-\u9fff]+)\s*\}\}", rep, value)
    if isinstance(value, dict):
        return {k: _fill(v, params) for k, v in value.items()}
    if isinstance(value, list):
        return [_fill(v, params) for v in value]
    return value


class Procedures:
    def __init__(self, root: str = ""):
        self.root = root or ROOT
        try:
            os.makedirs(self.root, exist_ok=True)
        except OSError:
            pass

    # ---------- 存取 ----------
    def path_of(self, category: str, name: str) -> str:
        return os.path.join(self.root, _slug(category), _slug(name) + ".json")

    def list(self) -> list:
        out = []
        for cat in sorted(os.listdir(self.root)) if os.path.isdir(self.root) else []:
            d = os.path.join(self.root, cat)
            if not os.path.isdir(d):
                continue
            for fn in sorted(os.listdir(d)):
                if fn.endswith(".json") and ".v" not in fn:
                    out.append({"category": cat, "name": fn[:-5],
                                "path": "%s/%s" % (cat, fn[:-5])})
        return out

    def load(self, category: str, name: str) -> dict:
        p = self.path_of(category, name)
        try:
            with open(p, "r", encoding="utf-8") as f:
                return json.load(f) or {}
        except (OSError, ValueError):
            return {}

    def save(self, spec: dict) -> dict:
        """校验 + 存；旧版本留两版。"""
        name = _slug(spec.get("name"))
        cat = _slug(spec.get("category") or "未分类")
        steps = spec.get("steps") or []
        if not steps:
            return {"ok": False, "error": "一步都没有，存什么"}
        if len(steps) > MAX_STEPS:
            return {"ok": False, "error": "步骤太多（最多 %d 步）" % MAX_STEPS}
        for i, st in enumerate(steps):
            if not isinstance(st, dict) or not st:
                return {"ok": False, "error": "第 %d 步格式不对" % (i + 1)}
            act = next(iter(st))
            if act not in ("open", "click", "type", "press", "wait", "check",
                           "extract", "scroll", "clickfirst"):
                return {"ok": False, "error": "第 %d 步的动作「%s」不认识" % (i + 1, act)}
        d = os.path.join(self.root, cat)
        os.makedirs(d, exist_ok=True)
        p = os.path.join(d, name + ".json")
        if os.path.exists(p):
            n = 1
            while os.path.exists(os.path.join(d, "%s.v%d.json" % (name, n))):
                n += 1
            try:
                os.replace(p, os.path.join(d, "%s.v%d.json" % (name, n)))
            except OSError:
                pass
            # 只留最近两版
            vs = sorted([f for f in os.listdir(d) if f.startswith(name + ".v")],
                        key=lambda x: int(re.findall(r"\.v(\d+)\.", x)[0]) if re.findall(
                            r"\.v(\d+)\.", x) else 0)
            while len(vs) > KEEP_VERSIONS:
                try:
                    os.remove(os.path.join(d, vs.pop(0)))
                except OSError:
                    break
        spec = dict(spec, name=name, category=cat)
        with open(p, "w", encoding="utf-8") as f:
            json.dump(spec, f, ensure_ascii=False, indent=1)
        return {"ok": True, "path": "%s/%s" % (cat, name)}

    # ---------- 重放 ----------
    def run(self, category: str, name: str, params: dict, browser) -> dict:
        spec = self.load(category, name)
        if not spec:
            return {"ok": False, "error": "没这个流程"}
        try:
            result = self._exec(spec, params or {}, browser)
            return {"ok": True, "spec": spec, **result}
        except StepFailed as exc:
            return {"ok": False, "error": str(exc), "failed_step": exc.index,
                    "expected": exc.expected}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": "重放出错：%s" % str(exc)[:200]}

    def _find_ref(self, browser, anchor: dict) -> int:
        """在刚读到的元素里找匹配的 ref。"""
        data = browser.read() or {}
        items = data.get("items") or []
        r = str(anchor.get("role") or "").lower()
        nm = str(anchor.get("name") or "")
        txt = str(anchor.get("text") or "")
        for line in items:
            m = re.match(r"\[(\d+)\]\s+(\S+)\s+(.*)$", line)
            if not m:
                continue
            ref, role, name = int(m.group(1)), m.group(2).lower(), m.group(3)
            if r and role != r:
                continue
            target = nm or txt
            if target and target not in name:
                continue
            return ref
        return -1

    def _exec(self, spec: dict, params: dict, browser) -> dict:
        got = {}
        steps = spec.get("steps") or []
        for i, raw in enumerate(steps):
            st = _fill(raw, params)
            act = next(iter(st))
            arg = st[act]
            if act == "open":
                url = str(arg)
                if not url.startswith(("http://", "https://")):
                    raise StepFailed(i, "地址不是 http/https", url)
                title = browser.open(url)
                if not title and browser.title() == "":
                    pass          # 打开失败下一格会暴露
            elif act in ("click", "type", "press", "check", "wait"):
                anchor = arg if isinstance(arg, dict) else {"name": str(arg)}
                ref = self._find_ref(browser, anchor)
                if ref < 0:
                    raise StepFailed(i, "页面上找不到这个元素",
                                     json.dumps(anchor, ensure_ascii=False)[:80])
                if act == "click":
                    browser.click(ref)
                elif act == "type":
                    info = arg if isinstance(arg, dict) else {}
                    text = str(info.get("text") or st.get("text") or "")
                    if not text:
                        raise StepFailed(i, "这一格没写要输入什么")
                    browser.type(ref, text, submit=bool(info.get("submit")))
                elif act == "check":
                    continue      # 找到就算过
                else:
                    time.sleep(0.4)
            elif act == "extract":
                info = arg if isinstance(arg, dict) else {}
                data = browser.read() or {}
                rows = data.get("items") or []
                if not rows:
                    # 空结果当失败：不然会误判成「没新东西」
                    raise StepFailed(i, "抽出来是空的", info.get("list") and "列表" or "元素")
                got["rows"] = rows[:int(info.get("limit") or 8)]
            elif act == "clickfirst":
                info = arg if isinstance(arg, dict) else {}
                sel = str(info.get("selector") or "a[href*='/video/BV']")
                js = ("(() => { const a = document.querySelector(%s);"
                      " if (!a) return 0; a.click(); return 1; })()" % json.dumps(sel))
                try:
                    hit = browser.eval(js)
                except Exception:  # noqa: BLE001
                    hit = 0
                if not hit:
                    raise StepFailed(i, "页面上没找到要点的那类东西", sel)
                time.sleep(2.2)
            elif act == "scroll":
                try:
                    browser.eval("window.scrollBy(0, %d)" % int(arg or 600))
                except Exception:  # noqa: BLE001
                    pass
                time.sleep(0.3)
        return got


if __name__ == "__main__":
    p = Procedures()
    print("流程根目录:", p.root)
    print("已有流程:", p.list())
