#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""apply_truth_20261218.py — 2026-12-18 真值日批次寫入（一次性工具，不進版控）

來源（使用者 2026-12-18 提供）：
  1. 安聯 App「我的投資」12/18 11:42 查詢（A 4,759,255／B 2,260,612，逐檔 3+3 檔加總一致）
  2. 國泰基金投資頁 12/18 01:13（參考現值 11,357,756，淨值日 2026/12/17）
  3. 第一金人壽「我的帳戶表現」12/18 13:18（1,814,970；累計已給付配息 188,982）
  4. 凱基 App「手上」12/18 14:26（總市值 2,422,390；已由 apply_securities_close.py 官方收盤寫入）
  5. Moneybook ZIP 2026-11-18–12-18（帳戶 CSV → cash_detail／credit_card）

規則：截圖為真值；證券由 apply_securities_close.py 以 TWSE 官方收盤寫（與截圖總市值 2,422,390 完全一致）。
"""
import json
from pathlib import Path

BASE = Path(__file__).resolve().parent
SNAP = BASE / "snapshot.json"

A_FUNDS = {
    "USDEQ3490 安聯收益成長基金-AM穩定月收類股(美元)": 1276998,
    "USDEQ5440 摩根投資基金-多重收益基金-JPM多重收益(美元對沖)-A股(穩定月配)": 1916075,
    "USDEQ6550 PIMCO收益增長基金-M級別(月收息強化股份)": 1566182,
}
B_FUNDS = {
    "NTDEQ2640 元大台灣高股息優質龍頭基金-新台幣(B)配息": 228209,
    "NTDET0010 元大台灣卓越50": 832724,
    "USDEQ5440 摩根投資基金-多重收益基金-JPM多重收益(美元對沖)-A股(穩定月配)": 1199679,
}
A_TOTAL = sum(A_FUNDS.values())
B_TOTAL = sum(B_FUNDS.values())

CATHAY = {
    "富達全球動能多元B股C月配息美元": 5536584,
    "貝萊德智慧數據收益成長B11-美元-強化穩定月配息": 4857545,
    "聯博全球多元收益AD美元月配": 963627,
}
CATHAY_TOTAL = sum(CATHAY.values())
CATHAY_NAV_DATE = "2026-12-17"

FIRSTJIN = 1814970
FIRSTJIN_CUM_DIV = 188982

CASH_DETAIL = {
    "北台中活儲存款-優質薪轉儲蓄存款": 100.0,
    "民權活儲存款-證券": 1997.0,
    "文心綜活儲存款-薪轉": 216372.0,
    "敦南Richart數位一般帳戶": 99920.0,
    "敦南數位二類異業帳戶": 13.0,
    "敦南Richart子帳戶": 510231.0,
    "臺幣綜存": 59044.0,
    "市政分行活期儲蓄存款": 20.0,
    "營業部DAWHO活期儲蓄存款": 500492.0,
    "數位活儲": 41541.0,
    "Digital Savings Account": 739.0,
    "我的儲蓄口袋": 0.0,
    "金如意": 0.0,
    "iLEO帳戶": 716.0,
    "活期儲蓄存款": 816055.0,
    "數位存款帳戶２類": 2.0,
    "證券活期儲蓄存款": 0.0,
}

TODAY = "2026-12-18"


def main() -> int:
    snap = json.loads(SNAP.read_text(encoding="utf-8"))
    chg = []
    from asset_sync import SYNONYM_GROUPS as G

    def setg(g, v):
        snap[g] = v          # 群組名本身就是 master key（sync_snapshot_keys 會用它在頂端）
        for k in G[g]:
            snap[k] = v

    assert A_TOTAL == 4759255, A_TOTAL
    assert B_TOTAL == 2260612, B_TOTAL
    assert CATHAY_TOTAL == 11357756, CATHAY_TOTAL

    # ① 安聯（同義群組全寫）
    setg("allianz_policy_a", A_TOTAL)
    setg("allianz_policy_b", B_TOTAL)
    setg("allianz_combined", A_TOTAL + B_TOTAL)
    snap["allianz_a_breakdown"] = dict(A_FUNDS)
    snap["allianz_b_breakdown"] = dict(B_FUNDS)
    ib = snap.setdefault("insurance_breakdown", {})
    ib["policy_a_total"] = float(A_TOTAL)
    ib["policy_b_total"] = float(B_TOTAL)
    ib["allianz_ab_total"] = A_TOTAL + B_TOTAL
    ib["policy_a_funds"] = dict(A_FUNDS)
    ib["policy_b_funds"] = dict(B_FUNDS)
    ib["firstjin_total"] = FIRSTJIN
    ib["note"] = (
        "2026-12-18 截圖：安聯 App「我的投資」12/18 11:42 帳戶總價值 7,019,867"
        "（A 4,759,255 −3.57%／B 2,260,612 −13.18%，逐檔 3+3 檔加總＝總值 ✓，本月累積配息/撥回 5 筆 42,621，"
        "風險屬性 積極型 效期 116/01/21）；第一金人壽 12/18 13:18 帳戶價值 1,814,970"
        "（累計已給付配息 188,982）。")
    for k, v in (
        ("allianz_a_update_20261218", {"總值": A_TOTAL, "逐檔": A_FUNDS, "as_of": "2026-12-17",
                                        "查詢": "2026-12-18 11:42"}),
        ("allianz_b_update_20261218", {"總值": B_TOTAL, "逐檔": B_FUNDS, "as_of": "2026-12-17",
                                        "查詢": "2026-12-18 11:42"}),
    ):
        snap[k] = v
    snap["allianz_note_20261218"] = (
        "2026-12-18 11:42 安聯 App「我的投資」：帳戶總價值 7,019,867＝A 4,759,255（−3.57%）"
        "+ B 2,260,612（−13.18%）；本月累積配息/撥回 5 筆 42,621（vs 12/16 之 3 筆 15,985，"
        "+2 筆 26,636＝12/18 兩筆摩根）。逐檔 A：3490 1,276,998（+5.36%）／5440 1,916,075（−3.52%）／"
        "6550 1,566,182（+2.13%）；B：2640 228,209（−36.88%）／T0010 832,724（−17.50%）／"
        "5440 1,199,679（−2.69%）。風險屬性 積極型（效期 116/01/21）。"
        "as_of 依 12/16 前例（查詢日−1）推定 2026-12-17，畫面未標淨值日。")

    # ② 第一金
    setg("firstjin_total", FIRSTJIN)
    snap["firstjin_as_of"] = "2026-12-17"
    snap["firstjin_cum_dividend"] = FIRSTJIN_CUM_DIV
    fd = snap.setdefault("firstjin_detail", {})
    fd["base_value_before_dividend"] = FIRSTJIN
    fd["dividend_this_month"] = 19958
    snap["firstjin_note_20261218"] = (
        "2026-12-18 13:18 第一金人壽『我的帳戶表現』：保單帳戶價值 1,814,970（vs 12/09 之 1,851,238，−36,268）；"
        "累計總繳保費 2,000,000、累計提領 0、累計已給付配息/撥回 188,982（vs 178,977，+10,005＝FJ33 摩根多重收益"
        "基準日 12/07／每單位 0.671 美元／單位數 450.75643／匯率 33.08（匯率日 12/17）／12/18 入帳）；"
        "投資總成本報酬率 −9.14%、總繳保險費報酬率 含息 +0.2%／不含息 −9.25%；標的 FJ33 投報率 不含息 −1.35%／含息 −0.81%。"
        "as_of 依配息匯率日 12/17 推定（頁面未顯示資料時間）。")
    snap["firstjin_confirmed_20261218"] = {
        "保單帳戶價值": FIRSTJIN, "累計總繳保費": 2000000, "累計提領": 0,
        "累計已給付配息": FIRSTJIN_CUM_DIV, "投資總成本報酬率": -9.14,
        "含息": 0.2, "不含息": -9.25,
        "來源": "第一金人壽『我的帳戶表現』12/18 13:18 截圖（使用者 2026-12-18 提供）",
        "驗算": "1,814,970 + 188,982 = 2,003,952 vs 總繳保費 2,000,000 → 含息 +0.2% ✓",
    }

    fj = FIRSTJIN
    snap["insurance"] = A_TOTAL + B_TOTAL + fj
    setg("insurance_total", snap["insurance"])
    chg.append(f"安聯 A {A_TOTAL:,}／B {B_TOTAL:,}／第一金 {fj:,}／保險總 {snap['insurance']:,}")

    # ③ 國泰直購
    fb = snap.setdefault("funds_breakdown", {})
    fb["國泰直購"] = dict(CATHAY)
    fb["國泰直購_小計"] = CATHAY_TOTAL
    fb.pop("鉅亨平台合計", None) if False else None
    for key in ("funds_cathay_breakdown", "fund_breakdown_cathay"):
        snap[key] = dict(CATHAY)
    setg("funds_cathay", CATHAY_TOTAL)
    ju = fb.get("鉅亨平台合計") or fb.get("平台小計") or 0
    funds_total = CATHAY_TOTAL + ju
    setg("funds_total", funds_total)
    chg.append(f"國泰直購 {CATHAY_TOTAL:,}／基金總 {funds_total:,}（鉅亨 {ju:,}）")

    # ④ 現金
    snap["cash_detail"] = dict(CASH_DETAIL)
    excl = ("外幣", "信用卡", "房貸", "卡", "房屋貸款", "貸款", "透支", "質押")
    cash = sum(v for k, v in CASH_DETAIL.items() if v > 0 and not any(x in k for x in excl))
    setg("cash_total", cash)
    snap["moneybook_total"] = cash
    snap["cash_source"] = {"date": TODAY, "note": "Moneybook 帳戶 CSV 匯入（cash_detail）"}
    chg.append(f"現金 {cash:,.0f}")

    # ⑤ 淨值日／匯入日
    snap.setdefault("fund_nav_dates", {})["國泰直購（富達/聯博/B11）"] = CATHAY_NAV_DATE
    snap.setdefault("fund_nav_dates", {})["安聯保單內基金（App）"] = "2026-12-17"
    snap["policy_valuation_dates"] = {
        "allianz": "2026-12-17",
        "time": "2026-12-18 11:42",
        "note": "安聯 App 2026-12-18 11:42 查詢（帳戶總價值 7,019,867；本月配息 5 筆 42,621）；畫面未標淨值日，依查詢日−1 推定 12/17",
    }
    sid = snap.setdefault("source_import_dates", {})
    for k in ("現金／銀行（Moneybook）", "證券部位", "保單 安聯 A/B（App）",
              "基金 國泰直購（富達/聯博/B11）", "Moneybook 明細", "保單 第一金人壽（App）",
              "基金 鉅亨＋國泰＋安聯", "保單 第一金"):
        sid[k] = TODAY

    sec = snap["securities"]
    sec_total = float(sec.get("total_market_value") or 0)
    sec["provisional"] = False

    ta = snap["insurance"] + sec_total + funds_total + cash
    snap["total_assets"] = round(ta, 2)
    snap["net_worth"] = round(ta - (snap.get("total_liabilities") or 0), 2)

    SNAP.write_text(json.dumps(snap, ensure_ascii=False, indent=1), encoding="utf-8")
    for c in chg:
        print("✅", c)
    print(f"✅ 證券 {sec_total:,.0f}（apply_securities_close 已寫）")
    print(f"✅ 總資產 {ta:,.2f}／淨值 {snap['net_worth']:,.2f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
