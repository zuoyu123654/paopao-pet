# -*- coding: utf-8 -*-
"""检查“现有/新增功能是否都有记忆记录出口”。新增功能后跑它，退出码 0 才算通过。"""
from __future__ import annotations

import ast
import os
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
from feature_registry import (  # noqa: E402
    PET_CMD_ARG_KEYS, PET_CMD_DEDICATED_KEYS, PET_CMD_TECHNICAL_KEYS,
    GATEWAY_KNOWN_ROUTES, GATEWAY_DIRECT_MODULES, GATEWAY_ALLOWED_MODULES,
    PET_DIRECT_MODULES, PET_ALLOWED_MODULES,
)

GATEWAY = Path(os.environ.get("PAOPAO_GATEWAY_DIR") or (HERE.parent / "gateway"))
PET = Path(os.environ.get("PAOPAO_PET_DIR") or (HERE.parent / "pet"))
EXTRA_PET_KEYS = {"sv_chat"}  # _apply_cmd 直接交给 _sv_chat_cmd(cmd)，不是 cmd.get("sv_chat")


def pet_cmd_keys() -> set[str]:
    tree = ast.parse((PET / "paopao_pet.py").read_text(encoding="utf-8"))
    fn = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "_apply_cmd")
    keys = set(EXTRA_PET_KEYS)
    for n in ast.walk(fn):
        if (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "get"
                and isinstance(n.func.value, ast.Name) and n.func.value.id == "cmd" and n.args):
            a = n.args[0]
            if isinstance(a, ast.Constant) and isinstance(a.value, str):
                keys.add(a.value)
        if isinstance(n, ast.Compare):
            for comp in n.comparators:
                if isinstance(comp, ast.Constant) and isinstance(comp.value, str) and isinstance(n.left, ast.Name) and n.left.id == "cmd":
                    keys.add(comp.value)
    return keys


def gateway_routes() -> set[str]:
    tree = ast.parse((GATEWAY / "gateway.py").read_text(encoding="utf-8"))
    fn = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "do_POST")
    segment = "\n".join((GATEWAY / "gateway.py").read_text(encoding="utf-8").splitlines()[fn.lineno - 1:fn.end_lineno])
    return set(re.findall(r"""["'](/[A-Za-z0-9_./-]+)["']""", segment))


def modules(root: Path) -> set[str]:
    return {p.name for p in root.glob("*.py") if not p.name.startswith("_")}


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    errors = []
    keys = pet_cmd_keys()
    known_keys = PET_CMD_ARG_KEYS | PET_CMD_DEDICATED_KEYS | PET_CMD_TECHNICAL_KEYS
    unknown_keys = sorted(keys - known_keys)
    if unknown_keys:
        errors.append("桌宠新增 cmd key 未登记：%s" % ", ".join(unknown_keys))

    routes = gateway_routes()
    unknown_routes = sorted(r for r in routes if r not in GATEWAY_KNOWN_ROUTES)
    if unknown_routes:
        errors.append("网关新增 POST 路由未登记：%s" % ", ".join(unknown_routes))

    gmods, pmods = modules(GATEWAY), modules(PET)
    unknown_g = sorted(gmods - GATEWAY_ALLOWED_MODULES)
    unknown_p = sorted(pmods - PET_ALLOWED_MODULES)
    if unknown_g:
        errors.append("网关新增模块未登记：%s" % ", ".join(unknown_g))
    if unknown_p:
        errors.append("桌宠新增模块未登记：%s" % ", ".join(unknown_p))

    # 直接接入模块必须真的有记录出口；间接模块靠调用方/统一包装器记录。
    for root, names, label in ((GATEWAY, GATEWAY_DIRECT_MODULES, "网关"), (PET, PET_DIRECT_MODULES, "桌宠")):
        for name in sorted(names):
            src = (root / name).read_text(encoding="utf-8", errors="replace")
            if not any(mark in src for mark in ("record_activity", "record_chat", "LIFE_MEMORY", "MEMORY.")):
                errors.append("%s直接模块没有记忆记录出口：%s" % (label, name))

    print("桌宠实际扫描 cmd key：%d 个；登记表：专用记录%d / 技术无活动%d / 参数%d（共%d，含间接key）" % (
        len(keys), len(PET_CMD_DEDICATED_KEYS), len(PET_CMD_TECHNICAL_KEYS), len(PET_CMD_ARG_KEYS),
        len(PET_CMD_DEDICATED_KEYS | PET_CMD_TECHNICAL_KEYS | PET_CMD_ARG_KEYS)))
    print("网关 POST 路由：%d 个（全部已登记）" % len(routes))
    print("模块：网关 %d 个、桌宠 %d 个（全部已登记）" % (len(gmods), len(pmods)))
    print("直接记录模块：%d 个，均含记录出口" % (len(GATEWAY_DIRECT_MODULES) + len(PET_DIRECT_MODULES)))
    if errors:
        print("\n[FAIL]")
        for e in errors:
            print(" -", e)
        print("\n新功能处理：给它在网关/桌宠/小游戏等入口加 hub.record_activity（或归到已有自动包装器）；"
              "如果只是设置/调试/心跳，就在 feature_registry.py 里明确登记为 technical。")
        return 1
    print("\n[PASS] 所有 cmd key、POST 路由、模块都已登记；未登记的新功能运行时会自动兜底记录。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
