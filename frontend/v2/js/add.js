/**
 * add.js — 記一筆：計算機式數字鍵盤（可算 120+50=）、兩層分類、備註、
 * 日期、設為定期（排程摘要），以及電子發票入口。存檔串 POST records，
 * 定期則另 POST recurring。可連續記帳。
 *
 * 兩種外殼（邏輯共用）：
 *  - 手機 (<900px)：全螢幕計算機式介面。
 *  - 電腦 (≥900px)：820px 置中兩欄彈窗（金額鍵盤輸入 + 選點展開計算機、
 *    完整分類網格、右欄發票入口）。
 */

import { apiJson } from './api.js';
import { CATEGORY_TREE, QUICK_LEAVES, categoryMeta, DESKTOP_BREAKPOINT } from './config.js';
import { showToast, showConfirm, todayStr, escapeHtml, timeStamp } from './utils.js';
import { emit } from './store.js';
import { openInvoiceScan } from './invoice.js';

// 電子發票入口暫時隱藏（使用者實際沒在用）；程式保留，改回 true 即恢復。
const INVOICE_ENTRY_ENABLED = false;
import { fetchWallets, walletMeta, walletChipsHtml, locationChipsHtml } from './wallet.js';
import { isOnline, enqueueOutbox, genClientId } from './offline.js';
import { compressImage, uploadPhotos, openPhotoLightbox } from './photos.js';
import { readPhotoExif, takenAtDate, exifForUpload, geoFromExif } from './exif.js';
import { captureGeo } from './geo.js';

const GEO_QUICK_WAIT_MS = 300; // 定位在這之內回來就一起送；沒回來先存記錄、之後再補座標

function localDateStr(d) {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
}

let host = null;          // 掛載容器（覆蓋層）
let mode = 'mobile';      // mobile | desktop
let type = 'expense';     // expense | income
let category = '';        // 目前選取的葉分類
let walletId = null;      // 目前選取的錢包（null = 未分類），與 category 各自獨立的欄位
let location = null;      // 位置（bank/cash）——僅收入需要使用者手動選；支出由後端自動判斷
let splitOpen = false;     // 收入拆分欄位是否展開（預設收起，只有收入類型才會顯示切換連結）
let restrictedAmountStr = ''; // 受限資金金額（字串輸入值，僅收入拆分時使用）
let restrictedNote = '';   // 受限資金用途
let date = todayStr();
let note = '';
let recurring = false;
let recur = { every: 1, unit: 'month', end: 'never', count: 12 };
// 計算機狀態
let acc = null, op = null, buf = '';
// 待上傳照片：{file(壓縮後), url(預覽用 objectURL)}[]；存檔成功、拿到 record id 後才真正上傳
let pendingPhotos = [];

const LAST_CATEGORY_KEY = 'add:lastCategory';

/** 讀取上次存檔成功的分類（依收入/支出分開記）；分類已不存在就當沒記過。localStorage 不可用時安靜略過 */
function recallCategory(t) {
  try {
    const saved = JSON.parse(localStorage.getItem(LAST_CATEGORY_KEY) || '{}')[t];
    const valid = CATEGORY_TREE[t].some((g) => g.items.includes(saved));
    return valid ? saved : '';
  } catch {
    return '';
  }
}
function rememberCategory() {
  if (!category) return;
  try {
    const all = JSON.parse(localStorage.getItem(LAST_CATEGORY_KEY) || '{}');
    localStorage.setItem(LAST_CATEGORY_KEY, JSON.stringify({ ...all, [type]: category }));
  } catch { /* 無痕模式或儲存被封鎖：不影響記帳 */ }
}

const LAST_WALLET_KEY = 'add:lastWallet';

/** 上次存檔成功用的錢包 id（「未分類」記為空字串，讀回來是 null）；是否還存在由 openAdd 在錢包清單載入後驗證 */
function recallWallet() {
  try { return localStorage.getItem(LAST_WALLET_KEY) || null; } catch { return null; }
}
function rememberWallet() {
  try { localStorage.setItem(LAST_WALLET_KEY, walletId || ''); } catch { /* 儲存不可用：不影響記帳 */ }
}

const UNIT_LABEL = { day: '天', week: '週', month: '個月', year: '年' };
const MAX_PENDING_PHOTOS = 20; // 與後端 MAX_PHOTOS_PER_RECORD 一致，前端先攔一次給即時提示

function evaluate() {
  const b = buf === '' ? (acc === null ? 0 : acc) : parseFloat(buf);
  if (op !== null && acc !== null && buf !== '') return apply(acc, op, parseFloat(buf));
  return acc !== null && buf === '' ? acc : b;
}
function apply(a, o, b) {
  const r = o === '+' ? a + b : o === '-' ? a - b : o === '×' ? a * b : o === '÷' ? (b === 0 ? a : a / b) : b;
  return Math.round(r * 100) / 100;
}
function displayAmount() {
  return buf !== '' ? buf : (acc !== null ? String(acc) : '0');
}
function pressDigit(d) {
  if (d === '.' && buf.includes('.')) return;
  if (buf === '0' && d !== '.') buf = d; else buf += d;
  refresh();
}
function pressOp(o) {
  if (buf === '' && acc === null) return;
  if (op !== null && buf !== '') { acc = apply(acc, op, parseFloat(buf)); }
  else if (buf !== '') { acc = parseFloat(buf); }
  op = o; buf = '';
  refresh();
}
function pressEq() {
  if (op !== null && buf !== '') { acc = apply(acc, op, parseFloat(buf)); op = null; buf = ''; }
  else if (buf !== '') { acc = parseFloat(buf); buf = ''; }
  refresh();
}
function backspace() { if (buf) buf = buf.slice(0, -1); refresh(); }
function clearCalc() { acc = null; op = null; buf = ''; refresh(); }

function recurSummary() {
  const endText = recur.end === 'never' ? '永不結束' : recur.end === 'count' ? `重複 ${recur.count} 次` : '至指定日期';
  return `每 ${recur.every} ${UNIT_LABEL[recur.unit]}・${endText}`;
}

/** 共用鍵盤（含 C 清除鍵） */
function keypadHtml() {
  const keys = ['7', '8', '9', '÷', '4', '5', '6', '×', '1', '2', '3', '-', '.', '0', '⌫', '+'];
  const cells = keys.map((k) => {
    if (k === '÷' || k === '×') return `<button class="op" data-op="${k}">${k}</button>`;
    if (k === '-') return `<button class="op" data-op="-">−</button>`;
    if (k === '+') return `<button class="op" data-op="+">＋</button>`;
    if (k === '⌫') return `<button data-back="1"><i class="ti ti-backspace"></i></button>`;
    return `<button data-digit="${k}">${k}</button>`;
  }).join('');
  return cells
    + `<button data-clear="1" style="color:var(--expense)">C</button>`
    + `<button data-eq="1" style="grid-column:span 2">=</button>`
    + `<button class="save" data-save="1">儲存</button>`;
}

/** 分類選取區：手機=常用細項+更多；電腦=完整兩層網格 */
function catAreaHtml() {
  if (mode === 'desktop') {
    return CATEGORY_TREE[type].map((g) => `
      <div style="margin-bottom:var(--space-base)">
        <div style="font-size:var(--text-base);color:var(--text3);font-weight:600;margin-bottom:7px"><i class="ti ${g.icon}" style="color:${g.color};margin-right:5px"></i>${g.group}</div>
        <div style="display:grid;grid-template-columns:repeat(4,1fr);gap:7px">
          ${g.items.map((leaf) => `<button class="chip${category === leaf ? ' active' : ''}" data-leaf="${escapeHtml(leaf)}"><i class="ti ${g.icon}" style="color:${g.color}"></i><span>${escapeHtml(leaf)}</span></button>`).join('')}
        </div>
      </div>`).join('');
  }
  const leaves = QUICK_LEAVES[type];
  return leaves.map((leaf) => {
    const m = categoryMeta(leaf);
    return `<button class="chip${category === leaf ? ' active' : ''}" data-leaf="${escapeHtml(leaf)}"><i class="ti ${m.icon}"></i><span>${escapeHtml(leaf)}</span></button>`;
  }).join('') + `<button class="chip" data-more="1"><i class="ti ti-dots"></i><span>更多</span></button>`;
}

function renderCatArea() {
  const area = host.querySelector('[data-el="catArea"]');
  if (area) area.innerHTML = catAreaHtml();
}
function highlightCat() {
  host.querySelectorAll('[data-el="catArea"] [data-leaf]').forEach((b) => b.classList.toggle('active', b.dataset.leaf === category));
}

function renderWalletArea() {
  const area = host.querySelector('[data-el="walletArea"]');
  if (area) area.innerHTML = walletChipsHtml(walletId);
}
function highlightWallet() {
  host.querySelectorAll('[data-el="walletArea"] [data-wallet]').forEach((b) => b.classList.toggle('active', (b.dataset.wallet || null) === walletId));
}

function renderLocationArea() {
  const area = host.querySelector('[data-el="locationArea"]');
  if (area) area.innerHTML = locationChipsHtml(location);
}
function highlightLocation() {
  host.querySelectorAll('[data-el="locationArea"] [data-location]').forEach((b) => b.classList.toggle('active', b.dataset.location === location));
}

/** 照片縮圖列：已選照片 + 一顆加號（離線時停用，照片需連線上傳） */
function photoAreaHtml() {
  const online = isOnline();
  const thumbs = pendingPhotos.map((p, i) => `
    <div data-photo-view="${i}" style="position:relative;width:56px;height:56px;flex-shrink:0;cursor:pointer">
      <img src="${p.url}" style="width:100%;height:100%;object-fit:cover;border-radius:10px;border:1px solid var(--border)">
      <button data-photo-remove="${i}" style="position:absolute;top:-6px;right:-6px;width:20px;height:20px;border-radius:50%;border:none;background:var(--expense);color:#fff;display:flex;align-items:center;justify-content:center;cursor:pointer;padding:0"><i class="ti ti-x" style="font-size:var(--text-base)"></i></button>
    </div>`).join('');
  const tile = 'width:56px;height:56px;flex-shrink:0;display:flex;align-items:center;justify-content:center;border:1px dashed var(--border-strong);border-radius:10px;color:var(--muted);cursor:pointer';
  // 拍照：capture 讓手機直接開後置鏡頭（桌機瀏覽器會忽略，退回一般選檔）；選照片：可複選
  const addBtn = online
    ? `<label style="${tile}" title="拍照">
        <i class="ti ti-camera" style="font-size:var(--text-xl)"></i>
        <input data-el="photoCapture" type="file" accept="image/*" capture="environment" style="display:none">
      </label>
      <label style="${tile}" title="選照片">
        <i class="ti ti-photo-plus" style="font-size:var(--text-xl)"></i>
        <input data-el="photoFile" type="file" accept="image/*" multiple style="display:none">
      </label>`
    : `<div style="width:56px;height:56px;flex-shrink:0;display:flex;align-items:center;justify-content:center;border:1px dashed var(--border);border-radius:10px;color:var(--faint)" title="照片需連線上傳"><i class="ti ti-camera-off" style="font-size:18px"></i></div>`;
  return thumbs + addBtn;
}

function renderPhotoArea() {
  const area = host && host.querySelector('[data-el="photoArea"]');
  if (!area) return;
  area.innerHTML = photoAreaHtml();
  area.querySelectorAll('[data-el="photoFile"], [data-el="photoCapture"]').forEach((input) => {
    input.addEventListener('change', (e) => { addPhotoFiles(e.target.files); e.target.value = ''; });
  });
}

// 網路狀態變了就重繪照片區：否則開啟當下被判定離線時，拍照／選照片按鈕會一直卡在停用狀態（手機拍完照回來常短暫回報離線）
window.addEventListener('online', renderPhotoArea);
window.addEventListener('offline', renderPhotoArea);

async function addPhotoFiles(fileList) {
  const files = Array.from(fileList || []);
  if (!files.length) return;
  const room = MAX_PENDING_PHOTOS - pendingPhotos.length;
  if (room <= 0) { showToast(`單筆記錄最多 ${MAX_PENDING_PHOTOS} 張照片`, 'warning'); return; }
  if (files.length > room) showToast(`最多再加 ${room} 張，已為您選前 ${room} 張`, 'warning');
  for (const file of files.slice(0, room)) {
    // 壓縮會重新編碼、EXIF 全丟，所以先讀
    const exif = await readPhotoExif(file);
    const compressed = await compressImage(file);
    pendingPhotos.push({ file: compressed, url: URL.createObjectURL(compressed), exif });
    prefillDateFromPhoto(exif);
  }
  renderPhotoArea();
}

/** 照片有拍攝時間、日期還是預設的今天、且拍攝日不是今天 → 把日期改成拍攝日（使用者可再改）。 */
function prefillDateFromPhoto(exif) {
  const taken = takenAtDate(exif);
  if (!taken || taken > new Date() || date !== todayStr()) return;
  const takenDate = localDateStr(taken);
  if (takenDate === date) return;
  date = takenDate;
  host?.querySelectorAll('[data-el="date"]').forEach((el) => { el.value = date; });
  showToast(`已依照片拍攝時間把日期改成 ${date}，可再修改`, 'info');
}

/** 有照片拍攝時間、且與所選日期同一天時，用它當記帳時刻（比按儲存的時間準）。 */
function photoTakenAt() {
  for (const p of pendingPhotos) {
    const taken = takenAtDate(p.exif);
    if (taken && localDateStr(taken) === date) return taken;
  }
  return null;
}

/** 第一張有座標的照片 → geo（拍照當下的位置，比按儲存時準）。 */
function photoGeo() {
  for (const p of pendingPhotos) {
    const geo = geoFromExif(p.exif);
    if (geo) return geo;
  }
  return null;
}

/** 等定位最多 GEO_QUICK_WAIT_MS；沒回來回 undefined（之後由 patchGeoLater 補）。 */
function quickGeo(promise) {
  if (!promise) return Promise.resolve(null);
  return Promise.race([promise, new Promise((r) => setTimeout(() => r(undefined), GEO_QUICK_WAIT_MS))]);
}

/** 記錄已存、定位晚到：補寫座標。失敗不打擾使用者（座標只是附加資訊）。 */
function patchGeoLater(promise, recordId) {
  if (!promise || !recordId) return;
  promise.then((geo) => {
    if (!geo) return;
    apiJson(`/admin/api/accounting/records/${recordId}`, { method: 'PUT', body: JSON.stringify({ geo }) }).catch(() => {});
  });
}

function removePhotoAt(i) {
  const p = pendingPhotos[i];
  if (!p) return;
  URL.revokeObjectURL(p.url);
  pendingPhotos.splice(i, 1);
  renderPhotoArea();
}

function resetPhotos() {
  pendingPhotos.forEach((p) => URL.revokeObjectURL(p.url));
  pendingPhotos = [];
  renderPhotoArea();
}

/** 這筆收入是否要拆出受限資金（代收代付，如學費夾零用錢） */
function toggleSplit() {
  splitOpen = !splitOpen;
  const fields = host.querySelector('[data-el="splitFields"]');
  if (fields) fields.classList.toggle('hidden', !splitOpen);
  const chevron = host.querySelector('[data-el="splitChevron"]');
  if (chevron) chevron.style.transform = splitOpen ? 'rotate(90deg)' : '';
}
function resetSplit() {
  splitOpen = false; restrictedAmountStr = ''; restrictedNote = '';
  const fields = host && host.querySelector('[data-el="splitFields"]');
  if (fields) fields.classList.add('hidden');
  const chevron = host && host.querySelector('[data-el="splitChevron"]');
  if (chevron) chevron.style.transform = '';
  const ra = host && host.querySelector('[data-el="restrictedAmount"]'); if (ra) ra.value = '';
  const rn = host && host.querySelector('[data-el="restrictedNote"]'); if (rn) rn.value = '';
}

function refresh() {
  if (!host) return;
  const amt = displayAmount();
  const amountText = host.querySelector('[data-el="amount"]');
  if (amountText) amountText.textContent = amt;
  const amountInput = host.querySelector('[data-el="amountInput"]');
  if (amountInput && document.activeElement !== amountInput) amountInput.value = amt === '0' ? '' : amt;

  const sign = host.querySelector('[data-el="sign"]');
  if (sign) { sign.textContent = type === 'expense' ? '−' : '+'; sign.style.color = type === 'expense' ? 'var(--expense)' : 'var(--income)'; }

  const expBtn = host.querySelector('[data-el="expBtn"]'), incBtn = host.querySelector('[data-el="incBtn"]');
  if (expBtn && incBtn) { expBtn.classList.toggle('active', type === 'expense'); incBtn.classList.toggle('active', type === 'income'); }

  const recRow = host.querySelector('[data-el="recRow"]');
  if (recRow) { recRow.classList.toggle('hidden', !recurring); if (recurring) recRow.querySelector('[data-el="recSummary"]').textContent = recurSummary(); }
  const recBtn = host.querySelector('[data-el="recBtn"]');
  if (recBtn) recBtn.style.color = recurring ? 'var(--accent)' : 'var(--muted)';

  // 位置（銀行/現金）只有收入需要使用者選；支出完全不顯示，由後端自動判斷
  const locationWrap = host.querySelector('[data-el="locationWrap"]');
  if (locationWrap) locationWrap.classList.toggle('hidden', type !== 'income');

  // 拆分（受限資金）只有收入才有意義，且預設收合
  const splitWrap = host.querySelector('[data-el="splitWrap"]');
  if (splitWrap) splitWrap.classList.toggle('hidden', type !== 'income');

  highlightCat();
  highlightWallet();
  highlightLocation();
}

function openCategorySheet() {
  const ov = document.createElement('div');
  ov.className = 'overlay';
  const groups = CATEGORY_TREE[type];
  ov.innerHTML = `
    <div class="sheet">
      <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:var(--space-emphasis)">
        <span style="font-weight:600;font-size:var(--text-lg);color:var(--text)">選擇分類</span>
        <button class="icon-btn" data-close="1"><i class="ti ti-x"></i></button>
      </div>
      ${groups.map((g) => `
        <div style="margin-bottom:var(--space-emphasis)">
          <div style="font-size:13px;color:var(--text3);font-weight:600;margin-bottom:var(--space-xs)"><i class="ti ${g.icon}" style="color:${g.color};margin-right:5px"></i>${g.group}</div>
          <div style="display:grid;grid-template-columns:repeat(4,1fr);gap:var(--space-xs)">
            ${g.items.map((leaf) => `<button class="chip" data-leaf="${escapeHtml(leaf)}"><i class="ti ${g.icon}" style="color:${g.color}"></i><span>${escapeHtml(leaf)}</span></button>`).join('')}
          </div>
        </div>`).join('')}
    </div>`;
  ov.addEventListener('click', (e) => {
    if (e.target === ov || e.target.closest('[data-close]')) { ov.remove(); return; }
    const b = e.target.closest('[data-leaf]');
    if (b) { category = b.dataset.leaf; refresh(); ov.remove(); }
  });
  document.body.appendChild(ov);
}

function openRecurSheet() {
  const ov = document.createElement('div');
  ov.className = 'overlay';
  const unitChip = (u) => `<button data-unit="${u}" style="flex:1;border:none;border-radius:9px;padding:var(--space-xs) 0;cursor:pointer;font-size:13px;background:${recur.unit === u ? 'var(--surface)' : 'transparent'};color:${recur.unit === u ? 'var(--text)' : 'var(--muted)'};font-weight:${recur.unit === u ? 600 : 400}">${UNIT_LABEL[u].replace('個月', '月')}</button>`;
  const endChip = (v, label) => `<button data-end="${v}" style="flex:1;border:none;border-radius:9px;padding:9px 0;cursor:pointer;font-size:13px;background:${recur.end === v ? 'var(--surface)' : 'transparent'};color:${recur.end === v ? 'var(--text)' : 'var(--muted)'};font-weight:${recur.end === v ? 600 : 400}">${label}</button>`;
  ov.innerHTML = `
    <div class="sheet">
      <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:10px">
        <span style="font-weight:600;font-size:17px;color:var(--text)">定期排程</span>
        <button class="icon-btn" data-close="1"><i class="ti ti-x"></i></button>
      </div>
      <div style="display:flex;align-items:center;gap:7px;background:var(--accent-soft);border-radius:11px;padding:11px 13px;margin:var(--space-2xs) 0 18px"><i class="ti ti-calendar-repeat" style="color:var(--accent)"></i><span data-el="sum" style="font-weight:600;font-size:var(--text-emphasis);color:var(--accent-soft-text)">${recurSummary()}</span></div>
      <div style="font-size:13px;color:var(--muted2);margin-bottom:9px">重複頻率</div>
      <div style="display:flex;align-items:center;gap:10px;margin-bottom:18px">
        <span style="font-size:15px;color:var(--text3)">每</span>
        <div class="stepper"><button data-step="-1"><i class="ti ti-minus"></i></button><span class="val" data-el="every">${recur.every}</span><button data-step="1"><i class="ti ti-plus"></i></button></div>
        <div class="segment" style="flex:1" data-el="units">${['day', 'week', 'month', 'year'].map(unitChip).join('')}</div>
      </div>
      <div style="font-size:13px;color:var(--muted2);margin-bottom:9px">結束</div>
      <div class="segment" data-el="ends" style="margin-bottom:var(--space-xl)">${endChip('never', '永不')}${endChip('date', '指定日期')}${endChip('count', '重複次數')}</div>
      <button class="btn-primary" data-done="1" style="width:100%">完成</button>
    </div>`;
  const sync = () => { ov.querySelector('[data-el="sum"]').textContent = recurSummary(); ov.querySelector('[data-el="every"]').textContent = recur.every; };
  ov.addEventListener('click', (e) => {
    if (e.target === ov || e.target.closest('[data-close]') || e.target.closest('[data-done]')) { ov.remove(); refresh(); return; }
    const step = e.target.closest('[data-step]');
    if (step) { recur.every = Math.max(1, recur.every + Number(step.dataset.step)); sync(); }
    const u = e.target.closest('[data-unit]');
    if (u) { recur.unit = u.dataset.unit; ov.querySelector('[data-el="units"]').innerHTML = ['day', 'week', 'month', 'year'].map(unitChip).join(''); sync(); }
    const en = e.target.closest('[data-end]');
    if (en) { recur.end = en.dataset.end; ov.querySelector('[data-el="ends"]').innerHTML = endChip('never', '永不') + endChip('date', '指定日期') + endChip('count', '重複次數'); }
  });
  document.body.appendChild(ov);
}

/**
 * 離線樂觀寫入：一般收入/支出離線時不送後端，先入 outbox 並在 UI 立即呈現，回連後同步。
 * clientId：線上送出失敗才轉來的，要沿用同一個——請求可能其實已到後端、只是回應遺失，
 * 同步時帶相同 client_id 才會被後端去重，不會多一筆。
 */
async function offlineSave(payload, amount, clientId = genClientId()) {
  const queued = { ...payload, client_id: clientId };
  // 離線支出可能現金不足；使用者既已決定要記這筆，帶 confirm_withdrawal 讓同步時自動提領補齊
  if (payload.type === 'expense') queued.confirm_withdrawal = true;
  const optimistic = { _id: clientId, ...payload, amount, created_at: new Date().toISOString() };
  const ok = await enqueueOutbox({
    clientId,
    kind: 'create-record',
    endpoint: '/admin/api/accounting/records',
    method: 'POST',
    payload: queued,
    record: optimistic,
    status: 'pending',
    error: null,
    createdAt: Date.now(),
  });
  if (!ok) { showToast('離線儲存失敗（瀏覽器儲存不可用）', 'error'); return; }
  showToast('已離線記錄，連線後自動同步', 'success');
  rememberCategory();
  rememberWallet();
  emit('records:changed');
  // 連續記帳：清空金額與備註，保留類型/分類/帳戶/位置
  clearCalc();
  note = '';
  const noteInput = host.querySelector('[data-el="note"]');
  if (noteInput) noteInput.value = '';
  resetSplit();
  if (mode === 'desktop') close();
}

/** 已選照片實際上傳到剛建立的記錄；失敗不擋記錄已存的成功結果，另外 toast 提醒。 */
async function uploadPendingPhotosIfAny(recordId) {
  if (!pendingPhotos.length) return;
  if (!recordId) {
    showToast('此筆記錄無法附加照片（全額轉為受限資金），之後可從明細另外補上', 'warning');
    return;
  }
  try {
    await uploadPhotos(recordId, pendingPhotos.map((p) => p.file), pendingPhotos.map((p) => exifForUpload(p.exif)));
  } catch (e) {
    showToast('記錄已新增，但照片上傳失敗：' + e.message, 'error');
  }
}

/** 存檔成功後的共用收尾：上傳照片、定期排程、提示、清空計算機與備註、電腦版關閉 */
async function finishSave(amount, hadSplit = false, recordId = null) {
  await uploadPendingPhotosIfAny(recordId);
  if (recurring) {
    const day = Number(date.slice(8, 10)) || 1;
    await apiJson('/admin/api/recurring', {
      method: 'POST',
      // 支出一律扣銀行：手動支出的「現金」不足時會先請使用者確認提領，定期套用沒有這一步，沿用會讓現金默默變負
      body: JSON.stringify({ name: note || category, amount, type, category, day_of_month: day, description: `${recurSummary()}${note ? '・' + note : ''}`, wallet_id: walletId, location: type === 'income' ? location : 'bank' }),
    }).catch(() => {});
  }
  showToast(hadSplit ? '已記一筆（含受限資金）' : '已記一筆', 'success');
  rememberCategory();
  rememberWallet();
  emit('records:changed');
  // 連續記帳：清空金額與備註，保留類型/分類/帳戶/位置
  clearCalc();
  note = '';
  const noteInput = host.querySelector('[data-el="note"]');
  if (noteInput) noteInput.value = '';
  resetSplit();
  resetPhotos();
  // 電腦版存完關閉（回到清單）；手機版留著連續記帳
  if (mode === 'desktop') close();
}

async function save() {
  const amount = evaluate();
  const restrictedAmount = parseFloat(restrictedAmountStr);
  const hasSplit = type === 'income' && splitOpen && restrictedAmount > 0;

  if (!hasSplit && (!amount || amount <= 0)) { showToast(amount < 0 ? '金額不可為負數' : '請輸入金額', 'warning'); return; }
  if (!category) { showToast('請選擇分類', 'warning'); return; }
  if (type === 'income' && !location) { showToast('請選擇位置', 'warning'); return; }

  const payload = { type, amount: amount || 0, category, date, description: note, expense_type: null, wallet_id: walletId, ...timeStamp(date, photoTakenAt() || new Date()) };
  if (type === 'income') payload.location = location;
  if (hasSplit) {
    payload.restricted_amount = restrictedAmount;
    payload.restricted_description = restrictedNote;
  }

  // 地點：照片有座標就用照片的；否則（設定有開時）按儲存當下定位一次，不擋儲存
  const exifGeo = photoGeo();
  const geoPromise = exifGeo ? null : captureGeo();
  const quick = exifGeo || await quickGeo(geoPromise);
  if (quick) payload.geo = quick;
  const lateGeo = quick === undefined ? geoPromise : null;

  // 離線：只支援一般收入/支出；拆分（受限資金）、定期、照片（需連線上傳）都需連線
  if (!isOnline()) {
    if (hasSplit || recurring) {
      showToast('拆分與定期記帳需連線，請恢復連線後再記', 'warning');
      return;
    }
    if (pendingPhotos.length) {
      showToast('照片需連線才能上傳，請移除照片或恢復連線後再記', 'warning');
      return;
    }
    return offlineSave(payload, amount || 0);
  }

  // 瀏覽器說有網路，不代表連得到伺服器（Tailscale 沒開、伺服器關機；Android WebView 的 navigator.onLine
  // 也可能一直是 true）。可離線記的這種，線上送出就先帶 client_id，送不出去時改存 outbox、沿用同一個 id。
  const canQueue = !hasSplit && !recurring && !pendingPhotos.length;
  const clientId = canQueue ? genClientId() : null;
  const sent = clientId ? { ...payload, client_id: clientId } : payload;
  const queueIfUnreachable = (err) => (err && err.offline && canQueue ? offlineSave(payload, amount || 0, clientId) : null);

  try {
    const data = await apiJson('/admin/api/accounting/records', { method: 'POST', body: JSON.stringify(sent) });
    patchGeoLater(lateGeo, data.id);
    await finishSave(amount || 0, hasSplit, data.id);
  } catch (e) {
    // 支出現金不足：後端回 409 附帶提領試算，跳確認框，確認後帶 confirm_withdrawal 重送
    if (e.status === 409 && e.body && e.body.error === 'cash_insufficient') {
      const ok = await showConfirm(e.body.message, { confirmText: '確認提領', danger: false });
      if (!ok) return;
      try {
        const data2 = await apiJson('/admin/api/accounting/records', {
          method: 'POST',
          body: JSON.stringify({ ...sent, confirm_withdrawal: true }),
        });
        patchGeoLater(lateGeo, data2.id);
        await finishSave(amount, hasSplit, data2.id);
      } catch (e2) {
        // 離線記的支出同步時本來就自動帶 confirm_withdrawal，使用者也剛確認過提領
        if (await queueIfUnreachable(e2) !== null) return;
        showToast(e2.message, 'error');
      }
      return;
    }
    if (await queueIfUnreachable(e) !== null) return;
    showToast(e.message, 'error');
  }
}

function close() {
  pendingPhotos.forEach((p) => URL.revokeObjectURL(p.url));
  pendingPhotos = [];
  if (host) { host.remove(); host = null; }
  window.dispatchEvent(new CustomEvent('add:closed'));
}

/** 記一筆是否開著——供 main.js 在新版接管時延後重整，避免清掉填到一半的內容與已拍的照片 */
export function isAddOpen() {
  return host !== null;
}

/** el 是否就是「記一筆」的容器（電腦外殼的容器也是 .overlay，供 back.js 分辨） */
export function isAddHost(el) {
  return el === host;
}

function hasUnsavedInput() {
  return buf !== '' || acc !== null || note.trim() !== '' || pendingPhotos.length > 0 || restrictedAmountStr !== '';
}

/** 返回鍵關閉「記一筆」：手勢返回很容易誤觸，已經填了內容就先問 */
export async function requestCloseAdd() {
  if (hasUnsavedInput() && !(await showConfirm('這筆還沒儲存，確定放棄？', { confirmText: '放棄' }))) return;
  if (isAddOpen()) close(); // 詢問期間可能剛好存檔完成、已經關掉
}

/** 靜默關閉（不觸發刷新）——供切換手機/電腦外殼時清掉舊的記帳覆蓋層 */
export function closeAdd() {
  if (host) { host.remove(); host = null; }
}

function invoiceCallback(res) {
  type = 'expense'; clearCalc(); buf = String(res.total || '');
  category = res.category || '其他支出'; note = res.note || res.seller || '';
  const ni = host.querySelector('[data-el="note"]'); if (ni) ni.value = note;
  // 發票日期只是「可編輯的預設值」——帶入後使用者仍可自由改（補記過去發票等）
  if (res.date && /^\d{4}-\d{2}-\d{2}$/.test(res.date)) {
    date = res.date;
    const de = host.querySelector('[data-el="date"]');
    if (de) de.value = res.date;
  }
  renderCatArea();
  refresh();
}

/** 共用點擊委派（兩種外殼皆用同一組 data-el） */
function onHostClick(e) {
  const t = e.target;
  if (t.closest('[data-el="cancel"]')) return close();
  if (t.closest('[data-el="invoice"]')) return openInvoiceScan(invoiceCallback);
  if (t.closest('[data-el="expBtn"]')) { type = 'expense'; category = recallCategory(type); location = null; resetSplit(); renderCatArea(); refresh(); return; }
  if (t.closest('[data-el="incBtn"]')) { type = 'income'; category = recallCategory(type); location = null; resetSplit(); renderCatArea(); refresh(); return; }
  if (t.closest('[data-el="splitToggle"]')) return toggleSplit();
  if (t.closest('[data-el="recBtn"]')) { recurring = !recurring; refresh(); if (recurring) openRecurSheet(); return; }
  if (t.closest('[data-el="recRow"]')) return openRecurSheet();
  if (t.closest('[data-el="calcToggle"]')) { host.querySelector('[data-el="keypadPanel"]').classList.toggle('hidden'); return; }
  const leaf = t.closest('[data-leaf]'); if (leaf) { category = leaf.dataset.leaf; highlightCat(); return; }
  if (t.closest('[data-more]')) return openCategorySheet();
  const wb = t.closest('[data-wallet]'); if (wb) { walletId = wb.dataset.wallet || null; highlightWallet(); return; }
  const lb = t.closest('[data-location]'); if (lb) { location = lb.dataset.location; highlightLocation(); return; }
  const pr = t.closest('[data-photo-remove]'); if (pr) return removePhotoAt(Number(pr.dataset.photoRemove));
  const pv = t.closest('[data-photo-view]'); if (pv) { const p = pendingPhotos[Number(pv.dataset.photoView)]; if (p) openPhotoLightbox(p.url); return; }
  const dg = t.closest('[data-digit]'); if (dg) return pressDigit(dg.dataset.digit);
  const opb = t.closest('[data-op]'); if (opb) return pressOp(opb.dataset.op);
  if (t.closest('[data-back]')) return backspace();
  if (t.closest('[data-clear]')) return clearCalc();
  if (t.closest('[data-eq]')) return pressEq();
  if (t.closest('[data-save]')) return save();
}

/* ================= 手機外殼 ================= */
function buildMobile() {
  host = document.createElement('div');
  host.className = 'add-screen';
  host.innerHTML = `
    <div style="height:44px;display:flex;align-items:center;justify-content:space-between;padding:0 var(--space-lg);flex-shrink:0">
      <button data-el="cancel" style="border:none;background:none;color:var(--muted);font-size:15px;cursor:pointer;padding:var(--space-2xs) var(--space-xs)">取消</button>
      <span style="font-weight:600;font-size:var(--text-lg);color:var(--text)">記一筆</span>
      <label style="display:flex;align-items:center;gap:var(--space-3xs);color:var(--accent);font-size:var(--text-emphasis);cursor:pointer">
        <i class="ti ti-calendar-event"></i>
        <input data-el="date" type="date" value="${date}" style="border:none;background:none;color:var(--accent);font-family:inherit;cursor:pointer">
      </label>
    </div>
    <div style="padding:var(--space-2xs) var(--space-xl) 0;flex-shrink:0">
      <div class="segment"><button data-el="expBtn" class="active">支出</button><button data-el="incBtn">收入</button></div>
    </div>
    <div class="noscroll" style="flex:1;overflow-y:auto;min-height:0">
      ${INVOICE_ENTRY_ENABLED ? `<div style="padding:var(--space-base) var(--space-xl) 0">
        <button data-el="invoice" style="width:100%;display:flex;align-items:center;gap:11px;background:var(--accent-soft);border:1px solid var(--accent-soft-border);border-radius:13px;padding:var(--space-base) var(--space-emphasis);cursor:pointer;text-align:left">
          <i class="ti ti-qrcode" style="font-size:21px;color:var(--accent)"></i>
          <div style="flex:1"><div style="font-weight:600;font-size:var(--text-emphasis);color:var(--accent-soft-text)">掃描電子發票</div><div style="font-size:var(--text-base);color:var(--muted)">對準 QR 碼自動帶入金額與明細</div></div>
          <i class="ti ti-chevron-right" style="color:var(--accent)"></i>
        </button>
      </div>` : ''}
      <div style="margin:var(--space-lg) var(--space-xl) 0;background:var(--fill);border:2px solid var(--border);border-radius:18px;padding:18px 0 var(--space-lg);text-align:center">
        <div style="display:flex;align-items:flex-end;justify-content:center;gap:7px">
          <span data-el="sign" style="font-size:30px;font-weight:600;color:var(--expense);align-self:center">−</span>
          <span style="font-size:13px;color:var(--muted2);align-self:flex-start;margin-top:11px">NT$</span>
          <span data-el="amount" class="mono" style="font-weight:500;font-size:44px;color:var(--text);letter-spacing:-1.5px;line-height:1">0</span>
        </div>
      </div>
      <div style="padding:var(--space-lg) 18px var(--space-2xs)">
        <div data-el="catArea" style="display:grid;grid-template-columns:repeat(3,1fr);gap:9px"></div>
      </div>
      <div style="padding:var(--space-2xs) 18px 0">
        <div style="font-size:var(--text-base);color:var(--muted2);margin-bottom:var(--space-xs)">錢包</div>
        <div data-el="walletArea" style="display:flex;flex-wrap:wrap;gap:var(--space-xs)"></div>
      </div>
      <div style="padding:10px 18px 0">
        <div style="font-size:var(--text-base);color:var(--muted2);margin-bottom:var(--space-xs)">照片</div>
        <div data-el="photoArea" style="display:flex;flex-wrap:wrap;gap:var(--space-xs)"></div>
      </div>
      <div data-el="locationWrap" class="hidden" style="padding:10px 18px 0">
        <div style="font-size:var(--text-base);color:var(--muted2);margin-bottom:var(--space-xs)">位置</div>
        <div data-el="locationArea" style="display:flex;flex-wrap:wrap;gap:var(--space-xs)"></div>
      </div>
      <div data-el="splitWrap" class="hidden" style="padding:10px 18px 0">
        <button data-el="splitToggle" type="button" style="border:none;background:none;color:var(--muted2);font-size:var(--text-base);cursor:pointer;display:flex;align-items:center;gap:var(--space-3xs);padding:2px 0">
          <i class="ti ti-chevron-right" data-el="splitChevron" style="transition:transform .15s"></i>這筆包含要轉交的錢？
        </button>
        <div data-el="splitFields" class="hidden" style="margin-top:10px;background:var(--fill);border-radius:var(--radius-md);padding:var(--space-base)">
          <div style="font-size:var(--text-base);color:var(--muted2);margin-bottom:var(--space-2xs)">受限金額（鎖住，不計入可用餘額）</div>
          <input data-el="restrictedAmount" type="number" min="0" step="0.01" class="field mono" style="margin-bottom:10px" placeholder="0">
          <div style="font-size:var(--text-base);color:var(--muted2);margin-bottom:var(--space-2xs)">用途</div>
          <input data-el="restrictedNote" class="field" placeholder="如：學費代收">
        </div>
      </div>
      <div style="margin:var(--space-2xs) 18px 0;display:flex;align-items:center;gap:10px">
        <div style="flex:1;display:flex;align-items:center;gap:9px;background:var(--fill);border-radius:var(--radius-md);padding:11px 13px">
          <i class="ti ti-pencil" style="color:var(--muted2)"></i>
          <input data-el="note" placeholder="加個備註…" style="border:none;background:none;outline:none;font-size:var(--text-emphasis);color:var(--text);width:100%">
        </div>
        <button data-el="recBtn" title="設為定期" style="display:flex;align-items:center;gap:5px;border:1px solid var(--border);background:var(--surface);border-radius:var(--radius-md);padding:11px 13px;cursor:pointer;color:var(--muted)"><i class="ti ti-repeat"></i><span style="font-weight:600;font-size:13px">定期</span></button>
      </div>
      <div data-el="recRow" class="hidden" style="margin:10px 18px 0;display:flex;align-items:center;gap:9px;background:var(--accent-soft);border:1px solid var(--accent-soft-border);border-radius:var(--radius-md);padding:11px 13px;cursor:pointer">
        <i class="ti ti-calendar-repeat" style="color:var(--accent)"></i>
        <span data-el="recSummary" style="flex:1;font-weight:600;font-size:13px;color:var(--accent-soft-text)"></span>
        <span style="font-size:13px;color:var(--accent)">編輯</span>
      </div>
    </div>
    <div style="background:var(--surface);border-top:1px solid var(--border);padding:var(--space-base) var(--space-emphasis) 18px;flex-shrink:0">
      <div class="keypad">${keypadHtml()}</div>
    </div>`;
  host.querySelector('[data-el="date"]').addEventListener('change', (e) => { date = e.target.value || todayStr(); });
  host.querySelector('[data-el="note"]').addEventListener('input', (e) => { note = e.target.value; });
  host.querySelector('[data-el="restrictedAmount"]').addEventListener('input', (e) => { restrictedAmountStr = e.target.value; });
  host.querySelector('[data-el="restrictedNote"]').addEventListener('input', (e) => { restrictedNote = e.target.value; });
  host.addEventListener('click', onHostClick);
  document.body.appendChild(host);
}

/* ================= 電腦外殼（820px 兩欄彈窗） ================= */
function buildDesktop() {
  host = document.createElement('div');
  host.className = 'overlay center';
  host.style.zIndex = '70';
  host.innerHTML = `
    <div style="width:${INVOICE_ENTRY_ENABLED ? 820 : 520}px;max-width:94vw;max-height:90vh;background:var(--surface);border-radius:var(--radius-xl);display:flex;flex-direction:column;overflow:hidden;box-shadow:var(--shadow)">
      <div style="display:flex;align-items:center;justify-content:space-between;padding:var(--space-lg) var(--space-xl);border-bottom:1px solid var(--border);flex-shrink:0">
        <span style="font-weight:600;font-size:17px;color:var(--text)">記一筆</span>
        <button class="icon-btn" data-el="cancel"><i class="ti ti-x"></i></button>
      </div>
      <div style="display:grid;grid-template-columns:${INVOICE_ENTRY_ENABLED ? '1.35fr 1fr' : '1fr'};min-height:0;flex:1">
        <!-- 左欄 -->
        <div class="noscroll" style="overflow-y:auto;padding:var(--space-xl);${INVOICE_ENTRY_ENABLED ? 'border-right:1px solid var(--border)' : ''}">
          <div class="segment" style="margin-bottom:var(--space-lg)"><button data-el="expBtn" class="active">支出</button><button data-el="incBtn">收入</button></div>
          <div style="display:flex;align-items:center;gap:10px;background:var(--fill);border:2px solid var(--border);border-radius:14px;padding:var(--space-emphasis) var(--space-lg);margin-bottom:var(--space-xs)">
            <span data-el="sign" style="font-size:26px;font-weight:600;color:var(--expense)">−</span>
            <span style="font-size:13px;color:var(--muted2)">NT$</span>
            <input data-el="amountInput" type="number" min="0" step="0.01" placeholder="0" class="mono" style="flex:1;border:none;background:none;outline:none;font-size:32px;font-weight:500;color:var(--text);width:100%;letter-spacing:-1px">
            <button data-el="calcToggle" class="icon-btn" title="計算機"><i class="ti ti-calculator"></i></button>
          </div>
          <div data-el="keypadPanel" class="keypad hidden" style="margin-bottom:var(--space-lg)">${keypadHtml()}</div>
          <div style="font-size:13px;color:var(--muted2);margin:var(--space-base) 0 var(--space-xs)">分類</div>
          <div data-el="catArea"></div>
          <div style="font-size:13px;color:var(--muted2);margin:var(--space-base) 0 var(--space-xs)">錢包</div>
          <div data-el="walletArea" style="display:flex;flex-wrap:wrap;gap:var(--space-xs);margin-bottom:var(--space-2xs)"></div>
          <div style="font-size:13px;color:var(--muted2);margin:var(--space-base) 0 var(--space-xs)">照片</div>
          <div data-el="photoArea" style="display:flex;flex-wrap:wrap;gap:var(--space-xs);margin-bottom:var(--space-2xs)"></div>
          <div data-el="locationWrap" class="hidden">
            <div style="font-size:13px;color:var(--muted2);margin:var(--space-base) 0 var(--space-xs)">位置</div>
            <div data-el="locationArea" style="display:flex;flex-wrap:wrap;gap:var(--space-xs);margin-bottom:var(--space-2xs)"></div>
          </div>
          <div data-el="splitWrap" class="hidden" style="margin-top:var(--space-xs)">
            <button data-el="splitToggle" type="button" style="border:none;background:none;color:var(--muted2);font-size:var(--text-base);cursor:pointer;display:flex;align-items:center;gap:var(--space-3xs);padding:2px 0">
              <i class="ti ti-chevron-right" data-el="splitChevron" style="transition:transform .15s"></i>這筆包含要轉交的錢？
            </button>
            <div data-el="splitFields" class="hidden" style="margin-top:var(--space-xs);background:var(--fill);border-radius:var(--radius-md);padding:var(--space-base);display:flex;gap:10px">
              <div style="flex:1">
                <div style="font-size:var(--text-base);color:var(--muted2);margin-bottom:var(--space-2xs)">受限金額（鎖住）</div>
                <input data-el="restrictedAmount" type="number" min="0" step="0.01" class="field mono" placeholder="0">
              </div>
              <div style="flex:1">
                <div style="font-size:var(--text-base);color:var(--muted2);margin-bottom:var(--space-2xs)">用途</div>
                <input data-el="restrictedNote" class="field" placeholder="如：學費代收">
              </div>
            </div>
          </div>
          <div style="font-size:13px;color:var(--muted2);margin:var(--space-2xs) 0 var(--space-xs)">備註 / 日期</div>
          <div style="display:flex;gap:10px;margin-bottom:var(--space-emphasis)">
            <input data-el="note" class="field" placeholder="加個備註…" style="flex:1">
            <input data-el="date" type="date" class="field" style="width:160px" value="${date}">
          </div>
          <div style="display:flex;align-items:center;gap:10px">
            <button data-el="recBtn" title="設為定期" style="display:flex;align-items:center;gap:5px;border:1px solid var(--border);background:var(--surface);border-radius:var(--radius-md);padding:10px 13px;cursor:pointer;color:var(--muted)"><i class="ti ti-repeat"></i><span style="font-weight:600;font-size:13px">設為定期</span></button>
            <div data-el="recRow" class="hidden" style="flex:1;display:flex;align-items:center;gap:9px;background:var(--accent-soft);border:1px solid var(--accent-soft-border);border-radius:var(--radius-md);padding:10px 13px;cursor:pointer">
              <i class="ti ti-calendar-repeat" style="color:var(--accent)"></i>
              <span data-el="recSummary" style="flex:1;font-weight:600;font-size:13px;color:var(--accent-soft-text)"></span>
              <span style="font-size:13px;color:var(--accent)">編輯</span>
            </div>
          </div>
        </div>
        <!-- 右欄：發票入口 -->
        ${INVOICE_ENTRY_ENABLED ? `<div class="noscroll" style="overflow-y:auto;padding:var(--space-xl);background:var(--bg)">
          <div style="font-weight:600;font-size:var(--text-emphasis);color:var(--text);margin-bottom:var(--space-3xs)"><i class="ti ti-qrcode" style="color:var(--accent);margin-right:var(--space-2xs)"></i>電子發票</div>
          <div style="font-size:var(--text-base);color:var(--muted2);margin-bottom:var(--space-emphasis)">輸入號碼或上傳圖片查詢，自動帶入金額與明細</div>
          <input data-el="invNo" class="field" placeholder="發票號碼（如 AB-12345678）" style="margin-bottom:10px">
          <label style="display:flex;align-items:center;justify-content:center;gap:var(--space-xs);border:1px dashed var(--border-strong);border-radius:var(--radius-md);padding:var(--space-lg);cursor:pointer;color:var(--muted);margin-bottom:10px">
            <i class="ti ti-photo-up" style="font-size:var(--text-xl)"></i>上傳發票圖片
            <input type="file" accept="image/*" style="display:none" data-el="invFile">
          </label>
          <button data-el="invoice" class="btn-primary" style="width:100%"><i class="ti ti-search"></i> 查詢並帶入</button>
          <div style="font-size:var(--text-base);color:var(--faint);margin-top:var(--space-base);line-height:1.6">※ 品項明細示範用途；正式串接財政部電子發票平台 API 後可帶入實際明細。</div>
        </div>` : ''}
      </div>
      <div style="padding:var(--space-emphasis) var(--space-xl);border-top:1px solid var(--border);flex-shrink:0">
        <button data-el="save" data-save="1" class="btn-primary" style="width:100%">儲存</button>
      </div>
    </div>`;
  host.querySelector('[data-el="date"]').addEventListener('change', (e) => { date = e.target.value || todayStr(); });
  host.querySelector('[data-el="note"]').addEventListener('input', (e) => { note = e.target.value; });
  host.querySelector('[data-el="restrictedAmount"]').addEventListener('input', (e) => { restrictedAmountStr = e.target.value; });
  host.querySelector('[data-el="restrictedNote"]').addEventListener('input', (e) => { restrictedNote = e.target.value; });
  const amountInput = host.querySelector('[data-el="amountInput"]');
  amountInput.addEventListener('input', (e) => { buf = e.target.value; acc = null; op = null; });
  // 點遮罩外關閉
  host.addEventListener('click', (e) => { if (e.target === host) close(); });
  host.addEventListener('click', onHostClick);
  document.body.appendChild(host);
}

/** 開啟記一筆（依視窗寬度選外殼） */
export function openAdd(initialType = 'expense') {
  if (host) return;
  mode = window.innerWidth >= DESKTOP_BREAKPOINT ? 'desktop' : 'mobile';
  type = initialType; category = recallCategory(type); walletId = recallWallet(); location = null; date = todayStr(); note = ''; recurring = false;
  splitOpen = false; restrictedAmountStr = ''; restrictedNote = '';
  acc = null; op = null; buf = '';
  pendingPhotos.forEach((p) => URL.revokeObjectURL(p.url));
  pendingPhotos = [];
  if (mode === 'desktop') buildDesktop(); else buildMobile();
  renderCatArea();
  renderWalletArea();
  renderLocationArea();
  renderPhotoArea();
  refresh();
  // 錢包清單快取可能尚未載入過（例如尚未開過設定頁的錢包管理）；抓回後重繪一次 chips
  // 預選的錢包若已被刪除／封存，退回「未分類」（清單載入後才驗證得了）
  fetchWallets().then(() => {
    if (walletId && !walletMeta(walletId)) walletId = null;
    renderWalletArea();
  }).catch(() => {});
  // 電腦版有實體鍵盤，開啟即聚焦金額欄；手機版用自製鍵盤，聚焦會誤跳系統鍵盤所以不做
  if (mode === 'desktop') host.querySelector('[data-el="amountInput"]').focus();
}
