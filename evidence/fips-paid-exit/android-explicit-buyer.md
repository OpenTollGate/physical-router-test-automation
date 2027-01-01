# Explicit emulator buyer topology — forwarding pending

APK SHA-256: `2fc8f440a9eecd5c1f38500f9388f365d9a6db415688c8d2aa5035aa5944f769`.
Buyer built from the same FIPS revision as the APK: `8b8433ab18`,
version `0.6.0-dev`. Do not use the installed `/usr/bin/fips` (0.5.3)
for this test without separately validating protocol compatibility.

Buyer runs on host loopback UDP port 19275 under private ACL isolation.
Android emulator reaches it as `10.0.2.2:19275`. Control command on APK:

```json
{"command":"connect","params":{"npub":"BUYER_NPUB","address":"10.0.2.2:19275","transport":"udp"}}
```

Control access is via `adb -s emulator-5554 shell run-as
org.fips.android.phoneexitdemo nc -U -W 3 files/control.sock`, JSON line on stdin.
Only public identity and bounded status fields should be logged.

Observed both nodes reporting one peer. The phone's native status has
`state=running`, `tun_state=active`, `peer_count=1`, `session_count=0`.
The buyer public identity was saved using the app's Settings UI; persisted pin
readback matched and saving left exit disabled. Enabling through the UI then
persisted `phone_exit_enabled=true`. Reconnected VPN and explicit peer afterward.

This supersedes any interpretation that the earlier UI '4 links' proved mesh
connectivity: that earlier native status had zero peers and zero sessions.

Remaining: current standalone buyer is configured with TUN disabled, so it
cannot yet originate the encapsulated IPv4 test payload through a kernel TUN.
Provide a real app-owned-TUN buyer harness or isolated kernel-TUN topology;
do not use native debug `inject`, which bypasses mesh delivery and cannot prove
this path. No forwarded APK payload or Android protect success is claimed.
