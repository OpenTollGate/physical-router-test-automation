import { defineConfig } from '@playwright/test';
export default defineConfig({testDir:'.',testMatch:'*.spec.mjs',workers:1,retries:0,timeout:180000,reporter:[['list'],['./summary.mjs']],outputDir:'../../test-results/mining'});
