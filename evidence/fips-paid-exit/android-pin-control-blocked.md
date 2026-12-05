# Pin control through the APK — BLOCKED (positive leg does not forward)

Status: **not established.** Recorded so the gap is never mistaken for a pass, and
so the next attempt starts from facts rather than a theory.

## Why a control is required

The A/B harness (`shim/examples/android_exit_pin_control.rs`, phone-exit PR #2)
sends one identical UDP nonce through the Android exit in two legs that differ
**only** in the app's pinned npub:

- `positive` — this node **is** the pin, so replies MUST arrive.
- `negative` — the app pins someone else, so replies must NOT arrive.

A zero in the negative leg proves nothing unless the positive leg can produce
replies. Any negative result published without the control is withdrawn.

## Measured (positive leg, repeated)

Three ordered positive legs, each after a verified pin write, exit enabled and VPN
up:

```
pin_ok enabled true
vpn_up True
NO_SESSION peers 2 sessions 0
REPLIES=0 FIRST_REPLY=none
pinned peer got no forwarded replies
--- endpoint
ENDPOINT_TOTAL 0
```

One separate probe did reach a live session (`peers 3 sessions 1`, link
`10.0.2.2:19285 connected`) and still produced no reply. That is the only run so
far where the control failed **with** a session rather than without one, so the
failure is not simply "no session".

## Hypothesis refuted by reading the code

The app's log line `mesh apps: none selected; capturing only
org.fips.android.phoneexitdemo` was a candidate explanation (self-capture). It is
**wrong**: `FipsVpnService.establishTunnel` handles that case explicitly —

```
val selfOnly = allowed == 0
if (selfOnly) builder.addAllowedApplication(packageName)
if (selfOnly) {
    // Nothing but fips2go is captured, so claim nothing but the
    // mesh prefix: no default route and no DNS server. ...
```

so with no apps selected the tunnel claims only `fd00::/8` and no default route;
the node's underlay is not inside its own tunnel. A session also came up over
`10.0.2.2`, which the self-capture theory cannot explain.

## Two tooling defects found and fixed while chasing this

1. **Ordering.** Changing the pin disconnects the mesh, so the harness must not
   start before the node is back up with the intended pin. The first scripts
   started the harness first and dialled afterwards, producing dialogs and
   `NoOperationalTransports`. The ordered runner (`pin-leg.sh` + `leg.py`) now
   pins, enables, connects, dials, waits for a session, then measures.
2. **Port reuse.** A stale endpoint held `19284` (`Address already in use`) and a
   stale harness held a UDP port (`NoOperationalTransports`). Ports must be
   proven free before a leg; `pkill` on a root-owned leftover also needs care.

## Established separately, and NOT contradicted by this

The earlier APK runs (UDP roundtrip, TCP roundtrip, live-flow revocation) each
produced replies and stand. They were captured on a different install. This file
records a **harness/topology** limitation, not evidence that forwarding is broken.

## Candidate causes, none confirmed

- The pinned npub the app stores may not equal the harness identity actually
  running when the flow arrives, if the pin write and the harness start race.
- The exit may accept the session but refuse the flow, e.g. the inner source not
  matching the pinned peer's derived inner IPv4. Not tested.
- Relay reachability is poor (Nostr relays 503/timeout), which affects discovery
  but not a manually dialled peer.

## To close this item

Get the positive leg to a real reply, then change only the pin and require zero
replies. Keep both raw logs. Until then the non-pinned-peer refusal stays open and
must not be described as verified.
