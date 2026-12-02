#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""prod_tree_hash.py — 正式區全樹 hash 快照／比對（唯讀）

用法：
  python prod_tree_hash.py snapshot <out.json>
  python prod_tree_hash.py compare  <in.json>
回傳：compare 有差異 → rc=1 並列出差異檔（不含 .git 等）
"""
import hashlib
import json
import os
import sys

ROOT = r"C:\Users\bot\Desktop\longjiu_system"
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".archive", ".backup", ".pytest_cache"}


def snap():
    rows = {}
    for dp, dn, fn in os.walk(ROOT):
        dn[:] = [d for d in dn if d not in SKIP_DIRS]
        for f in fn:
            p = os.path.join(dp, f)
            try:
                st = os.stat(p)
                h = hashlib.sha256(open(p, "rb").read()).hexdigest()[:16]
            except Exception:
                continue
            rel = os.path.relpath(p, ROOT).replace(os.sep, "/")
            rows[rel] = [st.st_size, st.st_mtime_ns, h]
    return rows


def main(argv):
    if len(argv) < 3:
        print("usage: prod_tree_hash.py snapshot|compare <file>")
        return 2
    cmd, path = argv[1], argv[2]
    cur = snap()
    if cmd == "snapshot":
        json.dump(cur, open(path, "w", encoding="utf-8"), ensure_ascii=False)
        print(f"snapshot: {len(cur)} files -> {path}")
        return 0
    old = json.load(open(path, encoding="utf-8"))
    added = sorted(set(cur) - set(old))
    removed = sorted(set(old) - set(cur))
    changed = sorted(k for k in set(cur) & set(old) if cur[k][2] != old[k][2])
    mtime_only = sorted(k for k in set(cur) & set(old)
                        if cur[k][2] == old[k][2] and cur[k][1] != old[k][1])
    print(f"files: {len(old)} -> {len(cur)}")
    print(f"added {len(added)} | removed {len(removed)} | content-changed {len(changed)} | mtime-only {len(mtime_only)}")
    for tag, lst in (("ADDED", added), ("REMOVED", removed), ("CHANGED", changed)):
        for k in lst[:20]:
            print(f"  {tag}: {k}")
    return 0 if not (added or removed or changed) else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
