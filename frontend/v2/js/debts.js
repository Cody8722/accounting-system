/**
 * debts.js — 欠款（我欠別人／別人欠我）
 *
 * 入口：「我的 → 欠款」、手機帳本頁餘額條的「待還／待收」。
 * 待還金額比照受限資金視為凍結：帳本餘額條另列「可用」＝錢包總額 − 待還。
 * 金流：
 *  - 新增時可選「同時記一筆」：借出＝從錢包付出（支出「借出」）；借入＝錢進錢包（收入「借入」）。
 *    別人代墊這類沒有實際拿到錢的，不勾就只記欠款。
 *  - 還款／收款一律記一筆到指定錢包與銀行／現金；還款分類可改成實際用途（例如代墊的晚餐記成「晚餐」）。
 */

import { apiJson, apiCall } from './api.js';
import { CATEGORY_TREE } from './config.js';
import { escapeHtml, showToast, showConfirm, fmtMoney, todayStr } from './utils.js';
import { emit } from './store.js';
import { fetchWallets, walletsCache, walletChipsHtml, locationChipsHtml } from './wallet.js';

const TAB_META = {
  borrowed: { label: '我欠別人', remainLabel: '待還', repayLabel: '還款', paidWord: '已還', color: 'var(--expense)' },
  lent: { label: '別人欠我', remainLabel: '待收', repayLabel: '收款', paidWord: '已收', color: 'var(--income)' },
};
const REPAY_DEFAULT_CATEGORY = { borrowed: '債務償還', lent: '債務收回' };

const debtId = (d) => (d._id && d._id.$oid ? d._id.$oid : d._id);
const round2 = (v) => Math.round(v * 100) / 100;

/** 這筆欠款還剩多少沒還（多人分帳看各成員未付；算到分，避免浮點尾數） */
export function remainingOf(d) {
  if (d.members && d.members.length) {
    return round2(d.members.reduce((s, m) => s + (m.is_settled ? 0 : Math.max(0, (m.share || 0) - (m.paid_amount || 0))), 0));
  }
  return round2(Math.max(0, (d.amount || 0) - (d.paid_amount || 0)));
}

/** 未結清欠款的總計：{ payable（我欠）, receivable（欠我） } */
export function debtTotals(list) {
  const t = { payable: 0, receivable: 0 };
  for (const d of list || []) {
    if (d.is_settled) continue;
    if (d.debt_type === 'borrowed') t.payable += remainingOf(d);
    else t.receivable += remainingOf(d);
  }
  return { payable: round2(t.payable), receivable: round2(t.receivable) };
}

/** 抓未結清欠款總計；失敗回 null（呼叫端不顯示，不擋畫面） */
export async function fetchDebtTotals() {
  try { return debtTotals(await apiJson('/admin/api/debts')); } catch { return null; }
}

/** 「我的」選單右側的摘要文字 */
export function debtCountText(t) {
  if (!t) return '';
  const parts = [];
  if (t.payable > 0) parts.push(`待還 ${fmtMoney(t.payable)}`);
  if (t.receivable > 0) parts.push(`待收 ${fmtMoney(t.receivable)}`);
  return parts.join('・');
}

function sheet(title, bodyHtml) {
  const ov = document.createElement('div');
  ov.className = 'overlay';
  ov.innerHTML = `<div class="sheet">
    <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:var(--space-lg)">
      <span style="font-weight:600;font-size:17px;color:var(--text)">${title}</span>
      <button class="icon-btn" data-close="1"><i class="ti ti-x"></i></button>
    </div>
    <div data-el="body">${bodyHtml}</div>
  </div>`;
  ov.addEventListener('click', (e) => { if (e.target === ov || e.target.closest('[data-close]')) ov.remove(); });
  document.body.appendChild(ov);
  return ov;
}

function changed() {
  emit('records:changed');
  emit('debts:changed');
  const countEl = document.querySelector('[data-el="debt-count"]');
  if (countEl) fetchDebtTotals().then((t) => { countEl.textContent = debtCountText(t); });
}

/** 錢包＋位置選擇；回傳 { get } 取目前選擇 */
function bindTarget(ov, location) {
  let walletId = walletsCache().find((w) => w.is_default)?.id || null;
  let loc = location;
  const render = () => {
    ov.querySelector('[data-el="walletArea"]').innerHTML = walletChipsHtml(walletId);
    ov.querySelector('[data-el="locationArea"]').innerHTML = locationChipsHtml(loc);
  };
  render();
  ov.querySelector('[data-el="walletArea"]').addEventListener('click', (e) => {
    const b = e.target.closest('[data-wallet]'); if (!b) return;
    walletId = b.dataset.wallet || null; render();
  });
  ov.querySelector('[data-el="locationArea"]').addEventListener('click', (e) => {
    const b = e.target.closest('[data-location]'); if (!b) return;
    loc = b.dataset.location; render();
  });
  return { get: () => ({ wallet_id: walletId, location: loc }) };
}

const targetHtml = (hint) => `
  <label style="font-size:13px;color:var(--muted2)">錢包</label>
  <div data-el="walletArea" style="display:flex;flex-wrap:wrap;gap:var(--space-xs);margin:var(--space-2xs) 0 var(--space-base)"></div>
  <label style="font-size:13px;color:var(--muted2)">${hint}</label>
  <div data-el="locationArea" style="display:flex;gap:var(--space-xs);margin:var(--space-2xs) 0 var(--space-base)"></div>`;

/* ================= 清單 ================= */

function totalOf(d) {
  return d.members && d.members.length ? d.members.reduce((s, m) => s + (m.share || 0), 0) : (d.amount || 0);
}

function rowHtml(d, tab) {
  const remain = remainingOf(d);
  const total = totalOf(d);
  const pct = total > 0 ? Math.min(100, ((total - remain) / total) * 100) : 0;
  const sub = [d.reason, d.date].filter(Boolean).map(escapeHtml).join(' · ');
  const color = d.is_settled ? 'var(--muted2)' : TAB_META[tab].color;
  return `<div class="list-row" data-debt="${debtId(d)}" style="cursor:pointer;flex-wrap:wrap">
    <div style="flex:1;min-width:0">
      <div style="font-weight:500;font-size:var(--text-emphasis);color:${d.is_settled ? 'var(--muted)' : 'var(--text)'}">${escapeHtml(d.person)}${d.is_settled ? '<span style="font-size:11px;color:var(--faint);margin-left:var(--space-2xs)">已結清</span>' : ''}</div>
      ${sub ? `<div style="font-size:var(--text-base);color:var(--muted2)">${sub}</div>` : ''}
    </div>
    <div style="text-align:right">
      <div class="mono" style="font-size:var(--text-emphasis);color:${color}">${fmtMoney(remain)}</div>
      <div class="mono" style="font-size:11px;color:var(--faint)">共 ${fmtMoney(total)}</div>
    </div>
    <div class="track" style="flex-basis:100%;height:4px;margin-top:var(--space-2xs)"><div class="bar" style="width:${pct}%;background:${color}"></div></div>
  </div>`;
}

/** 開啟欠款清單；tab = 'borrowed'（我欠別人）或 'lent'（別人欠我） */
export function openDebts(initialTab = 'borrowed') {
  const ov = sheet('欠款', '<div style="text-align:center;color:var(--muted2);padding:var(--space-xl)">載入中…</div>');
  const body = ov.querySelector('[data-el="body"]');
  let tab = TAB_META[initialTab] ? initialTab : 'borrowed';
  let showSettled = false;

  async function refresh() {
    let list;
    try {
      list = await apiJson(`/admin/api/debts?type=${tab}${showSettled ? '&show_settled=true' : ''}`);
    } catch (e) {
      body.innerHTML = `<div style="color:var(--expense)">${escapeHtml(e.message)}</div>`;
      return;
    }
    const m = TAB_META[tab];
    const sum = round2(list.filter((d) => !d.is_settled).reduce((s, d) => s + remainingOf(d), 0));
    const emptyText = showSettled ? '沒有欠款記錄' : `目前沒有${m.remainLabel}的款項`;
    body.innerHTML = `
      <div class="segment" style="margin-bottom:var(--space-emphasis)">
        ${Object.entries(TAB_META).map(([k, v]) => `<button data-tab="${k}" class="${k === tab ? 'active' : ''}">${v.label}</button>`).join('')}
      </div>
      <div style="display:flex;justify-content:space-between;align-items:baseline;margin-bottom:var(--space-base)">
        <span style="font-size:13px;color:var(--muted2)">${m.remainLabel}合計${tab === 'borrowed' ? '（已從可用金額扣除）' : ''}</span>
        <span class="mono" data-el="sum" style="font-size:var(--text-lg);color:${m.color}">NT$ ${fmtMoney(sum)}</span>
      </div>
      <div class="card" style="padding:0;overflow:hidden;margin-bottom:var(--space-emphasis)">
        ${list.length ? list.map((d) => rowHtml(d, tab)).join('') : `<div style="text-align:center;color:var(--muted2);padding:var(--space-xl)">${emptyText}</div>`}
      </div>
      <button class="btn-primary" data-el="add" style="width:100%;margin-bottom:10px">＋ 記一筆${m.label}</button>
      <button class="link" data-el="settled" style="width:100%;text-align:center;padding:var(--space-2xs) 0">${showSettled ? '只顯示未結清' : '顯示已結清'}</button>`;
    body.querySelectorAll('[data-tab]').forEach((b) => b.onclick = () => { tab = b.dataset.tab; refresh(); });
    body.querySelector('[data-el="settled"]').onclick = () => { showSettled = !showSettled; refresh(); };
    body.querySelector('[data-el="add"]').onclick = async () => {
      await fetchWallets().catch(() => {});
      openDebtForm(tab, refresh);
    };
    body.querySelectorAll('[data-debt]').forEach((r) => r.onclick = () => {
      const d = list.find((x) => debtId(x) === r.dataset.debt);
      if (d) openDebtDetail(d, refresh);
    });
  }
  refresh();
  return ov;
}

/* ================= 新增 ================= */

function openDebtForm(type, onSaved) {
  const isLent = type === 'lent';
  const ov = sheet(TAB_META[type].label, `
    <input data-el="person" class="field" style="margin-bottom:10px" placeholder="${isLent ? '誰欠你（如 小明）' : '欠誰（如 小明）'}" maxlength="50">
    <input data-el="amount" type="number" inputmode="decimal" class="field mono" style="margin-bottom:10px" placeholder="金額">
    <input data-el="reason" class="field" style="margin-bottom:10px" placeholder="原因（選填，如 代墊晚餐）" maxlength="200">
    <input data-el="date" type="date" class="field" style="margin-bottom:var(--space-base)" value="${todayStr()}">
    <label style="display:flex;align-items:center;gap:var(--space-xs);font-size:var(--text-emphasis);color:var(--text);margin-bottom:var(--space-base);cursor:pointer">
      <input type="checkbox" data-el="flow" ${isLent ? 'checked' : ''}>
      ${isLent ? '錢從我的錢包付出（記一筆「借出」支出）' : '我實際拿到錢（記一筆「借入」收入）'}
    </label>
    <div data-el="flowArea">${targetHtml(isLent ? '從哪裡付出' : '錢放在哪裡')}</div>
    <div style="font-size:var(--text-base);color:var(--faint);margin-bottom:var(--space-lg)">${isLent
    ? '沒有實際把錢給出去（例如只是幫忙記一筆）可以取消勾選。'
    : '別人幫你代墊、你沒有拿到錢時不用勾，之後還款時才會記支出。'}</div>
    <button class="btn-primary" data-el="save" style="width:100%">新增</button>`);
  const target = bindTarget(ov, 'bank');
  const flowBox = ov.querySelector('[data-el="flow"]');
  const flowArea = ov.querySelector('[data-el="flowArea"]');
  const syncFlow = () => { flowArea.style.display = flowBox.checked ? '' : 'none'; };
  flowBox.onchange = syncFlow;
  syncFlow();

  const saveBtn = ov.querySelector('[data-el="save"]');
  saveBtn.onclick = async () => {
    const body = {
      debt_type: type,
      person: ov.querySelector('[data-el="person"]').value.trim(),
      amount: parseFloat(ov.querySelector('[data-el="amount"]').value),
      reason: ov.querySelector('[data-el="reason"]').value.trim(),
      date: ov.querySelector('[data-el="date"]').value || todayStr(),
      ...(flowBox.checked ? { record_flow: true, ...target.get() } : {}),
    };
    if (!body.person) { showToast('請輸入對象', 'warning'); return; }
    if (!body.amount || body.amount <= 0) { showToast('金額須大於 0', 'warning'); return; }
    saveBtn.disabled = true;
    try {
      await apiJson('/admin/api/debts', { method: 'POST', body: JSON.stringify(body) });
      showToast('已新增', 'success');
      ov.remove();
      changed();
      onSaved();
    } catch (err) {
      showToast(err.message, 'error');
      saveBtn.disabled = false;
    }
  };
}

/* ================= 明細 ================= */

function memberRowHtml(mm, i, d, m) {
  const left = Math.max(0, (mm.share || 0) - (mm.paid_amount || 0));
  const action = mm.is_settled || d.is_settled
    ? '<span style="font-size:var(--text-base);color:var(--faint)">已付清</span>'
    : `<button class="btn-primary" data-member="${i}" data-left="${left}" style="width:auto;padding:var(--space-2xs) var(--space-base);font-size:13px;background:var(--accent-soft);color:var(--accent);box-shadow:none">${m.repayLabel}</button>`;
  return `<div class="list-row">
    <div style="flex:1"><div style="color:var(--text)">${escapeHtml(mm.name)}</div><div class="mono" style="font-size:var(--text-base);color:var(--muted2)">${fmtMoney(mm.paid_amount || 0)} / ${fmtMoney(mm.share || 0)}</div></div>
    ${action}
  </div>`;
}

function openDebtDetail(d, onChanged) {
  const tab = d.debt_type === 'borrowed' ? 'borrowed' : 'lent';
  const m = TAB_META[tab];
  const remain = remainingOf(d);
  const members = d.members || [];
  const repayRows = (d.repayments || []).map((r) => `
    <div class="list-row"><span style="flex:1;color:var(--text2)">${escapeHtml(r.date || '')}${r.note ? ` · ${escapeHtml(r.note)}` : ''}</span><span class="mono" style="color:var(--text)">${fmtMoney(r.amount)}</span></div>`).join('');
  const section = (title, inner) => `<div style="font-size:13px;color:var(--muted2);margin-bottom:var(--space-2xs)">${title}</div><div class="card" style="padding:0;overflow:hidden;margin-bottom:var(--space-emphasis)">${inner}</div>`;

  const ov = sheet(escapeHtml(d.person), `
    <div class="card" style="padding:var(--space-emphasis);margin-bottom:var(--space-emphasis)">
      <div style="font-size:13px;color:var(--muted2)">${m.label}${d.reason ? ` · ${escapeHtml(d.reason)}` : ''} · ${escapeHtml(d.date || '')}</div>
      <div style="display:flex;justify-content:space-between;align-items:baseline;margin-top:var(--space-2xs)">
        <span style="color:var(--text2)">${d.is_settled ? '已結清' : m.remainLabel}</span>
        <span class="mono" data-el="remain" style="font-size:var(--text-xl);color:${d.is_settled ? 'var(--muted2)' : m.color}">NT$ ${fmtMoney(remain)}</span>
      </div>
      <div class="mono" style="font-size:var(--text-base);color:var(--faint);text-align:right">${m.paidWord} ${fmtMoney(d.paid_amount || 0)} / 共 ${fmtMoney(totalOf(d))}</div>
    </div>
    ${members.length ? section('分帳成員', members.map((mm, i) => memberRowHtml(mm, i, d, m)).join('')) : ''}
    ${repayRows ? section(`${m.repayLabel}紀錄`, repayRows) : ''}
    ${!d.is_settled && !members.length ? `<button class="btn-primary" data-el="repay" style="width:100%;margin-bottom:10px">${m.repayLabel}</button>` : ''}
    <div style="display:flex;gap:10px">
      <button class="btn-primary" data-el="settle" style="flex:1;background:var(--fill);color:var(--text);box-shadow:none">${d.is_settled ? '取消結清' : '直接標記結清'}</button>
      <button class="btn-primary" data-el="del" style="flex:1;background:var(--expense-soft);color:var(--expense);box-shadow:none">刪除</button>
    </div>
    <div style="font-size:var(--text-base);color:var(--faint);margin-top:var(--space-base)">「直接標記結清」不會記任何金流，適合已經用其他方式處理、或決定不追了。</div>`);

  const after = () => { ov.remove(); changed(); onChanged(); };
  const repayBtn = ov.querySelector('[data-el="repay"]');
  if (repayBtn) repayBtn.onclick = async () => { await fetchWallets().catch(() => {}); openRepayForm(d, null, remain, after); };
  ov.querySelectorAll('[data-member]').forEach((b) => b.onclick = async () => {
    await fetchWallets().catch(() => {});
    openRepayForm(d, Number(b.dataset.member), Number(b.dataset.left), after);
  });
  ov.querySelector('[data-el="settle"]').onclick = async () => {
    try {
      await apiJson(`/admin/api/debts/${debtId(d)}/settle`, { method: 'POST' });
      showToast(d.is_settled ? '已改回未結清' : '已標記結清', 'success');
      after();
    } catch (e) { showToast(e.message, 'error'); }
  };
  ov.querySelector('[data-el="del"]').onclick = async () => {
    if (!(await showConfirm(`刪除「${d.person}」這筆欠款？已記到帳本的${m.repayLabel}會保留。`))) return;
    try {
      const r = await apiCall(`/admin/api/debts/${debtId(d)}`, { method: 'DELETE' });
      if (!r.ok) throw new Error('刪除失敗');
      showToast('已刪除', 'success');
      after();
    } catch (e) { showToast(e.message, 'error'); }
  };
}

/* ================= 還款／收款 ================= */

function openRepayForm(d, memberIdx, remain, onDone) {
  const tab = d.debt_type === 'borrowed' ? 'borrowed' : 'lent';
  const m = TAB_META[tab];
  const flowType = tab === 'borrowed' ? 'expense' : 'income';
  const defaultCat = REPAY_DEFAULT_CATEGORY[tab];
  const leaves = [defaultCat, ...CATEGORY_TREE[flowType].flatMap((g) => g.items).filter((l) => l !== defaultCat)];
  const who = memberIdx == null ? d.person : d.members[memberIdx].name;
  const ov = sheet(`${m.repayLabel}・${escapeHtml(who)}`, `
    <label style="font-size:13px;color:var(--muted2)">金額（${m.remainLabel} ${fmtMoney(remain)}）</label>
    <input data-el="amount" type="number" inputmode="decimal" class="field mono" style="margin:var(--space-2xs) 0 var(--space-base)" value="${remain}">
    ${targetHtml(tab === 'borrowed' ? '從哪裡付出' : '收到哪裡')}
    <label style="font-size:13px;color:var(--muted2)">記成哪個分類${tab === 'borrowed' ? '（別人代墊的可改成實際用途，如晚餐）' : ''}</label>
    <select data-el="category" class="field" style="margin:var(--space-2xs) 0 var(--space-base)">${leaves.map((l) => `<option>${escapeHtml(l)}</option>`).join('')}</select>
    <input data-el="date" type="date" class="field" style="margin-bottom:var(--space-lg)" value="${todayStr()}">
    <button class="btn-primary" data-el="save" style="width:100%">確認${m.repayLabel}</button>`);
  const target = bindTarget(ov, tab === 'borrowed' ? 'bank' : 'cash');

  const saveBtn = ov.querySelector('[data-el="save"]');
  saveBtn.onclick = async () => {
    const amount = parseFloat(ov.querySelector('[data-el="amount"]').value);
    if (!amount || amount <= 0) { showToast('金額須大於 0', 'warning'); return; }
    if (amount - remain > 0.005) { showToast(`金額不能超過${m.remainLabel}的 ${fmtMoney(remain)}`, 'warning'); return; }
    const body = {
      amount,
      date: ov.querySelector('[data-el="date"]').value || todayStr(),
      category: ov.querySelector('[data-el="category"]').value,
      ...target.get(),
    };
    const url = memberIdx == null
      ? `/admin/api/debts/${debtId(d)}/repay`
      : `/admin/api/debts/${debtId(d)}/members/${memberIdx}/repay`;
    saveBtn.disabled = true;
    try {
      const res = await apiJson(url, { method: 'POST', body: JSON.stringify(body) });
      showToast(res.is_settled ? `已${m.repayLabel}，這筆已結清` : `已${m.repayLabel}`, 'success');
      ov.remove();
      onDone();
    } catch (err) {
      showToast(err.message, 'error');
      saveBtn.disabled = false;
    }
  };
}
