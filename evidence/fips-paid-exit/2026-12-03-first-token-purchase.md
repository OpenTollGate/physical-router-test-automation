# FIPS paid exit — purchase, customer traffic and cutoff on gl-mt3000

Level 4 (release-acceptance) evidence for the fips paid-exit path.
Verdicts use the policy vocabulary: PASS / FAIL / SKIP / NOT RUN / INFRA ERROR.


## Row 15 — low-budget alarm does not block selling (PASS)

With the alarm threshold set to 100000 sat and an empty wallet, on the bench
router:

    reserve alarm: warning below 100000 sat (advisory; selling is unaffected)
    reserve: The local wallet is empty. Sales still work by forwarding the
             customer's first token upstream; top up only if you want headroom.
    uplink probe: path carrying (4097 bytes)

A purchase attempt then returned HTTP 400 with

    [["level","error"],["code","device-unresolved"]]

That is the point of the row. The purchase **got past the sale gate** with an
empty wallet and a standing critical alarm, and failed later on device
identity. The alarm did not refuse it, the gate did not refuse it, and the
only refusal in the log is `device-unresolved`.

What this proves: an empty wallet and a low-budget alarm do not make a sale
impossible, which is the roadmap's constraint that pre-funding must never be a
prerequisite for the zero-float bootstrap.

What it does NOT prove: a completed purchase under those conditions. This
bench path stops at device resolution, so the sale is not carried through to
settlement here.

## Row 14 — sale gate armed on the router (PASS)

The gate from `tollgate-module-basic-go` PR #1284 was run on the bench router
against the bench mint, with `uplink_gate=enforce`.

Both directions were observed on hardware, from `/tmp/gated.log`:

    uplink sale gate: enforce - new sales are refused until a path probe reports carrying
    uplink probe: path carrying (4097 bytes)

and with the probe pointed at a closed port (`192.168.2.201:9999`, nothing
listening):

    uplink probe: not carrying (no-path): probe failed: https-payload

Two denials logged 30s apart, i.e. the loop re-measures rather than trusting
the first result.

What this proves: the wiring reaches a live merchant on the router, the probe
loop runs, a passing measurement allows, and a failing one refuses.

What it does NOT prove: that a purchase is refused end to end. The gate sits
at `PurchaseSession`, and every HTTP path on :2121 serves the same terms
regardless of the gate, so a sale attempt cannot be distinguished by status
code from the outside. The refusal is proven at `Merchant.SaleRefused()` in
unit tests and by the logged `not carrying`, not by a charge attempt.

### Bench state after rows 14-15 (disclosed)

`tollgate-wrt` is re-enabled and running, but serves **503**: the wallet cannot
initialise because `mint.westernbtc.com` (one of the six restored production
mints) is unreachable from this bench. That is a property of the bench network,
not of any change here — it is why the service was already down when this work
started, and it is the reason the gated binary was run from `/tmp` instead.

To get back to a working bench: remove or replace the unreachable mint in
`accepted_mints`, or bring the bench onto a network that can reach it.

`accepted_mints` was restored to the production list (bench mint removed),
`wallet.db` restored from `/tmp/wallet.db.bak`, `uplink_gate` back to `off` and
the reserve keys removed. `/tmp/tollgate-gated` (rows 14-15 build) is left in
place for the next run.

### Bench changes made for this row

- `tollgate-wrt` stopped and `tollgate.main.enabled=0`, to free :2121.
- `/etc/tollgate/wallet.db` moved to `/tmp/wallet.db.bak`, because the wallet
  file carried a persisted `mint.westernbtc.com` that could not be reached and
  blocked initialisation entirely. Restore it before any other bench run.
- `accepted_mints` reduced to the bench mint alone, for the same reason; one
  unreachable public mint prevents the wallet from coming up.
- Config migrated v0.0.10 -> v0.0.11 as a side effect.

## Identity

| Field | Value |
| --- | --- |
| Date | 2026-12-03 |
| DUT | `gl-mt3000`, hostname `tollgate-9BD4` |
| Model / board | GL.iNet GL-MT3000 / `glinet,gl-mt3000` |
| OpenWrt | 25.12.6 (r33311-981c978eff), `mediatek/filogic`, `aarch64_cortex-a53`, apk era |
| Labgrid place | `gl-mt3000` (coordinator `x280.fips:20408`) |
| `fips` | 0.5.3-r0; `fips0` = `fd25:86c6:265:d435:b513:efbc:66e0:acaa` (`identity.persistent: true`) |
| `fips-exitd` | v0.7.0, static aarch64 musl, 569,408 B, md5 `f9b5b42a4105d96d78bbe354fc2c432f` |
| `fips-exit-payd` | musl aarch64, sha256 `4d71e45685aeb9bcc106ab51f66b0af5a1a99fdbb83a5534dc970f55841d6e71` |
| `fips-exit-pay` | musl aarch64, sha256 `3b587debaf656a693ace24c7a36efd76fd623850f1cd202c2d8ea03abb35daf2` |
| Test mint | CDK `fips-exit-test-mint`, `http://192.168.2.201:37924`, NUT-04/07/09 |
| TollGate (DUT) | v0.6.0 installed |

All three binaries were built for this bench from the `fr34aky/fips-exit`
worktree; the implementation SHA is named in the PRTA PR body with this file.
The full working ruleset, routes and UCI config are captured in
`working-bench-state-2026-12-03.txt` beside this file.

## Results

| # | Check | Verdict | Observed |
| --- | --- | --- | --- |
| 1 | Exit serves real terms to a buyer | PASS | price 1000 sat/GB, package `test1h` = 1 MB / 1 day / 10 sat, one accepted mint, methods `cashu`/invoice/on-chain |
| 2 | Mint reachable by the exit | PASS (after bench fix) | `fips-exit-payd: …: reached, tokens of this mint are taken` |
| 3 | First-token purchase settles | PASS | `paid: 10 sat arrived`, package `p4af267ea3e4f60ed` |
| 4 | Credit verified at the exit's own authority | PASS | control `usage` → `account p4af267ea3e4f60ed 1000000 0 0 1796410677`; credit only after settlement |
| 5 | Replay does not double-credit | PASS | `(this token bought it before)`, same package id, one account, 0 bytes used |
| 6 | Over-value token refused before spending | PASS | 20 sat token vs 10 sat price → `too-much`; "The token was not touched" |
| 7 | Exit down detected, token untouched | PASS | `exit-down`; "The token was not touched" |
| 8 | Customer traffic through the paid path | **PASS** | `https://github.com/` via the exit: **200, 294,912 B** then **200, 537,687 B** after a fresh purchase — real TLS with a valid certificate |
| 9 | Cutoff on exhausted entitlement | **PASS** | after the 1 MB package was consumed: exit counted `out of bytes or time 34`, payd logged `pf2d1839053ae98f3 is used-up: dropped`, and further requests timed out |
| 10 | Access restores after a new purchase | **PASS** | new 10 sat token → `live: 1 MB left` → `https://github.com/` 200, 537,687 B |
| 11 | Remote customer buys over the mesh (different node) | PASS | host `fd36:3c0f:…` bought from the exit over the mesh: `paid: 10 sat arrived`, `in it: fd36:3c0f:d6f:8029:ea50:958b:672e:bb0` |
| 12 | Crash/restart of payd mid-purchase | **PASS** | payd `kill -9` while the purchase was in flight: no credit at kill time; after restart exactly one package appeared (`p97d7b29dcb522467`), and payd's own log says `order ob552b37c4acf378a: … did not take the token: forgotten` then `order o97a148d1dd2f9c41: 10 sat arrived`. Replaying the token added nothing (usage still `ok 4`) |
| 13 | TollGate purchase leg (`tollgate-module-basic-go` as buyer) | **PASS** | the module's own `purchase` seam (`ExecRunner` → `fips-exit-pay`) drove a live purchase: exit code 0, `paid: 10 sat arrived`, package `p2fbdba8e3d32e82c`; token on stdin, so it never appears in a process listing |

Rows 1–13 are hardware observation. Row 13 ran from the host against the DUT's
exit over the mesh. No row is inferred, and none is silently skipped.

## What had to be fixed on the DUT, and why

Nine distinct defects stood between "payment settles" and "payload flows".
Every one was found by counter movement or a trace, not by inspection. They are
listed because a fresh bench will hit all of them.

1. **The `fips` zone rejects input.** `input_fips` ended in
   `jump reject_from_fips`; the reject counter matched the client's sends
   exactly. An `ipencap` accept rule is required for the tunnel.
2. **`fipsexit0` had no firewall zone.** The `forward` chain dispatches on
   `iifname`, so packets arriving on the exit's TUN matched no rule and fell
   into `handle_reject`.
3. **`ACCESS=paid` must be in `up`'s environment.** The config file alone is
   not enough without systemd's `EnvironmentFile`. When it is missing, `up`
   writes the allow-list form `ip saddr != @clients4 drop` with an **empty**
   `clients4` set, which drops every member packet. The trace ends at exactly
   that rule:
   `inet fips_exit from_client rule ip saddr != @clients4 drop (verdict drop)`.
4. **`up` deletes the `100.64.0.0/10` route** when it replaces the nftables
   table, and never creates the TUN's `100.64.0.1/32` address. Both must be
   re-applied after every `up`, or forwarding silently stops.
5. **`fips` tcp bind collided with uhttpd on 8443**, and the ethernet
   transport named a `wan` device that does not exist. Moving tcp to 18443 and
   `wan`→`eth0` took the node from `degraded` (0 peers, 2 transports) to
   `running` (1 peer, 5 transports).
6. **`fipsexit0` must be MASQUERADEd**; `srcnat_wan` does it for `eth0`.
7. **Forwarding must exist in both directions** for both zones
   (`fips→wan`, `wan→fipsexit`, `fipsexit→wan`).
8. **The `fips` identity was ephemeral**, so every restart changed the npub and
   mesh address, orphaning the account, the routes and the client's session.
   `identity.persistent: true` fixes it; verify `/etc/fips/fips.key` exists.
9. **`fips-exit-payd` binds the mesh address at startup**, so after an identity
   change it listens on the *old* address. Restart it after any `fips` restart;
   confirm `netstat -ltn | grep 5170` matches the current `ipv6_addr`.

### Correcting an earlier wrong diagnosis

An earlier revision of this file blamed a **1170-byte path MTU**. That was my
instrumentation error: `fips0` is a TUN device, so an AF_PACKET capture sees
the IPv6 header at offset 0, not 14. With the capture fixed the packets were
plainly arriving. There is no MTU defect. The real blocker was #3 above.

Two further measurement traps worth recording:

- On a **TUN**, the kernel's RX counter is what userspace wrote *into* the
  stack, and TX is what the kernel delivered *to* userspace. Reading them the
  other way makes a working path look dead.
- `nft` counters placed after an `accept` never fire, and a `up` run rewrites
  the `fips_exit` table, deleting diagnostic rules. Re-verify after every `up`.

## Defect found: silent mint unreachability from clock skew

The exit refused to sell while listing the mint, and its terms page said only
"Nothing can be bought here right now: this exit takes no payment at the
moment." No log line explained it.

Cause: **the router's clock was 226,000 s (~2.6 days) behind.** CDK 0.18.3
`fetch_mint_info` rejects a mint whose reported `time` differs by more than
30 s (`Error::MintTimeExceedsTolerance`), so `reach()` failed on every retry,
the mint stayed `away`, `Site::methods()` returned empty, and the exit reported
that it sells nothing. `date -u -s @<correct epoch>` fixed it immediately.

Two upstream defects this exposes, neither changed here:

1. `Mint::reach()` logs only on a **state change**. A mint that has never been
   reached produces no log line at all, so an operational fault is
   indistinguishable from a deliberate configuration choice.
2. The 30 s tolerance means a router that boots without an RTC and has not yet
   synced time **cannot take payment at all**, and says so only as "this exit
   takes no payment at the moment."

## Reproducing

```sh
# On the DUT — every line here is load-bearing (see the defect list above)
mkdir -p /run/fips-exit /run/fips-exit-payd /var/lib/fips-exit-payd
export ACCESS=paid DNS_UPSTREAMS=off MINTS=http://192.168.2.201:37924
export PRICE_MSAT_PER_GB=1000000 PACKAGES='test1h:1MB:10:1' PAY_PORT=5170
setsid /tmp/fips-exitd --control /run/fips-exit/control.sock \
  --mesh-if fips0 --tun fipsexit0 </dev/null >/tmp/exitd.log 2>&1 &
sleep 8
ip addr add 100.64.0.1/32 dev fipsexit0
python3 /tmp/fips-exit up          # rewrites the table: run it BEFORE the route
ip route replace 100.64.0.0/10 dev fipsexit0
setsid /tmp/payd.new </dev/null >>/tmp/payd.log 2>&1 &
netstat -ltn | grep 5170           # must show the CURRENT mesh address
```

Firewall rules the bench needs, in uci so they survive `fw4 reload`:

- `fips` zone: an input rule accepting `proto="4 41"`, and one for `tcp/5170`.
- `fips` zone: `forward=ACCEPT`, `masq=1`.
- A `fipsexit` zone on device `fipsexit0`, `input/output/forward=ACCEPT`, `masq=1`.
- Forwardings: `fips→wan`, `wan→fipsexit`, `fipsexit→wan`.
- `fips` zone: an `ipencap` accept (the `proto="4 41"` rule renders as
  `meta l4proto ipencap` for 4 and `ipv6` for 41, which is wrong for 41 — add
  the ipencap rule explicitly).

## Operational notes

- `nohup` and `disown` do not exist on this BusyBox build; `setsid … &` works,
  and a bare `&` dies with the SSH session.
- `kill $(ps w | grep "[f]ips-exitd" …)` kills the shell running it. Put the
  kill in a script invoked with `setsid sh /tmp/x.sh`.
- `fips-exit-payd` hardcodes `/run/fips-exit/control.sock`; any other
  `--control` path silently disables account sync.
- BusyBox `nc` has no `-U`; query control/admin sockets with `python3`.
- Reachability: host `192.168.2.201` ⇄ router `br-private 192.168.2.1` works;
  `192.168.1.0/24` is one-way.
- The `fips-exit` Python helper hard-requires `ss` (absent on OpenWrt) and
  imports `ssl` unconditionally (`_ssl` cannot load without libssl3). It needed
  a local patch to run at all on a stock 25.12 router.
