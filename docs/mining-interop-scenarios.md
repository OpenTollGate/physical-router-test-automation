# Mining / ehash interop scenarios — what is automated, what is not

Status: **automated and run offline. Not yet run against a real gateway.**
Date: 2026-11-30

## The gap this fills

The interop scenarios in `tollgate-esp32/interop/` have never executed against a
Go gateway, because `tollgate-module-basic-go` served no `/mining/job` and no
`/mining/share`. `tollgate-esp32` serves and calls both
(`main/tollgate_api.c`, `main/remote_miner.c`); the router side answered 404.

These scenarios are written against the wire contract, not against either
implementation, so the same file runs against the ESP32 today and the Go gateway
once its routes land. Nothing here needs a board.

## What runs, per scenario

| Scenario | File | Needs | Failure signal |
|---|---|---|---|
| S1 job shape | `test_mining_api.py::test_s1_*` | gateway | names the field/type that is wrong; a 64-char hash of the wrong length says so with the length |
| S2 freshness | `test_mining_api.py::test_s2_*` | gateway | a share for a job the gateway does not hold must be `400 {"error":"stale job"}`; the deterministic check does not need a block to land |
| S3 share happy path | `test_mining_api.py::test_s3_*` | gateway | 200 with `accepted:bool` and `hashrate_ghs >= 0` |
| S4 rejections | `test_mining_api.py::test_s4_*` | gateway | exact error strings, asserted literally |
| S5 replay | `test_mining_api.py::test_s5_*` | gateway **and** a credit observable | the counter must move for a novel share and must not move for the identical body replayed |
| S6 ehash round trip | `test_mining_contract_units.py` | nothing | pack/unpack, CRC16, byte-for-byte agreement with the C |
| Suite self-check | `test_mining_suite_selfcheck.py` | nothing | proves each scenario fails against a stub with that specific defect |

## Honest skips

Every hardware-dependent test calls `pytest.skip` with a sentence naming what is
missing, and `esp32/tests/conftest.py` prints a block counting them:

```
  MINING/EHASH: 17 test(s) did NOT run
  Green here does not mean the mining API works. It means the
  target was missing, unreachable, or exposed no observable:
     17x  no mining target: set TOLLGATE_MINING_BASE=http://<host>:2121 ...
```

`test_mining_suite_selfcheck.py` is what stops that block from hiding a defect:
it runs the scenario file against a conformant stub (all pass), a replay-blind
stub (S5 fails), a stale-blind stub (S2 fails), a stub with no observable (S5
skips, never passes), and an unreachable port (everything skips).

## What remains manual, and why

1. **A real gateway on the other end.** No board or router answered on
   `:2121` from this host during this work (checked `10.185.47.1`,
   `10.192.45.1`, `10.74.63.1`, `10.47.41.1`), so S1–S5 have not been observed
   passing against real firmware. They pass against the stub, which proves the
   tests can pass and can fail — not that the firmware does.
2. **A real block landing between two reads** for S2's rotation case. The
   deterministic staleness check runs regardless; the rotation case skips and
   says so.
3. **S5 against a gateway with no credit observable.** If a target exposes
   neither `/mining/stats` nor a live `/usage` session, S5 skips. That is the
   correct outcome — a pass would be meaningless — but it means replay refusal
   is unproven on that target until an observable exists.
4. **A live upstream pool.** If the pool rejects shares, S3's acceptance case
   and S5 skip rather than fail, because a pool rejection is pool state, not a
   wire contract violation.

## Running it

```
# offline, no target needed
make pytest-mining-units        # S6 + C cross-check (needs TOLLGATE_ESP32_SRC)
make pytest-mining-selfcheck    # proves the suite discriminates

# against a gateway
make pytest-mining TOLLGATE_MINING_BASE=http://10.47.41.1:2121
```

`TOLLGATE_ESP32_SRC` defaults to `$HOME/repos/tollgate-esp32` in the Makefile.
