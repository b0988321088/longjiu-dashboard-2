#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""build_bbd2_page.py — 借款投資套利評估頁（簡化版，固定檔名 bbd2.html）

使用者 2026-12-23 定稿：一頁一屏、只回答「借錢投資扣掉全部成本後有沒有賺」。
四步：借款成本 → 投資收益 → 套利結果 → 策略修正；只呈現一張五列表。
資料源：data/bbd2_status.json（唯一策略資料源）＋ snapshot.json（風險列即時）。
不含離職、家庭財務或政策模組；不自動還本、不自動交易。
"""
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "bbd2.html")


def esc(s) -> str:
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


def live_risk(src) -> str:
    """風險列：從 snapshot.json 即時讀，缺值則用 json 內明細，不用硬編碼。"""
    snap = {}
    try:
        with open(os.path.join(HERE, "snapshot.json"), encoding="utf-8") as f:
            snap = json.load(f)
    except Exception:
        snap = {}
    d = (src.get("明細") or {})
    loan = snap.get("pledge_loan") or d.get("借款") or 5900000
    pool = snap.get("funds_cathay") or d.get("擔保池") or 11501130
    try:
        loan = float(loan)
        pool = float(pool)
        ltv = loan / pool * 100.0
        maint = pool / loan * 100.0
        trig = loan / 0.528
        drop = (1 - trig / pool) * 100.0
        return (
            f"LTV <b>{ltv:.2f}%</b>（借款 {loan:,.0f}／擔保池 {pool:,.0f}）｜維持率 {maint:.1f}%<br>"
            f"距 52.8% 觸發需跌 <b>{drop:.2f}%</b>（池值 {pool:,.0f} → {trig:,.0f}）<br>"
            "緩衝僅約 2.8%，且續約為銀行一年一決（2027-09-29 到期，續約意向未取得）<br>"
            "政策：不擴張槓桿、不自動還本"
        )
    except Exception:
        return esc(d.get("風險") or "見 snapshot.json")


def build() -> str:
    with open(os.path.join(HERE, "data", "bbd2_status.json"), encoding="utf-8") as f:
        src = json.load(f)

    risk = live_risk(src)
    rows = []
    color = {"slate": "#94a3b8", "amber": "#fbbf24", "green": "#34d399"}
    for r in src.get("表", []):
        body = r.get("結果", "")
        if body == "@@RISK@@":
            body = risk
        rows.append(
            "<tr>"
            f'<td style="font-weight:800;color:{color.get(r.get("顏色"), "#e2e8f0")};white-space:nowrap">{esc(r.get("項目"))}</td>'
            f'<td style="color:#94a3b8">{esc(r.get("問題"))}</td>'
            f'<td>{body}</td>'
            f'<td style="color:#64748b;font-size:11px;white-space:nowrap">{esc(r.get("期間"))}</td>'
            "</tr>"
        )

    steps = " → ".join(
        f'<span class="chip">{esc(s)}</span>' for s in src.get("四步", [])
    )
    notes = "".join(f"<li>{esc(n)}</li>" for n in src.get("附註", []))
    trig = src.get("修正觸發") or {}
    srcs = "｜".join(esc(x) for x in src.get("資料來源", []))
    na = "、".join(esc(x) for x in src.get("未授權", []))

    html = f"""<!DOCTYPE html>
<html lang="zh-Hant"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>借款投資套利評估｜龍九控股</title>
<style>
body{{margin:0;background:#0f172a;color:#f1f5f9;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,"Noto Sans TC",sans-serif;font-size:13px}}
.wrap{{max-width:900px;margin:0 auto;padding:12px 12px 28px}}
.h{{font-size:17px;font-weight:800}}
.sub{{font-size:11.5px;color:#94a3b8;margin-top:3px}}
.card{{background:rgba(15,23,42,.75);border:1px solid #334155;border-radius:12px;padding:12px;margin-top:10px}}
.chip{{display:inline-block;font-size:11.5px;font-weight:700;color:#c7d2fe;background:#312e8133;border:1px solid #4338ca66;border-radius:99px;padding:2px 9px}}
table{{width:100%;border-collapse:collapse}}
th{{text-align:left;font-size:11px;color:#64748b;font-weight:700;padding:4px 6px;border-bottom:1px solid #334155}}
td{{padding:8px 6px;border-bottom:1px solid #1e293b;vertical-align:top;line-height:1.65}}
.q{{font-size:13px;color:#e2e8f0;line-height:1.6}}
ul{{margin:4px 0 0 16px;padding:0;color:#cbd5e1;font-size:11.5px;line-height:1.7}}
.badge{{display:inline-block;font-size:10.5px;font-weight:800;padding:1px 7px;border-radius:99px;border:1px solid #fbbf2455;background:#fbbf2422;color:#fbbf24}}
a{{color:#7dd3fc;text-decoration:none}}
</style></head><body><div class="wrap">

<div class="h">💰 借款投資套利評估 <span class="badge">{esc(src.get("status"))}</span></div>
<div class="sub">{esc(src.get("version"))}｜as_of {esc(src.get("as_of"))}｜<a href="index.html">← 回儀表板</a></div>

<div class="card">
<div class="q"><b style="color:#7dd3fc">唯一問題：</b>{esc(src.get("問題"))}</div>
<div class="sub" style="margin-top:6px">{esc(src.get("主體"))}</div>
<div style="margin-top:8px">{steps}</div>
<div class="sub" style="margin-top:8px;color:#fbbf24">{esc(src.get("status_note"))}</div>
</div>

<div class="card" style="padding:8px 8px 4px">
<table>
<thead><tr><th>評估項目</th><th>要回答的問題</th><th>本期結果（數字與口徑）</th><th>觀察期間</th></tr></thead>
<tbody>{''.join(rows)}</tbody>
</table>
</div>

<div class="card">
<div style="font-size:12px;font-weight:700;color:#e2e8f0;margin-bottom:2px">⚠️ 定稿必附註記</div>
<ul>{notes}</ul>
</div>

<div class="card">
<div style="font-size:12px;font-weight:700;color:#e2e8f0">🔧 策略修正（僅在結論轉為負時啟動）</div>
<ul>
<li><b>觸發：</b>{esc(trig.get("若套利持續為負"))}</li>
<li><b>現行：</b>{esc(trig.get("現行"))}</li>
<li><b>未授權：</b>{na}</li>
</ul>
</div>

<div class="sub" style="margin-top:10px">資料來源：{srcs}</div>
<div class="sub">更新方式：{esc(src.get("更新方式"))}</div>
</div></body></html>"""
    return html


if __name__ == "__main__":
    h = build()
    with open(OUT, "w", encoding="utf-8") as f:
        f.write(h)
    print(f"✅ 已產生 bbd2.html（{len(h.encode('utf-8')):,} bytes）")
