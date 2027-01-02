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
            "private_key": "secret-private-key",
            "privateKey": "secret-private-key-camel",
            "merchant_private_order_unauthorized": True,
            "nested": {"payment_uri": "taler://pay/x", "safe": "cashuAFAKE"},
            "target": "https://lab.test/path?token=fakequery",
        }
    )
    assert obj["token"] == "[REDACTED]"
    assert obj["receipt"] == "[REDACTED]"
    assert obj["private_key"] == "[REDACTED]"
    assert obj["privateKey"] == "[REDACTED]"
    assert obj["merchant_private_order_unauthorized"] is True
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
        "schema3_report",
        "missing_merchant_unreachable",
        "unexpected_purchase_component",
        "scenario_a_merchant_paid",
        "scenario_a_wallet_balance_changed",
        "scenario_a_tls_control_failed",
        "scenario_a_retry_not_bounded",
        "scenario_a_retry_not_proven",
        "scenario_a_nginx_claim_observed",
        "scenario_a_sig_present",
        "scenario_b_not_502",
        "scenario_b_wrong_error",
        "scenario_b_not_restored",
        "timeline_unordered",
        "merchant_transfer_present",
        "bank_credit_present",
        "merchant_order_claimed",
        "merchant_order_list_paid_flag",
        "pending_retry_not_cleared",
        "wallet_payment_not_cleared",
        "aborted_purchase_row_missing",
        "missing_t03_flag",
        "restriction_not_restored",
        "private_order_exposed",
        "missing_restriction",
        "disabled_restriction_flag",
        "bad_restriction_identity",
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
        balance_three = {
            "available": "TESTKUDOS:3",
            "pending_incoming": "TESTKUDOS:0",
            "pending_outgoing": "TESTKUDOS:0",
            "scope_currency": "TESTKUDOS",
        }
        restriction_flag_names = (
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
        t02_rules = (
            "table inet t02_actor_isolation { chain output { "
            "meta skuid 2001 ip daddr 127.0.0.13 tcp dport 8443 counter accept; "
            "meta skuid 2001 counter drop; } }"
        )
        drop_all_rules = (
            "table inet t02_actor_isolation { chain output { "
            "meta skuid 2001 counter drop; } }"
        )
        product = {
            "product_id": "isoc-100mb",
            "product_name": "TollGate ISOC 100 MB entitlement",
            "description": "100 MB (100000000 bytes) transfer entitlement",
            "quantity": 100,
            "unit": "MB",
            "price": "TESTKUDOS:1",
            "entitlement_bytes": 100_000_000,
        }
        allowed_probe = {
            "expected": "allowed",
            "status": "allowed",
            "address": "127.0.0.13",
            "resolved_addresses": ["127.0.0.13"],
            "tls_verified": True,
            "tls_verified_without_insecure_flags": True,
            "http_status": 200,
            "response_json_currency": "TESTKUDOS",
        }
        final_unpaid_order = {
            "order_status": "unpaid",
            "deposit_total": "TESTKUDOS:0",
            "last_payment_present": False,
            "wired": False,
            "refunded": False,
            "order_detail_unauthorized_status": 401,
            "completed_payment_absent": True,
        }
        order_base = {
            "order_create_http_status": 200,
            "initial_order_status": "unpaid",
            "order_detail_unauthorized_status": 401,
            "order_amount": "TESTKUDOS:1",
            "entitlement_bytes": 100_000_000,
            "product": product,
            "final": dict(final_unpaid_order),
        }
        t03_flag_names = (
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
        db_pre_a = {
            "purchase_row_count": 1,
            "status_pending_downloading_proposal": True,
            "status_done": False,
            "merchant_pay_sig_present": False,
            "timestamp_successful_pay_present": False,
            "download_present": False,
            "stored_merchant_base_url_matches": True,
            "retry_row_present": True,
            "retry_last_error": {"present": True, "code": 7013},
            "retry_counter": 1,
        }
        db_pre_b = dict(db_pre_a, retry_last_error={"present": True, "code": 7002}, retry_counter=3)
        db_after = {
            "purchase_row_count": 1,
            "status_aborted_proposal_refused": True,
            "status_done": False,
            "retry_row_present": False,
            "merchant_pay_sig_present": False,
            "timestamp_successful_pay_present": False,
            "download_present": False,
            "wallet_purchase_total_rows": 1,
            "wallet_purchase_status_counts": {"AbortedProposalRefused": 1},
        }
        abort_ok = {
            "abort_exit_code": 0,
            "state_after": {"major": "aborted", "minor": "refused"},
            "task_after": {
                "task_present": False,
                "matching_task_count": 0,
                "active_task_count": 0,
            },
        }
        observation_a = {
            "bounded": True,
            "max_wait_seconds": 150.0,
            "observation_seconds": 62.0,
            "target_retry_counter": 1,
            "task_snapshot": {
                "task_present": True,
                "matching_task_count": 1,
                "retry_counter": 1,
                "first_try": {"present": True, "t_ms": 1000},
                "next_try": {"present": True, "t_ms": 2500},
                "next_retry_offset_ms": 1500,
                "last_error": {
                    "present": True,
                    "code": 7013,
                    "label": "WALLET_HTTP_REQUEST_GENERIC_TIMEOUT",
                },
            },
        }
        observation_b = {
            "bounded": True,
            "max_wait_seconds": 25.0,
            "observation_seconds": 8.0,
            "target_retry_counter": 3,
            "task_snapshot": {
                "task_present": True,
                "matching_task_count": 1,
                "retry_counter": 3,
                "first_try": {"present": True, "t_ms": 1000},
                "next_try": {"present": True, "t_ms": 4250},
                "next_retry_offset_ms": 3250,
                "last_error": {
                    "present": True,
                    "code": 7002,
                    "label": "WALLET_RECEIVED_MALFORMED_RESPONSE",
                },
            },
        }
        scenario_a = {
            "order": dict(order_base, final=dict(final_unpaid_order)),
            "pre_denial_control_probe": dict(allowed_probe),
            "pre_denial_nginx_config_counts": {"before": {"merchant.taler.test": 0}, "after": {"merchant.taler.test": 1}},
            "no_buyer_network_nft_rules": drop_all_rules,
            "denied_probe": {
                "expected": "denied",
                "status": "blocked",
                "result_class": "timeout",
                "exchange_config_reached": False,
            },
            "probe_counter_delta": {"drop_packets_delta": 1, "allow_packets_delta": 0},
            "denied_probe_nginx_config_counts": {"before": {"merchant.taler.test": 1}, "after": {"merchant.taler.test": 1}},
            "wallet_prepare": {"transaction_id": "txn:payment:proposal-a", "cli_exit_code": 0},
            "wallet_observation": observation_a,
            "wallet_claim_counter_delta": {"drop_packets_delta": 2, "allow_packets_delta": 0},
            "wallet_nginx_claim_stats": {
                "before": {"claim_requests": 0, "claim_statuses": {}, "log_lines": 1},
                "after": {"claim_requests": 0, "claim_statuses": {}, "log_lines": 1},
            },
            "wallet_nginx_config_counts": {"before": {"merchant.taler.test": 1}, "after": {"merchant.taler.test": 1}},
            "wallet_db_before_abort": db_pre_a,
            "wallet_db_after_abort": dict(db_after),
            "wallet_abort": dict(abort_ok),
            "merchant_private_snapshot_while_buyer_denied": dict(final_unpaid_order),
        }
        backend_unavailable_probe = {
            "expected": "backend_unavailable",
            "status": "unexpected_http",
            "address": "127.0.0.13",
            "tls_verified": True,
            "tls_verified_without_insecure_flags": True,
            "http_status": 502,
        }
        scenario_b = {
            "order": dict(order_base, final=dict(final_unpaid_order)),
            "pre_backend_stop_control_probe": dict(allowed_probe),
            "pre_backend_stop_counter_delta": {"allow_packets_delta": 1, "drop_packets_delta": 0},
            "pre_backend_stop_nginx_config_counts": {"before": {"merchant.taler.test": 1}, "after": {"merchant.taler.test": 2}},
            "merchant_stop": {"backend_port_closed": True, "stopped_process_count": 1},
            "backend_unavailable_probe": backend_unavailable_probe,
            "backend_unavailable_counter_delta": {"allow_packets_delta": 1, "drop_packets_delta": 0},
            "backend_unavailable_nginx_config_counts": {"before": {"merchant.taler.test": 2}, "after": {"merchant.taler.test": 3}},
            "wallet_prepare": {"transaction_id": "txn:payment:proposal-b", "cli_exit_code": 0},
            "wallet_observation": observation_b,
            "wallet_claim_counter_delta": {"allow_packets_delta": 2, "drop_packets_delta": 0},
            "wallet_nginx_claim_stats": {
                "before": {"claim_requests": 0, "claim_statuses": {}, "log_lines": 3},
                "after": {"claim_requests": 4, "claim_statuses": {"502": 4}, "log_lines": 7},
            },
            "wallet_nginx_config_counts": {"before": {"merchant.taler.test": 3}, "after": {"merchant.taler.test": 3}},
            "wallet_db_before_abort": db_pre_b,
            "wallet_db_after_abort": dict(
                db_after,
                wallet_purchase_total_rows=2,
                wallet_purchase_status_counts={"AbortedProposalRefused": 2},
            ),
            "wallet_abort": dict(abort_ok),
            "merchant_restart": {"config_http_status": 200, "config_currency": "TESTKUDOS"},
            "recovery_probe": dict(allowed_probe),
            "recovery_counter_delta": {"allow_packets_delta": 1, "drop_packets_delta": 0},
            "recovery_nginx_config_counts": {"before": {"merchant.taler.test": 3}, "after": {"merchant.taler.test": 4}},
        }
        timeline_events = (
            "pre_denial_buyer_merchant_tls_success_control",
            "buyer_drop_all_installed_and_probe_blocked",
            "wallet_timeout_and_retry_observed",
            "aborted_claim_verified_in_wallet_and_merchant_private_state",
            "t02_allow_merchant_drop_others_restored_after_scenario_a",
            "merchant_httpd_stopped_and_tls_valid_502_observed",
            "wallet_502_and_bounded_retries_observed",
            "wallet_claim_aborted_while_merchant_backend_stopped",
            "merchant_restored_and_buyer_tls_recovery_passed",
        )
        merchant_unreachable = {
            "ok": True,
            "flags": {name: True for name in t03_flag_names},
            "timeline": [{"elapsed_seconds": float(index), "phase": "fixture", "event": name} for index, name in enumerate(timeline_events)],
            "wallet_balance": {
                "before": dict(balance_three),
                "before_scenario_a_attempt": dict(balance_three),
                "after_scenario_a_attempt": dict(balance_three),
                "after_scenario_a_abort": dict(balance_three),
                "before_scenario_b_attempt": dict(balance_three),
                "after_scenario_b_attempt": dict(balance_three),
                "after_scenario_b_abort": dict(balance_three),
                "final": dict(balance_three),
            },
            "wallet_transactions": {
                "withdrawal_done_count": 1,
                "payment_transaction_count": 0,
                "done_payment_count": 0,
                "aborted_payment_count": 0,
                "aborted_refused_payment_count": 0,
                "orders": {
                    "scenario_a": {"present": False, "transaction_count": 0, "major": None, "minor": None},
                    "scenario_b": {"present": False, "transaction_count": 0, "major": None, "minor": None},
                },
            },
            "scenario_a": scenario_a,
            "scenario_b": scenario_b,
            "restore": {
                "t02_nft_rules_after_scenario_a": t02_rules,
                "t02_restriction_restored": True,
                "final_nft_rules": t02_rules,
                "final_t02_restriction_intact": True,
            },
            "merchant_private_no_payment": {
                "orders_summary": {
                    "order_count": 2,
                    "order_status_counts": {"unpaid": 2},
                    "paid_order_count": 0,
                    "claimed_order_count": 0,
                    "list_paid_flag_counts": {"false": 2},
                },
                "order_details": {
                    "scenario_a": dict(final_unpaid_order),
                    "scenario_b": dict(final_unpaid_order),
                },
                "wire_transfer_count_before": 0,
                "wire_transfers": [],
                "wire_transfer_count_after": 0,
                "bank_credit_before": {
                    "incoming_count": 1,
                    "exchange_credit_count": 0,
                    "exchange_credit_amounts": [],
                    "other_credit_count": 1,
                    "credit_account_matches_merchant": True,
                },
                "bank_credit_after": {
                    "incoming_count": 1,
                    "exchange_credit_count": 0,
                    "exchange_credit_amounts": [],
                    "other_credit_count": 1,
                    "credit_account_matches_merchant": True,
                },
                "bank_exchange_credit_count_after": 0,
            },
            "comparison_to_t02": {
                "control_case": "T02",
                "distinguishes_buyer_no_network_from_local_connected_merchant_only": True,
                "scenario_a_buyer_no_network": True,
                "scenario_b_buyer_local_merchant_connected_backend_unavailable": True,
                "t02_reachable_merchant_denied_exchange_completed_payment": True,
                "t03_unreachable_merchant_denied_purchase_not_completed": True,
            },
            "t02_restriction_flags": {name: True for name in restriction_flag_names},
        }
        report = {
            "schema_version": 4,
            "case": "T03",
            "comparison_control": "T02",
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
                "merchant_unreachable": merchant_unreachable,
                "restriction": {
                    "ok": True,
                    "flags": {name: True for name in restriction_flag_names},
                    "buyer_uid": 2001,
                    "seller_uid": 2002,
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
                    "nft_rules": t02_rules,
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
        mu = report["components"]["merchant_unreachable"]
        if mode == "invalid_report":
            report["components"]["tls"]["flags"]["untrusted_rejected"] = False
        elif mode == "schema1_report":
            report["schema_version"] = 1
        elif mode == "schema2_report":
            report["schema_version"] = 2
        elif mode == "schema3_report":
            report["schema_version"] = 3
        elif mode == "missing_merchant_unreachable":
            del report["components"]["merchant_unreachable"]
        elif mode == "unexpected_purchase_component":
            report["components"]["purchase"] = {"ok": True}
        elif mode == "scenario_a_merchant_paid":
            mu["scenario_a"]["order"]["final"]["order_status"] = "paid"
            mu["scenario_a"]["order"]["final"]["deposit_total"] = "TESTKUDOS:1"
        elif mode == "scenario_a_wallet_balance_changed":
            mu["wallet_balance"]["after_scenario_a_abort"]["available"] = "TESTKUDOS:2"
        elif mode == "scenario_a_tls_control_failed":
            mu["scenario_a"]["pre_denial_control_probe"]["tls_verified_without_insecure_flags"] = False
        elif mode == "scenario_a_retry_not_bounded":
            mu["scenario_a"]["wallet_observation"]["bounded"] = False
        elif mode == "scenario_a_retry_not_proven":
            mu["scenario_a"]["wallet_observation"]["task_snapshot"]["retry_counter"] = 0
        elif mode == "scenario_a_nginx_claim_observed":
            mu["scenario_a"]["wallet_nginx_claim_stats"]["after"]["claim_requests"] = 1
        elif mode == "scenario_a_sig_present":
            mu["scenario_a"]["wallet_db_before_abort"]["merchant_pay_sig_present"] = True
        elif mode == "scenario_b_not_502":
            mu["scenario_b"]["backend_unavailable_probe"]["http_status"] = 200
        elif mode == "scenario_b_wrong_error":
            mu["scenario_b"]["wallet_observation"]["task_snapshot"]["last_error"]["code"] = 7013
        elif mode == "scenario_b_not_restored":
            mu["scenario_b"]["recovery_probe"]["status"] = "blocked"
        elif mode == "merchant_transfer_present":
            mu["merchant_private_no_payment"]["wire_transfer_count_after"] = 1
            mu["merchant_private_no_payment"]["wire_transfers"] = [{"amount": "TESTKUDOS:1"}]
        elif mode == "bank_credit_present":
            mu["merchant_private_no_payment"]["bank_credit_after"]["exchange_credit_count"] = 1
            mu["merchant_private_no_payment"]["bank_credit_after"]["exchange_credit_amounts"] = ["TESTKUDOS:1"]
        elif mode == "merchant_order_claimed":
            mu["merchant_private_no_payment"]["orders_summary"]["claimed_order_count"] = 1
            mu["merchant_private_no_payment"]["orders_summary"]["order_status_counts"] = {"unpaid": 1, "claimed": 1}
            mu["merchant_private_no_payment"]["orders_summary"]["list_paid_flag_counts"] = {"false": 2}
        elif mode == "timeline_unordered":
            mu["timeline"][-1]["elapsed_seconds"] = 0.0
        elif mode == "merchant_order_list_paid_flag":
            mu["merchant_private_no_payment"]["orders_summary"]["list_paid_flag_counts"] = {
                "false": 1,
                "true": 1,
            }
        elif mode == "pending_retry_not_cleared":
            mu["scenario_a"]["wallet_db_after_abort"]["retry_row_present"] = True
        elif mode == "wallet_payment_not_cleared":
            mu["wallet_transactions"]["payment_transaction_count"] = 1
            mu["wallet_transactions"]["orders"]["scenario_a"] = {
                "present": True,
                "transaction_count": 1,
                "major": "aborted",
                "minor": "refused",
            }
        elif mode == "aborted_purchase_row_missing":
            mu["scenario_b"]["wallet_db_after_abort"]["wallet_purchase_status_counts"] = {
                "AbortedProposalRefused": 1
            }
        elif mode == "missing_t03_flag":
            mu["flags"]["scenario_a_pre_denial_merchant_tls_control_passed"] = False
        elif mode == "restriction_not_restored":
            mu["restore"]["final_t02_restriction_intact"] = False
        elif mode == "private_order_exposed":
            mu["scenario_a"]["order"]["final"]["order_detail_unauthorized_status"] = 200
        elif mode == "missing_restriction":
            del report["components"]["restriction"]
        elif mode == "disabled_restriction_flag":
            report["components"]["restriction"]["flags"]["buyer_exchange_ipv6_denied"] = False
        elif mode == "bad_restriction_identity":
            report["components"]["restriction"]["buyer_identity_status"]["cap_eff"] = (
                "00000000a80425fb"
            )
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
    assert record["verification"]["schema_version"] == 4
    assert record["verification"]["case"] == "T03"
    assert record["verification"]["comparison_control"] == "T02"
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
        ("schema1_report", "schema_version must be integer 4"),
        ("schema2_report", "schema_version must be integer 4"),
        ("schema3_report", "schema_version must be integer 4"),
        ("missing_merchant_unreachable", "missing component merchant_unreachable"),
        (
            "unexpected_purchase_component",
            "T03 must not include a completed T02 purchase component",
        ),
        (
            "scenario_a_merchant_paid",
            "T03 scenario_a merchant private order shows a completed payment or exposure",
        ),
        (
            "scenario_a_wallet_balance_changed",
            "T03 wallet balance snapshot after_scenario_a_abort is not unchanged TESTKUDOS:3",
        ),
        (
            "scenario_a_tls_control_failed",
            "T03 scenario_a pre-denial real TLS success control did not pass",
        ),
        (
            "scenario_a_retry_not_bounded",
            "T03 scenario_a wallet retry observation is not bounded",
        ),
        (
            "scenario_a_retry_not_proven",
            "T03 scenario_a wallet retry counter did not reach the bounded target",
        ),
        (
            "scenario_a_nginx_claim_observed",
            "T03 scenario_a buyer no-network claim reached nginx",
        ),
        (
            "scenario_a_sig_present",
            "T03 scenario_a pre-abort wallet DB does not prove an unpaid pending claim",
        ),
        (
            "scenario_b_not_502",
            "T03 scenario_b did not observe a valid-TLS HTTP 502 merchant-backend-unavailable probe",
        ),
        (
            "scenario_b_wrong_error",
            "T03 scenario_b wallet claim error code is not the expected network/timeout/502 class",
        ),
        (
            "scenario_b_not_restored",
            "T03 scenario_b recovery real TLS success control did not pass",
        ),
        (
            "merchant_transfer_present",
            "T03 merchant wire transfers show a completed payment",
        ),
        (
            "bank_credit_present",
            "T03 exchange bank credits show a completed payment",
        ),
        (
            "timeline_unordered",
            "T03 attempt timeline is not time-ordered",
        ),
        (
            "merchant_order_claimed",
            "T03 merchant private order list shows paid/claimed orders",
        ),
        (
            "merchant_order_list_paid_flag",
            "T03 merchant private order list shows paid/claimed orders",
        ),
        (
            "pending_retry_not_cleared",
            "T03 scenario_a post-abort wallet DB does not prove 1 aborted unpaid claim(s) with no retry row",
        ),
        (
            "wallet_payment_not_cleared",
            "T03 final materialized wallet transactions must contain only the prefunding withdrawal and no payment progress",
        ),
        (
            "aborted_purchase_row_missing",
            "T03 scenario_b post-abort wallet DB does not prove 2 aborted unpaid claim(s) with no retry row",
        ),
        ("missing_t03_flag", "merchant_unreachable flag scenario_a_pre_denial_merchant_tls_control_passed is not true"),
        (
            "restriction_not_restored",
            "T03 final T02 restriction table is not intact",
        ),
        (
            "private_order_exposed",
            "T03 scenario_a merchant private order shows a completed payment or exposure",
        ),
        ("missing_restriction", "missing component restriction"),
        ("disabled_restriction_flag", "restriction flag buyer_exchange_ipv6_denied is not true"),
        ("bad_restriction_identity", "buyer probe process identity is not the unprivileged buyer UID"),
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
