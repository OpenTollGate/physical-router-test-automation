# TollGate provision deploy — provision.v1 as the backend delivery layer

How PRTA deploys the TollGate backends (`tmbg` — the Go backend;
`tollgate-rs` — the experimental Rust backend) to a DUT through
conwrt's `provision.v1` (Amperstrand/conwrt `docs/PROVISION-V1.md` +
`docs/PROVISION-PRTA.md`) instead of the legacy
`scp` + `apk add --allow-untrusted` hop chain.

## The flow

```
ensure venue
  → lib.provision.adopt_provisiond (ONCE per DUT: the agent, the procd
    init, the device key + fleet pub — the P2 flow)
  → lib.provision.deploy_provision:
        conwrt provision artifact   (the backend build, sha256-addressed)
        conwrt provision envelope   (profile.v1 + artifact refs, sealed
                                     per device, fleet-signed)
        [provisiond converges on its own poll interval]
        wait_for_ack                (the ledger: epoch + checks green)
        oracle                      (conwrt profile check — independent)
  → the venue's pre-tier fixtures (wallet reset, the mint pin) via ssh
  → suite() — the tiers run against a PROVEN backend state
```

## Why

- **Integrity**: the artifact's digest is fleet-signed inside the
  envelope and verified on-device before install. No
  `--allow-untrusted`; no unauthenticated hops.
- **The gate**: the tiers start only after `profile check` reads the
  DUT in sync — never a half-installed backend.
- **Provenance**: the ack ledger records which epoch (which build) ran
  where, and when.
- **Safety**: network-touching deploys ride the deadman; a failed
  check leaves the epoch unadvanced (retry or reseal).

## The pieces

| Piece | Where |
|---|---|
| `lib/provision.py` | `deploy_provision`, `adopt_provisiond`, `wait_for_ack`, `oracle` |
| The DUT profile | `configs/tollgate-backend.toml` (deps, the service, rogue-off) |
| The backend build | the implementation repos' CI artifacts (the raw binary) |
| The conwrt side | `CONWRT_BIN` (a conwrt with the `provision` subcommands; env-overridable) |

Per-TEST fixtures (the wallet reset, the mint pin in
`/etc/tollgate/config.json`) stay SSH-side: they are test state, not
desired state — the profile deliberately does not own them.

## Requirements

- A conwrt binary with `provision artifact` + `envelope --artifact`
  (Amperstrand/conwrt #1378+) — `CONWRT_BIN=/path/to/conwrt`.
- The DUT: OpenWrt with provisiond adopted (`adopt_provisiond`).
- Fleet keys: the salt file + the signing seed (TEST keys for CI/VMs;
  the real ones live SOPS-encrypted in the bench store).
- The serve: `conwrt provision serve` bound where the DUT reaches it
  (the VM venue: any host bind — the guest sees the host as
  `10.0.2.2`).
