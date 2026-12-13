import { test, expect } from '@playwright/test';
import { genUser, apiRegister, loginV2, authToken, BACKEND } from './helpers.js';

/**
 * v2 欠款：我欠別人／別人欠我。
 * 還款記一筆到指定錢包與銀行／現金、可改分類；借出可同時記「借出」支出；
 * 手機帳本餘額條顯示「可用」與「待還」，點待還開欠款清單。
 * 獨立 describe、自有帳號；同 spec 內串行。
 */
test.describe('v2 欠款', () => {
  const user = genUser();
  test.beforeAll(async () => { await apiRegister(user); });

  const today = () => {
    const d = new Date();
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
  };

  async function api(page, path, init = {}) {
    const token = await authToken(page);
    const res = await fetch(`${BACKEND}${path}`, {
      ...init,
      headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
    });
    return res.json();
  }

  /** 建錢包並入帳銀行 5000；回傳錢包 id */
  async function walletWithBank(page, name) {
    const w = await api(page, '/admin/api/wallets', { method: 'POST', body: JSON.stringify({ name }) });
    await api(page, '/admin/api/accounting/records', {
      method: 'POST',
      body: JSON.stringify({ type: 'income', amount: 5000, category: '薪水', date: today(), location: 'bank', wallet_id: w.id }),
    });
    return w.id;
  }

  const top = (page) => page.locator('.overlay').last();

  async function openDebtsFromSettings(page) {
    await page.click('[data-nav="settings"]');
    await page.click('[data-act="debts"]');
    await expect(top(page)).toContainText('欠款', { timeout: 10000 });
  }

  test('我欠別人：新增 → 還款改記「晚餐」、從銀行付 → 結清，帳本記錄帶錢包與位置', async ({ page }) => {
    await loginV2(page, user);
    const walletId = await walletWithBank(page, '欠款E2E-A');
    await openDebtsFromSettings(page);

    await top(page).locator('[data-el="add"]').click();
    await top(page).locator('[data-el="person"]').fill('小明');
    await top(page).locator('[data-el="amount"]').fill('300');
    await top(page).locator('[data-el="reason"]').fill('代墊晚餐');
    await top(page).locator('[data-el="save"]').click();
    await expect(top(page)).toContainText('小明', { timeout: 10000 });
    await expect(top(page).locator('[data-el="sum"]')).toContainText('300');

    await top(page).locator('[data-debt]').filter({ hasText: '小明' }).click();
    await top(page).locator('[data-el="repay"]').click();
    await top(page).locator(`[data-wallet="${walletId}"]`).click();
    await top(page).locator('[data-location="bank"]').click();
    await top(page).locator('[data-el="category"]').selectOption('晚餐');
    await top(page).locator('[data-el="save"]').click();
    await expect(page.getByText('已還款，這筆已結清')).toBeVisible({ timeout: 10000 });

    const debts = await api(page, '/admin/api/debts?type=borrowed&show_settled=true');
    const d = debts.find((x) => x.person === '小明');
    expect(d.is_settled).toBe(true);
    const { records } = await api(page, '/admin/api/accounting/records?limit=200');
    const rec = records.find((r) => r.category === '晚餐' && r.amount === 300);
    expect(rec).toBeTruthy();
    expect(rec.type).toBe('expense');
    expect(rec.location).toBe('bank');
    expect(rec.wallet_id && (rec.wallet_id.$oid || rec.wallet_id)).toBe(walletId);
  });

  test('別人欠我：勾「錢從錢包付出」→ 帳本多一筆「借出」支出', async ({ page }) => {
    await loginV2(page, user);
    const walletId = await walletWithBank(page, '欠款E2E-B');
    await openDebtsFromSettings(page);

    await top(page).locator('[data-tab="lent"]').click();
    await top(page).locator('[data-el="add"]').click();
    await top(page).locator('[data-el="person"]').fill('阿美');
    await top(page).locator('[data-el="amount"]').fill('200');
    await expect(top(page).locator('[data-el="flow"]')).toBeChecked();
    await top(page).locator(`[data-wallet="${walletId}"]`).click();
    await top(page).locator('[data-location="bank"]').click();
    await top(page).locator('[data-el="save"]').click();
    await expect(top(page)).toContainText('阿美', { timeout: 10000 });

    const { records } = await api(page, '/admin/api/accounting/records?limit=200');
    const rec = records.find((r) => r.category === '借出' && r.amount === 200);
    expect(rec).toBeTruthy();
    expect(rec.type).toBe('expense');
    expect(rec.location).toBe('bank');
  });

  test('手機帳本：餘額條顯示「可用」與「待還」，點待還開欠款清單', async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await loginV2(page, user);
    await walletWithBank(page, '欠款E2E-C');
    await api(page, '/admin/api/debts', {
      method: 'POST',
      body: JSON.stringify({ debt_type: 'borrowed', person: '老王', amount: 150, date: today() }),
    });
    // 資料是從 API 建的，App 不知道；手機登入後預設就停在帳本，點同一個分頁不會重畫，所以重新載入
    await page.reload({ waitUntil: 'domcontentloaded' });
    await page.waitForSelector('.tabbar', { timeout: 20000 });
    await page.click('[data-nav="ledger"]');
    const payPill = page.locator('[data-open-debts="borrowed"]');
    await expect(payPill).toContainText('150', { timeout: 15000 });
    await expect(page.locator('[data-el="available"]')).toBeVisible();
    await payPill.click();
    await expect(top(page)).toContainText('老王', { timeout: 10000 });
  });
});
