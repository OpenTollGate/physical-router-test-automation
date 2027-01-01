# Actual Android APK TCP forwarding — PASS

APK SHA256 `2fc8f440a9eecd5c1f38500f9388f365d9a6db415688c8d2aa5035aa5944f769`
(source b22da23), Android 14 x86_64 emulator-5554. Buyer harness a354641 in
felixfelix-bot/fips-phone-exit PR #2: shim/examples/android_exit_tcp_buyer.rs.

A test-only smoltcp IPv4 TCP client completes a real handshake through the Android
PhoneExit to a real host TCP listener on 127.0.0.1:19279. Inner destination is the
emulator host alias 10.0.2.2:19279. No debug inject, no synthetic peer replies.

Buyer output:
```
BUYER_NPUB=npub1efahlsw63ldkfdhkpm6kxtl2n9fj4lmwz09y7d5hwk5g9cqm6xpqd9p0hv
READY port=19278 destination=10.0.2.2:19279 source_port=40125
PASS authenticated Android TCP roundtrip
```
Independent listener output:
```
TCP_ECHO_LISTENING 127.0.0.1:19279
TCP_CONNECTION_FROM ('127.0.0.1', 46002)
ENDPOINT_NONCE android-tcp-npub1efahlsw63ldkfdhkpm6kxtl2n9fj4lmwz09y7d5hwk5g9cqm6xpqd9p0hv
```
Buyer asserts the exact nonce returned; listener proves a real TCP connection
arrived and received the payload. Because this APK refuses outbound forwarding
when the protection callback does not return true, the success is behavioural
evidence that protection succeeded on this flow.

An Android "System UI isn't responding" modal was dismissed with Wait (not Close
app) mid-run; the pinned-npub readback was verified before enabling.

Cleanup: exit disabled (persisted false), VPN disconnected; Android reports no demo
service. Saved test public pin remains. Test public identity only.

Not covered: wrong-peer and disable-with-live-flow controls through the APK,
unattended orchestration inside PRTA, physical ARM phone, screen-off/Doze,
Wi-Fi/cellular handover, thermal/energy, sustained throughput.
