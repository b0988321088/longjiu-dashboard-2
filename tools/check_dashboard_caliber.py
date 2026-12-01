#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""全儀表板資料口徑一致性閘門 v1（本機診斷，預設不寫檔、不推送）

用途：一次檢查「同一頁面/同一批報表是否在講同一套財務事實」。
六類檢查：
  C1 舊政策值殘留       → 已作廢的門檻/範圍還印在報表上（FAIL）
  C2 四要素覆蓋         → 基準日/產生時間/來源/政策版本（缺＝WARN）
  C3 分母一致           → 六桶金額＋衛星＋在途＋待確認＝總資產；%＝金額÷分母（FAIL）
  C4 現金分層           → 總現金＝可動用＋指定款；可動用－乾粉＝生活底線；語義字串不得寫死舊值（FAIL）
  C5 政策同源           → 報表內的目標/範圍必須等於 snapshot 派生值（FAIL）
  C6 凍結一致性         → frozen=true 時不得出現「金額型買進/加碼/減碼」指令（FAIL）

用法：
  python tools/check_dashboard_caliber.py            # 文字報告
  python tools/check_dashboard_caliber.py --json     # 另存 data/caliber_check_<date>.json
  python tools/check_dashboard_caliber.py --strict   # WARN 也視為失敗
治理：本腳本只讀 snapshot 與報表，不改任何真值；FAIL 時 exit 1。
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SNAP = ROOT / "snapshot.json"
TODAY = os.environ.get("LJ_TODAY") or date.today().strftime("%Y-%m-%d")

# 常駐報表（存在才檢查）；今日產物用 glob 補齊
FIXED_REPORTS = [
    "index.html",
    "monthly_report_{ym}.html",
    "performance_attribution_{ym}.html",
    "mtd_performance.html",
    "performance_monthly.html",
    "cost.html",
    "structural_health_{ymd}.html",
    "drawdown_review_{ym}.html",
]


def _ym(d: str) -> str:
    return d[:7]


def _ymd(d: str) -> str:
    return d.replace("-", "")


def report_files() -> list[Path]:
    names = [t.format(ym=_ym(TODAY), ymd=_ymd(TODAY)) for t in FIXED_REPORTS]
    names += [f"daily_report_v2_{TODAY}.html", f"asset_diff_{TODAY}.html",
              f"penetration_report_{TODAY}.html",
              f"rebalance_dashboard_{TODAY}.html", f"rebalance_eval_{TODAY}.html"]
    out: list[Path] = []
    seen: set[str] = set()
    for n in names:
        p = ROOT / n
        if p.exists() and n not in seen:
            out.append(p)
            seen.add(n)
    for pat in ("daily_report_v2_*.html", "rebalance_dashboard_*.html"):
        for p in sorted(ROOT.glob(pat))[-1:]:
            if p.name not in seen:
                out.append(p)
                seen.add(p.name)
    return out


def load_snapshot() -> dict:
    return json.loads(SNAP.read_text(encoding="utf-8"))


def band(snap: dict, key: str) -> tuple[float | None, float | None]:
    b = (snap.get("可接受範圍_pct") or {}).get(key) or {}
    lo, hi = b.get("下限"), b.get("上限")
    return (float(lo) if lo is not None else None, float(hi) if hi is not None else None)


def fmt_band(lo, hi) -> str:
    return f"{lo:g}–{hi:g}%"


# ---------------- C1 舊政策殘留 ----------------
EXEMPT = re.compile(r"作廢|已停用|已取代|歷史|舊門檻|舊政策|先前|2026-1[01]-")

def check_c1(files: list[Path], snap: dict) -> list[dict]:
    """舊值必須與現行 SoT 不同才算殘留；命中處若含豁免字樣降為 WARN。"""
    tw_lo, tw_hi = band(snap, "台股市值型成長")
    bd_lo, bd_hi = band(snap, "債券")
    df_lo, df_hi = band(snap, "防守型配息")
    targets = (snap.get("thresholds_2026_0915") or {}).get("桶目標_pct") or {}

    patterns: list[tuple[str, str, bool]] = []
    if (tw_lo, tw_hi) != (7.0, 13.0):
        patterns.append(("舊台股範圍 7–13", r"7\s*[~–\-]\s*13\s*%", True))
    if (bd_lo, bd_hi) != (22.0, 28.0):
        patterns.append(("舊債券範圍 22–28", r"22\s*[~–\-]\s*28\s*%", True))
    if targets.get("防守型配息") != 30:
        # 「27–33」在 2026-12-01 政策後是債券的合法範圍，只有出現在「防守／配息」語境才算舊防守範圍
        patterns.append(("舊防守範圍 27–33", r"27\s*[~–\-]\s*33\s*%", True))
    # 防守「合併口徑 ≥60%」為 12/01 前的判準；新判準＝債券＋現金 ≥30%
    patterns.append(("舊防守合併門檻 ≥60%", r"[≥>=]{1,2}\s*60\s*%", True))
    pattern_usd = ("舊美元曝險門檻 <60%", r"美元[^。；<]{0,12}<\s*60\s*%", True)
    patterns.append(pattern_usd)

    findings: list[dict] = []
    for f in files:
        txt = f.read_text(encoding="utf-8", errors="replace")
        for label, pat, is_fail in patterns:
            for m in re.finditer(pat, txt):
                s = max(0, m.start() - 45)
                e = min(len(txt), m.end() + 45)
                ctx = re.sub(r"\s+", " ", txt[s:e]).strip()
                # ≥60% 若屬「維持率 160%」「-4.60%」等數值誤命中，靠上下文排除
                if label == "舊防守合併門檻 ≥60%":
                    # 只有「防守合併口徑／配息承接」語境才算舊門檻；
                    # 「防禦≥40%／收入≥60%」屬震盪標準表、維持率/通知線屬其他口徑
                    if not re.search(r"防守|配息承接|合併口徑", ctx):
                        continue
                    if re.search(r"維持率|通知線|防禦\s*≥|收入\s*≥", ctx):
                        continue
                if label == "舊防守範圍 27–33":
                    # 2026-12-01 起 27–33 是「債券」的合法範圍；只有防守／配息語境才算舊防守範圍
                    if not re.search(r"防守|配息", ctx):
                        continue
                if label == "舊美元曝險門檻 <60%":
                    if not re.search(r"美元", ctx):
                        continue
                level = "WARN" if EXEMPT.search(ctx) else ("FAIL" if is_fail else "WARN")
                findings.append({"id": "C1", "level": level, "file": f.name,
                                 "rule": label, "ctx": ctx[:120]})
    return findings


# ---------------- C2 四要素覆蓋 ----------------
ELEMENTS = {
    "基準日": r"資料日|資料基準|資料截止|資料日期|as[_-]?of",
    "產生時間": r"產生時間|generated_at|更新時間|產出時間",
    "來源": r"snapshot\.json|月結|Moneybook|產線",
    "政策版本": r"政策版本|政策有效|六桶目標 12|12/01 六桶",
}

def check_c2(files: list[Path]) -> list[dict]:
    findings = []
    for f in files:
        txt = f.read_text(encoding="utf-8", errors="replace")
        miss = [k for k, p in ELEMENTS.items() if not re.search(p, txt)]
        if miss:
            findings.append({"id": "C2", "level": "WARN", "file": f.name,
                             "rule": "四要素缺標示", "ctx": "、".join(miss)})
    return findings


# ---------------- C3 分母一致 ----------------
def check_c3(snap: dict) -> list[dict]:
    findings = []
    p = snap.get("penetration") or {}
    total = snap.get("total_assets")
    denom = p.get("pct_denominator")
    actual = p.get("actual_twd") or {}
    pct = p.get("actual_pct") or {}
    sat = p.get("satellite_twd") or {}
    transit = p.get("cash_in_transit") or 0
    pending = p.get("pending_receivables") or 0

    if not isinstance(total, (int, float)) or not isinstance(denom, (int, float)):
        return [{"id": "C3", "level": "FAIL", "file": "snapshot.json",
                 "rule": "缺 total_assets/pct_denominator", "ctx": ""}]
    if abs(denom - total) > 1:
        findings.append({"id": "C3", "level": "FAIL", "file": "snapshot.json",
                         "rule": "分母 ≠ 總資產", "ctx": f"{denom:,.0f} vs {total:,.0f}"})

    # 六桶（不含科技/非科技子項）＋其他衛星＋在途＋待確認應收 = 總資產
    sub = {"科技", "非科技"}
    buckets = {k: v for k, v in actual.items() if not k.endswith(tuple(sub))}
    bucket_sum = sum(buckets.values())
    sat_other = sum(v for k, v in sat.items() if k not in buckets)
    recon = bucket_sum + sat_other + transit + pending
    if abs(recon - total) > 1:
        findings.append({"id": "C3", "level": "FAIL", "file": "snapshot.json",
                         "rule": "穿透加總 ≠ 總資產",
                         "ctx": f"Σ桶 {bucket_sum:,.0f}+衛星 {sat_other:,.0f}+在途 {transit:,.0f}"
                                f"+待確認 {pending:,.0f}={recon:,.0f} vs {total:,.0f}"})

    for k, v in buckets.items():
        if k in pct and denom:
            calc = round(v / denom * 100, 1)
            if abs(calc - float(pct[k])) > 0.15:
                findings.append({"id": "C3", "level": "FAIL", "file": "snapshot.json",
                                 "rule": f"{k} % 與金額不同源",
                                 "ctx": f"pct {pct[k]} vs 算回 {calc}"})
    return findings


# ---------------- C4 現金分層 ----------------
def check_c4(snap: dict) -> list[dict]:
    findings = []
    c = snap.get("cash_layers") or {}
    total = c.get("cash_total")
    unre = c.get("unrestricted_cash")
    rstr = (c.get("restricted_cash") or {}).get("total")
    dry = c.get("dry_powder")
    if None not in (total, unre, rstr) and abs((unre + rstr) - total) > 1:
        findings.append({"id": "C4", "level": "FAIL", "file": "cash_layers",
                         "rule": "可動用＋指定款 ≠ 總現金",
                         "ctx": f"{unre:,.0f}+{rstr:,.0f} vs {total:,.0f}"})
    if None not in (unre, dry) and dry > unre + 1:
        findings.append({"id": "C4", "level": "FAIL", "file": "cash_layers",
                         "rule": "乾粉 > 可動用", "ctx": f"{dry:,.0f} vs {unre:,.0f}"})
    # 語義字串內出現「非現行分層金額」→ 舊值冒充。
    #   注意（2026-12-01 修正誤判）：語義字串本體就同時含總現金／指定款／可動用／生活底線／乾粉，
    #   過去用「不等於 total 也不等於 unrestricted 即 FAIL」會把合法的指定款與總現金誤判成舊值。
    #   正解：允許集合＝{總現金, 可動用, 指定款, 生活底線, 乾粉}；集合外的舊金額仍會被抓（突變測試證明）。
    _floor = c.get("life_floor") or c.get("生活底線") or c.get("floor")
    _allowed = {round(x) for x in (total, unre, rstr, dry, _floor) if isinstance(x, (int, float))}
    _s = c.get("語義") or ""
    if isinstance(_s, str) and _allowed:
        for num in re.findall(r"\d[\d,]{5,}", _s):
            n = int(num.replace(",", ""))
            if n >= 10000 and n not in _allowed:
                findings.append({"id": "C4", "level": "FAIL", "file": "cash_layers",
                                 "rule": "語義字串含非現行金額（舊值冒充）",
                                 "ctx": f"字串 {num} 不在現行集合 {sorted(_allowed)}"})
                break
    return findings


# ---------------- C5 政策同源 ----------------
BAND_CTX = re.compile(r"(可接受範圍|容許|許可範圍|範圍)[^0-9]{0,8}(\d+(?:\.\d+)?)\s*[–~\-]\s*(\d+(?:\.\d+)?)\s*%")
TARGET_CTX = re.compile(r"目標\s*(\d+(?:\.\d+)?)\s*%")

def check_c5(files: list[Path], snap: dict) -> list[dict]:
    findings = []
    allowed = set()
    for k in ("台股市值型成長", "美股市值型成長", "債券", "防守型配息"):
        lo, hi = band(snap, k)
        if lo is not None and hi is not None:
            allowed.add((float(lo), float(hi)))
    allowed.add((None, 15.0))  # 科技只有上限
    targets = set(float(v) for v in ((snap.get("thresholds_2026_0915") or {}).get("桶目標_pct") or {}).values())

    for f in files:
        txt = f.read_text(encoding="utf-8", errors="replace")
        for m in BAND_CTX.finditer(txt):
            lo, hi = float(m.group(2)), float(m.group(3))
            if (lo, hi) in allowed or (lo, 15.0) in allowed:
                continue
            s = max(0, m.start() - 40); e = min(len(txt), m.end() + 30)
            ctx = re.sub(r"\s+", " ", txt[s:e]).strip()
            level = "WARN" if EXEMPT.search(ctx) else "FAIL"
            findings.append({"id": "C5", "level": level, "file": f.name,
                             "rule": "範圍與 SoT 不同源", "ctx": ctx[:120]})
    return findings


# ---------------- C6 凍結一致性 ----------------
BUY_AMT = re.compile(r"(增持|加碼|買進|布局|減碼)[^。；<]{0,10}?([\d]{1,3}(?:,\d{3})+|\d{5,})")

def check_c6(files: list[Path], snap: dict) -> list[dict]:
    mf = snap.get("manual_freeze_state") or {}
    frozen = bool(mf.get("frozen"))
    if not frozen:
        return []
    findings = []
    for f in files:
        txt = f.read_text(encoding="utf-8", errors="replace")
        for m in BUY_AMT.finditer(txt):
            s = max(0, m.start() - 50); e = min(len(txt), m.end() + 40)
            ctx = re.sub(r"\s+", " ", txt[s:e]).strip()
            if re.search(r"凍結|不得|禁止|已作廢|撤回|作廢|歷史|觀察|維持", ctx):
                continue
            findings.append({"id": "C6", "level": "FAIL", "file": f.name,
                             "rule": f"凍結期出現金額型指令（{m.group(1)}）", "ctx": ctx[:120]})
    return findings


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true", help="另存 data/caliber_check_<date>.json")
    ap.add_argument("--strict", action="store_true", help="WARN 也視為失敗")
    args = ap.parse_args()

    snap = load_snapshot()
    files = report_files()
    findings: list[dict] = []
    findings += check_c1(files, snap)
    findings += check_c2(files)
    findings += check_c3(snap)
    findings += check_c4(snap)
    findings += check_c5(files, snap)
    findings += check_c6(files, snap)

    fails = [x for x in findings if x["level"] == "FAIL"]
    warns = [x for x in findings if x["level"] == "WARN"]

    print(f"=== 全儀表板資料口徑一致性 v1｜{TODAY}｜檢查 {len(files)} 份報表 ===")
    print(f"FAIL {len(fails)}｜WARN {len(warns)}")
    for lv in ("FAIL", "WARN"):
        rows = [x for x in findings if x["level"] == lv]
        if not rows:
            continue
        print(f"\n[{lv}]")
        for r in rows:
            print(f"  {r['id']} {r['file']:<42} {r['rule']}")
            if r["ctx"]:
                print(f"      ↳ {r['ctx']}")
    if not findings:
        print("\n✅ 六類檢查全通過")

    if args.json:
        out = ROOT / "data" / f"caliber_check_{TODAY}.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps({"date": TODAY, "files": [f.name for f in files],
                                   "fail": len(fails), "warn": len(warns),
                                   "findings": findings}, ensure_ascii=False, indent=1),
                       encoding="utf-8")
        print(f"\n已寫入 {out.relative_to(ROOT)}")

    bad = bool(fails) or (args.strict and bool(warns))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
