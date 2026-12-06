// 量測 #live-blocks 內部是否有元素超出視窗（390/360 真實寬度）
import puppeteer from 'puppeteer-core';

const CHROME = 'C:/Program Files/Google/Chrome/Application/chrome.exe';
const OK = 'file:///C:/Users/bot/Desktop/longjiu_l0_sandbox/preview/preview_ok.html';

const b = await puppeteer.launch({ executablePath: CHROME, headless: true, args: ['--no-sandbox', '--disable-gpu'] });
for (const w of [390, 360, 320]) {
  const p = await b.newPage();
  await p.setViewport({ width: w, height: 844, deviceScaleFactor: 2, isMobile: true, hasTouch: true });
  await p.goto(OK, { waitUntil: 'load' });
  await new Promise(r => setTimeout(r, 1000));
  const r = await p.evaluate(() => {
    const blk = document.getElementById('live-blocks');
    const out = { blocks: !!blk, cards: 0, cardsInView: 0, inBlocksOverflow: [], docScroll: document.documentElement.scrollWidth, docClient: document.documentElement.clientWidth };
    if (!blk) return out;
    const cards = [...blk.querySelectorAll('.luxury-card')];
    out.cards = cards.length;
    cards.forEach(c => { const q = c.getBoundingClientRect(); if (q.right <= window.innerWidth + 1 && q.left >= -1) out.cardsInView++; });
    blk.querySelectorAll('*').forEach(el => {
      const q = el.getBoundingClientRect();
      if (q.width > 0 && q.right > window.innerWidth + 1) {
        out.inBlocksOverflow.push({ tag: el.tagName, right: Math.round(q.right), txt: (el.textContent || '').trim().slice(0, 30) });
      }
    });
    return out;
  });
  console.log(JSON.stringify({ width: w, ...r }));
  await p.close();
}
await b.close();
