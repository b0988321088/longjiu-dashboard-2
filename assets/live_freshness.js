/* live_freshness.js — 龍九資料回流：新鮮度列＋狀態警示（L1-A）
 *
 * 契約：
 *   · 只 fetch 一次 data/live_bundle.json（必須字面路徑，gen_pages_allowlist 才掃得到）
 *   · 只「新增」一條列，不改任何既有數字（總資產／績效／現金／風險全部不動）
 *   · fetch 失敗、格式錯誤、schema 不符 → 完全靜默，保留 HTML 烤版
 *   · 重複呼叫不重複渲染（同一個 #live-freshness 覆寫內容）
 *
 * 測試：__LJ_LIVE_TEST 為真時不自動 boot（由測試自行呼叫 render/mount）。
 */
(function (root) {
  'use strict';

  var LBL = {
    macro: '宏觀', drawdown: '回撤', twr: 'TWR', dis: '資料完整性',
    radar: '資金雷達', valuation: '估值', verifier: '驗證器', penetration: '穿透'
  };
  var COLOR = {
    ok: '#22c55e', stale: '#f59e0b', expired: '#ef4444', missing: '#ef4444', error: '#ef4444'
  };
  var TITLE = {
    ok: '正常', stale: '落後', expired: '過期', missing: '缺檔', error: '錯誤'
  };

  function esc(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
  }
  function num(n) {
    if (n == null || isNaN(n)) return '—';
    return Number(n).toLocaleString('en-US');
  }
  function stamp(t) { return String(t || '').replace('T', ' ').slice(0, 16); }
  function dayDiff(a, b) {          // b - a，單位天；無法計算回 null
    var x = Date.parse(a + 'T00:00:00Z'), y = Date.parse(b + 'T00:00:00Z');
    if (isNaN(x) || isNaN(y)) return null;
    return Math.round((y - x) / 86400000);
  }

  /* ── 單一 domain 的狀態晶片 ───────────────────────────── */
  function chip(name, d) {
    var st = d.status || 'error';
    var color = COLOR[st] || '#ef4444';
    var asof = d.source_as_of || '—';
    var lag = (d.lag_days == null) ? '' : ('· 落後 ' + d.lag_days + ' 天');
    var origin = '';
    if (d.payload_origin === 'last_known_good') {
      origin = '<span style="color:#fbbf24">· 沿用最後有效值(' + esc(d.payload_source_as_of || '—') + ')</span>';
    } else if (d.payload_origin === 'unavailable') {
      origin = '<span style="color:#ef4444">· 無可用資料</span>';
    }
    return '<span title="' + esc(TITLE[st] || st) + '" style="display:inline-flex;align-items:center;gap:6px;'
      + 'padding:3px 8px;border-radius:999px;background:rgba(148,163,184,.12);font-size:11px;color:#cbd5e1">'
      + '<span style="width:7px;height:7px;border-radius:50%;background:' + color + '"></span>'
      + '<b style="color:#e2e8f0">' + esc(LBL[name] || name) + '</b>'
      + '<span style="color:#94a3b8">' + esc(asof) + lag + '</span>' + origin + '</span>';
  }

  function box(color, title, lines) {
    var body = (lines || []).map(function (t) {
      return '<div style="font-size:11.5px;color:#cbd5e1;line-height:1.6">' + t + '</div>';
    }).join('');
    return '<div style="margin-top:8px;padding:8px 10px;border-left:3px solid ' + color
      + ';background:rgba(15,23,42,.55);border-radius:6px">'
      + '<div style="font-size:12px;font-weight:700;color:' + color + '">' + title + '</div>' + body + '</div>';
  }

  /* ── DIS：L2 BLOCKED ──────────────────────────────────── */
  function disBlock(d) {
    var p = d.payload || {};
    var layers = p.layers || {};
    if (p.status !== 'BLOCKED' && layers.L2_financial !== 'BLOCKED') return '';
    var lines = [];
    if (p.market_conclusion_allowed === false) {
      lines.push('市場結論：<b style="color:#fca5a5">暫停發布</b>（資料完整性未通過）');
    }
    (p.items || []).forEach(function (it) {
      var v = it.value, txt;
      if (v == null) { txt = '—'; }
      else if (typeof v === 'string') { txt = esc(v); }
      else if (typeof v === 'object') {
        var parts = [];
        for (var k in v) { if (v[k]) parts.push(esc(k) + ' ' + esc(v[k])); }
        txt = parts.join('／');
      } else { txt = esc(v); }
      var mark = (it.status && it.status !== 'PASS')
        ? ' <span style="color:#fbbf24">[' + esc(it.status) + ']</span>' : '';
      lines.push(esc(it.label || it.key) + '：' + txt + mark);
    });
    var origin = (d.payload_origin === 'last_known_good')
      ? '<div style="font-size:11px;color:#fbbf24">※ 本區為最後有效值（' + esc(d.payload_source_as_of || '—') + '），本次來源失敗</div>' : '';
    return box('#ef4444', '🔴 資料完整性 BLOCKED（L2 財務層）', lines) + origin;
  }

  /* ── Valuation：覆蓋率缺口 ────────────────────────────── */
  function valuationBlock(d) {
    var p = d.payload || {};
    var t = p.total || {};
    var pct = (typeof t.diff_pct === 'number') ? t.diff_pct : null;
    if (pct == null || pct > -5) return '';
    var acc = p.accounts || {};
    var b = acc.allianz_b || {};
    var lines = [
      '估值覆蓋差 <b style="color:#fbbf24">' + pct.toFixed(2) + '%</b>'
        + '（估算 ' + num(t.estimated_twd) + ' vs 真值 ' + num(t.truth_twd) + '）',
      '未覆蓋金額 <b>' + num(t.uncovered_truth_twd) + '</b> 元'
    ];
    if (b.coverage_pct != null) {
      lines.push('安聯 B：覆蓋率 <b>' + b.coverage_pct + '%</b>'
        + '（估算 ' + num(b.estimated_twd) + '／真值 ' + num(b.truth_twd)
        + '，差 ' + num(b.diff_twd) + '）');
    }
    lines.push('這不只是「資料過期」，是<b>估值完整性</b>問題；含真值修正後差 '
      + (t.diff_incl_pct == null ? '—' : t.diff_incl_pct.toFixed(2) + '%'));
    var origin = (d.payload_origin === 'last_known_good')
      ? '<div style="font-size:11px;color:#fbbf24">※ 本區為最後有效值（' + esc(d.payload_source_as_of || '—') + '），本次來源失敗</div>' : '';
    return box('#f59e0b', '⚠️ 估值覆蓋率警告', lines) + origin;
  }

  /* ── 四區塊接管（L1-B）：估值／回撤／TWR／DIS ─────────── */

  var CARD_TITLE = {
    valuation: '📊 估值（基金 NAV）',
    drawdown: '📉 回撤',
    twr: '📈 TWR 績效',
    dis: '🧾 資料完整性與法人流向'
  };
  function cardHead(name, d) {
    var st = (d && d.status) || 'error';
    var color = COLOR[st] || '#ef4444';
    var asof = (d && d.source_as_of) || '—';
    return '<div style="display:flex;align-items:baseline;justify-content:space-between;gap:8px;flex-wrap:wrap">'
      + '<div style="font-size:13px;font-weight:800;color:#e2e8f0">' + CARD_TITLE[name] + '</div>'
      + '<div style="font-size:11px;color:#94a3b8">來源日 <b style="color:' + color + '">' + esc(asof) + '</b>'
      + (d && d.lag_days != null ? '（落後 ' + d.lag_days + ' 天）' : '') + '</div></div>';
  }
  function row(k, v, opt) {
    opt = opt || {};
    return '<div style="display:flex;flex-wrap:wrap;justify-content:space-between;gap:2px 10px;'
      + 'font-size:11.5px;padding:2px 0;border-bottom:1px solid rgba(148,163,184,.08);max-width:100%">'
      + '<span style="color:#94a3b8;white-space:nowrap;flex:0 0 auto">' + k + '</span>'
      + '<span style="color:' + (opt.color || '#e2e8f0') + ';font-weight:' + (opt.bold ? 700 : 500)
      + ';text-align:right;flex:1 1 auto;min-width:0;overflow-wrap:anywhere;word-break:break-word">' + v + '</span></div>';
  }
  function wrap(name, d, inner, accent) {
    var st = (d && d.status) || 'error';
    var color = accent || COLOR[st] || '#334155';
    return '<div class="luxury-card p-4 mb-4" style="border-left:3px solid ' + color + ';max-width:100%;box-sizing:border-box;overflow-wrap:anywhere">'
      + cardHead(name, d) + inner + '</div>';
  }
  function pct(v, n) { return (v == null || isNaN(v)) ? '—' : (Number(v).toFixed(n == null ? 2 : n) + '%'); }

  function valuationCard(d) {
    var p = (d && d.payload) || {}, acc = p.accounts || {}, t = p.total || {};
    if (!p.date || !p.total || !p.accounts) throw new Error('valuation incomplete');
    var inner = '';
    ['allianz_a', 'allianz_b', 'firstjin'].forEach(function (k) {
      var a = acc[k], label = { allianz_a: '安聯 A', allianz_b: '安聯 B', firstjin: '第一金' }[k];
      if (!a) return;
      inner += row(label,
        num(a.estimated_twd) + ' / ' + num(a.truth_twd)
        + '（<b style="color:' + (a.diff_pct <= -5 ? '#f87171' : '#e2e8f0') + '">' + pct(a.diff_pct) + '</b>'
        + '・覆蓋 ' + (a.coverage_pct == null ? '—' : a.coverage_pct + '%') + '）');
    });
    if (t.diff_pct != null) {
      inner += '<div style="margin-top:6px;padding-top:6px;border-top:1px dashed rgba(148,163,184,.2)">'
        + row('合計估算／真值', num(t.estimated_twd) + ' / ' + num(t.truth_twd), { bold: 1 })
        + row('覆蓋差', '<b style="color:' + (t.diff_pct <= -5 ? '#f87171' : '#e2e8f0') + '">'
          + pct(t.diff_pct) + '</b>', { bold: 1 })
        + row('未覆蓋金額', '<b style="color:#fbbf24">' + num(t.uncovered_truth_twd) + '</b> 元', { bold: 1 })
        + '</div>';
    }
    var oldest = p.nav_oldest ? ('最舊 NAV ' + esc(p.nav_oldest)) : '';
    var fx = p.fx_date ? ('匯率日 ' + esc(p.fx_date)) : '';
    inner += '<div style="margin-top:6px;font-size:10.5px;color:#94a3b8">'
      + '資料日 ' + esc(p.date || '—') + '｜' + oldest + '｜' + fx
      + '｜<span style="color:#fbbf24">NAV 更新 ≠ 估值完整性改善</span></div>';
    return wrap('valuation', d, inner);
  }

  function drawdownCard(d) {
    var p = (d && d.payload) || {}, a = p.assets || {}, pd = p.period || {};
    if (!p.assets || !p.period || !p.p2t) throw new Error('drawdown incomplete');
    var pk = p.peak || {}, tr = p.trough || {}, p2t = p.p2t || {}, lp = p.local_peak_to_trough || {};
    var inner = '';
    inner += row('當期', esc(pd.start || '—') + ' → ' + esc(pd.end || '—')
      + (pd.days != null ? '（' + pd.days + ' 日）' : ''));
    if (a.end != null) {
      inner += row('資產', num(a.start) + ' → ' + num(a.end));
      inner += row('期間變動', '<b style="color:' + (a.chg >= 0 ? '#34d399' : '#f87171') + '">'
        + num(a.chg) + '（' + pct(a.pct) + '）</b>');
    }
    inner += row('當前回撤（峰→谷）', '<b style="color:' + (p2t.pct <= -2 ? '#f87171' : '#e2e8f0') + '">'
      + pct(p2t.pct) + '</b>'
      + (pk.date ? '（峰 ' + esc(pk.date) + ' ' + num(pk.value) + '）' : ''));
    inner += row('局部峰谷', pct(lp.pct) + (tr.date ? '（谷 ' + esc(tr.date) + ' ' + num(tr.value) + '）' : ''));
    (p.attrib_top3 || []).slice(0, 3).forEach(function (x) {
      inner += row('歸因・' + esc(x.label || ''), '<span style="color:' + (x.chg >= 0 ? '#34d399' : '#f87171') + '">'
        + num(x.chg) + '（' + pct(x.pct) + '）</span>');
    });
    if (p.attrib_closure_gap) {
      inner += '<div style="margin-top:4px;font-size:10.5px;color:#fbbf24">歸因閉環差 '
        + esc(JSON.stringify(p.attrib_closure_gap)).slice(0, 120) + '</div>';
    }
    inner += '<div style="margin-top:4px;font-size:10.5px;color:#94a3b8">計算基準：'
      + esc(pd.start || '—') + ' 起算｜公式與門檻沿用引擎，前端不重算</div>';
    return wrap('drawdown', d, inner);
  }

  function twrCard(d) {
    var p = (d && d.payload) || {}, c = p.canonical || {};
    if (!p.canonical || c.twr_pct == null) throw new Error('twr incomplete');
    var inner = '';
    inner += row('TWR', '<b style="font-size:15px;color:' + (c.twr_pct >= 0 ? '#34d399' : '#f87171') + '">'
      + pct(c.twr_pct, 4) + '</b>');
    inner += row('期間', esc(c.ym || '—') + '（' + (c.days == null ? '—' : c.days) + ' 個估值日，as-of '
      + esc(c.asof || '—') + '）');
    inner += row('一致性檢查', '<b style="color:' + (p.result === 'PASS' ? '#34d399' : '#f87171') + '">'
      + esc(p.result || '—') + '</b>（差 ' + (p.diff_pp == null ? '—' : p.diff_pp.toFixed(2)) + ' pp）');
    (p.checks || []).slice(0, 3).forEach(function (x) {
      inner += row('・' + esc(x.id), '<span style="color:' + (x.status === 'PASS' ? '#34d399' : '#f87171') + '">'
        + esc(x.status) + '</span> ' + esc(String(x.detail || '').slice(0, 48)));
    });
    var point = c.snap_date ? ('收盤估值口徑（' + esc(c.snap_date) + ' 收盤後估值，非盤中即時）') : '計算時點未標記';
    inner += '<div style="margin-top:4px;font-size:10.5px;color:' + (c.twr_reliable === false ? '#f87171' : '#94a3b8') + '">'
      + point + (c.twr_reliable === false ? '｜<b>本值標記為不可靠</b>' : '')
      + '｜模式 ' + esc(p.mode || '—') + '</div>';
    return wrap('twr', d, inner);
  }

  function yi(n) { return (n == null) ? '—' : (n / 1e8).toFixed(1) + ' 億'; }

  function disCard(d, radar) {
    var p = (d && d.payload) || {}, layers = p.layers || {};
    if (!p.layers || p.layers.L2_financial == null) throw new Error('dis incomplete');
    var inner = '';
    var l2 = layers.L2_financial || '—';
    inner += row('L1 市場／L2 財務／L3 敘事',
      '<span style="color:' + (layers.L1_market === 'PASS' ? '#34d399' : '#f87171') + '">' + esc(layers.L1_market || '—') + '</span>'
      + ' ／ <b style="color:' + (l2 === 'PASS' ? '#34d399' : '#ef4444') + '">' + esc(l2) + '</b>'
      + ' ／ <span style="color:' + (layers.L3_narrative === 'PASS' ? '#34d399' : '#f87171') + '">' + esc(layers.L3_narrative || '—') + '</span>');
    inner += row('市場結論', p.market_conclusion_allowed
      ? '<b style="color:#34d399">允許發布</b>'
      : '<b style="color:#ef4444">暫停發布（BLOCKED 為硬性阻擋）</b>');
    (p.items || []).forEach(function (it) {
      var v = it.value, txt;
      if (v == null) txt = '—';
      else if (typeof v === 'string') txt = esc(v);
      else if (typeof v === 'object') {
        var parts = [];
        for (var k in v) { if (v[k]) parts.push(esc(k) + ' ' + esc(v[k])); }
        txt = parts.join('／');
      } else txt = esc(v);
      inner += row(esc(it.label || it.key), txt + ' <span style="color:' + (it.status === 'PASS' ? '#34d399' : '#fbbf24') + '">['
        + esc(it.status || '') + ']</span>');
    });
    if (radar) {
      var rp = radar.payload || {};
      var flows = rp['外資連日'] || [];
      if (flows.length) {
        inner += '<div style="margin-top:6px;padding-top:6px;border-top:1px dashed rgba(148,163,184,.2)">'
          + row('外資連日（' + esc(rp['外資連日_日期'] || '—') + '）',
            flows.map(function (x) {
              return '<span style="color:' + (x >= 0 ? '#34d399' : '#f87171') + '">' + yi(x) + '</span>';
            }).join(' → ')) + '</div>';
      }
      var cot = rp.cot || {};
      if (cot['黃金'] || cot['原油']) {
        inner += row('COT 黃金', cot['黃金'] ? (num(cot['黃金'].net) + '（' + esc(cot['黃金'].date || '') + '）') : '—');
        inner += row('COT 原油', cot['原油'] ? (num(cot['原油'].net) + '（' + esc(cot['原油'].date || '') + '）') : '—');
      }
      var sf = rp.sector_flow_摘要 || {};
      if (sf['台股總結']) {
        inner += '<div style="margin-top:4px;font-size:10.5px;color:#94a3b8">法人流向（'
          + esc(rp.last_run ? String(rp.last_run).slice(0, 10) : '—') + '）：'
          + esc(String(sf['台股總結']).slice(0, 90)) + '…</div>';
      }
    }
    var accent = (l2 === 'BLOCKED') ? '#ef4444' : null;
    return wrap('dis', d, inner, accent);
  }

  function renderBlocks(b) {
    var dom = (b && b.domains) || {};
    var html = '';
    // 每張卡獨立 try：單一 domain 欄位缺漏不得讓其他三張卡消失（也不得渲染半張假卡）
    function safe(name, d, fn) {
      if (!d) return '';
      try { return fn(); } catch (e) {
        return '<div class="luxury-card p-4 mb-4" style="border-left:3px solid #ef4444">'
          + '<div style="font-size:13px;font-weight:800;color:#fecaca">' + CARD_TITLE[name] + '</div>'
          + '<div style="font-size:11.5px;color:#94a3b8">此區資料不完整，已跳過渲染（其餘區塊不受影響）</div></div>';
      }
    }
    html += safe('valuation', dom.valuation, function () { return valuationCard(dom.valuation); });
    html += safe('drawdown', dom.drawdown, function () { return drawdownCard(dom.drawdown); });
    html += safe('twr', dom.twr, function () { return twrCard(dom.twr); });
    html += safe('dis', dom.dis, function () { return disCard(dom.dis, dom.radar); });
    return html;
  }

  function mountBlocks(b) {
    var doc = root.document;
    if (!doc) return null;
    var host = doc.getElementById('live-blocks');
    if (!host) {                              // 首次：掛在新鮮度列之後（不需改 index 標記）
      host = doc.createElement('div');
      host.id = 'live-blocks';
      var main = doc.querySelector ? doc.querySelector('main') : null;
      var fresh = doc.getElementById('live-freshness');
      var pen = doc.getElementById('pen-card');
      if (main) { main.insertBefore(host, main.firstChild || null); }
      else if (fresh && fresh.parentNode) { fresh.parentNode.insertBefore(host, fresh.nextSibling || null); }
      else if (pen && pen.parentNode) { pen.parentNode.insertBefore(host, pen); }
      else if (doc.body) { doc.body.insertBefore(host, doc.body.firstChild); }
      else { return null; }
    }
    host.innerHTML = renderBlocks(b);
    return host;
  }

  /* ── 主渲染（純函式：只回 HTML 字串，方便測試）───────── */
  function render(b) {
    if (!b || typeof b !== 'object') throw new Error('bundle 非物件');
    if (!b.schema_version) throw new Error('缺少 schema_version');
    if (!b.domains || typeof b.domains !== 'object') throw new Error('缺少 domains');

    var dom = b.domains;
    var html = '';
    var gen = stamp(b.bundle_generated_at);
    var lateDays = b.bundle_date ? dayDiff(b.bundle_date, new Date().toISOString().slice(0, 10)) : null;

    html += '<div style="font-size:11px;color:#94a3b8;margin-bottom:6px">'
      + '資料新鮮度 ｜ bundle 產生 ' + esc(gen)
      + ' ｜ 下列日期為<b style="color:#cbd5e1">各來源實際資料日</b>（非產生時間）</div>';

    if (lateDays != null && lateDays >= 2) {
      html += '<div style="font-size:11px;color:#fbbf24;margin-bottom:6px">'
        + '⚠️ 此 bundle 已 ' + lateDays + ' 天未更新，看到的可能是舊資料</div>';
    }

    html += '<div style="display:flex;flex-wrap:wrap;gap:6px">';
    for (var name in LBL) { if (dom[name]) html += chip(name, dom[name]); }
    html += '</div>';

    if (dom.dis) html += disBlock(dom.dis);
    if (dom.valuation) html += valuationBlock(dom.valuation);

    // 其他告警（排除已被上面兩個區塊表達的）
    var shown = { MARKET_CONCLUSION_BLOCKED: 1, ESTIMATE_GAP: 1 };
    var rest = (b.alerts || []).filter(function (a) { return !shown[a.code]; });
    if (rest.length) {
      var lines = rest.slice(0, 4).map(function (a) {
        return '⚠️ ' + esc(a.domain) + '：' + esc(a.message);
      });
      html += box('#f59e0b', '其他資料狀態', lines);
    }
    return html;
  }

  /* ── 掛載（冪等：重複呼叫只覆寫同一個節點）────────────── */
  function mount(b) {
    var doc = root.document;
    if (!doc) return null;
    var html = render(b);
    var host = doc.getElementById('live-freshness');
    if (!host) {
      host = doc.createElement('div');
      host.id = 'live-freshness';
      host.className = 'luxury-card p-4 mb-4';
      var liveGrid = doc.getElementById('live-grid');   // 靠近頁首，不壓 KPI
      var pen = doc.getElementById('pen-card');
      if (liveGrid && liveGrid.parentNode) { liveGrid.parentNode.insertBefore(host, liveGrid); }
      else if (pen && pen.parentNode) { pen.parentNode.insertBefore(host, pen); }
      else if (doc.body) { doc.body.insertBefore(host, doc.body.firstChild); }
    }
    host.innerHTML = html;
    mountBlocks(b);            // L1-B：四區塊接管（無容器時自動略過）
    return host;
  }

  /* ── 取得（單次 fetch；失敗靜默）──────────────────────── */
  function boot() {
    if (!root.fetch) return;
    root.fetch('data/live_bundle.json?_t=' + Date.now(), { cache: 'no-store' })
      .then(function (r) {
        if (!r || !r.ok) throw new Error('HTTP ' + (r && r.status));
        return r.json();
      })
      .then(function (b) { mount(b); })
      .catch(function () { /* 保留 HTML 烤版，不做任何事 */ });
  }

  root.__ljLive = { render: render, mount: mount, boot: boot, _chip: chip,
                    renderBlocks: renderBlocks, mountBlocks: mountBlocks };

  if (!root.__LJ_LIVE_TEST) {
    if (root.document && root.document.readyState === 'loading') {
      root.document.addEventListener('DOMContentLoaded', boot);
    } else {
      boot();
    }
  }
})(typeof window !== 'undefined' ? window : globalThis);
