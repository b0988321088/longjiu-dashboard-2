# Longjiu Live Data Bundle — L0 規格（v1.0 草案）

狀態：**僅規格與 Diff，尚未落地**。正式區零變動（見 §9 指紋證明）。
沙盒：`C:\Users\bot\Desktop\longjiu_l0_sandbox`

---

## 1. 目的

把已經在跑的 8 個引擎輸出，收斂成**單一** `data/live_bundle.json`，前端一次 fetch 即可取得
全部最新值，不必等 07:00 全量重建，也不必為每個區塊各寫一段 fetch。

不做：真串流（WebSocket/SSE）、不新增排程、不發布 810 個 data/*.json。

## 2. 8 個 domain 來源（L0-A 盤點結果）

| domain | 來源檔（挑最新） | source_as_of 取自 | max_lag | payload 大小 |
|---|---|---|---|---|
| macro | `macro_regime_YYYY-MM-DD.json`（repo 根，共 108 檔） | 檔內 `date` | 2 天 | 1,869B／7 keys |
| drawdown | `data/drawdown_YYYY-MM.json` | `period.end` | 5 天 | 885B／9 keys |
| twr | `data/twr_consistency_YYYY-MM-DD.json` | `canonical.asof` | 2 天 | 493B／7 keys |
| dis | `data/dis_status_YYYY-MM-DD.json` | 各來源估值日取**最舊** | 2 天 | 1,341B／6 keys |
| radar | `radar_state.json`（repo 根） | `last_run` 日期 | 3 天 | 4,706B／9 keys |
| valuation | `data/fund_nav_YYYY-MM-DD.json` | 各帳戶 NAV 日取**最舊** | 2 天 | 1,813B／8 keys |
| verifier | `data/verifier_heartbeat.json` | `last_run_at` | 1 天 | 505B／14 keys |
| penetration | `snapshot.json` ＋ `data/fund_holdings.json` | `penetration.updated_at` | 2 天 | 2,062B／11 keys |

未納入（`excluded`，只寫理由、不含資料）：
`fund_nav_duplicate`（已由 valuation 涵蓋）、`instrument_archive`（非儀表板需求）、`llm_cache`（含模型原始輸出）。

## 3. 資料契約

```jsonc
{
  "schema_version": "1.0",
  "producer": "tools/live_bundle.py",
  "bundle_generated_at": "2026-12-06T23:08:54+08:00",  // 產生時間
  "bundle_date": "2026-12-06",
  "summary": { "domains_total": 8, "ok": 6, "stale": 2, "expired": 0,
               "missing_or_error": 0, "alert_count": 1 },
  "domains": {
    "<name>": {
      "label": "資料完整性",
      "status": "ok|stale|expired|missing|error",
      "source_as_of": "2026-12-01",   // ★ 原始資料日，不是產生時間
      "generated_at": "2026-12-06",   // 該檔自身標記的產生時間（若有）
      "lag_days": 5, "max_lag_days": 2,
      "source_files": ["data/dis_status_2026-12-06.json"],
      "payload": { ... }              // 白名單欄位
    }
  },
  "alerts": [ { "level": "warn|alert", "domain": "dis", "code": "STALE", "message": "..." } ],
  "excluded": [ { "domain": "...", "reason": "..." } ]
}
```

### 3.1 generated_at ≠ source_as_of（鐵則）
`bundle_generated_at` 只代表「我什麼時候跑」。真正的資料日期一律放在 `source_as_of`。
`dis` 與 `valuation` 的 `source_as_of` 取**最舊**來源日（最弱環節），因此今天的結果是
`dis=2026-12-01`、`valuation=2026-12-03` —— 即使 22:38 重跑，也不會變成 12/06。
前端必須顯示 `source_as_of`，不得只顯示 `bundle_generated_at`。

### 3.2 狀態判斷
```
lag = bundle_date - source_as_of（日）
ok      : lag <= max_lag
stale   : max_lag < lag <= 3 × max_lag
expired : lag > 3 × max_lag
missing : 找不到來源檔（FileNotFoundError）
error   : 解析失敗或欄位缺失（附 error 字串）
```

### 3.3 payload 白名單（不整包複製引擎檔）
- macro：燈號、主觸發（US30Y／VIX／說明）、輔助因子（匯率／黃金／原油／10Y-2Y）、
  情境評分前 3、硬性約束、風險敘述（截斷 300 字）。
  **`科技穿透曝險` 不採用**（macro 檔為 14.0，snapshot 真值 13.7）→ 列入 `deprecated_fields`，
  前端若需此數，一律讀 penetration。
- dis：report_base_date、status、layers、reasons、market_conclusion_allowed、items（逐來源估值日）。
- valuation：date、fx_usd_twd／fx_date、各帳戶 diff_pct、total（含 uncovered）、NAV 明細（含每檔 nav_date）。
- penetration：updated_at、targets、actual_pct／actual_twd、gaps、衛星、在途、待確認應收、總資產、
  持股層（若 repo 有 `holdings_penetration` 則附 top holdings，缺則省略、不算失敗）。

## 4. 失敗處理與 exit code

| rc | 意義 | 行為 |
|---|---|---|
| 0 | 至少一個 domain 可用、無 missing/error | 原子替換正式檔 |
| 1 | 有 domain missing 或 error | **仍替換**（其餘 domain 可用），前端看到紅燈 |
| 2 | 8 個全數失敗 | **不替換**，另存 `live_bundle.failed.json`，保留上次成功版 |
| 3 | 輸出命中安全樣式（保單號／身分證／12–16 位帳號） | 拒絕寫檔、不留暫存 |
| 4 | `--repo` 不存在 | 立即中止，不產生任何檔案 |

## 5. 原子寫入與回退

1. `tempfile.mkstemp(dir=目標目錄, prefix=".live_bundle.")` 寫入
2. `flush()` ＋ `os.fsync()`
3. `os.replace(tmp, path)` —— 同分割區原子替換
4. 失敗路徑 `finally` 一律刪除暫存檔（測試 7 驗證無殘留）
5. 另寫 `live_bundle.receipt.json`（sha256、bytes、generated_at、summary）供驗收比對

## 6. 安全邊界

- **白名單常數** `ALLOWED_DOMAINS`（8 個），程式不掃描 `data/` 目錄 → 不可能不小心發布其他 JSON
- payload 逐欄挑選，不複製整檔；不含帳號、保單號、身分證
- 寫檔前掃描 `QL\d{8}`、`[A-Z][12]\d{8}`、12–16 位純數字；命中即 rc=3
- Pages 發布不需手改 allowlist：`gen_pages_allowlist.py` 掃 `fetch('...')`，
  前端一旦引用 `data/live_bundle.json`，重新產生 allowlist 就會納入（＋1 行）

## 7. 前端接線（L0 只提案，不改）

- 單次 fetch：`data/live_bundle.json?_t=Date.now()`，`cache:'no-store'`
- **路徑必須是字面值**：`gen_pages_allowlist.py` 只掃到 `fetch('...')` 的字面引用；
  寫成 `fetch(BASE + '/data/...')` 會漏收 → 線上 404（實測驗證：改成字面後
  `data/live_bundle.json` 確實出現在 allowlist、且不列 MISS）
- 失敗 → `.catch(function(){})`，**保留既有 HTML 烤版**，不顯示錯誤、不清空
- 顯示「bundle 產生時間」＋「各 domain 實際資料日」＋狀態燈（綠／黃／紅）
- 本輪**不動任何既有數字**，只新增一條新鮮度列（掛在 `#pen-card` 之前）
- Diff：`patches/index_live_freshness.patch`（+50 行、−0 行，單一 insertion）

## 8. 排程（不新增）

沿用既有：13:00（盤中）、21:30（美股開盤前）、22:38（收尾提交）各執行一次
`python tools/live_bundle.py`。不新增 cron、不新增背景服務。

## 9. 正式區零變動證明

- 執行前 `HEAD` = `c1be31b28bb735ef44192a671dc5c1063e436055`
- 執行後 `HEAD` = `c1be31b28bb735ef44192a671dc5c1063e436055`
- `git status --porcelain | sha256sum` 執行前後同為 `8ef706a8853971…`
- 4 個 untracked 檔（daily_intel_report、dis_status、fund_nav、twr_consistency）mtime 為 07:00–22:01，
  全為既有產線產物，非本輪生成
- 本輪所有產出只在 `C:\Users\bot\Desktop\longjiu_l0_sandbox`

## 10. 盤點時發現的既有問題（不修，只記錄）

1. **macro 的 `科技穿透曝險` 是 14.0，snapshot 真值 13.7** → bundle 已列為 `deprecated_fields`，
   避免兩個數字同時上首頁。根因是 macro 檔在 snapshot 更新前產生。
2. **dis 判定 L2_financial = BLOCKED**（安聯保單估值日 12-03、第一金 12-01），
   目前首頁看不到這個狀態 → 這正是 bundle 要解決的「有算但沒回流」。
3. **valuation 覆蓋差 −13.99%**（安聯B 未覆蓋 1,254,824）→ 前端若顯示估值卡片必須同時揭露。
4. **`gen_pages_allowlist.py` 只認字面 fetch**：變數拼接會漏收 → 永久 404（已於 §7 修正提案）。

## 11. 待裁決（L1 進場前）

1. 是否接受 `stale` 仍替換（rc=0）——目前設計是「可用就上、紅黃燈自己說話」
2. penetration 是否納入持股層（+約 1.2KB，但可讓儀表板直接顯示台積電 5.1%）
3. 前端接線範圍：本輪只提議新鮮度列；4 個高價值區塊接管留 L1

---

# L1-A 追加（2026-12-07 裁決後）

## A1. 裁決落地

| 裁決 | 實作 | 驗證 |
|---|---|---|
| 1. stale 允許替換，但必須標示 | 狀態 `stale`＋`lag_days`＋前端黃燈 | 測試 4（前端）、測試 1（bundle） |
| 1. missing/error 不得無聲清除 | `_load_prev()` 讀上次成功 bundle；失敗 domain 保留 `payload`，標 `payload_origin:"last_known_good"`＋`payload_source_as_of`；無舊資料則 `unavailable`、`payload=null` | 測試 12、13 |
| 2. 公開 bundle 排除持股層 | `_penetration()` 不再 import `holdings_penetration`，`source_files` 只留 `snapshot.json` | 測試 14（含模擬正式區有引擎的情況） |
| 3. 前端只做新鮮度列 | index 只加 2 行 script 標籤，邏輯全在 `assets/live_freshness.js` | 前端測試 12 條 |

## A2. 前端契約（assets/live_freshness.js）

- 單次 `fetch('data/live_bundle.json?_t=' + Date.now(), {cache:'no-store'})`（字面路徑，allowlist 才掃得到）
- 只寫入 `#live-freshness`（`#pen-card` 之前），**不動任何既有數字節點**
- 顯示：bundle 產生時間、8 個 domain 的 `source_as_of` 與落後天數、狀態顏色
- DIS：`status=BLOCKED` 或 `L2_financial=BLOCKED` → 紅框，列各來源估值日（第一金 2026-12-01、安聯 2026-12-03）＋「市場結論暫停發布」
- Valuation：`diff_pct <= -5` → 黃框，列覆蓋差、未覆蓋金額 1,254,824、安聯 B 覆蓋率 47%，明說「是估值完整性問題，不只是過期」
- 失敗（404／壞 JSON／schema 不符）→ 靜默，保留烤版
- 冪等：重複呼叫只覆寫同一個 `#live-freshness`
- bundle 自身超過 1 天 → 顯示「此 bundle 已 N 天未更新」

## A3. Diff（L1-A）

- 新增 `assets/live_freshness.js`（9.3KB）
- 修改 `index.html`：**+2 行、−0 行**（單一 `<script defer>`）
- allowlist 自動增加 2 筆：`assets/live_freshness.js`、`data/live_bundle.json`（實測無 MISS）
- `tools/live_bundle.py`：持股層移除、last-known-good 回退、`summary.last_good_used/unavailable`
- schema：新增 `payload_origin`（必填）、`payload_source_as_of`、`payload_source_bundle_at`、summary 兩個計數

## A4. 實測

- bundle：**19,169 bytes**（L0 為 20,164；移除持股層 −995B）
- Python 測試：**14 PASS / 0 FAIL**
- 前端測試（Node）：**12 PASS / 0 FAIL**
- 正式區 `HEAD` 與 `git status` 指紋前後一致（見 §9）
