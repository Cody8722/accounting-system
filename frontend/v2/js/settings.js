/**
 * settings.js — 我的：帳戶管理、分類設定、定期項目、資料同步、匯出報表、
 * 記帳提醒、外觀主題。點項目滑出細項面板（手機/電腦共用 sheet）。
 */

import { apiJson, apiCall, getUserData } from './api.js';
import { CATEGORY_TREE } from './config.js';
import { escapeHtml, showToast, showConfirm, fmtMoney, monthStr } from './utils.js';
import { getThemePref, setThemePref } from './theme.js';
import { logout, changePassword, deleteAccount } from './auth.js';
import { monthRange, emit } from './store.js';
import { openWalletManager, fetchWallets, walletsCache, walletMeta, walletChipsHtml, locationChipsHtml, LOCATION_META } from './wallet.js';
import { isOnline } from './offline.js';
import { fetchPhotoGallery, fetchPhotoUrl, openPhotoLightbox } from './photos.js';
import { openEditById } from './ledger.js';
import { openDebts, fetchDebtTotals, debtCountText } from './debts.js';
import { geoEnabled, setGeoEnabled, requestPosition } from './geo.js';
import { saveResponse, homeNetwork } from './native.js';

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

async function openAccount() {
  const ov = sheet('帳戶管理', '<div style="text-align:center;color:var(--muted2);padding:var(--space-xl)">載入中…</div>');
  let p;
  try { p = await apiJson('/api/user/profile'); } catch (e) { ov.querySelector('[data-el="body"]').innerHTML = `<div style="color:var(--expense)">${escapeHtml(e.message)}</div>`; return; }
  const fmtD = (s) => s ? s.slice(0, 10) : '—';
  ov.querySelector('[data-el="body"]').innerHTML = `
    <div class="card" style="padding:0;overflow:hidden;margin-bottom:var(--space-lg)">
      <div class="list-row"><span style="flex:1;color:var(--muted)">顯示名稱</span><input data-el="name" class="field" style="width:150px" value="${escapeHtml(p.name || '')}"></div>
      <div class="list-row"><span style="flex:1;color:var(--muted)">Email</span><span style="color:var(--text2);font-size:var(--text-emphasis)">${escapeHtml(p.email)}</span></div>
      <div class="list-row"><span style="flex:1;color:var(--muted)">加入時間</span><span class="mono" style="color:var(--text3);font-size:13px">${fmtD(p.created_at)}</span></div>
      <div class="list-row"><span style="flex:1;color:var(--muted)">上次登入</span><span class="mono" style="color:var(--text3);font-size:13px">${fmtD(p.last_login)}</span></div>
    </div>
    <button class="btn-primary" data-el="saveName" style="width:100%;margin-bottom:10px">儲存名稱</button>
    <div style="border-top:1px solid var(--border);margin:var(--space-emphasis) 0;padding-top:var(--space-emphasis)">
      <div style="font-weight:600;font-size:var(--text-emphasis);color:var(--text);margin-bottom:var(--space-2xs)">變更密碼</div>
      <div style="font-size:var(--text-base);color:var(--muted2);margin-bottom:10px">需 ≥12 字元，含大小寫 + 數字 + 特殊符號</div>
      <input data-el="oldpw" type="password" class="field" style="margin-bottom:var(--space-xs)" placeholder="目前密碼">
      <input data-el="newpw" type="password" class="field" style="margin-bottom:var(--space-base)" placeholder="新密碼">
      <button class="btn-primary" data-el="chpw" style="width:100%;background:var(--fill);color:var(--text);box-shadow:none">更新密碼</button>
    </div>
    <button class="btn-primary" data-el="migrateIn" type="button" style="width:100%;margin-top:var(--space-lg);background:var(--fill);color:var(--text);box-shadow:none"><i class="ti ti-transfer-in"></i> 用遷移代碼搬入資料</button>
    <button class="btn-primary" data-el="logout" style="width:100%;margin-top:var(--space-base);background:var(--expense-soft);color:var(--expense);box-shadow:none"><i class="ti ti-logout"></i> 登出</button>
    <button class="btn-primary" data-el="delAccount" type="button" style="width:100%;margin-top:var(--space-base);background:var(--expense);color:#fff;box-shadow:none"><i class="ti ti-trash"></i> 刪除帳號</button>`;
  ov.querySelector('[data-el="saveName"]').onclick = async () => {
    try { await apiJson('/api/user/profile', { method: 'PUT', body: JSON.stringify({ name: ov.querySelector('[data-el="name"]').value.trim() }) }); showToast('已更新名稱', 'success'); } catch (e) { showToast(e.message, 'error'); }
  };
  ov.querySelector('[data-el="chpw"]').onclick = async () => {
    const oldpw = ov.querySelector('[data-el="oldpw"]').value, newpw = ov.querySelector('[data-el="newpw"]').value;
    if (!oldpw || !newpw) { showToast('請輸入密碼', 'warning'); return; }
    try { await changePassword(oldpw, newpw); showToast('密碼已更新', 'success'); ov.querySelector('[data-el="oldpw"]').value = ''; ov.querySelector('[data-el="newpw"]').value = ''; }
    catch (e) { showToast(e.message, 'error'); }
  };
  ov.querySelector('[data-el="logout"]').onclick = async () => { if (await showConfirm('確定要登出？')) logout(); };
  ov.querySelector('[data-el="delAccount"]').onclick = () => { ov.remove(); openDeleteAccount(); };
  ov.querySelector('[data-el="migrateIn"]').onclick = () => { ov.remove(); openMigrateIn(); };
}

/** 用遷移代碼把另一個（已刪除）帳號的資料合併進目前帳號；照片一起搬。代碼只能用一次。 */
function openMigrateIn() {
  const ov = sheet('用遷移代碼搬入資料', `
    <div style="font-size:var(--text-base);color:var(--text2);line-height:1.6;margin-bottom:var(--space-lg)">
      輸入舊帳號刪除時拿到的遷移代碼，舊帳號的記錄、錢包、預算、定期、欠款和照片會加進這個帳號；目前的資料保留不動。代碼只能用一次。
    </div>
    <input data-el="code" type="text" class="field mono" style="margin-bottom:var(--space-lg);text-transform:uppercase" placeholder="XXXX-XXXX-XXXX-XXXX-XXXX" autocomplete="off" autocapitalize="characters" spellcheck="false">
    <button class="btn-primary" data-el="go" style="width:100%"><i class="ti ti-transfer-in"></i> 搬入</button>
    <div data-el="result" style="margin-top:var(--space-lg)"></div>`);
  const btn = ov.querySelector('[data-el="go"]');
  btn.onclick = async () => {
    const code = ov.querySelector('[data-el="code"]').value.trim();
    if (!code) { showToast('請輸入遷移代碼', 'warning'); return; }
    if (!isOnline()) { showToast('搬入資料需要連線，請連上網路後再試', 'warning'); return; }
    btn.disabled = true;
    try {
      const res = await apiCall('/api/user/migrate-in', { method: 'POST', body: JSON.stringify({ code }) });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.error || '搬入失敗');
      ov.querySelector('[data-el="result"]').innerHTML = importSummaryHtml(data);
      showToast('資料已搬入', 'success');
      emit('records:changed');
    } catch (e) {
      btn.disabled = false;
      showToast(e.message, 'error');
    }
  };
}

// 保留期選項：天數 0 = 立即永久刪除（後端 RETENTION_CHOICES 同步）
const RETENTION_OPTIONS = [
  { days: 7, label: '保留 7 天' },
  { days: 30, label: '保留 30 天（建議）' },
  { days: 90, label: '保留 90 天' },
  { days: 0, label: '立即永久刪除' },
];

function openDeleteAccount() {
  const ov = sheet('刪除帳號', `
    <div style="font-size:var(--text-base);color:var(--text2);line-height:1.6;margin-bottom:var(--space-lg)">
      刪除後會先進「垃圾桶」：保留期內用原本的 Email 和密碼登入就能還原，期滿後所有記錄、預算、錢包、照片都會永久清除。
      <br>刪除後會給一組遷移代碼，可以把資料搬到別的帳號。
      <br>要留份備份，請先到「匯出報表」下載。
    </div>
    <div class="card" style="padding:0;overflow:hidden;margin-bottom:var(--space-lg)">
      ${RETENTION_OPTIONS.map((o) => `<label class="list-row" style="cursor:pointer">
        <input type="radio" name="retention" value="${o.days}" ${o.days === 30 ? 'checked' : ''} style="margin-right:var(--space-sm)">
        <span style="flex:1;${o.days === 0 ? 'color:var(--expense)' : ''}">${o.label}</span></label>`).join('')}
    </div>
    <input data-el="pw" type="password" class="field" style="margin-bottom:var(--space-lg)" placeholder="輸入密碼以確認" autocomplete="current-password">
    <button class="btn-primary" data-el="confirm" style="width:100%;background:var(--expense);box-shadow:none">刪除帳號</button>`);
  const btn = ov.querySelector('[data-el="confirm"]');
  btn.onclick = async () => {
    const password = ov.querySelector('[data-el="pw"]').value;
    if (!password) { showToast('請輸入密碼', 'warning'); return; }
    if (!isOnline()) { showToast('刪除帳號需要連線，請連上網路後再試', 'warning'); return; }
    const days = Number(ov.querySelector('input[name="retention"]:checked').value);
    const msg = days === 0
      ? '確定要「立即永久刪除」帳號？所有資料會馬上清除，無法還原。'
      : `確定要刪除帳號？資料保留 ${days} 天，期間可還原。`;
    if (!(await showConfirm(msg, { confirmText: days === 0 ? '永久刪除' : '刪除帳號' }))) return;
    btn.disabled = true;
    try {
      await deleteAccount(password, days);
    } catch (e) {
      btn.disabled = false;
      showToast(e.message, 'error');
    }
  };
}

async function openCategory() {
  // 編輯器用到才載入（體積不小，且只有這個畫面需要）
  const { openCategoryEditor } = await import('./category-editor.js');
  openCategoryEditor();
}

async function openRecurring() {
  const ov = sheet('定期項目', '<div style="text-align:center;color:var(--muted2);padding:var(--space-xl)">載入中…</div>');
  async function refresh() {
    let items;
    try { items = await apiJson('/admin/api/recurring'); } catch (e) { ov.querySelector('[data-el="body"]').innerHTML = `<div style="color:var(--expense)">${escapeHtml(e.message)}</div>`; return; }
    // 「我的」頁的筆數在彈窗背後，新增／刪除後要同步更新，不然關掉彈窗才看到舊數字
    const countEl = document.querySelector('[data-el="recur-count"]');
    if (countEl) countEl.textContent = `${items.length} 項`;
    await fetchWallets().catch(() => {}); // 清單要顯示錢包名稱；抓不到不擋清單
    // 沒指定位置的舊項目，後端套用時扣銀行，這裡照樣顯示
    const target = (it) => `${it.wallet_id ? (walletMeta(it.wallet_id)?.name || '已封存錢包') : '未分類'}・${(LOCATION_META[it.location] || LOCATION_META.bank).label}`;
    ov.querySelector('[data-el="body"]').innerHTML = `
      <div class="card" style="padding:0;overflow:hidden;margin-bottom:var(--space-emphasis)">
        ${items.length ? items.map((it) => `
          <div class="list-row">
            <div style="flex:1"><div style="font-weight:500;font-size:var(--text-emphasis);color:var(--text)">${escapeHtml(it.name)}</div><div style="font-size:var(--text-base);color:var(--muted2)">每月 ${it.day_of_month} 號 · ${escapeHtml(it.category)}</div><div style="font-size:11px;color:var(--faint)">${escapeHtml(target(it))}</div></div>
            <span class="mono" style="color:${it.type === 'income' ? 'var(--income)' : 'var(--text)'};font-size:var(--text-emphasis)">${it.type === 'income' ? '+' : '−'}${fmtMoney(it.amount)}</span>
            <button class="icon-btn" data-apply="${it._id}" title="立即記一筆" style="background:var(--accent-soft)"><i class="ti ti-player-play" style="color:var(--accent)"></i></button>
            <button class="icon-btn" data-del="${it._id}"><i class="ti ti-trash" style="color:var(--expense)"></i></button>
          </div>`).join('') : '<div style="text-align:center;color:var(--muted2);padding:var(--space-xl)">尚無定期項目</div>'}
      </div>
      <button class="btn-primary" data-add="1" style="width:100%">＋ 新增定期項目</button>`;
    ov.querySelectorAll('[data-del]').forEach((b) => b.onclick = async () => {
      if (!(await showConfirm('刪除此定期項目？'))) return;
      try { const r = await apiCall(`/admin/api/recurring/${b.dataset.del}`, { method: 'DELETE' }); if (!r.ok) throw new Error('刪除失敗'); showToast('已刪除', 'success'); refresh(); } catch (e) { showToast(e.message, 'error'); }
    });
    ov.querySelectorAll('[data-apply]').forEach((b) => b.onclick = async () => {
      try { await apiJson(`/admin/api/recurring/${b.dataset.apply}/apply`, { method: 'POST' }); showToast('已記一筆', 'success'); emit('records:changed'); } catch (e) { showToast(e.message, 'error'); }
    });
    ov.querySelector('[data-add]').onclick = async () => {
      await fetchWallets().catch(() => {});
      openRecurForm(refresh);
    };
  }
  refresh();
}

function openRecurForm(onSaved) {
  const leaves = CATEGORY_TREE.expense.flatMap((g) => g.items);
  const ov = sheet('新增定期項目', `
    <input data-el="name" class="field" style="margin-bottom:10px" placeholder="名稱（如 房租）">
    <input data-el="amount" type="number" class="field mono" style="margin-bottom:10px" placeholder="金額">
    <div class="segment" data-el="type" style="margin-bottom:10px"><button data-t="expense" class="active">支出</button><button data-t="income">收入</button></div>
    <select data-el="category" class="field" style="margin-bottom:10px">${leaves.map((l) => `<option>${escapeHtml(l)}</option>`).join('')}</select>
    <label style="font-size:13px;color:var(--muted2)">每月幾號</label>
    <input data-el="day" type="number" min="1" max="31" class="field mono" style="margin:var(--space-2xs) 0 var(--space-base)" value="1">
    <label style="font-size:13px;color:var(--muted2)">錢包</label>
    <div data-el="walletArea" style="display:flex;flex-wrap:wrap;gap:var(--space-xs);margin:var(--space-2xs) 0 var(--space-base)"></div>
    <label style="font-size:13px;color:var(--muted2)">位置（套用時從這裡扣款或入帳）</label>
    <div data-el="locationArea" style="display:flex;gap:var(--space-xs);margin:var(--space-2xs) 0 var(--space-lg)"></div>
    <button class="btn-primary" data-save="1" style="width:100%">新增</button>`);
  let type = 'expense';
  let walletId = walletsCache().find((w) => w.is_default)?.id || null;
  let location = 'bank';
  const renderTarget = () => {
    ov.querySelector('[data-el="walletArea"]').innerHTML = walletChipsHtml(walletId);
    ov.querySelector('[data-el="locationArea"]').innerHTML = locationChipsHtml(location);
  };
  renderTarget();
  ov.querySelector('[data-el="walletArea"]').addEventListener('click', (e) => {
    const b = e.target.closest('[data-wallet]'); if (!b) return;
    walletId = b.dataset.wallet || null; renderTarget();
  });
  ov.querySelector('[data-el="locationArea"]').addEventListener('click', (e) => {
    const b = e.target.closest('[data-location]'); if (!b) return;
    location = b.dataset.location; renderTarget();
  });
  ov.querySelectorAll('[data-t]').forEach((b) => b.onclick = () => { type = b.dataset.t; ov.querySelectorAll('[data-t]').forEach((x) => x.classList.toggle('active', x === b)); });
  ov.querySelector('[data-save]').onclick = async () => {
    const body = {
      name: ov.querySelector('[data-el="name"]').value.trim(),
      amount: parseFloat(ov.querySelector('[data-el="amount"]').value),
      type, category: ov.querySelector('[data-el="category"]').value,
      day_of_month: parseInt(ov.querySelector('[data-el="day"]').value, 10) || 1,
      wallet_id: walletId,
      location,
    };
    if (!body.name || !body.amount) { showToast('請填名稱與金額', 'warning'); return; }
    try { await apiJson('/admin/api/recurring', { method: 'POST', body: JSON.stringify(body) }); showToast('已新增', 'success'); ov.remove(); onSaved(); } catch (e) { showToast(e.message, 'error'); }
  };
}

function openExport() {
  const ov = sheet('匯出報表', `
    <div style="font-size:13px;color:var(--muted2);margin-bottom:var(--space-xs)">格式</div>
    <div class="segment" data-el="fmt" style="margin-bottom:var(--space-emphasis)"><button data-f="csv" class="active">CSV</button><button data-f="xlsx">Excel</button><button data-f="json">備份</button><button data-f="zip">備份＋照片</button></div>
    <div data-el="fmtHint" style="font-size:13px;color:var(--muted2);margin:calc(-1 * var(--space-xs)) 0 var(--space-emphasis);line-height:1.5"></div>
    <div style="font-size:13px;color:var(--muted2);margin-bottom:var(--space-xs)">區間</div>
    <div class="segment" data-el="range" style="margin-bottom:var(--space-xs)"><button data-r="month" class="active">本月</button><button data-r="year">今年</button><button data-r="all">全部</button><button data-r="custom">自訂</button></div>
    <div data-el="custom" style="display:none;gap:var(--space-xs);align-items:center;margin-bottom:var(--space-xs)">
      <input data-el="start" type="date" class="field" style="flex:1;min-width:0" aria-label="開始日期">
      <span style="color:var(--muted2)">～</span>
      <input data-el="end" type="date" class="field" style="flex:1;min-width:0" aria-label="結束日期">
    </div>
    <div data-el="rangeHint" style="font-size:13px;color:var(--muted2);margin-bottom:18px;line-height:1.5"></div>
    <button class="btn-primary" data-el="go" style="width:100%"><i class="ti ti-download"></i> 下載</button>`);
  let fmt = 'csv', range = 'month';
  const FMT_HINTS = {
    json: '備份（.json），不含照片；可在「匯入備份」還原。',
    zip: '備份加上照片（.zip），檔案可能很大；照片多時可分段匯出。',
  };
  const isBackup = () => fmt === 'json' || fmt === 'zip';
  const renderRange = () => {
    ov.querySelectorAll('[data-r]').forEach((x) => x.classList.toggle('active', x.dataset.r === range));
    ov.querySelector('[data-el="custom"]').style.display = range === 'custom' ? 'flex' : 'none';
    ov.querySelector('[data-el="rangeHint"]').textContent = isBackup() && range !== 'all'
      ? '只含這段日期的記錄（配對的轉帳、解鎖另一半會一起帶），錢包、欠款、定期、預算照樣全帶；這種部分備份只能用「合併」匯入。'
      : '';
  };
  const renderFmt = () => {
    ov.querySelectorAll('[data-f]').forEach((x) => x.classList.toggle('active', x.dataset.f === fmt));
    ov.querySelector('[data-el="fmtHint"]').textContent = FMT_HINTS[fmt] || '';
    renderRange();
  };
  renderFmt();
  // 備份預設整份；要分段再自己選區間
  ov.querySelectorAll('[data-f]').forEach((b) => b.onclick = () => {
    const wasBackup = isBackup();
    fmt = b.dataset.f;
    if (isBackup() && !wasBackup) range = 'all';
    renderFmt();
  });
  ov.querySelectorAll('[data-r]').forEach((b) => b.onclick = () => { range = b.dataset.r; renderRange(); });
  const selectedRange = () => {
    if (range === 'all') return null;
    if (range === 'month') return monthRange();
    if (range === 'year') { const y = new Date().getFullYear(); return { start: `${y}-01-01`, end: `${y}-12-31` }; }
    const start = ov.querySelector('[data-el="start"]').value;
    const end = ov.querySelector('[data-el="end"]').value;
    if (!start || !end) throw new Error('請選開始與結束日期');
    if (start > end) throw new Error('開始日期不能晚於結束日期');
    return { start, end };
  };
  ov.querySelector('[data-el="go"]').onclick = async () => {
    let qs = `format=${fmt}`;
    try {
      const sel = selectedRange();
      if (sel) qs += `&start_date=${sel.start}&end_date=${sel.end}`;
      const res = await apiCall(`/admin/api/accounting/export?${qs}`);
      if (!res.ok) throw new Error((await res.json().catch(() => ({}))).error || '匯出失敗');
      // 瀏覽器：直接下載；APK：WebView 不處理下載，改存到 app 內再開原生分享
      const result = await saveResponse(res, `記帳_${monthStr()}.${fmt === 'xlsx' ? 'xlsx' : fmt}`);
      if (result === 'downloaded') showToast('已開始下載', 'success');
    } catch (e) { showToast(e.message, 'error'); }
  };
}

// 後端上限：JSON 走一般的 16MB（留一點餘裕），zip 是 backup_zip.MAX_ZIP_BYTES（512MB）。
// 太大的檔先在前端擋下，不用傳完才被拒
const MAX_IMPORT_BYTES = { json: 15 * 1024 * 1024, zip: 512 * 1024 * 1024 };
const IMPORT_LIMIT_LABEL = { json: '15MB', zip: '512MB' };
const IMPORT_KINDS = [
  ['records', '記錄'], ['wallets', '錢包'], ['debts', '欠款'], ['recurring', '定期'], ['budget', '預算'],
];

function photoSummaryHtml(p) {
  if (!p || (p.imported + p.kept + p.missing) === 0) return '';
  const missing = p.missing ? `・缺檔 ${p.missing}` : '';
  return `<div class="list-row"><span style="flex:1;color:var(--muted)">照片</span>
      <span class="mono" style="font-size:13px;color:var(--text2)">還原 ${p.imported + p.kept}${missing}</span></div>`;
}

function importSummaryHtml(result) {
  const details = result.details || { records: result };
  const rows = IMPORT_KINDS.filter(([k]) => details[k]).map(([k, label]) => {
    const d = details[k];
    return `<div class="list-row"><span style="flex:1;color:var(--muted)">${label}</span>
      <span class="mono" style="font-size:13px;color:var(--text2)">新增 ${d.imported}・重複 ${d.duplicates}・無效 ${d.invalid}</span></div>`;
  }).join('') + photoSummaryHtml(details.photos);
  return `<div class="card" style="padding:0;overflow:hidden;margin-bottom:var(--space-lg)" data-el="summary">${rows}</div>`;
}

/** 匯入備份：選 JSON 檔 → 選「合併」或「整批還原」→ 上傳。完整備份（2.0）兩種都可，
 * 舊格式只能合併（後端會擋）。整批還原會清掉目前資料，送出前再確認一次。 */
function openImport() {
  const ov = sheet('匯入備份', `
    <div style="font-size:13px;color:var(--muted2);margin-bottom:var(--space-xs)">備份檔（「匯出報表 → 備份」的 .json，或「備份＋照片」的 .zip）</div>
    <input type="file" accept=".json,.zip,application/json,application/zip" data-el="file" class="field" style="margin-bottom:var(--space-emphasis)">
    <div style="font-size:13px;color:var(--muted2);margin-bottom:var(--space-xs)">方式</div>
    <div class="segment" data-el="mode" style="margin-bottom:var(--space-xs)"><button data-m="merge" class="active">合併</button><button data-m="replace">整批還原</button></div>
    <div data-el="modeHint" style="font-size:13px;color:var(--muted2);margin-bottom:18px;line-height:1.5"></div>
    <button class="btn-primary" data-el="go" style="width:100%"><i class="ti ti-file-import"></i> 匯入</button>
    <div data-el="result" style="margin-top:var(--space-lg)"></div>`);
  const HINTS = {
    merge: '把備份加進目前的資料；已經有的不會重複加入。',
    replace: '<span style="color:var(--expense)">先刪除目前所有記錄、錢包、預算、定期、欠款，再換成備份的內容。</span>舊格式備份、只含部分日期的備份不能用這個方式。',
  };
  let mode = 'merge';
  const renderMode = () => {
    ov.querySelectorAll('[data-m]').forEach((x) => x.classList.toggle('active', x.dataset.m === mode));
    ov.querySelector('[data-el="modeHint"]').innerHTML = HINTS[mode];
  };
  renderMode();
  ov.querySelectorAll('[data-m]').forEach((b) => b.onclick = () => { mode = b.dataset.m; renderMode(); });

  const go = ov.querySelector('[data-el="go"]');
  go.onclick = async () => {
    const file = ov.querySelector('[data-el="file"]').files[0];
    if (!file) { showToast('請先選擇備份檔', 'warning'); return; }
    const kind = /\.zip$/i.test(file.name) || /zip/.test(file.type) ? 'zip' : 'json';
    if (file.size > MAX_IMPORT_BYTES[kind]) { showToast(`檔案超過 ${IMPORT_LIMIT_LABEL[kind]}，無法匯入`, 'warning'); return; }
    if (!isOnline()) { showToast('匯入需要連線', 'warning'); return; }
    if (mode === 'replace' && !(await showConfirm('整批還原會先刪除目前所有資料，確定要繼續？', { confirmText: '刪除並還原' }))) return;
    go.disabled = true;
    try {
      let body;
      if (kind === 'zip') {
        showToast('上傳中，檔案大時要等一下…', 'info');
        body = new FormData();
        body.append('file', file, file.name);
      } else {
        body = await file.text();
      }
      const res = await apiCall(`/admin/api/accounting/import?mode=${mode}`, { method: 'POST', body });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.error || '匯入失敗');
      ov.querySelector('[data-el="result"]').innerHTML = `${importSummaryHtml(data)}
        <button class="btn-primary" data-el="reload" style="width:100%">完成並重新載入</button>`;
      ov.querySelector('[data-el="reload"]').onclick = () => location.reload();
      emit('records:changed');
      showToast('匯入完成', 'success');
    } catch (e) {
      showToast(e.message, 'error');
    } finally {
      go.disabled = false;
    }
  };
}

/** 照片瀏覽介面（功能性版本，視覺細節之後再調整）：跨記錄縮圖網格，分頁
 * 用「載入更多」，點縮圖先全螢幕放大看圖，放大檢視裡再點「查看記錄」才跳轉
 * 到對應記帳記錄的編輯視窗。 */
function openPhotoGallery() {
  const ov = sheet('照片', '<div style="text-align:center;color:var(--muted2);padding:var(--space-xl)">載入中…</div>');
  const PAGE_SIZE = 30;
  let items = [];
  let page = 1;
  let totalPages = 1;
  const objectUrls = [];

  async function loadThumb(item, idx) {
    try {
      const url = await fetchPhotoUrl(item.record_id, item.photo_id);
      objectUrls.push(url);
      const el = ov.querySelector(`[data-el="thumb-${idx}"]`);
      if (el) el.innerHTML = `<img src="${url}" style="width:100%;height:100%;object-fit:cover">`;
    } catch {
      /* 抓不到就留預設圖示，不擋其他張 */
    }
  }

  function itemHtml(it, idx) {
    const dateShort = (it.record_date || '').slice(5);
    return `<div data-photo-idx="${idx}" style="cursor:pointer;border-radius:10px;overflow:hidden;background:var(--fill);aspect-ratio:1;position:relative">
      <div data-el="thumb-${idx}" style="width:100%;height:100%;display:flex;align-items:center;justify-content:center;color:var(--faint);font-size:var(--text-xl)"><i class="ti ti-photo"></i></div>
      <div style="position:absolute;bottom:0;left:0;right:0;background:rgba(0,0,0,.55);color:#fff;font-size:10px;padding:2px var(--space-3xs);text-align:center;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">${escapeHtml(it.record_category || '')} ${dateShort}</div>
    </div>`;
  }

  async function loadPage() {
    const data = await fetchPhotoGallery(page, PAGE_SIZE);
    totalPages = data.total_pages;
    const newItems = data.items || [];
    const startIdx = items.length;
    items = items.concat(newItems);
    const body = ov.querySelector('[data-el="body"]');
    if (!items.length) {
      body.innerHTML = '<div style="text-align:center;color:var(--muted2);padding:30px 0">尚無照片</div>';
      return;
    }
    body.innerHTML = `
      <div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(90px,1fr));gap:var(--space-xs)">${items.map(itemHtml).join('')}</div>
      ${page < totalPages ? '<button class="btn-primary" data-el="more" style="width:100%;margin-top:var(--space-emphasis);background:var(--fill);color:var(--text);box-shadow:none">載入更多</button>' : ''}`;
    const moreBtn = body.querySelector('[data-el="more"]');
    if (moreBtn) moreBtn.onclick = async () => { page++; await loadPage(); };
    newItems.forEach((it, i) => loadThumb(it, startIdx + i));
  }

  function cleanup() { objectUrls.forEach((u) => URL.revokeObjectURL(u)); }
  // 點縮圖先放大看圖：只掛一次在 ov 上（loadPage 會重繪內容多次，掛在會被
  // 整批替換的節點上會累積重複監聽）
  ov.addEventListener('click', (e) => {
    const cell = e.target.closest('[data-photo-idx]');
    if (cell) {
      const it = items[Number(cell.dataset.photoIdx)];
      const img = cell.querySelector('img');
      if (!it || !img) return; // 縮圖還沒載完，先不放大
      openPhotoLightbox(img.src, () => {
        cleanup();
        ov.remove();
        emit('nav', 'ledger');
        openEditById(it.record_id);
      });
      return;
    }
    if (e.target === ov || e.target.closest('[data-close]')) cleanup();
  });

  loadPage().catch((e) => {
    const body = ov.querySelector('[data-el="body"]');
    if (body) body.innerHTML = `<div style="color:var(--expense)">${escapeHtml(e.message)}</div>`;
  });
}

// 「記帳提醒」入口暫時隱藏：目前只會存設定，沒有任何程式會發通知。程式保留，做好通知再改回 true。
const REMINDER_ENTRY_ENABLED = false;
const REMINDER_KEY = 'v2-reminder';
function getReminder() { try { return JSON.parse(localStorage.getItem(REMINDER_KEY)) || { on: false, time: '21:00' }; } catch { return { on: false, time: '21:00' }; } }
function openReminder() {
  const r = getReminder();
  const ov = sheet('記帳提醒', `
    <div class="list-row" style="border:none;padding:0 0 var(--space-emphasis)">
      <span style="flex:1;color:var(--text)">每日提醒</span>
      <label style="position:relative;display:inline-block;width:46px;height:26px">
        <input data-el="on" type="checkbox" ${r.on ? 'checked' : ''} style="opacity:0;width:0;height:0">
        <span data-el="track" style="position:absolute;inset:0;border-radius:999px;background:${r.on ? 'var(--accent)' : 'var(--border-strong)'};transition:.2s;cursor:pointer"></span>
        <span data-el="knob" style="position:absolute;top:3px;left:${r.on ? '23px' : '3px'};width:20px;height:20px;background:#fff;border-radius:50%;transition:.2s;pointer-events:none"></span>
      </label>
    </div>
    <div class="list-row" style="border:none;padding:0"><span style="flex:1;color:var(--text)">提醒時間</span><input data-el="time" type="time" class="field" style="width:130px" value="${r.time}"></div>
    <div style="font-size:var(--text-base);color:var(--muted2);margin-top:var(--space-base)">提醒為本機功能，需允許瀏覽器通知權限</div>`);
  const cb = ov.querySelector('[data-el="on"]'), track = ov.querySelector('[data-el="track"]'), knob = ov.querySelector('[data-el="knob"]'), time = ov.querySelector('[data-el="time"]');
  function save() { localStorage.setItem(REMINDER_KEY, JSON.stringify({ on: cb.checked, time: time.value })); }
  track.onclick = () => { cb.checked = !cb.checked; track.style.background = cb.checked ? 'var(--accent)' : 'var(--border-strong)'; knob.style.left = cb.checked ? '23px' : '3px'; if (cb.checked && 'Notification' in window) Notification.requestPermission(); save(); };
  time.onchange = save;
}

const THEME_LABEL = [['system', '系統', 'ti-device-desktop'], ['light', '亮色', 'ti-sun'], ['dark', '暗色', 'ti-moon']];
function themeSegment() {
  const pref = getThemePref();
  return `<div class="segment" data-el="theme">${THEME_LABEL.map(([v, l, ic]) => `<button data-theme-v="${v}" class="${pref === v ? 'active' : ''}" style="display:flex;align-items:center;justify-content:center;gap:5px"><i class="ti ${ic}"></i>${l}</button>`).join('')}</div>`;
}

let detachSyncStatus = null;

// 讓「資料同步」那格即時反映線上/離線。router 的 view 沒有 unmount hook，
// 用模組級 detach 守衛：每次重新 wire 前先移除上一組監聽，避免累積洩漏
// （同時只會有一個設定頁存在，最多殘留一組指向已卸載元素的監聽，無害）。
function wireSyncStatus(scope) {
  if (detachSyncStatus) { detachSyncStatus(); detachSyncStatus = null; }
  const el = scope.querySelector('[data-el="sync-status"]');
  if (!el) return;
  const update = () => { el.textContent = isOnline() ? '已同步' : '離線'; };
  update();
  window.addEventListener('online', update);
  window.addEventListener('offline', update);
  detachSyncStatus = () => {
    window.removeEventListener('online', update);
    window.removeEventListener('offline', update);
  };
}

let geoBusy = false;

/** 「記帳時記錄位置」開關：打開時才向系統要定位權限；被拒絕就維持關閉。 */
async function toggleGeo(root) {
  if (geoBusy) return;
  const statusEl = root.querySelector('[data-el="geo-status"]');
  const setStatus = () => { if (statusEl) statusEl.textContent = geoEnabled() ? '開' : '關'; };
  if (geoEnabled()) {
    setGeoEnabled(false);
    setStatus();
    showToast('已關閉；之後記帳不再記錄位置，已記的座標不會刪除', 'info');
    return;
  }
  geoBusy = true;
  if (statusEl) statusEl.textContent = '取得權限中…';
  const { error } = await requestPosition({ timeout: 15000, maximumAge: 0 });
  geoBusy = false;
  if (error === 'denied' || error === 'unsupported') {
    setStatus();
    showToast(error === 'denied' ? '沒有定位權限，請到瀏覽器或系統設定允許後再開' : '這個瀏覽器不支援定位', 'warning');
    return;
  }
  setGeoEnabled(true);
  setStatus();
  showToast(error ? '已開啟，但目前取不到位置；記帳時會再試' : '已開啟：記帳時會記錄座標（只存在你的帳號）', 'success');
}

const HOME_ROUTE_TEXT = { home: '目前走家裡區網', remote: '目前走 Tailscale', none: '目前沒有連線' };

/** 在家直連（只有 APK 有）：填 NAS 在家裡的 IP，由殼自動選擇走區網或 Tailscale */
async function openHomeNetwork(root) {
  const plugin = homeNetwork();
  let status;
  try { status = await plugin.status(); } catch (e) { showToast(e.message || '讀取設定失敗', 'error'); return; }
  if (!status.supported) { showToast('這支手機的 Android System WebView 太舊，請先到 Play 商店更新', 'warning'); return; }
  const ov = sheet('在家直連', `
    <div style="font-size:var(--text-base);color:var(--text2);line-height:1.6;margin-bottom:var(--space-lg)">
      填伺服器在家裡的 IP，在家就不用開 Tailscale。出門會自動改走 Tailscale，登入和資料都不受影響。IP 只存在這支手機。
    </div>
    <input data-el="address" type="text" inputmode="decimal" class="field mono" style="margin-bottom:var(--space-xs)" placeholder="例如 192.168.1.10" autocomplete="off" aria-label="伺服器在家裡的 IP" value="${escapeHtml(status.address)}">
    <div data-el="result" role="status" style="font-size:13px;color:var(--muted2);margin-bottom:var(--space-lg);line-height:1.5">${status.address ? HOME_ROUTE_TEXT[status.route] || '' : ''}</div>
    <button class="btn-primary" data-el="go" style="width:100%">儲存並測試</button>
    <button class="btn-primary" data-el="off" style="width:100%;margin-top:var(--space-base);background:var(--fill);color:var(--text);box-shadow:none;${status.address ? '' : 'display:none'}">關閉在家直連</button>`);
  const input = ov.querySelector('[data-el="address"]'), result = ov.querySelector('[data-el="result"]');
  const go = ov.querySelector('[data-el="go"]'), off = ov.querySelector('[data-el="off"]');
  const save = async (address) => {
    go.disabled = true; off.disabled = true;
    result.textContent = '測試中…';
    try {
      const res = await plugin.save({ address });
      input.value = res.address;
      off.style.display = res.address ? '' : 'none';
      root.querySelector('[data-el="home-status"]').textContent = res.address ? '開' : '關';
      if (!res.address) result.textContent = '已關閉，一律走 Tailscale';
      else result.textContent = res.reachable ? '連上了，在家會直接走區網' : '已儲存，但現在連不到這個 IP。人在外面的話是正常的；在家請確認 Wi-Fi 和 IP。';
    } catch (e) {
      result.textContent = e.message || '儲存失敗';
    } finally {
      go.disabled = false; off.disabled = false;
    }
  };
  go.onclick = () => {
    const address = input.value.trim();
    if (!address) { showToast('請輸入 IP', 'warning'); return; }
    save(address);
  };
  off.onclick = () => save('');
}

function menuGroup(rows) {
  return `<div class="card" style="padding:0;overflow:hidden;margin-bottom:var(--space-lg)">${rows.map((r) => `
    <div class="list-row" data-act="${r.act}" style="cursor:pointer">
      <i class="ti ${r.icon}" style="font-size:var(--text-xl);color:var(--muted)"></i>
      <span style="flex:1;color:var(--text);font-size:15px">${r.label}</span>
      ${r.extra ? `<span ${r.extraEl ? `data-el="${r.extraEl}"` : ''} style="font-size:13px;color:var(--muted2)">${r.extra}</span>` : ''}
      <i class="ti ti-chevron-right" style="color:var(--faint)"></i>
    </div>`).join('')}</div>`;
}

async function render(container, mode) {
  const user = getUserData() || {};
  const initial = (user.name || 'U').slice(0, 1);
  let recurCount = '';
  try { const rc = await apiJson('/admin/api/recurring'); recurCount = `${rc.length} 項`; } catch { /* 忽略 */ }
  const debtCount = debtCountText(await fetchDebtTotals());
  let home = null;
  try { home = await homeNetwork()?.status(); } catch { /* 讀不到就不顯示這一列 */ }

  const inner = document.createElement('div');
  inner.innerHTML = `
    <div class="card" style="display:flex;align-items:center;gap:var(--space-emphasis);padding:var(--space-lg);margin-bottom:18px">
      <div class="avatar" style="width:50px;height:50px;font-size:var(--text-xl)">${escapeHtml(initial)}</div>
      <div style="flex:1"><div style="font-weight:600;font-size:var(--text-lg);color:var(--text)">${escapeHtml(user.name || '使用者')}</div><div style="font-size:13px;color:var(--muted2)">${escapeHtml(user.email || '')}</div></div>
    </div>
    ${menuGroup([
      { act: 'account', icon: 'ti-wallet', label: '帳戶管理' },
      { act: 'wallet', icon: 'ti-coin', label: '錢包管理' },
      { act: 'category', icon: 'ti-category', label: '分類設定' },
      { act: 'recurring', icon: 'ti-repeat', label: '定期項目', extra: recurCount, extraEl: 'recur-count' },
      { act: 'debts', icon: 'ti-arrows-exchange', label: '欠款', extra: debtCount || ' ', extraEl: 'debt-count' },
      { act: 'photos', icon: 'ti-photo', label: '照片' },
    ])}
    ${menuGroup([
      { act: 'sync', icon: 'ti-refresh', label: '資料同步', extra: isOnline() ? '已同步' : '離線', extraEl: 'sync-status' },
      { act: 'export', icon: 'ti-file-export', label: '匯出報表' },
      { act: 'import', icon: 'ti-file-import', label: '匯入備份' },
      ...(REMINDER_ENTRY_ENABLED ? [{ act: 'reminder', icon: 'ti-bell', label: '記帳提醒' }] : []),
      { act: 'geo', icon: 'ti-map-pin', label: '記帳時記錄位置', extra: geoEnabled() ? '開' : '關', extraEl: 'geo-status' },
      ...(home ? [{ act: 'home', icon: 'ti-home', label: '在家直連', extra: home.address ? '開' : '關', extraEl: 'home-status' }] : []),
    ])}
    <div class="card" style="padding:var(--space-emphasis);margin-bottom:var(--space-lg)">
      <div style="display:flex;align-items:center;gap:13px;margin-bottom:var(--space-base)"><i class="ti ti-palette" style="font-size:var(--text-xl);color:var(--muted)"></i><span style="flex:1;color:var(--text);font-size:15px">外觀主題</span></div>
      ${themeSegment()}
    </div>
    <div style="text-align:center;font-size:var(--text-base);color:var(--faint)">記帳 App v2 · 設計稿實作</div>`;

  inner.addEventListener('click', (e) => {
    const row = e.target.closest('[data-act]');
    if (row) {
      const act = row.dataset.act;
      if (act === 'account') openAccount();
      else if (act === 'wallet') openWalletManager();
      else if (act === 'category') openCategory();
      else if (act === 'recurring') openRecurring();
      else if (act === 'debts') openDebts();
      else if (act === 'photos') openPhotoGallery();
      else if (act === 'export') openExport();
      else if (act === 'import') openImport();
      else if (act === 'reminder') openReminder();
      else if (act === 'geo') toggleGeo(inner);
      else if (act === 'home') openHomeNetwork(inner);
      else if (act === 'sync') showToast(isOnline() ? '資料即時同步至雲端，免手動備份' : '目前離線，顯示本地快取；恢復連線後會即時同步', 'info');
      return;
    }
    const tb = e.target.closest('[data-theme-v]');
    if (tb) { setThemePref(tb.dataset.themeV); inner.querySelectorAll('[data-theme-v]').forEach((x) => x.classList.toggle('active', x === tb)); }
  });

  wireSyncStatus(inner);

  if (mode === 'desktop') {
    const page = document.createElement('div'); page.className = 'page';
    page.innerHTML = '<div class="page-title" style="margin-bottom:var(--space-xl)">我的</div>';
    inner.style.maxWidth = '560px'; page.appendChild(inner);
    container.innerHTML = ''; container.appendChild(page);
  } else {
    container.innerHTML = '<div style="padding:var(--space-2xs) var(--space-xl) 0;flex-shrink:0"><span style="font-weight:700;font-size:22px;color:var(--text)">我的</span></div>';
    const scroll = document.createElement('div');
    scroll.className = 'noscroll';
    scroll.style.cssText = 'flex:1;overflow-y:auto;padding:var(--space-lg) var(--space-xl) 100px';
    scroll.appendChild(inner);
    container.appendChild(scroll);
  }
}

export function renderSettingsMobile(c) { return render(c, 'mobile'); }
export function renderSettingsDesktop(c) { return render(c, 'desktop'); }
