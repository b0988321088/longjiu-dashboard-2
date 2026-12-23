#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""check_debt_card_consistency.py — 日報債務小卡數字同源校驗（2026-12-23 D 項）

校驗：卡片顯示的 本金／利息／月付／總負債 必須等於 snapshot 現場計算值。
不一致 → exit 1（並列出差異）。可在 07:00 日報產出後自動跑。
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent


def _nums_in(html: str) -> set[str]:
    return set(re.findall(r"\d{1,3}(?:,\d{3})+", html))


def main() -> int:
    try:
        from scripts.components.debt_principal_interest_card import render
    except Exception as e:
        print(f"❌ 無法載入 debt_principal_interest_card：{e}")
        return 1
    snap = json.loads((BASE / "snapshot.json").read_text(encoding="utf-8"))
    split = (snap.get("debt_service_split") or {}).get("合計") or {}
    tl = snap.get("total_liabilities")
    html = render(theme="light", snap=snap)
    if not html:
        print("❌ 債務小卡渲染為空")
        return 1
    nums = _nums_in(html)
    checks = [
        ("本金", split.get("本金")),
        ("利息", split.get("利息")),
        ("月付", split.get("月付")),
        ("總負債", tl),
    ]
    fails = []
    for name, v in checks:
        if v is None:
            fails.append(f"{name}：snapshot 缺值")
            continue
        s = f"{float(v):,.0f}"
        if s not in nums:
            fails.append(f"{name} {s} 不在卡片數字中")
    # 加總自洽
    try:
        if abs(float(split.get("本金") or 0) + float(split.get("利息") or 0) - float(split.get("月付") or 0)) > 1:
            fails.append("本金＋利息 ≠ 月付（snapshot 內部不自洽）")
    except Exception:
        fails.append("加總檢查失敗")
    print(f"債務小卡同源校驗：檢查 4 值｜FAIL {len(fails)}")
    for f in fails:
        print("  ❌", f)
    if not fails:
        print("✅ PASS（39,085／65,683／104,768／總負債 與 snapshot 同源）")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
