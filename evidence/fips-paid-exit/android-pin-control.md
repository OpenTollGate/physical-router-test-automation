# Pin control through the APK — PASS (both legs)

APK SHA-256 `2fc8f440a9eecd5c1f38500f9388f365d9a6db415688c8d2aa5035aa5944f769`
(source b22da23), Android 14 x86_64 emulator-5554.
Harness: `shim/examples/android_exit_pin_control.rs`, phone-exit PR #2 `67a1289`.

One binary, one packet, one destination, one port pair. The **only** difference
between the legs is the npub pinned in the app. A negative zero means nothing
without a positive leg that produces a reply, so both are recorded here.

## Positive leg — this node IS the pin

```
NODE_NPUB=npub1wfnp9fuu4gn6jcfnrrzvmrh3tyzzrgfzhjrwy4fq5mrufk4smfsqm35t8u
READY source_port=40128 destination=10.0.2.2:19284 mode=positive
FLOW_UP after 127.788200487s
REPLIES=1 FIRST_REPLY=127.788200445s
PASS pinned peer receives forwarding
--- endpoint
ENDPOINT_FIRST pin-npub1wfnp9fuu4gn6jcfnrrzvmrh3tyzzrgfzhjrwy4fq5mrufk4smfsqm35t8u
```

The endpoint is an independent witness: it received the nonce, not merely a packet
the buyer claims to have sent.

## Negative leg — the app pins a different npub

Endpoint bind verified (`ENDPOINT_LISTENING`) before anything else started. The
phone reported a live, packet-carrying session to the tested node throughout:

```
t140 peers 3 sess 1 recv 27 deliv 27
t150 peers 3 sess 1 recv 38 deliv 38
t160 peers 3 sess 1 recv 47 deliv 47
--- harness (rc=0)
READY source_port=40128 destination=10.0.2.2:19284 mode=negative
REPLIES=0 FIRST_REPLY=none
PASS non-pinned authenticated peer gets no forwarding
--- endpoint
ENDPOINT_LISTENING
ENDPOINT_TOTAL 0
```

Authenticated node, live receiving session, proven-listening endpoint, zero
packets. That is the refusal, with the control standing behind it.

## Why earlier attempts failed, mechanically

- **Control budget.** The exit needs ~128 s to begin forwarding a fresh flow. My
  earlier endpoint listeners expired at 90–200 s and the harnesses at 75–220 s, so
  the positive leg often ended before the reply could arrive. Widening the windows
  is what made the control pass; the capability was there all along.
- **Endpoint bind failure.** One negative run's listener died with
  `OSError: [Errno 98] Address already in use`, making that zero vacuous. The
  runner now requires `ENDPOINT_LISTENING` and aborts otherwise.
- **Ordering.** Changing the pin disconnects the mesh, so the app must be pinned,
  enabled, connected and dialled before measuring.

## Refuted hypothesis

`mesh apps: none selected; capturing only org.fips.android.phoneexitdemo` does NOT
mean self-capture. `FipsVpnService.establishTunnel` handles it explicitly: with no
apps selected the tunnel claims only `fd00::/8` with no default route and no DNS
server, so the node's underlay is outside its own tunnel.

## Not claimed

UDP pin policy on an x86_64 emulator only. Does not cover TCP pin enforcement,
physical ARM hardware, screen-off/Doze, handover, or sustained load.
