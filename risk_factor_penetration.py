# -*- coding: utf-8 -*-
"""risk_factor_penetration.py — 底層風險因子穿透對照圖
追蹤「名義分散、實質集中」：把穿透桶 + 幣別 + 因子集中度視覺化，
加碼前看一眼：這筆錢會不會又進同一個籃子。

輸入：snapshot.json（穿透 actual_twd/actual_pct/targets + 美元曝險分析值）
輸出：risk_factor_penetration_YYYY-MM-DD.png
"""
import json
import os
from datetime import date
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager

# 中文字體
for f in ["Microsoft YaHei", "Microsoft JhengHei", "Noto Sans CJK TC"]:
    try:
        font_manager.findfont(f, fallback_to_default=False)
        plt.rcParams["font.sans-serif"] = [f]
        break
    except Exception:
        continue
plt.rcParams["axes.unicode_minus"] = False

# 2026-10-21（使用者裁決）：資料根目錄可用 LONGJIU_BASE 覆寫，預設＝正式路徑（行為不變）。
# 目的：讓 07:00 鏈路能在沙盒驗證時完全隔離，避免本檔讀正式 snapshot.json、把 PNG 寫回正式目錄
# （2026-10-21 沙盒測試實際發生過）。不改變任何計算邏輯；正式執行不設此變數即與原本一致。
# 2026-12-02：改走 data_root 單一解析（env LONGJIU_BASE → 沙盒；正式區 → 正式）；
# 未設且非正式區時 fail-closed，不再預設寫回正式目錄（見越權寫入事故）。
import data_root as _data_root  # noqa: E402
BASE = _data_root.BASE
from usd_advisory import cap as _usd_cap_fn, tier as _usd_tier, tier_limit_text as _usd_tier_text  # noqa: E402
# 2026-10-07 裁決②③：政策門檻唯一來源（usd_advisory ← thresholds.美元曝險_pct）＋觀測線命名
TODAY = date.today().isoformat()

def load(p):
    return json.loads((BASE / p).read_text(encoding="utf-8"))

def build_chart():
    """產生底層風險因子穿透對照圖 PNG，回傳 Path（run_daily 每日重生成 + base64 嵌入日報）"""
    s = load("snapshot.json")
    pen = s.get("penetration", {})
    atwd, apct, tgt = pen.get("actual_twd", {}), pen.get("actual_pct", {}), pen.get("targets", {})
    total = s.get("total_assets", 0)

    # 五桶
    buckets = ["台股市值型成長", "美股市值型成長", "防守型配息", "債券", "現金/安全網"]
    labels_cn = ["台股", "美股", "防守", "債券", "現金"]
    actuals = [apct.get(b, 0) for b in buckets]
    targets = [tgt.get(k, 0) for k in ["台股市值型", "美股市值型", "防守型配息", "債券", "現金"]]
    twd_v = [atwd.get(b, 0) for b in buckets]

    # 美元曝險（2026-09-13：單一真值來源 = snapshot.usd_exposure_monitor.current.合計；紅線讀 threshold = 60）
    _usd_m = (s.get("usd_exposure_monitor", {}) or {}).get("current", {}) or {}
    usd_pct = float(_usd_m.get("匯率曝險合計", _usd_m.get("合計")) or s.get("usd_exposure_pct", 0) or 0)
    # 2026-10-07 裁決②：政策門檻單一來源（usd_advisory.policy ← thresholds.美元曝險_pct）
    _usd_cap = float(_usd_cap_fn(s) or 63)
    usd_twd = total * usd_pct / 100

    fig, axes = plt.subplots(2, 2, figsize=(14, 10), dpi=130)
    fig.suptitle(f"底層風險因子穿透對照（流動資產 {total/1e4:.0f}萬）｜{TODAY}", fontsize=16, fontweight="bold")

    # Panel 1: 五桶 vs 目標
    ax = axes[0][0]
    x = range(len(labels_cn))
    ax.bar([i - 0.18 for i in x], actuals, width=0.36, label="現況", color="#3b82f6")
    ax.bar([i + 0.18 for i in x], targets, width=0.36, label="目標", color="#94a3b8")
    for i, (a, t_) in enumerate(zip(actuals, targets)):
        ax.text(i - 0.18, a + 0.5, f"{a:.1f}%", ha="center", fontsize=10, fontweight="bold")
        ax.text(i + 0.18, t_ + 0.5, f"{t_:.0f}%", ha="center", fontsize=10, color="#64748b")
    ax.set_title("五桶穿透 vs 目標（%）", fontsize=13, fontweight="bold")
    ax.set_xticks(list(x)); ax.set_xticklabels(labels_cn)
    ax.legend(loc="upper right", fontsize=10)
    ax.set_ylim(0, max(actuals + targets) * 1.15)

    # Panel 2: 幣別曝險
    ax = axes[0][1]
    usd_other = max(usd_twd - twd_v[1] - 5000000 - twd_v[3] * 0.6, 0)  # 不重算，僅顯示分析值
    ax.pie([usd_pct, 100 - usd_pct], labels=["美元", "台幣"], autopct="%.0f%%",
           colors=["#ef4444", "#22c55e"], startangle=90,
           explode=(0.04, 0))
    # 2026-10-07 裁決①③：美元曝險只顯示、不觸發（advisory_only）→ 標題與結論文字不得再寫成紅線指令
    _usd_adv = bool((s.get("usd_exposure_monitor", {}) or {}).get("advisory_only"))
    _usd_title_limit = _usd_tier_text(s) if _usd_adv else f"紅線 {_usd_cap:.0f}%"
    ax.set_title(f"幣別曝險（美元 {usd_twd/1e4:.0f}萬）｜{_usd_title_limit}", fontsize=13, fontweight="bold")
    _gap = usd_pct - _usd_cap
    if _usd_adv:
        _gap_txt = f"🟡 僅顯示：{_usd_tier(s, usd_pct)}（距目標值 {_gap:+.1f}pp），不觸發資產調整"
    elif _gap > 0:
        _gap_txt = f"⚠️ 超紅線 {_gap:.1f}pp — 新增資金一律台幣"
    else:
        _gap_txt = f"✅ 未超線（餘裕 {-_gap:.1f}pp）— 仍以台幣新生資金為主"
    ax.text(0, -1.35, _gap_txt, ha="center", fontsize=11, color=("#dc2626" if (_gap > 0 and not _usd_adv) else "#16a34a"))

    # Panel 3: 底層因子集中度（2026-09-13：改由 snapshot 現算，不再寫死 8/22 值）
    ax = axes[1][0]
    _mon_c = (s.get("usd_exposure_monitor", {}) or {}).get("current", {}) or {}
    _gold = sum(v for k, v in (s.get("insurance_breakdown", {}) or {}).get("policy_a_funds", {}).items() if "黃金" in k) \
        + sum(v for k, v in (s.get("insurance_breakdown", {}) or {}).get("policy_b_funds", {}).items() if "黃金" in k)
    factors = ["美股相關（含保單底層）", "美元信用債（保單+基金）", "台股", "現金/安全網", "黃金/避險衛星"]
    vals = [apct.get("美股市值型成長", 0), _mon_c.get("保單美元債券", 0),
            apct.get("台股市值型成長", 0), apct.get("現金/安全網", 0), round(_gold / total * 100, 2)]
    colors = ["#ef4444", "#f97316", "#3b82f6", "#22c55e", "#94a3b8"]
    ax.barh(factors, vals, color=colors)
    for i, v in enumerate(vals):
        ax.text(v + 0.8, i, f"{v:.1f}%", va="center", fontsize=10, fontweight="bold")
    ax.set_title(f"底層風險因子集中度（% 總資產，{str(pen.get('updated_at',''))}）", fontsize=13, fontweight="bold")
    ax.set_xlim(0, max(75, max(vals) * 1.25))
    ax.invert_yaxis()

    # Panel 4: 集中風險警示（2026-09-13：全數現算）
    ax = axes[1][1]
    ax.axis("off")
    _tech = apct.get("美股市值型成長_科技", 0)
    _tech_cap = float(tgt.get("科技曝險目標") or 20)
    _tw = apct.get("台股市值型成長", 0)
    _tw_tgt = float(tgt.get("台股市值型目標") or 10)
    _cash_b = apct.get("現金/安全網", 0)
    _inc_dim = ((s.get("dual_dimension_metric", {}) or {}).get("收入維度", {}) or {}).get("佔比", 0)
    risks = [
        f"[{'🟡 僅顯示' if (_usd_adv and usd_pct >= _usd_cap) else ('🔴' if usd_pct > _usd_cap else '✅')}] 美元曝險 {usd_pct:.1f}%（{(_usd_tier(s, usd_pct) + '／' + _usd_tier_text(s)) if _usd_adv else ('高曝險觀察線 ' + format(_usd_cap, '.0f') + '%')}）— 台幣升5%資產縮水",
        f"[{'🔴' if apct.get('美股市值型成長',0) > 60 else '🟡'}] 美股相關 {apct.get('美股市值型成長',0):.1f}% — 平衡基金底層重疊",
        f"[{'🟡' if _tech <= _tech_cap else '🔴'}] 科技 {_tech:.1f}%（目標 ≤{_tech_cap:.0f}%）",
        f"[{'🟡' if _tw < _tw_tgt else '✅'}] 台股 {_tw:.1f}%（目標 {_tw_tgt:.0f}%）— 慢慢買補缺口",
        f"[OK] 現金/安全網 {_cash_b:.1f}%（底線制 70萬）",
        f"[OK] 收入引擎合併口徑 {_inc_dim:.1f}% 無缺口（勿被防守桶單獨數字誤導）",
        "",
        "執行紀律：",
        "1) 新增資金全台幣（唯一解美元之路）",
        "2) 美股逢彈減碼 ≤20萬/次",
        "3) 台股 0050/006208 分批 8-12 週",
        "4) 黃金衛星 PI 後分 3 批（勿追高）",
    ]
    ax.text(0.02, 0.98, "\n".join(risks), va="top", ha="left", fontsize=11.5, linespacing=1.6,
            family="Microsoft YaHei")

    plt.tight_layout(rect=[0, 0, 1, 0.95])
    out = BASE / f"risk_factor_penetration_{TODAY}.png"
    fig.savefig(out, bbox_inches="tight")
    plt.close(fig)
    print(f"✅ 穿透圖已產出: {out}")
    return out

def main():
    build_chart()

if __name__ == "__main__":
    main()
