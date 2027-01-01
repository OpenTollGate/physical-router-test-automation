# PROGRESS — t_a4aa351d (Consolidate bench locking into ONE machine-global lease)

## Phone-exit APK lane (2026-12-04)

Added six real-device acceptance tests and ADBDevice-based UI helper; see
[docs/phone-exit-apk-lane.md](docs/phone-exit-apk-lane.md) for invocation and scope.
One full run: **6 passed, 1 warning in 174.11s (0:02:54)**, UI + run-as evidence,
updater reached after 11 scrolls. Final repeat: **3 passed, 1 warning, 3 errors
in 49.91s** (uiautomator returned `Killed` during setup for invalid-buyer,
persistence and updater). Do not call the final acceptance green.
Absent selected-device control: **6 skipped, 1 warning in 0.05s**, all with
`phone-exit: selected device not-attached not attached/authorized; available=['emulator-5554']`.
Raw run logs and screenshots are local under `results/phone-exit-*`.
No router operations or upstream app modifications; no forwarding claim.


Worktree: /home/c03rad0r/worktrees/prta-revive  branch pr/prta-revive-hw-dispatch
Head: 6ceb9fe (PUSHED to fork, ls-remote verified)

## Attempt 1 (run 21, timed out) — recovered
- 94f3315 lease + 435d72e dispatch lane already pushed.
- ~730 lines uncommitted work recovered, reviewed, verified, committed as 28cbbe3.

## Attempt 2 (run 26) — done
- 28cbbe3 finish consolidation: esp32 board leases, mint-health, bench.py,
  poll-queue CHECKOUT bug, legacy sweep + prune-legacy, idle-gate fail-closed
  fix (RED-first test), evidence logs. PUSHED.
- 6ceb9fe regression fix: pytest could take the PRODUCTION lease (3 scenario
  modules bypass conftest's gate) + force_release semantics test pinned.
  PUSHED.
- Verified: 82 lease unit tests, scenario lock tests, make check-workflows 24/24,
  make lock-status end to end, production lease still free after test runs.
- Evidence: evidence/prta-lease/{ACCEPTANCE.md,concurrent-run.log,
  stale-reclaim.log,board-concurrent-run.log}
- REPORT.md written.

## Remaining (for the sibling card t_30255dee, not this one)
1. Trigger the dispatch workflow and capture a run URL (needs runner/token; bench
   not reachable from this host — 192.168.1.1 not pingable).
2. Nothing else outstanding for this card's acceptance criteria.
