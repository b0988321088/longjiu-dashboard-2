#!/usr/bin/env python3
"""tactical_table.py — 目標-對策對照表（P0-1）
從 snapshot 穿透資料產出結構化對策表（JSON + 表格文字）
供週報「資產架構調整指示卡」讀取。

對策邏輯：
- 偏離 ≤2pp：觀察（只寫日誌，不產生交易建議）
- 偏離 2-5pp：戰術觀察（記錄偏移，等資金流入再處理）
- 偏離 5-10pp：中等再平衡（計算調整金額，納入週報指示卡）
- 偏離 >10pp：大規模再平衡（優先等級拉高）
- US30Y >5.30%：整個 TAA 凍結，只保留觀察

輸出：tactical_table_{date}.json
"""
import json
from datetime import date
from pathlib import Path

BASE = Path(__file__).resolve().parent

# 各資產的策略對應（動作/標的/停止條件）
STRATEGY = {
    "台股市值型成長": {
        "action": "增持", "ticker": "00878/0050/006208",
        "note": "00878 每週1,000股建倉；0050 外資連2日買超才加碼",
        "stop": "回到目標區間內｜單筆>5萬停止（核貸前）",
        "freeze_on_us30y": False,
    },
    "美股市值型成長": {
        "action": "減碼", "ticker": "美股科技/00924/00646",
        "note": "8/4核貸後分批；單次≤20萬",
        "stop": "回到目標區間內｜US30Y防禦模式不加碼",
        "freeze_on_us30y": False,
    },
    "防守型配息": {
        "action": "增持", "ticker": "00878/00713/00919",
        "note": "美股減碼資金轉入；等資金流出止穩",
        "stop": "回到目標區間內",
        "freeze_on_us30y": False,
    },
    "債券": {
        "action": "維持", "ticker": "PIMCO/M&G/00983D",
        "note": "2026-08-24 裁示不做債梯：保單轉換 PIMCO M級120萬+M&G 115萬涵蓋債券需求；00983D底倉維持",
        "stop": "US30Y≥5.30%凍結新增；不做美元直債梯",
        "freeze_on_us30y": True,
    },
    "現金/安全網": {
        "action": "底線制", "ticker": "現金",
        "note": "2026-08-19裁示：只守70萬安全網，超額全部署收益資產（借款資金不囤現金）",
        "stop": "70萬底線不破",
        "freeze_on_us30y": False,
    },
}

def get_ladder(dev_pct: float) -> dict:
    """階梯式TAA判定（P0-2 共用）"""
    abs_dev = abs(dev_pct)
    if abs_dev <= 2:
        return {"level": "觀察", "priority": "P3", "trade": False,
                "desc": "僅寫入警示日誌，不產生交易建議"}
    if abs_dev <= 5:
        return {"level": "戰術觀察", "priority": "P2", "trade": False,
                "desc": "記錄偏移，等待資金流入再處理，不主動賣出調整"}
    if abs_dev <= 10:
        return {"level": "中等再平衡", "priority": "P1", "trade": True,
                "desc": "計算調整金額，納入週報指示卡"}
    return {"level": "大規模再平衡", "priority": "P0", "trade": True,
            "desc": "優先等級拉高，下週必須處理"}

def _dynamic_amount(snap: dict, asset: str, ladder: dict, dev: float, total: float) -> dict:
    """2026-08-24：DAA 金額全動態（不硬編碼）— 讀 snapshot 裁示/計畫/引擎狀態。
    債券：由基金經理人調整（PIMCO/M&G），不另建債梯（8/24 裁示）。
    台股/美股：讀 rebalance_plan_0819 核准額度；防守：合併口徑；現金：底線制。"""
    _rp = snap.get("rebalance_plan_0819", {}) or {}
    _rot = snap.get("rotation_recommendation", {}) or {}
    _dcm = snap.get("defensive_combined_metric", {}) or {}

    # 防守：合併口徑 ≥60% 或裁示凍結 → 0（呼叫端再覆寫動作）
    if asset == "防守型配息":
        if "凍結" in str(_dcm.get("裁示", "")) or float(_dcm.get("佔比", 0) or 0) >= 60:
            return {"金額": 0, "說明": f"合併 {_dcm.get('佔比',0)}% ≥60% 凍結"}
        return {"金額": round(abs(dev) / 100 * total), "說明": "合併未足，偏離×總資產"}
    # 現金：底線制 → 超額即待部署（金額 = 超額部分）
    if asset == "現金/安全網":
        # 2026-10-04 P0 延伸：原讀 cash_floor_rule.floor，但 snapshot 實鍵是 cash_floor
        # （無 floor 鍵）→ 恆落 700000 fallback，鍵名漂移被 fallback 永久掩蓋（INC-278 同型）。
        from sot_targets import cash_floor as _cf_fn   # 現金底線單一入口
        _floor = _cf_fn(snap)
        # 2026-09-29 使用者核准：超額＝可動用現金（扣指定清償款）− 底線；不得把還債款當可部署資金
        from sot_targets import restricted_cash as _rst_fn   # 單一實作（CIO minor3）
        _rst = _rst_fn(snap)
        _cash_excess = max(0, (snap.get("cash_total", 0) or 0) - _rst - _floor)
        return {"金額": _cash_excess,
                "說明": f"底線制：超額 {_cash_excess:,} 待部署（MMF 停泊）"
                        + (f"；另指定清償款 {_rst:,.0f} 不列可部署" if _rst else "")}
    # 債券：經理人調整（不建債梯，8/24 裁示）
    if asset == "債券":
        return {"金額": 0, "說明": "基金經理人調整（PIMCO/M&G/00983D），不另建債梯"}
    # 台股：讀 rebalance_plan 慢慢買額度（字串解析 or 數字）
    if asset == "台股市值型成長":
        _plan = str(_rp.get("台股慢慢買", _rp.get("台股", "")))
        import re as _re
        _m = _re.search(r"(\d+(?:\.\d+)?)\s*萬", _plan)
        if _m:
            return {"金額": round(float(_m.group(1)) * 10000), "說明": f"慢慢買額度（{_plan[:20]}）"}
        # rotation 交易計畫找台股標的
        for _p in (_rot.get("交易計畫", []) or []):
            if _p.get("金額", 0) > 0 and any(k in str(_p.get("產業", "")) for k in ["台股", "現金"]):
                return {"金額": int(_p.get("金額", 0)), "說明": "rotation 交易計畫"}
        return {"金額": 0, "說明": "慢慢買暫緩（PI 後恢復）"}
    # 美股：讀 rebalance_plan 減碼額度
    if asset == "美股市值型成長":
        _plan = str(_rp.get("美股減碼", _rp.get("美股", "")))
        import re as _re
        _m = _re.search(r"(\d+(?:\.\d+)?)\s*萬", _plan)
        if _m:
            return {"金額": round(float(_m.group(1)) * 10000), "說明": f"逢彈減碼（{_plan[:20]}）"}
        return {"金額": 200000, "說明": "逢彈減碼 ≤20萬/次（8/19 核准）"}
    return {"金額": 0, "說明": ""}

def build_table(snap: dict, us30y: float = None) -> dict:
    pen = snap.get("penetration", {})
    apct = pen.get("actual_pct", {})
    atwd = pen.get("actual_twd", {})
    targets = pen.get("targets", {})
    total = snap.get("total_assets", 0)

    # 2026-10-11 工單D：可接受範圍一律讀 SoT（snapshot.可接受範圍_pct），**禁止**自行 ±5pp；
    #   並偵測「目標 ∉ 自身範圍」的設定衝突 → 該桶 fail-closed（動作降為待裁示、金額 0）。
    #   使用者裁決：不得自行改目標或改範圍；不得把目標值敘述為「上限」。
    try:
        from sot_targets import acceptable_band as _ab_fn, band_conflicts as _bc_fn
        _bands = _ab_fn(snap)
        _conf = {c["桶"]: c for c in _bc_fn(snap)}
    except Exception as _e:                                    # noqa: BLE001
        _bands, _conf = {}, {}
        print(f"[WARN] 可接受範圍 SoT 不可得（{_e}）→ 目標區間留空，不自行推導")

    target_map = {
        "台股市值型成長": ("台股市值型", "台股市值型成長"),
        "美股市值型成長": ("美股市值型", "美股市值型成長"),
        "防守型配息": ("防守型配息", "防守型配息"),
        "債券": ("債券", "債券"),
        "現金/安全網": ("現金", "現金/安全網"),
    }

    # 2026-11-11（CIO 18:30 質疑③）：煞車門檻改讀 SoT 單一來源（thresholds_2026_0915.風險煞車.us30y_pct），
    #   不再寫死 5.30；且邊界改 ≥（原 `> 5.30` 在「剛好 5.30」時不凍結，與 allocation_alert 的 ≥ 不一致）。
    _brake = (snap.get("thresholds_2026_0915") or {}).get("風險煞車") or {}
    try:
        _brake_ln = float(_brake.get("us30y_pct", 5.30))
    except (TypeError, ValueError):
        _brake_ln = 5.30
    frozen = bool(us30y is not None and us30y >= _brake_ln)
    rows = []
    for asset, (tgt_key, pct_key) in target_map.items():
        tgt = targets.get(tgt_key, 0)
        cur = apct.get(pct_key, 0)
        cur_twd = atwd.get(pct_key, 0)
        dev = cur - tgt
        ladder = get_ladder(dev)

        # 2026-08-24：金額全動態（不硬編碼）— 從 snapshot 裁示/計畫/引擎狀態讀取
        _dyn = _dynamic_amount(snap, asset, ladder, dev, total)
        adj_amount = _dyn["金額"]
        _dyn_note = _dyn["說明"]

        strat = STRATEGY.get(asset, {})
        # 2026-08-24：防守合併口徑已足（≥60%）→ 承接凍結（覆蓋 -15.8pp 的誤導金額）
        if asset == "防守型配息":
            _dcm = snap.get("defensive_combined_metric", {}) or {}
            if "凍結" in str(_dcm.get("裁示", "")) or float(_dcm.get("佔比", 0) or 0) >= 60:
                action, trade, amount = "承接凍結", False, 0
                note = f"防守合併口徑 {_dcm.get('佔比', 0)}% ≥60% 已足 → 不增持（8/22 裁示）"
            else:
                action = strat.get("action", "觀察")
                trade = ladder["trade"]
                amount = adj_amount
                note = strat.get("note", "")
        # US30Y 凍結：債券類直接凍結；其他保留觀察
        elif frozen and strat.get("freeze_on_us30y"):
            action, trade, amount = "凍結", False, 0
            note = f"US30Y {us30y:.2f}% ≥ {_brake_ln:.2f}% → TAA凍結（只觀察）"
        elif frozen:
            action, trade, amount = "觀察(凍結期)", False, 0
            note = f"US30Y {us30y:.2f}% ≥ {_brake_ln:.2f}% 全域凍結，等解除"
        else:
            action = strat.get("action", "觀察")
            trade = ladder["trade"]
            amount = adj_amount
            note = strat.get("note", "")

        # 工單D：設定衝突（目標 ∉ 自身可接受範圍）→ fail-closed（不自動交易、金額 0、動作待裁示）
        _cfl = _conf.get(asset)
        if _cfl:
            action, trade, amount = "⛔ 設定衝突・待裁示", False, 0
            note = (_cfl["衝突"] + "｜來源：" + _cfl["來源"]
                    + "｜裁決前本桶自動交易 fail-closed（金額 0）")
        # 可接受範圍（SoT）：帶狀→「27~33%」；只有上限→「≤15%（硬上限）」；無真值→不推導
        _band = _bands.get(asset) or {}
        _lo, _hi = _band.get("下限"), _band.get("上限")
        if asset in ("現金/安全網", "現金", "cash"):
            # 裁示②（2026-10-02）：現金不設百分比範圍 → 不推導、不顯示帶狀（原本 ±5pp 假範圍）
            _band_txt = "—（現金不設百分比；裁示② 2026-10-02）"
        elif isinstance(_lo, (int, float)) and isinstance(_hi, (int, float)):
            _band_txt = f"{_lo:g}~{_hi:g}%"
        elif isinstance(_hi, (int, float)):
            _band_txt = f"≤{_hi:g}%（硬上限）"
        else:
            _band_txt = "無真值（不推導）"

        # 2026-11-11（CIO 18:30 建議 2）：煞車優先於一切動作階梯——最終後置守門。
        #   上面的「防守型配息」分支排在 frozen 之前，若合併口徑 <60% 會落到策略動作（增持），
        #   等於繞過煞車。這裡對「任何交易型動作」做最後一次的 no-op 覆寫，不依賴人腦記住順序。
        # 2026-12-01 補洞（B3/B4 實踩）：判斷條件原本只看 trade flag，但防守桶分支在「觀察」階梯
        #   會留下 action=增持、amount=77,754、trade=False 的組合 → 煞車期間畫面照樣出現「增持 77,754」
        #   （顯示誤導，下游也讀 建議動作）。改為「trade 為真 **或** 動作文字本身是交易指令」都覆寫。
        if frozen and (trade or any(_k in str(action) for _k in ("增持", "減碼"))):
            action, trade, amount = "觀察(凍結期)", False, 0
            note = (f"US30Y {us30y:.2f}% ≥ {_brake_ln:.2f}% 風險煞車優先於動作階梯"
                    f"（{_brake.get('優先於', '動作階梯與單桶硬上限')}）→ 只回報不動作")

        # 裁示②（2026-10-02）：落在可接受範圍內＝完全靜默 → 不得出現任何行動建議與金額
        #   2026-12-01 實踩：防守型配息（17.3% 落在 14~20%）與台股（12.6% 落在 9~15%）仍在
        #   「建議動作／精算金額」欄印出「增持 77,754／20,000」，違反靜默原則；金額來源是
        #   _dynamic_amount 的 rotation 計畫（該說明已寫進「觸發條件」，資訊不流失）。
        if (not frozen) and (_band.get("顯示行動") is False):
            action, trade, amount = "維持", False, 0
            note = "落在可接受範圍內 → 完全靜默（裁示② 2026-10-02）"

        rows.append({
            "資產分類": asset,
            "現況占比": round(cur, 1),
            "目標": tgt,
            "目標區間": _band_txt,
            "可接受範圍": _band_txt,
            "設定衝突": (_cfl["衝突"] if _cfl else ""),
            "目標註記": (f"⚠️ 設定衝突：{_cfl['衝突']}（{_cfl['來源']}）→ 待裁決；"
                         f"目標為中樞值，非上限" if _cfl else ""),
            "偏離pp": round(dev, 1),
            "階梯等級": ladder["level"],
            "優先級": ladder["priority"],
            "建議動作": action,
            "精算金額": amount,
            "觸發條件": (ladder["desc"] + "｜" + _dyn_note) if _dyn_note else ladder["desc"],
            # 工單D：衝突處置寫進「停止條件」（報告引用此欄）→ 下游看得見 fail-closed 原因
            "停止條件": ((strat.get("stop", "") + ("｜" if strat.get("stop") else "") + note)
                        if _cfl else strat.get("stop", "")),
            "是否交易": trade,
        })

    # 2026-08-24：產業/衛星動態（使用者要求：DAA 依市場狀況調整比例，如增加黃金/健康）
    _sat = []
    try:
        _rot = snap.get("rotation_recommendation", {}) or {}
        for _x in (_rot.get("全產業", []) or []):
            if _x.get("動作") and _x.get("動作") != "維持現況":
                _sat.append({
                    "產業": _x.get("產業", ""),
                    "現況": _x.get("現況", 0),
                    "目標": _x.get("目標"),
                    "資金分數": _x.get("資金分數", 0),
                    "動作": _x.get("動作", ""),
                    "標的": "、".join(_x.get("標的", []) or []) or "—",
                })
        # 黃金衛星：讀機構雷達（COT 黃金 🟢 → 00635U 建議）— 使用者「增加黃金」
        _radar = {}
        try:
            import json as _j
            _radar = _j.loads((Path(__file__).resolve().parent / "radar_state.json").read_text(encoding="utf-8"))
        except Exception:
            _radar = snap.get("radar_state", {}) or {}
        _gold_sig = ""
        for _sig in (_radar.get("signals", []) or []):
            if "黃金" in str(_sig):
                _gold_sig = str(_sig)
        if _gold_sig:
            _cot_g = ((_radar.get("data", {}) or {}).get("cot", {}) or {}).get("contracts", {}).get("黃金", {})
            if not _cot_g:
                _cot_g = (_radar.get("cot", {}) or {}).get("contracts", {}).get("黃金", {})
            _gold_net = _cot_g.get("net", 0)
            _gold_d = "🟢 順勢（COT 淨多單週增）" if _gold_sig == "黃金" else f"⚪ {_gold_sig}"
            _sat.append({
                "產業": "黃金衛星",
                "現況": None, "目標": 5, "資金分數": 1,
                "動作": _gold_d + f"（COT 淨多 {_gold_net:,}）",
                "標的": "00635U（PI 後分批 40/30/20，單次≤20萬）",
            })
    except Exception:
        pass

    # ── 2026-09-05 觀望 gate 覆寫（使用者裁示：質押到位 + 9/11 CPI / 9/16 FOMC 前全面不投入）──
    # pending_decisions 的「升息警戒決策」在 ⏳ 觀望中 → 買進類動作全部凍結為觀望
    try:
        import json as _j2
        _pd = _j2.loads((Path(__file__).resolve().parent / "pending_decisions.json").read_text(encoding="utf-8"))
        _gate_on = any(
            ("升息警戒" in str(e.get("title", "")) and ("⏳" in str(e.get("status", "")) or "觀望" in str(e.get("status", ""))))
            for e in (_pd if isinstance(_pd, list) else [])
        )
    except Exception:
        _gate_on = False
    if _gate_on:
        _GATE_NOTE = "9/5 觀望 gate：9/16 FOMC 定調前不投入（gate 解除後自動恢復原節奏）"
        for _r in rows:
            _a = str(_r.get("建議動作", ""))
            if any(_b in _a for _b in ("增持", "加碼", "買進", "承接")):
                _r["建議動作"] = "⏸️ 觀望(gate)"
                _r["精算金額"] = 0
                _r["是否交易"] = False
                _r["觸發條件"] = str(_r.get("觸發條件", "")) + "｜" + _GATE_NOTE
            elif "現金" in str(_r.get("資產分類", "")):
                _r["建議動作"] = "底線制·乾粉保留"
                _r["精算金額"] = 0
                _r["觸發條件"] = "超額乾粉保留，等 gate 解除後優先醫療保健｜" + _GATE_NOTE

    return {
        "date": date.today().isoformat(),
        "us30y": us30y,
        "frozen": frozen,
        "rows": rows,
        "衛星動態": _sat,
        "summary": {
            "觀察": sum(1 for r in rows if r["階梯等級"] == "觀察"),
            "戰術觀察": sum(1 for r in rows if r["階梯等級"] == "戰術觀察"),
            "中等再平衡": sum(1 for r in rows if r["階梯等級"] == "中等再平衡"),
            "大規模再平衡": sum(1 for r in rows if r["階梯等級"] == "大規模再平衡"),
        },
        # 專業投資人二策略管控（snapshot professional_investor）
        "professional_investor": _pi_payload(snap),
    }

def _pi_payload(snap: dict) -> dict:
    """PI 雙軌 payload — 委派 pi_card.pi_payload（唯一計算點；禁在此重複組公式）。"""
    import pi_card as _pic
    return _pic.pi_payload(snap)


def to_markdown(table: dict) -> str:
    """輸出週報可讀的 Markdown 表格（含視覺進度條）"""
    lines = ["| 資產分類 | 進度視覺 | 現況% | 目標 | 可接受範圍 | 偏離pp | 動作 | 精算金額 | 階梯 |",
             "|---|---|---|---|---|---|---|---|---|"]
    for r in table["rows"]:
        # 視覺進度條：現況/目標比例（滿 20 格）
        _bar_len = max(1, min(20, int(abs(r["現況占比"]) / max(r["目標"], 1) * 20)))
        _bar = "█" * _bar_len + "░" * (20 - _bar_len)
        lines.append(
            f"| {r['資產分類']} | `{_bar}` | {r['現況占比']}% | {r['目標']}% | "
            f"{r.get('可接受範圍', '—')} | "
            f"{r['偏離pp']:+.1f} | {r['建議動作']} | {r['精算金額']:,} | "
            f"{r['階梯等級']} |"
        )
        # 2026-10-11 工單D：設定衝突（目標 ∉ 自身範圍）必須逐列揭露——不得只標一張卡
        if r.get("目標註記"):
            lines.append(f"| ⚠️ |  |  |  |  |  | {r['目標註記']} |  |  |")
    # 專業投資人（PI）雙軌狀態卡｜使用者 2026-10-04 裁決：財力軌 vs 資格軌分離
    _pi = table.get("professional_investor", {}) or {}
    if _pi.get("error"):
        lines.append("")
        lines.append("**🎫 專業投資人（PI）｜雙軌狀態卡**")
        lines.append(f"- ⛔ PI 資料缺真值（{_pi['error']}）→ 拒絕顯示任何數字（fail-closed）")
        return "\n".join(lines)
    pi = _pi.get("record", {}) or {}
    if pi:
        lines.append("")
        lines.append("**🎫 專業投資人（PI）｜雙軌狀態卡（零槓桿預設）**")
        lines.append(f"- 資格軌：申請 {pi.get('application_status', '—')}｜核准 {pi.get('approval_status', '—')}｜Lombard 硬鎖 {'🔓 已解除' if _pi['approved'] else '🔒 鎖定'}")
        _prd = float(_pi.get("pending_receivables_twd") or 0)
        _prd_txt = f"（口徑＝證券＋基金＋保單＋現金；不含待確認應收 {_prd:,.0f}，該筆尚未回到任何科目）" if _prd else ""
        lines.append(f"- 財力軌（系統內部 readiness proxy，非機構最終認定）：{_pi['proxy_twd']:,.0f} ／ 門檻 {_pi['threshold_twd']:,.0f}{_prd_txt}｜缺口 {_pi['gap_twd']:,.0f}｜{'✅ 達標' if _pi['meets_financial_threshold'] else '🔴 未達'}")
        lines.append("- ⚠️ 財力達標 ≠ 已核准：門檻僅為送件條件之一（另涉書面申請、專業知識與交易經驗、機構合理調查）")
        _fo = pi.get("force_order", [])
        if isinstance(_fo, list) and _fo:
            lines.append(f"- 強制順序：{' > '.join(_fo[:2])}")
        _mt = pi.get("macro_triggers", {})
        if _mt:
            lines.append(f"- 🔴 宏觀紅線：30Y美債 >5.20% → {_mt.get('警戒線_5.20','停止新增長債/平衡基金')}")
            lines.append("- 🟢 友善線：<4.80% 才可評估小槓桿（需高息負債全清+現金≥300萬+擔保≤4成）")
        _fb = pi.get("forbidden", [])
        if isinstance(_fb, list) and _fb:
            lines.append(f"- ⛔ 禁止：{'；'.join(_fb[:2])}")
        # Lombard 橋接還貸（若已定義）
        _lb = pi.get("lombard_bridge", {}) or {}
        if _lb:
            lines.append(f"- 🔁 Lombard橋接：{_lb.get('business_logic','')}")
            _lb_hl = _lb.get("hard_limits", [])
            if isinstance(_lb_hl, list) and _lb_hl:
                lines.append(f"- 🔒 硬性限制：{_lb_hl[0]}；{_lb_hl[1]}")
                if len(_lb_hl) > 2:
                    lines.append(f"   {_lb_hl[2]}")
                    if len(_lb_hl) > 3:
                        lines.append(f"   {_lb_hl[3]}")
            _cw = _lb.get("carry_trade_warning", {}) or {}
            if _cw:
                lines.append(f"- ⚠️ 套利警告：{_cw.get('summary','')}（{_cw.get('positioning','')}）")
                _ag = _cw.get("activation_gates", [])
                if isinstance(_ag, list) and _ag:
                    lines.append(f"- 🔓 開啟門檻（全要達成）：{'；'.join(_ag)}")
            _su = _lb.get("suitable_scenarios", [])
            if isinstance(_su, list) and _su:
                lines.append(f"- ✅ 適合情境：{_su[0][:60]}；{_su[1][:50]}")
            _fb2 = _lb.get("forbidden_scenarios", [])
            if isinstance(_fb2, list) and _fb2:
                lines.append(f"- ⛔ 禁止情境：{_fb2[0][:55]}；{_fb2[1][:50]}")
            _mg = _lb.get("mandatory_gates", [])
            if isinstance(_mg, list) and _mg:
                lines.append(f"- 🔒 強制門檻：{'；'.join(_mg)}")
                lines.append(f"- 🚨 {_lb.get('red_alert_rule','任一不滿足→週報紅色警示，禁止執行')}")
        lines.append(f"- ⚠️ 風險警示：{pi.get('risk_warning', '專業投資人不受金融消保法保障')}")
    return "\n".join(lines)

def main():
    snap = json.loads((BASE / "snapshot.json").read_text(encoding="utf-8"))
    us30y = None
    try:
        st = json.loads((BASE / "us30y_state.json").read_text(encoding="utf-8"))
        us30y = st.get("last_rate")
    except Exception:
        pass
    table = build_table(snap, us30y)
    out = BASE / f"tactical_table_{date.today().isoformat()}.json"
    out.write_text(json.dumps(table, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"✅ 對策表產出: {out.name}")
    print(f"   US30Y: {us30y} | 凍結: {table['frozen']}")
    print(f"   階梯分布: {table['summary']}")
    print()
    print(to_markdown(table))

if __name__ == "__main__":
    main()
