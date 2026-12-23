#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""build_insurance_page.py — 保險頁（固定檔名 insurance.html）

使用者 2026-12-22：「把他列入記錄但是我不知道要寄在哪邊不然就先開一個保險的按鈕」
→ 首頁新增「🛡️ 保險」按鈕，內容＝保單清單、保障內容、保費紀錄、缺口與理賠評估。

資料來源（全部讀 snapshot.json，禁寫死）
    insurance_total / insurance_breakdown     投資型保單現值（安聯 A/B、第一金）
    protection_nanshan_0828                   南山 4 張保單評估
    protection_gap_0828                       保障缺口（壽險公會 115-05-27）
    protection_cathay_20261222                國泰新呵護久久（9136379760）明細＋給付試算＋理賠路徑
    protection_shinkong_20261223              新光人壽 新利變型美元終身壽險（2708055000）繳費通知
    insurance_premium_log                     保費紀錄

用法
    python build_insurance_page.py        # 寫入 insurance.html
"""
from __future__ import annotations

import datetime
import html
import json
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
SNAP = BASE / "snapshot.json"
OUT = BASE / "insurance.html"


def _esc(x) -> str:
    return html.escape("" if x is None else str(x), quote=True)


def _n(v) -> str:
    """金額格式化；非數字回原樣。"""
    try:
        return f"{int(round(float(v))):,}"
    except Exception:
        return _esc(v)


def _card(title: str, body: str) -> str:
    return (
        '<div class="card">'
        f'<div class="ct">{title}</div>'
        f"{body}"
        "</div>"
    )


def _usd(v) -> str:
    """美元金額（兩位小數）；非數字回原樣。"""
    try:
        return f"{float(v):,.2f}"
    except Exception:
        return _esc(v)


def _log_amount(r: dict) -> str:
    """保費紀錄金額欄：美元保單顯示 USD，台幣實扣未對帳時標待對帳。"""
    if r.get("currency") == "USD" or r.get("amount_usd") is not None:
        out = f'USD {_usd(r.get("amount_usd"))}'
        if r.get("amount") is not None:
            out += f'<div class="note">台幣 {_n(r.get("amount"))}</div>'
        else:
            out += '<div class="note">台幣實扣待對帳</div>'
        return out
    return _n(r.get("amount", 0))


def _kv_table(rows: list[tuple]) -> str:
    if not rows:
        return ""
    out = ['<table class="kv">']
    for k, v in rows:
        out.append(f'<tr><th>{_esc(k)}</th><td>{v}</td></tr>')
    out.append("</table>")
    return "".join(out)


def build() -> str:
    snap = json.loads(SNAP.read_text(encoding="utf-8"))
    gen = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    parts: list[str] = []

    # ── A. 投資型保單（計入總資產） ──────────────────────────────────────────
    br = snap.get("insurance_breakdown") or {}
    rows = []
    for label, key in (("安聯人壽 保單 A（QL18610694）", "policy_a_total"),
                       ("安聯人壽 保單 B（QL18488224）", "policy_b_total")):
        if key in br:
            rows.append((label, _n(br[key])))
    if "firstjin_current_value" in snap:
        rows.append(("第一金人壽（FJ33 摩根多重收益）", _n(snap["firstjin_current_value"])))
    rows.append(("合計（計入總資產）", f'<b>{_n(snap.get("insurance_total", 0))}</b>'))
    parts.append(_card(
        "💼 投資型保單（計入總資產）",
        _kv_table(rows)
        + f'<div class="note">更新時間：{_esc(snap.get("last_insurance_update", "—"))}'
        f'｜總資產中「保險」桶＝{_n(snap.get("insurance_total", 0))}</div>',
    ))

    # ── B. 保障型保單（不計入總資產） ────────────────────────────────────────
    ns = snap.get("protection_nanshan_0828") or {}
    ns_rows = []
    for item in ns.get("保單", []):
        if isinstance(item, dict):
            for k, v in item.items():
                ns_rows.append((k, _esc(v)))
        else:
            ns_rows.append(("", _esc(item)))
    ns_html = ""
    if ns_rows:
        ns_html += _kv_table(ns_rows)
        for k in ("權限", "已具備", "仍缺", "狀態"):
            if ns.get(k):
                ns_html += f'<div class="note"><b>{_esc(k)}</b>：{_esc(ns[k])}</div>'

    cx = snap.get("protection_cathay_20261222") or {}
    cx_rows = [
        ("保單號碼", _esc(cx.get("保單號碼", "—"))),
        ("險別", _esc(cx.get("險別", "—"))),
        ("被保險人", _esc(cx.get("被保險人", "—"))),
        ("繳費年期", _esc(cx.get("繳費年期", "—"))),
        ("年繳保費", _n(cx.get("年繳保費", 0)) + " 元"),
        ("繳費進度", f'{_esc(cx.get("本次應繳次數", "—"))}｜剩 {_esc(cx.get("剩餘次數", "—"))} 次'
                    f'｜預估繳完 {_esc(cx.get("預估繳完年度", "—"))}'),
        ("保額", f'{_n(cx.get("保額_待確認", 0))} 元 '
                f'<span class="warn">（由年繳保費反推，待保單／App 確認）</span>'),
        ("預定利率", _esc(cx.get("預定利率_pct", "—")) + "%"),
        ("保單借款", _n(cx.get("保單借款", 0)) + " 元"),
        ("計入總資產", "否（非投資型，無解約金現值）" if not cx.get("計入總資產") else "是"),
    ]
    cx_html = _kv_table(cx_rows)

    # 給付試算（1-11 級）
    ben = cx.get("給付試算") or {}
    lv = ben.get("失能保險金_一次") or []
    if lv:
        t = ['<table class="lv"><thead><tr><th>等級</th><th>比例</th>'
             '<th>失能一次金</th><th>年生活補助</th></tr></thead><tbody>']
        for r in lv:
            t.append(
                f'<tr><td>{_esc(r.get("等級"))}</td><td>{_esc(r.get("比例"))}</td>'
                f'<td>{_n(r.get("失能一次金", 0))}</td>'
                f'<td>{_n(r["年生活補助"]) if r.get("年生活補助") else "—"}</td></tr>'
            )
        t.append("</tbody></table>")
        cx_html += ('<div class="sub">給付試算（' + _esc(ben.get("前提", "")) + "）</div>"
                    + "".join(t)
                    + f'<div class="note">失能生活補助：每年 {_n(ben.get("失能生活補助_每年_1至6級", 0))} 元'
                      f'（限 1-6 級，最多 {_esc(ben.get("失能生活補助_上限次數", "—"))} 次，'
                      f'累計上限 {_n(ben.get("失能生活補助_累計上限", 0))}）<br>'
                      f'身故／99 歲祝壽金：{_n(ben.get("身故保險金_或_99歲祝壽金", 0))} 元'
                      f'（年繳應繳保險費總額 × 1.06）<br>'
                      f'保險費豁免：{_esc(ben.get("保險費豁免", "—"))}</div>')

    for k in ("認定要點", "健康狀況自述_20261222", "既往症理賠風險", "健康對保單評價", "用途評估"):
        v = cx.get(k)
        if not v:
            continue
        if isinstance(v, dict):
            inner = "".join(
                f'<tr><th>{_esc(kk)}</th><td>{_esc(vv) if not isinstance(vv, list) else "、".join(_esc(x) for x in vv)}</td></tr>'
                for kk, vv in v.items()
            )
            cx_html += f'<div class="sub">{_esc(k)}</div><table class="kv">{inner}</table>'
        else:
            cx_html += f'<div class="note"><b>{_esc(k)}</b>：{_esc(v)}</div>'

    paths = cx.get("理賠路徑評估_20261222") or []
    if paths:
        t = ['<table class="lv"><thead><tr><th>#</th><th>情境</th><th>可能等級／金額</th>'
             '<th>評估</th></tr></thead><tbody>']
        for r in paths:
            t.append(
                f'<tr><td>{_esc(r.get("排序"))}</td><td>{_esc(r.get("情境"))}</td>'
                f'<td>{_esc(r.get("可能等級"))}</td><td>{_esc(r.get("評估"))}</td></tr>'
            )
        t.append("</tbody></table>")
        cx_html += '<div class="sub">理賠路徑評估（2026-12-22 依體況）</div>' + "".join(t)

    parts.append(_card("🛡️ 保障型保單 — 國泰人壽 新呵護久久（失能／照護終身險）", cx_html))

    sk = snap.get("protection_shinkong_20261223") or {}
    if sk:
        sk_rows = [
            ("保單號碼", f'<code>{_esc(sk.get("保單號碼", "—"))}</code>'),
            ("險別", _esc(sk.get("險別", "—"))),
            ("要保人／被保險人", f'{_esc(sk.get("要保人", "—"))}／{_esc(sk.get("被保險人", "—"))}'),
            ("生效日", _esc(sk.get("生效日", "—"))),
            ("繳費年期", _esc(sk.get("繳費年期", "—"))),
            ("繳費方式", _esc(sk.get("繳費方式", "—"))),
            ("每期原始保費", f'USD {_usd(sk.get("每期原始保費_usd"))}'),
            ("本期應繳", f'<b>USD {_usd(sk.get("本期保費_usd"))}</b>'
                        + (f'<div class="note">{_esc(sk.get("年繳折扣"))}</div>' if sk.get("年繳折扣") else "")),
            ("前期未繳／溢繳", f'USD {_usd(sk.get("前期未繳_usd", 0))}／USD {_usd(sk.get("前期溢繳_usd", 0))}'),
            ("應繳日／扣款日", f'{_esc(sk.get("應繳日", "—"))}／{_esc(sk.get("扣款日", "—"))}'),
            ("寬限期間截止", f'<span class="warn">{_esc(sk.get("寬限期間截止", "—"))}</span>'),
            ("扣款帳戶", _esc(sk.get("扣款帳戶", "—"))),
            ("保單借款本息", f'USD {_usd(sk.get("保單借款本息_usd", 0))}'),
            ("計入總資產", "否（非投資型）" if not sk.get("計入總資產") else "是"),
        ]
        sk_html = _kv_table(sk_rows)
        for k in ("險種歸類_待確認", "說明"):
            if sk.get(k):
                sk_html += f'<div class="note"><b>{_esc(k.replace("_", " "))}</b>：{_esc(sk[k])}</div>'
        if sk.get("待確認"):
            sk_html += '<div class="note"><b>待確認</b>：<ul>' + "".join(
                f"<li>{_esc(x)}</li>" for x in sk["待確認"]) + "</ul></div>"
        parts.append(_card("🛡️ 保障型保單 — 新光人壽 新利變型美元終身壽險（美元保單）", sk_html))
    if ns_html:
        parts.append(_card("🛡️ 保障型保單 — 南山人壽 4 張（8/28 評估）", ns_html))

    # ── C. 保費紀錄 ─────────────────────────────────────────────────────────
    log = snap.get("insurance_premium_log") or []
    if log:
        t = ['<table class="lv"><thead><tr><th>日期</th><th>公司</th><th>保單</th>'
             '<th>項目</th><th>金額</th><th>扣款</th></tr></thead><tbody>']
        for r in log:
            t.append(
                f'<tr><td>{_esc(r.get("date"))}</td><td>{_esc(r.get("company"))}</td>'
                f'<td><code>{_esc(r.get("policy"))}</code></td><td>{_esc(r.get("item"))}'
                + (f'<div class="note">{_esc(r.get("note"))}</div>' if r.get("note") else "")
                + f'</td><td>{_log_amount(r)}</td><td>{_esc(r.get("account", "—"))}</td></tr>'
            )
        t.append("</tbody></table>")
        total = sum(float(r.get("amount") or 0) for r in log)
        usd_n = sum(1 for r in log if r.get("currency") == "USD" or r.get("amount_usd") is not None)
        parts.append(_card(
            "💰 保費紀錄（insurance_premium_log）",
            "".join(t) + f'<div class="note">目前記錄 {len(log)} 筆、台幣合計 {_n(total)} 元'
                          + (f'（另有 USD 計價 {usd_n} 筆未換算，不列入台幣合計）' if usd_n else "")
                          + "（清單只收有截圖／Moneybook 對帳的項目，非全部保費）</div>",
        ))
    else:
        parts.append(_card("💰 保費紀錄", '<div class="warn">資料缺漏：insurance_premium_log 為空</div>'))

    # ── D. 保障缺口 ─────────────────────────────────────────────────────────
    gap = snap.get("protection_gap_0828") or {}
    if gap:
        body = ""
        if gap.get("來源"):
            body += f'<div class="note">來源：{_esc(gap["來源"])}</div>'
        if gap.get("本人缺口"):
            body += '<div class="sub">本人缺口</div><ul>' + "".join(
                f"<li>{_esc(x)}</li>" for x in gap["本人缺口"]) + "</ul>"
        if gap.get("優先補足順序"):
            body += '<div class="note"><b>優先補足順序</b>：' + "、".join(
                _esc(x) for x in gap["優先補足順序"]) + "</div>"
        if gap.get("狀態"):
            body += f'<div class="note">{_esc(gap["狀態"])}</div>'
        parts.append(_card("🧩 保障缺口（壽險公會通報查詢）", body))

    style = """
  body{margin:0;background:#0f172a;color:#f1f5f9;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,"Noto Sans TC",sans-serif}
  .wrap{max-width:980px;margin:0 auto;padding:16px 14px 40px}
  .card{background:rgba(15,23,42,.75);border:1px solid #334155;border-radius:12px;padding:14px;margin-bottom:12px}
  .ct{font-weight:800;font-size:15px;color:#e2e8f0;margin-bottom:8px}
  .sub{font-weight:700;font-size:12px;color:#7dd3fc;margin:12px 0 6px}
  table{width:100%;border-collapse:collapse;font-size:12.5px}
  table.kv th{text-align:left;vertical-align:top;color:#94a3b8;font-weight:600;width:96px;padding:4px 8px 4px 0}
  table.kv td{padding:4px 0;color:#e2e8f0}
  table.lv th{text-align:left;color:#94a3b8;font-weight:600;padding:5px 6px;border-bottom:1px solid #334155;font-size:11.5px}
  table.lv td{padding:5px 6px;border-bottom:1px solid #1e293b;vertical-align:top;color:#e2e8f0}
  .note{font-size:11.5px;color:#94a3b8;margin-top:6px;line-height:1.6}
  .warn{color:#fbbf24;font-size:11px}
  ul{margin:4px 0 4px 18px;padding:0;font-size:12.5px;color:#cbd5e1;line-height:1.7}
  code{color:#7dd3fc;font-size:11.5px}
"""

    return f"""<!DOCTYPE html>
<html lang="zh-Hant">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>龍九控股｜保險</title>
<style>{style}</style>
</head>
<body>
<div class="wrap">
  <div style="display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;margin-bottom:6px">
    <div style="font-size:20px;font-weight:800">🛡️ 保險</div>
    <a href="index.html" style="font-size:12px;color:#38bdf8;text-decoration:none">← 回儀表板</a>
  </div>
  <div style="font-size:12px;color:#94a3b8;margin-bottom:14px">保單清單・保障內容・保費紀錄・缺口與理賠評估（資料源：snapshot.json）</div>
{chr(10).join(parts)}
  <div style="margin-top:14px;font-size:11px;color:#475569;line-height:1.6">
    📌 本頁由 <code>build_insurance_page.py</code> 產生，請勿手改；數字全部讀 snapshot.json。<br>
    📌 舊保單截圖／通知單目前無上傳通道，資料以文字登錄於 snapshot（protection_* / insurance_premium_log）為準。<br>
    產生時間：{gen}
  </div>
</div>
</body>
</html>
"""


def main() -> int:
    if not SNAP.exists():
        print("❌ 找不到 snapshot.json")
        return 1
    OUT.write_text(build(), encoding="utf-8")
    print(f"✅ 已產生 {OUT.name}（{OUT.stat().st_size:,} bytes）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
