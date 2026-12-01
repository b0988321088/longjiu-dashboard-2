#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""snapshot_guard.py — 識別碼寫入守門（2026-12-01 修復 C：遮罩只作用於顯示層）

背景
----
遮蔽（pii-gate/cer_scrub）曾把基金代號寫回 snapshot（FJXX／IDXX／FAXX 等），
導致代號不可作為程式判斷依據，也在標識欄位留下無法回溯的值。
本模組是「寫入層」守門：任何識別欄位出現 XX 型遮罩值即拒絕寫入。

用法
----
    from snapshot_guard import assert_clean_code, assert_no_masked_identity
    assert_clean_code(code, "firstjin_detail.current_fund.code")
    assert_no_masked_identity(snap)      # 整份 snapshot 的關鍵識別欄位掃描

只檢查「識別/判斷用」欄位；歷史 note 內文不改（歷史事實保留）。
"""
from __future__ import annotations

import re

# XX 型代號（兩個大寫字母 + XX，如 FJXX／IDXX）；允許尾端標註（如「（IDXX 於 11/23 正名）」）
MASK_CODE_RE = re.compile(r"^[A-Z]{2,4}XX$")
MASK_ANY_RE = re.compile(r"\b[A-Z]{2,4}XX\b")

# 需逐項檢查的識別欄位（點號路徑）
IDENTITY_FIELDS = (
    "firstjin_detail.current_fund.code",
    "firstjin_detail.current_fund.name",
    "firstjin_short_label",
    "firstjin_fund_name",
    "firstjin_fund_code",
    "tw_fund_code",
)


def is_masked_code(value) -> bool:
    """純 XX 型代號判定（不做模糊比對，避免誤殺正常代號）。"""
    return bool(MASK_CODE_RE.match(str(value or "").strip()))


def contains_masked_code(value) -> bool:
    """字串內是否出現 XX 型代號（用於名稱/標籤欄位）。"""
    return bool(MASK_ANY_RE.search(str(value or "")))


def assert_clean_code(value, field: str = "code") -> str:
    """寫入前守門：空值或 XX 型代號 → 拒絕。

    回傳原值（供鏈式呼叫）。違反時 raise ValueError，呼叫端不得吞掉。
    """
    v = str(value or "").strip()
    if not v:
        raise ValueError(f"識別欄位 {field} 不得為空")
    if is_masked_code(v) or contains_masked_code(v):
        raise ValueError(
            f"識別欄位 {field} 為遮罩值「{v}」→ 拒絕寫入（遮罩只作用於顯示層，"
            f"不得污染底層資料）")
    return v


def _get_path(d: dict, path: str):
    cur = d
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


def assert_no_masked_identity(snap: dict) -> list[str]:
    """掃描關鍵識別欄位；回傳違規清單（空 list＝通過）。

    不 raise，方便檢查腳本彙總；寫入路徑請改用 assert_clean_code（fail-closed）。
    """
    bad = []
    for path in IDENTITY_FIELDS:
        val = _get_path(snap or {}, path)
        if val is None:
            continue
        if contains_masked_code(val):
            bad.append(f"{path}=「{val}」含 XX 型遮罩代號")
    return bad


if __name__ == "__main__":
    import json
    import sys

    _base = __file__.rsplit("\\", 1)[0].rsplit("/", 1)[0]
    try:
        _snap = json.load(open(f"{_base}/snapshot.json", encoding="utf-8"))
    except Exception as e:                                   # pragma: no cover
        raise SystemExit(f"❌ snapshot.json 無法解析：{e}")
    _bad = assert_no_masked_identity(_snap)
    if _bad:
        print("❌ 識別欄位含遮罩代號：")
        for b in _bad:
            print("   -", b)
        sys.exit(1)
    print("✅ 識別欄位無遮罩污染")
