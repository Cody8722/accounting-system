import { test, expect } from '@playwright/test';
import { genUser, apiRegister, loginV2, authToken, BACKEND } from './helpers.js';
import { sampleJpeg } from '../../fixtures/exifJpeg.js';

/**
 * v2 地點與照片 EXIF（路線圖 2f）。
 * - 「我的 → 記帳時記錄位置」預設關閉；打開後記一筆會帶定位座標，關掉就不帶。
 * - 選一張帶 EXIF 的照片：日期預填成拍攝日、記錄座標用照片的、照片存下相機型號。
 * 定位用 Playwright 模擬（permissions＋geolocation），不靠真的 GPS。
 * 獨立 describe、自有帳號；同 spec 內串行。桌面外殼。
 */
test.describe('v2 地點與照片 EXIF', () => {
  const user = genUser();
  test.use({ permissions: ['geolocation'], geolocation: { latitude: 22.6273, longitude: 120.3014, accuracy: 30 } });

  test.beforeAll(async () => { await apiRegister(user); });
  test.beforeEach(async ({ page }) => { await loginV2(page, user); });

  const ymd = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;

  async function records(page) {
    const token = await authToken(page);
    const res = await fetch(`${BACKEND}/admin/api/accounting/records?limit=200`, { headers: { Authorization: `Bearer ${token}` } });
    return (await res.json()).records;
  }

  /** 開記一筆（桌面）；回傳彈窗 locator */
  async function openAddDialog(page) {
    await page.click('[data-nav="ledger"]');
    await page.waitForSelector('.desktop-main [data-type="all"]', { timeout: 10000 });
    await page.click('[data-el="add"]');
    const dlg = page.locator('.overlay.center');
    await dlg.locator('[data-el="save"]').waitFor({ timeout: 10000 });
    return dlg;
  }

  /** 在已開的記一筆彈窗記一筆收入到銀行並存檔 */
  async function fillIncomeAndSave(page, dlg, amount) {
    await dlg.locator('[data-el="incBtn"]').click();
    await dlg.locator('[data-el="amountInput"]').fill(amount);
    await dlg.locator('[data-leaf="薪資"]').click();
    await dlg.locator('[data-location="bank"]').first().click();
    await dlg.locator('[data-el="save"]').click();
    await page.waitForSelector('.overlay.center', { state: 'detached', timeout: 10000 });
  }

  async function addIncome(page, amount) {
    await fillIncomeAndSave(page, await openAddDialog(page), amount);
  }

  async function toggleGeo(page, expected) {
    await page.click('[data-nav="settings"]');
    const status = page.locator('[data-el="geo-status"]');
    await page.click('[data-act="geo"]');
    await expect(status).toHaveText(expected, { timeout: 15000 });
  }

  test('打開「記帳時記錄位置」→ 記一筆帶定位座標；關掉後不帶', async ({ page }) => {
    await page.click('[data-nav="settings"]');
    await expect(page.locator('[data-el="geo-status"]')).toHaveText('關');
    await toggleGeo(page, '開');

    await addIncome(page, '4321');
    await expect.poll(async () => {
      const rec = (await records(page)).find((r) => r.amount === 4321);
      return rec && rec.geo ? rec.geo.source : null;
    }, { timeout: 10000 }).toBe('gps');
    const withGeo = (await records(page)).find((r) => r.amount === 4321);
    expect(withGeo.geo.lat).toBeCloseTo(22.6273, 4);
    expect(withGeo.geo.lon).toBeCloseTo(120.3014, 4);
    expect(withGeo.location).toBe('bank');

    await toggleGeo(page, '關');
    await addIncome(page, '4322');
    const noGeo = (await records(page)).find((r) => r.amount === 4322);
    expect(noGeo).toBeTruthy();
    expect(noGeo.geo).toBeUndefined();
  });

  test('照片帶 EXIF：日期預填成拍攝日、座標用照片的、照片存相機型號', async ({ page }) => {
    const shot = new Date();
    shot.setDate(shot.getDate() - 1);
    const day = ymd(shot);
    const jpeg = sampleJpeg({ takenAt: `${day.replace(/-/g, ':')} 09:15:30`, offset: null, model: 'Pixel 9' });

    const dlg = await openAddDialog(page);
    await dlg.locator('[data-el="photoFile"]').setInputFiles({ name: 'receipt.jpg', mimeType: 'image/jpeg', buffer: Buffer.from(jpeg) });
    await expect(dlg.locator('[data-photo-view]')).toHaveCount(1, { timeout: 10000 });
    await expect(dlg.locator('[data-el="date"]')).toHaveValue(day, { timeout: 10000 });
    await fillIncomeAndSave(page, dlg, '5678');

    let rec;
    await expect.poll(async () => {
      rec = (await records(page)).find((r) => r.amount === 5678);
      return rec && rec.photos && rec.photos.length;
    }, { timeout: 10000 }).toBe(1);
    expect(rec.date).toBe(day);
    expect(rec.geo.source).toBe('exif');
    expect(rec.geo.lat).toBeCloseTo(25.0337, 3);
    expect(rec.photos[0].exif.model).toBe('Pixel 9');
    expect(rec.photos[0].exif.taken_at).toBe(`${day}T09:15:30`);
    const occurred = new Date(rec.occurred_at.$date || rec.occurred_at);
    expect(occurred.getHours()).toBe(9);
    expect(occurred.getMinutes()).toBe(15);
  });
});
