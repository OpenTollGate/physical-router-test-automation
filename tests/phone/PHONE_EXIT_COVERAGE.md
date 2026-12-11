# Phone-exit acceptance coverage

Target: felixfelix-bot/fips-phone-exit draft PR #2.
Installed package: org.fips.android.phoneexitdemo, versionCode 43.
APK sha256 `2fc8f440a9eecd5c1f38500f9388f365d9a6db415688c8d2aa5035aa5944f769`,
source `b22da23`. Emulator: Android 14 x86_64, `emulator-5554`.

This is a coverage ledger. Every PASS below cites the run that produced it; anything
not measured is listed as not measured.

## Verified on the APK

- PASS — install and launch; distinct FileProvider authority. Visible buyer field,
  save-pin button and enable switch.
- PASS — **UDP forwarding through the real APK.** Nonce sent via the encrypted mesh,
  `PhoneExit` forwards to a host UDP endpoint, endpoint echoes, buyer receives the
  matching nonce.
- PASS — **TCP forwarding through the real APK.** Real IPv4 handshake over encrypted
  FIPS, 71 bytes delivered to an independently listening endpoint which recorded the
  same bytes (`android-tcp-roundtrip.md`).
- PASS — **socket protection is fail-closed.** A false callback refuses egress before
  connect/send; an *absent* callback is replaced by a refusing one inside `PhoneExit`.
  Proven by mutation (`&& false` made the test fail) and by a leak test that showed the
  payload reaching the destination before the fix (`android-protect-gap.md`).
- PASS — **live-flow revocation.** 11 nonce replies, then zero for 20 s after disabling
  the exit, with the peer link still up. The endpoint's own egress count
  (`ENDPOINT_TOTAL 11`) is the independent witness (`android-disable-live-flow.md`).
- PASS — **VPN service start/stop** without clearing app data (opt-in
  `PHONE_EXIT_ALLOW_CONNECT=1`).

## Verified by pin control

- **NOT ESTABLISHED — UDP pin policy as a regression test.** An earlier run passed
  (`1 passed in 609.22 s`, `android-pin-control.md`), but that run predates the
  session-sampling guard, so it may have passed with no live session. Re-runs after the
  guard was added fail, most recently in the **control** leg (`REPLIES=0`, exit 101),
  which means the failure is not specific to the negative case.
- **NOT ESTABLISHED — TCP pin policy as a regression test.** The destination was the
  first real cause and is fixed: the harness used `10.0.2.2`, the emulator host alias,
  which inside the phone is its own side of the NAT, so the exit delivered locally and
  nothing returned. Aimed at a public address instead, one run passed end to end:
  `BYTES=316`, `PASS pinned peer completes a TCP roundtrip`.
- It is still not repeatable, and the reason is now known: **the emulator's user-mode NAT
  drops host-to-guest UDP**. The phone's own MMP counters, read against the harness's over
  the same window, show phone->harness clean (34 sent, 34 received) and harness->phone
  collapsed (131 sent, 7 received). The phone then correctly declares `link dead timeout`
  and removes the peer. Earlier readings of "three independently failing layers" were this
  one defect seen at different points in a session's life, not three defects.
  `android-tcp-intermittent.md` carries the counters and the confidence limits.
- Consequence: this leg cannot be made reliable on the emulator as configured. No harness
  or identity tuning changes it. It needs a real device, or fips's TCP transport via
  `adb forward`, which bypasses slirp.
  `android-tcp-intermittent.md` records each of these and the measurements that
  excluded the alternatives.
- The pin-policy *capability* is evidenced — a 316-byte return through the exit, a
  71-byte roundtrip against a local endpoint, and 11 forwarded nonce replies before a
  live revocation. What is missing is a repeatable test that demonstrates refusal
  against a live session.

## Verified on the host

- PASS — full serial suite **154 passed, 0 failed, 3 ignored** under
  `scripts/run-phone-exit-isolated.sh` (private mount namespace, so the bench host's
  deny-all FIPS ACL is not inherited).
- PASS — `phone_exit_mesh_test`: real FIPS nodes over loopback UDP; a pinned buyer's
  nonce reaches a UDP endpoint and the reply returns over the encrypted mesh.
- PASS — host IPv4 TCP over encrypted FIPS through `PhoneExit`.

## Not measured — needs hardware or a spec decision

- Physical ARM device. Everything above ran on an x86_64 emulator.
- Screen-off, Doze, foreground-service termination by the system.
- Wi-Fi/cellular handover and uplink loss recovery.
- Thermal and energy measurement.
- Payment: the phone exit does not charge for access in this build.
- The exit's DNS resolver never starts on the bench router (`:53` held by dnsmasq).

## Harness caveats worth keeping

- Changing the pin disconnects the mesh, so pin, enable, connect and dial must precede
  measurement.
- The harness must run under the isolated runner; a direct run inherits the host ACL
  and fails in a way indistinguishable from a forwarding bug.
- `sudo -n unshare` strips the environment, so gate and peer values must be passed as
  arguments, not env vars.
- A modal dialog ("Keep the mesh alive in the background") silently swallows adb taps.
  The tests dismiss known dialogs by label before tapping.

No placeholder test is counted as coverage. A skipped test is not a pass, and a single
green run of an intermittent test is not a proof — the UDP result above was reported as
a pass on exactly that basis and has since been withdrawn.
