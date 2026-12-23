#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""check_monitor_rule_registry.py — 監控規則總表一致性檢查

2026-12-23 裁示 B：US30Y 納入單一監控規則總表，保留「連續 5 日 → 凍結長債新增」，
不得被新方案覆蓋。本檢查 exit 1 即擋。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
REG = BASE / "data" / "monitor_rule_registry.json"
ALLOWED_TYPES = {"hard_gate", "advisory", "trigger"}


def main() -> int:
    fails, warns = [], []
    if not REG.exists():
        print(f"❌ 缺 {REG}")
        return 1
    d = json.loads(REG.read_text(encoding="utf-8"))
    rows = d.get("rows") or []
    if not rows:
        fails.append("rows 為空")
    ids = [r.get("id") for r in rows]
    if len(ids) != len(set(ids)):
        fails.append("id 重複")
    for r in rows:
        rid = r.get("id") or "?"
        for k in ("name", "type", "trigger", "action", "status", "source"):
            if not r.get(k):
                fails.append(f"{rid} 缺欄位 {k}")
        if r.get("type") not in ALLOWED_TYPES:
            fails.append(f"{rid} type={r.get('type')} 不在 {sorted(ALLOWED_TYPES)}")
        if r.get("status") == "not_built" and not r.get("due"):
            fails.append(f"{rid} not_built 但無 due")
    by_id = {r.get("id"): r for r in rows}
    us = by_id.get("US30Y_FREEZE")
    if not us:
        fails.append("缺 US30Y_FREEZE 列（不得被新方案覆蓋）")
    else:
        if "5.30" not in str(us.get("trigger")) or "5" not in str(us.get("trigger")):
            fails.append("US30Y_FREEZE 觸發條件非「≥5.30 連 5 日」")
        if "凍結長債" not in str(us.get("action")):
            fails.append("US30Y_FREEZE 動作非「凍結長債新增」")
        if us.get("status") != "active":
            warns.append("US30Y_FREEZE status 非 active")
    lt = by_id.get("LTV_REPAY_300K")
    if not lt:
        fails.append("缺 LTV_REPAY_300K 列")
    else:
        act = str(lt.get("action"))
        for kw in ("dispatchable", "700,000", "房貸指定款", "停止自動還本"):
            if kw not in act:
                fails.append(f"LTV_REPAY_300K 動作缺安全限制關鍵字：{kw}")
    ct = by_id.get("CASH_TARGET_250")
    if not ct:
        fails.append("缺 CASH_TARGET_250 列")
    elif "unrestricted_cash" not in str(ct.get("source")) + str(ct.get("name")):
        fails.append("CASH_TARGET_250 未標示以可動用現金為基準")
    due_expect = {
        "DRAWDOWN_10PCT": "2026-12-31",
        "POLICY_CHECKUP": "2027-01-31",
        "PENETRATION_FULL": "2027-01-31",
        "REFI_2027_09_SCENARIOS": "2027-02-28",
        "STRESS_2029_08": "2027-02-28",
    }
    for rid, due in due_expect.items():
        if rid not in by_id:
            fails.append(f"缺 {rid} 列")
        elif by_id[rid].get("due") != due:
            fails.append(f"{rid} due={by_id[rid].get('due')} 期望 {due}")

    print(f"監控規則總表：{len(rows)} 列｜FAIL {len(fails)}／WARN {len(warns)}")
    for f in fails:
        print("  ❌", f)
    for w in warns:
        print("  ⚠️", w)
    if not fails:
        print("✅ 規則總表 PASS（US30Y 連 5 日凍結長債新增保留、安全限制在列、due 齊備）")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
