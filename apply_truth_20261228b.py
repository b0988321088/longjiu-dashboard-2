#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""apply_truth_20261228b.py — 2026-12-28 第二批真值（國泰世華 活期儲蓄存款）＋ 12 月房租收足

來源（使用者 2026-12-28 Telegram 截圖，查詢 12:34）：
  國泰世華 活期儲蓄存款（帳號 064506085061）存款餘額 663,616
  12/26  租金      網銀轉帳-本月房租   ＋21,000（大義街二三樓）
  12/26  尚未分類  網銀轉帳-本月分紅   ＋2,100（＝管理費／bonus 2,100）
  12/23  外幣買賣  網銀外存-新光保單   −111,218（USD 3,354.12 新光保費，已記 protection_shinkong_20261223）
  12/22  住家      放款繳款            −12,851（基金質押息 30 天，已知）
  12/22  繳信用卡費 信用卡款            −4,534
  12/21  住家      放款繳款            −25,644（國泰房貸 30 天利息，已知）
  12/21  保險      轉帳-9136379760 國壽保費 −23,305（失能年繳第 11 次，已記）
  12/18  利息所得  存款息              ＋2,013

對帳：12/25 Moneybook 匯出该帳戶 751,734（實際資料切在 12/22）
  751,734 − 111,218（12/23）＝ 640,516；＋21,000 ＋ 2,100（12/26）＝ 663,616 ✅ 逐位相符
"""
import json
from pathlib import Path

BASE = Path(__file__).resolve().parent
SNAP = BASE / "snapshot.json"

TODAY = "2026-12-28"
OLD, NEW = 751734, 663616
CASH_NEW = 2063564
TXN = [
    {"時間": "12/26", "分類": "租金", "摘要": "網銀轉帳-本月房租", "金額": 21000},
    {"時間": "12/26", "分類": "尚未分類", "摘要": "網銀轉帳-本月分紅", "金額": 2100},
    {"時間": "12/23", "分類": "外幣買賣", "摘要": "網銀外存-新光保單", "金額": -111218},
    {"時間": "12/22", "分類": "住家", "摘要": "放款繳款-009341036884", "金額": -12851},
    {"時間": "12/22", "分類": "繳信用卡費", "摘要": "信用卡款-國泰世華卡", "金額": -4534},
    {"時間": "12/21", "分類": "住家", "摘要": "放款繳款-009381100704", "金額": -25644},
    {"時間": "12/21", "分類": "保險", "摘要": "轉帳-9136379760 國壽保費", "金額": -23305},
    {"時間": "12/18", "分類": "利息所得", "摘要": "存款息", "金額": 2013},
]


def main() -> int:
    from asset_sync import SYNONYM_GROUPS as G

    snap = json.loads(SNAP.read_text(encoding="utf-8"))
    chg = []

    def setg(g, v):
        snap[g] = v
        for k in G[g]:
            snap[k] = v

    # ① 現金：國泰世華 活期儲蓄存款
    cd = snap["cash_detail"]
    assert cd["活期儲蓄存款"] == OLD, cd["活期儲蓄存款"]
    cd["活期儲蓄存款"] = NEW
    assert sum(v for v in cd.values() if isinstance(v, (int, float))) == CASH_NEW
    setg("cash_total", CASH_NEW)
    snap["moneybook_total"] = CASH_NEW
    snap["cash_source"] = {
        "date": TODAY,
        "note": ("2026-12-28 兩張截圖：①永豐 DAWHO 435,157（12/28 三筆放款本息 −65,740）"
                 "②國泰世華 活期儲蓄存款 663,616（12/23 −111,218 新光保費＋12/26 ＋21,000 房租＋2,100 分紅）。"
                 "現金合計 2,217,422 → 2,063,564"),
    }
    chg.append(f"現金 {CASH_NEW:,}（國泰 751,734 → 663,616，−88,118）")

    # ② 12 月房租收足
    rr = snap.setdefault("rent_received_records", {})
    rr["2026-12-26"] = {"大義街二三樓": 21000, "管理費": 2100}
    got = sum(sum(v.values()) for k, v in rr.items() if k.startswith("2026-12"))
    due = sum(snap["rent_receivable_by_month"]["2026-12"].values())
    assert got == due == 80100, (got, due)
    snap["rent_monthly_actual"] = got
    snap["rent_monthly_gap"] = 0
    snap["rent_monthly_gap_note"] = (
        "2026-12：應收 80,100（店面 24,000＋二三樓 21,000＋洲際W 33,000＋管理費 2,100）；"
        "已收 80,100（11/30 入帳歸 12 月店面 24,000、12/22 洲際W 33,000、12/26 二三樓 21,000＋管理費 2,100）"
        "＝待收 0。12/26 兩筆見 rent_note_20261226。")
    snap["rent_note_20261226"] = (
        "2026-12-26 國泰世華截圖：12/26 網銀轉帳「本月房租」＋21,000、「本月分紅」＋2,100"
        "（＝大義街二三樓租 21,000 ＋ bonus／管理費 2,100，與 11/24 同組合）→ 12 月房租收足 80,100、待收 0。")
    chg.append("12 月房租收足 80,100（待收 0）")

    # ③ 明細留痕
    snap["bank_txn_cathay_20261228"] = {
        "帳戶": "國泰世華 活期儲蓄存款（064506085061）",
        "來源": "使用者 2026-12-28 Telegram 截圖（存款餘額 663,616，查詢 12:34）",
        "明細": TXN,
        "說明": ("12/23 −111,218＝新光保單 USD 3,354.12（已記 protection_shinkong_20261223）；"
                 "12/22 −12,851＝基金質押息 30 天；12/21 −25,644＝國泰房貸 30 天利息；"
                 "12/21 −23,305＝國壽失能保費年繳（已記）。上述四筆屬已登錄項目，本次只補現金餘額。"
                 "12/26 ＋21,000／＋2,100＝12 月房租（本次新記）。"),
        "對帳": "751,734 − 111,218 + 21,000 + 2,100 = 663,616 ✅",
    }

    sid = snap.setdefault("source_import_dates", {})
    sid["現金 國泰世華（截圖）"] = TODAY
    snap["last_updated"] = TODAY

    # ④ 總資產／淨值
    ta = (snap["insurance"] + float(snap["securities"]["total_market_value"])
          + snap["funds_total"] + snap["cash_total"])
    snap["total_assets"] = round(ta, 2)
    snap["net_worth"] = round(ta - snap["total_liabilities"], 2)

    SNAP.write_text(json.dumps(snap, ensure_ascii=False, indent=1), encoding="utf-8")
    for c in chg:
        print("✅", c)
    print(f"✅ 總資產 {ta:,.0f}／負債 {snap['total_liabilities']:,}／淨值 {snap['net_worth']:,.0f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
