#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""build_mtd_report.py — 本月績效頁（mtd_performance.html）＋ 即時資料（mtd_data.json）

口徑**完全重用**月報（build_investment_performance.py）：本檔 import 它，直接呼叫
load_adjust / db_asset_on / load_loans / classify_dividend，不另寫第二套算法。

四段式拆解（每類資產同一套）：
    帳面市值變化（dragon_assets.db：上月底最後一筆 → 最新一筆）
  − 新增投入（只算實際交割）
  − 估值更新（investment_performance_adjust.json[月份].估值更新，明列日期/as-of/原因）
  ＋ 配息實收（snapshot.dividend_records[月份]，與月報同一個 auto 分類）
  ＝ 市場面損益（含匯率）

⚠️ 保單那條序列是「一次一次截圖之間的差額」，同時含真實市場漲跌與前次估值誤差，
   現有資料無法完全分離 —— 所以本頁把「估值更新」明列成時間軸，不假裝能拆乾淨。

輸出：mtd_performance.html（固定檔名）＋ mtd_data.json
用法：python build_mtd_report.py [--quiet]
"""
import argparse
import datetime as dt
import json
import re
import sqlite3
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))
import build_investment_performance as bip  # noqa: E402
import performance_core as perf_core  # noqa: E402  ← INC-282 A 案：投資績效唯一計算層
import monthend_truth  # noqa: E402  ← 2026-12-10：月底真值（db 缺月初估值時的期初/期末基準）
import notion_weekly_trend_wrapper as nwtw  # noqa: E402  ← 事件鏈判準唯一來源（不在此重算）

CLASS_KEYS = ["股票", "基金", "保單"]
OUT_HTML = BASE / "mtd_performance.html"
OUT_JSON = BASE / "mtd_data.json"
# 資金成本燈號門檻（與 build_investment_performance.funding_cost_report 同值；改一處要同步）
SPREAD_GREEN = 0.012


def align_baseline_nw(metrics: dict, chains: list, base_day: str, nw_end=None):
    """基準日落在「結構事件鏈」中途時，回傳事件對齊後的淨值比較基準（2026-10-12 工單 §三）。

    背景：質押撥款／保單借貸清償的「資產腿」與「負債腿」入帳日不同（保單公司 3 個工作日），
    月初基準日若正好夾在兩腿之間，該日淨值即被單邊低估 → 期初期末相減不是本期淨值變化。

    口徑：判準一律委派 `notion_weekly_trend_wrapper`（compute_daily_metrics／detect_event_chains），
    本檔不重算、不寫死金額；**不改原始交易日期或歷史真值**，只調整報表比較基準。

    回傳 dict（皆為可重現的計算結果）：
      applied           基準日是否落在事件鏈內
      baseline_raw      月報原用基準日（＝上月末最後一筆）
      baseline_aligned  對齊後基準日（事件鏈起始日之前最後一個有效淨值日）
      net_worth_chg     對齊後淨值變化
      nw_raw            原基準日淨值
      nw_aligned        對齊後基準日淨值
      chain             觸發對齊的事件鏈（dates/first/reverse/ratio/amount/兩腿）
    """
    out = {"applied": False, "baseline_raw": base_day, "baseline_aligned": None,
           "net_worth_chg": None, "nw_raw": None, "nw_aligned": None, "chain": None}
    m0 = metrics.get(base_day)
    if not m0 or m0.get("nw") is None:
        return out
    out["nw_raw"] = m0["nw"]
    hit = next((c for c in chains if base_day in (c.get("dates") or [])), None)
    if not hit:
        return out
    chain_days = sorted(hit.get("dates") or [])
    priors = [d for d, m in metrics.items()
              if m.get("nw") is not None and d < chain_days[0]]
    if not priors:
        return out
    prev_day = max(priors)
    out.update({"applied": True, "baseline_aligned": prev_day,
                "nw_aligned": metrics[prev_day]["nw"], "chain": hit})
    if nw_end is not None:
        out["net_worth_chg"] = nw_end - out["nw_aligned"]
    return out


def _num(v):
    try:
        return float(v)
    except Exception:
        return 0.0


def _freshness(snap: dict, mk: str, end_date: str) -> list[dict]:
    """各源 as-of（給讀者判斷數字新鮮度；保單抓 snapshot 註記裡的日期）。"""
    out = [{"src": "資產序列（dragon_assets.db）", "date": end_date}]
    if snap.get("date"):
        out.append({"src": "snapshot 真值日", "date": str(snap.get("date"))})
    note = str(snap.get("note") or "")
    ins = snap.get("insurance_breakdown") or {}
    note = (str(ins.get("note") or "") + " " + note).strip()   # 保單 as-of 記在 insurance_breakdown.note
    dates = re.findall(r"\d{4}-\d{2}-\d{2}", note)
    if dates:
        out.append({"src": "保單（安聯 App 截圖）", "date": max(dates)})
    m = re.findall(r"(\d{1,2})/(\d{1,2})\s*App", note)
    if m:
        mm, dd = m[-1]
        out.append({"src": "保單（第一金 App 截圖）", "date": f"{mk[:4]}-{int(mm):02d}-{int(dd):02d}"})
    return out


def month_series(snap, adj_all, today, current, db=None):
    """月份序列：閉月以 performance_core（唯一計算層）為準，當月沿用 MTD 計算結果（不重算 → 零漂移）"""
    cur_mk = today.strftime("%Y-%m")
    out = []
    # 2026-12-02 修：閉月一律走 monthly_history（與績效頁同一入口、同一 db），
    # 否則 monthly_performance 在 payload 內拿不到 db 推導 → 市值變化變 0，
    # 月份統計會把 11 月 -105.9 萬顯示成 +15.8 萬。
    _hist = {}
    # 2026-12-10：月底真值（月報期末四桶）— db 32 天滾動窗缺月初列時用來補期初/期末
    try:
        _monthend = monthend_truth.load()
    except Exception:  # noqa: BLE001 — 缺檔時退回純 db 口徑（並由 mv0_source 標示）
        _monthend = {}
    try:
        # 用磁碟版 snapshot + 獨立連線，避免呼叫端傳入的 snap/db 已被改寫或關閉
        # （實測：payload 內的 db 會讓 monthly_history 推導不到市值變化）。
        import sqlite3 as _sq
        _snap_disk = json.loads((BASE / "snapshot.json").read_text(encoding="utf-8"))
        _db_disk = _sq.connect(str(BASE / "dragon_assets.db"))
        try:
            _mks = sorted(k for k in adj_all if len(k) == 7 and k[4] == "-")
            _h = perf_core.monthly_history(_mks, snap=_snap_disk, adjust_all=adj_all, db=_db_disk,
                                           monthend=_monthend)
            _hist = {m["month"]: m for m in (_h.get("months") or [])}
        finally:
            _db_disk.close()
    except Exception:  # noqa: BLE001 — 失敗時退回 monthly_performance（不得中斷產出）
        _hist = {}
    for mk in sorted(k for k in adj_all if len(k) == 7 and k[4] == "-"):
        y, m = int(mk[:4]), int(mk[5:7])
        a = adj_all.get(mk) or {}
        mstart = dt.date(y, m, 1)
        mlast = dt.date(y + (1 if m == 12 else 0), (1 if m == 12 else m + 1), 1) - dt.timedelta(days=1)
        is_cur = (mk == cur_mk)
        end = min(today, mlast)
        days = (end - mstart).days + 1
        reliable = bool(a.get("市值可靠", True))
        if is_cur and current:
            rows = [{"c": x["c"], "gross": x["gross"], "invest": x["invest"], "upd": x["upd_sum"],
                     "mkt": x["mkt"], "div": x["div"], "fee": x["fee"], "pnl": x["pnl"]} for x in current["classes"]]
            interest = current["interest"]["total"]
            basis = "即時計算"
        else:
            # INC-282 A 案 Task 1（2026-10-03）：閉月改讀 performance_core，禁止本檔自行重算。
            # 2026-12-02 修：必須傳 db，否則市值變化推導不到 → 閉月 pnl 退化成「只有配息−手續費」，
            # 月份統計會把 11 月 -105.9 萬顯示成 +15.8 萬（使用者實測發現）。
            _h_m = _hist.get(mk)
            if _h_m is not None:
                r = _h_m
            else:
                r = perf_core.monthly_performance(mk, snap=snap, adjust_all=adj_all, db=db,
                                                  monthend=_monthend)
            # upd 固定 0.0：本序列歷來不顯示估值更新（Task 2 逐位元不變；是否改為顯示真值屬 Task 3 決策點）
            rows = [{"c": x["c"], "gross": x["gross"], "invest": x["invest"], "upd": 0.0,
                     "mkt": x["mkt"], "div": x["div"], "fee": x["fee"], "pnl": x["pnl"]} for x in r["rows"]]
            interest = r["interest"]
            basis = "校正檔"
        grand = sum(r["pnl"] for r in rows)
        net = grand - interest
        out.append({"month": mk, "label": f"{y}/{m:02d}", "start": mstart.isoformat(), "end": end.isoformat(),
                    "days": days, "reliable": reliable, "is_current": is_cur, "basis": basis, "rows": rows,
                    "grand": grand, "interest": interest, "net": net, "div": sum(r["div"] for r in rows),
                    "net_per_day": (net / days) if days else None,
                    # 期初/期末基準來源（2026-12-10）：db 缺該日列時改用月底真值，缺口天數須可見
                    "mv0_source": (r.get("mv0_source") if isinstance(r, dict) else "") or "",
                    "mv0_asof": (r.get("mv0_asof") if isinstance(r, dict) else None),
                    "mv1_asof": (r.get("mv1_asof") if isinstance(r, dict) else None),
                    "mv0_gap_days": (r.get("mv0_gap_days") if isinstance(r, dict) else 0) or 0,
                    "mv1_gap_days": (r.get("mv1_gap_days") if isinstance(r, dict) else 0) or 0})
    return out


def week_buckets(db, today):
    """週桶（僅帳面市值變化；配息為月配、無逐日歸屬 → 不按週拆，頁面會註明）"""
    mon = today - dt.timedelta(days=today.weekday())
    defs = [("本週（週一起）", mon, today), ("近 7 天", today - dt.timedelta(days=6), today),
            ("上週", mon - dt.timedelta(days=7), mon - dt.timedelta(days=1)),
            ("前週", mon - dt.timedelta(days=14), mon - dt.timedelta(days=8))]
    out = []
    for label, d0, d1 in defs:
        a = bip.db_asset_on(db, (d0 - dt.timedelta(days=1)).isoformat())
        b = bip.db_asset_on(db, d1.isoformat())
        days = (d1 - d0).days + 1
        if not a or not b:
            out.append({"label": label, "start": d0.isoformat(), "end": d1.isoformat(), "days": days,
                        "rows": [], "total": None, "per_day": None})
            continue
        rows = [{"c": "股票", "chg": b[1] - a[1]}, {"c": "基金", "chg": b[2] - a[2]}, {"c": "保單", "chg": b[3] - a[3]}]
        tot = sum(r["chg"] for r in rows)
        out.append({"label": label, "start": d0.isoformat(), "end": d1.isoformat(), "days": days, "rows": rows,
                    "total": tot, "per_day": tot / days, "start_db": a[0], "end_db": b[0]})
    return out


def daily_series(db, month_start, today):
    """本月逐日三類合計帳面變化（未更新日＝沿用前值 → stale 標記）"""
    prev, out = None, []
    for r in db.execute("SELECT date, securities, funds, insurance FROM assets WHERE date >= ? AND date <= ? ORDER BY date",
                        (month_start.isoformat(), today.isoformat())):
        tot = _num(r[1]) + _num(r[2]) + _num(r[3])
        gap = (dt.date.fromisoformat(r[0]) - dt.date.fromisoformat(prev[0])).days if prev else 0
        out.append({"date": r[0], "chg": (tot - prev[1]) if prev else None,
                    "stale": (prev is not None and gap > 1), "gap": gap})
        prev = (r[0], tot)
    return out


def payload() -> dict:
    today = dt.date.today()
    mk = f"{today.year:04d}-{today.month:02d}"
    month_start = dt.date(today.year, today.month, 1)
    prev_end = month_start - dt.timedelta(days=1)

    adj_all = bip.load_adjust()
    a = adj_all.get(mk, {}) or {}
    adj_invest = a.get("新增投入", {}) or {}
    adj_src = a.get("資金來源", {}) or {}
    adj_mv = a.get("市值變化", {}) or {}
    adj_div = a.get("配息", {}) or {}
    adj_fee = a.get("手續費", {}) or {}
    adj_interest = a.get("利息", {}) or {}
    rate_overrides = a.get("資金成本", {}) or {}
    updates_all = a.get("估值更新", []) or []
    mv_reliable = a.get("市值可靠", True)

    snap = json.loads((BASE / "snapshot.json").read_text(encoding="utf-8"))
    db = sqlite3.connect(str(BASE / "dragon_assets.db"))
    end_row = bip.db_asset_on(db, today.isoformat())
    start_row = bip.db_asset_on(db, prev_end.isoformat())
    # 總資產另查（db_asset_on 只回 4 欄：date/securities/funds/insurance）
    def _db_total(d):
        r = db.execute("SELECT date, total_assets FROM assets WHERE date <= ? "
                       "ORDER BY date DESC LIMIT 1", (d,)).fetchone()
        return (_num(r[1]), r[0]) if r else (None, None)
    total_end, total_end_date = _db_total(today.isoformat())
    total_start, total_start_date = _db_total(prev_end.isoformat())

    def _db_cash(d):
        """同期現金（cash_total）— 現金非投資類，僅作四類對照用。"""
        r = db.execute("SELECT cash_total FROM assets WHERE date <= ? "
                       "ORDER BY date DESC LIMIT 1", (d,)).fetchone()
        return _num(r[0]) if r and r[0] is not None else None

    def _db_liab(d):
        """同期總負債（與 total_assets 同一列口徑）— 供「還債 ≠ 虧損」註記推算。"""
        r = db.execute("SELECT total_liabilities FROM assets WHERE date <= ? "
                       "ORDER BY date DESC LIMIT 1", (d,)).fetchone()
        return _num(r[0]) if r and r[0] is not None else None

    liab_end = _db_liab(today.isoformat())
    liab_start = _db_liab(prev_end.isoformat())

    # ── 基準日事件對齊（2026-10-12 工單 §三：修正比較口徑，不覆寫來源）──
    # 判準一律委派 notion_weekly_trend_wrapper（單一口徑）；視窗取基準日前 14 天以確保鏈起點可見。
    _win = db.execute(
        "SELECT date, total_assets, total_liabilities, cash_total FROM assets "
        "WHERE date >= ? AND date <= ? ORDER BY date",
        ((prev_end - dt.timedelta(days=14)).isoformat(), today.isoformat())).fetchall()
    _metrics = nwtw.compute_daily_metrics(
        [{"date": r[0], "total_assets": r[1], "total_liabilities": r[2], "cash_total": r[3]}
         for r in _win])
    _structural = [d for d, m in sorted(_metrics.items()) if m["structural"]]
    _chains = nwtw.detect_event_chains(_metrics, _structural)

    _weeks = week_buckets(db, today)
    _daily = daily_series(db, month_start, today)
    _cash0 = _db_cash(prev_end.isoformat())
    _cash1 = _db_cash(today.isoformat())
    db.close()
    if not end_row:
        raise RuntimeError("dragon_assets.db 沒有可用資產列")

    mv0 = {"股票": start_row[1], "基金": start_row[2], "保單": start_row[3]} if start_row else None
    mv1 = {"股票": end_row[1], "基金": end_row[2], "保單": end_row[3]}

    # 配息：與月報同一條 auto 分類（校正檔有指定則優先）
    dr = (snap.get("dividend_records") or {}).get(mk, {}) or {}
    auto_div = {c: 0.0 for c in CLASS_KEYS}
    for k, v in dr.items():
        if isinstance(v, (int, float)):
            auto_div[bip.classify_dividend(k)] += float(v)

    updates = [{"date": u.get("date"), "c": u.get("類") or u.get("類別"),
                "amount": _num(u.get("金額")), "as_of": u.get("as_of", ""),
                "kind": u.get("態樣", "估值更新"), "reason": u.get("原因", "")}
               for u in updates_all if isinstance(u, dict)]

    # 口徑更正（前期錯帳）：僅揭露、不併入損益（2026-11-17 裁示）
    caliber = perf_core.caliber_by_class(snap, mk)
    # 資金流：買進（流入）不是獲利、賣出（流出）不是虧損。公式與 performance_core
    # 完全一致（同一個 flow_sums），否則同一份資料會算出兩個損益（2026-11-17 修的
    # 就是 mtd 漏扣華航 11/06 買進 21,100 的缺口）。
    flows = a.get("資金流") or {}
    classes = []
    for c in CLASS_KEYS:
        inv = _num(adj_invest.get(c, 0))
        upd_sum = sum(u["amount"] for u in updates if u["c"] == c)
        div = _num(adj_div.get(c, auto_div.get(c, 0)))
        fee = _num(adj_fee.get(c, 0))
        gross = (mv1[c] - mv0[c]) if mv0 else 0
        if c in adj_mv:
            mkt = _num(adj_mv[c])
            basis = "校正檔指定"
        elif mv_reliable and mv0:
            fin, fout, _fd = perf_core.flow_sums(flows, c)
            mkt = gross - inv - upd_sum + fout - fin
            basis = "推導（含已登錄資金流）" if (fin or fout) else "推導"
        else:
            mkt = 0
            basis = "無月初基準，不計"
        classes.append({"c": c, "mv0": (mv0[c] if mv0 else None), "mv1": mv1[c],
                        "gross": gross, "invest": inv, "src": adj_src.get(c, ""),
                        "upd_sum": upd_sum, "mkt": mkt, "div": div, "fee": fee,
                        "caliber": caliber[c],
                        "pnl": mkt + div - fee, "basis": basis})

    # ── 現金（第四類，非投資）：使用者 2026-11-17 要求四類對照 ──
    # 現金沒有「投資損益」概念，顯示的是淨現金流（收支＋配息入帳＋還債）；
    # 因此不併入 grand（投資績效只算三類），僅在同一張表提供對照。
    cash_row = None
    _c0, _c1 = _cash0, _cash1
    if _c0 is not None and _c1 is not None:
        _cf = _c1 - _c0
        cash_row = {
            "c": "現金（非投資）", "mv0": _c0, "mv1": _c1,
            "gross": _cf, "mkt": _cf, "div": 0.0, "fee": 0.0, "pnl": _cf,
            "rate": (_cf / _c0) if _c0 else None,
            "rate_ann": (_cf / _c0 * 12) if _c0 else None,
            "caliber": 0.0, "invest": 0.0, "upd_sum": 0.0, "src": "",
            "basis": "淨現金流（收支／配息入帳／還債，非投資績效）",
            "div_yield_m": None, "div_yield_y": None, "share": None, "is_cash": True,
        }

    grand_mkt = sum(x["mkt"] for x in classes)
    grand_div = sum(x["div"] for x in classes)
    grand_fee = sum(x["fee"] for x in classes)
    sub_total = grand_mkt + grand_div - grand_fee

    # ── 本月報酬率／佔比／配息率（2026-09-22 使用者核准：本月頁只談本月，累計移到頁尾折疊）──
    total_mv0 = sum((x["mv0"] or 0) for x in classes) or 0
    for x in classes:
        b0 = x["mv0"] or 0
        x["rate"] = (x["pnl"] / b0) if b0 else None
        x["rate_ann"] = (x["rate"] * 12) if x["rate"] is not None else None
        x["share"] = (b0 / total_mv0) if total_mv0 else None
        x["div_yield_m"] = (x["div"] / b0) if (b0 and x["div"]) else None
        x["div_yield_y"] = (x["div_yield_m"] * 12) if x["div_yield_m"] is not None else None
    # 保單借貸月息 → 配息覆蓋倍數（本月頁該看的槓桿指標）
    policy_int = sum(l["monthly"] for l in bip.load_loans(snap, rate_overrides) if "保單借貸" in l["name"])
    for x in classes:
        x["int_cover"] = ((x["div"] / policy_int) if (x["c"] == "保單" and policy_int and x["div"]) else None)
        x["policy_int"] = (policy_int if x["c"] == "保單" else None)
    interest_total = sum(_num(v) for v in adj_interest.values())

    # 資金成本（結構化；公式與 funding_cost_report 相同）
    loans = bip.load_loans(snap, rate_overrides)
    total_bal = sum(l["balance"] for l in loans)
    total_m = sum(l["monthly"] for l in loans)
    # ── 國泰轉貸專區 + 鉅亨基金（2026-09-22 由月報搬入，整合頁吸收月報區塊）──
    _fb = snap.get("funds_breakdown", {}) or {}
    _ct = _fb.get("國泰直購", {}) or {}
    ct_items = sorted((k, _num(v)) for k, v in _ct.items() if k != "note" and isinstance(v, (int, float)))
    ct_cur = sum(v for _, v in ct_items)
    ct_cost = 12000000
    ct_int = sum(l["monthly"] for l in loans if "國泰" in l["name"])
    _fid = sum(v for k, v in ct_items if "富達" in k)
    ct_div_est = _fid * 0.0075          # 0.75%/月，與月報同源假設（不寫死金額）
    jh_rows = []
    for _grp in ("一般申購", "自由Pay"):
        _g = _fb.get(_grp, {}) or {}
        _vals = [_num(v) for k, v in _g.items() if k != "note" and isinstance(v, (int, float))]
        if _vals:
            jh_rows.append({"group": _grp, "n": len(_vals), "sum": sum(_vals)})
    total_pay = sum(l["payment"] for l in loans)
    wacc = (total_m * 12 / total_bal) if total_bal else 0
    inv_mv = (_num(snap.get("securities_total_market_value") or snap.get("securities_total"))
              + _num(snap.get("fund_market_value") or snap.get("funds_total"))
              + _num(snap.get("insurance_total")))
    div_month_actual = sum(_num(self_div) for self_div in (adj_div.values() or [])) or None
    div_base = div_month_actual if div_month_actual else _num(snap.get("dividend_month_expected"))   # 2026-10-10：移除寫死退路 100,000
    div_yield = (div_base * 12 / inv_mv) if inv_mv else 0
    spread = div_yield - wacc
    if spread >= SPREAD_GREEN:
        light, light_txt = "ok", f"🟢 利差充足（≥{SPREAD_GREEN*100:.1f}%）→ 現金流安全、套利空間存在"
    elif spread >= 0:
        light, light_txt = "warn", "🟡 利差偏薄（0~1.2%）→ 付息可、擴槓桿謹慎"
    else:
        light, light_txt = "bad", "🔴 利差為負 → 配息不足以 cover 利息，停止加槓桿"

    policies = []
    for nm, cost_key, cur_key, div_key in (("安聯 A+B", "allianz_cost", "allianz_ab_current_value", "allianz_cum_dividend"),
                                           ("第一金 FJXX", "firstjin_cost", "firstjin_current_value", "firstjin_cum_dividend")):
        cost = _num(snap.get(cost_key))
        cur = _num(snap.get(cur_key))
        cd = _num(snap.get(div_key))
        policies.append({"name": nm, "cost": cost, "current": cur, "principal": cur - cost,
                         "cum_div": cd, "real": cd + cur - cost})

    # ── 總資產變化的口徑註記（2026-10-12 使用者核准：避免「還債」被誤讀為虧損）──
    _liab_chg = (liab_end - liab_start) if (liab_start is not None and liab_end is not None) else None
    _nw_start = (total_start - liab_start) if (total_start is not None and liab_start is not None) else None
    _nw_end = (total_end - liab_end) if (total_end is not None and liab_end is not None) else None
    _nw_chg = (_nw_end - _nw_start) if (_nw_start is not None and _nw_end is not None) else None
    # 基準日事件對齊（同一口徑來源；端點一律用同一組期末值）
    _align = align_baseline_nw(_metrics, _chains, prev_end.isoformat(), _nw_end)

    return {
        "generated_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "month": mk,
        "period": {"start": month_start.isoformat(), "end": end_row[0],
                   "prev_end": prev_end.isoformat(), "start_db": (start_row[0] if start_row else ""),
                   "start_ref": total_start_date or (start_row[0] if start_row else "")},
        "total_assets": {"start": total_start, "end": total_end,
                         "chg": (total_end - total_start) if (total_start is not None and total_end is not None) else None},
        # 同期負債／淨值（全部由 db 推導，不寫死）：總資產變化含現金流，非投資績效
        "equity": {"liab_start": liab_start, "liab_end": liab_end, "liab_chg": _liab_chg,
                   "net_worth_start": _nw_start, "net_worth_end": _nw_end, "net_worth_chg": _nw_chg,
                   "alignment": _align},
        "mv_reliable": bool(mv_reliable),
        # 保單專屬：配息 vs 借貸月息覆蓋（本月頁該看的指標，不是累計本金）
        "policy_int": policy_int,
        "cathay": {"items": ct_items, "cur": ct_cur, "cost": ct_cost, "interest": ct_int,
                   "div_est": ct_div_est, "pl": ct_cur - ct_cost},
        "juhang": {"rows": jh_rows, "total": sum(r["sum"] for r in jh_rows), "count": sum(r["n"] for r in jh_rows)},
        "classes": classes,
        "cash": cash_row,
        "grand": {"mkt": grand_mkt, "div": grand_div, "fee": grand_fee, "sub": sub_total,
                  "caliber": sum(x["caliber"] for x in classes)},
        "total_mv0": total_mv0,
        "rate": ((sub_total / total_mv0) if total_mv0 else None),
        "rate_ann": ((sub_total / total_mv0 * 12) if total_mv0 else None),
        # 期間序列（2026-09-22 使用者核准：整合為一頁 + 7/8/9 月並列統計）
        "months": month_series(snap, adj_all, today, {"classes": classes, "interest": {"total": interest_total},
                                                     "grand": {"sub": sub_total}}, db=db),
        "weeks": _weeks,
        "daily": _daily,
        "interest": {"total": interest_total, "by": adj_interest},
        # perf.real = 實質市場變化＝Σ(帳面 − 帳務因素)，與摘要首行同口徑（2026-11-24 補：供下游直接讀，勿再誤用 gross 當績效）
        "perf": {"gross": sub_total, "net": sub_total - interest_total,
                 "real": round(sum((c.get("gross") or 0) - (c.get("caliber") or 0) for c in classes)
                               + ((cash_row.get("gross") or 0) - (cash_row.get("caliber") or 0)), 2),
                 "real_note": "實質市場變化＝Σ(帳面−帳務因素)；caliber 逐筆見 data/caliber_adjustments.json（只揭露、不計入損益）"},
        "updates": updates,
        "loans": [{"name": l["name"], "balance": l["balance"], "rate": l["rate"],
                   "monthly": l["monthly"], "payment": l["payment"]} for l in loans],
        "funding": {"total_balance": total_bal, "total_monthly_interest": total_m,
                    "total_payment": total_pay, "wacc": wacc, "inv_mv": inv_mv,
                    "div_base": div_base, "div_yield": div_yield, "spread": spread,
                    "light": light, "light_txt": light_txt,
                    "div_source": ("當月實收" if div_month_actual else "保守常態")},
        "policies": policies,
        "freshness": _freshness(snap, mk, end_row[0]),
        "dividend_raw": {k: v for k, v in dr.items() if isinstance(v, (int, float))},
    }


# ── 靜態摘要（無 JS 也看得到關鍵數字） ─────────────────────────────
def static_fallback(p: dict) -> str:
    def nt(v):
        try:
            return f"{int(round(float(v))):+,}"
        except Exception:
            return "—"

    # 2026-11-23 使用者定版：本月對外單一口徑＝實質市場變化＝Σ(帳面 − 帳務因素)
    _classes_d = p.get("classes") or []
    _cash_d = p.get("cash") or {}
    _real_all = (sum((c.get("gross") or 0) - (c.get("caliber") or 0) for c in (p.get("classes") or []))
                 + (_cash_d.get("gross") or 0) - (_cash_d.get("caliber") or 0)) if _classes_d or _cash_d else 0.0
    _ta0 = (p.get("total_assets") or {}).get("start") or 0
    _real_pct = (_real_all / _ta0 * 100) if _ta0 else None
    rows = [
        (f'{p["month"]} 本月實質市場變化（帳面−帳務）', nt(_real_all) + ("（%+.2f%%）" % _real_pct if _real_pct is not None else "") + "｜配息 " + nt(p["grand"]["div"]) + " 已入現金、不重複加"),
        ("　總資產變化（帳面）", nt(p["total_assets"].get("chg"))),
        ("　同期總負債變化", nt((p.get("equity") or {}).get("liab_chg"))),
        ("　同期淨值變化", nt((p.get("equity") or {}).get("net_worth_chg"))),
        ("　事件對齊淨值變化", (nt((p.get("equity") or {}).get("alignment", {}).get("net_worth_chg"))
                            + "（比較視窗 " + str((p.get("equity") or {}).get("alignment", {}).get("baseline_aligned"))
                            + " → " + str((p.get("period") or {}).get("end")) + "，含九月）")
                           if (p.get("equity") or {}).get("alignment", {}).get("applied") else "—（基準日未落於事件鏈）"),
        ("　※口徑註記", "總資產變化含現金流（還債／撥款／投入），≠ 投資績效；資產與負債同時減少＝拿現金還債"),
        ("　配息實收", nt(p["grand"]["div"])),
        ("　本月報酬率", "｜".join(f'{x["c"]} {x["rate"]*100:+.2f}%（佔 {(x["share"] or 0)*100:.1f}%）'
                                  for x in p["classes"] if x.get("rate") is not None)),
        ("　月份統計（同口徑淨損益・跨月比較，與本月實質不同義）", "｜".join(f'{m["label"]} {nt(m["net"])}（{m["days"]}天，日均 {nt(m["net_per_day"])}）'
                                    for m in (p.get("months") or []))),
        ("　週變化（僅帳面）", "｜".join(f'{w["label"]} {nt(w["total"])}'
                                    for w in (p.get("weeks") or []) if w.get("total") is not None)),
        ("　估值更新", nt(-sum(u["amount"] for u in p["updates"]))),
        ("帳面市值變化（未剔帳務・勿作績效）", nt(p["grand"]["mkt"])),
        ("　帳務修正（非市場損失）", (nt(p["grand"].get("caliber"))
                                + "｜日幣匯率記錯＋ETF 除息時點差，已於各類別註明不計損益")
                               if p["grand"].get("caliber") else "—"),
    ]
    for c in p["classes"]:
        _cal = c.get("caliber") or 0
        rows.append((f'　{c["c"]}', f'市值 {nt(c["gross"])}'
                     + (f'（含口徑調整 {nt(_cal)}，不計損益）' if _cal else '')
                     + f'｜配息 {nt(c["div"])}｜損益 {nt(c["pnl"])}'))
    rows.append(("淨利差", f'{p["funding"]["spread"]*100:+.2f}pp｜{p["funding"]["light_txt"]}'))
    tr = "".join(f"<tr><th>{k}</th><td>{v}</td></tr>" for k, v in rows)
    return ('<section class="card"><h2>◆ 摘要<em>（靜態版；JS 可用時自動升級為完整圖表）</em></h2>'
            f'<table class="fb"><tbody>{tr}</tbody></table></section>')


CSS = """
*{box-sizing:border-box}
body{margin:0;background:#0b1120;color:#e2e8f0;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","Noto Sans TC",sans-serif;line-height:1.5}
.wrap{max-width:1080px;margin:0 auto;padding:14px}
a{color:#93c5fd;text-decoration:none}
.top{display:flex;justify-content:space-between;align-items:flex-start;gap:10px;margin-bottom:12px}
h1{font-size:19px;font-weight:900;margin:0}
h1 small{display:block;font-size:11.5px;font-weight:500;color:#94a3b8;margin-top:3px}
.back{flex:0 0 auto;font-size:11.5px;border:1px solid #334155;border-radius:9px;padding:6px 9px;background:rgba(30,41,59,.7)}
.card{background:rgba(30,41,59,.55);border:1px solid rgba(148,163,184,.14);border-radius:14px;padding:13px 14px;margin-bottom:11px}
.card h2{font-size:13.5px;font-weight:800;margin:0 0 10px;display:flex;flex-wrap:wrap;gap:8px;align-items:baseline}
.card h2 em{font-style:normal;font-size:10.5px;font-weight:500;color:#94a3b8}
.grid{display:grid;gap:9px}
.grid>*{min-width:0}
.tscroll{max-width:100%}
.k4{grid-template-columns:repeat(2,1fr)}
.k2{grid-template-columns:1fr}
@media(min-width:720px){.k4{grid-template-columns:repeat(4,1fr)}.k2{grid-template-columns:1fr 1fr}}
.kpi{background:rgba(15,23,42,.75);border:1px solid rgba(148,163,184,.16);border-radius:12px;padding:10px 11px}
.kpi .lbl{font-size:10.5px;color:#94a3b8;letter-spacing:.02em}
.kpi .val{font-size:20px;font-weight:900;margin-top:2px;font-variant-numeric:tabular-nums}
.kpi .sub{font-size:10.5px;color:#94a3b8;margin-top:2px}
.up{color:#34d399}.down{color:#fb7185}.neutral{color:#e2e8f0}
.chip{display:inline-block;font-size:10.5px;font-weight:700;border-radius:999px;padding:2px 8px;border:1px solid}
.chip.ok{color:#6ee7b7;border-color:rgba(52,211,153,.4);background:rgba(52,211,153,.08)}
.chip.warn{color:#fcd34d;border-color:rgba(251,191,36,.4);background:rgba(251,191,36,.08)}
.chip.bad{color:#fda4af;border-color:rgba(251,113,133,.4);background:rgba(251,113,133,.08)}
.chip.info{color:#a5b4fc;border-color:rgba(129,140,248,.4);background:rgba(129,140,248,.08)}
.wf{margin-bottom:12px;padding-bottom:10px;border-bottom:1px solid rgba(148,163,184,.12)}
.wf:last-child{border-bottom:none;margin-bottom:0;padding-bottom:0}
.wf .head{display:flex;justify-content:space-between;align-items:center;gap:8px;margin-bottom:6px}
.wf .name{font-size:13px;font-weight:800}
.wf .amt{font-size:15px;font-weight:900;font-variant-numeric:tabular-nums}
.step{display:flex;justify-content:space-between;gap:10px;font-size:11.5px;color:#cbd5e1;padding:1.5px 0}
.step .v{font-variant-numeric:tabular-nums}
.step.total{border-top:1px solid rgba(148,163,184,.2);margin-top:4px;padding-top:5px;font-weight:800;color:#f1f5f9}
.note{font-size:11px;color:#94a3b8;border-top:1px solid rgba(148,163,184,.12);margin-top:8px;padding-top:8px}
table.fb,table.t{width:100%;border-collapse:collapse;font-size:12px}
table.fb th{text-align:left;font-weight:500;color:#94a3b8;padding:6px 8px;border-bottom:1px solid rgba(148,163,184,.14);white-space:nowrap;width:42%}
table.fb td{padding:6px 8px;border-bottom:1px solid rgba(148,163,184,.14);font-variant-numeric:tabular-nums;overflow-wrap:anywhere}
table.t th{text-align:right;font-weight:600;color:#94a3b8;font-size:11px;padding:5px 7px;border-bottom:1px solid rgba(148,163,184,.18)}
table.t th:first-child{text-align:left}
table.t td{text-align:right;padding:5px 7px;border-bottom:1px solid rgba(148,163,184,.1);font-variant-numeric:tabular-nums}
table.t td:first-child{text-align:left;color:#e2e8f0}
.tscroll{overflow-x:auto;-webkit-overflow-scrolling:touch}
.tscroll table{min-width:0}
@media(min-width:720px){.tscroll table{min-width:520px}}
@media(max-width:430px){table.t{font-size:11px}table.t th,table.t td{padding:4px 5px}}
.step .v,.wf .amt{white-space:nowrap}
.tl{position:relative;padding-left:15px}
.tl:before{content:"";position:absolute;left:4px;top:4px;bottom:4px;width:1px;background:rgba(148,163,184,.25)}
.tl .ev{position:relative;padding:6px 0;font-size:12.5px}
.tl .ev .src{display:block;font-size:11px;color:#94a3b8;margin-top:1px}
.tl .ev:before{content:"";position:absolute;left:-14px;top:12px;width:7px;height:7px;border-radius:50%;background:#fbbf24;box-shadow:0 0 0 3px rgba(251,191,36,.14)}
.muted{color:#94a3b8}
.chip2{display:inline-block;font-size:10.5px;padding:1px 7px;border-radius:999px;background:rgba(148,163,184,.16);color:#cbd5e1;margin-left:6px;white-space:nowrap}
.chip2.up{background:rgba(16,185,129,.18);color:#6ee7b7}
.chip2.down{background:rgba(244,63,94,.18);color:#fda4af}
.wf .head{flex-wrap:wrap}
.wf .head .rt{display:flex;gap:4px;flex-wrap:wrap;margin-left:auto;margin-right:6px}
.step.sub2 span{font-size:11px;color:#94a3b8}
details.bg{margin-top:14px;background:rgba(15,23,42,.55);border:1px solid rgba(148,163,184,.16);border-radius:12px;padding:10px 13px}
details.bg summary{cursor:pointer;font-size:12.5px;font-weight:700;color:#94a3b8}
details.bg[open] summary{color:#e2e8f0;margin-bottom:8px}
.period-tag{font-size:10.5px;color:#94a3b8;font-weight:500}
.bars{display:flex;flex-direction:column;gap:3px}
.bar{display:flex;align-items:center;gap:6px}
.bar .lb{font-size:10px;color:#94a3b8;width:34px;flex:none}
.bar .b{height:11px;border-radius:3px;min-width:2px}
.bar .b.up{background:linear-gradient(90deg,#065f46,#10b981)}
.bar .b.down{background:linear-gradient(90deg,#7f1d1d,#f43f5e)}
.bar.stale .lb{color:#64748b;text-decoration:line-through}
.bar .vv{font-size:10px;color:#94a3b8;margin-left:auto}
""".strip()

JS = """
function esc(s){ return String(s==null?'':s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;'); }
function money(n){ if(n===null||n===undefined||isNaN(n)){ return '—'; } var v=Math.round(n); return v.toLocaleString('en-US'); }
function sgn(n){ if(n===null||n===undefined||isNaN(n)){ return '—'; } return (n>=0?'+':'') + money(n); }
function cls(n){ return n>0?'up':(n<0?'down':'neutral'); }
function pct(n){ return (n>=0?'+':'') + (n*100).toFixed(2) + '%'; }
var PERIOD_END = '';

function kpi(lbl, val, sub, klass){
  return '<div class="kpi"><div class="lbl">'+esc(lbl)+'</div><div class="val '+(klass||'')+'">'+val+
         '</div><div class="sub">'+(sub||'')+'</div></div>';
}

function wfRow(c){
  var h = '<div class="wf"><div class="head"><div class="name">'+esc(c.c)+
          (c.share!=null?'<span class="chip2">佔 '+(c.share*100).toFixed(1)+'%</span>':'')+'</div>'+
          '<div class="rt">'+(c.rate!=null?'<span class="chip2 '+cls(c.rate)+'">本月 '+pct(c.rate)+'</span>':'')+
          (c.rate_ann!=null?'<span class="chip2">年化 '+pct(c.rate_ann)+'</span>':'')+'</div>'+
          '<div class="amt '+cls(c.pnl)+'">'+sgn(c.pnl)+'</div></div>';
  if(c.mv0!=null){ h += '<div class="step sub2"><span>月初市值 → '+esc(PERIOD_END)+'</span><span class="v">'+money(c.mv0)+' → '+money(c.mv1)+'</span></div>'; }
  h += '<div class="step"><span>帳面市值變化</span><span class="v '+cls(c.gross)+'">'+sgn(c.gross)+'</span></div>';
  if(c.invest){ h += '<div class="step"><span>− 新增投入'+(c.src?'（'+esc(c.src)+'）':'')+'</span><span class="v">'+money(-c.invest)+'</span></div>'; }
  if(c.upd_sum){ h += '<div class="step"><span>− 估值更新</span><span class="v">'+money(-c.upd_sum)+'</span></div>'; }
  h += '<div class="step total"><span>＝ 市場面損益'+(c.basis==='推導'?'（推定）':'')+'</span><span class="v '+cls(c.mkt)+'">'+sgn(c.mkt)+'</span></div>';
  if(c.caliber){
    // 2026-11-18 使用者指正：卡片只寫「※ 含口徑調整（不計入本月）」，但「市場面損益」仍含該筆 →
    //   使用者看到基金 -519,044 會以為真的虧 51 萬。改為明確「減口徑 → 實質市場 → 實質含息」三步。
    var _realMkt = c.mkt - c.caliber;
    h += '<div class="step"><span>− 口徑調整<small>（帳務記錯／除息時點，非市場虧損）</small></span><span class="v up">'+money(Math.abs(c.caliber))+'</span></div>';
    h += '<div class="step total"><span>＝ 實質市場損益</span><span class="v '+cls(_realMkt)+'">'+sgn(_realMkt)+'</span></div>';
  }
  h += '<div class="step"><span>＋ 配息實收</span><span class="v up">'+sgn(c.div)+'</span></div>';
  if(c.div_yield_m){ h += '<div class="step sub2"><span>配息率（本月配息 ÷ 月初市值）</span><span class="v">'+(c.div_yield_m*100).toFixed(2)+'%/月 ≈ '+(c.div_yield_y*100).toFixed(1)+'%/年</span></div>'; }
  if(c.int_cover!=null){ h += '<div class="step sub2"><span>配息 vs 借貸月息</span><span class="v">'+money(c.div)+' ÷ '+money(c.policy_int)+' → 覆蓋 '+c.int_cover.toFixed(1)+' 倍</span></div>'; }
  if(c.fee){ h += '<div class="step"><span>− 手續費</span><span class="v">'+money(-c.fee)+'</span></div>'; }
  h += '<div class="step total"><span>＝ '+esc(c.c)+'損益（含市值）</span><span class="v '+cls(c.pnl)+'">'+sgn(c.pnl)+'</span></div>';
  if(c.caliber){ h += '<div class="step sub2"><span>含息後（配息已入現金，不重複計入總資產）</span><span class="v '+cls(c.pnl - c.caliber)+'">'+sgn(c.pnl - c.caliber)+'</span></div>'; }
  if(c.basis!=='推導'){ h += '<div class="note">基準：'+esc(c.basis)+'</div>'; }
  return h+'</div>';
}

function wfCash(c){
  var h = '<div class="wf" style="opacity:.94"><div class="head"><div class="name">'+esc(c.c)+
          '<span class="chip2">對照</span></div>'+
          '<div class="rt">'+(c.rate!=null?'<span class="chip2 '+cls(c.rate)+'">淨流 '+pct(c.rate)+'</span>':'')+'</div>'+
          '<div class="amt '+cls(c.pnl)+'">'+sgn(c.pnl)+'</div></div>';
  if(c.mv0!=null){ h += '<div class="step sub2"><span>月初 → '+esc(PERIOD_END)+'</span><span class="v">'+money(c.mv0)+' → '+money(c.mv1)+'</span></div>'; }
  h += '<div class="step total"><span>＝ 淨現金流</span><span class="v '+cls(c.mkt)+'">'+sgn(c.mkt)+'</span></div>';
  h += '<div class="step sub2"><span>＋ 配息實收</span><span class="v">— 現金不另計配息</span></div>';
  h += '<div class="step sub2"><span>口徑</span><span class="v">'+esc(c.basis)+'</span></div>';
  return h + '</div>';
}

function render(d){
  var h = [], g = d.grand||{}, f = d.funding||{}, p = d.period||{}, t = d.total_assets||{};
  PERIOD_END = p.end || '';
  h.push('<header class="top"><div><h1>📈 本月績效<small>'+esc(d.month)+'　'+esc(p.start)+' ~ '+esc(p.end)+
         '（月初基準 '+esc(p.start_db||p.prev_end)+'）｜產生於 '+esc(d.generated_at)+'</small></h1></div>'+
         '<a class="back" href="index.html">← 回主儀表板</a></header>');

  var sub = (d.interest && d.interest.total) ? '已扣投資利息 '+money(d.interest.total) : '未扣利息（見資金成本卡）';

  // 2026-11-18 使用者指示：帳務因素必須記錄並在同一眼看到（「910,000 裡面有 400,000 是因為記錯」）
  var _cal = g.caliber||0, _real = (t.chg||0) - _cal;   // caliber 為負值（帳面中被口徑拖累的部分）→ 需減去
  if(_cal){
    h.push('<section class="card" style="margin-bottom:12px;border-left:4px solid #f59e0b">'+
      '<div style="font-size:13px;font-weight:700;margin-bottom:8px">🧾 帳面 vs 實質（帳務因素已分離）</div>'+
      '<table style="width:100%;font-size:12px;border-collapse:collapse">'+
      '<tr><td>帳面總資產變化</td><td class="'+cls(t.chg)+'" style="text-align:right;font-weight:700">'+sgn(t.chg)+'</td>'+
        '<td style="color:#94a3b8;padding-left:10px">'+money(t.start)+' → '+money(t.end)+'</td></tr>'+
      '<tr><td>減：帳務因素（非市場虧損）</td><td class="up" style="text-align:right;font-weight:600">+'+money(Math.abs(_cal))+'</td>'+
        '<td style="color:#94a3b8;padding-left:10px">日幣計價匯率記錯 ' + money(368877) + '（基金）｜ETF 除息缺口 ' + money(27730) + '（股票）</td></tr>'+
      '<tr style="border-top:1px solid #334155"><td style="font-weight:700">實質市場變化</td>'+
        '<td class="'+cls(_real)+'" style="text-align:right;font-weight:700">'+sgn(_real)+'</td>'+
        '<td style="color:#94a3b8;padding-left:10px">'+pct((_real/(t.start||1)))+'｜配息 '+sgn(g.div)+' 已入現金</td></tr>'+
      '</table>'+
      '<div style="margin-top:8px;font-size:12px;color:#cbd5e1">逐類實質（帳面 − 口徑，合計＝'+sgn(_real)+'）：'+
        (d.classes||[]).concat(d.cash?[d.cash]:[]).map(function(c){
          var r=(c.gross||0)-(c.caliber||0), pc=c.mv0?pct(r/c.mv0):'—';
          return '<span style="display:inline-block;margin:2px 10px 2px 0"><b class="'+cls(r)+'">'+esc(c.c)+' '+sgn(r)+'</b>'+
                 '<span style="color:#64748b">（'+pc+'）</span></span>';
        }).join('')+
      '</div>'+
      '<div style="font-size:11px;color:#64748b;margin-top:6px">口徑明細永久記錄於 <code>data/caliber_adjustments.json</code>（逐筆含金額、根因、使用者指示、市場對照）｜只揭露、不計入損益</div>'+
      '</section>');
  }

  h.push('<section class="grid k4">');
  h.push(kpi('本月實質市場變化（帳面−帳務）', '<span class="'+cls(_real)+'">'+sgn(_real)+'</span>', esc(sub)));
  h.push(kpi('總資產變化', '<span class="'+cls(t.chg)+'">'+sgn(t.chg)+'</span>', '帳面（含未實現、含配息）｜⚠️ 含現金流，非投資績效'));
  h.push(kpi('配息實收（三類）', '<span class="up">'+sgn(g.div)+'</span>', '股票＋基金＋保單'));
  h.push(kpi('本月報酬率', '<span class="'+(d.rate==null?'':(d.rate>=0?'up':'down'))+'">'+(d.rate==null?'—':pct(d.rate))+'</span>',
             '以月初市值 '+money(d.total_mv0)+' 計（年化＝單月推估 '+(d.rate_ann==null?'—':pct(d.rate_ann))+'）'));
  h.push(kpi('淨利差（配息−資金成本）', '<span class="'+(f.light==='ok'?'up':(f.light==='bad'?'down':''))+'">'+(f.spread*100).toFixed(2)+'pp</span>',
             '加權資金成本 '+(f.wacc*100).toFixed(2)+'%'));
  h.push('</section>');

  // 總資產變化口徑註記（2026-10-12 使用者核准：避免「還債」被誤讀為虧損；數字全部由 db 推導）
  var eq = d.equity||{};
  if(t.chg!=null){
    h.push('<section class="card"><h2>◆ 總資產變化說明<em>'+esc(p.start_db||p.prev_end)+' → '+esc(p.end)+'｜帳面 ≠ 投資績效</em></h2>');
    h.push('<div class="tscroll"><table class="t"><thead><tr><th>項目</th><th>變化</th></tr></thead><tbody>');
    h.push('<tr><td>帳面總資產<br><span class="muted" style="font-size:10.5px">'+money(t.start)+' → '+money(t.end)+'</span></td><td class="'+cls(t.chg)+'"><b>'+sgn(t.chg)+'</b></td></tr>');
    if(eq.liab_start!=null){ h.push('<tr><td>同期總負債<br><span class="muted" style="font-size:10.5px">'+money(eq.liab_start)+' → '+money(eq.liab_end)+'</span></td><td class="'+cls(eq.liab_chg)+'">'+sgn(eq.liab_chg)+'</td></tr>'); }
    if(eq.net_worth_start!=null){ h.push('<tr><td>同期淨值<br><span class="muted" style="font-size:10.5px">'+money(eq.net_worth_start)+' → '+money(eq.net_worth_end)+'</span></td><td class="'+cls(eq.net_worth_chg)+'"><b>'+sgn(eq.net_worth_chg)+'</b></td></tr>'); }
    h.push('</tbody></table></div>');
    var al = eq.alignment||{};
    if(al.applied){
      h.push('<div class="tscroll" style="margin-top:8px"><table class="t"><thead><tr><th>事件對齊後</th><th>變化</th></tr></thead><tbody>');
      h.push('<tr><td>基準回退至 '+esc(al.baseline_aligned)+'<br><span class="muted" style="font-size:10.5px">比較視窗 '+esc(al.baseline_aligned)+' → '+esc(p.end)+'（含九月）｜事件鏈 '+esc((al.chain&&al.chain.dates||[]).join('、'))+'：資產腿／負債腿分日入帳</span></td><td class="'+cls(al.net_worth_chg)+'"><b>'+sgn(al.net_worth_chg)+'</b></td></tr>');
      h.push('</tbody></table></div>');
    }
    h.push('<div class="note">⚠️ <b>帳面總資產變化含現金流</b>（清償負債／質押撥款／新增投入／資金過境），<b>不等於投資績效</b>；'+
           '投資成果只看「本月投資損益 '+sgn(d.perf.net)+'」。總資產與負債<b>同時減少</b>＝「拿現金還債」（負債清償，非虧損），實質變化要看<b>淨值</b>。'+
           (al.applied
             ? '期初 '+esc(al.baseline_raw)+' 適逢保單借貸沖銷入帳時差（保單公司 3 個工作日：現金已轉出、負債未沖銷），該日淨值被單邊低估 → 上列帳面淨值變化不可比；已另列「事件對齊後」（基準回退至 '+esc(al.baseline_aligned)+'）。原始交易日期與歷史真值均未更動。'
             : '期初日若適逢保單借貸沖銷入帳時差（保單公司 3 個工作日：現金已轉出、負債未沖銷），該日淨值會偏低而放大淨值變化，需另行校正。')+'</div>');
    h.push('</section>');
  }

  h.push('<section class="card"><h2>◆ 四類拆解<em>帳面 → 投入/校正 → 市場 → 配息（前三類投資；現金為對照）</em></h2>');
  (d.classes||[]).forEach(function(c){ h.push(wfRow(c)); });
  if(d.cash){ h.push(wfCash(d.cash));
    var _invPnl = (d.classes||[]).reduce(function(a,x){return a+(x.pnl||0);},0);
    var _invGross = (d.classes||[]).reduce(function(a,x){return a+(x.gross||0);},0);
    h.push('<div class="note">四類帳面市值變化合計 <b class="'+cls(_invGross+d.cash.gross)+'">'+sgn(_invGross+d.cash.gross)+'</b>'+
      '（投資三類 '+sgn(_invGross)+' ＋ 現金 '+sgn(d.cash.gross)+'）＝ 總資產變化；'+
      '投資三類含息損益 <b class="'+cls(_invPnl)+'">'+sgn(_invPnl)+'</b>。'+
      '⚠️ 現金淨流已含配息入帳，故不與投資類含息損益相加。</div>');
  }
  h.push('<div class="note">市場面＝帳面市值變化 − 新增投入 − 估值更新（推定值，含匯率）。'+
         '配息實收為本月入帳金額；月配息基金的除息本身會壓低淨值，已由「配息實收」加回，不重複計算。</div>');
  h.push('</section>');

  // 週損益（僅帳面市值變化；配息為月配無逐日歸屬）
  if((d.weeks||[]).length){
    h.push('<section class="card"><h2>◆ 週損益<em>帳面市值變化（配息為月配，不按週拆）</em></h2>');
    h.push('<div class="tscroll"><table class="t"><thead><tr><th>期間</th><th>天數</th><th>股票</th><th>基金</th><th>保單</th><th>合計</th><th>日均</th></tr></thead><tbody>');
    (d.weeks||[]).forEach(function(w){
      h.push('<tr><td>'+esc(w.label)+'<br><span class="period-tag">'+esc(w.start)+'~'+esc(w.end)+'</span></td><td>'+esc(w.days)+'</td>');
      if(w.total==null){ h.push('<td colspan="5">資料不足</td></tr>'); return; }
      (w.rows||[]).forEach(function(r){ h.push('<td class="'+cls(r.chg)+'">'+sgn(r.chg)+'</td>'); });
      var _adj = (d.updates||[]).filter(function(u){ return u.date>=w.start && u.date<=w.end; });
      var _tag = _adj.length ? '<span class="chip2 down">含帳務校正 '+sgn(_adj.reduce(function(a,u){return a+u.amount;},0))+'</span>' : '';
      h.push('<td class="'+cls(w.total)+'"><b>'+sgn(w.total)+'</b>'+_tag+'</td><td class="'+cls(w.per_day)+'">'+sgn(w.per_day)+'</td></tr>');
    });
    h.push('</tbody></table></div><div class="note">本週＝週一起算（今日 '+esc(PERIOD_END)+'）。⚠️ 週數字<b>只含帳面市值變化</b>：配息是月配（無法按週歸屬）、且未扣利息，'+
           '所以<b>不可與「月份統計」的投資績效相加或相除</b>（該欄已扣利息 '+money((d.interest||{}).total)+'）。要看整體請用「近 7 天」當趨勢、月對月請看「月份統計」。</div></section>');
  }

  // 本月每日走勢
  var dl = (d.daily||[]).filter(function(x){ return x.chg!=null; });
  if(dl.length){
    var mx = Math.max.apply(null, dl.map(function(x){ return Math.abs(x.chg); })) || 1;
    h.push('<section class="card"><h2>◆ 本月每日走勢<em>三類合計帳面變化｜日期刪除線＝當日未更新（沿用前值）</em></h2><div class="bars">');
    dl.forEach(function(x){
      h.push('<div class="bar'+(x.stale?' stale':'')+'"><span class="lb">'+esc(x.date.slice(5))+'</span>'+
             '<div class="b '+cls(x.chg)+'" style="width:'+Math.max(2, Math.round(Math.abs(x.chg)/mx*100))+'%"></div>'+
             '<span class="vv '+cls(x.chg)+'">'+sgn(x.chg)+'</span></div>');
    });
    h.push('</div><div class="note">長條長度＝當日三類合計帳面變化（相對本月最大變動）。沒有長條的日子代表資料未更新，不是沒動。</div></section>');
  }

  // 月份統計（7/8/9 同口徑並列）
  if((d.months||[]).length){
    h.push('<section class="card"><h2>◆ 月份統計<em>同口徑並列：閉月讀校正檔、當月即時計算</em></h2>');
    h.push('<div class="tscroll"><table class="t"><thead><tr><th>月份</th><th>天數</th><th>股票</th><th>基金</th><th>保單</th><th>三類合計</th><th>配息</th><th>利息</th><th>投資績效</th><th>日均</th></tr></thead><tbody>');
    (d.months||[]).forEach(function(m){
      var _src='';
      if(m.mv0_source==='月底真值'){ _src='｜基準：月底真值'+(m.mv0_asof?' '+esc(m.mv0_asof):''); }
      else if(m.mv0_source){ _src='｜基準：'+(m.mv0_asof?esc(m.mv0_asof):'db'); }
      var _gap='';
      if(m.mv0_gap_days>0){ _gap+='｜⚠️ 期初缺 '+m.mv0_gap_days+' 天'; }
      if(m.mv1_gap_days>0){ _gap+='｜⚠️ 期末缺 '+m.mv1_gap_days+' 天'; }
      h.push('<tr><td>'+esc(m.label)+(m.is_current?' <span class="chip2 up">本月至今</span>':'')+
             '<br><span class="period-tag">'+esc(m.start)+'~'+esc(m.end)+(m.reliable?'':'｜⚠️ 市值不可靠')+_src+_gap+'</span></td><td>'+esc(m.days)+'</td>');
      (m.rows||[]).forEach(function(r){ h.push('<td class="'+cls(r.pnl)+'">'+sgn(r.pnl)+'</td>'); });
      h.push('<td class="'+cls(m.grand)+'"><b>'+sgn(m.grand)+'</b></td><td class="up">'+sgn(m.div)+'</td>'+
             '<td class="down">'+(m.interest==null?'—':sgn(-m.interest))+'</td><td class="'+cls(m.net)+'"><b>'+sgn(m.net)+'</b></td>'+
             '<td class="'+cls(m.net_per_day)+'">'+sgn(m.net_per_day)+'</td></tr>');
    });
    h.push('</tbody></table></div><div class="note">口徑：三類損益＝帳面市值變化 − 新增投入 − 估值更新 ＋ 配息 − 手續費；投資績效＝三類損益 − 利息。'+
           '月份長度不同（未收月天數較少）→ 比較請看<b>日均</b>。7 月市值不可靠（db 逐日自 8/24 起、ETF 建倉時點未知）→ 該月只計配息與利息。</div>'+
           '<div class="note">期初/期末基準：db 為 32 天滾動窗，月初查無上月底估值時改用<b>月底真值</b>（月報期末四桶，見 <code>data/monthend_truth.json</code>）；'+
           '若仍只能用非精確日會標示缺口天數。<b>此表是投資績效（只含股票／基金／保單），與「資產變化」的金融淨值不同義</b>：'+
           '後者含現金桶、負債還本與帳務因素。</div></section>');
  }

  // 國泰轉貸專區（2026-09-22 由月報搬入）
  if(d.cathay && (d.cathay.items||[]).length){
    h.push('<section class="card"><h2>◆ 🏦 國泰轉貸 1,200萬<em>借貸資金：投入列帳面、漲跌才計績效</em></h2>');
    h.push('<div class="tscroll"><table class="t"><thead><tr><th>標的</th><th>目前市值</th></tr></thead><tbody>');
    (d.cathay.items||[]).forEach(function(x){ h.push('<tr><td>'+esc(x[0])+'</td><td>'+money(x[1])+'</td></tr>'); });
    h.push('<tr><td><b>合計 '+money(d.cathay.cur)+' vs 投入 '+money(d.cathay.cost)+'</b></td><td><b class="'+cls(d.cathay.pl)+'">'+sgn(d.cathay.pl)+'</b></td></tr>');
    h.push('</tbody></table></div><div class="note">富達月配息估 '+money(d.cathay.div_est)+'（市值×0.75%/月）vs 國泰月息 '+money(d.cathay.interest)+
           ' → '+(d.cathay.div_est>=d.cathay.interest?'✅ 配息可 cover 利息':'⚠️ 配息不足 cover 利息')+
           '。市值為 snapshot 最新真值（非逐日），配息月配。</div></section>');
  }

  // 鉅亨網基金（非國泰管道；2026-09-22 由月報搬入）
  if(d.juhang && (d.juhang.rows||[]).length){
    h.push('<section class="card"><h2>◆ 📦 鉅亨網基金<em>與國泰轉貸分開列｜市值已含在「基金」類</em></h2>');
    h.push('<div class="tscroll"><table class="t"><thead><tr><th>群組</th><th>檔數</th><th>市值</th></tr></thead><tbody>');
    (d.juhang.rows||[]).forEach(function(r){ h.push('<tr><td>'+esc(r.group)+'</td><td>'+esc(r.n)+'</td><td>'+money(r.sum)+'</td></tr>'); });
    h.push('<tr><td><b>合計</b></td><td><b>'+esc(d.juhang.count)+' 檔</b></td><td><b>'+money(d.juhang.total)+'</b></td></tr>');
    h.push('</tbody></table></div><div class="note">基金類本月配息 '+money((d.classes||[]).filter(function(x){return x.c==="基金";}).map(function(x){return x.div;})[0]||0)+'（鉅亨小額月配＋國泰基金配息）。</div></section>');
  }

  if((d.updates||[]).length){
    h.push('<section class="card"><h2>◆ 估值更新<em>帳務校正事件（不是市場虧損）</em></h2><div class="tl">');
    d.updates.forEach(function(u){
      h.push('<div class="ev"><b>'+esc(u.date)+'</b>　'+esc(u.c)+'　'+
             '<span class="'+cls(u.amount)+'">'+sgn(u.amount)+'</span>'+
             '<span class="src">'+esc(u.kind)+(u.as_of?('｜真值 as-of '+esc(u.as_of)):'')+(u.reason?('｜'+esc(u.reason)):'')+'</span></div>');
    });
    h.push('</div><div class="note">估值更新＝兩次截圖/真值同步之間的差額被歸為「帳務校正」的部分。'+
           '保單序列本身是截圖之間的差額，內含市場漲跌與前次估值誤差，無法完全分離 —— 本清單只列已確認的事件。</div></section>');
  }

  h.push('<section class="card"><h2>◆ 資金成本<em>借款利息 vs 投資現金流</em></h2><div class="grid k2"><div>');
  h.push('<div class="tscroll"><table class="t"><thead><tr><th>借款</th><th>餘額</th><th>利率</th><th>實際月付</th><th>其中利息</th></tr></thead><tbody>');
  (d.loans||[]).forEach(function(l){
    h.push('<tr><td>'+esc(l.name)+'</td><td>'+money(l.balance)+'</td><td>'+(l.rate*100).toFixed(2)+'%</td>'+
           '<td>'+money(l.payment)+'</td><td>'+money(l.monthly)+'</td></tr>');
  });
  h.push('<tr><td><b>合計</b></td><td><b>'+money(f.total_balance)+'</b></td><td>—</td><td><b>'+money(f.total_payment)+
         '</b></td><td><b>'+money(f.total_monthly_interest)+'</b></td></tr></tbody></table></div>');
  h.push('</div><div>');
  h.push('<div class="tscroll"><table class="t"><tbody>'+
    '<tr><td>加權平均資金成本</td><td>'+(f.wacc*100).toFixed(2)+'%/年</td></tr>'+
    '<tr><td>投資市值（股票＋基金＋保單）</td><td>'+money(f.inv_mv)+'</td></tr>'+
    '<tr><td>配息（'+esc(f.div_source)+'）</td><td>'+money(f.div_base)+'</td></tr>'+
    '<tr><td>配息殖利率</td><td>'+(f.div_yield*100).toFixed(2)+'%/年</td></tr>'+
    '<tr><td><b>淨利差</b></td><td><b>'+(f.spread*100).toFixed(2)+'pp</b></td></tr>'+
    '</tbody></table></div>');
  h.push('<div style="margin-top:8px"><span class="chip '+esc(f.light)+'">'+esc(f.light_txt)+'</span></div>');
  h.push('</div></div><div class="note">純配息 '+money(f.div_base)+' vs 純月息 '+money(f.total_monthly_interest)+
         '；實際月付含本金攤還 '+money(f.total_payment)+'（永豐房貸為本利攤還）。</div></section>');

  var _pc = (d.policies||[]).reduce(function(a,x){return a+(x.cost||0);},0),
      _pr = (d.policies||[]).reduce(function(a,x){return a+(x.real||0);},0);
  h.push('<details class="bg"><summary>📦 背景資訊（非本月）｜保單自買入累計 — 投入 '+money(_pc)+'｜真實累計 '+sgn(_pr)+'（點開看明細）</summary>'+
         '<div class="period-tag">⚠️ 不同時間尺度：下面是「自買入至今」的累計口徑，上面全部是本月。月配息基金的現值會被配息搬走，所以「現值 &lt; 成本」是常態，不是虧損 —— 累計要看「累計配息 ＋ (現值 − 成本)」。</div>');
  h.push('<div class="tscroll"><table class="t"><thead><tr><th>保單</th><th>投入</th><th>現值</th><th>本金</th><th>累計配息</th><th>真實績效</th></tr></thead><tbody>');
  var rsum = 0;
  (d.policies||[]).forEach(function(x){
    rsum += x.real;
    h.push('<tr><td>'+esc(x.name)+'</td><td>'+money(x.cost)+'</td><td>'+money(x.current)+'</td>'+
           '<td class="'+cls(x.principal)+'">'+sgn(x.principal)+'</td><td>'+money(x.cum_div)+'</td>'+
           '<td class="'+cls(x.real)+'"><b>'+sgn(x.real)+'</b></td></tr>');
  });
  h.push('<tr><td><b>合計</b></td><td>—</td><td>—</td><td>—</td><td>—</td><td class="'+cls(rsum)+'"><b>'+sgn(rsum)+'</b></td></tr>');
  h.push('</tbody></table></div><div class="note">只讀「現值 − 成本」會看到本金 −4.5%，但月配息基金的配息已入袋；把累計配息加回才是真實績效。</div></details>');
  h.push('<div class="note" style="margin-top:10px">📄 完整月報（含 🏦 國泰轉貸專區、鉅亨基金檢核）：<a href="investment_performance.html">點此開啟</a>｜本頁為整合後的投資績效總覽（本週／本月／7-8-9 月）。</div>');

  h.push('<section class="card"><h2>◆ 資料基準<em>各源 as-of（越舊的數字越可能再變）</em></h2><table class="t"><tbody>');
  (d.freshness||[]).forEach(function(x){ h.push('<tr><td>'+esc(x.src)+'</td><td>'+esc(x.date)+'</td></tr>'); });
  h.push('</tbody></table><div class="note">本月為「未收月」：月底前市值與配息都會再動，最終版以每月 1 日的月報為準。'+
         (d.mv_reliable?'':'⚠️ 本月市值基準不足，市場面未計。')+'</div></section>');

  return h.join('');
}

var seed = {};
try { seed = JSON.parse(document.getElementById('seed').textContent); } catch(e){ seed = {}; }
var app = document.getElementById('app');
try { app.innerHTML = render(seed); } catch(e){ /* 保留靜態摘要 */ }
if(window.fetch){
  fetch('mtd_data.json', {cache:'no-store'}).then(function(r){ return r.json(); }).then(function(fresh){
    try { app.innerHTML = render(fresh); } catch(e){}
  }).catch(function(){});
}
""".strip()

HTML_TPL = """<!DOCTYPE html>
<html lang="zh-Hant-TW">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>📈 龍九本月績效</title>
<style>__CSS__</style>
</head>
<body>
<div class="wrap" id="app">__FALLBACK__</div>
<script type="application/json" id="seed">__SEED__</script>
<script>__JS__</script>
</body>
</html>
""".strip()


def main() -> int:
    ap = argparse.ArgumentParser(description="產出本月績效頁（mtd_performance.html + mtd_data.json）")
    ap.add_argument("--quiet", action="store_true", help="只產檔、不印摘要（cron 用）")
    a = ap.parse_args()

    d = payload()
    seed = json.dumps(d, ensure_ascii=False).replace("</", "<\\/")
    html = (HTML_TPL.replace("__CSS__", CSS).replace("__JS__", JS)
            .replace("__SEED__", seed).replace("__FALLBACK__", static_fallback(d)))
    OUT_HTML.write_text(html, encoding="utf-8", newline="\n")
    OUT_JSON.write_text(json.dumps(d, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")

    if not a.quiet:
        g = d["grand"]
        print(f"✅ {OUT_HTML.name}（{OUT_HTML.stat().st_size:,} bytes）＋ {OUT_JSON.name}"
              f"（{OUT_JSON.stat().st_size:,} bytes）")
        print(f"   {d['month']}（{d['period']['start']}~{d['period']['end']}）"
              f"｜市場面 {g['mkt']:+,.0f}｜配息 {g['div']:+,.0f}｜損益 {g['sub']:+,.0f}"
              f"｜估值更新 {sum(u['amount'] for u in d['updates']):+,.0f} 共 {len(d['updates'])} 筆")
        for c in d["classes"]:
            print(f"     {c['c']}：帳面 {c['gross']:+,.0f}｜市場 {c['mkt']:+,.0f}｜配息 {c['div']:+,.0f}｜損益 {c['pnl']:+,.0f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
