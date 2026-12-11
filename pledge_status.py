# -*- coding: utf-8 -*-
"""質押狀態文字唯一來源（動態，2026-09-13 建立）

背景：質押敘述句原本被「貼死」在各生成腳本裡（build_*／run_daily／institutional_flow），
使用者裁示改了 snapshot 之後，報表文字不會跟著動 → 每個腳本各寫一份、各自過期。

鐵則：任何腳本要輸出質押敘述，一律呼叫 pledge_status_line() / pledge_facts()，
不得再自行寫死文字或金額。資料源（皆為 snapshot 真值）：
  - cathay_pledge_0911   擔保池／額度／成數／利率／撥款狀態／撥款預估日
  - policy_pledge_loan + liabilities_build_up.券商質押  清償目標與其利率
  - ruling_20260912      用途裁示（優先清償高息負債；2026-09-29 實撥 590萬@2.65% 入帳）
  - 標案押標金_1010      押標金狀態（2026-10-12 取消；原寫死句已移除）
"""
from __future__ import annotations

import json
from pathlib import Path

BASE = Path(__file__).resolve().parent


def load_snapshot() -> dict:
    return json.loads((BASE / "snapshot.json").read_text(encoding="utf-8"))


def _is_paid(p: dict) -> bool:
    """「是否已撥款」：優先吃 snapshot 明示布林；沒有布林時才退回文字判斷。
    （2026-09-21 實踩：純文字判斷下，撥款欄改成「預計 9/29」就讓判斷回 True → 全系統誤報已撥款。）"""
    flag = p.get("已撥款")
    if isinstance(flag, bool):
        return flag
    txt = str(p.get("撥款") or "")
    return bool(txt) and ("未撥款" not in txt) and ("預計" not in txt)


def _wan(v: float) -> str:
    if v is None:
        return "—"
    return f"{v / 10000:,.0f}萬"


def _bid_clause(s: dict) -> str:
    """押標金狀態句（單一真值：snapshot.標案押標金_1010）。

    2026-10-12：240 萬押標金經使用者裁決取消。原句「10月標案押標金不預留，9月底評估」是寫死在本檔的，
    取消後不會跟著動（違反本檔鐵則）→ 改由 snapshot 狀態欄組出；狀態欄缺漏時明確示警，不假裝正常。
    """
    st = str((s.get("標案押標金_1010") or {}).get("狀態") or "").strip()
    return f"10 月標案押標金：{st}" if st else "10 月標案押標金狀態未設定（snapshot 缺 標案押標金_1010.狀態）"


def pledge_facts(snap: dict | None = None) -> dict:
    """把質押相關真值集中算出，回傳 dict（不做任何寫死）。"""
    s = snap or load_snapshot()
    p = s.get("cathay_pledge_0911", {}) or {}
    pool = p.get("額度_本金") or 0
    amt = p.get("可貸金額") or 0
    rate_pct = p.get("利率") or "—"
    try:
        rate = float(str(rate_pct).replace("%", "")) / 100.0
    except ValueError:
        rate = 0.0

    lb = s.get("liabilities_build_up", {}) or {}
    target = (s.get("policy_pledge_loan") or 0) + (lb.get("券商質押") or 0)
    r_policy = s.get("policy_pledge_rate") or 0
    r_broker = lb.get("券商質押利率") or 0
    # 被清償負債的加權月息 vs 質押新增月息
    old_month = ((s.get("policy_pledge_loan") or 0) * r_policy
                 + (lb.get("券商質押") or 0) * r_broker) / 12
    new_month = amt * rate / 12
    net_save_month = old_month - new_month

    return {
        "池本金": pool,
        "池本金萬": _wan(pool),
        "成數": p.get("成數_數值") or (amt / pool if pool else 0),
        "成數文字": f"{(p.get('成數_數值') or (amt / pool if pool else 0)) * 10:g}成",  # 2026-10-01：:g 去尾零（原 .1f 產生「5.0成」浮點尾巴，gate 判 FAIL）
        "可貸": amt,
        "可貸萬": _wan(amt),
        "利率": rate,
        "利率文字": f"{rate_pct}" if isinstance(rate_pct, str) else f"{rate * 100:.2f}%",
        "對保": p.get("對保") or "",
        "對保摘要": p.get("對保摘要") or "",
        "撥款": p.get("撥款") or "",
        "撥款預估日": p.get("撥款預估日") or "",
        "已撥款": _is_paid(p),
        "用途": p.get("用途") or "",
        "清償目標": target,
        "清償目標萬": _wan(target),
        "保單借貸": s.get("policy_pledge_loan") or 0,
        "保單利率": r_policy,
        "券商質押": lb.get("券商質押") or 0,
        "券商利率": r_broker,
        # 2026-09-29：國泰基金質押 590萬@2.65%（撥款入帳）→ 現況質押總額須含此筆
        "基金質押": s.get("fund_pledge_loan") or 0,
        "基金質押利率": lb.get("基金質押利率") or s.get("fund_pledge_rate") or 0.0265,
        "現況質押總額": target + (s.get("fund_pledge_loan") or 0),
        "月息_舊": old_month,
        "月息_新": new_month,
        "月省息": net_save_month,
        "LTV": p.get("LTV") or "",
        "裁示日": "2026-09-12",
        # 2026-10-12：押標金狀態改由 snapshot 驅動（原為寫死的「10月標案押標金不預留，9月底評估」，
        # 該句在 10/12 取消後已成過期敘述；本檔自述「質押文字唯一來源、不得寫死會過期的描述」）。
        "押標金": _bid_clause(s),
    }


def _maint_ltv_suffix() -> str:
    """維持率＋LTV 兩個數字並列（2026-11-25 使用者要求：120% 才追繳，兩個數據都要看到）。

    來源：pledge_maintenance_state.json（每日監控寫入）＋ thresholds.ltv分級_pct 追繳線。
    讀不到就回空字串（不得用推算值假裝真值）。
    """
    try:
        _st = json.loads((BASE / "pledge_maintenance_state.json").read_text(encoding="utf-8"))
        _ltv = _st.get("last_ltv_pct")
        if not isinstance(_ltv, (int, float)) or _ltv <= 0:
            return ""
        _maint = 100.0 / (_ltv / 100.0)
        _call = 120.0
        try:
            _th = json.loads((BASE / "snapshot.json").read_text(encoding="utf-8"))\
                .get("thresholds_2026_0915", {}).get("ltv分級_pct", {})
            _call = float(_th.get("追繳_維持率_pct") or 120.0)
        except Exception:
            pass
        _room = (_maint / _call - 1) * 100 if _call else 0
        return (f"｜維持率 {_maint:.2f}%／LTV {_ltv:.2f}%"
                f"（追繳 {_call:.0f}%，池再跌 {_room:.0f}% 才觸發）")
    except Exception:
        return ""


def pledge_status_line(snap: dict | None = None, style: str = "full") -> str:
    """質押狀態句。

    style="full"  → 報表/日報用完整句（含用途）
    style="short" → 卡片/表格用一句話
    style="card"  → 排程卡用（含撥款預估日）
    """
    f = pledge_facts(snap)
    base = (f"擔保池 {f['池本金萬']}（富達600＋聯博100＋貝萊德B11 500）×{f['成數文字']}"
            f" = {f['可貸萬']}@{f['利率文字']}")
    if f["已撥款"]:
        pay_status = "已撥款"
    else:
        # 文字一律由 snapshot 欄位組出（不得再寫死「對保完成後約 2 週」這類會過期的描述）
        _dj = f.get("對保摘要") or ""
        if not _dj:
            _d = str(f.get("對保") or "")
            _dj = _d.split("（")[0].replace("✅", "").strip() if _d else ""
        _parts = [x for x in (_dj, (f"預計 {f['撥款預估日']} 撥款" if f["撥款預估日"] else "")) if x]
        pay_status = "❌ 尚未撥款" + (f"（{'；'.join(_parts)}）" if _parts else "")
    if float(f.get("清償目標") or 0) <= 0:
        # 2026-12-10 裁決：質押只繳息不還本 → 清償目標 0；不可寫成「優先清償 0」被誤讀為質押金額 0
        _old_debt = (f.get("保單借貸") or 0) + (f.get("券商質押") or 0)
        if _old_debt > 0:
            use = (f"用途：暫不清償（2026-12-10 裁決只繳息不還本，資金留作子彈）"
                   f"；原規劃清償高息負債（保單質押 {_wan(f['保單借貸'])}"
                   f"@{f['保單利率'] * 100:.1f}% ＋ 券商質押 {_wan(f['券商質押'])}"
                   f"@{f['券商利率'] * 100:.2f}%）— 月息 {f['月息_舊']:,.0f} → {f['月息_新']:,.0f}"
                   f"，月省約 {f['月省息']:,.0f}（{f['裁示日']} 裁示；{f['押標金']}）")
        else:
            use = (f"用途：暫不清償（2026-12-10 裁決只繳息不還本，資金留作子彈；"
                   f"原高息負債已清償，月息僅質押利息）")
    else:
        use = (f"用途：優先清償 {f['清償目標萬']}高息負債（保單質押 {_wan(f['保單借貸'])}"
               f"@{f['保單利率'] * 100:.1f}% ＋ 券商質押 {_wan(f['券商質押'])}"
               f"@{f['券商利率'] * 100:.2f}%）— 月息 {f['月息_舊']:,.0f} → {f['月息_新']:,.0f}"
               f"，月省約 {f['月省息']:,.0f}（{f['裁示日']} 裁示；{f['押標金']}）")

    if style == "short":
        return f"質押 {f['可貸萬']}@{f['利率文字']}（{pay_status}）{_maint_ltv_suffix()}"
    if style == "card":
        return (f"整池 {f['池本金萬']}×{f['成數文字']} = {f['可貸萬']}@{f['利率文字']}質押"
                f"（{pay_status}）")
    return f"🔍 質押：{base}；{pay_status} → {use}"


if __name__ == "__main__":
    for st in ("full", "short", "card"):
        print(f"[{st}] {pledge_status_line(style=st)}")
