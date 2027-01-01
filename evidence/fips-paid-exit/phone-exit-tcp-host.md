# TCP over encrypted mesh — host integration

Source: felixfelix-bot/fips-phone-exit draft PR #2, `dca1df6`.
Test: `phone_exit_tcp_test::tcp_nonce_roundtrip_over_authenticated_mesh`.

A test-only smoltcp IPv4 TCP client connects through two real FIPS nodes,
PhoneExit, and a real loopback TCP echo endpoint. Both destination and buyer
must receive the exact nonce derived from a fresh ephemeral buyer identity.
The host socket-protection callback must run. Production forwarding is unchanged;
`proto-ipv4` is enabled only on the dev dependency.

Executed with the PRTA private-ACL runner:

```sh
bash scripts/run-phone-exit-isolated.sh "$TEST_BINARY" phone_exit_tcp_test
bash scripts/run-phone-exit-isolated.sh "$TEST_BINARY" --test-threads=1
```

Results:
- TCP test: 1 passed, 1.39 seconds.
- Negative control: temporarily replaced endpoint echo with equal-length zero
  bytes. Rebuilt test FAILED at buyer payload equality, exit 101 (1.52 seconds).
  Restored actual echo and rebuilt before final verification.
- Final serial host suite: 151 passed, 0 failed, 3 ignored (41.87 seconds).

This proves a TCP handshake and bidirectional application payload through the
host implementation over encrypted mesh. It does not prove execution through
Android APK/JNI, successful Android VpnService.protect, physical-device behaviour,
TCP lifecycle/revocation edge cases, payment, or sustained throughput.
