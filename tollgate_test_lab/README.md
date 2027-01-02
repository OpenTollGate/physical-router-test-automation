# TollGate Test Lab: isolated GNU Taler protocol checks

This opt-in PRTA lane uses real disposable wallet, merchant, exchange and
libeufin-bank processes with TESTKUDOS only. It is not a router deployment
entry point. Do **not** use the root pytest configuration or hardware targets.

## Build and run (repository root)

Prerequisites: Linux x86-64, Docker daemon access, Python 3 and pytest on the
host, sufficient disk/RAM, and the authenticated package bundle described below.
Only base/frontend retrieval needs network during build; package installation and
runtime services have no external network. Clear inherited
router/device/cloud settings; the entry point refuses unsafe defaults.

```sh
# New checkout of the exact tested feature revision, not a moving branch:
git clone https://github.com/OpenTollGate/physical-router-test-automation.git lab
cd lab
git checkout --detach <tested-feature-commit>

# No reuse of application/package RUN layers. The digest-pinned base and
# Dockerfile frontend may still be present locally; retain the build log.
docker build --pull --no-cache --progress=plain \
  --build-context packages=/absolute/path/to/authenticated/debs \
  -t tollgate-taler-lab:local -f tollgate_test_lab/p03/Dockerfile .

# The runner accepts a local image ID as an identity pin; this is NOT a
# dependency lock or a published registry digest.
IMAGE="tollgate-taler-lab@$(docker image inspect tollgate-taler-lab:local --format '{{.Id}}')"
python3 -m tollgate_test_lab.local_pytest --suite unit \
  --timeout 1000 --run-id unit-001 --results-dir results
python3 -m tollgate_test_lab.local_pytest --suite real \
  --isolation docker --isolation-image "$IMAGE" \
  --target https://bank.taler.test:8443/ \
  --target https://exchange.taler.test:8443/ \
  --target https://merchant.taler.test:8443/ \
  --allow bank.taler.test --allow exchange.taler.test --allow merchant.taler.test \
  --timeout 1000 --run-id real-001 --results-dir results
```

Use a new run ID every time; preserve failed runs. Inspect `run.json` for
PASS, `verification_valid`, `cleanup_ok`, image identity and source revision.
A unit/mock report is not a real checkout. `verification.json` contains the
sanitized service observations; `stdout.log`/`stderr.log` are also sanitized.
Keep **all** results private and gitignored; sanitization is defense in depth,
not permission to publish raw evidence. Never supply real wallets or credentials.

## Locked packages and recovery

`p03/packages.lock.tsv` is the complete sorted name/architecture/version inventory
(including bootstrap and transitive packages), not just an apt wish list.
`packages.sha256` fixes all 304 archives. `packages.sources.json` records their
repository-relative paths and authenticated index identities. The build checks
archive hashes, installs with BuildKit network disabled, and rejects
any missing, additional, changed-version or changed-architecture installed package.
The digest-pinned base is still a required input; linux/amd64 only.

The reference artifacts were recovered using apt's normal signature verification:

- Debian main and updates: `https://snapshot.debian.org/archive/debian/20270102T000000Z/`
- Debian security: `https://snapshot.debian.org/archive/debian-security/20270102T000000Z/`
- Suites `trixie`, `trixie-updates`, `trixie-security`, component `main`, Debian
  archive keyring from the pinned base. Disable **expiry only** for historical
  snapshots (`Check-Valid-Until: no`), never signature or hash validation.
- Taler: `https://deb.taler.net/apt/debian`, suite `trixie`, component `main`,
  Signed-By Taler key SHA256
  `173823431a6bdaf06d315cd86b2c50937eafac986eb8f127b2953210fba6b79c`.

In a disposable recovery container with these sources, run `apt-get update`,
then download each `name:architecture=version` from the lock. Preserve InRelease
and Packages indexes; check each archive's SHA256 against its signed-index entry
and the committed hashes. Keep the resulting bundle **privately**, outside build
scratch; supply only its `debs` directory as the named build context. Taler's
repository is moving: future availability is not guaranteed. Missing artifacts
are a blocker, not permission to change versions or use unauthenticated files.
No images or package binaries are distributed by this repository.

For offline runtime recovery, privately `docker image save` the tested image,
record its SHA256 and architecture, verify `sha256sum -c`, then `docker image load`
and verify offline executable/inventory use without removing the original. This
is distinct from rebuilding from the pinned base and authenticated package bundle.
Record cached base/frontend/bundle inputs honestly. No byte-for-byte image or
independently verified registry provenance claim is made. Intentional updates must
re-authenticate all artifacts, regenerate the full lock/hash/source records,
review the complete inventory diff, and rerun drift tests plus genuine restricted
checkout, settlement and cleanup before replacing a tested backup.

## Scenario and implementation map

The single real acceptance entry point is `p03/lab.py:TalerLab.run_acceptance`.
It currently executes the DNS purchase control (T12–T15), wallet TLS fault/control
extension (T16–T17), then exact/partial spend and delayed-refresh comparison
(T18–T20). It is not a selector for arbitrary historical cases. Older T06
validators/fixtures remain regression controls; selecting a unit test does not
select a real scenario. Schema 8 is the DNS baseline, 9 extends it with TLS,
and 10 extends that with refresh. Historical evidence is never rewritten.

`local_pytest.py` owns refusal checks, Docker lifecycle, report validation and
sanitization; `p03/lab.py` owns shared service/actor setup and historical controls.
Small TLS/refresh extensions and validators live in separate modules. The large
historical lab and fixture files remain technical debt: extend existing setup
seams, rather than copying another service stack or flattening all schemas.

## Scope and limitations

- **Stock Android NOT tested**; no browser wallet, captive OS validation,
  physical router/radio, Go adapter, traffic meter or actual entitlement grant.
  A product description of 100 MB is not a grant. No durable accounting/replay
  or blocked-download-to-usable demonstration is claimed by this lane.
- Private disposable CA and per-host SNI certificates, trusted only inside the
  container. CA/hostname failures must fail normally; no insecure TLS flags.
  Nothing installs trust, DNS, firewall or routes on the host.
- Docker `--network none`, read-only source mount and per-run output mount;
  container root has NET_ADMIN for container-local nftables. Buyer/seller run
  under separate nonprivileged UIDs. UID filtering on shared loopback is **not**
  separate actor network namespaces or a production security boundary.
- Prefunding precedes buyer restriction. Restricted buyer probes distinguish
  merchant HTTPS from denied exchange/bank/backend/IPv6/proxy paths. Seller
  exchange access and settlement are separate from buyer refresh. Pending
  refresh, refund and retained service credit are not interchangeable.
- NoDNS is deferred: ordinary local DNS and fixed hostname mapping already
  support validated TLS/SNI and real restricted purchases in this stack. Cold,
  warm, local-only and failed-resolution cases separate DNS queries from HTTP
  reachability; missing capture is unknown, not zero traffic. There is no
  demonstrated naming gap here that requires a new naming protocol. This does
  not prove stock Android or a real captive network behaves the same way.
