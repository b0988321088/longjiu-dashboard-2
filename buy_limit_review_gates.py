#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""限額模式「三個再談閘門」複核（唯讀）。

2026-12-28 使用者核准：限額模式維持 SUSPENDED、不開新 grant；下一次複核＝2027-01-05。
提案的三個閘門全數成立才提請開新授權（state→ACTIVE_LIMITED＋新 grant_id，舊
A-2026-12-03-1420 作廢不動）：

  G1 現金總額 ≥ 2,500,000（總水庫口徑，含指定款 900,000）
  G2 質押 LTV ≤ 50.00%（距回凍線 52.00% 留 2pp 緩衝）
  G3 US30Y 收盤 < 5.20 並連續 5 日（回到「貼線觀察」以下）

用法：python buy_limit_review_gates.py            # 印三閘門＋結論
      python buy_limit_review_gates.py --json     # 機器讀
"""
import json
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))

CASH_TARGET = 2_500_000
LTV_MAX = 50.0
US30Y_MAX = 5.20
US30Y_DAYS = 5


def gates(snap: dict) -> list:
    """回傳三閘門狀態（讀 snapshot／sot_targets 單一真值，不重算口徑）。"""
    import sot_targets as st

    cash = float(snap.get("cash_total") or 0)
    try:
        ltv = round(float(st.pledge_ltv_detail(snap).get("LTV_pct") or 0), 2)
    except Exception:
        ltv = None
    ug = snap.get("us30y_gate") or {}
    try:
        us = float(ug.get("value") or 0)
    except (TypeError, ValueError):
        us = 0.0
    # 連續 5 日以上的追蹤由 us30y_state.json 的 red_line_streak 承接（<5.20 時正常為 0）
    try:
        _st = json.loads((BASE / "us30y_state.json").read_text(encoding="utf-8"))
    except Exception:
        _st = {}
    red_streak = int(_st.get("red_line_streak") or 0)

    out = [
        {"id": "G1", "條件": f"現金總額 ≥ {CASH_TARGET:,}", "現值": cash,
         "通過": cash >= CASH_TARGET,
         "備註": f"缺口 {CASH_TARGET - cash:,.0f}" if cash < CASH_TARGET else "達標"},
        {"id": "G2", "條件": f"質押 LTV ≤ {LTV_MAX:.2f}%", "現值": ltv,
         "通過": bool(ltv is not None and ltv <= LTV_MAX),
         "備註": f"回凍線 52.00%，距 {round(52.0 - ltv, 2)}pp" if ltv else "LTV 無法取得（fail-closed）"},
        {"id": "G3", "條件": f"US30Y < {US30Y_MAX:.2f}（且未在紅線區間）",
         "現值": round(us, 3),
         "通過": bool(us and us < US30Y_MAX and red_streak == 0),
         "備註": f"≥5.30 連續 {red_streak} 交易日（連續天數以 us30y_state.json 為準）"},
    ]
    return out


def main() -> int:
    snap = json.loads((BASE / "snapshot.json").read_text(encoding="utf-8"))
    gs = gates(snap)
    ok = all(g["通過"] for g in gs)
    if "--json" in sys.argv:
        print(json.dumps({"閘門": gs, "全數成立": ok}, ensure_ascii=False, indent=1))
        return 0 if ok else 1
    print("限額模式複核（2026-12-28 核准：維持 SUSPENDED／不開新 grant）")
    for g in gs:
        mark = "✅" if g["通過"] else "❌"
        print(f"  {mark} {g['id']} {g['條件']}｜現值 {g['現值']}｜{g['備註']}")
    print("  結論：三閘門全數成立 → 可提請開新授權（仍須使用者核准，不自動解凍）"
          if ok else "  結論：未全數成立 → 維持 SUSPENDED（開新 grant 免談）")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
