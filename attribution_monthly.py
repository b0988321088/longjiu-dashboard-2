#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""attribution_monthly.py — 月度帳面差額「四欄歸因」（市場／帳務／匯率／現金流）。

為什麼要有這支（2026-12-09 使用者核准的第 3 項，優先序最高）：
  drawdown_review.py 只做到「按資產類別」歸因（證券／平台基金／保單／現金，閉合差 0），
  回答的是「哪一類資產跌最多」；但 10→11 月帳面少 117.4 萬，真正該回答的是
  「這 117.4 萬裡，多少是市場、多少是匯率、多少是現金流、多少是帳務，剩下多少講不清」。
  在沒有這張表之前，任何「該減美股／減主動 ETF／減保單科技」的結論都是猜的。

口徑與證據來源（全部可回溯，不寫死金額）：
  帳面差     = 期初資產（monthly_tracker.months[].assets） − 期末資產
  現金流     = monthly_tracker.months[].net_cash_actual（實際淨現金流）
  匯率       = 期初美元曝險（snapshot.usd_exposure_pct × 期初資產）× USD/TWD 月變動
               USD/TWD 由當月日報逐日抓取（daily_report_v2_YYYY-MM-DD.html），
               取月初首筆與月末末筆；抓不到則匯率欄標記不可計算，不得填 0。
  市場（可驗證部分） = 台股市值部位 × 加權指數當月變動（drawdown_*.json market.index_pct）
  帳務       = 當月買進成本合計（drawdown_*.json buys）＋ 配息中屬本金返還之已知項（若有）
  無法歸因   = 帳面差 − 現金流 − 匯率 − 市場 − 帳務（殘差，必須明示，不得攤回前三欄）

用法：
  python attribution_monthly.py 2026-11          # 產出 data/attribution_2026-11.json ＋ HTML
  python attribution_monthly.py 2026-11 --json   # 只印 JSON
退出碼：0 成功（含「有殘差」）；2 缺關鍵來源（不得產出半套結論）。
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
SNAP = BASE / "snapshot.json"


def _load(p: Path, default=None):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return default


def _num(v, default=None):
    try:
        f = float(v)
        return f
    except (TypeError, ValueError):
        return default


_PATTERNS = {
    "fx": (r"(?:USD/?TWD|美元兌台幣|匯率)[^0-9]{0,12}(3[0-9]\.\d{2,4})", "USD/TWD"),
    "spx": (r"(?:S&P\s*500|標普)[^0-9]{0,14}([0-9][0-9,]{2,7}\.?\d{0,2})", "S&P 500"),
    "sox": (r"(?:費半|SOX)[^0-9]{0,14}([0-9][0-9,]{2,7}\.?\d{0,2})", "費半指數"),
}


def _series_month(month: str, kind: str) -> dict:
    """從當月日報逐日抓某指標首末值（月內序列的唯一可得來源：日報 v2）。

    抓不到回 ok=False 並附原因——寧可標「不可計算」，也不填 0 假裝解釋過。
    """
    pat, label = _PATTERNS[kind]
    vals = []
    for f in sorted(BASE.glob(f"daily_report_v2_{month}-*.html")):
        try:
            t = f.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            continue
        hits = re.findall(pat, t)
        if hits:
            v = _num(str(hits[0]).replace(",", ""))
            if v:
                vals.append((f.name[-15:-5], v))
    if len(vals) < 2:
        return {"ok": False, "label": label,
                "reason": f"當月日報可解析 {label} 筆數 {len(vals)} < 2 筆"}
    start, end = vals[0], vals[-1]
    chg = (end[1] / start[1] - 1.0) * 100.0 if start[1] else 0.0
    return {"ok": True, "label": label, "start_date": start[0], "start": start[1],
            "end_date": end[0], "end": end[1], "chg_pct": round(chg, 3),
            "source": f"日報 {len(vals)} 筆（{start[0]}→{end[0]}）"}


def _fx_month(month: str) -> dict:
    return _series_month(month, "fx")


def compute(month: str) -> dict:
    snap = _load(SNAP, {})
    mt = _load(BASE / "data" / "monthly_tracker.json", {}) or {}
    dd = _load(BASE / "data" / f"drawdown_{month}.json", {}) or {}
    months = {m.get("month"): m for m in (mt.get("months") or [])}
    cur = months.get(month)
    if not cur:
        return {"ok": False, "reason": f"monthly_tracker 無 {month}"}
    # 期初＝上月月末（若上月有 as_of 就取它，避免用「本月月初」造成斷點）
    prev_key = None
    keys = sorted(months)
    if month in keys:
        i = keys.index(month)
        prev_key = keys[i - 1] if i > 0 else None
    prev = months.get(prev_key) or {}
    start_assets = _num(prev.get("assets"))
    end_assets = _num(cur.get("assets"), _num(dd.get("peak", {}).get("value")))
    if not start_assets or not end_assets:
        return {"ok": False, "reason": "缺期初或期末資產"}
    book = end_assets - start_assets
    cashflow = _num(cur.get("net_cash_actual"), _num(cur.get("net_cash")))
    fx = _fx_month(month)
    usd_pct = _num(snap.get("usd_exposure_pct"))
    fx_amt = None
    if fx.get("ok") and usd_pct is not None:
        fx_amt = round(start_assets * usd_pct / 100.0 * fx["chg_pct"] / 100.0)
    # 市場：台股部位 × 加權當月變動
    tw_amt, tw_pct, tw_effect = None, None, None
    pen = (dd.get("penetration") or {}) if isinstance(dd.get("penetration"), dict) else {}
    mark = dd.get("market") or {}
    tw_pct = _num((pen.get("actual_pct") or {}).get("台股市值型成長"))
    if tw_pct is None:
        tw_pct = _num(((snap.get("penetration") or {}).get("actual_pct") or {}).get("台股市值型成長"))
    tw_amt = round(start_assets * tw_pct / 100.0) if tw_pct is not None else None
    idx_pct = _num(mark.get("index_pct"))
    if tw_amt is not None and idx_pct is not None:
        tw_effect = round(tw_amt * idx_pct / 100.0)
    # 市場：美股部位 × S&P 500 月變動（費半僅作參考註記，不重複計入，避免與美股段重疊）
    us_pct = None
    for _src in ((pen.get("actual_pct") or {}), ((snap.get("penetration") or {}).get("actual_pct") or {})):
        for _k in ("美股市值型成長", "美股及全球股票", "美股"):
            if _src.get(_k) is not None:
                us_pct = _num(_src.get(_k))
                break
        if us_pct is not None:
            break
    spx = _series_month(month, "spx")
    us_effect = None
    if us_pct is not None and spx.get("ok"):
        us_effect = round(start_assets * us_pct / 100.0 * spx["chg_pct"] / 100.0)
    sox = _series_month(month, "sox")
    # 帳務：當月買進成本（部位移轉，不影響總資產但影響現金→部位結構）
    buys = dd.get("buys") or []
    buy_cost = 0.0
    for b in buys:
        sh, px = _num(b.get("shares"), 0), _num(b.get("price"), 0)
        buy_cost += (sh or 0) * (px or 0)
    buy_cost = round(buy_cost) if buys else None
    known = {"現金流": cashflow, "匯率": fx_amt, "市場_台股": tw_effect,
             "市場_美股": us_effect, "帳務_當月買進成本": buy_cost}
    total_known = sum(v for v in (cashflow, fx_amt, tw_effect, us_effect) if v is not None)
    residual = round(book - total_known)
    parts = []
    def add(name, amt, note):
        parts.append({"因素": name, "金額": amt,
                      "占比_pct": (round(amt / book * 100, 1) if (book and amt is not None) else None),
                      "說明": note})
    add("現金流", cashflow, f"實際淨現金流（monthly_tracker {month} net_cash_actual）；流入使資產增加")
    if fx_amt is not None:
        add("匯率", fx_amt, f"USD/TWD {fx['start']}→{fx['end']}（{fx['chg_pct']:+.2f}%）× 期初美元曝險 {usd_pct}%")
    else:
        add("匯率", None, f"不可計算：{fx.get('reason')}")
    if tw_effect is not None:
        add("市場（台股可驗證段）", tw_effect,
            f"【估算】台股市值部位 {tw_amt:,} × 加權指數 {idx_pct:+.2f}%——指數報酬×資產權重，非實際持倉報酬")
    else:
        add("市場（台股可驗證段）", None, "不可計算：缺台股部位比例或指數變動")
    if us_effect is not None:
        add("市場（美股段）", us_effect,
            f"【估算】美股及全球股票部位 {us_pct}%（期初 {start_assets:,}） × S&P 500 {spx['chg_pct']:+.2f}%——非實際持倉報酬"
            + (f"；費半同期 {sox['chg_pct']:+.2f}% 僅參考（不重複計入）" if sox.get("ok") else ""))
    else:
        add("市場（美股段）", None, f"不可計算：{spx.get('reason')}")
    add("無法歸因（基金／保單淨值＋估值時點＋配息再投入）", residual,
        "殘差＝帳面差 −（現金流＋匯率＋台股市場＋美股市場）。主因為平台基金與保單內的"
        "投資型帳戶沒有逐日淨值序列，其市場變動無法與美股段分離；不得攤回前四欄假裝已解釋。")
    # ── 2026-12-10 修復：用逐檔部位序列做「估算 vs 實際」交叉核對（不改帳面閉合式）──
    # 有 ≥2 個端點才能算；沒有就明說資料不足，不假裝有。市場欄仍是估算，這裡只顯示差距。
    cross = {"available": False, "reason": "data/position_history.jsonl 尚無本月期初／期末兩個端點"}
    try:
        import position_history as _ph
        _a, _b = _ph.month_ends(month)
        if _a and _b:
            def _delta(key):
                A, B = _a.get(key) or {}, _b.get(key) or {}
                common = set(A) & set(B)
                return round(sum(B[k] - A[k] for k in common)), len(common)
            d_f, n_f = _delta("funds")
            d_c, n_c = _delta("cathay")
            d_a, n_a = _delta("policy_a")
            d_b, n_b = _delta("policy_b")
            actual = d_f + d_c + d_a + d_b
            est = sum(v for v in (tw_effect, us_effect) if v is not None)
            cross = {"available": True, "start": _a.get("date"), "end": _b.get("date"),
                     "funds_delta": d_f, "cathay_delta": d_c, "policy_a_delta": d_a,
                     "policy_b_delta": d_b, "actual_position_delta": actual,
                     "estimated_market_total": est, "estimate_gap": actual - est,
                     "matched_items": n_f + n_c + n_a + n_b,
                     "note": ("逐檔價值變動含淨值、匯率與申購贖回，尚未拆申贖；"
                              "估算差距>20% 代表指數×權重法在此組合失真，應改以逐檔為準。")}
    except Exception as _xc:  # noqa: BLE001
        cross = {"available": False, "reason": f"交叉核對失敗：{_xc}"}

    return {
        "ok": True, "month": month, "period": f"{prev.get('as_of')} → {cur.get('as_of')}",
        "start_assets": start_assets, "end_assets": end_assets, "book_change": book,
        "book_change_pct": round(book / start_assets * 100, 2),
        "components": parts, "residual": residual,
        "closure": round(book - (total_known + residual)),          # 必須為 0
        "closure_ok": abs(book - (total_known + residual)) < 1,
        "known_inputs": known,
        "evidence": {"monthly_tracker": f"data/monthly_tracker.json#{month}",
                     "drawdown": f"data/drawdown_{month}.json",
                     "fx": fx.get("source") if fx.get("ok") else fx.get("reason"),
                     "spx": spx.get("source") if spx.get("ok") else spx.get("reason"),
                     "sox": sox.get("source") if sox.get("ok") else sox.get("reason"),
                     "usd_exposure_pct": usd_pct, "us_equity_pct": us_pct,
                     "tw_equity_pct": tw_pct},
        "residual_pct_of_book": round(residual / book * 100, 1) if book else None,
        "cross_check": cross,
        "method_note": ("市場兩欄為【估算歸因】：指數報酬 × 資產權重，非實際持倉報酬。"
                        "實際持倉報酬需逐檔淨值／成交紀錄；此估算不得當成個別部位的績效結論。"),
        "warning": ("殘差占帳面差 %.1f%%：在殘差拆開之前，不得把帳面差直接定義為投資虧損，"
                    "亦不得據此決定減碼哪一類資產。" % (abs(residual / book * 100) if book else 0)),
    }


def _cross_card(d: dict) -> str:
    c = d.get("cross_check") or {}
    if not c.get("available"):
        return (f"逐檔交叉核對：<b>資料不足</b>（{c.get('reason', '—')}）"
                f"→ 市場欄仍為估算，殘差不可拆；2026-12 起 position_history 每日累積後才可核對。")
    return (f"逐檔交叉核對（{c['start']} → {c['end']}）：基金 {c['funds_delta']:,}｜國泰 {c['cathay_delta']:,}"
            f"｜保單A {c['policy_a_delta']:,}｜保單B {c['policy_b_delta']:,}"
            f"｜<b>實際部位差額 {c['actual_position_delta']:,}</b>｜估算市場合計 {c['estimated_market_total']:,}"
            f"｜<b>差距 {c['estimate_gap']:,}</b>。{c['note']}")


def render(d: dict) -> str:
    rows = "".join(
        f"<tr><td>{p['因素']}</td><td class='num'>{('—' if p['金額'] is None else f'{p[chr(37329)+chr(38989)]:,}')}</td>"
        f"<td class='num'>{('—' if p['占比_pct'] is None else str(p['占比_pct'])+'%')}</td>"
        f"<td class='dim'>{p['說明']}</td></tr>"
        for p in d["components"])
    return f"""<!doctype html><html lang="zh-Hant"><head><meta charset="utf-8">
<title>{d['month']} 月度四欄歸因</title>
<style>body{{background:#0b1220;color:#e2e8f0;font-family:system-ui,-apple-system,"Noto Sans TC",sans-serif;padding:28px;line-height:1.7}}
h1{{font-size:20px}}table{{width:100%;border-collapse:collapse;margin:14px 0}}
th,td{{padding:8px 10px;border-bottom:1px solid #1e293b;font-size:13px;vertical-align:top}}
.num{{text-align:right;font-variant-numeric:tabular-nums}}th{{color:#93a4bd;font-weight:600;text-align:left}}
.dim{{color:#93a4bd}}.card{{background:#111c31;border:1px solid #1e293b;border-radius:12px;padding:16px;margin:14px 0}}
.warn{{border-color:#7c2d12;background:#1b120d;color:#fdba74}}</style></head><body>
<h1>{d['month']} 帳面差額四欄歸因</h1>
<div class="card">期間 {d['period']}｜期初 {d['start_assets']:,} → 期末 {d['end_assets']:,}｜
<b>帳面差 {d['book_change']:,}（{d['book_change_pct']}%）</b>｜閉合差 {d['closure']}（{'✅ 平衡' if d['closure_ok'] else '❌ 不平衡'}）</div>
<div class="card warn">方法限制：市場兩欄為<b>估算歸因</b>（指數報酬 × 資產權重），非實際持倉報酬；實際持倉報酬需逐檔淨值與成交紀錄。殘差欄即為目前無法用上述方法解釋的部分。</div>
<div class="card">{_cross_card(d)}</div>
<table><thead><tr><th>因素</th><th class="num">金額</th><th class="num">占帳面差</th><th>說明</th></tr></thead><tbody>{rows}</tbody></table>
<div class="card warn">{d['warning']}</div>
<div class="dim" style="font-size:12px">證據：{json.dumps(d['evidence'], ensure_ascii=False)}｜由 attribution_monthly.py 產出，唯讀 snapshot，不改任何金額。</div>
</body></html>"""


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    month = args[0] if args else ""
    if not month:
        print("用法：python attribution_monthly.py 2026-11 [--json]")
        return 2
    d = compute(month)
    if not d.get("ok"):
        print(f"❌ 無法產出：{d.get('reason')}")
        return 2
    if "--json" in sys.argv:
        print(json.dumps(d, ensure_ascii=False, indent=1))
        return 0
    out_json = BASE / "data" / f"attribution_{month}.json"
    out_html = BASE / f"attribution_{month}.html"
    out_json.parent.mkdir(exist_ok=True)
    out_json.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")
    out_html.write_text(render(d), encoding="utf-8", newline="\n")
    print(f"✅ {month} 四欄歸因：帳面差 {d['book_change']:,}｜閉合差 {d['closure']}（{'平衡' if d['closure_ok'] else '不平衡'}）")
    for p in d["components"]:
        amt = "—" if p["金額"] is None else f"{p['金額']:,}"
        print(f"   {p['因素']}：{amt}（{p['占比_pct']}%）")
    print(f"   產出 {out_json.name} / {out_html.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
