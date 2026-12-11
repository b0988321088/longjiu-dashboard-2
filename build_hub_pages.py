#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""build_hub_pages.py — 首頁資訊架構整理：4 個 Hub 中繼頁產生器（2026-12-03 建立）

背景（使用者核准 B 方案，2026-12-03）
--------------------------------------
首頁原本 30 顆按鈕，同一件事有 4 個入口且口徑不一。改為 4 個 Hub 各併 4 顆，
首頁降到 17 顆。**不刪任何原始產出**：Hub 只是入口，所有 HTML／PNG／生成器／
cron／Notion 引用全部保留。

四個 Hub（固定檔名，故走 links_config.PLACEHOLDER_FIXED）
    hub_market_stress.html   市場壓力   多殺多／跌幅檢討／股災壓測／國安基金
    hub_performance.html     績效       月度比較（權威）／本週月／歸因／月度追蹤
    hub_reports.html         週月報     彙整月報（主要）／週報／動態週報／戰略月報
    hub_penetration.html     穿透健檢   穿透分析（權威）／結構健檢／兩張 PNG

鐵則
----
1. **歷史資料不得偽裝成最新**：每張卡都印「資料基準日」（由檔名推導）＋狀態徽章
   （正常／延遲／歷史／故障／停用）＋更新方式。狀態是本檔 `ITEMS` 的顯式宣告，不靠猜；
   有宣告 `expect_days` 者改用最新檔基準日動態判定（超過即「延遲」），避免宣告漂移。
2. **連結必須指向實際存在的檔案**：解析後逐一驗證，缺檔直接 fail-loud（exit 1），
   不產生指向 index.html 的假連結（那會讓 404 變成靜默錯誤）。
3. PNG 也要驗證（使用者 2026-12-03 明示：不能只驗 Hub 本身 200）。

用法
----
    python build_hub_pages.py            # 產生 4 個 Hub
    python build_hub_pages.py --check    # 只驗證（不寫檔）：連結存在／基準日可推導
"""
from __future__ import annotations

import argparse
import datetime
import glob
import html
import re
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))

import links_config as lc  # noqa: E402

# ── 狀態詞彙（顯示用）──────────────────────────────────────────────────────
ST_OK = ("正常", "#22c55e", "rgba(34,197,94,.12)")
ST_HIST = ("歷史資料", "#94a3b8", "rgba(148,163,184,.12)")
ST_BROKEN = ("故障", "#ef4444", "rgba(239,68,68,.14)")
ST_OFF = ("停用", "#f59e0b", "rgba(245,158,11,.12)")
ST_LATE = ("延遲", "#f87171", "rgba(248,113,113,.14)")

# 週／月報的實際排程（2026-12-11 校正：原宣告「已停更」與 cron 事實不符）
#   週報      每週日 19:00  cron 6a9babc90954（dynamic_weekly_review_*）
#   營運週報  每日 07:00/22:00 sync_all.py → build_weekly_report.py（weekly_report_*）
#   月報      每月 1 日 18:30 cron 0697548d3103 → monthly_report.py + dynamic_monthly_review_*

# ── Hub 定義：每項＝(標題, 佔位符或固定檔名, 狀態, 更新方式, 說明, 是否權威)─────
HUBS = [
    {
        "file": "hub_market_stress.html",
        "placeholder": "__HUB_MARKET__",
        "emoji": "🌊",
        "title": "市場壓力",
        "subtitle": "下跌情境：現在跌多少、還要補多少、護盤在哪",
        "items": [
            ("market_squeeze_", "🌊 多殺多評估", ST_OK,
             "cron 15:10（週一～五）market_squeeze_daily.py",
             "當日融資維持率／多殺多風險分數，含質押補繳預案。下跌時第一個看這張。", True),
            ("drawdown_review_", "📉 跌幅檢討", ST_OK,
             "07:00／22:00 regenerate_report.py（drawdown_review.py）",
             "本月實質市場變化口徑的跌幅檢討，排除帳務與金流雜訊。", False),
            ("stress_test_", "🩺 股災壓力測試", ST_HIST,
             "僅手動（build_stress_report.py，掛在 sync_all.py 整合；無 cron）",
             "情境壓力測試：大盤再跌 10/20/30% 對資產與質押維持率的衝擊。", False),
            ("national_fund_", "🏦 國安基金", ST_HIST,
             "無獨立排程（build_national_fund.py；由 drawdown_review 取精簡版）",
             "護盤機制與買超清單。護盤啟動與否屬政策面，非每日更新項目。", False),
        ],
    },
    {
        "file": "hub_performance.html",
        "placeholder": "__HUB_PERF__",
        "emoji": "📈",
        "title": "績效",
        "subtitle": "權威入口＝月度比較；其餘為不同切法，基準日不同不可混用",
        "items": [
            ("performance_monthly.html", "📈 投資績效｜月度比較", ST_OK,
             "07:00／22:00 regenerate_report.py",
             "★ 權威入口。月度報酬率以此頁為準，其他績效頁的數字不得與它混用來下結論。", True),
            ("mtd_performance.html", "📊 投資績效（本週／月）", ST_OK,
             "07:00／22:00 regenerate_report.py（固定檔名，每日重產）",
             "滾動視窗（本週／本月至今）口徑，用於短期追蹤，不用於月度結論。", False),
            ("performance_attribution_", "🧾 月度績效歸因", ST_OK,
             "07:00／22:00 regenerate_report.py（build_monthly_attribution.py）",
             "月度報酬拆解：資產配置貢獻 vs 選股／選基金貢獻，圖表版。", False),
            ("monthly_tracker.html", "📅 月度追蹤", ST_OK,
             "每月 1 日 09:00 wrappers/monthly_tracker.py（2026-12-01 失敗已於 12-03 修復）",
             "跨月資產、負債、淨值、配息、租金、薪資、淨現金流與被動覆蓋的逐月累積。12/01 失敗根因＝Moneybook 匯入檔已歸檔到 moneybook_cur，舊版只掃 moneybook_new；已修掃描目錄並改 rc 契約（資料未到不再判故障）。", False),
        ],
    },
    {
        "file": "hub_reports.html",
        "placeholder": "__HUB_REPORTS__",
        "emoji": "📅",
        "title": "週報與月報",
        "subtitle": "週報＝每週日 19:00；月報＝每月 1 日 18:30；徽章依最新檔基準日自動判定（非人工宣告）",
        "items": [
            ("monthly_report_", "📄 彙整月報", ST_OK,
             "每月 1 日 18:30 cron（0697548d3103 → monthly_report.py）",
             "★ 整月資產、現金流、配息、支出的彙整版。基準日顯示檔名日期，當月 1 日產出上月。", True, 45),
            ("weekly_report_", "📋 營運週報", ST_OK,
             "每日 07:00／22:00 sync_all.py → build_weekly_report.py（檔名帶產出日）",
             "每週營運摘要（12 章節），隨每日管線重產，非固定週更。", False, 10),
            ("dynamic_weekly_review_", "🔍 動態檢核週報", ST_OK,
             "每週日 19:00 cron（6a9babc90954，radar_evidence.py＋管線）",
             "動態規則檢核週報：配置權重／防守口徑逐字沿用 rebalance_eval，附行動清單。", False, 10),
            ("dynamic_monthly_review_", "📜 戰略月報", ST_OK,
             "每月 1 日 18:30 cron（0697548d3103）",
             "月度戰略檢討：配置偏移、策略複盤、雙情境與行動清單。", False, 45),
        ],
    },
    {
        "file": "hub_penetration.html",
        "placeholder": "__HUB_PENETRATION__",
        "emoji": "🔬",
        "title": "穿透與健檢",
        "subtitle": "資產底層長什麼樣、結構有沒有壞",
        "items": [
            ("penetration_report_", "📊 穿透分析", ST_OK,
             "07:00／22:00 regenerate_report.py（build_penetration_report.py）",
             "★ 權威入口。基金／ETF／保單穿透後的股債現金比例與重複持股。", True),
            ("structural_health_", "🏥 結構健檢", ST_OK,
             "每月 1 日 11:45 structural_health_push.py ＋ 每日 regenerate",
             "五桶配置、防守比例、集中度等結構性檢查。", False),
            ("industry_penetration_", "🖼 產業穿透圖（PNG）", ST_OK,
             "07:00／22:00 regenerate_report.py（industry_penetration.py）",
             "GICS 11 產業穿透後的實際曝險分布圖。", False),
            ("risk_factor_penetration_", "🖼 風險因子圖（PNG）", ST_OK,
             "07:00／22:00 regenerate_report.py",
             "風險因子（股市／利率／信用／匯率）曝險分解圖。", False),
        ],
    },
]


def _fdate_key(p: str) -> str:
    """檔名中的日期 → 可排序字串（與 build_dashboard.py 同規則）。"""
    m = re.search(r"(20\d{2})[-_]?(\d{2})(?:[-_]?(\d{2}))?",
                  str(p).replace("\\", "/").split("/")[-1])
    return (m.group(1) + m.group(2) + (m.group(3) or "31")) if m else "00000000"


def _latest(target: str) -> tuple[str, str]:
    """佔位符／固定檔名 → (實際檔名, 資料基準日 YYYY-MM-DD；推不出回 '—')。

    固定檔名（cost.html、mtd_performance.html…）直接回檔名，基準日以檔案 mtime 推。
    """
    if target.endswith((".html", ".png", ".md")):
        name = target
    else:
        prefix = target
        if prefix not in lc.PREFIX_RULES:
            raise KeyError(f"前綴未定義於 links_config.PREFIX_RULES：{prefix}")
        ext = lc.PREFIX_RULES[prefix][0]
        files = sorted(glob.glob(str(BASE / f"{prefix}*{ext}")), key=_fdate_key)
        if not files:
            raise FileNotFoundError(f"找不到檔案：{prefix}*{ext}（Hub 連結不可指向不存在的檔）")
        name = Path(files[-1]).name
    if not (BASE / name).exists():
        raise FileNotFoundError(f"找不到檔案：{name}（Hub 連結不可指向不存在的檔）")
    m = re.search(r"(20\d{2})-?(\d{2})-?(\d{2})", name)
    if m:
        return name, f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    mt = datetime.date.fromtimestamp((BASE / name).stat().st_mtime)
    return name, f"{mt.isoformat()}（檔案時間）"


def _badge(st: tuple) -> str:
    label, color, bg = st
    return (f'<span style="font-size:10px;font-weight:700;color:{color};'
            f'background:{bg};border:1px solid {color}55;border-radius:9999px;'
            f'padding:1px 8px;white-space:nowrap">● {label}</span>')


def render(hub: dict) -> str:
    cards = []
    for item in hub["items"]:
        target, title, st, how, desc, is_auth = item[:6]
        expect_days = item[6] if len(item) > 6 else None
        name, bdate = _latest(target)
        # 有宣告預期週期者 → 以最新檔基準日動態判定，避免「已停更」宣告漂移成錯誤資訊
        if expect_days is not None:
            try:
                _bd = datetime.date.fromisoformat(bdate[:10])
                _age = (datetime.date.today() - _bd).days
                if _age > expect_days:
                    st = ST_LATE
                    how = f"{how}｜最新檔已 {_age} 天未更新（預期 ≤{expect_days} 天）"
                else:
                    st = ST_OK
            except ValueError:
                pass
        auth = ('<span style="font-size:10px;font-weight:700;color:#fbbf24;'
                'background:rgba(251,191,36,.12);border:1px solid #fbbf2455;'
                'border-radius:9999px;padding:1px 8px;white-space:nowrap">★ 權威入口</span>'
                if is_auth else "")
        warn = ('<div style="margin-top:6px;font-size:11px;color:#f87171">'
                '⚠️ 此頁不是最新資料，請以徽章與基準日判斷。</div>'
                if st in (ST_HIST, ST_BROKEN, ST_OFF, ST_LATE) else "")
        cards.append(f"""      <div class="card" style="background:rgba(15,23,42,.75);border:1px solid #334155;border-radius:12px;padding:14px">
        <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
          <span style="font-weight:700;font-size:14px;color:#e2e8f0">{html.escape(title)}</span>
          {_badge(st)}{auth}
        </div>
        <div style="margin-top:6px;font-size:11px;color:#94a3b8">資料基準日：<b style="color:#cbd5e1">{bdate}</b>　檔案：<code style="color:#7dd3fc">{html.escape(name)}</code></div>
        <div style="margin-top:6px;font-size:12px;color:#cbd5e1;line-height:1.55">{html.escape(desc)}</div>
        <div style="margin-top:6px;font-size:11px;color:#64748b">更新方式：{html.escape(how)}</div>
        {warn}
        <div style="margin-top:10px"><a href="{html.escape(name)}" style="display:inline-block;font-size:12px;font-weight:700;color:#0f172a;background:#38bdf8;border-radius:8px;padding:6px 14px;text-decoration:none">開啟報表 →</a></div>
      </div>""")

    gen = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    return f"""<!DOCTYPE html>
<html lang="zh-Hant">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>龍九控股｜{html.escape(hub['title'])}</title>
<style>
  body{{margin:0;background:#0f172a;color:#f1f5f9;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,"Noto Sans TC",sans-serif}}
  .wrap{{max-width:960px;margin:0 auto;padding:18px}}
  .grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:12px}}
</style>
</head>
<body>
<div class="wrap">
  <div style="display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;margin-bottom:6px">
    <div style="font-size:20px;font-weight:800">{hub['emoji']} {html.escape(hub['title'])}</div>
    <a href="index.html" style="font-size:12px;color:#38bdf8;text-decoration:none">← 回儀表板</a>
  </div>
  <div style="font-size:12px;color:#94a3b8;margin-bottom:14px">{html.escape(hub['subtitle'])}</div>
  <div class="grid">
{chr(10).join(cards)}
  </div>
  <div style="margin-top:16px;font-size:11px;color:#475569;line-height:1.6">
    📌 本頁由 <code>build_hub_pages.py</code> 產生，請勿手改。<br>
    📌 歷史資料一律標示原始基準日與徽章，不假裝最新；生成器與原始報表全部保留，未刪除任何檔案。<br>
    產生時間：{gen}
  </div>
</div>
</body>
</html>
"""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="只驗證連結與基準日，不寫檔")
    a = ap.parse_args()

    bad = 0
    for hub in HUBS:
        try:
            body = render(hub)
        except FileNotFoundError as e:
            print(f"❌ {hub['file']}：{e}")
            bad += 1
            continue
        if a.check:
            print(f"✅ {hub['file']}：4 項連結全部存在")
        else:
            (BASE / hub["file"]).write_text(body, encoding="utf-8")
            print(f"✅ 已產生 {hub['file']}（{len(hub['items'])} 項）")
    if bad:
        print(f"❌ 共 {bad} 個 Hub 有缺檔，未寫入（fail-loud）")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
