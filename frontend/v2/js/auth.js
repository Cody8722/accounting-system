/**
 * auth.js — 登入 / 註冊 / 驗證 / 登出 / 改密碼（v2 精簡版，自帶 DOM）。
 * 端點契約與現行後端一致：
 *   POST /api/auth/login {email,password} -> {token,user}（user.requires_password_change 為 true 時擋強制改密碼）
 *   GET  /api/auth/registration-config → {mode: 'open'|'invite'|'closed'}
 *   POST /api/auth/register {name,email,password[,invite_code]}
 *   GET  /api/auth/verify -> {user}（同樣帶 requires_password_change，涵蓋既有 session 期間才被標記的情況）
 *   POST /api/auth/logout
 *   POST /api/user/change-password {old_password,new_password}（成功後後端會清除 requires_password_change）
 */

import { apiCall, apiJson, setAuthToken, setUserData, removeAuthToken, getAuthToken, getUserData, resetAuthGuard } from './api.js';
import { showToast } from './utils.js';
import { fillCodeBox, showMigrationCode, chooseTrashAction, requestMigrationCode } from './migration.js';
import { isOnline, clearOfflineData } from './offline.js';
import { tokenLocallyValid } from './jwt.js';

export { getUserData };

/**
 * 驗證登入狀態，回傳三態：
 *   'valid'           線上驗證通過（並刷新 userData）
 *   'invalid'         無 token，或線上驗證確定失效（401）→ 應跳登入
 *   'offline-trusted' 離線／連不上，但本地有未過期 token + userData → 信任進場（離線模式）
 * 離線只放行「進不進得去 App」；任何寫回後端仍需後端驗證 token，不降低後端安全性。
 */
export async function verifyToken() {
  const token = getAuthToken();
  if (!token) return 'invalid';

  // 離線：不打 API，直接依本地憑證（未過期 + 有 userData）判斷
  if (!isOnline()) {
    return tokenLocallyValid(token) && getUserData() ? 'offline-trusted' : 'invalid';
  }

  try {
    const res = await apiCall('/api/auth/verify', { cache: 'no-store' });
    if (res.ok) { const data = await res.json(); setUserData(data.user); return 'valid'; }
    return 'invalid'; // 線上但非 2xx（401 已由 apiCall 丟出並清憑證）
  } catch (err) {
    // apiCall 對 401 會丟「登入已過期」且清掉本地憑證 → 下方檢查會是 false → invalid。
    // 對網路錯誤（err.offline）→ 本地未過期就信任進場。
    if (err.offline && tokenLocallyValid(token) && getUserData()) return 'offline-trusted';
    return 'invalid';
  }
}

export async function logout() {
  try { await apiCall('/api/auth/logout', { method: 'POST' }); } catch { /* 忽略 */ }
  removeAuthToken();
  // outbox/cache 是全域 IndexedDB store、不依 user 分區——同一台裝置換帳號登入時，
  // 沒清掉的 outbox 會被下一位使用者登入後的 flushOutbox() 自動用他的 token 送出去，
  // cache 也可能被下一位使用者剛好相同的 data-version 簽章沿用，見 clearOfflineData()。
  await clearOfflineData();
  location.reload();
}

const NOTICE_KEY = 'authNotice';
const MIG_CODE_KEY = 'authMigrationCode';

/**
 * 自助刪除帳號：POST /api/user/delete-account {password, retention_days}
 * retention_days：7/30/90 進垃圾桶（保留期內可還原）、0 立即永久刪除。
 * 成功後後端已讓所有 token 失效 → 直接清本機憑證與離線資料，回到登入畫面（不呼叫 /logout，token 已作廢）。
 * 密碼錯誤後端回 400（不是 401），所以不會被當成登入過期而誤登出。
 */
export async function deleteAccount(password, retentionDays) {
  const res = await apiCall('/api/user/delete-account', {
    method: 'POST',
    body: JSON.stringify({ password, retention_days: retentionDays }),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || '刪除帳號失敗');
  try {
    sessionStorage.setItem(NOTICE_KEY, retentionDays === 0
      ? '帳號已永久刪除'
      : `帳號已刪除，${data.purge_at ? data.purge_at.slice(0, 10) : '保留期'} 前用原本的 Email 和密碼登入即可還原`);
    // 遷移代碼只顯示一次：帶過重新載入，登入畫面一讀到就從 sessionStorage 刪掉
    if (data.migration_code) {
      sessionStorage.setItem(MIG_CODE_KEY, JSON.stringify({ code: data.migration_code, purgeAt: data.purge_at }));
    }
  } catch { /* 無痕模式等：少一則提示而已（代碼之後可用 Email＋密碼重新產生） */ }
  removeAuthToken();
  await clearOfflineData();
  location.reload();
}

/** 還原垃圾桶中的帳號：成功回傳 {token,user}（與登入同格式）。 */
async function restoreAccount(email, password) {
  const res = await apiCall('/api/auth/restore-account', { method: 'POST', body: JSON.stringify({ email, password }) });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || '還原失敗');
  return data;
}

export async function changePassword(oldPassword, newPassword) {
  const data = await apiJson('/api/user/change-password', {
    method: 'POST',
    body: JSON.stringify({ old_password: oldPassword, new_password: newPassword }),
  });
  return data;
}

/**
 * 強制改密碼閘門：user.requires_password_change 為 true 時（登入當下或既有 session
 * 在 verify 時才發現被標記），擋在正常畫面之前，改完密碼才放行。無法略過，只留登出逃生門。
 */
export function renderForcedPasswordChange(container, onSuccess) {
  container.innerHTML = `
    <div class="auth-wrap">
      <div class="auth-card">
        <div style="width:52px;height:52px;border-radius:15px;background:var(--accent);color:#fff;display:flex;align-items:center;justify-content:center;margin:0 auto var(--space-emphasis)"><i class="ti ti-shield-lock" style="font-size:var(--text-3xl)"></i></div>
        <div class="auth-title">需要更新密碼</div>
        <div class="auth-sub">系統要求你在繼續使用前設定新密碼</div>
        <form data-el="form">
          <input class="auth-field" data-el="old" type="password" placeholder="目前密碼" autocomplete="current-password" required>
          <input class="auth-field" data-el="new1" type="password" placeholder="新密碼" autocomplete="new-password" required>
          <input class="auth-field" data-el="new2" type="password" placeholder="確認新密碼" autocomplete="new-password" required>
          <div class="err hidden" data-el="err"></div>
          <button class="btn-primary" data-el="submit" type="submit" style="width:100%;margin-top:var(--space-2xs)">更新密碼</button>
        </form>
        <div style="text-align:center;margin-top:var(--space-lg);font-size:13px;color:var(--muted2)">
          <button class="link" data-el="logout" type="button">登出</button>
        </div>
      </div>
    </div>`;

  const q = (s) => container.querySelector(`[data-el="${s}"]`);
  const form = q('form'), err = q('err'), submit = q('submit');

  q('logout').addEventListener('click', () => logout());

  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    err.classList.add('hidden');
    const oldPassword = q('old').value;
    const new1 = q('new1').value;
    const new2 = q('new2').value;
    if (new1 !== new2) {
      err.textContent = '兩次輸入的新密碼不一致';
      err.classList.remove('hidden');
      return;
    }
    submit.disabled = true;
    try {
      await changePassword(oldPassword, new1);
      const cached = getUserData();
      if (cached) setUserData({ ...cached, requires_password_change: false });
      showToast('密碼已更新', 'success');
      onSuccess();
    } catch (ex) {
      err.textContent = ex.message || '更新失敗';
      err.classList.remove('hidden');
    } finally {
      submit.disabled = false;
    }
  });
}

/**
 * 在 container 內渲染登入/註冊畫面；成功後呼叫 onSuccess(user)。
 */
export function renderAuth(container, onSuccess) {
  let mode = 'login'; // 'login' | 'register'
  let notice = null;  // 一次性提示（刪除帳號後）
  container.innerHTML = `
    <div class="auth-wrap">
      <div class="auth-card">
        <div style="width:52px;height:52px;border-radius:15px;background:var(--accent);color:#fff;display:flex;align-items:center;justify-content:center;margin:0 auto var(--space-emphasis)"><i class="ti ti-wallet" style="font-size:var(--text-3xl)"></i></div>
        <div class="auth-title" data-el="title">歡迎回來</div>
        <div class="auth-sub" data-el="sub">登入以繼續記帳</div>
        <div data-el="migCode" style="display:none;text-align:left;margin-bottom:var(--space-emphasis)"></div>
        <form data-el="form">
          <input class="auth-field" data-el="name" type="text" placeholder="顯示名稱" autocomplete="name" style="display:none">
          <input class="auth-field" data-el="email" type="email" placeholder="Email" autocomplete="email" required>
          <input class="auth-field" data-el="password" type="password" placeholder="密碼" autocomplete="current-password" required>
          <input class="auth-field" data-el="invite" type="text" placeholder="邀請碼" autocomplete="off" autocapitalize="off" spellcheck="false" style="display:none">
          <div class="err hidden" data-el="err"></div>
          <button class="btn-primary" data-el="submit" type="submit" style="width:100%;margin-top:var(--space-2xs)">登入</button>
        </form>
        <div data-el="switchRow" style="text-align:center;margin-top:var(--space-lg);font-size:13px;color:var(--muted2)">
          <span data-el="switchText">還沒有帳號？</span>
          <button class="link" data-el="switch" type="button">註冊</button>
        </div>
      </div>
    </div>`;

  const q = (s) => container.querySelector(`[data-el="${s}"]`);
  const form = q('form'), err = q('err'), submit = q('submit');

  // 註冊模式由後端決定：'open' 開放 / 'invite' 邀請制（多一欄邀請碼）/ 'closed' 關閉（隱藏註冊入口）。
  // 取不到時維持 'open'，實際是否放行仍以後端為準。
  let regMode = 'open';

  function setMode(m) {
    mode = m;
    const isReg = m === 'register';
    q('name').style.display = isReg ? '' : 'none';
    q('name').required = isReg;
    const needInvite = isReg && regMode === 'invite';
    q('invite').style.display = needInvite ? '' : 'none';
    q('invite').required = needInvite;
    q('title').textContent = isReg ? '建立帳號' : '歡迎回來';
    q('sub').textContent = isReg ? '開始你的記帳生活' : (notice || '登入以繼續記帳');
    submit.textContent = isReg ? '註冊' : '登入';
    q('switchText').textContent = isReg ? '已經有帳號？' : '還沒有帳號？';
    q('switch').textContent = isReg ? '登入' : '註冊';
    q('password').autocomplete = isReg ? 'new-password' : 'current-password';
    err.classList.add('hidden');
  }
  q('switch').addEventListener('click', () => setMode(mode === 'login' ? 'register' : 'login'));

  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    err.classList.add('hidden');
    submit.disabled = true;
    const email = q('email').value.trim();
    const password = q('password').value;
    const name = q('name').value.trim();
    try {
      if (mode === 'register') {
        const payload = { name, email, password };
        if (regMode === 'invite') payload.invite_code = q('invite').value.trim();
        const res = await apiCall('/api/auth/register', { method: 'POST', body: JSON.stringify(payload) });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) throw new Error(data.error || '註冊失敗');
        showToast('註冊成功，請登入', 'success');
        setMode('login');
        q('password').value = '';
        q('invite').value = '';
        return;
      }
      const res = await apiCall('/api/auth/login', { method: 'POST', body: JSON.stringify({ email, password }) });
      let data = await res.json().catch(() => ({}));
      if (res.status === 403 && data.code === 'account_in_trash') {
        // 自助刪除後的保留期：密碼已驗證過，問要不要還原
        const until = data.purge_at ? data.purge_at.slice(0, 10) : '';
        const action = await chooseTrashAction(until);
        if (action === 'code') {
          const issued = await requestMigrationCode(email, password);
          await showMigrationCode(issued.migration_code, { purgeAt: issued.purge_at });
          return;
        }
        if (action !== 'restore') return;
        data = await restoreAccount(email, password);
        showToast('帳號已還原', 'success');
      } else if (!res.ok) {
        throw new Error(data.error || '登入失敗');
      }
      setAuthToken(data.token);
      setUserData(data.user);
      resetAuthGuard();
      onSuccess(data.user);
    } catch (ex) {
      err.textContent = ex.message;
      err.classList.remove('hidden');
    } finally {
      submit.disabled = false;
    }
  });

  // 剛刪除帳號後重新載入：登入畫面副標改顯示一次性提示（保留期與還原方式）
  try {
    notice = sessionStorage.getItem(NOTICE_KEY);
    if (notice) sessionStorage.removeItem(NOTICE_KEY);
    const mig = JSON.parse(sessionStorage.getItem(MIG_CODE_KEY) || 'null');
    sessionStorage.removeItem(MIG_CODE_KEY);
    if (mig && mig.code) {
      fillCodeBox(q('migCode'), mig.code, mig.purgeAt);
      q('migCode').style.display = '';
    }
  } catch { /* 無痕模式等：略過 */ }
  setMode('login');

  // 非同步取得註冊模式後再調整畫面（登入畫面先顯示，不被這個請求卡住）
  apiCall('/api/auth/registration-config')
    .then((res) => (res.ok ? res.json() : null))
    .then((cfg) => {
      if (!cfg || !['open', 'invite', 'closed'].includes(cfg.mode)) return;
      regMode = cfg.mode;
      q('switchRow').style.display = regMode === 'closed' ? 'none' : '';
      setMode(mode);
    })
    .catch(() => {});
}
