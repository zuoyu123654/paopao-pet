# -*- coding: utf-8 -*-
"""星念 / 娜洛聊天（/sv/ask）用的权威知识注入。

以前 /sv/ask 是“裸转发”：桌宠那边的 SV_LORE 只是开头几句老设定，模型爱怎么猜就怎么猜，
于是把星空街市叫成夜市/星海街市，也不认识后来的友邻和其他米哈游游戏。
现在统一从 `lore/games/*.md` 这些游戏手册取：

1. 《星布谷地》必要核心（用词红线 + 游戏速查 + 全部友邻）每次都带；这能管住错名和认人。
2. 星布谷地其他手册段落按提问内容再检索一两段（玩法、星念、季节……）。
3. 问句里提到的手册作品（原神、星铁、绝区零、崩坏3、未定事件簿、崩坏学园2、
   崩坏：因缘精灵、米哈游等）自动带最相关的一两段。可同时命中多款。

没提到就不硬塞，避免她每句都背设定；手册里没有的细节让她说记不清，不许编。
"""
from __future__ import annotations

import os
import re
import threading
import time

STAR_SLUG = "星布谷地"
# 同内容重复的英文旧手册，避免同一句命中两本
_DUPLICATE_SLUGS = {"genshin"}
_CORE_PREFIXES = ("用词红线", "游戏速查", "友邻")
_MAX_OTHER_GAMES = 8
_cache_lock = threading.Lock()
_core_cache: dict = {}


def _sections(markdown: str) -> dict:
    """按二级标题切开手册（保留三级标题在正文里）。"""
    md = re.sub(r"<!--.*?-->\s*", "", markdown or "", count=1, flags=re.S)
    out, heading, buf = {}, "", []
    for line in md.splitlines():
        if line.startswith("## "):
            if heading:
                out[heading] = "\n".join(buf).strip()
            heading, buf = line[3:].strip(), []
        elif heading:
            buf.append(line)
    if heading:
        out[heading] = "\n".join(buf).strip()
    return out


def _read_manual(store, slug: str) -> str:
    path = os.path.join(store.games_dir, slug + ".md")
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return f.read()
    except OSError:
        return ""


def _flatten(text: str) -> str:
    text = re.sub(r"^\s*[-*·•]\s*", "", text or "")
    text = re.sub(r"\s*\n\s*[-*·•]\s*", "；", text)
    text = re.sub(r"\s*\n\s*", "；", text)
    text = re.sub(r"\s+", " ", text)
    text = re.sub(r"[。；;]\s*；", "；", text)
    text = re.sub(r"[。；;]{2,}", "；", text)
    return text.strip("； ")


def star_core(store) -> str:
    """《星布谷地》必带核心。按马mtime缓存；手册改了即时读到新版。"""
    path = os.path.join(store.games_dir, STAR_SLUG + ".md")
    try:
        mt = os.path.getmtime(path)
    except OSError:
        return ""
    with _cache_lock:
        hit = _core_cache.get(path)
        if hit and hit[0] == mt:
            return hit[1]
    secs = _sections(_read_manual(store, STAR_SLUG))
    parts = []
    for heading, body in secs.items():
        if any(heading.startswith(p) for p in _CORE_PREFIXES):
            parts.append("## %s\n%s" % (heading, body))
    core = "\n".join(parts).strip()
    with _cache_lock:
        _core_cache[path] = (mt, core)
    return core


def mentioned_slugs(store, query: str) -> list:
    """query 里明确提到的作品手册（按别名最长命中；别名短于2字不认）。"""
    low = (query or "").lower()
    if not low.strip():
        return []
    found = []
    for slug, meta in store.entries.items():
        if slug in _DUPLICATE_SLUGS or slug == STAR_SLUG:
            continue
        if str(meta.get("kind") or "").lower() != "game":
            continue
        best_pos = -1
        for alias in meta.get("aliases") or []:
            a = str(alias).strip().lower()
            if not a or len(a) < 2:
                continue
            if a.isascii() and len(a) < 3:
                continue
            # 很短的英文别名按单词边界匹配，免得在普通单词里乱命中
            if a.isascii():
                m = re.search(r"(?<![a-z0-9])" + re.escape(a) + r"(?![a-z0-9])", low)
            else:
                m = a in low
            if m:
                pos = m.start() if hasattr(m, "start") else low.find(a)
                if best_pos < 0 or pos < best_pos:
                    best_pos = pos
        if best_pos >= 0:
            found.append((best_pos, -len(slug), slug))
    # 按在原文里最先被提到的顺序带手册；最多带8款（够覆盖米哈游主力全家桶）
    found.sort(key=lambda x: (x[0], x[1]))
    return [s for _, _, s in found]


def _format_hits(hits, seen: set, budget: int) -> list:
    out, used = [], 0
    for ch in hits:
        text = _flatten(ch.get("text") or "")
        if not text:
            continue
        key = text[:70]
        if key in seen:
            continue
        heading = str(ch.get("heading") or "").strip()
        line = "- （%s）%s" % (heading or "资料", text)
        if used + len(line) > budget:
            continue
        seen.add(key)
        out.append(line)
        used += len(line)
    return out


def build_context(store, query: str = "", *, include_star: bool = True,
                  include_other: bool = True) -> str:
    """返回要前置到 /sv/ask messages 的 system 文本；没有可用内容返回空串。"""
    if store is None:
        return ""
    try:
        store.ensure_fresh()
    except Exception:  # noqa: BLE001
        pass
    q = str(query or "")
    blocks = []
    seen = set()
    if include_star:
        core = star_core(store)
        if core:
            blocks.append("【《星布谷地》游戏手册·必读（准确叫法与友邻）】\n" + core)
            # 额外细节：从同一本手册按问题检索，剔掉已经在 core 里的段落
            coreheads = tuple(h for h in _sections(_read_manual(store, STAR_SLUG))
                              if any(h.startswith(p) for p in _CORE_PREFIXES))
            # 问「星布谷地怎么抓龙虾」时游戏名本身会把「游戏速查/用词红线」顶上去，
            # 真正讲龙虾的《玩法笔记》被压下去。检索补充段时先去掉作品名。
            qstar = q
            for al in sorted((store.entry(STAR_SLUG).get("aliases") or []), key=len, reverse=True):
                qstar = re.sub(re.escape(str(al)), " ", qstar, flags=re.I)
            try:
                hits = [h for h in store.search(qstar.strip() or q, slugs={STAR_SLUG}, k=8)
                        if not any(str(h.get("heading") or "").startswith(p) for p in coreheads)]
            except Exception:  # noqa: BLE001
                hits = []
            extra = _format_hits(hits, seen, 520)
            if extra:
                blocks.append("【《星布谷地》手册·与刚才话题可能有关的补充】\n" + "\n".join(extra))
    if include_other:
        slugs = mentioned_slugs(store, q)
        for slug in slugs[:_MAX_OTHER_GAMES]:
            meta = store.entry(slug) or {}
            real = str(meta.get("name") or slug)
            # 这些手册大多3000~4000字：既然这句真的点到了那款游戏，就整本带上（过期的行
            # store已过滤）。只取 BM25 前两段会漏掉同句里的角色名——比如问「未定事件簿
            # 里的左然是谁」反而只命中「怎么玩」，人物段没递到。
            hits = [h for h in store.chunks if h.get("slug") == slug]
            lines = _format_hits(hits, seen, 5200)
            if lines:
                blocks.append("【游戏手册·《%s》（你本来就懂的游戏；只在聊到它时自然用）】\n%s"
                              % (real, "\n".join(lines)))
    if not blocks:
        return ""
    blocks.append(
        "【手册怎么用】以上是从你自己的游戏手册里翻到的事实，比模糊印象和新猜测可靠。"
        "只在跟对方的话自然相关时用一点，用你自己的嘴说，别背整段、别说“根据手册/资料/提示词”。"
        "《星布谷地》里必须用准确地名「星空街市」或简称「街市」，禁止写成「夜市」「星海街市」「星空集市」；"
        "友邻姓名身份要与名单一致。其他游戏不确定的角色、版本、活动细节别硬编，记不清就自然说记不清。"
    )
    return "\n\n".join(blocks)
