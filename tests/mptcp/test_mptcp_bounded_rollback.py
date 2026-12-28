"""Physical-router contract for MPTCP direct-failover rollback safety.

The rollback renderer is opt-in and removes only TollGate-owned endpoint/route/
rule state. This lane verifies a stock router keeps its direct default route
and does not gain or lose owned state merely by reading transport status.
"""

import os

import pytest

from lib.helpers import parse_json_or_fail

pytestmark = [
    pytest.mark.regression,
    pytest.mark.skipif(
        not os.environ.get("TOLLGATE_SERIAL_PORT", "").strip(),
        reason="TOLLGATE_SERIAL_PORT not set (physical MPTCP rollback lane)",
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


def test_direct_route_and_owned_state_remain_unchanged_by_status(serial_console, router):
    before = _state(serial_console)
    assert _sh(serial_console, "ip route show default").strip(), "direct default route missing"
    raw = router.ssh("tollgate --json config transport-status", timeout=30)
    response = parse_json_or_fail(raw, "tollgate --json config transport-status")
    assert response.get("success") is True, response
    assert _state(serial_console) == before
