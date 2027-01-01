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
REAL_VERIFICATION_SCHEMA_VERSION = 3
REAL_RUN_RECORD_SCHEMA_VERSION = 3
REAL_CASE_ID = "T02"
REAL_PARENT_CONTROL = "T01"
T02_BUYER_UID = 2001
T02_SELLER_UID = 2002
T02_HOST_IPS = {
    "bank.taler.test": "127.0.0.11",
    "exchange.taler.test": "127.0.0.12",
    "merchant.taler.test": "127.0.0.13",
}
T02_BUYER_ALLOWED_IP = T02_HOST_IPS["merchant.taler.test"]
CONTAINER_ALLOWED_CAP_ADD = ("CAP_NET_ADMIN",)
REAL_REQUIRED_COMPONENTS = (
    "wallet",
    "merchant",
    "exchange",
    "funding",
    "purchase",
    "restriction",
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
    "restriction_persisted_after_checkout_and_settlement",
    "buyer_post_purchase_exchange_denied",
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
    r"(token|secret|password|passwd|seed|mnemonic|private|authorization|"
    r"cookie|receipt|signature|payment[_-]?uri)",
    re.IGNORECASE,
)
SANITIZE_PATTERNS = (
    (re.compile(r"cashu[AB][A-Za-z0-9_\-=]+"), "[REDACTED_CASHU_TOKEN]"),
    (re.compile(r"taler://[^\s\"'<>]+"), "taler://[REDACTED]"),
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
    """Validate the real-lab evidence report written inside the container."""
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
            f"{REAL_VERIFICATION_SCHEMA_VERSION} (schemas 1/2 are not a T02 "
            "restricted-purchase verification)"
        )
    if report.get("case") != REAL_CASE_ID:
        fail("case must be T02")
    if report.get("comparison_control") != REAL_PARENT_CONTROL:
        fail("comparison_control must be T01")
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

    versions = _as_dict(report.get("versions"))
    for package in REAL_REQUIRED_VERSIONS:
        value = versions.get(package)
        if not isinstance(value, str) or not value.strip():
            fail(f"missing version evidence for {package}")

    components = _as_dict(report.get("components"))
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
    require_flags("purchase", REAL_REQUIRED_PURCHASE_FLAGS)
    require_flags("restriction", REAL_REQUIRED_RESTRICTION_FLAGS)
    require_flags("cleanup", REAL_REQUIRED_CLEANUP_FLAGS)

    funding = _as_dict(components.get("funding"))
    if funding.get("currency") != "TESTKUDOS":
        fail("funding evidence does not prove TESTKUDOS-only test currency")

    purchase = _as_dict(components.get("purchase"))
    if purchase.get("currency") != "TESTKUDOS":
        fail("purchase evidence does not prove TESTKUDOS-only test currency")
    if purchase.get("entitlement_bytes") != 100_000_000:
        fail("purchase evidence does not prove a 100,000,000-byte entitlement")
    if purchase.get("order_amount") != "TESTKUDOS:1":
        fail("purchase evidence does not prove the expected TESTKUDOS:1 order amount")
    product = _as_dict(purchase.get("product"))
    if product.get("quantity") != 100 or product.get("unit") != "MB":
        fail("purchase product must be 100 MB")
    if product.get("price") != "TESTKUDOS:1":
        fail("purchase product price must be TESTKUDOS:1")
    if "100000000" not in str(product.get("description") or ""):
        fail("purchase product description must name 100000000 bytes")
    paid = _as_dict(purchase.get("merchant_paid_order"))
    if paid.get("order_status") != "paid":
        fail("purchase merchant paid status is not paid")
    if paid.get("deposit_total") != "TESTKUDOS:1":
        fail("purchase merchant deposit_total is not TESTKUDOS:1")
    if paid.get("wired") is not True:
        fail("purchase merchant order is not wired")
    wallet_payment = _as_dict(purchase.get("wallet_payment"))
    if wallet_payment.get("tx_state_major") != "done":
        fail("wallet purchase transaction is not done")
    if wallet_payment.get("merchant_pay_attestation_stored") is not True:
        fail("wallet purchase did not store the merchant payment attestation")
    if wallet_payment.get("contract_terms_match") is not True:
        fail("wallet purchase contract terms do not match the merchant order")
    if wallet_payment.get("order_id_match") is not True:
        fail("wallet purchase order_id does not match the merchant order")
    if wallet_payment.get("contract_hash_present") is not True:
        fail("wallet purchase contract terms hash is missing")
    balance = _as_dict(purchase.get("balance"))
    before = _as_dict(balance.get("before"))
    after = _as_dict(balance.get("after"))
    if (
        before.get("available") != "TESTKUDOS:3"
        or before.get("pending_incoming") != "TESTKUDOS:0"
        or before.get("pending_outgoing") != "TESTKUDOS:0"
    ):
        fail("purchase pre-balance evidence is not the expected prefunded balance")
    if after.get("available") != "TESTKUDOS:2":
        fail("purchase post-checkout available balance is not TESTKUDOS:2")
    for key in ("pending_incoming", "pending_outgoing"):
        value = after.get(key)
        if not isinstance(value, str) or not value.startswith("TESTKUDOS:"):
            fail(f"purchase post-checkout {key} evidence is missing")
    if purchase.get("restricted") is not True:
        fail("purchase evidence is not marked as a restricted purchase")
    restriction_context = _as_dict(purchase.get("restriction_context"))
    for key in (
        "buyer_identity_nonprivileged",
        "wallet_process_runs_as_buyer_uid",
        "buyer_exchange_ipv4_denied",
        "buyer_exchange_ipv6_denied",
        "buyer_merchant_tls_allowed",
        "buyer_local_resolution_only",
        "firewall_counters_show_buyer_drops",
        "exchange_denied_before_and_through_checkout",
    ):
        if restriction_context.get(key) is not True:
            fail(f"purchase restriction_context flag {key} is not true")
    refresh = _as_dict(purchase.get("refresh_observation"))
    if refresh.get("exchange_denied_during_checkout") is not True:
        fail("purchase refresh evidence does not show exchange denied during checkout")
    if refresh.get("exchange_unreachable_if_refresh_attempted") is not True:
        fail("purchase refresh evidence does not cover a blocked refresh attempt")
    if refresh.get("checkout_proven_independently_of_refresh") is not True:
        fail("purchase checkout is not proven independently of refresh")
    if refresh.get("denied_refresh_not_conflated_with_checkout_failure") is not True:
        fail("purchase does not separate denied refresh from checkout outcome")
    if not isinstance(refresh.get("refresh_transaction_count"), int):
        fail("purchase refresh transaction count is missing")
    for key in ("refresh_attempted", "refresh_or_change_pending"):
        if not isinstance(refresh.get(key), bool):
            fail(f"purchase refresh field {key} is missing")
    if _as_dict(refresh.get("balance_after_checkout")) != after:
        fail("purchase refresh balance observation does not match post-checkout balance")

    restriction = _as_dict(components.get("restriction"))
    if restriction.get("buyer_uid") != T02_BUYER_UID:
        fail("restriction buyer_uid is not the dedicated unprivileged buyer UID")
    if restriction.get("seller_uid") != T02_SELLER_UID:
        fail("restriction seller_uid is not the seller probe UID")
    wallet_identity = _as_dict(restriction.get("wallet_process_identity"))
    if (
        wallet_identity.get("real_uid") != T02_BUYER_UID
        or wallet_identity.get("effective_uid") != T02_BUYER_UID
        or wallet_identity.get("cap_eff") != "0000000000000000"
        or wallet_identity.get("no_new_privs") != 1
        or wallet_identity.get("wallet_db_owner_uid") != T02_BUYER_UID
        or wallet_identity.get("wallet_socket_owner_uid") != T02_BUYER_UID
    ):
        fail("wallet process is not proven to run as the restricted buyer UID")
    buyer_status = _as_dict(restriction.get("buyer_identity_status"))
    if (
        buyer_status.get("real_uid") != T02_BUYER_UID
        or buyer_status.get("effective_uid") != T02_BUYER_UID
        or buyer_status.get("real_gid") != T02_BUYER_UID
        or buyer_status.get("effective_gid") != T02_BUYER_UID
        or buyer_status.get("groups") != []
        or buyer_status.get("cap_eff") != "0000000000000000"
        or buyer_status.get("cap_prm") != "0000000000000000"
        or buyer_status.get("cap_inh") != "0000000000000000"
        or buyer_status.get("no_new_privs") != 1
    ):
        fail("buyer probe process identity is not the unprivileged buyer UID")
    if restriction.get("proxy_env_keys") != []:
        fail("buyer proxy environment was not scrubbed")
    if restriction.get("hosts_write_denied") is not True:
        fail("buyer could write /etc/hosts")
    if restriction.get("hosts_mapping") != T02_HOST_IPS:
        fail("local /etc/hosts mapping is not the expected loopback topology")
    if restriction.get("resolv_conf_nameservers") != []:
        fail("container resolver is not local-only")
    if restriction.get("buyer_getaddrinfo") != {
        host: [ip] for host, ip in T02_HOST_IPS.items()
    }:
        fail("buyer hostname resolution is not the expected local-only mapping")
    if restriction.get("pre_restriction_exchange_allowed") is not True:
        fail("pre-restriction exchange positive control did not pass")
    buyer_probes = restriction.get("buyer_probes")
    if not isinstance(buyer_probes, list):
        fail("buyer restriction probes are missing")
    buyer_probe_map = {
        str(item.get("name")): item for item in buyer_probes if isinstance(item, dict)
    }
    for name in REAL_REQUIRED_BUYER_DENIED_PROBES:
        probe = _as_dict(buyer_probe_map.get(name))
        if probe.get("expected") != "denied":
            fail(f"buyer forbidden probe {name} lacks denied expectation")
        if probe.get("exchange_config_reached") is True:
            fail(f"buyer forbidden probe {name} reached the exchange")
        if name == "proxy_via_merchant_exchange":
            if (
                probe.get("status") not in {"blocked", "failed", "refused"}
                or probe.get("http_status") == 200
                or probe.get("exchange_config_reached") is not False
            ):
                fail("buyer proxy bypass through merchant did not fail closed")
        elif (
            probe.get("status") != "blocked"
            or probe.get("result_class") not in {"timeout", "network_denied"}
        ):
            fail(f"buyer forbidden probe {name} was not blocked at the network layer")
    merchant_probe = _as_dict(buyer_probe_map.get("merchant_https_ipv4"))
    if (
        merchant_probe.get("expected") != "allowed"
        or merchant_probe.get("status") != "allowed"
        or merchant_probe.get("tls_verified") is not True
        or merchant_probe.get("tls_verified_without_insecure_flags") is not True
        or merchant_probe.get("http_status") != 200
        or merchant_probe.get("response_json_currency") != "TESTKUDOS"
        or merchant_probe.get("address") != T02_BUYER_ALLOWED_IP
        or T02_BUYER_ALLOWED_IP
        not in (merchant_probe.get("resolved_addresses") or [])
    ):
        fail("buyer merchant-only HTTPS positive probe did not pass with valid TLS")
    pre_probe = _as_dict(restriction.get("pre_restriction_probe"))
    if (
        pre_probe.get("status") != "allowed"
        or pre_probe.get("tls_verified") is not True
        or pre_probe.get("http_status") != 200
    ):
        fail("pre-restriction buyer exchange positive control is missing")
    seller_probes = restriction.get("seller_probes")
    if not isinstance(seller_probes, list):
        fail("seller restriction probes are missing")
    seller_probe_map = {
        str(item.get("name")): item for item in seller_probes if isinstance(item, dict)
    }
    for name in REAL_REQUIRED_SELLER_ALLOWED_PROBES:
        probe = _as_dict(seller_probe_map.get(name))
        if (
            probe.get("expected") != "allowed"
            or probe.get("status") != "allowed"
            or probe.get("tls_verified") is not True
            or probe.get("http_status") != 200
            or probe.get("response_json_currency") != "TESTKUDOS"
        ):
            fail(f"seller positive probe {name} did not prove exchange reachability")
    seller_status = _as_dict(restriction.get("seller_identity_status"))
    if (
        seller_status.get("real_uid") != T02_SELLER_UID
        or seller_status.get("effective_uid") != T02_SELLER_UID
        or seller_status.get("real_gid") != T02_SELLER_UID
        or seller_status.get("effective_gid") != T02_SELLER_UID
        or seller_status.get("groups") != []
        or seller_status.get("cap_eff") != "0000000000000000"
        or seller_status.get("cap_prm") != "0000000000000000"
        or seller_status.get("cap_inh") != "0000000000000000"
        or seller_status.get("no_new_privs") != 1
    ):
        fail("seller probe process identity is not the unprivileged seller UID")
    nft_rules = str(restriction.get("nft_rules") or "")
    for fragment in (
        f"skuid {T02_BUYER_UID}",
        f"ip daddr {T02_BUYER_ALLOWED_IP} tcp dport 8443",
        "accept",
        "drop",
    ):
        if fragment not in nft_rules:
            fail(f"nft restriction evidence is missing rule fragment {fragment!r}")
    counters = _as_dict(restriction.get("counters"))
    buyer_delta = _as_dict(counters.get("buyer_phase"))
    seller_delta = _as_dict(counters.get("seller_phase"))
    if (
        not isinstance(buyer_delta.get("drop_packets_delta"), int)
        or buyer_delta.get("drop_packets_delta", 0) < 1
        or buyer_delta.get("allow_packets_delta", 0) < 1
    ):
        fail("nft buyer-phase counters do not show buyer drops and merchant allow")
    if (
        seller_delta.get("drop_packets_delta") != 0
        or seller_delta.get("allow_packets_delta") != 0
    ):
        fail("seller probes changed the UID-scoped buyer counters")
    post_check = _as_dict(restriction.get("post_purchase_check"))
    post_probe = _as_dict(post_check.get("probe"))
    post_delta = _as_dict(post_check.get("counter_delta"))
    post_rules = str(post_check.get("nft_rules") or "")
    if (
        post_check.get("rules_persisted") is not True
        or f"skuid {T02_BUYER_UID}" not in post_rules
        or "drop" not in post_rules
        or post_probe.get("status") != "blocked"
        or not isinstance(post_delta.get("drop_packets_delta"), int)
        or post_delta.get("drop_packets_delta", 0) < 1
    ):
        fail("restriction persistence after checkout/settlement is not proven")
    settlement = _as_dict(purchase.get("settlement"))
    for key in (
        "aggregator_exit_code",
        "transfer_exit_code",
        "wirewatch_exit_code",
        "depositcheck_exit_code",
        "reconciliation_exit_code",
    ):
        if settlement.get(key) != 0:
            fail(f"purchase settlement step {key} did not succeed")
    if settlement.get("merchant_wire_transfers_count") != 1:
        fail("purchase merchant wire transfer count is not 1")
    incoming_count = settlement.get("bank_credit_incoming_count")
    if type(incoming_count) is not int or incoming_count < 1:
        fail("purchase bank credit incoming count is missing")
    if settlement.get("bank_credit_exchange_count") != 1:
        fail("purchase bank credit exchange count is not 1")
    if settlement.get("bank_credit_exchange_amount") != "TESTKUDOS:1":
        fail("purchase bank credit exchange amount is not TESTKUDOS:1")
    if settlement.get("bank_credit_subject_matches_exchange") is not True:
        fail("purchase bank credit does not identify the local exchange")
    if settlement.get("bank_credit_credit_account_matches_merchant") is not True:
        fail("purchase bank credit does not identify the registered merchant account")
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
            if SENSITIVE_KEY_RE.search(key_text):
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

    finished = _dt.datetime.now(_dt.timezone.utc)
    record: dict[str, object] = {
        "schema_version": REAL_RUN_RECORD_SCHEMA_VERSION,
        "campaign": "taler-isoc-2027-01-20",
        "run_id": run_id,
        "suite": request.suite,
        "evidence_class": evidence_class,
        "real_checkout": real_verified,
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
