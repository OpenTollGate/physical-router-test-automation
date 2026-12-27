"""Static deployed-contract checks for ownership-safe MPTCP teardown.

This lane intentionally does not create endpoints. It ensures a stock/default
router remains inert and that no legacy global endpoint flush is reachable from
the installed module script surface.
"""

import pytest

pytestmark = [pytest.mark.story("O4"), pytest.mark.api, pytest.mark.go_only, pytest.mark.smoke]


def test_stock_router_has_no_tollgate_owned_mptcp_state(router):
    out = router.ssh(
        "test ! -e /var/lib/tollgate/mptcp-bonding-owned-endpoints; echo rc=$?",
        timeout=30,
    )
    assert "rc=0" in out, out


def test_installed_module_never_uses_kernel_wide_endpoint_flush(router):
    out = router.ssh(
        "grep -R -n -- 'ip mptcp endpoint flush' /usr/lib/tollgate /usr/bin/tollgate "
        "/etc/init.d/tollgate 2>/dev/null || true",
        timeout=30,
    )
    assert not out.strip(), out
