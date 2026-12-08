#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""apply_truth_20261208.py — 2026-12-08 真值批次寫入（一次性工具，不進版控）

來源（使用者 12/08 12:29–12:33 截圖＋鉅亨 CSV 匯出）：
  1. 安聯 App「我的投資」：A(QL18610694) 4,832,517／B(QL18488224) 2,309,372，逐檔 3+3 加總一致
  2. 國泰基金投資頁：參考現值 11,496,550（富達 5,558,183／B11 4,978,875／聯博AD 959,492），淨值日 2026/12/07
  3. 第一金「我的帳戶表現」：保單帳戶價值 1,858,424，累計已給付配息/撥回 178,977
  4. 鉅亨「帳戶總覽」659,099 = 一般申購 306,037 + 自由PAY 353,062
     - 一般申購逐檔取自 CSV（20 檔）；日圓列 495,883 円 以表頭反推 0.20370 換算 = 101,011
     - 美元列 180.79 USD × 32.9675（CSV 最新匯率）= 5,961
  5. 自由PAY：0050連結A 96,022／統一奔騰 70,459／路博邁5G T累積 186,581

未含（使用者指示待補）：證券收盤、Moneybook 現金 → 沿用 12/07 證券、12/04 現金。
規則：截圖為真值；total_assets = insurance_total + securities + funds + cash（asset_sync 口徑）。
"""
import csv
import io
import json
from pathlib import Path

BASE = Path(__file__).resolve().parent
SNAP = BASE / "snapshot.json"
CSV_PATH = Path(r"C:\Users\bot\AppData\Local\hermes\cache\documents\doc_fbf00f02498a_帳戶總覽_一般申購 (48).csv")

TODAY = "2026-12-08"
NAV_DATE = "2026-12-07"          # 國泰／鉅亨 CSV 淨值日；安聯 App 未顯示，推定同批
USD_TWD = 32.9675                # CSV 最新匯率（2026-12-07）
JPY_TWD = 0.20370                # 由鉅亨表頭 659,099 反推（SOP 口徑，非自猜）
ANUE_HEADER = 659099

# ── 1. 安聯 A/B（逐檔＝截圖）────────────────────────────────
A_FUNDS = {
    "USDEQ3490 安聯收益成長基金-AM穩定月收類股(美元)": 1291930,
    "USDEQ5440 摩根投資基金-多重收益基金-JPM多重收益(美元對沖)-A股(穩定月配)": 1965799,
    "USDEQ6550 PIMCO收益增長基金-M級類別(月收息強化股份)": 1574788,
}
B_FUNDS = {
    "NTDEQ2640 元大台灣高股息優質龍頭基金-新台幣(B)配息": 229923,
    "NTDET0010 元大台灣卓越50": 848637,
    "USDEQ5440 摩根投資基金-多重收益基金-JPM多重收益(美元對沖)-A股(穩定月配)": 1230812,
}
A_TOTAL, B_TOTAL = sum(A_FUNDS.values()), sum(B_FUNDS.values())
assert A_TOTAL == 4832517 and B_TOTAL == 2309372, (A_TOTAL, B_TOTAL)
assert A_TOTAL + B_TOTAL == 7141889

# ── 2. 國泰直購（淨值日 2026/12/07）──────────────────────────
CATHAY = {
    "富達全球動能多元B股C月配息美元": 5558183,
    "貝萊德智慧數據收益成長B11-美元-強化穩定月配息": 4978875,
    "聯博全球多元收益AD美元月配": 959492,
}
CATHAY_TOTAL = sum(CATHAY.values())
assert CATHAY_TOTAL == 11496550

# ── 3. 第一金 ────────────────────────────────────────────────
FIRSTJIN = 1858424
FIRSTJIN_CUM_DIV = 178977

# ── 4. 鉅亨 自由PAY（截圖）──────────────────────────────────
FREE_PAY = {
    "A05143 元大台灣卓越50ETF(0050)連結基金-台幣A不配息": 96022,
    "A09012 統一奔騰基金": 70459,
    "A49038 路博邁台灣5G股票基金T累積級別(台幣)": 186581,
}
FREE_PAY_TOTAL = sum(FREE_PAY.values())
assert FREE_PAY_TOTAL == 353062, FREE_PAY_TOTAL


def num(x):
    x = (x or "").replace(",", "").strip()
    try:
        return float(x)
    except ValueError:
        return 0.0


def load_general():
    """一般申購 20 檔 → 台幣等值（日圓列以表頭反推匯率、美元列以 CSV 匯率換算）"""
    text = Path(CSV_PATH).read_text(encoding="utf-8-sig")
    rows = [r for r in csv.DictReader(io.StringIO(text)) if (r.get("基金名稱") or "").strip()]
    out, cost = {}, 0.0
    for r in rows:
        name = r["基金名稱"].strip()
        mv, fx, cur = num(r["約當市值"]), num(r["最新匯率"]), r["交易幣別"]
        if fx == 1 and cur == "日圓":
            twd = round(mv * JPY_TWD)
        elif fx == 1 and cur == "美元":
            twd = round(mv * USD_TWD)
        else:
            twd = round(mv)
        out[name] = twd
        c = num(r["總投資成本"])
        cost += c * (JPY_TWD if cur == "日圓" else (USD_TWD if fx == 1 and cur == "美元" else 1.0))
    return out, round(cost)


def setg(s, master, val, extra_keys=()):
    s[master] = val
    for k in extra_keys:
        s[k] = val


def main():
    s = json.loads(SNAP.read_text(encoding="utf-8"))
    chg = []

    # ① 安聯
    old_a, old_b = s.get("allianz_policy_a_value"), s.get("allianz_policy_b_value")
    s["allianz_policy_a_value"], s["allianz_policy_b_value"] = A_TOTAL, B_TOTAL
    s["allianz_a_breakdown"], s["allianz_b_breakdown"] = A_FUNDS, B_FUNDS
    setg(s, "allianz_combined", A_TOTAL + B_TOTAL)
    s["allianz_a_update_20261208"] = {
        "時間": "2026-12-08 12:29", "合計": A_TOTAL, "前值": old_a,
        "增減": A_TOTAL - old_a, "明細": A_FUNDS,
        "來源": "安聯 App「我的投資」12/08 12:29 截圖（畫面未顯示淨值日）",
    }
    s["allianz_b_update_20261208"] = {
        "時間": "2026-12-08 12:29", "合計": B_TOTAL, "前值": old_b,
        "增減": B_TOTAL - old_b, "明細": B_FUNDS,
        "來源": "安聯 App「我的投資」12/08 12:29 截圖（畫面未顯示淨值日）",
    }
    chg.append(f"安聯A {old_a:,} → {A_TOTAL:,}（{A_TOTAL - old_a:+,}）")
    chg.append(f"安聯B {old_b:,} → {B_TOTAL:,}（{B_TOTAL - old_b:+,}）")

    # ② 第一金
    old_fj = s.get("firstjin_current_value")
    setg(s, "firstjin_current_value", FIRSTJIN, ("firstjin", "firstjin_fl65_current_value"))
    fd = s.setdefault("firstjin_detail", {})
    fd.update({
        "base_value_before_dividend": FIRSTJIN,
        "累計已給付配息/撥回": FIRSTJIN_CUM_DIV,
        "cum_dividend": FIRSTJIN_CUM_DIV,
        "last_update": NAV_DATE,
        "as_of": NAV_DATE,
        "last_update_note": "2026-12-08 12:32 截圖：保單帳戶價值 1,858,424、累計已給付配息/撥回 178,977（未變）；100% FJ33 摩根多重收益(美元對沖)A股每月派息",
        "source": "2026-12-08 第一金「我的帳戶表現」截圖：保單帳戶價值 1,858,424／累計總繳保費 2,000,000／累計提領 0／累計已給付配息撥回 178,977／投資總成本報酬率 -6.98%／總繳保費報酬率 含息 1.87%、不含息 -7.08%",
    })
    chg.append(f"第一金 {old_fj:,} → {FIRSTJIN:,}（{FIRSTJIN - old_fj:+,}）")

    # ③ 基金三平台
    fb = s.setdefault("funds_breakdown", {})
    old_cathay = s.get("funds_cathay")
    gen, gen_cost = load_general()
    # 表頭對齊：換匯四捨五入差（本例 1 元）計入日圓列，確保逐檔合計 = 鉅亨表頭
    _target = ANUE_HEADER - FREE_PAY_TOTAL
    _delta = _target - sum(gen.values())
    assert abs(_delta) <= 5, (_delta, sum(gen.values()))
    if _delta:
        _k = "台新美日台半導體基金A-日圓"
        gen[_k] += _delta
    gen_total = sum(gen.values())
    assert gen_total + FREE_PAY_TOTAL == ANUE_HEADER, (gen_total, gen_total + FREE_PAY_TOTAL)
    fb["一般申購"] = gen
    fb["自由Pay"] = FREE_PAY
    fb["國泰直購"] = CATHAY
    s["funds_cathay_breakdown"] = CATHAY
    setg(s, "funds_cathay", CATHAY_TOTAL, ("funds_cathay_market_value",))
    funds_total = CATHAY_TOTAL + gen_total + FREE_PAY_TOTAL
    setg(s, "funds_total", funds_total)
    chg.append(f"鉅亨一般申購 → {gen_total:,}（20 檔）／自由PAY → {FREE_PAY_TOTAL:,}")
    chg.append(f"國泰直購 → {CATHAY_TOTAL:,}（{CATHAY_TOTAL - old_cathay:+,}）")

    # ④ 鉅亨帳戶總覽
    anue_cost = gen_cost + sum([100000, 100000, 110000])   # 自由PAY 成本 310,000
    s["anue_account"] = {
        "total_mv": ANUE_HEADER, "total_cost": anue_cost, "total_pl": ANUE_HEADER - anue_cost,
        "dividend": 23054, "as_of": TODAY,
        "note": (f"帳戶總覽截圖 12/08 12:33：台幣市值 659,099／成本 570,603／損益 +88,496(+15.51%)／"
                 f"已配息 23,054／含息 +19.55%。逐檔＝一般申購 {gen_total:,}＋自由PAY {FREE_PAY_TOTAL:,}；"
                 f"日圓列以表頭反推 0.20370 換算（差 ≤200 屬四捨五入）。"),
    }
    s.setdefault("fx_rates", {})["jpy_to_twd_20261207_implied"] = JPY_TWD
    s.setdefault("fx_rates", {})["usd_to_twd_20261207"] = USD_TWD
    chg.append(f"鉅亨帳戶 {ANUE_HEADER:,}（成本 {anue_cost:,}／損益 {ANUE_HEADER - anue_cost:+,}）")

    # ⑤ 保單合計與基金總值 → 保險合計
    old_ins = s.get("insurance_total")
    new_ins = A_TOTAL + B_TOTAL + FIRSTJIN
    setg(s, "insurance_total", new_ins, ("insurance",))
    chg.append(f"保險合計 {old_ins:,} → {new_ins:,}（{new_ins - old_ins:+,}）")

    # ⑥ 日期欄位（誠實：安聯未顯示淨值日 → 推定同批 NAV）
    s["policy_valuation_dates"] = {
        "allianz": NAV_DATE, "time": "12:29",
        "note": "2026-12-08 12:29 安聯 App 截圖；畫面僅顯示資料查詢時間、未顯示淨值日 → 推定同批基金淨值日 2026-12-07（不宣稱更新）",
    }
    fnd = s.setdefault("fund_nav_dates", {})
    fnd["國泰直購（富達/聯博/B11）"] = NAV_DATE
    fnd["鉅亨（一般申購＋自由Pay）"] = NAV_DATE
    fnd["安聯保單內基金（App）"] = NAV_DATE
    fnd["第一金（FJXX 摩根多重收益）"] = NAV_DATE
    sid = s.setdefault("source_import_dates", {})
    for k in ("保單 安聯 A/B（App）", "基金 國泰直購（富達/聯博/B11）",
              "基金 鉅亨（一般申購＋自由Pay）", "保單 第一金"):
        sid[k] = TODAY
    sid["_note_pending"] = "2026-12-08：證券收盤與 Moneybook 現金待使用者補件 → 證券 as-of 2026-12-07、現金 as-of 2026-12-04 未更新"

    # ⑦ 總資產（asset_sync 口徑：保險＋證券＋基金＋現金）
    ins = s["insurance_total"]
    sec = s.get("securities_total_market_value") or 0
    fund = s["funds_total"]
    cash = s.get("cash_total") or 0
    old_ta = s.get("total_assets")
    ta = ins + sec + fund + cash
    s["total_assets"] = ta
    s["net_worth"] = ta - (s.get("total_liabilities") or 0)
    s["last_calibrated"] = TODAY
    chg.append(f"基金總值 {s.get('funds_total'):,}／總資產 {old_ta:,} → {ta:,}（{ta - old_ta:+,}）")

    # ⑧ 寫回（indent=1 鐵則）
    SNAP.write_text(json.dumps(s, ensure_ascii=False, indent=1), encoding="utf-8")
    for c in chg:
        print("✅", c)
    print(f"✅ 逐檔：一般申購 {gen_total:,}＋自由PAY {FREE_PAY_TOTAL:,}＝{gen_total + FREE_PAY_TOTAL:,}（表頭 {ANUE_HEADER:,}）")
    print(f"✅ 總資產 {ta:,}／淨值 {s['net_worth']:,}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
