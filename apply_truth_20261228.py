#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""apply_truth_20261228.py — 2026-12-28 真值寫入（一次性工具）

來源（使用者 2026-12-28 Telegram 截圖）：永豐 DAWHO 活期儲蓄存款 近 14 天明細
  2026/12/28 03:15 放款本息 −15,861 → 餘額 435,157
  2026/12/28 03:15 放款本息 −26,171 → 餘額 451,018
  2026/12/28 03:15 放款本息 −23,708 → 餘額 477,189
  2026/12/19 00:28 利息存入 ＋405   → 餘額 500,897
  合計扣款 65,740（＝永豐 3 筆房貸本月本息，扣款日 27 日遇週日順延）

寫入：
  ① cash_detail["營業部DAWHO活期儲蓄存款"] 500,897 → 435,157（cash_total 2,217,422 → 2,151,682）
     · 12/19 利息＋405 已含在 12/25 Moneybook 匯出（cash_detail 舊值 500,897 即是該筆後餘額）→ 不重複計
  ② 永豐 3 筆房貸本金攤還：沿用前一期（10/27 扣款，11/27 MB 入帳）同型分配
     11,578／16,625／10,076 ＝ 38,279；本月合計 65,740（前一期 65,739，差 +1 元＝計息日差）
     → 房貸餘額 24,967,065 → 24,928,786；total_liabilities 30,891,556 → 30,853,277
     · 本金攤還＝負債減少（非支出）；利息部分 65,740 − 38,279 ＝ 27,461 才是本月費用
"""
import json
from pathlib import Path

BASE = Path(__file__).resolve().parent
SNAP = BASE / "snapshot.json"

TODAY = "2026-12-28"
DAWHO_OLD, DAWHO_NEW = 500897, 435157
CASH_NEW = 2151682
PRINCIPAL = {"市政分行": 11578, "營業部DAWHO": 16625, "未知": 10076}
TXN = [
    {"時間": "2026-12-28 03:15", "摘要": "放款本息", "金額": -15861, "餘額": 435157},
    {"時間": "2026-12-28 03:15", "摘要": "放款本息", "金額": -26171, "餘額": 451018},
    {"時間": "2026-12-28 03:15", "摘要": "放款本息", "金額": -23708, "餘額": 477189},
    {"時間": "2026-12-19 00:28", "摘要": "利息存入", "金額": 405, "餘額": 500897},
]


def main() -> int:
    from asset_sync import SYNONYM_GROUPS as G

    snap = json.loads(SNAP.read_text(encoding="utf-8"))
    chg = []

    def setg(g, v):
        snap[g] = v
        for k in G[g]:
            snap[k] = v

    # ① 現金：永豐 DAWHO
    cd = snap["cash_detail"]
    assert cd["營業部DAWHO活期儲蓄存款"] == DAWHO_OLD, cd["營業部DAWHO活期儲蓄存款"]
    cd["營業部DAWHO活期儲蓄存款"] = DAWHO_NEW
    new_sum = sum(v for v in cd.values() if isinstance(v, (int, float)))
    assert new_sum == CASH_NEW, new_sum
    setg("cash_total", CASH_NEW)
    snap["moneybook_total"] = CASH_NEW
    snap["cash_source"] = {
        "date": TODAY,
        "note": ("2026-12-28 永豐 DAWHO 截圖（近14天明細）：12/28 03:15 三筆放款本息合計 −65,740、"
                 "12/19 利息＋405（已含於 12/25 MB 匯出）。DAWHO 500,897 → 435,157；"
                 "現金合計 2,217,422 → 2,151,682"),
    }
    chg.append(f"現金 {CASH_NEW:,}（DAWHO 500,897 → 435,157，−65,740）")

    # ② 永豐 3 筆房貸本金攤還
    mg = snap["mortgages"]
    for row in mg:
        if row["bank"] == "永豐銀行" and row["account"] in PRINCIPAL:
            row["balance"] -= PRINCIPAL[row["account"]]
    yy = next(r["balance"] for r in mg if r["account"] == "市政分行")
    yydu = next(r["balance"] for r in mg if r["account"] == "營業部DAWHO")
    xz = next(r["balance"] for r in mg if r["account"] == "未知")
    cathay = next(r["balance"] for r in mg if r["bank"] == "國泰世華")
    assert (yy, yydu, xz) == (5689371, 4507562, 2731853), (yy, yydu, xz)
    snap["mortgage_yy"], snap["mortgage_yydu"], snap["mortgage_xz"] = yy, yydu, xz
    mb = yy + yydu + xz + cathay
    snap["mortgage_balance"] = mb
    snap["mortgage"] = mb
    chg.append(f"房貸餘額 {mb:,}（永豐 {yy + yydu + xz:,}，本金 −{sum(PRINCIPAL.values()):,}）")

    lb = snap["liabilities_build_up"]
    lb["房貸_含國泰"] = mb
    new_liab = int(snap["total_liabilities"] - sum(PRINCIPAL.values()))
    assert new_liab == 30853277, new_liab
    lb["total"] = new_liab
    setg("total_liabilities", new_liab)
    chg.append(f"負債 {new_liab:,}（−{sum(PRINCIPAL.values()):,} 本金攤還）")

    # ③ 明細留痕
    snap["bank_txn_dawho_20261228"] = {
        "帳戶": "永豐 營業部DAWHO活期儲蓄存款",
        "來源": "使用者 2026-12-28 Telegram 截圖（近14天往來明細，查詢時間 12:31）",
        "明細": TXN,
        "扣款合計": -65740,
        "說明": ("12/28 三筆放款本息 −15,861／−26,171／−23,708 ＝ −65,740（永豐 3 筆房貸本月本息；"
                 "扣款日 27 日遇週日順延至 12/28）。12/19 利息存入＋405 已在 12/25 Moneybook 匯出內。"),
        "本金攤還": dict(PRINCIPAL),
        "本金依據": ("沿用前一期（10/27 扣款 → 11/27 MB 入帳）同型分配 11,578／16,625／10,076＝38,279；"
                     "本期合計 65,740 vs 前期 65,739（+1 元計息日差）"),
        "利息費用": -27461,
    }

    sid = snap.setdefault("source_import_dates", {})
    sid["現金 永豐DAWHO（截圖）"] = TODAY
    snap["last_updated"] = TODAY

    # ④ 總資產／淨值
    ta = (snap["insurance"] + float(snap["securities"]["total_market_value"])
          + snap["funds_total"] + snap["cash_total"])
    snap["total_assets"] = round(ta, 2)
    snap["net_worth"] = round(ta - new_liab, 2)

    SNAP.write_text(json.dumps(snap, ensure_ascii=False, indent=1), encoding="utf-8")
    for c in chg:
        print("✅", c)
    print(f"✅ 總資產 {ta:,.0f}／負債 {new_liab:,}／淨值 {snap['net_worth']:,.0f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
