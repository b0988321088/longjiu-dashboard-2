#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""2026-12-11 P1 修復：質押池值三份真值收斂為單一來源（逐檔 funds_cathay_breakdown）。

病灶：同一份 snapshot 有 3 份池值
  ① funds_cathay / funds_cathay_breakdown = 11,420,385（12/10 淨值日，12/11 13:10 截圖）← 真值
  ② cathay_pledge_0911.擔保池.合計        = 11,541,133（手寫，停 12/09）→ LTV 51.12 vs 51.66
  ③ cathay_pledge_0911.擔保池_來源追溯     = 11,541,133（停 12/09）→ R4 判 Σ成分≠池 → 買進 SUSPENDED

本腳本只做兩件事：
  1) 建立 _provenance（截圖日/淨值日/來源），讓 擔保池 與 來源追溯 之後由
     sot_targets.sync_pledge_pool_block 派生，不再手寫金額。
  2) 修正 fund_nav_dates.國泰直購 → 2026-12-10（12/11 13:10 截圖顯示淨值日 12/10）。
"""
import json
from pathlib import Path

BASE = Path(__file__).resolve().parent
SNAP = BASE / "snapshot.json"

snap = json.loads(SNAP.read_text(encoding="utf-8"))
cp = dict(snap["cathay_pledge_0911"])
tr = dict(cp.get("擔保池_來源追溯") or {})
tr["_provenance"] = {
    "截圖日": "2026-12-11",
    "淨值日": "2026-12-10",
    "來源": "國泰 App「基金」庫存頁",
    "說明": ("2026-12-11 13:10–13:13 截圖（平台層真值：國泰直購 11,420,385、"
             "富達 5,516,482／貝萊德 B11 4,947,121／聯博 AD 956,782，淨值日 2026-12-10）。"
             "金額一律由 funds_cathay_breakdown 派生，本區塊只保留來源與淨值日。"),
}
cp["擔保池_來源追溯"] = tr
snap["cathay_pledge_0911"] = cp

fnd = dict(snap.get("fund_nav_dates") or {})
for k in list(fnd):
    if "國泰" in k:
        fnd[k] = "2026-12-10"
snap["fund_nav_dates"] = fnd

SNAP.write_text(json.dumps(snap, ensure_ascii=False, indent=1), encoding="utf-8")
print("✅ 已寫入 _provenance（截圖日 2026-12-11／淨值日 2026-12-10）")
print("✅ fund_nav_dates.國泰直購 → 2026-12-10")
