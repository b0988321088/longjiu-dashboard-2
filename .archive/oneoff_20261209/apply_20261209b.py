#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""apply_20261209b.py — 12/09 第二批真值（鉅亨 一般申購 CSV＋自由PAY＋台股 12/09 收盤）

① 一般申購 20 檔（混幣別：台幣/美元×32.9275/日圓×JPY 匯率）
② 自由PAY 3 檔
③ 證券 repricing（12/09 收盤）
"""
import csv
import io
import json
import sys
from pathlib import Path

BASE = Path(r"C:\Users\bot\Desktop\longjiu_system")
sys.path.insert(0, str(BASE))
from asset_sync import sync_snapshot_keys, verify_synonyms

SNAP = BASE / "snapshot.json"
CSV = Path(r"C:\Users\bot\AppData\Local\hermes\cache\documents\doc_8f4c071247b3_帳戶總覽_一般申購 (49).csv")
USD = 32.9275      # 平台 CSV 最新匯率
JPY = 0.2027       # Yahoo JPYTWD=X 2026-12-09
TODAY = "2026-12-09"

def num(x):
    s = str(x).replace(",", "").strip()
    try:
        return float(s)
    except Exception:
        return 0.0

s = json.loads(SNAP.read_text(encoding="utf-8"))
fb = s["funds_breakdown"]

# ① 一般申購
rows = [r for r in csv.DictReader(io.open(CSV, encoding="utf-8-sig"))
        if r.get("基金代碼") and r.get("基金名稱") and r.get("交易幣別")]
vals = {}
for r in rows:
    mv = num(r["約當市值"])
    cur = r["交易幣別"]
    twd = mv if cur == "台幣" else (mv * USD if cur == "美元" else mv * JPY)
    vals[r["基金名稱"].strip()] = round(twd)

old = fb["一般申購"]
unmatched = [k for k in vals if k not in old]
missing = [k for k in old if k not in vals]
fb["一般申購"] = {**{k: vals.get(k, v) for k, v in old.items()}, **{k: v for k, v in vals.items() if k not in old}}
fb["一般申購_平台小計"] = sum(vals.values())
fb["自由Pay"] = {
    "A05143 元大台灣卓越50ETF(0050)連結基金-台幣A不配息": 95954,
    "A09012 統一奔騰基金": 70213,
    "A49038 路博邁台灣5G股票基金T累積級別(台幣)": 190514,
}
funds_total = fb["一般申購_平台小計"] + sum(fb["自由Pay"].values()) + sum(
    v for k, v in fb["國泰直購"].items() if isinstance(v, (int, float)))
s["funds_total"] = s["fund_market"] = s["funds"] = funds_total
s["funds_breakdown_note"] = (f"{TODAY} 鉅亨 一般申購 CSV（淨值日 12/08；美元×32.9275、日圓×0.2027）"
                             f"＋自由PAY 專頁截圖（市值 356,681）＋國泰直購 12/08 淨值")

# ② 證券 12/09 收盤
prices = {"0050": 90.45, "006208": 203.10, "009816": 13.31, "00646": 75.00, "00713": 59.20,
          "00878": 28.20, "0056": 46.25, "00981A": 21.06, "00984A": 12.08, "00919": 27.13,
          "00918": 29.26, "00888": 26.08, "00983D": 9.89, "00927": 28.18, "2610": 20.30}
sec = s["securities"]
tot = pnl = cost = 0.0
for h in sec["holdings"]:
    p = prices[h["ticker"]]
    v = round(h["shares"] * p, 2)
    h.update(price=p, value=v, market_value=v, price_date=TODAY,
             pnl=round(v - h["cost"], 2), pnl_pct=round((v - h["cost"]) / h["cost"] * 100, 2))
    tot += v
    pnl += h["pnl"]
    cost += h["cost"]
sec.update(total_market_value=round(tot), unrealized_pnl=round(pnl),
           unrealized_pnl_pct=round(pnl / cost * 100, 2), as_of=TODAY, price_date=TODAY,
           provisional=False,
           source="券商 App 12/09 13:30 收盤截圖（持有市值 2,428,720／未實現 -65,990／已實現 +23,460）")

s = sync_snapshot_keys(s)
ta = s["insurance_total"] + s["securities_total_market_value"] + s["funds_total"] + s["cash_total"]
s["total_assets"] = ta
s["net_worth"] = ta - (s.get("total_liabilities") or 0)

issues = verify_synonyms(s)
SNAP.write_text(json.dumps(s, ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")

print("未對應(CSV有/snapshot無):", unmatched or "無")
print("消失(snapshot有/CSV無):", missing or "無")
print(f"一般申購 {fb['一般申購_平台小計']:,}｜自由PAY {sum(fb['自由Pay'].values()):,}｜國泰直購 {sum(fb['國泰直購'].values()):,}｜基金總 {funds_total:,}")
print(f"證券 {sec['total_market_value']:,}｜未實現 {sec['unrealized_pnl']:,}（{sec['unrealized_pnl_pct']}%）")
print(f"總資產 {ta:,}｜負債 {s['total_liabilities']:,}｜淨值 {s['net_worth']:,}")
print("同義不一致:", issues or "無")
