#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""fx_sensitivity_card.py — 匯率敏感度卡（日報用；2026-12-22 使用者核准）

目的：使用者美元計價資產多（匯率曝險 63%），需要「匯率變動 → 資產影響」固定可見。

資料源（全部讀 snapshot，不硬編金額）：
  snapshot.usd_fx_monitor                : usd_twd、usd_exposure_twd
  snapshot.usd_exposure_monitor.current  : 金額明細（美股桶／美元計價基金／保單美元債券）、
                                           已避險、匯率曝險合計、合計、分母_總資產
  snapshot.risk_cushion_plan.匯率條款     : USD_TWD門檻（33.5 分批換回）
  snapshot.working_surplus               : 月盈餘（換算「等於幾個月盈餘」）
歷史情境百分比：usd_fx_monitor.HIST_2025_*（2025/4-6 實證），乘上現有曝險動態計算。

用法：
  from fx_sensitivity_card import build
  html += build(snapshot_dict)
"""
from __future__ import annotations

from usd_fx_monitor import HIST_2025_SPIKE_PCT, HIST_2025_TWO_DAY_PCT


def _pct_sign(v: float) -> str:
    return f"{v:+.0f}%"


def build(snap: dict) -> str:
    """回傳 HTML 卡片；缺真值時回空字串（不顯示假數字）。"""
    fx = snap.get("usd_fx_monitor") or {}
    cur = (snap.get("usd_exposure_monitor") or {}).get("current") or {}
    ex = float(fx.get("usd_exposure_twd") or 0)      # 匯率曝險（已扣已避險）
    v = float(fx.get("usd_twd") or 0)
    if ex <= 0 or v <= 0:
        return ""

    amt = cur.get("金額明細") or {}
    den = float(amt.get("分母_總資產") or snap.get("total_assets") or 0)
    ex_pct = (ex / den * 100.0) if den else 0.0
    parts = [
        ("美股桶", float(amt.get("美股桶") or 0)),
        ("美元計價基金", float(amt.get("美元計價基金") or 0)),
        ("保單美元債券", float(amt.get("保單美元債券") or 0)),
    ]
    gross_pct = float(cur.get("合計") or 0)
    hedged_pct = float(cur.get("已避險") or 0)
    _parts_sum = sum(a for _, a in parts)
    # 已避險 = 計入合計的部位裡被對沖掉的部分（= 明細合計 − 匯率曝險），避免百分比四捨五入造成不一致
    hedged_twd = (_parts_sum - ex) if _parts_sum > ex else (den * hedged_pct / 100.0 if den else 0.0)

    surplus = float(snap.get("working_surplus") or 0)
    per_1pct = ex * 0.01
    per_01 = ex * 0.1 / v

    # 部位列
    part_rows = "".join(
        "<tr>"
        f"<td style='text-align:left;padding:4px 6px'>{name}</td>"
        f"<td style='text-align:right;padding:4px 6px'>{a:,.0f}</td>"
        f"<td style='text-align:right;padding:4px 6px'>±1% → {a*0.01:,.0f}</td>"
        "</tr>"
        for name, a in parts if a > 0
    )
    if hedged_twd > 0:
        part_rows += (
            "<tr><td style='text-align:left;padding:4px 6px'>其中已避險（JPM 對沖／M&amp;G 美元避險，已含於上列）</td>"
            f"<td style='text-align:right;padding:4px 6px'>{hedged_twd:,.0f}</td>"
            "<td style='text-align:right;padding:4px 6px'>0（不對匯率敏感）</td></tr>"
        )

    # 敏感度階梯
    ladder = "".join(
        f"<tr><td style='padding:4px 6px'>{_pct_sign(-p)}（台幣升值）</td>"
        f"<td style='text-align:right;padding:4px 6px'>-{ex*p/100:,.0f}</td>"
        f"<td style='padding:4px 6px'>{_pct_sign(p)}（台幣貶值）</td>"
        f"<td style='text-align:right;padding:4px 6px'>+{ex*p/100:,.0f}</td></tr>"
        for p in (1, 2, 5, 10)
    )

    # 門檻距離（強端 31.0／弱端 33.0 取 usd_fx_monitor.門檻；33.5 取保險絲條款）
    th = fx.get("門檻") or {}
    strong = float(th.get("強端_usd_twd") or 31.0)
    weak = float(th.get("弱端_usd_twd") or 33.0)
    plan_back = float(((snap.get("risk_cushion_plan") or {}).get("匯率條款") or {}).get("USD_TWD門檻") or 33.5)
    marks = [
        (strong, "強端 升破 → 停止美元再投入／配息走台幣"),
        (weak, "弱端 貶破 → 不在弱端加碼美元"),
        (plan_back, "保險絲 → 分批把美元換回台幣"),
    ]
    mark_rows = "".join(
        f"<tr><td style='padding:4px 6px'>{lv:.1f}</td>"
        f"<td style='padding:4px 6px'>{note}</td>"
        f"<td style='text-align:right;padding:4px 6px'>{(lv/v-1)*100:+.1f}%</td>"
        f"<td style='text-align:right;padding:4px 6px'>{ex*(lv/v-1):+,.0f}</td></tr>"
        for lv, note in marks
    )

    hist_rows = (
        f"<li style='margin:2px 0'>2025/4/2→6/26 台幣升值 {HIST_2025_SPIKE_PCT:.1f}% → "
        f"<strong>{-ex*HIST_2025_SPIKE_PCT/100:,.0f}</strong></li>"
        f"<li style='margin:2px 0'>2025/5/4–5/5 兩天 {HIST_2025_TWO_DAY_PCT:.1f}% → "
        f"<strong>{-ex*HIST_2025_TWO_DAY_PCT/100:,.0f}</strong></li>"
    )

    pay = ""
    if surplus > 0:
        pay = (f"｜升值 1% ≈ {per_1pct/surplus:.1f} 個月盈餘（{surplus:,.0f}）")

    return (
        "<div class='callout callout-info' style='margin-top:12px'>"
        f"<h3>💱 匯率敏感度（USD/TWD {v:.3f}｜匯率曝險 {ex_pct:.1f}%）</h3>"
        "<div style='font-size:12.5px;line-height:1.75'>"
        f"<strong>① 帳面影響：</strong>匯率曝險 {ex:,.0f}（{ex_pct:.1f}%）"
        f"｜美元計價合計 {gross_pct:.1f}%（已避險 {hedged_pct:.1f}% 不計）<br/>"
        f"<strong>② 每 1% / 每 0.1 元：</strong>±1% = {per_1pct:,.0f}｜每 0.1 元 ≈ {per_01:,.0f}{pay}<br/>"
        "<strong>③ 部位拆分：</strong>"
        "<table class='mobile-bordered' style='width:100%;border-collapse:collapse;font-size:12px;margin-top:4px'>"
        f"{part_rows}</table>"
        "<strong>④ 敏感度階梯：</strong>"
        "<table class='mobile-bordered' style='width:100%;border-collapse:collapse;font-size:12px;margin-top:4px'>"
        f"{ladder}</table>"
        "<strong>⑤ 門檻距離（現價 → 到價% → 帳面影響）：</strong>"
        "<table class='mobile-bordered' style='width:100%;border-collapse:collapse;font-size:12px;margin-top:4px'>"
        f"{mark_rows}</table>"
        "<strong>⑥ 歷史情境（同曝險試算）：</strong>"
        f"<ul style='margin:4px 0 0 18px;padding:0'>{hist_rows}</ul>"
        "<div style='color:#666;margin-top:4px'>註：帳面 mark-to-market；負債全為台幣（不隨匯率變動）→ 升值縮資產、貶值增資產（單向曝險）。"
        "advisory 只顯示；換匯與衍生品避險未授權。</div>"
        "</div></div>"
    )


if __name__ == "__main__":
    import json
    import sys
    from pathlib import Path
    p = Path(__file__).resolve().parent / "snapshot.json"
    print(build(json.loads(p.read_text(encoding="utf-8"))))
