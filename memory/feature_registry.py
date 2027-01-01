# -*- coding: utf-8 -*-
"""功能记录覆盖登记表 + 新增功能自动兜底（2026-12-27）。

规则：
- 每个桌宠顶层 cmd key、每个网关 POST 路由、每个功能模块都要在这里归类。
- 标为 dedicated 的表示已有专门记录；technical 表示不是“经历”（配置/调试/心跳等）。
- 新加的 cmd key / POST 路由如果没登记，运行时会自动记一条“新功能”经历（兜底），
  同时 `feature_audit.py` 会报错，提醒作者补专门记录或明确归为 technical。
"""
from __future__ import annotations

# ---------- 桌宠 cmd.jsonl ----------
PET_CMD_ARG_KEYS = {
    "args", "autoplay", "box", "click", "cycle", "end", "esc", "first_day", "force", "force_my",
    "fx", "fy", "gap", "key", "keys", "kind", "label", "limit", "live", "local", "loop",
    "meme", "meme_file", "menu_action", "mood", "ms", "n", "on", "on_head", "once",
    "only_my", "only_prefix", "path", "priority", "probe", "protect", "public", "quiet",
    "rounds", "source", "start", "text", "topic", "url", "variant", "word", "write", "x", "y",
}
PET_CMD_DEDICATED_KEYS = {
    # 这些 key 在 paopao_pet.py / experiences.py 里已有专门记录（不要重复记）
    "act", "action", "exercise", "open", "sing_learn", "sing_play", "sing_request",
    "sing_stop", "sv_chat", "sv_quick_reply", "task",
}
PET_CMD_TECHNICAL_KEYS = {
    # 输出/界面/设置/调试/心跳，不算“她做过什么”
    "capture", "chat", "chat_text", "clip_watch", "diag", "feed_rice", "goto",
    "handover_latest", "hide",
    "hide_bubble", "hide_say", "kill_gateway", "kill_stale", "meme_preview", "pad", "poke",
    "quit", "restart_gateway", "restart_self", "say", "scale", "show", "sing_learn_dialog",
    "soft_action", "talk", "toggle", "vision_pause", "walk",
}
PET_CMD_PRIMARY_KEYS = PET_CMD_DEDICATED_KEYS | PET_CMD_TECHNICAL_KEYS


def unknown_pet_command(cmd: dict):
    """返回第一个未登记的顶层 cmd key（未来新功能的自动兜底记录用）；否则 None。"""
    if not isinstance(cmd, dict):
        return None
    known = PET_CMD_PRIMARY_KEYS | PET_CMD_ARG_KEYS
    for key in cmd:
        k = str(key)
        if k not in known:
            return k
    return None


# ---------- 网关 POST 路由（只看会触发功能动作的） ----------
GATEWAY_DEDICATED_ROUTES = {
    "/chat/completions", "/room/op", "/room/visit", "/todo/op", "/game_result", "/divination",
    "/lookself", "/sv/ask", "/game/action", "/game/open", "/game/active",
}
GATEWAY_TECHNICAL_ROUTES = {
    "/bubble", "/digest", "/files/search", "/frames", "/game/record", "/game/speech",
    "/game/vision", "/game/voice", "/host", "/host/test", "/look", "/lore", "/mode",
    "/mode-lock", "/mute", "/player", "/presence", "/quit", "/rebind", "/restart_pet", "/say",
    "/summarize", "/tabaudio", "/titles", "/vision", "/visuals/refresh", "/voice",
    "/voice/input", "/warm",
}
GATEWAY_KNOWN_ROUTES = GATEWAY_DEDICATED_ROUTES | GATEWAY_TECHNICAL_ROUTES


def unknown_gateway_route(path: str):
    p = "/" + str(path or "").strip("/")
    if p in ("/", "/none"):
        return None
    # 网关实际派发用 path.endswith("/chat/completions") 这类后缀匹配（如 /v1/chat/completions）；
    # 兜底判断也必须用同一口径，否则已接入的聊天会被误判成“新接口”。
    for known in GATEWAY_KNOWN_ROUTES:
        if p == known or p.endswith(known):
            return None
    return p


# ---------- 模块登记（新增 .py 没登记 -> feature_audit 失败） ----------
GATEWAY_DIRECT_MODULES = {
    "gateway.py", "webgame_host.py", "minigames.py", "reminders.py", "presence.py",
    "companion.py", "selfplay.py",
}
GATEWAY_INDIRECT_MODULES = {
    # 由 gateway/pet 调用方记录，或属于已接入的小游戏/自我玩工具
    "host_mode.py", "voice_mode.py", "video_watch.py", "player_watch.py",
    "battle_story.py", "battler.py", "boardgames.py", "cooproom.py", "ddz.py",
    "monopoly.py", "pictionary.py", "textgames.py", "uno.py", "xq.py", "game_window.py",
    "sing_music.py",
    "her_browser.py", "her_draw.py", "her_procedures.py", "roomfs.py", "todo_book.py",
    "bili_visual.py", "wiki_visual.py", "sv_knowledge.py", "game_versions.py",
    "lore.py", "phrases.py", "screen_clicker.py", "ocr_worker.py", "tts_backends.py",
    "bubble_bridge.py", "bubble_host.py", "drop_proxy.py", "key_helper.py",
    "speech_text.py", "pictionary_words.py", "fetch_meme_pack.py", "gen_meme_semantic.py",
}
GATEWAY_ALLOWED_MODULES = GATEWAY_DIRECT_MODULES | GATEWAY_INDIRECT_MODULES

PET_DIRECT_MODULES = {"paopao_pet.py", "experiences.py", "sv_chat.py"}
PET_INDIRECT_MODULES = {
    "game_tasks.py", "handover.py", "paopao_sing_studio.py", "file_inbox.py", "screen_clicker.py",
    "action_menu.py", "open_greeting.py", "meme_bubble.py", "petting.py",
    "star_note_freshness.py", "train_chat.py", "train_screen.py",
}
PET_ALLOWED_MODULES = PET_DIRECT_MODULES | PET_INDIRECT_MODULES
