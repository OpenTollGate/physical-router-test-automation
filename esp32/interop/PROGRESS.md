# Interop scenario coverage — mining / ehash

The plan (`docs/plans/ehash-interop-revival.md` in `tollgate-esp32`) moves the
interop scenarios into PRTA, because router-visible evidence belongs here. This
is the coverage ledger: which scenario is covered by an automated test, and for
the rest, why it is still manual.

Source of truth for the older, still-manual list is
`tollgate-esp32/interop/PROGRESS.md` (mint alignment, wallet funding, reseller
and ESP32↔ESP32 settlement). Nothing in that file is marked done by this one.

## Automated — mining wire contract

| Scenario | Test | Needs | Covered |
|---|---|---|---|
| S1 job shape (7 fields, 64-hex hashes, uint32 id) | `test_mining_api.py::test_s1_job_shape`, `::test_s1_job_is_stable_enough_to_be_read_twice` | a gateway | yes |
| S2 freshness — dead job refused | `::test_s2_share_for_a_job_the_gateway_does_not_hold_is_stale` | a gateway | yes |
| S2 freshness — rotation | `::test_s2_rotation_makes_the_previous_job_stale` | a gateway **and a block landing mid-run** | automatic when it happens, skips otherwise |
| S3 share happy path | `::test_s3_valid_share_returns_a_well_formed_answer` | a gateway | yes |
| S3 acceptance | `::test_s3_accepted_share_is_reported_as_accepted` | a gateway **and a live pool** | automatic when a pool accepts, skips otherwise |
| S4 rejections (exact strings) | `::test_s4_*` (8 tests) | a gateway | yes |
| S5 replay refused | `::test_s5_replaying_the_same_share_is_not_credited_twice` | a gateway **and a credit observable** | yes when `/mining/stats` or a live `/usage` exists; otherwise skips |
| S5 observable really moves | `::test_s5_the_observable_actually_moves_for_a_novel_share` | same | yes, and it is what stops S5 being a false pass |
| S6 ehash packet round trip | `test_mining_contract_units.py` (23 tests) | nothing | yes — offline, plus a byte-for-byte comparison against the real C |
| suite discriminates | `test_mining_suite_selfcheck.py` (6 tests) | nothing | yes — proves each scenario fails against a stub with that defect |

Run counts actually observed: 29 passed offline
(`test_mining_contract_units.py` + `test_mining_suite_selfcheck.py`, with
`TOLLGATE_ESP32_SRC` set); 29 passed / 17 skipped with `-m mining`.

## Still manual, and why

| Item | Why it cannot be automated yet |
|---|---|
| Any S1–S5 result against real hardware | No gateway answered `:2121` from the build host (`10.185.47.1`, `10.192.45.1`, `10.74.63.1`, `10.47.41.1`). The tests are ready; the target is not. |
| S5 on a gateway with no credit observable | There is no honest counter to read. Asserting on `accepted` alone would be a guess about internals. A skip is the correct verdict until an observable exists. |
| Cross-implementation direction (ESP32 client → Go gateway) | The Go module serves no `/mining/job` yet. Until it does, the ESP32 client has nowhere to mine; the scenario is written but unexercisable. |
| Laptop → ESP32 / router payment (`kind:1022`) | Cashu token minting and captive-portal auth — separate files, separate hardware needs. Covered by `tests/` and `esp32/tests/test_api.py`, not by this suite. |
| Reseller and ESP32↔ESP32 settlement | Needs two boards flashed with distinct identities and funded wallets; the leases exist (`lib/bench_lock.py`) but no board was available. |

## Rule this ledger follows

A scenario is only marked covered if a test asserts it **and** that test has
been observed failing when the behaviour is wrong. That is what
`test_mining_suite_selfcheck.py` exists to supply; without it, "covered" would
mean "there is a file with an assert in it".
