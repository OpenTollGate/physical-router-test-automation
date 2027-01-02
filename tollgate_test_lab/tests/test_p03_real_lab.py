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
    assert "purchase" not in components
    assert report["case"] == "T03"
    assert report["comparison_control"] == "T02"
    unreachable = components["merchant_unreachable"]
    for flag in runner.REAL_REQUIRED_T03_FLAGS:
        assert unreachable["flags"][flag] is True, flag
    assert unreachable["comparison_to_t02"]["control_case"] == "T02"
    assert unreachable["wallet_transactions"]["withdrawal_done_count"] == 1
    assert unreachable["wallet_transactions"]["payment_transaction_count"] == 0
    assert unreachable["wallet_transactions"]["done_payment_count"] == 0
    assert unreachable["wallet_transactions"]["aborted_refused_payment_count"] == 0
    for label in ("scenario_a", "scenario_b"):
        assert unreachable["wallet_transactions"]["orders"][label]["present"] is False
    for snapshot in unreachable["wallet_balance"].values():
        assert snapshot["available"] == "TESTKUDOS:3"
        assert snapshot["pending_incoming"] == "TESTKUDOS:0"
        assert snapshot["pending_outgoing"] == "TESTKUDOS:0"
    scenario_a = unreachable["scenario_a"]
    scenario_b = unreachable["scenario_b"]
    assert scenario_a["order"]["order_amount"] == "TESTKUDOS:1"
    assert scenario_a["order"]["entitlement_bytes"] == 100_000_000
    assert scenario_a["order"]["final"]["order_status"] == "unpaid"
    assert scenario_a["order"]["final"]["completed_payment_absent"] is True
    assert scenario_a["pre_denial_control_probe"]["http_status"] == 200
    assert scenario_a["pre_denial_control_probe"]["tls_verified_without_insecure_flags"] is True
    assert scenario_a["denied_probe"]["status"] == "blocked"
    assert scenario_a["wallet_observation"]["task_snapshot"]["retry_counter"] >= 1
    assert scenario_a["wallet_observation"]["bounded"] is True
    assert scenario_a["wallet_db_before_abort"]["status_pending_downloading_proposal"] is True
    assert scenario_a["wallet_db_before_abort"]["merchant_pay_sig_present"] is False
    assert scenario_a["wallet_db_after_abort"]["status_aborted_proposal_refused"] is True
    assert scenario_a["wallet_db_after_abort"]["retry_row_present"] is False
    assert scenario_a["wallet_db_after_abort"]["wallet_purchase_total_rows"] == 1
    assert scenario_a["wallet_db_after_abort"]["wallet_purchase_status_counts"] == {
        "AbortedProposalRefused": 1
    }
    assert scenario_b["order"]["final"]["order_status"] == "unpaid"
    assert scenario_b["order"]["final"]["completed_payment_absent"] is True
    assert scenario_b["pre_backend_stop_control_probe"]["http_status"] == 200
    assert scenario_b["backend_unavailable_probe"]["http_status"] == 502
    assert scenario_b["backend_unavailable_probe"]["tls_verified_without_insecure_flags"] is True
    assert scenario_b["wallet_observation"]["task_snapshot"]["retry_counter"] >= 3
    assert scenario_b["wallet_observation"]["bounded"] is True
    assert scenario_b["wallet_db_before_abort"]["status_pending_downloading_proposal"] is True
    assert scenario_b["wallet_db_after_abort"]["status_aborted_proposal_refused"] is True
    assert scenario_b["wallet_db_after_abort"]["wallet_purchase_total_rows"] == 2
    assert scenario_b["wallet_db_after_abort"]["wallet_purchase_status_counts"] == {
        "AbortedProposalRefused": 2
    }
    assert scenario_b["merchant_restart"]["config_http_status"] == 200
    assert scenario_b["recovery_probe"]["status"] == "allowed"
    no_payment = unreachable["merchant_private_no_payment"]
    assert no_payment["orders_summary"]["order_count"] == 2
    assert no_payment["orders_summary"]["paid_order_count"] == 0
    assert no_payment["orders_summary"]["order_status_counts"] == {"unpaid": 2}
    assert no_payment["wire_transfer_count_after"] == 0
    assert no_payment["bank_exchange_credit_count_after"] == 0
    assert unreachable["restore"]["final_t02_restriction_intact"] is True
    restriction = components["restriction"]
    for flag in runner.REAL_REQUIRED_RESTRICTION_FLAGS:
        assert restriction["flags"][flag] is True, flag
    assert restriction["buyer_identity_status"]["cap_eff"] == "0000000000000000"
    assert restriction["wallet_process_identity"]["effective_uid"] == runner.T02_BUYER_UID
    assert components["exchange"]["keys"]["denomination_count"] > 0
    assert components["tls"]["distinct_sni_leaf_certificates"] is True
    assert components["isolation"]["flags"]["probes_while_services_running"] is True
    assert all(components["cleanup"]["flags"].values())
