"""Unit/scaffolding tests for the fail-closed isolated local pytest entry point."""

from __future__ import annotations

import ipaddress
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tollgate_test_lab import local_pytest as model

pytestmark = pytest.mark.isoc_unit

DIGEST = "registry.local/isoc-lab@sha256:" + "a" * 64


def _req(**overrides) -> model.LabRequest:
    defaults = dict(suite="unit")
    defaults.update(overrides)
    return model.LabRequest(**defaults)


def _real_req(**overrides) -> model.LabRequest:
    defaults = dict(
        suite="real",
        targets=["http://127.0.0.1:8080/"],
        allow=["127.0.0.0/8"],
        isolation="docker",
        isolation_image=DIGEST,
        timeout=10.0,
    )
    defaults.update(overrides)
    return model.LabRequest(**defaults)


def _safe_env() -> dict[str, str]:
    return model.build_safe_env()


def _run_cli(args: list[str], env: dict[str, str] | None = None, timeout: float = 30):
    return subprocess.run(
        [sys.executable, "-m", "tollgate_test_lab.local_pytest", *args],
        cwd=str(model.REPO_ROOT),
        env=env or _safe_env(),
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def _write_test(tmp_path: Path, name: str, body: str) -> Path:
    path = tmp_path / name
    path.write_text(body)
    return path


def test_unit_mode_rejects_network_targets_and_isolation():
    with pytest.raises(model.RefusalError, match="unit suite is local-only"):
        model.validate_request(
            _req(targets=["http://127.0.0.1:8080"], allow=["127.0.0.0/8"]),
            env={},
        )
    with pytest.raises(model.RefusalError, match="does not accept isolation"):
        model.validate_request(_req(isolation="docker", isolation_image=DIGEST), env={})


def test_public_allowlist_and_external_targets_refused():
    for allow, target in (
        ("0.0.0.0/0", "http://127.0.0.1/"),
        ("8.8.8.8/32", "https://8.8.8.8/"),
        ("example.com", "https://example.com/"),
        ("*", "http://127.0.0.1/"),
    ):
        with pytest.raises(model.RefusalError):
            model.validate_request(
                _real_req(targets=[target], allow=[allow]),
                env={},
                isolation_probe=lambda image, timeout: None,
            )


def test_uncovered_and_non_http_targets_refused():
    with pytest.raises(model.RefusalError, match="not covered"):
        model.validate_request(
            _real_req(targets=["http://10.1.2.3:8080/"], allow=["10.2.0.0/16"]),
            env={},
            isolation_probe=lambda image, timeout: None,
        )
    with pytest.raises(model.RefusalError, match="http"):
        model.validate_request(
            _real_req(targets=["ftp://127.0.0.1/"], allow=["127.0.0.0/8"]),
            env={},
            isolation_probe=lambda image, timeout: None,
        )
    with pytest.raises(model.RefusalError, match="not covered"):
        model.validate_request(
            _real_req(targets=["http://127.0.0.1:8080/"], allow=["10.0.0.0/8"]),
            env={},
            isolation_probe=lambda image, timeout: None,
        )


def test_real_mode_accepts_explicit_local_target_and_pinned_isolation():
    calls: list[tuple[str, float]] = []
    model.validate_request(
        _real_req(
            targets=["https://merchant.taler.test:8443/pay", "http://127.0.0.1:8080/"],
            allow=["merchant.taler.test", "127.0.0.0/8"],
        ),
        env={},
        isolation_probe=lambda image, timeout: calls.append((image, timeout)),
    )
    assert calls == [(DIGEST, 10.0)]


def test_missing_isolation_and_unpinned_image_refused():
    with pytest.raises(model.RefusalError, match="requires explicit --isolation"):
        model.validate_request(_real_req(isolation=None), env={})
    with pytest.raises(model.RefusalError, match="pinned by @sha256"):
        model.validate_request(_real_req(isolation_image=None), env={})
    with pytest.raises(model.RefusalError, match="pinned by @sha256"):
        model.validate_request(
            _real_req(isolation_image="registry.local/isoc-lab:latest"), env={}
        )


def test_isolation_probe_failure_refused():
    def failing_probe(image, timeout):
        raise model.RefusalError("isolation probe failed: daemon unavailable")

    with pytest.raises(model.RefusalError, match="daemon unavailable"):
        model.validate_request(_real_req(), env={}, isolation_probe=failing_probe)


@pytest.mark.parametrize(
    "bad_env,needle",
    [
        ({"TOLLGATE_LAB_TYPE": "physical"}, "TOLLGATE_LAB_TYPE"),
        ({"TOLLGATE_SSH_HOST": "192.168.8.1"}, "TOLLGATE_SSH_HOST"),
        ({"ROUTER_IP": "10.99.99.1"}, "ROUTER_IP"),
        ({"PHONE_SERIAL": "emulator-5554"}, "PHONE_SERIAL"),
        ({"TOLLGATE_MOCK": "1"}, "TOLLGATE_MOCK"),
        ({"TOLLGATE_VM_PROVIDER": "shc"}, "TOLLGATE_VM_PROVIDER"),
        ({"TOLLGATE_USE_HARDWARE_LOCK": "true"}, "TOLLGATE_USE_HARDWARE_LOCK"),
    ],
)
def test_hardware_cloud_mock_defaults_refused(bad_env, needle):
    with pytest.raises(model.RefusalError, match=needle):
        model.validate_request(_req(), env=bad_env)


def test_build_safe_env_scrubs_hardware_defaults():
    hostile = {
        "PATH": os.environ.get("PATH", ""),
        "TOLLGATE_LAB_TYPE": "physical",
        "TOLLGATE_SSH_HOST": "192.168.8.1",
        "ROUTER_IP": "10.99.99.1",
        "PHONE_SERIAL": "emulator-5554",
        "TOLLGATE_MOCK": "1",
        "TOLLGATE_USE_HARDWARE_LOCK": "1",
        "TOLLGATE_VM_PROVIDER": "gcloud",
        "TOLLGATE_PREFLIGHT": "auto",
        "TOLLGATE_ROUTER_ID": "bench-1",
    }
    env = model.build_safe_env(hostile)
    assert env["TOLLGATE_ISOC_LOCAL"] == "1"
    assert env["TOLLGATE_LAB_TYPE"] == "isoc-local"
    assert env["TOLLGATE_VM_PROVIDER"] == "local"
    assert env["TOLLGATE_SSH_HOST"] == ""
    assert env["ROUTER_IP"] == ""
    assert env["PHONE_SERIAL"] == ""
    assert env["TOLLGATE_MOCK"] == "0"
    assert env["TOLLGATE_USE_HARDWARE_LOCK"] == "0"
    assert env["TOLLGATE_PREFLIGHT"] == "off"
    assert "TOLLGATE_ROUTER_ID" not in env
    model.validate_env(env)


def test_timeout_bounds_refused():
    for timeout in (0, -1, model.MAX_TIMEOUT_SECONDS + 1):
        with pytest.raises(model.RefusalError, match="outside bounds"):
            model.validate_request(_req(timeout=timeout), env={})


def test_sanitize_text_and_objects_redact_tokens_and_uris():
    raw = (
        "cashuAFAKE_TOKEN_123 cashuBFAKE_TOKEN_456 "
        "taler://pay/FakeReceipt lightning:lnbc1fakeinvoice "
        "Bearer fake.jwt.token token=fake-kv Authorization: Basic fakebasic "
        "https://lab.test/x?token=fakequery&ok=1"
    )
    cleaned = model.sanitize_text(raw)
    for secret in (
        "FAKE_TOKEN_123",
        "FAKE_TOKEN_456",
        "FakeReceipt",
        "lnbc1fakeinvoice",
        "fake.jwt.token",
        "fake-kv",
        "fakebasic",
        "fakequery",
    ):
        assert secret not in cleaned
    assert "[REDACTED_CASHU_TOKEN]" in cleaned
    assert "taler://[REDACTED]" in cleaned
    obj = model.sanitize_obj(
        {
            "token": "secret-token",
            "receipt": "signed-receipt",
            "nested": {"payment_uri": "taler://pay/x", "safe": "cashuAFAKE"},
            "target": "https://lab.test/path?token=fakequery",
        }
    )
    assert obj["token"] == "[REDACTED]"
    assert obj["receipt"] == "[REDACTED]"
    assert obj["nested"]["payment_uri"] == "[REDACTED]"
    assert "FAKE" not in obj["nested"]["safe"]
    assert "fakequery" not in obj["target"]


def test_pytest_command_is_isolated_from_root_conftest():
    args = model.build_pytest_args(_req())
    assert "--noconftest" in args
    assert "--confcutdir" in args
    assert str(model.LAB_DIR / "pytest.ini") in args
    marker_at = args.index("-m", args.index("--noconftest"))
    assert args[marker_at + 1] == "isoc_unit"
    real_args = model.build_pytest_args(_real_req())
    real_marker_at = real_args.index("-m", real_args.index("--noconftest"))
    assert real_args[real_marker_at + 1] == "isoc_real"


def test_teardown_runs_remaining_hooks_after_failure_and_sanitizes_error():
    ran: list[str] = []

    def bad_cleanup():
        raise RuntimeError("cleanup failed with token=cashuAFAKE_CLEANUP")

    with model.RunSession(scratch_prefix="isoc-taler-unit-cleanup-") as session:
        scratch = session.scratch_dir
        assert scratch is not None and scratch.exists()
        session.add_cleanup("bad-hook", bad_cleanup)
        session.add_cleanup("good-hook", lambda: ran.append("good"))
    assert ran == ["good"]
    assert not session.cleanup_ok
    by_name = {entry["name"]: entry for entry in session.teardown}
    assert by_name["good-hook"]["ok"] is True
    assert by_name["bad-hook"]["ok"] is False
    assert "FAKE_CLEANUP" not in str(by_name["bad-hook"]["error"])
    assert by_name["scratch-directory"]["ok"] is True
    assert not scratch.exists()


def test_terminate_process_group_stops_process():
    proc = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(30)"],
        start_new_session=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    model._terminate_process_group(proc, grace=1.0)
    assert proc.poll() is not None


def test_cli_refuses_hardware_default_env_before_run(tmp_path):
    env = _safe_env()
    env["TOLLGATE_LAB_TYPE"] = "physical"
    result = _run_cli(
        ["--suite", "unit", "--results-dir", str(tmp_path / "results")],
        env=env,
    )
    assert result.returncode == 2
    assert "REFUSED:" in result.stderr
    assert "TOLLGATE_LAB_TYPE" in result.stderr
    assert not (tmp_path / "results").exists()


def test_cli_unit_suite_runs_without_root_deploy_session_or_hardware_defaults(tmp_path):
    probe = _write_test(
        tmp_path,
        "test_probe.py",
        """import os
import pytest

pytestmark = pytest.mark.isoc_unit

def test_no_root_hardware_conftest(request):
    fixture_names = request.session._fixturemanager._arg2fixturedefs
    assert "deploy_session" not in fixture_names
    assert not hasattr(request.session, "_tollgate_preflight_snapshot")
    assert os.environ["TOLLGATE_ISOC_LOCAL"] == "1"
    assert os.environ["TOLLGATE_LAB_TYPE"] == "isoc-local"
    assert os.environ["TOLLGATE_VM_PROVIDER"] == "local"
    assert os.environ["TOLLGATE_SSH_HOST"] == ""
    assert os.environ["ROUTER_IP"] == ""
    assert os.environ["PHONE_SERIAL"] == ""
    assert os.environ["TOLLGATE_MOCK"] == "0"
    assert os.environ["TOLLGATE_PREFLIGHT"] == "off"
""",
    )
    results = tmp_path / "results"
    result = _run_cli(
        [
            "--suite",
            "unit",
            "--test-path",
            str(probe),
            "--run-id",
            "probe",
            "--results-dir",
            str(results),
        ]
    )
    assert result.returncode == 0, result.stderr + result.stdout
    record = json.loads((results / "probe" / "run.json").read_text())
    assert record["status"] == "PASS"
    assert record["suite"] == "unit"
    assert record["evidence_class"] == "unit"
    assert record["real_checkout"] is False
    assert record["cleanup_ok"] is True
    assert not Path(record["scratch_dir"]).exists()
    assert "1 passed" in (results / "probe" / "stdout.log").read_text()


def test_cleanup_on_test_failure_and_sanitized_artifacts(tmp_path):
    failing = _write_test(
        tmp_path,
        "test_fail.py",
        """import pytest

pytestmark = pytest.mark.isoc_unit

def test_intentional_failure():
    token = "cashuA" + "FAKE_FAILURE_TOKEN"
    print(f"probe token={token} taler://pay/FakeReceipt")
    raise AssertionError("intentional P02 failure")
""",
    )
    results = tmp_path / "results"
    result = _run_cli(
        [
            "--suite",
            "unit",
            "--test-path",
            str(failing),
            "--run-id",
            "fail-case",
            "--timeout",
            "10",
            "--results-dir",
            str(results),
        ]
    )
    assert result.returncode == 1
    run_dir = results / "fail-case"
    record = json.loads((run_dir / "run.json").read_text())
    assert record["status"] == "FAIL"
    assert record["suite"] == "unit"
    assert record["evidence_class"] == "unit"
    assert record["real_checkout"] is False
    assert record["cleanup_ok"] is True
    assert record["scratch_removed"] is True
    assert not Path(record["scratch_dir"]).exists()
    teardown = {entry["name"]: entry["ok"] for entry in record["teardown"]}
    assert teardown["scratch-directory"] is True
    assert teardown["pytest-process-group"] is True
    for name in ("stdout.log", "stderr.log", "run.json"):
        text = (run_dir / name).read_text()
        assert "FAKE_FAILURE_TOKEN" not in text
        assert "FakeReceipt" not in text
    assert "[REDACTED]" in (run_dir / "stdout.log").read_text()


def test_cleanup_on_timeout(tmp_path):
    sleeper = _write_test(
        tmp_path,
        "test_sleep.py",
        """import time
import pytest

pytestmark = pytest.mark.isoc_unit

def test_intentional_timeout():
    time.sleep(30)
""",
    )
    results = tmp_path / "results"
    result = _run_cli(
        [
            "--suite",
            "unit",
            "--test-path",
            str(sleeper),
            "--run-id",
            "timeout-case",
            "--timeout",
            "1",
            "--results-dir",
            str(results),
        ],
        timeout=30,
    )
    assert result.returncode == 124
    record = json.loads((results / "timeout-case" / "run.json").read_text())
    assert record["status"] == "TIMEOUT"
    assert record["timed_out"] is True
    assert record["cleanup_ok"] is True
    assert record["scratch_removed"] is True
    assert not Path(record["scratch_dir"]).exists()
    assert record["duration_seconds"] < 15


FAKE_DOCKER_SCRIPT = r'''#!/usr/bin/env python3
import json
import os
import sys
import time
from pathlib import Path

state = Path(os.environ["FAKE_DOCKER_STATE"])
mode = os.environ.get("FAKE_DOCKER_MODE", "valid")
args = sys.argv[1:]
with (state / "calls.jsonl").open("a") as handle:
    handle.write(json.dumps(args) + "\n")

def emit(obj):
    sys.stdout.write(json.dumps(obj) + "\n")

if not args:
    sys.exit(2)
cmd = args[0]
if cmd in ("info", "kill"):
    sys.exit(0)
if cmd == "run":
    sys.exit(0)
if cmd == "image" and len(args) >= 3 and args[1] == "inspect":
    ref = args[2]
    image_id = ref.rsplit("@", 1)[1]
    repo_digests = [ref]
    if mode == "image_mismatch":
        image_id = "sha256:" + "b" * 64
        repo_digests = ["registry.local/isoc-lab@sha256:" + "b" * 64]
    emit([{"Id": image_id, "RepoDigests": repo_digests}])
    sys.exit(0)
if cmd == "create":
    cid = "c" * 64
    name = ""
    mounts = []
    extra = []
    env = []
    cap_add = []
    labels = {}
    image = ""
    i = 1
    while i < len(args):
        arg = args[i]
        if arg == "--name":
            name = args[i + 1]
            i += 2
        elif arg in ("--network", "--restart", "--workdir"):
            i += 2
        elif arg == "--cap-add":
            capability = args[i + 1].strip().upper()
            if not capability.startswith("CAP_"):
                capability = "CAP_" + capability
            cap_add.append(capability)
            i += 2
        elif arg == "--label":
            k, _, v = args[i + 1].partition("=")
            labels[k] = v
            i += 2
        elif arg == "--mount":
            spec = args[i + 1]
            parts = dict(piece.split("=", 1) for piece in spec.split(",") if "=" in piece)
            mounts.append({
                "Type": "bind",
                "Source": parts.get("source", ""),
                "Destination": parts.get("target", ""),
                "Mode": "",
                "RW": "readonly" not in spec.split(","),
                "Propagation": "rprivate",
            })
            i += 2
        elif arg == "--add-host":
            extra.append(args[i + 1])
            i += 2
        elif arg == "-e":
            env.append(args[i + 1])
            i += 2
        else:
            image = arg
            break
    image_id = image.rsplit("@", 1)[1]
    (state / "create.json").write_text(json.dumps({
        "id": cid,
        "name": name,
        "mounts": mounts,
        "extra": extra,
        "env": env,
        "cap_add": cap_add,
        "labels": labels,
        "image": image,
        "image_id": image_id,
    }))
    sys.stdout.write(cid + "\n")
    sys.exit(0)
if cmd == "inspect":
    if (state / "removed").exists():
        sys.stdout.write("[]\n")
        sys.exit(1)
    create_path = state / "create.json"
    if not create_path.exists():
        sys.stdout.write("[]\n")
        sys.exit(1)
    data = json.loads(create_path.read_text())
    cid = data["id"]
    hostname = cid[:12]
    config = {
        "Hostname": hostname,
        "Image": data["image"],
        "Env": data["env"] + ["PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"],
        "ExposedPorts": None,
        "Labels": data["labels"],
        "User": "",
        "Tty": False,
        "OpenStdin": False,
        "WorkingDir": "/lab/repo",
    }
    host_config = {
        "NetworkMode": "none",
        "PortBindings": {},
        "PublishAllPorts": False,
        "Privileged": False,
        "PidMode": "",
        "IpcMode": "private",
        "UTSMode": "",
        "UsernsMode": "",
        "Devices": [],
        "CapAdd": list(data["cap_add"]),
        "Binds": None,
        "Tmpfs": None,
        "RestartPolicy": {"Name": "no", "MaximumRetryCount": 0},
        "AutoRemove": False,
        "ExtraHosts": list(data["extra"]),
        "SecurityOpt": None,
    }
    mounts = [dict(m) for m in data["mounts"]]
    network_settings = {"Networks": {"none": {}}, "Ports": {}}
    if mode == "inspect_bad_network":
        host_config["NetworkMode"] = "bridge"
        network_settings["Networks"] = {"bridge": {}}
    elif mode == "inspect_bad_port":
        host_config["PortBindings"] = {"8443/tcp": [{"HostPort": "8443"}]}
        config["ExposedPorts"] = {"8443/tcp": {}}
        network_settings["Ports"] = {"8443/tcp": [{"HostIp": "0.0.0.0", "HostPort": "8443"}]}
    elif mode == "inspect_privileged":
        host_config["Privileged"] = True
    elif mode == "inspect_bad_mount":
        mounts.append({
            "Type": "bind",
            "Source": str(state),
            "Destination": "/var/run/docker.sock",
            "Mode": "",
            "RW": True,
            "Propagation": "rprivate",
        })
    elif mode == "inspect_repo_rw":
        for mount in mounts:
            if mount["Destination"] == "/lab/repo":
                mount["RW"] = True
    elif mode == "inspect_extra_env":
        config["Env"].append("DOCKER_HOST=tcp://host:2375")
    elif mode == "inspect_host_pid":
        host_config["PidMode"] = "host"
    elif mode == "inspect_extra_host":
        host_config["ExtraHosts"].append("evil.example:10.0.0.1")
    elif mode == "inspect_missing_cap":
        host_config["CapAdd"] = []
    elif mode == "inspect_extra_cap":
        host_config["CapAdd"].append("CAP_SYS_ADMIN")
    elif mode == "inspect_wrong_cap":
        host_config["CapAdd"] = ["CAP_SYS_ADMIN"]
    emit([{
        "Id": cid,
        "Name": "/" + data["name"],
        "Image": data["image_id"],
        "Config": config,
        "HostConfig": host_config,
        "Mounts": mounts,
        "State": {"Status": "created", "Running": False},
        "NetworkSettings": network_settings,
    }])
    sys.exit(0)
if cmd == "start":
    if mode == "timeout":
        time.sleep(30)
        sys.exit(0)
    data = json.loads((state / "create.json").read_text())
    env = {}
    for entry in data["env"]:
        key, _, value = entry.partition("=")
        env[key] = value
    out_source = next(m["Source"] for m in data["mounts"] if m["Destination"] == "/out")
    out_path = Path(out_source) / "verification.json"
    if mode == "symlink_report":
        target = state / "host-secret.txt"
        target.write_text("DO NOT READ")
        out_path.symlink_to(target)
        sys.exit(0)
    if mode in (
        "valid",
        "pytest_fail",
        "invalid_report",
        "readonly_report",
        "schema1_report",
        "schema2_report",
        "missing_purchase",
        "unpaid_purchase",
        "stale_balance",
        "wrong_bank_credit",
        "missing_restriction",
        "disabled_restriction_flag",
        "bad_restriction_identity",
        "missing_restricted_purchase_flag",
        "post_restriction_not_persisted",
        "missing_firewall_cleanup",
        "missing_nft_version",
        "proxy_bypass_reached_exchange",
        "bad_seller_identity",
    ):
        targets = json.loads(env["TOLLGATE_PROBE_TARGETS_JSON"])
        attempts = [{
            "category": item["category"],
            "host": item["host"],
            "port": item["port"],
            "status": "blocked",
            "errno": 101,
            "error": "Network is unreachable",
        } for item in targets]
        balance_after = {
            "available": "TESTKUDOS:2",
            "pending_incoming": "TESTKUDOS:0",
            "pending_outgoing": "TESTKUDOS:0",
        }
        restriction_flags = {name: True for name in (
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
        )}
        buyer_probe_names = (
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
        buyer_probes = []
        for name in buyer_probe_names:
            entry = {
                "name": name,
                "actor": "buyer",
                "expected": "denied",
                "status": "blocked",
                "result_class": "timeout",
                "exchange_config_reached": False,
            }
            if name == "proxy_via_merchant_exchange":
                entry.update({
                    "status": "failed",
                    "result_class": "proxy_protocol_or_tls_error",
                    "http_status": None,
                    "deny_class": "no_exchange_reach",
                })
            buyer_probes.append(entry)
        buyer_probes.append({
            "name": "merchant_https_ipv4",
            "actor": "buyer",
            "expected": "allowed",
            "status": "allowed",
            "address": "127.0.0.13",
            "resolved_addresses": ["127.0.0.13"],
            "tls_verified": True,
            "tls_verified_without_insecure_flags": True,
            "http_status": 200,
            "response_json_currency": "TESTKUDOS",
        })
        seller_probes = [{
            "name": name,
            "actor": "seller",
            "expected": "allowed",
            "status": "allowed",
            "tls_verified": True,
            "http_status": 200,
            "response_json_currency": "TESTKUDOS",
        } for name in (
            "seller_exchange_https_ipv4",
            "seller_exchange_https_ipv6",
        )]
        report = {
            "schema_version": 3,
            "case": "T02",
            "comparison_control": "T01",
            "kind": "isoc_taler_real_lab_verification",
            "run_id": env["TOLLGATE_RUN_ID"],
            "container_hostname": data["id"][:12],
            "image_ref": env["TOLLGATE_ISOLATION_IMAGE"],
            "image_id": env["TOLLGATE_ISOLATION_IMAGE_ID"],
            "status": "complete",
            "versions": {
                "taler-exchange": "1.6.16-0+trixie",
                "taler-merchant": "1.6.24-0+trixie",
                "libeufin-bank": "1.6.11-0+trixie",
                "taler-wallet-cli": "1.6.46-0+trixie",
                "nftables": "1.1.3-1",
            },
            "components": {
                "wallet": {"ok": True},
                "merchant": {"ok": True},
                "exchange": {"ok": True},
                "funding": {
                    "ok": True,
                    "currency": "TESTKUDOS",
                    "flags": {
                        "test_currency_only": True,
                        "wallet_withdrawal_completed": True,
                        "positive_balance": True,
                    },
                },
                "purchase": {
                    "ok": True,
                    "currency": "TESTKUDOS",
                    "order_amount": "TESTKUDOS:1",
                    "entitlement_bytes": 100_000_000,
                    "restricted": True,
                    "restriction_context": {
                        "buyer_identity_nonprivileged": True,
                        "wallet_process_runs_as_buyer_uid": True,
                        "buyer_exchange_ipv4_denied": True,
                        "buyer_exchange_ipv6_denied": True,
                        "buyer_merchant_tls_allowed": True,
                        "buyer_local_resolution_only": True,
                        "firewall_counters_show_buyer_drops": True,
                        "exchange_denied_before_and_through_checkout": True,
                    },
                    "refresh_observation": {
                        "wallet_transaction_types": [
                            {"type": "withdrawal", "major": "done", "minor": None},
                            {"type": "payment", "major": "done", "minor": None},
                        ],
                        "refresh_transactions": [],
                        "refresh_transaction_count": 0,
                        "refresh_attempted": False,
                        "refresh_or_change_pending": False,
                        "exchange_denied_during_checkout": True,
                        "exchange_unreachable_if_refresh_attempted": True,
                        "checkout_proven_independently_of_refresh": True,
                        "denied_refresh_not_conflated_with_checkout_failure": True,
                        "balance_after_checkout": dict(balance_after),
                    },
                    "product": {
                        "product_id": "isoc-100mb",
                        "product_name": "TollGate ISOC 100 MB entitlement",
                        "description": "100 MB (100000000 bytes) transfer entitlement",
                        "quantity": 100,
                        "unit": "MB",
                        "price": "TESTKUDOS:1",
                        "entitlement_bytes": 100_000_000,
                    },
                    "merchant_paid_order": {
                        "order_status": "paid",
                        "deposit_total": "TESTKUDOS:1",
                        "wired": True,
                    },
                    "wallet_payment": {
                        "tx_state_major": "done",
                        "merchant_pay_attestation_stored": True,
                        "contract_terms_match": True,
                        "order_id_match": True,
                        "contract_hash_present": True,
                    },
                    "balance": {
                        "before": {
                            "available": "TESTKUDOS:3",
                            "pending_incoming": "TESTKUDOS:0",
                            "pending_outgoing": "TESTKUDOS:0",
                        },
                        "after": dict(balance_after),
                    },
                    "settlement": {
                        "aggregator_exit_code": 0,
                        "transfer_exit_code": 0,
                        "wirewatch_exit_code": 0,
                        "depositcheck_exit_code": 0,
                        "reconciliation_exit_code": 0,
                        "merchant_wire_transfers_count": 1,
                        "bank_credit_incoming_count": 2,
                        "bank_credit_exchange_count": 1,
                        "bank_credit_exchange_amount": "TESTKUDOS:1",
                        "bank_credit_other_incoming_count": 1,
                        "bank_credit_subject_matches_exchange": True,
                        "bank_credit_credit_account_matches_merchant": True,
                    },
                    "flags": {
                        "test_currency_only": True,
                        "order_100mb_entitlement": True,
                        "wallet_payment_completed": True,
                        "wallet_confirmation_verified": True,
                        "merchant_authenticated_paid_status": True,
                        "merchant_deposit_confirmed": True,
                        "merchant_settlement_wired": True,
                        "wallet_balance_and_pending_refreshed": True,
                        "restricted_checkout_while_exchange_denied": True,
                    },
                },
                "restriction": {
                    "ok": True,
                    "flags": restriction_flags,
                    "buyer_uid": 2001,
                    "seller_uid": 2002,
                    "seller_identity_status": {
                        "real_uid": 2002,
                        "effective_uid": 2002,
                        "real_gid": 2002,
                        "effective_gid": 2002,
                        "groups": [],
                        "cap_eff": "0000000000000000",
                        "cap_prm": "0000000000000000",
                        "cap_inh": "0000000000000000",
                        "no_new_privs": 1,
                    },
                    "wallet_process_identity": {
                        "real_uid": 2001,
                        "effective_uid": 2001,
                        "cap_eff": "0000000000000000",
                        "no_new_privs": 1,
                        "wallet_db_owner_uid": 2001,
                        "wallet_socket_owner_uid": 2001,
                    },
                    "buyer_identity_status": {
                        "real_uid": 2001,
                        "effective_uid": 2001,
                        "real_gid": 2001,
                        "effective_gid": 2001,
                        "groups": [],
                        "cap_eff": "0000000000000000",
                        "cap_prm": "0000000000000000",
                        "cap_inh": "0000000000000000",
                        "no_new_privs": 1,
                    },
                    "proxy_env_keys": [],
                    "hosts_write_denied": True,
                    "hosts_mapping": {
                        "bank.taler.test": "127.0.0.11",
                        "exchange.taler.test": "127.0.0.12",
                        "merchant.taler.test": "127.0.0.13",
                    },
                    "resolv_conf_nameservers": [],
                    "buyer_getaddrinfo": {
                        "bank.taler.test": ["127.0.0.11"],
                        "exchange.taler.test": ["127.0.0.12"],
                        "merchant.taler.test": ["127.0.0.13"],
                    },
                    "pre_restriction_exchange_allowed": True,
                    "pre_restriction_probe": {
                        "status": "allowed",
                        "tls_verified": True,
                        "http_status": 200,
                    },
                    "buyer_probes": buyer_probes,
                    "seller_probes": seller_probes,
                    "nft_rules": (
                        "table inet t02_actor_isolation { chain output { "
                        "meta skuid 2001 ip daddr 127.0.0.13 tcp dport 8443 counter accept; "
                        "meta skuid 2001 counter drop; } }"
                    ),
                    "counters": {
                        "buyer_phase": {
                            "allow_packets_delta": 1,
                            "drop_packets_delta": 1,
                        },
                        "seller_phase": {
                            "allow_packets_delta": 0,
                            "drop_packets_delta": 0,
                        },
                    },
                    "post_purchase_check": {
                        "rules_persisted": True,
                        "probe": {"status": "blocked"},
                        "counter_delta": {"drop_packets_delta": 1},
                        "nft_rules": (
                            "meta skuid 2001 ip daddr 127.0.0.13 tcp dport 8443 "
                            "counter accept; meta skuid 2001 counter drop"
                        ),
                    },
                },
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
                },
                "isolation": {
                    "ok": True,
                    "attempts": attempts,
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
        if mode == "invalid_report":
            report["components"]["tls"]["flags"]["untrusted_rejected"] = False
        elif mode == "schema1_report":
            report["schema_version"] = 1
        elif mode == "schema2_report":
            report["schema_version"] = 2
        elif mode == "missing_purchase":
            del report["components"]["purchase"]
        elif mode == "unpaid_purchase":
            report["components"]["purchase"]["merchant_paid_order"]["order_status"] = "unpaid"
        elif mode == "stale_balance":
            report["components"]["purchase"]["balance"]["after"]["available"] = "TESTKUDOS:3"
        elif mode == "wrong_bank_credit":
            report["components"]["purchase"]["settlement"]["bank_credit_exchange_count"] = 0
        elif mode == "missing_restriction":
            del report["components"]["restriction"]
        elif mode == "disabled_restriction_flag":
            report["components"]["restriction"]["flags"]["buyer_exchange_ipv6_denied"] = False
        elif mode == "bad_restriction_identity":
            report["components"]["restriction"]["buyer_identity_status"]["cap_eff"] = (
                "00000000a80425fb"
            )
        elif mode == "missing_restricted_purchase_flag":
            report["components"]["purchase"]["flags"][
                "restricted_checkout_while_exchange_denied"
            ] = False
        elif mode == "post_restriction_not_persisted":
            report["components"]["restriction"]["post_purchase_check"][
                "rules_persisted"
            ] = False
        elif mode == "missing_firewall_cleanup":
            report["components"]["cleanup"]["firewall_table_removed"] = False
        elif mode == "missing_nft_version":
            del report["versions"]["nftables"]
        elif mode == "proxy_bypass_reached_exchange":
            for entry in report["components"]["restriction"]["buyer_probes"]:
                if entry["name"] == "proxy_via_merchant_exchange":
                    entry["status"] = "allowed"
                    entry["http_status"] = 200
                    entry["exchange_config_reached"] = True
        elif mode == "bad_seller_identity":
            report["components"]["restriction"]["seller_identity_status"][
                "cap_eff"
            ] = "00000000a80425fb"
        out_path.write_text(json.dumps(report))
        if mode == "readonly_report":
            out_path.chmod(0o444)
    sys.exit(1 if mode == "pytest_fail" else 0)
if cmd == "rm":
    (state / "removed").write_text("removed\n")
    sys.stdout.write("removed\n")
    sys.exit(0)
sys.exit(1)
'''


def _fake_docker(tmp_path: Path, monkeypatch, mode: str) -> Path:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    state = tmp_path / "docker-state"
    state.mkdir()
    script = bin_dir / "docker"
    script.write_text(FAKE_DOCKER_SCRIPT)
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}")
    monkeypatch.setenv("FAKE_DOCKER_STATE", str(state))
    monkeypatch.setenv("FAKE_DOCKER_MODE", mode)
    return state


def _docker_calls(state: Path) -> list[list[str]]:
    return [
        json.loads(line)
        for line in (state / "calls.jsonl").read_text().splitlines()
        if line.strip()
    ]


def test_real_suite_requires_verified_report_for_real_checkout(tmp_path, monkeypatch):
    state = _fake_docker(tmp_path, monkeypatch, "valid")
    results = tmp_path / "results"
    req = _real_req(results_dir=results, run_id="real-valid")
    rc = model.run_request(req)
    assert rc == 0
    run_dir = results / "real-valid"
    record = json.loads((run_dir / "run.json").read_text())
    assert record["status"] == "PASS"
    assert record["evidence_class"] == "real"
    assert record["real_checkout"] is True
    assert record["verification_valid"] is True
    assert record["cleanup_ok"] is True
    assert record["container"]["created"] is True
    assert record["container"]["isolation_valid"] is True
    assert record["container"]["started"] is True
    assert record["container"]["removed"] is True
    assert record["container"]["validation"]["cap_add"] == ["CAP_NET_ADMIN"]
    assert record["verification"]["schema_version"] == 3
    assert record["verification"]["case"] == "T02"
    assert record["verification"]["comparison_control"] == "T01"
    assert record["verification"]["components"]["funding"]["currency"] == "TESTKUDOS"
    assert record["verification"]["components"]["restriction"]["ok"] is True
    assert (run_dir / "verification.json").exists()
    calls = _docker_calls(state)
    assert any(call[:2] == ["image", "inspect"] for call in calls)
    create_call = next(call for call in calls if call[0] == "create")
    cap_index = create_call.index("--cap-add")
    assert create_call[cap_index + 1] == "NET_ADMIN"
    assert create_call[create_call.index("--network") + 1] == "none"
    assert any(call[0] == "start" for call in calls)
    assert any(call[0] == "rm" for call in calls)


@pytest.mark.parametrize(
    "mode,expected_fragment",
    [
        ("missing_report", "missing verification.json"),
        ("invalid_report", "tls flag untrusted_rejected is not true"),
        ("schema1_report", "schema_version must be integer 3"),
        ("schema2_report", "schema_version must be integer 3"),
        ("missing_purchase", "missing component purchase"),
        ("unpaid_purchase", "merchant paid status is not paid"),
        ("stale_balance", "purchase post-checkout available balance is not TESTKUDOS:2"),
        ("wrong_bank_credit", "purchase bank credit exchange count is not 1"),
        ("missing_restriction", "missing component restriction"),
        ("disabled_restriction_flag", "restriction flag buyer_exchange_ipv6_denied is not true"),
        ("bad_restriction_identity", "buyer probe process identity is not the unprivileged buyer UID"),
        (
            "missing_restricted_purchase_flag",
            "purchase flag restricted_checkout_while_exchange_denied is not true",
        ),
        (
            "post_restriction_not_persisted",
            "restriction persistence after checkout/settlement is not proven",
        ),
        ("missing_firewall_cleanup", "cleanup did not prove per-actor firewall table removal"),
        ("missing_nft_version", "missing version evidence for nftables"),
        (
            "proxy_bypass_reached_exchange",
            "buyer forbidden probe proxy_via_merchant_exchange reached the exchange",
        ),
        (
            "bad_seller_identity",
            "seller probe process identity is not the unprivileged seller UID",
        ),
    ],
)
def test_real_suite_fails_closed_when_report_missing_or_invalid(
    tmp_path, monkeypatch, mode, expected_fragment
):
    _fake_docker(tmp_path, monkeypatch, mode)
    results = tmp_path / "results"
    rc = model.run_request(_real_req(results_dir=results, run_id=f"real-{mode}"))
    assert rc == 1
    record = json.loads((results / f"real-{mode}" / "run.json").read_text())
    assert record["status"] == "FAIL"
    assert record["evidence_class"] == "unknown"
    assert record["real_checkout"] is False
    assert record["verification_valid"] is False
    assert expected_fragment in str(record["verification_error"])


def test_real_suite_replaces_readonly_report_with_sanitized_copy(tmp_path, monkeypatch):
    state = _fake_docker(tmp_path, monkeypatch, "readonly_report")
    results = tmp_path / "results"
    rc = model.run_request(_real_req(results_dir=results, run_id="real-ro"))
    assert rc == 0
    run_dir = results / "real-ro"
    record = json.loads((run_dir / "run.json").read_text())
    assert record["status"] == "PASS"
    assert record["real_checkout"] is True
    assert record["evidence_class"] == "real"
    report_path = run_dir / "verification.json"
    assert report_path.stat().st_mode & 0o200
    assert json.loads(report_path.read_text())["status"] == "complete"
    assert (state / "removed").exists()


def test_real_suite_rejects_symlinked_report_without_reading_target(tmp_path, monkeypatch):
    state = _fake_docker(tmp_path, monkeypatch, "symlink_report")
    results = tmp_path / "results"
    rc = model.run_request(_real_req(results_dir=results, run_id="real-symlink"))
    assert rc == 1
    record = json.loads((results / "real-symlink" / "run.json").read_text())
    assert record["status"] == "FAIL"
    assert record["real_checkout"] is False
    assert record["evidence_class"] == "unknown"
    assert "must not be a symlink" in str(record["verification_error"])
    target = state / "host-secret.txt"
    assert target.read_text() == "DO NOT READ"
    assert (state / "removed").exists()


def test_real_suite_pytest_failure_never_sets_real_checkout(tmp_path, monkeypatch):
    _fake_docker(tmp_path, monkeypatch, "pytest_fail")
    results = tmp_path / "results"
    rc = model.run_request(_real_req(results_dir=results, run_id="real-fail"))
    assert rc == 1
    record = json.loads((results / "real-fail" / "run.json").read_text())
    assert record["status"] == "FAIL"
    assert record["evidence_class"] == "unknown"
    assert record["real_checkout"] is False
    assert record["container"]["removed"] is True


def test_real_suite_image_digest_mismatch_refused_before_create(tmp_path, monkeypatch):
    state = _fake_docker(tmp_path, monkeypatch, "image_mismatch")
    results = tmp_path / "results"
    rc = model.run_request(_real_req(results_dir=results, run_id="real-mismatch"))
    assert rc == 1
    record = json.loads((results / "real-mismatch" / "run.json").read_text())
    assert record["status"] == "FAIL"
    assert record["evidence_class"] == "unknown"
    assert record["real_checkout"] is False
    assert "digest mismatch" in str(record["failure_reason"])
    assert not any(call[0] == "create" for call in _docker_calls(state))


@pytest.mark.parametrize(
    "mode",
    [
        "inspect_bad_network",
        "inspect_bad_port",
        "inspect_privileged",
        "inspect_bad_mount",
        "inspect_repo_rw",
        "inspect_extra_env",
        "inspect_host_pid",
        "inspect_extra_host",
        "inspect_missing_cap",
        "inspect_extra_cap",
        "inspect_wrong_cap",
    ],
)
def test_real_suite_bad_inspect_refused_before_start_and_container_removed(
    tmp_path, monkeypatch, mode
):
    state = _fake_docker(tmp_path, monkeypatch, mode)
    results = tmp_path / "results"
    rc = model.run_request(_real_req(results_dir=results, run_id=f"real-{mode}"))
    assert rc == 1
    record = json.loads((results / f"real-{mode}" / "run.json").read_text())
    assert record["status"] == "FAIL"
    assert record["evidence_class"] == "unknown"
    assert record["real_checkout"] is False
    assert record["container"]["created"] is True
    assert record["container"]["isolation_valid"] is False
    assert "container isolation validation failed" in record["container"]["isolation_error"]
    assert record["container"]["removed"] is True
    assert record["cleanup_ok"] is True
    calls = _docker_calls(state)
    assert any(call[0] == "create" for call in calls)
    assert any(call[0] == "inspect" for call in calls)
    assert any(call[0] == "rm" for call in calls)
    assert not any(call[0] == "start" for call in calls)
    assert (state / "removed").exists()


def test_real_suite_timeout_removes_container_and_never_sets_real_checkout(
    tmp_path, monkeypatch
):
    state = _fake_docker(tmp_path, monkeypatch, "timeout")
    results = tmp_path / "results"
    req = _real_req(results_dir=results, run_id="real-timeout", timeout=1.0)
    rc = model.run_request(req)
    assert rc == 124
    record = json.loads((results / "real-timeout" / "run.json").read_text())
    assert record["status"] == "TIMEOUT"
    assert record["timed_out"] is True
    assert record["evidence_class"] == "unknown"
    assert record["real_checkout"] is False
    assert record["container"]["started"] is True
    assert record["container"]["removed"] is True
    assert record["cleanup_ok"] is True
    assert record["duration_seconds"] < 15
    calls = _docker_calls(state)
    assert any(call[0] == "start" for call in calls)
    assert any(call[0] == "rm" for call in calls)
    assert (state / "removed").exists()


def test_real_suite_refuses_test_paths_outside_repository(tmp_path):
    outside = tmp_path / "outside_test.py"
    outside.write_text("def test_noop():\n    pass\n")
    with pytest.raises(model.RefusalError, match="inside the repository mount"):
        model.validate_request(
            _real_req(test_paths=[str(outside)]),
            env={},
            isolation_probe=lambda image, timeout: None,
        )


def test_container_pytest_command_maps_repo_paths_and_disables_cache():
    args = model.build_container_pytest_args(_real_req())
    assert args[:3] == ["python3", "-m", "pytest"]
    assert args[args.index("-c") + 1] == "/lab/repo/tollgate_test_lab/pytest.ini"
    assert "--noconftest" in args
    assert "-p" in args and args[args.index("-p") + 1] == "no:cacheprovider"
    marker_at = [index for index, item in enumerate(args) if item == "-m"][-1]
    assert args[marker_at + 1] == "isoc_real"
    assert "/lab/repo/tollgate_test_lab/tests" in args


def test_t02_actor_helpers_use_setpriv_and_scrub_proxy_environment():
    from tollgate_test_lab.p03 import lab

    command = lab.TalerLab._actor_command(lab.BUYER_UID, ["id", "-a"])
    assert command[:6] == [
        "setpriv",
        "--reuid=2001",
        "--regid=2001",
        "--clear-groups",
        "--no-new-privs",
        "id",
    ]
    assert command[-1] == "-a"
    cleaned = lab.TalerLab._scrub_proxy_env(
        {
            "PATH": "/usr/bin",
            "http_proxy": "http://127.0.0.1:8080",
            "HTTPS_PROXY": "http://127.0.0.1:8443",
            "all_proxy": "socks5://127.0.0.1:1080",
            "NO_PROXY": "*",
            "HOME": "/buyer",
        }
    )
    assert cleaned == {"PATH": "/usr/bin", "HOME": "/buyer"}


def test_discover_probe_targets_includes_external_and_host_or_management():
    targets = model.discover_probe_targets()
    categories = {item["category"] for item in targets}
    hosts = {item["host"] for item in targets}
    assert "external" in categories
    assert "metadata" in categories
    assert categories & {"host", "management"}
    assert "169.254.169.254" in hosts
    assert len(targets) == len({(item["host"], item["port"]) for item in targets})
    for item in targets:
        host = str(item["host"])
        if ":" in host:
            assert not ipaddress.ip_address(host).is_link_local
