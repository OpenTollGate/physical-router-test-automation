"""Live AP health watchdog recovery (tollgate-module-basic-go#1322).

Selects an enabled AP interface on a radio that has no active STA (the
watchdog deliberately skips STA-carrying radios), forces the interface down,
and requires the daemon to bring it back within the monitor's budget without
restarting the daemon. Destructive: restores AP state via wifi up in finally.
"""

import json
import time

import pytest

pytestmark = [
    pytest.mark.story("O6"),
    pytest.mark.api,
    pytest.mark.extended,
    pytest.mark.destructive,
    pytest.mark.physical_hardware,
    pytest.mark.timeout(300),
]


def _ap_only_iface(router):
    raw = router.ssh("ubus call network.wireless status", timeout=20)
    data = json.loads(raw)
    for radio_name, radio in data.items():
        if radio.get("disabled") or radio.get("config", {}).get("disabled"):
            continue
        ifaces = radio.get("interfaces") or []
        if any(i.get("config", {}).get("mode") == "sta" for i in ifaces):
            continue
        for iface in ifaces:
            cfg = iface.get("config") or {}
            if cfg.get("mode") == "ap" and not cfg.get("disabled") and iface.get("ifname"):
                return radio_name, iface["ifname"]
    return None, None


def _operstate(router, ifname):
    return router.ssh(f"cat /sys/class/net/{ifname}/operstate 2>/dev/null || echo missing", timeout=10).strip()


def _pid(router):
    return router.ssh("pgrep -f '^/usr/bin/tollgate-wrt' | head -1", timeout=10).strip()


def test_unhealthy_ap_recovers_without_daemon_restart(router):
    radio, ifname = _ap_only_iface(router)
    if not radio:
        pytest.skip("no enabled AP-only radio on this router (watchdog skips STA-carrying radios)")

    pid_before = _pid(router)
    assert pid_before, "tollgate-wrt is not running"

    try:
        router.ssh(f"ip link set {ifname} down", timeout=15)
        deadline = time.time() + 180
        recovered = False
        while time.time() < deadline:
            if _operstate(router, ifname) == "up":
                recovered = True
                break
            time.sleep(4)
        assert recovered, (
            f"{ifname} did not recover to up after being forced down; "
            "AP health watchdog did not reload the radio"
        )
        assert _pid(router) == pid_before, "daemon restarted during AP recovery"
    finally:
        router.ssh(f"wifi up {radio} >/dev/null 2>&1 || true; ip link set {ifname} up 2>/dev/null || true", timeout=20)
