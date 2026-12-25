/**
 * native.js — 套殼 APK（Capacitor，mobile/）專用的原生功能。
 *
 * 一般瀏覽器裡 window.Capacitor 不存在，全部走原本的網頁做法；只有在 APK 裡才改用原生外掛。
 * 外掛由殼注入在 window.Capacitor.Plugins，網頁這邊不 import 任何套件。
 */

/** 是否在 APK 殼裡執行 */
export function isNativeApp() {
  return !!window.Capacitor?.isNativePlatform?.();
}

function plugin(name) {
  return window.Capacitor?.Plugins?.[name];
}

/** 「在家直連」外掛；瀏覽器裡或舊版 APK 沒有這個外掛時回傳 null */
export function homeNetwork() {
  return (isNativeApp() && plugin('HomeNetwork')) || null;
}

// 每次寫進手機的片段大小。base64 會經過 JS↔原生橋接，切小一點才不會一次吃掉幾百 MB 記憶體
const CHUNK_BYTES = 3 * 1024 * 1024; // 3 的倍數：各段 base64 不會有補位
const EXPORT_DIR = 'exports';

/** Uint8Array → base64（分段轉，避免 String.fromCharCode 參數過多） */
export function bytesToBase64(bytes) {
  let bin = '';
  const STEP = 0x8000;
  for (let i = 0; i < bytes.length; i += STEP) {
    bin += String.fromCharCode.apply(null, bytes.subarray(i, i + STEP));
  }
  return btoa(bin);
}

/** 把 ReadableStream 重新切成固定大小（最後一段可能較小）的片段 */
export async function* rechunk(stream, size = CHUNK_BYTES) {
  const reader = stream.getReader();
  let buf = new Uint8Array(size);
  let used = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    let off = 0;
    while (off < value.length) {
      const n = Math.min(size - used, value.length - off);
      buf.set(value.subarray(off, off + n), used);
      used += n; off += n;
      if (used === size) { yield buf; buf = new Uint8Array(size); used = 0; }
    }
  }
  if (used > 0) yield buf.subarray(0, used);
}

/**
 * APK：把下載回應邊收邊寫進 app 快取目錄，寫完開原生分享（存到雲端硬碟、傳給 LINE…）。
 * WebView 不處理 <a download>，所以不能用網頁的下載方式。
 * @returns {Promise<'shared'|'cancelled'>}
 */
async function shareNative(res, filename) {
  const fs = plugin('Filesystem');
  const share = plugin('Share');
  // 上一次匯出的暫存檔先清掉；目錄不存在會丟錯，忽略
  try { await fs.rmdir({ path: EXPORT_DIR, directory: 'CACHE', recursive: true }); } catch { /* 沒有舊檔 */ }
  const path = `${EXPORT_DIR}/${filename}`;
  let first = true;
  const body = res.body || new Blob([await res.arrayBuffer()]).stream();
  for await (const part of rechunk(body)) {
    const data = bytesToBase64(part);
    if (first) { await fs.writeFile({ path, data, directory: 'CACHE', recursive: true }); first = false; }
    else await fs.appendFile({ path, data, directory: 'CACHE' });
  }
  if (first) await fs.writeFile({ path, data: '', directory: 'CACHE', recursive: true }); // 空檔
  const { uri } = await fs.getUri({ path, directory: 'CACHE' });
  try {
    await share.share({ files: [uri], dialogTitle: '儲存或分享匯出檔' });
    return 'shared';
  } catch (e) {
    // 使用者關掉分享選單：不算錯誤
    if (/cancel/i.test(String(e?.message || e))) return 'cancelled';
    throw e;
  }
}

/** 瀏覽器：用 <a download> 觸發下載 */
async function downloadInBrowser(res, filename) {
  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url; a.download = filename;
  document.body.appendChild(a); a.click(); a.remove();
  URL.revokeObjectURL(url);
  return 'downloaded';
}

/**
 * 把 fetch 回應存成檔案交給使用者。
 * @param {Response} res 已確認 ok 的回應
 * @param {string} filename 建議檔名
 * @returns {Promise<'downloaded'|'shared'|'cancelled'>}
 */
export async function saveResponse(res, filename) {
  if (isNativeApp() && plugin('Filesystem') && plugin('Share')) return shareNative(res, filename);
  return downloadInBrowser(res, filename);
}
