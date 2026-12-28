#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""2026-12-28 質押池 R4 資料健康同步：來源追溯層跟上 12/28 真值（淨值日 12/23–12/24）。

真值（2026-12-28 國泰 App「基金」頁截圖 14:33）：
  參考現值 11,590,044（本金 12,000,000／不含息報酬 −409,956／−3.42%）
  富達全球動能多元 B 股-C 月配息 5,663,339（淨值日 12/24）／
  貝萊德智慧數據收益成長 B11 4,953,130（12/23）／聯博全球多元收益 AD 973,575（12/24）
作法：只更新 _provenance（截圖日／淨值日），金額交 sot_targets.sync_pledge_pool_block
由 funds_cathay_breakdown 派生（禁手寫池值）。
"""
import json
from pathlib import Path

BASE = Path(__file__).resolve().parent
SNAP = BASE / "snapshot.json"

snap = json.loads(SNAP.read_text(encoding="utf-8"))
cp = dict(snap["cathay_pledge_0911"])
tr = dict(cp.get("擔保池_來源追溯") or {})
tr["_provenance"] = {
    "截圖日": "2026-12-28",
    "淨值日": "2026-12-24",
    "來源": "國泰 App「基金」頁",
    "說明": ("2026-12-28 截圖（參考現值 11,590,044＝富達 5,663,339／貝萊德 B11 4,953,130／"
             "聯博 973,575，淨值日 12/23–12/24；三檔合計＝表頭 ✓）。"
             "金額由 funds_cathay_breakdown 派生，本區塊只保留來源與淨值日。"),
}
cp["擔保池_來源追溯"] = tr
snap["cathay_pledge_0911"] = cp

from sot_targets import sync_pledge_pool_block, pledge_data_health
snap = sync_pledge_pool_block(snap)

with open(SNAP, "w", encoding="utf-8", newline="\n") as f:
    f.write(json.dumps(snap, ensure_ascii=False, indent=1))

print("✅ 擔保池.合計 =", snap["cathay_pledge_0911"]["擔保池"]["合計"])
print("✅ 擔保池.資料日 =", snap["cathay_pledge_0911"]["擔保池"]["資料日"])
print("✅ 來源追溯 Σ =", snap["cathay_pledge_0911"]["擔保池_來源追溯"]["_合計"]["金額"])
print("✅ R4 健康檢查問題清單 =", pledge_data_health(snap))
