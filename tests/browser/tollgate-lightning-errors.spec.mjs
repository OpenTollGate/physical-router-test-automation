/**
 * TollGate Lightning error handling + mint filtering — labgrid/manual proof.
 *
 * Runs against a TollGate router whose accepted_mints are four controlled stub
 * mints served by scripts/bench/lightning_mint_stub.py:
 *
 *   MINT_STUB_ORIGIN/healthy  -> keysets OK, quote OK
 *   MINT_STUB_ORIGIN/fail400  -> keysets OK, quote 400
 *   MINT_STUB_ORIGIN/fail429  -> keysets OK, quote 429
 *   MINT_STUB_ORIGIN/recover  -> keysets OK, quote OK
 *
 * Start from a clean tollgate-wrt state (clear quotes.json and restart) so all
 * four mints are initially advertised.
 *
 * Run from a host that can reach the router portal (:2051) and backend (:2121):
 *   ROUTER_IP=192.168.50.160 PORTAL_PORT=12051 \
 *   npx playwright test --config tests/browser/tollgate-lightning-errors.config.mjs
 *
 * Video is recorded for every test under PLAYWRIGHT_OUTPUT_DIR (default
 * test-results/tollgate-lightning-errors).
 */
import { test, expect } from '@playwright/test';

const ROUTER_IP = process.env.ROUTER_IP || '192.168.1.1';
const PORTAL_PORT = process.env.PORTAL_PORT || '2051';
const PORTAL = `http://${ROUTER_IP}:${PORTAL_PORT}`;
const API = `http://${ROUTER_IP}:2121`;
const HYDRATE_TIMEOUT = 30000;

test.describe.configure({ mode: 'serial' });

async function advertisement(request) {
  const resp = await request.get(`${API}/`);
  expect(resp.ok(), `GET ${API}/ failed`).toBeTruthy();
  const data = await resp.json();
  expect(data.kind, 'router is in degraded mode (no reachable mints)').toBe(10021);
  return data;
}

function advertisedMintUrls(ad) {
  return (ad.tags || []).filter((t) => t[0] === 'price_per_step').map((t) => t[4]);
}

async function openLightning(page) {
  await page.goto(`${PORTAL}/splash.html`, { waitUntil: 'domcontentloaded', timeout: HYDRATE_TIMEOUT });
  const tab = page.locator('#tab-lightning');
  await tab.waitFor({ state: 'visible', timeout: HYDRATE_TIMEOUT });
  await expect(tab).toHaveAttribute('data-disabled', 'false', { timeout: HYDRATE_TIMEOUT });
  await tab.click();
  await page.waitForSelector('#lightning-unit-amount', { timeout: HYDRATE_TIMEOUT });
}

async function selectMint(page, suffix) {
  const option = page.locator('.tollgate-captive-portal-method-options button', { hasText: suffix });
  await option.waitFor({ state: 'visible', timeout: HYDRATE_TIMEOUT });
  await option.click();
}

async function requestInvoiceFromUI(page, suffix) {
  await openLightning(page);
  await selectMint(page, suffix);
  await page.locator('.tollgate-captive-portal-method-submit button').click();
}

async function waitForErrorCode(page, code) {
  const error = page.locator('.status.error');
  await error.waitFor({ state: 'visible', timeout: HYDRATE_TIMEOUT });
  await expect(error.locator('.status-code'), `expected error ${code}`).toHaveText(`#${code}`, {
    timeout: HYDRATE_TIMEOUT,
  });
  return error;
}

test('1. initial advertisement offers all four stub mints', async ({ page, request }) => {
  const ad = await advertisement(request);
  const urls = advertisedMintUrls(ad);
  for (const suffix of ['/healthy', '/fail400', '/fail429', '/recover']) {
    expect(urls.some((u) => u.endsWith(suffix)), `advertisement missing ${suffix}: ${urls}`).toBeTruthy();
  }

  await openLightning(page);
  for (const suffix of ['healthy', 'fail400', 'fail429', 'recover']) {
    await expect(
      page.locator('.tollgate-captive-portal-method-options button', { hasText: suffix })
    ).toBeVisible();
  }
});

test('2. failing (400) mint shows LN005, not generic LN003, and is filtered out', async ({ page, request }) => {
  await requestInvoiceFromUI(page, 'fail400');

  const error = await waitForErrorCode(page, 'LN005');
  await expect(error.locator('.status-label')).toHaveText('Mint could not create invoice');
  await expect(error.locator('.status-message')).toContainText('could not create a Lightning invoice');
  await expect(page.locator('.status.error')).not.toContainText('#LN003');

  const after = advertisedMintUrls(await advertisement(request));
  expect(after.some((u) => u.endsWith('/fail400')), `failing mint still advertised: ${after}`).toBeFalsy();
  expect(after.some((u) => u.endsWith('/healthy')), `healthy mint lost: ${after}`).toBeTruthy();

  await openLightning(page);
  await expect(
    page.locator('.tollgate-captive-portal-method-options button', { hasText: 'fail400' })
  ).toHaveCount(0);
  await expect(
    page.locator('.tollgate-captive-portal-method-options button', { hasText: 'healthy' })
  ).toBeVisible();
});

test('3. rate-limited (429) mint shows LN006 and is filtered out', async ({ page, request }) => {
  test.setTimeout(120000);
  await requestInvoiceFromUI(page, 'fail429');

  const error = await waitForErrorCode(page, 'LN006');
  await expect(error.locator('.status-label')).toHaveText('Mint is rate limiting requests');
  await expect(error.locator('.status-message')).toContainText('rate-limiting invoice requests');
  await expect(page.locator('.status.error')).not.toContainText('#LN003');

  const after = advertisedMintUrls(await advertisement(request));
  expect(after.some((u) => u.endsWith('/fail429')), `rate-limited mint still advertised: ${after}`).toBeFalsy();
  expect(after.some((u) => u.endsWith('/healthy')), `healthy mint lost: ${after}`).toBeTruthy();
  await openLightning(page);
  await expect(
    page.locator('.tollgate-captive-portal-method-options button', { hasText: 'fail429' })
  ).toHaveCount(0);
});

test('4. healthy mint still generates an invoice and Copy works over HTTP', async ({ page, request }) => {
  await requestInvoiceFromUI(page, 'healthy');

  const invoiceActions = page.locator('.tollgate-captive-portal-method-invoice-actions');
  await invoiceActions.waitFor({ state: 'visible', timeout: HYDRATE_TIMEOUT });
  await expect(invoiceActions.locator('button')).toHaveText('Copy');

  const copyButton = invoiceActions.locator('button');
  await copyButton.click();
  await expect(copyButton).toHaveText('Copied!');

  const ad = await advertisement(request);
  expect(advertisedMintUrls(ad).some((u) => u.endsWith('/healthy'))).toBeTruthy();
});

test('5. quote-table backpressure shows LN007 with unpaid-invoice guidance', async ({ page }) => {
  test.setTimeout(180000);
  // Test 4 already created one unpaid healthy quote. Create two more (three
  // active quotes for this client), then a fourth request hits quote-table-full.
  for (let i = 0; i < 2; i++) {
    await page.waitForTimeout(11000); // per-client quota token (6/min)
    await requestInvoiceFromUI(page, 'healthy');
    await page.locator('.tollgate-captive-portal-method-invoice-actions').waitFor({
      state: 'visible',
      timeout: HYDRATE_TIMEOUT,
    });
    await page.locator('.tollgate-captive-portal-method-invoice-header button').click();
    await page.waitForSelector('.tollgate-captive-portal-method-submit button', { timeout: HYDRATE_TIMEOUT });
  }

  await page.waitForTimeout(11000);
  const submit = page.locator('.tollgate-captive-portal-method-submit button');
  await submit.waitFor({ state: 'visible', timeout: HYDRATE_TIMEOUT });
  await submit.click();

  const error = await waitForErrorCode(page, 'LN007');
  await expect(error.locator('.status-label')).toHaveText('Too many unpaid invoices');
  await expect(error.locator('.status-message')).toContainText('unpaid invoices');
  await expect(page.locator('.status.error')).not.toContainText('#LN003');
});
