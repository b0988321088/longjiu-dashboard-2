#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""reval_after_drop.py — 回檔後實際持倉重估（2026-12-07 一次性）

背景：2026-12-04（五）美股半導體重挫（SOX -6.40%、Nasdaq -2.37%、S&P -1.47%）、
      台股加權 -2.57%。使用者 2026-12-06 核准：收盤後跑一次「真值重估」，
      看跌完後的桶位／科技集中度實際變化，而不是用 beta 估算。

做什麼（單一寫入者鏈，不自己算數字）：
  1. apply_securities_close.py → 台股官方收盤（TWSE/TPEx）寫真值→鏡像→六別名
  2. build_penetration_report.py → update_all.calc_penetration 重算穿透
  3. build_dashboard.py → 儀表板重生
  4. 前後對照：總資產／美股桶／台股桶／科技％／防守％

用法：
  python reval_after_drop.py --dry-run   # 只印前值與計畫，不寫檔
  python reval_after_drop.py             # 實際重估
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
SNAP = BASE / "snapshot.json"
KEYS = ["台股市值型成長", "美股市值型成長", "美股市值型成長_科技",
        "美股市值型成長_非科技", "防守型配息", "債券", "現金/安全網"]


def read_state() -> dict:
    snap = json.loads(SNAP.read_text(encoding="utf-8"))
    pen = snap.get("penetration") or {}
    return {
        "總資產": snap.get("total_assets"),
        "更新日": pen.get("updated_at"),
        "pen_pct": {k: (pen.get("actual_pct") or {}).get(k) for k in KEYS},
        "pen_twd": {k: (pen.get("actual_twd") or {}).get(k) for k in KEYS},
        "證券市值": (snap.get("securities") or {}).get("total_market_value"),
    }


def run(cmd: list[str]) -> int:
    print(f"\n$ {' '.join(cmd)}")
    p = subprocess.run(cmd, cwd=str(BASE), capture_output=True, text=True)
    tail = [ln for ln in (p.stdout or "").strip().splitlines() if ln.strip()][-4:]
    for ln in tail:
        print("   ", ln)
    if p.returncode != 0:
        err = (p.stderr or p.stdout or "").strip().splitlines()[-3:]
        print("    ❌ rc=%s %s" % (p.returncode, " / ".join(err)))
    return p.returncode


def diff(name: str, before: dict, after: dict) -> None:
    print(f"\n=== {name} ===")
    for k in KEYS:
        b, a = before["pen_twd"].get(k), after["pen_twd"].get(k)
        bp, ap = before["pen_pct"].get(k), after["pen_pct"].get(k)
        if b is None or a is None:
            continue
        print(f"  {k:18s} {b:>12,.0f} → {a:>12,.0f}  ({(a - b):>+10,.0f})"
              f"  {bp}% → {ap}%")
    ta_b, ta_a = before["總資產"], after["總資產"]
    if ta_b and ta_a:
        print(f"  {'總資產':18s} {ta_b:>12,.0f} → {ta_a:>12,.0f}  ({ta_a - ta_b:>+10,.0f}"
              f"／{(ta_a - ta_b) / ta_b * 100:+.2f}%)")


def main() -> int:
    dry = "--dry-run" in sys.argv
    before = read_state()
    print("【重估前】總資產 %s｜穿透更新日 %s｜證券市值 %s"
          % (f"{before['總資產']:,}" if before["總資產"] else "?", before["更新日"],
             f"{before['證券市值']:,}" if before["證券市值"] else "?"))
    for k in KEYS:
        print(f"   {k:18s} {before['pen_pct'].get(k)}%  ({before['pen_twd'].get(k):,})"
              if before["pen_twd"].get(k) is not None else f"   {k:18s} —")
    if dry:
        print("\n[dry-run] 將依序執行：apply_securities_close.py → build_penetration_report.py → build_dashboard.py")
        return 0

    steps = [["python", "apply_securities_close.py"],
             ["python", "build_penetration_report.py"],
             ["python", "build_dashboard.py"]]
    for cmd in steps:
        rc = run(cmd)
        if rc != 0:
            print(f"\n❌ 重估中止：{cmd[1]} rc={rc}（不帶舊值繼續，避免半套）")
            return rc

    after = read_state()
    diff("回檔後重估（真值）", before, after)
    tech = after["pen_pct"].get("美股市值型成長_科技")
    print("\n結論：科技曝險 %s%%（目標 15）／美股 %s%%（目標 35）／防守 %s%%（目標 40）"
          % (tech, after["pen_pct"].get("美股市值型成長"), after["pen_pct"].get("防守型配息")))
    print("（口徑：calc_penetration 自動校準；本腳本不改任何數字，只依序執行單一寫入者）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
