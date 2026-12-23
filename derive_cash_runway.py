"""現金派生單一寫入者（2026-12-10 建立，原 derive_cash_runway.py）。

病根：現金相關的 5 個區塊全部是 2026-11-16 一次性人工寫入，全系統沒有產生器
      → 現金一變就過期（12/10 仍顯示可動用 1,194,919／7.5 個月，真值 1,324,388／8.3 個月）。
      受影響：cash_runway、cash_runway_detail（重複塊）、cash_thickness（標案現金厚度）、
      risk_policy_20261116.現金分層／資金優先序、opportunity_bullet.規則.資金來源。

口徑（不得改）：
  可動用現金 ＝ cash_layers.unrestricted_cash（＝cash_total − 指定款；指定款永久排除）
  純現金跑道 ＝ 可動用現金 ÷ monthly_expense（不含租金/配息/薪資）
  標案厚度   gross 判定（cash_total vs target 2,500,000），投資調度一律用 available
  ★ 不自動改裁決值：opportunity_bullet 核准上限 455,799（2026-11-07 定案）與
    cash_thickness.available_target 1,600,000 屬政策數字，只提示不重算。

寫入方式：沿用 pledge_stress.write_snapshot 做法（保留 CRLF 與原縮排）。冪等：值都相同就不寫檔。

用法：
  python derive_cash_runway.py            # 只計算並印出
  python derive_cash_runway.py --write    # 寫回 snapshot.json
"""

from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent
SNAP = BASE / "snapshot.json"
FLOOR_DEFAULT = 700_000


def _money(x: float) -> str:
    return f"{x:,.0f}"


def compute(snap: dict) -> dict:
    cl = snap.get("cash_layers") or {}
    unrestricted = float(cl.get("unrestricted_cash") or 0)
    cash_total = float(cl.get("cash_total") or snap.get("cash_total") or 0)
    restricted = float((cl.get("restricted_cash") or {}).get("total") or 0)
    monthly = float(snap.get("monthly_expense") or 0)
    if unrestricted <= 0 or monthly <= 0:
        raise SystemExit("❌ cash_layers.unrestricted_cash 或 monthly_expense 缺失 → 不產出（fail-closed）")
    runway = unrestricted / monthly
    return {
        "定義": "純現金跑道＝可動用現金 ÷ 現行月支出；不含租金、配息、薪資或任何未來收入",
        "可動用現金": round(unrestricted),
        "可動用現金來源": (f"cash_layers.unrestricted_cash（＝cash_total {cash_total:,.0f} − 指定款 {restricted:,.0f}；"
                          f"依 cash_layers 派生，非人工填寫）"),
        "月支出": round(monthly),
        "計算": f"{unrestricted:,.0f} ÷ {monthly:,.0f} = {runway:.3f} → {runway:.1f}",
        "計算日期": datetime.now().astimezone().date().isoformat(),
        "不得混用": "收入支撐情境見 income_support_scenarios，兩者不可合併為單一 runway 值",
        "產生者": "derive_cash_runway.py（單一寫入者，2026-12-10）",
    }


def _floor(snap: dict) -> float:
    rp = snap.get("risk_policy_20261116") or {}
    v = ((rp.get("現金分層") or {}).get("生活生存底線")
         or (((snap.get("thresholds_2026_0915") or {}).get("現金_twd") or {}).get("生活底線")))
    return float(v or FLOOR_DEFAULT)


def derive_thickness(snap: dict) -> dict | None:
    """標案現金厚度：gross／available 雙口徑全部重算，note 動態生成（保留既有尾句）。"""
    ct = snap.get("cash_thickness")
    if not isinstance(ct, dict):
        return None
    cl = snap.get("cash_layers") or {}
    cash_total = float(cl.get("cash_total") or 0)
    unrestricted = float(cl.get("unrestricted_cash") or 0)
    target = float(ct.get("target") or 0)
    avail_target = float(ct.get("available_target") or 0)
    surplus = float(ct.get("monthly_surplus_used") or 0)
    if target <= 0 or cash_total <= 0:
        return None
    gap = max(0.0, target - cash_total)
    av_gap = max(0.0, avail_target - unrestricted)
    asof = datetime.now().astimezone().date().isoformat()
    old_note = str(ct.get("note") or "")
    tail = old_note.split("。加 ", 1)[1] if "。加 " in old_note else ""
    head = (f"雙口徑並列：target/current 為 gross（總額）；available_* 為可動用（＝總額−指定款 900,000）。"
            f"以 {asof} 真值：總額 {_money(cash_total)}（進度 {cash_total / target * 100:.1f}%、缺 {_money(gap)}）、"
            f"可動用 {_money(unrestricted)}（缺口 {_money(av_gap)}，對 available_target {_money(avail_target)}）")
    return {
        "current_cash": round(cash_total),
        "gap": round(gap),
        "progress_pct": round(cash_total / target * 100, 1),
        "eta_months": (round(gap / surplus, 1) if surplus > 0 else None),
        "available_current": round(unrestricted),
        "available_gap": round(av_gap),
        "asof": asof,
        "note": (head + ("。加 " + tail if tail else "")),
        "derived_by": "derive_cash_runway.py（2026-12-10；gross/available 派生，非人工）",
        # 2026-12-23 使用者裁示：250 萬目標單一基準（unrestricted_cash），標案現金線一併引用
        "target_250_progress": _target_250(snap),
    }


def _target_250(snap: dict) -> dict:
    try:
        from sot_targets import cash_target_progress
        _p = cash_target_progress(snap)
        return {k: _p.get(k) for k in ("target", "current", "pct", "gap", "met", "basis")}
    except Exception as _e:
        return {"error": f"{type(_e).__name__}: {_e}"}


def derive_risk_policy(snap: dict) -> dict | None:
    """風控四層：現金分層與資金優先序累積金額全部重算（金額屬政策，不動）。"""
    rp = snap.get("risk_policy_20261116")
    if not isinstance(rp, dict):
        return None
    cl = snap.get("cash_layers") or {}
    cash_total = float(cl.get("cash_total") or 0)
    unrestricted = float(cl.get("unrestricted_cash") or 0)
    floor = _floor(snap)
    dry = max(0.0, unrestricted - floor)

    lay = rp.get("現金分層")
    if isinstance(lay, dict):
        lay["總額"] = round(cash_total)
        lay["可動用現金"] = round(unrestricted)
        lay["生活生存底線"] = round(floor)
        lay["真正乾粉"] = round(dry)

    fp = (rp.get("資金優先序_修正_20261116b") or {})
    seq = fp.get("調用序")
    if isinstance(seq, list) and seq:
        cum = 0.0
        for row in seq:
            if not isinstance(row, dict):
                continue
            amt = float(row.get("金額") or 0)
            if row.get("層") == 1:      # 層1＝乾粉，隨可動用變動
                amt = dry
                row["金額"] = round(dry)
            cum += amt
            row["累積"] = round(cum)
        hold = str(fp.get("關鍵前提") or "")
        if "（" in hold and "）" in hold:
            head = hold.split("（", 1)[0]
            fp["關鍵前提"] = (f"{head}（{_money(unrestricted)}）"
                              + hold.split("）", 1)[1])
    return {"總額": round(cash_total), "可動用": round(unrestricted), "乾粉": round(dry)}


def derive_bullet(snap: dict) -> str | None:
    """機會子彈資金來源說明：可動用／乾粉重算；核准上限屬裁決值，只提示不動。"""
    ob = snap.get("opportunity_bullet_20261107") or {}
    rule = ob.get("規則")
    if not isinstance(rule, dict):
        return None
    cl = snap.get("cash_layers") or {}
    unrestricted = float(cl.get("unrestricted_cash") or 0)
    floor = _floor(snap)
    dry = max(0.0, unrestricted - floor)
    cap = float(rule.get("金額上限") or 0)
    asof = datetime.now().astimezone().date().isoformat()
    rule["資金來源"] = (f"可動用現金 {_money(unrestricted)}（{asof}，cash_layers 派生）− 生活底線 {_money(floor)}"
                       f"＝乾粉 {_money(dry)}；核准上限 {_money(cap)} 為 2026-11-07 裁決、不隨乾粉自動調整"
                       f"（差額 {_money(max(0.0, dry - cap))} 保留未納入子彈，需另行裁決）；指定款 900,000 不動")
    return rule["資金來源"]


def main() -> int:
    raw = SNAP.read_bytes()
    nl = b"\r\n" if b"\r\n" in raw[:400] else b"\n"
    snap = json.loads(raw.decode("utf-8"))

    before = json.dumps({k: snap.get(k) for k in
                         ("cash_runway", "cash_runway_detail", "cash_thickness",
                          "risk_policy_20261116", "opportunity_bullet_20261107")},
                        ensure_ascii=False, sort_keys=True)

    rw = compute(snap)
    snap["cash_runway"] = rw
    snap["cash_runway_detail"] = {k: v for k, v in rw.items() if k != "產生者"}
    th = derive_thickness(snap)
    if th and isinstance(snap.get("cash_thickness"), dict):
        snap["cash_thickness"].update(th)
    rp = derive_risk_policy(snap)
    bl = derive_bullet(snap)

    print(f"跑道：{rw['可動用現金']:,} ÷ {rw['月支出']:,} = {rw['計算'].split('= ')[-1]}")
    if th:
        print(f"標案厚度：總額 {th['current_cash']:,}／缺 {th['gap']:,}（進度 {th['progress_pct']}%）｜"
              f"可動用 {th['available_current']:,}／缺 {th['available_gap']:,}")
    if rp:
        print(f"風控四層：總額 {rp['總額']:,}／可動用 {rp['可動用']:,}／乾粉 {rp['乾粉']:,}")
    if bl:
        print(f"機會子彈：{bl[:70]}…")

    after = json.dumps({k: snap.get(k) for k in
                        ("cash_runway", "cash_runway_detail", "cash_thickness",
                         "risk_policy_20261116", "opportunity_bullet_20261107")},
                       ensure_ascii=False, sort_keys=True)
    if "--write" not in sys.argv:
        print("（未寫入；加 --write 才寫回 snapshot.json）")
        return 0
    if before == after:
        print("✅ 已是最新，不寫檔（idempotent）")
        return 0
    out = json.dumps(snap, ensure_ascii=False, indent=1)
    if nl == b"\r\n":
        out = out.replace("\n", "\r\n")
    SNAP.write_text(out, encoding="utf-8", newline="")
    print("✅ snapshot 現金派生區塊已更新（5 塊；保留原換行格式）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
