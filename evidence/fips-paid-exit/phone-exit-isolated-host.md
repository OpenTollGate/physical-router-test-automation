# Isolated phone-exit host suite

Source checkout: felixfelix-bot/fips-phone-exit PR #2,
`6fa0bc04e291b0d7eecfecbc500a48b776caf9f2`, clean worktree.
Test binary SHA-256:
`9c63edb92136834be1b28b9cf4b34ae00a4e0fd23f24798013af816269cf1b5d`.

## Reproduction

Without isolation, the exact Rust test
`exit::tests::fips_carries_ipv4_in_ipv6_between_nodes` failed after 30.50s:
`IPv4-in-IPv6 packet did not arrive intact at node B`.
The host's `/etc/fips/peers.deny` contains ALL; generated test identities
inherit this host policy through the pinned FIPS library's default ACL paths.

## Verified isolation

Run a prebuilt test executable with:

```sh
bash scripts/run-phone-exit-isolated.sh "$TEST_BINARY" \
  --exact exit::tests::fips_carries_ipv4_in_ipv6_between_nodes --nocapture
bash scripts/run-phone-exit-isolated.sh "$TEST_BINARY" --test-threads=1
```

The runner mounts an empty temporary configuration directory over `/etc/fips`
inside a **private mount namespace**, then drops to the invoking user. It does
not change the host ACL or disable authentication. Network namespace is shared;
only use tests with loopback endpoints, ephemeral identities and private ports.
It requires noninteractive sudo, unshare, mount and runuser on Linux.

Results from the actual runner:
- Exact encrypted two-node packet test: **1 passed**, 0.84s.
- Full serial host executable: **147 passed, 0 failed, 3 ignored**, 15.91s.
- Script syntax: `bash -n` passed.

These are host-side results. The ignored tests stay ignored and are not PASS.
The two-node test carries an encapsulated packet between real FIPS nodes; the
phone-exit forwarding tests separately use loopback sockets. This is **not**
an integrated encrypted buyer-to-Android-forwarder acceptance run, nor evidence
of Android VpnService.protect success, lifecycle, battery or paid service.
