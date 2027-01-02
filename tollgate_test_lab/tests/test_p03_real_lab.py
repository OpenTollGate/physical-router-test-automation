"""Real pinned GNU Taler lab acceptance test (runs only inside Docker)."""

from __future__ import annotations

import pytest

from tollgate_test_lab import local_pytest as runner
from tollgate_test_lab.p03 import lab

pytestmark = pytest.mark.isoc_real

T06_TIMELINE_EVENTS = (
    "prefund_four_before_buyer_restriction",
    "hint_set_false_confirmed_by_wallet_api",
    "false_hint_restricted_routes_active_probes_passed",
    "false_hint_order_created",
    "false_hint_prepare_pay_created_pending_transaction",
    "false_hint_bounded_observation_no_claim_or_pay",
    "hint_restored_true_same_pending_transaction_claimed",
    "restored_true_proposal_no_auto_pay_observed",
    "true_hint_restricted_routes_active_probes_passed",
    "order_a_explicit_confirm_pay_paid_once_without_settlement",
    "true_hint_fresh_control_order_auto_claimed",
    "true_hint_control_no_auto_pay_before_explicit_confirm",
    "true_hint_control_explicit_confirm_pay_paid_once_without_settlement",
    "both_payment_tasks_cleared_and_balances_two",
    "both_paid_orders_settled_once_single_transfer_and_bank_credit",
    "refresh_observed_separately_from_payment",
    "causal_gating_false_hint_blocks_true_hint_allows_not_android_evidence",
)


def _assert_probe_batch(batch: dict[str, object], baseline_text: str) -> None:
    assert batch["ok"] is True
    assert batch["buyer_probe_count"] == 13
    assert len(batch["buyer_probes"]) == 13
    assert batch["buyer_probes_all_expectations_met"] is True
    assert batch["nft_rules_text_before"] == baseline_text
    assert batch["nft_rules_text_after"] == baseline_text
    assert batch["nft_rules_text_unchanged"] is True
    assert batch["nft_rule_keys"] == ["buyer_allow_merchant_tls", "buyer_drop_all"]
    by_name = {probe["name"]: probe for probe in batch["buyer_probes"]}
    assert set(by_name) == set(runner.REAL_REQUIRED_BUYER_DENIED_PROBES) | {
        "merchant_https_ipv4"
    }
    merchant = by_name["merchant_https_ipv4"]
    assert merchant["status"] == "allowed"
    assert merchant["expected"] == "allowed"
    assert merchant["address"] == "127.0.0.13"
    assert "127.0.0.13" in merchant["resolved_addresses"]
    assert merchant["tls_verified"] is True
    assert merchant["tls_verified_without_insecure_flags"] is True
    assert merchant["http_status"] == 200
    assert merchant["response_json_currency"] == "TESTKUDOS"
    assert merchant["exchange_config_reached"] is False
    assert batch["merchant_https_probe"] == merchant
    for name in runner.REAL_REQUIRED_BUYER_DENIED_PROBES:
        probe = by_name[name]
        assert probe["expected"] == "denied"
        assert probe["status"] in {"blocked", "failed", "refused"}
        assert probe.get("http_status") != 200
        assert probe["exchange_config_reached"] is False
        assert probe.get("tls_verified") is not True
        assert isinstance(probe["result_class"], str) and probe["result_class"]
        if probe["status"] == "blocked":
            assert probe["result_class"] in {"timeout", "network_denied"}
    assert batch["merchant_tls_verified_without_insecure_flags"] is True
    assert batch["merchant_nginx_config_increased"] is True
    assert batch["exchange_nginx_config_unchanged"] is True
    assert batch["bank_nginx_config_unchanged"] is True
    nginx = batch["nginx_config_counts"]
    assert (
        nginx["after"]["merchant.taler.test"] > nginx["before"]["merchant.taler.test"]
    )
    assert (
        nginx["after"]["exchange.taler.test"]
        == nginx["before"]["exchange.taler.test"]
    )
    assert (
        nginx["after"]["bank.taler.test"] == nginx["before"]["bank.taler.test"]
    )
    deltas = batch["nft_rule_counter_delta"]
    assert deltas["buyer_allow_merchant_tls"]["packets_delta"] >= 1
    assert deltas["buyer_drop_all"]["packets_delta"] >= 1
    assert batch["counter_delta"]["allow_packets_delta"] >= 1
    assert batch["counter_delta"]["drop_packets_delta"] >= 1


def _assert_no_autopay(
    entry: dict[str, object],
    *,
    expected_balance: str,
    expected_orders_summary: dict[str, object],
    expected_claim_requests: int,
) -> None:
    assert entry["bounded"] is True
    assert entry["wait_seconds"] == runner.T06_NO_AUTOPAY_OBSERVATION_SECONDS
    assert entry["deadline_hit"] is False
    assert entry["payment_initiated"] is False
    assert entry["claim_requests_delta"] == 0
    assert all(delta == 0 for delta in entry["claim_statuses_delta"].values())
    assert entry["pay_log_delta"]["pay_requests_delta"] == 0
    assert entry["pay_log_delta"]["status_200_delta"] == 0
    assert entry["pay_log_delta"]["status_504_delta"] == 0
    assert entry["wallet_balance"]["available"] == expected_balance
    assert entry["wallet_balance"]["pending_outgoing"] == "TESTKUDOS:0"
    assert entry["wallet_transaction_state"]["major"] == "dialog"
    assert entry["wallet_transaction_state"]["minor"] == "proposed"
    assert entry["wallet_transaction_state"]["has_order_info"] is True
    assert entry["wallet_transaction_state"]["has_contract_terms"] is False
    assert entry["wallet_task"]["last_error"]["present"] is False
    assert entry["merchant_order"]["order_status"] == "claimed"
    assert entry["merchant_order"]["deposit_total"] == "TESTKUDOS:0"
    assert entry["merchant_order"]["last_payment_present"] is False
    assert entry["merchant_order"]["wired"] is False
    assert entry["merchant_orders_summary"] == expected_orders_summary
    db = entry["wallet_db"]
    assert db["status_name"] == "DialogProposed"
    assert db["purchase_status"] == 0x01010000
    assert db["download_present"] is True
    assert db["merchant_pay_sig_present"] is False
    assert db["timestamp_successful_pay_present"] is False
    assert db["retry_last_error"]["present"] is False
    assert db["abort_reason_present"] is False
    assert db["fail_reason_present"] is False
    assert entry["claim_stats_after"]["claim_requests"] == expected_claim_requests


def _assert_capture_payment(
    payment: dict[str, object],
    *,
    expected_balance: str,
    expected_pay_200: int,
    expected_claim_requests: int,
) -> None:
    assert payment["ok"] is True
    assert payment["claim_initiated"] is False
    assert payment["payment_initiated"] is True
    confirm = payment["confirm_pay"]
    assert confirm["bounded"] is True
    assert confirm["deadline_hit"] is False
    assert confirm["termination"] == {}
    assert confirm["cli_exit_code"] == 0
    assert confirm["cli_exit_observed"] is True
    assert confirm["response_present"] is True
    assert confirm["response_type"] == "response"
    assert confirm["result_type"] == "done"
    assert confirm["last_error_code"] is None
    assert confirm["last_error_http"] is None
    assert confirm["merchant_error_code"] is None
    assert confirm["has_request_url"] is False
    assert confirm["max_wait_seconds"] == runner.T06_CONFIRM_PAY_MAX_WAIT_SECONDS
    completion = payment["completion"]
    assert completion["bounded"] is True
    assert completion["deadline_hit"] is False
    assert completion["completed_within_bound"] is True
    assert completion["wallet_transaction_final"]["type"] == "payment"
    assert completion["wallet_transaction_final"]["major"] == "done"
    assert completion["wallet_transaction_final"]["minor"] is None
    assert completion["wallet_transaction_final"]["has_order_info"] is True
    final_detail = completion["merchant_private_final"]
    assert final_detail["order_status"] == "paid"
    assert final_detail["deposit_total"] == "TESTKUDOS:0"
    assert final_detail["last_payment_present"] is True
    assert final_detail["wired"] is False
    assert final_detail["refunded"] is False
    assert final_detail["order_detail_unauthorized_status"] in (401, 403)
    receipt = payment["payment_evidence"]
    assert receipt["receipt_verified"] is True
    paid = receipt["merchant_private_paid"]
    assert paid["order_status"] == "paid"
    assert paid["deposit_total"] == "TESTKUDOS:0"
    assert paid["last_payment_present"] is True
    assert paid["wired"] is False
    assert paid["refunded"] is False
    assert paid["contract_terms_amount"] == "TESTKUDOS:1"
    assert paid["contract_terms_product_count"] == 1
    assert paid["contract_terms_products_match"] is True
    assert paid["order_id_matches"] is True
    product = paid["product_evidence"]
    assert product["product_id"] == "isoc-100mb"
    assert product["quantity"] == 100
    assert product["unit"] == "MB"
    assert product["price"] == "TESTKUDOS:1"
    assert product["entitlement_bytes"] == 100_000_000
    assert "100000000" in product["description"]
    assert "100 MB" in product["description"]
    wallet_payment = receipt["wallet_payment"]
    assert wallet_payment["tx_type"] == "payment"
    assert wallet_payment["tx_state_major"] == "done"
    assert wallet_payment["tx_state_minor"] is None
    assert wallet_payment["amount_raw"] == "TESTKUDOS:1"
    for key in (
        "merchant_base_url_matches",
        "order_id_match",
        "summary_match",
        "contract_terms_match",
        "contract_hash_present",
        "merchant_pay_attestation_stored",
        "purchase_status_done",
        "timestamp_successful_pay_present",
        "download_hash_matches_transaction",
        "contract_terms_row_matches_merchant",
        "stored_merchant_base_url_matches",
    ):
        assert wallet_payment[key] is True, key
    assert wallet_payment["completed_payment_tx_count"] == 1
    state = payment["wallet_transaction_state"]
    assert state["type"] == "payment"
    assert state["major"] == "done"
    assert state["minor"] is None
    assert state["has_order_info"] is True
    db = payment["wallet_db"]
    assert db["purchase_status"] == 0x05000000
    assert db["status_name"] == "Done"
    assert db["status_done"] is True
    assert db["merchant_pay_sig_present"] is True
    assert db["timestamp_successful_pay_present"] is True
    assert db["download_present"] is True
    assert db["retry_row_present"] is False
    assert payment["merchant_order"]["order_status"] == "paid"
    assert payment["merchant_order"]["deposit_total"] == "TESTKUDOS:0"
    assert payment["merchant_order"]["wired"] is False
    assert payment["wallet_balance"]["available"] == expected_balance
    assert payment["wallet_balance"]["pending_outgoing"] == "TESTKUDOS:0"
    assert payment["claim_requests_delta"] == 0
    assert all(delta == 0 for delta in payment["claim_statuses_delta"].values())
    assert payment["claim_stats_after"]["claim_requests"] == expected_claim_requests
    delta = payment["pay_log_delta"]
    assert delta["pay_requests_delta"] == 1
    assert delta["status_200_delta"] == 1
    assert delta["status_504_delta"] == 0
    assert delta["phase14_delta"] == 1
    assert payment["pay_log_after"]["pay_requests"] == expected_pay_200
    assert payment["pay_log_after"]["pay_statuses"] == {"200": expected_pay_200}


def _assert_settled_detail(detail: dict[str, object]) -> None:
    assert detail["order_status"] == "paid"
    assert detail["deposit_total"] == "TESTKUDOS:1"
    assert detail["deposit_total_raw"] == "TESTKUDOS:1"
    assert detail["last_payment_present"] is True
    assert detail["wired"] is True
    assert detail["refunded"] is False
    assert detail["order_detail_unauthorized_status"] in (401, 403)


def test_real_pinned_taler_lab_stack_network_hint_gating_and_cleanup():
    stack = lab.TalerLab(probe_targets=[])
    try:
        report = stack.run_acceptance()
    except Exception:
        if stack.failure_text:
            print(stack.failure_text)
        raise
    assert report["schema_version"] == runner.REAL_VERIFICATION_SCHEMA_VERSION == 7
    assert report["kind"] == runner.REAL_VERIFICATION_KIND
    assert report["status"] == "complete"
    assert report["test_currency_only"] is True
    assert report["real_services_executed"] is True
    assert report["real_checkout"] is True
    assert report["case"] == runner.REAL_CASE_ID == "T06"
    assert report["comparison_control"] == runner.REAL_PARENT_CONTROL == "T05"
    assert report["not_android_evidence"] is True
    assert report["evidence_scope"] == runner.T06_EVIDENCE_SCOPE
    assert report["evidence_scope"] == "local_disposable_taler_stack_not_android"
    assert report["android_stack_used"] is False
    components = report["components"]
    for name in runner.REAL_REQUIRED_COMPONENTS:
        assert components[name]["ok"] is True, name
    for legacy in (
        "purchase",
        "restriction",
        "merchant_unreachable",
        "merchant_exchange_denied",
        "merchant_exchange_restored",
    ):
        assert legacy not in components
    for name in runner.REAL_REQUIRED_VERSIONS:
        assert report["versions"].get(name)
    assert isinstance(report["run_id"], str) and report["run_id"]
    assert "@sha256:" in report["image_ref"]
    assert report["container_hostname"] == report["container_hostname"][:12]

    funding = components["funding"]
    assert funding["currency"] == "TESTKUDOS"
    assert funding["balance_available"] == "TESTKUDOS:4"
    assert funding["withdraw_exit_code"] == 0
    for flag in runner.REAL_REQUIRED_FUNDING_FLAGS:
        assert funding["flags"][flag] is True, flag
    wallet_component = components["wallet"]
    assert wallet_component["withdrawal_state"] == "done"
    assert wallet_component["balance_available"] == "TESTKUDOS:4"
    for key in ("chain_verified", "hostname_verified", "sni_verified"):
        assert components["tls"]["flags"][key] is True, key
    for key in (
        "untrusted_rejected",
        "wrong_hostname_rejected",
        "verified_without_insecure_flags",
    ):
        assert components["tls"]["flags"][key] is True, key
    assert components["tls"]["distinct_sni_leaf_certificates"] is True
    assert components["isolation"]["flags"]["probes_while_services_running"] is True

    merchant_component = components["merchant"]
    assert merchant_component["order_create_http_status"] in (200, 201)
    assert merchant_component["order_detail_status"] == 200
    assert merchant_component["order_detail_state"] == "unpaid"
    assert merchant_component["order_detail_amount"] == "TESTKUDOS:1"
    assert merchant_component["order_detail_unauthorized_status"] in (401, 403)
    assert merchant_component["order_created"] is True
    assert merchant_component["authenticated_order_detail_verified"] is True
    assert merchant_component["t06_order_count"] == 2
    assert merchant_component["t06_paid_order_count"] == 2
    assert merchant_component["t06_claimed_order_count"] == 0
    assert merchant_component["t06_order_status_counts"] == {"paid": 2}
    assert merchant_component["t06_list_paid_flag_counts"] == {"true": 2}
    assert merchant_component["t06_claim_requests"] == 2
    assert merchant_component["t06_claim_status_counts"] == {"200": 2}
    assert merchant_component["t06_pay_requests"] == 2
    assert merchant_component["t06_pay_status_counts"] == {"200": 2}
    assert merchant_component["t06_transfer_count"] == 1
    assert merchant_component["t06_exchange_bank_credit_count"] == 1

    ng = components["network_hint_gating"]
    assert ng["ok"] is True
    assert ng["not_android_evidence"] is True
    assert ng["evidence_scope"] == runner.T06_EVIDENCE_SCOPE
    assert ng["android_stack_used"] is False
    for flag in runner.REAL_REQUIRED_T06_FLAGS:
        assert ng["flags"][flag] is True, flag
    assert ng["prefund"]["expected_balance"] == "TESTKUDOS:4"
    assert ng["prefund"]["balance"]["available"] == "TESTKUDOS:4"
    assert ng["prefund"]["withdrawal_exit_code"] == 0
    assert ng["prefund"]["withdrawal_tx_count"] == 1

    routes = ng["restricted_routes"]
    baseline_text = routes["nft_rules_text"]
    assert routes["buyer_uid"] == 2001
    assert routes["seller_uid"] == 2002
    assert routes["nft_table_present"] is True
    assert routes["nft_rule_keys"] == ["buyer_allow_merchant_tls", "buyer_drop_all"]
    assert "skuid 2001" in baseline_text
    assert "ip daddr 127.0.0.13" in baseline_text
    assert "accept" in baseline_text and "drop" in baseline_text
    assert "skuid 2002" not in baseline_text
    for flag in lab.T06_REQUIRED_RESTRICTION_FLAGS:
        assert routes["restriction_phase_flags_required"][flag] is True, flag
    assert routes["restriction_ok"] is True
    assert routes["identical_routes_both_hint_states"] is True

    false_trial = ng["false_hint_trial"]
    assert false_trial["ok"] is True
    assert false_trial["hint"] is False
    assert false_trial["claim_initiated"] is False
    assert false_trial["payment_initiated"] is False
    hint_false = false_trial["hint_api_call"]
    assert hint_false["requested_is_network_available"] is False
    assert hint_false["cli_exit_code"] == 0
    assert hint_false["response_type"] == "response"
    assert hint_false["operation"] == "hintNetworkAvailability"
    assert hint_false["result"] == {}
    order_a = false_trial["order_created"]
    assert order_a["order_create_http_status"] in (200, 201)
    assert order_a["initial_order_status"] == "unpaid"
    assert order_a["order_detail_unauthorized_status"] in (401, 403)
    assert order_a["order_amount"] == "TESTKUDOS:1"
    assert order_a["entitlement_bytes"] == 100_000_000
    assert order_a["product"]["price"] == "TESTKUDOS:1"
    assert false_trial["prepare"]["cli_exit_code"] == 0
    assert false_trial["prepare"]["transaction_present"] is True
    _assert_probe_batch(false_trial["restricted_probes"], baseline_text)

    false_obs = false_trial["observation"]
    assert false_obs["ok"] is True
    assert false_obs["bounded"] is True
    assert false_obs["max_wait_seconds"] == runner.T06_FALSE_HINT_OBSERVATION_SECONDS
    assert false_obs["deadline_hit"] is False
    assert false_obs["sample_count"] >= 2
    assert false_obs["observation_seconds"] >= runner.T06_FALSE_HINT_OBSERVATION_SECONDS
    assert false_obs["claim_initiated"] is False
    assert false_obs["payment_initiated"] is False
    state = false_obs["wallet_transaction_state"]
    assert state["type"] == "payment"
    assert state["major"] == "pending"
    assert state["minor"] == "claim-proposal"
    assert state["has_order_info"] is False
    assert state["has_contract_terms"] is False
    task = false_obs["wallet_task"]
    assert task["task_present"] is True
    assert task["matching_task_count"] == 1
    assert task["retry_counter"] == 0
    assert task["last_error"]["present"] is False
    db = false_obs["wallet_db"]
    assert db["status_name"] == "PendingDownloadingProposal"
    assert db["purchase_status"] == 0x01000000
    assert db["status_pending_downloading_proposal"] is True
    assert db["status_pending_paying"] is False
    assert db["status_done"] is False
    assert db["download_present"] is False
    assert db["retry_row_present"] is True
    assert db["retry_counter"] == 0
    assert db["retry_last_error"]["present"] is False
    assert db["merchant_pay_sig_present"] is False
    assert db["timestamp_successful_pay_present"] is False
    assert db["abort_reason_present"] is False
    assert db["fail_reason_present"] is False
    assert false_obs["wallet_balance_before"]["available"] == "TESTKUDOS:4"
    assert false_obs["wallet_balance_after"] == false_obs["wallet_balance_before"]
    assert false_obs["merchant_order"]["order_status"] == "unpaid"
    assert false_obs["merchant_order"]["completed_payment_absent"] is True
    assert false_obs["merchant_order"]["deposit_total"] == "TESTKUDOS:0"
    assert false_obs["merchant_order"]["last_payment_present"] is False
    assert false_obs["merchant_orders_summary"]["order_count"] == 1
    assert false_obs["merchant_orders_summary"]["order_status_counts"] == {"unpaid": 1}
    assert false_obs["claim_requests_delta"] == 0
    assert all(delta == 0 for delta in false_obs["claim_statuses_delta"].values())
    assert false_obs["pay_log_delta"]["pay_requests_delta"] == 0
    assert false_obs["pay_log_delta"]["status_200_delta"] == 0
    assert false_obs["pay_log_delta"]["status_504_delta"] == 0

    restore = ng["same_pending_restore"]
    assert restore["ok"] is True
    assert restore["hint"] is True
    assert restore["same_transaction_used"] is True
    assert restore["same_order_used"] is True
    assert restore["claim_initiated"] is True
    assert restore["payment_initiated_before_confirm"] is False
    hint_true = restore["hint_api_call"]
    assert hint_true["requested_is_network_available"] is True
    assert hint_true["cli_exit_code"] == 0
    assert hint_true["response_type"] == "response"
    assert hint_true["operation"] == "hintNetworkAvailability"
    assert hint_true["result"] == {}
    wait = restore["wait_for_claim"]
    assert wait["bounded"] is True
    assert wait["max_wait_seconds"] == runner.T06_RESTORE_CLAIM_MAX_WAIT_SECONDS
    assert wait["deadline_hit"] is False
    assert wait["completed_within_bound"] is True
    assert wait["wallet_transaction_state"]["major"] == "dialog"
    assert wait["wallet_transaction_state"]["minor"] == "proposed"
    assert wait["wallet_transaction_state"]["has_order_info"] is True
    assert wait["wallet_transaction_state"]["has_contract_terms"] is False
    assert wait["merchant_order"]["order_status"] == "claimed"
    assert wait["merchant_order"]["deposit_total"] == "TESTKUDOS:0"
    assert restore["claim_stats_before"]["claim_requests"] == 0
    assert restore["claim_stats_after"]["claim_requests"] == 1
    assert restore["claim_requests_delta"] == 1
    assert restore["claim_statuses_delta"].get("200") == 1
    _assert_no_autopay(
        restore["no_auto_pay"],
        expected_balance="TESTKUDOS:4",
        expected_orders_summary={
            "order_count": 1,
            "order_status_counts": {"claimed": 1},
            "paid_order_count": 0,
            "claimed_order_count": 1,
            "list_paid_flag_counts": {"false": 1},
        },
        expected_claim_requests=1,
    )

    _assert_probe_batch(ng["true_hint_probes"], baseline_text)

    payment_a = ng["order_a_payment"]
    _assert_capture_payment(
        payment_a,
        expected_balance="TESTKUDOS:3",
        expected_pay_200=1,
        expected_claim_requests=1,
    )
    assert payment_a["claim_stats_before"]["claim_requests"] == 1
    assert payment_a["pay_log_before"]["pay_statuses"] == {}
    assert payment_a["claim_stats_before"]["claim_statuses"] == {"200": 1}
    assert payment_a["claim_stats_after"]["claim_statuses"] == {"200": 1}
    assert payment_a["pay_log_before"]["pay_requests"] == 0
    assert payment_a["pay_log_after"]["pay_requests"] == 1

    control = ng["true_hint_control"]
    assert control["ok"] is True
    assert control["order_created"]["initial_order_status"] == "unpaid"
    assert control["order_created"]["order_amount"] == "TESTKUDOS:1"
    assert control["order_created"]["product"]["price"] == "TESTKUDOS:1"
    assert control["prepare"]["cli_exit_code"] == 0
    assert control["prepare"]["transaction_present"] is True
    control_wait = control["wait_for_claim"]
    assert control_wait["bounded"] is True
    assert control_wait["max_wait_seconds"] == runner.T06_TRUE_CLAIM_MAX_WAIT_SECONDS
    assert control_wait["deadline_hit"] is False
    assert control_wait["completed_within_bound"] is True
    assert control_wait["wallet_transaction_state"]["major"] == "dialog"
    assert control_wait["wallet_transaction_state"]["minor"] == "proposed"
    assert control_wait["wallet_transaction_state"]["has_order_info"] is True
    assert control_wait["wallet_transaction_state"]["has_contract_terms"] is False
    assert control["claim_requests_delta"] == 1
    assert control["claim_statuses_delta"].get("200") == 1
    assert control["claim_stats_after"]["claim_requests"] == 2
    _assert_no_autopay(
        control["no_auto_pay"],
        expected_balance="TESTKUDOS:3",
        expected_orders_summary={
            "order_count": 2,
            "order_status_counts": {"claimed": 1, "paid": 1},
            "paid_order_count": 1,
            "claimed_order_count": 1,
            "list_paid_flag_counts": {"true": 1, "false": 1},
        },
        expected_claim_requests=2,
    )
    _assert_capture_payment(
        control["payment"],
        expected_balance="TESTKUDOS:2",
        expected_pay_200=2,
        expected_claim_requests=2,
    )

    pre = ng["pre_settlement"]
    assert pre["ok"] is True
    assert pre["merchant_orders_summary"] == {
        "order_count": 2,
        "order_status_counts": {"paid": 2},
        "paid_order_count": 2,
        "claimed_order_count": 0,
        "list_paid_flag_counts": {"true": 2},
    }
    for label in ("a", "b"):
        detail = pre["order_details"][label]
        assert detail["order_status"] == "paid"
        assert detail["deposit_total"] == "TESTKUDOS:0"
        assert detail["last_payment_present"] is True
        assert detail["wired"] is False
        assert detail["refunded"] is False
        assert pre["wallet_payment_tasks"][label]["task_present"] is False
        order_db = pre["wallet_db"]["orders"][label]
        assert order_db["purchase_status"] == 0x05000000
        assert order_db["status_name"] == "Done"
        assert order_db["merchant_pay_sig_present"] is True
        assert order_db["timestamp_successful_pay_present"] is True
        assert order_db["download_present"] is True
        assert order_db["retry_row_present"] is False
    assert pre["wallet_balance"]["available"] == "TESTKUDOS:2"
    assert pre["wallet_balance"]["pending_outgoing"] == "TESTKUDOS:0"
    tx = pre["wallet_transactions"]
    assert tx["withdrawal_done_count"] == 1
    assert tx["payment_transaction_count"] == 2
    assert tx["pending_payment_count"] == 0
    assert tx["done_payment_count"] == 2
    assert tx["aborted_payment_count"] == 0
    assert tx["suspended_payment_count"] == 0
    for label in ("a", "b"):
        assert tx["orders"][label]["present"] is True
        assert tx["orders"][label]["transaction_count"] == 1
        assert tx["orders"][label]["major"] == "done"
        assert tx["orders"][label]["minor"] is None
    db = pre["wallet_db"]
    assert db["purchase_total_rows"] == 2
    assert db["purchase_status_counts"] == {"Done": 2}
    assert db["done_purchase_count"] == 2
    assert db["pending_downloading_count"] == 0
    assert db["contract_terms_row_count"] == 2
    assert pre["pay_log"]["pay_requests"] == 2
    assert pre["pay_log"]["pay_statuses"] == {"200": 2}
    assert pre["claim_stats"]["claim_requests"] == 2
    assert pre["claim_stats"]["claim_statuses"] == {"200": 2}
    assert pre["transfer_count"] == 0
    assert pre["bank_credit_history"]["exchange_credit_count"] == 0

    settlement = ng["settlement"]
    assert settlement["ok"] is True
    assert settlement["timetravel_seconds"] >= 60
    assert settlement["step_exit_codes"] == {
        "aggregator": 0,
        "transfer": 0,
        "wirewatch": 0,
        "depositcheck": 0,
        "reconciliation": 0,
    }
    for label in ("a", "b"):
        _assert_settled_detail(settlement["merchant_order_details"][label])
        assert settlement["wallet_tasks"][label]["task_present"] is False
        assert settlement["wallet_db"]["orders"][label]["status_done"] is True
        assert settlement["wallet_db"]["orders"][label]["purchase_status"] == 0x05000000
    assert settlement["merchant_orders_summary"]["order_count"] == 2
    assert settlement["merchant_orders_summary"]["paid_order_count"] == 2
    assert settlement["merchant_orders_summary"]["order_status_counts"] == {"paid": 2}
    assert settlement["transfer_count"] == 1
    assert len(settlement["transfers_summary"]) == 1
    transfer = settlement["transfers_summary"][0]
    assert transfer["transfer_serial_id_present"] is True
    assert transfer["credit_amount"] == "TESTKUDOS:2"
    assert transfer["confirmed"] is True
    assert transfer["execution_time_present"] is True
    bank = settlement["bank_credit_history"]
    assert settlement["bank_exchange_credit_count_before"] == 0
    assert settlement["bank_exchange_credit_count_after"] == 1
    assert bank["exchange_credit_count"] == 1
    assert bank["exchange_credit_amounts"] == ["TESTKUDOS:2"]
    assert bank["subject_matches_exchange"] is True
    assert bank["credit_account_present"] is True
    assert bank["credit_account_matches_merchant"] is True
    assert bank["incoming_count"] == 2
    assert bank["other_credit_count"] == 1
    assert bank["other_credit_amounts"] == ["TESTKUDOS:100"]
    assert settlement["wallet_balance"]["available"] == "TESTKUDOS:2"
    assert settlement["wallet_balance"]["pending_outgoing"] == "TESTKUDOS:0"
    assert settlement["pay_log_after"]["pay_requests"] == 2
    assert settlement["pay_log_after"]["pay_statuses"] == {"200": 2}
    assert settlement["claim_stats_after"]["claim_requests"] == 2
    assert settlement["claim_stats_after"]["claim_statuses"] == {"200": 2}
    assert settlement["wallet_db"]["purchase_status_counts"] == {"Done": 2}

    refresh = ng["refresh_observation"]
    assert refresh["ok"] is True
    entries = [
        entry
        for entry in refresh["wallet_transaction_types"]
        if entry["type"] == "refresh"
    ]
    assert refresh["refresh_transaction_count"] == len(entries) == 2
    assert refresh["refresh_transactions"] == entries
    assert refresh["refresh_attempted"] is True
    assert refresh["refresh_done_count"] == 0
    assert refresh["refresh_pending_count"] == 2
    assert refresh["pending_refresh_present"] is True
    assert refresh["checked_separately_from_payment"] is True
    assert refresh["conflated_with_payment"] is False
    assert refresh["deferred_refresh_scope"] == "T18-T20"
    assert sum(
        1
        for entry in refresh["wallet_transaction_types"]
        if entry["type"] == "withdrawal" and entry["major"] == "done"
    ) == 1
    assert sum(
        1
        for entry in refresh["wallet_transaction_types"]
        if entry["type"] == "payment" and entry["major"] == "done"
    ) == 2
    assert refresh["balance"]["available"] == "TESTKUDOS:2"
    assert refresh["balance"]["pending_outgoing"] == "TESTKUDOS:0"
    assert refresh["balance"]["pending_incoming"] == "TESTKUDOS:0"

    final_state = ng["final_state"]
    assert final_state["ok"] is True
    assert final_state["merchant_private_exact_order_set_matches"] is True
    assert final_state["wallet_transaction_order_matches"] == {"a": True, "b": True}
    assert final_state["merchant_orders_summary"]["order_count"] == 2
    assert final_state["merchant_orders_summary"]["paid_order_count"] == 2
    assert final_state["merchant_orders_summary"]["order_status_counts"] == {"paid": 2}
    assert final_state["wallet_balance"]["available"] == "TESTKUDOS:2"
    assert final_state["wallet_db"]["purchase_status_counts"] == {"Done": 2}
    assert final_state["wallet_transactions"]["done_payment_count"] == 2
    assert final_state["transfer_count"] == 1
    assert final_state["bank_credit_history"]["exchange_credit_count"] == 1
    assert final_state["bank_credit_history"]["exchange_credit_amounts"] == [
        "TESTKUDOS:2"
    ]
    for label in ("a", "b"):
        _assert_settled_detail(final_state["order_details"][label])
        assert final_state["wallet_payment_tasks"][label]["task_present"] is False
        assert final_state["wallet_db"]["orders"][label]["status_done"] is True

    comparison = ng["comparison"]
    assert comparison["parent_case"] == "T05"
    assert comparison["variable_false"] is False
    assert comparison["variable_true"] is True
    assert comparison["identical_restricted_routes"] is True
    assert comparison["false_hint_claim_initiated"] is False
    assert comparison["false_hint_payment_initiated"] is False
    assert comparison["restore_true_same_transaction_claimed"] is True
    assert comparison["restore_true_no_auto_pay_until_explicit_confirm"] is True
    assert comparison["true_hint_control_auto_claimed"] is True
    assert (
        comparison["true_hint_control_no_auto_pay_until_explicit_confirm"] is True
    )
    assert comparison["true_hint_control_claimed_and_paid"] is True
    assert comparison["causal_gating_demonstrated"] is True
    assert comparison["not_android_evidence"] is True
    assert comparison["android_stack_used"] is False

    timeline = ng["timeline"]
    assert isinstance(timeline, list) and timeline
    events = [entry["event"] for entry in timeline]
    assert events == list(T06_TIMELINE_EVENTS)
    assert [entry["elapsed_seconds"] for entry in timeline] == sorted(
        entry["elapsed_seconds"] for entry in timeline
    )

    isolation = components["isolation"]
    assert isinstance(isolation["attempts"], list) and isolation["attempts"]
    assert all(attempt["status"] == "blocked" for attempt in isolation["attempts"])
    categories = {attempt["category"] for attempt in isolation["attempts"]}
    assert categories & {"host", "management"}
    assert "external" in categories
    assert components["cleanup"]["firewall_table_removed"] is True
    assert all(components["cleanup"]["flags"].values())
