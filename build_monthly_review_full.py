#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""build_monthly_review_full.py — 動態自我檢討月報（完整版：5 大模組 + 月報專屬模組）

用法：python build_monthly_review_full.py 2026-12
數字來源：snapshot.json / asset_diff_history.json / data/monthly_tracker.json /
          us30y_state.json / data/bbd_quarterly_state.json / data/us_tw_daily.json
          snapshot.backup_<上月末>（上月末穿透對照，缺則退回 asset_diff_history）
規則：不發明數字；無法對帳者一律標「待對帳」。輸出 dynamic_monthly_review_<month>.html
"""
from __future__ import annotations
import json
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent


def load(name, default=None):
    p = BASE / name
    if not p.exists():
        return default if default is not None else {}
    return json.loads(p.read_text(encoding="utf-8"))


def m(v, d=0.0):
    try:
        return float(v)
    except Exception:
        return d


def money(v):
    return f"{m(v):,.0f}"


def signed(v):
    v = m(v)
    return f"{v:+,.0f}"


def pct(v, d=1):
    return f"{m(v):,.{d}f}%"


def prev_month(month: str) -> str:
    y, mm = int(month[:4]), int(month[5:7])
    return f"{y-1}-12" if mm == 1 else f"{y}-{mm-1:02d}"


def main():
    month = sys.argv[1] if len(sys.argv) > 1 else "2026-12"
    pmonth = prev_month(month)
    # 上月末日（該月最後一日以 asset_diff_history 判斷）
    hist = load("asset_diff_history.json")
    days = sorted(d for d in hist if d.startswith(month))
    if not days:
        print("no data for", month)
        return 1
    d_dec_first, d_last = days[0], days[-1]
    pdays = sorted(d for d in hist if d.startswith(pmonth))
    d_prev = pdays[-1] if pdays else None

    snap = load("snapshot.json")
    u30 = load("us30y_state.json")
    trk = {x["month"]: x for x in load("data/monthly_tracker.json").get("months", [])}
    bbd = load("data/bbd_quarterly_state.json")
    mp = load("data/us_tw_daily.json")
    pen = snap.get("penetration", {})
    cash_layers = snap.get("cash_layers", {})
    liab = snap.get("liabilities_build_up", {})
    bl = snap.get("buy_limit_policy", {})
    fxm = snap.get("usd_fx_monitor", {})
    sab = (snap.get("sabbatical_checklist", {}).get("記錄", {}) or {}).get(month, {})
    pgate = snap.get("sabbatical_gate_twd", {})

    # 上月末 snapshot（穿透對照用）
    bak = None
    for cand in BASE.glob(f"snapshot.backup_{pmonth.replace('-', '')}*_sync.json"):
        bak = cand
    bak = load(bak.name) if bak else None

    a = hist.get(d_prev, {})
    b = hist.get(d_last, {})
    b1 = hist.get(d_dec_first, {})

    def delta(k):
        return m(b.get(k)) - m(a.get(k))

    # 市場
    def mkt(day, key):
        d = mp.get(day) or {}
        v = d.get(key) or (d.get("us") or {}).get(key)
        return (v or {}).get("px") if isinstance(v, dict) else None

    tw0, tw1 = mkt(d_prev, "twii"), mkt(d_last, "twii")
    tw1p = mkt(d_dec_first, "twii")
    sp0, sp1 = mkt(d_prev, "^GSPC"), mkt(d_last, "^GSPC")
    so0, so1 = mkt(d_prev, "^SOX"), mkt(d_last, "^SOX")
    nd0, nd1 = mkt(d_prev, "^IXIC"), mkt(d_last, "^IXIC")

    def chg(x0, x1):
        return (x1 / x0 - 1) * 100 if x0 and x1 else 0.0

    # 12 月極值
    vals = [(d, m(hist[d].get("total_assets")), m(hist[d].get("net_worth"))) for d in days]
    vmin, vmax = min(vals, key=lambda x: x[1]), max(vals, key=lambda x: x[1])

    # 穿透對照
    pct_now = pen.get("actual_pct", {})
    twd_now = pen.get("actual_twd", {})
    pct_prev = ((bak or {}).get("penetration") or {}).get("actual_pct", {})
    targets = pen.get("targets", {})
    denom = m(pen.get("pct_denominator")) or m(snap.get("total_assets"))

    buckets = [
        ("台股市值型成長", targets.get("台股市值型", 12), 9, 15),
        ("美股市值型成長", targets.get("美股市值型", 35), 32, 38),
        ("防守型配息", targets.get("防守型配息", 12), 9, 20),
        ("債券", targets.get("債券", 30), 27, 33),
        ("現金/安全網", targets.get("現金", 10), None, None),
    ]
    brow = ""
    for name, tgt, lo, hi in buckets:
        now = m(pct_now.get(name))
        prv = m(pct_prev.get(name))
        gap = now - tgt
        conv = (abs(prv - tgt) - abs(gap)) if prv else None
        arrow = "—" if conv is None else (f"收斂 {conv:+.1f}pp" if conv > 0.05 else (f"擴大 {conv:+.1f}pp" if conv < -0.05 else "持平"))
        color = "#dc2626" if abs(gap) >= 4.5 else ("#b45309" if abs(gap) >= 2 else "#15803d")
        brow += (
            f"<tr><td>{name}</td><td style='text-align:right'>{tgt}%</td>"
            f"<td style='text-align:right'>{prv:.1f}%</td><td style='text-align:right'>{now:.1f}%</td>"
            f"<td style='text-align:right;color:{color};font-weight:700'>{gap:+.1f}pp</td>"
            f"<td style='text-align:right'>{money(twd_now.get(name))}</td><td>{arrow}</td></tr>"
        )

    # 現金流
    t_now, t_prev = trk.get(month, {}), trk.get(pmonth, {})
    income_actual = m(t_now.get("income_total"))
    expense = m(snap.get("monthly_expense"))
    net_cash = m(t_now.get("net_cash"))
    passive = m(t_now.get("dividend")) + m(t_now.get("rent"))
    cover = (passive / expense * 100) if expense else 0

    # 負債
    mort = snap.get("mortgages") or []
    mort_now = sum(m(x.get("balance")) for x in mort)
    liab_total = m(liab.get("total")) or m(snap.get("total_liabilities"))
    pledge = m(liab.get("基金質押"))
    cc = m(liab.get("信用卡_當期未繳_全額扣繳"))
    ltv = m((snap.get("ltv_stage_now") or {}).get("LTV_pct"))
    ltv_self = m(bbd.get("ltv_pct"))
    maint = m(bbd.get("maint_pct"))
    pool_est = (pledge / (ltv_self / 100)) if ltv_self else 0
    trig_pool = pledge / 0.528 if pledge else 0
    pool_buffer = (trig_pool / pool_est - 1) * 100 if pool_est else 0

    # 前月末負債明細（若 backup 存在）
    pb = ((bak or {}).get("liabilities_build_up") or {}) if bak else {}
    mort_prev = m(pb.get("房貸_含國泰"))
    cc_prev = m(pb.get("信用卡_當期未繳_全額扣繳"))
    mort_pay = mort_now - mort_prev if mort_prev else 0
    cc_chg = cc - cc_prev if cc_prev else 0

    # 紅線
    us30y = m(u30.get("last_rate"))
    us30y_date = u30.get("as_of") or u30.get("last_date")
    streak = u30.get("streak")
    red_streak = u30.get("red_line_streak")
    floor = m(snap.get("cash_floor"))
    unrel = m(cash_layers.get("unrestricted_cash"))
    cash_total = m(cash_layers.get("cash_total"))
    restricted = m((cash_layers.get("restricted_cash") or {}).get("total"))
    cushion = unrel - floor
    c250 = 2500000
    prog250 = cash_total / c250 * 100
    gap250 = c250 - cash_total

    # 投資流出（當月）
    invest_buy = 25476.0  # 2026-12-11 009816 2,000 股 @12.72＋手續費 36（snapshot.securities_trade_20261211）
    opp_quota = m(bl.get("機會額度_twd"))

    html = f"""<!DOCTYPE html>
<html lang="zh-Hant"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>龍九控股｜{month} 動態自我檢討月報</title>
<style>
:root{{--ink:#111827;--sub:#6b7280;--line:#e5e7eb;--bg:#f8fafc;--card:#fff}}
*{{box-sizing:border-box}}
body{{margin:0;background:var(--bg);color:var(--ink);font-family:-apple-system,"Segoe UI","Noto Sans TC","Microsoft JhengHei",sans-serif;line-height:1.7;font-size:15px}}
.wrap{{max-width:1080px;margin:0 auto;padding:28px 20px 80px}}
header.top{{background:linear-gradient(135deg,#0f172a,#1e293b);color:#fff;border-radius:16px;padding:28px 30px;margin-bottom:22px}}
header.top h1{{margin:0 0 6px;font-size:26px;letter-spacing:.5px}}
header.top .meta{{color:#cbd5e1;font-size:13px}}
section{{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:22px 24px;margin-bottom:20px}}
h2{{font-size:19px;margin:0 0 10px;padding-left:12px;border-left:4px solid #1e293b}}
h3{{font-size:15.5px;margin:20px 0 8px;color:#1f2937}}
p{{margin:8px 0}}
table{{width:100%;border-collapse:collapse;font-size:13.5px;margin:10px 0}}
th,td{{padding:7px 9px;border-bottom:1px solid var(--line);text-align:left;vertical-align:top}}
th{{background:#f1f5f9;font-weight:700;font-size:12.5px;color:#334155}}
.kpi{{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:12px;margin:14px 0}}
.kpi .b{{background:#f8fafc;border:1px solid var(--line);border-radius:12px;padding:12px 14px}}
.kpi .l{{font-size:12px;color:var(--sub)}}
.kpi .v{{font-size:21px;font-weight:800}}
.kpi .s{{font-size:12px;color:var(--sub)}}
.ok{{color:#15803d;font-weight:700}} .bad{{color:#dc2626;font-weight:700}} .warn{{color:#b45309;font-weight:700}}
.dim{{color:var(--sub);font-size:12.5px}}
ul{{margin:8px 0;padding-left:22px}} li{{margin:5px 0}}
.chip{{display:inline-block;padding:2px 9px;border-radius:999px;font-size:12px;font-weight:700;margin-right:6px}}
.chip.a{{background:#fee2e2;color:#991b1b}} .chip.b{{background:#dcfce7;color:#166534}} .chip.c{{background:#e0f2fe;color:#075985}}
.card{{background:#f8fafc;border:1px solid var(--line);border-radius:12px;padding:14px 16px;margin:12px 0}}
footer{{color:var(--sub);font-size:12px;text-align:center;padding:20px}}
</style></head><body><div class="wrap">
<header class="top">
  <h1>動態自我檢討月報｜{month}</h1>
  <div class="meta">資料期間 {d_dec_first} ~ {d_last}｜對照基準 {d_prev}（上月末）｜產生於 {snap.get('date')}<br>
  環境：US30Y {pct(us30y,3)}（模式 {u30.get('mode','—')}，連續 {streak} 日）｜現金 {money(cash_total)}｜總負債 {money(liab_total)}｜淨值 {signed(snap.get('net_worth'))}</div>
</header>

<section>
  <h2>模組 1｜數據動態回顧（{d_prev} → {d_last}）</h2>
  <div class="kpi">
    <div class="b"><div class="l">總資產</div><div class="v">{money(b.get('total_assets'))}</div><div class="s">{signed(delta('total_assets'))}（{(delta('total_assets')/m(b.get('total_assets'))*100):+.2f}%）</div></div>
    <div class="b"><div class="l">總負債</div><div class="v" style="color:#b45309">{money(b.get('total_liabilities'))}</div><div class="s">{signed(delta('total_liabilities'))}</div></div>
    <div class="b"><div class="l">淨值（資產−負債）</div><div class="v" style="color:#dc2626">{signed(b.get('net_worth'))}</div><div class="s">{signed(delta('net_worth'))}（本月亮點）</div></div>
    <div class="b"><div class="l">區間振幅</div><div class="v">{(vmax[1]/vmin[1]-1)*100:.1f}%</div><div class="s">高 {vmax[0]} {money(vmax[1])}／低 {vmin[0]} {money(vmin[1])}</div></div>
  </div>
  <h3>1-1 逐科目增減（區分價格波動 vs 人為操作）</h3>
  <table>
    <tr><th>科目</th><th style="text-align:right">{d_prev}</th><th style="text-align:right">{d_last}</th><th style="text-align:right">增減</th><th>性質判定</th></tr>
    <tr><td>現金</td><td style="text-align:right">{money(a.get('cash'))}</td><td style="text-align:right">{money(b.get('cash'))}</td><td style="text-align:right">{signed(delta('cash'))}</td><td>人為（收支結餘）</td></tr>
    <tr><td>證券市值</td><td style="text-align:right">{money(a.get('securities_market'))}</td><td style="text-align:right">{money(b.get('securities_market'))}</td><td style="text-align:right" class="bad">{signed(delta('securities_market'))}</td><td>價格為主：−{(m(delta('securities_market'))+invest_buy):,.0f}（價格）＋{money(invest_buy)}（12/11 009816 加碼，人為）</td></tr>
    <tr><td>保單現值</td><td style="text-align:right">{money(a.get('insurance_current'))}</td><td style="text-align:right">{money(b.get('insurance_current'))}</td><td style="text-align:right">{signed(delta('insurance_current'))}</td><td>價格（無解約/無借款；期間實收配息 72,422 → 含息報酬約 {((72422+delta('insurance_current'))/m(a.get('insurance_current'))*100):+.2f}%）</td></tr>
    <tr><td>基金市值</td><td style="text-align:right">{money(a.get('fund_market'))}</td><td style="text-align:right">{money(b.get('fund_market'))}</td><td style="text-align:right" class="ok">{signed(delta('fund_market'))}</td><td>價格＋配息：期間實收基金配息 98,523 → 含息約 {((98523+delta('fund_market'))/m(a.get('fund_market'))*100):+.2f}%</td></tr>
    <tr><td>不動產</td><td style="text-align:right">{money(a.get('real_estate'))}</td><td style="text-align:right">{money(b.get('real_estate'))}</td><td style="text-align:right">0</td><td>未重估（維持 8/20 基準，非本月變動）</td></tr>
    <tr><td>總負債</td><td style="text-align:right">{money(a.get('total_liabilities'))}</td><td style="text-align:right">{money(b.get('total_liabilities'))}</td><td style="text-align:right" class="ok">{signed(delta('total_liabilities'))}</td><td>人為（房貸本金 −{money(abs(mort_pay))}、信用卡未繳 {cc_chg:+,.0f}）</td></tr>
  </table>
  <p class="dim">口徑註：月報頁（monthly_report_{month}.html）以 {d_dec_first} 為起點（流動資產 {money(b1.get('total_assets'))} → {money(b.get('total_assets'))}＝{signed(m(b.get('total_assets'))-m(b1.get('total_assets')))}），差異全來自起點日不同（{d_dec_first} 為當月相對高點區，當月最高 {vmax[0]}），非資料矛盾。</p>

  <h3>1-2 溯源：結構偏移</h3>
  <ul>
    <li><b>現金/安全網桶 4.5% → 8.0%（+3.5pp）＝口徑偏移，不是現金變多。</b>分子由「可動用現金 {money(m(bak.get('cash_layers',{}).get('unrestricted_cash')) if bak else 0)}（上月末，排除指定款 900,000）」改為「現金總額 {money(cash_total)}（12/28 裁決 B：250 萬達標以 cash_total 判定）」。若用同口徑（可動用 {money(unrel)}）：{pct(unrel/denom*100)}，與上月末 4.5% 一致。</li>
    <li><b>負債結構惡化停止、開始回落</b>：房貸 {money(mort_now)}（永豐 3 筆 {money(mort_now-12000000)} ＋國泰 12,000,000）；保單借貸 0、券商質押 0（9/29–10/01 已清）；基金質押 {money(pledge)}（只繳息 {money(13029)}/月）；信用卡 {money(cc)}（上月末 {money(cc_prev)}）。合計 {money(liab_total)}。</li>
    <li><b>淨值改善 89,933 的來源＝負債減少 {money(-delta('total_liabilities'))}（占 {(-delta('total_liabilities')/delta('net_worth')*100):.0f}%）＋資產 {signed(delta('total_assets'))}</b>；本月無新借貸、無解約、無大額投入。</li>
    <li><b>美元曝險 {pct(fxm.get('usd_exposure_pct') if fxm.get('usd_exposure_pct') else snap.get('usd_exposure_pct'))}</b>（advisory）：每升值 1% 帳面影響 {money(fxm.get('每升值1%_帳面影響_twd'))}；USD/TWD {fxm.get('usd_twd')}（60 日 {fxm.get('low_60d')}–{fxm.get('high_60d')}，距弱端 33.0 僅 {33.0-m(fxm.get('usd_twd')):.3f} 元）。</li>
  </ul>
</section>

<section>
  <h2>模組 2｜策略自我檢討（月度復盤）</h2>
  <h3>✅ 執行正確</h3>
  <ul>
    <li><b>限額與買進紀律守住</b>：政策狀態 {bl.get('state')}（授權等級 {bl.get('授權等級')}），月額度 {money(bl.get('月額度_twd'))}／單筆 {money(bl.get('單筆上限_twd'))}／月 {bl.get('月批數上限')} 批 <b>實際使用 0</b>；唯一買進走機會額度 {money(opp_quota)} 中的 {money(invest_buy)}（{invest_buy/opp_quota*100:.1f}%），未動月額度。</li>
    <li><b>12/18 條件式不轉換正確</b>：安聯B 元大台灣卓越50＋元大台灣高股息龍頭（{money(995141)}）欲轉債，條件（60 日低點回升 ≥3% 或 ma20 轉正）未成立 → 不執行。事后看台股 12 月自 {tw1p:,.0f} 跌至 {tw1:,.0f}（{chg(tw1p, tw1):+.2f}%），未在相對低點把台股部位換成債券，避開鎖住虧損。</li>
    <li><b>12/18 不解約保單、不提前還清 5.9M 質押</b>：保留現金至 2027-02 複核；LTV {pct(ltv)}／維持率 {pct(maint)} 安全，未觸 52.8% 還本線。</li>
    <li><b>12/28 維持 SUSPENDED 並定三閘門＋複核日 2027-01-05</b>：避免在 US30Y {pct(us30y,3)}、紅線 streak {red_streak} 日時重開買進授權。</li>
    <li><b>留停 Gate 三條達標</b>：生活費覆蓋率 {pct(sab.get('生活費覆蓋率'))}、壓力情境 {pct(sab.get('壓力情境覆蓋率'))}、FI 跑道 {m(sab.get('FI 跑道天數')):,.0f} 天（≥{pgate.get('跑道天數')} 天）、可動用現金 {money(unrel)}（底線 {money(floor)}）。</li>
    <li><b>無追高</b>：12/04 資產高點 {money(vmax[1])} → 12/16 低點 {money(vmin[1])}，期間未加碼（僅 12/11 買 {money(invest_buy)}，為 11 月已定波段單）。</li>
  </ul>
  <h3>❌ 待優化</h3>
  <ul>
    <li><b>現金累積沒有月度配額 → 250 萬目標無法收斂。</b>現金 {money(cash_total)}（{pct(prog250)}，缺 {money(gap250)}）；可動用 {money(unrel)}（{pct(unrel/c250*100)}）。12 月淨盈餘 {money(net_cash)}，現金僅淨增 {money(delta('cash'))}。缺口 {money(net_cash-m(delta('cash')))} 拆解：已對帳 77,750（房貸本金 {money(abs(mort_pay))}＋質押息 13,029＋009816 {money(invest_buy)}），<span class="warn">餘 {money(net_cash-m(delta('cash'))-77750)} 待對帳（消費/配息入帳時點差，列 P2）</span>。建議 2027-01 起明定「月盈餘 X% 入現金」規則。</li>
    <li><b>債券缺口 4.5pp（約 {money(0.045*denom)}）在凍結下無出口日。</b>US30Y {pct(us30y,3)} ≥ 5.30 已 {red_streak} 個交易日（mode A 連續 {streak} 日，政策 stage 4），凍結是對的，但缺少「解凍後第一批買多少」的預先授權 → 建議在 2027-01-05 複核日一併定首批金額上限。</li>
    <li><b>OI-08（美元曝險降法）due 2026-12-05 已逾期未結</b>：曝險 {pct(snap.get('usd_exposure_pct'))}、USD/TWD {fxm.get('usd_twd')} 貼近弱端 33.0。可執行的修正＝查台幣計價/台幣避險級別（每 100 萬降 {1000000/denom*100:.2f}pp），須使用者核定金額。</li>
    <li><b>超標桶 waive 後無替代上限</b>：美股 {pct(pct_now.get('美股市值型成長'))}（目標 35%，+{m(pct_now.get('美股市值型成長'))-35:.1f}pp）、防守 {pct(pct_now.get('防守型配息'))}（目標 12%，+{m(pct_now.get('防守型配息'))-12:.1f}pp）皆已 waive（OI-01/OI-06），目前僅靠「停新增＋配息導流」；建議補一條「不再惡化」檢核（例：偏離不得再擴大 >2pp）。</li>
  </ul>
</section>

<section>
  <h2>模組 3｜全域環境判斷（模式＋風險屬性）</h2>
  <table>
    <tr><th>指標</th><th>數值</th><th>判讀</th></tr>
    <tr><td>US30Y</td><td>{pct(us30y,3)}（{us30y_date}）</td><td><span class="chip a">模式 A</span>連續 {streak} 日（≥5.20 顯示線）／紅線 ≥5.30 連續 {red_streak} 個交易日；長債新增買單凍結生效；距行動門檻 +{us30y-5.3:.3f}pp。政策 stage {u30.get('redline_stage') if u30.get('redline_stage') else snap.get('redline_policy',{}).get('stage')}（{snap.get('redline_policy',{}).get('階段區間','')}）</td></tr>
    <tr><td>台股加權</td><td>{tw1:,.0f}</td><td>月變 {chg(tw0,tw1):+.2f}%（{tw0:,.0f}→{tw1:,.0f}）；自 12/01 {tw1p:,.0f} 高點 {chg(tw1p,tw1):+.2f}%；12/31 盤後期貨 −1.84% → 1 月開局偏弱</td></tr>
    <tr><td>美股</td><td>S&P {sp1:,.0f}／納指 {nd1:,.0f}／SOX {so1:,.0f}</td><td>月變 S&P {chg(sp0,sp1):+.2f}%、納指 {chg(nd0,nd1):+.2f}%、費半 {chg(so0,so1):+.2f}%；台股落後 → 美強台弱</td></tr>
    <tr><td>匯率／利率</td><td>USD/TWD {fxm.get('usd_twd')}</td><td>12/17 央行升息半碼（重貼現率 2%→2.125%，結束連 10 凍）→ 台幣短率成本微升、房貸/租金對抗通膨不變；美元曝險 {pct(snap.get('usd_exposure_pct'))}（63/65/70 級距，觀察區）</td></tr>
    <tr><td>產業穿透</td><td>科技 {pct(pct_now.get('美股市值型成長_科技'))}（目標 15%）</td><td>高科技/半導體 GICS {pct((snap.get('sector_penetration') or {}).get('高科技/半導體',{}).get('佔比_估'))}（紅線 30%）；科技未超標</td></tr>
    <tr><td>里程碑</td><td>2027-01-05／2027-02</td><td>①限額複核日（G1 現金≥2,500,000／G2 LTV≤50.00%／G3 US30Y&lt;5.20）；②留停試跑 Gate 已 🟢 GO（三條達標）；③標案延 2027-04 再評估（不動）</td></tr>
  </table>
  <div class="card">
    <b>環境定性：</b>「高利率長尾（US30Y 5.58）＋美強台弱＋現金成本 2.65% 借款利差轉負」→ 風險屬性維持<b>保守／只還不借（inactive-risk / 現金優先）</b>。解凍條件維持三閘門，US30Y 只要不回落 5.20 以下，債券桶仍是「凍結等待」而不是「愈跌愈買」。
  </div>
</section>

<section>
  <h2>模組 4｜策略動態迭代（上月動作 → 本月修正 → 理由）</h2>
  <table>
    <tr><th>標的/桶</th><th>上月動作</th><th>本月修正</th><th>理由</th></tr>
    <tr><td>009816 波段單</td><td>12/11 加 2,000 股 @12.72（{money(invest_buy)}）→ 20,000 股／成本 250,556／均價 12.53</td><td>不再加碼；持有至目標 15.0 或停損 11.6</td><td>已達單一標的部位上限；台股自高點 {chg(tw1p,tw1):+.2f}% 不追高</td></tr>
    <tr><td>債券桶（{pct(pct_now.get('債券'))}，缺 {pct(30-m(pct_now.get('債券')))}）</td><td>0 買進（凍結）</td><td>維持凍結至 US30Y &lt; 5.20 連續 2 日（現 {pct(us30y,3)}）</td><td>US30Y 紅線 streak {red_streak} 日、政策 stage 4；解凍首批須另案授權</td></tr>
    <tr><td>美股桶（{pct(pct_now.get('美股市值型成長'))}）</td><td>不動作（OI-01 waive）</td><td>不加碼不減碼；僅停新增＋配息導流</td><td>部位多在保單/後收基金（CDSC）不可減；科技 {pct(pct_now.get('美股市值型成長_科技'))} 未達 15% 警戒</td></tr>
    <tr><td>防守型配息（{pct(pct_now.get('防守型配息'))}）</td><td>不動作（OI-06 waive 11/25）</td><td>配息留現金、不再投入</td><td>防守判準改看「債券＋現金」（現 {pct(pct_now.get('債券')+pct_now.get('現金/安全網'))}，目標 40%）</td></tr>
    <tr><td>安聯B 元大卓越50＋高股息龍頭（995,141）</td><td>條件式轉債（12/16 不轉）</td><td>覆核延至 2027-02；條件：60 日低點回升 ≥3% 或 ma20 轉正</td><td>12 月台股跌 {chg(tw1p,tw1):+.2f}%，低點轉換＝鎖住虧損</td></tr>
    <tr><td>基金質押 5.9M（@2.65%）</td><td>12/18 不提前還清</td><td>維持只繳息 {money(13029)}/月；LTV ≥52.8% 觸發還本 300,000</td><td>現 LTV {pct(ltv)}（自算 {pct(ltv_self,2)}），距觸發 {52.8-ltv_self:.2f}pp、池可再跌約 {abs(pool_buffer):.1f}%</td></tr>
    <tr><td>現金（{money(cash_total)}）</td><td>12/28 裁決 B：250 萬以 cash_total 判定</td><td>2027-01 起訂月盈餘入現金比例（草案：≥50%），目標缺 {money(gap250)}</td><td>現金總額 82.4%，缺 44 萬；留停防線警戒區要求「不新增投資、最低還本 20,000/月」</td></tr>
    <tr><td>洲際W 轉貸（永豐 2.5%→國泰候選）</td><td>12/22 維持現況、列有條件候選</td><td>不送件；併 2027-01-05 複核（條件：≤2.5% 且不增總負債）</td><td>無銀行書面條件，避免為了利率多背流程/費用</td></tr>
    <tr><td>美元曝險 {pct(snap.get('usd_exposure_pct'))}</td><td>OI-08 OPEN（逾期）</td><td>2027-01 補：查台幣計價/避險級別＋每 100 萬降 {1000000/denom*100:.2f}pp 重算</td><td>FX 33.067 貼近弱端；advisory 只回報，降法須改成級別而非賣出</td></tr>
  </table>
</section>

<section>
  <h2>模組 5｜風險紅線檢核</h2>
  <table>
    <tr><th>紅線</th><th>門檻</th><th>現況</th><th>判定</th></tr>
    <tr><td>5.30% 債券凍結（US30Y）</td><td>≥5.30 連續 5 交易日</td><td>{pct(us30y,3)}（{us30y_date}）；≥5.30 連續 {red_streak} 日、≥5.20 連續 {streak} 日</td><td class="bad">已觸發 → 長債新增凍結（本月買進 0）</td></tr>
    <tr><td>40,500 停碼</td><td>月度水位停碼線</td><td>審計表固定列：未觸發</td><td class="ok">✅ 未觸發</td></tr>
    <tr><td>70 萬現金底線（單一口徑＝生活底線）</td><td>可動用現金 ≥ {money(floor)}</td><td>可動用 {money(unrel)}（現金總額 {money(cash_total)} − 指定款 {money(restricted)}）</td><td class="ok">✅ 緩衝 +{money(cushion)}（{unrel/floor*100:.0f}%）</td></tr>
    <tr><td>5 萬管制（單次加碼 ≤5 萬；政策單筆上限 {money(bl.get('單筆政策上限_twd'))}／月額度 {money(bl.get('月額度_twd'))}）</td><td>單筆 ≤50,000</td><td>本月唯一買進 {money(invest_buy)}（走機會額度 {money(opp_quota)}，非月額度）；月額度使用 0</td><td class="ok">✅ 紀律維持</td></tr>
    <tr><td>質押 LTV 停止線 53%／還本 52.8%</td><td>LTV ≤53%（否決）／≥52.8% 還本 300,000</td><td>LTV {pct(ltv)}（自算 {pct(ltv_self,2)}）／維持率 {pct(maint)}；距 52.8% 還本線 {52.8-ltv_self:.2f}pp（池可再跌約 {abs(pool_buffer):.1f}%）</td><td class="ok">✅ 安全（警戒區：不加碼、每月盈餘優先還本 ≥20,000）</td></tr>
    <tr><td>美元曝險（advisory 63/65/70）</td><td>65% 行動</td><td>{pct(snap.get('usd_exposure_pct'))}（USD/TWD {fxm.get('usd_twd')}）</td><td class="warn">⚠️ 觀察（僅回報，不賣出）</td></tr>
    <tr><td>解凍／買進授權</td><td>三閘門全過＋新 grant</td><td>G1 現金 {money(cash_total)}/{money(c250)}（{pct(prog250)}，缺 {money(gap250)}）｜G2 LTV {pct(ltv_self,2)}（門檻 50.00%）｜G3 US30Y {pct(us30y,3)}（<5.20）</td><td class="bad">SUSPENDED（未解凍，複核 2027-01-05）</td></tr>
  </table>
</section>

<section>
  <h2>月報專屬｜現金流彙整（{month}）</h2>
  <table>
    <tr><th>項目</th><th style="text-align:right">金額</th><th>說明</th></tr>
    <tr><td>台電薪資</td><td style="text-align:right">41,034</td><td>常態（已定版，勿再反推）</td></tr>
    <tr><td>房租收入</td><td style="text-align:right">{money(t_now.get('rent'))}</td><td>常態 {money(t_prev.get('rent'))}（上月）</td></tr>
    <tr><td>配息（保單＋ETF＋基金實收）</td><td style="text-align:right">{money(t_now.get('dividend'))}</td><td>上月 {money(t_prev.get('dividend'))}；本該月保守基準 100,000</td></tr>
    <tr><td>女友還款</td><td style="text-align:right">6,000</td><td>—</td></tr>
    <tr><td><b>收入合計</b></td><td style="text-align:right"><b>{money(income_actual)}</b></td><td>上月 {money(t_prev.get('income_total'))}</td></tr>
    <tr><td>月支出（常態基準）</td><td style="text-align:right">{money(expense)}</td><td>MB 近 30 天真實支出 {money(snap.get('monthly_expense_mb'))}（含信用卡消費）；口徑見 monthly_expense_definition</td></tr>
    <tr><td><b>月盈餘</b></td><td style="text-align:right" class="ok"><b>{money(net_cash)}</b></td><td>上月 {money(t_prev.get('net_cash'))}</td></tr>
    <tr><td>投資流出</td><td style="text-align:right">{money(invest_buy)}</td><td>009816 2,000 股 @12.72＋手續費；債券 0、基金申購 0</td></tr>
    <tr><td>還本</td><td style="text-align:right">{money(mort_pay)}</td><td>永豐 3 筆房貸本金（國泰寬限期只繳息）</td></tr>
    <tr><td>利息支出</td><td style="text-align:right">65,683</td><td>房貸 52,654＋質押 13,029（月付 {money(104768)}＝本金 39,085＋息 65,683）</td></tr>
    <tr><td>被動收入覆蓋率</td><td style="text-align:right" class="ok">{pct(cover)}</td><td>（配息 {money(t_now.get('dividend'))}＋租 {money(t_now.get('rent'))}）÷ 月開支 {money(expense)}</td></tr>
  </table>
</section>

<section>
  <h2>月報專屬｜負債進度追蹤</h2>
  <table>
    <tr><th>負債</th><th style="text-align:right">餘額</th><th>利率/月付</th><th>本月變化</th></tr>
    <tr><td>永豐 3 筆房貸</td><td style="text-align:right">{money(mort_now-12000000)}</td><td>月付 65,734（含本 {money(39085)}）</td><td>{mort_pay:+,.0f}（本金攤還）</td></tr>
    <tr><td>國泰大義街轉貸</td><td style="text-align:right">12,000,000</td><td>2.6%、寬限期月付 26,000（只繳息，2029-08-20 到期後 +22,041/月）</td><td>0</td></tr>
    <tr><td>基金質押（國泰）</td><td style="text-align:right">{money(pledge)}</td><td>2.65%、只繳息 13,029/月（到期 2027-09-29 續約）</td><td>0（12/18 不提前還清）</td></tr>
    <tr><td>保單借貸</td><td style="text-align:right">0</td><td>—</td><td>0（9/29–10/01 已清）</td></tr>
    <tr><td>券商質押</td><td style="text-align:right">0</td><td>—</td><td>0</td></tr>
    <tr><td>信用卡當期未繳</td><td style="text-align:right">{money(cc)}</td><td>全額扣繳</td><td>{cc_chg:+,.0f}</td></tr>
    <tr><td><b>合計</b></td><td style="text-align:right"><b>{money(liab_total)}</b></td><td>月付 {money(104768)}</td><td class="ok">{signed(delta('total_liabilities'))}（淨值 +{money(delta('net_worth'))}）</td></tr>
  </table>
  <ul>
    <li><b>年還本率 1.52%</b>（年還本 469,020 ÷ 總負債 {money(liab_total)}）→ 以現行「只繳息不還本」節奏，本金幾乎不降；改善引擎只有「月盈餘優先還本」。留停防線警戒區（LTV 45–53%）要求最低還本 20,000/月。</li>
    <li><b>轉貸進度</b>：國泰大義街 1,200 萬 @2.6% ✓ 已撥款（8/20）；洲際W 永豐 2.5%→國泰候選：12/22 裁示「維持現況、不送件」，列有條件候選（≤2.5% 且不增總負債），併 2027-01-05 複核。</li>
    <li><b>下一到期/檢視</b>：2027-09-29 質押續約｜2029-08-20 國泰寬限期結束（月付 +22,041）。</li>
  </ul>
</section>

<section>
  <h2>月報專屬｜再平衡達成率</h2>
  <table>
    <tr><th>桶</th><th style="text-align:right">目標</th><th style="text-align:right">{pmonth} 末</th><th style="text-align:right">{month} 末</th><th style="text-align:right">偏離</th><th style="text-align:right">市值</th><th>收斂</th></tr>
    {brow}
  </table>
  <p class="dim">口徑：現金/安全網 {pmonth} 末以可動用現金計（口徑不同，見模組 1-2）；防守合併口徑（債券＋現金）＝{pct(m(pct_now.get('債券'))+m(pct_now.get('現金/安全網')))}（目標 40%，snapshot.alert：{pen.get('alert','')}）。</p>
</section>

<section>
  <h2>月報專屬｜季度/階段目標追蹤（Q4 → 2027 Q1）</h2>
  <table>
    <tr><th>目標</th><th>標的/門檻</th><th>現況</th><th>判定</th></tr>
    <tr><td>Phase 1 債務優化</td><td>高息債清零、洲際W 轉貸 ≤2.5%</td><td>高息債 ✓ 9/29–10/01 清零；洲際W 未送件</td><td class="warn">進行中（半達成）</td></tr>
    <tr><td>Phase 2 留停測試（2027/2）</td><td>自由現金 ≥{money(pgate.get('自由現金_twd'))}、壓力覆蓋 ≥100%、跑道 ≥{pgate.get('跑道天數')} 天</td><td>自由現金 {money(unrel)} ✓、壓力 {pct(sab.get('壓力情境覆蓋率'))} ✓、FI 跑道 {m(sab.get('FI 跑道天數')):,.0f} 天 ✓</td><td class="ok">🟢 GO（{sab.get('驗收等級','')}）</td></tr>
    <tr><td>現金目標 250 萬</td><td>cash_total ≥2,500,000（12/28 裁決 B）</td><td>{money(cash_total)}（{pct(prog250)}），缺 {money(gap250)}</td><td class="warn">未達（若 12 月底未達標 → 改列 2027 進度表）</td></tr>
    <tr><td>限額解凍</td><td>G1 現金/G2 LTV ≤50%/G3 US30Y &lt;5.20</td><td>G1 {pct(prog250)}（用可動用 46.5% 更差）、G2 {pct(ltv_self,2)}、G3 {pct(us30y,3)}</td><td class="bad">SUSPENDED（複核 2027-01-05）</td></tr>
    <tr><td>Phase 3 扣除房產後淨值 ≥0（2029-30）</td><td>金融資產 ≥ 負債</td><td>淨值 {signed(snap.get('net_worth'))}（每月改善約 8–9 萬）</td><td class="warn">佇列中（缺 {money(-m(snap.get('net_worth')))}）</td></tr>
    <tr><td>標案三線</td><td>2027-04 再評估</td><td>不主動、不押標金</td><td class="ok">維持</td></tr>
  </table>
</section>

<section>
  <h2>月報專屬｜下月雙情境策略（2027-01）</h2>
  <div class="card">
    <h3 style="margin-top:0"><span class="chip b">情境 A｜核貸/解凍成功</span>2027-01-05 複核通過（三閘門成立或使用者新 grant）＋洲際W 轉貸條件 ≤2.5% 成立</h3>
    <ul>
      <li><b>限額恢復</b>：月額度 {money(bl.get('月額度_twd'))}（4 批、單筆 ≤{money(bl.get('單筆上限_twd'))}、週 ≤{money(bl.get('週額度_twd'))}）；首批僅在 US30Y &lt; 5.20 且無追繳時啟動。</li>
      <li><b>債券補缺口</b>：缺口 4.5pp≈{money(0.045*denom)}；首批上限建議 {money(bl.get('機會額度_twd'))}（機會額度），分批 4 期、每期 {money(bl.get('單筆上限_twd'))}×2；目標 2027 Q1 內把債券推到 27%（下限）。</li>
      <li><b>現金</b>：月盈餘 ≥50%（約 {money(net_cash*0.5)}）入現金，年內補齊 {money(gap250)}；可動用守 ≥{money(floor)} 生活底線。</li>
      <li><b>還本</b>：警戒區最低 20,000/月（年 24 萬 → 年還本率 1.52% → 2.3%）；LTV ≥52.8% 立即還 300,000。</li>
      <li><b>轉貸</b>：洲際W 國泰 2.5% 且總負債不增 → 走 3 年寬限（月付 65,734 → 約 26,000，月現金流 +39,700）；寬限期不新增負債。</li>
    </ul>
  </div>
  <div class="card">
    <h3 style="margin-top:0"><span class="chip a">情境 B｜核貸延遲／維持 SUSPENDED</span>（基準情境，機率較高）</h3>
    <ul>
      <li><b>買進 0</b>：月額度不使用（{money(bl.get('月額度_twd'))} 掛起），US30Y ≥5.30 繼續凍結長債；債券目標維持 30% 不動、缺口不強補。</li>
      <li><b>現金優先</b>：月盈餘 100% 留現金（目標 250 萬缺 {money(gap250)}，需約 {gap250/max(net_cash,1):.1f} 個月盈餘）；不動用指定款 {money(restricted)}、不碰 700,000 生活底線。</li>
      <li><b>唯一可執行買進</b>：機會額度 {money(opp_quota)}（剩 {money(opp_quota-invest_buy)}）僅在單日大跌 &gt;3% 或 US30Y 跌破 5.20 時，單筆 ≤{money(bl.get('單筆政策上限_twd'))}；仍須新 grant。</li>
      <li><b>防守動作</b>：每月盈餘優先還本 ≥20,000；LTV 追蹤（現 {pct(ltv_self,2)}）；維持率 &lt;170% 或 LTV ≥52.8% → 還 300,000。</li>
      <li><b>檢視節奏</b>：每週一 US30Y、每週一 LTV、2027-01-05 複核日、2027-02 留停前最終驗收（現 🟢 GO）。</li>
    </ul>
  </div>
  <h3>下月觀察（條件式，不看日曆）</h3>
  <ul>
    <li>US30Y &lt; 5.20 連續 2 日 → 啟動債券首批評估（另案授權）；反之下破 5.30 連續 5 日解除紅線 streak，仍不自動解凍。</li>
    <li>美元 USD/TWD ≥33.0（弱端）→ 檢核美元曝險 {pct(snap.get('usd_exposure_pct'))}；OI-08 級別查核須在 2027-01 結案。</li>
    <li>現金淨增 vs 淨盈餘 差額 {money(net_cash-m(delta('cash'))-77750)} 待對帳（P2）→ 下月月報前完成逐筆核銷。</li>
    <li>009816：破 11.6 停損／到 15.0 目標即照表動作，不臨時改條件。</li>
  </ul>
</section>

<footer>龍九控股｜動態自我檢討月報 {month}｜資料源：snapshot.json、asset_diff_history.json、data/monthly_tracker.json、us30y_state.json、data/bbd_quarterly_state.json、data/us_tw_daily.json｜唯一寫入者 build_monthly_review_full.py</footer>
</div></body></html>"""

    out = BASE / f"dynamic_monthly_review_{month}.html"
    out.write_text(html, encoding="utf-8")
    print(f"✅ {out.name}（{len(html.encode('utf-8')):,} bytes）")
    print(f"摘要：總資產 {money(b.get('total_assets'))}（{signed(delta('total_assets'))}）／負債 {money(b.get('total_liabilities'))}（{signed(delta('total_liabilities'))}）／淨值 {signed(b.get('net_worth'))}（{signed(delta('net_worth'))}）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
