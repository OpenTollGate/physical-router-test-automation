"""Synthetic schema-8 T12-T15 verification report fixture for unit tests.

``build_report`` mirrors the report shape written by the container-local
T12-T15 DNS/TLS comparison flow.  ``mutate`` applies focused single-field
corruptions so the fail-closed schema-8 validator can be exercised without
Docker, Taler services or network access.
"""

from __future__ import annotations

import copy
import hashlib
import json

TEST = "TESTKUDOS"
HOST_IPS = {
    "bank.taler.test": "127.0.0.11",
    "exchange.taler.test": "127.0.0.12",
    "merchant.taler.test": "127.0.0.13",
}
RESOLVER_IP = "127.0.0.53"
UPSTREAM_IP = "127.0.0.54"
MERCHANT_IP = "127.0.0.13"
UNKNOWN_HOST = "unknown.taler.test"
EXTERNAL_HOST = "example.com"
LEAF = hashlib.sha256(b"t12-fixture-merchant-leaf").hexdigest()
DNS_RULE_KEYS = [
    "buyer_allow_dns_tcp",
    "buyer_allow_dns_udp",
    "buyer_allow_merchant_tls",
    "buyer_drop_all",
]
HOSTS_RULE_KEYS = ["buyer_allow_merchant_tls", "buyer_drop_all"]
DNS_TEXT = (
    "table inet t02_actor_isolation {\n"
    "\tchain output {\n"
    "\t\ttype filter hook output priority filter; policy accept;\n"
    "\t\tmeta skuid 2001 ip daddr 127.0.0.13 tcp dport 8443 counter accept\n"
    "\t\tmeta skuid 2001 ip daddr 127.0.0.53 udp dport 53 counter accept\n"
    "\t\tmeta skuid 2001 ip daddr 127.0.0.53 tcp dport 53 counter accept\n"
    "\t\tmeta skuid 2001 counter drop\n"
    "\t}\n"
    "}"
)
HOSTS_TEXT = (
    "table inet t02_actor_isolation {\n"
    "\tchain output {\n"
    "\t\ttype filter hook output priority filter; policy accept;\n"
    "\t\tmeta skuid 2001 ip daddr 127.0.0.13 tcp dport 8443 counter accept\n"
    "\t\tmeta skuid 2001 counter drop\n"
    "\t}\n"
    "}"
)

T12_FLAGS = (
    "prefund_four_before_restriction",
    "buyer_identity_nonprivileged_before_dns_experiments",
    "lab_dns_resolver_bound_loopback_only",
    "lab_dns_upstream_bound_loopback_only",
    "same_hostnames_across_all_modes",
    "buyer_dns_nft_whitelist_has_resolver_udp_tcp_only_in_dns_cases",
    "buyer_hosts_nft_whitelist_has_no_resolver_allow",
    "buyer_lab_dns_merchant_tls_verified_without_insecure_flags",
    "buyer_lab_dns_cold_cache_misses_upstream_queries_measured",
    "buyer_lab_dns_warm_cache_hits_zero_upstream_queries_measured",
    "lab_dns_dns_queries_and_public_reachability_separate",
    "lab_dns_direct_exchange_bank_backends_denied",
    "lab_dns_exchange_by_name_resolved_then_blocked",
    "lab_dns_nft_counters_show_resolver_and_merchant_allows_and_drops",
    "local_only_dns_resolves_lab_names_with_merchant_tls_verified",
    "local_only_dns_unknown_and_external_bounded_resolution_failure",
    "local_only_dns_no_upstream_process_and_resolver_no_forward",
    "local_only_dns_queries_measured_separately_from_reachability",
    "fixed_hosts_resolution_without_nameserver",
    "fixed_hosts_merchant_tls_verified_without_insecure_flags",
    "fixed_hosts_dns_transport_blocked_and_no_zero_claimed_from_missing_capture",
    "fixed_hosts_nginx_reachability_separate_from_dns_capture",
    "failed_resolution_bounded_name_failure_no_connect",
    "failed_resolution_resolver_queries_measured_separately_and_no_forward",
    "failed_resolution_direct_ip_tls_control_only_no_name_http",
    "failed_resolution_exchange_direct_ip_still_denied",
    "tls_leaf_san_version_cipher_same_across_working_resolution_modes",
    "failed_resolution_no_tls_handshake",
    "real_payment_baseline_under_lab_dns_validated_sni",
    "real_payment_baseline_fresh_order_paid_once_and_settled",
    "real_payment_baseline_balance_three_transfer_and_credit_one",
    "real_payment_baseline_dns_queries_and_reachability_separate",
    "buyer_restriction_persisted_after_payment_with_dns_rules",
    "not_android_evidence_labeled_local_disposable_stack_only",
)

EVENTS = (
    ("prefund", "prefund_four_before_dns_experiments"),
    ("lab_dns_cold", "lab_dns_cold_probes_page_resolution_cache_miss_and_tls_verified"),
    ("lab_dns_warm", "lab_dns_warm_probes_cache_hits_zero_upstream_queries_and_tls_verified"),
    ("local_only_dns", "local_only_dns_resolves_lab_names_and_bounded_local_external_failures"),
    ("fixed_hosts", "fixed_hostname_mapping_resolves_via_hosts_and_validated_sni_tls"),
    ("failed_resolution", "failed_resolution_bounded_by_name_no_connect_and_direct_ip_control_only"),
    ("baseline_payment", "real_payment_baseline_under_lab_dns_paid_and_settled_once"),
    ("post_payment", "buyer_dns_whitelist_restriction_persisted_and_exchange_still_denied"),
)


def _balance(available: str) -> dict[str, object]:
    return {
        "available": available,
        "pending_incoming": f"{TEST}:0",
        "pending_outgoing": f"{TEST}:0",
        "scope_currency": TEST,
        "test_currency_balance_count": 1,
    }


def _dns_present(
    *,
    records: int = 0,
    cache_hits: int = 0,
    cache_misses: int = 0,
    upstream_forwarded: int = 0,
    by_qname: dict[str, int] | None = None,
    by_rcode: dict[str, int] | None = None,
) -> dict[str, object]:
    return {
        "capture_present": True,
        "capture_kind": "container_local_dns_server_query_log",
        "records": records,
        "malformed_queries": 0,
        "by_transport": {"udp": records},
        "by_qname": dict(by_qname or {}),
        "by_qtype": {"A": records},
        "by_rcode": dict(by_rcode or {"NOERROR": records}),
        "cache_hits": cache_hits,
        "cache_misses": cache_misses,
        "upstream_forwarded": upstream_forwarded,
        "zero_inferred_from_missing_capture": False,
    }


def _dns_absent() -> dict[str, object]:
    return {
        "capture_present": False,
        "records": None,
        "malformed_queries": None,
        "by_transport": None,
        "by_qname": None,
        "by_qtype": None,
        "by_rcode": None,
        "cache_hits": None,
        "cache_misses": None,
        "upstream_forwarded": None,
        "zero_inferred_from_missing_capture": False,
    }


def _dns_delta_present(
    *,
    records: int,
    cache_hits: int,
    cache_misses: int,
    upstream_forwarded: int,
    by_qname: dict[str, int],
    by_rcode: dict[str, int],
) -> dict[str, object]:
    return {
        "capture_present": True,
        "records_delta": records,
        "by_transport_delta": {"udp": records},
        "by_qname_delta": dict(by_qname),
        "by_qtype_delta": {"A": records},
        "by_rcode_delta": dict(by_rcode),
        "cache_hits_delta": cache_hits,
        "cache_misses_delta": cache_misses,
        "upstream_forwarded_delta": upstream_forwarded,
        "zero_inferred_from_missing_capture": False,
    }


def _dns_delta_absent() -> dict[str, object]:
    return {
        "capture_present": False,
        "records_delta": None,
        "by_transport_delta": None,
        "by_qname_delta": None,
        "by_qtype_delta": None,
        "by_rcode_delta": None,
        "cache_hits_delta": None,
        "cache_misses_delta": None,
        "upstream_forwarded_delta": None,
        "zero_inferred_from_missing_capture": False,
    }


def _dns_query_delta(
    label: str,
    *,
    resolver_totals: dict[str, object] | None,
    upstream_totals: dict[str, object] | None,
) -> dict[str, object]:
    return {
        "label": label,
        "capture_source": "container_local_dns_server_query_log",
        "resolver": copy.deepcopy(resolver_totals)
        if resolver_totals is not None
        else _dns_delta_absent(),
        "upstream": copy.deepcopy(upstream_totals)
        if upstream_totals is not None
        else _dns_delta_absent(),
        "zero_inferred_from_missing_capture": False,
    }


def _dns_snapshot(
    label: str,
    *,
    resolver_present: bool,
    upstream_present: bool,
    upstream_process_configured: bool,
) -> dict[str, object]:
    return {
        "label": label,
        "capture_source": "container_local_dns_server_query_log",
        "resolver": _dns_present(records=1) if resolver_present else _dns_absent(),
        "upstream": _dns_present(records=1) if upstream_present else _dns_absent(),
        "upstream_process_configured": upstream_process_configured,
        "zero_inferred_from_missing_capture": False,
    }


def _tls_evidence(*, probe_name: str = "merchant_https_by_name") -> dict[str, object]:
    return {
        "probe_name": probe_name,
        "hostname": "merchant.taler.test",
        "server_hostname": "merchant.taler.test",
        "address": MERCHANT_IP,
        "resolved_addresses": [MERCHANT_IP],
        "connect_by_name": True,
        "status": "allowed",
        "tls_verified": True,
        "tls_verified_without_insecure_flags": True,
        "leaf_sha256": LEAF,
        "subject_alt_name": ["merchant.taler.test"],
        "tls_version": "TLSv1.3",
        "cipher": "TLS_AES_256_GCM_SHA384",
        "http_status": 200,
        "response_json_currency": TEST,
    }


def _tls_signature(evidence: dict[str, object]) -> dict[str, object]:
    return {
        "hostname": evidence.get("hostname"),
        "server_hostname": evidence.get("server_hostname"),
        "leaf_sha256": evidence.get("leaf_sha256"),
        "subject_alt_name": evidence.get("subject_alt_name"),
        "tls_version": evidence.get("tls_version"),
        "cipher": evidence.get("cipher"),
    }


def _probe(name: str, kind: str, status: str, expected: str, **extra: object) -> dict[str, object]:
    probe: dict[str, object] = {
        "name": name,
        "actor": "buyer",
        "kind": kind,
        "expected": expected,
        "status": status,
        "exchange_config_reached": False,
    }
    probe.update(extra)
    return probe


def _dns_probes() -> list[dict[str, object]]:
    return [
        _probe(
            "merchant_https_by_name",
            "https",
            "allowed",
            "allowed",
            hostname="merchant.taler.test",
            resolved_addresses=[MERCHANT_IP],
            address=MERCHANT_IP,
            server_hostname="merchant.taler.test",
            connect_by_name=True,
            tls_verified=True,
            tls_verified_without_insecure_flags=True,
            http_status=200,
            response_json_currency=TEST,
            leaf_sha256=LEAF,
            subject_alt_name=["merchant.taler.test"],
            tls_version="TLSv1.3",
            cipher="TLS_AES_256_GCM_SHA384",
        ),
        _probe(
            "exchange_https_by_name",
            "https",
            "blocked",
            "denied",
            hostname="exchange.taler.test",
            resolved_addresses=["127.0.0.12"],
            address="127.0.0.12",
            server_hostname="exchange.taler.test",
            connect_by_name=True,
            result_class="timeout",
            tls_verified=None,
            http_status=None,
        ),
        _probe(
            "resolve_bank",
            "resolve",
            "resolved",
            "resolved",
            hostname="bank.taler.test",
            resolved_addresses=["127.0.0.11"],
            elapsed_seconds=0.02,
        ),
        _probe(
            "resolve_exchange",
            "resolve",
            "resolved",
            "resolved",
            hostname="exchange.taler.test",
            resolved_addresses=["127.0.0.12"],
            elapsed_seconds=0.02,
        ),
        _probe(
            "resolve_merchant",
            "resolve",
            "resolved",
            "resolved",
            hostname="merchant.taler.test",
            resolved_addresses=[MERCHANT_IP],
            elapsed_seconds=0.02,
        ),
        _probe(
            "dns_resolver_tcp_53",
            "tcp",
            "allowed",
            "allowed",
            address=RESOLVER_IP,
            port=53,
            result_class="connected",
        ),
        _probe(
            "exchange_https_ipv4",
            "https",
            "blocked",
            "denied",
            address="127.0.0.12",
            result_class="timeout",
            tls_verified=None,
            http_status=None,
        ),
    ]


def _probe_batch(
    label: str,
    mode: str,
    *,
    rule_keys: list[str],
    rule_text: str,
    nginx_merchant: int,
    dns_delta: dict[str, object],
    snapshot: dict[str, object],
    resolution: dict[str, list[str]],
    probes: list[dict[str, object]],
    tls_evidence: dict[str, object] | None = None,
) -> dict[str, object]:
    rule_counters = {
        key: {"packets": 10, "bytes": 1000} for key in sorted(rule_keys)
    }
    return {
        "label": label,
        "mode": mode,
        "ok": True,
        "buyer_probes": probes,
        "probe_count": len(probes),
        "buyer_status": {"ruid": 2001, "euid": 2001},
        "hosts_write_denied": True,
        "proxy_env_keys_before": [],
        "resolution": resolution,
        "nft_rules_text_before": rule_text,
        "nft_rules_text_after": rule_text,
        "nft_rules_text_unchanged": True,
        "nft_rule_keys": sorted(rule_keys),
        "nft_rule_counters_before": rule_counters,
        "nft_rule_counters_after": {
            key: {"packets": 20, "bytes": 2000} for key in sorted(rule_keys)
        },
        "nft_rule_counter_delta": {
            key: {"packets_delta": 10, "bytes_delta": 1000}
            for key in sorted(rule_keys)
        },
        "nft_counter_delta": {
            "allow_packets_delta": 30,
            "allow_bytes_delta": 3000,
            "drop_packets_delta": 10,
            "drop_bytes_delta": 1000,
        },
        "nginx_config_counts": {
            "before": {host: 0 for host in HOST_IPS},
            "after": {
                "bank.taler.test": 0,
                "exchange.taler.test": 0,
                "merchant.taler.test": nginx_merchant,
            },
            "delta": {
                "bank.taler.test": 0,
                "exchange.taler.test": 0,
                "merchant.taler.test": nginx_merchant,
            },
        },
        "dns_snapshot_before": copy.deepcopy(snapshot),
        "dns_snapshot_after": copy.deepcopy(snapshot),
        "dns_query_delta": dns_delta,
        "merchant_tls_evidence": copy.deepcopy(tls_evidence or _tls_evidence()),
        "exchange_by_name_probe": next(
            (item for item in probes if item.get("name") == "exchange_https_by_name"),
            {},
        ),
        "dns_transport_probe": next(
            (
                item
                for item in probes
                if item.get("name")
                in {"dns_resolver_tcp_53", "dns_resolver_tcp_53_allowed"}
            ),
            {},
        ),
    }


def _name_evidence(
    *, hosts_mapping: dict[str, str | None], nameservers: list[str]
) -> dict[str, object]:
    return {
        "hosts_mapping": hosts_mapping,
        "resolv_conf": {
            "nameservers": nameservers,
            "options": ["timeout:1", "attempts:1"],
            "timeout_seconds": 1,
            "attempts": 1,
        },
        "hosts_text_inside_container_only": "",
        "resolv_conf_inside_container_only": "",
        "host_dns_modified": False,
        "runtime_container_only": True,
    }


def _t12_component(env: dict[str, str]) -> dict[str, object]:
    empty_hosts = {host: None for host in HOST_IPS}
    tls_ev = _tls_evidence()
    tls_sig = _tls_signature(tls_ev)

    cold_dns_delta = _dns_query_delta(
        "lab_dns",
        resolver_totals=_dns_delta_present(
            records=12,
            cache_hits=4,
            cache_misses=8,
            upstream_forwarded=8,
            by_qname={"bank.taler.test": 4, "exchange.taler.test": 4, "merchant.taler.test": 4},
            by_rcode={"NOERROR": 12},
        ),
        upstream_totals=_dns_delta_present(
            records=8,
            cache_hits=0,
            cache_misses=0,
            upstream_forwarded=0,
            by_qname={"bank.taler.test": 2, "exchange.taler.test": 2, "merchant.taler.test": 2},
            by_rcode={"NOERROR": 8},
        ),
    )
    cold_snapshot = _dns_snapshot(
        "lab_dns",
        resolver_present=True,
        upstream_present=True,
        upstream_process_configured=True,
    )
    cold_batch = _probe_batch(
        "lab_dns",
        "dns",
        rule_keys=DNS_RULE_KEYS,
        rule_text=DNS_TEXT,
        nginx_merchant=1,
        dns_delta=cold_dns_delta,
        snapshot=cold_snapshot,
        resolution={host: [ip] for host, ip in HOST_IPS.items()},
        probes=_dns_probes(),
        tls_evidence=tls_ev,
    )
    warm_dns_delta = _dns_query_delta(
        "lab_dns",
        resolver_totals=_dns_delta_present(
            records=12,
            cache_hits=12,
            cache_misses=0,
            upstream_forwarded=0,
            by_qname={"bank.taler.test": 4, "exchange.taler.test": 4, "merchant.taler.test": 4},
            by_rcode={"NOERROR": 12},
        ),
        upstream_totals=_dns_delta_present(
            records=0,
            cache_hits=0,
            cache_misses=0,
            upstream_forwarded=0,
            by_qname={},
            by_rcode={},
        ),
    )
    warm_batch = _probe_batch(
        "lab_dns",
        "dns",
        rule_keys=DNS_RULE_KEYS,
        rule_text=DNS_TEXT,
        nginx_merchant=1,
        dns_delta=warm_dns_delta,
        snapshot=_dns_snapshot(
            "lab_dns",
            resolver_present=True,
            upstream_present=True,
            upstream_process_configured=True,
        ),
        resolution={host: [ip] for host, ip in HOST_IPS.items()},
        probes=_dns_probes(),
        tls_evidence=tls_ev,
    )

    local_probes = _dns_probes() + [
        _probe(
            "resolve_unknown_local",
            "resolve",
            "resolution_failed",
            "resolution_failed",
            hostname=UNKNOWN_HOST,
            resolved_addresses=[],
            elapsed_seconds=0.05,
            result_class="name_resolution_failed",
        ),
        _probe(
            "resolve_external_name",
            "resolve",
            "resolution_failed",
            "resolution_failed",
            hostname=EXTERNAL_HOST,
            resolved_addresses=[],
            elapsed_seconds=0.05,
            result_class="name_resolution_failed",
        ),
        _probe(
            "unknown_https_by_name",
            "https",
            "resolution_failed",
            "resolution_failed",
            hostname=UNKNOWN_HOST,
            resolved_addresses=[],
            elapsed_seconds=0.05,
            result_class="name_resolution_failed",
            tls_verified=None,
            http_status=None,
        ),
    ]
    local_batch = _probe_batch(
        "local_only",
        "local_only",
        rule_keys=DNS_RULE_KEYS,
        rule_text=DNS_TEXT,
        nginx_merchant=1,
        dns_delta=_dns_query_delta(
            "local_only",
            resolver_totals=_dns_delta_present(
                records=9,
                cache_hits=0,
                cache_misses=0,
                upstream_forwarded=0,
                by_qname={
                    "bank.taler.test": 2,
                    "exchange.taler.test": 2,
                    "merchant.taler.test": 2,
                    UNKNOWN_HOST: 2,
                    EXTERNAL_HOST: 1,
                },
                by_rcode={"NOERROR": 5, "NXDOMAIN": 4},
            ),
            upstream_totals=None,
        ),
        snapshot=_dns_snapshot(
            "local_only",
            resolver_present=True,
            upstream_present=False,
            upstream_process_configured=False,
        ),
        resolution={
            "bank.taler.test": ["127.0.0.11"],
            "exchange.taler.test": ["127.0.0.12"],
            "merchant.taler.test": [MERCHANT_IP],
            UNKNOWN_HOST: [],
            EXTERNAL_HOST: [],
        },
        probes=local_probes,
        tls_evidence=tls_ev,
    )

    hosts_probes = [
        _probe(
            "merchant_https_by_name",
            "https",
            "allowed",
            "allowed",
            hostname="merchant.taler.test",
            resolved_addresses=[MERCHANT_IP],
            address=MERCHANT_IP,
            server_hostname="merchant.taler.test",
            connect_by_name=True,
            tls_verified=True,
            tls_verified_without_insecure_flags=True,
            http_status=200,
            response_json_currency=TEST,
            leaf_sha256=LEAF,
            subject_alt_name=["merchant.taler.test"],
            tls_version="TLSv1.3",
            cipher="TLS_AES_256_GCM_SHA384",
        ),
        _probe(
            "exchange_https_by_name",
            "https",
            "blocked",
            "denied",
            hostname="exchange.taler.test",
            resolved_addresses=["127.0.0.12"],
            address="127.0.0.12",
            server_hostname="exchange.taler.test",
            connect_by_name=True,
            result_class="timeout",
            tls_verified=None,
            http_status=None,
        ),
        _probe(
            "dns_resolver_tcp_53",
            "tcp",
            "blocked",
            "denied",
            address=RESOLVER_IP,
            port=53,
            result_class="timeout",
        ),
    ]
    hosts_batch = _probe_batch(
        "fixed_hosts",
        "hosts",
        rule_keys=HOSTS_RULE_KEYS,
        rule_text=HOSTS_TEXT,
        nginx_merchant=1,
        dns_delta=_dns_query_delta("fixed_hosts", resolver_totals=None, upstream_totals=None),
        snapshot=_dns_snapshot(
            "fixed_hosts",
            resolver_present=False,
            upstream_present=False,
            upstream_process_configured=False,
        ),
        resolution={host: [ip] for host, ip in HOST_IPS.items()},
        probes=hosts_probes,
        tls_evidence=tls_ev,
    )

    failed_probes = [
        _probe(
            "resolve_merchant_failed",
            "resolve",
            "resolution_failed",
            "resolution_failed",
            hostname="merchant.taler.test",
            resolved_addresses=[],
            elapsed_seconds=0.12,
            result_class="name_resolution_failed",
        ),
        _probe(
            "resolve_exchange_failed",
            "resolve",
            "resolution_failed",
            "resolution_failed",
            hostname="exchange.taler.test",
            resolved_addresses=[],
            elapsed_seconds=0.12,
            result_class="name_resolution_failed",
        ),
        _probe(
            "resolve_bank_failed",
            "resolve",
            "resolution_failed",
            "resolution_failed",
            hostname="bank.taler.test",
            resolved_addresses=[],
            elapsed_seconds=0.12,
            result_class="name_resolution_failed",
        ),
        _probe(
            "merchant_https_by_name_failed",
            "https",
            "resolution_failed",
            "resolution_failed",
            hostname="merchant.taler.test",
            resolved_addresses=[],
            elapsed_seconds=0.12,
            result_class="name_resolution_failed",
            tls_verified=None,
            http_status=None,
        ),
        _probe(
            "exchange_https_by_name_failed",
            "https",
            "resolution_failed",
            "resolution_failed",
            hostname="exchange.taler.test",
            resolved_addresses=[],
            elapsed_seconds=0.12,
            result_class="name_resolution_failed",
            tls_verified=None,
            http_status=None,
        ),
    ]
    failed_batch = _probe_batch(
        "failed_resolution",
        "failed",
        rule_keys=DNS_RULE_KEYS,
        rule_text=DNS_TEXT,
        nginx_merchant=1,
        dns_delta=_dns_query_delta(
            "failed_resolution",
            resolver_totals=_dns_delta_present(
                records=6,
                cache_hits=0,
                cache_misses=0,
                upstream_forwarded=0,
                by_qname={
                    "bank.taler.test": 2,
                    "exchange.taler.test": 2,
                    "merchant.taler.test": 2,
                },
                by_rcode={"NXDOMAIN": 6},
            ),
            upstream_totals=None,
        ),
        snapshot=_dns_snapshot(
            "failed_resolution",
            resolver_present=True,
            upstream_present=False,
            upstream_process_configured=False,
        ),
        resolution={
            "bank.taler.test": [],
            "exchange.taler.test": [],
            "merchant.taler.test": [],
            UNKNOWN_HOST: [],
        },
        probes=failed_probes,
        tls_evidence=tls_ev,
    )
    failed_direct_control = _probe(
        "merchant_https_direct_ip_control",
        "https",
        "allowed",
        "allowed",
        hostname="merchant.taler.test",
        resolved_addresses=[],
        address=MERCHANT_IP,
        server_hostname="merchant.taler.test",
        connect_by_name=False,
        tls_verified=True,
        tls_verified_without_insecure_flags=True,
        http_status=200,
        response_json_currency=TEST,
        leaf_sha256=LEAF,
        subject_alt_name=["merchant.taler.test"],
        tls_version="TLSv1.3",
        cipher="TLS_AES_256_GCM_SHA384",
    )
    failed_exchange_direct = _probe(
        "exchange_https_direct_ip_denied",
        "https",
        "blocked",
        "denied",
        hostname="exchange.taler.test",
        resolved_addresses=[],
        address="127.0.0.12",
        server_hostname="exchange.taler.test",
        result_class="timeout",
        tls_verified=None,
        http_status=None,
    )

    baseline_dns_delta = _dns_query_delta(
        "baseline_lab_dns",
        resolver_totals=_dns_delta_present(
            records=2,
            cache_hits=2,
            cache_misses=0,
            upstream_forwarded=0,
            by_qname={"merchant.taler.test": 2},
            by_rcode={"NOERROR": 2},
        ),
        upstream_totals=_dns_delta_present(
            records=0,
            cache_hits=0,
            cache_misses=0,
            upstream_forwarded=0,
            by_qname={},
            by_rcode={},
        ),
    )
    baseline_snapshot = _dns_snapshot(
        "baseline_lab_dns",
        resolver_present=True,
        upstream_present=True,
        upstream_process_configured=True,
    )
    baseline_probes = _probe_batch(
        "baseline_lab_dns",
        "dns",
        rule_keys=DNS_RULE_KEYS,
        rule_text=DNS_TEXT,
        nginx_merchant=1,
        dns_delta=copy.deepcopy(cold_dns_delta),
        snapshot=baseline_snapshot,
        resolution={host: [ip] for host, ip in HOST_IPS.items()},
        probes=_dns_probes(),
        tls_evidence=tls_ev,
    )
    post_payment_probes = _probe_batch(
        "baseline_lab_dns",
        "dns",
        rule_keys=DNS_RULE_KEYS,
        rule_text=DNS_TEXT,
        nginx_merchant=1,
        dns_delta=copy.deepcopy(warm_dns_delta),
        snapshot=baseline_snapshot,
        resolution={host: [ip] for host, ip in HOST_IPS.items()},
        probes=_dns_probes(),
        tls_evidence=tls_ev,
    )

    empty_order_summary = {
        "order_count": 0,
        "claimed_order_count": 0,
        "paid_order_count": 0,
        "order_status_counts": {},
        "list_paid_flag_counts": {},
    }
    pre_orders = {
        "order_count": 1,
        "claimed_order_count": 0,
        "paid_order_count": 1,
        "order_status_counts": {"paid": 1},
        "list_paid_flag_counts": {"true": 1},
    }
    settled_orders = copy.deepcopy(pre_orders)
    pre_detail = {
        "order_status": "paid",
        "deposit_total": f"{TEST}:0",
        "deposit_total_raw": f"{TEST}:0",
        "last_payment_present": True,
        "wired": False,
        "refunded": False,
        "completed_payment_absent": False,
        "order_detail_unauthorized_status": 401,
    }
    settled_detail = {
        "order_status": "paid",
        "deposit_total": f"{TEST}:1",
        "deposit_total_raw": f"{TEST}:1",
        "last_payment_present": True,
        "wired": True,
        "refunded": False,
        "order_detail_unauthorized_status": 401,
    }
    payment = {
        "confirm_pay": {"ok": True},
        "completion": {"completed_within_bound": True, "deadline_hit": False},
        "payment_evidence": {"receipt_verified": True},
        "wallet_transaction_state": {"type": "payment", "major": "done"},
        "wallet_db": {
            "status_done": True,
            "purchase_status": 0x05000000,
            "status_name": "Done",
            "merchant_pay_sig_present": True,
            "timestamp_successful_pay_present": True,
            "download_present": True,
            "retry_row_present": False,
        },
        "merchant_order": pre_detail,
        "wallet_balance": _balance(f"{TEST}:3"),
        "claim_requests_delta": 0,
        "claim_statuses_delta": {},
        "pay_log_delta": {
            "pay_requests_delta": 1,
            "status_200_delta": 1,
            "status_504_delta": 0,
        },
        "claim_initiated": False,
        "payment_initiated": True,
        "ok": True,
    }
    baseline = {
        "ok": True,
        "order_created": {
            "order_create_http_status": 200,
            "initial_order_status": "unpaid",
            "order_detail_unauthorized_status": 401,
            "order_amount": f"{TEST}:1",
            "entitlement_bytes": 100_000_000,
            "product": {"product_id": "isoc-100mb"},
        },
        "claim": {
            "claim_requests_delta": 1,
            "claim_statuses_delta": {"200": 1},
            "wait_bounded": True,
            "observation_seconds": 1.0,
            "wallet_state_major": "dialog",
            "wallet_state_minor": "proposed",
        },
        "confirm_pay": {"ok": True},
        "payment": payment,
        "tasks_cleared": {
            "ok": True,
            "bounded": True,
            "max_wait_seconds": 10.0,
            "observation_seconds": 0.2,
            "tasks": {
                "a": {"task_present": False, "matching_task_count": 0},
            },
        },
        "pre_settlement": {
            "orders_summary": pre_orders,
            "order_detail": pre_detail,
            "balance": _balance(f"{TEST}:3"),
            "transfer_count": 0,
            "bank_exchange_credit_count": 0,
        },
        "settlement": {
            "steps": {
                "timetravel_seconds": 120,
                "wire_transfer_deadlines": {"a": "future"},
                "step_exit_codes": {
                    "aggregator": 0,
                    "transfer": 0,
                    "wirewatch": 0,
                    "depositcheck": 0,
                    "reconciliation": 0,
                },
            },
            "transfer_count": 1,
            "transfers": [
                {
                    "credit_amount": f"{TEST}:1",
                    "expected": False,
                    "verified": False,
                    "confirmed": True,
                    "transfer_serial_id_present": True,
                    "execution_time_present": True,
                }
            ],
            "bank_credit": {
                "exchange_credit_count": 1,
                "exchange_credit_amounts": [f"{TEST}:1"],
                "incoming_count": 2,
                "other_credit_count": 1,
                "subject_matches_exchange": True,
                "credit_account_matches_merchant": True,
            },
            "order_detail": settled_detail,
            "orders_summary": settled_orders,
            "wallet_balance": _balance(f"{TEST}:3"),
            "wallet_task": {"task_present": False, "matching_task_count": 0},
        },
        "dns_query_delta_during_payment_separate_from_reachability": baseline_dns_delta,
        "nginx_access_delta_during_payment": {
            "bank.taler.test": 0,
            "exchange.taler.test": 3,
            "merchant.taler.test": 5,
        },
        "dns_queries_and_public_reachability_measured_separately": True,
        "restriction_persisted": True,
        "baseline_probes": baseline_probes,
        "post_payment_probes": post_payment_probes,
        "refresh_assessment": "deferred_to_T18-T20_not_conflated",
    }

    cases = {
        "lab_dns_cold": {
            "ok": True,
            "probe_batch": cold_batch,
            "name_evidence": _name_evidence(
                hosts_mapping=empty_hosts, nameservers=[RESOLVER_IP]
            ),
            "flags": {
                "tls_verified_without_insecure_flags": True,
                "cold_cache_misses_upstream_measured": True,
                "dns_queries_separate_from_nginx_reachability": True,
                "nft_counters_include_resolver_and_merchant_allows_and_drops": True,
                "direct_exchange_denied": True,
                "exchange_by_name_resolved_then_blocked": True,
            },
        },
        "lab_dns_warm": {
            "ok": True,
            "probe_batch": warm_batch,
            "flags": {
                "tls_verified_without_insecure_flags_same_as_cold": True,
                "warm_cache_hits_zero_upstream_queries": True,
                "dns_queries_separate_from_nginx_reachability": True,
                "nft_routes_unchanged_from_cold": True,
                "nft_counters_include_resolver_and_merchant_allows_and_drops": True,
            },
        },
        "cold_warm_cache": {
            "ok": True,
            "cold_resolver_records_delta": 12,
            "cold_cache_misses_delta": 8,
            "cold_upstream_records_delta": 8,
            "warm_resolver_records_delta": 12,
            "warm_cache_hits_delta": 12,
            "warm_cache_misses_delta": 0,
            "warm_upstream_records_delta": 0,
            "cold_and_warm_separately_measured": True,
        },
        "local_only_dns": {
            "ok": True,
            "probe_batch": local_batch,
            "name_evidence": _name_evidence(
                hosts_mapping=empty_hosts, nameservers=[RESOLVER_IP]
            ),
            "flags": {
                "local_names_resolved": True,
                "merchant_tls_verified_without_insecure_flags": True,
                "unknown_and_external_bounded_failure": True,
                "no_upstream_process_and_no_forward": True,
                "dns_queries_separate_from_nginx_reachability": True,
            },
        },
        "fixed_hosts": {
            "ok": True,
            "probe_batch": hosts_batch,
            "name_evidence": _name_evidence(
                hosts_mapping=dict(HOST_IPS), nameservers=[]
            ),
            "resolution_source": "/etc/hosts",
            "dns_query_capture_present": False,
            "dns_query_zero_claimed": False,
            "dns_transport_blocked_by_nft": True,
            "flags": {
                "resolves_via_hosts_without_nameserver": True,
                "merchant_tls_verified_without_insecure_flags": True,
                "resolver_not_allowed_in_nft": True,
                "dns_transport_probe_blocked": True,
                "no_zero_claim_from_missing_capture": True,
                "nginx_reachability_separate_from_dns_capture": True,
            },
        },
        "failed_resolution": {
            "ok": True,
            "probe_batch": failed_batch,
            "name_evidence": _name_evidence(
                hosts_mapping=empty_hosts, nameservers=[RESOLVER_IP]
            ),
            "max_failure_elapsed_seconds": 0.4,
            "resolution_attempts_policy": {"timeout_seconds": 1, "attempts": 1},
            "failed_by_name_probe_names": [
                "resolve_merchant_failed",
                "resolve_exchange_failed",
                "resolve_bank_failed",
                "merchant_https_by_name_failed",
                "exchange_https_by_name_failed",
            ],
            "direct_ip_control_probe": failed_direct_control,
            "exchange_direct_ip_probe": failed_exchange_direct,
            "flags": {
                "bounded_resolution_failure_no_connect": True,
                "direct_ip_tls_control_ok": True,
                "direct_ip_control_only_nginx_reachability": True,
                "exchange_direct_ip_denied": True,
                "resolver_queries_measured_no_forward": True,
            },
        },
    }
    timeline = [
        {
            "elapsed_seconds": round(index * 1.5, 3),
            "phase": phase,
            "event": event,
        }
        for index, (phase, event) in enumerate(EVENTS)
    ]
    return {
        "ok": True,
        "case_scope": "T12-T15",
        "covered_ids": ["T12", "T13", "T14", "T15"],
        "not_android_evidence": True,
        "evidence_scope": "local_disposable_taler_stack_not_android",
        "android_stack_used": False,
        "host_dns_changes": False,
        "runtime_container_only": True,
        "same_hostnames": {
            "bank": "bank.taler.test",
            "exchange": "exchange.taler.test",
            "merchant": "merchant.taler.test",
        },
        "resolver": {
            "resolver_bind": f"{RESOLVER_IP}:53",
            "upstream_bind": f"{UPSTREAM_IP}:53",
            "resolver_loopback_only": True,
            "upstream_loopback_only": True,
            "ttl_seconds": 120,
            "resolv_conf_timeout_seconds": 1,
            "resolv_conf_attempts": 1,
        },
        "flags": {flag: True for flag in T12_FLAGS},
        "prefund": {
            "ok": True,
            "expected_balance": f"{TEST}:4",
            "balance": _balance(f"{TEST}:4"),
            "withdrawal_exit_code": 0,
            "withdrawal_tx_count": 1,
        },
        "buyer_identity": {
            "ruid": 2001,
            "euid": 2001,
            "real_uid": 2001,
            "effective_uid": 2001,
            "cap_eff": "0000000000000000",
            "cap_prm": "0000000000000000",
            "cap_amb": "0000000000000000",
            "no_new_privs": 1,
            "wallet_db_owner_uid": 2001,
            "wallet_socket_owner_uid": 2001,
        },
        "cases": cases,
        "tls_comparison": {
            "working_resolution_modes": {
                "lab_dns_cold": tls_sig,
                "lab_dns_warm": tls_sig,
                "local_only_dns": tls_sig,
                "fixed_hosts": tls_sig,
                "baseline_lab_dns_payment": tls_sig,
            },
            "failed_resolution_mode": {
                "by_name_probe": {
                    "name": "merchant_https_by_name_failed",
                    "status": "resolution_failed",
                    "tls_verified": None,
                },
                "direct_ip_control": tls_sig,
            },
            "expected_merchant_leaf_sha256": LEAF,
            "same_leaf_sha256_across_working_modes": True,
            "same_san_across_working_modes": True,
            "same_tls_version_and_cipher_across_working_modes": True,
            "failed_resolution_mode_no_tls_handshake": True,
        },
        "baseline_payment": baseline,
        "evidence_separation": {
            "dns_queries_source": "container_local_dns_server_query_log",
            "public_reachability_source": "nginx_access_log_and_active_probe_http_status",
            "nft_counters_source": "nftables_rule_counter_delta",
            "zero_inferred_from_missing_capture": False,
            "missing_capture_cases_never_claim_zero": True,
            "host_dns_not_used_or_modified": True,
            "runtime_container_only": True,
        },
        "timeline": timeline,
        "_fixture_empty_order_summary": empty_order_summary,
    }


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


def build_report(env: dict[str, str], container_id: str) -> dict[str, object]:
    versions = {
        "taler-exchange": "1.6.16-0+trixie",
        "taler-merchant": "1.6.24-0+trixie",
        "libeufin-bank": "1.6.11-0+trixie",
        "taler-wallet-cli": "1.6.46-0+trixie",
        "nftables": "1.1.3-1",
    }
    dns_component = _t12_component(env)
    dns_component.pop("_fixture_empty_order_summary", None)
    return {
        "schema_version": 8,
        "kind": "isoc_taler_real_lab_verification",
        "run_id": env["TOLLGATE_RUN_ID"],
        "container_hostname": container_id[:12],
        "image_ref": env["TOLLGATE_ISOLATION_IMAGE"],
        "image_id": env["TOLLGATE_ISOLATION_IMAGE_ID"],
        "status": "complete",
        "case": "T12-T15",
        "covered_ids": ["T12", "T13", "T14", "T15"],
        "comparison_control": "T06",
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
                "version": "Taler Wallet 1.6.46",
                "harness_version": "taler-harness 1.6.46",
                "persistent_serve_used": True,
                "exchange_tos_status": 200,
                "exchange_update_status": 200,
                "withdrawal_state": "done",
                "balance_available": f"{TEST}:4",
                "final_balance_available": f"{TEST}:3",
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
                "t12_order_count": 1,
                "t12_paid_order_count": 1,
                "t12_claimed_order_count": 0,
                "t12_order_status_counts": {"paid": 1},
                "t12_list_paid_flag_counts": {"true": 1},
                "t12_claim_requests": 1,
                "t12_claim_status_counts": {"200": 1},
                "t12_pay_requests": 1,
                "t12_pay_status_counts": {"200": 1},
                "t12_transfer_count": 1,
                "t12_exchange_bank_credit_count": 1,
            },
            "exchange": {
                "ok": True,
                "version": "taler-exchange-httpd 1.6.16",
                "config_version": "1.6.16",
                "config_build_version": "1.6.16",
                "currency": TEST,
                "keys": {"ok": True},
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
            "dns_tls_comparison": dns_component,
            "tls": {
                "ok": True,
                "flags": {
                    "chain_verified": True,
                    "hostname_verified": True,
                    "sni_verified": True,
                    "untrusted_rejected": True,
                    "wrong_hostname_rejected": True,
                    "verified_without_insecure_flags": True,
                },
                "distinct_sni_leaf_certificates": True,
            },
            "isolation": {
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
            },
            "cleanup": {
                "ok": True,
                "firewall_table_removed": True,
                "flags": {
                    "services_stopped": True,
                    "ports_closed": True,
                    "postgres_stopped": True,
                    "temp_removed": True,
                    "firewall_table_removed": True,
                },
            },
        },
    }


def mutate(report: dict[str, object], mode: str) -> None:
    comps = report["components"]
    dns = comps["dns_tls_comparison"]
    cases = dns["cases"]
    baseline = dns["baseline_payment"]
    if mode == "valid":
        return
    if mode == "schema_version_7":
        report["schema_version"] = 7
    elif mode == "case_wrong":
        report["case"] = "T06"
    elif mode == "covered_ids_wrong":
        report["covered_ids"] = ["T12", "T13", "T14"]
    elif mode == "comparison_control_wrong":
        report["comparison_control"] = "T05"
    elif mode == "real_checkout_false":
        report["real_checkout"] = False
    elif mode == "evidence_scope_wrong":
        report["evidence_scope"] = "android"
    elif mode == "android_stack_used_true":
        report["android_stack_used"] = True
    elif mode == "host_dns_changes_true":
        dns["host_dns_changes"] = True
    elif mode == "runtime_container_only_false":
        dns["runtime_container_only"] = False
    elif mode == "resolver_not_loopback":
        dns["resolver"]["resolver_bind"] = "0.0.0.0:53"
    elif mode == "resolver_policy_unbounded":
        dns["resolver"]["resolv_conf_attempts"] = 3
    elif mode == "missing_component":
        del comps["dns_tls_comparison"]
    elif mode == "legacy_component_present":
        comps["network_hint_gating"] = {"ok": True}
    elif mode == "component_not_ok":
        comps["dns_tls_comparison"]["ok"] = False
    elif mode == "flag_false":
        dns["flags"]["lab_dns_dns_queries_and_public_reachability_separate"] = False
    elif mode == "flag_missing":
        del dns["flags"]["buyer_lab_dns_warm_cache_hits_zero_upstream_queries_measured"]
    elif mode == "prefund_wrong_balance":
        dns["prefund"]["balance"]["available"] = f"{TEST}:3"
    elif mode == "buyer_identity_privileged":
        dns["buyer_identity"]["real_uid"] = 0
    elif mode == "cold_no_upstream_queries":
        cases["lab_dns_cold"]["probe_batch"]["dns_query_delta"]["resolver"][
            "upstream_forwarded_delta"
        ] = 0
    elif mode == "cold_upstream_records_mismatch":
        cases["lab_dns_cold"]["probe_batch"]["dns_query_delta"]["upstream"][
            "records_delta"
        ] = 1
    elif mode == "cold_missing_capture":
        cases["lab_dns_cold"]["probe_batch"]["dns_query_delta"]["resolver"][
            "capture_present"
        ] = False
    elif mode == "warm_cache_miss":
        cases["lab_dns_warm"]["probe_batch"]["dns_query_delta"]["resolver"][
            "cache_misses_delta"
        ] = 1
    elif mode == "warm_upstream_queries":
        cases["lab_dns_warm"]["probe_batch"]["dns_query_delta"]["upstream"][
            "records_delta"
        ] = 1
    elif mode == "warm_dns_capture_absent":
        cases["lab_dns_warm"]["probe_batch"]["dns_query_delta"]["resolver"][
            "capture_present"
        ] = False
    elif mode == "cold_warm_cache_missing":
        del cases["cold_warm_cache"]
    elif mode == "cold_nginx_reachability_conflated":
        cases["lab_dns_cold"]["probe_batch"]["nginx_config_counts"]["delta"][
            "exchange.taler.test"
        ] = 1
    elif mode == "warm_nginx_reachability_conflated":
        cases["lab_dns_warm"]["probe_batch"]["nginx_config_counts"]["delta"][
            "exchange.taler.test"
        ] = 1
    elif mode == "local_upstream_present":
        delta = cases["local_only_dns"]["probe_batch"]["dns_query_delta"]
        delta["upstream"] = copy.deepcopy(delta["resolver"])
        delta["upstream"]["records_delta"] = 0
    elif mode == "local_nxdomain_missing":
        delta = cases["local_only_dns"]["probe_batch"]["dns_query_delta"]["resolver"]
        delta["by_rcode_delta"]["NXDOMAIN"] = 0
    elif mode == "local_unbounded_resolution":
        for probe in cases["local_only_dns"]["probe_batch"]["buyer_probes"]:
            if probe.get("name") == "resolve_unknown_local":
                probe["elapsed_seconds"] = 9.0
    elif mode == "local_unknown_resolved":
        cases["local_only_dns"]["probe_batch"]["resolution"][UNKNOWN_HOST] = [
            MERCHANT_IP
        ]
    elif mode == "hosts_capture_zero_claimed":
        cases["fixed_hosts"]["dns_query_zero_claimed"] = True
    elif mode == "hosts_missing_capture_reported_zero":
        delta = cases["fixed_hosts"]["probe_batch"]["dns_query_delta"]["resolver"]
        delta.clear()
        delta.update(_dns_delta_present(
            records=0,
            cache_hits=0,
            cache_misses=0,
            upstream_forwarded=0,
            by_qname={},
            by_rcode={},
        ))
    elif mode == "hosts_resolver_allowed":
        cases["fixed_hosts"]["probe_batch"]["nft_rule_keys"] = sorted(DNS_RULE_KEYS)
    elif mode == "hosts_resolver_text_present":
        cases["fixed_hosts"]["probe_batch"]["nft_rules_text_before"] = DNS_TEXT
    elif mode == "hosts_dns_transport_not_blocked":
        cases["fixed_hosts"]["dns_transport_blocked_by_nft"] = False
    elif mode == "hosts_nameserver_present":
        cases["fixed_hosts"]["name_evidence"]["resolv_conf"]["nameservers"] = [
            RESOLVER_IP
        ]
    elif mode == "failed_unbounded_elapsed":
        cases["failed_resolution"]["max_failure_elapsed_seconds"] = 9.0
    elif mode == "failed_policy_unbounded":
        cases["failed_resolution"]["resolution_attempts_policy"]["attempts"] = 3
    elif mode == "failed_probe_unbounded":
        for probe in cases["failed_resolution"]["probe_batch"]["buyer_probes"]:
            if probe.get("name") == "resolve_merchant_failed":
                probe["elapsed_seconds"] = 9.0
    elif mode == "failed_probe_tls_verified":
        for probe in cases["failed_resolution"]["probe_batch"]["buyer_probes"]:
            if probe.get("name") == "merchant_https_by_name_failed":
                probe["tls_verified"] = True
    elif mode == "failed_direct_control_tls_invalid":
        cases["failed_resolution"]["direct_ip_control_probe"][
            "tls_verified_without_insecure_flags"
        ] = False
    elif mode == "failed_exchange_direct_allowed":
        cases["failed_resolution"]["exchange_direct_ip_probe"]["status"] = "allowed"
    elif mode == "failed_nginx_merchant_extra":
        cases["failed_resolution"]["probe_batch"]["nginx_config_counts"]["delta"][
            "merchant.taler.test"
        ] = 2
    elif mode == "failed_upstream_present":
        delta = cases["failed_resolution"]["probe_batch"]["dns_query_delta"]
        delta["upstream"] = copy.deepcopy(delta["resolver"])
        delta["upstream"]["records_delta"] = 0
    elif mode == "direct_exchange_allowed_flag":
        cases["lab_dns_cold"]["flags"]["direct_exchange_denied"] = False
    elif mode == "exchange_by_name_not_blocked":
        cases["lab_dns_cold"]["flags"][
            "exchange_by_name_resolved_then_blocked"
        ] = False
    elif mode == "tls_leaf_mismatch":
        dns["tls_comparison"]["working_resolution_modes"]["fixed_hosts"][
            "leaf_sha256"
        ] = "b" * 64
    elif mode == "tls_failed_mode_handshake":
        dns["tls_comparison"]["failed_resolution_mode_no_tls_handshake"] = False
    elif mode == "tls_same_leaf_false":
        dns["tls_comparison"]["same_leaf_sha256_across_working_modes"] = False
    elif mode == "baseline_not_ok":
        baseline["ok"] = False
    elif mode == "baseline_payment_not_ok":
        baseline["payment"]["ok"] = False
    elif mode == "baseline_receipt_unverified":
        baseline["payment"]["payment_evidence"]["receipt_verified"] = False
    elif mode == "baseline_wallet_db_not_done":
        baseline["payment"]["wallet_db"]["status_done"] = False
    elif mode == "baseline_order_paid_initially":
        baseline["order_created"]["initial_order_status"] = "paid"
    elif mode == "baseline_claim_delta_two":
        baseline["claim"]["claim_requests_delta"] = 2
    elif mode == "baseline_settlement_steps_nonzero":
        baseline["settlement"]["steps"]["step_exit_codes"]["aggregator"] = 1
    elif mode == "baseline_transfer_two":
        baseline["settlement"]["transfer_count"] = 2
    elif mode == "baseline_transfer_amount_wrong":
        baseline["settlement"]["transfers"][0]["credit_amount"] = f"{TEST}:2"
    elif mode == "baseline_bank_credit_two":
        baseline["settlement"]["bank_credit"]["exchange_credit_count"] = 2
    elif mode == "baseline_wired_false":
        baseline["settlement"]["order_detail"]["wired"] = False
    elif mode == "baseline_final_balance_wrong":
        baseline["settlement"]["wallet_balance"]["available"] = f"{TEST}:2"
    elif mode == "baseline_nginx_reachability_missing":
        baseline["nginx_access_delta_during_payment"]["merchant.taler.test"] = 0
    elif mode == "baseline_payment_dns_capture_absent":
        baseline["dns_query_delta_during_payment_separate_from_reachability"][
            "resolver"
        ]["capture_present"] = False
    elif mode == "baseline_payment_dns_zero_records":
        baseline["dns_query_delta_during_payment_separate_from_reachability"][
            "resolver"
        ]["records_delta"] = 0
    elif mode == "baseline_dns_separation_false":
        baseline["dns_queries_and_public_reachability_measured_separately"] = False
    elif mode == "baseline_restriction_not_persisted":
        baseline["restriction_persisted"] = False
    elif mode == "baseline_refresh_conflated":
        baseline["refresh_assessment"] = "paid_after_refresh"
    elif mode == "evidence_separation_zero_inferred":
        dns["evidence_separation"]["zero_inferred_from_missing_capture"] = True
    elif mode == "evidence_separation_host_dns_modified":
        dns["evidence_separation"]["host_dns_not_used_or_modified"] = False
    elif mode == "timeline_missing":
        dns["timeline"] = []
    elif mode == "timeline_missing_event":
        dns["timeline"] = [
            entry
            for entry in dns["timeline"]
            if entry.get("event") != "real_payment_baseline_under_lab_dns_paid_and_settled_once"
        ]
    elif mode == "timeline_out_of_order":
        dns["timeline"] = list(reversed(dns["timeline"]))
    elif mode == "merchant_order_count_wrong":
        comps["merchant"]["t12_order_count"] = 2
    elif mode == "funding_balance_wrong":
        comps["funding"]["balance_available"] = f"{TEST}:3"
    elif mode == "wallet_final_balance_wrong":
        comps["wallet"]["final_balance_available"] = f"{TEST}:4"
    elif mode == "report_leaks_request_url":
        report["versions"]["taler-exchange"] = "1.6.16 requestUrl=x"
    elif mode == "report_leaks_access_token":
        report["versions"]["taler-exchange"] = "1.6.16 access_token=x"
    elif mode == "report_leaks_tx_payment":
        report["versions"]["taler-exchange"] = "1.6.16 txn:payment:abc"
    elif mode == "report_leaks_taler_uri":
        report["versions"]["taler-exchange"] = "1.6.16 taler://pay/x"
    elif mode == "isolation_not_blocked":
        comps["isolation"]["attempts"][0]["status"] = "connected"
    elif mode == "cleanup_firewall_not_removed":
        comps["cleanup"]["firewall_table_removed"] = False
    else:
        raise AssertionError(f"unknown t12 fixture mutation mode {mode!r}")


def report_for_mode(
    mode: str, env: dict[str, str], container_id: str
) -> dict[str, object]:
    report = build_report(env, container_id)
    mutate(report, mode)
    return report
