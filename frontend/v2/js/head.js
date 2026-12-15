// head.js — 在 <head> 同步載入的一般 script（不是 module），比 CSS 變數與 main.js 都早跑。
// 原本寫在 index.html 的行內 <script> 與 onload=；搬到檔案後 CSP 的 script-src 才能拿掉 'unsafe-inline'。
(function () {
  // 在 CSS 變數生效前先套好主題，避免暗色使用者先閃一下亮色底（theme.js 稍後會再套一次，結果相同）
  try {
    var pref = localStorage.getItem('v2-theme') || 'system';
    var dark = pref === 'dark' || (pref === 'system' && matchMedia('(prefers-color-scheme: dark)').matches);
    document.documentElement.setAttribute('data-theme', dark ? 'dark' : 'light');
  } catch (e) { /* localStorage 不可用：維持預設亮色 */ }

  // 記下啟動動畫圖片載入完成的時間（main.js 的 hideSplash 從這刻起算動畫長度）。
  // load 事件不會冒泡，要用捕獲階段；這裡比 <img> 更早註冊，不會漏接。
  document.addEventListener('load', function (e) {
    var t = e.target;
    if (t && t.tagName === 'IMG' && t.closest && t.closest('#splash')) window.__splashT = performance.now();
  }, true);

  // 保險：萬一 main.js 載入失敗，12 秒後自動拿掉啟動畫面，不要永遠蓋住錯誤
  setTimeout(function () { var s = document.getElementById('splash'); if (s) s.remove(); }, 12000);
})();
