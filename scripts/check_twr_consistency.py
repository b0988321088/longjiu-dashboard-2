#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""check_twr_consistency.py — 本月 TWR 單一口徑閘門

用途：日報「本月累積報酬率」與績效頁 performance_monthly.html 的 TWR（本月）
      必須是同一個數、同一個估值日。任一不一致 → FAIL（exit 1）。

背景（2026-12-02）：線上曾同時出現日報 +0.01% 與績效頁 +0.115%，
根因有兩個，本閘門兩個都擋：
  ① 兩邊各自推導估值日 → db 落後／跨月時 TWR 起訖日不同（已於
     monthly_risk_watch.assess 改走 pc.latest_asof＋同一 monthly_history 入口修正）。
  ② 頁面產生時點不同 → 資料在兩次產出之間被修正，舊頁不會自己更新（stale）。

檢查項：
  A. 來源重算：monthly_risk_watch.assess() 的 ret_pct ＝ canonical TWR（±0.005pp 四捨五入）
  B. 績效頁：嵌入 JSON 的本月 twr／asof 與 canonical 一致（asof 不同 → STALE）
  C. 日報：本月累積報酬率 ＝ canonical（±0.005pp）；日報日期 ≠ snapshot.date → STALE

用法：
  python scripts/check_twr_consistency.py            # 檢查現有產物
  python scripts/check_twr_consistency.py --json
  python scripts/check_twr_consistency.py --perf-html path.html --daily-html path.html
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sqlite3
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))
TOL_PP = 0.005          # 百分比點：2dp/3dp 顯示四捨五入的容差


def _load_perf_core(html: str) -> dict | None:
    """取出績效頁嵌的 core 原始輸出（{"months": [...]}）。"""
    idx = 0
    dec = json.JSONDecoder()
    while True:
        i = html.find('{"months"', idx)
        if i < 0:
            return None
        try:
            obj, _ = dec.raw_decode(html[i:])
        except json.JSONDecodeError:
            idx = i + 1
            continue
        if isinstance(obj, dict) and obj.get("months"):
            return obj
        idx = i + 1


def _daily_card_pct(html: str) -> float | None:
    m = re.search(r"本月累積報酬率</th><td><b[^>]*>\s*([+-]?\d+(?:\.\d+)?)%", html)
    return float(m.group(1)) if m else None


def _canonical() -> dict:
    """唯一真值：與 build_performance_monthly.py 完全同一步驟。"""
    import performance_core as pc

    snap = json.loads((BASE / "snapshot.json").read_text(encoding="utf-8"))
    adjust = json.loads((BASE / "investment_performance_adjust.json").read_text(encoding="utf-8"))
    db = sqlite3.connect(str(BASE / "dragon_assets.db"))
    try:
        asof = (pc.latest_asof(snap, db) or {}).get("asof")
        today = dt.date.fromisoformat(asof) if asof else dt.date.today()
        ym = today.strftime("%Y-%m")
        mks = sorted(k for k in adjust if len(k) == 7 and k[4] == "-")
        if ym not in mks:
            mks.append(ym)
        hist = pc.monthly_history(mks, snap=snap, adjust_all=adjust, db=db,
                                  today=today, asof=asof)
        row = next((r for r in hist.get("months", []) if r.get("month") == ym), None)
        twr = ((row or {}).get("twr") or {})
        return {
            "ym": ym,
            "asof": (row or {}).get("asof") or asof,
            "twr": twr.get("twr"),
            "twr_pct": round(twr["twr"] * 100, 6) if twr.get("twr") is not None else None,
            "days": (row or {}).get("days"),
            "snap_date": snap.get("date"),
        }
    finally:
        db.close()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--perf-html", default=str(BASE / "performance_monthly.html"))
    ap.add_argument("--daily-html", default=None,
                    help="預設抓 daily_report_v2_<snapshot.date>.html")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    canon = _canonical()
    checks: list[dict] = []

    def add(cid: str, status: str, detail: str) -> None:
        checks.append({"id": cid, "status": status, "detail": detail})

    # A. 來源重算（日報卡走 monthly_risk_watch）
    try:
        import monthly_risk_watch as mrw
        snap = json.loads((BASE / "snapshot.json").read_text(encoding="utf-8"))
        a = mrw.assess(snap)
        if a.get("ret_pct") is None or canon["twr_pct"] is None:
            add("A_SOURCE", "FAIL", f"無法比較（assess={a.get('ret_pct')}／canonical={canon['twr_pct']}）")
        elif abs(a["ret_pct"] - canon["twr_pct"]) > TOL_PP:
            add("A_SOURCE", "FAIL",
                f"日報來源 {a['ret_pct']:+.2f}% ≠ 績效頁口徑 {canon['twr_pct']:+.4f}%（ym {a.get('ym')}／{canon['ym']}）")
        elif (a.get("ym") != canon["ym"]) or (str(a.get("asof") or "")[:10] != str(canon["asof"])[:10]):
            add("A_SOURCE", "FAIL",
                f"估值日/月份不同步：日報 ym={a.get('ym')} asof={a.get('asof')}；績效頁 ym={canon['ym']} asof={canon['asof']}")
        else:
            add("A_SOURCE", "PASS",
                f"{canon['ym']} TWR {a['ret_pct']:+.2f}%（asof {canon['asof']}、{canon['days']} 個估值日）")
    except Exception as e:                   # noqa: BLE001
        add("A_SOURCE", "FAIL", f"assess 失敗（{type(e).__name__}: {e}）")

    # B. 績效頁
    php = Path(args.perf_html)
    if not php.exists():
        add("B_PERF_PAGE", "SKIP", f"{php.name} 不存在")
    else:
        core = _load_perf_core(php.read_text(encoding="utf-8"))
        if not core:
            add("B_PERF_PAGE", "FAIL", "找不到嵌入的 core JSON")
        else:
            row = next((r for r in core.get("months", []) if r.get("month") == canon["ym"]), None)
            if row is None:
                add("B_PERF_PAGE", "FAIL", f"{php.name} 無 {canon['ym']} 月份")
            else:
                ptwr = ((row.get("twr") or {}).get("twr"))
                pdate = str(row.get("asof") or "")[:10]
                if ptwr is None:
                    add("B_PERF_PAGE", "FAIL", f"{php.name} {canon['ym']} 無 TWR")
                elif abs(ptwr * 100 - canon["twr_pct"]) > TOL_PP:
                    add("B_PERF_PAGE", "FAIL",
                        f"{php.name} TWR {ptwr*100:+.4f}% ≠ 現算 {canon['twr_pct']:+.4f}%（頁面過期，需重跑 build_performance_monthly）")
                elif pdate and pdate != str(canon["asof"])[:10]:
                    add("B_PERF_PAGE", "FAIL",
                        f"{php.name} 估值日 {pdate} ≠ 最新 {canon['asof']}（頁面過期）")
                else:
                    add("B_PERF_PAGE", "PASS", f"{ptwr*100:+.4f}%（asof {pdate or '—'}）")

    # C. 日報
    dhp = Path(args.daily_html) if args.daily_html else (
        BASE / f"daily_report_v2_{canon['snap_date']}.html")
    if not dhp.exists():
        add("C_DAILY_PAGE", "SKIP", f"{dhp.name} 不存在")
    else:
        val = _daily_card_pct(dhp.read_text(encoding="utf-8"))
        if val is None:
            add("C_DAILY_PAGE", "FAIL", f"{dhp.name} 找不到「本月累積報酬率」")
        elif canon["twr_pct"] is None:
            add("C_DAILY_PAGE", "FAIL", "canonical TWR 不可用")
        elif abs(val - canon["twr_pct"]) > TOL_PP:
            add("C_DAILY_PAGE", "FAIL",
                f"{dhp.name} {val:+.2f}% ≠ 現算 {canon['twr_pct']:+.4f}%（頁面過期或口徑分歧）")
        else:
            add("C_DAILY_PAGE", "PASS", f"{val:+.2f}%")

    fails = [c for c in checks if c["status"] == "FAIL"]
    out = {"result": "FAIL" if fails else "PASS", "canonical": canon, "checks": checks}
    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=1))
    else:
        _c = "—" if canon["twr_pct"] is None else f"{canon['twr_pct']:+.4f}%"
        print(f"本月 TWR 一致性閘門（{canon['ym']}｜asof {canon['asof']}｜canonical {_c}）")
        for c in checks:
            icon = {"PASS": "✅", "FAIL": "❌", "SKIP": "⏭"}[c["status"]]
            print(f"  {icon} {c['id']}: {c['detail']}")
        print("結果：" + ("PASS 全部同一個數" if not fails else f"FAIL（{len(fails)} 項）"))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
