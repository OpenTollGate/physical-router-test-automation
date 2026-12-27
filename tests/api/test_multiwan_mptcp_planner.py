"""Physical-router contract for the opt-in MultiWAN/MPTCP planner schema.

PR 2 does not apply routes, rules, endpoints, or proxies. These checks ensure a
stock router exposes the planner inputs without enabling a bond or leaking the
write-only bonding credential in its read configuration.
"""

import pytest

from lib.helpers import parse_json_or_fail

pytestmark = [pytest.mark.story("O4"), pytest.mark.api, pytest.mark.go_only, pytest.mark.smoke]


def _response(router, command):
    return parse_json_or_fail(router.ssh(command, timeout=30), command)


def test_mptcp_bonding_is_inert_by_default(router):
    response = _response(router, "tollgate --json config get")
    assert response.get("success") is True, response
    bond = response.get("data", {}).get("config", {}).get("mptcp_bonding", {})
    assert bond.get("enabled", False) is False, bond
    assert bond.get("transport", "advertised-address") == "advertised-address", bond
    # A config reader may learn whether a secret is set, never its value.
    assert bond.get("password", "") == "", bond


def test_mptcp_planner_inputs_are_present_in_canonical_schema(router):
    response = _response(router, "tollgate --json config schema")
    assert response.get("success") is True, response
    fields = {field.get("json_key"): field for field in response.get("data", {}).get("config", [])}
    bond = fields.get("mptcp_bonding")
    assert bond, fields
    children = {field.get("json_key"): field for field in bond.get("children", [])}
    assert children["enabled"].get("default") is False
    assert children["password"].get("secret") is True
    assert children["transport"].get("default") == "advertised-address"
    assert set(children["transport"].get("enum", [])) == {"advertised-address", "proxy-terminated"}
    # multi_wan remains an optional intent object. Merely deploying its schema
    # must not imply that mwan3 or any MPTCP runtime applier has run.
    assert fields.get("multi_wan", {}).get("type") == "object"
