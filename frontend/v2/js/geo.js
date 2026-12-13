/**
 * geo.js — 「記帳時記錄位置」（路線圖 2f）。
 *
 * 設定開關存在本機（預設關閉），打開時才向系統要定位權限。只存座標、不轉地名。
 * 取位置一律不丟例外：拒絕、逾時、不支援都回 null，記帳照常。
 */

const ENABLED_KEY = 'geo:enabled';
const SAVE_TIMEOUT_MS = 5000;           // 記帳時最多等 5 秒，超過就放棄
const MAX_CACHED_AGE_MS = 10 * 60 * 1000; // 允許用 10 分鐘內的快取位置

export function geoEnabled() {
  try { return localStorage.getItem(ENABLED_KEY) === '1'; } catch { return false; }
}

export function setGeoEnabled(on) {
  try {
    if (on) localStorage.setItem(ENABLED_KEY, '1');
    else localStorage.removeItem(ENABLED_KEY);
  } catch { /* 儲存不可用：等同關閉 */ }
}

/**
 * 取一次位置：成功回 {position, error: null}，失敗回 {position: null, error}，
 * error 為 'unsupported' | 'denied' | 'unavailable'。
 */
export function requestPosition({ timeout = SAVE_TIMEOUT_MS, maximumAge = MAX_CACHED_AGE_MS } = {}) {
  return new Promise((resolve) => {
    if (typeof navigator === 'undefined' || !navigator.geolocation) {
      resolve({ position: null, error: 'unsupported' });
      return;
    }
    try {
      navigator.geolocation.getCurrentPosition(
        (pos) => resolve({ position: pos, error: null }),
        (err) => resolve({ position: null, error: err && err.code === 1 ? 'denied' : 'unavailable' }),
        { enableHighAccuracy: false, timeout, maximumAge },
      );
    } catch {
      resolve({ position: null, error: 'unavailable' });
    }
  });
}

/** GeolocationPosition → 記錄的 geo 欄位。 */
export function geoFromPosition(pos) {
  const c = pos && pos.coords;
  if (!c || typeof c.latitude !== 'number' || typeof c.longitude !== 'number') return null;
  return {
    lat: c.latitude,
    lon: c.longitude,
    accuracy: typeof c.accuracy === 'number' ? c.accuracy : null,
    source: 'gps',
  };
}

/** 記帳用：設定關閉時回 null；開啟時取一次位置，回 Promise<geo|null>，不會 reject。 */
export function captureGeo() {
  if (!geoEnabled()) return null;
  return requestPosition().then(({ position }) => geoFromPosition(position));
}

/** 座標顯示文字，例如「25.03396, 121.56447（照片）」。 */
export function geoText(geo) {
  if (!geo || typeof geo.lat !== 'number' || typeof geo.lon !== 'number') return '';
  const src = geo.source === 'exif' ? '照片' : '定位';
  const acc = typeof geo.accuracy === 'number' ? `，誤差約 ${Math.round(geo.accuracy)} 公尺` : '';
  return `${geo.lat.toFixed(5)}, ${geo.lon.toFixed(5)}（${src}${acc}）`;
}
