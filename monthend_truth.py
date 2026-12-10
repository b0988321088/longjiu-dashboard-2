# -*- coding: utf-8 -*-
"""monthend_truth.py — 月底四桶真值讀取層（2026-12-10）

用途：`performance_core` 是純計算層（不讀檔），期初/期末基準由呼叫端傳入。
db（dragon_assets.db）為 32 天滾動窗，月初查上月底常落空，原本會靜默退回窗內最早一筆
（2026-12-10 事故：11 月期初當成 11-09，11/01–11/08 帳面 -481,514 整段漏計）。
本模組把 `data/monthend_truth.json`（月報期末四桶）讀成 dict，供所有呼叫端統一注入，
避免「同一月份、多支報表、兩套期初」再次發生。

用法：
    import monthend_truth
    perf_core.monthly_history(..., monthend=monthend_truth.load())
    perf_core.monthly_performance(..., monthend=monthend_truth.load())

回傳：{「YYYY-MM-DD」: {"cash","securities","insurance","funds","total","source","note"?}}
      讀檔失敗一律回 {}（不阻擋產出；呼叫端會退回 db 並標示來源/缺口）。
"""
from __future__ import annotations

import json
from pathlib import Path

BASE = Path(__file__).resolve().parent
PATH = BASE / "data" / "monthend_truth.json"

_CACHE: dict | None = None


def load(*, refresh: bool = False) -> dict:
    """回傳月底真值 months dict（模組內快取；refresh=True 重讀）。"""
    global _CACHE
    if _CACHE is not None and not refresh:
        return _CACHE
    try:
        raw = json.loads(PATH.read_text(encoding="utf-8")) or {}
        months = raw.get("months") if isinstance(raw, dict) else None
        _CACHE = months if isinstance(months, dict) else {}
    except Exception:  # noqa: BLE001 — 缺檔/壞檔不得阻擋產出
        _CACHE = {}
    return _CACHE


if __name__ == "__main__":
    d = load(refresh=True)
    print(f"月底真值 {len(d)} 個月：{', '.join(sorted(d))}")
    for k in sorted(d):
        v = d[k]
        print(f"  {k}  證券 {v.get('securities'):>12,.0f}  基金 {v.get('funds'):>13,.0f}"
              f"  保單 {v.get('insurance'):>12,.0f}  合計 {v.get('total'):>13,.0f}  ({v.get('source','')})")
