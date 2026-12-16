"""Live service stop/restart lifecycle contract (PR #1250).

A service stop must actually terminate the TollGate daemon(s). The pre-fix
init script overrode ``stop()``, which under procd did not perform the normal
teardown, so ``/etc/init.d/tollgate-wrt stop`` could leave a stray daemon and
:2121 listener alive across restarts. Restart is restored in ``finally`` so a
failed assertion cannot leave the test router down.
"""

import time

import pytest

pytestmark = [
    pytest.mark.story("O6"),
    pytest.mark.api,
    pytest.mark.extended,
    pytest.mark.destructive,
    pytest.mark.timeout(180),
]


def _daemon_pids(router):
    out = router.ssh("pgrep -f '^/usr/bin/tollgate-wrt' 2>/dev/null || true", timeout=15)
    return [line.strip() for line in out.splitlines() if line.strip()]


def _restart_and_wait(router, timeout=60):
    router.ssh("/etc/init.d/tollgate-wrt restart >/dev/null 2>&1 || /etc/init.d/tollgate-wrt start >/dev/null 2>&1 || true", timeout=30)
    deadline = time.time() + timeout
    while time.time() < deadline:
        if router.api_status("/") == 200:
            return True
        time.sleep(2)
    return False


def test_service_stop_terminates_daemon_and_restart_restores_api(router):
    assert router.api_status("/") == 200, "TollGate API must be up before the stop test"
    before = _daemon_pids(router)
    assert before, "expected a running /usr/bin/tollgate-wrt process before stop"

    try:
        router.ssh("/etc/init.d/tollgate-wrt stop", timeout=45)
        deadline = time.time() + 15
        while time.time() < deadline:
            if not _daemon_pids(router):
                break
            time.sleep(1)
        after = _daemon_pids(router)
        assert not after, (
            "service stop left TollGate daemon process(es) alive: "
            f"before={before} after={after}"
        )
    finally:
        assert _restart_and_wait(router), "TollGate API did not return after test cleanup restart"
