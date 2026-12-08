#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""gemini_reconcile.py — Gemini 費用自行對帳（估算 vs 帳單真值）

為什麼存在（2026-12-08）：
  使用者問「Google 為什麼每天都有流量、600 元能用多久」。查下去發現兩邊對不起來：
  帳單（AI Studio Billing）說 12/1–7 共 NT$113.61，而 agent.log／pipeline_llm_usage
  在 12/1–7 完全沒有 Gemini 記錄（審查落帳是 12/8 才加的）。本檔把「可用證據」
  轉成可重複執行的對帳，不必每次靠人眼推。

三個口徑：
  1) 帳單真值  data/gemini_cost_log.json 的 api_billing_twd_* 欄位（截圖輸入）
  2) 實測口徑  logs/pipeline_llm_usage.jsonl 的逐筆 token（2026-12-08 起才有）
  3) 估算口徑  git commit 數 × 「每次審查 token」× 當時模型單價（回填歷史用）

用法：
  python gemini_reconcile.py                # 對帳 2026-12-01..07（預設窗）
  python gemini_reconcile.py --from 2026-12-01 --to 2026-12-08
  python gemini_reconcile.py --json          # 供其他程式吃

判定：估算與帳單差 ≤10% → 視為對得上（模型假設合理）；>10% → 需查是否有其他消耗。
"""
from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path

LJ = Path(__file__).resolve().parent
GEMINI_LOG = LJ / "data" / "gemini_cost_log.json"
FX = 31.5                      # USD → TWD（與 cost_rates 同步級別，顯示用）

# 每次審查的 token 假設：diff 上限 32,000 字元（DEFAULT_DIFF_CAP）≈ 11k tokens
TOK_IN, TOK_OUT = 11000, 800
# 每顆 commit 平均需要幾次審查（其餘為資料/報表走 auto_record，不送審）
REVIEWS_PER_COMMIT = 0.8

# 模型單價（USD / 1M tokens）
PRICES = {
    "gemini-3.1-pro-preview": (1.25, 10.00),   # 12/8 之前的審查主力（付費層）
    "gemini-2.5-flash": (0.30, 2.50),          # 12/8 起固定為主力（有免費層）
}


def commits_per_day(d0: str, d1: str) -> dict[str, int]:
    """回傳 {日期: commit 數}；用 git log 統計（只算當天）。"""
    out = {}
    day = d0
    while day <= d1:
        r = subprocess.run(
            ["git", "log", f"--since={day} 00:00", f"--until={day} 23:59", "--oneline"],
            cwd=str(LJ), capture_output=True, text=True,
        )
        out[day] = len([ln for ln in r.stdout.splitlines() if ln.strip()])
        y, m, dd = (int(x) for x in day.split("-"))
        day = f"{y}-{m:02d}-{dd + 1:02d}" if dd < 28 else _next_month(y, m)
    return out


def _next_month(y: int, m: int) -> str:
    return f"{y + 1}-01-01" if m == 12 else f"{y}-{m + 1:02d}-01"


def measured_tokens() -> dict[str, dict]:
    """實測口徑：pipeline_llm_usage.jsonl 的逐筆非 DeepSeek 呼叫 → {日期: {model: {...}}}"""
    path = LJ / "logs" / "pipeline_llm_usage.jsonl"
    out: dict[str, dict] = {}
    if not path.exists():
        return out
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        model = str(rec.get("model") or "")
        if not model or model.startswith("deepseek"):
            continue
        day = str(rec.get("ts") or "")[:10]
        if not day:
            continue
        b = out.setdefault(day, {}).setdefault(model, {"calls": 0, "in": 0, "out": 0})
        b["calls"] += 1
        b["in"] += int(rec.get("in") or 0)
        b["out"] += int(rec.get("out") or 0)
    return out


def usd_for(model: str, calls: int, tin: int, tout: int) -> float:
    """tin／tout 為「該模型當日合計 token」（不是單次）；calls 僅供可讀性對照。"""
    pin, pout = PRICES.get(model, PRICES["gemini-2.5-flash"])
    return tin / 1e6 * pin + tout / 1e6 * pout


def billing_actual() -> dict:
    if not GEMINI_LOG.exists():
        return {}
    try:
        d = json.loads(GEMINI_LOG.read_text(encoding="utf-8"))
    except ValueError:
        return {}
    out = {}
    for k, v in d.items():
        if isinstance(v, dict):
            # 真值欄位（截圖輸入）：api_billing_dec1_7_amount 為 12/1–7 帳單金額
            for kk in ("api_billing_dec1_7_amount", "api_billing_twd_2026_12_01_07"):
                if v.get(kk) is not None:
                    try:
                        out[kk] = float(v[kk])
                    except (TypeError, ValueError):
                        pass
            for kk, vv in v.items():
                if kk.startswith("api_billing_twd"):
                    try:
                        out[kk] = float(vv)
                    except (TypeError, ValueError):
                        pass
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--from", dest="d0", default="2026-12-01")
    ap.add_argument("--to", dest="d1", default="2026-12-07")
    ap.add_argument("--model", default="gemini-3.1-pro-preview",
                    help="歷史估算採用的模型（預設 3.1-pro，即 12/8 前的主力）")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()

    cm = commits_per_day(a.d0, a.d1)
    meas = measured_tokens()

    rows = []
    est_twd = 0.0
    meas_twd = 0.0
    for day in sorted(cm):
        n = cm[day]
        reviews = round(n * REVIEWS_PER_COMMIT)
        est_usd = (usd_for(a.model, reviews, TOK_IN * reviews, TOK_OUT * reviews)
                   if reviews else 0.0)
        m = meas.get(day, {})
        m_calls = sum(v["calls"] for v in m.values())
        m_usd = sum(usd_for(k, v["calls"], v["in"], v["out"]) for k, v in m.items())
        if m_calls == 0 and reviews:
            src = "估算"
        elif m_calls:
            src = "實測"
        else:
            src = "無"
        real_usd = m_usd if src == "實測" else est_usd
        est_twd += est_usd * FX if src == "估算" else 0.0
        meas_twd += m_usd * FX if src == "實測" else 0.0
        rows.append({
            "date": day, "commits": n, "reviews": reviews,
            "calls_measured": m_calls, "src": src,
            "usd": round(real_usd, 4), "twd": round(real_usd * FX, 1),
        })

    total = sum(r["twd"] for r in rows)
    actual = billing_actual()
    target = None
    for k, v in actual.items():
        if a.d0.replace("-", "") in k.replace("-", "") or "2026_12_01_07" in k:
            target = v
            break
    if target is None and actual:
        target = list(actual.values())[0]

    verdict = ""
    if target:
        diff = total - target
        pct = diff / target * 100 if target else 0
        verdict = (f"對帳：估算 NT${total:,.1f} vs 帳單 NT${target:,.1f} → "
                   f"差 {diff:+,.1f}（{pct:+.1f}%）{'✅ 對得上' if abs(pct) <= 10 else '⚠️ 需查其他消耗'}")

    if a.json:
        print(json.dumps({"rows": rows, "total_twd": round(total, 1), "actual_twd": target,
                          "verdict": verdict}, ensure_ascii=False, indent=1))
        return

    print(f"🧾 Gemini 對帳 {a.d0} ~ {a.d1}（歷史模型假設：{a.model}）")
    print(f"{'日期':12}{'commit':>7}{'估審查':>7}{'實測呼叫':>9}{'口徑':>6}{'NT$':>9}")
    for r in rows:
        print(f"{r['date']:12}{r['commits']:>7}{r['reviews']:>7}{r['calls_measured']:>9}"
              f"{r['src']:>6}{r['twd']:>9.1f}")
    print("-" * 52)
    print(f"{'合計':12}{'':>7}{'':>7}{'':>9}{'':>6}{total:>9.1f}")
    if verdict:
        print(verdict)
    print("口徑說明：估算＝commit×0.8 次審查×11k in/800 out×當時單價；"
          "實測＝pipeline_llm_usage.jsonl 逐筆 token（12/8 起）")


if __name__ == "__main__":
    main()
