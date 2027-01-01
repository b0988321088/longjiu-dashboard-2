#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""check_twr_consistency.py — 本月 TWR 單一口徑閘門／顧問式檢查

用途：日報「本月累積報酬率」與績效頁 performance_monthly.html 的 TWR（本月）
      必須是同一個數、同一個估值日。

2026-12-02 使用者裁決（Advisory Mode）：
  本檢查在 sync_all 走**顧問式**（`--advisory`）：WARN 只回報＋留紀錄，不阻斷產線。
  只有 P0（核心真值讀不到／計算無法執行）才 exit 3，由呼叫端中斷。
  正式發布閘門（要硬擋）時不要加 --advisory（WARN → exit 1）。

三級判定：
  PASS：來源重算、日報卡、績效頁三處同值且 asof 一致。
  WARN：數值差 >0.005pp、頁面過期、估值日不同、或該抓的欄位抓不到
        → advisory 模式 exit 0（記錄＋告警）；strict 模式 exit 1。
  P0  ：snapshot／db 讀不到、monthly_history 例外（計算無法執行）
        → 兩種模式都 exit 3。

檢查項：
  A_SOURCE     monthly_risk_watch.assess() 的 ret_pct ＝ canonical（±0.005pp）且同 ym／asof
  B_PERF_PAGE  績效頁嵌入 JSON 的本月 twr／asof 與 canonical 一致（不同 → 頁面過期）
  C_DAILY_PAGE 日報「本月累積報酬率」＝ canonical（±0.005pp）

用法：
  python scripts/check_twr_consistency.py --advisory     # sync_all 用（不阻斷）
  python scripts/check_twr_consistency.py                # 發布前硬擋
  python scripts/check_twr_consistency.py --json --no-record
  python scripts/check_twr_consistency.py --perf-html <舊頁.html>   # 回歸測試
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
P0_RC = 3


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
    import monthend_truth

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
                                  today=today, asof=asof, monthend=monthend_truth.load())
        row = next((r for r in hist.get("months", []) if r.get("month") == ym), None)
        twr = ((row or {}).get("twr") or {})
        return {
            "ym": ym,
            "asof": (row or {}).get("asof") or asof,
            "twr": twr.get("twr"),
            "twr_pct": round(twr["twr"] * 100, 6) if twr.get("twr") is not None else None,
            "twr_reliable": bool(twr.get("reliable")),
            "days": (row or {}).get("days"),
            "snap_date": snap.get("date"),
        }
    finally:
        db.close()


def _write_record(payload: dict, record_dir: Path | None) -> list[str]:
    if record_dir is None:
        return []
    record_dir.mkdir(parents=True, exist_ok=True)
    txt = json.dumps(payload, ensure_ascii=False, indent=1) + "\n"
    paths = [record_dir / "twr_consistency_latest.json",
             record_dir / f"twr_consistency_{payload['date']}.json"]
    for p in paths:
        p.write_text(txt, encoding="utf-8")
    return [str(p) for p in paths]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--perf-html", default=str(BASE / "performance_monthly.html"))
    ap.add_argument("--daily-html", default=None,
                    help="預設抓 daily_report_v2_<snapshot.date>.html")
    ap.add_argument("--advisory", action="store_true",
                    help="顧問式：WARN 只記錄不阻斷（exit 0）；P0 仍 exit 3")
    ap.add_argument("--record-dir", default=str(BASE / "data"),
                    help="診斷紀錄輸出目錄（預設 data/）")
    ap.add_argument("--no-record", action="store_true")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    checks: list[dict] = []
    values: dict = {}
    p0_reason = ""

    def add(cid: str, status: str, detail: str) -> None:
        checks.append({"id": cid, "status": status, "detail": detail})

    try:
        canon = _canonical()
    except Exception as e:                      # noqa: BLE001
        canon = {}
        p0_reason = f"核心真值無法計算（{type(e).__name__}: {e}）"
        add("A_SOURCE", "P0", p0_reason)

    # 2027-01-01 修：月初估值日 <2 → TWR 數學上未形成（performance_core 明示「有效估值點不足 2 點」），
    #   原本三項檢查全判 FAIL → 每月 1 號必然 WARN（雜訊，非真分歧）。改判 SKIP、result=NA。
    _early = (not p0_reason) and canon.get("twr_pct") is None and (canon.get("days") or 0) < 2
    if _early:
        _d = canon.get("days")
        for cid in ("A_SOURCE", "B_PERF_PAGE", "C_DAILY_PAGE"):
            add(cid, "SKIP", f"月初估值日 {_d} 天（<2）→ TWR 尚未形成，不判定（非故障）")
    elif not p0_reason:
        # A. 來源重算（日報卡走 monthly_risk_watch）
        try:
            import monthly_risk_watch as mrw
            snap = json.loads((BASE / "snapshot.json").read_text(encoding="utf-8"))
            a = mrw.assess(snap)
            values["source"] = {"ret_pct": a.get("ret_pct"), "ym": a.get("ym"),
                                "asof": a.get("asof"), "quality": a.get("quality")}
            if (canon.get("twr_pct") is None) or (a.get("ret_pct") is None):
                add("A_SOURCE", "FAIL",
                    f"TWR 不可比（assess={a.get('ret_pct')}／canonical={canon.get('twr_pct')}）")
            elif abs(a["ret_pct"] - canon["twr_pct"]) > TOL_PP:
                add("A_SOURCE", "FAIL",
                    f"日報來源 {a['ret_pct']:+.2f}% ≠ canonical {canon['twr_pct']:+.4f}%")
            elif (a.get("ym") != canon["ym"]) or (str(a.get("asof") or "")[:10] != str(canon["asof"])[:10]):
                add("A_SOURCE", "FAIL",
                    f"估值日不同步：日報 ym={a.get('ym')} asof={a.get('asof')}；"
                    f"canonical ym={canon['ym']} asof={canon['asof']}")
            else:
                add("A_SOURCE", "PASS",
                    f"{canon['ym']} TWR {a['ret_pct']:+.2f}%（asof {canon['asof']}、"
                    f"{canon.get('days')} 個估值日）")
        except Exception as e:                  # noqa: BLE001
            add("A_SOURCE", "FAIL", f"assess 失敗（{type(e).__name__}: {e}）")

        # B. 績效頁
        php = Path(args.perf_html)
        if not php.exists():
            add("B_PERF_PAGE", "SKIP", f"{php.name} 不存在")
        else:
            core = _load_perf_core(php.read_text(encoding="utf-8"))
            row = None
            if core:
                row = next((r for r in core.get("months", []) if r.get("month") == canon["ym"]), None)
            if not core:
                add("B_PERF_PAGE", "FAIL", "找不到嵌入的 core JSON")
            elif row is None:
                add("B_PERF_PAGE", "FAIL", f"{php.name} 無 {canon['ym']} 月份")
            else:
                ptwr = ((row.get("twr") or {}).get("twr"))
                pdate = str(row.get("asof") or "")[:10]
                values["perf_page"] = {"file": php.name, "twr_pct":
                                       round(ptwr * 100, 6) if ptwr is not None else None,
                                       "asof": pdate or None}
                if ptwr is None:
                    add("B_PERF_PAGE", "FAIL", f"{php.name} {canon['ym']} 無 TWR")
                elif abs(ptwr * 100 - canon["twr_pct"]) > TOL_PP:
                    add("B_PERF_PAGE", "FAIL",
                        f"{php.name} TWR {ptwr*100:+.4f}% ≠ 現算 {canon['twr_pct']:+.4f}%"
                        f"（頁面過期，需重跑 build_performance_monthly）")
                elif pdate and pdate != str(canon["asof"])[:10]:
                    add("B_PERF_PAGE", "FAIL",
                        f"{php.name} 估值日 {pdate} ≠ 最新 {canon['asof']}（頁面過期）")
                else:
                    add("B_PERF_PAGE", "PASS", f"{ptwr*100:+.4f}%（asof {pdate or '—'}）")

        # C. 日報
        dhp = Path(args.daily_html) if args.daily_html else (
            BASE / f"daily_report_v2_{canon.get('snap_date')}.html")
        if not dhp.exists():
            add("C_DAILY_PAGE", "SKIP", f"{dhp.name} 不存在")
        else:
            val = _daily_card_pct(dhp.read_text(encoding="utf-8"))
            values["daily_page"] = {"file": dhp.name, "ret_pct": val}
            if val is None:
                add("C_DAILY_PAGE", "FAIL", f"{dhp.name} 找不到「本月累積報酬率」")
            elif canon.get("twr_pct") is None:
                add("C_DAILY_PAGE", "FAIL", "canonical TWR 不可用")
            elif abs(val - canon["twr_pct"]) > TOL_PP:
                add("C_DAILY_PAGE", "FAIL",
                    f"{dhp.name} {val:+.2f}% ≠ 現算 {canon['twr_pct']:+.4f}%（頁面過期或口徑分歧）")
            else:
                add("C_DAILY_PAGE", "PASS", f"{val:+.2f}%")

    fails = [c for c in checks if c["status"] == "FAIL"]
    if p0_reason:
        result = "P0"
    elif fails:
        result = "WARN"
    elif _early:
        result = "NA"
    else:
        result = "PASS"
    rc = P0_RC if p0_reason else (0 if (not fails or args.advisory) else 1)

    diff_pp = None
    if values.get("perf_page", {}).get("twr_pct") is not None and canon.get("twr_pct") is not None:
        diff_pp = round(values["perf_page"]["twr_pct"] - canon["twr_pct"], 6)

    payload = {
        "date": dt.date.today().isoformat(),
        "generated_at": dt.datetime.now().isoformat(timespec="seconds"),
        "mode": "advisory" if args.advisory else "strict",
        "result": result,
        "exit_code": rc,
        "reason": p0_reason,
        "canonical": canon,
        "values": values,
        "diff_pp": diff_pp,
        "checks": checks,
    }

    paths = [] if args.no_record else _write_record(payload, Path(args.record_dir))

    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=1))
    else:
        _c = "—" if canon.get("twr_pct") is None else f"{canon['twr_pct']:+.4f}%"
        mode_txt = "顧問式（WARN 不阻斷）" if args.advisory else "strict（WARN 即阻擋）"
        print(f"本月 TWR 一致性檢查｜{mode_txt}｜{canon.get('ym', '—')}｜"
              f"asof {canon.get('asof', '—')}｜canonical {_c}")
        for c in checks:
            icon = {"PASS": "✅", "FAIL": "⚠️", "SKIP": "⏭", "P0": "⛔"}[c["status"]]
            print(f"  {icon} {c['id']}: {c['detail']}")
        if diff_pp is not None:
            print(f"  差異：績效頁 − canonical = {diff_pp:+.4f}pp（容差 ±{TOL_PP}pp）")
        print(f"結果：{result}（exit {rc}）"
              + ("｜已寫診斷紀錄：" + "、".join(Path(p).name for p in paths) if paths else ""))
    return rc


if __name__ == "__main__":
    sys.exit(main())
