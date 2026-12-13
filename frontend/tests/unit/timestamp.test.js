/**
 * timestamp.test.js — timeStamp() 單元測試（node:test）。
 * 守住：日期照使用者所選、時刻用現在、偏移與 occurred_at 換回本地後日期一致。
 * 執行：node --test frontend/tests/unit/
 */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { timeStamp } from '../../v2/js/utils.js';

/** 把 occurred_at + 偏移換回「本地日期」字串，用來核對與 date 一致 */
function localDateOf(stamp) {
  const shifted = new Date(new Date(stamp.occurred_at).getTime() + stamp.tz_offset_min * 60000);
  return shifted.toISOString().slice(0, 10);
}

test('今天：本地日期與所選日期一致、帶完整欄位', () => {
  const now = new Date(2026, 11, 6, 14, 30, 15);
  const s = timeStamp('2026-12-06', now);
  assert.equal(localDateOf(s), '2026-12-06');
  assert.equal(typeof s.tz_offset_min, 'number');
  assert.match(s.occurred_at, /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$/);
});

test('補記過去日期：日期用所選、時刻用現在', () => {
  const now = new Date(2026, 11, 6, 23, 59, 59);
  const s = timeStamp('2026-11-30', now);
  assert.equal(localDateOf(s), '2026-11-30');
  const local = new Date(s.occurred_at);
  assert.equal(local.getHours(), 23);
  assert.equal(local.getMinutes(), 59);
});

test('日期格式不對 → 空物件（後端視為沒帶）', () => {
  assert.deepEqual(timeStamp(''), {});
  assert.deepEqual(timeStamp('2026/12/06'), {});
  assert.deepEqual(timeStamp(undefined), {});
});
