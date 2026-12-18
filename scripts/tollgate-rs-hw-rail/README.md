# tollgate-rs hardware rail

Scripts that test a tollgate-rs gateway on a physical OpenWrt router (the bench portal), with wire
stand-in payers on the controller host and one payer on a mesh-only node reached over the radio. On top
of the wire templates sits the **8-hour session rail**: a runner with one command per step and one
script per experiment, so that an unattended session runs from [its runbook](SESSION-RUNBOOK.md) and every experiment leaves
the same evidence (checks, numbers, a money line, a DIGEST, a verdict).

The rail is a bench lane of this repository (PRTA): it installs nothing from a feed and verifies
router-visible behaviour of a built `tollgated` (master or a patched variant), bound to the sha256 of
the binary it pushed. Hardware rules of `AGENTS.md` apply unchanged: the bench lease and the labgrid
place are taken by the runner, per-unit values live only in the gitignored `.env.local`, and nothing
of a physical run is ever published.

## Layout

| Path | What it is |
|---|---|
| `install.py` | renders the templates into a work directory (default `/tmp/opencode`); `--check` validates, `--verify` proves the work directory is what this checkout renders |
| `.env.example` / `.env.local` | the lab values' schema (committed, placeholders only) and the lab's copy (gitignored, never committed) |
| `tg-v2-hw-8h.sh` | the session runner: `init`, `lock`, `preflight`, `stage`, `radio …`, `swap`, `cfg`, `run`, `wait`, `go`, `gap`, `status`, `abort`, `digest`, `evidence`, `close` |
| `tg-v2-hw-8h-lib.sh`, `tg-v2-hw-8h-lib.py` | the experiment library (sourced): every contact with a node goes through a lease; checks, numbers, marks, pulls, the money line, the verdict |
| `tg-v2-hw-8h-<ID>.sh` | one script per experiment (`# BUDGET:` minutes, `# EXPECT:` what exit 0 means) |
| `tg-v2-hw-8h-{e4-an,e5-an,class,rxrate,udp}.py` | analyzers and helpers of the experiments |
| `tg-v2-hw-t1.sh`, `tg-v2-hw-stage.sh` | the wire lane: preflight, stage (portal lease, gateway, keepers, heartbeat watchdog, stations, peers file), teardown |
| `tg-v2-hw-{node,lease-node,nclctl}.sh` | a node's lease (ARMED or nothing else runs), and the radio payer's client control through it |
| `tg-v2-hw-{stations,buyers,clctl,gwctl}.sh` | the origin, stranger and clone stations; the wire buyer stacks; client and gateway control |
| `tg-v2-hw-t1-x{5,6,7,8}-*.sh`, `tg-v2-hw-x*-analyze.py`, `tg-v2-hw-classdelta.py` | the wire measurements the experiments wrap: leaf queueing, renew lead, restart, restore; their analyzers |
| `tg-v2-hw-{checks,t1-checks}.sh`, `assets/`, `probes/` | the lane's check lists; the samplers and the sink; read-only node probes |
| `selftest.sh`, `selftest/` | dry runs of every part on this host without a router (stand-in nodes, a stand-in door) |
| `SESSION-RUNBOOK.md` | the 8-hour session's runbook: every command in order, what to read after it, what the end of a run means, what to do when something else happens |

## Install, verify, dry-run

```bash
cp scripts/tollgate-rs-hw-rail/.env.example scripts/tollgate-rs-hw-rail/.env.local   # then fill it from the lab registry
python3 scripts/tollgate-rs-hw-rail/install.py --check        # templates and env, writes nothing
python3 scripts/tollgate-rs-hw-rail/install.py                # renders into /tmp/opencode (refuses while a rail unit runs)
python3 scripts/tollgate-rs-hw-rail/install.py --verify       # the work directory is exactly this checkout's render
scripts/tollgate-rs-hw-rail/selftest.sh                       # every part; or: selftest.sh 8h
pytest tests/unit/test_tg_v2_hw_rail.py                       # static guards: headers, privacy, placeholders
```

`--no-env` validates the templates with synthetic values (no lab configured) — what CI does.

## A session

The runner works on the controller, one command per step (its header lists them all):

```bash
TG_HW_HOME=/tmp/opencode /tmp/opencode/tg-v2-hw-8h.sh init session-1      # evidence/8h/session-1, the current session
/tmp/opencode/tg-v2-hw-8h.sh lock && /tmp/opencode/tg-v2-hw-8h.sh preflight
/tmp/opencode/tg-v2-hw-8h.sh stage            # portal lease, gateway V0, keepers, heartbeat watchdog, stations
/tmp/opencode/tg-v2-hw-8h.sh radio lease && /tmp/opencode/tg-v2-hw-8h.sh radio push && /tmp/opencode/tg-v2-hw-8h.sh radio wallet
/tmp/opencode/tg-v2-hw-8h.sh go E0            # run + wait: prints the DIGEST, exits with the experiment's code
/tmp/opencode/tg-v2-hw-8h.sh swap v3 && /tmp/opencode/tg-v2-hw-8h.sh go E8
/tmp/opencode/tg-v2-hw-8h.sh close            # teardown: every node put back, the lease records purged, the evidence copied
```

Exit codes of `wait`/`go`: 0 PASS, 1 FAIL, 2 ABORTED (a signal, `abort`, a lease gone), 3 SETUP (a
precondition failed), 4 UNSURE (the rail failed a check of itself). Evidence of an experiment:
`evidence/8h/<session>/NN-<id>/` — `checks.txt`, `numbers.txt`, `notes.txt`, `money.txt`, `raw/`,
`DIGEST.txt`, `verdict.txt`.

The session in order — what to read after each command, what the end of a run means, and what to do
when something else happens — is [SESSION-RUNBOOK.md](SESSION-RUNBOOK.md). `go E16`, the closing drill,
is its last run; `close` follows it.

The safety chain is the plan's and needs no controller alive: a node's lease (20 min without a contact
and the node puts itself back; a hard cap), the keepers (a contact every 300 s while the runner's
heartbeat is fresh), the watchdog (a stale heartbeat stops the keepers), and each experiment's deadman.

## Experiments

Budgets are the runner's `# BUDGET` (minutes). **Status below is what has been rehearsed on the
stand-ins of the selftest; no experiment has run on real hardware yet — the EXPECT headers state what
plan v2 predicts, not a measured result.**

| ID | Budget | Gateway | What exit 0 shows | Rehearsed |
|---|---|---|---|---|
| E0 | 20 | V0 | every tool of the rail answers on this portal; all of it is down again | yes |
| B0 | 15 | V0 | the radio payer: memory after the push, the radio's raw goodput, its class, a 10 s pull | yes |
| E1 | 25 | V0 | reserve mode and pay-per-use: what an idle payer and a download are charged | yes |
| E5 | 25 | V0 | a payer's node away: its pull runs on unshaped and unmetered (finding 8); back, the class and the stalled old flow (finding 10) | yes |
| E2 | 25 | V0 | three payers each in their class; the stranger at wire speed; the uplink floor (finding 3); a node-wide ceiling | yes |
| B1 | 20 | V0 | the radio payer at 2.5, 10 and 20 MB/s: received, charged, retransmissions, drops, mesh latency | yes |
| E3 | 20 | V0 | a 12.5 MB/s class behind a 6 MB/s policer: charged over what the applications received | yes |
| E4 | 20 | V0 | the gateway killed and respawned mid-download (issue #35), and stopped and started the clean way | yes |
| E6 | 12 | V1 | a payer back after its node restarted is charged nothing of its counter's history (finding 9) | yes |
| E7 | 20 | V2 | a payer whose node went away is parked, not forgotten (finding 8) | yes (through E5) |
| E8 | 16 | V3 | charged what its class delivered: no budget window runs out, ≈ 0 % at the floor (finding 6) | yes |
| E9 | 12 | V4 | pings under load and at the floor; the old flow after a restart (findings 7, 10) | yes |
| B2 | 18 | V5 | E7 on the radio payer | yes (through E5) |
| B3 | 15 | V0 → V5 | the radio payer's mesh latency idle and under load, on both paths, on V0 and on V5 (findings 7, 10) | yes |
| E14 | 20 | V0 | the session's workload as a soak — a continuous download, a 30 s on / 30 s off rhythm, an idle reservation, the radio payer: a sample every 10 s, mesh latency, how often a paying download sits at the floor and what is charged for nothing | yes |
| E17 | 15 | V5 | T0's suite (`tg-v2-hw-checks.sh`, 59 rows) with b1 as its buyer and b1's session the gateway's only one: every row that passed on master passes, section 7 in the parked mode | yes |
| E15 | 60 | V5 | E14's workload for an hour, with a node restart at 20 min and 30 s absences at 40 and 50 min: floor ≈ 0, nothing delivered to an address while its payer is away, the budget across the restart | yes |
| E16 | 25 | — | the closing drill: its keeper stopped and nothing touching it, the portal puts itself back by a deadman at its lease's end, neither earlier nor much later; inside the wait B5 on the radio payer — reverted by hand, purged, read back by plain ssh against the preflight | yes |

Reading E14's and E15's numbers: the analyzer (`tg-v2-hw-8h-e14-an.py`) reads the gateway's line per
payer and second (`link peer=… shaped=… up=…`; `up` is what the gateway **offered** the payer that
second). A **lapse** is a paying download offered less than its reserved rate while the rate sits at the
floor, inside a flow: a download's last second is logged at the floor and is not one (23 of the 162
lapses of the 12-16 census were that), and neither are an idle payer's seconds or a fresh session's first
ones. On the 12-16 wire soak (V0, 150 min) the rule reads 139 lapses, 192 s at the floor (2.12 %), and
800.6 MB offered over the reservations (28 ms/s). A sample without the payer is a second without an
active session; byte counters are read as what they ran up to between samples, so a counter that starts
over after a restart is not a decrease.

## Writing an experiment

An experiment is `tg-v2-hw-8h-<ID>.sh`: `# BUDGET: N` and `# EXPECT:` in its header (the runner and the
digest read them), then `hw8_exp_init`, `hw8_require` for its preconditions, its measurements, and
`hw8_done`. The library's header is the contract; the rules that matter most:

- **Never sleep by hand.** `hw8_sleep N || exit 2` is the only wait: it stops on the runner's stop
  file, a signal or a lease that is gone, and beats the heartbeat on the way. A child that never
  sleeps (a sampler, a measurement script) runs in the background behind `hw8_sleep`.
- **A check fails closed.** `hw8_range` and its kin record a FAIL for an empty or non-numeric value
  and still return 0 — read the verdict from `checks.txt`, never from a helper's exit status, and
  never write `hw8_bool NAME 1 false` (a tautology that always passes; the unit tests grep for it).
- **Every contact with a node is a lease contact.** `gwr`/`gcap` for the portal, `rnc`/`rwr` for the
  radio payer, `hw8_buy`/`hw8_pull…` for the wire payers — a bare `ssh` to a node has no place here.
- **What an experiment starts, it names**: `hw8_begin PREFIX ID…` (and `hw8_end`), so `hw8_done` can
  stop it and write the money line even after a signal.
- Money lines bound to the gateway's own counters: `hw8_mark a b1` … `hw8_mark b b1`, then
  `py money --peers "$PEERS" "$HW8_MARKS/a" "$HW8_MARKS/b"` → `money b1: paid +P drawn +D … to_payer +T
  counter +C class <id> +S … rx +R counter/rx r`. A missing gateway snapshot is `MONEY-ANOMALY`, never
  a silent zero.
- Run the script through `shellcheck -s bash -S style` and `bash -n`; a shell function must be defined
  before its first use at run time.

## Variants

`swap V` replaces the gateway's `tollgated` with `$R/tg-v2-hw/bin-arm-v<N>/tollgated` (a patched
build: one change per variant, V5 all four), reads the sha256 back and restarts the gateway; the
evidence of every experiment records `V<tag> <sha12>`. An experiment that needs a variant sets
`HW8_NEED_VARIANT` and ends SETUP on any other. On the variants that park a departed payer (V2, V5)
the rail keeps the payer's address shut for 120 s after its node went away.

## What the selftest can and cannot show

`selftest.sh` runs every part on this host: stand-in nodes in network namespaces, a stand-in door for
ssh, `faked` for every daemon (on the nodes and in the buyer stacks), the real enforcer's nft and tc
layout on the gateway stand-in, a real download path through it (a wire payer pulls from the origin
station; classes and counters carry real traffic), and the real runner, lease, keepers and watchdog.
It proves the rail's **plumbing**: control flow, stop and signal paths, leases and deadmen, evidence
and cleanup, and that an experiment fails closed when a measurement is missing. It does not prove
physics:

- the stand-in gateway's snapshot and log are static and it never parks an address, and no stand-in
  payer ever renews: checks that read a node's own state (a renewal, `to_payer`, "came back") FAIL on
  stand-ins by design — x6 prints no `=>` line there, and E8 fails closed on it;
- the wire is veth only, class recovery takes about a minute (the radio: seconds), and the stand-in
  radio payer has no upload path;
- a gateway restarted from inside an experiment's unit dies with that unit;
- the stand-in gateway keeps a pfifo leaf under its classes whatever the variant says (its `tollgated`
  is `faked`): E9's row "the gateway made fq_codel" FAILS on stand-ins, and with it the load row of
  the gateway's own leaf (≈ 345 ms, as T1's dry-run on master); x5's own graft and the rest pass
  (E9's rehearsal: 16 passed, 2 failed);
- the stand-in's snapshot never reaches the floor, so x5's floor rows measure a download at the
  class's rate — they PASS there without a floor behind them;
- x5's and x7's pings leave by the host's own address on the leg (`TG_HW_CONTROLLER` on the bench):
  the stand-in host has none by default. A rehearsal adds one, and the scripts route the payer's
  replies to that address through the portal while the pings run; without it every row reads
  `0 - - -`;
- a stand-in's idle pings are quicker than a radio's: B3's idle rows carry a plausibility bound of
  0.1 ms (the bench's idle p95 is 3.58 ms) and FAIL on stand-ins (0.08 ms on the class path, 0.05 ms
  on the mesh path), and the pfifo leaf stays in both states whatever the variant, so "V5 ÷ V0" reads
  ≈ 1 and the loaded class path ≈ 197 ms (B3's rehearsal: 17 passed, 4 failed; the fixture's classes
  are the rehearsal's `FIX` demands × 5/4 and its snapshot is static, so a rehearsal of B3 names the
  radio payer's demand in `FIX`);
- E14's rehearsal passes whole (29 passed, 0 failed): the window's plumbing is the real one — the pulls
  back to back and in rhythm, the samples every 10 s, the mesh blocks, the gateway's counter over what
  was received. The findings as numbers (lapses, the floor's share, the surplus) come from the gateway's
  `link` lines, which the stand-in gateway never writes: they read `-` there, and E14 only records them;
- E15 judges those numbers, so on stand-ins it fails closed (39 passed, 9 failed, 1 anomaly): the floor
  and surplus rows read `-`, and "away" does not cut a payer off on the stand-ins (their variant set has
  no V5 — a rehearsal passes `HW8_NEED_VARIANT=V3` — and V3 drops the address at once instead of parking
  it), so `b3away` and `raway` read "out of the allowed set halfway through the 30 s" and R's download
  went on delivering while its node was away (87.5 MB in 30 s). The restart under B2's rhythm is the real
  one: its budget reads 3,000,000 B before and after, its held tokens untouched. R's duty reads 0.958
  with 32 s away, 31 of them inside download seconds — a pull line's `end=` lets the analyzer leave an
  away event's seconds out of the duty (E15's first rehearsal read 1.08);
- E17's rehearsal (49 passed, 14 failed): the 14 are the suite's rows that read the stand-in gateway's
  own state — its `to_payer` and uplink counters stay 0, it never parks a lapsed or an unpaid session,
  its snapshot says `active` for a stopped buyer and shows no renewal — and its reserved-rate row, which
  compares numbers (the rail's b1 sits in the class the rail gives a demand of 2,500,000: 3,125,000).
  E17's own four rows pass (b1 alone on the gateway; the suite ran through the rail's controllers).
- E16's rehearsal (48 passed, 3 failed; a 150 s lease and 3 s reads stand in for the session's 20 min
  and 10 s): the three are the `/etc/config` rows — a stand-in has no `/etc/config`, so the revert's
  own check of it is missing from its verdict and the read-back counts 0 files (on a node the check is
  there and the count is the preflight's). The drill itself is the real one: the portal reverted itself
  156 s after its keeper stopped, by a deadman, its undo steps in reverse order; B5 on the radio payer
  ended 8 s after the stop — `VERDICT OK`, purged, and the read-back by plain ssh found no lease, no
  payload, no payload process.

A rehearsal that ends FAIL with only such lines is the expected stand-in result; the unit test
`tests/unit/test_tg_v2_hw_rail.py` keeps the static guards (headers, executables, privacy, placeholders).
