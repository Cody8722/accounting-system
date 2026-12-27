/**
 * back.js — Android App 的返回鍵。
 *
 * 殼（mobile/ 的 MainActivity.java）收到返回鍵時呼叫 window.__appBack()：
 *   true  ＝ 網頁處理掉了，App 留在原地
 *   false ＝ 沒有東西可關，由殼把 App 退到背景（不結束，回來還在原畫面）
 * 一般瀏覽器不會呼叫它。
 */

import { state } from './store.js';
import { showToast } from './utils.js';
import { isAddOpen, isAddHost, requestCloseAdd } from './add.js';
import { isLocked, tapUnlockBadge } from './lock.js';
import { setView } from './router.js';

/** 目前疊在最上面的視窗（z-index 相同時，後開的在上） */
function topOverlay() {
  const z = (el) => Number(getComputedStyle(el).zIndex) || 0;
  return [...document.querySelectorAll('.overlay')]
    .reduce((top, el) => (!top || z(el) >= z(top) ? el : top), null);
}

export function handleBack() {
  const overlay = topOverlay();
  // 電腦外殼的「記一筆」也是 .overlay，但它點背景不會關，走下面的 requestCloseAdd
  if (overlay && !isAddHost(overlay)) {
    // 等同點視窗外的背景：各視窗沿用自己的關閉流程（收尾、未儲存先問、不能關的就不關）
    overlay.click();
    return true;
  }
  if (isAddOpen()) { requestCloseAdd(); return true; }

  const desktop = !!document.querySelector('.sidebar');
  if (!desktop && !document.querySelector('.tabbar')) return false; // 登入畫面
  if (isLocked()) {
    tapUnlockBadge();
    if (isLocked()) showToast('再按一次返回解除鎖定', 'info', 1500);
    return true;
  }
  const home = desktop ? 'dashboard' : 'ledger';
  if (state.view !== home) { setView(home); return true; }
  return false;
}

export function initBackButton() {
  window.__appBack = handleBack;
}
