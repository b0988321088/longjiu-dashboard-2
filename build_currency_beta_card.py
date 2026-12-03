#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""幣別×Beta 雙軌調整決策卡（2026-12-04 建立）
產出 currency_beta_card_<date>.html（符合 links_config __DECISION_CARD__ = *_card_*.html）

目的：同時降低美元曝險與 beta，不新增保險部位。
方案（使用者 2026-12-04 裁決 方案3）：
  ①保單B 摩根（美元）→ 元大卓越50 連結基金（台幣計價、保單內轉換、免費、T+4）
  ②證券賣出 123.4 萬（弱勢主動型＋純市值型），與①金額對沖 → 台股桶不變
  ③賣出資金買入：高息 60 萬（00878+40／00713+20）＋ 短天期 63.4 萬（00983D+40／00719B）
     → 防守型配息 20% 上限留 1pp 餘裕、債券缺口小幅收斂

資料源：snapshot.json（total_assets／penetration.actual_twd|actual_pct|targets／
        可接受範圍_pct／insurance_breakdown.policy_b_funds／usd_exposure_monitor／holdings）
所有數字現場讀取，不寫死；方案參數（金額）集中在 PLAN 區塊。
"""
from __future__ import annotations
import json, datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent
S = json.loads((BASE / "snapshot.json").read_text(encoding="utf-8"))
TODAY = datetime.date.today().isoformat()
TOT = float(S.get("total_assets") or 0)
PEN = S.get("penetration") or {}
ACT = PEN.get("actual_twd") or {}
PCT = PEN.get("actual_pct") or {}
RANGE = (S.get("可接受範圍_pct") or {})
PB = ((S.get("insurance_breakdown") or {}).get("policy_b_funds")) or {}
HOLD = {h["ticker"]: h for h in (S.get("holdings") or [])}

# ── 方案參數（2026-12-04 使用者裁決：方案3）────────────────────────
SELL = [  # (代號, 名稱, 金額, 說明)
    ("00981A", "主動統一台股增長", 193200, "全數（−8.2%，弱勢主動型）"),
    ("00984A", "主動安聯台灣高息", 129500, "全數（−11.1%）"),
    ("00888", "永豐台灣ESG", 170040, "全數（−9.5%；屬防守桶，賣出可騰出上限空間）"),
    ("00927", "群益半導體收益", 61000, "全數（−19.5%，科技權重最高）"),
    ("006208", "富邦台50", 446500, "全數 2,000 股（+13.4%）"),
    ("0050", "元大台灣50", 198400, "全數 2,000 股（+16.8%）"),
    ("009816", "凱基台灣TOP50", 34918, "約 2.4 張（留 226,442 不觸波段紀律）"),
]
BUY = [  # (代號, 名稱, 金額, 桶)
    ("00878", "國泰永續高股息", 400000, "防守型配息"),
    ("00713", "元大台灣高息低波", 200000, "防守型配息"),
    ("00983D", "主動富邦複合收益", 400000, "債券"),
    ("00719B", "元大美債1-3（短天期）", 233558, "債券"),
]
# 估算參數（僅用於 beta 當量與配息推估，非真值）
BETA = {"摩根": 0.60, "0050": 1.15, "賣出部位": 1.15, "高息": 0.70, "短債": 0.20}
YIELD = {"摩根": 0.070, "高息": 0.075, "短債": 0.055}
TECH_SELL_W = 0.519   # 賣出部位科技權重（估算，依 11 月穿透）
TECH_0050_W = 0.40    # 0050 科技權重（估算）

SELL_TOT = sum(x[2] for x in SELL)
BUY_TOT = sum(x[2] for x in BUY)
HI = sum(x[2] for x in BUY if x[3] == "防守型配息")
BD = sum(x[2] for x in BUY if x[3] == "債券")
MORGAN = next((v for k, v in PB.items() if "摩根" in k), 0.0)
POLICY_B = sum(PB.values())

# ── 現況 ───────────────────────────────────────────────────────────
def g(key, default=0.0):
    return float(ACT.get(key, default) or 0.0)

tw0, us0, de0, bd0, ca0 = g("台股市值型成長"), g("美股市值型成長"), g("防守型配息"), g("債券"), g("現金/安全網")
tech0 = g("美股市值型成長_科技")
usd0 = None
_m = S.get("usd_exposure_monitor") or {}
for _cand in ((_m.get("current") or {}).get("匯率曝險合計"),
              (_m.get("current") or {}).get("合計"), S.get("usd_exposure_pct")):
    if isinstance(_cand, (int, float)):
        usd0 = float(_cand)
        break
if usd0 is None:
    usd0 = (us0 / TOT * 100) if TOT else 0.0
if usd0 > 100 and TOT:        # 來源若是「金額」而非百分比 → 換算成佔總資產
    usd0 = usd0 / TOT * 100
usd0 = min(max(usd0, 0.0), 100.0)

# ── 執行後 ─────────────────────────────────────────────────────────
tw1 = tw0 + MORGAN - SELL_TOT                 # 保單轉入 ↔ 證券賣出，台股淨不變
de1 = de0 - next(x[2] for x in SELL if x[0] == "00888") + HI
bd1 = bd0 + BD
us1 = usd0 - (MORGAN / TOT * 100 if TOT else 0)   # 以匯率曝險口徑計算（已扣避險）
tech1 = tech0 - (SELL_TOT * TECH_SELL_W) + (MORGAN * TECH_0050_W)
beta_net = (MORGAN * (BETA["0050"] - BETA["摩根"])
            - SELL_TOT * BETA["賣出部位"]
            + HI * BETA["高息"] + BD * BETA["短債"])
div_delta = (-MORGAN * YIELD["摩根"] + HI * YIELD["高息"] + BD * YIELD["短債"]) / 12
crash_win = -beta_net * 0.0905                # 指數 −9.05% 情境（11 月實測幅度）

def pct(v):
    return v / TOT * 100 if TOT else 0.0

def fmt(v):
    return f"{v:,.0f}"

def band(key):
    r = RANGE.get(key) or {}
    lo, hi = r.get("下限"), r.get("上限")
    if lo is None and hi is None:
        return "—"
    return f"{lo if lo is not None else '—'}–{hi if hi is not None else '—'}%"

def verdict(val, key, is_pct=True):
    r = RANGE.get(key) or {}
    lo, hi = r.get("下限"), r.get("上限")
    if lo is None and hi is None:
        return '<span class="tag info">參考</span>'
    if hi is not None and val > hi:
        return '<span class="tag bad">超上限</span>'
    if lo is not None and val < lo:
        return '<span class="tag warn">低於下限</span>'
    return '<span class="tag ok">範圍內</span>'

# ── HTML ───────────────────────────────────────────────────────────
h = [f"""<!DOCTYPE html><html lang="zh-TW"><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>幣別×Beta 雙軌調整決策卡</title>
<style>
body{{font-family:-apple-system,"PingFang TC","Microsoft JhengHei",sans-serif;background:#0b1220;color:#e5e7eb;margin:0;padding:18px}}
.wrap{{max-width:960px;margin:0 auto}}
.card{{background:#111a2e;border:1px solid #1f2b45;border-radius:14px;padding:16px;margin-bottom:14px}}
h1{{font-size:21px;margin:0 0 4px;color:#fff}}h2{{font-size:16px;margin:14px 0 8px;color:#93c5fd}}
.sub{{color:#94a3b8;font-size:12.5px}}
table{{width:100%;border-collapse:collapse;font-size:13px}}
th{{background:#16223c;color:#cbd5e1;text-align:left;padding:8px;border-bottom:1px solid #24314f;white-space:nowrap}}
td{{padding:7px 8px;border-bottom:1px solid #1b2740;vertical-align:top}}
td.num{{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}}
.tag{{display:inline-block;font-size:11px;font-weight:800;padding:2px 8px;border-radius:99px}}
.ok{{background:#064e3b;color:#6ee7b7}}.warn{{background:#78350f;color:#fcd34d}}
.bad{{background:#7f1d1d;color:#fca5a5}}.info{{background:#1e3a8a;color:#bfdbfe}}
.note{{font-size:12.5px;color:#94a3b8;line-height:1.75}}
.big{{font-size:15px;font-weight:800;color:#fff}}
.step{{background:#0f1a2f;border-left:3px solid #2563eb;padding:10px 12px;border-radius:8px;margin:8px 0}}
</style></head><body><div class="wrap">
<div class="card"><h1>🔀 幣別 × Beta 雙軌調整決策卡</h1>
<div class="sub">建立 {TODAY}｜總資產 {fmt(TOT)}｜目標：同時降美元曝險與 beta，不新增保險部位<br>
核心里念：保單B 240 萬換回台幣計價（降美元）＋ 證券對沖賣出 123.4 萬（降 beta）＋ 回補防守型（守配息）</div></div>"""]

# 一、三步總覽
h.append(f"""<div class="card"><h2>一、方案總覽（三步，金額互相對沖）</h2>
<div class="step"><b>① 保單 B（QL18488224）內部轉換</b>：摩根多重收益（美元）<b>{fmt(MORGAN)}</b> → 元大卓越50 連結基金（台幣）<br>
<span class="note">免費、無次數限制、T+4 生效；保單價值不變 → 保單借貸 LTV 不受影響</span></div>
<div class="step"><b>② 證券賣出</b>：<b>{fmt(SELL_TOT)}</b>（賣出不受限額模式限制，可一次做完）<br>
<span class="note">與①金額完全對沖 → 台股桶比重不變（不會撞 15% 上限）</span></div>
<div class="step"><b>③ 分批買入</b>：高息 <b>{fmt(HI)}</b>＋短天期 <b>{fmt(BD)}</b>＝<b>{fmt(BUY_TOT)}</b><br>
<span class="note">防守型配息桶有 20% 硬上限，故高息只買 {fmt(HI)}，其餘走債券</span></div>
</div>""")

# 二、保單B 轉換明細
rows = []
for k, v in PB.items():
    if "摩根" in k:
        rows.append(f'<tr><td>USDEQ5440 摩根多重收益（美元對沖，穩定月配）</td><td class="num">{fmt(v)}</td>'
                    f'<td class="num"><b>0</b></td><td><span class="tag warn">全數轉出</span></td></tr>')
    elif "T0010" in k:
        rows.append(f'<tr><td>NTDET0010 元大卓越50（台幣）</td><td class="num">{fmt(v)}</td>'
                    f'<td class="num"><b>{fmt(v + MORGAN)}</b></td><td><span class="tag ok">保留＋承接</span></td></tr>')
    elif "2640" in k:
        rows.append(f'<tr><td>NTDEQ2640 元大高股息優質龍頭（台幣）</td><td class="num">{fmt(v)}</td>'
                    f'<td class="num">{fmt(v)}</td><td><span class="tag ok">保留（深虧不賣）</span></td></tr>')
h.append(f"""<div class="card"><h2>二、保單 B 轉換明細（保單現值 {fmt(POLICY_B)}）</h2>
<table><thead><tr><th>標的</th><th class="num">現值</th><th class="num">轉換後</th><th>動作</th></tr></thead>
<tbody>{''.join(rows)}
<tr style="background:#16223c"><td><b>合計</b></td><td class="num"><b>{fmt(POLICY_B)}</b></td>
<td class="num"><b>{fmt(POLICY_B)}</b></td><td class="note">保單價值不變，僅幣別與 beta 改變</td></tr>
</tbody></table>
<div class="note" style="margin-top:8px">轉換後保單 B 為 T0010 {MORGAN + next((v for k, v in PB.items() if 'T0010' in k), 0):,.0f}
（{(MORGAN + next((v for k, v in PB.items() if 'T0010' in k), 0)) / POLICY_B * 100 if POLICY_B else 0:.1f}%）
＋ 2640 {next((v for k, v in PB.items() if '2640' in k), 0):,.0f}；
摩根為 B 內唯一美元部位，轉出後保單 B 100% 台幣計價。</div></div>""")

# 三、賣出清單
srows = []
for t, n, v, why in SELL:
    pnl = (HOLD.get(t) or {}).get("pnl_pct")
    pnl_s = f"{pnl:+.1f}%" if isinstance(pnl, (int, float)) else "—"
    srows.append(f'<tr><td>{t}</td><td>{n}</td><td class="num">{fmt(v)}</td><td class="num">{pnl_s}</td>'
                 f'<td class="note">{why}</td></tr>')
h.append(f"""<div class="card"><h2>三、證券賣出清單（合計 {fmt(SELL_TOT)}）</h2>
<table><thead><tr><th>代號</th><th>名稱</th><th class="num">金額</th><th class="num">帳面損益</th><th>說明</th></tr></thead>
<tbody>{''.join(srows)}
<tr style="background:#16223c"><td colspan="2"><b>合計</b></td><td class="num"><b>{fmt(SELL_TOT)}</b></td><td colspan="2" class="note">稅費約 3 千內（ETF 證交稅 0.1%＋手續費 0.1425%）</td></tr>
</tbody></table></div>""")

# 四、買入配置
brows = []
for t, n, v, bucket in BUY:
    cur = (HOLD.get(t) or {}).get("value")
    cur_s = fmt(cur) if isinstance(cur, (int, float)) else "0（新標的）"
    after = (cur + v) if isinstance(cur, (int, float)) else v
    brows.append(f'<tr><td>{t}</td><td>{n}</td><td>{bucket}</td><td class="num">{cur_s}</td>'
                 f'<td class="num">+{fmt(v)}</td><td class="num"><b>{fmt(after)}</b></td></tr>')
h.append(f"""<div class="card"><h2>四、買入配置（方案 3：高息 {fmt(HI)}＋短天期 {fmt(BD)}）</h2>
<table><thead><tr><th>代號</th><th>名稱</th><th>桶別</th><th class="num">目前</th><th class="num">加碼</th><th class="num">加碼後</th></tr></thead>
<tbody>{''.join(brows)}</tbody></table>
<div class="note" style="margin-top:8px">選擇理由：①00878／00713 為既有持股，加碼不新增標的；②00983D 為複合收益、00719B 為 1–3 年短天期，
避免單押 20 年期長債（利率敏感度高，要的是抗跌不是賭降息）。</div></div>""")

# 五、前後對照
def ycell(v, key):
    return f'<td class="num">{pct(v):.1f}%</td><td>{verdict(pct(v), key)}</td>'

crow = []
for name, key, v0, v1, tgt in [
    ("台股市值型成長", "台股市值型成長", tw0, tw1, "12"),
    ("美股市值型成長", "美股市值型成長", us0, us0, "35"),
    ("防守型配息", "防守型配息", de0, de1, "12"),
    ("債券", "債券", bd0, bd1, "30"),
    ("現金/安全網", None, ca0, ca0, "10"),
]:
    tgt_cell = f"{tgt}%（範圍 {band(key)}）" if key else "—（由 Gate 管理）"
    crow.append(f'<tr><td>{name}</td><td class="num">{pct(v0):.1f}%</td><td class="num"><b>{pct(v1):.1f}%</b></td>'
                f'<td class="note">{tgt_cell}</td>{ycell(v1, key) if key else "<td>—</td><td>" + verdict(None, "x") + "</td>"}</tr>')
h.append(f"""<div class="card"><h2>五、前後對照（分母＝總資產 {fmt(TOT)}）</h2>
<table><thead><tr><th>桶別</th><th class="num">現況</th><th class="num">執行後</th><th>目標／範圍</th><th class="num">執行後</th><th>判定</th></tr></thead>
<tbody>{''.join(crow)}</tbody></table>
<table style="margin-top:10px"><thead><tr><th>其他指標</th><th class="num">現況</th><th class="num">執行後</th><th>說明</th></tr></thead><tbody>
<tr><td>美元曝險</td><td class="num">{usd0:.1f}%</td><td class="num"><b>{us1:.1f}%</b></td>
<td class="note">−{MORGAN / TOT * 100 if TOT else 0:.1f}pp＝摩根轉台幣；台幣升值 1% 的帳面衝擊由 {usd0 / 100 * TOT / 10000:,.0f} 萬降到 {us1 / 100 * TOT / 10000:,.0f} 萬</td></tr>
<tr><td>科技曝險</td><td class="num">{pct(tech0):.1f}%</td><td class="num"><b>{pct(tech1):.1f}%</b></td>
<td class="note">硬上限 15%；賣出部位科技權重約 {TECH_SELL_W * 100:.0f}%，高於 0050 的 {TECH_0050_W * 100:.0f}% → 淨下降</td></tr>
<tr><td>Beta 曝險當量</td><td class="num">—</td><td class="num"><b>{beta_net / 10000:+.0f} 萬</b></td>
<td class="note">摩根({BETA['摩根']})→0050({BETA['0050']}) 升 {(MORGAN * (BETA['0050'] - BETA['摩根'])) / 10000:.0f} 萬；賣出 −{SELL_TOT * BETA['賣出部位'] / 10000:.0f} 萬；回補 +{(HI * BETA['高息'] + BD * BETA['短債']) / 10000:.0f} 萬</td></tr>
<tr><td>下次 −9% 股災少虧</td><td class="num">—</td><td class="num"><b>{crash_win / 10000:.1f} 萬</b></td>
<td class="note">以 11 月實測指數 −9.05% 情境推估（估算值，非保證）</td></tr>
<tr><td>月配息變化</td><td class="num">—</td><td class="num"><b>{div_delta:+,.0f}</b></td>
<td class="note">摩根月配消失約 −{MORGAN * YIELD['摩根'] / 12:,.0f}／月，高息＋短債補回約 {(HI * YIELD['高息'] + BD * YIELD['短債']) / 12:,.0f}／月</td></tr>
</tbody></table></div>""")

# 六、時程
h.append(f"""<div class="card"><h2>六、執行時程</h2>
<table><thead><tr><th>時點</th><th>動作</th><th>金額</th><th>備註</th></tr></thead><tbody>
<tr><td><b>D0</b></td><td>安聯 App：保單 B 摩根 → T0010 元大卓越50</td><td class="num">{fmt(MORGAN)}</td>
<td class="note">免費、全額一次、T+4；保留 2640 不賣</td></tr>
<tr><td><b>D+4</b></td><td>轉換生效 → 截圖回報 → 更新 snapshot</td><td class="num">—</td>
<td class="note">本人更新 insurance_breakdown／pending；四源同步後才動下一步</td></tr>
<tr><td><b>D+4～5</b></td><td>證券賣出 7 檔</td><td class="num">{fmt(SELL_TOT)}</td>
<td class="note">不受限額模式限制，可一次完成</td></tr>
<tr><td><b>D+5 起</b></td><td>買入 00878／00713／00983D／00719B</td><td class="num">{fmt(BUY_TOT)}</td>
<td class="note">受限額模式（月 37,498／單筆 10,000）→ 需 30 個月；見第七節</td></tr>
</tbody></table></div>""")

# 七、風險與待裁決
h.append(f"""<div class="card"><h2>七、風險與待裁決</h2><div class="note">
<b>① 限額模式（待裁決）</b>：現行月 37,498／單筆 10,000／月 4 批 → 買入端需約 30 個月才完成。
建議裁決「股票 → 防守型／債券型」的轉換買進<b>不計入限額</b>（性質是降 beta，非加碼加槓桿）；未核准則資金先停現金（beta 0，防守效果不變，僅少賺利差約 5 萬／年）。<br>
<b>② 防守桶 20% 硬上限</b>：00713／00878 屬防守型配息桶（非台股桶），本方案買 {fmt(HI)} 後約 {pct(de1):.1f}%，
保留約 {(20 - pct(de1)):.1f}pp 餘裕；若未來配息資產再漲，需注意不得越過 20%。<br>
<b>③ 過渡期現金</b>：賣出後至買入完成前，現金約 {pct(ca0 + SELL_TOT):.1f}%；屬乾粉變厚，不會觸發任何上限（現金不設百分比）。<br>
<b>④ 匯率真相</b>：00983D／00719B 為台幣計價但持美元債 → 美元「口徑」下降、實質匯率風險仍在；
真正的匯率風險消除來自摩根轉 T0010（台幣資產）。<br>
<b>⑤ 集中度</b>：保單 B 轉換後 T0010 占 {((MORGAN + next((v for k, v in PB.items() if 'T0010' in k), 0)) / POLICY_B * 100) if POLICY_B else 0:.0f}%，
單一 0050 連結基金；惟 0050 為全市場指數、且證券端同步減碼，整體科技曝險仍降至 {pct(tech1):.1f}%。<br>
<b>⑥ 未執行狀態</b>：本卡為計畫與裁決紀錄，<b>尚未送件、未下單、未改任何部位</b>。
</div></div>""")

h.append(f'<div class="card sub">資料源：snapshot.json（total_assets／penetration／可接受範圍_pct／'
         f'insurance_breakdown.policy_b_funds／usd_exposure_monitor／holdings）｜'
         f'決策 id mem-20261204011617-1419｜產生：build_currency_beta_card.py｜{datetime.datetime.now():%Y-%m-%d %H:%M}</div>')
h.append("</div></body></html>")

out = BASE / f"currency_beta_card_{TODAY}.html"
out.write_text("\n".join(h), encoding="utf-8")
print(f"✅ {out.name}｜{out.stat().st_size:,} bytes")
print(f"   保單轉換 {MORGAN:,.0f}｜賣出 {SELL_TOT:,.0f}｜買入 {BUY_TOT:,.0f}（高息 {HI:,.0f}／短債 {BD:,.0f}）")
print(f"   台股 {pct(tw0):.1f}%→{pct(tw1):.1f}%｜防守 {pct(de0):.1f}%→{pct(de1):.1f}%｜債券 {pct(bd0):.1f}%→{pct(bd1):.1f}%")
print(f"   美元 {usd0:.1f}%→{us1:.1f}%｜科技 {pct(tech0):.1f}%→{pct(tech1):.1f}%｜beta {beta_net/10000:+.0f} 萬｜月配 {div_delta:+,.0f}")
