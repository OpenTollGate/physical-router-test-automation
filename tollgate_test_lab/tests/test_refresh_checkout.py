"""Focused accounting and fail-closed deferred refresh regressions."""
import pytest
from tollgate_test_lab.refresh_validation import validate
from tollgate_test_lab.p03.refresh_checkout import units, money
from tollgate_test_lab.tests.refresh_fixture import build

pytestmark = pytest.mark.isoc_unit


def fail(message):
    raise ValueError(message)


def test_refresh_fixture():
    from tollgate_test_lab.local_pytest import sanitize_obj
    validate(build(), fail)
    validate(sanitize_obj(build()), fail)


@pytest.mark.parametrize("amount", ["TESTKUDOS:0", "TESTKUDOS:1", "TESTKUDOS:0.36", "TESTKUDOS:1.28"])
def test_exact_arithmetic(amount):
    assert units(money(units(amount))) == units(amount)


@pytest.mark.parametrize("path,value", [
    (("initial_coins",), []), (("denomination_fees",), []),
    (("exact_coin_value",), "TESTKUDOS:0.32"),
    (("same_wallet_state",), False), (("additional_funding",), True),
    (("restricted_routes_unchanged",), False), (("merchant_tls_control", "tls_verified"), False),
    (("denied_probes", "ok"), False), (("restored_probes",), []),
    (("exact", "refresh", "refresh_pending_count"), 1),
    (("partial", "refresh", "refresh_pending_count"), 0),
    (("pending_after_settlement", "refresh_pending_count"), 0),
    (("recovered", "observation", "refresh_done_count"), 2),
    (("retained_units",), 8000000), (("partial_residual_units",), 0),
    (("final_balance", "available"), "TESTKUDOS:1"),
    (("retained_spend", "payment_evidence", "receipt_verified"), False),
    (("retained_spend", "amount_effective"), "TESTKUDOS:0.35"),
    (("settlement", "step_exit_codes", "transfer"), 1),
    (("settlement", "order_details_after_settlement", "partial", "refunded"), True),
    (("recovered_coins",), []),
])
def test_refresh_mutations(path, value):
    report = build()
    target = report
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    with pytest.raises(ValueError, match="T18-T20"):
        validate(report, fail)
