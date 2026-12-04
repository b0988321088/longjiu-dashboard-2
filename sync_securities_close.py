#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""sync_securities_close.py — 【已退役】台股收盤價覆蓋（委派給 apply_securities_close.py）

為什麼退役（2026-12-04 P1 事故）：
    本腳本原本自己抓 Yahoo 價、只寫 snapshot.securities.holdings（別名鏡像），
    卻不寫真值頂層 holdings、不改逐檔 price_date/price_source、也不蓋匯入日。
    後果（2026-12-04 實例）：
      · 鏡像 2,545,730（12/04 Yahoo）vs 真值 2,601,850（12/03 截圖）→ 閘門 ②③④⑤⑥ 全紅
      · 00878 29.27／00981A 23.15 不是官方收盤（官方 29.26／23.13）→ 多算 310 元
      · source_import_dates 停在 12/03 → check_dashboard_sync 判「匯入日 < as-of」紅燈
    apply_securities_close.py 才是單一寫入者：真值 → 鏡像 → 六別名 → total_assets、
    TWSE/TPEx 官方收盤優先（Yahoo 僅備援）、逐檔 price_date、匯入日。

用法（參數與退役前相容）：
    python sync_securities_close.py --dry-run   → 轉呼 apply_securities_close.py --dry-run
    python sync_securities_close.py             → 轉呼 apply_securities_close.py
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent


def main() -> int:
    cmd = [sys.executable, str(BASE / "apply_securities_close.py")]
    if "--dry-run" in sys.argv:
        cmd.append("--dry-run")
    print("ℹ️ sync_securities_close.py 已退役 → 委派 apply_securities_close.py（單一寫入者）")
    print(f"→ {' '.join(cmd)}")
    return subprocess.run(cmd, cwd=str(BASE)).returncode


if __name__ == "__main__":
    sys.exit(main())
