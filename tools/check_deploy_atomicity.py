#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""check_deploy_atomicity.py — 部署前置檢查（唯讀，不寫任何檔案）

2026-12-02 A 線要求：data_root.py 必須與 run_daily.py 同批、同目錄部署。
缺檔時 run_daily 會在 import 階段失敗（fail-closed，不會寫錯地方，但當日產線會停）。

用法：
  python tools/check_deploy_atomicity.py --target C:/Users/bot/Desktop/longjiu_system
回傳 0=可部署；1=缺檔或 hash 不符（列出原因）
"""
from __future__ import annotations

import argparse
import hashlib
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent

# 同批部署清單（缺一不可）：相對路徑 → 是否必須
REQUIRED = [
    ("data_root.py", True),
    ("run_daily.py", True),
    ("update_all.py", True),
    ("risk_factor_penetration.py", True),
    ("notion_bridge.py", True),
]

def sha(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()

def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--target", required=True, help="部署目標目錄")
    ap.add_argument("--compare-src", default=str(HERE), help="來源目錄（預設本 repo）")
    a = ap.parse_args()

    tgt = Path(a.target).resolve()
    src = Path(a.compare_src).resolve()
    if not tgt.is_dir():
        print(f"❌ 目標目錄不存在：{tgt}")
        return 1

    bad = []
    for rel, must in REQUIRED:
        t = tgt / rel
        s = src / rel
        if not t.exists():
            bad.append(f"缺檔：{rel}")
            continue
        if s.exists() and sha(s) != sha(t):
            bad.append(f"hash 不符：{rel}（來源與目標不同版本）")

    drift = sha(tgt / "data_root.py") if (tgt / "data_root.py").exists() else None
    print(f"目標：{tgt}")
    print(f"五檔檢查：{'✅ 全部就緒' if not bad else '❌ ' + str(len(bad)) + ' 項異常'}")
    for b in bad:
        print("  -", b)
    if drift:
        print(f"data_root.py sha256：{drift}")
    return 0 if not bad else 1

if __name__ == "__main__":
    sys.exit(main())
