"""Live check for the guest portal's untrusted-network safety notice."""

import json

import pytest

pytestmark = [pytest.mark.story("G3"), pytest.mark.api, pytest.mark.extended]


def test_guest_portal_serves_untrusted_network_notice(router):
    raw = router.ssh("wget -qO- http://127.0.0.1:2051/locales/en.json", timeout=20)
    catalogue = json.loads(raw)
    notice = catalogue.get("untrusted_network_notice")
    assert isinstance(notice, str) and notice.strip(), (
        "guest portal en locale has no untrusted_network_notice"
    )
    assert "stranger" in notice.lower() and "vpn" in notice.lower(), notice
