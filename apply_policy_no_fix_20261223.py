#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""apply_policy_no_fix_20261223.py — 國泰失能保單號更正（使用者 2026-12-23 核准）

公會通報查詢表（列印 115/05/27）與國泰 App 皆為 9136379760；
snapshot 內 protection_cathay_20261222 與 insurance_premium_log 原記 8138375760（繳費通知截圖判讀錯誤）。
本檔只改保單號與註記，不動金額/日期；被保險人欄位保留原文並加註以待核。
"""
import json
from pathlib import Path

SNAP = Path(__file__).resolve().parent / "snapshot.json"
OLD, NEW = "8138375760", "9136379760"
TAG = "2026-12-23 更正：保單號 8138375760→9136379760（依壽險公會通報查詢表 115/05/27＋國泰App；使用者核准）"


def main() -> int:
    snap = json.loads(SNAP.read_text(encoding="utf-8"))
    n = 0

    pc = snap.get("protection_cathay_20261222", {})
    if pc.get("保單號碼") == OLD:
        pc["保單號碼"] = NEW
        pc["保單號碼更正"] = TAG
        pc.setdefault("被保險人註記",
                      "繳費通知截圖判讀為『梁＊萱』，公會通報表列被保險人＝梁世賓（不一致，待國泰 App 再確認）")
        n += 1

    for e in snap.get("insurance_premium_log", []):
        if e.get("policy") == OLD:
            e["policy"] = NEW
            e["note"] = (e.get("note") or "") + "｜" + TAG
            n += 1

    if not n:
        print("⚠️ 找不到需更正的欄位（可能已更正）")
        return 1
    SNAP.write_text(json.dumps(snap, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"✅ 已更正 {n} 處保單號 {OLD} → {NEW}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
