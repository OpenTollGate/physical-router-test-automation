"""Exercise production report assembly, with service operations replaced locally."""

import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from tollgate_test_lab import local_pytest as runner
from tollgate_test_lab.p03 import lab
from tollgate_test_lab.tests import t12_fixture, tls_fixture
from tollgate_test_lab.p03 import tls_checkout, refresh_checkout
from tollgate_test_lab.tests import refresh_fixture

pytestmark = pytest.mark.isoc_unit


def test_run_acceptance_assembles_and_validates_report(tmp_path, monkeypatch):
    env = {
        "TOLLGATE_RUN_ID": "assembly-regression",
        "TOLLGATE_ISOLATION_IMAGE": "local/lab@sha256:" + "a" * 64,
        "TOLLGATE_ISOLATION_IMAGE_ID": "sha256:" + "b" * 64,
        "TOLLGATE_PROBE_TARGETS_JSON": json.dumps([
            {"category": "management", "host": "192.0.2.1", "port": 443},
            {"category": "external", "host": "1.1.1.1", "port": 443},
        ]),
        runner.REAL_REPORT_ENV: str(tmp_path / "verification.json"),
    }
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(runner, "CONTAINER_OUT_MOUNT", str(tmp_path))
    monkeypatch.setattr(lab.socket, "gethostname", lambda: "c" * 12)
    original_exists = Path.exists
    monkeypatch.setattr(
        Path, "exists", lambda path: str(path) == "/.dockerenv" or original_exists(path)
    )
    template = t12_fixture.build_report(env, "c" * 64)
    components = template["components"]
    # Only replace external effects. run_acceptance itself constructs every
    # component and the final envelope, writes JSON and executes its finally.
    stack = object.__new__(lab.TalerLab)
    stack.master_pub = "synthetic-public-key"
    for name in (
        "start_postgres", "configure_local_names", "configure_actors",
        "start_nginx", "harden_root_artifacts",
    ):
        monkeypatch.setattr(stack, name, Mock())
    wallet = components["wallet"]
    funding = components["funding"]
    outputs = {
        "collect_versions": (template["versions"], {}),
        "generate_tls_and_terms": {},
        "start_bank": {"currency": "TESTKUDOS"},
        "start_exchange": {
            "config": {"version": "1.6.16", "build_version": "1.6.16"},
            "keys_summary": components["exchange"]["keys"],
            "terms_http_status": 200, "terms_length": 100,
        },
        "start_merchant": {
            **components["merchant"],
            "config": {"build_version": "1.6.24", "exchanges": [
                {"currency": "TESTKUDOS", "base_url": lab.EXCHANGE_URL},
            ]},
        },
        "run_wallet_funding": {
            **wallet,
            "withdrawal_tx": wallet["withdrawal_transaction"],
            "account_create_status": funding["account_create_http_status"],
            "bank_token_status": funding["bank_auth_http_status"],
            "withdrawal_create_status": funding["withdrawal_create_http_status"],
            "selection_done": True, "confirm_status": 204,
            "withdraw_exit_code": 0, "withdrawal_tx_count": 1,
        },
        "run_dns_tls_comparison": components["dns_tls_comparison"],
        "verify_tls": components["tls"],
        "run_isolation_probe": components["isolation"],
        "cleanup": components["cleanup"],
        "failure_diagnostics": "synthetic service failure",
    }
    for name, output in outputs.items():
        monkeypatch.setattr(stack, name, Mock(return_value=output))
    monkeypatch.setattr(tls_checkout, "run", Mock(return_value=tls_fixture.build()))
    monkeypatch.setattr(refresh_checkout, "run", Mock(return_value=refresh_fixture.build()))
    report = stack.run_acceptance()
    stack.cleanup.assert_called_once_with()
    assert report == json.loads(Path(env[runner.REAL_REPORT_ENV]).read_text())
    assert report["covered_ids"] == ["T18", "T19", "T20"]
    runner.validate_verification_report(
        report, run_id=env["TOLLGATE_RUN_ID"], container_hostname="c" * 12,
        image_ref=env["TOLLGATE_ISOLATION_IMAGE"],
        image_id=env["TOLLGATE_ISOLATION_IMAGE_ID"], expected_probe_count=2,
    )
    # The actual assembly must fail closed and still clean up when wallet TLS
    # evidence is missing, rather than producing a successful report envelope.
    stack.cleanup.reset_mock()
    monkeypatch.setattr(tls_checkout, "run", Mock(return_value={}))
    with pytest.raises(lab.LabError, match="T16-T17"):
        stack.run_acceptance()
    stack.cleanup.assert_called_once_with()
    report["covered_ids"] = ["T12"]
    with pytest.raises(runner.RefusalError, match="envelope"):
        runner.validate_verification_report(
            report, run_id=env["TOLLGATE_RUN_ID"], container_hostname="c" * 12,
            image_ref=env["TOLLGATE_ISOLATION_IMAGE"],
            image_id=env["TOLLGATE_ISOLATION_IMAGE_ID"], expected_probe_count=2,
        )
