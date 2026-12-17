# Mining interop lane

Run `npm ci && npm run test:mining` (Playwright API tests, no browser).
Set `MINING_GO_SRC=/path/to/go-checkout/src` to enable real Go library processes;
set `MINING_ESP32_SRC=/path/to/tollgate-esp32` for the host-compiled firmware
`build_header` cross-check. Source drift/compiler errors fail, never silently skip.
The current Go package must contain the W2 mining API (PR #1283).

Every run prints `MINING_SUMMARY` JSON and writes
`test-results/mining/summary.json`, including skip reasons. With no source,
only oracle controls run; this is NOT implementation verification.

## Evidence boundaries

The adapter links the actual mining package, binds only 127.0.0.1 and substitutes
an observable entitlement sink and deterministic peer identity. It is not the
full router daemon, firewall, merchant wallet or physical internet access.
A fixed job with deliberately easy difficulty permits bounded local work; there
is no upstream pool or real money. The independent JS oracle uses Bitcoin LE
integers, raw hash bytes and SHA256d. The firmware source function is extracted
and compiled unchanged, not simulated. Its comparison uses the *same* job read
from the Go endpoint, not independently obtained board jobs.

The configured share difficulty is approximately the compact fixture target;
these tests do not assume production share difficulty equals network nbits.

## Six scenarios and explicit signals

| Scenario | Current execution | Failure signal |
|---|---|---|
| S1 laptop -> ESP32 | SKIP; board driver absent | S1_NO_CREDIT |
| S2 laptop -> gateway | local real mining package | S2_SHARE_NOT_ACCEPTED / S2_NO_CREDIT |
| S3 ESP32 -> gateway reseller | SKIP; autonomous miner driver absent | S3_AUTO_SUBMISSION_MISSING |
| S4 gateway -> ESP32 | SKIP; gateway miner driver absent | S4_CREDIT_UNCHANGED |
| S5 ESP32 <-> ESP32 | SKIP; paired board driver absent | S5_NO_ACCEPTED_WORK |
| S6 spent work -> second gateway | two independent real library processes | S6_CROSS_GATEWAY_DOUBLE_CREDIT |

S6 first requires actual acceptance AND credit on A, verifies equal jobs on B,
then requires unchanged credit on B. Independent per-process deduplication is
not a shared settlement authority: this check is expected to stay RED until
work is gateway-bound or upstream settlement/dedup coordinates gateways.
This is raw share reuse, **not Cashu SPENT/21023 token verification**.

Hardware slots are intentionally NOT implemented or advertised as passing.
Before making them runnable, integrate existing board identity/bench leases,
real miner action, and entitlement observables. No env flag currently turns
those slots into physical tests. Full coverage of process error paths and the
reporter remains outstanding; three oracle controls are not full harness coverage.

Existing Python PR #360 has a separate mining-contract/mock lane. Consolidate
with that PR before merging both; do not infer product correctness from mocks.
