import { test, expect } from '@playwright/test';
import { genUser, apiRegister, loginV2 } from './helpers.js';

/**
 * Android App 的返回鍵（只有 APK 有）：殼（MainActivity.java）收到返回鍵時呼叫 window.__appBack()，
 * 回 true＝網頁處理掉了（關視窗、回上一層），回 false＝沒有東西可關，由殼把 App 退到背景。
 * 這裡直接呼叫 __appBack() 模擬返回鍵。手機外殼為主；獨立帳號；同 spec 內串行。
 */
test.describe('v2 返回鍵', () => {
  const user = genUser();
  test.use({ viewport: { width: 390, height: 844 } });
  test.beforeAll(async () => { await apiRegister(user); });
  test.beforeEach(async ({ page }) => { await loginV2(page, user); });

  const back = (page) => page.evaluate(() => window.__appBack());
  const confirmBox = (page) => page.locator('.overlay.center', { hasText: '還沒儲存' });

  test('在帳本且沒開視窗：不攔，交給 App 退到背景；其他分頁先回帳本', async ({ page }) => {
    expect(await back(page)).toBe(false);

    await page.click('[data-nav="settings"]');
    await page.locator('[data-act="geo"]').waitFor({ timeout: 10000 });
    expect(await back(page)).toBe(true);
    await expect(page.locator('.tabbar [data-nav="ledger"]')).toHaveClass(/active/);
    expect(await back(page)).toBe(false);
  });

  test('一次只關最上面的視窗', async ({ page }) => {
    await page.click('[data-el="fab"]');
    await page.click('[data-more]');
    await expect(page.locator('.overlay')).toHaveCount(1);

    expect(await back(page)).toBe(true);
    await expect(page.locator('.overlay')).toHaveCount(0);
    await expect(page.locator('.add-screen')).toBeVisible();

    // 沒填內容：直接關，不多問
    expect(await back(page)).toBe(true);
    await expect(page.locator('.add-screen')).toHaveCount(0);
  });

  test('記一筆已經填了內容：先問，返回或取消都留在原畫面，按放棄才關', async ({ page }) => {
    await page.click('[data-el="fab"]');
    await page.locator('.add-screen [data-digit="7"]').click();

    expect(await back(page)).toBe(true);
    await expect(confirmBox(page)).toBeVisible();
    // 再按一次返回＝關掉詢問，內容還在
    expect(await back(page)).toBe(true);
    await expect(confirmBox(page)).toHaveCount(0);
    await expect(page.locator('.add-screen [data-el="amount"]')).toHaveText('7');

    await back(page);
    await confirmBox(page).locator('[data-act="ok"]').click();
    await expect(page.locator('.add-screen')).toHaveCount(0);
  });

  test('電腦外殼（平板）的記一筆也能用返回關閉', async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: 800 });
    await page.click('.sidebar [data-el="add"]');
    await expect(page.locator('.overlay [data-el="amountInput"]')).toBeVisible();
    expect(await back(page)).toBe(true);
    await expect(page.locator('.overlay')).toHaveCount(0);
  });

  test('不能隨便關的視窗（遷移代碼）：返回鍵不關，也不離開', async ({ page }) => {
    await page.evaluate(async () => {
      const { showMigrationCode } = await import(new URL('./js/migration.js', document.baseURI).href);
      showMigrationCode('TEST-CODE');
    });
    expect(await back(page)).toBe(true);
    await expect(page.locator('.overlay', { hasText: 'TEST-CODE' })).toBeVisible();
  });

  test('鎖定模式：連按兩次返回才解鎖，途中不離開', async ({ page }) => {
    await page.evaluate(async () => {
      const { engageLock } = await import(new URL('./js/lock.js', document.baseURI).href);
      engageLock({ categories: ['午餐'] });
    });
    const badge = page.locator('[data-el="lockBadge"]');
    await expect(badge).toBeVisible();
    // 兩次要在 1.5 秒內，同一次 evaluate 連按
    const results = await page.evaluate(() => {
      const first = window.__appBack();
      const stillLocked = !!document.querySelector('[data-el="lockBadge"]');
      return { first, stillLocked, second: window.__appBack() };
    });
    expect(results).toEqual({ first: true, stillLocked: true, second: true });
    await expect(badge).toHaveCount(0);
    expect(await back(page)).toBe(false);
  });
});
