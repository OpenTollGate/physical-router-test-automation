"""Physical-router contract for carrier sequence-state accounting.

Sequence tracking is a pure, bounded in-memory primitive. It does not open a
listener, install firewall state, or alter FIPS/MPTCP/routing state. This lane
verifies the router remains unchanged while the status surface reports the
carrier as non-active unless complete evidence exists.
"""

import os

import pytest

from lib.helpers import parse_json_or_fail

pytestmark = [
    pytest.mark.story("O4"),
    pytest.mark.api,
    pytest.mark.go_only,
    pytest.mark.skipif(
        not os.environ.get("TOLLGATE_SERIAL_PORT", "").strip(),
        reason="TOLLGATE_SERIAL_PORT not set (physical carrier-sequence lane)",
    ),
]


def _sh(console, command):
    return console.exec_command(command, timeout=30)


def _state(console):
    return (
        _sh(console, "ip route show; ip rule show"),
        _sh(console, "ip mptcp endpoint show 2>/dev/null || true"),
        _sh(console, "nft list ruleset 2>/dev/null || true"),
        _sh(console, "ss -uln 2>/dev/null || true"),
    )


def test_sequence_tracking_remains_dormant_on_router(serial_console, router):
    before = _state(serial_console)
    raw = router.ssh("tollgate --json config transport-status", timeout=30)
    response = parse_json_or_fail(raw, "tollgate --json config transport-status")
    assert response.get("success") is True, response
    status = response.get("data", {})
    if status.get("desired_mode") == "mptcp_fips":
        assert status.get("effective_mode") == "failover", status
        assert status.get("feasible") is False, status
    assert _state(serial_console) == before
