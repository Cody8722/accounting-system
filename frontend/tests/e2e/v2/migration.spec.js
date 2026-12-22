import { test, expect } from '@playwright/test';
import { genUser, apiRegister, loginV2, BACKEND, APP_PATH } from './helpers.js';

/**
 * v2 遷移代碼（路線圖 2.5b）：
 * 刪除帳號 → 登入畫面顯示代碼 → 用原本 Email＋密碼重新產生（舊的失效）
 * → 另一個帳號在「我的 → 帳戶管理」輸入代碼，資料搬過來。
 * 跨帳號的關聯、照片、單次有效、到期、還原後失效由後端 test_migration.py 涵蓋。
 * 同 spec 內串行；兩個帳號都只註冊一次。桌面外殼。
 */
test.describe.configure({ mode: 'serial' });

test.describe('v2 遷移代碼', () => {
  const source = genUser();
  const target = genUser();
  let firstCode;
  let secondCode;

  async function token(user) {
    const res = await fetch(`${BACKEND}/api/auth/login`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ email: user.email, password: user.password }),
    });
    return (await res.json()).token;
  }

  async function amounts(user) {
    const res = await fetch(`${BACKEND}/admin/api/accounting/records?limit=200`, {
      headers: { Authorization: `Bearer ${await token(user)}` },
    });
    return (await res.json()).records.map((r) => r.amount).sort((a, b) => a - b);
  }

  test.beforeAll(async () => {
    await apiRegister(source);
    await apiRegister(target);
    const res = await fetch(`${BACKEND}/admin/api/accounting/records`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${await token(source)}` },
      body: JSON.stringify({ type: 'income', amount: 5555, category: '薪資', date: '2026-01-15', location: 'cash' }),
    });
    expect(res.status).toBe(201);
  });

  test('刪除帳號後，登入畫面顯示遷移代碼，且不擋登入', async ({ page }) => {
    await loginV2(page, source);
    await page.waitForLoadState('networkidle');
    await page.click('[data-nav="settings"]');
    await page.click('[data-act="account"]');
    await page.click('[data-el="delAccount"]');
    await page.check('input[name="retention"][value="7"]');
    await page.fill('[data-el="pw"]', source.password);
    await page.click('[data-el="confirm"]');
    await page.click('.overlay.center [data-act="ok"]');

    const box = page.locator('.auth-card [data-el="migCode"]');
    await expect(box).toBeVisible({ timeout: 15000 });
    firstCode = (await box.locator('[data-el="code"]').textContent()).trim();
    expect(firstCode).toMatch(/^[A-Z0-9]{4}(-[A-Z0-9]{4}){4}$/);
    // 只顯示一次：重新整理後就不見
    await page.reload();
    await page.waitForSelector('.auth-card [data-el="email"]', { timeout: 15000 });
    await expect(page.locator('.auth-card [data-el="migCode"]')).toBeHidden();
  });

  test('垃圾桶帳號登入時可重新產生代碼', async ({ page }) => {
    expect(firstCode).toBeTruthy();
    await page.goto(APP_PATH);
    await page.waitForSelector('.auth-card [data-el="email"]', { timeout: 15000 });
    await page.fill('.auth-card [data-el="email"]', source.email);
    await page.fill('.auth-card [data-el="password"]', source.password);
    await page.click('.auth-card [data-el="submit"]');
    await page.click('.overlay.center [data-act="code"]');

    const dialog = page.locator('.overlay.center').filter({ hasText: '遷移代碼' });
    await expect(dialog.locator('[data-el="code"]')).toBeVisible({ timeout: 10000 });
    secondCode = (await dialog.locator('[data-el="code"]').textContent()).trim();
    expect(secondCode).not.toBe(firstCode);
    await dialog.locator('[data-act="done"]').click();
    await expect(page.locator('.auth-card [data-el="email"]')).toBeVisible();
  });

  test('另一個帳號輸入代碼搬入資料；舊代碼已失效', async ({ page }) => {
    expect(secondCode).toBeTruthy();
    await loginV2(page, target);
    await page.waitForLoadState('networkidle');

    const open = async () => {
      await page.click('[data-nav="settings"]');
      await page.click('[data-act="account"]');
      await page.click('[data-el="migrateIn"]');
      return page.locator('.overlay').filter({ hasText: '用遷移代碼搬入資料' }).last();
    };

    let sheet = await open();
    await sheet.locator('[data-el="code"]').fill(firstCode);
    await sheet.locator('[data-el="go"]').click();
    await expect(page.getByText('遷移代碼無效、已使用或已過期')).toBeVisible({ timeout: 15000 });
    expect(await amounts(target)).toEqual([]);

    await sheet.locator('[data-el="code"]').fill(secondCode.toLowerCase());
    await sheet.locator('[data-el="go"]').click();
    await expect(sheet.locator('[data-el="summary"]')).toContainText('新增 1', { timeout: 20000 });
    expect(await amounts(target)).toEqual([5555]);
  });
});
