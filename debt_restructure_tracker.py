#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""debt_restructure_tracker.py v3 — 龍九動態監測模組（每週日 08:50 cron 輸出）
五大監測維度：市場利率(Rhythm-08) / 匯率 / PI狀態 / LTV槓桿 / 現金流與債務時程。
"""
import json, urllib.request

try:
    from mortgage_rate import (cathay_rate as _cg_rate, cathay_rate_pct as _cg_pct,
                               cathay_wan as _cg_wan, cathay_monthly as _cg_mo)
except Exception:
    def _cg_rate(*a, **k): return 0.026
    def _cg_pct(*a, **k): return "2.6"
    def _cg_wan(*a, **k): return "1,200"
    def _cg_mo(*a, **k): return 26000
from datetime import date, timedelta
from pathlib import Path
import us30y_policy as _usp  # 2026-11-04 US30Y 門檻口徑單一來源（5.20 顯示／5.30 行動）

# 2026-12-07 修復：原本硬編絕對路徑 → 任何沙盒/複本環境都會誤讀正式區資料（T5 假紅）
BASE = Path(__file__).resolve().parent
today = date.today()

# -------- 輸入變數 --------
base_fx = 32.18          # 基準匯率
ideal_monthly_surplus = 40000
pessimistic_low = 0
pessimistic_high = 10000
# 2026-10-04 廢除本地狀態清單：唯一來源＝sot_targets.PI_ALL_STATES（禁第二份）

def load_engine_rules():
    """讀取 arbitrage_engine_rules.json 規則配置"""
    try:
        return json.load(open(BASE / "arbitrage_engine_rules.json", encoding="utf-8"))
    except Exception:
        return {}

def calc_net_yield(asset_yield, tax_rate, funding_cost, hedging_cost, friction_cost):
    """模組一：實質淨收益計算 Net Yield = Yield×(1-Tax) - Cost_funding - Cost_hedging - Cost_friction"""
    return asset_yield * (1 - tax_rate) - funding_cost - hedging_cost - friction_cost

def net_yield_light(net_yield, rules):
    """執行閥值判定 Rule 1.1/1.2/1.3"""
    th = rules.get("execution_thresholds", {})
    if net_yield >= th.get("green_light", 0.012):
        return "🟢 GREEN 允許建倉/掛單"
    elif net_yield >= th.get("yellow_light_min", 0.005):
        return "🟡 YELLOW 僅靜態保留，不擴張新資金"
    else:
        return "🔴 RED 自動拒絕交易"

def load(name):
    try:
        return json.load(open(BASE / name, encoding="utf-8"))
    except Exception as e:
        print(f"⚠️ {name} 讀取失敗: {e}")
        return {}

def fetch_fred(series_id):
    """抓取 FRED 最新值（公開 CSV endpoint）"""
    try:
        url = f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={series_id}"
        req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
        data = urllib.request.urlopen(req, timeout=15).read().decode()
        lines = [l for l in data.strip().split('\n') if l]
        if len(lines) >= 2:
            last = lines[-1].split(',')
            try:
                return float(last[1]), last[0]
            except:
                return None, None
    except Exception as e:
        return None, None
    return None, None

def fetch_fx():
    """抓取 USD/TWD 匯率"""
    try:
        req = urllib.request.Request("https://open.er-api.com/v6/latest/TWD",
                                     headers={'User-Agent': 'Mozilla/5.0'})
        d = json.loads(urllib.request.urlopen(req, timeout=15).read())
        usd = d.get('rates', {}).get('USD')
        if usd:
            return 1 / usd
    except Exception:
        pass
    return None

def main():
    snap = load("snapshot.json")
    pi = snap.get("professional_investor", {})
    # 2026-10-04：professional_investor.deployment_plan 隨 PI 容器收斂（只留狀態真值）廢除。
    # 本段所有質押數字改走 sot_targets 質押 accessor（見 §4）；§5b 的 8/20 定案紀錄已於 9/11、9/12 作廢。
    pending = load("pending_decisions.json")
    events = load("schedule_events.json")

    print("=" * 58)
    print(f"===== 龍九動態監測｜{today.isoformat()} =====")
    print("=" * 58)

    # -------- 1. 市場利率 Rhythm-08（2026-08-25：紅線狀態切換才完整輸出，平常靜音）--------
    us30y, us30y_date = fetch_fred("DGS30")
    if us30y is None:
        # 2026-09-15 INC-187：真值優先序 — us30y_state（us30y_monitor 每日更新）優於
        # rhythm08.indicators（人工維護；實測 9/15 仍停在 9/10 的 5.361，會讓煞車用過期值判斷）
        # 真值優先序：us30y_state.json（us30y_monitor 每日寫）> rhythm08.indicators（人工維護、易過期）
        try:
            us30y = float(json.loads((BASE / "us30y_state.json").read_text(encoding="utf-8")).get("last_rate"))
        except Exception:
            us30y = ((snap.get("us30y_state") or {}).get("last_rate")
                     or snap.get("rhythm08", {}).get("indicators", {}).get("us30y") or 5.21)
        us30y_date = "snapshot 舊值"
    if us30y > 5.30:
        rhythm_light = "🔴警戒(5因子判斷)"
    elif us30y > 5.15:
        rhythm_light = "🟡滯脹警戒"
    else:
        rhythm_light = "🟢安全"
    # 狀態切換偵測：平常靜音（儀表板已涵蓋），燈號切換才完整輸出 + 更新狀態檔
    _r8_state_path = BASE / "data" / "rhythm_push_state.json"
    _prev_light = None
    try:
        _r8_st = json.loads(_r8_state_path.read_text(encoding="utf-8"))
        _prev_light = _r8_st.get("last_light")
    except Exception:
        _prev_light = None
    _r8_changed = (_prev_light != rhythm_light)
    if _r8_changed:
        print(f"\n【1.市場利率｜Rhythm-08】🚨 燈號切換：{_prev_light or '初始'} → {rhythm_light}")
        print(f"  US30Y = {us30y:.2f}%（{us30y_date}）")
        print(f"  燈號：{rhythm_light}（🟢安全 / 🟡警戒>5.15 / 🔴警戒>5.30→五因子判斷）")
        if rhythm_light == "🔴警戒(5因子判斷)":
            print("  五因子：①US10Y ②US30Y ③USD/TWD ④美債組合市價 ⑤實際LTV；10Y回落+匯率穩+LTV低 → 分批買入仍有利")
        if rhythm_light == "🟢安全":
            print("  規則：可依 B先A後 時程執行")
        elif rhythm_light == "🟡滯脹警戒":
            print("  規則：LTV上限強制 ≤30%，停止擴張質押")
        else:
            print("  規則：禁止新增買債、禁止新增質押借貸；舊部位只監控LTV，不強制全數賣出")
        try:
            with open(_r8_state_path, "w", encoding="utf-8", newline="\n") as _f:
                json.dump({"last_light": rhythm_light, "us30y": round(us30y, 2), "date": today.isoformat()}, _f, ensure_ascii=False, indent=1)
        except Exception:
            pass
    # 燈號未變：Rhythm-08 段落靜音（詳細見儀表板 Rhythm-08 卡片）

    # -------- 2. 匯率監測 --------
    usd_twd = fetch_fx()
    if usd_twd is None:
        usd_twd = 32.18
        fx_note = "（抓取失敗，用基準值）"
    else:
        fx_note = ""
    fx_change = usd_twd - base_fx  # 台幣升 = 負值
    if fx_change <= -2.5:
        fx_light = "🔴風險"
    elif fx_change <= -2.0:
        fx_light = "🟡警示"
    else:
        fx_light = "🟢正常"
    print(f"\n【2.匯率監測 USD/TWD = {usd_twd:.2f}】{fx_note}")
    print(f"  階段升幅（相對基準 32.18）：{fx_change:+.2f}")
    print(f"  燈號：{fx_light}（🟢正常 / 🟡警示≥2.0% / 🔴風險≥2.5%）")
    if fx_light == "🟡警示":
        print("  動作：停止美元停泊部位繼續加碼")
    elif fx_light == "🔴風險":
        print("  動作：可部分結匯回台幣活存，不對賭匯率，停泊只求微薄利息")

    # -------- 2c. 台幣單季升值監測（2026-08-11 三桶匯率原則）-------
    print("\n【2c.台幣單季升值監測（三桶匯率紅黃綠燈）】")
    print("  🟡 台幣單季升值>5% → 禁止新增質押 / 暫緩償還剩餘高息舊貸")
    print("  🔴 台幣單季升值>8% → 動用水庫台幣部位還貸，LTV壓回≤35%")
    print("  🛡️ 撤退：匯損使淨利差≈0 → 還部分/全部 Lombard，美債續持有收息")
    print("  💱 400萬水庫保留部分台幣現金（不全換美元）→ 匯率衝擊緩衝")

    # -------- 2b. 日圓套利平倉風險監測（2026-08-11 新增）-------
    print("\n【2b.日圓套利平倉風險（JPY carry unwind）】")
    try:
        req = urllib.request.Request("https://open.er-api.com/v6/latest/TWD",
                                     headers={'User-Agent': 'Mozilla/5.0'})
        d = json.loads(urllib.request.urlopen(req, timeout=15).read())
        rates = d.get('rates', {})
        usd2 = rates.get('USD'); jpy2 = rates.get('JPY')
        usdjpy = jpy2 / usd2 if usd2 and jpy2 else None
        if usdjpy:
            print(f"  USD/JPY: {usdjpy:.2f}")
            if usdjpy < 150:
                print("  🚨 日圓急升（USD/JPY <150）→ 套利平倉加速，美元資產賣壓大")
                print("  動作：美股/美元資產逢反彈減碼；債券台幣優先")
            elif usdjpy < 155:
                print("  🟡 日圓明顯升值（150-155）→ 平倉進行中，美元資產波動加")
                print("  動作：不追高美股、債券美元部位降比重")
            else:
                print("  🟢 日圓溫和（≥155）→ 平倉壓力尚可控")
    except Exception:
        print("  ⚠️ 日圓匯率抓取失敗")

    # -------- 3. PI 專業投資人狀態（唯一容器 professional_investor；2026-10-04 裁決：雙軌模型）--------
    #    ⚠️ 財力達標 ≠ 已核准 → 只有 approval_status == "已核准" 解鎖 Lombard（硬鎖）。
    try:
        import sot_targets as _sot_pi
        _pi_app = _sot_pi.pi_application_status(snap)
        _pi_apv = _sot_pi.pi_approval_status(snap)
        can_do_lombard = _sot_pi.pi_is_approved(snap)
        _pi_err = None
    except Exception as _e:
        _pi_app = _pi_apv = None
        can_do_lombard = False      # fail-safe：缺真值一律鎖定（不得回退為「未申請」）
        _pi_err = _e
    print("\n【3.PI專業投資人狀態】")
    if _pi_err is not None:
        print(f"  ⛔ PI 缺真值：{_pi_err}")
        print("  → 拒絕回退為「未申請」（禁 fail-open）；請用 sync_professional_investor.py 寫入")
    else:
        print(f"  申請：{_pi_app}｜核准：{_pi_apv}（唯一容器 snapshot.professional_investor）")
    print(f"  PI_approval_status：{_pi_apv if _pi_apv is not None else '—（缺真值）'}")
    print("  ⚠️ 硬性鎖定：PI非【已正式核准】→ 禁止執行任何 Lombard 質押借出作業")
    if not can_do_lombard:
        print("  → 10/1 國泰洲際W轉增貸前置檢查：PI未核准 → 建議延後轉增貸，避免負債變動干擾PI資產核算")
    else:
        print("  → 10/1 國泰洲際W轉增貸前置檢查：✅ 可執行")

    # -------- 4. LTV 質押槓桿監控 --------
    # 2026-10-04：professional_investor.deployment_plan 已廢除（PI 容器只留狀態真值）。
    # 本段原讀 plan.get("current_ltv")＝舊值（且 9/29 實撥後已過期），移除後會退化成 0% 假綠燈；
    # 改走 sot_targets 質押 accessor（唯一來源：fund_pledge_loan／cathay_pledge_0911）。
    from sot_targets import (pledge_ltv as _pledge_ltv,
                             pledge_loan_twd as _pledge_loan_twd,
                             pledge_collateral_market_value as _pledge_mv_fn)
    ltv = _pledge_ltv(snap)
    print("\n【4.質押監控｜LTV 燈號（綠≤53/黃54-58/紅≥59）＋銀行維持率（通知160/追繳140）】")
    if ltv <= 0.53:
        light4 = "🟢 綠燈（LTV≤53%＝維持率≥188.7%：維持現狀、每日監控）"
    elif ltv <= 0.58:
        light4 = "🟡 黃燈（LTV 54~58%：停新增風險資產→重跑壓力測試→確認現金墊可動用→每3天監控）"
    elif ltv < 0.625:
        light4 = "🔴 紅燈（LTV≥59%：動用現金墊還本／不賣擔保品）"
    elif ltv < 0.8333:
        light4 = "🔔 銀行通知區（維持率<160%：銀行會通知 → 準備補繳或還本）"
    else:
        light4 = "💥 銀行追繳區（維持率<120%／LTV≥83.3%：限期還本，優先還本不補擔保品）"
    print(f"  current_LTV_ratio = {ltv*100:.1f}% → {light4}" if ltv else "  current_LTV_ratio = 0%（尚未質押）→ 🟢")
    # 擔保池組成／借款金額一律從 snapshot 讀（2026-09-11：原為舊版硬編碼「股票600+平衡300~600」，
    # 會讓 9/11 新質押（池 1,177 萬 × 4.5 成 = 540 萬）在週報顯示成舊計畫）
    # 擔保池組成／借款金額一律讀質押事實 accessor（2026-10-04：原讀 deployment_plan，
    # 該鍵已廢除；若不改會落到下面的 else，印出 7 月舊版寫死的「股票600+平衡300~600」）
    _pool = _pledge_mv_fn(snap)
    _loan = _pledge_loan_twd(snap)
    _rate = snap.get("fund_pledge_rate")
    if _pool and _loan:
        print(f"  擔保池市值 {_pool:,.0f}｜實際動用 {_loan:,.0f}｜利率 {(_rate*100 if _rate else 0):.2f}%"
              f"｜撥款 {snap.get('pledge_disbursement_20260929', {}).get('日期', '—')}")
        print(f"  壓力情境：跌20% → LTV {_loan/(_pool*0.8)*100:.1f}%／維持率 {_pool*0.8/_loan*100:.1f}%"
              f"｜跌30% → LTV {_loan/(_pool*0.7)*100:.1f}%／維持率 {_pool*0.7/_loan*100:.1f}%")
        print(f"  銀行級距：通知 160%（池需跌 {100-_loan*1.6/_pool*100:.1f}%）"
              f"／追繳 120%（池需跌 {100-_loan*1.2/_pool*100:.1f}%）"
              f"｜內部停止線 LTV 53%（池需跌 {100-_loan/0.53/_pool*100:.1f}%）")
    else:
        # fail-closed：不補任何「看起來合理」的舊文（原為 7 月寫死字串）
        print("  ⛔ 質押事實缺值（fund_pledge_loan／擔保池）→ 拒絕顯示 LTV 與擔保池明細")

    # -------- 5. 現金流 & 債務重整時程 --------
    print("\n【5.現金流 & 債務重整時程】")
    print(f"  預估每月可償還結餘(理想)：{ideal_monthly_surplus:,} NTD")
    print(f"  悲觀場景可償還結餘：{pessimistic_low:,}~{pessimistic_high:,} NTD")
    print("  提醒：降槓桿週期非固定，環境惡化還本速度會顯著拉長")

    # -------- 5b. 8/20 定案（富達質押版，取代 8/12 兩層槓桿版）-------
    dp = {}   # 2026-10-04：deployment_plan 已隨 PI 容器廢除；本節保留為歷史位置，恆走 else 分支
    print("\n【5b.8/20 定案（富達質押版）】")
    if dp.get("status", "").startswith("兩層槓桿修正版") or dp.get("status", "").startswith("8/20 定案"):
        p1 = dp.get("phase1_mandatory", {})
        p2 = dp.get("phase2_optional", {})
        print("  ⛔ 已作廢（9/11／9/12 取代）— 8/20 定案：富達600萬＋MMF600萬(8/21買) → PI後質押300-400萬@2.77%")
        print(f"  完成標準：{p1.get('complete_standard','舊債清除+直債底倉+現金緩衝')}")
        print(f"  ⛔ 階段1期間禁質押：{p1.get('forbidden','不開第二層槓桿')}")
        print("  階段2（選擇性加分，非強制）：")
        print(f"    gate1 {p2.get('gate_1','US30Y<5.30%')}｜gate2 {p2.get('gate_2','壓力測試LTV≤50%')[:40]}...")
        print(f"    gate3 {p2.get('gate_3','觀察1-3日無跳空')}｜gate4 {p2.get('gate_4','借貸成本<債券殖利率')}")
        print("    質押初始LTV≤50%；資金僅限現金流類資產；禁同週建債+質押+再投資")
        print(f"  🌐 全域凍結：{dp.get('global_freeze','US30Y≥5.30%禁新增質押')}")
        print(f"  💰 效益：{dp.get('benefit_calc','年省利息32萬')[:60]}")
        gr = dp.get("gap_rules_0812", {})
        print(f"  📌 底線：現金≥70萬({gr.get('rule_1_cash_floor','6個月生活費')[:40]})｜被動實收連2月<80%停建債｜直債僅投資級")
    elif dp.get("status", "").startswith("5-5-2"):
        print("  ⚠️ snapshot 為舊版（5-5-2 / 兩層槓桿），已被 8/20 定案取代")
    else:
        print("  ⚠️ snapshot 無 8/20 定案版本資料")

    # -------- 6. 套利引擎（Arbitrage Engine）-------
    rules = load_engine_rules()
    fc = rules.get("funding_cost", {})
    print("\n【6.套利引擎｜實質淨收益計算】")
    print("  Net Yield = Yield×(1-Tax) - 融資 - 鎖匯 - 摩擦")
    # 三個路徑淨利差
    paths = [
        ("① 債務重置（清償高息債）", 0.04, 0.0, _cg_rate(), "還債=確定性收益"),
        ("② 美元MMF/短債（BIL/00865B）", 0.04, 0.0, _cg_rate(), "無Duration風險"),
        ("③ 階梯投資等級短債（1-3年）", 0.0475, 0.0, _cg_rate(), "持有至到期"),
    ]
    for name, y, hedge, fund, note in paths:
        ny = calc_net_yield(y, 0.0, fund, hedge, fc.get("friction_cost", 0.0015))
        light = net_yield_light(ny, rules)
        print(f"  {name}: 淨利差 {ny*100:.2f}% → {light}（{note}）")

    # -------- 7. 熔斷閘門檢查（Safety Breaker）-------
    print("\n【7.熔斷閘門檢查（Safety Breaker）】")
    breakers = rules.get("risk_breakers", [])
    # 2026-09-29 CIO major：熔斷閘門（HALT_ALL_BUY）必須用「可動用現金」（扣質押撥款指定清償款），
    # 否則指定用途款會把 HALT 閘門墊高 → 可動用跌破底線時 fail-open（不會擋）。
    from sot_targets import restricted_cash as _rst_fn
    cash = max(0.0, float(snap.get("cash_total", 0) or 0) - _rst_fn(snap))
    checks = []
    # 2026-09-15 INC-187：門檻收斂 → 一律讀 snapshot.thresholds_2026_0915。
    # 原本的 33%（美股）／35%、38%（LTV）／70萬（現金）是 7-8 月舊口徑，
    # 與現行 桶上限 40%／LTV 綠≤45、黃≤53、追繳 70／現金底線 120萬（生活70+追繳緩衝50）不一致。
    _th = (snap.get("thresholds_2026_0915") or {})
    _brake = (_th.get("風險煞車") or {})
    _ltvb = (_th.get("ltv分級_pct") or {})
    _cashr = (_th.get("現金_twd") or {})
    _caps = (_th.get("單桶硬上限_pct") or {})
    _us30_red = float(_brake.get("us30y_pct", 5.30))
    _us30_yel = float(_brake.get("us30y_警戒_pct", 5.20))
    # 2026-10-02：退路不得寫死 1,200,000（9/27 裁示取消追繳緩衝、單一口徑＝生活底線 700,000）；
    # 缺值時退回「生活底線」本身，而非已作廢的合計底線舊值。
    _cash_floor = float(_cashr.get("合計底線") or _cashr.get("生活底線") or 0)
    _cash_life = float(_cashr.get("生活底線") or _cashr.get("合計底線") or 0)
    _us_cap = float(_caps.get("美股市值型", 40))
    # US30Y（us30y 為百分比數值 5.22 → 轉 0.0522 比較）
    us30y_dec = us30y / 100.0
    if us30y_dec >= _us30_red / 100:
        checks.append(("US30Y", f"{us30y:.2f}% ≥ {_us30_red:.2f}%", "🔴 五因子綜合判斷（非直接凍結；10Y回落+匯率穩+LTV低→可分批）"))
    elif us30y_dec >= _us30_yel / 100:
        checks.append(("US30Y", f"{us30y:.2f}% ≥ {_us30_yel:.2f}%", f"🟡 {_usp.band_action()}"))
    # 現金（2026-09-15 INC-187 兩段式：跌破「生活底線」才 HALT_ALL_BUY；
    # 介於生活底線與「合計底線（生活+追繳緩衝 50 萬）」之間 = 緩衝不足 → 只做導流補足，
    # 不阻擋既有計畫。理由：擔保池 92% 後收、追繳時賣不掉 → 緩衝只能靠現金。）
    if cash < _cash_life:
        checks.append(("現金", f"{cash:,.0f} < 生活底線 {_cash_life:,.0f}", "🔴 HALT_ALL_BUY"))
    elif cash < _cash_floor:
        checks.append(("現金", f"{cash:,.0f} < 合計底線 {_cash_floor:,.0f}（缺 {_cash_floor-cash:,.0f}）",
                       "🟡 追繳緩衝不足 → 配息導流補足，不新增買入"))
    # 美股占比（對「單桶硬上限」比，不是目標+公差；超標只提停新增＋導流，不要求賣後收/保單內）
    us_ratio = snap.get("penetration", {}).get("actual_pct", {}).get("美股市值型成長", 0)
    if us_ratio > _us_cap:
        checks.append(("美股占比", f"{us_ratio:.1f}% > {_us_cap:.0f}%（單桶硬上限）", "🟡 FREEZE_US_BUY + 配息導流"))
    # LTV（未質押=0）— 2026-10-04：改讀 §4 同一來源（質押事實 accessor）
    ltv_val = ltv
    _ltv_red = float(_ltvb.get("黃上限", 53)) / 100.0
    _ltv_yel = float(_ltvb.get("綠上限", 45)) / 100.0
    if ltv_val >= _ltv_red:
        checks.append(("LTV", f"{ltv_val:.0%} ≥ {_ltv_red:.0%}", "🔴 INJECT_CASH + HALT_EXPANSION"))
    elif ltv_val >= _ltv_yel:
        checks.append(("LTV", f"{ltv_val:.0%} ≥ {_ltv_yel:.0%}", "🟡 停止新增質押"))
    if not checks:
        print("  ✅ 全部閘門通過（無熔斷觸發）")
    else:
        for metric, val, action in checks:
            print(f"  {action}｜{metric}: {val}")

    # 重大時程檢查
    print("\n  重大時程檢查：")
    if today >= date(2026, 8, 15):
        print("  ☑ 8-15 國泰撥款：執行清高息壞債 + 400萬停泊配置（已到期）")
    else:
        print(f"  ☐ 8-15 國泰撥款：執行清高息壞債 + 400萬停泊配置（還有 {(date(2026,8,15)-today).days} 天）")
    oct_gate = "✅ 可執行" if can_do_lombard else "🔒 受PI狀態鎖定（未核准→延後）"
    print(f"  ☐ 10-01 國泰洲際W轉增貸（{oct_gate}）")

    # 下週關鍵節點
    print(f"\n  下週關鍵節點（{today.isoformat()} ~ {(today+timedelta(days=7)).isoformat()}）：")
    found = False
    if isinstance(events, list):
        for e in events:
            d = str(e.get("date", e.get("start", "")))[:10]
            try:
                ed = date.fromisoformat(d)
            except:
                continue
            if today <= ed <= today + timedelta(days=7):
                print(f"    📅 {d}: {e.get('item', e.get('title', '?'))}")
                found = True
    if not found:
        print("    （無）")

    # -------- 綜合建議 --------
    print("\n【本週綜合建議動作】")
    n = 1
    if rhythm_light != "🟢安全":
        print(f"  {n}. 🎵 Rhythm-08 {rhythm_light}：{'停止擴張質押' if rhythm_light=='🟡滯脹警戒' else '禁止新增買債/質押，只監控LTV'}")
        n += 1
    if fx_light != "🟢正常":
        print(f"  {n}. 💱 匯率{fx_light}：{'停止美元停泊加碼' if fx_light=='🟡警示' else '部分結匯回台幣，不對賭匯率'}")
        n += 1
    if not can_do_lombard:
        print(f"  {n}. 🎫 PI 未核准：禁 Lombard 質押；10/1 轉增貸建議延後")
        n += 1
    if today < date(2026, 8, 15):
        print(f"  {n}. 🔵 9/29 已撥款：質押 590萬@2.65%（10:57 入帳；表定 540萬＝本金{_cg_wan()}萬×4.5成，實撥＝池市值1,177.9萬×約5成）→ 清償 500萬高息負債（第一批 保單借貸 200萬已提出申請、待入帳；後續 券商100萬@3.92%＋保單餘200萬@4%）；月息 16,600 → 13,029（淨省 3,571/月）；⛔ 原『買富達600+MMF600萬→MMF轉標案預備金』已作廢")
        n += 1
    print(f"  {n}. 🛡️ 400萬停泊永遠禁止質押（防火牆）；全域凍結≠賣光舊部位")
    print("=" * 58)

if __name__ == "__main__":
    main()
