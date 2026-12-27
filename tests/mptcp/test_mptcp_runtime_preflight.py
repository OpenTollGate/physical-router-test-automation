"""Physical-router evidence for read-only MPTCP activation preflight.

No bond is enabled and no endpoint, route, rule, UCI, firewall, or proxy state
is changed. The tests compare routing and MPTCP state before and after probes.
"""

import os
import re

import pytest

pytestmark = [
    pytest.mark.regression,
    pytest.mark.skipif(
        not os.environ.get("TOLLGATE_SERIAL_PORT", "").strip(),
        reason="TOLLGATE_SERIAL_PORT not set (physical preflight lane)",
    ),
]


def _sh(console, command):
    return console.exec_command(command, timeout=30)


def _state(console):
    return (
        _sh(console, "ip route show; ip rule show"),
        _sh(console, "ip mptcp endpoint show 2>/dev/null || true"),
    )


def test_mptcp_capability_probe_does_not_change_router_state(serial_console):
    enabled = _sh(serial_console, "cat /proc/sys/net/mptcp/enabled 2>/dev/null || true").strip()
    if enabled != "1":
        pytest.skip("MPTCP capability is absent; the module preflight must reject activation")
    before = _state(serial_console)
    probe = _sh(serial_console, "ip mptcp limits >/dev/null 2>&1; echo rc=$?")
    assert "rc=0" in probe, probe
    assert _state(serial_console) == before


def test_direct_failover_probe_is_read_only(serial_console):
    before = _state(serial_console)
    routes = _sh(serial_console, "ip route show default")
    assert routes.strip(), "direct failover recovery route is unavailable"
    match = re.search(r"\bdev\s+(\S+)", routes)
    assert match, routes
    iface = match.group(1)
    addresses = _sh(serial_console, f"ip -o addr show dev {iface} scope global")
    assert re.search(r"\binet6?\s+", addresses), addresses
    assert _state(serial_console) == before


def test_missing_uplink_probe_fails_without_mutation(serial_console):
    before = _state(serial_console)
    probe = _sh(
        serial_console,
        "ip link show dev tollgate-preflight-missing >/dev/null 2>&1; echo rc=$?",
    )
    assert "rc=0" not in probe, probe
    assert _state(serial_console) == before
