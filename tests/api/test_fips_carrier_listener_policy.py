"""Physical-router contract for the dormant carrier listener/firewall policy.

The policy renderer is dry-run only. Until activation is feasible and an
operator separately applies it, a stock router must not contain a TollGate
FIPS carrier firewall admission and must not change network state when status
is queried.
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
        reason="TOLLGATE_SERIAL_PORT not set (physical carrier-policy lane)",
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


def test_carrier_policy_is_not_applied_without_feasible_activation(serial_console, router):
    before = _state(serial_console)
    raw = router.ssh("tollgate --json config transport-status", timeout=30)
    response = parse_json_or_fail(raw, "tollgate --json config transport-status")
    assert response.get("success") is True, response
    status = response.get("data", {})
    if status.get("desired_mode") != "mptcp_fips" or status.get("feasible") is False:
        assert "tollgate-fips-carrier" not in before[2], before[2]
    assert _state(serial_console) == before
