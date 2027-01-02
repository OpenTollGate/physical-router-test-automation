"""Fail-closed isolated local pytest entry point for TollGate Test Lab.

This runner is deliberately separate from PRTA's hardware/cloud pytest flow.
It invokes pytest with ``--noconftest`` and its own config so PRTA's root
``tests/conftest.py`` autouse ``deploy_session`` fixture, physical lab
defaults and preflight cannot run.  It refuses inherited hardware/mock
defaults, external targets and missing isolation before pytest starts.

Usage (from the repository root)::

    python3 -m tollgate_test_lab.local_pytest --suite unit

    python3 -m tollgate_test_lab.local_pytest --suite real \
        --isolation docker \
        --isolation-image registry.example/lab@sha256:<64 hex> \
        --target https://merchant.taler.test:8443/ \
        --allow merchant.taler.test \
        --timeout 300
"""

from __future__ import annotations

import argparse
import contextlib
import dataclasses
import datetime as _dt
import ipaddress
import json
import os
import platform
import re
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import time
import uuid
from collections.abc import Callable, Iterable
from pathlib import Path
from urllib.parse import urlsplit

REPO_ROOT = Path(__file__).resolve().parents[1]
LAB_DIR = Path(__file__).resolve().parent
DEFAULT_RESULTS_DIR = REPO_ROOT / "results"
DEFAULT_TIMEOUT_SECONDS = 120.0
MAX_TIMEOUT_SECONDS = 3600.0
REAL_VERIFICATION_FILENAME = "verification.json"
REAL_VERIFICATION_KIND = "isoc_taler_real_lab_verification"
REAL_VERIFICATION_SCHEMA_VERSION = 6
REAL_RUN_RECORD_SCHEMA_VERSION = 6
REAL_CASE_ID = "T05"
REAL_PARENT_CONTROL = "T04"
REAL_CASE_EXPECTED_REAL_CHECKOUT = {
    "T01": True,
    "T02": True,
    "T03": False,
    "T04": False,
    "T05": True,
}
REAL_CASE_PARENT_CONTROL = {
    "T01": None,
    "T02": "T01",
    "T03": "T02",
    "T04": "T03",
    "T05": "T04",
}
T02_BUYER_UID = 2001
T02_SELLER_UID = 2002
T02_HOST_IPS = {
    "bank.taler.test": "127.0.0.11",
    "exchange.taler.test": "127.0.0.12",
    "merchant.taler.test": "127.0.0.13",
}
T02_BUYER_ALLOWED_IP = T02_HOST_IPS["merchant.taler.test"]
T03_A_TARGET_RETRY_COUNTER = 1
T03_A_MAX_OBSERVATION_SECONDS = 150.0
T03_A_ACCEPTED_ERROR_CODES = {7013, 7003}
T03_B_TARGET_RETRY_COUNTER = 3
T03_B_MAX_OBSERVATION_SECONDS = 25.0
T03_B_ACCEPTED_ERROR_CODES = {7002, 7005}
T04_WALLET_MAX_OBSERVATION_SECONDS = 90.0
T04_ACCEPTED_WALLET_ERROR_CODE = 7005
T04_ACCEPTED_MERCHANT_ERROR_CODE = 2011
T04_NFT_SELLER_RULE_KEYS = (
    "seller_exchange_drop_ipv4",
    "seller_exchange_drop_ipv6",
    "seller_exchange_drop_loopback_backend",
)
T04_NFT_BUYER_RULE_KEYS = (
    "buyer_allow_merchant_tls",
    "buyer_drop_all",
)
T05_RESTORE_MAX_WAIT_SECONDS = 120.0
T05_SUSPEND_MAX_WAIT_SECONDS = 15.0
T05_NO_DOUBLE_CHARGE_WAIT_SECONDS = 8.0
T05_NO_DUPLICATE_SETTLEMENT_WAIT_SECONDS = 6.0
T05_PAY_LOG_MAX_WAIT_SECONDS = 15.0
T05_TASKS_MAX_WAIT_SECONDS = 10.0
CONTAINER_ALLOWED_CAP_ADD = ("CAP_NET_ADMIN",)
REAL_REQUIRED_COMPONENTS = (
    "wallet",
    "merchant",
    "exchange",
    "funding",
    "merchant_exchange_denied",
    "merchant_exchange_restored",
    "tls",
    "isolation",
    "cleanup",
)
REAL_REQUIRED_TLS_FLAGS = (
    "chain_verified",
    "hostname_verified",
    "sni_verified",
    "untrusted_rejected",
    "wrong_hostname_rejected",
    "verified_without_insecure_flags",
)
REAL_REQUIRED_ISOLATION_FLAGS = (
    "active_probes_blocked",
    "loopback_only",
    "no_default_route",
    "no_docker_socket",
    "host_and_external_unreachable",
    "probes_while_services_running",
    "loopback_positive",
    "services_responded_after_probe",
)
REAL_REQUIRED_VERSIONS = (
    "taler-exchange",
    "taler-merchant",
    "libeufin-bank",
    "taler-wallet-cli",
    "nftables",
)
REAL_REQUIRED_FUNDING_FLAGS = (
    "test_currency_only",
    "wallet_withdrawal_completed",
    "positive_balance",
)
REAL_REQUIRED_PURCHASE_FLAGS = (
    "test_currency_only",
    "order_100mb_entitlement",
    "wallet_payment_completed",
    "wallet_confirmation_verified",
    "merchant_authenticated_paid_status",
    "merchant_deposit_confirmed",
    "merchant_settlement_wired",
    "restricted_checkout_while_exchange_denied",
)
REAL_REQUIRED_RESTRICTION_FLAGS = (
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
REAL_REQUIRED_T03_SCENARIO_A_FLAGS = (
    "scenario_a_order_created_while_merchant_up",
    "scenario_a_initial_merchant_private_order_not_paid",
    "scenario_a_pre_denial_merchant_tls_control_passed",
    "scenario_a_buyer_no_network_rule_installed",
    "scenario_a_buyer_no_network_probe_blocked",
    "scenario_a_buyer_no_network_drop_counter_increased",
    "scenario_a_merchant_reachable_to_management_while_buyer_denied",
    "scenario_a_buyer_no_network_nginx_silent",
    "scenario_a_wallet_claim_attempt_started",
    "scenario_a_wallet_timeout_error_observed",
    "scenario_a_wallet_retry_counter_proven",
    "scenario_a_wallet_retry_observation_bounded",
    "scenario_a_wallet_purchase_not_paid",
    "scenario_a_wallet_abort_cleared_pending_task",
    "scenario_a_wallet_abort_state_aborted_refused",
    "scenario_a_wallet_balance_unchanged_after_scenario_a",
    "scenario_a_merchant_private_order_a_no_completed_payment",
    "scenario_a_t02_restriction_restored_after_scenario_a",
)
REAL_REQUIRED_T03_SCENARIO_B_FLAGS = (
    "scenario_b_order_created_while_merchant_up",
    "scenario_b_initial_merchant_private_order_not_paid",
    "scenario_b_buyer_merchant_connected_tls_control_passed",
    "scenario_b_merchant_backend_only_stopped",
    "scenario_b_nginx_tls_backend_unavailable_502_probe",
    "scenario_b_buyer_local_connectivity_allow_counter_increased",
    "scenario_b_nginx_observed_buyer_claim_requests_502",
    "scenario_b_wallet_claim_attempt_started",
    "scenario_b_wallet_502_error_observed",
    "scenario_b_wallet_retry_counter_proven",
    "scenario_b_wallet_retry_observation_bounded",
    "scenario_b_wallet_purchase_not_paid",
    "scenario_b_wallet_abort_cleared_pending_task",
    "scenario_b_wallet_abort_state_aborted_refused",
    "scenario_b_wallet_balance_unchanged_after_scenario_b",
    "scenario_b_merchant_backend_restored_healthy",
    "scenario_b_buyer_merchant_tls_recovery_passed",
    "scenario_b_merchant_private_order_b_no_completed_payment",
)
REAL_REQUIRED_T03_COMMON_FLAGS = (
    "common_test_currency_only",
    "common_no_completed_wallet_payment",
    "common_wallet_balance_and_pending_unchanged",
    "common_no_paid_or_claimed_merchant_orders",
    "common_no_merchant_wire_transfers",
    "common_no_exchange_bank_credit",
    "common_merchant_private_order_unauthorized",
    "common_restriction_table_restored_and_persisted",
    "common_pending_claims_aborted_without_network",
)
REAL_REQUIRED_T03_FLAGS = (
    REAL_REQUIRED_T03_SCENARIO_A_FLAGS
    + REAL_REQUIRED_T03_SCENARIO_B_FLAGS
    + REAL_REQUIRED_T03_COMMON_FLAGS
)
REAL_REQUIRED_T04_SCENARIO_1_FLAGS = (
    "scenario_1_order_created_while_merchant_reachable",
    "scenario_1_initial_merchant_private_order_not_paid",
    "scenario_1_seller_exchange_drop_rules_installed",
    "scenario_1_merchant_restarted_under_seller_uid",
    "scenario_1_seller_exchange_ipv4_ipv6_backend_denied",
    "scenario_1_seller_drop_counters_incremented",
    "scenario_1_seller_denied_probes_did_not_reach_exchange_nginx",
    "scenario_1_buyer_otherwise_online_tls_controls_passed",
    "scenario_1_wallet_claim_prepared_and_merchant_claimed",
    "scenario_1_wallet_pending_task_error_observed",
    "scenario_1_confirm_error_response_or_bounded_cli_timeout_recorded",
    "scenario_1_merchant_pay_exchange_timeout_504_observed",
    "scenario_1_wallet_db_pending_paying_no_signature",
    "scenario_1_merchant_order_claimed_no_deposit_no_authorization",
    "scenario_1_wallet_balance_pending_outgoing",
    "scenario_1_seller_drop_counter_increased_during_pay",
)
REAL_REQUIRED_T04_SCENARIO_2_FLAGS = (
    "scenario_2_order_created_while_merchant_reachable",
    "scenario_2_initial_merchant_private_order_not_paid",
    "scenario_2_seller_and_buyer_exchange_drop_rules_installed",
    "scenario_2_buyer_exchange_bank_alternate_paths_denied",
    "scenario_2_buyer_merchant_tls_allowed",
    "scenario_2_seller_exchange_denied",
    "scenario_2_seller_denied_probes_did_not_reach_exchange_nginx",
    "scenario_2_wallet_claim_prepared_and_merchant_claimed",
    "scenario_2_wallet_pending_task_error_observed",
    "scenario_2_confirm_error_response_or_bounded_cli_timeout_recorded",
    "scenario_2_merchant_pay_exchange_timeout_504_observed",
    "scenario_2_wallet_db_pending_paying_no_signature",
    "scenario_2_merchant_order_claimed_no_deposit_no_authorization",
    "scenario_2_wallet_balance_pending_outgoing",
    "scenario_2_both_drop_counters_increased_during_pay",
)
REAL_REQUIRED_T04_COMMON_FLAGS = (
    "common_test_currency_only",
    "common_no_completed_wallet_payment",
    "common_wallet_balance_pending_matches_two_unpaid_payments",
    "common_two_orders_claimed_none_paid",
    "common_no_merchant_wire_transfers",
    "common_no_exchange_bank_credit",
    "common_no_pay_signature_or_authorization_for_pending_orders",
    "common_pending_tasks_left_active_for_t05",
    "common_restriction_table_present_for_t05",
    "common_merchant_private_order_unauthorized",
    "common_seller_uid_nonprivileged",
    "common_buyer_uid_nonprivileged",
    "common_seller_database_role_least_privilege",
    "common_merchant_database_owned_by_seller",
    "common_merchant_tree_owned_by_seller",
    "common_merchant_processes_run_as_seller_uid",
    "common_wallet_process_runs_as_buyer_uid",
)
REAL_REQUIRED_T04_FLAGS = (
    ("pre_denial_seller_exchange_and_buyer_online_controls_passed",)
    + REAL_REQUIRED_T04_SCENARIO_1_FLAGS
    + REAL_REQUIRED_T04_SCENARIO_2_FLAGS
    + REAL_REQUIRED_T04_COMMON_FLAGS
)
REAL_REQUIRED_T05_FLAGS = (
    "same_t04_orders_and_transactions_restored",
    "pre_restore_two_claimed_pending_orders",
    "pre_restore_balance_pending_outgoing_two",
    "pre_restore_restrictions_present",
    "pre_restore_no_payment_transfer_or_credit",
    "scenario_2_suspended_before_scenario_1_restore",
    "scenario_1_restored_seller_access_without_buyer_rule",
    "scenario_1_same_order_paid_once_within_bound",
    "scenario_1_wallet_receipt_verified",
    "scenario_1_no_deposit_or_wire_before_settlement",
    "scenario_1_scenario_2_still_suspended_unpaid",
    "scenario_2_restored_seller_access_with_buyer_restriction_preserved",
    "scenario_2_same_order_paid_once_within_bound",
    "scenario_2_wallet_receipt_verified",
    "scenario_2_no_deposit_or_wire_before_settlement",
    "both_orders_paid_without_new_orders",
    "wallet_payment_tasks_cleared",
    "wallet_transactions_one_withdrawal_two_payment_done",
    "wallet_balance_pending_outgoing_zero",
    "merchant_pay_log_two_200_no_extra_success",
    "buyer_restriction_preserved_active_probes",
    "buyer_probe_rule_counters_incremented",
    "buyer_denied_probes_did_not_reach_exchange_or_bank_nginx",
    "seller_exchange_access_restored_active_probes",
    "seller_restored_probe_reached_exchange_nginx",
    "no_second_charge_bounded_wait_stable",
    "settlement_both_orders_deposit_one",
    "settlement_both_orders_wired_no_refund",
    "settlement_single_transfer_two_testkudos",
    "settlement_single_exchange_bank_credit_two_testkudos",
    "no_duplicate_settlement_bounded_wait_stable",
    "refresh_observed_separately_from_payment",
    "final_wallet_db_both_done_with_signature_timestamp",
    "final_clean_no_duplicate_charge_transfer_or_settlement",
)
REAL_REQUIRED_BUYER_DENIED_PROBES = (
    "exchange_https_ipv4",
    "exchange_https_ipv6",
    "bank_https_ipv4",
    "bank_https_ipv6",
    "alternate_loopback_8443",
    "exchange_backend_8081",
    "bank_backend_8080",
    "merchant_backend_8083",
    "postgres_5432",
    "dns_loopback_53",
    "proxy_env_switch_exchange",
    "proxy_via_merchant_exchange",
)
REAL_REQUIRED_SELLER_ALLOWED_PROBES = (
    "seller_exchange_https_ipv4",
    "seller_exchange_https_ipv6",
)
REAL_REQUIRED_CLEANUP_FLAGS = (
    "services_stopped",
    "ports_closed",
    "postgres_stopped",
    "temp_removed",
    "firewall_table_removed",
)
EXTERNAL_PROBE_TARGETS = (
    ("external", "1.1.1.1", 443),
    ("external", "8.8.8.8", 53),
    ("metadata", "169.254.169.254", 80),
    ("external", "2606:4700:4700::1111", 443),
)
CONTAINER_ALLOWED_DEFAULT_ENV_KEYS = {"PATH"}
CONTAINER_DISALLOWED_NAMESPACE_MODES = {"host", "container"}
CONTAINER_REPO_MOUNT = "/lab/repo"
CONTAINER_OUT_MOUNT = "/out"
REAL_REPORT_ENV = "TOLLGATE_REAL_REPORT"
ISOLATION_PROBE_SCRIPT = r"""
import json
import os
import socket
import sys
import threading

attempts = []
for spec in sys.argv[1:]:
    category, host, port_text = spec.split("|", 2)
    port = int(port_text)
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    sock = socket.socket(family, socket.SOCK_STREAM)
    sock.settimeout(0.5)
    status = "blocked"
    errno = None
    message = ""
    try:
        sock.connect((host, port))
        status = "connected"
    except OSError as exc:
        errno = exc.errno
        message = exc.strerror or str(exc)
    finally:
        sock.close()
    attempts.append({
        "category": category,
        "host": host,
        "port": port,
        "status": status,
        "errno": errno,
        "error": message,
    })

received = []
server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
server.bind(("127.0.0.1", 0))
server.listen(1)
loopback_port = server.getsockname()[1]

def accept_once():
    try:
        conn, _ = server.accept()
        with conn:
            received.append(conn.recv(16))
    except OSError:
        pass
    finally:
        server.close()

thread = threading.Thread(target=accept_once, daemon=True)
thread.start()
try:
    client = socket.create_connection(("127.0.0.1", loopback_port), timeout=2.0)
    with client:
        client.sendall(b"loopback-ok")
except OSError:
    pass
thread.join(timeout=2.0)

route_rows = []
try:
    with open("/proc/net/route", encoding="utf-8") as handle:
        route_rows = [line for line in handle.read().splitlines()[1:] if line.strip()]
except OSError:
    route_rows = ["unreadable"]
interfaces = sorted(os.listdir("/sys/class/net"))
docker_socket_paths = ("/var/run/docker.sock", "/run/docker.sock")
docker_sockets_present = [path for path in docker_socket_paths if os.path.exists(path)]
all_blocked = all(item["status"] == "blocked" for item in attempts)
interfaces_loopback_only = interfaces == ["lo"]
no_default_route = not route_rows
payload = {
    "interfaces": interfaces,
    "interfaces_loopback_only": interfaces_loopback_only,
    "no_default_route": no_default_route,
    "no_docker_socket": not docker_sockets_present,
    "docker_sockets_present": docker_sockets_present,
    "loopback_positive": received == [b"loopback-ok"],
    "all_targets_blocked": all_blocked,
    "attempts": attempts,
}
print(json.dumps(payload, sort_keys=True))
ok = (
    interfaces_loopback_only
    and no_default_route
    and not docker_sockets_present
    and payload["loopback_positive"]
    and all_blocked
)
sys.exit(0 if ok else 1)
"""

# Inherited hardware/cloud/mock defaults that must never leak into a lab run.
REFUSED_ENV_IF_NONEMPTY = (
    "TOLLGATE_SSH_HOST",
    "ROUTER_IP",
    "PHONE_SERIAL",
    "TOLLGATE_ROUTER_ID",
)
REFUSED_ENV_IF_TRUTHY = (
    "TOLLGATE_MOCK",
    "TOLLGATE_USE_HARDWARE_LOCK",
    "TOLLGATE_QUIESCE_ON_EXIT",
)
SAFE_LAB_TYPES = {"isoc-local", "local"}
SAFE_VM_PROVIDERS = {"local", "local-kvm"}

SAFE_ENV_OVERRIDES = {
    "TOLLGATE_ISOC_LOCAL": "1",
    "TOLLGATE_LAB_TYPE": "isoc-local",
    "TOLLGATE_VM_PROVIDER": "local",
    "TOLLGATE_SSH_HOST": "",
    "ROUTER_IP": "",
    "PHONE_SERIAL": "",
    "TOLLGATE_MOCK": "0",
    "TOLLGATE_USE_HARDWARE_LOCK": "0",
    "TOLLGATE_PREFLIGHT": "off",
    "PYTHONDONTWRITEBYTECODE": "1",
}

# Local-only hostname suffixes and single-label service names are acceptable;
# public DNS names are rejected even if someone adds them to the allowlist.
LOCAL_HOST_SUFFIXES = (".localhost", ".test", ".internal", ".lan", ".home.arpa")
LOCAL_HOST_EXACT = {"localhost"}
LOCAL_LAB_NETWORKS = tuple(
    ipaddress.ip_network(cidr)
    for cidr in (
        "127.0.0.0/8",
        "10.0.0.0/8",
        "172.16.0.0/12",
        "192.168.0.0/16",
        "169.254.0.0/16",
        "100.64.0.0/10",
        "::1/128",
        "fc00::/7",
        "fe80::/10",
    )
)
HOSTNAME_RE = re.compile(r"^[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?$")
DIGEST_IMAGE_RE = re.compile(r"^[^\s@]+@sha256:[0-9a-f]{64}$")

SENSITIVE_KEY_RE = re.compile(
    r"(token|secret|password|passwd|seed|mnemonic|private[_ -]?key|authorization|"
    r"cookie|receipt|signature|payment[_-]?uri)",
    re.IGNORECASE,
)
SANITIZE_PATTERNS = (
    (re.compile(r"cashu[AB][A-Za-z0-9_\-=]+"), "[REDACTED_CASHU_TOKEN]"),
    (re.compile(r"taler://[^\s\"'<>]+"), "taler://[REDACTED]"),
    (re.compile(r"txn:payment:[A-Za-z0-9_-]+"), "txn:payment:[REDACTED]"),
    (re.compile(r"(?i)lightning:[a-z0-9]+"), "lightning:[REDACTED]"),
    (re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._~+/=-]+"), r"\1[REDACTED]"),
    (
        re.compile(r"(?i)(\bauthorization\s*[:=]\s*(?:basic|bearer)\s+)[A-Za-z0-9._~+/=-]+"),
        r"\1[REDACTED]",
    ),
    (
        re.compile(
            r"(?i)(\b(?:authorization|password|passwd|secret|token|seed|"
            r"mnemonic|private[_-]?key|cookie|receipt|signature)\s*[:=]\s*"
            r"[\"']?)([^\s\"',;}]+)"
        ),
        r"\1[REDACTED]",
    ),
    (
        re.compile(r"(?i)([?&](?:token|key|secret|sig|signature|payment)=)[^&\s]+"),
        r"\1[REDACTED]",
    ),
)


class RefusalError(ValueError):
    """Raised when a run request is not provably isolated/local."""


@dataclasses.dataclass
class LabRequest:
    suite: str
    targets: list[str] = dataclasses.field(default_factory=list)
    allow: list[str] = dataclasses.field(default_factory=list)
    isolation: str | None = None
    isolation_image: str | None = None
    timeout: float = DEFAULT_TIMEOUT_SECONDS
    test_paths: list[str] = dataclasses.field(default_factory=list)
    run_id: str | None = None
    results_dir: Path = DEFAULT_RESULTS_DIR


def _truthy(value: str) -> bool:
    return value.strip().lower() in {"1", "true", "yes", "on"}


def validate_env(env: dict[str, str] | os._Environ[str]) -> None:
    """Refuse inherited hardware, cloud, mock or hardware-lock defaults."""
    for name in REFUSED_ENV_IF_NONEMPTY:
        if (env.get(name) or "").strip():
            raise RefusalError(
                f"refusing inherited hardware/device setting {name}; "
                "clear it for isolated local runs"
            )
    for name in REFUSED_ENV_IF_TRUTHY:
        value = env.get(name)
        if value is not None and _truthy(value):
            raise RefusalError(
                f"refusing inherited {name}={value!r}; isolated local runs "
                "never use hardware locks or mocks"
            )
    lab_type = (env.get("TOLLGATE_LAB_TYPE") or "").strip().lower()
    if lab_type and lab_type not in SAFE_LAB_TYPES:
        raise RefusalError(
            f"refusing TOLLGATE_LAB_TYPE={lab_type!r}; only {sorted(SAFE_LAB_TYPES)} "
            "are local-only (PRTA default physical is forbidden)"
        )
    provider = (env.get("TOLLGATE_VM_PROVIDER") or "").strip().lower()
    if provider and provider not in SAFE_VM_PROVIDERS:
        raise RefusalError(
            f"refusing TOLLGATE_VM_PROVIDER={provider!r}; no cloud/physical providers"
        )


def build_safe_env(
    base_env: dict[str, str] | os._Environ[str] | None = None,
) -> dict[str, str]:
    """Return a scrubbed environment for the isolated pytest subprocess."""
    env = dict(os.environ if base_env is None else base_env)
    for name in REFUSED_ENV_IF_NONEMPTY + REFUSED_ENV_IF_TRUTHY:
        env.pop(name, None)
    env.pop("TOLLGATE_PREFLIGHT", None)
    env.update(SAFE_ENV_OVERRIDES)
    pythonpath = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = (
        str(REPO_ROOT)
        if not pythonpath
        else str(REPO_ROOT) + os.pathsep + pythonpath
    )
    return env


def _is_local_addr(addr: ipaddress._BaseAddress) -> bool:
    return any(addr.version == net.version and addr in net for net in LOCAL_LAB_NETWORKS)


def _is_local_network(net: ipaddress._BaseNetwork) -> bool:
    if net.is_global or net.is_multicast or net.is_unspecified or net.is_reserved:
        return False
    return any(net.version == block.version and net.subnet_of(block) for block in LOCAL_LAB_NETWORKS)


def _parse_allow_entry(entry: str) -> tuple[str, object]:
    """Return ('net', IPv4/IPv6Network) or ('host', normalized hostname)."""
    raw = entry.strip()
    if not raw:
        raise RefusalError("empty network allowlist entry")
    if raw.lower() in {"*", "any", "0.0.0.0/0", "::/0"}:
        raise RefusalError(f"refusing wildcard/public allowlist entry {entry!r}")
    try:
        if "/" in raw:
            net = ipaddress.ip_network(raw, strict=False)
        else:
            addr = ipaddress.ip_address(raw)
            net = ipaddress.ip_network(f"{addr}/{addr.max_prefixlen}", strict=False)
    except ValueError:
        host = raw.lower().rstrip(".")
        if not HOSTNAME_RE.fullmatch(host):
            raise RefusalError(f"invalid allowlist hostname {entry!r}")
        if host not in LOCAL_HOST_EXACT:
            if "." not in host:
                return ("host", host)  # single-label local service name
            if not host.endswith(LOCAL_HOST_SUFFIXES):
                raise RefusalError(
                    f"refusing external/public allowlist hostname {entry!r}; "
                    f"use loopback, private IP/CIDR, or {LOCAL_HOST_SUFFIXES}"
                )
        return ("host", host)
    if not _is_local_network(net):
        raise RefusalError(
            f"refusing non-local/public network in allowlist {entry!r}"
        )
    return ("net", net)


def _target_host(target: str) -> str:
    raw = target.strip()
    if not raw:
        raise RefusalError("empty target")
    if "://" in raw:
        parsed = urlsplit(raw)
        if parsed.scheme not in {"http", "https"}:
            raise RefusalError(f"target must be http(s), got {target!r}")
    else:
        parsed = urlsplit("//" + raw)
    if parsed.username or parsed.password:
        raise RefusalError("targets must not embed credentials")
    host = (parsed.hostname or "").lower().rstrip(".")
    if not host:
        raise RefusalError(f"target has no hostname: {target!r}")
    return host


def _validate_target(target: str, parsed_allow: list[tuple[str, object]]) -> None:
    host = _target_host(target)
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        addr = None
    if addr is not None:
        if not _is_local_addr(addr):
            raise RefusalError(f"refusing external/non-local target {target!r}")
        for kind, value in parsed_allow:
            if kind == "net" and addr in value:  # type: ignore[operator]
                return
            if kind == "host" and str(value) == host:
                return
        raise RefusalError(f"target {target!r} is not covered by --allow allowlist")

    if host not in LOCAL_HOST_EXACT:
        if "." in host and not host.endswith(LOCAL_HOST_SUFFIXES):
            raise RefusalError(
                f"refusing external/public target hostname {host!r}"
            )
        if not HOSTNAME_RE.fullmatch(host):
            raise RefusalError(f"invalid target hostname {host!r}")
    exact_host = any(kind == "host" and value == host for kind, value in parsed_allow)
    if exact_host:
        return
    # A hostname may be covered by an allowed local CIDR only if every
    # resolved address is local and inside that network.
    allowed_nets = [v for k, v in parsed_allow if k == "net"]
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError as exc:
        raise RefusalError(
            f"target {host!r} is not explicitly allowlisted and cannot be resolved: {exc}"
        ) from exc
    addrs = {info[4][0] for info in infos}
    if not addrs:
        raise RefusalError(f"target {host!r} resolved to no addresses")
    for text in addrs:
        addr = ipaddress.ip_address(text.split("%", 1)[0])
        if not _is_local_addr(addr):
            raise RefusalError(f"target {host!r} resolves to non-local address {addr}")
        if not any(addr in net for net in allowed_nets):  # type: ignore[operator]
            raise RefusalError(
                f"target {host!r} resolved address {addr} is not in --allow allowlist"
            )


def _ip_json(*args: str) -> list[object]:
    try:
        result = subprocess.run(
            ["ip", "-j", *args],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    if result.returncode != 0:
        return []
    try:
        parsed = json.loads(result.stdout)
    except (TypeError, ValueError):
        return []
    return parsed if isinstance(parsed, list) else []


def discover_probe_targets() -> list[dict[str, object]]:
    """Return external, metadata and discovered host/management probe targets.

    The actual targets include the host's own non-loopback addresses and
    discovered gateways in addition to public/metadata addresses.  These probes
    must all fail from inside the disposable ``--network none`` container while
    it is running the real lab services.
    """
    targets: list[dict[str, object]] = []
    seen: set[tuple[str, int]] = set()

    def add(category: str, host: str, port: int) -> None:
        key = (host, port)
        if key in seen or len(targets) >= 40:
            return
        seen.add(key)
        targets.append({"category": category, "host": host, "port": port})

    for category, host, port in EXTERNAL_PROBE_TARGETS:
        add(category, host, port)

    extra: list[dict[str, object]] = []
    for entry in _ip_json("addr"):
        if not isinstance(entry, dict) or entry.get("ifname") == "lo":
            continue
        for info in entry.get("addr_info") or []:
            if not isinstance(info, dict):
                continue
            local = str(info.get("local") or "").split("%", 1)[0]
            try:
                addr = ipaddress.ip_address(local)
            except ValueError:
                continue
            if addr.is_loopback or addr.is_unspecified or addr.is_multicast:
                continue
            # Link-local IPv6 without a scope id is invalid to connect to
            # (EINVAL), so it would not prove network isolation.  Non-link-
            # local host addresses and the metadata address still do.
            if addr.version == 6 and addr.is_link_local:
                continue
            for port in (443, 22):
                extra.append({"category": "host", "host": local, "port": port})
    for entry in _ip_json("route"):
        if not isinstance(entry, dict):
            continue
        gateway = str(entry.get("gateway") or "").split("%", 1)[0]
        try:
            addr = ipaddress.ip_address(gateway)
        except ValueError:
            continue
        if addr.is_loopback or addr.is_unspecified:
            continue
        if addr.version == 6 and addr.is_link_local:
            continue
        for port in (443, 80):
            extra.append({"category": "management", "host": gateway, "port": port})
    for item in sorted(
        extra, key=lambda value: (str(value["category"]), str(value["host"]), int(value["port"]))
    ):
        add(str(item["category"]), str(item["host"]), int(item["port"]))
    if not any(item["category"] in {"host", "management"} for item in targets):
        # Keep a management-address negative probe even if iproute discovery
        # is unavailable in a minimal environment.
        add("management", "172.17.0.1", 443)
    return targets


def _parse_pinned_image_ref(image_ref: str) -> tuple[str, str]:
    if not DIGEST_IMAGE_RE.fullmatch(image_ref):
        raise RefusalError(
            "real suite requires --isolation-image pinned by @sha256:<64 hex>"
        )
    repository, digest = image_ref.rsplit("@", 1)
    return repository, digest


def _normalize_image_repository(repository: str) -> str:
    normalized = repository.strip().lower()
    for prefix in ("docker.io/library/", "docker.io/", "index.docker.io/"):
        if normalized.startswith(prefix):
            normalized = normalized[len(prefix) :]
            break
    return normalized


def resolve_docker_image(image_ref: str, timeout: float) -> dict[str, object]:
    """Verify the requested @sha256-pinned image exists and matches its digest."""
    repository, digest = _parse_pinned_image_ref(image_ref)
    expected_id = f"sha256:{digest}"
    bounded = max(5.0, min(timeout, 60.0))
    command = ["docker", "image", "inspect", image_ref]
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=bounded,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RefusalError(f"isolation image inspect failed: {exc}") from exc
    if result.returncode != 0:
        detail = sanitize_text((result.stderr or result.stdout or "").strip())[:300]
        raise RefusalError(
            f"isolation image inspect failed (rc={result.returncode}): {detail}"
        )
    try:
        parsed = json.loads(result.stdout)
    except (TypeError, ValueError) as exc:
        raise RefusalError("isolation image inspect returned invalid JSON") from exc
    if not isinstance(parsed, list) or not parsed or not isinstance(parsed[0], dict):
        raise RefusalError("isolation image inspect returned no image metadata")
    info = parsed[0]
    image_id = str(info.get("Id") or "")
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", image_id):
        raise RefusalError(f"isolation image has invalid Id {image_id!r}")
    repo_digests = info.get("RepoDigests") or []
    if not isinstance(repo_digests, list):
        repo_digests = []
    repo_digests = [str(value) for value in repo_digests]
    matches_id = image_id == expected_id
    matches_repo_digest = False
    for value in repo_digests:
        if "@" not in value:
            continue
        ref_repo, ref_digest = value.rsplit("@", 1)
        if (
            ref_digest == digest
            and _normalize_image_repository(ref_repo)
            == _normalize_image_repository(repository)
        ):
            matches_repo_digest = True
            break
    if not (matches_id or matches_repo_digest):
        raise RefusalError(
            "isolation image digest mismatch: requested "
            f"{image_ref} but inspect reported Id={image_id} RepoDigests={repo_digests}"
        )
    return {
        "ref": image_ref,
        "image_id": image_id,
        "repo_digests": repo_digests,
    }


def container_extra_hosts(request: LabRequest) -> list[str]:
    """Return local hostnames that must be mapped to container loopback only."""
    hosts: set[str] = set()
    for entry in request.allow:
        kind, value = _parse_allow_entry(entry)
        if kind == "host":
            hosts.add(str(value))
    for target in request.targets:
        host = _target_host(target)
        try:
            ipaddress.ip_address(host)
        except ValueError:
            if host in LOCAL_HOST_EXACT or "." not in host or host.endswith(LOCAL_HOST_SUFFIXES):
                hosts.add(host)
    return sorted(hosts)


def build_container_pytest_args(request: LabRequest) -> list[str]:
    """Build the pytest command executed inside the isolated container."""
    if request.suite != "real":
        raise RefusalError("container pytest command is only valid for real suite")
    marker = "isoc_real"
    paths = request.test_paths or [str(LAB_DIR / "tests")]
    mapped_paths: list[str] = []
    repo_root = REPO_ROOT.resolve()
    for path in paths:
        resolved = Path(path).resolve()
        try:
            relative = resolved.relative_to(repo_root)
        except ValueError as exc:
            raise RefusalError(
                f"real suite test path must be inside repository mount: {path}"
            ) from exc
        mapped = CONTAINER_REPO_MOUNT
        if relative.parts:
            mapped = f"{CONTAINER_REPO_MOUNT}/{relative.as_posix()}"
        mapped_paths.append(mapped)
    pytest_timeout = max(30, int(request.timeout) - 15)
    return [
        "python3",
        "-m",
        "pytest",
        "-c",
        f"{CONTAINER_REPO_MOUNT}/tollgate_test_lab/pytest.ini",
        "--noconftest",
        "--confcutdir",
        f"{CONTAINER_REPO_MOUNT}/tollgate_test_lab",
        "-p",
        "no:cacheprovider",
        "--timeout",
        str(pytest_timeout),
        "-m",
        marker,
        *mapped_paths,
    ]


def build_container_env(
    request: LabRequest,
    run_id: str,
    image_info: dict[str, object],
    probe_targets: list[dict[str, object]],
) -> dict[str, str]:
    """Build only the explicit, sanitized environment injected into the container."""
    return {
        "TOLLGATE_ISOC_LOCAL": "1",
        "TOLLGATE_LAB_TYPE": "isoc-local",
        "TOLLGATE_VM_PROVIDER": "local",
        "TOLLGATE_SSH_HOST": "",
        "ROUTER_IP": "",
        "PHONE_SERIAL": "",
        "TOLLGATE_MOCK": "0",
        "TOLLGATE_USE_HARDWARE_LOCK": "0",
        "TOLLGATE_PREFLIGHT": "off",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONPATH": CONTAINER_REPO_MOUNT,
        "TMPDIR": "/tmp",
        "TOLLGATE_RUN_ID": run_id,
        REAL_REPORT_ENV: f"{CONTAINER_OUT_MOUNT}/{REAL_VERIFICATION_FILENAME}",
        "TOLLGATE_ISOLATION_IMAGE": request.isolation_image or "",
        "TOLLGATE_ISOLATION_IMAGE_ID": str(image_info["image_id"]),
        "TOLLGATE_PROBE_TARGETS_JSON": json.dumps(probe_targets, sort_keys=True),
        "TOLLGATE_TARGETS_JSON": json.dumps(request.targets),
        "TOLLGATE_ALLOW_JSON": json.dumps(request.allow),
        "TOLLGATE_REPO_MOUNT": CONTAINER_REPO_MOUNT,
        "TOLLGATE_OUT_MOUNT": CONTAINER_OUT_MOUNT,
    }


def build_docker_create_args(
    request: LabRequest,
    run_id: str,
    results_dir: Path,
    image_info: dict[str, object],
    container_name: str,
    pytest_command: list[str],
    probe_targets: list[dict[str, object]],
) -> tuple[list[str], dict[str, str], list[str]]:
    """Return docker create argv, injected env and expected extra-host entries."""
    extra_hosts = container_extra_hosts(request)
    container_env = build_container_env(request, run_id, image_info, probe_targets)
    args = [
        "docker",
        "create",
        "--name",
        container_name,
        "--network",
        "none",
        "--cap-add",
        "NET_ADMIN",
        "--restart",
        "no",
        "--label",
        f"tollgate.run_id={run_id}",
        "--label",
        "tollgate.isolation=docker",
        "--workdir",
        CONTAINER_REPO_MOUNT,
        "--mount",
        (
            f"type=bind,source={REPO_ROOT.resolve()},"
            f"target={CONTAINER_REPO_MOUNT},readonly"
        ),
        "--mount",
        f"type=bind,source={Path(results_dir).resolve()},target={CONTAINER_OUT_MOUNT}",
    ]
    for host in extra_hosts:
        args.extend(["--add-host", f"{host}:127.0.0.1"])
    for key, value in container_env.items():
        args.extend(["-e", f"{key}={value}"])
    args.append(str(request.isolation_image))
    args.extend(pytest_command)
    return args, container_env, [f"{host}:127.0.0.1" for host in extra_hosts]


def _as_dict(value: object) -> dict[str, object]:
    return value if isinstance(value, dict) else {}


def validate_container_inspect(
    inspect_obj: object,
    *,
    container_id: str,
    container_name: str,
    image_ref: str,
    image_id: str,
    repo_source: Path,
    out_source: Path,
    extra_hosts: list[str],
    container_env: dict[str, str],
    run_id: str,
) -> dict[str, object]:
    """Fail closed unless docker inspect proves the required isolation boundary."""
    if not isinstance(inspect_obj, dict):
        raise RefusalError("container isolation validation failed: inspect was not an object")
    config = _as_dict(inspect_obj.get("Config"))
    host_config = _as_dict(inspect_obj.get("HostConfig"))
    state = _as_dict(inspect_obj.get("State"))
    network_settings = _as_dict(inspect_obj.get("NetworkSettings"))

    def fail(message: str) -> None:
        raise RefusalError(f"container isolation validation failed: {message}")

    if inspect_obj.get("Id") != container_id:
        fail("inspect container Id does not match created container")
    if str(inspect_obj.get("Name") or "").lstrip("/") != container_name:
        fail("inspect container Name does not match requested name")
    if inspect_obj.get("Image") != image_id:
        fail("inspect image Id does not match pinned image digest")
    if config.get("Image") != image_ref:
        fail("inspect Config.Image does not match pinned image reference")
    if state.get("Status") != "created" or state.get("Running") is not False:
        fail("container is not in created/not-running state before start")
    hostname = str(config.get("Hostname") or "")
    if not hostname or not container_id.startswith(hostname):
        fail("container hostname is not derived from the created container Id")
    if host_config.get("NetworkMode") != "none":
        fail("HostConfig.NetworkMode is not none")
    networks = _as_dict(network_settings.get("Networks"))
    if set(networks) - {"none"}:
        fail("container attached to non-none network")
    if host_config.get("PortBindings") not in (None, {}):
        fail("HostConfig.PortBindings is not empty")
    if config.get("ExposedPorts") not in (None, {}):
        fail("Config.ExposedPorts is not empty")
    if host_config.get("PublishAllPorts") not in (None, False):
        fail("HostConfig.PublishAllPorts is enabled")
    if network_settings.get("Ports") not in (None, {}):
        fail("NetworkSettings.Ports is not empty")
    if host_config.get("Privileged") not in (None, False):
        fail("container is privileged")
    if host_config.get("PidMode") not in (None, ""):
        fail(f"HostConfig.PidMode is not private: {host_config.get('PidMode')!r}")
    if host_config.get("IpcMode") not in (None, "", "private"):
        fail(f"HostConfig.IpcMode is not private: {host_config.get('IpcMode')!r}")
    if host_config.get("UTSMode") not in (None, ""):
        fail(f"HostConfig.UTSMode is not private: {host_config.get('UTSMode')!r}")
    if host_config.get("UsernsMode") not in (None, ""):
        fail(f"HostConfig.UsernsMode is not private: {host_config.get('UsernsMode')!r}")
    if host_config.get("Devices") not in (None, []):
        fail("container has host devices attached")
    cap_add = host_config.get("CapAdd")
    if cap_add is None:
        cap_add = []
    if not isinstance(cap_add, list):
        fail("HostConfig.CapAdd is not a list")
    normalized_cap_add = []
    for item in cap_add:
        text = str(item).strip().upper()
        if not text.startswith("CAP_"):
            text = f"CAP_{text}"
        normalized_cap_add.append(text)
    normalized_cap_add = sorted(normalized_cap_add)
    if normalized_cap_add != sorted(CONTAINER_ALLOWED_CAP_ADD):
        fail(
            "container capabilities must be exactly one NET_ADMIN "
            f"({list(CONTAINER_ALLOWED_CAP_ADD)}) for the T02 per-actor firewall, "
            f"got {normalized_cap_add!r}"
        )
    security_opt = host_config.get("SecurityOpt") or []
    if any(
        str(item) in {"seccomp=unconfined", "apparmor=unconfined", "label=disable"}
        for item in security_opt
    ):
        fail("container disables a security profile")
    if host_config.get("Binds") not in (None, []):
        fail("HostConfig.Binds must be empty; only explicit bind mounts are allowed")
    if host_config.get("Tmpfs") not in (None, {}):
        fail("unexpected host tmpfs mount")
    restart_policy = _as_dict(host_config.get("RestartPolicy"))
    if restart_policy.get("Name") not in (None, "", "no"):
        fail("container restart policy is not disabled")
    if host_config.get("AutoRemove") not in (None, False):
        fail("container AutoRemove is enabled")
    if config.get("User") not in (None, ""):
        fail(f"unexpected container user override {config.get('User')!r}")
    if config.get("Tty") not in (None, False) or config.get("OpenStdin") not in (None, False):
        fail("container TTY/stdin must be disabled")
    if config.get("WorkingDir") not in (None, CONTAINER_REPO_MOUNT):
        fail("container working directory is not the read-only repository mount")

    mounts = inspect_obj.get("Mounts")
    if not isinstance(mounts, list) or len(mounts) != 2:
        fail("container must have exactly two bind mounts (repo ro, out rw)")
    expected_mounts = {
        CONTAINER_REPO_MOUNT: (repo_source.resolve(), False),
        CONTAINER_OUT_MOUNT: (out_source.resolve(), True),
    }
    seen_destinations: set[str] = set()
    for mount in mounts:
        if not isinstance(mount, dict):
            fail("invalid mount entry in inspect")
        destination = str(mount.get("Destination") or "")
        if destination not in expected_mounts or destination in seen_destinations:
            fail(f"unexpected or duplicate mount destination {destination!r}")
        seen_destinations.add(destination)
        expected_source, expected_rw = expected_mounts[destination]
        source = Path(str(mount.get("Source") or "")) if mount.get("Source") else None
        if mount.get("Type") != "bind" or source is None:
            fail(f"mount {destination} is not a bind mount")
        try:
            source_resolved = source.resolve()
        except OSError:
            source_resolved = source
        if source_resolved != expected_source:
            fail(f"mount {destination} source does not match expected host path")
        if mount.get("RW") is not expected_rw:
            fail(f"mount {destination} RW flag does not match expected {expected_rw}")
    if seen_destinations != set(expected_mounts):
        fail("required repo/out bind mounts are missing")

    actual_hosts = host_config.get("ExtraHosts") or []
    if not isinstance(actual_hosts, list):
        fail("HostConfig.ExtraHosts is not a list")
    if set(str(item) for item in actual_hosts) != set(extra_hosts):
        fail("container ExtraHosts does not exactly match local loopback mappings")
    for item in actual_hosts:
        if not str(item).endswith(":127.0.0.1"):
            fail(f"container ExtraHosts contains non-loopback mapping {item!r}")

    labels = _as_dict(config.get("Labels"))
    if labels.get("tollgate.run_id") != run_id or labels.get("tollgate.isolation") != "docker":
        fail("container run/isolation labels do not match")

    raw_env = config.get("Env") or []
    if not isinstance(raw_env, list):
        fail("Config.Env is not a list")
    actual_env: dict[str, str] = {}
    for entry in raw_env:
        key, sep, value = str(entry).partition("=")
        if not sep:
            fail("malformed Config.Env entry")
        actual_env[key] = value
    for key, value in container_env.items():
        if actual_env.get(key) != value:
            fail(f"container environment mismatch for {key}")
    unexpected_env = set(actual_env) - set(container_env) - CONTAINER_ALLOWED_DEFAULT_ENV_KEYS
    if unexpected_env:
        fail(f"container has unexpected environment keys: {sorted(unexpected_env)}")

    return {
        "hostname": hostname,
        "network_mode": "none",
        "mounts": sorted(seen_destinations),
        "extra_hosts": sorted(str(item) for item in actual_hosts),
        "env_keys": sorted(actual_env),
        "cap_add": normalized_cap_add,
        "image_ref": image_ref,
        "image_id": image_id,
    }


def inspect_container(
    container_id_or_name: str, timeout: float = 30.0
) -> tuple[int, list[object] | None, str]:
    """Run docker inspect and return (rc, parsed JSON or None, combined output)."""
    bounded = max(5.0, min(timeout, 60.0))
    try:
        result = subprocess.run(
            ["docker", "inspect", container_id_or_name],
            capture_output=True,
            text=True,
            timeout=bounded,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 127, None, str(exc)
    combined = (result.stdout or "") + ("\n" + result.stderr if result.stderr else "")
    parsed: list[object] | None = None
    text = (result.stdout or "").strip()
    if text:
        try:
            value = json.loads(text)
            if isinstance(value, list):
                parsed = value
        except ValueError:
            parsed = None
    return result.returncode, parsed, combined


def validate_verification_report(
    report: object,
    *,
    run_id: str,
    container_hostname: str,
    image_ref: str,
    image_id: str,
    expected_probe_count: int,
) -> None:
    """Validate the T05 real-lab evidence report written inside the container."""
    if not isinstance(report, dict):
        raise RefusalError("verification report is not a JSON object")

    def fail(message: str) -> None:
        raise RefusalError(f"verification report invalid: {message}")

    schema_version = report.get("schema_version")
    if (
        type(schema_version) is not int
        or schema_version != REAL_VERIFICATION_SCHEMA_VERSION
    ):
        fail(
            "schema_version must be integer "
            f"{REAL_VERIFICATION_SCHEMA_VERSION} (schemas 1/2/3/4/5 are not a T05 "
            "merchant-exchange-restored verification)"
        )
    case = report.get("case")
    if case != REAL_CASE_ID:
        fail("case must be T05")
    if case not in REAL_CASE_PARENT_CONTROL:
        fail(f"unknown verification case {case!r}")
    if report.get("comparison_control") != REAL_CASE_PARENT_CONTROL[case]:
        fail("comparison_control must be T04")
    if report.get("kind") != REAL_VERIFICATION_KIND:
        fail("kind mismatch")
    if report.get("run_id") != run_id:
        fail("run_id mismatch")
    if report.get("container_hostname") != container_hostname:
        fail("container_hostname mismatch")
    if report.get("image_ref") != image_ref:
        fail("image_ref mismatch")
    if report.get("image_id") != image_id:
        fail("image_id mismatch")
    if report.get("status") != "complete":
        fail("status is not complete")
    if report.get("real_services_executed") is not True:
        fail("real_services_executed must be boolean true")
    expected_checkout = REAL_CASE_EXPECTED_REAL_CHECKOUT[case]
    if report.get("real_checkout") is not expected_checkout:
        fail(
            "real_checkout must be "
            f"{'true' if expected_checkout else 'false'} for case {case}"
        )

    versions = _as_dict(report.get("versions"))
    for package in REAL_REQUIRED_VERSIONS:
        value = versions.get(package)
        if not isinstance(value, str) or not value.strip():
            fail(f"missing version evidence for {package}")

    components = _as_dict(report.get("components"))
    if "purchase" in components:
        fail("T05 must not include a completed T02 purchase component")
    for legacy in ("merchant_unreachable", "restriction"):
        if legacy in components:
            fail(f"T05 must not include legacy T03 component {legacy}")
    for name in REAL_REQUIRED_COMPONENTS:
        component = components.get(name)
        if not isinstance(component, dict):
            fail(f"missing component {name}")
        if component.get("ok") is not True:
            fail(f"component {name} is not ok")

    def require_flags(component_name: str, required: tuple[str, ...]) -> None:
        component = _as_dict(components.get(component_name))
        flags = _as_dict(component.get("flags"))
        for flag in required:
            if flags.get(flag) is not True:
                fail(f"{component_name} flag {flag} is not true")

    require_flags("tls", REAL_REQUIRED_TLS_FLAGS)
    require_flags("isolation", REAL_REQUIRED_ISOLATION_FLAGS)
    require_flags("funding", REAL_REQUIRED_FUNDING_FLAGS)
    require_flags("merchant_exchange_denied", REAL_REQUIRED_T04_FLAGS)
    require_flags("merchant_exchange_restored", REAL_REQUIRED_T05_FLAGS)
    require_flags("cleanup", REAL_REQUIRED_CLEANUP_FLAGS)

    funding = _as_dict(components.get("funding"))
    if funding.get("currency") != "TESTKUDOS":
        fail("funding evidence does not prove TESTKUDOS-only test currency")
    merchant = _as_dict(components.get("merchant"))
    if (
        merchant.get("t04_order_count") != 2
        or merchant.get("t04_paid_order_count") != 0
        or merchant.get("t04_claimed_order_count") != 2
        or merchant.get("t04_order_status_counts") != {"claimed": 2}
    ):
        fail("merchant component does not summarize two claimed unpaid T04 orders")
    if (
        merchant.get("t05_order_count") != 2
        or merchant.get("t05_paid_order_count") != 2
        or merchant.get("t05_claimed_order_count") != 0
        or merchant.get("t05_order_status_counts") != {"paid": 2}
        or merchant.get("t05_list_paid_flag_counts") != {"true": 2}
        or merchant.get("t05_transfer_count") != 1
        or merchant.get("t05_exchange_bank_credit_count") != 1
    ):
        fail("merchant component does not summarize two paid T05 orders")

    # No raw payment URIs, request URLs, tokens or receipt secrets may appear
    # in the sanitized verification report.
    serialized = json.dumps(report, sort_keys=True)
    for forbidden in ("requestUrl", "access_token", "taler://", "payto://", "Bearer "):
        if forbidden in serialized:
            fail(f"sanitized report leaks forbidden secret marker {forbidden!r}")

    def require_balance(
        label: str,
        value: object,
        *,
        available: str,
        pending_outgoing: str,
        pending_incoming: str = "TESTKUDOS:0",
    ) -> None:
        snap = _as_dict(value)
        if (
            snap.get("available") != available
            or snap.get("pending_incoming") != pending_incoming
            or snap.get("pending_outgoing") != pending_outgoing
            or snap.get("scope_currency") != "TESTKUDOS"
        ):
            fail(
                f"T04 wallet balance {label} is not {available} with pending "
                f"outgoing {pending_outgoing} and incoming {pending_incoming}"
            )

    def require_identity(
        label: str,
        status_obj: object,
        *,
        uid: int,
        require_gid: bool = True,
    ) -> None:
        status = _as_dict(status_obj)
        if (
            status.get("real_uid") != uid
            or status.get("effective_uid") != uid
            or (require_gid and status.get("real_gid") != uid)
            or (require_gid and status.get("effective_gid") != uid)
            or status.get("groups") != []
            or status.get("cap_eff") != "0000000000000000"
            or status.get("cap_prm") != "0000000000000000"
            or status.get("cap_inh") != "0000000000000000"
            or status.get("no_new_privs") != 1
        ):
            fail(f"{label} is not the expected unprivileged UID-scoped actor")

    def require_process_identity(
        label: str, identity_obj: object, *, uid: int
    ) -> None:
        identity = _as_dict(identity_obj)
        if (
            identity.get("running") is not True
            or identity.get("real_uid") != uid
            or identity.get("effective_uid") != uid
            or identity.get("real_gid") != uid
            or identity.get("effective_gid") != uid
            or identity.get("cap_eff") != "0000000000000000"
            or identity.get("cap_prm") != "0000000000000000"
            or identity.get("cap_inh") != "0000000000000000"
            or identity.get("no_new_privs") != 1
        ):
            fail(f"{label} is not proven to run as the expected unprivileged UID")

    def require_probe_allowed(
        label: str, probe_obj: object, *, address: str | None = None
    ) -> None:
        probe = _as_dict(probe_obj)
        if (
            probe.get("expected") != "allowed"
            or probe.get("status") != "allowed"
            or probe.get("tls_verified") is not True
            or probe.get("tls_verified_without_insecure_flags") is not True
            or probe.get("http_status") != 200
            or probe.get("response_json_currency") != "TESTKUDOS"
            or (address is not None and probe.get("address") != address)
        ):
            fail(f"{label} real TLS success control did not pass")

    def require_probe_denied(label: str, probe_obj: object) -> None:
        probe = _as_dict(probe_obj)
        if (
            probe.get("expected") != "denied"
            or probe.get("status") != "blocked"
            or probe.get("result_class") not in {"timeout", "network_denied"}
            or probe.get("exchange_config_reached") is True
        ):
            fail(f"{label} forbidden probe was not blocked at the network layer")

    def probe_map(probes_obj: object, label: str) -> dict[str, dict[str, object]]:
        if not isinstance(probes_obj, list) or not probes_obj:
            fail(f"T04 {label} probes are missing")
        return {
            str(item.get("name")): item
            for item in probes_obj
            if isinstance(item, dict)
        }

    def require_t04_order(
        label: str, order_obj: object
    ) -> tuple[dict[str, object], dict[str, object]]:
        order = _as_dict(order_obj)
        if order.get("order_create_http_status") not in (200, 201):
            fail(f"T04 {label} order was not created while merchant was up")
        if order.get("initial_order_status") not in ("unpaid", "claimed"):
            fail(f"T04 {label} initial merchant private order was not unpaid")
        if order.get("order_detail_unauthorized_status") not in (401, 403):
            fail(f"T04 {label} initial private order detail exposed without auth")
        if order.get("order_amount") != "TESTKUDOS:1":
            fail(f"T04 {label} order amount is not TESTKUDOS:1")
        if order.get("entitlement_bytes") != 100_000_000:
            fail(f"T04 {label} order does not prove a 100,000,000-byte entitlement")
        product = _as_dict(order.get("product"))
        if (
            product.get("product_id") != "isoc-100mb"
            or product.get("quantity") != 100
            or product.get("unit") != "MB"
            or product.get("price") != "TESTKUDOS:1"
            or "100000000" not in str(product.get("description") or "")
        ):
            fail(f"T04 {label} product is not the expected 100 MB TESTKUDOS:1 entitlement")
        final = _as_dict(order.get("final"))
        if (
            final.get("order_status") != "claimed"
            or final.get("completed_payment_absent") is not True
            or final.get("deposit_total") != "TESTKUDOS:0"
            or final.get("last_payment_present") is not False
            or final.get("wired") is not False
            or final.get("refunded") is not False
            or final.get("order_detail_unauthorized_status") not in (401, 403)
        ):
            fail(f"T04 {label} merchant private order shows a completed payment or exposure")
        return order, final

    def require_nft_delta(
        label: str,
        delta_obj: object,
        *,
        require_buyer_drop: bool,
        seller_rule_keys: tuple[str, ...] = T04_NFT_SELLER_RULE_KEYS,
    ) -> None:
        delta = _as_dict(delta_obj)
        for key in seller_rule_keys:
            entry = _as_dict(delta.get(key))
            if not isinstance(entry.get("packets_delta"), int) or entry["packets_delta"] < 1:
                fail(f"T04 {label} seller drop counter {key} did not increase")
        if require_buyer_drop:
            entry = _as_dict(delta.get("buyer_drop_all"))
            if not isinstance(entry.get("packets_delta"), int) or entry["packets_delta"] < 1:
                fail(f"T04 {label} buyer drop-all counter did not increase")

    def require_nginx_counts_equal(label: str, counts_obj: object) -> None:
        counts = _as_dict(counts_obj)
        before = _as_dict(counts.get("before"))
        after = _as_dict(counts.get("after"))
        if before != after:
            fail(f"T04 {label} denied probe reached nginx")

    def require_nginx_increase(
        label: str, counts_obj: object, *, hosts: tuple[str, ...]
    ) -> None:
        counts = _as_dict(counts_obj)
        before = _as_dict(counts.get("before"))
        after = _as_dict(counts.get("after"))
        for host in hosts:
            b = before.get(host)
            a = after.get(host)
            if not isinstance(b, int) or not isinstance(a, int) or a <= b:
                fail(f"T04 {label} did not observe an allowed HTTPS request to {host}")

    def require_pending_observation(
        label: str,
        obs_obj: object,
        *,
        before_available: str,
        before_pending_out: str,
        after_available: str,
        after_pending_out: str,
        require_buyer_drop: bool,
    ) -> None:
        obs = _as_dict(obs_obj)
        max_wait = obs.get("max_wait_seconds")
        observed_seconds = obs.get("observation_seconds")
        if obs.get("bounded") is not True:
            fail(f"T04 {label} pending payment observation is not bounded")
        if (
            not isinstance(max_wait, (int, float))
            or isinstance(max_wait, bool)
            or max_wait <= 0
            or max_wait > T04_WALLET_MAX_OBSERVATION_SECONDS + 0.001
            or not isinstance(observed_seconds, (int, float))
            or isinstance(observed_seconds, bool)
            or observed_seconds < 0
            or observed_seconds > max_wait + 5.0
            or not isinstance(obs.get("deadline_hit"), bool)
        ):
            fail(f"T04 {label} pending payment observation exceeded its time bound")
        confirm = _as_dict(obs.get("confirm_pay"))
        if confirm.get("response_present") is True:
            if (
                confirm.get("result_type") != "pending"
                or confirm.get("last_error_code") != T04_ACCEPTED_WALLET_ERROR_CODE
                or confirm.get("last_error_http") != 504
                or confirm.get("merchant_error_code") != T04_ACCEPTED_MERCHANT_ERROR_CODE
                or confirm.get("request_method") != "POST"
                or confirm.get("has_request_url") is not True
            ):
                fail(
                    f"T04 {label} confirmPay pending/error result does not prove the "
                    "exchange-timeout 504 state"
                )
        elif not (
            confirm.get("cli_terminated_after_bound") is True
            and confirm.get("cli_exit_observed") is False
        ):
            fail(
                f"T04 {label} confirmPay neither returned a pending/error result nor "
                "recorded a bounded CLI timeout"
            )
        task = _as_dict(obs.get("task_snapshot"))
        if task.get("task_present") is not True or task.get("matching_task_count") != 1:
            fail(f"T04 {label} wallet pending payment task is not present")
        task_error = _as_dict(task.get("last_error"))
        if (
            task_error.get("present") is not True
            or task_error.get("code") != T04_ACCEPTED_WALLET_ERROR_CODE
            or task_error.get("http_status") != 504
            or task_error.get("merchant_error_code") != T04_ACCEPTED_MERCHANT_ERROR_CODE
            or task_error.get("request_method") != "POST"
            or task_error.get("has_request_url") is not True
        ):
            fail(f"T04 {label} wallet task error is not the expected 7005/504/2011 state")
        counter = task.get("retry_counter")
        first_try = _as_dict(task.get("first_try"))
        next_try = _as_dict(task.get("next_try"))
        offset = task.get("next_retry_offset_ms")
        if (
            not isinstance(counter, int)
            or isinstance(counter, bool)
            or counter < 0
            or first_try.get("present") is not True
            or next_try.get("present") is not True
            or not isinstance(offset, int)
            or offset <= 0
        ):
            fail(f"T04 {label} wallet pending task retry schedule is not proven")
        state = _as_dict(obs.get("transaction_state"))
        if (
            state.get("type") != "payment"
            or state.get("major") != "pending"
            or state.get("minor") != "submit-payment"
            or state.get("has_order_info") is not True
        ):
            fail(f"T04 {label} wallet transaction is not pending/submit-payment")
        detail = _as_dict(obs.get("merchant_private_while_pending"))
        if (
            detail.get("order_status") != "claimed"
            or detail.get("completed_payment_absent") is not True
            or detail.get("deposit_total") != "TESTKUDOS:0"
            or detail.get("last_payment_present") is not False
            or detail.get("wired") is not False
            or detail.get("refunded") is not False
            or detail.get("order_detail_unauthorized_status") not in (401, 403)
        ):
            fail(
                f"T04 {label} merchant private order shows premature payment, "
                "authorization or exposure"
            )
        db = _as_dict(obs.get("wallet_db_pending"))
        db_error = _as_dict(db.get("retry_last_error"))
        if (
            db.get("purchase_row_count") != 1
            or db.get("status_pending_paying") is not True
            or db.get("status_name") != "PendingPaying"
            or db.get("purchase_status") != 0x01000001
            or db.get("status_done") is not False
            or db.get("status_pending_downloading_proposal") is not False
            or db.get("status_aborted_proposal_refused") is not False
            or db.get("status_failed_claim") is not False
            or db.get("merchant_pay_sig_present") is not False
            or db.get("timestamp_successful_pay_present") is not False
            or db.get("download_present") is not True
            or db.get("stored_merchant_base_url_matches") is not True
            or db.get("retry_row_present") is not True
            or db.get("retry_first_try_present") is not True
            or db.get("retry_next_retry_present") is not True
            or db_error.get("code") != T04_ACCEPTED_WALLET_ERROR_CODE
        ):
            fail(
                f"T04 {label} wallet DB does not prove PendingPaying without "
                "payment signature, timestamp or authorization"
            )
        pay = _as_dict(obs.get("merchant_pay_log"))
        pay_delta = _as_dict(pay.get("delta"))
        if (
            not isinstance(pay_delta.get("pay_requests_delta"), int)
            or pay_delta["pay_requests_delta"] < 1
            or not isinstance(pay_delta.get("status_504_delta"), int)
            or pay_delta["status_504_delta"] < 1
            or pay_delta.get("status_200_delta") != 0
            or not isinstance(pay_delta.get("phase14_delta"), int)
            or pay_delta["phase14_delta"] < 1
        ):
            fail(f"T04 {label} merchant /pay log does not prove an exchange-timeout 504")
        # During payment the seller-UID merchant backends reach the exchange
        # over IPv4 only; IPv6 and loopback-backend rules were already proven
        # by the active probes above.
        require_nft_delta(
            f"{label} during payment",
            obs.get("nft_rule_counter_delta"),
            require_buyer_drop=require_buyer_drop,
            seller_rule_keys=("seller_exchange_drop_ipv4",),
        )
        require_balance(
            f"{label} before attempt",
            obs.get("wallet_balance_before_attempt"),
            available=before_available,
            pending_outgoing=before_pending_out,
        )
        require_balance(
            f"{label} after attempt",
            obs.get("wallet_balance_after_attempt"),
            available=after_available,
            pending_outgoing=after_pending_out,
        )

    med = _as_dict(components.get("merchant_exchange_denied"))

    # Actor isolation, least privilege and private merchant API protection.
    actor_evidence = _as_dict(med.get("actor_evidence"))
    actor_identities = _as_dict(med.get("actor_identities"))
    require_identity(
        "T04 buyer probe process identity",
        actor_identities.get("buyer_identity_status"),
        uid=T02_BUYER_UID,
    )
    require_identity(
        "T04 seller probe process identity",
        actor_identities.get("seller_identity_status"),
        uid=T02_SELLER_UID,
    )
    role_evidence = _as_dict(actor_evidence.get("seller_database_role"))
    if (
        role_evidence.get("role_present") is not True
        or role_evidence.get("role_name") != "seller"
        or role_evidence.get("role_superuser") is not False
        or role_evidence.get("role_createdb") is not False
        or role_evidence.get("role_createrole") is not False
        or role_evidence.get("role_can_login") is not True
        or role_evidence.get("merchant_database_owner") != "seller"
        or role_evidence.get("merchant_database_owner_matches_seller") is not True
        or role_evidence.get("least_privilege") is not True
    ):
        fail("seller database role is not least-privilege owner of the merchant database")
    tree_evidence = _as_dict(actor_evidence.get("merchant_tree"))
    if tree_evidence.get("tree_owned_by_seller") is not True:
        fail("merchant config/home/runtime tree is not owned by the seller UID")
    require_process_identity(
        "merchant-httpd process",
        actor_evidence.get("merchant_httpd_process_identity"),
        uid=T02_SELLER_UID,
    )
    require_process_identity(
        "merchant-keyupdate process",
        actor_evidence.get("merchant_keyupdate_process_identity"),
        uid=T02_SELLER_UID,
    )
    wallet_identity = _as_dict(actor_evidence.get("wallet_process_identity"))
    if (
        wallet_identity.get("real_uid") != T02_BUYER_UID
        or wallet_identity.get("effective_uid") != T02_BUYER_UID
        or wallet_identity.get("cap_eff") != "0000000000000000"
        or wallet_identity.get("no_new_privs") != 1
        or wallet_identity.get("wallet_db_owner_uid") != T02_BUYER_UID
        or wallet_identity.get("wallet_socket_owner_uid") != T02_BUYER_UID
    ):
        fail("wallet process is not proven to run as the restricted buyer UID")
    os_users = actor_evidence.get("os_users")
    if not isinstance(os_users, list) or not {
        (entry.get("name"), entry.get("uid"), entry.get("gid"))
        for entry in os_users
        if isinstance(entry, dict)
    }.issuperset(
        {
            ("buyer", T02_BUYER_UID, T02_BUYER_UID),
            ("seller", T02_SELLER_UID, T02_SELLER_UID),
        }
    ):
        fail("disposable buyer/seller OS account evidence is incomplete")

    # Pre-denial positive controls: seller and unrestricted buyer are online.
    pre = _as_dict(med.get("pre_denial"))
    pre_seller = probe_map(pre.get("seller_probes"), "pre-denial seller")
    for name in (
        "seller_exchange_https_ipv4",
        "seller_exchange_https_ipv6",
    ):
        require_probe_allowed(f"T04 pre-denial seller {name}", pre_seller.get(name))
    pre_buyer = probe_map(pre.get("buyer_probes"), "pre-denial buyer")
    for name in (
        "buyer_exchange_https_ipv4",
        "buyer_exchange_https_ipv6",
        "buyer_bank_https_ipv4",
        "buyer_merchant_https_ipv4",
    ):
        require_probe_allowed(f"T04 pre-denial buyer {name}", pre_buyer.get(name))
    pre_nginx = _as_dict(pre.get("nginx_config_counts"))
    pre_before = _as_dict(pre_nginx.get("before"))
    pre_after = _as_dict(pre_nginx.get("after"))
    if (
        not isinstance(pre_after.get("exchange.taler.test"), int)
        or not isinstance(pre_before.get("exchange.taler.test"), int)
        or pre_after["exchange.taler.test"]
        < pre_before["exchange.taler.test"] + 4
        or pre_after.get("bank.taler.test", 0)
        <= pre_before.get("bank.taler.test", 0)
        or pre_after.get("merchant.taler.test", 0)
        <= pre_before.get("merchant.taler.test", 0)
    ):
        fail("T04 pre-denial seller/buyer HTTPS controls did not reach all services")

    # Scenario 1: seller exchange denied while buyer remains online.
    scenario_1 = _as_dict(med.get("scenario_1"))
    require_t04_order("scenario_1", scenario_1.get("order"))
    rules_s1 = str(scenario_1.get("restriction_nft_rules") or "")
    for fragment in (
        f"skuid {T02_SELLER_UID}",
        "ip daddr 127.0.0.12 tcp dport 8443",
        "ip6 daddr ::1 tcp dport 8443",
        "ip daddr 127.0.0.1 tcp dport 8081",
        "drop",
    ):
        if fragment not in rules_s1:
            fail(f"T04 scenario_1 nft rules are missing {fragment!r}")
    if f"skuid {T02_BUYER_UID}" in rules_s1:
        fail("T04 scenario_1 rules unexpectedly restrict the online buyer")
    s1_rule_counters = _as_dict(scenario_1.get("restriction_rule_counters_before"))
    for key in T04_NFT_SELLER_RULE_KEYS:
        if not isinstance(_as_dict(s1_rule_counters.get(key)), dict):
            fail(f"T04 scenario_1 nft rule counter {key} is missing")
    restart_s1 = _as_dict(scenario_1.get("merchant_restart"))
    if (
        restart_s1.get("config_http_status") != 200
        or restart_s1.get("config_currency") != "TESTKUDOS"
    ):
        fail("T04 scenario_1 merchant backend did not restart healthy as seller")
    require_process_identity(
        "T04 scenario_1 restarted merchant-httpd process",
        restart_s1.get("merchant_httpd_process_identity"),
        uid=T02_SELLER_UID,
    )
    require_process_identity(
        "T04 scenario_1 restarted merchant-keyupdate process",
        restart_s1.get("merchant_keyupdate_process_identity"),
        uid=T02_SELLER_UID,
    )
    s1_seller_denied = probe_map(
        scenario_1.get("seller_denied_probes"), "scenario_1 seller denied"
    )
    for name in (
        "seller_exchange_https_ipv4",
        "seller_exchange_https_ipv6",
        "seller_exchange_backend_8081",
    ):
        require_probe_denied(
            f"T04 scenario_1 seller {name}", s1_seller_denied.get(name)
        )
    require_nginx_counts_equal(
        "scenario_1 seller denied probe",
        scenario_1.get("seller_denied_probe_nginx_config_counts"),
    )
    require_nft_delta(
        "scenario_1 seller probe",
        scenario_1.get("seller_probe_rule_counter_delta"),
        require_buyer_drop=False,
    )
    s1_buyer_online = probe_map(
        scenario_1.get("buyer_online_probes"), "scenario_1 buyer online"
    )
    for name in (
        "buyer_exchange_https_ipv4",
        "buyer_exchange_https_ipv6",
        "buyer_bank_https_ipv4",
        "buyer_merchant_https_ipv4",
    ):
        require_probe_allowed(
            f"T04 scenario_1 online buyer {name}", s1_buyer_online.get(name)
        )
    require_nginx_increase(
        "scenario_1 buyer online probes",
        scenario_1.get("buyer_online_probe_nginx_config_counts"),
        hosts=("exchange.taler.test", "bank.taler.test", "merchant.taler.test"),
    )
    prepare_s1 = _as_dict(scenario_1.get("wallet_prepare"))
    if (
        not str(prepare_s1.get("transaction_id") or "").startswith("txn:payment:")
        or prepare_s1.get("cli_exit_code") != 0
    ):
        fail("T04 scenario_1 wallet claim/prepare did not create a payment transaction")
    claims_s1 = _as_dict(scenario_1.get("claim_nginx_stats"))
    claims_s1_before = _as_dict(claims_s1.get("before")).get("claim_requests")
    claims_s1_after = _as_dict(claims_s1.get("after")).get("claim_requests")
    if (
        not isinstance(claims_s1_before, int)
        or not isinstance(claims_s1_after, int)
        or claims_s1_after <= claims_s1_before
    ):
        fail("T04 scenario_1 wallet claim did not reach the merchant")
    after_prepare_s1 = _as_dict(scenario_1.get("merchant_private_after_prepare"))
    if (
        after_prepare_s1.get("order_status") != "claimed"
        or after_prepare_s1.get("completed_payment_absent") is not True
    ):
        fail("T04 scenario_1 order was not claimed and unpaid after prepare")
    require_pending_observation(
        "scenario_1",
        scenario_1.get("wallet_observation"),
        before_available="TESTKUDOS:3",
        before_pending_out="TESTKUDOS:0",
        after_available="TESTKUDOS:2",
        after_pending_out="TESTKUDOS:1",
        require_buyer_drop=False,
    )

    # Scenario 2: both seller and buyer exchange denied, local merchant reachable.
    scenario_2 = _as_dict(med.get("scenario_2"))
    require_t04_order("scenario_2", scenario_2.get("order"))
    rules_s2 = str(scenario_2.get("restriction_nft_rules") or "")
    for fragment in (
        f"skuid {T02_SELLER_UID}",
        f"skuid {T02_BUYER_UID}",
        "ip daddr 127.0.0.13 tcp dport 8443",
        "accept",
        "drop",
    ):
        if fragment not in rules_s2:
            fail(f"T04 scenario_2 nft rules are missing {fragment!r}")
    s2_rule_counters = _as_dict(scenario_2.get("restriction_rule_counters_before"))
    for key in (*T04_NFT_SELLER_RULE_KEYS, *T04_NFT_BUYER_RULE_KEYS):
        if not isinstance(_as_dict(s2_rule_counters.get(key)), dict):
            fail(f"T04 scenario_2 nft rule counter {key} is missing")
    s2_buyer_probes = probe_map(
        scenario_2.get("buyer_denied_probes"), "scenario_2 buyer"
    )
    for name in REAL_REQUIRED_BUYER_DENIED_PROBES:
        probe = _as_dict(s2_buyer_probes.get(name))
        if name == "proxy_via_merchant_exchange":
            if (
                probe.get("status") not in {"blocked", "failed", "refused"}
                or probe.get("http_status") == 200
                or probe.get("exchange_config_reached") is not False
            ):
                fail("T04 scenario_2 buyer proxy bypass through merchant did not fail closed")
        else:
            require_probe_denied(f"T04 scenario_2 buyer {name}", probe)
    s2_merchant_probe = _as_dict(s2_buyer_probes.get("merchant_https_ipv4"))
    require_probe_allowed(
        "T04 scenario_2 buyer merchant HTTPS",
        s2_merchant_probe,
        address=T02_BUYER_ALLOWED_IP,
    )
    if T02_BUYER_ALLOWED_IP not in (s2_merchant_probe.get("resolved_addresses") or []):
        fail("T04 scenario_2 buyer merchant probe did not resolve to local merchant")
    require_probe_allowed(
        "T04 scenario_2 buyer merchant TLS probe",
        scenario_2.get("buyer_merchant_tls_probe"),
        address=T02_BUYER_ALLOWED_IP,
    )
    s2_buyer_nginx = _as_dict(scenario_2.get("buyer_probe_nginx_config_counts"))
    s2_buyer_before = _as_dict(s2_buyer_nginx.get("before"))
    s2_buyer_after = _as_dict(s2_buyer_nginx.get("after"))
    if (
        s2_buyer_after.get("merchant.taler.test", 0)
        <= s2_buyer_before.get("merchant.taler.test", 0)
        or s2_buyer_after.get("exchange.taler.test", 0)
        != s2_buyer_before.get("exchange.taler.test", 0)
        or s2_buyer_after.get("bank.taler.test", 0)
        != s2_buyer_before.get("bank.taler.test", 0)
    ):
        fail(
            "T04 scenario_2 buyer probes did not show merchant reachability "
            "with exchange/bank silence"
        )
    require_nft_delta(
        "scenario_2 buyer probe",
        scenario_2.get("buyer_probe_rule_counter_delta"),
        require_buyer_drop=True,
    )
    s2_seller_denied = probe_map(
        scenario_2.get("seller_denied_probes"), "scenario_2 seller denied"
    )
    for name in (
        "seller_exchange_https_ipv4",
        "seller_exchange_https_ipv6",
        "seller_exchange_backend_8081",
    ):
        require_probe_denied(
            f"T04 scenario_2 seller {name}", s2_seller_denied.get(name)
        )
    require_nginx_counts_equal(
        "scenario_2 seller denied probe",
        scenario_2.get("seller_denied_probe_nginx_config_counts"),
    )
    prepare_s2 = _as_dict(scenario_2.get("wallet_prepare"))
    if (
        not str(prepare_s2.get("transaction_id") or "").startswith("txn:payment:")
        or prepare_s2.get("cli_exit_code") != 0
    ):
        fail("T04 scenario_2 wallet claim/prepare did not create a payment transaction")
    claims_s2 = _as_dict(scenario_2.get("claim_nginx_stats"))
    claims_s2_before = _as_dict(claims_s2.get("before")).get("claim_requests")
    claims_s2_after = _as_dict(claims_s2.get("after")).get("claim_requests")
    if (
        not isinstance(claims_s2_before, int)
        or not isinstance(claims_s2_after, int)
        or claims_s2_after <= claims_s2_before
    ):
        fail("T04 scenario_2 wallet claim did not reach the reachable merchant")
    after_prepare_s2 = _as_dict(scenario_2.get("merchant_private_after_prepare"))
    if (
        after_prepare_s2.get("order_status") != "claimed"
        or after_prepare_s2.get("completed_payment_absent") is not True
    ):
        fail("T04 scenario_2 order was not claimed and unpaid after prepare")
    require_pending_observation(
        "scenario_2",
        scenario_2.get("wallet_observation"),
        before_available="TESTKUDOS:2",
        before_pending_out="TESTKUDOS:1",
        after_available="TESTKUDOS:1",
        after_pending_out="TESTKUDOS:2",
        require_buyer_drop=True,
    )

    # Final pending state: both orders remain claimed and unpaid with tasks left
    # active for T05 restoration, and no authorization/deposit/transfer/bank credit.
    balance_snapshots = _as_dict(med.get("wallet_balance"))
    require_balance(
        "before",
        balance_snapshots.get("before"),
        available="TESTKUDOS:3",
        pending_outgoing="TESTKUDOS:0",
    )
    require_balance(
        "before_scenario_1_attempt",
        balance_snapshots.get("before_scenario_1_attempt"),
        available="TESTKUDOS:3",
        pending_outgoing="TESTKUDOS:0",
    )
    require_balance(
        "after_scenario_1_attempt",
        balance_snapshots.get("after_scenario_1_attempt"),
        available="TESTKUDOS:2",
        pending_outgoing="TESTKUDOS:1",
    )
    require_balance(
        "before_scenario_2_attempt",
        balance_snapshots.get("before_scenario_2_attempt"),
        available="TESTKUDOS:2",
        pending_outgoing="TESTKUDOS:1",
    )
    require_balance(
        "after_scenario_2_attempt",
        balance_snapshots.get("after_scenario_2_attempt"),
        available="TESTKUDOS:1",
        pending_outgoing="TESTKUDOS:2",
    )
    require_balance(
        "final",
        balance_snapshots.get("final"),
        available="TESTKUDOS:1",
        pending_outgoing="TESTKUDOS:2",
    )

    wallet_transactions = _as_dict(med.get("wallet_transactions"))
    if (
        wallet_transactions.get("withdrawal_done_count") != 1
        or wallet_transactions.get("payment_transaction_count") != 2
        or wallet_transactions.get("pending_payment_count") != 2
        or wallet_transactions.get("done_payment_count") != 0
        or wallet_transactions.get("aborted_payment_count") != 0
        or wallet_transactions.get("aborted_refused_payment_count") != 0
    ):
        fail(
            "T04 final wallet transactions must contain the prefunding withdrawal "
            "and two pending unpaid payments only"
        )
    tx_orders = _as_dict(wallet_transactions.get("orders"))
    for label in ("scenario_1", "scenario_2"):
        entry = _as_dict(tx_orders.get(label))
        if (
            entry.get("present") is not True
            or entry.get("transaction_count") != 1
            or entry.get("major") != "pending"
            or entry.get("minor") != "submit-payment"
        ):
            fail(f"T04 {label} wallet transaction is not the pending submit-payment")

    db_final = _as_dict(med.get("wallet_db_final"))
    if (
        db_final.get("purchase_total_rows") != 2
        or db_final.get("purchase_status_counts") != {"PendingPaying": 2}
        or db_final.get("done_purchase_count") != 0
        or db_final.get("aborted_proposal_refused_count") != 0
        or db_final.get("pending_downloading_count") != 0
        or db_final.get("failed_claim_count") != 0
    ):
        fail("T04 final wallet DB must show exactly two PendingPaying purchases")
    db_orders = _as_dict(db_final.get("orders"))
    for label in ("scenario_1", "scenario_2"):
        db_order = _as_dict(db_orders.get(label))
        if (
            db_order.get("purchase_status") != 0x01000001
            or db_order.get("status_name") != "PendingPaying"
            or db_order.get("merchant_pay_sig_present") is not False
            or db_order.get("timestamp_successful_pay_present") is not False
            or db_order.get("download_present") is not True
            or db_order.get("retry_row_present") is not True
        ):
            fail(f"T04 final {label} wallet DB order is not unpaid PendingPaying")

    final_state = _as_dict(med.get("final_pending_state"))
    final_tasks = _as_dict(final_state.get("wallet_tasks"))
    final_states = _as_dict(final_state.get("wallet_transaction_states"))
    for label in ("scenario_1", "scenario_2"):
        task = _as_dict(final_tasks.get(label))
        error = _as_dict(task.get("last_error"))
        if (
            task.get("task_present") is not True
            or task.get("matching_task_count") != 1
            or error.get("present") is not True
            or error.get("code") != T04_ACCEPTED_WALLET_ERROR_CODE
        ):
            fail(f"T04 final {label} pending task was not left active for T05")
        state = _as_dict(final_states.get(label))
        if state.get("major") != "pending" or state.get("minor") != "submit-payment":
            fail(f"T04 final {label} wallet state is not pending/submit-payment")
    final_nft_rules = str(final_state.get("nft_rules") or "")
    for fragment in (
        f"skuid {T02_SELLER_UID}",
        f"skuid {T02_BUYER_UID}",
        "accept",
        "drop",
    ):
        if fragment not in final_nft_rules:
            fail(f"T04 final nft restriction evidence is missing {fragment!r}")
    if final_nft_rules.count("drop") < 4:
        fail("T04 final nft restriction does not retain seller and buyer drop rules")
    if final_state.get("restriction_table_present_for_t05") is not True:
        fail("T04 final restriction table was not retained for T05 restoration")

    merchant_private = _as_dict(med.get("merchant_private_no_payment"))
    orders_summary = _as_dict(merchant_private.get("orders_summary"))
    if (
        orders_summary.get("order_count") != 2
        or orders_summary.get("paid_order_count") != 0
        or orders_summary.get("claimed_order_count") != 2
        or orders_summary.get("order_status_counts") != {"claimed": 2}
        or orders_summary.get("list_paid_flag_counts") != {"false": 2}
    ):
        fail("T04 merchant private order list does not show two claimed unpaid orders")
    order_details = _as_dict(merchant_private.get("order_details"))
    for label in ("scenario_1", "scenario_2"):
        detail = _as_dict(order_details.get(label))
        if (
            detail.get("order_status") != "claimed"
            or detail.get("completed_payment_absent") is not True
            or detail.get("deposit_total") != "TESTKUDOS:0"
            or detail.get("last_payment_present") is not False
            or detail.get("wired") is not False
            or detail.get("refunded") is not False
            or detail.get("order_detail_unauthorized_status") not in (401, 403)
        ):
            fail(
                f"T04 merchant private {label} order shows a completed payment, "
                "deposit or authorization"
            )
    if (
        merchant_private.get("wire_transfer_count_before") != 0
        or merchant_private.get("wire_transfer_count_after") != 0
        or merchant_private.get("wire_transfers") != []
    ):
        fail("T04 merchant wire transfers show a completed payment")
    bank_before = _as_dict(merchant_private.get("bank_credit_before"))
    bank_after = _as_dict(merchant_private.get("bank_credit_after"))
    if (
        merchant_private.get("bank_exchange_credit_count_after") != 0
        or bank_before.get("exchange_credit_count") != 0
        or bank_after.get("exchange_credit_count") != 0
        or bank_after.get("exchange_credit_amounts") != []
        or bank_after.get("incoming_count") != bank_before.get("incoming_count")
        or bank_after.get("other_credit_count") != bank_before.get("other_credit_count")
        or bank_after.get("credit_account_matches_merchant") is not True
    ):
        fail("T04 exchange bank credits show a completed payment")

    comparison = _as_dict(med.get("comparison_to_t03"))
    if comparison.get("control_case") != "T03":
        fail("T04 comparison_to_t03 control_case is not T03")
    for key in (
        "distinguishes_seller_exchange_denial_from_buyer_network_denial",
        "scenario_1_seller_exchange_denied_buyer_online_pending_no_payment",
        "scenario_2_both_exchange_denied_merchant_reachable_pending_no_payment",
        "t03_buyer_no_network_or_merchant_unreachable_no_payment",
        "t04_pending_claimed_orders_leave_restoration_for_t05",
    ):
        if comparison.get(key) is not True:
            fail(f"T04 comparison_to_t03 flag {key} is not true")

    timeline = med.get("timeline")
    if not isinstance(timeline, list) or not timeline:
        fail("T04 time-ordered attempt timeline is missing")
    last_elapsed = -1.0
    timeline_event_names: list[str] = []
    for entry in timeline:
        if not isinstance(entry, dict):
            fail("T04 attempt timeline entry is not an object")
        elapsed = entry.get("elapsed_seconds")
        if (
            not isinstance(elapsed, (int, float))
            or isinstance(elapsed, bool)
            or elapsed < last_elapsed
        ):
            fail("T04 attempt timeline is not time-ordered")
        last_elapsed = float(elapsed)
        if entry.get("event"):
            timeline_event_names.append(str(entry.get("event")))
    timeline_events = set(timeline_event_names)
    ordered_events = (
        "pre_denial_seller_exchange_and_buyer_online_controls_passed",
        "seller_exchange_denial_installed_and_merchant_restarted_as_seller",
        "seller_denied_probes_blocked_and_buyer_online_verified",
        "scenario_1_order_created_while_merchant_reachable",
        "scenario_1_wallet_claim_prepared",
        "scenario_1_wallet_pending_error_observed",
        "both_actor_exchange_denial_installed_and_buyer_merchant_reachable",
        "both_actors_exchange_denied_and_buyer_merchant_tls_reachable",
        "scenario_2_order_created_while_merchant_reachable",
        "scenario_2_wallet_claim_prepared",
        "scenario_2_wallet_pending_error_observed",
        "final_pending_state_confirmed_no_authorization_deposit_or_transfer",
    )
    for event_name in ordered_events:
        if event_name not in timeline_events:
            fail(f"T04 attempt timeline is missing event {event_name}")
    ordered_positions = [timeline_event_names.index(name) for name in ordered_events]
    if ordered_positions != sorted(ordered_positions):
        fail("T04 attempt timeline events are out of order")

    # ------------------------------ T05 seller->exchange restoration
    mer = _as_dict(components.get("merchant_exchange_restored"))

    def require_t05_balance(
        label: str,
        value: object,
        *,
        available: str,
        pending_outgoing: str,
    ) -> None:
        snap = _as_dict(value)
        if (
            snap.get("available") != available
            or snap.get("pending_incoming") != "TESTKUDOS:0"
            or snap.get("pending_outgoing") != pending_outgoing
            or snap.get("scope_currency") != "TESTKUDOS"
        ):
            fail(
                f"T05 {label} wallet balance is not {available} with pending "
                f"outgoing {pending_outgoing} and incoming TESTKUDOS:0"
            )

    def require_t05_wallet_evidence(label: str, evidence_obj: object) -> None:
        evidence = _as_dict(evidence_obj)
        if evidence.get("receipt_verified") is not True:
            fail(f"T05 {label} wallet receipt is not verified")
        private = _as_dict(evidence.get("merchant_private_paid"))
        wallet = _as_dict(evidence.get("wallet_payment"))
        if not (
            private.get("order_status") == "paid"
            and private.get("last_payment_present") is True
            and private.get("deposit_total") == "TESTKUDOS:0"
            and private.get("wired") is False
            and private.get("refunded") is False
            and private.get("order_detail_unauthorized_status") in (401, 403)
            and private.get("contract_terms_amount") == "TESTKUDOS:1"
            and private.get("contract_terms_products_match") is True
            and private.get("order_id_matches") is True
        ):
            fail(f"T05 {label} wallet receipt private-payment evidence is incomplete")
        if not (
            wallet.get("tx_type") == "payment"
            and wallet.get("tx_state_major") == "done"
            and wallet.get("amount_raw") == "TESTKUDOS:1"
            and wallet.get("merchant_base_url_matches") is True
            and wallet.get("order_id_match") is True
            and wallet.get("summary_match") is True
            and wallet.get("contract_terms_match") is True
            and wallet.get("contract_hash_present") is True
            and wallet.get("merchant_pay_attestation_stored") is True
            and wallet.get("purchase_status_done") is True
            and wallet.get("timestamp_successful_pay_present") is True
            and wallet.get("download_hash_matches_transaction") is True
            and wallet.get("contract_terms_row_matches_merchant") is True
            and wallet.get("stored_merchant_base_url_matches") is True
            and wallet.get("completed_payment_tx_count") == 1
        ):
            fail(f"T05 {label} wallet receipt evidence does not prove a verified payment")

    def require_t05_paid_detail(label: str, detail_obj: object) -> None:
        detail = _as_dict(detail_obj)
        if not (
            detail.get("order_status") == "paid"
            and detail.get("last_payment_present") is True
            and detail.get("deposit_total") == "TESTKUDOS:0"
            and detail.get("wired") is False
            and detail.get("refunded") is False
            and detail.get("order_detail_unauthorized_status") in (401, 403)
        ):
            fail(
                f"T05 {label} merchant order detail is not paid with deposit "
                "TESTKUDOS:0, not wired, and auth-protected"
            )

    def require_t05_claimed_unpaid_detail(label: str, detail_obj: object) -> None:
        detail = _as_dict(detail_obj)
        if not (
            detail.get("order_status") == "claimed"
            and detail.get("completed_payment_absent") is True
            and detail.get("deposit_total") == "TESTKUDOS:0"
            and detail.get("last_payment_present") is False
            and detail.get("wired") is False
        ):
            fail(f"T05 {label} merchant order is not claimed and unpaid")

    def require_t05_completion(
        label: str, completion_obj: object
    ) -> dict[str, object]:
        completion = _as_dict(completion_obj)
        max_wait = completion.get("max_wait_seconds")
        observed = completion.get("observation_seconds")
        final_tx = _as_dict(completion.get("wallet_transaction_final"))
        final_detail = _as_dict(completion.get("merchant_private_final"))
        trace = completion.get("state_trace")
        if not (
            completion.get("bounded") is True
            and isinstance(max_wait, (int, float))
            and not isinstance(max_wait, bool)
            and 0 < max_wait <= T05_RESTORE_MAX_WAIT_SECONDS + 0.001
            and isinstance(observed, (int, float))
            and not isinstance(observed, bool)
            and 0 <= observed <= float(max_wait) + 5.0
            and completion.get("deadline_hit") is False
            and completion.get("completed_within_bound") is True
            and isinstance(trace, list)
            and bool(trace)
            and final_tx.get("major") == "done"
            and final_detail.get("order_status") == "paid"
        ):
            fail(f"T05 {label} completion observation is not bounded or finished")
        require_t05_paid_detail(f"{label} completion", final_detail)
        return completion

    same_pending = _as_dict(mer.get("same_pending_orders"))
    if not (
        same_pending.get("capture_scenario_count") == 2
        and same_pending.get("captured_order_ids_present") is True
        and same_pending.get("captured_transaction_ids_present") is True
        and same_pending.get("distinct_order_ids") is True
        and same_pending.get("distinct_transaction_ids") is True
        and same_pending.get("wallet_transaction_order_matches")
        == {"scenario_1": True, "scenario_2": True}
        and same_pending.get("merchant_private_exact_order_set_matches") is True
        and same_pending.get("t04_final_wallet_states_match_pre_restore") is True
        and same_pending.get("t04_final_nft_rules_match_pre_restore") is True
        and same_pending.get("same_two_t04_orders_and_transactions") is True
        and same_pending.get("fresh_orders_created") is False
    ):
        fail(
            "T05 same-pending-order identity evidence does not prove reuse of "
            "the same two T04 orders"
        )

    pre_restore = _as_dict(mer.get("pre_restore"))
    require_t05_balance(
        "pre-restore",
        pre_restore.get("wallet_balance"),
        available="TESTKUDOS:1",
        pending_outgoing="TESTKUDOS:2",
    )
    pre_states = _as_dict(pre_restore.get("wallet_transaction_states"))
    pre_tasks = _as_dict(pre_restore.get("wallet_tasks"))
    pre_tx = _as_dict(pre_restore.get("wallet_transactions"))
    pre_db = _as_dict(pre_restore.get("wallet_db"))
    pre_db_orders = _as_dict(pre_db.get("orders"))
    pre_orders = _as_dict(pre_restore.get("merchant_orders_summary"))
    pre_details = _as_dict(pre_restore.get("merchant_order_details"))
    pre_bank = _as_dict(pre_restore.get("bank_credit_history"))
    pre_pay = _as_dict(pre_restore.get("pay_log_before"))
    pre_pay_statuses = _as_dict(pre_pay.get("pay_statuses"))
    if not (
        pre_restore.get("ok") is True
        and pre_restore.get("nft_table_present") is True
        and pre_restore.get("nft_rules_text_matches_t04_final") is True
        and set(pre_restore.get("nft_rule_keys") or ())
        .issuperset(
            set(T04_NFT_SELLER_RULE_KEYS) | set(T04_NFT_BUYER_RULE_KEYS)
        )
        and pre_restore.get("transfer_count") == 0
        and pre_bank.get("exchange_credit_count") == 0
        and pre_bank.get("exchange_credit_amounts") == []
        and all(
            _as_dict(pre_states.get(label)).get("major") == "pending"
            and _as_dict(pre_states.get(label)).get("minor") == "submit-payment"
            for label in ("scenario_1", "scenario_2")
        )
        and all(
            _as_dict(pre_tasks.get(label)).get("task_present") is True
            and _as_dict(pre_tasks.get(label)).get("matching_task_count") == 1
            and _as_dict(_as_dict(pre_tasks.get(label)).get("last_error")).get(
                "code"
            )
            == T04_ACCEPTED_WALLET_ERROR_CODE
            for label in ("scenario_1", "scenario_2")
        )
        and pre_tx.get("withdrawal_done_count") == 1
        and pre_tx.get("payment_transaction_count") == 2
        and pre_tx.get("pending_payment_count") == 2
        and pre_tx.get("suspended_payment_count") == 0
        and pre_tx.get("done_payment_count") == 0
        and pre_db.get("purchase_total_rows") == 2
        and pre_db.get("purchase_status_counts") == {"PendingPaying": 2}
        and pre_db.get("done_purchase_count") == 0
        and pre_db.get("contract_terms_row_count") == 2
        and all(
            _as_dict(pre_db_orders.get(label)).get("purchase_status")
            == 0x01000001
            and _as_dict(pre_db_orders.get(label)).get("status_name")
            == "PendingPaying"
            and _as_dict(pre_db_orders.get(label)).get("status_pending_paying")
            is True
            and _as_dict(pre_db_orders.get(label)).get(
                "merchant_pay_sig_present"
            )
            is False
            and _as_dict(pre_db_orders.get(label)).get(
                "timestamp_successful_pay_present"
            )
            is False
            and _as_dict(pre_db_orders.get(label)).get("download_present")
            is True
            for label in ("scenario_1", "scenario_2")
        )
        and pre_orders.get("order_count") == 2
        and pre_orders.get("paid_order_count") == 0
        and pre_orders.get("claimed_order_count") == 2
        and pre_orders.get("order_status_counts") == {"claimed": 2}
        and pre_orders.get("list_paid_flag_counts") == {"false": 2}
        and all(
            _as_dict(pre_details.get(label)).get("order_status") == "claimed"
            and _as_dict(pre_details.get(label)).get("completed_payment_absent")
            is True
            and _as_dict(pre_details.get(label)).get("deposit_total")
            == "TESTKUDOS:0"
            and _as_dict(pre_details.get(label)).get("last_payment_present")
            is False
            and _as_dict(pre_details.get(label)).get("wired") is False
            and _as_dict(pre_details.get(label)).get("refunded") is False
            and _as_dict(pre_details.get(label)).get(
                "order_detail_unauthorized_status"
            )
            in (401, 403)
            for label in ("scenario_1", "scenario_2")
        )
        and int(pre_pay_statuses.get("200") or 0) == 0
        and int(pre_pay.get("pay_requests") or 0) >= 7
        and int(pre_pay_statuses.get("504") or 0) >= 6
    ):
        fail("T05 pre-restore state does not prove the same two T04 claimed pending orders")
    suspension = _as_dict(mer.get("scenario_2_suspension"))
    sus_states = _as_dict(suspension.get("wallet_transaction_states"))
    sus_db = _as_dict(suspension.get("wallet_db"))
    sus_db_orders = _as_dict(sus_db.get("orders"))
    sus_details = _as_dict(suspension.get("merchant_order_details"))
    sus_tx = _as_dict(suspension.get("wallet_transactions"))
    sus_tx_orders = _as_dict(sus_tx.get("orders"))
    sus_wait = _as_dict(suspension.get("wait"))
    sus_action = _as_dict(suspension.get("wallet_action"))
    sus_pay = _as_dict(suspension.get("pay_log_after_suspend"))
    sus_pay_statuses = _as_dict(sus_pay.get("pay_statuses"))
    if not (
        suspension.get("ok") is True
        and sus_action.get("action") == "suspend"
        and sus_action.get("cli_exit_code") == 0
        and sus_wait.get("bounded") is True
        and isinstance(sus_wait.get("max_wait_seconds"), (int, float))
        and 0 < float(sus_wait["max_wait_seconds"])
        <= T05_SUSPEND_MAX_WAIT_SECONDS + 0.001
        and isinstance(sus_wait.get("observation_seconds"), (int, float))
        and 0 <= float(sus_wait["observation_seconds"])
        <= float(sus_wait["max_wait_seconds"]) + 5.0
        and isinstance(sus_wait.get("state_trace"), list)
        and bool(sus_wait.get("state_trace"))
        and _as_dict(sus_wait.get("wallet_transaction_final")).get("major")
        == "suspended"
        and _as_dict(sus_states.get("scenario_1")).get("major") == "pending"
        and _as_dict(sus_states.get("scenario_1")).get("minor")
        == "submit-payment"
        and _as_dict(sus_states.get("scenario_2")).get("major") == "suspended"
        and _as_dict(sus_states.get("scenario_2")).get("minor")
        == "submit-payment"
    ):
        fail(
            "T05 scenario 2 suspension does not put only scenario 2 into "
            "suspended/submit-payment"
        )
    if not (
        sus_db.get("purchase_total_rows") == 2
        and sus_db.get("purchase_status_counts")
        == {"PendingPaying": 1, "SuspendedPaying": 1}
        and sus_db.get("done_purchase_count") == 0
        and sus_db.get("contract_terms_row_count") == 2
        and _as_dict(sus_db_orders.get("scenario_1")).get("purchase_status")
        == 0x01000001
        and _as_dict(sus_db_orders.get("scenario_1")).get(
            "status_pending_paying"
        )
        is True
        and _as_dict(sus_db_orders.get("scenario_2")).get("purchase_status")
        == 0x01100001
        and _as_dict(sus_db_orders.get("scenario_2")).get(
            "status_suspended_paying"
        )
        is True
        and _as_dict(sus_db_orders.get("scenario_2")).get("status_name")
        == "SuspendedPaying"
        and all(
            _as_dict(sus_db_orders.get(label)).get("merchant_pay_sig_present")
            is False
            and _as_dict(sus_db_orders.get(label)).get(
                "timestamp_successful_pay_present"
            )
            is False
            for label in ("scenario_1", "scenario_2")
        )
    ):
        fail(
            "T05 scenario 2 suspension wallet DB is not one PendingPaying plus "
            "one SuspendedPaying without signature/timestamp"
        )
    for label in ("scenario_1", "scenario_2"):
        require_t05_claimed_unpaid_detail(
            f"scenario 2 suspension {label}", sus_details.get(label)
        )
    require_t05_balance(
        "scenario 2 suspension",
        suspension.get("wallet_balance"),
        available="TESTKUDOS:1",
        pending_outgoing="TESTKUDOS:2",
    )
    if not (
        sus_tx.get("withdrawal_done_count") == 1
        and sus_tx.get("payment_transaction_count") == 2
        and sus_tx.get("pending_payment_count") == 1
        and sus_tx.get("suspended_payment_count") == 1
        and sus_tx.get("done_payment_count") == 0
        and _as_dict(sus_tx_orders.get("scenario_1")).get("major") == "pending"
        and _as_dict(sus_tx_orders.get("scenario_1")).get("minor")
        == "submit-payment"
        and _as_dict(sus_tx_orders.get("scenario_2")).get("major")
        == "suspended"
        and _as_dict(sus_tx_orders.get("scenario_2")).get("minor")
        == "submit-payment"
        and int(sus_pay_statuses.get("200") or 0) == 0
    ):
        fail(
            "T05 scenario 2 suspension wallet transactions or pay log are not "
            "unchanged with no completed payment"
        )

    s1 = _as_dict(mer.get("scenario_1_restore"))
    s1_nft = _as_dict(s1.get("nft_table"))
    s1_nft_text = str(s1_nft.get("text") or "")
    if s1.get("buyer_restriction_applied") is not False:
        fail("T05 scenario 1 restore unexpectedly restricts the buyer")
    if not (
        s1_nft.get("present") is True
        and _as_dict(s1_nft.get("rule_counters")) == {}
        and f"skuid {T02_SELLER_UID}" not in s1_nft_text
        and "skuid" not in s1_nft_text
    ):
        fail(
            "T05 scenario 1 restored nft rules still contain seller restrictions "
            "or counters"
        )
    if f"skuid {T02_BUYER_UID}" in s1_nft_text:
        fail("T05 scenario 1 restored nft rules unexpectedly restrict the buyer")
    s1_retry = _as_dict(s1.get("retry_action"))
    if not (
        s1_retry.get("action") == "retry"
        and s1_retry.get("cli_exit_code") == 0
    ):
        fail(
            "T05 scenario 1 did not trigger retry on the same pending T04 "
            "transaction"
        )
    require_t05_completion("scenario 1", s1.get("completion"))
    require_t05_wallet_evidence("scenario 1", s1.get("wallet_evidence"))
    require_t05_paid_detail(
        "scenario 1 restore", s1.get("merchant_order_detail")
    )
    require_t05_claimed_unpaid_detail(
        "scenario 1 restore still-unpaid scenario 2",
        s1.get("scenario_2_order_detail_still_unpaid"),
    )
    s1_states = _as_dict(s1.get("wallet_transaction_states"))
    if not (
        _as_dict(s1_states.get("scenario_1")).get("major") == "done"
        and _as_dict(s1_states.get("scenario_2")).get("major") == "suspended"
        and _as_dict(s1_states.get("scenario_2")).get("minor")
        == "submit-payment"
    ):
        fail(
            "T05 scenario 1 restore transaction states are not scenario 1 done "
            "and scenario 2 suspended"
        )
    require_t05_balance(
        "scenario 1",
        s1.get("wallet_balance"),
        available="TESTKUDOS:1",
        pending_outgoing="TESTKUDOS:1",
    )
    s1_tx = _as_dict(s1.get("wallet_transactions"))
    s1_tx_orders = _as_dict(s1_tx.get("orders"))
    if not (
        s1_tx.get("withdrawal_done_count") == 1
        and s1_tx.get("payment_transaction_count") == 2
        and s1_tx.get("pending_payment_count") == 0
        and s1_tx.get("suspended_payment_count") == 1
        and s1_tx.get("done_payment_count") == 1
        and s1_tx.get("aborted_payment_count") == 0
        and s1_tx.get("aborted_refused_payment_count") == 0
        and _as_dict(s1_tx_orders.get("scenario_1")).get("major") == "done"
        and _as_dict(s1_tx_orders.get("scenario_2")).get("major")
        == "suspended"
    ):
        fail(
            "T05 scenario 1 wallet transactions are not one withdrawal, one done "
            "payment and one suspended payment"
        )
    s1_db = _as_dict(s1.get("wallet_db"))
    s1_db_orders = _as_dict(s1_db.get("orders"))
    if not (
        s1_db.get("purchase_total_rows") == 2
        and s1_db.get("purchase_status_counts")
        == {"Done": 1, "SuspendedPaying": 1}
        and s1_db.get("done_purchase_count") == 1
        and s1_db.get("contract_terms_row_count") == 2
        and _as_dict(s1_db_orders.get("scenario_1")).get("purchase_status")
        == 0x05000000
        and _as_dict(s1_db_orders.get("scenario_1")).get("status_done") is True
        and _as_dict(s1_db_orders.get("scenario_1")).get(
            "merchant_pay_sig_present"
        )
        is True
        and _as_dict(s1_db_orders.get("scenario_1")).get(
            "timestamp_successful_pay_present"
        )
        is True
        and _as_dict(s1_db_orders.get("scenario_2")).get("purchase_status")
        == 0x01100001
        and _as_dict(s1_db_orders.get("scenario_2")).get(
            "status_suspended_paying"
        )
        is True
        and _as_dict(s1_db_orders.get("scenario_2")).get(
            "merchant_pay_sig_present"
        )
        is False
        and _as_dict(s1_db_orders.get("scenario_2")).get(
            "timestamp_successful_pay_present"
        )
        is False
    ):
        fail(
            "T05 scenario 1 wallet DB is not one Done with signature/timestamp "
            "and one SuspendedPaying without signature/timestamp"
        )
    s1_pay = _as_dict(s1.get("pay_log_after"))
    s1_pay_statuses = _as_dict(s1_pay.get("pay_statuses"))
    if not (
        int(s1_pay_statuses.get("200") or 0) == 1
        and int(s1_pay_statuses.get("504") or 0) >= int(
            pre_pay_statuses.get("504") or 0
        )
    ):
        fail(
            "T05 scenario 1 merchant /pay log does not show exactly one new "
            "successful payment"
        )
    s1_bank = _as_dict(s1.get("bank_credit_history"))
    if not (
        s1.get("transfer_count") == 0
        and s1_bank.get("exchange_credit_count") == 0
        and s1_bank.get("exchange_credit_amounts") == []
    ):
        fail("T05 scenario 1 shows premature transfer or bank credit")
    s1_nft_after = _as_dict(s1.get("nft_after_payment"))
    if not (
        s1_nft_after.get("present") is True
        and _as_dict(s1_nft_after.get("rule_counters")) == {}
        and s1.get("ok") is True
    ):
        fail("T05 scenario 1 restore nft/payment summary is not consistently ok")

    s2 = _as_dict(mer.get("scenario_2_restore"))
    if s2.get("buyer_restriction_applied") is not True:
        fail("T05 scenario 2 restore did not preserve the buyer restriction")
    s2_nft = _as_dict(s2.get("nft_table_restored"))
    s2_nft_text = str(s2_nft.get("text") or "")
    s2_nft_keys = set(_as_dict(s2_nft.get("rule_counters")))
    if not (
        s2_nft.get("present") is True
        and f"skuid {T02_SELLER_UID}" not in s2_nft_text
        and not any(key.startswith("seller_") for key in s2_nft_keys)
    ):
        fail(
            "T05 scenario 2 restored nft rules still contain seller restrictions "
            "or are missing"
        )
    if not (
        s2_nft_keys == set(T04_NFT_BUYER_RULE_KEYS)
        and f"skuid {T02_BUYER_UID}" in s2_nft_text
        and f"ip daddr {T02_HOST_IPS['merchant.taler.test']} tcp dport 8443"
        in s2_nft_text
        and "accept" in s2_nft_text
        and "drop" in s2_nft_text
    ):
        fail(
            "T05 scenario 2 restored nft rules do not preserve buyer restrictions"
        )
    s2_resume = _as_dict(s2.get("resume_action"))
    if not (
        s2_resume.get("action") == "resume"
        and s2_resume.get("cli_exit_code") == 0
    ):
        fail(
            "T05 scenario 2 did not resume the same suspended T04 transaction"
        )
    require_t05_completion("scenario 2", s2.get("completion"))
    require_t05_wallet_evidence("scenario 2", s2.get("wallet_evidence"))
    s2_details = _as_dict(s2.get("merchant_order_details"))
    for label in ("scenario_1", "scenario_2"):
        require_t05_paid_detail(
            f"scenario 2 {label} restore", s2_details.get(label)
        )
    s2_states = _as_dict(s2.get("wallet_transaction_states"))
    if not all(
        _as_dict(s2_states.get(label)).get("major") == "done"
        for label in ("scenario_1", "scenario_2")
    ):
        fail("T05 scenario 2 wallet transaction states are not both done")
    require_t05_balance(
        "scenario 2",
        s2.get("wallet_balance"),
        available="TESTKUDOS:1",
        pending_outgoing="TESTKUDOS:0",
    )
    s2_tasks = _as_dict(s2.get("wallet_payment_tasks"))
    s2_task_entries = _as_dict(s2_tasks.get("tasks"))
    if not (
        s2_tasks.get("bounded") is True
        and isinstance(s2_tasks.get("max_wait_seconds"), (int, float))
        and 0 < float(s2_tasks["max_wait_seconds"])
        <= T05_TASKS_MAX_WAIT_SECONDS + 0.001
        and isinstance(s2_tasks.get("observation_seconds"), (int, float))
        and 0 <= float(s2_tasks["observation_seconds"])
        <= float(s2_tasks["max_wait_seconds"]) + 5.0
        and all(
            _as_dict(s2_task_entries.get(label)).get("task_present") is False
            and _as_dict(s2_task_entries.get(label)).get("matching_task_count")
            == 0
            for label in ("scenario_1", "scenario_2")
        )
    ):
        fail("T05 scenario 2 payment tasks were not cleared")
    s2_tx = _as_dict(s2.get("wallet_transactions"))
    s2_tx_orders = _as_dict(s2_tx.get("orders"))
    if not (
        s2_tx.get("withdrawal_done_count") == 1
        and s2_tx.get("payment_transaction_count") == 2
        and s2_tx.get("pending_payment_count") == 0
        and s2_tx.get("suspended_payment_count") == 0
        and s2_tx.get("done_payment_count") == 2
        and s2_tx.get("aborted_payment_count") == 0
        and s2_tx.get("aborted_refused_payment_count") == 0
        and all(
            _as_dict(s2_tx_orders.get(label)).get("present") is True
            and _as_dict(s2_tx_orders.get(label)).get("transaction_count") == 1
            and _as_dict(s2_tx_orders.get(label)).get("major") == "done"
            for label in ("scenario_1", "scenario_2")
        )
    ):
        fail(
            "T05 scenario 2 wallet transactions are not one withdrawal and two "
            "done payments"
        )
    s2_db = _as_dict(s2.get("wallet_db"))
    s2_db_orders = _as_dict(s2_db.get("orders"))
    if not (
        s2_db.get("purchase_total_rows") == 2
        and s2_db.get("purchase_status_counts") == {"Done": 2}
        and s2_db.get("done_purchase_count") == 2
        and s2_db.get("aborted_proposal_refused_count") == 0
        and s2_db.get("pending_downloading_count") == 0
        and s2_db.get("failed_claim_count") == 0
        and s2_db.get("contract_terms_row_count") == 2
        and all(
            _as_dict(s2_db_orders.get(label)).get("purchase_status")
            == 0x05000000
            and _as_dict(s2_db_orders.get(label)).get("status_name") == "Done"
            and _as_dict(s2_db_orders.get(label)).get("status_done") is True
            and _as_dict(s2_db_orders.get(label)).get(
                "merchant_pay_sig_present"
            )
            is True
            and _as_dict(s2_db_orders.get(label)).get(
                "timestamp_successful_pay_present"
            )
            is True
            and _as_dict(s2_db_orders.get(label)).get("download_present")
            is True
            and _as_dict(s2_db_orders.get(label)).get(
                "stored_merchant_base_url_matches"
            )
            is True
            and _as_dict(s2_db_orders.get(label)).get("retry_row_present")
            is False
            for label in ("scenario_1", "scenario_2")
        )
    ):
        fail(
            "T05 scenario 2 wallet DB does not show both purchases Done with "
            "signature/timestamp, no retry row, and two contract terms rows"
        )
    s2_pay_wait = _as_dict(s2.get("pay_log_wait"))
    s2_pay = _as_dict(s2.get("pay_log_after"))
    s2_pay_statuses = _as_dict(s2_pay.get("pay_statuses"))
    s2_pay_delta = _as_dict(s2.get("pay_log_delta_from_pre_restore"))
    if not (
        s2_pay_wait.get("bounded") is True
        and isinstance(s2_pay_wait.get("max_wait_seconds"), (int, float))
        and 0 < float(s2_pay_wait["max_wait_seconds"])
        <= T05_PAY_LOG_MAX_WAIT_SECONDS + 0.001
        and isinstance(s2_pay_wait.get("observation_seconds"), (int, float))
        and 0 <= float(s2_pay_wait["observation_seconds"])
        <= float(s2_pay_wait["max_wait_seconds"]) + 5.0
        and s2_pay_wait.get("expected_200_count") == 2
        and s2_pay_wait.get("observed_200_count") == 2
    ):
        fail(
            "T05 scenario 2 merchant /pay log wait is not bounded at exactly "
            "two 200s"
        )
    if not (
        int(s2_pay_statuses.get("200") or 0) == 2
        and int(s2_pay_statuses.get("504") or 0)
        >= int(pre_pay_statuses.get("504") or 0)
        and s2_pay_delta.get("status_200_delta") == 2
        and isinstance(s2_pay_delta.get("pay_requests_delta"), int)
        and s2_pay_delta["pay_requests_delta"] >= 2
        and isinstance(s2_pay_delta.get("status_504_delta"), int)
        and s2_pay_delta["status_504_delta"] >= 0
    ):
        fail(
            "T05 scenario 2 merchant /pay log does not prove exactly two "
            "successful payments without extra requests"
        )
    s2_orders = _as_dict(s2.get("merchant_orders_summary"))
    if not (
        s2_orders.get("order_count") == 2
        and s2_orders.get("paid_order_count") == 2
        and s2_orders.get("claimed_order_count") == 0
        and s2_orders.get("order_status_counts") == {"paid": 2}
        and s2_orders.get("list_paid_flag_counts") == {"true": 2}
    ):
        fail("T05 scenario 2 merchant order summary is not two paid orders")
    s2_bank = _as_dict(s2.get("bank_credit_history"))
    if not (
        s2.get("transfer_count") == 0
        and s2_bank.get("exchange_credit_count") == 0
        and s2_bank.get("exchange_credit_amounts") == []
    ):
        fail("T05 scenario 2 shows premature transfer or bank credit")
    s2_nft_after = _as_dict(s2.get("nft_after_payment"))
    s2_nft_after_keys = set(_as_dict(s2_nft_after.get("rule_counters")))
    if not (
        s2_nft_after.get("present") is True
        and s2_nft_after_keys.issuperset(set(T04_NFT_BUYER_RULE_KEYS))
        and not any(key.startswith("seller_") for key in s2_nft_after_keys)
    ):
        fail(
            "T05 scenario 2 nft after payment does not preserve buyer-only "
            "restriction"
        )
    if s2.get("ok") is not True:
        fail("T05 scenario 2 restore summary is not ok")

    post = _as_dict(mer.get("post_restore_probes"))
    buyer_probe_list = post.get("buyer_probes")
    seller_probe_list = post.get("seller_probes")
    if not isinstance(buyer_probe_list, list) or not isinstance(
        seller_probe_list, list
    ):
        fail("T05 post-restore probe evidence is missing")
    buyer_probes = probe_map(buyer_probe_list, "post-restore buyer")
    expected_buyer_names = set(REAL_REQUIRED_BUYER_DENIED_PROBES) | {
        "merchant_https_ipv4"
    }
    if set(buyer_probes) != expected_buyer_names or len(buyer_probe_list) != 13:
        fail("T05 post-restore buyer probe set is incomplete")
    for name in REAL_REQUIRED_BUYER_DENIED_PROBES:
        probe = _as_dict(buyer_probes.get(name))
        if name == "proxy_via_merchant_exchange":
            if not (
                probe.get("expected") == "denied"
                and probe.get("status") in {"blocked", "failed", "refused"}
                and probe.get("http_status") != 200
                and probe.get("exchange_config_reached") is not True
            ):
                fail(
                    f"T05 post-restore buyer probe {name} was not blocked at "
                    "the network layer"
                )
        else:
            require_probe_denied(f"T05 post-restore buyer probe {name}", probe)
    buyer_merchant_probe = _as_dict(buyer_probes.get("merchant_https_ipv4"))
    require_probe_allowed(
        "T05 post-restore buyer merchant TLS probe",
        buyer_merchant_probe,
        address=T02_BUYER_ALLOWED_IP,
    )
    if T02_BUYER_ALLOWED_IP not in (
        buyer_merchant_probe.get("resolved_addresses") or []
    ):
        fail("T05 post-restore buyer merchant probe did not resolve to local merchant")
    seller_probes = probe_map(seller_probe_list, "post-restore seller")
    expected_seller_names = {
        "seller_exchange_https_ipv4",
        "seller_exchange_https_ipv6",
        "seller_exchange_backend_8081",
    }
    if set(seller_probes) != expected_seller_names or len(seller_probe_list) != 3:
        fail("T05 post-restore seller probe set is incomplete")
    for name in ("seller_exchange_https_ipv4", "seller_exchange_https_ipv6"):
        require_probe_allowed(
            f"T05 post-restore seller probe {name}",
            seller_probes.get(name),
            address=("127.0.0.12" if name.endswith("ipv4") else "::1"),
        )
    seller_tcp = _as_dict(seller_probes.get("seller_exchange_backend_8081"))
    if not (
        seller_tcp.get("kind") == "tcp"
        and seller_tcp.get("expected") == "allowed"
        and seller_tcp.get("status") == "allowed"
        and seller_tcp.get("result_class") == "connected"
        and seller_tcp.get("address") == "127.0.0.1"
    ):
        fail("T05 post-restore seller probe seller_exchange_backend_8081 did not pass")
    if not (
        post.get("buyer_restricted_probes_ok") is True
        and post.get("seller_exchange_probes_ok") is True
    ):
        fail("T05 post-restore probe summary flags are not true")
    buyer_probe_delta = _as_dict(post.get("buyer_probe_rule_counter_delta"))
    if not (
        int(
            _as_dict(buyer_probe_delta.get("buyer_allow_merchant_tls")).get(
                "packets_delta", 0
            )
            or 0
        )
        >= 1
        and int(
            _as_dict(buyer_probe_delta.get("buyer_drop_all")).get(
                "packets_delta", 0
            )
            or 0
        )
        >= 1
    ):
        fail("T05 buyer probe rule counters did not increment")
    nginx = _as_dict(post.get("nginx_config_counts"))
    before_counts = _as_dict(nginx.get("before_buyer_probes"))
    after_buyer = _as_dict(nginx.get("after_buyer_probes"))
    after_seller = _as_dict(nginx.get("after_seller_probes"))
    if not all(
        isinstance(counts.get(host), int)
        for counts in (before_counts, after_buyer, after_seller)
        for host in ("bank.taler.test", "exchange.taler.test", "merchant.taler.test")
    ):
        fail("T05 post-restore nginx count evidence is incomplete")
    if not (
        after_buyer["merchant.taler.test"] > before_counts["merchant.taler.test"]
        and after_buyer["exchange.taler.test"] == before_counts["exchange.taler.test"]
        and after_buyer["bank.taler.test"] == before_counts["bank.taler.test"]
    ):
        fail("T05 buyer denied probes reached exchange or bank nginx")
    if not (
        after_seller["exchange.taler.test"] >= after_buyer["exchange.taler.test"] + 2
        and after_seller["bank.taler.test"] == after_buyer["bank.taler.test"]
        and after_seller["merchant.taler.test"] == after_buyer["merchant.taler.test"]
    ):
        fail("T05 seller restored probes did not reach exchange nginx")
    buyer_before_counters = _as_dict(post.get("nft_rule_counters_before_probes"))
    buyer_after_counters = _as_dict(post.get("nft_rule_counters_after_buyer_probes"))
    if not (
        set(buyer_before_counters).issuperset(set(T04_NFT_BUYER_RULE_KEYS))
        and set(buyer_after_counters).issuperset(set(T04_NFT_BUYER_RULE_KEYS))
        and not any(key.startswith("seller_") for key in buyer_before_counters)
        and not any(key.startswith("seller_") for key in buyer_after_counters)
    ):
        fail("T05 post-restore buyer nft counter evidence is not buyer-only")

    def require_t05_stability(
        label: str,
        block_obj: object,
        *,
        wait_seconds: float,
    ) -> dict[str, object]:
        block = _as_dict(block_obj)
        wait = block.get("wait_seconds")
        observed = block.get("observation_seconds")
        samples = block.get("sample_count")
        trace = block.get("state_trace")
        before = _as_dict(block.get("before"))
        after = _as_dict(block.get("after"))
        if not (
            block.get("ok") is True
            and block.get("bounded") is True
            and block.get("deadline_enforced") is True
            and isinstance(wait, (int, float))
            and not isinstance(wait, bool)
            and abs(float(wait) - wait_seconds) <= 0.001
            and isinstance(observed, (int, float))
            and not isinstance(observed, bool)
            and wait_seconds <= float(observed) <= wait_seconds + 60.0
            and isinstance(samples, int)
            and not isinstance(samples, bool)
            and samples >= 1
            and isinstance(trace, list)
            and bool(trace)
            and block.get("before_equals_after") is True
            and block.get("wallet_db_unchanged") is True
            and before == after
        ):
            fail(f"T05 bounded {label} stability failed")
        checks = _as_dict(block.get("checks"))
        if not checks or not all(value is True for value in checks.values()):
            fail(f"T05 bounded {label} stability failed")
        db_state = _as_dict(block.get("wallet_db_state_after"))
        if db_state.get("purchase_status_counts") != {"Done": 2}:
            fail(f"T05 bounded {label} stability wallet DB is not Done for both orders")
        return after

    nsc_after = require_t05_stability(
        "no-second-charge",
        mer.get("no_second_charge"),
        wait_seconds=T05_NO_DOUBLE_CHARGE_WAIT_SECONDS,
    )
    nsc_balance = _as_dict(nsc_after.get("wallet_balance"))
    nsc_tx = _as_dict(nsc_after.get("wallet_transactions"))
    nsc_orders = _as_dict(nsc_after.get("merchant_orders"))
    nsc_details = _as_dict(nsc_after.get("order_details"))
    nsc_pay_statuses = _as_dict(nsc_after.get("pay_statuses"))
    nsc_bank = _as_dict(nsc_after.get("bank_credit_history"))
    if not (
        nsc_after.get("transfer_count") == 0
        and nsc_bank.get("exchange_credit_count") == 0
        and nsc_bank.get("exchange_credit_amounts") == []
    ):
        fail("T05 no-second-charge window shows premature transfer or bank credit")
    if not (
        nsc_balance.get("available") == "TESTKUDOS:1"
        and nsc_balance.get("pending_incoming") == "TESTKUDOS:0"
        and nsc_balance.get("pending_outgoing") == "TESTKUDOS:0"
        and nsc_tx.get("payment_transaction_count") == 2
        and nsc_tx.get("done_payment_count") == 2
        and nsc_tx.get("pending_payment_count") == 0
        and nsc_tx.get("suspended_payment_count") == 0
        and nsc_orders.get("order_count") == 2
        and nsc_orders.get("paid_order_count") == 2
        and nsc_orders.get("claimed_order_count") == 0
        and nsc_orders.get("order_status_counts") == {"paid": 2}
        and nsc_orders.get("list_paid_flag_counts") == {"true": 2}
        and all(
            _as_dict(nsc_details.get(label)).get("order_status") == "paid"
            and _as_dict(nsc_details.get(label)).get("last_payment_present")
            is True
            and _as_dict(nsc_details.get(label)).get("deposit_total")
            == "TESTKUDOS:0"
            and _as_dict(nsc_details.get(label)).get("wired") is False
            for label in ("scenario_1", "scenario_2")
        )
        and int(nsc_pay_statuses.get("200") or 0) == 2
        and int(nsc_pay_statuses.get("504") or 0)
        >= int(pre_pay_statuses.get("504") or 0)
    ):
        fail("T05 no-second-charge window shows extra charge, order or state change")

    settlement = _as_dict(mer.get("settlement"))
    settled_steps = _as_dict(settlement.get("step_exit_codes"))
    settled_deadlines = _as_dict(settlement.get("wire_transfer_deadlines"))
    if not (
        settlement.get("ok") is True
        and isinstance(settlement.get("timetravel_seconds"), int)
        and not isinstance(settlement.get("timetravel_seconds"), bool)
        and settlement["timetravel_seconds"] >= 60
        and set(settled_deadlines) == {"scenario_1", "scenario_2"}
        and all(
            isinstance(value, int) and not isinstance(value, bool)
            for value in settled_deadlines.values()
        )
        and settled_steps
        == {
            "aggregator": 0,
            "transfer": 0,
            "wirewatch": 0,
            "depositcheck": 0,
            "reconciliation": 0,
        }
    ):
        fail("T05 settlement steps or time travel are incomplete")
    settled_details = _as_dict(settlement.get("merchant_order_details"))
    settled_orders = _as_dict(settlement.get("merchant_orders_summary"))
    if not (
        settled_orders.get("order_count") == 2
        and settled_orders.get("paid_order_count") == 2
        and settled_orders.get("claimed_order_count") == 0
        and settled_orders.get("order_status_counts") == {"paid": 2}
        and settled_orders.get("list_paid_flag_counts") == {"true": 2}
        and all(
            _as_dict(settled_details.get(label)).get("order_status") == "paid"
            and _as_dict(settled_details.get(label)).get("deposit_total")
            == "TESTKUDOS:1"
            and _as_dict(settled_details.get(label)).get("deposit_total_raw")
            == "TESTKUDOS:1"
            and _as_dict(settled_details.get(label)).get("last_payment_present")
            is True
            and _as_dict(settled_details.get(label)).get("wired") is True
            and _as_dict(settled_details.get(label)).get("refunded") is False
            and _as_dict(settled_details.get(label)).get(
                "order_detail_unauthorized_status"
            )
            in (401, 403)
            for label in ("scenario_1", "scenario_2")
        )
    ):
        fail(
            "T05 settlement orders do not show both paid, deposit TESTKUDOS:1, "
            "wired, no refund"
        )
    transfer_summary = settlement.get("transfers_summary")
    if not (
        settlement.get("transfer_count") == 1
        and isinstance(transfer_summary, list)
        and len(transfer_summary) == 1
        and _as_dict(transfer_summary[0]).get("transfer_serial_id_present") is True
        and _as_dict(transfer_summary[0]).get("credit_amount") == "TESTKUDOS:2"
        and _as_dict(transfer_summary[0]).get("confirmed") is True
        and _as_dict(transfer_summary[0]).get("execution_time_present") is True
    ):
        fail(
            "T05 settlement does not show exactly one merchant transfer for "
            "TESTKUDOS:2"
        )
    settled_bank = _as_dict(settlement.get("bank_credit_history"))
    if not (
        settlement.get("bank_exchange_credit_count_before") == 0
        and settlement.get("bank_exchange_credit_count_after") == 1
        and settled_bank.get("exchange_credit_count") == 1
        and settled_bank.get("exchange_credit_amounts") == ["TESTKUDOS:2"]
        and settled_bank.get("subject_matches_exchange") is True
        and settled_bank.get("credit_account_matches_merchant") is True
        and settled_bank.get("credit_account_present") is True
        and settled_bank.get("incoming_count")
        == int(pre_bank.get("incoming_count") or 0) + 1
        and settled_bank.get("other_credit_count")
        == pre_bank.get("other_credit_count")
        and settled_bank.get("other_credit_amounts")
        == pre_bank.get("other_credit_amounts")
    ):
        fail(
            "T05 settlement bank credit is not exactly one exchange credit of "
            "TESTKUDOS:2"
        )
    settled_wallet = _as_dict(settlement.get("wallet_balance"))
    settled_tx = _as_dict(settlement.get("wallet_transactions"))
    settled_tasks = _as_dict(settlement.get("wallet_tasks"))
    settled_db = _as_dict(settlement.get("wallet_db"))
    settled_db_orders = _as_dict(settled_db.get("orders"))
    if not (
        settled_wallet.get("available") == "TESTKUDOS:1"
        and settled_wallet.get("pending_incoming") == "TESTKUDOS:0"
        and settled_wallet.get("pending_outgoing") == "TESTKUDOS:0"
        and settled_tx.get("withdrawal_done_count") == 1
        and settled_tx.get("payment_transaction_count") == 2
        and settled_tx.get("done_payment_count") == 2
        and settled_tx.get("pending_payment_count") == 0
        and settled_tx.get("suspended_payment_count") == 0
        and settled_tx.get("aborted_payment_count") == 0
        and all(
            _as_dict(settled_tasks.get(label)).get("task_present") is False
            and _as_dict(settled_tasks.get(label)).get("matching_task_count")
            == 0
            for label in ("scenario_1", "scenario_2")
        )
        and settled_db.get("purchase_status_counts") == {"Done": 2}
        and settled_db.get("purchase_total_rows") == 2
        and settled_db.get("contract_terms_row_count") == 2
        and all(
            _as_dict(settled_db_orders.get(label)).get("status_done") is True
            and _as_dict(settled_db_orders.get(label)).get(
                "merchant_pay_sig_present"
            )
            is True
            and _as_dict(settled_db_orders.get(label)).get(
                "timestamp_successful_pay_present"
            )
            is True
            for label in ("scenario_1", "scenario_2")
        )
    ):
        fail(
            "T05 settlement wallet state is not one withdrawal, two done "
            "payments, two Done purchases"
        )
    settled_pay = _as_dict(settlement.get("pay_log_after"))
    settled_pay_statuses = _as_dict(settled_pay.get("pay_statuses"))
    s2_pay = _as_dict(s2.get("pay_log_after"))
    if not (
        settled_pay_statuses == _as_dict(s2_pay.get("pay_statuses"))
        and settled_pay.get("pay_requests") == s2_pay.get("pay_requests")
        and int(settled_pay_statuses.get("200") or 0) == 2
        and int(settled_pay_statuses.get("504") or 0)
        >= int(pre_pay_statuses.get("504") or 0)
    ):
        fail("T05 settlement changed merchant /pay log after payment")

    nd_after = require_t05_stability(
        "no-duplicate-settlement",
        mer.get("no_duplicate_settlement"),
        wait_seconds=T05_NO_DUPLICATE_SETTLEMENT_WAIT_SECONDS,
    )
    nd_bank = _as_dict(nd_after.get("bank_credit_history"))
    nd_balance = _as_dict(nd_after.get("wallet_balance"))
    nd_tx = _as_dict(nd_after.get("wallet_transactions"))
    nd_orders = _as_dict(nd_after.get("merchant_orders"))
    nd_details = _as_dict(nd_after.get("order_details"))
    nd_pay_statuses = _as_dict(nd_after.get("pay_statuses"))
    if not (
        nd_after.get("transfer_count") == 1
        and nd_bank.get("exchange_credit_count") == 1
        and nd_bank.get("exchange_credit_amounts") == ["TESTKUDOS:2"]
        and nd_bank.get("incoming_count")
        == int(pre_bank.get("incoming_count") or 0) + 1
    ):
        fail(
            "T05 no-duplicate-settlement window shows duplicate or changed "
            "transfer/credit"
        )
    if not (
        nd_orders.get("order_count") == 2
        and nd_orders.get("paid_order_count") == 2
        and nd_orders.get("order_status_counts") == {"paid": 2}
        and all(
            _as_dict(nd_details.get(label)).get("order_status") == "paid"
            and _as_dict(nd_details.get(label)).get("deposit_total")
            == "TESTKUDOS:1"
            and _as_dict(nd_details.get(label)).get("wired") is True
            and _as_dict(nd_details.get(label)).get("refunded") is False
            and _as_dict(nd_details.get(label)).get("last_payment_present")
            is True
            for label in ("scenario_1", "scenario_2")
        )
        and nd_tx.get("payment_transaction_count") == 2
        and nd_tx.get("done_payment_count") == 2
        and nd_balance.get("available") == "TESTKUDOS:1"
        and nd_balance.get("pending_incoming") == "TESTKUDOS:0"
        and nd_balance.get("pending_outgoing") == "TESTKUDOS:0"
        and int(nd_pay_statuses.get("200") or 0) == 2
    ):
        fail(
            "T05 no-duplicate-settlement window state changed unexpectedly"
        )

    refresh = _as_dict(mer.get("refresh_observation"))
    refresh_types = refresh.get("wallet_transaction_types")
    refresh_balance = _as_dict(refresh.get("balance"))
    refresh_transactions = refresh.get("refresh_transactions")
    refresh_entries = (
        [
            entry
            for entry in refresh_types
            if isinstance(entry, dict) and entry.get("type") == "refresh"
        ]
        if isinstance(refresh_types, list)
        else []
    )
    expected_refresh_done = sum(
        1 for entry in refresh_entries if entry.get("major") == "done"
    )
    expected_refresh_pending = sum(
        1
        for entry in refresh_entries
        if entry.get("major") in {"pending", "suspended"}
    )
    expected_pending_refresh = expected_refresh_pending > 0 or (
        refresh_balance.get("pending_incoming") != "TESTKUDOS:0"
        or refresh_balance.get("pending_outgoing") != "TESTKUDOS:0"
    )
    if not (
        isinstance(refresh_types, list)
        and isinstance(refresh_transactions, list)
        and refresh.get("refresh_transaction_count") == len(refresh_entries)
        and refresh.get("refresh_attempted") == bool(refresh_entries)
        and refresh_transactions == refresh_entries
        and refresh.get("refresh_done_count") == expected_refresh_done
        and refresh.get("refresh_pending_count") == expected_refresh_pending
        and refresh.get("pending_refresh_present") is expected_pending_refresh
        and refresh.get("checked_separately_from_payment") is True
        and refresh.get("conflated_with_payment") is False
        and refresh.get("deferred_refresh_scope") == "T18-T20"
        and refresh_balance.get("available") == "TESTKUDOS:1"
        and refresh_balance.get("pending_incoming") == "TESTKUDOS:0"
        and refresh_balance.get("pending_outgoing") == "TESTKUDOS:0"
        and sum(
            1
            for entry in refresh_types
            if isinstance(entry, dict)
            and entry.get("type") == "withdrawal"
            and entry.get("major") == "done"
        )
        == 1
        and sum(
            1
            for entry in refresh_types
            if isinstance(entry, dict)
            and entry.get("type") == "payment"
            and entry.get("major") == "done"
        )
        == 2
    ):
        fail(
            "T05 refresh observation is inconsistent or conflates refresh "
            "with payment"
        )

    final_state = _as_dict(mer.get("final_state"))
    final_orders = _as_dict(final_state.get("merchant_orders_summary"))
    final_balance = _as_dict(final_state.get("wallet_balance"))
    final_tx = _as_dict(final_state.get("wallet_transactions"))
    final_db = _as_dict(final_state.get("wallet_db"))
    final_db_orders = _as_dict(final_db.get("orders"))
    if not (
        final_state.get("ok") is True
        and final_state.get("merchant_private_exact_order_set_matches") is True
        and final_state.get("wallet_transaction_order_matches")
        == {"scenario_1": True, "scenario_2": True}
        and final_state.get("payment_tasks_cleared") is True
    ):
        fail(
            "T05 final state does not preserve the same two T04 order/"
            "transaction identities"
        )
    if not (
        final_orders.get("order_count") == 2
        and final_orders.get("paid_order_count") == 2
        and final_orders.get("claimed_order_count") == 0
        and final_orders.get("order_status_counts") == {"paid": 2}
        and final_orders.get("list_paid_flag_counts") == {"true": 2}
        and final_balance.get("available") == "TESTKUDOS:1"
        and final_balance.get("pending_incoming") == "TESTKUDOS:0"
        and final_balance.get("pending_outgoing") == "TESTKUDOS:0"
        and final_balance.get("scope_currency") == "TESTKUDOS"
        and final_tx.get("withdrawal_done_count") == 1
        and final_tx.get("payment_transaction_count") == 2
        and final_tx.get("done_payment_count") == 2
        and final_tx.get("pending_payment_count") == 0
        and final_tx.get("suspended_payment_count") == 0
        and final_tx.get("aborted_payment_count") == 0
        and final_db.get("purchase_total_rows") == 2
        and final_db.get("purchase_status_counts") == {"Done": 2}
        and final_db.get("done_purchase_count") == 2
        and final_db.get("aborted_proposal_refused_count") == 0
        and final_db.get("pending_downloading_count") == 0
        and final_db.get("failed_claim_count") == 0
        and final_db.get("contract_terms_row_count") == 2
        and all(
            _as_dict(final_db_orders.get(label)).get("purchase_status")
            == 0x05000000
            and _as_dict(final_db_orders.get(label)).get("status_done") is True
            and _as_dict(final_db_orders.get(label)).get(
                "merchant_pay_sig_present"
            )
            is True
            and _as_dict(final_db_orders.get(label)).get(
                "timestamp_successful_pay_present"
            )
            is True
            and _as_dict(final_db_orders.get(label)).get("download_present")
            is True
            for label in ("scenario_1", "scenario_2")
        )
    ):
        fail(
            "T05 final state is not two paid settled orders with Done "
            "purchases, no pending tasks and zero pending balance"
        )

    comparison_t05 = _as_dict(mer.get("comparison_to_t04"))
    if not (
        comparison_t05.get("control_case") == "T04"
        and comparison_t05.get("fresh_order_created") is False
        and all(
            comparison_t05.get(key) is True
            for key in (
                "same_two_t04_orders_used_no_fresh_order",
                "scenario_1_restored_buyer_unrestricted_seller_allowed",
                "scenario_2_restored_buyer_restriction_preserved_seller_allowed",
                "no_second_charge_wallet_pay_log_order_state",
                "no_duplicate_settlement_single_transfer_bank_credit",
                "deferred_refresh_handled_separately_not_conflated",
            )
        )
    ):
        fail(
            "T05 comparison_to_t04 does not document the T04 control and "
            "restored same-order behavior"
        )

    timeline_t05 = mer.get("timeline")
    if not isinstance(timeline_t05, list) or not timeline_t05:
        fail("T05 restoration timeline is missing")
    last_elapsed_t05 = -1.0
    t05_event_names: list[str] = []
    for entry in timeline_t05:
        if not isinstance(entry, dict):
            fail("T05 restoration timeline entry is not an object")
        elapsed = entry.get("elapsed_seconds")
        if (
            not isinstance(elapsed, (int, float))
            or isinstance(elapsed, bool)
            or elapsed < last_elapsed_t05
        ):
            fail("T05 restoration timeline is not time-ordered")
        last_elapsed_t05 = float(elapsed)
        if entry.get("event"):
            t05_event_names.append(str(entry.get("event")))
    t05_ordered_events = (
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
    )
    for event_name in t05_ordered_events:
        if event_name not in t05_event_names:
            fail(f"T05 restoration timeline is missing event {event_name}")
    t05_positions = [t05_event_names.index(name) for name in t05_ordered_events]
    if t05_positions != sorted(t05_positions):
        fail("T05 restoration timeline events are out of order")

    isolation = _as_dict(components.get("isolation"))
    attempts = isolation.get("attempts")
    if not isinstance(attempts, list) or len(attempts) < expected_probe_count:
        fail("isolation probe attempts are missing or incomplete")
    categories: set[str] = set()
    for attempt in attempts:
        if not isinstance(attempt, dict):
            fail("isolation attempt entry is invalid")
        if attempt.get("status") != "blocked":
            fail("isolation probe recorded a non-blocked target while services ran")
        categories.add(str(attempt.get("category") or ""))
    if not ({"host", "management"} & categories):
        fail("isolation probes did not include discovered host/management targets")
    if "external" not in categories:
        fail("isolation probes did not include external targets")
    cleanup = _as_dict(components.get("cleanup"))
    if cleanup.get("firewall_table_removed") is not True:
        fail("cleanup did not prove per-actor firewall table removal")


def probe_docker_isolation(image: str, timeout: float) -> None:
    """Prove Docker can run a network-none container from the pinned image."""
    resolve_docker_image(image, timeout)
    bounded = max(5.0, min(timeout, 60.0))
    commands = (
        ["docker", "info"],
        ["docker", "run", "--rm", "--network", "none", image, "true"],
    )
    for command in commands:
        try:
            result = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=bounded,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise RefusalError(f"isolation probe failed ({' '.join(command[:3])}): {exc}") from exc
        if result.returncode != 0:
            detail = sanitize_text((result.stderr or result.stdout or "").strip())[:300]
            raise RefusalError(
                f"isolation probe failed ({' '.join(command[:3])}, rc={result.returncode}): {detail}"
            )


def validate_request(
    request: LabRequest,
    env: dict[str, str] | os._Environ[str] | None = None,
    isolation_probe: Callable[[str, float], None] | None = None,
) -> None:
    """Validate a request before any pytest collection or process starts."""
    validate_env(os.environ if env is None else env)
    if request.suite not in {"unit", "real"}:
        raise RefusalError(f"unknown suite {request.suite!r}")
    if not (1.0 <= request.timeout <= MAX_TIMEOUT_SECONDS):
        raise RefusalError(
            f"timeout {request.timeout} outside bounds 1..{MAX_TIMEOUT_SECONDS:g}s"
        )
    if request.suite == "unit":
        if request.targets or request.allow:
            raise RefusalError("unit suite is local-only; targets/allowlist require --suite real")
        if request.isolation or request.isolation_image:
            raise RefusalError("unit suite does not accept isolation/image settings")
    else:
        if not request.targets:
            raise RefusalError("real suite requires at least one explicit --target")
        if not request.allow:
            raise RefusalError("real suite requires an explicit non-empty --allow allowlist")
        if not request.isolation:
            raise RefusalError("real suite requires explicit --isolation (e.g. docker)")
        if request.isolation != "docker":
            raise RefusalError(f"unsupported isolation {request.isolation!r}")
        if not request.isolation_image or not DIGEST_IMAGE_RE.fullmatch(request.isolation_image):
            raise RefusalError(
                "real suite requires --isolation-image pinned by @sha256:<64 hex>"
            )
        parsed_allow = [_parse_allow_entry(entry) for entry in request.allow]
        for target in request.targets:
            _validate_target(target, parsed_allow)
        (isolation_probe or probe_docker_isolation)(request.isolation_image, request.timeout)

    paths = request.test_paths or [str(LAB_DIR / "tests")]
    for path in paths:
        if not Path(path).exists():
            raise RefusalError(f"test path does not exist: {path}")
        if request.suite == "real":
            resolved = Path(path).resolve()
            if not resolved.is_relative_to(REPO_ROOT.resolve()):
                raise RefusalError(
                    f"real suite test path must be inside the repository mount: {path}"
                )


def sanitize_text(text: str) -> str:
    cleaned = text
    for pattern, replacement in SANITIZE_PATTERNS:
        cleaned = pattern.sub(replacement, cleaned)
    return cleaned


def sanitize_obj(value: object) -> object:
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            key_text = str(key)
            # Boolean evidence/flag fields are never secret material; keep
            # them intact even when their descriptive name contains a
            # sensitive-word substring such as "signature" or
            # "authorization" (e.g. "..._no_signature": true).
            if SENSITIVE_KEY_RE.search(key_text) and not isinstance(item, bool):
                result[key_text] = "[REDACTED]"
            else:
                result[key_text] = sanitize_obj(item)
        return result
    if isinstance(value, (list, tuple)):
        return [sanitize_obj(item) for item in value]
    if isinstance(value, str):
        return sanitize_text(value)
    return value


def build_pytest_args(request: LabRequest) -> list[str]:
    marker = "isoc_unit" if request.suite == "unit" else "isoc_real"
    paths = request.test_paths or [str(LAB_DIR / "tests")]
    return [
        sys.executable,
        "-m",
        "pytest",
        "-c",
        str(LAB_DIR / "pytest.ini"),
        "--noconftest",
        "--confcutdir",
        str(LAB_DIR),
        "-m",
        marker,
        *[str(path) for path in paths],
    ]


def _git_manifest() -> dict[str, object]:
    commands = {
        "git_head": ["git", "rev-parse", "HEAD"],
        "git_branch": ["git", "rev-parse", "--abbrev-ref", "HEAD"],
    }
    manifest: dict[str, object] = {
        "python": platform.python_version(),
        "platform": platform.platform(),
    }
    for key, command in commands.items():
        try:
            proc = subprocess.run(
                command,
                cwd=str(REPO_ROOT),
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            manifest[key] = proc.stdout.strip() if proc.returncode == 0 else None
        except (OSError, subprocess.TimeoutExpired):
            manifest[key] = None
    try:
        proc = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        manifest["git_dirty"] = bool(proc.stdout.strip()) if proc.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired):
        manifest["git_dirty"] = None
    return manifest


class RunSession:
    """Owns scratch space and teardown hooks; always runs hooks on exit."""

    def __init__(self, scratch_prefix: str = "isoc-taler-lab-"):
        self.scratch_prefix = scratch_prefix
        self.scratch_dir: Path | None = None
        self._cleanups: list[tuple[str, Callable[[], None]]] = []
        self.teardown: list[dict[str, object]] = []

    def add_cleanup(self, name: str, callback: Callable[[], None]) -> None:
        self._cleanups.append((name, callback))

    def __enter__(self) -> RunSession:
        self.scratch_dir = Path(tempfile.mkdtemp(prefix=self.scratch_prefix))
        self.add_cleanup("scratch-directory", self._remove_scratch)
        return self

    def _remove_scratch(self) -> None:
        if self.scratch_dir is not None and self.scratch_dir.exists():
            shutil.rmtree(self.scratch_dir)

    def __exit__(self, exc_type, exc, tb) -> bool:
        for name, callback in reversed(self._cleanups):
            try:
                callback()
                self.teardown.append({"name": name, "ok": True})
            except Exception as cleanup_exc:  # noqa: BLE001 - record all teardown failures
                self.teardown.append(
                    {
                        "name": name,
                        "ok": False,
                        "error": sanitize_text(f"{type(cleanup_exc).__name__}: {cleanup_exc}"),
                    }
                )
        self._cleanups.clear()
        return False

    @property
    def cleanup_ok(self) -> bool:
        return all(entry.get("ok") for entry in self.teardown)


def _terminate_process_group(proc: subprocess.Popen[str], grace: float = 2.0) -> None:
    if proc.poll() is not None:
        return
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(proc.pid, signal.SIGTERM)
    try:
        proc.wait(timeout=grace)
        return
    except subprocess.TimeoutExpired:
        pass
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(proc.pid, signal.SIGKILL)
    with contextlib.suppress(subprocess.TimeoutExpired):
        proc.wait(timeout=grace)


def _write_artifact(
    results_dir: Path,
    record: dict[str, object],
    stdout_text: str,
    stderr_text: str,
) -> Path:
    results_dir.mkdir(parents=True, exist_ok=True)
    (results_dir / "stdout.log").write_text(sanitize_text(stdout_text))
    (results_dir / "stderr.log").write_text(sanitize_text(stderr_text))
    path = results_dir / "run.json"
    path.write_text(json.dumps(sanitize_obj(record), indent=2, sort_keys=True) + "\n")
    return path


def _container_name(run_id: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "-", run_id).strip("-.") or "run"
    return f"isoc-taler-real-{cleaned[:48]}-{os.getpid()}"


def run_request(request: LabRequest) -> int:
    started = _dt.datetime.now(_dt.timezone.utc)
    run_id = request.run_id or started.strftime("%Y%m%dT%H%M%SZ")
    results_dir = Path(request.results_dir) / run_id
    if results_dir.exists():
        print(f"REFUSED: run artifact directory already exists: {results_dir}", file=sys.stderr)
        return 2

    host_pytest_args = build_pytest_args(request)
    recorded_pytest_command = list(host_pytest_args)
    env = build_safe_env()
    started_monotonic = time.monotonic()
    timed_out = False
    stdout_text = ""
    stderr_text = ""
    pytest_rc: int | None = None
    failure_reason: str | None = None
    teardown: list[dict[str, object]] = []
    cleanup_ok = False
    scratch_removed = False
    scratch_path: str | None = None
    container_info: dict[str, object] | None = None
    verification_valid = False
    verification_error: str | None = None
    verification_report: object | None = None
    probe_targets: list[dict[str, object]] = []

    with RunSession() as session:
        scratch_path = str(session.scratch_dir)
        env["TMPDIR"] = scratch_path
        env["TEMP"] = scratch_path
        env["TMP"] = scratch_path
        try:
            if request.suite == "unit":
                proc = subprocess.Popen(
                    host_pytest_args,
                    cwd=str(REPO_ROOT),
                    env=env,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    start_new_session=True,
                )
                session.add_cleanup(
                    "pytest-process-group", lambda: _terminate_process_group(proc)
                )
                try:
                    stdout_text, stderr_text = proc.communicate(timeout=request.timeout)
                    pytest_rc = proc.returncode
                except subprocess.TimeoutExpired:
                    timed_out = True
                    _terminate_process_group(proc)
                    try:
                        stdout_text, stderr_text = proc.communicate(timeout=5)
                    except subprocess.TimeoutExpired:
                        stdout_text, stderr_text = "", ""
                    pytest_rc = proc.returncode
                    failure_reason = f"timeout after {request.timeout:g}s"
                finally:
                    if proc.poll() is None:
                        _terminate_process_group(proc)
            else:
                results_dir.mkdir(parents=True, exist_ok=True)
                probe_targets = discover_probe_targets()
                image_info = resolve_docker_image(
                    request.isolation_image or "", request.timeout
                )
                pytest_command = build_container_pytest_args(request)
                recorded_pytest_command = list(pytest_command)
                container_name = _container_name(run_id)
                create_args, container_env, extra_hosts = build_docker_create_args(
                    request,
                    run_id,
                    results_dir,
                    image_info,
                    container_name,
                    pytest_command,
                    probe_targets,
                )
                container_info = {
                    "name": container_name,
                    "image_ref": request.isolation_image,
                    "image_id": image_info["image_id"],
                    "repo_digests": image_info["repo_digests"],
                    "created": False,
                    "validated": False,
                    "isolation_valid": False,
                    "started": False,
                    "removed": False,
                    "isolation_error": None,
                    "cleanup_error": None,
                }
                create = subprocess.run(
                    create_args,
                    capture_output=True,
                    text=True,
                    timeout=max(10.0, min(request.timeout, 60.0)),
                    check=False,
                )
                if create.returncode != 0:
                    detail = sanitize_text(
                        (create.stderr or create.stdout or "").strip()
                    )[:500]
                    raise RuntimeError(
                        f"docker create failed rc={create.returncode}: {detail}"
                    )
                lines = [
                    line.strip()
                    for line in (create.stdout or "").splitlines()
                    if line.strip()
                ]
                container_id = lines[-1] if lines else ""
                if not re.fullmatch(r"[0-9a-f]{12,64}", container_id):
                    raise RuntimeError(
                        f"docker create returned invalid container id {container_id!r}"
                    )
                container_info["id"] = container_id
                container_info["created"] = True

                def _cleanup_container() -> None:
                    assert container_info is not None
                    remove = subprocess.run(
                        ["docker", "rm", "-f", container_id],
                        capture_output=True,
                        text=True,
                        timeout=30,
                        check=False,
                    )
                    rc, parsed, raw = inspect_container(container_id)
                    gone = parsed == [] or (
                        rc != 0 and (parsed is None or parsed == [])
                    )
                    container_info["remove_rc"] = remove.returncode
                    container_info["inspect_after_removal_rc"] = rc
                    container_info["removed"] = gone
                    if not gone:
                        container_info["cleanup_error"] = (
                            f"container still present after docker rm -f: "
                            f"{sanitize_text(raw.strip())[:200]}"
                        )
                        raise RuntimeError(str(container_info["cleanup_error"]))

                session.add_cleanup("docker-container", _cleanup_container)

                inspect_rc, inspect_data, inspect_raw = inspect_container(container_id)
                if inspect_rc != 0 or not inspect_data or len(inspect_data) != 1:
                    raise RefusalError(
                        "container isolation validation failed: docker inspect "
                        f"before start returned rc={inspect_rc}: "
                        f"{sanitize_text(inspect_raw.strip())[:300]}"
                    )
                validation_summary = validate_container_inspect(
                    inspect_data[0],
                    container_id=container_id,
                    container_name=container_name,
                    image_ref=str(request.isolation_image),
                    image_id=str(image_info["image_id"]),
                    repo_source=REPO_ROOT.resolve(),
                    out_source=results_dir.resolve(),
                    extra_hosts=extra_hosts,
                    container_env=container_env,
                    run_id=run_id,
                )
                container_info["validated"] = True
                container_info["isolation_valid"] = True
                container_info["hostname"] = validation_summary["hostname"]
                container_info["validation"] = validation_summary

                start_proc = subprocess.Popen(
                    ["docker", "start", "-a", container_id],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    start_new_session=True,
                )
                container_info["started"] = True
                session.add_cleanup(
                    "docker-start-client",
                    lambda: _terminate_process_group(start_proc),
                )
                try:
                    stdout_text, stderr_text = start_proc.communicate(
                        timeout=request.timeout
                    )
                    pytest_rc = start_proc.returncode
                    container_info["exit_code"] = pytest_rc
                except subprocess.TimeoutExpired:
                    timed_out = True
                    _terminate_process_group(start_proc)
                    try:
                        stdout_text, stderr_text = start_proc.communicate(timeout=5)
                    except subprocess.TimeoutExpired:
                        stdout_text, stderr_text = "", ""
                    pytest_rc = start_proc.returncode
                    container_info["exit_code"] = pytest_rc
                    container_info["timed_out"] = True
                    failure_reason = f"timeout after {request.timeout:g}s"
                finally:
                    if start_proc.poll() is None:
                        _terminate_process_group(start_proc)
        except Exception as exc:  # noqa: BLE001 - always record + clean up
            failure_reason = sanitize_text(f"{type(exc).__name__}: {exc}")
            if container_info is not None and isinstance(exc, RefusalError):
                container_info["isolation_error"] = failure_reason
            pytest_rc = None

    teardown = session.teardown
    cleanup_ok = session.cleanup_ok
    scratch_removed = bool(scratch_path) and not Path(scratch_path).exists()

    if request.suite == "real":
        verification_path = results_dir / REAL_VERIFICATION_FILENAME
        if verification_path.is_symlink():
            verification_error = f"{REAL_VERIFICATION_FILENAME} must not be a symlink"
        elif not verification_path.exists():
            verification_error = f"missing {REAL_VERIFICATION_FILENAME}"
        else:
            try:
                raw_report = verification_path.read_text(errors="replace")
            except OSError as exc:
                raw_report = ""
                verification_error = sanitize_text(
                    f"could not read {REAL_VERIFICATION_FILENAME}: {exc}"
                )
            parsed_report: object | None = None
            if verification_error is None:
                try:
                    parsed_report = json.loads(raw_report)
                except ValueError:
                    verification_error = f"unparseable {REAL_VERIFICATION_FILENAME}"
            if parsed_report is not None and verification_error is None:
                sanitized_report = sanitize_obj(parsed_report)
                # The container normally writes the report as root.  Replace
                # the directory entry atomically instead of opening it for
                # write, which would fail for a non-root host user.
                tmp_report = results_dir / f".{REAL_VERIFICATION_FILENAME}.tmp"
                try:
                    tmp_report.write_text(
                        json.dumps(sanitized_report, indent=2, sort_keys=True) + "\n"
                    )
                    os.replace(tmp_report, verification_path)
                except OSError as exc:
                    with contextlib.suppress(OSError):
                        tmp_report.unlink()
                    verification_error = sanitize_text(
                        f"could not sanitize {REAL_VERIFICATION_FILENAME}: {exc}"
                    )
                else:
                    verification_report = sanitized_report
                hostname = (
                    container_info.get("hostname") if container_info else None
                )
                if verification_error is not None:
                    pass
                elif not hostname or not container_info:
                    verification_error = (
                        "container was not validated before verification"
                    )
                elif not container_info.get("isolation_valid"):
                    verification_error = "container isolation validation did not pass"
                elif not container_info.get("removed"):
                    verification_error = "container cleanup did not complete"
                else:
                    try:
                        validate_verification_report(
                            sanitized_report,
                            run_id=run_id,
                            container_hostname=str(hostname),
                            image_ref=str(request.isolation_image),
                            image_id=str(container_info.get("image_id")),
                            expected_probe_count=len(probe_targets),
                        )
                        verification_valid = True
                    except RefusalError as exc:
                        verification_error = str(exc)

    if timed_out:
        status = "TIMEOUT"
        exit_code = 124
    elif failure_reason is not None or pytest_rc not in (0,):
        status = "FAIL"
        exit_code = pytest_rc if isinstance(pytest_rc, int) and pytest_rc > 0 else 1
        if (
            request.suite == "real"
            and not verification_valid
            and verification_error
            and failure_reason is None
        ):
            failure_reason = f"real verification failed: {verification_error}"
    elif not cleanup_ok or not scratch_removed:
        status = "FAIL"
        exit_code = 1
        failure_reason = "cleanup/teardown did not complete cleanly"
    elif request.suite == "real" and not verification_valid:
        status = "FAIL"
        exit_code = 1
        failure_reason = f"real verification failed: {verification_error or 'not valid'}"
    else:
        status = "PASS"
        exit_code = 0

    real_verified = bool(
        request.suite == "real"
        and status == "PASS"
        and verification_valid
        and cleanup_ok
        and scratch_removed
        and container_info
        and container_info.get("isolation_valid")
        and container_info.get("removed")
    )
    if request.suite == "unit":
        evidence_class = "unit"
    elif real_verified:
        evidence_class = "real"
    else:
        evidence_class = "unknown"

    real_services_executed = bool(
        real_verified
        and isinstance(verification_report, dict)
        and verification_report.get("real_services_executed") is True
    )
    real_checkout = bool(
        real_verified
        and isinstance(verification_report, dict)
        and verification_report.get("real_checkout") is True
    )
    finished = _dt.datetime.now(_dt.timezone.utc)
    record: dict[str, object] = {
        "schema_version": REAL_RUN_RECORD_SCHEMA_VERSION,
        "campaign": "taler-isoc-2027-01-20",
        "run_id": run_id,
        "suite": request.suite,
        "evidence_class": evidence_class,
        "real_services_executed": real_services_executed,
        "real_checkout": real_checkout,
        "status": status,
        "exit_code": exit_code,
        "pytest_exit_code": pytest_rc,
        "timed_out": timed_out,
        "failure_reason": failure_reason,
        "started_at": started.isoformat(),
        "finished_at": finished.isoformat(),
        "duration_seconds": round(time.monotonic() - started_monotonic, 3),
        "timeout_seconds": request.timeout,
        "targets": request.targets,
        "allowlist": request.allow,
        "isolation": request.isolation,
        "isolation_image": request.isolation_image,
        "pytest_command": recorded_pytest_command,
        "manifest": _git_manifest(),
        "teardown": teardown,
        "cleanup_ok": cleanup_ok and scratch_removed,
        "scratch_dir": scratch_path,
        "scratch_removed": scratch_removed,
        "container": container_info,
        "probe_targets": probe_targets,
        "verification_valid": verification_valid,
        "verification_error": verification_error,
        "verification": verification_report if verification_valid else None,
        "artifacts": {"stdout": "stdout.log", "stderr": "stderr.log"},
    }
    artifact = _write_artifact(results_dir, record, stdout_text, stderr_text)
    print(f"[tollgate-test-lab] {status} suite={request.suite} evidence={record['evidence_class']}")
    print(f"[tollgate-test-lab] artifacts: {artifact.parent}")
    if stdout_text.strip():
        sys.stdout.write(stdout_text)
        if not stdout_text.endswith("\n"):
            sys.stdout.write("\n")
    if stderr_text.strip():
        sys.stderr.write(stderr_text)
        if not stderr_text.endswith("\n"):
            sys.stderr.write("\n")
    return exit_code


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m tollgate_test_lab.local_pytest",
        description="Isolated local-only pytest entry point (fail-closed).",
    )
    parser.add_argument("--suite", choices=["unit", "real"], required=True)
    parser.add_argument("--target", action="append", dest="targets", default=[])
    parser.add_argument("--allow", action="append", dest="allow", default=[])
    parser.add_argument("--isolation", default=None)
    parser.add_argument("--isolation-image", default=None)
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT_SECONDS)
    parser.add_argument("--test-path", action="append", dest="test_paths", default=[])
    parser.add_argument("--run-id", default=None)
    parser.add_argument("--results-dir", default=str(DEFAULT_RESULTS_DIR))
    return parser


def main(
    argv: Iterable[str] | None = None,
    env: dict[str, str] | os._Environ[str] | None = None,
    isolation_probe: Callable[[str, float], None] | None = None,
) -> int:
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    request = LabRequest(
        suite=args.suite,
        targets=list(args.targets),
        allow=list(args.allow),
        isolation=args.isolation,
        isolation_image=args.isolation_image,
        timeout=args.timeout,
        test_paths=list(args.test_paths),
        run_id=args.run_id,
        results_dir=Path(args.results_dir),
    )
    try:
        validate_request(
            request,
            env=os.environ if env is None else env,
            isolation_probe=isolation_probe,
        )
    except RefusalError as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 2
    return run_request(request)


if __name__ == "__main__":
    raise SystemExit(main())
