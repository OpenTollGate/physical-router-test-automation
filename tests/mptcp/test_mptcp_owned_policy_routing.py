"""Physical-router contract for MPTCP-owned policy routing state.

The routing renderer is opt-in for explicitly configured tunnels and owns only
records in /var/lib/tollgate/mptcp-bonding-owned-routing. On a router without
tunnels/config, status checks and route inspection must not mutate routes or
rules, and no ownership file should appear as a side effect of status.
"""

import os

import pytest

from lib.helpers import parse_json_or_fail

pytestmark = [
    pytest.mark.regression,
    pytest.mark.skipif(
        not os.environ.get("TOLLGATE_SERIAL_PORT", "").strip(),
        reason="TOLLGATE_SERIAL_PORT not set (physical MPTCP routing lane)",
    ),
]

_STATE = "/var/lib/tollgate/mptcp-bonding-owned-routing"


def _sh(console, command):
    return console.exec_command(command, timeout=30)


def _state(console):
    return (
        _sh(console, "ip route show; ip route show table all; ip rule show"),
        _sh(console, "ip mptcp endpoint show 2>/dev/null || true"),
        _sh(console, f"cat {_STATE} 2>/dev/null || true"),
    )


def test_owned_routing_state_is_not_created_or_mutated_by_status(serial_console, router):
    before = _state(serial_console)
    raw = router.ssh("tollgate --json config transport-status", timeout=30)
    response = parse_json_or_fail(raw, "tollgate --json config transport-status")
    assert response.get("success") is True, response
    after = _state(serial_console)
    assert after == before
    if not before[2].strip():
        assert not after[2].strip(), "unexpected routing ownership state appeared"
