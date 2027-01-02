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
    assert report["real_checkout"] is True
    assert report["case"] == "T05"
    assert report["comparison_control"] == "T04"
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

    merchant_summary = components["merchant"]
    assert merchant_summary["t04_order_count"] == 2
    assert merchant_summary["t04_claimed_order_count"] == 2
    assert merchant_summary["t04_paid_order_count"] == 0
    assert merchant_summary["t04_order_status_counts"] == {"claimed": 2}
    assert merchant_summary["t05_order_count"] == 2
    assert merchant_summary["t05_paid_order_count"] == 2
    assert merchant_summary["t05_claimed_order_count"] == 0
    assert merchant_summary["t05_order_status_counts"] == {"paid": 2}
    assert merchant_summary["t05_list_paid_flag_counts"] == {"true": 2}
    assert merchant_summary["t05_transfer_count"] == 1
    assert merchant_summary["t05_exchange_bank_credit_count"] == 1

    restored = components["merchant_exchange_restored"]
    for flag in runner.REAL_REQUIRED_T05_FLAGS:
        assert restored["flags"][flag] is True, flag
    assert restored["comparison_to_t04"]["control_case"] == "T04"
    assert restored["comparison_to_t04"]["fresh_order_created"] is False
    assert restored["comparison_to_t04"]["same_two_t04_orders_used_no_fresh_order"] is True
    assert restored["comparison_to_t04"][
        "no_second_charge_wallet_pay_log_order_state"
    ] is True
    assert restored["comparison_to_t04"][
        "no_duplicate_settlement_single_transfer_bank_credit"
    ] is True
    assert restored["comparison_to_t04"][
        "deferred_refresh_handled_separately_not_conflated"
    ] is True

    same = restored["same_pending_orders"]
    assert same["capture_scenario_count"] == 2
    assert same["captured_order_ids_present"] is True
    assert same["captured_transaction_ids_present"] is True
    assert same["distinct_order_ids"] is True
    assert same["distinct_transaction_ids"] is True
    assert same["wallet_transaction_order_matches"] == {
        "scenario_1": True,
        "scenario_2": True,
    }
    assert same["merchant_private_exact_order_set_matches"] is True
    assert same["t04_final_wallet_states_match_pre_restore"] is True
    assert same["t04_final_nft_rules_match_pre_restore"] is True
    assert same["same_two_t04_orders_and_transactions"] is True
    assert same["fresh_orders_created"] is False

    pre_restore = restored["pre_restore"]
    assert pre_restore["ok"] is True
    assert pre_restore["wallet_balance"]["available"] == "TESTKUDOS:1"
    assert pre_restore["wallet_balance"]["pending_incoming"] == "TESTKUDOS:0"
    assert pre_restore["wallet_balance"]["pending_outgoing"] == "TESTKUDOS:2"
    assert pre_restore["wallet_db"]["purchase_status_counts"] == {
        "PendingPaying": 2
    }
    for label in ("scenario_1", "scenario_2"):
        assert pre_restore["wallet_transaction_states"][label]["major"] == "pending"
        assert pre_restore["wallet_transaction_states"][label]["minor"] == "submit-payment"
        assert pre_restore["wallet_tasks"][label]["task_present"] is True
        assert pre_restore["wallet_tasks"][label]["last_error"]["code"] == 7005
        assert pre_restore["merchant_order_details"][label]["order_status"] == "claimed"
        assert pre_restore["merchant_order_details"][label]["deposit_total"] == "TESTKUDOS:0"
        assert pre_restore["wallet_db"]["orders"][label]["status_name"] == "PendingPaying"
        assert pre_restore["wallet_db"]["orders"][label]["merchant_pay_sig_present"] is False
        assert (
            pre_restore["wallet_db"]["orders"][label][
                "timestamp_successful_pay_present"
            ]
            is False
        )
    assert pre_restore["nft_table_present"] is True
    assert pre_restore["nft_rules_text_matches_t04_final"] is True
    assert set(("buyer_allow_merchant_tls", "buyer_drop_all")).issubset(
        set(pre_restore["nft_rule_keys"])
    )
    assert set(("seller_exchange_drop_ipv4", "seller_exchange_drop_ipv6")).issubset(
        set(pre_restore["nft_rule_keys"])
    )
    assert pre_restore["transfer_count"] == 0
    assert pre_restore["bank_credit_history"]["exchange_credit_count"] == 0
    assert int(pre_restore["pay_log_before"]["pay_statuses"].get("200", 0)) == 0
    assert int(pre_restore["pay_log_before"]["pay_statuses"].get("504", 0)) >= 6

    suspension = restored["scenario_2_suspension"]
    assert suspension["ok"] is True
    assert suspension["wallet_action"]["action"] == "suspend"
    assert suspension["wallet_action"]["cli_exit_code"] == 0
    assert suspension["wait"]["bounded"] is True
    assert suspension["wallet_transaction_states"]["scenario_1"]["major"] == "pending"
    assert suspension["wallet_transaction_states"]["scenario_2"]["major"] == "suspended"
    assert suspension["wallet_transaction_states"]["scenario_2"]["minor"] == "submit-payment"
    assert suspension["wallet_db"]["purchase_status_counts"] == {
        "PendingPaying": 1,
        "SuspendedPaying": 1,
    }
    assert suspension["wallet_db"]["orders"]["scenario_2"]["purchase_status"] == 0x01100001
    assert suspension["wallet_balance"]["pending_outgoing"] == "TESTKUDOS:2"

    s1 = restored["scenario_1_restore"]
    assert s1["ok"] is True
    assert s1["buyer_restriction_applied"] is False
    assert s1["nft_table"]["present"] is True
    assert s1["nft_table"]["rule_counters"] == {}
    assert "skuid" not in s1["nft_table"]["text"]
    assert s1["retry_action"]["action"] == "retry"
    assert s1["retry_action"]["cli_exit_code"] == 0
    assert s1["completion"]["bounded"] is True
    assert s1["completion"]["deadline_hit"] is False
    assert s1["completion"]["completed_within_bound"] is True
    assert s1["wallet_evidence"]["receipt_verified"] is True
    assert s1["merchant_order_detail"]["order_status"] == "paid"
    assert s1["merchant_order_detail"]["deposit_total"] == "TESTKUDOS:0"
    assert s1["merchant_order_detail"]["wired"] is False
    assert s1["scenario_2_order_detail_still_unpaid"]["order_status"] == "claimed"
    assert s1["scenario_2_order_detail_still_unpaid"]["completed_payment_absent"] is True
    assert s1["wallet_transaction_states"]["scenario_1"]["major"] == "done"
    assert s1["wallet_transaction_states"]["scenario_2"]["major"] == "suspended"
    assert s1["wallet_balance"]["available"] == "TESTKUDOS:1"
    assert s1["wallet_balance"]["pending_outgoing"] == "TESTKUDOS:1"
    assert s1["wallet_db"]["purchase_status_counts"] == {
        "Done": 1,
        "SuspendedPaying": 1,
    }
    assert s1["wallet_db"]["orders"]["scenario_1"]["status_name"] == "Done"
    assert s1["wallet_db"]["orders"]["scenario_1"]["merchant_pay_sig_present"] is True
    assert s1["wallet_db"]["orders"]["scenario_1"][
        "timestamp_successful_pay_present"
    ] is True
    assert s1["wallet_db"]["orders"]["scenario_2"]["status_name"] == "SuspendedPaying"
    assert s1["pay_log_after"]["pay_statuses"].get("200") == 1
    assert s1["transfer_count"] == 0
    assert s1["bank_credit_history"]["exchange_credit_count"] == 0

    s2 = restored["scenario_2_restore"]
    assert s2["ok"] is True
    assert s2["buyer_restriction_applied"] is True
    assert s2["nft_table_restored"]["present"] is True
    assert set(s2["nft_table_restored"]["rule_counters"]) == {
        "buyer_allow_merchant_tls",
        "buyer_drop_all",
    }
    assert "skuid 2002" not in s2["nft_table_restored"]["text"]
    assert "skuid 2001" in s2["nft_table_restored"]["text"]
    assert "accept" in s2["nft_table_restored"]["text"]
    assert "drop" in s2["nft_table_restored"]["text"]
    assert s2["resume_action"]["action"] == "resume"
    assert s2["resume_action"]["cli_exit_code"] == 0
    assert s2["completion"]["completed_within_bound"] is True
    assert s2["wallet_evidence"]["receipt_verified"] is True
    for label in ("scenario_1", "scenario_2"):
        detail = s2["merchant_order_details"][label]
        assert detail["order_status"] == "paid"
        assert detail["deposit_total"] == "TESTKUDOS:0"
        assert detail["last_payment_present"] is True
        assert detail["wired"] is False
        assert s2["wallet_transaction_states"][label]["major"] == "done"
        assert s2["wallet_payment_tasks"]["tasks"][label]["task_present"] is False
        assert s2["wallet_db"]["orders"][label]["status_name"] == "Done"
        assert s2["wallet_db"]["orders"][label]["merchant_pay_sig_present"] is True
        assert s2["wallet_db"]["orders"][label]["timestamp_successful_pay_present"] is True
        assert s2["wallet_db"]["orders"][label]["retry_row_present"] is False
    assert s2["wallet_transaction_states"]["scenario_1"]["major"] == "done"
    assert s2["wallet_transaction_states"]["scenario_2"]["major"] == "done"
    assert s2["wallet_balance"]["available"] == "TESTKUDOS:1"
    assert s2["wallet_balance"]["pending_outgoing"] == "TESTKUDOS:0"
    assert s2["wallet_db"]["purchase_status_counts"] == {"Done": 2}
    assert s2["wallet_transactions"]["withdrawal_done_count"] == 1
    assert s2["wallet_transactions"]["payment_transaction_count"] == 2
    assert s2["wallet_transactions"]["done_payment_count"] == 2
    assert s2["pay_log_after"]["pay_statuses"].get("200") == 2
    assert s2["pay_log_delta_from_pre_restore"]["status_200_delta"] == 2
    assert s2["merchant_orders_summary"]["order_count"] == 2
    assert s2["merchant_orders_summary"]["paid_order_count"] == 2
    assert s2["merchant_orders_summary"]["claimed_order_count"] == 0
    assert s2["merchant_orders_summary"]["order_status_counts"] == {"paid": 2}
    assert s2["transfer_count"] == 0
    assert s2["bank_credit_history"]["exchange_credit_count"] == 0

    probes = restored["post_restore_probes"]
    assert probes["buyer_probe_count"] == 13
    assert probes["seller_probe_count"] == 3
    assert probes["buyer_restricted_probes_ok"] is True
    assert probes["seller_exchange_probes_ok"] is True
    buyer_by_name = {probe["name"]: probe for probe in probes["buyer_probes"]}
    assert buyer_by_name["merchant_https_ipv4"]["status"] == "allowed"
    assert buyer_by_name["merchant_https_ipv4"]["tls_verified_without_insecure_flags"] is True
    for name in runner.REAL_REQUIRED_BUYER_DENIED_PROBES:
        probe = buyer_by_name[name]
        if name == "proxy_via_merchant_exchange":
            assert probe["status"] in {"blocked", "failed", "refused"}
            assert probe["http_status"] != 200
            assert probe.get("exchange_config_reached") is not True
        else:
            assert probe["status"] == "blocked"
            assert probe.get("exchange_config_reached") is not True
    seller_by_name = {probe["name"]: probe for probe in probes["seller_probes"]}
    for name in ("seller_exchange_https_ipv4", "seller_exchange_https_ipv6"):
        assert seller_by_name[name]["status"] == "allowed"
        assert seller_by_name[name]["tls_verified_without_insecure_flags"] is True
        assert seller_by_name[name]["http_status"] == 200
    assert seller_by_name["seller_exchange_backend_8081"]["status"] == "allowed"
    assert seller_by_name["seller_exchange_backend_8081"]["result_class"] == "connected"
    assert probes["buyer_probe_rule_counter_delta"]["buyer_drop_all"]["packets_delta"] >= 1
    assert probes["buyer_probe_rule_counter_delta"]["buyer_allow_merchant_tls"]["packets_delta"] >= 1
    nginx = probes["nginx_config_counts"]
    assert nginx["after_buyer_probes"]["merchant.taler.test"] > nginx["before_buyer_probes"]["merchant.taler.test"]
    assert nginx["after_buyer_probes"]["exchange.taler.test"] == nginx["before_buyer_probes"]["exchange.taler.test"]
    assert nginx["after_buyer_probes"]["bank.taler.test"] == nginx["before_buyer_probes"]["bank.taler.test"]
    assert nginx["after_seller_probes"]["exchange.taler.test"] >= nginx["after_buyer_probes"]["exchange.taler.test"] + 2
    assert nginx["after_seller_probes"]["bank.taler.test"] == nginx["after_buyer_probes"]["bank.taler.test"]
    assert nginx["after_seller_probes"]["merchant.taler.test"] == nginx["after_buyer_probes"]["merchant.taler.test"]
    assert not any(key.startswith("seller_") for key in probes["nft_rule_counters_after_buyer_probes"])

    nsc = restored["no_second_charge"]
    assert nsc["ok"] is True
    assert nsc["bounded"] is True
    assert nsc["before"] == nsc["after"]
    assert nsc["wallet_db_unchanged"] is True
    assert nsc["observation_seconds"] >= nsc["wait_seconds"]
    assert nsc["after"]["transfer_count"] == 0
    assert nsc["after"]["bank_credit_history"]["exchange_credit_count"] == 0
    assert nsc["after"]["pay_statuses"].get("200") == 2
    assert nsc["after"]["wallet_transactions"]["done_payment_count"] == 2
    assert nsc["after"]["merchant_orders"]["order_count"] == 2
    assert nsc["after"]["wallet_balance"]["available"] == "TESTKUDOS:1"
    assert nsc["after"]["wallet_balance"]["pending_outgoing"] == "TESTKUDOS:0"

    settlement = restored["settlement"]
    assert settlement["ok"] is True
    assert settlement["timetravel_seconds"] >= 60
    assert settlement["step_exit_codes"] == {
        "aggregator": 0,
        "transfer": 0,
        "wirewatch": 0,
        "depositcheck": 0,
        "reconciliation": 0,
    }
    for label in ("scenario_1", "scenario_2"):
        detail = settlement["merchant_order_details"][label]
        assert detail["order_status"] == "paid"
        assert detail["deposit_total"] == "TESTKUDOS:1"
        assert detail["deposit_total_raw"] == "TESTKUDOS:1"
        assert detail["wired"] is True
        assert detail["refunded"] is False
    assert settlement["merchant_orders_summary"]["order_count"] == 2
    assert settlement["merchant_orders_summary"]["paid_order_count"] == 2
    assert settlement["merchant_orders_summary"]["claimed_order_count"] == 0
    assert settlement["transfer_count"] == 1
    assert len(settlement["transfers_summary"]) == 1
    transfer = settlement["transfers_summary"][0]
    assert transfer["transfer_serial_id_present"] is True
    assert transfer["credit_amount"] == "TESTKUDOS:2"
    assert transfer["confirmed"] is True
    assert transfer["expected"] is True
    assert transfer["verified"] is True
    assert transfer["execution_time_present"] is True
    assert settlement["bank_exchange_credit_count_before"] == 0
    assert settlement["bank_exchange_credit_count_after"] == 1
    bank = settlement["bank_credit_history"]
    assert bank["exchange_credit_count"] == 1
    assert bank["exchange_credit_amounts"] == ["TESTKUDOS:2"]
    assert bank["subject_matches_exchange"] is True
    assert bank["credit_account_matches_merchant"] is True
    assert bank["incoming_count"] == pre_restore["bank_credit_history"]["incoming_count"] + 1
    assert bank["other_credit_count"] == pre_restore["bank_credit_history"]["other_credit_count"]
    assert settlement["wallet_balance"]["available"] == "TESTKUDOS:1"
    assert settlement["wallet_balance"]["pending_outgoing"] == "TESTKUDOS:0"
    assert settlement["wallet_transactions"]["done_payment_count"] == 2
    for label in ("scenario_1", "scenario_2"):
        assert settlement["wallet_tasks"][label]["task_present"] is False
        assert settlement["wallet_db"]["orders"][label]["status_done"] is True
    assert settlement["pay_log_after"]["pay_statuses"] == s2["pay_log_after"]["pay_statuses"]

    nds = restored["no_duplicate_settlement"]
    assert nds["ok"] is True
    assert nds["bounded"] is True
    assert nds["before"] == nds["after"]
    assert nds["wallet_db_unchanged"] is True
    assert nds["observation_seconds"] >= nds["wait_seconds"]
    assert nds["after"]["transfer_count"] == 1
    assert nds["after"]["bank_credit_history"]["exchange_credit_count"] == 1
    assert nds["after"]["bank_credit_history"]["exchange_credit_amounts"] == ["TESTKUDOS:2"]
    assert nds["after"]["merchant_orders"]["order_count"] == 2
    assert nds["after"]["pay_statuses"].get("200") == 2

    refresh = restored["refresh_observation"]
    refresh_entries = [
        entry
        for entry in refresh["wallet_transaction_types"]
        if entry["type"] == "refresh"
    ]
    assert refresh["refresh_transaction_count"] == len(refresh_entries)
    assert refresh["refresh_attempted"] is bool(refresh_entries)
    assert refresh["refresh_transactions"] == refresh_entries
    assert refresh["refresh_done_count"] == sum(
        1 for entry in refresh_entries if entry["major"] == "done"
    )
    assert refresh["refresh_pending_count"] == sum(
        1 for entry in refresh_entries if entry["major"] in {"pending", "suspended"}
    )
    assert refresh["pending_refresh_present"] is (
        refresh["refresh_pending_count"] > 0
        or refresh["balance"]["pending_incoming"] != "TESTKUDOS:0"
        or refresh["balance"]["pending_outgoing"] != "TESTKUDOS:0"
    )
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
    assert refresh["balance"]["available"] == "TESTKUDOS:1"
    assert refresh["balance"]["pending_incoming"] == "TESTKUDOS:0"
    assert refresh["balance"]["pending_outgoing"] == "TESTKUDOS:0"

    final_state = restored["final_state"]
    assert final_state["ok"] is True
    assert final_state["merchant_private_exact_order_set_matches"] is True
    assert final_state["wallet_transaction_order_matches"] == {
        "scenario_1": True,
        "scenario_2": True,
    }
    assert final_state["payment_tasks_cleared"] is True
    assert final_state["wallet_db"]["purchase_status_counts"] == {"Done": 2}
    assert final_state["wallet_balance"]["available"] == "TESTKUDOS:1"
    assert final_state["wallet_balance"]["pending_outgoing"] == "TESTKUDOS:0"
    assert final_state["wallet_transactions"]["payment_transaction_count"] == 2
    assert final_state["wallet_transactions"]["done_payment_count"] == 2
    assert isinstance(restored["timeline"], list) and restored["timeline"]
    timeline_events = [entry["event"] for entry in restored["timeline"]]
    for event in (
        "same_two_t04_pending_orders_claimed_balance_pending_two",
        "scenario_2_transaction_suspended_before_scenario_1_restore",
        "scenario_1_seller_exchange_access_restored_buyer_unrestricted",
        "scenario_1_same_pending_transaction_retry_triggered",
        "scenario_1_same_pending_order_paid_once_no_settlement_yet",
        "scenario_2_seller_exchange_access_restored_buyer_restriction_preserved",
        "scenario_2_same_suspended_transaction_resumed",
        "scenario_2_same_suspended_order_paid_once_both_orders_paid_no_settlement_yet",
        "buyer_restriction_preserved_and_seller_exchange_access_restored_by_active_probes",
        "bounded_wait_confirms_no_second_charge_or_extra_order",
        "both_paid_orders_settled_once_with_single_transfer_and_bank_credit",
        "bounded_wait_confirms_no_duplicate_transfer_bank_credit_or_deposit",
        "refresh_observed_separately_from_payment",
        "same_two_orders_paid_once_settled_once_no_second_charge_or_double_settlement",
    ):
        assert event in timeline_events
    assert [entry["elapsed_seconds"] for entry in restored["timeline"]] == sorted(
        entry["elapsed_seconds"] for entry in restored["timeline"]
    )

    assert components["exchange"]["keys"]["denomination_count"] > 0
    assert components["tls"]["distinct_sni_leaf_certificates"] is True
    assert components["isolation"]["flags"]["probes_while_services_running"] is True
    assert all(components["cleanup"]["flags"].values())
