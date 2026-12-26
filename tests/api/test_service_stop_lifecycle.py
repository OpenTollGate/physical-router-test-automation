"""Live service stop/restart lifecycle contract (PR #1250).

A service stop must actually terminate the TollGate daemon(s). The pre-fix
init script overrode ``stop()``, which under procd did not perform the normal
teardown, so ``/etc/init.d/tollgate-wrt stop`` could leave a stray daemon and
:2121 listener alive across restarts. Restart is restored in ``finally`` so a
failed assertion cannot leave the test router down.
"""

import sys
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


def _service_listening(router):
    out = router.ssh("/etc/init.d/tollgate-wrt status 2>&1 || true", timeout=15)
    return "running: API" in out


def _restart_and_wait(router, timeout=90):
    router.ssh("/etc/init.d/tollgate-wrt restart >/dev/null 2>&1 || /etc/init.d/tollgate-wrt start >/dev/null 2>&1 || true", timeout=30)
    deadline = time.time() + timeout
    while time.time() < deadline:
        if _daemon_pids(router) and _service_listening(router):
            return True
        time.sleep(2)
    return False


def test_service_stop_sweeps_stray_daemon_holder(router):
    before = _daemon_pids(router)
    assert before, "expected a running /usr/bin/tollgate-wrt process before stop"
    assert _service_listening(router), "TollGate API listener must be up before the stop test"

    try:
        # Stop the procd-managed instance, then start a manual (non-procd)
        # copy whose argv matches the init script's anchored PROG pattern.
        # On the pre-fix script nothing sweeps it when service stop runs again.
        router.ssh("/etc/init.d/tollgate-wrt stop >/dev/null 2>&1 || true", timeout=45)
        deadline = time.time() + 15
        while time.time() < deadline and _daemon_pids(router):
            time.sleep(1)
        assert not _daemon_pids(router), "managed daemon did not stop before stray launch"

        router.ssh(
            "cp /usr/bin/tollgate-wrt /usr/bin/tollgate-wrt-stray && "
            "chmod 755 /usr/bin/tollgate-wrt-stray && "
            "/usr/bin/tollgate-wrt-stray >/tmp/tollgate-stray.log 2>&1 & "
            "echo $! > /tmp/tollgate-stray.pid",
            timeout=20,
        )
        time.sleep(1)
        stray_pid = router.ssh("cat /tmp/tollgate-stray.pid", timeout=10).strip()
        assert stray_pid
        stray_before = _daemon_pids(router)
        assert stray_before, "stray holder process did not start"

        router.ssh("/etc/init.d/tollgate-wrt stop >/dev/null 2>&1 || true", timeout=45)
        deadline = time.time() + 15
        while time.time() < deadline:
            if not _daemon_pids(router):
                break
            time.sleep(1)
        after = _daemon_pids(router)
        assert not after, (
            "service stop left TollGate stray process(es) alive: "
            f"stray_before={stray_before} after={after} stray_pid={stray_pid}"
        )
    finally:
        router.ssh(
            "pkill -9 -f '^/usr/bin/tollgate-wrt-stray' 2>/dev/null || true; "
            "rm -f /tmp/tollgate-stray.pid /tmp/tollgate-stray.log /usr/bin/tollgate-wrt-stray",
            timeout=15,
        )
        restored = _restart_and_wait(router)
        if not restored and sys.exc_info()[0] is None:
            pytest.fail("TollGate service did not return after test cleanup restart")
