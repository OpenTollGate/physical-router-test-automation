/**
 * Playwright config for the operator-identity copy on real hardware.
 *
 *   ROUTER_IP=192.168.98.1 ROUTER_PASSWORD=... npx playwright test \
 *     --config tests/browser/tollgate-operator-identity.config.mjs
 */
import { defineConfig } from '@playwright/test';

const ROUTER_IP = process.env.ROUTER_IP || '192.168.1.1';

export default defineConfig({
  testDir: '.',
  testMatch: 'tollgate-operator-identity.spec.mjs',
  retries: 0,
  timeout: 90 * 1000,
  workers: 1,
  reporter: [['list']],
  use: {
    baseURL: `http://${ROUTER_IP}:2051`,
    headless: true,
    channel: 'chrome',
    viewport: { width: 1280, height: 900 },
    screenshot: 'on',
    trace: 'retain-on-failure',
    video: 'off',
    ignoreHTTPSErrors: true,
    actionTimeout: 20000,
    navigationTimeout: 30000,
  },
});
