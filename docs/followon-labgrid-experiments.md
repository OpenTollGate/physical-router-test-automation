# Follow-on labgrid experiments — 2026-12-25/26

Software-emulated netns + `tc netem` runs of
`scripts/followon_labgrid_matrix.py` inside a privileged Debian container
(`iproute2`, `iperf3`, `iputils-ping`). These validate the topology harness and
the shared-bottleneck control case; they are **not** a physical multi-radio
mesh or a FIPS-over-MPTCP end-to-end run.

## Line3 (3 nodes, shared path/control)

Topology: `a-b` 80mbit/10ms, `b-c` 20mbit/25ms/1% loss. Routed `a -> c` via `b`.

| Run | Result |
|---|---|
| ping `a -> c` | 5/5 received, rtt avg **70.252 ms** |
| one iperf3 flow | **11.67 Mbit/s** |
| two parallel flows on the same path | **9.34 Mbit/s** sum |

Shared-bottleneck control: adding a second flow on the same path does **not**
increase aggregate throughput (expected no gain; the bottleneck is shared).

## Diamond4 (disjoint paths)

Topology: `a-b` + `b-d` and `a-c` + `c-d` (plus cross-link `b-c`). Two iperf3
servers on `d` use distinct destination addresses so the two simultaneous flows
take the two disjoint paths.

| Run | Result |
|---|---|
| one path baseline | **31.27 Mbit/s** |
| two disjoint paths simultaneously | **27.27 + 24.49 = 51.76 Mbit/s** sum |

Disjoint paths add aggregate throughput (~1.66× baseline in this run), unlike
the shared-bottleneck control. This supports the policy boundary: UDP-over-bond
requires genuinely disjoint paths; shared bottleneck must be refused.

## Harness fixes found by running it

- `tc qdisc replace` must run via `ip netns exec <ns>` (the original generator
  ran it in the container namespace and failed on `v0a`).
- Enable forwarding by writing `/proc/sys/net/ipv4/ip_forward` inside each
  namespace instead of requiring the `sysctl` binary, so minimal containers work.

## Physical/router lanes (same date)

- Clean follow-on APK built from Go #1335 head `7f4c7fdd`, sha256
  `24c97a3e973e64a97dc479e7906ecd2ebf64489d26b5b19f746ee4cc2237e77b`.
- PRTA follow-on router lane on GL-MT3000: **6 passed, 1 skipped**. Hidden-SSID
  on-air vendor-IE check skipped because router-side scan did not hear its own
  AP BSS; router monitor interface could not be tuned (`Resource busy`) and T14
  unprivileged `nmcli` does not expose raw IEs. An independent scanner is still
  required for the air assertion. Router rolled back to pinned `f1a68d17`.
