#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""限額模式「三個再談閘門」複核（唯讀）。

2026-12-28 使用者核准：限額模式維持 SUSPENDED、不開新 grant；下一次複核＝2027-01-05。
提案的三個閘門全數成立才提請開新授權（state→ACTIVE_LIMITED＋新 grant_id，舊
A-2026-12-03-1420 作廢不動）：

  G1 現金總額 ≥ 2,500,000（基準＝data/cash_target_policy_20261223.json 的 basis；
     2026-12-28 使用者裁決 B 改為 cash_total 總現金基準，指定款 900,000 不再從達標扣除，
     但可動用（1,163,564）與指定款一律並列顯示）
  G2 質押 LTV ≤ 50.00%（距回凍線 52.00% 留 2pp 緩衝）
  G3 US30Y 收盤 < 5.20 並連續 5 日（與 monitor 顯示 5.20／行動 5.30 連 5 日同族；
     us30y_red 5.40 為紅線警示，觸發長債新增凍結，與 G3 各自獨立、AND 成立才解凍）

交互規則（2026-12-28 CIO 複審）：R1（LTV ≥ 52.8% 觸發式還本 300,000）觸發或已執行時
  → G1 進度暫停計算（還本造成現金下降不算退步），且不因質押池下跌而加碼。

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
    """回傳三閘門狀態（讀 snapshot／sot_targets 單一真值，不重算口徑）。

    G1 的達標基準一律走 sot_targets.cash_target_progress()（讀政策檔 basis：
    2026-12-28 使用者裁決 B → cash_total 總現金基準）；可動用／指定款一律並列顯示。
    """
    import sot_targets as st

    cash = float(snap.get("cash_total") or 0)
    try:
        _cp = st.cash_target_progress(snap)
    except Exception:
        _cp = {}
    _cur = float(_cp.get("current") or 0)
    _pct = _cp.get("pct")
    _basis = _cp.get("basis") or "unrestricted_cash"
    _blabel = _cp.get("basis_label") or ("現金總額" if _basis == "cash_total" else "可動用現金")
    _unres = float(_cp.get("unrestricted_cash") or 0)
    try:
        _cl = snap.get("cash_layers") or {}
        _rst = float((_cl.get("restricted_cash") or {}).get("total") or 0)
        _floor = float(((snap.get("thresholds_2026_0915") or {}).get("現金_twd") or {}).get("生活底線") or 0)
        _dry = max(0.0, _unres - _floor) if _floor else 0.0
    except Exception:
        _rst, _floor, _dry = 0.0, 0.0, 0.0
    _unres_pct = round(_unres / CASH_TARGET * 100, 1) if CASH_TARGET else None
    _dry_pct = round(_dry / CASH_TARGET * 100, 1) if CASH_TARGET else None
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
        {"id": "G1", "條件": f"{_blabel} ≥ {CASH_TARGET:,}（基準={_basis}；指定款 {_rst:,.0f} 僅並列）",
         "現值": round(_cur), "通過": _cur >= CASH_TARGET,
         "進度_pct": _pct, "基準": _basis,
         "並列": {"可動用": round(_unres), "可動用_pct": _unres_pct,
                  "指定款": round(_rst),
                  "保留口徑": round(_dry), "保留口徑_pct": _dry_pct},
         "備註": (f"缺口 {max(0.0, CASH_TARGET - _cur):,.0f}（{_blabel}基準 {_pct}%）"
                  f"｜並列：可動用 {_unres:,.0f}（{_unres_pct}%，已扣指定款 {_rst:,.0f}）"
                  f"／保留口徑 {_dry:,.0f}（{_dry_pct}%，＝可動用−生活底線 {_floor:,.0f}）")
         if _cur < CASH_TARGET else f"達標（{_blabel}基準）"},
        {"id": "G2", "條件": f"質押 LTV ≤ {LTV_MAX:.2f}%", "現值": ltv,
         "通過": bool(ltv is not None and ltv <= LTV_MAX),
         "備註": f"回凍線 52.00%，距 {round(52.0 - ltv, 2)}pp" if ltv else "LTV 無法取得（fail-closed）"},
        {"id": "G3", "條件": f"US30Y < {US30Y_MAX:.2f}（且未在紅線區間）",
         "現值": round(us, 3),
         "通過": bool(us and us < US30Y_MAX and red_streak == 0),
         "備註": (f"≥5.30 連續 {red_streak} 交易日（us30y_state.json）；門檻族：顯示 5.20／"
                  f"行動 5.30 連 5 日／紅線警示 5.40（長債新增凍結，獨立生效 → 與 G3 AND）")},
    ]
    return out


def main() -> int:
    snap = json.loads((BASE / "snapshot.json").read_text(encoding="utf-8"))
    gs = gates(snap)
    ok = all(g["通過"] for g in gs)
    r1_rule = "R1（LTV≥52.8% 觸發式還本 300,000）觸發或已執行時：G1 進度暫停計算，不因質押池下跌而加碼"
    if "--json" in sys.argv:
        print(json.dumps({"閘門": gs, "全數成立": ok, "R1_交互規則": r1_rule},
                         ensure_ascii=False, indent=1))
        return 0 if ok else 1
    print("限額模式複核（2026-12-28 核准：維持 SUSPENDED／不開新 grant）")
    for g in gs:
        mark = "✅" if g["通過"] else "❌"
        print(f"  {mark} {g['id']} {g['條件']}｜現值 {g['現值']}｜{g['備註']}")
    print(f"  交互規則：{r1_rule}")
    print("  結論：三閘門全數成立 → 可提請開新授權（仍須使用者核准，不自動解凍）"
          if ok else "  結論：未全數成立 → 維持 SUSPENDED（開新 grant 免談）")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
