#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""stamp_import.py — 入帳時同步記錄「匯入日」的單一寫入者。

為什麼要有這支（2026-12-01）：
    資料新鮮度卡片的 as-of 來自機器欄位（securities.price_date、fund_nav_dates…），
    但「最近匯入」來自 snapshot.source_import_dates，而過去所有入帳腳本都只寫金額、
    沒寫這個日期 → 卡片顯示「落後 5 天」卻其實當天就匯入過（使用者：
    「資料新鮮度（各源 as-of）未能更新」）。
    金額進去了、日期沒進去，跟擔保池維持率停在舊池值是同一類病。

規則：
    匯入日 = 我方取得並寫入的日期，必須 ≥ 該源 as-of。
    只更新「本次真的匯入」的來源，不得一次全標（那會對其他來源說謊）。

用法：
    python tools/stamp_import.py --sources 證券,鉅亨,國泰 --date 2026-12-01
    python tools/stamp_import.py --all --date 2026-12-01      # 六源全部（全面入帳日）
    python tools/stamp_import.py --check                      # 只驗一致性（rc=1 表違規）
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SNAP = REPO / "snapshot.json"

# 別名 → source_import_dates 的正式鍵
KEYS = {
    "證券": "證券部位",
    "國泰": "基金 國泰直購（富達/聯博/B11）",
    "國泰基金": "基金 國泰直購（富達/聯博/B11）",
    "鉅亨": "基金 鉅亨（一般申購＋自由Pay）",
    "鉅亨基金": "基金 鉅亨（一般申購＋自由Pay）",
    "安聯": "保單 安聯 A/B（App）",
    "第一金": "保單 第一金",
    "現金": "現金／銀行（Moneybook）",
    "Moneybook": "現金／銀行（Moneybook）",
}
ALL = ["證券部位", "基金 國泰直購（富達/聯博/B11）",
       "基金 鉅亨（一般申購＋自由Pay）", "保單 安聯 A/B（App）",
       "保單 第一金", "現金／銀行（Moneybook）"]


def _d(v):
    if not v:
        return None
    s = str(v).strip()[:10]
    for f in ("%Y-%m-%d", "%Y/%m/%d"):
        try:
            return datetime.strptime(s, f).date()
        except ValueError:
            continue
    return None


def _asof_map(snap: dict) -> dict:
    """各源 as-of（與 tools/freshness.py 同源）。"""
    fnd = snap.get("fund_nav_dates") or {}
    return {
        "證券部位": _d((snap.get("securities") or {}).get("price_date")),
        "基金 國泰直購（富達/聯博/B11）": _d(fnd.get("國泰直購（富達/聯博/B11）")),
        "基金 鉅亨（一般申購＋自由Pay）": _d(fnd.get("鉅亨（一般申購＋自由Pay）")),
        "保單 安聯 A/B（App）": _d((snap.get("policy_valuation_dates") or {}).get("allianz")),
        "保單 第一金": _d((snap.get("firstjin_detail") or {}).get("last_update")),
        "現金／銀行（Moneybook）": _d((snap.get("cash_source") or {}).get("date")),
    }


def violations(snap: dict) -> list:
    """一致性違規：缺鍵／匯入日 < as-of／匯入日晚於 snapshot.date。"""
    out = []
    sids = snap.get("source_import_dates") or {}
    asof = _asof_map(snap)
    truth = _d(snap.get("date"))
    for k in ALL:
        if k not in sids:
            out.append(f"{k}：缺 source_import_dates")
            continue
        imp = _d(sids[k])
        if imp is None:
            out.append(f"{k}：匯入日無法解析（{sids[k]!r}）")
            continue
        a = asof.get(k)
        if a and imp < a:
            out.append(f"{k}：匯入日 {imp} < as-of {a}（不可能：取得日不能早於資料基準日）")
        if truth and imp > truth:
            out.append(f"{k}：匯入日 {imp} 晚於 snapshot.date {truth}")
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sources", default="")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--date", default=date.today().isoformat())
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args()
    snap = json.loads(SNAP.read_text(encoding="utf-8"))

    if a.check:
        bad = violations(snap)
        for b in bad:
            print(f"❌ {b}")
        print(f"結果：{'PASS' if not bad else 'FAIL'}（{len(bad)} 項）")
        return 0 if not bad else 1

    targets = ALL if a.all else []
    if a.sources:
        for raw in a.sources.split(","):
            n = raw.strip()
            if not n:
                continue
            if n not in KEYS:
                print(f"❌ 未知來源別名：{n}（可用：{'、'.join(KEYS)}）")
                return 2
            targets.append(KEYS[n])
    if not targets:
        print("❌ 需指定 --sources 或 --all")
        return 2

    asof = _asof_map(snap)
    stamp = _d(a.date)
    sids = snap.setdefault("source_import_dates", {})
    for k in targets:
        if stamp and asof.get(k) and stamp < asof[k]:
            print(f"❌ {k}：指定匯入日 {stamp} 早於 as-of {asof[k]}，拒絕寫入")
            return 3
        sids[k] = a.date
        print(f"✅ {k} → {a.date}")
    SNAP.write_text(json.dumps(snap, ensure_ascii=False, indent=1), encoding="utf-8")
    bad = violations(snap)
    if bad:
        for b in bad:
            print(f"⚠️ 殘留：{b}")
        return 1
    print("一致性 PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
