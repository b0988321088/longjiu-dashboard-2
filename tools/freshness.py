#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""資料新鮮度：每個資產來源的 as_of、匯入日、落後天數、可信度分級。

為什麼要有這支（2026-11-18）：
    11/18 的總資產 25,970,345 其實是六個不同日期的拼盤 ——
    11/17 證券 ＋ 11/16 國泰基金 ＋ 11/13 鉅亨 ＋ 11/13 安聯
    ＋ 11/16 第一金 ＋ 11/16 現金。
    報表上看不出哪一個是舊的，於是「過去五天的跌」被壓縮成「今天掉 46 萬」。

2026-11-30 治本（INC：首頁新鮮度卡卡在 11/17-18，使用者問「今天不是有更新嗎」）：
    第一版 compute() 把 snapshot.data_freshness 當主來源，但那是一個「人工維護」區塊，
    全系統沒有任何腳本會更新它 —— 同一個坑 asset_diff_monitor 在 INC-235 已經踩過並改成
    「一律由機器 as-of 欄位推導」。本檔現在對齊同一套推導（as_of 來源見 _SOURCES），
    data_freshness 只作人工補充列，永不用它決定日期（fail-closed，缺值顯示「待補」）。

    同時把「as-of（資料基準日）」與「匯入日（我方取得日）」分開顯示：
    基金淨值 T+1、保單截圖常有評價日差，只給 as-of 會讓人誤以為「沒更新」。

分級（依 as_of 落後天數）：0–3 天 fresh（🟢）／4–7 天 warn（🟡）／>7 天 stale（🔴）

用法：
    python tools/freshness.py              # 文字表
    python tools/freshness.py --json       # JSON（給日報／儀表板注入）
    python tools/freshness.py --exit-code  # 任一來源 stale → rc=1（可放閘門）
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SNAP = REPO / "snapshot.json"

# key → 顯示名
LABELS = [
    ("securities", "證券"),
    ("funds_cathay", "國泰基金"),
    ("funds_heng", "鉅亨基金"),
    ("insurance_allianz", "安聯保單"),
    ("insurance_firstjin", "第一金保單"),
    ("cash", "現金"),
    # 2026-12-21：匯率納入管控（每日 tools/fx_daily_update.py 更新 snapshot.fx_rates）
    ("fx", "匯率"),
]

FRESH_MAX = 3
WARN_MAX = 7


def _parse(d) -> date | None:
    if not d:
        return None
    if isinstance(d, date):
        return d
    s = str(d).strip()[:10]
    for fmt in ("%Y-%m-%d", "%Y/%m/%d"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def _dig(obj, *keys):
    cur = obj
    for k in keys:
        if not isinstance(cur, dict):
            return None
        cur = cur.get(k)
    return cur


def _derive(snap: dict) -> dict:
    """由 snapshot 的機器欄位推導每個來源的 (as_of, imported_at, 欄位說明)。

    對齊 asset_diff_monitor.py:1268 的 _src_rows（單一真值，勿另造一套）：
      現金   → cash_source.date
      證券   → securities.price_date（收盤估值日）
      第一金 → firstjin_detail.last_update
      安聯   → policy_valuation_dates.allianz（保單估值日，與 date_integrity 同源）
      國泰／鉅亨 → fund_nav_dates[標籤]（基金淨值日）
    匯入日一律 source_import_dates[標籤]；缺值顯示「—」。
    """
    sids = snap.get("source_import_dates") or {}
    fnd = snap.get("fund_nav_dates") or {}
    return {
        "securities": (
            _dig(snap, "securities", "price_date"),
            sids.get("證券部位"),
            "securities.price_date",
        ),
        "funds_cathay": (
            fnd.get("國泰直購（富達/聯博/B11）"),
            sids.get("基金 國泰直購（富達/聯博/B11）"),
            "fund_nav_dates",
        ),
        "funds_heng": (
            fnd.get("鉅亨（一般申購＋自由Pay）"),
            sids.get("基金 鉅亨（一般申購＋自由Pay）"),
            "fund_nav_dates",
        ),
        "insurance_allianz": (
            _dig(snap, "policy_valuation_dates", "allianz"),
            sids.get("保單 安聯 A/B（App）"),
            "policy_valuation_dates.allianz",
        ),
        "insurance_firstjin": (
            _dig(snap, "firstjin_detail", "last_update"),
            sids.get("保單 第一金"),
            "firstjin_detail.last_update",
        ),
        "cash": (
            _dig(snap, "cash_source", "date"),
            sids.get("現金／銀行（Moneybook）"),
            "cash_source.date",
        ),
        "fx": (
            _dig(snap, "fx_rates", "as_of"),
            None,
            "fx_rates.as_of",
        ),
    }


def compute(snap: dict, today: date | None = None) -> dict:
    today = today or date.today()
    derived = _derive(snap)
    manual = snap.get("data_freshness") or {}  # 僅作人工補充說明，不決定日期
    rows = []
    for key, label in LABELS:
        as_of_raw, imported_raw, field = derived.get(key, (None, None, ""))
        as_of = _parse(as_of_raw)
        imported = _parse(imported_raw)
        lag = (today - as_of).days if as_of else None
        imp_lag = (today - imported).days if imported else None
        if lag is None:
            level, mark = "unknown", "⚪"
        elif lag <= FRESH_MAX:
            level, mark = "fresh", "🟢"
        elif lag <= WARN_MAX:
            level, mark = "warn", "🟡"
        else:
            level, mark = "stale", "🔴"
        note = ""
        if isinstance(manual.get(key), dict):
            note = str(manual[key].get("source") or "")
        rows.append({
            "key": key,
            "label": label,
            "as_of": as_of.isoformat() if as_of else None,
            "imported_at": imported.isoformat() if imported else None,
            "lag_days": lag,
            "import_lag_days": imp_lag,
            "level": level,
            "mark": mark,
            "source": note or field,
            "field": field,
        })
    known = [r for r in rows if r["as_of"]]
    base = min(known, key=lambda r: r["as_of"]) if known else None
    return {
        "today": today.isoformat(),
        "rows": rows,
        "base_as_of": base["as_of"] if base else None,
        "base_label": base["label"] if base else None,
        "base_lag_days": base["lag_days"] if base else None,
        "stale_count": sum(1 for r in rows if r["level"] == "stale"),
        "warn_count": sum(1 for r in rows if r["level"] == "warn"),
        "unknown_count": sum(1 for r in rows if r["level"] == "unknown"),
    }


def render_text(res: dict) -> str:
    lines = [f"資料新鮮度（今日 {res['today']}）"]
    for r in res["rows"]:
        lag = f"{r['lag_days']} 天" if r["lag_days"] is not None else "無資料"
        imp = f"｜匯入 {r['imported_at']}（{r['import_lag_days']} 天前）" if r.get("imported_at") else ""
        lines.append(f"  {r['mark']} {r['label']:<6} {r['as_of'] or '待補':<12} 落後 {lag}{imp}")
    lines.append(f"→ 總資產可信基準日：{res['base_as_of'] or '—'}"
                 f"（最舊來源：{res['base_label'] or '—'}，落後 {res['base_lag_days']} 天）")
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description="資料新鮮度檢查")
    ap.add_argument("--json", action="store_true", help="輸出 JSON")
    ap.add_argument("--exit-code", action="store_true", help="有 stale 來源時 rc=1")
    a = ap.parse_args()

    snap = json.loads(SNAP.read_text(encoding="utf-8"))
    res = compute(snap)
    print(json.dumps(res, ensure_ascii=False, indent=1) if a.json else render_text(res))
    if a.exit_code and res["stale_count"]:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
