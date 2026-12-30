#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""apply_truth_20261230.py — 2026-12-30 真值批次（安聯 A/B、第一金、國泰直購、鉅亨、MB 現金）

來源（使用者 2026-12-30 提供）：
  1. 安聯 App「我的投資」截圖 12/30 09:01–09:02：A 4,852,465（−1.51%）／B 2,270,731（−12.79%），逐檔 3+3 加總＝表頭 ✓
     ⚠️ 畫面未顯示參考淨值日 → as_of 記查詢日 2026-12-30（advance note）
  2. 第一金人壽「我的帳戶表現」截圖：帳戶價值 1,856,349；累計已給付配息 188,982（不變）
     ⚠️ 畫面無資料時間 → as_of 記查詢日 2026-12-30
  3. 國泰人壽 App「基金」頁截圖（淨值日 2026/12/29）：11,600,804（富達 5,642,627／B11 4,984,372／聯博 973,805）
  4. 鉅亨「帳戶總覽」截圖 666,341 ＋ 一般申購 CSV（20 檔，淨值日 12/29）＋ 自由PAY 專頁 3 檔（355,861）
  5. Moneybook ZIP 20261230（11/29–12/29）：現金 2,059,416、信用卡 5 張 −17,758
"""
import csv
import io
import json
from pathlib import Path

BASE = Path(__file__).resolve().parent
SNAP = BASE / "snapshot.json"
CSV_GEN = Path(r"C:\Users\bot\AppData\Local\hermes\cache\documents\doc_783b9e5af2aa_帳戶總覽_一般申購 (57).csv")

TODAY = "2026-12-30"

# ── 安聯（截圖 12/30 09:01–09:02）────────────────────────────────────────────
A_TOTAL = 4852465
A_FUNDS = {
    "USDEQ3490 安聯收益成長基金-AM穩定月收類股(美元)": 1292679,
    "USDEQ5440 摩根投資基金-多重收益基金-JPM多重收益(美元對沖)-A股(穩定月配)": 1965404,
    "USDEQ6550 PIMCO收益增長基金-M級別(月收息強化股份)": 1594382,
}
B_TOTAL = 2270731
B_FUNDS = {
    "NTDEQ2640 元大台灣高股息優質龍頭基金-新台幣(B)配息": 217810,
    "NTDET0010 元大台灣卓越50": 822356,
    "USDEQ5440 摩根投資基金-多重收益基金-JPM多重收益(美元對沖)-A股(穩定月配)": 1230565,
}
ASOF_ALLIANZ = TODAY

# ── 第一金 ──────────────────────────────────────────────────────────────────
FIRSTJIN = 1856349
FIRSTJIN_CUM_DIV = 188982
ASOF_FIRSTJIN = TODAY

# ── 國泰直購 ────────────────────────────────────────────────────────────────
CATHAY = {
    "富達全球動能多元B股C月配息美元": 5642627,
    "貝萊德智慧數據收益成長B11-美元-強化穩定月配息": 4984372,
    "聯博全球多元收益AD美元月配": 973805,
}
CATHAY_TOTAL = sum(CATHAY.values())
CATHAY_NAV_DATE = "2026-12-29"

# ── 鉅亨自由Pay（12/29 淨值）───────────────────────────────────────────────
FREEPAY = {
    "A05143 元大台灣卓越50ETF(0050)連結基金-台幣A不配息": 95422,
    "A09012 統一奔騰基金": 66809,
    "A49038 路博邁台灣5G股票基金T累積級別(台幣)": 193630,
}
FREEPAY_UNITS = {
    "A05143": {"單位數": 1715.3, "淨值": 55.63, "淨值日": "2026-12-29", "現值": 95422, "成本": 100000, "損益": -4578},
    "A09012": {"單位數": 125.54, "淨值": 532.17, "淨值日": "2026-12-29", "現值": 66809, "成本": 100000, "損益": -33191},
    "A49038": {"單位數": 2639.8, "淨值": 73.35, "淨值日": "2026-12-29", "現值": 193630, "成本": 110000, "損益": 88726},
}
FREEPAY_TOTAL = sum(FREEPAY.values())
HENG_TOTAL = 666341
GEN_TOTAL = HENG_TOTAL - FREEPAY_TOTAL
ASOF_FUND = "2026-12-29"

# ── Moneybook 現金（12/29 截止）─────────────────────────────────────────────
CASH_TOTAL = 2059416
CC = {
    "玉山銀行 Unicard－正卡": -8676,
    "台北富邦 信用卡": -356,
    "永豐銀行 信用卡": -2518,
    "台新銀行 Richart卡(原@GoGo悠遊御璽)": -2642,
    "國泰世華 CUBE御璽卡Visa": -3566,
}
CC_TOTAL = sum(CC.values())
CASH_DELTA_DETAIL = {"敦南Richart數位一般帳戶": 93572, "臺幣綜存": 51513}


def num(x):
    x = ("" if x is None else str(x)).replace(",", "").replace('"', "").strip()
    if x in ("-", ""):
        return None
    return float(x)


def load_gen():
    rows = [r for r in csv.DictReader(io.open(CSV_GEN, encoding="utf-8-sig"))
            if r.get("基金代碼") and r.get("最新淨值日期")]
    gen, units = {}, {}
    for r in rows:
        code = r["基金代碼"]
        mv = num(r["約當市值"])
        units[code] = {"單位數": num(r["總單位數"]), "淨值": num(r["最新淨值"]),
                       "淨值日": r["最新淨值日期"].replace("/", "-"), "原幣市值": mv,
                       "幣別": r["計價幣別"], "名稱": r["基金名稱"]}
        gen[r["基金名稱"]] = mv
    return rows, gen, units


def main() -> int:
    snap = json.loads(SNAP.read_text(encoding="utf-8"))
    from asset_sync import SYNONYM_GROUPS as G
    from sot_targets import sync_pledge_pool_block

    def setg(g, v):
        snap[g] = v
        for k in G[g]:
            snap[k] = v

    rows, GEN_RAW, GEN_UNITS = load_gen()
    twd_sum = sum(num(r["約當市值"]) for r in rows if r["計價幣別"] == "台幣")
    usd_twd_sum = sum(num(r["約當市值"]) for r in rows
                      if r["計價幣別"] == "美元" and r["交易幣別"] == "台幣")
    a36135_twd = round(185.33 * 33.0125)
    a47219_twd = GEN_TOTAL - twd_sum - usd_twd_sum - a36135_twd
    GEN = {}
    for k, v in GEN_RAW.items():
        if k.startswith("安聯AI收益成長多重資產基金-B"):
            GEN[k] = a36135_twd
        elif k.startswith("台新美日台半導體基金A-日圓"):
            GEN[k] = int(round(a47219_twd))
        else:
            GEN[k] = int(round(v))
    assert sum(GEN.values()) == GEN_TOTAL, (sum(GEN.values()), GEN_TOTAL)
    assert sum(A_FUNDS.values()) == A_TOTAL, sum(A_FUNDS.values())
    assert sum(B_FUNDS.values()) == B_TOTAL, sum(B_FUNDS.values())
    assert CATHAY_TOTAL == 11600804, CATHAY_TOTAL
    assert FREEPAY_TOTAL == 355861, FREEPAY_TOTAL
    assert GEN_TOTAL == 310480, GEN_TOTAL
    assert CC_TOTAL == -17758, CC_TOTAL

    GEN_UNITS_OUT = {}
    for code, u in GEN_UNITS.items():
        name = u["名稱"]
        rec = {"單位數": u["單位數"], "淨值": u["淨值"], "淨值日": u["淨值日"], "現值": GEN[name]}
        if code == "A36135":
            rec["原幣現值"] = 185.33
            rec["匯率"] = 33.0125
        if code == "A47219":
            rec["原幣現值"] = 508318
            rec["匯率"] = round(a47219_twd / 508318, 5)
        GEN_UNITS_OUT[code] = rec

    chg = []

    # ① 安聯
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
        "2026-12-30 截圖：安聯 App「我的投資」12/30 09:01–09:02 總價值 7,123,196"
        "（A 4,852,465 −1.51%／B 2,270,731 −12.79%，逐檔 3+3 加總＝表頭 ✓）；"
        "第一金人壽 12/30 帳戶價值 1,856,349（累計已給付配息 188,982）。")
    snap["allianz_a_update_20261230"] = {
        "總值": A_TOTAL, "逐檔": A_FUNDS, "as_of": ASOF_ALLIANZ, "查詢": "2026-12-30 09:01",
        "note": "畫面未顯示參考淨值日 → as_of 記查詢日"}
    snap["allianz_b_update_20261230"] = {
        "總值": B_TOTAL, "逐檔": B_FUNDS, "as_of": ASOF_ALLIANZ, "查詢": "2026-12-30 09:02",
        "note": "畫面未顯示參考淨值日 → as_of 記查詢日"}
    snap["allianz_note_20261230"] = (
        "2026-12-30 安聯 App「我的投資」：總價值 7,123,196＝A 4,852,465（−1.51%）+ B 2,270,731（−12.79%）；"
        "vs 12/28 之 7,119,293：+3,903（A +5,357、B −1,454）。"
        "逐檔 A：3490 1,292,679（−3.58%）／5440 1,965,404（−1.03%）／6550 1,594,382（−0.37%）；"
        "B：2640 217,810（−39.75%）／T0010 822,356（−18.53%）／5440 1,230,565（−0.18%）。"
        "畫面未標淨值日，as_of 記查詢日 2026-12-30。本月累積配息/撥回 6 筆 52,464（不變）。")
    snap["allianz_risk_profile"] = {
        "type": "積極型", "valid_until": "116/01/21",
        "source": "安聯 App 2026-12-30 09:01–09:02 截圖",
        "note": "帳戶總價值 7,123,196 = 保單A 4,852,465（-1.51%）+ 保單B 2,270,731（-12.79%）；"
                "逐檔合計＝頁首 ✓；本月累積配息/撥回 6 筆 52,464"}

    # ② 第一金
    setg("firstjin_total", FIRSTJIN)
    snap["firstjin_as_of"] = ASOF_FIRSTJIN
    snap["firstjin_cum_dividend"] = FIRSTJIN_CUM_DIV
    fd = snap.setdefault("firstjin_detail", {})
    fd["base_value_before_dividend"] = FIRSTJIN
    snap["firstjin_note_20261230"] = (
        "2026-12-30 第一金人壽『我的帳戶表現』截圖：帳戶價值 1,856,349（vs 12/23 之 1,849,466，+6,883）；"
        "累計總繳保費 2,000,000、累計提領 0、累計已給付配息/撥回 188,982（不變）；"
        "投資總成本報酬率 −7.07%、總繳保費報酬率 含息 +2.27%／不含息 −7.18%；"
        "配置 100% FJXX 摩根投資基金-多重收益(美元對沖)-A股(每月派息)（標的投報率 不含息 1.15%／含息 1.70%）。"
        "驗算：1,856,349/2,000,000−1=−7.18% ✓；(1,856,349+188,982)/2,000,000=+2.27% ✓。"
        "⚠️ 頁面未顯示資料時間 → as_of 記查詢日 2026-12-30。")
    snap["firstjin_confirmed_20261230"] = {
        "保單帳戶價值": FIRSTJIN, "累計已給付配息": FIRSTJIN_CUM_DIV, "累計總繳保費": 2000000,
        "累計提領": 0, "投資總成本報酬率": -7.07, "含息": 2.27, "不含息": -7.18,
        "標的": "FJXX-摩根投資基金-多重收益基金-美元對沖-A股(每月派息)",
        "標的投報率_不含息": 1.15, "標的投報率_含息": 1.70,
        "來源": "第一金人壽『我的帳戶表現』截圖（使用者 2026-12-30 提供）",
        "驗算": "1,856,349 + 188,982 = 2,045,331 vs 總繳保費 2,000,000 → 含息 +2.27% ✓",
    }

    fj = FIRSTJIN
    snap["insurance"] = A_TOTAL + B_TOTAL + fj
    setg("insurance_total", snap["insurance"])
    chg.append(f"安聯 A {A_TOTAL:,}／B {B_TOTAL:,}／第一金 {fj:,}／保險總 {snap['insurance']:,}")

    # ③ 國泰直購（＝質押擔保池）
    fb = snap.setdefault("funds_breakdown", {})
    fb["國泰直購"] = dict(CATHAY)
    fb["國泰直購_小計"] = CATHAY_TOTAL
    for key in ("funds_cathay_breakdown", "fund_breakdown_cathay"):
        snap[key] = dict(CATHAY)
    setg("funds_cathay", CATHAY_TOTAL)
    snap["funds_cathay_detail_20261230"] = {
        "富達全球動能多元B股C月配息美元": {
            "代號": "0002B021", "單位數": 15744.5, "淨值日": CATHAY_NAV_DATE, "本金": 6000000,
            "現值": CATHAY["富達全球動能多元B股C月配息美元"], "配息累計": 194448,
            "不含息_pct": -5.96, "含息_pct": -2.72,
            "備註": "淨值USD 未截圖（現值/單位數/33.0125 反推約 10.86 僅供參考）"},
        "貝萊德智慧數據收益成長B11-美元-強化穩定月配息": {
            "代號": "0040B024", "單位數": 15503.76, "淨值日": CATHAY_NAV_DATE, "本金": 5000000,
            "現值": CATHAY["貝萊德智慧數據收益成長B11-美元-強化穩定月配息"], "配息累計": 127980,
            "不含息_pct": -0.31, "含息_pct": 2.25},
        "聯博全球多元收益AD美元月配": {
            "代號": "00120135", "單位數": 3386.37, "淨值日": CATHAY_NAV_DATE, "本金": 1000000,
            "現值": CATHAY["聯博全球多元收益AD美元月配"], "配息累計": 27578,
            "不含息_pct": -2.62, "含息_pct": 0.14},
    }
    snap["funds_cathay_note_20261230"] = (
        "國泰人壽 App「基金」頁截圖（淨值日 2026-12-29）：參考現值 11,600,804（−3.33%）、本金 12,000,000、"
        "不含息參考報酬 −399,196。逐檔 富達 5,642,627（含息 −2.72%／不含息 −5.96%）、"
        "貝萊 B11 4,984,372（+2.25%／−0.31%）、聯博 973,805（+0.14%／−2.62%）；三檔加總＝表頭 ✓。"
        "vs 12/28 之 11,580,217：+20,587（富達 +10,373、B11 +10,214、聯博 0）。"
        "配息累計 350,006 沿用（本次截圖為基金頁，未列總庫存損益）。")

    # ④ 鉅亨
    fb["一般申購"] = dict(GEN)
    fb["一般申購_平台小計"] = GEN_TOTAL
    fb["自由Pay"] = dict(FREEPAY)
    fb["自由Pay_小計"] = FREEPAY_TOTAL
    fb["平台小計"] = HENG_TOTAL
    fb["鉅亨平台合計"] = HENG_TOTAL
    fb["note_date"] = TODAY
    fb["note"] = (
        "2026-12-30 截圖與 CSV（國泰淨值日 12-29、鉅亨淨值日 12-29）：國泰直購 11,600,804（富達 5,642,627／"
        "貝萊 B11 4,984,372／聯博 973,805；本金 12,000,000、不含息 −3.33%）。"
        "鉅亨平台總覽 666,341＝一般申購 310,480（CSV 20 檔）＋自由Pay 355,861（自由PAY 專頁 3 檔）。"
        "前值（12-28 淨值）：國泰 11,580,217／鉅亨 646,931。")
    snap["funds_heng"] = HENG_TOTAL
    snap["funds_heng_platform_total"] = HENG_TOTAL
    snap["funds_heng_total_20261230"] = HENG_TOTAL
    snap["funds_heng_total_20261230_note"] = (
        "2026-12-30 帳戶總覽截圖（淨值日 12-29）：台幣市值 666,341（+19,410）／成本 570,603／"
        "損益 +95,738（不含息 +16.78%）／已配息 23,391（含息 +20.88%）。"
        "幣別：台幣 557,747（成本 442,865）／美元 185.33 USD（成本 200）／日圓 508,318 JPY（成本 609,172）。"
        "一般申購 310,480＝台幣列 158,432＋美元/台幣交易 43,454＋A36135 6,118（185.33×33.0125）"
        "＋日圓列 102,476（差額法，隱含 0.201598）；自由Pay 355,861；逐檔與平台總覽一致。"
        "交叉驗算：台幣 557,747 ＝ 158,432＋43,454＋355,861 ✓。")
    snap["fund_general"] = GEN_TOTAL
    snap["fund_freepay"] = FREEPAY_TOTAL
    snap["fund_freepay_as_of"] = (
        f"{ASOF_FUND}（自由PAY 專頁：市值 355,861／成本 310,000／損益 +45,861／已Pay 5,096／含Pay +16.44%）")
    snap["fund_freepay_note"] = (
        "自由Pay＝355,861（2026-12-30 截圖，淨值日 12-29；成本 310,000、損益 +45,861、已Pay 5,096、含Pay 16.44%）；"
        "逐檔 A05143 95,422（55.63，−4.58%）／A09012 66,809（532.17，−33.19%）／A49038 193,630（73.35，含Pay +80.66%）。")
    snap["anue_account"] = {
        "total_mv": HENG_TOTAL, "total_cost": 570603, "total_pl": 95738, "dividend": 23391,
        "as_of": ASOF_FUND,
        "note": "帳戶總覽截圖＋自由PAY 專頁＋一般申購 CSV（2026-12-30 提供，淨值日 12-29）："
                "台幣市值 666,341／成本 570,603／損益 +95,738(+16.78%)／已配息 23,391(含息 +20.88%)；"
                "一般申購 310,480＋自由Pay 355,861；幣別：台幣 557,747／美元 185.33 USD／日圓 508,318 JPY。",
    }
    snap["funds_stale_notice"] = (
        "2026-12-30：鉅亨一般申購 310,480（CSV 20 檔，淨值日 12-29）＋自由Pay 355,861（3 檔）"
        "＝666,341，與平台總覽一致（日圓列以差額法 102,476、A36135 以 33.0125 折算 6,118）。")

    for h in snap.get("fund_holdings", []):
        c = h.get("code")
        if c in GEN_UNITS_OUT:
            h["value"] = GEN_UNITS_OUT[c]["現值"]
            h["market_value"] = GEN_UNITS_OUT[c]["現值"]

    ud = snap.get("funds_units_detail") or {}
    ud["國泰直購"] = {k: {"代號": v["代號"], "單位數": v["單位數"], "淨值日": v["淨值日"], "現值": v["現值"]}
                      for k, v in snap["funds_cathay_detail_20261230"].items()}
    ud["一般申購"] = dict(GEN_UNITS_OUT)
    ud["自由Pay"] = dict(FREEPAY_UNITS)
    ud["as_of"] = ASOF_FUND
    snap["funds_units_detail"] = ud

    funds_total = CATHAY_TOTAL + HENG_TOTAL
    setg("funds_total", funds_total)
    chg.append(f"國泰直購 {CATHAY_TOTAL:,}／鉅亨 {HENG_TOTAL:,}／基金總 {funds_total:,}")

    # ⑤ 現金／信用卡（Moneybook 20261230，明細 11/29–12/29）
    setg("cash_total", CASH_TOTAL)
    cd = snap.setdefault("cash_detail", {})
    for k, v in CASH_DELTA_DETAIL.items():
        cd[k] = v
    snap["cash_source"] = {
        "date": "2026-12-29",
        "note": "Moneybook ZIP 20261230（11/29–12/29）：現金 2,063,564 → 2,059,416（−4,148）。"
                "變動：敦南Richart數位一般 97,920 → 93,572（−4,348）、臺幣綜存 51,313 → 51,513（+200）；"
                "其餘帳戶不動。12/28–12/29 新增明細淨額 −4,313（含台新卡費自動扣繳 −4,374）。"
                "國泰活期重複列 20,776 依既有規則排除；國泰證券交割戶（授權轉出/交割股款成對）不計。",
    }
    snap["credit_card"] = dict(CC)
    snap["cc_liability"] = -CC_TOTAL
    snap["credit_card_pending"] = -CC_TOTAL
    lbu = snap.setdefault("liabilities_build_up", {})
    lbu["信用卡_當期未繳_全額扣繳"] = -CC_TOTAL
    lbu["total"] = int(lbu["房貸_含國泰"] + lbu["保單借貸"] + lbu["券商質押"] + lbu["基金質押"] + (-CC_TOTAL))
    snap["total_liabilities"] = lbu["total"]
    chg.append(f"現金 {CASH_TOTAL:,}／信用卡 {CC_TOTAL:,}／負債總 {snap['total_liabilities']:,}")

    # ⑥ 淨值日／匯入日
    fnd = snap.setdefault("fund_nav_dates", {})
    fnd["國泰直購（富達/聯博/B11）"] = CATHAY_NAV_DATE
    fnd["鉅亨（一般申購＋自由Pay）"] = ASOF_FUND
    fnd["安聯保單內基金（App）"] = ASOF_ALLIANZ
    fnd["第一金（FJXX 摩根多重收益）"] = ASOF_FIRSTJIN
    snap["funds_asof"] = (
        "2026-12-30 截圖：國泰直購＋鉅亨（一般申購、自由Pay）淨值日 12-29；"
        "安聯 A/B 與第一金畫面未顯示淨值日 → 記查詢日 12-30；證券維持 12-29 收盤（另行同步）")
    sid = snap.setdefault("source_import_dates", {})
    for k in ("現金／銀行（Moneybook）", "Moneybook 明細", "Moneybook 帳戶",
              "基金 國泰直購（富達/聯博/B11）", "基金 鉅亨（一般申購＋自由Pay）",
              "基金 鉅亨/國泰", "基金 鉅亨＋國泰＋安聯",
              "保單 安聯 A/B（App）", "保單 第一金", "保單 第一金人壽（App）"):
        sid[k] = TODAY

    # ⑦ 質押擔保池來源追溯（金額由 sync_pledge_pool_block 派生）
    cp = snap.get("cathay_pledge_0911") or {}
    tr = cp.get("擔保池_來源追溯") or {}
    mapping = {
        "富達全球動能多元 B 股 C 月配息": "富達全球動能多元B股C月配息美元",
        "貝萊德智慧數據 B11": "貝萊德智慧數據收益成長B11-美元-強化穩定月配息",
        "聯博全球多元收益 AD": "聯博全球多元收益AD美元月配",
    }
    for disp, key in mapping.items():
        rec = dict(tr.get(disp) or {})
        rec["金額"] = CATHAY[key]
        rec["來源"] = "國泰人壽 App「基金」頁 2026-12-30 截圖（淨值日 2026-12-29）"
        rec["更新日"] = TODAY
        rec["淨值日"] = CATHAY_NAV_DATE
        tr[disp] = rec
    tr["_合計"] = {"金額": CATHAY_TOTAL, "來源": "Σ逐項", "更新日": TODAY}
    tr["_provenance"] = {
        "截圖日": TODAY, "淨值日": CATHAY_NAV_DATE, "來源": "國泰人壽 App「基金」頁",
        "說明": "2026-12-30 截圖（參考現值 11,600,804＝富達 5,642,627／貝萊德 B11 4,984,372／聯博 973,805，"
                "淨值日 12/29；三檔合計＝表頭 ✓）。金額由 funds_cathay_breakdown 派生，本區塊只保留來源與淨值日。",
    }
    cp["擔保池_來源追溯"] = tr
    snap["cathay_pledge_0911"] = cp
    snap = sync_pledge_pool_block(snap)
    chg.append(f"擔保池（派生）{snap['cathay_pledge_0911']['擔保池'].get('合計'):,}")

    snap["last_updated"] = TODAY

    sec = snap["securities"]
    sec_total = float(sec.get("total_market_value") or 0)
    ta = snap["insurance"] + sec_total + funds_total + snap["cash_total"]
    snap["total_assets"] = round(ta, 2)
    snap["net_worth"] = round(ta - (snap.get("total_liabilities") or 0), 2)

    SNAP.write_text(json.dumps(snap, ensure_ascii=False, indent=1), encoding="utf-8")
    for c in chg:
        print("✅", c)
    print(f"✅ 總資產 {ta:,.2f}／負債 {snap.get('total_liabilities'):,}／淨值 {snap['net_worth']:,.2f}")
    print(f"ℹ️ 證券 {sec_total:,.0f}（維持 12-29 收盤，另行同步）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
