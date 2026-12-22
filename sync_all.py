#!/usr/bin/env python3
"""sync_all.py — 龍九一鍵同步管線 v2（2026-08-24 檢討修正）
依序執行：資產驗證 → 日報 → 緊急應變 → 穿透 → 四源 → 同義欄位 → 一致性 → 再平衡/週報
v2 修正：①加入 asset_sync.py（同義欄位驗證，2026-08-24 血淚：漏欄位不抓）②輸出完整（非只 tail）③失敗即停
用法：python sync_all.py [date]
"""
import subprocess, sys, datetime, json
from pathlib import Path

def _validate_date_format(date_str):
    try:
        # Strict YYYY-MM-DD format check
        parsed_date = datetime.datetime.strptime(date_str, "%Y-%m-%d").date()
        # Round-trip check to ensure no partial matches like '2026-09-12extra'
        if parsed_date.strftime("%Y-%m-%d") == date_str:
            return date_str
    except ValueError:
        pass
    return None


BASE = Path(__file__).resolve().parent

# 2026-10-08 SEC-P0-20261008：個資／帳務檔案會落入的暫存目錄 —— 單一清單（清理與測試共用同一份，
# 避免「腳本實際解壓到 tmp_mb_extract/ 但清單只列 moneybook/」＝整條防線失效）。
CLEANUP_DIRS = ("moneybook_tmp", "moneybook", "mb_tmp", "tmp_mb", "tmp_mb_extract")


def cleanup_sensitive_dirs(base: Path = BASE) -> list:
    """移除所有已知的 Moneybook 暫存目錄（含身分證欄位者曾被 commit 進 git）。

    回傳實際被移除的目錄名單；由 pii_guard.py --lifecycle 以假目錄驗證同一支實作。
    """
    import shutil

    removed = []
    for name in CLEANUP_DIRS:
        p = Path(base) / name
        if p.exists():
            try:
                shutil.rmtree(p)
                removed.append(name)
                print(f"🧹 已清理個資目錄 {name}/（含個資欄位，勿 commit）")
            except Exception as e:
                print(f"⚠️ 清理 {name}/ 失敗: {e}")
    return removed


def run(label, cmd, timeout=300, stop_on_fail=True):
    print(f"\n=== {label} ===")
    try:
        r = subprocess.run(cmd, shell=True, cwd=str(BASE), capture_output=True, text=True, timeout=timeout)
        out = (r.stdout or "").strip()
        err = (r.stderr or "").strip()
        # 印出關鍵輸出（成功/失敗標記）
        for line in (out or "").splitlines()[-3:]:
            if any(k in line for k in ["✅", "❌", "⚠️", "同步", "一致", "完成", "記憶已寫入"]):
                print("  " + line.strip()[:100])
        if r.returncode != 0:
            for line in (err or "").splitlines()[-2:]:
                print("  ⚠️ " + line.strip()[:100])
            if stop_on_fail:
                print("⛔ 失敗中止（後續步驟未執行）")
                return False
        return r.returncode == 0
    except Exception as e:
        print(f"❌ {e}")
        return False

def run_steps(steps, base=None, timeout=300):
    """依序執行步驟清單，回傳 (ok, 已執行步數)。

    steps 元素可為 (label, cmd) 或 (label, cmd, "advisory")：
      · 一般步驟失敗 → ok=False 並中止（既有 fail-closed 語意，不變）。
      · advisory 步驟（2026-12-02 使用者裁決：TWR 一致性顧問模式）→ 一律不設 ok=False、
        不中止；只有子步驟以 rc=3 宣告 P0 時才中止。
    抽成函式是為了讓測試能直接餵合成步驟，證明「WARN 不阻斷、一般失敗仍阻斷」。
    """
    ok = True
    ran = 0
    for step in steps:
        label, cmd = step[0], step[1]
        mode = step[2] if len(step) > 2 else ""
        ran += 1
        if mode == "advisory":
            from tools.advisory_step import run as run_advisory
            res = run_advisory(label, cmd, base=base or BASE, timeout=timeout)
            if res["p0"]:
                ok = False
                break      # 只有 P0 才中斷（P0 程序）
            continue       # 顧問式：WARN 只記錄，不影響 ok
        if not run(label, cmd):
            ok = False
            break          # 失敗即停（避免在錯誤資料上繼續）
    return ok, ran


def main():
    if len(sys.argv) > 1:
        today_arg = sys.argv[1]
        today = _validate_date_format(today_arg)
        if today is None:
            print(f"❌ 無效的日期參數 '{today_arg}'. 請使用 YYYY-MM-DD 格式 (例如: 2026-09-12).")
            sys.exit(2)
    else:
        today = datetime.date.today().strftime("%Y-%m-%d")

    print(f"🔁 龍九一鍵同步 v4（{today}）")
    # v4 檢查 0：儀表板模板硬編碼檢查（2026-08-25：改口徑後 index_template.html 殘留舊值 → 儀表板顯示舊數字）
    # ⚠️ 2026-08-29：勿把「rep dict 錨點值」（35,583/63,027/2,723,839 等）加入此清單 —
    #     模板保留錨點是 build_dashboard 替換機制的正常設計，含錨點≠殘留；
    #     殘留檢查應針對「產出檔 index.html」（見「儀表板產出驗證」步驟）
    try:
        _tpl = (BASE / "index_template.html").read_text(encoding="utf-8")
        _stale = ["152,781", "141,958", "73,137", "27,319", "156,835", "151,958", "143.9%", "144%", "800,272"]
        _hits = [s for s in _stale if s in _tpl]
        if _hits:
            print(f"  ⚠️ index_template.html 殘留舊口徑硬編碼: {_hits} — 儀表板會顯示舊數字，請修正 template（改 monthly_expense 後必查）")
        else:
            print("  ✅ 儀表板模板無舊口徑硬編碼")
    except Exception as e:
        print(f"  ⚠️ 儀表板模板檢查失敗: {e}")
    # v3 自動修復 1：snapshot.date 同步為 today（2026-08-25 血淚：date 停在 8/24 → four_source 檢查舊日期 → 假失敗）
    # INC-20261106-01（裁決①）：同時寫入 report_base_date（正式語義）。兩者皆僅代表報告基準日。
    try:
        sp = json.loads((BASE / "snapshot.json").read_text(encoding="utf-8"))
        _rb_old = sp.get("report_base_date")
        if sp.get("date") != today or _rb_old != today:
            old = sp.get("date")
            sp["date"] = today
            sp["report_base_date"] = today
            (BASE / "snapshot.json").write_text(json.dumps(sp, ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")
            print(f"  🔧 snapshot.date {old} → {today}｜report_base_date {_rb_old or '?'} → {today}")
    except Exception as e:
        print(f"  ⚠️ snapshot.date 修復失敗: {e}")
    # 2026-08-31 血淚：total_assets 必須 = 保險+證券+基金+現金 動態重算（禁止差額法 — 上次只加現金差額漏 sec/fund → 穿透檢查抓「總資產不一致」）
    # 手動改 snapshot 後跑 sync_all 也會自動校正
    try:
        sp2 = json.loads((BASE / "snapshot.json").read_text(encoding="utf-8"))
        _ta = (sp2.get("insurance_total", 0) or 0) + (sp2.get("securities_total_market_value", 0) or 0) \
            + (sp2.get("fund_market", 0) or 0) + (sp2.get("cash_total", 0) or 0)
        if abs((sp2.get("total_assets", 0) or 0) - _ta) > 1:
            _old_ta = sp2.get("total_assets")
            sp2["total_assets"] = _ta
            (BASE / "snapshot.json").write_text(json.dumps(sp2, ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")
            print(f"  🔧 total_assets 自動重算 {_old_ta:,} → {_ta:,}（= ins+sec+fund+cash）")
    except Exception as e:
        print(f"  ⚠️ total_assets 重算失敗: {e}")
    # （2026-08-27：gen_emergency_*.py 已刪除，此自動建立邏輯移除；緊急應變僅 emergency_1330.py）
    steps = [
        # 2026-09-12 新增（INC-156）：致命類靜態閘門 — F821 未定義名稱／F823 先用後賦值／
        #     F811 重複定義／F601 重複 dict key。血淚：同日全庫掃描 341 筆中僅 7 筆會炸，
        #     但 run_daily.py 的 `intel_text`、`timedelta` 遮蔽、`monthly_income` 重複 key
        #     全靠人工看才發現；此步讓它們在產報前就被自動擋下。
        ("靜態閘門", "python static_gate.py"),
        # 2026-11-20 INC：產線自鎖防再發 —— 先自己 commit 再呼叫 auto_push 必須帶 --baseline，
        #   否則 auto_push 把自家 commit 誤判為陌生 commit → rc=3，留下毒藥 commit 連累下一個 job。
        ("auto_push baseline 守門", "python tools/check_auto_push_baseline.py"),
        # 2026-11-22 INC：canonical indent 漂移（schedule_events 被寫成 indent=1，連 6 天擋住 22:15/22:38 commit）
        ("JSON canonical indent 守門", "python tools/check_json_canonical.py"),
        # 2026-10-08 SEC-P0-20261008：負向閘門 —— 敏感匯出檔（Moneybook CSV／加密 ZIP／分析 JSON）
        #  或 .env 內敏感值不得出現在 Git index；命中即 FAIL（fail-closed，擋住後續推送）。
        ("敏感檔禁入 index", "python pii_guard.py --index"),
        # 2026-10-08 SEC-P0：防線自測（三層驗證語義／Excel 遮罩／加密 ZIP 分類／中文檔名 percent-encoding／
        #  lifecycle）＋MB 匯入契約 5 個 case（ZIP 能讀／純 CSV 能讀／新舊並存選新／不落地／cleanup 後契約仍成立）
        ("PII 防線自測", "python pii_guard.py --selftest"),
        ("MB 匯入契約測試", "python mb_source_selftest.py"),
        # 2026-09-15 INC-187：門檻單一真值檢查（SoT 完整性 + 消費端引用 + 舊門檻字面殘留）
        # 2026-09-22 INC-238：此步改 --sot-only（不含日報渲染行比對）—— 渲染行比對讀的是
        #     磁碟上的日報檔，排在產報之前等於拿「上一輪日報」對「本輪 snapshot」，
        #     基金群組值一變動就必假失敗（且訊息誤導成「疑似又用反推」）。
        ("門檻SoT檢查", "python check_thresholds.py --sot-only"),
        ("同義欄位驗證", "python asset_sync.py"),
        # 2026-11-24 血淚：11/24 收盤價套用只更新了頂層 holdings／total_market_value 與 4 個別名，
        #   securities.holdings 鏡像、securities_market_value／securities_current、unrealized_pnl
        #   全部停在 11/23 → 證券閘門 ③⑤⑥ FAIL、asset_diff 頁仍顯示舊證券 2,365,710。
        #   修法：① resync_aliases 以 holdings 為真值全量派生（--fix --quiet：無事完全靜默，可 cron 用）；
        #        ② 證券閘門 fail-closed，明細與總額不同步時在此擋下，不進入日報。
        ("派生欄位自動校正", "python tools/resync_aliases.py --fix --quiet"),
        ("證券一致性（六條）", "python scripts/check_securities_integrity.py"),
        # 2026-12-21 使用者裁決：外幣部位匯率要「更新最新＋列入管控＋每日更新」。
        #   fx_rates 過去是某次平台截圖手動反推、無人更新（USD/JPY 停在 12/04、保單 basis 11/16）。
        #   本步＝snapshot.fx_rates 唯一寫入者（Yahoo TWD=X／JPY=X），抓不到不擋但過期 >5 天 fail-closed。
        ("匯率每日更新（USD/JPY）", "python tools/fx_daily_update.py"),
        # 2026-12-21 血淚（CIO 18:30 審查抓到）：質押池燈號（data/pledge_pool_daily.json）只有
        #   pledge_maintenance_alert 自己會寫，sync_all 沒跑 → 14:xx 更新 NAV 後 UI/CIO 讀到
        #   12/17 舊池值（11,357,756／LTV 51.95，真值 11,480,569／51.39）。
        #   以 --json 重算（寫檔、不推播、不動 state），讓任何資料更新後池燈號即時同源。
        ("質押池燈號重算（不推播）", "python pledge_maintenance_alert.py --json"),
        ("日報", "python run_daily.py"),
        # INC-238：日報渲染行比對搬到產報之後（此時檔案才是本輪輸出）
        ("日報口徑閘門", "python check_thresholds.py --report-only"),
        # 2026-09-02 血淚：緊急應變曾必須在穿透報告「之後」執行 — emergency_1330.py 讀的是
        # snapshot.penetration.actual_pct 快取，穿透報告才寫入；順序反了會用到上一輪舊值。
        # ── 2026-10-15 使用者裁決 B（TD-20261015-05）──
        #   緊急應變自 sync_all 主流程「分離」，不再列為本清單步驟。原因：emergency_1330.py 內部
        #   三步（regenerate_report 600s ＋ asset_diff_monitor 60s ＋ daily_deploy 600s）最壞合計
        #   ~1,260s，遠超本清單外層 timeout=300s → 每次 sync_all 必在該步逾時中止，讓後續四源
        #   同步／一致性／再平衡／週報全部沒跑（2026-10-15 實踩）。
        #   獨立觸發（保留應變能力）：`python emergency_1330.py`（原 cron 排程 13:00 台股／21:00 美股）。
        #   ⚠️ 獨立執行前仍須先跑 `python build_penetration_report.py`，否則會讀到上一輪穿透快取。
        ("穿透報告", "python build_penetration_report.py"),
        # 2026-11-19 血淚：緊急應變頁是 13:00 盤中快照，盤後真值一動（收盤覆蓋／基金淨值／
        # 保單／MB 匯入）check_penetration_consistency 就判「緊急應變 缺少真值」→ 擋在
        # 10/30 步，後續 20 步全不跑。當天連擋三次、每次手改數字（patch over patch）。
        # 改為：這裡用 snapshot 真值重建該頁穿透卡片（冪等，無檔則 exit 0）。
        ("緊急應變穿透對齊", f"python refresh_emergency_pen.py {today}"),
        ("四源同步", "python four_source_sync.py"),
        ("同義欄位複驗", "python asset_sync.py"),
        # 2026-12-10：cash_runway 原為 11/16 一次性人工值、無產生器 → 現金一變就過期
        #   （12/10 顯示可動用 1,194,919／7.5 個月，真值 1,324,388／8.3 個月）。
        #   改為派生：unrestricted_cash ÷ monthly_expense，在一致性檢查前寫回（idempotent）。
        ("現金跑道派生", "python derive_cash_runway.py --write"),
        ("一致性檢查", f"python check_penetration_consistency.py {today}"),
        # 2026-11-18 使用者核准：四頁期末總資產必須相等（fail-closed）
        #   血淚：MTD 頁停在 11/17 口徑 26,434,546，儀表板 25,970,345，差 464,201，
        #   而 sync_all 全綠（因為它根本沒重產 MTD）。此後任一頁漂移即在此擋下。
        ("四頁總資產一致", f"python tools/check_total_consistency.py --date {today}"),
        # 2026-10-07 卡②（使用者裁決）：美元曝險 advisory 硬性防呆閘門 —
        #   即使 prompt 未被遵守、或哪個模組忘了吃 advisory_only，產出檔只要出現
        #   「美元曝險＋資產調整指令」即 FAIL，擋住後續 commit/push。非 advisory 時自動 SKIP。
        ("美元曝險advisory閘門", f"python check_usd_advisory.py {today}"),
        # 2026-09-06：雷達週計畫重產 — institutional_flow.py 更新 radar_state.weekly_plan
        #     （行動儀表板 JS 即時讀取）。血淚：rotation_engine 修正後沒人重跑 → weekly_plan 殘留舊建議
        #     （「乾粉優先醫療」），使用者抓包；加此步驟確保 sync_all 後行動儀表板與引擎同步
        # 2026-09-29 INC-252：本步原排在「再平衡報告／再平衡儀表板」之後 → 這兩張表永遠吃到
        #     前一天的 weekly_plan（實測 22:06 產出的再平衡儀表板仍寫「現金 3.4%／乾粉 18.5萬」，
        #     而 22:07 產出的 index 已是 2.6%／119,182）→ 前移到所有消費端之前（單一來源、無時序競態）。
        ("雷達週計畫重產", "python institutional_flow.py"),
        # 2026-09-21 治本（INC-234）：雷達資金流更新後必須重算產業輪動建議，並以守衛驗證
        #     ① 建議依據的雷達時間 == 現行 radar_state.sector_flow.generated_at（不得落後）
        #     ② 產業現況不得全為 0（防呼叫端誤傳整份 snapshot → 全部算成最大缺口）
        #     血淚：9/21 金融資金分數停在 9/20 的 -3，被誤列「避開」；日報/儀表板/LLM 全複述。
        #     （institutional_flow.py 內部已在算完 sector_flow 後就地重算，此步純守衛）
        ("產業輪動一致性", "python check_rotation_freshness.py"),
        # 2026-11-01 P0（22:40 收工檢查 3 FAIL 根因）：更新現金真值後，衍生區塊
        #     snapshot.coast_fi_engine（pccr／跑道／FI 缺口）與退休規劃頁沒人重算 →
        #     verify_ficriteria 54 PASS / 3 FAIL（PCCR 實收、跑道天數、條圖尺標）。
        #     血淚：sync_all 過去只到「四源同步／儀表板／週報」，coast_fi 不在清單裡；
        #     任何一次 cash/房租/配息變動都會留下舊衍生值，直到有人手動跑 --write。
        #     修法：把引擎與頁面納入主流程（單一寫入者），並在最後以驗證器 fail-closed。
        ("FI 引擎重算（pccr／跑道）", "python coast_fi_engine.py --write"),
        ("退休規劃頁", "python build_retirement_plan.py"),
        ("再平衡報告", "python build_rebalance_report.py"),
        # 2026-08-29：再平衡儀表板（雷達+政策面+本週投資計劃）— 之前 sync_all 漏跑，導致雷達更新後儀表板舊
        ("再平衡儀表板", "python build_rebalance_dashboard.py"),
        # 2026-12-09：這四頁原本只在早上 07:00 cron 產一次，13:00 真值更新後就停在早上數字
        #   （使用者要求「全面檢查未同步資料」時抓到 rebalance_eval／structural_health／
        #    performance_attribution／drawdown_review 仍顯示 25,778,673）。
        ("再平衡評估頁", "python build_rebalance_eval_html.py"),
        ("結構健檢", "python build_structural_health.py"),
        ("績效歸因", "python build_monthly_attribution.py"),
        ("本月跌幅檢討", "python drawdown_review.py"),
        # 2026-12-09 血淚：以下四支產生器從未納入 sync_all → 首頁的「CEO 儀表板／審計儀表板／
        #   決策卡」連結停在 12/04、Hub 中繼頁停在 12/06（使用者抓到「有未同步的頁面」）。
        #   全部排在「儀表板注入」之前，build_dashboard 才能解析到當日檔名。
        ("CEO 儀表板", "python build_ceo_dashboard.py"),
        ("審計儀表板", "python build_audit_dashboard.py"),
        ("決策卡（美元）", "python build_currency_beta_card.py"),
        ("Hub 中繼頁（4 個）", "python build_hub_pages.py"),
        ("保險頁", "python build_insurance_page.py"),
        ("BB&D 2.0 策略頁", "python build_bbd2_page.py"),
        ("儀表板注入", "python build_dashboard.py"),
        # 2026-12-09 血淚：Pages allowlist 只從「首頁引用」自動展開，hub 內才連到的頁
        #   （如 structural_health_YYYYMMDD.html）不會進站 → 線上 404（repo 內有檔）。
        #   每次產完頁面就重算 allowlist，並在 build_pages_site 步驟 fail-loud 驗證。
        ("Pages allowlist 展開", "python scripts/gen_pages_allowlist.py"),
        # 2026-08-29 v4：雷達資料同步驗證（radar_state.json 存在 + 政策面非空 + 三處產出含雷達結論）
        #     血淚：institutional_flow.py 讀 policy_notes 用 .get("內容") 但結構是新聞dict → 政策面空白沒人發現
        ("雷達同步驗證", "python -c \"import json; r=json.load(open('radar_state.json',encoding='utf-8')); pn=r.get('policy_notes') or {}; assert any(str(_k).startswith('新聞') for _k in pn) or pn.get('原油綜合判斷'), '❌ radar_state.policy_notes 空白'; sig=r.get('signals') or {}; assert sig, '❌ radar_state.signals 空白'; print('✅ 雷達資料完整（signals', len(sig), '項 + 政策面', len(pn), '筆）')\""),
        # 2026-08-29：產出後驗證 index.html 無配息舊值殘留（build_dashboard rep dict 漏替換防呆）
        # 清單 = 配息口徑舊值 + 穿透卡五桶舊市值 + 保單A舊值 + 當月已收舊值（8/29 血淚全量盤點）+ 監控卡片合計舊值
        # ⚠️ 2026-08-29 v2 血淚：JS 內硬編碼 fallback（Script 6 入帳清單 ['房租已收', 78000] / || 62969）不在 rep dict 範圍 —
        #     build_dashboard 只 rep HTML 顯示值，JS 陣列內的數字是獨立硬編碼！驗證清單必須同時含「JS 內舊值」（78,000/62,969）
        # 2026-09-20（INC-221）：邏輯抽成 check_dashboard_stale.py（單一入口）—— 原內嵌比對分不清
        #     「活的顯示值」與「引用的歷史文字」，9/16 CIO 審查全文（<details class="cio-old">／JS 註解離線快照）
        #     內的『可動用 772,607』被誤判殘留，sync_all 最後一步中止（實為假陽性，其餘步驟全過）。
        #     排除僅限「不渲染／已歸檔」區塊（HTML/JS 註解、cio-old），<script> 內的 JS 硬編碼仍照掃（不放寬）。
        ("儀表板產出驗證（舊值殘留，排除註解/cio-old 歸檔區）", "python check_dashboard_stale.py"),
        # 2026-08-29 v3 血淚：儀表板 HTML 巢狀結構檢查（4 處 <div style="width:N%"</div> 缺 > → 手機瀏覽器吞掉後 3 分頁；
        #     正則標籤平衡抓不到巢狀錯誤，需 HTMLParser 嚴格追蹤開閉順序）
        ("儀表板結構檢查", "python check_dashboard_structure.py index.html"),

        # 2026-08-27：共享渲染組件自測（report_components 異常 → 報表數字不一致）
        ("組件自測", "python -c \"from report_components import render_health_score; import json; print('✅ 組件正常 健康度', render_health_score(json.load(open('snapshot.json',encoding='utf-8')))['分數'])\""),
        ("股災壓力測試", "python build_stress_report.py"),
        # 2026-11-18 血淚：MTD 與月報過去不在 sync_all 清單 → 改 snapshot 後這兩頁永遠停在舊真值
        #   （實例：11/18 真值 total_assets 25,970,345，MTD 頁仍顯示 26,434,546，差 464,201；
        #    使用者直接抓到「本月績效跟資產變化有差異」）。兩者都是最常看的績效頁，
        #   納入主流程，排在儀表板之後（讀同一份 snapshot，不做第二次寫入）。
        ("本月績效（MTD）", "python build_mtd_report.py"),
        ("月報", "python build_performance_monthly.py"),
        ("週報", "python build_weekly_report.py"),
        # 2026-12-09 血淚：月度追蹤不在此清單 → 使用者直接看到「龍九控股 · 月度追蹤 12 月未更新」
        #   （頁面停在 12/03 的真值）。同一份 snapshot／asset_diff_history，排在月報之後。
        ("月度追蹤（近 6 個月）", "python monthly_tracker.py"),
        # 2026-11-01 P0：把 FI 驗證器納入主流程（fail-closed）——衍生值與頁面漂移
        #     在產報當下就被擋下，而不是等到 22:40 收工檢查才發現（每天多一輪人工）。
        ("FI 驗證器（fail-closed）", "python tools/verify_ficriteria.py"),
        # 2026-12-10 事故：db 32 天滾動窗缺月初列 → 11 月期初被當成 11-09，帳面漏計 -481,514
        #   （月份統計顯示 -577,777，實際 -1,059,291）。修法＝月底真值 fallback；
        #   此步 fail-closed，確保「期初基準」不會再靜默偏移，且月份統計與績效頁同值。
        ("月底基準口徑（fail-closed）", "python tools/verify_monthend_basis.py --quiet"),
        # 2026-12-02 使用者裁決（TWR Consistency Advisory Mode）：
        #   日報「本月累積報酬率」與績效頁 TWR 的估值日／數值一致性＝顧問式檢查，
        #   排在最後一步、WARN 只回報不阻斷（不得因一般頁面時點差異中斷產線）；
        #   只有 P0（核心真值讀不到／計算無法執行）才中斷。
        ("本月TWR一致性（顧問式・不阻斷）",
         "python scripts/check_twr_consistency.py --advisory", "advisory"),
    ]
    ok, _ran = run_steps(steps)
    # 2026-09-22 INC-238：步驟數改為動態（原寫死「10 步驟」，實際已 20 步 → 每次輸出都說謊）
    print(f"\n{'✅ 全部完成' if ok else '⚠️ 有步驟失敗（見上）'}（{_ran}/{len(steps)} 步驟）")

    # 2026-08-31 血淚：Moneybook 解壓目錄含身分證欄位（曾被 commit 進 git！）→ 每次同步後強制清理
    # 2026-10-08 SEC-P0-20261008：清單抽成 CLEANUP_DIRS 單一實作，並由 pii_guard.py --lifecycle 驗證
    cleanup_sensitive_dirs()

    return 0 if ok else 1

if __name__ == "__main__":
    sys.exit(main())
