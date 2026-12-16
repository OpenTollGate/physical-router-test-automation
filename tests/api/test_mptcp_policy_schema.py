"""Live config-schema contract for the MPTCP bond policy.

The bond loader accepts ``guest_only`` and ``all``. The admin/CLI schema must
advertise those same two values; advertising ``always`` lets the UI submit a
value the daemon then rejects, while hiding ``all`` makes the accepted value
unreachable through config_set. A/B: the pre-fix schema advertises
``['guest_only', 'always']``; the fix advertises ``['guest_only', 'all']``.
"""

import json

import pytest

pytestmark = [pytest.mark.story("O6"), pytest.mark.api, pytest.mark.extended]


def _walk(fields):
    for field in fields:
        yield field
        yield from _walk(field.get("children") or [])


def _bond_policy_field(router):
    raw = router.ssh("ubus call tollgate config_schema", timeout=30)
    data = json.loads(raw)
    config = (data.get("data") or {}).get("config") or []
    bond = next((f for f in config if f.get("json_key") == "mptcp_bonding"), None)
    assert bond is not None, f"config_schema has no mptcp_bonding section: {raw[:300]}"
    policy = next(
        (f for f in _walk(bond.get("children") or []) if f.get("json_key") == "policy"),
        None,
    )
    assert policy is not None, "mptcp_bonding has no policy schema child"
    return policy


def test_mptcp_bonding_policy_schema_lists_exactly_the_loader_values(router):
    policy = _bond_policy_field(router)
    assert policy.get("type") == "string"
    assert set(policy.get("enum") or []) == {"guest_only", "all"}, (
        "mptcp_bonding.policy schema enum must match the bond loader "
        f"(guest_only|all), got {policy.get('enum')!r}"
    )
    assert "always" not in (policy.get("enum") or []), (
        "the schema still advertises the rejected legacy value 'always'"
    )
