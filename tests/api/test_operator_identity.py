"""Operator identity copy on a deployed TollGate router.

The same shared-pseudonym message must reach every operator-facing surface:

* the module's ``private_ssid_operator`` schema description (admin board field
  help), and that field must remain editable so the operator token can be
  changed from the admin Settings page;
* the guest portal's localisation catalogues (footer first-contact line);
* the shipped admin and guest bundles.

These assertions run on the real router, so a module package that pin an old
portal bundle or reverts the schema copy fails here.
"""

from __future__ import annotations

import json

import pytest

pytestmark = [pytest.mark.story("O8"), pytest.mark.api, pytest.mark.extended]

CANONICAL_PARTS = (
    "All TollGate operators share c08r4d0r",
    "shared pseudonym",
    "cobrador",
    "Spanish and Portuguese",
    "fee collector",
    "Empty keeps the stored token",
)

GUEST_PARTS = (
    "Run by a c08r4d0r",
    "shared pseudonym for TollGate operators",
    "cobrador",
    "Spanish and Portuguese",
    "fee collector",
)


def _config_schema(router) -> dict:
    raw = router.ssh("ubus call tollgate config_schema", timeout=30)
    return json.loads(raw)


def _schema_field(router, json_key: str) -> dict:
    schema = _config_schema(router)
    fields = (schema.get("data") or {}).get("config") or []
    for field in fields:
        if field.get("json_key") == json_key:
            return field
    pytest.fail(f"config_schema has no {json_key!r} field: {raw_keys(fields)}")


def raw_keys(fields):
    return sorted(str(f.get("json_key")) for f in fields)


def test_private_ssid_operator_schema_explains_shared_pseudonym(router):
    field = _schema_field(router, "private_ssid_operator")
    description = str(field.get("description") or "")
    for part in CANONICAL_PARTS:
        assert part in description, f"schema description missing {part!r}: {description}"
    assert field.get("editable") is True, "operator token must stay editable from the admin page"
    assert field.get("max_length") == 32, f"unexpected max_length: {field.get('max_length')}"


def test_guest_portal_catalogue_has_shared_pseudonym_line(router):
    raw = router.ssh("wget -qO- http://127.0.0.1:2051/locales/en.json", timeout=30)
    catalogue = json.loads(raw)
    line = str(catalogue.get("operator_identity") or "")
    for part in GUEST_PARTS:
        assert part in line, f"guest portal operator_identity missing {part!r}: {line}"


def test_shipped_bundles_carry_the_same_message(router):
    # The built JS bundles are what the browser actually executes. Check the
    # deployed webroots for the English source strings the catalogues key on.
    portal_hits = router.ssh(
        "grep -R -l 'Run by a c08r4d0r' /www/tollgate-portal/assets /www/tollgate-portal/locales 2>/dev/null | head -5",
        timeout=30,
    ).strip()
    assert portal_hits, "guest portal bundle/locales do not contain the operator_identity line"

    admin_hits = router.ssh(
        "grep -R -l 'All TollGate operators share c08r4d0r' /www/tollgate/assets 2>/dev/null | head -5",
        timeout=30,
    ).strip()
    assert admin_hits, "admin bundle does not contain the shared-pseudonym field help"

    admin_welcome = router.ssh(
        "grep -R -l 'Every TollGate operator is a c08r4d0r' /www/tollgate/assets 2>/dev/null | head -5",
        timeout=30,
    ).strip()
    assert admin_welcome, "admin bundle does not contain the c08r4d0r role statement"
