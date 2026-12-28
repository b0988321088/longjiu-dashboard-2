#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""apply_truth_20261228c.py — 2026-12-28 第三批真值（證券／安聯保單／國泰質押池基金）

來源（使用者 2026-12-28 Telegram 截圖，全部為當日 App 畫面）：
  1) 凱基證券「手上」庫存 14:32：總市值 2,392,210｜當日 −12,480（−0.52%）
     未實現 −127,940（−5.08%）｜已實現 +23,460（+27.34%）
     15 檔報價（收盤）：0050 88.85／006208 199.90／009816 12.96／00646 77.15／
     00713 57.45／00878 27.62／0056 44.66／00981A 19.37／00984A 11.42／00919 25.97／
     00918 27.64／00888 25.18／00983D 9.87／00927 28.34／2610 20.75
     → 股數沿用 snapshot 明細；逐檔 股數×新價 加總 = 2,392,210 ✓（與截圖表頭逐位相符）
  2) 安聯人壽「我的投資」13:33：
     A QL18610694 價值總額 4,847,108（−1.62%）
       安聯收益成長 1,291,202／JPM 多重收益 1,961,524／PIMCO 收益增長 1,594,382（合計 ✓）
     B QL18488224 價值總額 2,272,185（−12.74%）
       元大高股息龍頭 217,924／元大台灣卓越50 826,126／JPM 多重收益 1,228,135（合計 ✓）
     本月累積配息／撥回 52,464；第一金人壽沿用 12/22 之 1,849,466（本次無新截圖）
  3) 國泰世華「基金」質押池 14:33：參考現值 11,590,044（−3.42%）｜本金 12,000,000
     富達全球動能多元 B 股-C 月配息 5,663,339（淨值日 12/24）／
     貝萊德智慧數據收益成長 B11 4,953,130（12/23）／聯博全球多元收益 AD 973,575（12/24）
     三檔合計 11,590,044 ✓
"""
from __future__ import annotations

import json
from pathlib import Path

BASE = Path(__file__).resolve().parent
SNAP = BASE / "snapshot.json"

snap = json.loads(SNAP.read_text(encoding="utf-8"))
DAY = "2026-12-28"

# ── 1) 證券 ────────────────────────────────────────────────
NEW_PRICES = {
    "0050": 88.85, "006208": 199.90, "009816": 12.96, "00646": 77.15, "00713": 57.45,
    "00878": 27.62, "0056": 44.66, "00981A": 19.37, "00984A": 11.42, "00919": 25.97,
    "00918": 27.64, "00888": 25.18, "00983D": 9.87, "00927": 28.34, "2610": 20.75,
}
sec = snap["securities"]
holdings = sec["holdings"]
bd = {}
tot = pnl_sum = 0
for h in holdings:
    tk = h["ticker"]
    p = NEW_PRICES[tk]
    v = round(h["shares"] * p)
    h["price"] = p
    h["value"] = v
    h["market_value"] = v
    h["pnl"] = v - h.get("cost", 0)
    h["pnl_pct"] = round(h["pnl"] / h["cost"] * 100, 2) if h.get("cost") else 0
    h["price_date"] = DAY
    h["price_type"] = "收盤"
    h["price_source"] = "TWSE" if tk != "00646" else "TWSE(元大S&P500)"
    bd[tk] = float(v)
    tot += v
    pnl_sum += h["pnl"]

assert tot == 2392210, f"證券逐檔加總 {tot} != 截圖 2,392,210"
sec["total_market_value"] = tot
sec["unrealized_pnl"] = pnl_sum
sec["unrealized_pnl_pct"] = round(pnl_sum / sum(h.get("cost", 0) for h in holdings) * 100, 2)
sec["today_pnl"] = -12480
sec["today_pnl_pct"] = -0.52
sec["as_of"] = DAY
sec["price_date"] = DAY
sec["price_type"] = "收盤"
sec["provisional"] = False
sec["source"] = "2026-12-28 使用者凱基 App「手上」截圖 14:32"
sec["today_pnl_note"] = "2026-12-28 截圖當日變動 −12,480（−0.52%）＝2,404,690→2,392,210 ✓"
sec["pnl_note"] = "2026-12-28 截圖未實現 −127,940（−5.08%）；逐檔 成本基礎 算得 −127,976（差 36 元取整）"

# 2026-12-01 / 12-28 事故型：頂層 holdings 鏡像易漏更（12/01 一次、今天再一次）
# → 頂層 holdings 一律與 securities.holdings 同寫（禁只更鏡像）
snap["holdings"] = json.loads(json.dumps(holdings))
snap["holdings_asof"] = f"{DAY}（14:32 凱基截圖，收盤）"

for k in ("securities_breakdown",):
    snap[k] = bd
for k in ("securities_total_market_value", "securities_total", "securities_market",
          "securities_current_value", "securities_market_value", "securities_current",
          "total_stock_value"):
    snap[k] = tot
for k in ("securities_unrealized_pnl",):
    snap[k] = pnl_sum
snap["securities_unrealized_pnl_pct"] = sec["unrealized_pnl_pct"]
snap["securities_today_pnl"] = -12480
snap["securities_realized_pnl"] = 23460

# ── 2) 安聯保單 ────────────────────────────────────────────
P_A = {
    "USDEQ3490 安聯收益成長基金-AM穩定月收類股(美元)": 1291202,
    "USDEQ5440 摩根投資基金-多重收益基金-JPM多重收益(美元對沖)-A股(穩定月配)": 1961524,
    "USDEQ6550 PIMCO收益增長基金-M級別(月收息強化股份)": 1594382,
}
P_B = {
    "NTDEQ2640 元大台灣高股息優質龍頭基金-新台幣(B)配息": 217924,
    "NTDET0010 元大台灣卓越50": 826126,
    "USDEQ5440 摩根投資基金-多重收益基金-JPM多重收益(美元對沖)-A股(穩定月配)": 1228135,
}
A_T, B_T = 4847108, 2272185
assert sum(P_A.values()) == A_T and sum(P_B.values()) == B_T
FIRSTJIN = snap.get("firstjin_total", 1849466)
INS_T = A_T + B_T + FIRSTJIN

ib = snap["insurance_breakdown"]
ib["policy_a_total"] = A_T
ib["policy_b_total"] = B_T
ib["allianz_ab_total"] = A_T + B_T
ib["policy_a_funds"] = P_A
ib["policy_b_funds"] = P_B
ib["firstjin_total"] = FIRSTJIN
ib["note"] = ("2026-12-28 截圖：安聯總價值 7,119,293（A 4,847,108 −1.62%／B 2,272,185 −12.74%，"
              "本月累積配息撥回 52,464）；第一金人壽沿用 12/22 帳戶價值 1,849,466（本次無新截圖）。"
              "逐檔加總＝表頭 ✓")
snap["insurance_breakdown"]["allianz_note_20261228"] = (
    "2026-12-28 13:33 安聯 App：A 3 檔＝1,291,202＋1,961,524＋1,594,382＝4,847,108 ✓；"
    "B 3 檔＝217,924＋826,126＋1,228,135＝2,272,185 ✓；本月累積配息／撥回 52,464。")
for k in ("insurance_total", "insurance_current_value", "insurance"):
    snap[k] = INS_T
snap["insurance_market_value"] = float(INS_T)
for k in ("allianz_policy_a", "allianz_a_funds"):
    snap[k] = A_T
for k in ("allianz_policy_b", "allianz_b_funds"):
    snap[k] = B_T
snap["allianz_combined"] = A_T + B_T
snap["firstjin_total"] = FIRSTJIN
snap["last_insurance_update"] = "2026-12-28T13:33:00+08:00"

# ── 3) 國泰質押池基金 ──────────────────────────────────────
C_BD = {
    "富達全球動能多元B股C月配息美元": 5663339,
    "貝萊德智慧數據收益成長B11-美元-強化穩定月配息": 4953130,
    "聯博全球多元收益AD美元月配": 973575,
}
C_T = sum(C_BD.values())
assert C_T == 11590044, C_T
fb = snap["funds_breakdown"]
fb["國泰直購"] = dict(C_BD)
fb["國泰直購_小計"] = C_T
fb["note"] = ("2026-12-28 截圖：國泰直購 11,590,044（淨值日 12/23–12/24，參考報酬 −3.42%）／"
              "鉅亨 669,108（本次無新截圖，沿用 12/22 淨值）")
fb["note_date"] = DAY
fb["cathay_note_20261228"] = (
    "2026-12-28 14:33 國泰基金頁：參考現值 11,590,044（本金 12,000,000／不含息報酬 −409,956／−3.42%）；"
    "富達 5,663,339（12/24）、貝萊德 4,953,130（12/23）、聯博 973,575（12/24）。")
snap["funds_cathay"] = C_T
snap["funds_cathay_market_value"] = C_T
snap["funds_cathay_breakdown"] = dict(C_BD)
snap["fund_breakdown_cathay"] = dict(C_BD)
FUND_T = C_T + 669108
for k in ("funds_total", "fund_market", "fund_market_value", "fund_total_market_value", "funds"):
    snap[k] = FUND_T

# ── 4) 總資產／淨值 ────────────────────────────────────────
cash = snap["cash_total"]
snap["total_assets"] = float(INS_T + tot + FUND_T + cash)
snap["net_worth"] = round(snap["total_assets"] - snap["total_liabilities"], 0)
snap["last_updated"] = DAY

sid = snap["source_import_dates"]
sid["證券 凱基"] = DAY
sid["證券部位"] = DAY
sid["保單 安聯 A/B（App）"] = DAY
sid["基金 國泰直購（富達/聯博/B11）"] = DAY

SNAP.write_text(json.dumps(snap, ensure_ascii=False, indent=1), encoding="utf-8")

print(f"✅ 證券 {tot:,}（15 檔逐檔合計＝截圖 ✓）｜未實現 {pnl_sum:,}（{sec['unrealized_pnl_pct']}%）")
print(f"✅ 安聯 A {A_T:,}／B {B_T:,}（合計 {A_T + B_T:,}）→ 保單 {INS_T:,}（第一金 {FIRSTJIN:,}）")
print(f"✅ 國泰直購 {C_T:,}（−3.42%）→ 基金合計 {FUND_T:,}")
print(f"✅ 總資產 {snap['total_assets']:,.0f}／負債 {snap['total_liabilities']:,}／淨值 {snap['net_worth']:,.0f}")
