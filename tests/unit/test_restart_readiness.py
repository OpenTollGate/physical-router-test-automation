"""Router.restart_backend returns only after the kind=10021 ad is served.

Live evidence (2026-12-28, NR7101 a6e4, mipsel_24kc, PRTA 55d0ed0): the
old method slept two seconds, then waited for readiness on the rust family
only. On the Go backend it returned while the daemon was still probing
mints (API bound at +0 s, ad served at +27-30 s), and every test that
followed the restart read a 503 (test_health root/pay/balance,
test_deployed_contracts discovery advertisement). Worse, the early
status check sent every packaged install down the legacy /tmp/tollgate
fallback path.
"""
import pytest
from lib.router import Router

pytestmark = [pytest.mark.story("P3")]

MANAGED = "/etc/init.d/tollgate-wrt"
LEGACY_LAUNCH = "setsid /tmp/tollgate"


def make_router(managed=True, ad_raises=False, cli_ready=True):
    router = Router("10.99.99.1", "10.99.99.186", "aa:bb:cc:dd:ee:ff", "test.lan")
    commands = []
    state = {"ad_seen": False, "ad_calls": 0, "cli_calls": 0}

    def fake_ssh(cmd, timeout=None):
        commands.append(cmd)
        if cmd.startswith("test -f " + MANAGED):
            return "yes\n" if managed else "no\n"
        return ""

    def fake_wait_for_backend_ad(timeout=45.0, interval=2.0):
        state["ad_calls"] += 1
        if ad_raises:
            raise TimeoutError(f"backend ad (kind=10021) not served within {timeout:.0f}s")
        state["ad_seen"] = True

    def fake_wait_for_cli_socket(timeout=30, interval=1):
        state["cli_calls"] += 1
        assert state["ad_seen"], "CLI socket polled before the ad was served"
        return cli_ready

    router.ssh = fake_ssh
    router.wait_for_backend_ad = fake_wait_for_backend_ad
    router.wait_for_cli_socket = fake_wait_for_cli_socket
    return router, commands, state


def test_returns_only_after_the_ad():
    router, commands, state = make_router()
    router.restart_backend(timeout=7)
    assert state["ad_calls"] == 1 and state["ad_seen"]
    assert any(c.startswith("service tollgate-wrt restart") for c in commands)
    assert state["cli_calls"] == 1


def test_managed_install_never_takes_the_tmp_fallback():
    """A slow-to-warm backend is not a missing service."""
    router, commands, _ = make_router()
    router.restart_backend()
    assert not any(LEGACY_LAUNCH in c or "killall tollgate" in c for c in commands)


def test_raises_when_the_ad_never_comes():
    router, commands, _ = make_router(ad_raises=True)
    with pytest.raises(RuntimeError, match="did not serve its ad"):
        router.restart_backend(timeout=3)
    assert not any(LEGACY_LAUNCH in c for c in commands)


def test_missing_cli_socket_raises_after_the_ad():
    router, _, _ = make_router(cli_ready=False)
    with pytest.raises(RuntimeError, match="CLI socket"):
        router.restart_backend()


def test_image_without_init_script_uses_the_legacy_launch():
    router, commands, state = make_router(managed=False)
    router.restart_backend()
    assert any(LEGACY_LAUNCH in c for c in commands)
    assert not any(c.startswith("service tollgate-wrt restart") for c in commands)
    assert state["ad_seen"]


def test_ssh_failure_on_the_init_script_check_is_not_swallowed():
    router, _, _ = make_router()

    def broken_ssh(cmd, timeout=None):
        raise ConnectionResetError("ssh died on restart")

    router.ssh = broken_ssh
    with pytest.raises(ConnectionResetError):
        router.restart_backend()
