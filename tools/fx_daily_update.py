#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""fx_daily_update.py — 每日匯率更新（USD/TWD、JPY/TWD）＋新鮮度閘門

為什麼要這支（2026-12-21 使用者裁決「外幣要更新最新匯率、列入管控監控、每日更新」）：
    snapshot.fx_rates 與 policy_nav_basis 的匯率是「某一次平台截圖反推」的手動值
    （usd_to_twd 32.9325 停在 12/04、jpy_to_twd 0.203301 停在 12/04、
      保單 basis fx 32.877 停在 11/16），之後沒有任何腳本會更新它。
    外幣部位（USD 基金／保單＋JPY 基金）佔投資部位近半，匯率是估值的乘數，
    停住就等於用舊匯率算今天的身價，而且報表上看不出來是舊的。

設計：
    · 資料源 Yahoo chart API TWD=X／JPY=X（與 usd_fx_monitor.py 同源，方法已驗證）
    · 本檔＝snapshot.fx_rates 的唯一寫入者（usd_to_twd／jpy_to_twd／as_of／source）
      JPY→TWD 由 USD/TWD ÷ USD/JPY 交叉算出（Yahoo 無直接 TWDJPY=X 日線）
    · 抓不到 → 保留舊值不動，只印警告；若舊值已過期（as_of 落後 > MAX_LAG_DAYS）
      才回 rc=1（fail-closed 放在「資料過期」而不是「網路失敗」，避免一次抓不到就擋整條產線）
    · --check：唯讀閘門（sync_all 尾端複驗／手動查）

用法：
    python tools/fx_daily_update.py            # 抓取＋寫入（cron／sync_all）
    python tools/fx_daily_update.py --check    # 唯讀檢查（過期 rc=1）
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from datetime import date, datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
SNAP = BASE / "snapshot.json"
OUT = BASE / "data" / "fx_daily.json"
BACKUP = BASE / ".backup"

sys.path.insert(0, str(BASE / "tools"))
from json_guard import safe_json_write  # noqa: E402

YAHOO_TWD = "https://query1.finance.yahoo.com/v8/finance/chart/TWD=X?range=1mo&interval=1d"
YAHOO_JPY = "https://query1.finance.yahoo.com/v8/finance/chart/JPY=X?range=1mo&interval=1d"
MAX_LAG_DAYS = 5   # 週末＋連假緩衝：週一看到週五收盤仍算 fresh（3 天）
SOURCE = "Yahoo chart API TWD=X／JPY=X（日線收盤）"


def fetch_series(url: str) -> list[tuple[str, float]]:
    """回傳 [(YYYY-MM-DD, close), ...] 由舊到新；失敗回 []。"""
    try:
        r = subprocess.run(["curl", "-s", "--max-time", "20", "-H", "User-Agent: Mozilla/5.0", url],
                           capture_output=True, text=True, timeout=30)
        raw = r.stdout if r.returncode == 0 else ""
    except Exception:
        raw = ""
    if not raw:
        return []
    try:
        d = json.loads(raw)["chart"]["result"][0]
        ts = d["timestamp"]
        close = d["indicators"]["quote"][0]["close"]
    except Exception:
        return []
    out = []
    for t, v in zip(ts, close):
        if v is None:
            continue
        out.append((datetime.utcfromtimestamp(t).strftime("%Y-%m-%d"), float(v)))
    return out


def lag_days(as_of: str | None, today: date | None = None) -> int | None:
    if not as_of:
        return None
    try:
        d0 = datetime.strptime(str(as_of)[:10], "%Y-%m-%d").date()
    except ValueError:
        return None
    return ((today or date.today()) - d0).days


def check(snap: dict) -> tuple[bool, int | None, str]:
    fx = snap.get("fx_rates") or {}
    as_of = fx.get("as_of")
    lag = lag_days(as_of)
    if not fx.get("usd_to_twd") or not fx.get("jpy_to_twd"):
        return False, lag, "fx_rates 缺 usd_to_twd／jpy_to_twd"
    if lag is None:
        return False, None, "fx_rates.as_of 缺失（無法判定新鮮度）"
    if lag > MAX_LAG_DAYS:
        return False, lag, f"匯率 as_of {as_of} 落後 {lag} 天（> {MAX_LAG_DAYS} 天）"
    return True, lag, f"匯率 as_of {as_of} 落後 {lag} 天（≤ {MAX_LAG_DAYS} 天）"


def main() -> int:
    ap = argparse.ArgumentParser(description="每日匯率更新（USD/TWD、JPY/TWD）")
    ap.add_argument("--check", action="store_true", help="唯讀閘門：只看 snapshot 的 as_of 是否過期")
    ap.add_argument("--quiet", action="store_true", help="cron 用：無事完全靜默")
    a = ap.parse_args()

    snap = json.loads(SNAP.read_text(encoding="utf-8"))

    if a.check:
        ok, _lag, msg = check(snap)
        if not ok:
            print(f"❌ 匯率新鮮度閘門 FAIL：{msg}")
            return 1
        if not a.quiet:
            print(f"✅ 匯率新鮮度 {msg}")
        return 0

    s_twd = fetch_series(YAHOO_TWD)
    s_jpy = fetch_series(YAHOO_JPY)

    if not s_twd or not s_jpy:
        ok, lag, msg = check(snap)
        print(f"⚠️ 匯率抓取失敗（TWD={'ok' if s_twd else 'fail'}／JPY={'ok' if s_jpy else 'fail'}），保留舊值")
        if not ok:
            print(f"❌ 且舊值已過期：{msg}")
            return 1
        print(f"   {msg} → 不擋產線")
        return 0

    d_usd, usd_twd = s_twd[-1]
    d_jpy, usd_jpy = s_jpy[-1]
    as_of = min(d_usd, d_jpy)          # 取兩者較舊的日期，不冒充同日
    jpy_to_twd = usd_twd / usd_jpy if usd_jpy else None
    prev_usd = s_twd[-2][1] if len(s_twd) > 1 else None
    chg_1d = round((usd_twd / prev_usd - 1) * 100, 2) if prev_usd else None

    rec = {
        "as_of": as_of,
        "usd_twd": round(usd_twd, 4),
        "usd_jpy": round(usd_jpy, 4),
        "jpy_to_twd": round(jpy_to_twd, 6) if jpy_to_twd else None,
        "prev_close_usd_twd": round(prev_usd, 4) if prev_usd else None,
        "chg_1d_pct": chg_1d,
        "source": SOURCE,
        "fetched_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "fx_date_usd": d_usd,
        "fx_date_jpy": d_jpy,
    }
    safe_json_write(OUT, rec)

    fx = snap.get("fx_rates") or {}
    before = (fx.get("usd_to_twd"), fx.get("jpy_to_twd"), fx.get("as_of"))
    fx["usd_to_twd"] = rec["usd_twd"]
    fx["jpy_to_twd"] = rec["jpy_to_twd"]
    fx["as_of"] = as_of
    fx["source"] = SOURCE
    fx["note"] = f"{as_of} 每日自動更新（tools/fx_daily_update.py；USD/TWD 與 usd_fx_monitor 同源）"
    snap["fx_rates"] = fx

    BACKUP.mkdir(exist_ok=True)
    shutil.copy2(SNAP, BACKUP / f"snapshot_before_fx_{date.today().isoformat()}.json")
    safe_json_write(SNAP, snap)

    if not a.quiet:
        print(f"✅ 匯率更新 {as_of}：USD/TWD {rec['usd_twd']}（前 {before[0]}）｜"
              f"JPY→TWD {rec['jpy_to_twd']}（前 {before[1]}）｜USD/JPY {rec['usd_jpy']}")
        print(f"   單日變動 {chg_1d:+.2f}%｜來源 {SOURCE}｜輸出 {OUT.relative_to(BASE)}")
    ok, lag, msg = check(snap)
    if not ok:
        print(f"❌ 更新後仍過期：{msg}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
