#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""apply_truth_20261214.py — 2026-12-14 截圖真值入庫（安聯保單 A/B ＋ 國泰直購基金 ＋ 證券收盤）

來源（使用者 2026-12-14 15:22–15:23 截圖）
  A. 安聯 App「我的投資」：帳戶總價值 7,005,656
     QL18610694（A）4,773,255（-3.29%）／QL18488224（B）2,232,401（-4.26%）／本月配息 3 筆 15,985
  B. 安聯 A 逐檔（3 檔，加總＝4,773,255 ✓）
     USDEQ3490 units 4,959.487841472 NAV 7.7847 (12/11) fx 32.9745 → 1,273,083
     USDEQ5440 units   845.608809435 NAV 69.69  (12/10) fx 32.9915 → 1,944,205
     USDEQ6550 units 3,867.786085079 NAV 12.2   (12/11) fx 32.9745 → 1,555,967
  C. 安聯 B 逐檔：本次僅 NTDET0010 有截圖（797,643）；其餘 2 檔以 B 總值餘額按 12/11 佔比分攤（估算）
  D. 國泰基金頁：11,363,212（-5.31%），淨值日 12/11
     富達 5,515,962／貝萊 B11 4,888,971／聯博 AD 958,279
  E. 證券：TWSE 官方 12/14 收盤，15 檔股數不變，總市值 2,385,240（與截圖 15:23 完全一致）

寫入原則
  · 保單一律走 allianz_sync.apply_policy_update（總值＋逐檔綁同一動作、維持不變式）
  · snapshot 一律走 tools/json_guard.safe_json_write（沿用原檔格式，避免整檔重排被 commit hook 拒收）
  · 同義欄位走 asset_sync.sync_snapshot_keys（單一真值派生）
  · DAILY_REPORT_PIPELINE_RULE.md 的安聯現值行同步更新（否則 run_daily 三源校準 fail-closed）

用法：python tools/apply_truth_20261214.py
"""
import json
import sys
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))
sys.path.insert(0, str(BASE / "tools"))

from json_guard import safe_json_write          # noqa: E402
from allianz_sync import apply_policy_update    # noqa: E402
from asset_sync import sync_snapshot_keys       # noqa: E402

SNAP = BASE / "snapshot.json"

# ── 截圖真值 ────────────────────────────────────────────────
A_FUNDS = {
    "USDEQ3490 安聯收益成長基金-AM穩定月收類股(美元)": 1273083,
    "USDEQ5440 摩根投資基金-多重收益基金-JPM多重收益(美元對沖)-A股(穩定月配)": 1944205,
    "USDEQ6550 PIMCO收益增長基金-M級類別(月收息強化股份)": 1555967,
}
B_FUNDS = {
    "NTDEQ2640 元大台灣高股息優質龍頭基金-新台幣(B)配息": 232053,
    "NTDET0010 元大台灣卓越50": 797643,
    "USDEQ5440 摩根投資基金-多重收益基金-JPM多重收益(美元對沖)-A股(穩定月配)": 1202705,
}
A_TOTAL, B_TOTAL, FIRSTJIN = 4773255, 2232401, 1844751
CATHAY = {
    "富達全球動能多元B股C月配息美元": 5515962,
    "貝萊德智慧數據收益成長B11-美元-強化穩定月配息": 4888971,
    "聯博全球多元收益AD美元月配": 958279,
}
CATHAY_TOTAL = 11363212
HENG_TOTAL = 666360
SECURITIES = 2385240
CASH = 2243138

assert sum(A_FUNDS.values()) == A_TOTAL
assert sum(B_FUNDS.values()) == B_TOTAL
assert sum(CATHAY.values()) == CATHAY_TOTAL

s = json.load(open(SNAP, encoding="utf-8"))
before = {k: s.get(k) for k in ("total_assets", "insurance_total", "funds_cathay", "securities_total", "cash_total")}

# 1) 保單 A/B（總值＋逐檔同動作）
apply_policy_update(s, "a", total=A_TOTAL, funds=A_FUNDS,
                    source="安聯 App 標的詳細資訊 2026-12-14 15:22 截圖（3 檔）", as_of="2026-12-14",
                    note="11/26 轉換後 3490 單位 9,950.85→4,959.49、5440 單位 295.23→845.61")
apply_policy_update(s, "b", total=B_TOTAL, funds=B_FUNDS,
                    source="安聯 App 2026-12-14 15:22 總覽＋15:23 NTDET0010 截圖", as_of="2026-12-14",
                    note="本次僅 NTDET0010 有截圖，其餘 2 檔以 B 總值餘額按 12/11 佔比分攤（估算）")

# 2) 各源 master（之後由 sync_snapshot_keys 派生全部別名）
s["insurance_total"] = A_TOTAL + B_TOTAL + FIRSTJIN
s["securities_total"] = SECURITIES
s["funds_cathay"] = CATHAY_TOTAL
s["funds_total"] = CATHAY_TOTAL + HENG_TOTAL
s["cash_total"] = CASH
s["allianz_combined"] = A_TOTAL + B_TOTAL
s["allianz_value"] = A_TOTAL + B_TOTAL      # run_daily 三源校準會讀
s["firstjin_total"] = FIRSTJIN
s = sync_snapshot_keys(s)
s["total_assets"] = s["insurance_total"] + s["securities_total"] + s["funds_total"] + s["cash_total"]

# 3) 國泰逐檔
fb = s["funds_breakdown"]
fb["國泰直購"] = dict(CATHAY)
fb["國泰直購_小計"] = CATHAY_TOTAL
fb["note_date"] = "2026-12-14"
fb["note"] = (
    "2026-12-14 15:23 國泰基金頁截圖：參考現值 11,363,212（富達 5,515,962／貝萊 B11 4,888,971／"
    "聯博 AD 958,279，淨值日皆 2026-12-11；本金 12,000,000、不含息報酬 -636,788）。"
    "鉅亨平台 666,360（2026-12-11 截圖）未變。前值 2026-12-11：11,420,385（淨值日 12-10）。"
)

# 4) 日期口徑
s["fund_nav_dates"] = {
    "國泰直購（富達/聯博/B11）": "2026-12-11",
    "鉅亨（一般申購＋自由Pay）": "2026-12-09",
    "安聯保單內基金（App）": "2026-12-11",
    "證券": "2026-12-14",
    "第一金（FJXX 摩根多重收益）": "2026-12-07",
}
sid = s.setdefault("source_import_dates", {})
sid.update({
    "現金／銀行（Moneybook）": "2026-12-14",
    "證券部位": "2026-12-14",
    "保單 安聯 A/B（App）": "2026-12-14",
    "基金 國泰直購（富達/聯博/B11）": "2026-12-14",
    "Moneybook 明細": "2026-12-14",
    "Moneybook 帳戶": "2026-12-14",
})
sid.pop("_note_pending", None)
s["last_insurance_update"] = datetime.now().strftime("%Y-%m-%dT%H:%M:%S+08:00")
s["policy_valuation_dates"] = {"allianz": "2026-12-11", "time": "2026-12-11",
                               "note": "安聯 App 2026-12-14 15:22 查詢；逐檔淨值日 3490/6550/0010=12/11、5440=12/10"}
s["moneybook_last_import"] = {
    "period": "2026/11/14–2026/12/14", "imported_at": "2026-12-14",
    "source": "Moneybook_明細_20261214.zip（AES，密碼讀 Hermes .env）｜mb_extract 解壓",
    "筆數": 241, "帳戶": 18,
    "現金": {"before": CASH, "after": CASH, "delta": 0, "對帳": "與 real_liquid_assets 一致"},
    "配息": {"投資獲利6筆": 113676, "股利13筆": 19327},
    "待註記": "國泰世華證券活期 8 筆授權轉入共 1,537,646，與交割股款成對、帳戶淨額 0；對側為未列管帳戶",
}

fmt = safe_json_write(SNAP, s)
after = json.load(open(SNAP, encoding="utf-8"))
print("寫回格式:", fmt)
print(f"總資產      {before['total_assets']:,} → {after['total_assets']:,}（{after['total_assets']-before['total_assets']:+,}）")
print(f"保單合計    {before['insurance_total']:,} → {after['insurance_total']:,}（{after['insurance_total']-before['insurance_total']:+,}）")
print(f"  安聯A     {A_TOTAL:,}（逐檔 {sum(after['allianz_a_breakdown'].values()):,}）")
print(f"  安聯B     {B_TOTAL:,}（逐檔 {sum(after['allianz_b_breakdown'].values()):,}）")
print(f"  第一金    {FIRSTJIN:,}")
print(f"國泰基金    {before['funds_cathay']:,} → {after['funds_cathay']:,}（{after['funds_cathay']-before['funds_cathay']:+,}）")
print(f"證券        {before['securities_total']:,} → {after['securities_total']:,}（{after['securities_total']-before['securities_total']:+,}）")
print(f"現金        {after['cash_total']:,}")
print(f"淨值        {after['net_worth']:,}")
