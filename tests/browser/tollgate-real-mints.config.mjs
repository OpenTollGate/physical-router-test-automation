import { defineConfig } from '@playwright/test';
import path from 'node:path';

const ROUTER_IP = process.env.ROUTER_IP || '192.168.1.1';
const PORTAL_PORT = process.env.PORTAL_PORT || '2051';
const baseOutputDir = process.env.PLAYWRIGHT_OUTPUT_DIR || 'test-results/tollgate-real-mints';
const outputDir = path.join(baseOutputDir, 'artifacts');

export default defineConfig({
  testDir: '.',
  testMatch: 'tollgate-real-mints.spec.mjs',
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 240000,
  reporter: [
    ['list'],
    ['json', { outputFile: path.join(baseOutputDir, 'results.json') }],
    ['html', { outputFolder: path.join(baseOutputDir, 'html'), open: 'never' }],
  ],
  outputDir,
  use: {
    baseURL: `http://${ROUTER_IP}:${PORTAL_PORT}`,
    headless: true,
    channel: 'chrome',
    viewport: { width: 480, height: 900 },
    video: { mode: 'on', size: { width: 480, height: 900 } },
    screenshot: 'on',
    trace: 'retain-on-failure',
    ignoreHTTPSErrors: true,
    actionTimeout: 20000,
    navigationTimeout: 30000,
  },
});
