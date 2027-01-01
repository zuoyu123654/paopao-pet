# -*- coding: utf-8 -*-
"""写自己的星念前的「新意」检查（纯逻辑，不联网、不动游戏）。

为什么：模型原来只看上一条星念，换个说法就把同一件事再写一遍（咖啡店晒一下午、被子晒阳台、
街市买葱煮汤…）。记忆里越多重复例子，反而越容易继续复读。这里把旧稿当反面样本：
  * 新稿要和全部旧稿做字面相近检查（防止换标点/改两个字照抄）；
  * 给模型的参考只留近期互不相似的几件真事，不再把复读稿当范文；
  * 优先提示最近写得最少的话题，别一直只写「生活」；
  * 几轮仍不新，就返回 None：今天没有新的想说的，不硬写、不寄。
"""
from __future__ import annotations

import re

TOPICS = ("生活", "爱好", "情感")

# 50字内的中文短句：二字片段包含率比 Jaccard 更能抓住「今天...阳台...晾...」这种只改几个词的复读。
# 用本机已有12条真实星念校准：纯新意的红薯稿/最早灯笼稿最高包含率约0.10~0.16，判新；
# 日光→被子太阳味0.57、咖啡馆复写0.37~0.40、小葱汤复写0.37~0.84，判旧。
CONTAINMENT_LIMIT = 0.26
JACCARD_LIMIT = 0.16
# 给模型看范文时更宽松地合并同题材转写（日落/咖啡馆同窗云、街市买葱煮汤…），
# 用传递闭包合并一整簇，只留最新一条当「这个主题最近写过了」的反面提醒。
DIGEST_CONTAINMENT_LIMIT = 0.20
DIGEST_JACCARD_LIMIT = 0.10


def normalize(text: str) -> str:
    """只留汉字/字母/数字并转小写，忽略标点和空格差异。"""
    return "".join(re.findall(r"[\u4e00-\u9fffA-Za-z0-9]", str(text or ""))).lower()


def bigrams(text: str) -> set:
    s = normalize(text)
    return {s[i:i + 2] for i in range(max(0, len(s) - 1))}


def similarity(a: str, b: str) -> dict:
    """返回 jaccard / containment / dice，0~1；containment = 共有片段 / 较短稿片段数。"""
    A, B = bigrams(a), bigrams(b)
    if not A or not B:
        return {"jaccard": 0.0, "containment": 0.0, "dice": 0.0}
    inter = len(A & B)
    return {
        "jaccard": inter / len(A | B),
        "containment": inter / min(len(A), len(B)),
        "dice": 2 * inter / (len(A) + len(B)),
    }


def nearest(candidate: str, history: list) -> tuple:
    """找与候选最像的一条旧稿。history=[{'text':...,'ts':...,'topic':...},...]。"""
    best, best_score = None, -1.0
    for item in history or []:
        old = item.get("text", "") if isinstance(item, dict) else str(item)
        sim = similarity(candidate, old)
        score = max(sim["containment"] / CONTAINMENT_LIMIT, sim["jaccard"] / JACCARD_LIMIT)
        if score > best_score:
            best_score, best = score, {"text": old, "sim": sim,
                                        "ts": item.get("ts", "") if isinstance(item, dict) else "",
                                        "topic": item.get("topic", "") if isinstance(item, dict) else ""}
    return best, best_score


def too_similar(candidate: str, history: list) -> tuple:
    """(是否太像, 最像的旧稿或None)。空白/太短候选也当不可用。"""
    if len(normalize(candidate)) < 4:
        return True, {"text": "（候选为空或太短）", "sim": {"jaccard": 1.0, "containment": 1.0}, "ts": "", "topic": ""}
    best, _score = nearest(candidate, history)
    if not best:
        return False, None
    s = best["sim"]
    return bool(s["containment"] >= CONTAINMENT_LIMIT or s["jaccard"] >= JACCARD_LIMIT), best


def unique_recent(history: list, limit: int = 8) -> list:
    """挑近期互不相似的「题材簇」各最新一条，按时间正序返回；同类变体不再当范文。"""
    items = list(history or [])
    n = len(items)
    parent = list(range(n))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i in range(n):
        ti = items[i].get("text", "") if isinstance(items[i], dict) else str(items[i])
        if not normalize(ti):
            continue
        for j in range(i):
            tj = items[j].get("text", "") if isinstance(items[j], dict) else str(items[j])
            s = similarity(ti, tj)
            if s["containment"] >= DIGEST_CONTAINMENT_LIMIT or s["jaccard"] >= DIGEST_JACCARD_LIMIT:
                a, b = find(i), find(j)
                if a != b:
                    parent[a] = b
    latest = {}
    for i, item in enumerate(items):
        text = item.get("text", "") if isinstance(item, dict) else str(item)
        if normalize(text):
            latest[find(i)] = (i, item)       # 后来的覆盖早的 → 每簇只留最新
    reps = sorted(latest.values(), key=lambda p: p[0], reverse=True)[:max(1, int(limit))]
    return [item for _i, item in reversed(reps)]


def history_digest(history: list, limit: int = 8) -> str:
    """给模型的近期不同主题；带序号和话题，最多limit条。"""
    rows = unique_recent(history, limit=limit)
    return "\n".join("%d. [%s] %s" % (i + 1, str(x.get("topic") or "生活"), str(x.get("text") or ""))
                     for i, x in enumerate(rows))


def suggest_topic(history: list, window: int = 8) -> str:
    """最近写得最少的话题优先；次数相同就从上一篇的下一个开始轮，避免一直生活。"""
    recent = list(history or [])[-int(window):]
    if not recent:
        return TOPICS[0]
    counts = {t: 0 for t in TOPICS}
    last = "生活"
    for it in recent:
        t = str(it.get("topic") or "生活") if isinstance(it, dict) else "生活"
        if t in counts:
            counts[t] += 1
            last = t
    start = (TOPICS.index(last) + 1) % len(TOPICS) if last in TOPICS else 0
    order = [TOPICS[(start + i) % len(TOPICS)] for i in range(len(TOPICS))]
    return min(order, key=lambda t: counts[t])


def feedback_for(best: dict) -> str:
    """重写时明确告诉模型旧稿哪句/哪些片段像，而不是笼统说『换一个』。"""
    if not best:
        return ""
    old = str(best.get("text") or "").strip()
    return ("上一版和旧稿「%s」太像（片段包含率 %.0f%%，交集相似 %.0f%%）。"
            "不要再写这个核心场景/意象/道理，也不要只换同义词、换天气或换食物名；"
            "想一件**真正不同的、具体的新小事/新想法**。如果今天确实没有，就只输出 SKIP。"
            % (old[:60], 100 * best.get("sim", {}).get("containment", 0),
               100 * best.get("sim", {}).get("jaccard", 0)))
