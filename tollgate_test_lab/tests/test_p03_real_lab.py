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
    assert report["real_services_executed"] is True
    assert report["real_checkout"] is False
    assert report["case"] == "T04"
    assert report["comparison_control"] == "T03"
    components = report["components"]
    for name in runner.REAL_REQUIRED_COMPONENTS:
        assert components[name]["ok"] is True, name
    assert components["funding"]["currency"] == "TESTKUDOS"
    assert components["wallet"]["balance_available"] == "TESTKUDOS:3"
    assert "purchase" not in components
    assert "restriction" not in components
    assert "merchant_unreachable" not in components
    denied = components["merchant_exchange_denied"]
    for flag in runner.REAL_REQUIRED_T04_FLAGS:
        assert denied["flags"][flag] is True, flag
    assert denied["comparison_to_t03"]["control_case"] == "T03"
    assert denied["flags_by_section"]["scenario_1"]
    assert denied["flags_by_section"]["scenario_2"]
    assert denied["flags_by_section"]["common"]

    actor_evidence = denied["actor_evidence"]
    role = actor_evidence["seller_database_role"]
    assert role["role_name"] == "seller"
    assert role["role_superuser"] is False
    assert role["role_createdb"] is False
    assert role["role_createrole"] is False
    assert role["role_can_login"] is True
    assert role["merchant_database_owner"] == "seller"
    assert role["least_privilege"] is True
    assert actor_evidence["merchant_tree"]["tree_owned_by_seller"] is True
    assert actor_evidence["merchant_httpd_process_identity"]["effective_uid"] == 2002
    assert actor_evidence["merchant_keyupdate_process_identity"]["effective_uid"] == 2002
    assert actor_evidence["wallet_process_identity"]["effective_uid"] == 2001
    assert denied["actor_identities"]["seller_identity_status"]["effective_uid"] == 2002
    assert denied["actor_identities"]["buyer_identity_status"]["effective_uid"] == 2001

    pre = denied["pre_denial"]
    assert all(probe["status"] == "allowed" for probe in pre["seller_probes"])
    assert all(probe["status"] == "allowed" for probe in pre["buyer_probes"])
    assert all(
        probe["tls_verified_without_insecure_flags"] is True
        for probe in (*pre["seller_probes"], *pre["buyer_probes"])
    )

    balance = denied["wallet_balance"]
    assert balance["before"]["available"] == "TESTKUDOS:3"
    assert balance["after_scenario_1_attempt"]["available"] == "TESTKUDOS:2"
    assert balance["after_scenario_1_attempt"]["pending_outgoing"] == "TESTKUDOS:1"
    assert balance["after_scenario_2_attempt"]["available"] == "TESTKUDOS:1"
    assert balance["after_scenario_2_attempt"]["pending_outgoing"] == "TESTKUDOS:2"
    for label in (
        "before",
        "before_scenario_1_attempt",
        "after_scenario_1_attempt",
        "before_scenario_2_attempt",
        "after_scenario_2_attempt",
        "final",
    ):
        snap = balance[label]
        assert snap["pending_incoming"] == "TESTKUDOS:0"
        assert snap["scope_currency"] == "TESTKUDOS"
    assert balance["final"]["available"] == "TESTKUDOS:1"
    assert balance["final"]["pending_outgoing"] == "TESTKUDOS:2"

    scenario_1 = denied["scenario_1"]
    scenario_2 = denied["scenario_2"]
    for label, scenario in (("scenario_1", scenario_1), ("scenario_2", scenario_2)):
        order = scenario["order"]
        assert order["order_amount"] == "TESTKUDOS:1"
        assert order["entitlement_bytes"] == 100_000_000
        assert order["order_create_http_status"] in (200, 201)
        assert order["initial_order_status"] in ("unpaid", "claimed")
        assert order["order_detail_unauthorized_status"] in (401, 403)
        final = order["final"]
        assert final["order_status"] == "claimed"
        assert final["completed_payment_absent"] is True
        assert final["deposit_total"] == "TESTKUDOS:0"
        assert final["last_payment_present"] is False
        assert final["wired"] is False
        assert final["refunded"] is False
        assert final["order_detail_unauthorized_status"] in (401, 403)
        prepare = scenario["wallet_prepare"]
        assert prepare["transaction_id"].startswith("txn:payment:")
        assert prepare["cli_exit_code"] == 0
        assert (
            scenario["claim_nginx_stats"]["after"]["claim_requests"]
            > scenario["claim_nginx_stats"]["before"]["claim_requests"]
        )
        after_prepare = scenario["merchant_private_after_prepare"]
        assert after_prepare["order_status"] == "claimed"
        assert after_prepare["completed_payment_absent"] is True
        obs = scenario["wallet_observation"]
        assert obs["bounded"] is True
        assert obs["max_wait_seconds"] <= runner.T04_WALLET_MAX_OBSERVATION_SECONDS
        task = obs["task_snapshot"]
        assert task["task_present"] is True
        assert task["matching_task_count"] == 1
        error = task["last_error"]
        assert error["present"] is True
        assert error["code"] == runner.T04_ACCEPTED_WALLET_ERROR_CODE
        assert error["http_status"] == 504
        assert error["merchant_error_code"] == runner.T04_ACCEPTED_MERCHANT_ERROR_CODE
        assert error["request_method"] == "POST"
        assert error["has_request_url"] is True
        assert "requestUrl" not in task
        assert obs["transaction_state"]["major"] == "pending"
        assert obs["transaction_state"]["minor"] == "submit-payment"
        while_pending = obs["merchant_private_while_pending"]
        assert while_pending["order_status"] == "claimed"
        assert while_pending["completed_payment_absent"] is True
        assert while_pending["deposit_total"] == "TESTKUDOS:0"
        assert while_pending["last_payment_present"] is False
        db = obs["wallet_db_pending"]
        assert db["status_pending_paying"] is True
        assert db["status_name"] == "PendingPaying"
        assert db["purchase_status"] == 0x01000001
        assert db["merchant_pay_sig_present"] is False
        assert db["timestamp_successful_pay_present"] is False
        assert db["download_present"] is True
        assert db["retry_row_present"] is True
        assert db["retry_last_error"]["code"] == 7005
        pay_delta = obs["merchant_pay_log"]["delta"]
        assert pay_delta["status_504_delta"] >= 1
        assert pay_delta["status_200_delta"] == 0
        assert pay_delta["phase14_delta"] >= 1
        confirm = obs["confirm_pay"]
        if confirm["response_present"] is True:
            assert confirm["result_type"] == "pending"
            assert confirm["last_error_code"] == 7005
            assert confirm["last_error_http"] == 504
            assert confirm["merchant_error_code"] == 2011
            assert confirm["request_method"] == "POST"
            assert confirm["has_request_url"] is True
        else:
            assert confirm["cli_terminated_after_bound"] is True
            assert confirm["cli_exit_observed"] is False
        assert obs["label"] == {"scenario_1": "t04-s1", "scenario_2": "t04-s2"}[label]

    assert "skuid 2002" in scenario_1["restriction_nft_rules"]
    assert "skuid 2001" not in scenario_1["restriction_nft_rules"]
    assert all(
        probe["status"] == "blocked"
        for probe in scenario_1["seller_denied_probes"]
    )
    assert all(
        probe["status"] == "allowed" for probe in scenario_1["buyer_online_probes"]
    )
    assert all(
        probe["tls_verified_without_insecure_flags"] is True
        for probe in scenario_1["buyer_online_probes"]
    )
    assert (
        scenario_1["seller_denied_probe_nginx_config_counts"]["before"]
        == scenario_1["seller_denied_probe_nginx_config_counts"]["after"]
    )
    assert "skuid 2002" in scenario_2["restriction_nft_rules"]
    assert "skuid 2001" in scenario_2["restriction_nft_rules"]
    assert "accept" in scenario_2["restriction_nft_rules"]
    buyer_by_name = {
        probe["name"]: probe for probe in scenario_2["buyer_denied_probes"]
    }
    assert buyer_by_name["merchant_https_ipv4"]["status"] == "allowed"
    assert buyer_by_name["merchant_https_ipv4"]["address"] == "127.0.0.13"
    assert (
        buyer_by_name["merchant_https_ipv4"]["tls_verified_without_insecure_flags"]
        is True
    )
    for name in runner.REAL_REQUIRED_BUYER_DENIED_PROBES:
        probe = buyer_by_name[name]
        if name == "proxy_via_merchant_exchange":
            assert probe["status"] in {"blocked", "failed", "refused"}
            assert probe["http_status"] != 200
            assert probe["exchange_config_reached"] is False
        else:
            assert probe["status"] == "blocked"
            assert probe.get("exchange_config_reached") is not True
    assert all(
        probe["status"] == "blocked" for probe in scenario_2["seller_denied_probes"]
    )
    assert (
        scenario_2["seller_denied_probe_nginx_config_counts"]["before"]
        == scenario_2["seller_denied_probe_nginx_config_counts"]["after"]
    )

    tx = denied["wallet_transactions"]
    assert tx["withdrawal_done_count"] == 1
    assert tx["payment_transaction_count"] == 2
    assert tx["pending_payment_count"] == 2
    assert tx["done_payment_count"] == 0
    assert tx["aborted_payment_count"] == 0
    assert tx["aborted_refused_payment_count"] == 0
    for label in ("scenario_1", "scenario_2"):
        entry = tx["orders"][label]
        assert entry["present"] is True
        assert entry["transaction_count"] == 1
        assert entry["major"] == "pending"
        assert entry["minor"] == "submit-payment"

    db_final = denied["wallet_db_final"]
    assert db_final["purchase_total_rows"] == 2
    assert db_final["purchase_status_counts"] == {"PendingPaying": 2}
    assert db_final["done_purchase_count"] == 0
    for label in ("scenario_1", "scenario_2"):
        db_order = db_final["orders"][label]
        assert db_order["purchase_status"] == 0x01000001
        assert db_order["status_name"] == "PendingPaying"
        assert db_order["merchant_pay_sig_present"] is False
        assert db_order["timestamp_successful_pay_present"] is False
        assert db_order["download_present"] is True
        assert db_order["retry_row_present"] is True

    final_state = denied["final_pending_state"]
    for label in ("scenario_1", "scenario_2"):
        task = final_state["wallet_tasks"][label]
        assert task["task_present"] is True
        assert task["last_error"]["code"] == 7005
        state = final_state["wallet_transaction_states"][label]
        assert state["major"] == "pending"
        assert state["minor"] == "submit-payment"
    assert "skuid 2002" in final_state["nft_rules"]
    assert "skuid 2001" in final_state["nft_rules"]
    assert final_state["nft_rules"].count("drop") >= 4
    assert final_state["restriction_table_present_for_t05"] is True

    no_payment = denied["merchant_private_no_payment"]
    assert no_payment["orders_summary"]["order_count"] == 2
    assert no_payment["orders_summary"]["paid_order_count"] == 0
    assert no_payment["orders_summary"]["claimed_order_count"] == 2
    assert no_payment["orders_summary"]["order_status_counts"] == {"claimed": 2}
    assert no_payment["orders_summary"]["list_paid_flag_counts"] == {"false": 2}
    for label in ("scenario_1", "scenario_2"):
        detail = no_payment["order_details"][label]
        assert detail["order_status"] == "claimed"
        assert detail["completed_payment_absent"] is True
        assert detail["deposit_total"] == "TESTKUDOS:0"
        assert detail["last_payment_present"] is False
        assert detail["wired"] is False
        assert detail["refunded"] is False
    assert no_payment["wire_transfer_count_before"] == 0
    assert no_payment["wire_transfer_count_after"] == 0
    assert no_payment["wire_transfers"] == []
    assert no_payment["bank_exchange_credit_count_after"] == 0
    assert no_payment["bank_credit_after"]["exchange_credit_count"] == 0
    assert no_payment["bank_credit_after"]["exchange_credit_amounts"] == []
    assert no_payment["bank_credit_after"]["exchange_credit_count"] == 0
    assert no_payment["bank_credit_after"]["incoming_count"] == no_payment[
        "bank_credit_before"
    ]["incoming_count"]
    assert no_payment["bank_credit_after"]["other_credit_count"] == no_payment[
        "bank_credit_before"
    ]["other_credit_count"]
    comparison = denied["comparison_to_t03"]
    assert comparison["control_case"] == "T03"
    assert comparison["distinguishes_seller_exchange_denial_from_buyer_network_denial"]
    assert comparison["t03_buyer_no_network_or_merchant_unreachable_no_payment"]
    assert comparison["t04_pending_claimed_orders_leave_restoration_for_t05"]
    assert isinstance(denied["timeline"], list) and denied["timeline"]

    assert components["exchange"]["keys"]["denomination_count"] > 0
    assert components["tls"]["distinct_sni_leaf_certificates"] is True
    assert components["isolation"]["flags"]["probes_while_services_running"] is True
    assert all(components["cleanup"]["flags"].values())
