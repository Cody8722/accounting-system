/**
 * native.test.js — 套殼 APK 的匯出存檔（native.js）單元測試（node:test）。
 * 沒有實機，用假的 window.Capacitor 模擬 Filesystem／Share 外掛，確認：
 *   分段寫入接回來和原始檔案一模一樣、寫完開分享、使用者取消不算錯誤、瀏覽器不走原生。
 * 執行：node --test frontend/tests/unit/
 */
import { test, beforeEach } from 'node:test';
import assert from 'node:assert/strict';
import { bytesToBase64, rechunk, isNativeApp, saveResponse, homeNetwork } from '../../v2/js/native.js';

function streamOf(parts) {
  return new ReadableStream({
    start(c) { parts.forEach((p) => c.enqueue(p)); c.close(); },
  });
}

function bytes(n, seed = 7) {
  const out = new Uint8Array(n);
  for (let i = 0; i < n; i++) out[i] = (i * 31 + seed) & 0xff;
  return out;
}

/** 假的 Capacitor：把寫入的 base64 各自解碼後接起來，記下分享的檔案 */
function fakeCapacitor({ shareError } = {}) {
  const files = new Map();
  const calls = { shared: [], rmdir: 0 };
  const decode = (b64) => Buffer.from(b64, 'base64');
  return {
    files, calls,
    isNativePlatform: () => true,
    Plugins: {
      Filesystem: {
        async rmdir() { calls.rmdir++; throw new Error('Folder does not exist.'); },
        async writeFile({ path, data, directory }) {
          assert.equal(directory, 'CACHE');
          files.set(path, decode(data));
          return { uri: `file:///cache/${path}` };
        },
        async appendFile({ path, data }) {
          files.set(path, Buffer.concat([files.get(path), decode(data)]));
        },
        async getUri({ path }) { return { uri: `file:///cache/${path}` }; },
      },
      Share: {
        async share(opts) {
          calls.shared.push(opts);
          if (shareError) throw new Error(shareError);
          return {};
        },
      },
    },
  };
}

beforeEach(() => { globalThis.window = {}; });

test('bytesToBase64 與 Buffer 結果一致（含大於分段的長度）', () => {
  for (const n of [0, 1, 2, 3, 100, 0x8000 + 5, 200_000]) {
    const b = bytes(n);
    assert.equal(bytesToBase64(b), Buffer.from(b).toString('base64'));
  }
});

test('rechunk 依固定大小重切，接回來與原始資料相同', async () => {
  const src = bytes(10_000);
  const parts = [src.subarray(0, 1), src.subarray(1, 4000), src.subarray(4000, 4001), src.subarray(4001)];
  const out = [];
  for await (const c of rechunk(streamOf(parts), 3000)) out.push(Uint8Array.from(c));
  assert.deepEqual(out.map((c) => c.length), [3000, 3000, 3000, 1000]);
  assert.deepEqual(Buffer.concat(out), Buffer.from(src));
});

test('瀏覽器（沒有 Capacitor）不算 APK', () => {
  assert.equal(isNativeApp(), false);
  window.Capacitor = { isNativePlatform: () => false };
  assert.equal(isNativeApp(), false);
});

test('APK：大檔分段寫入快取，內容完整，寫完開分享', async () => {
  const cap = fakeCapacitor();
  window.Capacitor = cap;
  const src = bytes(7 * 1024 * 1024 + 123); // 超過一段（3MB），會走 appendFile
  const res = new Response(streamOf([src.subarray(0, 5_000_000), src.subarray(5_000_000)]));
  const result = await saveResponse(res, '記帳_2026-12.zip');
  assert.equal(result, 'shared');
  assert.deepEqual(cap.files.get('exports/記帳_2026-12.zip'), Buffer.from(src));
  assert.equal(cap.calls.rmdir, 1);
  assert.deepEqual(cap.calls.shared[0].files, ['file:///cache/exports/記帳_2026-12.zip']);
});

test('APK：空檔也能存並分享', async () => {
  const cap = fakeCapacitor();
  window.Capacitor = cap;
  assert.equal(await saveResponse(new Response(''), 'a.csv'), 'shared');
  assert.equal(cap.files.get('exports/a.csv').length, 0);
});

test('APK：使用者關掉分享選單回 cancelled，不丟錯', async () => {
  window.Capacitor = fakeCapacitor({ shareError: 'Share canceled' });
  assert.equal(await saveResponse(new Response('x'), 'a.csv'), 'cancelled');
});

test('APK：其他分享錯誤照樣丟出', async () => {
  window.Capacitor = fakeCapacitor({ shareError: 'boom' });
  await assert.rejects(saveResponse(new Response('x'), 'a.csv'), /boom/);
});

test('在家直連：瀏覽器與沒有外掛的舊版 APK 都回傳 null', () => {
  window.Capacitor = undefined;
  assert.equal(homeNetwork(), null);
  window.Capacitor = fakeCapacitor();
  assert.equal(homeNetwork(), null);
  const plugin = {};
  window.Capacitor = { isNativePlatform: () => true, Plugins: { HomeNetwork: plugin } };
  assert.equal(homeNetwork(), plugin);
});
