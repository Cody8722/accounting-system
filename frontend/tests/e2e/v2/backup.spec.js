import { test, expect } from '@playwright/test';
import { genUser, apiRegister, loginV2, BACKEND } from './helpers.js';

/**
 * v2 匯入備份（路線圖 2b）。
 * - 「我的 → 匯入備份」選 JSON 檔：合併時已有的資料算重複，不會多出一筆
 * - 整批還原：要再確認一次；還原後備份之後才記的資料消失、備份裡的還在
 * - zip（含照片）：整批還原後照片內容不變
 * 備份檔用後端 API 匯出（與「匯出報表 → 備份／備份＋照片」同一個端點）。跨帳號還原、關聯改寫
 * 由後端 test_backup.py 涵蓋。獨立 describe、自有帳號；同 spec 內串行。桌面外殼。
 */
test.describe('v2 匯入備份', () => {
  const user = genUser();
  let token;
  let backupText;

  const api = (path, options = {}) => fetch(`${BACKEND}${path}`, {
    ...options,
    headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}`, ...(options.headers || {}) },
  });

  const today = () => {
    const d = new Date();
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
  };

  async function addIncome(amount) {
    const res = await api('/admin/api/accounting/records', {
      method: 'POST',
      body: JSON.stringify({ type: 'income', amount, category: '薪資', date: today(), location: 'cash' }),
    });
    expect(res.status).toBe(201);
  }

  async function amounts() {
    const res = await api('/admin/api/accounting/records?limit=200');
    return (await res.json()).records.map((r) => r.amount).sort((a, b) => a - b);
  }

  test.beforeAll(async () => {
    await apiRegister(user);
    const login = await fetch(`${BACKEND}/api/auth/login`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ email: user.email, password: user.password }),
    });
    token = (await login.json()).token;
    await addIncome(1111);
    backupText = await (await api('/admin/api/accounting/export?format=json')).text();
    expect(JSON.parse(backupText).version).toBe('2.0');
  });

  test.beforeEach(async ({ page }) => { await loginV2(page, user); });

  async function openImport(page) {
    await page.click('[data-nav="settings"]');
    await page.click('[data-act="import"]');
    const sheet = page.locator('.overlay').filter({ hasText: '匯入備份' }).last();
    await sheet.locator('[data-el="go"]').waitFor({ timeout: 10000 });
    await sheet.locator('[data-el="file"]').setInputFiles({
      name: 'backup.json',
      mimeType: 'application/json',
      buffer: Buffer.from(backupText, 'utf-8'),
    });
    return sheet;
  }

  test('合併：自己的備份再匯入，全部算重複', async ({ page }) => {
    const sheet = await openImport(page);
    await sheet.locator('[data-el="go"]').click();
    const summary = sheet.locator('[data-el="summary"]');
    await expect(summary).toContainText('新增 0・重複 1・無效 0', { timeout: 15000 });
    await expect(sheet.locator('[data-el="reload"]')).toBeVisible();
    expect(await amounts()).toEqual([1111]);
  });

  test('整批還原：確認後換回備份內容，之後記的消失', async ({ page }) => {
    await addIncome(2222);
    expect(await amounts()).toEqual([1111, 2222]);

    const sheet = await openImport(page);
    await sheet.locator('[data-m="replace"]').click();
    await expect(sheet.locator('[data-el="modeHint"]')).toContainText('先刪除目前所有記錄');
    await sheet.locator('[data-el="go"]').click();
    await page.locator('.overlay.center [data-act="ok"]').click();

    await expect(sheet.locator('[data-el="summary"]')).toContainText('新增 1', { timeout: 15000 });
    expect(await amounts()).toEqual([1111]);

    await sheet.locator('[data-el="reload"]').click();
    await page.waitForSelector('.sidebar, .tabbar', { timeout: 20000 });
  });

  test('zip 備份（含照片）：整批還原後照片還在', async ({ page }) => {
    const list = await (await api('/admin/api/accounting/records?limit=200')).json();
    const record = list.records[0];
    const rid = record._id.$oid; // 列表是 Extended JSON：{ "$oid": "..." }
    const jpeg = Buffer.concat([Buffer.from([0xff, 0xd8, 0xff, 0xe0]), Buffer.alloc(256, 7)]);
    const form = new FormData();
    form.append('photos', new Blob([jpeg], { type: 'image/jpeg' }), 'a.jpg');
    const up = await fetch(`${BACKEND}/admin/api/accounting/records/${rid}/photos`, {
      method: 'POST', headers: { Authorization: `Bearer ${token}` }, body: form,
    });
    expect(up.status).toBe(201);
    const zipRes = await api('/admin/api/accounting/export?format=zip');
    expect(zipRes.headers.get('content-type')).toContain('application/zip');
    const zipBuffer = Buffer.from(await zipRes.arrayBuffer());
    await addIncome(3333);

    const sheet = await openImport(page);
    await sheet.locator('[data-el="file"]').setInputFiles({
      name: 'backup.zip', mimeType: 'application/zip', buffer: zipBuffer,
    });
    await sheet.locator('[data-m="replace"]').click();
    await sheet.locator('[data-el="go"]').click();
    await page.locator('.overlay.center [data-act="ok"]').click();

    const summary = sheet.locator('[data-el="summary"]');
    await expect(summary).toContainText('照片', { timeout: 30000 });
    await expect(summary).toContainText('還原 1');
    expect(await amounts()).toEqual([1111]);

    const after = await (await api('/admin/api/accounting/records?limit=200')).json();
    const photo = after.records[0].photos[0];
    const img = await fetch(`${BACKEND}/admin/api/accounting/records/${rid}/photos/${photo.id}`, {
      headers: { Authorization: `Bearer ${token}` },
    });
    expect(img.status).toBe(200);
    expect(Buffer.from(await img.arrayBuffer()).equals(jpeg)).toBe(true);
  });
});
