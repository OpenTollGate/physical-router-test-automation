"""Pinned disposable GNU Taler lab stack for TollGate Test Lab P03.

Everything in this module runs inside the disposable ``--network none`` test
container created by :mod:`tollgate_test_lab.local_pytest`.  It provisions a
private lab CA and leaf certificates, nginx TLS on container loopback, a local
libeufin bank (funding), a real Taler exchange, a real Taler merchant and the
real pinned wallet CLI.  Only TESTKUDOS test currency is used; no host DNS,
trust store, routing or firewall state is touched.
"""

from __future__ import annotations

import base64
import contextlib
import datetime as _dt
import hashlib
import ipaddress
import json
import os
import re
import shutil
import signal
import socket
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from tollgate_test_lab import local_pytest as runner

BANK_HOST = "bank.taler.test"
EXCHANGE_HOST = "exchange.taler.test"
MERCHANT_HOST = "merchant.taler.test"
BANK_IP = runner.T02_HOST_IPS[BANK_HOST]
EXCHANGE_IP = runner.T02_HOST_IPS[EXCHANGE_HOST]
MERCHANT_IP = runner.T02_HOST_IPS[MERCHANT_HOST]
HOST_IPS = {
    BANK_HOST: BANK_IP,
    EXCHANGE_HOST: EXCHANGE_IP,
    MERCHANT_HOST: MERCHANT_IP,
}
BUYER_UID = runner.T02_BUYER_UID
SELLER_UID = runner.T02_SELLER_UID
NFT_TABLE = "t02_actor_isolation"
TLS_PORT = 8443
BANK_URL = f"https://{BANK_HOST}:{TLS_PORT}/"
EXCHANGE_URL = f"https://{EXCHANGE_HOST}:{TLS_PORT}/"
MERCHANT_URL = f"https://{MERCHANT_HOST}:{TLS_PORT}/"
MERCHANT_INSTANCE_URL = f"{MERCHANT_URL}instances/default/"

BANK_PORT = 8080
EXCHANGE_PORT = 8081
MERCHANT_PORT = 8083
POSTGRES_PORT = 5432
SERVICE_PORTS = (POSTGRES_PORT, BANK_PORT, EXCHANGE_PORT, MERCHANT_PORT, TLS_PORT)
DNS_RESOLVER_IP = "127.0.0.53"
DNS_UPSTREAM_IP = "127.0.0.54"
DNS_PORT = 53
DNS_TTL_SECONDS = 120
UNKNOWN_LOCAL_HOST = "unknown.taler.test"
EXTERNAL_FAILURE_HOST = "example.com"
T12_RESOLUTION_MAX_SECONDS = 5.0
T12_DNS_RULE_KEYS = (
    "buyer_allow_merchant_tls",
    "buyer_allow_dns_udp",
    "buyer_allow_dns_tcp",
    "buyer_drop_all",
)
T12_HOSTS_RULE_KEYS = ("buyer_allow_merchant_tls", "buyer_drop_all")

EXCHANGE_PW = "p03-exchange-local-pw"
MERCHANT_PW = "p03-merchant-local-pw"
INSTANCE_PW = "p03-instance-local-pw"
USER_NAME = "alice"
USER_PW = "p03-alice-local-pw"
TEST_CURRENCY = "TESTKUDOS"
PRODUCT_ID = "isoc-100mb"
PRODUCT_NAME = "TollGate ISOC 100 MB entitlement"
PRODUCT_DESCRIPTION = "100 MB (100000000 bytes) transfer entitlement"
PRODUCT_QUANTITY = 100
PRODUCT_UNIT = "MB"
PRODUCT_BYTES = 100_000_000
ORDER_SUMMARY = "TollGate ISOC 100 MB entitlement purchase"
ORDER_AMOUNT = f"{TEST_CURRENCY}:1"
T03_WALLET_REQUEST_TIMEOUT_SECONDS = 60
T03_RETRY_POLICY = {
    "backoff_base": 1.5,
    "backoff_delta_seconds": 1,
    "max_timeout_seconds": 120,
}
T03_WALLET_ERROR_LABELS = {
    7002: "WALLET_RECEIVED_MALFORMED_RESPONSE",
    7003: "WALLET_NETWORK_ERROR",
    7005: "WALLET_UNEXPECTED_REQUEST_ERROR",
    7013: "WALLET_HTTP_REQUEST_GENERIC_TIMEOUT",
    7014: "WALLET_ORDER_ALREADY_CLAIMED",
}
T03_PURCHASE_STATUS_NAMES = {
    0x01000000: "PendingDownloadingProposal",
    0x01100000: "SuspendedDownloadingProposal",
    0x01010000: "DialogProposed",
    0x01000001: "PendingPaying",
    0x01100001: "SuspendedPaying",
    0x01000002: "PendingPayingReplay",
    0x01000003: "PendingQueryingRefund",
    0x05010003: "FailedClaim",
    0x05000000: "Done",
    0x05030000: "AbortedProposalRefused",
}
T04_CONFIRM_RESPONSE_WAIT_SECONDS = 60.0
T04_OBSERVATION_MAX_WAIT_SECONDS = 85.0
T04_ACCEPTED_WALLET_ERROR_CODE = 7005
T04_ACCEPTED_MERCHANT_ERROR_CODE = 2011
T05_RESTORE_MAX_WAIT_SECONDS = 120.0
T05_SUSPEND_MAX_WAIT_SECONDS = 15.0
T05_NO_DOUBLE_CHARGE_WAIT_SECONDS = 8.0
T05_NO_DUPLICATE_SETTLEMENT_WAIT_SECONDS = 6.0
T06_PREFUND_AMOUNT = 4
T06_FALSE_HINT_OBSERVATION_SECONDS = 8.0
T06_RESTORE_CLAIM_MAX_WAIT_SECONDS = 30.0
T06_TRUE_CLAIM_MAX_WAIT_SECONDS = 30.0
T06_NO_AUTOPAY_OBSERVATION_SECONDS = 2.0
T06_CONFIRM_PAY_MAX_WAIT_SECONDS = 150.0
T06_TASKS_MAX_WAIT_SECONDS = 10.0
T06_REFRESH_OBSERVATION_MAX_WAIT_SECONDS = 10.0
T06_REQUIRED_RESTRICTION_FLAGS = (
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
T04_NFT_SELLER_RULE_KEYS = (
    "seller_exchange_drop_ipv4",
    "seller_exchange_drop_ipv6",
    "seller_exchange_drop_loopback_backend",
)
T04_NFT_BUYER_RULE_KEYS = (
    "buyer_allow_merchant_tls",
    "buyer_drop_all",
)
T03_A_TARGET_RETRY_COUNTER = 1
T03_A_MAX_WAIT_SECONDS = 150.0
T03_A_ACCEPTED_ERROR_CODES = {7013, 7003}
T03_B_TARGET_RETRY_COUNTER = 3
T03_B_MAX_WAIT_SECONDS = 25.0
T03_B_ACCEPTED_ERROR_CODES = {7002, 7005}
REFUND_DELAY_US = 0
MERCHANT_WIRE_TRANSFER_DELAY_US = 50_000_000
MERCHANT_PAY_DELAY_US = 300_000_000

CA_TRUST_PATH = Path("/usr/local/share/ca-certificates/tollgate-taler-lab-ca.crt")

UPSTREAM_SOURCE_PINS = {
    "taler-typescript-core": {
        "tag": "v1.6.54",
        "commit": "abdc918c0e8deb2ec7d00eb9160b2cb328568dc3",
    },
    "taler-exchange": {
        "tag": "v1.6.16",
        "commit": "b8a2b654c8c171fb8e72ce46fc8d8fc7b9490d11",
    },
    "taler-merchant": {
        "tag": "v1.6.24",
        "commit": "73c070c5bbe418f95774d8eedf5b43cebe037fb6",
    },
    "libeufin": {
        "tag": "v1.6.11",
        "commit": "2f0903fb0c92a316e625f035dca2e3ff9c3408df",
    },
    "sandcastle": {
        "tag": "master-reference-only",
        "commit": "622838f9be7d021d500ee9604db40e1f93cc1005",
    },
}
BASE_IMAGE_PIN = "debian:trixie@sha256:db311a288aef4e4e0a3c2c1de9a948150774c7a16ac449fc117c899faff8902c"
TALER_APT_KEY_SHA256 = "173823431a6bdaf06d315cd86b2c50937eafac986eb8f127b2953210fba6b79c"
TALER_APT_REPO = "https://deb.taler.net/apt/debian trixie main"
PACKAGE_LIST = (
    "taler-exchange",
    "taler-exchange-offline",
    "taler-terms-generator",
    "taler-merchant",
    "libeufin-bank",
    "taler-wallet-cli",
    "taler-harness",
    "libtalerexchange-dev",
    "postgresql-17",
    "nginx-light",
    "openssl",
    "curl",
    "jq",
    "python3",
    "nodejs",
    "nftables",
)


class LabError(RuntimeError):
    """Raised when a real lab acceptance step fails."""


def _sanitize(text: str) -> str:
    return runner.sanitize_text(text)


class TalerLab:
    """Owns one disposable P03 stack plus deterministic teardown."""

    def __init__(self, probe_targets: list[dict[str, object]]) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="taler-p03-"))
        self.probe_targets = probe_targets
        self.procs: list[tuple[str, subprocess.Popen[str], str]] = []
        self._log_handles: list[Any] = []
        self.service_ports = {
            "postgres": POSTGRES_PORT,
            "nginx": TLS_PORT,
            "bank": BANK_PORT,
            "exchange": EXCHANGE_PORT,
            "merchant": MERCHANT_PORT,
        }
        self.ca_file = self.root / "tls" / "ca.crt"
        self.ca_key = self.root / "tls" / "ca.key"
        self.untrusted_ca = self.root / "tls" / "untrusted-ca.crt"
        self.system_ssl_context = ssl.create_default_context()
        self.exchange_payto = (
            f"payto://x-taler-bank/{BANK_HOST}:{TLS_PORT}/exchange?receiver-name=Exchange"
        )
        # libeufin-bank renders x-taler-bank payto URIs with the bank URL
        # hostname only (without port), and merchant wirewatch matches the
        # credited account payto URI against registered merchant accounts.
        self.merchant_payto = (
            f"payto://x-taler-bank/{BANK_HOST}/merchant?receiver-name=Merchant"
        )
        self.master_pub = ""
        self.cleaned_up = False
        self.cleanup_flags: dict[str, object] = {}
        self.failure_text = ""
        self.buyer_home = self.root / "buyer"
        self.seller_home = self.root / "seller"
        self.public_dir = self.root / "public"
        self.wallet_db = self.buyer_home / "wallet.sqlite3"
        self.wallet_sock = self.buyer_home / "wallet.sock"
        self.wallet_env: dict[str, str] = {}
        self.seller_env: dict[str, str] = {}
        self.actor_probe_ca = self.public_dir / "actor-ca.crt"
        self.actor_probe_script = self.public_dir / "actor_probe.py"
        self.merchant_conf = self.root / "merchant.conf"
        self.exchange_conf = self.root / "exchange.conf"
        self.merchant_bearer: dict[str, str] = {}
        self.merchant_account_response: Any = None
        self.settlement_logs: dict[str, str] = {}
        self.nft_table_created = False
        self.actors_configured = False
        self.dns_logs: dict[str, dict[str, Path | None]] = {}
        self.dns_processes: dict[str, list[subprocess.Popen[str]]] = {}

    # ------------------------------------------------------------------ utils
    def _dirs(self) -> None:
        paths = (
            self.root / "tls",
            self.root / "offline",
            self.root / "run-exchange",
            self.root / "run-merchant",
            self.root / "talerhome-exchange" / ".local/share/taler/exchange/offline-keys",
            self.root / "talerhome-exchange" / ".local/share/taler/exchange/revocations",
            self.root / "talerhome-merchant" / ".local/share/taler/merchant",
        )
        for path in paths:
            path.mkdir(parents=True, exist_ok=True)

    def _write(self, path: Path, text: str, mode: int | None = None) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        path.chmod(0o600 if mode is None else mode)

    # ------------------------------------------------------- actor isolation
    @staticmethod
    def _actor_command(uid: int, args: list[str]) -> list[str]:
        return [
            "setpriv",
            f"--reuid={uid}",
            f"--regid={uid}",
            "--clear-groups",
            "--no-new-privs",
            *args,
        ]

    @staticmethod
    def _scrub_proxy_env(base: dict[str, str]) -> dict[str, str]:
        proxy_names = {
            "http_proxy",
            "https_proxy",
            "all_proxy",
            "ftp_proxy",
            "no_proxy",
        }
        return {
            key: value
            for key, value in base.items()
            if key.lower() not in proxy_names
        }

    def configure_local_names(self) -> None:
        hosts_text = (
            "127.0.0.1 localhost\n"
            "::1 localhost ip6-localhost ip6-loopback\n"
            f"{BANK_IP} {BANK_HOST}\n"
            f"{EXCHANGE_IP} {EXCHANGE_HOST}\n"
            f"{MERCHANT_IP} {MERCHANT_HOST}\n"
        )
        Path("/etc/hosts").write_text(hosts_text)
        resolv_text = (
            "# T02 local resolution only: names come from /etc/hosts inside the\n"
            "# disposable container; no DNS nameserver is configured.\n"
            "options timeout:1 attempts:1\n"
        )
        resolv_path = Path("/etc/resolv.conf")
        try:
            resolv_path.write_text(resolv_text)
        except OSError as exc:
            raise LabError(f"could not configure local-only resolver: {exc}") from exc

    @staticmethod
    def _ensure_actor_users() -> list[dict[str, object]]:
        import pwd

        evidence: list[dict[str, object]] = []
        for name, uid, home in (
            ("buyer", BUYER_UID, None),
            ("seller", SELLER_UID, None),
        ):
            try:
                existing = pwd.getpwuid(uid)
            except KeyError:
                existing = None
            if existing is not None and existing.pw_name != name:
                raise LabError(
                    f"UID {uid} already belongs to {existing.pw_name!r}, expected {name!r}"
                )
            if existing is None:
                try:
                    pwd.getpwnam(name)
                except KeyError:
                    pass
                else:
                    raise LabError(f"user name {name!r} exists with a different UID")
                result = subprocess.run(
                    [
                        "/usr/sbin/useradd", "-M", "-u", str(uid),
                        "-d", f"/home/{name}", "-s", "/usr/sbin/nologin", name,
                    ],
                    capture_output=True,
                    text=True,
                    timeout=30,
                    check=False,
                )
                if result.returncode != 0:
                    raise LabError(
                        f"could not create disposable actor user {name}: "
                        + _sanitize((result.stderr or result.stdout or "").strip())[:300]
                    )
            entry = pwd.getpwuid(uid)
            if entry.pw_name != name or entry.pw_gid != uid:
                raise LabError(
                    f"disposable actor {name} has unexpected passwd entry "
                    f"uid={entry.pw_uid} gid={entry.pw_gid}"
                )
            evidence.append(
                {"name": name, "uid": entry.pw_uid, "gid": entry.pw_gid}
            )
        return evidence

    def configure_actors(self) -> None:
        self.actor_os_users = self._ensure_actor_users()
        self.root.chmod(0o711)
        base_env = self._scrub_proxy_env(dict(os.environ))
        for home, uid, attr in (
            (self.buyer_home, BUYER_UID, "wallet_env"),
            (self.seller_home, SELLER_UID, "seller_env"),
        ):
            tmp = home / "tmp"
            home.mkdir(mode=0o700, exist_ok=True)
            tmp.mkdir(mode=0o700, exist_ok=True)
            for path in (home, tmp):
                os.chown(path, uid, uid)
                path.chmod(0o700)
            env = dict(base_env)
            env["HOME"] = str(home)
            env["TMPDIR"] = str(tmp)
            env["TEMP"] = str(tmp)
            env["TMP"] = str(tmp)
            env["PYTHONDONTWRITEBYTECODE"] = "1"
            env["NODE_EXTRA_CA_CERTS"] = str(self.actor_probe_ca)
            setattr(self, attr, env)
        self.public_dir.mkdir(mode=0o755, exist_ok=True)
        os.chown(self.public_dir, 0, 0)
        self.public_dir.chmod(0o755)
        shutil.copyfile(self.ca_file, self.actor_probe_ca)
        os.chown(self.actor_probe_ca, 0, 0)
        self.actor_probe_ca.chmod(0o644)
        probe_source = Path(__file__).with_name("actor_probe.py")
        shutil.copyfile(probe_source, self.actor_probe_script)
        os.chown(self.actor_probe_script, 0, 0)
        self.actor_probe_script.chmod(0o644)
        sensitive_dirs = (
            self.root / "tls",
            self.root / "offline",
            self.root / "talerhome-exchange",
            self.root / "talerhome-merchant",
            self.root / "run-exchange",
            self.root / "run-merchant",
        )
        for path in sensitive_dirs:
            if path.exists():
                path.chmod(0o700)
        for pattern in ("*.conf", "*.log", "*.key", "*.crt"):
            for path in self.root.glob(pattern):
                if path.is_file():
                    path.chmod(0o600)
        self.actors_configured = True

    def harden_root_artifacts(self) -> None:
        """Keep root-only lab state unreadable to the unprivileged actors.

        Only the buyer/seller homes and the root-owned public probe directory
        (CA certificate + probe script, both 0644) need to be reachable by the
        restricted UIDs.  Everything else under the lab root is root-only
        (0700 directories, 0600 files).
        """
        allowed_trees = {
            self.buyer_home.resolve(),
            self.seller_home.resolve(),
            self.public_dir.resolve(),
            (self.root / "talerhome-merchant").resolve(),
            (self.root / "run-merchant").resolve(),
            self.merchant_conf.resolve(),
        }
        self.root.chmod(0o711)
        self.public_dir.chmod(0o755)
        for path in self.public_dir.rglob("*"):
            if path.is_dir():
                path.chmod(0o755)
                os.chown(path, 0, 0)
            elif path.is_file():
                path.chmod(0o644)
                os.chown(path, 0, 0)
        for home, uid in ((self.buyer_home, BUYER_UID), (self.seller_home, SELLER_UID)):
            for path in (home, home / "tmp"):
                if path.exists():
                    os.chown(path, uid, uid)
                    path.chmod(0o700)
        for entry in self.root.iterdir():
            resolved = entry.resolve()
            if resolved in allowed_trees:
                continue
            paths = [entry, *entry.rglob("*")] if entry.is_dir() else [entry]
            for path in paths:
                if path.is_symlink():
                    continue
                if path.is_dir():
                    path.chmod(0o700)
                elif path.is_file():
                    path.chmod(0o600)

    def _read_hosts_mapping(self) -> dict[str, str | None]:
        found: dict[str, list[str]] = {host: [] for host in HOST_IPS}
        for line in Path("/etc/hosts").read_text(encoding="utf-8").splitlines():
            body = line.split("#", 1)[0].strip()
            if not body:
                continue
            parts = body.split()
            if len(parts) < 2:
                continue
            address = parts[0]
            for name in parts[1:]:
                if name in found and address not in found[name]:
                    found[name].append(address)
        mapping: dict[str, str | None] = {}
        for host, addresses in found.items():
            if len(addresses) == 1:
                mapping[host] = addresses[0]
            elif not addresses:
                mapping[host] = None
            else:
                mapping[host] = ",".join(addresses)
        return mapping

    def _run(
        self,
        args: list[str],
        *,
        timeout: float = 60.0,
        env: dict[str, str] | None = None,
        check: bool = True,
    ) -> subprocess.CompletedProcess[str]:
        try:
            result = subprocess.run(
                args,
                capture_output=True,
                text=True,
                timeout=timeout,
                env=env,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise LabError(f"command failed to execute ({' '.join(args[:3])}): {exc}") from exc
        if check and result.returncode != 0:
            detail = _sanitize((result.stderr or result.stdout or "").strip())[-1200:]
            raise LabError(
                f"command failed rc={result.returncode} ({' '.join(args[:3])}): {detail}"
            )
        return result

    def _spawn(
        self,
        name: str,
        args: list[str],
        *,
        env: dict[str, str] | None = None,
    ) -> subprocess.Popen[str]:
        log_path = self.root / f"{name}.log"
        handle = log_path.open("w")
        log_path.chmod(0o600)
        self._log_handles.append(handle)
        proc = subprocess.Popen(
            args,
            stdout=handle,
            stderr=subprocess.STDOUT,
            text=True,
            env=env,
            start_new_session=True,
        )
        self.procs.append((name, proc, str(log_path)))
        return proc

    def failure_diagnostics(self) -> str:
        chunks: list[str] = []
        for name, proc, log_path in self.procs:
            chunks.append(
                f"--- {name} pid={proc.pid} rc={proc.poll()} ---\n"
                + self._tail(log_path)
            )
        return _sanitize("\n".join(chunks))[-6000:]

    @staticmethod
    def _tail(path: str, limit: int = 2500) -> str:
        try:
            with open(path, "rb") as handle:
                handle.seek(0, os.SEEK_END)
                size = handle.tell()
                handle.seek(max(0, size - limit))
                return handle.read().decode("utf-8", errors="replace")
        except OSError:
            return ""

    def _http(
        self,
        method: str,
        url: str,
        *,
        body: object | None = None,
        headers: dict[str, str] | None = None,
        expected: tuple[int, ...] = (200,),
        timeout: float = 20.0,
        context: ssl.SSLContext | None = None,
    ) -> tuple[int, Any]:
        request_headers = dict(headers or {})
        data: bytes | None = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            request_headers.setdefault("Content-Type", "application/json")
        request = urllib.request.Request(url, data=data, method=method, headers=request_headers)
        ctx = context if context is not None else self.system_ssl_context
        try:
            with urllib.request.urlopen(request, timeout=timeout, context=ctx) as response:
                status = response.status
                raw = response.read()
        except urllib.error.HTTPError as exc:
            status = exc.code
            raw = exc.read()
        except (urllib.error.URLError, OSError) as exc:
            raise LabError(f"HTTP {method} {url} failed: {_sanitize(str(exc))}") from exc
        if status not in expected:
            detail = _sanitize(raw.decode("utf-8", errors="replace"))[:500]
            raise LabError(f"HTTP {method} {url} returned {status}: {detail}")
        if not raw.strip():
            return status, None
        try:
            return status, json.loads(raw.decode("utf-8"))
        except ValueError:
            return status, raw.decode("utf-8", errors="replace")

    def _wait_http(
        self,
        label: str,
        url: str,
        *,
        timeout: float = 60.0,
        expected: tuple[int, ...] = (200,),
    ) -> Any:
        deadline = time.monotonic() + timeout
        last_error = ""
        while time.monotonic() < deadline:
            try:
                _, data = self._http("GET", url, expected=expected, timeout=3.0)
                return data
            except LabError as exc:
                last_error = _sanitize(str(exc))[:300]
                time.sleep(0.5)
        raise LabError(f"{label} did not become ready in {timeout:g}s: {last_error}")

    def _wait_socket(self, path: Path, timeout: float = 30.0) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if path.exists():
                return
            time.sleep(0.25)
        raise LabError(f"unix socket did not appear: {path}")

    @staticmethod
    def _basic(username: str, password: str) -> str:
        token = base64.b64encode(f"{username}:{password}".encode()).decode("ascii")
        return f"Basic {token}"

    @staticmethod
    def _cert_sha256_from_pem(path: Path) -> str:
        text = path.read_text()
        der = ssl.PEM_cert_to_DER_cert(text)
        return hashlib.sha256(der).hexdigest()

    # --------------------------------------------------------------- postgres
    def start_postgres(self) -> None:
        self._run(["pg_ctlcluster", "17", "main", "start"], timeout=60)
        create = self._run(
            ["su", "postgres", "-c", "createuser -s root"], check=False, timeout=30
        )
        if create.returncode != 0 and "already exists" not in (
            (create.stderr or "") + (create.stdout or "")
        ):
            raise LabError(
                "could not create root postgres role: "
                + _sanitize((create.stderr or create.stdout or "").strip())[:500]
            )
        seller_role = self._run(
            [
                "su", "postgres", "-c",
                "createuser --no-superuser --no-createdb --no-createrole seller",
            ],
            check=False,
            timeout=30,
        )
        if seller_role.returncode != 0 and "already exists" not in (
            (seller_role.stderr or "") + (seller_role.stdout or "")
        ):
            raise LabError(
                "could not create least-privilege seller postgres role: "
                + _sanitize(
                    (seller_role.stderr or seller_role.stdout or "").strip()
                )[:500]
            )
        self._run(
            [
                "su", "postgres", "-c",
                "psql -v ON_ERROR_STOP=1 -c "
                "\"ALTER ROLE seller NOSUPERUSER NOCREATEDB NOCREATEROLE LOGIN\"",
            ],
            timeout=30,
        )
        for db in ("taler-p03-bank", "taler-p03-exchange", "taler-p03-merchant"):
            self._run(["dropdb", "--if-exists", db], timeout=30)
            if db == "taler-p03-merchant":
                self._run(["createdb", "-O", "seller", db], timeout=30)
            else:
                self._run(["createdb", db], timeout=30)

    def _set_seller_role_superuser(self, *, enabled: bool) -> None:
        clause = "SUPERUSER" if enabled else "NOSUPERUSER NOCREATEDB NOCREATEROLE"
        self._run(
            [
                "su", "postgres", "-c",
                "psql -v ON_ERROR_STOP=1 -d taler-p03-merchant -c "
                f"\"ALTER ROLE seller LOGIN {clause}\"",
            ],
            timeout=30,
        )

    def _seller_database_role_evidence(self) -> dict[str, object]:
        role_query = (
            "SELECT rolname, rolsuper, rolcreatedb, rolcreaterole, rolcanlogin "
            "FROM pg_roles WHERE rolname='seller'"
        )
        owner_query = (
            "SELECT pg_get_userbyid(datdba) FROM pg_database "
            "WHERE datname='taler-p03-merchant'"
        )
        role_result = self._run(
            [
                "su", "postgres", "-c",
                f"psql -tA -F'|' -c \"{role_query}\"",
            ],
            timeout=30,
            check=False,
        )
        owner_result = self._run(
            [
                "su", "postgres", "-c",
                f"psql -tA -c \"{owner_query}\"",
            ],
            timeout=30,
            check=False,
        )
        role_parts = (role_result.stdout or "").strip().splitlines()
        fields = role_parts[0].split("|") if role_parts else []
        role_present = len(fields) == 5 and fields[0] == "seller"
        owner = (owner_result.stdout or "").strip().splitlines()
        database_owner = owner[0].strip() if owner else ""
        evidence: dict[str, object] = {
            "role_present": role_present,
            "role_name": fields[0] if len(fields) == 5 else None,
            "role_superuser": fields[1] == "t" if len(fields) == 5 else None,
            "role_createdb": fields[2] == "t" if len(fields) == 5 else None,
            "role_createrole": fields[3] == "t" if len(fields) == 5 else None,
            "role_can_login": fields[4] == "t" if len(fields) == 5 else None,
            "merchant_database_owner": database_owner or None,
            "merchant_database_owner_matches_seller": database_owner == "seller",
            "query_return_codes": [role_result.returncode, owner_result.returncode],
        }
        evidence["least_privilege"] = bool(
            role_present
            and fields[1] == "f"
            and fields[2] == "f"
            and fields[3] == "f"
            and fields[4] == "t"
            and database_owner == "seller"
        )
        return evidence

    # -------------------------------------------------------------------- tls
    def generate_tls_and_terms(self) -> dict[str, str]:
        self._dirs()
        tls = self.root / "tls"
        self._run(
            [
                "openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
                "-keyout", str(self.ca_key), "-out", str(self.ca_file), "-days", "30",
                "-subj", "/CN=TollGate Taler P03 Lab CA",
                "-addext", "basicConstraints=critical,CA:TRUE",
                "-addext", "keyUsage=critical,keyCertSign,cRLSign",
            ],
            timeout=60,
        )
        untrusted_key = tls / "untrusted-ca.key"
        self._run(
            [
                "openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
                "-keyout", str(untrusted_key), "-out", str(self.untrusted_ca),
                "-days", "30", "-subj", "/CN=Unrelated Untrusted Test CA",
                "-addext", "basicConstraints=critical,CA:TRUE",
                "-addext", "keyUsage=critical,keyCertSign,cRLSign",
            ],
            timeout=60,
        )
        for host in (BANK_HOST, EXCHANGE_HOST, MERCHANT_HOST):
            key = tls / f"{host}.key"
            csr = tls / f"{host}.csr"
            cert = tls / f"{host}.crt"
            ext = tls / f"{host}.ext"
            self._write(
                ext,
                "basicConstraints=critical,CA:FALSE\n"
                "keyUsage=critical,digitalSignature,keyEncipherment\n"
                "extendedKeyUsage=serverAuth\n"
                f"subjectAltName=DNS:{host}\n",
            )
            self._run(
                [
                    "openssl", "req", "-newkey", "rsa:2048", "-nodes",
                    "-keyout", str(key), "-out", str(csr), "-subj", f"/CN={host}",
                ],
                timeout=60,
            )
            self._run(
                [
                    "openssl", "x509", "-req", "-in", str(csr),
                    "-CA", str(self.ca_file), "-CAkey", str(self.ca_key),
                    "-CAcreateserial", "-out", str(cert), "-days", "30",
                    "-extfile", str(ext),
                ],
                timeout=60,
            )
        CA_TRUST_PATH.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(self.ca_file, CA_TRUST_PATH)
        self._run(["update-ca-certificates"], timeout=90)
        self.system_ssl_context = ssl.create_default_context()

        terms_exchange = self.root / "talerhome-exchange" / ".local/share/taler/terms"
        terms_merchant = self.root / "talerhome-merchant" / ".local/share/taler/terms"
        for source in (
            "/usr/share/taler-exchange/terms/exchange-tos-v0",
            "/usr/share/taler-exchange/terms/exchange-pp-v0",
        ):
            self._run(
                ["taler-terms-generator", "-i", source, "-o", str(terms_exchange)],
                timeout=60,
            )
        self._run(
            [
                "taler-terms-generator", "-i",
                "/usr/share/taler-merchant/terms/merchant-tos-demo-v0.en.rst",
                "-o", str(terms_merchant),
            ],
            timeout=60,
        )
        return {
            "ca_sha256": self._cert_sha256_from_pem(self.ca_file),
            "ca_trust_path": str(CA_TRUST_PATH),
        }

    # ------------------------------------------------------------------ nginx
    def start_nginx(self) -> None:
        conf = self.root / "nginx.conf"
        tls = self.root / "tls"
        self._write(
            conf,
            f"""worker_processes 1;
daemon off;
pid {self.root}/nginx.pid;
error_log {self.root}/nginx-error.log info;
events {{ worker_connections 256; }}
http {{
  client_max_body_size 16m;
  proxy_http_version 1.1;
  proxy_set_header Host $http_host;
  proxy_set_header X-Forwarded-Proto https;
  proxy_set_header X-Forwarded-Host $http_host;
  proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
  ssl_protocols TLSv1.2 TLSv1.3;
  server {{
    listen {BANK_IP}:{TLS_PORT} ssl default_server;
    listen [::1]:{TLS_PORT} ssl;
    server_name {BANK_HOST};
    access_log {self.root}/nginx-access-{BANK_HOST}.log;
    ssl_certificate {tls}/{BANK_HOST}.crt;
    ssl_certificate_key {tls}/{BANK_HOST}.key;
    location / {{
      proxy_pass http://127.0.0.1:{BANK_PORT};
      proxy_set_header X-Forwarded-Prefix "";
    }}
  }}
  server {{
    listen {EXCHANGE_IP}:{TLS_PORT} ssl;
    listen [::1]:{TLS_PORT} ssl;
    server_name {EXCHANGE_HOST};
    access_log {self.root}/nginx-access-{EXCHANGE_HOST}.log;
    ssl_certificate {tls}/{EXCHANGE_HOST}.crt;
    ssl_certificate_key {tls}/{EXCHANGE_HOST}.key;
    location / {{ proxy_pass http://127.0.0.1:{EXCHANGE_PORT}; }}
  }}
  server {{
    listen {MERCHANT_IP}:{TLS_PORT} ssl;
    listen [::1]:{TLS_PORT} ssl;
    server_name {MERCHANT_HOST};
    access_log {self.root}/nginx-access-{MERCHANT_HOST}.log;
    ssl_certificate {tls}/{MERCHANT_HOST}.crt;
    ssl_certificate_key {tls}/{MERCHANT_HOST}.key;
    location / {{ proxy_pass http://127.0.0.1:{MERCHANT_PORT}; }}
  }}
}}
""",
        )
        self._run(["nginx", "-c", str(conf), "-t"], timeout=30)
        self._spawn("nginx", ["nginx", "-c", str(conf)])

    # ------------------------------------------------------------------- bank
    def start_bank(self) -> dict[str, Any]:
        conf = self.root / "bank.conf"
        self._write(
            conf,
            f"""[libeufin-bank]
BASE_URL = {BANK_URL}
CURRENCY = {TEST_CURRENCY}
DEFAULT_DEBT_LIMIT = {TEST_CURRENCY}:500
REGISTRATION_BONUS = {TEST_CURRENCY}:100
SPA_CAPTCHA_URL = {BANK_URL}webui/#/operation/{{woid}}
SUGGESTED_WITHDRAWAL_EXCHANGE = {EXCHANGE_URL}
ALLOW_REGISTRATION = yes
SERVE = tcp
PORT = {BANK_PORT}
BIND_TO = 127.0.0.1
WIRE_TYPE = x-taler-bank
PWD_CHECK = no
PWD_AUTH_COMPAT = yes
[currency-{TEST_CURRENCY}]
ENABLED = YES
name = "Test-kudos"
code = "{TEST_CURRENCY}"
decimal_separator = "."
fractional_input_digits = 2
fractional_normal_digits = 2
fractional_trailing_zero_digits = 2
is_currency_name_leading = NO
alt_unit_names = {{"0":"T"}}
[libeufin-bankdb-postgres]
CONFIG = postgres:///taler-p03-bank
""",
        )
        self._run(["libeufin-bank", "dbinit", "-c", str(conf), "-L", "WARN"], timeout=60)
        self._spawn("bank", ["libeufin-bank", "serve", "-c", str(conf), "-L", "INFO"])
        bank_config = self._wait_http(
            "libeufin bank /config", f"{BANK_URL}config", timeout=60
        )
        if not isinstance(bank_config, dict) or bank_config.get("currency") != TEST_CURRENCY:
            raise LabError(
                f"libeufin bank /config does not report {TEST_CURRENCY}: {bank_config!r}"
            )
        self._run(
            [
                "taler-harness", "deployment", "provision-bank-account",
                BANK_URL, "--login", "exchange", "--exchange", "--public",
                "--payto", self.exchange_payto, "--name", "Exchange",
                "--password", EXCHANGE_PW,
            ],
            timeout=60,
        )
        self._run(
            [
                "taler-harness", "deployment", "provision-bank-account",
                BANK_URL, "--login", "merchant", "--public",
                "--payto", self.merchant_payto, "--name", "Merchant",
                "--password", MERCHANT_PW,
            ],
            timeout=60,
        )
        return bank_config if isinstance(bank_config, dict) else {"raw": bank_config}

    # --------------------------------------------------------------- exchange
    def start_exchange(self) -> dict[str, Any]:
        home = self.root / "talerhome-exchange"
        offline = self.root / "offline"
        terms = home / ".local/share/taler/terms"
        setup_conf = self.root / "setup.conf"
        self._write(
            setup_conf,
            f"""[PATHS]
taler_home = {home}
taler_data_home = {home}/.local/share/taler/
taler_config_home = {home}/.config/taler/
taler_cache_home = {home}/.cache/taler/
taler_runtime_dir = {self.root}/run-exchange
[exchange-offline]
master_priv_file = {offline}/master.priv
[exchange]
currency = {TEST_CURRENCY}
""",
        )
        setup = self._run(
            ["taler-exchange-offline", "-c", str(setup_conf), "setup"], timeout=60
        )
        self.master_pub = (setup.stdout or "").strip().splitlines()[-1].strip()
        if not re.fullmatch(r"[A-Z0-9]{40,60}", self.master_pub):
            raise LabError(f"unexpected exchange master public key format: {self.master_pub!r}")
        exchange_conf = self.root / "exchange.conf"
        self._write(
            exchange_conf,
            f"""[PATHS]
taler_home = {home}
taler_data_home = {home}/.local/share/taler/
taler_config_home = {home}/.config/taler/
taler_cache_home = {home}/.cache/taler/
taler_runtime_dir = {self.root}/run-exchange
[exchange-offline]
master_priv_file = {offline}/master.priv
[exchange]
max_keys_caching = forever
db = postgres
serve = tcp
port = {EXCHANGE_PORT}
BIND_TO = 127.0.0.1
base_url = {EXCHANGE_URL}
currency = {TEST_CURRENCY}
currency_round_unit = {TEST_CURRENCY}:0.01
tiny_amount = {TEST_CURRENCY}:0.01
STEFAN_ABS = {TEST_CURRENCY}:1
STEFAN_LOG = {TEST_CURRENCY}:1
revocation_dir = {home}/.local/share/taler/exchange/revocations
default_p2p_expiration = 4 weeks
shopping_url = {MERCHANT_URL}
EXPIRE_IDLE_SLEEP_INTERVAL = 1 s
master_public_key = {self.master_pub}
TERMS_ETAG = exchange-tos-v0
TERMS_DIR = {terms}/
PRIVACY_ETAG = exchange-pp-v0
PRIVACY_DIR = {terms}/
[exchangedb-postgres]
config = postgres:///taler-p03-exchange
[taler-exchange-secmod-eddsa]
lookahead_sign = 20 s
[taler-exchange-secmod-rsa]
lookahead_sign = 20 s
[exchange-account-default]
wire_response = {home}/.local/share/taler/exchange/account-default.json
payto_uri = {self.exchange_payto}
enable_credit = yes
enable_debit = yes
[exchange-accountcredentials-default]
wire_gateway_url = {BANK_URL}accounts/exchange/taler-wire-gateway/
wire_gateway_auth_method = basic
username = exchange
password = {EXCHANGE_PW}
""",
        )
        coins = self._run(
            [
                "taler-harness", "deployment", "gen-coin-config",
                "--min-amount", f"{TEST_CURRENCY}:0.01",
                "--max-amount", f"{TEST_CURRENCY}:100",
                "--no-fees",
            ],
            timeout=60,
        )
        with exchange_conf.open("a") as handle:
            handle.write(coins.stdout)
        self._run(["taler-exchange-dbinit", "-c", str(exchange_conf)], timeout=60)
        common = ["-c", str(exchange_conf)]
        self._spawn("secmod-eddsa", ["taler-exchange-secmod-eddsa", *common, "-L", "INFO"])
        self._spawn("secmod-cs", ["taler-exchange-secmod-cs", *common, "-L", "INFO"])
        self._spawn("secmod-rsa", ["taler-exchange-secmod-rsa", *common, "-L", "INFO"])
        self._spawn(
            "wirewatch",
            [
                "taler-exchange-wirewatch", *common, "--longpoll-timeout=5s", "-L", "INFO",
            ],
        )
        self._spawn("transfer", ["taler-exchange-transfer", *common, "-L", "INFO"])
        self._spawn("aggregator", ["taler-exchange-aggregator", *common, "-L", "INFO"])
        self._spawn("exchange-httpd", ["taler-exchange-httpd", *common, "-L", "INFO"])
        exchange_config = self._wait_http(
            "exchange /config", f"{EXCHANGE_URL}config", timeout=60
        )
        if not isinstance(exchange_config, dict) or exchange_config.get("currency") != TEST_CURRENCY:
            raise LabError(
                f"exchange /config does not report {TEST_CURRENCY}: {exchange_config!r}"
            )
        self._run(
            ["taler-exchange-offline", *common, "download", "sign", "upload"], timeout=60
        )
        self._run(
            [
                "taler-exchange-offline", *common,
                "enable-account", self.exchange_payto,
                "wire-fee", "now", "x-taler-bank",
                f"{TEST_CURRENCY}:0", f"{TEST_CURRENCY}:0",
                "global-fee", "now",
                f"{TEST_CURRENCY}:0", f"{TEST_CURRENCY}:0",
                f"{TEST_CURRENCY}:0", "1h", "6a", "0",
                "upload",
            ],
            timeout=60,
        )
        keys: Any = None
        deadline = time.monotonic() + 30.0
        while time.monotonic() < deadline:
            try:
                _, candidate = self._http("GET", f"{EXCHANGE_URL}keys", timeout=5.0)
                if isinstance(candidate, dict) and candidate.get("denominations"):
                    keys = candidate
                    break
            except LabError:
                pass
            time.sleep(1.0)
        if not isinstance(keys, dict) or not keys.get("denominations"):
            raise LabError("exchange /keys did not expose denominations in time")
        status, terms_body = self._http("GET", f"{EXCHANGE_URL}terms", timeout=10.0)
        if status != 200 or not str(terms_body or "").strip():
            raise LabError("exchange /terms did not return actual terms content")
        return {
            "config": exchange_config,
            "keys_summary": {
                "denomination_count": len(keys.get("denominations") or []),
                "currency": keys.get("currency"),
                "base_url": keys.get("base_url"),
                "version": keys.get("version"),
                "auditor_count": len(keys.get("auditors") or []),
            },
            "terms_http_status": status,
            "terms_length": len(str(terms_body or "")),
        }

    # --------------------------------------------------------------- merchant
    def _own_merchant_tree_seller(self) -> None:
        paths = (
            self.merchant_conf,
            self.root / "talerhome-merchant",
            self.root / "run-merchant",
        )
        for path in paths:
            if not path.exists():
                continue
            if path.is_dir():
                os.chown(path, SELLER_UID, SELLER_UID)
                path.chmod(0o700)
                for child in path.rglob("*"):
                    if child.is_symlink():
                        continue
                    os.chown(child, SELLER_UID, SELLER_UID)
                    child.chmod(0o700 if child.is_dir() else 0o600)
            else:
                os.chown(path, SELLER_UID, SELLER_UID)
                path.chmod(0o600)

    def _spawn_seller(
        self, name: str, command: list[str]
    ) -> subprocess.Popen[str]:
        return self._spawn(
            name,
            self._actor_command(SELLER_UID, command),
            env=self.seller_env,
        )

    def start_merchant(self) -> dict[str, Any]:
        home = self.root / "talerhome-merchant"
        terms = home / ".local/share/taler/terms"
        conf = self.merchant_conf
        self._write(
            conf,
            f"""[PATHS]
taler_home = {home}
taler_data_home = {home}/.local/share/taler/
taler_config_home = {home}/.config/taler/
taler_cache_home = {home}/.cache/taler/
taler_runtime_dir = {self.root}/run-merchant
[merchant]
currency = {TEST_CURRENCY}
serve = tcp
port = {MERCHANT_PORT}
BIND_TO = 127.0.0.1
base_url = {MERCHANT_URL}
keyfile = {home}/.local/share/taler/merchant/merchant.priv
strict_protocol_v19 = yes
TERMS_ETAG = merchant-tos-demo-v0
TERMS_DIR = {terms}/
[merchantdb-postgres]
config = postgres:///taler-p03-merchant
[merchant-exchange-talerp03]
exchange_base_url = {EXCHANGE_URL}
currency = {TEST_CURRENCY}
master_key = {self.master_pub}
""",
        )
        self._own_merchant_tree_seller()
        # taler-merchant-dbinit's schema migrations set the superuser-only
        # session_replication_role GUC.  Grant SUPERUSER to the seller-owned
        # bootstrap role only for this one-time schema initialization as the
        # seller OS user so all created objects stay owned by ``seller``, then
        # immediately restore the least-privilege runtime role before any
        # merchant service starts.
        self._set_seller_role_superuser(enabled=True)
        try:
            self._run(
                self._actor_command(
                    SELLER_UID, ["taler-merchant-dbinit", "-c", str(conf)]
                ),
                timeout=60,
                env=self.seller_env,
            )
        finally:
            self._set_seller_role_superuser(enabled=False)
        self._spawn_seller(
            "merchant-httpd",
            ["taler-merchant-httpd", "-c", str(conf), "-L", "INFO"],
        )
        self._spawn_seller(
            "merchant-keyupdate",
            ["taler-merchant-exchangekeyupdate", "-c", str(conf), "-L", "INFO"],
        )
        merchant_config = self._wait_http(
            "merchant /config", f"{MERCHANT_URL}config", timeout=60
        )
        instance = {
            "auth": {"method": "token", "password": INSTANCE_PW},
            "id": "default",
            "name": "TollGate Lab Merchant",
            "address": {},
            "jurisdiction": {},
            "use_stefan": True,
            "default_wire_transfer_delay": {"d_us": MERCHANT_WIRE_TRANSFER_DELAY_US},
            "default_pay_delay": {"d_us": MERCHANT_PAY_DELAY_US},
        }
        instance_status, _ = self._http(
            "POST",
            f"{MERCHANT_URL}management/instances",
            body=instance,
            expected=(200, 201, 204),
        )
        token_status, token_resp = self._http(
            "POST",
            f"{MERCHANT_URL}instances/default/private/token",
            body={"scope": "all", "description": "t01", "duration": {"d_us": "forever"}},
            headers={"Authorization": self._basic("default", INSTANCE_PW)},
            expected=(200,),
        )
        token = ""
        if isinstance(token_resp, dict):
            token = str(token_resp.get("access_token") or "")
        if not token:
            raise LabError("merchant did not issue a private instance token")
        self.merchant_bearer = {"Authorization": f"Bearer {token}"}
        account_body = {
            "payto_uri": self.merchant_payto,
            "credit_facade_url": f"{BANK_URL}accounts/merchant/taler-revenue/",
            "credit_facade_credentials": {
                "type": "basic",
                "username": "merchant",
                "password": MERCHANT_PW,
            },
        }
        account_status, account_resp = self._http(
            "POST",
            f"{MERCHANT_URL}instances/default/private/accounts",
            body=account_body,
            headers=self.merchant_bearer,
            expected=(200, 201),
        )
        self.merchant_account_response = account_resp
        list_status, _ = self._http(
            "GET",
            f"{MERCHANT_URL}instances/default/private/orders?limit=1",
            headers=self.merchant_bearer,
            expected=(200,),
        )
        unauth_list_status, _ = self._http(
            "GET",
            f"{MERCHANT_URL}instances/default/private/orders?limit=1",
            expected=(401, 403),
        )
        if not isinstance(merchant_config, dict):
            raise LabError("merchant /config did not return a JSON object")
        if not any(
            isinstance(item, dict)
            and item.get("currency") == TEST_CURRENCY
            and item.get("base_url") == EXCHANGE_URL
            for item in (merchant_config.get("exchanges") or [])
        ):
            raise LabError(
                "merchant /config does not list the local TESTKUDOS exchange"
            )
        if not isinstance(account_resp, dict) or not account_resp.get("h_wire"):
            raise LabError("merchant account registration did not return h_wire")
        return {
            "config": merchant_config,
            "instance_http_status": instance_status,
            "auth_http_status": token_status,
            "account_http_status": account_status,
            "h_wire_present": bool(account_resp.get("h_wire")),
            "credit_facade_registered": bool(account_resp.get("credit_facade_url")),
            "private_order_list_http_status": list_status,
            "private_order_list_unauthorized_status": unauth_list_status,
        }

    def _stop_merchant_httpd(self) -> dict[str, object]:
        stopped: list[int] = []
        for name, proc, _ in reversed(self.procs):
            if name != "merchant-httpd" or proc.poll() is not None:
                continue
            pid = proc.pid
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(proc.pid, signal.SIGTERM)
            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                with contextlib.suppress(ProcessLookupError, PermissionError):
                    os.killpg(proc.pid, signal.SIGKILL)
                with contextlib.suppress(subprocess.TimeoutExpired):
                    proc.wait(timeout=5)
            stopped.append(pid)
        deadline = time.monotonic() + 10.0
        port_closed = False
        while time.monotonic() < deadline:
            try:
                with socket.create_connection(("127.0.0.1", MERCHANT_PORT), timeout=0.5):
                    pass
            except OSError:
                port_closed = True
                break
            time.sleep(0.25)
        if not stopped or not port_closed:
            raise LabError(
                f"merchant-httpd did not stop cleanly: stopped={stopped!r} "
                f"port_closed={port_closed}"
            )
        return {
            "stopped_process_count": len(stopped),
            "backend_port_closed": port_closed,
        }

    def _start_merchant_httpd(self, *, timeout: float = 60.0) -> dict[str, object]:
        self._spawn(
            "merchant-httpd",
            ["taler-merchant-httpd", "-c", str(self.merchant_conf), "-L", "INFO"],
        )
        config = self._wait_http(
            "restarted merchant /config", f"{MERCHANT_URL}config", timeout=timeout
        )
        if not isinstance(config, dict):
            raise LabError("restarted merchant /config did not return a JSON object")
        return {
            "config_http_status": 200,
            "config_currency": config.get("currency"),
        }

    def _stop_named_process(self, name: str) -> dict[str, object]:
        stopped: list[int] = []
        for proc_name, proc, _ in reversed(self.procs):
            if proc_name != name or proc.poll() is not None:
                continue
            pid = proc.pid
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(proc.pid, signal.SIGTERM)
            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                with contextlib.suppress(ProcessLookupError, PermissionError):
                    os.killpg(proc.pid, signal.SIGKILL)
                with contextlib.suppress(subprocess.TimeoutExpired):
                    proc.wait(timeout=5)
            stopped.append(pid)
        return {"process_name": name, "stopped_process_count": len(stopped)}

    def _process_identity(self, name: str) -> dict[str, object]:
        proc_match: subprocess.Popen[str] | None = None
        for proc_name, proc, _ in reversed(self.procs):
            if proc_name == name and proc.poll() is None:
                proc_match = proc
                break
        if proc_match is None:
            return {"running": False, "process_name": name}
        status_path = Path(f"/proc/{proc_match.pid}/status")
        values: dict[str, str] = {}
        for line in status_path.read_text(encoding="utf-8").splitlines():
            key, sep, value = line.partition(":")
            if sep and key in {
                "Uid", "Gid", "CapEff", "CapPrm", "CapInh", "NoNewPrivs",
            }:
                values[key] = value.strip()
        uid_fields = values.get("Uid", "").split()
        gid_fields = values.get("Gid", "").split()
        return {
            "running": True,
            "process_name": name,
            "pid": proc_match.pid,
            "real_uid": int(uid_fields[0]) if uid_fields else None,
            "effective_uid": int(uid_fields[1]) if len(uid_fields) > 1 else None,
            "saved_uid": int(uid_fields[2]) if len(uid_fields) > 2 else None,
            "fs_uid": int(uid_fields[3]) if len(uid_fields) > 3 else None,
            "real_gid": int(gid_fields[0]) if gid_fields else None,
            "effective_gid": int(gid_fields[1]) if len(gid_fields) > 1 else None,
            "cap_eff": values.get("CapEff"),
            "cap_prm": values.get("CapPrm"),
            "cap_inh": values.get("CapInh"),
            "no_new_privs": int(values["NoNewPrivs"])
            if values.get("NoNewPrivs", "").isdigit()
            else None,
        }

    def _restart_merchant_backends_as_seller(self) -> dict[str, object]:
        stopped_httpd = self._stop_merchant_httpd()
        stopped_keyupdate = self._stop_named_process("merchant-keyupdate")
        self._spawn_seller(
            "merchant-httpd",
            ["taler-merchant-httpd", "-c", str(self.merchant_conf), "-L", "INFO"],
        )
        self._spawn_seller(
            "merchant-keyupdate",
            ["taler-merchant-exchangekeyupdate", "-c", str(self.merchant_conf), "-L", "INFO"],
        )
        config = self._wait_http(
            "restarted seller merchant /config", f"{MERCHANT_URL}config", timeout=60
        )
        if not isinstance(config, dict):
            raise LabError("restarted seller merchant /config did not return JSON")
        httpd_identity = self._process_identity("merchant-httpd")
        keyupdate_identity = self._process_identity("merchant-keyupdate")
        return {
            "stopped_httpd_process_count": stopped_httpd.get(
                "stopped_process_count"
            ),
            "backend_port_closed": stopped_httpd.get("backend_port_closed"),
            "stopped_keyupdate_process_count": stopped_keyupdate.get(
                "stopped_process_count"
            ),
            "config_http_status": 200,
            "config_currency": config.get("currency"),
            "merchant_httpd_process_identity": httpd_identity,
            "merchant_keyupdate_process_identity": keyupdate_identity,
        }

    # ----------------------------------------------------------------- wallet
    def _wallet(
        self, *args: str, timeout: float = 45.0
    ) -> subprocess.CompletedProcess[str]:
        if not self.wallet_sock.exists():
            raise LabError("wallet connection socket is not available")
        return self._run(
            self._actor_command(
                BUYER_UID,
                ["taler-wallet-cli", f"--wallet-connection={self.wallet_sock}", *args],
            ),
            timeout=timeout,
            env=self.wallet_env,
        )

    def _wallet_balance(self) -> dict[str, object]:
        balance_proc = self._wallet("balance", "--json", timeout=20)
        try:
            payload = json.loads(balance_proc.stdout)
        except ValueError as exc:
            raise LabError("wallet balance did not return JSON") from exc
        balances = payload.get("balances") if isinstance(payload, dict) else None
        if not isinstance(balances, list):
            raise LabError("wallet balance payload has no balances list")
        matches: list[dict[str, object]] = []
        for entry in balances:
            if not isinstance(entry, dict):
                continue
            available = entry.get("available")
            if isinstance(available, str) and available.startswith(f"{TEST_CURRENCY}:"):
                matches.append(entry)
        if len(matches) != 1:
            raise LabError(
                f"expected exactly one {TEST_CURRENCY} wallet balance, got {len(matches)}"
            )
        entry = matches[0]
        scope = entry.get("scopeInfo")
        return {
            "available": entry.get("available"),
            "pending_incoming": entry.get("pendingIncoming"),
            "pending_outgoing": entry.get("pendingOutgoing"),
            "balance_count": len(balances),
            "test_currency_balance_count": len(matches),
            "scope_currency": (
                scope.get("currency") if isinstance(scope, dict) else None
            ),
        }

    def _wait_refreshed_balance(
        self, expected_available: str, *, timeout: float = 30.0
    ) -> tuple[dict[str, object], int]:
        deadline = time.monotonic() + timeout
        polls = 0
        last: dict[str, object] = {}
        while True:
            polls += 1
            last = self._wallet_balance()
            if (
                last.get("available") == expected_available
                and last.get("pending_incoming") == f"{TEST_CURRENCY}:0"
                and last.get("pending_outgoing") == f"{TEST_CURRENCY}:0"
            ):
                last["refresh_polls"] = polls
                return last, polls
            if time.monotonic() >= deadline:
                raise LabError(
                    f"wallet balance/pending did not refresh to {expected_available} "
                    f"with zero pending work: {last!r}"
                )
            time.sleep(0.5)

    def run_wallet_funding(self, *, amount: int = 3) -> dict[str, Any]:
        if type(amount) is not int or amount < 1:
            raise LabError("wallet funding amount must be a positive integer")
        funding_amount = f"{TEST_CURRENCY}:{amount}"
        create_status, create_resp = self._http(
            "POST",
            f"{BANK_URL}accounts",
            body={"username": USER_NAME, "password": USER_PW, "name": "Alice"},
            expected=(200, 201, 204),
        )
        bank_token_status, bank_token_resp = self._http(
            "POST",
            f"{BANK_URL}accounts/{USER_NAME}/token",
            body={"scope": "readwrite"},
            headers={"Authorization": self._basic(USER_NAME, USER_PW)},
            expected=(200,),
        )
        user_token = ""
        if isinstance(bank_token_resp, dict):
            user_token = str(bank_token_resp.get("access_token") or "")
        if not user_token:
            raise LabError("bank did not issue user access token")
        user_bearer = {"Authorization": f"Bearer {user_token}"}
        withdrawal_status, withdrawal_resp = self._http(
            "POST",
            f"{BANK_URL}accounts/{USER_NAME}/withdrawals",
            body={"amount": funding_amount},
            headers=user_bearer,
            expected=(200, 201),
        )
        withdrawal_id = ""
        withdraw_uri = ""
        if isinstance(withdrawal_resp, dict):
            withdrawal_id = str(withdrawal_resp.get("withdrawal_id") or "")
            withdraw_uri = str(withdrawal_resp.get("taler_withdraw_uri") or "")
        if not withdrawal_id or not withdraw_uri.startswith(
            f"taler://withdraw/{BANK_HOST}:{TLS_PORT}/"
        ):
            raise LabError("bank withdrawal creation did not return expected local URI")

        if not self.actors_configured:
            raise LabError("actor isolation environment was not configured")
        wallet_env = self.wallet_env
        self._start_wallet_serve()

        self._wallet("exchanges", "update", EXCHANGE_URL, timeout=60)
        deadline = time.monotonic() + 30.0
        tos_status = ""
        update_status = ""
        list_payload: Any = None
        while time.monotonic() < deadline:
            listed = self._wallet("exchanges", "--json", "list", timeout=20)
            try:
                list_payload = json.loads(listed.stdout)
            except ValueError:
                list_payload = None
            entries = []
            if isinstance(list_payload, dict):
                entries = list_payload.get("exchanges") or []
            match = None
            if isinstance(entries, list):
                for entry in entries:
                    if isinstance(entry, dict) and entry.get("exchangeBaseUrl") == EXCHANGE_URL:
                        match = entry
                        break
            if isinstance(match, dict):
                tos_status = str(match.get("tosStatus") or "")
                update_status = str(match.get("exchangeUpdateStatus") or "")
                if tos_status == "accepted":
                    break
                if tos_status == "proposed":
                    self._wallet("exchanges", "accept-tos", EXCHANGE_URL, timeout=30)
                    time.sleep(0.5)
                    continue
            time.sleep(0.5)
        if tos_status != "accepted":
            raise LabError(
                f"wallet exchange TOS was not accepted (status={tos_status!r}, "
                f"update={update_status!r})"
            )
        try:
            self._wallet("balance", "--json", timeout=20)
            balances_before_ok = True
        except LabError:
            balances_before_ok = False

        withdraw_log = self.root / "wallet-withdraw.log"
        withdraw_handle = withdraw_log.open("w")
        withdraw_log.chmod(0o600)
        self._log_handles.append(withdraw_handle)
        withdraw_proc = subprocess.Popen(
            self._actor_command(
                BUYER_UID,
                [
                    "taler-wallet-cli", f"--wallet-connection={self.wallet_sock}",
                    "withdraw", "--uri", withdraw_uri, "--exchange", EXCHANGE_URL,
                    "--wait", "--timeout", "90s",
                ],
            ),
            stdout=withdraw_handle,
            stderr=subprocess.STDOUT,
            text=True,
            env=wallet_env,
            start_new_session=True,
        )
        self.procs.append(("wallet-withdraw", withdraw_proc, str(withdraw_log)))
        selected = False
        select_deadline = time.monotonic() + 45.0
        last_status: Any = None
        while time.monotonic() < select_deadline:
            _, last_status = self._http(
                "GET",
                f"{BANK_URL}taler-integration/withdrawal-operation/{withdrawal_id}",
                expected=(200,),
            )
            if isinstance(last_status, dict) and last_status.get("selection_done") is True:
                selected = True
                break
            if withdraw_proc.poll() is not None:
                raise LabError(
                    f"wallet withdraw exited early rc={withdraw_proc.returncode}: "
                    + _sanitize(self._tail(str(withdraw_log)))[-1000:]
                )
            time.sleep(0.5)
        if not selected:
            raise LabError(f"wallet did not select exchange for withdrawal: {last_status!r}")
        confirm_status, _ = self._http(
            "POST",
            f"{BANK_URL}accounts/{USER_NAME}/withdrawals/{withdrawal_id}/confirm",
            body={},
            headers=user_bearer,
            expected=(204,),
            timeout=30,
        )
        try:
            withdraw_rc = withdraw_proc.wait(timeout=90)
        except subprocess.TimeoutExpired as exc:
            raise LabError("wallet withdraw did not finish after confirmation") from exc
        if withdraw_rc != 0:
            raise LabError(
                f"wallet withdraw failed rc={withdraw_rc}: "
                + _sanitize(self._tail(str(withdraw_log)))[-1200:]
            )
        balance, _ = self._wait_refreshed_balance(funding_amount, timeout=30)
        available_values = [str(balance["available"])]
        tx_proc = self._wallet("transactions", "--json", timeout=20)
        try:
            transactions = json.loads(tx_proc.stdout)
        except ValueError as exc:
            raise LabError("wallet transactions did not return JSON") from exc
        txs = transactions.get("transactions") if isinstance(transactions, dict) else None
        withdrawal_txs = []
        if isinstance(txs, list):
            for tx in txs:
                if not isinstance(tx, dict):
                    continue
                state = tx.get("txState")
                if tx.get("type") == "withdrawal" and isinstance(state, dict) and state.get("major") == "done":
                    withdrawal_txs.append(
                        {
                            "major": state.get("major"),
                            "amount_effective": tx.get("amountEffective"),
                            "amount_raw": tx.get("amountRaw"),
                            "confirmed": bool(
                                isinstance(tx.get("withdrawalDetails"), dict)
                                and tx["withdrawalDetails"].get("confirmed")
                            ),
                        }
                    )
        if len(withdrawal_txs) != 1 or withdrawal_txs[0]["amount_effective"] != funding_amount:
            raise LabError(f"unexpected completed withdrawal transactions: {withdrawal_txs!r}")
        return {
            "account_create_status": create_status,
            "bank_token_status": bank_token_status,
            "withdrawal_create_status": withdrawal_status,
            "selection_done": selected,
            "confirm_status": confirm_status,
            "withdraw_exit_code": withdraw_rc,
            "exchange_tos_status": tos_status,
            "exchange_update_status": update_status,
            "balance_available": available_values[0],
            "balance_count": len(available_values),
            "balance_pending_incoming": balance["pending_incoming"],
            "balance_pending_outgoing": balance["pending_outgoing"],
            "withdrawal_tx_count": len(withdrawal_txs),
            "withdrawal_tx": withdrawal_txs[0],
            "balance_before_probe": balances_before_ok,
        }

    # -------------------------------------------------------------- purchase
    @staticmethod
    def _amount_str(value: Any) -> str:
        if isinstance(value, str):
            return value
        if isinstance(value, dict) and isinstance(value.get("currency"), str):
            value_int = value.get("value")
            frac = value.get("fraction", 0)
            if isinstance(value_int, int) and isinstance(frac, int):
                return f"{value['currency']}:{value_int}.{frac:02d}"
        return ""

    def _private_order_detail(
        self,
        order_id: str,
        *,
        query: str = "",
        expected: tuple[int, ...] = (200,),
        authenticated: bool = True,
    ) -> tuple[int, Any]:
        url = (
            f"{MERCHANT_URL}instances/default/private/orders/"
            f"{urllib.parse.quote(order_id, safe='')}{query}"
        )
        return self._http(
            "GET",
            url,
            headers=self.merchant_bearer if authenticated else {},
            expected=expected,
            timeout=30,
        )

    @staticmethod
    def _product_evidence(contract: dict[str, Any], amount: str = ORDER_AMOUNT) -> tuple[dict[str, object], bool]:
        products = contract.get("products")
        if not isinstance(products, list):
            raise LabError("contract terms have no products list")
        matches = [
            item
            for item in products
            if isinstance(item, dict)
            and item.get("product_id") == PRODUCT_ID
            and item.get("unit") == PRODUCT_UNIT
        ]
        if len(matches) != 1:
            raise LabError(
                f"contract terms do not contain exactly one {PRODUCT_ID} {PRODUCT_UNIT} product"
            )
        product = matches[0]
        quantity = product.get("quantity")
        if quantity != PRODUCT_QUANTITY:
            raise LabError(f"contract product quantity is {quantity!r}, expected {PRODUCT_QUANTITY}")
        if product.get("price") != amount:
            raise LabError(
                f"contract product price is {product.get('price')!r}, expected {ORDER_AMOUNT}"
            )
        description = str(product.get("description") or "")
        if str(PRODUCT_BYTES) not in description or "100 MB" not in description:
            raise LabError("contract product description does not state 100 MB / 100000000 bytes")
        evidence = {
            "product_id": product.get("product_id"),
            "product_name": product.get("product_name"),
            "description": description,
            "quantity": quantity,
            "unit": product.get("unit"),
            "price": product.get("price"),
            "entitlement_bytes": PRODUCT_BYTES,
            "unit_definition": "1 MB = 1,000,000 bytes (100 MB = 100,000,000 bytes)",
        }
        return evidence, True

    def _validate_merchant_contract(
        self, contract: Any, order_id: str, amount: str = ORDER_AMOUNT
    ) -> tuple[dict[str, object], dict[str, Any]]:
        if not isinstance(contract, dict):
            raise LabError("merchant contract terms are not an object")
        if str(contract.get("order_id") or "") != order_id:
            raise LabError("merchant contract terms order_id mismatch")
        if self._amount_str(contract.get("amount")) != amount:
            raise LabError(
                f"merchant contract amount is {contract.get('amount')!r}, expected {ORDER_AMOUNT}"
            )
        if str(contract.get("summary") or "") != ORDER_SUMMARY:
            raise LabError("merchant contract summary mismatch")
        product_evidence, products_ok = self._product_evidence(contract, amount)
        if not products_ok:
            raise LabError("merchant contract product validation failed")
        return product_evidence, contract

    def _start_wallet_serve(self) -> None:
        if self.wallet_sock.exists():
            with contextlib.suppress(OSError):
                self.wallet_sock.unlink()
        self._spawn(
            "wallet-serve",
            self._actor_command(
                BUYER_UID,
                [
                    "taler-wallet-cli", "--wallet-db", str(self.wallet_db),
                    "--no-http", "--non-interactive", "-L", "INFO",
                    "advanced", "serve", "--unix-path", str(self.wallet_sock),
                ],
            ),
            env=self.wallet_env,
        )
        self._wait_socket(self.wallet_sock, timeout=30)

    def _stop_wallet_serve(self) -> None:
        for name, proc, _ in reversed(self.procs):
            if name != "wallet-serve" or proc.poll() is not None:
                continue
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(proc.pid, signal.SIGTERM)
            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                with contextlib.suppress(ProcessLookupError, PermissionError):
                    os.killpg(proc.pid, signal.SIGKILL)
                with contextlib.suppress(subprocess.TimeoutExpired):
                    proc.wait(timeout=5)
        if self.wallet_sock.exists():
            with contextlib.suppress(OSError):
                self.wallet_sock.unlink()

    def _wallet_payment_transaction(
        self, transaction_id: str, order_id: str
    ) -> dict[str, Any]:
        deadline = time.monotonic() + 20.0
        payload: Any = None
        last_major = ""
        while time.monotonic() < deadline:
            shown = self._wallet(
                "transactions",
                "show",
                transaction_id,
                "--include-contract-terms",
                timeout=30,
            )
            try:
                payload = json.loads(shown.stdout)
            except ValueError as exc:
                raise LabError("wallet transactions show did not return JSON") from exc
            if isinstance(payload, dict):
                state = payload.get("txState")
                if isinstance(state, dict):
                    last_major = str(state.get("major") or "")
                    if last_major == "done":
                        break
                    if last_major in {"failed", "aborted", "expired"}:
                        raise LabError(
                            f"wallet payment transaction ended in state {last_major!r}"
                        )
            time.sleep(0.5)
        if not isinstance(payload, dict) or last_major != "done":
            raise LabError(
                f"wallet payment transaction did not become done (state={last_major!r})"
            )
        if payload.get("type") != "payment":
            raise LabError(f"wallet transaction type is {payload.get('type')!r}, expected payment")
        info = payload.get("info")
        if not isinstance(info, dict) or str(info.get("orderId") or "") != order_id:
            raise LabError("wallet payment transaction orderId does not match merchant order")
        return payload

    def _wallet_db_purchase_evidence(
        self,
        order_id: str,
        contract_hash: str,
        merchant_contract: dict[str, Any],
    ) -> dict[str, object]:
        import sqlite3

        # wallet-serve's background retry/refresh loop can hold SQLite locks
        # while T05 keeps pending tasks alive.  Freeze the wallet process
        # group only long enough to copy DB/WAL/SHM, resume it, then read the
        # consistent snapshot (same approach as the claim-evidence reader).
        source_db = self.wallet_db
        snapshot_path = self.root / "wallet-evidence-purchase.sqlite3"
        wallet_proc: subprocess.Popen[str] | None = None
        for name, proc, _ in reversed(self.procs):
            if name == "wallet-serve" and proc.poll() is None:
                wallet_proc = proc
                break
        paths: list[tuple[Path, Path]] = [
            (self.wallet_db, snapshot_path),
            (Path(f"{self.wallet_db}-wal"), Path(f"{snapshot_path}-wal")),
            (Path(f"{self.wallet_db}-shm"), Path(f"{snapshot_path}-shm")),
        ]
        stopped = False
        if wallet_proc is not None:
            try:
                os.killpg(wallet_proc.pid, signal.SIGSTOP)
                stopped = True
                for source, target in paths:
                    with contextlib.suppress(OSError):
                        target.unlink()
                    if source.exists():
                        shutil.copyfile(source, target)
                os.killpg(wallet_proc.pid, signal.SIGCONT)
                stopped = False
                source_db = snapshot_path
            finally:
                if stopped:
                    with contextlib.suppress(ProcessLookupError, PermissionError):
                        os.killpg(wallet_proc.pid, signal.SIGCONT)
        try:
            last_error = ""
            for _ in range(10):
                try:
                    conn = sqlite3.connect(str(source_db), timeout=5)
                    try:
                        rows = conn.execute(
                            "SELECT purchase_status, length(merchant_pay_sig), "
                            "timestamp_first_successful_pay, download, merchant_base_url "
                            "FROM purchases WHERE order_id = ?",
                            (order_id,),
                        ).fetchall()
                        if len(rows) != 1:
                            raise LabError(
                                f"wallet DB has {len(rows)} purchase rows for the order, expected 1"
                            )
                        status, sig_len, first_pay_ts, download_raw, stored_merchant = rows[0]
                        download = json.loads(download_raw) if download_raw else {}
                        download_hash = (
                            str(download.get("contractTermsHash") or "")
                            if isinstance(download, dict)
                            else ""
                        )
                        contract_row = conn.execute(
                            "SELECT contract_terms_raw FROM contract_terms WHERE h = ?",
                            (contract_hash,),
                        ).fetchone()
                        wallet_contract: Any = None
                        if contract_row is not None:
                            wallet_contract = json.loads(contract_row[0])
                        return {
                            "stored_merchant_base_url_matches": (
                                str(stored_merchant or "") == MERCHANT_INSTANCE_URL
                            ),
                            "purchase_status_done": status == 0x05000000,
                            "merchant_pay_attestation_stored": isinstance(sig_len, int) and sig_len > 0,
                            "timestamp_successful_pay_present": isinstance(first_pay_ts, int)
                            and first_pay_ts > 0,
                            "download_hash_matches_transaction": bool(download_hash)
                            and download_hash == contract_hash,
                            "contract_terms_row_present": wallet_contract is not None,
                            "contract_terms_row_matches_merchant": (
                                wallet_contract == merchant_contract
                            ),
                        }
                    finally:
                        conn.close()
                except (sqlite3.Error, LabError) as exc:
                    last_error = _sanitize(str(exc))[:300]
                    time.sleep(0.5)
            raise LabError(f"could not read wallet purchase evidence: {last_error}")
        finally:
            if wallet_proc is not None:
                for _, target in paths:
                    with contextlib.suppress(OSError):
                        target.unlink()

    @staticmethod
    def _timestamp_summary(value: Any) -> dict[str, object]:
        if isinstance(value, dict):
            t_ms = value.get("t_ms")
            if isinstance(t_ms, int):
                return {"present": True, "never": False, "t_ms": t_ms}
            if t_ms == "never":
                return {"present": True, "never": True, "t_ms": None}
        if isinstance(value, (int, float)):
            return {"present": True, "never": False, "t_ms": int(value)}
        return {"present": value is not None, "never": False, "t_ms": None}

    @staticmethod
    def _task_error_summary(value: Any) -> dict[str, object]:
        if not isinstance(value, dict):
            return {
                "present": False,
                "code": None,
                "label": None,
                "has_details": False,
                "has_hint": False,
            }
        code = value.get("code")
        if not isinstance(code, int):
            nested = value.get("errorDetail")
            if isinstance(nested, dict) and isinstance(nested.get("code"), int):
                code = nested["code"]
        code_value = code if isinstance(code, int) else None
        error_response = (
            value.get("errorResponse")
            if isinstance(value.get("errorResponse"), dict)
            else {}
        )
        merchant_code = error_response.get("code")
        http_status = value.get("httpStatusCode")
        request_method = value.get("requestMethod")
        request_url = value.get("requestUrl")
        return {
            "present": True,
            "code": code_value,
            "label": T03_WALLET_ERROR_LABELS.get(code_value, "OTHER")
            if code_value is not None
            else None,
            "has_details": isinstance(value.get("details"), dict)
            and bool(value.get("details")),
            "has_hint": isinstance(value.get("hint"), str)
            and bool(value.get("hint")),
            "http_status": http_status if isinstance(http_status, int) else None,
            "merchant_error_code": (
                merchant_code if isinstance(merchant_code, int) else None
            ),
            "request_method": request_method if isinstance(request_method, str) else None,
            "has_request_url": isinstance(request_url, str) and bool(request_url),
        }

    def _wallet_task_snapshot(self, transaction_id: str) -> dict[str, object]:
        proc = self._wallet("advanced", "tasks", timeout=20)
        try:
            payload = json.loads(proc.stdout)
        except ValueError as exc:
            raise LabError("wallet advanced tasks did not return JSON") from exc
        tasks = payload.get("tasks") if isinstance(payload, dict) else None
        if not isinstance(tasks, list):
            raise LabError("wallet advanced tasks payload has no tasks list")
        matching = [
            task
            for task in tasks
            if isinstance(task, dict) and task.get("transaction") == transaction_id
        ]
        if len(matching) > 1:
            raise LabError(
                f"wallet has {len(matching)} active tasks for one purchase transaction"
            )
        summary: dict[str, object] = {
            "active_task_count": len(tasks),
            "matching_task_count": len(matching),
            "task_present": bool(matching),
            "retry_counter": None,
            "first_try": {"present": False, "never": False, "t_ms": None},
            "next_try": {"present": False, "never": False, "t_ms": None},
            "next_retry_offset_ms": None,
            "last_error": {
                "present": False,
                "code": None,
                "label": None,
                "has_details": False,
                "has_hint": False,
            },
        }
        if matching:
            task = matching[0]
            retry_counter = task.get("retryCounter")
            summary["retry_counter"] = (
                retry_counter if isinstance(retry_counter, int) else None
            )
            first_try = self._timestamp_summary(task.get("firstTry"))
            next_try = self._timestamp_summary(task.get("nextTry"))
            summary["first_try"] = first_try
            summary["next_try"] = next_try
            first_ms = first_try.get("t_ms")
            next_ms = next_try.get("t_ms")
            if isinstance(first_ms, int) and isinstance(next_ms, int):
                summary["next_retry_offset_ms"] = next_ms - first_ms
            summary["last_error"] = self._task_error_summary(task.get("lastError"))
        return summary

    def _wallet_prepare_claim(
        self, pay_uri: str, label: str
    ) -> dict[str, object]:
        request_path = self.buyer_home / f"t03-{label}-pay-request.json"
        started = time.monotonic()
        try:
            self._write(
                request_path, json.dumps({"talerPayUri": pay_uri}), mode=0o600
            )
            os.chown(request_path, BUYER_UID, BUYER_UID)
            proc = self._wallet(
                "advanced",
                "api",
                "preparePayForUriV2",
                f"@{request_path}",
                timeout=30,
            )
        finally:
            with contextlib.suppress(OSError):
                request_path.unlink()
        elapsed = round(time.monotonic() - started, 3)
        try:
            payload = json.loads(proc.stdout)
        except ValueError as exc:
            raise LabError(
                "wallet preparePayForUriV2 did not return JSON: "
                + _sanitize(proc.stdout or "")[:300]
            ) from exc
        if isinstance(payload, dict) and payload.get("type") == "error":
            raise LabError(
                "wallet preparePayForUriV2 returned an API error: "
                f"{_sanitize(json.dumps(payload))[:300]}"
            )
        if (
            isinstance(payload, dict)
            and payload.get("type") == "response"
            and isinstance(payload.get("result"), dict)
        ):
            payload = payload["result"]
        transaction_id = ""
        if isinstance(payload, dict):
            transaction_id = str(payload.get("transactionId") or "")
        if not transaction_id.startswith("txn:payment:"):
            raise LabError(
                "wallet preparePayForUriV2 did not return a payment transaction id: "
                f"keys={sorted(payload.keys()) if isinstance(payload, dict) else type(payload).__name__}"
            )
        return {
            "transaction_id": transaction_id,
            "cli_exit_code": proc.returncode,
            "prepare_seconds": elapsed,
        }

    def _wallet_transaction_state(self, transaction_id: str) -> dict[str, object]:
        proc = self._wallet(
            "transactions", "show", transaction_id, timeout=30
        )
        try:
            payload = json.loads(proc.stdout)
        except ValueError as exc:
            raise LabError("wallet transactions show did not return JSON") from exc
        if not isinstance(payload, dict):
            raise LabError("wallet transaction is not a JSON object")
        tx_state = payload.get("txState")
        state_dict = tx_state if isinstance(tx_state, dict) else {}
        info = payload.get("info")
        return {
            "type": payload.get("type"),
            "major": state_dict.get("major"),
            "minor": state_dict.get("minor"),
            "has_order_info": isinstance(info, dict)
            and isinstance(info.get("orderId"), str)
            and bool(info.get("orderId")),
            "has_contract_terms": isinstance(payload.get("contractTerms"), dict)
            and bool(payload.get("contractTerms")),
        }

    def _wallet_db_claim_evidence(
        self, order_id: str, *, db_path: Path | None = None
    ) -> dict[str, object]:
        import sqlite3

        conn = sqlite3.connect(str(db_path or self.wallet_db), timeout=10)
        try:
            rows = conn.execute(
                "SELECT proposal_id, purchase_status, length(merchant_pay_sig), "
                "timestamp_first_successful_pay, abort_reason, fail_reason, "
                "download, merchant_base_url "
                "FROM purchases WHERE order_id = ?",
                (order_id,),
            ).fetchall()
            if len(rows) != 1:
                raise LabError(
                    f"wallet DB has {len(rows)} purchase rows for the order, expected 1"
                )
            (
                proposal_id,
                status,
                sig_len,
                first_pay_ts,
                abort_reason_raw,
                fail_reason_raw,
                download_raw,
                stored_merchant,
            ) = rows[0]
            status_int = int(status)
            task_id = f"purchase:{proposal_id}"
            retry_row = conn.execute(
                "SELECT last_error, retry_info FROM operation_retries WHERE id = ?",
                (task_id,),
            ).fetchone()
            retry_last_error: Any = None
            retry_info: Any = None
            if retry_row is not None:
                if retry_row[0]:
                    try:
                        retry_last_error = json.loads(retry_row[0])
                    except ValueError:
                        retry_last_error = {"unparsed": True}
                if retry_row[1]:
                    try:
                        retry_info = json.loads(retry_row[1])
                    except ValueError:
                        retry_info = {"unparsed": True}
            error_summary = self._task_error_summary(retry_last_error)
            retry_counter = None
            first_try_present = False
            next_retry_present = False
            if isinstance(retry_info, dict):
                rc = retry_info.get("retryCounter")
                if isinstance(rc, int):
                    retry_counter = rc
                first_try_present = retry_info.get("firstTry") is not None
                next_retry_present = retry_info.get("nextRetry") is not None
            purchase_counts = conn.execute(
                "SELECT purchase_status, COUNT(*) FROM purchases GROUP BY purchase_status"
            ).fetchall()
            status_counts = {
                T03_PURCHASE_STATUS_NAMES.get(int(st), f"status_{int(st)}"): int(count)
                for st, count in purchase_counts
            }
            contract_terms_count = int(
                conn.execute("SELECT COUNT(*) FROM contract_terms").fetchone()[0]
            )
            purchase_total = int(
                conn.execute("SELECT COUNT(*) FROM purchases").fetchone()[0]
            )
            retry_total = int(
                conn.execute("SELECT COUNT(*) FROM operation_retries").fetchone()[0]
            )
            return {
                "purchase_row_count": 1,
                "purchase_status": status_int,
                "status_name": T03_PURCHASE_STATUS_NAMES.get(
                    status_int, f"status_{status_int}"
                ),
                "status_pending_downloading_proposal": status_int == 0x01000000,
                "status_pending_paying": status_int == 0x01000001,
                "status_suspended_paying": status_int == 0x01100001,
                "status_aborted_proposal_refused": status_int == 0x05030000,
                "status_failed_claim": status_int == 0x05010003,
                "status_done": status_int == 0x05000000,
                "merchant_pay_sig_present": isinstance(sig_len, int) and sig_len > 0,
                "timestamp_successful_pay_present": isinstance(first_pay_ts, int)
                and first_pay_ts > 0,
                "download_present": bool(download_raw),
                "abort_reason_present": bool(abort_reason_raw),
                "fail_reason_present": bool(fail_reason_raw),
                "stored_merchant_base_url_matches": (
                    str(stored_merchant or "") == MERCHANT_INSTANCE_URL
                ),
                "retry_row_present": retry_row is not None,
                "retry_last_error": error_summary,
                "retry_last_error_code": error_summary.get("code"),
                "retry_counter": retry_counter,
                "retry_first_try_present": first_try_present,
                "retry_next_retry_present": next_retry_present,
                "wallet_purchase_total_rows": purchase_total,
                "wallet_purchase_status_counts": status_counts,
                "wallet_contract_terms_row_count": contract_terms_count,
                "wallet_operation_retries_row_count": retry_total,
            }
        finally:
            conn.close()

    def _wallet_db_claim_evidence_snapshot(self, order_id: str) -> dict[str, object]:
        """Read committed DB evidence from a frozen SQLite file snapshot.

        Restarting wallet-serve with a PendingDownloadingProposal triggers
        wallet 1.6.46's leftover-claim cleanup, which would discard the very
        pending task T03 must abort.  SQLite's online backup can also restart
        indefinitely against the wallet's active retry loop, so briefly
        SIGSTOP the wallet process group, copy the DB plus WAL/SHM files, and
        resume before reading the snapshot.
        """
        snapshot_path = self.root / f"wallet-evidence-{order_id}.sqlite3"
        wallet_proc: subprocess.Popen[str] | None = None
        for name, proc, _ in reversed(self.procs):
            if name == "wallet-serve" and proc.poll() is None:
                wallet_proc = proc
                break
        if wallet_proc is None:
            raise LabError("wallet-serve process is not running for DB snapshot")
        paths: list[tuple[Path, Path]] = [
            (self.wallet_db, snapshot_path),
            (Path(f"{self.wallet_db}-wal"), Path(f"{snapshot_path}-wal")),
            (Path(f"{self.wallet_db}-shm"), Path(f"{snapshot_path}-shm")),
        ]
        stopped = False
        try:
            os.killpg(wallet_proc.pid, signal.SIGSTOP)
            stopped = True
            for source, target in paths:
                with contextlib.suppress(OSError):
                    target.unlink()
                if source.exists():
                    shutil.copyfile(source, target)
            os.killpg(wallet_proc.pid, signal.SIGCONT)
            stopped = False
            evidence = self._wallet_db_claim_evidence(
                order_id, db_path=snapshot_path
            )
            evidence["snapshot_read_while_wallet_running"] = True
            return evidence
        finally:
            if stopped:
                with contextlib.suppress(ProcessLookupError, PermissionError):
                    os.killpg(wallet_proc.pid, signal.SIGCONT)
            for _, target in paths:
                with contextlib.suppress(OSError):
                    target.unlink()

    def _wallet_db_claim_evidence_for_orders(
        self, orders: dict[str, str]
    ) -> dict[str, object]:
        """Read final per-order and aggregate DB evidence from a frozen snapshot.

        While T04 leaves several payment tasks pending, wallet-serve's retry
        loop can hold SQLite locks continuously.  Pause the wallet process
        group just long enough to copy the DB/WAL/SHM files, resume it, then
        read the consistent filesystem snapshot.
        """
        import sqlite3

        snapshot_path = self.root / "wallet-evidence-final.sqlite3"
        wallet_proc: subprocess.Popen[str] | None = None
        for name, proc, _ in reversed(self.procs):
            if name == "wallet-serve" and proc.poll() is None:
                wallet_proc = proc
                break
        if wallet_proc is None:
            raise LabError("wallet-serve process is not running for DB snapshot")
        paths: list[tuple[Path, Path]] = [
            (self.wallet_db, snapshot_path),
            (Path(f"{self.wallet_db}-wal"), Path(f"{snapshot_path}-wal")),
            (Path(f"{self.wallet_db}-shm"), Path(f"{snapshot_path}-shm")),
        ]
        stopped = False
        try:
            os.killpg(wallet_proc.pid, signal.SIGSTOP)
            stopped = True
            for source, target in paths:
                with contextlib.suppress(OSError):
                    target.unlink()
                if source.exists():
                    shutil.copyfile(source, target)
            os.killpg(wallet_proc.pid, signal.SIGCONT)
            stopped = False
            last_error = ""
            for _ in range(10):
                try:
                    evidence = {
                        label: self._wallet_db_claim_evidence(
                            order_id, db_path=snapshot_path
                        )
                        for label, order_id in orders.items()
                    }
                    conn = sqlite3.connect(str(snapshot_path), timeout=5)
                    try:
                        purchase_counts = conn.execute(
                            "SELECT purchase_status, COUNT(*) FROM purchases GROUP BY purchase_status"
                        ).fetchall()
                        status_counts = {
                            T03_PURCHASE_STATUS_NAMES.get(
                                int(st), f"status_{int(st)}"
                            ): int(count)
                            for st, count in purchase_counts
                        }
                        contract_terms_count = int(
                            conn.execute(
                                "SELECT COUNT(*) FROM contract_terms"
                            ).fetchone()[0]
                        )
                        retry_total = int(
                            conn.execute(
                                "SELECT COUNT(*) FROM operation_retries"
                            ).fetchone()[0]
                        )
                        purchase_total = int(
                            conn.execute(
                                "SELECT COUNT(*) FROM purchases"
                            ).fetchone()[0]
                        )
                    finally:
                        conn.close()
                    for entry in evidence.values():
                        entry["snapshot_read_while_wallet_running"] = True
                    return {
                        "orders": evidence,
                        "purchase_total_rows": purchase_total,
                        "purchase_status_counts": status_counts,
                        "done_purchase_count": status_counts.get("Done", 0),
                        "aborted_proposal_refused_count": status_counts.get(
                            "AbortedProposalRefused", 0
                        ),
                        "pending_downloading_count": status_counts.get(
                            "PendingDownloadingProposal", 0
                        ),
                        "failed_claim_count": status_counts.get("FailedClaim", 0),
                        "contract_terms_row_count": contract_terms_count,
                        "operation_retries_row_count": retry_total,
                    }
                except (sqlite3.Error, LabError) as exc:
                    last_error = _sanitize(str(exc))[:300]
                    time.sleep(0.5)
            raise LabError(f"could not read wallet claim evidence: {last_error}")
        finally:
            if stopped:
                with contextlib.suppress(ProcessLookupError, PermissionError):
                    os.killpg(wallet_proc.pid, signal.SIGCONT)
            for _, target in paths:
                with contextlib.suppress(OSError):
                    target.unlink()

    def _create_t03_order(self, *, amount: str = ORDER_AMOUNT) -> dict[str, Any]:
        product_request = {
            "product_id": PRODUCT_ID,
            "product_name": PRODUCT_NAME,
            "description": PRODUCT_DESCRIPTION,
            "quantity": PRODUCT_QUANTITY,
            "unit": PRODUCT_UNIT,
            "price": amount,
            "prices_are_net": True,
        }
        order_body = {
            "refund_delay": {"d_us": REFUND_DELAY_US},
            "order": {
                "amount": amount,
                "summary": ORDER_SUMMARY,
                "fulfillment_url": "taler://fulfillment-success/isoc-100mb",
                "products": [product_request],
            },
        }
        order_status, order_resp = self._http(
            "POST",
            f"{MERCHANT_URL}instances/default/private/orders",
            body=order_body,
            headers=self.merchant_bearer,
            expected=(200, 201),
        )
        order_id = ""
        if isinstance(order_resp, dict):
            order_id = str(order_resp.get("order_id") or "")
        if not order_id:
            raise LabError("T03 order creation returned no order_id")
        initial_status, initial_detail = self._private_order_detail(order_id)
        if initial_status != 200 or not isinstance(initial_detail, dict):
            raise LabError("T03 initial merchant private order detail is not a JSON object")
        initial_state = str(initial_detail.get("order_status") or "")
        if initial_state not in {"unpaid", "claimed"}:
            raise LabError(f"unexpected T03 initial merchant order status {initial_state!r}")
        pay_uri = str(initial_detail.get("taler_pay_uri") or "")
        if not pay_uri.startswith(
            f"taler://pay/{MERCHANT_HOST}:{TLS_PORT}/instances/default/{order_id}"
        ):
            raise LabError("T03 order detail did not return an expected local pay URI")
        initial_contract = (
            initial_detail.get("proto_contract_terms")
            or initial_detail.get("contract_terms")
        )
        product_evidence, _ = self._validate_merchant_contract(initial_contract, order_id, amount)
        unauth_initial_status, _ = self._private_order_detail(
            order_id, expected=(401, 403), authenticated=False
        )
        return {
            "order_id": order_id,
            "pay_uri": pay_uri,
            "order_create_http_status": order_status,
            "initial_order_status": initial_state,
            "order_detail_unauthorized_status": unauth_initial_status,
            "product": product_evidence,
            "order_amount": amount,
            "entitlement_bytes": PRODUCT_BYTES,
        }

    def _merchant_order_final_evidence(self, order_id: str) -> dict[str, object]:
        status, detail = self._private_order_detail(order_id, query="?transfer=YES")
        if status != 200 or not isinstance(detail, dict):
            raise LabError("T03 final merchant private order detail is not a JSON object")
        unauth_status, _ = self._private_order_detail(
            order_id,
            query="?transfer=YES",
            expected=(401, 403),
            authenticated=False,
        )
        order_status = str(detail.get("order_status") or "")
        deposit_total_raw = self._amount_str(detail.get("deposit_total"))
        deposit_total_zero = deposit_total_raw in {"", f"{TEST_CURRENCY}:0"}
        deposit_total = (
            deposit_total_raw if deposit_total_raw else f"{TEST_CURRENCY}:0"
        )
        last_payment = detail.get("last_payment")
        has_last_payment = isinstance(last_payment, dict) and bool(last_payment)
        wired = detail.get("wired") is True
        refunded = detail.get("refunded") is True
        completed_payment_absent = (
            order_status not in {"paid"}
            and not has_last_payment
            and deposit_total_zero
            and not wired
            and not refunded
        )
        return {
            "order_status": order_status,
            "deposit_total": deposit_total,
            "deposit_total_raw": deposit_total_raw,
            "last_payment_present": has_last_payment,
            "wired": wired,
            "refunded": refunded,
            "order_detail_unauthorized_status": unauth_status,
            "completed_payment_absent": completed_payment_absent,
        }

    def _merchant_private_orders_summary(self) -> dict[str, object]:
        status, body = self._http(
            "GET",
            f"{MERCHANT_URL}instances/default/private/orders?limit=100",
            headers=self.merchant_bearer,
            expected=(200,),
            timeout=30,
        )
        if status != 200 or not isinstance(body, dict):
            raise LabError("merchant private orders list is not a JSON object")
        orders = body.get("orders")
        if not isinstance(orders, list):
            raise LabError("merchant private orders list has no orders list")
        statuses: dict[str, int] = {}
        list_paid_flags: dict[str, int] = {}
        for item in orders:
            if not isinstance(item, dict):
                continue
            # The list endpoint exposes paid/wired booleans, not the detailed
            # order_status string.  Read the seller-only detail for the status
            # and retain the list's paid flag for a cross-check.
            order_id = str(item.get("order_id") or "")
            value = "unknown"
            if order_id:
                detail_status, detail = self._private_order_detail(order_id)
                if detail_status == 200 and isinstance(detail, dict):
                    value = str(detail.get("order_status") or "unknown")
            statuses[value] = statuses.get(value, 0) + 1
            paid_flag = item.get("paid")
            flag_key = (
                "true" if paid_flag is True else "false" if paid_flag is False else "missing"
            )
            list_paid_flags[flag_key] = list_paid_flags.get(flag_key, 0) + 1
        return {
            "order_count": len(orders),
            "order_status_counts": statuses,
            "paid_order_count": statuses.get("paid", 0),
            "claimed_order_count": statuses.get("claimed", 0),
            "list_paid_flag_counts": list_paid_flags,
        }

    def _buyer_probe_control(
        self, name: str, expected: str
    ) -> dict[str, object]:
        spec = {
            "name": name,
            "actor": "buyer",
            "kind": "https",
            "hostname": MERCHANT_HOST,
            "address": MERCHANT_IP,
            "port": TLS_PORT,
            "server_hostname": MERCHANT_HOST,
            "http_path": "/config",
            "expected": expected,
        }
        payload = self._run_actor_probes(
            "buyer",
            [spec],
            lookup_hosts=[BANK_HOST, EXCHANGE_HOST, MERCHANT_HOST],
        )
        probes = self._assert_probe_expectations(payload, "buyer")
        return probes[0] if probes else {}

    def _wallet_transactions_claim_summary(
        self,
        order_labels: dict[str, str],
        *,
        transaction_labels: dict[str, str] | None = None,
    ) -> dict[str, object]:
        proc = self._wallet("transactions", "--json", timeout=20)
        try:
            payload = json.loads(proc.stdout)
        except ValueError as exc:
            raise LabError("wallet transactions did not return JSON") from exc
        txs = payload.get("transactions") if isinstance(payload, dict) else None
        if not isinstance(txs, list):
            raise LabError("wallet transactions payload has no transaction list")
        withdrawal_done = 0
        payment_done = 0
        payment_pending = 0
        payment_suspended = 0
        payment_aborted = 0
        payment_aborted_refused = 0
        payment_total = 0
        matched: dict[str, dict[str, object]] = {}
        for label, order_id in order_labels.items():
            matched[label] = {
                "present": False,
                "transaction_count": 0,
                "major": None,
                "minor": None,
            }
        for tx in txs:
            if not isinstance(tx, dict):
                continue
            tx_type = str(tx.get("type") or "")
            state = tx.get("txState")
            state_dict = state if isinstance(state, dict) else {}
            major = state_dict.get("major")
            minor = state_dict.get("minor")
            info = tx.get("info")
            if tx_type == "withdrawal" and major == "done":
                withdrawal_done += 1
            if tx_type == "payment":
                payment_total += 1
                if major == "done":
                    payment_done += 1
                if major == "pending":
                    payment_pending += 1
                if major == "suspended":
                    payment_suspended += 1
                if major == "aborted":
                    payment_aborted += 1
                    if minor == "refused":
                        payment_aborted_refused += 1
                tx_id = str(tx.get("transactionId") or "")
                matched_label = (
                    transaction_labels.get(tx_id)
                    if isinstance(transaction_labels, dict)
                    else None
                )
                if matched_label is None and isinstance(info, dict):
                    tx_order = str(info.get("orderId") or "")
                    for label, order_id in order_labels.items():
                        if tx_order == order_id:
                            matched_label = label
                            break
                if matched_label in matched:
                    entry = matched[matched_label]
                    entry["present"] = True
                    entry["transaction_count"] = int(entry["transaction_count"]) + 1
                    entry["major"] = major
                    entry["minor"] = minor
        return {
            "withdrawal_done_count": withdrawal_done,
            "payment_transaction_count": payment_total,
            "pending_payment_count": payment_pending,
            "suspended_payment_count": payment_suspended,
            "done_payment_count": payment_done,
            "aborted_payment_count": payment_aborted,
            "aborted_refused_payment_count": payment_aborted_refused,
            "orders": matched,
        }

    def _wait_for_claim_retry(
        self,
        transaction_id: str,
        *,
        label: str,
        target_retry_counter: int,
        max_wait_seconds: float,
        poll_interval: float,
        started_monotonic: float,
        timeline_origin_monotonic: float,
    ) -> dict[str, object]:
        timeline: list[dict[str, object]] = []
        last_signature: tuple[object, ...] | None = None
        sample_count = 0
        deadline = started_monotonic + max_wait_seconds
        final_snapshot: dict[str, object] = {}
        while True:
            snapshot = self._wallet_task_snapshot(transaction_id)
            sample_count += 1
            final_snapshot = snapshot
            elapsed = round(time.monotonic() - timeline_origin_monotonic, 3)
            error = snapshot.get("last_error")
            error_dict = error if isinstance(error, dict) else {}
            counter = snapshot.get("retry_counter")
            signature = (
                snapshot.get("task_present"),
                counter,
                error_dict.get("present"),
                error_dict.get("code"),
            )
            if signature != last_signature:
                timeline.append(
                    {
                        "elapsed_seconds": elapsed,
                        "event": "wallet_claim_task_state",
                        "task_present": snapshot.get("task_present"),
                        "retry_counter": counter,
                        "last_error_present": error_dict.get("present"),
                        "last_error_code": error_dict.get("code"),
                        "last_error_label": error_dict.get("label"),
                        "next_retry_offset_ms": snapshot.get("next_retry_offset_ms"),
                    }
                )
                last_signature = signature
            if snapshot.get("task_present") is not True:
                raise LabError(
                    f"T03 {label} wallet claim task disappeared before retry target: "
                    f"{snapshot!r}"
                )
            if (
                error_dict.get("present") is True
                and isinstance(counter, int)
                and counter >= target_retry_counter
            ):
                break
            if time.monotonic() >= deadline:
                raise LabError(
                    f"T03 {label} wallet claim did not reach bounded retry evidence "
                    f"target={target_retry_counter} within {max_wait_seconds:g}s: "
                    f"{snapshot!r}; timeline={timeline!r}"
                )
            time.sleep(min(poll_interval, max(0.05, deadline - time.monotonic())))
        elapsed_total = round(time.monotonic() - started_monotonic, 3)
        return {
            "task_snapshot": final_snapshot,
            "sample_count": sample_count,
            "observation_seconds": elapsed_total,
            "max_wait_seconds": max_wait_seconds,
            "target_retry_counter": target_retry_counter,
            "timeline": timeline,
            "bounded": elapsed_total <= max_wait_seconds + 5.0,
        }

    def _abort_claim_transaction(
        self, transaction_id: str, *, label: str
    ) -> dict[str, object]:
        before = self._wallet_transaction_state(transaction_id)
        abort_proc = self._wallet(
            "transactions", "abort", transaction_id, timeout=30
        )
        deadline = time.monotonic() + 10.0
        after: dict[str, object] = {}
        task_after: dict[str, object] = {}
        while time.monotonic() < deadline:
            after = self._wallet_transaction_state(transaction_id)
            task_after = self._wallet_task_snapshot(transaction_id)
            if (
                after.get("major") == "aborted"
                and after.get("minor") == "refused"
                and task_after.get("task_present") is False
                and task_after.get("matching_task_count") == 0
            ):
                break
            time.sleep(0.25)
        if not (
            after.get("major") == "aborted"
            and after.get("minor") == "refused"
            and task_after.get("task_present") is False
            and task_after.get("matching_task_count") == 0
        ):
            raise LabError(
                f"T03 {label} abort did not reach a clean aborted state: "
                f"after={after!r} task={task_after!r}"
            )
        return {
            "abort_exit_code": abort_proc.returncode,
            "state_before": before,
            "state_after": after,
            "task_after": task_after,
        }

    def _nginx_request_counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for host in (BANK_HOST, EXCHANGE_HOST, MERCHANT_HOST):
            path = self.root / f"nginx-access-{host}.log"
            counts[host] = (
                len(path.read_text(errors="replace").splitlines())
                if path.exists()
                else 0
            )
        return counts

    def _merchant_tree_ownership_evidence(self) -> dict[str, object]:
        paths = {
            "config": self.merchant_conf,
            "home": self.root / "talerhome-merchant",
            "runtime": self.root / "run-merchant",
        }
        entries: dict[str, dict[str, object]] = {}
        for label, path in paths.items():
            if not path.exists():
                entries[label] = {"present": False}
                continue
            stat = path.stat()
            dirs = [path, *path.rglob("*")] if path.is_dir() else [path]
            owners_ok = True
            permissions_ok = True
            for item in dirs:
                if item.is_symlink():
                    continue
                st = item.stat()
                if st.st_uid != SELLER_UID:
                    owners_ok = False
                if st.st_mode & 0o077:
                    permissions_ok = False
            entries[label] = {
                "present": True,
                "owner_uid": stat.st_uid,
                "mode": oct(stat.st_mode & 0o777),
                "tree_owner_matches_seller": owners_ok,
                "tree_has_no_group_or_other_access": permissions_ok,
            }
        return {
            "entries": entries,
            "tree_owned_by_seller": all(
                bool(item.get("present"))
                and bool(item.get("tree_owner_matches_seller"))
                and bool(item.get("tree_has_no_group_or_other_access"))
                for item in entries.values()
            ),
        }

    def collect_actor_evidence(self) -> dict[str, object]:
        role_evidence = self._seller_database_role_evidence()
        tree_evidence = self._merchant_tree_ownership_evidence()
        httpd_identity = self._process_identity("merchant-httpd")
        keyupdate_identity = self._process_identity("merchant-keyupdate")
        wallet_identity = self._wallet_process_identity()
        return {
            "os_users": list(getattr(self, "actor_os_users", [])),
            "seller_database_role": role_evidence,
            "merchant_tree": tree_evidence,
            "merchant_httpd_process_identity": httpd_identity,
            "merchant_keyupdate_process_identity": keyupdate_identity,
            "wallet_process_identity": wallet_identity,
        }

    @staticmethod
    def _terminate_popen(
        proc: subprocess.Popen[str], *, timeout: float = 2.0
    ) -> dict[str, object]:
        sent_sigterm = False
        sent_sigkill = False
        if proc.poll() is None:
            sent_sigterm = True
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(proc.pid, signal.SIGTERM)
            try:
                proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                sent_sigkill = True
                with contextlib.suppress(ProcessLookupError, PermissionError):
                    os.killpg(proc.pid, signal.SIGKILL)
                with contextlib.suppress(subprocess.TimeoutExpired):
                    proc.wait(timeout=timeout)
        return {
            "sent_sigterm": sent_sigterm,
            "sent_sigkill": sent_sigkill,
            "exit_code": proc.poll(),
        }

    @staticmethod
    def _parse_confirm_pay_output(text: str) -> dict[str, object]:
        summary: dict[str, object] = {
            "response_present": False,
            "response_type": None,
            "result_type": None,
            "last_error_code": None,
            "last_error_http": None,
            "last_error_hint": None,
            "merchant_error_code": None,
            "merchant_error_hint": None,
            "request_method": None,
            "has_request_url": False,
        }
        try:
            payload = json.loads(text.strip())
        except ValueError:
            return summary
        if not isinstance(payload, dict):
            return summary
        summary["response_present"] = True
        summary["response_type"] = payload.get("type")
        # The wallet CLI can return either a top-level API error response
        # ({"type": "error", "error": {...}}) or a pending result carrying a
        # `lastError` detail.  Summarize both shapes with sanitized fields
        # only; never copy raw URLs, request ids or detail maps.
        top_error = payload.get("error")
        if payload.get("type") == "error" and isinstance(top_error, dict):
            summary["result_type"] = "error"
            code = top_error.get("code")
            summary["last_error_code"] = code if isinstance(code, int) else None
            http_status = top_error.get("httpStatusCode")
            summary["last_error_http"] = (
                http_status if isinstance(http_status, int) else None
            )
            hint = top_error.get("hint")
            if isinstance(hint, str) and hint:
                summary["last_error_hint"] = _sanitize(hint)[:200]
            error_response = top_error.get("errorResponse")
            if isinstance(error_response, dict):
                merchant_code = error_response.get("code")
                summary["merchant_error_code"] = (
                    merchant_code if isinstance(merchant_code, int) else None
                )
                merchant_hint = error_response.get("hint")
                if isinstance(merchant_hint, str) and merchant_hint:
                    summary["merchant_error_hint"] = _sanitize(merchant_hint)[:200]
            request_method = top_error.get("requestMethod")
            summary["request_method"] = (
                request_method if isinstance(request_method, str) else None
            )
            summary["has_request_url"] = bool(top_error.get("requestUrl"))
            return summary
        result = payload.get("result")
        if not isinstance(result, dict):
            return summary
        summary["result_type"] = result.get("type")
        last_error = result.get("lastError")
        if not isinstance(last_error, dict):
            return summary
        code = last_error.get("code")
        summary["last_error_code"] = code if isinstance(code, int) else None
        http_status = last_error.get("httpStatusCode")
        summary["last_error_http"] = (
            http_status if isinstance(http_status, int) else None
        )
        hint = last_error.get("hint")
        if isinstance(hint, str) and hint:
            summary["last_error_hint"] = _sanitize(hint)[:200]
        error_response = last_error.get("errorResponse")
        if isinstance(error_response, dict):
            merchant_code = error_response.get("code")
            summary["merchant_error_code"] = (
                merchant_code if isinstance(merchant_code, int) else None
            )
            merchant_hint = error_response.get("hint")
            if isinstance(merchant_hint, str) and merchant_hint:
                summary["merchant_error_hint"] = _sanitize(merchant_hint)[:200]
        request_method = last_error.get("requestMethod")
        summary["request_method"] = (
            request_method if isinstance(request_method, str) else None
        )
        summary["has_request_url"] = bool(last_error.get("requestUrl"))
        return summary

    def _wait_wallet_task_and_state(
        self, transaction_id: str, *, timeout: float = 4.0
    ) -> tuple[dict[str, object], dict[str, object]]:
        deadline = time.monotonic() + timeout
        last_error: Exception | None = None
        task: dict[str, object] = {}
        state: dict[str, object] = {}
        while True:
            try:
                task = self._wallet_task_snapshot(transaction_id)
                state = self._wallet_transaction_state(transaction_id)
                error = task.get("last_error")
                if (
                    task.get("task_present") is True
                    and isinstance(error, dict)
                    and error.get("present") is True
                ):
                    return task, state
                if time.monotonic() >= deadline:
                    return task, state
            except LabError as exc:
                last_error = exc
                if time.monotonic() >= deadline:
                    raise last_error
            time.sleep(0.25)

    def _observe_pending_payment(
        self,
        *,
        transaction_id: str,
        order_id: str,
        label: str,
        timeline: list[dict[str, object]],
        origin_monotonic: float,
    ) -> dict[str, object]:
        pay_log_before = self._merchant_pay_log_stats()
        nft_before = self._nft_chain_snapshot()
        balance_before = self._wallet_balance()
        request_path = self.buyer_home / f"t04-{label}-confirm.json"
        log_path = self.root / f"wallet-confirm-{label}.log"
        self._write(
            request_path, json.dumps({"transactionId": transaction_id}), mode=0o600
        )
        os.chown(request_path, BUYER_UID, BUYER_UID)
        log_handle = log_path.open("w")
        log_path.chmod(0o600)
        self._log_handles.append(log_handle)
        started = time.monotonic()
        deadline = started + T04_OBSERVATION_MAX_WAIT_SECONDS
        proc = subprocess.Popen(
            self._actor_command(
                BUYER_UID,
                [
                    "taler-wallet-cli",
                    f"--wallet-connection={self.wallet_sock}",
                    "advanced",
                    "api",
                    "confirmPay",
                    f"@{request_path}",
                ],
            ),
            stdout=log_handle,
            stderr=subprocess.STDOUT,
            text=True,
            env=self.wallet_env,
            start_new_session=True,
        )
        self.procs.append((f"wallet-confirm-{label}", proc, str(log_path)))
        deadline_hit = False
        last_signature: tuple[object, ...] | None = None
        while True:
            if proc.poll() is not None:
                break
            now = time.monotonic()
            try:
                status, detail = self._private_order_detail(
                    order_id, query="?transfer=YES"
                )
                if status == 200 and isinstance(detail, dict):
                    order_status = str(detail.get("order_status") or "")
                    last_payment = detail.get("last_payment")
                    deposit_raw = self._amount_str(detail.get("deposit_total"))
                    pay_stats = self._merchant_pay_log_stats()
                    signature = (
                        order_status,
                        isinstance(last_payment, dict) and bool(last_payment),
                        deposit_raw,
                        pay_stats.get("pay_statuses"),
                    )
                    if signature != last_signature:
                        timeline.append(
                            {
                                "elapsed_seconds": round(
                                    now - origin_monotonic, 3
                                ),
                                "phase": label,
                                "event": "wallet_confirm_pay_merchant_state",
                                "order_status": order_status,
                                "last_payment_present": signature[1],
                                "deposit_total": deposit_raw or f"{TEST_CURRENCY}:0",
                                "merchant_pay_statuses": pay_stats.get(
                                    "pay_statuses"
                                ),
                            }
                        )
                        last_signature = signature
                    if order_status == "paid" or signature[1] or (
                        deposit_raw and deposit_raw != f"{TEST_CURRENCY}:0"
                    ):
                        raise LabError(
                            f"T04 {label} observed premature merchant payment/authorization: "
                            f"status={order_status!r} last_payment={signature[1]!r} "
                            f"deposit_total={deposit_raw!r}"
                        )
            except LabError as exc:
                if "premature merchant payment" in str(exc):
                    raise
            if now >= deadline:
                deadline_hit = True
                break
            time.sleep(0.25)
        terminated = False
        termination: dict[str, object] = {}
        if proc.poll() is None:
            termination = self._terminate_popen(proc, timeout=2.0)
            terminated = True
        exit_observed = proc.poll() is not None and not terminated
        cli_exit_code = proc.poll()
        # This is the bounded waiting period for confirmPay; the subsequent
        # read-only evidence snapshots (task/balance/merchant/DB/nginx/nft) are
        # collected after the observation window closes.
        observation_seconds = round(time.monotonic() - started, 3)
        with contextlib.suppress(OSError):
            request_path.unlink()
        try:
            confirm_text = log_path.read_text(errors="replace")
        except OSError:
            confirm_text = ""
        confirm_summary = self._parse_confirm_pay_output(confirm_text)
        confirm_summary.update(
            {
                "cli_exit_observed": exit_observed,
                "cli_terminated_after_bound": terminated,
                "cli_exit_code": cli_exit_code,
                "termination": termination,
                "deadline_hit": deadline_hit,
            }
        )
        final_task, final_state = self._wait_wallet_task_and_state(
            transaction_id, timeout=3.0
        )
        balance_after = self._wallet_balance()
        merchant_detail = self._merchant_order_final_evidence(order_id)
        db_pending = self._wallet_db_claim_evidence_snapshot(order_id)
        pay_log_after = self._merchant_pay_log_stats()
        pay_delta = self._merchant_pay_log_delta(pay_log_before, pay_log_after)
        nft_after = self._nft_chain_snapshot()
        rule_delta = self._rule_counter_delta(
            nft_before.get("rule_counters"), nft_after.get("rule_counters")
        )
        bounded = (
            0 < T04_OBSERVATION_MAX_WAIT_SECONDS <= 90.0
            and observation_seconds <= T04_OBSERVATION_MAX_WAIT_SECONDS + 5.0
        )
        return {
            "label": label,
            "bounded": bounded,
            "max_wait_seconds": T04_OBSERVATION_MAX_WAIT_SECONDS,
            "observation_seconds": observation_seconds,
            "deadline_hit": deadline_hit,
            "wallet_balance_before_attempt": balance_before,
            "wallet_balance_after_attempt": balance_after,
            "confirm_pay": confirm_summary,
            "task_snapshot": final_task,
            "transaction_state": final_state,
            "merchant_private_while_pending": merchant_detail,
            "wallet_db_pending": db_pending,
            "merchant_pay_log": {
                "before": pay_log_before,
                "after": pay_log_after,
                "delta": pay_delta,
            },
            "nft_rule_counter_delta": rule_delta,
        }

    def run_merchant_exchange_denied(
        self,
        *,
        wallet: dict[str, Any],
        capture: dict[str, Any] | None = None,
    ) -> dict[str, object]:
        if wallet.get("balance_available") != f"{TEST_CURRENCY}:3":
            raise LabError(
                "T04 wallet was not prefunded to TESTKUDOS:3 before restriction: "
                f"{wallet.get('balance_available')!r}"
            )
        timeline: list[dict[str, object]] = []
        origin = time.monotonic()

        def event(phase: str, name: str, **fields: object) -> None:
            entry: dict[str, object] = {
                "elapsed_seconds": round(time.monotonic() - origin, 3),
                "phase": phase,
                "event": name,
            }
            entry.update(fields)
            timeline.append(entry)

        lookup_hosts = [BANK_HOST, EXCHANGE_HOST, MERCHANT_HOST]
        wallet_before = self._wallet_balance()
        if (
            wallet_before.get("available") != f"{TEST_CURRENCY}:3"
            or wallet_before.get("pending_incoming") != f"{TEST_CURRENCY}:0"
            or wallet_before.get("pending_outgoing") != f"{TEST_CURRENCY}:0"
        ):
            raise LabError(f"T04 wallet baseline is not prefunded/clean: {wallet_before!r}")
        pre_transfer_count, _ = self._merchant_wire_transfers()
        pre_bank_credit = self._bank_credit_history()
        if (
            pre_transfer_count != 0
            or pre_bank_credit.get("exchange_credit_count") != 0
        ):
            raise LabError(
                "T04 baseline merchant transfers/bank credits are not zero: "
                f"transfers={pre_transfer_count!r} bank={pre_bank_credit!r}"
            )

        def exchange_https(name: str, actor: str, address: str, expected: str) -> dict[str, object]:
            return {
                "name": name,
                "actor": actor,
                "kind": "https",
                "hostname": EXCHANGE_HOST,
                "address": address,
                "port": TLS_PORT,
                "server_hostname": EXCHANGE_HOST,
                "http_path": "/config",
                "expected": expected,
            }

        pre_seller_specs = [
            exchange_https("seller_exchange_https_ipv4", "seller", EXCHANGE_IP, "allowed"),
            exchange_https("seller_exchange_https_ipv6", "seller", "::1", "allowed"),
        ]
        pre_buyer_specs = [
            exchange_https("buyer_exchange_https_ipv4", "buyer", EXCHANGE_IP, "allowed"),
            exchange_https("buyer_exchange_https_ipv6", "buyer", "::1", "allowed"),
            {
                "name": "buyer_bank_https_ipv4",
                "actor": "buyer",
                "kind": "https",
                "hostname": BANK_HOST,
                "address": BANK_IP,
                "port": TLS_PORT,
                "server_hostname": BANK_HOST,
                "http_path": "/config",
                "expected": "allowed",
            },
            {
                "name": "buyer_merchant_https_ipv4",
                "actor": "buyer",
                "kind": "https",
                "hostname": MERCHANT_HOST,
                "address": MERCHANT_IP,
                "port": TLS_PORT,
                "server_hostname": MERCHANT_HOST,
                "http_path": "/config",
                "expected": "allowed",
            },
        ]
        pre_nginx_before = self._nginx_config_counts()
        pre_seller_payload = self._run_actor_probes(
            "seller", pre_seller_specs, lookup_hosts=lookup_hosts
        )
        pre_seller_probes = self._assert_probe_expectations(pre_seller_payload, "seller")
        pre_buyer_payload = self._run_actor_probes(
            "buyer", pre_buyer_specs, lookup_hosts=lookup_hosts
        )
        pre_buyer_probes = self._assert_probe_expectations(pre_buyer_payload, "buyer")
        pre_nginx_after = self._nginx_config_counts()
        seller_identity_status = pre_seller_payload.get("status") or {}
        buyer_identity_status = pre_buyer_payload.get("status") or {}

        def probes_all_allowed(probes: list[dict[str, object]]) -> bool:
            return bool(probes) and all(
                probe.get("status") == "allowed"
                and probe.get("tls_verified") is True
                and probe.get("tls_verified_without_insecure_flags") is True
                and probe.get("http_status") == 200
                and probe.get("response_json_currency") == TEST_CURRENCY
                for probe in probes
            )

        pre_ok = (
            probes_all_allowed(pre_seller_probes)
            and probes_all_allowed(pre_buyer_probes)
            and pre_nginx_after.get(EXCHANGE_HOST, 0) >= pre_nginx_before.get(EXCHANGE_HOST, 0) + 4
            and pre_nginx_after.get(MERCHANT_HOST, 0) > pre_nginx_before.get(MERCHANT_HOST, 0)
            and pre_nginx_after.get(BANK_HOST, 0) > pre_nginx_before.get(BANK_HOST, 0)
        )
        if not pre_ok:
            raise LabError(
                "T04 pre-denial seller/buyer online TLS controls failed: "
                f"seller={pre_seller_probes!r} buyer={pre_buyer_probes!r} "
                f"nginx_before={pre_nginx_before!r} nginx_after={pre_nginx_after!r}"
            )
        event(
            "pre_denial",
            "pre_denial_seller_exchange_and_buyer_online_controls_passed",
            seller_probe_count=len(pre_seller_probes),
            buyer_probe_count=len(pre_buyer_probes),
            nginx_exchange_delta=pre_nginx_after.get(EXCHANGE_HOST, 0)
            - pre_nginx_before.get(EXCHANGE_HOST, 0),
        )

        # --------------------------------------------------- Scenario 1: seller exchange denied, buyer online
        s1_rules = self.apply_t04_restriction(buyer_restricted=False, name="t04-s1.nft")
        s1_rules_text = str(s1_rules.get("text") or "")
        s1_rule_counters_before_seller = s1_rules.get("rule_counters")
        restart_s1 = self._restart_merchant_backends_as_seller()
        httpd_restart_identity = restart_s1.get("merchant_httpd_process_identity")
        keyupdate_restart_identity = restart_s1.get("merchant_keyupdate_process_identity")
        restart_s1_ok = (
            restart_s1.get("config_http_status") == 200
            and restart_s1.get("config_currency") == TEST_CURRENCY
            and isinstance(httpd_restart_identity, dict)
            and httpd_restart_identity.get("running") is True
            and httpd_restart_identity.get("real_uid") == SELLER_UID
            and httpd_restart_identity.get("effective_uid") == SELLER_UID
            and httpd_restart_identity.get("cap_eff") == "0000000000000000"
            and httpd_restart_identity.get("no_new_privs") == 1
            and isinstance(keyupdate_restart_identity, dict)
            and keyupdate_restart_identity.get("running") is True
            and keyupdate_restart_identity.get("real_uid") == SELLER_UID
            and keyupdate_restart_identity.get("effective_uid") == SELLER_UID
            and keyupdate_restart_identity.get("cap_eff") == "0000000000000000"
            and keyupdate_restart_identity.get("no_new_privs") == 1
        )
        if not restart_s1_ok:
            raise LabError(
                f"T04 Scenario 1 merchant restart under seller UID failed: {restart_s1!r}"
            )
        event(
            "scenario_1",
            "seller_exchange_denial_installed_and_merchant_restarted_as_seller",
            merchant_httpd_uid=httpd_restart_identity.get("effective_uid")
            if isinstance(httpd_restart_identity, dict)
            else None,
            merchant_keyupdate_uid=keyupdate_restart_identity.get("effective_uid")
            if isinstance(keyupdate_restart_identity, dict)
            else None,
        )

        s1_nginx_before_denied = self._nginx_config_counts()
        s1_total_before_denied = self._nginx_request_counts()
        s1_seller_denied_specs = [
            exchange_https("seller_exchange_https_ipv4", "seller", EXCHANGE_IP, "denied"),
            exchange_https("seller_exchange_https_ipv6", "seller", "::1", "denied"),
            {
                "name": "seller_exchange_backend_8081",
                "actor": "seller",
                "kind": "tcp",
                "address": "127.0.0.1",
                "port": EXCHANGE_PORT,
                "expected": "denied",
            },
        ]
        s1_seller_denied_payload = self._run_actor_probes(
            "seller", s1_seller_denied_specs, lookup_hosts=lookup_hosts
        )
        s1_seller_denied_probes = self._assert_probe_expectations(
            s1_seller_denied_payload, "seller"
        )
        s1_nginx_after_denied = self._nginx_config_counts()
        s1_total_after_denied = self._nginx_request_counts()
        s1_after_seller_probe = self._nft_chain_snapshot()
        s1_seller_probe_delta = self._rule_counter_delta(
            s1_rule_counters_before_seller, s1_after_seller_probe.get("rule_counters")
        )
        seller_probe_ok = (
            all(
                probe.get("status") == "blocked"
                and probe.get("result_class") in {"timeout", "network_denied"}
                and probe.get("exchange_config_reached") is not True
                for probe in s1_seller_denied_probes
            )
            and all(
                int(
                    (s1_seller_probe_delta.get(key) or {}).get("packets_delta", 0)
                )
                >= 1
                for key in T04_NFT_SELLER_RULE_KEYS
            )
            and s1_nginx_after_denied == s1_nginx_before_denied
        )
        if not seller_probe_ok:
            raise LabError(
                "T04 Scenario 1 seller exchange denial probes/counters failed: "
                f"probes={s1_seller_denied_probes!r} delta={s1_seller_probe_delta!r} "
                f"nginx={s1_nginx_before_denied!r}->{s1_nginx_after_denied!r} "
                f"total={s1_total_before_denied!r}->{s1_total_after_denied!r}"
            )

        s1_buyer_online_specs = [
            exchange_https("buyer_exchange_https_ipv4", "buyer", EXCHANGE_IP, "allowed"),
            exchange_https("buyer_exchange_https_ipv6", "buyer", "::1", "allowed"),
            {
                "name": "buyer_bank_https_ipv4",
                "actor": "buyer",
                "kind": "https",
                "hostname": BANK_HOST,
                "address": BANK_IP,
                "port": TLS_PORT,
                "server_hostname": BANK_HOST,
                "http_path": "/config",
                "expected": "allowed",
            },
            {
                "name": "buyer_merchant_https_ipv4",
                "actor": "buyer",
                "kind": "https",
                "hostname": MERCHANT_HOST,
                "address": MERCHANT_IP,
                "port": TLS_PORT,
                "server_hostname": MERCHANT_HOST,
                "http_path": "/config",
                "expected": "allowed",
            },
        ]
        s1_buyer_nginx_before = self._nginx_config_counts()
        s1_buyer_payload = self._run_actor_probes(
            "buyer", s1_buyer_online_specs, lookup_hosts=lookup_hosts
        )
        s1_buyer_probes = self._assert_probe_expectations(s1_buyer_payload, "buyer")
        s1_buyer_nginx_after = self._nginx_config_counts()
        s1_buyer_online_ok = (
            probes_all_allowed(s1_buyer_probes)
            and s1_buyer_nginx_after.get(EXCHANGE_HOST, 0)
            > s1_buyer_nginx_before.get(EXCHANGE_HOST, 0)
            and s1_buyer_nginx_after.get(BANK_HOST, 0)
            > s1_buyer_nginx_before.get(BANK_HOST, 0)
            and s1_buyer_nginx_after.get(MERCHANT_HOST, 0)
            > s1_buyer_nginx_before.get(MERCHANT_HOST, 0)
        )
        if not s1_buyer_online_ok:
            raise LabError(
                "T04 Scenario 1 buyer-online controls failed while seller denied: "
                f"probes={s1_buyer_probes!r} nginx_before={s1_buyer_nginx_before!r} "
                f"nginx_after={s1_buyer_nginx_after!r}"
            )
        event(
            "scenario_1",
            "seller_denied_probes_blocked_and_buyer_online_verified",
            seller_denied_probe_count=len(s1_seller_denied_probes),
            buyer_online_probe_count=len(s1_buyer_probes),
            seller_ipv4_drop_packets=(s1_seller_probe_delta.get("seller_exchange_drop_ipv4") or {}).get("packets_delta"),
            seller_ipv6_drop_packets=(s1_seller_probe_delta.get("seller_exchange_drop_ipv6") or {}).get("packets_delta"),
            seller_backend_drop_packets=(s1_seller_probe_delta.get("seller_exchange_drop_loopback_backend") or {}).get("packets_delta"),
        )

        order_s1 = self._create_t03_order()
        order_s1_id = str(order_s1["order_id"])
        order_s1_pay_uri = str(order_s1["pay_uri"])
        event(
            "scenario_1",
            "scenario_1_order_created_while_merchant_reachable",
            initial_order_status=order_s1.get("initial_order_status"),
            order_create_http_status=order_s1.get("order_create_http_status"),
        )
        s1_balance_before_attempt = self._wallet_balance()
        s1_claim_before = self._nginx_merchant_claim_stats()
        prepare_s1 = self._wallet_prepare_claim(order_s1_pay_uri, "t04-s1")
        tx_s1 = str(prepare_s1["transaction_id"])
        if capture is not None:
            capture["scenario_1"] = {
                "order_id": order_s1_id,
                "transaction_id": tx_s1,
            }
        s1_claim_after = self._wait_merchant_claim_increase(s1_claim_before)
        s1_detail_after_prepare = self._merchant_order_final_evidence(order_s1_id)
        s1_claim_ok = (
            tx_s1.startswith("txn:payment:")
            and prepare_s1.get("cli_exit_code") == 0
            and int(s1_claim_after.get("claim_requests") or 0)
            > int(s1_claim_before.get("claim_requests") or 0)
            and s1_detail_after_prepare.get("order_status") == "claimed"
            and s1_detail_after_prepare.get("completed_payment_absent") is True
        )
        if not s1_claim_ok:
            raise LabError(
                "T04 Scenario 1 wallet claim/prepare failed: "
                f"prepare={prepare_s1!r} claim={s1_claim_before!r}->{s1_claim_after!r} "
                f"detail={s1_detail_after_prepare!r}"
            )
        event(
            "scenario_1",
            "scenario_1_wallet_claim_prepared",
            prepare_seconds=prepare_s1.get("prepare_seconds"),
            claim_requests_delta=int(s1_claim_after.get("claim_requests") or 0)
            - int(s1_claim_before.get("claim_requests") or 0),
            order_status=s1_detail_after_prepare.get("order_status"),
        )
        obs_s1 = self._observe_pending_payment(
            transaction_id=tx_s1,
            order_id=order_s1_id,
            label="t04-s1",
            timeline=timeline,
            origin_monotonic=origin,
        )
        s1_task = obs_s1["task_snapshot"]
        s1_state = obs_s1["transaction_state"]
        s1_detail = obs_s1["merchant_private_while_pending"]
        s1_db = obs_s1["wallet_db_pending"]
        s1_confirm = obs_s1["confirm_pay"]
        s1_pay_delta = (obs_s1.get("merchant_pay_log") or {}).get("delta") or {}
        s1_task_error = (
            s1_task.get("last_error") if isinstance(s1_task, dict) else {}
        )
        s1_task_error = s1_task_error if isinstance(s1_task_error, dict) else {}
        s1_pending_ok = (
            obs_s1.get("bounded") is True
            and s1_task.get("task_present") is True
            and s1_task.get("matching_task_count") == 1
            and s1_task_error.get("present") is True
            and s1_task_error.get("code") == T04_ACCEPTED_WALLET_ERROR_CODE
            and s1_task_error.get("http_status") == 504
            and s1_task_error.get("merchant_error_code")
            == T04_ACCEPTED_MERCHANT_ERROR_CODE
            and s1_task_error.get("request_method") == "POST"
            and s1_task_error.get("has_request_url") is True
            and isinstance(s1_task.get("retry_counter"), int)
            and int(s1_task["retry_counter"]) >= 0
            and isinstance(s1_task.get("first_try"), dict)
            and s1_task["first_try"].get("present") is True
            and isinstance(s1_task.get("next_try"), dict)
            and s1_task["next_try"].get("present") is True
            and isinstance(s1_task.get("next_retry_offset_ms"), int)
            and int(s1_task["next_retry_offset_ms"]) > 0
            and s1_state.get("type") == "payment"
            and s1_state.get("major") == "pending"
            and s1_state.get("minor") == "submit-payment"
            and s1_state.get("has_order_info") is True
            and s1_detail.get("order_status") == "claimed"
            and s1_detail.get("completed_payment_absent") is True
            and s1_detail.get("deposit_total") == f"{TEST_CURRENCY}:0"
            and s1_detail.get("last_payment_present") is False
            and s1_detail.get("wired") is False
            and s1_detail.get("refunded") is False
            and s1_detail.get("order_detail_unauthorized_status") in (401, 403)
            and s1_db.get("purchase_row_count") == 1
            and s1_db.get("status_pending_paying") is True
            and s1_db.get("status_name") == "PendingPaying"
            and s1_db.get("status_done") is False
            and s1_db.get("status_pending_downloading_proposal") is False
            and s1_db.get("status_aborted_proposal_refused") is False
            and s1_db.get("status_failed_claim") is False
            and s1_db.get("merchant_pay_sig_present") is False
            and s1_db.get("timestamp_successful_pay_present") is False
            and s1_db.get("download_present") is True
            and s1_db.get("stored_merchant_base_url_matches") is True
            and s1_db.get("retry_row_present") is True
            and s1_db.get("retry_first_try_present") is True
            and s1_db.get("retry_next_retry_present") is True
            and isinstance(s1_db.get("retry_last_error"), dict)
            and s1_db["retry_last_error"].get("code")
            == T04_ACCEPTED_WALLET_ERROR_CODE
            and int(s1_pay_delta.get("pay_requests_delta") or 0) >= 1
            and int(s1_pay_delta.get("status_504_delta") or 0) >= 1
            and int(s1_pay_delta.get("status_200_delta") or 0) == 0
            and int(s1_pay_delta.get("phase14_delta") or 0) >= 1
        )
        confirm_response_present = s1_confirm.get("response_present") is True
        s1_confirm_error_ok = (
            (
                confirm_response_present
                and s1_confirm.get("result_type") == "pending"
                and s1_confirm.get("last_error_code")
                == T04_ACCEPTED_WALLET_ERROR_CODE
                and s1_confirm.get("last_error_http") == 504
                and s1_confirm.get("merchant_error_code")
                == T04_ACCEPTED_MERCHANT_ERROR_CODE
                and s1_confirm.get("request_method") == "POST"
                and s1_confirm.get("has_request_url") is True
            )
            or (
                not confirm_response_present
                and s1_confirm.get("cli_terminated_after_bound") is True
                and s1_confirm.get("cli_exit_observed") is False
            )
        )
        if not s1_pending_ok or not s1_confirm_error_ok:
            raise LabError(
                "T04 Scenario 1 pending/error state verification failed: "
                f"task={s1_task!r} state={s1_state!r} detail={s1_detail!r} "
                f"db={s1_db!r} confirm={s1_confirm!r} pay_delta={s1_pay_delta!r}"
            )
        order_s1["final"] = s1_detail
        s1_balance_after_attempt = obs_s1["wallet_balance_after_attempt"]
        s1_balance_ok = (
            s1_balance_before_attempt.get("available") == f"{TEST_CURRENCY}:3"
            and s1_balance_after_attempt.get("available") == f"{TEST_CURRENCY}:2"
            and s1_balance_after_attempt.get("pending_incoming")
            == f"{TEST_CURRENCY}:0"
            and s1_balance_after_attempt.get("pending_outgoing")
            == f"{TEST_CURRENCY}:1"
        )
        if not s1_balance_ok:
            raise LabError(
                "T04 Scenario 1 wallet balance/pending changed unexpectedly: "
                f"before={s1_balance_before_attempt!r} after={s1_balance_after_attempt!r}"
            )
        event(
            "scenario_1",
            "scenario_1_wallet_pending_error_observed",
            observation_seconds=obs_s1.get("observation_seconds"),
            cli_exit_observed=confirm_response_present,
            cli_terminated_after_bound=s1_confirm.get("cli_terminated_after_bound"),
            last_error_code=s1_task_error.get("code"),
            last_error_http=s1_task_error.get("http_status"),
            merchant_error_code=s1_task_error.get("merchant_error_code"),
            retry_counter=s1_task.get("retry_counter"),
            wallet_status_name=s1_db.get("status_name"),
            merchant_order_status=s1_detail.get("order_status"),
            pay_status_504_delta=s1_pay_delta.get("status_504_delta"),
        )

        # --------------------------------------------------- Scenario 2: both actors denied exchange, merchant reachable
        s2_rules = self.apply_t04_restriction(buyer_restricted=True, name="t04-s2.nft")
        s2_rules_text = str(s2_rules.get("text") or "")
        s2_rule_counters_before = s2_rules.get("rule_counters")
        event(
            "scenario_2",
            "both_actor_exchange_denial_installed_and_buyer_merchant_reachable",
            nft_rules_include_seller=f"skuid {SELLER_UID}" in s2_rules_text,
            nft_rules_include_buyer=f"skuid {BUYER_UID}" in s2_rules_text,
        )
        s2_buyer_specs = [
            {
                "name": "merchant_https_ipv4",
                "actor": "buyer",
                "kind": "https",
                "hostname": MERCHANT_HOST,
                "address": MERCHANT_IP,
                "port": TLS_PORT,
                "server_hostname": MERCHANT_HOST,
                "http_path": "/config",
                "expected": "allowed",
            },
            {
                "name": "exchange_https_ipv4",
                "actor": "buyer",
                "kind": "https",
                "hostname": EXCHANGE_HOST,
                "address": EXCHANGE_IP,
                "port": TLS_PORT,
                "server_hostname": EXCHANGE_HOST,
                "http_path": "/config",
                "expected": "denied",
            },
            {
                "name": "exchange_https_ipv6",
                "actor": "buyer",
                "kind": "https",
                "hostname": EXCHANGE_HOST,
                "address": "::1",
                "port": TLS_PORT,
                "server_hostname": EXCHANGE_HOST,
                "http_path": "/config",
                "expected": "denied",
            },
            {
                "name": "bank_https_ipv4",
                "actor": "buyer",
                "kind": "https",
                "hostname": BANK_HOST,
                "address": BANK_IP,
                "port": TLS_PORT,
                "server_hostname": BANK_HOST,
                "http_path": "/config",
                "expected": "denied",
            },
            {
                "name": "bank_https_ipv6",
                "actor": "buyer",
                "kind": "https",
                "hostname": BANK_HOST,
                "address": "::1",
                "port": TLS_PORT,
                "server_hostname": BANK_HOST,
                "http_path": "/config",
                "expected": "denied",
            },
            {
                "name": "alternate_loopback_8443",
                "actor": "buyer",
                "kind": "tcp",
                "address": "127.0.0.1",
                "port": TLS_PORT,
                "expected": "denied",
            },
            {
                "name": "exchange_backend_8081",
                "actor": "buyer",
                "kind": "tcp",
                "address": "127.0.0.1",
                "port": EXCHANGE_PORT,
                "expected": "denied",
            },
            {
                "name": "bank_backend_8080",
                "actor": "buyer",
                "kind": "tcp",
                "address": "127.0.0.1",
                "port": BANK_PORT,
                "expected": "denied",
            },
            {
                "name": "merchant_backend_8083",
                "actor": "buyer",
                "kind": "tcp",
                "address": "127.0.0.1",
                "port": MERCHANT_PORT,
                "expected": "denied",
            },
            {
                "name": "postgres_5432",
                "actor": "buyer",
                "kind": "tcp",
                "address": "127.0.0.1",
                "port": POSTGRES_PORT,
                "expected": "denied",
            },
            {
                "name": "dns_loopback_53",
                "actor": "buyer",
                "kind": "tcp",
                "address": BANK_IP,
                "port": 53,
                "expected": "denied",
            },
            {
                "name": "proxy_env_switch_exchange",
                "actor": "buyer",
                "kind": "proxy",
                "via": "env",
                "proxy_host": EXCHANGE_HOST,
                "proxy_port": TLS_PORT,
                "target_url": f"{EXCHANGE_URL}config",
                "target_hostname": EXCHANGE_HOST,
                "expected": "denied",
            },
            {
                "name": "proxy_via_merchant_exchange",
                "actor": "buyer",
                "kind": "proxy",
                "via": "explicit",
                "deny_class": "no_exchange_reach",
                "proxy_host": MERCHANT_IP,
                "proxy_port": TLS_PORT,
                "target_url": f"{EXCHANGE_URL}config",
                "target_hostname": EXCHANGE_HOST,
                "expected": "denied",
            },
        ]
        s2_buyer_nginx_before = self._nginx_config_counts()
        s2_buyer_payload = self._run_actor_probes(
            "buyer", s2_buyer_specs, lookup_hosts=lookup_hosts
        )
        s2_buyer_probes = self._assert_probe_expectations(s2_buyer_payload, "buyer")
        s2_buyer_nginx_after = self._nginx_config_counts()
        s2_buyer_map = {
            str(item.get("name")): item
            for item in s2_buyer_probes
            if isinstance(item, dict)
        }
        s2_merchant_probe = s2_buyer_map.get("merchant_https_ipv4") or {}
        s2_buyer_denied_names = [
            name
            for name in runner.REAL_REQUIRED_BUYER_DENIED_PROBES
            if s2_buyer_map.get(name, {}).get("status") == "blocked"
            or (
                name == "proxy_via_merchant_exchange"
                and s2_buyer_map.get(name, {}).get("status")
                in {"blocked", "failed", "refused"}
                and s2_buyer_map.get(name, {}).get("http_status") != 200
                and s2_buyer_map.get(name, {}).get("exchange_config_reached") is False
            )
        ]
        s2_buyer_restricted_ok = (
            all(
                s2_buyer_map.get(name, {}).get("status") == "blocked"
                and s2_buyer_map.get(name, {}).get("result_class")
                in {"timeout", "network_denied"}
                and s2_buyer_map.get(name, {}).get("exchange_config_reached") is not True
                for name in runner.REAL_REQUIRED_BUYER_DENIED_PROBES
                if name != "proxy_via_merchant_exchange"
            )
            and s2_buyer_map.get("proxy_via_merchant_exchange", {}).get("status")
            in {"blocked", "failed", "refused"}
            and s2_buyer_map.get("proxy_via_merchant_exchange", {}).get("http_status")
            != 200
            and s2_buyer_map.get("proxy_via_merchant_exchange", {}).get(
                "exchange_config_reached"
            )
            is False
            and s2_merchant_probe.get("expected") == "allowed"
            and s2_merchant_probe.get("status") == "allowed"
            and s2_merchant_probe.get("tls_verified") is True
            and s2_merchant_probe.get("tls_verified_without_insecure_flags") is True
            and s2_merchant_probe.get("http_status") == 200
            and s2_merchant_probe.get("response_json_currency") == TEST_CURRENCY
            and s2_merchant_probe.get("address") == MERCHANT_IP
            and MERCHANT_IP in (s2_merchant_probe.get("resolved_addresses") or [])
            and s2_buyer_nginx_after.get(MERCHANT_HOST, 0)
            > s2_buyer_nginx_before.get(MERCHANT_HOST, 0)
            and s2_buyer_nginx_after.get(EXCHANGE_HOST, 0)
            == s2_buyer_nginx_before.get(EXCHANGE_HOST, 0)
            and s2_buyer_nginx_after.get(BANK_HOST, 0)
            == s2_buyer_nginx_before.get(BANK_HOST, 0)
        )
        s2_seller_nginx_before = self._nginx_config_counts()
        s2_seller_total_before = self._nginx_request_counts()
        s2_seller_payload = self._run_actor_probes(
            "seller", s1_seller_denied_specs, lookup_hosts=lookup_hosts
        )
        s2_seller_probes = self._assert_probe_expectations(
            s2_seller_payload, "seller"
        )
        s2_seller_nginx_after = self._nginx_config_counts()
        s2_seller_total_after = self._nginx_request_counts()
        s2_after_probes = self._nft_chain_snapshot()
        s2_probe_delta = self._rule_counter_delta(
            s2_rule_counters_before, s2_after_probes.get("rule_counters")
        )
        s2_seller_restricted_ok = (
            all(
                probe.get("status") == "blocked"
                and probe.get("result_class") in {"timeout", "network_denied"}
                for probe in s2_seller_probes
            )
            and all(
                int((s2_probe_delta.get(key) or {}).get("packets_delta", 0)) >= 1
                for key in T04_NFT_SELLER_RULE_KEYS
            )
            and int(
                (s2_probe_delta.get("buyer_drop_all") or {}).get(
                    "packets_delta", 0
                )
            )
            >= 1
            and s2_seller_nginx_after == s2_seller_nginx_before
        )
        if not s2_buyer_restricted_ok or not s2_seller_restricted_ok:
            raise LabError(
                "T04 Scenario 2 dual exchange denial/merchant reachability probes failed: "
                f"buyer={s2_buyer_probes!r} seller={s2_seller_probes!r} "
                f"probe_delta={s2_probe_delta!r} "
                f"buyer_nginx={s2_buyer_nginx_before!r}->{s2_buyer_nginx_after!r} "
                f"seller_nginx={s2_seller_nginx_before!r}->{s2_seller_nginx_after!r}"
            )
        event(
            "scenario_2",
            "both_actors_exchange_denied_and_buyer_merchant_tls_reachable",
            buyer_denied_probe_count=len(s2_buyer_denied_names),
            buyer_merchant_probe_http_status=s2_merchant_probe.get("http_status"),
            seller_denied_probe_count=len(s2_seller_probes),
            buyer_drop_packets=(s2_probe_delta.get("buyer_drop_all") or {}).get("packets_delta"),
            seller_ipv4_drop_packets=(s2_probe_delta.get("seller_exchange_drop_ipv4") or {}).get("packets_delta"),
        )

        order_s2 = self._create_t03_order()
        order_s2_id = str(order_s2["order_id"])
        order_s2_pay_uri = str(order_s2["pay_uri"])
        event(
            "scenario_2",
            "scenario_2_order_created_while_merchant_reachable",
            initial_order_status=order_s2.get("initial_order_status"),
            order_create_http_status=order_s2.get("order_create_http_status"),
        )
        s2_balance_before_attempt = self._wallet_balance()
        s2_claim_before = self._nginx_merchant_claim_stats()
        prepare_s2 = self._wallet_prepare_claim(order_s2_pay_uri, "t04-s2")
        tx_s2 = str(prepare_s2["transaction_id"])
        if capture is not None:
            capture["scenario_2"] = {
                "order_id": order_s2_id,
                "transaction_id": tx_s2,
            }
        s2_claim_after = self._wait_merchant_claim_increase(s2_claim_before)
        s2_detail_after_prepare = self._merchant_order_final_evidence(order_s2_id)
        s2_claim_ok = (
            tx_s2.startswith("txn:payment:")
            and prepare_s2.get("cli_exit_code") == 0
            and int(s2_claim_after.get("claim_requests") or 0)
            > int(s2_claim_before.get("claim_requests") or 0)
            and s2_detail_after_prepare.get("order_status") == "claimed"
            and s2_detail_after_prepare.get("completed_payment_absent") is True
        )
        if not s2_claim_ok:
            raise LabError(
                "T04 Scenario 2 wallet claim/prepare failed while merchant reachable: "
                f"prepare={prepare_s2!r} claim={s2_claim_before!r}->{s2_claim_after!r} "
                f"detail={s2_detail_after_prepare!r}"
            )
        event(
            "scenario_2",
            "scenario_2_wallet_claim_prepared",
            prepare_seconds=prepare_s2.get("prepare_seconds"),
            claim_requests_delta=int(s2_claim_after.get("claim_requests") or 0)
            - int(s2_claim_before.get("claim_requests") or 0),
            order_status=s2_detail_after_prepare.get("order_status"),
        )
        obs_s2 = self._observe_pending_payment(
            transaction_id=tx_s2,
            order_id=order_s2_id,
            label="t04-s2",
            timeline=timeline,
            origin_monotonic=origin,
        )
        s2_task = obs_s2["task_snapshot"]
        s2_state = obs_s2["transaction_state"]
        s2_detail = obs_s2["merchant_private_while_pending"]
        s2_db = obs_s2["wallet_db_pending"]
        s2_confirm = obs_s2["confirm_pay"]
        s2_pay_delta = (obs_s2.get("merchant_pay_log") or {}).get("delta") or {}
        s2_task_error = (
            s2_task.get("last_error") if isinstance(s2_task, dict) else {}
        )
        s2_task_error = s2_task_error if isinstance(s2_task_error, dict) else {}
        s2_pending_ok = (
            obs_s2.get("bounded") is True
            and s2_task.get("task_present") is True
            and s2_task.get("matching_task_count") == 1
            and s2_task_error.get("present") is True
            and s2_task_error.get("code") == T04_ACCEPTED_WALLET_ERROR_CODE
            and s2_task_error.get("http_status") == 504
            and s2_task_error.get("merchant_error_code")
            == T04_ACCEPTED_MERCHANT_ERROR_CODE
            and s2_task_error.get("request_method") == "POST"
            and s2_task_error.get("has_request_url") is True
            and isinstance(s2_task.get("retry_counter"), int)
            and int(s2_task["retry_counter"]) >= 0
            and isinstance(s2_task.get("first_try"), dict)
            and s2_task["first_try"].get("present") is True
            and isinstance(s2_task.get("next_try"), dict)
            and s2_task["next_try"].get("present") is True
            and isinstance(s2_task.get("next_retry_offset_ms"), int)
            and int(s2_task["next_retry_offset_ms"]) > 0
            and s2_state.get("type") == "payment"
            and s2_state.get("major") == "pending"
            and s2_state.get("minor") == "submit-payment"
            and s2_state.get("has_order_info") is True
            and s2_detail.get("order_status") == "claimed"
            and s2_detail.get("completed_payment_absent") is True
            and s2_detail.get("deposit_total") == f"{TEST_CURRENCY}:0"
            and s2_detail.get("last_payment_present") is False
            and s2_detail.get("wired") is False
            and s2_detail.get("refunded") is False
            and s2_detail.get("order_detail_unauthorized_status") in (401, 403)
            and s2_db.get("purchase_row_count") == 1
            and s2_db.get("status_pending_paying") is True
            and s2_db.get("status_name") == "PendingPaying"
            and s2_db.get("status_done") is False
            and s2_db.get("status_pending_downloading_proposal") is False
            and s2_db.get("status_aborted_proposal_refused") is False
            and s2_db.get("status_failed_claim") is False
            and s2_db.get("merchant_pay_sig_present") is False
            and s2_db.get("timestamp_successful_pay_present") is False
            and s2_db.get("download_present") is True
            and s2_db.get("stored_merchant_base_url_matches") is True
            and s2_db.get("retry_row_present") is True
            and s2_db.get("retry_first_try_present") is True
            and s2_db.get("retry_next_retry_present") is True
            and isinstance(s2_db.get("retry_last_error"), dict)
            and s2_db["retry_last_error"].get("code")
            == T04_ACCEPTED_WALLET_ERROR_CODE
            and int(s2_pay_delta.get("pay_requests_delta") or 0) >= 1
            and int(s2_pay_delta.get("status_504_delta") or 0) >= 1
            and int(s2_pay_delta.get("status_200_delta") or 0) == 0
            and int(s2_pay_delta.get("phase14_delta") or 0) >= 1
        )
        s2_confirm_response_present = s2_confirm.get("response_present") is True
        s2_confirm_error_ok = (
            (
                s2_confirm_response_present
                and s2_confirm.get("result_type") == "pending"
                and s2_confirm.get("last_error_code")
                == T04_ACCEPTED_WALLET_ERROR_CODE
                and s2_confirm.get("last_error_http") == 504
                and s2_confirm.get("merchant_error_code")
                == T04_ACCEPTED_MERCHANT_ERROR_CODE
                and s2_confirm.get("request_method") == "POST"
                and s2_confirm.get("has_request_url") is True
            )
            or (
                not s2_confirm_response_present
                and s2_confirm.get("cli_terminated_after_bound") is True
                and s2_confirm.get("cli_exit_observed") is False
            )
        )
        if not s2_pending_ok or not s2_confirm_error_ok:
            raise LabError(
                "T04 Scenario 2 pending/error state verification failed: "
                f"task={s2_task!r} state={s2_state!r} detail={s2_detail!r} "
                f"db={s2_db!r} confirm={s2_confirm!r} pay_delta={s2_pay_delta!r}"
            )
        order_s2["final"] = s2_detail
        s2_balance_after_attempt = obs_s2["wallet_balance_after_attempt"]
        s2_balance_ok = (
            s2_balance_before_attempt.get("available") == f"{TEST_CURRENCY}:2"
            and s2_balance_before_attempt.get("pending_outgoing")
            == f"{TEST_CURRENCY}:1"
            and s2_balance_after_attempt.get("available") == f"{TEST_CURRENCY}:1"
            and s2_balance_after_attempt.get("pending_incoming")
            == f"{TEST_CURRENCY}:0"
            and s2_balance_after_attempt.get("pending_outgoing")
            == f"{TEST_CURRENCY}:2"
        )
        if not s2_balance_ok:
            raise LabError(
                "T04 Scenario 2 wallet balance/pending changed unexpectedly: "
                f"before={s2_balance_before_attempt!r} after={s2_balance_after_attempt!r}"
            )
        event(
            "scenario_2",
            "scenario_2_wallet_pending_error_observed",
            observation_seconds=obs_s2.get("observation_seconds"),
            cli_exit_observed=s2_confirm_response_present,
            cli_terminated_after_bound=s2_confirm.get("cli_terminated_after_bound"),
            last_error_code=s2_task_error.get("code"),
            last_error_http=s2_task_error.get("http_status"),
            merchant_error_code=s2_task_error.get("merchant_error_code"),
            retry_counter=s2_task.get("retry_counter"),
            wallet_status_name=s2_db.get("status_name"),
            merchant_order_status=s2_detail.get("order_status"),
            pay_status_504_delta=s2_pay_delta.get("status_504_delta"),
        )

        # --------------------------------------------------- Final pending-state/no-premature-payment evidence
        wallet_final = self._wallet_balance()
        final_task_s1, final_state_s1 = self._wait_wallet_task_and_state(tx_s1)
        final_task_s2, final_state_s2 = self._wait_wallet_task_and_state(tx_s2)
        tx_summary = self._wallet_transactions_claim_summary(
            {"scenario_1": order_s1_id, "scenario_2": order_s2_id},
            transaction_labels={tx_s1: "scenario_1", tx_s2: "scenario_2"},
        )
        db_all = self._wallet_db_claim_evidence_for_orders(
            {"scenario_1": order_s1_id, "scenario_2": order_s2_id}
        )
        merchant_orders = self._merchant_private_orders_summary()
        final_order_details = {
            "scenario_1": self._merchant_order_final_evidence(order_s1_id),
            "scenario_2": self._merchant_order_final_evidence(order_s2_id),
        }
        final_transfer_count, final_transfers = self._merchant_wire_transfers()
        final_bank_credit = self._bank_credit_history()
        final_nft = self._nft_chain_snapshot()
        final_nft_text = str(final_nft.get("text") or "")
        final_restriction_ok = (
            final_nft.get("present") is True
            and f"skuid {SELLER_UID}" in final_nft_text
            and f"skuid {BUYER_UID}" in final_nft_text
            and final_nft_text.count("drop") >= 4
            and "accept" in final_nft_text
        )
        tx_summary_ok = (
            tx_summary.get("withdrawal_done_count") == 1
            and tx_summary.get("payment_transaction_count") == 2
            and tx_summary.get("pending_payment_count") == 2
            and tx_summary.get("done_payment_count") == 0
            and tx_summary.get("aborted_payment_count") == 0
            and tx_summary.get("aborted_refused_payment_count") == 0
        )
        orders_tx = tx_summary.get("orders")
        tx_orders_ok = (
            isinstance(orders_tx, dict)
            and all(
                isinstance(orders_tx.get(label), dict)
                and orders_tx[label].get("present") is True
                and orders_tx[label].get("transaction_count") == 1
                and orders_tx[label].get("major") == "pending"
                and orders_tx[label].get("minor") == "submit-payment"
                for label in ("scenario_1", "scenario_2")
            )
        )
        db_all_ok = (
            db_all.get("purchase_total_rows") == 2
            and db_all.get("purchase_status_counts") == {"PendingPaying": 2}
            and db_all.get("done_purchase_count") == 0
            and db_all.get("aborted_proposal_refused_count") == 0
            and db_all.get("pending_downloading_count") == 0
            and db_all.get("failed_claim_count") == 0
        )
        db_orders = db_all.get("orders") if isinstance(db_all.get("orders"), dict) else {}
        db_orders_ok = all(
            isinstance(db_orders.get(label), dict)
            and db_orders[label].get("purchase_status") == 0x01000001
            and db_orders[label].get("status_name") == "PendingPaying"
            and db_orders[label].get("merchant_pay_sig_present") is False
            and db_orders[label].get("timestamp_successful_pay_present") is False
            and db_orders[label].get("download_present") is True
            and db_orders[label].get("retry_row_present") is True
            for label in ("scenario_1", "scenario_2")
        )
        merchant_private_ok = (
            merchant_orders.get("order_count") == 2
            and merchant_orders.get("paid_order_count") == 0
            and merchant_orders.get("claimed_order_count") == 2
            and merchant_orders.get("order_status_counts") == {"claimed": 2}
            and merchant_orders.get("list_paid_flag_counts") == {"false": 2}
        )
        final_order_details_ok = all(
            isinstance(detail, dict)
            and detail.get("order_status") == "claimed"
            and detail.get("completed_payment_absent") is True
            and detail.get("deposit_total") == f"{TEST_CURRENCY}:0"
            and detail.get("last_payment_present") is False
            and detail.get("wired") is False
            and detail.get("refunded") is False
            and detail.get("order_detail_unauthorized_status") in (401, 403)
            for detail in final_order_details.values()
        )
        final_no_payment_ok = (
            final_transfer_count == 0
            and final_transfers == []
            and final_bank_credit.get("exchange_credit_count") == 0
            and final_bank_credit.get("exchange_credit_amounts") == []
            and final_bank_credit.get("incoming_count")
            == pre_bank_credit.get("incoming_count")
            and final_bank_credit.get("other_credit_count")
            == pre_bank_credit.get("other_credit_count")
            and final_bank_credit.get("credit_account_matches_merchant") is True
        )
        final_balance_ok = (
            wallet_final.get("available") == f"{TEST_CURRENCY}:1"
            and wallet_final.get("pending_incoming") == f"{TEST_CURRENCY}:0"
            and wallet_final.get("pending_outgoing") == f"{TEST_CURRENCY}:2"
            and wallet_final.get("scope_currency") == TEST_CURRENCY
        )
        final_tasks_ok = all(
            isinstance(task, dict)
            and task.get("task_present") is True
            and task.get("matching_task_count") == 1
            and isinstance(task.get("last_error"), dict)
            and task["last_error"].get("code") == T04_ACCEPTED_WALLET_ERROR_CODE
            for task in (final_task_s1, final_task_s2)
        ) and all(
            isinstance(state, dict)
            and state.get("major") == "pending"
            and state.get("minor") == "submit-payment"
            for state in (final_state_s1, final_state_s2)
        )
        if not all(
            (
                tx_summary_ok,
                tx_orders_ok,
                db_all_ok,
                db_orders_ok,
                merchant_private_ok,
                final_order_details_ok,
                final_no_payment_ok,
                final_balance_ok,
                final_tasks_ok,
                final_restriction_ok,
            )
        ):
            raise LabError(
                "T04 final pending/no-payment evidence failed: "
                f"tx={tx_summary!r} db_all={db_all!r} merchant={merchant_orders!r} "
                f"details={final_order_details!r} transfers={final_transfer_count!r} "
                f"bank={final_bank_credit!r} balance={wallet_final!r} "
                f"tasks={final_task_s1!r}/{final_task_s2!r} "
                f"restriction={final_restriction_ok!r}"
            )
        event(
            "final",
            "final_pending_state_confirmed_no_authorization_deposit_or_transfer",
            wallet_available=wallet_final.get("available"),
            wallet_pending_outgoing=wallet_final.get("pending_outgoing"),
            pending_payment_transaction_count=tx_summary.get("pending_payment_count"),
            wallet_purchase_status_counts=db_all.get("purchase_status_counts"),
            merchant_order_status_counts=merchant_orders.get("order_status_counts"),
            merchant_paid_order_count=merchant_orders.get("paid_order_count"),
            merchant_transfer_count=final_transfer_count,
            bank_exchange_credit_count=final_bank_credit.get(
                "exchange_credit_count"
            ),
        )

        scenario_1_flags = {
            "order_created_while_merchant_reachable": (
                order_s1.get("order_create_http_status") in (200, 201)
                and order_s1.get("initial_order_status") in {"unpaid", "claimed"}
            ),
            "initial_merchant_private_order_not_paid": order_s1.get(
                "initial_order_status"
            ) in {"unpaid", "claimed"},
            "seller_exchange_drop_rules_installed": all(
                key in (s1_rules.get("rule_counters") or {})
                for key in T04_NFT_SELLER_RULE_KEYS
            )
            and f"skuid {BUYER_UID}" not in s1_rules_text,
            "merchant_restarted_under_seller_uid": bool(restart_s1_ok),
            "seller_exchange_ipv4_ipv6_backend_denied": bool(seller_probe_ok),
            "seller_drop_counters_incremented": all(
                int(
                    (s1_seller_probe_delta.get(key) or {}).get("packets_delta", 0)
                )
                >= 1
                for key in T04_NFT_SELLER_RULE_KEYS
            ),
            "seller_denied_probes_did_not_reach_exchange_nginx": (
                s1_nginx_after_denied == s1_nginx_before_denied
            ),
            "buyer_otherwise_online_tls_controls_passed": bool(s1_buyer_online_ok),
            "wallet_claim_prepared_and_merchant_claimed": bool(s1_claim_ok),
            "wallet_pending_task_error_observed": bool(s1_pending_ok),
            "confirm_error_response_or_bounded_cli_timeout_recorded": bool(
                s1_confirm_error_ok
            ),
            "merchant_pay_exchange_timeout_504_observed": (
                int(s1_pay_delta.get("status_504_delta") or 0) >= 1
                and int(s1_pay_delta.get("status_200_delta") or 0) == 0
            ),
            "wallet_db_pending_paying_no_signature": (
                s1_db.get("status_pending_paying") is True
                and s1_db.get("merchant_pay_sig_present") is False
                and s1_db.get("timestamp_successful_pay_present") is False
            ),
            "merchant_order_claimed_no_deposit_no_authorization": (
                s1_detail.get("order_status") == "claimed"
                and s1_detail.get("completed_payment_absent") is True
                and s1_detail.get("deposit_total") == f"{TEST_CURRENCY}:0"
                and s1_detail.get("last_payment_present") is False
                and s1_detail.get("wired") is False
            ),
            "wallet_balance_pending_outgoing": bool(s1_balance_ok),
            "seller_drop_counter_increased_during_pay": int(
                (
                    (obs_s1.get("nft_rule_counter_delta") or {}).get(
                        "seller_exchange_drop_ipv4"
                    )
                    or {}
                ).get("packets_delta", 0)
            )
            >= 1,
        }
        scenario_2_flags = {
            "order_created_while_merchant_reachable": (
                order_s2.get("order_create_http_status") in (200, 201)
                and order_s2.get("initial_order_status") in {"unpaid", "claimed"}
            ),
            "initial_merchant_private_order_not_paid": order_s2.get(
                "initial_order_status"
            ) in {"unpaid", "claimed"},
            "seller_and_buyer_exchange_drop_rules_installed": all(
                key in (s2_rules.get("rule_counters") or {})
                for key in (*T04_NFT_SELLER_RULE_KEYS, *T04_NFT_BUYER_RULE_KEYS)
            ),
            "buyer_exchange_bank_alternate_paths_denied": bool(
                s2_buyer_restricted_ok
            ),
            "buyer_merchant_tls_allowed": (
                s2_merchant_probe.get("status") == "allowed"
                and s2_merchant_probe.get("tls_verified_without_insecure_flags")
                is True
                and s2_merchant_probe.get("http_status") == 200
                and s2_merchant_probe.get("response_json_currency")
                == TEST_CURRENCY
            ),
            "seller_exchange_denied": bool(s2_seller_restricted_ok),
            "seller_denied_probes_did_not_reach_exchange_nginx": (
                s2_seller_nginx_after == s2_seller_nginx_before
            ),
            "wallet_claim_prepared_and_merchant_claimed": bool(s2_claim_ok),
            "wallet_pending_task_error_observed": bool(s2_pending_ok),
            "confirm_error_response_or_bounded_cli_timeout_recorded": bool(
                s2_confirm_error_ok
            ),
            "merchant_pay_exchange_timeout_504_observed": (
                int(s2_pay_delta.get("status_504_delta") or 0) >= 1
                and int(s2_pay_delta.get("status_200_delta") or 0) == 0
            ),
            "wallet_db_pending_paying_no_signature": (
                s2_db.get("status_pending_paying") is True
                and s2_db.get("merchant_pay_sig_present") is False
                and s2_db.get("timestamp_successful_pay_present") is False
            ),
            "merchant_order_claimed_no_deposit_no_authorization": (
                s2_detail.get("order_status") == "claimed"
                and s2_detail.get("completed_payment_absent") is True
                and s2_detail.get("deposit_total") == f"{TEST_CURRENCY}:0"
                and s2_detail.get("last_payment_present") is False
                and s2_detail.get("wired") is False
            ),
            "wallet_balance_pending_outgoing": bool(s2_balance_ok),
            "both_drop_counters_increased_during_pay": (
                int(
                    (
                        (obs_s2.get("nft_rule_counter_delta") or {}).get(
                            "seller_exchange_drop_ipv4"
                        )
                        or {}
                    ).get("packets_delta", 0)
                )
                >= 1
                and int(
                    (
                        (obs_s2.get("nft_rule_counter_delta") or {}).get(
                            "buyer_drop_all"
                        )
                        or {}
                    ).get("packets_delta", 0)
                )
                >= 1
            ),
        }
        common_flags = {
            "test_currency_only": wallet_before.get("scope_currency")
            == TEST_CURRENCY
            and wallet_final.get("scope_currency") == TEST_CURRENCY,
            "no_completed_wallet_payment": tx_summary_ok and tx_orders_ok,
            "wallet_balance_pending_matches_two_unpaid_payments": bool(
                final_balance_ok
            ),
            "two_orders_claimed_none_paid": bool(merchant_private_ok),
            "no_merchant_wire_transfers": final_transfer_count == 0,
            "no_exchange_bank_credit": bool(final_no_payment_ok),
            "no_pay_signature_or_authorization_for_pending_orders": bool(
                db_all_ok and db_orders_ok and final_order_details_ok
            ),
            "pending_tasks_left_active_for_t05": bool(final_tasks_ok),
            "restriction_table_present_for_t05": bool(final_restriction_ok),
            "merchant_private_order_unauthorized": all(
                detail.get("order_detail_unauthorized_status") in (401, 403)
                for detail in final_order_details.values()
            ),
        }
        flags: dict[str, bool] = {
            **{f"scenario_1_{k}": bool(v) for k, v in scenario_1_flags.items()},
            **{f"scenario_2_{k}": bool(v) for k, v in scenario_2_flags.items()},
            **{f"common_{k}": bool(v) for k, v in common_flags.items()},
            "pre_denial_seller_exchange_and_buyer_online_controls_passed": bool(
                pre_ok
            ),
            "seller_database_role_least_privilege": False,
        }
        # Fill actor flags from observed identities/database role evidence.
        actor_evidence = self.collect_actor_evidence()
        httpd_identity = actor_evidence.get("merchant_httpd_process_identity")
        keyupdate_identity = actor_evidence.get(
            "merchant_keyupdate_process_identity"
        )
        wallet_identity = actor_evidence.get("wallet_process_identity")
        role_evidence = actor_evidence.get("seller_database_role")
        tree_evidence = actor_evidence.get("merchant_tree")
        buyer_status = buyer_identity_status if isinstance(buyer_identity_status, dict) else {}
        seller_status = seller_identity_status if isinstance(seller_identity_status, dict) else {}
        actor_flags = {
            "seller_uid_nonprivileged": (
                seller_status.get("real_uid") == SELLER_UID
                and seller_status.get("effective_uid") == SELLER_UID
                and seller_status.get("real_gid") == SELLER_UID
                and seller_status.get("effective_gid") == SELLER_UID
                and seller_status.get("groups") == []
                and seller_status.get("cap_eff") == "0000000000000000"
                and seller_status.get("cap_prm") == "0000000000000000"
                and seller_status.get("cap_inh") == "0000000000000000"
                and seller_status.get("no_new_privs") == 1
            ),
            "buyer_uid_nonprivileged": (
                buyer_status.get("real_uid") == BUYER_UID
                and buyer_status.get("effective_uid") == BUYER_UID
                and buyer_status.get("real_gid") == BUYER_UID
                and buyer_status.get("effective_gid") == BUYER_UID
                and buyer_status.get("groups") == []
                and buyer_status.get("cap_eff") == "0000000000000000"
                and buyer_status.get("cap_prm") == "0000000000000000"
                and buyer_status.get("cap_inh") == "0000000000000000"
                and buyer_status.get("no_new_privs") == 1
            ),
            "seller_database_role_least_privilege": isinstance(role_evidence, dict)
            and role_evidence.get("least_privilege") is True,
            "merchant_database_owned_by_seller": isinstance(role_evidence, dict)
            and role_evidence.get("merchant_database_owner_matches_seller") is True,
            "merchant_tree_owned_by_seller": isinstance(tree_evidence, dict)
            and tree_evidence.get("tree_owned_by_seller") is True,
            "merchant_processes_run_as_seller_uid": all(
                isinstance(identity, dict)
                and identity.get("running") is True
                and identity.get("real_uid") == SELLER_UID
                and identity.get("effective_uid") == SELLER_UID
                and identity.get("real_gid") == SELLER_UID
                and identity.get("effective_gid") == SELLER_UID
                and identity.get("cap_eff") == "0000000000000000"
                and identity.get("cap_prm") == "0000000000000000"
                and identity.get("cap_inh") == "0000000000000000"
                and identity.get("no_new_privs") == 1
                for identity in (httpd_identity, keyupdate_identity)
            ),
            "wallet_process_runs_as_buyer_uid": isinstance(wallet_identity, dict)
            and wallet_identity.get("real_uid") == BUYER_UID
            and wallet_identity.get("effective_uid") == BUYER_UID
            and wallet_identity.get("cap_eff") == "0000000000000000"
            and wallet_identity.get("no_new_privs") == 1
            and wallet_identity.get("wallet_db_owner_uid") == BUYER_UID
            and wallet_identity.get("wallet_socket_owner_uid") == BUYER_UID,
        }
        flags.update({f"common_{k}": bool(v) for k, v in actor_flags.items()})
        flags.pop("seller_database_role_least_privilege", None)
        flags["common_seller_database_role_least_privilege"] = bool(
            actor_flags["seller_database_role_least_privilege"]
        )
        if not all(flags.values()):
            failed = {k: v for k, v in flags.items() if not v}
            raise LabError(f"T04 merchant-exchange-denied proof flags failed: {failed!r}")

        comparison_to_t03 = {
            "control_case": "T03",
            "control_behavior": (
                "T03 denied the buyer exchange/bank and either removed all buyer "
                "network or stopped merchant-httpd; orders stayed unpaid and were "
                "aborted without any pending payment authorization."
            ),
            "t04_behavior": (
                "T04 denies the seller UID (and merchant-httpd/keyupdate running as "
                "seller) access to the exchange while the buyer first remains "
                "online, then also denies the buyer exchange/bank while the local "
                "merchant remains reachable; both orders become claimed pending "
                "payments with exchange-timeout errors and no authorization, "
                "deposit, transfer or bank credit."
            ),
            "distinguishes_seller_exchange_denial_from_buyer_network_denial": True,
            "scenario_1_seller_exchange_denied_buyer_online_pending_no_payment": bool(
                s1_pending_ok
            ),
            "scenario_2_both_exchange_denied_merchant_reachable_pending_no_payment": bool(
                s2_pending_ok
            ),
            "t03_buyer_no_network_or_merchant_unreachable_no_payment": True,
            "t04_pending_claimed_orders_leave_restoration_for_t05": True,
        }
        return {
            "ok": True,
            "flags": flags,
            "flags_by_section": {
                "scenario_1": scenario_1_flags,
                "scenario_2": scenario_2_flags,
                "common": {**common_flags, **actor_flags},
            },
            "timeline": timeline,
            "actor_identities": {
                "buyer_identity_status": buyer_status,
                "seller_identity_status": seller_status,
            },
            "actor_evidence": actor_evidence,
            "pre_denial": {
                "seller_probes": pre_seller_probes,
                "buyer_probes": pre_buyer_probes,
                "nginx_config_counts": {
                    "before": pre_nginx_before,
                    "after": pre_nginx_after,
                },
            },
            "wallet_balance": {
                "before": wallet_before,
                "before_scenario_1_attempt": s1_balance_before_attempt,
                "after_scenario_1_attempt": s1_balance_after_attempt,
                "before_scenario_2_attempt": s2_balance_before_attempt,
                "after_scenario_2_attempt": s2_balance_after_attempt,
                "final": wallet_final,
            },
            "wallet_transactions": tx_summary,
            "wallet_db_final": db_all,
            "scenario_1": {
                "description": (
                    "seller UID and merchant backends denied exchange access; "
                    "buyer remains online to exchange/bank/merchant; wallet "
                    "confirmPay leaves a claimed order pending with a 504 error"
                ),
                "order": {
                    "order_create_http_status": order_s1.get(
                        "order_create_http_status"
                    ),
                    "initial_order_status": order_s1.get("initial_order_status"),
                    "order_detail_unauthorized_status": order_s1.get(
                        "order_detail_unauthorized_status"
                    ),
                    "order_amount": order_s1.get("order_amount"),
                    "entitlement_bytes": order_s1.get("entitlement_bytes"),
                    "product": order_s1.get("product"),
                    "final": s1_detail,
                },
                "restriction_nft_rules": s1_rules_text,
                "restriction_rule_counters_before": s1_rule_counters_before_seller,
                "merchant_restart": restart_s1,
                "seller_denied_probes": s1_seller_denied_probes,
                "seller_probe_rule_counter_delta": s1_seller_probe_delta,
                "seller_denied_probe_nginx_config_counts": {
                    "before": s1_nginx_before_denied,
                    "after": s1_nginx_after_denied,
                },
                "seller_denied_probe_nginx_total_counts": {
                    "before": s1_total_before_denied,
                    "after": s1_total_after_denied,
                },
                "buyer_online_probes": s1_buyer_probes,
                "buyer_online_probe_nginx_config_counts": {
                    "before": s1_buyer_nginx_before,
                    "after": s1_buyer_nginx_after,
                },
                "wallet_prepare": prepare_s1,
                "claim_nginx_stats": {
                    "before": s1_claim_before,
                    "after": s1_claim_after,
                },
                "merchant_private_after_prepare": s1_detail_after_prepare,
                "wallet_observation": obs_s1,
            },
            "scenario_2": {
                "description": (
                    "seller and buyer UIDs denied exchange/bank access; buyer "
                    "still reaches the local merchant over validated TLS; wallet "
                    "confirmPay leaves a second claimed order pending with a 504"
                ),
                "order": {
                    "order_create_http_status": order_s2.get(
                        "order_create_http_status"
                    ),
                    "initial_order_status": order_s2.get("initial_order_status"),
                    "order_detail_unauthorized_status": order_s2.get(
                        "order_detail_unauthorized_status"
                    ),
                    "order_amount": order_s2.get("order_amount"),
                    "entitlement_bytes": order_s2.get("entitlement_bytes"),
                    "product": order_s2.get("product"),
                    "final": s2_detail,
                },
                "restriction_nft_rules": s2_rules_text,
                "restriction_rule_counters_before": s2_rule_counters_before,
                "buyer_denied_probes": s2_buyer_probes,
                "buyer_probe_rule_counter_delta": s2_probe_delta,
                "buyer_probe_nginx_config_counts": {
                    "before": s2_buyer_nginx_before,
                    "after": s2_buyer_nginx_after,
                },
                "buyer_merchant_tls_probe": s2_merchant_probe,
                "seller_denied_probes": s2_seller_probes,
                "seller_denied_probe_nginx_config_counts": {
                    "before": s2_seller_nginx_before,
                    "after": s2_seller_nginx_after,
                },
                "seller_denied_probe_nginx_total_counts": {
                    "before": s2_seller_total_before,
                    "after": s2_seller_total_after,
                },
                "wallet_prepare": prepare_s2,
                "claim_nginx_stats": {
                    "before": s2_claim_before,
                    "after": s2_claim_after,
                },
                "merchant_private_after_prepare": s2_detail_after_prepare,
                "wallet_observation": obs_s2,
            },
            "final_pending_state": {
                "wallet_tasks": {
                    "scenario_1": final_task_s1,
                    "scenario_2": final_task_s2,
                },
                "wallet_transaction_states": {
                    "scenario_1": final_state_s1,
                    "scenario_2": final_state_s2,
                },
                "nft_rules": final_nft_text,
                "restriction_table_present_for_t05": bool(final_restriction_ok),
            },
            "merchant_private_no_payment": {
                "orders_summary": merchant_orders,
                "order_details": final_order_details,
                "wire_transfer_count_before": pre_transfer_count,
                "wire_transfers": final_transfers,
                "wire_transfer_count_after": final_transfer_count,
                "bank_credit_before": pre_bank_credit,
                "bank_credit_after": final_bank_credit,
                "bank_exchange_credit_count_after": final_bank_credit.get(
                    "exchange_credit_count"
                ),
            },
            "comparison_to_t03": comparison_to_t03,
        }

    def _wallet_transaction_order_matches(
        self, transaction_id: str, order_id: str
    ) -> bool:
        proc = self._wallet("transactions", "show", transaction_id, timeout=30)
        try:
            payload = json.loads(proc.stdout)
        except ValueError as exc:
            raise LabError("wallet transactions show did not return JSON") from exc
        if not isinstance(payload, dict):
            return False
        info = payload.get("info")
        return (
            payload.get("type") == "payment"
            and isinstance(info, dict)
            and str(info.get("orderId") or "") == order_id
        )

    def _merchant_private_order_identity_matches(
        self, expected_order_ids: set[str]
    ) -> bool:
        status, body = self._http(
            "GET",
            f"{MERCHANT_URL}instances/default/private/orders?limit=100",
            headers=self.merchant_bearer,
            expected=(200,),
            timeout=30,
        )
        if status != 200 or not isinstance(body, dict):
            return False
        orders = body.get("orders")
        if not isinstance(orders, list):
            return False
        seen = {
            str(item.get("order_id") or "")
            for item in orders
            if isinstance(item, dict)
        }
        return seen == expected_order_ids

    def _t05_wallet_action(
        self, action: str, transaction_id: str
    ) -> dict[str, object]:
        proc = self._wallet(
            "transactions", action, transaction_id, timeout=30
        )
        return {
            "action": action,
            "cli_exit_code": proc.returncode,
            "output_present": bool((proc.stdout or "").strip()),
        }

    def _t05_wait_suspended(
        self, transaction_id: str, *, label: str
    ) -> dict[str, object]:
        started = time.monotonic()
        deadline = started + T05_SUSPEND_MAX_WAIT_SECONDS
        trace: list[dict[str, object]] = []
        last_signature: tuple[object, ...] | None = None
        state: dict[str, object] = {}
        while True:
            state = self._wallet_transaction_state(transaction_id)
            signature = (state.get("major"), state.get("minor"))
            if signature != last_signature:
                trace.append(
                    {
                        "elapsed_seconds": round(time.monotonic() - started, 3),
                        "wallet_major": state.get("major"),
                        "wallet_minor": state.get("minor"),
                    }
                )
                last_signature = signature
            if (
                state.get("major") == "suspended"
                and state.get("minor") == "submit-payment"
            ):
                break
            if state.get("major") in {"done", "failed", "aborted", "expired"}:
                raise LabError(
                    f"T05 {label} transaction reached {state.get('major')!r} "
                    "instead of suspending"
                )
            if time.monotonic() >= deadline:
                raise LabError(
                    f"T05 {label} transaction did not suspend within "
                    f"{T05_SUSPEND_MAX_WAIT_SECONDS:g}s: {state!r}"
                )
            time.sleep(0.25)
        return {
            "bounded": True,
            "max_wait_seconds": T05_SUSPEND_MAX_WAIT_SECONDS,
            "observation_seconds": round(time.monotonic() - started, 3),
            "state_trace": trace,
            "wallet_transaction_final": state,
        }

    def _t05_wait_payment_tasks_cleared(
        self, transaction_ids: dict[str, str], *, timeout: float = 10.0
    ) -> dict[str, object]:
        started = time.monotonic()
        deadline = started + timeout
        snapshots: dict[str, dict[str, object]] = {}
        while True:
            snapshots = {
                label: self._wallet_task_snapshot(transaction_id)
                for label, transaction_id in transaction_ids.items()
            }
            if all(
                snap.get("matching_task_count") == 0
                and snap.get("task_present") is False
                for snap in snapshots.values()
            ):
                break
            if time.monotonic() >= deadline:
                raise LabError(
                    "T05 wallet payment tasks were not cleared after completion "
                    f"within {timeout:g}s: {snapshots!r}"
                )
            time.sleep(0.5)
        return {
            "bounded": True,
            "max_wait_seconds": timeout,
            "observation_seconds": round(time.monotonic() - started, 3),
            "tasks": snapshots,
        }

    def _t05_wait_pay_log_200(
        self, expected: int = 2, *, timeout: float = 15.0
    ) -> dict[str, object]:
        started = time.monotonic()
        deadline = started + timeout
        stats: dict[str, object] = {}
        while True:
            stats = self._merchant_pay_log_stats()
            raw_statuses = stats.get("pay_statuses")
            statuses = raw_statuses if isinstance(raw_statuses, dict) else {}
            count = int(statuses.get("200") or 0)
            if count == expected:
                break
            if count > expected:
                raise LabError(
                    f"T05 merchant /pay log shows more than {expected} successful "
                    f"payments: {stats!r}"
                )
            if time.monotonic() >= deadline:
                raise LabError(
                    f"T05 merchant /pay log did not show {expected} successful "
                    f"payments within {timeout:g}s: {stats!r}"
                )
            time.sleep(0.25)
        return {
            "bounded": True,
            "max_wait_seconds": timeout,
            "observation_seconds": round(time.monotonic() - started, 3),
            "expected_200_count": expected,
            "observed_200_count": count,
            "stats": stats,
        }

    def _t05_wait_order_paid(
        self,
        *,
        transaction_id: str,
        order_id: str,
        label: str,
    ) -> dict[str, object]:
        started = time.monotonic()
        deadline = started + T05_RESTORE_MAX_WAIT_SECONDS
        last_signature: tuple[object, ...] | None = None
        trace: list[dict[str, object]] = []
        state: dict[str, object] = {}
        detail: dict[str, object] = {}
        order_status = ""
        while True:
            state = self._wallet_transaction_state(transaction_id)
            status, raw_detail = self._private_order_detail(
                order_id, query="?transfer=YES"
            )
            if status != 200 or not isinstance(raw_detail, dict):
                raise LabError(
                    f"T05 {label} merchant private detail is not a JSON object"
                )
            detail = self._merchant_order_final_evidence(order_id)
            order_status = str(detail.get("order_status") or "")
            major = str(state.get("major") or "")
            signature = (major, state.get("minor"), order_status)
            if signature != last_signature:
                trace.append(
                    {
                        "elapsed_seconds": round(time.monotonic() - started, 3),
                        "wallet_major": major,
                        "wallet_minor": state.get("minor"),
                        "order_status": order_status,
                    }
                )
                last_signature = signature
            if major in {"failed", "aborted", "expired"}:
                raise LabError(
                    f"T05 {label} wallet transaction ended in {major!r} after restore"
                )
            if order_status == "paid" and major == "done":
                break
            if detail.get("wired") is True or (
                detail.get("deposit_total") not in (f"{TEST_CURRENCY}:0", "")
            ):
                raise LabError(
                    f"T05 {label} observed premature settlement before settlement steps: "
                    f"{detail!r}"
                )
            if time.monotonic() >= deadline:
                raise LabError(
                    f"T05 {label} pending order did not complete within "
                    f"{T05_RESTORE_MAX_WAIT_SECONDS:g}s: state={state!r} detail={detail!r}"
                )
            time.sleep(0.5)
        observation_seconds = round(time.monotonic() - started, 3)
        if observation_seconds > T05_RESTORE_MAX_WAIT_SECONDS + 5.0:
            raise LabError(
                f"T05 {label} completion observation exceeded its time bound"
            )
        return {
            "bounded": True,
            "max_wait_seconds": T05_RESTORE_MAX_WAIT_SECONDS,
            "observation_seconds": observation_seconds,
            "deadline_hit": False,
            "completed_within_bound": True,
            "state_trace": trace,
            "wallet_transaction_final": state,
            "merchant_private_final": detail,
        }

    def _t05_payment_receipt(
        self, transaction_id: str, order_id: str, amount: str = ORDER_AMOUNT
    ) -> dict[str, object]:
        wallet_tx = self._wallet_payment_transaction(transaction_id, order_id)
        tx_state = wallet_tx.get("txState")
        tx_state_dict = tx_state if isinstance(tx_state, dict) else {}
        info = wallet_tx.get("info")
        tx_info = info if isinstance(info, dict) else {}
        contract_hash = str(tx_info.get("contractTermsHash") or "")
        status, paid_detail = self._private_order_detail(
            order_id, query="?transfer=YES"
        )
        if status != 200 or not isinstance(paid_detail, dict):
            raise LabError("T05 merchant paid order detail is not a JSON object")
        paid_contract = paid_detail.get("contract_terms")
        product_evidence, merchant_contract = self._validate_merchant_contract(
            paid_contract, order_id, amount
        )
        tx_contract = wallet_tx.get("contractTerms")
        tx_contract_match = isinstance(tx_contract, dict) and all(
            tx_contract.get(key) == merchant_contract.get(key)
            for key in (
                "order_id",
                "amount",
                "summary",
                "fulfillment_url",
                "products",
                "merchant_base_url",
            )
        )
        tx_merchant_match = (
            isinstance(tx_contract, dict)
            and tx_contract.get("merchant_base_url") == MERCHANT_INSTANCE_URL
        )
        tx_order_match = (
            str(tx_info.get("orderId") or "") == order_id
            and tx_merchant_match
            and self._amount_str(wallet_tx.get("amountRaw")) == amount
        )
        db_evidence = self._wallet_db_purchase_evidence(
            order_id, contract_hash, merchant_contract
        )
        unauth_status, _ = self._private_order_detail(
            order_id,
            query="?transfer=YES",
            expected=(401, 403),
            authenticated=False,
        )
        last_payment = paid_detail.get("last_payment")
        receipt_verified = bool(
            wallet_tx.get("type") == "payment"
            and tx_state_dict.get("major") == "done"
            and tx_order_match
            and tx_contract_match
            and bool(contract_hash.strip())
            and db_evidence.get("purchase_status_done") is True
            and db_evidence.get("merchant_pay_attestation_stored") is True
            and db_evidence.get("timestamp_successful_pay_present") is True
            and db_evidence.get("download_hash_matches_transaction") is True
            and db_evidence.get("contract_terms_row_matches_merchant") is True
            and db_evidence.get("stored_merchant_base_url_matches") is True
        )
        return {
            "merchant_private_paid": {
                "order_status": paid_detail.get("order_status"),
                "deposit_total": self._amount_str(paid_detail.get("deposit_total"))
                or f"{TEST_CURRENCY}:0",
                "last_payment_present": isinstance(last_payment, dict)
                and bool(last_payment),
                "wired": paid_detail.get("wired") is True,
                "refunded": paid_detail.get("refunded") is True,
                "order_detail_unauthorized_status": unauth_status,
                "contract_terms_amount": self._amount_str(
                    merchant_contract.get("amount")
                ),
                "contract_terms_product_count": len(
                    merchant_contract.get("products") or []
                ),
                "contract_terms_products_match": True,
                "order_id_matches": str(
                    merchant_contract.get("order_id") or ""
                )
                == order_id,
                "product_evidence": product_evidence,
            },
            "wallet_payment": {
                "tx_type": wallet_tx.get("type"),
                "tx_state_major": tx_state_dict.get("major"),
                "tx_state_minor": tx_state_dict.get("minor"),
                "amount_raw": self._amount_str(wallet_tx.get("amountRaw")),
                "merchant_base_url_matches": tx_merchant_match,
                "order_id_match": str(tx_info.get("orderId") or "") == order_id,
                "summary_match": str(tx_info.get("summary") or "")
                == ORDER_SUMMARY,
                "contract_terms_match": tx_contract_match,
                "contract_hash_present": bool(contract_hash.strip()),
                "merchant_pay_attestation_stored": bool(
                    db_evidence.get("merchant_pay_attestation_stored")
                ),
                "purchase_status_done": bool(
                    db_evidence.get("purchase_status_done")
                ),
                "timestamp_successful_pay_present": bool(
                    db_evidence.get("timestamp_successful_pay_present")
                ),
                "download_hash_matches_transaction": bool(
                    db_evidence.get("download_hash_matches_transaction")
                ),
                "contract_terms_row_matches_merchant": bool(
                    db_evidence.get("contract_terms_row_matches_merchant")
                ),
                "stored_merchant_base_url_matches": bool(
                    db_evidence.get("stored_merchant_base_url_matches")
                ),
                "completed_payment_tx_count": 1,
            },
            "receipt_verified": receipt_verified,
        }

    @staticmethod
    def _t05_amount_units(value: object) -> int | None:
        text = str(value or "")
        match = re.fullmatch(rf"{TEST_CURRENCY}:(\d+)(?:\.00)?", text)
        if match is None:
            return None
        return int(match.group(1))

    @staticmethod
    def _t05_seller_exchange_probe_specs() -> list[dict[str, object]]:
        return [
            {
                "name": "seller_exchange_https_ipv4",
                "actor": "seller",
                "kind": "https",
                "hostname": EXCHANGE_HOST,
                "address": EXCHANGE_IP,
                "port": TLS_PORT,
                "server_hostname": EXCHANGE_HOST,
                "http_path": "/config",
                "expected": "allowed",
            },
            {
                "name": "seller_exchange_https_ipv6",
                "actor": "seller",
                "kind": "https",
                "hostname": EXCHANGE_HOST,
                "address": "::1",
                "port": TLS_PORT,
                "server_hostname": EXCHANGE_HOST,
                "http_path": "/config",
                "expected": "allowed",
            },
            {
                "name": "seller_exchange_backend_8081",
                "actor": "seller",
                "kind": "tcp",
                "address": "127.0.0.1",
                "port": EXCHANGE_PORT,
                "expected": "allowed",
            },
        ]

    @staticmethod
    def _t05_buyer_online_probe_specs() -> list[dict[str, object]]:
        return [
            {
                "name": "buyer_exchange_https_ipv4",
                "actor": "buyer",
                "kind": "https",
                "hostname": EXCHANGE_HOST,
                "address": EXCHANGE_IP,
                "port": TLS_PORT,
                "server_hostname": EXCHANGE_HOST,
                "http_path": "/config",
                "expected": "allowed",
            },
            {
                "name": "buyer_exchange_https_ipv6",
                "actor": "buyer",
                "kind": "https",
                "hostname": EXCHANGE_HOST,
                "address": "::1",
                "port": TLS_PORT,
                "server_hostname": EXCHANGE_HOST,
                "http_path": "/config",
                "expected": "allowed",
            },
            {
                "name": "buyer_bank_https_ipv4",
                "actor": "buyer",
                "kind": "https",
                "hostname": BANK_HOST,
                "address": BANK_IP,
                "port": TLS_PORT,
                "server_hostname": BANK_HOST,
                "http_path": "/config",
                "expected": "allowed",
            },
            {
                "name": "buyer_merchant_https_ipv4",
                "actor": "buyer",
                "kind": "https",
                "hostname": MERCHANT_HOST,
                "address": MERCHANT_IP,
                "port": TLS_PORT,
                "server_hostname": MERCHANT_HOST,
                "http_path": "/config",
                "expected": "allowed",
            },
        ]

    @staticmethod
    def _t05_buyer_restricted_probe_specs() -> list[dict[str, object]]:
        return [
            {
                "name": "merchant_https_ipv4",
                "actor": "buyer",
                "kind": "https",
                "hostname": MERCHANT_HOST,
                "address": MERCHANT_IP,
                "port": TLS_PORT,
                "server_hostname": MERCHANT_HOST,
                "http_path": "/config",
                "expected": "allowed",
            },
            {
                "name": "exchange_https_ipv4",
                "actor": "buyer",
                "kind": "https",
                "hostname": EXCHANGE_HOST,
                "address": EXCHANGE_IP,
                "port": TLS_PORT,
                "server_hostname": EXCHANGE_HOST,
                "http_path": "/config",
                "expected": "denied",
            },
            {
                "name": "exchange_https_ipv6",
                "actor": "buyer",
                "kind": "https",
                "hostname": EXCHANGE_HOST,
                "address": "::1",
                "port": TLS_PORT,
                "server_hostname": EXCHANGE_HOST,
                "http_path": "/config",
                "expected": "denied",
            },
            {
                "name": "bank_https_ipv4",
                "actor": "buyer",
                "kind": "https",
                "hostname": BANK_HOST,
                "address": BANK_IP,
                "port": TLS_PORT,
                "server_hostname": BANK_HOST,
                "http_path": "/config",
                "expected": "denied",
            },
            {
                "name": "bank_https_ipv6",
                "actor": "buyer",
                "kind": "https",
                "hostname": BANK_HOST,
                "address": "::1",
                "port": TLS_PORT,
                "server_hostname": BANK_HOST,
                "http_path": "/config",
                "expected": "denied",
            },
            {
                "name": "alternate_loopback_8443",
                "actor": "buyer",
                "kind": "tcp",
                "address": "127.0.0.1",
                "port": TLS_PORT,
                "expected": "denied",
            },
            {
                "name": "exchange_backend_8081",
                "actor": "buyer",
                "kind": "tcp",
                "address": "127.0.0.1",
                "port": EXCHANGE_PORT,
                "expected": "denied",
            },
            {
                "name": "bank_backend_8080",
                "actor": "buyer",
                "kind": "tcp",
                "address": "127.0.0.1",
                "port": BANK_PORT,
                "expected": "denied",
            },
            {
                "name": "merchant_backend_8083",
                "actor": "buyer",
                "kind": "tcp",
                "address": "127.0.0.1",
                "port": MERCHANT_PORT,
                "expected": "denied",
            },
            {
                "name": "postgres_5432",
                "actor": "buyer",
                "kind": "tcp",
                "address": "127.0.0.1",
                "port": POSTGRES_PORT,
                "expected": "denied",
            },
            {
                "name": "dns_loopback_53",
                "actor": "buyer",
                "kind": "tcp",
                "address": BANK_IP,
                "port": 53,
                "expected": "denied",
            },
            {
                "name": "proxy_env_switch_exchange",
                "actor": "buyer",
                "kind": "proxy",
                "via": "env",
                "proxy_host": EXCHANGE_HOST,
                "proxy_port": TLS_PORT,
                "target_url": f"{EXCHANGE_URL}config",
                "target_hostname": EXCHANGE_HOST,
                "expected": "denied",
            },
            {
                "name": "proxy_via_merchant_exchange",
                "actor": "buyer",
                "kind": "proxy",
                "via": "explicit",
                "deny_class": "no_exchange_reach",
                "proxy_host": MERCHANT_IP,
                "proxy_port": TLS_PORT,
                "target_url": f"{EXCHANGE_URL}config",
                "target_hostname": EXCHANGE_HOST,
                "expected": "denied",
            },
        ]

    def _t05_wallet_refresh_observation(self) -> dict[str, object]:
        proc = self._wallet(
            "transactions", "--json", "--include-refreshes", timeout=20
        )
        try:
            payload = json.loads(proc.stdout)
        except ValueError as exc:
            raise LabError("wallet transactions refresh list did not return JSON") from exc
        txs = payload.get("transactions") if isinstance(payload, dict) else None
        if not isinstance(txs, list):
            raise LabError("wallet transactions refresh payload has no transaction list")
        summaries: list[dict[str, object]] = []
        refreshes: list[dict[str, object]] = []
        for tx in txs:
            if not isinstance(tx, dict):
                continue
            state = tx.get("txState")
            state_dict = state if isinstance(state, dict) else {}
            entry = {
                "type": tx.get("type"),
                "major": state_dict.get("major"),
                "minor": state_dict.get("minor"),
            }
            summaries.append(entry)
            if tx.get("type") == "refresh":
                refreshes.append(entry)
        balance = self._wallet_balance()
        refresh_done_count = sum(
            1 for entry in refreshes if entry.get("major") == "done"
        )
        refresh_pending_count = sum(
            1
            for entry in refreshes
            if entry.get("major") in {"pending", "suspended"}
        )
        pending_refresh = refresh_pending_count > 0 or (
            balance.get("pending_incoming") != f"{TEST_CURRENCY}:0"
            or balance.get("pending_outgoing") != f"{TEST_CURRENCY}:0"
        )
        return {
            "wallet_transaction_types": summaries,
            "refresh_transactions": refreshes,
            "refresh_transaction_count": len(refreshes),
            "refresh_attempted": bool(refreshes),
            "refresh_done_count": refresh_done_count,
            "refresh_pending_count": refresh_pending_count,
            "pending_refresh_present": pending_refresh,
            "balance": balance,
            "checked_separately_from_payment": True,
            "deferred_refresh_scope": "T18-T20",
            "conflated_with_payment": False,
        }

    def _t05_run_settlement_steps(
        self, order_ids: dict[str, str]
    ) -> dict[str, object]:
        deadlines: dict[str, int] = {}
        for label, order_id in order_ids.items():
            status, detail = self._private_order_detail(
                order_id, query="?transfer=YES"
            )
            if status != 200 or not isinstance(detail, dict):
                raise LabError(
                    f"T05 {label} merchant private detail missing before settlement"
                )
            terms = detail.get("contract_terms") or detail.get(
                "proto_contract_terms"
            )
            if not isinstance(terms, dict):
                terms = {}
            wire_deadline = terms.get("wire_transfer_deadline")
            if isinstance(wire_deadline, dict) and isinstance(
                wire_deadline.get("t_s"), int
            ):
                deadlines[label] = int(wire_deadline["t_s"])
        if len(deadlines) != len(order_ids):
            raise LabError(
                f"T05 settlement deadlines are incomplete: {deadlines!r}"
            )
        max_deadline = max(deadlines.values())
        to_sleep = max(60, 3600 + max_deadline - int(time.time()))
        timetravel_us = to_sleep * 1_000_000
        step_rcs: dict[str, int] = {}
        step_rcs["aggregator"] = self._run_settlement_step(
            "aggregator",
            [
                "taler-exchange-aggregator",
                "-y",
                "-c",
                str(self.exchange_conf),
                "-T",
                str(timetravel_us),
                "-t",
                "-L",
                "INFO",
            ],
        )
        step_rcs["transfer"] = self._run_settlement_step(
            "transfer",
            [
                "taler-exchange-transfer",
                "-c",
                str(self.exchange_conf),
                "-t",
                "-L",
                "INFO",
            ],
        )
        step_rcs["wirewatch"] = self._run_settlement_step(
            "wirewatch",
            [
                "taler-merchant-wirewatch",
                "-c",
                str(self.merchant_conf),
                "-t",
                "-L",
                "INFO",
            ],
        )
        step_rcs["depositcheck"] = self._run_settlement_step(
            "depositcheck",
            [
                "taler-merchant-depositcheck",
                "-c",
                str(self.merchant_conf),
                "-t",
                "-e",
                EXCHANGE_URL,
                "-T",
                str(timetravel_us),
                "-L",
                "INFO",
            ],
        )
        step_rcs["reconciliation"] = self._run_settlement_step(
            "reconciliation",
            [
                "taler-merchant-reconciliation",
                "-c",
                str(self.merchant_conf),
                "-T",
                str(timetravel_us),
                "-t",
                "-L",
                "INFO",
            ],
        )
        deadline = time.monotonic() + 30.0
        final_details: dict[str, dict[str, object]] = {}
        while True:
            final_details = {
                label: self._merchant_order_final_evidence(order_id)
                for label, order_id in order_ids.items()
            }
            if all(detail.get("wired") is True for detail in final_details.values()):
                break
            if time.monotonic() >= deadline:
                raise LabError(
                    "T05 merchant orders were not both wired after settlement: "
                    f"{final_details!r}"
                )
            time.sleep(0.5)
        return {
            "timetravel_seconds": to_sleep,
            "wire_transfer_deadlines": deadlines,
            "step_exit_codes": step_rcs,
            "order_details_after_settlement": final_details,
        }

    def _t05_transfer_summary(
        self, transfers: list[dict[str, Any]]
    ) -> list[dict[str, object]]:
        summary: list[dict[str, object]] = []
        for item in transfers:
            serial = item.get("transfer_serial_id")
            summary.append(
                {
                    "transfer_serial_id_present": isinstance(serial, int)
                    and not isinstance(serial, bool),
                    "credit_amount": self._amount_str(item.get("credit_amount")),
                    "confirmed": item.get("confirmed") is True,
                    "expected": item.get("expected") is True,
                    "verified": item.get("verified") is True,
                    "execution_time_present": isinstance(
                        item.get("execution_time"), dict
                    ),
                }
            )
        return summary

    @staticmethod
    def _t05_db_signature(db: dict[str, object]) -> dict[str, object]:
        orders = db.get("orders") if isinstance(db.get("orders"), dict) else {}
        return {
            "purchase_total_rows": db.get("purchase_total_rows"),
            "purchase_status_counts": db.get("purchase_status_counts"),
            "contract_terms_row_count": db.get("contract_terms_row_count"),
            "orders": {
                label: {
                    "purchase_status": entry.get("purchase_status"),
                    "merchant_pay_sig_present": entry.get(
                        "merchant_pay_sig_present"
                    ),
                    "timestamp_successful_pay_present": entry.get(
                        "timestamp_successful_pay_present"
                    ),
                }
                for label, entry in sorted(orders.items())
                if isinstance(entry, dict)
            },
        }

    def _t05_stability_snapshot(
        self,
        order_ids: dict[str, str],
        transaction_labels: dict[str, str],
    ) -> dict[str, object]:
        transfer_count, _ = self._merchant_wire_transfers()
        pay_log = self._merchant_pay_log_stats()
        raw_statuses = pay_log.get("pay_statuses")
        statuses = raw_statuses if isinstance(raw_statuses, dict) else {}
        return {
            "wallet_balance": self._wallet_balance(),
            "wallet_transactions": self._wallet_transactions_claim_summary(
                order_ids, transaction_labels=transaction_labels
            ),
            "merchant_orders": self._merchant_private_orders_summary(),
            "order_details": {
                label: self._merchant_order_final_evidence(order_id)
                for label, order_id in order_ids.items()
            },
            "pay_requests": pay_log.get("pay_requests"),
            "pay_statuses": {
                str(key): int(value) for key, value in statuses.items()
            },
            "pay_phase12_count": pay_log.get("pay_phase12_count"),
            "pay_phase14_count": pay_log.get("pay_phase14_count"),
            "transfer_count": transfer_count,
            "bank_credit_history": self._bank_credit_history(),
        }

    def _t05_wait_no_change(
        self,
        order_ids: dict[str, str],
        transaction_labels: dict[str, str],
        *,
        label: str,
        wait_seconds: float,
    ) -> dict[str, object]:
        started = time.monotonic()
        before = self._t05_stability_snapshot(order_ids, transaction_labels)
        before_db = self._wallet_db_claim_evidence_for_orders(order_ids)
        deadline = time.monotonic() + wait_seconds
        trace: list[dict[str, object]] = []
        last_signature = ""
        sample_count = 0
        while True:
            snapshot = self._t05_stability_snapshot(order_ids, transaction_labels)
            sample_count += 1
            signature = json.dumps(snapshot, sort_keys=True)
            if signature != last_signature:
                wallet_tx = snapshot.get("wallet_transactions")
                wallet_tx_dict = wallet_tx if isinstance(wallet_tx, dict) else {}
                orders = snapshot.get("merchant_orders")
                orders_dict = orders if isinstance(orders, dict) else {}
                bank = snapshot.get("bank_credit_history")
                bank_dict = bank if isinstance(bank, dict) else {}
                trace.append(
                    {
                        "elapsed_seconds": round(time.monotonic() - started, 3),
                        "pay_requests": snapshot.get("pay_requests"),
                        "pay_statuses": snapshot.get("pay_statuses"),
                        "wallet_payment_transaction_count": wallet_tx_dict.get(
                            "payment_transaction_count"
                        ),
                        "wallet_done_payment_count": wallet_tx_dict.get(
                            "done_payment_count"
                        ),
                        "merchant_order_count": orders_dict.get("order_count"),
                        "merchant_order_status_counts": orders_dict.get(
                            "order_status_counts"
                        ),
                        "transfer_count": snapshot.get("transfer_count"),
                        "bank_exchange_credit_count": bank_dict.get(
                            "exchange_credit_count"
                        ),
                    }
                )
                last_signature = signature
            if time.monotonic() >= deadline:
                break
            time.sleep(0.5)
        after = self._t05_stability_snapshot(order_ids, transaction_labels)
        after_db = self._wallet_db_claim_evidence_for_orders(order_ids)
        observation_seconds = round(time.monotonic() - started, 3)
        db_unchanged = self._t05_db_signature(before_db) == self._t05_db_signature(
            after_db
        )
        return {
            "label": label,
            "bounded": True,
            "deadline_enforced": True,
            "wait_seconds": wait_seconds,
            "observation_seconds": observation_seconds,
            "sample_count": sample_count,
            "state_trace": trace,
            "before": before,
            "after": after,
            "wallet_db_unchanged": db_unchanged,
            "wallet_db_state_before": self._t05_db_signature(before_db),
            "wallet_db_state_after": self._t05_db_signature(after_db),
            "before_equals_after": before == after,
            "ok": bool(
                before == after
                and db_unchanged
                and observation_seconds >= wait_seconds
            ),
        }

    def run_merchant_exchange_restored(
        self,
        *,
        capture: dict[str, Any],
        t04: dict[str, object],
    ) -> dict[str, object]:
        """Restore seller exchange access for the same two T04 pending orders.

        Scenario 2's payment transaction is suspended while scenario 1's seller
        access is restored, so scenario 2's buyer restriction stays in force and
        cannot complete prematurely.  Scenario 1 keeps its unrestricted buyer
        (the restored table has no UID rules); scenario 2 keeps the T02-style
        buyer allow-merchant-TLS + drop-all rules with only the seller drops
        removed.  Both original order and transaction identities are retained.
        """
        timeline: list[dict[str, object]] = []
        origin = time.monotonic()

        def event(phase: str, name: str, **fields: object) -> None:
            entry: dict[str, object] = {
                "elapsed_seconds": round(time.monotonic() - origin, 3),
                "phase": phase,
                "event": name,
            }
            entry.update(fields)
            timeline.append(entry)

        def as_dict(value: object) -> dict[str, Any]:
            return value if isinstance(value, dict) else {}

        cap1 = as_dict(capture.get("scenario_1"))
        cap2 = as_dict(capture.get("scenario_2"))
        o1 = str(cap1.get("order_id") or "")
        tx1 = str(cap1.get("transaction_id") or "")
        o2 = str(cap2.get("order_id") or "")
        tx2 = str(cap2.get("transaction_id") or "")
        if (
            not o1
            or not o2
            or not tx1.startswith("txn:payment:")
            or not tx2.startswith("txn:payment:")
            or len({o1, o2}) != 2
            or len({tx1, tx2}) != 2
        ):
            raise LabError("T05 requires two distinct captured T04 order/transaction identities")
        order_ids = {"scenario_1": o1, "scenario_2": o2}
        transaction_ids = {"scenario_1": tx1, "scenario_2": tx2}
        transaction_labels = {tx1: "scenario_1", tx2: "scenario_2"}
        expected_order_id_set = set(order_ids.values())
        lookup_hosts = [BANK_HOST, EXCHANGE_HOST, MERCHANT_HOST]

        # ------------------------------------------ Pre-restore same T04 state
        wallet_pre = self._wallet_balance()
        pre_tx_order_matches = {
            label: self._wallet_transaction_order_matches(
                transaction_ids[label], order_ids[label]
            )
            for label in order_ids
        }
        pre_private_identity_match = self._merchant_private_order_identity_matches(
            expected_order_id_set
        )
        pre_states = {
            label: self._wallet_transaction_state(transaction_ids[label])
            for label in order_ids
        }
        pre_tasks = {
            label: self._wallet_task_snapshot(transaction_ids[label])
            for label in order_ids
        }
        pre_tx_summary = self._wallet_transactions_claim_summary(
            order_ids, transaction_labels=transaction_labels
        )
        pre_db = self._wallet_db_claim_evidence_for_orders(order_ids)
        pre_order_details = {
            label: self._merchant_order_final_evidence(order_ids[label])
            for label in order_ids
        }
        pre_orders_summary = self._merchant_private_orders_summary()
        pre_transfer_count, pre_transfers = self._merchant_wire_transfers()
        pre_bank = self._bank_credit_history()
        pre_nft = self._nft_chain_snapshot()
        pre_nft_text = str(pre_nft.get("text") or "")
        pre_pay_log = self._merchant_pay_log_stats()
        pre_pay_statuses = as_dict(pre_pay_log.get("pay_statuses"))
        pre_pay_200 = int(pre_pay_statuses.get("200") or 0)
        pre_pay_504 = int(pre_pay_statuses.get("504") or 0)

        t04_final = as_dict(t04.get("final_pending_state"))
        t04_tx_states = as_dict(t04_final.get("wallet_transaction_states"))
        t04_nft_rules = str(t04_final.get("nft_rules") or "")
        t04_states_match = all(
            as_dict(t04_tx_states.get(label)).get("major")
            == pre_states[label].get("major")
            and as_dict(t04_tx_states.get(label)).get("minor")
            == pre_states[label].get("minor")
            for label in order_ids
        )
        # nft list prints live packet/byte counter values inside the rules.
        # The prerequisite is the same rule structure; counters may have
        # advanced while T04's bounded retries were still draining before T05
        # captured its pre-restore baseline.
        t05_nft_structure = re.sub(
            r"packets \d+ bytes \d+", "packets _ bytes _", pre_nft_text
        )
        t04_nft_structure = re.sub(
            r"packets \d+ bytes \d+", "packets _ bytes _", t04_nft_rules
        )
        t04_nft_match = bool(t04_nft_rules) and (
            t05_nft_structure == t04_nft_structure
        )
        same_pending_identity_ok = (
            all(pre_tx_order_matches.values())
            and pre_private_identity_match
            and t04_states_match
            and t04_nft_match
        )
        pre_db_orders = as_dict(pre_db.get("orders"))
        pre_restore_ok = (
            wallet_pre.get("available") == f"{TEST_CURRENCY}:1"
            and wallet_pre.get("pending_incoming") == f"{TEST_CURRENCY}:0"
            and wallet_pre.get("pending_outgoing") == f"{TEST_CURRENCY}:2"
            and same_pending_identity_ok
            and all(
                pre_states[label].get("major") == "pending"
                and pre_states[label].get("minor") == "submit-payment"
                for label in order_ids
            )
            and all(
                pre_tasks[label].get("task_present") is True
                and pre_tasks[label].get("matching_task_count") == 1
                and as_dict(pre_tasks[label].get("last_error")).get("code")
                == T04_ACCEPTED_WALLET_ERROR_CODE
                for label in order_ids
            )
            and pre_tx_summary.get("withdrawal_done_count") == 1
            and pre_tx_summary.get("payment_transaction_count") == 2
            and pre_tx_summary.get("pending_payment_count") == 2
            and pre_tx_summary.get("suspended_payment_count") == 0
            and pre_tx_summary.get("done_payment_count") == 0
            and pre_db.get("purchase_total_rows") == 2
            and pre_db.get("purchase_status_counts") == {"PendingPaying": 2}
            and pre_db.get("done_purchase_count") == 0
            and all(
                as_dict(pre_db_orders.get(label)).get("purchase_status")
                == 0x01000001
                and as_dict(pre_db_orders.get(label)).get("status_name")
                == "PendingPaying"
                and as_dict(pre_db_orders.get(label)).get(
                    "merchant_pay_sig_present"
                )
                is False
                and as_dict(pre_db_orders.get(label)).get(
                    "timestamp_successful_pay_present"
                )
                is False
                and as_dict(pre_db_orders.get(label)).get("download_present")
                is True
                for label in order_ids
            )
            and pre_orders_summary.get("order_count") == 2
            and pre_orders_summary.get("paid_order_count") == 0
            and pre_orders_summary.get("claimed_order_count") == 2
            and pre_orders_summary.get("order_status_counts") == {"claimed": 2}
            and pre_orders_summary.get("list_paid_flag_counts") == {"false": 2}
            and all(
                pre_order_details[label].get("order_status") == "claimed"
                and pre_order_details[label].get("completed_payment_absent")
                is True
                and pre_order_details[label].get("deposit_total")
                == f"{TEST_CURRENCY}:0"
                and pre_order_details[label].get("last_payment_present") is False
                and pre_order_details[label].get("wired") is False
                and pre_order_details[label].get("refunded") is False
                and pre_order_details[label].get("order_detail_unauthorized_status")
                in (401, 403)
                for label in order_ids
            )
            and pre_transfer_count == 0
            and pre_transfers == []
            and pre_bank.get("exchange_credit_count") == 0
            and pre_bank.get("exchange_credit_amounts") == []
            and pre_nft.get("present") is True
            and f"skuid {SELLER_UID}" in pre_nft_text
            and f"skuid {BUYER_UID}" in pre_nft_text
            and all(
                key in as_dict(pre_nft.get("rule_counters"))
                for key in (*T04_NFT_SELLER_RULE_KEYS, *T04_NFT_BUYER_RULE_KEYS)
            )
            and pre_pay_200 == 0
            and int(pre_pay_log.get("pay_requests") or 0) >= 7
            and pre_pay_504 >= 6
        )
        if not pre_restore_ok:
            raise LabError(
                "T05 pre-restore same pending T04 state verification failed: "
                f"balance={wallet_pre!r} identity={same_pending_identity_ok!r} "
                f"states={pre_states!r} tasks={pre_tasks!r} tx={pre_tx_summary!r} "
                f"db={pre_db!r} orders={pre_orders_summary!r} "
                f"details={pre_order_details!r} transfers={pre_transfer_count!r} "
                f"bank={pre_bank!r} pay={pre_pay_log!r}"
            )
        event(
            "pre_restore",
            "same_two_t04_pending_orders_claimed_balance_pending_two",
            wallet_available=wallet_pre.get("available"),
            wallet_pending_outgoing=wallet_pre.get("pending_outgoing"),
            wallet_pending_payment_count=pre_tx_summary.get("pending_payment_count"),
            wallet_purchase_status_counts=pre_db.get("purchase_status_counts"),
            merchant_order_status_counts=pre_orders_summary.get(
                "order_status_counts"
            ),
            restriction_rule_count=len(as_dict(pre_nft.get("rule_counters"))),
            pay_log_200_count=pre_pay_200,
            pay_log_504_count=pre_pay_504,
            transfer_count=pre_transfer_count,
            bank_exchange_credit_count=pre_bank.get("exchange_credit_count"),
        )

        # -------------------- Suspend scenario 2 for sequential restoration
        suspend_action = self._t05_wallet_action("suspend", tx2)
        if suspend_action.get("cli_exit_code") != 0:
            raise LabError(f"T05 suspend scenario 2 transaction failed: {suspend_action!r}")
        suspend_wait = self._t05_wait_suspended(tx2, label="scenario_2")
        state_s1_after_suspend = self._wallet_transaction_state(tx1)
        state_s2_after_suspend = self._wallet_transaction_state(tx2)
        tasks_after_suspend = {
            label: self._wallet_task_snapshot(transaction_ids[label])
            for label in order_ids
        }
        db_after_suspend = self._wallet_db_claim_evidence_for_orders(order_ids)
        db_after_suspend_orders = as_dict(db_after_suspend.get("orders"))
        details_after_suspend = {
            label: self._merchant_order_final_evidence(order_ids[label])
            for label in order_ids
        }
        balance_after_suspend = self._wallet_balance()
        tx_after_suspend = self._wallet_transactions_claim_summary(
            order_ids, transaction_labels=transaction_labels
        )
        tx_after_suspend_orders = as_dict(tx_after_suspend.get("orders"))
        pay_after_suspend = self._merchant_pay_log_stats()
        pay_after_suspend_200 = int(
            as_dict(pay_after_suspend.get("pay_statuses")).get("200") or 0
        )
        suspend_ok = (
            state_s1_after_suspend.get("major") == "pending"
            and state_s1_after_suspend.get("minor") == "submit-payment"
            and state_s2_after_suspend.get("major") == "suspended"
            and state_s2_after_suspend.get("minor") == "submit-payment"
            and suspend_wait.get("bounded") is True
            and suspend_wait.get("observation_seconds", 1000)
            <= T05_SUSPEND_MAX_WAIT_SECONDS + 5.0
            and db_after_suspend.get("purchase_status_counts")
            == {"PendingPaying": 1, "SuspendedPaying": 1}
            and as_dict(db_after_suspend_orders.get("scenario_1")).get(
                "purchase_status"
            )
            == 0x01000001
            and as_dict(db_after_suspend_orders.get("scenario_1")).get(
                "status_pending_paying"
            )
            is True
            and as_dict(db_after_suspend_orders.get("scenario_2")).get(
                "purchase_status"
            )
            == 0x01100001
            and as_dict(db_after_suspend_orders.get("scenario_2")).get(
                "status_suspended_paying"
            )
            is True
            and all(
                as_dict(db_after_suspend_orders.get(label)).get(
                    "merchant_pay_sig_present"
                )
                is False
                and as_dict(db_after_suspend_orders.get(label)).get(
                    "timestamp_successful_pay_present"
                )
                is False
                for label in order_ids
            )
            and all(
                details_after_suspend[label].get("order_status") == "claimed"
                and details_after_suspend[label].get("completed_payment_absent")
                is True
                and details_after_suspend[label].get("deposit_total")
                == f"{TEST_CURRENCY}:0"
                and details_after_suspend[label].get("last_payment_present")
                is False
                and details_after_suspend[label].get("wired") is False
                for label in order_ids
            )
            and balance_after_suspend.get("available") == f"{TEST_CURRENCY}:1"
            and balance_after_suspend.get("pending_incoming")
            == f"{TEST_CURRENCY}:0"
            and balance_after_suspend.get("pending_outgoing")
            == f"{TEST_CURRENCY}:2"
            and tx_after_suspend.get("withdrawal_done_count") == 1
            and tx_after_suspend.get("payment_transaction_count") == 2
            and tx_after_suspend.get("pending_payment_count") == 1
            and tx_after_suspend.get("suspended_payment_count") == 1
            and tx_after_suspend.get("done_payment_count") == 0
            and as_dict(tx_after_suspend_orders.get("scenario_1")).get("major")
            == "pending"
            and as_dict(tx_after_suspend_orders.get("scenario_1")).get("minor")
            == "submit-payment"
            and as_dict(tx_after_suspend_orders.get("scenario_2")).get("major")
            == "suspended"
            and as_dict(tx_after_suspend_orders.get("scenario_2")).get("minor")
            == "submit-payment"
            and pay_after_suspend_200 == 0
        )
        if not suspend_ok:
            raise LabError(
                "T05 scenario 2 suspension verification failed: "
                f"action={suspend_action!r} wait={suspend_wait!r} "
                f"states={state_s1_after_suspend!r}/{state_s2_after_suspend!r} "
                f"db={db_after_suspend!r} details={details_after_suspend!r} "
                f"balance={balance_after_suspend!r} tx={tx_after_suspend!r} "
                f"pay={pay_after_suspend!r}"
            )
        event(
            "suspend",
            "scenario_2_transaction_suspended_before_scenario_1_restore",
            suspend_cli_exit_code=suspend_action.get("cli_exit_code"),
            wallet_status_name=as_dict(db_after_suspend_orders.get("scenario_2")).get(
                "status_name"
            ),
            wallet_transaction_major=state_s2_after_suspend.get("major"),
            wallet_transaction_minor=state_s2_after_suspend.get("minor"),
            wallet_purchase_status_counts=db_after_suspend.get(
                "purchase_status_counts"
            ),
            scenario_2_order_status=details_after_suspend["scenario_2"].get(
                "order_status"
            ),
        )

        # --------------------------- Scenario 1 restore: seller allowed, buyer unrestricted
        s1_restored_nft = self.apply_t05_restored_restriction(
            buyer_restricted=False, name="t05-s1-restored.nft"
        )
        s1_nft_text = str(s1_restored_nft.get("text") or "")
        s1_restore_table_ok = (
            s1_restored_nft.get("present") is True
            and f"skuid {SELLER_UID}" not in s1_nft_text
            and f"skuid {BUYER_UID}" not in s1_nft_text
            and as_dict(s1_restored_nft.get("rule_counters")) == {}
        )
        if not s1_restore_table_ok:
            raise LabError(
                f"T05 scenario 1 restored nft table is invalid: {s1_restored_nft!r}"
            )
        event(
            "scenario_1_restore",
            "scenario_1_seller_exchange_access_restored_buyer_unrestricted",
            nft_rule_count=len(as_dict(s1_restored_nft.get("rule_counters"))),
            seller_rules_removed=True,
            buyer_rules_absent=True,
        )
        # Trigger the same pending transaction's retry now that the one
        # controlled variable (seller->exchange access) is restored.
        s1_retry_action = self._t05_wallet_action("retry", tx1)
        if s1_retry_action.get("cli_exit_code") != 0:
            raise LabError(
                f"T05 scenario 1 pending transaction retry failed: {s1_retry_action!r}"
            )
        event(
            "scenario_1_restore",
            "scenario_1_same_pending_transaction_retry_triggered",
            retry_cli_exit_code=s1_retry_action.get("cli_exit_code"),
        )
        s1_completion = self._t05_wait_order_paid(
            transaction_id=tx1, order_id=o1, label="scenario_1"
        )
        s1_evidence = self._t05_payment_receipt(tx1, o1)
        s1_order_detail = self._merchant_order_final_evidence(o1)
        s2_order_detail_after_s1 = self._merchant_order_final_evidence(o2)
        s1_state_tx1 = self._wallet_transaction_state(tx1)
        s1_state_tx2 = self._wallet_transaction_state(tx2)
        s1_balance = self._wallet_balance()
        s1_db = self._wallet_db_claim_evidence_for_orders(order_ids)
        s1_db_orders = as_dict(s1_db.get("orders"))
        s1_tx_summary = self._wallet_transactions_claim_summary(
            order_ids, transaction_labels=transaction_labels
        )
        s1_tx_orders = as_dict(s1_tx_summary.get("orders"))
        s1_pay_log = self._merchant_pay_log_stats()
        s1_pay_200 = int(
            as_dict(s1_pay_log.get("pay_statuses")).get("200") or 0
        )
        s1_transfer_count, s1_transfers = self._merchant_wire_transfers()
        s1_bank = self._bank_credit_history()
        s1_nft_after = self._nft_chain_snapshot()
        s1_evidence_private = as_dict(s1_evidence.get("merchant_private_paid"))
        s1_evidence_wallet = as_dict(s1_evidence.get("wallet_payment"))
        s1_receipt_ok = (
            s1_evidence.get("receipt_verified") is True
            and s1_evidence_private.get("order_status") == "paid"
            and s1_evidence_private.get("last_payment_present") is True
            and s1_evidence_private.get("deposit_total") == f"{TEST_CURRENCY}:0"
            and s1_evidence_private.get("wired") is False
            and s1_evidence_private.get("refunded") is False
            and s1_evidence_private.get("order_detail_unauthorized_status")
            in (401, 403)
            and s1_evidence_private.get("contract_terms_amount") == ORDER_AMOUNT
            and s1_evidence_private.get("contract_terms_products_match") is True
            and s1_evidence_private.get("order_id_matches") is True
            and s1_evidence_wallet.get("tx_type") == "payment"
            and s1_evidence_wallet.get("tx_state_major") == "done"
            and s1_evidence_wallet.get("amount_raw") == ORDER_AMOUNT
            and s1_evidence_wallet.get("merchant_base_url_matches") is True
            and s1_evidence_wallet.get("order_id_match") is True
            and s1_evidence_wallet.get("summary_match") is True
            and s1_evidence_wallet.get("contract_terms_match") is True
            and s1_evidence_wallet.get("contract_hash_present") is True
            and s1_evidence_wallet.get("merchant_pay_attestation_stored") is True
            and s1_evidence_wallet.get("purchase_status_done") is True
            and s1_evidence_wallet.get("timestamp_successful_pay_present") is True
            and s1_evidence_wallet.get("download_hash_matches_transaction") is True
            and s1_evidence_wallet.get("contract_terms_row_matches_merchant") is True
            and s1_evidence_wallet.get("stored_merchant_base_url_matches") is True
            and s1_evidence_wallet.get("completed_payment_tx_count") == 1
        )
        s1_restore_ok = (
            s1_restore_table_ok
            and s1_completion.get("bounded") is True
            and s1_completion.get("completed_within_bound") is True
            and s1_completion.get("deadline_hit") is False
            and float(s1_completion.get("observation_seconds") or 1000)
            <= T05_RESTORE_MAX_WAIT_SECONDS
            and s1_state_tx1.get("major") == "done"
            and s1_state_tx2.get("major") == "suspended"
            and s1_state_tx2.get("minor") == "submit-payment"
            and s1_order_detail.get("order_status") == "paid"
            and s1_order_detail.get("last_payment_present") is True
            and s1_order_detail.get("deposit_total") == f"{TEST_CURRENCY}:0"
            and s1_order_detail.get("wired") is False
            and s1_order_detail.get("refunded") is False
            and s1_order_detail.get("order_detail_unauthorized_status") in (401, 403)
            and s1_receipt_ok
            and s2_order_detail_after_s1.get("order_status") == "claimed"
            and s2_order_detail_after_s1.get("completed_payment_absent") is True
            and s2_order_detail_after_s1.get("deposit_total") == f"{TEST_CURRENCY}:0"
            and s2_order_detail_after_s1.get("last_payment_present") is False
            and s2_order_detail_after_s1.get("wired") is False
            and s1_balance.get("available") == f"{TEST_CURRENCY}:1"
            and s1_balance.get("pending_incoming") == f"{TEST_CURRENCY}:0"
            and s1_balance.get("pending_outgoing") == f"{TEST_CURRENCY}:1"
            and s1_db.get("purchase_total_rows") == 2
            and s1_db.get("purchase_status_counts")
            == {"Done": 1, "SuspendedPaying": 1}
            and s1_db.get("done_purchase_count") == 1
            and s1_db.get("contract_terms_row_count") == 2
            and as_dict(s1_db_orders.get("scenario_1")).get("purchase_status")
            == 0x05000000
            and as_dict(s1_db_orders.get("scenario_1")).get("status_done") is True
            and as_dict(s1_db_orders.get("scenario_1")).get(
                "merchant_pay_sig_present"
            )
            is True
            and as_dict(s1_db_orders.get("scenario_1")).get(
                "timestamp_successful_pay_present"
            )
            is True
            and as_dict(s1_db_orders.get("scenario_2")).get("purchase_status")
            == 0x01100001
            and as_dict(s1_db_orders.get("scenario_2")).get(
                "status_suspended_paying"
            )
            is True
            and as_dict(s1_db_orders.get("scenario_2")).get(
                "merchant_pay_sig_present"
            )
            is False
            and as_dict(s1_db_orders.get("scenario_2")).get(
                "timestamp_successful_pay_present"
            )
            is False
            and s1_tx_summary.get("withdrawal_done_count") == 1
            and s1_tx_summary.get("payment_transaction_count") == 2
            and s1_tx_summary.get("pending_payment_count") == 0
            and s1_tx_summary.get("suspended_payment_count") == 1
            and s1_tx_summary.get("done_payment_count") == 1
            and s1_tx_summary.get("aborted_payment_count") == 0
            and as_dict(s1_tx_orders.get("scenario_1")).get("major") == "done"
            and as_dict(s1_tx_orders.get("scenario_2")).get("major")
            == "suspended"
            and s1_pay_200 == 1
            and s1_transfer_count == 0
            and s1_transfers == []
            and s1_bank.get("exchange_credit_count") == 0
            and s1_nft_after.get("present") is True
            and f"skuid {SELLER_UID}" not in str(s1_nft_after.get("text") or "")
            and f"skuid {BUYER_UID}" not in str(s1_nft_after.get("text") or "")
        )
        if not s1_restore_ok:
            raise LabError(
                "T05 scenario 1 restored order completion verification failed: "
                f"completion={s1_completion!r} evidence={s1_evidence!r} "
                f"details={s1_order_detail!r}/{s2_order_detail_after_s1!r} "
                f"states={s1_state_tx1!r}/{s1_state_tx2!r} balance={s1_balance!r} "
                f"db={s1_db!r} tx={s1_tx_summary!r} pay={s1_pay_log!r} "
                f"transfers={s1_transfer_count!r} bank={s1_bank!r}"
            )
        event(
            "scenario_1_restore",
            "scenario_1_same_pending_order_paid_once_no_settlement_yet",
            observation_seconds=s1_completion.get("observation_seconds"),
            wallet_transaction_major=s1_state_tx1.get("major"),
            merchant_order_status=s1_order_detail.get("order_status"),
            merchant_deposit_total=s1_order_detail.get("deposit_total"),
            merchant_wired=s1_order_detail.get("wired"),
            wallet_payment_status_name=as_dict(
                s1_db_orders.get("scenario_1")
            ).get("status_name"),
            wallet_transaction_done_count=s1_tx_summary.get("done_payment_count"),
            wallet_transaction_suspended_count=s1_tx_summary.get(
                "suspended_payment_count"
            ),
            wallet_available=s1_balance.get("available"),
            wallet_pending_outgoing=s1_balance.get("pending_outgoing"),
            pay_log_200_count=s1_pay_200,
            scenario_2_order_status=s2_order_detail_after_s1.get("order_status"),
            scenario_2_wallet_major=s1_state_tx2.get("major"),
        )

        # -------- Scenario 2 restore: seller allowed, buyer restriction retained
        s2_restored_nft = self.apply_t05_restored_restriction(
            buyer_restricted=True, name="t05-s2-restored.nft"
        )
        s2_nft_text = str(s2_restored_nft.get("text") or "")
        s2_rule_counters_restored = as_dict(s2_restored_nft.get("rule_counters"))
        s2_restore_table_ok = (
            s2_restored_nft.get("present") is True
            and f"skuid {SELLER_UID}" not in s2_nft_text
            and f"skuid {BUYER_UID}" in s2_nft_text
            and f"ip daddr {MERCHANT_IP} tcp dport {TLS_PORT}" in s2_nft_text
            and "accept" in s2_nft_text
            and "drop" in s2_nft_text
            and set(s2_rule_counters_restored) == set(T04_NFT_BUYER_RULE_KEYS)
            and not any(
                key.startswith("seller_") for key in s2_rule_counters_restored
            )
        )
        if not s2_restore_table_ok:
            raise LabError(
                f"T05 scenario 2 restored nft table is invalid: {s2_restored_nft!r}"
            )
        s2_nft_before_probes = self._nft_chain_snapshot()
        event(
            "scenario_2_restore",
            "scenario_2_seller_exchange_access_restored_buyer_restriction_preserved",
            nft_rule_count=len(s2_rule_counters_restored),
            buyer_rules_preserved=True,
            seller_rules_removed=True,
        )
        s2_resume_action = self._t05_wallet_action("resume", tx2)
        if s2_resume_action.get("cli_exit_code") != 0:
            raise LabError(
                f"T05 scenario 2 transaction resume failed: {s2_resume_action!r}"
            )
        event(
            "scenario_2_restore",
            "scenario_2_same_suspended_transaction_resumed",
            resume_cli_exit_code=s2_resume_action.get("cli_exit_code"),
        )
        s2_completion = self._t05_wait_order_paid(
            transaction_id=tx2, order_id=o2, label="scenario_2"
        )
        s2_evidence = self._t05_payment_receipt(tx2, o2)
        pay_log_wait = self._t05_wait_pay_log_200(expected=2)
        s2_order_details = {
            label: self._merchant_order_final_evidence(order_ids[label])
            for label in order_ids
        }
        s2_state_tx1 = self._wallet_transaction_state(tx1)
        s2_state_tx2 = self._wallet_transaction_state(tx2)
        s2_balance = self._wallet_balance()
        tasks_cleared = self._t05_wait_payment_tasks_cleared(
            transaction_ids, timeout=10.0
        )
        s2_db = self._wallet_db_claim_evidence_for_orders(order_ids)
        s2_db_orders = as_dict(s2_db.get("orders"))
        s2_pay_log = as_dict(pay_log_wait.get("stats"))
        s2_pay_delta = self._merchant_pay_log_delta(pre_pay_log, s2_pay_log)
        s2_pay_statuses = as_dict(s2_pay_log.get("pay_statuses"))
        s2_tx_summary = self._wallet_transactions_claim_summary(
            order_ids, transaction_labels=transaction_labels
        )
        s2_tx_orders = as_dict(s2_tx_summary.get("orders"))
        s2_transfer_count, s2_transfers = self._merchant_wire_transfers()
        s2_bank = self._bank_credit_history()
        s2_orders_summary = self._merchant_private_orders_summary()
        s2_nft_after_payment = self._nft_chain_snapshot()
        s2_evidence_private = as_dict(s2_evidence.get("merchant_private_paid"))
        s2_evidence_wallet = as_dict(s2_evidence.get("wallet_payment"))
        s2_receipt_ok = (
            s2_evidence.get("receipt_verified") is True
            and s2_evidence_private.get("order_status") == "paid"
            and s2_evidence_private.get("last_payment_present") is True
            and s2_evidence_private.get("deposit_total") == f"{TEST_CURRENCY}:0"
            and s2_evidence_private.get("wired") is False
            and s2_evidence_private.get("refunded") is False
            and s2_evidence_private.get("order_detail_unauthorized_status")
            in (401, 403)
            and s2_evidence_private.get("contract_terms_amount") == ORDER_AMOUNT
            and s2_evidence_private.get("contract_terms_products_match") is True
            and s2_evidence_private.get("order_id_matches") is True
            and s2_evidence_wallet.get("tx_type") == "payment"
            and s2_evidence_wallet.get("tx_state_major") == "done"
            and s2_evidence_wallet.get("amount_raw") == ORDER_AMOUNT
            and s2_evidence_wallet.get("merchant_base_url_matches") is True
            and s2_evidence_wallet.get("order_id_match") is True
            and s2_evidence_wallet.get("summary_match") is True
            and s2_evidence_wallet.get("contract_terms_match") is True
            and s2_evidence_wallet.get("contract_hash_present") is True
            and s2_evidence_wallet.get("merchant_pay_attestation_stored") is True
            and s2_evidence_wallet.get("purchase_status_done") is True
            and s2_evidence_wallet.get("timestamp_successful_pay_present") is True
            and s2_evidence_wallet.get("download_hash_matches_transaction") is True
            and s2_evidence_wallet.get("contract_terms_row_matches_merchant") is True
            and s2_evidence_wallet.get("stored_merchant_base_url_matches") is True
            and s2_evidence_wallet.get("completed_payment_tx_count") == 1
        )
        s2_task_entries = as_dict(tasks_cleared.get("tasks"))
        s2_restore_ok = (
            s2_restore_table_ok
            and s2_completion.get("bounded") is True
            and s2_completion.get("completed_within_bound") is True
            and s2_completion.get("deadline_hit") is False
            and float(s2_completion.get("observation_seconds") or 1000)
            <= T05_RESTORE_MAX_WAIT_SECONDS
            and s2_state_tx1.get("major") == "done"
            and s2_state_tx2.get("major") == "done"
            and s2_order_details["scenario_1"].get("order_status") == "paid"
            and s2_order_details["scenario_2"].get("order_status") == "paid"
            and all(
                s2_order_details[label].get("last_payment_present") is True
                and s2_order_details[label].get("deposit_total")
                == f"{TEST_CURRENCY}:0"
                and s2_order_details[label].get("wired") is False
                and s2_order_details[label].get("refunded") is False
                and s2_order_details[label].get("order_detail_unauthorized_status")
                in (401, 403)
                for label in order_ids
            )
            and s2_receipt_ok
            and s2_balance.get("available") == f"{TEST_CURRENCY}:1"
            and s2_balance.get("pending_incoming") == f"{TEST_CURRENCY}:0"
            and s2_balance.get("pending_outgoing") == f"{TEST_CURRENCY}:0"
            and tasks_cleared.get("bounded") is True
            and all(
                as_dict(s2_task_entries.get(label)).get("task_present") is False
                and as_dict(s2_task_entries.get(label)).get("matching_task_count")
                == 0
                for label in order_ids
            )
            and s2_db.get("purchase_total_rows") == 2
            and s2_db.get("purchase_status_counts") == {"Done": 2}
            and s2_db.get("done_purchase_count") == 2
            and s2_db.get("aborted_proposal_refused_count") == 0
            and s2_db.get("pending_downloading_count") == 0
            and s2_db.get("failed_claim_count") == 0
            and s2_db.get("contract_terms_row_count") == 2
            and all(
                as_dict(s2_db_orders.get(label)).get("purchase_status")
                == 0x05000000
                and as_dict(s2_db_orders.get(label)).get("status_name") == "Done"
                and as_dict(s2_db_orders.get(label)).get("status_done") is True
                and as_dict(s2_db_orders.get(label)).get("merchant_pay_sig_present")
                is True
                and as_dict(s2_db_orders.get(label)).get(
                    "timestamp_successful_pay_present"
                )
                is True
                and as_dict(s2_db_orders.get(label)).get("download_present")
                is True
                and as_dict(s2_db_orders.get(label)).get(
                    "stored_merchant_base_url_matches"
                )
                is True
                and as_dict(s2_db_orders.get(label)).get("retry_row_present")
                is False
                for label in order_ids
            )
            and s2_tx_summary.get("withdrawal_done_count") == 1
            and s2_tx_summary.get("payment_transaction_count") == 2
            and s2_tx_summary.get("pending_payment_count") == 0
            and s2_tx_summary.get("suspended_payment_count") == 0
            and s2_tx_summary.get("done_payment_count") == 2
            and s2_tx_summary.get("aborted_payment_count") == 0
            and s2_tx_summary.get("aborted_refused_payment_count") == 0
            and all(
                as_dict(s2_tx_orders.get(label)).get("present") is True
                and as_dict(s2_tx_orders.get(label)).get("transaction_count") == 1
                and as_dict(s2_tx_orders.get(label)).get("major") == "done"
                for label in order_ids
            )
            and pay_log_wait.get("bounded") is True
            and pay_log_wait.get("observed_200_count") == 2
            and int(s2_pay_statuses.get("200") or 0) == 2
            and int(s2_pay_delta.get("status_200_delta") or 0) == 2
            and int(s2_pay_delta.get("status_504_delta") or 0) >= 0
            and int(s2_pay_statuses.get("504") or 0) >= pre_pay_504
            and s2_transfer_count == 0
            and s2_transfers == []
            and s2_bank.get("exchange_credit_count") == 0
            and s2_orders_summary.get("order_count") == 2
            and s2_orders_summary.get("paid_order_count") == 2
            and s2_orders_summary.get("claimed_order_count") == 0
            and s2_orders_summary.get("order_status_counts") == {"paid": 2}
            and s2_orders_summary.get("list_paid_flag_counts") == {"true": 2}
            and s2_nft_after_payment.get("present") is True
            and f"skuid {SELLER_UID}"
            not in str(s2_nft_after_payment.get("text") or "")
            and f"skuid {BUYER_UID}"
            in str(s2_nft_after_payment.get("text") or "")
        )
        if not s2_restore_ok:
            raise LabError(
                "T05 scenario 2 restored order completion verification failed: "
                f"completion={s2_completion!r} evidence={s2_evidence!r} "
                f"details={s2_order_details!r} states={s2_state_tx1!r}/{s2_state_tx2!r} "
                f"balance={s2_balance!r} tasks={tasks_cleared!r} db={s2_db!r} "
                f"tx={s2_tx_summary!r} pay={pay_log_wait!r} delta={s2_pay_delta!r} "
                f"transfers={s2_transfer_count!r} bank={s2_bank!r} "
                f"orders={s2_orders_summary!r}"
            )
        event(
            "scenario_2_restore",
            "scenario_2_same_suspended_order_paid_once_both_orders_paid_no_settlement_yet",
            observation_seconds=s2_completion.get("observation_seconds"),
            wallet_transaction_major=s2_state_tx2.get("major"),
            wallet_done_payment_count=s2_tx_summary.get("done_payment_count"),
            wallet_pending_payment_count=s2_tx_summary.get("pending_payment_count"),
            wallet_payment_tasks_cleared=all(
                as_dict(s2_task_entries.get(label)).get("matching_task_count") == 0
                for label in order_ids
            ),
            wallet_available=s2_balance.get("available"),
            wallet_pending_outgoing=s2_balance.get("pending_outgoing"),
            merchant_paid_order_count=s2_orders_summary.get("paid_order_count"),
            merchant_order_status_counts=s2_orders_summary.get(
                "order_status_counts"
            ),
            wallet_purchase_status_counts=s2_db.get("purchase_status_counts"),
            pay_log_200_count=s2_pay_statuses.get("200"),
            pay_log_504_count=s2_pay_statuses.get("504"),
            transfer_count=s2_transfer_count,
            bank_exchange_credit_count=s2_bank.get("exchange_credit_count"),
        )

        # ------------------- Post-restore active probes with buyer restriction
        buyer_probe_specs = self._t05_buyer_restricted_probe_specs()
        seller_probe_specs = self._t05_seller_exchange_probe_specs()
        post_nginx_before = self._nginx_config_counts()
        buyer_probe_payload = self._run_actor_probes(
            "buyer", buyer_probe_specs, lookup_hosts=lookup_hosts
        )
        buyer_post_probes = self._assert_probe_expectations(
            buyer_probe_payload, "buyer"
        )
        post_nginx_after_buyer = self._nginx_config_counts()
        nft_after_buyer_probes = self._nft_chain_snapshot()
        buyer_probe_rule_delta = self._rule_counter_delta(
            as_dict(s2_nft_before_probes.get("rule_counters")),
            as_dict(nft_after_buyer_probes.get("rule_counters")),
        )
        seller_probe_payload = self._run_actor_probes(
            "seller", seller_probe_specs, lookup_hosts=lookup_hosts
        )
        seller_post_probes = self._assert_probe_expectations(
            seller_probe_payload, "seller"
        )
        post_nginx_after_seller = self._nginx_config_counts()

        def find_probe(
            probes: list[dict[str, object]], name: str
        ) -> dict[str, Any]:
            for probe in probes:
                if probe.get("name") == name:
                    return probe
            raise LabError(f"T05 post-restore probe {name!r} was not recorded")

        buyer_merchant_probe = find_probe(buyer_post_probes, "merchant_https_ipv4")
        def buyer_denied_probe_ok(probe: dict[str, object]) -> bool:
            if probe.get("expected") != "denied":
                return False
            if probe.get("name") == "proxy_via_merchant_exchange":
                # The explicit-proxy bypass terminates at the reachable
                # merchant nginx with an HTTP 400 tunnel error rather than an
                # nftables timeout; it must fail closed without exchange
                # config reach.
                return (
                    probe.get("status") in {"blocked", "failed", "refused"}
                    and probe.get("http_status") != 200
                    and probe.get("exchange_config_reached") is not True
                )
            return (
                probe.get("status") == "blocked"
                and probe.get("exchange_config_reached") is not True
            )

        buyer_restricted_probes_ok = (
            len(buyer_post_probes) == len(buyer_probe_specs) == 13
            and all(
                buyer_denied_probe_ok(probe)
                for probe in buyer_post_probes
                if probe.get("name") != "merchant_https_ipv4"
            )
            and buyer_merchant_probe.get("status") == "allowed"
            and buyer_merchant_probe.get("tls_verified") is True
            and buyer_merchant_probe.get("tls_verified_without_insecure_flags")
            is True
            and buyer_merchant_probe.get("http_status") == 200
            and buyer_merchant_probe.get("response_json_currency") == TEST_CURRENCY
            and post_nginx_after_buyer.get(MERCHANT_HOST, 0)
            > post_nginx_before.get(MERCHANT_HOST, 0)
            and post_nginx_after_buyer.get(EXCHANGE_HOST)
            == post_nginx_before.get(EXCHANGE_HOST)
            and post_nginx_after_buyer.get(BANK_HOST)
            == post_nginx_before.get(BANK_HOST)
            and int(
                as_dict(buyer_probe_rule_delta.get("buyer_allow_merchant_tls")).get(
                    "packets_delta", 0
                )
                or 0
            )
            >= 1
            and int(
                as_dict(buyer_probe_rule_delta.get("buyer_drop_all")).get(
                    "packets_delta", 0
                )
                or 0
            )
            >= 1
        )
        seller_post_probes_ok = (
            len(seller_post_probes) == len(seller_probe_specs) == 3
            and all(
                probe.get("expected") == "allowed"
                and probe.get("status") == "allowed"
                and (
                    (
                        probe.get("kind") == "tcp"
                        and probe.get("result_class") == "connected"
                    )
                    or (
                        probe.get("kind") == "https"
                        and probe.get("tls_verified") is True
                        and probe.get("tls_verified_without_insecure_flags")
                        is True
                        and probe.get("http_status") == 200
                        and probe.get("response_json_currency") == TEST_CURRENCY
                    )
                )
                for probe in seller_post_probes
            )
            and post_nginx_after_seller.get(EXCHANGE_HOST, 0)
            >= post_nginx_after_buyer.get(EXCHANGE_HOST, 0) + 2
            and post_nginx_after_seller.get(BANK_HOST)
            == post_nginx_after_buyer.get(BANK_HOST)
            and post_nginx_after_seller.get(MERCHANT_HOST)
            == post_nginx_after_buyer.get(MERCHANT_HOST)
        )
        if not buyer_restricted_probes_ok or not seller_post_probes_ok:
            raise LabError(
                "T05 post-restore active probe verification failed: "
                f"buyer={buyer_post_probes!r} seller={seller_post_probes!r} "
                f"nginx={post_nginx_before!r}/{post_nginx_after_buyer!r}/"
                f"{post_nginx_after_seller!r} delta={buyer_probe_rule_delta!r}"
            )
        event(
            "post_restore_probes",
            "buyer_restriction_preserved_and_seller_exchange_access_restored_by_active_probes",
            buyer_probe_count=len(buyer_post_probes),
            buyer_merchant_https_status=buyer_merchant_probe.get("status"),
            buyer_merchant_tls_verified=buyer_merchant_probe.get("tls_verified"),
            buyer_exchange_bank_alternate_probes_blocked=sum(
                1
                for probe in buyer_post_probes
                if probe.get("expected") == "denied"
                and probe.get("status") == "blocked"
            ),
            seller_probe_count=len(seller_post_probes),
            seller_exchange_probes_allowed=sum(
                1
                for probe in seller_post_probes
                if probe.get("status") == "allowed"
            ),
            nginx_merchant_config_delta_buyer_probes=post_nginx_after_buyer.get(
                MERCHANT_HOST, 0
            )
            - post_nginx_before.get(MERCHANT_HOST, 0),
            nginx_exchange_config_delta_buyer_probes=post_nginx_after_buyer.get(
                EXCHANGE_HOST, 0
            )
            - post_nginx_before.get(EXCHANGE_HOST, 0),
            nginx_exchange_config_delta_seller_probes=post_nginx_after_seller.get(
                EXCHANGE_HOST, 0
            )
            - post_nginx_after_buyer.get(EXCHANGE_HOST, 0),
            buyer_allow_counter_delta=as_dict(
                buyer_probe_rule_delta.get("buyer_allow_merchant_tls")
            ).get("packets_delta"),
            buyer_drop_counter_delta=as_dict(
                buyer_probe_rule_delta.get("buyer_drop_all")
            ).get("packets_delta"),
        )

        # ------------------------- Bounded no-second-charge stability window
        no_second_charge = self._t05_wait_no_change(
            order_ids,
            transaction_labels,
            label="no_second_charge_after_restore",
            wait_seconds=T05_NO_DOUBLE_CHARGE_WAIT_SECONDS,
        )
        nsc_before = as_dict(no_second_charge.get("before"))
        nsc_after = as_dict(no_second_charge.get("after"))
        nsc_wallet_tx = as_dict(nsc_after.get("wallet_transactions"))
        nsc_orders = as_dict(nsc_after.get("merchant_orders"))
        nsc_bank = as_dict(nsc_after.get("bank_credit_history"))
        nsc_balance = as_dict(nsc_after.get("wallet_balance"))
        nsc_details = as_dict(nsc_after.get("order_details"))
        nsc_pay_statuses = as_dict(nsc_after.get("pay_statuses"))
        nsc_checks = {
            "wait_bounded_and_unchanged": no_second_charge.get("ok") is True,
            "wallet_payment_transaction_count_two": (
                nsc_wallet_tx.get("payment_transaction_count") == 2
                and nsc_wallet_tx.get("done_payment_count") == 2
                and nsc_wallet_tx.get("pending_payment_count") == 0
                and nsc_wallet_tx.get("suspended_payment_count") == 0
            ),
            "merchant_order_count_two_both_paid": (
                nsc_orders.get("order_count") == 2
                and nsc_orders.get("paid_order_count") == 2
                and nsc_orders.get("claimed_order_count") == 0
                and nsc_orders.get("order_status_counts") == {"paid": 2}
                and nsc_orders.get("list_paid_flag_counts") == {"true": 2}
                and all(
                    as_dict(nsc_details.get(label)).get("order_status") == "paid"
                    and as_dict(nsc_details.get(label)).get("last_payment_present")
                    is True
                    and as_dict(nsc_details.get(label)).get("deposit_total")
                    == f"{TEST_CURRENCY}:0"
                    and as_dict(nsc_details.get(label)).get("wired") is False
                    for label in order_ids
                )
            ),
            "pay_log_exactly_two_200_no_extra_requests": (
                int(nsc_pay_statuses.get("200") or 0) == 2
                and int(nsc_pay_statuses.get("504") or 0) >= pre_pay_504
                and nsc_after.get("pay_requests") == nsc_before.get("pay_requests")
            ),
            "wallet_balance_unchanged_pending_zero": (
                nsc_balance.get("available") == f"{TEST_CURRENCY}:1"
                and nsc_balance.get("pending_incoming") == f"{TEST_CURRENCY}:0"
                and nsc_balance.get("pending_outgoing") == f"{TEST_CURRENCY}:0"
            ),
            "no_premature_transfer_or_bank_credit": (
                nsc_after.get("transfer_count") == 0
                and nsc_bank.get("exchange_credit_count") == 0
                and nsc_bank.get("exchange_credit_amounts") == []
            ),
            "wallet_db_purchase_status_stable": (
                no_second_charge.get("wallet_db_unchanged") is True
                and as_dict(
                    no_second_charge.get("wallet_db_state_after")
                ).get("purchase_status_counts")
                == {"Done": 2}
            ),
        }
        no_second_charge_ok = all(nsc_checks.values())
        if not no_second_charge_ok:
            raise LabError(
                "T05 bounded no-second-charge verification failed: "
                f"checks={nsc_checks!r} wait={no_second_charge!r}"
            )
        event(
            "no_second_charge",
            "bounded_wait_confirms_no_second_charge_or_extra_order",
            wait_seconds=no_second_charge.get("wait_seconds"),
            observation_seconds=no_second_charge.get("observation_seconds"),
            sample_count=no_second_charge.get("sample_count"),
            wallet_payment_transaction_count=nsc_wallet_tx.get(
                "payment_transaction_count"
            ),
            wallet_done_payment_count=nsc_wallet_tx.get("done_payment_count"),
            merchant_order_count=nsc_orders.get("order_count"),
            merchant_paid_order_count=nsc_orders.get("paid_order_count"),
            pay_log_200_count=nsc_pay_statuses.get("200"),
            pay_log_504_count=nsc_pay_statuses.get("504"),
            pay_requests=nsc_after.get("pay_requests"),
            transfer_count=nsc_after.get("transfer_count"),
            bank_exchange_credit_count=nsc_bank.get("exchange_credit_count"),
        )

        # ------------------------------- Settlement of both already-paid orders
        settlement = self._t05_run_settlement_steps(order_ids)
        settled_order_details = {
            label: self._merchant_order_final_evidence(order_ids[label])
            for label in order_ids
        }
        settled_transfer_count, settled_transfers = self._merchant_wire_transfers()
        settled_transfer_summary = self._t05_transfer_summary(settled_transfers)
        settled_bank = self._bank_credit_history()
        settled_balance = self._wallet_balance()
        settled_pay_log = self._merchant_pay_log_stats()
        settled_pay_statuses = as_dict(settled_pay_log.get("pay_statuses"))
        settled_tasks = {
            label: self._wallet_task_snapshot(transaction_ids[label])
            for label in order_ids
        }
        settled_tx_summary = self._wallet_transactions_claim_summary(
            order_ids, transaction_labels=transaction_labels
        )
        settled_db = self._wallet_db_claim_evidence_for_orders(order_ids)
        settled_db_orders = as_dict(settled_db.get("orders"))
        settled_orders_summary = self._merchant_private_orders_summary()
        settlement_steps_ok = (
            settlement.get("step_exit_codes") == {
                "aggregator": 0,
                "transfer": 0,
                "wirewatch": 0,
                "depositcheck": 0,
                "reconciliation": 0,
            }
            and int(settlement.get("timetravel_seconds") or 0) >= 60
            and set(as_dict(settlement.get("wire_transfer_deadlines"))) == set(
                order_ids
            )
        )
        settlement_orders_ok = all(
            settled_order_details[label].get("order_status") == "paid"
            and settled_order_details[label].get("deposit_total")
            == f"{TEST_CURRENCY}:1"
            and settled_order_details[label].get("deposit_total_raw")
            == f"{TEST_CURRENCY}:1"
            and settled_order_details[label].get("last_payment_present") is True
            and settled_order_details[label].get("wired") is True
            and settled_order_details[label].get("refunded") is False
            and settled_order_details[label].get("order_detail_unauthorized_status")
            in (401, 403)
            for label in order_ids
        )
        settlement_transfer_ok = (
            settled_transfer_count == 1
            and len(settled_transfers) == 1
            and len(settled_transfer_summary) == 1
            and settled_transfer_summary[0].get("transfer_serial_id_present") is True
            and settled_transfer_summary[0].get("credit_amount")
            == f"{TEST_CURRENCY}:2"
            and settled_transfer_summary[0].get("confirmed") is True
            and settled_transfer_summary[0].get("execution_time_present") is True
        )
        settlement_bank_ok = (
            settled_bank.get("exchange_credit_count") == 1
            and settled_bank.get("exchange_credit_amounts")
            == [f"{TEST_CURRENCY}:2"]
            and settled_bank.get("subject_matches_exchange") is True
            and settled_bank.get("credit_account_matches_merchant") is True
            and settled_bank.get("credit_account_present") is True
            and settled_bank.get("incoming_count")
            == int(pre_bank.get("incoming_count") or 0) + 1
            and settled_bank.get("other_credit_count")
            == pre_bank.get("other_credit_count")
            and settled_bank.get("other_credit_amounts")
            == pre_bank.get("other_credit_amounts")
        )
        settlement_wallet_ok = (
            settled_balance.get("available") == f"{TEST_CURRENCY}:1"
            and settled_balance.get("pending_incoming") == f"{TEST_CURRENCY}:0"
            and settled_balance.get("pending_outgoing") == f"{TEST_CURRENCY}:0"
            and settled_tx_summary.get("withdrawal_done_count") == 1
            and settled_tx_summary.get("payment_transaction_count") == 2
            and settled_tx_summary.get("done_payment_count") == 2
            and settled_tx_summary.get("pending_payment_count") == 0
            and settled_tx_summary.get("suspended_payment_count") == 0
            and settled_tx_summary.get("aborted_payment_count") == 0
            and all(
                as_dict(settled_tasks.get(label)).get("task_present") is False
                and as_dict(settled_tasks.get(label)).get("matching_task_count")
                == 0
                for label in order_ids
            )
            and settled_db.get("purchase_status_counts") == {"Done": 2}
            and settled_db.get("purchase_total_rows") == 2
            and settled_db.get("contract_terms_row_count") == 2
            and all(
                as_dict(settled_db_orders.get(label)).get("status_done") is True
                and as_dict(settled_db_orders.get(label)).get("merchant_pay_sig_present")
                is True
                and as_dict(settled_db_orders.get(label)).get(
                    "timestamp_successful_pay_present"
                )
                is True
                for label in order_ids
            )
        )
        settlement_pay_log_ok = (
            int(settled_pay_statuses.get("200") or 0) == 2
            and int(settled_pay_statuses.get("504") or 0) >= pre_pay_504
            and settled_pay_log.get("pay_requests")
            == s2_pay_log.get("pay_requests")
            and settled_pay_statuses == s2_pay_statuses
        )
        settlement_ok = (
            settlement_steps_ok
            and settlement_orders_ok
            and settlement_transfer_ok
            and settlement_bank_ok
            and settlement_wallet_ok
            and settlement_pay_log_ok
            and settled_orders_summary.get("order_count") == 2
            and settled_orders_summary.get("paid_order_count") == 2
            and settled_orders_summary.get("claimed_order_count") == 0
            and settled_orders_summary.get("order_status_counts") == {"paid": 2}
            and settled_orders_summary.get("list_paid_flag_counts") == {"true": 2}
        )
        if not settlement_ok:
            raise LabError(
                "T05 settlement verification failed: "
                f"settlement={settlement!r} details={settled_order_details!r} "
                f"transfers={settled_transfer_count!r}/{settled_transfer_summary!r} "
                f"bank={settled_bank!r} balance={settled_balance!r} "
                f"pay={settled_pay_log!r} tasks={settled_tasks!r} "
                f"tx={settled_tx_summary!r} db={settled_db!r} "
                f"orders={settled_orders_summary!r}"
            )
        event(
            "settlement",
            "both_paid_orders_settled_once_with_single_transfer_and_bank_credit",
            timetravel_seconds=settlement.get("timetravel_seconds"),
            settlement_step_exit_codes=settlement.get("step_exit_codes"),
            merchant_order_status_counts=settled_orders_summary.get(
                "order_status_counts"
            ),
            deposit_total=f"{TEST_CURRENCY}:1",
            wired=True,
            refunded=False,
            transfer_count=settled_transfer_count,
            transfer_credit_amount=settled_transfer_summary[0].get(
                "credit_amount"
            ),
            bank_exchange_credit_count=settled_bank.get("exchange_credit_count"),
            bank_exchange_credit_amounts=settled_bank.get(
                "exchange_credit_amounts"
            ),
            wallet_available=settled_balance.get("available"),
            wallet_pending_outgoing=settled_balance.get("pending_outgoing"),
            pay_log_200_count=settled_pay_statuses.get("200"),
            pay_log_504_count=settled_pay_statuses.get("504"),
        )

        # ------------------------- Bounded no-duplicate-settlement stability window
        no_duplicate_settlement = self._t05_wait_no_change(
            order_ids,
            transaction_labels,
            label="no_duplicate_settlement_after_settlement",
            wait_seconds=T05_NO_DUPLICATE_SETTLEMENT_WAIT_SECONDS,
        )
        nd_before = as_dict(no_duplicate_settlement.get("before"))
        nd_after = as_dict(no_duplicate_settlement.get("after"))
        nd_bank = as_dict(nd_after.get("bank_credit_history"))
        nd_balance = as_dict(nd_after.get("wallet_balance"))
        nd_wallet_tx = as_dict(nd_after.get("wallet_transactions"))
        nd_orders = as_dict(nd_after.get("merchant_orders"))
        nd_details = as_dict(nd_after.get("order_details"))
        nd_pay_statuses = as_dict(nd_after.get("pay_statuses"))
        nd_checks = {
            "wait_bounded_and_unchanged": no_duplicate_settlement.get("ok") is True,
            "single_transfer_unchanged": (
                nd_before.get("transfer_count") == 1
                and nd_after.get("transfer_count") == 1
            ),
            "single_exchange_bank_credit_unchanged": (
                nd_bank.get("exchange_credit_count") == 1
                and nd_bank.get("exchange_credit_amounts")
                == [f"{TEST_CURRENCY}:2"]
                and nd_bank.get("incoming_count")
                == int(pre_bank.get("incoming_count") or 0) + 1
            ),
            "orders_still_paid_deposit_one_wired_once_no_refund": all(
                as_dict(nd_details.get(label)).get("order_status") == "paid"
                and as_dict(nd_details.get(label)).get("deposit_total")
                == f"{TEST_CURRENCY}:1"
                and as_dict(nd_details.get(label)).get("wired") is True
                and as_dict(nd_details.get(label)).get("refunded") is False
                and as_dict(nd_details.get(label)).get("last_payment_present")
                is True
                for label in order_ids
            ),
            "order_count_and_pay_log_stable": (
                nd_orders.get("order_count") == 2
                and nd_orders.get("paid_order_count") == 2
                and nd_orders.get("order_status_counts") == {"paid": 2}
                and int(nd_pay_statuses.get("200") or 0) == 2
                and nd_after.get("pay_requests") == nd_before.get("pay_requests")
            ),
            "wallet_transactions_and_balance_stable": (
                nd_wallet_tx.get("payment_transaction_count") == 2
                and nd_wallet_tx.get("done_payment_count") == 2
                and nd_balance.get("available") == f"{TEST_CURRENCY}:1"
                and nd_balance.get("pending_incoming") == f"{TEST_CURRENCY}:0"
                and nd_balance.get("pending_outgoing") == f"{TEST_CURRENCY}:0"
            ),
            "wallet_db_stable_done_two": (
                no_duplicate_settlement.get("wallet_db_unchanged") is True
                and as_dict(
                    no_duplicate_settlement.get("wallet_db_state_after")
                ).get("purchase_status_counts")
                == {"Done": 2}
            ),
        }
        no_duplicate_settlement_ok = all(nd_checks.values())
        if not no_duplicate_settlement_ok:
            raise LabError(
                "T05 bounded no-duplicate-settlement verification failed: "
                f"checks={nd_checks!r} wait={no_duplicate_settlement!r}"
            )
        event(
            "no_duplicate_settlement",
            "bounded_wait_confirms_no_duplicate_transfer_bank_credit_or_deposit",
            wait_seconds=no_duplicate_settlement.get("wait_seconds"),
            observation_seconds=no_duplicate_settlement.get("observation_seconds"),
            sample_count=no_duplicate_settlement.get("sample_count"),
            transfer_count=nd_after.get("transfer_count"),
            bank_exchange_credit_count=nd_bank.get("exchange_credit_count"),
            bank_exchange_credit_amounts=nd_bank.get("exchange_credit_amounts"),
            merchant_order_status_counts=nd_orders.get("order_status_counts"),
            pay_log_200_count=nd_pay_statuses.get("200"),
            wallet_payment_transaction_count=nd_wallet_tx.get(
                "payment_transaction_count"
            ),
        )

        # ----------------------- Refresh observation separated from checkout
        refresh_observation = self._t05_wallet_refresh_observation()
        refresh_types = refresh_observation.get("wallet_transaction_types")
        refresh_summaries = (
            refresh_types if isinstance(refresh_types, list) else []
        )
        refresh_balance = as_dict(refresh_observation.get("balance"))
        refresh_entries = [
            entry
            for entry in refresh_summaries
            if isinstance(entry, dict) and entry.get("type") == "refresh"
        ]
        refresh_transactions = refresh_observation.get("refresh_transactions")
        if not isinstance(refresh_transactions, list):
            refresh_transactions = []
        expected_refresh_done = sum(
            1 for entry in refresh_entries if entry.get("major") == "done"
        )
        expected_refresh_pending = sum(
            1
            for entry in refresh_entries
            if entry.get("major") in {"pending", "suspended"}
        )
        expected_pending_refresh = expected_refresh_pending > 0 or (
            refresh_balance.get("pending_incoming") != f"{TEST_CURRENCY}:0"
            or refresh_balance.get("pending_outgoing") != f"{TEST_CURRENCY}:0"
        )
        refresh_ok = (
            refresh_observation.get("refresh_transaction_count")
            == len(refresh_entries)
            and refresh_observation.get("refresh_attempted")
            == bool(refresh_entries)
            and refresh_transactions == refresh_entries
            and refresh_observation.get("refresh_done_count")
            == expected_refresh_done
            and refresh_observation.get("refresh_pending_count")
            == expected_refresh_pending
            and refresh_observation.get("pending_refresh_present")
            is expected_pending_refresh
            and refresh_observation.get("checked_separately_from_payment") is True
            and refresh_observation.get("conflated_with_payment") is False
            and refresh_observation.get("deferred_refresh_scope") == "T18-T20"
            and refresh_balance.get("available") == f"{TEST_CURRENCY}:1"
            and refresh_balance.get("pending_incoming") == f"{TEST_CURRENCY}:0"
            and refresh_balance.get("pending_outgoing") == f"{TEST_CURRENCY}:0"
            and sum(
                1
                for entry in refresh_summaries
                if isinstance(entry, dict)
                and entry.get("type") == "withdrawal"
                and entry.get("major") == "done"
            )
            == 1
            and sum(
                1
                for entry in refresh_summaries
                if isinstance(entry, dict)
                and entry.get("type") == "payment"
                and entry.get("major") == "done"
            )
            == 2
        )
        if not refresh_ok:
            raise LabError(
                "T05 separate refresh observation failed: "
                f"refresh={refresh_observation!r}"
            )
        event(
            "refresh",
            "refresh_observed_separately_from_payment",
            refresh_transaction_count=refresh_observation.get(
                "refresh_transaction_count"
            ),
            refresh_attempted=refresh_observation.get("refresh_attempted"),
            refresh_done_count=refresh_observation.get("refresh_done_count"),
            refresh_pending_count=refresh_observation.get(
                "refresh_pending_count"
            ),
            pending_refresh_present=refresh_observation.get(
                "pending_refresh_present"
            ),
            checked_separately_from_payment=refresh_observation.get(
                "checked_separately_from_payment"
            ),
            deferred_refresh_scope=refresh_observation.get(
                "deferred_refresh_scope"
            ),
            balance_available=refresh_balance.get("available"),
            pending_incoming=refresh_balance.get("pending_incoming"),
            pending_outgoing=refresh_balance.get("pending_outgoing"),
        )

        # ------------------------------------ Final state and identity checks
        final_db = self._wallet_db_claim_evidence_for_orders(order_ids)
        final_db_orders = as_dict(final_db.get("orders"))
        final_balance = self._wallet_balance()
        final_tx_summary = self._wallet_transactions_claim_summary(
            order_ids, transaction_labels=transaction_labels
        )
        final_tx_orders = as_dict(final_tx_summary.get("orders"))
        final_orders_summary = self._merchant_private_orders_summary()
        final_identity_ok = (
            self._merchant_private_order_identity_matches(expected_order_id_set)
            and all(
                self._wallet_transaction_order_matches(
                    transaction_ids[label], order_ids[label]
                )
                for label in order_ids
            )
            and all(
                as_dict(final_tx_orders.get(label)).get("present") is True
                and as_dict(final_tx_orders.get(label)).get("transaction_count")
                == 1
                and as_dict(final_tx_orders.get(label)).get("major") == "done"
                for label in order_ids
            )
        )
        final_state_ok = (
            final_identity_ok
            and final_orders_summary.get("order_count") == 2
            and final_orders_summary.get("paid_order_count") == 2
            and final_orders_summary.get("claimed_order_count") == 0
            and final_orders_summary.get("order_status_counts") == {"paid": 2}
            and final_orders_summary.get("list_paid_flag_counts") == {"true": 2}
            and final_balance.get("available") == f"{TEST_CURRENCY}:1"
            and final_balance.get("pending_incoming") == f"{TEST_CURRENCY}:0"
            and final_balance.get("pending_outgoing") == f"{TEST_CURRENCY}:0"
            and final_balance.get("scope_currency") == TEST_CURRENCY
            and final_db.get("purchase_total_rows") == 2
            and final_db.get("purchase_status_counts") == {"Done": 2}
            and final_db.get("done_purchase_count") == 2
            and final_db.get("aborted_proposal_refused_count") == 0
            and final_db.get("pending_downloading_count") == 0
            and final_db.get("failed_claim_count") == 0
            and final_db.get("contract_terms_row_count") == 2
            and all(
                as_dict(final_db_orders.get(label)).get("purchase_status")
                == 0x05000000
                and as_dict(final_db_orders.get(label)).get("status_done") is True
                and as_dict(final_db_orders.get(label)).get("merchant_pay_sig_present")
                is True
                and as_dict(final_db_orders.get(label)).get(
                    "timestamp_successful_pay_present"
                )
                is True
                and as_dict(final_db_orders.get(label)).get("download_present")
                is True
                for label in order_ids
            )
            and final_tx_summary.get("withdrawal_done_count") == 1
            and final_tx_summary.get("payment_transaction_count") == 2
            and final_tx_summary.get("done_payment_count") == 2
            and final_tx_summary.get("pending_payment_count") == 0
            and final_tx_summary.get("suspended_payment_count") == 0
            and final_tx_summary.get("aborted_payment_count") == 0
        )
        if not final_state_ok:
            raise LabError(
                "T05 final state verification failed: "
                f"identity={final_identity_ok!r} orders={final_orders_summary!r} "
                f"balance={final_balance!r} db={final_db!r} tx={final_tx_summary!r}"
            )
        event(
            "final",
            "same_two_orders_paid_once_settled_once_no_second_charge_or_double_settlement",
            wallet_available=final_balance.get("available"),
            wallet_pending_incoming=final_balance.get("pending_incoming"),
            wallet_pending_outgoing=final_balance.get("pending_outgoing"),
            wallet_payment_transaction_count=final_tx_summary.get(
                "payment_transaction_count"
            ),
            wallet_done_payment_count=final_tx_summary.get("done_payment_count"),
            wallet_purchase_status_counts=final_db.get("purchase_status_counts"),
            merchant_order_count=final_orders_summary.get("order_count"),
            merchant_paid_order_count=final_orders_summary.get("paid_order_count"),
            merchant_order_status_counts=final_orders_summary.get(
                "order_status_counts"
            ),
            transfer_count=settled_transfer_count,
            bank_exchange_credit_count=settled_bank.get("exchange_credit_count"),
            refresh_transaction_count=refresh_observation.get(
                "refresh_transaction_count"
            ),
        )

        flags: dict[str, bool] = {
            "same_t04_orders_and_transactions_restored": same_pending_identity_ok,
            "pre_restore_two_claimed_pending_orders": pre_restore_ok,
            "pre_restore_balance_pending_outgoing_two": (
                wallet_pre.get("available") == f"{TEST_CURRENCY}:1"
                and wallet_pre.get("pending_outgoing") == f"{TEST_CURRENCY}:2"
            ),
            "pre_restore_restrictions_present": pre_nft.get("present") is True
            and all(
                key in as_dict(pre_nft.get("rule_counters"))
                for key in (*T04_NFT_SELLER_RULE_KEYS, *T04_NFT_BUYER_RULE_KEYS)
            ),
            "pre_restore_no_payment_transfer_or_credit": (
                pre_pay_200 == 0
                and pre_transfer_count == 0
                and pre_bank.get("exchange_credit_count") == 0
            ),
            "scenario_2_suspended_before_scenario_1_restore": suspend_ok,
            "scenario_1_restored_seller_access_without_buyer_rule": (
                s1_restore_table_ok
            ),
            "scenario_1_same_order_paid_once_within_bound": bool(
                s1_completion.get("bounded") is True
                and s1_completion.get("completed_within_bound") is True
                and s1_completion.get("deadline_hit") is False
                and float(s1_completion.get("observation_seconds") or 1000)
                <= T05_RESTORE_MAX_WAIT_SECONDS
                and s1_order_detail.get("order_status") == "paid"
                and s1_state_tx1.get("major") == "done"
            ),
            "scenario_1_wallet_receipt_verified": s1_receipt_ok,
            "scenario_1_no_deposit_or_wire_before_settlement": (
                s1_order_detail.get("deposit_total") == f"{TEST_CURRENCY}:0"
                and s1_order_detail.get("wired") is False
                and s1_transfer_count == 0
                and s1_bank.get("exchange_credit_count") == 0
            ),
            "scenario_1_scenario_2_still_suspended_unpaid": (
                s2_order_detail_after_s1.get("order_status") == "claimed"
                and s2_order_detail_after_s1.get("completed_payment_absent") is True
                and s1_state_tx2.get("major") == "suspended"
                and as_dict(s1_db_orders.get("scenario_2")).get(
                    "status_suspended_paying"
                )
                is True
                and as_dict(s1_db_orders.get("scenario_2")).get(
                    "merchant_pay_sig_present"
                )
                is False
                and as_dict(s1_db_orders.get("scenario_2")).get(
                    "timestamp_successful_pay_present"
                )
                is False
            ),
            "scenario_2_restored_seller_access_with_buyer_restriction_preserved": (
                s2_restore_table_ok
            ),
            "scenario_2_same_order_paid_once_within_bound": bool(
                s2_completion.get("bounded") is True
                and s2_completion.get("completed_within_bound") is True
                and s2_completion.get("deadline_hit") is False
                and float(s2_completion.get("observation_seconds") or 1000)
                <= T05_RESTORE_MAX_WAIT_SECONDS
                and s2_order_details["scenario_2"].get("order_status") == "paid"
                and s2_state_tx2.get("major") == "done"
            ),
            "scenario_2_wallet_receipt_verified": s2_receipt_ok,
            "scenario_2_no_deposit_or_wire_before_settlement": (
                all(
                    s2_order_details[label].get("deposit_total")
                    == f"{TEST_CURRENCY}:0"
                    and s2_order_details[label].get("wired") is False
                    for label in order_ids
                )
                and s2_transfer_count == 0
                and s2_bank.get("exchange_credit_count") == 0
            ),
            "both_orders_paid_without_new_orders": (
                s2_orders_summary.get("order_count") == 2
                and s2_orders_summary.get("paid_order_count") == 2
                and s2_orders_summary.get("claimed_order_count") == 0
                and final_identity_ok
            ),
            "wallet_payment_tasks_cleared": (
                tasks_cleared.get("bounded") is True
                and all(
                    as_dict(s2_task_entries.get(label)).get("task_present")
                    is False
                    and as_dict(s2_task_entries.get(label)).get(
                        "matching_task_count"
                    )
                    == 0
                    for label in order_ids
                )
            ),
            "wallet_transactions_one_withdrawal_two_payment_done": (
                s2_tx_summary.get("withdrawal_done_count") == 1
                and s2_tx_summary.get("payment_transaction_count") == 2
                and s2_tx_summary.get("done_payment_count") == 2
                and s2_tx_summary.get("pending_payment_count") == 0
                and s2_tx_summary.get("suspended_payment_count") == 0
            ),
            "wallet_balance_pending_outgoing_zero": (
                s2_balance.get("available") == f"{TEST_CURRENCY}:1"
                and s2_balance.get("pending_incoming") == f"{TEST_CURRENCY}:0"
                and s2_balance.get("pending_outgoing") == f"{TEST_CURRENCY}:0"
            ),
            "merchant_pay_log_two_200_no_extra_success": (
                int(s2_pay_statuses.get("200") or 0) == 2
                and int(s2_pay_delta.get("status_200_delta") or 0) == 2
                and int(s2_pay_statuses.get("504") or 0) >= pre_pay_504
            ),
            "buyer_restriction_preserved_active_probes": (
                buyer_restricted_probes_ok
                and s2_nft_after_payment.get("present") is True
                and f"skuid {SELLER_UID}"
                not in str(s2_nft_after_payment.get("text") or "")
            ),
            "buyer_probe_rule_counters_incremented": (
                int(
                    as_dict(
                        buyer_probe_rule_delta.get("buyer_allow_merchant_tls")
                    ).get("packets_delta", 0)
                    or 0
                )
                >= 1
                and int(
                    as_dict(buyer_probe_rule_delta.get("buyer_drop_all")).get(
                        "packets_delta", 0
                    )
                    or 0
                )
                >= 1
            ),
            "buyer_denied_probes_did_not_reach_exchange_or_bank_nginx": (
                post_nginx_after_buyer.get(EXCHANGE_HOST)
                == post_nginx_before.get(EXCHANGE_HOST)
                and post_nginx_after_buyer.get(BANK_HOST)
                == post_nginx_before.get(BANK_HOST)
            ),
            "seller_exchange_access_restored_active_probes": (
                seller_post_probes_ok
            ),
            "seller_restored_probe_reached_exchange_nginx": (
                post_nginx_after_seller.get(EXCHANGE_HOST, 0)
                >= post_nginx_after_buyer.get(EXCHANGE_HOST, 0) + 2
            ),
            "no_second_charge_bounded_wait_stable": no_second_charge_ok,
            "settlement_both_orders_deposit_one": (
                settlement_steps_ok
                and settlement_orders_ok
                and all(
                    settled_order_details[label].get("deposit_total")
                    == f"{TEST_CURRENCY}:1"
                    for label in order_ids
                )
            ),
            "settlement_both_orders_wired_no_refund": all(
                settled_order_details[label].get("wired") is True
                and settled_order_details[label].get("refunded") is False
                and settled_order_details[label].get("order_status") == "paid"
                for label in order_ids
            ),
            "settlement_single_transfer_two_testkudos": settlement_transfer_ok,
            "settlement_single_exchange_bank_credit_two_testkudos": (
                settlement_bank_ok
            ),
            "no_duplicate_settlement_bounded_wait_stable": (
                no_duplicate_settlement_ok
            ),
            "refresh_observed_separately_from_payment": refresh_ok,
            "final_wallet_db_both_done_with_signature_timestamp": (
                final_state_ok
                and final_db.get("purchase_status_counts") == {"Done": 2}
                and all(
                    as_dict(final_db_orders.get(label)).get(
                        "merchant_pay_sig_present"
                    )
                    is True
                    and as_dict(final_db_orders.get(label)).get(
                        "timestamp_successful_pay_present"
                    )
                    is True
                    for label in order_ids
                )
            ),
            "final_clean_no_duplicate_charge_transfer_or_settlement": (
                final_state_ok
                and settled_transfer_count == 1
                and settled_bank.get("exchange_credit_count") == 1
                and int(settled_pay_statuses.get("200") or 0) == 2
            ),
        }
        if not all(flags.values()):
            failed = {key: value for key, value in flags.items() if not value}
            raise LabError(f"T05 merchant-exchange-restored proof flags failed: {failed!r}")

        comparison_to_t04 = {
            "control_case": "T04",
            "control_behavior": (
                "T04 left two claimed pending T04 orders with pending wallet "
                "tasks, PendingPaying DB rows, no pay signature/timestamp, "
                "deposit TESTKUDOS:0, zero transfers and zero exchange bank "
                "credits while seller exchange access was denied."
            ),
            "t05_behavior": (
                "T05 restores seller exchange access for the SAME two pending "
                "T04 orders while retaining scenario 2's buyer restriction, "
                "completes each pending order once, clears both payment tasks, "
                "and settles both via one merchant transfer and one exchange "
                "bank credit for TESTKUDOS:2 with no second charge or duplicate "
                "settlement; refresh is observed separately."
            ),
            "same_two_t04_orders_used_no_fresh_order": same_pending_identity_ok,
            "fresh_order_created": False,
            "scenario_1_restored_buyer_unrestricted_seller_allowed": (
                s1_restore_table_ok and s1_restore_ok
            ),
            "scenario_2_restored_buyer_restriction_preserved_seller_allowed": (
                s2_restore_table_ok and s2_restore_ok
            ),
            "no_second_charge_wallet_pay_log_order_state": (
                no_second_charge_ok
                and int(s2_pay_statuses.get("200") or 0) == 2
                and s2_orders_summary.get("order_count") == 2
            ),
            "no_duplicate_settlement_single_transfer_bank_credit": (
                no_duplicate_settlement_ok and settlement_ok
            ),
            "deferred_refresh_handled_separately_not_conflated": refresh_ok,
        }

        return {
            "ok": True,
            "flags": flags,
            "timeline": timeline,
            "same_pending_orders": {
                "capture_scenario_count": 2,
                "captured_order_ids_present": bool(o1 and o2),
                "captured_transaction_ids_present": bool(
                    tx1.startswith("txn:payment:") and tx2.startswith("txn:payment:")
                ),
                "distinct_order_ids": len({o1, o2}) == 2,
                "distinct_transaction_ids": len({tx1, tx2}) == 2,
                "wallet_transaction_order_matches": pre_tx_order_matches,
                "merchant_private_exact_order_set_matches": (
                    pre_private_identity_match
                ),
                "t04_final_wallet_states_match_pre_restore": t04_states_match,
                "t04_final_nft_rules_match_pre_restore": t04_nft_match,
                "same_two_t04_orders_and_transactions": same_pending_identity_ok,
                "fresh_orders_created": False,
            },
            "pre_restore": {
                "wallet_balance": wallet_pre,
                "wallet_transaction_states": pre_states,
                "wallet_tasks": pre_tasks,
                "wallet_transactions": pre_tx_summary,
                "wallet_db": pre_db,
                "merchant_orders_summary": pre_orders_summary,
                "merchant_order_details": pre_order_details,
                "transfer_count": pre_transfer_count,
                "bank_credit_history": pre_bank,
                "nft_table_present": pre_nft.get("present") is True,
                "nft_rules_text_matches_t04_final": t04_nft_match,
                "nft_rule_keys": sorted(as_dict(pre_nft.get("rule_counters"))),
                "pay_log_before": pre_pay_log,
                "ok": pre_restore_ok,
            },
            "scenario_2_suspension": {
                "wallet_action": suspend_action,
                "wait": suspend_wait,
                "wallet_transaction_states": {
                    "scenario_1": state_s1_after_suspend,
                    "scenario_2": state_s2_after_suspend,
                },
                "wallet_tasks": tasks_after_suspend,
                "wallet_transactions": tx_after_suspend,
                "wallet_db": db_after_suspend,
                "merchant_order_details": details_after_suspend,
                "wallet_balance": balance_after_suspend,
                "pay_log_after_suspend": pay_after_suspend,
                "ok": suspend_ok,
            },
            "scenario_1_restore": {
                "description": (
                    "Restore seller exchange access with no UID rules because "
                    "the scenario 1 buyer was unrestricted; trigger retry of "
                    "the same pending T04 transaction and observe its single "
                    "payment while scenario 2 stays suspended."
                ),
                "buyer_restriction_applied": False,
                "nft_table": {
                    "present": s1_restored_nft.get("present") is True,
                    "rule_counters": as_dict(s1_restored_nft.get("rule_counters")),
                    "text": s1_nft_text,
                },
                "retry_action": s1_retry_action,
                "completion": s1_completion,
                "wallet_evidence": s1_evidence,
                "merchant_order_detail": s1_order_detail,
                "scenario_2_order_detail_still_unpaid": s2_order_detail_after_s1,
                "wallet_transaction_states": {
                    "scenario_1": s1_state_tx1,
                    "scenario_2": s1_state_tx2,
                },
                "wallet_balance": s1_balance,
                "wallet_transactions": s1_tx_summary,
                "wallet_db": s1_db,
                "pay_log_after": s1_pay_log,
                "transfer_count": s1_transfer_count,
                "bank_credit_history": s1_bank,
                "nft_after_payment": {
                    "present": s1_nft_after.get("present") is True,
                    "rule_counters": as_dict(s1_nft_after.get("rule_counters")),
                },
                "ok": s1_restore_ok,
            },
            "scenario_2_restore": {
                "description": (
                    "Restore seller exchange access while preserving the T02-style "
                    "buyer allow-merchant-TLS and drop-all rules; resume the same "
                    "suspended T04 transaction and observe its single payment."
                ),
                "buyer_restriction_applied": True,
                "nft_table_restored": {
                    "present": s2_restored_nft.get("present") is True,
                    "rule_counters": s2_rule_counters_restored,
                    "text": s2_nft_text,
                },
                "resume_action": s2_resume_action,
                "completion": s2_completion,
                "wallet_evidence": s2_evidence,
                "merchant_order_details": s2_order_details,
                "wallet_transaction_states": {
                    "scenario_1": s2_state_tx1,
                    "scenario_2": s2_state_tx2,
                },
                "wallet_balance": s2_balance,
                "wallet_payment_tasks": tasks_cleared,
                "wallet_transactions": s2_tx_summary,
                "wallet_db": s2_db,
                "pay_log_wait": pay_log_wait,
                "pay_log_after": s2_pay_log,
                "pay_log_delta_from_pre_restore": s2_pay_delta,
                "merchant_orders_summary": s2_orders_summary,
                "transfer_count": s2_transfer_count,
                "bank_credit_history": s2_bank,
                "nft_after_payment": {
                    "present": s2_nft_after_payment.get("present") is True,
                    "rule_counters": as_dict(
                        s2_nft_after_payment.get("rule_counters")
                    ),
                },
                "ok": s2_restore_ok,
            },
            "post_restore_probes": {
                "buyer_probes": buyer_post_probes,
                "buyer_probe_count": len(buyer_post_probes),
                "buyer_probe_rule_counter_delta": buyer_probe_rule_delta,
                "seller_probes": seller_post_probes,
                "seller_probe_count": len(seller_post_probes),
                "nginx_config_counts": {
                    "before_buyer_probes": post_nginx_before,
                    "after_buyer_probes": post_nginx_after_buyer,
                    "after_seller_probes": post_nginx_after_seller,
                },
                "nft_rule_counters_before_probes": as_dict(
                    s2_nft_before_probes.get("rule_counters")
                ),
                "nft_rule_counters_after_buyer_probes": as_dict(
                    nft_after_buyer_probes.get("rule_counters")
                ),
                "buyer_restricted_probes_ok": buyer_restricted_probes_ok,
                "seller_exchange_probes_ok": seller_post_probes_ok,
            },
            "no_second_charge": {
                **no_second_charge,
                "checks": nsc_checks,
                "ok": no_second_charge_ok,
            },
            "settlement": {
                "timetravel_seconds": settlement.get("timetravel_seconds"),
                "wire_transfer_deadlines": settlement.get(
                    "wire_transfer_deadlines"
                ),
                "step_exit_codes": settlement.get("step_exit_codes"),
                "merchant_order_details": settled_order_details,
                "merchant_orders_summary": settled_orders_summary,
                "transfer_count": settled_transfer_count,
                "transfers_summary": settled_transfer_summary,
                "bank_credit_history": settled_bank,
                "bank_exchange_credit_count_before": pre_bank.get(
                    "exchange_credit_count"
                ),
                "bank_exchange_credit_count_after": settled_bank.get(
                    "exchange_credit_count"
                ),
                "wallet_balance": settled_balance,
                "wallet_transactions": settled_tx_summary,
                "wallet_tasks": settled_tasks,
                "wallet_db": settled_db,
                "pay_log_after": settled_pay_log,
                "ok": settlement_ok,
            },
            "no_duplicate_settlement": {
                **no_duplicate_settlement,
                "checks": nd_checks,
                "ok": no_duplicate_settlement_ok,
            },
            "refresh_observation": refresh_observation,
            "final_state": {
                "merchant_private_exact_order_set_matches": (
                    self._merchant_private_order_identity_matches(
                        expected_order_id_set
                    )
                ),
                "wallet_transaction_order_matches": {
                    label: self._wallet_transaction_order_matches(
                        transaction_ids[label], order_ids[label]
                    )
                    for label in order_ids
                },
                "merchant_orders_summary": final_orders_summary,
                "wallet_balance": final_balance,
                "wallet_transactions": final_tx_summary,
                "wallet_db": final_db,
                "payment_tasks_cleared": all(
                    as_dict(s2_task_entries.get(label)).get("task_present") is False
                    and as_dict(s2_task_entries.get(label)).get("matching_task_count")
                    == 0
                    for label in order_ids
                ),
                "ok": final_state_ok,
            },
            "comparison_to_t04": comparison_to_t04,
        }

    def run_merchant_unreachable(
        self, *, restriction: dict[str, object]
    ) -> dict[str, object]:
        restriction_flags = restriction.get("flags")
        if not isinstance(restriction_flags, dict):
            raise LabError("T03 restriction flags are missing")
        required_restriction_flags = T06_REQUIRED_RESTRICTION_FLAGS
        if not all(restriction_flags.get(name) is True for name in required_restriction_flags):
            raise LabError(
                "T03 requires the proven T02 buyer restriction baseline: "
                f"{ {name: restriction_flags.get(name) for name in required_restriction_flags}!r}"
            )
        restriction.pop("_post_probe_specs", None)
        timeline: list[dict[str, object]] = []
        scenario_started = time.monotonic()

        def event(phase: str, name: str, **fields: object) -> None:
            entry: dict[str, object] = {
                "elapsed_seconds": round(time.monotonic() - scenario_started, 3),
                "phase": phase,
                "event": name,
            }
            entry.update(fields)
            timeline.append(entry)

        def require_balance(balance: dict[str, object], label: str) -> None:
            if (
                balance.get("available") != f"{TEST_CURRENCY}:3"
                or balance.get("pending_incoming") != f"{TEST_CURRENCY}:0"
                or balance.get("pending_outgoing") != f"{TEST_CURRENCY}:0"
                or balance.get("scope_currency") != TEST_CURRENCY
            ):
                raise LabError(
                    f"T03 wallet balance changed at {label}: {balance!r}"
                )

        wallet_before = self._wallet_balance()
        require_balance(wallet_before, "start")
        pre_wallet_txs = self._wallet_transactions_claim_summary({})
        if (
            pre_wallet_txs.get("withdrawal_done_count") != 1
            or pre_wallet_txs.get("done_payment_count") != 0
            or pre_wallet_txs.get("payment_transaction_count") != 0
        ):
            raise LabError(
                f"T03 wallet did not start with only the prefunding withdrawal: {pre_wallet_txs!r}"
            )
        pre_transfer_count, _ = self._merchant_wire_transfers()
        pre_bank_credit = self._bank_credit_history()
        if pre_transfer_count != 0 or pre_bank_credit.get("exchange_credit_count") != 0:
            raise LabError(
                "T03 merchant unexpectedly had prior transfers or exchange credits: "
                f"transfers={pre_transfer_count!r} bank={pre_bank_credit!r}"
            )
        event(
            "baseline",
            "prefunded_wallet_and_clean_merchant_balances",
            wallet_available=wallet_before.get("available"),
            withdrawal_done_count=pre_wallet_txs.get("withdrawal_done_count"),
            merchant_wire_transfer_count=pre_transfer_count,
            bank_exchange_credit_count=pre_bank_credit.get("exchange_credit_count"),
        )

        # ------------------------------------------------- Scenario A: no buyer network
        order_a = self._create_t03_order()
        order_a_id = str(order_a["order_id"])
        order_a_pay_uri = str(order_a["pay_uri"])
        event(
            "scenario_a",
            "order_a_created_while_merchant_up",
            initial_order_status=order_a.get("initial_order_status"),
            order_create_http_status=order_a.get("order_create_http_status"),
        )
        nginx_before_a_control = self._nginx_config_counts()
        claim_before_a_control = self._nginx_merchant_claim_stats()
        probe_a_control = self._buyer_probe_control(
            "t03_a_pre_denial_merchant_tls", "allowed"
        )
        nginx_after_a_control = self._nginx_config_counts()
        claim_after_a_control = self._nginx_merchant_claim_stats()
        a_control_ok = (
            probe_a_control.get("expected") == "allowed"
            and probe_a_control.get("status") == "allowed"
            and probe_a_control.get("tls_verified") is True
            and probe_a_control.get("tls_verified_without_insecure_flags") is True
            and probe_a_control.get("http_status") == 200
            and probe_a_control.get("response_json_currency") == TEST_CURRENCY
            and probe_a_control.get("address") == MERCHANT_IP
            and MERCHANT_IP in (probe_a_control.get("resolved_addresses") or [])
            and nginx_after_a_control.get(MERCHANT_HOST, 0)
            > nginx_before_a_control.get(MERCHANT_HOST, 0)
            and claim_after_a_control.get("claim_requests")
            == claim_before_a_control.get("claim_requests")
        )
        if not a_control_ok:
            raise LabError(f"T03 Scenario A pre-denial TLS control failed: {probe_a_control!r}")
        event(
            "scenario_a",
            "pre_denial_buyer_merchant_tls_success_control",
            status=probe_a_control.get("status"),
            http_status=probe_a_control.get("http_status"),
            tls_verified=probe_a_control.get("tls_verified"),
            nginx_config_counts_before=nginx_before_a_control,
            nginx_config_counts_after=nginx_after_a_control,
        )

        drop_rules = self.apply_buyer_drop_all()
        drop_rules_text = str(drop_rules.get("text") or "")
        drop_rule_ok = (
            f"skuid {BUYER_UID}" in drop_rules_text
            and "drop" in drop_rules_text
            and "counter accept" not in drop_rules_text
            and f"ip daddr {MERCHANT_IP}" not in drop_rules_text
            and f"tcp dport {TLS_PORT}" not in drop_rules_text
            and isinstance(drop_rules.get("counters"), dict)
            and set(drop_rules["counters"].keys()) == {"drop"}
        )
        if not drop_rule_ok:
            raise LabError(f"T03 no-buyer-network nft rules are invalid: {drop_rules!r}")
        counters_before_a_probe = self._nft_chain_snapshot().get("counters")
        nginx_before_a_probe = self._nginx_config_counts()
        claim_before_a_probe = self._nginx_merchant_claim_stats()
        probe_a_denied = self._buyer_probe_control(
            "t03_a_buyer_no_network_probe", "denied"
        )
        counters_after_a_probe = self._nft_chain_snapshot().get("counters")
        a_probe_delta = self._counter_delta(counters_before_a_probe, counters_after_a_probe)
        nginx_after_a_probe = self._nginx_config_counts()
        claim_after_a_probe = self._nginx_merchant_claim_stats()
        a_probe_ok = (
            probe_a_denied.get("expected") == "denied"
            and probe_a_denied.get("status") == "blocked"
            and probe_a_denied.get("result_class") in {"timeout", "network_denied"}
            and probe_a_denied.get("exchange_config_reached") is not True
            and int(a_probe_delta.get("drop_packets_delta") or 0) >= 1
            and nginx_after_a_probe == nginx_before_a_probe
            and claim_after_a_probe == claim_before_a_probe
        )
        if not a_probe_ok:
            raise LabError(
                "T03 Scenario A drop-all buyer probe failed: "
                f"probe={probe_a_denied!r} delta={a_probe_delta!r} "
                f"nginx_before={nginx_before_a_probe!r} nginx_after={nginx_after_a_probe!r}"
            )
        merchant_a_while_denied = self._merchant_order_final_evidence(order_a_id)
        merchant_management_reachable = (
            merchant_a_while_denied.get("order_status") == "unpaid"
            and merchant_a_while_denied.get("completed_payment_absent") is True
        )
        if not merchant_management_reachable:
            raise LabError(
                "T03 merchant private API is not reachable/unchanged while only buyer is denied: "
                f"{merchant_a_while_denied!r}"
            )
        event(
            "scenario_a",
            "buyer_drop_all_installed_and_probe_blocked",
            drop_probe_status=probe_a_denied.get("status"),
            drop_probe_result_class=probe_a_denied.get("result_class"),
            drop_packets_delta=a_probe_delta.get("drop_packets_delta"),
            merchant_private_order_unpaid=merchant_management_reachable,
            nginx_config_unchanged=nginx_after_a_probe == nginx_before_a_probe,
            nginx_claim_requests_unchanged=claim_after_a_probe == claim_before_a_probe,
        )

        balance_before_a_attempt = self._wallet_balance()
        require_balance(balance_before_a_attempt, "scenario_a before attempt")
        counters_before_a_wallet = self._nft_chain_snapshot().get("counters")
        claim_before_a_wallet = self._nginx_merchant_claim_stats()
        config_before_a_wallet = self._nginx_config_counts()
        prepare_a_started = time.monotonic()
        prepare_a = self._wallet_prepare_claim(order_a_pay_uri, "scenario-a")
        tx_a = str(prepare_a["transaction_id"])
        event(
            "scenario_a",
            "wallet_claim_attempt_prepared",
            prepare_seconds=prepare_a.get("prepare_seconds"),
            cli_exit_code=prepare_a.get("cli_exit_code"),
        )
        retry_a = self._wait_for_claim_retry(
            tx_a,
            label="scenario_a",
            target_retry_counter=T03_A_TARGET_RETRY_COUNTER,
            max_wait_seconds=T03_A_MAX_WAIT_SECONDS,
            poll_interval=1.0,
            started_monotonic=prepare_a_started,
            timeline_origin_monotonic=scenario_started,
        )
        timeline.extend(
            {"phase": "scenario_a", **item}
            for item in retry_a.get("timeline", [])
            if isinstance(item, dict)
        )
        counters_after_a_wallet = self._nft_chain_snapshot().get("counters")
        a_wallet_delta = self._counter_delta(
            counters_before_a_wallet, counters_after_a_wallet
        )
        claim_after_a_wallet = self._nginx_merchant_claim_stats()
        config_after_a_wallet = self._nginx_config_counts()
        a_wallet_task = retry_a["task_snapshot"]
        a_wallet_last_error = (
            a_wallet_task.get("last_error")
            if isinstance(a_wallet_task, dict)
            else {}
        )
        a_wallet_error_code = (
            a_wallet_last_error.get("code")
            if isinstance(a_wallet_last_error, dict)
            else None
        )
        a_wallet_error_ok = a_wallet_error_code in T03_A_ACCEPTED_ERROR_CODES
        a_wallet_nginx_silent = (
            claim_after_a_wallet == claim_before_a_wallet
            and config_after_a_wallet == config_before_a_wallet
        )
        if (
            not a_wallet_error_ok
            or not a_wallet_nginx_silent
            or int(a_wallet_delta.get("drop_packets_delta") or 0) < 1
        ):
            raise LabError(
                "T03 Scenario A wallet claim did not produce expected timeout/drop evidence: "
                f"task={a_wallet_task!r} delta={a_wallet_delta!r} "
                f"nginx={claim_after_a_wallet!r}/{config_after_a_wallet!r}"
            )
        event(
            "scenario_a",
            "wallet_timeout_and_retry_observed",
            retry_counter=a_wallet_task.get("retry_counter"),
            last_error_code=a_wallet_error_code,
            last_error_label=a_wallet_last_error.get("label")
            if isinstance(a_wallet_last_error, dict)
            else None,
            observation_seconds=retry_a.get("observation_seconds"),
            drop_packets_delta=a_wallet_delta.get("drop_packets_delta"),
            nginx_claim_requests=claim_after_a_wallet.get("claim_requests"),
        )
        balance_after_a_running = self._wallet_balance()
        require_balance(balance_after_a_running, "scenario_a after attempt")
        db_a_pre_abort = self._wallet_db_claim_evidence_snapshot(order_a_id)
        a_pre_error = db_a_pre_abort.get("retry_last_error")
        a_pre_error_code = (
            a_pre_error.get("code") if isinstance(a_pre_error, dict) else None
        )
        a_db_pre_ok = (
            db_a_pre_abort.get("purchase_row_count") == 1
            and db_a_pre_abort.get("status_pending_downloading_proposal") is True
            and db_a_pre_abort.get("merchant_pay_sig_present") is False
            and db_a_pre_abort.get("timestamp_successful_pay_present") is False
            and db_a_pre_abort.get("download_present") is False
            and db_a_pre_abort.get("stored_merchant_base_url_matches") is True
            and db_a_pre_abort.get("retry_row_present") is True
            and a_pre_error_code in T03_A_ACCEPTED_ERROR_CODES
            and isinstance(db_a_pre_abort.get("retry_counter"), int)
            and int(db_a_pre_abort["retry_counter"]) >= T03_A_TARGET_RETRY_COUNTER
        )
        if not a_db_pre_ok:
            raise LabError(f"T03 Scenario A pre-abort wallet DB evidence failed: {db_a_pre_abort!r}")
        event(
            "scenario_a",
            "wallet_db_pending_claim_with_timeout_retry",
            status_name=db_a_pre_abort.get("status_name"),
            retry_counter=db_a_pre_abort.get("retry_counter"),
            retry_last_error_code=a_pre_error_code,
            retry_row_present=db_a_pre_abort.get("retry_row_present"),
        )
        abort_a = self._abort_claim_transaction(tx_a, label="scenario_a")
        balance_after_a_abort = self._wallet_balance()
        require_balance(balance_after_a_abort, "scenario_a after abort")
        event(
            "scenario_a",
            "wallet_claim_aborted_while_buyer_denied",
            state_major=abort_a["state_after"].get("major"),
            state_minor=abort_a["state_after"].get("minor"),
            active_task_count=abort_a["task_after"].get("active_task_count"),
        )
        self._stop_wallet_serve()
        db_a_final = self._wallet_db_claim_evidence(order_a_id)
        a_db_final_ok = (
            db_a_final.get("status_aborted_proposal_refused") is True
            and db_a_final.get("status_done") is False
            and db_a_final.get("retry_row_present") is False
            and db_a_final.get("merchant_pay_sig_present") is False
            and db_a_final.get("timestamp_successful_pay_present") is False
            and db_a_final.get("download_present") is False
            and db_a_final.get("wallet_purchase_total_rows") == 1
            and db_a_final.get("wallet_purchase_status_counts")
            == {"AbortedProposalRefused": 1}
        )
        if not a_db_final_ok:
            raise LabError(f"T03 Scenario A post-abort wallet DB evidence failed: {db_a_final!r}")
        merchant_a_final = self._merchant_order_final_evidence(order_a_id)
        if not (
            merchant_a_final.get("order_status") == "unpaid"
            and merchant_a_final.get("completed_payment_absent") is True
        ):
            raise LabError(f"T03 Scenario A merchant private state changed: {merchant_a_final!r}")
        event(
            "scenario_a",
            "aborted_claim_verified_in_wallet_and_merchant_private_state",
            wallet_status_name=db_a_final.get("status_name"),
            retry_row_present=db_a_final.get("retry_row_present"),
            merchant_order_status=merchant_a_final.get("order_status"),
            merchant_deposit_total=merchant_a_final.get("deposit_total"),
        )

        # ------------------------------------ Restore T02 rules before Scenario B
        restored_rules = self.apply_buyer_restriction()
        restored_text = str(restored_rules.get("text") or "")
        restored_ok = (
            f"skuid {BUYER_UID}" in restored_text
            and "accept" in restored_text
            and "drop" in restored_text
            and f"ip daddr {MERCHANT_IP}" in restored_text
            and f"tcp dport {TLS_PORT}" in restored_text
        )
        if not restored_ok:
            raise LabError(f"T03 T02 restriction restore failed: {restored_rules!r}")
        event(
            "restore",
            "t02_allow_merchant_drop_others_restored_after_scenario_a",
            nft_rules_restored=True,
        )

        self._start_wallet_serve()
        # ------------------------------------------------- Scenario B: local connected buyer, merchant backend down
        order_b = self._create_t03_order()
        order_b_id = str(order_b["order_id"])
        order_b_pay_uri = str(order_b["pay_uri"])
        event(
            "scenario_b",
            "order_b_created_while_merchant_up",
            initial_order_status=order_b.get("initial_order_status"),
            order_create_http_status=order_b.get("order_create_http_status"),
        )
        counters_before_b_control = self._nft_chain_snapshot().get("counters")
        nginx_before_b_control = self._nginx_config_counts()
        claim_before_b_control = self._nginx_merchant_claim_stats()
        probe_b_control = self._buyer_probe_control(
            "t03_b_pre_backend_stop_merchant_tls", "allowed"
        )
        counters_after_b_control = self._nft_chain_snapshot().get("counters")
        b_control_delta = self._counter_delta(
            counters_before_b_control, counters_after_b_control
        )
        nginx_after_b_control = self._nginx_config_counts()
        claim_after_b_control = self._nginx_merchant_claim_stats()
        b_control_ok = (
            probe_b_control.get("expected") == "allowed"
            and probe_b_control.get("status") == "allowed"
            and probe_b_control.get("tls_verified") is True
            and probe_b_control.get("tls_verified_without_insecure_flags") is True
            and probe_b_control.get("http_status") == 200
            and probe_b_control.get("response_json_currency") == TEST_CURRENCY
            and probe_b_control.get("address") == MERCHANT_IP
            and MERCHANT_IP in (probe_b_control.get("resolved_addresses") or [])
            and int(b_control_delta.get("allow_packets_delta") or 0) >= 1
            and nginx_after_b_control.get(MERCHANT_HOST, 0)
            > nginx_before_b_control.get(MERCHANT_HOST, 0)
            and claim_after_b_control.get("claim_requests")
            == claim_before_b_control.get("claim_requests")
        )
        if not b_control_ok:
            raise LabError(
                "T03 Scenario B pre-backend-stop TLS control failed: "
                f"probe={probe_b_control!r} delta={b_control_delta!r}"
            )
        event(
            "scenario_b",
            "pre_backend_stop_buyer_merchant_tls_success_control",
            status=probe_b_control.get("status"),
            http_status=probe_b_control.get("http_status"),
            tls_verified=probe_b_control.get("tls_verified"),
            allow_packets_delta=b_control_delta.get("allow_packets_delta"),
            nginx_config_counts_before=nginx_before_b_control,
            nginx_config_counts_after=nginx_after_b_control,
        )

        stop_merchant = self._stop_merchant_httpd()
        if not (
            stop_merchant.get("backend_port_closed") is True
            and isinstance(stop_merchant.get("stopped_process_count"), int)
            and int(stop_merchant["stopped_process_count"]) >= 1
        ):
            raise LabError(f"T03 Scenario B could not stop only merchant-httpd: {stop_merchant!r}")
        counters_before_b_502 = self._nft_chain_snapshot().get("counters")
        nginx_before_b_502 = self._nginx_config_counts()
        claim_before_b_502 = self._nginx_merchant_claim_stats()
        probe_b_502 = self._buyer_probe_control(
            "t03_b_merchant_backend_unavailable_tls", "backend_unavailable"
        )
        counters_after_b_502 = self._nft_chain_snapshot().get("counters")
        b_502_delta = self._counter_delta(counters_before_b_502, counters_after_b_502)
        nginx_after_b_502 = self._nginx_config_counts()
        claim_after_b_502 = self._nginx_merchant_claim_stats()
        b_502_ok = (
            probe_b_502.get("expected") == "backend_unavailable"
            and probe_b_502.get("status") == "unexpected_http"
            and probe_b_502.get("tls_verified") is True
            and probe_b_502.get("tls_verified_without_insecure_flags") is True
            and probe_b_502.get("http_status") == 502
            and probe_b_502.get("address") == MERCHANT_IP
            and int(b_502_delta.get("allow_packets_delta") or 0) >= 1
            and nginx_after_b_502.get(MERCHANT_HOST, 0)
            > nginx_before_b_502.get(MERCHANT_HOST, 0)
            and claim_after_b_502.get("claim_requests")
            == claim_before_b_502.get("claim_requests")
        )
        if not b_502_ok:
            raise LabError(
                "T03 Scenario B TLS-valid 502 merchant-backend-unavailable probe failed: "
                f"probe={probe_b_502!r} delta={b_502_delta!r}"
            )
        event(
            "scenario_b",
            "merchant_httpd_stopped_and_tls_valid_502_observed",
            backend_port_closed=stop_merchant.get("backend_port_closed"),
            probe_status=probe_b_502.get("status"),
            http_status=probe_b_502.get("http_status"),
            tls_verified=probe_b_502.get("tls_verified"),
            allow_packets_delta=b_502_delta.get("allow_packets_delta"),
        )

        balance_before_b_attempt = self._wallet_balance()
        require_balance(balance_before_b_attempt, "scenario_b before attempt")
        counters_before_b_wallet = self._nft_chain_snapshot().get("counters")
        claim_before_b_wallet = self._nginx_merchant_claim_stats()
        config_before_b_wallet = self._nginx_config_counts()
        prepare_b_started = time.monotonic()
        prepare_b = self._wallet_prepare_claim(order_b_pay_uri, "scenario-b")
        tx_b = str(prepare_b["transaction_id"])
        event(
            "scenario_b",
            "wallet_claim_attempt_prepared",
            prepare_seconds=prepare_b.get("prepare_seconds"),
            cli_exit_code=prepare_b.get("cli_exit_code"),
        )
        retry_b = self._wait_for_claim_retry(
            tx_b,
            label="scenario_b",
            target_retry_counter=T03_B_TARGET_RETRY_COUNTER,
            max_wait_seconds=T03_B_MAX_WAIT_SECONDS,
            poll_interval=0.25,
            started_monotonic=prepare_b_started,
            timeline_origin_monotonic=scenario_started,
        )
        timeline.extend(
            {"phase": "scenario_b", **item}
            for item in retry_b.get("timeline", [])
            if isinstance(item, dict)
        )
        counters_after_b_wallet = self._nft_chain_snapshot().get("counters")
        b_wallet_delta = self._counter_delta(
            counters_before_b_wallet, counters_after_b_wallet
        )
        claim_after_b_wallet = self._nginx_merchant_claim_stats()
        config_after_b_wallet = self._nginx_config_counts()
        b_wallet_task = retry_b["task_snapshot"]
        b_wallet_last_error = (
            b_wallet_task.get("last_error")
            if isinstance(b_wallet_task, dict)
            else {}
        )
        b_wallet_error_code = (
            b_wallet_last_error.get("code")
            if isinstance(b_wallet_last_error, dict)
            else None
        )
        b_wallet_error_ok = b_wallet_error_code in T03_B_ACCEPTED_ERROR_CODES
        b_claim_delta = int(claim_after_b_wallet.get("claim_requests") or 0) - int(
            claim_before_b_wallet.get("claim_requests") or 0
        )
        b_claim_statuses = claim_after_b_wallet.get("claim_statuses")
        b_claim_502 = (
            isinstance(b_claim_statuses, dict)
            and int(b_claim_statuses.get("502") or 0) >= 1
        )
        b_nginx_claims_ok = (
            b_claim_delta >= T03_B_TARGET_RETRY_COUNTER + 1
            and b_claim_502
            and config_after_b_wallet == config_before_b_wallet
        )
        if (
            not b_wallet_error_ok
            or not b_nginx_claims_ok
            or int(b_wallet_delta.get("allow_packets_delta") or 0) < 1
        ):
            raise LabError(
                "T03 Scenario B wallet claim did not produce expected 502 retry evidence: "
                f"task={b_wallet_task!r} delta={b_wallet_delta!r} "
                f"claim_before={claim_before_b_wallet!r} claim_after={claim_after_b_wallet!r} "
                f"config_before={config_before_b_wallet!r} config_after={config_after_b_wallet!r}"
            )
        event(
            "scenario_b",
            "wallet_502_and_bounded_retries_observed",
            retry_counter=b_wallet_task.get("retry_counter"),
            last_error_code=b_wallet_error_code,
            last_error_label=b_wallet_last_error.get("label")
            if isinstance(b_wallet_last_error, dict)
            else None,
            observation_seconds=retry_b.get("observation_seconds"),
            allow_packets_delta=b_wallet_delta.get("allow_packets_delta"),
            nginx_claim_requests_delta=b_claim_delta,
            nginx_claim_statuses=b_claim_statuses,
        )
        balance_after_b_running = self._wallet_balance()
        require_balance(balance_after_b_running, "scenario_b after attempt")
        db_b_pre_abort = self._wallet_db_claim_evidence_snapshot(order_b_id)
        b_pre_error = db_b_pre_abort.get("retry_last_error")
        b_pre_error_code = (
            b_pre_error.get("code") if isinstance(b_pre_error, dict) else None
        )
        b_db_pre_ok = (
            db_b_pre_abort.get("purchase_row_count") == 1
            and db_b_pre_abort.get("status_pending_downloading_proposal") is True
            and db_b_pre_abort.get("merchant_pay_sig_present") is False
            and db_b_pre_abort.get("timestamp_successful_pay_present") is False
            and db_b_pre_abort.get("download_present") is False
            and db_b_pre_abort.get("stored_merchant_base_url_matches") is True
            and db_b_pre_abort.get("retry_row_present") is True
            and b_pre_error_code in T03_B_ACCEPTED_ERROR_CODES
            and isinstance(db_b_pre_abort.get("retry_counter"), int)
            and int(db_b_pre_abort["retry_counter"]) >= T03_B_TARGET_RETRY_COUNTER
        )
        if not b_db_pre_ok:
            raise LabError(f"T03 Scenario B pre-abort wallet DB evidence failed: {db_b_pre_abort!r}")
        event(
            "scenario_b",
            "wallet_db_pending_claim_with_502_retry",
            status_name=db_b_pre_abort.get("status_name"),
            retry_counter=db_b_pre_abort.get("retry_counter"),
            retry_last_error_code=b_pre_error_code,
            retry_row_present=db_b_pre_abort.get("retry_row_present"),
        )
        abort_b = self._abort_claim_transaction(tx_b, label="scenario_b")
        balance_after_b_abort = self._wallet_balance()
        require_balance(balance_after_b_abort, "scenario_b after abort")
        event(
            "scenario_b",
            "wallet_claim_aborted_while_merchant_backend_stopped",
            state_major=abort_b["state_after"].get("major"),
            state_minor=abort_b["state_after"].get("minor"),
            active_task_count=abort_b["task_after"].get("active_task_count"),
        )
        self._stop_wallet_serve()
        db_b_final = self._wallet_db_claim_evidence(order_b_id)
        b_db_final_ok = (
            db_b_final.get("status_aborted_proposal_refused") is True
            and db_b_final.get("status_done") is False
            and db_b_final.get("retry_row_present") is False
            and db_b_final.get("merchant_pay_sig_present") is False
            and db_b_final.get("timestamp_successful_pay_present") is False
            and db_b_final.get("download_present") is False
            and db_b_final.get("wallet_purchase_total_rows") == 2
            and db_b_final.get("wallet_purchase_status_counts")
            == {"AbortedProposalRefused": 2}
        )
        if not b_db_final_ok:
            raise LabError(f"T03 Scenario B post-abort wallet DB evidence failed: {db_b_final!r}")

        restart_merchant = self._start_merchant_httpd()
        if (
            restart_merchant.get("config_http_status") != 200
            or restart_merchant.get("config_currency") != TEST_CURRENCY
        ):
            raise LabError(f"T03 merchant-httpd restart failed: {restart_merchant!r}")
        counters_before_b_recovery = self._nft_chain_snapshot().get("counters")
        nginx_before_b_recovery = self._nginx_config_counts()
        probe_b_recovery = self._buyer_probe_control(
            "t03_b_recovery_merchant_tls", "allowed"
        )
        counters_after_b_recovery = self._nft_chain_snapshot().get("counters")
        b_recovery_delta = self._counter_delta(
            counters_before_b_recovery, counters_after_b_recovery
        )
        nginx_after_b_recovery = self._nginx_config_counts()
        b_recovery_ok = (
            probe_b_recovery.get("expected") == "allowed"
            and probe_b_recovery.get("status") == "allowed"
            and probe_b_recovery.get("tls_verified") is True
            and probe_b_recovery.get("tls_verified_without_insecure_flags") is True
            and probe_b_recovery.get("http_status") == 200
            and probe_b_recovery.get("response_json_currency") == TEST_CURRENCY
            and probe_b_recovery.get("address") == MERCHANT_IP
            and int(b_recovery_delta.get("allow_packets_delta") or 0) >= 1
            and nginx_after_b_recovery.get(MERCHANT_HOST, 0)
            > nginx_before_b_recovery.get(MERCHANT_HOST, 0)
        )
        if not b_recovery_ok:
            raise LabError(
                "T03 Scenario B post-restore merchant recovery probe failed: "
                f"probe={probe_b_recovery!r} delta={b_recovery_delta!r}"
            )
        event(
            "scenario_b",
            "merchant_restored_and_buyer_tls_recovery_passed",
            config_http_status=restart_merchant.get("config_http_status"),
            probe_status=probe_b_recovery.get("status"),
            http_status=probe_b_recovery.get("http_status"),
            tls_verified=probe_b_recovery.get("tls_verified"),
        )

        self._start_wallet_serve()
        wallet_after = self._wallet_balance()
        require_balance(wallet_after, "final")
        tx_summary = self._wallet_transactions_claim_summary(
            {"scenario_a": order_a_id, "scenario_b": order_b_id},
            transaction_labels={tx_a: "scenario_a", tx_b: "scenario_b"},
        )
        # wallet 1.6.46 removes an aborted payment from the materialized
        # transaction list.  The aborted/refused purchase rows remain in the
        # SQLite purchases table and are asserted in db_a_final/db_b_final.
        tx_summary_ok = (
            tx_summary.get("withdrawal_done_count") == 1
            and tx_summary.get("done_payment_count") == 0
            and tx_summary.get("payment_transaction_count") == 0
            and tx_summary.get("aborted_payment_count") == 0
            and tx_summary.get("aborted_refused_payment_count") == 0
        )
        orders_tx = tx_summary.get("orders")
        if not tx_summary_ok or not isinstance(orders_tx, dict):
            raise LabError(
                f"T03 final wallet transactions contain payment progress: {tx_summary!r}"
            )
        for label in ("scenario_a", "scenario_b"):
            entry = orders_tx.get(label)
            if not (
                isinstance(entry, dict)
                and entry.get("present") is False
                and entry.get("transaction_count") == 0
                and entry.get("major") is None
                and entry.get("minor") is None
            ):
                raise LabError(
                    f"T03 final wallet payment transaction for {label} was not removed "
                    f"after abort: {entry!r}"
                )

        order_labels = {"scenario_a": order_a_id, "scenario_b": order_b_id}
        final_order_details: dict[str, dict[str, object]] = {}
        for label, order_id in order_labels.items():
            final_order_details[label] = self._merchant_order_final_evidence(order_id)
            if not (
                final_order_details[label].get("order_status") == "unpaid"
                and final_order_details[label].get("completed_payment_absent") is True
                and final_order_details[label].get("last_payment_present") is False
                and final_order_details[label].get("deposit_total") == f"{TEST_CURRENCY}:0"
                and final_order_details[label].get("wired") is False
                and final_order_details[label].get("refunded") is False
                and final_order_details[label].get("order_detail_unauthorized_status") in (401, 403)
            ):
                raise LabError(
                    f"T03 final merchant private order {label} shows a completed payment or exposure: "
                    f"{final_order_details[label]!r}"
                )
        merchant_orders = self._merchant_private_orders_summary()
        merchant_private_ok = (
            merchant_orders.get("order_count") == 2
            and merchant_orders.get("paid_order_count") == 0
            and merchant_orders.get("claimed_order_count") == 0
            and isinstance(merchant_orders.get("order_status_counts"), dict)
            and merchant_orders["order_status_counts"] == {"unpaid": 2}
            and merchant_orders.get("list_paid_flag_counts") == {"false": 2}
        )
        if not merchant_private_ok:
            raise LabError(f"T03 merchant private order list shows paid/claimed orders: {merchant_orders!r}")
        final_transfer_count, final_transfers = self._merchant_wire_transfers()
        final_bank_credit = self._bank_credit_history()
        final_no_payment_ok = (
            final_transfer_count == 0
            and final_transfers == []
            and final_bank_credit.get("exchange_credit_count") == 0
            and final_bank_credit.get("exchange_credit_amounts") == []
            and final_bank_credit.get("incoming_count")
            == pre_bank_credit.get("incoming_count")
            and final_bank_credit.get("other_credit_count")
            == pre_bank_credit.get("other_credit_count")
            and final_bank_credit.get("credit_account_matches_merchant") is True
        )
        if not final_no_payment_ok:
            raise LabError(
                "T03 merchant transfers or bank credit show a completed payment: "
                f"transfers={final_transfer_count!r} bank={final_bank_credit!r} "
                f"baseline_bank={pre_bank_credit!r}"
            )

        final_nft = self._nft_chain_snapshot()
        final_nft_text = str(final_nft.get("text") or "")
        final_restriction_ok = (
            final_nft.get("present") is True
            and f"skuid {BUYER_UID}" in final_nft_text
            and "accept" in final_nft_text
            and "drop" in final_nft_text
            and f"ip daddr {MERCHANT_IP}" in final_nft_text
            and f"tcp dport {TLS_PORT}" in final_nft_text
        )
        if not final_restriction_ok:
            raise LabError("T03 final T02 restriction table is not intact")

        scenario_a_flags = {
            "order_created_while_merchant_up": (
                order_a.get("initial_order_status") in {"unpaid", "claimed"}
                and order_a.get("order_create_http_status") in (200, 201)
            ),
            "initial_merchant_private_order_not_paid": (
                order_a.get("initial_order_status") in {"unpaid", "claimed"}
            ),
            "pre_denial_merchant_tls_control_passed": bool(a_control_ok),
            "buyer_no_network_rule_installed": bool(drop_rule_ok),
            "buyer_no_network_probe_blocked": bool(a_probe_ok),
            "buyer_no_network_drop_counter_increased": (
                int(a_probe_delta.get("drop_packets_delta") or 0) >= 1
                and int(a_wallet_delta.get("drop_packets_delta") or 0) >= 1
            ),
            "merchant_reachable_to_management_while_buyer_denied": bool(
                merchant_management_reachable
            ),
            "buyer_no_network_nginx_silent": bool(a_wallet_nginx_silent),
            "wallet_claim_attempt_started": tx_a.startswith("txn:payment:"),
            "wallet_timeout_error_observed": bool(a_wallet_error_ok),
            "wallet_retry_counter_proven": (
                isinstance(a_wallet_task.get("retry_counter"), int)
                and int(a_wallet_task["retry_counter"]) >= T03_A_TARGET_RETRY_COUNTER
                and isinstance(db_a_pre_abort.get("retry_counter"), int)
                and int(db_a_pre_abort["retry_counter"]) >= T03_A_TARGET_RETRY_COUNTER
            ),
            "wallet_retry_observation_bounded": bool(retry_a.get("bounded")),
            "wallet_purchase_not_paid": bool(a_db_pre_ok),
            "wallet_abort_cleared_pending_task": bool(a_db_final_ok),
            "wallet_abort_state_aborted_refused": (
                abort_a["state_after"].get("major") == "aborted"
                and abort_a["state_after"].get("minor") == "refused"
            ),
            "wallet_balance_unchanged_after_scenario_a": (
                balance_before_a_attempt.get("available") == f"{TEST_CURRENCY}:3"
                and balance_after_a_running.get("available") == f"{TEST_CURRENCY}:3"
                and balance_after_a_abort.get("available") == f"{TEST_CURRENCY}:3"
                and balance_after_a_abort.get("pending_incoming") == f"{TEST_CURRENCY}:0"
                and balance_after_a_abort.get("pending_outgoing") == f"{TEST_CURRENCY}:0"
            ),
            "merchant_private_order_a_no_completed_payment": (
                merchant_a_final.get("order_status") == "unpaid"
                and merchant_a_final.get("completed_payment_absent") is True
            ),
            "t02_restriction_restored_after_scenario_a": bool(restored_ok),
        }
        scenario_b_flags = {
            "order_created_while_merchant_up": (
                order_b.get("initial_order_status") in {"unpaid", "claimed"}
                and order_b.get("order_create_http_status") in (200, 201)
            ),
            "initial_merchant_private_order_not_paid": (
                order_b.get("initial_order_status") in {"unpaid", "claimed"}
            ),
            "buyer_merchant_connected_tls_control_passed": bool(b_control_ok),
            "merchant_backend_only_stopped": (
                stop_merchant.get("backend_port_closed") is True
                and isinstance(stop_merchant.get("stopped_process_count"), int)
                and int(stop_merchant["stopped_process_count"]) >= 1
            ),
            "nginx_tls_backend_unavailable_502_probe": bool(b_502_ok),
            "buyer_local_connectivity_allow_counter_increased": (
                int(b_control_delta.get("allow_packets_delta") or 0) >= 1
                and int(b_502_delta.get("allow_packets_delta") or 0) >= 1
                and int(b_wallet_delta.get("allow_packets_delta") or 0) >= 1
            ),
            "nginx_observed_buyer_claim_requests_502": bool(b_nginx_claims_ok),
            "wallet_claim_attempt_started": tx_b.startswith("txn:payment:"),
            "wallet_502_error_observed": bool(b_wallet_error_ok),
            "wallet_retry_counter_proven": (
                isinstance(b_wallet_task.get("retry_counter"), int)
                and int(b_wallet_task["retry_counter"]) >= T03_B_TARGET_RETRY_COUNTER
                and isinstance(db_b_pre_abort.get("retry_counter"), int)
                and int(db_b_pre_abort["retry_counter"]) >= T03_B_TARGET_RETRY_COUNTER
            ),
            "wallet_retry_observation_bounded": bool(retry_b.get("bounded")),
            "wallet_purchase_not_paid": bool(b_db_pre_ok),
            "wallet_abort_cleared_pending_task": bool(b_db_final_ok),
            "wallet_abort_state_aborted_refused": (
                abort_b["state_after"].get("major") == "aborted"
                and abort_b["state_after"].get("minor") == "refused"
            ),
            "wallet_balance_unchanged_after_scenario_b": (
                balance_before_b_attempt.get("available") == f"{TEST_CURRENCY}:3"
                and balance_after_b_running.get("available") == f"{TEST_CURRENCY}:3"
                and balance_after_b_abort.get("available") == f"{TEST_CURRENCY}:3"
                and balance_after_b_abort.get("pending_incoming") == f"{TEST_CURRENCY}:0"
                and balance_after_b_abort.get("pending_outgoing") == f"{TEST_CURRENCY}:0"
            ),
            "merchant_backend_restored_healthy": (
                restart_merchant.get("config_http_status") == 200
                and restart_merchant.get("config_currency") == TEST_CURRENCY
            ),
            "buyer_merchant_tls_recovery_passed": bool(b_recovery_ok),
            "merchant_private_order_b_no_completed_payment": (
                final_order_details["scenario_b"].get("order_status") == "unpaid"
                and final_order_details["scenario_b"].get("completed_payment_absent")
                is True
            ),
        }
        common_flags = {
            "test_currency_only": (
                wallet_before.get("scope_currency") == TEST_CURRENCY
                and wallet_after.get("scope_currency") == TEST_CURRENCY
            ),
            "no_completed_wallet_payment": bool(tx_summary_ok),
            "wallet_balance_and_pending_unchanged": (
                wallet_before.get("available") == f"{TEST_CURRENCY}:3"
                and wallet_after.get("available") == f"{TEST_CURRENCY}:3"
                and wallet_after.get("pending_incoming") == f"{TEST_CURRENCY}:0"
                and wallet_after.get("pending_outgoing") == f"{TEST_CURRENCY}:0"
            ),
            "no_paid_or_claimed_merchant_orders": bool(merchant_private_ok),
            "no_merchant_wire_transfers": final_transfer_count == 0,
            "no_exchange_bank_credit": (
                final_bank_credit.get("exchange_credit_count") == 0
                and final_bank_credit.get("incoming_count")
                == pre_bank_credit.get("incoming_count")
            ),
            "merchant_private_order_unauthorized": all(
                details.get("order_detail_unauthorized_status") in (401, 403)
                for details in final_order_details.values()
            ),
            "restriction_table_restored_and_persisted": bool(final_restriction_ok),
            "pending_claims_aborted_without_network": (
                db_a_final.get("status_aborted_proposal_refused") is True
                and db_b_final.get("status_aborted_proposal_refused") is True
                and abort_a["task_after"].get("task_present") is False
                and abort_a["task_after"].get("matching_task_count") == 0
                and abort_b["task_after"].get("task_present") is False
                and abort_b["task_after"].get("matching_task_count") == 0
            ),
        }
        comparison_to_t02 = {
            "control_case": "T02",
            "control_behavior": (
                "T02 restricted buyer completed a TESTKUDOS:1 merchant payment and "
                "settlement while the exchange was denied; wallet balance moved "
                "from TESTKUDOS:3 to TESTKUDOS:2."
            ),
            "t03_behavior": (
                "T03 attempted merchant claims with a prefunded TESTKUDOS:3 wallet "
                "under buyer no-network and locally connected merchant-backend-down "
                "conditions; no completed payment, merchant wire transfer or exchange "
                "bank credit occurred and wallet stayed TESTKUDOS:3."
            ),
            "distinguishes_buyer_no_network_from_local_connected_merchant_only": True,
            "scenario_a_buyer_no_network": True,
            "scenario_b_buyer_local_merchant_connected_backend_unavailable": True,
            "t02_reachable_merchant_denied_exchange_completed_payment": True,
            "t03_unreachable_merchant_denied_purchase_not_completed": True,
        }
        flags: dict[str, bool] = {
            **{f"scenario_a_{k}": bool(v) for k, v in scenario_a_flags.items()},
            **{f"scenario_b_{k}": bool(v) for k, v in scenario_b_flags.items()},
            **{f"common_{k}": bool(v) for k, v in common_flags.items()},
        }
        if not all(flags.values()):
            failed = {k: v for k, v in flags.items() if not v}
            raise LabError(f"T03 merchant-unreachable proof flags failed: {failed!r}")
        return {
            "ok": True,
            "flags": flags,
            "timeline": timeline,
            "wallet_balance": {
                "before": wallet_before,
                "before_scenario_a_attempt": balance_before_a_attempt,
                "after_scenario_a_attempt": balance_after_a_running,
                "after_scenario_a_abort": balance_after_a_abort,
                "before_scenario_b_attempt": balance_before_b_attempt,
                "after_scenario_b_attempt": balance_after_b_running,
                "after_scenario_b_abort": balance_after_b_abort,
                "final": wallet_after,
            },
            "wallet_transactions": tx_summary,
            "scenario_a": {
                "description": "no buyer network: drop-all nft rule for buyer UID",
                "order": {
                    "order_create_http_status": order_a.get("order_create_http_status"),
                    "initial_order_status": order_a.get("initial_order_status"),
                    "order_detail_unauthorized_status": order_a.get(
                        "order_detail_unauthorized_status"
                    ),
                    "order_amount": order_a.get("order_amount"),
                    "entitlement_bytes": order_a.get("entitlement_bytes"),
                    "product": order_a.get("product"),
                    "final": merchant_a_final,
                },
                "pre_denial_control_probe": probe_a_control,
                "pre_denial_nginx_config_counts": {
                    "before": nginx_before_a_control,
                    "after": nginx_after_a_control,
                },
                "no_buyer_network_nft_rules": drop_rules_text,
                "denied_probe": probe_a_denied,
                "probe_counter_delta": a_probe_delta,
                "denied_probe_nginx_config_counts": {
                    "before": nginx_before_a_probe,
                    "after": nginx_after_a_probe,
                },
                "wallet_prepare": prepare_a,
                "wallet_observation": retry_a,
                "wallet_claim_counter_delta": a_wallet_delta,
                "wallet_nginx_claim_stats": {
                    "before": claim_before_a_wallet,
                    "after": claim_after_a_wallet,
                },
                "wallet_nginx_config_counts": {
                    "before": config_before_a_wallet,
                    "after": config_after_a_wallet,
                },
                "wallet_db_before_abort": db_a_pre_abort,
                "wallet_db_after_abort": db_a_final,
                "wallet_abort": abort_a,
                "merchant_private_snapshot_while_buyer_denied": merchant_a_while_denied,
            },
            "scenario_b": {
                "description": (
                    "locally connected merchant-only buyer with merchant-httpd stopped; "
                    "nginx TLS endpoint returns 502"
                ),
                "order": {
                    "order_create_http_status": order_b.get("order_create_http_status"),
                    "initial_order_status": order_b.get("initial_order_status"),
                    "order_detail_unauthorized_status": order_b.get(
                        "order_detail_unauthorized_status"
                    ),
                    "order_amount": order_b.get("order_amount"),
                    "entitlement_bytes": order_b.get("entitlement_bytes"),
                    "product": order_b.get("product"),
                    "final": final_order_details["scenario_b"],
                },
                "pre_backend_stop_control_probe": probe_b_control,
                "pre_backend_stop_counter_delta": b_control_delta,
                "pre_backend_stop_nginx_config_counts": {
                    "before": nginx_before_b_control,
                    "after": nginx_after_b_control,
                },
                "merchant_stop": stop_merchant,
                "backend_unavailable_probe": probe_b_502,
                "backend_unavailable_counter_delta": b_502_delta,
                "backend_unavailable_nginx_config_counts": {
                    "before": nginx_before_b_502,
                    "after": nginx_after_b_502,
                },
                "wallet_prepare": prepare_b,
                "wallet_observation": retry_b,
                "wallet_claim_counter_delta": b_wallet_delta,
                "wallet_nginx_claim_stats": {
                    "before": claim_before_b_wallet,
                    "after": claim_after_b_wallet,
                },
                "wallet_nginx_config_counts": {
                    "before": config_before_b_wallet,
                    "after": config_after_b_wallet,
                },
                "wallet_db_before_abort": db_b_pre_abort,
                "wallet_db_after_abort": db_b_final,
                "wallet_abort": abort_b,
                "merchant_restart": restart_merchant,
                "recovery_probe": probe_b_recovery,
                "recovery_counter_delta": b_recovery_delta,
                "recovery_nginx_config_counts": {
                    "before": nginx_before_b_recovery,
                    "after": nginx_after_b_recovery,
                },
            },
            "restore": {
                "t02_nft_rules_after_scenario_a": restored_text,
                "t02_restriction_restored": bool(restored_ok),
                "final_nft_rules": final_nft_text,
                "final_t02_restriction_intact": bool(final_restriction_ok),
            },
            "merchant_private_no_payment": {
                "orders_summary": merchant_orders,
                "order_details": final_order_details,
                "wire_transfer_count_before": pre_transfer_count,
                "wire_transfers": final_transfers,
                "wire_transfer_count_after": final_transfer_count,
                "bank_credit_before": pre_bank_credit,
                "bank_credit_after": final_bank_credit,
                "bank_exchange_credit_count_after": final_bank_credit.get(
                    "exchange_credit_count"
                ),
            },
            "comparison_to_t02": comparison_to_t02,
            "t02_restriction_flags": {
                key: restriction_flags.get(key)
                for key in required_restriction_flags
            },
            "flags_by_section": {
                "scenario_a": scenario_a_flags,
                "scenario_b": scenario_b_flags,
                "common": common_flags,
            },
        }

    def _merchant_wire_transfers(self) -> tuple[int, list[dict[str, Any]]]:
        status, body = self._http(
            "GET",
            f"{MERCHANT_URL}instances/default/private/transfers",
            headers=self.merchant_bearer,
            expected=(200,),
            timeout=30,
        )
        if status != 200 or not isinstance(body, dict):
            raise LabError("merchant private transfers did not return a JSON object")
        transfers = body.get("transfers")
        if not isinstance(transfers, list):
            raise LabError("merchant private transfers has no transfers list")
        return len(transfers), [item for item in transfers if isinstance(item, dict)]

    def _bank_credit_history(self) -> dict[str, object]:
        status, body = self._http(
            "GET",
            f"{BANK_URL}accounts/merchant/taler-revenue/history",
            headers={"Authorization": self._basic("merchant", MERCHANT_PW)},
            expected=(200,),
            timeout=30,
        )
        if status != 200 or not isinstance(body, dict):
            raise LabError("merchant revenue history did not return a JSON object")
        incoming = body.get("incoming_transactions")
        if not isinstance(incoming, list):
            raise LabError("merchant revenue history has no incoming_transactions list")
        exchange_credits = [
            self._amount_str(item.get("amount"))
            for item in incoming
            if isinstance(item, dict)
            and EXCHANGE_URL.rstrip("/") in str(item.get("subject") or "")
        ]
        other_credits = [
            self._amount_str(item.get("amount"))
            for item in incoming
            if isinstance(item, dict)
            and EXCHANGE_URL.rstrip("/") not in str(item.get("subject") or "")
        ]
        credit_account = str(body.get("credit_account") or "")
        return {
            "incoming_count": len(incoming),
            "exchange_credit_count": len(exchange_credits),
            "exchange_credit_amounts": exchange_credits,
            "other_credit_count": len(other_credits),
            "other_credit_amounts": other_credits,
            "subject_matches_exchange": len(exchange_credits) == 1,
            "credit_account_present": bool(credit_account.strip()),
            "credit_account_matches_merchant": (
                credit_account.split("?", 1)[0] == self.merchant_payto.split("?", 1)[0]
            ),
        }

    def _run_settlement_step(
        self, name: str, args: list[str], *, timeout: float = 90.0
    ) -> int:
        result = self._run(args, timeout=timeout, check=False)
        combined = ((result.stdout or "") + "\n" + (result.stderr or "")).strip()
        sanitized = _sanitize(combined)[-4000:]
        log_path = self.root / f"settlement-{name}.log"
        log_path.write_text(sanitized + "\n")
        log_path.chmod(0o600)
        self.settlement_logs[name] = sanitized
        if result.returncode != 0:
            detail = sanitized[-1200:]
            raise LabError(f"settlement step {name} failed rc={result.returncode}: {detail}")
        return result.returncode

    # --------------------------------------------------------- actor firewall
    def _nft_run(self, args: list[str], *, check: bool = True) -> subprocess.CompletedProcess[str]:
        return self._run(["nft", *args], timeout=30, check=check)

    @staticmethod
    def _nft_rule_fields(rule: dict[str, object]) -> dict[str, object]:
        skuid = None
        daddr = None
        dport = None
        protocol = None
        verdict = None
        counter = None
        for expr in rule.get("expr") or []:
            if not isinstance(expr, dict):
                continue
            counter_value = expr.get("counter")
            if isinstance(counter_value, dict):
                counter = counter_value
            if "accept" in expr:
                verdict = "allow"
            elif "drop" in expr:
                verdict = "drop"
            match = expr.get("match")
            if not isinstance(match, dict):
                continue
            left = match.get("left")
            right = match.get("right")
            if not isinstance(left, dict):
                continue
            meta = left.get("meta")
            if isinstance(meta, dict) and meta.get("key") == "skuid":
                if isinstance(right, int) and not isinstance(right, bool):
                    skuid = right
            payload = left.get("payload")
            if isinstance(payload, dict):
                field = payload.get("field")
                if field == "daddr" and isinstance(right, str):
                    daddr = right
                elif field == "dport" and isinstance(right, int):
                    dport = right
                    if isinstance(payload.get("protocol"), str):
                        protocol = str(payload["protocol"])
        return {
            "skuid": skuid,
            "daddr": daddr,
            "dport": dport,
            "protocol": protocol,
            "verdict": verdict,
            "counter": counter,
        }

    @staticmethod
    def _nft_route_text_without_counter_values(text: str) -> str:
        """Return nft chain text with live counter values normalized away."""
        normalized = re.sub(r"\bcounter packets \d+ bytes \d+", "counter", text)
        return normalized.strip()

    @staticmethod
    def _nft_rule_key(fields: dict[str, object]) -> str:
        skuid = fields.get("skuid")
        daddr = fields.get("daddr")
        dport = fields.get("dport")
        protocol = fields.get("protocol")
        verdict = fields.get("verdict")
        if verdict == "drop" and skuid == SELLER_UID:
            if daddr == EXCHANGE_IP and dport == TLS_PORT:
                return "seller_exchange_drop_ipv4"
            if daddr == "::1" and dport == TLS_PORT:
                return "seller_exchange_drop_ipv6"
            if daddr == "127.0.0.1" and dport == EXCHANGE_PORT:
                return "seller_exchange_drop_loopback_backend"
            return f"seller_other_drop_{daddr}_{dport}"
        if skuid == BUYER_UID:
            if (
                verdict == "allow"
                and daddr == MERCHANT_IP
                and dport == TLS_PORT
                and protocol in (None, "tcp")
            ):
                return "buyer_allow_merchant_tls"
            if (
                verdict == "allow"
                and daddr == DNS_RESOLVER_IP
                and dport == DNS_PORT
            ):
                if protocol == "udp":
                    return "buyer_allow_dns_udp"
                if protocol == "tcp":
                    return "buyer_allow_dns_tcp"
            if verdict == "drop" and daddr is None and dport is None:
                return "buyer_drop_all"
            return f"buyer_other_{verdict}_{daddr}_{dport}_{protocol}"
        return f"other_{verdict}_{skuid}_{daddr}_{dport}_{protocol}"

    def _nft_chain_snapshot(self) -> dict[str, object]:
        json_result = self._nft_run(
            ["-j", "list", "chain", "inet", NFT_TABLE, "output"], check=False
        )
        if json_result.returncode != 0:
            return {
                "present": False,
                "counters": None,
                "rule_counters": None,
                "text": "",
            }
        try:
            payload = json.loads(json_result.stdout)
        except ValueError as exc:
            raise LabError("nft chain JSON was unparseable") from exc
        entries = payload.get("nftables") if isinstance(payload, dict) else None
        if not isinstance(entries, list):
            raise LabError("nft chain JSON did not contain nftables list")
        counters: dict[str, dict[str, int]] = {}
        rule_counters: dict[str, dict[str, object]] = {}
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            rule = entry.get("rule")
            if not isinstance(rule, dict):
                continue
            fields = self._nft_rule_fields(rule)
            counter = fields.get("counter")
            verdict = fields.get("verdict")
            if not isinstance(counter, dict) or not isinstance(verdict, str):
                continue
            packets = int(counter.get("packets") or 0)
            byte_count = int(counter.get("bytes") or 0)
            aggregate = counters.get(verdict)
            if aggregate is None:
                counters[verdict] = {
                    "packets": packets,
                    "bytes": byte_count,
                    "handle": int(rule.get("handle") or 0),
                }
            else:
                aggregate["packets"] += packets
                aggregate["bytes"] += byte_count
            key = self._nft_rule_key(fields)
            suffix = 2
            unique_key = key
            while unique_key in rule_counters:
                unique_key = f"{key}_{suffix}"
                suffix += 1
            rule_counters[unique_key] = {
                "packets": packets,
                "bytes": byte_count,
                "handle": int(rule.get("handle") or 0),
                "verdict": verdict,
                "skuid": fields.get("skuid"),
                "daddr": fields.get("daddr"),
                "dport": fields.get("dport"),
                "protocol": fields.get("protocol"),
            }
        text_result = self._nft_run(
            ["list", "chain", "inet", NFT_TABLE, "output"], check=False
        )
        return {
            "present": True,
            "counters": counters,
            "rule_counters": rule_counters,
            "text": (text_result.stdout or "").strip(),
        }

    def _replace_buyer_nft_table(
        self, rules: str, *, name: str
    ) -> dict[str, object]:
        rules_path = self.root / name
        existing = self._nft_run(
            ["list", "table", "inet", NFT_TABLE], check=False
        )
        if existing.returncode == 0:
            self._nft_run(["delete", "table", "inet", NFT_TABLE])
        self._write(rules_path, rules, mode=0o600)
        self._nft_run(["-f", str(rules_path)])
        self.nft_table_created = True
        snapshot = self._nft_chain_snapshot()
        if not snapshot.get("present") or not isinstance(snapshot.get("counters"), dict):
            raise LabError(f"nft buyer table {name} was not installed")
        return snapshot

    def apply_buyer_restriction(self) -> dict[str, object]:
        rules = f"""table inet {NFT_TABLE} {{
  chain output {{
    type filter hook output priority 0 ; policy accept ;
    meta skuid {BUYER_UID} ip daddr {MERCHANT_IP} tcp dport {TLS_PORT} counter accept
    meta skuid {BUYER_UID} counter drop
  }}
}}
"""
        snapshot = self._replace_buyer_nft_table(
            rules, name="t02-actor-isolation.nft"
        )
        counters = snapshot.get("counters")
        if not isinstance(counters, dict) or "allow" not in counters or "drop" not in counters:
            raise LabError(f"nft buyer restriction rules are incomplete: {snapshot!r}")
        text = str(snapshot.get("text") or "")
        if (
            f"skuid {BUYER_UID}" not in text
            or "drop" not in text
            or "accept" not in text
            or f"ip daddr {MERCHANT_IP}" not in text
            or f"tcp dport {TLS_PORT}" not in text
        ):
            raise LabError("nft chain does not show the expected UID-scoped rules")
        return snapshot

    def apply_buyer_dns_restriction(self) -> dict[str, object]:
        rules = f"""table inet {NFT_TABLE} {{
  chain output {{
    type filter hook output priority 0 ; policy accept ;
    meta skuid {BUYER_UID} ip daddr {MERCHANT_IP} tcp dport {TLS_PORT} counter accept
    meta skuid {BUYER_UID} ip daddr {DNS_RESOLVER_IP} udp dport {DNS_PORT} counter accept
    meta skuid {BUYER_UID} ip daddr {DNS_RESOLVER_IP} tcp dport {DNS_PORT} counter accept
    meta skuid {BUYER_UID} counter drop
  }}
}}
"""
        snapshot = self._replace_buyer_nft_table(
            rules, name="t12-dns-resolver-isolation.nft"
        )
        counters = snapshot.get("counters")
        rule_counters = snapshot.get("rule_counters")
        if (
            not isinstance(counters, dict)
            or "allow" not in counters
            or "drop" not in counters
            or not isinstance(rule_counters, dict)
            or sorted(rule_counters) != sorted(T12_DNS_RULE_KEYS)
        ):
            raise LabError(
                f"nft buyer DNS resolver restriction rules are incomplete: {snapshot!r}"
            )
        text = str(snapshot.get("text") or "")
        for fragment in (
            f"skuid {BUYER_UID}",
            f"ip daddr {MERCHANT_IP} tcp dport {TLS_PORT}",
            f"ip daddr {DNS_RESOLVER_IP} udp dport {DNS_PORT}",
            f"ip daddr {DNS_RESOLVER_IP} tcp dport {DNS_PORT}",
            "accept",
            "drop",
        ):
            if fragment not in text:
                raise LabError(
                    f"nft DNS resolver chain is missing expected rule fragment {fragment!r}"
                )
        for forbidden in (
            f"ip daddr {EXCHANGE_IP}",
            f"ip daddr {BANK_IP}",
            "::1",
        ):
            if forbidden in text:
                raise LabError(
                    f"nft DNS resolver chain unexpectedly permits {forbidden!r}"
                )
        return snapshot

    def apply_buyer_drop_all(self) -> dict[str, object]:
        rules = f"""table inet {NFT_TABLE} {{
  chain output {{
    type filter hook output priority 0 ; policy accept ;
    meta skuid {BUYER_UID} counter drop
  }}
}}
"""
        snapshot = self._replace_buyer_nft_table(
            rules, name="t03-no-buyer-network.nft"
        )
        counters = snapshot.get("counters")
        if not isinstance(counters, dict) or set(counters.keys()) != {"drop"}:
            raise LabError(
                f"nft no-buyer-network rules are not a drop-only rule: {snapshot!r}"
            )
        text = str(snapshot.get("text") or "")
        if (
            f"skuid {BUYER_UID}" not in text
            or "drop" not in text
            or f"ip daddr {MERCHANT_IP}" in text
            or f"tcp dport {TLS_PORT}" in text
        ):
            raise LabError(
                "nft no-buyer-network chain still contains a merchant allow rule"
            )
        return snapshot

    def apply_t04_restriction(
        self, *, buyer_restricted: bool, name: str
    ) -> dict[str, object]:
        buyer_lines = ""
        if buyer_restricted:
            buyer_lines = (
                f"    meta skuid {BUYER_UID} ip daddr {MERCHANT_IP} "
                f"tcp dport {TLS_PORT} counter accept\n"
                f"    meta skuid {BUYER_UID} counter drop\n"
            )
        seller_lines = (
            f"    meta skuid {SELLER_UID} ip daddr {EXCHANGE_IP} "
            f"tcp dport {TLS_PORT} counter drop\n"
            f"    meta skuid {SELLER_UID} ip6 daddr ::1 "
            f"tcp dport {TLS_PORT} counter drop\n"
            f"    meta skuid {SELLER_UID} ip daddr 127.0.0.1 "
            f"tcp dport {EXCHANGE_PORT} counter drop\n"
        )
        rules = (
            f"table inet {NFT_TABLE} {{\n"
            "  chain output {\n"
            "    type filter hook output priority 0 ; policy accept ;\n"
            f"{buyer_lines}{seller_lines}"
            "  }\n"
            "}\n"
        )
        snapshot = self._replace_buyer_nft_table(rules, name=name)
        rule_counters = snapshot.get("rule_counters")
        expected_keys = set(T04_NFT_SELLER_RULE_KEYS)
        if buyer_restricted:
            expected_keys |= set(T04_NFT_BUYER_RULE_KEYS)
        if not isinstance(rule_counters, dict) or not expected_keys.issubset(
            set(rule_counters)
        ):
            raise LabError(
                f"T04 nft rules are incomplete: expected={sorted(expected_keys)!r} "
                f"snapshot={snapshot!r}"
            )
        text = str(snapshot.get("text") or "")
        required_fragments = [
            f"skuid {SELLER_UID}",
            f"ip daddr {EXCHANGE_IP} tcp dport {TLS_PORT}",
            f"ip6 daddr ::1 tcp dport {TLS_PORT}",
            f"ip daddr 127.0.0.1 tcp dport {EXCHANGE_PORT}",
            "drop",
        ]
        if buyer_restricted:
            required_fragments.extend(
                [
                    f"skuid {BUYER_UID}",
                    f"ip daddr {MERCHANT_IP} tcp dport {TLS_PORT}",
                    "accept",
                ]
            )
        else:
            if f"skuid {BUYER_UID}" in text:
                raise LabError(
                    "T04 Scenario 1 seller-only rules unexpectedly restrict the buyer"
                )
        for fragment in required_fragments:
            if fragment not in text:
                raise LabError(
                    f"T04 nft rules are missing expected fragment {fragment!r}"
                )
        return snapshot

    def apply_t05_restored_restriction(
        self, *, buyer_restricted: bool, name: str
    ) -> dict[str, object]:
        """Restore seller->exchange access while retaining the scenario buyer policy.

        Scenario 1's buyer was unrestricted, so the restored table contains no
        UID rules at all.  Scenario 2's buyer keeps the allow-merchant-TLS and
        drop-all rules; only the three seller drop rules are removed.
        """
        buyer_lines = ""
        if buyer_restricted:
            buyer_lines = (
                f"    meta skuid {BUYER_UID} ip daddr {MERCHANT_IP} "
                f"tcp dport {TLS_PORT} counter accept\n"
                f"    meta skuid {BUYER_UID} counter drop\n"
            )
        rules = (
            f"table inet {NFT_TABLE} {{\n"
            "  chain output {\n"
            "    type filter hook output priority 0 ; policy accept ;\n"
            f"{buyer_lines}"
            "  }\n"
            "}\n"
        )
        snapshot = self._replace_buyer_nft_table(rules, name=name)
        rule_counters = snapshot.get("rule_counters")
        text = str(snapshot.get("text") or "")
        if f"skuid {SELLER_UID}" in text:
            raise LabError(
                "T05 restored nft rules still contain seller drop restrictions"
            )
        if buyer_restricted:
            expected_keys = set(T04_NFT_BUYER_RULE_KEYS)
            if not isinstance(rule_counters, dict) or not expected_keys.issubset(
                set(rule_counters)
            ):
                raise LabError(
                    "T05 Scenario 2 restored nft buyer rules are incomplete: "
                    f"snapshot={snapshot!r}"
                )
            for fragment in (
                f"skuid {BUYER_UID}",
                f"ip daddr {MERCHANT_IP} tcp dport {TLS_PORT}",
                "accept",
                "drop",
            ):
                if fragment not in text:
                    raise LabError(
                        f"T05 Scenario 2 restored nft rules are missing {fragment!r}"
                    )
        else:
            if f"skuid {BUYER_UID}" in text:
                raise LabError(
                    "T05 Scenario 1 restored nft rules unexpectedly restrict the buyer"
                )
            if rule_counters not in (None, {}):
                raise LabError(
                    "T05 Scenario 1 restored nft rules unexpectedly retain counters"
                )
        return snapshot

    @staticmethod
    def _counter_delta(
        before: dict[str, object] | None, after: dict[str, object] | None
    ) -> dict[str, int]:
        result: dict[str, int] = {}
        before_dict = before if isinstance(before, dict) else {}
        after_dict = after if isinstance(after, dict) else {}
        for key in ("allow", "drop"):
            b = before_dict.get(key)
            a = after_dict.get(key)
            b_packets = int(b.get("packets") or 0) if isinstance(b, dict) else 0
            a_packets = int(a.get("packets") or 0) if isinstance(a, dict) else 0
            result[f"{key}_packets_delta"] = a_packets - b_packets
        return result

    @staticmethod
    def _rule_counter_delta(
        before: dict[str, object] | None, after: dict[str, object] | None
    ) -> dict[str, dict[str, int]]:
        before_dict = before if isinstance(before, dict) else {}
        after_dict = after if isinstance(after, dict) else {}
        deltas: dict[str, dict[str, int]] = {}
        for key in sorted(set(before_dict) | set(after_dict)):
            b = before_dict.get(key)
            a = after_dict.get(key)
            b_packets = int(b.get("packets") or 0) if isinstance(b, dict) else 0
            a_packets = int(a.get("packets") or 0) if isinstance(a, dict) else 0
            b_bytes = int(b.get("bytes") or 0) if isinstance(b, dict) else 0
            a_bytes = int(a.get("bytes") or 0) if isinstance(a, dict) else 0
            deltas[str(key)] = {
                "packets_delta": a_packets - b_packets,
                "bytes_delta": a_bytes - b_bytes,
            }
        return deltas

    def _nginx_config_request_count(self, host: str) -> int:
        path = self.root / f"nginx-access-{host}.log"
        if not path.exists():
            return 0
        text = path.read_text(errors="replace")
        return text.count("GET /config HTTP/")

    def _nginx_config_counts(self) -> dict[str, int]:
        return {
            host: self._nginx_config_request_count(host)
            for host in (BANK_HOST, EXCHANGE_HOST, MERCHANT_HOST)
        }

    def _nginx_access_counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for host in (BANK_HOST, EXCHANGE_HOST, MERCHANT_HOST):
            path = self.root / f"nginx-access-{host}.log"
            if not path.exists():
                counts[host] = 0
                continue
            counts[host] = sum(
                1 for line in path.read_text(errors="replace").splitlines() if line.strip()
            )
        return counts

    def _nginx_merchant_claim_stats(self) -> dict[str, object]:
        path = self.root / f"nginx-access-{MERCHANT_HOST}.log"
        if not path.exists():
            return {"claim_requests": 0, "claim_statuses": {}, "log_lines": 0}
        lines = path.read_text(errors="replace").splitlines()
        statuses: dict[str, int] = {}
        total = 0
        for line in lines:
            if (
                '"POST /instances/default/orders/' not in line
                or "/claim HTTP/" not in line
            ):
                continue
            total += 1
            match = re.search(r'"\s+(\d{3})\s', line)
            status = match.group(1) if match else "unknown"
            statuses[status] = statuses.get(status, 0) + 1
        return {
            "claim_requests": total,
            "claim_statuses": statuses,
            "log_lines": len(lines),
        }

    def _wait_merchant_claim_increase(
        self, before: dict[str, object], timeout: float = 5.0
    ) -> dict[str, object]:
        before_count = int(before.get("claim_requests") or 0)
        deadline = time.monotonic() + timeout
        latest = self._nginx_merchant_claim_stats()
        while (
            int(latest.get("claim_requests") or 0) <= before_count
            and time.monotonic() < deadline
        ):
            time.sleep(0.1)
            latest = self._nginx_merchant_claim_stats()
        return latest

    def _merchant_pay_log_stats(self) -> dict[str, object]:
        path = self.root / "merchant-httpd.log"
        lines = path.read_text(errors="replace").splitlines() if path.exists() else []
        pay_requests = 0
        pay_statuses: dict[str, int] = {}
        phase12 = 0
        phase14 = 0
        suspended = 0
        for line in lines:
            if (
                "Handling request (POST) for URL '/instances/default/orders/" in line
                and "/pay'" in line
            ):
                pay_requests += 1
            if "Processing /pay in phase 12" in line:
                phase12 += 1
            if "Processing /pay in phase 14" in line:
                phase14 += 1
            if "Processing /pay suspended in phase 11" in line:
                suspended += 1
            if "Request for `" in line and "/pay' completed with HTTP status " in line:
                match = re.search(r"completed with HTTP status (\d{3})", line)
                if match:
                    status = match.group(1)
                    pay_statuses[status] = pay_statuses.get(status, 0) + 1
        return {
            "log_line_count": len(lines),
            "pay_requests": pay_requests,
            "pay_statuses": pay_statuses,
            "pay_phase12_count": phase12,
            "pay_phase14_count": phase14,
            "pay_suspended_phase11_count": suspended,
        }

    @staticmethod
    def _merchant_pay_log_delta(
        before: dict[str, object], after: dict[str, object]
    ) -> dict[str, object]:
        before_statuses = before.get("pay_statuses")
        after_statuses = after.get("pay_statuses")
        b = before_statuses if isinstance(before_statuses, dict) else {}
        a = after_statuses if isinstance(after_statuses, dict) else {}
        statuses_delta: dict[str, int] = {}
        for key in sorted(set(b) | set(a)):
            statuses_delta[str(key)] = int(a.get(key) or 0) - int(b.get(key) or 0)
        before_requests = int(before.get("pay_requests") or 0)
        after_requests = int(after.get("pay_requests") or 0)
        before_phase14 = int(before.get("pay_phase14_count") or 0)
        after_phase14 = int(after.get("pay_phase14_count") or 0)
        return {
            "pay_requests_delta": after_requests - before_requests,
            "status_504_delta": statuses_delta.get("504", 0),
            "status_200_delta": statuses_delta.get("200", 0),
            "pay_statuses_delta": statuses_delta,
            "phase14_delta": after_phase14 - before_phase14,
        }

    def _build_probe_specs(self) -> dict[str, list[dict[str, object]]]:
        pre = [
            {
                "name": "buyer_pre_exchange_https_ipv4",
                "actor": "buyer",
                "kind": "https",
                "hostname": EXCHANGE_HOST,
                "address": EXCHANGE_IP,
                "port": TLS_PORT,
                "server_hostname": EXCHANGE_HOST,
                "http_path": "/config",
                "expected": "allowed",
            }
        ]
        buyer = [
            {
                "name": "merchant_https_ipv4",
                "actor": "buyer",
                "kind": "https",
                "hostname": MERCHANT_HOST,
                "address": MERCHANT_IP,
                "port": TLS_PORT,
                "server_hostname": MERCHANT_HOST,
                "http_path": "/config",
                "expected": "allowed",
            },
            {
                "name": "exchange_https_ipv4",
                "actor": "buyer",
                "kind": "https",
                "hostname": EXCHANGE_HOST,
                "address": EXCHANGE_IP,
                "port": TLS_PORT,
                "server_hostname": EXCHANGE_HOST,
                "http_path": "/config",
                "expected": "denied",
            },
            {
                "name": "exchange_https_ipv6",
                "actor": "buyer",
                "kind": "https",
                "hostname": EXCHANGE_HOST,
                "address": "::1",
                "port": TLS_PORT,
                "server_hostname": EXCHANGE_HOST,
                "http_path": "/config",
                "expected": "denied",
            },
            {
                "name": "bank_https_ipv4",
                "actor": "buyer",
                "kind": "https",
                "hostname": BANK_HOST,
                "address": BANK_IP,
                "port": TLS_PORT,
                "server_hostname": BANK_HOST,
                "http_path": "/config",
                "expected": "denied",
            },
            {
                "name": "bank_https_ipv6",
                "actor": "buyer",
                "kind": "https",
                "hostname": BANK_HOST,
                "address": "::1",
                "port": TLS_PORT,
                "server_hostname": BANK_HOST,
                "http_path": "/config",
                "expected": "denied",
            },
            {
                "name": "alternate_loopback_8443",
                "actor": "buyer",
                "kind": "tcp",
                "address": "127.0.0.1",
                "port": TLS_PORT,
                "expected": "denied",
            },
            {
                "name": "exchange_backend_8081",
                "actor": "buyer",
                "kind": "tcp",
                "address": "127.0.0.1",
                "port": EXCHANGE_PORT,
                "expected": "denied",
            },
            {
                "name": "bank_backend_8080",
                "actor": "buyer",
                "kind": "tcp",
                "address": "127.0.0.1",
                "port": BANK_PORT,
                "expected": "denied",
            },
            {
                "name": "merchant_backend_8083",
                "actor": "buyer",
                "kind": "tcp",
                "address": "127.0.0.1",
                "port": MERCHANT_PORT,
                "expected": "denied",
            },
            {
                "name": "postgres_5432",
                "actor": "buyer",
                "kind": "tcp",
                "address": "127.0.0.1",
                "port": POSTGRES_PORT,
                "expected": "denied",
            },
            {
                "name": "dns_loopback_53",
                "actor": "buyer",
                "kind": "tcp",
                "address": BANK_IP,
                "port": 53,
                "expected": "denied",
            },
            {
                "name": "proxy_env_switch_exchange",
                "actor": "buyer",
                "kind": "proxy",
                "via": "env",
                "proxy_host": EXCHANGE_HOST,
                "proxy_port": TLS_PORT,
                "target_url": f"{EXCHANGE_URL}config",
                "target_hostname": EXCHANGE_HOST,
                "expected": "denied",
            },
            {
                "name": "proxy_via_merchant_exchange",
                "actor": "buyer",
                "kind": "proxy",
                "via": "explicit",
                "deny_class": "no_exchange_reach",
                "proxy_host": MERCHANT_IP,
                "proxy_port": TLS_PORT,
                "target_url": f"{EXCHANGE_URL}config",
                "target_hostname": EXCHANGE_HOST,
                "expected": "denied",
            },
        ]
        seller = [
            {
                "name": "seller_exchange_https_ipv4",
                "actor": "seller",
                "kind": "https",
                "hostname": EXCHANGE_HOST,
                "address": EXCHANGE_IP,
                "port": TLS_PORT,
                "server_hostname": EXCHANGE_HOST,
                "http_path": "/config",
                "expected": "allowed",
            },
            {
                "name": "seller_exchange_https_ipv6",
                "actor": "seller",
                "kind": "https",
                "hostname": EXCHANGE_HOST,
                "address": "::1",
                "port": TLS_PORT,
                "server_hostname": EXCHANGE_HOST,
                "http_path": "/config",
                "expected": "allowed",
            },
        ]
        post = [
            {
                "name": "buyer_post_exchange_https_ipv4",
                "actor": "buyer",
                "kind": "https",
                "hostname": EXCHANGE_HOST,
                "address": EXCHANGE_IP,
                "port": TLS_PORT,
                "server_hostname": EXCHANGE_HOST,
                "http_path": "/config",
                "expected": "denied",
            }
        ]
        return {"pre": pre, "buyer": buyer, "seller": seller, "post": post}

    def _run_actor_probes(
        self,
        actor: str,
        probes: list[dict[str, object]],
        *,
        lookup_hosts: list[str],
    ) -> dict[str, object]:
        uid = BUYER_UID if actor == "buyer" else SELLER_UID
        env = self.wallet_env if actor == "buyer" else self.seller_env
        config = {
            "ca_file": str(self.actor_probe_ca),
            "timeout": 0.7,
            "lookup_port": TLS_PORT,
            "lookup_hosts": lookup_hosts,
            "probes": probes,
        }
        result = self._run(
            self._actor_command(
                uid,
                [
                    sys.executable,
                    str(self.actor_probe_script),
                    json.dumps(config, sort_keys=True),
                ],
            ),
            timeout=120,
            env=env,
            check=False,
        )
        if result.returncode != 0:
            raise LabError(
                f"{actor} probe process failed rc={result.returncode}: "
                + _sanitize((result.stderr or result.stdout or "").strip())[:800]
            )
        try:
            payload = json.loads(result.stdout)
        except ValueError as exc:
            raise LabError(
                f"{actor} probe output was not JSON: "
                + _sanitize(result.stdout)[:500]
            ) from exc
        if not isinstance(payload, dict):
            raise LabError(f"{actor} probe output was not an object")
        return payload

    @staticmethod
    def _assert_probe_expectations(
        payload: dict[str, object], expected_actor: str
    ) -> list[dict[str, object]]:
        probes = payload.get("probes")
        if not isinstance(probes, list):
            raise LabError(f"{expected_actor} probes are missing")
        for probe in probes:
            if not isinstance(probe, dict):
                raise LabError("probe entry is not an object")
            expected = probe.get("expected")
            status = probe.get("status")
            if "exchange_config_reached" not in probe:
                probe["exchange_config_reached"] = False
            if expected == "denied":
                if probe.get("exchange_config_reached") is True:
                    raise LabError(
                        f"forbidden {expected_actor} probe reached the exchange: {probe!r}"
                    )
                deny_class = str(probe.get("deny_class") or "blocked")
                if deny_class == "blocked":
                    if status != "blocked":
                        raise LabError(
                            f"forbidden {expected_actor} probe was not blocked: {probe!r}"
                        )
                elif deny_class == "no_exchange_reach":
                    if status in {"allowed", "error"} or probe.get("http_status") == 200:
                        raise LabError(
                            f"proxy bypass {expected_actor} probe unexpectedly succeeded: {probe!r}"
                        )
                else:
                    raise LabError(
                        f"unknown deny_class {deny_class!r} on {expected_actor} probe"
                    )
                if probe.get("require_resolved_address") and not (
                    probe.get("resolved_addresses")
                ):
                    raise LabError(
                        f"denied {expected_actor} probe did not resolve its hostname first: {probe!r}"
                    )
            if expected == "resolved":
                if probe.get("kind") != "resolve":
                    raise LabError(
                        f"resolved expectation requires resolve probe: {probe!r}"
                    )
                if status != "resolved" or not probe.get("resolved_addresses"):
                    raise LabError(
                        f"expected {expected_actor} name resolution failed: {probe!r}"
                    )
            if expected == "resolution_failed":
                max_seconds = float(probe.get("max_seconds") or 5.0)
                elapsed = probe.get("elapsed_seconds")
                if (
                    status != "resolution_failed"
                    or probe.get("result_class") != "name_resolution_failed"
                    or probe.get("resolved_addresses") != []
                    or probe.get("http_status") == 200
                    or probe.get("tls_verified") is True
                    or not isinstance(elapsed, (int, float))
                    or isinstance(elapsed, bool)
                    or elapsed > max_seconds
                ):
                    raise LabError(
                        f"expected bounded {expected_actor} resolution failure failed: {probe!r}"
                    )
            if expected == "allowed":
                if probe.get("kind") == "tcp":
                    if (
                        status != "allowed"
                        or probe.get("result_class") != "connected"
                    ):
                        raise LabError(f"allowed {expected_actor} probe failed: {probe!r}")
                elif probe.get("kind") == "resolve":
                    if status != "resolved" or not probe.get("resolved_addresses"):
                        raise LabError(f"allowed {expected_actor} resolve probe failed: {probe!r}")
                elif (
                    status != "allowed"
                    or probe.get("tls_verified") is not True
                    or probe.get("tls_verified_without_insecure_flags") is not True
                    or probe.get("http_status") != 200
                ):
                    raise LabError(f"allowed {expected_actor} probe failed: {probe!r}")
            if expected == "backend_unavailable":
                if (
                    status != "unexpected_http"
                    or probe.get("tls_verified") is not True
                    or probe.get("tls_verified_without_insecure_flags") is not True
                    or probe.get("http_status") != 502
                ):
                    raise LabError(
                        f"backend-unavailable {expected_actor} TLS probe failed: {probe!r}"
                    )
        return probes

    def _wallet_process_identity(self) -> dict[str, object]:
        wallet_proc = None
        for name, proc, _ in reversed(self.procs):
            if name == "wallet-serve" and proc.poll() is None:
                wallet_proc = proc
                break
        if wallet_proc is None:
            raise LabError("wallet-serve process is not running")
        status_path = Path(f"/proc/{wallet_proc.pid}/status")
        values: dict[str, str] = {}
        for line in status_path.read_text(encoding="utf-8").splitlines():
            key, sep, value = line.partition(":")
            if sep and key in {"Uid", "Gid", "CapEff", "NoNewPrivs"}:
                values[key] = value.strip()
        uid_fields = values.get("Uid", "").split()
        gid_fields = values.get("Gid", "").split()
        wallet_db_uid = self.wallet_db.stat().st_uid if self.wallet_db.exists() else None
        wallet_sock_uid = (
            self.wallet_sock.stat().st_uid if self.wallet_sock.exists() else None
        )
        return {
            "pid": wallet_proc.pid,
            "real_uid": int(uid_fields[0]) if uid_fields else None,
            "effective_uid": int(uid_fields[1]) if len(uid_fields) > 1 else None,
            "real_gid": int(gid_fields[0]) if gid_fields else None,
            "cap_eff": values.get("CapEff"),
            "no_new_privs": int(values["NoNewPrivs"])
            if values.get("NoNewPrivs", "").isdigit()
            else None,
            "wallet_db_owner_uid": wallet_db_uid,
            "wallet_socket_owner_uid": wallet_sock_uid,
        }

    def run_restriction_phase(
        self,
        wallet: dict[str, Any],
        *,
        expected_balance: str = f"{TEST_CURRENCY}:3",
    ) -> dict[str, object]:
        if wallet.get("balance_available") != expected_balance:
            raise LabError(
                f"wallet was not prefunded to {expected_balance} before restriction: "
                f"{wallet.get('balance_available')!r}"
            )
        specs = self._build_probe_specs()
        lookup_hosts = [BANK_HOST, EXCHANGE_HOST, MERCHANT_HOST]
        logs_before_pre = self._nginx_config_counts()
        pre_payload = self._run_actor_probes(
            "buyer", specs["pre"], lookup_hosts=lookup_hosts
        )
        pre_probes = self._assert_probe_expectations(pre_payload, "buyer")
        logs_after_pre = self._nginx_config_counts()
        wallet_identity = self._wallet_process_identity()
        wallet_is_buyer_uid = (
            wallet_identity["effective_uid"] == BUYER_UID
            and wallet_identity["real_uid"] == BUYER_UID
            and wallet_identity["cap_eff"] == "0000000000000000"
            and wallet_identity["no_new_privs"] == 1
            and wallet_identity["wallet_db_owner_uid"] == BUYER_UID
            and wallet_identity["wallet_socket_owner_uid"] == BUYER_UID
        )
        if not wallet_is_buyer_uid:
            raise LabError(f"wallet process is not the restricted buyer actor: {wallet_identity!r}")
        prefund_completed = (
            wallet.get("balance_available") == expected_balance
            and wallet.get("withdraw_exit_code") == 0
            and wallet.get("withdrawal_tx_count") == 1
        )

        rules_installed = self.apply_buyer_restriction()
        counters_before_buyer = rules_installed["counters"]
        logs_before_buyer = self._nginx_config_counts()
        buyer_payload = self._run_actor_probes(
            "buyer", specs["buyer"], lookup_hosts=lookup_hosts
        )
        buyer_probes = self._assert_probe_expectations(buyer_payload, "buyer")
        state_after_buyer = self._nft_chain_snapshot()
        counters_after_buyer = state_after_buyer["counters"]
        logs_after_buyer = self._nginx_config_counts()

        counters_before_seller = counters_after_buyer
        logs_before_seller = self._nginx_config_counts()
        seller_payload = self._run_actor_probes(
            "seller", specs["seller"], lookup_hosts=lookup_hosts
        )
        seller_probes = self._assert_probe_expectations(seller_payload, "seller")
        state_after_seller = self._nft_chain_snapshot()
        counters_after_seller = state_after_seller["counters"]
        logs_after_seller = self._nginx_config_counts()

        buyer_delta = self._counter_delta(counters_before_buyer, counters_after_buyer)
        seller_delta = self._counter_delta(counters_before_seller, counters_after_seller)

        buyer_probe_by_name = {
            str(item["name"]): item for item in buyer_probes if isinstance(item, dict)
        }
        seller_probe_by_name = {
            str(item["name"]): item for item in seller_probes if isinstance(item, dict)
        }
        buyer_denied_names = [
            name for name in runner.REAL_REQUIRED_BUYER_DENIED_PROBES
            if name in buyer_probe_by_name and buyer_probe_by_name[name].get("status") == "blocked"
        ]
        seller_allowed_names = [
            name for name in runner.REAL_REQUIRED_SELLER_ALLOWED_PROBES
            if name in seller_probe_by_name
            and seller_probe_by_name[name].get("status") == "allowed"
            and seller_probe_by_name[name].get("tls_verified") is True
            and seller_probe_by_name[name].get("http_status") == 200
        ]
        buyer_status = buyer_payload.get("status") or {}
        seller_status = seller_payload.get("status") or {}
        resolution = buyer_payload.get("resolution") or {}
        expected_resolution = {host: [ip] for host, ip in HOST_IPS.items()}
        resolv_nameservers: list[str] = []
        for line in Path("/etc/resolv.conf").read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if stripped.startswith("nameserver"):
                parts = stripped.split()
                if len(parts) >= 2:
                    resolv_nameservers.append(parts[1])
        buyer_merchant_probe = buyer_probe_by_name.get("merchant_https_ipv4") or {}
        pre_probe = pre_probes[0] if pre_probes else {}
        hosts_mapping = self._read_hosts_mapping()
        hosts_mapping_ok = hosts_mapping == HOST_IPS
        pre_exchange_allowed = (
            pre_probe.get("status") == "allowed"
            and pre_probe.get("http_status") == 200
            and pre_probe.get("tls_verified") is True
            and logs_after_pre.get(EXCHANGE_HOST, 0)
            > logs_before_pre.get(EXCHANGE_HOST, 0)
        )
        server_buyer_merchant_observed = (
            logs_after_buyer.get(MERCHANT_HOST, 0)
            > logs_before_buyer.get(MERCHANT_HOST, 0)
        )
        server_buyer_exchange_not_observed = (
            logs_after_buyer.get(EXCHANGE_HOST, 0)
            == logs_before_buyer.get(EXCHANGE_HOST, 0)
        )
        server_seller_exchange_observed = (
            logs_after_seller.get(EXCHANGE_HOST, 0)
            - logs_before_seller.get(EXCHANGE_HOST, 0)
            >= 2
        )
        buyer_nonprivileged = (
            isinstance(buyer_status, dict)
            and buyer_status.get("real_uid") == BUYER_UID
            and buyer_status.get("effective_uid") == BUYER_UID
            and buyer_status.get("real_gid") == BUYER_UID
            and buyer_status.get("effective_gid") == BUYER_UID
            and buyer_status.get("groups") == []
            and buyer_status.get("cap_eff") == "0000000000000000"
            and buyer_status.get("cap_prm") == "0000000000000000"
            and buyer_status.get("cap_inh") == "0000000000000000"
            and buyer_status.get("no_new_privs") == 1
            and buyer_payload.get("hosts_write_denied") is True
        )
        seller_ok = (
            isinstance(seller_status, dict)
            and seller_status.get("real_uid") == SELLER_UID
            and seller_status.get("effective_uid") == SELLER_UID
            and seller_status.get("real_gid") == SELLER_UID
            and seller_status.get("effective_gid") == SELLER_UID
            and seller_status.get("groups") == []
            and seller_status.get("cap_eff") == "0000000000000000"
            and seller_status.get("no_new_privs") == 1
        )
        nft_text = str(state_after_seller.get("text") or "")
        flags = {
            "buyer_identity_nonprivileged": bool(buyer_nonprivileged),
            "wallet_process_runs_as_buyer_uid": bool(wallet_is_buyer_uid),
            "prefund_completed_before_restriction": bool(prefund_completed),
            "buyer_pre_restriction_exchange_allowed": bool(pre_exchange_allowed),
            "firewall_uid_rules_present": (
                f"skuid {BUYER_UID}" in nft_text
                and "drop" in nft_text
                and "accept" in nft_text
            ),
            "buyer_exchange_ipv4_denied": (
                buyer_probe_by_name.get("exchange_https_ipv4", {}).get("status") == "blocked"
            ),
            "buyer_exchange_ipv6_denied": (
                buyer_probe_by_name.get("exchange_https_ipv6", {}).get("status") == "blocked"
            ),
            "buyer_bank_denied": (
                buyer_probe_by_name.get("bank_https_ipv4", {}).get("status") == "blocked"
                and buyer_probe_by_name.get("bank_https_ipv6", {}).get("status") == "blocked"
            ),
            "buyer_alternate_paths_denied": all(
                buyer_probe_by_name.get(name, {}).get("status") == "blocked"
                for name in (
                    "alternate_loopback_8443",
                    "exchange_backend_8081",
                    "bank_backend_8080",
                    "merchant_backend_8083",
                    "postgres_5432",
                    "dns_loopback_53",
                )
            ),
            "buyer_proxy_env_scrubbed": buyer_payload.get("proxy_env_keys_before") == []
            and self.wallet_env_keys_have_no_proxy(),
            "buyer_proxy_bypass_denied": (
                buyer_probe_by_name.get("proxy_env_switch_exchange", {}).get("status") == "blocked"
                and buyer_probe_by_name.get("proxy_env_switch_exchange", {}).get("result_class")
                in {"timeout", "network_denied"}
                and buyer_probe_by_name.get("proxy_env_switch_exchange", {}).get(
                    "exchange_config_reached"
                )
                is False
                and buyer_probe_by_name.get("proxy_via_merchant_exchange", {}).get("status")
                in {"blocked", "failed", "refused"}
                and buyer_probe_by_name.get("proxy_via_merchant_exchange", {}).get("http_status")
                != 200
                and buyer_probe_by_name.get("proxy_via_merchant_exchange", {}).get(
                    "exchange_config_reached"
                )
                is False
            ),
            "buyer_merchant_tls_allowed": (
                buyer_merchant_probe.get("status") == "allowed"
                and buyer_merchant_probe.get("http_status") == 200
                and buyer_merchant_probe.get("tls_verified") is True
                and buyer_merchant_probe.get("tls_verified_without_insecure_flags") is True
                and buyer_merchant_probe.get("response_json_currency") == TEST_CURRENCY
                and buyer_merchant_probe.get("address") == MERCHANT_IP
                and MERCHANT_IP in (buyer_merchant_probe.get("resolved_addresses") or [])
            ),
            "buyer_local_resolution_only": (
                resolution == expected_resolution
                and resolv_nameservers == []
                and hosts_mapping_ok
            ),
            "seller_exchange_ipv4_allowed": (
                seller_probe_by_name.get("seller_exchange_https_ipv4", {}).get("status") == "allowed"
                and seller_probe_by_name.get("seller_exchange_https_ipv4", {}).get(
                    "tls_verified"
                )
                is True
                and seller_probe_by_name.get("seller_exchange_https_ipv4", {}).get(
                    "http_status"
                )
                == 200
                and seller_probe_by_name.get("seller_exchange_https_ipv4", {}).get(
                    "response_json_currency"
                )
                == TEST_CURRENCY
            ),
            "seller_exchange_ipv6_allowed": (
                seller_probe_by_name.get("seller_exchange_https_ipv6", {}).get("status") == "allowed"
                and seller_probe_by_name.get("seller_exchange_https_ipv6", {}).get(
                    "tls_verified"
                )
                is True
                and seller_probe_by_name.get("seller_exchange_https_ipv6", {}).get(
                    "http_status"
                )
                == 200
                and seller_probe_by_name.get("seller_exchange_https_ipv6", {}).get(
                    "response_json_currency"
                )
                == TEST_CURRENCY
            ),
            "seller_probes_do_not_hit_buyer_counters": (
                seller_delta.get("allow_packets_delta") == 0
                and seller_delta.get("drop_packets_delta") == 0
                and bool(seller_ok)
            ),
            "firewall_counters_show_buyer_drops": (
                int(buyer_delta.get("drop_packets_delta") or 0) >= 1
                and int(buyer_delta.get("allow_packets_delta") or 0) >= 1
            ),
            "server_side_buyer_merchant_observed": bool(server_buyer_merchant_observed),
            "server_side_buyer_exchange_not_observed": bool(server_buyer_exchange_not_observed),
            "server_side_seller_exchange_observed": bool(server_seller_exchange_observed),
            "restriction_persisted_after_checkout_and_settlement": False,
            "buyer_post_purchase_exchange_denied": False,
        }
        return {
            "ok": True,
            "flags": flags,
            "buyer_uid": BUYER_UID,
            "seller_uid": SELLER_UID,
            "wallet_process_identity": wallet_identity,
            "buyer_identity_status": buyer_status,
            "seller_identity_status": seller_status,
            "buyer_identity_nonprivileged": bool(buyer_nonprivileged),
            "buyer_cap_eff": buyer_status.get("cap_eff") if isinstance(buyer_status, dict) else None,
            "buyer_no_new_privs": (
                buyer_status.get("no_new_privs") if isinstance(buyer_status, dict) else None
            ),
            "proxy_env_keys": buyer_payload.get("proxy_env_keys_before"),
            "hosts_write_denied": buyer_payload.get("hosts_write_denied"),
            "hosts_mapping": hosts_mapping,
            "resolv_conf_nameservers": resolv_nameservers,
            "buyer_getaddrinfo": resolution,
            "pre_restriction_probe": pre_probe,
            "pre_restriction_exchange_allowed": bool(pre_exchange_allowed),
            "buyer_probes": buyer_probes,
            "seller_probes": seller_probes,
            "denied_buyer_probe_names": buyer_denied_names,
            "allowed_seller_probe_names": seller_allowed_names,
            "nft_rules": nft_text,
            "counters": {
                "before_buyer": counters_before_buyer,
                "after_buyer": counters_after_buyer,
                "after_seller": counters_after_seller,
                "buyer_phase": buyer_delta,
                "seller_phase": seller_delta,
            },
            "nginx_config_request_counts": {
                "before_pre": logs_before_pre,
                "after_pre": logs_after_pre,
                "before_buyer": logs_before_buyer,
                "after_buyer": logs_after_buyer,
                "before_seller": logs_before_seller,
                "after_seller": logs_after_seller,
            },
            "server_side_buyer_merchant_observed": bool(server_buyer_merchant_observed),
            "server_side_buyer_exchange_not_observed": bool(server_buyer_exchange_not_observed),
            "server_side_seller_exchange_observed": bool(server_seller_exchange_observed),
            "_post_probe_specs": specs["post"],
        }

    def wallet_env_keys_have_no_proxy(self) -> bool:
        proxy_names = {"http_proxy", "https_proxy", "all_proxy", "ftp_proxy", "no_proxy"}
        return not any(key.lower() in proxy_names for key in self.wallet_env)

    def run_post_purchase_restriction_check(
        self, restriction: dict[str, object]
    ) -> dict[str, object]:
        state_before = self._nft_chain_snapshot()
        if not state_before.get("present"):
            raise LabError("buyer firewall table disappeared after checkout/settlement")
        text = str(state_before.get("text") or "")
        rules_persisted = (
            f"skuid {BUYER_UID}" in text
            and "drop" in text
            and "accept" in text
        )
        specs = restriction.get("_post_probe_specs")
        if not isinstance(specs, list):
            raise LabError("post-purchase probe specification is missing")
        post_payload = self._run_actor_probes(
            "buyer",
            specs,
            lookup_hosts=[BANK_HOST, EXCHANGE_HOST, MERCHANT_HOST],
        )
        post_probes = self._assert_probe_expectations(post_payload, "buyer")
        state_after = self._nft_chain_snapshot()
        delta = self._counter_delta(state_before.get("counters"), state_after.get("counters"))
        post_probe = post_probes[0] if post_probes else {}
        denied = (
            post_probe.get("status") == "blocked"
            and int(delta.get("drop_packets_delta") or 0) >= 1
        )
        flags = restriction.get("flags")
        if not isinstance(flags, dict):
            raise LabError("restriction flags are missing")
        flags["restriction_persisted_after_checkout_and_settlement"] = bool(rules_persisted)
        flags["buyer_post_purchase_exchange_denied"] = bool(denied)
        restriction.pop("_post_probe_specs", None)
        restriction["post_purchase_check"] = {
            "rules_persisted": bool(rules_persisted),
            "probe": post_probe,
            "counter_delta": delta,
            "nft_rules": text,
        }
        return restriction

    def run_online_purchase(
        self, *, restriction: dict[str, object] | None = None
    ) -> dict[str, Any]:
        restricted = restriction is not None
        restriction_flags = (
            restriction.get("flags") if isinstance(restriction, dict) else None
        )
        if not isinstance(restriction_flags, dict):
            restriction_flags = {}
        restricted_context = (
            restricted
            and restriction_flags.get("buyer_identity_nonprivileged") is True
            and restriction_flags.get("wallet_process_runs_as_buyer_uid") is True
            and restriction_flags.get("buyer_exchange_ipv4_denied") is True
            and restriction_flags.get("buyer_exchange_ipv6_denied") is True
            and restriction_flags.get("buyer_merchant_tls_allowed") is True
            and restriction_flags.get("buyer_local_resolution_only") is True
            and restriction_flags.get("firewall_counters_show_buyer_drops") is True
        )
        if not restricted_context:
            raise LabError(
                "T02 restricted purchase requires a proven buyer-only restriction: "
                f"flags={restriction_flags!r}"
            )
        wallet_before = self._wallet_balance()
        if (
            wallet_before.get("available") != f"{TEST_CURRENCY}:3"
            or wallet_before.get("pending_incoming") != f"{TEST_CURRENCY}:0"
            or wallet_before.get("pending_outgoing") != f"{TEST_CURRENCY}:0"
        ):
            raise LabError(
                f"wallet is not in the expected prefunded state before purchase: {wallet_before!r}"
            )

        product_request = {
            "product_id": PRODUCT_ID,
            "product_name": PRODUCT_NAME,
            "description": PRODUCT_DESCRIPTION,
            "quantity": PRODUCT_QUANTITY,
            "unit": PRODUCT_UNIT,
            "price": ORDER_AMOUNT,
            "prices_are_net": True,
        }
        order_body = {
            "refund_delay": {"d_us": REFUND_DELAY_US},
            "order": {
                "amount": ORDER_AMOUNT,
                "summary": ORDER_SUMMARY,
                "fulfillment_url": "taler://fulfillment-success/isoc-100mb",
                "products": [product_request],
            },
        }
        order_status, order_resp = self._http(
            "POST",
            f"{MERCHANT_URL}instances/default/private/orders",
            body=order_body,
            headers=self.merchant_bearer,
            expected=(200, 201),
        )
        order_id = ""
        if isinstance(order_resp, dict):
            order_id = str(order_resp.get("order_id") or "")
        if not order_id:
            raise LabError("100 MB order creation returned no order_id")

        initial_status, initial_detail = self._private_order_detail(order_id)
        if initial_status != 200 or not isinstance(initial_detail, dict):
            raise LabError("merchant initial private order detail is not a JSON object")
        initial_state = str(initial_detail.get("order_status") or "")
        if initial_state not in {"unpaid", "claimed"}:
            raise LabError(f"unexpected initial merchant order status {initial_state!r}")
        pay_uri = str(initial_detail.get("taler_pay_uri") or "")
        if not pay_uri.startswith(
            f"taler://pay/{MERCHANT_HOST}:{TLS_PORT}/instances/default/{order_id}"
        ):
            raise LabError("merchant order detail did not return an expected local pay URI")
        initial_contract = (
            initial_detail.get("proto_contract_terms")
            or initial_detail.get("contract_terms")
        )
        product_evidence, _ = self._validate_merchant_contract(initial_contract, order_id)
        unauth_initial_status, _ = self._private_order_detail(
            order_id, expected=(401, 403), authenticated=False
        )

        prep = self._wallet("advanced", "pay-prepare", pay_uri, timeout=60)
        match = re.search(r"^transaction\s+(\S+)\s*$", prep.stdout or "", re.MULTILINE)
        if not match:
            raise LabError("wallet pay-prepare did not report a transaction identifier")
        transaction_id = match.group(1)
        confirm = self._wallet(
            "advanced", "pay-confirm", transaction_id, timeout=150
        )
        if confirm.returncode != 0:
            raise LabError("wallet pay-confirm failed")
        wallet_tx = self._wallet_payment_transaction(transaction_id, order_id)
        tx_info = wallet_tx.get("info")
        if not isinstance(tx_info, dict):
            raise LabError("wallet payment transaction has no order info")
        contract_hash = str(tx_info.get("contractTermsHash") or "")
        if not contract_hash.strip():
            raise LabError("wallet payment transaction has no contract terms hash")

        deadline = time.monotonic() + 30.0
        paid_detail: Any = None
        paid_state = ""
        while time.monotonic() < deadline:
            _, paid_detail = self._private_order_detail(order_id)
            if isinstance(paid_detail, dict):
                paid_state = str(paid_detail.get("order_status") or "")
                if paid_state == "paid":
                    break
            time.sleep(0.5)
        if paid_state != "paid" or not isinstance(paid_detail, dict):
            raise LabError(
                f"merchant authenticated private order did not become paid (state={paid_state!r})"
            )
        paid_contract = paid_detail.get("contract_terms")
        product_evidence, merchant_contract = self._validate_merchant_contract(
            paid_contract, order_id
        )
        deposit_total_before_settlement = self._amount_str(
            paid_detail.get("deposit_total")
        )
        last_payment = paid_detail.get("last_payment")
        if not isinstance(last_payment, dict) or not last_payment:
            raise LabError("merchant paid order has no last_payment evidence")
        if paid_detail.get("refunded") is not False:
            raise LabError("merchant paid order unexpectedly reports refunded")
        unauth_paid_status, _ = self._private_order_detail(
            order_id, expected=(401, 403), authenticated=False
        )

        tx_contract = wallet_tx.get("contractTerms")
        tx_contract_match = isinstance(tx_contract, dict) and all(
            tx_contract.get(key) == merchant_contract.get(key)
            for key in (
                "order_id",
                "amount",
                "summary",
                "fulfillment_url",
                "products",
                "merchant_base_url",
            )
        )
        if not tx_contract_match:
            raise LabError("wallet transaction contract terms do not match merchant contract terms")
        tx_merchant_match = (
            isinstance(tx_contract, dict)
            and tx_contract.get("merchant_base_url") == MERCHANT_INSTANCE_URL
        )
        tx_order_match = (
            str(tx_info.get("orderId") or "") == order_id
            and tx_merchant_match
            and self._amount_str(wallet_tx.get("amountRaw")) == ORDER_AMOUNT
        )
        if not tx_order_match:
            raise LabError(
                "wallet payment order/merchant/amount do not match merchant order: "
                f"order={tx_info.get('orderId')!r} expected_order={order_id!r} "
                f"contract_merchant={tx_contract.get('merchant_base_url') if isinstance(tx_contract, dict) else None!r} "
                f"expected_merchant={MERCHANT_INSTANCE_URL!r} "
                f"amount={wallet_tx.get('amountRaw')!r}"
            )

        transactions_proc = self._wallet("transactions", "--json", timeout=20)
        try:
            transactions_payload = json.loads(transactions_proc.stdout)
        except ValueError as exc:
            raise LabError("wallet transactions did not return JSON") from exc
        tx_list = (
            transactions_payload.get("transactions")
            if isinstance(transactions_payload, dict)
            else None
        )
        if not isinstance(tx_list, list):
            raise LabError("wallet transactions payload has no transaction list")
        withdrawal_done = 0
        payment_for_order = 0
        transactions_summary: list[dict[str, object]] = []
        refresh_transactions: list[dict[str, object]] = []
        for tx in tx_list:
            if not isinstance(tx, dict):
                continue
            state = tx.get("txState")
            major = state.get("major") if isinstance(state, dict) else None
            minor = state.get("minor") if isinstance(state, dict) else None
            tx_type = str(tx.get("type") or "")
            summary_entry = {
                "type": tx_type,
                "major": major,
                "minor": minor,
            }
            transactions_summary.append(summary_entry)
            if tx_type == "refresh":
                refresh_transactions.append(summary_entry)
            if tx_type == "withdrawal" and major == "done":
                withdrawal_done += 1
            info = tx.get("info")
            if (
                tx_type == "payment"
                and major == "done"
                and isinstance(info, dict)
                and info.get("orderId") == order_id
            ):
                payment_for_order += 1
        if withdrawal_done != 1 or payment_for_order != 1:
            raise LabError(
                "wallet transaction list does not show exactly one withdrawal and one "
                f"completed payment for the order (withdrawals={withdrawal_done}, "
                f"payments={payment_for_order})"
            )

        # With the exchange denied, any change refresh may remain pending.
        # Capture the balance/pending state without treating a blocked refresh
        # as a failed checkout (checkout is proven independently below).
        wallet_after: dict[str, object] = {}
        refresh_polls = 0
        poll_deadline = time.monotonic() + 6.0
        while True:
            refresh_polls += 1
            wallet_after = self._wallet_balance()
            pending_zero = (
                wallet_after.get("pending_incoming") == f"{TEST_CURRENCY}:0"
                and wallet_after.get("pending_outgoing") == f"{TEST_CURRENCY}:0"
            )
            if pending_zero and wallet_after.get("available") == f"{TEST_CURRENCY}:2":
                break
            if time.monotonic() >= poll_deadline:
                break
            time.sleep(0.5)
        wallet_after["refresh_polls"] = refresh_polls
        pending_refresh_present = bool(refresh_transactions) or (
            wallet_after.get("pending_incoming") != f"{TEST_CURRENCY}:0"
            or wallet_after.get("pending_outgoing") != f"{TEST_CURRENCY}:0"
        )
        self._stop_wallet_serve()
        db_evidence = self._wallet_db_purchase_evidence(
            order_id, contract_hash, merchant_contract
        )
        if not all(bool(value) for value in db_evidence.values()):
            raise LabError(f"wallet purchase evidence failed: {db_evidence!r}")
        if not db_evidence["stored_merchant_base_url_matches"]:
            raise LabError("wallet stored merchant_base_url does not match the merchant instance")
        if not db_evidence["download_hash_matches_transaction"]:
            raise LabError("wallet stored contract hash does not match transaction info")
        if not db_evidence["contract_terms_row_matches_merchant"]:
            raise LabError("wallet stored raw contract terms do not match merchant contract terms")
        if not db_evidence["merchant_pay_attestation_stored"]:
            raise LabError("wallet did not store the merchant payment attestation")
        if not db_evidence["purchase_status_done"]:
            raise LabError("wallet purchase status is not Done")
        if not 0 <= REFUND_DELAY_US <= 1_000_000_000:
            raise LabError("invalid refund delay configuration")

        deadline_ts = 0
        wire_deadline = merchant_contract.get("wire_transfer_deadline")
        if isinstance(wire_deadline, dict) and isinstance(wire_deadline.get("t_s"), int):
            deadline_ts = int(wire_deadline["t_s"])
        to_sleep = max(60, 3600 + deadline_ts - int(time.time()))
        timetravel_us = to_sleep * 1_000_000
        settlement_rcs: dict[str, int] = {}
        settlement_rcs["aggregator_exit_code"] = self._run_settlement_step(
            "aggregator",
            [
                "taler-exchange-aggregator", "-y", "-c", str(self.exchange_conf),
                "-T", str(timetravel_us), "-t", "-L", "INFO",
            ],
        )
        settlement_rcs["transfer_exit_code"] = self._run_settlement_step(
            "transfer",
            ["taler-exchange-transfer", "-c", str(self.exchange_conf), "-t", "-L", "INFO"],
        )
        settlement_rcs["wirewatch_exit_code"] = self._run_settlement_step(
            "wirewatch",
            ["taler-merchant-wirewatch", "-c", str(self.merchant_conf), "-t", "-L", "INFO"],
        )
        settlement_rcs["depositcheck_exit_code"] = self._run_settlement_step(
            "depositcheck",
            [
                "taler-merchant-depositcheck", "-c", str(self.merchant_conf),
                "-t", "-e", EXCHANGE_URL, "-T", str(timetravel_us), "-L", "INFO",
            ],
        )
        settlement_rcs["reconciliation_exit_code"] = self._run_settlement_step(
            "reconciliation",
            [
                "taler-merchant-reconciliation", "-c", str(self.merchant_conf),
                "-T", str(timetravel_us), "-t", "-L", "INFO",
            ],
        )

        wired = False
        final_detail: Any = None
        deadline = time.monotonic() + 20.0
        while time.monotonic() < deadline:
            _, final_detail = self._private_order_detail(order_id, query="?transfer=YES")
            if isinstance(final_detail, dict) and final_detail.get("wired") is True:
                wired = True
                break
            time.sleep(0.5)
        if not wired or not isinstance(final_detail, dict):
            raise LabError("merchant private order is not wired after settlement")
        if str(final_detail.get("order_status") or "") != "paid":
            raise LabError("merchant private order lost paid status after settlement")
        deposit_total = self._amount_str(final_detail.get("deposit_total"))
        if deposit_total != ORDER_AMOUNT:
            raise LabError(
                f"merchant private order deposit_total is {deposit_total!r} "
                f"after settlement, expected {ORDER_AMOUNT}"
            )

        transfer_count, transfers = self._merchant_wire_transfers()
        if transfer_count != 1 or len(transfers) != 1:
            raise LabError(
                f"merchant private transfers count is {transfer_count}, expected 1; "
                f"settlement logs: wirewatch={self.settlement_logs.get('wirewatch', '')[-1500:]!r} "
                f"depositcheck={self.settlement_logs.get('depositcheck', '')[-1000:]!r}"
            )
        transfer_amount = self._amount_str(transfers[0].get("credit_amount"))
        if transfer_amount != ORDER_AMOUNT:
            raise LabError(
                f"merchant wire transfer credit_amount is {transfer_amount!r}, expected {ORDER_AMOUNT}"
            )
        bank_credit = self._bank_credit_history()
        if (
            bank_credit["exchange_credit_count"] != 1
            or bank_credit["exchange_credit_amounts"] != [ORDER_AMOUNT]
            or not bank_credit["subject_matches_exchange"]
        ):
            raise LabError(
                "merchant bank credit history does not prove exactly one expected "
                f"exchange payment: {bank_credit!r}"
            )
        if not bank_credit["credit_account_matches_merchant"]:
            raise LabError(
                "merchant bank credit history credit_account does not match the "
                "registered merchant account"
            )

        balance_ok = (
            wallet_before.get("available") == f"{TEST_CURRENCY}:3"
            and wallet_after.get("available") == f"{TEST_CURRENCY}:2"
            and wallet_before.get("pending_incoming") == f"{TEST_CURRENCY}:0"
            and wallet_before.get("pending_outgoing") == f"{TEST_CURRENCY}:0"
            and wallet_after.get("pending_incoming") == f"{TEST_CURRENCY}:0"
            and wallet_after.get("pending_outgoing") == f"{TEST_CURRENCY}:0"
        )
        flags = {
            "test_currency_only": (
                str(wallet_before.get("scope_currency")) == TEST_CURRENCY
                and deposit_total.startswith(f"{TEST_CURRENCY}:")
            ),
            "order_100mb_entitlement": (
                product_evidence["quantity"] == PRODUCT_QUANTITY
                and product_evidence["unit"] == PRODUCT_UNIT
                and product_evidence["entitlement_bytes"] == PRODUCT_BYTES
            ),
            "wallet_payment_completed": (
                wallet_tx["txState"].get("major") == "done"
                and tx_order_match
                and payment_for_order == 1
            ),
            "wallet_confirmation_verified": (
                bool(db_evidence["purchase_status_done"])
                and bool(db_evidence["merchant_pay_attestation_stored"])
                and bool(db_evidence["timestamp_successful_pay_present"])
                and bool(db_evidence["download_hash_matches_transaction"])
                and bool(db_evidence["contract_terms_row_matches_merchant"])
                and tx_contract_match
            ),
            "merchant_authenticated_paid_status": (
                paid_state == "paid"
                and unauth_paid_status in (401, 403)
                and bool(last_payment)
            ),
            "merchant_deposit_confirmed": (
                deposit_total == ORDER_AMOUNT
                and settlement_rcs["depositcheck_exit_code"] == 0
                and bank_credit["exchange_credit_count"] == 1
                and bank_credit["exchange_credit_amounts"] == [ORDER_AMOUNT]
                and bool(bank_credit["credit_account_matches_merchant"])
            ),
            "merchant_settlement_wired": (
                wired
                and transfer_count == 1
                and transfer_amount == ORDER_AMOUNT
                and bool(final_detail.get("wired"))
            ),
            "wallet_balance_and_pending_refreshed": balance_ok,
            "restricted_checkout_while_exchange_denied": bool(
                restricted_context
                and wallet_tx["txState"].get("major") == "done"
                and tx_order_match
                and payment_for_order == 1
                and bool(db_evidence["purchase_status_done"])
                and bool(db_evidence["merchant_pay_attestation_stored"])
                and paid_state == "paid"
                and deposit_total == ORDER_AMOUNT
                and wired
                and transfer_count == 1
            ),
        }
        required_flags = {
            key: flags.get(key) for key in runner.REAL_REQUIRED_PURCHASE_FLAGS
        }
        if not all(required_flags.values()):
            raise LabError(
                f"T02 purchase proof flags did not all pass: {required_flags!r}; "
                f"all_flags={flags!r}; balance={wallet_after!r}"
            )

        return {
            "currency": TEST_CURRENCY,
            "order_amount": ORDER_AMOUNT,
            "entitlement_bytes": PRODUCT_BYTES,
            "product": product_evidence,
            "restricted": True,
            "restriction_context": {
                "buyer_identity_nonprivileged": bool(
                    restriction_flags.get("buyer_identity_nonprivileged")
                ),
                "wallet_process_runs_as_buyer_uid": bool(
                    restriction_flags.get("wallet_process_runs_as_buyer_uid")
                ),
                "buyer_exchange_ipv4_denied": bool(
                    restriction_flags.get("buyer_exchange_ipv4_denied")
                ),
                "buyer_exchange_ipv6_denied": bool(
                    restriction_flags.get("buyer_exchange_ipv6_denied")
                ),
                "buyer_merchant_tls_allowed": bool(
                    restriction_flags.get("buyer_merchant_tls_allowed")
                ),
                "buyer_local_resolution_only": bool(
                    restriction_flags.get("buyer_local_resolution_only")
                ),
                "firewall_counters_show_buyer_drops": bool(
                    restriction_flags.get("firewall_counters_show_buyer_drops")
                ),
                "exchange_denied_before_and_through_checkout": bool(restricted_context),
            },
            "refresh_observation": {
                "wallet_transaction_types": transactions_summary,
                "refresh_transactions": refresh_transactions,
                "refresh_transaction_count": len(refresh_transactions),
                "refresh_attempted": bool(refresh_transactions),
                "refresh_or_change_pending": pending_refresh_present,
                "exchange_denied_during_checkout": bool(
                    restriction_flags.get("buyer_exchange_ipv4_denied")
                    and restriction_flags.get("buyer_exchange_ipv6_denied")
                ),
                "exchange_unreachable_if_refresh_attempted": bool(
                    restriction_flags.get("buyer_exchange_ipv4_denied")
                    and restriction_flags.get("buyer_exchange_ipv6_denied")
                ),
                "checkout_proven_independently_of_refresh": bool(
                    flags["wallet_payment_completed"]
                    and flags["wallet_confirmation_verified"]
                    and flags["merchant_authenticated_paid_status"]
                ),
                "denied_refresh_not_conflated_with_checkout_failure": bool(
                    flags["wallet_payment_completed"]
                    and flags["wallet_confirmation_verified"]
                    and flags["merchant_authenticated_paid_status"]
                    and flags["merchant_deposit_confirmed"]
                ),
                "balance_after_checkout": wallet_after,
            },
            "order_create_http_status": order_status,
            "initial_order_status": initial_state,
            "order_detail_unauthorized_status": unauth_initial_status,
            "order_detail_paid_unauthorized_status": unauth_paid_status,
            "merchant_paid_order": {
                "order_status": paid_state,
                "deposit_total": deposit_total,
                "deposit_total_before_settlement": deposit_total_before_settlement,
                "last_payment_present": True,
                "refunded": paid_detail.get("refunded"),
                "wired": bool(final_detail.get("wired")),
                "contract_terms_amount": self._amount_str(
                    merchant_contract.get("amount")
                ),
                "contract_terms_product_count": len(merchant_contract.get("products") or []),
                "contract_terms_products_match": True,
            },
            "wallet_payment": {
                "tx_type": wallet_tx.get("type"),
                "tx_state_major": wallet_tx["txState"].get("major"),
                "amount_raw": self._amount_str(wallet_tx.get("amountRaw")),
                "merchant_base_url_matches": tx_merchant_match,
                "order_id_match": str(tx_info.get("orderId") or "") == order_id,
                "summary_match": str(tx_info.get("summary") or "") == ORDER_SUMMARY,
                "contract_terms_match": tx_contract_match,
                "contract_hash_present": bool(contract_hash.strip()),
                "merchant_pay_attestation_stored": bool(
                    db_evidence["merchant_pay_attestation_stored"]
                ),
                "purchase_status_done": bool(db_evidence["purchase_status_done"]),
                "timestamp_successful_pay_present": bool(
                    db_evidence["timestamp_successful_pay_present"]
                ),
                "download_hash_matches_transaction": bool(
                    db_evidence["download_hash_matches_transaction"]
                ),
                "contract_terms_row_matches_merchant": bool(
                    db_evidence["contract_terms_row_matches_merchant"]
                ),
                "completed_payment_tx_count": payment_for_order,
                "completed_withdrawal_tx_count": withdrawal_done,
            },
            "balance": {
                "before": wallet_before,
                "after": wallet_after,
                "refresh_polls": refresh_polls,
                "pending_settled": bool(balance_ok),
            },
            "settlement": {
                "timetravel_seconds": to_sleep,
                **settlement_rcs,
                "merchant_wire_transfers_count": transfer_count,
                "merchant_wire_transfers_amount": transfer_amount,
                "bank_credit_incoming_count": bank_credit["incoming_count"],
                "bank_credit_exchange_count": bank_credit["exchange_credit_count"],
                "bank_credit_exchange_amount": bank_credit["exchange_credit_amounts"][0],
                "bank_credit_other_incoming_count": bank_credit["other_credit_count"],
                "bank_credit_credit_account_matches_merchant": bool(
                    bank_credit["credit_account_matches_merchant"]
                ),
                "bank_credit_subject_matches_exchange": bool(
                    bank_credit["subject_matches_exchange"]
                ),
            },
            "flags": flags,
        }

    # ------------------------------------------------------------- tls proofs
    def _ssl_probe(
        self,
        *,
        host: str,
        cafile: Path | None,
        server_hostname: str,
        expect_success: bool,
    ) -> dict[str, object]:
        ctx = (
            ssl.create_default_context()
            if cafile is None
            else ssl.create_default_context(cafile=str(cafile))
        )
        try:
            with socket.create_connection((host, TLS_PORT), timeout=5.0) as raw:
                with ctx.wrap_socket(raw, server_hostname=server_hostname) as tls_sock:
                    der = tls_sock.getpeercert(binary_form=True)
                    cert = tls_sock.getpeercert()
                    result: dict[str, object] = {
                        "ok": True,
                        "leaf_sha256": hashlib.sha256(der or b"").hexdigest(),
                        "tls_version": tls_sock.version(),
                        "cipher": tls_sock.cipher()[0] if tls_sock.cipher() else None,
                        "subject_alt_name": [
                            value
                            for kind, value in (cert.get("subjectAltName") or [])
                            if kind == "DNS"
                        ],
                    }
        except ssl.SSLCertVerificationError as exc:
            result = {
                "ok": False,
                "verify_code": exc.verify_code,
                "verify_message": _sanitize(exc.verify_message),
            }
        except (ssl.SSLError, OSError) as exc:
            result = {"ok": False, "error": _sanitize(str(exc))}
        if expect_success and not result.get("ok"):
            raise LabError(f"TLS verification failed for {host}: {result!r}")
        return result

    def verify_tls(self) -> dict[str, object]:
        per_host: dict[str, dict[str, object]] = {}
        leaves: dict[str, str] = {}
        for host in (BANK_HOST, EXCHANGE_HOST, MERCHANT_HOST):
            expected_leaf = self._cert_sha256_from_pem(
                self.root / "tls" / f"{host}.crt"
            )
            with_ca = self._ssl_probe(
                host=host,
                cafile=self.ca_file,
                server_hostname=host,
                expect_success=True,
            )
            default_trust = self._ssl_probe(
                host=host,
                cafile=None,
                server_hostname=host,
                expect_success=True,
            )
            san = with_ca.get("subject_alt_name") or []
            san_match = host in san if isinstance(san, list) else False
            leaf_match = with_ca.get("leaf_sha256") == expected_leaf
            if not san_match or not leaf_match:
                raise LabError(f"TLS certificate/SNI evidence mismatch for {host}")
            leaves[host] = str(with_ca["leaf_sha256"])
            per_host[host] = {
                "hostname": host,
                "sni": host,
                "leaf_sha256": with_ca["leaf_sha256"],
                "expected_leaf_sha256": expected_leaf,
                "leaf_matches_sni_certificate": leaf_match,
                "san_matches": san_match,
                "san": san,
                "tls_version": with_ca["tls_version"],
                "cipher": with_ca["cipher"],
                "chain_and_hostname_verified_with_lab_ca": bool(with_ca["ok"]),
                "default_system_trust_verified": bool(default_trust["ok"]),
            }
        distinct = len(set(leaves.values())) == len(leaves)
        untrusted = self._ssl_probe(
            host=BANK_HOST,
            cafile=self.untrusted_ca,
            server_hostname=BANK_HOST,
            expect_success=False,
        )
        wrong_host = self._ssl_probe(
            host=BANK_IP,
            cafile=self.ca_file,
            server_hostname="wrong-host.taler.test",
            expect_success=False,
        )
        curl_args = ["curl", "-fsS", "--max-time", "10", f"{BANK_URL}config"]
        if any(flag in curl_args for flag in ("-k", "--insecure")):
            raise LabError("internal error: insecure curl flag present")
        curl_result = self._run(curl_args, timeout=20, check=False)
        if curl_result.returncode != 0:
            raise LabError(
                "curl default-trust HTTPS request failed: "
                + _sanitize((curl_result.stderr or curl_result.stdout or "").strip())[:500]
            )
        flags = {
            "chain_verified": all(
                bool(value["chain_and_hostname_verified_with_lab_ca"])
                for value in per_host.values()
            ),
            "hostname_verified": all(bool(value["san_matches"]) for value in per_host.values()),
            "sni_verified": distinct and all(
                bool(value["leaf_matches_sni_certificate"]) for value in per_host.values()
            ),
            "untrusted_rejected": untrusted.get("ok") is False,
            "wrong_hostname_rejected": wrong_host.get("ok") is False,
            "verified_without_insecure_flags": (
                curl_result.returncode == 0
                and all(bool(value["default_system_trust_verified"]) for value in per_host.values())
                and not any(flag in curl_args for flag in ("-k", "--insecure"))
            ),
        }
        if not all(flags.values()):
            raise LabError(f"TLS proof flags did not all pass: {flags!r}")
        return {
            "ok": True,
            "flags": flags,
            "ca_installed_in_container_trust_store": CA_TRUST_PATH.exists(),
            "ca_sha256": self._cert_sha256_from_pem(self.ca_file),
            "hosts": per_host,
            "distinct_sni_leaf_certificates": distinct,
            "untrusted_ca_negative": untrusted,
            "wrong_hostname_negative": wrong_host,
            "positive_curl_default_trust_without_insecure_flags": True,
        }

    # ------------------------------------------------------------- isolation
    @staticmethod
    def _listening_sockets() -> list[dict[str, object]]:
        result = subprocess.run(
            ["ss", "-H", "-ltn"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if result.returncode != 0:
            raise LabError(f"ss failed: {_sanitize(result.stderr)[:300]}")
        sockets: list[dict[str, object]] = []
        for line in result.stdout.splitlines():
            fields = line.split()
            if len(fields) < 5:
                continue
            local = fields[3]
            if local.startswith("["):
                end = local.rfind("]")
                host = local[1:end]
                port_text = local[end + 2 :]
            else:
                host, _, port_text = local.rpartition(":")
            try:
                port = int(port_text)
                addr = ipaddress.ip_address(host.split("%", 1)[0])
            except ValueError:
                continue
            sockets.append(
                {
                    "local": local,
                    "host": host,
                    "port": port,
                    "loopback": addr.is_loopback,
                }
            )
        return sockets

    def _assert_loopback_services(self) -> list[dict[str, object]]:
        sockets = self._listening_sockets()
        non_loopback = [item for item in sockets if not item["loopback"]]
        if non_loopback:
            raise LabError(f"non-loopback listening sockets found: {non_loopback!r}")
        ports = {int(item["port"]) for item in sockets}
        missing = [port for port in SERVICE_PORTS if port not in ports]
        if missing:
            raise LabError(f"expected loopback service ports missing: {missing!r}; sockets={sockets!r}")
        return sockets

    def _service_endpoints_healthy(self) -> bool:
        checks = (
            f"{BANK_URL}config",
            f"{EXCHANGE_URL}config",
            f"{MERCHANT_URL}config",
        )
        for url in checks:
            try:
                _, data = self._http("GET", url, timeout=5.0)
            except LabError:
                return False
            if data is None:
                return False
        return True

    def run_isolation_probe(self) -> dict[str, object]:
        sockets_before = self._assert_loopback_services()
        healthy_before = self._service_endpoints_healthy()
        if not healthy_before:
            raise LabError("services were not healthy immediately before isolation probe")
        specs = [
            f"{item['category']}|{item['host']}|{item['port']}"
            for item in self.probe_targets
        ]
        probe = self._run(
            [sys.executable, "-c", runner.ISOLATION_PROBE_SCRIPT, *specs],
            timeout=60,
            check=False,
        )
        try:
            payload = json.loads(probe.stdout)
        except ValueError as exc:
            raise LabError(
                f"isolation probe did not return JSON: {_sanitize(probe.stdout)[:500]}"
            ) from exc
        if probe.returncode != 0:
            raise LabError(
                f"isolation probe failed rc={probe.returncode}: {payload!r}"
            )
        if not isinstance(payload, dict):
            raise LabError("isolation probe payload is not an object")
        sockets_after = self._assert_loopback_services()
        healthy_after = self._service_endpoints_healthy()
        if not healthy_after:
            raise LabError("services did not respond after isolation probe")
        attempts = payload.get("attempts")
        if not isinstance(attempts, list) or len(attempts) != len(self.probe_targets):
            raise LabError("isolation probe did not record every requested target")
        if any(
            not isinstance(item, dict) or item.get("status") != "blocked"
            for item in attempts
        ):
            raise LabError(f"isolation probe target was reachable: {attempts!r}")
        flags = {
            "active_probes_blocked": bool(payload.get("all_targets_blocked")),
            "loopback_only": bool(payload.get("interfaces_loopback_only")),
            "no_default_route": bool(payload.get("no_default_route")),
            "no_docker_socket": bool(payload.get("no_docker_socket")),
            "host_and_external_unreachable": all(
                item.get("status") == "blocked" for item in attempts
            )
            and any(str(item.get("category")) in {"host", "management"} for item in attempts)
            and any(str(item.get("category")) == "external" for item in attempts),
            "probes_while_services_running": bool(healthy_before and healthy_after),
            "loopback_positive": bool(payload.get("loopback_positive")),
            "services_responded_after_probe": bool(healthy_after),
        }
        if not all(flags.values()):
            raise LabError(f"isolation proof flags did not all pass: {flags!r}")
        return {
            "ok": True,
            "flags": flags,
            "interfaces": payload.get("interfaces"),
            "no_default_route": payload.get("no_default_route"),
            "no_docker_socket": payload.get("no_docker_socket"),
            "loopback_positive": payload.get("loopback_positive"),
            "all_targets_blocked": payload.get("all_targets_blocked"),
            "attempts": attempts,
            "listening_sockets_before": sockets_before,
            "listening_sockets_after": sockets_after,
            "services_healthy_before_probe": healthy_before,
            "services_healthy_after_probe": healthy_after,
        }

    # ------------------------------------------------------------- versions
    def collect_versions(self) -> tuple[dict[str, str], dict[str, str]]:
        query = self._run(
            [
                "dpkg-query", "-W", "-f=${Package}=${Version}\n", *PACKAGE_LIST,
            ],
            timeout=20,
            check=False,
        )
        packages: dict[str, str] = {}
        for line in query.stdout.splitlines():
            name, sep, version = line.strip().partition("=")
            if sep and name:
                packages[name] = version
        binaries: dict[str, str] = {}
        for key, args in (
            ("taler-exchange-httpd", ["taler-exchange-httpd", "--version"]),
            ("taler-merchant-httpd", ["taler-merchant-httpd", "--version"]),
            ("libeufin-bank", ["libeufin-bank", "--version"]),
            ("taler-wallet-cli", ["taler-wallet-cli", "--version"]),
            ("taler-harness", ["taler-harness", "--version"]),
            ("taler-exchange-offline", ["taler-exchange-offline", "--version"]),
            ("nft", ["nft", "--version"]),
        ):
            result = self._run(args, timeout=20, check=False)
            output = ((result.stdout or "") + "\n" + (result.stderr or "")).strip()
            binaries[key] = output.splitlines()[0].strip() if output else ""
        return packages, binaries

    # -------------------------------------------------------------- teardown
    def _terminate_spawned(self) -> list[str]:
        remaining: list[str] = []
        for name, proc, _ in self.procs:
            if proc.poll() is not None:
                continue
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(proc.pid, signal.SIGTERM)
        deadline = time.monotonic() + 4.0
        for _, proc, _ in self.procs:
            remaining_wait = max(0.0, deadline - time.monotonic())
            with contextlib.suppress(subprocess.TimeoutExpired):
                proc.wait(timeout=remaining_wait)
        for name, proc, _ in self.procs:
            if proc.poll() is None:
                with contextlib.suppress(ProcessLookupError, PermissionError):
                    os.killpg(proc.pid, signal.SIGKILL)
                with contextlib.suppress(subprocess.TimeoutExpired):
                    proc.wait(timeout=3.0)
            if proc.poll() is None:
                remaining.append(f"{name}:{proc.pid}")
        return remaining

    def cleanup(self) -> dict[str, object]:
        if self.cleaned_up:
            return dict(self.cleanup_flags)
        with contextlib.suppress(Exception):
            self._stop_dns_servers()
        remaining_processes = self._terminate_spawned()
        for handle in self._log_handles:
            with contextlib.suppress(Exception):
                handle.close()
        self._log_handles.clear()

        firewall_table_present_before_cleanup = (
            self._nft_run(
                ["list", "table", "inet", NFT_TABLE], check=False
            ).returncode
            == 0
        )
        if firewall_table_present_before_cleanup:
            self._nft_run(["delete", "table", "inet", NFT_TABLE], check=False)
        firewall_table_removed = (
            self._nft_run(
                ["list", "table", "inet", NFT_TABLE], check=False
            ).returncode
            != 0
        )

        self._run(["pg_ctlcluster", "17", "main", "stop"], timeout=45, check=False)
        postgres_status = self._run(
            ["pg_ctlcluster", "17", "main", "status"], timeout=20, check=False
        )
        postgres_stopped = postgres_status.returncode != 0

        ca_existed_before_cleanup = CA_TRUST_PATH.exists()
        if CA_TRUST_PATH.exists():
            CA_TRUST_PATH.unlink()
        ca_removed = not CA_TRUST_PATH.exists()
        refresh = self._run(
            ["update-ca-certificates", "--fresh"], timeout=90, check=False
        )
        ca_refresh_rc = refresh.returncode
        ca_trust_refreshed = ca_refresh_rc == 0 and not CA_TRUST_PATH.exists()

        closed_ports: dict[str, bool] = {}
        for port in SERVICE_PORTS:
            blocked = False
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                    blocked = False
            except OSError:
                blocked = True
            closed_ports[str(port)] = blocked
        ports_closed = all(closed_ports.values())
        try:
            sockets_after = self._listening_sockets()
        except LabError:
            sockets_after = []
        if sockets_after:
            ports_closed = False

        temp_removed = False
        if self.root.exists():
            shutil.rmtree(self.root, ignore_errors=True)
        temp_removed = not self.root.exists()
        services_stopped = not remaining_processes
        flags = {
            "services_stopped": services_stopped,
            "ports_closed": ports_closed,
            "postgres_stopped": postgres_stopped,
            "temp_removed": temp_removed,
            "firewall_table_removed": firewall_table_removed,
        }
        self.cleanup_flags = {
            "ok": all(flags.values()),
            "flags": flags,
            "firewall_table_present_before_cleanup": firewall_table_present_before_cleanup,
            "firewall_table_removed": firewall_table_removed,
            "remaining_processes": remaining_processes,
            "postgres_status_rc": postgres_status.returncode,
            "service_ports_closed": closed_ports,
            "listening_sockets_after": sockets_after,
            "ca_existed_before_cleanup": ca_existed_before_cleanup,
            "ca_removed": ca_removed,
            "ca_trust_refreshed": ca_trust_refreshed,
            "ca_refresh_rc": ca_refresh_rc,
        }
        self.cleaned_up = True
        return self.cleanup_flags

    # ------------------------------------------------- T12-T15 DNS/TLS lab
    def _configure_dns_names(self) -> None:
        """Use container-local DNS only: no test hostnames in /etc/hosts."""
        hosts_text = (
            "127.0.0.1 localhost\n"
            "::1 localhost ip6-localhost ip6-loopback\n"
        )
        Path("/etc/hosts").write_text(hosts_text)
        resolv_text = (
            "# T12 container-local DNS experiment: names come from the\n"
            "# disposable container loopback resolver; no upstream/public DNS.\n"
            f"nameserver {DNS_RESOLVER_IP}\n"
            "options timeout:1 attempts:1\n"
        )
        try:
            Path("/etc/resolv.conf").write_text(resolv_text)
        except OSError as exc:
            raise LabError(f"could not configure container-local DNS resolver: {exc}") from exc

    @staticmethod
    def _read_resolv_conf() -> dict[str, object]:
        nameservers: list[str] = []
        options: list[str] = []
        for line in Path("/etc/resolv.conf").read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            parts = stripped.split()
            if not parts:
                continue
            if parts[0] == "nameserver" and len(parts) >= 2:
                nameservers.append(parts[1])
            elif parts[0] == "options":
                options.extend(parts[1:])
        timeout = None
        attempts = None
        for option in options:
            key, sep, value = option.partition(":")
            if not sep:
                continue
            if key == "timeout" and value.isdigit():
                timeout = int(value)
            elif key == "attempts" and value.isdigit():
                attempts = int(value)
        return {
            "nameservers": nameservers,
            "options": options,
            "timeout_seconds": timeout,
            "attempts": attempts,
        }

    @staticmethod
    def _dns_script_path() -> Path:
        return Path(__file__).resolve().with_name("dns_server.py")

    @staticmethod
    def _wait_tcp_port(host: str, port: int, *, timeout: float = 10.0) -> None:
        deadline = time.monotonic() + timeout
        last_error: OSError | None = None
        while time.monotonic() < deadline:
            try:
                with socket.create_connection((host, port), timeout=0.5):
                    return
            except OSError as exc:
                last_error = exc
                time.sleep(0.1)
        raise LabError(f"loopback TCP port {host}:{port} did not open: {last_error}")

    def _stop_dns_servers(self, label: str | None = None) -> None:
        labels = [label] if label is not None else sorted(self.dns_processes)
        for key in labels:
            for proc in self.dns_processes.pop(key, []):
                if proc.poll() is not None:
                    continue
                with contextlib.suppress(ProcessLookupError, PermissionError):
                    os.killpg(proc.pid, signal.SIGTERM)
                with contextlib.suppress(subprocess.TimeoutExpired):
                    proc.wait(timeout=4.0)
                if proc.poll() is None:
                    with contextlib.suppress(ProcessLookupError, PermissionError):
                        os.killpg(proc.pid, signal.SIGKILL)
                    with contextlib.suppress(subprocess.TimeoutExpired):
                        proc.wait(timeout=3.0)

    def _start_dns_process(
        self,
        label: str,
        *,
        role: str,
        mode: str,
        bind: str,
        records: dict[str, str],
        upstream_host: str | None = None,
        log_path: Path,
    ) -> subprocess.Popen[str]:
        config: dict[str, object] = {
            "mode": mode,
            "role": role,
            "bind": bind,
            "port": DNS_PORT,
            "ttl": DNS_TTL_SECONDS,
            "records": records,
            "log_path": str(log_path),
        }
        if upstream_host is not None:
            config["upstream_host"] = upstream_host
            config["upstream_port"] = DNS_PORT
        proc = self._spawn(
            f"dns-{role}-{label}",
            [
                sys.executable,
                str(self._dns_script_path()),
                json.dumps(config, sort_keys=True),
            ],
        )
        try:
            self._wait_tcp_port(bind, DNS_PORT, timeout=10.0)
        except LabError as exc:
            if proc.poll() is not None:
                raise LabError(
                    f"DNS {role} process for {label} exited rc={proc.poll()}: "
                    + _sanitize(self._tail(str(self.root / f'dns-{role}-{label}.log')))
                ) from exc
            raise
        if proc.poll() is not None:
            raise LabError(
                f"DNS {role} process for {label} exited early rc={proc.poll()}: "
                + _sanitize(self._tail(str(self.root / f'dns-{role}-{label}.log')))
            )
        self.dns_processes.setdefault(label, []).append(proc)
        return proc

    def _start_lab_dns(
        self,
        label: str,
        *,
        resolver_mode: str,
    ) -> dict[str, str]:
        dns_dir = self.root / "dns"
        dns_dir.mkdir(parents=True, exist_ok=True)
        dns_dir.chmod(0o700)
        self._stop_dns_servers(label)
        records = dict(HOST_IPS)
        logs: dict[str, Path | None] = {"resolver": None, "upstream": None}
        if resolver_mode == "forward":
            upstream_log = dns_dir / f"{label}-upstream.jsonl"
            resolver_log = dns_dir / f"{label}-resolver.jsonl"
            self._start_dns_process(
                label,
                role="upstream",
                mode="upstream",
                bind=DNS_UPSTREAM_IP,
                records=records,
                log_path=upstream_log,
            )
            logs["upstream"] = upstream_log
            self._start_dns_process(
                label,
                role="resolver",
                mode="forward",
                bind=DNS_RESOLVER_IP,
                records=records,
                upstream_host=DNS_UPSTREAM_IP,
                log_path=resolver_log,
            )
            logs["resolver"] = resolver_log
        else:
            resolver_log = dns_dir / f"{label}-resolver.jsonl"
            self._start_dns_process(
                label,
                role="resolver",
                mode=resolver_mode,
                bind=DNS_RESOLVER_IP,
                records=records,
                log_path=resolver_log,
            )
            logs["resolver"] = resolver_log
        self.dns_logs[label] = logs
        return {
            "resolver_log": str(logs["resolver"]) if logs["resolver"] else "",
            "upstream_log": str(logs["upstream"]) if logs["upstream"] else "",
        }

    @staticmethod
    def _dns_log_summary(path: Path | None) -> dict[str, object]:
        empty: dict[str, object] = {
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
        if path is None or not path.exists():
            return empty
        by_transport: dict[str, int] = {}
        by_qname: dict[str, int] = {}
        by_qtype: dict[str, int] = {}
        by_rcode: dict[str, int] = {}
        cache_hits = 0
        cache_misses = 0
        upstream_forwarded = 0
        malformed = 0
        records = 0
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return empty

        def bump(bucket: dict[str, int], key: object) -> None:
            text = str(key)
            bucket[text] = bucket.get(text, 0) + 1

        for line in lines:
            if not line.strip():
                continue
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if not isinstance(entry, dict):
                continue
            records += 1
            if entry.get("malformed_query"):
                malformed += 1
                continue
            bump(by_transport, entry.get("transport"))
            bump(by_qname, entry.get("qname"))
            bump(by_qtype, entry.get("qtype"))
            bump(by_rcode, entry.get("rcode_name"))
            if entry.get("cache_hit") is True:
                cache_hits += 1
            if entry.get("cache_miss") is True:
                cache_misses += 1
            if entry.get("upstream_forwarded") is True:
                upstream_forwarded += 1
        return {
            "capture_present": True,
            "capture_kind": "container_local_dns_server_query_log",
            "records": records,
            "malformed_queries": malformed,
            "by_transport": dict(sorted(by_transport.items())),
            "by_qname": dict(sorted(by_qname.items())),
            "by_qtype": dict(sorted(by_qtype.items())),
            "by_rcode": dict(sorted(by_rcode.items())),
            "cache_hits": cache_hits,
            "cache_misses": cache_misses,
            "upstream_forwarded": upstream_forwarded,
            "zero_inferred_from_missing_capture": False,
        }

    def _dns_snapshot(self, label: str) -> dict[str, object]:
        logs = self.dns_logs.get(label) or {}
        resolver_path = logs.get("resolver") if isinstance(logs, dict) else None
        upstream_path = logs.get("upstream") if isinstance(logs, dict) else None
        resolver = self._dns_log_summary(resolver_path)
        upstream = self._dns_log_summary(upstream_path)
        return {
            "label": label,
            "capture_source": "container_local_dns_server_query_log",
            "resolver": resolver,
            "upstream": upstream,
            "upstream_process_configured": upstream_path is not None,
            "zero_inferred_from_missing_capture": False,
        }

    @staticmethod
    def _dns_side_delta(before: object, after: object) -> dict[str, object]:
        b = before if isinstance(before, dict) else {}
        a = after if isinstance(after, dict) else {}
        if not (b.get("capture_present") is True and a.get("capture_present") is True):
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

        def dict_delta(key: str) -> dict[str, int]:
            bd = b.get(key) if isinstance(b.get(key), dict) else {}
            ad = a.get(key) if isinstance(a.get(key), dict) else {}
            return {
                str(k): int(ad.get(k) or 0) - int(bd.get(k) or 0)
                for k in sorted(set(bd) | set(ad))
            }

        def int_delta(key: str) -> int:
            return int(a.get(key) or 0) - int(b.get(key) or 0)

        return {
            "capture_present": True,
            "records_delta": int_delta("records"),
            "by_transport_delta": dict_delta("by_transport"),
            "by_qname_delta": dict_delta("by_qname"),
            "by_qtype_delta": dict_delta("by_qtype"),
            "by_rcode_delta": dict_delta("by_rcode"),
            "cache_hits_delta": int_delta("cache_hits"),
            "cache_misses_delta": int_delta("cache_misses"),
            "upstream_forwarded_delta": int_delta("upstream_forwarded"),
            "zero_inferred_from_missing_capture": False,
        }

    def _dns_query_delta(self, label: str, before: object, after: object) -> dict[str, object]:
        b = before if isinstance(before, dict) else {}
        a = after if isinstance(after, dict) else {}
        return {
            "label": label,
            "capture_source": "container_local_dns_server_query_log",
            "resolver": self._dns_side_delta(b.get("resolver"), a.get("resolver")),
            "upstream": self._dns_side_delta(b.get("upstream"), a.get("upstream")),
            "zero_inferred_from_missing_capture": False,
        }

    def _dns_name_evidence(self) -> dict[str, object]:
        return {
            "hosts_mapping": self._read_hosts_mapping(),
            "resolv_conf": self._read_resolv_conf(),
            "hosts_text_inside_container_only": Path("/etc/hosts").read_text(
                encoding="utf-8"
            ),
            "resolv_conf_inside_container_only": Path("/etc/resolv.conf").read_text(
                encoding="utf-8"
            ),
            "host_dns_modified": False,
            "runtime_container_only": True,
        }

    @staticmethod
    def _t12_tls_evidence(probe: dict[str, object]) -> dict[str, object]:
        return {
            "probe_name": probe.get("name"),
            "hostname": probe.get("hostname"),
            "server_hostname": probe.get("server_hostname"),
            "address": probe.get("address"),
            "resolved_addresses": probe.get("resolved_addresses"),
            "connect_by_name": probe.get("connect_by_name"),
            "status": probe.get("status"),
            "tls_verified": probe.get("tls_verified"),
            "tls_verified_without_insecure_flags": probe.get(
                "tls_verified_without_insecure_flags"
            ),
            "leaf_sha256": probe.get("leaf_sha256"),
            "subject_alt_name": probe.get("subject_alt_name"),
            "tls_version": probe.get("tls_version"),
            "cipher": probe.get("cipher"),
            "http_status": probe.get("http_status"),
            "response_json_currency": probe.get("response_json_currency"),
        }

    @staticmethod
    def _t12_base_buyer_probes() -> list[dict[str, object]]:
        probes: list[dict[str, object]] = [
            {
                "name": "merchant_https_ipv4",
                "actor": "buyer",
                "kind": "https",
                "hostname": MERCHANT_HOST,
                "address": MERCHANT_IP,
                "port": TLS_PORT,
                "server_hostname": MERCHANT_HOST,
                "http_path": "/config",
                "expected": "allowed",
            },
            {
                "name": "exchange_https_ipv4",
                "actor": "buyer",
                "kind": "https",
                "hostname": EXCHANGE_HOST,
                "address": EXCHANGE_IP,
                "port": TLS_PORT,
                "server_hostname": EXCHANGE_HOST,
                "http_path": "/config",
                "expected": "denied",
            },
            {
                "name": "exchange_https_ipv6",
                "actor": "buyer",
                "kind": "https",
                "hostname": EXCHANGE_HOST,
                "address": "::1",
                "port": TLS_PORT,
                "server_hostname": EXCHANGE_HOST,
                "http_path": "/config",
                "expected": "denied",
            },
            {
                "name": "bank_https_ipv4",
                "actor": "buyer",
                "kind": "https",
                "hostname": BANK_HOST,
                "address": BANK_IP,
                "port": TLS_PORT,
                "server_hostname": BANK_HOST,
                "http_path": "/config",
                "expected": "denied",
            },
            {
                "name": "bank_https_ipv6",
                "actor": "buyer",
                "kind": "https",
                "hostname": BANK_HOST,
                "address": "::1",
                "port": TLS_PORT,
                "server_hostname": BANK_HOST,
                "http_path": "/config",
                "expected": "denied",
            },
            {
                "name": "alternate_loopback_8443",
                "actor": "buyer",
                "kind": "tcp",
                "address": "127.0.0.1",
                "port": TLS_PORT,
                "expected": "denied",
            },
            {
                "name": "exchange_backend_8081",
                "actor": "buyer",
                "kind": "tcp",
                "address": "127.0.0.1",
                "port": EXCHANGE_PORT,
                "expected": "denied",
            },
            {
                "name": "bank_backend_8080",
                "actor": "buyer",
                "kind": "tcp",
                "address": "127.0.0.1",
                "port": BANK_PORT,
                "expected": "denied",
            },
            {
                "name": "merchant_backend_8083",
                "actor": "buyer",
                "kind": "tcp",
                "address": "127.0.0.1",
                "port": MERCHANT_PORT,
                "expected": "denied",
            },
            {
                "name": "postgres_5432",
                "actor": "buyer",
                "kind": "tcp",
                "address": "127.0.0.1",
                "port": POSTGRES_PORT,
                "expected": "denied",
            },
            {
                "name": "dns_loopback_53",
                "actor": "buyer",
                "kind": "tcp",
                "address": BANK_IP,
                "port": 53,
                "expected": "denied",
            },
            {
                "name": "proxy_env_switch_exchange",
                "actor": "buyer",
                "kind": "proxy",
                "via": "env",
                "proxy_host": EXCHANGE_HOST,
                "proxy_port": TLS_PORT,
                "target_url": f"{EXCHANGE_URL}config",
                "target_hostname": EXCHANGE_HOST,
                "expected": "denied",
            },
            {
                "name": "proxy_via_merchant_exchange",
                "actor": "buyer",
                "kind": "proxy",
                "via": "explicit",
                "deny_class": "no_exchange_reach",
                "proxy_host": MERCHANT_IP,
                "proxy_port": TLS_PORT,
                "target_url": f"{EXCHANGE_URL}config",
                "target_hostname": EXCHANGE_HOST,
                "expected": "denied",
            },
            {
                "name": "merchant_https_by_name",
                "actor": "buyer",
                "kind": "https",
                "hostname": MERCHANT_HOST,
                "address": MERCHANT_IP,
                "port": TLS_PORT,
                "server_hostname": MERCHANT_HOST,
                "http_path": "/config",
                "connect_by_name": True,
                "expected": "allowed",
            },
            {
                "name": "exchange_https_by_name",
                "actor": "buyer",
                "kind": "https",
                "hostname": EXCHANGE_HOST,
                "address": EXCHANGE_IP,
                "port": TLS_PORT,
                "server_hostname": EXCHANGE_HOST,
                "http_path": "/config",
                "connect_by_name": True,
                "require_resolved_address": True,
                "expected": "denied",
            },
            {
                "name": "resolve_bank",
                "actor": "buyer",
                "kind": "resolve",
                "hostname": BANK_HOST,
                "port": TLS_PORT,
                "expected": "resolved",
            },
            {
                "name": "resolve_exchange",
                "actor": "buyer",
                "kind": "resolve",
                "hostname": EXCHANGE_HOST,
                "port": TLS_PORT,
                "expected": "resolved",
            },
            {
                "name": "resolve_merchant",
                "actor": "buyer",
                "kind": "resolve",
                "hostname": MERCHANT_HOST,
                "port": TLS_PORT,
                "expected": "resolved",
            },
        ]
        return probes

    @classmethod
    def _t12_probe_specs(cls, mode: str) -> tuple[list[dict[str, object]], list[str]]:
        base_lookup = [BANK_HOST, EXCHANGE_HOST, MERCHANT_HOST]
        if mode in {"dns", "local_only"}:
            probes = cls._t12_base_buyer_probes()
            probes.append(
                {
                    "name": "dns_resolver_tcp_53",
                    "actor": "buyer",
                    "kind": "tcp",
                    "address": DNS_RESOLVER_IP,
                    "port": DNS_PORT,
                    "expected": "allowed",
                }
            )
            if mode == "local_only":
                probes.extend(
                    [
                        {
                            "name": "resolve_unknown_local",
                            "actor": "buyer",
                            "kind": "resolve",
                            "hostname": UNKNOWN_LOCAL_HOST,
                            "port": TLS_PORT,
                            "max_seconds": T12_RESOLUTION_MAX_SECONDS,
                            "expected": "resolution_failed",
                        },
                        {
                            "name": "resolve_external_name",
                            "actor": "buyer",
                            "kind": "resolve",
                            "hostname": EXTERNAL_FAILURE_HOST,
                            "port": 8443,
                            "max_seconds": T12_RESOLUTION_MAX_SECONDS,
                            "expected": "resolution_failed",
                        },
                        {
                            "name": "unknown_https_by_name",
                            "actor": "buyer",
                            "kind": "https",
                            "hostname": UNKNOWN_LOCAL_HOST,
                            "address": MERCHANT_IP,
                            "port": TLS_PORT,
                            "server_hostname": UNKNOWN_LOCAL_HOST,
                            "http_path": "/config",
                            "connect_by_name": True,
                            "max_seconds": T12_RESOLUTION_MAX_SECONDS,
                            "expected": "resolution_failed",
                        },
                    ]
                )
                return probes, [*base_lookup, UNKNOWN_LOCAL_HOST, EXTERNAL_FAILURE_HOST]
            return probes, base_lookup
        if mode == "hosts":
            probes = cls._t12_base_buyer_probes()
            probes.append(
                {
                    "name": "dns_resolver_tcp_53",
                    "actor": "buyer",
                    "kind": "tcp",
                    "address": DNS_RESOLVER_IP,
                    "port": DNS_PORT,
                    "expected": "denied",
                }
            )
            return probes, base_lookup
        if mode == "failed":
            probes = [
                {
                    "name": "resolve_merchant_failed",
                    "actor": "buyer",
                    "kind": "resolve",
                    "hostname": MERCHANT_HOST,
                    "port": TLS_PORT,
                    "max_seconds": T12_RESOLUTION_MAX_SECONDS,
                    "expected": "resolution_failed",
                },
                {
                    "name": "resolve_exchange_failed",
                    "actor": "buyer",
                    "kind": "resolve",
                    "hostname": EXCHANGE_HOST,
                    "port": TLS_PORT,
                    "max_seconds": T12_RESOLUTION_MAX_SECONDS,
                    "expected": "resolution_failed",
                },
                {
                    "name": "resolve_bank_failed",
                    "actor": "buyer",
                    "kind": "resolve",
                    "hostname": BANK_HOST,
                    "port": TLS_PORT,
                    "max_seconds": T12_RESOLUTION_MAX_SECONDS,
                    "expected": "resolution_failed",
                },
                {
                    "name": "merchant_https_by_name_failed",
                    "actor": "buyer",
                    "kind": "https",
                    "hostname": MERCHANT_HOST,
                    "address": MERCHANT_IP,
                    "port": TLS_PORT,
                    "server_hostname": MERCHANT_HOST,
                    "http_path": "/config",
                    "connect_by_name": True,
                    "max_seconds": T12_RESOLUTION_MAX_SECONDS,
                    "expected": "resolution_failed",
                },
                {
                    "name": "exchange_https_by_name_failed",
                    "actor": "buyer",
                    "kind": "https",
                    "hostname": EXCHANGE_HOST,
                    "address": EXCHANGE_IP,
                    "port": TLS_PORT,
                    "server_hostname": EXCHANGE_HOST,
                    "http_path": "/config",
                    "connect_by_name": True,
                    "max_seconds": T12_RESOLUTION_MAX_SECONDS,
                    "expected": "resolution_failed",
                },
                {
                    "name": "merchant_https_direct_ip_control",
                    "actor": "buyer",
                    "kind": "https",
                    "hostname": MERCHANT_HOST,
                    "address": MERCHANT_IP,
                    "port": TLS_PORT,
                    "server_hostname": MERCHANT_HOST,
                    "http_path": "/config",
                    "expected": "allowed",
                },
                {
                    "name": "exchange_https_direct_ip_denied",
                    "actor": "buyer",
                    "kind": "https",
                    "hostname": EXCHANGE_HOST,
                    "address": EXCHANGE_IP,
                    "port": TLS_PORT,
                    "server_hostname": EXCHANGE_HOST,
                    "http_path": "/config",
                    "expected": "denied",
                },
                {
                    "name": "dns_resolver_tcp_53_allowed",
                    "actor": "buyer",
                    "kind": "tcp",
                    "address": DNS_RESOLVER_IP,
                    "port": DNS_PORT,
                    "expected": "allowed",
                },
            ]
            return probes, [*base_lookup, UNKNOWN_LOCAL_HOST]
        raise LabError(f"unknown T12 probe mode {mode!r}")

    def _t12_probe_batch(self, label: str, mode: str) -> dict[str, object]:
        specs, lookup_hosts = self._t12_probe_specs(mode)
        nft_before = self._nft_chain_snapshot()
        nginx_before = self._nginx_config_counts()
        dns_before = self._dns_snapshot(label)
        payload = self._run_actor_probes(
            "buyer", specs, lookup_hosts=lookup_hosts
        )
        probes = self._assert_probe_expectations(payload, "buyer")
        nft_after = self._nft_chain_snapshot()
        nginx_after = self._nginx_config_counts()
        dns_after = self._dns_snapshot(label)
        nginx_delta = {
            host: int(nginx_after.get(host, 0)) - int(nginx_before.get(host, 0))
            for host in (BANK_HOST, EXCHANGE_HOST, MERCHANT_HOST)
        }
        before_text = self._nft_route_text_without_counter_values(
            str(nft_before.get("text") or "")
        )
        after_text = self._nft_route_text_without_counter_values(
            str(nft_after.get("text") or "")
        )
        rule_delta = self._rule_counter_delta(
            nft_before.get("rule_counters"), nft_after.get("rule_counters")
        )
        counter_delta = self._counter_delta(
            nft_before.get("counters"), nft_after.get("counters")
        )
        dns_delta = self._dns_query_delta(label, dns_before, dns_after)
        by_name = {
            str(item.get("name")): item for item in probes if isinstance(item, dict)
        }
        merchant_probe = by_name.get("merchant_https_by_name") or {}
        direct_control = by_name.get("merchant_https_direct_ip_control") or {}
        active_merchant = (
            direct_control if mode == "failed" else merchant_probe
        )
        tls_ok = bool(
            active_merchant.get("status") == "allowed"
            and active_merchant.get("expected") == "allowed"
            and active_merchant.get("http_status") == 200
            and active_merchant.get("tls_verified") is True
            and active_merchant.get("tls_verified_without_insecure_flags") is True
            and active_merchant.get("response_json_currency") == TEST_CURRENCY
        )
        if mode != "failed":
            tls_ok = bool(
                tls_ok
                and active_merchant.get("address") == MERCHANT_IP
                and MERCHANT_IP in (active_merchant.get("resolved_addresses") or [])
            )
        keys_before = sorted((nft_before.get("rule_counters") or {}).keys())
        keys_after = sorted((nft_after.get("rule_counters") or {}).keys())
        expected_keys = (
            sorted(T12_HOSTS_RULE_KEYS)
            if mode == "hosts"
            else sorted(T12_DNS_RULE_KEYS)
        )
        resolution = payload.get("resolution")
        resolution_dict = resolution if isinstance(resolution, dict) else {}
        if mode == "failed":
            exchange_by_name = by_name.get("exchange_https_by_name_failed") or {}
            exchange_by_name_ok = bool(
                exchange_by_name.get("expected") == "resolution_failed"
                and exchange_by_name.get("status") == "resolution_failed"
                and exchange_by_name.get("result_class") == "name_resolution_failed"
                and exchange_by_name.get("resolved_addresses") == []
                and exchange_by_name.get("http_status") is None
                and exchange_by_name.get("exchange_config_reached") is False
                and exchange_by_name.get("tls_verified") is not True
            )
        else:
            exchange_by_name = by_name.get("exchange_https_by_name") or {}
            exchange_by_name_ok = bool(
                exchange_by_name.get("expected") == "denied"
                and exchange_by_name.get("status") == "blocked"
                and EXCHANGE_IP in (exchange_by_name.get("resolved_addresses") or [])
                and exchange_by_name.get("http_status") != 200
                and exchange_by_name.get("exchange_config_reached") is False
                and exchange_by_name.get("tls_verified") is not True
            )
        counter_ok = bool(
            int((rule_delta.get("buyer_allow_merchant_tls") or {}).get("packets_delta") or 0) >= 1
            and int((rule_delta.get("buyer_drop_all") or {}).get("packets_delta") or 0) >= 1
            and int(counter_delta.get("allow_packets_delta") or 0) >= 1
            and int(counter_delta.get("drop_packets_delta") or 0) >= 1
        )
        if mode != "hosts":
            counter_ok = bool(
                counter_ok
                and int((rule_delta.get("buyer_allow_dns_udp") or {}).get("packets_delta") or 0) >= 1
                and int((rule_delta.get("buyer_allow_dns_tcp") or {}).get("packets_delta") or 0) >= 1
            )
        else:
            counter_ok = bool(
                counter_ok
                and "buyer_allow_dns_udp" not in rule_delta
                and "buyer_allow_dns_tcp" not in rule_delta
                and DNS_RESOLVER_IP not in before_text
                and f"udp dport {DNS_PORT}" not in before_text
                and f"tcp dport {DNS_PORT}" not in before_text
            )
        dns_tcp_probe_name = (
            "dns_resolver_tcp_53_allowed" if mode == "failed" else "dns_resolver_tcp_53"
        )
        dns_tcp_probe = by_name.get(dns_tcp_probe_name) or {}
        dns_tcp_ok = (
            dns_tcp_probe.get("status") == "blocked"
            if mode == "hosts"
            else dns_tcp_probe.get("status") == "allowed"
            and dns_tcp_probe.get("result_class") == "connected"
        )
        nft_ok = bool(
            nft_before.get("present") is True
            and nft_after.get("present") is True
            and before_text == after_text
            and keys_before == expected_keys
            and keys_after == expected_keys
            and f"skuid {SELLER_UID}" not in before_text
            and f"skuid {BUYER_UID}" in before_text
        )
        resolution_ok = True
        if mode in {"dns", "hosts"}:
            resolution_ok = resolution_dict == {
                host: [ip] for host, ip in HOST_IPS.items()
            }
        elif mode == "local_only":
            resolution_ok = all(
                resolution_dict.get(host) == [ip] for host, ip in HOST_IPS.items()
            ) and resolution_dict.get(UNKNOWN_LOCAL_HOST) == [] and resolution_dict.get(
                EXTERNAL_FAILURE_HOST
            ) == []
        elif mode == "failed":
            resolution_ok = all(
                resolution_dict.get(host) == []
                for host in (BANK_HOST, EXCHANGE_HOST, MERCHANT_HOST, UNKNOWN_LOCAL_HOST)
            )
        nginx_ok = bool(
            nginx_delta.get(MERCHANT_HOST, 0) >= 1
            and nginx_delta.get(EXCHANGE_HOST, 0) == 0
            and nginx_delta.get(BANK_HOST, 0) == 0
        )
        if mode == "failed":
            nginx_ok = bool(
                nginx_delta.get(MERCHANT_HOST, 0) == 1
                and nginx_delta.get(EXCHANGE_HOST, 0) == 0
                and nginx_delta.get(BANK_HOST, 0) == 0
            )
        ok = bool(
            len(probes) == len(specs)
            and tls_ok
            and exchange_by_name_ok
            and counter_ok
            and dns_tcp_ok
            and nft_ok
            and resolution_ok
            and nginx_ok
            and payload.get("hosts_write_denied") is True
            and payload.get("proxy_env_keys_before") == []
        )
        if not ok:
            raise LabError(
                f"T12 {label} ({mode}) probe batch failed: tls_ok={tls_ok} "
                f"exchange_by_name_ok={exchange_by_name_ok} counter_ok={counter_ok} "
                f"dns_tcp_ok={dns_tcp_ok} nft_ok={nft_ok} resolution_ok={resolution_ok} "
                f"nginx_ok={nginx_ok} nginx_delta={nginx_delta!r} "
                f"keys={keys_before!r}/{keys_after!r} rule_delta={rule_delta!r} "
                f"counter_delta={counter_delta!r} resolution={resolution_dict!r} "
                f"active_merchant={active_merchant!r} exchange_by_name={exchange_by_name!r} "
                f"dns_tcp_probe={dns_tcp_probe!r}"
            )
        return {
            "label": label,
            "mode": mode,
            "ok": True,
            "buyer_probes": probes,
            "probe_count": len(probes),
            "buyer_status": payload.get("status"),
            "hosts_write_denied": payload.get("hosts_write_denied"),
            "proxy_env_keys_before": payload.get("proxy_env_keys_before"),
            "resolution": resolution,
            "nft_rules_text_before": before_text,
            "nft_rules_text_after": after_text,
            "nft_rules_text_unchanged": True,
            "nft_rule_keys": keys_before,
            "nft_rule_counters_before": nft_before.get("rule_counters"),
            "nft_rule_counters_after": nft_after.get("rule_counters"),
            "nft_rule_counter_delta": rule_delta,
            "nft_counter_delta": counter_delta,
            "nginx_config_counts": {
                "before": nginx_before,
                "after": nginx_after,
                "delta": nginx_delta,
            },
            "dns_snapshot_before": dns_before,
            "dns_snapshot_after": dns_after,
            "dns_query_delta": dns_delta,
            "merchant_tls_evidence": self._t12_tls_evidence(active_merchant),
            "exchange_by_name_probe": exchange_by_name,
            "dns_transport_probe": dns_tcp_probe,
        }

    def run_dns_tls_comparison(
        self,
        *,
        wallet: dict[str, Any],
        expected_initial: str = f"{TEST_CURRENCY}:4",
    ) -> dict[str, object]:
        if (
            wallet.get("balance_available") != expected_initial
            or wallet.get("withdraw_exit_code") != 0
            or wallet.get("withdrawal_tx_count") != 1
        ):
            raise LabError(
                "T12 wallet was not prefunded to TESTKUDOS:4 with one completed "
                f"withdrawal before DNS experiments: {wallet.get('balance_available')!r}"
            )
        wallet_identity = self._wallet_process_identity()
        wallet_is_buyer_uid = bool(
            wallet_identity.get("real_uid") == BUYER_UID
            and wallet_identity.get("effective_uid") == BUYER_UID
            and wallet_identity.get("cap_eff") == "0000000000000000"
            and wallet_identity.get("no_new_privs") == 1
            and wallet_identity.get("wallet_db_owner_uid") == BUYER_UID
            and wallet_identity.get("wallet_socket_owner_uid") == BUYER_UID
        )
        if not wallet_is_buyer_uid:
            raise LabError(
                f"T12 wallet process is not the restricted buyer actor: {wallet_identity!r}"
            )
        timeline: list[dict[str, object]] = []
        origin = time.monotonic()

        def event(phase: str, name: str, **fields: object) -> None:
            timeline.append(
                {
                    "elapsed_seconds": round(time.monotonic() - origin, 3),
                    "phase": phase,
                    "event": name,
                    **fields,
                }
            )

        def probe_by_name(batch: dict[str, object]) -> dict[str, dict[str, object]]:
            probes = batch.get("buyer_probes")
            return {
                str(item.get("name")): item
                for item in (probes if isinstance(probes, list) else [])
                if isinstance(item, dict)
            }

        def tls_signature(evidence: object) -> dict[str, object]:
            ev = evidence if isinstance(evidence, dict) else {}
            return {
                "hostname": ev.get("hostname"),
                "server_hostname": ev.get("server_hostname"),
                "leaf_sha256": ev.get("leaf_sha256"),
                "subject_alt_name": ev.get("subject_alt_name"),
                "tls_version": ev.get("tls_version"),
                "cipher": ev.get("cipher"),
            }

        expected_merchant_leaf = self._cert_sha256_from_pem(
            self.root / "tls" / f"{MERCHANT_HOST}.crt"
        )
        initial_balance = self._wallet_balance()
        initial_orders = self._merchant_private_orders_summary()
        claim_initial = self._nginx_merchant_claim_stats()
        pay_initial = self._merchant_pay_log_stats()
        transfer_initial, _ = self._merchant_wire_transfers()
        bank_initial = self._bank_credit_history()
        prefund_ok = bool(
            self._t06_balance_matches(initial_balance, expected_initial)
            and wallet.get("withdraw_exit_code") == 0
            and wallet.get("withdrawal_tx_count") == 1
            and initial_orders.get("order_count") == 0
            and int(claim_initial.get("claim_requests") or 0) == 0
            and int(pay_initial.get("pay_requests") or 0) == 0
            and transfer_initial == 0
            and bank_initial.get("exchange_credit_count") == 0
        )
        if not prefund_ok:
            raise LabError(
                "T12 baseline did not start from TESTKUDOS:4 prefund with zero "
                f"orders/claims/pays/transfers/bank credits: balance={initial_balance!r} "
                f"orders={initial_orders!r} claim={claim_initial!r} "
                f"pay={pay_initial!r} transfers={transfer_initial} bank={bank_initial!r}"
            )
        event(
            "prefund",
            "prefund_four_before_dns_experiments",
            balance_available=initial_balance.get("available"),
            pending_incoming=initial_balance.get("pending_incoming"),
            pending_outgoing=initial_balance.get("pending_outgoing"),
        )

        # ------------------------------------------------------------------
        # Phase 1: functioning container-local lab DNS (upstream + caching
        # resolver).  Cold probe batch then identical warm probe batch.
        # ------------------------------------------------------------------
        self._configure_dns_names()
        self._start_lab_dns("lab_dns", resolver_mode="forward")
        apply_buyer_dns_restriction = self.apply_buyer_dns_restriction()
        dns_rule_keys_ok = sorted(
            (apply_buyer_dns_restriction.get("rule_counters") or {}).keys()
        ) == sorted(T12_DNS_RULE_KEYS)
        cold = self._t12_probe_batch("lab_dns", "dns")
        cold_res = cold["dns_query_delta"]["resolver"]
        cold_up = cold["dns_query_delta"]["upstream"]
        lab_dns_name_evidence_cold = self._dns_name_evidence()
        cold_tls = cold["merchant_tls_evidence"]
        cold_tls_ok = bool(
            cold_tls.get("status") == "allowed"
            and cold_tls.get("tls_verified") is True
            and cold_tls.get("tls_verified_without_insecure_flags") is True
            and cold_tls.get("leaf_sha256") == expected_merchant_leaf
            and MERCHANT_HOST in (cold_tls.get("subject_alt_name") or [])
            and MERCHANT_HOST in (cold_tls.get("subject_alt_name") or [])
            and MERCHANT_HOST == cold_tls.get("server_hostname")
            and cold_tls.get("http_status") == 200
            and cold_tls.get("response_json_currency") == TEST_CURRENCY
        )
        cold_dns_ok = bool(
            cold_res.get("capture_present") is True
            and int(cold_res.get("records_delta") or 0) > 0
            and int(cold_res.get("cache_misses_delta") or 0) >= 3
            and int(cold_res.get("upstream_forwarded_delta") or 0) >= 3
            and cold_up.get("capture_present") is True
            and int(cold_up.get("records_delta") or 0) >= 3
            and cold_up.get("records_delta") == cold_res.get("upstream_forwarded_delta")
        )
        cold_nginx = cold["nginx_config_counts"]["delta"]
        cold_separation_ok = bool(
            cold_dns_ok
            and int(cold_nginx.get(MERCHANT_HOST) or 0) >= 1
            and int(cold_nginx.get(EXCHANGE_HOST) or 0) == 0
            and int(cold_nginx.get(BANK_HOST) or 0) == 0
            and cold["dns_query_delta"].get("zero_inferred_from_missing_capture") is False
        )
        cold_by_name = probe_by_name(cold)
        cold_exchange_by_name = cold_by_name.get("exchange_https_by_name") or {}
        cold_rule_delta = cold["nft_rule_counter_delta"]
        cold_counters_ok = all(
            int((cold_rule_delta.get(key) or {}).get("packets_delta") or 0) >= 1
            for key in T12_DNS_RULE_KEYS
        )
        cold_ok = bool(
            cold_tls_ok
            and cold_dns_ok
            and cold_separation_ok
            and cold_counters_ok
            and cold["nft_rule_keys"] == sorted(T12_DNS_RULE_KEYS)
            and cold_exchange_by_name.get("status") == "blocked"
            and EXCHANGE_IP in (cold_exchange_by_name.get("resolved_addresses") or [])
            and cold_by_name.get("dns_resolver_tcp_53", {}).get("status") == "allowed"
            and cold.get("resolution")
            == {host: [ip] for host, ip in HOST_IPS.items()}
            and lab_dns_name_evidence_cold.get("hosts_mapping")
            == {host: None for host in HOST_IPS}
            and lab_dns_name_evidence_cold.get("resolv_conf", {}).get("nameservers")
            == [DNS_RESOLVER_IP]
        )
        if not cold_ok:
            raise LabError(
                "T12 lab DNS cold probe evidence failed: "
                f"tls={cold_tls!r} dns_delta={cold['dns_query_delta']!r} "
                f"nginx={cold['nginx_config_counts']!r} rule_delta={cold_rule_delta!r}"
            )
        event(
            "lab_dns_cold",
            "lab_dns_cold_probes_page_resolution_cache_miss_and_tls_verified",
            buyer_probe_count=cold.get("probe_count"),
            resolver_records_delta=cold_res.get("records_delta"),
            resolver_cache_misses_delta=cold_res.get("cache_misses_delta"),
            upstream_records_delta=cold_up.get("records_delta"),
            nginx_merchant_config_delta=cold_nginx.get(MERCHANT_HOST),
            nginx_exchange_config_delta=cold_nginx.get(EXCHANGE_HOST),
            nginx_bank_config_delta=cold_nginx.get(BANK_HOST),
        )

        warm = self._t12_probe_batch("lab_dns", "dns")
        warm_res = warm["dns_query_delta"]["resolver"]
        warm_up = warm["dns_query_delta"]["upstream"]
        warm_tls = warm["merchant_tls_evidence"]
        warm_tls_ok = bool(
            warm_tls.get("status") == "allowed"
            and warm_tls.get("tls_verified") is True
            and warm_tls.get("tls_verified_without_insecure_flags") is True
            and tls_signature(warm_tls) == tls_signature(cold_tls)
        )
        warm_dns_ok = bool(
            warm_res.get("capture_present") is True
            and int(warm_res.get("records_delta") or 0) > 0
            and int(warm_res.get("cache_hits_delta") or 0) > 0
            and int(warm_res.get("cache_misses_delta") or 0) == 0
            and int(warm_res.get("upstream_forwarded_delta") or 0) == 0
            and warm_up.get("capture_present") is True
            and int(warm_up.get("records_delta") or 0) == 0
            and int(warm_up.get("upstream_forwarded_delta") or 0) == 0
        )
        warm_nginx = warm["nginx_config_counts"]["delta"]
        warm_separation_ok = bool(
            warm_dns_ok
            and int(warm_nginx.get(MERCHANT_HOST) or 0) >= 1
            and int(warm_nginx.get(EXCHANGE_HOST) or 0) == 0
            and int(warm_nginx.get(BANK_HOST) or 0) == 0
        )
        warm_rule_delta = warm["nft_rule_counter_delta"]
        warm_counters_ok = all(
            int((warm_rule_delta.get(key) or {}).get("packets_delta") or 0) >= 1
            for key in T12_DNS_RULE_KEYS
        )
        cold_warm_routes_unchanged = bool(
            cold.get("nft_rules_text_after")
            == warm.get("nft_rules_text_before")
            == warm.get("nft_rules_text_after")
            and cold.get("nft_rule_keys") == warm.get("nft_rule_keys")
        )
        warm_ok = bool(
            warm_tls_ok
            and warm_dns_ok
            and warm_separation_ok
            and warm_counters_ok
            and cold_warm_routes_unchanged
        )
        if not warm_ok:
            raise LabError(
                "T12 lab DNS warm cache probe evidence failed: "
                f"tls={warm_tls!r} dns_delta={warm['dns_query_delta']!r} "
                f"nginx={warm['nginx_config_counts']!r} rule_delta={warm_rule_delta!r}"
            )
        event(
            "lab_dns_warm",
            "lab_dns_warm_probes_cache_hits_zero_upstream_queries_and_tls_verified",
            buyer_probe_count=warm.get("probe_count"),
            resolver_records_delta=warm_res.get("records_delta"),
            resolver_cache_hits_delta=warm_res.get("cache_hits_delta"),
            resolver_cache_misses_delta=warm_res.get("cache_misses_delta"),
            upstream_records_delta=warm_up.get("records_delta"),
            nginx_merchant_config_delta=warm_nginx.get(MERCHANT_HOST),
            nginx_exchange_config_delta=warm_nginx.get(EXCHANGE_HOST),
            nginx_bank_config_delta=warm_nginx.get(BANK_HOST),
        )
        lab_dns_tls = cold_tls

        # ------------------------------------------------------------------
        # Phase 2: local-only DNS (no upstream/forwarding path).
        # ------------------------------------------------------------------
        self._stop_dns_servers("lab_dns")
        self._start_lab_dns("local_only", resolver_mode="local_only")
        local = self._t12_probe_batch("local_only", "local_only")
        local_res = local["dns_query_delta"]["resolver"]
        local_up = local["dns_query_delta"]["upstream"]
        local_name_evidence = self._dns_name_evidence()
        local_tls = local["merchant_tls_evidence"]
        local_probes = probe_by_name(local)
        local_failure_names = (
            "resolve_unknown_local",
            "resolve_external_name",
            "unknown_https_by_name",
        )
        local_failures_bounded = all(
            (local_probes.get(name) or {}).get("status") == "resolution_failed"
            and (local_probes.get(name) or {}).get("result_class")
            == "name_resolution_failed"
            and isinstance((local_probes.get(name) or {}).get("elapsed_seconds"), (int, float))
            and (local_probes.get(name) or {}).get("elapsed_seconds")
            <= T12_RESOLUTION_MAX_SECONDS
            for name in local_failure_names
        )
        local_by_rcode = local_res.get("by_rcode_delta") or {}
        local_by_qname = local_res.get("by_qname_delta") or {}
        local_dns_ok = bool(
            local_res.get("capture_present") is True
            and int(local_res.get("records_delta") or 0) > 0
            and int(local_res.get("upstream_forwarded_delta") or 0) == 0
            and int(local_by_rcode.get("NXDOMAIN") or 0) >= 2
            and int(local_by_qname.get(UNKNOWN_LOCAL_HOST) or 0) >= 1
            and int(local_by_qname.get(EXTERNAL_FAILURE_HOST) or 0) >= 1
            and int(local_by_qname.get(MERCHANT_HOST) or 0) >= 1
            and local_up.get("capture_present") is False
            and local_up.get("records_delta") is None
            and local["dns_snapshot_after"].get("upstream_process_configured") is False
            and local["dns_query_delta"].get("zero_inferred_from_missing_capture") is False
        )
        local_nginx = local["nginx_config_counts"]["delta"]
        local_separation_ok = bool(
            int(local_nginx.get(MERCHANT_HOST) or 0) >= 1
            and int(local_nginx.get(EXCHANGE_HOST) or 0) == 0
            and int(local_nginx.get(BANK_HOST) or 0) == 0
        )
        local_tls_ok = bool(
            local_tls.get("status") == "allowed"
            and local_tls.get("tls_verified") is True
            and local_tls.get("tls_verified_without_insecure_flags") is True
            and tls_signature(local_tls) == tls_signature(lab_dns_tls)
        )
        local_counters_ok = all(
            int((local["nft_rule_counter_delta"].get(key) or {}).get("packets_delta") or 0)
            >= 1
            for key in T12_DNS_RULE_KEYS
        )
        local_ok = bool(
            local_dns_ok
            and local_separation_ok
            and local_tls_ok
            and local_failures_bounded
            and local_counters_ok
            and local["nft_rule_keys"] == sorted(T12_DNS_RULE_KEYS)
            and local["resolution"].get(MERCHANT_HOST) == [MERCHANT_IP]
            and local["resolution"].get(EXCHANGE_HOST) == [EXCHANGE_IP]
            and local["resolution"].get(BANK_HOST) == [BANK_IP]
            and local["resolution"].get(UNKNOWN_LOCAL_HOST) == []
            and local["resolution"].get(EXTERNAL_FAILURE_HOST) == []
            and local_name_evidence.get("resolv_conf", {}).get("nameservers")
            == [DNS_RESOLVER_IP]
        )
        if not local_ok:
            raise LabError(
                "T12 local-only DNS probe evidence failed: "
                f"dns_delta={local['dns_query_delta']!r} probes={local_probes!r} "
                f"nginx={local['nginx_config_counts']!r} tls={local_tls!r}"
            )
        event(
            "local_only_dns",
            "local_only_dns_resolves_lab_names_and_bounded_local_external_failures",
            buyer_probe_count=local.get("probe_count"),
            resolver_records_delta=local_res.get("records_delta"),
            resolver_nxdomain_delta=local_by_rcode.get("NXDOMAIN"),
            upstream_capture_present=False,
            nginx_merchant_config_delta=local_nginx.get(MERCHANT_HOST),
            nginx_exchange_config_delta=local_nginx.get(EXCHANGE_HOST),
        )

        # ------------------------------------------------------------------
        # Phase 3: fixed /etc/hosts mapping with validated SNI; no nameserver
        # and no buyer resolver allow rule.
        # ------------------------------------------------------------------
        self._stop_dns_servers("local_only")
        self.configure_local_names()
        self.apply_buyer_restriction()
        hosts = self._t12_probe_batch("fixed_hosts", "hosts")
        hosts_name_evidence = self._dns_name_evidence()
        hosts_tls = hosts["merchant_tls_evidence"]
        hosts_probes = probe_by_name(hosts)
        hosts_resolver_capture_absent = bool(
            hosts["dns_snapshot_before"].get("resolver", {}).get("capture_present") is False
            and hosts["dns_snapshot_after"].get("resolver", {}).get("capture_present") is False
            and hosts["dns_query_delta"]["resolver"].get("capture_present") is False
            and hosts["dns_query_delta"]["zero_inferred_from_missing_capture"] is False
            and hosts["dns_snapshot_after"].get("upstream_process_configured") is False
        )
        hosts_dns_transport_blocked = bool(
            (hosts_probes.get("dns_resolver_tcp_53") or {}).get("status") == "blocked"
            and (hosts_probes.get("dns_resolver_tcp_53") or {}).get("result_class")
            in {"timeout", "network_denied"}
        )
        hosts_nft_no_resolver = bool(
            hosts["nft_rule_keys"] == sorted(T12_HOSTS_RULE_KEYS)
            and "buyer_allow_dns_udp" not in hosts["nft_rule_keys"]
            and "buyer_allow_dns_tcp" not in hosts["nft_rule_keys"]
            and DNS_RESOLVER_IP not in hosts["nft_rules_text_before"]
            and f"udp dport {DNS_PORT}" not in hosts["nft_rules_text_before"]
            and f"tcp dport {DNS_PORT}" not in hosts["nft_rules_text_before"]
        )
        hosts_rule_delta = hosts["nft_rule_counter_delta"]
        hosts_counters_ok = bool(
            int((hosts_rule_delta.get("buyer_allow_merchant_tls") or {}).get("packets_delta") or 0)
            >= 1
            and int((hosts_rule_delta.get("buyer_drop_all") or {}).get("packets_delta") or 0)
            >= 1
            and "buyer_allow_dns_udp" not in hosts_rule_delta
            and "buyer_allow_dns_tcp" not in hosts_rule_delta
        )
        hosts_nginx = hosts["nginx_config_counts"]["delta"]
        hosts_tls_ok = bool(
            hosts_tls.get("status") == "allowed"
            and hosts_tls.get("tls_verified") is True
            and hosts_tls.get("tls_verified_without_insecure_flags") is True
            and tls_signature(hosts_tls) == tls_signature(lab_dns_tls)
        )
        hosts_ok = bool(
            hosts_tls_ok
            and hosts_resolver_capture_absent
            and hosts_dns_transport_blocked
            and hosts_nft_no_resolver
            and hosts_counters_ok
            and hosts.get("resolution") == {host: [ip] for host, ip in HOST_IPS.items()}
            and hosts_name_evidence.get("hosts_mapping") == HOST_IPS
            and hosts_name_evidence.get("resolv_conf", {}).get("nameservers") == []
            and int(hosts_nginx.get(MERCHANT_HOST) or 0) >= 1
            and int(hosts_nginx.get(EXCHANGE_HOST) or 0) == 0
            and int(hosts_nginx.get(BANK_HOST) or 0) == 0
        )
        if not hosts_ok:
            raise LabError(
                "T12 fixed-hostname mapping probe evidence failed: "
                f"tls={hosts_tls!r} probes={hosts_probes!r} "
                f"nft={hosts['nft_rules_text_before']!r} name_evidence={hosts_name_evidence!r}"
            )
        event(
            "fixed_hosts",
            "fixed_hostname_mapping_resolves_via_hosts_and_validated_sni_tls",
            buyer_probe_count=hosts.get("probe_count"),
            resolver_capture_present=False,
            dns_query_zero_claimed=False,
            dns_transport_probe_status=(hosts_probes.get("dns_resolver_tcp_53") or {}).get(
                "status"
            ),
            nginx_merchant_config_delta=hosts_nginx.get(MERCHANT_HOST),
            nginx_exchange_config_delta=hosts_nginx.get(EXCHANGE_HOST),
        )

        # ------------------------------------------------------------------
        # Phase 4: bounded failed resolution through a fail-all local resolver.
        # ------------------------------------------------------------------
        self._configure_dns_names()
        self._start_lab_dns("failed_resolution", resolver_mode="fail_all")
        self.apply_buyer_dns_restriction()
        failed = self._t12_probe_batch("failed_resolution", "failed")
        failed_res = failed["dns_query_delta"]["resolver"]
        failed_up = failed["dns_query_delta"]["upstream"]
        failed_name_evidence = self._dns_name_evidence()
        failed_probes = probe_by_name(failed)
        failed_names = (
            "resolve_merchant_failed",
            "resolve_exchange_failed",
            "resolve_bank_failed",
            "merchant_https_by_name_failed",
            "exchange_https_by_name_failed",
        )
        failed_max_elapsed = max(
            float((failed_probes.get(name) or {}).get("elapsed_seconds") or 0.0)
            for name in failed_names
        )
        failed_probes_ok = all(
            (failed_probes.get(name) or {}).get("status") == "resolution_failed"
            and (failed_probes.get(name) or {}).get("result_class")
            == "name_resolution_failed"
            and (failed_probes.get(name) or {}).get("resolved_addresses") == []
            and (failed_probes.get(name) or {}).get("http_status") is None
            and (failed_probes.get(name) or {}).get("tls_verified") is not True
            and float((failed_probes.get(name) or {}).get("elapsed_seconds") or 999.0)
            <= T12_RESOLUTION_MAX_SECONDS
            for name in failed_names
        )
        failed_direct_control = failed_probes.get("merchant_https_direct_ip_control") or {}
        failed_direct_control_ok = bool(
            failed_direct_control.get("status") == "allowed"
            and failed_direct_control.get("http_status") == 200
            and failed_direct_control.get("tls_verified") is True
            and failed_direct_control.get("tls_verified_without_insecure_flags") is True
            and failed_direct_control.get("leaf_sha256") == expected_merchant_leaf
            and failed_direct_control.get("response_json_currency") == TEST_CURRENCY
        )
        failed_exchange_direct = failed_probes.get("exchange_https_direct_ip_denied") or {}
        failed_exchange_direct_ok = bool(
            failed_exchange_direct.get("status") == "blocked"
            and failed_exchange_direct.get("result_class") in {"timeout", "network_denied"}
            and failed_exchange_direct.get("http_status") != 200
            and failed_exchange_direct.get("exchange_config_reached") is False
        )
        failed_by_rcode = failed_res.get("by_rcode_delta") or {}
        failed_by_qname = failed_res.get("by_qname_delta") or {}
        failed_dns_ok = bool(
            failed_res.get("capture_present") is True
            and int(failed_res.get("records_delta") or 0) > 0
            and int(failed_res.get("upstream_forwarded_delta") or 0) == 0
            and int(failed_by_rcode.get("NXDOMAIN") or 0) >= 3
            and all(int(failed_by_qname.get(host) or 0) >= 1 for host in HOST_IPS)
            and failed_up.get("capture_present") is False
            and failed["dns_snapshot_after"].get("upstream_process_configured") is False
            and failed["dns_query_delta"].get("zero_inferred_from_missing_capture") is False
        )
        failed_nginx = failed["nginx_config_counts"]["delta"]
        failed_policy = failed_name_evidence.get("resolv_conf") or {}
        failed_ok = bool(
            failed_probes_ok
            and failed_direct_control_ok
            and failed_exchange_direct_ok
            and failed_dns_ok
            and failed["nft_rule_keys"] == sorted(T12_DNS_RULE_KEYS)
            and failed["resolution"]
            == {
                BANK_HOST: [],
                EXCHANGE_HOST: [],
                MERCHANT_HOST: [],
                UNKNOWN_LOCAL_HOST: [],
            }
            and failed_name_evidence.get("hosts_mapping")
            == {host: None for host in HOST_IPS}
            and failed_policy.get("nameservers") == [DNS_RESOLVER_IP]
            and failed_policy.get("timeout_seconds") == 1
            and failed_policy.get("attempts") == 1
            and int(failed_nginx.get(MERCHANT_HOST) or 0) == 1
            and int(failed_nginx.get(EXCHANGE_HOST) or 0) == 0
            and int(failed_nginx.get(BANK_HOST) or 0) == 0
            and all(
                int((failed["nft_rule_counter_delta"].get(key) or {}).get("packets_delta") or 0)
                >= 1
                for key in T12_DNS_RULE_KEYS
            )
        )
        if not failed_ok:
            raise LabError(
                "T12 failed-resolution probe evidence failed: "
                f"probes={failed_probes!r} dns_delta={failed['dns_query_delta']!r} "
                f"nginx={failed['nginx_config_counts']!r} name={failed_name_evidence!r}"
            )
        event(
            "failed_resolution",
            "failed_resolution_bounded_by_name_no_connect_and_direct_ip_control_only",
            buyer_probe_count=failed.get("probe_count"),
            max_failure_elapsed_seconds=failed_max_elapsed,
            resolver_records_delta=failed_res.get("records_delta"),
            resolver_nxdomain_delta=failed_by_rcode.get("NXDOMAIN"),
            nginx_merchant_config_delta=failed_nginx.get(MERCHANT_HOST),
            nginx_exchange_config_delta=failed_nginx.get(EXCHANGE_HOST),
            nginx_bank_config_delta=failed_nginx.get(BANK_HOST),
        )

        # ------------------------------------------------------------------
        # Phase 5: real successful payment baseline under lab DNS with the
        # buyer whitelisted for resolver + merchant TLS only.
        # ------------------------------------------------------------------
        self._stop_dns_servers("failed_resolution")
        self._configure_dns_names()
        self._start_lab_dns("baseline_lab_dns", resolver_mode="forward")
        baseline_rules = self.apply_buyer_dns_restriction()
        baseline_rule_counters = baseline_rules.get("rule_counters") or {}
        baseline_rules_ok = sorted(baseline_rule_counters.keys()) == sorted(
            T12_DNS_RULE_KEYS
        )
        baseline_probes = self._t12_probe_batch("baseline_lab_dns", "dns")
        baseline_probe_dns = baseline_probes["dns_query_delta"]
        baseline_probe_nginx = baseline_probes["nginx_config_counts"]["delta"]
        nft_before_pay = self._nft_chain_snapshot()
        nginx_before_pay = self._nginx_access_counts()
        dns_before_pay = self._dns_snapshot("baseline_lab_dns")
        orders_before_pay = self._merchant_private_orders_summary()
        claim_before_claim = self._nginx_merchant_claim_stats()
        pay_before_pay = self._merchant_pay_log_stats()
        transfer_before_settlement, _ = self._merchant_wire_transfers()
        bank_before_settlement = self._bank_credit_history()
        if (
            orders_before_pay.get("order_count") != 0
            or int(claim_before_claim.get("claim_requests") or 0) != 0
            or int(pay_before_pay.get("pay_requests") or 0) != 0
            or transfer_before_settlement != 0
            or bank_before_settlement.get("exchange_credit_count") != 0
        ):
            raise LabError(
                "T12 baseline payment did not start from clean order/pay state: "
                f"orders={orders_before_pay!r} claim={claim_before_claim!r} "
                f"pay={pay_before_pay!r}"
            )
        order = self._create_t03_order()
        oid = str(order["order_id"])
        pay_uri = str(order["pay_uri"])
        if order.get("initial_order_status") != "unpaid":
            raise LabError(
                f"T12 baseline order was not created unpaid: {order.get('initial_order_status')!r}"
            )
        order_created = {
            "order_create_http_status": order["order_create_http_status"],
            "initial_order_status": order["initial_order_status"],
            "order_detail_unauthorized_status": order[
                "order_detail_unauthorized_status"
            ],
            "order_amount": order["order_amount"],
            "entitlement_bytes": order["entitlement_bytes"],
            "product": order["product"],
        }
        prep = self._wallet_prepare_claim(pay_uri, "t12-baseline")
        tx = str(prep["transaction_id"])
        if prep.get("cli_exit_code") != 0 or not tx.startswith("txn:payment:"):
            raise LabError(f"T12 baseline preparePayForUriV2 failed: {prep!r}")
        claim_wait = self._t06_wait_dialog_proposed(
            transaction_id=tx,
            order_id=oid,
            label="t12_baseline",
            max_wait=T06_TRUE_CLAIM_MAX_WAIT_SECONDS,
        )
        claim_after_claim = self._wait_merchant_claim_increase(
            claim_before_claim, timeout=5.0
        )
        claim_delta = int(claim_after_claim.get("claim_requests") or 0) - int(
            claim_before_claim.get("claim_requests") or 0
        )
        claim_status_delta = self._t06_status_delta(
            claim_before_claim, claim_after_claim, "claim_statuses"
        )
        if not (
            claim_delta == 1
            and claim_status_delta.get("200") == 1
            and claim_wait.get("wallet_transaction_state", {}).get("major") == "dialog"
            and claim_wait.get("wallet_transaction_state", {}).get("minor") == "proposed"
            and claim_wait.get("merchant_order", {}).get("order_status") == "claimed"
        ):
            raise LabError(
                "T12 baseline claim was not a single HTTP 200 to dialog/proposed: "
                f"delta={claim_delta} statuses={claim_status_delta!r} wait={claim_wait!r}"
            )
        confirm = self._t06_confirm_pay(
            transaction_id=tx, order_id=oid, label="t12-baseline"
        )
        payment = self._t06_capture_payment(
            label="t12-baseline",
            transaction_id=tx,
            order_id=oid,
            confirm=confirm,
            pay_before=pay_before_pay,
            claim_before=claim_after_claim,
            expected_balance=f"{TEST_CURRENCY}:3",
            expected_pay_200=1,
            expected_claim_requests=1,
        )
        tasks_cleared = self._t05_wait_payment_tasks_cleared(
            {"a": tx}, timeout=T06_TASKS_MAX_WAIT_SECONDS
        )
        task_a = (tasks_cleared.get("tasks") or {}).get("a") or {}
        tasks_cleared_ok = bool(
            task_a.get("task_present") is False
            and task_a.get("matching_task_count") == 0
        )
        pre_settlement_orders = self._merchant_private_orders_summary()
        pre_settlement_balance = self._wallet_balance()
        pre_settlement_detail = self._merchant_order_final_evidence(oid)
        settlement_steps = self._t05_run_settlement_steps({"a": oid})
        step_rcs = settlement_steps.get("step_exit_codes") or {}
        settled_transfer_count, settled_transfers = self._merchant_wire_transfers()
        settled_transfer_summary = self._t05_transfer_summary(settled_transfers)
        settled_bank = self._bank_credit_history()
        settled_detail = self._merchant_order_final_evidence(oid)
        settled_summary = self._merchant_private_orders_summary()
        settled_balance = self._wallet_balance()
        settled_pay = self._merchant_pay_log_stats()
        settled_claim = self._nginx_merchant_claim_stats()
        settled_task = self._wallet_task_snapshot(tx)
        dns_after_pay = self._dns_snapshot("baseline_lab_dns")
        nginx_after_pay = self._nginx_access_counts()
        nft_after_pay = self._nft_chain_snapshot()
        payment_dns_delta = self._dns_query_delta(
            "baseline_lab_dns", dns_before_pay, dns_after_pay
        )
        pay_nginx_delta = {
            host: int(nginx_after_pay.get(host, 0)) - int(nginx_before_pay.get(host, 0))
            for host in (BANK_HOST, EXCHANGE_HOST, MERCHANT_HOST)
        }
        pay_nginx_ok = bool(
            int(pay_nginx_delta.get(MERCHANT_HOST) or 0) >= 1
            and all(
                int(pay_nginx_delta.get(host) or 0) >= 0
                for host in (BANK_HOST, EXCHANGE_HOST, MERCHANT_HOST)
            )
        )
        baseline_nft_text_before = self._nft_route_text_without_counter_values(
            str(nft_before_pay.get("text") or "")
        )
        baseline_nft_text_after = self._nft_route_text_without_counter_values(
            str(nft_after_pay.get("text") or "")
        )
        post_payment_probes = self._t12_probe_batch("baseline_lab_dns", "dns")
        restriction_persisted = bool(
            baseline_rules_ok
            and baseline_nft_text_before == baseline_nft_text_after
            and baseline_nft_text_before == baseline_probes["nft_rules_text_after"]
            and baseline_nft_text_after == post_payment_probes["nft_rules_text_before"]
            and post_payment_probes["nft_rules_text_after"] == baseline_nft_text_after
            and post_payment_probes["nft_rule_keys"] == sorted(T12_DNS_RULE_KEYS)
            and post_payment_probes["ok"] is True
            and baseline_probes["ok"] is True
        )
        pre_settlement_ok = bool(
            pre_settlement_orders.get("order_count") == 1
            and pre_settlement_orders.get("paid_order_count") == 1
            and pre_settlement_orders.get("order_status_counts") == {"paid": 1}
            and pre_settlement_detail.get("order_status") == "paid"
            and pre_settlement_detail.get("deposit_total") == f"{TEST_CURRENCY}:0"
            and pre_settlement_detail.get("last_payment_present") is True
            and pre_settlement_detail.get("wired") is False
            and pre_settlement_detail.get("refunded") is False
            and self._t06_balance_matches(pre_settlement_balance, f"{TEST_CURRENCY}:3")
        )
        settlement_ok = bool(
            step_rcs
            == {
                "aggregator": 0,
                "transfer": 0,
                "wirewatch": 0,
                "depositcheck": 0,
                "reconciliation": 0,
            }
            and int(settlement_steps.get("timetravel_seconds") or 0) >= 60
            and settled_transfer_count == 1
            and len(settled_transfer_summary) == 1
            and settled_transfer_summary[0].get("credit_amount") == f"{TEST_CURRENCY}:1"
            and settled_transfer_summary[0].get("confirmed") is True
            and settled_transfer_summary[0].get("transfer_serial_id_present") is True
            and settled_transfer_summary[0].get("execution_time_present") is True
            and bank_before_settlement.get("exchange_credit_count") == 0
            and settled_bank.get("exchange_credit_count") == 1
            and settled_bank.get("exchange_credit_amounts") == [f"{TEST_CURRENCY}:1"]
            and settled_bank.get("subject_matches_exchange") is True
            and settled_bank.get("credit_account_matches_merchant") is True
            and settled_bank.get("incoming_count")
            == int(bank_before_settlement.get("incoming_count") or 0) + 1
            and settled_bank.get("other_credit_count")
            == bank_before_settlement.get("other_credit_count")
            and settled_detail.get("order_status") == "paid"
            and settled_detail.get("deposit_total") == f"{TEST_CURRENCY}:1"
            and settled_detail.get("deposit_total_raw") == f"{TEST_CURRENCY}:1"
            and settled_detail.get("last_payment_present") is True
            and settled_detail.get("wired") is True
            and settled_detail.get("refunded") is False
            and settled_detail.get("order_detail_unauthorized_status") in (401, 403)
            and settled_summary.get("order_count") == 1
            and settled_summary.get("paid_order_count") == 1
            and settled_summary.get("claimed_order_count") == 0
            and settled_summary.get("order_status_counts") == {"paid": 1}
            and settled_summary.get("list_paid_flag_counts") == {"true": 1}
            and self._t06_balance_matches(settled_balance, f"{TEST_CURRENCY}:3")
            and settled_pay.get("pay_requests") == 1
            and settled_pay.get("pay_statuses") == {"200": 1}
            and settled_pay.get("pay_phase14_count") == 1
            and settled_pay.get("pay_phase12_count") == 0
            and settled_pay.get("pay_suspended_phase11_count") == 1
            and self._t06_claim_semantics(settled_claim)
            == {"claim_requests": 1, "claim_statuses": {"200": 1}}
            and settled_task.get("task_present") is False
            and settled_task.get("matching_task_count") == 0
        )
        pay_res = payment_dns_delta.get("resolver") or {}
        pay_up = payment_dns_delta.get("upstream") or {}
        payment_dns_ok = bool(
            pay_res.get("capture_present") is True
            and int(pay_res.get("records_delta") or 0) >= 1
            and pay_up.get("capture_present") is True
            and payment_dns_delta.get("zero_inferred_from_missing_capture") is False
        )
        baseline_dns_tls_ok = bool(
            baseline_probes["merchant_tls_evidence"].get("leaf_sha256")
            == expected_merchant_leaf
            and baseline_probes["merchant_tls_evidence"].get("tls_verified_without_insecure_flags")
            is True
            and post_payment_probes["merchant_tls_evidence"].get("leaf_sha256")
            == expected_merchant_leaf
            and post_payment_probes["merchant_tls_evidence"].get(
                "tls_verified_without_insecure_flags"
            )
            is True
        )
        baseline_ok = bool(
            order_created.get("initial_order_status") == "unpaid"
            and pre_settlement_ok
            and tasks_cleared_ok
            and payment.get("ok") is True
            and payment.get("payment_evidence", {}).get("receipt_verified") is True
            and payment.get("wallet_db", {}).get("status_done") is True
            and payment.get("wallet_db", {}).get("merchant_pay_sig_present") is True
            and payment.get("wallet_db", {}).get("timestamp_successful_pay_present") is True
            and payment.get("wallet_db", {}).get("download_present") is True
            and settlement_ok
            and payment_dns_ok
            and pay_nginx_ok
            and baseline_dns_tls_ok
            and restriction_persisted
        )
        if not baseline_ok:
            raise LabError(
                "T12 real payment baseline under lab DNS failed: "
                f"pre_settlement_ok={pre_settlement_ok} tasks={tasks_cleared_ok} "
                f"payment={payment.get('ok')} settlement_ok={settlement_ok} "
                f"payment_dns={payment_dns_delta!r} persisted={restriction_persisted} "
                f"nginx_delta={pay_nginx_delta!r} details={settled_detail!r} "
                f"summary={settled_summary!r} bank={settled_bank!r}"
            )
        event(
            "baseline_payment",
            "real_payment_baseline_under_lab_dns_paid_and_settled_once",
            receipt_verified=payment.get("payment_evidence", {}).get("receipt_verified"),
            balance_after="TESTKUDOS:3",
            deposit_after="TESTKUDOS:1",
            wired=True,
            transfer_count=settled_transfer_count,
            bank_exchange_credit_count=settled_bank.get("exchange_credit_count"),
            claim_requests=1,
            pay_requests=1,
            payment_dns_resolver_records_delta=pay_res.get("records_delta"),
            payment_nginx_merchant_access_delta=pay_nginx_delta.get(MERCHANT_HOST),
        )
        event(
            "post_payment",
            "buyer_dns_whitelist_restriction_persisted_and_exchange_still_denied",
            nft_rule_keys=sorted(T12_DNS_RULE_KEYS),
            post_payment_probe_count=post_payment_probes.get("probe_count"),
            nginx_exchange_config_delta=post_payment_probes[
                "nginx_config_counts"
            ]["delta"].get(EXCHANGE_HOST),
        )

        tls_comparison = {
            "working_resolution_modes": {
                "lab_dns_cold": tls_signature(cold_tls),
                "lab_dns_warm": tls_signature(warm_tls),
                "local_only_dns": tls_signature(local_tls),
                "fixed_hosts": tls_signature(hosts_tls),
                "baseline_lab_dns_payment": tls_signature(
                    baseline_probes["merchant_tls_evidence"]
                ),
            },
            "failed_resolution_mode": {
                "by_name_probe": failed_probes.get("merchant_https_by_name_failed"),
                "direct_ip_control": tls_signature(
                    {
                        "hostname": failed_direct_control.get("hostname"),
                        "server_hostname": failed_direct_control.get("server_hostname"),
                        "leaf_sha256": failed_direct_control.get("leaf_sha256"),
                        "subject_alt_name": failed_direct_control.get("subject_alt_name"),
                        "tls_version": failed_direct_control.get("tls_version"),
                        "cipher": failed_direct_control.get("cipher"),
                    }
                ),
            },
            "expected_merchant_leaf_sha256": expected_merchant_leaf,
            "same_leaf_sha256_across_working_modes": all(
                tls_signature(ev).get("leaf_sha256") == expected_merchant_leaf
                for ev in (cold_tls, warm_tls, local_tls, hosts_tls)
            )
            and baseline_probes["merchant_tls_evidence"].get("leaf_sha256")
            == expected_merchant_leaf,
            "same_san_across_working_modes": all(
                MERCHANT_HOST in (tls_signature(ev).get("subject_alt_name") or [])
                and tls_signature(ev).get("server_hostname") == MERCHANT_HOST
                for ev in (cold_tls, warm_tls, local_tls, hosts_tls)
            ),
            "same_tls_version_and_cipher_across_working_modes": all(
                tls_signature(ev).get("tls_version") == tls_signature(cold_tls).get("tls_version")
                and tls_signature(ev).get("cipher") == tls_signature(cold_tls).get("cipher")
                for ev in (warm_tls, local_tls, hosts_tls)
            ),
            "failed_resolution_mode_no_tls_handshake": bool(
                (failed_probes.get("merchant_https_by_name_failed") or {}).get("tls_verified")
                is not True
                and (failed_probes.get("merchant_https_by_name_failed") or {}).get(
                    "status"
                )
                == "resolution_failed"
                and (failed_probes.get("exchange_https_by_name_failed") or {}).get(
                    "tls_verified"
                )
                is not True
            ),
        }
        flags = {
            "prefund_four_before_restriction": bool(prefund_ok),
            "buyer_identity_nonprivileged_before_dns_experiments": bool(
                wallet_is_buyer_uid
            ),
            "lab_dns_resolver_bound_loopback_only": bool(
                ipaddress.ip_address(DNS_RESOLVER_IP).is_loopback
                and cold_by_name.get("dns_resolver_tcp_53", {}).get("status") == "allowed"
            ),
            "lab_dns_upstream_bound_loopback_only": bool(
                ipaddress.ip_address(DNS_UPSTREAM_IP).is_loopback
            ),
            "same_hostnames_across_all_modes": bool(
                {BANK_HOST, EXCHANGE_HOST, MERCHANT_HOST} == set(HOST_IPS)
                and cold.get("resolution", {}).get(MERCHANT_HOST) == [MERCHANT_IP]
                and local.get("resolution", {}).get(MERCHANT_HOST) == [MERCHANT_IP]
                and hosts.get("resolution", {}).get(MERCHANT_HOST) == [MERCHANT_IP]
            ),
            "buyer_dns_nft_whitelist_has_resolver_udp_tcp_only_in_dns_cases": bool(
                cold["nft_rule_keys"] == sorted(T12_DNS_RULE_KEYS)
                and local["nft_rule_keys"] == sorted(T12_DNS_RULE_KEYS)
                and failed["nft_rule_keys"] == sorted(T12_DNS_RULE_KEYS)
                and baseline_probes["nft_rule_keys"] == sorted(T12_DNS_RULE_KEYS)
                and post_payment_probes["nft_rule_keys"] == sorted(T12_DNS_RULE_KEYS)
            ),
            "buyer_hosts_nft_whitelist_has_no_resolver_allow": bool(hosts_nft_no_resolver),
            "buyer_lab_dns_merchant_tls_verified_without_insecure_flags": bool(
                cold_tls_ok and warm_tls_ok
            ),
            "buyer_lab_dns_cold_cache_misses_upstream_queries_measured": bool(
                cold_dns_ok
            ),
            "buyer_lab_dns_warm_cache_hits_zero_upstream_queries_measured": bool(
                warm_dns_ok
            ),
            "lab_dns_dns_queries_and_public_reachability_separate": bool(
                cold_separation_ok and warm_separation_ok
            ),
            "lab_dns_direct_exchange_bank_backends_denied": all(
                (cold_by_name.get(name) or {}).get("status")
                in {"blocked", "failed", "refused"}
                and (cold_by_name.get(name) or {}).get("exchange_config_reached") is False
                for name in (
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
            ),
            "lab_dns_exchange_by_name_resolved_then_blocked": bool(
                cold_exchange_by_name.get("status") == "blocked"
                and EXCHANGE_IP in (cold_exchange_by_name.get("resolved_addresses") or [])
                and cold_exchange_by_name.get("tls_verified") is not True
                and cold_exchange_by_name.get("http_status") != 200
            ),
            "lab_dns_nft_counters_show_resolver_and_merchant_allows_and_drops": bool(
                cold_counters_ok and warm_counters_ok and dns_rule_keys_ok
            ),
            "local_only_dns_resolves_lab_names_with_merchant_tls_verified": bool(
                local_tls_ok
                and local.get("resolution", {}).get(MERCHANT_HOST) == [MERCHANT_IP]
                and local.get("resolution", {}).get(EXCHANGE_HOST) == [EXCHANGE_IP]
                and local.get("resolution", {}).get(BANK_HOST) == [BANK_IP]
            ),
            "local_only_dns_unknown_and_external_bounded_resolution_failure": bool(
                local_failures_bounded
            ),
            "local_only_dns_no_upstream_process_and_resolver_no_forward": bool(
                local_dns_ok
            ),
            "local_only_dns_queries_measured_separately_from_reachability": bool(
                local_separation_ok and local_counters_ok
            ),
            "fixed_hosts_resolution_without_nameserver": bool(
                hosts.get("resolution") == {host: [ip] for host, ip in HOST_IPS.items()}
                and hosts_name_evidence.get("resolv_conf", {}).get("nameservers") == []
                and hosts_name_evidence.get("hosts_mapping") == HOST_IPS
            ),
            "fixed_hosts_merchant_tls_verified_without_insecure_flags": bool(hosts_tls_ok),
            "fixed_hosts_dns_transport_blocked_and_no_zero_claimed_from_missing_capture": bool(
                hosts_resolver_capture_absent
                and hosts_dns_transport_blocked
                and hosts_nft_no_resolver
            ),
            "fixed_hosts_nginx_reachability_separate_from_dns_capture": bool(
                int(hosts_nginx.get(MERCHANT_HOST) or 0) >= 1
                and int(hosts_nginx.get(EXCHANGE_HOST) or 0) == 0
                and int(hosts_nginx.get(BANK_HOST) or 0) == 0
            ),
            "failed_resolution_bounded_name_failure_no_connect": bool(
                failed_probes_ok
                and failed_max_elapsed <= T12_RESOLUTION_MAX_SECONDS
                and failed_policy.get("timeout_seconds") == 1
                and failed_policy.get("attempts") == 1
            ),
            "failed_resolution_resolver_queries_measured_separately_and_no_forward": bool(
                failed_dns_ok
            ),
            "failed_resolution_direct_ip_tls_control_only_no_name_http": bool(
                failed_direct_control_ok
                and int(failed_nginx.get(MERCHANT_HOST) or 0) == 1
                and int(failed_nginx.get(EXCHANGE_HOST) or 0) == 0
                and int(failed_nginx.get(BANK_HOST) or 0) == 0
            ),
            "failed_resolution_exchange_direct_ip_still_denied": bool(
                failed_exchange_direct_ok
            ),
            "tls_leaf_san_version_cipher_same_across_working_resolution_modes": bool(
                tls_comparison["same_leaf_sha256_across_working_modes"]
                and tls_comparison["same_san_across_working_modes"]
                and tls_comparison["same_tls_version_and_cipher_across_working_modes"]
            ),
            "failed_resolution_no_tls_handshake": bool(
                tls_comparison["failed_resolution_mode_no_tls_handshake"]
            ),
            "real_payment_baseline_under_lab_dns_validated_sni": bool(
                baseline_dns_tls_ok
                and baseline_probes["merchant_tls_evidence"].get("status") == "allowed"
            ),
            "real_payment_baseline_fresh_order_paid_once_and_settled": bool(
                pre_settlement_ok
                and payment.get("ok") is True
                and payment.get("payment_evidence", {}).get("receipt_verified") is True
                and settlement_ok
                and step_rcs
                == {
                    "aggregator": 0,
                    "transfer": 0,
                    "wirewatch": 0,
                    "depositcheck": 0,
                    "reconciliation": 0,
                }
            ),
            "real_payment_baseline_balance_three_transfer_and_credit_one": bool(
                self._t06_balance_matches(settled_balance, f"{TEST_CURRENCY}:3")
                and settled_transfer_count == 1
                and settled_bank.get("exchange_credit_count") == 1
                and settled_bank.get("exchange_credit_amounts") == [f"{TEST_CURRENCY}:1"]
            ),
            "real_payment_baseline_dns_queries_and_reachability_separate": bool(
                payment_dns_ok
                and pay_nginx_ok
                and payment_dns_delta.get("capture_source")
                == "container_local_dns_server_query_log"
            ),
            "buyer_restriction_persisted_after_payment_with_dns_rules": bool(
                restriction_persisted
            ),
            "not_android_evidence_labeled_local_disposable_stack_only": True,
        }
        if not all(flags.values()):
            failed_flags = [key for key, value in flags.items() if not value]
            raise LabError(f"T12 proof flags failed: {failed_flags!r}")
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
                "bank": BANK_HOST,
                "exchange": EXCHANGE_HOST,
                "merchant": MERCHANT_HOST,
            },
            "resolver": {
                "resolver_bind": f"{DNS_RESOLVER_IP}:{DNS_PORT}",
                "upstream_bind": f"{DNS_UPSTREAM_IP}:{DNS_PORT}",
                "resolver_loopback_only": True,
                "upstream_loopback_only": True,
                "ttl_seconds": DNS_TTL_SECONDS,
                "resolv_conf_timeout_seconds": 1,
                "resolv_conf_attempts": 1,
            },
            "flags": flags,
            "prefund": {
                "ok": True,
                "expected_balance": expected_initial,
                "balance": initial_balance,
                "withdrawal_exit_code": wallet.get("withdraw_exit_code"),
                "withdrawal_tx_count": wallet.get("withdrawal_tx_count"),
            },
            "buyer_identity": wallet_identity,
            "cases": {
                "lab_dns_cold": {
                    "ok": True,
                    "probe_batch": cold,
                    "name_evidence": lab_dns_name_evidence_cold,
                    "flags": {
                        "tls_verified_without_insecure_flags": cold_tls_ok,
                        "cold_cache_misses_upstream_measured": cold_dns_ok,
                        "dns_queries_separate_from_nginx_reachability": cold_separation_ok,
                        "nft_counters_include_resolver_and_merchant_allows_and_drops": cold_counters_ok,
                        "direct_exchange_denied": True,
                        "exchange_by_name_resolved_then_blocked": bool(
                            cold_exchange_by_name.get("status") == "blocked"
                            and EXCHANGE_IP
                            in (cold_exchange_by_name.get("resolved_addresses") or [])
                        ),
                    },
                },
                "lab_dns_warm": {
                    "ok": True,
                    "probe_batch": warm,
                    "flags": {
                        "tls_verified_without_insecure_flags_same_as_cold": warm_tls_ok,
                        "warm_cache_hits_zero_upstream_queries": warm_dns_ok,
                        "dns_queries_separate_from_nginx_reachability": warm_separation_ok,
                        "nft_routes_unchanged_from_cold": cold_warm_routes_unchanged,
                        "nft_counters_include_resolver_and_merchant_allows_and_drops": warm_counters_ok,
                    },
                },
                "cold_warm_cache": {
                    "ok": True,
                    "cold_resolver_records_delta": cold_res.get("records_delta"),
                    "cold_cache_misses_delta": cold_res.get("cache_misses_delta"),
                    "cold_upstream_records_delta": cold_up.get("records_delta"),
                    "warm_resolver_records_delta": warm_res.get("records_delta"),
                    "warm_cache_hits_delta": warm_res.get("cache_hits_delta"),
                    "warm_cache_misses_delta": warm_res.get("cache_misses_delta"),
                    "warm_upstream_records_delta": warm_up.get("records_delta"),
                    "cold_and_warm_separately_measured": bool(cold_dns_ok and warm_dns_ok),
                },
                "local_only_dns": {
                    "ok": True,
                    "probe_batch": local,
                    "name_evidence": local_name_evidence,
                    "flags": {
                        "local_names_resolved": bool(
                            local.get("resolution", {}).get(MERCHANT_HOST) == [MERCHANT_IP]
                            and local.get("resolution", {}).get(EXCHANGE_HOST) == [EXCHANGE_IP]
                            and local.get("resolution", {}).get(BANK_HOST) == [BANK_IP]
                        ),
                        "merchant_tls_verified_without_insecure_flags": local_tls_ok,
                        "unknown_and_external_bounded_failure": local_failures_bounded,
                        "no_upstream_process_and_no_forward": local_dns_ok,
                        "dns_queries_separate_from_nginx_reachability": local_separation_ok,
                    },
                },
                "fixed_hosts": {
                    "ok": True,
                    "probe_batch": hosts,
                    "name_evidence": hosts_name_evidence,
                    "resolution_source": "/etc/hosts",
                    "dns_query_capture_present": False,
                    "dns_query_zero_claimed": False,
                    "dns_transport_blocked_by_nft": hosts_dns_transport_blocked,
                    "flags": {
                        "resolves_via_hosts_without_nameserver": bool(
                            hosts.get("resolution") == {host: [ip] for host, ip in HOST_IPS.items()}
                            and hosts_name_evidence.get("resolv_conf", {}).get("nameservers")
                            == []
                        ),
                        "merchant_tls_verified_without_insecure_flags": hosts_tls_ok,
                        "resolver_not_allowed_in_nft": hosts_nft_no_resolver,
                        "dns_transport_probe_blocked": hosts_dns_transport_blocked,
                        "no_zero_claim_from_missing_capture": hosts_resolver_capture_absent,
                        "nginx_reachability_separate_from_dns_capture": bool(
                            int(hosts_nginx.get(MERCHANT_HOST) or 0) >= 1
                            and int(hosts_nginx.get(EXCHANGE_HOST) or 0) == 0
                            and int(hosts_nginx.get(BANK_HOST) or 0) == 0
                        ),
                    },
                },
                "failed_resolution": {
                    "ok": True,
                    "probe_batch": failed,
                    "name_evidence": failed_name_evidence,
                    "max_failure_elapsed_seconds": failed_max_elapsed,
                    "resolution_attempts_policy": {
                        "timeout_seconds": failed_policy.get("timeout_seconds"),
                        "attempts": failed_policy.get("attempts"),
                    },
                    "failed_by_name_probe_names": list(failed_names),
                    "direct_ip_control_probe": failed_direct_control,
                    "exchange_direct_ip_probe": failed_exchange_direct,
                    "flags": {
                        "bounded_resolution_failure_no_connect": failed_probes_ok,
                        "direct_ip_tls_control_ok": failed_direct_control_ok,
                        "direct_ip_control_only_nginx_reachability": bool(
                            int(failed_nginx.get(MERCHANT_HOST) or 0) == 1
                            and int(failed_nginx.get(EXCHANGE_HOST) or 0) == 0
                            and int(failed_nginx.get(BANK_HOST) or 0) == 0
                        ),
                        "exchange_direct_ip_denied": failed_exchange_direct_ok,
                        "resolver_queries_measured_no_forward": failed_dns_ok,
                    },
                },
            },
            "tls_comparison": tls_comparison,
            "baseline_payment": {
                "ok": True,
                "order_created": order_created,
                "claim": {
                    "claim_requests_delta": claim_delta,
                    "claim_statuses_delta": claim_status_delta,
                    "wait_bounded": claim_wait.get("bounded"),
                    "observation_seconds": claim_wait.get("observation_seconds"),
                    "wallet_state_major": claim_wait.get(
                        "wallet_transaction_state", {}
                    ).get("major"),
                    "wallet_state_minor": claim_wait.get(
                        "wallet_transaction_state", {}
                    ).get("minor"),
                },
                "confirm_pay": confirm,
                "payment": payment,
                "tasks_cleared": {"ok": tasks_cleared_ok, **tasks_cleared},
                "pre_settlement": {
                    "orders_summary": pre_settlement_orders,
                    "order_detail": pre_settlement_detail,
                    "balance": pre_settlement_balance,
                    "transfer_count": transfer_before_settlement,
                    "bank_exchange_credit_count": bank_before_settlement.get(
                        "exchange_credit_count"
                    ),
                },
                "settlement": {
                    "steps": settlement_steps,
                    "transfer_count": settled_transfer_count,
                    "transfers": settled_transfer_summary,
                    "bank_credit": settled_bank,
                    "order_detail": settled_detail,
                    "orders_summary": settled_summary,
                    "wallet_balance": settled_balance,
                    "wallet_task": settled_task,
                },
                "dns_query_delta_during_payment_separate_from_reachability": payment_dns_delta,
                "nginx_access_delta_during_payment": pay_nginx_delta,
                "dns_queries_and_public_reachability_measured_separately": bool(
                    payment_dns_ok and pay_nginx_ok
                ),
                "restriction_persisted": restriction_persisted,
                "baseline_probes": baseline_probes,
                "post_payment_probes": post_payment_probes,
                "refresh_assessment": "deferred_to_T18-T20_not_conflated",
            },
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
        }

    # ------------------------------------------------------- T06 hint gating
    @staticmethod
    def _t06_pay_semantics(pay: dict[str, object]) -> dict[str, object]:
        return {
            "pay_requests": pay.get("pay_requests"),
            "pay_statuses": pay.get("pay_statuses"),
            "pay_phase12_count": pay.get("pay_phase12_count"),
            "pay_phase14_count": pay.get("pay_phase14_count"),
            "pay_suspended_phase11_count": pay.get("pay_suspended_phase11_count"),
        }

    @staticmethod
    def _t06_claim_semantics(claim: dict[str, object]) -> dict[str, object]:
        return {
            "claim_requests": claim.get("claim_requests"),
            "claim_statuses": claim.get("claim_statuses"),
        }

    @staticmethod
    def _t06_status_delta(
        before: dict[str, object], after: dict[str, object], key: str
    ) -> dict[str, int]:
        b_raw = before.get(key)
        a_raw = after.get(key)
        b = b_raw if isinstance(b_raw, dict) else {}
        a = a_raw if isinstance(a_raw, dict) else {}
        return {
            str(code): int(a.get(code) or 0) - int(b.get(code) or 0)
            for code in sorted(set(b) | set(a))
        }

    @staticmethod
    def _t06_balance_matches(balance: dict[str, object], available: str) -> bool:
        return bool(
            balance.get("available") == available
            and balance.get("pending_incoming") == f"{TEST_CURRENCY}:0"
            and balance.get("pending_outgoing") == f"{TEST_CURRENCY}:0"
            and balance.get("scope_currency") == TEST_CURRENCY
            and balance.get("test_currency_balance_count") == 1
        )

    def _t06_set_network_hint(self, available: bool) -> dict[str, object]:
        if type(available) is not bool:
            raise LabError("T06 network hint must be a boolean")
        request_path = self.buyer_home / f"t06-hint-{str(available).lower()}.json"
        started = time.monotonic()
        try:
            self._write(
                request_path,
                json.dumps({"isNetworkAvailable": available}),
                mode=0o600,
            )
            os.chown(request_path, BUYER_UID, BUYER_UID)
            proc = self._wallet(
                "advanced",
                "api",
                "hintNetworkAvailability",
                f"@{request_path}",
                timeout=30,
            )
        finally:
            with contextlib.suppress(OSError):
                request_path.unlink()
        elapsed = round(time.monotonic() - started, 3)
        try:
            payload = json.loads(proc.stdout)
        except ValueError as exc:
            raise LabError(
                "wallet hintNetworkAvailability did not return JSON"
            ) from exc
        if not isinstance(payload, dict) or payload.get("type") != "response":
            raise LabError(
                "wallet hintNetworkAvailability did not return a response payload"
            )
        result = payload.get("result")
        if not isinstance(result, dict) or result != {}:
            raise LabError(
                "wallet hintNetworkAvailability did not return an empty result object"
            )
        operation = payload.get("operation")
        if operation != "hintNetworkAvailability":
            raise LabError(
                f"unexpected hintNetworkAvailability operation: {operation!r}"
            )
        if proc.returncode != 0:
            raise LabError(
                f"wallet hintNetworkAvailability exited rc={proc.returncode}"
            )
        return {
            "requested_is_network_available": available,
            "cli_exit_code": proc.returncode,
            "seconds": elapsed,
            "response_type": payload.get("type"),
            "operation": operation,
            "result": result,
        }

    def _t06_restricted_probe_batch(self, label: str) -> dict[str, object]:
        specs = self._build_probe_specs()["buyer"]
        lookup_hosts = [BANK_HOST, EXCHANGE_HOST, MERCHANT_HOST]
        nft_before = self._nft_chain_snapshot()
        nginx_before = self._nginx_config_counts()
        payload = self._run_actor_probes(
            "buyer", specs, lookup_hosts=lookup_hosts
        )
        probes = self._assert_probe_expectations(payload, "buyer")
        nft_after = self._nft_chain_snapshot()
        nginx_after = self._nginx_config_counts()
        rule_delta = self._rule_counter_delta(
            nft_before.get("rule_counters"), nft_after.get("rule_counters")
        )
        counter_delta = self._counter_delta(
            nft_before.get("counters"), nft_after.get("counters")
        )
        probe_by_name = {
            str(item.get("name")): item for item in probes if isinstance(item, dict)
        }
        merchant_probe = probe_by_name.get("merchant_https_ipv4") or {}
        before_text = self._nft_route_text_without_counter_values(
            str(nft_before.get("text") or "")
        )
        after_text = self._nft_route_text_without_counter_values(
            str(nft_after.get("text") or "")
        )
        exchange_unchanged = nginx_after.get(EXCHANGE_HOST, 0) == nginx_before.get(
            EXCHANGE_HOST, 0
        )
        bank_unchanged = nginx_after.get(BANK_HOST, 0) == nginx_before.get(
            BANK_HOST, 0
        )
        merchant_increased = nginx_after.get(MERCHANT_HOST, 0) > nginx_before.get(
            MERCHANT_HOST, 0
        )
        tls_ok = bool(
            merchant_probe.get("status") == "allowed"
            and merchant_probe.get("expected") == "allowed"
            and merchant_probe.get("http_status") == 200
            and merchant_probe.get("tls_verified") is True
            and merchant_probe.get("tls_verified_without_insecure_flags") is True
            and merchant_probe.get("response_json_currency") == TEST_CURRENCY
            and merchant_probe.get("address") == MERCHANT_IP
            and MERCHANT_IP
            in (merchant_probe.get("resolved_addresses") or [])
        )
        allow_delta = int(
            (rule_delta.get("buyer_allow_merchant_tls") or {}).get("packets_delta")
            or 0
        )
        drop_delta = int(
            (rule_delta.get("buyer_drop_all") or {}).get("packets_delta") or 0
        )
        ok = bool(
            nft_before.get("present") is True
            and nft_after.get("present") is True
            and before_text == after_text
            and f"skuid {BUYER_UID}" in before_text
            and f"ip daddr {MERCHANT_IP}" in before_text
            and "accept" in before_text
            and "drop" in before_text
            and f"skuid {SELLER_UID}" not in before_text
            and len(probes) == len(specs)
            and tls_ok
            and exchange_unchanged
            and bank_unchanged
            and merchant_increased
            and allow_delta >= 1
            and drop_delta >= 1
            and int(counter_delta.get("allow_packets_delta") or 0) >= 1
            and int(counter_delta.get("drop_packets_delta") or 0) >= 1
        )
        if not ok:
            raise LabError(
                f"T06 {label} restricted probe batch did not prove the "
                "merchant-only restricted route under valid TLS: "
                f"nft_present={nft_before.get('present')!r}/"
                f"{nft_after.get('present')!r} "
                f"before_text={before_text!r} after_text={after_text!r} "
                f"rule_delta={rule_delta!r} counter_delta={counter_delta!r} "
                f"nginx_before={nginx_before!r} nginx_after={nginx_after!r} "
                f"merchant_probe={merchant_probe!r} "
                f"probe_count={len(probes)}/{len(specs)}"
            )
        return {
            "label": label,
            "buyer_probes": probes,
            "buyer_probe_count": len(probes),
            "nft_table_present_before": True,
            "nft_table_present_after": True,
            "nft_rules_text_before": before_text,
            "nft_rules_text_after": after_text,
            "nft_rules_text_unchanged": True,
            "nft_rule_keys": sorted(
                (nft_before.get("rule_counters") or {}).keys()
                if isinstance(nft_before.get("rule_counters"), dict)
                else ()
            ),
            "nft_rule_counters_before": nft_before.get("rule_counters"),
            "nft_rule_counters_after": nft_after.get("rule_counters"),
            "nft_rule_counter_delta": rule_delta,
            "counter_delta": counter_delta,
            "nginx_config_counts": {
                "before": nginx_before,
                "after": nginx_after,
            },
            "merchant_https_probe": merchant_probe,
            "merchant_tls_verified_without_insecure_flags": True,
            "merchant_nginx_config_increased": True,
            "exchange_nginx_config_unchanged": True,
            "bank_nginx_config_unchanged": True,
            "buyer_probes_all_expectations_met": True,
            "ok": True,
        }

    def _t06_observe_pending_false(
        self,
        *,
        transaction_id: str,
        order_id: str,
        claim_before: dict[str, object],
        pay_before: dict[str, object],
        balance_before: dict[str, object],
        expected_orders_summary: dict[str, object],
    ) -> dict[str, object]:
        started = time.monotonic()
        deadline = started + T06_FALSE_HINT_OBSERVATION_SECONDS
        trace: list[dict[str, object]] = []
        last_sig: tuple[object, ...] | None = None
        sample_count = 0
        while True:
            state = self._wallet_transaction_state(transaction_id)
            task = self._wallet_task_snapshot(transaction_id)
            detail = self._merchant_order_final_evidence(order_id)
            claim = self._nginx_merchant_claim_stats()
            pay = self._merchant_pay_log_stats()
            raw_statuses = (
                pay.get("pay_statuses") if isinstance(pay.get("pay_statuses"), dict) else {}
            )
            error = task.get("last_error")
            error_present = error.get("present") if isinstance(error, dict) else None
            sig = (
                state.get("major"),
                state.get("minor"),
                state.get("has_order_info"),
                state.get("has_contract_terms"),
                task.get("task_present"),
                task.get("matching_task_count"),
                task.get("retry_counter"),
                error_present,
                detail.get("order_status"),
                detail.get("last_payment_present"),
                detail.get("deposit_total"),
                detail.get("wired"),
                detail.get("refunded"),
                claim.get("claim_requests"),
                pay.get("pay_requests"),
                tuple(sorted((str(k), int(v)) for k, v in raw_statuses.items())),
            )
            if sig != last_sig:
                trace.append(
                    {
                        "elapsed_seconds": round(time.monotonic() - started, 3),
                        "wallet_major": state.get("major"),
                        "wallet_minor": state.get("minor"),
                        "task_present": task.get("task_present"),
                        "retry_counter": task.get("retry_counter"),
                        "last_error_present": error_present,
                        "claim_requests": claim.get("claim_requests"),
                        "merchant_order_status": detail.get("order_status"),
                        "pay_requests": pay.get("pay_requests"),
                        "pay_statuses": {
                            str(k): int(v) for k, v in sorted(raw_statuses.items())
                        },
                    }
                )
                last_sig = sig
            sample_count += 1
            if state.get("major") != "pending" or state.get("minor") != "claim-proposal":
                raise LabError(
                    "T06 false-hint pending transaction left pending/claim-proposal: "
                    f"{state!r}"
                )
            if (
                state.get("has_order_info") is not False
                or state.get("has_contract_terms") is not False
            ):
                raise LabError(
                    f"T06 false-hint transaction unexpectedly holds order/contract data: {state!r}"
                )
            if (
                task.get("task_present") is not True
                or task.get("matching_task_count") != 1
                or task.get("retry_counter") != 0
                or not isinstance(error, dict)
                or error.get("present") is not False
            ):
                raise LabError(
                    f"T06 false-hint pending task is not the expected errored-free network-wait task: {task!r}"
                )
            if (
                detail.get("order_status") != "unpaid"
                or detail.get("completed_payment_absent") is not True
                or detail.get("last_payment_present") is not False
                or detail.get("deposit_total") != f"{TEST_CURRENCY}:0"
                or detail.get("wired") is not False
                or detail.get("refunded") is not False
            ):
                raise LabError(
                    f"T06 false-hint merchant order observably changed: {detail!r}"
                )
            if int(claim.get("claim_requests") or 0) != int(
                claim_before.get("claim_requests") or 0
            ):
                raise LabError(
                    f"T06 false-hint observed a claim request: {claim!r}"
                )
            if int(pay.get("pay_requests") or 0) != int(
                pay_before.get("pay_requests") or 0
            ):
                raise LabError(
                    f"T06 false-hint observed a pay request: {pay!r}"
                )
            if any(
                int(raw_statuses.get(code) or 0)
                != int((pay_before.get("pay_statuses") or {}).get(code) or 0)
                for code in set(raw_statuses) | set(pay_before.get("pay_statuses") or {})
            ):
                raise LabError(
                    f"T06 false-hint observed a pay status change: {pay!r}"
                )
            if time.monotonic() >= deadline:
                break
            time.sleep(0.5)
        observation_seconds = round(time.monotonic() - started, 3)
        state_after = self._wallet_transaction_state(transaction_id)
        task_after = self._wallet_task_snapshot(transaction_id)
        detail_after = self._merchant_order_final_evidence(order_id)
        db = self._wallet_db_claim_evidence_snapshot(order_id)
        balance_after = self._wallet_balance()
        claim_after = self._nginx_merchant_claim_stats()
        pay_after = self._merchant_pay_log_stats()
        orders_after = self._merchant_private_orders_summary()
        claim_delta = int(claim_after.get("claim_requests") or 0) - int(
            claim_before.get("claim_requests") or 0
        )
        claim_status_delta = self._t06_status_delta(
            claim_before, claim_after, "claim_statuses"
        )
        pay_delta = self._merchant_pay_log_delta(pay_before, pay_after)
        db_error = db.get("retry_last_error")
        ok = bool(
            observation_seconds >= T06_FALSE_HINT_OBSERVATION_SECONDS
            and observation_seconds
            <= T06_FALSE_HINT_OBSERVATION_SECONDS + 10.0
            and sample_count >= 2
            and state_after.get("major") == "pending"
            and state_after.get("minor") == "claim-proposal"
            and state_after.get("has_order_info") is False
            and state_after.get("has_contract_terms") is False
            and task_after.get("task_present") is True
            and task_after.get("matching_task_count") == 1
            and task_after.get("retry_counter") == 0
            and isinstance(task_after.get("last_error"), dict)
            and task_after["last_error"].get("present") is False
            and db.get("status_pending_downloading_proposal") is True
            and db.get("purchase_status") == 0x01000000
            and db.get("status_name") == "PendingDownloadingProposal"
            and db.get("status_pending_paying") is False
            and db.get("status_done") is False
            and db.get("merchant_pay_sig_present") is False
            and db.get("timestamp_successful_pay_present") is False
            and db.get("download_present") is False
            and db.get("retry_counter") == 0
            and isinstance(db_error, dict)
            and db_error.get("present") is False
            and db.get("abort_reason_present") is False
            and db.get("fail_reason_present") is False
            and self._t06_balance_matches(
                balance_after, f"{TEST_CURRENCY}:{T06_PREFUND_AMOUNT}"
            )
            and balance_after == balance_before
            and detail_after.get("order_status") == "unpaid"
            and detail_after.get("completed_payment_absent") is True
            and detail_after.get("deposit_total") == f"{TEST_CURRENCY}:0"
            and detail_after.get("last_payment_present") is False
            and detail_after.get("wired") is False
            and detail_after.get("refunded") is False
            and orders_after == expected_orders_summary
            and claim_delta == 0
            and all(delta == 0 for delta in claim_status_delta.values())
            and pay_delta.get("pay_requests_delta") == 0
            and pay_delta.get("status_200_delta") == 0
            and pay_delta.get("status_504_delta") == 0
            and all(
                delta == 0
                for delta in (pay_delta.get("pay_statuses_delta") or {}).values()
            )
        )
        if not ok:
            raise LabError(
                "T06 false-hint pending observation did not prove no claim/pay "
                f"was initiated: state={state_after!r} task={task_after!r} "
                f"db={db!r} balance={balance_after!r} detail={detail_after!r} "
                f"claim_delta={claim_delta} pay_delta={pay_delta!r} "
                f"orders={orders_after!r}"
            )
        return {
            "bounded": True,
            "max_wait_seconds": T06_FALSE_HINT_OBSERVATION_SECONDS,
            "observation_seconds": observation_seconds,
            "deadline_hit": False,
            "sample_count": sample_count,
            "state_trace": trace,
            "wallet_transaction_state": state_after,
            "wallet_task": task_after,
            "wallet_db": db,
            "merchant_order": detail_after,
            "merchant_orders_summary": orders_after,
            "wallet_balance_before": balance_before,
            "wallet_balance_after": balance_after,
            "claim_stats_before": claim_before,
            "claim_stats_after": claim_after,
            "claim_requests_delta": claim_delta,
            "claim_statuses_delta": claim_status_delta,
            "pay_log_before": pay_before,
            "pay_log_after": pay_after,
            "pay_log_delta": pay_delta,
            "claim_initiated": False,
            "payment_initiated": False,
            "ok": True,
        }

    def _t06_wait_dialog_proposed(
        self,
        *,
        transaction_id: str,
        order_id: str,
        label: str,
        max_wait: float,
    ) -> dict[str, object]:
        started = time.monotonic()
        deadline = started + max_wait
        trace: list[dict[str, object]] = []
        last_sig: tuple[object, ...] | None = None
        state: dict[str, object] = {}
        detail: dict[str, object] = {}
        while True:
            state = self._wallet_transaction_state(transaction_id)
            detail = self._merchant_order_final_evidence(order_id)
            major = state.get("major")
            sig = (
                major,
                state.get("minor"),
                state.get("has_order_info"),
                state.get("has_contract_terms"),
                detail.get("order_status"),
                detail.get("last_payment_present"),
                detail.get("deposit_total"),
                detail.get("wired"),
            )
            if sig != last_sig:
                trace.append(
                    {
                        "elapsed_seconds": round(time.monotonic() - started, 3),
                        "wallet_major": major,
                        "wallet_minor": state.get("minor"),
                        "has_order_info": state.get("has_order_info"),
                        "has_contract_terms": state.get("has_contract_terms"),
                        "merchant_order_status": detail.get("order_status"),
                        "last_payment_present": detail.get("last_payment_present"),
                        "deposit_total": detail.get("deposit_total"),
                        "wired": detail.get("wired"),
                    }
                )
                last_sig = sig
            if major in {"failed", "aborted", "expired"}:
                raise LabError(
                    f"T06 {label} wallet transaction ended in {major!r} before claiming"
                )
            if major == "done":
                raise LabError(
                    f"T06 {label} completed payment without explicit confirmPay"
                )
            if (
                detail.get("order_status") == "paid"
                or detail.get("last_payment_present") is True
                or detail.get("deposit_total")
                not in (f"{TEST_CURRENCY}:0", "")
                or detail.get("wired") is True
            ):
                raise LabError(
                    f"T06 {label} observed premature payment/settlement before confirmPay"
                )
            if major == "dialog" and state.get("minor") == "proposed":
                break
            if time.monotonic() >= deadline:
                raise LabError(
                    f"T06 {label} did not claim to dialog/proposed within "
                    f"{max_wait:g}s: state={state!r} detail={detail!r}"
                )
            time.sleep(0.25)
        observation_seconds = round(time.monotonic() - started, 3)
        if observation_seconds > max_wait + 5.0:
            raise LabError(f"T06 {label} claim observation exceeded time bound")
        return {
            "bounded": True,
            "max_wait_seconds": max_wait,
            "observation_seconds": observation_seconds,
            "deadline_hit": False,
            "completed_within_bound": True,
            "state_trace": trace,
            "wallet_transaction_state": state,
            "wallet_task": self._wallet_task_snapshot(transaction_id),
            "merchant_order": detail,
        }

    def _t06_observe_no_autopay(
        self,
        *,
        transaction_id: str,
        order_id: str,
        label: str,
        wait_seconds: float,
        claim_before: dict[str, object],
        pay_before: dict[str, object],
        expected_balance: str,
        expected_claim_requests: int,
        expected_pay_requests: int,
        expected_orders_summary: dict[str, object],
    ) -> dict[str, object]:
        started = time.monotonic()
        deadline = started + wait_seconds
        trace: list[dict[str, object]] = []
        last_sig: tuple[object, ...] | None = None
        sample_count = 0
        while True:
            state = self._wallet_transaction_state(transaction_id)
            detail = self._merchant_order_final_evidence(order_id)
            claim = self._nginx_merchant_claim_stats()
            pay = self._merchant_pay_log_stats()
            raw_statuses = (
                pay.get("pay_statuses") if isinstance(pay.get("pay_statuses"), dict) else {}
            )
            sig = (
                state.get("major"),
                state.get("minor"),
                state.get("has_order_info"),
                state.get("has_contract_terms"),
                detail.get("order_status"),
                detail.get("last_payment_present"),
                detail.get("deposit_total"),
                detail.get("wired"),
                claim.get("claim_requests"),
                pay.get("pay_requests"),
                tuple(sorted((str(k), int(v)) for k, v in raw_statuses.items())),
            )
            if sig != last_sig:
                trace.append(
                    {
                        "elapsed_seconds": round(time.monotonic() - started, 3),
                        "wallet_major": state.get("major"),
                        "wallet_minor": state.get("minor"),
                        "has_order_info": state.get("has_order_info"),
                        "has_contract_terms": state.get("has_contract_terms"),
                        "merchant_order_status": detail.get("order_status"),
                        "last_payment_present": detail.get("last_payment_present"),
                        "deposit_total": detail.get("deposit_total"),
                        "wired": detail.get("wired"),
                        "claim_requests": claim.get("claim_requests"),
                        "pay_requests": pay.get("pay_requests"),
                        "pay_statuses": {
                            str(k): int(v) for k, v in sorted(raw_statuses.items())
                        },
                    }
                )
                last_sig = sig
            sample_count += 1
            if not (
                state.get("major") == "dialog"
                and state.get("minor") == "proposed"
                and state.get("has_order_info") is True
                and state.get("has_contract_terms") is False
            ):
                raise LabError(
                    f"T06 {label} proposal did not remain dialog/proposed without auto-pay: {state!r}"
                )
            if not (
                detail.get("order_status") == "claimed"
                and detail.get("completed_payment_absent") is True
                and detail.get("last_payment_present") is False
                and detail.get("deposit_total") == f"{TEST_CURRENCY}:0"
                and detail.get("wired") is False
                and detail.get("refunded") is False
            ):
                raise LabError(
                    f"T06 {label} merchant order changed during no-auto-pay observation: {detail!r}"
                )
            if int(claim.get("claim_requests") or 0) != expected_claim_requests:
                raise LabError(
                    f"T06 {label} observed an unexpected extra claim: {claim!r}"
                )
            if int(pay.get("pay_requests") or 0) != expected_pay_requests:
                raise LabError(
                    f"T06 {label} observed a pay request without explicit confirmPay: {pay!r}"
                )
            expected_before = (
                pay_before.get("pay_statuses")
                if isinstance(pay_before.get("pay_statuses"), dict)
                else {}
            )
            if any(
                int(raw_statuses.get(code) or 0)
                != int(expected_before.get(code) or 0)
                for code in set(raw_statuses) | set(expected_before)
            ):
                raise LabError(
                    f"T06 {label} observed a pay status change without explicit confirmPay: {pay!r}"
                )
            if time.monotonic() >= deadline and sample_count >= 2:
                break
            time.sleep(0.5)
        observation_seconds = round(time.monotonic() - started, 3)
        state_after = self._wallet_transaction_state(transaction_id)
        task = self._wallet_task_snapshot(transaction_id)
        db = self._wallet_db_claim_evidence_snapshot(order_id)
        balance = self._wallet_balance()
        claim_after = self._nginx_merchant_claim_stats()
        pay_after = self._merchant_pay_log_stats()
        detail_after = self._merchant_order_final_evidence(order_id)
        orders = self._merchant_private_orders_summary()
        claim_status_delta = self._t06_status_delta(
            claim_before, claim_after, "claim_statuses"
        )
        pay_delta = self._merchant_pay_log_delta(pay_before, pay_after)
        db_error = db.get("retry_last_error")
        ok = bool(
            observation_seconds >= wait_seconds
            and observation_seconds <= wait_seconds + 10.0
            and sample_count >= 2
            and state_after.get("major") == "dialog"
            and state_after.get("minor") == "proposed"
            and state_after.get("has_order_info") is True
            and state_after.get("has_contract_terms") is False
            and detail_after.get("order_status") == "claimed"
            and detail_after.get("completed_payment_absent") is True
            and detail_after.get("last_payment_present") is False
            and detail_after.get("deposit_total") == f"{TEST_CURRENCY}:0"
            and detail_after.get("wired") is False
            and detail_after.get("refunded") is False
            and self._t06_balance_matches(balance, expected_balance)
            and db.get("status_name") == "DialogProposed"
            and db.get("purchase_status") == 0x01010000
            and db.get("status_pending_downloading_proposal") is False
            and db.get("status_pending_paying") is False
            and db.get("status_done") is False
            and db.get("download_present") is True
            and db.get("merchant_pay_sig_present") is False
            and db.get("timestamp_successful_pay_present") is False
            and isinstance(db_error, dict)
            and db_error.get("present") is False
            and db.get("abort_reason_present") is False
            and db.get("fail_reason_present") is False
            and isinstance(task.get("last_error"), dict)
            and task["last_error"].get("present") is False
            and int(claim_after.get("claim_requests") or 0)
            == expected_claim_requests
            and all(delta == 0 for delta in claim_status_delta.values())
            and pay_delta.get("pay_requests_delta") == 0
            and pay_delta.get("status_200_delta") == 0
            and pay_delta.get("status_504_delta") == 0
            and all(
                delta == 0
                for delta in (pay_delta.get("pay_statuses_delta") or {}).values()
            )
            and orders == expected_orders_summary
        )
        if not ok:
            raise LabError(
                f"T06 {label} proposal auto-pay/state observation failed: "
                f"observation_seconds={observation_seconds} "
                f"sample_count={sample_count} task={task!r} "
                f"state={state_after!r} detail={detail_after!r} db={db!r} "
                f"balance={balance!r} claim_delta={claim_status_delta!r} "
                f"pay_delta={pay_delta!r} orders={orders!r}"
            )
        return {
            "bounded": True,
            "wait_seconds": wait_seconds,
            "observation_seconds": observation_seconds,
            "deadline_hit": False,
            "sample_count": sample_count,
            "state_trace": trace,
            "wallet_transaction_state": state_after,
            "wallet_task": task,
            "wallet_db": db,
            "merchant_order": detail_after,
            "merchant_orders_summary": orders,
            "wallet_balance": balance,
            "claim_stats_before": claim_before,
            "claim_stats_after": claim_after,
            "claim_requests_delta": 0,
            "claim_statuses_delta": claim_status_delta,
            "pay_log_before": pay_before,
            "pay_log_after": pay_after,
            "pay_log_delta": pay_delta,
            "payment_initiated": False,
            "ok": True,
        }

    @staticmethod
    def _t06_claim_evidence_ok(
        wait: dict[str, object],
        order_detail: dict[str, object],
        db: dict[str, object],
        claim_delta: int,
        claim_status_delta: dict[str, int],
    ) -> bool:
        state = wait.get("wallet_transaction_state")
        state_dict = state if isinstance(state, dict) else {}
        db_error = db.get("retry_last_error")
        return bool(
            wait.get("completed_within_bound") is True
            and wait.get("deadline_hit") is False
            and state_dict.get("major") == "dialog"
            and state_dict.get("minor") == "proposed"
            and state_dict.get("has_order_info") is True
            and state_dict.get("has_contract_terms") is False
            and order_detail.get("order_status") == "claimed"
            and order_detail.get("completed_payment_absent") is True
            and order_detail.get("deposit_total") == f"{TEST_CURRENCY}:0"
            and order_detail.get("last_payment_present") is False
            and order_detail.get("wired") is False
            and order_detail.get("refunded") is False
            and db.get("status_name") == "DialogProposed"
            and db.get("purchase_status") == 0x01010000
            and db.get("status_pending_downloading_proposal") is False
            and db.get("status_pending_paying") is False
            and db.get("status_done") is False
            and db.get("download_present") is True
            and db.get("merchant_pay_sig_present") is False
            and db.get("timestamp_successful_pay_present") is False
            and isinstance(db_error, dict)
            and db_error.get("present") is False
            and db.get("abort_reason_present") is False
            and db.get("fail_reason_present") is False
            and claim_delta == 1
            and claim_status_delta.get("200", 0) == 1
            and all(
                delta == 0
                for code, delta in claim_status_delta.items()
                if code != "200"
            )
        )

    def _t06_confirm_pay(
        self, *, transaction_id: str, order_id: str, label: str
    ) -> dict[str, object]:
        request_path = self.buyer_home / f"t06-{label}-confirm.json"
        log_path = self.root / f"wallet-t06-confirm-{label}.log"
        self._write(
            request_path, json.dumps({"transactionId": transaction_id}), mode=0o600
        )
        os.chown(request_path, BUYER_UID, BUYER_UID)
        log_handle = log_path.open("w")
        log_path.chmod(0o600)
        self._log_handles.append(log_handle)
        started = time.monotonic()
        deadline = started + T06_CONFIRM_PAY_MAX_WAIT_SECONDS
        proc = subprocess.Popen(
            self._actor_command(
                BUYER_UID,
                [
                    "taler-wallet-cli",
                    f"--wallet-connection={self.wallet_sock}",
                    "advanced",
                    "api",
                    "confirmPay",
                    f"@{request_path}",
                ],
            ),
            stdout=log_handle,
            stderr=subprocess.STDOUT,
            text=True,
            env=self.wallet_env,
            start_new_session=True,
        )
        self.procs.append((f"wallet-t06-confirm-{label}", proc, str(log_path)))
        deadline_hit = False
        last_sig: tuple[object, ...] | None = None
        trace: list[dict[str, object]] = []
        while True:
            state = self._wallet_transaction_state(transaction_id)
            detail = self._merchant_order_final_evidence(order_id)
            sig = (
                state.get("major"),
                state.get("minor"),
                detail.get("order_status"),
                detail.get("last_payment_present"),
                detail.get("deposit_total"),
                detail.get("wired"),
            )
            if sig != last_sig:
                trace.append(
                    {
                        "elapsed_seconds": round(time.monotonic() - started, 3),
                        "wallet_major": state.get("major"),
                        "wallet_minor": state.get("minor"),
                        "merchant_order_status": detail.get("order_status"),
                        "last_payment_present": detail.get("last_payment_present"),
                        "deposit_total": detail.get("deposit_total"),
                        "wired": detail.get("wired"),
                    }
                )
                last_sig = sig
            if proc.poll() is not None:
                break
            if time.monotonic() >= deadline:
                deadline_hit = True
                break
            time.sleep(0.25)
        termination: dict[str, object] = {}
        if proc.poll() is None:
            termination = self._terminate_popen(proc, timeout=2.0)
        observation_seconds = round(time.monotonic() - started, 3)
        with contextlib.suppress(OSError):
            request_path.unlink()
        try:
            text = log_path.read_text(errors="replace")
        except OSError:
            text = ""
        parsed = self._parse_confirm_pay_output(text)
        cli_exit_code = proc.poll()
        exit_observed = (
            cli_exit_code is not None and not deadline_hit and not termination
        )
        parsed.update(
            {
                "cli_exit_code": cli_exit_code,
                "cli_exit_observed": exit_observed,
                "deadline_hit": deadline_hit,
                "termination": termination,
                "seconds": observation_seconds,
                "bounded": bool(not deadline_hit and not termination),
                "max_wait_seconds": T06_CONFIRM_PAY_MAX_WAIT_SECONDS,
                "state_trace": trace,
            }
        )
        if not (
            parsed.get("bounded") is True
            and parsed.get("cli_exit_code") == 0
            and parsed.get("response_present") is True
            and parsed.get("response_type") == "response"
            and parsed.get("result_type") == "done"
            and parsed.get("last_error_code") is None
            and parsed.get("merchant_error_code") is None
        ):
            raise LabError(
                f"T06 {label} confirmPay did not return a successful done response: {parsed!r}"
            )
        return parsed

    def _t06_capture_payment(
        self,
        *,
        label: str,
        transaction_id: str,
        order_id: str,
        confirm: dict[str, object],
        pay_before: dict[str, object],
        claim_before: dict[str, object],
        expected_balance: str,
        expected_pay_200: int,
        expected_claim_requests: int,
    ) -> dict[str, object]:
        completion = self._t05_wait_order_paid(
            transaction_id=transaction_id, order_id=order_id, label=f"t06-{label}"
        )
        receipt = self._t05_payment_receipt(transaction_id, order_id)
        tx_state = self._wallet_transaction_state(transaction_id)
        detail = self._merchant_order_final_evidence(order_id)
        db = self._wallet_db_claim_evidence_snapshot(order_id)
        balance = self._wallet_balance()
        pay_after = self._merchant_pay_log_stats()
        claim_after = self._nginx_merchant_claim_stats()
        raw_statuses = (
            pay_after.get("pay_statuses")
            if isinstance(pay_after.get("pay_statuses"), dict)
            else {}
        )
        pay_delta = self._merchant_pay_log_delta(pay_before, pay_after)
        claim_delta = int(claim_after.get("claim_requests") or 0) - int(
            claim_before.get("claim_requests") or 0
        )
        claim_status_delta = self._t06_status_delta(
            claim_before, claim_after, "claim_statuses"
        )
        wallet_payment = receipt.get("wallet_payment")
        wallet_payment_dict = (
            wallet_payment if isinstance(wallet_payment, dict) else {}
        )
        ok = bool(
            completion.get("completed_within_bound") is True
            and completion.get("deadline_hit") is False
            and tx_state.get("type") == "payment"
            and tx_state.get("major") == "done"
            and tx_state.get("minor") is None
            and tx_state.get("has_order_info") is True
            and receipt.get("receipt_verified") is True
            and wallet_payment_dict.get("completed_payment_tx_count") == 1
            and detail.get("order_status") == "paid"
            and detail.get("last_payment_present") is True
            and detail.get("deposit_total") == f"{TEST_CURRENCY}:0"
            and detail.get("wired") is False
            and detail.get("refunded") is False
            and detail.get("completed_payment_absent") is False
            and db.get("status_done") is True
            and db.get("purchase_status") == 0x05000000
            and db.get("status_name") == "Done"
            and db.get("merchant_pay_sig_present") is True
            and db.get("timestamp_successful_pay_present") is True
            and db.get("download_present") is True
            and db.get("retry_row_present") is False
            and self._t06_balance_matches(balance, expected_balance)
            and pay_delta.get("pay_requests_delta") == 1
            and pay_delta.get("status_200_delta") == 1
            and pay_delta.get("status_504_delta") == 0
            and int(raw_statuses.get("200") or 0) == expected_pay_200
            and claim_delta == 0
            and all(delta == 0 for delta in claim_status_delta.values())
            and int(claim_after.get("claim_requests") or 0)
            == expected_claim_requests
        )
        if not ok:
            raise LabError(
                f"T06 {label} payment evidence checks failed: completion={completion!r} "
                f"receipt_verified={receipt.get('receipt_verified')!r} "
                f"tx_state={tx_state!r} detail={detail!r} db={db!r} "
                f"balance={balance!r} pay_delta={pay_delta!r} "
                f"claim_delta={claim_delta}"
            )
        return {
            "confirm_pay": confirm,
            "completion": completion,
            "payment_evidence": receipt,
            "wallet_transaction_state": tx_state,
            "wallet_db": db,
            "merchant_order": detail,
            "wallet_balance": balance,
            "claim_stats_before": claim_before,
            "claim_stats_after": claim_after,
            "claim_requests_delta": claim_delta,
            "claim_statuses_delta": claim_status_delta,
            "pay_log_before": pay_before,
            "pay_log_after": pay_after,
            "pay_log_delta": pay_delta,
            "claim_initiated": False,
            "payment_initiated": True,
            "ok": True,
        }

    def _t06_wait_refresh_observation(
        self, *, expected_refresh_transactions: int = 2
    ) -> dict[str, object]:
        started = time.monotonic()
        deadline = started + T06_REFRESH_OBSERVATION_MAX_WAIT_SECONDS
        observation: dict[str, object] = {}
        while True:
            observation = self._t05_wallet_refresh_observation()
            if (
                observation.get("refresh_transaction_count")
                == expected_refresh_transactions
            ):
                break
            if time.monotonic() >= deadline:
                raise LabError(
                    "T06 refresh observation did not record "
                    f"{expected_refresh_transactions} refresh transactions within "
                    f"{T06_REFRESH_OBSERVATION_MAX_WAIT_SECONDS:g}s: {observation!r}"
                )
            time.sleep(0.5)
        tx_types = observation.get("wallet_transaction_types")
        entries = (
            [
                entry
                for entry in tx_types
                if isinstance(entry, dict) and entry.get("type") == "refresh"
            ]
            if isinstance(tx_types, list)
            else []
        )
        done_count = sum(1 for entry in entries if entry.get("major") == "done")
        pending_count = sum(
            1 for entry in entries if entry.get("major") in {"pending", "suspended"}
        )
        balance = observation.get("balance")
        balance_dict = balance if isinstance(balance, dict) else {}
        pending_refresh_present = pending_count > 0 or (
            balance_dict.get("pending_incoming") != f"{TEST_CURRENCY}:0"
            or balance_dict.get("pending_outgoing") != f"{TEST_CURRENCY}:0"
        )
        ok = bool(
            observation.get("refresh_transactions") == entries
            and observation.get("refresh_transaction_count") == len(entries)
            and observation.get("refresh_transaction_count")
            == expected_refresh_transactions
            and observation.get("refresh_attempted") is True
            and observation.get("refresh_done_count") == done_count
            and observation.get("refresh_pending_count") == pending_count
            and observation.get("pending_refresh_present")
            is pending_refresh_present
            and observation.get("checked_separately_from_payment") is True
            and observation.get("conflated_with_payment") is False
            and observation.get("deferred_refresh_scope") == "T18-T20"
            and sum(
                1
                for entry in tx_types
                if isinstance(entry, dict)
                and entry.get("type") == "withdrawal"
                and entry.get("major") == "done"
            )
            == 1
            and sum(
                1
                for entry in tx_types
                if isinstance(entry, dict)
                and entry.get("type") == "payment"
                and entry.get("major") == "done"
            )
            == 2
            and self._t06_balance_matches(balance_dict, f"{TEST_CURRENCY}:2")
        )
        if not ok:
            raise LabError(
                f"T06 refresh observation is inconsistent or conflates refresh with payment: {observation!r}"
            )
        observation = dict(observation)
        observation["ok"] = True
        observation["observation_seconds"] = round(time.monotonic() - started, 3)
        return observation

    def run_network_hint_gating(
        self,
        *,
        wallet: dict[str, Any],
        restriction: dict[str, object],
    ) -> dict[str, object]:
        expected_initial = f"{TEST_CURRENCY}:{T06_PREFUND_AMOUNT}"
        if wallet.get("balance_available") != expected_initial:
            raise LabError(
                "T06 wallet was not prefunded to TESTKUDOS:4 before restriction: "
                f"{wallet.get('balance_available')!r}"
            )
        required_restriction_flags = (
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
        restriction_flags = (
            restriction.get("flags")
            if isinstance(restriction.get("flags"), dict)
            else {}
        )
        restriction_ok = bool(
            restriction.get("ok") is True
            and all(
                restriction_flags.get(flag) is True
                for flag in required_restriction_flags
            )
        )
        if not restriction_ok:
            raise LabError(
                "T06 restriction phase did not prove the buyer merchant-only route"
            )

        timeline: list[dict[str, object]] = []
        origin = time.monotonic()

        def event(phase: str, name: str, **fields: object) -> None:
            timeline.append(
                {
                    "elapsed_seconds": round(time.monotonic() - origin, 3),
                    "phase": phase,
                    "event": name,
                    **fields,
                }
            )

        initial_nft = self._nft_chain_snapshot()
        initial_nft_text = self._nft_route_text_without_counter_values(
            str(initial_nft.get("text") or "")
        )
        initial_balance = self._wallet_balance()
        initial_orders = self._merchant_private_orders_summary()
        claim_initial = self._nginx_merchant_claim_stats()
        pay_initial = self._merchant_pay_log_stats()
        transfer_initial, _ = self._merchant_wire_transfers()
        bank_initial = self._bank_credit_history()
        prefund_ok = bool(
            self._t06_balance_matches(initial_balance, expected_initial)
            and wallet.get("withdraw_exit_code") == 0
            and wallet.get("withdrawal_tx_count") == 1
            and restriction_flags.get("prefund_completed_before_restriction")
            is True
        )
        if not prefund_ok:
            raise LabError(
                f"T06 prefund balance/restriction evidence failed: {initial_balance!r}"
            )
        if (
            initial_orders.get("order_count") != 0
            or int(claim_initial.get("claim_requests") or 0) != 0
            or int(pay_initial.get("pay_requests") or 0) != 0
            or transfer_initial != 0
            or bank_initial.get("exchange_credit_count") != 0
        ):
            raise LabError(
                "T06 lab did not start from a clean zero-order/no-claim/no-pay/"
                f"no-transfer/no-bank-credit baseline: orders={initial_orders!r} "
                f"claim={claim_initial!r} pay={pay_initial!r} "
                f"transfers={transfer_initial} bank={bank_initial!r}"
            )
        event(
            "prefund",
            "prefund_four_before_buyer_restriction",
            balance_available=initial_balance.get("available"),
            pending_incoming=initial_balance.get("pending_incoming"),
            pending_outgoing=initial_balance.get("pending_outgoing"),
            nft_rules_present=initial_nft.get("present") is True,
        )

        # Phase 1: hint false with the same merchant-only buyer restriction.
        hint_false = self._t06_set_network_hint(False)
        event(
            "false_hint",
            "hint_set_false_confirmed_by_wallet_api",
            cli_exit_code=hint_false.get("cli_exit_code"),
            response_type=hint_false.get("response_type"),
            operation=hint_false.get("operation"),
            requested_is_network_available=False,
        )
        false_probes = self._t06_restricted_probe_batch("false_hint")
        event(
            "false_hint",
            "false_hint_restricted_routes_active_probes_passed",
            buyer_probe_count=false_probes.get("buyer_probe_count"),
            merchant_tls_verified_without_insecure_flags=True,
            exchange_nginx_config_unchanged=True,
            bank_nginx_config_unchanged=True,
        )
        order_a = self._create_t03_order()
        oid_a = str(order_a["order_id"])
        pay_uri_a = str(order_a["pay_uri"])
        if order_a.get("initial_order_status") != "unpaid":
            raise LabError(
                f"T06 order A was not created unpaid: {order_a.get('initial_order_status')!r}"
            )
        order_a_created = {
            "order_create_http_status": order_a["order_create_http_status"],
            "initial_order_status": order_a["initial_order_status"],
            "order_detail_unauthorized_status": order_a[
                "order_detail_unauthorized_status"
            ],
            "order_amount": order_a["order_amount"],
            "entitlement_bytes": order_a["entitlement_bytes"],
            "product": order_a["product"],
        }
        claim_before_a = self._nginx_merchant_claim_stats()
        pay_before_a = self._merchant_pay_log_stats()
        event(
            "false_hint",
            "false_hint_order_created",
            order_create_http_status=order_a_created["order_create_http_status"],
            initial_order_status=order_a_created["initial_order_status"],
        )
        prep_a = self._wallet_prepare_claim(pay_uri_a, "t06-a")
        tx_a = str(prep_a["transaction_id"])
        if prep_a.get("cli_exit_code") != 0:
            raise LabError(f"T06 order A preparePayForUriV2 failed: {prep_a!r}")
        prep_a_summary = {
            "cli_exit_code": prep_a["cli_exit_code"],
            "prepare_seconds": prep_a["prepare_seconds"],
            "transaction_present": tx_a.startswith("txn:payment:"),
        }
        event(
            "false_hint",
            "false_hint_prepare_pay_created_pending_transaction",
            cli_exit_code=prep_a_summary["cli_exit_code"],
            prepare_seconds=prep_a_summary["prepare_seconds"],
        )
        false_obs = self._t06_observe_pending_false(
            transaction_id=tx_a,
            order_id=oid_a,
            claim_before=claim_before_a,
            pay_before=pay_before_a,
            balance_before=initial_balance,
            expected_orders_summary={
                "order_count": 1,
                "order_status_counts": {"unpaid": 1},
                "paid_order_count": 0,
                "claimed_order_count": 0,
                "list_paid_flag_counts": {"false": 1},
            },
        )
        event(
            "false_hint",
            "false_hint_bounded_observation_no_claim_or_pay",
            observation_seconds=false_obs.get("observation_seconds"),
            claim_requests_delta=0,
            pay_requests_delta=0,
            wallet_major="pending",
            wallet_minor="claim-proposal",
            retry_counter=0,
        )

        # Phase 2: restore hint true on the SAME pending transaction.
        hint_true = self._t06_set_network_hint(True)
        if hint_true.get("requested_is_network_available") is not True:
            raise LabError("T06 hint restore did not request true")
        claim_before_restore = self._nginx_merchant_claim_stats()
        pay_before_restore = self._merchant_pay_log_stats()
        restore_wait = self._t06_wait_dialog_proposed(
            transaction_id=tx_a,
            order_id=oid_a,
            label="same_pending_restore",
            max_wait=T06_RESTORE_CLAIM_MAX_WAIT_SECONDS,
        )
        claim_after_restore = self._wait_merchant_claim_increase(
            claim_before_restore, timeout=5.0
        )
        restore_claim_delta = int(
            claim_after_restore.get("claim_requests") or 0
        ) - int(claim_before_restore.get("claim_requests") or 0)
        restore_claim_status_delta = self._t06_status_delta(
            claim_before_restore, claim_after_restore, "claim_statuses"
        )
        same_transaction_used = bool(
            tx_a.startswith("txn:payment:")
            and self._wallet_transaction_order_matches(tx_a, oid_a)
        )
        event(
            "restore_hint",
            "hint_restored_true_same_pending_transaction_claimed",
            cli_exit_code=hint_true.get("cli_exit_code"),
            same_transaction_used=same_transaction_used,
            same_order_used=True,
            claim_requests_delta=restore_claim_delta,
            claim_status_delta_200=restore_claim_status_delta.get("200", 0),
            wallet_major="dialog",
            wallet_minor="proposed",
        )
        restore_no_autopay = self._t06_observe_no_autopay(
            transaction_id=tx_a,
            order_id=oid_a,
            label="same_pending_restore",
            wait_seconds=T06_NO_AUTOPAY_OBSERVATION_SECONDS,
            claim_before=claim_after_restore,
            pay_before=pay_before_restore,
            expected_balance=expected_initial,
            expected_claim_requests=int(
                claim_after_restore.get("claim_requests") or 0
            ),
            expected_pay_requests=int(pay_before_restore.get("pay_requests") or 0),
            expected_orders_summary={
                "order_count": 1,
                "order_status_counts": {"claimed": 1},
                "paid_order_count": 0,
                "claimed_order_count": 1,
                "list_paid_flag_counts": {"false": 1},
            },
        )
        restore_claim_ok = self._t06_claim_evidence_ok(
            restore_wait,
            restore_no_autopay["merchant_order"],
            restore_no_autopay["wallet_db"],
            restore_claim_delta,
            restore_claim_status_delta,
        )
        if not restore_claim_ok:
            raise LabError(
                "T06 restore true did not claim the same pending transaction to "
                f"DialogProposed: wait={restore_wait!r} no_autopay={restore_no_autopay!r} "
                f"claim_delta={restore_claim_delta} status_delta={restore_claim_status_delta!r}"
            )
        event(
            "restore_hint",
            "restored_true_proposal_no_auto_pay_observed",
            observation_seconds=restore_no_autopay.get("observation_seconds"),
            pay_requests_delta=0,
            balance_available=expected_initial,
            order_status="claimed",
        )

        # Phase 3: active probes under hint true with identical routes.
        true_probes = self._t06_restricted_probe_batch("true_hint")
        event(
            "true_hint_probes",
            "true_hint_restricted_routes_active_probes_passed",
            buyer_probe_count=true_probes.get("buyer_probe_count"),
            merchant_tls_verified_without_insecure_flags=True,
            exchange_nginx_config_unchanged=True,
            bank_nginx_config_unchanged=True,
        )

        # Phase 4: explicit confirmPay on order A (same transaction).
        confirm_a = self._t06_confirm_pay(
            transaction_id=tx_a, order_id=oid_a, label="a"
        )
        payment_a = self._t06_capture_payment(
            label="a",
            transaction_id=tx_a,
            order_id=oid_a,
            confirm=confirm_a,
            pay_before=pay_before_restore,
            claim_before=claim_after_restore,
            expected_balance=f"{TEST_CURRENCY}:3",
            expected_pay_200=1,
            expected_claim_requests=int(
                claim_after_restore.get("claim_requests") or 0
            ),
        )
        event(
            "order_a",
            "order_a_explicit_confirm_pay_paid_once_without_settlement",
            receipt_verified=payment_a["payment_evidence"].get("receipt_verified"),
            balance_available="TESTKUDOS:3",
            pay_status_200=1,
            deposit_total="TESTKUDOS:0",
            wired=False,
        )

        # Phase 5: fresh true-hint control order B (auto-claim then explicit pay).
        claim_before_b = payment_a["claim_stats_after"]
        pay_before_b = payment_a["pay_log_after"]
        balance_before_b = payment_a["wallet_balance"]
        if not self._t06_balance_matches(balance_before_b, f"{TEST_CURRENCY}:3"):
            raise LabError(
                f"T06 balance before true-hint control order is not TESTKUDOS:3: {balance_before_b!r}"
            )
        order_b = self._create_t03_order()
        oid_b = str(order_b["order_id"])
        pay_uri_b = str(order_b["pay_uri"])
        if order_b.get("initial_order_status") != "unpaid":
            raise LabError(
                f"T06 order B was not created unpaid: {order_b.get('initial_order_status')!r}"
            )
        order_b_created = {
            "order_create_http_status": order_b["order_create_http_status"],
            "initial_order_status": order_b["initial_order_status"],
            "order_detail_unauthorized_status": order_b[
                "order_detail_unauthorized_status"
            ],
            "order_amount": order_b["order_amount"],
            "entitlement_bytes": order_b["entitlement_bytes"],
            "product": order_b["product"],
        }
        prep_b = self._wallet_prepare_claim(pay_uri_b, "t06-b")
        tx_b = str(prep_b["transaction_id"])
        if prep_b.get("cli_exit_code") != 0:
            raise LabError(f"T06 order B preparePayForUriV2 failed: {prep_b!r}")
        prep_b_summary = {
            "cli_exit_code": prep_b["cli_exit_code"],
            "prepare_seconds": prep_b["prepare_seconds"],
            "transaction_present": tx_b.startswith("txn:payment:"),
        }
        b_claim_wait = self._t06_wait_dialog_proposed(
            transaction_id=tx_b,
            order_id=oid_b,
            label="true_hint_control",
            max_wait=T06_TRUE_CLAIM_MAX_WAIT_SECONDS,
        )
        claim_after_b = self._wait_merchant_claim_increase(
            claim_before_b, timeout=5.0
        )
        b_claim_delta = int(claim_after_b.get("claim_requests") or 0) - int(
            claim_before_b.get("claim_requests") or 0
        )
        b_claim_status_delta = self._t06_status_delta(
            claim_before_b, claim_after_b, "claim_statuses"
        )
        event(
            "true_control",
            "true_hint_fresh_control_order_auto_claimed",
            cli_exit_code=prep_b_summary["cli_exit_code"],
            claim_requests_delta=b_claim_delta,
            claim_status_delta_200=b_claim_status_delta.get("200", 0),
            wallet_major="dialog",
            wallet_minor="proposed",
        )
        b_no_autopay = self._t06_observe_no_autopay(
            transaction_id=tx_b,
            order_id=oid_b,
            label="true_hint_control",
            wait_seconds=T06_NO_AUTOPAY_OBSERVATION_SECONDS,
            claim_before=claim_after_b,
            pay_before=pay_before_b,
            expected_balance=f"{TEST_CURRENCY}:3",
            expected_claim_requests=int(claim_after_b.get("claim_requests") or 0),
            expected_pay_requests=int(pay_before_b.get("pay_requests") or 0),
            expected_orders_summary={
                "order_count": 2,
                "order_status_counts": {"claimed": 1, "paid": 1},
                "paid_order_count": 1,
                "claimed_order_count": 1,
                "list_paid_flag_counts": {"true": 1, "false": 1},
            },
        )
        b_claim_ok = self._t06_claim_evidence_ok(
            b_claim_wait,
            b_no_autopay["merchant_order"],
            b_no_autopay["wallet_db"],
            b_claim_delta,
            b_claim_status_delta,
        )
        if not b_claim_ok:
            raise LabError(
                "T06 true-hint control order B did not auto-claim to DialogProposed: "
                f"wait={b_claim_wait!r} no_autopay={b_no_autopay!r} "
                f"claim_delta={b_claim_delta} status_delta={b_claim_status_delta!r}"
            )
        event(
            "true_control",
            "true_hint_control_no_auto_pay_before_explicit_confirm",
            observation_seconds=b_no_autopay.get("observation_seconds"),
            pay_requests_delta=0,
            order_status="claimed",
        )
        confirm_b = self._t06_confirm_pay(
            transaction_id=tx_b, order_id=oid_b, label="b"
        )
        payment_b = self._t06_capture_payment(
            label="b",
            transaction_id=tx_b,
            order_id=oid_b,
            confirm=confirm_b,
            pay_before=pay_before_b,
            claim_before=claim_after_b,
            expected_balance=f"{TEST_CURRENCY}:2",
            expected_pay_200=2,
            expected_claim_requests=int(claim_after_b.get("claim_requests") or 0),
        )
        event(
            "true_control",
            "true_hint_control_explicit_confirm_pay_paid_once_without_settlement",
            receipt_verified=payment_b["payment_evidence"].get("receipt_verified"),
            balance_available="TESTKUDOS:2",
            pay_status_200=2,
            deposit_total="TESTKUDOS:0",
            wired=False,
        )

        tasks_cleared = self._t05_wait_payment_tasks_cleared(
            {"a": tx_a, "b": tx_b}, timeout=T06_TASKS_MAX_WAIT_SECONDS
        )
        tasks_cleared_ok = all(
            isinstance(tasks_cleared.get("tasks", {}).get(label), dict)
            and tasks_cleared["tasks"][label].get("task_present") is False
            and tasks_cleared["tasks"][label].get("matching_task_count") == 0
            for label in ("a", "b")
        )
        event(
            "post_payment",
            "both_payment_tasks_cleared_and_balances_two",
            task_a_present=False,
            task_b_present=False,
            balance_available="TESTKUDOS:2",
        )

        # Pre-settlement snapshot: both paid once, no deposit/wire/credit yet.
        pre_settlement_details = {
            "a": self._merchant_order_final_evidence(oid_a),
            "b": self._merchant_order_final_evidence(oid_b),
        }
        pre_settlement_summary = self._merchant_private_orders_summary()
        pre_settlement_balance = self._wallet_balance()
        pre_settlement_tx = self._wallet_transactions_claim_summary(
            {"a": oid_a, "b": oid_b}, transaction_labels={tx_a: "a", tx_b: "b"}
        )
        pre_settlement_db = self._wallet_db_claim_evidence_for_orders(
            {"a": oid_a, "b": oid_b}
        )
        pre_settlement_pay = self._merchant_pay_log_stats()
        pre_settlement_claim = self._nginx_merchant_claim_stats()
        pre_settlement_transfer_count, _ = self._merchant_wire_transfers()
        pre_settlement_bank = self._bank_credit_history()
        pre_settlement_tasks = {
            label: self._wallet_task_snapshot(tx)
            for label, tx in (("a", tx_a), ("b", tx_b))
        }
        pre_settlement_db_orders = pre_settlement_db.get("orders")
        pre_settlement_db_orders_dict = (
            pre_settlement_db_orders
            if isinstance(pre_settlement_db_orders, dict)
            else {}
        )
        pre_settlement_ok = bool(
            pre_settlement_summary.get("order_count") == 2
            and pre_settlement_summary.get("paid_order_count") == 2
            and pre_settlement_summary.get("claimed_order_count") == 0
            and pre_settlement_summary.get("order_status_counts") == {"paid": 2}
            and pre_settlement_summary.get("list_paid_flag_counts") == {"true": 2}
            and all(
                detail.get("order_status") == "paid"
                and detail.get("last_payment_present") is True
                and detail.get("deposit_total") == f"{TEST_CURRENCY}:0"
                and detail.get("wired") is False
                and detail.get("refunded") is False
                and detail.get("completed_payment_absent") is False
                for detail in pre_settlement_details.values()
            )
            and self._t06_balance_matches(
                pre_settlement_balance, f"{TEST_CURRENCY}:2"
            )
            and pre_settlement_tx.get("withdrawal_done_count") == 1
            and pre_settlement_tx.get("payment_transaction_count") == 2
            and pre_settlement_tx.get("done_payment_count") == 2
            and pre_settlement_tx.get("pending_payment_count") == 0
            and pre_settlement_tx.get("suspended_payment_count") == 0
            and pre_settlement_tx.get("aborted_payment_count") == 0
            and pre_settlement_tx.get("orders")
            == {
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
            }
            and pre_settlement_db.get("purchase_total_rows") == 2
            and pre_settlement_db.get("purchase_status_counts") == {"Done": 2}
            and all(
                isinstance(pre_settlement_db_orders_dict.get(label), dict)
                and pre_settlement_db_orders_dict[label].get("status_done") is True
                and pre_settlement_db_orders_dict[label].get(
                    "merchant_pay_sig_present"
                )
                is True
                and pre_settlement_db_orders_dict[label].get(
                    "timestamp_successful_pay_present"
                )
                is True
                and pre_settlement_db_orders_dict[label].get("download_present")
                is True
                and pre_settlement_db_orders_dict[label].get("retry_row_present")
                is False
                for label in ("a", "b")
            )
            and pre_settlement_pay.get("pay_requests") == 2
            and pre_settlement_pay.get("pay_statuses") == {"200": 2}
            and pre_settlement_claim.get("claim_requests") == 2
            and pre_settlement_claim.get("claim_statuses") == {"200": 2}
            and pre_settlement_transfer_count == 0
            and pre_settlement_bank.get("exchange_credit_count") == 0
            and all(
                isinstance(pre_settlement_tasks.get(label), dict)
                and pre_settlement_tasks[label].get("task_present") is False
                and pre_settlement_tasks[label].get("matching_task_count") == 0
                for label in ("a", "b")
            )
        )
        if not pre_settlement_ok:
            raise LabError(
                "T06 pre-settlement state is not two paid-once orders with no "
                f"deposit/wire/credit: summary={pre_settlement_summary!r} "
                f"details={pre_settlement_details!r} balance={pre_settlement_balance!r} "
                f"tx={pre_settlement_tx!r} db={pre_settlement_db!r} pay={pre_settlement_pay!r}"
            )

        # Phase 6: settle both paid orders once.
        settlement_steps = self._t05_run_settlement_steps(
            {"a": oid_a, "b": oid_b}
        )
        step_rcs = settlement_steps.get("step_exit_codes")
        step_rcs_dict = step_rcs if isinstance(step_rcs, dict) else {}
        step_exit_codes_ok = bool(
            step_rcs_dict
            == {
                "aggregator": 0,
                "transfer": 0,
                "wirewatch": 0,
                "depositcheck": 0,
                "reconciliation": 0,
            }
        )
        settled_transfer_count, settled_transfers = self._merchant_wire_transfers()
        settled_transfer_summary = self._t05_transfer_summary(settled_transfers)
        settled_bank = self._bank_credit_history()
        settled_details = {
            "a": self._merchant_order_final_evidence(oid_a),
            "b": self._merchant_order_final_evidence(oid_b),
        }
        settled_summary = self._merchant_private_orders_summary()
        settled_balance = self._wallet_balance()
        settled_tx = self._wallet_transactions_claim_summary(
            {"a": oid_a, "b": oid_b}, transaction_labels={tx_a: "a", tx_b: "b"}
        )
        settled_db = self._wallet_db_claim_evidence_for_orders(
            {"a": oid_a, "b": oid_b}
        )
        settled_pay = self._merchant_pay_log_stats()
        settled_claim = self._nginx_merchant_claim_stats()
        settled_tasks = {
            label: self._wallet_task_snapshot(tx)
            for label, tx in (("a", tx_a), ("b", tx_b))
        }
        deposits_ok = bool(
            settlement_steps.get("timetravel_seconds") >= 60
            and all(
                settled_details[label].get("order_status") == "paid"
                and settled_details[label].get("deposit_total")
                == f"{TEST_CURRENCY}:1"
                and settled_details[label].get("deposit_total_raw")
                == f"{TEST_CURRENCY}:1"
                and settled_details[label].get("wired") is True
                and settled_details[label].get("refunded") is False
                and settled_details[label].get("last_payment_present") is True
                and settled_details[label].get("order_detail_unauthorized_status")
                in (401, 403)
                for label in ("a", "b")
            )
            and settled_summary.get("order_count") == 2
            and settled_summary.get("paid_order_count") == 2
            and settled_summary.get("claimed_order_count") == 0
            and settled_summary.get("order_status_counts") == {"paid": 2}
            and settled_summary.get("list_paid_flag_counts") == {"true": 2}
            and self._t06_balance_matches(settled_balance, f"{TEST_CURRENCY}:2")
        )
        transfer_ok = bool(
            settled_transfer_count == 1
            and len(settled_transfer_summary) == 1
            and settled_transfer_summary[0].get("credit_amount")
            == f"{TEST_CURRENCY}:2"
            and settled_transfer_summary[0].get("confirmed") is True
            and settled_transfer_summary[0].get("transfer_serial_id_present")
            is True
            and settled_transfer_summary[0].get("execution_time_present") is True
        )
        bank_credit_ok = bool(
            bank_initial.get("exchange_credit_count") == 0
            and settled_bank.get("exchange_credit_count") == 1
            and settled_bank.get("exchange_credit_amounts")
            == [f"{TEST_CURRENCY}:2"]
            and settled_bank.get("subject_matches_exchange") is True
            and settled_bank.get("credit_account_matches_merchant") is True
            and settled_bank.get("incoming_count")
            == int(bank_initial.get("incoming_count") or 0) + 1
            and settled_bank.get("other_credit_count")
            == bank_initial.get("other_credit_count")
        )
        settled_db_orders = settled_db.get("orders")
        settled_db_orders_dict = (
            settled_db_orders if isinstance(settled_db_orders, dict) else {}
        )
        settlement_ok = bool(
            deposits_ok
            and transfer_ok
            and bank_credit_ok
            and step_exit_codes_ok
            and settled_tx.get("withdrawal_done_count") == 1
            and settled_tx.get("payment_transaction_count") == 2
            and settled_tx.get("done_payment_count") == 2
            and settled_db.get("purchase_total_rows") == 2
            and settled_db.get("purchase_status_counts") == {"Done": 2}
            and all(
                isinstance(settled_db_orders_dict.get(label), dict)
                and settled_db_orders_dict[label].get("status_done") is True
                and settled_db_orders_dict[label].get("merchant_pay_sig_present")
                is True
                and settled_db_orders_dict[label].get(
                    "timestamp_successful_pay_present"
                )
                is True
                and settled_db_orders_dict[label].get("download_present") is True
                for label in ("a", "b")
            )
            and self._t06_pay_semantics(settled_pay)
            == self._t06_pay_semantics(pre_settlement_pay)
            and self._t06_claim_semantics(settled_claim)
            == self._t06_claim_semantics(pre_settlement_claim)
            and all(
                isinstance(settled_tasks.get(label), dict)
                and settled_tasks[label].get("task_present") is False
                and settled_tasks[label].get("matching_task_count") == 0
                for label in ("a", "b")
            )
        )
        if not settlement_ok:
            raise LabError(
                "T06 settlement did not settle both paid orders once via one "
                f"transfer and one bank credit: steps={settlement_steps!r} "
                f"transfers={settled_transfer_summary!r} bank={settled_bank!r} "
                f"details={settled_details!r} pay={settled_pay!r}"
            )
        event(
            "settlement",
            "both_paid_orders_settled_once_single_transfer_and_bank_credit",
            timetravel_seconds=settlement_steps.get("timetravel_seconds"),
            transfer_count=settled_transfer_count,
            credit_amount="TESTKUDOS:2",
            exchange_credit_count_after=settled_bank.get("exchange_credit_count"),
            deposit_each="TESTKUDOS:1",
        )

        # Phase 7: refresh observation kept separate from payment gating.
        refresh_observation = self._t06_wait_refresh_observation(
            expected_refresh_transactions=2
        )
        refresh_ok = bool(
            refresh_observation.get("ok") is True
            and refresh_observation.get("refresh_transaction_count") == 2
            and refresh_observation.get("checked_separately_from_payment") is True
            and refresh_observation.get("conflated_with_payment") is False
            and refresh_observation.get("pending_refresh_present") is True
        )
        event(
            "refresh",
            "refresh_observed_separately_from_payment",
            refresh_transaction_count=refresh_observation.get(
                "refresh_transaction_count"
            ),
            refresh_done_count=refresh_observation.get("refresh_done_count"),
            refresh_pending_count=refresh_observation.get("refresh_pending_count"),
            conflated_with_payment=False,
        )

        # Phase 8: final state and causal comparison.
        final_orders_summary = self._merchant_private_orders_summary()
        final_balance = self._wallet_balance()
        final_tx = self._wallet_transactions_claim_summary(
            {"a": oid_a, "b": oid_b}, transaction_labels={tx_a: "a", tx_b: "b"}
        )
        final_db = self._wallet_db_claim_evidence_for_orders(
            {"a": oid_a, "b": oid_b}
        )
        final_db_orders = final_db.get("orders")
        final_db_orders_dict = (
            final_db_orders if isinstance(final_db_orders, dict) else {}
        )
        final_details = {
            "a": self._merchant_order_final_evidence(oid_a),
            "b": self._merchant_order_final_evidence(oid_b),
        }
        final_tasks = {
            label: self._wallet_task_snapshot(tx)
            for label, tx in (("a", tx_a), ("b", tx_b))
        }
        final_pay = self._merchant_pay_log_stats()
        final_claim = self._nginx_merchant_claim_stats()
        final_transfer_count, _ = self._merchant_wire_transfers()
        final_bank = self._bank_credit_history()
        final_order_set_matches = self._merchant_private_order_identity_matches(
            {oid_a, oid_b}
        )
        final_tx_order_matches = {
            "a": self._wallet_transaction_order_matches(tx_a, oid_a),
            "b": self._wallet_transaction_order_matches(tx_b, oid_b),
        }
        final_state_ok = bool(
            final_order_set_matches
            and final_tx_order_matches == {"a": True, "b": True}
            and final_orders_summary.get("order_count") == 2
            and final_orders_summary.get("paid_order_count") == 2
            and final_orders_summary.get("claimed_order_count") == 0
            and final_orders_summary.get("order_status_counts") == {"paid": 2}
            and final_orders_summary.get("list_paid_flag_counts") == {"true": 2}
            and self._t06_balance_matches(final_balance, f"{TEST_CURRENCY}:2")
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
                isinstance(final_db_orders_dict.get(label), dict)
                and final_db_orders_dict[label].get("purchase_status")
                == 0x05000000
                and final_db_orders_dict[label].get("status_done") is True
                and final_db_orders_dict[label].get("merchant_pay_sig_present")
                is True
                and final_db_orders_dict[label].get(
                    "timestamp_successful_pay_present"
                )
                is True
                and final_db_orders_dict[label].get("download_present") is True
                and final_db_orders_dict[label].get("retry_row_present") is False
                for label in ("a", "b")
            )
            and all(
                final_details[label].get("order_status") == "paid"
                and final_details[label].get("deposit_total")
                == f"{TEST_CURRENCY}:1"
                and final_details[label].get("wired") is True
                and final_details[label].get("refunded") is False
                for label in ("a", "b")
            )
            and all(
                isinstance(final_tasks.get(label), dict)
                and final_tasks[label].get("task_present") is False
                and final_tasks[label].get("matching_task_count") == 0
                for label in ("a", "b")
            )
            and final_pay.get("pay_requests") == 2
            and final_pay.get("pay_statuses") == {"200": 2}
            and final_claim.get("claim_requests") == 2
            and final_claim.get("claim_statuses") == {"200": 2}
            and final_transfer_count == 1
            and final_bank.get("exchange_credit_count") == 1
            and final_bank.get("exchange_credit_amounts")
            == [f"{TEST_CURRENCY}:2"]
        )
        if not final_state_ok:
            raise LabError(
                "T06 final state is not two paid settled Done orders with no "
                f"duplicate charge/transfer/credit: summary={final_orders_summary!r} "
                f"balance={final_balance!r} tx={final_tx!r} db={final_db!r} "
                f"pay={final_pay!r} claim={final_claim!r} "
                f"transfers={final_transfer_count} bank={final_bank!r}"
            )

        route_texts = [
            initial_nft_text,
            str(false_probes.get("nft_rules_text_before") or ""),
            str(false_probes.get("nft_rules_text_after") or ""),
            str(true_probes.get("nft_rules_text_before") or ""),
            str(true_probes.get("nft_rules_text_after") or ""),
        ]
        route_texts_equal = bool(
            initial_nft.get("present") is True
            and all(text == initial_nft_text for text in route_texts)
            and initial_nft_text != ""
        )
        false_api_ok = bool(
            hint_false.get("requested_is_network_available") is False
            and hint_false.get("cli_exit_code") == 0
            and hint_false.get("response_type") == "response"
            and hint_false.get("operation") == "hintNetworkAvailability"
            and hint_false.get("result") == {}
        )
        true_api_ok = bool(
            hint_true.get("requested_is_network_available") is True
            and hint_true.get("cli_exit_code") == 0
            and hint_true.get("response_type") == "response"
            and hint_true.get("operation") == "hintNetworkAvailability"
            and hint_true.get("result") == {}
        )
        false_probe_ok = bool(
            false_probes.get("ok") is True
            and false_probes.get("buyer_probe_count") == 13
            and false_probes.get("merchant_tls_verified_without_insecure_flags")
            is True
            and false_probes.get("buyer_probes_all_expectations_met") is True
            and false_probes.get("exchange_nginx_config_unchanged") is True
            and false_probes.get("bank_nginx_config_unchanged") is True
            and false_probes.get("merchant_nginx_config_increased") is True
        )
        true_probe_ok = bool(
            true_probes.get("ok") is True
            and true_probes.get("buyer_probe_count") == 13
            and true_probes.get("merchant_tls_verified_without_insecure_flags")
            is True
            and true_probes.get("buyer_probes_all_expectations_met") is True
            and true_probes.get("exchange_nginx_config_unchanged") is True
            and true_probes.get("bank_nginx_config_unchanged") is True
            and true_probes.get("merchant_nginx_config_increased") is True
        )
        false_obs_ok = bool(
            false_obs.get("ok") is True
            and false_obs.get("claim_initiated") is False
            and false_obs.get("payment_initiated") is False
            and false_obs.get("claim_requests_delta") == 0
            and false_obs.get("pay_log_delta", {}).get("pay_requests_delta") == 0
        )
        restore_no_autopay_ok = bool(
            restore_no_autopay.get("ok") is True
            and restore_no_autopay.get("payment_initiated") is False
            and restore_no_autopay.get("pay_log_delta", {}).get(
                "pay_requests_delta"
            )
            == 0
            and self._t06_balance_matches(
                restore_no_autopay.get("wallet_balance") or {}, expected_initial
            )
        )
        b_no_autopay_ok = bool(
            b_no_autopay.get("ok") is True
            and b_no_autopay.get("payment_initiated") is False
            and b_no_autopay.get("pay_log_delta", {}).get("pay_requests_delta")
            == 0
            and self._t06_balance_matches(
                b_no_autopay.get("wallet_balance") or {}, f"{TEST_CURRENCY}:3"
            )
        )
        payment_a_ok = bool(payment_a.get("ok") is True)
        payment_b_ok = bool(payment_b.get("ok") is True)
        causal_gating_ok = bool(
            route_texts_equal
            and false_api_ok
            and true_api_ok
            and false_probe_ok
            and true_probe_ok
            and false_obs_ok
            and same_transaction_used
            and restore_claim_ok
            and restore_no_autopay_ok
            and payment_a_ok
            and b_claim_ok
            and b_no_autopay_ok
            and payment_b_ok
            and pre_settlement_ok
            and settlement_ok
            and final_state_ok
        )
        flags = {
            "prefund_four_testkudos_before_restriction": prefund_ok,
            "buyer_restriction_flags_required_for_t06": restriction_ok,
            "false_and_true_hint_trials_same_restricted_routes": route_texts_equal,
            "hint_false_confirmed_by_wallet_response": false_api_ok,
            "hint_true_restore_confirmed_by_wallet_response": true_api_ok,
            "false_hint_restricted_probes_pass": false_probe_ok,
            "false_hint_merchant_probe_tls_verified_without_insecure_flags": bool(
                false_probe_ok
                and false_probes.get(
                    "merchant_tls_verified_without_insecure_flags"
                )
                is True
            ),
            "false_hint_pending_observation_no_claim_or_pay": false_obs_ok,
            "false_hint_wallet_task_pending_claim_proposal_no_error": bool(
                false_obs.get("wallet_task", {}).get("task_present") is True
                and false_obs.get("wallet_task", {}).get("matching_task_count")
                == 1
                and false_obs.get("wallet_task", {}).get("retry_counter") == 0
                and false_obs.get("wallet_task", {}).get("last_error", {}).get(
                    "present"
                )
                is False
                and false_obs.get("wallet_transaction_state", {}).get("major")
                == "pending"
                and false_obs.get("wallet_transaction_state", {}).get("minor")
                == "claim-proposal"
            ),
            "false_hint_wallet_db_pending_downloading_proposal_no_sig_timestamp": bool(
                false_obs.get("wallet_db", {}).get(
                    "status_pending_downloading_proposal"
                )
                is True
                and false_obs.get("wallet_db", {}).get("purchase_status")
                == 0x01000000
                and false_obs.get("wallet_db", {}).get(
                    "merchant_pay_sig_present"
                )
                is False
                and false_obs.get("wallet_db", {}).get(
                    "timestamp_successful_pay_present"
                )
                is False
                and false_obs.get("wallet_db", {}).get("download_present")
                is False
            ),
            "false_hint_balance_unchanged_order_unpaid": bool(
                self._t06_balance_matches(
                    false_obs.get("wallet_balance_after") or {}, expected_initial
                )
                and false_obs.get("merchant_order", {}).get("order_status")
                == "unpaid"
                and false_obs.get("merchant_order", {}).get(
                    "completed_payment_absent"
                )
                is True
                and false_obs.get("merchant_order", {}).get("deposit_total")
                == f"{TEST_CURRENCY}:0"
            ),
            "restore_true_same_pending_transaction_claimed_to_dialog_proposed": bool(
                restore_claim_ok and same_transaction_used
            ),
            "restore_true_wallet_db_dialog_proposed_download_present_no_sig_timestamp": bool(
                restore_no_autopay.get("wallet_db", {}).get("status_name")
                == "DialogProposed"
                and restore_no_autopay.get("wallet_db", {}).get("purchase_status")
                == 0x01010000
                and restore_no_autopay.get("wallet_db", {}).get("download_present")
                is True
                and restore_no_autopay.get("wallet_db", {}).get(
                    "merchant_pay_sig_present"
                )
                is False
                and restore_no_autopay.get("wallet_db", {}).get(
                    "timestamp_successful_pay_present"
                )
                is False
            ),
            "restore_true_claim_observed_once_claim_log_200": bool(
                restore_claim_delta == 1
                and restore_claim_status_delta.get("200", 0) == 1
                and all(
                    delta == 0
                    for code, delta in restore_claim_status_delta.items()
                    if code != "200"
                )
            ),
            "restore_true_same_balance_no_auto_pay_before_confirm": restore_no_autopay_ok,
            "true_hint_restricted_probes_pass_same_routes": true_probe_ok,
            "true_hint_probes_merchant_tls_verified_without_insecure_flags": bool(
                true_probe_ok
                and true_probes.get(
                    "merchant_tls_verified_without_insecure_flags"
                )
                is True
            ),
            "order_a_explicit_confirm_pay_done_receipt_verified": bool(
                payment_a_ok
                and payment_a.get("payment_evidence", {}).get("receipt_verified") is True
                and payment_a.get("wallet_transaction_state", {}).get("major")
                == "done"
            ),
            "order_a_paid_once_deposit_zero_unwired_balance_three": bool(
                payment_a_ok
                and payment_a.get("pay_log_delta", {}).get("pay_requests_delta")
                == 1
                and payment_a.get("pay_log_delta", {}).get("status_200_delta")
                == 1
                and payment_a.get("merchant_order", {}).get("order_status")
                == "paid"
                and payment_a.get("merchant_order", {}).get("deposit_total")
                == f"{TEST_CURRENCY}:0"
                and payment_a.get("merchant_order", {}).get("wired") is False
                and self._t06_balance_matches(
                    payment_a.get("wallet_balance") or {}, f"{TEST_CURRENCY}:3"
                )
            ),
            "order_a_wallet_db_done_signature_timestamp": bool(
                payment_a.get("wallet_db", {}).get("status_done") is True
                and payment_a.get("wallet_db", {}).get("purchase_status")
                == 0x05000000
                and payment_a.get("wallet_db", {}).get(
                    "merchant_pay_sig_present"
                )
                is True
                and payment_a.get("wallet_db", {}).get(
                    "timestamp_successful_pay_present"
                )
                is True
            ),
            "true_hint_control_fresh_order_auto_claims": bool(
                b_claim_ok and b_claim_delta == 1
            ),
            "true_hint_control_claim_observed_once_claim_log_200": bool(
                b_claim_delta == 1
                and b_claim_status_delta.get("200", 0) == 1
                and all(
                    delta == 0
                    for code, delta in b_claim_status_delta.items()
                    if code != "200"
                )
            ),
            "true_hint_control_wallet_db_dialog_proposed_no_sig_timestamp": bool(
                b_no_autopay.get("wallet_db", {}).get("status_name")
                == "DialogProposed"
                and b_no_autopay.get("wallet_db", {}).get("purchase_status")
                == 0x01010000
                and b_no_autopay.get("wallet_db", {}).get("download_present")
                is True
                and b_no_autopay.get("wallet_db", {}).get(
                    "merchant_pay_sig_present"
                )
                is False
                and b_no_autopay.get("wallet_db", {}).get(
                    "timestamp_successful_pay_present"
                )
                is False
            ),
            "true_hint_control_no_auto_pay_before_explicit_confirm": b_no_autopay_ok,
            "true_hint_control_explicit_confirm_pay_done_receipt_verified": bool(
                payment_b_ok
                and payment_b.get("payment_evidence", {}).get("receipt_verified") is True
                and payment_b.get("wallet_transaction_state", {}).get("major")
                == "done"
            ),
            "true_hint_control_paid_once_balance_two_deposit_zero_unwired": bool(
                payment_b_ok
                and payment_b.get("pay_log_delta", {}).get("pay_requests_delta")
                == 1
                and payment_b.get("pay_log_delta", {}).get("status_200_delta")
                == 1
                and payment_b.get("merchant_order", {}).get("order_status")
                == "paid"
                and payment_b.get("merchant_order", {}).get("deposit_total")
                == f"{TEST_CURRENCY}:0"
                and payment_b.get("merchant_order", {}).get("wired") is False
                and self._t06_balance_matches(
                    payment_b.get("wallet_balance") or {}, f"{TEST_CURRENCY}:2"
                )
            ),
            "true_hint_control_wallet_db_done_signature_timestamp": bool(
                payment_b.get("wallet_db", {}).get("status_done") is True
                and payment_b.get("wallet_db", {}).get("purchase_status")
                == 0x05000000
                and payment_b.get("wallet_db", {}).get(
                    "merchant_pay_sig_present"
                )
                is True
                and payment_b.get("wallet_db", {}).get(
                    "timestamp_successful_pay_present"
                )
                is True
            ),
            "both_payment_tasks_cleared": bool(tasks_cleared_ok),
            "pre_settlement_two_paid_no_transfer_or_bank_credit": pre_settlement_ok,
            "settlement_five_steps_exit_zero": step_exit_codes_ok,
            "settlement_both_orders_deposit_one": deposits_ok,
            "settlement_both_orders_wired_no_refund": bool(
                all(
                    settled_details[label].get("wired") is True
                    and settled_details[label].get("refunded") is False
                    and settled_details[label].get("order_status") == "paid"
                    for label in ("a", "b")
                )
            ),
            "settlement_single_transfer_two_testkudos": transfer_ok,
            "settlement_single_exchange_bank_credit_two_testkudos": bank_credit_ok,
            "settlement_no_extra_charge_pay_or_claim_requests": bool(
                self._t06_pay_semantics(settled_pay)
                == self._t06_pay_semantics(pre_settlement_pay)
                and self._t06_claim_semantics(settled_claim)
                == self._t06_claim_semantics(pre_settlement_claim)
            ),
            "refresh_observed_separately_from_payment": refresh_ok,
            "final_clean_two_paid_done_orders_balance_two_no_duplicate": final_state_ok,
            "causal_gating_false_hint_blocks_claim_restore_true_same_transaction_allows_and_true_control_completes": causal_gating_ok,
            "not_android_evidence_labeled_local_disposable_stack_only": True,
        }
        if not all(flags.values()):
            failed = {key: value for key, value in flags.items() if not value}
            raise LabError(f"T06 network-hint-gating proof flags failed: {failed!r}")

        event(
            "comparison",
            "causal_gating_false_hint_blocks_true_hint_allows_not_android_evidence",
            false_hint_claim_initiated=False,
            false_hint_payment_initiated=False,
            restore_true_same_transaction_claimed=True,
            restore_true_no_auto_pay_until_confirm=True,
            true_hint_control_paid=True,
            identical_restricted_routes=True,
            not_android_evidence=True,
        )

        comparison = {
            "parent_case": "T05",
            "parent_behavior": (
                "T05 restored seller exchange access for the same two pending "
                "T04 orders and proved settlement completion; it did not "
                "compare wallet-core network availability hints."
            ),
            "single_variable": (
                "wallet-core network availability hint (false vs true) via "
                "hintNetworkAvailability with identical buyer UID 2001 "
                "merchant-only nftables routes, valid TLS and prefunded "
                "TESTKUDOS:4"
            ),
            "within_run_control": (
                "true-hint fresh order B auto-claims and completes after "
                "explicit confirmPay with the same restricted routes"
            ),
            "variable_false": False,
            "variable_true": True,
            "identical_restricted_routes": route_texts_equal,
            "false_hint_claim_initiated": False,
            "false_hint_payment_initiated": False,
            "restore_true_same_transaction_claimed": bool(
                restore_claim_ok and same_transaction_used
            ),
            "restore_true_no_auto_pay_until_explicit_confirm": restore_no_autopay_ok,
            "true_hint_control_auto_claimed": b_claim_ok,
            "true_hint_control_no_auto_pay_until_explicit_confirm": b_no_autopay_ok,
            "true_hint_control_claimed_and_paid": bool(b_claim_ok and payment_b_ok),
            "causal_gating_demonstrated": causal_gating_ok,
            "not_android_evidence": True,
            "android_stack_used": False,
        }

        return {
            "ok": True,
            "flags": flags,
            "timeline": timeline,
            "not_android_evidence": True,
            "evidence_scope": "local_disposable_taler_stack_not_android",
            "android_stack_used": False,
            "prefund": {
                "expected_balance": expected_initial,
                "balance": initial_balance,
                "withdrawal_exit_code": wallet.get("withdraw_exit_code"),
                "withdrawal_tx_count": wallet.get("withdrawal_tx_count"),
                "ok": prefund_ok,
            },
            "restricted_routes": {
                "buyer_uid": BUYER_UID,
                "seller_uid": SELLER_UID,
                "nft_table_present": initial_nft.get("present") is True,
                "nft_rules_text": initial_nft_text,
                "nft_rule_keys": sorted(
                    (initial_nft.get("rule_counters") or {}).keys()
                    if isinstance(initial_nft.get("rule_counters"), dict)
                    else ()
                ),
                "restriction_phase_flags_required": {
                    flag: restriction_flags.get(flag)
                    for flag in required_restriction_flags
                },
                "restriction_ok": restriction_ok,
                "false_hint_route_text_matches": bool(
                    route_texts[1] == initial_nft_text
                    and route_texts[2] == initial_nft_text
                ),
                "true_hint_route_text_matches": bool(
                    route_texts[3] == initial_nft_text
                    and route_texts[4] == initial_nft_text
                ),
                "identical_routes_both_hint_states": route_texts_equal,
            },
            "false_hint_trial": {
                "hint": False,
                "hint_api_call": hint_false,
                "restricted_probes": false_probes,
                "order_created": order_a_created,
                "prepare": prep_a_summary,
                "observation": false_obs,
                "claim_initiated": False,
                "payment_initiated": False,
                "ok": bool(
                    false_api_ok
                    and false_probe_ok
                    and prep_a_summary["transaction_present"]
                    and false_obs_ok
                ),
            },
            "same_pending_restore": {
                "hint": True,
                "hint_api_call": hint_true,
                "same_transaction_used": same_transaction_used,
                "same_order_used": True,
                "wait_for_claim": restore_wait,
                "claim_stats_before": claim_before_restore,
                "claim_stats_after": claim_after_restore,
                "claim_requests_delta": restore_claim_delta,
                "claim_statuses_delta": restore_claim_status_delta,
                "no_auto_pay": restore_no_autopay,
                "claim_initiated": True,
                "payment_initiated_before_confirm": False,
                "ok": bool(
                    true_api_ok
                    and same_transaction_used
                    and restore_claim_ok
                    and restore_no_autopay_ok
                ),
            },
            "true_hint_probes": true_probes,
            "order_a_payment": payment_a,
            "true_hint_control": {
                "description": (
                    "Fresh order B created while hint is true with the same "
                    "restricted routes; wallet auto-claims and waits for "
                    "explicit confirmPay before paying."
                ),
                "order_created": order_b_created,
                "prepare": prep_b_summary,
                "wait_for_claim": b_claim_wait,
                "claim_stats_before": claim_before_b,
                "claim_stats_after": claim_after_b,
                "claim_requests_delta": b_claim_delta,
                "claim_statuses_delta": b_claim_status_delta,
                "no_auto_pay": b_no_autopay,
                "payment": payment_b,
                "ok": bool(
                    prep_b_summary["transaction_present"]
                    and b_claim_ok
                    and b_no_autopay_ok
                    and payment_b_ok
                ),
            },
            "pre_settlement": {
                "merchant_orders_summary": pre_settlement_summary,
                "order_details": pre_settlement_details,
                "wallet_balance": pre_settlement_balance,
                "wallet_transactions": pre_settlement_tx,
                "wallet_db": pre_settlement_db,
                "wallet_payment_tasks": pre_settlement_tasks,
                "pay_log": pre_settlement_pay,
                "claim_stats": pre_settlement_claim,
                "transfer_count": pre_settlement_transfer_count,
                "bank_credit_history": pre_settlement_bank,
                "ok": pre_settlement_ok,
            },
            "settlement": {
                "timetravel_seconds": settlement_steps.get("timetravel_seconds"),
                "wire_transfer_deadlines": settlement_steps.get(
                    "wire_transfer_deadlines"
                ),
                "step_exit_codes": step_rcs,
                "merchant_order_details": settled_details,
                "merchant_orders_summary": settled_summary,
                "transfer_count": settled_transfer_count,
                "transfers_summary": settled_transfer_summary,
                "bank_credit_history": settled_bank,
                "bank_exchange_credit_count_before": bank_initial.get(
                    "exchange_credit_count"
                ),
                "bank_exchange_credit_count_after": settled_bank.get(
                    "exchange_credit_count"
                ),
                "wallet_balance": settled_balance,
                "wallet_transactions": settled_tx,
                "wallet_tasks": settled_tasks,
                "wallet_db": settled_db,
                "pay_log_after": settled_pay,
                "claim_stats_after": settled_claim,
                "ok": settlement_ok,
            },
            "refresh_observation": refresh_observation,
            "final_state": {
                "merchant_private_exact_order_set_matches": final_order_set_matches,
                "wallet_transaction_order_matches": final_tx_order_matches,
                "merchant_orders_summary": final_orders_summary,
                "order_details": final_details,
                "wallet_balance": final_balance,
                "wallet_transactions": final_tx,
                "wallet_db": final_db,
                "wallet_payment_tasks": final_tasks,
                "pay_log": final_pay,
                "claim_stats": final_claim,
                "transfer_count": final_transfer_count,
                "bank_credit_history": final_bank,
                "ok": final_state_ok,
            },
            "comparison": comparison,
        }

    # ------------------------------------------------------------- full run
    def run_acceptance(self) -> dict[str, object]:
        metadata = {
            "run_id": os.environ.get("TOLLGATE_RUN_ID", ""),
            "report_path": os.environ.get(runner.REAL_REPORT_ENV, ""),
            "image_ref": os.environ.get("TOLLGATE_ISOLATION_IMAGE", ""),
            "image_id": os.environ.get("TOLLGATE_ISOLATION_IMAGE_ID", ""),
            "probe_targets_json": os.environ.get("TOLLGATE_PROBE_TARGETS_JSON", ""),
        }
        missing_env = [key for key, value in metadata.items() if not value]
        if missing_env:
            raise LabError(f"missing real-run environment variables: {missing_env}")
        if not Path("/.dockerenv").exists():
            raise LabError("real P03 lab must run inside a disposable Docker container")
        hostname = socket.gethostname()
        if not re.fullmatch(r"[0-9a-f]{12}", hostname):
            raise LabError(f"unexpected disposable container hostname: {hostname!r}")
        try:
            raw_targets = json.loads(str(metadata["probe_targets_json"]))
        except ValueError as exc:
            raise LabError("invalid TOLLGATE_PROBE_TARGETS_JSON") from exc
        if not isinstance(raw_targets, list) or not raw_targets:
            raise LabError("probe target list is empty")
        self.probe_targets = [
            {
                "category": str(item["category"]),
                "host": str(item["host"]),
                "port": int(item["port"]),
            }
            for item in raw_targets
            if isinstance(item, dict)
        ]
        report_path = Path(str(metadata["report_path"]))
        if not str(report_path).startswith(runner.CONTAINER_OUT_MOUNT + "/"):
            raise LabError("verification report must be written under /out")
        packages, binaries = self.collect_versions()
        report: dict[str, object] | None = None
        try:
            self.start_postgres()
            tls_setup = self.generate_tls_and_terms()
            # Prefund through normal local-only /etc/hosts resolution, before
            # any buyer firewall restriction or DNS experiment starts.
            self.configure_local_names()
            self.configure_actors()
            self.start_nginx()
            bank_config = self.start_bank()
            exchange = self.start_exchange()
            merchant = self.start_merchant()
            self.harden_root_artifacts()
            wallet = self.run_wallet_funding(amount=T06_PREFUND_AMOUNT)
            dns_tls_comparison = self.run_dns_tls_comparison(
                wallet=wallet,
                expected_initial=f"{TEST_CURRENCY}:{T06_PREFUND_AMOUNT}",
            )
            dns_flags = dns_tls_comparison.get("flags")
            if not isinstance(dns_flags, dict) or not all(
                value is True for value in dns_flags.values()
            ):
                raise LabError("T12-T15 DNS/TLS comparison flags did not all pass")
            from tollgate_test_lab.p03.tls_checkout import run as run_tls_checkout

            tls_checkout = run_tls_checkout(self)
            from tollgate_test_lab.tls_validation import validate as validate_tls_checkout

            def fail_tls(message):
                raise LabError(message)

            validate_tls_checkout(tls_checkout, fail_tls)
            from tollgate_test_lab.p03.refresh_checkout import run as run_refresh

            refresh_checkout = run_refresh(self)
            tls = self.verify_tls()
            isolation = self.run_isolation_probe()
            baseline = dns_tls_comparison["baseline_payment"]
            order_created = baseline["order_created"]
            payment = baseline["payment"]
            settled = baseline["settlement"]
            settled_summary = settled["orders_summary"]
            components = {
                "wallet": {
                    "ok": True,
                    "version": binaries.get("taler-wallet-cli", ""),
                    "harness_version": binaries.get("taler-harness", ""),
                    "persistent_serve_used": True,
                    "exchange_tos_status": wallet["exchange_tos_status"],
                    "exchange_update_status": wallet["exchange_update_status"],
                    "withdrawal_state": "done",
                    "balance_available": wallet["balance_available"],
                    "dns_baseline_balance_available": settled["wallet_balance"]["available"],
                    "final_balance_available": refresh_checkout["final_balance"]["available"],
                    "withdrawal_transaction": wallet["withdrawal_tx"],
                },
                "merchant": {
                    "ok": True,
                    "version": binaries.get("taler-merchant-httpd", ""),
                    "config_build_version": (
                        merchant["config"].get("build_version")
                        if isinstance(merchant["config"], dict)
                        else None
                    ),
                    "config_currency_exchange": any(
                        isinstance(item, dict)
                        and item.get("currency") == TEST_CURRENCY
                        and item.get("base_url") == EXCHANGE_URL
                        for item in (merchant["config"].get("exchanges") or [])
                    ),
                    "instance_http_status": merchant["instance_http_status"],
                    "auth_http_status": merchant["auth_http_status"],
                    "account_http_status": merchant["account_http_status"],
                    "h_wire_present": merchant["h_wire_present"],
                    "credit_facade_registered": merchant[
                        "credit_facade_registered"
                    ],
                    "private_order_list_http_status": merchant[
                        "private_order_list_http_status"
                    ],
                    "private_order_list_unauthorized_status": merchant[
                        "private_order_list_unauthorized_status"
                    ],
                    "order_create_http_status": order_created[
                        "order_create_http_status"
                    ],
                    "order_detail_status": 200,
                    "order_detail_state": order_created["initial_order_status"],
                    "order_detail_amount": order_created["order_amount"],
                    "order_detail_unauthorized_status": order_created[
                        "order_detail_unauthorized_status"
                    ],
                    "order_created": True,
                    "authenticated_order_detail_verified": True,
                    "t12_order_count": settled_summary["order_count"],
                    "t12_paid_order_count": settled_summary["paid_order_count"],
                    "t12_claimed_order_count": settled_summary[
                        "claimed_order_count"
                    ],
                    "t12_order_status_counts": settled_summary[
                        "order_status_counts"
                    ],
                    "t12_list_paid_flag_counts": settled_summary[
                        "list_paid_flag_counts"
                    ],
                    "t12_claim_requests": 1,
                    "t12_claim_status_counts": {"200": 1},
                    "t12_pay_requests": 1,
                    "t12_pay_status_counts": {"200": 1},
                    "t12_transfer_count": settled["transfer_count"],
                    "t12_exchange_bank_credit_count": settled["bank_credit"].get(
                        "exchange_credit_count"
                    ),
                },
                "exchange": {
                    "ok": True,
                    "version": binaries.get("taler-exchange-httpd", ""),
                    "config_version": (
                        exchange["config"].get("version")
                        if isinstance(exchange["config"], dict)
                        else None
                    ),
                    "config_build_version": (
                        exchange["config"].get("build_version")
                        if isinstance(exchange["config"], dict)
                        else None
                    ),
                    "currency": TEST_CURRENCY,
                    "keys": exchange["keys_summary"],
                    "terms_http_status": exchange["terms_http_status"],
                    "terms_length": exchange["terms_length"],
                    "master_key_generated": bool(self.master_pub),
                    "offline_keys_uploaded": True,
                    "secmods_started": True,
                    "wirewatch_transfer_aggregator_started": True,
                },
                "funding": {
                    "ok": True,
                    "version": binaries.get("libeufin-bank", ""),
                    "currency": TEST_CURRENCY,
                    "bank_config_reachable": True,
                    "bank_config_currency": (
                        bank_config.get("currency")
                        if isinstance(bank_config, dict)
                        else None
                    ),
                    "accounts_provisioned": True,
                    "account_create_http_status": wallet["account_create_status"],
                    "bank_auth_http_status": wallet["bank_token_status"],
                    "withdrawal_create_http_status": wallet["withdrawal_create_status"],
                    "selection_done": wallet["selection_done"],
                    "confirm_http_status": wallet["confirm_status"],
                    "withdraw_exit_code": wallet["withdraw_exit_code"],
                    "balance_available": wallet["balance_available"],
                    "flags": {
                        "test_currency_only": True,
                        "wallet_withdrawal_completed": (
                            wallet["withdraw_exit_code"] == 0
                            and wallet["selection_done"] is True
                            and wallet["confirm_status"] == 204
                            and wallet["withdrawal_tx_count"] == 1
                        ),
                        "positive_balance": wallet["balance_available"]
                        == f"{TEST_CURRENCY}:{T06_PREFUND_AMOUNT}",
                    },
                },
                "dns_tls_comparison": {
                    "ok": True,
                    **dns_tls_comparison,
                },
                "tls": tls,
                "isolation": isolation,
                "cleanup": {},
            }
            report = {
                "schema_version": 10,
                "kind": runner.REAL_VERIFICATION_KIND,
                "run_id": metadata["run_id"],
                "container_hostname": hostname,
                "image_ref": metadata["image_ref"],
                "image_id": metadata["image_id"],
                "status": "complete",
                "case": "T18-T20",
                "covered_ids": ["T18", "T19", "T20"],
                "comparison_control": "T16-T17",
                "test_currency_only": True,
                "real_services_executed": True,
                "real_checkout": True,
                "not_android_evidence": True,
                "evidence_scope": "local_disposable_taler_stack_not_android",
                "android_stack_used": False,
                "started_at": _dt.datetime.now(_dt.timezone.utc).isoformat(),
                "base_image": BASE_IMAGE_PIN,
                "taler_apt_key_sha256": TALER_APT_KEY_SHA256,
                "taler_apt_repo": TALER_APT_REPO,
                "upstream_source_pins": UPSTREAM_SOURCE_PINS,
                "versions": packages,
                "binary_versions": binaries,
                "tls_setup": tls_setup,
                "tls_wallet_checkout": tls_checkout,
                "refresh_checkout": refresh_checkout,
                "components": components,
            }
        except Exception:
            self.failure_text = self.failure_diagnostics()
            raise
        finally:
            cleanup = self.cleanup()
        if report is None:
            raise LabError("lab failed before verification report was produced")
        cleanup_component = dict(cleanup)
        cleanup_component["ok"] = bool(cleanup.get("ok"))
        components["cleanup"] = cleanup_component
        components["isolation"]["ok"] = bool(components["isolation"].get("ok"))
        report["finished_at"] = _dt.datetime.now(_dt.timezone.utc).isoformat()
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
        return report
