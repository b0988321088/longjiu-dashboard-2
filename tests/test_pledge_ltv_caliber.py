#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""質押 LTV 口徑測試（2026-12-08 P1 修復）

背景（使用者 2026-12-07 裁決 P1）：
  LTV 應取「自算 vs 銀行 App」較保守（較高）值；self／App 原始值分欄保留不得覆蓋；
  並需有「兩值不一致」的測試。

本次修復前的病灶：
  `pledge_ltv_detail` 只在 App 值「新鮮（≤7 天）」時才納入 max → 截圖一過期，
  較高的 authoritative 值被丟掉，退回較低自算值（實例 51.13 → 50.87），
  風控判定方向錯誤地變寬鬆。

驗收重點：
  T2 是核心回歸（過期但較高的 App 值仍必須被採用），T3 反向確認
  「過期且較低的 App 值不得拉低 LTV」（避免低估風險），T5 驗保守性不變量。
"""
from __future__ import annotations

import copy
import datetime
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from sot_targets import pledge_ltv_detail, SOT_KEY  # noqa: E402

_base = json.loads((ROOT / "snapshot.json").read_text(encoding="utf-8"))
GRADES = _base[SOT_KEY]["ltv分級_pct"]
LOAN = 5_900_000.0
POOL = 11_597_258.0          # → 自算 50.87%
APP_HIGH = 51.13             # 銀行 App（2026-11-30）較保守值
APP_LOW = 49.00

RESULTS: list[tuple[bool, str, str]] = []


def chk(ok: bool, name: str, detail: object = "") -> None:
    RESULTS.append((bool(ok), name, str(detail)))
    print(f"{'✅ PASS' if ok else '❌ FAIL'}  {name}" + (f"　[{detail}]" if detail != "" else ""))


def make(loan: float = LOAN, pool: float = POOL,
         app_ltv: float | None = None, app_age_days: int | None = None,
         bank_maint: float | None = None) -> dict:
    """最小可用 snapshot：門檻取自真實 snapshot，不寫死政策數字。"""
    snap: dict = {SOT_KEY: {"ltv分級_pct": copy.deepcopy(GRADES)}}
    snap["fund_pledge_loan"] = loan
    snap["fund_breakdown_cathay"] = {"單池測試": pool}
    if app_ltv is not None:
        day = (datetime.date.today() - datetime.timedelta(days=int(app_age_days or 0))).isoformat()
        snap["ltv_stage_now"] = {"LTV_pct": app_ltv, "判定日": day}
        if bank_maint is not None:
            snap["ltv_stage_now"]["維持率_pct"] = bank_maint
            snap["ltv_stage_now"]["維持率_日期"] = day
    return snap


def main() -> int:
    print("=" * 78)
    print("質押 LTV 口徑測試（保守取值／分欄保留／stale 揭露）")
    print("=" * 78)

    # ── T1 App 新鮮且較高 → 採用 App ────────────────────────────────────────
    d1 = pledge_ltv_detail(make(app_ltv=APP_HIGH, app_age_days=1))
    chk(d1["LTV_pct"] == round(APP_HIGH, 2),
        "T1 App 新鮮且較高 → LTV_pct 取 App", f"{d1['LTV_pct']}%")
    chk(d1["LTV_來源"] == "bank_app" and d1["LTV_app_stale"] is False,
        "T1 來源標記 bank_app、未標 stale", f"{d1['LTV_來源']}｜stale={d1['LTV_app_stale']}")

    # ── T2 ★核心回歸：App 過期但較高 → 仍必須採用（修復前會退回 50.87）─────
    d2 = pledge_ltv_detail(make(app_ltv=APP_HIGH, app_age_days=8))
    chk(d2["LTV_pct"] == round(APP_HIGH, 2),
        "T2 App 過期但較高 → 仍取較保守的 App 值（不得退回自算）", f"{d2['LTV_pct']}%")
    chk(d2["LTV_來源"] == "bank_app(stale)" and d2["LTV_app_stale"] is True,
        "T2 過期仍採用必須標示 bank_app(stale)＋stale=True", f"{d2['LTV_來源']}｜stale={d2['LTV_app_stale']}")
    chk(d2["LTV_pct"] > d2["LTV_self_pct"],
        "T2 保守性：LTV_pct 高於自算（修復前此項為 False）",
        f"{d2['LTV_pct']} > {d2['LTV_self_pct']}")

    # ── T3 App 過期且較低 → 不得拉低 LTV ────────────────────────────────────
    d3 = pledge_ltv_detail(make(app_ltv=APP_LOW, app_age_days=8))
    chk(d3["LTV_pct"] == d3["LTV_self_pct"],
        "T3 App 過期且較低 → 取自算（不得低估風險）", f"{d3['LTV_pct']}%")
    chk(d3["LTV_來源"] == "self_calc" and d3["LTV_app_stale"] is True,
        "T3 來源 self_calc，但 stale=True 仍須揭露有過期截圖",
        f"{d3['LTV_來源']}｜stale={d3['LTV_app_stale']}")

    # ── T4 無 App 值 → 純自算 ───────────────────────────────────────────────
    d4 = pledge_ltv_detail(make())
    chk(d4["LTV_pct"] == d4["LTV_self_pct"] and d4["LTV_來源"] == "self_calc",
        "T4 無 App 值 → 純自算、來源 self_calc", f"{d4['LTV_pct']}%")
    chk(d4["LTV_app_stale"] is False and d4["LTV_app_pct"] is None,
        "T4 無 App 值不得誤標 stale", f"stale={d4['LTV_app_stale']}｜app={d4['LTV_app_pct']}")

    # ── T5 分欄不覆蓋原始值 ＋ 保守性不變量（全情境）────────────────────────
    for tag, d, app_in in (("T1", d1, APP_HIGH), ("T2", d2, APP_HIGH),
                           ("T3", d3, APP_LOW), ("T4", d4, None)):
        chk(d["LTV_self_pct"] == round(LOAN / POOL * 100, 2),
            f"T5{tag} 自算原始值未被覆蓋", f"{d['LTV_self_pct']}%")
        chk(d["LTV_app_pct"] == (round(app_in, 2) if app_in is not None else None),
            f"T5{tag} App 原始值未被覆蓋", f"{d['LTV_app_pct']}")
        chk(float(d["LTV_pct"]) >= float(d["LTV_self_pct"]),
            f"T5{tag} 不變量：LTV_pct ≥ LTV_self_pct", f"{d['LTV_pct']} ≥ {d['LTV_self_pct']}")

    # ── T6 逾政策停止線 → 通過=False、不得加碼 ──────────────────────────────
    d6 = pledge_ltv_detail(make(pool=11_000_000.0, app_ltv=APP_HIGH, app_age_days=8))
    chk(d6["LTV_pct"] > d6["政策停止線_pct"] and d6["通過"] is False,
        "T6 逾停止線 → 通過=False", f"LTV {d6['LTV_pct']}% > {d6['政策停止線_pct']}%")
    chk(d6["加碼許可"] is False, "T6 逾停止線 → 加碼許可 False", d6["加碼許可"])

    # ── T7 警戒階段（現況）→ 不加碼、距停止線為正 ───────────────────────────
    chk(d2["階段"] == "警戒" and d2["加碼許可"] is False,
        "T7 現況（51.13%）階段＝警戒、不加碼", f"{d2['階段']}｜{d2['加碼許可']}")
    chk(0 < float(d2["距停止線_pct"]) < 5,
        "T7 距停止線為正且合理", f"{d2['距停止線_pct']}pp")

    # ── T8 fail-closed：缺本金／缺擔保品 → KeyError ─────────────────────────
    for name, bad in (("缺 fund_pledge_loan", {SOT_KEY: {"ltv分級_pct": copy.deepcopy(GRADES)},
                                             "fund_breakdown_cathay": {"x": POOL}}),
                      ("缺 fund_breakdown_cathay", {SOT_KEY: {"ltv分級_pct": copy.deepcopy(GRADES)},
                                                    "fund_pledge_loan": LOAN}),
                      ("擔保品合計 ≤0", {SOT_KEY: {"ltv分級_pct": copy.deepcopy(GRADES)},
                                       "fund_pledge_loan": LOAN,
                                       "fund_breakdown_cathay": {"x": 0}})):
        try:
            pledge_ltv_detail(bad)
            chk(False, f"T8 {name} → 應 raise KeyError", "未拋錯")
        except KeyError as exc:
            chk(True, f"T8 {name} → fail-closed（KeyError）", str(exc)[:40])

    # ── T9 維持率雙標（2026-12-08 裁決 C-2：銀行通知與自算必須同時標注）────────
    _d = pledge_ltv_detail(make(app_ltv=51.13, app_age_days=8, bank_maint=195.57))
    _exp_self = POOL / LOAN * 100          # 維持率＝池值÷借款；LTV 才是 LOAN/POOL
    chk(abs(_d["維持率_自算_pct"] - _exp_self) < 0.01,
        "T9 維持率_自算＝池值÷借款（當日淨值口徑）",
        f"{_d['維持率_自算_pct']} vs {_exp_self:.2f}")
    chk(_d.get("維持率_App_pct") is not None
        and abs(_d["維持率_App_pct"] - 10000.0 / 51.13) < 0.01,
        "T9 維持率_App＝LTV 倒數（銀行估值口徑）", _d.get("維持率_App_pct"))
    chk(_d.get("維持率_銀行通知_pct") == 195.57,
        "T9 銀行通知原值必須原樣保留（不得改精度或覆蓋）",
        _d.get("維持率_銀行通知_pct"))
    chk(abs(_d["維持率_差異_pp"]) < 2,
        "T9 兩口徑差異以 pp 表示且量級合理", _d["維持率_差異_pp"])

    # ── T10 補截圖提醒門檻（裁決 C：不是每天亮）──────────────────────────
    chk(pledge_ltv_detail(make(app_ltv=51.13, app_age_days=8))["需補截圖提醒"] is False,
        "T10 gap 0.26pp／8 天 → 不提醒", None)
    chk(pledge_ltv_detail(make(app_ltv=51.13, app_age_days=31))["需補截圖提醒"] is True,
        "T10 超過 30 天 → 提醒", None)
    chk(pledge_ltv_detail(make(app_ltv=52.50, app_age_days=2))["需補截圖提醒"] is True,
        "T10 偏差 >0.5pp → 提醒", None)
    chk(pledge_ltv_detail(make())["需補截圖提醒"] is True,
        "T10 完全無截圖 → 提醒", None)

    print("=" * 78)
    ok = sum(1 for r in RESULTS if r[0])
    print(f"合計 {len(RESULTS)} 項｜PASS {ok}｜FAIL {len(RESULTS) - ok}")
    print("=" * 78)
    return 0 if ok == len(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
