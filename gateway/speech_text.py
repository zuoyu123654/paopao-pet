# -*- coding: utf-8 -*-
"""TTS 前的文字清洗小助手（2026-12-23）。

表情/颜文字不是拿来念的：`✨` 这种 emoji 留着会送进 TTS，或者因为送到合成是空句子，
被游戏窗口当成「TTS 失败」退回浏览器语音，浏览器又把符号念出来。这里统一剥掉。
只影响念出来的文本，对话框/气泡显示的原文不动。
"""
from __future__ import annotations

import unicodedata


def strip_emoji(text: str) -> str:
    """去掉 emoji、图形符号、变体选择符、ZWJ、肤色修饰等；中文标点/字母/数字/普通汉字保留。"""
    out = []
    for ch in str(text or ""):
        cp = ord(ch)
        cat = unicodedata.category(ch)
        # 表情/图形符号(Symbol, Other)、修饰符(Symbol, Modifier)、格式控制(Cf，含 ZWJ/标签)
        # 以及 emoji 用的变体选择符和组合键帽，都不念。
        if cat in ("So", "Sk", "Cf", "Cs", "Co", "Cn"):
            continue
        if 0xFE00 <= cp <= 0xFE0F or 0xE0100 <= cp <= 0xE01EF or cp in (0x20E3,):
            continue
        out.append(ch)
    return "".join(out)


def has_speakable(text: str) -> bool:
    """有没有真正能念的字（字母/汉字/数字）；纯标点/空格不算。"""
    return any(ch.isalnum() for ch in str(text or ""))
