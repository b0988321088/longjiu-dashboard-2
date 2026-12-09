#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""position_history.py — 每日逐檔部位價值序列（append-only，供月度歸因拆解用）。

為什麼要有這支（2026-12-10 修復「歸因殘差 66.1%」）：
    attribution_monthly 的殘差全部壓在「平台基金／保單投資型帳戶沒有逐日淨值序列」。
    snapshot 只有當日值，事後無法回補 → 只能從今天起留下逐檔每日價值，
    下個月起才能把「同部位價值變動（市場＋匯率）」與「申購贖回（帳務）」分開。

留什麼（只讀 snapshot，不改任何金額）：
    funds    = funds_breakdown 展平後逐檔金額（平台基金：一般申購／自由Pay／國泰直購）
    policy_a / policy_b = 保單內各檔基金金額（insurance_breakdown）
    totals   = 各層合計與現金、證券合計（對帳用）

寫什麼：data/position_history.jsonl，一天一列（同日重跑覆蓋同日那列，不重複堆疊）。

用法：
    python position_history.py            # 記錄今日
    python position_history.py --show 2026-11   # 印出某月端點（供人工核對）
"""
from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

BASE = Path(__file__).resolve().parent
SNAP = BASE / "snapshot.json"
OUT = BASE / "data" / "position_history.jsonl"


def _flatten(node, prefix="", out=None):
    """把巢狀 dict/list 展平成 {名稱: 金額}，只收數值葉節點。"""
    if out is None:
        out = {}
    if isinstance(node, dict):
        items = list(node.items())
    elif isinstance(node, list):
        items = list(enumerate(node))
    else:
        return out
    for k, v in items:
        key = f"{prefix}{k}"
        if isinstance(v, bool):
            continue
        if isinstance(v, (int, float)):
            out[key] = float(v)
        elif isinstance(v, (dict, list)):
            _flatten(v, f"{key}/", out)
    return out


def build(snap: dict, day: str) -> dict:
    ib = snap.get("insurance_breakdown") or {}
    rec = {
        "date": day,
        "funds": _flatten(snap.get("funds_breakdown") or {}),
        "cathay": {k: float(v) for k, v in (snap.get("funds_cathay_breakdown") or {}).items()
                   if isinstance(v, (int, float))},
        "policy_a": {k: float(v) for k, v in (ib.get("policy_a_funds") or {}).items()
                     if isinstance(v, (int, float))},
        "policy_b": {k: float(v) for k, v in (ib.get("policy_b_funds") or {}).items()
                     if isinstance(v, (int, float))},
        "totals": {
            "funds_total": float(snap.get("funds_total") or 0),
            "insurance_total": float(snap.get("insurance_total") or 0),
            "securities_total": float(snap.get("securities_total") or 0),
            "cash_total": float(snap.get("cash_total") or 0),
            "total_assets": float(snap.get("total_assets") or 0),
        },
        "fx_usd_twd": float((snap.get("fx_rates") or {}).get("usd_to_twd") or 0) or None,
    }
    return rec


def record(snap: dict | None = None, day: str | None = None) -> dict:
    snap = snap if isinstance(snap, dict) else json.loads(SNAP.read_text(encoding="utf-8"))
    day = day or date.today().isoformat()
    rec = build(snap, day)
    rows = []
    if OUT.exists():
        for line in OUT.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                r = json.loads(line)
            except Exception:
                continue
            if r.get("date") != day:
                rows.append(r)
    rows.append(rec)
    rows.sort(key=lambda r: r.get("date") or "")
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows),
                   encoding="utf-8", newline="\n")
    return rec


def month_ends(month: str) -> tuple[dict | None, dict | None]:
    """回傳 (期初, 期末) 兩筆記錄：期初＝上月最後一筆、期末＝本月最後一筆。"""
    if not OUT.exists():
        return None, None
    rows = [json.loads(l) for l in OUT.read_text(encoding="utf-8").splitlines() if l.strip()]
    rows.sort(key=lambda r: r["date"])
    cur = [r for r in rows if str(r["date"]).startswith(month)]
    prev = [r for r in rows if str(r["date"]) < (cur[0]["date"] if cur else month)]
    return (prev[-1] if prev else None), (cur[-1] if cur else None)


def main() -> int:
    if "--show" in sys.argv:
        month = sys.argv[sys.argv.index("--show") + 1]
        a, b = month_ends(month)
        print(json.dumps({"month": month, "start": a, "end": b}, ensure_ascii=False, indent=1))
        return 0
    rec = record()
    print(f"✅ 已記錄 {rec['date']}：基金 {len(rec['funds'])} 檔／國泰 {len(rec['cathay'])} 檔／"
          f"保單A {len(rec['policy_a'])} 檔／保單B {len(rec['policy_b'])} 檔 → {OUT.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
