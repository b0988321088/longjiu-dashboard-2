#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""2026-12-28 安聯 A/B 保單真值寫入（走 allianz_sync 單一入口，總值＋逐檔一起給）。

截圖（2026-12-28 13:33 安聯 App「我的投資」）：
  A QL18610694 4,847,108（−1.62%）：
    安聯收益成長 1,291,202／JPM 多重收益 1,961,524／PIMCO 收益增長 1,594,382
  B QL18488224 2,272,185（−12.74%）：
    元大高股息龍頭 217,924／元大台灣卓越50 826,126／JPM 多重收益 1,228,135
  本月累積配息／撥回 52,464
"""
from __future__ import annotations

import json
from pathlib import Path

from allianz_sync import apply_policy_update

BASE = Path(__file__).resolve().parent
SNAP = BASE / "snapshot.json"
snap = json.loads(SNAP.read_text(encoding="utf-8"))

FA = {
    "USDEQ3490 安聯收益成長基金-AM穩定月收類股(美元)": 1291202,
    "USDEQ5440 摩根投資基金-多重收益基金-JPM多重收益(美元對沖)-A股(穩定月配)": 1961524,
    "USDEQ6550 PIMCO收益增長基金-M級別(月收息強化股份)": 1594382,
}
FB = {
    "NTDEQ2640 元大台灣高股息優質龍頭基金-新台幣(B)配息": 217924,
    "NTDET0010 元大台灣卓越50": 826126,
    "USDEQ5440 摩根投資基金-多重收益基金-JPM多重收益(美元對沖)-A股(穩定月配)": 1228135,
}
SRC = "安聯 App 截圖 2026-12-28 13:33（使用者提供，我的投資明細頁）"

r1 = apply_policy_update(snap, "a", total=4847108, funds=FA, source=SRC, as_of="2026-12-28",
                         note="A 三檔截圖齊全，逐檔加總＝表頭 ✓")
r2 = apply_policy_update(snap, "b", total=2272185, funds=FB, source=SRC, as_of="2026-12-28",
                         note="B 三檔截圖齊全，逐檔加總＝表頭 ✓")
snap["insurance_breakdown"]["note"] = (
    "2026-12-28 截圖：安聯 A 4,847,108／B 2,272,185（合計 7,119,293；本月累積配息撥回 52,464）；"
    "第一金人壽沿用 12/22 帳戶價值 1,849,466（本次無新截圖）。逐檔加總＝表頭 ✓")
snap["insurance_breakdown"]["allianz_note_20261228"] = (
    "2026-12-28 13:33 安聯 App：A 3 檔＝1,291,202＋1,961,524＋1,594,382＝4,847,108 ✓；"
    "B 3 檔＝217,924＋826,126＋1,228,135＝2,272,185 ✓；A 報酬 −1.62%／B −12.74%。")
FIRSTJIN = snap.get("firstjin_total", 1849466)
INS_T = 4847108 + 2272185 + FIRSTJIN
for k in ("insurance_total", "insurance_current_value", "insurance"):
    snap[k] = INS_T
snap["insurance_market_value"] = float(INS_T)
snap["last_insurance_update"] = "2026-12-28T13:33:00+08:00"
snap["last_updated"] = "2026-12-28"
snap["total_assets"] = float(snap["insurance_total"] + snap["securities_total"]
                             + snap["funds_total"] + snap["cash_total"])
snap["net_worth"] = round(snap["total_assets"] - snap["total_liabilities"], 0)
snap["source_import_dates"]["保單 安聯 A/B（App）"] = "2026-12-28"

with open(SNAP, "w", encoding="utf-8", newline="\n") as f:
    f.write(json.dumps(snap, ensure_ascii=False, indent=1))

print("✅ A/B 寫入：", r1, r2)
print(f"✅ 保單總值 {INS_T:,}（安聯 7,119,293＋第一金 {FIRSTJIN:,}）｜總資產 {snap['total_assets']:,.0f}")
