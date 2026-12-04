# -*- coding: utf-8 -*-
"""_fix_securities_1204_20261204.py — P1 修復（第二段）：證券今日損益與口徑註記

背景（2026-12-04 週五深度審查後追加）：
  check_dashboard_sync 判「證券部位：匯入日 2026-12-03 < as-of 2026-12-04」，
  追下去發現三層問題：
    ①鏡像／真值反向：securities.holdings 已是 12/04 收盤（2,545,730），
      但真值頂層 holdings 仍 12/03（2,601,850）→ check_securities_integrity ②③④⑤⑥ 全紅。
    ②鏡像內兩檔不是官方價：00878 29.27（官方 29.26）、00981A 23.15（官方 23.13），
      合計多算 310 元。
    ③匯入日沒蓋章：source_import_dates["證券部位"] 停在 12/03。
  ①②已由 apply_securities_close.py --date 2026-12-04 以 TWSE/TPEx 官方收盤重寫
  （真值→鏡像→別名→total_assets，2,545,730→2,545,420、總資產 26,112,695→26,112,385）；
  ③已由本日在 apply_securities_close.py 內補上寫入（單一寫入者）。

本段只補「今日損益」：原值 39,270（1.53%，註記對 11/30 收盤 2,564,480）與任何口徑都對不上。
以可驗算的 12/03 收盤基準重算：2,601,850（= 12/03 官方收盤 × 現有股數，即修復前頂層合計）
  → today_pnl = 2,545,420 − 2,601,850 = −56,430（−2.17%）。
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

BASE = Path(__file__).resolve().parent
SNAP = BASE / "snapshot.json"
PREV_CLOSE_TOTAL = 2_601_850   # 2026-12-03 官方收盤 × 現有股數（修復前頂層 holdings 合計）


def main() -> int:
    snap = json.loads(SNAP.read_text(encoding="utf-8"))
    shutil.copy2(SNAP, BASE / ".backup" / "snapshot_before_securities_todaypnl_20261204.json")
    sec = snap["securities"]
    total = float(sec["total_market_value"])
    delta = round(total - PREV_CLOSE_TOTAL)
    pct = round(delta / PREV_CLOSE_TOTAL * 100, 2)
    old = (sec.get("today_pnl"), sec.get("today_pnl_pct"), sec.get("today_pnl_note"))

    sec["today_pnl"] = float(delta)
    sec["today_pnl_pct"] = pct
    sec["today_pnl_note"] = f"vs 2026-12-03 收盤 {PREV_CLOSE_TOTAL:,}（官方收盤 × 現有股數）"
    sec["today_pnl_fix_20261204"] = (
        f"原值 {old[0]:,.0f}／{old[1]}%（註記 {old[2]}）無法驗算，"
        f"改以 12/03 官方收盤基準重算：{total:,.0f} − {PREV_CLOSE_TOTAL:,} = {delta:+,}（{pct}%）")
    snap["securities_today_pnl"] = float(delta)

    SNAP.write_text(json.dumps(snap, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"today_pnl {old[0]:,.0f}（{old[1]}%）→ {delta:+,}（{pct}%）｜基準 {PREV_CLOSE_TOTAL:,}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
