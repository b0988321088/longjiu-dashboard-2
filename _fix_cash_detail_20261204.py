# -*- coding: utf-8 -*-
"""_fix_cash_detail_20261204.py — P1 修復：cash_detail 補入 12/04 Moneybook 明細現金增量

背景（2026-12-04 週五深度審查 P1）：
  今日匯入 Moneybook 明細（期間 2026/11/04–2026/12/04）後，只把現金增量寫進
  cash_total / moneybook_total（2,081,146 → 2,128,494，+47,348），卻沒有同步
  cash_detail（仍停在 2026-12-03 帳戶 CSV 的水位）。
  但 2026-11-03 起 moneybook_total 的唯一真值口徑＝cash_detail 台幣帳戶合計
  → 兩者背離 47,348，notion_ingest 每次 ingest 都告警，且銀行水位卡會顯示舊值。

修復原則：
  - 不動 cash_total（錢真的進來了：12 月薪資 46,615 已列 salary_records）
  - 把增量配回「明細指名的帳戶」，讓 cash_detail 合計 = cash_total
  - 配置依據（snapshot.moneybook_last_import 的「主要構成」）：
      台電薪資入帳 +46,615（台新 文心綜活儲存款-薪轉）
      台新 Richart 利息/回饋 +733（敦南 Richart 數位一般帳戶）
  - 下次 帳戶 CSV 匯入會覆蓋 cash_detail（單一真值來源），本次分配若有偏差會自癒；
    故本次在 cash_source 留下 before/after 與「待下次 CSV 覆核」標記，不當成永久真值。
"""
from __future__ import annotations

import json
import shutil
from datetime import date
from pathlib import Path

BASE = Path(__file__).resolve().parent
SNAP = BASE / "snapshot.json"

SALARY_ACC = "文心綜活儲存款-薪轉"
INTEREST_ACC = "敦南Richart數位一般帳戶"
SALARY_ADD = 46_615
INTEREST_ADD = 733


def main() -> int:
    snap = json.loads(SNAP.read_text(encoding="utf-8"))
    shutil.copy2(SNAP, BASE / ".backup" / "snapshot_before_cashdetail_fix_20261204.json")

    cd = snap["cash_detail"]
    before_sum = sum(float(v or 0) for v in cd.values())
    before_total = float(snap.get("cash_total") or 0)
    old_salary = float(cd.get(SALARY_ACC) or 0)
    old_interest = float(cd.get(INTEREST_ACC) or 0)

    cd[SALARY_ACC] = old_salary + SALARY_ADD
    cd[INTEREST_ACC] = old_interest + INTEREST_ADD

    after_sum = sum(float(v or 0) for v in cd.values())
    assert abs(after_sum - before_total) < 0.5, (
        f"cash_detail 合計 {after_sum:,.0f} 與 cash_total {before_total:,.0f} 仍不一致")

    # moneybook_total 同口徑維持（不重算，避免二次計入）
    assert abs(float(snap.get("moneybook_total") or 0) - before_total) < 0.5, \
        "moneybook_total 與 cash_total 應已同步（今日匯入已寫入）"

    snap["cash_source"] = {
        "type": "Moneybook 帳戶 CSV＋明細增量",
        "date": date.today().isoformat(),
        "note": (
            f"2026-12-03 帳戶 CSV（17 戶台幣活存 2,081,146）＋2026-12-04 明細現金增量 47,348"
            f"＝{after_sum:,.0f}。增量配置：{SALARY_ACC} +{SALARY_ADD:,}（12 月台電薪資）、"
            f"{INTEREST_ACC} +{INTEREST_ADD:,}（Richart 利息/回饋）。"
            "此分配為明細指名帳戶推定值，下次帳戶 CSV 匯入即覆蓋覆核。"
        ),
    }
    snap["cash_detail_fix_20261204"] = {
        "原因": "12/04 明細匯入只更新 cash_total/moneybook_total，未同步 cash_detail → 背離 47,348（notion_ingest 告警）",
        "修復": f"{SALARY_ACC} {old_salary:,.0f}→{old_salary + SALARY_ADD:,.0f}；"
                f"{INTEREST_ACC} {old_interest:,.0f}→{old_interest + INTEREST_ADD:,.0f}",
        "cash_detail_before": round(before_sum),
        "cash_detail_after": round(after_sum),
        "cash_total_未變": round(before_total),
        "待覆核": "下次 Moneybook 帳戶 CSV 匯入時，以實際帳戶水位覆蓋（不以此分配為長期真值）",
    }

    SNAP.write_text(json.dumps(snap, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"cash_detail: {before_sum:,.0f} → {after_sum:,.0f}｜cash_total {before_total:,.0f}（未變）")
    print(f"  {SALARY_ACC}: {old_salary:,.0f} → {cd[SALARY_ACC]:,.0f}")
    print(f"  {INTEREST_ACC}: {old_interest:,.0f} → {cd[INTEREST_ACC]:,.0f}")
    print(f"差額 check: cash_detail − cash_total = {after_sum - before_total:+,.0f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
