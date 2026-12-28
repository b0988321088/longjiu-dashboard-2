#!/usr/bin/env python3
"""update_data.py — 龍九一鍵資料更新（2026-08-24 建立，優化「每次更新一直檢查」）
用法：
  python update_data.py --cash=817539 --securities=2825170 --funds=12773181 --insurance=9766831
  python update_data.py --funds_cathay=11974337   # 只更新國泰基金市值
  python update_data.py --check                    # 只檢查同義欄位

自動完成：
  ① 更新分類值 → 同步全部同義欄位（含 funds_cathay/securities_current_value/funds）
  ② 重算 total_assets（保險+證券+基金+現金）
  ③ 重算穿透五桶（calc_penetration → snapshot.penetration）
  ④ asset_sync 驗證（同義欄位一致）
  ⑤ 提示下一步：python sync_all.py [date] 產報表
更新前自動備份 snapshot.backup.json
"""
import json, re, sys, shutil, datetime
from pathlib import Path
try:
    from sot_targets import (bucket_targets, defensive_caliber, build_defensive_metric,
                             build_dual_dimension_metric, sync_scenario_verification,
                             cash_layers, metrics_registry, us30y_gate, redline_policy,
                             risk_cushion_now)  # INC-201／INC-242b v3／P0-1／2026-09-30 真值分層；2026-12-09 風險緩衝現況
except Exception:  # 極端情況下（模組缺失）不得讓管線崩潰
    def bucket_targets(_snap):
        return {}

    def defensive_caliber(_snap):
        return {}

    def build_defensive_metric(_snap, _today=None):
        return {}

    def build_dual_dimension_metric(_snap, _today=None):
        return {}

    def sync_scenario_verification(_snap, _today=None):
        return {}

    def cash_layers(_snap, _today=None):
        return {}

    def metrics_registry(_snap, _today=None):
        return {}

    def us30y_gate(_snap=None, _state=None, max_lag_days=3):
        return {}

    def redline_policy(_streak=None, _today=None):
        return {}

    def risk_cushion_now(_snap):
        return {}

BASE = Path(__file__).resolve().parent
SNAP = BASE / "snapshot.json"

TRUTH_BLOCK_KEYS = ("cash_layers", "metrics_registry", "us30y_gate", "redline_policy")


def _derive_truth_blocks(snap: dict) -> dict:
    """真值層四塊派生（2026-09-30 Q4：現金分層／口徑版本／US30Y 閘門／紅線長期化政策）。"""
    out = {
        "cash_layers": cash_layers(snap),
        "metrics_registry": metrics_registry(snap),
        "us30y_gate": us30y_gate(snap),
    }
    out["redline_policy"] = redline_policy((out["us30y_gate"] or {}).get("streak_days"))
    return out


def _stamp_last_updated(snap: dict) -> None:
    """last_updated＝真值日戳記，自動對齊來源匯入日（2026-11-01 修）。

    病灶：此欄位只由一次性 apply_truth_*.py 手寫；10/31 的截圖校正走 apply_20261031.py
    卻沒寫 → 停在 10/08。而 check_thresholds 拿它當真值日錨點（負債落列／Coast FI
    freshness），錨在舊日等於用錯日期比對（該抓的沒抓到＝假通過）。
    取 source_import_dates ＋ fund_nav_dates 的最大日期，只前進不倒退。
    """
    ds = []
    for _src in ("source_import_dates", "fund_nav_dates"):
        for _v in (snap.get(_src) or {}).values():
            _m = re.match(r"(\d{4}-\d{2}-\d{2})", str(_v))
            if _m:
                ds.append(_m.group(1))
    if not ds:
        return
    _new = max(ds)
    _cur = str(snap.get("last_updated") or "")[:10]
    if _new > _cur:
        print(f"🔁 last_updated 真值日對齊：{_cur or '—'} → {_new}（來源匯入日最大值）")
        snap["last_updated"] = _new


def _write_snap(snap: dict) -> None:
    """唯一寫檔出口：先蓋真值日戳記，再以 canonical 格式（indent=1）落檔。"""
    _stamp_last_updated(snap)
    SNAP.write_text(json.dumps(snap, ensure_ascii=False, indent=1), encoding="utf-8")


def _sync_truth_blocks(snap: dict, write: bool = True) -> dict:
    """把四塊真值派生寫回 snapshot（自癒：check 模式也會補）。

    2026-09-30 實踩：原版只在「帶 key=value 參數」的更新路徑寫入，而每日呼叫
    `python update_data.py`（無參數）走 check 模式早早 return 0 → 四塊永遠不落地。
    回傳 {key: (舊值, 新值)}（僅變更者）。
    """
    before = {k: snap.get(k) for k in TRUTH_BLOCK_KEYS}
    blocks = _derive_truth_blocks(snap)
    changed = {k: (before.get(k), v) for k, v in blocks.items() if before.get(k) != v}
    for k, v in blocks.items():
        snap[k] = v

    # 2026-11-08 修復（週報模組2 資料品質）：rhythm08.indicators.us30y 原為人工維護欄位，
    # 實測停在 2026-09-10 的 5.361%，與 us30y_gate 真值 5.251% 衝突；institutional_flow.py
    # 與 debt_restructure_tracker.py 讀到這格就等於用過期煞車值判斷（INC-187 同一病灶）。
    # 修法＝由閘門派生，維持單一因果鏈：us30y_state → us30y_gate → rhythm08.indicators，
    # 之後不得再手改此格（check_thresholds.py 有對應斷言防漂移）。
    _g8 = blocks.get("us30y_gate") or {}
    if _g8.get("status") == "OK" and _g8.get("value") is not None:
        _r8 = snap.get("rhythm08")
        if isinstance(_r8, dict):
            _ind = _r8.setdefault("indicators", {})
            _old8 = {"us30y": _ind.get("us30y"), "us30y_date": _ind.get("us30y_date")}
            _new8 = {"us30y": _g8.get("value"), "us30y_date": _g8.get("as_of")}
            if _old8 != _new8:
                _ind.update(_new8)
                changed["rhythm08.indicators"] = (_old8, _new8)

    # 2026-12-28 使用者裁示：洲際W 永豐餘額動態化（原寫死 13,120,575 停在 11 月，
    # 與 snapshot 負債差約 19 萬）。真值源＝mortgage_yy+yydu+xz（mortgage_rate.zw_block），
    # 每月 27 日扣款攤還本金後自動對齊；缺值不編造（回空 dict 即不動既有字串）。
    try:
        import mortgage_rate as _mr
        _zw = _mr.zw_block(snap)
        if _zw:
            if snap.get("mortgage_zw") != _zw:
                changed["mortgage_zw"] = (snap.get("mortgage_zw"), _zw)
                snap["mortgage_zw"] = _zw
            _rp = snap.get("refinance_plan_2026")
            _zwplan = _rp.get("洲際W") if isinstance(_rp, dict) else None
            if isinstance(_zwplan, dict):
                _newamt = f"~{_zw['餘額'] / 10000:,.0f}萬（永豐餘額 {_zw['餘額']:,}）"
                if _zwplan.get("金額") != _newamt:
                    changed["refinance_plan_2026.洲際W.金額"] = (_zwplan.get("金額"), _newamt)
                    _zwplan["金額"] = _newamt
                if _zwplan.get("餘額") != _zw["餘額"]:
                    _zwplan["餘額"] = _zw["餘額"]
                _zwyf = _rp.get("洲際W_永豐")
                if isinstance(_zwyf, dict):
                    _zrate = _zw.get("隱含年利率_pct")
                    _newyf = (f"{_zw['餘額'] / 10000:,.0f}萬"
                              + (f" @{_zrate}%" if _zrate is not None else ""))
                    if _zwyf.get("金額") != _newyf:
                        changed["refinance_plan_2026.洲際W_永豐.金額"] = (_zwyf.get("金額"), _newyf)
                        _zwyf["金額"] = _newyf
            _rd = snap.get("refinance_delay_20261111")
            if isinstance(_rd, dict):
                _note = ("本文為 2026-11-11 之試算存檔（內含當日餘額 13,120,575，已凍結不改寫）；"
                         "現況餘額一律讀 snapshot.mortgage_zw.餘額（＝mortgage_yy+yydu+xz 動態派生）")
                if _rd.get("_現況來源") != _note:
                    _rd["_現況來源"] = _note
                    changed["refinance_delay_20261111._現況來源"] = (None, _note)
    except Exception as _e:  # 派生失敗不得讓主流程掛掉，但必須出聲
        print(f"⚠️ mortgage_zw 派生失敗：{_e}")

    if write and changed:
        _write_snap(snap)
    return changed


def _derive_insurance_breakdown(snap: dict) -> dict:
    """insurance_breakdown 派生（2026-10-16，TD-20261016-02 根因修復）。

    根因：保單現值有真值鍵（allianz_policy_a_value／b_value／firstjin_current_value），
    但 insurance_breakdown 不在任何同義群組 → 真值日只更新真值鍵時它會停在舊值，
    下游（build_penetration_report.py:444、asset_diff_monitor.py、build_mtd_report.py）
    於是顯示舊的保單現值（實例：穿透報告 A 4,955,034 vs 真值 4,914,580、
    第一金 1,867,416 vs 1,878,664）。
    逐檔（policy_a_funds／policy_b_funds）是真值輸入（App 截圖），不在此重算。
    """
    a = int(snap.get("allianz_policy_a_value") or 0)
    b = int(snap.get("allianz_policy_b_value") or 0)
    fj = int(snap.get("firstjin_current_value") or 0)
    ib = dict(snap.get("insurance_breakdown") or {})
    ib["policy_a_total"] = a
    ib["policy_b_total"] = b
    ib["allianz_ab_total"] = a + b
    ib["firstjin_total"] = fj
    return ib


def _sync_insurance_breakdown(snap: dict, write: bool = True) -> dict:
    """把 insurance_breakdown 加總欄位對齊真值鍵（自癒；與四真值塊同層）。"""
    before = dict(snap.get("insurance_breakdown") or {})
    after = _derive_insurance_breakdown(snap)
    changed = {k: (before.get(k), v) for k, v in after.items() if before.get(k) != v}
    snap["insurance_breakdown"] = after
    if write and changed:
        _write_snap(snap)
    return changed


def _sync_risk_cushion(snap: dict, write: bool = True) -> dict:
    """風險緩衝三層「現況」派生寫回（2026-12-09 CIO 18:30 審查修復）。

    與四真值塊同層：散文段不得載數字，現況一律重算後寫回
    snapshot.risk_cushion_plan.現況（單一 writer；讀方只讀現況）。
    """
    rc = snap.get("risk_cushion_plan")
    if not isinstance(rc, dict) or not rc:
        return {}
    try:
        now = risk_cushion_now(snap)
    except Exception as e:
        print(f"   ⚠️ 風險緩衝現況派生失敗（{type(e).__name__}: {e}）→ 下游不得沿用舊現況")
        return {}
    before = dict(rc.get("現況") or {})
    # 只比對真值面（source 固定，不比時間戳）
    chg = {"現況": (before, now)} if before != now else {}
    rc["現況"] = now
    if write and chg:
        _write_snap(snap)
    return chg


def sync_truth_blocks(snap: dict, write: bool = True) -> dict:
    """公開入口（2026-10-14 US30Y 同源工單／使用者裁決）。

    供 **state 的寫入者**（us30y_monitor.py）在同一行程內觸發真值層同步，
    補上原本缺失的因果鏈：monitor 08:45 寫完 us30y_state.json 後，若當日沒有
    其他腳本順帶執行 update_data，snapshot.us30y_gate 會停留在前一日讀值，
    造成 check_thresholds「as_of 同源」斷言 FAIL（實測 gate 5.598@10-12 對 state 5.563@10-13）。

    本函式只是一層薄包裝 —— 寫入邏輯仍唯一為 _sync_truth_blocks（不另寫一份派生規則）。
    """
    return _sync_truth_blocks(snap, write=write)


def _print_truth_blocks(snap: dict) -> None:
    _cl = snap.get("cash_layers") or {}
    if _cl:
        print(f"   現金分層：總 {_cl.get('cash_total', 0):,}｜可動用 {_cl.get('unrestricted_cash', 0):,}｜"
              f"指定還債 {(_cl.get('restricted_cash') or {}).get('debt_repayment_reserve', 0):,}｜"
              f"底線 {(_cl.get('emergency_cash') or {}).get('金額', 0):,}｜乾粉 {_cl.get('dry_powder', 0):,}")
    else:
        print("   ⚠️ 現金分層派生失敗（cash_layers 回空）→ 下游不得用單一總額做壓力測試")
    _mr = snap.get("metrics_registry") or {}
    if _mr:
        print(f"   口徑版本 {_mr.get('metric_version')}（{_mr.get('classification')}）"
              f"｜壓力情境 {((_mr.get('影響') or {}).get('壓力情境覆蓋率') or {}).get('現行值')}%")
    _ug = snap.get("us30y_gate") or {}
    if _ug:
        print(f"   US30Y 閘門 {_ug.get('status')}：{_ug.get('value')}%@{_ug.get('as_of')}"
              f"（解凍{'許可' if _ug.get('unfreeze_allowed') else '不許可'}）｜{_ug.get('reason')}")
    _rp = snap.get("redline_policy") or {}
    if _rp:
        print(f"   紅線長期化：連續 {_rp.get('streak_days')} 天 → 階段 {_rp.get('stage')}"
              f"（{_rp.get('階段區間')}）｜{_rp.get('應做事項')}")


def main():
    args = {}
    for a in sys.argv[1:]:
        if "=" in a:
            k, v = a.split("=", 1)
            args[k.strip("-")] = v
    # 2026-12-03：新增 --recalc（只重算派生層：穿透／gaps／alert／負債／防守合併口徑…），
    #   供「只改政策 SoT 或結構參數、金額未變」時使用；原本無參數＝check 模式會早早 return，
    #   導致改完 thresholds 後 penetration.targets 仍是舊值（實測：美股目標改了、gaps 還是 6.7pp）。
    _recalc_only = "--recalc" in sys.argv
    if "--check" in sys.argv or (not args and not _recalc_only):
        # 檢查模式 ＋ 真值層自癒（四塊派生一律重算後寫回）
        from asset_sync import verify_synonyms
        snap = json.loads(SNAP.read_text(encoding="utf-8"))
        _chg = _sync_truth_blocks(snap, write=True)
        _ib_chg = _sync_insurance_breakdown(snap, write=True)
        _rc_chg = _sync_risk_cushion(snap, write=True)
        if _rc_chg:
            _now = (snap.get("risk_cushion_plan") or {}).get("現況") or {}
            print("🔁 風險緩衝現況自癒寫回：" +
                  f"US30Y {_now.get('US30Y_pct')}%@{_now.get('US30Y_as_of')}"
                  f"（紅線連 {_now.get('US30Y_紅線連續交易日')} 日、距保險絲 {_now.get('距保險絲_pp')}pp）"
                  f"｜LTV {_now.get('LTV_pct')}%（距停止線 {_now.get('距停止線_pp')}pp）"
                  f"｜現金 {(_now.get('現金') or 0):,.0f}（差 {(_now.get('現金缺口') or 0):,.0f}）")
        if _ib_chg:
            print("🔁 insurance_breakdown 自癒寫回：" + "、".join(f"{k} {v[0]}→{v[1]}" for k, v in _ib_chg.items()))
        if _chg:
            print("🔁 真值層自癒寫回：" + "、".join(_chg.keys()))
            _print_truth_blocks(snap)
        issues = verify_synonyms(snap)
        if issues:
            print("❌ 同義欄位不一致：")
            for i in issues:
                print(f"  {i}")
            return 1
        print("✅ 所有同義欄位一致")
        print(f"  總資產: {snap.get('total_assets'):,}")
        return 0

    # 備份
    shutil.copy(SNAP, BASE / "snapshot.backup.json")
    snap = json.loads(SNAP.read_text(encoding="utf-8"))

    # ① 更新主 key
    KEYMAP = {
        "cash": "cash_total", "securities": "securities_total",
        "funds": "funds_total", "insurance": "insurance_total",
        "funds_cathay": "funds_cathay",
        "allianz": "allianz_combined", "firstjin": "firstjin_fl65_current_value",
    }
    changed = []
    for k, v in args.items():
        if k in KEYMAP and v.replace(",", "").replace("-", "").isdigit():
            snap[KEYMAP[k]] = int(v.replace(",", ""))
            changed.append(f"{KEYMAP[k]}={int(v.replace(',', '')):,}")

    # 2026-08-31 血淚：--cash 更新後必須檢查 cash_detail（銀行水位卡資料源）— 8/31 現金更新但 cash_detail 停 8/27 → 儀表板舊值
    if args.get("cash"):
        _cd2 = snap.get("cash_detail", {}) or {}
        # cash_total 含外幣 → 比對用全部正數（不含外幣會誤報，8/31 驗證：外幣 3,598 是 cash_total 一部分）
        _cd_sum = sum(v for k, v in _cd2.items() if isinstance(v, (int, float)) and v > 0)
        _cash_new = int(args["cash"].replace(",", ""))
        if not _cd2:
            print("⚠️ snapshot 無 cash_detail！儀表板銀行水位卡會空白 — 請用 --cash_detail='{...帳戶明細...}' 補上")
        elif abs(_cd_sum - _cash_new) > 100:
            print(f"⚠️ cash_detail 合計 {_cd_sum:,} ≠ cash_total {_cash_new:,}（差 {_cash_new - _cd_sum:+,}）— 儀表板銀行水位卡會顯示舊值！請用 --cash_detail 同步 8/31 帳戶 CSV")
        else:
            print(f"✅ cash_detail 合計 {_cd_sum:,} 與 cash_total 一致")
        # 2026-11-03：mb_total 漂移自癒（--cash 路徑也守一次；以 cash_detail 為唯一真值）
        if _cd2 and snap.get("moneybook_total") != _cd_sum:
            print(f"🔧 moneybook_total 漂移自癒：{snap.get('moneybook_total'):,} → {_cd_sum:,}")
            snap["moneybook_total"] = _cd_sum

    # ② 同步同義欄位 + 重算總資產
    from asset_sync import sync_snapshot_keys, sync_allianz_combined, verify_cross_group_invariants
    snap = sync_snapshot_keys(snap)

    # 2026-09-23 INC-242b v3（CIO S5）：跨群組不變式 —— combined 一律由 A+B 派生。
    # 同義群組只保證群組內一致，A/B 個別現值與 combined 分屬不同群組 → 只更新其中一邊
    # 不會同步另一邊，且 verify_synonyms 不會報（實測：A+B 7,675,892 vs combined 7,652,217）。
    _az_msgs = sync_allianz_combined(snap)

    # 2026-08-26 檢討修正：--allianz/--firstjin 更新時 → 保險總值自動重算（不需另傳 --insurance）
    if args.get("allianz") or args.get("firstjin"):
        _az = snap.get("allianz_combined", 0) or 0
        _fj = snap.get("firstjin_fl65_current_value", snap.get("firstjin_current_value", 0)) or 0
        snap["insurance_total"] = _az + _fj
        snap = sync_snapshot_keys(snap)
        print(f"✅ 保險總值自動重算: {_az:,} + {_fj:,} = {snap['insurance_total']:,}")

    # 2026-08-28 檢討：--cash_detail 支援（Moneybook 帳戶明細 → 銀行水位 + 現金自動重算）
    # 用法：--cash_detail='{"敦南Richart子帳戶":310031,"文心綜活儲存款-薪轉":100000,...}'
    if args.get("cash_detail"):
        try:
            _cd = json.loads(args["cash_detail"])
            if isinstance(_cd, dict):
                snap["cash_detail"] = _cd
                # 現金總額 = 台幣帳戶合計（排除外幣/信用卡/房貸負值）
                _exclude = ["外幣", "信用卡", "房貸", "卡", "房屋貸款", "貸款", "透支", "質押"]
                _cash_sum = sum(v for k, v in _cd.items()
                                if isinstance(v, (int, float)) and v > 0
                                and not any(x in k for x in _exclude))
                snap["cash_total"] = _cash_sum
                # 2026-11-03（PEND moneybook_total 收斂）：mb_total 一律由此派生，不再人工維護。
                #   舊值停在 10/16 的 2,070,934（較真值高 30,148），是 asset_diff fallback 的假值來源。
                snap["moneybook_total"] = _cash_sum
                snap["moneybook_total_note"] = (
                    "2026-11-03 起由 update_data.py 派生＝cash_detail 台幣帳戶合計"
                    f"（匯入日 {datetime.date.today().isoformat()}）；勿人工改寫")
                snap = sync_snapshot_keys(snap)
                # 2026-08-31：現金來源標記（asset_diff_monitor 顯示「已匯入」用；Moneybook 目錄被 sync_all 清理後無法靠檔案判斷）
                snap["cash_source"] = {"date": datetime.date.today().isoformat(), "note": "Moneybook 帳戶 CSV 匯入（cash_detail）"}
                print(f"✅ cash_detail 已更新（{len(_cd)} 帳戶，現金自動重算 {_cash_sum:,}）")
        except Exception as _e:
            print(f"⚠️ cash_detail 解析失敗: {_e}")

    # 2026-08-31 檢討：--mortgage 支援（Moneybook 帳戶 CSV 房貸真值 → 4 筆結構：3 永豐 + 1 國泰）
    # 用法：--mortgage='{"市政分行":5736000,"營業部DAWHO":4574264,"未知":2772280,"國泰":12000000}'
    # 只更新前 3 筆永豐 + 國泰第 4 筆；total_liabilities 用差額法（只動 mortgage 部分）
    if args.get("mortgage"):
        try:
            _mg = json.loads(args["mortgage"])
            _mort = snap.get("mortgages", [])
            _keys = ["市政分行", "營業部DAWHO", "未知"]
            _old_mb = snap.get("mortgage_balance", 0) or 0
            _m_new = []
            for i, _k in enumerate(_keys):
                if _k in _mg and i < len(_mort):
                    _mort[i]["balance"] = int(_mg[_k])
                    _m_new.append(int(_mg[_k]))
            # 國泰（第 4 筆，key「國泰」）
            _cat_val = int(_mg.get("國泰", 0) or 0)
            if _cat_val and len(_mort) >= 4:
                _mort[3]["balance"] = _cat_val
            _new_mb = sum(m["balance"] for m in _mort)
            snap["mortgages"] = _mort
            if len(_mort) >= 3:
                snap["mortgage_yy"] = _mort[0]["balance"]
                snap["mortgage_yydu"] = _mort[1]["balance"]
                snap["mortgage_xz"] = _mort[2]["balance"]
            snap["mortgage_balance"] = _new_mb
            snap["mortgage"] = _new_mb
            if _old_mb:
                snap["total_liabilities"] = (snap.get("total_liabilities", 0) or 0) - (_old_mb - _new_mb)
            print(f"✅ mortgage 已更新：{_new_mb:,}（total_liabilities 差額同步）")
        except Exception as _e:
            print(f"⚠️ mortgage 解析失敗: {_e}")

    # 2026-08-31 檢討：--credit_card 支援（帳戶 CSV 負值加總 → pending + dict）
    # 用法：--credit_card='{"玉山Unicard":-10775,"台新Richart":-3554,"永豐":-16848,"國泰CUBE":-18232}'
    if args.get("credit_card"):
        try:
            _cc = json.loads(args["credit_card"])
            if isinstance(_cc, dict):
                _pending = abs(sum(v for v in _cc.values() if v < 0))
                snap["credit_card_pending"] = _pending
                snap["credit_card"] = _cc
                print(f"✅ credit_card 已更新：pending {_pending:,}（{len(_cc)} 卡）")
        except Exception as _e:
            print(f"⚠️ credit_card 解析失敗: {_e}")

    # 2026-08-31 檢討：--dividend 支援（補記 dividend_records 單筆 → 重跑 dividend_tracker）
    # 用法：--dividend='{"2026-08":{"基金配息 M&G入息":25,"台灣特品現金股息":14990}}'
    if args.get("dividend"):
        try:
            _dv = json.loads(args["dividend"])
            _dr = snap.get("dividend_records", {})
            for _ym, _items in _dv.items():
                _bucket = _dr.get(_ym, {})
                for _k, _v in _items.items():
                    _bucket[_k] = _bucket.get(_k, 0) + _v
                _dr[_ym] = _bucket
            snap["dividend_records"] = _dr
            print(f"✅ dividend_records 已補記（{sum(len(v) for v in _dv.values())} 筆）")
            # 2026-10-05 修正（CIO 三輪 blocking 根因）：dividend_tracker 是「另一支行程、自己讀 snapshot.json」，
            # 而原版在步驟③（SNAP.write_text，本檔最後才寫檔）之前就呼叫它 → tracker 讀到「不含本次補記」的舊檔
            # → 走 else 分支把 dividend_month_actual / monthly_dividend_total 算成 0，與 dividend_records 的補記值分裂，
            # 違反五欄一致鐵則（實測：dividend_records 9,446 vs dividend_month_actual 0 → 差異分析閘門翻紅）。
            # 改：先落檔 → 再跑 tracker → 重新載入，讓後續步驟（穿透/負債/寫檔）吃到 tracker 的重算結果。
            _write_snap(snap)
            # 2026-08-31 核准：補記後自動重算 dividend_month_actual（不再只提示手動跑）
            try:
                import subprocess as _sp
                _r = _sp.run([sys.executable, str(BASE / "dividend_tracker.py")], capture_output=True, text=True, cwd=str(BASE), timeout=120)
                _line = [l for l in (_r.stdout or "").splitlines()
                         if "保留既有" in l or "已追蹤" in l or "已收到配息" in l]
                print(f"  🔁 dividend_tracker: {_line[-1].strip() if _line else '完成'}")
                snap = json.loads(SNAP.read_text(encoding="utf-8"))
                print(f"  🔁 已重新載入 snapshot（當月實收 {snap.get('dividend_month_actual', 0):,.0f}）")
            except Exception as _e:
                print(f"  ⚠️ dividend_tracker 自動重算失敗（手動跑 python dividend_tracker.py）: {_e}")
        except Exception as _e:
            print(f"⚠️ dividend 解析失敗: {_e}")

    # 2026-08-26 血淚：--securities 更新時必須同步縮放 holdings dict（否則 4 源比對 DB 舊值覆蓋）
    if args.get("securities"):
        _sec = snap.get("securities", {})
        if isinstance(_sec, dict):
            _holds = _sec.get("holdings", [])
            _hsum = sum(h.get("shares", 0) * h.get("price", 0) for h in _holds)
            if _hsum > 0:
                _scale = float(args["securities"]) / _hsum
                for h in _holds:
                    if h.get("shares"):
                        h["price"] = round(h.get("price", 0) * _scale, 4)
                _sec["holdings"] = _holds
                snap["securities"] = _sec

    # 2026-08-26：securities 必須是 dict（含 holdings），勿設成 int（會讓 calc_penetration 崩潰）
    if not isinstance(snap.get("securities"), dict):
        print("⚠️ securities 非 dict（結構受損），已忽略數值覆寫；請用 git 恢復 snapshot.json")

    # 2026-08-26 血淚：--funds_cathay 更新時必須同步 funds_breakdown.國泰直購（穿透報告讀 breakdown 逐檔）
    # 用法：--cathay_funds='{"富達全球動能多元B股C月配息美元":5969297,"聯博全球多元收益AD美元月配":999779,"國泰台灣貨幣市場基金":5000904}'
    if args.get("cathay_funds"):
        try:
            _cf = json.loads(args["cathay_funds"])
            _fb = snap.get("funds_breakdown", {})
            _cat = _fb.get("國泰直購", {})
            for _k, _v in _cf.items():
                _cat[_k] = _v
            _fb["國泰直購"] = _cat
            snap["funds_breakdown"] = _fb
            # 2026-11-05：門檻SoT檢查實踩 —— 只同步 funds_breakdown 會讓同義欄位
            # funds_cathay_breakdown 留在舊值（11,793,577 vs 11,909,979）→ 閘門擋推送。
            # 國泰逐檔一律與 funds_breakdown.國泰直購 同一次寫入，別留第二份手改。
            snap["funds_cathay_breakdown"] = dict(_cat)
            print(f"✅ funds_breakdown 國泰直購已同步（{len(_cf)} 檔）＋ funds_cathay_breakdown")
        except Exception as _e:
            print(f"⚠️ cathay_funds 解析失敗: {_e}")
    snap["total_assets"] = (snap.get("insurance_total", 0) or 0) + (snap.get("securities_total_market_value", 0) or 0) \
        + (snap.get("fund_market", 0) or 0) + (snap.get("cash_total", 0) or 0)

    # ③ 重算穿透（保留既有 keys，如科技拆解）
    from update_all import calc_penetration
    pen = calc_penetration(snap["cash_total"], snap["insurance_total"], snap["securities_total_market_value"],
                           snap["fund_market"], bond_portion=None, fund_ratios=None, snap=snap)
    total = snap["total_assets"]
    _old_pen = snap.get("penetration", {}) or {}
    # 2026-09-23 INC-244：五桶 + 子維度（科技／非科技）一律「現算」寫入。
    # 血淚：原版只把科技／非科技補回 actual_pct，**actual_twd 沒補** → 日報表格
    # 「└ 科技股／└ 非科技」金額欄印 0 TWD（% 正確，因為 pct 有保留），
    # 而 calc_penetration 本來就有回傳這兩個鍵。
    _PEN_KEYS = ["台股市值型成長", "美股市值型成長", "防守型配息", "債券", "現金/安全網",
                 "美股市值型成長_科技", "美股市值型成長_非科技"]
    _new_pen = {
        "actual_twd": {k: pen[k] for k in _PEN_KEYS if k in pen},
        "actual_pct": {k: round(pen[k] / total * 100, 1) for k in _PEN_KEYS if k in pen},
        "targets": bucket_targets(snap) or _old_pen.get("targets", {}),
        # 2026-09-29 使用者核准：指定用途款（質押撥款待清償）不列入桶位，僅記錄金額
        "restricted_cash": pen.get("restricted_cash", 0),
        # 2026-10-02（統一現金口徑）：在途／未對帳零錢（現金桶已改讀可動用真值）
        # 顯式記錄，供穿透完整性不變量（五桶＋在途＋衛星＋指定用途款＝總資產）使用。
        "cash_in_transit": int((pen.get("_meta") or {}).get("cash_in_transit") or 0),
    }
    # 2026-11-05 記錄（別再重犯）：衛星（黃金／健康）**不可**寫進 penetration.actual_twd。
    # penetration_invariant_error 的「五桶」= actual_twd 全部非「美股市值型成長_」前綴的 key 加總，
    # 把黃金塞進來 → 黃金同時以五桶與衛星被計兩次（實測 +2×144,665=289,330，閘門判穿透完整性失敗）。
    # 衛星的正解：由 calc_penetration 現算回傳「黃金／健康」，呼叫端（check_thresholds ③）自行加回。
    # 舊 seed 迴圈只掃舊 key → 不會自行長出這兩個鍵，屬正常，不是缺口。
    _new_pen["actual_twd"].pop("避險衛星", None)
    _new_pen["actual_pct"].pop("避險衛星", None)
    # 其餘既有延伸 key（黃金／健康／防禦維度…）：現算有就用現值，沒有才保留舊值（不靜默丟棄）
    for _k, _v in (_old_pen.get("actual_twd") or {}).items():
        if _k not in _new_pen["actual_twd"]:
            _new_pen["actual_twd"][_k] = pen.get(_k, _v)
    for _k, _v in (_old_pen.get("actual_pct") or {}).items():
        if _k not in _new_pen["actual_pct"]:
            _new_pen["actual_pct"][_k] = round(pen[_k] / total * 100, 1) if _k in pen else _v
    # 上面兩圈會把舊的延伸 key 原樣搬回來 → 衛星鍵必須在 seed 迴圈之後強制清掉。
    # （2026-11-05 曾誤寫 黃金／健康／避險衛星 進 actual_twd 想「收平」，反而讓黃金被計兩次；
    #   這三個鍵一律不留在 actual_twd，衛星只由 calc_penetration 現算、呼叫端加回。）
    for _bad in ("避險衛星", "黃金", "健康"):
        _new_pen["actual_twd"].pop(_bad, None)
        _new_pen["actual_pct"].pop(_bad, None)
    # ③-a 現算 gaps/alert/updated_at/source（2026-09-13 INC-165：重建穿透時原本整批丟掉這些 key，
    #     下游 build_dashboard / memory_sync 會讀 gaps → 一律現算補回，禁止手寫）
    _tgt = _new_pen["targets"]
    _ap = _new_pen["actual_pct"]
    _new_pen["gaps"] = {
        # INC-201：一律以 SoT 鍵取值（舊鍵只當備援），fallback 值同步更正為 9/13 裁示口徑
        "台股市值型成長": round(_ap["台股市值型成長"] - _tgt.get("台股市值型", _tgt.get("台股市值型目標", 10)), 1),
        "美股市值型成長": round(_ap["美股市值型成長"] - _tgt.get("美股市值型", _tgt.get("美股市值型目標", 30)), 1),
        "防守型配息": round(_ap["防守型配息"] - _tgt.get("防守型配息", _tgt.get("配息型目標", 30)), 1),
        "債券": round(_ap["債券"] - _tgt.get("債券", _tgt.get("債券型目標", 25)), 1),
        "債券及安全現金": round(_ap["債券"] + _ap["現金/安全網"]
                              - _tgt.get("債券", _tgt.get("債券型目標", 25)) - _tgt.get("現金", _tgt.get("現金目標", 5)), 1),
        "科技曝險": round(_ap.get("美股市值型成長_科技", 0) - _tgt.get("科技", _tgt.get("科技曝險目標", 20)), 1),
    }
    # INC-201：與 update_all.calc_penetration 同口徑（防守看合併口徑、門檻讀 SoT），
    # 否則兩處 alert 會互相打架（誰後寫誰贏）。
    # 2026-12-03 使用者裁決：alert 也必須遵守裁示②（落在可接受範圍內＝完全靜默）。
    #   原本只比「與目標差 ≥1.5pp」→ 目標 35、實際 36.7 仍吐「超標1.7pp」，
    #   但 32–38 是明示可接受範圍 → 顯示層 band_filter 蓋得掉、penetration.alert 蓋不掉，
    #   下游（pipeline_summary／drawdown_review）直接讀 alert 就又冒出超標字樣。
    #   解法：範圍內的桶一律不進 alert（單一判斷源＝sot_targets.acceptable_band）。
    _silent = set()
    try:
        from sot_targets import acceptable_band as _ab_fn
        _tmp_snap = dict(snap)
        _tmp_snap["penetration"] = dict(_new_pen)
        _silent = {k for k, v in _ab_fn(_tmp_snap).items() if not v.get("顯示行動")}
        # 科技為「硬上限」桶，band 名＝科技、gaps 名＝科技曝險 → 對映
        if "科技" in _silent:
            _silent.add("科技曝險")
    except Exception as _e_ab:
        print(f"ℹ️ [penetration] 可接受範圍判斷略過（{type(_e_ab).__name__}: {_e_ab}）→ alert 維持舊口徑")
    _dcx2 = defensive_caliber(snap)
    if _dcx2.get("門檻") is not None:
        _dtxt = (f"防守合併口徑 {_dcx2['佔比']}%（≥{_dcx2['門檻']} 承接凍結 ✅；單桶 {_ap['防守型配息']}% 僅結構參考）"
                 if _dcx2.get("已足") else
                 f"防守合併口徑 {_dcx2['佔比']}% 不足 {round(_dcx2['門檻'] - _dcx2['佔比'], 1)}pp（<{_dcx2['門檻']} 承接解凍）")
    else:
        _dtxt = (f"防守型配息 {'超標' if _new_pen['gaps']['防守型配息'] > 0 else '不足'}"
                 f"{abs(_new_pen['gaps']['防守型配息'])}pp")
    _new_pen["alert"] = "；".join(
        [f"{_k} {'超標' if _v > 0 else '不足'}{abs(_v)}pp" for _k, _v in _new_pen["gaps"].items()
         if abs(_v) >= 1.5 and _k != "防守型配息" and _k not in _silent] + [_dtxt]) or "各桶均在容忍範圍"
    _new_pen["updated_at"] = datetime.date.today().isoformat()
    _new_pen["source"] = "update_all.calc_penetration（四源同步）"
    # 2026-11-09 裁決 A+C：分母宣告（五桶 pct 一律占總資產；防禦維度分母另計）。
    _new_pen["pct_denominator"] = round(float(snap.get("total_assets") or 0))
    _new_pen["pct_denominator_basis"] = "total_assets"
    snap["penetration"] = _new_pen

    # ③b 負債由明細推導（2026-09-13 INC-159 P2）：cc_liability/total_liabilities/net_worth 禁手寫
    from asset_sync import rebuild_liabilities
    snap = rebuild_liabilities(snap)
    _bu = snap.get("liabilities_build_up", {})
    print(f"✅ 負債重建：房貸 {_bu.get('房貸_含國泰',0):,} + 保單 {_bu.get('保單借貸',0):,}"
          f" + 質押 {_bu.get('券商質押',0):,} + 信用卡 {_bu.get('信用卡_當期未繳_全額扣繳',0):,}"
          f" = {snap.get('total_liabilities',0):,}（淨值 {snap.get('net_worth',0):,}）")

    # ④ 驗證
    from asset_sync import verify_synonyms
    issues = verify_synonyms(snap)
    if issues:
        print("❌ 同義欄位不一致：")
        for i in issues:
            print(f"  {i}")
        shutil.copy(BASE / "snapshot.backup.json", SNAP)
        print("⚠️ 已還原 snapshot.backup.json")
        return 1

    # 2026-09-23 INC-242b v3（CIO S5）：跨群組不變式（同義群組之間）——警告不硬擋，
    # 因為步驟②已把 combined 由 A+B 派生；這裡是防「有路徑繞過②」的最後一道提示。
    _xgi = verify_cross_group_invariants(snap)
    if _xgi:
        print("⚠️ 跨群組不變式不一致：")
        for _i in _xgi:
            print(f"  {_i}")

    # INC-201 ＋ INC-242b v3：防守合併口徑的「組成／合計／佔比／說明」一律由真值鍵派生後自癒寫回。
    # 原本只自癒「合計/佔比」，而 `組成` 是人工維護 → 任何一個分量過期，整組數字就「一致地錯」：
    # 實測 2026-09-23 `保單月配基金` 停在舊安聯 A+B 7,553,405（真值 7,652,217）→ 佔比被低估。
    _dcm_old = (snap.get("defensive_combined_metric") or {}).get("組成") or {}
    snap["defensive_combined_metric"] = build_defensive_metric(snap)
    _dcm_new = snap.get("defensive_combined_metric") or {}
    if _dcm_old and _dcm_new.get("組成") and _dcm_old != _dcm_new["組成"]:
        print("🔁 防守組成自癒（真值鍵派生）：")
        for _k, _n in _dcm_new["組成"].items():
            _o = _dcm_old.get(_k)
            if _o != _n:
                print(f"   {_k}: {_o:,} → {_n:,}" if isinstance(_o, (int, float)) else f"   {_k}: {_o} → {_n:,}")
    if _dcm_new:
        print(f"   防守合併口徑 {_dcm_new.get('佔比')}%（{_dcm_new.get('配息資產合計', 0):,}）")

    # P0-1（2026-09-30 使用者核准）：雙維度佔比與市場情境「現況驗證」一律派生 → 建立單一寫入者。
    # 原本 market_scenario_standards.現況驗證 的防禦 53.8% 為手寫、無程式寫入者，
    # 與 dual_dimension 派生 49.1% 並存 → 同一份報告同時出現「合格」與「不合格」雙答案。
    _ddm_old = (snap.get("dual_dimension_metric") or {}).get("防禦維度") or {}
    snap["dual_dimension_metric"] = build_dual_dimension_metric(snap)
    _ddm_new = (snap.get("dual_dimension_metric") or {}).get("防禦維度") or {}
    if _ddm_new:
        if _ddm_old.get("佔比") is not None and _ddm_old.get("佔比") != _ddm_new.get("佔比"):
            print(f"🔁 雙維度防禦自癒：{_ddm_old.get('佔比')}% → {_ddm_new.get('佔比')}%"
                  f"（分母 {_ddm_new.get('分母', 0):,.0f}）")
        print(f"   雙維度防禦 {_ddm_new.get('佔比')}%（合計 {_ddm_new.get('合計', 0):,.0f}）")
    _sv_old = (snap.get("market_scenario_standards") or {}).get("現況驗證") or {}
    snap["market_scenario_standards"] = sync_scenario_verification(snap)
    _sv_new = (snap.get("market_scenario_standards") or {}).get("現況驗證") or {}
    if _sv_old.get("防禦") != _sv_new.get("防禦"):
        print(f"🔁 情境現況驗證自癒：防禦 {_sv_old.get('防禦')}% → {_sv_new.get('防禦')}%（單一寫入者）")

    # 2026-09-30 使用者裁示（Q4 核心原則）：真值層分層化 — 現金分層／口徑版本／US30Y 閘門／紅線長期化政策。
    # 單一 writer：與 check 模式自癒共用同一支 _sync_truth_blocks（不在此另寫一份邏輯），
    # 寫檔仍由下方唯一的 _write_snap 負責（含 last_updated 真值日戳記）。
    _sync_truth_blocks(snap, write=False)
    _ib_chg = _sync_insurance_breakdown(snap, write=False)
    _sync_risk_cushion(snap, write=False)
    if _ib_chg:
        print("🔁 insurance_breakdown 對齊真值鍵：" + "、".join(f"{k} {v[0]}→{v[1]}" for k, v in _ib_chg.items()))
    _print_truth_blocks(snap)

    _write_snap(snap)

    # 2026-08-26 檢討修正：同步 DB assets 當日列（4 源比對根因：snapshot 更新但 DB 舊 → sync_all 失敗還原）
    try:
        import sqlite3
        _db = sqlite3.connect(BASE / "dragon_assets.db")
        _today = datetime.date.today().isoformat()
        _tot = snap.get("total_assets", 0) or 0
        _row = (_today, snap.get("cash_total", 0), 0, snap.get("securities_total", 0),
                snap.get("insurance_total", 0), snap.get("funds_total", 0), _tot, snap.get("total_liabilities", 0))
        # 2026-08-28 防呆：檢查「昨天列」是否已被誤寫成今天值（資產變動基準被覆蓋的根因）
        _ytd = (datetime.date.today() - datetime.timedelta(days=1)).isoformat()
        _yrow = _db.execute("SELECT total_assets FROM assets WHERE date=?", (_ytd,)).fetchone()
        if _yrow and abs(_yrow[0] - _tot) < 1000 and _ytd != _today:
            print(f"⚠️ 警示：DB {_ytd} 列 = 今天值（{_yrow[0]:,.0f}）→ 歷史基準可能被覆蓋！asset_diff 對比會失真")
        _cur = _db.execute("SELECT 1 FROM assets WHERE date=?", (_today,)).fetchone()
        if _cur:
            _db.execute("UPDATE assets SET cash_total=?, securities=?, insurance=?, funds=?, total_assets=?, total_liabilities=? WHERE date=?",
                        (_row[1], _row[3], _row[4], _row[5], _row[6], _row[7], _today))
        else:
            _db.execute("INSERT INTO assets (date, cash_total, bonds, securities, insurance, funds, total_assets, total_liabilities) VALUES (?,?,?,?,?,?,?,?)", _row)
        _db.commit()
        print(f"✅ DB assets {_today} 已同步（4 源一致）")
        # 2026-09-13 INC-159 P2：liabilities 表同步（原為手寫值 71,799，與 snapshot 不一致）
        try:
            _lc = _db.execute("SELECT COUNT(*) FROM liabilities WHERE date=?", (_today,)).fetchone()[0]
            # 2026-09-29（CIO 審查 af7af243 必修1）：DB liabilities.pledge_loan 欄＝質押「總額」
            # ＝券商質押 pledge_loan＋基金質押 fund_pledge_loan。asset_diff_monitor 以欄位加總求
            # total_liab，若只寫券商那筆會少算 590 萬（此處與 asset_sync --rebuild-liabilities 同口徑）。
            # 2026-10-04 P0（CIO 六審／使用者裁示 A）：缺鍵 → DB **不寫入**（保留原值），不編造 0。
            # 原 `snap.get("pledge_loan", 0) or 0` 會在缺鍵時把 DB liabilities.pledge_loan 寫成 0
            #（真值 5,900,000）→ asset_diff_monitor 以欄位加總求 total_liab 就會少算。
            _upd_miss = [k for k in ("mortgage_yy", "mortgage_yydu", "mortgage_xz", "policy_loan",
                                     "pledge_loan", "fund_pledge_loan", "mortgage_cathay",
                                     "cc_liability")
                         if snap.get(k) in (None, "")]
            if _upd_miss:
                print("⚠️ [update_data] 負債真值缺鍵（" + "、".join(_upd_miss)
                      + "）→ DB liabilities 表**不寫入**（保留原值、不編造 0）")
            else:
                _pledge_agg = (int(snap.get("pledge_loan"))
                               + int(snap.get("fund_pledge_loan")))
                _lrow = (snap.get("mortgage_yy"), snap.get("mortgage_yydu"),
                         snap.get("mortgage_xz"), snap.get("policy_loan"),
                         _pledge_agg, snap.get("cc_liability"),
                         snap.get("total_liabilities"), snap.get("mortgage_cathay"))
                if _lc:
                    _db.execute("""UPDATE liabilities SET mortgage_yy=?, mortgage_yydu=?, mortgage_xz=?,
                        policy_loan=?, pledge_loan=?, credit_card=?, total_liabilities=?, mortgage_cathay=?
                        WHERE date=?""", _lrow + (_today,))
                else:
                    _db.execute("""INSERT INTO liabilities (mortgage_yy, mortgage_yydu, mortgage_xz,
                        policy_loan, pledge_loan, credit_card, total_liabilities, mortgage_cathay, date)
                        VALUES (?,?,?,?,?,?,?,?,?)""", _lrow + (_today,))
                _db.commit()
                print(f"✅ DB liabilities {_today} 已同步（信用卡 {snap.get('cc_liability',0):,}／總負債 {snap.get('total_liabilities',0):,}）")
        except Exception as _le:
            print(f"⚠️ DB liabilities 同步失敗: {_le}")
    except Exception as _e:
        print(f"⚠️ DB 同步失敗: {_e}")

    print("✅ 資料更新完成：")
    for c in changed:
        print(f"  {c}")
    print(f"  總資產: {snap['total_assets']:,}")
    print("  穿透: " + " / ".join(f"{k}{v}%" for k, v in snap["penetration"]["actual_pct"].items()))
    print("  備份: snapshot.backup.json")
    print("\n➡️ 下一步：python sync_all.py " + snap.get("date", datetime.date.today().isoformat()) + "（產全部報表）")
    return 0

if __name__ == "__main__":
    sys.exit(main())
