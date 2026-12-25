#!/usr/bin/env python3
"""Generate detailed penetration report."""
import json
import pledge_status as _pf  # 2026-09-13 質押文字唯一來源（動態）
from sot_targets import (bucket_targets, defensive_caliber,  # INC-201：桶目標／防守合併口徑單一入口
                         total_cash, insurance_total, securities_total, funds_total)  # 2026-10-04 P0 假真值退路清除
from datetime import date, datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent
snap = json.loads((BASE / "snapshot.json").read_text(encoding="utf-8"))
from update_all import calc_penetration

# 2026-10-04 P0 假真值退路清除：原 .get(key, 3,119,158／9,802,872／2,597,360／793,434)
# 會在 snapshot 缺鍵時靜默印出數月前舊真值；改走 sot_targets 單一 accessor（缺值 raise）。
cash = total_cash(snap)
ins = insurance_total(snap)
sec = securities_total(snap)
funds = funds_total(snap)
p = calc_penetration(cash, ins, sec, funds, snap=snap)
tw_v, us_v, def_v, bond_v, cash_pv = p["台股市值型成長"], p["美股市值型成長"], p["防守型配息"], p["債券"], p["現金/安全網"]
us_tech_v, us_nt_v = p.get("美股市值型成長_科技", 0), p.get("美股市值型成長_非科技", 0)
sat_gold_v, sat_health_v = p.get("黃金", 0), p.get("健康", 0)
# 2026-09-03 修正：衛星（黃金/健康）已從美股主桶移出獨立回報（calc_penetration）→
# 分母須含衛星。舊寫法只加五桶 → 分母短少 908,606 → 全 pct 灌高（美股 42.8 誤顯 44.4）
total = tw_v + us_v + def_v + bond_v + cash_pv + sat_gold_v + sat_health_v
# 2026-09-29 使用者核准（restricted 隔離）：現金桶已扣掉「指定用途款」（質押撥款待清償），
# 但分母維持「總資產」口徑 → 必須把指定用途款加回分母，否則全桶 % 被灌高
# （台股 6.4→7.8、美股 32.2→39.5），會直接改變再平衡判定。指定用途款本身不列為配置桶位。
from sot_targets import restricted_cash as _rst_fn   # 單一實作（CIO minor3）
_restricted_cash = _rst_fn(snap)
# 2026-12-01 使用者裁決（配置政策升級）：現金桶改「總現金口徑」，指定用途款已含在桶內
# （update_all 讀 sot_targets.total_cash）→ 不得再加回分母，否則重複計算 900,000。
# 指定款金額仍保留在 penetration.restricted_cash 作揭露，只是不再參與分母。
# 2026-10-02 使用者裁示（統一現金口徑）：現金桶已改讀可動用真值（sot_targets.allowable_cash
# ＝cash_layers.available），餘數法原本藏在桶內的在途／未對帳差額（實測 589）改為顯式揭露。
# 不變量「五桶＋在途＋衛星＋指定用途款 = 總資產」必須成立 —— 少加這一條，報表會印出
# 26,790,945（假總資產）並被 check_penetration_consistency 擋下（實測即此症狀）。
_cash_in_transit = int((p.get("_meta") or {}).get("cash_in_transit") or 0)
total = total + _cash_in_transit
# 2026-10-16 INC-292（卡 #15）：待確認應收（暫時性占用）同屬總資產 → 分母必須加回。
# 少這一條＝分母短少 290,070、全桶 % 被灌高（與指定用途款／在途兩次同型症狀）。
from sot_targets import pending_receivables as _pr_fn
_pending_recv = _pr_fn(snap)
total = total + _pending_recv

# 自動校正 snapshot 穿透數據（供日報第2章使用）
# targets 以 snapshot 現有值為準（單一真值，禁止硬編碼覆寫）；缺 key 時 fallback 2026-08-02 定案值
_existing_tgt = snap.get("penetration", {}).get("targets", {}) or {}
# 2026-09-15 INC-187：目標值一律以 thresholds_2026_0915（SoT）為準，penetration.targets 僅為
# 舊檔相容的備援（原 fallback 20/40/20/15/15 是 8 月口徑，與 9/13 裁示衝突 → 已更正為現行值）。
_sot_bt = (snap.get("thresholds_2026_0915") or {}).get("桶目標_pct") or {}


def _tgt_of(_pen_key, _sot_key, _dflt):
    if _sot_key in _sot_bt:
        return _sot_bt[_sot_key]
    return _existing_tgt.get(_pen_key, _dflt)


targets_map = {
    "台股市值型": _tgt_of("台股市值型目標", "台股市值型", 10),
    "美股市值型": _tgt_of("美股市值型目標", "美股市值型", 30),
    "配息型": _tgt_of("配息型目標", "防守型配息", 30),
    "債券型": _tgt_of("債券型目標", "債券", 25),
    "現金": _tgt_of("現金目標", "現金", 10),
    "黃金": _sot_bt.get("黃金", 1),
}
tech_target = _sot_bt.get("科技", _existing_tgt.get("科技曝險目標", 20))
actual_map = {"台股市值型成長": tw_v, "美股市值型成長": us_v, "防守型配息": def_v, "債券": bond_v, "現金/安全網": cash_pv,
            "黃金": sat_gold_v,   # 2026-12-01：黃金升為正式桶（目標 1%），六類加總＝100%
            "美股市值型成長_科技": us_tech_v, "美股市值型成長_非科技": us_nt_v}
actual_pct = {k: round(v / total * 100, 1) for k, v in actual_map.items()}
gaps = {
    "台股市值型成長": round(actual_pct["台股市值型成長"] - targets_map["台股市值型"], 1),
    "美股市值型成長": round(actual_pct["美股市值型成長"] - targets_map["美股市值型"], 1),
    "防守型配息": round(actual_pct["防守型配息"] - targets_map["配息型"], 1),
    "債券及安全現金": round(actual_pct["債券"] + actual_pct["現金/安全網"] - targets_map["債券型"] - targets_map["現金"], 1),
    "黃金": round(actual_pct.get("黃金", 0) - targets_map.get("黃金", 1), 1),
    "科技曝險": round(actual_pct.get("美股市值型成長_科技", 0) - tech_target, 1),
}
snap["penetration"] = {
    "updated_at": date.today().isoformat(),
    "source": "calc_penetration (auto-calibrated)",
    # INC-201：同時寫入 SoT 鍵與舊鍵別名（sot_targets.bucket_targets）——
    # 舊鍵別名讓尚未遷移的消費端（build_dashboard/build_rebalance_*/macro_regime/…）不再
    # 落回各自的硬編碼 fallback（20/25/15/40＝8 月口徑）。
    "targets": bucket_targets(snap),
    "actual_pct": actual_pct,
    "gaps": gaps,
    "actual_twd": actual_map,
    # 2026-10-11 工單B：衛星明細獨立記錄。calc_penetration 已把黃金/健康自美股主桶移出獨立回報，
    #   但舊寫法沒 persist → 消費端加總 actual_twd 只得 93.44%，其餘 853,894
    #   （＝黃金 328,153＋健康 525,741）無從交代（10/11 週報症狀）。
    #   刻意**不改** actual_twd／actual_pct 形狀（避免既有消費端加總語意位移）；
    #   指定用途款亦不寫入此處（已在 restricted_cash 鍵），避免雙重計算。
    "satellite_twd": {"黃金": float(sat_gold_v), "健康": float(sat_health_v)},
    "restricted_cash": round(_restricted_cash),
    # 2026-10-02（統一現金口徑）：在途／未對帳零錢，從現金桶移出後顯式記錄，
    # 供穿透完整性不變量（五桶＋在途＋衛星＋指定用途款＋待確認應收＝總資產）使用。
    "cash_in_transit": _cash_in_transit,
    # 2026-10-16 INC-292（卡 #15）：待確認應收（暫時性占用；款項已離開現金帳戶、尚未回到
    # 任何科目）亦為分母組成 → 顯式揭露，供逐項對帳（不與 cash_in_transit 混用）。
    "pending_receivables": round(_pending_recv),
    # 2026-11-09 裁決 A+C：分母「宣告」——五桶 pct 一律占總資產（INC-245 定版）。
    #   過去只存在於計算式裡、沒有宣告，導致敘述層（LLM）把「防禦維度分母（TA−指定款）」
    #   誤寫成「配置分母」時無人可驗。現由產出器顯式宣告，供
    #   check_penetration_consistency.py 反算比對（缺宣告＝FAIL）。
    "pct_denominator": round(total),
    "pct_denominator_basis": "total_assets",
    # 2026-10-18（使用者核准施工）：桶位「組成拆解」持久化 —— 供 tools/check_bucket_attribution.py
    #   做逐日歸因（單桶大額異動時，必須能說出是證券／平台基金／保單哪一塊動的）。
    #   只新增鍵、不改 actual_twd／actual_pct 形狀，舊消費端不受影響。
    "components_twd": {
        "台股市值型成長": {
            "證券": round(float((p.get("_meta") or {}).get("sec_tw") or 0)),
            "平台基金": round(float((p.get("_meta") or {}).get("fund_tw") or 0)),
            "保單穿透": round(float((p.get("_meta") or {}).get("ins_tw_eq") or 0)),
        },
    },
    "alert": p["alert"],
}
# 每次管線執行滾動頂層日期（儀表板系統時間/記憶同步統一真值）
# 2026-09-15 INC-187：由 setdefault 改「每次指派」——原寫法一旦寫入就永不更新，
# 只有 sync_all.py v3 自動修復會補滾 → 07:00 路徑的 snapshot.date 會落後一天，
# 害 four_source_sync Step 4b 拿舊日期去比對昨天的報表 → 假「三報表穿透不一致」。
# 語意與 sync_all.py v3（sp["date"] = today）一致。
# INC-20261106-01（裁決①）：雙欄位相容遷移，兩者皆僅代表報告基準日，不得當估值日。
snap["date"] = date.today().isoformat()
snap["report_base_date"] = date.today().isoformat()
snap["generated_at"] = datetime.now().isoformat()
# P0-1（2026-09-30）：穿透報告是每日必跑路徑（regenerate_report 會呼叫）→ 在此同步
# 雙維度佔比與情境現況驗證。防禦維度分母＝總資產−指定用途款，總資產每天隨市值變動
# → 必須每日重算，否則佔比會漂、又回到「stored 值與派生值不一致」的老問題。
try:
    from sot_targets import build_dual_dimension_metric as _bdd, sync_scenario_verification as _ssv
    snap["dual_dimension_metric"] = _bdd(snap)
    snap["market_scenario_standards"] = _ssv(snap)
    _ddf = (snap.get("dual_dimension_metric") or {}).get("防禦維度") or {}
    print(f"  雙維度防禦 {_ddf.get('佔比')}%（每日重算；分母 {_ddf.get('分母', 0):,.0f}）")
except Exception as _e_sd:
    print(f"  ⚠️ P0-1 雙維度同步失敗：{_e_sd}")
try:
    from mortgage_rate import reconcile_stored_monthly as _recon_mo
    _mo_chg = _recon_mo(snap)
    if _mo_chg:
        print("  國泰月付鍵同步（消除第二來源漂移）：" + "、".join(f"{k} {o}→{n}" for k, o, n in _mo_chg))
except Exception as _e_mo:
    print(f"  ⚠️ 國泰月付鍵同步失敗：{_e_mo}")
# 2026-10-07 使用者裁決：美元曝險改由引擎自動產生（usd_exposure_sync.py）。
# 原 usd_exposure_monitor.current 為人工維護 → 停在 2026-09-13（美股桶 24.5%），
# 與引擎現值脫節、合計低估。此處在寫檔前重算，與 penetration 同源同步。
try:
    from usd_exposure_sync import sync_usd_exposure as _sync_usd
    _sync_usd(snap, pen=p, total=total, verbose=True)
except Exception as _e_usd:
    print(f"  ⚠️ 美元曝險自動重算失敗（未寫入舊值即止）：{_e_usd}")
(BASE / "snapshot.json").write_text(json.dumps(snap, ensure_ascii=False, indent=1), encoding="utf-8")  # INC-184：snapshot canonical=1（原 indent=2 造成全檔假 diff）
print("  穿透數據已自動校正並寫入 snapshot.json")
holdings = snap.get("securities", {}).get("holdings", [])
today = date.today().isoformat()  # 2026-08-22 修正：統一用今天（與日報/差異/週報一致）；原 snapshot.date 導致檔名落後一天、連結 404

# Classify holdings
def cat_ticker(t):
    # 2026-10-17：補 00927（群益半導體收益）— 原不在對照表 → 落 other → 報表無 other 桶 → 靜默消失。
    # 歸「台股」桶（半導體主題、台股掛牌）；不歸防守型配息，因其成分為純科技、波動屬性不符防守。
    if t in ("0050","006208","009816","00981A","00984A","00927","00401A","00921"): return "tw"
    if t in ("00646","009823","009824","00924"): return "us"
    if t in ("00713","00878","0056","00919","00918","00888"): return "def"
    if t in ("00983D",): return "bond"
    return "other"
cats_data = [
    ("tw", "台股市值型", tw_v, targets_map["台股市值型"], "#3b82f6","0050/006208/009816"),
    ("us", "美股市值型", us_v, targets_map["美股市值型"], "#06b6d4","00646/009823/009824"),
    ("def","防守型配息", def_v, targets_map["配息型"], "#22c55e","00878/00713/00919等"),
    ("bond","債券", bond_v, targets_map["債券型"], "#f59e0b","00983D"),
    ("cash","安全現金", cash_pv, targets_map["現金"], "#a855f7","銀行活存（餘數法；與可動用口徑差額＝各桶進位尾差）"),
]

lines = []
def w(s=""):
    lines.append(s)

w("<!DOCTYPE html><html lang='zh-TW'><head><meta charset='utf-8'>")
w(f"<title>龍九控股 穿透分析報告（詳細版）{today}</title>")
w("<meta name='viewport' content='width=device-width,initial-scale=1'><style>")
w("body{font-family:-apple-system,BlinkMacSystemFont,sans-serif;background:#0f172a;color:#f1f5f9;max-width:900px;margin:20px auto;padding:0 16px}")
w("h1{font-size:24px;font-weight:900;text-align:center;background:linear-gradient(135deg,#3b82f6,#a855f7);-webkit-background-clip:text;-webkit-text-fill-color:transparent}")
w(".meta{color:#94a3b8;font-size:13px;text-align:center;margin-bottom:20px}")
w(".card{background:#1e293b;border-radius:14px;padding:16px;margin-bottom:12px;border:1px solid #334155}")
w("h2{font-size:16px;font-weight:700;margin:0 0 12px;padding-left:10px;border-left:3px solid #3b82f6}")
w("h3{font-size:14px;font-weight:600;margin:12px 0 6px;color:#60a5fa}")
w("table{width:100%;border-collapse:collapse;font-size:13px}")
w("th{background:#334155;padding:8px 6px;text-align:left;font-weight:600;color:#94a3b8}")
w("td{padding:8px 6px;border-top:1px solid #334155}")
w(".num{text-align:right;font-variant-numeric:tabular-nums}")
w(".up{color:#22c55e} .down{color:#ef4444}")
w(".bar-wrap{background:#334155;border-radius:8px;height:10px;margin:4px 0 10px;overflow:hidden}")
w(".bar-fill{height:10px;border-radius:8px}")
w(".tag{display:inline-block;padding:2px 10px;border-radius:8px;font-size:11px;font-weight:700}")
w(".over{background:#ef444420;color:#ef4444} .under{background:#f59e0b20;color:#f59e0b} .good{background:#22c55e20;color:#22c55e}")
w(".callout{background:#1e3a5f40;border-left:3px solid #3b82f6;padding:10px 14px;margin:10px 0;border-radius:6px;font-size:13px;line-height:1.7}")
w("@media(max-width:640px){table{font-size:12px}th,td{padding:6px 4px}}")
w("</style></head><body>")

w("<h1>📊 龍九控股 穿透分析報告（詳細版）</h1>")
w(f"<p class='meta'>{today} ｜ 穿透分母 = {total:,} TWD（＝總資產，含指定款／在途／衛星）</p>")
# 2026-12-06：重疊與風險獨立區塊的入口按鈕（使用者要求：穿透分析裡要有單獨一顆按鈕）
w("<div style='display:flex;gap:8px;flex-wrap:wrap;margin:12px 0 14px'>"
  "<a href='#s-overlap' style='display:inline-block;padding:10px 16px;border-radius:10px;"
  "background:#f59e0b;color:#0b1220;font-weight:700;font-size:14px;text-decoration:none'>"
  "🔁 重疊與風險（同質商品／重複持股）</a></div>")
w("<div class='callout'>📏 <b>兩個分母不可互換</b>：本報告各桶佔比的分母＝<b>總資產</b>"
  f"（{int(total):,}，已含指定款、在途及衛星資產）；<b>防禦維度</b>另以「總資產－指定用途款」為分母"
  f"（{int(total - round(_restricted_cash)):,}，指定用途款 {int(round(_restricted_cash)):,}）。"
  "各桶金額依既定分類統計；同一份報告只允許一種五桶分母。</div>")
# 2026-10-17：未分類持股不得靜默消失（00927 事件根因）。有 other → 明確列在報表頂端。
_other_h = [h for h in holdings if cat_ticker(h.get("ticker", "")) == "other"]
if _other_h:
    _ol = "、".join(f"{h.get('ticker','')} {h.get('name','')} {h.get('value',0):,.0f}" for h in _other_h)
    _ov = sum(h.get("value", 0) for h in _other_h)
    w(f"<div class='callout' style='border-left:3px solid #ef4444'>⚠️ <b>未分類持股（未計入任何桶）</b>："
      f"{_ol}｜合計 {_ov:,.0f}（{_ov/max(total,1)*100:.2f}%）"
      f"<br><span style='color:#94a3b8;font-size:12px'>修法：在 build_penetration_report.py 的 "
      f"cat_ticker() 補分類；未補前這些部位不計入桶佔比（穿透分母仍含）</span></div>")
w(f"<div class='callout'>🔬 <b>美股科技拆解（美股科技紅線口徑）：</b>科技股 {us_tech_v:,}（{round(us_tech_v/total*100,1)}%，目標 ≤{tech_target}%，缺口 {round(us_tech_v/total*100 - tech_target,1):+.1f}pp）｜非科技 {us_nt_v:,}（{round(us_nt_v/total*100,1)}%）｜合計 {us_v:,}（{round(us_v/total*100,1)}%）<br><span style='color:#94a3b8;font-size:12px'>⚠️ 此為「美股桶科技紅線」口徑；另有「產業穿透」口徑（GICS 全資產科技產業佔比，見日報產業區塊），兩者不同勿混淆。科技比估計：貝萊德科技100% / 009824 100% / 半導體90% / 富達35% / 安聯AI 35% / 聯博美國成長40% / 安聯收益16% / 00646·009823 32% / 摩根·PIMCO 10% / M&G 7% / 聯博全球多元收益 2.5%</span></div>")

# 2026-10-18（使用者核准施工）：台股桶「組成拆解」。
#   為什麼要有：桶值＝證券＋平台基金＋保單穿透，但本報表原本只列證券明細 → 2026-10-16
#   保單新增「元大台灣卓越50」1,009,467 時，讀者只看到台股桶跳升 +966,757、無從對帳，
#   週報因此把它判成「與證券市值方向相反」的資料異常。
#   本區塊逐項列出三成分，並明列與桶值的差額（正常應為 0～數十元的進位差）。
#   資料來源：calc_penetration 回傳的 _meta（sec_tw／fund_tw／ins_tw_eq），非另行估算。
_tw_m = (p.get("_meta") or {})
_comp_sec = round(float(_tw_m.get("sec_tw") or 0))
_comp_fund = round(float(_tw_m.get("fund_tw") or 0))
_comp_ins = round(float(_tw_m.get("ins_tw_eq") or 0))
_comp_sum = _comp_sec + _comp_fund + _comp_ins
_comp_diff = int(tw_v) - _comp_sum
w(f"<div class='callout' style='border-left:3px solid #3b82f6'>🧩 <b>台股桶組成拆解（可逐項對帳）：</b>"
  f"證券 {_comp_sec:,} ＋ 平台基金 {_comp_fund:,} ＋ 保單穿透 {_comp_ins:,} ＝ {_comp_sum:,}"
  f"｜桶值 {int(tw_v):,}（差額 {_comp_diff:+,}，進位差）"
  f"<br><span style='color:#94a3b8;font-size:12px'>口徑：平台基金＝鉅亨／自由Pay／國泰直購中歸台股者（"
  f"通路「小計」彙總列不計入，避免與明細重複）；保單穿透＝保單內台股基金之權益部位（依官方成分拆解）。"
  f"三者來源不同，買賣證券不會等幅改變桶值。</span></div>")

# 配息資產合併口徑（2026-08-21 使用者裁示：基金也有配息，防守應合併計算 → 承接凍結）
# INC-201：金額改由 sot_targets.defensive_caliber() 從「組成」加總派生（stored 合計會過期）
_dcm = snap.get("defensive_combined_metric", {})
_dcx = defensive_caliber(snap)
_dcm_v = _dcx["金額"] or _dcm.get("配息資產合計", 0)
if _dcm_v:
    _dc = _dcx["組成"] or _dcm.get("組成", {})
    # 2026-12-01 使用者裁決：40% 為配置目標（非門檻、非交易觸發）→ 不用「未達標／需注意」語氣
    _freeze = (f"防守資產現況 {_dcx['佔比']}%；配置參考目標 {_dcx['門檻']}%，"
               f"差距 {round(_dcx['門檻'] - _dcx['佔比'], 1)} 個百分點。"
               f"此目標僅供配置監測，不構成強制調整門檻或交易授權；既有 waive 裁決持續有效。")
    _fj_dc_key = next((k for k in _dc if str(k).startswith("第一金")), "第一金ID01")
    w(f"<div class='callout' style='border-left:3px solid #22c55e'>🛡️ <b>防守資產（現金＋債券）：</b>{_dcx['金額']:,}（{_dcx['佔比']}%）＝ 現金 {_dc.get('現金（總現金口徑）',0):,} + 債券 {_dc.get('債券',0):,}<br/>{_freeze}<br><span style='color:#64748b;font-size:12px'>口徑（2026-12-01 使用者裁決）：防守只含現金＋債券，目標 40%；高股息（防守型配息）改列收益型，不得計入防守 —— 配息不等於抗跌。舊「配息＋債券合併 60」口徑已廢除。</span></div>")

# 雙維度資產定位框架（2026-08-21 使用者定稿）— 防禦維度 vs 收入維度
_ddm = snap.get("dual_dimension_metric", {})
if _ddm:
    _def = _ddm.get("防禦維度", {}); _inc = _ddm.get("收入維度", {})
    _dc2 = _def.get("組成", {})
    # P0-1（2026-09-30）：文字說明一律由 snapshot 數字欄位動態生成，禁止手寫金額
    # （原手寫「＝帳戶層真值 6,719,182 − 指定用途款 5,900,000」清償後即失真）
    _rent_m_dyn = float((snap.get("passive_income") or {}).get("rent_monthly") or 0)
    _cash_tot_dyn = float(snap.get("cash_total") or 0)
    _rc_dyn = float(_restricted_cash or 0)
    _avail_dyn = _cash_tot_dyn - _rc_dyn
    _cash_bucket_dyn = float(_dc2.get("現金/貨幣停泊", 0) or 0)
    if abs(_cash_bucket_dyn - _avail_dyn) > 1:
        print(f"  ⚠️ P0-1：dual_dimension 現金桶 {_cash_bucket_dyn:,.0f} ≠ 動態可動用 {_avail_dyn:,.0f}"
              f"（真值 {_cash_tot_dyn:,.0f} − 指定用途款 {_rc_dyn:,.0f}）→ 請重跑 update_data.py 同步")
    w(f"<div class='callout' style='border-left:3px solid #8b5cf6'>🧭 <b>雙維度資產定位（{_ddm.get('定稿','')}）：</b>"
      f"<br/>🛡️ <b>防禦維度 {_def.get('佔比',0)}%</b>（{_def.get('公式','')}｜抗跌/LTV保護）＝ 債券 {_dc2.get('債券類',0):,} + 現金 {_cash_bucket_dyn:,} + 低波 {_dc2.get('低波高股息防禦',0):,} + 配息型基金權益 {_dc2.get('配息型基金權益',0):,} + 避險衛星（2026-10-30 結案，不計入；黃金部位保留於原五桶）"
      f"<br/>💵 <b>收入引擎 {_inc.get('佔比',0)}%</b>（{_inc.get('公式','')}｜現金流覆蓋）＝ 全配息資產 + 房租 {_rent_m_dyn:,.0f}/月"
      f"<br/><span style='color:#64748b;font-size:12px'>核心：配息≠防守，兩維度分離計算、獨立風控；現金/貨幣停泊＝可動用台幣活存 <b>{_avail_dyn:,.0f}</b>（＝帳戶層真值 {_cash_tot_dyn:,.0f} − 指定用途款 {_rc_dyn:,.0f}，由數字欄位動態生成）；{_def.get('備註','')}</span></div>")

# 四大市場情境門檻對照（2026-08-21 定稿）— 當前情境自動套用
_ms = snap.get("market_scenario_standards", {})
if _ms:
    _cur = next((k for k, v in _ms.get("情境", {}).items() if v.get("當前")), "區間震盪")
    _sc = _ms.get("情境", {}).get(_cur, {})
    _v = _ms.get("現況驗證", {})
    # P0-1（2026-09-30 使用者核准）：門檻判定一律用 dual_dimension 派生值，不再引用 stored 值。
    # 原本 stored「防禦 53.8%」無程式寫入者（疑舊人工值）→ 與派生 49.1% 形成雙答案、結論相反。
    _dd2 = (snap.get("dual_dimension_metric", {}) or {})
    _def_f = (_dd2.get("防禦維度", {}) or {}).get("佔比")
    _inc_f = (_dd2.get("收入維度", {}) or {}).get("佔比")
    _ltv_v = _v.get("LTV")
    _def_f_ok = isinstance(_def_f, (int, float)) and _def_f >= _sc.get("防禦最低", 0)
    _inc_f_ok = isinstance(_inc_f, (int, float)) and _inc_f >= _sc.get("收入最低", 0)
    _ltv_f_ok = isinstance(_ltv_v, (int, float)) and _ltv_v <= _sc.get("LTV上限", 0)
    _all_ok = _def_f_ok and _inc_f_ok and _ltv_f_ok
    _rows4 = "".join(
        f"<tr><td>{k}</td><td class='num'>防禦≥{v.get('防禦最低',0)}%</td><td class='num'>收入≥{v.get('收入最低',0)}%</td><td class='num'>LTV≤{v.get('LTV上限',0)}%</td><td style='font-size:11px'>{v.get('策略','')[:22]}</td></tr>"
        for k, v in _ms.get("情境", {}).items())
    w(f"<div class='callout' style='border-left:3px solid #0ea5e9'>🎯 <b>四大市場情境門檻（{_ms.get('定稿','')}）— 當前：{_cur} {('✅ 現況全合格' if _all_ok else '⚠️ 需調整')}</b>"
      f"<table style='width:100%;font-size:12px;margin-top:6px;border-collapse:collapse'><tr style='color:#64748b'><th style='text-align:left;padding:3px 6px'>情境</th><th class='num'>防禦最低</th><th class='num'>收入最低</th><th class='num'>LTV上限</th><th style='text-align:left;padding:3px 6px'>策略</th></tr>{_rows4}</table>"
      f"<span style='color:#64748b;font-size:12px'>現況驗證（{_cur}標準）：防禦 <b>{_def_f}%</b>（≥{_sc.get('防禦最低',0)}% {'✅' if _def_f_ok else '❌'}）｜收入 <b>{_inc_f}%</b>（≥{_sc.get('收入最低',0)}% {'✅' if _inc_f_ok else '❌'}）｜LTV <b>{_ltv_v}%</b>（≤{_sc.get('LTV上限',0)}% {'✅' if _ltv_f_ok else '❌'}）"
      f"＝ dual_dimension_metric 定稿公式派生（<b>單一來源</b>；2026-09-30 P0-1 起門檻判定單一化，"
      f"原 stored 舊值已停用）。避險衛星 2026-10-30 已結案：目標值 {int((_dc2.get('避險衛星(目標)', 0) or 0)):,}、不再計入防禦維度；黃金實際持有 {int(((snap.get('hedge_satellite') or {}).get('黃金現況') or 0)):,} 保留於原五桶，不重複計算</span></div>")

# 現況質押借款快照（2026-09-05 加：LTV 現況透明化 — 勿誤讀情境表為「無質押」）
# 2026-10-04 P0（CIO 六審）：原 `or 0` → 缺鍵時保單質押／券商質押整列靜默消失（與同表 fund_pledge 同型）。
# 「0＝真值為零（不列）／None＝缺真值（須列且示警）」分離。
_pl_a_raw, _pl_b_raw = snap.get("policy_pledge_loan"), snap.get("pledge_loan")
_pl_a = float(_pl_a_raw) if _pl_a_raw not in (None, "") else None
_pl_b = float(_pl_b_raw) if _pl_b_raw not in (None, "") else None
_pl_a_r = snap.get("policy_pledge_rate") or 0
_pl_b_r = snap.get("pledge_loan_rate")
_pl_b_n = str(snap.get("pledge_loan_rate_note") or "待核對")
_ins_col = float(snap.get("insurance_current_value") or 0)
_sec_col = float((snap.get("securities") or {}).get("total_market_value") or 0)
_rows_pl = ""
if _pl_a is None:
    print("⚠️ [penetration] policy_pledge_loan 缺真值 → 保單質押列明示缺真值（不得靜默消失）")
if _pl_a is None or _pl_a > 0:
    _pl_a_txt = f"{_pl_a:,.0f}" if _pl_a is not None else "⚠️ 缺真值"
    _pl_a_ltv = (f"{_pl_a/_ins_col*100:.1f}%" if (_pl_a is not None and _ins_col) else "⚠️ 缺真值")
    _rows_pl += (f"<tr><td>保單質押（安聯A 200萬+安聯B 100萬+第一金 100萬）</td>"
                 f"<td class='num'>{_pl_a_txt}</td><td class='num'>{_pl_a_r*100:.1f}%</td>"
                 f"<td class='num'>{_pl_a_ltv}</td>"
                 f"<td>待 PI 質押撥款後償還 300萬</td></tr>")
if _pl_b is None:
    print("⚠️ [penetration] pledge_loan 缺真值 → 券商質押列明示缺真值（不得靜默消失）")
if _pl_b is None or _pl_b > 0:
    _pl_b_txt = f"{_pl_b:,.0f}" if _pl_b is not None else "⚠️ 缺真值"
    _pl_b_ltv = (f"{_pl_b/_sec_col*100:.1f}%" if (_pl_b is not None and _sec_col) else "⚠️ 缺真值")
    _rows_pl += (f"<tr><td>券商質押（snapshot pledge_loan；計畫列元大 50萬 — 金額不一致待核對）</td>"
                 f"<td class='num'>{_pl_b_txt}</td>"
                 f"<td class='num'>{('%.2f' % (_pl_b_r*100)) + '%' if _pl_b_r else '⚠️ 待確認'}</td>"
                 f"<td class='num'>{_pl_b_ltv}</td>"
                 f"<td>⚠️ {_pl_b_n}</td></tr>")
# 2026-09-29：國泰基金質押 590萬@2.65%（9/29 10:57 撥款入帳；表定 540 萬，實撥 590 萬）
# 2026-10-04 P0（CIO 五審 M3/M4）：原 `fund_pledge_loan or 0` / `fund_pledge_rate or 0.0265` / gate `> 0`——
# 缺真值時穿透報表會靜默印假 2.65%，或缺 loan 時整列消失（5,900,000 不見）。
_NUM_MISS = (None, "")
_pl_c_raw = snap.get("fund_pledge_loan")
_pl_c_r_raw = snap.get("fund_pledge_rate")
_fund_pool_raw = ((snap.get("cathay_pledge_0911") or {}).get("擔保池") or {}).get("合計")
_pl_c = float(_pl_c_raw) if _pl_c_raw not in _NUM_MISS else None
_pl_c_r = float(_pl_c_r_raw) if _pl_c_r_raw not in _NUM_MISS else None
_fund_pool = float(_fund_pool_raw) if _fund_pool_raw not in _NUM_MISS else None
if _pl_c is None:
    print("⚠️ [penetration] fund_pledge_loan 缺真值 → 基金質押列明示缺真值（不得靜默消失）")
if _pl_c is None or _pl_c > 0:
    _pl_c_txt = f"{_pl_c:,.0f}" if _pl_c is not None else "⚠️ 缺真值"
    _pl_r_txt = f"{_pl_c_r*100:.2f}%" if _pl_c_r is not None else "⚠️ 缺真值"
    _pl_ltv_txt = (f"{_pl_c/_fund_pool*100:.1f}%"
                   if (_pl_c is not None and _fund_pool) else "⚠️ 缺真值")
    _rows_pl += (f"<tr><td>國泰基金質押（擔保池：富達＋聯博＋貝萊德B11）</td>"
                 f"<td class='num'>{_pl_c_txt}</td><td class='num'>{_pl_r_txt}</td>"
                 f"<td class='num'>{_pl_ltv_txt}</td>"
                 f"<td>✅ 2026-09-29 撥款入帳（表定 540 萬；實撥 590 萬＝池市值×約 5 成）</td></tr>")
if _rows_pl:
    # 2026-10-01：房貸利率/金額改讀 snapshot 真值（原寫死「國泰 1,200萬@2.6%」、「永豐 1,312萬@2.5%」）
    try:
        _sn_pr = json.loads((BASE / "snapshot.json").read_text(encoding="utf-8"))
    except Exception:
        _sn_pr = {}
    # 2026-10-04 P0（CIO 五審 M6）：原 mortgage_cathay / mortgage_cathay_rate `or 0` → 缺真值時靜默印「大義街國泰 0萬@0.0%」；
    # 另 `mortgage_yy_rate or 0.025` 為硬編碼利率（該鍵不存在於真值層）→ 一併改明示缺真值，不以常數頂替。
    _mc_p_raw2 = _sn_pr.get("mortgage_cathay")
    _mc_r_raw2 = _sn_pr.get("mortgage_cathay_rate")
    _mc_p = (float(_mc_p_raw2) / 10000) if _mc_p_raw2 not in (None, "") else None
    _mc_r = (float(_mc_r_raw2) * 100) if _mc_r_raw2 not in (None, "") else None
    _mc_txt2 = (f"大義街國泰 {_mc_p:.0f}萬@{_mc_r:.1f}%"
                if (_mc_p is not None and _mc_r is not None) else "大義街國泰 ⚠️ 缺真值")
    _yy_keys2 = ("mortgage_yy", "mortgage_yydu", "mortgage_xz")
    _yy_miss2 = [k for k in _yy_keys2 if _sn_pr.get(k) in (None, "")]
    _yy_p = (None if _yy_miss2
             else sum(float(_sn_pr.get(k) or 0) for k in _yy_keys2) / 10000)
    _yy_r_raw2 = _sn_pr.get("mortgage_yy_rate")
    _yy_r = (float(_yy_r_raw2) * 100) if _yy_r_raw2 not in (None, "") else None
    _yy_txt2 = (f"洲際W 永豐 {_yy_p:.0f}萬@{_yy_r:.1f}%"
                if (_yy_p is not None and _yy_r is not None) else "洲際W 永豐 ⚠️ 缺真值")
    w(f"<div class='callout' style='border-left:3px solid #ef4444'>🔒 <b>現況質押借款（2026-09-05 透明化 — 既有質押非 0，情境表 LTV 為規則上限非現況）</b>"
      f"<table style='width:100%;font-size:12px;margin-top:6px;border-collapse:collapse'><tr style='color:#64748b'><th style='text-align:left;padding:3px 6px'>項目</th><th class='num'>借款</th><th class='num'>利率</th><th class='num'>LTV(佔擔保)</th><th>狀態</th></tr>{_rows_pl}</table>"
      f"<span style='color:#64748b;font-size:12px'>{_pf.pledge_status_line()}；情境表 LTV 上限：當前『區間震盪』≤52%。房貸（{_mc_txt2}、{_yy_txt2}）屬不動產貸款，不計入質押。</span></div>")

# 1. Overview table
w("<div class='card'><h2>🎯 配置總覽</h2>")
w("<table><thead><tr><th>類別</th><th class='num'>金額</th><th class='num'>佔比</th><th class='num'>目標</th><th class='num'>缺口</th><th>狀態</th></tr></thead><tbody>")
for key, name, val, target, color, desc in cats_data:
    pct = val / total * 100
    gap = pct - target
    if gap > 5: st = "<span class='tag over'>⚠️ 超標</span>"
    elif gap < -5: st = "<span class='tag under'>🔴 不足</span>"
    else: st = "<span class='tag good'>✅ 正常</span>"
    gc = "down" if gap < 0 else "up"
    # 2026-10-19 使用者裁決（最小修正）：台股桶是「跨平台穿透值」，不是證券帳戶市值。
    # 舊版只寫「台股市值型」，曾被讀成證券總市值（3,015,575 vs 券商 2,815,430）→ 加註口徑。
    _note = ("<br><span style='font-size:10px;color:#94a3b8;font-weight:400'>"
             "含證券、平台基金與保單穿透部位，非證券帳戶市值；不同資產類別可能涉及穿透歸類"
             "</span>") if key == "tw" else ""
    w(f"<tr><td>{name}{_note}</td><td class='num'>{val:,}</td><td class='num'>{pct:.1f}%</td><td class='num'>{target}%</td><td class='num {gc}'>{gap:+.1f}pp</td><td>{st}</td></tr>")
w("</tbody></table></div>")

# 2. Bar chart
w("<div class='card'><h2>📈 配置比例 vs 目標</h2>")
for key, name, val, target, color, desc in cats_data:
    pct = val / total * 100
    w(f"<div style='font-size:13px;font-weight:600;margin-top:12px'>{name}</div>")
    w("<div style='display:flex;justify-content:space-between;font-size:12px;color:#94a3b8'>")
    w(f"<span>實際 {pct:.1f}%</span><span>目標 {target}%</span></div>")
    w(f"<div class='bar-wrap'><div class='bar-fill' style='width:{pct:.1f}%;background:{color}'></div></div>")
    w(f"<div style='font-size:11px;color:#64748b'>{desc}</div>")
w("</div>")

# 3. Holdings detail
w("<div class='card'><h2>📋 各類別明細</h2>")
for key, name, val, target, color, desc in cats_data:
    if key == "cash":
        w(f"<h3 style='color:{color}'>{name} — {val:,} TWD</h3>")
        w("<p style='font-size:13px;color:#64748b'>銀行活存 + 定存，無個別證券</p>")
        continue
    items = [h for h in holdings if cat_ticker(h["ticker"]) == key]
    w(f"<h3 style='color:{color}'>{name} — {val:,} TWD（{val/total*100:.1f}%）</h3>")
    if items:
        w("<table><thead><tr><th>代碼</th><th>名稱</th><th class='num'>股數</th><th class='num'>現價</th>")
        w("<th class='num'>市值</th><th class='num'>佔比</th><th class='num'>損益</th></tr></thead><tbody>")
        for h in sorted(items, key=lambda x: x["value"], reverse=True):
            wp = h["value"] / val * 100 if val else 0
            pc = "up" if h["pnl"] >= 0 else "down"
            w(f"<tr><td><b>{h['ticker']}</b></td><td>{h['name']}</td>")
            w(f"<td class='num'>{h['shares']:,}</td><td class='num'>{h['price']:.2f}</td>")
            w(f"<td class='num'>{h['value']:,}</td><td class='num'>{wp:.1f}%</td>")
            w(f"<td class='num {pc}'>{h['pnl']:+,} ({h['pnl_pct']:+.1f}%)</td></tr>")
        w("</tbody></table>")
w("</div>")

# 3b. 基金明細（鉅亨基金）— 支援扁平/嵌套結構
_fb = snap.get("funds_breakdown", {})
if _fb:
    # 展平嵌套結構 {群組: {name: val}} → {name: val}（跳過小計）
    _fb_flat = {}
    for _fn, _fv2 in _fb.items():
        if isinstance(_fv2, dict):
            for _sn, _sv in _fv2.items():
                if _sn in ("小計", "匯率調整", "note") or not isinstance(_sv, (int, float)):
                    continue
                _fb_flat[f"{_fn}-{_sn}"] = _sv
        elif isinstance(_fv2, (int, float)):
            _fb_flat[_fn] = _fv2
    _fb = _fb_flat
    w("<div class='card'><h2>📦 基金穿透（鉅亨基金帳戶）</h2>")
    w("<table><thead><tr><th>基金名稱</th><th class='num'>市值</th><th>穿透分類</th><th>成分拆分</th></tr></thead><tbody>")
    _fund_tw = _fund_us = _fund_def = _fund_cash = 0
    for _fn, _fv2 in sorted(_fb.items(), key=lambda x: x[1], reverse=True):
        _split = "整筆"
        if "富達全球動能多元" in _fn:
            # 成分穿透（月報 2026/6/30）：股 80.75 / 債 14.03 / 現 5.21（現金併入美股，不污染現金桶）
            _split = f"🌎 美股 {round(_fv2*0.8596):,} (85.96% 含現金5.21%)<br>📈 債券 {round(_fv2*0.1403):,} (14.03%)"
        elif "聯博全球多元收益" in _fn:
            # 成分穿透（2026-09-01 統一：8/24 月報真值 股38.63/債61.37，與第一金 FA81 同口徑 — 原硬編碼 55/45 修正）
            _ab_c = (snap.get("fund_components_09", {}).get("聯博全球多元AD", {}) or {})
            _ab_b = float(_ab_c.get("債", 0.6137)); _ab_e = float(_ab_c.get("股", 0.3863))
            _split = f"📈 債券 {round(_fv2*_ab_b):,} ({_ab_b*100:.0f}%)<br>🌎 美股 {round(_fv2*_ab_e):,} ({_ab_e*100:.0f}%)<br><span style='font-size:11px;color:#94a3b8'>科技 2.5%</span>"
        elif "貝萊德智慧數據收益成長基金B11美元" in _fn or "貝萊德智慧數據收益成長" in _fn:
            # 2026-09-13 使用者核定（INC-165）：B11 顯示成分拆分
            _b11_eq, _b11_br, _b11_cs = 0.6258, 0.3265, 0.0477
            _split = f"🛡️ 防守型 {round(_fv2*(_b11_eq+_b11_cs)):,} ({round((_b11_eq+_b11_cs)*100,1)}% 含現金)<br>📈 債券 {round(_fv2*_b11_br):,} ({round(_b11_br*100,1)}%)"
            _cat = "🛡️ 防守型"; _fund_def += _fv2 # 這裡的 _fund_def += _fv2 僅用於最下面的合計行，不影響實際五桶比例
        if "台新美日台" in _fn or "貝萊德" in _fn or "安聯AI" in _fn or "聯博" in _fn or "摩根" in _fn or "M&G" in _fn or "安聯收益成長" in _fn or "富達" in _fn:
            _cat = "🌎 美股"; _fund_us += _fv2
        elif "0050連結" in _fn or "統一奔騰" in _fn or "路博邁" in _fn or "安聯台灣科技" in _fn or "元大台灣卓越50" in _fn:
            # 2026-08-13 修正：路博邁台灣5G/安聯台灣科技是台股基金
            _cat = "TW 台股"; _fund_tw += _fv2
        elif any(_k in _fn for _k in ["台中銀台灣優息", "國泰台灣高股息", "元大台灣高股息", "高股息ETF連結"]):
            _cat = "🛡️ 防守型"; _fund_def += _fv2
        elif "貨幣" in _fn:
            _cat = "💵 現金類"; _fund_cash += _fv2
        else:
            _cat = "TW 台股"; _fund_tw += _fv2
        w(f"<tr><td style='max-width:180px'>{_fn}</td><td class='num'>{_fv2:,}</td><td>{_cat}</td><td style='font-size:12px'>{_split}</td></tr>")
    w(f"<tr style='border-top:2px solid #3b82f6;font-weight:700'><td>合計</td><td class='num'>{snap.get('fund_market', sum(_fb.values())):,}</td>")
    w(f"<td>TW 台股 {_fund_tw:,} + 🌎 美股 {_fund_us:,} + 🛡️ 防守型 {_fund_def:,} + 💵 現金類 {_fund_cash:,}</td><td></td></tr>")
    w("</tbody></table></div>")

# 4. Insurance（成分動態顯示，2026-08-04 改：不再硬編碼）
w("<div class='card'><h2>🏦 保險穿透（含成分）</h2>")
w("<table><thead><tr><th>項目</th><th class='num'>金額</th><th>穿透分類</th></tr></thead><tbody>")
_bond_ratio = {"安聯收益成長": 0.35, "M&G入息": 0.55, "安聯AI收益成長": 0.50, "PIMCO收益增長": 0.48, "摩根多重收益": 0.45, "貝萊德世界黃金基金A10美元(總報酬穩定配息)": 0, "貝萊德世界健康科學基金A10美元(總報酬穩定配息)": 0}
_ins_brk = snap.get("insurance_breakdown", {})
for _pol, _pfunds in [("安聯保單A", _ins_brk.get("policy_a_funds", {})), ("安聯保單B", _ins_brk.get("policy_b_funds", {}))]:
    _ps = sum(v for v in _pfunds.values())
    w(f"<tr><td><b>{_pol}</b></td><td class='num'>{_ps:,}</td><td></td></tr>")
    for _fn_orig, _fv in sorted(_pfunds.items(), key=lambda x: -x[1]):
        _fn_display = _fn_orig
        _cls = ""
        if "貝萊德世界科技A10" in _fn_orig or "貝萊德科技" in _fn_orig:
            _cls = "美股 100%"
        elif "黃金基金" in _fn_orig or "黃金" in _fn_orig:
            _fn_display = f"黃金投資 ({_fn_orig})"
            _cls = "黃金 100%"
        elif "健康科學基金" in _fn_orig or "健康科學" in _fn_orig:
            _fn_display = f"健康科學投資 ({_fn_orig})"
            _cls = "健康科學 100%"
        elif any(_k in _fn_orig for _k in ("元大台灣高股息", "台中銀台灣優息", "國泰台灣高股息", "高股息ETF連結")):
            # 2026-10-07：台幣計價台股基金（官方揭露：台灣 91.24%／國外 0.00%）→ 防守型配息桶，
            # 不得顯示為美股（原本落到下方 else 印「美股 100%」）
            _cls = "台股 100%（台幣計價，無美股）→ 防守型配息桶"
        elif any(_k in _fn_orig for _k in ("0050連結", "統一奔騰", "路博邁台灣5G", "路博邁5G", "安聯台灣科技", "元大台灣卓越50")):
            _cls = "台股 100% → 台股市值型桶"
        else:
            _br = _bond_ratio.get(_fn_orig, 0.5)
            _cls = f"債券 {_br*100:.0f}% / 美股 {(1-_br)*100:.0f}%"
        w(f"<tr style='padding-left:20px;font-size:12px;color:#6e6e73'><td>　{_fn_display}</td><td class='num'>{_fv:,}</td><td>{_cls}</td></tr>")
_fj_v = (snap.get("firstjin_detail", {}).get("base_value_before_dividend")
         or snap.get("firstjin_current_value") or 0)   # 2026-10-10：移除寫死退路 1,992,265
_fj_name = (snap.get("firstjin_detail", {}).get("current_fund", {}).get("name")
            or snap.get("firstjin_fund_name", "FA81 聯博全球多元收益AD月配(美元)"))
_fj_ratios = (snap.get("firstjin_detail", {}).get("current_fund", {}).get("穿透比率", {})) or {}
_fj_code = (snap.get("firstjin_detail", {}).get("current_fund", {}) or {}).get("code") or ""
_fj_br = float(_fj_ratios.get("債券", 0.55))
_fj_er = float(_fj_ratios.get("股票", 0.45))
w(f"<tr><td><b>第一金{_fj_code}（{_fj_name[:32]}…）</b></td><td class='num'>{_fj_v:,}</td><td>債券 {_fj_br*100:.0f}% / 美股 {_fj_er*100:.0f}%</td></tr>")
w(f"<tr style='border-top:2px solid #3b82f6;font-weight:700'><td>保險合計</td><td class='num'>{ins:,}</td><td></td></tr>")
w("</tbody></table>")
w(f"<p style='font-size:12px;color:#64748b;margin-top:8px'>成分債券比例：安聯收益成長 35% / M&G入息 55% / 安聯AI收益成長 50% / PIMCO收益增長 48%／摩根多重收益 45%／貝萊德世界科技 100% 美股／貝萊德世界黃金基金A10美元(總報酬穩定配息) 100% 黃金／貝萊德世界健康科學基金A10美元(總報酬穩定配息) 100% 健康科學；第一金（{_fj_name}）債券 {_fj_br*100:.0f}%／美股 {_fj_er*100:.0f}%（依 snapshot 第一金 current_fund 穿透比率；INC-219 改為動態，原為寫死之舊基金與比率）</p>")
w("</div>")

# 5. Calculation methodology
w("<div class='card'><h2>🧮 計算方式說明</h2>")
w("<div class='callout'>")
w("<b>📐 穿透公式</b><br><br>")
w("<b>Step 1：分類證券</b><br>")
w("台股 = 0050 + 006208 + 009816（國內市值型 ETF）<br>")
w("美股 = 00646 + 009823 + 009824（美股/全球型 ETF）<br>")
w("防守型 = 00878 + 00713 + 0056 + 00919 + 00918 + 00888（高股息低波動）<br>")
w("債券 = 00983D（主動式投等債）<br>")
w("現金 = Moneybook 銀行帳戶總和（排除信用卡）<br><br>")
w("<b>Step 2：穿透保險基金</b><br>")
w("安聯A+B 子基金，依鉅亨晨星真值債券權重拆解（2026/6/30）：<br>")
w("• 安聯收益成長 → 32% 債券 / 68% 美股（晨星 32.07%）<br>")
w("• 摩根JPM多重收益 → 47% 債券 / 53% 美股（晨星 46.69%，8/14 取代 M&G/安聯AI）<br>")
w("• PIMCO收益增長 → 48% 債券 / 52% 美股（有效權重，2026/3 資產配置）<br>")
w("• 貝萊德A10 → 100% 美股<br>")
w(f"• 第一金{_fj_code}（{_fj_name[:24]}）→ 債券 {_fj_br*100:.0f}% / 美股 {_fj_er*100:.0f}%（依 snapshot current_fund 穿透比率／fund_components_09；9/16 FJ33→M&G 生效）<br>")
w("• （安聯AI收益成長 50% — 2026-08-14 已轉出，保留僅供回溯；M&G入息 55% 現仍持有於安聯A/B 與第一金）<br><br>")
w("<b>Step 3：匯總</b><br>")
w("台股 = 證券台股 ＋ 保險台股部位（台幣計價台股基金，2026-10-07 起）<br>")
w("美股 = 證券美股 + 保險美股穿透<br>")
w("防守型 = 證券防守型（第一金已拆股債，不再整筆防守）<br>")
w("債券 = 證券債券 + 保險債券穿透<br>")
w("現金 = Moneybook 銀行現金<br><br>")
w(f"<b>📌 穿透分母 = {total:,} TWD</b><br>")
w("（不含不動產，因不參與流動性配置）")
w("</div></div>")

# 6. Strategy（動態：依修正後缺口產生，2026-08-04 改，禁止硬編碼）
_tw_gap = actual_pct["台股市值型成長"] - targets_map["台股市值型"]
_us_gap = actual_pct["美股市值型成長"] - targets_map["美股市值型"]
_def_gap = actual_pct["防守型配息"] - targets_map["配息型"]
_bc_gap = actual_pct["債券"] + actual_pct["現金/安全網"] - targets_map["債券型"] - targets_map["現金"]
w("<div class='card'><h2>🧓 再平衡策略建議</h2>")
w("<table><thead><tr><th>優先</th><th>動作</th><th>理由</th></tr></thead><tbody>")
if _tw_gap < -2:
    w(f"<tr><td><span class='tag under'>P0</span></td><td>台股市值型補碼 {_tw_gap:+.1f}pp</td><td>逢低分批買 0050/006208/009816（缺口最大）</td></tr>")
if _us_gap > 2:
    w(f"<tr><td><span class='tag over'>P1</span></td><td>美股減碼 {_us_gap:+.1f}pp</td><td>逢反彈分批減碼美股科技</td></tr>")
if _def_gap < -2:
    w(f"<tr><td><span class='tag under'>P2</span></td><td>防守型補碼 {_def_gap:+.1f}pp</td><td>加 00878/00713 抗波動</td></tr>")
else:
    w(f"<tr><td><span class='tag good'>P2</span></td><td>防守型已達標（{actual_pct['防守型配息']:.1f}% vs 目標 {targets_map['配息型']}%）</td><td>維持 00878/00713/00919，不需大補</td></tr>")
if _bc_gap > 2:
    w(f"<tr><td><span class='tag over'>P3</span></td><td>債券+現金減碼 {_bc_gap:+.1f}pp</td><td>超標資金轉向台股市值型</td></tr>")
w("</tbody></table></div>")

# 4.5 ETF 風險評估（2026-08-04 新增：人多的地方有危險）
w("<div class='card'><h2>⚠️ ETF 風險評估</h2>")
w("<table><thead><tr><th>族群</th><th class='num'>市值</th><th class='num'>佔證券</th><th>風險標記</th></tr></thead><tbody>")
_sec_t = snap.get("securities_total_market_value", 1)
_hd = {h.get("ticker"): h.get("value", 0) for h in snap.get("securities", {}).get("holdings", [])}
_def_t = sum(v for t, v in _hd.items() if t in ("00878", "00713", "0056", "00919", "00918", "00888"))
_tw_t = sum(v for t, v in _hd.items() if t in ("0050", "006208", "009816", "00981A", "00984A"))
_us_t = sum(v for t, v in _hd.items() if t in ("00646", "009823", "009824"))
_bd_t = _hd.get("00983D", 0)
# 2026-12-06：個股層改讀穿透引擎（原本寫死「台積電權重 ~50-57%」與「~367 萬」兩個人工估算值）
try:
    import holdings_penetration as _hp_mod
    _hpr = _hp_mod.run(snap)
    _items = _hp_mod.resolve_amounts(snap)
    def _tick_sum(_ticks):
        _tot = 0.0
        for _it in _items.values():
            for _h in (_it.get("top_holdings") or []):
                if str(_h.get("ticker")) in _ticks:
                    _tot += float(_it.get("amount") or 0) * float(_h.get("weight") or 0) / 100.0
        return _tot
    _ta = float(snap.get("total_assets") or 1)
    _tsm = _tick_sum(("2330", "TSM"))      # 台積電現貨＋ADR（兩者同一家公司）
    _nvda = _tick_sum(("NVDA",))
    _tsm_pct = _tsm / _ta * 100
    _nvda_pct = _nvda / _ta * 100
    _dup = (_hpr.get("overlap") or {}).get("重複持股") or []
    _top_dup = "、".join(f"{x.get('name')} {float(x.get('twd') or 0)/1e4:.0f}萬" for x in _dup[:3])
except Exception as _e:
    _hpr = None
    _tsm = _nvda = _tsm_pct = _nvda_pct = 0.0
    _top_dup = f"（穿透引擎不可用：{type(_e).__name__}）"
w(f"<tr><td>🔴 高股息族群</td><td class='num'>{_def_t:,}</td><td class='num'>{_def_t/_sec_t*100:.1f}%</td><td>擁擠+成分重疊（00878/0056/00919 前十大同籃）</td></tr>")
w(f"<tr><td>🟡 台股市值</td><td class='num'>{_tw_t:,}</td><td class='num'>{_tw_t/_sec_t*100:.1f}%</td><td>台積電 {_tsm_pct:.1f}%（間接持有 {_tsm:,.0f}）</td></tr>")
w(f"<tr><td>🟢 美股</td><td class='num'>{_us_t:,}</td><td class='num'>{_us_t/_sec_t*100:.1f}%</td><td>009824 100% 科技</td></tr>")
w(f"<tr><td>🟢 債券</td><td class='num'>{_bd_t:,}</td><td class='num'>{_bd_t/_sec_t*100:.1f}%</td><td>低風險</td></tr>")
w("</tbody></table>")
w(f"<p style='font-size:12px;color:#64748b'>⚠️ 個股層穿透（動態計算，資料源＝各 ETF／基金最新前十大）：台積電 <strong>{_tsm:,.0f}（總資產 {_tsm_pct:.1f}%）</strong>、輝達 <strong>{_nvda:,.0f}（{_nvda_pct:.1f}%）</strong>，兩者同屬 AI 供應鏈、非分散。重複持股前三大：{_top_dup}。單一持股再跌 10% 對總資產影響：台積電 {-_tsm*0.1:,.0f}、輝達 {-_nvda*0.1:,.0f}。</p>")
w("<p style='font-size:12px;color:#64748b'>🚨 行動建議：00919/00918 停加碼（平準金+重疊度最高）；高股息族群不新增資金；00878 續持（建倉計畫內）；新資金優先現金/債券/00713 低波。</p>")
w("</div>")

# ===== 重疊與風險（獨立區塊，頂部按鈕跳轉）=====
_sg = (_hpr or {}).get("similar_groups") or {}
_ov = (_hpr or {}).get("overlap") or {}
_grp = _sg.get("群組") or []
_dup = _ov.get("重複持股") or []
if _grp or _dup:
    _newest = _ov.get("最新資料日") or ""
    _oldest = _ov.get("最舊資料日") or ""
    _same_t = _ov.get("時點是否一致")
    w("<div class='card' id='s-overlap' style='border-left:4px solid #f59e0b'>")
    w("<h2>🔁 重疊與風險（同質商品／重複持股）</h2>")
    w(f"<p class='meta'>判讀原則：商品名稱不同，穿透後指向同一批股票 → 群內金額<b>不可</b>視為分散。"
      f"持股資料時點 {_newest}（最舊 {_oldest}）"
      f"{'，時點一致' if _same_t else '，⚠️ 時點不一致，權重僅供相對比較'}</p>")
    w("<h3 style='margin:14px 0 6px;font-size:14px'>① 同質商品群（買了幾個包裝，其實同一批股票）</h3>")
    w("<table><thead><tr><th>群組</th><th class='num'>商品數</th><th class='num'>群金額</th>"
      "<th class='num'>佔總資產</th><th>群內共同持股（前 3）</th></tr></thead><tbody>")
    for _g in _grp:
        _top = "、".join(f"{x['name']} {x['twd']/1e4:.0f}萬（{x['在幾檔']}檔）"
                         for x in (_g.get("共同持股") or [])[:3]) or "—"
        w(f"<tr><td>{_g['群組']}</td><td class='num'>{_g['商品數']}</td>"
          f"<td class='num'>{_g['群金額']:,.0f}</td><td class='num'>{_g['群金額']/_ta*100:.1f}%</td>"
          f"<td style='font-size:12px'>{_top}</td></tr>")
    w("</tbody></table>")
    w("<h3 style='margin:16px 0 6px;font-size:14px'>② 個股重複持有 TOP 8（同一檔股票被幾個商品包裝）</h3>")
    w("<table><thead><tr><th>個股</th><th class='num'>穿透金額</th><th class='num'>佔總資產</th>"
      "<th class='num'>持有商品數</th><th>主要載體</th></tr></thead><tbody>")
    for _x in _dup[:8]:
        _src = "、".join(f"{d['product']} {d['amount']/1e4:.0f}萬" for d in (_x.get("明細") or [])[:3])
        w(f"<tr><td>{_x['name']}（{_x['ticker']}）</td><td class='num'>{_x['twd']:,.0f}</td>"
          f"<td class='num'>{_x['twd']/_ta*100:.2f}%</td><td class='num'>{_x.get('持有商品數', 0)}</td>"
          f"<td style='font-size:12px'>{_src}</td></tr>")
    w("</tbody></table>")
    # ③ 降風險與去重：由數據生成（不含自動交易、不取代裁決）
    _big = max(_grp, key=lambda g: g.get("群金額") or 0) if _grp else None
    _bul = []
    if _big:
        _bul.append(f"<b>最大同質群＝{_big['群組']}</b>（{_big['商品數']} 檔、{_big['群金額']:,.0f}、"
                    f"{_big['群金額']/_ta*100:.1f}%）→ 新資金<b>不再投入同群</b>；要減碼從群內「權重最大那一檔」下手，"
                    f"不是每檔各減一點（各減一點＝成本翻倍、效果相同）。")
    if _tsm_pct:
        _bul.append(f"<b>台積電 {_tsm:,.0f}（{_tsm_pct:.1f}%）分散在 {next((x.get('持有商品數', 0) for x in _dup if x.get('ticker') == '2330'), 0)} 個商品</b>"
                    f"→ 想降台積電不必賣 5 檔 ETF，賣掉「重疊度最高的那一檔」效果最直接；"
                    f"跌 10% 對總資產影響 {-_tsm*0.1:,.0f}（{-_tsm_pct*0.1:.2f}pp）。")
    if _nvda_pct:
        _bul.append(f"<b>輝達 {_nvda:,.0f}（{_nvda_pct:.1f}%）＋台積電同屬 AI 供應鏈</b>"
                    f"→ 兩檔合計 {_tsm + _nvda:,.0f}（{(_tsm + _nvda)/_ta*100:.1f}%），"
                    f"不是兩個獨立風險；評估集中度時要看合計，不是分開看。")
    if _bul:
        w("<h3 style='margin:16px 0 6px;font-size:14px'>③ 去重與降風險（依現值生成，非交易指令）</h3>")
        w("<ul style='font-size:13px;line-height:1.75;padding-left:20px'>")
        for _b in _bul:
            w(f"<li>{_b}</li>")
        w("</ul>")
    w(f"<p class='meta'>口徑：同質群定義見 <code>data/similar_products.json</code>；"
      f"個股金額＝各商品市值 × 該股權重（只含已揭露前十大，未揭露部分不計 → 真實曝險只會更高）。</p>")
    w("</div>")

w("<p class='meta'>龍九控股 ｜ 穿透分析 v2.1<br>數據源: snapshot.json + calc_penetration</p>")
w("</body></html>")

out_path = BASE / f"penetration_report_{today}.html"
out_path.write_text("\n".join(lines), encoding="utf-8")
print(f"✅ {out_path.name} ({len(''.join(lines)):,} bytes)")

# 2026-12-25 修（CIO 復盤）：穿透產出事實入庫 — 原本只寫在 run_daily.main()，本檔不寫
# → 決策檔「資產穿透<日>」自動條目自 12/23 起斷點。去重鍵＝同日同任務，重跑安全。
try:
    from memory_helper import record_produced as _record_produced
    _record_produced("penetration", today)
except Exception as _me:  # noqa: BLE001
    print(f"⚠️ 穿透產出入庫失敗（不影響報告本體）：{_me}")

# 2026-12-24 修：hub_penetration.html 是唯一連到 penetration_report_<T>.html 的頁面，
# 但它只跟著 sync_all 重建 → 停在 12-22，當日報告沒有入口（線上 404 事故的上游）。
# 本檔是穿透報告的唯一寫入者，寫完順手重建 Hub：不新增腳本、不新增排程、不靠人手動跑。
try:
    import subprocess as _sp
    import sys as _sys
    _hub = _sp.run([_sys.executable, str(BASE / "build_hub_pages.py")],
                   capture_output=True, text=True, timeout=120, cwd=str(BASE))
    print(f"  Hub 中繼頁重建 rc={_hub.returncode}"
          + ("" if _hub.returncode == 0 else f"｜{(_hub.stdout or _hub.stderr or '').strip()[:160]}"))
except Exception as _e:  # noqa: BLE001
    print(f"⚠️ Hub 中繼頁重建異常（不影響穿透報告本體）：{_e}")
