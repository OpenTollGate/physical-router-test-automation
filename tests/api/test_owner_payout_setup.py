"""Read-only acceptance for backend#1349 / portal#112 / installer#182.

Stage unset/configured owner fixtures through the existing installer/feed lane
on a reserved lab venue, then run each with OWNER_PAYOUT_EXPECT_SET=0 or 1.
No payout is initiated and no identity/credential is written by these tests.
"""

import json
import os
import shlex

import pytest

pytestmark = [pytest.mark.api, pytest.mark.extended, pytest.mark.go_only,
              pytest.mark.virtual_lab, pytest.mark.required]


def assert_public_status(body, expected):
    """An exact allowlist prevents addresses/identities leaking to guests."""
    status = json.loads(body)
    assert isinstance(status, dict), "owner status must be an object"
    assert set(status) == {"owner_lightning_set"}, "unexpected public status fields"
    assert type(status["owner_lightning_set"]) is bool, "setup fact must be boolean"
    assert status["owner_lightning_set"] is expected, "unexpected setup fact"


@pytest.fixture
def owner_expected():
    value = os.environ.get("OWNER_PAYOUT_EXPECT_SET")
    if value not in ("0", "1"):
        pytest.skip("NOT VERIFIED: stage owner fixture and set OWNER_PAYOUT_EXPECT_SET=0|1")
    return value == "1"


def test_owner_setup_persisted_and_reported(router, owner_expected):
    # Read only the setup fact, never bring identities/private keys into logs.
    persisted = router.ssh(
        "jq -c '[.public_identities[]? | select(.name == \"owner\") | "
        "(.lightning_address // \"\")] | any(.[]; test(\"[^[:space:]]\"))' "
        "/etc/tollgate/identities.json"
    ).strip()
    assert persisted == json.dumps(owner_expected), "persisted owner setup fact differs"
    cli = router.ssh(
        "tollgate --json config get | jq -c "
        "'{success, owner_lightning_set: .data.owner_lightning_set}'"
    )
    cli = json.loads(cli)
    assert cli.get("success") is True, "config get failed"
    assert cli.get("owner_lightning_set") is owner_expected
    auth = json.loads(router.ssh("printf '{}' | /usr/libexec/rpcd/tollgate call auth_status"))
    assert auth.get("owner_lightning_set") is owner_expected
    assert "lightning_address" not in auth, "auth_status exposed an owner address"
    assert_public_status(router.api_body("/owner-payout-status"), owner_expected)


def test_guest_owner_payout_status_privacy(router, adb, owner_expected):
    # Use the canonical dedicated client adapter, not loopback or a lab-host radio.
    if not getattr(adb, "is_container", False):
        pytest.skip("NOT VERIFIED: requires reserved --client=container guest fixture")
    state = router.get_nds_state(adb.wifi_mac())
    assert state == "Preauthenticated", "stage a preauthenticated guest before this read-only test"
    url = os.environ.get("OWNER_PAYOUT_GUEST_URL", "")
    if not url.startswith("http://") or not url.endswith("/owner-payout-status"):
        pytest.skip("NOT VERIFIED: set OWNER_PAYOUT_GUEST_URL to the DUT guest-facing endpoint")
    output = adb.shell(
        f"curl --noproxy '*' -sS --max-time 10 -w '\\n%{{http_code}}' {shlex.quote(url)}"
    )
    body, _, code = output.rpartition("\n")
    assert code == "200", "guest owner status endpoint did not return HTTP 200"
    assert_public_status(body, owner_expected)
    assert router.get_nds_state(adb.wifi_mac()) == "Preauthenticated", "status probe granted access"
