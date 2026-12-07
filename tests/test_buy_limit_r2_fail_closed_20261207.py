#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tests/test_buy_limit_r2_fail_closed_20261207.py — R2 風控基準 fail-closed 驗收

對應使用者 2026-12-07 裁決 C（治理修復）與計畫第 5 節四項驗證：
  ① 基準缺失確實 fail-closed（None／""／0／不可解析 → SUSPENDED 且 reasons 含 R2）
  ② 基準有效不誤觸發（實測現值：池 11,597,258 ＝ 基準 → ACTIVE_LIMITED、reasons 不含 R2）
  ③ 來源與日期可追溯（基準日／baseline_source 非空，且與 funds_cathay_total_20261203 一致）
  ④ 基準不被自動覆寫（tripwire：基準池值／基準日／immutable 逐項釘死）

單一突變原則：每個案例只改一個欄位，其餘沿用真實 snapshot。
執行：python tests/test_buy_limit_r2_fail_closed_20261207.py
回傳碼：0 = 全部通過；1 = 有項目失敗
"""
from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import sot_targets as st  # noqa: E402

SNAP = json.loads((ROOT / "snapshot.json").read_text(encoding="utf-8"))

R2_MISSING = "R2 基準池值缺失（fail-closed：風控基準未建立，禁止新增買進）"
R2_POOL_NA = "R2 池值無法取得（fail-closed）"
R2_BAD = "R2 基準池值無法解析（fail-closed）"

# tripwire 釘死值（裁決 C｜2026-12-07）：刻意寫死，任何自動覆寫都會讓本檔 FAIL
BASE_LOCK = 11597258.0
BASE_DATE_LOCK = "2026-12-03"

results: list[tuple[str, bool, str]] = []


def ck(name: str, ok: bool, note: str = "") -> None:
    results.append((name, bool(ok), note))
    print(("✅ " if ok else "❌ ") + name + (f"｜{note}" if note else ""))


def fixture(**policy_overrides) -> dict:
    """真實 snapshot 複製，只針對 buy_limit_policy 做單一突變。"""
    s = copy.deepcopy(SNAP)
    s.setdefault("buy_limit_policy", {}).update(policy_overrides)
    return s


def r2_of(reasons: list) -> list:
    return [r for r in reasons if str(r).startswith("R2")]


def case_missing(label: str, value) -> None:
    s = fixture(基準池值=value)
    reasons = st.buy_limit_suspend_reasons(s)
    bl = st.buy_limit_state(s)
    ok = (R2_MISSING in reasons) and bl["state"] == "SUSPENDED" and bl["單筆可下"] == 0
    ck(f"① {label} → fail-closed SUSPENDED", ok,
       f"state={bl['state']}／R2={r2_of(reasons)}／單筆可下={bl['單筆可下']}")


def main() -> int:
    print("=" * 74)
    print("🧪 R2 風控基準 fail-closed 驗收（裁決 C｜2026-12-07）")
    print("=" * 74)

    # ① 基準缺失 → fail-closed
    case_missing("基準池值 None", None)
    case_missing("基準池值 0", 0)
    case_missing("基準池值 空字串", "")

    s = fixture(基準池值="not-a-number")
    reasons = st.buy_limit_suspend_reasons(s)
    bl = st.buy_limit_state(s)
    ck("① 基準池值不可解析 → fail-closed SUSPENDED",
       R2_BAD in reasons and bl["state"] == "SUSPENDED",
       f"state={bl['state']}／R2={r2_of(reasons)}")

    # ① 池值不可取得
    for label, val in (("池值 None", None), ("池值 0", 0)):
        s = fixture()
        s["funds_cathay"] = val
        reasons = st.buy_limit_suspend_reasons(s)
        bl = st.buy_limit_state(s)
        ck(f"① {label} → 池值無法取得 fail-closed",
           R2_POOL_NA in reasons and bl["state"] == "SUSPENDED",
           f"state={bl['state']}／R2={r2_of(reasons)}")

    # 正常分支：告警文字與舊版一致（不得因改版而漂移）
    base = float(SNAP["buy_limit_policy"]["基準池值"])
    s = fixture()
    s["funds_cathay"] = round(base * 0.97, 2)
    reasons = st.buy_limit_suspend_reasons(s)
    want = f"R2 池 {round(base * 0.97, 2):,.0f} < 基準 {base:,.0f}×0.98"
    ck("① 池 < 基準×0.98 → 觸發且告警文字不變", want in reasons,
       f"R2={r2_of(reasons)}")

    # ② 現值（池＝基準）不誤觸發
    real = st.buy_limit_state(SNAP)
    other = [r for r in real["suspend_reasons"] if not str(r).startswith("R2")]
    ck("② 實測現值：reasons 不含 R2", not r2_of(real["suspend_reasons"]),
       f"state={real['state']}／suspend_reasons={real['suspend_reasons']}")
    ck("② 實測現值（池＝基準）→ ACTIVE_LIMITED",
       real["state"] == "ACTIVE_LIMITED" and not other,
       f"state={real['state']}／其他原因={other}")

    # ③ 來源與日期可追溯
    pol = SNAP["buy_limit_policy"]
    d3 = SNAP.get("funds_cathay_total_20261203")
    ck("③ 基準日／baseline_source 皆非空",
       bool(pol.get("基準日")) and bool(pol.get("baseline_source")),
       f"基準日={pol.get('基準日')}／source={pol.get('baseline_source')}")
    ck("③ 基準池值 == funds_cathay_total_20261203",
       float(pol.get("基準池值") or 0) == float(d3 or 0),
       f"基準={pol.get('基準池值')}／20261203={d3}")

    # ④ tripwire：基準不被自動覆寫
    ck("④ tripwire 基準池值 == 11,597,258.0",
       float(pol.get("基準池值") or 0) == BASE_LOCK, f"{pol.get('基準池值')!r}")
    ck("④ tripwire 基準日 == 2026-12-03",
       str(pol.get("基準日")) == BASE_DATE_LOCK, f"{pol.get('基準日')!r}")
    ck("④ tripwire baseline_immutable == True",
       pol.get("baseline_immutable") is True, f"{pol.get('baseline_immutable')!r}")

    # 治理紅線：本輪修復不得自行創造買進授權欄位（state 由既有 grant 決定，不由本修復改寫）
    added = [k for k in ("買進授權", "buy_authorized") if k in pol]
    ck("治理：修復未新增買進授權欄位", not added,
       f"buy_limit_policy 內授權欄={added or '無'}")
    ck("治理：grant 未延長（驗收期限僅調整為 2026-12-09）",
       SNAP["manual_freeze_state"]["解凍授權"].get("驗收期限") == "2026-12-09"
       and SNAP["manual_freeze_state"]["解凍授權"].get("授權時間")
       == "2026-12-03T14:20:27+08:00",
       f"期限={SNAP['manual_freeze_state']['解凍授權'].get('驗收期限')}／"
       f"授權時間={SNAP['manual_freeze_state']['解凍授權'].get('授權時間')}")

    passed = sum(1 for _, ok, _ in results if ok)
    print("-" * 74)
    print(f"合計 {len(results)} 項｜PASS {passed}｜FAIL {len(results) - passed}")
    fails = [n for n, ok, _ in results if not ok]
    if fails:
        print(f"❌ 未過：{fails}")
    return 0 if not fails else 1


if __name__ == "__main__":
    sys.exit(main())
