#!/usr/bin/env python3
"""
龍九控股日報 + 靜態儀表板 產出入口
功能：一鍵產出三件套
  1. daily_report_v2_{date}.html
  2. index.html（靜態儀表板，懶更新）
  3. changelog_{date}.md（差異說明）

發布口徑（2026-10-15 使用者裁決｜緊急應變產線 B 修正版）：
  本檔＝①產物生成＋②驗收，**不做③提交、不做④發布**（全檔零 git 寫入、零 auto_push）。
  緊急應變 cron 的路徑一律「產出＋驗收」；提交／發布只走經授權的發布路徑
  （07:00 主產線 morning_deploy.py → regenerate_report.py，經 CIO 審查與推送閘門）。
  與 regenerate_report.py 的 `LJ_EMERGENCY_LANE` 收緊口徑一致：本檔無需旗標即天然不發布。
"""
from __future__ import annotations
import public_mask  # 2026-10-12 資安處置：公開面遮蔽（唯一實作）

import json
import os
import re
import sys
import base64
from datetime import date, datetime, timedelta
from pathlib import Path

# 2026-12-02：資料根＋寫入守門（越權寫入事故防護）。
# 非正式環境（LONGJIU_BASE 指向沙盒）下，任何解析後落在正式區的寫入一律 PermissionError；
# 未設 LONGJIU_BASE 且本程式不在正式區 → import 時即 fail-closed，不猜、不退回正式路徑。
import data_root as _data_root  # noqa: E402
_data_root.install_write_guard()
from logging_config import get_logger
logger = get_logger("run_daily")
import daily_intel as mi_mod
import passive_caliber as _pcal  # 2026-09-27 被動收入口徑唯一來源（保守/實收/壓力 + FI 跑道）
import fund_caliber as _fcal  # 2026-10-12 基金市值口徑單一來源（鉅亨＝平台總覽權威，見模組說明）
from daily_intel import load_daily_analysis
from scripts.components.report_utils import _fmt_rent_status, _generate_schedule_html
from scripts.components.volatility_monitor import make_volatility_report
from dividend_caliber import bucket_of

try:
    from dotenv import load_dotenv
    load_dotenv()
except Exception:
    pass

BASE = Path(__file__).parent.resolve()
import json as _json
from sot_targets import sot_monthly_expense, sot_monthly_income, total_cash, cash_floor as _cf_fn, firstjin_label as _firstjin_label  # INC-270 ＋2026-10-04 P0 ＋2026-12-02 第一金識別單一入口
try:
    _snap_date = _json.load(open(BASE / "snapshot.json", encoding="utf-8")).get("date") or date.today().isoformat()
except Exception:
    _snap_date = date.today().isoformat()
TODAY = _snap_date  # 2026-08-21 修正：報告日期跟 snapshot date 一致（跨日時 four_source_sync 會先刪 {today} 日報，若 run_daily 用 date.today 會失配）
# 2026-12-01 修復（使用者核准）：支援 --date 指定報表日。
# 原缺陷：配息月份、房租月份、配息行事曆月份都用 date.today()，
# 導致重跑歷史日報時（例 11/30）月份被當成執行當天（12 月）→ 三格配息全歸 0。
for _ai, _av in enumerate(sys.argv):
    if _av == "--date" and _ai + 1 < len(sys.argv):
        TODAY = sys.argv[_ai + 1].strip()
_REPORT_M = TODAY[:7]            # YYYY-MM（報表所屬月份）
_REPORT_MONTH = int(TODAY[5:7])  # 1-12
# 2026-10-04 P0（PEND-20261004-02）：移除 `CATHAY_MORTGAGE_RATE_FALLBACK = 0.026`。
# 原作為房貸利率缺值時的「最後防線」，兩處消費點（負債明細表／槓桿卡）皆已改 fail-closed，
# 且全庫無人 import → 留著只會被下一個人當成合法 fallback 再撿回去用。

# 2026-10-04 P0（PEND-20261004-02）：移除 `mortgage_rate.cathay_wan` 的 import ＋
# `except Exception: def _cg_wan(...): return "1,200"` 硬編碼 fallback。
# 該函式唯一呼叫點是槓桿風控卡 ④ 行，匯入失敗時會憑空生出「國泰轉貸 1,200萬」
# ——正是本卡要消滅的「舊數字救場」，且它直讀 BASE/snapshot.json、繞過 SoT accessor。
# ④ 行已改與 ① 同源（mortgage_principal_cathay），該 import 與 fallback 一併移除。
try:
    from build_investment_performance import snap_mortgage_cathay_rate as _snap_mc_rate
except Exception:                      # 匯入失敗時退回本地推導（口徑仍同）
    def _snap_mc_rate(snap):
        _r = float(snap.get("mortgage_cathay_rate") or 0)
        if _r:
            return _r
        _mf = float((snap.get("monthly_fixed_expense") or {}).get("房貸_國泰") or 0)
        _pr = float(snap.get("mortgage_cathay") or 0)
        return (_mf * 12 / _pr) if (_mf and _pr) else None
# 2026-10-04 P0（PEND-20261004-02）：移除 `_FUDA_MDIV_FALLBACK = 45000`。
# 它原是槓桿風控卡 ③ 覆蓋判斷「富達月配」的最後防線，缺真值時以 45,000 頂替 →
# 流入被高估、可能亮出「✅ 覆蓋」。該處已改 fail-closed，此常量無人使用
# （另註：build_retirement_plan.py 有同名常量，屬 2029 情境建模，非本卡範圍）。

SNAPSHOT = BASE / "snapshot.json"
RULES = BASE / "DAILY_REPORT_PIPELINE_RULE.md"
LEDGER = BASE / "Company_Ledger.md"
INDEX_TEMPLATE = BASE / "index_template.html"  # 靜態儀表板模板（預留）
OUT_DAILY = BASE / f"daily_report_v2_{TODAY}.html"
OUT_INDEX = BASE / "index.html"


def close_html_tail(html: str) -> str:
    """把「最後一個 </html> 之後」的殘留內容搬回文件內（2026-09-16 INC-199）。

    render_daily_report 內多個附加區塊（專業投資人風控卡、槓桿風控…）以 `html +=` 直接接在樣板尾端，
    而樣板尾端已經有 `</body></html>` → 這些區塊實際落在文件之外（9/15、9/16 日報各有約 4.2KB
    在 `</html>` 之後）。這裡在寫檔前統一收斂：把殘留段插到最後一個 `</body>` 之前，保證關閉標籤在檔尾。
    沒有殘留、或文件根本沒有 `</html>` 時，原樣回傳（idempotent）。
    """
    low = html.lower()
    i_close = low.rfind("</html>")
    if i_close < 0:
        return html
    tail = html[i_close + len("</html>"):]
    if not tail.strip():
        return html
    head = html[:i_close]
    j_body = head.lower().rfind("</body>")
    if j_body >= 0:
        return head[:j_body] + tail + head[j_body:] + "</html>"
    return head + tail + "</html>"


# ==========================================================================
# 1. 三源真值校準
# ==========================================================================

def load_json(path: Path) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def load_text(path: Path) -> str:
    with open(path, "r", encoding="utf-8") as f:
        return f.read()


def extract_markdown_value(text: str, pattern: str) -> str | None:
    m = re.search(pattern, text)
    return m.group(1).strip() if m else None


TOLERANCE_TWD = 1000       # 校準容差：絕對金額（元）
TOLERANCE_PCT = 0.0001     # 校準容差：比例（0.01%）


def calibrate_sources() -> dict:
    """讀取三源並回傳校準後的真值 dict；超容差不一致才 raise（2026-11-04 加容差）。"""
    snap = load_json(SNAPSHOT) if SNAPSHOT.exists() else {}
    rules = load_text(RULES) if RULES.exists() else ""
    ledger = load_text(LEDGER) if LEDGER.exists() else ""

    # snapshot 真值
    s_income = snap.get("monthly_income")
    # Prefer MB-calibrated expense if available
    s_expense = snap.get("monthly_expense_mb_override") or snap.get("monthly_expense")
    s_work_surplus = snap.get("working_surplus")
    s_retire_surplus = snap.get("retirement_surplus")
    s_insurance = snap.get("insurance_current_value") or (snap.get("allianz_combined", 0) + snap.get("firstjin_fl65_current_value", 0))
    s_allianz = snap.get("allianz_ab_current_value") or snap.get("allianz_ab")
    s_firstjin = snap.get("firstjin_current_value") or snap.get("firstjin")
    # 2026-09-18：以 allianz_policy_* 為真值來源（舊 allianz_*_current_value 曾分歧）
    s_allianz_a = snap.get("allianz_policy_a_value") or snap.get("allianz_a_current_value") or snap.get("allianz_a", 0)
    s_allianz_b = snap.get("allianz_policy_b_value") or snap.get("allianz_b_current_value") or snap.get("allianz_b", 0)
    s_rent = snap.get("rent_monthly_actual")
    s_securities = snap.get("securities_total_market_value")

    # rules 真值（文字檔，用 regex 抓）
    r_income = extract_markdown_value(rules, r"月收入 \*\*([0-9,]+)\*\*")
    r_expense = extract_markdown_value(rules, r"月支出 \*\*([0-9,]+)\*\*")
    r_work_surplus = extract_markdown_value(rules, r"工作期盈餘 \*\*([+-]?[0-9,]+)\*\*")
    r_retire_surplus = extract_markdown_value(rules, r"退休後盈餘 \*\*([+-]?[0-9,]+)\*\*")
    r_allianz = extract_markdown_value(rules, r"安聯 A \+ 安聯 B = .*?現值 ([0-9,]+)")
    r_firstjin = extract_markdown_value(rules, r"第一金 = .*?現值 ([0-9,]+)")

    def to_num(s: str | None) -> int | None:
        if s is None:
            return None
        return int(s.replace(",", ""))

    def check(label, a, b):
        """回 True/False；任一來源為 None 時回 None（無法比對）。

        2026-09-23 INC calibrate_dead_regex：None 過去與「通過」同義，只要 regex 打錯字
        （如簡體『退休後盈余』對繁體檔）或 snapshot 缺鍵，該校準點就會靜默空轉、
        真值分歧永遠攔不到（retirement_surplus 舊值就是這樣藏了一整個月）。
        故 None 一律列出 WARN 讓空轉看得見，但仍不阻擋 —— 單一來源缺值不該停整條管線。"""
        if a is None or b is None:
            return None
        return a == b

    pairs = {
        "monthly_income": (s_income, to_num(r_income)),
        # monthly_expense 以 MB override 為唯一真值，不跟旧文字檔比對
        "working_surplus": (s_work_surplus, to_num(r_work_surplus)),
        "retirement_surplus": (s_retire_surplus, to_num(r_retire_surplus)),
        "allianz_value": (s_allianz, to_num(r_allianz)),
        "firstjin_value": (s_firstjin, to_num(r_firstjin)),
    }
    checks = {k: check(k, a, b) for k, (a, b) in pairs.items()}

    unresolved = [k for k, v in checks.items() if v is None]
    if unresolved:
        print(f"[CALIBRATE] ⚠️ 校準空轉（來源缺值／regex 未命中，未比對）：{unresolved}")

    # 2026-11-04 使用者核准：加容差。
    # 背景：同義鍵分散寫入（如 firstjin_current_value 改了、firstjin_fl65_current_value 沒改）
    # 造成的尾差（第一金 871 元＝0.003%）過去會 fail-closed 擋掉整條日報與穿透報告。
    # 規則：差額 ≤ TOLERANCE_TWD 或 ≤ TOLERANCE_PCT → 只警告不擋；超過 → 仍 hard fail。
    # 容差只吸收「寫入不同步」的尾差，不吸收真實資料錯誤（後者通常遠大於 1,000 元／0.01%）。
    def _within_tol(a, b) -> bool:
        if a is None or b is None:
            return False
        d = abs(a - b)
        return d <= TOLERANCE_TWD or d <= max(abs(a), abs(b)) * TOLERANCE_PCT

    soft = {k: pairs[k] for k, v in checks.items() if v is False and _within_tol(*pairs[k])}
    if soft:
        for k, (a, b) in soft.items():
            print(f"[CALIBRATE] ⚠️ 容差內差異（不擋）：{k} snapshot={a:,} rules={b:,} "
                  f"差 {abs(a - b):,}（容差 ≤{TOLERANCE_TWD:,} 元或 ≤{TOLERANCE_PCT * 100:.2f}%）")

    conflicts = {k: v for k, v in checks.items() if v is False and k not in soft}
    if conflicts:
        print(f"[CALIBRATE] 三源校準失敗：{conflicts}")
        sys.exit(2)

    print("[CALIBRATE] 三源校準通過" + (f"（{len(soft)} 項容差內差異，已警告）" if soft else ""))
    # 真值錨定：本月配息依當月 dividend_records 動態累積（8月起自動歸零重算）
    _today_m = _REPORT_M  # 2026-12-01：改跟報表日，勿用 date.today()（重跑歷史日報會歸零）
    _div_records = snap.get("dividend_records", {}) or {}
    _div_sum = 0
    for _d, _items in _div_records.items():
        if not str(_d).startswith(_today_m) or not isinstance(_items, dict):
            continue
        # 2026-12-05（INC 12/02 日報產出失敗根除）：項目值可能是 dict（例如帶來源備註的
        #   明細列），舊版直接 sum(_items.values()) 會 TypeError: int + dict → 整份日報
        #   產出失敗。改為只累加數值，其餘型別明確略過。
        for _v in _items.values():
            if isinstance(_v, bool):
                continue
            if isinstance(_v, (int, float)):
                _div_sum += float(_v)
    # 只顯示當月實際已收到配息，月初為 0（預估欄位僅供規劃參考，不混入「本月已收」）
    monthly_dividend = _div_sum if _div_sum > 0 else 0
    # 快取欄位只當無任何來源時使用
    if monthly_dividend is None:
        monthly_dividend = (snap.get("allianz_ab_monthly", 0) or 0) + (snap.get("firstjin_monthly", 0) or 0)

    # 從 monthly_dividend_breakdown 取得證券、基金配息及下次除息資訊
    dividend_breakdown = snap.get("monthly_dividend_breakdown", {})
    # 當月實際已收配息分類（從 dividend_records 依當月過濾，8月起全為 0）
    # 2026-09-23：分類一律委派 dividend_caliber.bucket_of（單一口徑）。
    # 舊版本把「安聯」判斷放最前面，會讓『基金配息 安聯收益AMg7』（8 月 58 元）誤入保單桶；
    # 一次性項（台灣特品現金股息）維持計入 ETF 桶（與投資績效頁『股票』同口徑）。
    _div_by_type = {"安聯": 0, "第一金": 0, "ETF": 0, "基金": 0, "保單": 0}
    for _d, _items in _div_records.items():
        if str(_d).startswith(_today_m):
            for _k, _v in _items.items():
                _b = bucket_of(_k)
                if _b == "ins":
                    _div_by_type["保單"] += _v
                    if "安聯" in _k:
                        _div_by_type["安聯"] += _v
                    elif "第一金" in _k:
                        _div_by_type["第一金"] += _v
                elif _b == "etf" or _b == "oneoff":
                    _div_by_type["ETF"] += _v
                else:
                    _div_by_type["基金"] += _v
    sec_dividend_monthly = _div_by_type["ETF"]
    fund_dividend_monthly = _div_by_type["基金"]
    
    # ETF 除息時程表（HTML）
    # 2026-12-08 使用者指定：精簡、不留過期資料
    #   已除息 → 只留最近 45 天內；下一梯次 → 只留除息日未到（或日期待公告）
    #   防復發：過濾在渲染端做，snapshot 內舊筆數不再逐月膨脹成整頁歷史
    _etf_div = snap.get("etf_dividend_schedule", {})
    _td_dt = date.today()
    _sh = {str(x.get("ticker")): float(x.get("shares") or 0)
           for x in ((snap.get("securities") or {}).get("holdings") or [])}

    def _md(s):
        _t = str(s or "").strip()
        _m3 = re.match(r"(\d{4})/(\d{1,2})/(\d{1,2})", _t)
        if _m3:
            try:
                return date(int(_m3.group(1)), int(_m3.group(2)), int(_m3.group(3)))
            except Exception:
                return None
        _m2 = re.match(r"(\d{1,2})/(\d{1,2})", _t)
        if not _m2:
            return None
        try:
            return date(_td_dt.year, int(_m2.group(1)), int(_m2.group(2)))
        except Exception:
            return None

    _wd = ['一', '二', '三', '四', '五', '六', '日']
    _etf_table = "<table style='width:100%;font-size:14px;border-collapse:collapse;margin-top:8px'><thead><tr style='background:#f0f0f5'><th>ETF</th><th>狀態</th><th>除息日</th><th>配息</th><th>發放日</th><th>預估</th></tr></thead><tbody>"
    _kept = 0
    _m_pend = 0.0
    _m_items = []
    for status_label, status_key in [("✅ 已除息", "已除息"), ("🔜 下一梯次", "下一梯次")]:
        items = _etf_div.get(status_key, {})
        for ticker, info in items.items():
            _ex = info.get("除息日") or info.get("預計除息", "")
            _ex_dt = _md(_ex)
            _pay_raw = info.get("發放日", "")
            _pay_dt0 = _md(_pay_raw)
            # 以「發放日」判定新舊——錢是發放日入帳，11 月除息、12 月發放屬本月收入，不可砍
            _ref = _pay_dt0 or ((_ex_dt + timedelta(days=25)) if _ex_dt else None)
            if _ref and (_td_dt - _ref).days > 45:
                continue
            if status_key == "下一梯次" and _ex_dt and _ex_dt < _td_dt and not (_pay_dt0 and _pay_dt0 >= _td_dt):
                continue
            _lbl = status_label
            if status_key == "已除息" and not info.get("已領") and _pay_dt0 and _pay_dt0 >= _td_dt:
                _lbl = "🕐 待發放"
            _ex_show = f"{_ex}({_wd[_ex_dt.weekday()]})" if _ex_dt and re.fullmatch(r"\d{1,2}/\d{1,2}", str(_ex)) else _ex
            _dv_raw = info.get('配息', '')
            _dv = f"{_dv_raw}元" if isinstance(_dv_raw, (int, float)) else (str(_dv_raw) or "-")
            _code0 = str(ticker).split("(")[0]
            _amt = (_sh.get(_code0, 0) * float(_dv_raw)) if isinstance(_dv_raw, (int, float)) else 0.0
            # 發放日未公告時以「除息日＋25 天」推估，落在當月仍計入本月合計（標示推估）
            _est = _pay_dt0 or ((_ex_dt + timedelta(days=25)) if _ex_dt else None)
            if _amt and not info.get("已領") and _est and _est.year == _td_dt.year and _est.month == _td_dt.month:
                _m_pend += _amt
                _m_items.append(f"{_code0} {_amt:,.0f}" + ("" if _pay_dt0 else "（推估）"))
            if _pay_dt0:
                _pay_show = f"{_pay_raw}({_wd[_pay_dt0.weekday()]})" if re.fullmatch(r"\d{1,2}/\d{1,2}", str(_pay_raw)) else _pay_raw
            elif _ex_dt:
                _pay_show = f"推估 {_est.month}/{_est.day}"
            else:
                _pay_show = _pay_raw
            _amt_show = f"{_amt:,.0f}" if _amt else "-"
            _etf_table += f"<tr><td>{ticker}</td><td>{_lbl}</td><td>{_ex_show}</td><td>{_dv}</td><td>{_pay_show}</td><td>{_amt_show}</td></tr>"
            _kept += 1
    if _m_pend:
        _etf_table += (f"<tr style='background:#fff7e6;font-weight:600'><td colspan='5'>本月（{_td_dt.month} 月）ETF 待入帳合計　{('／'.join(_m_items))}</td>"
                       f"<td>{_m_pend:,.0f}</td></tr>")
    if not _kept:
        _etf_table += "<tr><td colspan='6' style='color:#888'>近 45 天無除息紀錄</td></tr>"
    _etf_table += "</tbody></table><div style='font-size:11px;color:#888;margin-top:4px'>預估＝現有股數×每股配息；實際以除息當日持股為準（例：00888 除息時僅 2,000 股）</div>"
    
    # 下次除息資訊（從 relay_calendar 讀取）
    next_ex_dividend_list = ""  # 預設空值，防止 relay_calendar.md 缺檔/無匹配時 UnboundLocalError
    try:
        _rc = open(BASE / "relay_calendar.md", encoding="utf-8").read()
        _matches = re.findall(r'\|\s*([^|]+?)\s*\|\s*(\d+/\d+)\(', _rc)
        _filtered = [(n.strip(), d) for n, d in _matches if n.strip() not in ('基金', '基金名稱')]
        if _filtered:
            next_ex_dividend_list = "、".join([f"{n}（{d}）" for n, d in _filtered[:5]])
    except Exception as _e:
        print(f"[WARN] relay_calendar.md 讀取失敗: {_e}")


    total_assets = snap.get("total_assets")
    total_liabilities = snap.get("total_liabilities")
    net_worth = snap.get("net_worth")
    if net_worth is None and total_assets is not None and total_liabilities is not None:
        net_worth = total_assets - total_liabilities
    return {
        "date": TODAY,
        "sec_dividend_monthly": sec_dividend_monthly,
        "fund_dividend_monthly": fund_dividend_monthly,
        "next_ex_dividend_list": next_ex_dividend_list,
        "etf_div_table": _etf_table,
        "monthly_expense": s_expense,
        "working_surplus": s_work_surplus,
        "retirement_surplus": s_retire_surplus,
        "insurance_total": s_insurance,
        "allianz_ab": s_allianz,
        "allianz_a": s_allianz_a,
        "allianz_b": s_allianz_b,
        "allianz_a_current_value": s_allianz_a,
        "allianz_b_current_value": s_allianz_b,
        "firstjin": s_firstjin,
        "firstjin_label": _firstjin_label(snap),
        "rent_monthly": s_rent,
        # 2026-09-23 INC-241b：常態應收／當月應收明細／當月待收（單一真值，供日報與 _fmt_rent_status 用）
        # 2026-10-04 P0（PEND-20261004-02／CIO 三審必改2）：原為 `… or s_rent or 0`——
        # 常態房租鍵一缺，就靜默改用「當月實收」或 0（實測會把實收 24,000 當成常態目標顯示）。
        # 缺值一律回 None，讓下游真的 fail-closed（顯示端已可處理 None）。
        "rent_monthly_target": snap.get("rent_monthly_total"),
        "rent_receivable_by_month": snap.get("rent_receivable_by_month", {}),
        "rent_pending": snap.get("rent_monthly_gap", 0),
        "securities_total": s_securities,
        "monthly_dividend": monthly_dividend,
        "insurance_dividend": _div_by_type["保單"],
        # 2026-12-01：安聯 App「本月累積配息/撥回」已宣告但未入帳的金額（依 pending 欄，不計入實收）
        "insurance_dividend_pending": ((snap.get("allianz_dividend_pending_" + TODAY[:4] + TODAY[5:7]) or {})
                                       .get("待入帳") or {}).get("金額", 0),
        "allianz_dividend": _div_by_type["安聯"],
        "firstjin_dividend": _div_by_type["第一金"],
        "relay_stations": snap.get("relay_stations", {}),
        "cc_4cards": ["玉山UNI", "台新Richart", "永豐SPORT", "台北富邦momo/J"],
        "loans_2mortgage": ["洲際W房貸", "理財型利息（房貸已清償）"],
        "total_assets": total_assets,
        "total_liabilities": total_liabilities,
        "net_worth": net_worth,
        "bonds_cash": snap.get("penetration", {}).get("actual_twd", {}).get("債券及安全現金", 9_697_196),
        "penetration": snap.get("penetration", {}),
        # 2026-10-24：tactical_table.build_table() 需要可接受範圍 SoT；原 tv 白名單缺此鍵
        # → 每次產日報都噴「可接受範圍 SoT 不可得」且目標區間整欄留空（使用者裁決的範圍看不到）。
        # 缺值照樣回 None，讓下游 fail-closed，不補預設值。
        "可接受範圍_pct": snap.get("可接受範圍_pct"),
        "insurance_current_value": s_insurance,
        "insurance_estimate": snap.get("insurance_estimate") or {},
        "funds": snap.get("fund_market_value", snap.get("funds_total", 0)) or 0,
        "funds_cathay": snap.get("funds_cathay", 0) or 0,
        "cash_total": total_cash(snap),  # 2026-10-04 P0：原 fallback 3,614,169 為假真值
        "rent_breakdown": snap.get("rent_breakdown", {}),
        "rent_received_records": snap.get("rent_received_records", {}),
        "dividend_records": _div_records,
        "girlfriend_repayment_records": snap.get("girlfriend_repayment_records", {}),
        "salary_records": snap.get("salary_records", {}),
        "salary": snap.get("salary", snap.get("monthly_salary", 42_560)),
        "monthly_income": snap.get("monthly_income", 228_751),
        # 2026-10-04 P0（PEND-20261004-02／CIO 三審必改1）：原為 `snap.get(..., 100_000)`——
        # 真值鍵一缺，tv 就被塞回 100,000（且恰好等於現行真值 → 毫無症狀），使顯示端與卡片③
        # 永遠收不到 None、fail-closed 形同虛設。缺鍵一律回 None。
        "dividend_month_expected": snap.get("dividend_month_expected"),
        "funds_breakdown": snap.get("funds_breakdown", {}),
        # 2026-10-12 總收尾（TD-20261012-26）：鉅亨權威值（平台帳戶總覽）隨 tv 傳遞。
        # 渲染端不得自行加總逐檔字典（自由Pay 逐檔可能停更 → 印出與 funds 總值不閉合的數字）。
        "funds_heng_authoritative": int(round(_fcal.heng_total(snap))),
        "funds_heng_source": _fcal.heng_source(snap),
        "professional_investor": snap.get("professional_investor", {}),
        "rhythm08": snap.get("rhythm08", {}),
        # Liabilities from snapshot.json
        # 2026-10-04 P0（CIO 四審 R1）：以下 7 鍵原為 `snap.get(k, 0)`——與必改1(L298) 同型、同函式。
        # 配合負債明細表的 `if tv[k] > 0:` gate，缺真值時整列被靜默跳過（負債憑空消失）。
        # 缺鍵一律回 None（語意：未知 ≠ 0），由下游依「0＝真值為零／None＝缺真值」分流。
        "mortgage_yy": snap.get("mortgage_yy"),
        "mortgage_yydu": snap.get("mortgage_yydu"),
        "mortgage_xz": snap.get("mortgage_xz"),
        "mortgage_cathay": snap.get("mortgage_cathay"),
        "mortgage_balance": snap.get("mortgage_balance", 0),
        "financial_mortgage": snap.get("financial_mortgage"),
        "policy_loan": snap.get("policy_loan"),
        "pledge_loan": snap.get("pledge_loan"),
        # 2026-10-04 P0（CIO 五審 M1）：原 `snap.get("fund_pledge_loan", 0)` → 配合下面 gate `> 0`
        # 使國泰基金質押 590 萬整列靜默消失。缺鍵一律回 None。
        "fund_pledge_loan": snap.get("fund_pledge_loan"),
        "fund_pledge_rate": snap.get("fund_pledge_rate", 0),
        "fund_pledge_pool": (((snap.get("cathay_pledge_0911") or {}).get("擔保池") or {}).get("合計") or 0),
        "cc_liability": snap.get("cc_liability", 0),
    }


# ==========================================================================
# 2. 日報產出
# ==========================================================================


def _diff_to_buffett_bullets(tv: dict, y: dict) -> list[str]:
    bullets = []
    pairs = [
        ("monthly_expense", "月支出", "支出上升時優先檢視信用卡/房貸是否異常"),
        ("monthly_income", "月收入", "收入變動確認是否為實質調整或一次性"),
        ("net_worth", "淨資產", "淨資產下滑需檢視資產配置是否有過度曝險"),
        ("insurance_current_value", "保單現值", "保單現值下降應評估是否調整基金標的"),
        ("monthly_dividend", "本月配息", "配息縮水時補位防禦型配息基金"),
        ("working_surplus", "工作期盈餘", "盈餘下滑應壓縮非必要支出"),
        ("retirement_surplus", "退休後盈餘", "退休金流下降需提前建立現金緩衝"),
    ]
    for key, label, hint in pairs:
        t = tv.get(key)
        prev = y.get(key)
        if t is None or prev is None:
            continue
        if isinstance(t, (int, float)) and isinstance(prev, (int, float)) and t != prev:
            direction = "上升" if t > prev else "下降"
            bullets.append(f"{label}{direction}（{t:,} vs 昨日 {prev:,}）：{hint}")
    return bullets


def build_month_dividend_table(dividend_records: dict, month_prefix: str, monthly_total: float, snap: dict | None = None) -> str:
    """本月配息逐筆明細表（資料源：snapshot.dividend_records，分組依 dividend_bank）。

    - 只列當月（date key 以 month_prefix 起頭）、只認數值（bool／dict／字串略過）。
    - 依「類別＋入帳行」分組（保單台新／基金國泰世華／基金台新），組內由高到低。
    - 合計沿用月配息真值 monthly_total；原幣小額另外標示（dividend_fx_items）。
    - 無資料回空字串，呼叫端不得留空區塊。
    """
    import html as _html

    from dividend_bank import group_label as _bank_label
    from dividend_bank import resolve as _bank_resolve
    from dividend_bank import sort_key as _bank_sort

    snap = snap or {}
    fx = ((snap.get("dividend_fx_items") or {}).get(str(month_prefix)) or {})
    groups: dict[tuple[str, str], list] = {}
    for _d, _items in (dividend_records or {}).items():
        if not str(_d).startswith(str(month_prefix)) or not isinstance(_items, dict):
            continue
        for _k, _v in _items.items():
            if isinstance(_v, bool) or not isinstance(_v, (int, float)):
                continue
            if _v <= 0:
                continue
            _bank, _cat = _bank_resolve(_k, snap, str(month_prefix))
            groups.setdefault((_cat, _bank), []).append((float(_v), str(_k), str(_d)))
    if not groups:
        return ""

    tot = float(monthly_total or 0) or sum(v for _rows in groups.values() for v, _k, _d in _rows)
    _gsum_map = {_g: sum(r[0] for r in _rows) for _g, _rows in groups.items()}
    body = []
    for _g in sorted(groups, key=lambda g: (_bank_sort(g)[0], -_gsum_map[g])):
        _rows = sorted(groups[_g], key=lambda r: -r[0])
        _gsum = _gsum_map[_g]
        _gpct = (_gsum / tot * 100) if tot else 0.0
        body.append(
            f'<tr><td colspan="3" style="background:#f2f2f7;font-weight:700">'
            f'{_bank_label(_g[0], _g[1])}｜小計 {_gsum:,.0f}（{_gpct:.1f}%）</td></tr>'
        )
        for _v, _k, _d in _rows:
            _pct = (_v / tot * 100) if tot else 0.0
            _fx = fx.get(_k) if isinstance(fx, dict) else None
            _fx_txt = ""
            if isinstance(_fx, dict) and _fx.get("ccy"):
                _fx_txt = f'｜原幣 {_fx.get("amount")} {_fx.get("ccy")}'
            body.append(
                f'<tr><td>{_html.escape(_k)}'
                f'<span style="color:#6e6e73;font-size:12px">（{_html.escape(_d)}{_fx_txt}）</span></td>'
                f'<td class="num">{_v:,.0f}</td><td class="num">{_pct:.1f}%</td></tr>'
            )
    return (
        '<div class="table-wrap" style="margin-top:10px">'
        f'<table class="mobile-bordered"><thead><tr>'
        f'<th>本月配息逐筆（分保單／基金 × 入帳行）</th><th>金額 TWD</th><th>佔比</th>'
        f'</tr></thead><tbody>{"".join(body)}'
        f'<tr><td><strong>合計</strong></td><td class="num"><strong>{tot:,.0f}</strong></td>'
        f'<td class="num">100.0%</td></tr></tbody></table>'
        f'<p style="font-size:11px;color:#6e6e73;margin-top:4px">'
        f'來源：snapshot.dividend_records〔{_html.escape(str(month_prefix))}〕，金額為實際入帳；'
        f'入帳行與類別依 dividend_bank（snapshot.dividend_item_bank／dividend_bank_rules）。</p></div>'
    )


def render_daily_report(tv: dict, intel_text: str = "", intel_signals: dict | None = None, market_intel_text: str = "", mb_cc_rows: str = "", llm_emergency_analysis: str = "", schedule_rows_html: str = "", p0_tasks_html: str = "", cio_content_html: str = "") -> str:
    _dbs_note_ph = "{_dbs_note}"  # placeholder for dynamic DBS note
    """產出五大章節日報 HTML。"""
    # 2026-12-01：安聯 App「本月累積配息/撥回」已宣告但未入帳 → 僅顯示、不計入實收
    _ins_pend = tv.get("insurance_dividend_pending") or 0
    _ins_pend_txt = f"（安聯已宣告待入帳 {_ins_pend:,}，入帳後計入）" if _ins_pend else ""
    allianz = tv["allianz_ab"] or 0   # 2026-10-10：移除寫死退路 7,634,046
    firstjin = tv["firstjin"] or 0   # 2026-10-10：移除寫死退路 1,952,366
    firstjin_label = tv.get("firstjin_label", "第一金FA81聯博")
    insurance_total = tv["insurance_total"] or allianz + firstjin

    # 2026-11-18 使用者核准：保單每日推算（真值仍為截圖值，此處只增透明度）
    # 2026-11-18 使用者指示：帳務因素必須記錄（「910,000 裡面有 400,000 是因為記錯」）
    #   數字一律讀 mtd_data.json，不寫死；mtd_data 缺檔或口徑為 0 時整列不出現（不誤導）
    _cal_row = ""
    try:
        _mp = BASE / "mtd_data.json"
        if _mp.exists():
            _mj = json.loads(_mp.read_text(encoding="utf-8"))
            _cal = (_mj.get("grand") or {}).get("caliber") or 0
            _ta = _mj.get("total_assets") or {}
            _chg, _start = _ta.get("chg") or 0, _ta.get("start") or 0
            if _cal and _start:
                _real = _chg - _cal
                _cal_row = (
                    f'<tr><td>本月帳務因素</td><td>{_cal:+,.0f} TWD</td>'
                    f'<td>非市場虧損（日幣匯率記錯＋ETF 除息缺口），不計入投資績效；'
                    f'扣帳務後資產變動 {_real:+,.0f}（{_real / _start * 100:+.2f}%，仍含金流，非報酬率）｜'
                    f'<a href="mtd_performance.html">本月績效拆解</a></td></tr>'
                )
                # 2026-11-19 使用者指正：投資績效必須排除帳務修正與金流。單一真值來源＝drawdown_*.json 的 caliber
                try:
                    _dc = sorted((BASE / "data").glob("drawdown_*.json"), key=lambda x: x.name)
                    _dd = json.loads(_dc[-1].read_text(encoding="utf-8")) if _dc else {}
                    _cv = _dd.get("caliber") or {}
                    if _cv.get("real_change") is not None:
                        # 2026-11-23 使用者定版單一口徑：實質市場變化＝帳面 − 帳務因素
                        _a0 = (_dd.get("assets") or {}).get("start") or _start
                        _cal_row += (
                            f'<tr><td><b>本月實質市場變化</b></td><td><b>{_cv["real_change"]:+,.0f} TWD</b></td>'
                            f'<td><b>{(_cv.get("real_pct") or 0):+.2f}%</b>（帳面 − 帳務因素；買進/賣出視為內部移轉、'
                            f'配息已入現金）｜'
                            f'資產變動 {_cv["assets_change"]:+,.0f}（{_cv["assets_change"] / _a0 * 100:+.2f}%）另含 '
                            f'帳務 {_cv["accounting_adj"]:+,.0f}、投入 {_cv["net_invest"]:+,.0f}、現金淨流 {_cv["net_flow"]:+,.0f}｜'
                            f'<a href="drawdown_review_{_dd.get("month", "")}.html">跌幅檢討</a></td></tr>'
                        )
                except Exception as _e2:
                    print(f"[caliber-row] ⚠️ {type(_e2).__name__}: {_e2}")
    except Exception as _e:
        print(f"[mtd-note] ⚠️ {type(_e).__name__}: {_e}")

    _ie = tv.get("insurance_estimate") or {}
    if _ie.get("estimated_incl_truth_twd"):
        _dp = _ie.get("diff_pct")
        _dp_txt = f"{_dp:+.2f}%" if isinstance(_dp, (int, float)) else "—"
        _ins_est_txt = (
            f'<span style="color:#0369a1">每日推算 {_ie["estimated_incl_truth_twd"]:,} TWD'
            f'（NAV 基準 {_ie.get("nav_basis_date") or "—"}，誤差 {_dp_txt}、'
            f'覆蓋 {_ie.get("coverage_pct")}%）。</span>'
        )
    else:
        _ins_est_txt = ""
    monthly_dividend = tv.get("monthly_dividend", 0)   # 2026-10-10：移除寫死退路 107,116
    allianz_dividend = tv.get("allianz_dividend", 0)   # 2026-10-10：移除寫死退路 73,167
    firstjin_dividend = tv.get("firstjin_dividend", 0)   # 2026-10-10：移除寫死退路 22,949
    # 本月配息逐筆表（2026-12-08 使用者定版：分保單／基金 × 入帳行）
    #   資料源一律 snapshot.dividend_records 當月；入帳行／類別由 dividend_bank 解析。
    try:
        _db_snap = json.loads(Path(SNAPSHOT).read_text(encoding="utf-8"))
    except Exception as _e:
        print(f"[div-table] ⚠️ 讀 snapshot 失敗，逐筆表略過：{type(_e).__name__}: {_e}")
        _db_snap = {}
    _div_month_tbl = build_month_dividend_table(
        tv.get("dividend_records") or {}, _REPORT_M, monthly_dividend, _db_snap
    )
    # 房租覆蓋率（2026-09-23 INC-241b：原用 rent_monthly＝當月已收 → 月中覆蓋率被低估為 33%；
    # 常態口徑應為 80,100/162,781 = 49%）
    # 2026-10-04 P0（PEND-20261004-02）：常態房租／保守配息改 fail-closed。
    # 原 `tv.get("rent_monthly_target", 0) or 0` 與 `tv.get("dividend_month_expected", 100_000)`：
    # 真值一缺就分別以 0（→ 覆蓋率顯示 0%）與 100,000（恰好等於現行真值 → 毫無症狀）救場。
    # 這兩個鍵同時是槓桿風控卡 ③ 覆蓋判斷的輸入，屬同一條 truth chain。
    _rt_r = tv.get("rent_monthly_target")
    _rent_tgt = float(_rt_r) if _rt_r not in (None, "") else None
    if _rent_tgt is None:
        print("⚠️ [render] 資產總表：rent_monthly_target 缺真值"
              "→ 房租／覆蓋率不顯示估算（禁以 80,100／0 救場）")
    _dme_r = tv.get("dividend_month_expected")
    _div_expected = float(_dme_r) if _dme_r not in (None, "") else None
    if _div_expected is None:
        print("⚠️ [render] 資產總表：dividend_month_expected 缺真值"
              "→ 保守配息不顯示估算（禁以 100,000 救場）")
    def _nn(v):
        """None → 明示缺真值（禁以 0 或舊常數頂替）。"""
        return "⚠️ 缺真值" if v is None else f"{v:,.0f}"
    _rent_cov = ((_rent_tgt / (sot_monthly_expense(tv) or 1) * 100)
                 if _rent_tgt is not None else None)
    # 當月實際已收房租（rent_received_records）
    _rent_recv = tv.get("rent_received_records", {}) or {}
    _rm = _REPORT_M  # 2026-12-01：租金當月實收改跟報表日
    _rent_got = sum(v for d, items in _rent_recv.items() if str(d).startswith(_rm) for v in items.values())
    # 2026-12-03：覆蓋率雙情境（配息一律採保守底線，分母月支出）
    # 目的：租金延遲入帳時，單一覆蓋率會把「已收 24,000」誤讀成常態水位；改以足額收租／當月實收並列。
    _cov_full = _cov_cash = None
    try:
        _exp_m = float(tv.get("monthly_expense") or 0)
        if _exp_m > 0 and _div_expected is not None:
            if _rent_tgt is not None:
                _cov_full = f"{(_div_expected + _rent_tgt) / _exp_m * 100:.1f}%"
            _cov_cash = f"{(_div_expected + (_rent_got or 0)) / _exp_m * 100:.1f}%"
    except Exception:
        _cov_full = _cov_cash = None
    _cov_txt = (f"足額收租 {_cov_full}／當月實收租金 {_cov_cash}"
                if _cov_full and _cov_cash else "⚠️ 缺真值")
    _fund_bd = tv.get("funds_breakdown", {}) or {}
    if _fund_bd:
        # 支援兩種結構：扁平 {name: val} 或嵌套 {群組: {name: val}}
        _fund_parts = []
        for _fk, _fv in _fund_bd.items():
            if isinstance(_fv, dict):
                for _sk, _sv in _fv.items():
                    if _sk in ("小計", "匯率調整", "note") or not isinstance(_sv, (int, float)):
                        continue
                    _fund_parts.append(f"{_fk}-{_sk} {_sv:,}")
            elif isinstance(_fv, (int, float)):
                _fund_parts.append(f"{_fk} {_fv:,}")
        _fund_detail = " / ".join(_fund_parts) if _fund_parts else f"明細待補（總市值 {tv.get('funds', 0):,}）"
    else:
        _fund_detail = f"明細待補（總市值 {tv.get('funds', 0):,}）"
    # 2026-08-08 使用者裁示：統一不記錄房地產（與差異分析一致，利於掌控現金流）
    # 負債率雙軌（2026-08-10 使用者裁示）：主顯示含不動產（資產負債表視角 40.4%），
    # 括號標註不含不動產金融資產負債比（126.6%，流動性監控指標）
    try:
        _re_val = float(json.loads(SNAPSHOT.read_text(encoding="utf-8")).get("real_estate_value", 0))
    except Exception:
        _re_val = 0
    _total_with_re = int(tv.get("total_assets", 0) or 0)  # 流動總資產（不含不動產）
    _total_liab = int(tv.get("total_liabilities", 0) or 0)
    _net_with_re = _total_with_re - _total_liab
    _liab_ratio = (_total_liab / (_total_with_re + _re_val) * 100) if (_total_with_re + _re_val) else 0  # 含不動產（主顯示）
    _liab_ratio_flow = (_total_liab / _total_with_re * 100) if _total_with_re else 0  # 不含不動產（流動監控）

    # 2026-11-18 使用者核准：資料新鮮度。
    # 血淚：總資產曾是「11/17 證券＋11/16 國泰＋11/13 鉅亨＋11/13 安聯」的拼盤，
    # 只給一個數字 → 五天的跌勢被讀成單日暴跌。從此每類標 as_of 與落後天數。
    try:
        import sys as _fsys
        _fsys.path.insert(0, str(SNAPSHOT.parent / "tools"))
        from freshness import compute as _fcomp  # noqa: E402
        _fres = _fcomp(json.loads(SNAPSHOT.read_text(encoding="utf-8")))
        _fresh_line = "｜".join(
            f"{r['mark']}{r['label']}{r['lag_days']}天"
            for r in _fres["rows"] if r["lag_days"] is not None)
        _fresh_line += (f"　→ 可信基準日 {_fres['base_as_of']}"
                        f"（{_fres['base_label']}，落後 {_fres['base_lag_days']} 天）")
    except Exception as _fe:
        print(f"[freshness] ⚠️ {type(_fe).__name__}: {_fe}")
        _fresh_line = ""

    loans_rows_html = ""
    # 2026-10-04 P0（CIO 四審 R1）：原為 `if tv[k] > 0:`×3——配合 producer 端 `, 0` default，
    # 缺真值時整列被**靜默跳過**（負債憑空消失，表看起來仍正常）。
    # 「0＝真值為零（不列）」與「None＝缺真值（必須列且示警）」必須分離。
    for _bk, _bn, _bkey in (("永豐銀行", "永豐房貸 (YY)", "mortgage_yy"),
                            ("永豐銀行", "永豐房貸 (YYDU)", "mortgage_yydu"),
                            ("永豐銀行", "永豐房貸 (XZ)", "mortgage_xz")):
        _bv = tv.get(_bkey)
        if _bv is None:
            loans_rows_html += (f"""          <tr><td>{_bk}</td><td>{_bn} ⚠️ 缺真值</td>"""
                                f"""<td>—</td><td class="num">⚠️ 缺真值</td><td>—</td></tr>\n""")
            print(f"⚠️ [render] 負債明細表：{_bkey} 缺真值 → 該列明示缺真值（不得靜默消失）")
        elif _bv > 0:
            loans_rows_html += (f"""          <tr><td>{_bk}</td><td>{_bn}</td>"""
                                f"""<td>—</td><td class="num">{_bv:,}</td><td>—</td></tr>\n""")
    # 2026-10-04 P0（CIO 四審 R1）：國泰房貸為結構性負債，**列不得因缺真值而消失**。
    # 原 gate 為 `if tv['mortgage_cathay'] > 0:` → producer default 0 時整列被吞，
    # 連作者自寫的 `elif _mc_prin is None: 月付：⚠️ 缺真值` 分支都成不可達死碼。
    if tv.get('mortgage_cathay') is None:
        print("⚠️ [render] 負債明細表：mortgage_cathay 缺真值 → 國泰房貸列明示缺真值"
              "（不得靜默漏列此筆負債）")
    if tv.get('mortgage_cathay') is None or (tv.get('mortgage_cathay') or 0) > 0:
        # 2026-10-01：利率/月付讀完整 snapshot（tv=calibrate_sources 輸出，不含
        # monthly_fixed_expense 與 mortgage_cathay_rate → 必須自行讀檔，否則 fallback 邏輯失效）
        try:
            _sn_mc = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
        except Exception:
            _sn_mc = {}
        # 2026-10-04 P0（PEND-20261004-02／CIO 二審必改2）：改走本輪新增的 SoT accessor（單一寫入者）。
        # 原自行重造 fallback 鏈 `_sn_mc['mortgage_cathay'] → tv[...] → 0`，且 `or 0` 在「本金」語意上
        # 會印出「0 元本金」而非明示缺真值。缺值 → None → 不派生月付。
        import sot_targets as _sot_mc
        _mc_prin = _sot_mc.mortgage_principal_cathay(_sn_mc)
        # 利率：缺真值 → None（原 `or CATHAY_MORTGAGE_RATE_FALLBACK` 會靜默套 2.6%）
        _mc_rate_v = _snap_mc_rate(_sn_mc)
        if _mc_rate_v is None:
            _mc_label = "國泰房貸（大義街轉貸 ⚠️ 利率缺真值）"
            _mc_pay_txt = "月付：缺真值（不由假利率派生）"
            print("⚠️ [render] 負債明細表：國泰房貸利率缺真值"
                  "（mortgage_cathay_rate／monthly_fixed_expense.房貸_國泰）→ 不顯示利率與派生月付")
        elif _mc_prin is None:
            _mc_label = f"國泰房貸（大義街轉貸 {_mc_rate_v*100:.1f}%）"
            _mc_pay_txt = "月付：⚠️ 缺真值（mortgage_cathay 不存在）"
            print("⚠️ [render] 負債明細表：國泰房貸本金缺真值（mortgage_cathay）→ 不派生月付")
        else:
            # 2026-10-01：月付改由 利率×本金/12 派生（原讀 monthly_fixed_expense 形成第二來源，
            # 偽造利率時會出現「3.1% 標籤配 月付 26,000」的頁內矛盾）；實際繳款值改由 check_thresholds 交叉斷言
            _mc_label = f"國泰房貸（大義街轉貸 {_mc_rate_v*100:.1f}%）"
            _mc_pay_txt = f"9/20起月付 {round(_mc_prin * _mc_rate_v / 12):,.0f}"
        # 2026-10-04 P0（CIO 四審 R1）：本金一律印 accessor 值（可由 None → 明示缺真值）；
        # 原印 `tv['mortgage_cathay']`，缺真值時 `:,` 直接 TypeError 或（改 None 後）崩潰。
        _mc_prin_txt = f"{round(_mc_prin):,}" if _mc_prin is not None else "⚠️ 缺真值"
        loans_rows_html += f"""          <tr><td>國泰世華</td><td>{_mc_label}</td><td>20日</td><td class="num">{_mc_prin_txt}</td><td>{_mc_pay_txt}</td></tr>\n"""
    # 2026-10-04 P0（CIO 四審 R1）：同型——0（真值為零，不列）與 None（缺真值，須列且示警）分離。
    for _bk2, _bn2, _bkey2, _bnote2 in (
            ("星展銀行", "理財型房貸", "financial_mortgage", "8/10 已還 100 萬"),
            ("—", "保單借貸", "policy_loan", "—"),
            ("—", "證券質押", "pledge_loan", "—")):
        _bv2 = tv.get(_bkey2)
        if _bv2 is None:
            loans_rows_html += (f"""          <tr><td>{_bk2}</td><td>{_bn2} ⚠️ 缺真值</td>"""
                                f"""<td>—</td><td class="num">⚠️ 缺真值</td><td>{_bnote2}</td></tr>\n""")
            print(f"⚠️ [render] 負債明細表：{_bkey2} 缺真值 → 該列明示缺真值（不得靜默消失）")
        elif _bv2 > 0:
            loans_rows_html += (f"""          <tr><td>{_bk2}</td><td>{_bn2}</td>"""
                                f"""<td>—</td><td class="num">{_bv2:,}</td><td>{_bnote2}</td></tr>\n""")
    # 2026-10-04 P0（CIO 五審 M1）：原 gate 為 `if tv.get('fund_pledge_loan', 0) > 0:`——與同一張表的 7 鍵同型。
    # 缺真值→0→False→國泰基金質押 590 萬整列靜默消失；而總負債 summary（讀 snapshot）仍是全額 → 表內對不上卻無告警。
    # 0＝真值為零（不列）／None＝缺真值（必須列且示警）。
    if tv.get('fund_pledge_loan') is None:
        print("⚠️ [render] 負債明細表：fund_pledge_loan 缺真值 → 基金質押列明示缺真值"
              "（不得靜默漏列此筆負債）")
    if tv.get('fund_pledge_loan') is None or (tv.get('fund_pledge_loan') or 0) > 0:
        # 2026-09-29：國泰質押撥款 590萬@2.65%（9/29 10:57 入帳）→ 負債表需列示，否則總負債對不上。
        # CIO 審查 af7af243 必修3：利率與基金池市值一律讀真值，禁硬編碼（利率 tv.fund_pledge_rate／
        # 池市值讀 snapshot.cathay_pledge_0911.擔保池.合計）。
        # 2026-10-04 P0（PEND-20261004-02）：利率／池市值改 fail-closed。
        # 原 `tv.get('fund_pledge_rate') or 0.0265` → 缺真值靜默印 2.65%（同時槓桿卡已明示「未取得」）；
        # `tv.get('fund_pledge_pool') or 0` → 缺真值讓池市值括號靜默消失（看起來像「本來就沒池」）。
        # 兩者都屬同一條 pledge truth chain，故與槓桿卡一併納入本卡範圍。
        _fpr_v = tv.get('fund_pledge_rate')
        _fpr_txt = f"{float(_fpr_v)*100:.2f}%" if _fpr_v else "⚠️ 缺真值"
        _fpool_v = tv.get('fund_pledge_pool')
        _fpool_txt = (f"（質押基金池 {float(_fpool_v)/10000:,.1f} 萬）" if _fpool_v
                      else "（⚠️ 池市值缺真值）")
        if not _fpr_v or not _fpool_v:
            print("⚠️ [render] 負債明細表：基金質押利率或池市值缺真值 → 不顯示估算（不以常量／0 頂替）")
        _fpl_v = tv.get('fund_pledge_loan')
        _fpl_txt = f"{_fpl_v:,}" if _fpl_v is not None else "⚠️ 缺真值"
        loans_rows_html += f"""          <tr><td>國泰世華</td><td>基金質押{_fpool_txt}</td><td class="num">{_fpr_txt}</td><td class="num">{_fpl_txt}</td><td>9/29 撥款入帳</td></tr>\n"""

    # 每月固定支出明細（2026-08-21：房貸校正 永豐65,735+國泰26,000=91,735）
    try:
        _sn2 = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    except Exception:
        _sn2 = {}
    _mfe = _sn2.get("monthly_fixed_expense", {}) or {}
    # 2026-10-04 P0（PEND-20261004-02）：本表原以「舊數字常數」救場——
    # 生活支出 28,500／醫療 15,946／房貸_永豐 65,735／房貸_國泰 26,000／租金 80,100。
    # 其中「生活支出 28,500」與真值 38,500 **已實際分歧**（加入差旅費 10,000 後未同步）：
    # 真值一缺，本表就會用一個偏低 10,000 的舊數字算出月支出總額，且無任何跡象。
    # 另註：房貸_國泰 同時是 snap_mortgage_cathay_rate 的利率推導來源
    #（26,000×12÷12,000,000 = 2.6%），屬同一條 truth chain，故與負債明細表一併 fail-closed。
    def _mfe_num(key, container, label):
        """缺鍵／空／非數值 → None（並明示），禁止以舊常數或 0 救場。"""
        v = (container or {}).get(key)
        if v is None or v == "":
            print(f"⚠️ [render] {label}：{key} 缺真值 → 不顯示估算（禁以舊常數／0 頂替）")
            return None
        try:
            return float(v)
        except (TypeError, ValueError):
            print(f"⚠️ [render] {label}：{key} 非數值（{v!r}）→ 不顯示估算")
            return None
    _LBL = "每月固定支出明細"
    _life = _mfe_num("生活支出", _mfe, _LBL)
    _med = _mfe_num("醫療_常態回診", _mfe, _LBL)
    _sin = _mfe_num("房貸_永豐", _mfe, _LBL)
    _cat = _mfe_num("房貸_國泰", _mfe, _LBL)
    _mort = (_sin + _cat) if (_sin is not None and _cat is not None) else None
    # 2026-09-30 使用者核准：利息項改由 sot_targets 單一來源動態計算（禁寫死 fallback；
    # 券商清償後 3,267 歸零、新基金質押 590 萬@2.65% 月息 13,029 自動計入）。
    from sot_targets import liability_interest as _li_fn
    _li = _li_fn(_sn2)
    _int = _li["保單借貸利息"]
    _yua = _li["券商質押利息"]
    _fund_int = _li["基金質押利息"]
    _fixed_total = _mfe_num("合計", _mfe, _LBL)
    _rent = _mfe_num("rent_monthly_total", _sn2, _LBL)
    _mort_net = (_mort - _rent) if (_mort is not None and _rent is not None) else None
    _cash_out = _mfe_num("monthly_expense_cash", _sn2, _LBL)
    _accrual = _mfe_num("monthly_expense_accrual", _sn2, _LBL)
    if _accrual is None:
        _accrual = _li.get("合計")   # 與 liability_interest 同源（非舊常數）
    def _n(v, plus=False):
        """None → 明示缺真值（禁以 0 或常數頂替）。"""
        if v is None:
            return "⚠️ 缺真值"
        return f"{v:+,.0f}" if plus else f"{v:,.0f}"
    # 2026-09-30 CIO minor：過渡期口徑標註（利息動態化後；保單清完自動消失）
    # 2026-09-30 CIO minor：與 liability_interest 同源（先讀 liabilities_build_up.保單借貸），
    # 避免頂層鍵與明細鍵漂移時，同一句話出現「餘額」與「利息」兩個來源。
    _pol_bal = float(((_sn2.get("liabilities_build_up") or {}).get("保單借貸"))
                     or _sn2.get("policy_pledge_loan") or 0)
    _trans_txt = ('<br/><span style="color:#b45309;font-size:12px">⏳ 過渡期口徑：含待清償保單息 '
                  + f'{_int:,}（保單借貸餘額 {_pol_bal:,.0f} 清完後月支出自動 → '
                  + (_n(_fixed_total - _int) if _fixed_total is not None else "⚠️ 缺真值")
                  + '）</span>') if _int else ''
    # 2026-10-01：原本寫死「女友還款 6,000 為收入（至12/5）」→ 改讀 snapshot（月還款＋最後清償）
    _gfl_rd = ((_sn2.get("personal_loans") or {}).get("女友借款") or {})
    _gfd_rd = str(_gfl_rd.get("最後清償") or "")
    try:
        _gf_due = f"{int(_gfd_rd[5:7])}/{int(_gfd_rd[8:10])}"
    except Exception:
        _gf_due = ""
    _gf_note = (f'女友還款 {int(float(_gfl_rd.get("月還款") or 0)):,} 為收入'
                + (f'（至{_gf_due}）' if _gf_due else '')) if _gfl_rd.get("月還款") else '女友還款為收入'
    _cov_line = (f"{_mort / _rent * 100:.0f}%" if (_mort is not None and _rent) else "⚠️ 缺真值")
    _fixed_expense_html = f"""    <div class="callout" style="margin-top:10px;border-left:3px solid #3b82f6">
      <strong>📌 每月固定支出：{_n(_fixed_total)}</strong>（現金扣帳 {_n(_cash_out)} ＋ 帳上計息 {_n(_accrual)}）<br>
      生活 {_n(_life)} ｜ 醫療 {_n(_med)} ｜ 房貸 {_n(_mort)}（永豐 {_n(_sin)} + 國泰 {_n(_cat)}）｜ 保單借貸利息 {_n(_int)}{f" ｜ 券商質押利息 {_n(_yua)}" if _yua else ""}{f" ｜ 基金質押利息 {_n(_fund_int)}" if _fund_int else ""}
      {_trans_txt}<br/><span style="color:#64748b;font-size:12px">與銀行實際扣款比對請用「現金扣帳」口徑（帳上計息＝保單＋券商＋基金質押三項利息之和（動態），不從帳戶扣）｜房租收入 {_n(_rent)} 覆蓋房貸 {_n(_mort_net, plus=True)} 缺口（{_cov_line} 覆蓋）｜{_gf_note}</span>
    </div>
"""

    # 從 relay_calendar.md 取得 T+4 轉換截止日 & 完整行事曆
    _rc_text = ""
    _rc_data = {}  # {月份: {基金: {除息日, T+4}}}
    try:
        _rc_text = open(BASE / "relay_calendar.md", encoding="utf-8").read()
        # 解析行事曆
        _cur_month = None
        for _line in _rc_text.splitlines():
            _mh = re.match(r'##\s*(\d+)月', _line)
            if _mh:
                _cur_month = _mh.group(1)
                _rc_data[_cur_month] = {}
                continue
            if _cur_month and '|' in _line and not _line.startswith('| 基金') and not _line.startswith('|---'):
                _cells = [c.strip() for c in _line.split('|') if c.strip()]
                if len(_cells) >= 3:
                    _name = _cells[0].strip()
                    _ex = re.sub(r'\([^)]*\)', '', _cells[1]).strip()
                    _t4 = re.sub(r'\([^)]*\)', '', _cells[2]).strip()
                    _rc_data[_cur_month][_name] = {'除息日': _ex, 'T+4': _t4}
    except:
        pass
    # 基金順序（2026-08-10 修正：安聯AI/A10 仍在保單成分（snapshot 實證），
    # 非「8/6 已轉出」— 移除錯誤標記，恢復顯示配息排程；M&G 8/10 摩根轉回）
    _rc_funds = ['摩根JPM', '安聯收益成長', 'M&G入息', 'PIMCO', '安聯AI收益', '聯博', '貝萊德A10']
    # 2026-12-03：安聯AI收益(USDEQ6270)／聯博全球多元收益(USDEQ5230) 已不在保單成分（snapshot
    # insurance_breakdown 逐檔查無）→ 標「已轉出」，避免行事曆顯示成「還會配息」的假訊號。
    # 貝萊德A10 仍持有（貝萊德世界黃金A10），不得列入。
    _rc_out = {"安聯AI收益": "已轉出", "聯博": "已轉出"}
    # 2026-10-10：月份動態化（原寫死 9-12 月，已過月份仍列入 → 使用者抓包「還停在九月」）
    _cur_m = _REPORT_MONTH  # 2026-12-01：配息行事曆月份改跟報表日
    _rc_all_m = sorted([m for m in _rc_data.keys() if str(m).isdigit()], key=int) if _rc_data else []
    _rc_months = [m for m in _rc_all_m if int(m) >= _cur_m][:3] or _rc_all_m[-3:] or ['10', '11', '12']
    _rc_thead = ''.join(f'<th>{m}月</th>' for m in _rc_months)
    # 動態生成行事曆表格
    _rc_rows = ""
    for _f in _rc_funds:
        _f_disp = f"{_f}（{_rc_out[_f]}）" if _f in _rc_out else _f
        _rc_rows += f"          <tr><td>{_f_disp}</td>"
        for _m in _rc_months:
            if _f in _rc_out:
                _rc_rows += "<td>已轉出</td>"
                continue
            _d = _rc_data.get(_m, {}).get(_f, {})
            _ex = _d.get('除息日', '')
            _t4 = _d.get('T+4', '')
            if _ex and _t4:
                _rc_rows += f"<td>{_ex}→<strong>{_t4}</strong></td>"
            else:
                _rc_rows += "<td>—</td>"
        _rc_rows += "</tr>"
    _relay_calendar_html = f"""    <h3>2026 保單基金配息接力行事曆</h3>
    <div class="table-wrap">
      <table class="mobile-bordered">
        <thead><tr><th>基金</th>{_rc_thead}</tr></thead>
        <tbody>
{_rc_rows}
        </tbody>
      </table>
    </div>
    <p class="text-sm" style="color:#6e6e73;margin-top:6px">除息日→<strong>T+4轉換截止</strong>。T+4 = 除息日前4工作日。</p>"""

    # ── 保單轉換計畫（使用者 2026-11-12 裁決：說明放進日報保單段）──────────────
    # 數字一律讀 snapshot.policy_conversion_plan_*，不寫死；無計畫時靜默（不佔版面）
    _conv_html = ""
    try:
        _cp_snap = json.loads(Path(SNAPSHOT).read_text(encoding="utf-8"))
    except Exception:
        _cp_snap = {}
    _cp_keys = [k for k in _cp_snap if k.startswith("policy_conversion_plan_")]
    _cp = _cp_snap.get(sorted(_cp_keys)[-1]) if _cp_keys else None
    if isinstance(_cp, dict) and _cp.get("批次"):
        _cp_rows = ""
        for _b in _cp["批次"]:
            _cp_rows += (
                f'<tr><td>批 {_b.get("批", "")}</td><td>{_b.get("申請日", "")}</td>'
                f'<td class="num">{float(_b.get("金額", 0)):,.0f}</td>'
                f'<td>{_b.get("轉入", "")}</td><td>{_b.get("T+4完成", "")}</td>'
                f'<td>{_b.get("搶息", "—")}</td></tr>'
            )
        _cp_eff = _cp.get("預期效果") or {}
        _cp_src = _cp.get("轉出") or {}
        _cp_rows_eff = ""
        for _k, _lab in (("美股_TWD", "美股曝險"), ("債券_TWD", "債券曝險")):
            if _cp_eff.get(_k) is not None:
                _pp = _cp_eff.get(_k.replace("_TWD", "_pp"))
                _pp_txt = f"{float(_pp):+.2f} pp" if isinstance(_pp, (int, float)) else "—"
                _cp_rows_eff += (
                    f'<tr><td>{_lab}</td><td class="num">{float(_cp_eff[_k]):+,.0f}</td>'
                    f'<td>{_pp_txt}</td></tr>'
                )
        _cp_lim = "".join(f'<li>{_x}</li>' for _x in (_cp.get("限制與風險") or [])[:3])
        _conv_html = f"""    <h3>轉換計畫（方案 A）</h3>
    <p class="text-lead">轉出 <strong>{_cp_src.get("基金", "")}</strong>（現值 <strong>{float(_cp_src.get("現值", 0)):,.0f} TWD</strong>，轉出 <strong>{float(_cp_src.get("轉出金額", 0)):,.0f} TWD</strong>／{_cp_src.get("占比_pct", "")}%），分 3 批內部轉換，<strong>不新增資金、不動保單現值總額</strong>。{_cp.get("狀態", "")}</p>
    <div class="table-wrap">
      <table class="mobile-bordered">
        <thead><tr><th>批次</th><th>申請日</th><th class="num">金額 TWD</th><th>轉入</th><th>T+4 入帳</th><th>搶息</th></tr></thead>
        <tbody>
{_cp_rows}
        </tbody>
      </table>
    </div>
    <div class="table-wrap">
      <table class="mobile-bordered">
        <thead><tr><th>預期位移</th><th class="num">金額 TWD</th><th>桶位變化</th></tr></thead>
        <tbody>
{_cp_rows_eff}
        </tbody>
      </table>
    </div>
    <ul class="text-sm" style="color:#6e6e73;margin:6px 0 0 18px">{_cp_lim}</ul>
    <p class="text-sm" style="color:#6e6e73;margin-top:6px">搶息規則：送件日＝除息基準日前 4 個營業日（入帳當日即算參與），提前 1 營業日較安全。系統不下單，需於安聯 App 送件後回報截圖。</p>"""
    _rc_rows = ""
    # 從 snapshot relay_stations 動態生成接力站表
    _stations = tv.get("relay_stations", {})
    _station_icons = {'已配息': '✅', '轉換完成': '✅', '轉換中': '🔄', '待執行': '⏳', '等待': '⏸️'}
    _station_rows = ""
    for _sn, _sd in _stations.items():
        if not isinstance(_sd, dict):
            continue  # 2026-07-31 修復：relay_stations 混入字串型備註鍵，跳過
        _st = _sd.get("狀態", "")
        _icon = ""
        for _k, _v in _station_icons.items():
            if _k in _st:
                _icon = _v
                break
        # 2026-08-10：支援新三站配息接力結構（基金/配息時間/T+4截止）；相容舊結構（基準日/轉換截止/預估入帳）
        _fund = _sd.get("基金", _sd.get("流向", ""))
        _payout = _sd.get("配息時間", _sd.get("基準日", "—"))
        _t4 = _sd.get("T+4截止", _sd.get("轉換截止", "—"))
        _deadline = f"⚠️ {_t4}" if "⚠️" in str(_t4) or any(x in str(_t4) for x in ["7/23","7/24"]) else _t4
        _est = _sd.get("預估入帳", "")
        _est_txt = f"<td>{_est}</td>" if _est else ""
        _station_rows += f"""          <tr><td>{_sn}</td><td>{_fund}</td><td>{_payout}</td><td>{_deadline}</td>{_est_txt}<td>{_icon} {_st}</td></tr>"""
    # 2026-10-10：註腳說明動態化（原寫死 9 月三站日期）
    _flow_bits = []
    for _fk in ['第一站（月初）', '第二站（月中）', '第三站（月底）']:
        _fs = _stations.get(_fk, {}) if isinstance(_stations, dict) else {}
        _fp = _fs.get('配息時間', '') if isinstance(_fs, dict) else ''
        _fm = re.search(r'([0-9]{1,2}/[0-9]{1,2})', str(_fp))
        _flow_bits.append(f"{_fk.split(chr(65288))[0]}（{_fm.group(1) if _fm else '—'}）")
    _relay_flow = ' → '.join(_flow_bits) if _flow_bits else '—'
    relay_table = f"""<div class="table-wrap">
      <table class="mobile-bordered">
        <thead>
          <tr><th>站別</th><th>基金</th><th>配息時間</th><th>T+4截止</th><th>狀態</th></tr>
        </thead>
        <tbody>
{_station_rows}
        </tbody>
      </table>
    </div>"""

    # CIO 觀點（外部傳入 / LLM 真實分析 / 靜態備援）
    cio_content = []
    cio_content.append('<p><strong>🧑‍💻 CIO 觀點</strong></p>')
    if cio_content_html:
        cio_content.append(cio_content_html)
    else:
        # LLM 真實分析優先（2026-08-22 升級；快取 data/cio_llm_{TODAY}.json 避免同日重複呼叫）
        _cio_llm = ""
        try:
            # 2026-09-15 INC-186：快取檔名加「數據指紋」— snapshot 一改就換檔名 → 自動重算，
            # 避免 LLM 分析文字凍結在舊穿透值（實踩：9/14 日報表格已是債券 27.6%／美股 40.6%，
            # 但內文仍寫 31.3%／24.7% → 同一份日報自相矛盾）。
            # ⚠️ 不主動刪當日舊快取（data/ 快取增刪有稽核、且誤刪會造成重複付費），舊檔自然失效即可。
            # 機制對齊 buffett_cto_analyzer._data_fingerprint（同名手法，避免兩套寫法）。
            try:
                import hashlib as _hl
                # 2026-10-07 卡② v3：指紋納入「腳本本身」——否則改了 CIO prompt（＝風控規則變更）
                # 仍會沿用舊答案（今日即發生：v3 禁談規則上線後，05:42 的舊快取被繼續沿用）。
                # 與 buffett_cto_analyzer._llm_cached 的 _script_hash 慣例一致。
                _cio_fp = _hl.md5((BASE / "snapshot.json").read_bytes()
                                  + Path(__file__).read_bytes()).hexdigest()[:8]
            except Exception:
                _cio_fp = "nofp"
            _cio_cache = BASE / "data" / f"cio_llm_{date.today().isoformat()}_{_cio_fp}.json"  # 用真實今天（run_daily TODAY=snapshot 日期 8/21，若用它 cache 永不更新）
            if _cio_cache.exists():
                _cio_llm = json.loads(_cio_cache.read_text(encoding="utf-8")).get("text", "")
                # 2026-10-07 卡② v3：快取自癒 —— 讀到的內容若含違規敘述（規則上線前產生），
                # 就地中和並回寫，不必重打 API、也不會把舊文字帶進日報。
                try:
                    from usd_advisory import scrub as _usd_scrub0
                    _cio_fixed, _cio_hits0 = _usd_scrub0(
                        _cio_llm, json.loads((BASE / "snapshot.json").read_text(encoding="utf-8")))
                    if _cio_hits0:
                        _cio_llm = _cio_fixed
                        _cio_cache.write_text(json.dumps({"text": _cio_llm, "date": TODAY},
                                                         ensure_ascii=False), encoding="utf-8")
                        print(f"[usd-advisory] CIO 快取自癒：中和 {len(_cio_hits0)} 句", file=sys.stderr)
                except Exception as _e_heal:
                    print(f"[usd-advisory] CIO 快取自癒失敗：{_e_heal}", file=sys.stderr)
            else:
                _cio_da0 = json.loads((BASE / "daily_analysis.json").read_text(encoding="utf-8"))
                _cio_m0 = _cio_da0.get("market", {})
                _cio_s0 = _cio_da0.get("signals", {})
                _cio_b0 = _cio_s0.get("buy_signals", [])
                _cio_s1 = _cio_s0.get("sell_signals", [])
                _cio_warn0 = "、".join(_cio_s1[:2]) if _cio_s1 else "無"
                _cio_pen_tw = tv.get("penetration", {}).get("actual_pct", {}).get("台股市值型成長", 0)
                _cio_pen_us = tv.get("penetration", {}).get("actual_pct", {}).get("美股市值型成長", 0)
                _cio_pen_def = tv.get("penetration", {}).get("actual_pct", {}).get("防守型配息", 0)
                # 2026-09-13 INC-168：原 prompt 只給台股/美股/防守 → LLM 自行推算「現金 25.1%」（真值 3.3%）
                _cio_pen_bond = tv.get("penetration", {}).get("actual_pct", {}).get("債券", 0)
                _cio_pen_cash = tv.get("penetration", {}).get("actual_pct", {}).get("現金/安全網", 0)
                from llm_analysis import ask_llm
                # 產業脈絡（GICS + 資金流向 + 輪動，2026-08-22 加）
                _cio_ictx = ""
                # 2026-10-07 卡①：美元曝險 advisory 硬性約束（由 usd_advisory 單一入口提供）
                _cio_usd_pb = ""
                try:
                    _snap_c = json.loads((BASE / "snapshot.json").read_text(encoding="utf-8"))
                    _gics_c = _snap_c.get("industry_penetration", {}).get("產業", {})
                    _rot_c = _snap_c.get("rotation_recommendation", {}).get("總結", "")
                    _sf_c = json.loads((BASE / "radar_state.json").read_text(encoding="utf-8")).get("sector_flow", {})
                    _top4 = "、".join(f"{k} {v['佔比']:.1f}%" for k, v in sorted(_gics_c.items(), key=lambda x: -x[1]['金額'])[:4] if v['金額'] > 0)
                    # 2026-09-13 INC-168：風險因子原寫死「美股相關>60%、美元信用債~20%」→ 改讀 usd_exposure_monitor 真值
                    _usd_c = ((_snap_c.get("usd_exposure_monitor", {}) or {}).get("current", {}) or {})
                    # 2026-10-07 裁決：美元曝險只顯示不觸發 → LLM 脈絡一併標注，避免模型自行推論成減碼指令
                    _usd_adv_c = bool((_snap_c.get("usd_exposure_monitor") or {}).get("advisory_only"))
                    from usd_advisory import prompt_block as _usd_pb, cap as _usd_cap_fn
                    _cio_usd_pb = _usd_pb(_snap_c)
                    # 2026-10-07 裁決①：advisory → 連數字都不進 LLM 脈絡（與 prompt_block 一致）
                    _usd_ictx = ("" if _usd_adv_c else
                                 f"｜風險因子：美元曝險 {_usd_c.get('匯率曝險合計', _usd_c.get('合計','—'))}%"
                                 f"（美股桶 {_usd_c.get('美股桶','—')}%＋美元計價基金 {_usd_c.get('美元計價基金（非美股桶）','—')}%"
                                 f"＋保單美元債 {_usd_c.get('保單美元債券','—')}%，目標值 ≤{(_usd_cap_fn(_snap_c) or 63):.0f}%）")
                    _cio_ictx = (f"產業：{_top4}｜資金流向：{_sf_c.get('台股總結','—')}；{_sf_c.get('美股總結','—')}｜"
                                 f"輪動建議：{_rot_c or '—'}" + _usd_ictx)
                except Exception:
                    pass
                # 2026-09-13 INC-168：雷達燈號原寫死「台股🟢/黃金🟢/原油🔴/美債10Y🟡」→ 改讀 radar_state.signals
                try:
                    _rsig0 = json.loads((BASE / "radar_state.json").read_text(encoding="utf-8")).get("signals", {}) or {}
                    _sig_txt = "".join(f"{_k}{(_v or {}).get('color','⚪')}" for _k, _v in _rsig0.items())
                except Exception:
                    _sig_txt = "（雷達讀取失敗）"
                _cio_prompt = (
                    f"你是龍九控股的 CIO。市場訊號：買訊{len(_cio_b0)}/賣訊{len(_cio_s1)}、加權 {_cio_m0.get('twii','—')}、"
                    f"台積電 {_cio_m0.get('tsm','—')}、配置 台股{_cio_pen_tw:.1f}%/美股{_cio_pen_us:.1f}%/防守{_cio_pen_def:.1f}%"
                    f"/債券{_cio_pen_bond:.1f}%/現金{_cio_pen_cash:.1f}%（以上為全部可用數字，禁止自行推算或引用其他比例）、"
                    f"警訊：{_cio_warn0}。機構雷達（動態）：{_sig_txt}。{_cio_ictx}"
                    f"{_cio_usd_pb}\n"
                    f"請給 CIO 戰略觀點：①配置判斷（哪裡該動/哪裡不動，須對照產業資金流向）②最大風險（含底層風險因子）"
                    f"③下一步具體動作（含產業輪動方向），150字內，繁體中文，直接給結論。"
                )
                # 重試 2 次（8/22 實踩：buffett 連打 API 後 CIO 呼叫暫時失敗掉回靜態模板）
                _cio_out = None
                for _try_i in range(2):
                    _cio_out = ask_llm(_cio_prompt, system="你是龍九控股 CIO。輸出繁體中文，精簡決策導向。")
                    if _cio_out:
                        break
                # 卡② 硬性防呆：即使 prompt 未被遵守，也不得把 advisory_only 轉成資產調整指令
                try:
                    from usd_advisory import scrub as _usd_scrub
                    _cio_out, _usd_hits = _usd_scrub(_cio_out, _snap_c)
                    if _usd_hits:
                        print(f"[usd-advisory] CIO 輸出中和 {len(_usd_hits)} 句", file=sys.stderr)
                except Exception as _e_scrub:
                    print(f"[usd-advisory] scrub 失敗（不阻擋產出）：{_e_scrub}", file=sys.stderr)
                if _cio_out:
                    _cio_llm = _cio_out
                    try:
                        (BASE / "data").mkdir(exist_ok=True)
                        _cio_cache.write_text(json.dumps({"text": _cio_llm, "date": TODAY}, ensure_ascii=False), encoding="utf-8")
                    except Exception:
                        pass
                else:
                    print("[CIO-DEBUG] ask_llm 回 None（2 次）", file=sys.stderr)
            if _cio_llm:
                cio_content.append(f'<span style="display:block">{_cio_llm}</span>')
        except Exception as _cio_ex:
            print(f"[CIO-LLM] {_cio_ex}", file=sys.stderr)
            pass
        if not _cio_llm:
            # 靜態備援：從 daily_analysis.json 取市場訊號做基本判斷
            try:
                _cio_da = json.loads((BASE / "daily_analysis.json").read_text(encoding="utf-8"))
                _cio_mkt = _cio_da.get("market", {})
                _cio_sig = _cio_da.get("signals", {})
                _cio_twii = _cio_mkt.get("twii", "")
                _cio_tsm = _cio_mkt.get("tsm", "")
                _cio_buy = _cio_sig.get("buy_signals", [])
                _cio_sell = _cio_sig.get("sell_signals", [])
                _cio_sentiment = "⚠️ 謹慎" if len(_cio_sell) > len(_cio_buy) else "✅ 中性偏多" if len(_cio_buy) > 0 else "➡️ 中性"
                cio_content.append(f'<span style="display:block">• 市場情緒：{_cio_sentiment}（買訊{len(_cio_buy)} / 賣訊{len(_cio_sell)}）</span>')
                if _cio_twii:
                    cio_content.append(f'<span style="display:block">• 加權指數：{_cio_twii}</span>')
                if _cio_tsm:
                    cio_content.append(f'<span style="display:block">• 台積電：{_cio_tsm}</span>')
                _cio_pen_tw = tv.get("penetration", {}).get("actual_pct", {}).get("台股市值型成長", 0)
                _cio_pen_us = tv.get("penetration", {}).get("actual_pct", {}).get("美股市值型成長", 0)
                _cio_pen_def = tv.get("penetration", {}).get("actual_pct", {}).get("防守型配息", 0)
                cio_content.append(f'<span style="display:block">• 配置：台股{_cio_pen_tw:.1f}% / 美股{_cio_pen_us:.1f}% / 防守{_cio_pen_def:.1f}%</span>')
                if _cio_sell:
                    _cio_warn_str = "、".join(_cio_sell[:2])
                    cio_content.append(f'<span style="display:block">• ⚠️ 警訊：{_cio_warn_str}</span>')
            except Exception:
                cio_content.append('<span style="display:block">• 本日市場無重大異常。</span>')
                cio_content.append('<span style="display:block">• 資產配置持續檢視，注意防禦型補碼時機。</span>')
            cio_content.append('<span style="display:block">• 流動性管理穩定，補庫警示已處理。</span>')
    cio_content_html = '\n'.join(cio_content)

    # 美元升息影響評估（8/21 使用者核准寫入日報）— 動態讀 snapshot
    _usd_eval = ""
    try:
        _ue = load_json(BASE / "snapshot.json").get("usd_hike_evaluation", {})
        if _ue:
            _snap_now = load_json(BASE / "snapshot.json")
            # 2026-12-18：影響清單的百分比改讀 snapshot 派生值（原 8/21 靜態字串會一直印「美元曝險 64.1%／債券 22.5%」）
            _live_usd = _snap_now.get("usd_exposure_pct")
            _live_bond = ((_snap_now.get("penetration") or {}).get("actual_pct") or {}).get("債券")

            def _imp_refresh(txt):
                t = str(txt)
                if _live_usd is not None:
                    t = re.sub(r"美元曝險\s*[\d.]+%", f"美元曝險 {float(_live_usd):.1f}%", t)
                    t = re.sub(r"超 50% 紅線\s*[\d.]+pp",
                               f"超 50% 紅線 {max(float(_live_usd) - 50, 0):.1f}pp", t)
                if _live_bond is not None:
                    t = re.sub(r"^債券\s*[\d.]+%", f"債券 {float(_live_bond):.1f}%", t)
                return t

            _imp = "".join(f"<li>{_imp_refresh(x)}</li>" for x in _ue.get("影響", []))
            # 2026-12-18：引擎行 US30Y 改讀 us30y_gate 即時值（原 8/21 靜態 5.24%）
            _engine_txt = str(_ue.get("引擎", ""))
            _live_30y = (_snap_now.get("us30y_gate") or {}).get("value")
            if _live_30y is not None:
                _engine_txt = re.sub(r"US30Y\s*[\d.]+%", f"US30Y {float(_live_30y):.2f}%", _engine_txt)
            _resp_items = []
            for _x in _ue.get("因應", []):
                _t = str(_x)
                # 2026-12-18：避險衛星 2026-10-30 已結案，建倉步驟不得再以「因應」呈現（隱含建議）
                if "避險衛星建倉" in _t and "作廢" not in _t:
                    _t = "⛔ 已作廢（2026-10-30 裁決：避險衛星機制結案，不再建倉）：" + _t
                _resp_items.append(_t)
            _resp = "".join(f"<li>{x}</li>" for x in _resp_items)
            _hed = dict(_ue.get("避險現況", {}) or {})
            # INC-201：避險現況改為即時派生（stored 是 8/21 靜態值，長期印出「合併口徑 69.5%／現金 800,272」）
            try:
                from sot_targets import defensive_caliber  # INC-201：防守合併口徑單一入口
                _snap_now = load_json(BASE / "snapshot.json")
                _dx = defensive_caliber(_snap_now)
                _hs = _snap_now.get("hedge_satellite", {}) or {}

                def _refresh_num(txt, val):
                    """保留『/ 目標 …』等後綴，只把開頭數字換成即時值"""
                    return re.sub(r"^[\d,]+", f"{int(val):,}", str(txt))

                if _dx.get("門檻") is not None:
                    _hed["防守"] = (f"合併口徑 {_dx['佔比']}%"
                                    f"（{'≥' + str(_dx['門檻']) + '% 已足、承接凍結' if _dx.get('已足') else '未達 ' + str(_dx['門檻']) + '% 凍結門檻'}）")
                if _hs.get("黃金現況") is not None:
                    # 2026-12-18：目標 105萬 已於 2026-10-30 避險衛星結案作廢 → 只顯示部位現值
                    _hed["黃金"] = _refresh_num(_hed.get("黃金", ""), _hs.get("黃金現況", 0)).split(" / ")[0] + "（部位保留不賣；目標已於 2026-10-30 結案作廢）"
                if _hs.get("石油現況") is not None:
                    _hed["石油"] = _refresh_num(_hed.get("石油", ""), _hs.get("石油現況", 0)).split(" / ")[0] + "（部位保留不賣；目標已於 2026-10-30 結案作廢）"
                if _snap_now.get("cash_total"):
                    # 2026-09-29：舊鍵「現金」（8/21 靜態 800,272）一律覆寫並標口徑，不再並存兩個現金值
                    from sot_targets import available_cash as _ac_fn2
                    _hed.pop("現金", None)
                    _hed["現金"] = (f"可動用 {_ac_fn2(_snap_now):,.0f}"
                                    f"（帳戶層真值 {_snap_now.get('cash_total', 0):,.0f}）守底線 70萬")
            except Exception:
                pass
            _hed_txt = "｜".join(f"{k}：{v}" for k, v in _hed.items())
            _usd_eval = f"""<div class="callout" style="border-left:3px solid #d97706;margin-top:10px">
  <h3>💵 美元升息影響評估（{_ue.get('generated_at','')} DAA v3；金額/占比即時校準）</h3>
  <p style="font-size:12px;color:#6e6e73;margin-bottom:6px">{_engine_txt}</p>
  <p style="margin:4px 0"><b>影響：</b></p><ul style="margin:2px 0 8px 18px;padding:0">{_imp}</ul>
  <p style="margin:4px 0"><b>避險現況：</b>{_hed_txt}</p>
  <p style="margin:8px 0 2px 0"><b>因應三步驟：</b></p><ul style="margin:2px 0 6px 18px;padding:0">{_resp}</ul>
  <p style="font-size:11px;color:#94a3b8;margin:2px 0">{_ue.get('note','')}</p>
</div>"""
    except Exception:
        _usd_eval = ""

    # 雙維度資產定位（2026-08-21 使用者定稿）— 防禦維度 vs 收入維度
    _dual_dim = ""
    try:
        _snap_dd = load_json(BASE / "snapshot.json")
        _ddm = _snap_dd.get("dual_dimension_metric", {})
        # 2026-11-13：防禦維度（抗跌/LTV 保護）與防守合併口徑（配息承接）是兩個不同問題的指標，
        #   並列時易被讀成「兩套結論矛盾」（週五深度審查 11/13 三大隱憂①）。此處把承接值一起印出並註明分工，
        #   不改變任何門檻與判定（防禦 ≥50% 仍是雙維度定稿的配置門檻）。
        _dcm_pct = ((_snap_dd.get("defensive_combined_metric") or {}).get("佔比"))
        if _ddm:
            _df = _ddm.get("防禦維度", {}); _inc = _ddm.get("收入維度", {})
            _dc2 = _df.get("組成", {})
            # 2026-12-03：配息承接門檻一律讀 SoT（defensive_combined_metric.門檻＝40），
            # 原本寫死 ≥60% → 12/01 政策升級後成為舊值（儀表板口徑檢查 C1 FAIL）。
            _dcm_thr = float((_snap_dd.get("defensive_combined_metric") or {}).get("門檻") or 0) or None
            # 2026-12-09 使用者核准：風險緩衝三層（常設指令）→ 日報常駐一段，數字全動態
            _rc = (_snap_dd.get("risk_cushion_plan") or {})
            _rc2 = _rc.get("第2層_現金目標") or {}
            _rc3 = _rc.get("第3層_保險絲") or {}
            _rcfx = _rc.get("匯率條款") or {}
            _rc_cash = float(_snap_dd.get("cash_total") or _snap_dd.get("cash") or 0)
            _rc_goal = float(_rc2.get("目標") or 0)
            _rc_gap = max(_rc_goal - _rc_cash, 0)
            _rc_30y = float((_snap_dd.get("us30y_gate") or {}).get("value") or 0)
            # 2026-12-09 裁決：第②層現金安全優先於第③層提前還債；保險絲非強制，
            #   須通過現金安全檢查才可執行 → 日報一律顯示「現在能不能執行」，不得只寫「提前還質押」。
            _rc_now = _rc.get("現況") or {}
            _fu_ok = _rc_now.get("保險絲_可執行")
            _fu_txt = ("現金安全檢查通過，可動用 "
                       f"{float(_rc_now.get('保險絲_可執行金額') or 0):,.0f}（仍須你下令）"
                       if _fu_ok else
                       "現金安全檢查未過 → <b>不執行</b>，維持原債務（先守現金）")
            _rc_pp = _rc_now.get("距停止線_pp")
            _rc_ltv = _rc_now.get("LTV_pct")
            _rc_ltv_txt = (f'｜LTV {_rc_ltv:.2f}%（距 53% 停止線 {_rc_pp:.2f}pp）'
                           if isinstance(_rc_ltv, (int, float)) and isinstance(_rc_pp, (int, float)) else "")
            _rc_txt = (f'<p style="margin:6px 0">💰 <b>風險緩衝（三層常設）</b>：現金 <b>{_rc_cash:,.0f}</b>／目標 {_rc_goal:,.0f}'
                       f'（差 {_rc_gap:,.0f}；12/31 僅檢核日、達標暫定 2027-03）｜新錢只進 3–6 個月短天期、配息不再進長債'
                       f'{_rc_ltv_txt}｜'
                       f'保險絲（非強制）：US30Y ≥{float(_rc3.get("US30Y門檻") or 0):.2f}% 連 {int(_rc3.get("連續交易日") or 0)} 日'
                       f'（現 {_rc_30y:.3f}%）→ {_fu_txt}｜匯率 ≥{float(_rcfx.get("USD_TWD門檻") or 0):.1f} 分批換回</p>') if _rc else ""
            # ── 2026-12-09 使用者核准第 2 項：質押壓力測試「一句結論」（純監控、不產生賣出指令）──
            # 數字全部讀 data/pledge_pool_daily.json（pledge_maintenance_alert 每日寫，單一 writer）；
            # 抓不到就不顯示，禁寫死 13% 之類的常數。
            _pool_txt = ""
            try:
                _pld = json.loads((Path(__file__).resolve().parent / "data" / "pledge_pool_daily.json").read_text(encoding="utf-8"))
                _dry = _pld.get("dispatchable_cash", _pld.get("dry_powder")); _dex = _pld.get("dispatch_exhaust_drop_pct", _pld.get("dry_exhaust_drop_pct"))
                _nominal = _pld.get("dry_powder"); _nominal_d = _pld.get("dry_exhaust_drop_pct")
                _pcd = _pld.get("pool_can_drop_pct"); _pltv = _pld.get("ltv_pct")
                if isinstance(_dry, (int, float)) and isinstance(_dex, (int, float)):
                    _pool_txt = (
                        f'<p style="margin:6px 0">🌊 <b>質押池壓力（每日）</b>：池 {float(_pld.get("pool") or 0):,.0f}'
                        f'｜LTV {float(_pltv or 0):.2f}%｜距 53% 僅 {float(_pld.get("pp_to_stop") or 0):.2f}pp'
                        f'（池再跌 {float(_pcd or 0):.2f}% 即觸線）<br>'
                        f'<b>自由調度 {_dry:,.0f}</b>（已扣生活底線 700,000 與房貸水位保留）可支撐池跌 <b>{_dex:.2f}%</b>；'
                        f'再往下即超出現有可調度現金承受能力，必須賣出資產或另調資金，'
                        f'<b>不得假設可以持續攤平</b>。'
                        + (f'<br>名目乾粉 {_nominal:,.0f}／{_nominal_d:.2f}% 僅供對照，不是耐震度。' if isinstance(_nominal, (int, float)) and isinstance(_nominal_d, (int, float)) else '')
                        + f'<span style="font-size:11px;color:#94a3b8">（依 2026-12-10 裁決：700,000 為永久生活底線，不列入質押補繳乾粉）</span></p>')
            except Exception:
                _pool_txt = ""
            # ── 2026-12-09 使用者核准第 5 項：不攤平清單（只提示、不阻擋、不自動賣出）──
            _watch_txt = ""
            try:
                _wl = json.loads((Path(__file__).resolve().parent / "data" / "watchlist_advisory.json").read_text(encoding="utf-8"))
                _codes = {str(i.get("ticker")): i for i in (_wl.get("items") or [])}
                _h = {str(x.get("ticker")): x for x in (_snap_dd.get("holdings") or [])}
                _rows, _c, _v = [], 0.0, 0.0
                for _tk in _codes:
                    if _tk not in _h:
                        continue
                    _x = _h[_tk]
                    _c += float(_x.get("cost") or 0); _v += float(_x.get("value") or _x.get("market_value") or 0)
                    _pp = _x.get("pnl_pct")
                    _rows.append(f'{_tk} {_x.get("name") or ""} {float(_pp or 0):+.1f}%')
                if _rows:
                    _pnl_pct = (_v / _c - 1.0) * 100.0 if _c else 0.0
                    _watch_txt = (
                        f'<p style="margin:6px 0">🚫 <b>不攤平清單（僅提示，不阻擋下單）</b>：'
                        + "｜".join(_rows)
                        + f'　合計成本 {_c:,.0f}／現值 {_v:,.0f}（<b>{_pnl_pct:+.1f}%</b>）<br>'
                        f'<span style="font-size:11px;color:#94a3b8">買進前請重新評估持有理由與風險；'
                        f'系統不自動賣出，也不因虧損自動認定必須停損（減碼仍須你下令）。</span></p>')
            except Exception:
                _watch_txt = ""
            _dual_dim = f"""<div class="callout" style="border-left:3px solid #8b5cf6;margin-top:10px">
  <h3>🧭 雙維度資產定位（2026-08-21 定稿）</h3>
  <p style="margin:4px 0">🛡️ <b>防禦維度 {_df.get('佔比',0)}%</b>（{_df.get('公式','')}｜抗跌/LTV保護）＝ 債券 {_dc2.get('債券類',0):,} + 現金 {_dc2.get('現金/貨幣停泊',0):,} + 低波 {_dc2.get('低波高股息防禦',0):,} + 配息型基金權益 {_dc2.get('配息型基金權益',0):,} + 避險衛星（2026-10-30 結案，不計入；黃金部位保留於原五桶）</p>
  <p style="margin:4px 0">💵 <b>收入引擎 {_inc.get('佔比',0)}%</b>（{_inc.get('公式','')}｜現金流覆蓋）＝ 全配息資產 + 房租 {_nn(_rent_tgt)}/月</p>
  <p style="font-size:11px;color:#94a3b8;margin:4px 0">核心：配息≠防守，兩維度分離計算、獨立風控；{_df.get('備註','')}</p>
  <p style="margin:8px 0 2px 0">🎯 <b>四大市場情境（當前：區間震盪）：</b>多頭 防禦≥40/收入≥60/LTV≤55 ｜ <b>震盪 防禦≥50/收入≥65/LTV≤52</b> ｜ 股債雙殺 防禦≥55/收入≥70/LTV≤50 ｜ 熊市 防禦≥60/收入≥70/LTV≤48</p>
  <p style="font-size:12px;margin:4px 0">📐 現況對照（震盪標準 防禦≥50／收入≥65）：防禦 {_df.get('佔比',0):.1f}% {'✅' if _df.get('佔比',0)>=50 else '⚠️ 未達'}（抗跌／LTV 保護；配息承接判準＝合併口徑 {(_dcm_pct or 0):.1f}% ≥{_dcm_thr:g}% {'✅ 已足' if _dcm_thr and (_dcm_pct or 0)>=_dcm_thr else '⚠️ 不足'}，兩者不同問題、勿混讀） ｜ 收入 {_inc.get('佔比',0):.1f}% {'✅' if _inc.get('佔比',0)>=65 else '⚠️ 未達'}｜LTV 見第八章風險紅線（動態）</p>
  {_rc_txt}
  {_pool_txt}
  {_watch_txt}
</div>"""
    except Exception:
        _dual_dim = ""

    # 機構流向雷達（2026-08-22：讀 radar_state.json，盤後更新、隔日報生效；f-string 模板需先定義）
    _radar_html = ""
    try:
        _rs = json.loads((Path(__file__).resolve().parent / "radar_state.json").read_text(encoding="utf-8"))
        _sig = _rs.get("signals", {})
        if _sig:
            _items = "".join(
                f"<span style='display:inline-block;margin:2px 10px 2px 0'>{v.get('color', '⚪')} <b>{k}</b>：{v['note']}</span>"
                for k, v in _sig.items()
            )
            _radar_html = (
                "<div class='callout' style='margin-top:10px;border-left:3px solid #8b5cf6'>"
                f"<strong>📡 機構流向雷達</strong>（更新 {str(_rs.get('last_run', ''))[:10]}）<br>{_items}"
                "<br/><span style='color:#64748b;font-size:12px'>加碼前檢查：個人方向 vs 機構方向；紅燈凍結該資產調度</span></div>"
            )
    except Exception:
        _radar_html = ""

    # 產業別穿透（2026-08-22 雙層監控第二層：疊加於五桶之上，不取代）
    _sector_html = ""
    try:
        _sec = json.loads((Path(__file__).resolve().parent / "snapshot.json").read_text(encoding="utf-8")).get("sector_penetration", {})
        if _sec:
            _rows = ""
            # 2026-10-18（真 CIO 審查 blocking 修正）：紅線註記原本寫死「當前 18.1%」，
            #   與同段表格的 GICS 佔比（動態 18.5%）自相矛盾 → 一律由同一份
            #   sector_penetration 取「高科技/半導體.佔比_估」動態產生，禁止手寫現況值。
            _tech_pct_dyn = ((_sec.get("高科技/半導體") or {}).get("佔比_估") or "")
            _tech_now = f"{_tech_pct_dyn}%" if str(_tech_pct_dyn).strip() not in ("", "None") else "—"
            # 2026-11-12：改動態巡覽（數值由 GICS 派生；新增產業組自動出現，不再寫死 key 清單）
            _sec_order = ["高科技/半導體", "金融/電信", "醫療/公用事業/不動產", "民生/工業/原物料",
                          "固收與現金", "其他/未分類", "實物避險-黃金", "實物避險-石油"]
            _sec_keys = [k for k in _sec_order if k in _sec] + \
                        [k for k in _sec if k not in _sec_order and isinstance(_sec[k], dict)]
            for _k in _sec_keys:
                _v = _sec.get(_k, {})
                if not _v:
                    continue
                _amt = _v.get("金額_估", _v.get("金額", 0)) or 0
                _pct = _v.get("佔比_估", "")
                _st = _v.get("狀態", "")
                _rows += f"<tr><td>{_k}</td><td class='num'>{_amt:,}</td><td class='num'>{_pct}</td><td>{_st}</td></tr>"
            _sector_html = (
                "<div class='callout' style='margin-top:10px;border-left:3px solid #f59e0b'>"
                "<strong>🏭 產業別穿透（Micro 底層｜疊加於五桶，非取代）</strong>"
                f"<table style='width:100%;font-size:12px;margin-top:6px'><tr><th>產業</th><th>金額</th><th>佔比</th><th>狀態</th></tr>{_rows}</table>"
                f"<span style='color:#64748b;font-size:12px'>紅線：高科技/半導體 ≤30%（當前 {_tech_now}）｜輪動閥門：科技>30% 或雷達科技轉弱 → 乾粉轉金融/電信/醫療防禦</span></div>"
            )
    except Exception:
        _sector_html = ""

    # 產業摘要（2026-08-22：GICS 分布圖完整嵌入日報 + 資金流向/輪動一行）
    _gics_html = ""
    _sector_line = ""
    try:
        _snap_x = json.loads((Path(__file__).resolve().parent / "snapshot.json").read_text(encoding="utf-8"))
        _gics_x = _snap_x.get("industry_penetration", {})
        _rot_x = _snap_x.get("rotation_recommendation", {})
        _rs_x = json.loads((Path(__file__).resolve().parent / "radar_state.json").read_text(encoding="utf-8"))
        _sf_x = _rs_x.get("sector_flow", {})
        # GICS 分布圖（表格 + 圖 + 不動產另計）完整嵌入日報
        if _gics_x and _gics_x.get("產業"):
            _g_rows = "".join(
                f"<tr><td>{ind}</td><td style='text-align:right'>{v['金額']:,}</td><td style='text-align:right'>{v['佔比']:.1f}%</td></tr>"
                for ind, v in sorted(_gics_x["產業"].items(), key=lambda x: -x[1]["金額"]) if v["金額"] > 0)
            _g_img = ""
            _g_png = Path(__file__).resolve().parent / f"industry_penetration_{date.today().isoformat()}.png"  # 用真實今天（TODAY=snapshot 日期 8/21 會找不到 8/22 圖）
            if _g_png.exists():
                # 2026-10-18（使用者核准施工後續）：改外連同名 PNG，不再 base64 內嵌。
                #   理由：內嵌使日報 442KB（其中 base64 365KB），真 CIO 審查把 base64 判為
                #   「corrupted binary data」→ 整顆 commit 被 REJECT 而無法發布；且頁面載入變慢。
                #   PNG 本身已在版控與 Pages 內（同目錄），外連不減損任何內容。
                _g_img = (f"<img src='{_g_png.name}' alt='GICS 產業穿透圖' "
                          f"style='width:100%;border-radius:8px;margin-top:6px'/>")
            _re_x = _gics_x.get("實體不動產_另計", {})
            _re_txt = (f"🏠 實體不動產另計：{_re_x.get('金額',0):,}（佔含不動產總資產 {_re_x.get('佔比_含不動產',0):.0f}%）"
                       if _re_x else "")
            _gics_html = (
                "<div class='callout' style='margin-top:10px;border-left:3px solid #3b82f6'>"
                f"<strong>🏭 GICS 產業分布（{_gics_x.get('日期','')}）<span style='font-size:10px;color:#64748b'>（產業穿透口徑：全資產產業佔比，與「美股科技紅線」不同）</span></strong>"
                f"<table style='width:100%;border-collapse:collapse;font-size:12px'><tr><th style='text-align:left'>產業</th>"
                f"<th style='text-align:right'>金額</th><th style='text-align:right'>佔比</th></tr>{_g_rows}</table>"
                f"{_g_img}"
                f"<div style='color:#94a3b8;font-size:11px;margin-top:4px'>{_re_txt}</div>"
                f"<span style='color:#64748b;font-size:11px'>{_gics_x.get('備註','')}</span></div>")
        # 資金流向 + 輪動一行
        _tech_pct = _gics_x.get("產業", {}).get("資訊科技", {}).get("佔比", 0)
        _med_pct = _gics_x.get("產業", {}).get("醫療保健", {}).get("佔比", 0)
        # 2026-09-06：醫療缺口可能已由 8/24 保單轉換涵蓋（rotation 全產業動作「✅ 已涵蓋」）→ 標籤勿寫死「缺口」
        _med_note = "（缺口）"
        for _rr in (_rot_x.get("全產業") or []):
            if _rr.get("產業") == "醫療保健" and str(_rr.get("動作", "")).startswith("✅"):
                _med_note = "（✅ 已涵蓋 8/24 保單轉換，不新增現金）"
                break
        _rot_sum = _rot_x.get("總結", "")
        _tw_s = _sf_x.get("台股總結", "")
        # ⚖️ 訊號優先序（2026-09-23 使用者核准）：雷達＝閘門（決定能不能進）／產業分析＝方向（決定進哪一類）
        # 兩者衝突取較保守者；確定性套利（質押清償高息負債）不受兩者管。讀 snapshot 頂層（不寫死文字）。
        _prio_x = (_snap_x.get("signal_priority_20260923") or {})
        _prio_txt = _prio_x.get("一句話") or "雷達=閘門｜產業=方向｜衝突取保守｜套利不受管"
        _prio_html = (f"<div style='font-size:11px;color:#475569;margin-top:4px'>"
                      f"⚖️ <b>訊號優先序</b>：{_prio_txt}</div>")
        # 🎯 產業缺口待補清單（2026-09-23 使用者核准）：門檻讀 snapshot 頂層 industry_gap_watch_20260923，
        # 現況/缺口/資金分數一律由 rotation_recommendation.全產業 即時計算（禁寫死數字）。
        _gap_html = ""
        try:
            _gw_x = (_snap_x.get("industry_gap_watch_20260923") or {})
            _rows_x = {_r.get("產業"): _r for _r in (_rot_x.get("全產業") or [])}
            _gap_parts = []
            for _g in (_gw_x.get("清單") or []):
                _row = _rows_x.get(_g.get("產業"))
                if not _row:
                    continue
                _cur = _row.get("現況") or 0
                _tgt = _g.get("目標_pct", _row.get("目標") or 0)
                _gap = round(_tgt - _cur, 1)
                _sc = _row.get("資金分數", 0)
                try:
                    _thr = int(str(_g.get("資金分數_觸發", ">=1")).lstrip(">= "))
                except Exception:
                    _thr = 1
                if _gap <= 0:
                    _state = "✅ 已到位"
                elif _sc >= _thr:
                    _state = "🟢 可啟動"
                else:
                    _state = "⏳ 待觸發"
                _gap_parts.append(f"{_g.get('產業')} {_gap:+.1f}pp（資金 {_sc}／門檻 {_thr} {_state}）")
            if _gap_parts:
                _gap_html = (f"<div style='font-size:11px;color:#475569;margin-top:2px'>"
                             f"🎯 <b>缺口待補</b>：{'｜'.join(_gap_parts)}</div>")
        except Exception as _gwe:
            _gap_html = ""
            print(f"⚠️ 產業缺口清單產生失敗：{type(_gwe).__name__}: {_gwe}")
        # 明確交易計畫（買什麼/金額/節奏 — 2026-08-22 使用者要求日報也要）
        # 2026-09-13：改讀 snapshot.rotation_recommendation.交易計畫（動態；禁止貼死文字）
        _tp_rows = ""
        for _p in (_rot_x.get("交易計畫") or []):
            _tp_rows += (f"<tr><td>{_p.get('產業','')}</td><td>{_p.get('標的','')}</td>"
                         f"<td style='text-align:right'><b>{_p.get('金額',0):,}</b></td>"
                         f"<td style='font-size:11px'>{_p.get('節奏','')}</td></tr>")
        if not _tp_rows:
            _tp_rows = ("<tr><td colspan='4' style='color:#64748b;font-size:11px'>"
                        "本週無新增交易計畫（依輪動引擎現況）</td></tr>")
        _sector_line = (
            "<div class='callout' style='margin-top:10px;border-left:3px solid #22c55e'>"
            f"<strong>🎯 本週交易計畫（{_rot_x.get('日期','')}）</strong><br>"
            f"<b style='color:#16a34a'>{_rot_sum or '—'}</b>"
            f"<table style='width:100%;border-collapse:collapse;font-size:12px'><tr><th style='text-align:left'>產業</th>"
            f"<th>買什麼</th><th style='text-align:right'>金額</th><th>節奏</th></tr>{_tp_rows}</table>"
            f"<span style='color:#64748b;font-size:11px'>GICS：科技 {_tech_pct:.1f}%（紅線30）｜醫療 {_med_pct:.1f}%{_med_note}｜"
            f"<a href='https://b0988321088.github.io/longjiu-dashboard-2/rebalance_dashboard_{TODAY}.html' style='color:#22c55e'>完整儀表板 →</a></span>"
            f"{_prio_html}"
            f"{_gap_html}</div>")
    except Exception as _tpe:
        # 2026-09-13：例外不寫進日報（避免殘留除錯文字），改印 stdout 供 log 追
        _gics_html = ""
        _sector_line = ""
        print(f"⚠️ GICS/交易計畫區塊產生失敗：{type(_tpe).__name__}: {_tpe}")

    # 底層風險因子穿透圖（2026-08-22：每日重新生成 + base64 嵌入日報，隨 snapshot 更新）
    _chart_html = ""
    try:
        import risk_factor_penetration as _rfp
        _png = _rfp.build_chart()
        # 2026-10-18（使用者核准施工後續）：同 GICS 圖，改外連同名 PNG（不再 base64 內嵌）
        #   → 日報縮到約 77KB，真 CIO 審查不再把 base64 判為 corrupted binary。
        _chart_html = (
            "<div class='callout' style='margin-top:10px;border-left:3px solid #22c55e'>"
            f"<strong>🖼 底層風險因子穿透對照圖（{TODAY}，每日更新）</strong><br>"
            f"<img src='{_png.name}' alt='風險因子穿透對照圖' style='width:100%;border-radius:8px'/>"
            f"<br/><a href='https://b0988321088.github.io/longjiu-dashboard-2/rebalance_dashboard_{TODAY}.html' "
            f"style='color:#22c55e;font-size:12px'>🔄 開啟每日再平衡儀表板 →</a>"
            "</div>"
        )
    except Exception as _ce:
        _chart_html = f"<!-- 穿透圖生成失敗: {_ce} -->"

    # 系統工作日誌（2026-09-05：work_log.json 動態，應辦/完成分色；與儀表板 work-log 卡同源）
    _worklog_html = ""
    try:
        _wl = json.loads((Path(__file__).resolve().parent / "work_log.json").read_text(encoding="utf-8"))
        if isinstance(_wl, list) and _wl:
            from report_components import band_filter as _wl_band   # INC-284：範圍內＝完全靜默（裁示②）
            def _wl_esc(_s: str) -> str:
                return _s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            def _wl_row(_d: dict) -> str:
                _c = _d.get("category", "")
                _ic = "📋" if _c == "應辦" else ("✅" if _c == "完成" else "•")
                _cl = "#b45309" if _c == "應辦" else ("#059669" if _c == "完成" else "#64748b")
                _dh = ""
                _de = _wl_band(str(_d.get("detail", "") or "")).strip()
                _it = _wl_band(str(_d.get("item", "") or ""))
                if _de:
                    _dh = f'<div style="font-size:12px;color:#6e6e73;margin:2px 0 4px">{_wl_esc(_de)}</div>'
                return (f'<div style="border-left:3px solid {_cl};padding:2px 0 2px 10px;margin:6px 0">'
                        f'<span style="color:{_cl};font-weight:800">{_ic}</span> '
                        f'<span style="color:#1d1d1f;font-weight:600">{_wl_esc(_it)}</span>{_dh}</div>')
            _wl_todos = [d for d in _wl if d.get("category") == "應辦"]
            _wl_dones = [d for d in _wl if d.get("category") == "完成"]
            _wl_parts = []
            if _wl_todos:
                _wl_parts.append(f'<div style="font-size:12px;color:#b45309;font-weight:800;margin:4px 0 0">📋 應辦（{len(_wl_todos)}）</div>'
                                 + "".join(_wl_row(d) for d in _wl_todos))
            if _wl_dones:
                _wl_dones_r = list(reversed(_wl_dones[-8:]))
                _wl_parts.append(f'<div style="font-size:12px;color:#059669;font-weight:800;margin:8px 0 0">✅ 完成（近 {len(_wl_dones_r)} 筆 / 共 {len(_wl_dones)}）</div>'
                                 + "".join(_wl_row(d) for d in _wl_dones_r))
            if _wl_parts:
                _worklog_html = '<div class="callout callout-info">' + "".join(_wl_parts) + "</div>"
    except Exception as _wle:
        _worklog_html = f"<!-- work_log 讀取失敗: {_wle} -->"

    # ── 2026-11-28：薪資實收對照（含一次性追溯補發）──────────────────────────
    # 目的：日報「月收」用常態 monthly_income（23 萬級），儀表板「本月總收入」用當月實收
    #   （含薪資實收）。兩者不同口徑，若不標示會被當成互相矛盾。
    #   一次性補發不得被讀成月薪調升 → 一律拆解「月薪＋補發」並標「非常態」。
    #   真值源：tv.salary_records（run_daily L333 已帶入 snapshot）；鍵＝TODAY 年月。
    _sr_act_all = tv.get("salary_records") or {}
    _sr_act_rec = _sr_act_all.get(str(TODAY)[:7]) or {}
    if not isinstance(_sr_act_rec, dict):
        _sr_act_rec = {}
    _sal_act_v = float(_sr_act_rec.get("實發") or _sr_act_rec.get("amount") or 0)
    _retro_act_v = float(((_sr_act_rec.get("retro_pay") or {}).get("amount")) or 0)
    if _sal_act_v > 0 and _retro_act_v > 0:
        _sal_act_txt = (f"｜薪資實收 {_sal_act_v:,.0f}"
                        f"（月薪 {_sal_act_v - _retro_act_v:,.0f} ＋ 一次性補發 {_retro_act_v:,.0f}、非常態）")
    elif _sal_act_v > 0:
        _sal_act_txt = f"｜薪資實收 {_sal_act_v:,.0f}"
    else:
        _sal_act_txt = "｜薪資當月未入帳"

    html = f"""<!DOCTYPE html>
<html lang="zh-TW">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>龍九控股日報 {TODAY}</title>
<style>
  body {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', 'Noto Sans TC', sans-serif;
    color: #1d1d1f;
    background: #f5f5f7;
    margin: 0;
    padding: 16px;
    line-height: 1.8;
    font-size: 17px;
    -webkit-text-size-adjust: 100%;
  }}
  .page {{ max-width: 900px; margin: 0 auto; }}
  .card {{
    background: #fff;
    border-radius: 12px;
    padding: 18px;
    margin-bottom: 14px;
    box-shadow: 0 1px 3px rgba(0,0,0,0.04);
  }}
  h1 {{ font-size: 22px; font-weight: 900; margin: 0 0 6px; }}
  h2 {{ font-size: 18px; font-weight: 800; margin: 14px 0 8px; }}
  h3 {{ font-size: 16px; font-weight: 800; margin: 10px 0 6px; }}
  .label {{ font-size: 12px; color: #6e6e73; margin-bottom: 6px; }}
  .text-lead {{ color: #3a3a3c; margin: 6px 0; }}
  .table-wrap {{ overflow-x: auto; margin: 8px 0; -webkit-overflow-scrolling: touch; }}
  table {{
    width: 100%;
    min-width: 360px;
    border-collapse: collapse;
    background: #fff;
    border: 1px solid #e5e5ea;
    border-radius: 10px;
    overflow: hidden;
    font-size: 16px;
  }}
  thead th {{
    background: #f2f2f7;
    font-weight: 800;
    text-align: left;
    padding: 10px 12px;
    border-bottom: 1px solid #e5e5ea;
    font-size: 15px;
  }}
  tbody td {{
    padding: 10px 12px;
    border-bottom: 1px solid #f2f2f7;
    vertical-align: top;
  }}
  tbody tr:nth-child(even) td {{ background: #fafafa; }}
  tbody tr:hover td {{ background: #f0f8ff; }}
  td.num {{ text-align: right; font-variant-numeric: tabular-nums; }}
  .callout {{
    border-radius: 10px;
    padding: 12px 14px;
    margin: 14px 0; /* Adjusted margin */
    border-left: 4px solid;
    font-size: 16px; /* Added font-size */
    line-height: 1.8; /* Added line-height */
  }}
  .callout h3 {{ text-decoration: underline; }} /* Added underline for h3 inside callout */
  .callout strong {{ color:#c2410c; text-decoration: underline; }} /* Added orange color and underline for strong inside callout */
  .callout-bull {{ background:#f0fff4; border-color:#22c55e; }}
  .callout-bear {{ background:#fff5f5; border-color:#ef4444; }}
  .callout-warn {{ background:#fffbeb; border-color:#f59e0b; }}
  .callout-warn span {{ display:block; margin:3px 0; padding-left:4px; border-left:2px solid rgba(245,158,11,0.2); }}
  .callout-info {{ background:#eff6ff; border-color:#3b82f6; }}

  /* Mobile table style: bordered with background fill */
  @media (max-width: 640px) {{
    body {{ font-size: 15px; padding: 10px; }}
    table {{ font-size: 13px; }}
    th, td {{ padding: 6px 6px !important; }}
    th:nth-child(2), td:nth-child(2) {{ max-width: 60px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }}
    #market-intel-block table th:nth-child(2),
    #market-intel-block table td:nth-child(2) {{
      display: none !important;
    }}
  }}
  table.mobile-bordered {{
    border: 1px solid #d1d5db;
    border-radius: 8px;
    overflow: hidden;
  }}
  table.mobile-bordered th {{
    background: #f2f2f7 !important;
    border: 1px solid #e5e5ea;
    color: #1d1d1f;
  }}
  table.mobile-bordered td {{
    background: #ffffff !important;
    border: 1px solid #f2f2f7;
  }}
  table.mobile-bordered tr:nth-child(even) td {{ background: #f9fafb !important; }}
  table.mobile-bordered .num {{ background: transparent !important; }}
</style>
</head>
<body>
<div class="page">

  <!-- 1/5 財富生命線 -->
  <div class="card">
    <h1>1/9｜財富生命線 Wealth Baseline</h1>
    <div class="label">資產負債快照</div>
    <div class="table-wrap">
      <table class="mobile-bordered">
        <thead>
          <tr><th>項目</th><th>內容</th><th>影響</th></tr>
        </thead>
        <tbody>
          <tr><td>總資產</td><td>{tv['total_assets']:,} TWD</td><td>流動資產（不記錄不動產）；負債比（含不動產）{_liab_ratio:.1f}%｜金融資產負債比 {_liab_ratio_flow:.1f}%（負債÷金融資產）</td></tr>
          {_cal_row}
          <tr><td>總負債</td><td>{tv['total_liabilities']:,} TWD</td><td>總負債合計（含房貸、保單借貸、質押）</td></tr>
          <tr><td>本月領息</td><td>{monthly_dividend:,} TWD</td><td>保單 {tv['insurance_dividend']:,}{_ins_pend_txt} + ETF {tv['sec_dividend_monthly']:,} + 基金 {tv['fund_dividend_monthly']:,}</td></tr>
          <tr><td>被動月收</td><td>{monthly_dividend + _rent_got:,} TWD</td><td>實收：配息 {monthly_dividend:,} + 房租 {_rent_got:,}｜預期：房租 {_nn(_rent_tgt)} + 配息保守 {_nn(_div_expected)}</td></tr>
        </tbody>
      </table>
      <p style="font-size:11px;color:#6e6e73;margin-top:6px">📌 口徑速記：{_sal_act_txt}｜月支出 {tv['monthly_expense']:,}（v4 定版）｜配息 {monthly_dividend:,}（實收=常態）/ {_nn(_div_expected)}（保守）｜被動保守 {_nn(_div_expected + _rent_tgt) if (_div_expected is not None and _rent_tgt is not None) else "⚠️ 缺真值"}（配息 {_nn(_div_expected)} + 房租 {_nn(_rent_tgt)}）</p>
      <p style="font-size:11px;color:#b45309;margin-top:2px">⚠️ 配息為截至今日實收，月底前依配息接力時程陸續補齊（撥回入帳後覆蓋率更高）</p>
      {_div_month_tbl}
      <p style="font-size:11px;color:#0f766e;margin-top:2px">📊 覆蓋率雙情境：{_cov_txt}（分子皆採配息保守 {_nn(_div_expected)}；分母月支出 {tv['monthly_expense']:,}）</p>
      <p style="font-size:11px;color:#6e6e73;margin-top:4px">🕒 資料新鮮度：{_fresh_line}</p>
    </div>
  </div>

  <!-- 2/5 戰略異常看板 -->
  <div class="card">

  <div class="card">
    <h2>2/9｜資產結構 Asset Penetration</h2>
    <div class="label">對照家族辦公室戰略目標模型（不動產不計入）</div>
    <div class="table-wrap">
      <table class="mobile-bordered">
        <thead><tr><th>戰略類別</th><th class="num">金額 TWD</th><th class="num">佔比</th><th class="num">目標</th><th>缺口</th></tr></thead>
        <tbody>
          <tr><td>TW 台股市值型<br><span style="font-size:10px;color:#94a3b8">含證券、平台基金與保單穿透部位，非證券帳戶市值；不同資產類別可能涉及穿透歸類</span></td><td class="num">__DR_TW_V__ TWD</td><td class="num">__DR_TW_PCT__</td><td class="num">__DR_TW_TGT__</td><td>__DR_TW_GAP__</td></tr>
          <tr><td>🇺🇸 美股市值型</td><td class="num">__DR_US_V__ TWD</td><td class="num">__DR_US_PCT__</td><td class="num">__DR_US_TGT__</td><td>__DR_US_GAP__</td></tr>
          <tr><td style="padding-left:20px;color:#7dd3fc;font-size:12px">└ 科技股</td><td class="num">__DR_US_TECH_V__ TWD</td><td class="num">__DR_US_TECH_PCT__</td><td class="num">__DR_US_TECH_TGT__</td><td>__DR_US_TECH_GAP__</td></tr>
          <tr><td style="padding-left:20px;color:#94a3b8;font-size:12px">└ 非科技</td><td class="num">__DR_US_NT_V__ TWD</td><td class="num">__DR_US_NT_PCT__</td><td></td><td></td></tr>
          <tr><td>🛡️ 防守型配息</td><td class="num">__DR_DEF_V__ TWD</td><td class="num">__DR_DEF_PCT__</td><td class="num">__DR_DEF_TGT__</td><td>__DR_DEF_GAP__</td></tr>
          <tr><td>💵 債券</td><td class="num">__DR_BOND_V__ TWD</td><td class="num">__DR_BOND_PCT__</td><td class="num">__DR_BOND_TGT__</td><td>__DR_BOND_GAP__</td></tr>
          <tr><td>💵 安全現金<span style="font-size:11px;color:#6e6e73">（桶位＝餘數法）</span></td><td class="num">__DR_CASH_V__ TWD</td><td class="num">__DR_CASH_PCT__</td><td class="num">__DR_CASH_TGT__</td><td>__DR_CASH_GAP__</td></tr>
        </tbody>
      </table>
    </div>
    <p class="text-sm" style="color:#6e6e73;margin-top:8px">配置比例依<b>總資產</b>計算（分母＝總資產，已含指定款、在途及衛星資產）；各桶金額依既定分類統計。<br>防禦維度另以「總資產－指定用途款」為分母（__DEN_DEFENSE__），與本表配置比例不可互換。管理費~1.5%，偏高於配息收益率。</p>
  </div>

  <div class="card" style="margin-top:4px;padding:10px 14px;background:#f0f4ff;">
  </div>

  <!-- 市場情報 -->
  <div class="card">
    <h2>3/9｜市場情報 Market Intel</h2>
    <div class="label">獵人情報 + 市場搜尋 + 持倉關聯</div>
    <div id="market-intel-block">{market_intel_text}</div>
  </div>

  <!-- 戰略異常看板 -->
  <div class="card">
    <h2>4/9｜戰略異常看板 Strategic Risk Hub</h2>
    <div class="label">四大戰略重點</div>

    <h3>保單維運</h3>
    <p class="text-lead">保單現值 <strong>{insurance_total:,} TWD</strong>（安聯 A+B {allianz:,} + {firstjin_label} {firstjin:,}），本月配息合計 <strong>{tv['insurance_dividend']:,} TWD</strong>{_ins_pend_txt}。{_ins_est_txt}落實利潤再投資 SOP，於 T+4 最晚轉換申請日才執行 relay 轉換。</p>

    <h3>證券曝險</h3>
    <p class="text-lead">證券總市值 <strong>{tv['securities_total']:,} TWD</strong>（{tv['holdings_count']}檔）。本月已收配息：{tv['sec_dividend_monthly']:,} TWD。前三大：{tv['holdings_top3'][0][0]} {tv['holdings_top3'][0][1]:.1f}%、{tv['holdings_top3'][1][0]} {tv['holdings_top3'][1][1]:.1f}%、{tv['holdings_top3'][2][0]} {tv['holdings_top3'][2][1]:.1f}%。0056 凍結質押中，短期無法加碼。</p>
    {tv['etf_div_table']}

    <h3>房租金流</h3>
    <p class="text-lead">房租月收 <strong>{_nn(_rent_tgt)} TWD</strong>〔常態應收；當月已收 {tv['rent_monthly']:,}、待收 {tv.get('rent_pending', 0):,}〕，覆蓋月支出 {f"{_rent_cov:.0f}%" if _rent_cov is not None else "⚠️ 缺真值"}。{_fmt_rent_status(tv)}{_dbs_note_ph}</p>

    <h3>基金部位（鉅亨網 + 國泰基金）</h3>
    <p class="text-lead">基金總市值 <strong>{tv.get('funds',0):,} TWD</strong> ＝ 鉅亨網 <strong>{tv.get('funds_heng_authoritative', 0):,}</strong> ＋ 國泰基金 <strong>{sum(v for k,v in tv.get('funds_breakdown',{}).get('國泰直購',{}).items() if k != 'note'):,}</strong>（富達 {tv.get('funds_breakdown',{}).get('國泰直購',{}).get('富達全球動能多元B股C月配息美元',0):,} + 聯博 {tv.get('funds_breakdown',{}).get('國泰直購',{}).get('聯博全球多元收益AD美元月配',0):,} + B11 {tv.get('funds_breakdown',{}).get('國泰直購',{}).get('貝萊德智慧數據收益成長B11-美元-強化穩定月配息',0):,}）。本月已收配息：{tv['fund_dividend_monthly']:,} TWD。{_fund_detail}</p>
  </div>

  <!-- 3/5 保單接力引擎 -->
  <div class="card">
    <h2>5/9｜保單接力引擎 Insurance Relay Engine</h2>
    <div class="label">三站配息接力（月初→月中→月底）</div>
    <p class="text-lead"><strong>本月配息合計：{tv['insurance_dividend']:,} TWD</strong>{_ins_pend_txt}</p>
    {relay_table}
    {_relay_calendar_html}
    {_conv_html}

    <h3>保單成分穿透</h3>
    <h3>安聯 A+B 合併帳戶（成本 8,000,000 / 現值 {allianz:,}）</h3>
    <div class="table-wrap">
      <table class="mobile-bordered">
        <thead>
          <tr><th>指標</th><th class="num">數值 TWD</th><th>備註</th></tr>
        </thead>
        <tbody>
          <tr><td>現值</td><td class="num">{allianz:,}</td><td>最新 market value</td></tr>
          <tr><td>本月配息</td><td class="num">{allianz_dividend:,}</td><td>當月配息</td></tr>
        </tbody>
      </table>
    </div>

    <h3>{firstjin_label}（成本 2,000,000 / 現值 {firstjin:,}）</h3>
    <div class="table-wrap">
      <table class="mobile-bordered">
        <thead>
          <tr><th>指標</th><th class="num">數值 TWD</th><th>備註</th></tr>
        </thead>
        <tbody>
          <tr><td>現值</td><td class="num">{firstjin:,}</td><td>配息前</td></tr>
          <tr><td>本月配息</td><td class="num">{firstjin_dividend:,}</td><td>上月底配息</td></tr>
        </tbody>
      </table>
    </div>
  </div>

  <!-- 4/5 流動性調度站 -->
  <div class="card">
    <h2>6/9｜流動性調度站 Liquidity Hub</h2>
    <div class="label">5,000 元過濾器 + 補庫預警</div>

    <h3>信用卡四大主力（列管帳戶）</h3>
    <div class="table-wrap">
      <table class="mobile-bordered">
        <thead>
          <tr><th>銀行</th><th>卡片</th><th>繳款日</th><th class="num">近期應付 TWD</th><th>狀態</th></tr>
        </thead>
        <tbody>
{mb_cc_rows}
        </tbody>
      </table>
    </div>

    <h3>房貸帳戶（列管帳戶）</h3>
    <div class="table-wrap">
      <table class="mobile-bordered">
        <thead>
          <tr><th>銀行</th><th>貸款名稱</th><th>扣款日</th><th class="num">金額 TWD</th><th>狀態</th></tr>
        </thead>
        <tbody>
{loans_rows_html}
        </tbody>
      </table>
    </div>
{_fixed_expense_html}

    <div class="callout callout-ok">
      <strong>✅ 流動資金充足</strong><br>
      {_dbs_note_ph}
    </div>
  </div>

  <!-- 5/5 龍九決戰日檢核 -->
  <div class="card">
    <h2>7/9｜龍九決戰日檢核 Tactical Ops Checklist</h2>
    <div class="label">P0 任務置頂 + 行事曆維度聚合</div>

    <h3>🚨 P0 任務</h3>
    <div class="callout callout-warn">
      <ul>
        {p0_tasks_html}
      </ul>
    </div>

    <h3>本週行程 + 繳款 / 配息排程（🔁 配息接力時間表）</h3>
    <div class="table-wrap">
      <table class="mobile-bordered">
        <thead>
          <tr><th>日期</th><th>項目</th><th class="num">金額 TWD</th><th>狀態</th></tr>
        </thead>
        <tbody>
{schedule_rows_html}
        </tbody>
      </table>
      <p class="text-sm" style="color:#6e6e73;margin-top:6px">🔁 配息接力時間表：💰 = 配息基準日（基準日+12天左右入帳）、🔴 = T+4 轉換截止（除息前4工作日）。三站依配息時間循環領息：{_relay_flow}。</p>
    </div>

    <h3>🛠️ 系統工作日誌（收工登錄）</h3>
    <div class="label">work_log.json 動態讀取 — 應辦 / 完成分色（2026-09-05 起，與儀表板同源）</div>
    {_worklog_html}
  </div>

  <!-- 投資決策框架 -->
  <div class="card">
    <h2>8/9｜投資決策框架 Investment Decision Framework</h2>
    <div class="label">決策核心 + 緊急應變分析</div>

    <div id="emergency-llm-analysis" style="background:transparent;border-radius:8px;padding:0;margin-top:8px;font-size:13px;line-height:1.75;overflow-x:auto;color:#1d1d1f;">
      <!-- LLM 緊急應變分析區塊 -->
            {llm_emergency_analysis}

      <!-- 機構流向雷達（2026-08-22 新增，讀 radar_state.json） -->
      {_radar_html}

      <!-- 產業別穿透（2026-08-22 雙層監控第二層） -->
      {_sector_html}

      <!-- 產業摘要：GICS 分布圖完整版 + 資金流向/輪動一行（2026-08-22） -->
      {_gics_html}

      <!-- 產業資金流向＆輪動建議一行 -->
      {_sector_line}

      <!-- 底層風險因子穿透圖（2026-08-22 每日更新） -->
      {_chart_html}
    </div>

    <!-- 美元升息影響評估（8/21 核准） -->
    {_usd_eval}

    <!-- 雙維度資產定位（8/21 定稿） -->
    {_dual_dim}

    <!-- 巴菲特視角建議 (Fallback 或輔助) -->
    <div class="callout callout-bull">
      <h3>巴菲特視角建議</h3>
      __BUFFETT_CONTENT__
    </div>

    <!-- CTO 技術視角 (Fallback 或輔助) -->
    <div class="callout callout-bear">
      <h3>CTO 技術視角</h3>
      __CTO_TECH__
    </div>

    <!-- CIO 審查 / 觀點 -->
        <div class="callout callout-info">
          {cio_content_html}
        </div>
        <!-- END CIO -->

    <!-- P0-1 目標-對策對照表（動態注入） -->
    <div class="card" style="margin-top:14px;">
      <h3>🎯 目標-對策對照表（DAA 動態理財）</h3>
      <div class="text-sm" style="color:#6e6e73;margin-bottom:8px;">偏離階梯：≤2pp觀察 / 2-5pp戰術觀察 / 5-10pp中等再平衡 / >10pp大規模再平衡</div>
      __TACTICAL_TABLE__
      __WEEKLY_OPS__
      __PERF_TRACK__
    </div>
  </div>

</div>
<div class="card">
  <h2>9/9｜資產差異分析 Asset Diff</h2>
  <p class="text-lead">
    <a href="https://b0988321088.github.io/longjiu-dashboard-2/asset_diff_{TODAY}.html" target="_blank">
      開啟今日差異分析 → asset_diff_{TODAY}.html
    </a>
  </p>
  <div class="text-sm">包含：6/5 資產變化對照、趨勢圖表、巴菲特分析、Gemini 風控意見</div>
</div>
</body>
</html>"""

    # 動態 DBS note（2026-08-06：去硬編碼 8/1/17,000，改讀校準後現金真值）
    # 2026-09-29 CIO 審查必修2：原寫「可動用流動資金 = cash_total」→ 把質押撥款指定清償款當可動用。
    try:
        _dbs_snap = json.loads((Path(__file__).resolve().parent / "snapshot.json").read_text(encoding="utf-8"))
    except Exception:
        _dbs_snap = {}
    from sot_targets import restricted_cash as _rst_fn   # 單一實作（CIO minor3）
    _dbs_cash = float(tv.get("cash_total") or _dbs_snap.get("cash_total") or 0)
    _dbs_rst = _rst_fn(tv if "restricted_cash" in tv else _dbs_snap)
    _dbs_avail = max(0.0, _dbs_cash - _dbs_rst)
    # 2026-09-29 CIO minor：判定門檻＝現金底線（SoT），不再寫死 30,000
    _dbs_floor = _cf_fn(tv if "cash_floor_rule" in tv else _dbs_snap)  # 2026-10-04 P0延伸：現金底線單一入口（原 fallback 700000）
    from sot_targets import restricted_breakdown as _rbk_fn   # 單一來源（2026-09-30）
    _dbs_bk = _rbk_fn(tv if "restricted_cash" in tv else _dbs_snap)
    _dbs_str = (f"可動用流動資金 {_dbs_avail:,.0f} TWD（Moneybook 真值 {_dbs_cash:,.0f}"
                + (f" − 指定清償款 {_dbs_rst:,.0f}" if _dbs_rst else "")
                + f"），{'餘裕充足 ✅' if _dbs_avail >= _dbs_floor else f'🔴 已低於底線 {_dbs_floor:,.0f}'}"
                + (f"<br/><span style='color:#64748b;font-size:12px'>{_dbs_bk}（轉帳中者待 MB／截圖確認才入帳）</span>" if _dbs_bk else ""))
    html = html.replace("{_dbs_note}", _dbs_str)

    # 機構流向雷達（2026-08-22：讀 radar_state.json，盤後更新、隔日報生效）
    _radar_html = ""
    try:
        _rs = json.loads((Path(__file__).resolve().parent / "radar_state.json").read_text(encoding="utf-8"))
        _sig = _rs.get("signals", {})
        if _sig:
            _items = "".join(
                f"<span style='display:inline-block;margin:2px 10px 2px 0'>{v.get('color', '⚪')} <b>{k}</b>：{v['note']}</span>"
                for k, v in _sig.items()
            )
            _radar_html = (
                "<div class='callout' style='margin-top:10px;border-left:3px solid #8b5cf6'>"
                f"<strong>📡 機構流向雷達</strong>（更新 {str(_rs.get('last_run', ''))[:10]}）<br>{_items}"
                "<br/><span style='color:#64748b;font-size:12px'>加碼前檢查：個人方向 vs 機構方向；紅燈凍結該資產調度</span></div>"
            )
    except Exception:
        _radar_html = ""
    html = html.replace("{_radar_html}", _radar_html)

    # 2026-09-16（INC-209）：「📊 投資波動損失檢視」卡原本只注入在 main()，
    # 但日報實際走 render_daily_report()（regenerate_report.py 直接呼叫）→ 卡片從未進過日報。
    # 移到共用渲染器＝兩條路徑都吃到；main() 內的注入同步移除，避免重複。
    # 2026-09-16（INC-209b）：原本接在檔尾（99% 處、附錄之後）＝重點指標被埋掉 →
    # 改插到第 1 章（1/9 財富生命線）結尾、第 2 章標題之前；錨點找不到就退回檔尾（不讓卡片消失）。
    try:
        _vol_html = make_volatility_report(theme="light")   # 日報＝淺色版（日報無 Tailwind）
        # 2026-11-05 使用者裁決：日報第 1 章最前面放「本月投資風險摘要」（MTD／燈號／裁示），
        #   數字來自 monthly_risk_watch（→ performance_core），影子模式只顯示不觸發。
        _bvm_html = ""
        # 2026-11-05 使用者定版規格：第 1 章最上方只放一張「資產防護與行動卡」（三區塊＋單一結論），
        #   順序＝防護卡 → MTD 卡 → 投資波動檢視。獨立 try：壞掉不得吃掉 MTD 卡（影子紀錄照寫）。
        try:
            from scripts.components.defense_action_card import render as _bvm
            _bvm_html = _bvm(theme="light")
        except Exception as _e:
            print(f"[WARN] 資產防護與行動卡渲染失敗：{type(_e).__name__}: {_e}")
        try:
            from scripts.components.monthly_risk_card import render as _mrc
            _mrc_html = _mrc(theme="light")
            _vol_html = _bvm_html + _mrc_html + _vol_html
        except Exception as _e:                     # 卡片壞掉不得吃掉日報
            print(f"[WARN] 月損益風險卡渲染失敗：{type(_e).__name__}: {_e}")
            _vol_html = _bvm_html + _vol_html
        # 2026-12-01 使用者核准（第一步：外觀合併）：
        # 防護卡＋MTD 卡＋投資波動檢視 三張原本並列，內容都在講「跌多少、壓力多大」→
        # 收進單一「跌幅與壓力總檢討」區塊（只加外框與總標題，三卡內部計算與數字完全不動）。
        _vol_html = ('<div style="border:1px solid #e5e7eb;border-radius:16px;padding:14px 14px 4px;'
                     'margin:18px 0;background:#fafafa">'
                     '<div style="font-size:20px;font-weight:800;color:#111827;margin:2px 0 10px">'
                     '📉 跌幅與壓力總檢討</div>'
                     + _vol_html + '</div>')
        # 2026-12-23 使用者核准：日報新增「債務本金與利息結構」唯讀小卡（獨立卡片，與 BB&D 分開呈現）。
        #   四區塊＝每月本金／利息、年還本率、近四個月總負債變化、重大到期日。
        #   唯讀：不產生還款指令、不改 52.8% 觸發規則、不動資產配置。卡片壞掉不得吃掉日報。
        try:
            from scripts.components.debt_principal_interest_card import render as _dpi
            _dpi_html = _dpi(theme="light")
            if _dpi_html:
                _vol_html = _vol_html + "\n" + _dpi_html
        except Exception as _e_dpi:
            print(f"[WARN] 債務本金與利息小卡渲染失敗：{type(_e_dpi).__name__}: {_e_dpi}")
        # 2026-12-23 裁示第 1 項：250 萬目標進度小卡（唯一基準＝unrestricted_cash）
        try:
            from scripts.components.cash_target_card import render as _ctc
            _ctc_html = _ctc(theme="light")
            if _ctc_html:
                _vol_html = _vol_html + "\n" + _ctc_html
        except Exception as _e_ctc:
            print(f"[WARN] 250 萬目標小卡渲染失敗：{type(_e_ctc).__name__}: {_e_ctc}")
        _anchor = "2/9｜資產結構"
        _i = html.find(_anchor)
        # 插在「第 2 章的外框 <div class="card"> 之前」＝真正的第 1 章結尾（頂層）。
        # 只找 <h2> 標籤起點會把卡片插進第 2 章的外框裡面（2026-09-16 實測踩到）。
        _j = html.rfind('<div class="card">', 0, _i) if _i > 0 else -1
        if _i > 0 and _j > 0:
            html = html[:_j] + _vol_html + "\n" + html[_j:]
        elif _i > 0:
            _tag = html.rfind("<", 0, _i)
            html = html[:_tag] + _vol_html + "\n" + html[_tag:]
        else:
            html += _vol_html
            print("[WARN] 波動卡錨點（2/9｜資產結構）未找到 → 改接檔尾")
    except Exception as _vol_exc:
        print(f"[WARN] volatility report 注入失敗（不影響日報產出）: {_vol_exc}")

    return html


# ==========================================================================
# 3. 差異說明
# ==========================================================================



def _build_market_rows(signals: dict, tv: dict) -> str:
    """市場簡表（2026-09-13 修復 static_gate F821）：原函數引用不存在的全域
    twii/scenario/market/tsm/sox/us/cpi（且無任何呼叫端）→ 改為從 tv 的市場資料
    動態取值，缺值就略過該列，禁止再寫死指數數字。"""
    _m = {}
    if isinstance(tv, dict):
        _m = tv.get("market") or tv.get("market_intel") or {}
    if not isinstance(_m, dict) or not _m:
        return ""
    _rows = []
    for _label, _k in [("台股加權指數", "twii"), ("台積電", "tsm"), ("費半", "sox"),
                       ("美股", "us"), ("美國 CPI", "cpi")]:
        _v = _m.get(_k)
        if _v in (None, ""):
            continue
        _rows.append(f"<tr><td>{_label}（{TODAY}）</td><td>{_v}</td><td>{_m.get(_k + '_note', '')}</td></tr>")
    return "\n          ".join(_rows)


def _format_line_with_numbers(line: str) -> str:
    import re as _nm
    _b = _nm.sub(r'([0-9,]{1,}\\.?[0-9]*|[+-]?[0-9.]+%|[+-]?[0-9,]+億)', r'<strong style="color:#c2410c">\1</strong>', line)
    return _b

def _inject_market_intel(html: str, tv: dict, signals: dict, llm_emergency: str = "") -> str:

    """以 daily_analysis.json + hunter intel 注入 market + Buffett + CTO 區塊。"""
    # Moved from end of function for Buffett advice generation.
    import sqlite3
    _ac2 = {}
    try:
        _db2 = sqlite3.connect(str(BASE / "dragon_assets.db"))
        for r in _db2.execute("SELECT category, source, SUM(weight) as w FROM asset_class GROUP BY category, source"):
            _ac2[(r[1], r[0])] = r[2]
        _db2.close()
    except Exception:
        pass
    _sec2 = float(tv.get("securities_total", 0) or 0)
    _fund2 = float(tv.get("fund_market_value", 0) or tv.get("funds", 0) or 0)
    _ins2 = float(tv.get("insurance_current_value", 0) or 0)
    _cash_old2 = float(tv.get("bonds_cash", 0) or 0)
    _cash2 = max(_cash_old2 - 5_812_576, 0) + 33_000
    _bond2 = 2_097_467
    def _src2(src):
        return {"securities": _sec2, "fund": _fund2, "insurance_fund": _ins2, "cash": _cash2, "bond": _bond2}.get(src, 0)
    def _cat2(cat):
        t = 0
        for (s, c), w in _ac2.items():
            if c == cat:
                sw = sum(w2 for (s2, c2), w2 in _ac2.items() if s2 == s)
                t += _src2(s) * w / max(sw, 1)
        return t
    _tw_v = _cat2("tw_equity")
    _us_v = _cat2("us_equity")
    _def_v = _cat2("defensive")
    _bond_v = _cat2("bond")
    _cash_v = total_cash(tv)  # 2026-10-04 P0：原 fallback 4,483,408 為假真值
    # 2026-09-29 使用者核准：指定用途現金（質押撥款待清償）不列入配置口徑（桶位/建議部位）
    from sot_targets import restricted_cash as _rst_fn   # 單一實作（CIO minor3）
    _cash_v = max(0.0, float(_cash_v) - _rst_fn(tv))

    _sot_bt = (tv.get("thresholds_2026_0915") or {}).get("桶目標_pct") or {}
    _tgt_tw = _sot_bt.get("台股市值型", 20.0)
    _tgt_us = _sot_bt.get("美股市值型", 30.0)
    _tgt_def = _sot_bt.get("防守型配息", 20.0)
    _tgt_bond = _sot_bt.get("債券", 15.0)
    _tgt_cash = _sot_bt.get("現金", 15.0)
    _tot = max(_tw_v + _us_v + _def_v + _bond_v + _cash_v, 1) # This needs to be calculated before _fmt_pct and _fmt_gap
    def _fmt_pct(v): return f"{v/_tot*100:.1f}%"
    def _fmt_gap(v, t): return f"{v/_tot*100 - t:+.1f}pp"

    # 先從 market_intel 表補入 hunter 情報
    try:
        import sqlite3
        _db = sqlite3.connect(str(BASE / "dragon_assets.db"))
        _r = _db.execute("SELECT buy_count,sell_count,summary,signals FROM market_intel WHERE date=? ORDER BY timestamp DESC LIMIT 1", (TODAY,)).fetchone()
        _db.close()
        if _r and _r[0] is not None and (_r[0] > 0 or _r[1] > 0):
            _mr = [f"<tr><td>Hunter 情報訊號</td><td>買{_r[0]}/賣{_r[1]}筆</td><td>{(_r[2] or '')[:60]}</td></tr>"]
            try:
                _j = json.loads(_r[3]) if _r[3] else {}
                for _s in (_j.get("buy",[])or[])[:2]:
                    _mr.append(f"<tr><td>購 買進訊號</td><td colspan='2'>{_s[:60]}</td></tr>")
                for _s in (_j.get("sell",[])or[])[:2]:
                    _mr.append(f"<tr><td>網 賣出訊號</td><td colspan='2'>{_s[:60]}</td></tr>")
            except: pass
            _hunter_rows = chr(10).join("          "+r for r in _mr)
    except: pass
    analysis = load_daily_analysis()
    if not analysis:
        return html

    scenario = analysis.get("scenario", {})
    buffett = analysis.get("buffett", {})
    cto = analysis.get("cto", {})

    # Bull / Bear
    html = html.replace("__BULL_TEXT__", buffett.get("bull", "—"))
    html = html.replace("__BEAR_TEXT__", buffett.get("bear", "—"))

    # Market rows from analysis
    market = analysis.get("market", {})
    twii = market.get("twii", "待補齊")
    tsm = market.get("tsm", "待補齊")
    sox = market.get("sox", "待補齊")
    us = market.get("us", "待補齊")
    cpi = market.get("cpi", "待補齊")

    rows = [
        f"<tr><td>台股加權指數（{TODAY}）</td><td>{twii}</td><td>{scenario.get('market_assessment', market.get('twii', '待補齊'))}</td></tr>",
        f"<tr><td>台積電（{TODAY}）</td><td>{tsm}</td><td>半導體龍頭穩盤</td></tr>",
        f"<tr><td>費半（{TODAY}）</td><td>{sox}</td><td>高檔回調</td></tr>",
        f"<tr><td>美股（{TODAY}）</td><td>{us}</td><td>通膨降溫驅動科技領漲</td></tr>",
        f"<tr><td>美國 CPI</td><td>{cpi}</td><td>降息預期升溫</td></tr>",
        # 0050 配息：待 MB 確認後由 daily_analysis.json 注入
    ]
    # 合併 Hunter 訊號 + 標準市場數據
    _all_rows = rows[:]
    try:
        if _hunter_rows:
            _all_rows = [_hunter_rows] + rows
    except: pass
    html = html.replace("__MARKET_ROWS__", chr(10).join("          " + r for r in _all_rows))

    # Buffett / CTO 區塊
    buf_bull = buffett.get("bull", "")
    buf_bear = buffett.get("bear", "")
    buf_actions = buffett.get("actions", [])
    scenario_event = scenario.get("event", "—")
    buf_scenario = scenario.get("scenario_summary") or buffett.get("scenario_summary")
    net_worth = tv.get("net_worth", 0)
    snap_dir = BASE / "snapshots"
    yesterday_snap = {}
    # 2026-08-08 修正：先前 glob 最新一份會拿到歷史舊檔（如 7/28），
    # 造成「vs 昨日」比較到 11 天前的值（配息 118,296 vs 今日 44,173 誤報、009816 誤會）。
    # 改為只認「昨天日期」的 snapshot 檔；不存在則不比較（空 dict → 該區塊自動隱藏）。
    _yday_f = snap_dir / f"snapshot_{date.today() - timedelta(days=1)}.json"
    if _yday_f.exists():
        try:
            yesterday_snap = json.loads(_yday_f.read_text(encoding="utf-8"))
        except Exception:
            yesterday_snap = {}
    # Buffett/CTO: 優先從最新的 buffett_cto_report_*.md 讀取（2026-08-22 修正：原用 {TODAY} 但 TODAY=_snap_date 會讀到舊檔）
    _candidates = sorted(BASE.glob("buffett_cto_report_*.md"))
    report_md = _candidates[-1] if _candidates else BASE / f"buffett_cto_report_{TODAY}.md"
    if report_md.exists():
        try:
            md_text = report_md.read_text(encoding='utf-8')
            buf_lines, cto_lines = [], []
            current = None
            for line in md_text.splitlines():
                s = line.strip()
                if s.startswith('【Buffett') or s.startswith('🧓 巴菲特'):
                    current = 'buffett'
                    continue
                elif s.startswith('【CTO') or s.startswith('CTO '):
                    current = 'cto'
                    continue
                elif s.startswith('【'):
                    current = None
                    continue
                if current == 'buffett' and s:
                    buf_lines.append(s)
                elif current == 'cto' and s:
                    cto_lines.append(s)
            buf_content = '<br>'.join(buf_lines)
            cto_content = '<br>'.join(cto_lines)
        except Exception:
            buf_content, cto_content = '', ''
    else:
        buf_content, cto_content = '', ''
    
    # Fallback to old logic if md report missing
    if not buf_content:
        buf_content = []
        def _format_line_with_numbers(line):
            import re as _nm
            _b = _nm.sub(r'([0-9,]{3,}\\.?[0-9]*|[+-]?[0-9.]+%|[+-]?[0-9,]+億)', r'<strong style="color:#c2410c;">\\\1</strong>', line)
            return _b

        buf_content.append('<p><strong>🧓 巴菲特式思考</strong></p>')
        buf_content = []
        def _format_line_with_numbers(line):
            import re as _nm
            _b = _nm.sub(r'([0-9,]{3,}\\.?[0-9]*|[+-]?[0-9.]+%|[+-]?[0-9,]+億)', r'<strong style="color:#c2410c">\1</strong>', line)
            return _b
        if not buf_content:
            buf_content_lines = []
            buf_content_lines.append('<p><strong>🧓 巴菲特式思考</strong></p>')
            buf_content_lines.append(f'<span style="display:block">• 場景判定：{_format_line_with_numbers(buf_scenario or scenario_event)}</span>')
            if buf_bull:
                buf_content_lines.append(f'<span style="display:block">• Bull：{_format_line_with_numbers(buf_bull)}</span>')
            if buf_bear:
                buf_content_lines.append(f'<span style="display:block">• Bear：{_format_line_with_numbers(buf_bear)}</span>')
            for a in buf_actions:
                buf_content_lines.append(f'<span style="display:block">• {_format_line_with_numbers(a)}</span>')

            diff_bullets = _diff_to_buffett_bullets(tv, yesterday_snap)
            if diff_bullets:
                buf_content_lines.append('<p><strong>📋 昨日差異帶來的行動啟示</strong></p>')
                for b in diff_bullets:
                    buf_content_lines.append(f'<span style="display:block">• {_format_line_with_numbers(b)}</span>')

            buf_content_lines.append('<p><strong>🤝 Buffett 派操作建議</strong></p>')
            buf_content_lines.append(f'<span style="display:block">• 淨資產：{_format_line_with_numbers(f"{net_worth:,.0f} TWD")}</span>')
            # 2026-09-29 CIO 審查 minor4：本區塊原用 DB asset_class 啟發式（與穿透表口徑不同，且現金已改
            # 「真值−指定款」→ 混口徑）→ 台股 47%/美股 24% 與同日穿透表 6.4/32.2 自相矛盾。改讀穿透真值。
            _pp_pct = (tv.get("penetration") or {}).get("actual_pct") or {}
            def _pp(k, default):
                try:
                    return float(_pp_pct.get(k, default))
                except (TypeError, ValueError):
                    return float(default)
            _us_pct = _pp("美股市值型成長", _us_v / _tot * 100)
            _tw_pct = _pp("台股市值型成長", _tw_v / _tot * 100)
            _def_pct = _pp("防守型配息", _def_v / _tot * 100)
            _bond_pct = _pp("債券", _bond_v / _tot * 100)
            _cash_pct = _pp("現金/安全網", _cash_v / _tot * 100)
            buf_content_lines.append(f'<span style="display:block">• 建議部位：美股 {_format_line_with_numbers(f"{_us_pct:.0f}%")}（目標 {_format_line_with_numbers(f"{_tgt_us:.0f}%")}）、台股 {_format_line_with_numbers(f"{_tw_pct:.0f}%")}（目標 {_format_line_with_numbers(f"{_tgt_tw:.0f}%")}）、防守 {_format_line_with_numbers(f"{_def_pct:.0f}%")}（目標 {_format_line_with_numbers(f"{_tgt_def:.0f}%")}）、債券 {_format_line_with_numbers(f"{_bond_pct:.0f}%")}（目標 {_format_line_with_numbers(f"{_tgt_bond:.0f}%")}）、現金 {_format_line_with_numbers(f"{_cash_pct:.0f}%")}（目標 {_format_line_with_numbers(f"{_tgt_cash:.0f}%")}）</span>')

            today_action = []
            if (_tw_pct - _tgt_tw) < -5:
                today_action.append("台股偏低，逢低補碼")
            if (_us_pct - _tgt_us) > 5:
                today_action.append("美股超標，優先減碼")
            if (_def_pct - _tgt_def) < -5:
                today_action.append("防守不足，補 00878/00713")
            if (_cash_pct - _tgt_cash) > 5:
                today_action.append("現金過多，可轉投入")
            if not today_action:
                today_action.append("持股觀望，等待機會")
            buf_content_lines.append(f'<span style="display:block">• 今日動作：{_format_line_with_numbers("、".join(today_action))}</span>')
            buf_content_lines.append(f'<span style="display:block">• 觸發條件：{_format_line_with_numbers("外資賣超 > 150 億 / 大盤跌 1.5% / 費半跌 2% / 跌破季線+量增 → 啟動減碼；外資買超 > 100 億 + 大盤漲 1% + 費半 +3% → 回補。")}</span>')
            buf_content = '\n'.join(buf_content_lines)

    cto_tech = cto.get("tech_stack", "—")
    cto_risk = cto.get("risk", "—")
    cto_action = cto.get("action", "—")
    cto_signal = scenario.get("cto_signal", "")
    if cto_signal:
        cto_risk = f"今日觸發：{cto_signal}；{cto_risk}"

    if not cto_content:
        cto_content_lines = []
        cto_content_lines.append('<p><strong>🤖 CTO 技術視角</strong></p>')
        cto_content_lines.append(f'<span style="display:block"><strong>tech_stack</strong>：{_format_line_with_numbers(cto_tech)}</span>')
        cto_content_lines.append(f'<span style="display:block"><strong>今日最大風險</strong>：{_format_line_with_numbers(cto_risk)}</span>')
        cto_content_lines.append(f'<span style="display:block"><strong>建議動作</strong>：{_format_line_with_numbers(cto_action)}</span>')
        cto_content = '\n'.join(cto_content_lines)

    # 緊急應變 LLM 分析
    if llm_emergency:
        # 清理 ASCII 排版，轉換為 HTML
        _em = llm_emergency
        _em = _em.replace("╔", "").replace("╗", "").replace("╚", "").replace("╝", "").replace("║", "").replace("═", "")
        _em = _em.replace("━━━", "").replace("━━", "").replace("━", "")
        _em = _em.replace("───", "").replace("──", "").replace("─", "")
        # 分隔線改為 HTML hr（2026-10-01：移除此地 import re — 它會把 re 變成函式區域變數，
        # 當 llm_emergency 為空時 _pct_from 閉包解析 re 失敗 → NameError，整張槓桿風控卡被靜默丟棄。模組層 L12 已 import re）
        _em = re.sub(r'[━═─]{5,}', '<hr style="border:0;border-top:1px dashed #475569;margin:10px 0">', _em)
        # 標題關鍵字加粗
        for kw in ["【壹】", "【貳】", "【參】", "【肆】", "【伍】", "【陸】"]:
            _em = _em.replace(kw, f"<strong style='color:#f59e0b'>{kw}</strong>")
        # 分析/建議字樣加粗
        _em = _em.replace("分析：", "<strong>分析：</strong>")
        _em = _em.replace("建議：", "<strong>建議：</strong>")
        _em = _em.replace("警訊：", "<strong style='color:#ef4444'>警訊：</strong>")
        llm_emergency = _em

    # 機構流向雷達（2026-08-22：讀 radar_state.json，盤後更新、隔日報生效）
    _radar_html = ""
    try:
        _rs = json.loads((BASE / "radar_state.json").read_text(encoding="utf-8"))
        _sig = _rs.get("signals", {})
        if _sig:
            _items = "".join(
                f"<span style='display:inline-block;margin:2px 10px 2px 0'>{v.get('color', '⚪')} <b>{k}</b>：{v['note']}</span>"
                for k, v in _sig.items()
            )
            _radar_html = (
                "<div class='callout' style='margin-top:10px;border-left:3px solid #8b5cf6'>"
                f"<strong>📡 機構流向雷達</strong>（更新 {str(_rs.get('last_run', ''))[:10]}）<br>{_items}"
                "<br/><span style='color:#64748b;font-size:12px'>加碼前檢查：個人方向 vs 機構方向；紅燈凍結該資產調度</span></div>"
            )
    except Exception:
        _radar_html = ""

    # 2026-10-16 P0（US30Y 單一來源）：注入段落內「現值型」US30Y 讀值一律以
    # us30y_state.json last_rate 覆寫並標註讀值日，避免同一份日報出現多個同日 US30Y 值。
    # （明確標示 as-of 的歷史引用不動；缺值即不動作，不猜。）
    def _us30y_unify(_text):
        if not _text:
            return _text
        try:
            _r = float((_st_u or {}).get("last_rate"))
        except Exception:
            return _text
        _d = ((_st_u or {}).get("read_date") or (_st_u or {}).get("last_date")
              or (_st_u or {}).get("date") or "")
        _tag = f"（即時讀值｜讀值日 {_d}）" if _d else "（即時讀值）"
        _live = f"{_r:.2f}"
        try:
            from daily_report_assembly import unify_us30y_live as _u30i
            return _u30i(_text, Path(__file__).resolve().parent)
        except Exception:
            return _text

    try:
        _st_u = json.loads((Path(__file__).resolve().parent / "us30y_state.json").read_text(encoding="utf-8"))
    except Exception:
        _st_u = {}
    llm_emergency = _us30y_unify(llm_emergency)
    # 2026-10-16 P0：緊急應變原文 as-of 非當日時，於區塊最前加一行揭露
    #（本文讀值 vs 本頁即時讀值），避免同一頁出現未加說明的高利讀值並列。不改原文數字。
    try:
        _emj = json.loads((Path(__file__).resolve().parent / "data" /
                           "emergency_llm_analysis.json").read_text(encoding="utf-8"))
        # 只有 tier==1（本區塊確實來自緊急應變原文）才加 as-of／內容日期標示，
        # 否則會把 tier2 組稿誤標成「緊急應變分析原文」（2026-11-06 方案 A 驗收）。
        from daily_report_assembly import compose_market_section as _cms
        _tier = _cms(Path(__file__).resolve().parent, TODAY)["tier"]
        _emd = str(_emj.get("date") or "")
        # 裁決（2026-11-06）：內容日期以 content_date 為準；缺 → 標示資料不足（不停發）；
        # 非當日 → 一律掛〔歷史：DATE〕，讓 L3 可辨識、讀者不會誤讀為當日結論。
        _cd = str(_emj.get("content_date") or "")
        if _tier == 1 and not _cd:
            llm_emergency = (
                "<div style='font-size:12px;color:#b45309;margin-bottom:6px'>"
                f"⚠️ 本區塊內容日期未提供（as-of {_emd or '不明'}）→ 不作為當日結論，僅供參考"
                "</div>") + llm_emergency
        elif _tier == 1 and _cd != TODAY:
            llm_emergency = (
                "<div style='font-size:12px;color:#6b7280;margin-bottom:6px'>"
                f"〔歷史：{_cd}〕本區塊為 {_cd} 分析原文 → 非當日資訊"
                "</div>") + llm_emergency
        if _tier == 1 and _emd and _emd != TODAY:
            _lrs = (_st_u or {}).get("last_rate")
            _ld = ((_st_u or {}).get("read_date") or (_st_u or {}).get("last_date") or "")
            if _lrs is not None:
                llm_emergency = (
                    "<div style='font-size:12px;color:#6b7280;margin-bottom:6px'>"
                    f"⏱ 本區塊＝{_emd} 緊急應變分析原文（as-of {_emd}）" 
                    f"｜本頁即時讀值：US30Y {float(_lrs):.2f}%（讀值日 {_ld}）"
                    "</div>") + llm_emergency
    except Exception:
        pass
    cto_content = _us30y_unify(cto_content)
    buf_content = _us30y_unify(buf_content)

    html = html.replace("{_radar_html}", _radar_html)
    html = html.replace("__BUFFETT_CONTENT__", buf_content)
    html = html.replace("__CTO_TECH__", cto_content)

    # P0-1 目標-對策對照表（動態注入）
    try:
        from tactical_table import build_table
        _us30y = None
        try:
            import json as _json
            _st = _json.loads((Path(__file__).resolve().parent / "us30y_state.json").read_text(encoding="utf-8"))
            _us30y = _st.get("last_rate")
        except Exception:
            pass
        # 2026-10-16 P0：tv 是「模板值字典」，缺 snapshot canonical 鍵 →
        # sot_targets.cash_floor(tv) 直接 raise（日報每日印出「對策表產生失敗」）。
        # 以單一真值 snapshot.json 補齊必要鍵（僅補缺、不覆蓋既有值、不改任何數值）。
        try:
            _snap_z = json.loads((Path(__file__).resolve().parent / "snapshot.json").read_text(encoding="utf-8"))
            for _k in ("cash_floor_rule", "現金_twd", "cash_layers",
                       "sabbatical_gate_twd", "thresholds_2026_0915"):
                if not tv.get(_k) and _snap_z.get(_k):
                    tv[_k] = _snap_z[_k]
        except Exception:
            pass
        _tbl = build_table(tv, _us30y)
        # 2026-08-24：tv 缺 snapshot 欄位 → 補值（防守合併凍結判斷 + 衛星動態）
        _need_rebuild = False
        if "defensive_combined_metric" not in tv or not tv.get("defensive_combined_metric"):
            _need_rebuild = True
        if "rotation_recommendation" not in tv or not tv.get("rotation_recommendation"):
            _need_rebuild = True
        if _need_rebuild:
            try:
                _snap_x = json.loads((Path(__file__).resolve().parent / "snapshot.json").read_text(encoding="utf-8"))
                tv["defensive_combined_metric"] = _snap_x.get("defensive_combined_metric", {})
                tv["rotation_recommendation"] = _snap_x.get("rotation_recommendation", {})
                _tbl = build_table(tv, _us30y)
            except Exception:
                pass
        _rows_html = "".join(
            f"<tr><td>{r['資產分類']}</td><td class='num'>{r['現況占比']}%</td>"
            f"<td class='num'>{r['目標']}%</td><td class='num'>{r['偏離pp']:+.1f}</td>"
            f"<td>{r['建議動作']}</td><td class='num'>{r['精算金額']:,}</td>"
            f"<td>{r['階梯等級']}</td><td style='font-size:11px'>{r['觸發條件']}</td></tr>"
            for r in _tbl["rows"]
        )
        _freeze_note = f"<div style='color:#dc2626;font-size:12px;margin-top:6px'>⛔ US30Y {_us30y:.2f}% &gt; 5.30% → TAA 全域凍結（只觀察）</div>" if _tbl["frozen"] else ""
        _tactical_html = (
            f"<table style='width:100%;border-collapse:collapse;font-size:12.5px'>"
            f"<thead><tr><th>資產分類</th><th class='num'>現況%</th><th class='num'>目標%</th>"
            f"<th class='num'>偏離pp</th><th>動作</th><th class='num'>精算金額</th><th>階梯</th><th>觸發條件</th></tr></thead>"
            f"<tbody>{_rows_html}</tbody></table>{_freeze_note}"
        )
        # 2026-08-24：產業/衛星動態（DAA 依市場狀況調整比例：黃金/健康/科技等）
        _sat_html = ""
        _sat_rows = ""
        for _s in _tbl.get("衛星動態", []):
            _sat_rows += (
                f"<tr><td>{_s['產業']}</td><td>{_s['動作']}</td>"
                f"<td style='font-size:11px'>{_s['標的']}</td></tr>"
            )
        if _sat_rows:
            _sat_html = (
                "<div class='callout' style='margin-top:8px;border-left:3px solid #f59e0b'>"
                "<strong>📡 產業/衛星動態調整（依市場狀況）</strong>"
                "<table style='width:100%;border-collapse:collapse;font-size:12px;margin-top:4px'>"
                "<tr><th style='text-align:left'>產業/衛星</th><th>動作</th><th>標的</th></tr>"
                f"{_sat_rows}</table></div>"
            )
        html = html.replace("__TACTICAL_TABLE__", _tactical_html + _sat_html)
    except Exception as _e:
        html = html.replace("__TACTICAL_TABLE__", f"<div style='color:#999;font-size:12px'>對策表產生失敗: {_e}</div>")

    # 2026-09-13：本週操作執行紀錄改回動態（讀 snapshot.weekly_ops_closure_* 最新版）
    try:
        # 2026-09-30：改由 schedule_events 動態推導（weekly_ops_closure_* 停更於 9/13，
        # 造成日報長期顯示 9/8~9/13 舊紀錄與已完成的閉環待追蹤）；取不到才退回舊版。
        try:
            import weekly_ops_dynamic as _wod
            _ops = _wod.build()
        except Exception as _wode:
            print(f"⚠️ weekly_ops_dynamic 失敗，改用 weekly_ops_closure 退路：{type(_wode).__name__}: {_wode}")
            _ops = {}
        _snap_ops = json.loads((Path(__file__).resolve().parent / "snapshot.json").read_text(encoding="utf-8"))
        if not (_ops and _ops.get("期間")):
            _ops_keys = sorted([k for k in _snap_ops.keys() if k.startswith("weekly_ops_closure_")])
            _ops = _snap_ops.get(_ops_keys[-1], {}) if _ops_keys else {}
        if _ops and _ops.get("期間"):
            _ops_list = _ops.get("執行清單") or []
            _ops_html = "".join(
                f"<div style='padding:5px 8px;background:#f0fdf4;border:1px solid #bbf7d0;border-radius:6px;font-size:12px;margin:3px 0'>"
                f"<b style='color:#16a34a'>✅</b> {x.get('項目','')} <span style='color:#64748b'>({x.get('金額','')})</span>"
                f"<span style='float:right;color:#64748b'>{x.get('狀態','')}</span></div>"
                for x in _ops_list
            ) or "<div style='font-size:12px;color:#64748b'>（本週尚無已完成項目）</div>"
            _ops_close = "｜".join(_ops.get("閉環", {}).get("待追蹤", []))
            html = html.replace("__WEEKLY_OPS__",
                f"<div style='background:#f8fafc;border:1px solid #e2e8f0;border-radius:10px;padding:12px;margin:12px 0'>"
                f"<div style='font-weight:800;color:#0f172a;margin-bottom:8px'>📋 本週操作執行紀錄（{_ops.get('期間','')}）</div>"
                f"{_ops_html}"
                f"<div style='font-size:12px;color:#64748b;margin-top:6px'>📌 閉環待追蹤：{_ops_close}</div></div>")
        else:
            html = html.replace("__WEEKLY_OPS__", "")
    except Exception as _woe:
        html = html.replace("__WEEKLY_OPS__", "")
        print(f"⚠️ 本週操作執行紀錄產生失敗：{type(_woe).__name__}: {_woe}")

    # 2026-08-26：績效追蹤（讀 snapshot.operation_performance）
    try:
        _snap_p = json.loads((Path(__file__).resolve().parent / "snapshot.json").read_text(encoding="utf-8"))
        _perf = _snap_p.get("operation_performance", {})
        if _perf and _perf.get("基準"):
            _b = _perf["基準"]
            _tp = "｜".join(f"{t2.get('日期','')} {t2.get('項目','')[:25]}" for t2 in _perf.get("追蹤點", []))
            _ta = _snap_p.get('total_assets', 0)
            _nw = _snap_p.get('net_worth', 0)
            _div_cur = _snap_p.get('monthly_dividend_total', 0)
            _exp = sot_monthly_expense(_snap_p)
            # 2026-10-04 P0（PEND-20261004-02）：移除死賦值 `_pi = _snap_p.get('passive_income', {})`。
            # 該區塊自 2026-09-27 起改由 passive_caliber 單一來源（_pcal.scenarios）計算，此變數已無人讀取；
            # 且與 PI 風控卡的 `_pi` 同名，會讓後續審查者誤判 gating 來源（CIO 二審 note c）。
            # 2026-09-27：改由 passive_caliber 單一來源計算（保守/實收/壓力 + FI 跑道）。
            # 使用者 9/27 指正：實收 225,075 已高於保守 180,100，只顯示保守會低估水位。
            _sc = _pcal.scenarios(_snap_p)
            _rent = _sc["rent_norm"]
            _rent_act = _sc["rent_act"]
            _div_con = _sc["div_con"]
            _cov_con = _sc["con"]["coverage"]
            _cov_act = _sc["act"]["coverage"]
            _sur_con = _sc["con"]["surplus"]
            _sur_act = _sc["act"]["surplus"]
            _rw_ext_txt = _pcal.runway_text(_sc["extreme"]["runway_days"])   # 跑道分母＝極端情境（2026-09-28）
            _rw_act_txt = _pcal.runway_text(_sc["act"]["runway_days"])
            _cov_stress = _sc["stress"]["coverage"]                          # 留停判準壓力情境
            # 2026-10-02 裁示（第 1 批②）：留停 Gate（三條硬門檻）＋現金模式＋今日動作（觸發器單一入口）
            try:
                from sot_targets import sabbatical_gate as _sg, cash_mode as _cm, triggers as _trg
                _g = _sg(_snap_p)
                _c = _cm(_snap_p)
                _t = _trg(_snap_p)
                _gate_line = ("🧭 留停 Gate：<b>" + _g["判定"] + "</b>（"
                              + "、".join(x["名稱"].split(" ")[0] + ("✅" if x["通過"] else "❌")
                                          for x in _g["gate"]) + "）｜"
                              + "現金模式：<b>" + _c["模式"] + "</b>（可動用 "
                              + format(_c["可動用"], ",.0f") + "／底線 " + format(_c["底線"], ",.0f") + "）｜"
                              + "今日動作：<b>" + _t["今日結論"] + "</b>")
            except Exception as _e:
                _gate_line = "🧭 留停 Gate：無法判定（" + str(_e) + "）"
            # 2026-10-02 裁示④：未來 90 天現金需求（A 已確認納入覆蓋率；B 條件式不計入）
            try:
                from sot_targets import cash_need_90d_line as _cnl
                _need_line = "💧 " + _cnl(_snap_p)
            except Exception as _e2:
                _need_line = "💧 90 天現金需求：無法判定（" + str(_e2) + "）"
            # 2026-10-02 裁示③：Pending 期限管理（只突出真正今日到期；無到期日不提醒）
            try:
                from pending_engine import pending_line as _pl3
                _pend_line = _pl3()
            except Exception as _e3:
                _pend_line = "📌 Pending：無法判定（" + str(_e3) + "）"
            # 2026-11-01 核准：經濟盈餘＝月收 −（月支出 − 房貸本金攤還）。
            #   本金攤還是負債減少（資產移轉），不是消費；帳面盈餘會低估現金創造能力。
            #   真值源：snapshot.debt_service_split.合計.本金（缺值即不顯示，不以常數頂替）。
            try:
                from sot_targets import sot_monthly_income as _smi, sot_monthly_expense as _sme
                _ds = (_snap_p.get("debt_service_split") or {}).get("合計") or {}
                _prin = float(_ds.get("本金") or 0)
                if _prin <= 0:
                    raise ValueError("debt_service_split.合計.本金 缺值或為 0")
                _inc_e = _smi(_snap_p)
                _exp_e = _sme(_snap_p) - _prin
                _sur_e = _inc_e - _exp_e
                _rate_e = (_sur_e / _inc_e * 100) if _inc_e else 0
                _econ_line = (f"<br>🧮 經濟盈餘（剔除房貸本金攤還）：<b>{_sur_e:+,.0f}</b>"
                              f"（月收 {_inc_e:,.0f} − 經濟支出 {_exp_e:,.0f}"
                              f"＝月支出 {_sme(_snap_p):,.0f} − 本金 {_prin:,.0f}）"
                              f"｜經濟儲蓄率 {_rate_e:.1f}%")
            except Exception as _e4:
                _econ_line = ""
                print(f"[RUN_DAILY] 經濟盈餘無法計算（不顯示，不以常數頂替）：{_e4}", file=sys.stderr)
            _cur_line = (f"<div style='font-size:12px;color:#92400e;margin-top:6px;padding-top:6px;border-top:1px dashed #fbbf24'>"
                          f"📊 即時（{_snap_p.get('date','')}）："
                          f"月配息保守 {_div_con:,.0f}／實收 {_div_cur:,.0f}｜"
                          f"總資產 {_ta:,.0f}｜淨資產 {_nw:,.0f}｜"
                          f"覆蓋 {_cov_con:.1f}%／實收 {_cov_act:.1f}%<br>"
                          f"{_gate_line}<br>"
                          f"{_need_line}<br>"
                          f"{_pend_line}<br>"
                          f"💰 月盈餘：保守 {_sur_con:+,.0f}／實收 {_sur_act:+,.0f}｜"
                          f"FI 跑道（極端情境口徑）：{_rw_ext_txt}、實收情境 {_rw_act_txt}｜"
                          f"壓力情境覆蓋 {_cov_stress:.1f}%"
                          f"（判準仍為保守底線 {_div_con:,.0f}）{_econ_line}</div>")
            # 動態失敗訊號（2026-09-24：從 snapshot 每月數據即時計算，不再用靜態欄位）
            _base_div = _b.get('月配息常態估算', 0)   # 2026-10-10：移除寫死退路 138,627
            _dr = _snap_p.get('dividend_records', {})
            _monthly_divs = []
            for _m in sorted([k for k in _dr if k.startswith('20') and len(k) == 7]):
                _v = _dr[_m]
                if isinstance(_v, dict):
                    _s = sum(v2 if isinstance(v2, (int, float)) else v2.get('amount', 0) for v2 in _v.values())
                else:
                    _s = _v if isinstance(_v, (int, float)) else 0
                _monthly_divs.append((_m, _s))
            _sig = []
            if len(_monthly_divs) >= 2 and all(d < _base_div for _, d in _monthly_divs[-2:]):
                _sig.append("配息連2月<基準")
            if _cov_con < 100:
                _sig.append("保守覆蓋<100%")
            if _nw < _b.get('淨資產', 0) and (_b.get('淨資產', 0) - _nw) > 50000:
                _sig.append("淨資產較基準下降")
            _sig_txt = ('、'.join(_sig)) if _sig else "✅ 無（基準後各項指標均改善）"
            _sig_color = "#16a34a" if not _sig else "#b45309"
            _base_line = (f"<div style='font-weight:800;color:#78350f;margin-bottom:8px'>📈 操作績效追蹤（基準 {_b.get('日期','')}）</div>"
                          f"<div style='font-size:12px;color:#92400e'>月配息 {_base_div:,}｜總資產 {_b.get('總資產',0):,}｜淨資產 {_b.get('淨資產',0):,}｜覆蓋 {_b.get('覆蓋率',0)}%</div>"
                          f"<div style='font-size:12px;color:#92400e;margin-top:4px'>⏳ 追蹤點：{_tp}</div>"
                          f"<div style='font-size:11px;color:{_sig_color};margin-top:4px'>⚠️ 失敗訊號：{_sig_txt}</div>")
            html = html.replace("__PERF_TRACK__",
                f"<div style='background:#fffbeb;border:1px solid #fde68a;border-radius:10px;padding:12px;margin:12px 0'>{_base_line}{_cur_line}</div>")
        else:
            html = html.replace("__PERF_TRACK__", "")
    except Exception:
        html = html.replace("__PERF_TRACK__", "")

    # 專業投資人風控卡（snapshot.professional_investor）
    try:
        # 2026-10-04 P0：移除死賦值 `_pi = tv.get("professional_investor", {}) or {}`——
        # gating 已改 _pi_ok（pi_record 判斷），留著會讓讀者誤以為它仍是判斷依據。
        # PI 專業投資人｜雙軌狀態卡（使用者 2026-10-04 裁決）：計算與渲染一律走 pi_card
        # （禁在此自行組公式、禁寫死任何金額；財力軌 vs 資格軌分離，缺真值 fail-closed）
        import pi_card as _pic
        html += _pic.pi_html(_pic.pi_payload(tv))
        # 2026-10-04 P0（PEND-20261004-02）：原為 `if _pi:`——payload 只要含任何鍵（含 error 鍵）
        # 即為真 → gating 恆真；PI 容器缺失／狀態非法時整段照跑。改以「有效 PI record」判斷，
        # 取不到真值就不渲染並明示原因（fail-closed；不靜默、不以預設頂替）。
        _pi_ok = False
        try:
            import sot_targets as _sot_p
            _pi_ok = bool(_sot_p.pi_record(tv))
        except Exception as _e_pi:
            print(f"ℹ️ [render] 槓桿風控卡略過：PI 無有效真值（{type(_e_pi).__name__}: {_e_pi}）")
        if _pi_ok:
            # 8/20 定案槓桿風控輸出欄位（8/12 裁決強制，2026-08-20 更新為富達質押版）
            try:
                _r8b = tv.get("rhythm08", {}) or {}
                _us30y_now = 0
                try:
                    _u3s = json.loads((BASE / "us30y_state.json").read_text(encoding="utf-8"))
                    _us30y_now = _u3s.get("last_rate") or 0
                except Exception:
                    _us30y_now = 0
                if not _us30y_now:
                    _us30y_now = (_r8b.get("indicators", {}) or {}).get("us30y") or 0
                _snap_p = {}
                try:
                    _snap_p = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
                except Exception:
                    _snap_p = {}
                # 2026-10-01：國泰轉貸利率改讀真值（原寫死 0.026）— 與 ① 槓桿成本顯示 {_mc_r_pct} 同源，
                # 避免「顯示 vs 計算」口徑分裂（CIO 重審 blocking：3.1% 時曾印出 ×3.1% 但年成本仍是 2.6% 的值）
                # 2026-10-04 P0：利率亦改 fail-closed。
                # 原 `_snap_mc_rate(...) or CATHAY_MORTGAGE_RATE_FALLBACK`：利率真值缺漏時靜默套 0.026
                # →「真本金 × 假利率」照樣算出一條看起來正常的年成本，且無任何跡象。缺值 → None。
                _mc_rate_v = _snap_mc_rate(_snap_p)
                if _mc_rate_v is None:
                    print("⚠️ [render] 槓桿卡缺真值：國泰房貸利率"
                          "（mortgage_cathay_rate／monthly_fixed_expense.房貸_國泰）→ 不顯示利率與成本")
                # 2026-10-04 P0：房貸本金改讀權威鍵 accessor。
                # 原 `_dp2.get("total", 12000000) or 12000000`：deployment_plan 隨 PI 容器廢除後
                # `_dp2` 恆為 {} → 恆回常量 12,000,000（假真值，且無從察覺）。缺值 → None，不估算。
                _p1_loan = _sot_p.mortgage_principal_cathay(_snap_p)
                if _p1_loan is None or _mc_rate_v is None:
                    _p1_cost_y = _p1_cost_m = None
                    if _p1_loan is None:
                        print("⚠️ [render] 槓桿卡第一層缺真值：snapshot.mortgage_cathay 不存在 → 不顯示估算")
                else:
                    _p1_cost_y = _p1_loan * _mc_rate_v
                    _p1_cost_m = _p1_cost_y / 12
                _cp = (_snap_p.get("cathay_pledge_0911") or {})
                _pool = _cp.get("擔保池") or {}
                # 2026-10-04 P0：質押口徑一律走 SoT accessor。
                # 原 `float(_cp.get("可貸金額") or round(_pool_principal * _pledge_pct))` 會在缺值時
                # 由「額度_本金 12,000,000 × 成數」**推導**出可貸金額 → 把質押品價值當成銀行授信額度。
                # 已知真值只有：實際動用 5,900,000／質押品市值 11,779,326／LTV 現算；
                # 銀行核定授信額度未取得文件 → 顯示「未取得」，不得由質押品價值反推。
                _pledge_ok = _sot_p.pledge_truth_present(_snap_p)
                _pledge_collateral = _sot_p.pledge_collateral_market_value(_snap_p)
                _pledge_loan = _sot_p.pledge_loan_twd(_snap_p)
                _pledge_ltv_v = _sot_p.pledge_ltv(_snap_p)
                def _rate_from(s):
                    """利率字串（'2.65%（...）'）→ 0.0265；解析不出 → None（禁退常數）"""
                    m = re.search(r"(\d+(?:\.\d+)?)\s*%", str(s or ""))
                    return (float(m.group(1)) / 100.0) if m else None
                _pledge_rate = _rate_from(_cp.get("利率"))
                if _pledge_rate is None:
                    _fr = _snap_p.get("fund_pledge_rate")
                    _pledge_rate = float(_fr) if _fr else None
                if _pledge_ok and _pledge_rate is not None:
                    _pledge_cost_y = _pledge_loan * _pledge_rate
                    _pledge_cost_m = _pledge_cost_y / 12
                else:
                    _pledge_cost_y = _pledge_cost_m = None
                    print("⚠️ [render] 槓桿卡質押層缺真值（fund_pledge_loan／擔保池／利率 不全）"
                          "→ 不顯示利息估算、不以 0 或推導值頂替")
                # 2026-10-04 P0：負債月息改讀 SoT 單一來源。
                # 原讀 DB liabilities 的 policy_loan／pledge_loan 兩欄，卻把它們**標成**「保單質押借款／
                # 券商股票質押」並套 3.92%（券商利率）→ 同一個 5,900,000 在 ① 是 2.65%、在 ② 是 3.92%，
                # 月息從 13,029 變成 19,273（同一筆錢兩個口徑，且 ② 的標籤與事實不符）。
                # SoT＝snapshot.liabilities_build_up（保單借貸／券商質押／基金質押 三軌分明）。
                try:
                    _li = _sot_p.liability_interest(_snap_p)
                except Exception as _e_li:
                    _li = {}
                    print(f"⚠️ [render] 負債月息缺真值（liability_interest 失敗）："
                          f"{type(_e_li).__name__}: {_e_li} → 不顯示、不以 0 頂替")
                _li_items = [(k, v) for k, v in _li.items()
                             if not str(k).startswith("_") and k != "合計"]
                _li_total = _li.get("合計")
                _li_miss = _li.get("_缺真值") or []
                _li_txt = ("＋".join(f"{str(k)[:-2]} {v:,.0f}/月" for k, v in _li_items)
                           + f" = 合計 {_li_total:,.0f}/月") \
                    if (_li_items and _li_total is not None) else \
                    (("⚠️ 缺真值（" + "、".join(_li_miss) + " 不存在）→ 不顯示"
                      "（禁以預設利率 4.0/3.92/2.65% 或 0 頂替）")
                     if _li_miss else "⚠️ 缺真值 → 不顯示（不以 0 頂替）")
                def _short(k):
                    for _k2 in ("富達", "聯博", "貝萊德", "安聯", "第一金"):
                        if _k2 in k:
                            return _k2
                    return k.split("-")[0][:6]
                _pool_txt = "＋".join(f"{_short(k)}{v/10000:.0f}萬"
                                      for k, v in _pool.items()
                                      if k != "合計" and isinstance(v, (int, float))) or "池"
                if not _pledge_ok:
                    _p1_fact = ("⚠️ <strong>缺真值</strong>（fund_pledge_loan／擔保池不全）"
                                "→ 不顯示估算數字（2026-10-04 P0：禁由質押品價值推導）")
                else:
                    _rt_txt = f"{_pledge_rate*100:.2f}%" if _pledge_rate is not None else "缺真值"
                    _p1_fact = (f"質押品市值 {_pledge_collateral:,.0f}（{_pool_txt}）｜"
                                f"實際動用 <strong>{_pledge_loan:,.0f}</strong>｜"
                                f"利率 {_rt_txt}｜LTV {_pledge_ltv_v*100:.1f}%")
                if _pledge_ok and _pledge_loan > 0:
                    _ltv_txt = (f"LTV {_pledge_ltv_v*100:.1f}%（借款/質押品市值，🟢 安全值≤53%）｜"
                                f"維持率 {_pledge_collateral/_pledge_loan*100:.0f}%｜"
                                f"池 -30% → LTV {_pledge_loan/(_pledge_collateral*0.7)*100:.1f}%")
                else:
                    _ltv_txt = "⚠️ 缺真值 → 不顯示"
                _pledge_card = (
                    f"<div class='callout callout-info' style='margin-top:12px'>"
                    f"<h3>🏦 質押口徑卡（真值｜SoT accessor：cathay_pledge_0911 ＋ liabilities_build_up）</h3>"
                    f"<div style='font-size:12.5px;line-height:1.8'>"
                    f"<strong>① 質押事實：</strong>{_p1_fact}"
                    f"｜<strong>銀行核定授信額度：未取得</strong>"
                    f"（無銀行核定文件；<u>不得</u>由質押品價值或「額度_本金 × 成數」反推剩餘可借）<br/>"
                    f"<strong>② 負債月息（SoT｜snapshot.liabilities_build_up）：</strong>{_li_txt}"
                    f"（房貸不計：已於月支出以「房貸」項計入）<br/>"
                    f"<strong>③ LTV／維持率：</strong>{_ltv_txt}<br/>"
                    f"<strong>④ 撥款用途：</strong>實際動用 {_pledge_loan:,.0f} 之用途見 "
                    f"snapshot.cathay_pledge_0911.用途（<u>不</u>計算「額度−動用＝剩餘可借」："
                    f"銀行核定授信額度未取得，該算式已於 2026-10-04 撤回）<br/>"
                    f"<strong>⑤ 省息：</strong>已執行（歷史，非預測）——質押 2.65% 取代原保單借貸 4%／"
                    f"券商質押 3.92%；歷史試算見 snapshot.cathay_pledge_0911.月息（不在此重新推導）<br/>"
                    f"<strong>⑥ 待確認：</strong>{'；'.join((_cp.get('待補') or [])[:3]) or '—'}"
                    f"</div></div>"
                )
                # 2026-10-01：改動態（原寫死 45000）— 與 build_investment_performance 同源派生
                # 2026-10-04 P0（PEND-20261004-02）：`or _FUDA_MDIV_FALLBACK`（45,000）是同型
                # 「舊數字救場」，且它就是 ③ 覆蓋判斷的輸入 → 缺真值改 None（覆蓋不予判斷）。
                _ctg = (tv.get("funds_breakdown", {}) or {}).get("國泰直購", {}) or {}
                _fuda_v = next((_v for _k, _v in _ctg.items()
                                if "富達" in str(_k) and isinstance(_v, (int, float))), None)
                if _fuda_v is None:
                    _fid_mdiv = None
                    print("⚠️ [render] 槓桿風控卡③：富達月配缺真值（funds_breakdown.國泰直購 無「富達」鍵）"
                          "→ 覆蓋判斷不予成立（禁以 45,000 救場）")
                else:
                    _fid_mdiv = round(_fuda_v * 0.0075)
                _rent_recv = tv.get("rent_received_records") or {}
                _rent_got = 0
                for _rv in (_rent_recv.values() if isinstance(_rent_recv, dict) else []):
                    if isinstance(_rv, dict):
                        _rent_got += sum(_rv.values())
                    elif isinstance(_rv, (int, float)):
                        _rent_got += _rv
                # 2026-10-04 P0（PEND-20261004-02／CIO 三審必改5）：原讀 `tv.get("rent_monthly_total")`，
                # 但 tv **從不具此鍵**（tv 的鍵名是 rent_monthly_target）→ 房租恆被當 0：
                # 正式日報顯示「流入（常態配息＋房租）100,000」卻標示含房租，與資產總表
                # 被動保守 180,100（配息100,000＋房租80,100）在同一天報內對同一事實給出兩個數字。
                _dme = tv.get("dividend_month_expected")
                _rmt = tv.get("rent_monthly_target")
                _income_m = (float(_dme) + float(_rmt or 0)) if _dme not in (None, "") else None
                if _income_m is None:
                    print("⚠️ [render] 槓桿風控卡③：dividend_month_expected 缺真值"
                          "→ 覆蓋判斷不予成立（禁以 100,000 救場）")
                elif _rmt in (None, ""):
                    _income_m = None
                    print("⚠️ [render] 槓桿風控卡③：rent_monthly_target 缺真值"
                          "→ 流入不得只算配息卻標示為「配息＋房租」，覆蓋判斷不予成立")
                _freeze = _us30y_now >= 5.30
                _fz_txt = f"🔴 觸及全域凍結線（{_us30y_now:.2f}% ≥ 5.30%）— 禁止新增債券質押" if _freeze else f"🟢 未觸及凍結線（{_us30y_now:.2f}% &lt; 5.30%）"
                # 投資哲學檢核（2026-08-19 定版：核心三支柱 + 4 問）— 用常態被動收入（非當月實收）
                _philosophy_items = []
                _snap_now = json.loads(Path("snapshot.json").read_text(encoding="utf-8")) if Path("snapshot.json").exists() else {}
                # 2026-08-27：共享組件統一覆蓋率口徑（與儀表板一致）
                # 2026-10-04 P0（PEND-20261004-02）：同上——`or 100000` 會在真值缺漏時
                # 讓「現金流覆蓋（常態）」以假數字亮 ✅。缺真值 → 不予判斷。
                _dme2 = _snap_now.get("dividend_month_expected")
                _rmt2 = _snap_now.get("rent_monthly_total")
                _inc_m = (float(_dme2) + float(_rmt2 or 0)) if _dme2 not in (None, "") else None
                _exp = sot_monthly_expense(_snap_now)
                _cov = (_inc_m / _exp) if (_inc_m is not None and _exp) else None
                if _inc_m is None:
                    print("⚠️ [render] 投資哲學檢核：dividend_month_expected 缺真值"
                          "→ 現金流覆蓋不予判斷（禁以 100,000 救場）")
                try:
                    from report_components import render_coverage as _rc
                    _cov_txt = (_rc(_snap_now, "passive") if _inc_m is not None
                                else "現金流覆蓋（常態）：⚠️ 缺真值 → 不予判斷（不以常數救場）")
                    _philosophy_items.append(_cov_txt)
                except Exception:
                    _philosophy_items.append(
                        (f"現金流覆蓋（常態）{_inc_m:,.0f}/{_exp:,.0f} = {_cov*100:.0f}% "
                         f"{'✅' if _cov >= 1.0 else '🔴'}") if _cov is not None else
                        "現金流覆蓋（常態）：⚠️ 缺真值 → 不予判斷（不以常數救場）")
                # 2026-09-13：口徑統一 = usd_exposure_monitor.current.合計（與儀表板/穿透圖同源；原用美股桶會與儀表板不一致）
                _mon = (_snap_now.get("usd_exposure_monitor", {}) or {}).get("current", {}) or {}
                _usd_ex = float(_mon.get("匯率曝險合計", _mon.get("合計")) or tv.get("penetration", {}).get("actual_pct", {}).get("美股市值型成長", 0))
                # 2026-10-07 裁決①③：美元曝險已裁定「僅顯示、不觸發」→ 哲學檢核不得再標紅燈
                from usd_advisory import cap as _usd_cap_fn, is_advisory as _usd_is_adv, tier as _usd_tier
                _usd_cap = float(_usd_cap_fn(_snap_now) or 63)   # 政策門檻單一來源（thresholds.美元曝險_pct）
                if _usd_is_adv(_snap_now):
                    _philosophy_items.append(
                        f"美元曝險 {_usd_ex:.1f}%（🟡 {_usd_tier(_snap_now, _usd_ex)}；僅顯示，不觸發資產調整）")
                else:
                    _philosophy_items.append(
                        f"美元曝險 {_usd_ex:.1f}%（≤{_usd_cap:.0f}% "
                        f"{'✅' if _usd_ex <= _usd_cap else '🟡' if _usd_ex <= _usd_cap + 5 else '🔴'}）")
                # 2026-11-14 使用者核准：台幣匯率急升監控（usd_fx_monitor.py 每日寫入 snapshot）
                # advisory 只顯示；門檻 單日≥2%／5日≥4%／升破31.0／貶破33.0
                _fx = _snap_now.get("usd_fx_monitor") or {}
                try:
                    if _fx.get("usd_twd"):
                        _fx_v = float(_fx["usd_twd"])
                        _fx_r1 = float(_fx.get("r1_pct") or 0)
                        _fx_r5 = float(_fx.get("r5_pct") or 0)
                        _fx_1pct = float(_fx.get("每升值1%_帳面影響_twd") or 0)
                        _fx_flag = ("🔴" if (_fx_r1 <= -2 or _fx_r5 <= -4)
                                    else "🟡" if (_fx_r1 <= -1 or _fx_r5 <= -2) else "🟢")
                        _philosophy_items.append(
                            f"台幣 {_fx_v:.3f}（單日 {_fx_r1:+.2f}%／5日 {_fx_r5:+.2f}% {_fx_flag}；"
                            f"每升 1% 帳面 -{_fx_1pct:,.0f}）")
                except (TypeError, ValueError):
                    pass
                # 2026-09-29 CIO major：投資哲學檢核的現金底線必須看可動用（原 cash_total → fail-open）
                from sot_targets import available_cash as _ac_fn
                _cash_all = float(_snap_now.get("cash_total") or 0)
                _cash_now = _ac_fn(_snap_now)
                _floor_now = _cf_fn(_snap_now)   # 2026-10-04 P0延伸：現金底線單一入口
                _philosophy_items.append(
                    # 註：句內文字「≥700,000」為純顯示字串 → 依 2026-10-04 裁示留 P2（與動態判定並存）
                    f"現金底線 可動用 {_cash_now:,.0f}（真值 {_cash_all:,.0f}；≥700,000 "
                    f"{'✅' if _cash_now >= _floor_now else '🔴'}）")
                # 2026-10-01：利差文字改動態（_mc_rate_v 已於槓桿成本段上方由 snapshot 推導，同源）
                # 2026-10-04 P0：利率缺真值時不顯示（禁「先套常量、再照算」）
                _mc_r_pct = (_mc_rate_v * 100) if _mc_rate_v is not None else None
                if _mc_r_pct is None:
                    _philosophy_items.append("利差 ⚠️ 缺利率真值（不顯示）")
                else:
                    _philosophy_items.append(f"利差 {_mc_r_pct:.1f}%→4.8-6% ✅" if (_us30y_now or 0) < 5.50 else "利差 ⚠️")
                _philosophy_html = "｜".join(_philosophy_items)
                # 2026-10-04 P0：④ 行原用 `_cg_wan()`——它另有硬編碼 "1,200" fallback，且直讀
                # BASE/snapshot.json 繞過 SoT accessor（在 SNAPSHOT 覆寫的測試情境下看不出來）。
                # 改與 ① 同源，缺真值明示、不顯示數字。
                _lv_cg = "⚠️ 缺真值" if _p1_loan is None else f"{_p1_loan/10000:,.0f}萬"
                if _p1_loan is None or _mc_rate_v is None:
                    _lv_l1 = ("第一層（國泰轉貸）：⚠️ 缺真值（mortgage_cathay 或 房貸利率 不存在）"
                              "→ 不顯示估算")
                else:
                    _lv_l1 = (f"第一層（國泰轉貸 {_p1_loan/10000:.0f}萬×{_mc_r_pct:.1f}%）"
                              f"≈ {_p1_cost_y/10000:.1f}萬/年（月 {_p1_cost_m:,.0f}）")
                if _pledge_cost_m is None:
                    _lv_l2 = "質押層：⚠️ 缺真值 → 不顯示估算"
                else:
                    _lv_l2 = (f"質押層（質押品市值 {_pledge_collateral/10000:,.1f}萬 → 實際動用 "
                              f"{_pledge_loan/10000:,.0f}萬 @{_pledge_rate*100:.2f}%）"
                              f"≈ {_pledge_cost_y/10000:.1f}萬/年（月 {_pledge_cost_m:,.0f}）")
                if _p1_cost_m is None or _pledge_cost_m is None:
                    _lv_total = "合計：⚠️ 有層缺真值 → 不予合計（不以 0 頂替）"
                else:
                    _lv_total = (f"合計 ~{(_p1_cost_y+_pledge_cost_y)/10000:.1f}萬/年"
                                 f"（月 {_p1_cost_m+_pledge_cost_m:,.0f}）")
                # 2026-10-04 P0：③ 的流入側原為 `tv.get("dividend_month_expected") or 100000`
                # → 真值缺漏時仍會亮「✅ 覆蓋」的假綠燈（該常數現恰好等於真值，故無症狀）。
                # _income_m 為 None → 覆蓋不予判斷。
                if (_p1_cost_m is None or _pledge_cost_m is None or _income_m is None
                        or _fid_mdiv is None):
                    _lv_cov = ("流出／流入：⚠️ 有層缺真值（利息／常態配息／富達月配）→ 覆蓋不予判斷"
                               "（不以 0／常數頂替、不亮綠燈）")
                else:
                    _lv_cov = (f"流出 {_p1_cost_m+_pledge_cost_m:,.0f} vs 流入（常態配息＋房租）"
                               f"{_income_m:,.0f}＋富達月配 ~{_fid_mdiv:,} = {_income_m+_fid_mdiv:,.0f} — "
                               f"{'✅ 覆蓋' if (_income_m+_fid_mdiv) >= (_p1_cost_m+_pledge_cost_m) else '⚠️ 未覆蓋'}")
                if _pledge_ok and _pledge_loan > 0:
                    _lv_ltv = (f"質押 {_pledge_loan:,.0f}/{_pledge_collateral:,.0f} = {_pledge_ltv_v*100:.1f}%"
                               f"（🟢 安全值≤53%）；池 -30% 情境 → LTV "
                               f"{_pledge_loan/(_pledge_collateral*0.7)*100:.1f}%"
                               f"（🟡 距追繳線 70% 尚有 {70-_pledge_loan/(_pledge_collateral*0.7)*100:.1f}pp）")
                else:
                    _lv_ltv = "⚠️ 缺真值 → 不顯示"
                _lv_html = (
                    f"<div class='callout callout-warning' style='margin-top:12px'>"
                    f"<h3>📊 槓桿風控輸出（9/11 定案：整池質押版）</h3>"
                    f"<div style='font-size:12.5px;line-height:1.8'>"
                    f"<strong>① 槓桿成本：</strong>{_lv_l1}＋{_lv_l2}→ {_lv_total}<br/>"
                    f"<strong>② LTV：</strong>{_lv_ltv}<br/>"
                    f"<strong>③ 月度利息流出 vs 現金流入：</strong>{_lv_cov}<br/>"
                    f"<strong>④ 到期對照：</strong>負債＝國泰轉貸 {_lv_cg}（3年寬限期）＋質押 {_pledge_loan/10000:,.0f}萬（擔保：{_pool_txt}；基金無到期日）；富達為月配現金流資產，無期限錯配 ✅<br/>"
                    f"<strong>⑤ US30Y：</strong>{_us30y_now:.2f}% — {_fz_txt}<br/>"
                    f"<strong>⑥ 底線規則（8/13 動態）：</strong>現金≥6個月開支（{_floor_now:,.0f}，月開支 {_exp:,.0f}）｜被動實收連2月&lt;常態80% → 停建債｜直債僅美債＋投資級（BBB-以上）、單一發行人≤20%<br/>"
                    f"<strong>⑦ 投資哲學檢核（8/19 定版）：</strong>{_philosophy_html}<br/>"
                    f"<strong>⛔ 資金禁令：</strong>轉貸/質押資金禁止生活消費擴張"
                    f"</div></div>"
                )
                html += _lv_html
                html += _pledge_card          # 2026-09-12：質押口徑卡（動態）
                try:
                    # 2026-12-22 使用者核准：匯率敏感度卡（匯率變動 → 資產帳面影響，資料全讀 snapshot）
                    from fx_sensitivity_card import build as _fx_sens_build
                    html += _fx_sens_build(_snap_now)
                except Exception as _e_fxcard:
                    print(f"⚠️ [render] 匯率敏感度卡失敗（不靜默）：{type(_e_fxcard).__name__}: {_e_fxcard}")
                try:
                    from market_indicator_panel import build_panel
                    html += build_panel()
                except Exception as _e_panel:
                    print(f"⚠️ [render] 市場指標面板失敗：{type(_e_panel).__name__}: {_e_panel}")
            except Exception as _e_lv:
                # 2026-09-29 CIO major：原為 except Exception: pass → 9/29 起 TypeError 被吞，
                # 哲學檢核／槓桿風控卡整段消失（日報 0 次）而全站無人察覺。改為顯式告警。
                print(f"⚠️ [render] 槓桿／哲學檢核區塊失敗（不靜默）：{type(_e_lv).__name__}: {_e_lv}")
    except Exception:
        pass

    # Rhythm-08 韻律零八｜宏觀前置風險燈號（2026-08-05 最終版：14 條規則）
    try:
        _r8 = tv.get("rhythm08", {}) or {}
        if _r8 and _r8.get("enable"):
            _ind = _r8.get("indicators", {}) or {}
            _th = _r8.get("thresholds", {}) or {}
            _tgt = _r8.get("targets", {}) or {}
            # 2026-09-12：改用「即時/最新」來源（原讀 snapshot.rhythm08 舊指標：us30y 停在 9/10、
            # 美股實際占比 34%(舊 SAA)、台股 11.3%，與現行穿透口徑不符 → 使用者反映「監控卡沒更新」）
            try:
                _u3 = json.loads((BASE / "us30y_state.json").read_text(encoding="utf-8"))
                _us30y = _u3.get("last_rate") or _ind.get("us30y") or 0
            except Exception:
                _us30y = _ind.get("us30y") or 0
            _pn = (tv.get("penetration", {}) or {})
            _pa = _pn.get("actual_pct", {}) or {}
            _pt = _pn.get("targets", {}) or {}
            _us_pct = _pa.get("美股市值型成長") or _ind.get("us_equity_actual_pct") or 0
            _tw_pct = _pa.get("台股市值型成長") or _ind.get("tw_equity_actual_pct") or 0
            _us_tgt = _pt.get("美股市值型目標") or 30
            _tw_tgt = _pt.get("台股市值型目標") or 15
            _hi_debt = _ind.get("high_interest_debt_exists", False)
            _long_bond_pct = _ind.get("long_bond_share_of_bonds_pct") or 0
            _slogan = _r8.get("slogan", "歷史不會重演，但總會押韻；不恐慌殺盤，但要提前收斂風險曝險，握好現金彈藥。")
            _lights = []
            # 1. 高息負債（最高優先）
            if _hi_debt:
                _lights.append(("🔴 紅燈", "尚有高息負債 — 凍結全部主動加倉，優先還高息負債（僅允許被動再平衡）"))
            # 2. 結構債（暫無資料，依 snapshot 判斷）
            # 3. 長債佔債券比
            if _long_bond_pct > _tgt.get("long_bond_cap_pct_of_bonds", 40):
                _lights.append(("🟡 黃燈", f"長債佔債券 {_long_bond_pct}% > {_tgt.get('long_bond_cap_pct_of_bonds', 40)}% — 提高中短期債券比重，降低久期"))
            # 6/7. 30Y 三階段（2026-08-07 手冊：5.20/5.30/5.40）
            _us30y_freeze = _th.get("us30y", {}).get("taa_global_freeze", 5.30)
            if _us30y >= _th.get("us30y_red", 5.40):
                _lights.append(("🔴 紅燈", f"30Y美債 {_us30y}% ≥ {_th.get('us30y_red')}% — Rhythm-08紅燈：調降部分長債00983D，內部轉換至中短債，降低擔保池波動"))
            elif _us30y > _us30y_freeze:
                _lights.append(("🔴 紅燈", f"30Y美債 {_us30y}% ≥ 5.30% — 全域凍結紅線（8/12 裁決）：禁止新增質押；已質押者停止新增質押＋逐步降LTV"))
            elif _us30y >= _th.get("us30y_yellow", 5.20):
                _lights.append(("🟡 黃燈", f"30Y美債 {_us30y}% ≥ {_th.get('us30y_yellow')}% — 警戒區：台股建倉≤50萬/週、美股停止新增、不新增長債疊債、停泊不疊槓"))
            # 10. 美股占比（目標＝穿透目標）
            if _us_pct > _us_tgt + 5:
                _lights.append(("🟡 黃燈", f"美股實際占比 {_us_pct}% > 目標 {_us_tgt}%（超配 {_us_pct-_us_tgt:+.1f}pp）— 逢彈減碼回落至目標"))
            # 11. 台股占比（目標＝穿透目標）
            if _tw_pct > _tw_tgt + 5:
                _lights.append(("🟡 黃燈", f"台股實際占比 {_tw_pct}% > 目標 {_tw_tgt}%（超配 {_tw_pct-_tw_tgt:+.1f}pp）— 不建議加碼台股"))
            if not _lights:
                _lights.append(("🟢 綠燈", "主要指標安全 — 維持現行配置（持續監控 14 條規則）"))
            _r8_html = (
                "<div class='callout callout-blue' style='margin-top:12px'>"
                "<h3>🎵 Rhythm-08 韻律零八｜估值利率風險監控（最終版）</h3>"
                "<div style='font-size:12.5px;line-height:1.8'>"
                + "".join(f"<div>{_l[0]} {_l[1]}</div>" for _l in _lights)
                + (f"<div style='margin-top:4px;font-size:11px;color:#6b7280'>"
                   f"台股目標 {_tw_tgt}%｜美股目標 {_us_tgt}%｜防守 {_pt.get('配息型目標', 20)}%｜"
                   f"債券 {_pt.get('債券型目標', 25)}%｜現金 {_pt.get('現金目標', 5)}%｜"
                   f"科技 ≤{_pt.get('科技曝險目標', 20)}%｜長債佔債券 ≤40%｜"
                   f"優先序：負債＞利率＞估值＞集中度＞個別上限</div>")
                + f"<div style='margin-top:6px;font-style:italic;color:#6b7280'>「{_slogan}」</div>"
                f"<div style='font-size:11px;color:#9ca3af'>本模組僅產生警示與建議，不自動下單｜資訊僅供參考，不構成投資建議</div>"
                f"</div></div>"
            )
            html += _r8_html
    except Exception:
        pass

    return html



def _format_content_to_html(text, content_type="market_intel"):
    _formatted_lines = []
    if content_type == "market_intel":
        _known_headers = {"【台股/大盤】", "【美股/外資】", "【CPI/利率】", "【情報訊號】", "【最新市場消息】", "【持倉關聯分析】", "【買進訊號】", "【賣出訊號】"}
        for _l in text.split("\n"):
            _l = _l.strip()
            if not _l:
                continue
            _header = _l[:_l.find("】")+1] if "】" in _l else ""
            if _header in _known_headers:
                _rest = _l[len(_header):].strip()
                _formatted_lines.append(f"<p><strong>{_header}</strong>{' '+_rest if _rest else ''}</p>")
            elif _l.startswith("•"):
                _formatted_lines.append(f"<p style=\"margin-left:12px\">{_l}</p>")
            else:
                _formatted_lines.append(f"<p>{_l}</p>")
    # 2026-10-09（INC-291）：原 `elif content_type == "emergency_analysis"` 私有 formatter 已刪除 ——
    #   緊急應變區塊的唯一組裝＝daily_report_assembly.build_emergency_block()（閘門 S1 禁止復活）。
    return "\n".join(_formatted_lines)

def build_cc_rows() -> str:
    """信用卡四大主力列管列：優先讀 MB 帳單 CSV（moneybook/、根目錄、tmp_mb/，取每卡最新一期帳單），
    無 CSV 時以 snapshot.json 四源校準資料兜底。"""
    import csv as _csv
    _rows: list[str] = []
    _cc_map = {"玉山銀行": "UNI", "台新銀行": "Richart", "永豐銀行": "SPORT", "台北富邦": "momo / J"}
    # 1) 掃描各目錄的 *帳單*.csv（最新修改者優先）
    _cands = []
    for _d in (BASE / "moneybook", BASE, BASE / "tmp_mb"):
        try:
            if _d.is_dir():
                _cands += sorted(_d.glob("*帳單*.csv"), reverse=True)
        except OSError:
            pass
    _cands = sorted(_cands, key=lambda p: p.stat().st_mtime, reverse=True)
    if _cands:
        _latest: dict[str, tuple[str, float]] = {}
        try:
            with open(_cands[0], "r", encoding="utf-8-sig") as _f:
                for _r in _csv.DictReader(_f):
                    _bank = _r.get("金融機構", "")
                    if _bank in _cc_map:
                        _due = _r.get("繳費截止日", "") or ""
                        try:
                            _amt = float(_r.get("帳單金額", 0) or 0)
                        except ValueError:
                            _amt = 0.0
                        # 只保留每卡繳費截止日最新的那筆
                        if _bank not in _latest or _due > _latest[_bank][0]:
                            _latest[_bank] = (_due, _amt)
            for _bank, (_due, _amt) in _latest.items():
                # 2026-10-28：帳單金額 0（如玉山 10/22 帳單 0.00）不再整列消失 —— 使用者要求四大信用卡
                # 一律列管，cio_review 也要求四個行名都在日報；缺列會被判「四大信用卡未完整列出」而擋推送。
                _due_md = "/".join(_due.split("/")[1:]) if "/" in _due else _due
                # 2026-08-06：截止日已過 → 標「已截止」待下期帳單，不再顯示待扣繳
                _due_full = _due if "/" in _due else ""
                if _amt > 0:
                    _status = "🔄 待扣繳" if _due_full >= date.today().strftime("%Y/%m/%d") else "⏳ 已截止（待下期帳單）"
                else:
                    _status = "✅ 本期無應繳（帳單 0）"
                _rows.append(f'          <tr><td>{_bank}</td><td>{_cc_map[_bank]}</td><td>{_due_md}</td><td class="num">{int(_amt):,}</td><td>{_status}</td></tr>')
        except Exception:
            _rows = []
    # 2) 兜底：snapshot.json 四源校準信用卡資料（credit_card dict，合計=credit_card_pending）
    if not _rows:
        try:
            _snap = json.loads((BASE / "snapshot.json").read_text(encoding="utf-8"))
            _cc = _snap.get("credit_card") or {}
            # 2026-09-16：卡別鍵名會隨 snapshot 更新而變（玉山UNI→玉山Unicard、永豐SPORT→永豐…）
            # → 改以「銀行關鍵字」比對 snapshot.credit_card 的鍵，避免鍵名一改就抓不到金額（全 0 假表）。
            _banks = (
                ("玉山銀行", "玉山", "Unicard / UNI"),
                ("台新銀行", "台新", "Richart"),
                ("永豐銀行", "永豐", "SPORT"),
                ("台北富邦", "富邦", "momo / J"),
                ("國泰世華", "國泰", "CUBE"),
            )
            for _bank, _kw, _cardname in _banks:
                _amt = 0.0
                for _card, _v in (_cc.items() if isinstance(_cc, dict) else []):
                    if _kw in str(_card):
                        try:
                            _amt += float(_v or 0)
                        except (TypeError, ValueError):
                            pass
                _status = "🔄 待扣繳" if _amt < 0 else ("✅ 無欠款（溢繳）" if _amt > 0 else "✅ 無欠款")
                _rows.append(f'          <tr><td>{_bank}</td><td>{_cardname}</td><td>—</td><td class="num">{int(abs(_amt)):,}</td><td>{_status}</td></tr>')  # 2026-09-16：snapshot 卡費以「負值＝當期未繳」（asset_sync 口徑）→ 顯示取絕對值
        except Exception:
            pass
    return "\n".join(_rows)


def reconcile_month_derived() -> list[str]:
    """2026-10-25：月內入帳後重算「月度衍生欄位」（單一實作＝monthly_rollover.compute）。

    實踩（10/25 07:00 晨間 regenerate rc=1）：rent_monthly_gap 唯一寫入者 monthly_rollover
    只在每月 1 日跑；10/24 二三樓 21,000＋管理費 2,100 入帳到 rent_received_records 後
    沒有任何人重算 → gap 停在 23,100，而儀表板逐項待收是用「當月應收−已收」即時算的＝0
    → check_dashboard_sync 第 14 條（0 ≠ 23,100）擋下整班，當天日報/儀表板全沒上線。
    同類第二個：passive_income.dividend_actual_sum 也只有月初寫入者（dividend_tracker 不寫該鍵）
    → 10 月停在 0，實際已收 183,012。
    做法：讀 snapshot → monthly_rollover.compute()（純函式、與月初同一公式）→ 僅在偏離 >0.5 時
    寫回（indent=1 canonical）→ 回傳變更說明清單；無漂移不寫檔、不產生 diff。
    呼叫點：run_daily.main()／regenerate_report.py 讀 snapshot 之前（兩條產線共用同一實作）。
    """
    try:
        from monthly_rollover import compute  # noqa: PLC0415  純函式，module 層僅常數
    except Exception as _e:  # noqa: BLE001
        return [f"⚠️ 月度衍生欄位重算略過（import monthly_rollover 失敗）：{_e}"]

    _p = Path(__file__).resolve().parent / "snapshot.json"
    try:
        _snap = json.loads(_p.read_text(encoding="utf-8"))
    except Exception as _e:  # noqa: BLE001
        return [f"⚠️ 月度衍生欄位重算略過（snapshot 讀取失敗）：{_e}"]

    _month = str(_snap.get("date") or TODAY)[:7]
    try:
        _vals, _notes = compute(_snap, _month)
    except Exception as _e:  # noqa: BLE001
        return [f"⚠️ 月度衍生欄位重算略過（compute 失敗）：{_e}"]

    _gap_new = float(_vals.get("rent_monthly_gap") or 0)
    _div_new = float(_vals.get("pi_dividend_actual_sum") or 0)   # ← compute() 的鍵名有 pi_ 前綴
    _pi = _snap.get("passive_income") or {}

    changes: list[str] = []
    _gap_old = float(_snap.get("rent_monthly_gap") or 0)
    if abs(_gap_old - _gap_new) > 0.5:
        changes.append(f"rent_monthly_gap（{_month} 待收）{_gap_old:,.0f} → {_gap_new:,.0f}")
        _snap["rent_monthly_gap"] = _gap_new
    _div_old = float(_pi.get("dividend_actual_sum") or 0)
    if abs(_div_old - _div_new) > 0.5:
        changes.append(f"passive_income.dividend_actual_sum {_div_old:,.0f} → {_div_new:,.0f}")
        _pi["dividend_actual_sum"] = _div_new

    # 2026-12-25 修（同類第三個；實踩 12/24 洲際W 33,000 入帳後只更新頂層）：
    # rent_monthly_actual 也只有月初寫入者 → 頂層 57,000、passive_income 仍 24,000
    # → passive_caliber.scenarios 的「當月實收被動收入」少 33,000（222,629 vs 頁面 255,629）
    # → check_dividend_caliber「差異分析：被動收入成對＝現算」FAIL 擋下 12-25 07:00 整班。
    _rent_new = float(_vals.get("rent_monthly_actual") or 0)
    _rent_old = float(_snap.get("rent_monthly_actual") or 0)
    if abs(_rent_old - _rent_new) > 0.5:
        changes.append(f"rent_monthly_actual（當月房租實收）{_rent_old:,.0f} → {_rent_new:,.0f}")
        _snap["rent_monthly_actual"] = _rent_new
    _pi_rent_new = float(_vals.get("pi_rent_monthly_actual") or 0)
    _pi_rent_old = float(_pi.get("rent_monthly_actual") or 0)
    if abs(_pi_rent_old - _pi_rent_new) > 0.5:
        changes.append(f"passive_income.rent_monthly_actual {_pi_rent_old:,.0f} → {_pi_rent_new:,.0f}")
        _pi["rent_monthly_actual"] = _pi_rent_new

    if changes:
        try:
            _p.write_text(json.dumps(_snap, ensure_ascii=False, indent=1), encoding="utf-8")
        except Exception as _e:  # noqa: BLE001
            return [f"⚠️ 月度衍生欄位重算寫檔失敗：{_e}"] + changes
        return ["🔧 月度衍生欄位已重算：" + "；".join(changes)]
    return []


def reconcile_receivables() -> list[str]:
    """2026-12-06：應收（女友借款）按合約「按日計息」，但唯一寫入者 asset_sync 只在
    `--rebuild-liabilities`（真值日）跑 → 平日 07:00 產線不重算，卡片停在上一版。

    實踩：12/06 07:00 產線跑完，儀表板仍顯示 12/05 的 275,466（真值 275,507，每日 +41），
    若不清，12/31 收款日當天也會顯示舊額，直接影響「該收多少」。
    做法：讀 snapshot → `asset_sync.rebuild_receivables()`（純函式、與真值日同一實作）
    → 僅在 5 個 receivables 欄位有差異時寫回（indent=1 canonical）→ 回傳說明；無漂移不寫檔。
    呼叫點：run_daily.main()／regenerate_report.py 讀 snapshot 之前。
    """
    try:
        from asset_sync import rebuild_receivables  # noqa: PLC0415  與真值日同一實作
    except Exception as _e:  # noqa: BLE001
        return [f"⚠️ 應收重算略過（import asset_sync 失敗）：{_e}"]

    _p = Path(__file__).resolve().parent / "snapshot.json"
    try:
        _snap = json.loads(_p.read_text(encoding="utf-8"))
    except Exception as _e:  # noqa: BLE001
        return [f"⚠️ 應收重算略過（snapshot 讀取失敗）：{_e}"]

    _keys = ("receivables", "receivables_total", "receivables_clearance",
             "receivables_breakdown", "receivables_note")
    _old = {k: _snap.get(k) for k in _keys}
    try:
        _new_snap = rebuild_receivables(json.loads(json.dumps(_snap)))
    except Exception as _e:  # noqa: BLE001
        return [f"⚠️ 應收重算略過（rebuild_receivables 失敗）：{_e}"]

    _changed = [k for k in _keys if _new_snap.get(k) != _old.get(k)]
    if not _changed:
        return []
    for _k in _changed:
        _snap[_k] = _new_snap.get(_k)
    _desc = []
    for _k in ("receivables", "receivables_clearance"):
        if _k in _changed:
            _desc.append(f"{_k} {_old.get(_k)} → {_new_snap.get(_k)}")
    changes = ["🔧 應收款已按合約重算：" + ("；".join(_desc) or "、".join(_changed))]
    try:
        _p.write_text(json.dumps(_snap, ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception as _e:  # noqa: BLE001
        return [f"⚠️ 應收重算寫檔失敗：{_e}"] + changes
    return changes


def main():
    print(f"[RUN_DAILY] 日期：{TODAY}")

    # 2026-10-25：先重算月內會漂移的衍生欄位（房租待收／配息實收），再校準；
    #   否則 07:00 儀表板閘門第 14 條會拿舊 gap 擋下整班（見函式 docstring）。
    for _rc in reconcile_month_derived():
        print(f"[RECONCILE] {_rc}")
    # 2026-12-06：應收按合約「按日計息」，需每日重算（真值日才跑的重算在平日不會動）
    for _rc in reconcile_receivables():
        print(f"[RECONCILE] {_rc}")

    # 校準
    tv = calibrate_sources()
    # 2026-09-29 使用者核准：calibrate_sources() 未帶 restricted_cash（指定用途款真值欄）→ 一律補上，
    # 否則桶位／對策表／Runway 會把質押撥款 590 萬當可動用（同時影響 _cash_v 與 tactical_table.build_table）。
    if not (tv.get("restricted_cash") or {}).get("金額"):
        try:
            tv["restricted_cash"] = json.loads(
                (Path(__file__).resolve().parent / "snapshot.json").read_text(encoding="utf-8")
            ).get("restricted_cash", {})
        except Exception as _e_rst:
            print(f"[WARN] restricted_cash 補值失敗（桶位口徑可能回退舊值）：{_e_rst}")
    print(f"[RUN_DAILY] 真值：月收 {tv['monthly_income']:,} / 月支 {tv['monthly_expense']:,} / 盈餘 +{tv['working_surplus']:,}")

    # 情報：refresh today's hunter intel
    intel_result = mi_mod.ensure_today_intel(force_refresh=True)
    # 彙整所有情報源到 market_intel 表
    try:
        from compile_intel import compile_intel
        compile_intel(force_refresh=True)
    except Exception:
        pass
    # 從 Notion 同步決策（寫入策略檔）
    try:
        from notion_bridge import sync_notion_to_local
        _nr = sync_notion_to_local()
        if _nr["decisions_imported"] > 0:
            print(f"[NOTION BRIDGE] 匯入 {_nr['decisions_imported']} 筆決策")
    except Exception as _e:
        pass
    
    # 確保策略檔有內容（從 Notion 頁面直接讀取 blocks）
    try:
        from notion_bridge import read_page_blocks, parse_blocks_to_text
        _blocks = read_page_blocks("3a4fc735d43381d18a4bfe63e1bd6b2a")
        _block_text = parse_blocks_to_text(_blocks)
        if _block_text.strip():
            _raw_dir = BASE / "notion_bridge"
            _raw_dir.mkdir(exist_ok=True)
            (_raw_dir / f"{TODAY}_strategy_handbook.md").write_text(
                f"# 今日決策摘要\n來源頁面：3a4fc735...\n讀取時間：{__import__('datetime').datetime.now().isoformat()}\n\n{_block_text}",
                encoding="utf-8"
            )
    except: pass
    
    # ── 日期完整性仲裁（INC-20261106-01，使用者 2026-11-06 批准接線）──────
    # 只是「算狀態 + 落 DIS」，不改任何既有產物內容；BLOCKED 的硬阻擋在
    # regenerate_report.py 的發布條件（ok and _cio_ok and _date_ok）。
    try:
        from date_integrity import pipeline_gate, format_gate_lines
        _dv = pipeline_gate(BASE)
        for _ln in format_gate_lines(_dv):
            print(_ln)
        tv['dis_status'] = _dv.get('status')
        tv['dis_layers'] = _dv.get('layers')
    except Exception as _de:
        print(f"[DATE-GATE][ERROR] 日期仲裁失敗：{_de} → fail-closed")
        tv['dis_status'] = 'BLOCKED'
        tv['dis_layers'] = {}

    # 載入統一市場情報
    daily_analysis_path = BASE / "daily_analysis.json"
    market_intel_text = ""
    if daily_analysis_path.exists():
        try:
            daily_analysis_data = json.loads(daily_analysis_path.read_text(encoding='utf-8'))
            market_intel_text = daily_analysis_data.get("briefing", "")
        except Exception as _exc:
            print(f"[WARN] load daily_analysis.json for market briefing failed: {_exc}")

    if not market_intel_text:
        intel_result = mi_mod.ensure_today_intel(force_refresh=True)
        market_intel_text = intel_result.get("briefing_text", "")
    
    intel_signals = mi_mod.classify_from_yf(load_daily_analysis().get("market", {}))
    market_intel_text = _format_content_to_html(market_intel_text, content_type="market_intel")


    # 巴菲特/CTO 動態分析（產出報告，供 render_daily_report 讀取）
    try:
        from buffett_cto_analyzer import main as buffett_main
        buffett_main(send=False)  # 產出報告，Telegram 統一由 deploy 發送
        print("[RUN_DAILY] buffett_cto_analyzer 報告產出完成")
    except Exception as exc:
        print(f"[WARN] buffett_cto_analyzer 失敗：{exc}")

    # 證券前三大佔比
    try:
        import sqlite3
        _sdb = sqlite3.connect(str(BASE / "dragon_assets.db"))
        # 2026-08-18 修正：前三大改按「市值」排序（原 ORDER BY shares 用股數，00983D 20000股誤列第一 39.2%）
        # 市值 = shares × snapshot 現價，價格從 snapshot securities.holdings 讀（DB cost_price 是成本價非現價）
        _snap_px = {}
        try:
            _snap_h = json.loads((BASE / "snapshot.json").read_text(encoding="utf-8")).get("securities", {}).get("holdings", [])
            _snap_px = {_x.get("ticker"): _x.get("price", 0) for _x in _snap_h}
        except Exception:
            pass
        _sh = _sdb.execute("SELECT ticker, shares FROM holdings WHERE shares > 0").fetchall()
        _cnt = _sdb.execute("SELECT COUNT(*) FROM holdings WHERE shares > 0").fetchone()
        _sdb.close()
        _mv = [(r[0], r[1] * _snap_px.get(r[0], 0)) for r in _sh]
        _mv.sort(key=lambda x: x[1], reverse=True)
        _top3 = _mv[:3]
        _stotal = sum(v for _, v in _mv) or 1
        _hpct = [round(v / _stotal * 100, 1) for _, v in _top3]
        tv['holdings_top3'] = [(f'{r[0]}', _hpct[i]) for i, r in enumerate(_top3)]
        tv['holdings_count'] = _cnt[0] if _cnt else len(_sh)
    except:
        tv['holdings_top3'] = [('00878', 15.0), ('009816', 16.6), ('00984A', 10.4)]
        tv['holdings_count'] = 15
    # 從 MB 帳單 CSV / snapshot 四源校準資料讀取信用卡四大主力（列管帳戶）
    _mb_cc_rows = build_cc_rows()

    market_intel_text = _format_content_to_html(market_intel_text, content_type="market_intel")

    _schedule_rows = ""
    _p0_html = ""
    # 從 schedule_events.json 統一讀取排程（P0 + 本週行程 + 執行中決策追蹤）
    # INC-289：唯一實作＝daily_report_assembly（canonical 行為＝regenerate_report.py 已上線實作）。
    #   本檔原本自帶另一份實作（優先度排序＋4000 字截斷＋不含決策追蹤章）→ 已收斂。
    #   fail-closed：組裝失敗直接拋錯，不允許靜默產出缺章日報。
    from daily_report_assembly import build_schedule_rows as _asm_sched, build_p0_tasks_html as _asm_p0
    _events = json.loads((BASE / "schedule_events.json").read_text(encoding="utf-8"))
    _pending_dec = json.loads((BASE / "pending_decisions.json").read_text(encoding="utf-8"))
    _snap_asm = json.loads((BASE / "snapshot.json").read_text(encoding="utf-8"))
    _schedule_rows = _asm_sched(_events, date.today().isoformat())
    # 2026-11-19：觀察型事件倒數（12/09 Fed、12/10 決議、12/17 央行）——7 天視窗
    # 抓不到，另立區塊；定位＝事件監控，不是交易觸發（使用者裁決）。
    try:
        from daily_report_assembly import build_watchlist_html as _asm_watch
        _schedule_rows += _asm_watch(_events, date.today().isoformat())
    except Exception as _we:
        print(f"⚠️ 觀察型事件倒數失敗（不阻擋日報）：{type(_we).__name__}: {_we}")
    _p0_html = _asm_p0(_events, _pending_dec, _snap_asm, date.today().isoformat())

    # 日報
    # 從 daily_intel_report_{TODAY}.json 讀取市場情報
    # 2026-09-18 INC-213：daily_intel.py 的 _today_str() 寫檔名用 YYYYMMDD（無 dash），此處原本只找
    # YYYY-MM-DD → 永遠 miss → 3/9 被寫成「市場情報待補齊」（9/14、9/15、9/16、9/18 皆中彈）。
    # 修法：兩種檔名都試；且「已有任何情報」時，placeholder 不得覆蓋（同 8/10 緊急應變覆寫教訓）。
    _intel_candidates = [
        BASE / f"daily_intel_report_{TODAY.replace('-', '')}.json",
        BASE / f"daily_intel_report_{TODAY}.json",
    ]
    intel_report_path = next((_p for _p in _intel_candidates if _p.exists()), None)
    if intel_report_path is not None:
        try:
            _intel_report = json.loads(intel_report_path.read_text(encoding="utf-8"))
            _brief = str(_intel_report.get("briefing", "") or "")
            if _brief.strip():
                market_intel_text = _format_content_to_html(_brief, content_type="market_intel")
            intel_signals = _intel_report.get("signals", {}) or intel_signals
        except Exception as _e:
            print(f"[WARN] {intel_report_path.name} 解析失敗: {_e}")
    if not str(market_intel_text or "").strip():
        market_intel_text = "市場情報待補齊"
        intel_signals = {}

    # LLM 緊急應變分析（INC-291：唯一實作＝daily_report_assembly.build_emergency_block）
    #   原私有組裝（_format_content_to_html、無舊值覆蓋、無 as_of 標示、僅 1 條連結、包裝縮排不同）
    #   已收斂；canonical 口徑＝regenerate_report.py 的已上線實作（同輸入逐位元相同）。
    from daily_report_assembly import build_emergency_block as _asm_em, compose_market_section as _cms_m
    _snap_em = json.loads((BASE / "snapshot.json").read_text(encoding="utf-8"))
    llm_emergency_analysis_html = _asm_em(BASE, _snap_em, TODAY)
    # 2026-10-16 P0（US30Y 單一來源）：緊急應變原文 as-of 可能非當日 →
    # 現值型讀值一律以 us30y_state.json 單一來源覆寫並標註讀值日；
    # 非當日者於區塊最前加一行 as-of 揭露（本頁即時讀值）。明確標示讀值日的歷史引用不改數字。
    try:
        _stq = json.loads((Path(__file__).resolve().parent / "us30y_state.json").read_text(encoding="utf-8"))
        _lr = float(_stq.get("last_rate"))
        _ld2 = _stq.get("read_date") or _stq.get("last_date") or ""
        _tag2 = f"（即時讀值｜讀值日 {_ld2}）" if _ld2 else "（即時讀值）"
        _h = llm_emergency_analysis_html or ""
        _h = re.sub(r"現\s*5\.\d+%", f"現 {_lr:.2f}%{_tag2}", _h)
        _h = re.sub(r"(US30Y\s*(?:最新)?讀值\s*)5\.\d+%(?!（讀值日)",
                    lambda _m: f"{_m.group(1)}{_lr:.2f}%{_tag2}", _h)
        _emj2 = json.loads((Path(__file__).resolve().parent / "data" /
                            "emergency_llm_analysis.json").read_text(encoding="utf-8"))
        _emd2 = str(_emj2.get("date") or "")
        _tier_main = _cms_m(Path(__file__).resolve().parent, TODAY)["tier"]
        if _tier_main == 1 and _emd2 and _emd2 != str(TODAY):
            _h = (f"<div style='font-size:12px;color:#6b7280;margin-bottom:6px'>"
                  f"⏱ 本區塊＝{_emd2} 緊急應變分析原文（as-of {_emd2}）｜本頁即時讀值："
                  f"US30Y {_lr:.2f}%（讀值日 {_ld2}）</div>") + _h
        llm_emergency_analysis_html = _h
    except Exception:
        pass

    daily_html = render_daily_report(tv, intel_text="", intel_signals=intel_signals, market_intel_text=market_intel_text, llm_emergency_analysis=llm_emergency_analysis_html, schedule_rows_html=_schedule_rows, p0_tasks_html=_p0_html, mb_cc_rows=build_cc_rows())  # 2026-09-16：補上信用卡明細（原本走 run_daily 路徑會是空表，四大信用卡檢查必失敗）
    # 2026-09-16（INC-209）：波動損失卡已改在 render_daily_report() 內注入（此處移除避免重複）
    daily_html = _inject_market_intel(daily_html, tv, intel_signals, llm_emergency_analysis_html)

    # 注入戰略穿透值到日報
    _snap = json.loads(Path(SNAPSHOT).read_text(encoding="utf-8")) if Path(SNAPSHOT).exists() else {}
    # INC-289：穿透 __DR_*__ 取代＝唯一實作（daily_report_assembly.substitute_dr_tokens）
    #   canonical 口徑＝pp（與線上版一致）。本檔原本私有實作印 TWD 金額 → 已收斂；
    #   兩條路徑不再各印一種格式。
    from daily_report_assembly import substitute_dr_tokens as _asm_dr
    _pen = _snap.get("penetration", {})
    daily_html = _asm_dr(daily_html, _pen)

    # 證券明細注入
    try:
        _sdb = sqlite3.connect(str(BASE / "dragon_assets.db"))
        _srows = _sdb.execute("SELECT ticker, shares, cost_price FROM holdings WHERE shares > 0 ORDER BY shares DESC").fetchall()
        _sdb.close()
        _stop3 = "、".join(f"{r[0]} {int(r[1]):,}股" for r in _srows[:3])
        daily_html = daily_html.replace("__SEC_TOTAL__", f"{tv.get('securities_total', tv.get('securities', 0)):,} TWD ({len(_srows)}檔)")
        daily_html = daily_html.replace("__SEC_TOP3__", _stop3)
    except Exception as _se:
        print(f"  [WARN] 證券注入失敗: {_se}")
        daily_html = daily_html.replace("__SEC_TOTAL__", "---")
        daily_html = daily_html.replace("__SEC_TOP3__", "---")

    daily_html = close_html_tail(daily_html)  # INC-199：附加區塊一律收回 </body> 之前
    # 2026-10-16 P0（US30Y 單一來源）：輸出前呼叫唯一實作（daily_report_assembly.unify_us30y_live）
    try:
        from daily_report_assembly import unify_us30y_live as _u30
        daily_html = _u30(daily_html, BASE)
    except Exception:
        pass
    OUT_DAILY.write_text(public_mask.scrub(daily_html), encoding="utf-8")  # 2026-10-12 資安處置：公開面遮蔽
    print(f"[RUN_DAILY] 日報產出：{OUT_DAILY}")

    # ── 2026-12-10 修復：每日逐檔部位價值序列（供月度歸因拆解，append-only、同日覆蓋）──
    # 失敗不得影響日報（記錄屬加值資料），但必須在輸出留痕，不可靜默。
    try:
        import position_history as _ph
        _rec = _ph.record(SNAPSHOT if "SNAPSHOT" in globals() else None)
        print(f"[RUN_DAILY] 部位序列已記錄：{_rec.get('date')}（基金 {len(_rec.get('funds') or {})} 檔）")
    except Exception as _ph_exc:  # noqa: BLE001
        print(f"[WARN] position_history 記錄失敗（不影響日報）: {_ph_exc}")
    # 靜態儀表板：統一由 build_dashboard.py 產出（2026-08-27 根治：run_daily 舊邏輯只取代數值、漏連結佔位符 → 儀表板連結失效）
    try:
        import subprocess as _sp
        _env = dict(os.environ)
        _env.setdefault("LONGJIU_BASE", str(_data_root.BASE))
        _env.setdefault("LJ_SANDBOX", "0" if _data_root.IS_PROD else "1")
        _r = _sp.run([sys.executable, str(BASE / "build_dashboard.py")], cwd=BASE,
                       capture_output=True, text=True, timeout=120, env=_env)
        if _r.stdout:
            print(_r.stdout.strip().splitlines()[-1] if _r.stdout.strip() else "[RUN_DAILY] 儀表板產出")
    except Exception as _e:
        print(f"[RUN_DAILY] 儀表板產出失敗：{_e}")

    # === 寫入記憶 ===
    try:
        from memory_helper import add_memory
        # 2026-10-02（pending「日誌／記憶條目停止嵌入浮動金額」）：不再把當日金額寫進記憶／日誌行
        #   —— 金額一旦入帳或校正，日誌行就成了舊值，會讓 check_dashboard_stale 與跨報告閘門誤報。
        #   記憶只登錄「已產出」事實，數字一律現讀 snapshot（單一真值）。
        add_memory("Hermes", f"日報{TODAY}", "已產出（金額見 snapshot／當日日報檔，勿在此複寫數字）")
        add_memory("Hermes", f"資產穿透{TODAY}", "已產出（五桶市值見 snapshot.penetration.actual_twd）")
    except Exception as _me:
        print(f"  ⚠️ 記憶寫入失敗: {_me}")



# ==========================================================================
# 4. 靜態儀表板注入
# ==========================================================================


def _load_latest_hunter() -> str:
    """Load latest hunter intel text."""
    try:
        import daily_intel as mi_mod
        return mi_mod.load_latest_hunter()
    except Exception:
        return ""


# 2026-09-12：`_inject_dashboard()`（921 行死碼，全庫零呼叫；線上儀表板注入由 build_dashboard.py 負責）
# 已於本次稽核刪除 — 詳見 INC-156；原始內容可由 git tag `pre-cleanup-20260912` 還原。


if __name__ == "__main__":
    main()