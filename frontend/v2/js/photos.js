/**
 * photos.js — 記帳記錄照片：上傳前壓縮、上傳/刪除、取得需認證的照片 blob URL。
 *
 * 壓縮在前端做（canvas 長邊縮到 1600px、JPEG 品質 0.8），後端只信任大小上限
 * 當安全網、不做伺服器端縮圖——避免多一個處理相依套件。
 *
 * 取得照片本體一律要帶 Authorization header，<img src> 辦不到，所以用
 * fetch() 拿 blob 後自己 createObjectURL（跟 settings.js 匯出下載同一套模式）。
 */
import { apiCall } from './api.js';

const MAX_EDGE = 1600;
const JPEG_QUALITY = 0.8;

function renameToJpg(name) {
  const base = (name || 'photo').replace(/\.[^./\\]+$/, '');
  return `${base}.jpg`;
}

/** Canvas 壓縮單張圖片；非圖片檔或壓縮過程失敗則原樣回傳（但已落地成新 File），不擋上傳。
 * 一進函式就先把原始 bytes 讀進記憶體（ArrayBuffer），後續不管走壓縮或原檔回退，都是
 * 從這份已落地的資料建構，不再依賴呼叫端傳進來的 file 物件本身——避免離線佇列這種「稍後
 * 才真正讀取/存進 IndexedDB」的用法，中間多繞了幾個 await 之後，原始 File 的底層資料
 * 讀不到（不同瀏覽器/自動化注入的 file input 對此的行為不一致，保守起見一律提早落地）。 */
export async function compressImage(file) {
  const buf = await file.arrayBuffer();
  const original = new File([buf], file.name, { type: file.type });
  if (!file.type || !file.type.startsWith('image/')) return original;
  try {
    const bitmap = await createImageBitmap(new Blob([buf], { type: file.type }));
    const scale = Math.min(1, MAX_EDGE / Math.max(bitmap.width, bitmap.height));
    const w = Math.max(1, Math.round(bitmap.width * scale));
    const h = Math.max(1, Math.round(bitmap.height * scale));
    const canvas = document.createElement('canvas');
    canvas.width = w; canvas.height = h;
    const ctx = canvas.getContext('2d');
    ctx.drawImage(bitmap, 0, 0, w, h);
    const blob = await new Promise((resolve) => canvas.toBlob(resolve, 'image/jpeg', JPEG_QUALITY));
    // 壓縮後檔案反而更大（極簡圖片、已高度壓縮過的原圖等）就用原檔
    if (blob && blob.size < original.size) {
      return new File([blob], renameToJpg(file.name), { type: 'image/jpeg' });
    }
    return original;
  } catch {
    return original;
  }
}

/** 上傳一或多張照片到指定記錄。files 為呼叫端已 compressImage() 過的 File[]；
 * exifs（可選）是壓縮前讀出的 EXIF，與 files 同順序，每張送一個 JSON 字串（沒有就送 {}）。 */
export async function uploadPhotos(recordId, files, exifs = null) {
  const form = new FormData();
  files.forEach((f, i) => {
    form.append('photos', f);
    if (exifs) form.append('exif', JSON.stringify(exifs[i] || {}));
  });
  const res = await apiCall(`/admin/api/accounting/records/${recordId}/photos`, {
    method: 'POST',
    body: form,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const err = new Error(data.error || `上傳照片失敗 (${res.status})`);
    err.status = res.status;
    err.body = data;
    throw err;
  }
  return data.photos;
}

/** 刪除指定記錄底下的一張照片。 */
export async function deletePhoto(recordId, photoId) {
  const res = await apiCall(`/admin/api/accounting/records/${recordId}/photos/${photoId}`, {
    method: 'DELETE',
  });
  if (!res.ok) {
    const data = await res.json().catch(() => ({}));
    throw new Error(data.error || `刪除照片失敗 (${res.status})`);
  }
}

/** 取得照片 blob URL；呼叫端用完（如覆蓋層關閉時）須自行 URL.revokeObjectURL()。 */
export async function fetchPhotoUrl(recordId, photoId) {
  const res = await apiCall(`/admin/api/accounting/records/${recordId}/photos/${photoId}`);
  if (!res.ok) throw new Error(`取得照片失敗 (${res.status})`);
  const blob = await res.blob();
  return URL.createObjectURL(blob);
}

/** 跨記錄的照片瀏覽清單（分頁，新到舊）。 */
export async function fetchPhotoGallery(page = 1, limit = 30) {
  const res = await apiCall(`/admin/api/accounting/photos?page=${page}&limit=${limit}`);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || `取得照片清單失敗 (${res.status})`);
  return data;
}

/** 全螢幕檢視單張照片（點縮圖先放大這個共用行為）。點背景或關閉鈕即關閉；
 * 帶 onViewRecord 時額外顯示「查看記錄」，由呼叫端決定按下後要做什麼
 * （如照片瀏覽網格：先放大看圖，要看是哪筆記錄再另外點進去）。 */
export function openPhotoLightbox(url, onViewRecord) {
  const ov = document.createElement('div');
  ov.className = 'overlay center';
  ov.style.cssText = 'z-index:500;background:rgba(0,0,0,.85)';
  ov.innerHTML = `
    <button data-close="1" style="position:absolute;top:var(--space-lg);right:var(--space-lg);width:40px;height:40px;border-radius:50%;border:none;background:rgba(255,255,255,.15);color:#fff;display:flex;align-items:center;justify-content:center;cursor:pointer"><i class="ti ti-x" style="font-size:22px"></i></button>
    <img src="${url}" style="max-width:100%;max-height:80vh;object-fit:contain;border-radius:12px">
    ${onViewRecord ? '<button data-el="viewRecord" class="btn-primary" style="position:absolute;bottom:var(--space-2xl);left:50%;transform:translateX(-50%);width:auto;padding:0 var(--space-2xl)">查看記錄</button>' : ''}`;
  ov.addEventListener('click', (e) => {
    if (e.target === ov || e.target.closest('[data-close]')) ov.remove();
  });
  if (onViewRecord) {
    ov.querySelector('[data-el="viewRecord"]').onclick = () => { ov.remove(); onViewRecord(); };
  }
  document.body.appendChild(ov);
}
