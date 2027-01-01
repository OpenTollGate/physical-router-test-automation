# Reviving ehash interop, and teaching the installer to flash miners

**Status:** plan, approved to implement
**Owners:** PRTA (interop + hardware), tollgate-esp32, tollgate-module-basic-go, tollgate-installer
**Date:** 2026-11-30

## 1. What the audit found, stated plainly

Three things are called "ehash". Two of them are not the same thing, and one of
them does not exist yet. That is the whole reason this plan is not a two-week
task.

| Thing | Where | State |
|---|---|---|
| Hashpool ehash | `vnprc`'s post, `mint.hashpool.dev` | **Live and earning.** A Cashu mint denominated in hashes. Not in any of our repos. |
| `ehash_relay` | `tollgate-esp32/components/ehash_relay/` | **237 lines + 78 passing tests.** A LoRa packet protocol: `TEMPLATE` / `NONCE` / `PAYMENT`, 9-byte header, CRC16-CCITT. **Nothing calls it.** |
| `/mining/job`, `/mining/share` | `tollgate-esp32/main/tollgate_api.c` | **Served and called** — the mining API and its client. **No ehash anywhere in either.** |
| ehash in the Go module | `tollgate-module-basic-go` | **Absent.** The 7 `grep` hits are `deriveHash` and a test name. |

So "make both support ehash" is not a port. It is **building an ehash token type
twice**, against a protocol that, on our side, is still a plan
(`PLAN_B2B_SETTLEMENT.md`) and a LoRa packet format with no caller.

The interop scaffold already exists and is almost entirely unrun:
`tollgate-esp32/interop/` has a 28 KB Makefile with five scenarios and a
`PROGRESS.md` where **every scenario checkbox is unticked**. PRTA has
`esp32/tests/` with 28 pytest tests, and **zero** ehash hits.

And the installer cannot flash either device: it deploys OpenWrt over **SSH +
`sysupgrade`**. There is no `esptool`, no serial path, and a Bitaxe is an
ESP32-S3 + BM1366 — **not an OpenWrt device**, so `sysupgrade` cannot reach it at
all.

## 2. The three workstreams

You asked to schedule all three readings of "ehash". They are not alternatives;
they stack, and each one is useful before the next.

```
  W1  LoRa relay      ──►  W2  Mining API      ──►  W3  Hashpool economics
  (wire protocol,          (stratum in,            (unit="hash" tokens,
   nothing calls it)        shares out)            real money)
       │                        │                        │
       └── make it live ────────┴── make it pay ────────┘
```

### W1 — Make `ehash_relay` reachable

`ehash_relay` is complete and tested as a wire format, and dead as a component.
Nothing links it: `main/CMakeLists.txt` has no `REQUIRES ehash_relay`, and `main/`
holds no `ehash_` call site.

- Add `ehash_relay` to the firmware's requirements and expose one entry point.
- Prove it end-to-end on hardware: two boards exchanging `TEMPLATE` down and
  `NONCE` up over the radio, with the CRC and hop counter verified at the far end.
- **Gate:** the 78 host tests still pass, plus a new on-target test that exercises
  a real relay hop. A component that builds but is never called is not support.

### W2 — The mining API, and an ehash endpoint on the Go side

This is the interop gap that actually matters, and it is one-directional today:

```
   esp32 (client)                    module-basic-go (gateway)
   remote_miner.c  ──── GET  /mining/job ────►   ❌ 404  (no such route)
                   ◄─── POST /mining/share ──   ❌ 404
```

`tollgate-esp32` both **serves** these routes (`tollgate_api.c:781`) and **calls**
them (`remote_miner.c:107`). The Go module serves neither, so an ESP32 cannot mine
through a router running our own gateway — which is exactly the cross-check the
user remembers.

- Implement `GET /mining/job` and `POST /mining/share` in the Go module, matching
  the esp32 wire shapes byte for byte.
- Pin both sides to **one** contract file, in PRTA, so neither drifts: request and
  response JSON, plus the share-validation rules.
- **Gate:** the contract vectors pass on both sides, and PRTA runs an ESP32 paying a
  real router.

### W3 — ehash as a token that pays

`unit="hash"` appears nowhere in either repo. This is the part that makes it a
*paid* network, and it is the part no one has written.

- Define the token type in both implementations against the same vectors.
- Accept an ehash token where a sat token is accepted today, with the unit carried
  through the receipt.
- **Gate:** a token minted at a hashpool-style mint buys access on both, and a spent
  one is refused with the same `21023` both sides already use.

## 3. Interop, revived through PRTA

PRTA already owns hardware acceptance — its engineering policy says router-visible
evidence belongs there. So the interop suite moves in rather than being duplicated.

```
        ┌──────────────────────── PRTA ────────────────────────┐
        │  contracts/ehash-vectors.json   ← single contract    │
        │  esp32/tests/test_ehash_interop.py                   │
        │  lib/bench_lock.py  (board leases, already there)     │
        └──────────┬───────────────────────┬───────────────────┘
                   │                       │
        ┌──────────▼────────┐   ┌──────────▼──────────┐
        │  tollgate-esp32   │   │ module-basic-go      │
        │  (Board A/B/C)    │   │ (OpenWrt router)     │
        └───────────────────┘   └─────────────────────┘
```

Six scenarios, each with a defined failure signal:

| # | Scenario | Proves | Failure signal |
|---|---|---|---|
| 1 | Laptop → ESP32 | esp32 gate works | no `kind:1022`; no internet after payment |
| 2 | Laptop → router | router gate works | same |
| 3 | ESP32 → router (reseller) | **cross-implementation interop** | auto-payment never fires |
| 4 | Router → ESP32 (reseller) | the other direction | wallet balance unchanged |
| 5 | ESP32 ↔ ESP32 | settlement between peers | no ehash token accepted |
| 6 | **Spent token, both sides** | replay refused | acceptance instead of `21023` |

Scenarios 1, 2 and 6 are cheap and run first. 3 and 4 are the actual interop
claim. 5 needs a second board flashed.

Boards are already addressed in `esp32/boards.env` (three MACs, three SSIDs) and
leased through `lib/bench_lock.py`, so contention is handled before it happens.

## 4. The installer and the two device classes

The installer is a Go binary that serves a web UI and deploys over SSH. Two new
device classes, and they need *different* mechanisms — this is why "flash bitaxes
and esp32" is not one feature:

```
   Device          Transport              Mechanism            Replaces
   ──────────────  ─────────────────────  ───────────────────  ────────────
   OpenWrt router  SSH (22)               sysupgrade / .apk    (exists)
   ESP32           USB serial (/dev/tty*)  esptool             (nothing)
   Bitaxe          none — it is a miner    stratum URL config   (nothing)
```

### ESP32 — serial flashing

Four serial ports are already present on the build host (`/dev/ttyACM0`,
`/dev/ttyUSB0-2`), so this is testable here.

- Detect ESP32-S3 boards over USB serial (VID/PID + `esptool` chip query).
- Flash a built firmware image, with the same pre-flight/post-condition discipline
  the router path already has (`flash_edge_cases_test.go` sets the bar).
- **Gate:** flash a real board, read the boot banner back over serial, and require
  the version string to match the image that was written.

### Bitaxe — stratum, not flashing

A Bitaxe runs its own factory firmware. Flashing it is not what makes it a TollGate
client — **pointing it at a pool is.** The installer writes a stratum URL and worker
name, and the miner earns hashes that become ehash.

- Collect a stratum endpoint + worker, validate reachability, write the config.
- Show the miner's first accepted share as the post-condition — a config that
  writes but never hashes is not configured.
- **Gate:** a real Bitaxe hashes and its shares appear at the pool.

## 5. Phasing

Each phase ends in a PR to its own repo, tested, before the next begins.

| Phase | Deliverable | Repo | Gate |
|---|---|---|---|
| P0 | This plan + contract skeleton | PRTA | PR open |
| P1 | `ehash_relay` linked + on-target test | tollgate-esp32 | 78 host tests + 1 hardware hop |
| P2 | `/mining/job` + `/mining/share` | module-basic-go | contract vectors, both sides |
| P3 | ehash token type | both | a token buys access; spent one refused |
| P4 | Interop scenarios 1, 2, 6 | PRTA | green on leased boards |
| P5 | Interop scenarios 3, 4 | PRTA | **the interop claim** |
| P6 | ESP32 serial flashing | tollgate-installer | banner read back matches image |
| P7 | Bitaxe stratum config | tollgate-installer | first accepted share observed |

P4 and P5 are where the honest answer to "does interop work" lives. Everything
before them is necessary and none of it is sufficient.

## 6. What would make me abandon this plan

Stated up front, because a plan with no failure condition is a wish:

- If Hashpool's `unit="hash"` tokens turn out **not** to be redeemable for sats at
  a rate an operator can price, W3 is a dead end and ehash is only a mining
  accounting unit — useful, but not a payment rail.
- If ESP32 cross-implementation payment works but **only** with the Go module's
  unauthenticated mining API, then the free-mining bootstrap is a hole a real
  deployment must close, and the scenarios will say so.
- If the Bitaxe cannot be configured without flashing, P7 changes shape — but the
  evidence says a stratum URL is enough, which is why it is scoped that way.
