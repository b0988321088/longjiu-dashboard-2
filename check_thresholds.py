#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""check_thresholds.py — 門檻單一真值（SoT）一致性檢查（2026-09-15 INC-187）

背景：門檻曾散落 7 處（各腳本硬編碼），其中 4 處是 7-8 月舊口徑，
      造成「同一件事兩套值」與「假警報／漏警報」（實踩：債券目標 15 vs 25、
      LTV 安全值 35% vs 現行 53%、美股減碼 33% vs 40%）。
規則：所有門檻一律讀 snapshot.thresholds_2026_0915；本檢查負責
      ① 確認 SoT 存在且欄位齊全
      ② 確認各消費端程式真的有引用 SoT（不是口頭說要讀）
      ③ 掃描全庫殘留的舊門檻字面（擋 patch over patch）
用法：python check_thresholds.py                # 全檢（有違規 exit 1）
      python check_thresholds.py --sot-only    # 只驗 SoT／消費端／舊字面／口徑（產報「前」跑）
      python check_thresholds.py --report-only # 只驗已產出日報的基金部位行（產報「後」跑）
INC-238：日報渲染行比對讀的是磁碟上的日報檔，只能排在產報之後；排前面會拿上一輪日報
        對本輪 snapshot → 基金群組值一變動就必假失敗（且訊息誤導成「疑似又用反推」）。
"""
from __future__ import annotations
import json
import re
import sys
from pathlib import Path

import fund_caliber as _fcal  # 2026-10-12 基金市值口徑單一來源（鉅亨權威值）；別名避開本檔既有區域變數 _fc

BASE = Path(__file__).resolve().parent
SOT_KEY = "thresholds_2026_0915"

REQUIRED_SECTIONS = ["桶目標_pct", "動作階梯_pp", "單桶硬上限_pct", "減碼可執行性",
                     "風險煞車", "ltv分級_pct", "美元曝險_pct", "現金_twd", "避險衛星_pct"]

# 消費端必須引用 SoT 的程式
CONSUMERS = ["allocation_alert.py", "debt_restructure_tracker.py", "institutional_flow.py",
             "build_rebalance_dashboard.py", "build_penetration_report.py"]

# 已退役的舊門檻字面（掃到即視為殘留）
LEGACY_PATTERNS = [
    (r'"債券"\s*:\s*15\b', "舊桶目標 債券15%（現行 25%）"),
    (r'"現金/安全網"\s*:\s*15\b', "舊桶目標 現金15%（現行 5% + 現金底線制）"),
    (r'"防守型配息"\s*:\s*20\b', "舊桶目標 防守20%（現行 30%）"),
    (r'安全值\s*≤\s*35%', "舊 LTV 安全值 35%（現行 綠≤45／黃≤53／追繳70）"),
    (r'完成後\s*20\.4%', "8 月預估 LTV 20.4%（已失效）"),
    (r'us_ratio\s*>\s*33\b', "舊美股門檻 33%（現行 單桶硬上限 40%）"),
    (r'DEVIATION_TOLERANCE_PP\s*=\s*10\b', "舊容忍帶 10pp（現行導流 6pp）"),
    (r'LTV[^\n]{0,20}≥\s*0\.3[58]\b', "舊 LTV 門檻 35%/38%（現行 45/53）"),
]
SKIP_DIRS = {".git", "data", "cache", "node_modules", "__pycache__"}
SKIP_NAME = re.compile(r"^(_|snapshot_|snapshot\.|.*_archive|.*\.bak|.*backup|.*stale)")


_MODE_LABEL = {"all": "全檢", "sot": "SoT／口徑", "report": "日報口徑"}


def _mode_name() -> str:
    """執行模式（2026-09-22 INC-238）：--sot-only／--report-only／預設全檢。"""
    _a = sys.argv[1:]
    if "--report-only" in _a:
        return "report"
    if "--sot-only" in _a:
        return "sot"
    return "all"


def check_daily_report_row(snap: dict, errs: list[str]) -> str:
    """驗證「已產出」日報的基金部位行＝明細口徑且閉合（2026-09-15 INC-188）。

    回傳 "ok"／"no-report"（日報檔不存在）／"no-row"（找不到該行，格式可能已變）。
    ⚠️ INC-238：本檢查讀的是磁碟上既有的 daily_report_v2_<today>.html，**只能在日報產出後執行**；
       排在產報之前 = 拿上一輪日報比對本輪 snapshot → 基金群組值一動就必假失敗。
    """
    _fb = snap.get("funds_breakdown") or {}

    def _grp(_name):
        return sum(float(v) for k, v in (_fb.get(_name) or {}).items() if k != "note")

    # 2026-10-12 總收尾（TD-20261012-26 根因）：鉅亨值改取「平台帳戶總覽」權威（見 fund_caliber.py）。
    # 舊寫法直接加總逐檔字典 —— 自由Pay 逐檔在明細未提供時會停更（10/08 497,695 vs 10/12 495,171
    # 差 2,524），拿舊值當真值會讓日報行與門檻檢查每晚假 FAIL。
    _ju, _ca = _fcal.heng_total(snap), _grp("國泰直購")
    import datetime as _dt
    _rep = BASE / f"daily_report_v2_{_dt.date.today().isoformat()}.html"
    if not _rep.exists():
        return "no-report"
    _h = _rep.read_text(encoding="utf-8", errors="replace")
    _m = re.search(r"基金總市值\s*<strong>([\d,]+)\s*TWD</strong>[^\n]{0,200}?鉅亨網\s*<strong>([\d,]+)</strong>[^\n]{0,80}?國泰基金\s*<strong>([\d,]+)</strong>", _h)
    if not _m:
        return "no-row"
    _z, _x, _y = (int(g.replace(",", "")) for g in _m.groups())
    if abs(_x - _ju) > 1 or abs(_y - _ca) > 1:
        errs.append(f"日報基金部位口徑不符明細：鉅亨 {_x:,}（應 {_ju:,.0f}）／國泰 {_y:,}（應 {_ca:,.0f}）"
                    f" — 疑似又用反推（總值−國泰）")
    elif _x + _y != _z:
        errs.append(f"日報基金部位行不閉合：鉅亨 {_x:,} + 國泰 {_y:,} ＝ {_x+_y:,} ≠ 表頭總值 {_z:,}")
    else:
        print(f"✅ 日報基金部位行：明細口徑且閉合 {_x:,} + {_y:,} = {_z:,}")
    # 已不在 snapshot 的停泊/標的不得出現在該行（實例：MMF 500萬已轉 B11）
    _seg = _h[_m.start():_m.start() + 400]
    for _tok in ("MMF", "貨幣基金"):
        if _tok in _seg and not any(_tok in str(k) for k in _fb.get("國泰直購", {})):
            errs.append(f"日報基金部位行仍描述「{_tok}」停泊，但 snapshot 國泰直購已無該標的（字樣需同步）")

    # 2026-09-29 CIO major：日報「可動用流動資金」不得等於現金真值（指定用途款不得當可動用）。
    # 這條斷言抓的是「顯示端拿不到 restricted_cash 就當 0」的靜默失敗（regenerate_report.py 路徑曾中招）。
    try:
        from sot_targets import restricted_cash as _rst_fn
        _rst = _rst_fn(snap)
    except Exception:
        _rst = float(((snap.get("restricted_cash") or {}) or {}).get("金額") or 0)
    if _rst > 0:
        _cash_all = float(snap.get("cash_total") or 0)
        _avail = max(0.0, _cash_all - _rst)
        if f"可動用流動資金 {_cash_all:,.0f}" in _h:
            errs.append(f"日報「可動用流動資金」＝現金真值 {_cash_all:,.0f}（未扣指定用途款 {_rst:,.0f}，應為 {_avail:,.0f}）")
        elif f"可動用流動資金 {_avail:,.0f}" not in _h:
            errs.append(f"日報缺「可動用流動資金 {_avail:,.0f}」字樣（口徑缺漏或格式已變）")
        else:
            print(f"✅ 日報可動用流動資金口徑：{_avail:,.0f}（真值 {_cash_all:,.0f} − 指定用途款 {_rst:,.0f}）")
    return "ok"


def _summarize(mode: str, errs: list[str], rep_status: str = "") -> int:
    print("=" * 50)
    print(f"  門檻 SoT 一致性檢查（check_thresholds.py｜{_MODE_LABEL.get(mode, mode)}）")
    print("=" * 50)
    if errs:
        for e in errs:
            print(f"❌ {e}")
        print(f"\n❌ 檢查未通過（{len(errs)} 項）")
        return 1
    if mode != "report":
        print(f"✅ SoT 完整（{len(REQUIRED_SECTIONS)} 區塊）")
        print(f"✅ 消費端 {len(CONSUMERS)} 支皆引用 {SOT_KEY}")
        print("✅ 無舊門檻字面殘留")
    if mode != "sot":
        _msg = {"ok": "✅ 日報基金部位行：明細口徑且閉合",
                "no-report": "⏭️  日報檔不存在 → 未驗渲染行",
                "no-row": "⚠️ 日報找不到基金部位行（格式變了？未驗）"}
        print(_msg.get(rep_status, "⏭️  日報渲染行未驗"))
    return 0


def main() -> int:
    _mode = _mode_name()
    # --report-only：只驗日報渲染行（產報後跑），其餘區塊不適用（它們與日報無關）
    if _mode == "report":
        try:
            snap = json.loads((BASE / "snapshot.json").read_text(encoding="utf-8"))
        except Exception as e:
            print(f"❌ snapshot.json 無法解析：{e}")
            return 1
        errs: list[str] = []
        return _summarize(_mode, errs, check_daily_report_row(snap, errs))
    errs: list[str] = []
    warns: list[str] = []
    _rep_status = ""

    # ① SoT 存在且欄位齊全
    try:
        snap = json.loads((BASE / "snapshot.json").read_text(encoding="utf-8"))
    except Exception as e:
        print(f"❌ snapshot.json 無法解析：{e}")
        return 1
    sot = snap.get(SOT_KEY)
    if not isinstance(sot, dict):
        errs.append(f"snapshot 缺 {SOT_KEY}（門檻 SoT 未建立）")
        sot = {}
    for sec in REQUIRED_SECTIONS:
        if sec not in sot:
            errs.append(f"{SOT_KEY}.{sec} 缺漏")
    # 桶目標 = penetration.targets 需一致（同一件事不得兩套值）
    _bt = sot.get("桶目標_pct") or {}
    _tg = (snap.get("penetration") or {}).get("targets") or {}
    for _k, _pk in [("台股市值型", "台股市值型目標"), ("美股市值型", "美股市值型目標"),
                    ("防守型配息", "配息型目標"), ("債券", "債券型目標"), ("現金", "現金目標")]:
        if _k in _bt and _pk in _tg and float(_bt[_k]) != float(_tg[_pk]):
            errs.append(f"桶目標不一致：SoT {_k}={_bt[_k]} vs penetration.targets.{_pk}={_tg[_pk]}")

    # ②b 雙維度派生欄自洽（2026-09-29 INC-255：組成改了、合計沒同步 → 反推 % 與全系統不一致）
    try:
        _dd = (snap.get("dual_dimension_metric") or {}).get("防禦維度") or {}
        _comp = _dd.get("組成") or {}
        if _comp:
            _s = sum(float(v) for v in _comp.values())
            _t = float(_dd.get("合計") or 0)
            if abs(_s - _t) > 1:
                errs.append(f"雙維度防禦維度：Σ組成 {_s:,.0f} ≠ 合計 {_t:,.0f}（派生欄未同步）")
            else:
                print(f"✅ 雙維度防禦維度自洽：Σ組成 = 合計 {_s:,.0f}")
    except (TypeError, ValueError) as e:
        errs.append(f"雙維度防禦維度欄位無法解析：{e}")

    # ②c 負債月息口徑自洽（2026-09-30 使用者核准動態化：利息項禁寫死，三項相加必等動態值與合計）
    try:
        from sot_targets import liability_interest as _li_fn   # noqa: E402
        _li = _li_fn(snap)
        _mfe = snap.get("monthly_fixed_expense") or {}
        _lk = ("保單借貸利息", "券商質押利息", "基金質押利息")
        _mfe_int = sum(float(_mfe.get(k) or 0) for k in _lk)
        # 同源斷言（2026-09-30 CIO minor）：保單借貸餘額兩欄不得漂移（報表標籤與利息各讀一處）
        _lb_pol = float((snap.get("liabilities_build_up") or {}).get("保單借貸") or 0)
        _top_pol = float(snap.get("policy_pledge_loan") or 0)
        # 2026-10-04 P0（CIO 七審 bip 延期條件①）：mortgage_cathay_rate 必須存在 →
        # 使 build_investment_performance.py `or dl["rate"]`（寫死 0.026）的 fallback 永遠不可達。
        # 凍結期保護（PEND-20261004-07）：此鍵一缺，績效引擎就會以 0.026 編造月息且不會大聲失敗。
        if snap.get("mortgage_cathay_rate") in (None, ""):
            errs.append("snapshot 缺 mortgage_cathay_rate：績效引擎 build_investment_performance 的 "
                        "0.026 fallback 將變為可達（PEND-20261004-07 凍結期保護條件，禁止缺鍵）")
        if abs(_lb_pol - _top_pol) > 1:
            errs.append(f"保單借貸餘額不同源：liabilities_build_up.保單借貸 {_lb_pol:,.0f} ≠ policy_pledge_loan {_top_pol:,.0f}")
        if _li.get("合計") is None:
            # 2026-10-04 P0（PEND-20261004-02）：缺利率 → 無法驗證，不得以預設利率算出的值混充
            errs.append(f"負債月息無法計算：liabilities_build_up 缺利率鍵 {_li.get('_缺真值')}"
                        "（禁以預設利率 4.0/3.92/2.65% 頂替；請補真值後重跑）")
        elif abs(_mfe_int - float(_li["合計"])) > 1:
            errs.append(f"月支出利息口徑不一致：monthly_fixed_expense 三項 {_mfe_int:,.0f} ≠ sot_targets 動態值 {_li['合計']:,.0f}")
        else:
            print(f"✅ 負債月息自洽：保單 {_li['保單借貸利息']:,} + 券商 {_li['券商質押利息']:,} + 基金質押 {_li['基金質押利息']:,} = {_li['合計']:,}")
        _lines = sum(float(_mfe.get(k) or 0) for k in ("生活支出", "醫療_常態回診", "房貸_永豐", "房貸_國泰", *_lk))
        if abs(_lines - float(_mfe.get("合計") or 0)) > 1:
            errs.append(f"monthly_fixed_expense 分項相加 {_lines:,.0f} ≠ 合計 {_mfe.get('合計')}")
        if abs(float(snap.get("monthly_expense") or 0) - float(_mfe.get("合計") or 0)) > 1:
            errs.append(f"monthly_expense {snap.get('monthly_expense')} ≠ monthly_fixed_expense.合計 {_mfe.get('合計')}")
        _sc = (snap.get("sabbatical_checklist") or {}).get("記錄") or {}
        _last = _sc.get(sorted(_sc.keys())[-1]) if _sc else None
        if isinstance(_last, dict) and _last.get("每月負債成本") is not None:
            if abs(float(_last["每月負債成本"]) - float(_li["合計"])) > 1:
                errs.append(f"留停記錄.每月負債成本 {_last['每月負債成本']} ≠ 動態值 {_li['合計']}（請重跑 sabbatical_checklist_update.py）")
    except (TypeError, ValueError) as e:
        errs.append(f"負債月息口徑檢查失敗：{e}")

    # ②a 決策/評分/跑道端不得裸用 cash_total（2026-09-29 INC-254~256：同一病在 9 支腳本輪流復發）
    #     這些檔案的現金一律須經 sot_targets（available_cash／restricted_cash）才可進入判斷。
    _DECISION_ENDPOINTS = [
        "rotation_engine.py", "coast_fi_engine.py", "macro_regime.py", "report_components.py",
        "sabbatical_checklist_update.py", "debt_restructure_tracker.py", "institutional_flow.py",
        "build_retirement_plan.py", "asset_moat_monitor.py", "run_daily.py",
    ]
    _de_ok = 0
    for _f in _DECISION_ENDPOINTS:
        _p = BASE / _f
        if not _p.exists():
            continue
        _src = _p.read_text(encoding="utf-8", errors="replace")
        if "sot_targets" not in _src:
            errs.append(f"{_f} 決策/評分端未經 sot_targets 取得現金口徑（禁裸用 cash_total）")
        elif "cash_total" in _src and "restricted_cash" not in _src and "available_cash" not in _src:
            errs.append(f"{_f} 仍裸用 cash_total 且未扣指定用途款")
        else:
            _de_ok += 1
    # 2026-09-29 CIO minor：原用 for/else，✅ 訊息恆印（有 err 也印）→ 改計數，且未達全數列出
    print(f"✅ 決策端現金口徑檢查完成（{_de_ok}/{len(_DECISION_ENDPOINTS)} 支）")

    # ② 消費端有引用 SoT
    for f in CONSUMERS:
        p = BASE / f
        if not p.exists():
            errs.append(f"消費端檔案不存在：{f}")
            continue
        if SOT_KEY not in p.read_text(encoding="utf-8", errors="replace"):
            errs.append(f"{f} 未引用 {SOT_KEY}（可能仍在用硬編碼門檻）")

    # ②d 質押池值單一來源（2026-12-11 P1，CIO 週五審查第 6 條）
    #    病灶：cathay_pledge_0911.擔保池.合計 是手寫的第二份池值，逐檔真值由每日同步更新
    #    → 12/09 手寫 11,541,133（LTV 51.12）與 12/10 逐檔 11,420,385（LTV 51.66）並存，
    #    審計頁情境驗證讀到較低那份 → 距 52% 說成 0.87pp（真值 0.34pp），煞車判讀被放寬。
    #    本檢查：①擔保池.合計 必須等於逐檔加總（>1% 即 FAIL）②情境現況驗證.LTV 必須等於
    #    pledge_ltv_detail 派生值（>0.1pp 即 FAIL）。
    try:
        _br = snap.get("funds_cathay_breakdown") or snap.get("fund_breakdown_cathay") or {}
        _pool_stored = ((snap.get("cathay_pledge_0911") or {}).get("擔保池") or {}).get("合計")
        if isinstance(_br, dict) and _br:
            _pool_sum = sum(float(v) for v in _br.values()
                            if isinstance(v, (int, float)) and not isinstance(v, bool))
            if not isinstance(_pool_stored, (int, float)) or isinstance(_pool_stored, bool):
                errs.append("質押擔保池.合計 缺漏或非數值 → 無法驗證池值單一來源（fail-closed）")
            elif _pool_sum > 0 and abs(float(_pool_stored) - _pool_sum) / _pool_sum > 0.01:
                errs.append(f"質押擔保池.合計 {float(_pool_stored):,.0f} ≠ 逐檔加總 {_pool_sum:,.0f}"
                            f"（第二份手寫池值未同步 → LTV 會出現兩個答案；"
                            f"請跑 python sync_dual_dimension.py）")
            else:
                print(f"✅ 質押擔保池單一來源：合計 = 逐檔加總 {_pool_sum:,.0f}")
        from sot_targets import pledge_ltv_detail as _pltv_chk   # noqa: E402
        _sv = (snap.get("market_scenario_standards") or {}).get("現況驗證") or {}
        _sv_ltv = _sv.get("LTV")
        _pl_ltv = float(_pltv_chk(snap)["LTV_pct"])
        if _sv_ltv is None:
            errs.append("market_scenario_standards.現況驗證.LTV 缺漏（情境門檻無法判定）")
        elif abs(float(_sv_ltv) - _pl_ltv) > 0.1:
            errs.append(f"情境現況驗證.LTV {_sv_ltv}% ≠ 質押派生 {_pl_ltv:.2f}%"
                        f"（非單一來源；請跑 python sync_dual_dimension.py）")
    except Exception as _e:
        errs.append(f"質押池值／LTV 單一來源檢查失敗：{type(_e).__name__}: {_e} → fail-closed")

    # ③ 六桶＋衛星(非黃金)＋在途＋待確認應收 = 總資產（穿透完整性；單一實作在 sot_targets）
    #    2026-12-01 政策升級：黃金升為第六桶、現金採總現金口徑（含 900,000 指定用途款）
    #    → 舊式「五桶＋衛星(含黃金)＋指定用途款」會重複計 1,030,632。口徑切換（含舊快取退路）
    #    全在 sot_targets.penetration_invariant_parts，本檢查只負責呼叫與呈現。
    try:
        from sot_targets import (penetration_invariant_error as _inv_err,
                                 penetration_invariant_parts as _inv_parts)
        _pen = snap.get("penetration") or {}
        _sat_all = sum(float(v or 0) for v in (_pen.get("satellite_twd") or {}).values())
        _err = _inv_err(snap, _sat_all)
        if _err:
            errs.append(_err)
        else:
            _p = _inv_parts(snap, _sat_all)
            print(f"✅ 穿透完整性（{_p['口徑']}）：{_p['桶合計']:,.0f} + 衛星 {_p['衛星']:,.0f} "
                  f"+ 指定用途款 {_p['指定用途款']:,.0f} + 在途 {_p['在途']:,.0f} "
                  f"+ 待確認應收 {_p['待確認應收']:,.0f} = 總資產 {_p['總資產']:,.0f}")
    except Exception as _e:
        errs.append(f"穿透完整性檢查執行失敗：{_e}")

    # ④ 基金口徑閉合（2026-09-15 INC-188）
    #    實踩：日報「基金部位」那行原用 `基金總市值 − funds_cathay` 反推鉅亨網，
    #    而 funds_cathay 漏了 9/11 申購的 B11 4,981,060 → 印出「鉅亨網 5,803,222 ＋ 國泰基金 6,824,922」，
    #    兩者相加 7,647,084 ≠ 總值 12,628,144（使用者一眼抓到）。
    #    反推本身是「隱式假設被減項完整」，被減項漏同步就靜默出錯，且既有檢查全數通過 → 固化成不變量。
    try:
        _fb = snap.get("funds_breakdown") or {}
        def _grp(name):
            return sum(float(v) for k, v in (_fb.get(name) or {}).items() if k != "note")
        # 2026-10-12 總收尾（TD-20261012-26 根因）：鉅亨值＝平台帳戶總覽權威（見 fund_caliber.py）。
        # 差異不得用容差吃掉：逐檔字典與權威值不一致時必須被點名，且僅在 snapshot 有
        # funds_stale_notice 記載時才視為已解釋，否則視為未記載的靜默漂移（fail-closed）。
        _ju, _ca = _fcal.heng_total(snap), _grp("國泰直購")
        _ju_dict = _fcal.heng_dict_sum(snap)
        if abs(_ju_dict - _ju) > 1:
            if _fcal.heng_explained(snap):
                print(f"ℹ️ 基金口徑：自由Pay 逐檔字典 {_ju_dict:,.0f} vs 平台總覽 {_ju:,.0f}"
                      f"（差 {_ju_dict - _ju:,.0f}）— 已於 snapshot.funds_stale_notice 記載；"
                      f"權威值＝{_fcal.heng_source(snap)}")
            else:
                errs.append(f"基金口徑：自由Pay 逐檔字典 {_ju_dict:,.0f} ≠ 平台總覽 {_ju:,.0f}"
                            f"（差 {_ju_dict - _ju:,.0f}）且 snapshot 無 funds_stale_notice 記載 → 不得靜默")
        _fc = snap.get("funds_cathay")
        _fcm = snap.get("funds_cathay_market_value")
        _fcb = sum(float(v) for v in (snap.get("funds_cathay_breakdown") or {}).values())
        # 2026-12-08 事故：12/08 真值批次只寫 funds_cathay_breakdown，漏寫質押池 copy
        #   fund_breakdown_cathay（停在 12/03 的舊值）→ 質押 LTV 分母用舊值、LTV 低報 0.19pp
        #   （方向偏樂觀）。兩者是同一契約擔保品的兩份 copy，必須逐位閉合；缺鍵 fail-closed。
        _fcp = sum(float(v) for v in (snap.get("fund_breakdown_cathay") or {}).values())
        _funds = float(snap.get("funds") or snap.get("fund_market_value") or 0)
        for _label, _val in [("funds_cathay", _fc), ("funds_cathay_market_value", _fcm),
                             ("sum(funds_cathay_breakdown)", _fcb),
                             ("sum(fund_breakdown_cathay)", _fcp or None)]:
            if _val is None:
                errs.append(f"基金口徑：snapshot 缺 {_label}")
            elif abs(float(_val) - _ca) > 1:
                errs.append(f"基金口徑：{_label}={float(_val):,.0f} ≠ 國泰直購明細 {_ca:,.0f}（同義欄位漏同步）")
        if _funds and abs(_ju + _ca - _funds) > 1:
            errs.append(f"基金口徑：鉅亨 {_ju:,.0f} + 國泰 {_ca:,.0f} ＝ {_ju+_ca:,.0f} ≠ funds {_funds:,.0f}（差 {_ju+_ca-_funds:,.0f}）")
        else:
            print(f"✅ 基金口徑閉合：鉅亨 {_ju:,.0f} + 國泰 {_ca:,.0f} = funds {_funds:,.0f}")
        # 反推寫法黑名單（run_daily 等渲染端不得再用 總值−國泰 推鉅亨）
        # 註：`funds'[^)]*\)` 是為了吃掉 `tv.get('funds',0)` 的 `,0)`；寫成 `funds'\)`
        #     會漏抓（2026-09-15 負向測試實測 False，差點交出假防線）。
        _rev = re.compile(r"funds'[^)]*\)\s*[-−]\s*tv\.get\(\s*['\"]funds_cathay"
                          r"|fund_market[^\n]{0,60}[-−]\s*(?:snap|tv)\.get\(\s*['\"]funds_cathay")
        for _p in [BASE / "run_daily.py", BASE / "regenerate_report.py", BASE / "build_dashboard.py"]:
            if _p.exists() and _rev.search(_p.read_text(encoding="utf-8", errors="replace")):
                errs.append(f"{_p.name} 仍用「基金總值 − funds_cathay」反推鉅亨網（應改讀 funds_breakdown 群組加總）")
        # 日報渲染行比對（INC-188／INC-238）：讀的是磁碟上的日報檔 → 只能在產報「之後」驗。
        # sync_all 步驟 2 以 --sot-only 跳過此段，日報產出後再以 --report-only 補驗。
        if _mode != "sot":
            _rep_status = check_daily_report_row(snap, errs)
        _mk = __import__("datetime").date.today().strftime("%Y-%m")
        _rt = sum(v for k, v in (snap.get("dividend_records") or {}).get(_mk, {}).items()
                  if isinstance(v, (int, float)))
        _dma = float(snap.get("dividend_month_actual") or 0)
        if abs(_rt - _dma) > 1:
            errs.append(f"當月配息實收分裂：dividend_month_actual {_dma:,.0f} ≠ records {_mk} 合計 {_rt:,.0f}"
                        f"（差 {_rt - _dma:,.0f}）→ 先跑 dividend_tracker.py 重算五欄")
        else:
            print(f"✅ 當月配息實收一致 {_dma:,.0f}（records {_mk}）")
    except Exception as _e:
        errs.append(f"基金口徑閉合檢查執行失敗：{_e}")

    # ⑤ 舊門檻字面殘留掃描
    hits: list[str] = []
    for p in BASE.rglob("*"):
        if not p.is_file() or p.suffix not in (".py", ".json", ".sh"):
            continue
        if any(part in SKIP_DIRS for part in p.parts):
            continue
        if SKIP_NAME.match(p.name):
            continue
        try:
            txt = p.read_text(encoding="utf-8", errors="replace")
        except Exception:
            continue
        for ln, line in enumerate(txt.splitlines(), 1):
            # 說明/檢討用的引述行不掃（標記慣例：行內含 sot-exempt）；
            # 全域字串比對若連「解釋舊值錯在哪」的行都擋，就會讓人不想寫檢討 → 綁形式不綁字面。
            if "sot-exempt" in line:
                continue
            for pat, desc in LEGACY_PATTERNS:
                if re.search(pat, line):
                    hits.append(f"  {p.relative_to(BASE)}:{ln} → {desc}")
    if hits:
        errs.append(f"殘留舊門檻 {len(hits)} 處：\n" + "\n".join(sorted(set(hits))[:15]))

    # ── 真值層四塊（2026-09-30 Q4 核心原則，使用者裁示）：存在性／同源／算術／狀態字樣 ──
    try:
        for _k in ("cash_layers", "metrics_registry", "us30y_gate", "redline_policy"):
            if not snap.get(_k):
                errs.append(f"真值層缺 {_k}（須由 update_data 的單一 writer 派生寫回）")
        _cl = snap.get("cash_layers") or {}
        if _cl:
            _tot = float(_cl.get("cash_total") or 0)
            _res = float((_cl.get("restricted_cash") or {}).get("total") or 0)
            _unr = float(_cl.get("unrestricted_cash") or 0)
            if abs(_tot - _res - _unr) > 1:
                errs.append(f"現金分層不閉合：cash_total {_tot:,.0f} − restricted {_res:,.0f} ≠ unrestricted {_unr:,.0f}")
            _emg = float((_cl.get("emergency_cash") or {}).get("金額") or 0)
            _dry = float(_cl.get("dry_powder") or 0)
            if abs(_emg + _dry - _unr) > 1:
                errs.append(f"現金分層不閉合：底線 {_emg:,.0f} + 乾粉 {_dry:,.0f} ≠ 可動用 {_unr:,.0f}")
        _ug = snap.get("us30y_gate") or {}
        try:
            _st = json.loads((BASE / "us30y_state.json").read_text(encoding="utf-8"))
        except Exception:
            _st = {}
        if _ug and _st:
            if _ug.get("as_of") != _st.get("last_date"):
                errs.append(f"us30y_gate.as_of {_ug.get('as_of')} ≠ us30y_state.last_date {_st.get('last_date')}（未同源 → 解凍判定會踩舊讀值）")
            if _ug.get("value") != _st.get("last_rate"):
                errs.append(f"us30y_gate.value {_ug.get('value')} ≠ us30y_state.last_rate {_st.get('last_rate')}")
        # 2026-11-08（週報模組2）：rhythm08.indicators.us30y 曾停在 2026-09-10 的 5.361%
        # 與閘門真值 5.251% 衝突（下游讀到過期煞車值）。現由 update_data 派生，此處斷言防再漂移。
        _r8i = ((snap.get("rhythm08") or {}).get("indicators") or {})
        if _ug and _ug.get("status") == "OK" and _r8i.get("us30y") is not None:
            if (float(_r8i.get("us30y") or 0) != float(_ug.get("value") or 0)
                    or str(_r8i.get("us30y_date") or "") != str(_ug.get("as_of") or "")):
                errs.append(
                    f"rhythm08.indicators.us30y {_r8i.get('us30y')}@{_r8i.get('us30y_date')} "
                    f"≠ us30y_gate {_ug.get('value')}@{_ug.get('as_of')}"
                    "（應由 update_data 派生，不得手改）")
        if _ug and _ug.get("status") != "OK" and _ug.get("unfreeze_allowed"):
            errs.append(f"US30Y 閘門 {_ug.get('status')} 卻許可解凍（應為 False）")
        # ── v1.2（2026-10-14 TD-20261015-02）：US30Y 由台股 hard veto 改宏觀風險警示 ──
        #   hard_veto 模式＝沿用 v1.1 斷言（未脫離紅線不得解凍）；
        #   advisory 模式＝解凍一律由 unfreeze_conditions（現金／質押 LTV／還本安全閥）決定，
        #   逐一重算比對，缺資料或寫死值一律 fail-closed。
        _gm = _ug.get("mode") or "advisory"
        # 2026-11-11（CIO 質疑②／裁決 B）：綠燈必須同時帶宏觀警語，且警語要指名紅線長期化階段。
        #   這裡不驗「該不該凍結」（那是政策），只驗「揭露有沒有跟上真值」——防止再一次出現
        #   unfreeze_allowed=true 卻是裝飾綠燈而下游看不到任何警語。
        if _ug:
            _rw = bool(_ug.get("risk_warning"))
            _mc = _ug.get("macro_caution")
            _mcr = str(_ug.get("macro_caution_reason") or "")
            if _mc is None:
                errs.append("us30y_gate 缺 macro_caution（綠燈未附宏觀警語欄位）")
            elif bool(_mc) != _rw:
                errs.append(f"us30y_gate.macro_caution({_mc}) 與 risk_warning({_rw}) 不一致")
            if _rw and "stage" not in _mcr:
                errs.append("us30y_gate.macro_caution_reason 未帶 redline stage 與 streak 證據")
            _rps = snap.get("redline_policy") or {}
            if _rps and _ug.get("redline_stage") is not None:
                if int(_ug.get("redline_stage") or 0) != int(_rps.get("stage") or 0):
                    errs.append(
                        f"us30y_gate.redline_stage({_ug.get('redline_stage')}) "
                        f"≠ redline_policy.stage({_rps.get('stage')})")
        if _ug and _gm == "hard_veto" and _ug.get("below_red_line") is False and _ug.get("unfreeze_allowed"):
            errs.append("US30Y 未脫離紅線卻許可解凍（hard_veto 模式）")
        if _ug and _gm == "advisory":
            _uc = _ug.get("unfreeze_conditions") or {}
            _ucs = _uc.get("conditions") or []
            if not _ucs:
                if _ug.get("unfreeze_allowed"):
                    errs.append("v1.2 advisory：無 unfreeze_conditions 卻許可解凍（應為 False）")
            else:
                _allok = all(bool(x.get("通過")) for x in _ucs)
                if bool(_uc.get("all_passed")) != _allok:
                    errs.append("v1.2 unfreeze_conditions.all_passed 與逐條結果不一致")
                if bool(_ug.get("unfreeze_allowed")) and not _allok:
                    errs.append("v1.2 advisory：條件未全數成立卻許可解凍（應為 False）")
                if bool(_ug.get("unfreeze_allowed")) and _ug.get("risk_warning") and not _ucs:
                    errs.append("v1.2 advisory：US30Y 僅警示，不得作為單一否決來源")
                try:
                    from sot_targets import pledge_ltv_detail as _pltv, repayment_valve as _rvv
                    _l = _pltv(snap)
                    _l_stored = (_uc.get("pledge_ltv") or {}).get("LTV_pct")
                    if _l_stored is None or abs(float(_l["LTV_pct"]) - float(_l_stored)) > 0.05:
                        errs.append("v1.2 質押 LTV 與 unfreeze_conditions 內值不一致（非動態真值）")
                    if not (40.0 <= float(_l["政策停止線_pct"]) <= 60.0):
                        errs.append(f"v1.2 質押政策停止線異常：{_l['政策停止線_pct']}（應為 ltv分級_pct.黃上限）")
                    # 2026-11-18 修復：LTV 閘門改判「階段」（45–53%＝警戒不加碼），守三件事
                    #   ①階段與銀行 App 截圖值一致 ②條件通過＝階段判定（禁回退「≤53% 即綠燈」）
                    #   ③非綠_正常階段不得許可解凍／加碼
                    _stage_now = snap.get("ltv_stage_now") or {}
                    if _stage_now.get("階段") and _l.get("LTV_來源") == "bank_app":
                        if str(_stage_now.get("階段")) != str(_l.get("階段")):
                            errs.append(f"LTV 階段不一致：ltv_stage_now={_stage_now.get('階段')} "
                                        f"vs 派生={_l.get('階段')}（App 截圖為真值）")
                    _cond_ltv = [x for x in _ucs if "質押 LTV" in str(x.get("名稱"))]
                    # 2026-11-24 裁決（使用者「LTV 回 50% 即可」）：解凍門檻改讀
                    # thresholds.ltv分級_pct.解凍上限（現 50），不再要求階段＝綠_正常。
                    _cap = ((snap.get("thresholds_2026_0915") or {}).get("ltv分級_pct") or {}).get("解凍上限")
                    _cap = float(_cap) if isinstance(_cap, (int, float)) and not isinstance(_cap, bool) else float(_l["綠上限_pct"])
                    # 2026-11-24 第二道裁決：ltv條件啟用=False → 門檻取消，改以 53% 停止線＋追繳為硬否決
                    _gate = ((snap.get("thresholds_2026_0915") or {}).get("ltv分級_pct") or {}).get("ltv條件啟用")
                    _gate = True if _gate is None else bool(_gate)
                    _stop = float(_l["政策停止線_pct"])
                    if _gate:
                        _expect = bool(float(_l["LTV_pct"]) <= _cap and not _l.get("觸追繳"))
                    else:
                        _expect = bool(float(_l["LTV_pct"]) <= _stop and not _l.get("觸追繳"))
                    if _cond_ltv:
                        if bool(_cond_ltv[0].get("通過")) != _expect:
                            errs.append(f"v1.2 質押 LTV 條件判定不符（LTV {_l['LTV_pct']}%｜"
                                        f"門檻{'啟用 ≤%.0f%%' % _cap if _gate else '已取消，僅 53% 停止線'}｜"
                                        f"應為 {'通過' if _expect else '不通過'}；禁回退「≤53% 即綠燈」）")
                    if bool(_ug.get("unfreeze_allowed")) and not _expect:
                        errs.append(f"LTV {_l['LTV_pct']}% 未達解凍條件（門檻"
                                    f"{'%.0f%%' % _cap if _gate else '已取消→看 53% 停止線'}）卻許可解凍／加碼")
                    _vv = _rvv(snap)
                    if bool(_vv["轉負情境"]) != bool(_vv["暫停新增分批"]):
                        errs.append("v1.2 還本安全閥：暫停新增分批 與 轉負情境 不一致")
                    _cv = [x for x in _ucs if "還本安全閥" in str(x.get("名稱"))]
                    if _cv and bool(_cv[0].get("通過")) == bool(_vv["暫停新增分批"]):
                        errs.append("v1.2 還本安全閥條件與真值不一致")
                except Exception as _e:
                    errs.append(f"v1.2 質押／還本條件無法重算：{type(_e).__name__}")
        # 未閉環 pending 卡狀態不得含「已結案」字樣（build_dashboard 以子字串過濾 → 整卡會靜默消失）
        _closed_kw = ("✅", "☑", "已完成", "已結案", "已定案", "閉環", "已送出", "已核定")
        for _it in json.loads((BASE / "pending_decisions.json").read_text(encoding="utf-8")):
            _s = str(_it.get("status") or "")
            for _t in _closed_kw:
                if _t in _s:
                    errs.append(f"pending 未閉環卡狀態含「{_t}」→ build_dashboard 會誤判已結案、整卡隱藏：{str(_it.get('title',''))[:34]}")
                    break
        # ②f 負債落列 freshness（2026-10-08 新增；#48「liabilities 自然回歸」）
        #     症狀：真值日只更新 snapshot、未落 DB liabilities → DB 負債列停在舊真值日；
        #           夜間產線只寫 assets（值前進）→ 隔日收工稽核必亮兩顆 ❌（負債三源＋信用卡三源）。
        #     判準：以「值」而非「日曆天數」——assets[今日] 已等於 snapshot 真值（＝DB 已定稿），
        #           而 liabilities 最新列的 total_liabilities 仍與 snapshot 不同 → 落列沒跟上，fail-closed。
        #     為何不看日曆天數：liabilities 只在「負債有變動」的真值日落列，平日天數落差是正常的；
        #           且管線中途 snapshot 可能已前進、assets 尚未寫入 → 天數/單邊比對會偽陽性擋關。
        try:
            import sqlite3 as _sq
            from asset_sync import DB_PATH as _dbp      # 單一來源（測試可覆寫本常數）
            _T = str(snap.get("last_updated") or "")[:10]
            _snap_li = snap.get("total_liabilities")
            _con = _sq.connect(str(_dbp))
            try:
                _a = _con.execute("select total_liabilities from assets where date=?",
                                  (_T,)).fetchone()
                _row = _con.execute("select date, total_liabilities from liabilities "
                                    "where date<=? order by date desc limit 1", (_T,)).fetchone()
            finally:
                _con.close()
            if _snap_li is not None and _a is not None and float(_a[0]) == float(_snap_li):
                if _row is None:
                    errs.append(f"負債落列：DB liabilities 無任何 ≤ {_T} 的列，但 DB assets[{_T}] 已落真值 "
                                f"→ 真值日未落列（請跑 python asset_sync.py --rebuild-liabilities）")
                elif float(_row[1]) != float(_snap_li):
                    errs.append(f"負債落列不新鮮：DB liabilities 最新列 {_row[0]}＝{float(_row[1]):,.0f} "
                                f"≠ snapshot 真值 {float(_snap_li):,.0f}（DB assets[{_T}] 已同真值）"
                                f" → 真值前進但未落列（請跑 python asset_sync.py --rebuild-liabilities）")
        except Exception as _e:
            errs.append(f"負債落列 freshness 檢查執行失敗：{_e}")
        # ②g Coast FI freshness（2026-10-09 新增；PEND #12「Coast FI 真值日 writer／caller 缺失」）
        #     症狀：真值日步驟 4（留停驗收表）跑了、步驟 4b（Coast FI --write）沒跑 →
        #           snapshot.coast_fi_engine.asof 停在上一次真值日，仍照常在日報／儀表板／退休規劃顯示。
        #     判準：以「值」而非「日曆天數」——DB assets[真值日] 已落（＝真值已定稿），
        #           而 coast_fi_engine.asof 仍早於真值日 → 步驟 4b 未執行，fail-closed。
        #     錨點用 snapshot.last_updated（真值日，只由 apply_truth_* 寫），
        #           不用 snapshot.date（＝每日管線寫的「今日」，會每日偽陽性擋關）。
        try:
            import sqlite3 as _sq2
            from asset_sync import DB_PATH as _dbp2     # 單一來源（測試可覆寫本常數）
            _T2 = str(snap.get("last_updated") or "")[:10]
            _cf = snap.get("coast_fi_engine") or {}
            _cf_asof = str(_cf.get("asof") or "")[:10]
            _con2 = _sq2.connect(str(_dbp2))
            try:
                _a2 = _con2.execute("select 1 from assets where date=?", (_T2,)).fetchone()
            finally:
                _con2.close()
            if _T2 and _a2 is not None:   # assets[真值日] 不存在 → 真值尚未落 DB，不檢查（不誤擋）
                if not _cf_asof:
                    errs.append("Coast FI 未執行：snapshot 缺 coast_fi_engine.asof"
                                "（真值日步驟 4b 從未執行）")
                elif _cf_asof < _T2:
                    errs.append(f"Coast FI 未更新：snapshot.coast_fi_engine.asof {_cf_asof} "
                                f"早於真值日 {_T2}（DB assets[{_T2}] 已落）→ 真值日步驟 4b 未執行"
                                f"（請跑 python truth_day_finalize.py）")
        except Exception as _e:
            errs.append(f"Coast FI freshness 檢查執行失敗：{_e}")
        # ②h 留停驗收表 freshness（2026-12-30 新增）
        #     症狀：真值日改了現金（如 12/29 還本＋只繳息），但沒跑 sabbatical_checklist_update
        #           → snapshot.sabbatical_checklist.記錄[當月]／驗收標準_2027_02 停在舊現金水位
        #           （現金 1,348,821／跑道 1,260 天），同一張 retirement_plan 頁面卻由
        #           passive_caliber 活算出新數字（1,163,564／1,087 天）→ 同頁三個互斥值，
        #           07:00 CIO 審查判 REJECT 擋產線。
        #     判準：用「值」——記錄最新月份的現金水位／FI 跑道天數 vs 活算（compute_kpis）必須一致。
        try:
            _scb = snap.get("sabbatical_checklist") or {}
            _recb = _scb.get("記錄") or {}
            if isinstance(_recb, dict) and _recb:
                _mkb = max(_recb.keys())
                _rkb = _recb.get(_mkb) or {}
                import sabbatical_checklist_update as _sbu
                _liveb = _sbu.compute_kpis(snap)
                _db = []
                if _rkb.get("現金水位") is not None and abs(float(_rkb["現金水位"]) - float(_liveb["現金水位"])) > 0.5:
                    _db.append(f"現金水位 記錄 {float(_rkb['現金水位']):,.0f} ≠ 活算 {float(_liveb['現金水位']):,.0f}")
                if _rkb.get("FI 跑道天數") is not None and abs(float(_rkb["FI 跑道天數"]) - float(_liveb["FI 跑道天數"])) > 1:
                    _db.append(f"FI 跑道 記錄 {float(_rkb['FI 跑道天數']):,.0f} 天 ≠ 活算 {float(_liveb['FI 跑道天數']):,.0f} 天")
                if _db:
                    errs.append(f"留停驗收表未重算（{_mkb}）：" + "；".join(_db)
                                + f"（請跑 python sabbatical_checklist_update.py {_mkb} 後重產 build_retirement_plan.py）")
        except Exception as _e:
            errs.append(f"留停驗收表 freshness 檢查執行失敗：{_e}")
        # ── 國泰房貸利率一致性（2026-10-01）：權威鍵 vs 實繳月付 vs 舊副本 ────────────────
        _mcr = float(snap.get("mortgage_cathay_rate") or 0)
        _mcp = float(snap.get("mortgage_cathay") or 0)
        if _mcr and _mcp:
            _exp_pay = _mcp * _mcr / 12
            _act_pay = float((snap.get("monthly_fixed_expense") or {}).get("房貸_國泰") or 0)
            if _act_pay and abs(_act_pay - _exp_pay) > 1:
                errs.append(f"國泰房貸月付與 利率×本金/12 不一致：實繳 {_act_pay:,.0f} vs 派生 {_exp_pay:,.0f}"
                            f"（rate={_mcr:.4f}、本金 {_mcp:,.0f}）→ 寬限期付息下兩者應相等；若已進入本利攤還請更新 mortgage_cathay_rate")
            _cd = snap.get("cathay_disbursement")
            _old_r = float((_cd or {}).get("rate") or 0) if isinstance(_cd, dict) else 0
            if _old_r and abs(_old_r - _mcr) > 1e-9:
                errs.append(f"國泰利率副本不一致：cathay_disbursement.rate {_old_r} ≠ mortgage_cathay_rate {_mcr}（應收斂為單一權威鍵）")
    except Exception as _e:
        errs.append(f"真值層檢查失敗：{_e}")

    return _summarize(_mode, errs, _rep_status)


if __name__ == "__main__":
    sys.exit(main())
