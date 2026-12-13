/**
 * exif.js — 只解析 JPEG 的 EXIF（APP1）區段，不新增套件（路線圖 2f）。
 *
 * 讀拍攝時間（DateTimeOriginal＋OffsetTimeOriginal）、相機廠牌／型號、GPS 座標。
 * 壓縮會用 canvas 重新編碼、EXIF 全丟，所以要在壓縮「前」讀。
 * 任何讀不到、格式不對、檔案損壞都回 null，絕不丟例外——不能讓照片上傳因此失敗。
 */

const TAG = {
  MAKE: 0x010f,
  MODEL: 0x0110,
  EXIF_IFD: 0x8769,
  GPS_IFD: 0x8825,
  DATE_ORIGINAL: 0x9003,
  OFFSET_ORIGINAL: 0x9011,
  GPS_LAT_REF: 0x0001,
  GPS_LAT: 0x0002,
  GPS_LON_REF: 0x0003,
  GPS_LON: 0x0004,
};
// EXIF 資料型別 → 每個值的位元組數（只列會用到的）
const TYPE_SIZE = { 1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 7: 1, 9: 4, 10: 8 };
const MAX_IFD_ENTRIES = 512;
const MAX_TEXT = 64;

/** 找出 APP1「Exif\0\0」後 TIFF 標頭的位置；不是 JPEG 或沒有 EXIF 回 -1。 */
function findTiffStart(view) {
  if (view.byteLength < 4 || view.getUint16(0) !== 0xffd8) return -1;
  let off = 2;
  while (off + 4 <= view.byteLength) {
    if (view.getUint8(off) !== 0xff) return -1;
    const marker = view.getUint8(off + 1);
    if (marker === 0xda || marker === 0xd9) return -1; // 影像資料開始／檔案結束：後面不會再有 EXIF
    const len = view.getUint16(off + 2);
    if (len < 2) return -1;
    if (marker === 0xe1 && off + 10 <= view.byteLength
      && view.getUint32(off + 4) === 0x45786966 && view.getUint16(off + 8) === 0) {
      return off + 10;
    }
    off += 2 + len;
  }
  return -1;
}

/** 讀一個 IFD，回傳 Map(tag → {type, count, at})；at 是值的絕對位置。越界的項目略過。 */
function readIfd(view, tiff, rel, le) {
  const out = new Map();
  const base = tiff + rel;
  if (!rel || base + 2 > view.byteLength) return out;
  const n = Math.min(view.getUint16(base, le), MAX_IFD_ENTRIES);
  for (let i = 0; i < n; i++) {
    const e = base + 2 + i * 12;
    if (e + 12 > view.byteLength) break;
    const tag = view.getUint16(e, le);
    const type = view.getUint16(e + 2, le);
    const count = view.getUint32(e + 4, le);
    const size = (TYPE_SIZE[type] || 0) * count;
    if (!size || count > 65536) continue;
    const at = size <= 4 ? e + 8 : tiff + view.getUint32(e + 8, le);
    if (at + size > view.byteLength) continue;
    out.set(tag, { type, count, at });
  }
  return out;
}

function readText(view, entry) {
  if (!entry || entry.type !== 2) return '';
  let s = '';
  for (let i = 0; i < entry.count; i++) {
    const c = view.getUint8(entry.at + i);
    if (c === 0) break;
    if (c >= 0x20 && c < 0x7f) s += String.fromCharCode(c);
  }
  return s.trim().slice(0, MAX_TEXT);
}

function readLong(view, entry, le) {
  if (!entry) return 0;
  if (entry.type === 4) return view.getUint32(entry.at, le);
  if (entry.type === 3) return view.getUint16(entry.at, le);
  return 0;
}

/** 度分秒（三個 RATIONAL）→ 十進位度；分母為 0 或資料不足回 null。 */
function readDegrees(view, entry, le) {
  if (!entry || entry.type !== 5 || entry.count < 3) return null;
  let deg = 0;
  for (let i = 0; i < 3; i++) {
    const num = view.getUint32(entry.at + i * 8, le);
    const den = view.getUint32(entry.at + i * 8 + 4, le);
    if (!den) return null;
    deg += num / den / 60 ** i;
  }
  return deg;
}

function parseTakenAt(raw) {
  const m = /^(\d{4}):(\d{2}):(\d{2}) (\d{2}):(\d{2}):(\d{2})$/.exec(raw);
  if (!m || m[1] === '0000') return null;
  return `${m[1]}-${m[2]}-${m[3]}T${m[4]}:${m[5]}:${m[6]}`;
}

function parseGps(view, gps, le) {
  const lat = readDegrees(view, gps.get(TAG.GPS_LAT), le);
  const lon = readDegrees(view, gps.get(TAG.GPS_LON), le);
  if (lat === null || lon === null) return null;
  const latSigned = readText(view, gps.get(TAG.GPS_LAT_REF)) === 'S' ? -lat : lat;
  const lonSigned = readText(view, gps.get(TAG.GPS_LON_REF)) === 'W' ? -lon : lon;
  // (0,0) 幾乎都是沒定位到卻寫了預設值
  if (Math.abs(latSigned) > 90 || Math.abs(lonSigned) > 180 || (latSigned === 0 && lonSigned === 0)) return null;
  return { lat: latSigned, lon: lonSigned };
}

function parse(view) {
  const tiff = findTiffStart(view);
  if (tiff < 0 || tiff + 8 > view.byteLength) return null;
  const order = view.getUint16(tiff);
  if (order !== 0x4949 && order !== 0x4d4d) return null;
  const le = order === 0x4949;
  if (view.getUint16(tiff + 2, le) !== 42) return null;

  const ifd0 = readIfd(view, tiff, view.getUint32(tiff + 4, le), le);
  const result = {};
  const make = readText(view, ifd0.get(TAG.MAKE));
  const model = readText(view, ifd0.get(TAG.MODEL));
  if (make) result.make = make;
  if (model) result.model = model;

  const exifIfd = readIfd(view, tiff, readLong(view, ifd0.get(TAG.EXIF_IFD), le), le);
  const takenAt = parseTakenAt(readText(view, exifIfd.get(TAG.DATE_ORIGINAL)));
  if (takenAt) {
    result.taken_at = takenAt;
    const offset = readText(view, exifIfd.get(TAG.OFFSET_ORIGINAL));
    if (/^[+-]\d{2}:\d{2}$/.test(offset)) result.offset = offset;
  }

  const gps = parseGps(view, readIfd(view, tiff, readLong(view, ifd0.get(TAG.GPS_IFD), le), le), le);
  if (gps) Object.assign(result, gps);

  return Object.keys(result).length ? result : null;
}

/** 解析 JPEG 的 EXIF：{taken_at?, offset?, make?, model?, lat?, lon?} 或 null。 */
export function parseExif(buffer) {
  try {
    const bytes = buffer instanceof Uint8Array ? buffer : new Uint8Array(buffer);
    return parse(new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength));
  } catch {
    return null;
  }
}

/** 讀檔案的 EXIF；不是 JPEG、讀檔失敗都回 null。 */
export async function readPhotoExif(file) {
  try {
    if (!file || (file.type && file.type !== 'image/jpeg')) return null;
    return parseExif(await file.arrayBuffer());
  } catch {
    return null;
  }
}

/** 拍攝時間 → Date：有時區偏移就照偏移，沒有就當裝置本地時間；讀不到回 null。 */
export function takenAtDate(exif) {
  if (!exif || !exif.taken_at) return null;
  const d = exif.offset
    ? new Date(`${exif.taken_at}${exif.offset}`)
    : new Date(...exif.taken_at.split(/[-T:]/).map((v, i) => (i === 1 ? Number(v) - 1 : Number(v))));
  return Number.isNaN(d.getTime()) ? null : d;
}

/** 要隨照片上傳存起來的部分（不含座標：座標寫進記錄的 geo）。 */
export function exifForUpload(exif) {
  if (!exif) return {};
  const { taken_at: takenAt, offset, make, model } = exif;
  return Object.fromEntries(Object.entries({ taken_at: takenAt, offset, make, model }).filter(([, v]) => v));
}

/** 照片 EXIF 有座標時，轉成記錄的 geo 欄位；沒有回 null。 */
export function geoFromExif(exif) {
  if (!exif || typeof exif.lat !== 'number' || typeof exif.lon !== 'number') return null;
  return { lat: exif.lat, lon: exif.lon, accuracy: null, source: 'exif' };
}
