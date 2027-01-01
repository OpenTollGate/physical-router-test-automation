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
    assert report["schema_version"] == runner.REAL_VERIFICATION_SCHEMA_VERSION
    assert report["kind"] == runner.REAL_VERIFICATION_KIND
    assert report["status"] == "complete"
    assert report["test_currency_only"] is True
    components = report["components"]
    for name in runner.REAL_REQUIRED_COMPONENTS:
        assert components[name]["ok"] is True, name
    assert components["funding"]["currency"] == "TESTKUDOS"
    assert components["wallet"]["balance_available"] == "TESTKUDOS:3"
    purchase = components["purchase"]
    assert purchase["currency"] == "TESTKUDOS"
    assert purchase["order_amount"] == "TESTKUDOS:1"
    assert purchase["entitlement_bytes"] == 100_000_000
    assert purchase["product"]["quantity"] == 100
    assert purchase["product"]["unit"] == "MB"
    assert purchase["product"]["price"] == "TESTKUDOS:1"
    assert "100000000" in purchase["product"]["description"]
    assert purchase["merchant_paid_order"]["order_status"] == "paid"
    assert purchase["merchant_paid_order"]["deposit_total"] == "TESTKUDOS:1"
    assert purchase["merchant_paid_order"]["wired"] is True
    assert purchase["wallet_payment"]["tx_state_major"] == "done"
    assert purchase["wallet_payment"]["merchant_pay_attestation_stored"] is True
    assert purchase["wallet_payment"]["contract_terms_match"] is True
    assert purchase["balance"]["before"]["available"] == "TESTKUDOS:3"
    assert purchase["balance"]["after"]["available"] == "TESTKUDOS:2"
    assert purchase["balance"]["after"]["pending_incoming"] == "TESTKUDOS:0"
    assert purchase["balance"]["after"]["pending_outgoing"] == "TESTKUDOS:0"
    assert purchase["settlement"]["merchant_wire_transfers_count"] == 1
    assert purchase["settlement"]["merchant_wire_transfers_amount"] == "TESTKUDOS:1"
    assert purchase["settlement"]["bank_credit_exchange_count"] == 1
    assert purchase["settlement"]["bank_credit_exchange_amount"] == "TESTKUDOS:1"
    assert purchase["settlement"]["bank_credit_subject_matches_exchange"] is True
    assert purchase["settlement"]["bank_credit_credit_account_matches_merchant"] is True
    assert purchase["settlement"]["bank_credit_incoming_count"] >= 1
    assert all(purchase["flags"].values())
    assert components["exchange"]["keys"]["denomination_count"] > 0
    assert components["tls"]["distinct_sni_leaf_certificates"] is True
    assert components["isolation"]["flags"]["probes_while_services_running"] is True
    assert all(components["cleanup"]["flags"].values())
