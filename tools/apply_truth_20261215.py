#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""apply_truth_20261215.py — 2026-12-15 截圖＋CSV 真值入庫

來源（使用者 2026-12-15）
  A. 安聯 App「我的投資」15:41：帳戶總價值 6,978,810
     QL18610694（A）4,754,307（-3.67%）／QL18488224（B）2,224,503（-14.57%）／本月配息 3 筆 15,985
     A：3490 1,283,520｜5440 1,922,012｜6550 1,548,775（合計 4,754,307 ✓）
     B：2640 215,181｜0010 805,926｜5440 1,203,396（合計 2,224,503 ✓）
  B. 國泰基金頁「總庫存損益」報價日 2026-12-14（截圖）
     富達 5,477,911｜貝萊 B11 4,892,608｜聯博 AD 955,753 → 11,326,272
     本金 12,000,000、不含息 -673,728（-5.61%）、配息 350,006、含息 -2.70%
  C. 鉅亨：帳戶總覽（台幣市值 631,505）＋一般申購 CSV（20 檔，淨值日 12/14）
     ＋自由Pay 專頁（3 檔，淨值日 12/14：A05143 91,460／A09012 65,651／A49038 180,430＝337,541）
     一般申購小計＝差額法 631,505 − 337,541 ＝ 293,964；
     台新美日台半導體（日圓列）＝差額法 293,964 − 其餘 19 檔 198,122 ＝ 95,842
  D. 證券：TWSE 官方 12/15 收盤（apply_securities_close.py 已寫，2,333,490）
  E. Moneybook ZIP 20261215（2026/11/15–12/15）：帳戶 CSV 現金 2,217,662、信用卡 28,212

用法：python tools/apply_truth_20261215.py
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
from asset_sync import sync_snapshot_keys, rebuild_liabilities  # noqa: E402

SNAP = BASE / "snapshot.json"

# ── 截圖真值（安聯 12-15 15:41）─────────────────────────────
A_FUNDS = {
    "USDEQ3490 安聯收益成長基金-AM穩定月收類股(美元)": 1283520,
    "USDEQ5440 摩根投資基金-多重收益基金-JPM多重收益(美元對沖)-A股(穩定月配)": 1922012,
    "USDEQ6550 PIMCO收益增長基金-M級別(月收息強化股份)": 1548775,
}
B_FUNDS = {
    "NTDEQ2640 元大台灣高股息優質龍頭基金-新台幣(B)配息": 215181,
    "NTDET0010 元大台灣卓越50": 805926,
    "USDEQ5440 摩根投資基金-多重收益基金-JPM多重收益(美元對沖)-A股(穩定月配)": 1203396,
}
A_TOTAL, B_TOTAL, FIRSTJIN = 4754307, 2224503, 1844751

# 國泰直購（12-14 淨值）
CATHAY = {
    "富達全球動能多元B股C月配息美元": 5477911,
    "貝萊德智慧數據收益成長B11-美元-強化穩定月配息": 4892608,
    "聯博全球多元收益AD美元月配": 955753,
}
CATHAY_TOTAL = 11326272

# 鉅亨 一般申購（12-14 淨值，CSV 20 檔；台新日圓列差額法）
GEN = {
    "元大台灣卓越50ETF(0050)連結基金-台幣B配息": 39487,
    "台中銀台灣優息基金-B配息台幣": 38499,
    "安聯台灣科技基金": 2095,
    "安聯AI收益成長多重資產基金-B(月配)美元": 5828,
    "國泰台灣高股息基金B": 5767,
    "路博邁台灣5G股票基金T月配級別(台幣)": 64209,
    "聯博-全球多元收益基金AD月配美元": 2860,
    "聯博-美國成長基金AP總報酬月配美元": 2731,
    "摩根基金-JPM多重收益美元對沖A穩定月配": 2890,
    "貝萊德世界黃金A2美元": 2896,
    "貝萊德全球股票收益A6美元穩定配息": 2930,
    "貝萊德世界科技A10美元總報酬穩定配息": 3517,
    "貝萊德世界能源A10美元總報酬穩定配息": 5163,
    "貝萊德世界健康科學A10美元總報酬穩定配息": 5094,
    "貝萊德世界黃金A10美元總報酬穩定配息": 2299,
    "貝萊德全球智慧數據股票入息A11美元強化穩定配息": 2891,
    "富達全球動能多元基金A股C月配美元": 2752,
    "安聯收益成長AMg7月收總收益美元": 3254,
    "M&G入息基金A(美元避險月配)F": 2960,
    "台新美日台半導體基金A-日圓": 95842,
}
GEN_TOTAL = 293964
FREEPAY = {
    "A05143 元大台灣卓越50ETF(0050)連結基金-台幣A不配息": 91460,
    "A09012 統一奔騰基金": 65651,
    "A49038 路博邁台灣5G股票基金T累積級別(台幣)": 180430,
}
FREEPAY_TOTAL = 337541
HENG_TOTAL = 631505
SECURITIES = 2333490
CASH = 2217662
CREDIT_CARD = {
    "玉山銀行 Unicard－正卡": -12928,
    "台北富邦 信用卡": -356,
    "永豐銀行 信用卡": -2384,
    "台新銀行 Richart卡(原@GoGo悠遊御璽)": -5254,
    "國泰世華 CUBE御璽卡Visa": -7290,
}

assert sum(A_FUNDS.values()) == A_TOTAL
assert sum(B_FUNDS.values()) == B_TOTAL
assert sum(CATHAY.values()) == CATHAY_TOTAL
assert sum(GEN.values()) == GEN_TOTAL, sum(GEN.values())
assert sum(FREEPAY.values()) == FREEPAY_TOTAL
assert FREEPAY_TOTAL + GEN_TOTAL == HENG_TOTAL

s = json.load(open(SNAP, encoding="utf-8"))
before = {k: s.get(k) for k in ("total_assets", "insurance_total", "funds_cathay", "securities_total", "cash_total")}

# 1) 保單 A/B（總值＋逐檔同動作）
apply_policy_update(s, "a", total=A_TOTAL, funds=A_FUNDS,
                    source="安聯 App 標的詳細資訊 2026-12-15 15:41 截圖（3 檔）", as_of="2026-12-15",
                    note="總覽 -3.67%")
apply_policy_update(s, "b", total=B_TOTAL, funds=B_FUNDS,
                    source="安聯 App 標的詳細資訊 2026-12-15 15:41 截圖（3 檔）", as_of="2026-12-15",
                    note="總覽 -14.57%")

# 2) 各源 master
s["insurance_total"] = A_TOTAL + B_TOTAL + FIRSTJIN
s["securities_total"] = SECURITIES
s["funds_cathay"] = CATHAY_TOTAL
s["funds_total"] = CATHAY_TOTAL + HENG_TOTAL
s["cash_total"] = CASH
s["allianz_combined"] = A_TOTAL + B_TOTAL
s["allianz_value"] = A_TOTAL + B_TOTAL      # run_daily 三源校準會讀
s["firstjin_total"] = FIRSTJIN

# 3) 現金明細／信用卡（Moneybook 帳戶 CSV 12-15）
cd = dict(s.get("cash_detail") or {})
cd["民權活儲存款-證券"] = 1997
s["cash_detail"] = cd
assert sum(cd.values()) == CASH, (sum(cd.values()), CASH)
s["credit_card"] = dict(CREDIT_CARD)
s = rebuild_liabilities(s)
s = sync_snapshot_keys(s)
s["liabilities_total"] = s["total_liabilities"]
s["total_assets"] = s["insurance_total"] + s["securities_total"] + s["funds_total"] + s["cash_total"]

# 4) 基金 breakdown（國泰＋鉅亨）
fb = s["funds_breakdown"]
fb["國泰直購"] = dict(CATHAY)
fb["國泰直購_小計"] = CATHAY_TOTAL
fb["一般申購"] = dict(GEN)
fb["一般申購_平台小計"] = GEN_TOTAL
fb["自由Pay"] = dict(FREEPAY)
fb["自由Pay_小計"] = FREEPAY_TOTAL
fb["平台小計"] = HENG_TOTAL
fb["鉅亨平台合計"] = HENG_TOTAL
fb["note_date"] = "2026-12-15"
fb["note"] = (
    "2026-12-15 截圖（淨值日皆 2026-12-14）：國泰直購 11,326,272（富達 5,477,911／貝萊 B11 4,892,608／"
    "聯博 AD 955,753；本金 12,000,000、不含息 -673,728、已配息 350,006、含息 -2.70%）。"
    "鉅亨平台總覽 631,505＝一般申購 293,964（CSV 20 檔）＋自由Pay 337,541（專頁 3 檔）。"
    "前值（12-14）：國泰 11,363,212（淨值日 12-11）／鉅亨 666,360（12-11 截圖）。"
)
s["funds_heng"] = HENG_TOTAL
s["funds_heng_total_20261215"] = HENG_TOTAL
s["funds_heng_total_20261215_note"] = (
    "2026-12-15 帳戶總覽截圖（淨值日 12-14）：台幣市值 631,505／約當成本 570,603／損益 +60,902（+10.67%）／"
    "已配息 23,078（含稅後 +14.72%）。一般申購 293,964＋自由Pay 337,541。"
)
s["fund_general"] = GEN_TOTAL
s["fund_freepay"] = FREEPAY_TOTAL
s["funds_stale_notice"] = (
    "2026-12-15：一般申購逐檔 293,964（CSV 20 檔）＋自由Pay 逐檔 337,541（專頁截圖）＝631,505＝平台總覽權威值"
    "（逐檔與權威值差 0）。台新美日台半導體日圓列以差額法 95,842（平台總額 − 其餘 19 檔）。"
)

# fund_holdings 逐檔值同步
_newv = {"A05144": 39487, "A17030": 38499, "A36004": 2095, "A36135": 5828, "A37170": 5767,
         "A47219": 95842, "A49015": 64209, "B03629": 2860, "B03870": 2731, "B08291": 2890,
         "B09006": 2896, "B09261": 2930, "B09460": 3517, "B09461": 5163, "B09462": 5094,
         "B09463": 2299, "B09557": 2891, "B14445": 2752, "B20186": 3254, "B31138": 2960,
         "A05143": 91460, "A09012": 65651, "A49038": 180430}
for h in s.get("fund_holdings", []):
    if h.get("code") in _newv:
        h["value"] = _newv[h["code"]]
        h["market_value"] = _newv[h["code"]]

# 5) 單位數／淨值細節
s["funds_units_detail"] = {
    "國泰直購": {
        "富達全球動能多元B股C月配息美元": {"代號": "0002B021", "單位數": 15744.5, "淨值USD": 10.54, "淨值日": "2026-12-14", "現值": 5477911},
        "貝萊德智慧數據收益成長B11-美元-強化穩定月配息": {"代號": "0040B024", "單位數": 15503.76, "淨值USD": 9.56, "淨值日": "2026-12-14", "現值": 4892608},
        "聯博全球多元收益AD美元月配": {"代號": "00120135", "單位數": 3386.37, "淨值USD": 8.55, "淨值日": "2026-12-14", "現值": 955753},
    },
    "自由Pay": {
        "A05143": {"單位數": 1715.3, "淨值": 53.32, "淨值日": "2026-12-14", "現值": 91460},
        "A09012": {"單位數": 125.54, "淨值": 522.95, "淨值日": "2026-12-14", "現值": 65651},
        "A49038": {"單位數": 2639.8, "淨值": 68.35, "淨值日": "2026-12-14", "現值": 180430},
    },
    "as_of": "2026-12-14",
    "note": "2026-12-10 起記錄單位數（供歸因拆解市場/申贖）；來源：國泰 App 庫存頁＋鉅亨自由PAY 明細",
}
s["funds_cathay_detail_20261215"] = {
    "富達全球動能多元B股C月配息美元": {"代號": "0002B021", "單位數": 15744.5, "淨值USD": 10.54, "淨值日": "2026-12-14",
                                  "本金": 6000000, "現值": 5477911, "配息累計": 194448, "不含息_pct": -8.70, "含息_pct": -5.46, "含息_twd": -327641},
    "貝萊德智慧數據收益成長B11-美元-強化穩定月配息": {"代號": "0040B024", "單位數": 15503.76, "淨值USD": 9.56, "淨值日": "2026-12-14",
                                          "本金": 5000000, "現值": 4892608, "配息累計": 127980, "不含息_pct": -2.15, "含息_pct": 0.41, "含息_twd": 20588},
    "聯博全球多元收益AD美元月配": {"代號": "00120135", "單位數": 3386.37, "淨值USD": 8.55, "淨值日": "2026-12-14",
                             "本金": 1000000, "現值": 955753, "配息累計": 27578, "不含息_pct": -4.42, "含息_pct": -1.67, "含息_twd": -16669},
}

# 6) 日期口徑
s["fund_nav_dates"] = {
    "國泰直購（富達/聯博/B11）": "2026-12-14",
    "鉅亨（一般申購＋自由Pay）": "2026-12-14",
    "安聯保單內基金（App）": "2026-12-15",
    "證券": "2026-12-15",
    "第一金（FJXX 摩根多重收益）": "2026-12-07",
}
s["funds_asof"] = "2026-12-15 截圖：鉅亨＋國泰淨值日 12-14；安聯 App 12-15 15:41；證券 12-15 收盤"
sid = s.setdefault("source_import_dates", {})
sid.update({
    "現金／銀行（Moneybook）": "2026-12-15",
    "證券部位": "2026-12-15",
    "保單 安聯 A/B（App）": "2026-12-15",
    "基金 國泰直購（富達/聯博/B11）": "2026-12-15",
    "基金 鉅亨（一般申購＋自由Pay）": "2026-12-15",
    "Moneybook 明細": "2026-12-15",
    "Moneybook 帳戶": "2026-12-15",
})
sid.pop("_note_pending", None)
s["last_insurance_update"] = datetime.now().strftime("%Y-%m-%dT%H:%M:%S+08:00")
s["policy_valuation_dates"] = {"allianz": "2026-12-15", "time": "2026-12-15",
                               "note": "安聯 App 2026-12-15 15:41 查詢（總覽 6,978,810；本月配息 3 筆 15,985）"}
s["moneybook_last_import"] = {
    "period": "2026/11/15–2026/12/15", "imported_at": "2026-12-15",
    "source": "Moneybook_明細_20261215.zip（AES，密碼讀 Hermes .env）｜mb_extract 解壓",
    "筆數": 257, "帳戶": 45,
    "現金": {"before": 2243138, "after": CASH, "delta": CASH - 2243138,
            "對帳": "差額＝台新民權 009816 定期定額交割 25,476（12/11 加碼 2,000 股 @12.72 已於當日入 holdings 20,000 股）"},
    "配息": {"投資獲利6筆": 113676, "股利13筆": 19327},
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
print(f"基金合計    {after['funds_total']:,}（鉅亨 {HENG_TOTAL:,}）")
print(f"證券        {before['securities_total']:,} → {after['securities_total']:,}（{after['securities_total']-before['securities_total']:+,}）")
print(f"現金        {before['cash_total']:,} → {after['cash_total']:,}（{after['cash_total']-before['cash_total']:+,}）")
print(f"總負債      {after['total_liabilities']:,}（信用卡 {after['cc_liability']:,}）")
print(f"淨值        {after['net_worth']:,}")
