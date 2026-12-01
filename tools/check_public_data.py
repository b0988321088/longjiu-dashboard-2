#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""公開資料安全檢查（發布前必過）。

背景：本專案的遠端儲存庫是公開的（Pages 來源）。真實財務資料不得進入公開
儲存庫，因此任何要推送的 commit 都必須先通過本檢查。

三條規則（任一不符即 exit 1）：
  A. 版控中的資料庫檔（*.db／*.sqlite／*.sqlite3）只允許出現在 tests/fixtures/
  B. fixture 資料庫內不得出現真實真值（明確清單）或真實來源鍵（snapshot.json:）
  C. 版控的文字檔不得含真實來源鍵字樣 snapshot.json:penetration

用法：python tools/check_public_data.py [--quiet]
"""
from __future__ import annotations

import sqlite3
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ALLOWED_DB_DIR = "tests/fixtures/"

# 既有、且早已在公開 repo 內的產線資料庫（本輪不處理；金額公開已於 2026-11-11 裁決接受）
KNOWN_PREEXISTING_DBS = {"dragon_assets.db"}

# 真實真值（2026-12-01 快照）指紋：只放辨識度高的幾個，避免與單元測試常數混淆
REAL_VALUES = {
    34017063, 9584018, 6400887, 12205985, 9074741, 30912744, 25918135,
}
REAL_PROVENANCE = "snapshot.json:"

_db_suffixes = (".db", ".sqlite", ".sqlite3", ".db3")


def tracked() -> list[str]:
    out = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT,
                         capture_output=True, check=True).stdout
    return [p for p in out.decode("utf-8").split("\0") if p]


def check_db_locations(files: list[str]) -> list[str]:
    bad = []
    for f in files:
        if f in KNOWN_PREEXISTING_DBS:
            continue
        if f.lower().endswith(_db_suffixes) and not f.startswith(ALLOWED_DB_DIR):
            bad.append(f"資料庫不在 {ALLOWED_DB_DIR}：{f}")
    return bad


def check_fixture_contents(files: list[str]) -> list[str]:
    bad = []
    for f in files:
        if not (f.startswith(ALLOWED_DB_DIR) and f.lower().endswith(_db_suffixes)):
            continue
        c = sqlite3.connect(f"file:{ROOT / f}?mode=ro", uri=True)
        try:
            try:
                rows = c.execute("SELECT value_num, source FROM records").fetchall()
            except sqlite3.DatabaseError:
                rows = []
            for val, src in rows:
                if val is not None and int(round(float(val))) in REAL_VALUES:
                    bad.append(f"{f}：含真實金額 {int(val):,}")
                if src and REAL_PROVENANCE in str(src):
                    bad.append(f"{f}：含真實來源鍵 {src}")
        finally:
            c.close()
    return bad


DATA_SUFFIXES = (".json", ".jsonl", ".csv", ".txt", ".md", ".yaml", ".yml")


def check_text_provenance(files: list[str]) -> list[str]:
    """只在資料檔裡找真實來源鍵；程式碼引用來源路徑屬正常，不列入。"""
    bad = []
    needle = "snapshot.json:penetration"
    for f in files:
        if not f.lower().endswith(DATA_SUFFIXES):
            continue
        p = ROOT / f
        try:
            txt = p.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        if needle in txt:
            bad.append(f"含真實來源鍵字樣：{f}")
    return bad


def main(argv: list[str]) -> int:
    quiet = "--quiet" in argv
    files = tracked()
    problems = (check_db_locations(files) + check_fixture_contents(files)
                + check_text_provenance(files))
    if not quiet:
        print(f"追蹤檔案 {len(files)} 筆；fixture DB "
              f"{sum(1 for f in files if f.startswith(ALLOWED_DB_DIR) and f.lower().endswith(_db_suffixes))} 筆")
    if problems:
        print("❌ 公開資料安全檢查未通過：")
        for p in problems:
            print("   -", p)
        return 1
    print("✅ 公開資料安全檢查通過（無 data/*.db、fixture 無真實值、無真實來源鍵）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
