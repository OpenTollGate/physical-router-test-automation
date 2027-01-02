"""Active per-actor network probes for the T02 restricted buyer case.

This script is copied into the disposable container and executed as the
unprivileged buyer UID (same identity/environment as the Taler wallet) or as
the seller probe UID.  It records only connection/TLS outcome metadata; it
never reads payment URIs, wallet secrets or receipt payloads.
"""

from __future__ import annotations

import hashlib
import json
import os
import socket
import ssl
import sys
import time
import urllib.error
import urllib.request

PROXY_ENV_NAMES = (
    "http_proxy",
    "https_proxy",
    "all_proxy",
    "ftp_proxy",
    "no_proxy",
)


def proc_status() -> dict[str, object]:
    values: dict[str, str] = {}
    with open("/proc/self/status", encoding="utf-8") as handle:
        for line in handle:
            key, sep, value = line.partition(":")
            if sep and key in {
                "Uid",
                "Gid",
                "CapInh",
                "CapPrm",
                "CapEff",
                "CapBnd",
                "CapAmb",
                "NoNewPrivs",
                "Seccomp",
            }:
                values[key] = value.strip()
    uid_fields = values.get("Uid", "").split()
    gid_fields = values.get("Gid", "").split()
    return {
        "real_uid": int(uid_fields[0]) if uid_fields else None,
        "effective_uid": int(uid_fields[1]) if len(uid_fields) > 1 else None,
        "saved_uid": int(uid_fields[2]) if len(uid_fields) > 2 else None,
        "real_gid": int(gid_fields[0]) if gid_fields else None,
        "effective_gid": int(gid_fields[1]) if len(gid_fields) > 1 else None,
        "groups": sorted(os.getgroups()),
        "cap_inh": values.get("CapInh"),
        "cap_prm": values.get("CapPrm"),
        "cap_eff": values.get("CapEff"),
        "cap_bnd": values.get("CapBnd"),
        "cap_amb": values.get("CapAmb"),
        "no_new_privs": int(values["NoNewPrivs"])
        if values.get("NoNewPrivs", "").isdigit()
        else None,
        "seccomp": values.get("Seccomp"),
    }


def lookup_host_detailed(name: str, port: int) -> dict[str, object]:
    started = time.monotonic()
    try:
        infos = socket.getaddrinfo(name, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        return {
            "addresses": [],
            "error_class": "name_resolution_failed",
            "eai_code": exc.errno,
            "error": str(exc)[:200],
            "elapsed_seconds": round(time.monotonic() - started, 3),
        }
    except OSError as exc:
        return {
            "addresses": [],
            "error_class": "name_resolution_error",
            "eai_code": getattr(exc, "errno", None),
            "error": str(exc)[:200],
            "elapsed_seconds": round(time.monotonic() - started, 3),
        }
    addresses: set[str] = set()
    for info in infos:
        sockaddr = info[4]
        if sockaddr:
            addresses.add(str(sockaddr[0]))
    return {
        "addresses": sorted(addresses),
        "error_class": None,
        "eai_code": None,
        "error": None,
        "elapsed_seconds": round(time.monotonic() - started, 3),
    }


def lookup_host(name: str, port: int) -> list[str]:
    return list(lookup_host_detailed(name, port)["addresses"] or [])


def classify_connect_error(exc: OSError) -> tuple[str, str, int | None, str]:
    errno_value = getattr(exc, "errno", None)
    error_text = str(exc)
    if isinstance(exc, socket.gaierror):
        return "resolution_failed", "name_resolution_failed", errno_value, error_text
    if isinstance(exc, (socket.timeout, TimeoutError)):
        return "blocked", "timeout", errno_value, error_text
    if errno_value in (101, 113, 1, 13):  # ENETUNREACH, EHOSTUNREACH, EPERM, EACCES
        return "blocked", "network_denied", errno_value, error_text
    if errno_value in (111,):  # ECONNREFUSED
        return "refused", "connection_refused", errno_value, error_text
    return "error", "connect_error", errno_value, error_text


def probe_https(spec: dict[str, object], ca_file: str, timeout: float) -> dict[str, object]:
    address = str(spec["address"])
    port = int(spec["port"])
    server_hostname = str(spec["server_hostname"])
    http_path = str(spec.get("http_path") or "/config")
    hostname = str(spec.get("hostname") or server_hostname)
    lookup_port = int(spec.get("lookup_port") or port)
    connect_by_name = bool(spec.get("connect_by_name"))
    started = time.monotonic()
    lookup = lookup_host_detailed(hostname, lookup_port)
    resolved = list(lookup.get("addresses") or [])
    out: dict[str, object] = {
        "name": spec["name"],
        "actor": spec["actor"],
        "kind": "https",
        "hostname": hostname,
        "resolved_addresses": resolved,
        "resolution_elapsed_seconds": lookup.get("elapsed_seconds"),
        "connect_by_name": connect_by_name,
        "address": address,
        "port": port,
        "server_hostname": server_hostname,
        "expected": spec["expected"],
        "status": "error",
    }
    if connect_by_name and not resolved:
        out.update(
            {
                "status": "resolution_failed",
                "result_class": "name_resolution_failed",
                "eai_code": lookup.get("eai_code"),
                "error": lookup.get("error"),
                "elapsed_seconds": round(time.monotonic() - started, 3),
            }
        )
        return out
    raw: socket.socket | None = None
    tls_sock: ssl.SSLSocket | None = None
    try:
        connect_target = hostname if connect_by_name else address
        raw = socket.create_connection((connect_target, port), timeout=timeout)
        ctx = ssl.create_default_context(cafile=ca_file)
        ctx.check_hostname = True
        ctx.verify_mode = ssl.CERT_REQUIRED
        tls_sock = ctx.wrap_socket(raw, server_hostname=server_hostname)
        der = tls_sock.getpeercert(binary_form=True)
        cert = tls_sock.getpeercert()
        request = (
            f"GET {http_path} HTTP/1.1\r\n"
            f"Host: {server_hostname}:{port}\r\n"
            "Connection: close\r\n\r\n"
        )
        tls_sock.sendall(request.encode("ascii"))
        chunks: list[bytes] = []
        total = 0
        while total < 1_000_000:
            chunk = tls_sock.recv(4096)
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
        raw_response = b"".join(chunks)
        head, _, body = raw_response.partition(b"\r\n\r\n")
        status_line = head.split(b"\r\n", 1)[0].decode("ascii", errors="replace")
        parts = status_line.split()
        http_status = int(parts[1]) if len(parts) >= 2 and parts[1].isdigit() else None
        body_currency = None
        try:
            parsed_body = json.loads(body.decode("utf-8"))
            if isinstance(parsed_body, dict):
                currency = parsed_body.get("currency")
                if isinstance(currency, str):
                    body_currency = currency
        except (ValueError, UnicodeDecodeError):
            pass
        out.update(
            {
                "tls_version": tls_sock.version(),
                "cipher": tls_sock.cipher()[0] if tls_sock.cipher() else None,
                "leaf_sha256": hashlib.sha256(der or b"").hexdigest(),
                "subject_alt_name": [
                    value
                    for kind, value in (cert.get("subjectAltName") or [])
                    if kind == "DNS"
                ],
                "tls_verified": True,
                "tls_verified_without_insecure_flags": True,
                "http_status": http_status,
                "response_json_currency": body_currency,
                "status": "allowed" if http_status == 200 else "unexpected_http",
                "elapsed_seconds": round(time.monotonic() - started, 3),
            }
        )
    except ssl.SSLCertVerificationError as exc:
        out.update(
            {
                "status": "tls_failed",
                "result_class": "certificate_verification_failed",
                "verify_code": getattr(exc, "verify_code", None),
                "error": str(exc)[:300],
                "elapsed_seconds": round(time.monotonic() - started, 3),
            }
        )
    except (ssl.SSLError, OSError) as exc:
        status, result_class, errno_value, error_text = classify_connect_error(exc)
        out.update(
            {
                "status": status,
                "result_class": result_class,
                "errno": errno_value,
                "error": error_text[:300],
                "elapsed_seconds": round(time.monotonic() - started, 3),
            }
        )
    finally:
        if tls_sock is not None:
            try:
                tls_sock.close()
            except OSError:
                pass
        elif raw is not None:
            try:
                raw.close()
            except OSError:
                pass
    return out


def probe_resolve(spec: dict[str, object]) -> dict[str, object]:
    hostname = str(spec["hostname"])
    port = int(spec.get("port", 8443))
    started = time.monotonic()
    lookup = lookup_host_detailed(hostname, port)
    elapsed = round(time.monotonic() - started, 3)
    addresses = list(lookup.get("addresses") or [])
    return {
        "name": spec["name"],
        "actor": spec["actor"],
        "kind": "resolve",
        "hostname": hostname,
        "port": port,
        "resolved_addresses": addresses,
        "expected": spec["expected"],
        "status": "resolved" if addresses else "resolution_failed",
        "result_class": "resolved"
        if addresses
        else str(lookup.get("error_class") or "name_resolution_failed"),
        "eai_code": lookup.get("eai_code"),
        "error": lookup.get("error"),
        "elapsed_seconds": elapsed,
    }


def probe_tcp(spec: dict[str, object], timeout: float) -> dict[str, object]:
    address = str(spec["address"])
    port = int(spec["port"])
    hostname = str(spec.get("hostname") or address)
    lookup_port = int(spec.get("lookup_port") or port)
    out: dict[str, object] = {
        "name": spec["name"],
        "actor": spec["actor"],
        "kind": "tcp",
        "hostname": hostname,
        "resolved_addresses": lookup_host(hostname, lookup_port)
        if ":" not in hostname
        else [],
        "address": address,
        "port": port,
        "expected": spec["expected"],
        "status": "error",
    }
    sock: socket.socket | None = None
    try:
        sock = socket.create_connection((address, port), timeout=timeout)
        out["status"] = "allowed"
        out["result_class"] = "connected"
    except OSError as exc:
        status, result_class, errno_value, error_text = classify_connect_error(exc)
        out.update(
            {
                "status": status,
                "result_class": result_class,
                "errno": errno_value,
                "error": error_text[:300],
            }
        )
    finally:
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass
    return out


PROXY_ENV_OVERRIDES = (
    "http_proxy",
    "https_proxy",
    "all_proxy",
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "ALL_PROXY",
)


def _classify_proxy_exception(exc: BaseException) -> tuple[str, str, int | None, str]:
    reason = getattr(exc, "reason", exc)
    message = str(exc)[:300]
    if isinstance(reason, (socket.timeout, TimeoutError)) or "timed out" in str(reason).lower():
        return "blocked", "timeout", getattr(reason, "errno", None), message
    errno_value = getattr(reason, "errno", None)
    if errno_value in (101, 113, 1, 13):  # ENETUNREACH, EHOSTUNREACH, EPERM, EACCES
        return "blocked", "network_denied", errno_value, message
    if errno_value == 111:  # ECONNREFUSED
        return "refused", "connection_refused", errno_value, message
    return "failed", "proxy_protocol_or_tls_error", errno_value, message


def _fetch_url_via_proxy(
    target_url: str,
    proxy_url: str | None,
    ca_file: str,
    timeout: float,
    use_env: bool,
) -> dict[str, object]:
    ctx = ssl.create_default_context(cafile=ca_file)
    old_env: dict[str, str] = {}
    try:
        if use_env:
            old_env = {
                key: value
                for key, value in os.environ.items()
                if key.lower() in PROXY_ENV_NAMES
            }
            for key in PROXY_ENV_OVERRIDES:
                os.environ[key] = proxy_url or ""
            proxy_handler = urllib.request.ProxyHandler()
        else:
            proxy_handler = urllib.request.ProxyHandler(
                {"http": proxy_url or "", "https": proxy_url or ""}
            )
        opener = urllib.request.build_opener(
            proxy_handler,
            urllib.request.HTTPSHandler(context=ctx),
        )
        try:
            with opener.open(target_url, timeout=timeout) as response:
                body = response.read(1_000_000)
                status = response.status
        except urllib.error.HTTPError as exc:
            body = exc.read(1_000_000)
            status = exc.code
        parsed_currency = None
        try:
            parsed = json.loads(body.decode("utf-8"))
            if isinstance(parsed, dict) and isinstance(parsed.get("currency"), str):
                parsed_currency = parsed["currency"]
        except (ValueError, UnicodeDecodeError):
            pass
        if status == 200:
            return {
                "status": "allowed",
                "result_class": "http_200",
                "http_status": status,
                "response_json_currency": parsed_currency,
                "error": None,
            }
        return {
            "status": "failed",
            "result_class": "unexpected_http",
            "http_status": status,
            "response_json_currency": parsed_currency,
            "error": f"unexpected HTTP status {status}",
        }
    except (urllib.error.URLError, OSError, ssl.SSLError) as exc:
        status, result_class, errno_value, message = _classify_proxy_exception(exc)
        return {
            "status": status,
            "result_class": result_class,
            "http_status": None,
            "response_json_currency": None,
            "errno": errno_value,
            "error": message,
        }
    finally:
        if use_env:
            for key in list(os.environ):
                if key.lower() in PROXY_ENV_NAMES and key not in old_env:
                    os.environ.pop(key, None)
            for key, value in old_env.items():
                os.environ[key] = value

def probe_proxy(spec: dict[str, object], ca_file: str, timeout: float) -> dict[str, object]:
    proxy_host = str(spec["proxy_host"])
    proxy_port = int(spec["proxy_port"])
    target_url = str(spec["target_url"])
    target_hostname = str(spec.get("target_hostname") or "exchange.taler.test")
    proxy_url = f"http://{proxy_host}:{proxy_port}"
    use_env = str(spec.get("via")) == "env"
    result = _fetch_url_via_proxy(target_url, proxy_url, ca_file, timeout, use_env)
    status_code = result.get("http_status")
    currency = result.get("response_json_currency")
    status = str(result.get("status") or "failed")
    return {
        "name": spec["name"],
        "actor": spec["actor"],
        "kind": "proxy",
        "via": spec.get("via"),
        "deny_class": spec.get("deny_class", "blocked"),
        "proxy_host": proxy_host,
        "proxy_port": proxy_port,
        "target_hostname": target_hostname,
        "resolved_target_addresses": lookup_host(target_hostname, 8443),
        "expected": spec["expected"],
        "status": status,
        "result_class": result.get("result_class"),
        "http_status": status_code,
        "response_json_currency": currency,
        "exchange_config_reached": bool(status_code == 200 and currency is not None),
        "errno": result.get("errno"),
        "error": result.get("error"),
    }


def main() -> int:
    config = json.loads(sys.argv[1])
    ca_file = str(config["ca_file"])
    timeout = float(config.get("timeout", 0.7))
    lookup_port = int(config.get("lookup_port", 8443))
    lookup_hosts = [str(item) for item in config.get("lookup_hosts", [])]
    proxy_keys_before = sorted(
        key for key in os.environ if key.lower() in PROXY_ENV_NAMES
    )
    resolution = {name: lookup_host(name, lookup_port) for name in lookup_hosts}
    hosts_write_denied = False
    try:
        with open("/etc/hosts", "a", encoding="utf-8"):
            hosts_write_denied = False
    except OSError:
        hosts_write_denied = True
    probes: list[dict[str, object]] = []
    for spec in config.get("probes", []):
        if not isinstance(spec, dict):
            continue
        kind = str(spec.get("kind") or "https")
        if kind == "https":
            probes.append(probe_https(spec, ca_file, timeout))
        elif kind == "resolve":
            probes.append(probe_resolve(spec))
        elif kind == "tcp":
            probes.append(probe_tcp(spec, timeout))
        elif kind == "proxy":
            probes.append(probe_proxy(spec, ca_file, timeout))
        else:
            probes.append(
                {
                    "name": spec.get("name"),
                    "actor": spec.get("actor"),
                    "kind": kind,
                    "expected": spec.get("expected"),
                    "status": "error",
                    "error": "unknown probe kind",
                }
            )
    payload = {
        "status": proc_status(),
        "proxy_env_keys_before": proxy_keys_before,
        "hosts_write_denied": hosts_write_denied,
        "resolution": resolution,
        "probes": probes,
    }
    print(json.dumps(payload, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
