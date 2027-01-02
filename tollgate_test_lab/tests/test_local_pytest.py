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
    assert "FAKE_FAILURE_TOKEN" not in result.stdout + result.stderr
    assert "FakeReceipt" not in result.stdout + result.stderr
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
    if mode == "missing_report":
        sys.exit(1)
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    if mode.startswith("t12_"):
        import t12_fixture
        report = t12_fixture.report_for_mode(mode[4:], env, data["id"])
    else:
        import t06_fixture
        report = t06_fixture.report_for_mode(mode, env, data["id"])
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
    for fixture_name in ("t06_fixture.py", "t12_fixture.py"):
        fixture_src = Path(__file__).resolve().with_name(fixture_name)
        (bin_dir / fixture_name).write_text(fixture_src.read_text())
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
    assert model.REAL_CASE_ID == "T12-T15"
    assert model.REAL_PARENT_CONTROL == "T06"
    assert model.REAL_VERIFICATION_SCHEMA_VERSION == 8
    assert model.REAL_RUN_RECORD_SCHEMA_VERSION == 8
    assert model.REAL_CASE_EXPECTED_REAL_CHECKOUT == {
        "T01": True,
        "T02": True,
        "T03": False,
        "T04": False,
        "T05": True,
        "T06": True,
        "T12-T15": True,
        "T16-T17": True,
        "T18-T20": True,
    }
    assert model.REAL_CASE_PARENT_CONTROL == {
        "T01": None,
        "T02": "T01",
        "T03": "T02",
        "T04": "T03",
        "T05": "T04",
        "T06": "T05",
        "T12-T15": "T06",
        "T16-T17": "T12-T15",
        "T18-T20": "T16-T17",
    }


def _t12_fixture_env() -> dict[str, str]:
    return {
        "TOLLGATE_RUN_ID": "t12-valid",
        "TOLLGATE_ISOLATION_IMAGE": DIGEST,
        "TOLLGATE_ISOLATION_IMAGE_ID": "sha256:" + "b" * 64,
        "TOLLGATE_PROBE_TARGETS_JSON": json.dumps(
            [
                {"category": "external", "host": "1.1.1.1", "port": 443},
                {"category": "management", "host": "192.168.50.1", "port": 22},
            ]
        ),
    }


def test_t12_schema8_report_valid_and_accepts_sanitized_shape():
    import importlib.util

    fixture_path = Path(__file__).resolve().with_name("t12_fixture.py")
    spec = importlib.util.spec_from_file_location("t12_fixture", fixture_path)
    assert spec and spec.loader
    fixture = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fixture)
    env = _t12_fixture_env()
    container_id = "c" * 64
    report = fixture.build_report(env, container_id)
    model.validate_verification_report(
        report,
        run_id=env["TOLLGATE_RUN_ID"],
        container_hostname=container_id[:12],
        image_ref=DIGEST,
        image_id=env["TOLLGATE_ISOLATION_IMAGE_ID"],
        expected_probe_count=2,
    )


@pytest.mark.parametrize(
    "mode,expected_fragment",
    [
        ("schema_version_7", "schema_version must be integer 8"),
        ("covered_ids_wrong", "covered_ids must be ['T12', 'T13', 'T14', 'T15']"),
        ("comparison_control_wrong", "comparison_control must be T06"),
        ("real_checkout_false", "real_checkout must be boolean true for case T12-T15"),
        ("host_dns_changes_true", "host_dns_changes must be false"),
        ("runtime_container_only_false", "runtime_container_only must be true"),
        ("resolver_not_loopback", "resolver evidence is not loopback-only"),
        ("resolver_policy_unbounded", "resolver evidence is not loopback-only"),
        ("missing_component", "missing component dns_tls_comparison"),
        ("legacy_component_present", "T12-T15 must not include completed T06 component network_hint_gating"),
        ("flag_false", "dns_tls_comparison flag lab_dns_dns_queries_and_public_reachability_separate is not true"),
        ("prefund_wrong_balance", "prefund did not complete TESTKUDOS:4"),
        ("buyer_identity_privileged", "buyer identity is not the non-privileged buyer UID"),
        ("cold_no_upstream_queries", "lab_dns_cold did not measure cold resolver misses and upstream queries"),
        ("cold_upstream_records_mismatch", "lab_dns_cold did not measure cold resolver misses and upstream queries"),
        ("cold_missing_capture", "lab_dns_cold resolver DNS capture is not present"),
        ("warm_cache_miss", "lab_dns_warm did not measure cache hits and zero upstream queries"),
        ("warm_upstream_queries", "lab_dns_warm did not measure cache hits and zero upstream queries"),
        ("warm_dns_capture_absent", "lab_dns_warm resolver DNS capture is not present"),
        ("cold_warm_cache_missing", "cold/warm cache evidence is missing or inconsistent"),
        ("cold_nginx_reachability_conflated", "lab_dns_cold nginx exchange/bank config reachability was observed"),
        ("warm_nginx_reachability_conflated", "lab_dns_warm nginx exchange/bank config reachability was observed"),
        ("local_upstream_present", "local_only_dns did not resolve locally, return NXDOMAIN and avoid forwarding"),
        ("local_nxdomain_missing", "local_only_dns did not resolve locally, return NXDOMAIN and avoid forwarding"),
        ("local_unbounded_resolution", "local_only_dns probe resolve_unknown_local was not a bounded resolution failure"),
        ("local_unknown_resolved", "local_only_dns resolution evidence mismatch"),
        ("hosts_capture_zero_claimed", "fixed_hosts name evidence does not prove /etc/hosts with no nameserver"),
        ("hosts_missing_capture_reported_zero", "fixed_hosts missing DNS capture must not be reported as zero traffic"),
        ("hosts_resolver_allowed", "fixed_hosts nft rule keys mismatch"),
        ("hosts_resolver_text_present", "fixed_hosts must not allow the buyer resolver in nftables"),
        ("hosts_nameserver_present", "fixed_hosts name evidence does not prove /etc/hosts with no nameserver"),
        ("failed_unbounded_elapsed", "failed_resolution failure elapsed time is not bounded within 5s"),
        ("failed_policy_unbounded", "failed_resolution attempts policy is not bounded 1s/1 attempt"),
        ("failed_probe_unbounded", "failed_resolution probe resolve_merchant_failed was not a bounded resolution failure"),
        ("failed_probe_tls_verified", "failed_resolution probe merchant_https_by_name_failed was not a bounded resolution failure"),
        ("failed_direct_control_tls_invalid", "direct-ip contrast merchant TLS evidence is not validated without insecure flags"),
        ("failed_exchange_direct_allowed", "direct-ip exchange probe was not denied"),
        ("failed_nginx_merchant_extra", "failed_resolution nginx merchant config reachability count mismatch"),
        ("failed_upstream_present", "failed_resolution did not measure fail-all resolver NXDOMAIN without forwarding"),
        ("direct_exchange_allowed_flag", "lab_dns_cold flag direct_exchange_denied is not true"),
        ("tls_leaf_mismatch", "TLS comparison mode lab_dns_cold leaf/SAN mismatch"),
        ("tls_failed_mode_handshake", "TLS comparison across resolution modes is incomplete or inconsistent"),
        ("baseline_payment_not_ok", "baseline payment is not ok"),
        ("baseline_receipt_unverified", "baseline payment receipt was not verified"),
        ("baseline_settlement_steps_nonzero", "baseline settlement steps or time travel are incomplete"),
        ("baseline_transfer_two", "baseline settlement steps or time travel are incomplete"),
        ("baseline_transfer_amount_wrong", "baseline settlement transfer is not one confirmed TESTKUDOS:1 transfer"),
        ("baseline_bank_credit_two", "baseline settlement bank credit is not one exchange credit of TESTKUDOS:1"),
        ("baseline_wired_false", "baseline settled order detail is not paid, deposit 1, wired, no refund"),
        ("baseline_final_balance_wrong", "baseline final wallet balance is not TESTKUDOS:3"),
        ("baseline_nginx_reachability_missing", "baseline payment nginx reachability delta is inconsistent"),
        ("baseline_payment_dns_capture_absent", "baseline payment resolver DNS capture is not present"),
        ("baseline_payment_dns_zero_records", "baseline payment did not measure resolver DNS query records"),
        ("baseline_restriction_not_persisted", "baseline buyer DNS whitelist restriction did not persist"),
        ("evidence_separation_zero_inferred", "DNS/reachability evidence separation metadata is incomplete"),
        ("timeline_out_of_order", "T12-T15 attempt timeline is not time ordered"),
        ("report_leaks_request_url", "sanitized report leaks forbidden secret marker 'requestUrl'"),
        ("report_leaks_access_token", "sanitized report leaks forbidden secret marker 'access_token'"),
        ("report_leaks_tx_payment", "sanitized report leaks forbidden secret marker 'txn:payment:'"),
    ],
)
def test_t12_schema8_report_validator_rejects_mutations(mode, expected_fragment):
    import importlib.util

    fixture_path = Path(__file__).resolve().with_name("t12_fixture.py")
    spec = importlib.util.spec_from_file_location("t12_fixture", fixture_path)
    assert spec and spec.loader
    fixture = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fixture)
    env = _t12_fixture_env()
    container_id = "c" * 64
    report = fixture.report_for_mode(mode, env, container_id)
    with pytest.raises(model.RefusalError) as excinfo:
        model.validate_verification_report(
            report,
            run_id=env["TOLLGATE_RUN_ID"],
            container_hostname=container_id[:12],
            image_ref=DIGEST,
            image_id=env["TOLLGATE_ISOLATION_IMAGE_ID"],
            expected_probe_count=2,
        )
    assert expected_fragment in str(excinfo.value)


def test_real_suite_accepts_valid_t12_schema8_report(tmp_path, monkeypatch):
    state = _fake_docker(tmp_path, monkeypatch, "t12_valid")
    results = tmp_path / "results"
    rc = model.run_request(_real_req(results_dir=results, run_id="t12-valid"))
    assert rc == 0
    record = json.loads((results / "t12-valid" / "run.json").read_text())
    assert record["status"] == "PASS"
    assert record["evidence_class"] == "real"
    assert record["real_checkout"] is True
    assert record["verification_valid"] is True
    assert record["verification"]["schema_version"] == 8
    assert record["verification"]["case"] == "T12-T15"
    assert record["verification"]["covered_ids"] == ["T12", "T13", "T14", "T15"]
    assert record["verification"]["comparison_control"] == "T06"
    assert (
        record["verification"]["components"]["dns_tls_comparison"]["cases"][
            "fixed_hosts"
        ]["dns_query_zero_claimed"]
        is False
    )
    calls = _docker_calls(state)
    assert any(call[0] == "start" for call in calls)
    assert any(call[0] == "rm" for call in calls)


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
    assert record["real_checkout"] is True
    assert record["verification_valid"] is True
    assert record["cleanup_ok"] is True
    assert record["container"]["created"] is True
    assert record["container"]["isolation_valid"] is True
    assert record["container"]["started"] is True
    assert record["container"]["removed"] is True
    assert record["container"]["validation"]["cap_add"] == ["CAP_NET_ADMIN"]
    assert record["verification"]["schema_version"] == 7
    assert record["verification"]["case"] == "T06"
    assert record["verification"]["comparison_control"] == "T05"
    assert record["verification"]["real_services_executed"] is True
    assert record["verification"]["real_checkout"] is True
    assert record["verification"]["not_android_evidence"] is True
    assert (
        record["verification"]["evidence_scope"]
        == "local_disposable_taler_stack_not_android"
    )
    assert record["verification"]["android_stack_used"] is False
    assert record["verification"]["components"]["funding"]["currency"] == "TESTKUDOS"
    assert (
        record["verification"]["components"]["network_hint_gating"]["ok"] is True
    )
    assert (
        record["verification"]["components"]["network_hint_gating"][
            "not_android_evidence"
        ]
        is True
    )
    assert (run_dir / "verification.json").exists()
    calls = _docker_calls(state)
    assert any(call[:2] == ["image", "inspect"] for call in calls)
    create_call = next(call for call in calls if call[0] == "create")
    cap_index = create_call.index("--cap-add")
    assert create_call[cap_index + 1] == "NET_ADMIN"
    assert create_call[create_call.index("--network") + 1] == "none"
    assert any(call[0] == "start" for call in calls)
    assert any(call[0] == "rm" for call in calls)


def test_real_suite_accepts_two_separately_observed_pending_refreshes(
    tmp_path, monkeypatch
):
    state = _fake_docker(tmp_path, monkeypatch, "valid")
    results = tmp_path / "results"
    req = _real_req(results_dir=results, run_id="real-valid-refresh-pending")
    rc = model.run_request(req)
    assert rc == 0
    run_dir = results / "real-valid-refresh-pending"
    record = json.loads((run_dir / "run.json").read_text())
    assert record["status"] == "PASS"
    assert record["real_checkout"] is True
    assert record["verification_valid"] is True
    refresh = record["verification"]["components"]["network_hint_gating"][
        "refresh_observation"
    ]
    assert refresh["refresh_transaction_count"] == 2
    assert refresh["refresh_done_count"] == 0
    assert refresh["refresh_pending_count"] == 2
    assert refresh["pending_refresh_present"] is True
    assert refresh["conflated_with_payment"] is False
    assert refresh["checked_separately_from_payment"] is True
    assert refresh["deferred_refresh_scope"] == "T18-T20"
    assert state.exists()


@pytest.mark.parametrize(
    "mode,expected_fragment",
    [
        ("missing_report", "missing verification.json"),
        ('android_stack_used_true', 'android_stack_used must be boolean false'),
        ('comparison_android_true', 'T06 comparison does not document the T05 control, identical routes, causal hint gating and not-Android scope'),
        ('comparison_causal_false', 'T06 comparison does not document the T05 control, identical routes, causal hint gating and not-Android scope'),
        ('comparison_control_autopay', 'T06 comparison does not document the T05 control, identical routes, causal hint gating and not-Android scope'),
        ('comparison_control_not_auto_claimed', 'T06 comparison does not document the T05 control, identical routes, causal hint gating and not-Android scope'),
        ('comparison_control_not_paid', 'T06 comparison does not document the T05 control, identical routes, causal hint gating and not-Android scope'),
        ('comparison_false_hint_claim_true', 'T06 comparison does not document the T05 control, identical routes, causal hint gating and not-Android scope'),
        ('comparison_false_hint_payment_true', 'T06 comparison does not document the T05 control, identical routes, causal hint gating and not-Android scope'),
        ('comparison_not_android_false', 'T06 comparison does not document the T05 control, identical routes, causal hint gating and not-Android scope'),
        ('comparison_parent_behavior_empty', 'T06 comparison does not document the T05 control, identical routes, causal hint gating and not-Android scope'),
        ('comparison_parent_wrong', 'T06 comparison does not document the T05 control, identical routes, causal hint gating and not-Android scope'),
        ('comparison_restore_autopay', 'T06 comparison does not document the T05 control, identical routes, causal hint gating and not-Android scope'),
        ('comparison_restore_not_claimed', 'T06 comparison does not document the T05 control, identical routes, causal hint gating and not-Android scope'),
        ('comparison_routes_not_identical', 'T06 comparison does not document the T05 control, identical routes, causal hint gating and not-Android scope'),
        ('comparison_single_variable_empty', 'T06 comparison does not document the T05 control, identical routes, causal hint gating and not-Android scope'),
        ('comparison_variable_false_true', 'T06 comparison does not document the T05 control, identical routes, causal hint gating and not-Android scope'),
        ('comparison_variable_true_false', 'T06 comparison does not document the T05 control, identical routes, causal hint gating and not-Android scope'),
        ('comparison_within_run_control_empty', 'T06 comparison does not document the T05 control, identical routes, causal hint gating and not-Android scope'),
        ('completion_a_deadline_hit', 'T06 order A payment completion is not bounded and complete'),
        ('completion_a_final_not_done', 'T06 order A final wallet transaction is not done/payment'),
        ('completion_a_merchant_deposit', 'T06 order A merchant order is not paid with deposit TESTKUDOS:0, not wired, and auth-protected'),
        ('completion_a_merchant_paid_wired', 'T06 order A merchant order is not paid with deposit TESTKUDOS:0, not wired, and auth-protected'),
        ('completion_a_not_completed', 'T06 order A payment completion is not bounded and complete'),
        ('completion_a_unbounded', 'T06 order A payment completion is not bounded and complete'),
        ('confirm_a_deadline_hit', 'T06 order A confirmPay did not return a bounded successful done response'),
        ('confirm_a_error_code', 'T06 order A confirmPay did not return a bounded successful done response'),
        ('confirm_a_exit_not_observed', 'T06 order A confirmPay did not return a bounded successful done response'),
        ('confirm_a_last_error_http', 'T06 order A confirmPay did not return a bounded successful done response'),
        ('confirm_a_max_wait_wrong', 'T06 order A confirmPay did not return a bounded successful done response'),
        ('confirm_a_merchant_error', 'T06 order A confirmPay did not return a bounded successful done response'),
        ('confirm_a_no_response', 'T06 order A confirmPay did not return a bounded successful done response'),
        ('confirm_a_nonzero_exit', 'T06 order A confirmPay did not return a bounded successful done response'),
        ('confirm_a_not_bounded', 'T06 order A confirmPay did not return a bounded successful done response'),
        ('confirm_a_request_url', 'T06 order A confirmPay did not return a bounded successful done response'),
        ('confirm_a_result_error', 'T06 order A confirmPay did not return a bounded successful done response'),
        ('confirm_a_termination_nonempty', 'T06 order A confirmPay did not return a bounded successful done response'),
        ('confirm_a_trace_unordered', 'T06 order A confirmPay state trace is not time-ordered'),
        ('control_balance_two', 'T06 wallet balance true-hint control no-auto-pay is not TESTKUDOS:3 with pending outgoing TESTKUDOS:0 and incoming TESTKUDOS:0'),
        ('control_claim_delta_two', 'T06 true-hint control claim request delta is not exactly one'),
        ('control_claim_delta_zero', 'T06 true-hint control claim request delta is not exactly one'),
        ('control_claim_stats_after_wrong', "T06 true-hint control claim after merchant /claim log is not 2 request(s) with statuses {'200': 2}"),
        ('control_claim_status_delta_wrong', 'T06 true-hint control claim status delta is not one HTTP 200'),
        ('control_db_no_download', 'T06 true-hint control no-auto-pay wallet DB does not prove DialogProposed with download present and no signature/timestamp'),
        ('control_db_not_dialog', 'T06 true-hint control no-auto-pay wallet DB does not prove DialogProposed with download present and no signature/timestamp'),
        ('control_db_sig_present', 'T06 true-hint control no-auto-pay wallet DB does not prove DialogProposed with download present and no signature/timestamp'),
        ('control_db_timestamp_present', 'T06 true-hint control no-auto-pay wallet DB does not prove DialogProposed with download present and no signature/timestamp'),
        ('control_no_autopay_claim_delta_one', 'T06 true-hint control no-auto-pay observed an extra claim request'),
        ('control_no_autopay_claim_status_nonzero', 'T06 true-hint control no-auto-pay observed a claim status change'),
        ('control_no_autopay_ok_false', 'T06 true-hint control no-auto-pay observation is not the bounded 2s window'),
        ('control_no_autopay_pay_delta_one', 'T06 true-hint control no-auto-pay merchant /pay delta is not 0 request(s) with 0 200 and no extra charge'),
        ('control_no_autopay_payment_initiated', 'T06 true-hint control no-auto-pay observation is not the bounded 2s window'),
        ('control_no_autopay_short', 'T06 true-hint control no-auto-pay observation is not the bounded 2s window'),
        ('control_no_autopay_state_done', 'T06 true-hint control no-auto-pay wallet transaction is not dialog/proposed with order info and no contract terms'),
        ('control_no_autopay_task_error', 'T06 true-hint control proposal wallet task reports an error'),
        ('control_no_autopay_unbounded', 'T06 true-hint control no-auto-pay observation is not the bounded 2s window'),
        ('control_no_autopay_wait_wrong', 'T06 true-hint control no-auto-pay observation is not the bounded 2s window'),
        ('control_ok_false', 'T06 true_hint_control is not ok'),
        ('control_order_created_wrong', 'T06 true-hint control order B initial merchant private order was not unpaid'),
        ('control_order_paid_before_confirm', 'T06 true-hint control no-auto-pay merchant private order shows payment, wire or exposure'),
        ('control_orders_summary_wrong', 'T06 true-hint control no-auto-pay merchant private order summary is wrong'),
        ('control_prepare_no_tx', 'T06 true-hint control preparePay did not create a payment transaction'),
        ('control_prepare_nonzero', 'T06 true-hint control preparePay did not create a payment transaction'),
        ('control_state_wrong', 'T06 true-hint control claim wallet transaction is not dialog/proposed with order info and no contract terms'),
        ('control_wait_deadline_hit', 'T06 true-hint control claim wait is not bounded and completed within 30s'),
        ('control_wait_max_wrong', 'T06 true-hint control claim wait is not bounded and completed within 30s'),
        ('control_wait_not_completed', 'T06 true-hint control claim wait is not bounded and completed within 30s'),
        ('control_wait_too_long', 'T06 true-hint control claim wait is not bounded and completed within 30s'),
        ('control_wait_trace_empty', 'T06 true-hint control claim wait state trace is missing'),
        ('control_wait_unbounded', 'T06 true-hint control claim wait is not bounded and completed within 30s'),
        ('false_db_abort_reason', 'T06 false-hint wallet DB does not prove PendingDownloadingProposal without download, signature or timestamp'),
        ('false_db_download_present', 'T06 false-hint wallet DB does not prove PendingDownloadingProposal without download, signature or timestamp'),
        ('false_db_error_present', 'T06 false-hint wallet DB does not prove PendingDownloadingProposal without download, signature or timestamp'),
        ('false_db_pending_paying', 'T06 false-hint wallet DB does not prove PendingDownloadingProposal without download, signature or timestamp'),
        ('false_db_retry_missing', 'T06 false-hint wallet DB does not prove PendingDownloadingProposal without download, signature or timestamp'),
        ('false_db_retry_one', 'T06 false-hint wallet DB does not prove PendingDownloadingProposal without download, signature or timestamp'),
        ('false_db_sig_present', 'T06 false-hint wallet DB does not prove PendingDownloadingProposal without download, signature or timestamp'),
        ('false_db_status_done', 'T06 false-hint wallet DB does not prove PendingDownloadingProposal without download, signature or timestamp'),
        ('false_db_timestamp_present', 'T06 false-hint wallet DB does not prove PendingDownloadingProposal without download, signature or timestamp'),
        ('false_hint_api_error', 'T06 false_hint_trial hintNetworkAvailability response is not the confirmed false wallet API response'),
        ('false_hint_api_nonzero', 'T06 false_hint_trial hintNetworkAvailability response is not the confirmed false wallet API response'),
        ('false_hint_api_true', 'T06 false_hint_trial hintNetworkAvailability response is not the confirmed false wallet API response'),
        ('false_hint_claim_initiated', 'T06 false_hint_trial does not report no claim/payment initiated and ok'),
        ('false_hint_ok_false', 'T06 false_hint_trial does not report no claim/payment initiated and ok'),
        ('false_hint_payment_initiated', 'T06 false_hint_trial does not report no claim/payment initiated and ok'),
        ('false_obs_balance_after_wrong', 'T06 wallet balance false-hint after is not TESTKUDOS:4 with pending outgoing TESTKUDOS:0 and incoming TESTKUDOS:0'),
        ('false_obs_balance_before_wrong', 'T06 wallet balance false-hint before is not TESTKUDOS:4 with pending outgoing TESTKUDOS:0 and incoming TESTKUDOS:0'),
        ('false_obs_claim_delta_one', 'T06 false-hint claim request delta is not zero'),
        ('false_obs_claim_initiated_true', 'T06 false-hint observation does not prove no claim or payment was initiated'),
        ('false_obs_claim_status_delta_nonzero', 'T06 false-hint claim status delta is not zero'),
        ('false_obs_deadline_hit', 'T06 false-hint pending observation is not the bounded 8s no-claim/no-pay window'),
        ('false_obs_max_wait_wrong', 'T06 false-hint pending observation is not the bounded 8s no-claim/no-pay window'),
        ('false_obs_ok_false', 'T06 false-hint observation does not prove no claim or payment was initiated'),
        ('false_obs_order_paid', 'T06 false-hint merchant private order shows payment, wire or exposure'),
        ('false_obs_orders_summary_wrong', 'T06 false-hint merchant private order summary is wrong'),
        ('false_obs_pay_delta_504', 'T06 false-hint merchant /pay delta is not 0 request(s) with 0 200 and no extra charge'),
        ('false_obs_pay_delta_one', 'T06 false-hint merchant /pay delta is not 0 request(s) with 0 200 and no extra charge'),
        ('false_obs_payment_initiated_true', 'T06 false-hint observation does not prove no claim or payment was initiated'),
        ('false_obs_samples_one', 'T06 false-hint pending observation is not the bounded 8s no-claim/no-pay window'),
        ('false_obs_state_has_contract', 'T06 false-hint wallet transaction is not pending/claim-proposal without order/contract data'),
        ('false_obs_state_has_order_info', 'T06 false-hint wallet transaction is not pending/claim-proposal without order/contract data'),
        ('false_obs_state_paid', 'T06 false-hint wallet transaction is not pending/claim-proposal without order/contract data'),
        ('false_obs_state_wrong_minor', 'T06 false-hint wallet transaction is not pending/claim-proposal without order/contract data'),
        ('false_obs_task_active_zero', 'T06 false-hint wallet task is not the pending claim-proposal task with retry 0 and no error'),
        ('false_obs_task_duplicate', 'T06 false-hint wallet task is not the pending claim-proposal task with retry 0 and no error'),
        ('false_obs_task_error', 'T06 false-hint wallet task is not the pending claim-proposal task with retry 0 and no error'),
        ('false_obs_task_missing', 'T06 false-hint wallet task is not the pending claim-proposal task with retry 0 and no error'),
        ('false_obs_task_retry_one', 'T06 false-hint wallet task is not the pending claim-proposal task with retry 0 and no error'),
        ('false_obs_too_long', 'T06 false-hint pending observation is not the bounded 8s no-claim/no-pay window'),
        ('false_obs_too_short', 'T06 false-hint pending observation is not the bounded 8s no-claim/no-pay window'),
        ('false_obs_trace_empty', 'T06 false-hint observation state trace is missing'),
        ('false_obs_trace_unordered', 'T06 false-hint observation state trace is not time-ordered'),
        ('false_obs_unbounded', 'T06 false-hint pending observation is not the bounded 8s no-claim/no-pay window'),
        ('false_order_amount_wrong', 'T06 false_hint order A order amount is not TESTKUDOS:1'),
        ('false_order_created_unpaid_wrong', 'T06 false_hint order A initial merchant private order was not unpaid'),
        ('false_order_entitlement_wrong', 'T06 false_hint order A order does not prove a 100,000,000-byte entitlement'),
        ('false_order_exposed', 'T06 false_hint order A initial private order detail exposed without auth'),
        ('false_order_product_wrong', 'T06 false_hint order A product is not the expected 100 MB TESTKUDOS:1 entitlement'),
        ('false_prepare_no_tx', 'T06 false-hint preparePay did not create a payment transaction'),
        ('false_prepare_nonzero', 'T06 false-hint preparePay did not create a payment transaction'),
        ('false_probe_aggregate_allow_zero', 'T06 false_hint nft allow/drop counters did not increment'),
        ('false_probe_aggregate_drop_zero', 'T06 false_hint nft allow/drop counters did not increment'),
        ('false_probe_allow_counter_zero', 'T06 false_hint nft buyer_allow_merchant_tls counter did not increment'),
        ('false_probe_bank_nginx_changed', 'T06 false_hint probes did not show merchant reachability with exchange/bank silence'),
        ('false_probe_batch_not_ok', 'T06 false_hint restricted probe batch is not ok'),
        ('false_probe_count_wrong', 'T06 false_hint buyer probe count is not 13'),
        ('false_probe_counter_keys_wrong', 'T06 false_hint nft rule counters do not match the restricted route keys'),
        ('false_probe_delta_keys_wrong', 'T06 false_hint nft buyer_drop_all counter did not increment'),
        ('false_probe_denied_allowed', 'T06 false_hint buyer exchange_https_ipv4 forbidden probe was not blocked at the network layer'),
        ('false_probe_denied_bad_class', 'T06 false_hint buyer exchange_https_ipv4 forbidden probe was not blocked at the network layer'),
        ('false_probe_denied_blocked_other', 'T06 false_hint buyer exchange_https_ipv4 forbidden probe was not blocked at the network layer'),
        ('false_probe_denied_http_200', 'T06 false_hint buyer bank_https_ipv4 forbidden probe was not blocked at the network layer'),
        ('false_probe_denied_reached_exchange', 'T06 false_hint buyer exchange_https_ipv4 forbidden probe was not blocked at the network layer'),
        ('false_probe_denied_tls_verified', 'T06 false_hint buyer exchange_https_ipv4 forbidden probe was not blocked at the network layer'),
        ('false_probe_drop_counter_zero', 'T06 false_hint nft buyer_drop_all counter did not increment'),
        ('false_probe_exchange_nginx_changed', 'T06 false_hint probes did not show merchant reachability with exchange/bank silence'),
        ('false_probe_expectations_false', 'T06 false_hint settled probe expectations are not reported as met'),
        ('false_probe_merchant_address_wrong', 'T06 false_hint buyer merchant TLS probe real TLS success control did not pass'),
        ('false_probe_merchant_currency_wrong', 'T06 false_hint buyer merchant TLS probe real TLS success control did not pass'),
        ('false_probe_merchant_http_wrong', 'T06 false_hint buyer merchant TLS probe real TLS success control did not pass'),
        ('false_probe_merchant_insecure_flag', 'T06 false_hint merchant-only nginx/TLS summary flags are not all true'),
        ('false_probe_merchant_nginx_not_increased', 'T06 false_hint merchant-only nginx/TLS summary flags are not all true'),
        ('false_probe_merchant_summary_mismatch', 'T06 false_hint merchant HTTPS probe summary does not match the probe result'),
        ('false_probe_merchant_tls_unverified', 'T06 false_hint buyer merchant TLS probe real TLS success control did not pass'),
        ('false_probe_missing', 'T06 false_hint must contain 13 buyer probes'),
        ('false_probe_names_wrong', 'T06 false_hint buyer probe names do not match the restricted merchant-only probe set'),
        ('false_probe_route_before_changed', 'T06 false_hint restricted nftables routes changed or differ from the baseline'),
        ('false_probe_route_text_changed', 'T06 false_hint restricted nftables routes changed or differ from the baseline'),
        ('false_probe_route_unchanged_false', 'T06 false_hint restricted nftables routes changed or differ from the baseline'),
        ('false_probe_rule_keys_wrong', 'T06 false_hint restricted nftables routes changed or differ from the baseline'),
        ('false_probe_table_missing_after', 'T06 false_hint restricted nftables routes changed or differ from the baseline'),
        ('false_probe_table_missing_before', 'T06 false_hint restricted nftables routes changed or differ from the baseline'),
        ('final_balance_three', 'T06 wallet balance final is not TESTKUDOS:2 with pending outgoing TESTKUDOS:0 and incoming TESTKUDOS:0'),
        ('final_bank_credit_wrong', 'T06 final bank credit is not exactly one exchange credit of TESTKUDOS:2'),
        ('final_claim_stats_wrong', "T06 final merchant /claim log is not 2 request(s) with statuses {'200': 2}"),
        ('final_db_a_pending', 'T06 final order a wallet DB is not Done with signature/timestamp, download present and no retry row'),
        ('final_db_not_done', 'T06 final wallet DB aggregate does not show exactly two Done purchases'),
        ('final_ok_false', 'T06 final_state is not ok'),
        ('final_order_a_not_wired', 'T06 final order a settlement order is not paid, deposit TESTKUDOS:1, wired, no refund'),
        ('final_order_b_deposit_zero', 'T06 final order b settlement order is not paid, deposit TESTKUDOS:1, wired, no refund'),
        ('final_order_set_not_exact', 'T06 final state merchant order set does not match the two capture orders'),
        ('final_pay_log_wrong', "T06 final merchant /pay log is not 2 request(s) with statuses {'200': 2}"),
        ('final_summary_wrong', 'T06 final merchant private order summary is wrong'),
        ('final_task_present', 'T06 final order b payment task was not cleared'),
        ('final_transfer_count_two', 'T06 final state does not show exactly one merchant transfer'),
        ('final_tx_order_match_false', 'T06 final state wallet transactions do not match the two capture orders'),
        ('final_tx_pending', 'T06 final wallet transactions must be one withdrawal and two done payments only'),
        ('funding_balance_three', 'funding evidence does not show the T06 TESTKUDOS:4 prefund'),
        ('funding_currency_wrong', 'funding evidence does not prove TESTKUDOS-only test currency'),
        ('funding_flag_false', 'funding flag positive_balance is not true'),
        ('isolation_missing_categories', 'isolation probes did not include discovered host/management targets'),
        ('isolation_missing_component', 'missing component isolation'),
        ('isolation_no_attempts', 'isolation probe attempts are missing or incomplete'),
        ('isolation_not_blocked', 'isolation probe recorded a non-blocked target while services ran'),
        ('legacy_merchant_unreachable_component', 'T06 must not include legacy T03 component merchant_unreachable'),
        ('legacy_restriction_component', 'T06 must not include legacy T02 component restriction'),
        ('legacy_t04_component', 'T06 must not include legacy T04 component merchant_exchange_denied'),
        ('legacy_t05_component', 'T06 must not include legacy T05 component merchant_exchange_restored'),
        ('merchant_component_claim_wrong', 'merchant component does not summarize two paid T06 orders'),
        ('merchant_component_transfer_wrong', 'merchant component does not summarize two paid T06 orders'),
        ('merchant_component_wrong', 'merchant component does not summarize two paid T06 orders'),
        ('missing_cleanup_flag', 'cleanup flag temp_removed is not true'),
        ('missing_firewall_cleanup', 'cleanup did not prove per-actor firewall table removal'),
        ('missing_network_hint_gating_component', 'missing component network_hint_gating'),
        ('missing_nft_version', 'missing version evidence for nftables'),
        ('missing_not_android', 'not_android_evidence must be boolean true'),
        ('missing_real_services_executed', 'real_services_executed must be boolean true'),
        ('missing_t06_flag', 'network_hint_gating flag causal_gating_false_hint_blocks_claim_restore_true_same_transaction_allows_and_true_control_completes is not true'),
        ('ng_android_stack_used', 'network_hint_gating component does not carry the explicit not-Android evidence scope'),
        ('ng_evidence_scope_wrong', 'network_hint_gating component does not carry the explicit not-Android evidence scope'),
        ('ng_not_android_false', 'network_hint_gating component does not carry the explicit not-Android evidence scope'),
        ('not_android_false', 'not_android_evidence must be boolean true'),
        ('not_android_flag_false', 'network_hint_gating flag not_android_evidence_labeled_local_disposable_stack_only is not true'),
        ('payment_a_balance_four', 'T06 wallet balance order A is not TESTKUDOS:3 with pending outgoing TESTKUDOS:0 and incoming TESTKUDOS:0'),
        ('payment_a_claim_delta_one', 'T06 order A payment unexpectedly issued a claim request'),
        ('payment_a_claim_initiated_true', 'T06 order A payment capture does not report explicit payment with no new claim'),
        ('payment_a_claim_stats_wrong', "T06 order A payment claim stats merchant /claim log is not 1 request(s) with statuses {'200': 1}"),
        ('payment_a_claim_status_nonzero', 'T06 order A payment unexpectedly changed claim status counts'),
        ('payment_a_db_no_sig', 'T06 order A wallet DB is not Done with signature/timestamp, download present and no retry row'),
        ('payment_a_db_no_timestamp', 'T06 order A wallet DB is not Done with signature/timestamp, download present and no retry row'),
        ('payment_a_db_not_done', 'T06 order A wallet DB is not Done with signature/timestamp, download present and no retry row'),
        ('payment_a_db_retry_row', 'T06 order A wallet DB is not Done with signature/timestamp, download present and no retry row'),
        ('payment_a_not_ok', 'T06 order A payment capture does not report explicit payment with no new claim'),
        ('payment_a_order_deposit_one', 'T06 order A merchant order is not paid with deposit TESTKUDOS:0, not wired, and auth-protected'),
        ('payment_a_order_wired', 'T06 order A merchant order is not paid with deposit TESTKUDOS:0, not wired, and auth-protected'),
        ('payment_a_pay_delta_200_zero', 'T06 order A merchant /pay delta is not 1 request(s) with 1 200 and no extra charge'),
        ('payment_a_pay_delta_504', 'T06 order A merchant /pay delta is not 1 request(s) with 1 200 and no extra charge'),
        ('payment_a_pay_delta_phase14_wrong', 'T06 order A merchant /pay delta is not 1 request(s) with 1 200 and no extra charge'),
        ('payment_a_pay_delta_zero', 'T06 order A merchant /pay delta is not 1 request(s) with 1 200 and no extra charge'),
        ('payment_a_pay_log_after_wrong', "T06 order A payment pay log merchant /pay log is not 1 request(s) with statuses {'200': 1}"),
        ('payment_a_payment_not_initiated', 'T06 order A payment capture does not report explicit payment with no new claim'),
        ('payment_a_state_not_done', 'T06 order A wallet transaction state is not done/payment'),
        ('payment_b_balance_three', 'T06 wallet balance true-hint control order B is not TESTKUDOS:2 with pending outgoing TESTKUDOS:0 and incoming TESTKUDOS:0'),
        ('payment_b_claim_delta_one', 'T06 true-hint control order B payment unexpectedly issued a claim request'),
        ('payment_b_confirm_error', 'T06 true-hint control order B confirmPay did not return a bounded successful done response'),
        ('payment_b_db_not_done', 'T06 true-hint control order B wallet DB is not Done with signature/timestamp, download present and no retry row'),
        ('payment_b_not_ok', 'T06 true-hint control order B payment capture does not report explicit payment with no new claim'),
        ('payment_b_order_wired', 'T06 true-hint control order B merchant order is not paid with deposit TESTKUDOS:0, not wired, and auth-protected'),
        ('payment_b_pay_delta_200_zero', 'T06 true-hint control order B merchant /pay delta is not 1 request(s) with 1 200 and no extra charge'),
        ('payment_b_pay_log_after_wrong', "T06 true-hint control order B payment pay log merchant /pay log is not 2 request(s) with statuses {'200': 2}"),
        ('payment_b_receipt_unverified', 'T06 true-hint control order B wallet receipt is not verified'),
        ('pre_balance_three', 'T06 wallet balance pre-settlement is not TESTKUDOS:2 with pending outgoing TESTKUDOS:0 and incoming TESTKUDOS:0'),
        ('pre_bank_credit_one', 'T06 pre_settlement shows an exchange bank credit before settlement'),
        ('pre_claim_stats_wrong', "T06 pre-settlement merchant /claim log is not 2 request(s) with statuses {'200': 2}"),
        ('pre_db_contract_terms_wrong', 'T06 pre-settlement wallet DB aggregate does not show exactly two Done purchases'),
        ('pre_db_not_done', 'T06 pre-settlement wallet DB aggregate does not show exactly two Done purchases'),
        ('pre_db_orders_a_missing', 'T06 pre-settlement order a wallet DB is not Done with signature/timestamp, download present and no retry row'),
        ('pre_db_orders_b_sig_missing', 'T06 pre-settlement order b wallet DB is not Done with signature/timestamp, download present and no retry row'),
        ('pre_ok_false', 'T06 pre_settlement is not ok'),
        ('pre_order_a_deposit_one', 'T06 pre-settlement order a merchant order is not paid with deposit TESTKUDOS:0, not wired, and auth-protected'),
        ('pre_order_a_payment_absent', 'T06 pre-settlement order a merchant order is not paid with deposit TESTKUDOS:0, not wired, and auth-protected'),
        ('pre_order_b_wired', 'T06 pre-settlement order b merchant order is not paid with deposit TESTKUDOS:0, not wired, and auth-protected'),
        ('pre_pay_log_wrong', "T06 pre-settlement merchant /pay log is not 2 request(s) with statuses {'200': 2}"),
        ('pre_summary_wrong', 'T06 pre-settlement merchant private order summary is wrong'),
        ('pre_task_a_present', 'T06 pre-settlement order a payment task was not cleared'),
        ('pre_transfer_one', 'T06 pre_settlement shows a merchant transfer before settlement'),
        ('pre_tx_pending', 'T06 pre-settlement wallet transactions must be one withdrawal and two done payments only'),
        ('pre_tx_summary_wrong', 'T06 pre-settlement wallet transactions do not map exactly one done transaction each to orders a and b'),
        ('prefund_balance_three', 'T06 wallet balance prefund before restriction is not TESTKUDOS:4 with pending outgoing TESTKUDOS:0 and incoming TESTKUDOS:0'),
        ('prefund_expected_wrong', 'T06 prefund evidence does not show TESTKUDOS:4 with one completed withdrawal'),
        ('prefund_ok_false', 'T06 prefund evidence does not show TESTKUDOS:4 with one completed withdrawal'),
        ('prefund_withdrawal_two', 'T06 prefund evidence does not show TESTKUDOS:4 with one completed withdrawal'),
        ('real_checkout_false', 'real_checkout must be true for case T06'),
        ('real_services_executed_false', 'real_services_executed must be boolean true'),
        ('receipt_a_attestation_missing', 'T06 order A wallet payment receipt evidence is invalid'),
        ('receipt_a_completed_count_wrong', 'T06 order A wallet payment receipt evidence is invalid'),
        ('receipt_a_merchant_not_paid', 'T06 order A merchant private paid receipt evidence is invalid'),
        ('receipt_a_product_wrong', 'T06 order A product is not the expected 100 MB TESTKUDOS:1 entitlement'),
        ('receipt_a_unverified', 'T06 order A wallet receipt is not verified'),
        ('receipt_a_wallet_not_done', 'T06 order A wallet payment receipt evidence is invalid'),
        ('refresh_balance_three', 'T06 wallet balance refresh observation is not TESTKUDOS:2 with pending outgoing TESTKUDOS:0 and incoming TESTKUDOS:0'),
        ('refresh_conflated', 'T06 refresh observation is inconsistent or conflates refresh with payment'),
        ('refresh_count_wrong', 'T06 refresh observation is inconsistent or conflates refresh with payment'),
        ('refresh_done_count_wrong', 'T06 refresh observation is inconsistent or conflates refresh with payment'),
        ('refresh_extra_payment', 'T06 refresh observation transactions are not one withdrawal, two done payments and two separate refreshes'),
        ('refresh_not_separate', 'T06 refresh observation is inconsistent or conflates refresh with payment'),
        ('refresh_ok_false', 'T06 refresh observation is not ok'),
        ('refresh_only_one_refresh', 'T06 refresh observation is inconsistent or conflates refresh with payment'),
        ('refresh_pending_count_wrong', 'T06 refresh observation is inconsistent or conflates refresh with payment'),
        ('refresh_pending_false', 'T06 refresh observation is inconsistent or conflates refresh with payment'),
        ('refresh_scope_wrong', 'T06 refresh observation is inconsistent or conflates refresh with payment'),
        ('refresh_seconds_wrong', 'T06 refresh observation seconds are missing'),
        ('refresh_transactions_mismatch', 'T06 refresh observation is inconsistent or conflates refresh with payment'),
        ('refresh_tx_types_missing', 'T06 refresh observation transaction list is missing'),
        ('refresh_tx_types_unknown', 'T06 refresh observation contains an unknown transaction type'),
        ('report_leaks_access_token', "sanitized report leaks forbidden secret marker 'access_token'"),
        ('report_leaks_bearer', "sanitized report leaks forbidden secret marker 'Bearer '"),
        ('report_leaks_payto', "sanitized report leaks forbidden secret marker 'payto://'"),
        ('report_leaks_request_url', "sanitized report leaks forbidden secret marker 'requestUrl'"),
        ('report_leaks_taler_uri', "sanitized report leaks forbidden secret marker 'taler://'"),
        ('report_leaks_txn_payment', "sanitized report leaks forbidden secret marker 'txn:payment:'"),
        ('restore_api_false', 'T06 same_pending_restore hintNetworkAvailability response is not the confirmed true wallet API response'),
        ('restore_balance_wrong', 'T06 wallet balance restored hint no-auto-pay is not TESTKUDOS:4 with pending outgoing TESTKUDOS:0 and incoming TESTKUDOS:0'),
        ('restore_claim_delta_two', 'T06 restored hint claim request delta is not exactly one'),
        ('restore_claim_delta_zero', 'T06 restored hint claim request delta is not exactly one'),
        ('restore_claim_initiated_false', 'T06 same_pending_restore does not prove restoration on the same pending order/transaction without auto-pay'),
        ('restore_claim_stats_after_wrong', "T06 restored hint claim merchant /claim log is not 1 request(s) with statuses {'200': 1}"),
        ('restore_claim_stats_before_nonzero', 'T06 restored hint claim merchant /claim log is not 0 request(s) with statuses {}'),
        ('restore_claim_status_delta_wrong', 'T06 restored hint claim log status delta is not one HTTP 200'),
        ('restore_db_error_present', 'T06 restored hint no-auto-pay wallet DB does not prove DialogProposed with download present and no signature/timestamp'),
        ('restore_db_no_download', 'T06 restored hint no-auto-pay wallet DB does not prove DialogProposed with download present and no signature/timestamp'),
        ('restore_db_not_dialog', 'T06 restored hint no-auto-pay wallet DB does not prove DialogProposed with download present and no signature/timestamp'),
        ('restore_db_sig_present', 'T06 restored hint no-auto-pay wallet DB does not prove DialogProposed with download present and no signature/timestamp'),
        ('restore_db_timestamp_present', 'T06 restored hint no-auto-pay wallet DB does not prove DialogProposed with download present and no signature/timestamp'),
        ('restore_hint_false', 'T06 same_pending_restore does not prove restoration on the same pending order/transaction without auto-pay'),
        ('restore_no_autopay_claim_delta_one', 'T06 restored hint no-auto-pay observed an extra claim request'),
        ('restore_no_autopay_claim_status_nonzero', 'T06 restored hint no-auto-pay observed a claim status change'),
        ('restore_no_autopay_ok_false', 'T06 restored hint proposal no-auto-pay observation is not the bounded 2s window'),
        ('restore_no_autopay_pay_delta_one', 'T06 restored hint no-auto-pay merchant /pay delta is not 0 request(s) with 0 200 and no extra charge'),
        ('restore_no_autopay_payment_initiated', 'T06 restored hint proposal no-auto-pay observation is not the bounded 2s window'),
        ('restore_no_autopay_short', 'T06 restored hint proposal no-auto-pay observation is not the bounded 2s window'),
        ('restore_no_autopay_state_done', 'T06 restored hint no-auto-pay wallet transaction is not dialog/proposed with order info and no contract terms'),
        ('restore_no_autopay_task_error', 'T06 restored hint proposal wallet task reports an error'),
        ('restore_no_autopay_unbounded', 'T06 restored hint proposal no-auto-pay observation is not the bounded 2s window'),
        ('restore_no_autopay_wait_wrong', 'T06 restored hint proposal no-auto-pay observation is not the bounded 2s window'),
        ('restore_not_same_order', 'T06 same_pending_restore does not prove restoration on the same pending order/transaction without auto-pay'),
        ('restore_not_same_transaction', 'T06 same_pending_restore does not prove restoration on the same pending order/transaction without auto-pay'),
        ('restore_ok_false', 'T06 same_pending_restore does not prove restoration on the same pending order/transaction without auto-pay'),
        ('restore_order_paid_unwired', 'T06 restored hint no-auto-pay merchant private order shows payment, wire or exposure'),
        ('restore_order_status_paid', 'T06 restored hint claim merchant private order shows payment, wire or exposure'),
        ('restore_orders_summary_wrong', 'T06 restored hint no-auto-pay merchant private order summary is wrong'),
        ('restore_payment_initiated_true', 'T06 same_pending_restore does not prove restoration on the same pending order/transaction without auto-pay'),
        ('restore_state_has_contract', 'T06 restored hint claim wallet transaction is not dialog/proposed with order info and no contract terms'),
        ('restore_state_major_wrong', 'T06 restored hint claim wallet transaction is not dialog/proposed with order info and no contract terms'),
        ('restore_state_no_order_info', 'T06 restored hint claim wallet transaction is not dialog/proposed with order info and no contract terms'),
        ('restore_wait_deadline_hit', 'T06 restored hint claim wait is not bounded and completed within 30s'),
        ('restore_wait_max_wrong', 'T06 restored hint claim wait is not bounded and completed within 30s'),
        ('restore_wait_not_completed', 'T06 restored hint claim wait is not bounded and completed within 30s'),
        ('restore_wait_too_long', 'T06 restored hint claim wait is not bounded and completed within 30s'),
        ('restore_wait_trace_empty', 'T06 restored hint claim wait state trace is missing'),
        ('restore_wait_unbounded', 'T06 restored hint claim wait is not bounded and completed within 30s'),
        ('restricted_routes_buyer_uid_wrong', 'T06 restricted route baseline is missing the buyer UID-scoped merchant-only nftables rules'),
        ('restricted_routes_empty_text', 'T06 restricted route baseline is missing the buyer UID-scoped merchant-only nftables rules'),
        ('restricted_routes_keys_wrong', 'T06 restricted route baseline is missing the buyer UID-scoped merchant-only nftables rules'),
        ('restricted_routes_missing_merchant_fragment', "T06 restricted nft rules are missing 'ip daddr 127.0.0.13'"),
        ('restricted_routes_seller_restricted', 'T06 restricted nft rules unexpectedly restrict the seller UID'),
        ('restricted_routes_seller_uid_wrong', 'T06 restricted route baseline is missing the buyer UID-scoped merchant-only nftables rules'),
        ('restricted_routes_table_missing', 'T06 restricted route baseline is missing the buyer UID-scoped merchant-only nftables rules'),
        ('restriction_flag_false', 'T06 restricted route phase flag buyer_proxy_bypass_denied is not true'),
        ('restriction_ok_false', 'T06 restriction phase is not ok'),
        ('routes_identical_false', 'T06 false/true hint trials did not keep identical restricted nftables routes'),
        ('schema1_report', 'schema_version must be integer 7 (schemas 1/2/3/4/5/6 are not a T06 network-availability-hint gating verification)'),
        ('schema2_report', 'schema_version must be integer 7 (schemas 1/2/3/4/5/6 are not a T06 network-availability-hint gating verification)'),
        ('schema3_report', 'schema_version must be integer 7 (schemas 1/2/3/4/5/6 are not a T06 network-availability-hint gating verification)'),
        ('schema4_report', 'schema_version must be integer 7 (schemas 1/2/3/4/5/6 are not a T06 network-availability-hint gating verification)'),
        ('schema5_report', 'schema_version must be integer 7 (schemas 1/2/3/4/5/6 are not a T06 network-availability-hint gating verification)'),
        ('schema6_report', 'schema_version must be integer 7 (schemas 1/2/3/4/5/6 are not a T06 network-availability-hint gating verification)'),
        ('settlement_balance_three', 'T06 wallet balance settlement is not TESTKUDOS:2 with pending outgoing TESTKUDOS:0 and incoming TESTKUDOS:0'),
        ('settlement_bank_account_mismatch', 'T06 settlement bank credit is not exactly one exchange credit of TESTKUDOS:2'),
        ('settlement_bank_after_zero', 'T06 settlement bank credit is not exactly one exchange credit of TESTKUDOS:2'),
        ('settlement_bank_before_one', 'T06 settlement bank credit is not exactly one exchange credit of TESTKUDOS:2'),
        ('settlement_bank_incoming_wrong', 'T06 settlement bank credit is not exactly one exchange credit of TESTKUDOS:2'),
        ('settlement_bank_other_credit_wrong', 'T06 settlement bank credit is not exactly one exchange credit of TESTKUDOS:2'),
        ('settlement_bank_subject_no_match', 'T06 settlement bank credit is not exactly one exchange credit of TESTKUDOS:2'),
        ('settlement_bank_wrong_amount', 'T06 settlement bank credit is not exactly one exchange credit of TESTKUDOS:2'),
        ('settlement_claim_stats_extra', "T06 settlement merchant /claim log is not 2 request(s) with statuses {'200': 2}"),
        ('settlement_db_not_done', 'T06 settlement wallet DB aggregate does not show exactly two Done purchases'),
        ('settlement_ok_false', 'T06 settlement is not ok'),
        ('settlement_order_a_deposit_raw_wrong', 'T06 settlement order a settlement order is not paid, deposit TESTKUDOS:1, wired, no refund'),
        ('settlement_order_a_deposit_zero', 'T06 settlement order a settlement order is not paid, deposit TESTKUDOS:1, wired, no refund'),
        ('settlement_order_a_refunded', 'T06 settlement order a settlement order is not paid, deposit TESTKUDOS:1, wired, no refund'),
        ('settlement_order_b_not_wired', 'T06 settlement order b settlement order is not paid, deposit TESTKUDOS:1, wired, no refund'),
        ('settlement_pay_log_extra_200', "T06 settlement merchant /pay log is not 2 request(s) with statuses {'200': 2}"),
        ('settlement_pay_log_out_of_semantics', 'T06 settlement unexpectedly changed merchant /pay log beyond the two early payments'),
        ('settlement_step_missing', 'T06 settlement steps are incomplete or nonzero'),
        ('settlement_step_nonzero', 'T06 settlement steps are incomplete or nonzero'),
        ('settlement_summary_wrong', 'T06 settlement merchant private order summary is wrong'),
        ('settlement_tasks_a_present', 'T06 settlement order a payment task was not cleared'),
        ('settlement_timetravel_short', 'T06 settlement time travel is missing or below 60s'),
        ('settlement_transfer_count_two', 'T06 settlement does not show exactly one merchant transfer'),
        ('settlement_transfer_no_serial', 'T06 settlement transfer is not one confirmed TESTKUDOS:2 transfer with serial and execution time'),
        ('settlement_transfer_no_time', 'T06 settlement transfer is not one confirmed TESTKUDOS:2 transfer with serial and execution time'),
        ('settlement_transfer_unconfirmed', 'T06 settlement transfer is not one confirmed TESTKUDOS:2 transfer with serial and execution time'),
        ('settlement_transfer_wrong_amount', 'T06 settlement transfer is not one confirmed TESTKUDOS:2 transfer with serial and execution time'),
        ('settlement_transfers_two_entries', 'T06 settlement transfer summary is not exactly one transfer'),
        ('settlement_tx_pending', 'T06 settlement wallet transactions must be one withdrawal and two done payments only'),
        ('timeline_entry_not_object', 'T06 attempt timeline entry is not an object'),
        ('timeline_missing', 'T06 attempt timeline is missing'),
        ('timeline_missing_event', 'T06 attempt timeline is missing event refresh_observed_separately_from_payment'),
        ('timeline_out_of_order', 'T06 attempt timeline events are out of order'),
        ('timeline_unordered', 'T06 attempt timeline is not time-ordered'),
        ('true_probes_merchant_denied', 'T06 true_hint buyer merchant TLS probe real TLS success control did not pass'),
        ('true_probes_ok_false', 'T06 true_hint restricted probe batch is not ok'),
        ('true_probes_route_text_changed', 'T06 true_hint restricted nftables routes changed or differ from the baseline'),
        ('unexpected_purchase_component', 'T06 must not include completed T02 purchase component purchase'),
        ('wallet_balance_three', 'wallet component does not show the completed TESTKUDOS:4 prefund'),
        ('wrong_case', 'case must be T06'),
        ('wrong_control', 'comparison_control must be T05'),
        ('wrong_evidence_scope', "evidence_scope must be 'local_disposable_taler_stack_not_android' (local disposable Taler stack, not Android)"),
        ('invalid_report', 'tls flag untrusted_rejected is not true'),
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


def test_t06_nft_route_text_normalizes_live_counter_values():
    from tollgate_test_lab.p03 import lab

    before = (
        "chain output {\n"
        "  meta skuid 2001 ip daddr 127.0.0.13 tcp dport 8443 "
        "counter packets 0 bytes 0 accept\n"
        "  meta skuid 2001 counter packets 0 bytes 0 drop\n"
        "}"
    )
    after = (
        "chain output {\n"
        "  meta skuid 2001 ip daddr 127.0.0.13 tcp dport 8443 "
        "counter packets 13 bytes 780 accept\n"
        "  meta skuid 2001 counter packets 27 bytes 1620 drop\n"
        "}"
    )
    normalized = lab.TalerLab._nft_route_text_without_counter_values(before)
    assert normalized == lab.TalerLab._nft_route_text_without_counter_values(after)
    assert "packets" not in normalized and "bytes" not in normalized
    assert "skuid 2001" in normalized and "ip daddr 127.0.0.13" in normalized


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
