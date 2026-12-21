#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""apply_truth_20261221.py — 2026-12-21 真值日批次寫入（一次性工具）

來源（使用者 2026-12-21 提供）：
  1. 安聯 App「我的投資」12/21 14:32（A 4,800,300／B 2,271,131，逐檔 3+3 檔加總一致；本月累積配息/撥回 6 筆 52,464）
  2. 第一金人壽「我的帳戶表現」12/21 14:16（帳戶價值 1,832,905；累計已給付配息 188,982；總繳保費報酬率 含息 +1.09%／不含息 −8.35%）
  3. 國泰基金「總庫存損益」參考淨值日 2026/12/18（11,480,569＝富達 5,611,240／貝萊 B11 4,900,693／聯博 AD 968,636）
  4. 鉅亨「帳戶總覽」台幣市值 668,195（截圖）＋一般申購 CSV 20 檔（淨值日 12/18）：
     一般申購 310,759＝台幣 18 檔 200,075＋安聯AI USD 183.06×33.1175=6,062＋台新日圓差額法 104,622（＝668,195−557,511−6,062）
     自由Pay 差額法＝668,195−310,759＝357,436（逐檔停在 12-14 的 337,541，已於 funds_stale_notice 點名）
  5. 證券：TWSE 官方 12/21 收盤（apply_securities_close.py 已寫 2,480,380，與凱基截圖完全一致）
  6. 現金／信用卡：Moneybook ZIP 2026-11-21–12-21（update_data 已寫：現金 2,248,821、信用卡 31,031）
"""
import json
from pathlib import Path

BASE = Path(__file__).resolve().parent
SNAP = BASE / "snapshot.json"

A_FUNDS = {
    "USDEQ3490 安聯收益成長基金-AM穩定月收類股(美元)": 1287404,
    "USDEQ5440 摩根投資基金-多重收益基金-JPM多重收益(美元對沖)-A股(穩定月配)": 1933441,
    "USDEQ6550 PIMCO收益增長基金-M級別(月收息強化股份)": 1579455,
}
B_FUNDS = {
    "NTDEQ2640 元大台灣高股息優質龍頭基金-新台幣(B)配息": 227409,
    "NTDET0010 元大台灣卓越50": 833170,
    "USDEQ5440 摩根投資基金-多重收益基金-JPM多重收益(美元對沖)-A股(穩定月配)": 1210552,
}
A_TOTAL = sum(A_FUNDS.values())
B_TOTAL = sum(B_FUNDS.values())
FIRSTJIN = 1832905
FIRSTJIN_CUM_DIV = 188982

CATHAY = {
    "富達全球動能多元B股C月配息美元": 5611240,
    "貝萊德智慧數據收益成長B11-美元-強化穩定月配息": 4900693,
    "聯博全球多元收益AD美元月配": 968636,
}
CATHAY_TOTAL = sum(CATHAY.values())
CATHAY_NAV_DATE = "2026-12-18"

GEN = {
    "元大台灣卓越50ETF(0050)連結基金-台幣B配息": 40941,
    "台中銀台灣優息基金-B配息台幣": 39245,
    "安聯台灣科技基金": 2181,
    "安聯AI收益成長多重資產基金-B(月配)美元": 6062,
    "國泰台灣高股息基金B": 6032,
    "台新美日台半導體基金A-日圓": 104622,
    "路博邁台灣5G股票基金T月配級別(台幣)": 68916,
    "聯博-全球多元收益基金AD月配美元": 2902,
    "聯博-美國成長基金AP總報酬月配美元": 2893,
    "摩根基金-JPM多重收益美元對沖A穩定月配": 2910,
    "貝萊德世界黃金A2美元": 2856,
    "貝萊德全球股票收益A6美元穩定配息": 2949,
    "貝萊德世界科技A10美元總報酬穩定配息": 3723,
    "貝萊德世界能源A10美元總報酬穩定配息": 5229,
    "貝萊德世界健康科學A10美元總報酬穩定配息": 5067,
    "貝萊德世界黃金A10美元總報酬穩定配息": 2268,
    "貝萊德全球智慧數據股票入息A11美元強化穩定配息": 2907,
    "富達全球動能多元基金A股C月配美元": 2821,
    "安聯收益成長AMg7月收總收益美元": 3261,
    "M&G入息基金A(美元避險月配)F": 2974,
}
GEN_UNITS = {
    "A05144": {"單位數": 909.2, "淨值": 45.03, "淨值日": "2026-12-18", "現值": 40941},
    "A17030": {"單位數": 1912.52, "淨值": 20.52, "淨值日": "2026-12-18", "現值": 39245},
    "A36004": {"單位數": 4.1, "淨值": 531.98, "淨值日": "2026-12-18", "現值": 2181},
    "A36135": {"單位數": 16.2, "淨值": 11.3, "淨值日": "2026-12-17", "現值": 6062},
    "A37170": {"單位數": 145.0, "淨值": 41.6, "淨值日": "2026-12-18", "現值": 6032},
    "A49015": {"單位數": 1574.14, "淨值": 43.78, "淨值日": "2026-12-18", "現值": 68916},
    "A47219": {"單位數": 31727.8, "淨值": 16.1246, "淨值日": "2026-12-17", "現值": 104622},
    "B03629": {"單位數": 10.118, "淨值": 8.66, "淨值日": "2026-12-18", "現值": 2902},
    "B03870": {"單位數": 1.303, "淨值": 67.05, "淨值日": "2026-12-18", "現值": 2893},
    "B08291": {"單位數": 1.263, "淨值": 69.56, "淨值日": "2026-12-18", "現值": 2910},
    "B09006": {"單位數": 0.96, "淨值": 89.82, "淨值日": "2026-12-18", "現值": 2856},
    "B09261": {"單位數": 4.84, "淨值": 18.4, "淨值日": "2026-12-18", "現值": 2949},
    "B09460": {"單位數": 6.28, "淨值": 17.9, "淨值日": "2026-12-18", "現值": 3723},
    "B09461": {"單位數": 13.19, "淨值": 11.97, "淨值日": "2026-12-18", "現值": 5229},
    "B09462": {"單位數": 15.03, "淨值": 10.18, "淨值日": "2026-12-18", "現值": 5067},
    "B09463": {"單位數": 2.82, "淨值": 24.28, "淨值日": "2026-12-18", "現值": 2268},
    "B09557": {"單位數": 8.85, "淨值": 9.92, "淨值日": "2026-12-18", "現值": 2907},
    "B14445": {"單位數": 7.78, "淨值": 10.95, "淨值日": "2026-12-18", "現值": 2821},
    "B20186": {"單位數": 12.4, "淨值": 7.9417, "淨值日": "2026-12-18", "現值": 3261},
    "B31138": {"單位數": 1.2, "淨值": 74.824, "淨值日": "2026-12-18", "現值": 2974},
}
GEN_TOTAL = sum(GEN.values())
FREEPAY_STALE = 337541
FREEPAY_TOTAL = 357436          # 差額法：668,195 − 310,759
HENG_TOTAL = 668195
TODAY = "2026-12-21"
ASOF_FUND = "2026-12-18"
ASOF_ALLIANZ = "2026-12-18"
ASOF_FIRSTJIN = "2026-12-18"


def main() -> int:
    snap = json.loads(SNAP.read_text(encoding="utf-8"))
    chg = []
    from asset_sync import SYNONYM_GROUPS as G

    def setg(g, v):
        snap[g] = v
        for k in G[g]:
            snap[k] = v

    assert A_TOTAL == 4800300, A_TOTAL
    assert B_TOTAL == 2271131, B_TOTAL
    assert CATHAY_TOTAL == 11480569, CATHAY_TOTAL
    assert GEN_TOTAL == 310759, GEN_TOTAL
    assert GEN_TOTAL + FREEPAY_TOTAL == HENG_TOTAL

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
        "2026-12-21 截圖：安聯 App「我的投資」12/21 14:32 總價值 7,071,431"
        "（A 4,800,300 −2.74%／B 2,271,131 −12.78%，逐檔 3+3 加總＝總值 ✓，本月累積配息/撥回 6 筆 52,464）；"
        "第一金人壽 12/21 14:16 帳戶價值 1,832,905（累計已給付配息 188,982）。")
    snap["allianz_a_update_20261221"] = {"總值": A_TOTAL, "逐檔": A_FUNDS, "as_of": ASOF_ALLIANZ,
                                         "查詢": "2026-12-21 14:32"}
    snap["allianz_b_update_20261221"] = {"總值": B_TOTAL, "逐檔": B_FUNDS, "as_of": ASOF_ALLIANZ,
                                         "查詢": "2026-12-21 14:32"}
    snap["allianz_note_20261221"] = (
        "2026-12-21 14:32 安聯 App「我的投資」：總價值 7,071,431＝A 4,800,300（−2.74%）+ B 2,271,131（−12.78%）；"
        "本月累積配息/撥回 6 筆 52,464（vs 12/18 之 5 筆 42,621，+1 筆 9,843）。"
        "逐檔 A：3490 1,287,404（+4.59%）／5440 1,933,441（−2.64%）／6550 1,579,455（+1.30%）；"
        "B：2640 227,409（−37.10%）／T0010 833,170（−17.46%）／5440 1,210,552（−1.81%）。"
        "畫面未標淨值日；查詢 12/21 14:32 → 依前例推定前一交易日 2026-12-18。")

    # ② 第一金
    setg("firstjin_total", FIRSTJIN)
    snap["firstjin_as_of"] = ASOF_FIRSTJIN
    snap["firstjin_cum_dividend"] = FIRSTJIN_CUM_DIV
    fd = snap.setdefault("firstjin_detail", {})
    fd["base_value_before_dividend"] = FIRSTJIN
    snap["firstjin_note_20261221"] = (
        "2026-12-21 14:16 第一金人壽『我的帳戶表現』：帳戶價值 1,832,905（vs 12/18 之 1,814,970，+17,935）；"
        "累計已給付配息/撥回 188,982（不變）；投資總成本報酬率 −8.24%（12/18 −9.14%）、"
        "總繳保費報酬率 含息 +1.09%／不含息 −8.35%；標的 FJ33 摩根投資基金-多重收益(美元對沖)-A股(每月派息) "
        "100%，投報率 不含息 −0.38%／含息 +0.17%。頁面未顯示資料時間，as_of 依前例推定 2026-12-18。")
    snap["firstjin_confirmed_20261221"] = {
        "保單帳戶價值": FIRSTJIN, "累計已給付配息": FIRSTJIN_CUM_DIV,
        "投資總成本報酬率": -8.24, "含息": 1.09, "不含息": -8.35,
        "標的": "FJ33-摩根投資基金-多重收益基金-JPM多重收益(美元對沖)-A股(每月派息)",
        "標的投報率_不含息": -0.38, "標的投報率_含息": 0.17,
        "來源": "第一金人壽『我的帳戶表現』12/21 14:16 截圖（使用者 2026-12-21 提供）",
        "驗算": "1,832,905 + 188,982 = 2,021,887 vs 總繳保費 2,000,000 → 含息 +1.09% ✓",
    }

    fj = FIRSTJIN
    snap["insurance"] = A_TOTAL + B_TOTAL + fj
    setg("insurance_total", snap["insurance"])
    chg.append(f"安聯 A {A_TOTAL:,}／B {B_TOTAL:,}／第一金 {fj:,}／保險總 {snap['insurance']:,}")

    # ③ 國泰直購
    fb = snap.setdefault("funds_breakdown", {})
    fb["國泰直購"] = dict(CATHAY)
    fb["國泰直購_小計"] = CATHAY_TOTAL
    for key in ("funds_cathay_breakdown", "fund_breakdown_cathay"):
        snap[key] = dict(CATHAY)
    setg("funds_cathay", CATHAY_TOTAL)
    snap["funds_cathay_detail_20261221"] = {
        "富達全球動能多元B股C月配息美元": {"代號": "0002B021", "單位數": 15744.5, "淨值USD": 10.79, "淨值日": CATHAY_NAV_DATE,
                                  "本金": 6000000, "現值": 5611240, "配息累計": 194448, "不含息_pct": -6.48, "含息_pct": -3.24, "含息_twd": -194312},
        "貝萊德智慧數據收益成長B11-美元-強化穩定月配息": {"代號": "0040B024", "單位數": 15503.76, "淨值USD": 9.57, "淨值日": CATHAY_NAV_DATE,
                                          "本金": 5000000, "現值": 4900693, "配息累計": 127980, "不含息_pct": -1.99, "含息_pct": 0.57, "含息_twd": 28673},
        "聯博全球多元收益AD美元月配": {"代號": "00120135", "單位數": 3386.37, "淨值USD": 8.66, "淨值日": CATHAY_NAV_DATE,
                             "本金": 1000000, "現值": 968636, "配息累計": 27578, "不含息_pct": -3.14, "含息_pct": -0.38, "含息_twd": -3786},
    }
    snap["funds_cathay_note_20261221"] = (
        "國泰基金頁『總庫存損益』截圖（參考淨值日 2026/12/18）：總參考現值 11,480,569、本金 12,000,000、"
        "總投資損益 −519,431、現持有基金配息 350,006、不含息 −4.33%／含息 −1.41%。"
        "vs 12/17 淨值 11,357,756（+122,813）。")

    # ④ 鉅亨（一般申購逐檔＋平台總覽權威）
    fb["一般申購"] = dict(GEN)
    fb["一般申購_平台小計"] = GEN_TOTAL
    fb["自由Pay_小計"] = FREEPAY_TOTAL
    fb["平台小計"] = HENG_TOTAL
    fb["鉅亨平台合計"] = HENG_TOTAL
    fb["note_date"] = TODAY
    fb["note"] = (
        "2026-12-21 截圖（鉅亨淨值日 12-18、國泰淨值日 12-18）：國泰直購 11,480,569（富達 5,611,240／貝萊 B11 4,900,693／"
        "聯博 AD 968,636；本金 12,000,000、不含息 −4.33%、已配息 350,006、含息 −1.41%）。"
        "鉅亨平台總覽 668,195＝一般申購 310,759（CSV 20 檔）＋自由Pay 357,436（差額法；逐檔停 12-14 之 337,541）。"
        "前值（12-18 淨值）：國泰 11,357,756（12-17 淨值）／鉅亨 631,505（12-14 淨值）。")
    snap["funds_heng"] = HENG_TOTAL
    snap["funds_heng_platform_total"] = HENG_TOTAL
    snap["funds_heng_total_20261218"] = HENG_TOTAL
    snap["funds_heng_total_20261218_note"] = (
        "2026-12-21 帳戶總覽截圖（淨值日 12-18）：台幣市值 668,195／約當成本 570,603／損益 +97,592（+17.1%）／"
        "已配息 23,392（含息 +21.2%）。幣別明細：台幣 557,511／美元 183.06 USD（≈6,062）／日圓 511,598 JPY（差額法 ≈104,622）。"
        "一般申購 310,759＋自由Pay 357,436。")
    snap["fund_general"] = GEN_TOTAL
    snap["fund_freepay"] = FREEPAY_TOTAL
    snap["funds_stale_notice"] = (
        "2026-12-21：一般申購逐檔 310,759（CSV 20 檔，淨值日 12-18）＋自由Pay 逐檔 337,541（停 12-14）＝648,300，"
        "平台總覽權威值 668,195（funds_heng_total_20261218）→ 自由Pay 差額法 357,436 已補上總額，逐檔待補（差 19,895）。"
        "台新美日台半導體日圓列以差額法 104,622（668,195 − 557,511 − 6,062）。")

    for h in snap.get("fund_holdings", []):
        c = h.get("code")
        if c in GEN_UNITS:
            h["value"] = GEN_UNITS[c]["現值"]
            h["market_value"] = GEN_UNITS[c]["現值"]

    # 單位數細節：國泰直購＋一般申購（自由Pay 沿用 12-14）
    ud = snap.get("funds_units_detail") or {}
    ud["國泰直購"] = {
        "富達全球動能多元B股C月配息美元": {"代號": "0002B021", "單位數": 15744.5, "淨值USD": 10.79, "淨值日": CATHAY_NAV_DATE, "現值": 5611240},
        "貝萊德智慧數據收益成長B11-美元-強化穩定月配息": {"代號": "0040B024", "單位數": 15503.76, "淨值USD": 9.57, "淨值日": CATHAY_NAV_DATE, "現值": 4900693},
        "聯博全球多元收益AD美元月配": {"代號": "00120135", "單位數": 3386.37, "淨值USD": 8.66, "淨值日": CATHAY_NAV_DATE, "現值": 968636},
    }
    ud["一般申購"] = dict(GEN_UNITS)
    ud["as_of"] = ASOF_FUND
    snap["funds_units_detail"] = ud

    funds_total = CATHAY_TOTAL + HENG_TOTAL
    setg("funds_total", funds_total)
    chg.append(f"國泰直購 {CATHAY_TOTAL:,}／鉅亨 {HENG_TOTAL:,}／基金總 {funds_total:,}")

    # ⑤ 淨值日／匯入日
    fnd = snap.setdefault("fund_nav_dates", {})
    fnd["國泰直購（富達/聯博/B11）"] = CATHAY_NAV_DATE
    fnd["鉅亨（一般申購＋自由Pay）"] = ASOF_FUND
    fnd["安聯保單內基金（App）"] = ASOF_ALLIANZ
    fnd["第一金（FJXX 摩根多重收益）"] = ASOF_FIRSTJIN
    fnd["證券"] = TODAY
    snap["policy_valuation_dates"] = {
        "allianz": ASOF_ALLIANZ, "firstjin": ASOF_FIRSTJIN, "time": "2026-12-21 14:32",
        "note": "安聯 App 2026-12-21 14:32 查詢（A 4,800,300／B 2,271,131；本月配息 6 筆 52,464）；第一金 12/21 14:16（1,832,905）；畫面未標淨值日，依前例推定 2026-12-18",
    }
    snap["funds_asof"] = ("2026-12-21 截圖：安聯 12-21 14:32／第一金 12-21 14:16（推定淨值日 12-18）；"
                          "國泰直購＋鉅亨一般申購淨值日 12-18（自由Pay 逐檔停 12-14）；證券 12-21 收盤")
    sid = snap.setdefault("source_import_dates", {})
    for k in ("現金／銀行（Moneybook）", "證券部位", "證券 凱基", "保單 安聯 A/B（App）", "保單 第一金人壽（App）",
              "保單 第一金", "基金 國泰直購（富達/聯博/B11）", "基金 鉅亨（一般申購＋自由Pay）",
              "基金 鉅亨/國泰", "基金 鉅亨＋國泰＋安聯", "Moneybook 明細", "Moneybook 帳戶"):
        sid[k] = TODAY

    sec = snap["securities"]
    sec_total = float(sec.get("total_market_value") or 0)
    sec["provisional"] = False

    snap["last_updated"] = TODAY

    ta = snap["insurance"] + sec_total + funds_total + snap["cash_total"]
    snap["total_assets"] = round(ta, 2)
    snap["net_worth"] = round(ta - (snap.get("total_liabilities") or 0), 2)

    SNAP.write_text(json.dumps(snap, ensure_ascii=False, indent=1), encoding="utf-8")
    for c in chg:
        print("✅", c)
    print(f"✅ 證券 {sec_total:,.0f}（apply_securities_close 已寫）")
    print(f"✅ 現金 {snap['cash_total']:,.0f}／信用卡未繳 {snap.get('credit_card_pending')}")
    print(f"✅ 總資產 {ta:,.2f}／淨值 {snap['net_worth']:,.2f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
