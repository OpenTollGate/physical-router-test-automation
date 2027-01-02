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
    flag_obj = model.sanitize_obj(
        {
            "scenario_1_wallet_db_pending_paying_no_signature": True,
            "common_no_pay_signature_or_authorization_for_pending_orders": False,
            "signature": "still-secret",
        }
    )
    assert flag_obj["scenario_1_wallet_db_pending_paying_no_signature"] is True
    assert flag_obj["common_no_pay_signature_or_authorization_for_pending_orders"] is False
    assert flag_obj["signature"] == "[REDACTED]"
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
    assert record["real_services_executed"] is False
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
    assert record["real_services_executed"] is False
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
        "schema4_report",
        "missing_merchant_exchange_denied",
        "unexpected_purchase_component",
        "legacy_restriction_component",
        "wrong_case",
        "wrong_control",
        "negative_real_checkout_true",
        "real_services_executed_false",
        "missing_real_services_executed",
        "missing_t04_flag",
        "pending_task_missing",
        "confirm_error_wrong_code",
        "task_error_wrong_http",
        "premature_merchant_paid",
        "premature_authorization_sig",
        "merchant_pay_200",
        "wrong_wallet_db_status",
        "buyer_not_online_s1",
        "seller_not_denied_s1",
        "seller_nft_missing",
        "s1_unexpected_buyer_restricted",
        "seller_probe_reached_nginx",
        "seller_counter_not_incremented",
        "buyer_not_restricted_s2",
        "buyer_merchant_not_allowed_s2",
        "buyer_probe_nginx_exchange_increased",
        "s2_buyer_drop_not_incremented",
        "buyer_proxy_bypass_reached_exchange",
        "cli_timeout_without_bound",
        "wallet_tx_done",
        "wallet_db_done",
        "pending_task_not_left",
        "restriction_table_missing_for_t05",
        "merchant_transfer_present",
        "bank_credit_present",
        "merchant_order_claimed",
        "merchant_order_list_paid_flag",
        "merchant_component_wrong",
        "timeline_unordered",
        "missing_timeline_event",
        "private_order_exposed",
        "missing_firewall_cleanup",
        "missing_nft_version",
        "bad_buyer_identity",
        "bad_seller_identity",
        "seller_role_not_least",
        "merchant_tree_not_seller",
        "merchant_process_not_seller",
        "wallet_process_not_buyer",
        "report_leaks_request_url",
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

        def balance(available, pending_outgoing):
            return {
                "available": available,
                "pending_incoming": "TESTKUDOS:0",
                "pending_outgoing": pending_outgoing,
                "scope_currency": "TESTKUDOS",
            }

        def allowed_probe(name, address="127.0.0.12"):
            return {
                "name": name,
                "expected": "allowed",
                "status": "allowed",
                "address": address,
                "resolved_addresses": [address],
                "tls_verified": True,
                "tls_verified_without_insecure_flags": True,
                "http_status": 200,
                "response_json_currency": "TESTKUDOS",
            }

        def denied_probe(name):
            return {
                "name": name,
                "expected": "denied",
                "status": "blocked",
                "result_class": "timeout",
                "exchange_config_reached": False,
            }

        def claimed_detail():
            return {
                "order_status": "claimed",
                "deposit_total": "TESTKUDOS:0",
                "last_payment_present": False,
                "wired": False,
                "refunded": False,
                "order_detail_unauthorized_status": 401,
                "completed_payment_absent": True,
            }

        product = {
            "product_id": "isoc-100mb",
            "product_name": "TollGate ISOC 100 MB entitlement",
            "description": "100 MB (100000000 bytes) transfer entitlement",
            "quantity": 100,
            "unit": "MB",
            "price": "TESTKUDOS:1",
            "entitlement_bytes": 100_000_000,
        }

        def order_obj():
            return {
                "order_create_http_status": 200,
                "initial_order_status": "unpaid",
                "order_detail_unauthorized_status": 401,
                "order_amount": "TESTKUDOS:1",
                "entitlement_bytes": 100_000_000,
                "product": dict(product),
                "final": claimed_detail(),
            }

        def task_snapshot():
            return {
                "task_present": True,
                "matching_task_count": 1,
                "active_task_count": 2,
                "retry_counter": 1,
                "first_try": {"present": True, "never": False, "t_ms": 1000},
                "next_try": {"present": True, "never": False, "t_ms": 2000},
                "next_retry_offset_ms": 1000,
                "last_error": {
                    "present": True,
                    "code": 7005,
                    "label": "WALLET_UNEXPECTED_REQUEST_ERROR",
                    "http_status": 504,
                    "merchant_error_code": 2011,
                    "request_method": "POST",
                    "has_request_url": True,
                },
            }

        def db_pending():
            return {
                "purchase_row_count": 1,
                "purchase_status": 0x01000001,
                "status_name": "PendingPaying",
                "status_pending_paying": True,
                "status_done": False,
                "status_pending_downloading_proposal": False,
                "status_aborted_proposal_refused": False,
                "status_failed_claim": False,
                "merchant_pay_sig_present": False,
                "timestamp_successful_pay_present": False,
                "download_present": True,
                "stored_merchant_base_url_matches": True,
                "retry_row_present": True,
                "retry_first_try_present": True,
                "retry_next_retry_present": True,
                "retry_last_error": {"present": True, "code": 7005},
            }

        def nft_delta(keys):
            return {
                key: {"packets_delta": 1, "bytes_delta": 100}
                for key in keys
            }

        seller_rule_text = (
            "table inet t02_actor_isolation { chain output { "
            "meta skuid 2002 ip daddr 127.0.0.12 tcp dport 8443 counter drop; "
            "meta skuid 2002 ip6 daddr ::1 tcp dport 8443 counter drop; "
            "meta skuid 2002 ip daddr 127.0.0.1 tcp dport 8081 counter drop; "
            "} }"
        )
        both_rule_text = (
            "table inet t02_actor_isolation { chain output { "
            "meta skuid 2001 ip daddr 127.0.0.13 tcp dport 8443 counter accept; "
            "meta skuid 2001 counter drop; "
            "meta skuid 2002 ip daddr 127.0.0.12 tcp dport 8443 counter drop; "
            "meta skuid 2002 ip6 daddr ::1 tcp dport 8443 counter drop; "
            "meta skuid 2002 ip daddr 127.0.0.1 tcp dport 8081 counter drop; "
            "} }"
        )
        seller_rule_counters = {
            key: {"packets": 0, "bytes": 0, "verdict": "drop"}
            for key in ('seller_exchange_drop_ipv4', 'seller_exchange_drop_ipv6', 'seller_exchange_drop_loopback_backend')
        }
        both_rule_counters = dict(seller_rule_counters)
        both_rule_counters.update({
            key: {"packets": 0, "bytes": 0, "verdict": "allow" if key == "buyer_allow_merchant_tls" else "drop"}
            for key in ('buyer_allow_merchant_tls', 'buyer_drop_all')
        })

        def seller_identity():
            return {
                "real_uid": 2002,
                "effective_uid": 2002,
                "real_gid": 2002,
                "effective_gid": 2002,
                "groups": [],
                "cap_eff": "0000000000000000",
                "cap_prm": "0000000000000000",
                "cap_inh": "0000000000000000",
                "no_new_privs": 1,
            }

        def buyer_identity():
            return {
                "real_uid": 2001,
                "effective_uid": 2001,
                "real_gid": 2001,
                "effective_gid": 2001,
                "groups": [],
                "cap_eff": "0000000000000000",
                "cap_prm": "0000000000000000",
                "cap_inh": "0000000000000000",
                "no_new_privs": 1,
            }

        def seller_process():
            return {
                "running": True,
                "real_uid": 2002,
                "effective_uid": 2002,
                "real_gid": 2002,
                "effective_gid": 2002,
                "cap_eff": "0000000000000000",
                "cap_prm": "0000000000000000",
                "cap_inh": "0000000000000000",
                "no_new_privs": 1,
            }

        buyer_probe_names = ('exchange_https_ipv4', 'exchange_https_ipv6', 'bank_https_ipv4', 'bank_https_ipv6', 'alternate_loopback_8443', 'exchange_backend_8081', 'bank_backend_8080', 'merchant_backend_8083', 'postgres_5432', 'dns_loopback_53', 'proxy_env_switch_exchange', 'proxy_via_merchant_exchange')
        s2_buyer_probes = [denied_probe(name) for name in buyer_probe_names]
        for entry in s2_buyer_probes:
            if entry["name"] == "proxy_via_merchant_exchange":
                entry.update({
                    "status": "failed",
                    "result_class": "proxy_protocol_or_tls_error",
                    "http_status": None,
                })
        s2_buyer_probes.append(
            allowed_probe("merchant_https_ipv4", address="127.0.0.13")
        )

        confirm_response = {
            "response_present": True,
            "result_type": "pending",
            "last_error_code": 7005,
            "last_error_http": 504,
            "merchant_error_code": 2011,
            "request_method": "POST",
            "has_request_url": True,
            "cli_exit_observed": True,
            "cli_terminated_after_bound": False,
        }
        confirm_timeout = {
            "response_present": False,
            "result_type": None,
            "last_error_code": None,
            "last_error_http": None,
            "merchant_error_code": None,
            "request_method": None,
            "has_request_url": False,
            "cli_exit_observed": False,
            "cli_terminated_after_bound": True,
        }

        observation_1 = {
            "label": "t04-s1",
            "bounded": True,
            "max_wait_seconds": 90.0,
            "observation_seconds": 35.0,
            "deadline_hit": False,
            "wallet_balance_before_attempt": balance("TESTKUDOS:3", "TESTKUDOS:0"),
            "wallet_balance_after_attempt": balance("TESTKUDOS:2", "TESTKUDOS:1"),
            "confirm_pay": dict(confirm_response),
            "task_snapshot": task_snapshot(),
            "transaction_state": {
                "type": "payment",
                "major": "pending",
                "minor": "submit-payment",
                "has_order_info": True,
            },
            "merchant_private_while_pending": claimed_detail(),
            "wallet_db_pending": db_pending(),
            "merchant_pay_log": {
                "before": {},
                "after": {},
                "delta": {
                    "pay_requests_delta": 1,
                    "status_504_delta": 1,
                    "status_200_delta": 0,
                    "phase14_delta": 1,
                },
            },
            "nft_rule_counter_delta": nft_delta(('seller_exchange_drop_ipv4', 'seller_exchange_drop_ipv6', 'seller_exchange_drop_loopback_backend')),
        }
        observation_2 = {
            "label": "t04-s2",
            "bounded": True,
            "max_wait_seconds": 90.0,
            "observation_seconds": 90.0,
            "deadline_hit": True,
            "wallet_balance_before_attempt": balance("TESTKUDOS:2", "TESTKUDOS:1"),
            "wallet_balance_after_attempt": balance("TESTKUDOS:1", "TESTKUDOS:2"),
            "confirm_pay": dict(confirm_timeout),
            "task_snapshot": dict(task_snapshot(), retry_counter=0),
            "transaction_state": {
                "type": "payment",
                "major": "pending",
                "minor": "submit-payment",
                "has_order_info": True,
            },
            "merchant_private_while_pending": claimed_detail(),
            "wallet_db_pending": db_pending(),
            "merchant_pay_log": {
                "before": {},
                "after": {},
                "delta": {
                    "pay_requests_delta": 1,
                    "status_504_delta": 1,
                    "status_200_delta": 0,
                    "phase14_delta": 1,
                },
            },
            "nft_rule_counter_delta": nft_delta(
                ('seller_exchange_drop_ipv4', 'seller_exchange_drop_ipv6', 'seller_exchange_drop_loopback_backend') + ('buyer_allow_merchant_tls', 'buyer_drop_all')
            ),
        }

        timeline_events = (
            "pre_denial_seller_exchange_and_buyer_online_controls_passed",
            "seller_exchange_denial_installed_and_merchant_restarted_as_seller",
            "seller_denied_probes_blocked_and_buyer_online_verified",
            "scenario_1_order_created_while_merchant_reachable",
            "scenario_1_wallet_claim_prepared",
            "scenario_1_wallet_pending_error_observed",
            "both_actor_exchange_denial_installed_and_buyer_merchant_reachable",
            "both_actors_exchange_denied_and_buyer_merchant_tls_reachable",
            "scenario_2_order_created_while_merchant_reachable",
            "scenario_2_wallet_claim_prepared",
            "scenario_2_wallet_pending_error_observed",
            "final_pending_state_confirmed_no_authorization_deposit_or_transfer",
        )
        pre_seller_probes = [
            allowed_probe("seller_exchange_https_ipv4", address="127.0.0.12"),
            allowed_probe("seller_exchange_https_ipv6", address="::1"),
        ]
        pre_buyer_probes = [
            allowed_probe("buyer_exchange_https_ipv4", address="127.0.0.12"),
            allowed_probe("buyer_exchange_https_ipv6", address="::1"),
            allowed_probe("buyer_bank_https_ipv4", address="127.0.0.11"),
            allowed_probe("buyer_merchant_https_ipv4", address="127.0.0.13"),
        ]
        s1_seller_denied = [
            denied_probe("seller_exchange_https_ipv4"),
            denied_probe("seller_exchange_https_ipv6"),
            denied_probe("seller_exchange_backend_8081"),
        ]
        s1_buyer_online = [
            allowed_probe("buyer_exchange_https_ipv4", address="127.0.0.12"),
            allowed_probe("buyer_exchange_https_ipv6", address="::1"),
            allowed_probe("buyer_bank_https_ipv4", address="127.0.0.11"),
            allowed_probe("buyer_merchant_https_ipv4", address="127.0.0.13"),
        ]

        actor_evidence = {
            "os_users": [
                {"name": "buyer", "uid": 2001, "gid": 2001},
                {"name": "seller", "uid": 2002, "gid": 2002},
            ],
            "seller_database_role": {
                "role_present": True,
                "role_name": "seller",
                "role_superuser": False,
                "role_createdb": False,
                "role_createrole": False,
                "role_can_login": True,
                "merchant_database_owner": "seller",
                "merchant_database_owner_matches_seller": True,
                "least_privilege": True,
            },
            "merchant_tree": {"tree_owned_by_seller": True},
            "merchant_httpd_process_identity": seller_process(),
            "merchant_keyupdate_process_identity": seller_process(),
            "wallet_process_identity": {
                "real_uid": 2001,
                "effective_uid": 2001,
                "cap_eff": "0000000000000000",
                "no_new_privs": 1,
                "wallet_db_owner_uid": 2001,
                "wallet_socket_owner_uid": 2001,
            },
        }

        denied = {
            "ok": True,
            "flags": {name: True for name in ('pre_denial_seller_exchange_and_buyer_online_controls_passed', 'scenario_1_order_created_while_merchant_reachable', 'scenario_1_initial_merchant_private_order_not_paid', 'scenario_1_seller_exchange_drop_rules_installed', 'scenario_1_merchant_restarted_under_seller_uid', 'scenario_1_seller_exchange_ipv4_ipv6_backend_denied', 'scenario_1_seller_drop_counters_incremented', 'scenario_1_seller_denied_probes_did_not_reach_exchange_nginx', 'scenario_1_buyer_otherwise_online_tls_controls_passed', 'scenario_1_wallet_claim_prepared_and_merchant_claimed', 'scenario_1_wallet_pending_task_error_observed', 'scenario_1_confirm_error_response_or_bounded_cli_timeout_recorded', 'scenario_1_merchant_pay_exchange_timeout_504_observed', 'scenario_1_wallet_db_pending_paying_no_signature', 'scenario_1_merchant_order_claimed_no_deposit_no_authorization', 'scenario_1_wallet_balance_pending_outgoing', 'scenario_1_seller_drop_counter_increased_during_pay', 'scenario_2_order_created_while_merchant_reachable', 'scenario_2_initial_merchant_private_order_not_paid', 'scenario_2_seller_and_buyer_exchange_drop_rules_installed', 'scenario_2_buyer_exchange_bank_alternate_paths_denied', 'scenario_2_buyer_merchant_tls_allowed', 'scenario_2_seller_exchange_denied', 'scenario_2_seller_denied_probes_did_not_reach_exchange_nginx', 'scenario_2_wallet_claim_prepared_and_merchant_claimed', 'scenario_2_wallet_pending_task_error_observed', 'scenario_2_confirm_error_response_or_bounded_cli_timeout_recorded', 'scenario_2_merchant_pay_exchange_timeout_504_observed', 'scenario_2_wallet_db_pending_paying_no_signature', 'scenario_2_merchant_order_claimed_no_deposit_no_authorization', 'scenario_2_wallet_balance_pending_outgoing', 'scenario_2_both_drop_counters_increased_during_pay', 'common_test_currency_only', 'common_no_completed_wallet_payment', 'common_wallet_balance_pending_matches_two_unpaid_payments', 'common_two_orders_claimed_none_paid', 'common_no_merchant_wire_transfers', 'common_no_exchange_bank_credit', 'common_no_pay_signature_or_authorization_for_pending_orders', 'common_pending_tasks_left_active_for_t05', 'common_restriction_table_present_for_t05', 'common_merchant_private_order_unauthorized', 'common_seller_uid_nonprivileged', 'common_buyer_uid_nonprivileged', 'common_seller_database_role_least_privilege', 'common_merchant_database_owned_by_seller', 'common_merchant_tree_owned_by_seller', 'common_merchant_processes_run_as_seller_uid', 'common_wallet_process_runs_as_buyer_uid')},
            "actor_evidence": actor_evidence,
            "actor_identities": {
                "buyer_identity_status": buyer_identity(),
                "seller_identity_status": seller_identity(),
            },
            "pre_denial": {
                "seller_probes": pre_seller_probes,
                "buyer_probes": pre_buyer_probes,
                "nginx_config_counts": {
                    "before": {
                        "bank.taler.test": 0,
                        "exchange.taler.test": 0,
                        "merchant.taler.test": 0,
                    },
                    "after": {
                        "bank.taler.test": 1,
                        "exchange.taler.test": 6,
                        "merchant.taler.test": 1,
                    },
                },
            },
            "wallet_balance": {
                "before": balance("TESTKUDOS:3", "TESTKUDOS:0"),
                "before_scenario_1_attempt": balance("TESTKUDOS:3", "TESTKUDOS:0"),
                "after_scenario_1_attempt": balance("TESTKUDOS:2", "TESTKUDOS:1"),
                "before_scenario_2_attempt": balance("TESTKUDOS:2", "TESTKUDOS:1"),
                "after_scenario_2_attempt": balance("TESTKUDOS:1", "TESTKUDOS:2"),
                "final": balance("TESTKUDOS:1", "TESTKUDOS:2"),
            },
            "wallet_transactions": {
                "withdrawal_done_count": 1,
                "payment_transaction_count": 2,
                "pending_payment_count": 2,
                "done_payment_count": 0,
                "aborted_payment_count": 0,
                "aborted_refused_payment_count": 0,
                "orders": {
                    "scenario_1": {
                        "present": True,
                        "transaction_count": 1,
                        "major": "pending",
                        "minor": "submit-payment",
                    },
                    "scenario_2": {
                        "present": True,
                        "transaction_count": 1,
                        "major": "pending",
                        "minor": "submit-payment",
                    },
                },
            },
            "wallet_db_final": {
                "purchase_total_rows": 2,
                "purchase_status_counts": {"PendingPaying": 2},
                "done_purchase_count": 0,
                "aborted_proposal_refused_count": 0,
                "pending_downloading_count": 0,
                "failed_claim_count": 0,
                "orders": {
                    "scenario_1": dict(db_pending()),
                    "scenario_2": dict(db_pending()),
                },
            },
            "scenario_1": {
                "order": order_obj(),
                "restriction_nft_rules": seller_rule_text,
                "restriction_rule_counters_before": dict(seller_rule_counters),
                "merchant_restart": {
                    "config_http_status": 200,
                    "config_currency": "TESTKUDOS",
                    "merchant_httpd_process_identity": seller_process(),
                    "merchant_keyupdate_process_identity": seller_process(),
                },
                "seller_denied_probes": s1_seller_denied,
                "seller_probe_rule_counter_delta": nft_delta(('seller_exchange_drop_ipv4', 'seller_exchange_drop_ipv6', 'seller_exchange_drop_loopback_backend')),
                "seller_denied_probe_nginx_config_counts": {
                    "before": {"merchant.taler.test": 1},
                    "after": {"merchant.taler.test": 1},
                },
                "buyer_online_probes": s1_buyer_online,
                "buyer_online_probe_nginx_config_counts": {
                    "before": {
                        "bank.taler.test": 1,
                        "exchange.taler.test": 6,
                        "merchant.taler.test": 1,
                    },
                    "after": {
                        "bank.taler.test": 2,
                        "exchange.taler.test": 8,
                        "merchant.taler.test": 2,
                    },
                },
                "wallet_prepare": {
                    "transaction_id": "txn:payment:scenario1",
                    "cli_exit_code": 0,
                },
                "claim_nginx_stats": {
                    "before": {"claim_requests": 0, "claim_statuses": {}},
                    "after": {"claim_requests": 1, "claim_statuses": {"200": 1}},
                },
                "merchant_private_after_prepare": claimed_detail(),
                "wallet_observation": observation_1,
            },
            "scenario_2": {
                "order": order_obj(),
                "restriction_nft_rules": both_rule_text,
                "restriction_rule_counters_before": dict(both_rule_counters),
                "buyer_denied_probes": s2_buyer_probes,
                "buyer_probe_rule_counter_delta": nft_delta(
                    ('seller_exchange_drop_ipv4', 'seller_exchange_drop_ipv6', 'seller_exchange_drop_loopback_backend') + ('buyer_allow_merchant_tls', 'buyer_drop_all')
                ),
                "buyer_probe_nginx_config_counts": {
                    "before": {
                        "bank.taler.test": 2,
                        "exchange.taler.test": 8,
                        "merchant.taler.test": 2,
                    },
                    "after": {
                        "bank.taler.test": 2,
                        "exchange.taler.test": 8,
                        "merchant.taler.test": 3,
                    },
                },
                "buyer_merchant_tls_probe": allowed_probe(
                    "merchant_https_ipv4", address="127.0.0.13"
                ),
                "seller_denied_probes": s1_seller_denied,
                "seller_denied_probe_nginx_config_counts": {
                    "before": {"merchant.taler.test": 3},
                    "after": {"merchant.taler.test": 3},
                },
                "wallet_prepare": {
                    "transaction_id": "txn:payment:scenario2",
                    "cli_exit_code": 0,
                },
                "claim_nginx_stats": {
                    "before": {"claim_requests": 1, "claim_statuses": {"200": 1}},
                    "after": {"claim_requests": 2, "claim_statuses": {"200": 2}},
                },
                "merchant_private_after_prepare": claimed_detail(),
                "wallet_observation": observation_2,
            },
            "final_pending_state": {
                "wallet_tasks": {
                    "scenario_1": task_snapshot(),
                    "scenario_2": task_snapshot(),
                },
                "wallet_transaction_states": {
                    "scenario_1": {
                        "major": "pending",
                        "minor": "submit-payment",
                    },
                    "scenario_2": {
                        "major": "pending",
                        "minor": "submit-payment",
                    },
                },
                "nft_rules": both_rule_text,
                "restriction_table_present_for_t05": True,
            },
            "merchant_private_no_payment": {
                "orders_summary": {
                    "order_count": 2,
                    "paid_order_count": 0,
                    "claimed_order_count": 2,
                    "order_status_counts": {"claimed": 2},
                    "list_paid_flag_counts": {"false": 2},
                },
                "order_details": {
                    "scenario_1": claimed_detail(),
                    "scenario_2": claimed_detail(),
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
            "comparison_to_t03": {
                "control_case": "T03",
                "distinguishes_seller_exchange_denial_from_buyer_network_denial": True,
                "scenario_1_seller_exchange_denied_buyer_online_pending_no_payment": True,
                "scenario_2_both_exchange_denied_merchant_reachable_pending_no_payment": True,
                "t03_buyer_no_network_or_merchant_unreachable_no_payment": True,
                "t04_pending_claimed_orders_leave_restoration_for_t05": True,
            },
            "timeline": [
                {
                    "elapsed_seconds": float(index),
                    "phase": "fixture",
                    "event": name,
                }
                for index, name in enumerate(timeline_events)
            ],
        }

        report = {
            "schema_version": 5,
            "case": "T04",
            "comparison_control": "T03",
            "kind": "isoc_taler_real_lab_verification",
            "run_id": env["TOLLGATE_RUN_ID"],
            "container_hostname": data["id"][:12],
            "image_ref": env["TOLLGATE_ISOLATION_IMAGE"],
            "image_id": env["TOLLGATE_ISOLATION_IMAGE_ID"],
            "status": "complete",
            "real_services_executed": True,
            "real_checkout": False,
            "versions": {
                "taler-exchange": "1.6.16-0+trixie",
                "taler-merchant": "1.6.24-0+trixie",
                "libeufin-bank": "1.6.11-0+trixie",
                "taler-wallet-cli": "1.6.46-0+trixie",
                "nftables": "1.1.3-1",
            },
            "components": {
                "wallet": {"ok": True},
                "merchant": {
                    "ok": True,
                    "t04_order_count": 2,
                    "t04_paid_order_count": 0,
                    "t04_claimed_order_count": 2,
                    "t04_order_status_counts": {"claimed": 2},
                },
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
                "merchant_exchange_denied": denied,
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
        mu = report["components"]["merchant_exchange_denied"]
        if mode == "invalid_report":
            report["components"]["tls"]["flags"]["untrusted_rejected"] = False
        elif mode == "schema1_report":
            report["schema_version"] = 1
        elif mode == "schema2_report":
            report["schema_version"] = 2
        elif mode == "schema3_report":
            report["schema_version"] = 3
        elif mode == "schema4_report":
            report["schema_version"] = 4
        elif mode == "missing_merchant_exchange_denied":
            del report["components"]["merchant_exchange_denied"]
        elif mode == "unexpected_purchase_component":
            report["components"]["purchase"] = {"ok": True}
        elif mode == "legacy_restriction_component":
            report["components"]["restriction"] = {"ok": True}
        elif mode == "wrong_case":
            report["case"] = "T03"
        elif mode == "wrong_control":
            report["comparison_control"] = "T02"
        elif mode == "negative_real_checkout_true":
            report["real_checkout"] = True
        elif mode == "real_services_executed_false":
            report["real_services_executed"] = False
        elif mode == "missing_real_services_executed":
            del report["real_services_executed"]
        elif mode == "missing_t04_flag":
            mu["flags"]["scenario_1_wallet_pending_task_error_observed"] = False
        elif mode == "pending_task_missing":
            mu["scenario_1"]["wallet_observation"]["task_snapshot"]["task_present"] = False
        elif mode == "confirm_error_wrong_code":
            mu["scenario_1"]["wallet_observation"]["confirm_pay"]["last_error_code"] = 7013
        elif mode == "task_error_wrong_http":
            mu["scenario_1"]["wallet_observation"]["task_snapshot"]["last_error"]["http_status"] = 500
        elif mode == "premature_merchant_paid":
            mu["scenario_1"]["order"]["final"]["order_status"] = "paid"
            mu["scenario_1"]["order"]["final"]["deposit_total"] = "TESTKUDOS:1"
            mu["scenario_1"]["order"]["final"]["completed_payment_absent"] = False
        elif mode == "premature_authorization_sig":
            mu["scenario_1"]["wallet_observation"]["wallet_db_pending"][
                "merchant_pay_sig_present"
            ] = True
        elif mode == "merchant_pay_200":
            mu["scenario_1"]["wallet_observation"]["merchant_pay_log"]["delta"][
                "status_200_delta"
            ] = 1
        elif mode == "wrong_wallet_db_status":
            mu["scenario_1"]["wallet_observation"]["wallet_db_pending"][
                "status_name"
            ] = "Done"
            mu["scenario_1"]["wallet_observation"]["wallet_db_pending"][
                "status_pending_paying"
            ] = False
        elif mode == "buyer_not_online_s1":
            mu["scenario_1"]["buyer_online_probes"][0]["status"] = "blocked"
        elif mode == "seller_not_denied_s1":
            mu["scenario_1"]["seller_denied_probes"][0]["status"] = "allowed"
        elif mode == "seller_nft_missing":
            mu["scenario_1"]["restriction_nft_rules"] = "table inet x { chain output { drop; } }"
        elif mode == "s1_unexpected_buyer_restricted":
            mu["scenario_1"]["restriction_nft_rules"] += " meta skuid 2001 counter drop;"
        elif mode == "seller_probe_reached_nginx":
            mu["scenario_1"]["seller_denied_probe_nginx_config_counts"]["after"][
                "exchange.taler.test"
            ] = 99
        elif mode == "seller_counter_not_incremented":
            mu["scenario_1"]["seller_probe_rule_counter_delta"][
                "seller_exchange_drop_ipv4"
            ]["packets_delta"] = 0
        elif mode == "buyer_not_restricted_s2":
            for entry in mu["scenario_2"]["buyer_denied_probes"]:
                if entry["name"] == "exchange_https_ipv4":
                    entry["status"] = "allowed"
        elif mode == "buyer_merchant_not_allowed_s2":
            mu["scenario_2"]["buyer_merchant_tls_probe"]["status"] = "blocked"
        elif mode == "buyer_probe_nginx_exchange_increased":
            mu["scenario_2"]["buyer_probe_nginx_config_counts"]["after"][
                "exchange.taler.test"
            ] += 1
        elif mode == "s2_buyer_drop_not_incremented":
            mu["scenario_2"]["buyer_probe_rule_counter_delta"]["buyer_drop_all"][
                "packets_delta"
            ] = 0
        elif mode == "buyer_proxy_bypass_reached_exchange":
            for entry in mu["scenario_2"]["buyer_denied_probes"]:
                if entry["name"] == "proxy_via_merchant_exchange":
                    entry["status"] = "allowed"
                    entry["http_status"] = 200
                    entry["exchange_config_reached"] = True
        elif mode == "cli_timeout_without_bound":
            mu["scenario_2"]["wallet_observation"]["confirm_pay"][
                "cli_terminated_after_bound"
            ] = False
        elif mode == "wallet_tx_done":
            mu["wallet_transactions"]["done_payment_count"] = 1
        elif mode == "wallet_db_done":
            mu["wallet_db_final"]["purchase_status_counts"] = {
                "PendingPaying": 1,
                "Done": 1,
            }
        elif mode == "pending_task_not_left":
            mu["final_pending_state"]["wallet_tasks"]["scenario_1"][
                "task_present"
            ] = False
        elif mode == "restriction_table_missing_for_t05":
            mu["final_pending_state"]["restriction_table_present_for_t05"] = False
        elif mode == "merchant_transfer_present":
            mu["merchant_private_no_payment"]["wire_transfer_count_after"] = 1
            mu["merchant_private_no_payment"]["wire_transfers"] = [
                {"amount": "TESTKUDOS:1"}
            ]
        elif mode == "bank_credit_present":
            mu["merchant_private_no_payment"]["bank_credit_after"][
                "exchange_credit_count"
            ] = 1
            mu["merchant_private_no_payment"]["bank_credit_after"][
                "exchange_credit_amounts"
            ] = ["TESTKUDOS:1"]
        elif mode == "merchant_order_claimed":
            mu["merchant_private_no_payment"]["orders_summary"][
                "claimed_order_count"
            ] = 1
            mu["merchant_private_no_payment"]["orders_summary"][
                "order_status_counts"
            ] = {"claimed": 1, "unpaid": 1}
        elif mode == "merchant_order_list_paid_flag":
            mu["merchant_private_no_payment"]["orders_summary"][
                "list_paid_flag_counts"
            ] = {"false": 1, "true": 1}
        elif mode == "merchant_component_wrong":
            report["components"]["merchant"]["t04_order_count"] = 1
        elif mode == "timeline_unordered":
            mu["timeline"][-1]["elapsed_seconds"] = 0.0
        elif mode == "missing_timeline_event":
            mu["timeline"] = mu["timeline"][:-1]
        elif mode == "private_order_exposed":
            mu["scenario_1"]["order"]["final"][
                "order_detail_unauthorized_status"
            ] = 200
        elif mode == "missing_firewall_cleanup":
            report["components"]["cleanup"]["firewall_table_removed"] = False
        elif mode == "missing_nft_version":
            del report["versions"]["nftables"]
        elif mode == "bad_buyer_identity":
            mu["actor_identities"]["buyer_identity_status"][
                "cap_eff"
            ] = "00000000a80425fb"
        elif mode == "bad_seller_identity":
            mu["actor_identities"]["seller_identity_status"][
                "cap_eff"
            ] = "00000000a80425fb"
        elif mode == "seller_role_not_least":
            mu["actor_evidence"]["seller_database_role"]["role_superuser"] = True
        elif mode == "merchant_tree_not_seller":
            mu["actor_evidence"]["merchant_tree"]["tree_owned_by_seller"] = False
        elif mode == "merchant_process_not_seller":
            mu["actor_evidence"]["merchant_httpd_process_identity"][
                "effective_uid"
            ] = 0
        elif mode == "wallet_process_not_buyer":
            mu["actor_evidence"]["wallet_process_identity"]["real_uid"] = 0
        elif mode == "report_leaks_request_url":
            mu["scenario_1"]["wallet_observation"]["task_snapshot"]["last_error"][
                "requestUrl"
            ] = "https://merchant.taler.test/secret"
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


def test_real_case_semantics_distinguish_service_execution_from_checkout():
    assert model.REAL_CASE_ID == "T04"
    assert model.REAL_PARENT_CONTROL == "T03"
    assert model.REAL_VERIFICATION_SCHEMA_VERSION == 5
    assert model.REAL_RUN_RECORD_SCHEMA_VERSION == 5
    assert model.REAL_CASE_EXPECTED_REAL_CHECKOUT == {
        "T01": True,
        "T02": True,
        "T03": False,
        "T04": False,
    }
    assert model.REAL_CASE_PARENT_CONTROL == {
        "T01": None,
        "T02": "T01",
        "T03": "T02",
        "T04": "T03",
    }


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
    assert record["real_services_executed"] is True
    assert record["real_checkout"] is False
    assert record["verification_valid"] is True
    assert record["cleanup_ok"] is True
    assert record["container"]["created"] is True
    assert record["container"]["isolation_valid"] is True
    assert record["container"]["started"] is True
    assert record["container"]["removed"] is True
    assert record["container"]["validation"]["cap_add"] == ["CAP_NET_ADMIN"]
    assert record["verification"]["schema_version"] == 5
    assert record["verification"]["case"] == "T04"
    assert record["verification"]["comparison_control"] == "T03"
    assert record["verification"]["real_services_executed"] is True
    assert record["verification"]["real_checkout"] is False
    assert record["verification"]["components"]["funding"]["currency"] == "TESTKUDOS"
    assert record["verification"]["components"]["merchant_exchange_denied"]["ok"] is True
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
        ("schema1_report", "schema_version must be integer 5"),
        ("schema2_report", "schema_version must be integer 5"),
        ("schema3_report", "schema_version must be integer 5"),
        ("schema4_report", "schema_version must be integer 5"),
        (
            "missing_merchant_exchange_denied",
            "missing component merchant_exchange_denied",
        ),
        (
            "unexpected_purchase_component",
            "T04 must not include a completed T02 purchase component",
        ),
        (
            "legacy_restriction_component",
            "T04 must not include legacy T03 component restriction",
        ),
        ("wrong_case", "case must be T04"),
        ("wrong_control", "comparison_control must be T03"),
        ("negative_real_checkout_true", "real_checkout must be false for case T04"),
        (
            "real_services_executed_false",
            "real_services_executed must be boolean true",
        ),
        (
            "missing_real_services_executed",
            "real_services_executed must be boolean true",
        ),
        (
            "missing_t04_flag",
            "merchant_exchange_denied flag scenario_1_wallet_pending_task_error_observed is not true",
        ),
        (
            "pending_task_missing",
            "T04 scenario_1 wallet pending payment task is not present",
        ),
        (
            "confirm_error_wrong_code",
            "T04 scenario_1 confirmPay pending/error result does not prove the exchange-timeout 504 state",
        ),
        (
            "task_error_wrong_http",
            "T04 scenario_1 wallet task error is not the expected 7005/504/2011 state",
        ),
        (
            "premature_merchant_paid",
            "T04 scenario_1 merchant private order shows a completed payment or exposure",
        ),
        (
            "premature_authorization_sig",
            "T04 scenario_1 wallet DB does not prove PendingPaying without payment signature, timestamp or authorization",
        ),
        (
            "merchant_pay_200",
            "T04 scenario_1 merchant /pay log does not prove an exchange-timeout 504",
        ),
        (
            "wrong_wallet_db_status",
            "T04 scenario_1 wallet DB does not prove PendingPaying without payment signature, timestamp or authorization",
        ),
        (
            "buyer_not_online_s1",
            "T04 scenario_1 online buyer buyer_exchange_https_ipv4 real TLS success control did not pass",
        ),
        (
            "seller_not_denied_s1",
            "T04 scenario_1 seller seller_exchange_https_ipv4 forbidden probe was not blocked at the network layer",
        ),
        (
            "seller_nft_missing",
            "T04 scenario_1 nft rules are missing 'skuid 2002'",
        ),
        (
            "s1_unexpected_buyer_restricted",
            "T04 scenario_1 rules unexpectedly restrict the online buyer",
        ),
        (
            "seller_probe_reached_nginx",
            "T04 scenario_1 seller denied probe denied probe reached nginx",
        ),
        (
            "seller_counter_not_incremented",
            "seller drop counter seller_exchange_drop_ipv4 did not increase",
        ),
        (
            "buyer_not_restricted_s2",
            "T04 scenario_2 buyer exchange_https_ipv4 forbidden probe was not blocked at the network layer",
        ),
        (
            "buyer_merchant_not_allowed_s2",
            "T04 scenario_2 buyer merchant TLS probe real TLS success control did not pass",
        ),
        (
            "buyer_probe_nginx_exchange_increased",
            "T04 scenario_2 buyer probes did not show merchant reachability with exchange/bank silence",
        ),
        (
            "s2_buyer_drop_not_incremented",
            "T04 scenario_2 buyer probe buyer drop-all counter did not increase",
        ),
        (
            "buyer_proxy_bypass_reached_exchange",
            "T04 scenario_2 buyer proxy bypass through merchant did not fail closed",
        ),
        (
            "cli_timeout_without_bound",
            "T04 scenario_2 confirmPay neither returned a pending/error result nor recorded a bounded CLI timeout",
        ),
        (
            "wallet_tx_done",
            "T04 final wallet transactions must contain the prefunding withdrawal and two pending unpaid payments only",
        ),
        (
            "wallet_db_done",
            "T04 final wallet DB must show exactly two PendingPaying purchases",
        ),
        (
            "pending_task_not_left",
            "T04 final scenario_1 pending task was not left active for T05",
        ),
        (
            "restriction_table_missing_for_t05",
            "T04 final restriction table was not retained for T05 restoration",
        ),
        (
            "merchant_transfer_present",
            "T04 merchant wire transfers show a completed payment",
        ),
        (
            "bank_credit_present",
            "T04 exchange bank credits show a completed payment",
        ),
        (
            "merchant_order_claimed",
            "T04 merchant private order list does not show two claimed unpaid orders",
        ),
        (
            "merchant_order_list_paid_flag",
            "T04 merchant private order list does not show two claimed unpaid orders",
        ),
        (
            "merchant_component_wrong",
            "merchant component does not summarize two claimed unpaid T04 orders",
        ),
        ("timeline_unordered", "T04 attempt timeline is not time-ordered"),
        (
            "missing_timeline_event",
            "T04 attempt timeline is missing event final_pending_state_confirmed_no_authorization_deposit_or_transfer",
        ),
        (
            "private_order_exposed",
            "T04 scenario_1 merchant private order shows a completed payment or exposure",
        ),
        (
            "missing_firewall_cleanup",
            "cleanup did not prove per-actor firewall table removal",
        ),
        ("missing_nft_version", "missing version evidence for nftables"),
        (
            "bad_buyer_identity",
            "T04 buyer probe process identity is not the expected unprivileged UID-scoped actor",
        ),
        (
            "bad_seller_identity",
            "T04 seller probe process identity is not the expected unprivileged UID-scoped actor",
        ),
        (
            "seller_role_not_least",
            "seller database role is not least-privilege owner of the merchant database",
        ),
        (
            "merchant_tree_not_seller",
            "merchant config/home/runtime tree is not owned by the seller UID",
        ),
        (
            "merchant_process_not_seller",
            "merchant-httpd process is not proven to run as the expected unprivileged UID",
        ),
        (
            "wallet_process_not_buyer",
            "wallet process is not proven to run as the restricted buyer UID",
        ),
        (
            "report_leaks_request_url",
            "sanitized report leaks forbidden secret marker 'requestUrl'",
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
    assert record["real_services_executed"] is False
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
    assert record["real_services_executed"] is True
    assert record["real_checkout"] is False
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
    assert record["real_services_executed"] is False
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
