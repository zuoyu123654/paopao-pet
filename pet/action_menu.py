# -*- coding: utf-8 -*-
"""右键/托盘「动作」两级菜单的数据：分类 → 具体动作。

目录唯一来源 action_menu.json（由 _diag/make_action_menu_catalog 生成）。
这里只负责过滤：菜单只列当前真的装了的动作。新增/替换的动作装好后重启自动进对应分类。
"""
from __future__ import annotations
import json
from pathlib import Path

CATALOG_FILE = Path(__file__).resolve().parent / "action_menu.json"


def load_catalog(path=None) -> dict:
    try:
        d = json.loads(Path(path or CATALOG_FILE).read_text(encoding="utf-8"))
        if isinstance(d, dict) and isinstance(d.get("categories"), list):
            return d
    except Exception:  # noqa: BLE001
        pass
    return {"label": "动作", "categories": []}


def installed_map(actions: dict) -> dict:
    """discover_actions() 的 {act: [(variant, frames)...]} → {act: {variant...}}。"""
    out = {}
    for act, variants in (actions or {}).items():
        for item in variants or []:
            try:
                name = item[0]
            except Exception:  # noqa: BLE001
                continue
            out.setdefault(str(act), set()).add(str(name))
    return out


def groups_for(actions: dict, path=None) -> list:
    """返回 [{'name':分类名,'items':[{'act':...,'name':...}]}], 空分类剔除。"""
    have = installed_map(actions)
    out = []
    for cat in load_catalog(path).get("categories", []):
        items = []
        for it in cat.get("items") or []:
            act, name = str(it.get("act") or ""), str(it.get("name") or "")
            if name and name in have.get(act, set()):
                items.append({"act": act, "name": name})
        if items:
            out.append({"name": str(cat.get("name") or ""), "items": items})
    return out


def groups_from_disk(anim_root, path=None) -> list:
    """给网关托盘（不导入桌宠 Qt 主模块）直接扫 anim/<act>/<name>/f_*.webp。"""
    acts = {}
    try:
        root = Path(anim_root)
        for ad in root.iterdir():
            if not ad.is_dir():
                continue
            vals = []
            for vd in ad.iterdir():
                if vd.is_dir() and any(vd.glob("f_*.webp")):
                    vals.append((vd.name, []))
            if vals:
                acts[ad.name] = vals
    except Exception:  # noqa: BLE001
        return []
    return groups_for(acts, path)
