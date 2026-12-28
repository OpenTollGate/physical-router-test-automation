"""Physical-router contract for optional local proxy ownership and rollback safety.

The proxy is enabled only for explicit proxy-terminated transport config. On a
stock/default router, status queries must not create owned proxy state, kill or
start processes, or change routes/rules.
"""

import os

import pytest

from lib.helpers import parse_json_or_fail

pytestmark = [
    pytest.mark.regression,
    pytest.mark.skipif(
        not os.environ.get("TOLLGATE_SERIAL_PORT", "").strip(),
        reason="TOLLGATE_SERIAL_PORT not set (physical proxy-ownership lane)",
    ),
]

_STATE_DIR = "/var/lib/tollgate"


def _sh(console, command):
    return console.exec_command(command, timeout=30)


def _state(console):
    return (
        _sh(console, "ip route show; ip rule show"),
        _sh(console, "ip mptcp endpoint show 2>/dev/null || true"),
        _sh(console, "ps w 2>/dev/null | grep -E 'ss-local|owned-proxy' | grep -v grep || true"),
        _sh(console, f"ls {_STATE_DIR}/mptcp-bonding-owned-proxy.* 2>/dev/null || true"),
    )


def test_optional_proxy_state_is_not_created_by_status(serial_console, router):
    before = _state(serial_console)
    raw = router.ssh("tollgate --json config transport-status", timeout=30)
    response = parse_json_or_fail(raw, "tollgate --json config transport-status")
    assert response.get("success") is True, response
    assert _state(serial_console) == before
