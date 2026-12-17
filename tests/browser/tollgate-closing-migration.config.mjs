import { defineConfig } from '@playwright/test';
import path from 'node:path';

const baseOutputDir = process.env.PLAYWRIGHT_OUTPUT_DIR || 'test-results/tollgate-closing-migration';
const outputDir = path.join(baseOutputDir, 'artifacts');

export default defineConfig({
  testDir: '.',
  testMatch: 'tollgate-closing-migration.spec.mjs',
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 180000,
  reporter: [
    ['list'],
    ['json', { outputFile: path.join(baseOutputDir, 'results.json') }],
    ['html', { outputFolder: path.join(baseOutputDir, 'html'), open: 'never' }],
  ],
  outputDir,
});
