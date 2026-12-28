"""Capability-gated physical acceptance harness for MPTCP live sessions and rollback preconditions.

This lane only runs when an operator explicitly arms:
  TOLLGATE_SERIAL_PORT + TOLLGATE_MPTCP_ACCEPTANCE=1
on a provisioned bench router with an active TollGate-owned bond/session.
It is read-only: it verifies live MPTCP session evidence and the identities
required for a safe direct-failover rollback without mutating router state.
"""

import os

import pytest

pytestmark = [
    pytest.mark.regression,
    pytest.mark.skipif(
        not os.environ.get("TOLLGATE_SERIAL_PORT", "").strip()
        or os.environ.get("TOLLGATE_MPTCP_ACCEPTANCE") != "1",
        reason="set TOLLGATE_SERIAL_PORT and TOLLGATE_MPTCP_ACCEPTANCE=1 on a provisioned bench",
    ),
]

_EP = "/var/lib/tollgate/mptcp-bonding-owned-endpoints"
_RT = "/var/lib/tollgate/mptcp-bonding-owned-routing"


def _sh(console, command):
    return console.exec_command(command, timeout=30)


def _state(console):
    return (
        _sh(console, "ip route show; ip rule show; ip route show table all"),
        _sh(console, "ip mptcp endpoint show 2>/dev/null || true"),
        _sh(console, f"cat {_EP} 2>/dev/null || true"),
        _sh(console, f"cat {_RT} 2>/dev/null || true"),
    )


def test_live_mptcp_session_has_kernel_token_evidence(serial_console):
    enabled = _sh(serial_console, "cat /proc/sys/net/mptcp/enabled 2>/dev/null || true").strip()
    if enabled != "1":
        pytest.skip("kernel MPTCP capability is absent on this bench")
    owned = _sh(serial_console, f"cat {_EP} 2>/dev/null || true").strip()
    if not owned:
        pytest.skip("bench router has no active TollGate-owned MPTCP bond")
    ss = _sh(serial_console, "ss -Mti 2>/dev/null || true")
    assert "tcp-ulp-mptcp" in ss.lower(), (
        "acceptance requires live MPTCP session evidence; generate traffic over an active bond "
        "and ensure ss -Mti reports tcp-ulp-mptcp/token: " + ss[:1000]
    )
    assert "token" in ss.lower() or "tok" in ss.lower(), ss[:1000]


def test_owned_rollback_preconditions_are_live_and_direct_route_exists(serial_console):
    before = _state(serial_console)
    assert _sh(serial_console, "ip route show default").strip(), "direct failover route missing"

    endpoints_raw = _sh(serial_console, "ip mptcp endpoint show 2>/dev/null || true")
    for line in before[2].splitlines():
        fields = line.split()
        if len(fields) != 3:
            continue
        endpoint_id, address, interface = fields
        assert f"{address} id {endpoint_id}" in endpoints_raw and f"dev {interface}" in endpoints_raw, (
            f"owned endpoint is not live for safe rollback: {line!r}\n{endpoints_raw}"
        )
    rules_raw = _sh(serial_console, "ip rule show")
    for line in before[3].splitlines():
        fields = line.split("|")
        if len(fields) >= 3 and fields[0] == "rule":
            mark, table = fields[1], fields[2]
            assert any(f"fwmark {mark}" in rule and f"lookup {table}" in rule for rule in rules_raw.splitlines()), (
                f"owned rule is not live for safe rollback: {line!r}\n{rules_raw}"
            )
    assert _state(serial_console) == before
