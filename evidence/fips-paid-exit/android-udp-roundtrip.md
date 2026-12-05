# Actual Android APK UDP forwarding — PASS

APK SHA256 `2fc8f440a9eecd5c1f38500f9388f365d9a6db415688c8d2aa5035aa5944f769`;
source b22da23, Android 14 x86_64 emulator-5554. Buyer harness d820852 in
felixfelix-bot/fips-phone-exit PR #2, shim/examples/android_exit_buyer.rs.

Built with cargo build --manifest-path shim/Cargo.toml --example android_exit_buyer.
Run executable under scripts/run-phone-exit-isolated.sh with phone IPv6 argument.
Harness binds loopback UDP 19276, prints fresh public identity, runs a real FIPS
node with app-owned TUN, and sends IPv4-in-IPv6 datagrams for up to 240 seconds.
A real UDP echo listener binds host 127.0.0.1:19277. Inner destination is emulator
host alias 10.0.2.2:19277 (not directly reachable as the host loopback endpoint
by this buyer). No debug inject API, host PhoneExit, or synthetic peer replies.

Using Android Settings: save harness npub, enable exit, reconnect VPN. Use private
control socket connect command with that npub, udp, address 10.0.2.2:19276.

Observed buyer output:
```
BUYER_NPUB=npub1az5hf4j3473ztugpuykapxnchqew9vl5rnsxsclvlnmhca6u9gkqgfe2p4
READY port=19276 destination=10.0.2.2:19277
PASS authenticated Android UDP roundtrip
```
Independent endpoint output:
```
ENDPOINT_NONCE android-exit-npub1az5hf4j3473ztugpuykapxnchqew9vl5rnsxsclvlnmhca6u9gkqgfe2p4
```
Buyer checks exact nonce in the reply from phone's mesh address. On this APK,
phone-exit forwarding cannot connect its outbound socket unless the JNI protection
callback returns true. This is behavioural protection-success evidence through
that enforced path, not separate per-flow Android instrumentation.

Cleanup: disabled exit in Settings (persisted false); Android reports no demo
service. Saved test public pin remains. Bounded buyer and echo listener completed.
The earlier standalone peer daemon is separate from this harness.

Not yet covered: Android TCP roundtrip, wrong-peer/disable controls through APK,
full unattended orchestration in PRTA, physical ARM phone, lifecycle and battery.
