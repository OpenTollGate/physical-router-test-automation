"""Unit tests for the minimum-OpenWrt refusal in :mod:`lib.test_readiness`.

``ensure_ready`` is reached with no pytest session gate —
``tests/scenarios/test_net4sats_ux.py`` calls it from a module fixture with its
own ``ROUTER_IP`` — so the refusal there has to stand on its own: a device below
25.12.7 (or naming no stable release) is reported NOT READY and **nothing is
written to it**, by either entry (:meth:`ReadinessReport.fix` and the retry in
:func:`ensure_ready`).  The probes are stubbed so the "writes" are lists.
"""

from __future__ import annotations

import pytest

from lib import openwrt_minimum as om
from lib import test_readiness as tr
from lib.test_readiness import Check, ReadinessReport, ensure_ready

pytestmark = [pytest.mark.story("P6")]

ENV = {om.ALLOW_UNSUPPORTED_ENV: "1"}
OLD = "DISTRIB_RELEASE=24.10.1\nDISTRIB_DESCRIPTION=OpenWrt 24.10.1 r1-2\n"
GOOD = "DISTRIB_RELEASE=25.12.7\nDISTRIB_DESCRIPTION=OpenWrt 25.12.7 r1-2\n"

#: what fix() would send to a device for the OTHER failed checks — every one a write
WRITES = (
    "/etc/init.d/tollgate-wrt start",
    "/etc/init.d/nodogsplash restart",
    "uci set nodogsplash.@nodogsplash[0].gatewayname='net4sats'",
    "ndsctl deauth",
)


@pytest.fixture
def sent(monkeypatch):
    """Every command ensure_ready/fix would send, and none of it actually sent."""
    commands: list[tuple[str, str]] = []
    monkeypatch.setattr(tr, "_ssh", lambda ip, cmd, password, timeout=15: (commands.append(("ssh", cmd)), ("", 0))[1])
    monkeypatch.setattr(tr, "_adb", lambda cmd, timeout=15: (commands.append(("adb", cmd)), ("", 0))[1])
    monkeypatch.setattr(tr, "_adb_local", lambda cmd, timeout=20: (commands.append(("adb-local", cmd)), ("", 0))[1])
    monkeypatch.setattr(tr.time, "sleep", lambda seconds: None)
    return commands


def _ready_report() -> ReadinessReport:
    return ReadinessReport(checks=[Check("router_ssh", True), tr.openwrt_minimum_check(GOOD)])


def _report(release_probe: str) -> ReadinessReport:
    """What _check_ready records for a reachable device whose services are down."""
    return ReadinessReport(
        checks=[
            Check("router_ssh", True, "SSH to 192.0.2.1"),
            tr.openwrt_minimum_check(release_probe, device="the router at 192.0.2.1"),
            Check("tollgate_running", False, "pgrep: DOWN"),
            Check("nds_running", False, "pgrep: DOWN"),
            Check("nds_branding", False, "gatewayname: OpenWrt"),
            Check("test_mint", False, "mint refs: 0"),
        ],
        router_ip="192.0.2.1",
        password="x",
        phone_mac="02:00:00:00:00:01",
    )


# ---------------------------------------------------------------------------
# entry 1 — ReadinessReport.fix()
# ---------------------------------------------------------------------------


def test_fix_writes_nothing_after_the_minimum_refusal(sent):
    report = _report(OLD)
    assert report.refused_by_minimum
    assert not report.ready
    report.fix()
    assert sent == []


def test_fix_writes_nothing_for_a_build_that_names_no_release(sent):
    report = _report("DISTRIB_RELEASE=SNAPSHOT\nDISTRIB_DESCRIPTION=OpenWrt SNAPSHOT r1-2\n")
    assert report.refused_by_minimum
    report.fix()
    assert sent == []


def test_fix_still_fixes_the_rest_when_the_minimum_passes(sent):
    """The refusal stops fix() only for a refused device: otherwise it works as before."""
    report = _report(GOOD)
    assert not report.refused_by_minimum
    report.fix()
    sent_commands = [cmd for _, cmd in sent]
    assert "/etc/init.d/tollgate-wrt start" in sent_commands
    assert "/etc/init.d/nodogsplash restart" in sent_commands
    assert any(cmd.startswith("uci set nodogsplash") for cmd in sent_commands)


def test_fix_still_fixes_the_rest_under_the_override(sent):
    report = _report(OLD)
    report.checks[1] = tr.openwrt_minimum_check(OLD, env=ENV)
    assert not report.refused_by_minimum
    report.fix()
    assert "/etc/init.d/tollgate-wrt start" in [cmd for _, cmd in sent]


# ---------------------------------------------------------------------------
# entry 2 — ensure_ready() (the one tests/scenarios/test_net4sats_ux.py calls)
# ---------------------------------------------------------------------------


def test_ensure_ready_returns_not_ready_and_writes_nothing_on_a_below_minimum_device(sent, monkeypatch):
    probes = iter([_report(OLD), _report(OLD), _report(OLD)])
    monkeypatch.setattr(tr, "_check_ready", lambda ip, password, mac: next(probes))
    report = ensure_ready(router_ip="192.0.2.1", password="x", phone_mac="02:00:00:00:00:01", auto_fix=True, max_fix_attempts=2)
    assert not report.ready
    assert report.refused_by_minimum
    assert sent == []  # no start, no restart, no uci commit, no deauth — not once, not twice


def test_ensure_ready_under_the_override_still_fixes(sent, monkeypatch):
    first = _report(OLD)
    first.checks[1] = tr.openwrt_minimum_check(OLD, env=ENV)
    probes = iter([first, _ready_report()])
    monkeypatch.setattr(tr, "_check_ready", lambda ip, password, mac: next(probes))
    report = ensure_ready(router_ip="192.0.2.1", password="x", phone_mac="02:00:00:00:00:01", auto_fix=True, max_fix_attempts=2)
    assert report.ready
    assert "/etc/init.d/tollgate-wrt start" in [cmd for _, cmd in sent]


def test_ensure_ready_still_retries_when_the_minimum_passes(sent, monkeypatch):
    """No regression for the ordinary path: a device at the minimum is fixed and re-checked."""
    probes = iter([_report(GOOD), _report(GOOD), _ready_report()])
    monkeypatch.setattr(tr, "_check_ready", lambda ip, password, mac: next(probes))
    report = ensure_ready(router_ip="192.0.2.1", password="x", phone_mac="02:00:00:00:00:01", auto_fix=True, max_fix_attempts=2)
    assert report.ready
    assert len([1 for _, cmd in sent if cmd == "/etc/init.d/tollgate-wrt start"]) == 2  # two fix rounds


def test_the_net4sats_ux_fixture_calls_ensure_ready_with_auto_fix():
    """The path with no session gate really goes through ensure_ready(auto_fix=True)."""
    from pathlib import Path

    source = (Path(__file__).resolve().parents[1] / "scenarios" / "test_net4sats_ux.py").read_text()
    fixture = source[source.index("def ensure_readiness():"):source.index("def reset_between_tests")]
    assert "from lib.test_readiness import ensure_ready" in fixture
    assert "auto_fix=True" in fixture
    assert "assert report.ready" in fixture  # a refused device fails the module up front
