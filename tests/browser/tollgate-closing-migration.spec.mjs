/**
 * Guarded closing-mint fund migration acceptance tests (module PR B).
 *
 * These tests are opt-in because they require a router whose tollgate wallet
 * holds a real (test-value) balance at the configured closing mint URL and an
 * operator payout Lightning address that can produce a real invoice. The mint
 * is served by scripts/bench/lightning_mint_stub.py:
 *   /closingmelt -> melt quote POST 400 closing (withdrawals off)
 *   /meltok      -> NUT-05 quote UNPAID, melt PAID, state GET PAID
 *
 * Required env:
 *   ROUTER_PASSWORD          ssh password for root@ROUTER_IP
 *   CLOSING_MIGRATION_MINT   closing mint URL configured with balance > 0
 *   CLOSING_MIGRATION_MODE   "blocked" (closingmelt stub) or "success" (meltok stub)
 *
 * Without CLOSING_MIGRATION_MINT the suite skips (deterministic Go tests cover
 * the state machine in src/merchant/closing_mint_migration_test.go).
 */
import { test, expect } from '@playwright/test';
import { execFileSync } from 'node:child_process';

const ROUTER_IP = process.env.ROUTER_IP || '192.168.1.1';
const ROUTER_PASSWORD = process.env.ROUTER_PASSWORD || '';
const MINT_URL = process.env.CLOSING_MIGRATION_MINT || '';
const MODE = process.env.CLOSING_MIGRATION_MODE || 'blocked';

test.describe.configure({ mode: 'serial' });

function sshRouter(cmd) {
  if (!ROUTER_PASSWORD) throw new Error('ROUTER_PASSWORD required');
  return execFileSync('sshpass', [
    '-p', ROUTER_PASSWORD,
    'ssh', '-o', 'StrictHostKeyChecking=no', '-o', 'UserKnownHostsFile=/dev/null',
    '-o', 'ConnectTimeout=10',
    `root@${ROUTER_IP}`, cmd,
  ], { encoding: 'utf8', timeout: 60000, stdio: ['ignore', 'pipe', 'pipe'] });
}

function cliJson(args) {
  const raw = sshRouter(`tollgate --json ${args} 2>/dev/null`);
  return JSON.parse(raw);
}

function closingBalance() {
  const out = sshRouter('tollgate --json wallet info 2>/dev/null');
  const info = JSON.parse(out);
  const balances = info?.data?.balances_by_mint || info?.data?.balances || {};
  return Number(balances[MINT_URL] || 0);
}

test.skip(!MINT_URL || !ROUTER_PASSWORD, 'CLOSING_MIGRATION_MINT + ROUTER_PASSWORD required for opt-in migration tests');

test('1. dry-run reports exact balance/destination and moves no funds', () => {
  const before = closingBalance();
  expect(before, `no wallet balance at ${MINT_URL}; fund the test mint first`).toBeGreaterThan(0);
  const resp = cliJson(`wallet migrate-closing --dry-run --mint ${MINT_URL}`);
  const rec = resp?.data?.records?.[MINT_URL];
  expect(rec, `dry-run report: ${JSON.stringify(resp)}`).toBeTruthy();
  expect(rec.status).toBe('dry_run');
  expect(rec.balance_sats).toBe(before);
  expect(rec.migrated).not.toBe(true);
  expect(Number(closingBalance()), 'dry-run must not change balance').toBe(before);
});

test('2. melt-blocked or melt-success migration honours persisted state', () => {
  const before = closingBalance();
  expect(before).toBeGreaterThan(0);
  const resp = cliJson(`wallet migrate-closing --yes --mint ${MINT_URL}`);
  const rec = resp?.data?.records?.[MINT_URL];
  expect(rec, `migration report: ${JSON.stringify(resp)}`).toBeTruthy();
  if (MODE === 'blocked') {
    expect(rec.status).toBe('blocked');
    expect(rec.migrated).not.toBe(true);
    expect(rec.remediation || '').toContain('--export');
    expect(Number(closingBalance()), 'blocked migration must leave balance untouched').toBe(before);
    const health = cliJson('health');
    const migrations = health?.data?.closing_mint_migrations || {};
    expect(migrations?.[MINT_URL]?.status).toBe('blocked');
    expect(migrations?.[MINT_URL]?.migrated).not.toBe(true);
    const logs = sshRouter('logread | grep "CLOSING MINT" | tail -n 20');
    expect(logs).toContain(String(before));
  } else {
    expect(rec.status).toBe('paid');
    expect(rec.migrated).toBe(true);
    expect(rec.quote_id).toBeTruthy();
    expect(Number(closingBalance()), 'paid migration should leave zero balance at mint').toBe(0);
    const quoteID = rec.quote_id;
    // Restart the service and re-run: persisted state must prevent a second melt.
    sshRouter('/etc/init.d/tollgate-wrt restart >/dev/null 2>&1');
    const rerun = cliJson(`wallet migrate-closing --yes --mint ${MINT_URL}`);
    const rec2 = rerun?.data?.records?.[MINT_URL];
    expect(rec2?.status).toBe('paid');
    expect(rec2?.migrated).toBe(true);
    expect(rec2?.quote_id).toBe(quoteID);
  }
});
