#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""check_allowlist_tracked.py — allowlist 完整性硬閘門

背景（2026-12-07 INC-PAGES-DEPLOY-1280322）：
    scripts/pages_allowlist.txt 由「站內引用自動展開」產生，但產生時不檢查該檔是否已入庫。
    market_squeeze_2026-12-07.html 當天 15:10 產出後只留在工作區，allowlist 已列，
    收尾 commit 沒收到該檔 → GitHub Actions 全新 checkout 找不到 → build_pages_site.py
    fail-loud exit 1 → deploy 被 skip → 線上停在舊版。本機組站永遠看不出來（工作區有檔）。

本工具：以「某個 ref 的 tree」為準，逐條驗證 allowlist 內每個檔案都存在於版控。
    預設 ref = HEAD（即準備推送的內容），因此「只在工作區、未入庫」會被判為缺失。

用法：
    python tools/check_allowlist_tracked.py [--ref HEAD] [--allowlist scripts/pages_allowlist.txt]
rc：
    0 = 全部入庫
    1 = 有條目未入庫（禁止推送）
    2 = 環境問題（不在 git repo／allowlist 不存在）
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path


def _git(args: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], capture_output=True, encoding="utf-8", errors="replace")


def main() -> int:
    ap = argparse.ArgumentParser(description="驗證 pages allowlist 每一條都存在於版控")
    ap.add_argument("--ref", default="HEAD", help="以哪個 ref 的 tree 為準（預設 HEAD）")
    ap.add_argument("--allowlist", default="scripts/pages_allowlist.txt")
    ap.add_argument("--quiet", action="store_true")
    a = ap.parse_args()

    if _git(["rev-parse", "--git-dir"]).returncode != 0:
        print("❌ 不在 git repo 內（無法驗證 allowlist）", file=sys.stderr)
        return 2

    shown = _git(["show", f"{a.ref}:{a.allowlist}"])
    if shown.returncode != 0:
        # allowlist 依極端情況：檔案必須存在於版控，否則視為環境問題
        print(f"❌ 讀不到 {a.ref}:{a.allowlist}（allowlist 本身未入庫？）", file=sys.stderr)
        return 2

    entries = [ln.strip() for ln in shown.stdout.splitlines()]
    entries = [e for e in entries if e and not e.startswith("#")]

    tree = _git(["ls-tree", "-r", "--name-only", a.ref])
    if tree.returncode != 0:
        print(f"❌ 讀不到 {a.ref} 的檔案清單", file=sys.stderr)
        return 2
    tracked = set(tree.stdout.splitlines())

    missing = [e for e in entries if e.lstrip("./") not in tracked]

    if missing:
        print(f"⛔ allowlist 有 {len(missing)} 條未入庫（{a.ref}）→ CI 建置會 fail-loud，整個站不會上線：", file=sys.stderr)
        for m in missing:
            print(f"   - {m}", file=sys.stderr)
        print("   處置：git add 該檔並 commit（或由 allowlist 移除該條），再推送。", file=sys.stderr)
        return 1

    if not a.quiet:
        print(f"✅ allowlist 全部入庫：{len(entries)} 條（{a.ref}）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
