import { readFileSync } from 'node:fs';
import { test, expect } from '@playwright/test';
import { genUser, apiRegister, loginV2 } from './helpers.js';

/**
 * 「在家直連」（只有 APK 有）：用假的 window.Capacitor 模擬殼的 HomeNetwork 外掛，驗證
 * 「我的」的設定畫面，以及殼內建的錯誤頁（mobile/www/error.html）。
 * 真正的選路在 HomeProxy.java，由 Gradle 的單元測試涵蓋。
 */
const HOME_IP = '192.168.1.50';
const APP_URL = 'https://ubuntu-server.tail886591.ts.net/';
const ERROR_URL = 'https://localhost/error.html';

/** 注入假外掛：只有 HOME_IP 連得到；非私有網段比照原生端拒絕 */
function fakeShell(page, { address = '', supported = true } = {}) {
  return page.addInitScript(({ homeIp, initial, ok }) => {
    let current = initial;
    window.Capacitor = {
      isNativePlatform: () => true,
      Plugins: {
        HomeNetwork: {
          status: async () => ({ supported: ok, address: current, route: current ? 'home' : 'none' }),
          save: async ({ address: next }) => {
            if (next && !/^(192\.168|10)\./.test(next)) throw new Error('請填家裡區網的 IP，例如 192.168.1.10');
            current = next;
            return { address: next, reachable: next === homeIp };
          },
        },
      },
    };
  }, { homeIp: HOME_IP, initial: address, ok: supported });
}

test.describe('v2 在家直連：設定畫面', () => {
  const user = genUser();
  test.beforeAll(async () => { await apiRegister(user); });
  test.beforeEach(async ({ page }) => { await loginV2(page, user); });

  async function openSettings(page) {
    await page.reload(); // 讓注入的假外掛生效
    await page.click('[data-nav="settings"]');
    await page.locator('[data-act="geo"]').waitFor({ timeout: 15000 });
  }

  test('瀏覽器裡不顯示', async ({ page }) => {
    await openSettings(page);
    await expect(page.locator('[data-act="home"]')).toHaveCount(0);
  });

  test('填 IP、連不到時說明、填錯被擋、關閉', async ({ page }) => {
    await fakeShell(page);
    await openSettings(page);
    const status = page.locator('[data-el="home-status"]');
    await expect(status).toHaveText('關');
    await page.click('[data-act="home"]');
    const sheet = page.locator('.overlay').filter({ hasText: '儲存並測試' });
    const input = sheet.locator('[data-el="address"]'), result = sheet.locator('[data-el="result"]');
    await expect(sheet.locator('[data-el="off"]')).toBeHidden();

    await input.fill('8.8.8.8');
    await sheet.locator('[data-el="go"]').click();
    await expect(result).toContainText('請填家裡區網的 IP');
    await expect(status).toHaveText('關');

    await input.fill('192.168.1.99');
    await sheet.locator('[data-el="go"]').click();
    await expect(result).toContainText('現在連不到這個 IP');

    await input.fill(HOME_IP);
    await sheet.locator('[data-el="go"]').click();
    await expect(result).toContainText('連上了');
    await expect(status).toHaveText('開');

    await sheet.locator('[data-el="off"]').click();
    await expect(result).toContainText('已關閉');
    await expect(status).toHaveText('關');
    await expect(input).toHaveValue('');
  });
});

test.describe('殼的錯誤頁', () => {
  let opened;
  test.beforeEach(async ({ page }) => {
    opened = 0;
    const html = readFileSync(new URL('../../../../mobile/www/error.html', import.meta.url), 'utf-8');
    await page.route(ERROR_URL, (r) => r.fulfill({ contentType: 'text/html; charset=utf-8', body: html }));
    await page.route(`${APP_URL}**`, (r) => { opened += 1; return r.fulfill({ contentType: 'text/html; charset=utf-8', body: '<h1>記帳網頁</h1>' }); });
  });

  test('沒設定過：填對 IP 後直接開啟記帳', async ({ page }) => {
    await fakeShell(page);
    await page.goto(ERROR_URL);
    await page.fill('#ip', '192.168.1.99');
    await page.click('button[type="submit"]');
    await expect(page.locator('#msg')).toContainText('現在連不到這個 IP');
    expect(opened).toBe(0);
    await page.fill('#ip', HOME_IP);
    await page.click('button[type="submit"]');
    await expect(page.getByText('記帳網頁')).toBeVisible();
  });

  test('設定過：自動重試一次，再失敗就停在錯誤頁', async ({ page }) => {
    await fakeShell(page, { address: HOME_IP });
    await page.goto(ERROR_URL, { waitUntil: 'commit' });
    await expect(page.getByText('記帳網頁')).toBeVisible();
    await page.goto(ERROR_URL);
    await expect(page.locator('#ip')).toHaveValue(HOME_IP);
    await page.waitForTimeout(500);
    expect(opened).toBe(1);
    await expect(page.getByText('連不到記帳伺服器')).toBeVisible();
  });

  test('WebView 太舊：不顯示填 IP 的表單，仍可重試', async ({ page }) => {
    await fakeShell(page, { supported: false });
    await page.goto(ERROR_URL);
    await expect(page.locator('#home')).toBeHidden();
    await expect(page.getByRole('link', { name: '重試' })).toBeVisible();
  });
});
