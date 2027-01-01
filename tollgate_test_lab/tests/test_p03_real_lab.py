"""Real pinned GNU Taler lab acceptance test (runs only inside Docker)."""

from __future__ import annotations

import pytest

from tollgate_test_lab import local_pytest as runner
from tollgate_test_lab.p03 import lab

pytestmark = pytest.mark.isoc_real


def test_real_pinned_taler_lab_stack_tls_funding_isolation_and_cleanup():
    stack = lab.TalerLab(probe_targets=[])
    try:
        report = stack.run_acceptance()
    except Exception:
        if stack.failure_text:
            print(stack.failure_text)
        raise
    assert report["schema_version"] == 1
    assert report["kind"] == runner.REAL_VERIFICATION_KIND
    assert report["status"] == "complete"
    assert report["test_currency_only"] is True
    components = report["components"]
    for name in runner.REAL_REQUIRED_COMPONENTS:
        assert components[name]["ok"] is True, name
    assert components["funding"]["currency"] == "TESTKUDOS"
    assert components["wallet"]["balance_available"] == "TESTKUDOS:3"
    assert components["exchange"]["keys"]["denomination_count"] > 0
    assert components["tls"]["distinct_sni_leaf_certificates"] is True
    assert components["isolation"]["flags"]["probes_while_services_running"] is True
    assert all(components["cleanup"]["flags"].values())
