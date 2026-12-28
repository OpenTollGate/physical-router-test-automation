"""Physical-router contract for the fail-closed carrier activation gate.

The gate is a pure decision function: it does not bind a listener or mutate
FIPS/MPTCP/routing/firewall state. On a router without complete carrier
configuration and evidence, an mptcp_fips request must remain on failover.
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
        reason="TOLLGATE_SERIAL_PORT not set (physical carrier-gate lane)",
    ),
]


def _sh(console, command):
    return console.exec_command(command, timeout=30)


def _network_state(console):
    return (
        _sh(console, "ip route show; ip rule show"),
        _sh(console, "ip mptcp endpoint show 2>/dev/null || true"),
        _sh(console, "nft list ruleset 2>/dev/null || true"),
        _sh(console, "ss -uln 2>/dev/null || true"),
    )


def test_carrier_activation_gate_never_claims_feasibility_without_evidence(serial_console, router):
    before = _network_state(serial_console)
    raw = router.ssh("tollgate --json config transport-status", timeout=30)
    response = parse_json_or_fail(raw, "tollgate --json config transport-status")
    assert response.get("success") is True, response
    status = response.get("data", {})
    if status.get("desired_mode") == "mptcp_fips":
        assert status.get("feasible") is False, status
        assert status.get("effective_mode") == "failover", status
        assert status.get("reasons"), status
    assert _network_state(serial_console) == before
