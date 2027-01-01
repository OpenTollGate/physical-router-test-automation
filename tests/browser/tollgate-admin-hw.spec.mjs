/**
 * tollgate-admin-hw.spec.mjs
 *
 * Hardware smoke for the admin board served on :8090 (TollGate brand at
 * root path). Logs in with the router root password via ubus session.login
 * and asserts the dashboard shell renders.
 *
 * Requires the admin build + rpcd plugin installed (see deployment-kit and the
 * portal repo's packaging/files/etc/uci-defaults/92-tollgate-admin-setup).
 *
 *   ROUTER_IP=192.168.1.1 ROUTER_PASSWORD=... npx playwright test \
 *     --config tests/browser/tollgate-admin-hw.config.mjs
 */
import { test, expect } from '@playwright/test';

const ROUTER_PASSWORD = process.env.ROUTER_PASSWORD;
const OWNER_EXPECTED = process.env.OWNER_PAYOUT_EXPECT_SET;
const OWNER_ACCEPTANCE = OWNER_EXPECTED === '0' || OWNER_EXPECTED === '1';

test('admin board: login and owner setup gate or dashboard render', async ({ page }) => {
  test.skip(process.env.OWNER_PAYOUT_FIRST_RUN === '1', 'NOT VERIFIED: first-run fixture uses the pre-auth gate check');
  test.skip(!ROUTER_PASSWORD, 'NOT VERIFIED: inject reserved-router credentials at runtime');
  const errors = [];
  page.on('pageerror', (e) => errors.push(String(e)));

  await page.goto('./', { waitUntil: 'domcontentloaded', timeout: 30000 });

  await page.waitForSelector('input#password', { timeout: 30000 });
  await page.fill('input#username', 'root');
  await page.fill('input#password', ROUTER_PASSWORD);
  await page.click('button[type="submit"]');

  if (OWNER_ACCEPTANCE && OWNER_EXPECTED === '0') {
    await expect(page.getByRole('heading', { name: 'Owner payout setup required' })).toBeVisible();
    await expect(page.locator('.app-nav')).toHaveCount(0);
    // Direct routes and reload must not bypass the forced upgraded-router gate.
    for (const route of ['', 'settings', 'wallet']) {
      await page.goto(`./#/${route}`, { waitUntil: 'domcontentloaded' });
      await page.reload({ waitUntil: 'domcontentloaded' });
      await expect(page.getByRole('heading', { name: 'Owner payout setup required' })).toBeVisible();
      await expect(page.locator('.app-nav')).toHaveCount(0);
    }
    await page.getByRole('button', { name: 'Save and continue' }).click();
    await expect(page.locator('.error-text')).toContainText("Enter the owner's Lightning address");
    await page.screenshot({ path: test.info().outputPath('owner-payout-gate.png'), fullPage: true });
    expect(errors).toEqual([]);
    return;
  }

  await page.waitForSelector('.app-header', { timeout: 30000 });
  await expect(page.locator('.app-header')).toBeVisible();
  await expect(page.locator('.app-nav')).toBeVisible();

  await page.screenshot({ path: 'test-results/tollgate-admin-hw.png', fullPage: true });
  expect(errors, `page errors:\n${errors.join('\n')}`).toEqual([]);
});

// A fresh package fixture is intentionally not completed: choosing root/WiFi
// credentials would mutate access and could strand a human tester.
test('admin board: first-run owner field cannot be bypassed', async ({ page }) => {
  test.skip(process.env.OWNER_PAYOUT_FIRST_RUN !== '1', 'NOT VERIFIED: requires reserved first-run fixture');
  for (const route of ['', 'settings', 'wallet']) {
    await page.goto(`./#/${route}`, { waitUntil: 'domcontentloaded' });
    await expect(page.locator('#provisional-password-choice')).toBeVisible();
    await expect(page.locator('#owner-lightning-address')).toBeVisible();
    await expect(page.locator('#new-password')).toBeVisible();
    await expect(page.locator('#wifi-passphrase')).toBeVisible();
    await expect(page.locator('.app-nav')).toHaveCount(0);
  }
  await page.screenshot({ path: test.info().outputPath('owner-payout-first-run.png'), fullPage: true });
});
