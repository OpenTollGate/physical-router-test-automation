"""Physical-router contract for staged address-plan safety boundaries.

The staged apply helper is dry-run/planner code in this PR; the existing
read-only address-plan command must not create rollback backup/token files or
mutate network/dhcp/tollgate UCI state.
"""

import pytest

from lib.helpers import parse_json_or_fail

pytestmark = [pytest.mark.story("O4"), pytest.mark.api, pytest.mark.go_only, pytest.mark.smoke]

_TOKEN = "/etc/tollgate/address-plan-rollback.pending"
_BACKUP = "/etc/tollgate/address-plan-backup.uci"


def test_address_plan_command_is_read_only_and_leaves_no_rollback_state(router):
    before = (
        router.ssh("uci -q show network; uci -q show dhcp; uci -q show tollgate"),
        router.ssh(f"test -e {_TOKEN}; echo token=$?; test -e {_BACKUP}; echo backup=$?"),
    )
    raw = router.ssh("tollgate --json network address-plan", timeout=30)
    response = parse_json_or_fail(raw, "tollgate --json network address-plan")
    assert response.get("success") is True, response
    after = (
        router.ssh("uci -q show network; uci -q show dhcp; uci -q show tollgate"),
        router.ssh(f"test -e {_TOKEN}; echo token=$?; test -e {_BACKUP}; echo backup=$?"),
    )
    assert after == before
    assert "token=1" in after[1] and "backup=1" in after[1], after[1]
