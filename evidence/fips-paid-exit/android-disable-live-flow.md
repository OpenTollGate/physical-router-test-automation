# Disabling the exit stops an active forwarded flow — PASS

APK SHA256 `2fc8f440a9eecd5c1f38500f9388f365d9a6db415688c8d2aa5035aa5944f769`
(source b22da23), Android 14 x86_64 emulator-5554. Harness af4b29e in
felixfelix-bot/fips-phone-exit PR #2: shim/examples/android_exit_control.rs.

Protocol: buyer sends a UDP nonce repeatedly through the Android exit and counts
each reply carrying that exact nonce. On the first reply it prints FLOW_UP. The
operator then disables the exit through the app UI and creates a marker file; the
buyer then requires zero further replies for 20 seconds.

Buyer output:
```
BUYER_NPUB=npub1ejftpk9eq2mfg5m4fhlkc2k345gtxlhqj6ag485gmml75cltwdjqev5u72
READY source_port=40126 destination=10.0.2.2:19281
FLOW_UP first reply after 103.245599979s
MARKER_SEEN replies_so_far=11
PASS no replies for 20s after disable
FLOW_UP=true total_replies=11
PASS disable stops an active forwarded flow
```
Independent endpoint saw the same nonce:
`ENDPOINT_FIRST ctl-npub1ejftpk9eq2mfg5m4fhlkc2k345gtxlhqj6ag485gmml75cltwdjqev5u72`.

The endpoint is the stronger witness, because it kept listening for 200 s — long
after the disable — and its final count is `ENDPOINT_TOTAL 11`, exactly the 11
replies the buyer received. Neither side observed a 12th packet after the toggle,
so the stop is visible on the exit's egress side and not merely in the buyer's
receive path.

Persisted `phone_exit_enabled` read back false immediately after the toggle and
remained false.

This is a live-flow revocation result: replies were arriving (11 with the exact
nonce) and stopped for the full 20-second quiet window after disable, with the
endpoint still listening and the buyer still sending. The peer link was not torn
down by the control, which is the stronger case: forwarding stopped while the
mesh session stayed up.

Cleanup: exit disabled, VPN disconnected and Android reports no demo service.
Saved test public pin remains. Test public identity only.

Not covered: a wrong-peer/non-pinned authenticated peer attempting the same flow
through the APK; unattended orchestration inside PRTA; physical ARM device; screen
off, Doze, Wi-Fi/cellular handover, thermal and energy behaviour.
