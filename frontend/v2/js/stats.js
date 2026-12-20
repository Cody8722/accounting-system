/**
 * stats.js — 統計：分類佔比甜甜圈 + 銀行／現金 + 月度收支長條 + 支出趨勢折線。
 * 串 GET stats（當月分類、位置拆分）、GET trends（近 6 月）、GET wallets/location-summary（目前餘額）。
 */

import { apiJson } from './api.js';
import { categoryMeta } from './config.js';
import { fmtMoney, escapeHtml } from './utils.js';
import { monthRange } from './store.js';
import { donut, bars, line } from './charts.js';
import { lockQueryParams, lockBadgeHtml, bindLockBadge, isLocked, lockSelection } from './lock.js';
import { LOCATION_META } from './wallet.js';

async function fetchData() {
  const { start, end } = monthRange();
  const lock = lockQueryParams();
  const [stats, trends, summary] = await Promise.all([
    apiJson(`/admin/api/accounting/stats?start_date=${start}&end_date=${end}${lock}`),
    apiJson(`/admin/api/accounting/trends?months=6${lock}`),
    // 目前餘額分布；抓不到只少這張卡，不影響其他統計
    apiJson('/admin/api/wallets/location-summary').catch(() => null),
  ]);
  return { stats, trends, summary };
}

/** 鎖定模式選了錢包時只算那些錢包（只鎖分類時餘額不分分類，照算全部） */
function lockedWallets(wallets) {
  const ids = isLocked() ? lockSelection().walletIds : [];
  return ids.length ? wallets.filter((w) => ids.includes(w.wallet_id)) : wallets;
}

const nonZero = (v) => Math.abs(v || 0) >= 0.005;

/** 銀行／現金：目前餘額分布（含各錢包）＋本期收支按位置拆 */
export function locationCard(stats, summary) {
  const wallets = summary ? lockedWallets(summary.wallets || []) : [];
  const bal = { bank: 0, cash: 0, none: 0 };
  for (const w of wallets) {
    bal.bank += w.locations?.bank?.balance || 0;
    bal.cash += w.locations?.cash?.balance || 0;
    bal.none += w.unclassified_balance || 0;
  }
  const flow = stats.location_stats || { income: {}, expense: {} };
  const locs = ['bank', 'cash'];
  const labelOf = (k) => (k === 'none' ? '未分類' : LOCATION_META[k].label);
  const iconOf = (k) => (k === 'none' ? 'ti-help-circle' : LOCATION_META[k].icon);
  const balKeys = nonZero(bal.none) ? [...locs, 'none'] : locs;
  const flowKeys = nonZero(flow.income?.none) || nonZero(flow.expense?.none) ? [...locs, 'none'] : locs;
  const shown = wallets.filter((w) => nonZero(w.total_balance) || nonZero(w.unclassified_balance)
    || locs.some((k) => nonZero(w.locations?.[k]?.balance)));

  const wrap = document.createElement('div');
  wrap.className = 'card';
  wrap.dataset.el = 'locationCard';
  wrap.style.cssText = 'padding:18px';
  const tile = (k) => `<div data-loc="${k}" style="flex:1;min-width:0;background:var(--fill);border-radius:12px;padding:12px">
      <div style="font-size:var(--text-base);color:var(--muted2)"><i class="ti ${iconOf(k)}"></i> ${labelOf(k)}</div>
      <div class="mono" data-el="bal" style="font-weight:500;font-size:var(--text-xl, 20px);color:var(--text);margin-top:4px">${summary ? fmtMoney(bal[k]) : '—'}</div>
    </div>`;
  const flowRow = (k) => `<div data-flow="${k}" style="display:flex;align-items:center;gap:10px;font-size:var(--text-emphasis)">
      <span style="flex:1;color:var(--text)"><i class="ti ${iconOf(k)}" style="color:var(--muted2)"></i> ${labelOf(k)}</span>
      <span class="mono" data-el="in" style="min-width:90px;text-align:right;color:var(--income)">${fmtMoney(flow.income?.[k] || 0)}</span>
      <span class="mono" data-el="out" style="min-width:90px;text-align:right;color:var(--expense)">${fmtMoney(flow.expense?.[k] || 0)}</span>
    </div>`;
  const walletRow = (w) => `<div style="display:flex;align-items:center;gap:10px;font-size:13px">
      <span style="flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:var(--text2)">${escapeHtml(w.name || '未分類')}</span>
      <span class="mono" style="min-width:90px;text-align:right;color:var(--text2)">${fmtMoney(w.locations?.bank?.balance || 0)}</span>
      <span class="mono" style="min-width:90px;text-align:right;color:var(--text2)">${fmtMoney(w.locations?.cash?.balance || 0)}</span>
    </div>`;
  wrap.innerHTML = `<div style="font-weight:600;font-size:15px;color:var(--text);margin-bottom:var(--space-base)">銀行／現金</div>
    <div style="font-size:var(--text-base);color:var(--muted2);margin-bottom:var(--space-2xs)">目前餘額</div>
    <div style="display:flex;gap:10px">${balKeys.map(tile).join('')}</div>
    ${shown.length > 1 ? `<div style="display:flex;flex-direction:column;gap:6px;margin-top:var(--space-base)">
      <div style="display:flex;gap:10px;font-size:11px;color:var(--faint)"><span style="flex:1">錢包</span><span style="min-width:90px;text-align:right">銀行</span><span style="min-width:90px;text-align:right">現金</span></div>
      ${shown.map(walletRow).join('')}</div>` : ''}
    <div style="display:flex;gap:10px;font-size:var(--text-base);color:var(--muted2);margin:var(--space-emphasis) 0 var(--space-2xs)">
      <span style="flex:1">本月收支</span><span style="min-width:90px;text-align:right">收入</span><span style="min-width:90px;text-align:right">支出</span>
    </div>
    <div style="display:flex;flex-direction:column;gap:9px">${flowKeys.map(flowRow).join('')}</div>`;
  return wrap;
}

export function donutCard(stats) {
  const cats = (stats.category_stats || []).map((c) => ({ label: c._id || '其他', value: c.total, color: categoryMeta(c._id).color }));
  const totalExp = cats.reduce((s, c) => s + c.value, 0);
  const wrap = document.createElement('div');
  wrap.className = 'card';
  wrap.style.cssText = 'padding:18px';
  wrap.innerHTML = `<div style="font-weight:600;font-size:15px;color:var(--text);margin-bottom:var(--space-base)">分類佔比</div>
    <div style="display:flex;justify-content:center;position:relative;margin-bottom:var(--space-2xs)">
      <div data-el="donut"></div>
      <div style="position:absolute;top:50%;left:50%;transform:translate(-50%,-50%);text-align:center;pointer-events:none">
        <div data-el="cLabel" style="font-size:var(--text-base);color:var(--muted2)">本月支出</div>
        <div data-el="cAmt" class="mono" style="font-weight:500;font-size:var(--text-2xl);color:var(--text)">${fmtMoney(totalExp)}</div>
        <div data-el="cSub" style="font-size:11px;color:var(--faint)">${cats.length} 個分類</div>
      </div>
    </div>
    <div data-el="legend" style="display:flex;flex-direction:column;gap:9px;margin-top:var(--space-emphasis)"></div>`;
  const dEl = wrap.querySelector('[data-el="donut"]');
  const setCenter = (item) => {
    wrap.querySelector('[data-el="cLabel"]').textContent = item ? item.label : '本月支出';
    wrap.querySelector('[data-el="cAmt"]').textContent = fmtMoney(item ? item.value : totalExp);
    wrap.querySelector('[data-el="cSub"]').textContent = item ? `${item.pct.toFixed(1)}%` : `${cats.length} 個分類`;
  };
  // 延後渲染（等進 DOM 有寬度）
  requestAnimationFrame(() => donut(dEl, cats, { size: 200, onSelect: setCenter }));
  wrap.querySelector('[data-el="legend"]').innerHTML = cats.slice(0, 6).map((c) => `
    <div style="display:flex;align-items:center;gap:10px">
      <span style="width:10px;height:10px;border-radius:3px;background:${c.color};flex-shrink:0"></span>
      <span style="flex:1;font-size:var(--text-emphasis);color:var(--text)">${escapeHtml(c.label)}</span>
      <span class="mono" style="font-size:13px;color:var(--text2)">${fmtMoney(c.value)}</span>
      <span style="font-size:var(--text-base);color:var(--muted2);min-width:44px;text-align:right">${totalExp ? (c.value / totalExp * 100).toFixed(0) : 0}%</span>
    </div>`).join('') || '<div style="text-align:center;color:var(--muted2);padding:10px">本月尚無支出</div>';
  return wrap;
}

function barsCard(trends) {
  const rows = trends.months.map((m, i) => ({ label: m, income: trends.income[i] || 0, expense: trends.expense[i] || 0 }));
  const wrap = document.createElement('div');
  wrap.className = 'card';
  wrap.style.cssText = 'padding:18px';
  wrap.innerHTML = `<div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:var(--space-base)">
      <span style="font-weight:600;font-size:15px;color:var(--text)">月度收支比較</span>
      <span style="font-size:var(--text-base);color:var(--muted2)"><span style="color:var(--income)">■</span> 收 <span style="color:var(--expense);margin-left:var(--space-2xs)">■</span> 支</span>
    </div><div data-el="bars" style="height:200px"></div>`;
  requestAnimationFrame(() => bars(wrap.querySelector('[data-el="bars"]'), rows));
  return wrap;
}

export function lineCard(trends) {
  const pts = trends.months.map((m, i) => ({ label: m, value: trends.expense[i] || 0 }));
  const wrap = document.createElement('div');
  wrap.className = 'card';
  wrap.style.cssText = 'padding:18px';
  wrap.innerHTML = `<div style="font-weight:600;font-size:15px;color:var(--text);margin-bottom:var(--space-base)">支出趨勢</div><div data-el="line" style="height:190px"></div>`;
  requestAnimationFrame(() => line(wrap.querySelector('[data-el="line"]'), pts, { color: 'var(--expense)' }));
  return wrap;
}

async function render(container, mode) {
  container.innerHTML = mode === 'desktop'
    ? '<div class="page"><div class="page-title">統計</div><div class="page-sub">載入中…</div></div>'
    : '<div style="padding:var(--space-2xs) var(--space-xl) 0"><span style="font-weight:700;font-size:22px;color:var(--text)">統計</span></div><div style="padding:var(--space-empty-state);text-align:center;color:var(--muted2)">載入中…</div>';
  let data;
  try { data = await fetchData(); } catch (e) {
    container.innerHTML = `<div style="padding:var(--space-empty-state);text-align:center;color:var(--expense)">${escapeHtml(e.message)}</div>`; return;
  }
  if (mode === 'desktop') {
    const page = document.createElement('div');
    page.className = 'page';
    page.innerHTML = '<div class="page-title" style="margin-bottom:var(--space-xl)">統計</div>';
    const grid = document.createElement('div');
    grid.style.cssText = 'display:grid;grid-template-columns:1fr 1fr;gap:18px';
    grid.append(donutCard(data.stats), barsCard(data.trends));
    const lc = lineCard(data.trends); lc.style.gridColumn = '1 / -1';
    const loc = locationCard(data.stats, data.summary); loc.style.gridColumn = '1 / -1';
    grid.append(lc, loc);
    page.appendChild(grid);
    container.innerHTML = ''; container.appendChild(page);
  } else {
    container.innerHTML = `<div style="padding:var(--space-2xs) var(--space-xl) 0;flex-shrink:0">${lockBadgeHtml()}<span style="font-weight:700;font-size:22px;color:var(--text)">統計</span></div>`;
    bindLockBadge(container);
    const scroll = document.createElement('div');
    scroll.className = 'noscroll';
    scroll.style.cssText = 'flex:1;overflow-y:auto;padding:var(--space-lg) var(--space-xl) 100px;display:flex;flex-direction:column;gap:var(--space-lg)';
    scroll.append(donutCard(data.stats), locationCard(data.stats, data.summary), barsCard(data.trends), lineCard(data.trends));
    container.appendChild(scroll);
  }
}

export function renderStatsMobile(c) { return render(c, 'mobile'); }
export function renderStatsDesktop(c) { return render(c, 'desktop'); }
