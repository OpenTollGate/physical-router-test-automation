"""Offline negative controls for the acceptance assertion, not payout logic."""

import json

import pytest

from tests.api.test_owner_payout_setup import assert_public_status


@pytest.mark.parametrize("expected", [False, True])
def test_exact_boolean_status(expected):
    assert_public_status(json.dumps({"owner_lightning_set": expected}), expected)


@pytest.mark.parametrize("payload", [
    {}, [], {"owner_lightning_set": 0}, {"owner_lightning_set": "false"},
    {"owner_lightning_set": None}, {"owner_lightning_set": True},
    {"owner_lightning_set": False, "lightning_address": "fixture@example.invalid"},
    {"owner_lightning_set": False, "identities": {}},
])
def test_bad_or_leaking_status_rejected(payload):
    with pytest.raises(AssertionError):
        assert_public_status(json.dumps(payload), False)
