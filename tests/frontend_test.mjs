#!/usr/bin/env node
/* L1-A 前端驗收測試（Node，無瀏覽器）
 * 覆蓋使用者要求的 10 條驗收標準，另加 2 條治理檢查。
 * 執行：node tests/frontend_test.mjs
 */
import { pathToFileURL } from 'node:url';

const JS = pathToFileURL(process.cwd() + '/assets/live_freshness.js').href;

globalThis.__LJ_LIVE_TEST = true;      // 不自動 boot，由測試控制
await import(JS);
const L = globalThis.__ljLive;

let pass = 0, fail = 0;
function ok(name, detail) { pass++; console.log(`PASS  ${name}\n      → ${detail}`); }
function bad(name, err) { fail++; console.log(`FAIL  ${name}\n      ✗ ${err && err.message || err}`); }
function assert(c, m) { if (!c) throw new Error(m || 'assertion failed'); }

/* ── 假的 DOM ─────────────────────────────────────────── */
function makeDoc() {
  const nodes = [];
  const mkEl = () => ({
    id: '', className: '', innerHTML: '', parentNode: null,
    setAttribute() {}, appendChild(n) { nodes.push(n); }
  });
  const parent = { children: nodes, insertBefore(n) { n.parentNode = parent; nodes.push(n); } };
  const pen = mkEl();
  pen.id = 'pen-card';
  pen.parentNode = parent;
  const doc = {
    readyState: 'complete',
    body: { firstChild: null, insertBefore(n) { n.parentNode = doc.body; nodes.push(n); } },
    getElementById(id) {
      if (id === 'pen-card') return pen;
      return nodes.find(n => n.id === id) || null;
    },
    createElement: mkEl,
    addEventListener() {}
  };
  return { doc, nodes, pen };
}

/* ── 測試資料（形狀取自真實 bundle）───────────────────── */
function baseBundle(over = {}) {
  const d = (status, asof, lag, extra = {}) => Object.assign({
    label: 'x', status, source_as_of: asof, generated_at: null, lag_days: lag,
    max_lag_days: 2, source_files: ['x.json'], payload: {}, payload_origin: 'source'
  }, extra);
  return Object.assign({
    schema_version: '1.0',
    producer: 'tools/live_bundle.py',
    bundle_generated_at: '2026-12-07T13:00:01+08:00',
    bundle_date: '2026-12-07',
    summary: { domains_total: 8, ok: 6, stale: 2, expired: 0, missing_or_error: 0, last_good_used: 0, unavailable: 0, alert_count: 1 },
    domains: {
      macro: d('ok', '2026-12-07', 0),
      drawdown: d('ok', '2026-12-04', 3),
      twr: d('ok', '2026-12-07', 0),
      dis: d('stale', '2026-12-01', 6, {
        payload: {
          report_base_date: '2026-12-07', status: 'BLOCKED', market_conclusion_allowed: false,
          layers: { L1_market: 'PASS', L2_financial: 'BLOCKED', L3_narrative: 'PASS' },
          items: [
            { key: 'policy_firstjin', label: '第一金保單', value: '2026-12-03', status: 'DEGRADED' },
            { key: 'funds', label: '基金', status: 'DEGRADED',
              value: { '國泰直購（富達/聯博/B11）': '2026-12-03', '第一金（FJXX 摩根多重收益）': '2026-12-01' } },
            { key: 'policy_allianz', label: '安聯保單', status: 'BLOCKED',
              value: { allianz: '2026-12-03', time: null } }
          ]
        }
      }),
      radar: d('ok', '2026-12-07', 0),
      valuation: d('stale', '2026-12-03', 4, {
        payload: {
          date: '2026-12-07', nav_oldest: '2026-12-03',
          accounts: { allianz_b: { estimated_twd: 1106255, truth_twd: 2365548, diff_twd: -1259293, diff_pct: -53.23, coverage_pct: 47 } },
          total: { estimated_twd: 7845855, truth_twd: 9121635, diff_twd: -1275780, diff_pct: -13.99, uncovered_truth_twd: 1254824, diff_incl_pct: -0.23 }
        }
      }),
      verifier: d('ok', '2026-12-07', 0),
      penetration: d('ok', '2026-12-07', 0, {
        payload: { updated_at: '2026-12-07', targets: {}, actual_pct: {}, gaps: {}, total_assets: 26112385 }
      })
    },
    alerts: [
      { level: 'warn', domain: 'dis', code: 'STALE', message: '來源日 2026-12-01，落後 6 天' },
      { level: 'alert', domain: 'dis', code: 'MARKET_CONCLUSION_BLOCKED', message: '資料完整性 BLOCKED' },
      { level: 'warn', domain: 'valuation', code: 'ESTIMATE_GAP', message: '估值覆蓋差 -13.99%' }
    ],
    excluded: [{ domain: 'fund_nav_duplicate', reason: 'x' }]
  }, over);
}

/* ── 1. 正常載入 ──────────────────────────────────────── */
try {
  const b = baseBundle();
  const html = L.render(b);
  assert(html.includes('資料新鮮度'), '缺新鮮度標題');
  const chips = (html.match(/border-radius:999px/g) || []).length;
  assert(chips === 8, `應 8 個 domain 晶片，實得 ${chips}`);
  assert(html.includes('bundle 產生 2026-12-07 13:00'), '缺 bundle 產生時間');
  assert(html.includes('各來源實際資料日'), '缺「來源實際資料日」說明');
  ok('1 正常載入', `8 個晶片、產生時間與來源日期分開顯示`);
} catch (e) { bad('1 正常載入', e); }

/* ── 2. Bundle 404 → 保留烤版（不報錯、不建節點）──────── */
try {
  const { doc, nodes } = makeDoc();
  globalThis.document = doc;
  globalThis.fetch = () => Promise.resolve({ ok: false, status: 404, json: () => Promise.reject(new Error('no')) });
  L.boot();
  await new Promise(r => setTimeout(r, 30));
  assert(nodes.length === 0, `404 不應插入節點，實得 ${nodes.length}`);
  ok('2 Bundle 404', '未插入任何節點，烤版保留');
} catch (e) { bad('2 Bundle 404', e); }

/* ── 3. JSON 格式錯誤 → 保留烤版 ──────────────────────── */
try {
  const { doc, nodes } = makeDoc();
  globalThis.document = doc;
  globalThis.fetch = () => Promise.resolve({ ok: true, status: 200, json: () => Promise.reject(new SyntaxError('bad json')) });
  L.boot();
  await new Promise(r => setTimeout(r, 30));
  assert(nodes.length === 0, '壞 JSON 不應插入節點');
  ok('3 JSON 格式錯誤', '靜默失敗，烤版保留');
} catch (e) { bad('3 JSON 格式錯誤', e); }

/* ── 4. Stale → 黃燈、不隱藏 ──────────────────────────── */
try {
  const html = L.render(baseBundle());
  assert(html.includes('落後 6 天'), '未顯示落後天數');
  assert(html.includes('#f59e0b'), 'stale 未用黃色');
  assert(html.includes('2026-12-01'), '未顯示來源日');
  ok('4 Stale', '黃燈 + 來源日 2026-12-01 + 落後 6 天');
} catch (e) { bad('4 Stale', e); }

/* ── 5. Domain Error → 不偽裝正常、沿用最後有效值 ──────── */
try {
  const b = baseBundle();
  b.domains.radar = Object.assign({}, b.domains.radar, {
    status: 'missing', source_as_of: null, lag_days: null,
    payload_origin: 'last_known_good', payload_source_as_of: '2026-12-05', error: 'FileNotFoundError: 缺檔'
  });
  const html = L.render(b);
  assert(html.includes('沿用最後有效值(2026-12-05)'), '未標示沿用最後有效值');
  assert(html.includes('#ef4444'), 'missing 未用紅燈');
  const b2 = baseBundle();
  b2.domains.twr = Object.assign({}, b2.domains.twr, { status: 'error', payload_origin: 'unavailable', payload: null });
  assert(L.render(b2).includes('無可用資料'), 'unavailable 未標示');
  ok('5 Domain Error', 'last_known_good 與 unavailable 都有明確標記');
} catch (e) { bad('5 Domain Error', e); }

/* ── 6. DIS BLOCKED → 明確呈現（含 12/01、12/03）──────── */
try {
  const html = L.render(baseBundle());
  assert(html.includes('資料完整性 BLOCKED'), '缺 BLOCKED 標題');
  assert(html.includes('暫停發布'), '缺市場結論暫停');
  assert(html.includes('2026-12-01'), '缺第一金 12/01');
  assert(html.includes('2026-12-03'), '缺安聯 12/03');
  assert(html.includes('第一金保單'), '缺第一金標籤');
  assert(html.includes('安聯保單'), '缺安聯標籤');
  ok('6 DIS BLOCKED', 'L2 BLOCKED／暫停發布／第一金 12-01／安聯 12-03 全數呈現');
} catch (e) { bad('6 DIS BLOCKED', e); }

/* ── 7. Valuation 缺口 → 明確揭露 ─────────────────────── */
try {
  const html = L.render(baseBundle());
  assert(html.includes('-13.99'), '缺覆蓋差 -13.99%');
  assert(html.includes('1,254,824'), '缺未覆蓋金額');
  assert(html.includes('安聯 B'), '缺安聯 B');
  assert(html.includes('47%'), '缺覆蓋率 47%');
  assert(html.includes('估值完整性'), '未說明是完整性問題而非單純過期');
  ok('7 Valuation 缺口', '-13.99%／1,254,824／安聯B 47%／完整性說明');
} catch (e) { bad('7 Valuation 缺口', e); }

/* ── 8. 重複載入 → 不重複渲染 ─────────────────────────── */
try {
  const { doc, nodes } = makeDoc();
  globalThis.document = doc;
  L.mount(baseBundle());
  L.mount(baseBundle());
  L.mount(baseBundle());
  const hosts = nodes.filter(n => n.id === 'live-freshness');
  assert(hosts.length === 1, `應只有 1 個節點，實得 ${hosts.length}`);
  assert(hosts[0].innerHTML.includes('資料新鮮度'), '內容未寫入');
  ok('8 重複載入', '三次 mount 只有 1 個 #live-freshness');
} catch (e) { bad('8 重複載入', e); }

/* ── 9. 舊版快取 → 必須 cache-bust ─────────────────────── */
try {
  const { doc } = makeDoc();
  globalThis.document = doc;
  let called = null;
  globalThis.fetch = (url, opt) => { called = { url, opt }; return Promise.reject(new Error('x')); };
  L.boot();
  await new Promise(r => setTimeout(r, 10));
  assert(called, '未呼叫 fetch');
  assert(called.url.startsWith('data/live_bundle.json?_t='), `URL 未帶時間戳：${called.url}`);
  assert(called.opt && called.opt.cache === 'no-store', '未設 cache:no-store');
  const html = L.render(Object.assign(baseBundle(), { bundle_date: '2026-12-01' }));
  assert(html.includes('天未更新'), 'bundle 過舊未警告');
  ok('9 舊版快取', '_t= 時間戳 + no-store + bundle 過舊警告');
} catch (e) { bad('9 舊版快取', e); }

/* ── 10. 持股資料不得進入公開 Bundle（前端層）────────── */
try {
  const b = baseBundle();
  const html = L.render(b);
  assert(!html.includes('top_stocks'), '前端不應讀取持股層');
  assert(!html.includes('台積電'), '前端不應出現個股名稱');
  ok('10 持股資料', '前端不引用持股層，payload 僅整體穿透');
} catch (e) { bad('10 持股資料', e); }

/* ── 11. 治理：不得改動既有數字節點 ────────────────────── */
try {
  const { doc, pen } = makeDoc();
  globalThis.document = doc;
  pen.innerHTML = '既有總資產 26,112,385';
  L.mount(baseBundle());
  assert(pen.innerHTML === '既有總資產 26,112,385', '#pen-card 被改寫');
  ok('11 不動既有數字', '#pen-card（總資產／穿透）逐字未變');
} catch (e) { bad('11 不動既有數字', e); }

/* ── 12. schema 不符 → 靜默 ────────────────────────────── */
try {
  let threw = false;
  try { L.render({ domains: {} }); } catch (e) { threw = true; }
  assert(threw, '缺 schema_version 應拒絕渲染');
  const { doc, nodes } = makeDoc();
  globalThis.document = doc;
  globalThis.fetch = () => Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve({ domains: {} }) });
  L.boot();
  await new Promise(r => setTimeout(r, 20));
  assert(nodes.length === 0, 'schema 不符不應插入節點');
  ok('12 Schema 不符', '拒絕渲染、靜默保留烤版');
} catch (e) { bad('12 Schema 不符', e); }

/* ── 13-24：L1-B 四區塊接管 ──────────────────────────── */

/* 13. 四區塊正常顯示 */
try {
  const html = L.renderBlocks(baseBundle());
  ['📊 估值（基金 NAV）', '📉 回撤', '📈 TWR 績效', '🧾 資料完整性與法人流向'].forEach(t => {
    assert(html.includes(t), `缺區塊：${t}`);
  });
  ok('13 四區塊顯示', '估值／回撤／TWR／DIS 四張卡都在');
} catch (e) { bad('13 四區塊顯示', e); }

/* 14. 數字逐欄一致（值取自 bundle，不是寫死猜的） */
try {
  const b = baseBundle();
  b.domains.drawdown.payload = {
    month: '2026-12', period: { start: '2026-11-30', end: '2026-12-04', days: 5 },
    assets: { start: 25739419, end: 26112385, chg: 372966, pct: 1.449007 },
    peak: { date: '2026-11-30', value: 25739419 }, trough: { date: '2026-11-30', value: 25739419 },
    p2t: { chg: 0, pct: 0 }, local_peak_to_trough: { chg: 0, pct: 0 },
    attrib_top3: [{ label: '證券', start: 2564480, end: 2545420, chg: -19060, pct: -0.743231, share: 100 }],
    attrib_closure_gap: null
  };
  b.domains.twr.payload = {
    date: '2026-12-06', mode: 'advisory', result: 'PASS', exit_code: 0,
    canonical: { ym: '2026-12', asof: '2026-12-06', twr_pct: 0.590372, twr_reliable: true, days: 6, snap_date: '2026-12-06' },
    diff_pp: 0,
    checks: [{ id: 'A_SOURCE', status: 'PASS', detail: 'x' }, { id: 'B_PERF_PAGE', status: 'PASS', detail: 'y' }]
  };
  b.domains.radar.payload = Object.assign({}, b.domains.radar.payload, {
    last_run: '2026-12-05T13:01:49', 外資連日: [-267118057, 34376843475, -41218359239],
    外資連日_日期: '2026-12-04', cot: { 黃金: { net: 151238, date: '2026-12-01' }, 原油: { net: -12838, date: '2026-12-01' } },
    sector_flow_摘要: { 台股總結: '三大法人淨買賣（股數）：科技 +169百萬股' }
  });
  const html = L.renderBlocks(b);
  const must = {
    '覆蓋差 -13.99%': html.includes('-13.99%'),
    '未覆蓋 1,254,824': html.includes('1,254,824'),
    '安聯B 47%': html.includes('47%'),
    '回撤 0.00%': html.includes('0.00%'),
    '峰 2026-11-30': html.includes('2026-11-30'),
    'TWR 0.5904%': html.includes('0.5904%'),
    '6 個估值日': html.includes('6 個估值日'),
    '外資 -412.2 億': html.includes('-412.2 億'),
    'COT 黃金 151,238': html.includes('151,238')
  };
  Object.entries(must).forEach(([k, v]) => assert(v, `數字未出現：${k}`));
  ok('14 數字逐欄一致', Object.keys(must).length + ' 個關鍵值與 bundle 完全相同');
} catch (e) { bad('14 數字逐欄一致', e); }

/* 15. TWR 計算時點必須標示（不得混用盤中） */
try {
  const b = baseBundle();
  b.domains.twr.payload = {
    date: '2026-12-06', mode: 'advisory', result: 'PASS', diff_pp: 0,
    canonical: { ym: '2026-12', asof: '2026-12-06', twr_pct: 0.590372, twr_reliable: true, days: 6, snap_date: '2026-12-06' },
    checks: []
  };
  const html = L.renderBlocks(b);
  assert(html.includes('收盤估值口徑'), '未標示收盤口徑');
  assert(html.includes('非盤中即時'), '未明示非盤中');
  const b2 = baseBundle();                       // 沒有 snap_date 時必須誠實說「未標記」
  b2.domains.twr.payload = { canonical: { twr_pct: 0.5 }, checks: [] };
  assert(L.renderBlocks(b2).includes('計算時點未標記'), '缺 snap_date 竟未標記');
  ok('15 TWR 時點', '收盤口徑明示；缺時點時誠實標「未標記」');
} catch (e) { bad('15 TWR 時點', e); }

/* 16. DIS BLOCKED 為硬性阻擋（前端載入成功也不解除） */
try {
  const html = L.renderBlocks(baseBundle());
  assert(html.includes('暫停發布（BLOCKED 為硬性阻擋）'), '未標示硬性阻擋');
  assert(html.includes('允許發布') === false, '不應出現允許發布');
  ok('16 DIS 硬性阻擋', '載入成功仍顯示暫停發布');
} catch (e) { bad('16 DIS 硬性阻擋', e); }

/* 17. 法人流向（DIS 區塊） */
try {
  const b = baseBundle();
  b.domains.radar.payload = Object.assign({}, b.domains.radar.payload, {
    外資連日: [-267118057, 34376843475, -41218359239], 外資連日_日期: '2026-12-04',
    cot: { 黃金: { net: 151238, date: '2026-12-01' } }, sector_flow_摘要: { 台股總結: '科技 +169百萬股' }
  });
  const html = L.renderBlocks(b);
  assert(html.includes('外資連日'), '缺外資連日');
  assert(html.includes('2026-12-04'), '缺外資日期');
  assert(html.includes('COT 黃金'), '缺 COT');
  assert(html.includes('科技 +169百萬股'), '缺產業流向');
  ok('17 法人流向', '外資連日 3 筆＋COT＋產業流向');
} catch (e) { bad('17 法人流向', e); }

/* 18. 一個 domain 過期，其他正常（不得整頁變色） */
try {
  const b = baseBundle();
  b.domains.valuation.status = 'stale';
  b.domains.valuation.lag_days = 9;
  b.domains.valuation.source_as_of = '2026-11-28';
  const html = L.renderBlocks(b);
  assert(html.includes('落後 9 天'), '未標落後天數');
  assert(html.includes('📈 TWR 績效'), 'TWR 卡應仍在');
  assert(html.includes('#34d399'), '正常區塊應仍有綠燈');
  ok('18 單一 domain 過期', '估值標落後 9 天，其餘卡片照常');
} catch (e) { bad('18 單一 domain 過期', e); }

/* 19. last-known-good 在區塊內也要標示 */
try {
  const b = baseBundle();
  b.domains.drawdown.status = 'missing';
  b.domains.drawdown.payload_origin = 'last_known_good';
  b.domains.drawdown.payload_source_as_of = '2026-12-04';
  const html = L.render(b) + L.renderBlocks(b);
  assert(html.includes('沿用最後有效值(2026-12-04)'), '區塊未標 last-known-good');
  ok('19 last-known-good', '沿用值有明確標記與原始資料日');
} catch (e) { bad('19 last-known-good', e); }

/* 20. 重複載入不重複產生區塊 */
try {
  const { doc, nodes } = makeDoc();
  globalThis.document = doc;
  L.mount(baseBundle());
  L.mount(baseBundle());
  const hosts = nodes.filter(n => n.id === 'live-blocks');
  assert(hosts.length === 1, `#live-blocks 應只有 1 個，實得 ${hosts.length}`);
  const cards = (hosts[0].innerHTML.match(/📊 估值|📉 回撤|📈 TWR|🧾 資料完整性/g) || []).length;
  assert(cards === 4, `卡片數應為 4，實得 ${cards}`);
  ok('20 重複載入', '只有 1 個容器、4 張卡');
} catch (e) { bad('20 重複載入', e); }

/* 21. Bundle 失敗 → 連區塊都不產生（完整 fallback） */
try {
  const { doc, nodes } = makeDoc();
  globalThis.document = doc;
  globalThis.fetch = () => Promise.resolve({ ok: false, status: 404 });
  L.boot();
  await new Promise(r => setTimeout(r, 30));
  assert(nodes.filter(n => n.id === 'live-blocks').length === 0, '404 仍建立了區塊容器');
  ok('21 失敗 fallback', '404 時不產生任何節點，烤版完整');
} catch (e) { bad('21 失敗 fallback', e); }

/* 22. 不改動既有節點（回歸） */
try {
  const { doc, pen } = makeDoc();
  globalThis.document = doc;
  pen.innerHTML = '總資產 26,112,385｜現金 2,145,414';
  L.mount(baseBundle());
  assert(pen.innerHTML === '總資產 26,112,385｜現金 2,145,414', '#pen-card 被改寫');
  ok('22 不動既有數字', '總資產／現金節點逐字未變');
} catch (e) { bad('22 不動既有數字', e); }

/* 23. NAV 已更新但缺口仍在 → 不得因此宣稱正常 */
try {
  const b = baseBundle();
  b.domains.valuation.status = 'ok';
  b.domains.valuation.lag_days = 0;
  b.domains.valuation.source_as_of = '2026-12-07';
  b.domains.valuation.payload.date = '2026-12-07';
  const html = L.render(b) + L.renderBlocks(b);
  assert(html.includes('NAV 更新 ≠ 估值完整性改善'), '卡片未警告完整性');
  assert(html.includes('-13.99%'), '缺口消失了');
  assert(html.includes('1,254,824'), '未覆蓋金額消失');
  ok('23 NAV 更新≠完整', '日期變新仍保留缺口與警告');
} catch (e) { bad('23 NAV 更新≠完整', e); }

/* 24. 區塊不含持股層（市場法人流向文字屬公開市場資料，不算持股層） */
try {
  const html = L.renderBlocks(baseBundle());
  // 持股層判準：不得出現 holdings / top_stocks / 持股比重 / 成本 / 股數部位
  ['top_stocks', 'holdings', '持股比重', '成本', 'shares_held'].forEach(k => {
    assert(!html.includes(k), `出現持股層欄位：${k}`);
  });
  assert(!/持股\s*\d/.test(html), '出現持股數量');
  ok('24 無持股層', '無 holdings／top_stocks／成本／持股數量欄位');
} catch (e) { bad('24 無持股層', e); }

/* 25. 半殘 payload：單卡失敗不影響其他三卡（CIO 第二輪指出的缺口） */
try {
  const b = baseBundle();
  b.domains.valuation.payload = { date: '2026-12-06' };   // 缺 total/accounts
  const html = L.renderBlocks(b);
  assert(html.includes('此區資料不完整'), '缺欄位的卡未標示不完整');
  assert(html.includes('📉 回撤') && html.includes('📈 TWR 績效') && html.includes('🧾 資料完整性'), '其他三卡被連帶吃掉');
  assert(!html.includes('NaN') && !html.includes('undefined'), '出現 NaN/undefined');
  ok('25 半殘 payload', '故障卡標示不完整、其餘三卡正常、無 NaN');
} catch (e) { bad('25 半殘 payload', e); }

/* 26. 日期以來源字串直出（不經 Date 轉換，避免 +08:00 位移） */
try {
  const b = baseBundle();
  const one = { estimated_twd: 1, truth_twd: 1, diff_twd: 0, diff_pct: 0, coverage_pct: 100 };
  b.domains.valuation.payload = { date: '2026-12-06', nav_oldest: '2026-12-03', fx_date: '2026-11-16',
    accounts: { allianz_a: one, allianz_b: one, firstjin: one },
    total: { estimated_twd: 3, truth_twd: 3, diff_twd: 0, diff_pct: 0, uncovered_truth_twd: 0 } };
  const html = L.renderBlocks(b);
  assert(html.includes('2026-12-03'), 'NAV 最舊日未原樣呈現');
  assert(!html.includes('12/3/2026') && !html.includes('12月3日'), '日期被本地化轉換（有時區風險）');
  ok('26 日期原樣', '日期以來源字串直出，不經 Date 轉換');
} catch (e) { bad('26 日期原樣', e); }

console.log(`\n${'='.repeat(60)}\n${pass} PASS / ${fail} FAIL`);
process.exit(fail ? 1 : 0);
