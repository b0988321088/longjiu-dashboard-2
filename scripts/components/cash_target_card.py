#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""cash_target_card.py — 日報「250 萬現金目標」進度小卡（唯讀）

2026-12-23 使用者裁示第 1 項：2,500,000 目標以 cash_layers.unrestricted_cash
為唯一達標基準；指定款（900,000）不計入；總現金欄位獨立保留不得刪除。
數字一律走 sot_targets.cash_target_progress(snap)，禁寫死。
"""
from __future__ import annotations

import json
from pathlib import Path

BASE = Path(__file__).resolve().parents[2]


def _load(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def render(theme: str = "light", snap: dict | None = None) -> str:
    try:
        from sot_targets import cash_target_progress
    except Exception:
        return ""
    snap = snap if isinstance(snap, dict) and snap else _load(BASE / "snapshot.json")
    p = cash_target_progress(snap)
    if not p or p.get("pct") is None:
        return ""
    pct = p["pct"]
    color = "#16a34a" if p["met"] else ("#d97706" if pct < 80 else "#2563eb")
    bar = max(0.0, min(100.0, pct))
    blabel = p.get("basis_label") or "現金總額"
    return (
        '<div style="border:1px solid #e5e7eb;border-radius:14px;padding:12px 14px;margin:10px 0;'
        'background:#f8fafc">'
        '<div style="font-size:15px;font-weight:800;color:#111827;margin-bottom:6px">'
        f'🎯 250 萬現金目標（{blabel}基準・2026-12-28 裁決 B）</div>'
        '<div style="height:10px;background:#e5e7eb;border-radius:6px;overflow:hidden">'
        f'<div style="width:{bar:.1f}%;height:100%;background:{color}"></div></div>'
        f'<div style="font-size:13px;color:#374151;margin-top:6px">'
        f'{blabel} <b>{p["current"]:,.0f}</b> ／ 目標 <b>{p["target"]:,.0f}</b>'
        f'｜進度 <b style="color:{color}">{pct:.1f}%</b>'
        + (f'｜尚缺 <b>{p["gap"]:,.0f}</b>' if not p["met"] else '｜✅ 已達標')
        + '</div>'
        f'<div style="font-size:12px;color:#6b7280;margin-top:4px">'
        f'並列：可動用 {p["unrestricted_cash"]:,.0f}（已扣指定款 {p["restricted_excluded"]:,.0f}）'
        f'｜現金總額 {p["cash_total"]:,.0f}｜來源：sot_targets.cash_target_progress()</div>'
        '</div>'
    )
