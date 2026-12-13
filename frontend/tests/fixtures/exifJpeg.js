/**
 * exifJpeg.js — 測試用：組出只有 SOI＋APP1(EXIF)＋EOI 的最小 JPEG（不是可解碼的圖）。
 * 單元測試（exif.test.js）與 E2E（geo.spec.js）共用，不依賴外部圖檔。
 */

const TYPE_SIZE = { 2: 1, 3: 2, 4: 4, 5: 8 };

function u32(v, le) { const b = new Uint8Array(4); new DataView(b.buffer).setUint32(0, v, le); return b; }
function ascii(s) { return new Uint8Array([...Array.from(s, (c) => c.charCodeAt(0) & 0xff), 0]); }
function rationals(vals, le) {
  const b = new Uint8Array(vals.length * 8);
  const dv = new DataView(b.buffer);
  vals.forEach(([n, d], i) => { dv.setUint32(i * 8, n, le); dv.setUint32(i * 8 + 4, d, le); });
  return b;
}

/** ifds: [[{tag, type, value: Uint8Array} | {tag, pointerTo: ifd 索引}], ...]；第 0 個是 IFD0。 */
function buildTiff(ifds, le) {
  const buf = new Uint8Array(4096);
  const dv = new DataView(buf.buffer);
  dv.setUint16(0, le ? 0x4949 : 0x4d4d);
  dv.setUint16(2, 42, le);
  dv.setUint32(4, 8, le);
  const ifdOff = [];
  let off = 8;
  ifds.forEach((es) => { ifdOff.push(off); off += 2 + es.length * 12 + 4; });
  let dataOff = off;
  ifds.forEach((es, k) => {
    let p = ifdOff[k];
    dv.setUint16(p, es.length, le); p += 2;
    for (const e of es) {
      const isPtr = e.pointerTo !== undefined;
      const type = isPtr ? 4 : e.type;
      const raw = isPtr ? u32(ifdOff[e.pointerTo], le) : e.value;
      dv.setUint16(p, e.tag, le);
      dv.setUint16(p + 2, type, le);
      dv.setUint32(p + 4, raw.length / TYPE_SIZE[type], le);
      if (raw.length <= 4) buf.set(raw, p + 8);
      else { dv.setUint32(p + 8, dataOff, le); buf.set(raw, dataOff); dataOff += raw.length; }
      p += 12;
    }
    dv.setUint32(p, 0, le);
  });
  return buf.slice(0, dataOff);
}

function wrapJpeg(tiff, jfif) {
  const parts = [[0xff, 0xd8]];
  if (jfif) parts.push([0xff, 0xe0, 0x00, 0x10, 0x4a, 0x46, 0x49, 0x46, 0, 1, 1, 0, 0, 1, 0, 1, 0, 0]);
  const len = 2 + 6 + tiff.length;
  parts.push([0xff, 0xe1, len >> 8, len & 0xff, 0x45, 0x78, 0x69, 0x66, 0, 0], [...tiff], [0xff, 0xd9]);
  return new Uint8Array(parts.flat());
}

/**
 * 組一張帶 EXIF 的 JPEG。takenAt 格式 'YYYY:MM:DD HH:MM:SS'；offset 給 null 就不寫時區。
 * 座標預設台北 101 附近（25°2'1.2"N, 121°33'52.1"E）。
 */
export function sampleJpeg({
  le = false, latRef = 'N', lonRef = 'E', gps = true, jfif = false,
  takenAt = '2026:12:12 18:30:05', offset = '+08:00', make = 'Apple', model = 'iPhone 15',
} = {}) {
  const ifd0 = [
    { tag: 0x010f, type: 2, value: ascii(make) },
    { tag: 0x0110, type: 2, value: ascii(model) },
    { tag: 0x8769, pointerTo: 1 },
  ];
  if (gps) ifd0.push({ tag: 0x8825, pointerTo: 2 });
  const exifIfd = [{ tag: 0x9003, type: 2, value: ascii(takenAt) }];
  if (offset) exifIfd.push({ tag: 0x9011, type: 2, value: ascii(offset) });
  const gpsIfd = [
    { tag: 0x0001, type: 2, value: ascii(latRef) },
    { tag: 0x0002, type: 5, value: rationals([[25, 1], [2, 1], [12, 10]], le) },
    { tag: 0x0003, type: 2, value: ascii(lonRef) },
    { tag: 0x0004, type: 5, value: rationals([[121, 1], [33, 1], [521, 10]], le) },
  ];
  return wrapJpeg(buildTiff(gps ? [ifd0, exifIfd, gpsIfd] : [ifd0, exifIfd], le), jfif);
}
