"""Physical-router evidence for the read-only FIPS direct-underlay probe.

The probe observes procd, fips0, and a direct default route. It never starts
FIPS, changes its peers/identity/routes, or changes MPTCP, firewall, UCI, or
routing state.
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
        reason="TOLLGATE_SERIAL_PORT not set (physical FIPS status lane)",
    ),
]


def _sh(console, command):
    return console.exec_command(command, timeout=30)


def _state(console):
    return (
        _sh(console, "ip route show; ip rule show"),
        _sh(console, "ip mptcp endpoint show 2>/dev/null || true"),
        _sh(console, "ubus call service list '{\"name\":\"fips\"}' 2>/dev/null || true"),
    )


def test_fips_direct_status_probe_is_read_only(serial_console, router):
    before = _state(serial_console)
    raw = router.ssh("tollgate --json config transport-status", timeout=30)
    response = parse_json_or_fail(raw, "tollgate --json config transport-status")
    assert response.get("success") is True, response
    status = response.get("data", {})
    assert isinstance(status.get("feasible"), bool), status
    assert _state(serial_console) == before


def test_default_failover_never_claims_fips_activation(router):
    raw = router.ssh("tollgate --json config transport-status", timeout=30)
    response = parse_json_or_fail(raw, "tollgate --json config transport-status")
    status = response.get("data", {})
    if status.get("desired_mode") == "failover":
        assert status.get("effective_mode") == "failover", status
        assert status.get("feasible") is True, status
