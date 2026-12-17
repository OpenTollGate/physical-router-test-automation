# Pin control through the APK — PASS (both legs, now automated)

`tests/phone/test_phone_exit_forwarding.py` — **1 passed in 609.22 s**, unattended.
APK SHA-256 `2fc8f440a9eecd5c1f38500f9388f365d9a6db415688c8d2aa5035aa5944f769`
(source b22da23), Android 14 x86_64 emulator-5554.
Harness: `shim/examples/android_exit_pin_control.rs`, phone-exit PR #2 `67a1289`.

One binary, one packet, one destination, one port pair. The **only** difference
between the legs is the npub pinned in the app. A negative zero means nothing
without a positive leg that produces a reply, so both are recorded here.

## Automated run (the reproducible result)

```
positive: FLOW_UP after 39.590662739s
          REPLIES=1 FIRST_REPLY=39.590662566s
          PASS pinned peer receives forwarding
negative: REPLIES=0 FIRST_REPLY=none
          PASS non-pinned authenticated peer gets no forwarding
1 passed in 609.22s
```

The test requires the endpoint to be listening before anything starts, and a live
mesh session before the measurement window opens, so a zero cannot be an artefact
of a dead listener or a socket that never came up.

## Positive leg — this node IS the pin (first, by hand)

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

## Four harness defects found while automating this

Each produced a failure that looked like a product defect.

1. **Pin ordering.** The positive leg's pin is the harness node's own npub, which
   does not exist until the harness prints it. Pinning must happen after start.
2. **Global pytest timeout.** The suite caps tests at 60 s; the exit needs roughly
   two minutes to begin forwarding, so the run died in the control leg. Fixed with a
   per-test `@pytest.mark.timeout(900)`.
3. **Measurement window eaten by UI automation.** Pinning and connecting the app
   takes ~40 s of adb taps that were being spent out of the measurement window. The
   harness now accepts `PIN_GATE` and holds its window until the test has pinned,
   connected and dialled. Observed gate waits: 39 s and 131 s.
4. **Inherited deny-all FIPS ACL.** A harness started directly inherits the bench
   host's `/etc/fips` ACL, never forms a mesh session, and fails exactly like a
   forwarding bug. It must run under `scripts/run-phone-exit-isolated.sh` — which is
   why the manual runs passed and the first automated one did not.

Also fixed: `scripts/run-phone-exit-isolated.sh` was committed without the execute
bit, so the runner could not be invoked at all.

## Why the earliest attempts failed, mechanically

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
