# FIPS resale settlement — the acceptance matrix that does not exist yet

**Status: proposed acceptance criteria. Nothing in this document has been run.**
Every row is a test this programme needs; none of them is a test this
programme has. Do not read a ✅ anywhere below — there are none.

## Why this document exists

The fips resale chain has been argued about for weeks and each part of it has
been demonstrated somewhere:

| Part | Demonstrated where | What it proves |
|---|---|---|
| an exit sells packages and is found | fr34aky/fips-exit 0.7.0 | the exit works |
| a whole LAN is carried through a paid exit | `fips-exit-client` 0.6.0, OpenWrt package | the tunnel works |
| a phone buys from an exit | fips2go 0.16.0 | a buyer works |
| TollGate serves a purchase, with a payment-verifier seam | tollgate-module-basic-go PR #1266 | a handler works |
| a TollGate router forwards customers, metered | this repo's existing suites | forwarding works |

**No test combines them.** Nothing in this repository — or in either project —
takes a physical router, a physical exit, a real mint, a first-token purchase
and a customer whose traffic actually flows, and then asserts that money moved
*and* that service stopped when it should. That combination is the entire claim
under discussion, and it is currently an argument rather than a measurement.

This file is the measurement, written down before anyone runs it, so that nobody
can quietly pass it by running something easier.

## The four facts that must never be conflated

Most of the confusion this matrix resolves comes from one substitution: a
process that is running is treated as a path that is carrying. The tests below
keep four separate observations apart.

1. **Settlement** — the exit redeemed the buyer's proofs at the mint, and that
   redemption is durable and reconcilable.
2. **Entitlement** — the exit's authenticated account state says this buyer may
   carry *N* more bytes / units.
3. **Delivery** — a packet sent from a *customer device* actually reached a
   destination through the selected path.
4. **Policy** — the seller's decision to sell or not, derived from the above.

A test that asserts (3) by running `curl` **on the router** proves (3) only for
the router's own traffic. Under `fips-exit-client`'s `MODE=network`, router-origin
traffic keeps the router's own uplink, so such a test passes while every
customer is dead. That is the single most likely way to build a green suite that
certifies nothing, and §D is written against it.

## Preconditions

- **No mainnet.** A test mint on test infrastructure, or a local mint container
  with a pinned keyset. Any row that would touch real sats is out of scope and
  must be marked `MANUAL-ONLY` rather than attempted.
- **Pinned artefacts.** Record the exit binary sha256 and version, the
  `fips-exit-client` package sha256, the router firmware version and the
  TollGate module commit. A row without these is not evidence.
- **A customer device that is not the router.** A second machine attached to the
  router's customer network, with its own counters. Where the row says
  *customer*, it means this device, never the router.
- **Clock statement.** Wall-clock differences between router, exit, mint and the
  test host are recorded. Several invariants below are time-sensitive and a
  skewed clock silently changes the verdict.

## A · Settlement before admission

| # | Test | Passes when | Evidence |
|---|---|---|---|
| A1 | Compatible token buys a package | exit credits the package **and** the mint shows the proofs spent under the exit's keyset | mint query + exit account reply + timestamps |
| A2 | Incompatible mint is refused, no access | exit refuses; no account is created; the customer is told why; the token is not partially consumed | exit reply + `clients.conf` unchanged |
| A3 | Wrong unit is refused, no access | as A2 | as A2 |
| A4 | Token below the package price is refused | as A2, and the shortfall is reported in the exit's own units | as A2 |
| A5 | Token above price + tolerance is refused or returns change per the exit's documented rule | the documented behaviour is reproduced exactly, not "approximately" | exit reply + mint state |
| A6 | Duplicate submission of one token | exactly one credit; second attempt refused as spent; no double grant | mint spent-set + exit accounts + two request logs |
| A7 | Two exits, same token | exactly one settles; the other refuses; the loss is bounded to one package | both exits' replies + mint state |

**A1 is the row this whole document exists for.** "The exit said yes" is not
settlement. Until the mint shows those proofs spent, the only evidence is that a
program agreed with itself.

## B · Ambiguity, crash and replay

The failure this section exists to prevent: an operator sees a timeout, assumes
failure, and pays twice. Every row here has the same shape — *the answer is
unknown, and the obligation is to reconcile, not to retry.*

| # | Test | Passes when |
|---|---|---|
| B1 | Timeout after the exit submitted the swap | on restart the buyer reconciles and does **not** issue a second token; final state is either granted-once or definitively-refused |
| B2 | Kill the buyer mid-purchase | durable intent exists before the call; restart finds it; no orphan token, no second spend |
| B3 | Kill the exit mid-redemption | exit reconciles its own intent; a retry of the same token does not double-grant |
| B4 | Power-cut the router during a purchase | after boot the buyer's state is one of {pending→reconciled, granted-once, refused}; never two grants |
| B5 | Replay an old successful purchase request | refused as replay; no credit |
| B6 | Restore a stale wallet/state backup | the restore cannot resurrect spent proofs as unspent; the test states what protection is relied on and whether it holds |

## C · Bootstrap: the first whole token

The zero-float case. The router has no uplink of its own; a customer's first
proof is the only value in the system.

| # | Test | Passes when |
|---|---|---|
| C1 | First customer proof forwarded **whole and unspent** | the exit receives exactly one token of the customer's whole value; no split, no swap, no first-transaction margin is observable in the mint's view |
| C2 | Mint/unit/fee/package compatibility gate | an incompatible first proof is refused **before** forwarding, with the reason surfaced to the operator; no value is stranded at the exit |
| C3 | Successful settlement before access | the customer's session opens only after the mint shows the forwarded proofs spent |
| C4 | Exactly one downstream credit | the router's own ledger credits the customer once; the router never also redeems the same proof locally |
| C4b | Failure of C3 | the customer is not charged and not admitted; the router's state says what happened to the proof and whether it is recoverable |
| C5 | Insufficient first proof | refused cleanly; the proof is not partially consumed; the customer keeps their value |
| C6 | No funded wallet required | a router with an empty wallet and no prior float completes C1–C3 for the first customer |

**C6 is a policy assertion, not a convenience.** If the implementation quietly
requires a pre-funded wallet, the zero-float bootstrap does not exist and this
row fails.

## D · Delivery, measured from the customer

| # | Test | Passes when |
|---|---|---|
| D1 | Customer fetch through the selected path | the **customer device** fetches a bounded payload with expected content; bytes and duration recorded |
| D2 | Router-WAN decoy | with the customer path deliberately broken and the router's own uplink healthy, the seller must **not** report delivery up. This row fails if any implementation measures the router's egress |
| D3 | DNS through the path | the customer resolves a name through the selected path, not the router's resolver |
| D4 | IPv4 and IPv6 recorded separately | a path that carries one family and not the other is reported as such, not as up |
| D5 | Degraded is not up | a path that answers but under-delivers the sold rate is reported `degraded` or `down` by policy, never `up` |

D2 is the anti-cheat row. It is written to fail on the most likely wrong
implementation.

## E · Sales and advertising stop

| # | Test | Passes when |
|---|---|---|
| E1 | Break the path, then attempt a purchase | new paid sale refused; no money accepted; existing sessions unaffected |
| E2 | Advertising withdrawn | paid advert stops being published; the withdrawal is observable at the relay within one TTL, and the test records that previously-cached adverts can outlive the withdrawal |
| E3 | Stale evidence | with the status file frozen (process alive, evidence not updating), sales stop once freshness expires — a live process is not fresh evidence |
| E4 | Unknown is not up | absent status file, absent settlement evidence, or absent probe → `unknown` → no new sales |
| E5 | Notice is not enforcement | a customer notice is emitted, and the sale is refused **independently** of whether the notice was delivered |
| E6 | Recovery | when the path returns and evidence is fresh, sales resume without operator action, and the test states the hysteresis used |

## F · Lifecycle and platform

| # | Test | Passes when |
|---|---|---|
| F1 | Package exhaustion | the exit cuts off at the documented boundary; the seller stops selling before accepting money it cannot deliver |
| F2 | Expiry (`until`) | an account that expires stops carrying at the documented instant, and a shortening of the window is either refused or explicitly honoured per the API's contract |
| F3 | Exit restart | accounts are reconstructed or the loss is reported; a paying customer is not silently double-charged |
| F4 | `fw4 reload` | firewall state survives or is restored; paid customers are not silently unshaped/uncounted |
| F5 | Router reboot | all of the above hold after a cold boot |
| F6 | Keyset rotation mid-package | a package bought under an older keyset keeps working, or the refusal is explicit and surfaced |
| F7 | Clock skew | with the router's clock ahead by the configured allowance, a package is not voided at birth |

## What this matrix does not cover

Stated so that a green run cannot be mistaken for more than it is:

- **Mainnet money.** Out of scope by policy. Any row needing it is `MANUAL-ONLY`.
- **Multi-hop resale.** A middle hop cannot redeem, so it cannot settle. If a
  future design names a redemption authority and its trust model, that design
  needs its own matrix.
- **Recipient-locked offline acceptance.** A bounded credit mode, if implemented,
  needs its own rows for ledger atomicity, replay and deferred redemption.
- **Byzantine exit behaviour.** This matrix tests that money moved and service
  stopped; it does not prove an exit cannot lie about usage in ways no probe
  detects.
- **Scale.** One router, one exit, one customer. Not a fleet.

## How to report a run

Every run records: the four pinned artefacts, the clock statement, per-row
verdict with the raw command and its output, and an explicit list of rows not
run with the reason. A row that was skipped is `NOT RUN — <reason>`, never
omitted. A run with interference is `INVALID`, not `PASS`.

The failure this reporting shape prevents is a summary that says "all green"
when the truth was "the tests that were easy to run passed."
