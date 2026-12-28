"""Physical-router contract for explicit config schema field capabilities.

Schema metadata must be readable through the canonical CLI schema surface and
must fail closed for consumers: every field declares a read tier and runtime
apply behavior, secrets are write-only, and spend/connectivity-risk writes are
explicitly confirmation-gated.
"""

import pytest

from lib.helpers import parse_json_or_fail

pytestmark = [pytest.mark.story("O4"), pytest.mark.api, pytest.mark.go_only, pytest.mark.smoke]


def _schema(router):
    raw = router.ssh("tollgate --json config schema", timeout=30)
    response = parse_json_or_fail(raw, "tollgate --json config schema")
    assert response.get("success") is True, response
    return response.get("data", {}).get("config", [])


def _walk(fields, prefix=""):
    for field in fields:
        path = field.get("json_key", "")
        if prefix:
            path = f"{prefix}.{path}"
        yield path, field
        yield from _walk(field.get("children", []) or [], path)


def test_schema_declares_explicit_field_capabilities(router):
    fields = dict(_walk(_schema(router)))
    assert fields, "config schema has no fields"
    for path, field in fields.items():
        assert field.get("read_tier") in {"public", "owner_only", "write_only"}, (path, field)
        assert field.get("runtime_apply") in {"live", "restart"}, (path, field)
        assert isinstance(field.get("confirmation_required"), bool), (path, field)
        assert isinstance(field.get("destructive"), bool), (path, field)
        if field.get("secret"):
            assert field.get("read_tier") == "write_only", (path, field)
        else:
            assert field.get("read_tier") != "write_only", (path, field)

    auto = fields.get("closing_mint_migration.auto_migrate")
    assert auto is not None and auto.get("confirmation_required") is True, auto
    assert auto.get("read_tier") == "public", auto
    assert fields.get("private_key", {}).get("read_tier") == "write_only"
    assert fields.get("private_key", {}).get("runtime_apply") == "live"
