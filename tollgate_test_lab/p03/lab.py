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
        self.merchant_payto = (
            f"payto://x-taler-bank/{BANK_HOST}:{TLS_PORT}/merchant?receiver-name=Merchant"
        )
        self.master_pub = ""
        self.cleaned_up = False
        self.cleanup_flags: dict[str, object] = {}
        self.failure_text = ""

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
        conf = self.root / "merchant.conf"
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
            "default_wire_transfer_delay": {"d_us": 86400000000},
            "default_pay_delay": {"d_us": 86400000000},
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
            body={"scope": "all", "description": "p03", "duration": {"d_us": "forever"}},
            headers={"Authorization": self._basic("default", INSTANCE_PW)},
            expected=(200,),
        )
        token = ""
        if isinstance(token_resp, dict):
            token = str(token_resp.get("access_token") or "")
        if not token:
            raise LabError("merchant did not issue a private instance token")
        bearer = {"Authorization": f"Bearer {token}"}
        account_status, account_resp = self._http(
            "POST",
            f"{MERCHANT_URL}instances/default/private/accounts",
            body={"payto_uri": self.merchant_payto},
            headers=bearer,
            expected=(200, 201),
        )
        order_status, order_resp = self._http(
            "POST",
            f"{MERCHANT_URL}instances/default/private/orders",
            body={
                "order": {
                    "amount": f"{TEST_CURRENCY}:1",
                    "summary": "P03 smoke order",
                    "fulfillment_url": "taler://fulfillment-success/p03",
                }
            },
            headers=bearer,
            expected=(200, 201),
        )
        order_id = ""
        if isinstance(order_resp, dict):
            order_id = str(order_resp.get("order_id") or "")
        if not order_id:
            raise LabError("merchant order creation returned no order_id")
        detail_url = (
            f"{MERCHANT_URL}instances/default/private/orders/"
            f"{urllib.parse.quote(order_id, safe='')}"
        )
        detail_status, detail = self._http(
            "GET", detail_url, headers=bearer, expected=(200,)
        )
        order_state = ""
        order_amount = ""
        if isinstance(detail, dict):
            order_state = str(detail.get("order_status") or "")
            # Unpaid orders expose the proposal under proto_contract_terms;
            # claimed orders expose the same data as contract_terms.
            contract = detail.get("contract_terms") or detail.get("proto_contract_terms")
            if isinstance(contract, dict):
                order_amount = str(contract.get("amount") or "")
        if order_state not in {"unpaid", "claimed"}:
            raise LabError(f"unexpected private order status {order_state!r}")
        if order_amount != f"{TEST_CURRENCY}:1":
            raise LabError(f"unexpected private order amount {order_amount!r}")
        unauth_status, _ = self._http(
            "GET", detail_url, expected=(401, 403)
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
        return {
            "config": merchant_config,
            "instance_http_status": instance_status,
            "auth_http_status": token_status,
            "account_http_status": account_status,
            "order_create_http_status": order_status,
            "order_detail_status": detail_status,
            "order_detail_state": order_state,
            "order_detail_amount": order_amount,
            "order_detail_unauthorized_status": unauth_status,
            "h_wire_present": isinstance(account_resp, dict) and bool(account_resp.get("h_wire")),
        }

    # ----------------------------------------------------------------- wallet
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

        wallet_db = self.root / "wallet.sqlite3"
        wallet_sock = self.root / "wallet.sock"
        wallet_env = dict(os.environ)
        wallet_env["NODE_EXTRA_CA_CERTS"] = str(self.ca_file)
        self._spawn(
            "wallet-serve",
            [
                "taler-wallet-cli", "--wallet-db", str(wallet_db),
                "--no-http", "--non-interactive", "-L", "INFO",
                "advanced", "serve", "--unix-path", str(wallet_sock),
            ],
            env=wallet_env,
        )
        self._wait_socket(wallet_sock, timeout=30)

        def wallet(*args: str, timeout: float = 45.0) -> subprocess.CompletedProcess[str]:
            return self._run(
                ["taler-wallet-cli", f"--wallet-connection={wallet_sock}", *args],
                timeout=timeout,
                env=wallet_env,
            )

        wallet("exchanges", "update", EXCHANGE_URL, timeout=60)
        deadline = time.monotonic() + 30.0
        tos_status = ""
        update_status = ""
        list_payload: Any = None
        while time.monotonic() < deadline:
            listed = wallet("exchanges", "--json", "list", timeout=20)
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
                    wallet("exchanges", "accept-tos", EXCHANGE_URL, timeout=30)
                    time.sleep(0.5)
                    continue
            time.sleep(0.5)
        if tos_status != "accepted":
            raise LabError(
                f"wallet exchange TOS was not accepted (status={tos_status!r}, "
                f"update={update_status!r})"
            )
        balances_before = wallet("balance", "--json", timeout=20)

        withdraw_log = self.root / "wallet-withdraw.log"
        withdraw_handle = withdraw_log.open("w")
        self._log_handles.append(withdraw_handle)
        withdraw_proc = subprocess.Popen(
            [
                "taler-wallet-cli", f"--wallet-connection={wallet_sock}",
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
        balance_proc = wallet("balance", "--json", timeout=20)
        try:
            balance = json.loads(balance_proc.stdout)
        except ValueError as exc:
            raise LabError("wallet balance did not return JSON") from exc
        balances = balance.get("balances") if isinstance(balance, dict) else None
        available_values: list[str] = []
        if isinstance(balances, list):
            for entry in balances:
                if isinstance(entry, dict) and isinstance(entry.get("available"), str):
                    available_values.append(entry["available"])
        if available_values != [f"{TEST_CURRENCY}:3"]:
            raise LabError(f"unexpected wallet balance after funding: {available_values!r}")
        tx_proc = wallet("transactions", "--json", timeout=20)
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
            "withdrawal_tx_count": len(withdrawal_txs),
            "withdrawal_tx": withdrawal_txs[0],
            "balance_before_probe": bool(balances_before),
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
                    "order_create_http_status": merchant["order_create_http_status"],
                    "order_detail_status": merchant["order_detail_status"],
                    "order_detail_state": merchant["order_detail_state"],
                    "order_detail_amount": merchant["order_detail_amount"],
                    "order_detail_unauthorized_status": merchant[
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
                "tls": tls,
                "isolation": isolation,
                "cleanup": {},
            }
            report = {
                "schema_version": 1,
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
