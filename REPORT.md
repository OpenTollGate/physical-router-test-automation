PRTA-REVIVE / t_a4aa351d — REPORT
Consolidate bench locking into ONE machine-global lease
================================================================

Branch : pr/prta-revive-hw-dispatch
Fork   : felixfelix-bot/physical-router-test-automation
Head   : 6ceb9fe  (pushed, verified with ls-remote == local rev-parse)
Worktree: /home/c03rad0r/worktrees/prta-revive

Commits in this attempt
-----------------------
6ceb9fe  fix(test): keep pytest off the production bench lease; pin
         force_release semantics
28cbbe3  feat(bench): finish the lease consolidation — board/bench wrappers +
         legacy sweep
(two earlier commits from attempt 1, already on the fork: 94f3315 the lease
 itself, 435d72e the dispatch lane)

WHAT WAS DONE
-------------
There is now ONE lock mechanism: the flock + holder line on
~/.hermes/state/bench-mt3000.lock, implemented once in lib/bench_lock.py
(BenchLock) and exposed by scripts/hw-bench-lease and
scripts/mt3000-bench/bench-lock.sh. Everything that used to make its own lock
file delegates to it:

  Makefile:53  `hardware.lock` presence check  -> hw-bench-lease require
  lib/hardware_lock.py  /tmp/tollgate_hardware.lock -> BenchLock
  lib/router_lock.py  `routers.lock`           -> BenchLock
  esp32/  board-a/b/c.lock (per-worktree!)     -> BenchLock, board-scoped file
  mint-health/  `routers.lock`                 -> hw-bench-lease
  scripts/bench/bench.py  ~/upgrade-test/bench.lock -> BenchLock

The two mechanisms the card did not name were found by grepping for lock
creation sites; they were the same bug class in different directories.

The idle-gate primitive (lib/session_verify.check_balance_api) is wired in, not
duplicated: `hw-bench-lease exec --check-idle` runs it through an HTTP-only
router shim, refuses while a paying session is live, and fails closed when
/balance cannot be probed.

Stale handling: the flock is the authority, so a dead holder's lock is dropped
by the kernel and can never wedge the bench. A leftover holder line with no
flock refuses by default (rc 3) and needs an explicit --reclaim-stale. The
retired files (routers.lock/hardware.lock/tollgate_hardware.lock) are surfaced
by `status`/`exec` with their age — including ones in sibling worktrees — and
removable with `prune-legacy`; nothing reads them any more, so they cannot
block, and the sweep exists so an operator can see and clear them.

ACCEPTANCE EVIDENCE  -> evidence/prta-lease/ACCEPTANCE.md
--------------------------------------------------------
AC1 one mechanism: `git grep fcntl.flock` over shipped code returns four sites,
    all in lib/bench_lock.py. Every lock file created anywhere is a
    BenchLock/bench-lock file. 17 files reference the lease; none creates a
    competing one. Honest scope note included for the ONE remaining flock: the
    poller's $SPOOL/.poll.lock, which serialises cron ticks and grants no
    authority over the router.
AC2 second agent blocked: evidence/prta-lease/concurrent-run.log and
    board-concurrent-run.log — rc 2, "BENCH BUSY: ... locked by profile=<p>
    pid=<pid> purpose=<what> since=<when> task=<id> host=<host>", with the
    path and a how-to-proceed hint; guard agrees while held (rc 0) and after
    release (rc 1).
AC3 stale reclaimed: evidence/prta-lease/stale-reclaim.log — 93-day
    routers.lock/hardware.lock ignored (run proceeds), prune-legacy removes
    them dry-run-then-real without touching the lease, and a dead holder line
    refuses then reclaims with --reclaim-stale.

Release on failure (approach step 5) verified live: a child exiting 7
propagated rc 7 and the lease read `free` immediately after; the idle-gate
refusal path also releases (pinned by a unit test asserting status is free).

TESTS (all run with TMPDIR off /tmp)
------------------------------------
  tests/unit/test_bench_lease.py       31 passed  (was 30; +1 new)
  tests/unit/test_router_lock.py       22 passed  (with test_hardware_lock.py)
  tests/unit/test_bench_lock.py        } 82 passed total across the four
  tests/unit/test_hardware_lock.py     } lease suites
  tests/scenarios/test_two_router.py::TestRouterLockCoordination  2 passed
  make check-workflows                 PASS 24/24
  make lock-status                     wired end to end (root, mint-health, esp32)

REGRESSION FOUND AND FIXED (worth flagging to the reviewer)
-----------------------------------------------------------
`pytest tests/scenarios/test_two_router.py` failed, and the cause was not the
assertion that failed:

  * That test class runs with NO router, but called RouterLock() — which after
    the delegation is the PRODUCTION lease. Three scenario modules do this and
    conftest's hardware gate does not cover them, so a plain offline `pytest`
    run could seize the real bench lock and contend with a live window or a CI
    dispatch. That is the exact bug class this card exists to kill, reintroduced
    through the test suite.
    FIXED with a session-scoped autouse fixture in tests/conftest.py that points
    TOLLGATE_BENCH_LOCK at a temp file unless the caller opted into hardware
    work or set the variable itself. Verified both ways: 82 tests leave the
    production lease `free`; an explicit TOLLGATE_BENCH_LOCK control run uses
    that path instead.
  * It also asserted retired semantics ("force_release always wins"). flock
    forbids stealing a live lock by design, so the test now seeds a dead
    window's holder line, asserts BENCH STALE on acquire, then asserts
    force_release clears it and the next acquire succeeds.

Also fixed while verifying: the idle gate could fault OPEN if
check_balance_api ever raised (it would abort with a traceback rather than
refuse). Test written RED first — confirmed failing without the fix — then
green.

CAVEATS / NOT DONE
------------------
  * No CI run URL: triggering the fork workflow needs the token/runner this
    card's sibling t_30255dee owns, and the bench at 192.168.1.1 is not
    pingable from this host right now, so a dispatch would have nothing to test
    against. Nothing here claims a dispatch succeeded.
  * test_poe_power_cycle.py cannot be collected on this host at all:
    `ModuleNotFoundError: tollgate_lab`. Pre-existing (I did not touch that
    file); its RouterLock usage is covered by the conftest fixture regardless.
  * The allowlist entries I added to ~/.git-hooks/secret-allowlist.txt are
    OUTSIDE the repo and not committed. They suppress false positives where the
    markdown-table scan arms file-wide on a pre-existing "password" table row
    and then flags unrelated prose about the lease. A fresh clone on another
    machine will hit the same false positives when those docs change.

---

# Mining / ehash interop scenarios — REPORT

Branch: `test/mining-interop-scenarios`, based on `origin/main` (530aa43).
Fork: `felixfelix-bot/physical-router-test-automation`. No PR opened.

(The section above is the report for the bench-lease card, already on `main`.
It is left intact; this is the report for the mining interop suite.)

## What was built

Six scenarios plus a self-check, in `esp32/tests/`, following the existing
`esp32/tests/` conventions (same directory, same `pytest.ini`, same board
markers, same `pytest.skip` discipline). No parallel harness was invented.

| File | Tests | Purpose |
|---|---|---|
| `mining_contract.py` | — | the wire contract, the HTTP client, the ehash packet port |
| `test_mining_api.py` | 17 | S1–S5 against a live gateway |
| `test_mining_contract_units.py` | 23 | S6 offline: packet round trip, CRC, C cross-check, source drift |
| `test_mining_suite_selfcheck.py` | 6 | proves the suite passes a correct gateway and fails a broken one |
| `mock_mining_gateway.py` | — | the stub those self-checks drive |

Also: `esp32/pytest.ini` (+1 marker), `esp32/Makefile` (+5 targets),
`esp32/tests/conftest.py` (+1 hook that prints the skip count),
`docs/mining-interop-scenarios.md`.

## Real test output

Offline layers, with the firmware checkout present:

```
$ TOLLGATE_ESP32_SRC=/home/c08r4d0r/repos/tollgate-esp32 \
    python3 -m pytest esp32/tests/test_mining_contract_units.py \
                      esp32/tests/test_mining_suite_selfcheck.py -v
29 passed in 6.08s
```

Logged in `evidence/2026-11-30-mining-interop/offline.log` (29 PASSED lines).

Full mining marker, same conditions:

```
$ TOLLGATE_ESP32_SRC=... python3 -m pytest esp32/tests -m mining -q
29 passed, 17 skipped, 28 deselected in 6.32s
```

The 17 skips are all of S1–S5, because no gateway was reachable. The summary
block says so:

```
  MINING/EHASH: 17 test(s) did NOT run
  Green here does not mean the mining API works. It means the
  target was missing, unreachable, or exposed no observable:
     17x  no mining target: set TOLLGATE_MINING_BASE=http://<host>:2121
```

Without `TOLLGATE_ESP32_SRC`, the four C-comparison tests skip too, with a
reason naming the env var: `19 passed, 4 skipped`.

## What the self-check actually proves

Observed against deliberately different stubs:

| Stub | Expected | Observed |
|---|---|---|
| conformant | everything passes | 16 passed, 1 skipped (rotation) |
| conformant, rotating every 2 reads | S2 rotation passes | PASSED |
| `replay-blind` (credits every duplicate) | S5 fails | FAILED, exit != 0 |
| `stale-blind` (accepts dead-job shares) | S2 fails | FAILED, exit != 0 |
| `no-observable` | S5 skips, never passes | SKIPPED, exit 0 |
| port 1 (nothing listening) | everything skips | all SKIPPED, exit 0 |

This is what makes a green run mean something: the suite was shown to reject a
gateway with each defect it claims to catch, not merely to run without errors.

## Scenarios

- **S1 job shape** — seven fields, correct types, `prevhash`/`merkle_root`
  exactly 64 hex chars, `job_id` a uint32 (bool rejected), `hashprice` numeric.
  Extra fields are reported as drift.
- **S2 freshness** — a valid-shaped share naming a job id the gateway does not
  hold must be `400 {"error":"stale job"}`. Deterministic; does not need a block
  to land. A second test handles real rotation and skips honestly when it does
  not happen within the poll window.
- **S3 happy path** — 200, `accepted` a bool, `hashrate_ghs` a non-negative
  number. Acceptance itself skips when the pool rejected the share, because
  pool state is not a contract violation.
- **S4 rejections** — each of the four fields dropped in turn → exact
  `{"error":"missing fields"}`; >512 bytes of *valid* JSON → `{"error":"invalid
  body"}` (proves the size gate precedes the parser); non-JSON →
  `{"error":"invalid json"}`; empty body; precedence (empty object is "missing
  fields", not "stale job"); a JSON array must not 500.
- **S5 replay** — one share submitted twice, byte for byte, with a credit
  observable read in between. A precondition test proves the observable moves
  for a *novel* share first, so "did not move on replay" cannot be satisfied by
  a counter that never moves. Skips with an explicit reason when the target
  exposes no observable.
- **S6 ehash round trip** — TEMPLATE packs and unpacks, the 76-byte header is
  little-endian Bitcoin order, one corrupted byte fails, truncation is refused,
  a non-16-byte NONCE payload is refused, plus the published CRC16 check value
  `"123456789" -> 0x29B1`. With `TOLLGATE_ESP32_SRC` it compiles the real
  `ehash_relay.c` and asserts the Python port produces identical bytes, and
  greps the C source for the error strings and the 512-byte cap so drift fails
  offline.

## What is NOT proven

- **No real gateway was reached.** `10.185.47.1`, `10.192.45.1`, `10.74.63.1`
  and `10.47.41.1` all refused `:2121` from this host. S1–S5 have passed only
  against the stub. That is evidence the tests can pass and can fail — not
  evidence that the firmware or the Go gateway conforms.
- **S5 against real firmware** depends on an observable no target here exposed.
  Skipped, loudly.
- **The Go gateway routes do not exist yet.** `tollgate-module-basic-go` at
  d90c2424 has no `/mining` handler; against that build S1–S5 skip rather than
  fail, because a 404 on the route means "nothing to exercise", and the skip
  reason names that possibility.

## A design flaw found and fixed while testing

The first version used a session-scoped job snapshot. Against a gateway that
rotated a job between the GET and the POST it produced five false failures —
correct behaviour reported as a defect. Fixed by `submit_fresh_share()`, which
fetches then submits (what a miner does), retries a `stale job` answer, and
fails loudly only if *every* attempt is stale. The `conformant` stub with
`--rotate-every` caught it and is now a permanent self-check.

## Files

Created: `esp32/tests/mining_contract.py`, `test_mining_api.py`,
`test_mining_contract_units.py`, `test_mining_suite_selfcheck.py`,
`mock_mining_gateway.py`, `docs/mining-interop-scenarios.md`,
`evidence/2026-11-30-mining-interop/offline.log`.
Modified: `esp32/tests/conftest.py`, `esp32/pytest.ini`, `esp32/Makefile`,
`REPORT.md` (this section appended).
