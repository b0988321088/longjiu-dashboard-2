#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""inventory_write_paths.py — run_daily 呼叫鏈的寫入點與硬編路徑盤點（唯讀）

輸出：
  1. 傳遞閉包的本地模組清單（run_daily.py 為根，AST 解析 import，含 subprocess 呼叫的腳本名）
  2. 每個模組中含正式路徑字樣的行（硬編）
  3. 每個模組中的寫入動作（open(...,'w'/'a'/'x')、write_text、savefig、to_csv/to_excel、json.dump 到檔案、
     shutil.copy/move、os.replace/rename/remove）
用法：python tools/inventory_write_paths.py [--json out.json]
"""
from __future__ import annotations

import ast
import json
import re
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
ROOT_ENTRY = BASE / "run_daily.py"
PROD_RE = re.compile(r"(?:[A-Za-z]:[\\/][^\"\']*?)?(?:Desktop[\\/]+longjiu_system"
                        r"|~[\\/]+Desktop[\\/]+longjiu_system)", re.I)
WRITE_CALLS = {"savefig", "to_csv", "to_excel", "to_json", "copy", "copy2", "copyfile", "move",
               "replace", "rename", "remove", "unlink", "makedirs", "mkdir", "rmtree"}


def local_module_file(mod: str) -> Path | None:
    p1 = BASE / (mod.replace(".", "/") + ".py")
    p2 = BASE / mod.replace(".", "/") / "__init__.py"
    for p in (p1, p2):
        if p.exists():
            return p
    return None


def imports_of(path: Path) -> tuple[set[str], set[str]]:
    """回傳 (本地模組名, subprocess 呼叫的腳本名)"""
    mods, scripts = set(), set()
    try:
        tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
    except SyntaxError:
        return mods, scripts
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                mods.add(a.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            mods.add(node.module.split(".")[0])
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value.endswith(".py"):
            scripts.add(Path(node.value).name)
    return mods, scripts


def write_sites(path: Path) -> list[dict]:
    """AST 掃描寫入動作（含 with open(...))"""
    hits = []
    try:
        tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
    except SyntaxError:
        return hits
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            fn = node.func
            name = getattr(fn, "id", None) or getattr(fn, "attr", None) or ""
            mode = ""
            if name == "open":
                for a in node.args[1:2]:
                    if isinstance(a, ast.Constant) and isinstance(a.value, str):
                        mode = a.value
                for kw in node.keywords:
                    if kw.arg == "mode" and isinstance(kw.value, ast.Constant):
                        mode = str(kw.value.value)
                if any(c in mode for c in "wax+"):
                    hits.append({"line": node.lineno, "kind": "open", "mode": mode})
            elif name in WRITE_CALLS:
                hits.append({"line": node.lineno, "kind": name, "mode": ""})
    return hits


def main(argv: list[str]) -> int:
    entry = ROOT_ENTRY
    if not entry.exists():
        print(f"❌ 找不到 {entry}")
        return 2

    seen: dict[str, Path] = {}
    scripts: set[str] = set()
    queue = [entry]
    while queue:
        cur = queue.pop()
        key = str(cur.relative_to(BASE))
        if key in seen:
            continue
        seen[key] = cur
        mods, scr = imports_of(cur)
        scripts |= scr
        for m in mods:
            f = local_module_file(m)
            if f and str(f.relative_to(BASE)) not in seen:
                queue.append(f)
    for s in list(scripts):
        f = BASE / s
        if f.exists() and str(f.relative_to(BASE)) not in seen:
            seen[str(f.relative_to(BASE))] = f

    hard, writes = {}, {}
    for rel, p in sorted(seen.items()):
        try:
            txt = p.read_text(encoding="utf-8", errors="replace")
        except Exception:
            continue
        if rel == "data_root.py":   # 唯一獲准保存正式區常數的模組（守門本身需要它）
            continue
        hl = [i + 1 for i, ln in enumerate(txt.splitlines()) if PROD_RE.search(ln)]
        if hl:
            hard[rel] = hl
        w = write_sites(p)
        if w:
            writes[rel] = w

    print(f"呼叫鏈模組：{len(seen)} 支（含 subprocess 腳本 {len(scripts)} 個字串）")
    print(f"硬編正式路徑：{len(hard)} 支檔／{sum(len(v) for v in hard.values())} 行")
    for k, v in hard.items():
        print(f"  {k}: lines {v[:8]}")
    print(f"含寫入動作：{len(writes)} 支檔／{sum(len(v) for v in writes.values())} 處")
    for k, v in list(writes.items())[:25]:
        kinds = {}
        for h in v:
            kinds[h["kind"] + (f":{h['mode']}" if h["mode"] else "")] = kinds.get(
                h["kind"] + (f":{h['mode']}" if h["mode"] else ""), 0) + 1
        print(f"  {k}: {kinds}")

    if "--json" in argv:
        out = argv[argv.index("--json") + 1]
        json.dump({"modules": sorted(seen), "hardcoded": hard, "writes": writes},
                  open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        print(f"→ {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
