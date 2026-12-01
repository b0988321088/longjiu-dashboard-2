# A 方案：限額模式（Limited Buy Mode）範圍設計與施工計畫

- 日期：2026-12-01
- 裁決依據：使用者 2026-12-01 Telegram「選擇 B（維持人工凍結），附帶 A 施工評估授權」
- 本文件性質：**設計與施工計畫**，不含解凍、不含交易、不含部署
- 現況不變：`manual_freeze_state.frozen = true`、`buy_authorized = false`、無買進指令

---

## 一、現況基準（實算，非推估）

| 項目 | 數值 | 來源 |
|---|---|---|
| 借款 | 5,900,000 | `fund_pledge_loan` |
| 擔保池 | 11,538,737 | `funds_cathay`（Σ成分已驗證） |
| LTV | 51.13% | 自算，App 值 50.39%（11/16，已過期不採） |
| 維持率 | 195.6% | 100 ÷ LTV |
| 可動用現金 | 1,149,789 | `allowable_cash()` |
| 乾粉 | 449,789 | `cash_layers.dry_powder` |
| 月收／月支／月餘 | 234,207／159,210／74,997 | `snapshot` |
| 台股／美股／債券／防守 | 12.6%／37.0%／24.7%／17.3% | penetration |

### 門檻對照（實算）

| LTV | 池需 | 池變動 | 維持率 |
|---|---|---|---|
| 52.00% | 11,346,154 | -1.67% | 192.3% |
| 52.50% | 11,238,095 | -2.61% | 190.5% |
| 53.00%（停止線） | 11,132,075 | -3.52% | 188.7% |
| 62.50%（銀通知） | 9,440,000 | -18.19% | 160.0% |
| 70.00%（追繳參考） | 8,428,571 | -26.95% | 142.9% |

**使用者指正的數學點（已驗證成立）**：池跌 2% → 池 11,307,962 → LTV 52.18%。
⇒ `LTV ≥ 52%` 會先於「池跌 2%」觸發（池跌 1.67% 即命中）。兩條件保留並以 **OR** 連結，但在文件與程式註解明示「LTV 條件為先發條件，池跌條件為冗餘保險」。

---

## 二、限額模式設計

### 2.1 授權三態（取代目前二元）

```
授權等級 = none | limited | full
```

| 等級 | 條件 | 買進授權 |
|---|---|---|
| `none` | `manual_freeze_state.frozen = true`（現況） | false |
| `limited` | 人工解凍 ＋ 風控層未暫停 ＋ 現金／還本層通過 | true，但受額度與批次上限約束 |
| `full` | 人工解凍 ＋ LTV < 45%（綠燈區）＋ 各層通過 | true，依原額度規則 |

**關鍵不變**：`limited` 與 `full` 都仍需人工解凍；`LTV 合格 ≠ 投資解凍`。

### 2.2 額度公式（常態額度）

```
月額度 = min(月餘 × 50%, 可動用超出底線 × 20%)
       = min(37,498, 89,958) = 37,498
週額度 = 月額度 ÷ 4（僅為節奏參考，不強制每週買）
單筆上限 = 20,000
月批數上限 = 4
```

- 以**月現金流餘額**為長期資金來源（採用使用者意見），不以乾粉 25% 當常態額度
- 不定期定額：每批須有觸發條件（見 2.4），未觸發不補買

### 2.3 機會額度（乾粉，嚴格前置）

```
可用條件（全部成立）：
  1. LTV < 50.00%（比回凍線再低 2pp）
  2. 擔保池 ≥ 解凍日基準池值
  3. 台股穿透 < 13%（未超配）
額度 = 乾粉 × 25% = 112,447（單週一次性，非每月重複）
單筆 ≤ 50,000
鎖定（CIO B3）：動用後寫入 `opportunity_quota_used_date` 並設 `opportunity_locked_until_unfreeze=true`，
同一人工解凍週期內不得再次發放；僅下一次人工解凍可重置。
避免 LTV 在 49.9%／50.1% 震盪時重複發額度。
```

目的：把乾粉留給跌深，而不是當月月薪用掉。

### 2.4 批次觸發條件（任一）

1. 標的回檔至月線 ±1% 且當日非急跌（<3%）
2. 標的較上一批成交價再跌 3%
3. 跌破季線後首日站回

未觸發 → 該批失效，不遞延不補買。

### 2.5 標的限制

- 僅限既有核准清單：0050／006208（台股核心）、00878（高股息）、009816（波段，≤5% 衛星）
- **禁止**：增加美股曝險（現 37%，上限 40%）、禁純科技（00919／00927）、禁新增基金平台部位

---

## 三、風控層：回凍與暫停（使用者要求 OR 邏輯）

### 3.1 分層與狀態（v2.0 定稿：採嚴格版，恢復須人工）

| 層 | 名稱 | 觸發 | 解除方式 |
|---|---|---|---|
| 治理層 | 人工凍結 `manual_freeze_state.frozen` | 只有人工下令 | **只能人工解凍**（LTV 回落、池反彈、利率改善皆不自動） |
| 風控層 | 暫停 `state = SUSPENDED` | R1～R4 任一 | 條件解除僅進 `SUSPENDED_CLEARED`，**不得自動恢復買進**；須重新人工授權＋有效 token |

**使用者 2026-12-01 裁決（嚴格版）**：
- 任一暫停條件成立 → 立即停止新增買進
- 暫停條件解除 → 只產生「恢復條件已符合」的評估結果
- 不得自動恢復買進；恢復須重新取得人工授權及有效 token
- 不需把治理層 `manual_freeze_state` 改寫成新的人工凍結紀錄，但**風控暫停期間 `buy_authorized` 必須為 false**（具同等禁止效果）

### 3.2 暫停條件（任一成立）

| 代號 | 條件 | 現值／距離 |
|---|---|---|
| R1 | LTV ≥ 52.00% | 現 51.13%，池跌 1.67% 觸發 |
| R2 | 擔保池 < 解凍日基準 × 0.98 | 基準於解凍日寫入 `buy_limit_policy.baseline_pool` |
| R3 | US30Y ≥ 5.30% 連續 5 日 | 既有規則 |
| R4 | 資料 fail-closed：缺鍵／池值 age > 7 天／Σ成分 ≠ 合計／來源不一致 | 既有 E 檢查延伸 |

### 3.3 硬否決（不受 limited 影響）

| 條件 | 動作 |
|---|---|
| LTV ≥ 53.00% | 停止加碼（連 limited 也停） |
| LTV ≥ 70.00% | 減碼處置（既有） |
| 維持率 < 160% | 銀行通知線，進入補繳預案 |

---

## 四、裁決 C 修訂對照

### 舊（2026-11-19 裁決 C）
> LTV ≥ 45%（警戒）→ 暫停新增任何產業部位，乾粉全留現金。

### 新（本計畫提交版 v1.1，CIO B1 修正：嚴格不等式）

判定前先 `ltv = round(借款 ÷ 池 × 100, 2)`（CIO B2：消除浮點閃爍）。

| LTV 判定（嚴格不等式） | 行為 |
|---|---|
| `ltv < 45.00` | 綠燈區：依原額度規則（乾粉上限、批次紀律） |
| `45.00 <= ltv < 52.00` | **觀察區：限額分批**（月額度 37,498、單筆 ≤20,000、月 ≤4 批、須觸發條件） |
| `52.00 <= ltv < 53.00` | 限額暫停（不新增，已持倉不動） |
| `ltv >= 53.00` | 停止加碼（含機會額度） |
| `ltv >= 70.00` | 減碼處置 |

---

## 五、資料結構（snapshot 新增鍵）

```json
"buy_limit_policy": {
  "版本": "v2-20261201",
  "state": "FROZEN",
  "授權等級": "none",
  "月額度_twd": 37498,
  "單筆上限_twd": 20000,
  "月批數上限": 4,
  "period": "2026-12",
  "月累計_used_twd": 0,
  "月批數_used": 0,
  "機會額度_ratio": 0.25,
  "機會額度_twd": 112447,
  "機會額度_LTV上限_pct": 50.0,
  "機會額度_used_date": null,
  "機會額度_locked": false,
  "回凍_LTV_pct": 52.0,
  "基準池值": null,
  "基準日": null,
  "baseline_source": null,
  "暫停原因": [],
  "不含買進": true,
  "參數來源": "snapshot（不寫死於程式）",
  "裁決": "2026-12-01 使用者：三項保守版定稿（未授權施工／解凍／買進／部署）"
}
```

- `state` 四態見 §十一；現況 `FROZEN`
- `period` 以 `YYYY-MM` 字串比對，跨月歸零（防 F4）
- `機會額度_locked` 動用後 true，僅人工重新授權可重置（防 L20）
- `不含買進: true` 表示本次純參數定稿，任何讀取端不得視為授權

---

## 六、施工範圍（本次僅計畫，不動程式）

| 檔案 | 變更 | 風險 |
|---|---|---|
| `sot_targets.py` | 新增 `buy_limit_policy()`／`limited_gate()`；`investment_gate()` 增回傳 `授權等級`＋額度 | 中：唯一決策入口 |
| `rotation_engine.py` | 依授權等級產生 limited 計畫（含觸發條件文字） | 中 |
| `snapshot.json` | 新增 `buy_limit_policy`（授權等級 none） | 低 |
| `check_gate_integrity.py` | 新增 L1～L6 限額檢查 | 低 |
| `test_limited_mode.py`（新） | 邊界測試 | 低 |
| `build_rebalance_dashboard.py` | 顯示等級與額度 | 低 |

**不動**：`manual_freeze_state` 語意、`ltv_hard_gate`、五桶穿透、證券閘門、日報章節結構、D/G/H。

---

## 七、測試案例（v1 草稿，已由 §十二 的 23 案取代，保留供對照）

| # | 情境 | 期望 |
|---|---|---|
| L1 | frozen=true，LTV 51.13% | 授權 none，計畫零買進 |
| L2 | 解凍（frozen=false）＋LTV 51.13% | limited，月額度 37,498、單筆 ≤20,000 |
| L3 | limited＋LTV 51.99% | 仍 limited |
| L4 | limited＋LTV 52.00% | 暫停（R1 命中） |
| L5 | limited＋池跌 2%（LTV 52.18%） | 暫停（R1 先命中，R2 亦成立） |
| L6 | limited＋LTV 53.00% | 停止加碼 |
| L7 | limited＋LTV 70.00% | 減碼處置 |
| L8 | limited＋池值 age 8 天 | fail-closed 暫停 |
| L9 | limited＋Σ成分≠合計 | fail-closed 暫停 |
| L10 | limited＋LTV 49.9%＋池≥基準 | 機會額度 112,447 可用 |
| L11 | 暫停後 LTV 回落 50.9%＋池回基準 | 自動回 limited（治理層仍 frozen 則 none） |
| L12 | frozen=true 時嘗試寫入授權等級 limited | 拒絕（不得繞過人工凍結） |

---

## 八、解凍前後權限差異

| 項目 | 現在（B） | limited 生效 | full（LTV<45%） |
|---|---|---|---|
| 買進授權 | false | true（受限） | true |
| 月可投入 | 0 | 37,498 | 依乾粉規則 |
| 單筆上限 | — | 20,000 | 50,000 |
| 機會額度 | 0 | 有條件 112,447 | — |
| 自動下單 | 無 | 無 | 無 |
| 需逐批下令 | — | 是 | 是 |
| LTV ≥52% | — | 暫停 | 停止加碼 |

---

## 九、風險與取捨（誠實列出）

1. **限額模式可能養成「每週都想買」的節奏偏誤** → 已用「觸發條件式」而非定期定額抵銷
2. **LTV 緩衝只有 1.67pp**（52% 線），限額買進本身對 LTV 無立即影響（買的是現金資產、不影響質押池），但會降低未來補繳可用現金
3. 機會額度若在 LTV 49.9% 動用，池再跌 4% 即同時逼近 52% 與現金底線
4. 參數（37,498／20,000／4 批）為初版建議值，可依你裁決調整

---

## 十、參數定稿（2026-12-01 使用者裁決：三項均採保守版）

| 參數 | 定稿值 | 依據 |
|---|---|---|
| 月額度 | **37,498**（月餘 74,997 × 50%） | 剩餘 50% 留現金流緩衝 |
| 單筆上限 | **20,000** | 保守版 |
| 月批數上限 | **4** | 月累計不得超過 37,498 |
| 觸發方式 | 條件觸發，**不採固定日期定期買進** | 使用者明示 |
| 機會額度 | **112,447**（乾粉 25%） | 僅 LTV<50% ＋ 池≥基準 ＋ 台股<13%；動用後鎖定至下次人工授權；**不得與常態月額度混用** |
| 暫停恢復 | 嚴格版：須重新人工授權＋有效 token | 使用者明示 |

授權邊界：本次僅核准參數定稿，**未授權程式施工、解凍、買進、部署**；維持 `frozen=true`、`buy_authorized=false`。

---

## 十一、狀態轉換表（施工契約）

狀態集：`FROZEN`｜`ACTIVE_LIMITED`｜`SUSPENDED`｜`SUSPENDED_CLEARED`

| # | 起點 | 事件 | 終點 | buy_authorized |
|---|---|---|---|---|
| T1 | FROZEN | 人工解凍＋token（mode=limited） | ACTIVE_LIMITED | 依各層判定 |
| T2 | ACTIVE_LIMITED | R1～R4 任一成立 | SUSPENDED | **false** |
| T3 | SUSPENDED | 所有暫停條件解除 | SUSPENDED_CLEARED | **false**（僅產生「可恢復」評估） |
| T4 | SUSPENDED_CLEARED | 人工恢復＋**新** token | ACTIVE_LIMITED | 依各層判定 |
| T5 | SUSPENDED_CLEARED | 條件再次成立 | SUSPENDED | false |
| T6 | SUSPENDED_CLEARED | 無 token 或舊 token | 拒絕（維持原狀態） | false |
| T7 | ACTIVE_LIMITED／SUSPENDED／SUSPENDED_CLEARED | 人工下令凍結 | FROZEN | false |
| T8 | 任何狀態 | LTV ≥ 53.00 | 硬否決（不改變 state，但 buy=false） | false |
| T9 | 任何狀態 | LTV ≥ 70.00 | 減碼處置 | — |
| T10 | 任何狀態 | 資料 fail-closed（缺鍵／age>7d／Σ不一致） | 視同 SUSPENDED | false |

**不可實作的路徑**：SUSPENDED → ACTIVE_LIMITED（跳過人工）；SUSPENDED_CLEARED → ACTIVE_LIMITED 無 token。

### 11.1 token 規格

```json
"manual_unfreeze_token": {
  "grant_id": "ufz-20261201-001",
  "授權人": "使用者",
  "授權時間": "2026-12-01T??:??+08:00",
  "理由": "…",
  "mode": "limited",
  "consumed_at": null,
  "invalidated_at": null
}
```

- 進入 SUSPENDED 時 → 現行 token 設 `invalidated_at`
- T4 恢復必須帶 **grant_id 不同於** 已失效者
- 舊 token 重用 → 拒絕

---

## 十二、測試案例（v2.0，共 23 案）

| # | 情境 | 期望 |
|---|---|---|
| L1 | FROZEN＋LTV 51.13% | none，零買進 |
| L2 | 解凍＋51.13% | ACTIVE_LIMITED，月額度 37,498 |
| L3 | ACTIVE_LIMITED＋51.99% | 仍 ACTIVE_LIMITED |
| L4 | ACTIVE_LIMITED＋52.00% | SUSPENDED |
| L5 | ACTIVE_LIMITED＋池跌 2%（LTV 52.18%） | SUSPENDED（R1 先命中） |
| L6 | ＋53.00% | 停止加碼（T8） |
| L7 | ＋70.00% | 減碼處置（T9） |
| L8 | 池值 age 8 天 | SUSPENDED（T10） |
| L9 | Σ成分≠合計 | SUSPENDED（T10） |
| L10 | LTV 49.9%＋池≥基準＋台股<13% | 機會額度 112,447 可用 |
| L11 | SUSPENDED＋條件全解除 | SUSPENDED_CLEARED，**buy=false** |
| L12 | FROZEN 時寫入 state=ACTIVE_LIMITED | 拒絕（frozen 絕對優先） |
| L13 | SUSPENDED_CLEARED＋無 token 恢復 | 拒絕（T6） |
| L14 | SUSPENDED_CLEARED＋新 token | ACTIVE_LIMITED（T4） |
| L15 | 暫停後重用舊 token | 拒絕（invalidated） |
| L16 | SUSPENDED 期間 LTV 回到 45% | 仍 SUSPENDED_CLEARED，不自動買 |
| L17 | 月已成交 4 批，第 5 批下令 | 拒絕 |
| L18 | 月累計 37,498 已滿，再下令 1 元 | 拒絕 |
| L19 | 機會額度與常態額度同時使用 | 拒絕（不得混用） |
| L20 | 同解凍週期第二次發機會額度 | 拒絕（鎖定） |
| L21 | 月跨月（次月 1 日） | 月累計與批數歸零 |
| L22 | state=ACTIVE_LIMITED 但 frozen=true（資料矛盾） | buy=false，frozen 優先 |
| L23 | LTV 判定 51.9999 → round 後 52.00 | 判 SUSPENDED（B2 生效） |

---

## 十三、失敗情境（施工前必列，避免重犯）

| # | 失敗模式 | 防範 |
|---|---|---|
| F1 | 兩處程式各寫 state → 不一致 | `buy_limit_policy` 只由單一函式寫入 |
| F2 | 每日產線覆寫 `授權等級`（如四源同步） | 寫入白名單：僅 `set_state()` 可改，其他模組唯讀 |
| F3 | 舊 `unfreeze_allowed=true` 殘留 → 報告顯示可買 | 報告一律讀 `investment_gate`，禁讀舊鍵 |
| F4 | 月累計跨月未重置 | 以 `period` 字串（YYYY-MM）比對，非比日期差 |
| F5 | round 精度爭議（51.995 邊界） | 統一 `round(x, 2)`，測試含 51.994/51.995/51.9999 |
| F6 | 暫停後 token 未失效 → 可恢復 | 進 SUSPENDED 必寫 `invalidated_at`，測試 L15 |
| F7 | 限額模式下仍產生超額計畫（如 112,000/週） | 計畫金額須 ≤ min(月額度剩餘, 單筆上限) |
| F8 | 報告把 SUSPENDED_CLEARED 顯示成「可買」 | 文案固定：「恢復條件已符合，待人工授權，目前不可買」 |

---

## 十四、回歸驗收清單（施工完成後須全綠）

1. `test_limited_mode.py`：L1～L23 全 PASS
2. `test_gate_20261201.py`：既有 8 情境仍 PASS（不退步）
3. `check_gate_integrity.py`：A/B/C/E/F ＋ L1～L23 全 PASS（0 FAIL 0 WARN）
4. `check_thresholds.py --sot-only`：PASS
5. `check_dashboard_sync.py`（LJ_PREPUSH=1）：PASS
6. `check_dividend_caliber.py`：90/90 PASS
7. 儀表板與再平衡頁：顯示 `授權等級`／月額度／已用批數／暫停原因；不得出現「可執行」字樣
8. 凍結驗證：`frozen=true` → `buy_authorized=false`（施工不得改變現況）

---

## 十五、施工範圍（待你核可後才動）

| 檔案 | 變更 | 行數估計 |
|---|---|---|
| `sot_targets.py` | 新增 `buy_limit_policy()`、`set_state()`、`limited_gate()`；`investment_gate` 回傳 state／額度 | +120 |
| `snapshot.json` | 新增 `buy_limit_policy`（授權等級 none、參數定稿） | +20 |
| `rotation_engine.py` | 依 state 產生計畫；SUSPENDED 時零買進＋原因 | ±30 |
| `build_rebalance_dashboard.py` | 顯示等級／額度／批數／暫停原因 | ±25 |
| `check_gate_integrity.py` | 增 L1～L23 檢查 | +90 |
| `test_limited_mode.py`（新） | 23 案 | +260 |

**不動**：`manual_freeze_state` 語意（僅新增 token 欄位）、`ltv_hard_gate`、五桶穿透、證券閘門、日報章節、D/G/H。

---

## 十六、CIO 審查紀錄（2026-12-01）

**verdict：APPROVE（Conditional）**｜reviewer: CIO-Gemini｜原始回覆：`cio_plan_review_20261201.json`

### 16.1 blocking 三條與處置

| # | CIO 要求 | 處置 |
|---|---|---|
| B1 | 區間邊界必須嚴格不等式 | 已改（§四：`<45.00`／`45.00<=ltv<52.00`／`52.00<=ltv<53.00`／`>=53.00`／`>=70.00`） |
| B2 | 浮點比較須先量化 | 已納入：判定前 `ltv = round(借款÷池×100, 2)` |
| B3 | 機會額度須狀態鎖定 | 已納入（§2.3：`opportunity_quota_used_date`＋`opportunity_locked_until_unfreeze`） |

### 16.2 CIO 判定無衝突的項目

- 裁決 C（11/19）與 11/24 解凍門檻：本計畫以 `limited` 取代「全面暫停」，橋接不衝突
- 三道分離：`limited_gate` 掛載於 `investment_gate` 之下，未破壞 `ltv_hard_gate`／`manual_freeze_state`
- 六段分級 45/53/57/60/62.5：52% 安插於 45 與 53 之間，未干擾 57% 以上防禦
- R1（LTV≥52%）與 R2（池跌 2%）以 OR 連結：無論何者先到都會暫停，無漏洞

### 16.3 CIO 要求寫進 fail-closed 的三條

1. 缺鍵／報價過期／Σ成分≠合計 → 無條件回 `frozen=true`，拒絕任何資金流出
2. `limited=true` 與 `frozen=true` 並存時，**frozen 絕對優先**，嚴禁繞過人工凍結
3. 機會額度動用須校驗當期 `manual_unfreeze_token`，無 token 視為未解凍

### 16.4 CIO 殘留風險與對策

| 風險 | 對策（納入施工驗收） |
|---|---|
| R1 報價延遲：快閃崩盤時仍依舊價放行 | R4 資料新鮮度（池值 age > 7 天 fail-closed）＋每批下單前重算 LTV |
| R2 基準池值污染：解凍日寫入失真 | 解凍日基準須雙來源（Σ成分＋官方淨值日）並存 `baseline_source` |
| R3 狀態競合 | 本系統非合約、單執行緒；`buy_limit_policy` 只由單一函式寫入（禁多處 patch） |

