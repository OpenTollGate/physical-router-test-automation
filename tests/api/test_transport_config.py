"""Physical-router contract for transport configuration intent.

The transport foundation is schema-only: it must be observable through the
same CLI/CVM schema boundary as every other setting, while a stock router
remains on ordinary failover with no FIPS, mesh, or carrier activation.
"""

import pytest

from lib.helpers import parse_json_or_fail

pytestmark = [pytest.mark.story("O4"), pytest.mark.api, pytest.mark.go_only, pytest.mark.smoke]


def _config(router):
    return parse_json_or_fail(router.ssh("cat /etc/tollgate/config.json"), "config.json")


def test_transport_defaults_remain_failover_and_inert(router):
    cfg = _config(router)
    assert cfg.get("transport_mode", "failover") == "failover", cfg
    assert cfg.get("fips_underlay", "direct") == "direct", cfg
    assert cfg.get("fips_scope", "disabled") == "disabled", cfg
    assert cfg.get("mesh_underlay", "none") == "none", cfg


def test_transport_schema_is_cli_visible_and_uses_safe_defaults(router):
    """All intent fields arrive via the canonical CLI schema contract."""
    raw = router.ssh("tollgate --json config schema", timeout=30)
    response = parse_json_or_fail(raw, "tollgate --json config schema")
    assert response.get("success") is True, response
    schema = response.get("data", {})
    fields = {field.get("json_key"): field for field in schema.get("config", [])}
    expected = {
        "transport_mode": ("failover", {"failover", "mptcp", "fips", "mptcp_fips"}),
        "fips_underlay": ("direct", {"direct", "udp_over_bond"}),
        "fips_scope": ("disabled", {"disabled", "overlay"}),
        "mesh_underlay": ("none", {"none", "80211s"}),
    }
    for key, (default, values) in expected.items():
        assert key in fields, f"config schema omits {key}: {sorted(fields)}"
        assert fields[key].get("default") == default, fields[key]
        assert set(fields[key].get("enum", [])) == values, fields[key]
        assert fields[key].get("editable") is True, fields[key]


def test_transport_status_is_queryable_and_never_claims_an_unavailable_layer(router):
    raw = router.ssh("tollgate --json config transport-status", timeout=30)
    response = parse_json_or_fail(raw, "tollgate --json config transport-status")
    assert response.get("success") is True, response
    status = response.get("data", {})
    assert status.get("desired_mode") in {"failover", "mptcp", "fips", "mptcp_fips"}, status
    assert status.get("effective_mode") in {"failover", "mptcp", "fips", "mptcp_fips"}, status
    # PR 1 deliberately ships no probe or applier. Any non-default desired mode
    # must therefore fail closed until a later capability/runtime PR supplies
    # evidence; default failover is feasible on its own.
    if status["desired_mode"] != "failover":
        assert status["effective_mode"] == "failover", status
        assert status["feasible"] is False, status
        assert status.get("reasons"), status
