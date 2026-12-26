# Cross-repository engineering policy — ownership and verification

Status: **v1, 2026-10-13.** Authoritative for every OpenTollGate repository
and the FreedomTechFeed shipping feed. Humans and AI coding agents are both
bound by it. Change it by PR with cross-repo review; do not fork it into
other repositories — link here.

Sibling decision records, preserved and not superseded by this document:
[authoritative-test-suite.md](authoritative-test-suite.md) (PRTA as the
behavior-contract authority, runner consolidation M1–M4) and
`tollgate-module-basic-go:docs/release-process.md` (the release runbook).

## 1. Ownership map — one owner per responsibility

| Responsibility | Owner | Everyone else |
| --- | --- | --- |
| Go runtime implementation, its unit tests, source-level contracts | `OpenTollGate/tollgate-module-basic-go` | Rust/ESP32 implementations own their own runtime + unit tests the same way |
| Cashu wallet layer (gonuts fork) | `OpenTollGate/gonuts-tollgate` | Wallet fixes land there first, are tagged, then bumped via the `replace` directive |
| Wire-protocol specifications (TIPs, HTTP/NOSTR/WIFI) | `OpenTollGate/tollgate` | Implementations conform; they do not redefine the protocol |
| Captive-portal application, assets, portal contracts | `OpenTollGate/tollgate-captive-portal-site` | Consumers pin a revision (`packaging/build-inputs.json`); never carry divergent copies |
| **Shipping OpenWrt packages** (recipes, pins, deps, published `.apk`/`.ipk`, feed index) | `FreedomTechFeed/packages` | Implementation repos keep reproducible **development** build paths only (`scripts/build-sdk-package.sh`); they are not competing shipping authorities |
| **Router integration & deployed-artifact acceptance testing** (virtual OpenWrt, physical routers, bench orchestration, user journeys, release-acceptance evidence, cross-implementation contracts) | `OpenTollGate/physical-router-test-automation` (PRTA) | Implementation repos keep unit tests + source contracts; router-visible verification belongs here |
| CI scheduling/enforcement (ngit lane) | `.ngit/act/workflows/` in each repo + `OpenTollGate/.github` | CI triggers **existing** entry points and enforces their results; it never reimplements deploy/install/package/test logic |
| Release authorization | a human operator, per `docs/release-process.md` | Agents prepare evidence and stop at the operator gates (tag push, publication) |

If a change needs two of these owners, it is one logical change per
repository, coordinated in both PR descriptions.

## 2. Verification hierarchy

Higher levels carry more truth; **no level's result may be described as
proving a higher level's behavior.** Era discipline everywhere:
24.10/opkg/`.ipk` and 25.12/apk/`.apk` are different environments; a
simulated package-manager action never substitutes for the real one.

**Level 1 — source-level** (owner: implementation repo; fast, deterministic)

- `tollgate-module-basic-go`: `make go-battery` (16 Go modules: gofmt/vet/
  build/`go test -race -tags testenv`), `node tests/contract/js-schema-lint.mjs`,
  `bash tests/contract/build-purity.sh`, `bash tests/contract/check-ssid-format.sh`,
  `tests/packaging/*_test.sh` + `tests/uci-defaults-*_test.sh`, and
  `tests/installer-contract/selftest.sh` (offline planted-regression controls).
- Other implementations: their own unit suites at their repo root.

**Level 2 — virtual integration** (real artifacts, real package managers, VMs)

- Pristine apk-era install contract (25.12):
  `tollgate-module-basic-go:tests/installer-contract/run.sh` — fail-closed
  (`NOT_VERIFIED` ≠ PASS), binds artifact sha256 + source SHA, re-verifies
  after reboot.
- Published-artifact happy path (userspace):
  `tollgate-module-basic-go:tests/happy-path/run.sh`.
- Deployed development VMs: PRTA `scripts/virtual-lab.py` (dev iteration),
  `scripts/cloud-lab.py submit` (SHC, fire-and-forget).
- Development artifact builds: `scripts/build-sdk-package.sh` (fail-closed
  staging preflight). **Shipping artifacts come from FreedomTechFeed.**

**Level 3 — physical integration** (real routers/radios/clients)

- PRTA is the only venue: `make lock`, labgrid places
  (`LG_COORDINATOR=ai-legion:20408`), `tests/scenarios/ -m hardware`,
  `scripts/test-pr.sh`, `scripts/install-path-e2e.py` (fresh-flash install
  paths), the bench lock and device-identity rules in PRTA's `AGENTS.md`.
- `tollgate-module-basic-go:tests/router-happy-path/run.sh` is the module
  repo's read-only artifact-identity companion on hardware; it asserts, it
  does not deploy.

**Level 4 — release acceptance**

- Evidence must name: implementation commit SHA, test-framework commit SHA,
  artifact SHA256, OpenWrt version + arch + package manager, executed tests,
  and outcomes. Outcomes are `PASS` / `FAIL` / `SKIP` / `NOT RUN` /
  `INFRA ERROR` — a required check that was skipped, unavailable or never
  run is **never** a release PASS.
- Existing producers: `tests/installer-contract/run.sh` (`verdict.json`,
  `ICCHECK/ICEXIT` idiom), `scripts/verify_publication.sh` (publication
  completeness only — presence/hash, not behavior),
  `scripts/release-check.sh` (maintainer pre-release gate; conformance lane
  SKIPs unless required by env), PRTA run directories (`results/<run_id>/run.json`).
- An operator authorizes the release (`docs/release-process.md` §0 gates).

## 3. AI-agent operating principles

Before implementing: identify the authoritative owner (§1); search existing
implementations, decisions and **open PRs** for the same change; reproduce
or at least precisely cite the observed problem and its target environment;
select an existing canonical runner before proposing any new mechanism;
state observable acceptance criteria.

While implementing: smallest correct change; preserve externally observable
contracts unless authorized; no competing writers of runtime state; no
duplicate declarations of versions/ports/dependencies/package contracts —
reference the one owner or generate derived copies in one run; never modify
a DUT to make a test pass; harness config stays separate from product
config; no new framework/abstraction/doc when existing infrastructure
suffices; one active implementation PR per problem.

While verifying: reproduce the original failure; test the actual changed
behavior; run Level 1 in-repo; request/perform PRTA integration when
behavior is router-visible; name every unexecuted hardware check; never say
a test passed unless you executed it; never read a skip as success; verify
the exact artifact, not an unrelated local build; preserve failure evidence
— weakening an assertion to go green is forbidden.

Before proposing merge, state: what changed and why; which authoritative
contracts were affected; whether another repository must change; which
tests ran (with evidence locations); what remains unverified; whether the
tested artifact matches the reviewed commit; whether the change adds a new
owner, runner or duplicated responsibility.

Safety is unchanged and absolute: money-safety, router-safety, secrets and
lab-isolation rules in each repo's `AGENTS.md` still govern; physical
flashing, destructive resets, real-fund operations and public publication
keep their explicit operator approvals; never bypass a lock or safety check
for a green result.

## 4. Migration status (do not relitigate, do not mark incomplete work done)

> Live status — the per-workstream board, the PR queue and the milestone
> sequencing — lives in [consolidation-map.md](consolidation-map.md).
> The table below records the states this policy was written against.

| Item | State |
| --- | --- |
| Runner consolidation M1 (PRTA #216) | **merged** — blocking verdicts, shared deploy path, fleet migration audit |
| Install moves router off LAN → fail fast (PRTA #217) | **merged** |
| Hardware-fleet retirement docs (module #916), installer-contract gate (module #892), staging preflight (module #918) | **open PRs, pending review** — described as proposals until merged |
| Deployed-artifact contract tests (PRTA #196), topology stop-ship scenarios (PRTA #201) | **open proposals** |
| Fleet deletion + M2–M4 milestones | **pending** — legacy tests are deleted only after their canonical replacement demonstrated equivalent coverage in the relevant environment |
| Module-repo shipping-package decommission (#914 direction) | **proposed** — FreedomTechFeed is the shipping authority in this policy; the duplicate path's removal is a separate, explicitly-planned change |

## 5. Documented policy vs executable enforcement

This document changes what agents are *told*. It does not itself make
anything enforceable. Known gaps, priority order:

1. The live ngit publication lane gates on `release-guard` only — no
   behavioral test blocks `announce` (the dead GitHub lane had a fail-closed
   happy-path edge that was never ported).
2. PRTA pytest suites still report skips as green at the job level; only the
   installer-contract lane implements `NOT_VERIFIED` fail-closed semantics.
3. No cross-repo fence against duplicate declarations (port tables, version
   pins, package contracts) beyond the in-repo ones
   (`check-entry-ui-ports.sh` pattern).
4. No mechanical "one active PR per problem" detection.
5. Release-acceptance evidence is not yet machine-collected per release
   (Level 4 producers exist; no single collector).

## 6. What this policy does not do

It does not change any runtime behavior, CI job, test runner or packaging
script; it does not reopen settled product decisions; it does not remove
legacy infrastructure; and it does not claim enforceability — see §5.

## 7. Minimum supported OpenWrt — 25.12.7 (a device under test)

Owner ruling, 2026-12-25, verbatim: *"we should focus on 25.12.7 or later since it has
important security updates in effect making any previous version no longer interesting"* and
*"set 25.12.7 as a minimum version across all amperstrand projects because of the security
issue"*. In PRTA it binds every tier that runs on a device — physical router, local QEMU VM,
cloud VM — and it supersedes every earlier statement here or in the docs that treated 24.10.x
as supported or 25.12.0–25.12.6 as unjudged. It does not change what `FreedomTechFeed/packages`
ships (that owner's call, §1): PRTA refuses to *test* below the minimum.

**The rule** — one rule in the three languages the flashers are written in, so that every one
of them can call it before its first write: `lib/openwrt_minimum.py` (Python, the home),
`scripts/lib/openwrt-minimum.sh` (POSIX shell — inlined byte for byte between the same markers in
the two scripts that must stay self-contained, `scripts/offline/install-offline.sh` and
`scripts/flash/wipe-to-vanilla-openwrt.sh`) and `scripts/lib/openwrt-minimum.mjs` (Node, for the
browser flashers and `scripts/flash-routers.mjs`). The minimum is 25.12.7.

- **Refused alike:** anything below it (25.12.0–25.12.6, every 24.10.x, older) **and a version
  that names no stable release** — `SNAPSHOT`, `25.12.7-rc1`, a git-describe string (what a
  local build reports), and an image whose filename carries no release (a snapshot build, a
  date-named build). A security floor cannot be verified against a version that names no
  release. A bare track is its newest stable release: `25` and `25.12` stand.
- **The message**, one sentence wherever the rule applies, naming the device's version, the
  minimum and the override:

  ```
  OpenWrt 24.10.1 on the router 192.168.1.1 is below the minimum supported release 25.12.7 (owner ruling 2026-12-25: earlier releases lack its security updates and are not supported here). Refusing. To proceed anyway, set PRTA_ALLOW_UNSUPPORTED_OPENWRT=1: it warns and continues.
  ```

  A build that names no release says so instead: `OpenWrt version 'SNAPSHOT' on <device> names no
  stable release, so it cannot be shown to be at least the minimum supported release 25.12.7.`
  An image is named by its filename: `image 'openwrt-24.10.1-mediatek-filogic-…' (OpenWrt 24.10.1)
  is below the minimum supported release 25.12.7 (…).`
- **The override:** `PRTA_ALLOW_UNSUPPORTED_OPENWRT=1` — exactly `1` — proceeds with the same
  sentence said as a warning first (logged, printed where the operator looks, and on Python's
  warnings channel — a passing pytest session still prints it, and `-W error` cannot turn the
  deliberate override into an error). It is an environment variable on purpose: bench units still
  run older releases and the exception must be reachable without a code change. It is for a
  deliberate exception, never a lane's default — a lane that needs it is below the minimum and
  owes an upgrade.

**Where it is enforced** — a device is judged by what it reports, an image by its name, always
before the first write:

| Where | What is judged | On refusal |
| --- | --- | --- |
| `tests/conftest.py` — the `router` fixture (session gate; the secondary and chain routers too) | the release the device reports (`DISTRIB_RELEASE`) | the session stops, **exit status 10** (outside pytest's own 0–5) |
| `lib/preflight.py` — `compute_lanes`, `apply_env_defaults` | each reachable router's reported release | ready for no router lane (api/phone/scenarios); never the automatic choice while a router at the minimum is reachable |
| `lib/test_readiness.py` — `ensure_ready`, `ReadinessReport.fix` | the device's release | the `openwrt_minimum` check fails and **nothing is written**: no other fix runs, no retry |
| `lib/fresh_flash.py` — `scripts/fresh-flash.py`, the install-path scenarios | the bench image by filename, and the flashed board by what it reports | image refused / post-flash violation |
| `lib/cudy_flash.py` — `scripts/cudy-flash.py` stage 2 | the mainline image by filename, and the flashed Cudy | image refused / post-flash violation |
| `scripts/install-path-e2e.py` | the image about to be flashed (before the lock), and the bench's own release (under the lock) | refuses to start the flash cycles |
| `scripts/offline/install-offline.sh` | the router's `DISTRIB_RELEASE` | `REFUSED(11)` |
| `scripts/rig-flash.sh` — in-place, from-scratch, switch-upgrade | the version each lane is asked to flash | exit 1, the unit untouched (`download` is not gated: it writes no device) |
| `scripts/bench/bench-cycle.sh` | the lane image by its name, before the lock and the teardown trap | exit 2, nothing sent to the router |
| `scripts/flash/wipe-to-vanilla-openwrt.sh` | `--version`, and `--image` by its name (a name that carries no release too) | exit 1, before anything is fetched or staged — the listing check against the official `sha256sums` is unchanged for a named release that passes |
| `scripts/build-firmware.py` | the inventory-declared version | exit 1 before the public image builder is asked, and before `--flash` |
| `scripts/uboot-recover.py` | the image by its name | exit 1, before the host interface is re-addressed and before the upload |
| `scripts/flash-routers.mjs` | the image, before the watcher starts | throws the refusal; no router is seen, none is flashed |
| `tests/browser/glinet-flash.spec.mjs`, `tests/browser/uboot-reflash.spec.mjs`, `tests/destructive/firmware-upgrade.spec.mjs` — the browser flashers, outside pytest's session gate | the image by its name, in a `beforeAll` / first statement | the spec fails with the one sentence; no browser, no upload |

`tests/unit/test_openwrt_minimum.py` holds every copy to the one rule (25.12.7 accepted; 24.10.x
and 25.12.6 refused; the override passes and warns; shell and Node agree with Python case for
case) and `tests/unit/test_openwrt_minimum_flashers.py` runs every flasher against stand-ins: on a
refusal no `ssh`/`scp`/`curl` is called; under the override the warning, then the flasher's own
next step; at the minimum the flasher proceeds.

**Not gated — the named follow-up "device writers that configure but do not flash".** The scripts
that install a package, set uci, restart a service or switch radios on a device *without* writing
firmware are not gated standalone yet (under pytest they sit behind the session gate):
`scripts/deploy.sh`, `scripts/deploy-configwizzard.sh`, `scripts/deploy-configwizzard-release.sh`,
`scripts/deploy-local-vm.sh`, `scripts/provision-router.sh`, `scripts/provision-local-lab.sh`,
`scripts/local-compile-to-router.sh`, `scripts/make-film.py` (deploys the portal SPA to the router and
restarts uhttpd), `scripts/install-fleet-keys.py`, `scripts/quiesce-router.py`,
`scripts/fee-hotpatch.sh`, `scripts/release-matrix.py`, `scripts/release-test.sh`,
`scripts/release-validate.sh`, `scripts/release/tag-pre18.sh`, `scripts/extensive-test.sh`,
`scripts/test-config-save-e2e.sh`, `scripts/router-vm-smoke.sh`, `scripts/run-local-tests.sh`,
`scripts/mint-testnet-token.sh`, `scripts/mint-zoo/matrix.sh`, `scripts/mint-zoo/partial-degradation.sh`,
`scripts/0.6.0-validation/*.sh`, `scripts/offline/install-router.sh` (the router-side half of the
offline bundle; its laptop-side driver is gated), `scripts/bench/bench.py`,
`scripts/bench/alpha-quicktest.sh`, `scripts/bench/apply-mgmt-firewall.py`, `scripts/bench/comfast_apply.sh`,
`scripts/bench/radios-off.sh`, `scripts/mt3000-bench/bench-deploy-apk.sh`, `scripts/mt3000-bench/bench-lock.sh`,
`scripts/mt3000-bench/second-purchase-e2e.sh`, `scripts/signet-faucet/deploy.sh`, `lib/deploy.py`,
`lib/router.py` (its mutators), `lib/reseller_mode.py`, `lib/venue.py`, `lib/clients/container.py`,
`tests/helpers/router-config.mjs`, `tests/helpers/router-packages.mjs`, and the Makefile's
`hw-deploy` / `deploy-*` / `setup-fresh` targets — plus `bench-cycle.sh --no-flash`. A second
class creates or runs VMs instead of writing a device and is not gated either: `scripts/virtual-lab.py`
(its image default is 25.12.7), the cloud worker (`lib/cloud_lab/worker/*`, `shc_submit.py`, `gcp.py`),
`bake-snapshot.py`, `shc-run-baked.py`, `conwrt-vpn-bootstrap.sh`, `upgrade-emulation/*`,
`installer/lab_vm.py`. That follow-up decides, class by class, whether a non-flashing writer on a
below-minimum device refuses or warns; until then the session gate is what stands between such a
device and a pytest run.

**Defaults** name 25.12.7 wherever the release publishes the image (checked against the
release's own `sha256sums` on 2026-12-26): the bench images, the local-VM image, the ASU build,
the wipe-to-vanilla and COMFAST imagebuilder scripts, the rig switch upgrade, the glinet-flash
spec's default image. Pins that sit in a path flashing or booting something else were **not**
moved and say why where they live:

- the AP3915i golden/rollback images in `scripts/rig-flash.sh` — on the TFTP path (`tftpboot` + `bootm`) both release lines boot; on the flash path (`sf read` + `bootm`) 25.12.6 and 25.12.7 boot from flash at load address 0x83600000 — the old “6.12 fails via sf read” result came from a unit whose CFG1 `boot_openwrt` still loads to 0x88000000, an address on which the 24.10.8 image fails too; so
  units whose CFG1 `boot_openwrt` still loads to 0x88000000, or that depend on `run boot_net`,
  flash-boot no release. Moving the pin to 25.12.7 (ipq40xx sysupgrade `ab72e7c1…`, 9,699,920
  bytes) is a bench rehearsal that verifies each unit's load address first;
- the opkg-era x86 cloud lane and its 24.10.x bootstrap (a re-bake, not a pin);
- the installer e2e bound to a baked 24.10 VM;
- the Cudy stage-1 transitional image (a vendor-signed snapshot, the only image the vendor UI
  accepts; stage 2 replaces it with 25.12.7 immediately).
