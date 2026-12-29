#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""apply_truth_20261229.py — 2026-12-29 真值日批次寫入（基金部位；證券由 apply_securities_close.py 已寫）

來源（使用者 2026-12-29 提供）：
  1. 國泰基金「總庫存損益」報價日 2026/12/28：11,580,217
     （富達 5,632,254／貝萊 B11 4,974,158／聯博 973,805；本金 12,000,000、
      損益 −419,783、已配息 350,006、不含息 −3.50%／含息 −0.58%）
  2. 鉅亨「帳戶總覽」12/29：台幣市值 646,931（成本 570,603、損益 +76,328 +13.38%、
     已配息 23,391、含息 +17.48%）
     ＋一般申購 CSV（19 檔，淨值日 12/28，美元/日圓列 12/24）
     ＋自由PAY 專頁 3 檔（成本 310,000／市值 341,424／損益 +31,424／已Pay 5,096／含Pay 11.78%）
"""
import csv
import json
from pathlib import Path

BASE = Path(__file__).resolve().parent
SNAP = BASE / "snapshot.json"
CSV_PATH = Path(r"C:\Users\bot\AppData\Local\hermes\cache\documents\doc_cb11b85f06c8_帳戶總覽_一般申購 (56).csv")

CATHAY = {
    "富達全球動能多元B股C月配息美元": 5632254,
    "貝萊德智慧數據收益成長B11-美元-強化穩定月配息": 4974158,
    "聯博全球多元收益AD美元月配": 973805,
}
CATHAY_TOTAL = sum(CATHAY.values())
CATHAY_NAV_DATE = "2026-12-28"
CATHAY_DETAIL = {
    "富達全球動能多元B股C月配息美元": {"代號": "0002B021", "單位數": 15744.5, "淨值USD": 10.86, "淨值日": CATHAY_NAV_DATE,
                              "本金": 6000000, "現值": 5632254, "配息累計": 194448, "不含息_pct": -6.13, "含息_pct": -2.89,
                              "不含息_twd": -367746, "含息_twd": -173298},
    "貝萊德智慧數據收益成長B11-美元-強化穩定月配息": {"代號": "0040B024", "單位數": 15503.76, "淨值USD": 9.74, "淨值日": CATHAY_NAV_DATE,
                                      "本金": 5000000, "現值": 4974158, "配息累計": 127980, "不含息_pct": -0.52, "含息_pct": 2.04,
                                      "不含息_twd": -25842, "含息_twd": 102138},
    "聯博全球多元收益AD美元月配": {"代號": "00120135", "單位數": 3386.37, "淨值USD": 8.73, "淨值日": CATHAY_NAV_DATE,
                         "本金": 1000000, "現值": 973805, "配息累計": 27578, "不含息_pct": -2.62, "含息_pct": 0.14,
                         "不含息_twd": -26195, "含息_twd": 1383},
}
FREEPAY = {
    "A05143 元大台灣卓越50ETF(0050)連結基金-台幣A不配息": 93381,
    "A09012 統一奔騰基金": 63415,
    "A49038 路博邁台灣5G股票基金T累積級別(台幣)": 184628,
}
FREEPAY_UNITS = {
    "A05143": {"單位數": 1715.3, "淨值": 54.44, "淨值日": "2026-12-28", "現值": 93381, "成本": 100000, "損益": -6619},
    "A09012": {"單位數": 125.54, "淨值": 505.14, "淨值日": "2026-12-28", "現值": 63415, "成本": 100000, "損益": -36585},
    "A49038": {"單位數": 2639.8, "淨值": 69.94, "淨值日": "2026-12-28", "現值": 184628, "成本": 110000, "損益": 79724},
}
FREEPAY_TOTAL = sum(FREEPAY.values())
HENG_TOTAL = 646931
GEN_TOTAL = HENG_TOTAL - FREEPAY_TOTAL
TODAY = "2026-12-29"
ASOF_FUND = "2026-12-28"


def num(x):
    x = (x or "").replace(",", "").replace('"', "").strip()
    if x in ("-", ""):
        return None
    return float(x)


def load_gen():
    rows = [r for r in csv.DictReader(open(CSV_PATH, encoding="utf-8-sig"))
            if r.get("基金代碼") and r.get("最新淨值日期")]
    gen, units = {}, {}
    for r in rows:
        code = r["基金代碼"]
        mv = num(r["約當市值"])
        units[code] = {"單位數": num(r["總單位數"]), "淨值": num(r["最新淨值"]),
                       "淨值日": r["最新淨值日期"].replace("/", "-"), "原幣市值": mv,
                       "幣別": r["計價幣別"]}
        gen[r["基金名稱"]] = mv
    return rows, gen, units


def main() -> int:
    snap = json.loads(SNAP.read_text(encoding="utf-8"))
    from asset_sync import SYNONYM_GROUPS as G
    from sot_targets import sync_pledge_pool_block

    def setg(g, v):
        for k in G[g]:
            snap[k] = v

    rows, GEN_RAW, GEN_UNITS = load_gen()
    # 換算台幣：台幣列與美元/台幣列直接採用；A36135（USD 計價/美元交易）依 33.0325 折算；日圓列以差額法反推
    twd_sum = sum(num(r["約當市值"]) for r in rows if r["計價幣別"] == "台幣")
    usd_twd_sum = sum(num(r["約當市值"]) for r in rows
                      if r["計價幣別"] == "美元" and r["交易幣別"] == "台幣")
    a36135_twd = round(185.49 * 33.0325)
    a47219_twd = GEN_TOTAL - twd_sum - usd_twd_sum - a36135_twd
    GEN = {}
    for k, v in GEN_RAW.items():
        if k.startswith("安聯AI收益成長多重資產基金-B"):
            GEN[k] = a36135_twd
        elif k.startswith("台新美日台半導體基金A-日圓"):
            GEN[k] = a47219_twd
        else:
            GEN[k] = int(round(v))
    assert sum(GEN.values()) == GEN_TOTAL, (sum(GEN.values()), GEN_TOTAL)
    assert CATHAY_TOTAL == 11580217, CATHAY_TOTAL
    assert FREEPAY_TOTAL == 341424, FREEPAY_TOTAL
    assert GEN_TOTAL == 305507, GEN_TOTAL

    GEN_UNITS_OUT = {}
    for code, u in GEN_UNITS.items():
        name = next(r["基金名稱"] for r in rows if r["基金代碼"] == code)
        rec = {"單位數": u["單位數"], "淨值": u["淨值"], "淨值日": u["淨值日"], "現值": GEN[name]}
        if code == "A36135":
            rec["原幣現值"] = 185.49
            rec["匯率"] = 33.0325
        if code == "A47219":
            rec["原幣現值"] = 507816
            rec["匯率"] = round(a47219_twd / 507816, 5)
        GEN_UNITS_OUT[code] = rec

    chg = []

    # ① 國泰直購（＝質押擔保池）
    fb = snap.setdefault("funds_breakdown", {})
    fb["國泰直購"] = dict(CATHAY)
    fb["國泰直購_小計"] = CATHAY_TOTAL
    for key in ("funds_cathay_breakdown", "fund_breakdown_cathay"):
        snap[key] = dict(CATHAY)
    setg("funds_cathay", CATHAY_TOTAL)
    snap["funds_cathay_detail_20261229"] = CATHAY_DETAIL
    snap["funds_cathay_note_20261229"] = (
        "國泰基金頁『總庫存損益』截圖（報價日 2026-12-28）：總參考現值 11,580,217、本金 12,000,000、"
        "總投資損益 −419,783（−3.50%）、現持有基金配息 350,006、含息 −0.58%。"
        "vs 前值 11,590,044（淨值日 12-24）：−9,827（富達 −31,085、貝萊 B11 +21,028、聯博 +230）。")

    # ② 鉅亨
    fb["一般申購"] = dict(GEN)
    fb["一般申購_平台小計"] = GEN_TOTAL
    fb["自由Pay"] = dict(FREEPAY)
    fb["自由Pay_小計"] = FREEPAY_TOTAL
    fb["平台小計"] = HENG_TOTAL
    fb["鉅亨平台合計"] = HENG_TOTAL
    fb["note_date"] = TODAY
    fb["note"] = (
        "2026-12-29 截圖與 CSV（國泰淨值日 12-28、鉅亨淨值日 12-28）：國泰直購 11,580,217（富達 5,632,254／"
        "貝萊 B11 4,974,158／聯博 973,805；本金 12,000,000、不含息 −3.50%、已配息 350,006、含息 −0.58%）。"
        "鉅亨平台總覽 646,931＝一般申購 305,507（CSV 19 檔）＋自由Pay 341,424（自由PAY 專頁 3 檔）。"
        "前值（12-22 淨值）：國泰 11,590,044／鉅亨 669,108。")
    snap["funds_heng"] = HENG_TOTAL
    snap["funds_heng_platform_total"] = HENG_TOTAL
    snap["funds_heng_total_20261229"] = HENG_TOTAL
    snap["funds_heng_total_20261229_note"] = (
        "2026-12-29 帳戶總覽截圖：台幣市值 646,931（−22,177）／成本 570,603／損益 +76,328（+13.38%）／"
        "已配息 23,391（含息 +17.48%）。幣別：台幣 538,174（成本 442,865）／"
        "美元 185.49 USD（成本 200）／日圓 507,816 JPY（成本 609,172）。"
        "一般申購 305,507＝台幣列 153,302＋美元/台幣交易 43,448＋A36135 6,127＋日圓列 102,630（差額法）；"
        "自由Pay 341,424；逐檔與平台總覽一致。")
    snap["fund_general"] = GEN_TOTAL
    snap["fund_freepay"] = FREEPAY_TOTAL
    snap["fund_freepay_as_of"] = (
        f"{ASOF_FUND}（自由PAY 專頁：市值 341,424／成本 310,000／損益 +31,424／已Pay 5,096／含Pay +11.78%）")
    snap["fund_freepay_note"] = (
        "自由Pay＝341,424（2026-12-29 自由PAY 專頁截圖，成本 310,000、損益 +31,424、已Pay 5,096、含Pay 11.78%）；"
        "逐檔 A05143 93,381（54.44，−6.62%）／A09012 63,415（505.14，−36.59%）／A49038 184,628（69.94，+72.48%）。")
    snap["anue_account"] = {
        "total_mv": HENG_TOTAL, "total_cost": 570603, "total_pl": 76328, "dividend": 23391,
        "as_of": ASOF_FUND,
        "note": "帳戶總覽截圖＋自由PAY 專頁＋一般申購 CSV（2026-12-29 提供，淨值日 12-28）："
                "台幣市值 646,931／成本 570,603／損益 +76,328(+13.38%)／已配息 23,391(含息 +17.48%)；"
                "一般申購 305,507＋自由Pay 341,424；幣別：台幣 538,174／美元 185.49 USD／日圓 507,816 JPY。",
    }
    snap["funds_stale_notice"] = (
        "2026-12-29：鉅亨一般申購 305,507（CSV 19 檔，淨值日 12-28）＋自由Pay 341,424（自由PAY 專頁 3 檔）"
        "＝646,931，與平台總覽一致（日圓列以差額法 102,630、A36135 以 33.0325 折算 6,127）。")

    for h in snap.get("fund_holdings", []):
        c = h.get("code")
        if c in GEN_UNITS_OUT:
            h["value"] = GEN_UNITS_OUT[c]["現值"]
            h["market_value"] = GEN_UNITS_OUT[c]["現值"]

    ud = snap.get("funds_units_detail") or {}
    ud["國泰直購"] = {k: {"代號": v["代號"], "單位數": v["單位數"], "淨值USD": v["淨值USD"],
                          "淨值日": v["淨值日"], "現值": v["現值"]} for k, v in CATHAY_DETAIL.items()}
    ud["一般申購"] = dict(GEN_UNITS_OUT)
    ud["自由Pay"] = dict(FREEPAY_UNITS)
    ud["as_of"] = ASOF_FUND
    snap["funds_units_detail"] = ud

    funds_total = CATHAY_TOTAL + HENG_TOTAL
    setg("funds_total", funds_total)
    chg.append(f"國泰直購 {CATHAY_TOTAL:,}／鉅亨 {HENG_TOTAL:,}／基金總 {funds_total:,}")

    # ③ 淨值日／匯入日
    fnd = snap.setdefault("fund_nav_dates", {})
    fnd["國泰直購（富達/聯博/B11）"] = CATHAY_NAV_DATE
    fnd["鉅亨（一般申購＋自由Pay）"] = ASOF_FUND
    snap["funds_asof"] = (
        "2026-12-29 截圖：國泰直購＋鉅亨（一般申購、自由Pay）淨值日 12-28；證券 12-29 收盤")
    sid = snap.setdefault("source_import_dates", {})
    for k in ("基金 國泰直購（富達/聯博/B11）", "基金 鉅亨（一般申購＋自由Pay）",
              "基金 鉅亨/國泰", "基金 鉅亨＋國泰＋安聯"):
        sid[k] = TODAY

    # ④ 質押擔保池來源追溯（金額由 sync_pledge_pool_block 派生）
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
        rec["來源"] = "國泰 App「基金」頁 2026-12-29 截圖（淨值日 2026-12-28）"
        rec["更新日"] = TODAY
        rec["淨值日"] = CATHAY_NAV_DATE
        rec["舊值_20261224"] = 5663339 if "富達" in disp else (4953130 if "貝萊" in disp else 973575)
        tr[disp] = rec
    tr["_合計"] = {"金額": CATHAY_TOTAL, "來源": "Σ逐項", "更新日": TODAY}
    tr["_provenance"] = {
        "截圖日": TODAY, "淨值日": CATHAY_NAV_DATE, "來源": "國泰 App「基金」頁",
        "說明": "2026-12-29 截圖（參考現值 11,580,217＝富達 5,632,254／貝萊德 B11 4,974,158／聯博 973,805，"
                "淨值日 12/28；三檔合計＝表頭 ✓）。金額由 funds_cathay_breakdown 派生，本區塊只保留來源與淨值日。",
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
    print(f"✅ 總資產 {ta:,.2f}／負債 {snap.get('total_liabilities')}／淨值 {snap['net_worth']:,.2f}")
    print(f"ℹ️ 證券 {sec_total:,.0f}（apply_securities_close.py 已寫入 12-29 收盤）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
