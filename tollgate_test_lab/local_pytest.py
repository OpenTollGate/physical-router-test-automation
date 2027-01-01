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
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Iterable
from pathlib import Path
from urllib.parse import urlsplit

REPO_ROOT = Path(__file__).resolve().parents[1]
LAB_DIR = Path(__file__).resolve().parent
DEFAULT_RESULTS_DIR = REPO_ROOT / "results"
DEFAULT_TIMEOUT_SECONDS = 120.0
MAX_TIMEOUT_SECONDS = 3600.0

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


def probe_docker_isolation(image: str, timeout: float) -> None:
    """Prove Docker can run a network-none container from the pinned image."""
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


def run_request(request: LabRequest) -> int:
    started = _dt.datetime.now(_dt.timezone.utc)
    run_id = request.run_id or started.strftime("%Y%m%dT%H%M%SZ")
    results_dir = Path(request.results_dir) / run_id
    if results_dir.exists():
        print(f"REFUSED: run artifact directory already exists: {results_dir}", file=sys.stderr)
        return 2

    pytest_args = build_pytest_args(request)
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

    with RunSession() as session:
        scratch_path = str(session.scratch_dir)
        env["TMPDIR"] = scratch_path
        env["TEMP"] = scratch_path
        env["TMP"] = scratch_path
        try:
            proc = subprocess.Popen(
                pytest_args,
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
        except Exception as exc:  # noqa: BLE001 - always record + clean up
            failure_reason = sanitize_text(f"{type(exc).__name__}: {exc}")
            pytest_rc = None
        finally:
            if "proc" in locals() and proc.poll() is None:
                _terminate_process_group(proc)

    teardown = session.teardown
    cleanup_ok = session.cleanup_ok
    scratch_removed = bool(scratch_path) and not Path(scratch_path).exists()

    if timed_out:
        status = "TIMEOUT"
        exit_code = 124
    elif failure_reason is not None or pytest_rc not in (0,):
        status = "FAIL"
        exit_code = pytest_rc if isinstance(pytest_rc, int) and pytest_rc > 0 else 1
    elif not cleanup_ok or not scratch_removed:
        status = "FAIL"
        exit_code = 1
        failure_reason = "cleanup/teardown did not complete cleanly"
    else:
        status = "PASS"
        exit_code = 0

    finished = _dt.datetime.now(_dt.timezone.utc)
    record: dict[str, object] = {
        "schema_version": 1,
        "campaign": "taler-isoc-2027-01-20",
        "run_id": run_id,
        "suite": request.suite,
        "evidence_class": "unit" if request.suite == "unit" else "real",
        "real_checkout": request.suite == "real",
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
        "pytest_command": pytest_args,
        "manifest": _git_manifest(),
        "teardown": teardown,
        "cleanup_ok": cleanup_ok and scratch_removed,
        "scratch_dir": scratch_path,
        "scratch_removed": scratch_removed,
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
