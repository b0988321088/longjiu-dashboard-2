#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""prod_tree_hash.py — 全樹 hash 快照／比對（唯讀）

用法：
  python prod_tree_hash.py snapshot <out.json> [--root DIR]
  python prod_tree_hash.py compare  <in.json>  [--root DIR]

--root 未給時：環境變數 LJ_TREE_ROOT > data_root.PROD_ROOT（若可載入）
守門（防靜默空快照）：
  - 根目錄不存在／不是目錄 → rc=2，不寫任何檔案
  - 快照檔案數 < MIN_FILES → rc=2（典型為路徑寫錯、權限不足、被 sandbox 遮蔽）
  - compare 的基準檔為空或檔數 < MIN_FILES → rc=2，不宣稱「零變動」
差異：rc=0 無變動／rc=1 有差異／rc=2 無法判定（fail-closed）
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys

# 2026-12-07 修復：建置產物與執行期快取不是「正式資料」，納入比對會造成 T9 假紅
# （實測差異 846 added 中 _site 370／cache 103，removed 519 中 _tmp_site 247）。
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".archive", ".backup", ".pytest_cache",
             "_site", "_tmp_site", "cache", ".ruff_cache"}
MIN_FILES = 100  # 正式 repo 遠大於此；低於此視為「快照失敗」而非「全刪」
DEFAULT_ROOT = r"C:\Users\bot\Desktop\longjiu_system"


def _resolve_root(cli_root: str | None) -> str:
    if cli_root:
        return os.path.abspath(cli_root)
    env = os.environ.get("LJ_TREE_ROOT")
    if env:
        return os.path.abspath(env)
    try:  # 若同 repo 有 data_root，用它當單一常數來源
        import data_root  # noqa: WPS433

        return str(data_root.PROD_ROOT)
    except Exception:
        return os.path.abspath(DEFAULT_ROOT)


def _check_root(root: str) -> str | None:
    if not os.path.isdir(root):
        return f"根目錄不存在或不是目錄：{root}"
    if not os.access(root, os.R_OK | os.X_OK):
        return f"根目錄不可讀取：{root}"
    return None


def snap(root: str) -> dict:
    rows = {}
    for dp, dn, fn in os.walk(root):
        dn[:] = [d for d in dn if d not in SKIP_DIRS]
        for f in fn:
            p = os.path.join(dp, f)
            try:
                st = os.stat(p)
                with open(p, "rb") as fh:
                    h = hashlib.sha256(fh.read()).hexdigest()[:16]
            except Exception:
                continue
            rel = os.path.relpath(p, root).replace(os.sep, "/")
            rows[rel] = [st.st_size, st.st_mtime_ns, h]
    return rows


def main() -> int:
    ap = argparse.ArgumentParser(description="全樹 hash 快照／比對（fail-closed）")
    ap.add_argument("cmd", choices=["snapshot", "compare"])
    ap.add_argument("path")
    ap.add_argument("--root", default=None, help="根目錄（預設 LJ_TREE_ROOT 或 data_root.PROD_ROOT）")
    a = ap.parse_args()

    root = _resolve_root(a.root)
    err = _check_root(root)
    if err:
        print(f"❌ {err}")
        return 2

    cur = snap(root)
    if len(cur) < MIN_FILES:
        print(f"❌ 快照檔數異常（{len(cur)} < {MIN_FILES}）：疑似路徑錯誤／權限不足／被遮蔽 → 不寫檔、不判定")
        return 2

    if a.cmd == "snapshot":
        out_dir = os.path.dirname(os.path.abspath(a.path))
        if not os.path.isdir(out_dir):
            print(f"❌ 輸出目錄不存在：{out_dir}")
            return 2
        with open(a.path, "w", encoding="utf-8") as fh:
            json.dump(cur, fh, ensure_ascii=False)
        print(f"snapshot: {len(cur)} files -> {a.path}（root={root}）")
        return 0

    if not os.path.isfile(a.path):
        print(f"❌ 基準檔不存在：{a.path}")
        return 2
    with open(a.path, encoding="utf-8") as fh:
        old = json.load(fh)
    if not isinstance(old, dict) or len(old) < MIN_FILES:
        print(f"❌ 基準檔無效（{len(old) if isinstance(old, dict) else type(old)} 筆 < {MIN_FILES}）→ 不宣稱零變動")
        return 2

    added = sorted(set(cur) - set(old))
    removed = sorted(set(old) - set(cur))
    changed = sorted(k for k in set(cur) & set(old) if cur[k][2] != old[k][2])
    mtime_only = sorted(k for k in set(cur) & set(old)
                        if cur[k][2] == old[k][2] and cur[k][1] != old[k][1])
    print(f"files: {len(old)} -> {len(cur)}（root={root}）")
    print(f"added {len(added)} | removed {len(removed)} | content-changed {len(changed)} | mtime-only {len(mtime_only)}")
    for tag, lst in (("ADDED", added), ("REMOVED", removed), ("CHANGED", changed)):
        for k in lst[:20]:
            print(f"  {tag}: {k}")
    return 0 if not (added or removed or changed) else 1


if __name__ == "__main__":
    sys.exit(main())
