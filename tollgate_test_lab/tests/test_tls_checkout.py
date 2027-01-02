"""Synthetic fail-closed regression; actual wallet execution is opt-in real suite."""
import pytest
from tollgate_test_lab import local_pytest as runner
from tollgate_test_lab.tests import tls_fixture
from tollgate_test_lab.tls_validation import validate

pytestmark = pytest.mark.isoc_unit


def fail(message):
    raise runner.RefusalError(message)


def test_valid_synthetic_extension():
    validate(tls_fixture.build(), fail)


@pytest.mark.parametrize("name", ["untrusted_chain", "wrong_hostname"])
@pytest.mark.parametrize("path,value", [
    (("real_checkout",), True),
    (("wallet_attempt_executed",), False),
    (("routes",), "changed"),
    (("probe_tls", "ok"), True),
    (("wallet_tls_error_markers",), {}),
    (("retry", "bounded"), False),
    (("retry", "observation_seconds"), 50),
    (("retry", "task_snapshot", "last_error", "code"), 7013),
    (("wallet_db", "merchant_pay_sig_present"), True),
    (("wallet_db", "download_present"), True),
    (("abort", "task_after", "task_present"), True),
    (("order", "order_status"), "paid"),
    (("balance_after", "available"), "TESTKUDOS:2"),
    (("pay_requests_delta",), 1),
    (("entitlement_grants",), 1),
])
def test_rejects_negative_shortcuts(name, path, value):
    report = tls_fixture.build()
    node = report["negative_cases"][name]
    for key in path[:-1]:
        node = node[key]
    node[path[-1]] = value
    with pytest.raises(runner.RefusalError):
        validate(report, fail)


@pytest.mark.parametrize("key", ["trusted_control", "negative_cases", "negative_orders_final"])
def test_rejects_missing_evidence(key):
    report = tls_fixture.build()
    del report[key]
    with pytest.raises(runner.RefusalError):
        validate(report, fail)
