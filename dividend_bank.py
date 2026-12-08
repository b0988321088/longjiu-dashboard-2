#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""dividend_bank.py — 配息「入帳行／類別」解析（單一口徑，供 run_daily 與 build_dashboard 共用）

使用者 2026-12-08 定版：
    保單配息（安聯 A/B 撥回、第一金撥回）→ 入帳台新
    基金配息（國泰銀行基金／國泰世華信託：富達／貝萊德 B11／聯博 AD）→ 入帳國泰世華
    基金配息（鉅亨平台小額：路博邁／貝萊德系列／聯博小額／AI 收益成長）→ 入帳台新

解析優先序
    1. snapshot.dividend_item_bank[YYYY-MM][項目名] 的 explicit 覆寫（真值優先）
    2. snapshot.dividend_bank_rules 依序 match（未來月份自動分類）
    3. 都沒有 → ("—", "未分類")，fail-visible，不猜、不預設台新
"""

from __future__ import annotations

GROUP_ORDER = {"保單": 0, "基金": 1, "ETF": 2, "未分類": 9}


def resolve(name: str, snap: dict, month: str) -> tuple[str, str]:
    """回傳 (入帳行, 類別)。month 形如 '2026-12'。"""
    name = str(name or "")
    ov = ((snap.get("dividend_item_bank") or {}).get(month) or {})
    hit = ov.get(name)
    if isinstance(hit, dict) and hit.get("bank"):
        return str(hit.get("bank")), str(hit.get("group") or "基金")
    for rule in (snap.get("dividend_bank_rules") or []):
        if not isinstance(rule, dict):
            continue
        for kw in (rule.get("match") or []):
            if kw and kw in name:
                return str(rule.get("bank") or "—"), str(rule.get("group") or "基金")
    return "—", "未分類"


def sort_key(group: tuple[str, str]) -> tuple:
    cat, bank = group
    return (GROUP_ORDER.get(cat, 8), bank)


def group_label(cat: str, bank: str) -> str:
    if cat == "未分類":
        return "未分類（待指定入帳行）"
    return f"{cat}配息（入帳：{bank}）"
