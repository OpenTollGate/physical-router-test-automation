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
REAL_VERIFICATION_SCHEMA_VERSION = 7
REAL_RUN_RECORD_SCHEMA_VERSION = 7
REAL_CASE_ID = "T06"
REAL_PARENT_CONTROL = "T05"
REAL_CASE_EXPECTED_REAL_CHECKOUT = {
    "T01": True,
    "T02": True,
    "T03": False,
    "T04": False,
    "T05": True,
    "T06": True,
}
REAL_CASE_PARENT_CONTROL = {
    "T01": None,
    "T02": "T01",
    "T03": "T02",
    "T04": "T03",
    "T05": "T04",
    "T06": "T05",
}
T02_BUYER_UID = 2001
T02_SELLER_UID = 2002
T02_HOST_IPS = {
    "bank.taler.test": "127.0.0.11",
    "exchange.taler.test": "127.0.0.12",
    "merchant.taler.test": "127.0.0.13",
}
T02_BUYER_ALLOWED_IP = T02_HOST_IPS["merchant.taler.test"]
T06_PREFUND_AMOUNT = 4
T06_FALSE_HINT_OBSERVATION_SECONDS = 8.0
T06_RESTORE_CLAIM_MAX_WAIT_SECONDS = 30.0
T06_TRUE_CLAIM_MAX_WAIT_SECONDS = 30.0
T06_NO_AUTOPAY_OBSERVATION_SECONDS = 2.0
T06_CONFIRM_PAY_MAX_WAIT_SECONDS = 150.0
T05_RESTORE_MAX_WAIT_SECONDS = 120.0
T06_TASKS_MAX_WAIT_SECONDS = 10.0
T06_REFRESH_OBSERVATION_MAX_WAIT_SECONDS = 10.0
T06_EVIDENCE_SCOPE = "local_disposable_taler_stack_not_android"
CONTAINER_ALLOWED_CAP_ADD = ("CAP_NET_ADMIN",)
REAL_REQUIRED_COMPONENTS = (
    "wallet",
    "merchant",
    "exchange",
    "funding",
    "network_hint_gating",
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
REAL_REQUIRED_T06_FLAGS = (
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
    """Validate the T06 real-lab evidence report written inside the container."""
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
            "schema_version must be integer 7 (schemas 1/2/3/4/5/6 are not a "
            "T06 network-availability-hint gating verification)"
        )
    case = report.get("case")
    if case != REAL_CASE_ID:
        fail("case must be T06")
    if case not in REAL_CASE_PARENT_CONTROL:
        fail(f"unknown verification case {case!r}")
    if report.get("comparison_control") != REAL_CASE_PARENT_CONTROL[case]:
        fail("comparison_control must be T05")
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
    if report.get("test_currency_only") is not True:
        fail("test_currency_only must be boolean true")
    if report.get("real_services_executed") is not True:
        fail("real_services_executed must be boolean true")
    expected_checkout = REAL_CASE_EXPECTED_REAL_CHECKOUT[case]
    if report.get("real_checkout") is not expected_checkout:
        fail(
            "real_checkout must be "
            f"{'true' if expected_checkout else 'false'} for case {case}"
        )
    if report.get("not_android_evidence") is not True:
        fail("not_android_evidence must be boolean true")
    if report.get("evidence_scope") != T06_EVIDENCE_SCOPE:
        fail(
            "evidence_scope must be "
            f"{T06_EVIDENCE_SCOPE!r} (local disposable Taler stack, not Android)"
        )
    if report.get("android_stack_used") is not False:
        fail("android_stack_used must be boolean false")

    versions = _as_dict(report.get("versions"))
    for package in REAL_REQUIRED_VERSIONS:
        value = versions.get(package)
        if not isinstance(value, str) or not value.strip():
            fail(f"missing version evidence for {package}")

    components = _as_dict(report.get("components"))
    for legacy, label in (
        ("purchase", "completed T02 purchase component"),
        ("merchant_unreachable", "legacy T03 component"),
        ("restriction", "legacy T02 component"),
        ("merchant_exchange_denied", "legacy T04 component"),
        ("merchant_exchange_restored", "legacy T05 component"),
    ):
        if legacy in components:
            fail(f"T06 must not include {label} {legacy}")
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
    require_flags("network_hint_gating", REAL_REQUIRED_T06_FLAGS)
    require_flags("cleanup", REAL_REQUIRED_CLEANUP_FLAGS)

    funding = _as_dict(components.get("funding"))
    if funding.get("currency") != "TESTKUDOS":
        fail("funding evidence does not prove TESTKUDOS-only test currency")
    if funding.get("balance_available") != "TESTKUDOS:4":
        fail("funding evidence does not show the T06 TESTKUDOS:4 prefund")
    if funding.get("withdraw_exit_code") != 0:
        fail("funding evidence does not show a completed wallet withdrawal")

    wallet_component = _as_dict(components.get("wallet"))
    if (
        wallet_component.get("withdrawal_state") != "done"
        or wallet_component.get("balance_available") != "TESTKUDOS:4"
    ):
        fail("wallet component does not show the completed TESTKUDOS:4 prefund")

    merchant = _as_dict(components.get("merchant"))
    if (
        merchant.get("order_create_http_status") not in (200, 201)
        or merchant.get("order_detail_status") != 200
        or merchant.get("order_detail_state") != "unpaid"
        or merchant.get("order_detail_amount") != "TESTKUDOS:1"
        or merchant.get("order_detail_unauthorized_status") not in (401, 403)
        or merchant.get("order_created") is not True
        or merchant.get("authenticated_order_detail_verified") is not True
    ):
        fail("merchant component does not summarize a created 100 MB unpaid T06 order")
    if (
        merchant.get("t06_order_count") != 2
        or merchant.get("t06_paid_order_count") != 2
        or merchant.get("t06_claimed_order_count") != 0
        or merchant.get("t06_order_status_counts") != {"paid": 2}
        or merchant.get("t06_list_paid_flag_counts") != {"true": 2}
        or merchant.get("t06_claim_requests") != 2
        or merchant.get("t06_claim_status_counts") != {"200": 2}
        or merchant.get("t06_pay_requests") != 2
        or merchant.get("t06_pay_status_counts") != {"200": 2}
        or merchant.get("t06_transfer_count") != 1
        or merchant.get("t06_exchange_bank_credit_count") != 1
    ):
        fail("merchant component does not summarize two paid T06 orders")

    # No raw payment URIs, request URLs, tokens, transaction IDs or receipt
    # secrets may appear in the sanitized verification report.
    serialized = json.dumps(report, sort_keys=True)
    for forbidden in (
        "requestUrl",
        "access_token",
        "taler://",
        "payto://",
        "Bearer ",
        "txn:payment:",
    ):
        if forbidden in serialized:
            fail(f"sanitized report leaks forbidden secret marker {forbidden!r}")

    def require_balance(
        label: str,
        value: object,
        available: str,
        *,
        pending_outgoing: str = "TESTKUDOS:0",
        pending_incoming: str = "TESTKUDOS:0",
    ) -> None:
        snap = _as_dict(value)
        if (
            snap.get("available") != available
            or snap.get("pending_incoming") != pending_incoming
            or snap.get("pending_outgoing") != pending_outgoing
            or snap.get("scope_currency") != "TESTKUDOS"
            or snap.get("test_currency_balance_count") != 1
        ):
            fail(
                f"T06 wallet balance {label} is not {available} with pending "
                f"outgoing {pending_outgoing} and incoming {pending_incoming}"
            )

    def require_time_ordered_trace(label: str, trace_obj: object) -> None:
        if not isinstance(trace_obj, list) or not trace_obj:
            fail(f"T06 {label} state trace is missing")
        last = -1.0
        for entry in trace_obj:
            if not isinstance(entry, dict):
                fail(f"T06 {label} state trace entry is not an object")
            elapsed = entry.get("elapsed_seconds")
            if (
                not isinstance(elapsed, (int, float))
                or isinstance(elapsed, bool)
                or elapsed < last
            ):
                fail(f"T06 {label} state trace is not time-ordered")
            last = float(elapsed)

    def require_product(label: str, product_obj: object) -> None:
        product = _as_dict(product_obj)
        if (
            product.get("product_id") != "isoc-100mb"
            or product.get("quantity") != 100
            or product.get("unit") != "MB"
            or product.get("price") != "TESTKUDOS:1"
            or "100000000" not in str(product.get("description") or "")
        ):
            fail(f"T06 {label} product is not the expected 100 MB TESTKUDOS:1 entitlement")

    def require_order_created(label: str, order_obj: object) -> None:
        order = _as_dict(order_obj)
        if order.get("order_create_http_status") not in (200, 201):
            fail(f"T06 {label} order was not created while merchant was reachable")
        if order.get("initial_order_status") != "unpaid":
            fail(f"T06 {label} initial merchant private order was not unpaid")
        if order.get("order_detail_unauthorized_status") not in (401, 403):
            fail(f"T06 {label} initial private order detail exposed without auth")
        if order.get("order_amount") != "TESTKUDOS:1":
            fail(f"T06 {label} order amount is not TESTKUDOS:1")
        if order.get("entitlement_bytes") != 100_000_000:
            fail(f"T06 {label} order does not prove a 100,000,000-byte entitlement")
        require_product(label, order.get("product"))

    def require_unpaid_order(label: str, detail_obj: object, status: str) -> None:
        detail = _as_dict(detail_obj)
        if (
            detail.get("order_status") != status
            or detail.get("completed_payment_absent") is not True
            or detail.get("deposit_total") != "TESTKUDOS:0"
            or detail.get("last_payment_present") is not False
            or detail.get("wired") is not False
            or detail.get("refunded") is not False
            or detail.get("order_detail_unauthorized_status") not in (401, 403)
        ):
            fail(f"T06 {label} merchant private order shows payment, wire or exposure")

    def require_paid_unwired_detail(label: str, detail_obj: object) -> None:
        detail = _as_dict(detail_obj)
        if (
            detail.get("order_status") != "paid"
            or detail.get("completed_payment_absent") is not False
            or detail.get("deposit_total") != "TESTKUDOS:0"
            or detail.get("last_payment_present") is not True
            or detail.get("wired") is not False
            or detail.get("refunded") is not False
            or detail.get("order_detail_unauthorized_status") not in (401, 403)
        ):
            fail(f"T06 {label} merchant order is not paid with deposit TESTKUDOS:0, not wired, and auth-protected")

    def require_settled_detail(label: str, detail_obj: object) -> None:
        detail = _as_dict(detail_obj)
        if (
            detail.get("order_status") != "paid"
            or detail.get("completed_payment_absent") is not False
            or detail.get("deposit_total") != "TESTKUDOS:1"
            or detail.get("deposit_total_raw") != "TESTKUDOS:1"
            or detail.get("last_payment_present") is not True
            or detail.get("wired") is not True
            or detail.get("refunded") is not False
            or detail.get("order_detail_unauthorized_status") not in (401, 403)
        ):
            fail(f"T06 {label} settlement order is not paid, deposit TESTKUDOS:1, wired, no refund")

    def require_orders_summary(
        label: str,
        value: object,
        *,
        order_count: int,
        statuses: dict[str, int],
        paid: int,
        claimed: int,
        flags: dict[str, int],
    ) -> None:
        summary = _as_dict(value)
        if summary != {
            "order_count": order_count,
            "order_status_counts": statuses,
            "paid_order_count": paid,
            "claimed_order_count": claimed,
            "list_paid_flag_counts": flags,
        }:
            fail(f"T06 {label} merchant private order summary is wrong")

    def require_hint_api(label: str, api_obj: object, available: bool) -> None:
        api = _as_dict(api_obj)
        seconds = api.get("seconds")
        if (
            api.get("requested_is_network_available") is not available
            or api.get("cli_exit_code") != 0
            or api.get("response_type") != "response"
            or api.get("operation") != "hintNetworkAvailability"
            or api.get("result") != {}
            or not isinstance(seconds, (int, float))
            or isinstance(seconds, bool)
            or seconds < 0
        ):
            fail(
                f"T06 {label} hintNetworkAvailability response is not the "
                f"confirmed {str(available).lower()} wallet API response"
            )

    def require_clear_task(label: str, task_obj: object) -> None:
        task = _as_dict(task_obj)
        if task.get("task_present") is not False or task.get("matching_task_count") != 0:
            fail(f"T06 {label} payment task was not cleared")
        if not isinstance(task.get("last_error"), dict):
            fail(f"T06 {label} payment task error summary is missing")

    def require_dialog_proposed_state(label: str, state_obj: object) -> None:
        state = _as_dict(state_obj)
        if (
            state.get("type") != "payment"
            or state.get("major") != "dialog"
            or state.get("minor") != "proposed"
            or state.get("has_order_info") is not True
            or state.get("has_contract_terms") is not False
        ):
            fail(f"T06 {label} wallet transaction is not dialog/proposed with order info and no contract terms")

    def require_dialog_db(label: str, db_obj: object) -> None:
        db = _as_dict(db_obj)
        db_error = _as_dict(db.get("retry_last_error"))
        if (
            db.get("status_name") != "DialogProposed"
            or db.get("purchase_status") != 0x01010000
            or db.get("status_pending_downloading_proposal") is not False
            or db.get("status_pending_paying") is not False
            or db.get("status_done") is not False
            or db.get("download_present") is not True
            or db.get("merchant_pay_sig_present") is not False
            or db.get("timestamp_successful_pay_present") is not False
            or db.get("abort_reason_present") is not False
            or db.get("fail_reason_present") is not False
            or db_error.get("present") is not False
        ):
            fail(f"T06 {label} wallet DB does not prove DialogProposed with download present and no signature/timestamp")

    def require_done_db(label: str, entry_obj: object) -> None:
        entry = _as_dict(entry_obj)
        db_error = _as_dict(entry.get("retry_last_error"))
        if (
            entry.get("purchase_row_count") != 1
            or entry.get("purchase_status") != 0x05000000
            or entry.get("status_name") != "Done"
            or entry.get("status_done") is not True
            or entry.get("status_pending_downloading_proposal") is not False
            or entry.get("status_pending_paying") is not False
            or entry.get("status_suspended_paying") is not False
            or entry.get("status_aborted_proposal_refused") is not False
            or entry.get("status_failed_claim") is not False
            or entry.get("merchant_pay_sig_present") is not True
            or entry.get("timestamp_successful_pay_present") is not True
            or entry.get("download_present") is not True
            or entry.get("retry_row_present") is not False
            or db_error.get("present") is not False
            or entry.get("abort_reason_present") is not False
            or entry.get("fail_reason_present") is not False
        ):
            fail(f"T06 {label} wallet DB is not Done with signature/timestamp, download present and no retry row")

    def require_done_db_block(label: str, db_obj: object) -> dict[str, object]:
        db = _as_dict(db_obj)
        orders = _as_dict(db.get("orders"))
        if (
            db.get("purchase_total_rows") != 2
            or db.get("purchase_status_counts") != {"Done": 2}
            or db.get("done_purchase_count") != 2
            or db.get("aborted_proposal_refused_count") != 0
            or db.get("pending_downloading_count") != 0
            or db.get("failed_claim_count") != 0
            or db.get("contract_terms_row_count") != 2
            or not isinstance(db.get("operation_retries_row_count"), int)
            or isinstance(db.get("operation_retries_row_count"), bool)
            or db.get("operation_retries_row_count") < 0
        ):
            fail(f"T06 {label} wallet DB aggregate does not show exactly two Done purchases")
        for key in ("a", "b"):
            require_done_db(f"{label} order {key}", orders.get(key))
        return db

    def require_done_tx_summary(label: str, tx_obj: object) -> None:
        tx = _as_dict(tx_obj)
        if (
            tx.get("withdrawal_done_count") != 1
            or tx.get("payment_transaction_count") != 2
            or tx.get("pending_payment_count") != 0
            or tx.get("suspended_payment_count") != 0
            or tx.get("done_payment_count") != 2
            or tx.get("aborted_payment_count") != 0
            or tx.get("aborted_refused_payment_count") != 0
        ):
            fail(f"T06 {label} wallet transactions must be one withdrawal and two done payments only")
        if tx.get("orders") != {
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
        }:
            fail(f"T06 {label} wallet transactions do not map exactly one done transaction each to orders a and b")

    def require_pay_log(
        label: str, pay_obj: object, *, requests: int, statuses: dict[str, int]
    ) -> None:
        pay = _as_dict(pay_obj)
        if (
            pay.get("pay_requests") != requests
            or pay.get("pay_statuses") != statuses
        ):
            fail(f"T06 {label} merchant /pay log is not {requests} request(s) with statuses {statuses}")
        for key in (
            "log_line_count",
            "pay_phase12_count",
            "pay_phase14_count",
            "pay_suspended_phase11_count",
        ):
            value = pay.get(key)
            if not isinstance(value, int) or isinstance(value, bool) or value < 0:
                fail(f"T06 {label} merchant /pay log summary field {key} is missing")

    def require_claim_stats(
        label: str, claim_obj: object, *, requests: int, statuses: dict[str, int]
    ) -> None:
        claim = _as_dict(claim_obj)
        if (
            claim.get("claim_requests") != requests
            or claim.get("claim_statuses") != statuses
        ):
            fail(f"T06 {label} merchant /claim log is not {requests} request(s) with statuses {statuses}")

    def require_pay_delta(
        label: str,
        delta_obj: object,
        *,
        requests: int,
        status_200: int,
        status_504: int = 0,
    ) -> None:
        delta = _as_dict(delta_obj)
        if (
            delta.get("pay_requests_delta") != requests
            or delta.get("status_200_delta") != status_200
            or delta.get("status_504_delta") != status_504
            or delta.get("phase14_delta") != requests
        ):
            fail(f"T06 {label} merchant /pay delta is not {requests} request(s) with {status_200} 200 and no extra charge")
        statuses_delta = _as_dict(delta.get("pay_statuses_delta"))
        if any(value != 0 for code, value in statuses_delta.items() if code not in {"200", "504"}):
            fail(f"T06 {label} merchant /pay statuses show unexpected responses")

    def require_probe_batch(
        label: str,
        batch_obj: object,
        baseline_text: str,
        baseline_rule_keys: list[str],
    ) -> None:
        batch = _as_dict(batch_obj)
        if batch.get("ok") is not True:
            fail(f"T06 {label} restricted probe batch is not ok")
        if batch.get("buyer_probes_all_expectations_met") is not True:
            fail(f"T06 {label} settled probe expectations are not reported as met")
        probes = batch.get("buyer_probes")
        if not isinstance(probes, list) or len(probes) != 13:
            fail(f"T06 {label} must contain 13 buyer probes")
        if batch.get("buyer_probe_count") != 13:
            fail(f"T06 {label} buyer probe count is not 13")
        by_name = {
            str(item.get("name")): item for item in probes if isinstance(item, dict)
        }
        expected_names = set(REAL_REQUIRED_BUYER_DENIED_PROBES) | {"merchant_https_ipv4"}
        if set(by_name) != expected_names:
            fail(f"T06 {label} buyer probe names do not match the restricted merchant-only probe set")
        for name in REAL_REQUIRED_BUYER_DENIED_PROBES:
            probe = _as_dict(by_name.get(name))
            if (
                probe.get("expected") != "denied"
                or probe.get("status") == "allowed"
                or probe.get("status") not in {"blocked", "failed", "refused"}
                or probe.get("http_status") == 200
                or probe.get("exchange_config_reached") is not False
                or probe.get("tls_verified") is True
            ):
                fail(f"T06 {label} buyer {name} forbidden probe was not blocked at the network layer")
            if probe.get("status") == "blocked" and probe.get("result_class") not in {
                "timeout",
                "network_denied",
            }:
                fail(f"T06 {label} buyer {name} forbidden probe was not blocked at the network layer")
            if not isinstance(probe.get("result_class"), str) or not probe.get(
                "result_class"
            ):
                fail(f"T06 {label} buyer {name} forbidden probe has no result class")

        def require_merchant_tls(prefix: str, probe_obj: object) -> None:
            probe = _as_dict(probe_obj)
            if (
                probe.get("name") != "merchant_https_ipv4"
                or probe.get("expected") != "allowed"
                or probe.get("status") != "allowed"
                or probe.get("address") != "127.0.0.13"
                or "127.0.0.13" not in (probe.get("resolved_addresses") or [])
                or probe.get("tls_verified") is not True
                or probe.get("tls_verified_without_insecure_flags") is not True
                or probe.get("http_status") != 200
                or probe.get("response_json_currency") != "TESTKUDOS"
            ):
                fail(f"{prefix} real TLS success control did not pass")

        require_merchant_tls(
            f"T06 {label} buyer merchant TLS probe",
            by_name.get("merchant_https_ipv4"),
        )
        batch_merchant_probe = _as_dict(batch.get("merchant_https_probe"))
        if batch_merchant_probe != by_name.get("merchant_https_ipv4"):
            fail(f"T06 {label} merchant HTTPS probe summary does not match the probe result")
        if (
            batch.get("merchant_tls_verified_without_insecure_flags") is not True
            or batch.get("merchant_nginx_config_increased") is not True
            or batch.get("exchange_nginx_config_unchanged") is not True
            or batch.get("bank_nginx_config_unchanged") is not True
        ):
            fail(f"T06 {label} merchant-only nginx/TLS summary flags are not all true")
        if (
            batch.get("nft_table_present_before") is not True
            or batch.get("nft_table_present_after") is not True
            or batch.get("nft_rules_text_before") != baseline_text
            or batch.get("nft_rules_text_after") != baseline_text
            or batch.get("nft_rules_text_unchanged") is not True
            or batch.get("nft_rule_keys") != baseline_rule_keys
        ):
            fail(f"T06 {label} restricted nftables routes changed or differ from the baseline")
        counters_before = _as_dict(batch.get("nft_rule_counters_before"))
        counters_after = _as_dict(batch.get("nft_rule_counters_after"))
        if set(counters_before) != set(baseline_rule_keys) or set(counters_after) != set(baseline_rule_keys):
            fail(f"T06 {label} nft rule counters do not match the restricted route keys")
        deltas = _as_dict(batch.get("nft_rule_counter_delta"))
        for key in ("buyer_allow_merchant_tls", "buyer_drop_all"):
            entry = _as_dict(deltas.get(key))
            if not isinstance(entry.get("packets_delta"), int) or isinstance(
                entry.get("packets_delta"), bool
            ) or entry["packets_delta"] < 1:
                fail(f"T06 {label} nft {key} counter did not increment")
        if set(deltas) != set(baseline_rule_keys):
            fail(f"T06 {label} nft counter delta keys do not match the restricted routes")
        counter_delta = _as_dict(batch.get("counter_delta"))
        if (
            not isinstance(counter_delta.get("allow_packets_delta"), int)
            or isinstance(counter_delta.get("allow_packets_delta"), bool)
            or counter_delta["allow_packets_delta"] < 1
            or not isinstance(counter_delta.get("drop_packets_delta"), int)
            or isinstance(counter_delta.get("drop_packets_delta"), bool)
            or counter_delta["drop_packets_delta"] < 1
        ):
            fail(f"T06 {label} nft allow/drop counters did not increment")
        nginx = _as_dict(batch.get("nginx_config_counts"))
        before = _as_dict(nginx.get("before"))
        after = _as_dict(nginx.get("after"))
        for host in ("bank.taler.test", "exchange.taler.test", "merchant.taler.test"):
            b = before.get(host)
            a = after.get(host)
            if not isinstance(b, int) or isinstance(b, bool) or not isinstance(a, int) or isinstance(a, bool):
                fail(f"T06 {label} nginx config counts are incomplete for {host}")
        if (
            after["exchange.taler.test"] != before["exchange.taler.test"]
            or after["bank.taler.test"] != before["bank.taler.test"]
            or after["merchant.taler.test"] <= before["merchant.taler.test"]
        ):
            fail(f"T06 {label} probes did not show merchant reachability with exchange/bank silence")

    ng = _as_dict(components.get("network_hint_gating"))
    if (
        ng.get("not_android_evidence") is not True
        or ng.get("evidence_scope") != T06_EVIDENCE_SCOPE
        or ng.get("android_stack_used") is not False
    ):
        fail("network_hint_gating component does not carry the explicit not-Android evidence scope")

    prefund = _as_dict(ng.get("prefund"))
    require_balance("prefund before restriction", prefund.get("balance"), "TESTKUDOS:4")
    if (
        prefund.get("expected_balance") != "TESTKUDOS:4"
        or prefund.get("withdrawal_exit_code") != 0
        or prefund.get("withdrawal_tx_count") != 1
        or prefund.get("ok") is not True
    ):
        fail("T06 prefund evidence does not show TESTKUDOS:4 with one completed withdrawal")

    routes = _as_dict(ng.get("restricted_routes"))
    baseline_text = routes.get("nft_rules_text")
    baseline_rule_keys = routes.get("nft_rule_keys")
    if (
        routes.get("buyer_uid") != T02_BUYER_UID
        or routes.get("seller_uid") != T02_SELLER_UID
        or routes.get("nft_table_present") is not True
        or not isinstance(baseline_text, str)
        or not baseline_text.strip()
        or baseline_rule_keys
        != ["buyer_allow_merchant_tls", "buyer_drop_all"]
    ):
        fail("T06 restricted route baseline is missing the buyer UID-scoped merchant-only nftables rules")
    for fragment in (
        f"skuid {T02_BUYER_UID}",
        f"ip daddr {T02_BUYER_ALLOWED_IP}",
        "tcp dport 8443",
        "accept",
        "drop",
    ):
        if fragment not in baseline_text:
            fail(f"T06 restricted nft rules are missing {fragment!r}")
    if f"skuid {T02_SELLER_UID}" in baseline_text:
        fail("T06 restricted nft rules unexpectedly restrict the seller UID")
    restricted_phase_flags = _as_dict(routes.get("restriction_phase_flags_required"))
    for flag in REAL_REQUIRED_RESTRICTION_FLAGS:
        if restricted_phase_flags.get(flag) is not True:
            fail(f"T06 restricted route phase flag {flag} is not true")
    if routes.get("restriction_ok") is not True:
        fail("T06 restriction phase is not ok")
    if (
        routes.get("false_hint_route_text_matches") is not True
        or routes.get("true_hint_route_text_matches") is not True
        or routes.get("identical_routes_both_hint_states") is not True
    ):
        fail("T06 false/true hint trials did not keep identical restricted nftables routes")

    false_trial = _as_dict(ng.get("false_hint_trial"))
    if false_trial.get("hint") is not False:
        fail("T06 false_hint_trial hint is not boolean false")
    if (
        false_trial.get("claim_initiated") is not False
        or false_trial.get("payment_initiated") is not False
        or false_trial.get("ok") is not True
    ):
        fail("T06 false_hint_trial does not report no claim/payment initiated and ok")
    require_hint_api(
        "false_hint_trial",
        false_trial.get("hint_api_call"),
        False,
    )
    require_probe_batch(
        "false_hint",
        false_trial.get("restricted_probes"),
        baseline_text,
        baseline_rule_keys,
    )
    require_order_created("false_hint order A", false_trial.get("order_created"))
    prepare_a = _as_dict(false_trial.get("prepare"))
    if (
        prepare_a.get("cli_exit_code") != 0
        or prepare_a.get("transaction_present") is not True
        or not isinstance(prepare_a.get("prepare_seconds"), (int, float))
        or isinstance(prepare_a.get("prepare_seconds"), bool)
        or prepare_a.get("prepare_seconds") < 0
    ):
        fail("T06 false-hint preparePay did not create a payment transaction")

    false_obs = _as_dict(false_trial.get("observation"))
    max_wait = false_obs.get("max_wait_seconds")
    observed = false_obs.get("observation_seconds")
    if (
        false_obs.get("bounded") is not True
        or max_wait != T06_FALSE_HINT_OBSERVATION_SECONDS
        or false_obs.get("deadline_hit") is not False
        or not isinstance(observed, (int, float))
        or isinstance(observed, bool)
        or observed < T06_FALSE_HINT_OBSERVATION_SECONDS
        or observed > T06_FALSE_HINT_OBSERVATION_SECONDS + 10.0
        or not isinstance(false_obs.get("sample_count"), int)
        or isinstance(false_obs.get("sample_count"), bool)
        or false_obs["sample_count"] < 2
    ):
        fail("T06 false-hint pending observation is not the bounded 8s no-claim/no-pay window")
    require_time_ordered_trace("false-hint observation", false_obs.get("state_trace"))
    false_state = _as_dict(false_obs.get("wallet_transaction_state"))
    if (
        false_state.get("type") != "payment"
        or false_state.get("major") != "pending"
        or false_state.get("minor") != "claim-proposal"
        or false_state.get("has_order_info") is not False
        or false_state.get("has_contract_terms") is not False
    ):
        fail("T06 false-hint wallet transaction is not pending/claim-proposal without order/contract data")
    false_task = _as_dict(false_obs.get("wallet_task"))
    if (
        false_task.get("task_present") is not True
        or false_task.get("matching_task_count") != 1
        or not isinstance(false_task.get("active_task_count"), int)
        or isinstance(false_task.get("active_task_count"), bool)
        or false_task.get("active_task_count") < 1
        or false_task.get("retry_counter") != 0
        or _as_dict(false_task.get("last_error")).get("present") is not False
    ):
        fail("T06 false-hint wallet task is not the pending claim-proposal task with retry 0 and no error")
    false_db = _as_dict(false_obs.get("wallet_db"))
    false_db_error = _as_dict(false_db.get("retry_last_error"))
    if (
        false_db.get("purchase_row_count") != 1
        or false_db.get("purchase_status") != 0x01000000
        or false_db.get("status_name") != "PendingDownloadingProposal"
        or false_db.get("status_pending_downloading_proposal") is not True
        or false_db.get("status_pending_paying") is not False
        or false_db.get("status_done") is not False
        or false_db.get("merchant_pay_sig_present") is not False
        or false_db.get("timestamp_successful_pay_present") is not False
        or false_db.get("download_present") is not False
        or false_db.get("retry_row_present") is not True
        or false_db.get("retry_counter") != 0
        or false_db_error.get("present") is not False
        or false_db.get("abort_reason_present") is not False
        or false_db.get("fail_reason_present") is not False
    ):
        fail("T06 false-hint wallet DB does not prove PendingDownloadingProposal without download, signature or timestamp")
    require_unpaid_order("false-hint", false_obs.get("merchant_order"), "unpaid")
    require_orders_summary(
        "false-hint",
        false_obs.get("merchant_orders_summary"),
        order_count=1,
        statuses={"unpaid": 1},
        paid=0,
        claimed=0,
        flags={"false": 1},
    )
    require_balance(
        "false-hint before", false_obs.get("wallet_balance_before"), "TESTKUDOS:4"
    )
    require_balance(
        "false-hint after", false_obs.get("wallet_balance_after"), "TESTKUDOS:4"
    )
    if false_obs.get("claim_requests_delta") != 0:
        fail("T06 false-hint claim request delta is not zero")
    if any(
        value != 0
        for value in _as_dict(false_obs.get("claim_statuses_delta")).values()
    ):
        fail("T06 false-hint claim status delta is not zero")
    require_pay_delta(
        "false-hint",
        false_obs.get("pay_log_delta"),
        requests=0,
        status_200=0,
        status_504=0,
    )
    if (
        false_obs.get("claim_initiated") is not False
        or false_obs.get("payment_initiated") is not False
        or false_obs.get("ok") is not True
    ):
        fail("T06 false-hint observation does not prove no claim or payment was initiated")

    restore = _as_dict(ng.get("same_pending_restore"))
    if (
        restore.get("hint") is not True
        or restore.get("same_transaction_used") is not True
        or restore.get("same_order_used") is not True
        or restore.get("claim_initiated") is not True
        or restore.get("payment_initiated_before_confirm") is not False
        or restore.get("ok") is not True
    ):
        fail("T06 same_pending_restore does not prove restoration on the same pending order/transaction without auto-pay")
    require_hint_api("same_pending_restore", restore.get("hint_api_call"), True)
    restore_wait = _as_dict(restore.get("wait_for_claim"))
    restore_observed = restore_wait.get("observation_seconds")
    if (
        restore_wait.get("bounded") is not True
        or restore_wait.get("max_wait_seconds") != T06_RESTORE_CLAIM_MAX_WAIT_SECONDS
        or restore_wait.get("deadline_hit") is not False
        or restore_wait.get("completed_within_bound") is not True
        or not isinstance(restore_observed, (int, float))
        or isinstance(restore_observed, bool)
        or restore_observed < 0
        or restore_observed > T06_RESTORE_CLAIM_MAX_WAIT_SECONDS + 5.0
    ):
        fail("T06 restored hint claim wait is not bounded and completed within 30s")
    require_time_ordered_trace("restored hint claim wait", restore_wait.get("state_trace"))
    require_dialog_proposed_state(
        "restored hint claim", restore_wait.get("wallet_transaction_state")
    )
    require_unpaid_order(
        "restored hint claim", restore_wait.get("merchant_order"), "claimed"
    )
    if restore.get("claim_requests_delta") != 1:
        fail("T06 restored hint claim request delta is not exactly one")
    restore_claim_delta = _as_dict(restore.get("claim_statuses_delta"))
    if restore_claim_delta != {"200": 1}:
        fail("T06 restored hint claim log status delta is not one HTTP 200")
    require_claim_stats(
        "restored hint claim",
        restore.get("claim_stats_before"),
        requests=0,
        statuses={},
    )
    require_claim_stats(
        "restored hint claim",
        restore.get("claim_stats_after"),
        requests=1,
        statuses={"200": 1},
    )
    restore_no_autopay = _as_dict(restore.get("no_auto_pay"))
    if (
        restore_no_autopay.get("bounded") is not True
        or restore_no_autopay.get("wait_seconds") != T06_NO_AUTOPAY_OBSERVATION_SECONDS
        or not isinstance(restore_no_autopay.get("observation_seconds"), (int, float))
        or isinstance(restore_no_autopay.get("observation_seconds"), bool)
        or restore_no_autopay["observation_seconds"]
        < T06_NO_AUTOPAY_OBSERVATION_SECONDS
        or restore_no_autopay["observation_seconds"]
        > T06_NO_AUTOPAY_OBSERVATION_SECONDS + 10.0
        or restore_no_autopay.get("deadline_hit") is not False
        or not isinstance(restore_no_autopay.get("sample_count"), int)
        or isinstance(restore_no_autopay.get("sample_count"), bool)
        or restore_no_autopay["sample_count"] < 2
        or restore_no_autopay.get("payment_initiated") is not False
        or restore_no_autopay.get("ok") is not True
    ):
        fail("T06 restored hint proposal no-auto-pay observation is not the bounded 2s window")
    require_time_ordered_trace(
        "restored hint no-auto-pay", restore_no_autopay.get("state_trace")
    )
    require_dialog_proposed_state(
        "restored hint no-auto-pay",
        restore_no_autopay.get("wallet_transaction_state"),
    )
    if _as_dict(_as_dict(restore_no_autopay.get("wallet_task")).get("last_error")).get(
        "present"
    ) is not False:
        fail("T06 restored hint proposal wallet task reports an error")
    require_dialog_db("restored hint no-auto-pay", restore_no_autopay.get("wallet_db"))
    require_unpaid_order(
        "restored hint no-auto-pay",
        restore_no_autopay.get("merchant_order"),
        "claimed",
    )
    require_orders_summary(
        "restored hint no-auto-pay",
        restore_no_autopay.get("merchant_orders_summary"),
        order_count=1,
        statuses={"claimed": 1},
        paid=0,
        claimed=1,
        flags={"false": 1},
    )
    require_balance(
        "restored hint no-auto-pay",
        restore_no_autopay.get("wallet_balance"),
        "TESTKUDOS:4",
    )
    if restore_no_autopay.get("claim_requests_delta") != 0:
        fail("T06 restored hint no-auto-pay observed an extra claim request")
    if any(
        value != 0
        for value in _as_dict(restore_no_autopay.get("claim_statuses_delta")).values()
    ):
        fail("T06 restored hint no-auto-pay observed a claim status change")
    require_pay_delta(
        "restored hint no-auto-pay",
        restore_no_autopay.get("pay_log_delta"),
        requests=0,
        status_200=0,
        status_504=0,
    )

    require_probe_batch(
        "true_hint",
        ng.get("true_hint_probes"),
        baseline_text,
        baseline_rule_keys,
    )

    def require_confirm_done(label: str, confirm_obj: object) -> None:
        confirm = _as_dict(confirm_obj)
        seconds = confirm.get("seconds")
        if (
            confirm.get("bounded") is not True
            or confirm.get("max_wait_seconds") != T06_CONFIRM_PAY_MAX_WAIT_SECONDS
            or confirm.get("deadline_hit") is not False
            or confirm.get("termination") != {}
            or confirm.get("cli_exit_code") != 0
            or confirm.get("cli_exit_observed") is not True
            or confirm.get("response_present") is not True
            or confirm.get("response_type") != "response"
            or confirm.get("result_type") != "done"
            or confirm.get("last_error_code") is not None
            or confirm.get("last_error_http") is not None
            or confirm.get("merchant_error_code") is not None
            or confirm.get("has_request_url") is not False
            or not isinstance(seconds, (int, float))
            or isinstance(seconds, bool)
            or seconds < 0
            or seconds > T06_CONFIRM_PAY_MAX_WAIT_SECONDS + 5.0
        ):
            fail(f"T06 {label} confirmPay did not return a bounded successful done response")
        require_time_ordered_trace(f"{label} confirmPay", confirm.get("state_trace"))

    def require_completion(label: str, completion_obj: object) -> None:
        completion = _as_dict(completion_obj)
        seconds = completion.get("observation_seconds")
        if (
            completion.get("bounded") is not True
            or completion.get("max_wait_seconds") != T05_RESTORE_MAX_WAIT_SECONDS
            or completion.get("deadline_hit") is not False
            or completion.get("completed_within_bound") is not True
            or not isinstance(seconds, (int, float))
            or isinstance(seconds, bool)
            or seconds < 0
            or seconds > T05_RESTORE_MAX_WAIT_SECONDS + 5.0
        ):
            fail(f"T06 {label} payment completion is not bounded and complete")
        require_time_ordered_trace(f"{label} completion", completion.get("state_trace"))
        final_state = _as_dict(completion.get("wallet_transaction_final"))
        if (
            final_state.get("type") != "payment"
            or final_state.get("major") != "done"
            or final_state.get("minor") is not None
            or final_state.get("has_order_info") is not True
        ):
            fail(f"T06 {label} final wallet transaction is not done/payment")
        require_paid_unwired_detail(label, completion.get("merchant_private_final"))

    def require_receipt(label: str, receipt_obj: object) -> None:
        receipt = _as_dict(receipt_obj)
        if receipt.get("receipt_verified") is not True:
            fail(f"T06 {label} wallet receipt is not verified")
        paid = _as_dict(receipt.get("merchant_private_paid"))
        if (
            paid.get("order_status") != "paid"
            or paid.get("deposit_total") != "TESTKUDOS:0"
            or paid.get("last_payment_present") is not True
            or paid.get("wired") is not False
            or paid.get("refunded") is not False
            or paid.get("order_detail_unauthorized_status") not in (401, 403)
            or paid.get("contract_terms_amount") != "TESTKUDOS:1"
            or paid.get("contract_terms_product_count") != 1
            or paid.get("contract_terms_products_match") is not True
            or paid.get("order_id_matches") is not True
        ):
            fail(f"T06 {label} merchant private paid receipt evidence is invalid")
        require_product(label, paid.get("product_evidence"))
        wallet_payment = _as_dict(receipt.get("wallet_payment"))
        if (
            wallet_payment.get("tx_type") != "payment"
            or wallet_payment.get("tx_state_major") != "done"
            or wallet_payment.get("tx_state_minor") is not None
            or wallet_payment.get("amount_raw") != "TESTKUDOS:1"
            or wallet_payment.get("merchant_base_url_matches") is not True
            or wallet_payment.get("order_id_match") is not True
            or wallet_payment.get("summary_match") is not True
            or wallet_payment.get("contract_terms_match") is not True
            or wallet_payment.get("contract_hash_present") is not True
            or wallet_payment.get("merchant_pay_attestation_stored") is not True
            or wallet_payment.get("purchase_status_done") is not True
            or wallet_payment.get("timestamp_successful_pay_present") is not True
            or wallet_payment.get("download_hash_matches_transaction") is not True
            or wallet_payment.get("contract_terms_row_matches_merchant") is not True
            or wallet_payment.get("stored_merchant_base_url_matches") is not True
            or wallet_payment.get("completed_payment_tx_count") != 1
        ):
            fail(f"T06 {label} wallet payment receipt evidence is invalid")

    def require_capture_payment(
        label: str,
        payment_obj: object,
        *,
        expected_balance: str,
        expected_pay_200: int,
        expected_claim_requests: int,
    ) -> None:
        payment = _as_dict(payment_obj)
        if (
            payment.get("ok") is not True
            or payment.get("claim_initiated") is not False
            or payment.get("payment_initiated") is not True
        ):
            fail(f"T06 {label} payment capture does not report explicit payment with no new claim")
        require_confirm_done(label, payment.get("confirm_pay"))
        require_completion(label, payment.get("completion"))
        require_receipt(label, payment.get("payment_evidence"))
        state = _as_dict(payment.get("wallet_transaction_state"))
        if (
            state.get("type") != "payment"
            or state.get("major") != "done"
            or state.get("minor") is not None
            or state.get("has_order_info") is not True
        ):
            fail(f"T06 {label} wallet transaction state is not done/payment")
        require_done_db(label, payment.get("wallet_db"))
        if _as_dict(payment.get("wallet_db")).get("purchase_row_count") != 1:
            fail(f"T06 {label} wallet DB purchase row count is not one")
        require_paid_unwired_detail(label, payment.get("merchant_order"))
        require_balance(label, payment.get("wallet_balance"), expected_balance)
        if payment.get("claim_requests_delta") != 0:
            fail(f"T06 {label} payment unexpectedly issued a claim request")
        if any(
            value != 0
            for value in _as_dict(payment.get("claim_statuses_delta")).values()
        ):
            fail(f"T06 {label} payment unexpectedly changed claim status counts")
        require_claim_stats(
            f"{label} payment claim stats",
            payment.get("claim_stats_after"),
            requests=expected_claim_requests,
            statuses={"200": expected_claim_requests},
        )
        require_pay_delta(
            label,
            payment.get("pay_log_delta"),
            requests=1,
            status_200=1,
            status_504=0,
        )
        require_pay_log(
            f"{label} payment pay log",
            payment.get("pay_log_after"),
            requests=expected_pay_200,
            statuses={"200": expected_pay_200},
        )

    require_capture_payment(
        "order A",
        ng.get("order_a_payment"),
        expected_balance="TESTKUDOS:3",
        expected_pay_200=1,
        expected_claim_requests=1,
    )

    control = _as_dict(ng.get("true_hint_control"))
    if control.get("ok") is not True:
        fail("T06 true_hint_control is not ok")
    require_order_created("true-hint control order B", control.get("order_created"))
    prepare_b = _as_dict(control.get("prepare"))
    if (
        prepare_b.get("cli_exit_code") != 0
        or prepare_b.get("transaction_present") is not True
        or not isinstance(prepare_b.get("prepare_seconds"), (int, float))
        or isinstance(prepare_b.get("prepare_seconds"), bool)
        or prepare_b.get("prepare_seconds") < 0
    ):
        fail("T06 true-hint control preparePay did not create a payment transaction")
    control_wait = _as_dict(control.get("wait_for_claim"))
    control_observed = control_wait.get("observation_seconds")
    if (
        control_wait.get("bounded") is not True
        or control_wait.get("max_wait_seconds") != T06_TRUE_CLAIM_MAX_WAIT_SECONDS
        or control_wait.get("deadline_hit") is not False
        or control_wait.get("completed_within_bound") is not True
        or not isinstance(control_observed, (int, float))
        or isinstance(control_observed, bool)
        or control_observed < 0
        or control_observed > T06_TRUE_CLAIM_MAX_WAIT_SECONDS + 5.0
    ):
        fail("T06 true-hint control claim wait is not bounded and completed within 30s")
    require_time_ordered_trace("true-hint control claim wait", control_wait.get("state_trace"))
    require_dialog_proposed_state(
        "true-hint control claim", control_wait.get("wallet_transaction_state")
    )
    require_unpaid_order(
        "true-hint control claim", control_wait.get("merchant_order"), "claimed"
    )
    if control.get("claim_requests_delta") != 1:
        fail("T06 true-hint control claim request delta is not exactly one")
    if _as_dict(control.get("claim_statuses_delta")) != {"200": 1}:
        fail("T06 true-hint control claim status delta is not one HTTP 200")
    require_claim_stats(
        "true-hint control claim after",
        control.get("claim_stats_after"),
        requests=2,
        statuses={"200": 2},
    )
    control_no_autopay = _as_dict(control.get("no_auto_pay"))
    if (
        control_no_autopay.get("bounded") is not True
        or control_no_autopay.get("wait_seconds") != T06_NO_AUTOPAY_OBSERVATION_SECONDS
        or not isinstance(control_no_autopay.get("observation_seconds"), (int, float))
        or isinstance(control_no_autopay.get("observation_seconds"), bool)
        or control_no_autopay["observation_seconds"]
        < T06_NO_AUTOPAY_OBSERVATION_SECONDS
        or control_no_autopay["observation_seconds"]
        > T06_NO_AUTOPAY_OBSERVATION_SECONDS + 10.0
        or control_no_autopay.get("deadline_hit") is not False
        or not isinstance(control_no_autopay.get("sample_count"), int)
        or isinstance(control_no_autopay.get("sample_count"), bool)
        or control_no_autopay["sample_count"] < 2
        or control_no_autopay.get("payment_initiated") is not False
        or control_no_autopay.get("ok") is not True
    ):
        fail("T06 true-hint control no-auto-pay observation is not the bounded 2s window")
    require_time_ordered_trace(
        "true-hint control no-auto-pay", control_no_autopay.get("state_trace")
    )
    require_dialog_proposed_state(
        "true-hint control no-auto-pay",
        control_no_autopay.get("wallet_transaction_state"),
    )
    if _as_dict(_as_dict(control_no_autopay.get("wallet_task")).get("last_error")).get(
        "present"
    ) is not False:
        fail("T06 true-hint control proposal wallet task reports an error")
    require_dialog_db("true-hint control no-auto-pay", control_no_autopay.get("wallet_db"))
    require_unpaid_order(
        "true-hint control no-auto-pay",
        control_no_autopay.get("merchant_order"),
        "claimed",
    )
    require_orders_summary(
        "true-hint control no-auto-pay",
        control_no_autopay.get("merchant_orders_summary"),
        order_count=2,
        statuses={"claimed": 1, "paid": 1},
        paid=1,
        claimed=1,
        flags={"true": 1, "false": 1},
    )
    require_balance(
        "true-hint control no-auto-pay",
        control_no_autopay.get("wallet_balance"),
        "TESTKUDOS:3",
    )
    if control_no_autopay.get("claim_requests_delta") != 0:
        fail("T06 true-hint control no-auto-pay observed an extra claim request")
    if any(
        value != 0
        for value in _as_dict(control_no_autopay.get("claim_statuses_delta")).values()
    ):
        fail("T06 true-hint control no-auto-pay observed a claim status change")
    require_pay_delta(
        "true-hint control no-auto-pay",
        control_no_autopay.get("pay_log_delta"),
        requests=0,
        status_200=0,
        status_504=0,
    )
    require_capture_payment(
        "true-hint control order B",
        control.get("payment"),
        expected_balance="TESTKUDOS:2",
        expected_pay_200=2,
        expected_claim_requests=2,
    )

    pre = _as_dict(ng.get("pre_settlement"))
    if pre.get("ok") is not True:
        fail("T06 pre_settlement is not ok")
    require_orders_summary(
        "pre-settlement",
        pre.get("merchant_orders_summary"),
        order_count=2,
        statuses={"paid": 2},
        paid=2,
        claimed=0,
        flags={"true": 2},
    )
    pre_details = _as_dict(pre.get("order_details"))
    for key in ("a", "b"):
        require_paid_unwired_detail(f"pre-settlement order {key}", pre_details.get(key))
    require_balance("pre-settlement", pre.get("wallet_balance"), "TESTKUDOS:2")
    require_done_tx_summary("pre-settlement", pre.get("wallet_transactions"))
    require_done_db_block("pre-settlement", pre.get("wallet_db"))
    pre_tasks = _as_dict(pre.get("wallet_payment_tasks"))
    for key in ("a", "b"):
        require_clear_task(f"pre-settlement order {key}", pre_tasks.get(key))
    require_pay_log("pre-settlement", pre.get("pay_log"), requests=2, statuses={"200": 2})
    require_claim_stats(
        "pre-settlement", pre.get("claim_stats"), requests=2, statuses={"200": 2}
    )
    if pre.get("transfer_count") != 0:
        fail("T06 pre_settlement shows a merchant transfer before settlement")
    pre_bank = _as_dict(pre.get("bank_credit_history"))
    if pre_bank.get("exchange_credit_count") != 0:
        fail("T06 pre_settlement shows an exchange bank credit before settlement")

    settlement = _as_dict(ng.get("settlement"))
    if settlement.get("ok") is not True:
        fail("T06 settlement is not ok")
    tt = settlement.get("timetravel_seconds")
    if not isinstance(tt, int) or isinstance(tt, bool) or tt < 60:
        fail("T06 settlement time travel is missing or below 60s")
    if _as_dict(settlement.get("step_exit_codes")) != {
        "aggregator": 0,
        "transfer": 0,
        "wirewatch": 0,
        "depositcheck": 0,
        "reconciliation": 0,
    }:
        fail("T06 settlement steps are incomplete or nonzero")
    settled_details = _as_dict(settlement.get("merchant_order_details"))
    for key in ("a", "b"):
        require_settled_detail(f"settlement order {key}", settled_details.get(key))
    require_orders_summary(
        "settlement",
        settlement.get("merchant_orders_summary"),
        order_count=2,
        statuses={"paid": 2},
        paid=2,
        claimed=0,
        flags={"true": 2},
    )
    if settlement.get("transfer_count") != 1:
        fail("T06 settlement does not show exactly one merchant transfer")
    transfers = settlement.get("transfers_summary")
    if not isinstance(transfers, list) or len(transfers) != 1:
        fail("T06 settlement transfer summary is not exactly one transfer")
    transfer = _as_dict(transfers[0])
    if (
        transfer.get("credit_amount") != "TESTKUDOS:2"
        or transfer.get("confirmed") is not True
        or transfer.get("transfer_serial_id_present") is not True
        or transfer.get("execution_time_present") is not True
    ):
        fail("T06 settlement transfer is not one confirmed TESTKUDOS:2 transfer with serial and execution time")
    bank = _as_dict(settlement.get("bank_credit_history"))
    if (
        settlement.get("bank_exchange_credit_count_before") != 0
        or settlement.get("bank_exchange_credit_count_after") != 1
        or bank.get("exchange_credit_count") != 1
        or bank.get("exchange_credit_amounts") != ["TESTKUDOS:2"]
        or bank.get("subject_matches_exchange") is not True
        or bank.get("credit_account_matches_merchant") is not True
        or bank.get("credit_account_present") is not True
        or bank.get("incoming_count") != 2
        or bank.get("other_credit_count") != 1
        or bank.get("other_credit_amounts") != ["TESTKUDOS:100"]
    ):
        fail("T06 settlement bank credit is not exactly one exchange credit of TESTKUDOS:2")
    require_balance("settlement", settlement.get("wallet_balance"), "TESTKUDOS:2")
    require_done_tx_summary("settlement", settlement.get("wallet_transactions"))
    settlement_tasks = _as_dict(settlement.get("wallet_tasks"))
    for key in ("a", "b"):
        require_clear_task(f"settlement order {key}", settlement_tasks.get(key))
    require_done_db_block("settlement", settlement.get("wallet_db"))
    require_pay_log(
        "settlement", settlement.get("pay_log_after"), requests=2, statuses={"200": 2}
    )
    require_claim_stats(
        "settlement", settlement.get("claim_stats_after"), requests=2, statuses={"200": 2}
    )
    pre_pay = _as_dict(pre.get("pay_log"))
    settled_pay = _as_dict(settlement.get("pay_log_after"))
    for key in (
        "pay_requests",
        "pay_statuses",
        "pay_phase12_count",
        "pay_phase14_count",
        "pay_suspended_phase11_count",
    ):
        if settled_pay.get(key) != pre_pay.get(key):
            fail("T06 settlement unexpectedly changed merchant /pay log beyond the two early payments")

    refresh = _as_dict(ng.get("refresh_observation"))
    if refresh.get("ok") is not True:
        fail("T06 refresh observation is not ok")
    ref_seconds = refresh.get("observation_seconds")
    if (
        not isinstance(ref_seconds, (int, float))
        or isinstance(ref_seconds, bool)
        or ref_seconds < 0
    ):
        fail("T06 refresh observation seconds are missing")
    tx_types = refresh.get("wallet_transaction_types")
    if not isinstance(tx_types, list) or not tx_types:
        fail("T06 refresh observation transaction list is missing")
    for entry in tx_types:
        if not isinstance(entry, dict) or entry.get("type") not in {
            "withdrawal",
            "payment",
            "refresh",
        }:
            fail("T06 refresh observation contains an unknown transaction type")
    refresh_entries = [entry for entry in tx_types if entry.get("type") == "refresh"]
    refresh_done = sum(1 for entry in refresh_entries if entry.get("major") == "done")
    refresh_pending = sum(
        1 for entry in refresh_entries if entry.get("major") in {"pending", "suspended"}
    )
    if (
        refresh.get("refresh_transactions") != refresh_entries
        or refresh.get("refresh_transaction_count") != len(refresh_entries)
        or len(refresh_entries) != 2
        or refresh.get("refresh_transaction_count") != 2
        or refresh.get("refresh_attempted") is not True
        or refresh.get("refresh_done_count") != refresh_done
        or refresh.get("refresh_pending_count") != refresh_pending
        or refresh_done != 0
        or refresh_pending != 2
        or refresh.get("pending_refresh_present") is not True
        or refresh.get("checked_separately_from_payment") is not True
        or refresh.get("conflated_with_payment") is not False
        or refresh.get("deferred_refresh_scope") != "T18-T20"
    ):
        fail("T06 refresh observation is inconsistent or conflates refresh with payment")
    if sum(
        1
        for entry in tx_types
        if entry.get("type") == "withdrawal" and entry.get("major") == "done"
    ) != 1 or sum(
        1
        for entry in tx_types
        if entry.get("type") == "payment" and entry.get("major") == "done"
    ) != 2 or len(tx_types) != 5:
        fail("T06 refresh observation transactions are not one withdrawal, two done payments and two separate refreshes")
    require_balance("refresh observation", refresh.get("balance"), "TESTKUDOS:2")

    final = _as_dict(ng.get("final_state"))
    if final.get("ok") is not True:
        fail("T06 final_state is not ok")
    if final.get("merchant_private_exact_order_set_matches") is not True:
        fail("T06 final state merchant order set does not match the two capture orders")
    if _as_dict(final.get("wallet_transaction_order_matches")) != {
        "a": True,
        "b": True,
    }:
        fail("T06 final state wallet transactions do not match the two capture orders")
    require_orders_summary(
        "final",
        final.get("merchant_orders_summary"),
        order_count=2,
        statuses={"paid": 2},
        paid=2,
        claimed=0,
        flags={"true": 2},
    )
    final_details = _as_dict(final.get("order_details"))
    for key in ("a", "b"):
        require_settled_detail(f"final order {key}", final_details.get(key))
    require_balance("final", final.get("wallet_balance"), "TESTKUDOS:2")
    require_done_tx_summary("final", final.get("wallet_transactions"))
    require_done_db_block("final", final.get("wallet_db"))
    final_tasks = _as_dict(final.get("wallet_payment_tasks"))
    for key in ("a", "b"):
        require_clear_task(f"final order {key}", final_tasks.get(key))
    require_pay_log("final", final.get("pay_log"), requests=2, statuses={"200": 2})
    require_claim_stats(
        "final", final.get("claim_stats"), requests=2, statuses={"200": 2}
    )
    if final.get("transfer_count") != 1:
        fail("T06 final state does not show exactly one merchant transfer")
    final_bank = _as_dict(final.get("bank_credit_history"))
    if (
        final_bank.get("exchange_credit_count") != 1
        or final_bank.get("exchange_credit_amounts") != ["TESTKUDOS:2"]
        or final_bank.get("subject_matches_exchange") is not True
        or final_bank.get("credit_account_matches_merchant") is not True
    ):
        fail("T06 final bank credit is not exactly one exchange credit of TESTKUDOS:2")

    comparison = _as_dict(ng.get("comparison"))
    if (
        comparison.get("parent_case") != "T05"
        or not isinstance(comparison.get("parent_behavior"), str)
        or not comparison.get("parent_behavior")
        or not isinstance(comparison.get("single_variable"), str)
        or not comparison.get("single_variable")
        or not isinstance(comparison.get("within_run_control"), str)
        or not comparison.get("within_run_control")
        or comparison.get("variable_false") is not False
        or comparison.get("variable_true") is not True
        or comparison.get("identical_restricted_routes") is not True
        or comparison.get("false_hint_claim_initiated") is not False
        or comparison.get("false_hint_payment_initiated") is not False
        or comparison.get("restore_true_same_transaction_claimed") is not True
        or comparison.get("restore_true_no_auto_pay_until_explicit_confirm") is not True
        or comparison.get("true_hint_control_auto_claimed") is not True
        or comparison.get("true_hint_control_no_auto_pay_until_explicit_confirm") is not True
        or comparison.get("true_hint_control_claimed_and_paid") is not True
        or comparison.get("causal_gating_demonstrated") is not True
        or comparison.get("not_android_evidence") is not True
        or comparison.get("android_stack_used") is not False
    ):
        fail("T06 comparison does not document the T05 control, identical routes, causal hint gating and not-Android scope")

    timeline = ng.get("timeline")
    if not isinstance(timeline, list) or not timeline:
        fail("T06 attempt timeline is missing")
    event_names: list[str] = []
    last_elapsed = -1.0
    for entry in timeline:
        if not isinstance(entry, dict):
            fail("T06 attempt timeline entry is not an object")
        elapsed = entry.get("elapsed_seconds")
        if (
            not isinstance(elapsed, (int, float))
            or isinstance(elapsed, bool)
            or elapsed < last_elapsed
        ):
            fail("T06 attempt timeline is not time-ordered")
        last_elapsed = float(elapsed)
        event = entry.get("event")
        if not isinstance(event, str) or not event:
            fail("T06 attempt timeline entry has no event name")
        if not isinstance(entry.get("phase"), str) or not entry.get("phase"):
            fail("T06 attempt timeline entry has no phase")
        event_names.append(event)
    required_events = (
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
    for event_name in required_events:
        if event_name not in event_names:
            fail(f"T06 attempt timeline is missing event {event_name}")
    positions = [event_names.index(name) for name in required_events]
    if positions != sorted(positions):
        fail("T06 attempt timeline events are out of order")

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
