"""Live check for the durable /balance/ portal route.

The portal ships build/balance/index.html so a guest who closed the tab can
retype or bookmark /balance/ on the portal origin. Before the portal change,
only /balance.html existed and /balance/ returned 404. The trailing-slash-less
form is served by uhttpd's own directory redirect (302).
"""

import pytest

pytestmark = [pytest.mark.story("G6"), pytest.mark.api, pytest.mark.extended]


def _portal_code(router, path):
    out = router.ssh(
        f"curl -s -o /dev/null -w '%{{http_code}}' http://127.0.0.1:2051{path}",
        timeout=20,
    )
    return out.strip().splitlines()[-1].strip()


def test_portal_serves_durable_balance_route_and_keeps_legacy_path(router):
    assert _portal_code(router, "/balance/") == "200"
    assert _portal_code(router, "/balance") in ("301", "302"), "uhttpd should redirect /balance to /balance/"
    assert _portal_code(router, "/balance.html") == "200"
