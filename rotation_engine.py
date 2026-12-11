# -*- coding: utf-8 -*-
"""rotation_engine.py — Phase 3 產業輪動引擎（2026-08-22）
把「產業資金流向（Phase 2 雷達）」×「GICS 產業分布缺口（Phase 1）」結合成輪動建議：
資金流入 + 產業低配 → 乾粉優先吸納；資金流出 + 超配/貼近紅線 → 避開。

輸入：snapshot.industry_penetration + radar_state.sector_flow
輸出：snapshot.rotation_recommendation（儀表板/日報/週六再平衡讀）
"""
import json
import re
from datetime import date, datetime
from pathlib import Path
from sot_targets import (sot_monthly_expense, sot_monthly_income,  # INC-270 月支出／月收入單一入口
                         cash_floor as _cf_fn)  # 2026-10-04 P0延伸：現金底線單一入口

BASE = Path(__file__).parent.resolve()
TODAY = date.today().isoformat()

# GICS 產業目標（防禦缺口補強口徑，8/22 定版）
GICS_TARGETS = {
    "資訊科技": {"目標": None, "紅線": 30.0, "note": "紅線制：>30% 凍結"},
    "金融": {"目標": 8.0, "note": "穩健防守"},
    "醫療保健": {"目標": 8.0, "note": "防禦缺口補強"},
    "核心消費": {"目標": 5.0, "note": "防禦缺口補強"},
    "公用事業": {"目標": 3.0, "note": "防禦缺口補強"},
    "不動產": {"目標": 0.0, "note": "實體不動產 3,401萬 已超配（佔含不動產總資產 56%）— REITs 不建議加碼"},
    "非核心消費": {"目標": 5.0, "note": ""},
    "工業": {"目標": 5.0, "note": ""},
    "通訊服務": {"目標": 4.0, "note": ""},
    "原物料": {"目標": 3.0, "note": ""},
    "能源": {"目標": 2.0, "note": "石油 Locked（COT 紅燈）"},
}

# 台股資金桶 → GICS 近似映射
# ⚠️ 2026-09-21 治本：移除「高股息防禦 → 金融」映射（原本把 00878/0056/0073… ETF 賣壓
#    整包算成「金融股賣壓」，是金融資金分數常年偏負的主因；實測 9/21 高股息 -43百萬
#    直接把台股金融桶 +74,721 的買超抵銷成負分 → 金融每週被列「避開」）。
#    ETF 賣壓改由 rec["ETF資金"] 獨立呈現，不計入產業資金分數。
TW_FLOW_TO_GICS = {
    "科技": "資訊科技", "台積電": "資訊科技", "通訊服務": "通訊服務",
    "金融": "金融", "生技醫療": "醫療保健",
    "食品": "核心消費", "塑化": "原物料", "鋼鐵": "原物料", "原物料避險": "原物料",
    "能源": "能源", "汽車": "非核心消費", "百貨": "非核心消費",
    "營建": "工業", "航運": "工業", "不動產": "不動產",
}
# 不映射到 GICS 產業的資金桶（結構性/ETF 類型桶，另有 ETF資金 區塊呈現）
FLOW_NOT_IN_GICS = ["高股息防禦"]

# 美股板塊 ETF → GICS 映射
US_TK_TO_GICS = {
    "科技(XLK)": "資訊科技", "金融(XLF)": "金融", "醫療(XLV)": "醫療保健",
    "能源(XLE)": "能源", "非核心消費(XLY)": "非核心消費", "核心消費(XLP)": "核心消費",
    "工業(XLI)": "工業", "公用(XLU)": "公用事業", "不動產(XLRE)": "不動產", "原物料(XLB)": "原物料",
}

# 產業 → 可操作標的（台幣優先）
INDUSTRY_TICKERS = {
    "醫療保健": ["保單健康科學A2（8/24 轉換 50萬涵蓋）"],  # 2026-08-23：台股無純醫療ETF（00970B實為美元公司債/00786查無）
    "金融": ["0055(金融)"],
    "高股息防禦": ["00878", "00713", "0056"],
    "資訊科技": ["0050/006208(含台積電50%)", "00924(純科技)"],
    "核心消費": ["0050(含核心消費成分:統一/大成等)"],  # 2026-08-26 修正：00901=智能車供應鏈(科技)非核心消費，誤標移除
    "公用事業": ["00933B(金融債)"],  # 2026-08-26 修正：00933B=國泰10Y+金融債，非電信債
    "不動產": ["00908(REITs)"],
    "非核心消費": ["0050(含)", "0051(中型100-消費,回檔-5%再進)"],  # 2026-08-23 新增 0051
    "工業": ["0050(含)"],
    "原物料": ["00677U(富時100含原物料)"],
}


def build_recommendation(industry_pen: dict, sector_flow: dict) -> dict:
    """資金分數 × 缺口分數 → 輪動建議"""
    # 2026-09-21 防呆：呼叫端若誤傳「整份 snapshot」（血淚：buffett_cto_analyzer 傳 _snap），
    # 產業現況會全部算成 0% = 最大缺口 → 任何負資金分數產業都被判暫緩/避開。
    # 這裡自動降階到 industry_penetration，並大聲警告（不靜默）。
    if isinstance(industry_pen, dict) and "產業" not in industry_pen and "industry_penetration" in industry_pen:
        print("  ⚠️ build_recommendation 收到整份 snapshot（應傳 industry_penetration）→ 已自動降階修正；請修呼叫端")
        industry_pen = industry_pen.get("industry_penetration") or {}
    inds = industry_pen.get("產業", {}) if industry_pen else {}
    tw_flow = sector_flow.get("台股", {}) if sector_flow else {}
    us_flow = sector_flow.get("美股", {}) if sector_flow else {}

    # 資金分數：台股桶 + 美股板塊 → GICS
    fund_score = {}
    for bucket, v in tw_flow.items():
        g = TW_FLOW_TO_GICS.get(bucket)
        if g and isinstance(v, dict):
            d = v.get("方向", "neutral")
            fund_score[g] = fund_score.get(g, 0) + (1 if d == "inflow" else (-1 if d == "outflow" else 0))
    for tk, v in us_flow.items():
        g = US_TK_TO_GICS.get(tk)
        if g and isinstance(v, dict):
            d = v.get("方向", "neutral")
            fund_score[g] = fund_score.get(g, 0) + (1 if d == "inflow" else (-1 if d == "outflow" else 0))

    rows = []
    for g, conf in GICS_TARGETS.items():
        cur = inds.get(g, {}).get("佔比", 0) if inds else 0
        tgt, red = conf.get("目標"), conf.get("紅線")
        gap = (tgt - cur) if tgt else None  # 缺口：正=該補
        over = (cur - red) if red else None  # 超紅線：正=超標
        fs = fund_score.get(g, 0)

        reason, action, priority = "", "", 0
        if over and over > 0:
            priority = -3
            action = "🔴 超紅線：凍結加碼"
            reason = f"現況 {cur:.1f}% 超紅線 {red}%"
        elif gap is not None and gap > 2 and fs >= 1:
            priority = 3
            action = "✅ 乾粉優先吸納"
            reason = f"資金流入（{fs:+d}）+ 低配 {cur:.1f}% vs 目標 {tgt:.0f}%（缺口 {gap:.1f}pp）"
            # 2026-08-27：帶出雷達具體產業明細（使用者要看到「買食品」而非抽象「核心消費」）
            try:
                _tw_flow = (sector_flow.get("台股") or {})
                _det = []
                for _k, _v in _tw_flow.items():
                    if TW_FLOW_TO_GICS.get(_k) == g and isinstance(_v, dict):
                        _amt = _v.get("法人淨買賣超", 0) or 0
                        if abs(_amt) >= 5e6:
                            _det.append(f"{_k} {_amt/1e6:+.0f}M")
                if _det:
                    reason += f"｜{('、'.join(_det[:3]))}"
            except Exception:
                pass
        elif gap is not None and gap > 2 and fs == 0:
            priority = 1
            action = "🟡 觀察（資金中性）"
            reason = f"低配 {cur:.1f}% vs 目標 {tgt:.0f}% 但資金未明顯流入"
        elif gap is not None and gap > 2 and fs < 0:
            priority = -1
            action = "⏸ 暫緩（資金流出）"
            reason = f"低配但資金流出（{fs:+d}）— 等止穩"
        elif fs <= -2:
            priority = -2
            action = "⏸ 避開（資金流出）"
            reason = f"資金流出（{fs:+d}）"
        else:
            action = "維持現況"
            reason = f"現況 {cur:.1f}%"

        rows.append({"產業": g, "現況": round(cur, 1), "目標": tgt, "紅線": red,
                     "資金分數": fs, "動作": action, "理由": reason,
                     "標的": INDUSTRY_TICKERS.get(g, [])})

    # 2026-09-06 修正：已由保單轉換涵蓋的產業（醫療保健 8/24 轉換 50萬）不得列為「乾粉優先吸納」
    # — 標的欄已註「涵蓋」= 不需新增現金；避免輸出「建議買醫療」與實際狀態矛盾
    for r in rows:
        _tk_str = "".join(str(t) for t in r.get("標的", []))
        if r["動作"].startswith("✅") and ("涵蓋" in _tk_str or "已轉換" in _tk_str):
            r["動作"] = "✅ 已涵蓋（保單轉換）— 不需新增"
            r["理由"] = r["理由"] + "｜但 8/24 已由保單轉換涵蓋，非現金缺口"

    rows.sort(key=lambda r: -r["資金分數"] * 2 + (r.get("目標") or 0) - (r.get("現況") or 0))
    # top = 真正建議「吸納」者；「已涵蓋」是狀態說明，不列入購買建議
    top = [r for r in rows if r["動作"].startswith("✅ 乾粉")]
    avoid = [r for r in rows if r["動作"].startswith("🔴") or r["動作"].startswith("⏸")]

    summary = "本週乾粉："
    # 2026-10-11 工單A：乾粉為負（短少）時不得輸出「本週乾粉：優先 X」——該句會被日報／週報引用，
    #   與同頁「短少 60,339」互相矛盾。讀 SoT 現算；查不到真值時保留原敘述（不誤導新數字）。
    _shortfall = 0
    try:
        import json as _json
        from sot_targets import dry_powder as _dp_fn
        _snap_disk = _json.loads((BASE / "snapshot.json").read_text(encoding="utf-8"))
        _shortfall = int(_dp_fn(_snap_disk)["shortfall"])
    except Exception:
        _shortfall = 0
    if _shortfall:
        summary = f"本週現金短少 {_shortfall:,} → 先守底線、不做新增部署"
    elif top:
        summary += "優先 " + "、".join(r["產業"] for r in top[:3])
    else:
        # 2026-09-06：無吸納標的（觀望 Gate / 已由保單涵蓋）→ 輸出「保留」語意，
        # 勿留空造成「本週乾粉：；避開…」殘句（日報/CIO prompt 直接讀總結）
        _cov = [r["產業"] for r in rows if r["動作"].startswith("✅ 已涵蓋")]
        summary += "保留（無新增吸納標的" + (f"；{'、'.join(_cov)}已由保單涵蓋" if _cov else "") + "）"
    summary += "；避開 " + ("、".join(r["產業"] for r in avoid[:3]) if avoid else "無")

    # 2026-09-21：ETF 類型資金桶獨立呈現（不計入任何產業資金分數）
    etf_flow = {}
    try:
        for _b in FLOW_NOT_IN_GICS:
            _v = (tw_flow or {}).get(_b)
            if isinstance(_v, dict):
                etf_flow[_b] = {
                    "法人淨買賣超": _v.get("法人淨買賣超", 0),
                    "方向": _v.get("方向", ""),
                    "說明": "ETF 申贖/換股賣壓，不代表該產業個股資金流向（不計入產業資金分數）",
                }
    except Exception:
        pass

    return {
        "日期": TODAY, "建議": top, "避開": avoid, "全產業": rows, "總結": summary,
        "ETF資金": etf_flow,
        # 2026-09-21 治本：記錄本建議所依據的資金流時間，供一致性守衛比對
        #     （血淚：雷達刷新 sector_flow 後無人重算 → 名單停在舊資金流，金融被誤列避開）
        "資料來源": {
            "雷達資金流 generated_at": (sector_flow or {}).get("generated_at"),
            "產業現況來源": "snapshot.industry_penetration",
            "產出時間": datetime.now().isoformat(timespec="seconds"),
        },
    }


def _is_tw_listed(tickers) -> bool:
    """標的字串是否指向台股掛牌標的（4–6 位數代碼，可帶 1 碼英文字尾，如 0050／00878／006208／00933B）。"""
    s = "".join(str(t) for t in (tickers or []))
    return re.search(r"(?<![0-9A-Za-z])\d{4,6}[A-Z]?(?![0-9A-Za-z])", s) is not None


def _tw_freeze(radar: dict | None) -> tuple[bool, str]:
    """雷達台股凍結判定（2026-12-10）。回傳（是否凍結, 原因文字）。

    病根：investment_gate 只有 LTV／人工凍結／限額三條腿，沒有「雷達台股凍結」這條，
          導致 12/10 外資賣超 83 億、雷達 🔴 凍結台股加碼的同一天，交易計畫仍產出
          「0050 加碼 20,000」。本函式補第四條腿，只擋台股標的、不動其他市場。
    讀不到雷達狀態時 fail-closed（視為凍結），寧可少買不可違反凍結。
    """
    if not isinstance(radar, dict) or not radar:
        try:
            radar = json.loads((BASE / "radar_state.json").read_text(encoding="utf-8"))
        except Exception:
            return True, "雷達狀態不可讀 → 台股標的按凍結處理（fail-closed）"
    sig = (radar.get("signals") or {}).get("台股") or {}
    note = str(sig.get("note") or "")
    color = str(sig.get("color") or "")
    if color.startswith("🔴") or "凍結" in note:
        return True, (note or "雷達台股 🔴")
    return False, ""


def build_trade_plan(rec: dict, snap: dict, radar: dict | None = None) -> list:
    """明確交易計畫（2026-08-22：使用者要求「講清楚買什麼」）
    乾粉 = 現金 − 70萬底線 + 月盈餘（保守取一半）；依建議優先序分配金額 + 分批節奏"""
    # 2026-09-29 CIO major：乾粉（交易計畫金額來源）不得含指定用途款（質押撥款待清償）
    from sot_targets import restricted_cash as _rst_fn
    cash = max(0.0, float(snap.get("cash_total") or 0) - _rst_fn(snap))
    surplus = sot_monthly_income(snap) - sot_monthly_expense(snap)
    # 2026-09-29 CIO minor：可動用 < 底線時不得把月盈餘算成乾粉（否則「乾粉 0 → 不進場」分支永不觸發）
    _cf_v = _cf_fn(snap)  # 2026-10-04 P0延伸：現金底線單一入口（原 .get("cash_floor", 700000)）
    _dry_now = max(cash - _cf_v, 0)
    dry = _dry_now + (surplus * 0.5 if _dry_now > 0 else 0)  # 保守可動用（底線讀 snapshot）
    plan = []
    
    # 2026-09-13：改為全動態（禁止寫死文字/金額）— 資料源＝snapshot + 資金輪動引擎輸出
    import pledge_status
    pf = pledge_status.pledge_facts(snap)

    # ① 債務優化：質押撥款 → 清償高息負債（金額/撥款狀態/月省息全部由 snapshot 算）
    if pf["清償目標"] > 0:
        plan.append({
            "產業": "債務優化",
            "標的": f"清償保單/券商高息負債（{pf['清償目標萬']}）",
            "金額": int(pf["清償目標"]),
            "節奏": ("質押已撥款 → 立即執行" if pf["已撥款"]
                     else "質押撥款到位即執行（"
                          + (f"預估 {pf['撥款預估日']}" if pf["撥款預估日"] else "對保後約 2 週") + "）"),
            "理由": (f"質押 {pf['可貸萬']}@{pf['利率文字']}：月息 {pf['月息_舊']:,.0f} → "
                     f"{pf['月息_新']:,.0f}，月省 {pf['月省息']:,.0f}（{pf['裁示日']} 裁示）"),
        })

    # ★ 2026-10-12 使用者裁決：現金累積優先於核心消費部署（達標前停用「乾粉全數部署」）
    #   目標口徑＝可動用現金（sot_targets.allowable_cash，已扣指定用途款）；缺口動態計算、不寫死。
    from sot_targets import allowable_cash as _avail_fn
    _ca = snap.get("cash_accumulation_policy") or {}
    _ca_target = int(_ca.get("目標") or 0)
    _avail_now = round(float(_avail_fn(snap)))
    if _ca_target > 0 and _avail_now < _ca_target:
        _gap = _ca_target - _avail_now
        _months = (_gap / surplus) if surplus > 0 else None
        plan.append({
            "產業": "現金累積",
            "標的": "台幣活存／MMF（可動用現金）",
            "金額": _gap,
            "節奏": (f"依實際入帳盈餘逐步補足（月盈餘 {surplus:,.0f}，"
                     + (f"預估約 {_months:.1f} 個月" if _months else "盈餘為 0，待現金流改善") + "）"),
            "理由": (f"可動用現金 {_avail_now:,} ＜ 目標 {_ca_target:,}（差 {_gap:,}）；"
                     f"2026-10-12 裁決：累積優先、達標前停用「乾粉全數部署」；"
                     f"指定用途款（洲際W預繳 200,000＋國泰保留 700,000）不得挪用"),
        })
        plan.append({
            "產業": "核心消費",
            "標的": "暫停（現金未達標）",
            "金額": 0,
            "節奏": f"可動用現金達 {_ca_target:,} 後，再依當時現金流／指定用途款／風險評估是否恢復部分部署",
            "理由": "現金累積優先：不預先把尚未入帳的盈餘當成可部署現金",
        })
        return plan

    # ★ 2026-11-19 使用者裁決 C：LTV 警戒期（≥45%）不新增任何產業部位，乾粉全留現金。
    #   理由：質押距停止線僅 2.6pp，補繳彈藥優先於產業缺口；LTV 回落 <45%（綠_正常）自動恢復部署。
    #   值取「即時自算」與「App 截圖」較高者（截圖=authoritative，但自算升高時不等待截圖）。
    _ltv_vals = []
    try:
        from sot_targets import pledge_ltv as _pltv_fn
        _v = float(_pltv_fn(snap)) * 100
        if _v > 0:
            _ltv_vals.append(_v)
    except Exception:
        pass
    _shot = (snap.get("ltv_stage_now") or {}).get("LTV_pct")
    try:
        if _shot:
            _ltv_vals.append(float(_shot))
    except Exception:
        pass
    _ltv_use = max(_ltv_vals) if _ltv_vals else None
    # ══ 2026-12-01 修復（P0／A）：買進授權唯一來源＝sot_targets.investment_gate ══
    # 原寫法在此自行用「LTV 是否達解凍上限／黃上限」拼判定，與人工凍結狀態不一致，
    # 曾在 LTV 未達停止線、且人工凍結生效時仍產出買進建議（金額見當日計畫）。
    # 三道分離：LTV 合格 ≠ 投資解凍 ≠ 買進授權；任何一層不過即不得產生買入。
    try:
        from sot_targets import investment_gate as _inv_gate_fn
        _gate_now = _inv_gate_fn(snap)
        _buy_ok = bool(_gate_now.get("買進授權"))
        _gate_reasons = list(_gate_now.get("不可買原因") or [])
        _ltv_green_max = float((_gate_now.get("ltv_leg") or {}).get("門檻") or 53)
        _ltv_use = float((_gate_now.get("ltv_leg") or {}).get("LTV") or (_ltv_use or 0))
        _limit_leg = dict(_gate_now.get("limit_leg") or {})
    except Exception as _ge:
        _buy_ok = False
        _gate_reasons = [f"investment_gate 無法計算（{type(_ge).__name__}）→ fail-closed"]
        _ltv_green_max = None
        _limit_leg = {}
    _ltv_warn = not _buy_ok

    # ② 產業吸納：資金輪動引擎「建議」中動作 ✅ 者；金額由乾粉平均分配（單筆 ≤5 萬節奏）
    #   買入前必須先取得買進授權（三道閘門）；未授權一律不產生任何買入計畫。
    buys = [] if _ltv_warn else [r for r in rec.get("建議", []) if str(r.get("動作", "")).startswith("✅")]
    if _ltv_warn:
        rec["總結"] = ("本週暫停新增部位 — " + "；".join(_gate_reasons) +
                       f"；乾粉 {_dry_now:,.0f} 全留現金（LTV 合格≠投資解凍≠買進授權）")
    used = 0
    _keep_reason = ""
    # 2026-12-11 修：_tw_frozen／_tw_note／_blocked 原本只在 `if buys:` 內賦值，
    #   buys 為空（無建議標的或 LTV 警戒）時，下方總結句會取用到未定義變數 →
    #   「交易計畫讀取失敗：cannot access local variable '_tw_frozen'」。改為先給預設值。
    _tw_frozen, _tw_note, _blocked = False, "", []
    if buys:
        # 2026-11-19 修：當期可部署金額只能用「已到手的乾粉」(_dry_now)，
        # 月盈餘的一半是規劃值、不得先當成可執行金額（舊寫法用 dry → 559,000 > 實際 525,855，
        # 執行後可動用會跌破現金底線）。差額留在「現金保留」欄的節奏文字說明。
        # 2026-12-01 使用者核准：單週部署上限＝乾粉 50%（原寫法把 100% 乾粉攤完，
        #   計劃金額等於乾粉 98%，等於沒有分批與保留緩衝的意義）。上限 3～5 成取 50%。
        _DEPLOY_CAP_RATIO = 0.5
        _deploy_cap = int(_dry_now * _DEPLOY_CAP_RATIO / 1000) * 1000
        # 2026-12-01 限額模式：部署上限再受「單筆上限 × 剩餘批數」與月剩餘額度約束
        try:
            _single_cap = float(_limit_leg.get("單筆可下") or 0)
            _batches_left = int(_limit_leg.get("批數可下") or 0)
            if _single_cap > 0 and _batches_left > 0:
                _deploy_cap = min(_deploy_cap, int(_single_cap * _batches_left))
        except Exception:
            _deploy_cap = 0
            _single_cap = 0
        # 2026-12-10 第四條腿：雷達台股凍結（🔴／含「凍結」字樣）→ 台股標的一律不配置金額
        _tw_frozen, _tw_note = _tw_freeze(radar)
        _blocked = [r for r in buys if _is_tw_listed(r.get("標的"))] if _tw_frozen else []
        if _blocked:
            buys = [r for r in buys if r not in _blocked]
        alloc = int(_deploy_cap / len(buys) / 1000) * 1000 if buys else 0
        if _deploy_cap <= 0:
            # 限額耗盡（月額度／批數／單筆上限）→ 不得產生任何買入計畫
            buys = []
            _keep_reason = (f"本月限額已用盡〔月累計 {float(_limit_leg.get('月累計') or 0):,.0f}／"
                            f"{float(_limit_leg.get('月額度') or 0):,.0f}；"
                            f"剩餘批數 {int(_limit_leg.get('批數可下') or 0)}；"
                            f"單筆可下 {float(_limit_leg.get('單筆可下') or 0):,.0f}〕→ 本期不新增")
        # 2026-12-10：批次數改由「金額 ÷ 單筆上限」實算（原寫死 50000 分母 → 20,000 顯示「分 1 批（單筆≤10,000）」自相矛盾）
        _per_cap = min(50000, int(_single_cap)) if _single_cap > 0 else 50000
        _per_text = f"{_per_cap:,}"
        for r in buys:
            amt = alloc
            batch = max(-(-amt // _per_cap), 1)
            plan.append({
                "產業": r.get("產業", ""),
                "標的": "、".join(r.get("標的") or []) or "—",
                "金額": amt,
                "節奏": f"分 {batch} 批（單筆 ≤{_per_text}；部署上限＝乾粉 {_DEPLOY_CAP_RATIO:.0%} 與月限額取小）",
                "理由": r.get("理由", ""),
            })
            used += amt
        for r in _blocked:
            plan.append({
                "產業": r.get("產業", ""),
                "標的": "、".join(r.get("標的") or []) or "—",
                "金額": 0,
                "節奏": (f"暫緩（凍結中）：{_tw_note} → 台股標的本期不配置金額；"
                         "解凍條件＝外資轉買超（連 3 日）或雷達台股轉 🟢"),
                "理由": (r.get("理由", "") + "｜產業缺口成立，但台股加碼凍結優先於缺口"),
            })

    # ③ 現金保留：乾粉餘額（動態）；節奏讀防守合併口徑裁示
    _dcm = snap.get("defensive_combined_metric", {}) or {}
    # 2026-12-01 政策升級：防守＝現金＋債券（目標 40%），高股息不列入
    _dcm_thr = _dcm.get("門檻")
    _dcm_note = (f"防守（現金＋債券）{_dcm.get('佔比', 0):.1f}%"
                 f"｜配置參考目標 {_dcm_thr}%（僅供監測，非門檻、非交易授權）"
                 if _dcm else "現金底線制")
    # 2026-12-11（使用者裁決 3056）：原 34.0% 用「總現金」把指定用途款算成防禦資產，
    #   決策時會誤讀成流動性緩衝 → 同一句補壓力口徑（不覆蓋原數字、不動 gate）。
    if _dcm and "壓力口徑" not in _dcm_note:
        try:
            _ct = float(snap.get("cash_total") or 0)
            _un = float(((snap.get("cash_layers") or {}).get("unrestricted_cash")) or 0)
            _ly = (((snap.get("risk_policy_20261116") or {}).get("現金分層")) or {})
            _fl = float(_ly.get("生活生存底線") or 700000)
            _bd = float(_dcm.get("組成", {}).get("債券") or 0)
            _ta = float(snap.get("total_assets") or 0)
            if _bd > 0 and _un > 0 and _ta > 0:
                _pw = _ly.get("真正乾粉")
                _pw = float(_pw) if isinstance(_pw, (int, float)) else max(0.0, _un - _fl)
                _dcm_note += (f"（壓力口徑 扣指定款 {_ct - _un:,.0f}：{_bd + _un:,.0f} ÷ 總資產 = "
                              f"{(_bd + _un) / _ta * 100:.2f}%｜其中乾粉 {_pw:,.0f} → 扣生活底線 {_fl:,.0f} 後 "
                              f"{(_bd + _pw) / _ta * 100:.2f}%）")
        except Exception as _e:  # noqa: BLE001
            print(f"⚠️ 壓力口徑不可得（{type(_e).__name__}）→ 只留 34.0% 原口徑")
    # 2026-09-29 CIO info：可動用 ≤ 底線（乾粉 0）時不得輸出「守住底線」的進場計畫
    _keep = (int(_dry_now / 1000) * 1000 if _ltv_warn
             else max(int((_dry_now - used) / 1000) * 1000, 0))
    if _dry_now > 0:
        plan.append({
            "產業": "現金保留",
            "標的": "台幣活存/MMF",
            "金額": _keep,
            "節奏": (((_keep_reason + "；") if _keep_reason else "") +
                     (("本週不新增部位：" + "；".join(_gate_reasons) +
                       f"；乾粉 {_dry_now:,.0f} 全留現金；")
                      if _ltv_warn else "") +
                     f"守住現金底線 {_cf_v:,}（可動用 {cash:,.0f}、乾粉 {_dry_now:,.0f}；"
                     f"月盈餘 {surplus:,.0f} 其中半數 {surplus*0.5:,.0f} 屬規劃值、未入帳不動用）；{_dcm_note}"),
            "理由": "乾粉餘額緩衝（底線制，不借錢囤現金）",
        })
    else:
        plan.append({
            "產業": "現金保留",
            "標的": "不進場（乾粉 0）",
            "金額": 0,
            "節奏": f"可動用現金 ≤ 底線 {_cf_v:,} → 停止新增買入、優先補足現金",
            "理由": "底線制：乾粉為 0 時不配置新倉（指定用途款不得當乾粉）",
        })
    # 2026-12-10：總結句會與交易計畫矛盾（「優先 核心消費」卻金額 0）→ 凍結時明確標示
    if _tw_frozen and _blocked:
        _base = str(rec.get("總結") or "").rstrip("。")
        rec["總結"] = f"{_base}（⚠️ 台股加碼凍結中，本週實際部署 0 元）"

    return plan


def main():
    snap = json.loads((BASE / "snapshot.json").read_text(encoding="utf-8"))
    radar = json.loads((BASE / "radar_state.json").read_text(encoding="utf-8"))
    # 實體資產扣減（2026-08-22：持有實體不動產 → 金融 REITs 目標歸零，避免引擎建議加碼已超配資產）
    re_val = snap.get("real_estate_value", 0)
    if re_val > 0:
        GICS_TARGETS["不動產"]["目標"] = 0.0
        GICS_TARGETS["不動產"]["note"] = f"實體不動產 {re_val/1e4:.0f}萬 已超配（含不動產總資產 {re_val/(snap.get('total_assets',0)+re_val)*100:.0f}%）— REITs 不建議加碼"
    rec = build_recommendation(snap.get("industry_penetration", {}), radar.get("sector_flow", {}))
    rec["交易計畫"] = build_trade_plan(rec, snap, radar)
    snap["rotation_recommendation"] = rec
    (BASE / "snapshot.json").write_text(json.dumps(snap, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"✅ rotation_recommendation 已寫入 snapshot（{TODAY}）")
    print(f"總結：{rec['總結']}")
    for r in rec["建議"]:
        print(f"  ✅ {r['產業']}：{r['理由']}｜標的 {r['標的']}")
    for r in rec["避開"][:3]:
        print(f"  {r['動作']} {r['產業']}：{r['理由']}")
    for _b, _v in (rec.get("ETF資金") or {}).items():
        print(f"  ℹ️ ETF資金 {_b}：{_v['法人淨買賣超']/1e6:+.0f}百萬（{_v['方向']}）— 不計入產業資金分數")
    print(f"  🕒 依據雷達資金流：{(rec.get('資料來源') or {}).get('雷達資金流 generated_at')}")


if __name__ == "__main__":
    main()
