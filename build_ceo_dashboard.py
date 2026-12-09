# -*- coding: utf-8 -*-
"""build_ceo_dashboard.py — CEO 深度分析儀表板（2026-08-21 建立）
讀 data/ceo_analysis_{today}.json（CEO cron 產出）+ snapshot.json → 渲染儀表板 HTML
若 JSON 不存在 → 從 snapshot 產生基本版（KPI+穿透），策略段落留待 cron 補
"""
import json, datetime, os, sqlite3, re, glob
from sot_targets import real_estate_value  # 2026-10-04 P0 假真值退路清除（不動產單一入口）

REPO = os.path.dirname(os.path.abspath(__file__))
# 2026-09-13：支援指定日期補產（python build_ceo_dashboard.py 2026-09-11）
import sys as _sys
today = _sys.argv[1] if len(_sys.argv) > 1 else datetime.date.today().strftime("%Y-%m-%d")
s = json.load(open(os.path.join(REPO, "snapshot.json"), encoding="utf-8"))
TA = s["total_assets"]; TL = s["total_liabilities"]; RE = real_estate_value(s)  # 2026-10-04 P0：原 fallback 34,017,063 為假真值
CASH = s["cash_total"]
pen = s["penetration"]["actual_pct"]; twd = s["penetration"]["actual_twd"]
pen_key = {"台股市值型成長": "台股", "美股市值型成長": "美股", "防守型配息": "防守", "債券": "債券", "現金/安全網": "現金"}

# ── 週對照期間動態化（2026-09-04 修正：原寫死「8/14 → 8/21」每週沿用舊對照）──
# dragon_assets.db assets 表每日歷史 → 本週 = 最新交易日，上週 = 距今 7 天內最近交易日
def _load_week_pair():
    db = sqlite3.connect(os.path.join(REPO, "dragon_assets.db"))
    db.row_factory = sqlite3.Row
    rows = db.execute(
        "SELECT date, total_assets, total_liabilities, cash_total, securities, insurance, funds, bonds "
        "FROM assets WHERE date <= ? ORDER BY date DESC LIMIT 14", (today,)
    ).fetchall()
    db.close()
    if not rows:
        return None
    d1 = rows[0]  # 本週基準（最新交易日）
    target = datetime.date.fromisoformat(d1["date"]) - datetime.timedelta(days=7)
    d0 = None
    for r in rows[1:]:
        rd = datetime.date.fromisoformat(r["date"])
        if rd <= target:
            d0 = r
            break
    if d0 is None:  # 歷史不足 7 天 → 退用最早的
        d0 = rows[-1]
    return d0, d1

_wp = _load_week_pair()
if _wp:
    _d0, _d1 = _wp
    _d0d, _d1d = _d0["date"], _d1["date"]
    TA0, TA1 = _d0["total_assets"], _d1["total_assets"]
    TL0, TL1 = _d0["total_liabilities"], _d1["total_liabilities"]
    # 顯示格式 M/D（如 8/28→9/4）
    _f0 = f"{int(_d0d[5:7])}/{int(_d0d[8:10])}"
    _f1 = f"{int(_d1d[5:7])}/{int(_d1d[8:10])}"
    _span = f"{_f0} → {_f1}"
    # KPI 副標動態值
    NW0, NW1 = TA0 + RE - TL0, TA1 + RE - TL1
    _nw_delta = (NW1 - NW0) / 10000  # 萬
    _nw_pct = (NW1 / NW0 - 1) * 100 if NW0 else 0
    _ta_delta = (TA1 - TA0) / 10000
    _tl_delta = (TL1 - TL0) / 10000
    _dr0 = TL0 / (TA0 + RE) * 100
    _dr1 = TL1 / (TA1 + RE) * 100
    kpi1_sub = f"{_f0}→{_f1} 變化 {_nw_delta:+.1f}萬 ({_nw_pct:+.1f}%)"
    kpi2_sub = f"{_f0}→{_f1} 變化 {_ta_delta:+.1f}萬"
    kpi3_sub = f"{_f0}→{_f1} 變化 {_tl_delta:+.1f}萬" if abs(_tl_delta) >= 0.05 else f"{_f0}→{_f1} 持平"
    kpi4_sub = f"{_f0} {_dr0:.1f}% → {_f1} {_dr1:.1f}%"
    chg_title = f"一、本週資產變化摘要（{_span}）"
else:
    kpi1_sub = kpi2_sub = kpi3_sub = kpi4_sub = ""
    chg_title = "一、本週資產變化摘要"

# CEO 分析 JSON（cron 產出；無則用基本）
aj = os.path.join(REPO, "data", f"ceo_analysis_{today}.json")
_an_date, _an_fallback = today, False
if os.path.exists(aj):
    A = json.load(open(aj, encoding="utf-8"))
else:
    # 2026-12-09 血淚：分析由每週五 18:35 的 cron（b65872599f0e）產出，平日必然沒有當日檔，
    #   舊寫法直接吐「本次分析未產出」四塊空卡（使用者：CEO 儀表板請修復）。
    #   改為回溯最近一版分析，並在頁首標明分析基準日；數字區塊仍全部現算。
    A, _an_fallback = None, True
    for _p in reversed(sorted(glob.glob(os.path.join(REPO, "data", "ceo_analysis_*.json")))):
        try:
            A = json.load(open(_p, encoding="utf-8"))
            _an_date = os.path.basename(_p)[len("ceo_analysis_"):-len(".json")]
            break
        except Exception:
            continue
    if A is None:
        A = {"摘要": f"CEO 深度分析儀表板 {today}（尚無任何分析檔）", "決策": [], "建議": [], "隱憂": [], "市場": []}
        _an_date, _an_fallback = "", False

def kpi(label, val, sub, color="#3b82f6"):
    return f"""<div style="flex:1;min-width:160px;background:#fff;border-radius:12px;padding:14px 16px;box-shadow:0 1px 3px rgba(0,0,0,.08)">
  <div style="font-size:12px;color:#6e6e73;margin-bottom:4px">{label}</div>
  <div style="font-size:23px;font-weight:800;color:{color}">{val}</div>
  <div style="font-size:11px;color:#94a3b8;margin-top:4px">{sub}</div></div>"""

# 穿透表
pen_rows = ""
for k, t in pen_key.items():
    a = pen.get(k, 0); v = twd.get(k, 0)
    pen_rows += f"<tr><td style='padding:6px 10px;border-bottom:1px solid #e5e7eb'>{t}</td><td style='padding:6px 10px;border-bottom:1px solid #e5e7eb;text-align:right'>{v:,}</td><td style='padding:6px 10px;border-bottom:1px solid #e5e7eb;text-align:right;font-weight:700'>{a:.1f}%</td></tr>"
pen_rows += f"<tr><td style='padding:6px 10px;border-bottom:1px solid #e5e7eb'>科技曝險</td><td style='padding:6px 10px;border-bottom:1px solid #e5e7eb;text-align:right'>{twd.get('美股市值型成長_科技',0):,}</td><td style='padding:6px 10px;border-bottom:1px solid #e5e7eb;text-align:right;font-weight:700'>{pen.get('美股市值型成長_科技',0):.1f}% (≤20%)</td></tr>"

def card(title, emoji, body):
    return f"""<div style="background:#fff;border-radius:12px;padding:14px 16px;box-shadow:0 1px 3px rgba(0,0,0,.08);margin-bottom:14px">
<h3 style="font-size:14px;font-weight:800;margin:0 0 8px">{emoji} {title}</h3>{body}</div>"""

# 決策表
# 決策表：優先用「今天真正發生過的裁決」（dashboard_decisions，source=user），
#   分析 JSON 的「決策」只是每週五那一版的內容，平日拿它當今日決策就是拿舊資料充數（2026-12-09 修）。
dec_rows = ""
_dec_src, _dec_label = [], ""
try:
    _dd = json.load(open(os.path.join(REPO, "dashboard_decisions.json"), encoding="utf-8"))
    for _x in (_dd.get("decisions") or []):
        _ts = str(_x.get("timestamp") or "")
        if not _ts.startswith(today):
            continue
        if str(_x.get("source") or "") != "user":       # 只看使用者裁決，排除系統自動紀錄
            continue
        _task = str(_x.get("task") or "")
        if any(_k in _task for _k in ("日報", "穿透", "產出")):   # 產出紀錄不是決策
            continue
        _dec_src.append(("裁決", _task, str(_x.get("status") or "")))
    if _dec_src:
        _dec_label = f"（{today} 使用者裁決，來源 dashboard_decisions）"
except Exception as _dde:
    print(f"⚠️ dashboard_decisions 讀取失敗，改用分析 JSON 決策：{type(_dde).__name__}: {_dde}")
if not _dec_src:
    _dec_src = [(str(d.get("類型", "")), str(d.get("標的", "")), str(d.get("裁決", ""))) for d in A.get("決策", [])]
    if _dec_src:
        _dec_label = f"（分析基準日 {_an_date or '—'}）"
for _t, _o, _v in _dec_src:
    dec_rows += f"<tr><td style='padding:5px 10px;border-bottom:1px solid #e5e7eb'>{_t}</td><td style='padding:5px 10px;border-bottom:1px solid #e5e7eb'>{_o}</td><td style='padding:5px 10px;border-bottom:1px solid #e5e7eb;text-align:right'>{_v}</td></tr>"

# 預先組各區塊（避免 f-string 內嵌 f-string，3.11 相容）
def table(header, rows_html, num_cols=3):
    th = "".join(f"<th style='text-align:left;padding:6px 10px'>{h}</th>" for h in header)
    return f"<table style='width:100%;font-size:12.5px;border-collapse:collapse'><tr style='color:#6e6e73'>{th}</tr>{rows_html}</table>"

# ── 數字區塊治本（2026-09-13）：全部現算，不依賴 LLM JSON ──────────────────
# 血淚：9/11 週五三合一 cron 被 gateway 中斷 → ceo_analysis JSON 只寫了散文欄位，
# 缺 資產變化/資金流動/里程碑/雙維度 → 儀表板表格只剩表頭（使用者：「CEO 的報告很多都沒有數字」）。
# 對策：數字一律由 DB / snapshot / schedule_events 現算；LLM JSON 只補「歸因／去向」文字。
def _n(v):
    try:
        return int(round(float(v)))
    except (TypeError, ValueError):
        return 0

def _fm(v):
    return f"{_n(v):,}"

_td_cell = "padding:5px 10px;border-bottom:1px solid #e5e7eb"
_tr_cell = _td_cell + ";text-align:right"

# A. 資產變化：dragon_assets.db 本週/上週 pair（分項欄位全在 assets 表）
chg_rows = ""
if _wp:
    _attr = {str(c.get("項目", "")).strip(): str(c.get("歸因", "")) for c in (A.get("資產變化") or [])}
    _mon_inc = s.get("monthly_income", 0)
    for _lab, _v0, _v1 in [
        ("總資產", TA0, TA1),
        ("證券（凱基）", _d0["securities"], _d1["securities"]),
        ("基金", _d0["funds"], _d1["funds"]),
        ("保單現值", _d0["insurance"], _d1["insurance"]),
        ("純現金", _d0["cash_total"], _d1["cash_total"]),
        ("總負債", TL0, TL1),
        ("淨資產（含不動產）", TA0 + RE - TL0, TA1 + RE - TL1),
        ("月收入", _mon_inc, _mon_inc),
    ]:
        _dd_ = _n(_v1) - _n(_v0)
        _col = "#22c55e" if _dd_ > 0 else ("#ef4444" if _dd_ < 0 else "#6e6e73")
        chg_rows += (f"<tr><td style='{_td_cell}'>{_lab}</td>"
                     f"<td style='{_tr_cell}'>{_fm(_v0)}</td>"
                     f"<td style='{_tr_cell};font-weight:700'>{_fm(_v1)}</td>"
                     f"<td style='{_tr_cell};font-weight:700;color:{_col}'>{_dd_:+,}</td>"
                     f"<td style='{_td_cell};font-size:11.5px;color:#6e6e73'>{_attr.get(_lab, '')}</td></tr>")
if not chg_rows:  # 後備：DB 歷史不足 → 回退 LLM 原列
    for c in (A.get("資產變化") or []):
        chg_rows += (f"<tr><td style='{_td_cell}'>{c.get('項目','')}</td>"
                     f"<td style='{_tr_cell}'>{c.get('上週','')}</td>"
                     f"<td style='{_tr_cell};font-weight:700'>{c.get('本週','')}</td>"
                     f"<td style='{_tr_cell};color:{'#ef4444' if '-' in str(c.get('變化','')) else '#22c55e'}'>{c.get('變化','')}</td>"
                     f"<td style='{_td_cell};font-size:11.5px;color:#6e6e73'>{c.get('歸因','')}</td></tr>")
chg_card = card(chg_title, "📊", table(["項目", "上週", "本週", "變化", "歸因"], chg_rows, 5))

# B. 資金流動：schedule_events 動態推導（weekly_ops_dynamic，2026-09-30 定為單一來源）
#    —— 原寫法直讀 snapshot.weekly_ops_closure_* 最新一筆，而該源自 0913 後無人再寫，
#    導致 10/2 的儀表板仍顯示「2026-09-08 ~ 09-13」的舊操作（同 9/30 日報已修的同一個病灶）。
#    取不到才退回 snapshot 舊筆（人工維護版退路）。
_wk_period, _flow_src = "", []
_infra_kw = ("日報", "同步", "修復", "整併", "清除", "上線", "缺陷", "審計", "檢查", "測試", "收斂", "登記", "建檔", "污染")
try:
    import weekly_ops_dynamic as _wod
    _wk = _wod.build_or_fallback(today=today) or {}
except Exception as _wode:
    print(f"⚠️ weekly_ops_dynamic 失敗，改用 weekly_ops_closure 退路：{type(_wode).__name__}: {_wode}")
    _wk = {}
if not _wk:
    _wk_keys = sorted([k for k in s if str(k).startswith("weekly_ops_closure_")])
    _wk = s[_wk_keys[-1]] if _wk_keys else {}
if _wk:
    _wk_period = str(_wk.get("期間", ""))
    for _it in (_wk.get("執行清單") or []):
        _amt = str(_it.get("金額", "")).strip()
        _nm = str(_it.get("項目", ""))
        if not _amt or _amt in ("—", "-", "0"):
            continue
        # 排除「管線/系統維護」類項目（金額欄常填總資產或無意義值，非資金流動）
        if any(_kw in _nm for _kw in _infra_kw):
            continue
        _num_txt = re.sub(r"[,\s元]", "", _amt)
        if re.fullmatch(r"\d+(\.\d+)?", _num_txt) and float(_num_txt) > 20_000_000:  # 純數字且 >2,000萬 = 誤填（如總資產）
            continue
        _flow_src.append((_nm, _amt, str(_it.get("狀態", ""))))
_flow_ov = {str(c.get("項目", "")).strip(): str(c.get("去向", "")) for c in (A.get("資金流動") or [])}
# 2026-10-21：分析 JSON 若自帶「資金流動期間」＋「資金流動」清單 → 以它為準（本週真值），
#   否則才用 weekly_ops_dynamic（該源在 10/12 後停更，會讓 CEO 頁顯示兩週前的資金流）。
_flow_rows_src = A.get("資金流動") or []
if _flow_rows_src and A.get("資金流動期間"):
    _wk_period = str(A.get("資金流動期間"))
    _flow_src = [(str(c.get("項目", ""))[:60], str(c.get("金額", "")), str(c.get("去向", "")))
                 for c in _flow_rows_src]
flow_rows = ""
for _p, _a, _g in _flow_src:
    flow_rows += (f"<tr><td style='{_td_cell}'>{_p[:46]}</td>"
                  f"<td style='{_tr_cell};font-weight:700'>{_a}</td>"
                  f"<td style='{_td_cell};font-size:11.5px;color:#6e6e73'>{_flow_ov.get(_p, _g)[:110]}</td></tr>")
if not flow_rows:
    for c in (A.get("資金流動") or []):
        flow_rows += (f"<tr><td style='{_td_cell}'>{c.get('項目','')}</td>"
                      f"<td style='{_tr_cell};font-weight:700'>{c.get('金額','')}</td>"
                      f"<td style='{_td_cell};font-size:11.5px;color:#6e6e73'>{c.get('去向','')}</td></tr>")
flow_card = card(f"二、本週資金流動{('（' + _wk_period + '）') if _wk_period else ''}", "💸",
                 table(["項目", "金額", "去向"], flow_rows, 3))

# 隱憂 / 市場 / 建議 / 里程碑
worry_html = "".join(f"<p style='margin:6px 0;font-size:13px'><b>{u.get('標題','')}</b><br><span style='color:#4b5563;font-size:12.5px'>{u.get('內容','')}</span></p>" for u in A.get("隱憂", [])) or "<p style='margin:6px 0;font-size:12.5px;color:#6e6e73'>本次分析未產出（數字區塊仍為 DB/snapshot 真值）</p>"
market_html = "".join(f"<p style='margin:6px 0;font-size:12.5px'><b>{m.get('事件','')}</b><br><span style='color:#4b5563'>{m.get('影響','')}</span></p>" for m in A.get("市場", [])) or "<p style='margin:6px 0;font-size:12.5px;color:#6e6e73'>本次分析未產出</p>"
advice_html = "<ol style='margin:0;padding-left:20px;font-size:13px;line-height:1.95'>" + "".join(f"<li>{x}</li>" for x in A.get("建議", [])) + "</ol>"
if not A.get("建議"):
    advice_html = "<p style='margin:0;font-size:12.5px;color:#6e6e73'>本次分析未產出建議</p>"
# C. 里程碑：schedule_events.json 未來 14 天（現算，不依賴 LLM）
ms_rows = ""
try:
    _evs = json.load(open(os.path.join(REPO, "schedule_events.json"), encoding="utf-8"))
    _t0 = datetime.date.fromisoformat(today)
    _due = []
    for _e in _evs:
        try:
            _ed = datetime.date.fromisoformat(str(_e.get("date", ""))[:10])
        except ValueError:
            continue
        if _t0 <= _ed <= _t0 + datetime.timedelta(days=14):
            _due.append((_ed, str(_e.get("item", ""))))
    _due.sort(key=lambda x: (x[0], 0 if any(_e2 in x[1] for _e2 in ("💰", "📌", "🏛️", "🔴", "⚖️", "🚨")) else 1))
    for _ed, _it in _due[:12]:
        ms_rows += (f"<tr><td style='{_td_cell};white-space:nowrap;font-weight:700'>{_ed.month}/{_ed.day}（{'一二三四五六日'[_ed.weekday()]}）</td>"
                    f"<td style='{_td_cell}'>{_it[:78]}</td></tr>")
except Exception:
    pass
if not ms_rows:  # 後備：LLM 原列
    ms_rows = "".join(f"<tr><td style='{_td_cell};white-space:nowrap;font-weight:700'>{m.get('日期','')}</td><td style='{_td_cell}'>{m.get('事項','')}</td></tr>" for m in (A.get("里程碑") or []))
ms_card = card("📅 未來 14 天里程碑", "🗓️", table(["日期", "事項"], ms_rows, 2))

# D. 雙維度：snapshot.dual_dimension_metric 現算；情境優先用 macro_regime 最高分情境
_dd_snap = s.get("dual_dimension_metric", {}) or {}
_dd_llm = A.get("雙維度", {}) or {}
_def_pct = (_dd_snap.get("防禦維度") or {}).get("佔比")
_inc_pct = (_dd_snap.get("收入維度") or {}).get("佔比")
_def_txt = f"{_def_pct:.1f}%" if isinstance(_def_pct, (int, float)) else str(_dd_llm.get("防禦", "—"))
# 2026-11-13：防禦維度（抗跌）與防守合併口徑（配息承接）並列常被讀成矛盾 → 同卡印出承接值並註明分工
_dcm_pct = ((s.get("defensive_combined_metric") or {}).get("佔比"))
_dcm_txt = f"{_dcm_pct:.1f}%" if isinstance(_dcm_pct, (int, float)) else "—"
_inc_txt = f"{_inc_pct:.1f}%" if isinstance(_inc_pct, (int, float)) else str(_dd_llm.get("收入", "—"))
_scene = str(_dd_llm.get("情境", "") or "")
if not _scene:
    try:
        import glob as _g
        _mf = sorted(_g.glob(os.path.join(REPO, "macro_regime_*.json")))
        if _mf:
            _mr = json.load(open(_mf[-1], encoding="utf-8"))
            _sc = _mr.get("情境評分", {}) or {}
            if _sc:
                _top = max(_sc.items(), key=lambda kv: (kv[1] or {}).get("score", 0))
                _scene = f"{_mr.get('燈號','')}{_top[0]}（{(_top[1] or {}).get('score',0):.0f} 分）"
    except Exception:
        pass
if not _scene:
    _scene = "區間震盪"
dd_card = card("🧭 雙維度 + 情境", "⚖️",
    f"<p style='margin:4px 0;font-size:13px'>🛡️ 防禦維度（抗跌／LTV 保護）<b>{_def_txt}</b> ｜ 💵 收入引擎 <b>{_inc_txt}</b> ｜ 🎯 情境：<b>{_scene}</b></p>"
    f"<p style='margin:2px 0 4px 0;font-size:11.5px;color:#6e6e73'>※ 防禦維度是抗跌能力（配置門檻 ≥50%）；配息承接能力是另一個指標（合併口徑 {_dcm_txt} ≥60%），兩者分工、不同問題，勿讀成矛盾</p>"
    "<p style='margin:4px 0;font-size:12px;color:#6e6e73'>配息≠防守；多頭可進攻、空頭只能防守；加減碼/LTV/現金水位隨情境自動切換</p>")
summary_txt = A.get("總結", "等待 cron 產出")

# KPI 預先組（避免 f-string 內嵌 f-string）
net_worth = TA + RE - TL
kpi1 = kpi("淨資產（含不動產）", f"{net_worth:,}", kpi1_sub, "#1d1d1f")
kpi2 = kpi("總資產（不含不動產）", f"{TA:,}", kpi2_sub, "#3b82f6")
kpi3 = kpi("總負債", f"{TL:,}", kpi3_sub, "#ef4444")
kpi4 = kpi("負債率（含不動產）", f"{TL/(TA+RE)*100:.1f}%", kpi4_sub, "#d97706")
# 2026-09-25 修正：kpi5 原本寫死單一口徑「底線 70萬」（生活底線）→ 儀表板看不出追繳緩衝缺口，
# 正是 INC cash_floor_two_calibers_unlabeled 要消滅的誤導模式。改為並列雙口徑（SoT＝thresholds_2026_0915.現金_twd）。
_cw = ((s.get("thresholds_2026_0915") or {}).get("現金_twd") or {})
_life = float(_cw.get("生活底線") or s.get("cash_floor") or 0)
_buf = float(_cw.get("追繳緩衝") or 0)
_tot = float(_cw.get("合計底線") or (_life + _buf))
# 2026-09-29 使用者核准：乾粉改「可動用現金（扣指定清償款）− 底線」；現金 KPI 仍顯示真值 CASH。
from sot_targets import restricted_cash as _rst_fn   # 單一實作（CIO minor3）
_rst_c = _rst_fn(s)
_cav = CASH - _rst_c
# 2026-09-27 使用者裁示：現金底線＝單一口徑生活底線 700,000（取消追繳緩衝 50 萬）→ 單口徑顯示。
# （2026-09-25 的雙口徑並列需求隨裁示消滅，故 kpi5 不再顯示合計底線。）
_life_txt = (f"現金底線 {_life/10000:.0f}萬 " + ("✅ 達標" if _cav >= _life else "🔴 未達標")
             + (f"（餘裕/乾粉 {(_cav - _life)/10000:.1f}萬）" if _cav >= _life
                else f"（缺 {(_life - _cav)/10000:.1f}萬）"))
kpi5 = kpi("現金", f"{CASH:,}", _life_txt, "#22c55e")

# 2026-09-25 修正（本週週五審查發現）：原標題寫死「目標 台10/美40/防20/債25/現5」，
# 與 snapshot.penetration.targets（台10/美30/防30/債25/現5）不一致 → 屬「硬編碼舊值」，
# 改為一律自 snapshot 讀取（缺值時顯示 ? 且不猜）。
_pen_tgt = (s.get("penetration") or {}).get("targets") or {}
def _tgt_pct(_k):
    _v = _pen_tgt.get(_k)
    return f"{_v:g}" if isinstance(_v, (int, float)) else "?"
_pen_tgt_txt = (f"（目標 台{_tgt_pct('台股市值型')}/美{_tgt_pct('美股市值型')}/防{_tgt_pct('防守型配息')}"
                f"/債{_tgt_pct('債券')}/現{_tgt_pct('現金')}）")
pen_card = card(f"一、穿透分布{_pen_tgt_txt}", "🎯",
    f"""<table style="width:100%;font-size:13px;border-collapse:collapse"><tr style="color:#6e6e73"><th style="text-align:left;padding:6px 10px">桶</th><th style="text-align:right;padding:6px 10px">金額</th><th style="text-align:right;padding:6px 10px">現況</th></tr>{pen_rows}</table>""")
dec_card = card(f"五、今日決策{_dec_label}", "⚖️",
    f"""<table style="width:100%;font-size:13px;border-collapse:collapse"><tr style="color:#6e6e73"><th style="text-align:left;padding:5px 10px">類型</th><th style="text-align:left;padding:5px 10px">標的</th><th style="text-align:right;padding:5px 10px">裁決</th></tr>{dec_rows}</table>""")

# footer「下次」動態化：下一個週五 20:00
_next = datetime.date.today()
while _next.weekday() != 4:  # 4 = 週五
    _next += datetime.timedelta(days=1)
if _next <= datetime.date.today():
    _next += datetime.timedelta(days=7)
_next_txt = f"{_next.year}-{_next.month:02d}-{_next.day:02d}（五）20:00"
# 2026-12-09：分析基準日橫幅（分析每週五產出，平日以最近一版補；數字仍為當日真值）
_wd = "一二三四五六日"[datetime.date(*[int(x) for x in today.split("-")]).weekday()]
if _an_fallback and _an_date:
    _an_banner = (f"<div style=\"background:#fff7ed;border:1px solid #fdba74;border-radius:12px;"
                  f"padding:10px 14px;margin-bottom:14px;font-size:12.5px;color:#9a3412\">"
                  f"📌 策略段落（隱憂／市場影響／建議／決策）＝分析基準日 <b>{_an_date}</b>"
                  f"（CEO 深度分析每週五 18:35 產出，{today} 為週{_wd}）；"
                  f"本頁所有<b>數字</b>均為 {today} 真值。</div>")
else:
    _an_banner = ""

html = f"""<div style="background:#f5f5f7;font-family:-apple-system,'PingFang TC','Microsoft JhengHei',sans-serif;padding:20px;max-width:1000px;margin:0 auto">
<h1 style="font-size:22px;font-weight:900;margin:0 0 2px">🏛️ 龍九控股 CEO 深度分析儀表板</h1>
<div style="font-size:13px;color:#6e6e73;margin-bottom:16px">{today}（{'一二三四五六日'[datetime.date.today().weekday()]}）｜ 真值來源：snapshot.json + CEO 分析</div>

<div style="display:flex;gap:10px;flex-wrap:wrap;margin-bottom:14px">
{kpi1}
{kpi2}
{kpi3}
{kpi4}
{kpi5}
</div>

{_an_banner}

{chg_card}

{flow_card}

{pen_card}

{dd_card}

{card("三大隱憂現狀", "⚠️", worry_html)}

{card("市場事件對持倉影響", "📉", market_html)}

{card(f"戰略建議（{len(A.get('建議') or [])} 條）" if (A.get("建議") or []) else "戰略建議", "🧭", advice_html)}

{dec_card}

{ms_card}

<div style="font-size:12px;color:#6e6e73;background:#fff;border-radius:12px;padding:12px 16px;box-shadow:0 1px 3px rgba(0,0,0,.08)"><b>一句話總結</b>：{summary_txt}</div>
<div style="font-size:11px;color:#94a3b8;margin-top:12px;text-align:center">龍九控股 CEO 深度分析儀表板 ｜ build_ceo_dashboard.py 動態產生 ｜ 下次：{_next_txt}</div>
</div>
</body></html>"""

out = os.path.join(REPO, f"ceo_dashboard_{today}.html")
open(out, "w", encoding="utf-8").write(html)
print(f"✅ {out}（{os.path.getsize(out):,} bytes）")
