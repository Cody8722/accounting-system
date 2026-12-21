/**
 * migration.js — 遷移代碼的共用畫面（docs/ROADMAP_v2.md 階段 2.5b）。
 * - fillCodeBox：代碼方塊（代碼＋說明＋複製）；刪除帳號後顯示在登入畫面（不擋登入）
 * - showMigrationCode：重新產生後用對話框顯示，按「我已記下」才關
 * - chooseTrashAction：登入時發現帳號在垃圾桶，選「還原帳號」或「產生遷移代碼」
 * - requestMigrationCode：用 Email＋密碼重新產生（舊的立即失效）
 * 代碼只顯示一次（後端只存雜湊）。兌換（搬進目前帳號）在「我的 → 帳戶管理」，見 settings.js。
 */

import { apiCall } from './api.js';

const BTN = 'flex:1;padding:13px;border-radius:var(--radius-md);font-size:15px;cursor:pointer';
const BTN_PRIMARY = `${BTN};border:none;background:var(--accent);color:#fff;font-weight:600`;
const BTN_PLAIN = `${BTN};border:1px solid var(--border);background:var(--surface);color:var(--text3)`;

/** 把代碼方塊畫進 el（覆蓋 el 內容）。 */
export function fillCodeBox(el, code, purgeAt) {
  const until = purgeAt ? purgeAt.slice(0, 10) : '';
  el.innerHTML = `
    <div style="font-size:13px;color:var(--muted2);margin-bottom:var(--space-xs)">遷移代碼（只顯示這一次）</div>
    <div style="display:flex;gap:var(--space-xs);align-items:center;margin-bottom:var(--space-xs)">
      <div data-el="code" class="mono" style="flex:1;text-align:center;font-size:17px;letter-spacing:1px;color:var(--text);background:var(--fill);border-radius:12px;padding:var(--space-base);user-select:all;word-break:break-all"></div>
      <button type="button" data-act="copy" style="padding:var(--space-base);border:1px solid var(--border);border-radius:var(--radius-md);background:var(--surface);color:var(--text3);cursor:pointer;white-space:nowrap">複製</button>
    </div>
    <div style="font-size:12px;color:var(--muted2);line-height:1.6">
      要把資料搬到別的帳號：用那個帳號登入，到「我的 → 帳戶管理 → 用遷移代碼搬入資料」輸入這組代碼。只能用一次${until ? `，${until} 之前有效` : ''}；弄丟了可用原本的 Email 和密碼登入時重新產生。
    </div>`;
  el.querySelector('[data-el="code"]').textContent = code;
  const copyBtn = el.querySelector('[data-act="copy"]');
  copyBtn.addEventListener('click', async () => {
    try {
      await navigator.clipboard.writeText(code);
      copyBtn.textContent = '已複製';
    } catch {
      copyBtn.textContent = '請手動選取';
    }
  });
}

function dialog(html) {
  const overlay = document.createElement('div');
  overlay.className = 'overlay center';
  overlay.style.zIndex = '99998';
  overlay.innerHTML = `<div class="sheet dialog" style="padding:var(--space-2xl) var(--space-xl)">${html}</div>`;
  document.body.appendChild(overlay);
  return overlay;
}

/** 對話框顯示代碼，按「我已記下」後 resolve。不能點背景關掉：關了就再也看不到這組代碼。 */
export function showMigrationCode(code, { purgeAt } = {}) {
  return new Promise((resolve) => {
    const ov = dialog(`
      <div data-el="box" style="margin-bottom:var(--space-xl)"></div>
      <div style="display:flex"><button data-act="done" style="${BTN_PRIMARY}">我已記下</button></div>`);
    fillCodeBox(ov.querySelector('[data-el="box"]'), code, purgeAt);
    ov.querySelector('[data-act="done"]').onclick = () => { ov.remove(); resolve(); };
  });
}

/** 帳號在垃圾桶：回傳 'restore'、'code' 或 null（取消）。 */
export function chooseTrashAction(until) {
  return new Promise((resolve) => {
    const ov = dialog(`
      <p data-el="msg" style="text-align:center;font-size:var(--text-lg);color:var(--text);margin-bottom:var(--space-base);line-height:1.5"></p>
      <p style="text-align:center;font-size:13px;color:var(--muted2);margin-bottom:var(--space-xl);line-height:1.5">要搬到別的帳號，可以產生遷移代碼（之前的代碼會失效）。</p>
      <div style="display:flex;flex-direction:column;gap:var(--space-base)">
        <button data-act="ok" style="${BTN_PRIMARY}">還原帳號</button>
        <button data-act="code" style="${BTN_PLAIN}">產生遷移代碼</button>
        <button data-act="cancel" style="${BTN_PLAIN}">不用了</button>
      </div>`);
    ov.querySelector('[data-el="msg"]').textContent = `這個帳號已刪除${until ? `，將於 ${until} 永久清除` : ''}。`;
    const close = (r) => { ov.remove(); resolve(r); };
    ov.querySelector('[data-act="ok"]').onclick = () => close('restore');
    ov.querySelector('[data-act="code"]').onclick = () => close('code');
    ov.querySelector('[data-act="cancel"]').onclick = () => close(null);
    ov.onclick = (e) => { if (e.target === ov) close(null); };
  });
}

/** 用 Email＋密碼重新產生代碼：成功回傳 {migration_code, purge_at}。 */
export async function requestMigrationCode(email, password) {
  const res = await apiCall('/api/auth/migration-code', { method: 'POST', body: JSON.stringify({ email, password }) });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || '產生代碼失敗');
  return data;
}
