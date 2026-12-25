#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""apply_truth_20261225.py — 2026-12-25 真值日批次寫入（一次性工具）

來源（使用者 2026-12-25 13:39–13:41 四張截圖）：
  1. 安聯 App「我的投資」13:39:16：總價值 7,091,409＝A 4,840,829（−1.75%）＋B 2,250,580（−13.57%）
     本月累積配息/撥回 6 筆 52,464；投資風險屬性 積極型（效期至 116/01/21）
  2. 安聯 B（QL18488224）標的列表：2640 216,667（−40.07%）／T0010 805,778（−20.17%）／
     USDEQ5440 1,228,135（−0.38%）→ 逐檔合計 2,250,580＝總值 ✓
     （A 僅取得總值，逐檔沿用 12/23 評價值 → 差額 14,047 宣告為評價日差，0.29% < 0.5%）
  3. 國泰基金頁：參考現值 11,535,901（本金 12,000,000、不含息報酬 −464,099／−3.87%）
     富達 5,611,429／貝萊 B11 4,953,130／聯博 971,342（淨值日 2026/12/23）
  4. 鉅亨、第一金、證券、現金：本次無新截圖 → 不動
"""
import json
from pathlib import Path

BASE = Path(__file__).resolve().parent
SNAP = BASE / "snapshot.json"

TODAY = "2026-12-25"
A_TOTAL = 4840829
B_FUNDS = {
    "NTDEQ2640 元大台灣高股息優質龍頭基金-新台幣(B)配息": 216667,
    "NTDET0010 元大台灣卓越50": 805778,
    "USDEQ5440 摩根投資基金-多重收益基金-JPM多重收益(美元對沖)-A股(穩定月配)": 1228135,
}
B_TOTAL = sum(B_FUNDS.values())
FIRSTJIN = 1849466
CATHAY = {
    "富達全球動能多元B股C月配息美元": 5611429,
    "貝萊德智慧數據收益成長B11-美元-強化穩定月配息": 4953130,
    "聯博全球多元收益AD美元月配": 971342,
}
CATHAY_TOTAL = sum(CATHAY.values())
CATHAY_NAV_DATE = "2026-12-23"
ASOF_ALLIANZ = "2026-12-25"
SRC_ALLIANZ = "安聯 App 截圖 2026-12-25 13:39（使用者提供）"
SRC_CATHAY = "國泰 App 基金頁截圖 2026-12-25 13:41（使用者提供，淨值日 2026/12/23）"


def main() -> int:
    from asset_sync import SYNONYM_GROUPS as G
    from allianz_sync import apply_allianz_snapshot

    snap = json.loads(SNAP.read_text(encoding="utf-8"))
    chg = []

    def setg(g, v):
        snap[g] = v
        for k in G[g]:
            snap[k] = v

    assert B_TOTAL == 2250580, B_TOTAL
    assert CATHAY_TOTAL == 11535901, CATHAY_TOTAL

    # ① 安聯（A 只有總值 → 宣告評價日差；B 逐檔＝總值）
    out = apply_allianz_snapshot(snap, a_total=A_TOTAL, b_funds=dict(B_FUNDS),
                                 source=SRC_ALLIANZ, as_of=ASOF_ALLIANZ)
    for row in out:
        chg.append(f"安聯 {row['policy']}：總值 {row['total']:,}／逐檔 {row['breakdown']:,}／差額 {row['gap']:,.0f}")
    # A 只拿到總值：差額 14,047 屬「逐檔沿用 12/23 評價值」→ 補明確 reason
    ga = snap["allianz_a_detail_gap"]
    if abs(ga["amount"]) > 1:
        ga["reason"] = "A 僅取得總值截圖（無標的列表）→ 逐檔沿用 2026-12-23 評價值，屬評價日差"
        ga["source"] = SRC_ALLIANZ + "（總覽頁）"
        ga["next"] = "下次 A 標的列表截圖時歸零"
    snap["allianz_risk_profile"] = {
        "type": "積極型", "valid_until": "116/01/21", "source": SRC_ALLIANZ,
        "note": "帳戶總價值 7,091,409 = 保單A 4,840,829（-1.75%）+ 保單B 2,250,580（-13.57%）；本月累積配息/撥回 6 筆 52,464；逐檔 B 3 檔加總＝保單B ✓",
    }
    snap["allianz_note_20261225"] = (
        "2026-12-25 13:39 安聯 App「我的投資」：總價值 7,091,409（A 4,840,829 −1.75%／B 2,250,580 −13.57%）；"
        "vs 12/23 之 7,119,177：−27,768（A +14,047、B −41,815）。本月累積配息/撥回 6 筆 52,464（不變）。"
        "B 逐檔：2640 216,667（−40.07%）／T0010 805,778（−20.17%）／USDEQ5440 1,228,135（−0.38%）合計 2,250,580 ✓。"
        "A 僅取得總值（截圖未含標的列表）→ allianz_a_detail_gap 宣告 14,047（0.29%）。")
    ib = snap.setdefault("insurance_breakdown", {})
    ib["firstjin_total"] = FIRSTJIN
    ib["note"] = ("2026-12-25 截圖：安聯總價值 7,091,409（A 4,840,829／B 2,250,580）；"
                  "第一金人壽沿用 12/22 帳戶價值 1,849,466（本次無新截圖）。")

    # ② 保險總額
    setg("firstjin_total", FIRSTJIN)
    snap["insurance"] = int(A_TOTAL + B_TOTAL + FIRSTJIN)
    setg("insurance_total", snap["insurance"])
    chg.append(f"保險總 {snap['insurance']:,}（安聯 {A_TOTAL + B_TOTAL:,}＋第一金 {FIRSTJIN:,}）")

    # ③ 國泰直購
    fb = snap.setdefault("funds_breakdown", {})
    fb["國泰直購"] = dict(CATHAY)
    fb["國泰直購_小計"] = CATHAY_TOTAL
    for key in ("funds_cathay_breakdown", "fund_breakdown_cathay"):
        snap[key] = dict(CATHAY)
    setg("funds_cathay", CATHAY_TOTAL)
    snap["funds_cathay_detail_20261225"] = {
        "富達全球動能多元B股C月配息美元": {"代號": "0002B021", "淨值日": CATHAY_NAV_DATE, "本金": 6000000,
                                  "現值": 5611429, "不含息_pct": -6.48, "含息_pct": -3.24,
                                  "不含息_twd": -388571, "含息_twd": -194400, "配息累計": 194171},
        "貝萊德智慧數據收益成長B11-美元-強化穩定月配息": {"代號": "0040B024", "淨值日": CATHAY_NAV_DATE, "本金": 5000000,
                                          "現值": 4953130, "不含息_pct": -0.94, "含息_pct": 1.62,
                                          "不含息_twd": -46870, "含息_twd": 81000, "配息累計": 127870},
        "聯博全球多元收益AD美元月配": {"代號": "00120135", "淨值日": CATHAY_NAV_DATE, "本金": 1000000,
                             "現值": 971342, "不含息_pct": -2.87, "含息_pct": -0.11,
                             "不含息_twd": -28658, "含息_twd": -1100, "配息累計": 27558},
    }
    snap["funds_cathay_note_20261225"] = (
        "國泰 App 基金頁截圖（淨值日 2026/12/23）：參考現值 11,535,901、本金 12,000,000、不含息報酬 −464,099（−3.87%）。"
        "富達 5,611,429（含息 −3.24%／不含息 −6.48%）／貝萊 B11 4,953,130（含息 +1.62%／不含息 −0.94%）／"
        "聯博 971,342（含息 −0.11%／不含息 −2.87%）；三檔合計 11,535,901 ✓。"
        "vs 12/22 之 11,520,862：+15,039。畫面未給單位數／USD 淨值 → funds_units_detail 之單位數沿用，現值與淨值日更新。")
    ud = snap.get("funds_units_detail") or {}
    cud = ud.get("國泰直購") or {}
    for k, v in CATHAY.items():
        if k in cud:
            cud[k]["現值"] = v
            cud[k]["淨值日"] = CATHAY_NAV_DATE
    ud["國泰直購"] = cud
    ud["as_of"] = ASOF_ALLIANZ
    snap["funds_units_detail"] = ud

    # ④ 基金總額（鉅亨不動）
    heng = snap.get("funds_heng") or 0
    funds_total = CATHAY_TOTAL + heng
    setg("funds_total", funds_total)
    fb["note_date"] = TODAY
    fb["note"] = (f"2026-12-25 截圖：國泰直購 11,535,901（淨值日 12/23）／鉅亨 {heng:,}（淨值日 12/22，本次無新截圖）。")
    chg.append(f"國泰直購 {CATHAY_TOTAL:,}／鉅亨 {heng:,}／基金總 {funds_total:,}")

    # ⑤ 淨值日／匯入日
    fnd = snap.setdefault("fund_nav_dates", {})
    fnd["國泰直購（富達/聯博/B11）"] = CATHAY_NAV_DATE
    fnd["安聯保單內基金（App）"] = ASOF_ALLIANZ
    snap["policy_valuation_dates"] = {
        "allianz": ASOF_ALLIANZ, "firstjin": "2026-12-22", "time": "2026-12-25 13:39",
        "note": "安聯 App 2026-12-25 13:39 查詢（A 4,840,829／B 2,250,580；本月配息 6 筆 52,464）；第一金沿用 12/22（1,849,466，本次無新截圖）",
    }
    snap["funds_asof"] = ("2026-12-25 截圖：安聯 12-25 13:39／國泰直購淨值日 12-23／鉅亨與第一金沿用 12-22；證券 12-24 收盤")
    sid = snap.setdefault("source_import_dates", {})
    for k in ("保單 安聯 A/B（App）", "基金 國泰直購（富達/聯博/B11）", "基金 鉅亨/國泰", "基金 鉅亨＋國泰＋安聯"):
        sid[k] = TODAY
    snap["last_updated"] = TODAY

    # ⑥ 總資產
    ta = snap["insurance"] + float(snap["securities"]["total_market_value"]) + funds_total + snap["cash_total"]
    snap["total_assets"] = round(ta, 2)
    snap["net_worth"] = round(ta - (snap.get("total_liabilities") or 0), 2)

    SNAP.write_text(json.dumps(snap, ensure_ascii=False, indent=1), encoding="utf-8")
    for c in chg:
        print("✅", c)
    print(f"✅ 總資產 {ta:,.0f}／負債 {snap.get('total_liabilities'):,}／淨值 {snap['net_worth']:,.0f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
