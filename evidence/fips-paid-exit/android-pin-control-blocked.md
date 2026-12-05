# Pin control through the APK — BLOCKED (vacuous negative leg)

Status: **not established.** Recorded so the gap is not mistaken for a pass.

The A/B harness (`shim/examples/android_exit_pin_control.rs`, phone-exit PR #2)
sends an identical UDP nonce through the Android exit in two legs that differ only
in the app's pinned npub:

- `positive` — this node **is** the pin, so replies MUST arrive.
- `negative` — the app pins someone else, so replies must NOT arrive.

Both legs are needed: a zero in the negative leg means nothing unless the positive
leg can demonstrably produce replies.

## Measured

Positive leg (the control):

```
node_npub=npub1588h7wy4k6htnvuh0jj0lgmxrcrjratqrrudayk735fetqhrwkyqlndcj5 mode=positive
pinned_and_enabled
vpn_up
phone_peers 2 sessions 0 NO_SESSION
REPLIES=0 FIRST_REPLY=none
pinned peer got no forwarded replies
--- endpoint
ENDPOINT_TOTAL 0
```

The phone reported two peers and **zero sessions**, and the endpoint saw nothing.
Because the control produced no forwarding, the negative leg's zero is
**uninformative** and is NOT reported as a pass. Earlier single-leg negatives are
withdrawn for the same reason.

## State that differs from the working runs earlier in this session

The working UDP/TCP/revocation runs were captured before the app was rebuilt and
reinstalled. In this run the app's own log reports:

```
I FipsVpnService: mesh apps: none selected; capturing only org.fips.android.phoneexitdemo
```

That is a candidate cause worth testing, not a proven one: the documented
invariant is that the app must never be captured by its own tunnel, and this line
says the tunnel captures exactly the app itself. If the node's underlay is inside
its own tunnel, direct connectivity to the harness is impossible and the observed
`session_count 0` follows. It was not verified in this run.

## Also observed, unrelated

Nostr relays unreachable (`nos.lol`, `relay.nostr.band`, `relay.damus.io` 503),
so no relay-assisted path was available. UDP socket buffers clamped by the
emulator kernel.

## What is required to close this item

Run the positive leg to a real reply first, then the negative leg with the pin
changed to a different authenticated identity, and keep both raw logs. Until the
control passes, the non-pinned-peer refusal must stay open and must not be
described as verified.
