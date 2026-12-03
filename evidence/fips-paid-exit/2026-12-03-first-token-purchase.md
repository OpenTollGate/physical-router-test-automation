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
| 8 | Customer traffic through the paid path | **FAIL** | mesh path and purchase from a remote node now work, but no payload passes: the host↔router mesh path carries at most **1170-byte** packets, so a 1280-byte mesh packet (the exit's tunnel unit) is dropped. See "Payload does not flow" below |
| 9 | Cutoff on exhausted entitlement | **NOT RUN** | blocked by 8 |
| 10 | Crash/restart of payd mid-purchase | **NOT RUN** | not attempted on this bench |
| 11 | TollGate purchase leg (`tollgate-module-basic-go` as buyer) | **NOT RUN** | the buyer here was `fips-exit-pay`, not the Go module |
| 12 | Remote customer buys over the mesh (different node) | PASS | host `fd36:3c0f:…` bought from exit `fd38:3855:…`: `paid: 10 sat arrived`, package `pf2d1839053ae98f3`, `in it: fd36:3c0f:d6f:8029:ea50:958b:672e:bb0` |
| 13 | Exit accepts the remote member | PASS | control `check fd36:…:bb0` → `ok member pf2d1839053ae98f3 v4`; `stat` → `accounts=2` |

Rows 1–7, 12 and 13 are hardware observation. Row 8 is a hardware FAIL. Rows
9–11 are not inferred and not silently skipped; they do not count toward a
release PASS.

## Why row 8 fails: the mesh path tops out at 1170 bytes

The DUT's `fips` was initially `degraded` with three transports failing
(`tcp` binding 8443, which **uhttpd already owns**; ethernet `wan`, no such
device; `wwan`, `phy0-sta0` down). With `tcp` moved to 18443 and `wan` pointed
at `eth0` the node came up `running`, 5 transports, 1 peer, and
`fipsctl probe` from another node reported `overall ok`.

The `fips` zone is `input=REJECT`, so TCP 5170 was dropped even with payd
listening; a scoped uci rule (`allow-fips-exit-pay`, tcp/5170, src zone `fips`)
fixed that, verified to sit before `reject_from_fips`.

With that, a **remote node bought a package over the mesh** (row 12) and the
exit accepted it (row 13). No payload flows regardless:

```
$ sudo fips-exit-client check
  the exit, over the mesh: answers (3 ms); a whole mesh packet (1280 bytes): no answer
  1.1.1.1 through the exit: no answer; a large packet (1278 bytes, two fragments on the mesh): no answer
  a name (example.com), from the exit's resolver: no answer
```

Path MTU measured from the client node against the exit's mesh address:

| Payload | Result |
| --- | --- |
| 300, 600, 900, 1000, 1100, 1150 | received |
| **1170, 1180, 1190, 1200, 1240** | **no answer** |

`fips` reports `effective_ipv6_mtu: 1203`, but the path drops anything over
1170 in practice. The exit's tunnel treats a 1280-byte mesh packet as its unit
(`fipsexit0` default MTU 1280); those packets never arrive, so the client's
DNS and data both time out and the exit counts them `unrouted`.

Lowering `fipsexit0` to 1163 did not change the 1170 cliff, which places the
limit on the **host↔router mesh path**, not on the exit's TUN — the link is
single-hop `ethernet` in `transport_peer_counts`, and its real MTU is below what
`fips` advertises.

Consequence for the product: an exit whose tunnel unit is 1280 cannot serve a
path that carries 1170. Either the mesh path must be fixed, or the exit/client
pair must negotiate a smaller unit. This is not a defect introduced by the paid
path — payment and accounting worked — but it does block the acceptance row.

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
