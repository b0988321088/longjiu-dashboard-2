# -*- coding: utf-8 -*-
"""build_rebalance_dashboard.py — 龍九再平衡儀表板（2026-08-22）
深色指揮中心主題，內容：五桶穿透圖/雷達燈號/動作建議/產業穿透/乾粉/質押/風險紅線/里程碑。
資料全部動態讀 snapshot.json + radar_state.json，每週六可重跑。
輸出：rebalance_dashboard_{date}.html
"""
from report_components import band_filter as _band_filter
import json
import re
import pledge_status as _pf  # 2026-09-13 質押文字唯一來源（動態）
import passive_caliber as _pcal  # 2026-09-27 被動收入口徑唯一來源（保守/實收/壓力 + FI 跑道）
from datetime import date
from pathlib import Path
from sot_targets import sot_monthly_expense, sot_monthly_income, dry_display  # INC-270 月支出／月收入單一入口；2026-10-11 工單A 乾粉顯示單一實作
from usd_advisory import cap as _usd_cap_fn, tier as _usd_tier, tier_limit_text as _usd_tier_text  # noqa: E402
# 2026-10-07 裁決②③：政策門檻唯一來源（usd_advisory ← thresholds.美元曝險_pct）＋觀測線命名

BASE = Path(__file__).parent.resolve()
TODAY = date.today().isoformat()
_WD = "一二三四五六日"[date.fromisoformat(TODAY).weekday()]  # 2026-09-03 修：星期動態算，勿寫死週六

def load(p, default=None):
    try:
        return json.loads((BASE / p).read_text(encoding="utf-8"))
    except Exception:
        return default if default is not None else {}

def milestones_next(maxn=6):
    """里程碑時程＝未來事件，讀 schedule_events.json（單一真值）。

    2026-09-15：原寫死「8/24 保單轉換」「8/31 安聯B 贖回」「9/11 質押」「9月中」「10月」等
    固定日期字串 → 八月事件過了還天天印在儀表板上。改為動態：同日只取一筆（優先 high），
    依日期排序取前 maxn 天。
    """
    evs = load("schedule_events.json", [])
    if not isinstance(evs, list):
        return []
    def _is_high(e):
        imp = str(e.get("importance") or "")
        st = str(e.get("status") or "")
        return imp == "high" or st.startswith(("🔴", "⏳")) or "重要" in st
    by_day = {}
    for e in evs:
        d = str(e.get("date") or "")[:10]
        if not d or d < TODAY or not e.get("item"):
            continue
        if str(e.get("status") or "").startswith("✅"):
            continue  # 已完成/已結案項目不列里程碑
        rank = 0 if _is_high(e) else 1
        if d not in by_day or rank < by_day[d][0]:
            by_day[d] = (rank, e)
    out = []
    for d in sorted(by_day)[:maxn]:
        rank, e = by_day[d]
        try:
            dt = date.fromisoformat(d)
            lbl = f"{dt.month}/{dt.day}（{'一二三四五六日'[dt.weekday()]}）"
        except Exception:
            lbl = d
        txt = str(e.get("item")).strip()
        if len(txt) > 78:
            txt = txt[:77] + "…"
        out.append((lbl, txt, "high" if rank == 0 else "mid"))
    return out

def dry_alloc():
    """乾粉分配表（讀 snapshot.乾粉執行_0926.分配表，禁止寫死金額）。

    回傳 [(標的, 小計原始字串, 數值)]；「12-24萬」取上緣 24萬＝240000，供長條圖比例使用。
    """
    rows = (load("snapshot.json", {}) or {}).get("乾粉執行_0926", {}).get("分配表") or []
    out = []
    for r in rows:
        name = str(r.get("標的") or "").strip()
        amt = str(r.get("小計") or "").strip()
        if not name:
            continue
        nums = [int(x) for x in re.findall(r"\d+", amt.replace(",", ""))] if amt else []
        val = max(nums) if nums else 0
        if "萬" in amt:
            val *= 10000
        out.append((name, amt or "—", val))
    return out

GICS_COLORS = {
    "資訊科技": "#3b82f6", "金融": "#22c55e", "醫療保健": "#f43f5e", "核心消費": "#f59e0b",
    "非核心消費": "#eab308", "工業": "#64748b", "能源": "#8b5cf6", "公用事業": "#14b8a6",
    "不動產": "#ec4899", "通訊服務": "#06b6d4", "原物料": "#a16207", "固收/現金": "#94a3b8",
}

def cash_caliber(s):
    """現金兩口徑（SoT＝thresholds_2026_0915.現金_twd）。

    2026-09-25 INC cash_floor_two_calibers_unlabeled：SoT 內含生活底線／追繳緩衝／合計底線
    三個子項，各顯示端只取其中一半又不標口徑，造成同一天出現「🟢 安全」與「🔴 缺 33.8 萬」
    兩個相反判定。改為一律回傳完整欄位、由顯示端並列標示：生活底線看乾粉、合計底線看追繳緩衝。
    """
    cw = ((s.get("thresholds_2026_0915") or {}).get("現金_twd") or {})
    life = float(cw.get("生活底線") or s.get("cash_floor") or 0)
    buf = float(cw.get("追繳緩衝") or 0)
    cash_all = float(s.get("cash_total") or s.get("cash") or 0)
    # 2026-09-29 使用者核准：指定用途款（質押撥款待清償）不可當乾粉 → cash ＝ 可動用現金
    from sot_targets import restricted_cash as _rst_fn   # 單一實作（CIO minor3）
    restricted = _rst_fn(s)
    cash = max(0.0, cash_all - restricted)
    total = float(cw.get("合計底線") or (life + buf))
    return {
        "cash": cash, "cash_all": cash_all, "restricted": restricted,
        "life": life, "buffer": buf, "total": total,
        # 2026-10-11 工單A：同 build_dashboard——`dry` 維持 ≥0；新增 dry_signed／shortfall，
        #   並移除消費端的 `dry or 舊值` 回退（見 build_summary_md 與 792 行）。
        "dry": max(0.0, cash - life),
        "dry_signed": int(round(cash - life)),
        "shortfall": int(round(max(0.0, life - cash))),
        "life_ok": cash >= life,
        "gap": max(0.0, total - cash),
        "single": buf <= 0,   # 2026-09-27：單一口徑（追繳緩衝取消）
    }


def _rebalance_integration_block(s, _today: str | None = None) -> str:
    """全源整合區塊（單一真值＝data/rebalance_integration.md）— 2026-10-13 TD-20261013-13 根因修復。

    原缺陷：build_summary_md 每次重跑只寫出 basic 資料宣告 → 把上一次已審查的
    「零、📊 全源整合對照（防偏頗）」整節洗掉（已核准正典倒退 → 真 CIO REJECT、發布 fail-closed）。
    修法：本區塊改由來源檔提供並原樣插入。本函式**不重算、不硬編任何數字**；
    來源檔變更＝實質內容變更 → 須經真 CIO 審查。缺漏／讀取失敗 → 明示從缺（不假裝已整合）。

    2026-11-07（新鮮度分級）：舊版只在「資料日 ≠ 今日」時於**節末**補一句，讀者先看到
    表格才看到警語，等於沒警示（實證：10-13 版連續 25 天被當成當日分析）。改為
    ①落後 ≤1 天：不警示（正常）②2–7 天：🟡 ③>7 天：⛔ 紅字，
    且警語一律置於**節首**。只改顯示層，不動來源檔內容與資料日。
    """
    _day = _today or TODAY
    _fallback = (f"> 資料：snapshot.json（資料日期 {s.get('date','—')}）+ radar_state.json "
                 "+ data/emergency_llm_analysis.json")
    try:
        _p = BASE / "data" / "rebalance_integration.md"
        if not _p.exists():
            return (_fallback + "\n\n> ⛔ 全源整合區塊來源檔（data/rebalance_integration.md）不存在 "
                    "→ 本節從缺，**不得視為已整合**。")
        _t = _p.read_text(encoding="utf-8")
        _t = re.sub(r"<!--.*?-->", "", _t, flags=re.S).strip()   # 來源檔的說明註解不得外洩到產出
        _m = re.search(r"資料日\s*(\d{4}-\d{2}-\d{2})", _t)
        _asof = _m.group(1) if _m else None
        if _asof:
            try:
                _lag = (date.fromisoformat(_day) - date.fromisoformat(_asof)).days
            except Exception:  # noqa: BLE001
                _lag = None
            if _lag is not None and _lag > 1:
                if _lag > 7:
                    # 2026-11-07（CIO 審查 blocking 修正）：警語文字不得含「今日／落後 N 天」等
                    # 會隨時間過期的動態值 —— 正典 .md 受保護不自動重寫，一旦程式版帶天數、
                    # 正典版不帶，同一份報告就會出現兩種警語（CIO 實測抓到並 REJECT）。
                    # 統一為不含天數的穩定句，兩邊永遠一致。
                    _warn = (f"> ⛔ **本節已過期**（最後更新 {_asof}，落後超過 7 天）："
                             "除各列另有標註資料日者外，**不得作為當日依據**。\n\n")
                else:
                    _warn = f"> 🟡 本節為 {_asof} 版（非當日裁定）。\n\n"
                _t = _warn + _t
        return _t
    except Exception as _e:  # noqa: BLE001
        return (f"> ⛔ 全源整合區塊讀取失敗（{_e}）→ 本節從缺，**不得視為已整合**。")


def weekly_plan_rows(radar_state: dict, today: str, snap: dict | None = None) -> tuple[list, str]:
    """回傳 (可用列, 說明)。資料日閘門 v2（2026-10-24）。

    weekly_plan 由 institutional_flow.py 產出（雷達排程＝週一／三 16:15），其餘日子天然落後
    1~5 天。v1（2026-10-16）要求「資料日必須等於今日」，導致週四~週日與週一早上每天寫
    「產生失敗」（2026-10-24 使用者回報「又出錯」）。v2：
      - 當日：原樣引用（note 空）
      - 落後 1..MAX_LAG_DAYS：回 rows ＋ note（資料日、落後天數、非今日）；
        呼叫端**必須**把 note 顯示在卡片（標題加「X 版」＋黃色 banner），不得靜默引用
      - 落後 >MAX_LAG_DAYS 或日期不可解析：回空 ＋ note（fail-closed，擋極舊值）
    10/16 事故（舊佔比與 snapshot 現況並列被 CIO 攔下）的防線改由「明示資料日」承擔；
    summary md 端仍只接受當日 rows（非當日僅寫註記）。
    """
    MAX_LAG_DAYS = 5
    wp = (radar_state or {}).get("weekly_plan", {}) or {}
    rows = [r for r in (wp.get("rows") or []) if r.get("內容")]
    # 2026-11-13：radar rows 的桶位%／目標／偏差pp／分母／理論調整／配息資產合計一律改寫為
    #   snapshot 當日真值（與 index.html 共用 build_dashboard.live_plan_row＝單一實作）。
    #   實踩：本頁顯示「美股 36.4%／分母 26,636,761／配息資產合計 17,536,467」，同日 index 已是 36.3%／26,738,129。
    if rows and snap:
        try:
            from build_dashboard import live_plan_row as _lpr
            rows = [_lpr(r, snap) for r in rows]
        except Exception as _e_lpr:  # noqa: BLE001
            print(f"⚠️ 週計畫桶位即時改寫不可用（{type(_e_lpr).__name__}: {_e_lpr}）→ 保留 radar 原文（fail-visible）")
    wp_date = str(wp.get("日期") or "")[:10]
    if not rows:
        return [], ""
    if wp_date == today:
        return rows, ""
    try:
        _lag = (date.fromisoformat(today) - date.fromisoformat(wp_date)).days
    except Exception:
        return [], f"radar_state.weekly_plan 資料日 {wp_date or '未知'} 無法解析 → 不引用其數值"
    if _lag < 0 or _lag > MAX_LAG_DAYS:
        return [], (f"radar_state.weekly_plan 資料日 {wp_date} 距今日 {today} 已 {_lag} 天"
                    f"（上限 {MAX_LAG_DAYS}）→ 不引用其數值（請跑 institutional_flow.py）")
    return rows, (f"radar_state.weekly_plan 資料日 {wp_date}（非今日 {today}，落後 {_lag} 天；"
                  f"雷達週一/三產出）→ 以「{wp_date} 版」標註顯示")


def build_summary_md(s, radar, apct, atwd, tgt, buckets, radar_cards, actions, sec_rows, dry_cur, risk_rows, ms_html, emg_html, total, cash, monthly_inc, monthly_exp, surplus, usd_pct, tech, us30y, plan_rows=None, plan_stale_note=""):
    """再平衡評估（文字版 md）— 與儀表板同源，每日自動更新（2026-08-22）"""
    lines = ([f"> ⚠️ {plan_stale_note}", ""] if plan_stale_note else []) + [
        f"# 🔄 龍九再平衡評估（{TODAY}）",
        "",
        _rebalance_integration_block(s),
        "",
        "## 一、五桶偏離 vs 目標",
        "",
        "| 桶 | 現況 | 目標 | 偏離 | 動作 |",
        "|---|---|---|---|---|",
    ]
    action_map = {"台股": "✅ 慢慢買", "美股": "⏸ 逢彈減", "防守": "🟢 已足", "債券": "⏸ 等利率", "現金": "🟢 底線制"}
    # 2026-10-02 裁示②（2026-11-19 落實）：落在可接受範圍內＝完全靜默 —— 不得出現
    # 「超配 +x pp／低於目標／建議增加／需再平衡」。台股 12.0% 在 7–13% 內卻標「✅ 慢慢買」，
    # 與「範圍內靜默」及同頁第四節「不新增」自相矛盾（使用者 11/19 指出）。
    _band = (s.get("可接受範圍_pct") or {})
    _band_key = {"台股": "台股市值型成長", "美股": "美股市值型成長", "防守": "防守型配息", "債券": "債券"}
    for _name, _key in _band_key.items():
        _r = _band.get(_key) or {}
        _lo, _hi = _r.get("下限"), _r.get("上限")
        try:
            if _lo is None or _hi is None:
                continue
            _cur = next((a for n, a, t, _tw, _c in buckets if n == _name), None)
            if _cur is None:
                continue
            if float(_lo) <= float(_cur) <= float(_hi):
                action_map[_name] = f"🟢 範圍內（{_lo}–{_hi}%）靜默"
        except Exception:
            pass
    for name, act, t, twd, _c in buckets:
        if t is None:
            lines.append(f"| {name} | {act:.1f}% | — | — | 指定款＋避險衛星（不調度） |")
            continue
        gap = act - t
        # 2026-11-19（使用者核准）：偏離欄也遵守 10/02 裁示②靜默原則 ——
        #   在可接受範圍內不出現任何 pp 數字（那等於在講距離目標多遠），只標「範圍內」；
        #   出範圍才顯示 pp（此時是「範圍外」的證據，不是建議）。
        _r = _band.get(_band_key.get(name, ""), {}) or {}
        _lo, _hi = _r.get("下限"), _r.get("上限")
        try:
            _inb = (_lo is not None and _hi is not None and float(_lo) <= float(act) <= float(_hi))
        except Exception:
            _inb = False
        _gap_txt = "範圍內" if _inb else f"{gap:+.1f}pp"
        if name == "現金":
            _gap_txt = "—（底線制）"  # 裁示②：現金桶不設百分比，由 Gate／cash_mode 管理
        # 2026-11-25 使用者裁決：防守型配息目標缺口 waive（配息不等於抗跌）→
        #   表格不得再把缺口印成待執行訊號，改印 waiver 與替代判準。
        if name == "防守":
            from sot_targets import defense_waiver as _dwf
            _dw = _dwf(s)
            if _dw:
                _gap_txt = (f"waived（{_dw['裁決日']} 起不執行）" if not _inb else "範圍內")
                _action = (f"⛔ 缺口不補（真抗跌 債券 {_dw['債券_pct']}% ＋ 現金 {_dw['現金_pct']}% "
                           f"= {_dw['真抗跌_pct']}%／門檻 {_dw['門檻_pct']}%）")
                lines.append(f"| {name} | {act:.1f}% | {t}% | {_gap_txt} | {_action} |")
                continue
        lines.append(f"| {name} | {act:.1f}% | {t}% | {_gap_txt} | {action_map.get(name, '—')} |")

    # 2026-10-11 工單B：資產分解（SoT 唯一入口）——五桶只佔 93.44% 時必須交代其餘部分與分母。
    #   不變量不閉合（未歸類 >1 元）→ 明確標示並**阻擋精確調度建議**（fail-closed），
    #   不得自行補平、不得為湊 100% 正規化。
    try:
        from sot_targets import asset_decomposition as _ad_fn, asset_decomposition_line as _adl_fn
        _ad = _ad_fn(s)
        lines += ["", "### 資產分解（不變量：五桶＋衛星＋在途＋指定用途款＝總資產）", "",
                  f"- {_adl_fn(s)}"]
        if not _ad["closed"]:
            lines.append(f"- ⛔ **不變量未閉合**（未歸類 {_ad['未歸類']:,.0f}）→ 本週不對任何桶給出精確調度金額，"
                         "待資料補齊後重算（不得以補平或正規化方式使合計為 100%）。")
    except Exception as _e_ad:
        lines += ["", "### 資產分解（不變量：五桶＋衛星＋在途＋指定款＝總資產）", "",
                  f"- ⛔ 無法取得真值（{_e_ad}）→ 阻擋精確調度建議（fail-closed）"]

    # 2026-10-11 工單E：調度欄位（結構化）——程式產生，報告只引用；理論與可執行必須分欄，
    #   煞車／缺可減部位 → 如實輸出阻擋狀態（不得把理論金額冒充可執行金額）。
    try:
        from sot_targets import scheduling_fields as _sf_fn
        _sf_all = _sf_fn(s, us30y=us30y)
        lines += ["", "### 調度欄位（結構化｜程式產生）", "",
                  "| 桶 | 現況 | 戰略目標 | 戰略偏差 | 戰術偏差 | 理論調整 | 風控後可動用 | 阻擋規則 |",
                  "|---|---|---|---|---|---|---|---|"]
        _nm = {"台股市值型成長": "台股", "美股市值型成長": "美股", "防守型配息": "防守",
               "債券": "債券", "現金/安全網": "現金"}
        for _b, _d in _sf_all.items():
            _sb = ("—" if _d.get("戰略偏差_pp") is None else f"{_d['戰略偏差_pp']:+.1f}pp")
            _tb = ("—" if _d.get("戰術偏差_pp") is None else f"{_d['戰術偏差_pp']:+.1f}pp")
            _th = ("—" if _d.get("理論調整金額_twd") is None else f"{_d['理論調整金額_twd']:,}")
            _ex = ("—" if _d.get("風控後可動用金額_twd") is None else f"{_d['風控後可動用金額_twd']:,}")
            lines.append(
                f"| {_nm.get(_b, _b)} | {_d.get('現況_pct')}% | {_d.get('戰略目標_pct')}% | "
                f"{_sb} | {_tb} | {_th} | {_ex} | "
                f"{('；'.join(_d.get('阻擋規則名稱') or []) or '—')} |")
        lines.append("")
        try:
            from sot_targets import defense_judgement_line as _djl
            _dline = _djl(s)
            if _dline:
                lines.append(_dline)
                lines.append("")
        except Exception:
            pass
        lines.append("- 分母＝snapshot.total_assets；理論調整＝|戰略偏差pp|÷100×分母；"
                     "風控後可動用＝理論經單筆上限／可減部位／煞車封頂後金額（不得以理論充當可執行）。")
        _cap_thr = (((s.get("thresholds_2026_0915") or {}).get("動作階梯_pp") or {})
                    .get("單筆上限_twd"))
        _cap_txt = f"{int(_cap_thr):,}" if isinstance(_cap_thr, (int, float)) else "未設定"
        lines.append(f"- 逢反彈紀律：單次 ≤200,000、4–6 週完成（來源：使用者 2026-08-22 裁示；"
                     f"thresholds 動作階梯_pp.單筆上限_twd＝{_cap_txt}）。"
                     + ("" if _cap_thr == 200000
                        else "⚠️ 與 200,000 不一致 → 待裁決（本表取嚴者）。"))
    except Exception as _e_sf:
        lines += ["", "### 調度欄位（結構化｜程式產生）", "",
                  f"- ⛔ 無法取得真值（{_e_sf}）→ 阻擋調度金額（fail-closed）"]

    lines += ["", "## 二、機構流向雷達", ""]
    for k in ["台股", "黃金", "原油", "美債10年", "台幣"]:
        v = radar.get("signals", {}).get(k, {})
        locked = "（🔒LOCKED）" if v.get("locked") else ""
        lines.append(f"- {v.get('color','⚪')} {k}{locked}: {v.get('note','—')}")

    # 二之二、政策面標註（2026-09-05：動態讀 新聞* 鍵，不再鎖死 8/29 舊新聞名）
    _pn = radar.get("policy_notes") or {}
    if _pn:
        _news_keys = [k for k in _pn if str(k).startswith("新聞")]
        _nums = ["①", "②", "③", "④", "⑤", "⑥", "⑦", "⑧", "⑨", "⑩"]
        lines += ["", "## 二之二、政策面", ""]
        lines.append(f"> {_pn.get('來源','')}（{_pn.get('記錄時間','')}）")
        for _i, k in enumerate(_news_keys):
            v = _pn.get(k, {})
            if v:
                _n = _nums[_i] if _i < len(_nums) else f"{_i+1}. "
                lines.append(f"- **{_n}{str(k).split('_',1)[-1]}**：{v.get('內容','')}")
                lines.append(f"  - 影響：{v.get('對資產影響','')}")
        if _pn.get("原油綜合判斷"):
            lines.append(f"- 🛢️ **原油綜合判斷**：{_pn['原油綜合判斷']}")
        if _pn.get("債券升息敏感度"):
            lines.append(f"- 💵 **債券升息敏感度**：{_pn['債券升息敏感度']}")

    # 二之三、總體事件（2026-11-04 新增：期中選舉等；資料源 macro_events.json，禁寫死）
    _mac = load("macro_events.json", {}) or {}
    _mevents = [e for e in (_mac.get("events") or []) if isinstance(e, dict)]
    if _mevents:
        lines += ["", "## 二之三、總體事件", ""]
        lines.append(f"> {_mac.get('source_note','')}（更新 {_mac.get('updated_at','')}）")
        if _mac.get("analysis_note"):
            lines.append(f"> ⚠️ {_mac['analysis_note']}")
        for _ev in _mevents:
            lines += ["", f"### {_ev.get('date','')}｜{_ev.get('title','')}（{_ev.get('status','')}）", ""]
            for _f in (_ev.get("facts") or []):
                lines.append(f"- **{_f.get('k','')}**：{_f.get('v','')}")
            if _ev.get("market_reaction"):
                lines.append(f"- 📈 市場反應：{_ev['market_reaction']}")
            if _ev.get("implications"):
                lines.append("- 對配置的含義（系統推論）：")
                for _imp in _ev["implications"]:
                    lines.append(f"  - {_imp}")
            if _ev.get("portfolio_action"):
                lines.append(f"- 🎯 建議：{_ev['portfolio_action']}")
            if _ev.get("watch"):
                _w = "；".join(_ev["watch"])
                lines.append(f"- 👀 觀察點：{_w}")

    # 二之四、授權邊界（2026-11-04：凍結令期間「再平衡／風控／履約／加碼」分流，資料源 trade_intent_policy.json）
    _tip = load("trade_intent_policy.json", {}) or {}
    _intents = _tip.get("intents") or {}
    if _intents:
        _fz = _tip.get("freeze") or {}
        lines += ["", "## 二之四、授權邊界（凍結令期間）", ""]
        _fz_state = "🔴 生效中" if _fz.get("active") else "🟢 未生效"
        lines.append(f"> {_fz_state}，至 {_fz.get('until','—')}；來源：{_tip.get('source','')}")
        lines.append("")
        lines.append("| 動作類型 | 凍結期是否允許 | 是否算再平衡 | 說明 |")
        lines.append("|---|---|---|---|")
        for _k, _v in _intents.items():
            _ok = "✅ 允許" if _v.get("allowed_during_freeze") else "⛔ 不允許"
            _isrb = "是" if _v.get("counts_as_rebalance") else "否"
            lines.append(f"| {_v.get('label', _k)} | {_ok} | {_isrb} | {_v.get('note','')} |")
        if _tip.get("recording_rule"):
            lines.append("")
            lines.append(f"- 📝 **紀錄規則**：{_tip['recording_rule']}")

    # 二之一、資金訊號 × 投資狀況 × 動作（2026-08-23 核准：對照表嵌評估開頭）
    # 2026-09-13：現況/動作文字改由 buckets（snapshot）＋ plan_rows（radar_state.weekly_plan）推導，禁止貼死
    _bkt = {n: (a, t) for n, a, t, _twd2, _c2 in buckets}
    _row_of = {(_r.get("類別") or "").strip(): (_r.get("內容") or "") for _r in (plan_rows or [])}
    _brief = lambda _t: ((_t.split("→")[0] or _t).strip() if _t else "")
    _tw_p, _tw_t = _bkt.get("台股", (0, 0))
    _bd_p, _bd_t = _bkt.get("債券", (0, 0))
    sig_action = {
        "台股": (f"台股（{_tw_p:.1f}% {'低配' if _tw_p < _tw_t else '超配'} {_tw_p - _tw_t:+.1f}pp）",
                 _brief(_row_of.get("台股")) or "⏸ 等訊號"),
        "黃金": ("避險衛星（已結案）", "⛔ 已結案 2026-10-30：目標作廢、不再加碼；部位保留不賣"),
        "原油": ("避險衛星（已結案）", "⛔ 已結案 2026-10-30：目標作廢、不再建倉"),
        "美債10年": (f"債券（{_bd_p:.1f}% vs 目標{_bd_t}%）", _brief(_row_of.get("債券")) or "⏸ 等 US30Y<5.30% 才新增"),
        "台幣": ("全資產（匯率）", "⚪ 中性：台幣走升，台股順勢加分"),
    }
    lines += ["", "## 二之一、資金訊號 × 投資狀況 × 動作", "",
              "| 資金訊號 | 流向 | 影響資產（現況） | 建議動作 |", "|---|---|---|---|"]
    for k in ["台股", "黃金", "原油", "美債10年", "台幣"]:
        v = radar.get("signals", {}).get(k, {})
        color = v.get("color", "⚪")
        _a, _act = sig_action.get(k, ("—", "—"))
        _note = v.get("note", "—").split("—")[0].strip()[:20]
        lines.append(f"| {color} {k} | {_note} | {_a} | {_act} |")

    lines += ["", "## 三、緊急應變重點（併入再平衡）", ""]
    try:
        _em = load("data/emergency_llm_analysis.json", {})
        _fr = _em.get("full_report", "")
        # P0-1（2026-09-30）：緊急應變內文若為前一日產出 → 其中資產／負債／覆蓋率屬當時快照，
        # 不得偽裝成今日現況（原清償前舊值會經此路徑流進日報）。
        _em_d = str(_em.get("date") or "")[:10]
        # P0-1（2026-09-30）：以當日真值覆蓋歷史內文中的清償前舊金額
        try:
            from sot_targets import refresh_stale_amounts as _refresh
            _fr = _refresh(_fr, s)
        except Exception:
            pass
        if _em_d and _em_d != TODAY:
            lines.append(f"> ⚠️ **歷史內文（as_of={_em_d}）**：下列資產／負債／覆蓋率為當時快照，"
                         f"**非 {TODAY} 現況**；當日真值見日報第 1 章。")
        _i = _fr.find("六、風控檢查")
        if _i > -1:
            lines.append(_fr[_i:_i+700])
        lines.append(f"（來源：{_em.get('generated_at','')[:16]}）")
    except Exception:
        lines.append("無緊急應變資料")

    lines += ["", "## 四、本週動作清單（承接零區裁定）", ""]
    for name, light, desc, tag in actions:
        lines.append(f"- **{name}**（{tag}）：{desc}")

    # 2026-12-01 限額模式：標題一律依 buy_limit_state 四態（禁「可執行」字樣，
    #   避免被誤讀為已取得交易授權）
    try:
        from sot_targets import buy_limit_state as _bls
        _bl5 = _bls(s)
    except Exception:
        _bl5 = {"state": "FROZEN", "理由": "限額狀態無法計算 → fail-closed",
                "單筆可下": 0, "月剩餘": 0, "批數可下": 0, "suspend_reasons": []}
    _st5 = _bl5.get("state")
    if _st5 == "ACTIVE_LIMITED":
        _plan_hdr = (f"限額模式｜單筆 ≤{float(_bl5.get('單筆可下') or 0):,.0f}、"
                     f"月剩餘 {float(_bl5.get('月剩餘') or 0):,.0f}、"
                     f"批數可下 {int(_bl5.get('批數可下') or 0)}"
                     f"（須逐批下令，系統不自動下單）")
    elif _st5 == "SUSPENDED_CLEARED":
        _plan_hdr = "⏸️ 恢復條件已符合，待人工授權（目前不可買）"
    elif _st5 == "SUSPENDED":
        _plan_hdr = ("⛔ 風控暫停：" +
                     "；".join(_bl5.get("suspend_reasons") or ["條件成立"]))
    else:
        _plan_hdr = "⛔ " + str(_bl5.get("理由") or "不可買")
    lines += ["", f"## 五、🎯 本週交易計畫（{_plan_hdr}）", ""]
    try:
        _rot = s.get("rotation_recommendation", {})
        for p in _rot.get("交易計畫", []):
            if p.get("金額", 0) > 0:
                # 2026-12-01：現金保留不是「買」，原寫法一律印「買」會誤導
                _verb = "保留" if str(p.get("產業") or "") == "現金保留" else "買"
                lines.append(f"- **{_verb}** **{p['標的']}** {p['金額']:,} 元｜{p['節奏']}（{p['理由']}）")
        # 2026-12-01 修復（A）：裁決若未取得買進授權，必須明示已暫停執行，
        #   避免歷史裁決金額被讀成當日可執行金額。
        try:
            import sot_targets as _st5
            _ig5 = _st5.investment_gate(s)
            if not _ig5.get("買進授權"):
                lines.append("")
                lines.append("**⛔ 本裁決目前暫停執行**：未取得買進授權 — " +
                             "；".join(_ig5.get("不可買原因") or []) +
                             "（LTV 合格 ≠ 投資解凍 ≠ 買進授權；下列金額僅為凍結前核定上限）")
        except Exception as _e5:
            lines.append(f"")
            lines.append(f"**⛔ 買進授權無法判定（{type(_e5).__name__}）→ fail-closed，視為暫停執行**")
        # 2026-11-19 使用者核准：裁決以資料驅動呈現（引擎原案不動，避免計算與裁決混寫）
        # 血淚：曾放在 rotation_recommendation.裁決_20261119，但該 dict 每次由雷達重產、
        # 整包覆寫 → 裁決靜默消失。改讀獨立穩定鍵 rebalance_weekly_plan_verdict。
        _vg = s.get("rebalance_weekly_plan_verdict")
        if _vg and _vg.get("日期") == TODAY:
            lines.append("")
            lines.append(f"**⛔ 裁決（{_vg.get('裁決','')}）** — {_vg.get('裁決者','')}")
            for _r in _vg.get("理由", []):
                lines.append(f"- {_r}")
            if _vg.get("修正後執行條件"):
                lines.append("- **修正後執行條件（三項同時成立）**：" + "；".join(_vg["修正後執行條件"]))
            if _vg.get("修正後標的"):
                lines.append(f"- **修正後標的**：{_vg['修正後標的']}｜**金額上限**：{_vg.get('金額上限',0):,}")
            if _vg.get("節奏"):
                lines.append(f"- **節奏**：{_vg['節奏']}")
            _bt = _vg.get("分批修正")
            if _bt:
                for _k in ("原案缺陷", "首批條件", "後續批次", "期限"):
                    if _bt.get(_k):
                        lines.append(f"  - **{_k}**：{_bt[_k]}")
    except Exception:
        pass

    # 五之二、產業深度討論（2026-08-23：只對有動作產業 ✅/⏸/🔴，LLM 質化）
    try:
        _dd = s.get("sector_deep_dive", {})
        if _dd:
            lines += ["", "## 五之二、💬 產業深度討論（僅有動作產業）", ""]
            for _ind, _txt in _dd.items():
                lines.append(f"### {_ind}\n{_txt}")
    except Exception:
        pass

    lines += ["", "## 六、乾粉與風險紅線檢查", ""]
    _al_rows = dry_alloc()
    _al_txt = "｜".join(f"{_n} {_a}" for _n, _a, _v in _al_rows) if _al_rows else "（snapshot 無乾粉分配表）"
    _cw = cash_caliber(s)
    lines.append(f"- {dry_display(_cw)}（現金 {_cw['cash']:,.0f} − 生活底線 {_cw['life']:,.0f}）｜{_al_txt}")
    # 2026-10-07 裁決：美元曝險僅顯示、不觸發（advisory_only 由 usd_exposure_sync.py 寫入）
    _usd_adv = bool(((s.get("usd_exposure_monitor") or {}).get("advisory_only")))
    # 2026-11-14：雙口徑並列會誤讀（68.6% 含已避險 6.2%，門檻判的是 62.4%）→ 明寫差異
    _usd_cur = ((s.get("usd_exposure_monitor") or {}).get("current") or {})
    _usd_gross = _usd_cur.get("合計")
    _usd_hgd = _usd_cur.get("已避險")
    _usd_adv_txt = _usd_tier_text(s) + "（僅顯示）"
    if isinstance(_usd_gross, (int, float)) and isinstance(_usd_hgd, (int, float)):
        _usd_adv_txt = (f"{_usd_tier_text(s)}（僅顯示；總計價 {_usd_gross:.1f}%，"
                        f"已避險 {_usd_hgd:.1f}% 不計入匯率風險）")
    for name, val, limit, triggered in [
        ("US30Y", f"{us30y:.2f}%" if us30y else "—", "≥5.30%", us30y and us30y >= 5.30),
        ("美元曝險", f"{usd_pct:.0f}%",
         (_usd_adv_txt if _usd_adv else f"紅線 {_usd_cap_fn(s):.0f}%"),
         (False if _usd_adv else usd_pct > float(_usd_cap_fn(s) or 63))),
        ("高科技", f"{tech:.1f}%", "紅線 30%", tech > 30),
    ]:
        st = (f"🟡 {_usd_tier(s, usd_pct)}（僅顯示）" if (_usd_adv and name == "美元曝險")
              else ("🔴 觸發" if triggered else "🟢 安全"))
        lines.append(f"- {name} {val}（{limit}）：{st}")
    _lif_st = "✅ 達標" if _cw["life_ok"] else "🔴 未達標"
    # 2026-09-27：現金底線單一口徑（追繳緩衝取消）→ 只列一行，不再有「合計底線／追繳緩衝」
    lines.append(f"- 現金｜現金底線 {_cw['life']:,.0f}（單一口徑；現 {_cw['cash']:,.0f}）：{_lif_st} → {dry_display(_cw)}")

    lines += ["", "## 七、里程碑時程", ""]
    _ms_rows = milestones_next(6)
    for d, t2, _lv in _ms_rows:
        lines.append(f"- {d}：{t2}")
    if not _ms_rows:
        lines.append("- （schedule_events.json 無未來事件）")
    lines.append(f"- 整池質押：{_pf.pledge_status_line(style='short')}")

    _act_rows = [(_r.get("類別") or "").strip() for _r in (plan_rows or []) if (_r.get("動作") or "").startswith("🟢")]
    _concat = "、".join(_act_rows) if _act_rows else "無（全數按兵不動，等質押撥款）"
    lines += ["", "## 八、結論", f"**本週動作：主動項 = {_concat}；其餘按兵不動。**",
              f"最大等待：整池質押 {_pf.pledge_status_line(style='short')} → 撥款到位即清償高息負債。", ""]
    out = BASE / f"rebalance_summary_{TODAY}.md"
    # 2026-10-13（TD-20261013-13）備案｜縮小重跑 scope：
    #   正典（已審查版，特徵＝含「全源整合對照」節）**不得被自動重跑覆蓋**。
    #   理由（已取證）：正典不只多了「零、」節，還改了「一、」節表格結構（可接受範圍／判定欄）
    #   與多處判斷性文字（裁定／靜默等）—— 產生器無法安全機械重現，硬編即為假造（違反 no-hardcode）。
    #   故自動重跑改寫 .auto.md 供比對；正典更新一律走受控流程（檔案變更必經真 CIO 審查）。
    _protected = False
    try:
        if out.exists() and "全源整合對照" in out.read_text(encoding="utf-8"):
            _protected = True
    except Exception:
        _protected = False
    if _protected:
        out = BASE / f"rebalance_summary_{TODAY}.auto.md"
    out.write_text("\n".join(lines), encoding="utf-8")
    if _protected:
        print(f"🛡️ 正典受保護：自動版寫入 {out.name}（未覆蓋 rebalance_summary_{TODAY}.md）")
    print(f"✅ 再平衡評估已產出: {out}")
    # 2026-09-14：同步產出手機可讀 HTML（主儀表板「📌 再平衡評估」按鈕 glob rebalance_eval_*.html
    # 原本無產生器 → 永遠停在 9/5）。md 仍是唯一真值，HTML 由它重生成。
    try:
        _ev = BASE / f"rebalance_eval_{TODAY}.html"
        if _ev.exists() and "全源整合對照" in _ev.read_text(encoding="utf-8", errors="ignore"):
            print(f"🛡️ 正典受保護：{_ev.name} 已存在且含全源整合節 → 不重渲染")
        else:
            import build_rebalance_eval_html as _beh
            _beh.build(TODAY)
    except Exception as _e:
        print(f"⚠️ 再平衡評估 HTML 產生失敗（md 已產出，不影響管線）: {_e}")
    return out

def main():
    # GICS 產業穿透（Phase 1：先重算再讀，確保儀表板數字最新）
    try:
        import industry_penetration as _ip
        _ip.main()
    except Exception:
        pass
    # 輪動引擎（Phase 3：資金流向 × 產業缺口 → 乾粉建議）
    try:
        import rotation_engine as _re
        _re.main()
    except Exception:
        pass
    # 產業深度討論（2026-08-23 折衷版：只對有動作產業 ✅/⏸/🔴，LLM 質化）
    try:
        import sector_deep_dive as _sdd
        _sdd.main()
    except Exception:
        pass
    s = load("snapshot.json", {})
    radar = load("radar_state.json", {})
    pen = s.get("penetration", {})
    apct, atwd, tgt = pen.get("actual_pct", {}), pen.get("actual_twd", {}), pen.get("targets", {})
    total = s.get("total_assets", 0)
    # 2026-09-29：頁面 KPI 現金一律可動用口徑（扣質押撥款指定清償款）
    from sot_targets import restricted_cash as _rst_fn
    cash = max(0.0, float(s.get("cash_total") or 0) - _rst_fn(s))
    monthly_inc = sot_monthly_income(s)   # 2026-10-10：單一入口（原寫死退路 228,751）
    monthly_exp = sot_monthly_expense(s)
    surplus = monthly_inc - monthly_exp
    coverage = monthly_inc / monthly_exp * 100 if monthly_exp else 0
    # ── 2026-09-27：被動現金流三情境 + FI 跑道（口徑單一來源 passive_caliber）──
    # ── 2026-09-28：加第四軌「極端情境」（保守配息再 −20%）＝ FI 跑道分母 ──
    # 注意：「月盈餘」KPI 是含薪資的 monthly_income 口徑，與本卡片的被動口徑不同，不可混用。
    _pcs = _pcal.scenarios(s)
    _passive_card = (
        '<div class="card"><h2>💰 被動現金流與 FI 跑道（四情境）</h2>'
        '<table><tr><th>情境</th><th class="num">月被動</th><th class="num">覆蓋率</th>'
        '<th class="num">月盈餘／缺口</th><th class="num">FI 跑道</th></tr>'
        f'<tr><td>🟢 保守底線（判準）</td><td class="num">{_pcs["con"]["income"]:,.0f}</td>'
        f'<td class="num">{_pcs["con"]["coverage"]:.1f}%</td>'
        f'<td class="num">{_pcs["con"]["surplus"]:+,.0f}</td>'
        f'<td class="num">{_pcal.runway_text(_pcs["con"]["runway_days"])}</td></tr>'
        f'<tr><td>🟢 當月實收</td><td class="num">{_pcs["act"]["income"]:,.0f}</td>'
        f'<td class="num">{_pcs["act"]["coverage"]:.1f}%</td>'
        f'<td class="num">{_pcs["act"]["surplus"]:+,.0f}</td>'
        f'<td class="num">{_pcal.runway_text(_pcs["act"]["runway_days"])}</td></tr>'
        f'<tr><td>🟡 壓力情境（判準）</td><td class="num">{_pcs["stress"]["income"]:,.0f}</td>'
        f'<td class="num">{_pcs["stress"]["coverage"]:.1f}%</td>'
        f'<td class="num {"red" if _pcs["stress"]["surplus"] < 0 else "green"}">{_pcs["stress"]["surplus"]:+,.0f}</td>'
        f'<td class="num">{_pcal.runway_text(_pcs["stress"]["runway_days"])}</td></tr>'
        f'<tr><td>🔴 極端情境（參考）</td><td class="num">{_pcs["extreme"]["income"]:,.0f}</td>'
        f'<td class="num">{_pcs["extreme"]["coverage"]:.1f}%</td>'
        f'<td class="num red">{_pcs["extreme"]["surplus"]:+,.0f}</td>'
        f'<td class="num">{_pcal.runway_text(_pcs["extreme"]["runway_days"])}</td></tr></table>'
        '<div style="font-size:11px;color:var(--sub);margin-top:8px">'
        '保守底線＝判準層（配息基本值＋房租常態）｜當月實收＝配息實收＋房租實收｜'
        '壓力情境＝單因子取較差（常態配息 −20% 或 洲際W 空置，不疊加；<b>留停判準</b>）｜極端情境＝配息掉到保守值再 −20%＋空置（雙因子，跑道分母）。'
        'FI 跑道＝現金 ÷ 月缺口；「月盈餘」KPI 為含薪資口徑，與本表不同。</div></div>' 
    )
    # 2026-10-07 裁決②：口徑統一＝usd_exposure_monitor.current.合計（單一真值；原讀 top-level usd_exposure_pct）
    _usd_cur = ((s.get("usd_exposure_monitor") or {}).get("current") or {})
    usd_pct = float(_usd_cur.get("匯率曝險合計", _usd_cur.get("合計")) or s.get("usd_exposure_pct") or 0)
    # 2026-10-16：原第三段 fallback 寫死 8/22 舊值 17.5（缺鍵時印出舊數字＝假真值）。
    # 改以 snapshot 穿透真值為最後一道，不再退舊常數（缺值即 None → 交由渲染端判定）。
    tech = (s.get("industry_penetration", {}).get("產業", {}).get("資訊科技", {}).get("佔比")
            or s.get("sector_penetration", {}).get("高科技/半導體", {}).get("佔比_估")
            or s.get("penetration", {}).get("actual_pct", {}).get("美股市值型成長_科技"))
    us30y = load("us30y_state.json", {}).get("last_rate")

    # ── 五桶 ──
    buckets = [
        ("台股", apct.get("台股市值型成長", 0), tgt.get("台股市值型目標", 12), atwd.get("台股市值型成長", 0), "#3b82f6"),
        ("美股", apct.get("美股市值型成長", 0), tgt.get("美股市值型目標", 30), atwd.get("美股市值型成長", 0), "#ef4444"),
        ("防守", apct.get("防守型配息", 0), tgt.get("配息型目標", 17), atwd.get("防守型配息", 0), "#22c55e"),
        ("債券", apct.get("債券", 0), tgt.get("債券型目標", 30), atwd.get("債券", 0), "#f59e0b"),
        ("現金", apct.get("現金/安全網", 0), tgt.get("現金目標", 10), atwd.get("現金/安全網", 0), "#94a3b8"),
    ]
    # 2026-11-14：五桶只佔 96.1%，缺的 3.9% 是指定用途款 90 萬＋避險衛星 →
    # 補「其他」列讓「五桶＋指定款＋衛星＝總資產」不變量在畫面上可驗，不再讓 3.9% 憑空消失。
    _used = sum(b[3] for b in buckets)
    _total_ta = float(s.get("total_assets") or 0)
    if _total_ta > 0:
        _rest_ta = _total_ta - _used
        if _rest_ta > _total_ta * 0.001:
            buckets.append(("其他", _rest_ta / _total_ta * 100, None, _rest_ta, "#cbd5e1"))
    bar_rows = ""
    for name, act, t, twd, color in buckets:
        if t is None:
            bar_rows += f"""
        <div class="bucket">
          <div class="bucket-head"><span class="bucket-name">{name}</span><span class="bucket-val">{act:.1f}% <small>/ 指定款＋避險衛星</small></span><span class="gap green">—</span></div>
          <div class="bar-track"><div class="bar-fill" style="width:{min(act / 55 * 100, 100):.1f}%;background:{color}"></div></div>
          <div class="bucket-twd">{twd/1e4:.0f} 萬</div>
        </div>"""
            continue
        gap = act - t
        w = min(act / 55 * 100, 100)
        tw = min(t / 55 * 100, 100)
        gap_cls = "green" if abs(gap) <= 2 else ("yellow" if abs(gap) <= 5 else "red")
        bar_rows += f"""
        <div class="bucket">
          <div class="bucket-head"><span class="bucket-name">{name}</span><span class="bucket-val">{act:.1f}% <small>/ 目標 {t}%</small></span><span class="gap {gap_cls}">{gap:+.1f}pp</span></div>
          <div class="bar-track"><div class="bar-fill" style="width:{w:.1f}%;background:{color}"></div><div class="bar-target" style="left:{tw:.1f}%"></div></div>
          <div class="bucket-twd">{twd/1e4:.0f} 萬</div>
        </div>"""

    # ── 雷達 ──
    radar_cards = ""
    sig_meta = {"台股": "#22c55e", "黃金": "#f59e0b", "原油": "#ef4444", "美債10年": "#3b82f6", "台幣": "#94a3b8"}
    for k in ["台股", "黃金", "原油", "美債10年", "台幣"]:
        v = radar.get("signals", {}).get(k, {})
        color = v.get("color", "⚪")
        locked = " 🔒LOCKED" if v.get("locked") else ""
        border = "#22c55e" if color.startswith("🟢") else ("#ef4444" if color.startswith("🔴") else ("#f59e0b" if color.startswith("🟡") else "#64748b"))
        radar_cards += f"""
        <div class="card rcard" style="border-top:3px solid {border}">
          <div class="r-signal">{color}</div>
          <div class="r-name">{k}{locked}</div>
          <div class="r-note">{v.get('note', '—')}</div>
        </div>"""

    # ── 政策面標註（2026-08-29：Jackson Hole 華許放鷹 + 美委石油協議 + 伊朗戰爭 SPR）──
    _pn = radar.get("policy_notes") or {}
    if _pn:
        _pn_html = f"""
        <div class="card" style="border:1px solid #f59e0b;background:linear-gradient(135deg,#1a1408,#131a26)">
          <h2>🏛️ 政策面</h2>
          <div style="font-size:11px;color:#9ca3af;margin-bottom:8px">{_pn.get('來源','')}（{_pn.get('記錄時間','')}）</div>"""
        _nums = ["①", "②", "③", "④", "⑤", "⑥", "⑦", "⑧", "⑨", "⑩"]
        for _i, k in enumerate([_kk for _kk in _pn if str(_kk).startswith("新聞")]):
            v = _pn.get(k, {})
            if v:
                _n = _nums[_i] if _i < len(_nums) else f"{_i+1}. "
                _pn_html += f"""
          <div style="margin-bottom:8px;padding:8px 10px;background:#0b0f17;border-radius:8px;border-left:3px solid #f59e0b">
            <div style="font-weight:700;font-size:12px;color:#fbbf24">{_n}{str(k).split('_',1)[-1]}</div>
            <div style="font-size:11px;color:#e5e7eb;margin-top:3px">{v.get('內容','')}</div>
            <div style="font-size:10px;color:#9ca3af;margin-top:3px">影響：{v.get('對資產影響','')}</div>
          </div>"""
        if _pn.get("原油綜合判斷"):
            _pn_html += f"""
          <div style="padding:8px 10px;background:#ef44441a;border-radius:8px;border-left:3px solid #ef4444;font-size:11px;color:#fca5a5;margin-top:4px">
            🛢️ 原油綜合判斷：{_pn['原油綜合判斷']}</div>"""
        if _pn.get("債券升息敏感度"):
            _pn_html += f"""
          <div style="padding:8px 10px;background:#3b82f61a;border-radius:8px;border-left:3px solid #3b82f6;font-size:11px;color:#93c5fd;margin-top:4px">
            💵 債券升息敏感度：{_pn['債券升息敏感度']}</div>"""
        _pn_html += "</div>"
    else:
        _pn_html = ""

    # ── 總體事件（2026-11-04：期中選舉等；資料源 macro_events.json，禁寫死）──
    _mac = load("macro_events.json", {}) or {}
    _mevents = [e for e in (_mac.get("events") or []) if isinstance(e, dict)]
    if _mevents:
        _mac_src = _mac.get("source_note", "")
        _mac_upd = _mac.get("updated_at", "")
        _macro_html = (
            '<div class="card" style="border:1px solid #38bdf8;background:linear-gradient(135deg,#08131f,#131a26)">'
            "<h2>🗳️ 總體事件</h2>"
            f'<div style="font-size:11px;color:#9ca3af;margin-bottom:8px">{_mac_src}（更新 {_mac_upd}）</div>'
        )
        if _mac.get("analysis_note"):
            _macro_html += f'<div style="font-size:10px;color:#fbbf24;margin-bottom:8px">⚠️ {_mac["analysis_note"]}</div>'
        for _ev in _mevents:
            _macro_html += '<div style="padding:8px 10px;background:#0b0f17;border-radius:8px;border-left:3px solid #38bdf8;margin-bottom:8px">'
            _macro_html += f'<div style="font-weight:700;font-size:12px;color:#7dd3fc">{_ev.get("date","")}｜{_ev.get("title","")}</div>'
            _macro_html += f'<div style="font-size:10px;color:#9ca3af;margin-top:2px">{_ev.get("status","")}</div>'
            for _f in (_ev.get("facts") or []):
                _macro_html += f'<div style="font-size:11px;color:#e5e7eb;margin-top:3px">• <b>{_f.get("k","")}</b>：{_f.get("v","")}</div>'
            if _ev.get("market_reaction"):
                _macro_html += f'<div style="font-size:11px;color:#86efac;margin-top:4px">📈 {_ev["market_reaction"]}</div>'
            if _ev.get("implications"):
                _macro_html += '<div style="font-size:11px;color:#cbd5e1;margin-top:5px">對配置的含義（系統推論）：</div>'
                for _imp in _ev["implications"]:
                    _macro_html += f'<div style="font-size:10.5px;color:#94a3b8;margin-left:8px">– {_imp}</div>'
            if _ev.get("portfolio_action"):
                _macro_html += f'<div style="font-size:11px;color:#fca5a5;margin-top:5px">🎯 {_ev["portfolio_action"]}</div>'
            if _ev.get("watch"):
                _mw = "；".join(_ev["watch"])
                _macro_html += f'<div style="font-size:10.5px;color:#fbbf24;margin-top:4px">👀 {_mw}</div>'
            _macro_html += "</div>"
        _macro_html += "</div>"
    else:
        _macro_html = ""

    # ── 授權邊界（凍結令期間動作分流；資料源 trade_intent_policy.json）──
    _tip = load("trade_intent_policy.json", {}) or {}
    _intents = _tip.get("intents") or {}
    if _intents:
        _fz = _tip.get("freeze") or {}
        _fz_state = "🔴 生效中" if _fz.get("active") else "🟢 未生效"
        _intent_html = (
            '<div class="card" style="border:1px solid #a78bfa">'
            "<h2>🔐 授權邊界（凍結令期間）</h2>"
            f'<div style="font-size:11px;color:#c4b5fd;margin-bottom:8px">{_fz_state}，至 {_fz.get("until","—")}</div>'
        )
        for _k, _v in _intents.items():
            _ok = _v.get("allowed_during_freeze")
            _ok_color = "#34d399" if _ok else "#f87171"
            _ok_badge = "✅ 允許" if _ok else "⛔ 不允許"
            _isrb = "（算再平衡）" if _v.get("counts_as_rebalance") else ""
            _lbl = _v.get("label", _k)
            _nt = _v.get("note", "")
            _intent_html += (
                '<div style="font-size:11px;margin-bottom:6px;padding:6px 8px;background:#0b0f17;border-radius:6px">'
                f'<span style="color:{_ok_color};font-weight:700">{_ok_badge}</span> '
                f'<b style="color:#e5e7eb">{_lbl}</b>'
                f'<span style="color:#9ca3af">{_isrb}</span>'
                f'<div style="color:#94a3b8;font-size:10.5px;margin-top:2px">{_nt}</div></div>'
            )
        if _tip.get("recording_rule"):
            _rr = _tip["recording_rule"]
            _intent_html += f'<div style="font-size:10px;color:#fbbf24;margin-top:6px">📝 {_rr}</div>'
        _intent_html += "</div>"
    else:
        _intent_html = ""

    # ── 本週投資計劃（2026-09-13 v3：動態全資產面結論）──
    # 單一來源 = radar_state.weekly_plan.rows（institutional_flow.py 產出），禁止貼死字串
    # 2026-10-24 v4：落後 ≤5 天改「標註資料日顯示」，不再整段產生失敗；>5 天仍 fail-closed
    _plan_rows = []
    _wp_stale_msg = ""
    _wp_stale = False
    _wp_date = ""
    try:
        _rs = json.loads((Path(__file__).resolve().parent / "radar_state.json").read_text(encoding="utf-8"))
        _wp = _rs.get("weekly_plan", {}) or {}
        _plan_rows, _wp_stale_msg = weekly_plan_rows(_rs, TODAY, s)
        _wp_date = str(_wp.get("日期") or "")[:10]
        _wp_stale = bool(_plan_rows) and bool(_wp_stale_msg)
        if _wp_stale_msg:
            print(f"⚠️ {_wp_stale_msg}")
        _date_lbl = str(_wp.get("日期") or TODAY).split("T")[0]
        try:
            _y, _m, _d = _date_lbl.split("-")
            _plan_title_date = f"{int(_m)}/{int(_d)}"
        except Exception:
            _plan_title_date = _date_lbl
        if not _plan_rows:
            raise ValueError(_wp_stale_msg or "radar_state.weekly_plan.rows 為空（請先跑 institutional_flow.py）")
        _plan_html = "".join(
            f"<div style=\"margin-bottom:6px;font-size:11px;color:#d1fae5\">"
            f"{r.get('動作','')} <b>{r.get('類別','')}</b>：{r.get('內容','')}</div>"
            for r in _plan_rows
        )
        _wp_banner = ""
        if _wp_stale:
            _wp_banner = (
                "<div style=\"margin:6px 0 10px;padding:8px 10px;border-radius:8px;"
                "background:#78350f;border-left:3px solid #f59e0b;font-size:11px;color:#fde68a\">"
                f"⚠️ 本計劃為 {_wp_date} 版，非今日（{TODAY}）。內容含當時佔比，"
                "今日真值請以本頁五桶卡為準。</div>")
        _plan_html = f"""
        <div class="card" style="border:1px solid #10b981;background:linear-gradient(135deg,#06281a,#131a26)">
          <h2>📋 本週投資計劃（{_plan_title_date}{' 版・' if _wp_stale else ' '}全資產面結論）</h2>
          {_wp_banner}
          {_plan_html}
        </div>"""
    except Exception as _e2:
        _plan_html = (f"<div class='card' style='border:1px solid #ef4444'><h2>📋 本週投資計劃</h2>"
                      f"<div style='font-size:11px;color:#f87171'>產生失敗: {_e2}</div></div>")

    # ── 動作建議（8/22：防守合併口徑動態讀）──
        # ── 動作建議（8/22：防守合併口徑動態讀）──
    _def_pct = s.get("defensive_combined_metric", {}).get("佔比", 69.5)
    # 同源：動作建議卡直接由 radar_state.weekly_plan.rows 推導（禁止另寫一份貼死數字）
    _tag_of = {"🟢": "主動", "🔴": "觸發", "⏸️": "待命", "💰": "守線", "✅": "已執行", "🔍": "追蹤", "📊": "情報"}
    actions = [((_r.get("類別") or "—").strip(), (_r.get("動作") or "⚪").strip(),
                (_r.get("內容") or "").strip(), _tag_of.get((_r.get("動作") or "").strip(), "參考"))
               for _r in _plan_rows]
    if not actions:
        actions = [("—", "⚪", "radar_state.weekly_plan 無資料", "待更新")]
    _active = [a[0] for a in actions if a[1].startswith("🟢")]
    _action_txt = (f"<b style=\"color:var(--grn)\">{'、'.join(_active)}</b>，其餘按兵不動" if _active
                   else "全數按兵不動（等質押撥款）")
    action_cards = ""
    for name, light, desc, tag in actions:
        action_cards += f"""
        <div class="card acard">
          <div class="a-head"><b>{name}</b><span class="tag">{tag}</span></div>
          <div class="a-light">{light}</div>
          <div class="a-desc">{desc}</div>
        </div>"""

    # ── 產業穿透 ──
    sec_rows = ""
    _sec_all = s.get("sector_penetration", {}) or {}
    # 2026-11-12：改動態巡覽（數值由 industry_penetration 派生；新增產業組自動出現，不再寫死 key 清單）
    _sec_order = ["高科技/半導體", "金融/電信", "醫療/公用事業/不動產", "民生/工業/原物料",
                  "固收與現金", "其他/未分類", "實物避險-黃金", "實物避險-石油"]
    _sec_keys = [k for k in _sec_order if k in _sec_all] + \
                [k for k in _sec_all if k not in _sec_order and isinstance(_sec_all[k], dict)]
    for k in _sec_keys:
        v = _sec_all.get(k, {})
        if not v:
            continue
        amt = v.get("金額_估", v.get("金額", 0)) or 0
        pct = v.get("佔比_估", "—")
        st = v.get("狀態", "")
        sec_rows += f"<tr><td>{k}</td><td class='num'>{amt:,}</td><td class='num'>{pct}</td><td>{st}</td></tr>"

    # ── 乾粉 ──
    # 2026-10-11 工單A：移除 snapshot.乾粉執行_0926（9/29 舊值 119,182）的回退來源。
    #   乾粉＝可動用現金 − 現金底線，可為負（短少）；顯示一律走 sot_targets.dry_display。
    _cw0 = cash_caliber(s)
    dry_cur = _cw0["dry_signed"]

    # ── 質押 ──
    pledge = s.get("質押計畫", {})
    # 2026-09-29 修：撥款入帳後仍顯示「未質押」＝標籤與狀態脫鉤（使用者抓包）
    _pfx = "已質押" if _pf.pledge_facts(s)["已撥款"] else "未質押"
    ltv_txt = f"{_pfx}（{_pf.pledge_status_line(style='card')}）"
    # 2026-12-25 使用者核准：留停防線（掛既有 11/16 LTV 階段，不自建第二套門檻）
    _sd = s.get("sabbatical_defense_20261225") or {}
    _sdb_ladder = ""
    if _sd:
        _steps = "".join(
            f'<div style="font-size:11.5px;color:#cbd5e1">· <b>{r.get("區段","")}</b> → {r.get("動作","")}</div>'
            for r in (_sd.get("留停專屬動作") or [])
        )
        _sdb_ladder = (
            '<div style="font-size:11.5px;color:#94a3b8;margin:0 0 6px">'
            f'留停防線（{_sd.get("核准","")}｜沿用既有 LTV 階段）：{_sd.get("不動用","")}</div>{_steps}'
        )

    # ── 本週乾粉輪動建議（Phase 3：讀 snapshot.rotation_recommendation + 交易計畫）──
    rot_html = ""
    try:
        rot = s.get("rotation_recommendation", {})
        if rot and rot.get("建議"):
            # 交易計畫（明確買什麼/金額/節奏）
            tp_rows = ""
            for p in rot.get("交易計畫", []):
                tp_rows += (f"<tr><td><b>{p['產業']}</b></td><td>{p['標的']}</td>"
                            f"<td class='num' style='color:#4ade80'>{p['金額']:,}</td>"
                            f"<td style='font-size:11px'>{p['節奏']}</td></tr>")
            rec_rows = ""
            for r in rot.get("建議", []):
                tgt_txt = f"目標 {r.get('目標')}%" if r.get("目標") else f"紅線 {r.get('紅線')}%"
                rec_rows += (f"<tr><td><b>{r['產業']}</b><br><span style='font-size:10px;color:var(--sub)'>{'、'.join(r.get('標的', []))}</span></td>"
                             f"<td class='num'>{r.get('現況', 0):.1f}%</td><td class='num'>{tgt_txt}</td>"
                             f"<td class='num'>{r.get('資金分數', 0):+d}</td><td>{r['動作']}</td></tr>")
            av_rows = ""
            for r in rot.get("避開", [])[:3]:
                av_rows += f"<tr><td>{r['產業']}</td><td class='num'>{r.get('現況',0):.1f}%</td><td>{r['動作']}</td><td style='font-size:10.5px'>{r['理由']}</td></tr>"
            # 產業深度討論（8/23：sector_deep_dive，只對有動作產業）
            dd_html = ""
            _dd = s.get("sector_deep_dive", {})
            for _ind, _txt in _dd.items():
                dd_html += (f"<div style='margin-top:8px;padding:8px 10px;background:#111a2e;border-radius:6px;"
                            f"border-left:3px solid #38bdf8'><b style='color:#7dd3fc'>💬 {_ind}</b><br>"
                            f"<span style='font-size:11.5px;color:var(--txt);line-height:1.6'>{_txt.replace(chr(10),'<br>')}</span></div>")
            dd_block = (f"<div style='margin-top:10px'><div style='font-size:12px;font-weight:700;color:#94a3b8'>💬 產業深度討論（LLM，僅有動作產業）</div>{dd_html}</div>"
                        if dd_html else "")
            # 2026-09-21：ETF 類型資金桶另列一行（不計入產業資金分數，避免 ETF 賣壓被誤讀為產業賣壓）
            etf_html = ""
            try:
                for _b, _v in (rot.get("ETF資金") or {}).items():
                    etf_html += (f"<div style='font-size:10.5px;color:var(--sub);margin-top:4px'>"
                                 f"ℹ️ ETF資金「{_b}」{_v.get('法人淨買賣超',0)/1e6:+.0f}百萬（{_v.get('方向','')}）"
                                 f"— {_v.get('說明','')}</div>")
            except Exception:
                etf_html = ""
            _src_ts = str(((rot.get("資料來源") or {}).get("雷達資金流 generated_at")) or "")[:19]
            rot_html = f"""
  <div class="card" style="margin-top:14px;border-left:4px solid #22c55e">
    <h2>🎯 本週交易計畫（{rot.get('日期','')}）</h2>
    <div style="font-size:13px;font-weight:800;color:#4ade80;margin-bottom:8px">{rot.get('總結','')}</div>
    <table><tr><th>產業</th><th>買什麼</th><th class="num">金額</th><th>節奏</th></tr>{tp_rows}</table>
    <div style="margin-top:8px"><div style="font-size:12px;font-weight:700;color:#94a3b8">📊 產業判斷</div>
    <table><tr><th>產業</th><th class="num">現況</th><th class="num">目標/紅線</th><th class="num">資金分</th><th>動作</th></tr>{rec_rows}</table></div>
    <div style="margin-top:8px"><div style="font-size:12px;font-weight:700;color:#94a3b8">⏸ 避開/暫緩</div>
    <table><tr><th>產業</th><th class="num">現況</th><th>動作</th><th>理由</th></tr>{av_rows}</table></div>
    {etf_html}
    {dd_block}
    <div style="font-size:10.5px;color:var(--sub);margin-top:6px">乾粉=現金−生活底線（{cash_caliber(s)['life']:,.0f}）+月盈餘50%；單筆≤5萬、分批；保單轉換/質押撥款前保留緩衝{('｜依據雷達資金流 ' + _src_ts) if _src_ts else ''}</div>
  </div>"""
    except Exception:
        rot_html = ""

    # ── 產業資金流向（Phase 2：讀 radar_state.sector_flow）──
    sflow_html = ""
    try:
        sf = radar.get("sector_flow", {})
        if sf:
            tw_rows = ""
            for b, v in sorted(sf.get("台股", {}).items(), key=lambda x: -x[1].get("法人淨買賣超", 0)):
                amt = v.get("法人淨買賣超", 0)
                if not amt:
                    continue
                icon = "🟢" if amt > 0 else ("🔴" if amt < 0 else "⚪")
                tw_rows += f"<tr><td>{b}</td><td class='num'>{amt/1e6:+.0f}百萬</td><td>{icon} {v.get('方向','')}</td></tr>"
            us_rows = ""
            for tk, v in sorted(sf.get("美股", {}).items(), key=lambda x: -(x[1].get("RS_vs_SPY") or -99)):
                rs = v.get("RS_vs_SPY")
                rs_txt = f"{rs:+.1f}pp" if rs is not None else "—"
                us_rows += f"<tr><td>{tk}</td><td class='num'>{v.get('動能%',0):+.1f}%</td><td class='num'>{rs_txt}</td></tr>"
            tw_sum = sf.get("台股總結", "")
            us_sum = sf.get("美股總結", "")
            sflow_html = f"""
  <div class="card" style="margin-top:14px;border-left:4px solid #8b5cf6">
    <h2>📡 產業資金流向（{sf.get('generated_at','')[:16]}）</h2>
    <div style="font-size:12px;color:#cbd5e1;margin-bottom:6px">{tw_sum}｜{us_sum}</div>
    <div style="display:grid;grid-template-columns:1fr 1fr;gap:12px">
      <div><div style="font-size:12px;font-weight:700;color:#94a3b8;margin-bottom:4px">TW 台股法人（產業桶）</div>
      <table><tr><th>產業桶</th><th class="num">法人淨買賣超</th><th>方向</th></tr>{tw_rows}</table></div>
      <div><div style="font-size:12px;font-weight:700;color:#94a3b8;margin-bottom:4px">🇺🇸 美股板塊（月動能 vs SPY）</div>
      <table><tr><th>板塊</th><th class="num">動能%</th><th class="num">RS</th></tr>{us_rows}</table></div>
    </div>
    <div style="font-size:10.5px;color:var(--sub);margin-top:6px">輪動邏輯：法人流入且產業低配 → 乾粉吸納目標（科技流出→高股息/醫療防禦）</div>
  </div>"""
    except Exception:
        sflow_html = ""

    # ── GICS 產業分布（Phase 1，2026-08-22：讀 snapshot.industry_penetration）──
    gics_html = ""
    try:
        _gics = s.get("industry_penetration", {})
        if _gics and _gics.get("產業"):
            _rows = ""
            for ind, v in sorted(_gics["產業"].items(), key=lambda x: -x[1]["金額"]):
                if v["金額"] <= 0:
                    continue
                color = GICS_COLORS.get(ind, "#94a3b8")
                _w = min(v["佔比"] / 50 * 100, 100)
                _rows += (f"<tr><td><span style='display:inline-block;width:8px;height:8px;border-radius:2px;"
                          f"background:{color};margin-right:5px'></span>{ind}</td>"
                          f"<td class='num'>{v['金額']:,}</td><td class='num'>{v['佔比']:.1f}%</td>"
                          f"<td style='min-width:90px'><div style='background:#0b1220;border-radius:4px;height:6px'>"
                          f"<div style='width:{_w:.0f}%;background:{color};height:100%;border-radius:4px'></div></div></td></tr>")
            _gics_png = BASE / f"industry_penetration_{TODAY}.png"
            _gics_img = ""
            if _gics_png.exists():
                # 2026-10-18：改外連同名 PNG（不再 base64 內嵌）→ 報表 96KB→24KB，
                #   真 CIO 審查不再把 base64 判為 corrupted binary（同 run_daily 兩處）。
                _gics_img = (f"<img src='{_gics_png.name}' alt='GICS 產業穿透圖' "
                             f"style='width:100%;border-radius:8px;margin-top:8px'/>")
            gics_html = f"""
  <div class="card" style="margin-top:14px;border-left:4px solid #3b82f6">
    <h2>🏭 GICS 產業分布（{_gics.get('日期','')}）</h2>
    <table><tr><th>產業</th><th class="num">金額</th><th class="num">佔比</th><th>集中度</th></tr>{_rows}</table>
    <div style="margin-top:6px;padding:6px 10px;background:#0b1220;border-radius:8px;font-size:11.5px;color:#e2e8f0">
      🏠 <b>實體不動產另計：{_gics.get('實體不動產_另計',{}).get('金額',0):,}</b>
      （佔含不動產總資產 {_gics.get('實體不動產_另計',{}).get('佔比_含不動產',0):.0f}%）— 大義街+洲際W 兩間房，租金 80,100/月
    </div>
    {_gics_img}
    <div style="font-size:10.5px;color:var(--sub);margin-top:6px">{_gics.get('備註','')}</div>
  </div>"""
    except Exception:
        gics_html = ""

    # ── 緊急應變（2026-08-22 新增：併入最新緊急應變 LLM 分析，來源 data/emergency_llm_analysis.json）──
    emg_html = ""
    try:
        _em = load("data/emergency_llm_analysis.json", {})
        _fr = _em.get("full_report", "")
        # P0-1（2026-09-30）：歷史內文舊金額以當日真值覆蓋 + 標示 as_of（與日報同口徑）
        _em_d = str(_em.get("date") or "")[:10]
        try:
            from sot_targets import refresh_stale_amounts as _refresh
            _fr = _refresh(_fr, s)
        except Exception:
            pass
        _asof_html = ""
        if _em_d and _em_d != TODAY:
            _asof_html = ("<div style='color:#fbbf24;font-weight:700;margin-bottom:6px;"
                          "background:#78350f33;border-left:3px solid #f59e0b;padding:6px 8px'>"
                          f"⚠️ 歷史內文（as_of={_em_d}）：下列內容為當時分析，非 {TODAY} 現況；"
                          "其中金額已以當日真值覆蓋。</div>")
        _i = _fr.find("六、風控檢查")
        _seg = _fr[_i:_i+900] if _i > -1 else ""
        if not _seg:
            _seg = _fr[:600]
        _seg = _seg.replace("【", "<b>【").replace("】", "】</b>")
        # 緊急應變報告連結：glob 最新（週末不產出，勿硬編碼日期）
        _ers = sorted(BASE.glob("emergency_report_2*.html"), key=lambda p: p.stat().st_mtime, reverse=True)
        _er_name = _ers[0].name if _ers else "emergency_report_2026-08-21.html"
        emg_html = f"""
  <div class="card" style="margin-top:14px;border-left:4px solid #f59e0b">
    <h2>🚨 緊急應變併入再平衡（{_em.get('generated_at','')[:16]}）</h2>
    {_asof_html}
    <div style="font-size:12px;color:#cbd5e1;line-height:1.7">{_seg}</div>
    <div style="margin-top:8px;font-size:12px"><a href="https://b0988321088.github.io/longjiu-dashboard-2/{_er_name}" style="color:#f59e0b">📄 查看完整緊急應變報告 →</a></div>
  </div>"""
    except Exception:
        emg_html = ""

    # ── 里程碑（2026-09-15：改讀 schedule_events.json 動態，原寫死 8/24、8/31、9/11、9月中、10月）──
    milestones = milestones_next(6)
    milestones.append(("質押", f"整池質押 {_pf.pledge_status_line(style='short')}", "high"))
    ms_html = ""
    for d, t, lv in milestones:
        cls = "ms-high" if lv == "high" else "ms-mid"
        ms_html += f"<div class='ms {cls}'><span class='ms-date'>{d}</span><span class='ms-txt'>{t}</span></div>"
    if not ms_html:
        ms_html = "<div class='ms ms-mid'><span class='ms-txt'>（schedule_events.json 無未來事件）</span></div>"

    # ── 質押 LTV 真值（2026-09-15 INC-187）──
    # sot-exempt：原寫死「完成後 20.4% / 安全值 35%」＝8 月預估值＋已退役舊門檻（引述用，非生效值）。
    # 現行分級讀 thresholds SoT（綠 ≤45／黃 ≤53／追繳 70），且追繳是「各池分別」判定。
    try:
        _snap_rb = load("snapshot.json")
        _cp = (_snap_rb.get("cathay_pledge_0911") or {})
        # 2026-10-04 P0（CIO 六審）：原 `or 0` → 缺 擔保池.合計 時印「LTV 0.0%（借 590萬／池 0）」
        # 且 _pl_trig=False 顯示「🟢 安全」＝與 M2 同型的「看起來更健康」。缺鍵 → None（不綠燈）。
        _loan_rb = float(_cp["可貸金額"]) if _cp.get("可貸金額") not in (None, "") else None
        _pool_rb = (float((_cp.get("擔保池") or {})["合計"])
                    if ((_cp.get("擔保池") or {}).get("合計") not in (None, "")) else None)
        _plv = (round(_loan_rb / _pool_rb * 100, 1)
                if (_loan_rb is not None and _pool_rb) else None)
        _ltvb = ((_snap_rb.get("thresholds_2026_0915") or {}).get("ltv分級_pct") or {})
        _pl_txt = (f"{_plv:.1f}%（借 {_loan_rb:,.0f}／池 {_pool_rb:,.0f}）" if _plv is not None
                   else "⚠️ 缺真值（可貸金額／擔保池.合計）")
        _pl_lim = f"綠 ≤{_ltvb.get('綠上限', 45)}／黃 ≤{_ltvb.get('黃上限', 53)}／追繳 ≥{_ltvb.get('追繳', 70)}"
        # 2026-10-16 P0（CIO 四審）：原 `_pl_trig = _plv > 綠上限` 為**二級**邏輯，但同列
        # 已宣告三級門檻（綠 ≤45／黃 ≤53／追繳 ≥70）→ 黃區值（如 50.1%）被標成「🔴 觸發」，
        # 與自身宣告矛盾。改為照 SoT 分級渲染：False=綠、True=追繳、"Y"=黃區、"A"=逾黃區未達追繳。
        # 僅用 thresholds SoT 既有鍵，不新增門檻、不動真值。
        _lv_g = float(_ltvb.get("綠上限", 45))
        _lv_y = float(_ltvb.get("黃上限", 53))
        _lv_c = float(_ltvb.get("追繳", 70))
        if _plv is None:
            _pl_trig = None
        elif _plv <= _lv_g:
            _pl_trig = False
        elif _plv <= _lv_y:
            _pl_trig = "Y"
        elif _plv < _lv_c:
            _pl_trig = "A"
        else:
            _pl_trig = True
    except Exception:
        _pl_txt, _pl_lim, _pl_trig = "⚠️ 缺真值", "綠 ≤45／追繳 ≥70", None

    # ── 風險紅線 ──
    _cw2 = cash_caliber(s)
    _lif_st2 = "🟢 安全" if _cw2["life_ok"] else "🔴 觸發"
    _usd_adv = bool(((s.get("usd_exposure_monitor") or {}).get("advisory_only")))
    risks = [
        ("US30Y 凍結線", f"{us30y:.2f}%" if us30y else "—", "≥5.30% 🔴",
         "🔴 觸發" if (us30y and us30y >= 5.30) else "🟢 安全"),
        ("美元曝險", f"{usd_pct:.0f}%",
         (f"{_usd_tier_text(s)}（僅顯示）" if _usd_adv else f"紅線 {_usd_cap_fn(s):.0f}%"),
         (f"🟡 {_usd_tier(s, usd_pct)}（僅顯示）" if _usd_adv
          else ("🔴 觸發" if usd_pct > float(_usd_cap_fn(s) or 63) else "🟢 安全"))),
        ("高科技", f"{tech:.1f}%", "紅線 30%", "🔴 觸發" if tech > 30 else "🟢 安全"),
        (f"現金｜底線 {_cw2['life']:,.0f}（單一口徑）", f"{_cw2['cash']:,.0f}", f"≥{_cw2['life']:,.0f}", _lif_st2),
        ("國泰擔保池 LTV", _pl_txt, _pl_lim,
         ("⚠️ 缺真值（不判定）" if _pl_trig is None else
          "🔴 追繳" if _pl_trig is True else
          "🟠 逾黃區（未達追繳）" if _pl_trig == "A" else
          "🟡 黃區" if _pl_trig == "Y" else "🟢 安全")),
    ]
    risk_rows = ""
    for name, val, limit, st in risks:
        risk_rows += f"<tr><td>{name}</td><td class='num'>{val}</td><td class='num'>{limit}</td><td>{st}</td></tr>"

    # ── 乾粉分配長條圖（2026-09-15：改讀 snapshot.乾粉執行_0926.分配表；原寫死
    #    「9月新增：月盈餘 6-11萬 + 台幣配息 + 8/31 贖回超底線部分」＝八月底舊敘述，早就不成立）──
    _al = dry_alloc()
    _al_tot = sum(v for _n, _a, v in _al) or 0
    _palette = ["var(--blu)", "var(--yel)", "var(--red)", "var(--sub)"]
    _drybar_html = ""
    _al_note_html = ""
    for _i, (_n, _a, _v) in enumerate(_al):
        _w = round(_v / _al_tot * 100) if _al_tot else 0
        _short = _n.split()[0] if _n.split() else _n
        _drybar_html += f"      <div style=\"width:{_w}%;background:{_palette[_i % len(_palette)]}\">{_short} {_a}</div>\n"
        _al_note_html += f"      {_n} {_a}<br>\n"
    if not _drybar_html:
        _drybar_html = "      <div style=\"width:100%;background:var(--sub)\">（snapshot 無乾粉分配表）</div>\n"
        _al_note_html = "      （snapshot 無乾粉分配表）<br>\n"

    html = f"""<!DOCTYPE html>
<html lang="zh-TW"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>龍九再平衡儀表板 {TODAY}</title>
<style>
:root {{ --bg:#0f172a; --card:#1e293b; --line:#334155; --txt:#e2e8f0; --sub:#94a3b8; --grn:#22c55e; --red:#ef4444; --yel:#f59e0b; --blu:#3b82f6; }}
* {{ margin:0; padding:0; box-sizing:border-box; }}
body {{ background:var(--bg); color:var(--txt); font-family:'Segoe UI','Microsoft JhengHei',sans-serif; padding:20px; }}
.wrap {{ max-width:1100px; margin:0 auto; }}
h1 {{ font-size:22px; font-weight:800; }}
.sub {{ color:var(--sub); font-size:13px; margin:4px 0 16px; }}
.kpis {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(150px,1fr)); gap:10px; margin-bottom:16px; }}
.kpi {{ background:var(--card); border:1px solid var(--line); border-radius:12px; padding:12px 14px; }}
.kpi .k {{ color:var(--sub); font-size:11px; }}
.kpi .v {{ font-size:20px; font-weight:800; font-family:Consolas,monospace; }}
.kpi .v.red {{ color:var(--red); }} .kpi .v.green {{ color:var(--grn); }} .kpi .v.yellow {{ color:var(--yel); }}
.grid {{ display:grid; grid-template-columns:1fr 1fr; gap:14px; }}
@media (max-width:800px) {{ .grid {{ grid-template-columns:1fr; }} }}
.card {{ background:var(--card); border:1px solid var(--line); border-radius:12px; padding:14px 16px; }}
.card h2 {{ font-size:14px; font-weight:800; margin-bottom:10px; color:#f8fafc; }}
.bucket {{ margin-bottom:12px; }}
.bucket-head {{ display:flex; justify-content:space-between; font-size:12.5px; margin-bottom:4px; }}
.bucket-name {{ font-weight:700; }}
.gap {{ font-weight:800; }} .gap.green {{ color:var(--grn); }} .gap.yellow {{ color:var(--yel); }} .gap.red {{ color:var(--red); }}
.bar-track {{ position:relative; height:14px; background:#0b1220; border-radius:7px; }}
.bar-fill {{ height:100%; border-radius:7px; opacity:.85; }}
.bar-target {{ position:absolute; top:-3px; width:2px; height:20px; background:#fff; }}
.bucket-twd {{ font-size:11px; color:var(--sub); text-align:right; margin-top:2px; }}
.rcards {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(170px,1fr)); gap:10px; }}
.rcard {{ border-top:3px solid var(--line); }}
.r-signal {{ font-size:22px; }}
.r-name {{ font-weight:800; font-size:13px; margin:4px 0; }}
.r-note {{ font-size:11px; color:var(--sub); line-height:1.5; }}
.acards {{ display:grid; grid-template-columns:1fr 1fr; gap:10px; }}
.acard {{ border-left:3px solid var(--line); }}
.a-head {{ display:flex; justify-content:space-between; font-size:13px; }}
.tag {{ font-size:10px; background:#0b1220; border:1px solid var(--line); padding:1px 6px; border-radius:8px; color:var(--sub); }}
.a-light {{ font-size:11px; color:var(--sub); margin:3px 0; }}
.a-desc {{ font-size:12px; color:#cbd5e1; line-height:1.55; }}
table {{ width:100%; border-collapse:collapse; font-size:12.5px; }}
th {{ text-align:left; color:var(--sub); font-weight:600; padding:6px 8px; border-bottom:1px solid var(--line); }}
td {{ padding:7px 8px; border-bottom:1px solid #263449; }}
.num {{ font-family:Consolas,monospace; text-align:right; }}
.drybar {{ display:flex; height:26px; border-radius:8px; overflow:hidden; margin:10px 0; font-size:11px; font-weight:700; color:#fff; }}
.drybar div {{ display:flex; align-items:center; justify-content:center; }}
.ms {{ display:flex; gap:10px; padding:8px 10px; border-radius:8px; margin-bottom:6px; font-size:12.5px; }}
.ms-high {{ background:#3f1d1d; border:1px solid #7f1d1d; }}
.ms-mid {{ background:#1e293b; border:1px solid var(--line); }}
.ms-date {{ font-weight:800; color:var(--yel); white-space:nowrap; }}
.foot {{ margin-top:16px; color:var(--sub); font-size:11px; text-align:center; }}
</style></head><body><div class="wrap">
<h1>🔄 龍九再平衡儀表板</h1>
<div class="sub">{TODAY}（週{_WD}）｜修正後 DAA 口徑 + 機構流向雷達｜本週動作：{_action_txt}</div>

<div class="kpis">
  <div class="kpi"><div class="k">總資產（流動）</div><div class="v">{total:,}</div></div>
  <div class="kpi"><div class="k">現金（可動用）</div><div class="v">{cash:,}</div></div>
  <div class="kpi"><div class="k">月盈餘</div><div class="v green">+{surplus:,}</div></div>
  <div class="kpi"><div class="k">收入/支出</div><div class="v">{monthly_inc:,} <small style="font-size:11px">/ {monthly_exp:,}</small></div></div>
  <div class="kpi"><div class="k">美元曝險</div><div class="v red">{usd_pct:.0f}%</div></div>
  <div class="kpi"><div class="k">高科技</div><div class="v yellow">{tech:.1f}%</div></div>
</div>

<div class="grid">
  <div class="card"><h2>📊 五桶穿透 vs 目標</h2>{bar_rows}</div>
  <div class="card"><h2>📡 機構流向雷達</h2><div class="rcards">{radar_cards}</div></div>
  {_passive_card}
  {_pn_html}
  {_macro_html}
  {_intent_html}
  {_plan_html}
</div>

<div class="grid" style="margin-top:14px">
  <div class="card"><h2>🎯 動作建議（執行紀律{'・' + _wp_date[5:] + ' 版' if _wp_stale else ''}）</h2><div class="acards">{action_cards}</div></div>
  <div class="card"><h2>🏭 產業別穿透（雙層 Micro）</h2>
    <table><tr><th>產業</th><th class="num">金額</th><th class="num">佔比</th><th>狀態</th></tr>{sec_rows}</table>
    <div style="font-size:11px;color:var(--sub);margin-top:8px">紅線：高科技 ≤30%（當前 {tech:.1f}%）｜輪動閥門：科技>30% 或雷達科技轉弱 → 乾粉轉金融/電信/醫療防禦</div>
  </div>
</div>

<div class="grid" style="margin-top:14px">
  <div class="card"><h2>💰 台幣乾粉分配</h2>
    <div class="drybar">
{_drybar_html}    </div>
    <div style="font-size:12px;color:#cbd5e1;line-height:1.7">
      當前 {dry_display(_cw2)}（現金 {_cw2['cash']:,.0f} − 現金底線 {_cw2['life']:,.0f}，單一口徑）｜分配表＝snapshot.乾粉執行_0926（僅供分配表；乾粉金額一律現算）<br>
{_al_note_html}    </div>
  </div>
  <div class="card"><h2>🛡️ 質押 / 風險紅線</h2>
    <div style="font-size:12.5px;color:#cbd5e1;margin-bottom:8px">📌 {ltv_txt}</div>
    {_sdb_ladder}
    <table><tr><th>指標</th><th class="num">現值</th><th class="num">紅線</th><th>狀態</th></tr>{risk_rows}</table>
  </div>
</div>

{rot_html}

{sflow_html}

{gics_html}

{emg_html}

<div class="card" style="margin-top:14px"><h2>🗓 里程碑時程</h2>{ms_html}</div>

<div class="foot">資料來源：snapshot.json（{TODAY}）+ radar_state.json（機構流向雷達）｜build_rebalance_dashboard.py 動態生成</div>
</div></body></html>"""

    out = BASE / f"rebalance_dashboard_{TODAY}.html"
    out.write_text(_band_filter(html), encoding="utf-8")
    print(f"✅ 再平衡儀表板已產出: {out}（{len(html)//1024} KB）")

    # 再平衡評估（文字版）— 與儀表板同源
    build_summary_md(s, radar, apct, atwd, tgt, buckets, radar_cards, actions, sec_rows, dry_cur, risk_rows, ms_html, emg_html,
                     total, cash, monthly_inc, monthly_exp, surplus, usd_pct, tech, us30y, plan_rows=([] if _wp_stale else _plan_rows), plan_stale_note=(_wp_stale_msg if _wp_stale else ""))

if __name__ == "__main__":
    main()
