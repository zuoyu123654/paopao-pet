# -*- coding: utf-8 -*-
"""通用分类：成就页（她起名 + 成就内容）+ 随机游戏页（确认/换一个/退出）。"""
from __future__ import annotations

import io
import os

P = os.path.join(os.path.dirname(os.path.abspath(__file__)), "game_window.py")
s = io.open(P, encoding="utf-8").read()


def sub(old: str, new: str, why: str) -> None:
    global s
    assert old in s, "没找到锚点：" + why
    s = s.replace(old, new, 1)


# ---------- 1) 分类：最后加「通用」 ----------
sub('    ("棋类游戏", (("ttt", "井字棋"), ("gomoku", "五子棋"))),\n)',
    '    ("棋类游戏", (("ttt", "井字棋"), ("gomoku", "五子棋"))),\n'
    '    # 2026-11-29 老大要的：最后加一个「通用」——成就页 + 随机游戏\n'
    '    ("通用", (("achievements", "成就"), ("randomize", "随机游戏"))),\n)',
    "category")

# ---------- 2) 成就：带「她起的名字 + 成就内容」，并异步让她起名 ----------
old_award = '''def _award(ach_id: str, game: str = "") -> bool:
    """拿一个成就，返回是不是**新**拿到的。"""
    names = dict((a, n) for a, n, _d in ACHIEVEMENTS)
    if ach_id not in names:
        return False
    data = _load_ach()
    earned = data["earned"]
    if ach_id in earned:
        return False
    earned[ach_id] = {"at": datetime.now().isoformat(timespec="seconds"), "game": game}
    _save_ach(data)
    glog("成就解锁：%s（%s）" % (names[ach_id], ach_id))
    return True'''
new_award = '''def _ach_meta(ach_id: str) -> tuple[str, str]:
    for aid, name, desc in ACHIEVEMENTS:
        if aid == ach_id:
            return name, desc
    return ach_id, ""


def _game_name(kind: str) -> str:
    return dict((k, n) for _, items in CATEGORIES for k, n in items).get(kind, kind or "小游戏")


def _name_achievement(ach_id: str) -> None:
    """让她自己给成就起名 + 写「这成就是什么、为什么叫这个」（2026-11-29 老大要的）。"""
    try:
        data = _load_ach()
        rec = (data.get("earned") or {}).get(ach_id)
        if not rec:
            return
        fallback, desc = _ach_meta(ach_id)
        prompt = (
            "你是桌宠泡泡。老大刚在「%s」里达成一个成就：%s。\\n"
            "给它起个名字（**8 字以内**，要有你自己的口吻，可以傲娇/俏皮），"
            "再写一句「成就内容」——说清这成就是什么、为什么叫这个名字（40 字内，用第一人称）。\\n"
            "只回一个 JSON，别的字一个字都不要：\\n"
            '{"title": "成就名", "content": "成就内容/为什么叫这个"}'
            % (rec.get("game_name") or _game_name(rec.get("game", "")), desc or fallback)
        )
        body = json.dumps({
            "model": "deepseek-v4-flash", "stream": False, "no_context": True,
            "no_speak": True, "game": True, "max_tokens": 200, "temperature": 0.9,
            "messages": [{"role": "user", "content": prompt}],
        }, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            "http://127.0.0.1:9888/v1/chat/completions", data=body,
            headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=20) as resp:
            data2 = json.loads(resp.read().decode("utf-8", "replace"))
        text = ((data2.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
        m = re.search(r"\\{.*\\}", text, re.S)
        if not m:
            return
        got = json.loads(m.group(0))
        title = str(got.get("title") or "").strip()[:12]
        content = str(got.get("content") or "").strip()[:80]
        if not title:
            return
        data = _load_ach()
        rec = (data.get("earned") or {}).get(ach_id)
        if not rec:
            return
        rec["title"] = title
        rec["content"] = content or (desc or "")
        rec["ai"] = True
        _save_ach(data)
        glog("成就起名：%s → %s" % (ach_id, title))
    except Exception as exc:  # noqa: BLE001
        glog("成就起名失败（用默认名）：%s" % exc)


def _award(ach_id: str, game: str = "") -> bool:
    """拿一个成就，返回是不是**新**拿到的。名字由她起（后台补上）。"""
    fallback, desc = _ach_meta(ach_id)
    if not fallback:
        return False
    data = _load_ach()
    earned = data["earned"]
    if ach_id in earned:
        return False
    earned[ach_id] = {
        "at": datetime.now().isoformat(timespec="seconds"),
        "game": game,
        "game_name": _game_name(game),
        "title": fallback,          # 先用默认名，模型回来再换
        "content": desc,
        "ai": False,
    }
    _save_ach(data)
    glog("成就解锁：%s（%s）" % (fallback, ach_id))
    try:
        threading.Thread(target=_name_achievement, args=(ach_id,), daemon=True,
                         name="ach-name").start()
    except Exception:  # noqa: BLE001
        pass
    return True'''
sub(old_award, new_award, "award")

# ---------- 3) 页面：成就 / 随机 ----------
sub("        self.stack.addWidget(self._build_home())\n        self.stack.addWidget(self._build_game())",
    "        self.stack.addWidget(self._build_home())\n"
    "        self.stack.addWidget(self._build_game())\n"
    "        self.stack.addWidget(self._build_achievements_page())\n"
    "        self.stack.addWidget(self._build_random_page())",
    "pages")

# ---------- 4) start()：这两个不是游戏，走自己的页 ----------
sub('''    def start(self, kind: str) -> None:
        if kind == "__more__":
            return
        self._finish_game()''',
    '''    def start(self, kind: str) -> None:
        if kind == "__more__":
            return
        if kind == "achievements":
            self.show_achievements_page()
            return
        if kind == "randomize":
            self.show_random_page()
            return
        self._finish_game()''',
    "start branch")

# ---------- 5) 两个页面的构建 + 逻辑（挂在 _build_game 前面） ----------
NEW_PAGES = '''    # ================= 通用：成就页 / 随机游戏页（2026-11-29） =================
    def _build_achievements_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(18, 16, 18, 16)
        head = QHBoxLayout()
        title = QLabel("成就")
        title.setObjectName("title")
        head.addWidget(title, 1)
        back = QPushButton("返回")
        back.clicked.connect(self.show_home)
        head.addWidget(back)
        lay.addLayout(head)
        sub = QLabel("她按每一件事记下来的：哪个游戏、成就叫什么、这成就是什么。")
        sub.setObjectName("sub")
        lay.addWidget(sub)
        self.ach_view = QTextBrowser()
        self.ach_view.setOpenExternalLinks(False)
        lay.addWidget(self.ach_view, 1)
        hint = QLabel("没解锁的也列在下面——玩到了她会自己给成就起名。")
        hint.setObjectName("hint")
        lay.addWidget(hint)
        return page

    def _build_random_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(18, 16, 18, 16)
        head = QHBoxLayout()
        title = QLabel("随机游戏")
        title.setObjectName("title")
        head.addWidget(title, 1)
        back = QPushButton("返回")
        back.clicked.connect(self.show_home)
        head.addWidget(back)
        lay.addLayout(head)
        sub = QLabel("掷一把骰子，看看今天陪她玩什么。")
        sub.setObjectName("sub")
        lay.addWidget(sub)
        self.rand_label = QLabel("—")
        self.rand_label.setAlignment(Qt.AlignCenter)
        self.rand_label.setStyleSheet("font-size: 26px; font-weight: 600; padding: 26px 0;")
        lay.addWidget(self.rand_label, 1)
        self.rand_hint = QLabel("")
        self.rand_hint.setObjectName("hint")
        self.rand_hint.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.rand_hint)
        row = QHBoxLayout()
        go = QPushButton("就这个")
        go.setMinimumHeight(44)
        go.clicked.connect(self._random_go)
        again = QPushButton("换一个")
        again.setMinimumHeight(44)
        again.clicked.connect(self._random_roll)
        quit_btn = QPushButton("退出")
        quit_btn.setMinimumHeight(44)
        quit_btn.clicked.connect(self.show_home)
        row.addWidget(go)
        row.addWidget(again)
        row.addWidget(quit_btn)
        lay.addLayout(row)
        self._rand_kind = ""
        return page

    def show_achievements_page(self) -> None:
        self.kind = ""
        self._refresh_achievements()
        self.stack.setCurrentIndex(2)

    def _refresh_achievements(self) -> None:
        data = _load_ach()
        earned = data.get("earned") or {}
        rows = []
        for aid, fallback, desc in ACHIEVEMENTS:
            rec = earned.get(aid)
            if not rec:
                continue
            game = rec.get("game_name") or _game_name(str(rec.get("game") or ""))
            title = rec.get("title") or fallback
            content = rec.get("content") or desc
            when = str(rec.get("at") or "")[:16].replace("T", " ")
            rows.append(
                "<p style='margin:0 0 14px 0;'>"
                "<b style='font-size:17px;'>🏅 %s</b>"
                "<span style='color:#8a7c6b;'>　%s · %s</span><br/>"
                "<span style='color:#6b5b4a;'>%s</span></p>"
                % (title, game, when, content))
        html = "".join(rows) if rows else "<p style='color:#8a7c6b;'>还没解锁任何成就。</p>"
        locked = [("🔒 %s" % n, d) for aid, n, d in ACHIEVEMENTS if aid not in earned]
        if locked:
            html += "<hr/><p style='color:#8a7c6b;'>还没拿到的：</p>"
            html += "".join("<p style='margin:0 0 6px 0;color:#9a8c7b;'>%s　%s</p>"
                            % (n, d) for n, d in locked)
        html += "<p style='color:#9a8c7b;margin-top:12px;'>玩过 %d 种游戏，解锁 %d/%d</p>" % (
            len(data.get("kinds") or []), len(earned), len(ACHIEVEMENTS))
        self.ach_view.setHtml(html)

    def show_random_page(self) -> None:
        self.kind = ""
        self._random_roll()
        self.stack.setCurrentIndex(3)

    def _random_pool(self) -> list:
        pool = []
        for cat, items in CATEGORIES:
            if cat == "通用":
                continue
            for key, name in items:
                if key in ("achievements", "randomize", "__more__"):
                    continue
                pool.append((key, name))
        return pool

    @_safe
    def _random_roll(self) -> None:
        pool = self._random_pool()
        if not pool:
            self.rand_label.setText("没得玩")
            self._rand_kind = ""
            return
        others = [p for p in pool if p[0] != getattr(self, "_rand_kind", "")]
        key, name = random.choice(others or pool)
        self._rand_kind = key
        self.rand_label.setText("🎲 %s" % name)
        self.rand_hint.setText("要玩这个吗？（可以再掷一次）")

    @_safe
    def _random_go(self) -> None:
        kind = getattr(self, "_rand_kind", "")
        if not kind:
            return
        self.start(kind)

'''
sub("    def _build_game(self) -> QWidget:", NEW_PAGES + "    def _build_game(self) -> QWidget:",
    "pages build")

# ---------- 6) show_home 回到首页时也清一下 ----------
sub('''    def show_home(self) -> None:''',
    '''    def show_home(self) -> None:''',
    "noop")

io.open(P, "w", encoding="utf-8").write(s)
print("patched generic category")
