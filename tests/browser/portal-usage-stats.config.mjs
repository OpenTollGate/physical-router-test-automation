/**
 * Playwright config for the issue-#5 usage-stats lane.
 *
 * Run from a host that can reach the router LAN:
 *   ROUTER_IP=192.168.1.1 TEST_CASHU_TOKEN='cashu…' \
 *     npx playwright test --config=tests/browser/portal-usage-stats.config.mjs
 *
 * The portal is served by nodogsplash on :2050 (as in
 * tests/browser/captive_portal.spec.mjs); the merchant API on :2121 is mocked
 * per test, so it need not be reachable.
 */
import { defineConfig } from '@playwright/test';

const ROUTER_IP = process.env.ROUTER_IP || '192.168.1.1';

export default defineConfig({
	testDir: '.',
	testMatch: 'portal-usage-stats.spec.mjs',
	retries: 0,
	// Two 30 s heartbeats (the notice needs two consecutive failures) plus
	// hydration on a slow router.
	timeout: 3 * 60 * 1000,
	workers: 1,
	reporter: [
		['list'],
		['html', { outputFolder: 'portal-usage-stats-report', open: 'never' }],
	],
	use: {
		baseURL: `http://${ROUTER_IP}:2050`,
		headless: true,
		channel: 'chrome',
		viewport: { width: 1280, height: 900 },
		screenshot: 'on',
		trace: 'retain-on-failure',
		video: 'on',
		ignoreHTTPSErrors: true,
		actionTimeout: 20000,
		navigationTimeout: 30000,
	},
});
