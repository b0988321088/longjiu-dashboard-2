# 修復紀錄：資產風控決策鏈一致性（A/B/C/E/F）

- 日期：2026-12-01
- 授權：使用者 2026-12-01 Telegram 核准「P0＋P1 一次性修復」，範圍限定 A/B/C/E/F
- 狀態：**本機修復完成，停在待 CIO 複審**（未 push、未部署、未發布、未產生任何投資授權）
- 備份：`~/龍九備份/fix_20261201/`（snapshot.json、rotation_engine.py、sot_targets.py、
  check_thresholds.py、build_rebalance_dashboard.py、build_penetration_report.py）

---

## 一、A｜LTV 閘門：三道分離（P0）

### 病根
同一個 `us30y_gate` 內三個欄位互相矛盾：
`加碼許可=false`、`階段動作=不加碼`、`unfreeze_allowed=true`。
`rotation_engine` 又自行用「LTV 是否達解凍上限／黃上限」拼判定，與人工凍結狀態無關，
因此在人工凍結期間仍產出買進建議（金額見當日計畫）。

### 修法（兩道不同閘門，不互相取代）
1. **第一道 LTV 風險判斷** `sot_targets.ltv_hard_gate()`
   - 未達政策停止線（53%）：不構成 LTV 硬性否決
   - 達 53%：停止加碼
   - 達追繳參考（70%）：進入減碼處置
2. **第二道人工凍結狀態機** `sot_targets.manual_freeze_state()` /
   `set_manual_freeze()` / `clear_manual_freeze()`
   - 人工凍結持續有效，**LTV 回落不自動解除**
   - 解凍必須有明確授權人／時間／理由，缺一即拒絕
   - 缺 `manual_freeze_state` 一律 fail-closed（視為凍結）
3. **唯一判定入口** `sot_targets.investment_gate()`
   - 回傳 `買進授權` = LTV 層 AND 凍結層 AND 現金層 AND 還本層
   - 語意明載：LTV 合格 ≠ 投資解凍 ≠ 買進授權
4. 消費端改讀單一來源
   - `rotation_engine.build_trade_plan()`：無買進授權時 `buys=[]`，並在總結與現金保留節奏
     寫出不可買原因（不再自行拼判定）
   - `sot_targets.us30y_gate()`：新增 `條件閘門通過`、`buy_authorized`、`manual_freeze`、
     `investment_gate` 明細；`unfreeze_allowed` 改為「條件閘門通過 AND 非人工凍結」

### 狀態機初始值
`manual_freeze_state.frozen = true`，理由：11/16 投資凍結令（G1–G3 HOLD）未見明確解除紀錄；
2026-11-24 僅調整 LTV 解凍門檻（屬門檻調整，非投資解凍授權）。
→ 解凍須使用者明示裁決後，由 `clear_manual_freeze()` 落授權紀錄。

### 修復前後（同一份真值）
| 項目 | 修復前 | 修復後 |
|---|---|---|
| 條件閘門通過 | true | true |
| 人工凍結 | 無此概念 | true（11/16 起） |
| unfreeze_allowed | true | **false** |
| buy_authorized | 無此欄位 | **false** |
| 交易計畫買入 | 有（核心消費，5 批） | **無（只剩現金保留）** |
| 總結 | 「本週乾粉：優先 核心消費」 | 「本週暫停新增部位 — 人工凍結生效中…」 |

---

## 二、B｜第一金標識三處一致（P1）

- `firstjin_detail.current_fund.code`：遮罩值 → **FJ33**
- `firstjin_short_label`：改為「摩根多重收益(美元對沖)A股(每月派息)（FJ33）」
- `firstjin_fund_name`：改為「FJ33-摩根投資基金-多重收益-JPM多重收益(美元對沖)-A股(每月配息)
  100%（2026-12-01 截圖確認已完成轉換）」
- 清除「申請中／T+4 生效 12/02」字樣（轉換已完成）
- **歷史 note（firstjin_note_*）一字未改**，保留歷史事實

---

## 三、C｜代號遮罩只作用於顯示層（P1）

- 新增 `snapshot_guard.py`：`assert_clean_code()` / `assert_no_masked_identity()`
  - XX 型代號（2–4 個大寫字母＋XX）一律拒絕寫入識別欄位
  - 掃描欄位：`current_fund.code/name`、`firstjin_short_label`、`firstjin_fund_name`、
    `firstjin_fund_code`、`tw_fund_code`
- 寫入路徑違反 → raise（fail-closed）；檢查路徑回傳違規清單
- 歷史 note 內文的遮罩值保留（屬歷史事實，不清洗）

---

## 四、E｜擔保池真值：總額＋成分雙重驗證（P1）

- 新增 `cathay_pledge_0911.擔保池_來源追溯`：每一項擔保品各自記錄
  `金額／來源／更新日／淨值日`
- 驗證三層：
  1. Σ成分 == `擔保池.合計`
  2. `擔保池.合計` == `funds_cathay`
  3. 每一成分逐項對照 `funds_cathay_breakdown` 對應檔位金額
- 任一層不一致即 FAIL（不允許兩份錯誤數字互相抵銷）
- 缺來源或缺更新日 → FAIL（不可只給金額）

---

## 五、F｜現金資料來源單一化（P1）

- 權威來源：`snapshot.cash_total`
- 派生：`cash_layers.unrestricted_cash` = `allowable_cash()`（cash_total − 指定用途款）
- `cash_layers` 標記 `source = 派生自 cash_total（單一寫入者）`
- 檢查：`cash_layers.cash_total` / `unrestricted_cash` 與派生值差 >1 元即 FAIL；
  別名（`bank_assets_moneybook`／`real_liquid_assets`／`cash`／`cash_available`）
  與 `cash_total` 差 >1 元即 FAIL
- 現金分層的會計意義（指定用途款、生活底線、乾粉）維持不變

---

## 六、驗收測試（8 情境）

指令：`python test_gate_20261201.py`（結果：**PASS 8／FAIL 0**）

| # | 測試情境 | 預期 | 實測 |
|---|---|---|---|
| ① | LTV 未達停止線 ＋ 人工凍結 | 不得產生買進授權 | ✅ 買進授權 False，原因載明人工凍結 |
| ② | LTV 未達停止線 ＋ 已人工解凍 | 僅通過 LTV 閘門 | ✅ LTV 層 True、凍結層 True、解凍授權留紀錄 |
| ③ | LTV 達 53% | 停止加碼 | ✅ 級別「停止線」、買進授權 False |
| ④ | LTV 達 70% | 進入減碼處置 | ✅ 級別「追繳」、動作「減碼處置」 |
| ⑤ | 人工凍結後 LTV 回落 | 仍維持凍結 | ✅ LTV 層 True 但買進授權仍 False |
| ⑥ | 擔保池任一成分錯誤 | FAIL | ✅ 指出「成分金額 ≠ 基金明細」 |
| ⑦ | 基金代號出現 XX 型 | 寫入拒絕 | ✅ FJXX／IDXX／FAXX 全拒絕，正常代號放行 |
| ⑧ | 現金別名不一致 | 自動檢查並 FAIL | ✅ 指出別名與 cash_total 不符 |

## 七、閘門與回歸檢查

| 檢查 | 結果 |
|---|---|
| `python check_gate_integrity.py`（新增 A/B/C/E/F 驗收閘門） | ✅ PASS（FAIL 0／WARN 0） |
| `python check_thresholds.py --sot-only` | ✅ 全過（穿透完整性、基金口徑閉合、SoT 9 區塊、消費端 5 支） |
| `python scripts/check_securities_integrity.py` | ✅ PASS（六條全過） |
| `python asset_sync.py --dry-run` | ✅ 同義欄位一致、保單逐檔一致 |

## 八、失敗案例（修復過程實際遇到，已修）

1. patch 註解含「LTV 51.13%」字樣被遮罩工具改寫為 XX 型 → 已改寫為不含數字的描述，
   並據此新增 C 的寫入守門（同類污染不再進檔案）
2. 證券別名模糊匹配曾把穿透子桶（`securities_tw_growth` 等）誤覆蓋為帳戶市值 → 已從備份還原；
   此屬 G（backlog），本次不動結構
3. `firstjin_detail.current_fund` 曾被誤寫成字串（程式期望 dict）→ 已還原為 dict 結構並通過
   穿透計算

## 九、待複審事項（不自行推進）

1. CIO 複審本紀錄與程式差異（`git diff` 相對 commit f9bdd475）
2. 複審通過後才可決定是否 push；目前**維持 PUSH_HOLD**
3. 解凍與否仍為使用者裁決事項：本次修復只確保「凍結期間系統不會自行產生買進授權」，
   不改變任何投資授權狀態
4. Backlog（不擴大範圍）：D 再平衡摘要雙檔分叉、G 證券別名語意混用、H 日報檔數寫死
