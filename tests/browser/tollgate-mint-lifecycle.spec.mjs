/**
 * Closing-mint lifecycle acceptance tests (module PR #1324 + portal PR #109).
 *
 * Router precondition: accepted_mints contains three controlled stub prefixes:
 *   MINT_STUB_ORIGIN/healthy      -> keysets 200, /v1/info enabled, quote OK
 *   MINT_STUB_ORIGIN/closing      -> keysets 200, /v1/info NUT-04/05 disabled,
 *                                    quote 400 "This mint is closing..."
 *                                    (proactive detection: excluded at startup)
 *   MINT_STUB_ORIGIN/closingquote -> keysets 200, /v1/info enabled, quote 400
 *                                    closing (late refusal path: advertised
 *                                    until the first invoice attempt)
 * Start from clean router state (clear quotes/wallet + restart) so startup
 * probes run against all three.
 */
import { test, expect } from '@playwright/test';
import { execFileSync } from 'node:child_process';

const ROUTER_IP = process.env.ROUTER_IP || '192.168.1.1';
const PORTAL_PORT = process.env.PORTAL_PORT || '2051';
const ROUTER_PASSWORD = process.env.ROUTER_PASSWORD || '';
const STUB_ORIGIN = (process.env.MINT_STUB_ORIGIN || 'http://192.168.97.201:18085').replace(/\/$/, '');
const HEALTHY_URL = `${STUB_ORIGIN}/healthy`;
const CLOSING_URL = `${STUB_ORIGIN}/closing`;
const CLOSING_QUOTE_URL = `${STUB_ORIGIN}/closingquote`;
const PORTAL = `http://${ROUTER_IP}:${PORTAL_PORT}`;
const API = `http://${ROUTER_IP}:2121`;
const HYDRATE_TIMEOUT = 30000;
const QUOTE_TIMEOUT = 60000;

test.describe.configure({ mode: 'serial' });

function mintLabel(url) {
  return url.replace(/^https?:\/\//, '').replace(/\/$/, '');
}

function sshRouter(cmd) {
  if (!ROUTER_PASSWORD) throw new Error('ROUTER_PASSWORD required for SSH-backed closing lifecycle checks');
  return execFileSync('sshpass', [
    '-p', ROUTER_PASSWORD,
    'ssh', '-o', 'StrictHostKeyChecking=no', '-o', 'UserKnownHostsFile=/dev/null',
    '-o', 'ConnectTimeout=10',
    `root@${ROUTER_IP}`, cmd,
  ], { encoding: 'utf8', timeout: 45000, stdio: ['ignore', 'pipe', 'pipe'] });
}

async function advertisement(request) {
  const resp = await request.get(`${API}/`);
  expect(resp.ok(), `GET ${API}/ failed`).toBeTruthy();
  return resp.json();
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

function mintOption(page, url) {
  // Exact label match (not substring): /closing must not match /closingquote.
  const label = mintLabel(url);
  return page.locator('.tollgate-captive-portal-method-options button').filter({
    has: page.getByText(label, { exact: true }),
  });
}

test('1. proactive /v1/info closing mint is excluded at startup; healthy and late-closing offered', async ({ page, request }) => {
  const ad = await advertisement(request);
  expect(ad.kind, `router not in full mode: ${JSON.stringify(ad).slice(0, 300)}`).toBe(10021);
  const urls = advertisedMintUrls(ad);
  expect(urls, `advertisement: ${urls}`).toContain(HEALTHY_URL);
  expect(urls, `closingquote should be offered before its quote fails: ${urls}`).toContain(CLOSING_QUOTE_URL);
  expect(urls, `proactively detected closing mint must NOT be advertised: ${urls}`).not.toContain(CLOSING_URL);

  await openLightning(page);
  await expect(mintOption(page, HEALTHY_URL)).toBeVisible();
  await expect(mintOption(page, CLOSING_QUOTE_URL)).toBeVisible();
  await expect(mintOption(page, CLOSING_URL)).toHaveCount(0);
});

test('2. closingquote refusal returns LN010 and removes the mint immediately; healthy stays offered', async ({ page, request }) => {
  await openLightning(page);
  const opt = mintOption(page, CLOSING_QUOTE_URL);
  await opt.waitFor({ state: 'visible', timeout: HYDRATE_TIMEOUT });
  await opt.click();
  await page.locator('.tollgate-captive-portal-method-submit button').click();

  const error = page.locator('.status.error');
  await error.waitFor({ state: 'visible', timeout: QUOTE_TIMEOUT });
  const code = (await error.locator('.status-code').innerText()).trim();
  const label = (await error.locator('.status-label').innerText()).trim();
  const message = (await error.locator('.status-message').innerText()).trim();
  expect(code, `expected #LN010 closing refusal, got ${code} ${label}: ${message}`).toBe('#LN010');
  expect(label).toBe('Mint is closing');
  expect(message).toContain('closing');
  await expect(error).not.toContainText('#LN003');

  const urls = advertisedMintUrls(await advertisement(request));
  expect(urls, `closingquote still advertised after refusal: ${urls}`).not.toContain(CLOSING_QUOTE_URL);
  expect(urls, `healthy mint lost: ${urls}`).toContain(HEALTHY_URL);

  await openLightning(page);
  await expect(mintOption(page, CLOSING_QUOTE_URL)).toHaveCount(0);
  await expect(mintOption(page, HEALTHY_URL)).toBeVisible();
});

test('3. operator warning/health surface names closing mints', async () => {
  test.skip(!ROUTER_PASSWORD, 'ROUTER_PASSWORD required to inspect router health/logs');
  const healthRaw = sshRouter('tollgate --json health 2>/dev/null');
  const health = JSON.parse(healthRaw);
  const closing = health?.data?.closing_mints || {};
  expect(Object.keys(closing), `closing_mints: ${JSON.stringify(closing)}`).toContain(CLOSING_URL);
  expect(Object.keys(closing), `closing_mints: ${JSON.stringify(closing)}`).toContain(CLOSING_QUOTE_URL);
  expect(String(closing[CLOSING_URL]).toLowerCase()).toContain('closing');

  const logs = sshRouter('logread | grep "MINT LIFECYCLE" | tail -n 20');
  expect(logs).toContain(CLOSING_URL);
  expect(logs).toContain(CLOSING_QUOTE_URL);
});

test('4. healthy mint still issues an invoice and Copy works over HTTP', async ({ page, request }) => {
  await openLightning(page);
  const opt = mintOption(page, HEALTHY_URL);
  await opt.waitFor({ state: 'visible', timeout: HYDRATE_TIMEOUT });
  await opt.click();
  await page.locator('.tollgate-captive-portal-method-submit button').click();

  const actions = page.locator('.tollgate-captive-portal-method-invoice-actions');
  await actions.waitFor({ state: 'visible', timeout: QUOTE_TIMEOUT });
  const copy = actions.locator('button');
  await expect(copy).toHaveText('Copy');
  await copy.click();
  await expect(copy).toHaveText('Copied!');

  const urls = advertisedMintUrls(await advertisement(request));
  expect(urls).toContain(HEALTHY_URL);
  expect(urls).not.toContain(CLOSING_URL);
  expect(urls).not.toContain(CLOSING_QUOTE_URL);
});

test('5. proactive closing detection is re-applied after a service restart', async ({ request }) => {
  test.skip(!ROUTER_PASSWORD, 'ROUTER_PASSWORD required to restart tollgate-wrt');
  sshRouter('/etc/init.d/tollgate-wrt restart >/dev/null 2>&1');
  const deadline = Date.now() + 90000;
  let ad = null;
  while (Date.now() < deadline) {
    await new Promise((r) => setTimeout(r, 2000));
    try {
      const resp = await request.get(`${API}/`);
      if (!resp.ok()) continue;
      ad = await resp.json();
      if (ad.kind === 10021 && advertisedMintUrls(ad).length > 0) break;
    } catch {
      // restarting
    }
  }
  expect(ad?.kind, 'router did not return to kind 10021 after restart').toBe(10021);
  const urls = advertisedMintUrls(ad);
  expect(urls, `proactive closing mint reappeared after restart: ${urls}`).not.toContain(CLOSING_URL);
  expect(urls, `late-refusal closing mint reappeared after restart (closing state not persisted): ${urls}`).not.toContain(CLOSING_QUOTE_URL);
  expect(urls, `healthy mint lost after restart: ${urls}`).toContain(HEALTHY_URL);
});
