/**
 * TollGate operator-identity copy on a real router.
 *
 * Verifies what a user sees in a browser after a deployment:
 *   1. the guest portal footer says "Run by a c08r4d0r — a shared pseudonym
 *      for TollGate operators. From cobrador, Spanish and Portuguese for
 *      "fee collector"." (not just that the string is in a bundle);
 *   2. the admin board Settings page exposes an editable Operator token field
 *      with the shared-pseudonym help text, a live private-SSID preview, and a
 *      reset-to-default control.
 *
 * Run from a host that can reach the router's management interface:
 *   ROUTER_IP=192.168.98.1 ROUTER_PASSWORD=... npx playwright test \
 *     --config tests/browser/tollgate-operator-identity.config.mjs
 */
import { test, expect } from '@playwright/test';

const ROUTER_IP = process.env.ROUTER_IP || '192.168.1.1';
const PORTAL_PORT = process.env.PORTAL_PORT || '2051';
const PORTAL = `http://${ROUTER_IP}:${PORTAL_PORT}`;
const ADMIN = process.env.ADMIN_URL || `https://${ROUTER_IP}/`;
const ADMIN_PASSWORD = process.env.ROUTER_PASSWORD || 'password';

async function loginIfNeeded(page) {
  await page.goto(ADMIN, { waitUntil: 'domcontentloaded', timeout: 30000 });
  // The admin SPA hydrates after DOMContentLoaded: wait until either the login
  // form or the already-authenticated shell has rendered.
  await page.waitForSelector('input#password, .app-header', { timeout: 30000 });
  if (await page.locator('input#password').count()) {
    await page.fill('input#username', 'root');
    await page.fill('input#password', ADMIN_PASSWORD);
    await page.click('button[type="submit"]');
  }
  await page.waitForSelector('.app-header', { timeout: 30000 });
}

test('guest portal footer explains a c08r4d0r as the shared operator pseudonym', async ({ page }) => {
  const errors = [];
  page.on('pageerror', (e) => errors.push(String(e)));

  await page.goto(`${PORTAL}/splash.html`, { waitUntil: 'domcontentloaded', timeout: 30000 });
  const footerLine = page.locator('.tollgate-captive-portal-operator');
  await expect(footerLine).toBeVisible({ timeout: 30000 });
  await expect(footerLine).toContainText('Run by a c08r4d0r');
  await expect(footerLine).toContainText('shared pseudonym for TollGate operators');
  await expect(footerLine).toContainText('cobrador');
  await expect(footerLine).toContainText('Spanish and Portuguese');
  await expect(footerLine).toContainText('fee collector');
  expect(errors, `page errors:\n${errors.join('\n')}`).toEqual([]);
});

test('admin Settings lets the operator edit the token and explains the shared pseudonym', async ({ page }) => {
  const errors = [];
  page.on('pageerror', (e) => errors.push(String(e)));

  await loginIfNeeded(page);
  await page.goto(`${ADMIN}#/settings`, { waitUntil: 'domcontentloaded', timeout: 30000 });
  await expect(page.locator('.card-title').filter({ hasText: /^WiFi Names$/ })).toBeVisible({ timeout: 30000 });

  const operator = page.locator('#field-private_ssid_operator');
  await expect(operator).toBeVisible();
  await expect(operator).toBeEditable();
  await expect(page.getByText(/All TollGate operators share c08r4d0r/)).toBeVisible();
  await expect(page.getByText('Derived WiFi names')).toBeVisible();
  await expect(page.getByText(/Private-c08r4d0r-/)).toBeVisible();

  await operator.fill('Archipelago');
  await expect(page.getByText(/Private-Archipelago-/)).toBeVisible();
  await expect(page.getByTestId('operator-reset')).toBeVisible();

  await page.getByTestId('operator-reset').click();
  await expect(operator).toHaveValue('c08r4d0r');
  await expect(page.getByText(/Private-c08r4d0r-/)).toBeVisible();
  expect(errors, `page errors:\n${errors.join('\n')}`).toEqual([]);
});
