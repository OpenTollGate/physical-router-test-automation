/**
 * Real-mint acceptance tests for the Lightning copy/error/filtering fixes.
 *
 * Uses Yakiv's exact six v0.6.0 default mints from the screenshots:
 *   https://mint.coinos.io
 *   https://mint.minibits.cash/Bitcoin
 *   https://mint.macadamia.cash
 *   https://mint.westernbtc.com
 *   https://kashu.me
 *   https://mint.cubabitcoin.org
 *
 * External mints are non-deterministic, so assertions are outcome-aware:
 *  - clean-state single request succeeds -> QR/invoice + Copy -> Copied! with lnbc...
 *  - mint-side failure -> #LN005 (or #LN006 rate limit), NEVER generic #LN003,
 *    and reload removes that mint from the offer while others remain;
 *  - after three unpaid invoices -> fourth request shows #LN007 (local cap),
 *    exercised against a mint that actually produced an invoice.
 *
 * Each per-mint test resets router quotes/wallet state via SSH
 * (ROUTER_PASSWORD required) so local quote-table capacity and earlier health
 * demotions never contaminate the diagnosis of another mint. Raw outcomes are
 * written to REAL_MINT_EVIDENCE_DIR/real-mint-results.json.
 *
 * Run:
 *   ROUTER_IP=192.168.97.1 PORTAL_PORT=2051 ROUTER_PASSWORD=... \
 *   PLAYWRIGHT_OUTPUT_DIR=/path/to/evidence \
 *   npx playwright test --config tests/browser/tollgate-real-mints.config.mjs
 *
 * Keep the deterministic stub suite (tollgate-lightning-errors.spec.mjs) as
 * the CI regression; this suite is the opt-in real-network acceptance layer.
 */
import { test, expect } from '@playwright/test';
import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';

const ROUTER_IP = process.env.ROUTER_IP || '192.168.1.1';
const PORTAL_PORT = process.env.PORTAL_PORT || '2051';
const ROUTER_PASSWORD = process.env.ROUTER_PASSWORD || '';
const PORTAL = `http://${ROUTER_IP}:${PORTAL_PORT}`;
const API = `http://${ROUTER_IP}:2121`;
const HYDRATE_TIMEOUT = 30000;
const QUOTE_TIMEOUT = 60000;
const EVIDENCE_DIR = process.env.REAL_MINT_EVIDENCE_DIR
  || path.join(process.env.PLAYWRIGHT_OUTPUT_DIR || 'test-results/tollgate-real-mints', 'evidence');

const DEFAULT_REAL_MINTS = [
  'https://mint.coinos.io',
  'https://mint.minibits.cash/Bitcoin',
  'https://mint.macadamia.cash',
  'https://mint.westernbtc.com',
  'https://kashu.me',
  'https://mint.cubabitcoin.org',
];
const REAL_MINTS = (process.env.REAL_MINT_URLS
  ? process.env.REAL_MINT_URLS.split(',').map((s) => s.trim()).filter(Boolean)
  : DEFAULT_REAL_MINTS);

const results = [];

test.describe.configure({ mode: 'serial' });

function mintLabel(url) {
  return url.replace(/^https?:\/\//, '').replace(/\/$/, '');
}

function slug(url) {
  return mintLabel(url).replace(/[^a-zA-Z0-9]+/g, '_').replace(/^_+|_+$/g, '').toLowerCase();
}

async function advertisement(request) {
  const resp = await request.get(`${API}/`);
  expect(resp.ok(), `GET ${API}/ failed`).toBeTruthy();
  const data = await resp.json();
  return data;
}

function advertisedMintUrls(ad) {
  return (ad.tags || []).filter((t) => t[0] === 'price_per_step').map((t) => t[4]);
}

function sshRouter(cmd) {
  if (!ROUTER_PASSWORD) {
    throw new Error('ROUTER_PASSWORD is required for real-mint tests (clean-state reset between mints)');
  }
  return execFileSync('sshpass', [
    '-p', ROUTER_PASSWORD,
    'ssh', '-o', 'StrictHostKeyChecking=no', '-o', 'UserKnownHostsFile=/dev/null',
    '-o', 'ConnectTimeout=10',
    `root@${ROUTER_IP}`, cmd,
  ], { encoding: 'utf8', timeout: 45000, stdio: ['ignore', 'pipe', 'pipe'] });
}

async function resetCleanState(request) {
  sshRouter(
    'rm -f /etc/tollgate/quotes.json /etc/tollgate/wallet.db /etc/tollgate/wallet.db-shm /etc/tollgate/wallet.db-wal; '
    + '/etc/init.d/tollgate-wrt restart >/dev/null 2>&1',
  );
  const deadline = Date.now() + 90000;
  let last = null;
  while (Date.now() < deadline) {
    await new Promise((r) => setTimeout(r, 2000));
    try {
      const resp = await request.get(`${API}/`);
      if (!resp.ok()) continue;
      const data = await resp.json();
      last = data;
      if (data.kind === 10021 && advertisedMintUrls(data).length > 0) return data;
    } catch {
      // service restarting
    }
  }
  throw new Error(`router did not reach healthy advertisement (kind 10021) after reset; last=${JSON.stringify(last)?.slice(0, 300)}`);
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
  return page.locator('.tollgate-captive-portal-method-options button', { hasText: mintLabel(url) });
}

async function requestInvoiceFromUI(page, url) {
  await openLightning(page);
  const option = mintOption(page, url);
  await option.waitFor({ state: 'visible', timeout: HYDRATE_TIMEOUT });
  await option.click();
  await page.locator('.tollgate-captive-portal-method-submit button').click();
}

function writeEvidence(name, obj) {
  fs.mkdirSync(EVIDENCE_DIR, { recursive: true });
  fs.writeFileSync(path.join(EVIDENCE_DIR, name), JSON.stringify(obj, null, 2) + '\n');
}

function recordOutcome(testInfo, outcome) {
  results.push(outcome);
  writeEvidence(`mint-${slug(outcome.mint)}.json`, outcome);
  writeEvidence('real-mint-results.json', {
    router: `${ROUTER_IP}:${PORTAL_PORT}`,
    generated_at: new Date().toISOString(),
    mints: REAL_MINTS,
    results,
  });
  testInfo.attach('real-mint-outcome.json', {
    body: JSON.stringify(outcome, null, 2),
    contentType: 'application/json',
  });
}

for (const mint of REAL_MINTS) {
  test(`real mint ${mintLabel(mint)}: clean-state invoice or structured error + filtering`, async ({ page, request }, testInfo) => {
    test.setTimeout(180000);
    const startedAt = new Date().toISOString();
    const cleanAd = await resetCleanState(request);
    const advertisedBefore = advertisedMintUrls(cleanAd);
    const outcome = {
      mint,
      label: mintLabel(mint),
      started_at: startedAt,
      advertised_before: advertisedBefore.includes(mint),
      advertised_before_all: advertisedBefore,
    };

    if (!outcome.advertised_before) {
      // The mint did not pass the startup keyset probe from this network. That
      // is itself a valid filtered outcome: it must not be offered in the UI.
      await openLightning(page);
      await expect(mintOption(page, mint)).toHaveCount(0);
      outcome.status = 'filtered_at_startup_probe';
      recordOutcome(testInfo, outcome);
      return;
    }

    await requestInvoiceFromUI(page, mint);
    await page.waitForSelector(
      '.tollgate-captive-portal-method-invoice-actions, .status.error',
      { timeout: QUOTE_TIMEOUT },
    );

    if (await page.locator('.tollgate-captive-portal-method-invoice-actions').isVisible()) {
      // Success: invoice + QR + Copy works over plain HTTP.
      const actions = page.locator('.tollgate-captive-portal-method-invoice-actions');
      const copyButton = actions.locator('button');
      await expect(copyButton).toHaveText('Copy');
      await page.evaluate(() => {
        const orig = document.execCommand.bind(document);
        document.execCommand = (cmd, ...args) => {
          if (String(cmd).toLowerCase() === 'copy') {
            const el = document.activeElement;
            window.__lastCopied = el && 'value' in el ? el.value : String(window.getSelection() || '');
          }
          return orig(cmd, ...args);
        };
      });
      await copyButton.click();
      await expect(copyButton).toHaveText('Copied!');
      const copied = await page.evaluate(() => window.__lastCopied || '');
      expect(copied, 'Copy fallback should have selected and copied the invoice').toMatch(/^ln(bc|tb|bcrt)/i);
      outcome.status = 'invoice_ok';
      outcome.copy_text = 'Copied!';
      outcome.copied_prefix = copied.slice(0, 20);
      outcome.copied_len = copied.length;
      outcome.advertised_after = advertisedMintUrls(await advertisement(request));
    } else {
      const error = page.locator('.status.error');
      await error.waitFor({ state: 'visible', timeout: HYDRATE_TIMEOUT });
      const code = (await error.locator('.status-code').innerText()).trim();
      const label = (await error.locator('.status-label').innerText()).trim();
      const message = (await error.locator('.status-message').innerText()).trim();
      outcome.status = 'structured_error';
      outcome.error_code = code;
      outcome.error_label = label;
      outcome.error_message = message;
      expect(code, `mint-side failure must not be flattened to generic #LN003; saw ${code} ${label}: ${message}`)
        .not.toBe('#LN003');
      if (code === '#LN005' || code === '#LN006' || code === '#LN010') {
        const afterAd = advertisedMintUrls(await advertisement(request));
        outcome.advertised_after = afterAd;
        expect(afterAd.includes(mint), `failed mint still advertised: ${afterAd}`).toBeFalsy();
        await openLightning(page);
        await expect(mintOption(page, mint)).toHaveCount(0);
      } else {
        // A clean-state single request must not hit local quote backpressure.
        expect(code, `clean-state single real-mint request returned ${code} ${label}: ${message}`).not.toBe('#LN007');
        outcome.advertised_after = advertisedMintUrls(await advertisement(request));
      }
    }
    recordOutcome(testInfo, outcome);
  });
}

test('real mint quote-table backpressure: fourth unpaid invoice shows LN007', async ({ page, request }, testInfo) => {
  test.setTimeout(240000);
  const working = results.find((r) => r.status === 'invoice_ok');
  if (!working) {
    test.skip(true, 'no real mint produced an invoice in this run; cannot exercise real-mint backpressure');
    return;
  }
  await resetCleanState(request);
  // Generate three unpaid invoices from the working real mint, cancelling each
  // QR without paying; wait for quota tokens between requests.
  for (let i = 0; i < 3; i++) {
    if (i > 0) await page.waitForTimeout(11000);
    await requestInvoiceFromUI(page, working.mint);
    const actions = page.locator('.tollgate-captive-portal-method-invoice-actions');
    await actions.waitFor({ state: 'visible', timeout: QUOTE_TIMEOUT });
    await page.locator('.tollgate-captive-portal-method-invoice-header button').click();
    await page.waitForSelector('.tollgate-captive-portal-method-submit button', { timeout: HYDRATE_TIMEOUT });
  }
  await page.waitForTimeout(11000);
  await requestInvoiceFromUI(page, working.mint);
  const error = page.locator('.status.error');
  await error.waitFor({ state: 'visible', timeout: QUOTE_TIMEOUT });
  const code = (await error.locator('.status-code').innerText()).trim();
  const label = (await error.locator('.status-label').innerText()).trim();
  const message = (await error.locator('.status-message').innerText()).trim();
  expect(code, `expected #LN007 for local quote cap, saw ${code} ${label}: ${message}`).toBe('#LN007');
  expect(label).toBe('Too many unpaid invoices');
  expect(message).toContain('unpaid invoices');
  await expect(error).not.toContainText('#LN003');
  const outcome = {
    mint: working.mint,
    status: 'backpressure_LN007',
    error_code: code,
    error_label: label,
    error_message: message,
    advertised_after: advertisedMintUrls(await advertisement(request)),
  };
  recordOutcome(testInfo, outcome);
});
