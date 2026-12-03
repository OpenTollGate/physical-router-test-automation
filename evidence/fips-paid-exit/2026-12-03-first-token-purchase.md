# FIPS paid exit — first-token purchase on gl-mt3000

Level 4 (release-acceptance) evidence for the fips paid-exit purchase path.
Verdicts use the policy vocabulary: PASS / FAIL / SKIP / NOT RUN / INFRA ERROR.

## Identity

| Field | Value |
| --- | --- |
| Date | 2026-12-03 |
| DUT | `gl-mt3000`, hostname `tollgate-9BD4` |
| Model / board | GL.iNet GL-MT3000 / `glinet,gl-mt3000` |
| OpenWrt | 25.12.6 (r33311-981c978eff), `mediatek/filogic`, `aarch64_cortex-a53`, apk era |
| Labgrid place | `gl-mt3000` (coordinator `x280.fips:20408`) |
| `fips` | 0.5.3-r0; `fips0` = `fd69:e31a:afd5:9498:d6e:7396:6e28:8e10` |
| `fips-exitd` | static aarch64 musl, 544,480 B, md5 `711908fc75226d4bb9613988bb5abef7` |
| `fips-exit-payd` | musl aarch64, sha256 `4d71e45685aeb9bcc106ab51f66b0af5a1a99fdbb83a5534dc970f55841d6e71` |
| `fips-exit-pay` | musl aarch64, sha256 `3b587debaf656a693ace24c7a36efd76fd623850f1cd202c2d8ea03abb35daf2` |
| Test mint | CDK `fips-exit-test-mint`, `http://192.168.2.201:37924`, NUT-04/07/09 |
| TollGate (DUT) | v0.6.0 installed |

All three binaries were built for this bench from the `fr34aky/fips-exit`
worktree; the implementation SHA is named in the PRTA PR body with this file.

## Results

| # | Check | Verdict | Observed |
| --- | --- | --- | --- |
| 1 | Exit serves real terms to a buyer | PASS | price 1000 sat/GB, package `test1h` = 1 MB / 1 day / 10 sat, one accepted mint, methods `cashu`/invoice/on-chain |
| 2 | Mint reachable by the exit | PASS (after bench fix, see below) | `fips-exit-payd: http://192.168.2.201:37924: reached, tokens of this mint are taken` |
| 3 | First-token purchase settles | PASS | `paid: 10 sat arrived`, package `p4af267ea3e4f60ed`, live 1 MB until 2026-12-04 18:57 UTC |
| 4 | Credit verified at the exit's own authority | PASS | control socket `usage` → `account p4af267ea3e4f60ed 1000000 0 0 1796410677` — 1,000,000 bytes granted, 0 used; credit written only after settlement |
| 5 | Replay does not double-credit | PASS | `paid: 10 sat arrived (this token bought it before)`, same package id, still exactly one account, 0 bytes used; no second credit, no extension |
| 6 | Over-value token refused before spending | PASS | 20 sat token vs 10 sat price → `too-much`; "The token is worth 20 sat after its mint's fee… The token was not touched" |
| 7 | Exit down detected, token untouched | PASS | `exit-down`; "The token was not touched" |
| 8 | Customer traffic through the paid path | **NOT RUN** | no mesh path to the exit: DUT `fips` is `degraded` with 0 peers; three transports fail to start (see below) |
| 9 | Cutoff on exhausted entitlement | **NOT RUN** | blocked by 8 |
| 10 | Crash/restart of payd mid-purchase | **NOT RUN** | not attempted on this bench |
| 11 | TollGate purchase leg (`tollgate-module-basic-go` as buyer) | **NOT RUN** | the buyer here was `fips-exit-pay`, not the Go module |

Rows 1–7 are hardware observation. Rows 8–11 are not inferred and not silently
skipped; they do not count toward a release PASS.

## Why row 8 is blocked: the DUT's `fips` is degraded

`fipsctl show status` on the DUT reports `state: degraded`, `peer_count: 0`,
`is_root: True`, `estimated_mesh_size: None`, and
`transport_peer_counts: {ethernet: 0, udp: 0}`. Its own log names three
transports that failed to start:

```
WARN Transport failed to start transport_type="ethernet" name=wan
     error=interface not found: wan (No such device)
WARN Transport failed to start transport_type="ethernet" name=wwan
     error=interface not found: phy0-sta0 (No such device)
WARN Transport failed to start transport_type="tcp"
     error=bind failed: Address in use
```

So the node is a root with no working link. Adding a configured peer pointing
at the host (`192.168.2.201:2121`) changed nothing — the peer driver retried
and logged `no transport available for type: no operational transport for any
of <npub>'s addresses`, because its own transports are down. The peer entry was
reverted afterwards.

This is a **bench configuration defect on the DUT**, not a defect in the paid
exit path: buying and settling worked over the local mesh socket. It has to be
fixed before rows 8 and 9 can run.

## Defect found: silent mint unreachability from clock skew

Symptom: the exit refused to sell while listing the mint. Its terms page said
"Nothing can be bought here right now: this exit takes no payment at the
moment." No log line explained it.

Cause: **the router's clock was 226,000 s (~2.6 days) behind.** CDK 0.18.3
`fetch_mint_info` rejects a mint whose reported `time` differs by more than
30 s (`Error::MintTimeExceedsTolerance`), so `reach()` failed on every retry,
the mint stayed `away`, `Site::methods()` returned empty, and the exit
reported that it sells nothing.

Fix applied on the bench: `date -u -s @<correct epoch>`. The next start logged
`reached, tokens of this mint are taken` and purchases worked immediately.

Two upstream defects this exposes, neither changed here:

1. `Mint::reach()` logs only on a **state change**. A mint that has never been
   reached produces no log line at all, so an operational fault is
   indistinguishable from a deliberate configuration choice.
2. The 30 s tolerance means a router that boots without an RTC and has not yet
   synced time **cannot take payment at all**, and says so only as "this exit
   takes no payment at the moment."

## Reproducing

Prerequisites on the DUT: `fips` with `fips0` up, `fips-exitd` and
`fips-exit-payd` placed under `/tmp`, a reachable mint URL in
`/etc/fips-exit/config`, and a wall clock within 30 s of the mint's.

```sh
# On the DUT
mkdir -p /run/fips-exit /run/fips-exit-payd /var/lib/fips-exit-payd
setsid /tmp/fips-exitd --control /run/fips-exit/control.sock \
  --clients /dev/null --mesh-if fips0 --tun fipsexit0 </dev/null >/tmp/exitd.log 2>&1 &
setsid /tmp/payd.new </dev/null >/tmp/payd.log 2>&1 &
grep -i reached /tmp/payd.log          # must say "reached", not "away"

# Buy: the token must be worth the price net of mint fee, and not more than +10%
./pay terms <npub>
./pay buy <npub> test1h --token-file /tmp/tok10
```

## Operational notes for the next run

- `nohup` and `disown` do not exist on this BusyBox build; `setsid … &` works.
- `fips-exit-payd` hardcodes `/run/fips-exit/control.sock`. Pointing
  `fips-exitd` at any other `--control` path silently disables account sync
  ("the daemon's accounts cannot be kept"). Create `/run/fips-exit` first.
- `fips-exit-payd` exits if `/run/fips-exit-payd` does not exist (admin socket
  bind fails).
- BusyBox `nc` has no `-U`; query the control/admin sockets with `python3`.
- Reachability: host `192.168.2.201` ⇄ router `br-private 192.168.2.1` works.
  The `192.168.1.0/24` path is one-way (router's ARP for the host stays
  `FAILED`), so a mint served there is unreachable and looks like a broken
  exit.
- `scripts/router-serial.py` times out on this unit although the console
  answers; `--identity-only` reported `model: ?` on a healthy router. Use
  `scripts/bench-console.py` (drain with Ctrl-C, CR-terminated single command).
