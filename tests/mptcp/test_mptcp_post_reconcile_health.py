"""Physical-router contract for read-only owned-endpoint health checks.

This lane does not create, remove, or adopt endpoints. It reads kernel state and
requires any existing TollGate ownership state to describe live endpoint
identities. A full live-bond throughput/aggregation test remains separate.
"""

import os
import re

import pytest

pytestmark = [
    pytest.mark.regression,
    pytest.mark.skipif(
        not os.environ.get("TOLLGATE_SERIAL_PORT", "").strip(),
        reason="TOLLGATE_SERIAL_PORT not set (physical health-verification lane)",
    ),
]

_STATE = "/var/lib/tollgate/mptcp-bonding-owned-endpoints"


def _sh(console, command):
    return console.exec_command(command, timeout=30)


def _kernel_state(console):
    return (
        _sh(console, "ip route show; ip rule show"),
        _sh(console, "ip mptcp endpoint show 2>/dev/null || true"),
        _sh(console, f"cat {_STATE} 2>/dev/null || true"),
    )


def test_owned_endpoint_state_is_structurally_live_without_mutation(serial_console):
    before = _kernel_state(serial_console)
    ownership = before[2]
    if not ownership.strip():
        pytest.skip("no enabled TollGate bond ownership state on this bench")

    endpoints = before[1]
    for line in ownership.splitlines():
        fields = line.split()
        assert len(fields) == 3, f"malformed ownership record: {line!r}"
        endpoint_id, address, interface = fields
        assert re.search(
            rf"^{re.escape(address)}\s+id\s+{re.escape(endpoint_id)}\b.*\bdev\s+{re.escape(interface)}\b",
            endpoints,
            re.MULTILINE,
        ), f"owned endpoint is not live: {line!r}\n{endpoints}"

    assert _sh(serial_console, "ip route show default").strip(), "direct failover route is unavailable"
    assert _kernel_state(serial_console) == before


def test_missing_ownership_state_is_an_observation_not_a_mutation(serial_console):
    before = _kernel_state(serial_console)
    output = _sh(serial_console, f"test -r {_STATE}; echo state_readable=$?")
    assert "state_readable=" in output, output
    assert _kernel_state(serial_console) == before
