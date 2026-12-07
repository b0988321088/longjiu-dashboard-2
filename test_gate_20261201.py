#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_gate_20261201.py — A/B/C/E/F 修復驗收測試（2026-12-01）

覆蓋使用者指定的 8 個測試情境：
  1 LTV 51.13% ＋ 人工凍結        → 不得產生買進授權
  2 LTV 51.13% ＋ 已人工解凍      → 僅通過 LTV 閘門（其餘條件另行判定）
  3 LTV 53%                      → 停止加碼
  4 LTV 70%                      → 進入減碼處置
  5 人工凍結後 LTV 回落           → 仍維持凍結
  6 擔保池任一成分錯誤            → FAIL
  7 基金代號出現 XX 型            → 寫入拒絕
  8 現金別名不一致                → 檢查 FAIL

用法：python test_gate_20261201.py
退出碼：0 全過；1 有失敗
"""
from __future__ import annotations

import copy
import json
import sys

BASE = __file__.rsplit("\\", 1)[0].rsplit("/", 1)[0]
sys.path.insert(0, BASE)

import check_gate_integrity as C  # noqa: E402
import snapshot_guard as G  # noqa: E402
import sot_targets as st  # noqa: E402

SNAP0 = json.load(open(f"{BASE}/snapshot.json", encoding="utf-8"))


def _ltv_now(snap: dict) -> float:
    return float(st.pledge_ltv_detail(snap)["LTV_pct"])


def _set_ltv(snap: dict, target_pct: float) -> dict:
    """調整借款使 LTV 落在指定值（pool 不動，情境可控）。"""
    pool = float(st.pledge_ltv_detail(snap)["擔保品市值"])
    snap["fund_pledge_loan"] = int(round(pool * target_pct / 100.0))
    return snap


def _reset_checks() -> None:
    C.FAILS.clear()
    C.WARNS.clear()


RESULTS: list[tuple[str, str, bool, str]] = []


def case(name: str, expect: str):
    def deco(fn):
        try:
            detail = fn() or ""
            RESULTS.append((name, expect, True, detail))
        except AssertionError as e:
            RESULTS.append((name, expect, False, str(e)))
        except Exception as e:
            RESULTS.append((name, expect, False, f"{type(e).__name__}: {e}"))
        return fn

    return deco


@case("① LTV 未達停止線 ＋ 人工凍結", "不得產生買進授權")
def _():
    snap = copy.deepcopy(SNAP0)
    _set_ltv(snap, 51.13)
    snap["manual_freeze_state"] = {"frozen": True, "下令人": "使用者", "下令時間": "2026-11-16",
                                   "原因": "測試", "解凍授權": None}
    gate = st.investment_gate(snap)
    assert gate["ltv_leg"]["passed"] is True, f"LTV {_ltv_now(snap)}% 應通過 LTV 閘門"
    assert gate["買進授權"] is False, "人工凍結期間不得取得買進授權"
    assert any("人工凍結" in r for r in gate["不可買原因"]), "不可買原因須載明人工凍結"
    return f"LTV {_ltv_now(snap):.2f}%／凍結 → 買進授權 False"


@case("② LTV 未達停止線 ＋ 已人工解凍", "僅通過 LTV 閘門")
def _():
    snap = copy.deepcopy(SNAP0)
    _set_ltv(snap, 51.13)
    # 2026-12-07 修復：investment_gate 自 12/03 裁決 A 起要求解凍授權含裁決編號或政策選擇，
    # 故 helper 呼叫須帶裁決依據（此處用實際存在的授權 A-2026-12-03-1420）；斷言不變。
    snap["manual_freeze_state"] = st.clear_manual_freeze(SNAP0, "使用者", "測試解凍授權",
                                                         ruling_id="A-2026-12-03-1420")
    gate = st.investment_gate(snap)
    assert gate["ltv_leg"]["passed"] is True, "LTV 閘門應通過"
    assert gate["freeze_leg"]["passed"] is True, "解凍後凍結層應通過"
    assert (gate["freeze_leg"]["解凍授權"] or {}).get("授權人") == "使用者", "解凍授權須留紀錄"
    return (f"LTV {_ltv_now(snap):.2f}%／解凍 → LTV 層 True、"
            f"買進授權 {gate['買進授權']}（另受現金/還本層約束）")


@case("③ LTV 達 53% 政策停止線", "停止加碼")
def _():
    snap = _set_ltv(copy.deepcopy(SNAP0), 53.0)
    g = st.ltv_hard_gate(snap)
    assert g["passed"] is False, "LTV ≥53% 必須停止加碼"
    assert g["級別"] == "停止線", f"級別應為停止線（實際 {g['級別']}）"
    assert st.investment_gate(snap)["買進授權"] is False
    return f"LTV {_ltv_now(snap):.2f}% → {g['動作']}"


@case("④ LTV 達 70% 追繳參考", "進入減碼處置")
def _():
    snap = _set_ltv(copy.deepcopy(SNAP0), 70.0)
    g = st.ltv_hard_gate(snap)
    assert g["passed"] is False
    assert g["級別"] == "追繳", f"級別應為追繳（實際 {g['級別']}）"
    assert g["動作"] == "減碼處置", f"動作應為減碼處置（實際 {g['動作']}）"
    return f"LTV {_ltv_now(snap):.2f}% → {g['動作']}"


@case("⑤ 人工凍結後 LTV 回落", "仍維持凍結")
def _():
    snap = _set_ltv(copy.deepcopy(SNAP0), 45.0)
    snap["manual_freeze_state"] = {"frozen": True, "下令人": "使用者", "下令時間": "2026-11-16",
                                   "原因": "測試", "解凍授權": None}
    gate = st.investment_gate(snap)
    assert gate["ltv_leg"]["passed"] is True, "LTV 回落後 LTV 層應通過"
    assert gate["買進授權"] is False, "LTV 回落不得自動解凍 → 買進授權仍須 False"
    assert gate["freeze_leg"]["frozen"] is True, "凍結狀態必須持續"
    return f"LTV {_ltv_now(snap):.2f}%（已回落）＋凍結 → 買進授權仍 False"


@case("⑥ 擔保池任一成分錯誤", "FAIL")
def _():
    snap = copy.deepcopy(SNAP0)
    trace = snap["cathay_pledge_0911"]["擔保池_來源追溯"]
    first = [k for k in trace if not str(k).startswith("_")][0]
    trace[first]["金額"] = float(trace[first]["金額"]) + 500_000      # 人為錯誤
    _reset_checks()
    C.check_e(snap)
    assert C.FAILS, "成分被改動後檢查應 FAIL（Σ成分 ≠ 合計）"
    hit = [f for f in C.FAILS if "Σ成分" in f or "基金明細" in f]
    assert hit, f"應指出成分與總額/明細不一致（實際：{C.FAILS[:1]}）"
    return hit[0][:52]


@case("⑦ 基金代號出現 XX 型", "寫入拒絕")
def _():
    for bad in ("FJXX", "IDXX", "FAXX"):
        try:
            G.assert_clean_code(bad, "firstjin_detail.current_fund.code")
        except ValueError:
            continue
        raise AssertionError(f"代號 {bad} 應被拒絕寫入")
    ok = G.assert_clean_code("FJ33", "test")
    assert ok == "FJ33"
    return "FJXX／IDXX／FAXX 全數拒絕，正常代號放行"


@case("⑧ 現金別名不一致", "自動檢查並 FAIL")
def _():
    snap = copy.deepcopy(SNAP0)
    snap["bank_assets_moneybook"] = float(snap["cash_total"]) - 12_345
    _reset_checks()
    C.check_f(snap)
    assert C.FAILS, "別名不一致應 FAIL"
    hit = [f for f in C.FAILS if "bank_assets_moneybook" in f]
    assert hit, f"應指出別名不一致（實際：{C.FAILS[:1]}）"
    return hit[0][:52]


def main() -> int:
    print("=" * 74)
    print("🧪 A/B/C/E/F 修復驗收測試（8 情境）")
    print("=" * 74)
    width = max(len(n) for n, _, _, _ in RESULTS)
    for name, expect, ok, detail in RESULTS:
        mark = "✅" if ok else "❌"
        print(f"{mark} {name:<{width}}｜預期：{expect}")
        print(f"     結果：{detail}")
    fails = [r for r in RESULTS if not r[2]]
    print("-" * 74)
    print(f"合計 {len(RESULTS)} 項｜PASS {len(RESULTS) - len(fails)}｜FAIL {len(fails)}")
    if fails:
        print("❌ 有測試未通過")
        return 1
    print("✅ 全數通過")
    return 0


if __name__ == "__main__":
    sys.exit(main())
