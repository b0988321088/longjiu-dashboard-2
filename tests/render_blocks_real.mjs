import { pathToFileURL } from 'node:url';
import fs from 'node:fs';
globalThis.__LJ_LIVE_TEST = true;
await import(pathToFileURL(process.cwd() + '/assets/live_freshness.js').href);
const b = JSON.parse(fs.readFileSync(fs.existsSync('data/live_bundle.json') ? 'data/live_bundle.json' : 'OUT/live_bundle.json', 'utf8'));
const html = globalThis.__ljLive.renderBlocks(b);
const must = {
  '估值卡': html.includes('📊 估值（基金 NAV）'),
  '覆蓋差 -13.99%': html.includes('-13.99%'),
  '未覆蓋 1,254,824': html.includes('1,254,824'),
  '安聯B 47%': html.includes('47%'),
  '回撤卡': html.includes('📉 回撤'),
  '回撤 0.00%': html.includes('0.00%'),
  'TWR 卡': html.includes('📈 TWR 績效'),
  'TWR 0.5904%': html.includes('0.5904%'),
  '收盤口徑': html.includes('收盤估值口徑'),
  'DIS 卡': html.includes('🧾 資料完整性與法人流向'),
  'L2 BLOCKED': html.includes('BLOCKED'),
  '暫停發布': html.includes('暫停發布'),
  '外資連日': html.includes('外資連日'),
  '無持股層': !html.includes('top_stocks')
};
Object.entries(must).forEach(([k,v])=>console.log(`${v?'PASS':'FAIL'}  ${k}`));
console.log('blocks HTML bytes:', Buffer.byteLength(html));
process.exit(Object.values(must).every(Boolean)?0:1);
