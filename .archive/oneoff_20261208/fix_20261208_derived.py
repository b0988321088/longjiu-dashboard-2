#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""fix_20261208_derived.py — 12/08 真值批次後的派生層同步（一次性工具）

① asset_sync.sync_snapshot_keys：insurance/funds 同義欄位一次對齊
② 國泰擔保池（質押 R4 資料健康）：逐檔＋Σ＋資料日 = 新真值（11,496,550）
③ LTV／維持率／後收級別占比（派生文字）重算
"""
import json
from pathlib import Path

from asset_sync import sync_snapshot_keys, verify_synonyms

BASE = Path(__file__).resolve().parent
SNAP = BASE / "snapshot.json"
TODAY, NAV = "2026-12-08", "2026-12-07"
LOAN = 5900000

s = json.loads(SNAP.read_text(encoding="utf-8"))

# ① 同義欄位
s = sync_snapshot_keys(s)

# ② 擔保池
fb = s["funds_breakdown"]["國泰直購"]
pool_total = sum(fb.values())
cp = s["cathay_pledge_0911"]
tr = cp["擔保池_來源追溯"]
key_map = {
    "富達全球動能多元 B 股 C 月配息": "富達全球動能多元B股C月配息美元",
    "貝萊德智慧數據 B11": "貝萊德智慧數據收益成長B11-美元-強化穩定月配息",
    "聯博全球多元收益 AD": "聯博全球多元收益AD美元月配",
}
for tr_key, fb_key in key_map.items():
    it = tr.get(tr_key) or {}
    old = it.get("金額")
    it["舊值_20261204"] = old
    it["金額"] = fb[fb_key]
    it["來源"] = "國泰 App「基金」頁 2026-12-08 12:30 截圖（淨值日 2026/12/07）"
    it["更新日"] = TODAY
    it["淨值日"] = NAV
    tr[tr_key] = it
tr["_合計"] = {"金額": pool_total, "來源": "Σ逐項", "更新日": TODAY,
              "檢核": "Σ逐項 必須等於 擔保池.合計 與 funds_cathay"}
cp["擔保池"] = {**fb, "合計": pool_total, "資料日": f"{NAV}（國泰 App 淨值日 {NAV}；2026-12-08 12:30 截圖寫入）"}
cp["擔保池"]["note_20261201"] = (f"與 funds_cathay_breakdown 同源；自算維持率 {pool_total / LOAN * 100:.2f}%"
                                f"（池 {pool_total:,} ÷ 借款 {LOAN:,}），銀行官方維持率以簡訊為準。")
cp["LTV"] = (f"{LOAN / pool_total * 100:.2f}%（借款 {LOAN:,} / 池市值 {pool_total:,}，{TODAY} 逐檔核算；"
             f"淨值日 {NAV}）")

# ③ 派生：維持率、後收占比
cp["維持率_現值"] = f"{pool_total / LOAN * 100:.2f}%（池 {pool_total:,} ÷ 借款 {LOAN:,}）"
back_end = fb["富達全球動能多元B股C月配息美元"] + fb["貝萊德智慧數據收益成長B11-美元-強化穩定月配息"]
cp["擔保品性質"] = (f"後收級別占 {back_end:,} / {pool_total:,} = {back_end / pool_total * 100:.1f}%"
                  "（富達 2029/8 前、貝萊德 B11 2029/9 前有 CDSC） → 追繳時無法低成本變現："
                  "緩衝只能用現金/非後收部位，不可指望賣擔保品")

ta = (s["insurance_total"] + s["securities_total_market_value"] + s["funds_total"] + s["cash_total"])
s["total_assets"] = ta
s["net_worth"] = ta - (s.get("total_liabilities") or 0)

issues = verify_synonyms(s)
SNAP.write_text(json.dumps(s, ensure_ascii=False, indent=1), encoding="utf-8")

print("同義不一致:", issues or "無")
print(f"擔保池 {pool_total:,}｜LTV {LOAN / pool_total * 100:.2f}%｜維持率 {pool_total / LOAN * 100:.2f}%")
print(f"總資產 {ta:,}｜淨值 {s['net_worth']:,}")
