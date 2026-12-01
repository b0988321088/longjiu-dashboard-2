#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""adapters.py — 與既有報表的相容層（第一階段：只讀，不改寫現有來源）

三件事
-----
1. `from_snapshot_json()`：把既有 snapshot.json 的關鍵數字轉成 hub records，
   用來建立「第一個中樞快照」（bootstrap）。不改動 snapshot.json 本身。
2. `badge_meta()`：產出報表頁首需要的 meta（as_of／snapshot_id／updated_at／source／
   calc_version），讓所有接入的報表顯示同一版本。
3. `export_metrics()`：把 compute() 結果寫成 JSON 供報表讀取，避免各頁自行重算。

設計限制
--------
- 既有 snapshot.json 仍是「真值來源」直到中樞正式接手；本階段 adapter 是單向讀取。
- 缺鍵不補 0：缺就標 missing，避免用 0 冒充真實金額。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

CALC_VERSION = "hub-compute-v1"

# snapshot.json → hub records 的映射（key 一律帶類別前綴，語義明確）
SNAPSHOT_MAP: list[tuple[str, str, str, str, str]] = [
    # (hub_category, hub_key, snapshot 路徑（點分）, unit, 說明)
    ("asset", "asset.cash.total", "cash_layers.cash_total", "TWD", "現金總額"),
    ("asset", "asset.cash.restricted_debt_reserve", "cash_layers.restricted_cash.total", "TWD", "指定用途款（只扣一次）"),
    ("risk_policy", "risk_policy.cash_floor", "cash_layers.emergency_cash.floor", "TWD", "生活底線"),
    ("asset", "asset.tw_stock.total", "securities.total_market_value", "TWD", "台股市值"),
    ("asset", "asset.fund.total", "fund_market_value", "TWD", "基金市值"),
    ("liability", "liability.total", "total_liabilities", "TWD", "負債總額"),
    ("cashflow", "cashflow.income.monthly_income", "monthly_income", "TWD", "月收入"),
    ("cashflow", "cashflow.expense.monthly_expense", "monthly_expense", "TWD", "月支出"),
]


def _pick(d: dict, dotted: str) -> Any:
    cur: Any = d
    for part in dotted.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


def from_snapshot_json(path: str | Path, as_of: str | None = None) -> tuple[list[dict], list[str]]:
    """回傳 (records, missing)。缺鍵列入 missing，不以 0 代替。"""
    snap = json.loads(Path(path).read_text(encoding="utf-8"))
    as_of = as_of or snap.get("date") or snap.get("generated_at", "")[:10]
    recs: list[dict] = []
    missing: list[str] = []
    for cat, key, dotted, unit, desc in SNAPSHOT_MAP:
        v = _pick(snap, dotted)
        if v is None or isinstance(v, bool) or not isinstance(v, (int, float)):
            missing.append(f"{key} ← snapshot.{dotted}（{desc}）")
            continue
        recs.append({
            "category": cat, "key": key, "value": float(v),
            "currency": "TWD" if unit == "TWD" else "NA",
            "unit": unit, "as_of": as_of, "level": 2,
            "source": f"snapshot.json:{dotted}",
            "verification_status": "confirmed",
            "note": desc,
            "raw": {"origin": "adapter", "dotted": dotted},
        })
    # 保單／質押等巢狀值（有才加）
    for cat, key, dotted, desc in [
        ("asset", "asset.insurance.total", "insurance_current_value", "保單市值"),
        ("liability", "liability.pledge.loan", "fund_pledge_loan", "質押借款（國泰基金質押）"),
        ("allocation", "allocation.pledge_pool_value", "pledge_pool_value", "質押池值（snapshot 無此鍵時列 missing）"),
        ("asset", "asset.realestate.total", "real_estate_value", "房地產（不進金融資產分母）"),
    ]:
        v = _pick(snap, dotted)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            recs.append({
                "category": cat, "key": key, "value": float(v), "currency": "TWD", "unit": "TWD",
                "as_of": as_of, "level": 2, "source": f"snapshot.json:{dotted}",
                "verification_status": "confirmed", "note": desc,
                "raw": {"origin": "adapter", "dotted": dotted},
            })
        else:
            missing.append(f"{key} ← snapshot.{dotted}（{desc}）")

    # ── 穿透口徑（penetration.actual_twd）：報表實際使用的配置口徑 ──
    # 與 asset.*.total 的 direct 口徑不同：direct 只算直接持有，
    # penetrated 含基金底層成分。兩者不可混用、不可相加（會重複計算）。
    pen = snap.get("penetration") or {}
    act = pen.get("actual_twd") or {}
    pen_as_of = str(pen.get("updated_at") or as_of)[:10]
    PEN_MAP = [
        ("allocation", "allocation.bucket.tw_stock_penetrated", "台股市值型成長", "台股（穿透，含基金成分）"),
        ("allocation", "allocation.bucket.us_stock_penetrated", "美股市值型成長", "美股（穿透，含基金成分）"),
        ("allocation", "allocation.bucket.defensive_penetrated", "防守型配息", "防守型配息（穿透）"),
        ("allocation", "allocation.bucket.bond_penetrated", "債券", "債券（穿透）"),
        ("allocation", "allocation.bucket.cash_penetrated", "現金/安全網", "現金（穿透）"),
        ("allocation", "allocation.bucket.gold_penetrated", "黃金", "黃金（穿透）"),
        ("allocation", "allocation.bucket.us_stock_tech_penetrated", "美股市值型成長_科技", "美股科技（穿透）"),
        ("allocation", "allocation.bucket.us_stock_nontech_penetrated", "美股市值型成長_非科技", "美股非科技（穿透）"),
    ]
    for cat, key, src_key, desc in PEN_MAP:
        v = act.get(src_key)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            recs.append({
                "category": cat, "key": key, "value": float(v), "currency": "TWD", "unit": "TWD",
                "as_of": pen_as_of, "level": 2, "source": f"snapshot.json:penetration.actual_twd[{src_key}]",
                "verification_status": "confirmed", "note": desc,
                "raw": {"origin": "adapter", "dotted": f"penetration.actual_twd.{src_key}",
                        "caliber": "penetrated", "bucket": src_key},
            })
        else:
            missing.append(f"{key} ← penetration.actual_twd[{src_key}]（{desc}）")

    denom = pen.get("pct_denominator")
    if isinstance(denom, (int, float)) and not isinstance(denom, bool):
        recs.append({
            "category": "allocation", "key": "allocation.penetration_denominator",
            "value": float(denom), "currency": "TWD", "unit": "TWD", "as_of": pen_as_of, "level": 2,
            "source": f"snapshot.json:penetration.pct_denominator（{pen.get('pct_denominator_basis','')}）",
            "verification_status": "confirmed", "note": "穿透配置分母",
            "raw": {"origin": "adapter", "dotted": "penetration.pct_denominator"},
        })
    else:
        missing.append("allocation.penetration_denominator ← penetration.pct_denominator")

    return recs, missing


def badge_meta(hub, snapshot_id: str, calc_version: str = CALC_VERSION) -> dict:
    """報表頁首需要的版本資訊。同一份報表只能有一個來源版本。"""
    s = hub.get_snapshot(snapshot_id)
    recs = hub.load_records(snapshot_id)
    return {
        "snapshot_id": snapshot_id,
        "as_of": s["as_of"],
        "updated_at": s["created_at"],
        "status": s["status"],
        "source": s["source"],
        "calc_version": calc_version,
        "record_count": len(recs),
        "sources": sorted({r["source"] for r in recs})[:8],
    }


def export_metrics(hub, snapshot_id: str, out_path: str | Path) -> dict:
    """把 compute 結果寫成單一 JSON，報表只讀這個檔（禁止各頁自行重算）。"""
    from compute import compute, check_rules

    m = compute(hub, snapshot_id)
    m["meta"] = badge_meta(hub, snapshot_id)
    m["rules"] = check_rules(m)
    p = Path(out_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(m, ensure_ascii=False, indent=2), encoding="utf-8")
    return m
