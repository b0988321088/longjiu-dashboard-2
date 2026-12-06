#!/usr/bin/env node
/* 用「真實」bundle 驗證前端渲染（不是 fixture）：確認實際數字有出現在畫面上。 */
import { pathToFileURL } from 'node:url';
import fs from 'node:fs';

globalThis.__LJ_LIVE_TEST = true;
await import(pathToFileURL(process.cwd() + '/assets/live_freshness.js').href);

const b = JSON.parse(fs.readFileSync(fs.existsSync('data/live_bundle.json') ? 'data/live_bundle.json' : 'OUT/live_bundle.json', 'utf8'));
const html = globalThis.__ljLive.render(b);

const checks = {
  'bundle 產生時間': /bundle 產生 \d{4}-\d{2}-\d{2} \d{2}:\d{2}/.test(html),
  '8 個 domain 晶片': (html.match(/border-radius:999px/g) || []).length === 8,
  'DIS BLOCKED 標題': html.includes('資料完整性 BLOCKED'),
  '市場結論暫停發布': html.includes('暫停發布'),
  '第一金 2026-12-01': html.includes('2026-12-01'),
  '安聯 2026-12-03': html.includes('2026-12-03'),
  '估值覆蓋差 -13.99': html.includes('-13.99'),
  '未覆蓋 1,254,824': html.includes('1,254,824'),
  '安聯 B 覆蓋率 47%': html.includes('47%'),
  '無個股／持股層': !html.includes('台積電') && !html.includes('top_stocks'),
  '無 26,112,385（不改既有數字）': !html.includes('26,112,385')
};

Object.entries(checks).forEach(([k, v]) => console.log(`${v ? 'PASS' : 'FAIL'}  ${k}`));
console.log('HTML bytes:', Buffer.byteLength(html));
process.exit(Object.values(checks).every(Boolean) ? 0 : 1);
