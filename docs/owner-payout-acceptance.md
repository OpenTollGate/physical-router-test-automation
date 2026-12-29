# Owner payout setup acceptance

Coordinated proposals: [backend #1349](https://github.com/OpenTollGate/tollgate-module-basic-go/pull/1349),
[portal #112](https://github.com/OpenTollGate/tollgate-captive-portal-site/pull/112),
[installer #182](https://github.com/OpenTollGate/tollgate-installer/pull/182).

These checks extend the canonical pytest API lane and the existing
`tollgate-admin-hw` Playwright smoke, not a new runner. They assert observable
setup facts and UI gates; payout allocation remains owned/tested by the backend.

## Safe fixture / evidence requirements

A human/lab operator must reserve the DUT **and dedicated container client**
through the existing venue/mutex flow. Use the existing feed/installer install
lane to stage coordinated artifacts. Do not alter a commissioned router, use a
lab host's management radio, or send funds. Keep credentials and raw router
results local. Back up configuration through the existing deployment procedure.
No test here changes root/WiFi credentials, identities, mints, or wallet state.

Record artifact sha256, backend/portal/installer/test-framework source SHAs,
router model, OpenWrt version, architecture and package manager in the canonical
run evidence. A frontend hot-deploy does not prove a shipping artifact contains
that portal. The expected owner-state env variable is fixture intent, NOT
artifact identity verification.

Run against each separately staged fixture:

| Fixture | Expected | Browser assertion |
| --- | --- | --- |
| Fresh package, provisional credentials, owner absent | `OWNER_PAYOUT_EXPECT_SET=0`, `OWNER_PAYOUT_FIRST_RUN=1` | Pre-auth password/WiFi/owner form gates direct routes |
| Upgraded router, operator credentials, no provisional markers, owner absent | `OWNER_PAYOUT_EXPECT_SET=0` | Authenticated owner-only gate; blank submission cannot continue |
| Installer-configured owner, operator credentials, no provisional markers | `OWNER_PAYOUT_EXPECT_SET=1` | Dashboard reachable; persisted disk, CLI, rpcd and guest facts agree |

For the configured fixture, have the operator restart the backend/reboot through
the existing reserved-venue procedure and rerun. This checks persistence across
restart without adding a competing lifecycle path. Setup writes and fresh
credential completion remain a **human validation blocker**, not covered by the
read-only tests. Installer missing-owner creation is checked only when the
configured fixture genuinely came through installer #182.

With the reserved venue's connection env injected (never paste credentials):

```sh
# Select 0 or 1 for the staged fixture, and its guest-facing backend URL.
export OWNER_PAYOUT_EXPECT_SET=0
export OWNER_PAYOUT_GUEST_URL=http://<DUT-guest-address>:<backend-port>/owner-payout-status
# Container must already be registered with NDS as Preauthenticated.
python3 -m pytest tests/api/test_owner_payout_setup.py --client=container \
  --no-deploy --read-only --lock-phase owner-payout -v
# Existing browser config uses ROUTER_IP and runtime ROUTER_PASSWORD.
npx playwright test --config tests/browser/tollgate-admin-hw.config.mjs
```

Playwright does not acquire a venue lock itself: run only inside the same
operator-held reservation/mutex. Use `OWNER_PAYOUT_FIRST_RUN=1` only for the fresh
fixture (login smoke is then explicitly NOT VERIFIED). Playwright skips are
**NOT VERIFIED**, not acceptance success. The pytest checks are `required`:
missing fixture prerequisites fail through the existing NOT VERIFIED gate.

## Current evidence (2026-12-29)

- `python3 -m pytest tests/unit/test_owner_payout_setup.py tests/unit/test_credential_defaults.py --no-deploy -q -o addopts=''`: **16 passed** (10 new assertion controls + 6 existing credential controls).
- `python3 -m pytest tests/api/test_owner_payout_setup.py --collect-only --no-deploy -q -o addopts=''`: **2 collected**.
- `npm ci --ignore-scripts`: installed 3 packages, audit 0 vulnerabilities.
- `npx playwright test --config tests/browser/tollgate-admin-hw.config.mjs --list`: **2 collected**.
- `node --check tests/browser/tollgate-admin-hw.spec.mjs` and `git diff --check`: passed. Browser syntax/collection only; no browser/router assertions executed.
- Backend proposal SHA inspected: `fb14cde2a502e53e9379f973da580fa515ba32cb`.
- Portal proposal SHA inspected: `ab34ff9cae575e258f4d10a31a0b6b536430fa46`.
- Installer proposal SHA inspected: `30f2763baaf612197cdd7283b00faa2879005576`.
- **Router, installed-artifact, reboot persistence, installer write path,
  guest-warning rendering and human manual validation: NOT VERIFIED.** No DUT
  was reserved or contacted; no artifact was installed. A reserved coordinated
  artifact fixture and human approval are required before merge/release claims.
