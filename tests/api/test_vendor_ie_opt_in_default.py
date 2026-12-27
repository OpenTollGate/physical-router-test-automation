"""Vendor-IE discovery is an explicitly enabled scanner, not a default beacon path.

The tests only read the canonical config and schema. They do not alter hostapd,
wireless UCI configuration, private APs, or router connectivity.
"""

import pytest

from lib.helpers import parse_json_or_fail

pytestmark = [pytest.mark.story("O6"), pytest.mark.api, pytest.mark.go_only, pytest.mark.smoke]


def _response(router, command):
    return parse_json_or_fail(router.ssh(command, timeout=30), command)


def test_vendor_ie_discovery_is_disabled_in_stock_config(router):
    response = _response(router, "tollgate --json config get")
    assert response.get("success") is True, response
    wifi = response.get("data", {}).get("config", {}).get("upstream_wifi", {})
    assert wifi.get("vendor_ie_discovery", False) is False, wifi


def test_vendor_ie_schema_declares_opt_in_default(router):
    response = _response(router, "tollgate --json config schema")
    assert response.get("success") is True, response
    fields = response.get("data", {}).get("config", [])
    wifi = next((field for field in fields if field.get("json_key") == "upstream_wifi"), {})
    children = {field.get("json_key"): field for field in wifi.get("children", [])}
    discovery = children.get("vendor_ie_discovery", {})
    assert discovery.get("default") is False, discovery
    assert discovery.get("editable") is True, discovery
