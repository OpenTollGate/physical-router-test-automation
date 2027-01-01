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

    def configure_actors(self) -> None:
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
        for db in ("taler-p03-bank", "taler-p03-exchange", "taler-p03-merchant"):
            self._run(["dropdb", "--if-exists", db], check=False, timeout=30)
            self._run(["createdb", db], timeout=30)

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
        self._run(["taler-merchant-dbinit", "-c", str(conf)], timeout=60)
        self._spawn("merchant-httpd", ["taler-merchant-httpd", "-c", str(conf), "-L", "INFO"])
        self._spawn(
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

    def run_wallet_funding(self) -> dict[str, Any]:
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
            body={"amount": f"{TEST_CURRENCY}:3"},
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
            env=wallet_env,
        )
        self._wait_socket(self.wallet_sock, timeout=30)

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
        balance, _ = self._wait_refreshed_balance(f"{TEST_CURRENCY}:3", timeout=30)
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
        if len(withdrawal_txs) != 1 or withdrawal_txs[0]["amount_effective"] != f"{TEST_CURRENCY}:3":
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
    def _product_evidence(contract: dict[str, Any]) -> tuple[dict[str, object], bool]:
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
        if product.get("price") != ORDER_AMOUNT:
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
        self, contract: Any, order_id: str
    ) -> tuple[dict[str, object], dict[str, Any]]:
        if not isinstance(contract, dict):
            raise LabError("merchant contract terms are not an object")
        if str(contract.get("order_id") or "") != order_id:
            raise LabError("merchant contract terms order_id mismatch")
        if self._amount_str(contract.get("amount")) != ORDER_AMOUNT:
            raise LabError(
                f"merchant contract amount is {contract.get('amount')!r}, expected {ORDER_AMOUNT}"
            )
        if str(contract.get("summary") or "") != ORDER_SUMMARY:
            raise LabError("merchant contract summary mismatch")
        product_evidence, products_ok = self._product_evidence(contract)
        if not products_ok:
            raise LabError("merchant contract product validation failed")
        return product_evidence, contract

    def _stop_wallet_serve(self) -> None:
        for name, proc, _ in self.procs:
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

        last_error = ""
        for _ in range(10):
            try:
                conn = sqlite3.connect(str(self.wallet_db), timeout=5)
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

    def _nft_chain_snapshot(self) -> dict[str, object]:
        json_result = self._nft_run(
            ["-j", "list", "chain", "inet", NFT_TABLE, "output"], check=False
        )
        if json_result.returncode != 0:
            return {"present": False, "counters": None, "text": ""}
        try:
            payload = json.loads(json_result.stdout)
        except ValueError as exc:
            raise LabError("nft chain JSON was unparseable") from exc
        entries = payload.get("nftables") if isinstance(payload, dict) else None
        if not isinstance(entries, list):
            raise LabError("nft chain JSON did not contain nftables list")
        counters: dict[str, dict[str, int]] = {}
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            rule = entry.get("rule")
            if not isinstance(rule, dict):
                continue
            counter = None
            verdict = None
            for expr in rule.get("expr") or []:
                if not isinstance(expr, dict):
                    continue
                if isinstance(expr.get("counter"), dict):
                    counter = expr["counter"]
                if "accept" in expr:
                    verdict = "allow"
                elif "drop" in expr:
                    verdict = "drop"
            if counter is not None and verdict is not None:
                counters[verdict] = {
                    "packets": int(counter.get("packets") or 0),
                    "bytes": int(counter.get("bytes") or 0),
                    "handle": int(rule.get("handle") or 0),
                }
        text_result = self._nft_run(
            ["list", "chain", "inet", NFT_TABLE, "output"], check=False
        )
        return {
            "present": True,
            "counters": counters,
            "text": (text_result.stdout or "").strip(),
        }

    def apply_buyer_restriction(self) -> dict[str, object]:
        rules_path = self.root / "t02-actor-isolation.nft"
        rules = f"""table inet {NFT_TABLE} {{
  chain output {{
    type filter hook output priority 0 ; policy accept ;
    meta skuid {BUYER_UID} ip daddr {MERCHANT_IP} tcp dport {TLS_PORT} counter accept
    meta skuid {BUYER_UID} counter drop
  }}
}}
"""
        self._write(rules_path, rules, mode=0o600)
        self._nft_run(["-f", str(rules_path)])
        self.nft_table_created = True
        snapshot = self._nft_chain_snapshot()
        counters = snapshot.get("counters")
        if not snapshot.get("present") or not isinstance(counters, dict):
            raise LabError("nft buyer restriction table was not installed")
        if "allow" not in counters or "drop" not in counters:
            raise LabError(f"nft buyer restriction rules are incomplete: {snapshot!r}")
        text = str(snapshot.get("text") or "")
        if f"skuid {BUYER_UID}" not in text or "drop" not in text or "accept" not in text:
            raise LabError("nft chain does not show the expected UID-scoped rules")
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
            if expected == "allowed":
                if (
                    status != "allowed"
                    or probe.get("tls_verified") is not True
                    or probe.get("tls_verified_without_insecure_flags") is not True
                    or probe.get("http_status") != 200
                ):
                    raise LabError(f"allowed {expected_actor} probe failed: {probe!r}")
        return probes

    def _wallet_process_identity(self) -> dict[str, object]:
        wallet_proc = None
        for name, proc, _ in self.procs:
            if name == "wallet-serve":
                wallet_proc = proc
                break
        if wallet_proc is None or wallet_proc.poll() is not None:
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

    def run_restriction_phase(self, wallet: dict[str, Any]) -> dict[str, object]:
        if wallet.get("balance_available") != f"{TEST_CURRENCY}:3":
            raise LabError(
                "wallet was not prefunded to TESTKUDOS:3 before restriction: "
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
            wallet.get("balance_available") == f"{TEST_CURRENCY}:3"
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
            self.configure_local_names()
            self.configure_actors()
            self.start_nginx()
            bank_config = self.start_bank()
            exchange = self.start_exchange()
            merchant = self.start_merchant()
            self.harden_root_artifacts()
            wallet = self.run_wallet_funding()
            restriction = self.run_restriction_phase(wallet)
            purchase = self.run_online_purchase(restriction=restriction)
            restriction = self.run_post_purchase_restriction_check(restriction)
            if not all(bool(value) for value in restriction["flags"].values()):
                raise LabError(
                    f"T02 restriction proof flags did not all pass: {restriction['flags']!r}"
                )
            tls = self.verify_tls()
            isolation = self.run_isolation_probe()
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
                    "order_create_http_status": purchase[
                        "order_create_http_status"
                    ],
                    "order_detail_status": 200,
                    "order_detail_state": purchase["initial_order_status"],
                    "order_detail_amount": purchase["order_amount"],
                    "order_detail_unauthorized_status": purchase[
                        "order_detail_unauthorized_status"
                    ],
                    "order_created": True,
                    "authenticated_order_detail_verified": True,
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
                        "positive_balance": wallet["balance_available"] == f"{TEST_CURRENCY}:3",
                    },
                },
                "purchase": {
                    "ok": True,
                    **purchase,
                },
                "restriction": {
                    "ok": True,
                    **restriction,
                },
                "tls": tls,
                "isolation": isolation,
                "cleanup": {},
            }
            report = {
                "schema_version": runner.REAL_VERIFICATION_SCHEMA_VERSION,
                "kind": runner.REAL_VERIFICATION_KIND,
                "run_id": metadata["run_id"],
                "container_hostname": hostname,
                "image_ref": metadata["image_ref"],
                "image_id": metadata["image_id"],
                "status": "complete",
                "case": runner.REAL_CASE_ID,
                "comparison_control": runner.REAL_PARENT_CONTROL,
                "test_currency_only": True,
                "started_at": _dt.datetime.now(_dt.timezone.utc).isoformat(),
                "base_image": BASE_IMAGE_PIN,
                "taler_apt_key_sha256": TALER_APT_KEY_SHA256,
                "taler_apt_repo": TALER_APT_REPO,
                "upstream_source_pins": UPSTREAM_SOURCE_PINS,
                "versions": packages,
                "binary_versions": binaries,
                "tls_setup": tls_setup,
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
