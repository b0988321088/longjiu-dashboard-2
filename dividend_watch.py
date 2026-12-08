# -*- coding: utf-8 -*-
"""ETF 配息公告監控（0056／00878／00919）。

來源：Yahoo Finance chart API events=div（官方除息日＋每單位金額，除息當日即出現）
比對：data/dividend_per_share.json 的 etfs.*.events
行為：
  1. 新除息日（近 120 天內）→ 新增 event，發放日以該檔歷史「除息→發放」天數推估
  2. 既有 estimated=true 且抓到實際金額 → 改 estimated=false
  3. 有變更 → 寫回 JSON、重產儀表板、print 摘要（cron 有輸出才推播）
  4. 無變更 → 完全靜默（exit 0、無 stdout）
"""
import json
import subprocess
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import requests

BASE = Path(__file__).resolve().parent
CFG = BASE / "data" / "dividend_per_share.json"
UA = {"User-Agent": "Mozilla/5.0"}
WINDOW_DAYS = 120
DEFAULT_LAG = 25


def yahoo_divs(symbol):
    url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
           "?range=2y&interval=1d&events=div")
    r = requests.get(url, headers=UA, timeout=25)
    r.raise_for_status()
    res = (r.json().get("chart") or {}).get("result") or []
    if not res:
        return []
    ev = ((res[0].get("events") or {}).get("dividends") or {})
    out = [(datetime.utcfromtimestamp(int(v["date"])).date(), round(float(v["amount"]), 4))
           for v in ev.values()]
    return sorted(out)


def pay_lag(meta):
    lags = []
    for e in meta.get("events") or []:
        if e.get("estimated_pay"):
            continue
        try:
            ex = date.fromisoformat(str(e["ex_date"]))
            pay = date.fromisoformat(str(e["pay_date"]))
            lags.append((pay - ex).days)
        except Exception:
            continue
    return max(1, round(sum(lags) / len(lags))) if lags else DEFAULT_LAG


def main():
    cfg = json.loads(CFG.read_text(encoding="utf-8"))
    today = date.today()
    floor = today - timedelta(days=WINDOW_DAYS)
    changes = []
    for code, meta in (cfg.get("etfs") or {}).items():
        try:
            divs = yahoo_divs(f"{code}.TW")
        except Exception as e:
            print(f"[WARN] {code} 取用失敗：{type(e).__name__}: {e}", file=sys.stderr)
            continue
        events = meta.setdefault("events", [])
        known = {str(e.get("ex_date")): e for e in events}
        lag = pay_lag(meta)
        for ex, amt in divs:
            if ex < floor:
                continue
            key = ex.isoformat()
            cur = known.get(key)
            if cur is None:
                est_pay = ex + timedelta(days=lag)
                events.append({"ex_date": key, "pay_date": est_pay.isoformat(), "per_share": amt,
                               "estimated": False, "estimated_pay": True})
                changes.append(f"{code} 新增除息 {key}｜每股 {amt}（發放日 {est_pay} 推估）")
            else:
                old = float(cur.get("per_share") or 0)
                if abs(old - amt) > 1e-9:
                    cur["per_share"] = amt
                    cur["estimated"] = False
                    changes.append(f"{code} {key} 金額更新：{old} → {amt}")
        events.sort(key=lambda e: str(e.get("ex_date")))
    if not changes:
        return 0
    cfg["as_of"] = today.isoformat()
    CFG.write_text(json.dumps(cfg, ensure_ascii=False, indent=1), encoding="utf-8")
    print("📢 ETF 配息公告更新")
    for c in changes:
        print("  ·", c)
    try:
        subprocess.run([sys.executable, "build_dashboard.py"], cwd=str(BASE),
                       capture_output=True, timeout=300)
        print("  → 儀表板已重產")
    except Exception as e:
        print(f"  ⚠️ 儀表板重產失敗：{type(e).__name__}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
