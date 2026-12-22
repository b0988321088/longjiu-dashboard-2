#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""apply_truth_20261222.py — 2026-12-22 真值日批次寫入（一次性工具）

來源（使用者 2026-12-22 提供）：
  1. 安聯 App「我的投資」12/22 18:23（A 4,837,876／B 2,322,892；逐檔 3+3 加總一致；本月累積配息/撥回 6 筆 52,464）
  2. 第一金人壽「我的帳戶表現」12/22（帳戶價值 1,834,625；累計已給付配息 188,982；投資總成本報酬率 −8.16%；
     總繳保費報酬率 含息 +1.18%／不含息 −8.27%；標的 FJ33 摩根多重收益(美元對沖)A 月配 100%）
  3. 國泰基金「總庫存損益」參考淨值日 2026/12/21（11,501,130＝富達 5,608,025／貝萊 B11 4,924,583／聯博 968,522）
  4. 鉅亨「帳戶總覽」12/21 台幣市值 678,643（成本 570,603、損益 +108,040、已配息 23,391、含息 23.03%）
     ＋一般申購 CSV 20 檔（淨值日 12/21）＋自由PAY 專頁截圖 3 檔（成本 310,000／市值 363,998）
     一般申購 314,645＝678,643−363,998；日圓列以差額法（314,645−台幣列 203,876−A36135 6,107）
  5. 證券：TWSE/TPEx 官方 12/22 收盤（apply_securities_close.py 已寫 2,433,000，與凱基截圖一致）
  6. 現金／信用卡：Moneybook ZIP 12/22（update_data 已寫：現金 2,217,422、信用卡 23,563、
     安聯配息 9,843 入帳；本檔另補租金 12/22 洲際W 33,000）
"""
import json
from pathlib import Path

BASE = Path(__file__).resolve().parent
SNAP = BASE / "snapshot.json"

A_FUNDS = {
    "USDEQ3490 安聯收益成長基金-AM穩定月收類股(美元)": 1297701,
    "USDEQ5440 摩根投資基金-多重收益基金-JPM多重收益(美元對沖)-A股(穩定月配)": 1956295,
    "USDEQ6550 PIMCO收益增長基金-M級別(月收息強化股份)": 1583880,
}
B_FUNDS = {
    "NTDEQ2640 元大台灣高股息優質龍頭基金-新台幣(B)配息": 235751,
    "NTDET0010 元大台灣卓越50": 862280,
    "USDEQ5440 摩根投資基金-多重收益基金-JPM多重收益(美元對沖)-A股(穩定月配)": 1224861,
}
A_TOTAL = sum(A_FUNDS.values())
B_TOTAL = sum(B_FUNDS.values())
FIRSTJIN = 1834625
FIRSTJIN_CUM_DIV = 188982

CATHAY = {
    "富達全球動能多元B股C月配息美元": 5608025,
    "貝萊德智慧數據收益成長B11-美元-強化穩定月配息": 4924583,
    "聯博全球多元收益AD美元月配": 968522,
}
CATHAY_TOTAL = sum(CATHAY.values())
CATHAY_NAV_DATE = "2026-12-21"

GEN = {
    "元大台灣卓越50ETF(0050)連結基金-台幣B配息": 42196,
    "台中銀台灣優息基金-B配息台幣": 40278,
    "安聯台灣科技基金": 2192,
    "安聯AI收益成長多重資產基金-B(月配)美元": 6107,
    "國泰台灣高股息基金B": 6094,
    "台新美日台半導體基金A-日圓": 104662,
    "路博邁台灣5G股票基金T月配級別(台幣)": 70128,
    "聯博-全球多元收益基金AD月配美元": 2899,
    "聯博-美國成長基金AP總報酬月配美元": 2904,
    "摩根基金-JPM多重收益美元對沖A穩定月配": 2916,
    "貝萊德世界黃金A2美元": 2892,
    "貝萊德全球股票收益A6美元穩定配息": 2978,
    "貝萊德世界科技A10美元總報酬穩定配息": 3763,
    "貝萊德世界能源A10美元總報酬穩定配息": 5295,
    "貝萊德世界健康科學A10美元總報酬穩定配息": 5066,
    "貝萊德世界黃金A10美元總報酬穩定配息": 2296,
    "貝萊德全球智慧數據股票入息A11美元強化穩定配息": 2925,
    "富達全球動能多元基金A股C月配美元": 2820,
    "安聯收益成長AMg7月收總收益美元": 3278,
    "M&G入息基金A(美元避險月配)F": 2956,
}
GEN_UNITS = {
    "A05144": {"單位數": 909.2, "淨值": 46.41, "淨值日": "2026-12-21", "現值": 42196},
    "A17030": {"單位數": 1912.52, "淨值": 21.06, "淨值日": "2026-12-21", "現值": 40278},
    "A36004": {"單位數": 4.1, "淨值": 534.61, "淨值日": "2026-12-21", "現值": 2192},
    "A36135": {"單位數": 16.2, "淨值": 11.42, "淨值日": "2026-12-18", "現值": 6107},
    "A37170": {"單位數": 145.0, "淨值": 42.03, "淨值日": "2026-12-21", "現值": 6094},
    "A49015": {"單位數": 1574.14, "淨值": 44.55, "淨值日": "2026-12-21", "現值": 70128},
    "A47219": {"單位數": 31727.8, "淨值": 16.2821, "淨值日": "2026-12-18", "現值": 104662},
    "B03629": {"單位數": 10.118, "淨值": 8.68, "淨值日": "2026-12-21", "現值": 2899},
    "B03870": {"單位數": 1.303, "淨值": 67.5, "淨值日": "2026-12-21", "現值": 2904},
    "B08291": {"單位數": 1.263, "淨值": 69.94, "淨值日": "2026-12-21", "現值": 2916},
    "B09006": {"單位數": 0.96, "淨值": 91.24, "淨值日": "2026-12-21", "現值": 2892},
    "B09261": {"單位數": 4.84, "淨值": 18.64, "淨值日": "2026-12-21", "現值": 2978},
    "B09460": {"單位數": 6.28, "淨值": 18.15, "淨值日": "2026-12-21", "現值": 3763},
    "B09461": {"單位數": 13.19, "淨值": 12.16, "淨值日": "2026-12-21", "現值": 5295},
    "B09462": {"單位數": 15.03, "淨值": 10.21, "淨值日": "2026-12-21", "現值": 5066},
    "B09463": {"單位數": 2.82, "淨值": 24.66, "淨值日": "2026-12-21", "現值": 2296},
    "B09557": {"單位數": 8.85, "淨值": 10.01, "淨值日": "2026-12-21", "現值": 2925},
    "B14445": {"單位數": 7.78, "淨值": 10.98, "淨值日": "2026-12-21", "現值": 2820},
    "B20186": {"單位數": 12.4, "淨值": 8.0087, "淨值日": "2026-12-21", "現值": 3278},
    "B31138": {"單位數": 1.2, "淨值": 74.6274, "淨值日": "2026-12-21", "現值": 2956},
}
FREEPAY = {
    "A05143 元大台灣卓越50ETF(0050)連結基金-台幣A不配息": 97755,
    "A09012 統一奔騰基金": 69208,
    "A49038 路博邁台灣5G股票基金T累積級別(台幣)": 197035,
}
FREEPAY_UNITS = {
    "A05143": {"單位數": 1715.3, "淨值": 56.99, "淨值日": "2026-12-21", "現值": 97755},
    "A09012": {"單位數": 125.54, "淨值": 551.28, "淨值日": "2026-12-21", "現值": 69208},
    "A49038": {"單位數": 2639.8, "淨值": 74.64, "淨值日": "2026-12-21", "現值": 197035},
}
GEN_TOTAL = sum(GEN.values())
FREEPAY_TOTAL = sum(FREEPAY.values())
HENG_TOTAL = GEN_TOTAL + FREEPAY_TOTAL
TODAY = "2026-12-22"
ASOF_FUND = "2026-12-21"
ASOF_ALLIANZ = "2026-12-21"
ASOF_FIRSTJIN = "2026-12-21"
RENT_ADD = {"2026-12-22": {"洲際W": 33000}}


def main() -> int:
    snap = json.loads(SNAP.read_text(encoding="utf-8"))
    chg = []
    from asset_sync import SYNONYM_GROUPS as G

    def setg(g, v):
        snap[g] = v
        for k in G[g]:
            snap[k] = v

    assert A_TOTAL == 4837876, A_TOTAL
    assert B_TOTAL == 2322892, B_TOTAL
    assert CATHAY_TOTAL == 11501130, CATHAY_TOTAL
    assert GEN_TOTAL == 314645, GEN_TOTAL
    assert FREEPAY_TOTAL == 363998, FREEPAY_TOTAL
    assert HENG_TOTAL == 678643, HENG_TOTAL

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
        "2026-12-22 截圖：安聯 App「我的投資」12/22 18:23 總價值 7,160,768"
        "（A 4,837,876 −1.98%／B 2,322,892 −10.79%，逐檔 3+3 加總＝總值 ✓，本月累積配息/撥回 6 筆 52,464）；"
        "第一金人壽 12/22 帳戶價值 1,834,625（累計已給付配息 188,982）。")
    snap["allianz_a_update_20261222"] = {"總值": A_TOTAL, "逐檔": A_FUNDS, "as_of": ASOF_ALLIANZ,
                                         "查詢": "2026-12-22 18:23"}
    snap["allianz_b_update_20261222"] = {"總值": B_TOTAL, "逐檔": B_FUNDS, "as_of": ASOF_ALLIANZ,
                                         "查詢": "2026-12-22 18:23"}
    snap["allianz_note_20261222"] = (
        "2026-12-22 18:23 安聯 App「我的投資」：總價值 7,160,768＝A 4,837,876（−1.98%）+ B 2,322,892（−10.79%）；"
        "本月累積配息/撥回 6 筆 52,464（不變，含 12/22 MB 入帳 9,843）。"
        "逐檔 A：3490 1,297,701（+3.83%）／5440 1,956,295（−1.49%）／6550 1,583,880（+1.02%）；"
        "B：2640 235,751（−34.79%）／T0010 862,280（−14.58%）／5440 1,224,861（−0.65%）。"
        "vs 12/21 之 7,071,431：+89,337（元大卓越50 +29,110、摩根 +37,163 → 對應 12/21 台股 +2.82% 淨值 T-1）。"
        "畫面未標淨值日；依前例推定 2026-12-21。")
    snap["allianz_risk_profile"] = {"type": "積極型", "valid_until": "116/01/21",
                                    "source": "安聯 APP 2026-12-22 18:23 截圖",
                                    "note": "帳戶總價值 7,160,768 = 保單A 4,837,876（-1.98%）+ 保單B 2,322,892（-10.79%）；本月累積配息/撥回 6 筆 52,464；逐檔合計＝頁首 ✓（A 3 檔／B 3 檔）"}

    # ② 第一金
    setg("firstjin_total", FIRSTJIN)
    snap["firstjin_as_of"] = ASOF_FIRSTJIN
    snap["firstjin_cum_dividend"] = FIRSTJIN_CUM_DIV
    fd = snap.setdefault("firstjin_detail", {})
    fd["base_value_before_dividend"] = FIRSTJIN
    snap["firstjin_note_20261222"] = (
        "2026-12-22 第一金人壽『我的帳戶表現』：帳戶價值 1,834,625（vs 12/21 之 1,832,905，+1,720）；"
        "累計已給付配息/撥回 188,982（不變）；投資總成本報酬率 −8.16%（12/21 −8.24%）、"
        "總繳保費報酬率 含息 +1.18%／不含息 −8.27%；標的 FJ33 摩根投資基金-多重收益(美元對沖)-A股(每月派息) 100%，"
        "投報率 不含息 −0.03%／含息 +0.52%。驗算：1,834,625/2,000,000−1=−8.27% ✓；(1,834,625+188,982)/2,000,000=+1.18% ✓。")
    snap["firstjin_confirmed_20261222"] = {
        "保單帳戶價值": FIRSTJIN, "累計已給付配息": FIRSTJIN_CUM_DIV,
        "投資總成本報酬率": -8.16, "含息": 1.18, "不含息": -8.27,
        "標的": "FJ33-摩根投資基金-多重收益基金-JPM多重收益(美元對沖)-A股(每月派息)",
        "標的投報率_不含息": -0.03, "標的投報率_含息": 0.52,
        "來源": "第一金人壽『我的帳戶表現』截圖（使用者 2026-12-22 提供）",
        "驗算": "1,834,625 + 188,982 = 2,023,607 vs 總繳保費 2,000,000 → 含息 +1.18% ✓",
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
    snap["funds_cathay_detail_20261222"] = {
        "富達全球動能多元B股C月配息美元": {"代號": "0002B021", "單位數": 15744.5, "淨值USD": 10.81, "淨值日": CATHAY_NAV_DATE,
                                  "本金": 6000000, "現值": 5608025, "配息累計": 194448, "不含息_pct": -6.53, "含息_pct": -3.29, "含息_twd": -197527},
        "貝萊德智慧數據收益成長B11-美元-強化穩定月配息": {"代號": "0040B024", "單位數": 15503.76, "淨值USD": 9.64, "淨值日": CATHAY_NAV_DATE,
                                          "本金": 5000000, "現值": 4924583, "配息累計": 127980, "不含息_pct": -1.51, "含息_pct": 1.05, "含息_twd": 52563},
        "聯博全球多元收益AD美元月配": {"代號": "00120135", "單位數": 3386.37, "淨值USD": 8.68, "淨值日": CATHAY_NAV_DATE,
                             "本金": 1000000, "現值": 968522, "配息累計": 27578, "不含息_pct": -3.15, "含息_pct": -0.39, "含息_twd": -3900},
    }
    snap["funds_cathay_note_20261222"] = (
        "國泰基金頁『總庫存損益』截圖（參考淨值日 2026/12/21）：總參考現值 11,501,130、本金 12,000,000、"
        "總投資損益 −498,870、現持有基金配息 350,006、不含息 −4.16%／含息 −1.24%。"
        "vs 12/18 淨值 11,480,569（+20,561）。")

    # ④ 鉅亨（一般申購逐檔＋自由Pay 逐檔＋平台總覽權威）
    fb["一般申購"] = dict(GEN)
    fb["一般申購_平台小計"] = GEN_TOTAL
    fb["自由Pay"] = dict(FREEPAY)
    fb["自由Pay_小計"] = FREEPAY_TOTAL
    fb["平台小計"] = HENG_TOTAL
    fb["鉅亨平台合計"] = HENG_TOTAL
    fb["note_date"] = TODAY
    fb["note"] = (
        "2026-12-22 截圖（鉅亨淨值日 12-21、國泰淨值日 12-21）：國泰直購 11,501,130（富達 5,608,025／貝萊 B11 4,924,583／"
        "聯博 968,522；本金 12,000,000、不含息 −4.16%、已配息 350,006、含息 −1.24%）。"
        "鉅亨平台總覽 678,643＝一般申購 314,645（CSV 20 檔）＋自由Pay 363,998（截圖 3 檔，逐檔已補齊）。"
        "前值（12-18 淨值）：國泰 11,480,569／鉅亨 668,195（自由Pay 差額法 357,436）。")
    snap["funds_heng"] = HENG_TOTAL
    snap["funds_heng_platform_total"] = HENG_TOTAL
    snap["funds_heng_total_20261221"] = HENG_TOTAL
    snap["funds_heng_total_20261221_note"] = (
        "2026-12-22 帳戶總覽截圖（淨值日 12-21）：台幣市值 678,643／約當成本 570,603／損益 +108,040（+18.93%）／"
        "已配息 23,391（含息 +23.03%、不含息 +18.93%）。幣別明細：台幣 567,874／美元 185 USD（≈6,107）／"
        "日圓 516,596 JPY（差額法 ≈104,662）。一般申購 314,645＋自由Pay 363,998。")
    snap["fund_general"] = GEN_TOTAL
    snap["fund_freepay"] = FREEPAY_TOTAL
    snap["fund_freepay_as_of"] = "2026-12-21（自由PAY 專頁：市值 363,998／成本 310,000／損益 53,998／已Pay 5,096／含Pay +19.06%）"
    snap["fund_freepay_note"] = (
        "自由Pay＝363,998（2026-12-22 自由PAY 專頁截圖，淨值日 12/21；成本 310,000、損益 +53,998、含Pay 19.06%）；"
        "逐檔 A05143 97,755（淨值 56.99）／A09012 69,208（551.28）／A49038 197,035（74.64）。")
    snap["anue_account"] = {
        "total_mv": HENG_TOTAL, "total_cost": 570603, "total_pl": 108040, "dividend": 23391,
        "as_of": ASOF_FUND,
        "note": "帳戶總覽截圖＋自由PAY 專頁（2026-12-22 提供，淨值日 12/21）：台幣市值 678,643／成本 570,603／"
                "損益 +108,040(+18.93%)／已配息 23,391(+含息 23.03%)；一般申購 314,645＋自由Pay 363,998；"
                "幣別：台幣 567,874／美元 185 USD／日圓 516,596 JPY。總資產變化(1Y) +309,556 (+83.87%)。",
    }
    snap["funds_stale_notice"] = (
        "2026-12-22：鉅亨一般申購 314,645（CSV 20 檔，淨值日 12-21）＋自由Pay 363,998（自由PAY 專頁 3 檔，淨值日 12-21）"
        "＝678,643，與平台總覽一致（差額法僅用於日圓列 104,662：314,645−台幣列 203,876−A36135 6,107）。")

    for h in snap.get("fund_holdings", []):
        c = h.get("code")
        if c in GEN_UNITS:
            h["value"] = GEN_UNITS[c]["現值"]
            h["market_value"] = GEN_UNITS[c]["現值"]

    ud = snap.get("funds_units_detail") or {}
    ud["國泰直購"] = {
        "富達全球動能多元B股C月配息美元": {"代號": "0002B021", "單位數": 15744.5, "淨值USD": 10.81, "淨值日": CATHAY_NAV_DATE, "現值": 5608025},
        "貝萊德智慧數據收益成長B11-美元-強化穩定月配息": {"代號": "0040B024", "單位數": 15503.76, "淨值USD": 9.64, "淨值日": CATHAY_NAV_DATE, "現值": 4924583},
        "聯博全球多元收益AD美元月配": {"代號": "00120135", "單位數": 3386.37, "淨值USD": 8.68, "淨值日": CATHAY_NAV_DATE, "現值": 968522},
    }
    ud["一般申購"] = dict(GEN_UNITS)
    ud["自由Pay"] = dict(FREEPAY_UNITS)
    ud["as_of"] = ASOF_FUND
    snap["funds_units_detail"] = ud

    funds_total = CATHAY_TOTAL + HENG_TOTAL
    setg("funds_total", funds_total)
    chg.append(f"國泰直購 {CATHAY_TOTAL:,}／鉅亨 {HENG_TOTAL:,}／基金總 {funds_total:,}")

    # ⑤ 租金入帳（洲際W 12/22 33,000）
    rr = snap.setdefault("rent_received_records", {})
    for d, items in RENT_ADD.items():
        rr[d] = dict(items)
    _dec = sum(v for d, items in rr.items() if d.startswith("2026-12") for v in items.values())
    snap["rent_monthly_actual"] = _dec
    chg.append(f"租金 12 月實收 {_dec:,}（12/22 洲際W 33,000 已入帳）")

    # ⑥ 淨值日／匯入日
    fnd = snap.setdefault("fund_nav_dates", {})
    fnd["國泰直購（富達/聯博/B11）"] = CATHAY_NAV_DATE
    fnd["鉅亨（一般申購＋自由Pay）"] = ASOF_FUND
    fnd["安聯保單內基金（App）"] = ASOF_ALLIANZ
    fnd["第一金（FJXX 摩根多重收益）"] = ASOF_FIRSTJIN
    fnd["證券"] = TODAY
    snap["policy_valuation_dates"] = {
        "allianz": ASOF_ALLIANZ, "firstjin": ASOF_FIRSTJIN, "time": "2026-12-22 18:23",
        "note": "安聯 App 2026-12-22 18:23 查詢（A 4,837,876／B 2,322,892；本月配息 6 筆 52,464）；第一金 12/22（1,834,625）；畫面未標淨值日，依前例推定 2026-12-21",
    }
    snap["funds_asof"] = ("2026-12-22 截圖：安聯 12-22 18:23／第一金 12-22（推定淨值日 12-21）；"
                          "國泰直購＋鉅亨（一般申購、自由Pay）淨值日 12-21；證券 12-22 收盤")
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
    print(f"✅ 證券 {sec_total:,.0f}（apply_securities_close 已寫 12/22 收盤）")
    print(f"✅ 現金 {snap['cash_total']:,.0f}／信用卡未繳 {snap.get('credit_card_pending')}")
    print(f"✅ 總資產 {ta:,.2f}／負債 {snap.get('total_liabilities')}／淨值 {snap['net_worth']:,.2f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
