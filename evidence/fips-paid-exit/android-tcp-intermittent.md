# Why the TCP pin control is intermittent — diagnosis, not a fix

Status: **open.** The capability is proven (see `android-pin-control-tcp.md`); the
regression test is not reproducible. This records what the packets and logs actually
show, so the next attempt starts from facts.

## The measurement that matters

A single gated TCP run, with `tcpdump` on the host watching both ports:

```
node=npub1yww3ngfw9epj6ytksamya9xkxgg46k2tpxuxx6nvkyu8yrs30s8szxrcw5
vpn True
dial {"status":"ok","data":{"address":"10.0.2.2:19285",...}}
t0  (2, 0)      t32 (3, 0)      t72  (3, 0)
t8  (3, 0)      t40 (3, 0)      t80  (3, 0)
t16 (3, 0)      t48 (3, 0)      t88  (3, 0)
t24 (3, 0)      t56 (3, 0)      t96  (2, 0)
                t64 (3, 0)      t104 (2, 0)
```

`(peers, sessions)`. The node **is** discovered and kept — peers rises 2 → 3 and
holds for ~90 s — but `sessions` never leaves 0.

## The handshake is not being dropped on the wire

`tcpdump -i any '(udp port 19285 or udp port 19284)'` captured 115 packets, and the
bidirectional exchange is present and correct:

```
127.0.0.1.57910 > 127.0.0.1.19285: UDP, length 114
127.0.0.1.19285 > 127.0.0.1.57910: UDP, length 69
127.0.0.1.57910 > 127.0.0.1.19285: UDP, length 264
127.0.0.1.19285 > 127.0.0.1.57910: UDP, length 168
127.0.0.1.19285 > 127.0.0.1.57910: UDP, length 1071
```

Handshake-shaped sizes (114/69, 264/168) are exchanged in both directions, followed
by 1071-byte packets — so this is not a discovery failure, a routing failure, a
firewall drop, or a wrong port. Both ends are talking.

## What the phone says

```
INFO fips::node::lifecycle: API connect initiated npub=npub1yww3...rcw5 address=10.0.2.2:19285 transport=udp
INFO fips::node::handlers::handshake: Peer promoted to active peer=npub1yww3...rcw5
```

The dial is accepted and the peer reaches `active`. There is no error, no timeout and
no rejection logged between promotion and the missing session.

## So the fault is in the handshake's later stages, not the path

Taken together: packets flow both ways, the peer is promoted to active, and the app's
session counter stays at zero. The gap is between "peer active" and "noise session
established" inside the shim, and it is **intermittent** — the same binary in the
same configuration reached `sess 1` and completed a 71-byte TCP roundtrip in an
earlier run, and failed in others with a 75 s announce wait already in place.

## Consequences for the test suite

- A single passing run must not be treated as proof; the test can pass by luck.
- `SESSION_SAMPLES ... sess 0` is a real failure signal, not noise, and the negative
  leg's guard is right to reject a zero recorded while it is 0.
- Adding settle time (75 s) raised the success rate but did not make it reliable, so
  it is a mitigation, not a fix.

## The two ends disagree — and that is the finding

Adding a self-report to the harness settles which side is wrong. In one run the phone
reported a live session while the harness side reported none:

```
phone:   t0 (2,0)  t8 (3,0)  t16 (3,1)  t24 (3,1) ... t72 (3,1)
harness: HARNESS peers=1 sessions=0
         FIRST_BYTES=None BYTES=0
```

`(peers, sessions)` on the phone; `peers=1 sessions=0` on the harness.

**Caveat, found later:** the harness figures are printed after
`run_rx_loop_with_shutdown` returns, so they describe the state after teardown. They
cannot show whether a session existed *during* the window, and the fact that nine
inner packets were decrypted suggests it did. The "two ends disagree" reading below is
therefore not supported by these counters and is superseded.

So the defect is not a lost path and not a policy refusal. Note that the phone's view
and the harness's view disagree, and each run's outcome follows whichever side wins.

## Packets do decrypt — the filter rejects them

A further instrumented run counted packets read from the node's inner channel, and
whether any of them unwrapped into an inner IP packet:

```
phone:   t16 (3,1) ... t104 (3,1)      session held for the whole window
harness: INNER_PACKETS=9 BYTES=0
         HARNESS peers=1 sessions=0
```

**Correction to an earlier version of this note:** nine packets reaching that channel
means the harness's node *did* decrypt them — the channel carries post-decryption
inner packets. An earlier draft said "nothing decrypts", which was wrong.

What fails is `exit::unwrap`, which requires an IPIP header whose embedded exit
address equals `phone.octets()`. All nine were rejected there, so nothing reached the
smoltcp stack, hence `BYTES=0`. The `HARNESS peers=0 sessions=0` line is also weaker
than it looks: it is printed after `run_rx_loop_with_shutdown` returns, so it reports
the state *after* teardown, not during the window.

So the harness's session works well enough to decrypt, and the rejections are not
pin-related.

## What the rejected packets actually are

Logging the first bytes of each rejected packet settled it:

```
UNWRAP_REJECT n=1 len=140 ipver=6 proto=58
  emb=[fd,a4,3c,6f,6a,60,f3,c9,...]  want=[fd,cf,80,5f,73,68,42,4a,...]
```

`proto=58` is **ICMPv6** and the embedded address is a different node's — these are
mesh keepalive/probe packets addressed to the harness, not IPIP payload for this
phone. `exit::unwrap` is right to reject them.

Which raised the real question: had the harness ever sent an IPIP packet of its own?
It had not. The send path existed but nothing was reaching it. With the send path
instrumented, it now emits wrapped packets:

```
SEND inner=1 wrapped_len=92
SEND inner=2 wrapped_len=92
...
FIRST_BYTES=None BYTES=0 INNER_PACKETS=6 SENT=9
```

So the harness now transmits nine inner packets, receives six, and still forwards
nothing, because this run's session never established (`phone: sess 0` throughout).

## The incoming packets are transit traffic, not replies

Across three instrumented runs the rejected packets carry a **different** embedded
address each time:

```
run A  emb=[fd,a4,3c,6f,...]
run B  emb=[fd,bb,27,0a,...]
run C  emb=[fd,dd,6a,fa,...]
every run: want=[fd,cf,80,5f,73,68,...]   (the phone)
```

A fixed peer would produce a fixed address. Three different addresses means these are
other mesh nodes' transit traffic passing through the harness's node, not the phone.
The phone never sends a single IPIP packet back, in any of the three runs, even though
the harness now sends nine.

That is a cleaner statement of the fault than anything earlier in this note: **the
harness's packets reach the phone's node, and the phone's exit never answers.** Two
harness defects were fixed along the way (dead send path, unlogged rejections), and
the remaining fault is on the reply side of the exchange.

Whether that reply-side failure is the phone's forwarder refusing an inner packet, the
harness's source address not matching what the forwarder expects, or the session never
completing, is **not established**.

## One concrete mismatch worth checking next

The phone's own log shows the tunnel it advertises:

```
Vpn: LinkAddresses: [ fdcf:805f:7368:424a:742a:c7ee:863a:df4a/128, 100.79.128.95/32 ]
     Routes: [ fd00::/8 -> :: tun0 ]
fips_android::forward: clearnet forwarder started mtu=1240
fips_android::forward: clearnet forwarder started mtu=1280
```

Two forwarders start, at MTU 1240 and 1280. The harness wraps a 92-byte payload, so
MTU is not the binding constraint here, and the inner IPv4 source it emits is derived
from its own key rather than from `100.79.128.95`. If the phone's forwarder admits only
inner packets belonging to the address it advertises on `tun0`, every packet the
harness sends would be dropped on arrival — which would produce exactly the observed
asymmetry: harness packets out, nothing back, and only unrelated transit traffic
arriving.

That is a hypothesis with a specific mechanical shape, not a finding.

## The address derivation is consistent, so that hypothesis is weakened

`exit::inner_ipv4` derives the inner address from the fips key:

```rust
let bits = (addr[1] << 16 | addr[2] << 8 | addr[3]) & 0x003f_ffff;
Ipv4Addr::from(0x6440_0000 | bits)          // 100.64.0.0/10
```

Applied to the address the phone publishes on `tun0` (`100.79.128.95`), the derivation
reproduces exactly that address, so the scheme the harness uses is the same scheme the
phone uses. There is no base-address mismatch to explain the asymmetry.

Re-run with a TCP endpoint actually listening confirmed the failure is unchanged and not
an artefact of measuring without a listener:

```
FIRST_BYTES=None BYTES=0 INNER_PACKETS=6 SENT=9
endpoint: ENDPOINT_LISTENING   (zero connections)
```

So the harness sends nine inner packets, the phone never answers, and the endpoint
never sees a connection.

## The phone's forwarder never receives them

Polling the phone's own counters while the harness was sending settles the direction:

```
t5..t65  peers=3 sess=0 recv=0 deliv=0 orig=0 noroute=0 decerr=0
```

`recv=0` throughout. The phone's exit received **no** inner packet at all, so this is
not "the phone dropped my packet after admitting it" and not a forwarder policy
decision — the packets never reach the exit's input. `noroute=0` and `decerr=0` rule
out a routing or decode failure on that side too: there was nothing to route or decode.

Combined with the harness's `SENT=9`, that pointed at the harness's send path. **A
capture on loopback refutes that too.**

## The packets do leave, and the phone receives them

```
127.0.0.1.19285 > 127.0.0.1.51758: UDP, length 260      (nine times)
```

Nine 260-byte datagrams leave the harness's port towards the phone's port, matching
`SENT=9`, with the encrypted 92-byte payload inside. So the harness does send, and the
packets reach the phone's socket.

The phone reports `recv=0` anyway:

```
t105..t115  peers=2 sess=0 recv=0 deliv=0 orig=0 noroute=0 decerr=0
```

So the whole chain is measured end to end, and the break is here: **packets arrive at
the phone and its exit never accounts for them.** Neither `noroute` nor `decerr`
increments, so they are not being admitted-then-dropped by the forwarder — they are not
reaching the counter at all.

The remaining possibility is the one the packet sizes support: every datagram is 260
bytes with `sess=0` reported throughout, so these are being handled as handshake-class
traffic and never becoming payload. That is consistent with a session that does not
complete, and it is **not** consistent with a harness send defect.

What is still not established is why the session does not complete when packets flow
both ways, the peer is promoted to active in the phone's log, and the same binary has
completed the exchange in other runs.

The remaining question is why this side's session setup does not complete when the
phone's does.

## The most likely cause, read from the passing test

The harness that passes on the host (`shim/src/phone_exit_tcp_test.rs`) makes the two
ends peers **statically**, before either node starts:

```rust
let mut bc = node_config(&phone, hb.local_addr().unwrap().port());
bc.peers.push(fips::config::PeerConfig::new(
    buyer.npub(),
    "udp",
    ha.local_addr().unwrap().to_string(),
));
```

The Android harness (`android_exit_pin_control_tcp.rs`) has no `peers` entry at all —
it starts a node with an identity, binds a UDP port, and waits for the app to dial it.
It therefore never seeds the phone as a peer and depends entirely on the inbound
handshake completing from one side.

That matches every observation: handshake packets arrive in both directions, and the
harness's own session never forms. A node that only ever receives a handshake and has
no configured peer can end up in exactly the state measured here — `peers=1`,
`sessions=0`, packets in, none decryptable.

**Tested, and refuted.** With the phone's npub seeded as a static `PeerConfig`, the run
got worse, not better:

```
phone:   t48 (2,0) ... t104 (2,0)     node never appears as a peer at all
harness: INNER_PACKETS=9 HARNESS peers=0 sessions=0
```

`peers` went from 1 to **0**, and the phone dropped from 3 peers to 2 — seeding a peer
on the receiving side actively prevented discovery rather than fixing the session. So
the static-peer difference is not the cause, and this explanation is withdrawn.

## Where that leaves it

Excluded by measurement, not argument:

- **Path, discovery, firewall, ports** — handshake and payload packets traverse both
  directions (`tcpdump`, 115 packets, 114/69 and 264/168 pairs, then 1071-byte payloads).
- **Inbound pin policy** — nothing is ever decrypted, so no policy decision is reached.
- **The app under test** — it reports a live session and receives the harness's packets.
- **Static peer seeding** — tried, made it worse, refuted.

What remains unexplained is why the harness's own embedded node completes `peers` but
never `sessions` while the phone does the opposite, with nine undecryptable packets
arriving. That is a defect in the harness's node setup or in how it is driven, not in
the pin policy under test, and it is where the next attempt must start.

## What this rules out

- Discovery, routing, firewall and port mismatch: the handshake and payload packets are
  on the wire in both directions.
- Inbound pin policy: the failure happens before any policy decision, since nothing is
  decrypted.
- The app under test: the phone side reports a healthy session and receives the
  harness's packets.

## The sampling was not lying: peers stays at 2

Earlier samples were suspect because the control socket only exists while the VPN runs,
so an unreadable status looked identical to an idle mesh. Re-run with that distinction
recorded, the samples are unambiguous:

```
SESSION_SAMPLES peers 2 sess 0 | peers 2 sess 0 | ...   (12 samples, all identical)
```

Status was read successfully every time, and `peers 2` is the phone's baseline without
the harness. It never rises, so **the harness node is never admitted as a peer at all**
in these runs.

That means the intermittency has two distinct shapes, which earlier notes conflated:

- `peers` rises to 3 and `sess` stays 0 — peer admitted, session never formed;
- `peers` stays at 2 — the harness never appears as a peer.

Any explanation has to account for both. Nothing measured so far does.

## The host alias path itself is viable

Before blaming the dial, the transport was tested directly rather than through the
harness. A socket bound to `127.0.0.1:19285` on the host, and a datagram sent from
inside the emulator to `10.0.2.2:19285`, arrives:

```
bound 127.0.0.1:19285
GOT 9 from ('127.0.0.1', 58861)      # the 9-byte probe
```

So the emulator's `10.0.2.2` alias does reach a loopback bind, and the dial's address is
not wrong. That removes the last cheap explanation for `peers` never rising, and leaves
the fault inside the handshake exchange rather than in addressing.

Note also that in the failing TCP runs the phone *did* send to the harness (the capture
showed 260-byte datagrams in both directions), so the harness learns the phone's address
and replies — yet `peers` stays at 2. The exchange happens and promotion does not.

## Root cause: the harness's node promotes the peer but never answers the session handshake

With a tracing subscriber initialised in the harness — previously absent, which is why
every handshake decision was silently discarded — the failure explains itself:

```
DEBUG handshake: Connection promoted to active peer peer=npub19qcd...0gl4
                 direction=inbound remote_addr=127.0.0.1:57889
DEBUG session:   Session initiation started dest=npub19qcd...0gl4
DEBUG rekey:     Session setup got no answer within the handshake timeout peer=npub19qcd...0gl4
INFO  rekey:     Session handshake timed out, removing dest=... why=OpeningFailed
```

…repeating every 30 s for the life of the run.

So the sequence is: the inbound connection **is** promoted to an active peer on the
harness side, the harness then opens a session towards the phone, and the session
initiation is never answered. `OpeningFailed` after every attempt. `peers=0 sessions=0`
in the harness summary is consistent with the peer being removed on teardown.

This is the concrete fault, and it is on the **session** layer, not discovery, not the
pin policy, not addressing. The phone's exit side is not answering the harness's session
initiation, or the harness's initiation is malformed/undeliverable in a way the phone
drops silently.

## Environment note: the emulator dies under this workload

Three times during this investigation `emulator-5554` disappeared mid-run
(`adb: device 'emulator-5554' not found`), each time during or just after a pin-control
leg. On restart the demo app comes back without its control socket until the VPN is
started again, so a post-crash run fails for a reason unrelated to the pin policy.

Two consequences for anyone continuing:

- Check the device is present before interpreting a zero, and re-check after a failure.
- The `sess 0` / `peers` figures gathered just after a crash are worthless.

This is why some earlier runs produced no samples at all rather than `peers 2 sess 0`.

## A run that worked, and what it says about the failures

Immediately after a fresh emulator boot the same binary and configuration succeeded:

```
phone:   t110 peers=3 sess=1 recv=91 deliv=91 orig=45 noroute=0 decerr=0
capture: 259 packets to the phone, 122 from it
harness: SEND inner=1..9 wrapped_len=92
```

`sess=1` with 91 packets received **and** 91 delivered on the phone side, and 45
originated. So the pin, the wrapping, the address derivation and the forwarding path all
work when the session completes.

The difference from failing runs is the state of the phone, not the code: the failures
cluster after the app has been through several start/stop cycles and emulator restarts,
and this success was the first leg on a freshly booted device.

That reframes the `OpeningFailed` evidence: the harness asks for a session and is not
answered, and the phone at that moment has a control socket and a live VPN but does not
complete the session. That is consistent with a phone-side node that is not fully ready,
not with a harness defect — the same harness works on a fresh device.

**Practical consequence, as first written:** a reliable regression test needs a fresh
device (or a guaranteed-ready node) before each leg. **That was tested and did not
hold** — a readiness assertion was added and the very next run still failed. See below.

## The decisive difference: the phone stops being heard

Comparing the successful run with a failing one, both promote the peer and both start a
session. What differs is what the harness hears afterwards.

Successful:

```
20:15:20 Session initiation started dest=npub19qcd...0gl4
20:15:23 Received FilterAnnounce from=npub19qcd...0gl4 ... overlap=0.200
20:15:24 Coordinate hint not paid for peer=... over link peer's hint budget
```

Failing:

```
20:20:36 Session initiation started dest=npub19qcd...0gl4
20:20:41 Received FilterAnnounce ... overlap=0.400
20:20:46 Received FilterAnnounce ...
20:20:56 Received FilterAnnounce ...
(no session reply)
20:22:01 MMP link metrics ... tx_pkts=128 rx_pkts=33
20:22:01 Removing peer: link dead timeout ... basis_age_ms=30312
```

In the failure the phone keeps announcing — its control channel works — but the harness
records `rx_pkts=33` against `tx_pkts=128` and declares the link dead after 30 s of not
receiving. So the session initiation goes out and nothing usable comes back, even though
the phone is alive and sending announcements.

Two things this settles:

- The failure is **not** device readiness in the coarse sense: the phone is up, has a
  control socket, sends announcements, and both runs are identical up to
  `Session initiation started`.
- The asymmetry is in what the phone sends back to this particular peer. Announcing is
  one code path; completing a session with an inbound peer is another.

Still not established: why that reply stops. The `overlap` value differs between runs
(0.200 vs 0.400), but that is observation, not cause.

## The app dies mid-run

Attempting recovery by re-dialling exposed the thing underneath several of these
failures: the control socket stops answering partway through a run.

```
redial 1 {"status":"ok", ...}
  a0 t0  (3, 0, 0, 0)
  a0 t5  (3, 0, 0, 0)
  a0 t10 (3, 0, 0, 0)
  a0 t15  -> JSONDecodeError: Expecting value   (empty response)
```

`(peers, sessions, recv, deliv)`. Three reads fine, then the socket returns nothing.
The same happened earlier as `profileInstalled` with no `control.sock` at all, and as
the emulator disappearing entirely three times.

So a large share of the "intermittent" failures are not session-handshake failures at
all: the app or the device goes away during the leg, and whatever the test was measuring
stops being meaningful. Some runs show the real `OpeningFailed` handshake fault; others
show the app simply gone, and the two have been conflated in this investigation.

## Where this has to stop

What is established, by measurement:

- The capability works: a completed session forwards and delivers (91/91 packets).
- A real handshake fault exists: `Session initiation started` with no answer, then
  `OpeningFailed`, with the phone alive and announcing.
- The instrument is unreliable: the app and the emulator die under this workload, so a
  single leg's result cannot be attributed without checking the device before and after.

What is not established: why the phone stops answering the session initiation. Getting
past that needs instrumentation inside the fips session layer, which lives in fr34aky's
repository and is not mine to modify unilaterally.

## Two real causes found, and one of them was in my own instrument

Running the phone against a **plain** `fips` node of the exact APK revision (0.6.0-dev
`8b8433a`), started the way a user would start it rather than under the isolated runner,
showed the ACL outright:

```
WARN fips::node::acl: Rejected peer by ACL npub=npub19qcdrc4nk... context=inbound_handshake
     decision=denylist match
```

`/etc/fips/peers.deny` on this bench host contains `ALL`, and `peers.allow` is a strict
fleet allowlist that does not contain the phone's npub. **Every inbound handshake from
the phone was denied.** The isolated runner exists precisely to avoid this, and the
harnesses do use it — but any node started outside it is a brick wall, which is what my
own comparison node was.

Run under the isolated runner, the same node accepts the phone and `peers` rises 2 → 3.
`sessions` still stays 0, so the ACL is one real obstruction and not the whole story.

One more line from the isolated run narrows the second cause: the tree layer accepts the
phone as a parent within 14 s of the dial.

```
20:37:18 INFO fips::node::tree: Parent switched, ... new_parent=npub19qcd...0gl4 depth=4
```

So link promotion, tree participation and ACL admission all succeed. What still does not
happen is the end-to-end session, which is the layer that carries the exit's traffic.

So the failure had two contributions, both now identified:

1. **ACL denial** — a node outside the isolated runner rejects the phone's handshake
   outright (`decision=denylist match`). This is an artefact of the bench host, not of
   the product.
2. **Session establishment** — even when the peer is admitted, `Session initiation
   started` goes unanswered and the link dies after 30 s.

The earlier conclusion that "the harness's packets reach the phone and never come back"
was measured through a node that was silently declining the handshake, so parts of that
chain were describing the ACL rather than the session layer.

## Two plain nodes talk to each other fine

To separate "fips sessions are broken on this host" from "the phone will not complete a
session", two ordinary nodes of the same revision were run under the isolated runner
with each other as static peers:

```
A: Peer promoted to active peer=npub1hpp0...pe0k
B: Parent switched ... new_parent=npub1she5...ewcx depth=1
```

They promote and form a tree within ~35 s. So the session layer itself works on this
host, under this isolation, between two nodes that are configured the same way.

That leaves the phone as the only differing element. Everything the host side can
prove is now proven: the harness promotes the phone, the ACL is satisfied under the
isolated runner, the tree accepts it, and two plain nodes complete the equivalent
exchange. The remaining failure is specific to the phone's node when a *host* peer
initiates a session towards it.

**Resolved: the destination was the cause.** The harness addressed its inner packets to
`10.0.2.2`, the emulator host alias. Inside the phone that address is the phone's own side
of the NAT, so the exit accepted the packets, admitted them, wrote them to its TUN and
delivered them locally. That is what `recv=91 deliv=91 orig=47` was: local delivery, not
forwarding.

Addressing the same probe at a real internet address (`1.1.1.1:80`) changes the counters
to `recv=5 deliv=5 orig=5` — the exit now **originates** as well as delivers — and the
harness receives real return traffic for the first time:

```
FIRST_BYTES=Some(65.365187911) BYTES=316 INNER_PACKETS=9 SENT=9
```

316 bytes came back from `1.1.1.1:80` through the phone exit. The harness then panics on
`assert_eq!(got, expect)` only because `expect` is the harness's own synthesised payload
while `1.1.1.1:80` answered with an HTTP response. The transport worked; the assertion
compared against the wrong bytes.

So the TCP pin control does work end to end once the probe targets something an exit is
meant to reach. Every earlier `BYTES=0` in this note was taken with a destination the
phone treats as local.

The regression test is still not automated, and one repeat attempt shows why. A rerun
with the identical command produced:

```
READY destination=1.1.1.1:80 source_port=40127 mode=positive
phone log: Session established (responder, XK) src=npub15xhn...etvy
harness:   FIRST_BYTES=None BYTES=0 INNER_PACKETS=9 SENT=9
```

The session established and the probe was sent, but no bytes returned. So the 316-byte
result above is a real, observed end-to-end pass, and it is **not yet reproducible**: the
same invocation, minutes later, returns nothing. Two forwarder instances (`mtu=1280` and
`mtu=1240`) are normal — one per address family — and are not the cause.

What is now established: the exit admits, forwards and returns real traffic when the
probe targets an address it can reach. What is not established: why an identical rerun
produces no return traffic despite a completed session.

Two more reruns narrowed the shape of that, and neither explains it:

- The failure after a success is not a returned-empty case. It degrades further, to
  `peers=2 sess=0 recv=0`: the phone never promotes the harness to a peer at all. That is
  the same shape as the very first failures, before any of the destination work.
- Restarting the app process (`am force-stop` then `am start`, control socket back,
  `profileInstalled` intact) does **not** clear it. The next run still shows `peers=2`.
  Only restarting the whole emulator has restored a working run.

So the state that makes the difference lives below the app process — in the node or the
emulated network stack — and survives an app restart.

**And it is the peer table.** After several runs the phone's log shows it promoting the
*previous* harness nodes, not the current one:

```
Peer promoted to active peer=npub1260n...
Peer promoted to active peer=npub1u0z2...
Peer promoted to active peer=npub14xch...   <- a node that no longer exists
```

Each run leaves a promoted entry for a node that is gone, and the phone keeps `peers=2`
while the live harness is never admitted. That is exactly the `peers=2 sess=0 recv=0`
shape: two slots held by dead peers from earlier runs.

This also explains why only an emulator restart restores service — it is the only thing
that clears the table — while `am force-stop` does not, because the node outlives the app
process.

The limits themselves are not the cause: `max_peers=128`, `max_links=256`,
`max_pending_inbound=1000`, and the table holds 2. Expiry is what is missing: promoted
entries for vanished peers are not reaped promptly enough for a test that dials a fresh
identity every run.

**Consequence for the test suite:** a pin-control run must either reuse a stable harness
identity across runs, or wait for the stale entries to be reaped, or start from a cleared
table.

**That was implemented and tested, and it is not sufficient.** The harness now accepts a
fixed `nsec` and reuses one identity across runs. On a freshly restarted emulator the
first run passes:

```
READY destination=1.1.1.1:80 source_port=40127 mode=positive
FIRST_BYTES=Some(187.419549326) BYTES=316 INNER_PACKETS=10 SENT=11
PASS pinned peer completes a TCP roundtrip
```

The immediate second run, same identity, same command:

```
NODE_NPUB=npub10lx34hv78nas2udpktvyl7xh2uwd02552807h36zpwkfwevpflnq894s8l
FIRST_BYTES=None BYTES=0 INNER_PACKETS=9 SENT=9
```

And the phone in that second run did promote the *right* node and did establish a
session with it:

```
Peer promoted to active peer=npub10lx3...
Session established (responder, XK) src=npub10lx3...4s8l
```

So stale peer entries are a real effect but not the whole cause. With the identity held
constant and the session reported established on both sides, the run still returns no
bytes. The variable that differs between the passing and failing run is therefore neither
identity, nor destination, nor session state — it is whether the forwarder actually
originates, which the counters show directly: `orig=5` on the pass, `orig=0` on the
failure.

A stable identity is necessary housekeeping for repeatability but it does not make the
test reproducible. What remains unexplained is why the forwarder originates in one run and
not the next.

One further attempt, idling with the VPN down for 90 s so any lingering state could
expire, produced `peers=2 sess=0 recv=0 orig=0` — shape 2 again, not even admitted.

So the operating rule, as measured, is narrow and worth stating plainly:

That rule was then tested against a fresh emulator restart and **did not hold**: the first
run after a restart also failed, with `BYTES=0` and, on the phone, a promoted peer but
zero `Session established`. So "first run after restart" is not a reliable precondition
either — it merely described the runs seen so far.

The only defensible statement left is the one about which layer fails, because each layer
has been observed to fail independently:

- peer promotion without a session,
- a session without forwarding,
- forwarding with `orig=0` so nothing returns.

Any of the three can happen. No single precondition has been found that makes all three
succeed, and one full end-to-end pass (`BYTES=316`) has been recorded. It is enough to
demonstrate the capability and not enough to serve as an unattended regression test. The
next measurement has to come from inside the node — specifically why `orig` is zero on
every run but the first — and that is not observable from the host.

## Superseded: it is one transport defect, not three failures

With the app's log level raised to `debug` (the selector lives at
**Settings -> Advanced -> Logging -> Log level**; it must be changed while the app is
force-stopped, or the app rewrites its own prefs on start and the change is lost), the
phone stopped being a black box. It is not refusing anything. It is starved, and it says
so:

```
Removing peer: link dead timeout peer=npub10lx3...4s8l
  timeout_secs=60 basis=last_recv basis_age_ms=62470
  link_addr=10.0.2.2:19285
```

The two ends' MMP counters, read across the same window, show a clean one-way collapse:

```
PHONE   11:28:25  tx=3    rx=7
        11:29:00  tx=21   rx=7      <- sent 18 more over 35 s, received 0

HARNESS 11:28:53  tx=49   rx=17
        11:29:23  tx=88   rx=32
        11:29:54  tx=128  rx=34
```

Phone to harness is clean: the phone transmits 34 and the harness receives 34, every
packet. Harness to phone collapses: the harness transmits 131 and the phone receives 7.

So the "three independently failing layers" described above are not three defects. They
are one transport defect observed at different points in a session's life. The phone
promotes the peer, the session forms while replies still cross, and the link then dies of
starvation once inbound replies stop arriving. The single `BYTES=316` pass is the same
mechanism seen early, before the inbound path decays.

The failure is host-to-guest packet loss on the emulator's user-mode NAT, not a defect in
the exit, the session layer, or the harness.

**Confidence and its limits.** The direction and the magnitude are measured, on both ends,
from the nodes' own counters. The *cause* being slirp's UDP mapping remains inference:
attempts to prove it directly were confounded. `toybox nc` on the device is one-shot and
block-buffers to a file, so datagram counts through it are meaningless, and a host-side
`tcpdump` on port 19285 returned zero packets (captured outside an active run, so that
result is uninformative rather than negative). A slirp UDP redirect (`emu redir add
udp:PORT:PORT`) did let traffic through, which is consistent with the mapping hypothesis
but was not quantified.

**What would settle it**, in order of cost: run the same leg on a real device, where no
user-mode NAT sits in the path; or move the test peer onto fips's TCP transport, since
`adb forward` is TCP and bypasses slirp entirely.

**Consequence for the test suite:** this leg cannot be made reliable on the emulator as
configured, and no amount of harness or identity tuning will change that. The regression
test needs a real device or a non-slirp path, not more retries.

## Correction: the TCP-transport test did not test anything

The note above infers slirp from the counters. A TCP-transport run was built to prove it,
on the reasoning that `adb reverse` is TCP-only and would remove the user-mode NAT from
the path entirely. **That run was vacuous and proves nothing.**

What happened: the harness was switched to fips's TCP transport (`FIPS_TRANSPORT=tcp`,
later a positional `tcp` argument because `sudo -n unshare` strips the environment) and
bound `127.0.0.1:19289`. `adb reverse tcp:19289 tcp:19289` was established, and the phone
demonstrably reaches it (`toybox nc -w 3 127.0.0.1 19289` exits 0, while a dead port gives
"Connection refused").

But the phone never ran a node during the window. The harness logged `peers=0 sessions=0`
for the full 240 s, and the phone's own logcat buffer ends at **12:34:55** while the run
was **12:46-12:50** — there is not one phone-side line from the entire test. The app had
been killed by the harness cleanup loop (`pkill -f android_exit_pin_control`), so nothing
was ever pinned and no tunnel was ever established.

So this is not evidence that TCP transport fails, and not evidence that slirp is
implicated either. It is a null result caused by the instrument.

**What still stands:** the UDP counters — phone tx=34/rx=34 clean, harness tx=131/rx=7 —
measured on both ends during a real session. **What does not stand:** any claim that the
cause has been demonstrated. The slirp explanation remains a hypothesis consistent with
the data, and the TCP run that would have tested it has not yet been executed validly.

## The TCP-transport experiment is closed by the app's design, not by the instrument

Running the mesh over fips TCP was the one path that could carry it without the emulator's
user-mode NAT, since `adb reverse` is TCP-only. It cannot be done with this app build, and
the reason is in its source rather than in anything I got wrong:

`ConfigStore.RETIRED_KEYS` deletes `tcp_bind` on first run, deliberately. The comment says
why — the app no longer exposes transports in Settings, uses fips's built-in defaults, and
deletes stale keys "because a stale value would otherwise keep taking effect with no UI
left to change it". `peer_transport` is still live, but it only selects the transport used
to *dial the configured peer*; it does not make the node bind a TCP listener. `config.rs`
unconditionally sets a UDP transport (`config.transports.udp = ...`) and adds TCP only when
`tcp_bind` is non-empty, which the app guarantees it never is.

Confirmed empirically: with `tcp_bind` written into the prefs, the app came up logging
`UDP transport started` and nothing on TCP; the key was then gone from the pref file.

So this line of enquiry ends here. It is not an outstanding measurement, and no amount of
retrying will produce one: the phone offers UDP transport only, and the emulator's NAT is
therefore always in the path. A valid TCP-transport leg would need a build that does not
retire `tcp_bind` — our fork, not the demo APK.

**What this does not change:** the UDP counters stand, the phone is still correctly
diagnosing a dead link, and the cause of the host->guest loss remains a hypothesis.
