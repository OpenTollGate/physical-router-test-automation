"""Real pinned GNU Taler lab acceptance test (runs only inside Docker)."""

from __future__ import annotations

import pytest

from tollgate_test_lab import local_pytest as runner
from tollgate_test_lab.p03 import lab

pytestmark = pytest.mark.isoc_real

T12_TIMELINE_EVENTS = (
    "prefund_four_before_dns_experiments",
    "lab_dns_cold_probes_page_resolution_cache_miss_and_tls_verified",
    "lab_dns_warm_probes_cache_hits_zero_upstream_queries_and_tls_verified",
    "local_only_dns_resolves_lab_names_and_bounded_local_external_failures",
    "fixed_hostname_mapping_resolves_via_hosts_and_validated_sni_tls",
    "failed_resolution_bounded_by_name_no_connect_and_direct_ip_control_only",
    "real_payment_baseline_under_lab_dns_paid_and_settled_once",
    "buyer_dns_whitelist_restriction_persisted_and_exchange_still_denied",
)


def _probe_map(batch: dict[str, object]) -> dict[str, dict[str, object]]:
    probes = batch.get("buyer_probes")
    assert isinstance(probes, list)
    return {
        str(item.get("name")): item for item in probes if isinstance(item, dict)
    }


def _assert_probe_batch(
    batch: dict[str, object], *, mode: str, rule_keys: list[str]
) -> None:
    assert batch["ok"] is True
    assert batch["mode"] == mode
    assert batch["nft_rule_keys"] == rule_keys
    assert batch["nft_rules_text_unchanged"] is True
    assert batch["hosts_write_denied"] is True
    assert batch["proxy_env_keys_before"] == []
    probes = batch["buyer_probes"]
    assert isinstance(probes, list) and probes
    assert batch["probe_count"] == len(probes)
    nginx_delta = batch["nginx_config_counts"]["delta"]
    assert nginx_delta["exchange.taler.test"] == 0
    assert nginx_delta["bank.taler.test"] == 0
    assert batch["dns_query_delta"]["zero_inferred_from_missing_capture"] is False
    assert isinstance(batch["resolution"], dict)


def _assert_tls(evidence: dict[str, object], expected_leaf: str) -> None:
    assert evidence["status"] == "allowed"
    assert evidence["tls_verified"] is True
    assert evidence["tls_verified_without_insecure_flags"] is True
    assert evidence["http_status"] == 200
    assert evidence["response_json_currency"] == "TESTKUDOS"
    assert evidence["server_hostname"] == "merchant.taler.test"
    assert evidence["leaf_sha256"] == expected_leaf
    assert "merchant.taler.test" in evidence["subject_alt_name"]


def test_real_pinned_taler_lab_stack_dns_tls_comparison_and_cleanup():
    stack = lab.TalerLab(probe_targets=[])
    try:
        report = stack.run_acceptance()
    except Exception:
        if stack.failure_text:
            print(stack.failure_text)
        raise
    from tollgate_test_lab.tls_validation import validate

    def fail_tls(message):
        pytest.fail(message)

    validate(report["tls_wallet_checkout"], fail_tls)
    from tollgate_test_lab.refresh_validation import validate as validate_refresh

    validate_refresh(report["refresh_checkout"], fail_tls)
    assert report["schema_version"] == 10
    assert report["kind"] == runner.REAL_VERIFICATION_KIND
    assert report["status"] == "complete"
    assert report["test_currency_only"] is True
    assert report["real_services_executed"] is True
    assert report["real_checkout"] is True
    assert report["case"] == "T18-T20"
    assert report["covered_ids"] == ["T18", "T19", "T20"]
    assert report["comparison_control"] == "T16-T17"
    assert report["not_android_evidence"] is True
    assert report["evidence_scope"] == runner.T12_EVIDENCE_SCOPE
    assert report["evidence_scope"] == "local_disposable_taler_stack_not_android"
    assert report["android_stack_used"] is False
    components = report["components"]
    assert set(components) == set(runner.REAL_REQUIRED_T12_COMPONENTS)
    for name in runner.REAL_REQUIRED_T12_COMPONENTS:
        assert components[name]["ok"] is True, name
    for legacy in (
        "purchase",
        "restriction",
        "merchant_unreachable",
        "merchant_exchange_denied",
        "merchant_exchange_restored",
        "network_hint_gating",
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
    assert wallet_component["dns_baseline_balance_available"] == "TESTKUDOS:3"
    assert wallet_component["final_balance_available"] == "TESTKUDOS:0"
    for flag in runner.REAL_REQUIRED_TLS_FLAGS:
        assert components["tls"]["flags"][flag] is True, flag
    assert components["tls"]["distinct_sni_leaf_certificates"] is True
    for flag in runner.REAL_REQUIRED_ISOLATION_FLAGS:
        assert components["isolation"]["flags"][flag] is True, flag
    for flag in runner.REAL_REQUIRED_CLEANUP_FLAGS:
        assert components["cleanup"]["flags"][flag] is True, flag
    assert components["cleanup"]["firewall_table_removed"] is True

    merchant_component = components["merchant"]
    assert merchant_component["order_create_http_status"] in (200, 201)
    assert merchant_component["order_detail_status"] == 200
    assert merchant_component["order_detail_state"] == "unpaid"
    assert merchant_component["order_detail_amount"] == "TESTKUDOS:1"
    assert merchant_component["order_detail_unauthorized_status"] in (401, 403)
    assert merchant_component["order_created"] is True
    assert merchant_component["authenticated_order_detail_verified"] is True
    assert merchant_component["t12_order_count"] == 1
    assert merchant_component["t12_paid_order_count"] == 1
    assert merchant_component["t12_claimed_order_count"] == 0
    assert merchant_component["t12_order_status_counts"] == {"paid": 1}
    assert merchant_component["t12_list_paid_flag_counts"] == {"true": 1}
    assert merchant_component["t12_claim_requests"] == 1
    assert merchant_component["t12_claim_status_counts"] == {"200": 1}
    assert merchant_component["t12_pay_requests"] == 1
    assert merchant_component["t12_pay_status_counts"] == {"200": 1}
    assert merchant_component["t12_transfer_count"] == 1
    assert merchant_component["t12_exchange_bank_credit_count"] == 1

    dns_comp = components["dns_tls_comparison"]
    assert dns_comp["case_scope"] == "T12-T15"
    assert dns_comp["covered_ids"] == ["T12", "T13", "T14", "T15"]
    assert dns_comp["host_dns_changes"] is False
    assert dns_comp["runtime_container_only"] is True
    assert dns_comp["not_android_evidence"] is True
    assert dns_comp["android_stack_used"] is False
    assert dns_comp["evidence_scope"] == runner.T12_EVIDENCE_SCOPE
    assert dns_comp["same_hostnames"] == {
        "bank": "bank.taler.test",
        "exchange": "exchange.taler.test",
        "merchant": "merchant.taler.test",
    }
    for flag in runner.REAL_REQUIRED_T12_FLAGS:
        assert dns_comp["flags"][flag] is True, flag

    resolver = dns_comp["resolver"]
    assert resolver["resolver_bind"] == "127.0.0.53:53"
    assert resolver["upstream_bind"] == "127.0.0.54:53"
    assert resolver["resolver_loopback_only"] is True
    assert resolver["upstream_loopback_only"] is True
    assert resolver["ttl_seconds"] == 120
    assert resolver["resolv_conf_timeout_seconds"] == 1
    assert resolver["resolv_conf_attempts"] == 1

    prefund = dns_comp["prefund"]
    assert prefund["ok"] is True
    assert prefund["expected_balance"] == "TESTKUDOS:4"
    assert prefund["balance"]["available"] == "TESTKUDOS:4"
    assert prefund["withdrawal_exit_code"] == 0
    assert prefund["withdrawal_tx_count"] == 1

    identity = dns_comp["buyer_identity"]
    assert identity["real_uid"] == runner.T02_BUYER_UID
    assert identity["effective_uid"] == runner.T02_BUYER_UID
    assert identity["cap_eff"] == "0000000000000000"
    assert identity["no_new_privs"] == 1
    assert identity["wallet_db_owner_uid"] == runner.T02_BUYER_UID
    assert identity["wallet_socket_owner_uid"] == runner.T02_BUYER_UID

    expected_host_ips = {
        "bank.taler.test": "127.0.0.11",
        "exchange.taler.test": "127.0.0.12",
        "merchant.taler.test": "127.0.0.13",
    }
    empty_hosts = {host: None for host in expected_host_ips}
    dns_rule_keys = sorted(runner.T12_DNS_RULE_KEYS)
    hosts_rule_keys = sorted(runner.T12_HOSTS_RULE_KEYS)
    cases = dns_comp["cases"]

    cold = cases["lab_dns_cold"]
    assert cold["ok"] is True
    cold_batch = cold["probe_batch"]
    _assert_probe_batch(cold_batch, mode="dns", rule_keys=dns_rule_keys)
    assert cold_batch["nginx_config_counts"]["delta"]["merchant.taler.test"] >= 1
    cold_delta = cold_batch["dns_query_delta"]
    cold_res = cold_delta["resolver"]
    cold_up = cold_delta["upstream"]
    assert cold_res["capture_present"] is True
    assert cold_up["capture_present"] is True
    assert cold_res["zero_inferred_from_missing_capture"] is False
    assert cold_res["records_delta"] > 0
    assert cold_res["cache_misses_delta"] >= 3
    assert cold_res["upstream_forwarded_delta"] >= 3
    assert cold_up["records_delta"] >= 3
    assert cold_up["records_delta"] == cold_res["upstream_forwarded_delta"]
    cold_tls = cold_batch["merchant_tls_evidence"]
    assert "127.0.0.13" in cold_tls["resolved_addresses"]
    expected_leaf = cold_tls["leaf_sha256"]
    _assert_tls(cold_tls, expected_leaf)
    cold_name = cold["name_evidence"]
    assert cold_name["hosts_mapping"] == empty_hosts
    assert cold_name["resolv_conf"]["nameservers"] == ["127.0.0.53"]
    assert cold_name["host_dns_modified"] is False
    assert cold_name["runtime_container_only"] is True
    for flag in (
        "tls_verified_without_insecure_flags",
        "cold_cache_misses_upstream_measured",
        "dns_queries_separate_from_nginx_reachability",
        "nft_counters_include_resolver_and_merchant_allows_and_drops",
        "direct_exchange_denied",
        "exchange_by_name_resolved_then_blocked",
    ):
        assert cold["flags"][flag] is True, flag
    cold_probes = _probe_map(cold_batch)
    assert cold_probes["merchant_https_by_name"]["status"] == "allowed"
    assert cold_probes["merchant_https_by_name"]["tls_verified_without_insecure_flags"] is True
    assert cold_probes["exchange_https_by_name"]["status"] == "blocked"
    assert cold_probes["exchange_https_by_name"].get("tls_verified") is None
    assert cold_probes["exchange_https_by_name"]["exchange_config_reached"] is False
    assert cold_probes["exchange_https_ipv4"]["status"] == "blocked"
    assert cold_probes["resolve_bank"]["status"] == "resolved"
    assert cold_probes["resolve_exchange"]["status"] == "resolved"
    assert cold_probes["resolve_merchant"]["status"] == "resolved"
    assert cold_probes["dns_resolver_tcp_53"]["status"] == "allowed"
    text = cold_batch["nft_rules_text_before"]
    assert "skuid 2001" in text
    assert "ip daddr 127.0.0.13 tcp dport 8443" in text
    assert "ip daddr 127.0.0.53 udp dport 53" in text
    assert "ip daddr 127.0.0.53 tcp dport 53" in text
    assert "skuid 2002" not in text
    assert "counter drop" in text

    warm = cases["lab_dns_warm"]
    assert warm["ok"] is True
    warm_batch = warm["probe_batch"]
    _assert_probe_batch(warm_batch, mode="dns", rule_keys=dns_rule_keys)
    assert warm_batch["nginx_config_counts"]["delta"]["merchant.taler.test"] >= 1
    warm_delta = warm_batch["dns_query_delta"]
    warm_res = warm_delta["resolver"]
    warm_up = warm_delta["upstream"]
    assert warm_res["capture_present"] is True
    assert warm_up["capture_present"] is True
    assert warm_res["records_delta"] > 0
    assert warm_res["cache_hits_delta"] > 0
    assert warm_res["cache_misses_delta"] == 0
    assert warm_res["upstream_forwarded_delta"] == 0
    assert warm_up["records_delta"] == 0
    assert warm_up["upstream_forwarded_delta"] == 0
    warm_tls = warm_batch["merchant_tls_evidence"]
    _assert_tls(warm_tls, expected_leaf)
    assert warm_tls["subject_alt_name"] == cold_tls["subject_alt_name"]
    assert warm_tls["tls_version"] == cold_tls["tls_version"]
    assert warm_tls["cipher"] == cold_tls["cipher"]
    assert cold_batch["nft_rules_text_after"] == warm_batch["nft_rules_text_before"]
    assert warm_batch["nft_rules_text_before"] == warm_batch["nft_rules_text_after"]
    for flag in (
        "tls_verified_without_insecure_flags_same_as_cold",
        "warm_cache_hits_zero_upstream_queries",
        "dns_queries_separate_from_nginx_reachability",
        "nft_routes_unchanged_from_cold",
        "nft_counters_include_resolver_and_merchant_allows_and_drops",
    ):
        assert warm["flags"][flag] is True, flag
    cache = cases["cold_warm_cache"]
    assert cache["ok"] is True
    assert cache["cold_and_warm_separately_measured"] is True
    assert cache["cold_cache_misses_delta"] >= 3
    assert cache["cold_upstream_records_delta"] >= 3
    assert cache["warm_cache_hits_delta"] > 0
    assert cache["warm_cache_misses_delta"] == 0
    assert cache["warm_upstream_records_delta"] == 0

    local = cases["local_only_dns"]
    assert local["ok"] is True
    local_batch = local["probe_batch"]
    _assert_probe_batch(local_batch, mode="local_only", rule_keys=dns_rule_keys)
    assert local_batch["nginx_config_counts"]["delta"]["merchant.taler.test"] >= 1
    local_delta = local_batch["dns_query_delta"]
    local_res = local_delta["resolver"]
    local_up = local_delta["upstream"]
    assert local_res["capture_present"] is True
    assert local_res["records_delta"] > 0
    assert local_res["upstream_forwarded_delta"] == 0
    assert local_res["by_rcode_delta"]["NXDOMAIN"] >= 2
    local_qnames = local_res["by_qname_delta"]
    assert local_qnames["unknown.taler.test"] >= 1
    assert local_qnames["example.com"] >= 1
    assert local_qnames["merchant.taler.test"] >= 1
    assert local_up["capture_present"] is False
    assert local_up["records_delta"] is None
    assert local_batch["dns_snapshot_after"]["upstream_process_configured"] is False
    assert local_batch["resolution"] == {
        "bank.taler.test": ["127.0.0.11"],
        "exchange.taler.test": ["127.0.0.12"],
        "merchant.taler.test": ["127.0.0.13"],
        "unknown.taler.test": [],
        "example.com": [],
    }
    local_probes = _probe_map(local_batch)
    for name in ("resolve_unknown_local", "resolve_external_name", "unknown_https_by_name"):
        probe = local_probes[name]
        assert probe["status"] == "resolution_failed"
        assert probe["result_class"] == "name_resolution_failed"
        assert probe["resolved_addresses"] == []
        assert 0 < probe["elapsed_seconds"] <= runner.T12_RESOLUTION_MAX_SECONDS
    _assert_tls(local_batch["merchant_tls_evidence"], expected_leaf)
    assert local["name_evidence"]["resolv_conf"]["nameservers"] == ["127.0.0.53"]
    for flag in (
        "local_names_resolved",
        "merchant_tls_verified_without_insecure_flags",
        "unknown_and_external_bounded_failure",
        "no_upstream_process_and_no_forward",
        "dns_queries_separate_from_nginx_reachability",
    ):
        assert local["flags"][flag] is True, flag

    hosts = cases["fixed_hosts"]
    assert hosts["ok"] is True
    hosts_batch = hosts["probe_batch"]
    _assert_probe_batch(hosts_batch, mode="hosts", rule_keys=hosts_rule_keys)
    assert hosts_batch["nginx_config_counts"]["delta"]["merchant.taler.test"] >= 1
    hosts_delta = hosts_batch["dns_query_delta"]
    assert hosts_delta["resolver"]["capture_present"] is False
    assert hosts_delta["resolver"]["records_delta"] is None
    assert hosts_delta["resolver"]["upstream_forwarded_delta"] is None
    assert hosts_delta["upstream"]["capture_present"] is False
    assert hosts_delta["upstream"]["records_delta"] is None
    assert hosts_batch["dns_snapshot_after"]["resolver"]["capture_present"] is False
    assert hosts_batch["dns_snapshot_after"]["upstream_process_configured"] is False
    hosts_text = hosts_batch["nft_rules_text_before"]
    assert "127.0.0.53" not in hosts_text
    assert "udp dport 53" not in hosts_text
    assert "tcp dport 53" not in hosts_text
    assert hosts_batch["resolution"] == {
        host: [ip] for host, ip in expected_host_ips.items()
    }
    hosts_probes = _probe_map(hosts_batch)
    assert hosts_probes["dns_resolver_tcp_53"]["status"] == "blocked"
    assert hosts_probes["dns_resolver_tcp_53"]["result_class"] in {
        "timeout",
        "network_denied",
    }
    _assert_tls(hosts_batch["merchant_tls_evidence"], expected_leaf)
    hosts_name = hosts["name_evidence"]
    assert hosts_name["hosts_mapping"] == expected_host_ips
    assert hosts_name["resolv_conf"]["nameservers"] == []
    assert hosts_name["host_dns_modified"] is False
    assert hosts["resolution_source"] == "/etc/hosts"
    assert hosts["dns_query_capture_present"] is False
    assert hosts["dns_query_zero_claimed"] is False
    assert hosts["dns_transport_blocked_by_nft"] is True
    for flag in (
        "resolves_via_hosts_without_nameserver",
        "merchant_tls_verified_without_insecure_flags",
        "resolver_not_allowed_in_nft",
        "dns_transport_probe_blocked",
        "no_zero_claim_from_missing_capture",
        "nginx_reachability_separate_from_dns_capture",
    ):
        assert hosts["flags"][flag] is True, flag

    failed = cases["failed_resolution"]
    assert failed["ok"] is True
    failed_batch = failed["probe_batch"]
    _assert_probe_batch(failed_batch, mode="failed", rule_keys=dns_rule_keys)
    assert failed_batch["nginx_config_counts"]["delta"]["merchant.taler.test"] == 1
    failed_delta = failed_batch["dns_query_delta"]
    failed_res = failed_delta["resolver"]
    failed_up = failed_delta["upstream"]
    assert failed_res["capture_present"] is True
    assert failed_res["records_delta"] > 0
    assert failed_res["upstream_forwarded_delta"] == 0
    assert failed_res["by_rcode_delta"]["NXDOMAIN"] >= 3
    for host in expected_host_ips:
        assert failed_res["by_qname_delta"][host] >= 1
    assert failed_up["capture_present"] is False
    assert failed_up["records_delta"] is None
    assert failed_batch["dns_snapshot_after"]["upstream_process_configured"] is False
    assert 0 < failed["max_failure_elapsed_seconds"] <= runner.T12_RESOLUTION_MAX_SECONDS
    assert failed["resolution_attempts_policy"] == {"timeout_seconds": 1, "attempts": 1}
    failed_probes = _probe_map(failed_batch)
    failed_names = failed["failed_by_name_probe_names"]
    assert len(failed_names) >= 5
    for name in failed_names:
        probe = failed_probes[name]
        assert probe["status"] == "resolution_failed"
        assert probe["result_class"] == "name_resolution_failed"
        assert probe["resolved_addresses"] == []
        assert probe.get("http_status") is None
        assert probe.get("tls_verified") is not True
        assert 0 < probe["elapsed_seconds"] <= runner.T12_RESOLUTION_MAX_SECONDS
    control = failed["direct_ip_control_probe"]
    assert control["address"] == "127.0.0.13"
    _assert_tls(control, expected_leaf)
    exchange_direct = failed["exchange_direct_ip_probe"]
    assert exchange_direct["status"] == "blocked"
    assert exchange_direct["exchange_config_reached"] is False
    assert failed_batch["resolution"] == {
        "bank.taler.test": [],
        "exchange.taler.test": [],
        "merchant.taler.test": [],
        "unknown.taler.test": [],
    }
    assert failed["name_evidence"]["hosts_mapping"] == empty_hosts
    assert failed["name_evidence"]["resolv_conf"]["nameservers"] == ["127.0.0.53"]
    for flag in (
        "bounded_resolution_failure_no_connect",
        "direct_ip_tls_control_ok",
        "direct_ip_control_only_nginx_reachability",
        "exchange_direct_ip_denied",
        "resolver_queries_measured_no_forward",
    ):
        assert failed["flags"][flag] is True, flag

    tls_cmp = dns_comp["tls_comparison"]
    assert tls_cmp["same_leaf_sha256_across_working_modes"] is True
    assert tls_cmp["same_san_across_working_modes"] is True
    assert tls_cmp["same_tls_version_and_cipher_across_working_modes"] is True
    assert tls_cmp["failed_resolution_mode_no_tls_handshake"] is True
    assert tls_cmp["expected_merchant_leaf_sha256"] == expected_leaf
    working = tls_cmp["working_resolution_modes"]
    for mode_name in (
        "lab_dns_cold",
        "lab_dns_warm",
        "local_only_dns",
        "fixed_hosts",
        "baseline_lab_dns_payment",
    ):
        ev = working[mode_name]
        assert ev["leaf_sha256"] == expected_leaf, mode_name
        assert ev["server_hostname"] == "merchant.taler.test"
        assert "merchant.taler.test" in ev["subject_alt_name"]
    failed_mode = tls_cmp["failed_resolution_mode"]
    by_name = failed_mode["by_name_probe"]
    assert by_name["status"] == "resolution_failed"
    assert by_name.get("tls_verified") is not True

    baseline = dns_comp["baseline_payment"]
    assert baseline["ok"] is True
    order_created = baseline["order_created"]
    assert order_created["order_create_http_status"] in (200, 201)
    assert order_created["initial_order_status"] == "unpaid"
    assert order_created["order_detail_unauthorized_status"] in (401, 403)
    assert order_created["order_amount"] == "TESTKUDOS:1"
    assert order_created["entitlement_bytes"] == 100_000_000
    claim = baseline["claim"]
    assert claim["claim_requests_delta"] == 1
    assert claim["claim_statuses_delta"] == {"200": 1}
    assert claim["wait_bounded"] is True
    assert claim["wallet_state_major"] == "dialog"
    assert claim["wallet_state_minor"] == "proposed"
    payment = baseline["payment"]
    assert payment["ok"] is True
    assert payment["payment_evidence"]["receipt_verified"] is True
    wallet_db = payment["wallet_db"]
    assert wallet_db["status_done"] is True
    assert wallet_db["merchant_pay_sig_present"] is True
    assert wallet_db["timestamp_successful_pay_present"] is True
    assert wallet_db["download_present"] is True
    assert payment["wallet_balance"]["available"] == "TESTKUDOS:3"
    assert payment["pay_log_delta"]["pay_requests_delta"] == 1
    assert payment["pay_log_delta"]["status_200_delta"] == 1
    assert payment["pay_log_delta"]["status_504_delta"] == 0
    assert baseline["tasks_cleared"]["ok"] is True
    pre = baseline["pre_settlement"]
    assert pre["orders_summary"] == {
        "order_count": 1,
        "claimed_order_count": 0,
        "paid_order_count": 1,
        "order_status_counts": {"paid": 1},
        "list_paid_flag_counts": {"true": 1},
    }
    detail = pre["order_detail"]
    assert detail["order_status"] == "paid"
    assert detail["deposit_total"] == "TESTKUDOS:0"
    assert detail["last_payment_present"] is True
    assert detail["wired"] is False
    assert detail["refunded"] is False
    assert pre["balance"]["available"] == "TESTKUDOS:3"
    assert pre["transfer_count"] == 0
    assert pre["bank_exchange_credit_count"] == 0
    settlement = baseline["settlement"]
    steps = settlement["steps"]
    assert steps["step_exit_codes"] == {
        "aggregator": 0,
        "transfer": 0,
        "wirewatch": 0,
        "depositcheck": 0,
        "reconciliation": 0,
    }
    assert steps["timetravel_seconds"] >= 60
    assert settlement["transfer_count"] == 1
    transfers = settlement["transfers"]
    assert len(transfers) == 1
    transfer = transfers[0]
    assert transfer["credit_amount"] == "TESTKUDOS:1"
    assert transfer["confirmed"] is True
    assert transfer["transfer_serial_id_present"] is True
    assert transfer["execution_time_present"] is True
    bank_credit = settlement["bank_credit"]
    assert bank_credit["exchange_credit_count"] == 1
    assert bank_credit["exchange_credit_amounts"] == ["TESTKUDOS:1"]
    assert bank_credit["subject_matches_exchange"] is True
    assert bank_credit["credit_account_matches_merchant"] is True
    settled_detail = settlement["order_detail"]
    assert settled_detail["order_status"] == "paid"
    assert settled_detail["deposit_total"] == "TESTKUDOS:1"
    assert settled_detail["last_payment_present"] is True
    assert settled_detail["wired"] is True
    assert settled_detail["refunded"] is False
    assert settled_detail["order_detail_unauthorized_status"] in (401, 403)
    assert settlement["orders_summary"] == {
        "order_count": 1,
        "claimed_order_count": 0,
        "paid_order_count": 1,
        "order_status_counts": {"paid": 1},
        "list_paid_flag_counts": {"true": 1},
    }
    assert settlement["wallet_balance"]["available"] == "TESTKUDOS:3"
    task = settlement["wallet_task"]
    assert task["task_present"] is False
    assert task["matching_task_count"] == 0
    pay_dns = baseline["dns_query_delta_during_payment_separate_from_reachability"]
    pay_res = pay_dns["resolver"]
    pay_up = pay_dns["upstream"]
    assert pay_res["capture_present"] is True
    assert pay_up["capture_present"] is True
    assert pay_res["records_delta"] >= 1
    assert pay_dns["zero_inferred_from_missing_capture"] is False
    assert baseline["dns_queries_and_public_reachability_measured_separately"] is True
    pay_nginx = baseline["nginx_access_delta_during_payment"]
    assert pay_nginx["merchant.taler.test"] >= 1
    assert all(
        pay_nginx[host] >= 0
        for host in ("bank.taler.test", "exchange.taler.test", "merchant.taler.test")
    )
    assert baseline["restriction_persisted"] is True
    assert baseline["refresh_assessment"] == "deferred_to_T18-T20_not_conflated"
    for label in ("baseline_probes", "post_payment_probes"):
        batch = baseline[label]
        _assert_probe_batch(batch, mode="dns", rule_keys=dns_rule_keys)
        assert batch["nginx_config_counts"]["delta"]["merchant.taler.test"] >= 1

    separation = dns_comp["evidence_separation"]
    assert separation["dns_queries_source"] == "container_local_dns_server_query_log"
    assert (
        separation["public_reachability_source"]
        == "nginx_access_log_and_active_probe_http_status"
    )
    assert separation["zero_inferred_from_missing_capture"] is False
    assert separation["missing_capture_cases_never_claim_zero"] is True
    assert separation["host_dns_not_used_or_modified"] is True
    assert separation["runtime_container_only"] is True

    timeline = dns_comp["timeline"]
    assert isinstance(timeline, list) and timeline
    events = [entry["event"] for entry in timeline]
    for event_name in T12_TIMELINE_EVENTS:
        assert event_name in events
    positions = [events.index(name) for name in T12_TIMELINE_EVENTS]
    assert positions == sorted(positions)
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
