#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""debt_principal_interest_card.py — 日報「債務本金與利息結構」唯讀小卡

2026-12-23 使用者核准：只做唯讀資訊卡，四個區塊——
  ①每月本金／利息　②年還本率　③總負債變化（近四個月）　④重大到期日
不自動產生還款指令、不改 52.8% 觸發規則、不動資產配置。
與 BB&D 投資套利評估分開呈現（配息現金流 ≠ 投資獲利）。

資料源：snapshot.json（debt_service_split／total_liabilities／
        fund_pledge_maturity／mortgage_cathay_grace）
        ＋ data/monthly_tracker.json（近四個月負債比較基準；缺檔則該列顯示 —）
所有數字現場計算，不寫死。
"""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

BASE = Path(__file__).resolve().parents[2]


def _load(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _fmt(v, signed: bool = False) -> str:
    if v is None:
        return "—"
    return f"{v:+,.0f}" if signed else f"{v:,.0f}"


def _shift_month(ym: str, delta: int) -> str:
    y, m = int(ym[:4]), int(ym[5:7])
    m += delta
    while m <= 0:
        m += 12
        y -= 1
    while m > 12:
        m -= 12
        y += 1
    return f"{y:04d}-{m:02d}"


def _liab_change(snap: dict) -> tuple[float | None, str, str]:
    """近四個月總負債變化：以 monthly_tracker 四個月前的月底值為基準。"""
    cur = snap.get("total_liabilities")
    if not isinstance(cur, (int, float)) or not cur:
        return None, "", ""
    asof = str(snap.get("date") or date.today().isoformat())[:10]
    target = _shift_month(asof[:7], -4)
    mt = _load(BASE / "data" / "monthly_tracker.json")
    months = mt.get("months") or []
    pick = next((m for m in months if str(m.get("month")) == target), None)
    if not pick and months:
        # 找不到恰好 -4 個月時，取最接近且不晚於目標的月份
        cands = [m for m in months if str(m.get("month")) <= target]
        pick = cands[-1] if cands else None
    base_v = (pick or {}).get("liabilities")
    if not isinstance(base_v, (int, float)) or not base_v:
        return None, "", ""
    return (cur - base_v), str((pick or {}).get("as_of") or pick.get("month") or ""), asof


def render(snap: dict | None = None, theme: str = "light") -> str:
    if snap is None:
        snap = _load(BASE / "snapshot.json")
    if not snap:
        return ""

    split = snap.get("debt_service_split") or {}
    total = split.get("合計") or {}
    pay = total.get("月付")
    prin = total.get("本金")
    intr = total.get("利息")
    if not isinstance(pay, (int, float)) or not isinstance(prin, (int, float)):
        return ""  # 沒有結構資料就不顯示，不猜

    share = (prin / pay * 100.0) if pay else None
    liab = snap.get("total_liabilities") or snap.get("liabilities_total")
    annual_prin = prin * 12
    annual_intr = (intr or 0) * 12
    repay_rate = (annual_prin / liab * 100.0) if (liab and liab > 0) else None

    chg, chg_base, chg_asof = _liab_change(snap)

    # 重大到期日：質押續約、國泰寬限到期（期滿月付變化）
    due_pledge = str(snap.get("fund_pledge_maturity") or "")
    grace = snap.get("mortgage_cathay_grace") or {}
    due_grace = str(grace.get("寬限期到期日") or "")
    grace_now = grace.get("寬限期月付")
    grace_after = grace.get("期滿後月付_已確認") or grace.get("期滿後月付_未定")
    grace_delta = ""
    try:
        grace_delta = f"（月付 {grace_now:,.0f} → {grace_after:,.0f}，{grace_after - grace_now:+,.0f}）"
    except Exception:
        pass
    pledge_amt = snap.get("fund_pledge_loan")

    tone = "#b45309"
    rows = []
    rows.append(
        f'<tr><th style="width:30%">每月本金／利息</th>'
        f'<td><b>{_fmt(prin)}</b> ／ <b>{_fmt(intr)}</b>'
        f'　<span style="color:#6b7280">月付合計 {_fmt(pay)}（本金占 {share:.1f}%）</span></td></tr>'
        if share is not None else
        f'<tr><th style="width:30%">每月本金／利息</th><td><b>{_fmt(prin)}</b> ／ <b>{_fmt(intr)}</b></td></tr>'
    )
    rows.append(
        f'<tr><th>年還本率</th><td><b>{repay_rate:.2f}%</b>　'
        f'<span style="color:#6b7280">年還本 {_fmt(annual_prin)}、年付息 {_fmt(annual_intr)}、'
        f'總負債 {_fmt(liab)}</span></td></tr>'
        if repay_rate is not None else
        '<tr><th>年還本率</th><td>—</td></tr>'
    )
    rows.append(
        f'<tr><th>總負債變化（近四個月）</th><td><b style="color:{tone}">{_fmt(chg, signed=True)}</b>　'
        f'<span style="color:#6b7280">{chg_base or "—"} → {chg_asof or "—"}</span></td></tr>'
        if chg is not None else
        '<tr><th>總負債變化（近四個月）</th><td>—（monthly_tracker 缺基準）</td></tr>'
    )
    due_bits = []
    if due_pledge:
        amt = f"（本金 {_fmt(pledge_amt)}，只繳息、無定期還本）" if pledge_amt else ""
        due_bits.append(f"<b>{due_pledge}</b> 質押續約{amt}")
    if due_grace:
        due_bits.append(f"<b>{due_grace}</b> 國泰房貸寬限期結束{grace_delta}")
    rows.append(
        '<tr><th>重大到期日</th><td>' + ("<br>".join(due_bits) if due_bits else "—") + '</td></tr>'
    )

    return f'''<div class="card" style="border-left:6px solid {tone};background:#fffbeb">
<h2>💳 債務本金與利息結構（唯讀）</h2>
<table>
{"".join(rows)}
</table>
<p class="note">配息現金流不等於投資獲利；債務本金是否下降，必須獨立追蹤。<br>
結構來源：debt_service_split（永豐房貸為唯一攤還本息者；國泰寬限期內只付息、基金質押只繳息）。
LTV ≥ 52.8% 還本 300,000 屬風險觸發措施，不是定期還本計畫。本卡唯讀：不產生還款指令、不改任何規則。</p>
</div>'''


if __name__ == "__main__":
    print(render())
