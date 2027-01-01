# The 8-hour session — the runbook

The plan is `tg-v2-8h-session-plan-v2.md` (§7 the order, §8 the preparation); this page is the operator's:
what to type, in order, and what to read after it. Every command runs on ai-legion, from the work directory
the install rendered (`/tmp/opencode`; `R` below). The safety chain needs nobody alive: a node 20 min
without a contact puts itself back, the watchdog stops the keepers 20 min after the controller's last
heartbeat, every experiment has its deadman. **Status at the writing (12-19): rehearsed on the
stand-ins only; no experiment has run on real hardware yet** — E0 and B0 run first to catch what the
stand-ins could not show.

## 0. The day before (nothing on the bench is touched)

- `python3 scripts/tollgate-rs-hw-rail/install.py --verify` — the rendered rail is this checkout's (no
  line of drift). It does not look at binaries: the variants are in place by eye (`$R/tg-v2-hw/bin-arm`,
  `bin-arm-v1` … `bin-arm-v5`, `bin-mipsel`, `bin-mipsel-v5`).
- `bash scripts/tollgate-rs-hw-rail/selftest.sh` is green on this host (10 min on a quiet host, 30 on a
  loaded one; nothing else running).
- `labgrid-client who` — the portal's place is free (the runner locks that one; a hold left by an
  earlier session reads here).
- The plan beside the rail: `tg-v2-8h-session-plan-v2.md` in `$R` — `init` notes its md5 in `session.txt`.
- The controller's shell outlives the runs (a detached session, not a pane that closes). A controller that
  dies takes the session with it: nothing to rescue, 40 min later at the most the portal has put itself
  back; `status` and the session's `runs.txt` say what was interrupted.

## 1. Up (≈ 10 min)

```
R=/tmp/opencode
bash $R/tg-v2-hw-8h.sh init s1        # the session: $R/tg-v2-hw/evidence/8h/s1
bash $R/tg-v2-hw-8h.sh lock           # the bench lease (a unit holds it) and the labgrid place
bash $R/tg-v2-hw-8h.sh preflight      # read-only: both nodes against their baselines
bash $R/tg-v2-hw-8h.sh stage          # the portal's lease (1200 s on contact, cap 34200 s), gateway V0, keeper, watchdog, stations
bash $R/tg-v2-hw-8h.sh radio lease    # the radio payer's lease and its keeper
bash $R/tg-v2-hw-8h.sh radio push     # the binaries, the buyer's config, the undo steps
bash $R/tg-v2-hw-8h.sh status
```

Read: `stage`'s last line is `portal: phase ARMED; gateway: answers its control socket; session: …`.
`radio lease` ends `armed: lease 1200s on contact, cap 34200s from now, 2 deadmen alive` and
`keeper tg-v2-lease-keeper-8hradio started …`; `radio push` prints `binaries on the node (sha256 read
back): …`, four digests. `status` shows `-- keeper 8hportal: active`, `-- keeper 8hradio: active` and
`-- portal lease: ARMED  radio lease: ARMED  variant: V0 …`. `preflight` ends `portal: PASS (t1
preflight)` and `radio: PASS (probe ran, fingerprint …)`; it writes
`evidence/8h/s1/preflight/radio-preflight.txt` — E16's B5 reads the radio payer's memory and its
`/etc/config` fingerprint back against it: do not skip the step, and do not run it twice after anything
was pushed to the node.

## 2. The runs (plan §7)

| Clock | Runs | The gateway before |
|---|---|---|
| 0:00 | E0, B0 | V0 (from `stage`) |
| 0:35 | E1, E5, E2 | V0 |
| 1:50 | B1, E3, E4 | V0 |
| 2:50 | E6 | `swap v1` |
| | E7 | `swap v2` |
| | E8 | `swap v3` |
| | E9 | `swap v4` |
| 3:49 | B2 | `swap v5` |
| | B3 | `swap v0` (B3 swaps to V5 itself, halfway) |
| 4:19 | E14 | `swap v0` |
| 4:39 | E17, E15 | `swap v5` |
| 5:51 | E16 — B5 on the radio payer, inside its wait | V5 stays |
| 6:16 | end | |

One run is one line; `go` starts the experiment detached under its budget, waits, prints its digest and
exits with its code:

```
bash $R/tg-v2-hw-8h.sh swap v5
bash $R/tg-v2-hw-8h.sh go E17                 # K=V arguments after the ID are the experiment's knobs
bash $R/tg-v2-hw-8h.sh go E15                 # 54 min of window inside its hour: the default, not shortened
```

A run's evidence is `evidence/8h/s1/NN-<ID>/`: `DIGEST.txt` (verdict, what exit 0 was to show, numbers,
every FAIL row), `checks.txt`, `numbers.txt`, `notes.txt`, `money.txt`, `raw/`.

What the end of `go` means:

- `== NN-ID: PASS (exit 0)` … `FAIL (exit 1)`: the experiment ran to its verdict. A FAIL row with real
  numbers is a finding (the session's product): note the evidence path and the row, analyze it in the gap,
  go on. A FAIL row that reads `-` is a missing measurement: its raw file says why.
- `SETUP (exit 3)`: a precondition was not met; `setup-failed.txt` names it — usually the variant
  (`swap v<N>` first) or a payer that was not up. Fix, run again.
- `ABORTED (exit 2)`: the experiment stopped itself — a lease that was gone, a signal, the runner's stop.
  `status` first; do not start the next run on a node whose lease is not ARMED.
- `UNSURE (exit 4)`: the rail failed a check of itself. Read the digest's sanity lines before trusting
  any number of that run.
- `NO VERDICT …` with exit 0: the experiment is still running (a wait gives up at budget + 12 min) or died
  without a verdict. `bash $R/tg-v2-hw-8h.sh wait` again; `status` shows the unit.

Between runs: `wait` opens a gap window of 20 min in which the next run may start without the watchdog
ending the session (the heartbeat is beaten while a command runs and during the window). Longer:
`bash $R/tg-v2-hw-8h.sh gap 30`. `bash $R/tg-v2-hw-8h.sh digest E5` reprints a digest.

If the clock is behind, drop in this order: B3, B2, E5's wire half, then shorten E14
(`go E14 HW8_SOAK_SECS=720`). E15's hour is not shortened: its events sit at fixed minutes of the soak.

## 3. The end (≈ 25 min)

```
bash $R/tg-v2-hw-8h.sh go E16           # the closing drill
bash $R/tg-v2-hw-8h.sh close
```

E16 stops the portal's keeper and waits, reading the lease only, until the portal has put itself back by a
deadman at its lease's end (≤ 20 min plus the revert); inside the wait it does B5 on the radio payer:
keeper stopped, `revert` by hand, the record fetched, `purge`, a read-back by plain ssh against the
preflight. Afterwards the radio payer carries no lease; the portal's record stays on it for `close`.

`close` ends what is still leased — the radio payer's lease reverted, its record fetched and purged —,
takes t1's teardown of the portal (the lease already reverted by E16: its record is fetched and purged,
the packages removed), unlocks, and copies the session to
`$HW8_EVID` or `/root/tg-v2-hw-evidence-<date>/8h` with an `MD5SUMS`. Read its last lines:
`radio: no lease (phase none): nothing to revert` (B5 purged it), `portal: teardown done`,
`portal: phase none`, `evidence: …`, `closed: …`. A line that says `WARN` names the file to read.

## 4. When something else happens

- `run` says *the session is stopped (…/stop)*: after `abort` (`abort` ends every experiment; the leases
  and the keepers stay). Remove the file to go on.
- `run` says *the watchdog stopped the keepers*: the controller was silent for 20 min (its shell died);
  both leases end by themselves within 20 min more. That session is over: `status` until the portal's
  lease reads `REVERTED`, then `close` — it takes what is left, fetches and purges both records, and
  copies the evidence. Then §1 again, from `init s2`.
- `stage` says *the portal already carries a lease*: a session is still open on it — `close` first.
- The radio payer is wedged or out of memory: a power cycle restores it (its payload and its lease live
  in memory, not on disk). Its keeper's loop ends by itself once it finds the node without a lease —
  `radio lease` needs that (`status` shows the keepers); then `radio push` again. The lease caps a run:
  20 min without a contact and the node puts itself back.
- A run's deadman fired (`DEADMAN.txt` in its directory): the experiment had no verdict at budget + 15 min;
  its stations are down, the leases are kept. Read `log.txt`; run it again or go on.
