# 部署紀錄：A/B/C/E/F 風控閘門修復（推送＋Pages 部署）

- 日期：2026-12-01（台北）
- 授權：使用者 2026-12-01 Telegram「推送及部署授權，一次性完成」
- 範圍：A/B/C/E/F；D/G/H 維持 backlog，未擴大
- 未變更：人工凍結維持生效、`buy_authorized=false`、不產生買進指令、投資配置未動

---

## 一、推送結果

| 項目 | 值 |
|---|---|
| 推送指令 | `git push origin main:clean-main` |
| 範圍 | `f9bdd475..edcd2cff` |
| commit 數 | 3 |
| 閘門 | ✅ 推送閘門 v5：3 個 commit 全數通過（PUSH_LANE.log） |
| 遠端 HEAD | `edcd2cffc0198df44940a0950135564ea61ddd24` |
| 本地 HEAD | `edcd2cffc0198df44940a0950135564ea61ddd24`（一致） |
| 遠端 tree | `25b741383cded286ce0ad5c6a741e5a0a12674ea` |
| 本地 tree | `25b741383cded286ce0ad5c6a741e5a0a12674ea`（一致） |

### commit 清單
1. `12eb0df1` fix(gate): A/B/C/E/F 一次性修復 — LTV 合格≠投資解凍≠買進授權（三道分離＋人工凍結狀態機）
   ｜CIO-Gemini APPROVE｜tree `9cf3d63db330`
2. `51e11d51` fix(rebalance): 現金保留不再印成「買」＋未取得買進授權時明示裁決暫停執行
   ｜CIO-Gemini APPROVE｜tree `6fe22c353f75`
3. `edcd2cff` data: 12/01 風控閘門修復後產出同步（交易計畫暫停／儀表板／日報／再平衡）`[cioreviewed]`

## 二、Pages 部署

| 項目 | 值 |
|---|---|
| Workflow | `pages-allowlist-deploy`（`.github/workflows/pages.yml`） |
| 觸發 commit | `edcd2cff` |
| 狀態 | completed / **success** |
| 站台 | https://b0988321088.github.io/longjiu-dashboard-2/ |

## 三、線上版本驗證（cache-busting）

| 檢查 | 結果 |
|---|---|
| HTTP | 200 |
| 大小 | 187,932 bytes（本地 187,934；差 2 bytes 為 CRLF→LF 換行正規化，內容頭尾 diff 無差異） |
| 總資產 `25,918,135` | 3 處 |
| 第一金 `1,838,444` | 1 處 |
| 基金代號 `FJ33` | 3 處（顯示層正常，非遮罩值） |
| 「人工凍結」 | 1 處 |
| 「買進授權」 | 1 處 |
| 舊買入計畫 `224,000` | **0 處**（已依凍結狀態清空） |
| `rebalance_dashboard_2026-12-01.html` | 200 |
| `daily_report_v2_2026-12-01.html` | 200 |

## 四、風控回歸測試（A/B/C/E/F）

`python test_gate_20261201.py` → **PASS 8／FAIL 0**
1. LTV 未達停止線＋人工凍結 → 買進授權 False ✅
2. LTV 未達停止線＋已解凍 → 僅通過 LTV 閘門，解凍授權留紀錄 ✅
3. LTV 達 53% → 停止加碼 ✅
4. LTV 達 70% → 減碼處置 ✅
5. 人工凍結後 LTV 回落 → 仍凍結、買進授權 False ✅
6. 擔保池任一成分錯誤 → FAIL（指出成分≠基金明細）✅
7. 基金代號 XX 型 → 寫入拒絕 ✅
8. 現金別名不一致 → FAIL ✅

`python check_gate_integrity.py` → **PASS（FAIL 0／WARN 0）**
`LJ_PREPUSH=1 python check_dashboard_sync.py` → **全過**（無佔位符／月份寫死／舊值）

## 五、儀表板與報告顯示確認

- 交易計畫：**無任何買入項目**，僅「現金保留 449,000」，標題「⏸️ 暫緩執行」
- 原因明載：人工凍結生效中（2026-11-16／使用者）→ 須明確人工解凍授權（LTV 回落不自動解除）
- 裁決區塊加註「⛔ 本裁決目前暫停執行：未取得買進授權」＋三道分離語意
- 現金保留文案由「買」改為「保留」（原寫法會誤導為下單）
- 日報、再平衡評估、再平衡儀表板皆同步（`224,000` 僅存在於凍結前的核定紀錄，且已標示暫停執行）

## 六、絕對未變更項

- `manual_freeze_state.frozen = true`（維持凍結）
- `us30y_gate.buy_authorized = false`
- `unfreeze_allowed = false`（條件閘門通過，但人工凍結未解除）
- 未產生任何買進指令、未變更投資配置
- D/G/H 未施工
- 歷史決策紀錄（`firstjin_note_*`、`rebalance_weekly_plan_verdict`）未刪改，僅加註執行狀態


---

## 七、CIO 最終驗收紀錄

- 審查者：CIO-Gemini（`gemini-3.1-pro-preview`）
- 範圍：`f9bdd475..edcd2cff`（A/B/C/E/F 修復＋部署驗收）
- 裁定：**APPROVE**｜blocking：無
- 紀錄檔：`cio_final_acceptance_20261201.json`

### CIO 結論

**verdict(APPROVE)**

**blocking**
[]

**【結論】**
本次部署已徹底解決 A/B/C/E/F 根因，成功實作「LTV合格、解凍、買進」三道分離與人工凍結狀態機，且風控回歸測試（8/8）全數通過。經線上與端點核實無任何 blocking 問題。施工端嚴格遵守授權邊界：人工凍結持續生效、`buy_authorized=false`、交易計畫零買進指令、投資配置未動，且 D/G/H 範圍確實未擴大。

結案建議：同意驗收結案，風控防線已穩固，系統處於安全暫停狀態。

**【殘留風險】**
1. **D/G/H 項目技術債**：D/G/H 項目目前維持於 Backlog 中，未影響本次風控主邏輯，但未來若有新業務需求時仍需排程處理。
2. **換行符號正規化**：線上與本地大小差 2 bytes（CRLF→LF），此為 Git/部署環境正常現象，對前端顯示無害，但若未來有實作嚴格的檔案 Hash 驗證機制（如 SRI）時需留意對齊。
