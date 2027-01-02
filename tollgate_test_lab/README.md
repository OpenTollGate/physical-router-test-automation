# TollGate Test Lab: isolated GNU Taler protocol checks

This opt-in PRTA lane uses real disposable wallet, merchant, exchange and
libeufin-bank processes with TESTKUDOS only. It is not a router deployment
entry point. Do **not** use the root pytest configuration or hardware targets.

## Build and run (repository root)

Prerequisites: Linux x86-64, Docker daemon access, Python 3 and pytest on the
host and sufficient disk/RAM. First recover the authenticated package bundle
from public repositories using the command below; no maintainer-private cache
is required while those exact public artifacts remain available. Recovery needs
network; only base/frontend retrieval needs network during the subsequent build.
Package installation in the final image and runtime services have no external network. Clear inherited
router/device/cloud settings; the entry point refuses unsafe defaults.

```sh
# Fetch the existing delivery PR; record and retain its exact revision.
# For a repeat run, check out that recorded SHA rather than refetching a moving PR.
git clone https://github.com/OpenTollGate/physical-router-test-automation.git lab
cd lab
git fetch origin pull/434/head
git checkout --detach FETCH_HEAD
git rev-parse HEAD
# Compare this SHA with the verification revisions recorded below and in PR #434.

# Recover into a NEW, gitignored directory, not a maintainer's private cache.
# This container has network solely for authenticated dependency retrieval.
mkdir -p results/dependency-recovery
# Inner timeout ensures cleanup even if the client-side operation is interrupted.
docker run --rm --name taler-package-recovery \
  --mount type=bind,src="$PWD/tollgate_test_lab/p03",dst=/lock,readonly \
  --mount type=bind,src="$PWD/results/dependency-recovery",dst=/output \
  debian:trixie@sha256:db311a288aef4e4e0a3c2c1de9a948150774c7a16ac449fc117c899faff8902c \
  timeout 840 sh /lock/recover-packages.sh

# No reuse of application/package RUN layers. The digest-pinned base and
# Dockerfile frontend may still be present locally; retain the build log.
docker build --pull --no-cache --progress=plain \
  --build-context packages="$PWD/results/dependency-recovery/debs" \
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

`p03/recover-packages.sh` implements the command above in a disposable pinned
base, without an existing lab image, package cache or private key. It bootstraps
HTTPS tooling from Debian's signed HTTP snapshot metadata (the minimal base may
lack CA certificates), then uses HTTPS and the hash-pinned public Taler key.
Apt signature/hash validation remains enabled throughout. It downloads exact
`name:architecture=version` entries, verifies all committed archive hashes and
preserves InRelease/Packages indexes with the bundle. This is dependency
retrieval only, not a payment or image-build acceptance test. Do not run this
root-level provisioning script on the host. Output can be root-owned; retain it
privately and supply only its `debs` directory as the named build context.

Private image/archive preservation is a separate recovery safeguard, **not** an
independently obtainable dependency source. Taler's repository is moving:
future availability is not guaranteed. If a key hash, signature, exact version
or archive hash fails, stop and retain the error; do not silently substitute a
maintainer cache, update the lock, disable authentication or claim a public
rebuild succeeded. A missing artifact is an explicit reconstruction blocker.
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

## Sanitized verification matrix

Runtime-tested source: `c878b9463a54fc9f2b0d08f0afb29e99cde870f9`, clean
Linux amd64 checkout. Commands above use fresh local run IDs and the image
built on the developer's machine; image IDs are not portable registry pins.
Later documentation/recovery changes do not imply another payment run.

| Check | Observed result at runtime-tested source |
| --- | --- |
| Full isolated unit suite | 549 passed, 1 deselected; 661.98 seconds |
| Clean final-image build | 304 archive hashes and complete installed inventory match; package RUN uncached/network disabled |
| Real acceptance | 1 passed, 549 deselected; 675.75 seconds; schema 10/T18–T20 |
| Restricted purchase | Merchant HTTPS allowed, forbidden paths denied; wallet receipt validated |
| Seller settlement | Observed and validated separately from buyer refresh |
| Cleanup | Container/scratch removed; firewall, ports, services, PostgreSQL and temporary files cleaned |
| Private archive restore | Checksum, same-daemon reload and offline inventory use verified; not an empty-daemon recovery test |
| Router/Android/manual human validation | NOT RUN; no human sign-off or production claim |

The runtime-tested rebuild reused a private authenticated package bundle plus
cached pinned base/frontend, not package RUN layers. The public recovery path
above is separate; its current validation status is recorded in the PR. No
private archive or raw run output is required to read these instructions.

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
