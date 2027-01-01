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
        self.wallet_db = self.root / "wallet.sqlite3"
        self.wallet_sock = self.root / "wallet.sock"
        self.wallet_env: dict[str, str] = {}
        self.merchant_conf = self.root / "merchant.conf"
        self.exchange_conf = self.root / "exchange.conf"
        self.merchant_bearer: dict[str, str] = {}
        self.merchant_account_response: Any = None
        self.settlement_logs: dict[str, str] = {}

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
        if mode is not None:
            path.chmod(mode)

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
  access_log {self.root}/nginx-access.log;
  client_max_body_size 16m;
  proxy_http_version 1.1;
  proxy_set_header Host $http_host;
  proxy_set_header X-Forwarded-Proto https;
  proxy_set_header X-Forwarded-Host $http_host;
  proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
  ssl_protocols TLSv1.2 TLSv1.3;
  server {{
    listen 127.0.0.1:{TLS_PORT} ssl default_server;
    server_name {BANK_HOST};
    ssl_certificate {tls}/{BANK_HOST}.crt;
    ssl_certificate_key {tls}/{BANK_HOST}.key;
    location / {{
      proxy_pass http://127.0.0.1:{BANK_PORT};
      proxy_set_header X-Forwarded-Prefix "";
    }}
  }}
  server {{
    listen 127.0.0.1:{TLS_PORT} ssl;
    server_name {EXCHANGE_HOST};
    ssl_certificate {tls}/{EXCHANGE_HOST}.crt;
    ssl_certificate_key {tls}/{EXCHANGE_HOST}.key;
    location / {{ proxy_pass http://127.0.0.1:{EXCHANGE_PORT}; }}
  }}
  server {{
    listen 127.0.0.1:{TLS_PORT} ssl;
    server_name {MERCHANT_HOST};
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
            ["taler-wallet-cli", f"--wallet-connection={self.wallet_sock}", *args],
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

        wallet_env = dict(os.environ)
        wallet_env["NODE_EXTRA_CA_CERTS"] = str(self.ca_file)
        self.wallet_env = wallet_env
        self._spawn(
            "wallet-serve",
            [
                "taler-wallet-cli", "--wallet-db", str(self.wallet_db),
                "--no-http", "--non-interactive", "-L", "INFO",
                "advanced", "serve", "--unix-path", str(self.wallet_sock),
            ],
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
        self._log_handles.append(withdraw_handle)
        withdraw_proc = subprocess.Popen(
            [
                "taler-wallet-cli", f"--wallet-connection={self.wallet_sock}",
                "withdraw", "--uri", withdraw_uri, "--exchange", EXCHANGE_URL,
                "--wait", "--timeout", "90s",
            ],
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
        self.settlement_logs[name] = sanitized
        if result.returncode != 0:
            detail = sanitized[-1200:]
            raise LabError(f"settlement step {name} failed rc={result.returncode}: {detail}")
        return result.returncode

    def run_online_purchase(self) -> dict[str, Any]:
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
        for tx in tx_list:
            if not isinstance(tx, dict):
                continue
            state = tx.get("txState")
            major = state.get("major") if isinstance(state, dict) else None
            if tx.get("type") == "withdrawal" and major == "done":
                withdrawal_done += 1
            info = tx.get("info")
            if (
                tx.get("type") == "payment"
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

        wallet_after, refresh_polls = self._wait_refreshed_balance(
            f"{TEST_CURRENCY}:2", timeout=30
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
        }
        if not all(flags.values()):
            raise LabError(f"T01 purchase proof flags did not all pass: {flags!r}")

        return {
            "currency": TEST_CURRENCY,
            "order_amount": ORDER_AMOUNT,
            "entitlement_bytes": PRODUCT_BYTES,
            "product": product_evidence,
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
            host="127.0.0.1",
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
        }
        self.cleanup_flags = {
            "ok": all(flags.values()),
            "flags": flags,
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
            self.start_nginx()
            bank_config = self.start_bank()
            exchange = self.start_exchange()
            merchant = self.start_merchant()
            wallet = self.run_wallet_funding()
            purchase = self.run_online_purchase()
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
