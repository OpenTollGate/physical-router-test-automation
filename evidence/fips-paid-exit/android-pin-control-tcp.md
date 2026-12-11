# TCP pin control through the APK — positive PASS, negative PASS (partial window)

APK SHA-256 `2fc8f440a9eecd5c1f38500f9388f365d9a6db415688c8d2aa5035aa5944f769`
(source b22da23), Android 14 x86_64 emulator-5554.
Harness `shim/examples/android_exit_pin_control_tcp.rs` (phone-exit PR #2).
Same binary, same nonce, same ports, mode selects the leg; `PIN_GATE` holds the
measurement window until the caller has pinned, enabled, connected and dialled.

This exercises the path a browser uses — a real IPv4 TCP handshake over encrypted
FIPS, not a crafted SYN — so the pin policy is checked on TCP, not just UDP.

## Positive leg — this node IS the pin

```
NODE_NPUB=npub1lpfpf2kks36y2mrkl9tnrvad2hthcxqgz7ld45sh8favmnnlqr6q4nkczs
READY destination=10.0.2.2:19284 source_port=40127 mode=positive
FIRST_BYTES=Some(63.217084663) BYTES=71
PASS pinned peer completes a TCP roundtrip
--- endpoint
ENDPOINT_LISTENING
ENDPOINT_ACCEPT 1
ENDPOINT_GOT 71
```

Handshake completed, 71 bytes received, and the independent endpoint accepted the
connection and read the same 71 bytes.

## Negative leg — the app pins a different npub

```
NODE_NPUB=npub10cg0nvjl9sykswgn7583cf5dd04ymjaw7wyvtgv837t7fhrhrgxqxk43z9
READY destination=10.0.2.2:19284 source_port=40127 mode=negative
FIRST_BYTES=None BYTES=0
PASS non-pinned peer gets no TCP forwarding
--- endpoint
ENDPOINT_LISTENING
```

The endpoint never accepted a connection. Critically, the mesh was live during the
window rather than idle, so the zero is not an artefact of a dead path:

```
t20 peers 3 sess 1 recv 1 deliv 1
t30 peers 3 sess 1 recv 2 deliv 2
t40 peers 3 sess 1 recv 3 deliv 3
t50 peers 3 sess 1 recv 4 deliv 4
t80 peers 3 sess 1 recv 15 deliv 15
t90 peers 3 sess 1 recv 17 deliv 17
t100 peers 3 sess 1 recv 21 deliv 21
t110 peers 3 sess 1 recv 26 deliv 26
```

Eight samples with a live session and packets delivered to the app; in every one the
pinned node was someone else and the endpoint accepted nothing.

## Coverage limit, stated plainly

The live-session samples cover roughly 100 s of the ~260 s negative window. Between
them the mesh reported `sess 0` in individual samples, so I cannot claim the session
was continuously live for the whole window. The refusal is demonstrated; full-window
continuity is not.

## Harness defect found here

The first TCP run bound its UDP transport on 19279 while the driver dialled 19285, so
no session ever formed and the control failed as if forwarding were broken. Fixed by
binding the same port the caller dials. The port is now stated in a comment because
the failure mode is indistinguishable from a pin refusal.

## Not claimed

x86_64 emulator only. Does not cover physical ARM hardware, screen-off/Doze,
handover to another transport, or sustained load.
