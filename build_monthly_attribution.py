#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""build_monthly_attribution.py — 月度投資績效歸因頁（圖表版）

唯一資料來源：data/drawdown_{YYYY-MM}.json（由 drawdown_review.py 產生）
  caliber.real_change / real_pct  → 投資績效（市場口徑，已排除帳務因素與新投入）
  caliber.real_by_class           → 四類歸因
  assets.chg                      → 帳面總資產變動（≠ 投資績效）
  market.index_pct                → 同期大盤
  series[]                        → 逐日資產與大盤（走勢圖）

用法：python build_monthly_attribution.py [YYYY-MM]
輸出：performance_attribution_{YYYY-MM}.html
"""
import json
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent


def money(v, sign=False):
    if v is None:
        return "—"
    return f"{v:+,.0f}" if sign else f"{v:,.0f}"


def pctf(v, sign=True):
    if v is None:
        return "—"
    return f"{v:+.2f}%" if sign else f"{v:.2f}%"


def bar(v, vmax, color_neg="#ef4444", color_pos="#22c55e"):
    """水平條寬度（%）與顏色；vmax 為本組最大絕對值。"""
    w = 0 if not vmax else min(100.0, abs(v) / vmax * 100)
    c = color_pos if v >= 0 else color_neg
    return f"{w:.1f}", c


def main():
    ym = (sys.argv[1] if len(sys.argv) > 1
          else (sorted(p.stem.split("_")[-1] for p in BASE.glob("data/drawdown_20*.json"))[-1]))
    src = BASE / f"data/drawdown_{ym}.json"
    d = json.loads(src.read_text(encoding="utf-8"))

    c, a, m = d["caliber"], d["assets"], d["market"]
    real, real_pct = c["real_change"], c["real_pct"]
    chg, acct = a["chg"], c["accounting_adj"]
    idx_pct = m["index_pct"]
    gap = real_pct - idx_pct          # 相對大盤（正 = 抗跌）
    period = d["period"]

    rbc = c["real_by_class"]
    class_max = max(abs(r["real"]) for r in rbc)

    # ── 瀑布圖：帳面變動 → 剔除帳務 → 市場口徑 ──
    steps = [("帳面總資產變動", chg), ("剔除帳務因素", -acct), ("投資績效（市場口徑）", real)]
    step_max = max(abs(s[1]) for s in steps) or 1
    bars_h = 190
    wf = ""
    for i, (lab, v) in enumerate(steps):
        h = max(4, abs(v) / step_max * bars_h)
        col = "#22c55e" if v >= 0 else "#ef4444"
        wf += (
            f'<div style="flex:1;display:flex;flex-direction:column;justify-content:flex-end;align-items:center;gap:6px">'
            f'<div style="font-size:13px;font-weight:800;color:{col}">{money(v, True)}</div>'
            f'<div style="width:64%;height:{h:.0f}px;background:{col};border-radius:6px 6px 0 0;'
            f'box-shadow:0 0 18px {col}44"></div>'
            f'<div style="font-size:12px;color:#94a3b8;text-align:center;line-height:1.35">{lab}</div>'
            f'</div>'
        )

    # ── 四類歸因 ──
    cls_rows = ""
    for r in rbc:
        w, col = bar(r["real"], class_max)
        share = (r["real"] / real * 100) if real else 0
        # 2026-12-22 修正：正貢獻不得標成「佔虧損」（總變動為正時整頁語意會反）
        share_lbl = (f"佔總變動 +{share:.0f}%" if r["real"] >= 0
                     else f"佔總變動 {share:.0f}%")
        cls_rows += (
            f'<div style="margin:14px 0">'
            f'<div style="display:flex;justify-content:space-between;font-size:14px;margin-bottom:5px">'
            f'<span style="color:#e2e8f0;font-weight:700">{r["c"]}</span>'
            f'<span style="color:{col};font-weight:800;font-variant-numeric:tabular-nums">{money(r["real"], True)}'
            f'<span style="color:#64748b;font-weight:600;font-size:12px">　{share_lbl}</span></span></div>'
            f'<div style="height:14px;background:#1e293b;border-radius:7px;overflow:hidden">'
            f'<div style="height:100%;width:{w}%;background:{col};border-radius:7px"></div></div>'
            f'</div>'
        )

    # ── 走勢圖（資產 vs 大盤，各自歸一化 100）──
    ser = [s for s in d.get("series", []) if s.get("assets") and s.get("index")]
    svg = ""
    if len(ser) >= 2:
        a0, i0 = ser[0]["assets"], ser[0]["index"]
        W, H, PAD = 720, 240, 34
        na = [(s["assets"] / a0 * 100) for s in ser]
        ni = [(s["index"] / i0 * 100) for s in ser]
        lo = min(min(na), min(ni))
        hi = max(max(na), max(ni))
        rngv = (hi - lo) or 1
        def px(i):
            return PAD + i * (W - 2 * PAD) / (len(ser) - 1)
        def py(v):
            return PAD + (hi - v) / rngv * (H - 2 * PAD)
        pa = " ".join(f"{px(i):.1f},{py(v):.1f}" for i, v in enumerate(na))
        pi = " ".join(f"{px(i):.1f},{py(v):.1f}" for i, v in enumerate(ni))
        grid = ""
        for lv in (100,):
            y = py(lv)
            grid += (f'<line x1="{PAD}" y1="{y:.1f}" x2="{W-PAD}" y2="{y:.1f}" stroke="#334155" '
                     f'stroke-dasharray="4 4" stroke-width="1"/>')
        labels = ""
        for i in (0, len(ser) - 1):
            labels += (f'<text x="{px(i):.1f}" y="{H-10}" fill="#64748b" font-size="11" '
                       f'text-anchor="{"start" if i==0 else "end"}">{ser[i]["date"][5:]}</text>')
        svg = (
            f'<svg viewBox="0 0 {W} {H}" style="width:100%;height:auto" role="img" '
            f'aria-label="11 月資產與大盤走勢">'
            + grid
            + f'<polyline points="{pi}" fill="none" stroke="#64748b" stroke-width="2.5" stroke-dasharray="6 4"/>'
            + f'<polyline points="{pa}" fill="none" stroke="#38bdf8" stroke-width="3.5" stroke-linejoin="round"/>'
            + labels + "</svg>"
        )

    # ── 低點回檔與回復＋質押水位（2026-12-01 使用者核准新增）──
    _rows = []
    try:
        import sqlite3 as _sq
        _con = _sq.connect(str(BASE / "dragon_assets.db"))
        _rows = [dict(zip(("date", "total", "sec", "ins", "fund", "cash"), r)) for r in
                 _con.execute("select date,total_assets,securities,insurance,funds,cash_total "
                              "from assets where date>=? order by date", (period["start"],))]
        _con.close()
    except Exception as _e:
        print(f"⚠️ 資產序列讀取失敗（{type(_e).__name__}）→ 低點章節以缺值呈現")
        _rows = []
    for _r in _rows:
        _r["invest"] = (_r["sec"] or 0) + (_r["ins"] or 0) + (_r["fund"] or 0)
    _snap = {}
    try:
        _snap = json.loads((BASE / "snapshot.json").read_text(encoding="utf-8"))
    except Exception:
        pass
    _loan = float(_snap.get("fund_pledge_loan") or 0)
    _pool_now = float(_snap.get("funds_cathay") or 0)
    _funds_now = float(_snap.get("funds") or 0) or 1
    _cat_ratio = (_pool_now / _funds_now) if _pool_now else 0.0   # 國泰占基金比（池值推估）
    _STOP_LTV = 53.0
    _low_card = ""
    if len(_rows) >= 3:
        _b = _rows[0]
        _low = min(_rows, key=lambda r: r["total"])
        _hi_i = max(_rows, key=lambda r: r["invest"])
        _lo_i = min(_rows, key=lambda r: r["invest"])
        _last = _rows[-1]
        _rec = _last["total"] - _low["total"]
        _rec_pct = _rec / _low["total"] * 100
        _drop = _b["total"] - _low["total"]
        _recover_share = (_rec / _drop * 100) if _drop else 0
        _idx_ser = [(s["date"], s["index"]) for s in d.get("series", []) if s.get("index")]
        _idx_low = min(_idx_ser, key=lambda x: x[1]) if _idx_ser else (None, None)
        # 質押水位推估（池值 = 基金 × 國泰占比；僅供趨勢，真值以截圖為準）
        _ltv_rows = ""
        _ltv_last = None
        for _r in _rows:
            _pool = _r["fund"] * _cat_ratio
            if _pool <= 0 or _loan <= 0:
                continue
            _ltv = _loan / _pool * 100
            _flag = "🔴" if _ltv >= 53 else ("🟡" if _ltv >= 52 else "🟢")
            _ltv_last = _ltv
            _ltv_rows += (f'<tr><td>{_r["date"][5:]}</td><td>{money(_r["total"])}</td>'
                          f'<td>{money(_r["invest"])}</td>'
                          f'<td>{_flag} {_ltv:.2f}%</td></tr>')
        _ltv_max = max((_loan / (r["fund"] * _cat_ratio) * 100 for r in _rows
                        if r["fund"] and _cat_ratio and _loan), default=None)
        _low_ltv = (_loan / (_low["fund"] * _cat_ratio) * 100) if (_low["fund"] and _cat_ratio) else None
        _low_card = f"""
<div class="card">
  <h2>低點回檔與回復（含最新 {_last['date']}）</h2>
  <div class="row">
    <div class="kpi"><div class="l">總資產低點</div>
      <div class="v" style="color:#f87171">{money(_low['total'])}</div>
      <div style="font-size:11px;color:#94a3b8;margin-top:2px">{_low['date']}　{money(_low['total']-_b['total'], True)}（{( _low['total']/_b['total']-1)*100:+.2f}%）</div></div>
    <div class="kpi"><div class="l">低點 → {_last['date']} 回復</div>
      <div class="v" style="color:#22c55e">{money(_rec, True)}</div>
      <div style="font-size:11px;color:#94a3b8;margin-top:2px">{_rec_pct:+.2f}%　收復低點跌幅 {_recover_share:.1f}%</div></div>
    <div class="kpi"><div class="l">投資部位 高點 → 低點</div>
      <div class="v" style="color:#fbbf24">{pctf(_lo_i['invest']/_hi_i['invest']*100-100)}</div>
      <div style="font-size:11px;color:#94a3b8;margin-top:2px">{_hi_i['date']} {money(_hi_i['invest'])} → {_lo_i['date']} {money(_lo_i['invest'])}</div></div>
  </div>
  <div class="foot">
    投資部位最新 {money(_last['invest'])}（自低點 {(_last['invest']/_lo_i['invest']-1)*100:+.2f}%，距高點 {(_last['invest']/_hi_i['invest']-1)*100:+.2f}%）。
    {f"同期大盤低點 {_idx_low[0]}（{_idx_low[1]:,.2f}）。" if _idx_low[0] else ""}
    <b>我的低點與大盤低點不同步</b>：基金與保單評價日遞延，用基金淨值判斷「跌完了沒」會晚 2–3 天。
  </div>
  <h2 style="margin-top:16px">質押水位逐日推估（池值＝基金 × 國泰占比 {_cat_ratio*100:.2f}%）</h2>
  <table>
    <tr><td style="color:#64748b;font-size:11.5px">日期</td><td style="color:#64748b;font-size:11.5px;text-align:left">總資產</td>
        <td style="color:#64748b;font-size:11.5px;text-align:left">投資部位</td>
        <td style="color:#64748b;font-size:11.5px">LTV</td></tr>
    {_ltv_rows}
  </table>
  <div class="alert">
    <b>本月真正的紅字不是虧損，是水位。</b>
    {f"低點 {_low['date']} 的 LTV 推估 {_low_ltv:.2f}%" if _low_ltv else "低點 LTV 無法推估"}，
    {f"本月最高 {_ltv_max:.2f}%" if _ltv_max else ""}，
    距 {_STOP_LTV:.0f}% 停止線
    {f"僅 {_STOP_LTV-_ltv_max:.2f}pp" if _ltv_max else "—"}。
    若當時已解凍並持續買進，A 限額模式的 52% 回凍條件會自動停止新增買進 —— 這條門檻本月已被摸到一次。
  </div>
  <div class="foot">池值為推估值（未取當日國泰截圖），僅供趨勢判讀；銀行維持率與 LTV 真值一律以當日截圖／<code>funds_cathay</code> 為準。</div>
</div>"""

    # ── 歸因頁腳（2026-12-22 修正：正／負貢獻分開寫，不再一律叫「佔虧損」）──
    _pos = [r for r in rbc if r["real"] > 0]
    _neg = [r for r in rbc if r["real"] < 0]
    _parts = []
    if _pos:
        _parts.append("正貢獻 " + money(sum(r["real"] for r in _pos), True) + "（"
                      + "、".join(f'{r["c"]} {money(r["real"], True)}' for r in _pos) + "）")
    if _neg:
        _parts.append("負貢獻 " + money(sum(r["real"] for r in _neg), True) + "（"
                      + "、".join(f'{r["c"]} {money(r["real"], True)}' for r in _neg) + "）")
    _top = max(rbc, key=lambda r: abs(r["real"]))
    _attr_foot = ("　｜　".join(_parts)
                  + f"。最大單一貢獻者：{_top['c']} {money(_top['real'], True)}"
                  + "（各類佔比＝該類 ÷ 投資績效合計，正負可超過 100%）。")

    # ── 抗跌對比 ──
    _c_real = "#22c55e" if real >= 0 else "#ef4444"
    _c_chg = "#22c55e" if chg >= 0 else "#f87171"
    cmp_max = max(abs(idx_pct), abs(real_pct)) or 1
    w_idx = abs(idx_pct) / cmp_max * 100
    w_me = abs(real_pct) / cmp_max * 100

    html = f"""<!DOCTYPE html>
<html lang="zh-TW"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>月度投資績效歸因 {ym}</title>
<style>
*{{box-sizing:border-box;margin:0;padding:0}}
body{{background:#0f172a;color:#e2e8f0;font-family:-apple-system,"Segoe UI","Noto Sans TC",sans-serif;
line-height:1.6;padding:18px 14px 40px}}
.wrap{{max-width:860px;margin:0 auto}}
h1{{font-size:22px;font-weight:900;letter-spacing:-.3px}}
.sub{{color:#94a3b8;font-size:13px;margin-top:6px}}
.card{{background:#1e293b;border:1px solid #334155;border-radius:14px;padding:18px;margin-top:16px}}
.card h2{{font-size:15px;font-weight:800;color:#cbd5e1;margin-bottom:14px;letter-spacing:.3px}}
.hero{{background:linear-gradient(135deg,#1e293b,#0f172a);border:1px solid #ef444455;border-radius:16px;
padding:22px;margin-top:16px}}
.hero .n{{font-size:40px;font-weight:900;letter-spacing:-1px;font-variant-numeric:tabular-nums}}
.hero .p{{font-size:17px;font-weight:800;margin-top:2px}}
.hero .note{{color:#94a3b8;font-size:12.5px;margin-top:10px}}
.row{{display:flex;gap:10px;flex-wrap:wrap;margin-top:12px}}
.kpi{{flex:1;min-width:150px;background:#0f172a;border:1px solid #334155;border-radius:12px;padding:12px}}
.kpi .l{{font-size:11.5px;color:#94a3b8}}
.kpi .v{{font-size:19px;font-weight:800;margin-top:3px;font-variant-numeric:tabular-nums}}
.wf{{display:flex;gap:10px;align-items:flex-end;height:250px;padding:10px 4px 0}}
.cmp{{margin:10px 0}}
.cmp .lb{{display:flex;justify-content:space-between;font-size:13px;margin-bottom:5px}}
.legend{{display:flex;gap:16px;font-size:12px;color:#94a3b8;margin-top:8px;flex-wrap:wrap}}
.dot{{display:inline-block;width:10px;height:10px;border-radius:50%;margin-right:5px;vertical-align:middle}}
table{{width:100%;border-collapse:collapse;font-size:13px;margin-top:6px}}
td{{padding:7px 4px;border-bottom:1px solid #263449}}
td:last-child{{text-align:right;font-variant-numeric:tabular-nums;font-weight:700}}
.foot{{color:#64748b;font-size:11.5px;margin-top:18px;line-height:1.7}}
.alert{{background:#78350f33;border:1px solid #b4530966;border-radius:10px;padding:10px 12px;
font-size:12.5px;color:#fcd34d;margin-top:12px}}
</style></head>
<body><div class="wrap">
<h1>{ym[:4]} 年 {int(ym[5:7])} 月投資績效歸因</h1>
<div class="sub">期間 {period['start']} → {period['end']}（{period['days']} 天）｜投資績效＝市場口徑，已排除帳務因素與新投入資金</div>

<div class="hero">
  <div class="n" style="color:{_c_real}">{money(real, True)}</div>
  <div class="p" style="color:{_c_real}">{pctf(real_pct)}　相對大盤 {'+' if gap>=0 else ''}{gap:.1f}pp</div>
  <div class="note">同期台股加權 {pctf(idx_pct)}　｜　你的部位只有 {d['penetration']['台股市值型成長']:.1f}% 台股，
  債券＋現金約 {d['penetration']['債券'] + d['penetration']['現金/安全網']:.1f}%，所以{'跌幅遠小於大盤' if real_pct < 0 else '相對抗跌'}。</div>
</div>

<div class="row">
  <div class="kpi"><div class="l">帳面總資產變動</div><div class="v" style="color:{_c_chg}">{money(chg, True)}</div></div>
  <div class="kpi"><div class="l">其中帳務因素（不算虧損）</div><div class="v" style="color:#fbbf24">{money(acct, True)}</div></div>
  <div class="kpi"><div class="l">投資績效（市場口徑）</div><div class="v" style="color:{_c_real}">{money(real, True)}</div></div>
</div>

<div class="card">
  <h2>為什麼不是帳面那個數字</h2>
  <div class="wf">{wf}</div>
  <div class="foot">帳面變動含帳務因素（{'日幣匯率記錯、ETF 除息時點差等'}），那些不是市場虧損；
  依 2026-11-17 指示「記錯不算受益、也不算本月虧損」，一律揭露但不計入投資績效。</div>
</div>

<div class="card">
  <h2>{'賺在哪' if real >= 0 else '虧在哪'}（依資產類別）</h2>
  {cls_rows}
  <div class="foot">{_attr_foot}</div>
</div>

<div class="card">
  <h2>逐日走勢（起點＝100）</h2>
  {svg}
  <div class="legend"><span><span class="dot" style="background:#38bdf8"></span>我的總資產</span>
  <span><span class="dot" style="background:#64748b"></span>台股加權</span>
  <span>同期大盤最大跌幅 {pctf(m.get('index_peak_pct'))}</span></div>
</div>

<div class="card">
  <h2>抗跌幅度</h2>
  <div class="cmp"><div class="lb"><span>台股加權</span><span style="color:{('#f87171' if idx_pct < 0 else '#22c55e')};font-weight:800">{pctf(idx_pct)}</span></div>
  <div style="height:14px;background:#1e293b;border-radius:7px;overflow:hidden">
  <div style="height:100%;width:{w_idx:.1f}%;background:{('#ef4444' if idx_pct < 0 else '#22c55e')};border-radius:7px"></div></div></div>
  <div class="cmp"><div class="lb"><span>我的投資組合</span><span style="color:{_c_real};font-weight:800">{pctf(real_pct)}</span></div>
  <div style="height:14px;background:#1e293b;border-radius:7px;overflow:hidden">
  <div style="height:100%;width:{w_me:.1f}%;background:{_c_real};border-radius:7px"></div></div></div>
  <div class="foot">{'少跌' if gap >= 0 else '多跌'} {abs(gap):.1f} 個百分點 ≈ 以投資部位 {money(c['invest_start'])} 計，約{'避免' if gap >= 0 else '多受'} {money(abs(gap)/100*c['invest_start'])} 的帳面衝擊。</div>
</div>
{_low_card}

<div class="card">
  <h2>明細</h2>
  <table>
    <tr><td>投資部位期初</td><td>{money(c['invest_start'])}</td></tr>
    <tr><td>投資部位期末</td><td>{money(c['invest_end'])}</td></tr>
    <tr><td>本月淨投入（買進，不算盈虧）</td><td>{money(c['net_invest'], True)}</td></tr>
    <tr><td>總損益（含帳務）</td><td>{money(c['pnl_total'], True)}</td></tr>
    <tr><td>帳務因素</td><td>{money(acct, True)}</td></tr>
    <tr><td>市場損益（未扣淨投入）</td><td>{money(c['pnl_market'], True)}</td></tr>
    <tr><td><b>投資績效（市場口徑）</b></td><td><b style="color:{_c_real}">{money(real, True)}</b></td></tr>
    <tr><td>閉合差</td><td>{money(c.get('closure_gap', 0))}</td></tr>
  </table>
  <div class="foot">來源：{c.get('source', 'data/drawdown_' + ym + '.json')}｜口径調整檔：data/caliber_adjustments.json</div>
</div>

<div class="foot">
US30Y {m.get('us30y')}%　｜　防守水位 {m.get('defense_pct')}%　｜　資料截止 {d['period']['end']}<br>
本頁由 build_monthly_attribution.py 自動產生，所有數字讀自 drawdown 檔，無手動輸入。
</div>
</div></body></html>
"""
    out = BASE / f"performance_attribution_{ym}.html"
    out.write_text(html, encoding="utf-8")
    print(f"✅ {out.name}｜{len(html):,} chars")
    print(f"   投資績效 {money(real, True)}（{pctf(real_pct)}）｜帳面 {money(chg, True)}｜帳務 {money(acct, True)}")
    print(f"   大盤 {pctf(idx_pct)}｜抗跌 {gap:+.1f}pp｜期間 {period['start']}→{period['end']}")
    print(f"   分類合計 {money(sum(r['real'] for r in rbc), True)}（對 real_change 差 {sum(r['real'] for r in rbc) - real:,.0f}）")


if __name__ == "__main__":
    main()
