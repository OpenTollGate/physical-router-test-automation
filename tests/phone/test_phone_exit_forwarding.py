"""Unattended A/B pin control for the phone exit, driven through the real APK.

This automates what was done by hand: one harness binary sends an identical UDP
nonce through the Android exit in two legs that differ only in the npub pinned in
the app. The positive leg must produce a reply at an independently listening
endpoint; the negative leg must produce none while the mesh session is live.

Requires:
  * the demo APK installed and VPN consent already granted on a disposable device
  * ``PHONE_EXIT_ALLOW_CONNECT=1`` (this test starts and stops a VPN)
  * ``PHONE_EXIT_PIN_HARNESS=/path/to/android_exit_pin_control`` built from
    felixfelix-bot/fips-phone-exit's ``shim`` crate, and the phone's IPv6 in
    ``PHONE_EXIT_PHONE_ADDR``
  * ``PHONE_EXIT_ISOLATED_RUNNER=scripts/run-phone-exit-isolated.sh`` on any host
    carrying a deny-all FIPS ACL. Without it the harness inherits that ACL, never
    forms a mesh session, and the control leg fails in a way that looks like a
    forwarding defect.
  * ``PHONE_EXIT_OTHER_NPUB`` — any other well-formed npub, used as the
    non-pinned peer in the negative leg

The exit needs roughly two minutes to begin forwarding a fresh flow, so each leg
waits well past that. Nothing here proves protection on a physical device, TCP pin
enforcement, or behaviour across screen-off/Doze.
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
import socket
import subprocess
import time

import pytest

pytestmark = [pytest.mark.phone, pytest.mark.android_only]

_spec = importlib.util.spec_from_file_location(
    "_phone_exit_demo",
    os.path.join(os.path.dirname(__file__), "test_phone_exit_demo.py"),
)
demo = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(demo)

ENDPOINT_PORT = 19284
SOCKET_PORT = 19285
HARNESS_DEADLINE = 300        # the harness's own send window
FORWARDING_DEADLINE = 260     # how long the exit may take to start forwarding
SESSION_DEADLINE = 90         # how long the mesh session may take to come up
ENDPOINT_GRACE = 30           # endpoint lingers after the harness exits


def _require(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        pytest.skip(f"set {name} to run the unattended pin control")
    return value


class Endpoint:
    """A UDP echo that records whether the exit really forwards."""

    def __init__(self) -> None:
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        # A bind failure here would silently invalidate a negative leg, so it
        # is fatal: no leg may run against a listener that is not listening.
        self.sock.bind(("127.0.0.1", ENDPOINT_PORT))
        self.sock.settimeout(0.5)
        self.packets = 0
        self.first: str | None = None
        self.deadline = time.monotonic() + FORWARDING_DEADLINE + ENDPOINT_GRACE

    def serve(self) -> None:
        while time.monotonic() < self.deadline:
            try:
                data, addr = self.sock.recvfrom(2048)
            except socket.timeout:
                continue
            except OSError:
                break
            self.packets += 1
            if self.first is None:
                self.first = data.decode(errors="replace")
            try:
                self.sock.sendto(data, addr)
            except OSError:
                pass

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass


class Leg:
    def __init__(self, mode: str, harness: str, phone: str) -> None:
        self.mode = mode
        self.harness = harness
        self.phone = phone
        self.log = f"/tmp/phone-exit-pin-{mode}.log"
        # The harness holds its measurement window closed until this file exists.
        # Without it, the ~40 s of UI automation needed to pin and connect the app
        # is spent out of the window that is supposed to measure forwarding.
        self.gate = f"/tmp/phone-exit-pin-{mode}.gate"
        self.proc: subprocess.Popen | None = None
        if os.path.exists(self.gate):
            os.unlink(self.gate)

    def open_gate(self) -> None:
        with open(self.gate, "w") as fh:
            fh.write("open")

    def start(self) -> str:
        out = open(self.log, "wb")
        # The bench host carries a deny-all FIPS ACL in /etc/fips. A harness run
        # directly inherits it and cannot establish a mesh session, which looks
        # exactly like a forwarding failure. The isolated runner bind-mounts a
        # private copy in a mount namespace so the test sees stock config.
        runner = os.environ.get("PHONE_EXIT_ISOLATED_RUNNER", "").strip()
        cmd = [runner, self.harness, self.phone, self.mode] if runner else [self.harness, self.phone, self.mode]
        self.proc = subprocess.Popen(
            cmd, stdout=out, stderr=subprocess.STDOUT,
            env={**os.environ, "PIN_GATE": self.gate},
        )
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            text = open(self.log, errors="replace").read()
            hit = re.search(r"NODE_NPUB=(npub\w+)", text)
            if hit:
                return hit.group(1)
            if self.proc.poll() is not None:
                pytest.fail(f"{self.mode} harness died before starting:\n{text}")
            time.sleep(0.5)
        pytest.fail(f"{self.mode} harness never printed its npub:\n{open(self.log).read()}")

    def wait(self) -> tuple[int, str]:
        assert self.proc is not None
        rc = self.proc.wait(timeout=HARNESS_DEADLINE + 60)
        return rc, open(self.log, errors="replace").read()


def _status(dev: demo.Device) -> dict:
    r = subprocess.run(
        [dev.adb, "-s", dev.serial, "shell", "run-as", demo.DEMO_PKG, "nc", "-U", "-W", "8",
         "files/control.sock"],
        input=json.dumps({"command": "show_status"}) + "\n",
        text=True, capture_output=True, timeout=45,
    )
    return json.loads(r.stdout)["data"]


def _control(dev: demo.Device, cmd: dict) -> str:
    r = subprocess.run(
        [dev.adb, "-s", dev.serial, "shell", "run-as", demo.DEMO_PKG, "nc", "-U", "-W", "8",
         "files/control.sock"],
        input=json.dumps(cmd) + "\n", text=True, capture_output=True, timeout=45,
    )
    return r.stdout.strip()


def _dial(dev: demo.Device, npub: str) -> None:
    got = _control(dev, {"command": "connect",
                         "params": {"npub": npub, "address": f"10.0.2.2:{SOCKET_PORT}",
                                    "transport": "udp"}})
    assert '"status":"ok"' in got, f"phone refused to dial the harness: {got[:200]}"


def _pin_enable_connect(dev: demo.Device, npub: str) -> None:
    """Pin npub, enable the exit, and bring the VPN up. Order matters: saving a
    pin disconnects the mesh, so the dial must come after this returns."""
    dev.shell("input keyevent KEYCODE_WAKEUP")
    dev.shell("wm dismiss-keyguard")
    dev.shell(f"am start -n {demo.DEMO_PKG}/org.fips.android.MainActivity")
    time.sleep(2)
    dev.tap("nav_overview")
    if "FipsVpnService" in dev.dumpsys("activity services", demo.DEMO_PKG):
        dev.tap("connect_toggle")
        time.sleep(6)

    dev.open_settings()
    dev.set_text("phone_exit_peer", npub)
    dev.shell("input keyevent KEYCODE_BACK")
    dev.tap("phone_exit_save_peer")
    assert dev.pref(demo.K_PEER) == npub, "the app did not persist the pinned npub"
    if dev.pref(demo.K_ENABLED) != "true":
        dev.tap("phone_exit_enabled")
    assert dev.pref(demo.K_ENABLED) == "true", "the app did not persist the enabled exit"

    dev.tap("nav_overview")
    dev.tap("connect_toggle")
    time.sleep(8)
    assert "FipsVpnService" in dev.dumpsys("activity services", demo.DEMO_PKG), \
        "VPN did not come up"


def _run_leg(dev: demo.Device, mode: str, pin: str, harness: str, phone: str) -> tuple[int, str, Endpoint, bool]:
    endpoint = Endpoint()
    import threading
    server = threading.Thread(target=endpoint.serve, daemon=True)
    server.start()
    try:
        leg = Leg(mode, harness, phone)
        node = leg.start()
        # In the positive leg the pin IS the node that just started, which is only
        # known now; in the negative leg the caller supplies a different npub.
        pinned = node if mode == "positive" else pin
        try:
            _pin_enable_connect(dev, pinned)
            _dial(dev, node)
            # Wait for the mesh session to be genuinely live before the window
            # opens. Opening it right after the dial measures a socket that has
            # not come up yet, which is how an earlier run recorded a false zero
            # in the control leg.
            session_deadline = time.monotonic() + SESSION_DEADLINE
            while time.monotonic() < session_deadline:
                try:
                    st = _status(dev)
                except Exception:  # noqa: BLE001 — transient read is not a verdict
                    st = {}
                if st.get("session_count", 0) >= 1 and st.get("peer_count", 0) >= 1:
                    break
                time.sleep(2)
            leg.open_gate()
            # A zero in the negative leg only means something if a session was
            # actually live, so observe it while the harness is still sending
            # rather than after it has stopped.
            session_seen = False
            while leg.proc and leg.proc.poll() is None:
                try:
                    st = _status(dev)
                except Exception:  # noqa: BLE001 — a transient read is not a verdict
                    st = {}
                if st.get("session_count", 0) >= 1 and st.get("peer_count", 0) >= 1:
                    session_seen = True
                time.sleep(5)
            rc, text = leg.wait()
        finally:
            if leg.proc and leg.proc.poll() is None:
                leg.proc.terminate()
        server.join(timeout=FORWARDING_DEADLINE + ENDPOINT_GRACE + 10)
        return rc, text, endpoint, session_seen
    finally:
        endpoint.close()


@pytest.fixture(scope="module")
def dev() -> "demo.Device":
    """The same device fixture as the demo suite, reused rather than duplicated."""
    serial = os.environ.get("PHONE_SERIAL", "")
    if not serial:
        pytest.skip("set PHONE_SERIAL to the demo emulator/device")
    out = subprocess.run([demo._adb_bin(), "devices"], capture_output=True, text=True).stdout
    if not re.search(rf"^{re.escape(serial)}\s+device$", out, re.M):
        pytest.skip(f"{serial} not attached in state=device")
    return demo.Device(serial)


# The exit needs roughly two minutes to begin forwarding a fresh flow, so both
# legs together exceed the suite's global 60 s cap by design. Without this the
# run dies in the control leg and reads like a product failure.
@pytest.mark.timeout(900)
def test_pin_control_forwards_only_to_the_pinned_peer(dev: demo.Device):
    if os.environ.get("PHONE_EXIT_ALLOW_CONNECT") != "1":
        pytest.skip("set PHONE_EXIT_ALLOW_CONNECT=1 on a disposable device")
    harness = _require("PHONE_EXIT_PIN_HARNESS")
    phone = _require("PHONE_EXIT_PHONE_ADDR")
    other = _require("PHONE_EXIT_OTHER_NPUB")
    assert os.access(harness, os.X_OK), f"harness not executable: {harness}"
    assert re.fullmatch(r"npub1[a-z0-9]{20,}", other), "PHONE_EXIT_OTHER_NPUB is not an npub"
    if "FipsVpnService" in dev.dumpsys("activity services", demo.DEMO_PKG):
        pytest.skip("a VPN session is already up; this test starts and stops its own")

    try:
        # Positive first: it is the control, and a zero in the negative leg means
        # nothing unless this one forwards.
        rc, text, endpoint, _ = _run_leg(dev, "positive", pin="", harness=harness, phone=phone)
    finally:
        _restore(dev)

    node = re.search(r"NODE_NPUB=(npub\w+)", text)
    assert node, f"positive leg never reported an identity:\n{text}"
    assert rc == 0, f"positive leg failed (rc={rc}) — the control did not forward:\n{text}"
    assert endpoint.packets > 0, (
        "positive leg produced no reply at the endpoint\nharness:\n" + text)
    assert endpoint.first and node.group(1) in endpoint.first, (
        "the endpoint saw a different payload than the harness sent")

    try:
        rc2, text2, endpoint2, session_seen = _run_leg(
            dev, "negative", pin=other, harness=harness, phone=phone)
    finally:
        _restore(dev)

    assert session_seen, (
        "negative leg never showed a live mesh session, so its zero is vacuous\n" + text2)
    assert rc2 == 0, f"negative leg did not finish cleanly (rc={rc2}):\n{text2}"
    assert endpoint2.packets == 0, (
        f"non-pinned peer got {endpoint2.packets} forwarded packets\nharness:\n{text2}")


def _restore(dev: demo.Device) -> None:
    """Leave the device as found: exit off, VPN down. Never clears app data."""
    try:
        dev.open_settings()
        if dev.pref(demo.K_ENABLED) == "true":
            dev.tap("phone_exit_enabled")
        dev.tap("nav_overview")
        if "FipsVpnService" in dev.dumpsys("activity services", demo.DEMO_PKG):
            dev.tap("connect_toggle")
            time.sleep(5)
    except Exception:  # noqa: BLE001 — cleanup must not mask the assertion
        pass
    finally:
        # A gate left behind would block the next run for ten minutes.
        for mode in ("positive", "negative"):
            gate = f"/tmp/phone-exit-pin-{mode}.gate"
            if os.path.exists(gate):
                os.unlink(gate)
