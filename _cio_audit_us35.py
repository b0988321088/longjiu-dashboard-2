# -*- coding: utf-8 -*-
"""_cio_audit_us35.py — 請 CIO（Gemini）針對 2026-12-03 配置政策調整做一次「需要調整嗎」的獨立審查。

不 push、不 commit、不落 APPROVE，只輸出意見（--dry-run 語意）。
所有數字現場從 snapshot.json 讀，prompt 內不寫死。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))

import cio_gemini_review as cgr  # noqa: E402


def facts() -> str:
    s = json.loads((BASE / "snapshot.json").read_text(encoding="utf-8"))
    th = (s.get("thresholds_2026_0915") or {})
    pen = s.get("penetration") or {}
    band = s.get("可接受範圍_pct") or {}
    dcm = s.get("defensive_combined_metric") or {}
    return json.dumps({
        "桶目標_pct": th.get("桶目標_pct"),
        "單桶硬上限_pct": th.get("單桶硬上限_pct"),
        "可接受範圍_pct": {k: v for k, v in band.items() if not k.startswith("_")},
        "penetration_actual_pct": pen.get("actual_pct"),
        "penetration_gaps": pen.get("gaps"),
        "penetration_alert": pen.get("alert"),
        "防守合併口徑": {k: dcm.get(k) for k in ("金額", "佔比", "門檻", "已足", "差距_pp")},
        "總資產": s.get("total_assets"),
    }, ensure_ascii=False, indent=1)


PROMPT = """你是龍九控股的 CIO（獨立審查者，非執行者）。今天是 2026-12-03。

## 本輪變更（使用者 Telegram 裁示）
1. 美股目標 30% → 35%，可接受範圍（公差 ±3）→ 32–38%。理由：美股部位大部分在基金內、且多為後收級別（CDSC 未到期），短期不可低成本減碼；每次都被喊「超標」但無法執行。
2. 多出的 5pp 由「防守型配息」扣：目標 17% → 12%。
3. 連帶：資料層 alert 改為「落在可接受範圍內一律不進 alert」（原本只比與目標差 ≥1.5pp），下游多處寫死「目標 30%」改讀 SoT。

## 執行者自行做的兩個判斷（請一併審）
A. 防守型配息的可接受範圍設為 9–20%（下限隨目標 −3，上限沿用舊值 20 不動）。理由：防守部位約 72% 是後收基金＋保單內，收緊上限只會生出「叫你減、但你不能減」的噪音。
B. 防守現值高於新目標（見 facts 的 gap），但因防守桶本來就不列入 alert 行動缺口、且落在範圍內 → 完全靜默。

## 現場真值（snapshot 直讀）
{facts}

## 驗證證據
- check_thresholds.py：SoT 完整、5 支消費端同源、無舊門檻字面殘留（PASS）
- check_dashboard_caliber.py：修掉日報寫死「防守合併 ≥60%」後，僅餘 WARN
- 已修寫死：market_squeeze / drawdown_review / buffett_cto ×3 / build_dashboard ×2 / build_weekly_report / allocation_alert / run_daily
- 殘留：今日 13:30 由 LLM 產生的內文仍有「美股已超標 7.2pp」（data/emergency_llm_analysis.json），明日 13:30 重產會自動對齊

## 請回答（繁體中文台灣用語，只輸出 JSON）
1. 這套設定有沒有內部矛盾（目標／範圍／硬上限／六桶加總／alert 邏輯）？
2. 有沒有你認為**需要調整**的地方？請排序，並說明是「必須調」還是「觀察即可」。
3. 有沒有我們**不該動**而動了的地方（治理／口徑／不可逆風險）？
4. 單桶硬上限 40% 與新目標 35%（+3 → 38%）只差 2pp，你認為要不要一起調？

輸出格式：
{{"verdict":"OK 或 NEEDS_ADJUST","must_fix":["..."],"should_adjust":["..."],"do_not_touch":["..."],"summary":"三到五句","risks":["..."]}}
沒有必須修的就給空陣列，不要為了湊數而生問題。"""


def main() -> int:
    cfg = cgr.load_env()
    print("=" * 60)
    print("  CIO 獨立審查：2026-12-03 配置政策調整")
    print("=" * 60)
    rev, model, raw = cgr.call_gemini(PROMPT.format(facts=facts()), cgr.MODEL_CHAIN, cfg, 240)
    out = BASE / "cio_audit_us35_20261203.json"
    out.write_text(json.dumps({"model": model, "review": rev, "raw": raw},
                              ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n模型：{model}")
    print(f"verdict：{rev.get('verdict')}")
    for key in ("must_fix", "should_adjust", "do_not_touch", "risks"):
        items = rev.get(key) or []
        print(f"\n【{key}】")
        for i, x in enumerate(items, 1):
            print(f"  {i}. {x}")
        if not items:
            print("  （無）")
    print("\n【summary】\n  " + str(rev.get("summary", "")))
    print(f"\n已寫入：{out.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
