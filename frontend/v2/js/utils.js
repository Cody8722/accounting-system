/**
 * utils.js — 通用工具（v2）。由 js-refactored/utils.js 移植，icon 改用 Tabler。
 */

/**
 * 跳脫 HTML 特殊字元。同時用在元素內容與屬性值（如 value="${escapeHtml(x)}"），
 * 所以必須連引號一起跳脫——舊版只靠 textContent→innerHTML，不會跳脫 " 和 '，
 * 放進屬性時使用者資料可以用引號跳出屬性、注入事件處理器。
 */
const HTML_ESCAPES = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
export function escapeHtml(text) {
  if (text === null || text === undefined) return '';
  return String(text).replace(/[&<>"']/g, (c) => HTML_ESCAPES[c]);
}

/** 千分位金額字串（無小數，四捨五入） */
export function fmtMoney(v) {
  const n = Math.round(Number(v) || 0);
  return n.toLocaleString('en-US');
}

/** YYYY-MM-DD（本地今天） */
export function todayStr() {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
}

/**
 * 記帳時間戳：以「所選日期 + 現在的時分秒」（裝置本地時間）組成 occurred_at（UTC ISO）與
 * tz_offset_min（東為正）。補記過去日期時時刻仍用現在，確保本地日期與 date 一致。
 * 日期格式不對時回 {}（後端視為沒帶，記錄維持只有 date）。
 */
export function timeStamp(dateStr, now = new Date()) {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(dateStr || '');
  if (!m) return {};
  const at = new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]), now.getHours(), now.getMinutes(), now.getSeconds());
  if (Number.isNaN(at.getTime())) return {};
  return { occurred_at: at.toISOString(), tz_offset_min: -at.getTimezoneOffset() };
}

/** 當月字串 YYYY-MM */
export function monthStr(date = new Date()) {
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}`;
}

const TOAST_ICON = { success: 'ti-circle-check', warning: 'ti-alert-triangle', error: 'ti-circle-x', info: 'ti-info-circle' };
const TOAST_BG = { success: '#3f8f66', warning: '#c98a2e', error: '#b15c58', info: '#1f6feb' };

export function showToast(message, type = 'info', duration = 3200) {
  const el = document.createElement('div');
  el.style.cssText = [
    'position:fixed', 'top:calc(20px + env(safe-area-inset-top))', 'right:16px',
    'max-width:320px', 'padding:var(--space-base) var(--space-lg)', 'border-radius:var(--radius-md)', 'color:#fff',
    'font-size:var(--text-emphasis)', 'font-weight:500', 'z-index:99999',
    'box-shadow:0 6px 20px rgba(0,0,0,.22)', 'display:flex', 'align-items:center', 'gap:9px',
    `background:${TOAST_BG[type] || TOAST_BG.info}`, 'transition:opacity .3s ease',
  ].join(';');
  el.innerHTML = `<i class="ti ${TOAST_ICON[type] || TOAST_ICON.info}" style="font-size:18px"></i><span></span>`;
  el.querySelector('span').textContent = message;
  document.body.appendChild(el);
  setTimeout(() => { el.style.opacity = '0'; setTimeout(() => el.remove(), 320); }, duration);
}

/** 非阻塞確認框，回傳 Promise<boolean> */
export function showConfirm(message, { confirmText = '確定', cancelText = '取消', danger = true } = {}) {
  return new Promise((resolve) => {
    const overlay = document.createElement('div');
    overlay.className = 'overlay center';
    overlay.style.zIndex = '99998';
    const accent = danger ? 'var(--expense)' : 'var(--accent)';
    overlay.innerHTML = `
      <div class="sheet dialog" style="padding:var(--space-2xl) var(--space-xl)">
        <p style="text-align:center;font-size:var(--text-lg);color:var(--text);margin-bottom:var(--space-xl);line-height:1.5"></p>
        <div style="display:flex;gap:var(--space-base)">
          <button data-act="cancel" style="flex:1;padding:13px;border:1px solid var(--border);border-radius:var(--radius-md);background:var(--surface);font-size:15px;color:var(--text3);cursor:pointer"></button>
          <button data-act="ok" style="flex:1;padding:13px;border:none;border-radius:var(--radius-md);background:${accent};color:#fff;font-size:15px;font-weight:600;cursor:pointer"></button>
        </div>
      </div>`;
    overlay.querySelector('p').textContent = message;
    overlay.querySelector('[data-act="cancel"]').textContent = cancelText;
    overlay.querySelector('[data-act="ok"]').textContent = confirmText;
    const close = (r) => { overlay.remove(); resolve(r); };
    overlay.querySelector('[data-act="ok"]').onclick = () => close(true);
    overlay.querySelector('[data-act="cancel"]').onclick = () => close(false);
    overlay.onclick = (e) => { if (e.target === overlay) close(false); };
    document.body.appendChild(overlay);
  });
}

export function debounce(fn, delay = 300) {
  let t;
  return function (...args) { clearTimeout(t); t = setTimeout(() => fn.apply(this, args), delay); };
}

/** 建立 DOM 節點的極簡工具 */
export function el(tag, props = {}, children = []) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k === 'class') node.className = v;
    else if (k === 'style') node.style.cssText = v;
    else if (k.startsWith('on') && typeof v === 'function') node.addEventListener(k.slice(2).toLowerCase(), v);
    else if (k === 'text') node.textContent = v;
    else if (k === 'html') node.innerHTML = v;
    else if (v !== null && v !== undefined) node.setAttribute(k, v);
  }
  for (const c of [].concat(children)) {
    if (c == null) continue;
    node.appendChild(typeof c === 'string' ? document.createTextNode(c) : c);
  }
  return node;
}
