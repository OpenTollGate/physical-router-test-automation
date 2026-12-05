// Issue #5 — live usage stats in the captive portal's AccessGranted view.
//
// What this proves
// ----------------
// After a Cashu token is accepted and AccessGranted renders, the portal polls
// `<merchant>/usage` and shows a usage panel derived from it: a bar plus a
// "N remaining of M" line. A merchant API that cannot be reached must raise a
// separate notice and must NOT be read as session expiry.
//
// Selectors are the ones the portal actually renders (verified against
// OpenTollGate/tollgate-captive-portal-site @ origin/main, `src/App.jsx`):
//   .tollgate-captive-portal-access-granted-usage
//   .tollgate-captive-portal-access-granted-usage-bar-fill
//   .tollgate-captive-portal-access-granted-usage-text
//   [data-testid="usage-unreachable"]
//
// An earlier revision of this spec asserted `.tollgate-captive-portal-usage-stats`
// / `.usage-stat-value`, which no released portal has ever rendered — it could
// only ever be red. Those names are gone.
//
// Mock strategy
// -------------
// `**/usage` is intercepted regardless of host, so the poll to
// `http://<router>:2121/usage` is answered deterministically. The `GET /` that
// finalises captive-portal auth is left untouched.
//
// Requires a real (test-mint) Cashu token: without one the portal never reaches
// AccessGranted. Set TEST_CASHU_TOKEN to run; the suite skips otherwise.
//
// Run:
//   ROUTER_IP=192.168.1.1 TEST_CASHU_TOKEN='cashu…' npx playwright test \
//     --config=tests/browser/portal-usage-stats.config.mjs

import { test, expect } from '@playwright/test';

const ROUTER_IP = process.env.ROUTER_IP || '192.168.1.1';
const PORTAL_PORT = process.env.PORTAL_PORT || '2050';
const NDS_URL = process.env.TOLLGATE_NDS_URL || `http://${ROUTER_IP}:${PORTAL_PORT}`;
const SPLASH = `${NDS_URL}/splash.html`;
const HYDRATE_TIMEOUT = 30000;

const USAGE = '.tollgate-captive-portal-access-granted-usage';
const USAGE_TEXT = `${USAGE}-text`;
const USAGE_BAR = `${USAGE}-bar-fill`;
const UNREACHABLE = '[data-testid="usage-unreachable"]';

const token = process.env.TEST_CASHU_TOKEN;

/** Land on AccessGranted: the token arrives as ?token= and the SPA submits it. */
async function grantAccess(page) {
  await page.goto(`${SPLASH}?token=${token}`, { waitUntil: 'domcontentloaded' });
  await page.waitForSelector('.tollgate-captive-portal-access-granted', {
    timeout: HYDRATE_TIMEOUT,
  });
}

test.describe('issue #5 — usage stats in AccessGranted', () => {
  test.skip(!token, 'TEST_CASHU_TOKEN required — mint a test token first');

  test('renders remaining/total from /usage', async ({ page }) => {
    // 60s used of 600s total → 9 min remaining.
    await page.route('**/usage', (route) =>
      route.fulfill({ status: 200, contentType: 'text/plain', body: '60000/600000' }),
    );

    await grantAccess(page);
    // The heartbeat polls every 30 s after auth completes.
    await page.waitForSelector(USAGE, { timeout: 45000 });

    const text = (await page.locator(USAGE_TEXT).textContent()) || '';
    const width = await page.locator(USAGE_BAR).evaluate((el) => el.style.width);

    expect(text, 'usage line names what is left and of what').toMatch(/remaining of/i);
    expect(text, 'time is formatted, not raw milliseconds').toMatch(/\d+\s*(sec|min|hour)/i);
    expect(width, 'bar width is a rendered percentage').toMatch(/^\d+(\.\d+)?%$/);
    expect(width, 'bar is part-full, not empty or full').not.toMatch(/^(0|100)%$/);
  });

  test('unreachable /usage raises the notice and does not claim expiry', async ({ page }) => {
    await page.route('**/usage', (route) =>
      route.fulfill({ status: 503, contentType: 'text/plain', body: 'unavailable' }),
    );

    await grantAccess(page);
    // Two consecutive failed readings raise the notice; the heartbeat runs at 30 s.
    await page.waitForSelector(UNREACHABLE, { timeout: 90000 });

    await expect(page.locator(UNREACHABLE)).toBeVisible();
    // An unreachable API is indeterminate: the view must not fall back to the
    // expired state, which would tell a paying user their session ended.
    await expect(page.locator('.tollgate-captive-portal-session-expired')).toHaveCount(0);
  });
});
