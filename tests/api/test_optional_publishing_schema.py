"""Physical-router contract for optional publishing defaults.

Publishing must be disabled by default with no endpoint configured and must
only expose coarse schema fields. The test is read-only.
"""

import pytest

from lib.helpers import parse_json_or_fail

pytestmark = [pytest.mark.story("O4"), pytest.mark.api, pytest.mark.go_only, pytest.mark.smoke]


def _fields(router):
    raw = router.ssh("tollgate --json config schema", timeout=30)
    response = parse_json_or_fail(raw, "tollgate --json config schema")
    assert response.get("success") is True, response
    return {f.get("json_key"): f for f in response.get("data", {}).get("config", [])}


def test_publishing_is_disabled_by_default_and_coarse_only(router):
    fields = _fields(router)
    pub = fields.get("publishing")
    assert pub is not None, sorted(fields)
    children = {c.get("json_key"): c for c in pub.get("children", [])}
    assert set(children) == {"enabled", "endpoint", "interval_seconds"}, children
    assert children["enabled"].get("default") is False, children["enabled"]
    assert children["endpoint"].get("default") == "", children["endpoint"]
    assert children["interval_seconds"].get("default") == 300, children["interval_seconds"]
    raw = router.ssh("tollgate --json config get", timeout=30)
    response = parse_json_or_fail(raw, "tollgate --json config get")
    cfg = response.get("data", {}).get("config", {})
    assert cfg.get("publishing", {}).get("enabled", False) is False, cfg.get("publishing")
