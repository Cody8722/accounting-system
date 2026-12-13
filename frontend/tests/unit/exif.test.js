/**
 * exif.test.js — JPEG EXIF 解析（路線圖 2f）。
 * 測試資料用 fixtures/exifJpeg.js 組出來的最小 JPEG（只有 SOI＋APP1＋EOI），不依賴外部圖檔。
 * 重點：讀得到的欄位正確；沒有 EXIF、不是 JPEG、檔案損壞一律回 null 且不丟例外。
 */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { parseExif, takenAtDate, exifForUpload, geoFromExif } from '../../v2/js/exif.js';
import { geoFromPosition, geoText } from '../../v2/js/geo.js';
import { sampleJpeg } from '../fixtures/exifJpeg.js';


test('大端序：讀出拍攝時間、時區、相機與座標', () => {
  const exif = parseExif(sampleJpeg());
  assert.equal(exif.taken_at, '2026-12-12T18:30:05');
  assert.equal(exif.offset, '+08:00');
  assert.equal(exif.make, 'Apple');
  assert.equal(exif.model, 'iPhone 15');
  assert.ok(Math.abs(exif.lat - (25 + 2 / 60 + 1.2 / 3600)) < 1e-9);
  assert.ok(Math.abs(exif.lon - (121 + 33 / 60 + 52.1 / 3600)) < 1e-9);
});

test('小端序＋南半球西經：座標為負；前面有 JFIF 區段也找得到 EXIF', () => {
  const exif = parseExif(sampleJpeg({ le: true, latRef: 'S', lonRef: 'W', jfif: true }));
  assert.ok(exif.lat < 0 && exif.lon < 0);
  assert.equal(exif.model, 'iPhone 15');
});

test('沒有 GPS 時不帶座標', () => {
  const exif = parseExif(sampleJpeg({ gps: false }));
  assert.equal(exif.lat, undefined);
  assert.equal(geoFromExif(exif), null);
});

test('沒有 EXIF、不是 JPEG、空檔都回 null', () => {
  assert.equal(parseExif(new Uint8Array([0xff, 0xd8, 0xff, 0xd9])), null);
  assert.equal(parseExif(new Uint8Array([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a])), null);
  assert.equal(parseExif(new Uint8Array(0)), null);
  assert.equal(parseExif(new ArrayBuffer(0)), null);
});

test('損壞檔：任意截斷或亂改位元組都不丟例外', () => {
  const good = sampleJpeg();
  for (let n = 0; n < good.length; n += 3) {
    assert.doesNotThrow(() => parseExif(good.slice(0, n)));
  }
  let seed = 42;
  const rand = () => { seed = (seed * 1103515245 + 12345) % 2147483648; return seed; };
  for (let i = 0; i < 300; i++) {
    const bad = good.slice();
    for (let k = 0; k < 4; k++) bad[12 + (rand() % (bad.length - 12))] = rand() % 256;
    assert.doesNotThrow(() => parseExif(bad));
  }
});

test('takenAtDate：有偏移照偏移換算；壞值回 null', () => {
  assert.equal(takenAtDate({ taken_at: '2026-12-12T18:30:05', offset: '+08:00' }).toISOString(), '2026-12-12T10:30:05.000Z');
  const local = takenAtDate({ taken_at: '2026-12-12T18:30:05' });
  assert.equal(local.getHours(), 18);
  assert.equal(local.getDate(), 12);
  assert.equal(takenAtDate(null), null);
  assert.equal(takenAtDate({ taken_at: '2026-99-99T99:99:99', offset: '+08:00' }), null);
});

test('exifForUpload 不含座標；geoFromExif 轉成記錄的 geo', () => {
  const exif = parseExif(sampleJpeg());
  assert.deepEqual(Object.keys(exifForUpload(exif)).sort(), ['make', 'model', 'offset', 'taken_at']);
  assert.deepEqual(exifForUpload(null), {});
  const geo = geoFromExif(exif);
  assert.equal(geo.source, 'exif');
  assert.equal(geo.accuracy, null);
});

test('geoFromPosition 與 geoText', () => {
  const geo = geoFromPosition({ coords: { latitude: 25.0339639, longitude: 121.5644722, accuracy: 18.4 } });
  assert.deepEqual(geo, { lat: 25.0339639, lon: 121.5644722, accuracy: 18.4, source: 'gps' });
  assert.equal(geoFromPosition(null), null);
  assert.equal(geoText(geo), '25.03396, 121.56447（定位，誤差約 18 公尺）');
  assert.equal(geoText({ lat: 1, lon: 2, accuracy: null, source: 'exif' }), '1.00000, 2.00000（照片）');
  assert.equal(geoText(null), '');
});
