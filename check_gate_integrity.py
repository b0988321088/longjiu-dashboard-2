#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""check_gate_integrity.py — A/B/C/E/F 修復驗收閘門（2026-12-01）

對應使用者 2026-12-01 核准的 P0＋P1 一次性修復驗收條件：
  A  LTV 閘門：單一決策函式＋獨立人工凍結狀態機；三道分離
  B  第一金標識：代號三處一致、歷史紀錄不動
  C  代號遮罩：只作用於顯示層，識別欄位不得被污染
  E  擔保池真值：總額＋各成分來源雙重驗證，任一成分不一致即 FAIL
  F  現金資料來源：別名一致、不得靠手動同步

用法：python check_gate_integrity.py [--json]
退出碼：0=全過；1=有 FAIL
"""
from __future__ import annotations

import json
import sys

BASE = __file__.rsplit("\\", 1)[0].rsplit("/", 1)[0]

FAILS: list[str] = []
WARNS: list[str] = []


def fail(msg: str) -> None:
    FAILS.append(msg)


def warn(msg: str) -> None:
    WARNS.append(msg)


def _load() -> dict:
    return json.load(open(f"{BASE}/snapshot.json", encoding="utf-8"))


def check_a(snap: dict) -> None:
    """A：三道閘門分離 + 人工凍結狀態機。"""
    import sot_targets as st

    try:
        gate = st.investment_gate(snap)
    except Exception as e:
        fail(f"A ③ investment_gate 無法計算：{type(e).__name__}: {e} → fail-closed")
        return
    for k in ("買進授權", "ltv_leg", "freeze_leg", "cash_leg", "valve_leg", "不可買原因"):
        if k not in gate:
            fail(f"A ① investment_gate 缺欄位 {k}（三道分離未落實）")
    # ① 三層不得混寫：買進授權 必須等於三層同時通過
    legs_ok = (bool((gate.get("ltv_leg") or {}).get("passed"))
               and bool((gate.get("freeze_leg") or {}).get("passed"))
               and bool((gate.get("cash_leg") or {}).get("passed"))
               and bool((gate.get("valve_leg") or {}).get("passed")))
    if bool(gate.get("買進授權")) != legs_ok:
        fail(f"A ① 買進授權({gate.get('買進授權')}) 與三道閘門不一致（應為 {legs_ok}）")
    # ② unfreeze_allowed 必須 = 條件閘門通過 AND 非人工凍結
    ug = snap.get("us30y_gate") or {}
    cond_ok = ug.get("條件閘門通過")
    if cond_ok is None:
        warn("A ② us30y_gate 缺『條件閘門通過』欄位（舊版輸出，重跑 sot_targets 後補齊）")
    else:
        expect = bool(cond_ok and not (gate.get("freeze_leg") or {}).get("frozen"))
        if bool(ug.get("unfreeze_allowed")) != expect:
            fail(f"A ② unfreeze_allowed({ug.get('unfreeze_allowed')}) ≠ 條件閘門通過({cond_ok}) "
                 f"AND 非凍結({not (gate.get('freeze_leg') or {}).get('frozen')}) → 解凍與買進授權混用")
    if ug.get("buy_authorized") is not None and bool(ug.get("buy_authorized")) != bool(gate.get("買進授權")):
        fail("A ② us30y_gate.buy_authorized 與 investment_gate.買進授權 不一致")
    # ③ 無買進授權時，交易計畫不得出現任何買入項目
    if not gate.get("買進授權"):
        plan = ((snap.get("rotation_recommendation") or {}).get("交易計畫") or [])
        buys = [p for p in plan
                if str(p.get("產業") or "") != "現金保留" and float(p.get("金額") or 0) > 0]
        if buys:
            fail(f"A ③ 無買進授權卻仍有 {len(buys)} 筆買入計畫"
                 f"（{buys[0].get('產業')} {buys[0].get('金額')}）→ 系統不得自行產生買進授權")
    # ④ 人工凍結狀態機合法性
    mf = st.manual_freeze_state(snap)
    if mf.get("frozen"):
        if not mf.get("下令人") or not mf.get("下令時間"):
            warn("A ④ 人工凍結缺下令人或下令時間（不影響 fail-closed，但無法追溯）")
    else:
        auth = mf.get("解凍授權") or {}
        if not auth.get("授權人") or not auth.get("授權時間"):
            fail("A ④ 已解除凍結但無明確解凍授權紀錄（授權人／時間）→ 不得自動解凍")
    # ⑤ LTV 僅硬否決：低於停止線時 ltv_leg 必須 passed（不得被階段標籤否決）
    ltv_leg = gate.get("ltv_leg") or {}
    try:
        _v, _stop = float(ltv_leg.get("LTV")), float(ltv_leg.get("停止線"))
        if _v < _stop and not ltv_leg.get("passed"):
            fail(f"A ⑤ LTV {_v}% < 停止線 {_stop}% 卻未通過 LTV 閘門（階段標籤不應否決）")
    except (TypeError, ValueError):
        fail("A ⑤ LTV 閘門缺 LTV/停止線 數值 → 無法驗證")
    # ⑥ 驗收期限單一來源（2026-12-09 CIO 18:30 質疑②修復）
    #    病根：裁決只寫進 us30y_gate.manual_freeze（派生欄），真值 manual_freeze_state 沒改，
    #          下次 update_data 就把派生欄蓋回舊期限 → 同一欄位兩份真值、下游讀到「今天到期」。
    #    本檢查強制：三處（真值／investment_gate.freeze_leg／snapshot.us30y_gate）必須一致。
    auth = (st.manual_freeze_state(snap).get("解凍授權") or {})
    if auth:
        _truth_due = auth.get("驗收期限")
        _ug_mf = ((ug.get("manual_freeze") or {}).get("解凍授權") or {})
        _fl_mf = ((gate.get("freeze_leg") or {}).get("解凍授權") or {})
        for _lbl, _val in (("us30y_gate.manual_freeze", _ug_mf.get("驗收期限")),
                           ("investment_gate.freeze_leg", _fl_mf.get("驗收期限"))):
            if _val != _truth_due:
                fail(f"A ⑥ 驗收期限雙寫不一致：真值 manual_freeze_state={_truth_due} vs {_lbl}={_val}"
                     f"（裁決只寫派生欄＝下次重算即被蓋回）")
        _n_truth = len(auth.get("調整紀錄") or [])
        for _lbl, _n in (("us30y_gate", len(_ug_mf.get("調整紀錄") or [])),
                         ("freeze_leg", len(_fl_mf.get("調整紀錄") or []))):
            if _n != _n_truth:
                warn(f"A ⑥ 調整紀錄筆數不一致：真值 {_n_truth} 筆 vs {_lbl} {_n} 筆"
                     f"（派生層需重跑 update_data）")
        if not auth.get("grant_效期狀態"):
            warn("A ⑥ 解凍授權未載 grant_效期狀態（效期制度待裁決 → 應明示，不得留空）")
    # ⑦ 風險緩衝現況同源（2026-12-09 修復）：散文段不得載數字，現況必須與閘門同源
    try:
        import re as _re
        _rc = snap.get("risk_cushion_plan") or {}
        if _rc:
            _bg = str(_rc.get("背景") or "")
            if _re.search(r"\d+(\.\d+)?pp", _bg) or "連 7 日" in _bg or "連 6 日" in _bg:
                fail(f"A ⑦ 風險緩衝背景仍在散文裡寫死舊數字：{_bg[:60]}…"
                     f"（數字一律放「現況」，由 risk_cushion_now 重算）")
            _now = _rc.get("現況") or {}
            if not _now:
                warn("A ⑦ 風險緩衝缺「現況」派生塊（重跑 update_data 後補齊）")
            else:
                _ltv_leg = gate.get("ltv_leg") or {}
                _pairs = [
                    ("US30Y_pct", _now.get("US30Y_pct"), ug.get("value")),
                    ("US30Y_紅線連續交易日", _now.get("US30Y_紅線連續交易日"), ug.get("red_line_streak_days")),
                    ("LTV_pct", _now.get("LTV_pct"), _ltv_leg.get("LTV")),
                    ("現金", _now.get("現金"), snap.get("cash_total")),
                ]
                for _k, _a, _b in _pairs:
                    if _a is None or _b is None:
                        continue
                    try:
                        if float(_a) != float(_b):
                            fail(f"A ⑦ 風險緩衝現況.{_k}={_a} 與真值 {_b} 不一致（現況未重算）")
                    except (TypeError, ValueError):
                        fail(f"A ⑦ 風險緩衝現況.{_k} 非數值（{_a!r}）→ 無法驗證")
                # 日期面：as_of 必須與閘門同源（字串比對，不轉 float）
                _as_now, _as_gate = _now.get("US30Y_as_of"), ug.get("as_of")
                if _as_now is not None and _as_gate is not None and str(_as_now) != str(_as_gate):
                    fail(f"A ⑦ 風險緩衝現況.US30Y_as_of={_as_now} 與閘門 {_as_gate} 不同源")
    except Exception as e:
        fail(f"A ⑦ 風險緩衝現況無法驗證：{type(e).__name__}: {e} → fail-closed")
    # ⑧ 風險緩衝裁決不變式（2026-12-09 使用者裁決）
    #    ① 第②層現金安全優先於第③層提前還債，且保險絲非強制、須過現金安全檢查
    #    ② 12/16 為最終驗收期限、不得順延，逾期降級 HOLD
    try:
        _rc2 = snap.get("risk_cushion_plan") or {}
        if _rc2:
            _ord = (_rc2.get("優先序裁決") or {})
            if "第②層" not in str(_ord.get("優先序") or ""):
                fail("A ⑧ 缺 2026-12-09 優先序裁決（第②層現金安全優先於第③層提前還債）")
            _l2 = _rc2.get("第2層_現金目標") or {}
            if "檢核日" not in str(_l2.get("期限性質") or ""):
                fail("A ⑧ 第②層現金目標未標示為檢核日（不得再當達標承諾）")
            if str(_l2.get("達標目標") or "") != "2027-03":
                fail(f"A ⑧ 第②層達標目標應為 2027-03（現 {_l2.get('達標目標')}）")
            _l3 = _rc2.get("第3層_保險絲") or {}
            if not isinstance(_l3.get("清償金額"), (int, float)):
                fail("A ⑧ 第③層保險絲缺清償金額 → 無法計算可執行上限")
            if "非強制" not in str(_l3.get("性質") or ""):
                fail("A ⑧ 第③層保險絲未標示非強制（提前還債不得視為強制動作）")
            # 保險絲可執行性必須與唯一判準一致；有阻擋原因卻標可執行＝FAIL
            _fu = st.risk_cushion_fuse_eligibility(snap)
            _now2 = _rc2.get("現況") or {}
            if _now2.get("保險絲_可執行") is not None and bool(_now2.get("保險絲_可執行")) != bool(_fu.get("可執行")):
                fail(f"A ⑧ 現況.保險絲_可執行({_now2.get('保險絲_可執行')}) 與檢查結果({_fu.get('可執行')}) 不一致")
            if _fu.get("阻擋原因") and bool(_fu.get("可執行")):
                fail("A ⑧ 保險絲有阻擋原因卻標示可執行 → 現金安全檢查被繞過")
            if float(_fu.get("可執行金額") or 0) > float(_fu.get("申請金額") or 0):
                fail("A ⑧ 保險絲可執行金額超過申請金額")
    except Exception as e:
        fail(f"A ⑧ 風險緩衝裁決不變式無法驗證：{type(e).__name__}: {e} → fail-closed")
    # ⑨ 最終驗收期限不得順延（12/09 裁決）
    try:
        _a = (st.manual_freeze_state(snap).get("解凍授權") or {})
        if _a:
            if "不得再次順延" not in str(_a.get("驗收期限性質") or ""):
                fail("A ⑨ 解凍授權未標示驗收期限為最終、不得順延")
            if not isinstance(_a.get("逾期處置"), dict) or "HOLD" not in json.dumps(_a.get("逾期處置"), ensure_ascii=False):
                fail("A ⑨ 缺逾期處置規則（12/16 未完成應自動降級 HOLD 並關閉本輪修復案）")
            # ⑩ 到期自動降級（12/09 裁決）：期限已過且無驗收完成紀錄 → fail-closed，
            #    效果等於 HOLD（本輪修復案關閉）；不得以改期限方式繞過（A ⑥ 會抓雙寫）。
            import datetime as _dt
            _due = str(_a.get("驗收期限") or "")
            if _due and _dt.date.today().isoformat() > _due and not _a.get("驗收完成"):
                fail(f"A ⑩ 驗收期限 {_due} 已過且查無驗收完成紀錄 → 依 12/09 裁決自動降級 HOLD、"
                     f"關閉本輪修復案（不得順延；重啟須新案、新範圍、獨立授權）")
    except Exception as e:
        fail(f"A ⑨ 驗收期限不變式無法驗證：{type(e).__name__}: {e} → fail-closed")


def check_b(snap: dict) -> None:
    """B：第一金識別三處一致。"""
    from snapshot_guard import contains_masked_code, is_masked_code

    cf = ((snap.get("firstjin_detail") or {}).get("current_fund") or {})
    code = str(cf.get("code") or "").strip()
    if not code:
        fail("B 第一金 current_fund.code 為空")
        return
    if is_masked_code(code):
        fail(f"B 第一金代號為遮罩值「{code}」→ 非真值")
    label = str(snap.get("firstjin_short_label") or "")
    fname = str(snap.get("firstjin_fund_name") or "")
    if code not in label:
        fail(f"B firstjin_short_label 未含代號「{code}」（現：{label[:40]}）")
    if not fname.startswith(code):
        fail(f"B firstjin_fund_name 未以代號「{code}」開頭（現：{fname[:40]}）")
    if "申請中" in fname or "T+4" in fname:
        fail(f"B firstjin_fund_name 仍載「申請中／T+4」字樣（轉換已完成）：{fname[:60]}")
    if contains_masked_code(fname):
        fail("B firstjin_fund_name 含 XX 型遮罩代號")


def check_c(snap: dict) -> None:
    """C：代號遮罩只作用於顯示層。"""
    from snapshot_guard import assert_no_masked_identity

    bad = assert_no_masked_identity(snap)
    for b in bad:
        fail(f"C 識別欄位污染：{b}")


def check_e(snap: dict) -> None:
    """E：擔保池總額＋成分來源雙重驗證。"""
    cp = snap.get("cathay_pledge_0911") or {}
    pool = cp.get("擔保池") or {}
    trace = cp.get("擔保池_來源追溯") or {}
    if not trace:
        fail("E 缺 擔保池_來源追溯 → 無法做成分級追溯")
        return
    items = {k: v for k, v in trace.items() if not str(k).startswith("_")}
    if not items:
        fail("E 擔保池_來源追溯 無任何成分")
        return
    total_items = 0
    for name, meta in items.items():
        amt = meta.get("金額")
        if not isinstance(amt, (int, float)):
            fail(f"E 成分「{name}」缺金額")
            continue
        total_items += float(amt)
        if not meta.get("來源"):
            fail(f"E 成分「{name}」缺來源（不可只給金額）")
        if not meta.get("更新日"):
            fail(f"E 成分「{name}」缺更新日（無法判斷新舊）")
        # 逐項對照 funds_cathay_breakdown（同一份國泰基金口徑）
        fb = snap.get("funds_cathay_breakdown") or {}
        key = str(name).replace(" ", "")[:4]
        matched = [(k, v) for k, v in fb.items() if key and key in str(k).replace(" ", "")]
        if not matched:
            fail(f"E 成分「{name}」在 funds_cathay_breakdown 找不到對應檔位（來源不可回溯）")
        else:
            _fk, _fv = matched[0]
            if abs(float(_fv) - float(amt)) > 1:
                fail(f"E 成分「{name}」金額 {float(amt):,.0f} ≠ 基金明細 {_fk} 的 {float(_fv):,.0f}")
    # 總額三重比對（Σ成分 = 擔保池.合計 = funds_cathay）
    head = pool.get("合計")
    if head is None:
        fail("E 擔保池.合計 缺失")
    elif abs(float(head) - total_items) > 1:
        fail(f"E Σ成分 {total_items:,.0f} ≠ 擔保池.合計 {float(head):,.0f}（成分與總額不一致）")
    fc = snap.get("funds_cathay")
    if fc is not None and head is not None and abs(float(fc) - float(head)) > 1:
        fail(f"E 擔保池.合計 {float(head):,.0f} ≠ funds_cathay {float(fc):,.0f}（雙真值未對齊）")


def check_f(snap: dict) -> None:
    """F：現金別名一致（單一來源派生）。"""
    import sot_targets as st

    total = snap.get("cash_total")
    if not isinstance(total, (int, float)):
        fail("F cash_total 缺失（權威來源不可判定）")
        return
    total = float(total)
    try:
        avail = float(st.allowable_cash(snap))
    except Exception as e:
        fail(f"F allowable_cash 無法計算：{type(e).__name__} → fail-closed")
        avail = None
    cl = snap.get("cash_layers") or {}
    if cl:
        if abs(float(cl.get("cash_total") or -1) - total) > 1:
            fail(f"F cash_layers.cash_total {cl.get('cash_total')} ≠ cash_total {total:,.0f}"
                 f"（手動同步殘留）")
        if avail is not None and abs(float(cl.get("unrestricted_cash") or -1) - avail) > 1:
            fail(f"F cash_layers.unrestricted_cash {cl.get('unrestricted_cash')} ≠ 派生可動用 "
                 f"{avail:,.0f}")
    else:
        warn("F cash_layers 缺失（無法驗證分層派生）")
    for alias in ("bank_assets_moneybook", "real_liquid_assets", "cash", "cash_available"):
        # 2026-12-03：cash_available 為 2026-10-08 殘值、已標 DEPRECATED（0 消費端、禁再消費、
        # 裁決保留原始值不刪），不得再當「活躍別名」比對；否則修復＝把廢棄殘值改寫成現值，
        # 違反保留原始值的裁決。改為跳過任何已標 DEPRECATED 的別名。
        if "DEPRECATED" in str(snap.get(alias + "_status") or "").upper():
            continue
        v = snap.get(alias)
        if isinstance(v, (int, float)) and abs(float(v) - total) > 1:
            fail(f"F 別名 {alias}={float(v):,.0f} ≠ cash_total {total:,.0f}")


def check_g(snap: dict) -> None:
    """G 限額模式（v2-20261201）：參數＝定稿值、四態一致、無硬編碼、無「可執行」誤導。"""
    import sot_targets as st
    from pathlib import Path as _P
    pol = snap.get("buy_limit_policy")
    if not isinstance(pol, dict) or not pol:
        fail("G 缺 buy_limit_policy（限額模式未初始化）")
        return
    want = {"月額度_twd": 37498, "單筆上限_twd": 10000, "月批數上限": 4,
            "機會額度_twd": 112447, "回凍_LTV_pct": 52.0}
    for k, v in want.items():
        try:
            got = float(pol.get(k))
        except Exception:
            fail(f"G 參數 {k} 非數值：{pol.get(k)!r}")
            continue
        if abs(got - float(v)) > 0.001:
            fail(f"G 參數 {k} = {got:,.2f}（定稿 {v:,.0f}）")
    if str(pol.get("state")) not in st.BUY_STATES:
        fail(f"G state 非法：{pol.get('state')!r}（限 {'/'.join(st.BUY_STATES)}）")
    bl = st.buy_limit_state(snap)
    gate = st.investment_gate(snap)
    leg = gate.get("limit_leg") or {}
    if leg.get("state") != bl["state"]:
        fail(f"G investment_gate.limit_leg.state={leg.get('state')} ≠ buy_limit_state={bl['state']}")
    if bl["state"] != "ACTIVE_LIMITED":
        if bl["單筆可下"] != 0:
            fail(f"G 非 ACTIVE_LIMITED（{bl['state']}）卻有可下額度 {bl['單筆可下']:,.0f}")
        if gate.get("買進授權"):
            fail(f"G 非 ACTIVE_LIMITED（{bl['state']}）卻買進授權 True")
    mf = snap.get("manual_freeze_state") or {}
    if mf.get("frozen") and bl["state"] != "FROZEN":
        fail(f"G frozen=true 但 state={bl['state']}（治理層未優先）")
    # 交易計畫：非 ACTIVE 時不得有非現金保留的買入金額
    if bl["state"] != "ACTIVE_LIMITED":
        for p in ((snap.get("rotation_recommendation") or {}).get("交易計畫") or []):
            if str(p.get("產業") or "") == "現金保留":
                continue
            if float(p.get("金額") or 0) > 0:
                fail(f"G 非 ACTIVE_LIMITED 卻有買入計畫：{p.get('產業')} {p.get('金額')}")
    # 單一寫入者：只有 sot_targets.py 可寫 buy_limit_policy.state
    root = _P(__file__).resolve().parent
    for fp in root.glob("*.py"):
        if fp.name in ("sot_targets.py",) or fp.name.startswith(("test_", "mb_apply_", "check_")):
            continue
        try:
            txt = fp.read_text(encoding="utf-8")
        except Exception:
            continue
        if "buy_limit_policy" in txt and ("['state'] =" in txt or '["state"] =' in txt):
            fail(f"G buy_limit_policy.state 出現第二寫入者：{fp.name}")
    # 無硬編碼額度（不得在產線程式寫死定稿數字）
    for name in ("sot_targets.py", "rotation_engine.py", "build_rebalance_dashboard.py"):
        fp = root / name
        if not fp.exists():
            continue
        txt = fp.read_text(encoding="utf-8")
        for bad in ("37498", "112447"):
            if bad in txt:
                fail(f"G {name} 硬編碼額度 {bad}（須讀 snapshot）")
    # 儀表板不得出現易誤讀為授權的「可執行」
    for name in ("rebalance_dashboard_%s.html" % _today_str(),
                 "rebalance_summary_%s.md" % _today_str()):
        fp = root / name
        if fp.exists():
            t = fp.read_text(encoding="utf-8")
            if "✅ 可執行" in t:
                fail(f"G {name} 仍出現「✅ 可執行」（易誤讀為已授權）")


def _today_str() -> str:
    from datetime import date
    return date.today().isoformat()


def main() -> int:
    snap = _load()
    for fn in (check_a, check_b, check_c, check_e, check_f, check_g):
        try:
            fn(snap)
        except Exception as e:
            fail(f"{fn.__name__} 執行例外：{type(e).__name__}: {e}")

    print("=" * 56)
    print("🔎 閘門完整性檢查（A/B/C/E/F/G｜2026-12-01 修復＋限額模式驗收）")
    print("=" * 56)
    for w in WARNS:
        print(f"  ⚠️ {w}")
    for f in FAILS:
        print(f"  ❌ {f}")
    if not FAILS:
        print("  ✅ A 三道閘門分離：LTV 合格 ≠ 投資解凍 ≠ 買進授權")
        print("  ✅ B 第一金標識三處一致（歷史紀錄未動）")
        print("  ✅ C 識別欄位無遮罩污染")
        print("  ✅ E 擔保池總額＋成分來源雙重驗證")
        print("  ✅ F 現金別名一致（單一來源派生）")
        print("  ✅ G 限額模式四態一致：參數＝定稿／單一寫入者／無硬編碼／無「可執行」誤導")
    print("-" * 56)
    print(f"結果：{'PASS' if not FAILS else 'FAIL'}（FAIL {len(FAILS)}／WARN {len(WARNS)}）")
    if "--json" in sys.argv:
        print(json.dumps({"fails": FAILS, "warns": WARNS}, ensure_ascii=False))
    return 0 if not FAILS else 1


if __name__ == "__main__":
    sys.exit(main())
