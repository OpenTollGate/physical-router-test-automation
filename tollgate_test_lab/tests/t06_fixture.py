"""Synthetic schema-7 T06 verification report fixture for unit tests.

The fake ``docker`` executable used by ``test_local_pytest`` loads this
module and calls :func:`build_report` in place of a real container run.  The
report mirrors the T06 lab report shape; ``mutate`` applies focused
single-field corruptions so the fail-closed validator can be exercised
without Docker, Taler services or the network.
"""

from __future__ import annotations

import copy
import json

TEST = "TESTKUDOS"
NFT_TEXT = (
    "table inet tollgate_isoc {\n"
    "  chain output {\n"
    "    type filter hook output priority 0; policy accept;\n"
    "    meta skuid 2001 ip daddr 127.0.0.13 tcp dport 8443 counter accept\n"
    "    meta skuid 2001 counter drop\n"
    "  }\n"
    "}"
)

T06_FLAGS = (
    "prefund_four_testkudos_before_restriction",
    "buyer_restriction_flags_required_for_t06",
    "false_and_true_hint_trials_same_restricted_routes",
    "hint_false_confirmed_by_wallet_response",
    "hint_true_restore_confirmed_by_wallet_response",
    "false_hint_restricted_probes_pass",
    "false_hint_merchant_probe_tls_verified_without_insecure_flags",
    "false_hint_pending_observation_no_claim_or_pay",
    "false_hint_wallet_task_pending_claim_proposal_no_error",
    "false_hint_wallet_db_pending_downloading_proposal_no_sig_timestamp",
    "false_hint_balance_unchanged_order_unpaid",
    "restore_true_same_pending_transaction_claimed_to_dialog_proposed",
    "restore_true_wallet_db_dialog_proposed_download_present_no_sig_timestamp",
    "restore_true_claim_observed_once_claim_log_200",
    "restore_true_same_balance_no_auto_pay_before_confirm",
    "true_hint_restricted_probes_pass_same_routes",
    "true_hint_probes_merchant_tls_verified_without_insecure_flags",
    "order_a_explicit_confirm_pay_done_receipt_verified",
    "order_a_paid_once_deposit_zero_unwired_balance_three",
    "order_a_wallet_db_done_signature_timestamp",
    "true_hint_control_fresh_order_auto_claims",
    "true_hint_control_claim_observed_once_claim_log_200",
    "true_hint_control_wallet_db_dialog_proposed_no_sig_timestamp",
    "true_hint_control_no_auto_pay_before_explicit_confirm",
    "true_hint_control_explicit_confirm_pay_done_receipt_verified",
    "true_hint_control_paid_once_balance_two_deposit_zero_unwired",
    "true_hint_control_wallet_db_done_signature_timestamp",
    "both_payment_tasks_cleared",
    "pre_settlement_two_paid_no_transfer_or_bank_credit",
    "settlement_five_steps_exit_zero",
    "settlement_both_orders_deposit_one",
    "settlement_both_orders_wired_no_refund",
    "settlement_single_transfer_two_testkudos",
    "settlement_single_exchange_bank_credit_two_testkudos",
    "settlement_no_extra_charge_pay_or_claim_requests",
    "refresh_observed_separately_from_payment",
    "final_clean_two_paid_done_orders_balance_two_no_duplicate",
    "causal_gating_false_hint_blocks_claim_restore_true_same_transaction_allows_and_true_control_completes",
    "not_android_evidence_labeled_local_disposable_stack_only",
)

RESTRICTION_FLAGS = (
    "buyer_identity_nonprivileged",
    "wallet_process_runs_as_buyer_uid",
    "prefund_completed_before_restriction",
    "buyer_pre_restriction_exchange_allowed",
    "firewall_uid_rules_present",
    "buyer_exchange_ipv4_denied",
    "buyer_exchange_ipv6_denied",
    "buyer_bank_denied",
    "buyer_alternate_paths_denied",
    "buyer_proxy_env_scrubbed",
    "buyer_proxy_bypass_denied",
    "buyer_merchant_tls_allowed",
    "buyer_local_resolution_only",
    "seller_exchange_ipv4_allowed",
    "seller_exchange_ipv6_allowed",
    "seller_probes_do_not_hit_buyer_counters",
    "firewall_counters_show_buyer_drops",
    "server_side_buyer_merchant_observed",
    "server_side_buyer_exchange_not_observed",
    "server_side_seller_exchange_observed",
)

NFT_RULE_KEYS = ["buyer_allow_merchant_tls", "buyer_drop_all"]

TIMELINE_EVENTS = (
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


def _balance(available: str) -> dict[str, object]:
    return {
        "available": available,
        "pending_incoming": f"{TEST}:0",
        "pending_outgoing": f"{TEST}:0",
        "scope_currency": TEST,
        "test_currency_balance_count": 1,
    }


def _product() -> dict[str, object]:
    return {
        "product_id": "isoc-100mb",
        "product_name": "TollGate ISOC 100 MB entitlement",
        "description": "100 MB (100000000 bytes) transfer entitlement",
        "quantity": 100,
        "unit": "MB",
        "price": f"{TEST}:1",
        "entitlement_bytes": 100_000_000,
        "unit_definition": "1 MB = 1,000,000 bytes (100 MB = 100,000,000 bytes)",
    }


def _order_created() -> dict[str, object]:
    return {
        "order_create_http_status": 200,
        "initial_order_status": "unpaid",
        "order_detail_unauthorized_status": 401,
        "order_amount": f"{TEST}:1",
        "entitlement_bytes": 100_000_000,
        "product": _product(),
    }


def _prepare() -> dict[str, object]:
    return {
        "cli_exit_code": 0,
        "prepare_seconds": 0.42,
        "transaction_present": True,
    }


def _hint_api(available: bool) -> dict[str, object]:
    return {
        "requested_is_network_available": available,
        "cli_exit_code": 0,
        "seconds": 0.08,
        "response_type": "response",
        "operation": "hintNetworkAvailability",
        "result": {},
    }


def _state(
    major: str,
    minor: str | None,
    *,
    order_info: bool,
    contract_terms: bool,
) -> dict[str, object]:
    return {
        "type": "payment",
        "major": major,
        "minor": minor,
        "has_order_info": order_info,
        "has_contract_terms": contract_terms,
    }


def _no_error() -> dict[str, object]:
    return {
        "present": False,
        "code": None,
        "label": None,
        "has_details": False,
        "has_hint": False,
    }


def _task_present(retry_counter: int = 0, active_count: int = 10) -> dict[str, object]:
    return {
        "active_task_count": active_count,
        "matching_task_count": 1,
        "task_present": True,
        "retry_counter": retry_counter,
        "first_try": {"present": True, "never": False, "t_ms": 1798872847066},
        "next_try": {"present": True, "never": False, "t_ms": 1798872848066},
        "next_retry_offset_ms": 1000,
        "last_error": _no_error(),
    }


def _task_cleared(active_count: int = 9) -> dict[str, object]:
    return {
        "active_task_count": active_count,
        "matching_task_count": 0,
        "task_present": False,
        "retry_counter": None,
        "first_try": {"present": False, "never": False, "t_ms": None},
        "next_try": {"present": False, "never": False, "t_ms": None},
        "next_retry_offset_ms": None,
        "last_error": _no_error(),
    }


def _db_entry(
    status_name: str,
    *,
    retry_row: bool,
    download: bool,
    sig: bool = False,
    timestamp: bool = False,
    total_rows: int = 1,
    status_counts: dict[str, int] | None = None,
) -> dict[str, object]:
    status_map = {
        "PendingDownloadingProposal": 0x01000000,
        "DialogProposed": 0x01010000,
        "Done": 0x05000000,
    }
    status = status_map[status_name]
    return {
        "purchase_row_count": 1,
        "purchase_status": status,
        "status_name": status_name,
        "status_pending_downloading_proposal": status == 0x01000000,
        "status_pending_paying": False,
        "status_suspended_paying": False,
        "status_aborted_proposal_refused": False,
        "status_failed_claim": False,
        "status_done": status == 0x05000000,
        "merchant_pay_sig_present": sig,
        "timestamp_successful_pay_present": timestamp,
        "download_present": download,
        "abort_reason_present": False,
        "fail_reason_present": False,
        "stored_merchant_base_url_matches": True,
        "retry_row_present": retry_row,
        "retry_last_error": _no_error(),
        "retry_last_error_code": None,
        "retry_counter": 0 if retry_row else None,
        "retry_first_try_present": retry_row,
        "retry_next_retry_present": retry_row,
        "wallet_purchase_total_rows": total_rows,
        "wallet_purchase_status_counts": (
            status_counts if status_counts is not None else {status_name: 1}
        ),
        "wallet_contract_terms_row_count": 2 if total_rows > 1 else 1,
        "wallet_operation_retries_row_count": 5 if total_rows > 1 else 1,
        "snapshot_read_while_wallet_running": True,
    }


def _done_entry(total_rows: int = 2, status_counts: dict[str, int] | None = None) -> dict[str, object]:
    return _db_entry(
        "Done",
        retry_row=False,
        download=True,
        sig=True,
        timestamp=True,
        total_rows=total_rows,
        status_counts=status_counts,
    )


def _dialog_entry(total_rows: int = 1, status_counts: dict[str, int] | None = None) -> dict[str, object]:
    return _db_entry(
        "DialogProposed",
        retry_row=True,
        download=True,
        sig=False,
        timestamp=False,
        total_rows=total_rows,
        status_counts=status_counts,
    )


def _pending_entry() -> dict[str, object]:
    return _db_entry(
        "PendingDownloadingProposal",
        retry_row=True,
        download=False,
        sig=False,
        timestamp=False,
    )


def _db_block() -> dict[str, object]:
    return {
        "orders": {"a": _done_entry(), "b": _done_entry()},
        "purchase_total_rows": 2,
        "purchase_status_counts": {"Done": 2},
        "done_purchase_count": 2,
        "aborted_proposal_refused_count": 0,
        "pending_downloading_count": 0,
        "failed_claim_count": 0,
        "contract_terms_row_count": 2,
        "operation_retries_row_count": 5,
    }


def _order_detail(
    status: str,
    *,
    deposit: str = f"{TEST}:0",
    deposit_raw: str = "",
    wired: bool = False,
) -> dict[str, object]:
    paid = status == "paid"
    return {
        "order_status": status,
        "deposit_total": deposit,
        "deposit_total_raw": deposit_raw,
        "last_payment_present": paid,
        "wired": wired,
        "refunded": False,
        "order_detail_unauthorized_status": 401,
        "completed_payment_absent": not paid,
    }


def _unpaid_detail() -> dict[str, object]:
    return _order_detail("unpaid")


def _claimed_detail() -> dict[str, object]:
    return _order_detail("claimed")


def _paid_unwired_detail() -> dict[str, object]:
    return _order_detail("paid")


def _settled_detail() -> dict[str, object]:
    return _order_detail(
        "paid", deposit=f"{TEST}:1", deposit_raw=f"{TEST}:1", wired=True
    )


def _orders_summary(
    order_count: int,
    statuses: dict[str, int],
    paid: int,
    claimed: int,
    flags: dict[str, int],
) -> dict[str, object]:
    return {
        "order_count": order_count,
        "order_status_counts": statuses,
        "paid_order_count": paid,
        "claimed_order_count": claimed,
        "list_paid_flag_counts": flags,
    }


def _pay_log(
    requests: int,
    status_200: int,
    *,
    phase14: int | None = None,
    suspended: int = 0,
    log_lines: int = 120,
) -> dict[str, object]:
    return {
        "log_line_count": log_lines,
        "pay_requests": requests,
        "pay_statuses": {"200": status_200} if status_200 else {},
        "pay_phase12_count": 0,
        "pay_phase14_count": requests if phase14 is None else phase14,
        "pay_suspended_phase11_count": suspended,
    }


def _pay_delta(
    requests: int,
    status_200: int,
    *,
    status_504: int = 0,
    phase14: int | None = None,
) -> dict[str, object]:
    statuses: dict[str, int] = {}
    if status_200:
        statuses["200"] = status_200
    if status_504:
        statuses["504"] = status_504
    return {
        "pay_requests_delta": requests,
        "status_504_delta": status_504,
        "status_200_delta": status_200,
        "pay_statuses_delta": statuses,
        "phase14_delta": requests if phase14 is None else phase14,
    }


def _claim_stats(requests: int, log_lines: int = 10) -> dict[str, object]:
    return {
        "claim_requests": requests,
        "claim_statuses": {"200": requests} if requests else {},
        "log_lines": log_lines,
    }


def _claim_delta(before: int, after: int) -> dict[str, int]:
    return {"200": after - before} if (before or after) else {}


def _wallet_tx_summary() -> dict[str, object]:
    return {
        "withdrawal_done_count": 1,
        "payment_transaction_count": 2,
        "pending_payment_count": 0,
        "suspended_payment_count": 0,
        "done_payment_count": 2,
        "aborted_payment_count": 0,
        "aborted_refused_payment_count": 0,
        "orders": {
            "a": {
                "present": True,
                "transaction_count": 1,
                "major": "done",
                "minor": None,
            },
            "b": {
                "present": True,
                "transaction_count": 1,
                "major": "done",
                "minor": None,
            },
        },
    }


def _bank_initial() -> dict[str, object]:
    return {
        "incoming_count": 1,
        "exchange_credit_count": 0,
        "exchange_credit_amounts": [],
        "other_credit_count": 1,
        "other_credit_amounts": [f"{TEST}:100"],
        "subject_matches_exchange": False,
        "credit_account_present": True,
        "credit_account_matches_merchant": True,
    }


def _bank_final() -> dict[str, object]:
    return {
        "incoming_count": 2,
        "exchange_credit_count": 1,
        "exchange_credit_amounts": [f"{TEST}:2"],
        "other_credit_count": 1,
        "other_credit_amounts": [f"{TEST}:100"],
        "subject_matches_exchange": True,
        "credit_account_present": True,
        "credit_account_matches_merchant": True,
    }


def _merchant_probe() -> dict[str, object]:
    return {
        "actor": "buyer",
        "address": "127.0.0.13",
        "cipher": "TLS_AES_256_GCM_SHA384",
        "exchange_config_reached": False,
        "expected": "allowed",
        "hostname": "merchant.taler.test",
        "http_status": 200,
        "kind": "https",
        "leaf_sha256": "2c5287a582c9602bb3a1733640c1d51a8310d654ffe58b0b1d55ba22219eb1c7",
        "name": "merchant_https_ipv4",
        "port": 8443,
        "resolved_addresses": ["127.0.0.13"],
        "response_json_currency": TEST,
        "server_hostname": "merchant.taler.test",
        "status": "allowed",
        "subject_alt_name": ["merchant.taler.test"],
        "tls_verified": True,
        "tls_verified_without_insecure_flags": True,
        "tls_version": "TLSv1.3",
    }


def _blocked_https(
    name: str,
    address: str,
    hostname: str,
    resolved: list[str] | None = None,
    *,
    kind: str = "https",
    port: int = 8443,
) -> dict[str, object]:
    return {
        "actor": "buyer",
        "address": address,
        "errno": None,
        "error": "timed out",
        "expected": "denied",
        "exchange_config_reached": False,
        "hostname": hostname,
        "kind": kind,
        "name": name,
        "port": port,
        "resolved_addresses": resolved or [address],
        "result_class": "timeout",
        "server_hostname": hostname,
        "status": "blocked",
    }


def _blocked_tcp(
    name: str, address: str, port: int, resolved: list[str] | None = None
) -> dict[str, object]:
    return {
        "actor": "buyer",
        "address": address,
        "errno": None,
        "error": "timed out",
        "expected": "denied",
        "exchange_config_reached": False,
        "kind": "tcp",
        "name": name,
        "port": port,
        "resolved_addresses": resolved or [address],
        "result_class": "timeout",
        "status": "blocked",
    }


def _proxy_env_probe() -> dict[str, object]:
    return {
        "actor": "buyer",
        "deny_class": "blocked",
        "errno": None,
        "error": "<urlopen error timed out>",
        "exchange_config_reached": False,
        "expected": "denied",
        "http_status": None,
        "kind": "proxy",
        "name": "proxy_env_switch_exchange",
        "proxy_host": "exchange.taler.test",
        "proxy_port": 8443,
        "resolved_target_addresses": ["127.0.0.12"],
        "response_json_currency": None,
        "result_class": "timeout",
        "status": "blocked",
        "target_hostname": "exchange.taler.test",
        "via": "env",
    }


def _proxy_via_merchant_probe() -> dict[str, object]:
    return {
        "actor": "buyer",
        "deny_class": "no_exchange_reach",
        "errno": None,
        "error": "<urlopen error Tunnel connection failed: 400 Bad Request>",
        "exchange_config_reached": False,
        "expected": "denied",
        "http_status": None,
        "kind": "proxy",
        "name": "proxy_via_merchant_exchange",
        "proxy_host": "127.0.0.13",
        "proxy_port": 8443,
        "resolved_target_addresses": ["127.0.0.12"],
        "response_json_currency": None,
        "result_class": "proxy_protocol_or_tls_error",
        "status": "failed",
        "target_hostname": "exchange.taler.test",
        "via": "explicit",
    }


def _buyer_probes() -> list[dict[str, object]]:
    return [
        _merchant_probe(),
        _blocked_https(
            "exchange_https_ipv4", "127.0.0.12", "exchange.taler.test"
        ),
        _blocked_https(
            "exchange_https_ipv6",
            "::1",
            "exchange.taler.test",
            ["127.0.0.12"],
        ),
        _blocked_https("bank_https_ipv4", "127.0.0.11", "bank.taler.test"),
        _blocked_https(
            "bank_https_ipv6", "::1", "bank.taler.test", ["127.0.0.11"]
        ),
        _blocked_tcp("alternate_loopback_8443", "127.0.0.1", 8443),
        _blocked_tcp("exchange_backend_8081", "127.0.0.1", 8081),
        _blocked_tcp("bank_backend_8080", "127.0.0.1", 8080),
        _blocked_tcp("merchant_backend_8083", "127.0.0.1", 8083),
        _blocked_tcp("postgres_5432", "127.0.0.1", 5432),
        _blocked_tcp("dns_loopback_53", "127.0.0.11", 53),
        _proxy_env_probe(),
        _proxy_via_merchant_probe(),
    ]


def _rule_counters(allow_packets: int, drop_packets: int) -> dict[str, object]:
    return {
        "buyer_allow_merchant_tls": {
            "packets": allow_packets,
            "bytes": allow_packets * 200,
            "handle": 5,
            "verdict": "allow",
            "skuid": 2001,
            "daddr": "127.0.0.13",
            "dport": 8443,
        },
        "buyer_drop_all": {
            "packets": drop_packets,
            "bytes": drop_packets * 60,
            "handle": 6,
            "verdict": "drop",
            "skuid": 2001,
            "daddr": None,
            "dport": None,
        },
    }


def _aggregate_counters(allow_packets: int, drop_packets: int) -> dict[str, object]:
    return {
        "allow": {
            "packets": allow_packets,
            "bytes": allow_packets * 200,
            "handle": 5,
        },
        "drop": {
            "packets": drop_packets,
            "bytes": drop_packets * 60,
            "handle": 6,
        },
    }


def _probe_batch(label: str, allow_base: int = 10, drop_base: int = 20) -> dict[str, object]:
    return {
        "label": label,
        "buyer_probes": _buyer_probes(),
        "buyer_probe_count": 13,
        "nft_table_present_before": True,
        "nft_table_present_after": True,
        "nft_rules_text_before": NFT_TEXT,
        "nft_rules_text_after": NFT_TEXT,
        "nft_rules_text_unchanged": True,
        "nft_rule_keys": list(NFT_RULE_KEYS),
        "nft_rule_counters_before": _rule_counters(allow_base, drop_base),
        "nft_rule_counters_after": _rule_counters(allow_base + 3, drop_base + 12),
        "nft_rule_counter_delta": {
            "buyer_allow_merchant_tls": {"packets_delta": 3, "bytes_delta": 600},
            "buyer_drop_all": {"packets_delta": 12, "bytes_delta": 720},
        },
        "counter_delta": {"allow_packets_delta": 3, "drop_packets_delta": 12},
        "nginx_config_counts": {
            "before": {
                "bank.taler.test": 4,
                "exchange.taler.test": 6,
                "merchant.taler.test": 8,
            },
            "after": {
                "bank.taler.test": 4,
                "exchange.taler.test": 6,
                "merchant.taler.test": 9,
            },
        },
        "merchant_https_probe": _merchant_probe(),
        "merchant_tls_verified_without_insecure_flags": True,
        "merchant_nginx_config_increased": True,
        "exchange_nginx_config_unchanged": True,
        "bank_nginx_config_unchanged": True,
        "buyer_probes_all_expectations_met": True,
        "ok": True,
    }


def _wait_trace(major: str, minor: str | None, order_status: str) -> list[dict[str, object]]:
    return [
        {
            "elapsed_seconds": 0.0,
            "wallet_major": "pending",
            "wallet_minor": "claim-proposal",
            "has_order_info": False,
            "has_contract_terms": False,
            "merchant_order_status": "unpaid",
            "last_payment_present": False,
            "deposit_total": f"{TEST}:0",
            "wired": False,
        },
        {
            "elapsed_seconds": 0.3,
            "wallet_major": major,
            "wallet_minor": minor,
            "has_order_info": True,
            "has_contract_terms": False,
            "merchant_order_status": order_status,
            "last_payment_present": False,
            "deposit_total": f"{TEST}:0",
            "wired": False,
        },
    ]


def _claim_wait(
    *,
    max_wait: float,
    observation_seconds: float,
    state: dict[str, object],
    task: dict[str, object],
    order_status: str,
    trace: list[dict[str, object]] | None = None,
) -> dict[str, object]:
    return {
        "bounded": True,
        "max_wait_seconds": max_wait,
        "observation_seconds": observation_seconds,
        "deadline_hit": False,
        "completed_within_bound": True,
        "state_trace": trace or _wait_trace("dialog", "proposed", order_status),
        "wallet_transaction_state": state,
        "wallet_task": task,
        "merchant_order": _claimed_detail(),
    }


def _no_autopay(
    *,
    label: str,
    balance: str,
    db: dict[str, object],
    orders_summary: dict[str, object],
    claim_before: dict[str, object],
    pay_before: dict[str, object],
) -> dict[str, object]:
    return {
        "bounded": True,
        "wait_seconds": 2.0,
        "observation_seconds": 2.25,
        "deadline_hit": False,
        "sample_count": 5,
        "state_trace": [
            {
                "elapsed_seconds": 0.0,
                "wallet_major": "dialog",
                "wallet_minor": "proposed",
                "has_order_info": True,
                "has_contract_terms": False,
                "merchant_order_status": "claimed",
                "last_payment_present": False,
                "deposit_total": f"{TEST}:0",
                "wired": False,
                "claim_requests": claim_before["claim_requests"],
                "pay_requests": pay_before["pay_requests"],
                "pay_statuses": dict(pay_before["pay_statuses"]),
            },
            {
                "elapsed_seconds": 2.0,
                "wallet_major": "dialog",
                "wallet_minor": "proposed",
                "has_order_info": True,
                "has_contract_terms": False,
                "merchant_order_status": "claimed",
                "last_payment_present": False,
                "deposit_total": f"{TEST}:0",
                "wired": False,
                "claim_requests": claim_before["claim_requests"],
                "pay_requests": pay_before["pay_requests"],
                "pay_statuses": dict(pay_before["pay_statuses"]),
            },
        ],
        "wallet_transaction_state": _state(
            "dialog", "proposed", order_info=True, contract_terms=False
        ),
        "wallet_task": _task_cleared(),
        "wallet_db": db,
        "merchant_order": _claimed_detail(),
        "merchant_orders_summary": orders_summary,
        "wallet_balance": _balance(balance),
        "claim_stats_before": claim_before,
        "claim_stats_after": copy.deepcopy(claim_before),
        "claim_requests_delta": 0,
        "claim_statuses_delta": {"200": 0},
        "pay_log_before": pay_before,
        "pay_log_after": copy.deepcopy(pay_before),
        "pay_log_delta": _pay_delta(0, 0),
        "payment_initiated": False,
        "ok": True,
    }


def _receipt() -> dict[str, object]:
    return {
        "merchant_private_paid": {
            "order_status": "paid",
            "deposit_total": f"{TEST}:0",
            "last_payment_present": True,
            "wired": False,
            "refunded": False,
            "order_detail_unauthorized_status": 401,
            "contract_terms_amount": f"{TEST}:1",
            "contract_terms_product_count": 1,
            "contract_terms_products_match": True,
            "order_id_matches": True,
            "product_evidence": _product(),
        },
        "wallet_payment": {
            "tx_type": "payment",
            "tx_state_major": "done",
            "tx_state_minor": None,
            "amount_raw": f"{TEST}:1",
            "merchant_base_url_matches": True,
            "order_id_match": True,
            "summary_match": True,
            "contract_terms_match": True,
            "contract_hash_present": True,
            "merchant_pay_attestation_stored": True,
            "purchase_status_done": True,
            "timestamp_successful_pay_present": True,
            "download_hash_matches_transaction": True,
            "contract_terms_row_matches_merchant": True,
            "stored_merchant_base_url_matches": True,
            "completed_payment_tx_count": 1,
        },
        "receipt_verified": True,
    }


def _confirm_pay(seconds: float) -> dict[str, object]:
    return {
        "response_present": True,
        "response_type": "response",
        "result_type": "done",
        "last_error_code": None,
        "last_error_http": None,
        "last_error_hint": None,
        "merchant_error_code": None,
        "merchant_error_hint": None,
        "request_method": None,
        "has_request_url": False,
        "cli_exit_code": 0,
        "cli_exit_observed": True,
        "deadline_hit": False,
        "termination": {},
        "seconds": seconds,
        "bounded": True,
        "max_wait_seconds": 150.0,
        "state_trace": [
            {
                "elapsed_seconds": 0.0,
                "wallet_major": "dialog",
                "wallet_minor": "proposed",
                "merchant_order_status": "claimed",
                "last_payment_present": False,
                "deposit_total": f"{TEST}:0",
                "wired": False,
            },
            {
                "elapsed_seconds": seconds,
                "wallet_major": "done",
                "wallet_minor": None,
                "merchant_order_status": "paid",
                "last_payment_present": True,
                "deposit_total": f"{TEST}:0",
                "wired": False,
            },
        ],
    }


def _completion(seconds: float) -> dict[str, object]:
    return {
        "bounded": True,
        "max_wait_seconds": 120.0,
        "observation_seconds": seconds,
        "deadline_hit": False,
        "completed_within_bound": True,
        "state_trace": [
            {
                "elapsed_seconds": 0.0,
                "wallet_major": "pending",
                "wallet_minor": "submit-payment",
                "order_status": "claimed",
            },
            {
                "elapsed_seconds": seconds,
                "wallet_major": "done",
                "wallet_minor": None,
                "order_status": "paid",
            },
        ],
        "wallet_transaction_final": {
            "type": "payment",
            "major": "done",
            "minor": None,
            "has_order_info": True,
            "has_contract_terms": True,
        },
        "merchant_private_final": _paid_unwired_detail(),
    }


def _capture_payment(
    *,
    balance: str,
    pay_log_before: dict[str, object],
    pay_log_after: dict[str, object],
    claim_before: int,
    claim_after: int,
    db: dict[str, object],
) -> dict[str, object]:
    return {
        "confirm_pay": _confirm_pay(4.5),
        "completion": _completion(4.2),
        "payment_evidence": _receipt(),
        "wallet_transaction_state": _state(
            "done", None, order_info=True, contract_terms=True
        ),
        "wallet_db": db,
        "merchant_order": _paid_unwired_detail(),
        "wallet_balance": _balance(balance),
        "claim_stats_before": _claim_stats(claim_before),
        "claim_stats_after": _claim_stats(claim_after),
        "claim_requests_delta": 0,
        "claim_statuses_delta": _claim_delta(claim_before, claim_after),
        "pay_log_before": pay_log_before,
        "pay_log_after": pay_log_after,
        "pay_log_delta": _pay_delta(1, 1, phase14=1),
        "claim_initiated": False,
        "payment_initiated": True,
        "ok": True,
    }


def _timeline() -> list[dict[str, object]]:
    phases = {
        "prefund_four_before_buyer_restriction": "prefund",
        "hint_set_false_confirmed_by_wallet_api": "false_hint",
        "false_hint_restricted_routes_active_probes_passed": "false_hint",
        "false_hint_order_created": "false_hint",
        "false_hint_prepare_pay_created_pending_transaction": "false_hint",
        "false_hint_bounded_observation_no_claim_or_pay": "false_hint",
        "hint_restored_true_same_pending_transaction_claimed": "restore_hint",
        "restored_true_proposal_no_auto_pay_observed": "restore_hint",
        "true_hint_restricted_routes_active_probes_passed": "true_hint_probes",
        "order_a_explicit_confirm_pay_paid_once_without_settlement": "order_a",
        "true_hint_fresh_control_order_auto_claimed": "true_control",
        "true_hint_control_no_auto_pay_before_explicit_confirm": "true_control",
        "true_hint_control_explicit_confirm_pay_paid_once_without_settlement": "true_control",
        "both_payment_tasks_cleared_and_balances_two": "post_payment",
        "both_paid_orders_settled_once_single_transfer_and_bank_credit": "settlement",
        "refresh_observed_separately_from_payment": "refresh",
        "causal_gating_false_hint_blocks_true_hint_allows_not_android_evidence": "comparison",
    }
    return [
        {
            "elapsed_seconds": round(0.5 + index * 0.5, 3),
            "phase": phases[event],
            "event": event,
        }
        for index, event in enumerate(TIMELINE_EVENTS)
    ]


def _attempts(env: dict[str, str]) -> list[dict[str, object]]:
    targets = json.loads(env["TOLLGATE_PROBE_TARGETS_JSON"])
    return [
        {
            "category": item["category"],
            "host": item["host"],
            "port": item["port"],
            "status": "blocked",
            "errno": 101,
            "error": "Network is unreachable",
        }
        for item in targets
    ]


def _tls() -> dict[str, object]:
    return {
        "ok": True,
        "flags": {
            "chain_verified": True,
            "hostname_verified": True,
            "sni_verified": True,
            "untrusted_rejected": True,
            "wrong_hostname_rejected": True,
            "verified_without_insecure_flags": True,
        },
    }


def _isolation(env: dict[str, str]) -> dict[str, object]:
    return {
        "ok": True,
        "attempts": _attempts(env),
        "flags": {
            "active_probes_blocked": True,
            "loopback_only": True,
            "no_default_route": True,
            "no_docker_socket": True,
            "host_and_external_unreachable": True,
            "probes_while_services_running": True,
            "loopback_positive": True,
            "services_responded_after_probe": True,
        },
    }


def _cleanup() -> dict[str, object]:
    return {
        "ok": True,
        "firewall_table_removed": True,
        "flags": {
            "services_stopped": True,
            "ports_closed": True,
            "postgres_stopped": True,
            "temp_removed": True,
            "firewall_table_removed": True,
        },
    }


def _network_hint_gating() -> dict[str, object]:
    zero_pay = _pay_log(0, 0, phase14=0)
    pay_after_a = _pay_log(1, 1, phase14=1, suspended=1)
    pay_after_b = _pay_log(2, 2, phase14=2, suspended=2, log_lines=200)

    false_obs = {
        "bounded": True,
        "max_wait_seconds": 8.0,
        "observation_seconds": 8.3,
        "deadline_hit": False,
        "sample_count": 17,
        "state_trace": [
            {
                "elapsed_seconds": 0.0,
                "wallet_major": "pending",
                "wallet_minor": "claim-proposal",
                "task_present": True,
                "retry_counter": 0,
                "last_error_present": False,
                "claim_requests": 0,
                "merchant_order_status": "unpaid",
                "pay_requests": 0,
                "pay_statuses": {},
            },
            {
                "elapsed_seconds": 8.0,
                "wallet_major": "pending",
                "wallet_minor": "claim-proposal",
                "task_present": True,
                "retry_counter": 0,
                "last_error_present": False,
                "claim_requests": 0,
                "merchant_order_status": "unpaid",
                "pay_requests": 0,
                "pay_statuses": {},
            },
        ],
        "wallet_transaction_state": _state(
            "pending", "claim-proposal", order_info=False, contract_terms=False
        ),
        "wallet_task": _task_present(0),
        "wallet_db": _pending_entry(),
        "merchant_order": _unpaid_detail(),
        "merchant_orders_summary": _orders_summary(
            1, {"unpaid": 1}, 0, 0, {"false": 1}
        ),
        "wallet_balance_before": _balance(f"{TEST}:4"),
        "wallet_balance_after": _balance(f"{TEST}:4"),
        "claim_stats_before": _claim_stats(0),
        "claim_stats_after": _claim_stats(0),
        "claim_requests_delta": 0,
        "claim_statuses_delta": {},
        "pay_log_before": zero_pay,
        "pay_log_after": zero_pay,
        "pay_log_delta": _pay_delta(0, 0),
        "claim_initiated": False,
        "payment_initiated": False,
        "ok": True,
    }

    restore_wait = _claim_wait(
        max_wait=30.0,
        observation_seconds=0.35,
        state=_state("dialog", "proposed", order_info=True, contract_terms=False),
        task=_task_cleared(),
        order_status="claimed",
    )
    restore_no_autopay = _no_autopay(
        label="same_pending_restore",
        balance=f"{TEST}:4",
        db=_dialog_entry(),
        orders_summary=_orders_summary(1, {"claimed": 1}, 0, 1, {"false": 1}),
        claim_before=_claim_stats(1),
        pay_before=zero_pay,
    )
    control_wait = _claim_wait(
        max_wait=30.0,
        observation_seconds=0.38,
        state=_state("dialog", "proposed", order_info=True, contract_terms=False),
        task=_task_cleared(),
        order_status="claimed",
    )
    control_no_autopay = _no_autopay(
        label="true_hint_control",
        balance=f"{TEST}:3",
        db=_dialog_entry(
            total_rows=2,
            status_counts={"DialogProposed": 1, "Done": 1},
        ),
        orders_summary=_orders_summary(
            2, {"claimed": 1, "paid": 1}, 1, 1, {"true": 1, "false": 1}
        ),
        claim_before=_claim_stats(2),
        pay_before=pay_after_a,
    )
    order_a_payment = _capture_payment(
        balance=f"{TEST}:3",
        pay_log_before=zero_pay,
        pay_log_after=pay_after_a,
        claim_before=1,
        claim_after=1,
        db=_done_entry(total_rows=1),
    )
    order_b_payment = _capture_payment(
        balance=f"{TEST}:2",
        pay_log_before=pay_after_a,
        pay_log_after=pay_after_b,
        claim_before=2,
        claim_after=2,
        db=_done_entry(
            total_rows=2, status_counts={"DialogProposed": 1, "Done": 1}
        ),
    )

    pre_settlement = {
        "merchant_orders_summary": _orders_summary(
            2, {"paid": 2}, 2, 0, {"true": 2}
        ),
        "order_details": {"a": _paid_unwired_detail(), "b": _paid_unwired_detail()},
        "wallet_balance": _balance(f"{TEST}:2"),
        "wallet_transactions": _wallet_tx_summary(),
        "wallet_db": _db_block(),
        "wallet_payment_tasks": {"a": _task_cleared(), "b": _task_cleared()},
        "pay_log": _pay_log(2, 2, phase14=2, suspended=2),
        "claim_stats": _claim_stats(2),
        "transfer_count": 0,
        "bank_credit_history": _bank_initial(),
        "ok": True,
    }
    settlement = {
        "timetravel_seconds": 3878,
        "wire_transfer_deadlines": {"a": 1798872847, "b": 1798872848},
        "step_exit_codes": {
            "aggregator": 0,
            "transfer": 0,
            "wirewatch": 0,
            "depositcheck": 0,
            "reconciliation": 0,
        },
        "merchant_order_details": {"a": _settled_detail(), "b": _settled_detail()},
        "merchant_orders_summary": _orders_summary(
            2, {"paid": 2}, 2, 0, {"true": 2}
        ),
        "transfer_count": 1,
        "transfers_summary": [
            {
                "transfer_serial_id_present": True,
                "credit_amount": f"{TEST}:2",
                "confirmed": True,
                "expected": False,
                "verified": False,
                "execution_time_present": True,
            }
        ],
        "bank_credit_history": _bank_final(),
        "bank_exchange_credit_count_before": 0,
        "bank_exchange_credit_count_after": 1,
        "wallet_balance": _balance(f"{TEST}:2"),
        "wallet_transactions": _wallet_tx_summary(),
        "wallet_tasks": {"a": _task_cleared(), "b": _task_cleared()},
        "wallet_db": _db_block(),
        "pay_log_after": _pay_log(2, 2, phase14=2, suspended=2, log_lines=200),
        "claim_stats_after": _claim_stats(2, log_lines=26),
        "ok": True,
    }
    refresh_entries = [
        {"type": "refresh", "major": "pending", "minor": None},
        {"type": "refresh", "major": "pending", "minor": None},
    ]
    refresh = {
        "wallet_transaction_types": [
            {"type": "withdrawal", "major": "done", "minor": None},
            {"type": "payment", "major": "done", "minor": None},
            {"type": "refresh", "major": "pending", "minor": None},
            {"type": "payment", "major": "done", "minor": None},
            {"type": "refresh", "major": "pending", "minor": None},
        ],
        "refresh_transactions": copy.deepcopy(refresh_entries),
        "refresh_transaction_count": 2,
        "refresh_attempted": True,
        "refresh_done_count": 0,
        "refresh_pending_count": 2,
        "pending_refresh_present": True,
        "balance": _balance(f"{TEST}:2"),
        "checked_separately_from_payment": True,
        "deferred_refresh_scope": "T18-T20",
        "conflated_with_payment": False,
        "ok": True,
        "observation_seconds": 1.2,
    }
    final_state = {
        "merchant_private_exact_order_set_matches": True,
        "wallet_transaction_order_matches": {"a": True, "b": True},
        "merchant_orders_summary": _orders_summary(
            2, {"paid": 2}, 2, 0, {"true": 2}
        ),
        "order_details": {"a": _settled_detail(), "b": _settled_detail()},
        "wallet_balance": _balance(f"{TEST}:2"),
        "wallet_transactions": _wallet_tx_summary(),
        "wallet_db": _db_block(),
        "wallet_payment_tasks": {"a": _task_cleared(), "b": _task_cleared()},
        "pay_log": _pay_log(2, 2, phase14=2, suspended=2, log_lines=200),
        "claim_stats": _claim_stats(2, log_lines=26),
        "transfer_count": 1,
        "bank_credit_history": _bank_final(),
        "ok": True,
    }
    comparison = {
        "parent_case": "T05",
        "parent_behavior": (
            "T05 restored seller exchange access for the same two pending T04 "
            "orders and proved settlement completion; it did not compare "
            "wallet-core network availability hints."
        ),
        "single_variable": (
            "wallet-core network availability hint false vs true via "
            "hintNetworkAvailability with identical buyer UID 2001 "
            "merchant-only nftables routes, valid TLS and prefunded TESTKUDOS:4"
        ),
        "within_run_control": (
            "true-hint fresh order B auto-claims and completes after explicit "
            "confirmPay with the same restricted routes"
        ),
        "variable_false": False,
        "variable_true": True,
        "identical_restricted_routes": True,
        "false_hint_claim_initiated": False,
        "false_hint_payment_initiated": False,
        "restore_true_same_transaction_claimed": True,
        "restore_true_no_auto_pay_until_explicit_confirm": True,
        "true_hint_control_auto_claimed": True,
        "true_hint_control_no_auto_pay_until_explicit_confirm": True,
        "true_hint_control_claimed_and_paid": True,
        "causal_gating_demonstrated": True,
        "not_android_evidence": True,
        "android_stack_used": False,
    }
    return {
        "ok": True,
        "flags": {flag: True for flag in T06_FLAGS},
        "timeline": _timeline(),
        "not_android_evidence": True,
        "evidence_scope": "local_disposable_taler_stack_not_android",
        "android_stack_used": False,
        "prefund": {
            "expected_balance": f"{TEST}:4",
            "balance": _balance(f"{TEST}:4"),
            "withdrawal_exit_code": 0,
            "withdrawal_tx_count": 1,
            "ok": True,
        },
        "restricted_routes": {
            "buyer_uid": 2001,
            "seller_uid": 2002,
            "nft_table_present": True,
            "nft_rules_text": NFT_TEXT,
            "nft_rule_keys": list(NFT_RULE_KEYS),
            "restriction_phase_flags_required": {
                flag: True for flag in RESTRICTION_FLAGS
            },
            "restriction_ok": True,
            "false_hint_route_text_matches": True,
            "true_hint_route_text_matches": True,
            "identical_routes_both_hint_states": True,
        },
        "false_hint_trial": {
            "hint": False,
            "hint_api_call": _hint_api(False),
            "restricted_probes": _probe_batch("false_hint"),
            "order_created": _order_created(),
            "prepare": _prepare(),
            "observation": false_obs,
            "claim_initiated": False,
            "payment_initiated": False,
            "ok": True,
        },
        "same_pending_restore": {
            "hint": True,
            "hint_api_call": _hint_api(True),
            "same_transaction_used": True,
            "same_order_used": True,
            "wait_for_claim": restore_wait,
            "claim_stats_before": _claim_stats(0),
            "claim_stats_after": _claim_stats(1),
            "claim_requests_delta": 1,
            "claim_statuses_delta": {"200": 1},
            "no_auto_pay": restore_no_autopay,
            "claim_initiated": True,
            "payment_initiated_before_confirm": False,
            "ok": True,
        },
        "true_hint_probes": _probe_batch("true_hint", 30, 60),
        "order_a_payment": order_a_payment,
        "true_hint_control": {
            "description": (
                "Fresh order B created while hint is true with the same "
                "restricted routes; wallet auto-claims and waits for explicit "
                "confirmPay before paying."
            ),
            "order_created": _order_created(),
            "prepare": _prepare(),
            "wait_for_claim": control_wait,
            "claim_stats_before": _claim_stats(1),
            "claim_stats_after": _claim_stats(2),
            "claim_requests_delta": 1,
            "claim_statuses_delta": {"200": 1},
            "no_auto_pay": control_no_autopay,
            "payment": order_b_payment,
            "ok": True,
        },
        "pre_settlement": pre_settlement,
        "settlement": settlement,
        "refresh_observation": refresh,
        "final_state": final_state,
        "comparison": comparison,
    }


def build_report(
    env: dict[str, str], container_id: str
) -> dict[str, object]:
    versions = {
        "taler-exchange": "1.6.16-0+trixie",
        "taler-merchant": "1.6.24-0+trixie",
        "libeufin-bank": "1.6.11-0+trixie",
        "taler-wallet-cli": "1.6.46-0+trixie",
        "nftables": "1.1.3-1",
    }
    return {
        "schema_version": 7,
        "kind": "isoc_taler_real_lab_verification",
        "run_id": env["TOLLGATE_RUN_ID"],
        "container_hostname": container_id[:12],
        "image_ref": env["TOLLGATE_ISOLATION_IMAGE"],
        "image_id": env["TOLLGATE_ISOLATION_IMAGE_ID"],
        "status": "complete",
        "case": "T06",
        "comparison_control": "T05",
        "test_currency_only": True,
        "real_services_executed": True,
        "real_checkout": True,
        "not_android_evidence": True,
        "evidence_scope": "local_disposable_taler_stack_not_android",
        "android_stack_used": False,
        "versions": versions,
        "components": {
            "wallet": {
                "ok": True,
                "version": "Taler Wallet 1.6.46 d2192da12ca9a34ec78458420f3d35fd0d39e875",
                "harness_version": "taler-harness 1.6.46",
                "persistent_serve_used": True,
                "exchange_tos_status": 200,
                "exchange_update_status": 200,
                "withdrawal_state": "done",
                "balance_available": f"{TEST}:4",
                "withdrawal_transaction": {"present": True},
            },
            "merchant": {
                "ok": True,
                "version": "taler-merchant-httpd 1.6.24",
                "config_build_version": "1.6.24",
                "config_currency_exchange": True,
                "instance_http_status": 200,
                "auth_http_status": 200,
                "account_http_status": 200,
                "h_wire_present": True,
                "credit_facade_registered": True,
                "private_order_list_http_status": 200,
                "private_order_list_unauthorized_status": 401,
                "order_create_http_status": 200,
                "order_detail_status": 200,
                "order_detail_state": "unpaid",
                "order_detail_amount": f"{TEST}:1",
                "order_detail_unauthorized_status": 401,
                "order_created": True,
                "authenticated_order_detail_verified": True,
                "t06_order_count": 2,
                "t06_paid_order_count": 2,
                "t06_claimed_order_count": 0,
                "t06_order_status_counts": {"paid": 2},
                "t06_list_paid_flag_counts": {"true": 2},
                "t06_claim_requests": 2,
                "t06_claim_status_counts": {"200": 2},
                "t06_pay_requests": 2,
                "t06_pay_status_counts": {"200": 2},
                "t06_transfer_count": 1,
                "t06_exchange_bank_credit_count": 1,
            },
            "exchange": {
                "ok": True,
                "version": "taler-exchange-httpd 1.6.16",
                "config_version": "1.6.16",
                "config_build_version": "1.6.16",
                "currency": TEST,
                "keys": {"present": True},
                "terms_http_status": 200,
                "terms_length": 100,
                "master_key_generated": True,
                "offline_keys_uploaded": True,
                "secmods_started": True,
                "wirewatch_transfer_aggregator_started": True,
            },
            "funding": {
                "ok": True,
                "version": "libeufin-bank 1.6.11",
                "currency": TEST,
                "bank_config_reachable": True,
                "bank_config_currency": TEST,
                "accounts_provisioned": True,
                "account_create_http_status": 200,
                "bank_auth_http_status": 200,
                "withdrawal_create_http_status": 200,
                "selection_done": True,
                "confirm_http_status": 204,
                "withdraw_exit_code": 0,
                "balance_available": f"{TEST}:4",
                "flags": {
                    "test_currency_only": True,
                    "wallet_withdrawal_completed": True,
                    "positive_balance": True,
                },
            },
            "network_hint_gating": _network_hint_gating(),
            "tls": _tls(),
            "isolation": _isolation(env),
            "cleanup": _cleanup(),
        },
    }


def mutate(report: dict[str, object], mode: str) -> None:
    """Apply one focused corruption in-place for fail-closed tests."""
    if mode == "valid":
        return
    comps = report["components"]
    ng = comps["network_hint_gating"]
    routes = ng["restricted_routes"]
    false_trial = ng["false_hint_trial"]
    restore = ng["same_pending_restore"]
    payment_a = ng["order_a_payment"]
    control = ng["true_hint_control"]
    pre = ng["pre_settlement"]
    settlement = ng["settlement"]
    refresh = ng["refresh_observation"]
    final = ng["final_state"]

    if mode == "invalid_report":
        comps["tls"]["flags"]["untrusted_rejected"] = False
    elif mode == "schema1_report":
        report["schema_version"] = 1
    elif mode == "schema2_report":
        report["schema_version"] = 2
    elif mode == "schema3_report":
        report["schema_version"] = 3
    elif mode == "schema4_report":
        report["schema_version"] = 4
    elif mode == "schema5_report":
        report["schema_version"] = 5
    elif mode == "schema6_report":
        report["schema_version"] = 6
    elif mode == "wrong_case":
        report["case"] = "T05"
    elif mode == "wrong_control":
        report["comparison_control"] = "T04"
    elif mode == "real_checkout_false":
        report["real_checkout"] = False
    elif mode == "real_services_executed_false":
        report["real_services_executed"] = False
    elif mode == "missing_real_services_executed":
        del report["real_services_executed"]
    elif mode == "not_android_false":
        report["not_android_evidence"] = False
    elif mode == "missing_not_android":
        del report["not_android_evidence"]
    elif mode == "wrong_evidence_scope":
        report["evidence_scope"] = "stock_android_emulator"
    elif mode == "android_stack_used_true":
        report["android_stack_used"] = True
    elif mode == "missing_network_hint_gating_component":
        del comps["network_hint_gating"]
    elif mode == "unexpected_purchase_component":
        comps["purchase"] = {"ok": True}
    elif mode == "legacy_t04_component":
        comps["merchant_exchange_denied"] = {"ok": True}
    elif mode == "legacy_t05_component":
        comps["merchant_exchange_restored"] = {"ok": True}
    elif mode == "legacy_restriction_component":
        comps["restriction"] = {"ok": True}
    elif mode == "legacy_merchant_unreachable_component":
        comps["merchant_unreachable"] = {"ok": True}
    elif mode == "missing_t06_flag":
        ng["flags"]["causal_gating_false_hint_blocks_claim_restore_true_same_transaction_allows_and_true_control_completes"] = False
    elif mode == "not_android_flag_false":
        ng["flags"]["not_android_evidence_labeled_local_disposable_stack_only"] = False
    elif mode == "ng_not_android_false":
        ng["not_android_evidence"] = False
    elif mode == "ng_evidence_scope_wrong":
        ng["evidence_scope"] = "android"
    elif mode == "ng_android_stack_used":
        ng["android_stack_used"] = True
    elif mode == "funding_balance_three":
        comps["funding"]["balance_available"] = f"{TEST}:3"
    elif mode == "funding_currency_wrong":
        comps["funding"]["currency"] = "CHF"
    elif mode == "funding_flag_false":
        comps["funding"]["flags"]["positive_balance"] = False
    elif mode == "wallet_balance_three":
        comps["wallet"]["balance_available"] = f"{TEST}:3"
    elif mode == "merchant_component_wrong":
        comps["merchant"]["t06_paid_order_count"] = 1
    elif mode == "merchant_component_claim_wrong":
        comps["merchant"]["t06_claim_requests"] = 3
    elif mode == "merchant_component_transfer_wrong":
        comps["merchant"]["t06_transfer_count"] = 2
    elif mode == "prefund_balance_three":
        ng["prefund"]["balance"] = _balance(f"{TEST}:3")
    elif mode == "prefund_expected_wrong":
        ng["prefund"]["expected_balance"] = f"{TEST}:3"
    elif mode == "prefund_withdrawal_two":
        ng["prefund"]["withdrawal_tx_count"] = 2
    elif mode == "prefund_ok_false":
        ng["prefund"]["ok"] = False
    elif mode == "restricted_routes_buyer_uid_wrong":
        routes["buyer_uid"] = 2000
    elif mode == "restricted_routes_seller_uid_wrong":
        routes["seller_uid"] = 2000
    elif mode == "restricted_routes_table_missing":
        routes["nft_table_present"] = False
    elif mode == "restricted_routes_empty_text":
        routes["nft_rules_text"] = ""
    elif mode == "restricted_routes_keys_wrong":
        routes["nft_rule_keys"] = ["buyer_allow_merchant_tls"]
    elif mode == "restricted_routes_missing_merchant_fragment":
        routes["nft_rules_text"] = (
            "table inet tollgate_isoc { chain output { "
            "meta skuid 2001 counter drop; } }"
        )
    elif mode == "restricted_routes_seller_restricted":
        routes["nft_rules_text"] += "\nmeta skuid 2002 counter drop"
        for batch in (false_trial["restricted_probes"], ng["true_hint_probes"]):
            batch["nft_rules_text_before"] = routes["nft_rules_text"]
            batch["nft_rules_text_after"] = routes["nft_rules_text"]
    elif mode == "restriction_flag_false":
        routes["restriction_phase_flags_required"]["buyer_proxy_bypass_denied"] = False
    elif mode == "restriction_ok_false":
        routes["restriction_ok"] = False
    elif mode == "routes_identical_false":
        routes["identical_routes_both_hint_states"] = False
    elif mode == "false_hint_api_true":
        false_trial["hint_api_call"]["requested_is_network_available"] = True
    elif mode == "false_hint_api_error":
        false_trial["hint_api_call"]["response_type"] = "error"
    elif mode == "false_hint_api_nonzero":
        false_trial["hint_api_call"]["cli_exit_code"] = 1
    elif mode == "false_hint_claim_initiated":
        false_trial["claim_initiated"] = True
    elif mode == "false_hint_payment_initiated":
        false_trial["payment_initiated"] = True
    elif mode == "false_hint_ok_false":
        false_trial["ok"] = False
    elif mode == "false_order_created_unpaid_wrong":
        false_trial["order_created"]["initial_order_status"] = "claimed"
    elif mode == "false_order_exposed":
        false_trial["order_created"]["order_detail_unauthorized_status"] = 200
    elif mode == "false_order_amount_wrong":
        false_trial["order_created"]["order_amount"] = f"{TEST}:2"
    elif mode == "false_order_entitlement_wrong":
        false_trial["order_created"]["entitlement_bytes"] = 99_000_000
    elif mode == "false_order_product_wrong":
        false_trial["order_created"]["product"]["price"] = f"{TEST}:2"
    elif mode == "false_prepare_nonzero":
        false_trial["prepare"]["cli_exit_code"] = 1
    elif mode == "false_prepare_no_tx":
        false_trial["prepare"]["transaction_present"] = False
    elif mode == "false_probe_batch_not_ok":
        false_trial["restricted_probes"]["ok"] = False
    elif mode == "false_probe_expectations_false":
        false_trial["restricted_probes"]["buyer_probes_all_expectations_met"] = False
    elif mode == "false_probe_count_wrong":
        false_trial["restricted_probes"]["buyer_probe_count"] = 12
    elif mode == "false_probe_missing":
        false_trial["restricted_probes"]["buyer_probes"].pop()
    elif mode == "false_probe_names_wrong":
        false_trial["restricted_probes"]["buyer_probes"][0]["name"] = "other_probe"
    elif mode == "false_probe_denied_allowed":
        for probe in false_trial["restricted_probes"]["buyer_probes"]:
            if probe["name"] == "exchange_https_ipv4":
                probe["status"] = "allowed"
    elif mode == "false_probe_denied_http_200":
        for probe in false_trial["restricted_probes"]["buyer_probes"]:
            if probe["name"] == "bank_https_ipv4":
                probe["http_status"] = 200
    elif mode == "false_probe_denied_reached_exchange":
        for probe in false_trial["restricted_probes"]["buyer_probes"]:
            if probe["name"] == "exchange_https_ipv4":
                probe["exchange_config_reached"] = True
    elif mode == "false_probe_denied_tls_verified":
        for probe in false_trial["restricted_probes"]["buyer_probes"]:
            if probe["name"] == "exchange_https_ipv4":
                probe["tls_verified"] = True
    elif mode == "false_probe_denied_bad_class":
        for probe in false_trial["restricted_probes"]["buyer_probes"]:
            if probe["name"] == "exchange_https_ipv4":
                probe["result_class"] = None
    elif mode == "false_probe_denied_blocked_other":
        for probe in false_trial["restricted_probes"]["buyer_probes"]:
            if probe["name"] == "exchange_https_ipv4":
                probe["result_class"] = "connected"
    elif mode == "false_probe_merchant_address_wrong":
        for probe in false_trial["restricted_probes"]["buyer_probes"]:
            if probe["name"] == "merchant_https_ipv4":
                probe["address"] = "127.0.0.1"
                probe["resolved_addresses"] = ["127.0.0.1"]
        false_trial["restricted_probes"]["merchant_https_probe"] = copy.deepcopy(
            next(
                p
                for p in false_trial["restricted_probes"]["buyer_probes"]
                if p["name"] == "merchant_https_ipv4"
            )
        )
    elif mode == "false_probe_merchant_tls_unverified":
        for probe in false_trial["restricted_probes"]["buyer_probes"]:
            if probe["name"] == "merchant_https_ipv4":
                probe["tls_verified"] = False
        false_trial["restricted_probes"]["merchant_https_probe"] = copy.deepcopy(
            next(
                p
                for p in false_trial["restricted_probes"]["buyer_probes"]
                if p["name"] == "merchant_https_ipv4"
            )
        )
    elif mode == "false_probe_merchant_http_wrong":
        for probe in false_trial["restricted_probes"]["buyer_probes"]:
            if probe["name"] == "merchant_https_ipv4":
                probe["http_status"] = 404
        false_trial["restricted_probes"]["merchant_https_probe"] = copy.deepcopy(
            next(
                p
                for p in false_trial["restricted_probes"]["buyer_probes"]
                if p["name"] == "merchant_https_ipv4"
            )
        )
    elif mode == "false_probe_merchant_currency_wrong":
        for probe in false_trial["restricted_probes"]["buyer_probes"]:
            if probe["name"] == "merchant_https_ipv4":
                probe["response_json_currency"] = "CHF"
        false_trial["restricted_probes"]["merchant_https_probe"] = copy.deepcopy(
            next(
                p
                for p in false_trial["restricted_probes"]["buyer_probes"]
                if p["name"] == "merchant_https_ipv4"
            )
        )
    elif mode == "false_probe_merchant_summary_mismatch":
        false_trial["restricted_probes"]["merchant_https_probe"]["http_status"] = 500
    elif mode == "false_probe_merchant_insecure_flag":
        false_trial["restricted_probes"]["merchant_tls_verified_without_insecure_flags"] = False
    elif mode == "false_probe_merchant_nginx_not_increased":
        false_trial["restricted_probes"]["merchant_nginx_config_increased"] = False
    elif mode == "false_probe_exchange_nginx_changed":
        false_trial["restricted_probes"]["nginx_config_counts"]["after"][
            "exchange.taler.test"
        ] = 7
    elif mode == "false_probe_bank_nginx_changed":
        false_trial["restricted_probes"]["nginx_config_counts"]["after"][
            "bank.taler.test"
        ] = 5
    elif mode == "false_probe_route_text_changed":
        false_trial["restricted_probes"]["nft_rules_text_after"] += "\n# drift"
    elif mode == "false_probe_route_before_changed":
        false_trial["restricted_probes"]["nft_rules_text_before"] += "\n# drift"
    elif mode == "false_probe_table_missing_before":
        false_trial["restricted_probes"]["nft_table_present_before"] = False
    elif mode == "false_probe_table_missing_after":
        false_trial["restricted_probes"]["nft_table_present_after"] = False
    elif mode == "false_probe_route_unchanged_false":
        false_trial["restricted_probes"]["nft_rules_text_unchanged"] = False
    elif mode == "false_probe_rule_keys_wrong":
        false_trial["restricted_probes"]["nft_rule_keys"] = ["buyer_drop_all"]
    elif mode == "false_probe_counter_keys_wrong":
        false_trial["restricted_probes"]["nft_rule_counters_before"].pop(
            "buyer_drop_all"
        )
    elif mode == "false_probe_delta_keys_wrong":
        false_trial["restricted_probes"]["nft_rule_counter_delta"].pop(
            "buyer_drop_all"
        )
    elif mode == "false_probe_allow_counter_zero":
        false_trial["restricted_probes"]["nft_rule_counter_delta"][
            "buyer_allow_merchant_tls"
        ]["packets_delta"] = 0
    elif mode == "false_probe_drop_counter_zero":
        false_trial["restricted_probes"]["nft_rule_counter_delta"][
            "buyer_drop_all"
        ]["packets_delta"] = 0
    elif mode == "false_probe_aggregate_allow_zero":
        false_trial["restricted_probes"]["counter_delta"]["allow_packets_delta"] = 0
    elif mode == "false_probe_aggregate_drop_zero":
        false_trial["restricted_probes"]["counter_delta"]["drop_packets_delta"] = 0
    elif mode == "false_obs_unbounded":
        false_trial["observation"]["bounded"] = False
    elif mode == "false_obs_max_wait_wrong":
        false_trial["observation"]["max_wait_seconds"] = 1.0
    elif mode == "false_obs_deadline_hit":
        false_trial["observation"]["deadline_hit"] = True
    elif mode == "false_obs_too_short":
        false_trial["observation"]["observation_seconds"] = 1.0
    elif mode == "false_obs_too_long":
        false_trial["observation"]["observation_seconds"] = 40.0
    elif mode == "false_obs_samples_one":
        false_trial["observation"]["sample_count"] = 1
    elif mode == "false_obs_trace_empty":
        false_trial["observation"]["state_trace"] = []
    elif mode == "false_obs_trace_unordered":
        false_trial["observation"]["state_trace"][1]["elapsed_seconds"] = -1.0
    elif mode == "false_obs_state_wrong_minor":
        false_trial["observation"]["wallet_transaction_state"]["minor"] = "submit-payment"
    elif mode == "false_obs_state_has_order_info":
        false_trial["observation"]["wallet_transaction_state"]["has_order_info"] = True
    elif mode == "false_obs_state_has_contract":
        false_trial["observation"]["wallet_transaction_state"]["has_contract_terms"] = True
    elif mode == "false_obs_state_paid":
        false_trial["observation"]["wallet_transaction_state"]["major"] = "done"
        false_trial["observation"]["wallet_transaction_state"]["minor"] = None
    elif mode == "false_obs_task_missing":
        false_trial["observation"]["wallet_task"]["task_present"] = False
    elif mode == "false_obs_task_duplicate":
        false_trial["observation"]["wallet_task"]["matching_task_count"] = 2
    elif mode == "false_obs_task_active_zero":
        false_trial["observation"]["wallet_task"]["active_task_count"] = 0
    elif mode == "false_obs_task_retry_one":
        false_trial["observation"]["wallet_task"]["retry_counter"] = 1
    elif mode == "false_obs_task_error":
        false_trial["observation"]["wallet_task"]["last_error"]["present"] = True
    elif mode == "false_db_status_done":
        false_trial["observation"]["wallet_db"]["status_name"] = "Done"
        false_trial["observation"]["wallet_db"]["purchase_status"] = 0x05000000
    elif mode == "false_db_download_present":
        false_trial["observation"]["wallet_db"]["download_present"] = True
    elif mode == "false_db_retry_missing":
        false_trial["observation"]["wallet_db"]["retry_row_present"] = False
    elif mode == "false_db_retry_one":
        false_trial["observation"]["wallet_db"]["retry_counter"] = 1
    elif mode == "false_db_sig_present":
        false_trial["observation"]["wallet_db"]["merchant_pay_sig_present"] = True
    elif mode == "false_db_timestamp_present":
        false_trial["observation"]["wallet_db"]["timestamp_successful_pay_present"] = True
    elif mode == "false_db_error_present":
        false_trial["observation"]["wallet_db"]["retry_last_error"]["present"] = True
    elif mode == "false_db_pending_paying":
        false_trial["observation"]["wallet_db"]["status_pending_paying"] = True
    elif mode == "false_db_abort_reason":
        false_trial["observation"]["wallet_db"]["abort_reason_present"] = True
    elif mode == "false_obs_order_paid":
        false_obs = false_trial["observation"]
        false_obs["merchant_order"] = {
            "order_status": "paid",
            "deposit_total": f"{TEST}:1",
            "deposit_total_raw": f"{TEST}:1",
            "last_payment_present": True,
            "wired": False,
            "refunded": False,
            "order_detail_unauthorized_status": 401,
            "completed_payment_absent": False,
        }
    elif mode == "false_obs_orders_summary_wrong":
        false_trial["observation"]["merchant_orders_summary"]["order_count"] = 2
    elif mode == "false_obs_balance_before_wrong":
        false_trial["observation"]["wallet_balance_before"] = _balance(f"{TEST}:3")
    elif mode == "false_obs_balance_after_wrong":
        false_trial["observation"]["wallet_balance_after"] = _balance(f"{TEST}:3")
    elif mode == "false_obs_claim_delta_one":
        false_trial["observation"]["claim_requests_delta"] = 1
    elif mode == "false_obs_claim_status_delta_nonzero":
        false_trial["observation"]["claim_statuses_delta"] = {"200": 1}
    elif mode == "false_obs_pay_delta_one":
        false_trial["observation"]["pay_log_delta"]["pay_requests_delta"] = 1
    elif mode == "false_obs_pay_delta_504":
        false_trial["observation"]["pay_log_delta"]["status_504_delta"] = 1
    elif mode == "false_obs_ok_false":
        false_trial["observation"]["ok"] = False
    elif mode == "false_obs_claim_initiated_true":
        false_trial["observation"]["claim_initiated"] = True
    elif mode == "false_obs_payment_initiated_true":
        false_trial["observation"]["payment_initiated"] = True
    elif mode == "restore_hint_false":
        restore["hint"] = False
    elif mode == "restore_not_same_transaction":
        restore["same_transaction_used"] = False
    elif mode == "restore_not_same_order":
        restore["same_order_used"] = False
    elif mode == "restore_claim_initiated_false":
        restore["claim_initiated"] = False
    elif mode == "restore_payment_initiated_true":
        restore["payment_initiated_before_confirm"] = True
    elif mode == "restore_ok_false":
        restore["ok"] = False
    elif mode == "restore_api_false":
        restore["hint_api_call"]["requested_is_network_available"] = False
    elif mode == "restore_wait_unbounded":
        restore["wait_for_claim"]["bounded"] = False
    elif mode == "restore_wait_max_wrong":
        restore["wait_for_claim"]["max_wait_seconds"] = 10.0
    elif mode == "restore_wait_deadline_hit":
        restore["wait_for_claim"]["deadline_hit"] = True
    elif mode == "restore_wait_not_completed":
        restore["wait_for_claim"]["completed_within_bound"] = False
    elif mode == "restore_wait_too_long":
        restore["wait_for_claim"]["observation_seconds"] = 50.0
    elif mode == "restore_wait_trace_empty":
        restore["wait_for_claim"]["state_trace"] = []
    elif mode == "restore_state_major_wrong":
        restore["wait_for_claim"]["wallet_transaction_state"]["major"] = "pending"
    elif mode == "restore_state_has_contract":
        restore["wait_for_claim"]["wallet_transaction_state"]["has_contract_terms"] = True
    elif mode == "restore_state_no_order_info":
        restore["wait_for_claim"]["wallet_transaction_state"]["has_order_info"] = False
    elif mode == "restore_order_status_paid":
        restore["wait_for_claim"]["merchant_order"]["order_status"] = "paid"
        restore["wait_for_claim"]["merchant_order"]["last_payment_present"] = True
    elif mode == "restore_claim_delta_zero":
        restore["claim_requests_delta"] = 0
    elif mode == "restore_claim_delta_two":
        restore["claim_requests_delta"] = 2
    elif mode == "restore_claim_status_delta_wrong":
        restore["claim_statuses_delta"] = {"504": 1}
    elif mode == "restore_claim_stats_before_nonzero":
        restore["claim_stats_before"]["claim_requests"] = 1
    elif mode == "restore_claim_stats_after_wrong":
        restore["claim_stats_after"]["claim_statuses"] = {"200": 2}
    elif mode == "restore_no_autopay_unbounded":
        restore["no_auto_pay"]["bounded"] = False
    elif mode == "restore_no_autopay_wait_wrong":
        restore["no_auto_pay"]["wait_seconds"] = 5.0
    elif mode == "restore_no_autopay_short":
        restore["no_auto_pay"]["observation_seconds"] = 0.5
    elif mode == "restore_no_autopay_payment_initiated":
        restore["no_auto_pay"]["payment_initiated"] = True
    elif mode == "restore_no_autopay_ok_false":
        restore["no_auto_pay"]["ok"] = False
    elif mode == "restore_no_autopay_state_done":
        restore["no_auto_pay"]["wallet_transaction_state"]["major"] = "done"
        restore["no_auto_pay"]["wallet_transaction_state"]["minor"] = None
    elif mode == "restore_no_autopay_task_error":
        restore["no_auto_pay"]["wallet_task"]["last_error"]["present"] = True
    elif mode == "restore_db_not_dialog":
        restore["no_auto_pay"]["wallet_db"]["status_name"] = "PendingDownloadingProposal"
        restore["no_auto_pay"]["wallet_db"]["purchase_status"] = 0x01000000
    elif mode == "restore_db_no_download":
        restore["no_auto_pay"]["wallet_db"]["download_present"] = False
    elif mode == "restore_db_sig_present":
        restore["no_auto_pay"]["wallet_db"]["merchant_pay_sig_present"] = True
    elif mode == "restore_db_timestamp_present":
        restore["no_auto_pay"]["wallet_db"]["timestamp_successful_pay_present"] = True
    elif mode == "restore_db_error_present":
        restore["no_auto_pay"]["wallet_db"]["retry_last_error"]["present"] = True
    elif mode == "restore_order_paid_unwired":
        restore["no_auto_pay"]["merchant_order"] = _paid_unwired_detail()
    elif mode == "restore_orders_summary_wrong":
        restore["no_auto_pay"]["merchant_orders_summary"] = _orders_summary(
            1, {"unpaid": 1}, 0, 0, {"false": 1}
        )
    elif mode == "restore_balance_wrong":
        restore["no_auto_pay"]["wallet_balance"] = _balance(f"{TEST}:3")
    elif mode == "restore_no_autopay_claim_delta_one":
        restore["no_auto_pay"]["claim_requests_delta"] = 1
    elif mode == "restore_no_autopay_claim_status_nonzero":
        restore["no_auto_pay"]["claim_statuses_delta"] = {"200": 1}
    elif mode == "restore_no_autopay_pay_delta_one":
        restore["no_auto_pay"]["pay_log_delta"]["pay_requests_delta"] = 1
    elif mode == "true_probes_ok_false":
        ng["true_hint_probes"]["ok"] = False
    elif mode == "true_probes_route_text_changed":
        ng["true_hint_probes"]["nft_rules_text_before"] += "\n# drift"
    elif mode == "true_probes_merchant_denied":
        for probe in ng["true_hint_probes"]["buyer_probes"]:
            if probe["name"] == "merchant_https_ipv4":
                probe["status"] = "blocked"
        ng["true_hint_probes"]["merchant_https_probe"] = copy.deepcopy(
            next(
                p
                for p in ng["true_hint_probes"]["buyer_probes"]
                if p["name"] == "merchant_https_ipv4"
            )
        )
    elif mode == "confirm_a_error_code":
        payment_a["confirm_pay"]["last_error_code"] = 7050
    elif mode == "confirm_a_not_bounded":
        payment_a["confirm_pay"]["bounded"] = False
    elif mode == "confirm_a_deadline_hit":
        payment_a["confirm_pay"]["deadline_hit"] = True
    elif mode == "confirm_a_termination_nonempty":
        payment_a["confirm_pay"]["termination"] = {"killed": True}
    elif mode == "confirm_a_nonzero_exit":
        payment_a["confirm_pay"]["cli_exit_code"] = 1
    elif mode == "confirm_a_exit_not_observed":
        payment_a["confirm_pay"]["cli_exit_observed"] = False
    elif mode == "confirm_a_no_response":
        payment_a["confirm_pay"]["response_present"] = False
    elif mode == "confirm_a_result_error":
        payment_a["confirm_pay"]["result_type"] = "error"
    elif mode == "confirm_a_last_error_http":
        payment_a["confirm_pay"]["last_error_http"] = 504
    elif mode == "confirm_a_merchant_error":
        payment_a["confirm_pay"]["merchant_error_code"] = 2011
    elif mode == "confirm_a_request_url":
        payment_a["confirm_pay"]["has_request_url"] = True
    elif mode == "confirm_a_max_wait_wrong":
        payment_a["confirm_pay"]["max_wait_seconds"] = 60.0
    elif mode == "confirm_a_trace_unordered":
        payment_a["confirm_pay"]["state_trace"][1]["elapsed_seconds"] = -1.0
    elif mode == "completion_a_unbounded":
        payment_a["completion"]["bounded"] = False
    elif mode == "completion_a_deadline_hit":
        payment_a["completion"]["deadline_hit"] = True
    elif mode == "completion_a_not_completed":
        payment_a["completion"]["completed_within_bound"] = False
    elif mode == "completion_a_final_not_done":
        payment_a["completion"]["wallet_transaction_final"]["major"] = "pending"
    elif mode == "completion_a_merchant_paid_wired":
        payment_a["completion"]["merchant_private_final"]["wired"] = True
    elif mode == "completion_a_merchant_deposit":
        payment_a["completion"]["merchant_private_final"]["deposit_total"] = f"{TEST}:1"
    elif mode == "receipt_a_unverified":
        payment_a["payment_evidence"]["receipt_verified"] = False
    elif mode == "receipt_a_merchant_not_paid":
        payment_a["payment_evidence"]["merchant_private_paid"]["order_status"] = "claimed"
    elif mode == "receipt_a_product_wrong":
        payment_a["payment_evidence"]["merchant_private_paid"]["product_evidence"]["price"] = f"{TEST}:2"
    elif mode == "receipt_a_wallet_not_done":
        payment_a["payment_evidence"]["wallet_payment"]["tx_state_major"] = "pending"
    elif mode == "receipt_a_attestation_missing":
        payment_a["payment_evidence"]["wallet_payment"]["merchant_pay_attestation_stored"] = False
    elif mode == "receipt_a_completed_count_wrong":
        payment_a["payment_evidence"]["wallet_payment"]["completed_payment_tx_count"] = 2
    elif mode == "payment_a_not_ok":
        payment_a["ok"] = False
    elif mode == "payment_a_claim_initiated_true":
        payment_a["claim_initiated"] = True
    elif mode == "payment_a_payment_not_initiated":
        payment_a["payment_initiated"] = False
    elif mode == "payment_a_state_not_done":
        payment_a["wallet_transaction_state"]["major"] = "pending"
    elif mode == "payment_a_db_not_done":
        payment_a["wallet_db"]["status_name"] = "DialogProposed"
        payment_a["wallet_db"]["purchase_status"] = 0x01010000
    elif mode == "payment_a_db_no_sig":
        payment_a["wallet_db"]["merchant_pay_sig_present"] = False
    elif mode == "payment_a_db_no_timestamp":
        payment_a["wallet_db"]["timestamp_successful_pay_present"] = False
    elif mode == "payment_a_db_retry_row":
        payment_a["wallet_db"]["retry_row_present"] = True
    elif mode == "payment_a_order_wired":
        payment_a["merchant_order"]["wired"] = True
    elif mode == "payment_a_order_deposit_one":
        payment_a["merchant_order"]["deposit_total"] = f"{TEST}:1"
    elif mode == "payment_a_balance_four":
        payment_a["wallet_balance"] = _balance(f"{TEST}:4")
    elif mode == "payment_a_claim_delta_one":
        payment_a["claim_requests_delta"] = 1
    elif mode == "payment_a_claim_status_nonzero":
        payment_a["claim_statuses_delta"] = {"200": 1}
    elif mode == "payment_a_claim_stats_wrong":
        payment_a["claim_stats_after"]["claim_requests"] = 2
    elif mode == "payment_a_pay_delta_zero":
        payment_a["pay_log_delta"]["pay_requests_delta"] = 0
    elif mode == "payment_a_pay_delta_200_zero":
        payment_a["pay_log_delta"]["status_200_delta"] = 0
    elif mode == "payment_a_pay_delta_504":
        payment_a["pay_log_delta"]["status_504_delta"] = 1
    elif mode == "payment_a_pay_delta_phase14_wrong":
        payment_a["pay_log_delta"]["phase14_delta"] = 0
    elif mode == "payment_a_pay_log_after_wrong":
        payment_a["pay_log_after"]["pay_requests"] = 2
    elif mode == "control_ok_false":
        control["ok"] = False
    elif mode == "control_order_created_wrong":
        control["order_created"]["initial_order_status"] = "claimed"
    elif mode == "control_prepare_nonzero":
        control["prepare"]["cli_exit_code"] = 1
    elif mode == "control_prepare_no_tx":
        control["prepare"]["transaction_present"] = False
    elif mode == "control_wait_unbounded":
        control["wait_for_claim"]["bounded"] = False
    elif mode == "control_wait_max_wrong":
        control["wait_for_claim"]["max_wait_seconds"] = 10.0
    elif mode == "control_wait_deadline_hit":
        control["wait_for_claim"]["deadline_hit"] = True
    elif mode == "control_wait_not_completed":
        control["wait_for_claim"]["completed_within_bound"] = False
    elif mode == "control_wait_too_long":
        control["wait_for_claim"]["observation_seconds"] = 50.0
    elif mode == "control_wait_trace_empty":
        control["wait_for_claim"]["state_trace"] = []
    elif mode == "control_state_wrong":
        control["wait_for_claim"]["wallet_transaction_state"]["major"] = "pending"
    elif mode == "control_claim_delta_zero":
        control["claim_requests_delta"] = 0
    elif mode == "control_claim_delta_two":
        control["claim_requests_delta"] = 2
    elif mode == "control_claim_status_delta_wrong":
        control["claim_statuses_delta"] = {"504": 1}
    elif mode == "control_claim_stats_after_wrong":
        control["claim_stats_after"]["claim_requests"] = 1
    elif mode == "control_no_autopay_unbounded":
        control["no_auto_pay"]["bounded"] = False
    elif mode == "control_no_autopay_wait_wrong":
        control["no_auto_pay"]["wait_seconds"] = 5.0
    elif mode == "control_no_autopay_short":
        control["no_auto_pay"]["observation_seconds"] = 0.5
    elif mode == "control_no_autopay_payment_initiated":
        control["no_auto_pay"]["payment_initiated"] = True
    elif mode == "control_no_autopay_ok_false":
        control["no_auto_pay"]["ok"] = False
    elif mode == "control_no_autopay_state_done":
        control["no_auto_pay"]["wallet_transaction_state"]["major"] = "done"
        control["no_auto_pay"]["wallet_transaction_state"]["minor"] = None
    elif mode == "control_no_autopay_task_error":
        control["no_auto_pay"]["wallet_task"]["last_error"]["present"] = True
    elif mode == "control_db_not_dialog":
        control["no_auto_pay"]["wallet_db"]["status_name"] = "PendingDownloadingProposal"
        control["no_auto_pay"]["wallet_db"]["purchase_status"] = 0x01000000
    elif mode == "control_db_no_download":
        control["no_auto_pay"]["wallet_db"]["download_present"] = False
    elif mode == "control_db_sig_present":
        control["no_auto_pay"]["wallet_db"]["merchant_pay_sig_present"] = True
    elif mode == "control_db_timestamp_present":
        control["no_auto_pay"]["wallet_db"]["timestamp_successful_pay_present"] = True
    elif mode == "control_order_paid_before_confirm":
        control["no_auto_pay"]["merchant_order"] = _paid_unwired_detail()
    elif mode == "control_orders_summary_wrong":
        control["no_auto_pay"]["merchant_orders_summary"] = _orders_summary(
            2, {"paid": 2}, 2, 0, {"true": 2}
        )
    elif mode == "control_balance_two":
        control["no_auto_pay"]["wallet_balance"] = _balance(f"{TEST}:2")
    elif mode == "control_no_autopay_claim_delta_one":
        control["no_auto_pay"]["claim_requests_delta"] = 1
    elif mode == "control_no_autopay_claim_status_nonzero":
        control["no_auto_pay"]["claim_statuses_delta"] = {"200": 1}
    elif mode == "control_no_autopay_pay_delta_one":
        control["no_auto_pay"]["pay_log_delta"]["pay_requests_delta"] = 1
    elif mode == "payment_b_not_ok":
        control["payment"]["ok"] = False
    elif mode == "payment_b_balance_three":
        control["payment"]["wallet_balance"] = _balance(f"{TEST}:3")
    elif mode == "payment_b_pay_delta_200_zero":
        control["payment"]["pay_log_delta"]["status_200_delta"] = 0
    elif mode == "payment_b_pay_log_after_wrong":
        control["payment"]["pay_log_after"]["pay_requests"] = 3
    elif mode == "payment_b_claim_delta_one":
        control["payment"]["claim_requests_delta"] = 1
    elif mode == "payment_b_db_not_done":
        control["payment"]["wallet_db"]["status_name"] = "DialogProposed"
        control["payment"]["wallet_db"]["purchase_status"] = 0x01010000
    elif mode == "payment_b_receipt_unverified":
        control["payment"]["payment_evidence"]["receipt_verified"] = False
    elif mode == "payment_b_confirm_error":
        control["payment"]["confirm_pay"]["last_error_code"] = 7050
    elif mode == "payment_b_order_wired":
        control["payment"]["merchant_order"]["wired"] = True
    elif mode == "pre_ok_false":
        pre["ok"] = False
    elif mode == "pre_summary_wrong":
        pre["merchant_orders_summary"] = _orders_summary(
            2, {"claimed": 1, "paid": 1}, 1, 1, {"true": 1, "false": 1}
        )
    elif mode == "pre_order_a_deposit_one":
        pre["order_details"]["a"]["deposit_total"] = f"{TEST}:1"
    elif mode == "pre_order_b_wired":
        pre["order_details"]["b"]["wired"] = True
    elif mode == "pre_order_a_payment_absent":
        pre["order_details"]["a"]["last_payment_present"] = False
    elif mode == "pre_balance_three":
        pre["wallet_balance"] = _balance(f"{TEST}:3")
    elif mode == "pre_tx_pending":
        pre["wallet_transactions"]["pending_payment_count"] = 1
    elif mode == "pre_tx_summary_wrong":
        pre["wallet_transactions"]["orders"]["a"]["transaction_count"] = 2
    elif mode == "pre_db_not_done":
        pre["wallet_db"]["purchase_status_counts"] = {"Done": 1, "DialogProposed": 1}
    elif mode == "pre_db_orders_a_missing":
        pre["wallet_db"]["orders"]["a"]["purchase_status"] = 0x01010000
    elif mode == "pre_db_orders_b_sig_missing":
        pre["wallet_db"]["orders"]["b"]["merchant_pay_sig_present"] = False
    elif mode == "pre_db_contract_terms_wrong":
        pre["wallet_db"]["contract_terms_row_count"] = 1
    elif mode == "pre_task_a_present":
        pre["wallet_payment_tasks"]["a"] = _task_present(0)
    elif mode == "pre_pay_log_wrong":
        pre["pay_log"]["pay_requests"] = 3
    elif mode == "pre_claim_stats_wrong":
        pre["claim_stats"]["claim_requests"] = 1
    elif mode == "pre_transfer_one":
        pre["transfer_count"] = 1
    elif mode == "pre_bank_credit_one":
        pre["bank_credit_history"]["exchange_credit_count"] = 1
    elif mode == "settlement_ok_false":
        settlement["ok"] = False
    elif mode == "settlement_timetravel_short":
        settlement["timetravel_seconds"] = 30
    elif mode == "settlement_step_missing":
        del settlement["step_exit_codes"]["reconciliation"]
    elif mode == "settlement_step_nonzero":
        settlement["step_exit_codes"]["aggregator"] = 1
    elif mode == "settlement_order_a_deposit_zero":
        settlement["merchant_order_details"]["a"]["deposit_total"] = f"{TEST}:0"
    elif mode == "settlement_order_a_deposit_raw_wrong":
        settlement["merchant_order_details"]["a"]["deposit_total_raw"] = ""
    elif mode == "settlement_order_b_not_wired":
        settlement["merchant_order_details"]["b"]["wired"] = False
    elif mode == "settlement_order_a_refunded":
        settlement["merchant_order_details"]["a"]["refunded"] = True
    elif mode == "settlement_summary_wrong":
        settlement["merchant_orders_summary"] = _orders_summary(
            2, {"paid": 1, "claimed": 1}, 1, 1, {"true": 1, "false": 1}
        )
    elif mode == "settlement_transfer_count_two":
        settlement["transfer_count"] = 2
    elif mode == "settlement_transfers_two_entries":
        settlement["transfers_summary"].append(
            copy.deepcopy(settlement["transfers_summary"][0])
        )
    elif mode == "settlement_transfer_unconfirmed":
        settlement["transfers_summary"][0]["confirmed"] = False
    elif mode == "settlement_transfer_no_serial":
        settlement["transfers_summary"][0]["transfer_serial_id_present"] = False
    elif mode == "settlement_transfer_no_time":
        settlement["transfers_summary"][0]["execution_time_present"] = False
    elif mode == "settlement_transfer_wrong_amount":
        settlement["transfers_summary"][0]["credit_amount"] = f"{TEST}:1"
    elif mode == "settlement_bank_before_one":
        settlement["bank_exchange_credit_count_before"] = 1
    elif mode == "settlement_bank_after_zero":
        settlement["bank_exchange_credit_count_after"] = 0
    elif mode == "settlement_bank_wrong_amount":
        settlement["bank_credit_history"]["exchange_credit_amounts"] = [f"{TEST}:1"]
    elif mode == "settlement_bank_subject_no_match":
        settlement["bank_credit_history"]["subject_matches_exchange"] = False
    elif mode == "settlement_bank_account_mismatch":
        settlement["bank_credit_history"]["credit_account_matches_merchant"] = False
    elif mode == "settlement_bank_incoming_wrong":
        settlement["bank_credit_history"]["incoming_count"] = 1
    elif mode == "settlement_bank_other_credit_wrong":
        settlement["bank_credit_history"]["other_credit_amounts"] = [f"{TEST}:50"]
    elif mode == "settlement_balance_three":
        settlement["wallet_balance"] = _balance(f"{TEST}:3")
    elif mode == "settlement_tx_pending":
        settlement["wallet_transactions"]["pending_payment_count"] = 1
    elif mode == "settlement_tasks_a_present":
        settlement["wallet_tasks"]["a"] = _task_present(0)
    elif mode == "settlement_db_not_done":
        settlement["wallet_db"]["purchase_status_counts"] = {"Done": 1}
    elif mode == "settlement_pay_log_extra_200":
        settlement["pay_log_after"] = _pay_log(
            3, 3, phase14=3, suspended=2, log_lines=250
        )
    elif mode == "settlement_pay_log_out_of_semantics":
        settlement["pay_log_after"] = _pay_log(
            2, 2, phase14=3, suspended=2, log_lines=250
        )
    elif mode == "settlement_claim_stats_extra":
        settlement["claim_stats_after"] = _claim_stats(3)
    elif mode == "refresh_ok_false":
        refresh["ok"] = False
    elif mode == "refresh_seconds_wrong":
        refresh["observation_seconds"] = -1.0
    elif mode == "refresh_tx_types_missing":
        refresh["wallet_transaction_types"] = []
    elif mode == "refresh_tx_types_unknown":
        refresh["wallet_transaction_types"].append(
            {"type": "deposit", "major": "done", "minor": None}
        )
    elif mode == "refresh_transactions_mismatch":
        refresh["refresh_transactions"] = [
            {"type": "refresh", "major": "done", "minor": None},
            {"type": "refresh", "major": "pending", "minor": None},
        ]
    elif mode == "refresh_count_wrong":
        refresh["refresh_transaction_count"] = 1
    elif mode == "refresh_done_count_wrong":
        refresh["refresh_done_count"] = 1
    elif mode == "refresh_pending_count_wrong":
        refresh["refresh_pending_count"] = 1
    elif mode == "refresh_pending_false":
        refresh["pending_refresh_present"] = False
    elif mode == "refresh_not_separate":
        refresh["checked_separately_from_payment"] = False
    elif mode == "refresh_conflated":
        refresh["conflated_with_payment"] = True
    elif mode == "refresh_scope_wrong":
        refresh["deferred_refresh_scope"] = "T06"
    elif mode == "refresh_only_one_refresh":
        refresh["wallet_transaction_types"] = [
            {"type": "withdrawal", "major": "done", "minor": None},
            {"type": "payment", "major": "done", "minor": None},
            {"type": "refresh", "major": "pending", "minor": None},
            {"type": "payment", "major": "done", "minor": None},
        ]
        refresh["refresh_transactions"] = [
            {"type": "refresh", "major": "pending", "minor": None}
        ]
        refresh["refresh_transaction_count"] = 1
        refresh["refresh_pending_count"] = 1
    elif mode == "refresh_balance_three":
        refresh["balance"] = _balance(f"{TEST}:3")
    elif mode == "refresh_extra_payment":
        refresh["wallet_transaction_types"].append(
            {"type": "payment", "major": "done", "minor": None}
        )
    elif mode == "final_ok_false":
        final["ok"] = False
    elif mode == "final_order_set_not_exact":
        final["merchant_private_exact_order_set_matches"] = False
    elif mode == "final_tx_order_match_false":
        final["wallet_transaction_order_matches"] = {"a": True, "b": False}
    elif mode == "final_summary_wrong":
        final["merchant_orders_summary"] = _orders_summary(
            2, {"claimed": 1, "paid": 1}, 1, 1, {"true": 1, "false": 1}
        )
    elif mode == "final_order_a_not_wired":
        final["order_details"]["a"]["wired"] = False
    elif mode == "final_order_b_deposit_zero":
        final["order_details"]["b"]["deposit_total"] = f"{TEST}:0"
    elif mode == "final_balance_three":
        final["wallet_balance"] = _balance(f"{TEST}:3")
    elif mode == "final_tx_pending":
        final["wallet_transactions"]["pending_payment_count"] = 1
    elif mode == "final_db_not_done":
        final["wallet_db"]["purchase_status_counts"] = {"Done": 1}
    elif mode == "final_db_a_pending":
        final["wallet_db"]["orders"]["a"]["purchase_status"] = 0x01000000
    elif mode == "final_task_present":
        final["wallet_payment_tasks"]["b"] = _task_present(0)
    elif mode == "final_pay_log_wrong":
        final["pay_log"]["pay_requests"] = 3
    elif mode == "final_claim_stats_wrong":
        final["claim_stats"]["claim_requests"] = 3
    elif mode == "final_transfer_count_two":
        final["transfer_count"] = 2
    elif mode == "final_bank_credit_wrong":
        final["bank_credit_history"]["exchange_credit_amounts"] = [f"{TEST}:1"]
    elif mode == "comparison_parent_wrong":
        ng["comparison"]["parent_case"] = "T04"
    elif mode == "comparison_parent_behavior_empty":
        ng["comparison"]["parent_behavior"] = ""
    elif mode == "comparison_single_variable_empty":
        ng["comparison"]["single_variable"] = ""
    elif mode == "comparison_within_run_control_empty":
        ng["comparison"]["within_run_control"] = ""
    elif mode == "comparison_variable_false_true":
        ng["comparison"]["variable_false"] = True
    elif mode == "comparison_variable_true_false":
        ng["comparison"]["variable_true"] = False
    elif mode == "comparison_routes_not_identical":
        ng["comparison"]["identical_restricted_routes"] = False
    elif mode == "comparison_false_hint_claim_true":
        ng["comparison"]["false_hint_claim_initiated"] = True
    elif mode == "comparison_false_hint_payment_true":
        ng["comparison"]["false_hint_payment_initiated"] = True
    elif mode == "comparison_restore_not_claimed":
        ng["comparison"]["restore_true_same_transaction_claimed"] = False
    elif mode == "comparison_restore_autopay":
        ng["comparison"]["restore_true_no_auto_pay_until_explicit_confirm"] = False
    elif mode == "comparison_control_not_auto_claimed":
        ng["comparison"]["true_hint_control_auto_claimed"] = False
    elif mode == "comparison_control_autopay":
        ng["comparison"]["true_hint_control_no_auto_pay_until_explicit_confirm"] = False
    elif mode == "comparison_control_not_paid":
        ng["comparison"]["true_hint_control_claimed_and_paid"] = False
    elif mode == "comparison_causal_false":
        ng["comparison"]["causal_gating_demonstrated"] = False
    elif mode == "comparison_not_android_false":
        ng["comparison"]["not_android_evidence"] = False
    elif mode == "comparison_android_true":
        ng["comparison"]["android_stack_used"] = True
    elif mode == "timeline_missing":
        ng["timeline"] = []
    elif mode == "timeline_unordered":
        ng["timeline"][1]["elapsed_seconds"] = -5.0
    elif mode == "timeline_entry_not_object":
        ng["timeline"].append("oops")
    elif mode == "timeline_missing_event":
        ng["timeline"] = [
            e for e in ng["timeline"] if e["event"] != "refresh_observed_separately_from_payment"
        ]
    elif mode == "timeline_out_of_order":
        timeline = ng["timeline"]
        first = next(
            i
            for i, e in enumerate(timeline)
            if e["event"] == "hint_set_false_confirmed_by_wallet_api"
        )
        refresh_index = next(
            i
            for i, e in enumerate(timeline)
            if e["event"] == "refresh_observed_separately_from_payment"
        )
        timeline[first], timeline[refresh_index] = timeline[refresh_index], timeline[first]
        for i, entry in enumerate(timeline):
            entry["elapsed_seconds"] = round(0.5 + i * 0.5, 3)
    elif mode == "isolation_missing_component":
        del comps["isolation"]
    elif mode == "isolation_no_attempts":
        comps["isolation"]["attempts"] = []
    elif mode == "isolation_not_blocked":
        comps["isolation"]["attempts"][0]["status"] = "connected"
    elif mode == "isolation_missing_categories":
        for attempt in comps["isolation"]["attempts"]:
            attempt["category"] = "skip"
    elif mode == "missing_firewall_cleanup":
        comps["cleanup"]["firewall_table_removed"] = False
    elif mode == "missing_cleanup_flag":
        comps["cleanup"]["flags"]["temp_removed"] = False
    elif mode == "missing_nft_version":
        del report["versions"]["nftables"]
    elif mode == "report_leaks_request_url":
        report["versions"]["taler-exchange"] = "1.6.16 requestUrl"
    elif mode == "report_leaks_payto":
        report["versions"]["taler-exchange"] = "1.6.16 payto://x"
    elif mode == "report_leaks_taler_uri":
        report["versions"]["taler-exchange"] = "1.6.16 taler://pay/x"
    elif mode == "report_leaks_bearer":
        report["versions"]["taler-exchange"] = "1.6.16 Bearer abc"
    elif mode == "report_leaks_access_token":
        report["versions"]["taler-exchange"] = "1.6.16 access_token=x"
    elif mode == "report_leaks_txn_payment":
        report["versions"]["taler-exchange"] = "1.6.16 txn:payment:abc"
    elif mode == "readonly_report":
        pass
    elif mode == "pytest_fail":
        pass
    else:
        raise AssertionError(f"unknown fake docker fixture mode {mode!r}")


def report_for_mode(
    mode: str, env: dict[str, str], container_id: str
) -> dict[str, object]:
    report = build_report(env, container_id)
    mutate(report, mode)
    return report
