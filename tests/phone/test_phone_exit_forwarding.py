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
HARNESS_SETTLE = 75           # announce time before the app is told to dial (TCP)
ENDPOINT_GRACE = 30           # endpoint lingers after the harness exits


def _require(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        pytest.skip(f"set {name} to run the unattended pin control")
    return value


class Endpoint:
    """An echo that records whether the exit really forwards.

    ``tcp=True`` accepts a connection and echoes the stream, which is the path a
    browser takes; the default UDP echo keeps the original control cheap.
    """

    def __init__(self, tcp: bool = False) -> None:
        self.tcp = tcp
        kind = socket.SOCK_STREAM if tcp else socket.SOCK_DGRAM
        self.sock = socket.socket(socket.AF_INET, kind)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        # A bind failure here would silently invalidate a negative leg, so it
        # is fatal: no leg may run against a listener that is not listening.
        self.sock.bind(("127.0.0.1", ENDPOINT_PORT))
        if tcp:
            self.sock.listen(8)
        self.sock.settimeout(0.5)
        self.packets = 0
        self.bytes_seen = 0
        self.connections = 0
        self.first: str | None = None
        # Armed explicitly rather than at construction: pinning and connecting the
        # app can take over two minutes, and a window that starts counting before
        # that can expire before the first forwarded packet arrives.
        self.deadline = time.monotonic()
        self._armed = False

    def arm(self) -> None:
        self.deadline = time.monotonic() + FORWARDING_DEADLINE + ENDPOINT_GRACE
        self._armed = True

    def serve(self) -> None:
        # Wait for arm() with a bounded patience, so a test that fails before
        # arming cannot leave this thread spinning forever.
        patience = time.monotonic() + FORWARDING_DEADLINE
        while not self._armed and time.monotonic() < patience:
            time.sleep(0.1)
        if not self._armed:
            return
        if self.tcp:
            self._serve_tcp()
        else:
            self._serve_udp()

    def _serve_udp(self) -> None:
        while time.monotonic() < self.deadline:
            try:
                data, addr = self.sock.recvfrom(2048)
            except socket.timeout:
                continue
            except OSError:
                break
            self.packets += 1
            self.bytes_seen += len(data)
            if self.first is None:
                self.first = data.decode(errors="replace")
            try:
                self.sock.sendto(data, addr)
            except OSError:
                pass

    def _serve_tcp(self) -> None:
        while time.monotonic() < self.deadline:
            try:
                conn, _ = self.sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            self.connections += 1
            conn.settimeout(5.0)
            try:
                while time.monotonic() < self.deadline:
                    data = conn.recv(4096)
                    if not data:
                        break
                    self.packets += 1
                    self.bytes_seen += len(data)
                    if self.first is None:
                        self.first = data.decode(errors="replace")
                    conn.sendall(data)
            except (socket.timeout, OSError):
                pass
            finally:
                try:
                    conn.close()
                except OSError:
                    pass

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass


class Leg:
    def __init__(self, mode: str, harness: str, phone: str, tcp: bool = False) -> None:
        self.tcp = tcp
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
        # The gate goes in as an argument because `sudo -n unshare` in the isolated
        # runner strips the environment; an env-only gate silently disappears and
        # the measurement window opens before the app is even pinned.
        # Only the UDP leg is gated. The TCP leg's window is 240 s, which comfortably
        # covers the ~40 s of pinning, and gating it kept the node idle long enough
        # that the mesh session was gone by the time measurement began.
        extra = [self.gate] if self.mode in ("positive", "negative") and not self.tcp else []
        # The bench host carries a deny-all FIPS ACL in /etc/fips. A harness run
        # directly inherits it and cannot establish a mesh session, which looks
        # exactly like a forwarding failure. The isolated runner bind-mounts a
        # private copy in a mount namespace so the test sees stock config.
        runner = os.environ.get("PHONE_EXIT_ISOLATED_RUNNER", "").strip()
        # The TCP leg must send the probe somewhere an exit is meant to reach. 10.0.2.2
        # is the emulator host alias and, inside the phone, resolves to its own side of
        # the NAT: the exit delivers locally and nothing comes back. A public address
        # makes the exit originate, which is the behaviour under test.
        base = [self.harness, self.phone, self.mode, *extra]
        if self.tcp:
            public = os.environ.get("PHONE_EXIT_PUBLIC_DST", "1.1.1.1").strip()
            base += ["80", public]
            if os.environ.get("PHONE_EXIT_MESH_TCP") == "1":
                # Run the mesh itself over fips TCP, reached through `adb reverse`.
                # The emulator's user-mode NAT is not in that path.
                base += ["tcp"]
            nsec = ""
            if self.mode == "positive":
                nsec = os.environ.get("PHONE_EXIT_HARNESS_NSEC", "").strip()
            if nsec:
                # A stable identity keeps the phone's peer table from filling with
                # promoted entries for harness nodes that no longer exist.
                base.append(nsec)
        cmd = [runner, *base] if runner else base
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


def _await_node_ready(dev: demo.Device, timeout_s: float = 120) -> dict:
    """Wait until the phone's node reports it can carry a session.

    A device that has been through several start/stop cycles answers the control
    socket and shows a live VPN while its node will not complete a session, and every
    leg run against it then fails as `OpeningFailed`. Asserting readiness here is what
    separates a real refusal from an unready device.
    """
    deadline = time.monotonic() + timeout_s
    last: dict = {}
    while time.monotonic() < deadline:
        try:
            st = _status(dev)
        except Exception:  # noqa: BLE001 — unreadable is not ready
            st = {}
        if st:
            last = st
            # link_count > 0 means the node has at least one mesh link up, which is
            # the precondition for completing a session with the harness.
            if st.get("link_count", 0) >= 1 and st.get("state") in (None, "running"):
                return st
        time.sleep(3)
    raise AssertionError(f"phone node never became ready: {last}")


def _dial(dev: demo.Device, npub: str) -> None:
    got = _control(dev, {"command": "connect",
                         "params": {"npub": npub, "address": f"10.0.2.2:{SOCKET_PORT}",
                                    "transport": "udp"}})
    assert '"status":"ok"' in got, f"phone refused to dial the harness: {got[:200]}"


# Dialogs that steal focus from the taps below. Each one silently swallowed a pin
# write in earlier runs and made the control leg fail as if forwarding were broken.
_DISMISS_BUTTONS = ("Allow", "Not now", "OK", "Wait", "Got it")


def _dismiss_dialogs(dev: demo.Device) -> None:
    """Click through any modal that is covering the app, by label."""
    for _ in range(3):
        xml = dev.shell("uiautomator dump /sdcard/_dismiss.xml >/dev/null 2>&1; "
                        "cat /sdcard/_dismiss.xml")
        hit = None
        for label in _DISMISS_BUTTONS:
            m = re.search(rf'text="{label}"[^>]*bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', xml)
            if m:
                x1, y1, x2, y2 = map(int, m.groups())
                hit = ((x1 + x2) // 2, (y1 + y2) // 2)
                break
        if hit is None:
            return
        dev.shell(f"input tap {hit[0]} {hit[1]}")
        time.sleep(1)


def _pin_enable_connect(dev: demo.Device, npub: str) -> None:
    """Pin npub, enable the exit, and bring the VPN up. Order matters: saving a
    pin disconnects the mesh, so the dial must come after this returns."""
    dev.shell("input keyevent KEYCODE_WAKEUP")
    dev.shell("wm dismiss-keyguard")
    dev.shell(f"am start -n {demo.DEMO_PKG}/org.fips.android.MainActivity")
    time.sleep(2)
    _dismiss_dialogs(dev)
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


def _run_leg(dev: demo.Device, mode: str, pin: str, harness: str, phone: str,
             tcp: bool = False) -> tuple[int, str, Endpoint, bool, list[str]]:
    endpoint = Endpoint(tcp=tcp)
    import threading
    server = threading.Thread(target=endpoint.serve, daemon=True)
    server.start()
    try:
        leg = Leg(mode, harness, phone, tcp=tcp)
        node = leg.start()
        if tcp:
            # The node must finish announcing itself before the app is told to dial
            # it. Every gated TCP run that dialled within a second of READY recorded
            # peers 2 / sess 0 for the whole window, while manual runs that left the
            # node up for ~2 minutes reached peers 3 / sess 1.
            time.sleep(HARNESS_SETTLE)
        # In the positive leg the pin IS the node that just started, which is only
        # known now; in the negative leg the caller supplies a different npub.
        pinned = node if mode == "positive" else pin
        try:
            _pin_enable_connect(dev, pinned)
            _await_node_ready(dev)
            _dial(dev, node)
            # Wait for the mesh session to be genuinely live before the window
            # opens. Opening it right after the dial measures a socket that has
            # not come up yet, which is how an earlier run recorded a false zero
            # in the control leg.
            session_deadline = time.monotonic() + SESSION_DEADLINE
            session_seen = False
            samples: list[str] = []
            while time.monotonic() < session_deadline:
                try:
                    st = _status(dev)
                except Exception as exc:  # noqa: BLE001 — transient reads are not verdicts
                    # The control socket only exists while the VPN service runs, so an
                    # unreadable status usually means the tunnel is down rather than the
                    # mesh being idle. Record it instead of silently treating it as empty.
                    st = {}
                    samples.append(f"pre unreadable ({type(exc).__name__})")
                if st:
                    samples.append(f"pre peers {st.get('peer_count')} sess {st.get('session_count')}")
                    if st.get("session_count", 0) >= 1 and st.get("peer_count", 0) >= 1:
                        session_seen = True
                        break
                time.sleep(2)
            # The measurement window and the endpoint's lifetime start together,
            # only once the path is actually up.
            endpoint.arm()
            leg.open_gate()
            # A zero in the negative leg only means something if a session was
            # actually live, so keep observing while the harness is still sending.
            while leg.proc and leg.proc.poll() is None:
                try:
                    st = _status(dev)
                except Exception as exc:  # noqa: BLE001 — transient reads are not verdicts
                    st = {}
                    samples.append(f"unreadable ({type(exc).__name__})")
                if st:
                    samples.append(f"peers {st.get('peer_count')} sess {st.get('session_count')}")
                    if st.get("session_count", 0) >= 1 and st.get("peer_count", 0) >= 1:
                        session_seen = True
                time.sleep(5)
            if samples:
                print("SESSION_SAMPLES " + " | ".join(samples[-12:]))
            rc, text = leg.wait()
        finally:
            if leg.proc and leg.proc.poll() is None:
                leg.proc.terminate()
        server.join(timeout=FORWARDING_DEADLINE + ENDPOINT_GRACE + 10)
        return rc, text, endpoint, session_seen, samples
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
        rc, text, endpoint, _, _ = _run_leg(dev, "positive", pin="", harness=harness, phone=phone)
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
        rc2, text2, endpoint2, session_seen, samples2 = _run_leg(
            dev, "negative", pin=other, harness=harness, phone=phone)
    finally:
        _restore(dev)

    assert session_seen, (
        "negative leg never showed a live mesh session, so its zero is vacuous\n"
        f"samples: {' | '.join(samples2) if samples2 else 'none recorded'}\n" + text2)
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


# Two legs, each with a 75 s announce wait plus a 240 s measurement window, plus
# setup and cleanup. The UDP test's 900 s budget is not enough for this one.
@pytest.mark.timeout(1800)
def test_tcp_pin_control_forwards_only_to_the_pinned_peer(dev: demo.Device):
    """Same control over a real IPv4 TCP handshake, the path a browser uses.

    Separate from the UDP test rather than parameterised over it because the two
    harnesses are separate binaries with different port usage, and a failure should
    name which transport broke.
    """
    if os.environ.get("PHONE_EXIT_ALLOW_CONNECT") != "1":
        pytest.skip("set PHONE_EXIT_ALLOW_CONNECT=1 on a disposable device")
    harness = _require("PHONE_EXIT_PIN_HARNESS_TCP")
    phone = _require("PHONE_EXIT_PHONE_ADDR")
    other = _require("PHONE_EXIT_OTHER_NPUB")
    assert os.access(harness, os.X_OK), f"harness not executable: {harness}"
    assert re.fullmatch(r"npub1[a-z0-9]{20,}", other), "PHONE_EXIT_OTHER_NPUB is not an npub"
    if "FipsVpnService" in dev.dumpsys("activity services", demo.DEMO_PKG):
        pytest.skip("a VPN session is already up; this test starts and stops its own")

    try:
        rc, text, endpoint, _, _ = _run_leg(dev, "positive", pin="", harness=harness,
                                        phone=phone, tcp=True)
    finally:
        _restore(dev)

    node = re.search(r"NODE_NPUB=(npub\w+)", text)
    assert node, f"TCP control leg never reported an identity:\n{text}"
    assert rc == 0, f"TCP control leg failed (rc={rc}) — it did not forward:\n{text}"

    # With a public destination the local endpoint is not the peer, so the witness is
    # the harness's own byte count: bytes that travelled out through the exit and came
    # back. A local endpoint only applies when the probe is aimed at it.
    public = os.environ.get("PHONE_EXIT_PUBLIC_DST", "1.1.1.1").strip()
    if public:
        m = re.search(r"BYTES=(\d+)", text)
        assert m, f"TCP control leg never reported a byte count:\n{text}"
        received = int(m.group(1))
        assert received > 0, (
            "the session came up but no bytes returned through the exit\nharness:\n" + text)
        print(f"TCP_PIN_BYTES={received} destination={public}")
    else:
        assert endpoint.connections >= 1, (
            "the pinned peer never completed a TCP connection\nharness:\n" + text)
        assert endpoint.bytes_seen > 0, "the endpoint accepted a connection but read nothing"

    try:
        rc2, text2, endpoint2, session_seen, _ = _run_leg(
            dev, "negative", pin=other, harness=harness, phone=phone, tcp=True)
    finally:
        _restore(dev)

    assert session_seen, (
        "TCP negative leg never showed a live mesh session, so its zero is vacuous\n"
        + text2)
    if public:
        # The local endpoint is not the destination in a public-destination run, so the
        # zero to assert on is the harness's own byte count: a live session existed and
        # still nothing came back through the exit.
        m2 = re.search(r"BYTES=(\d+)", text2)
        assert m2, f"TCP negative leg never reported a byte count:\n{text2}"
        assert int(m2.group(1)) == 0, (
            f"non-pinned peer received {m2.group(1)} bytes through the exit\nharness:\n{text2}")
        assert rc2 != 0, (
            "the negative harness exited cleanly, so it is not reporting a refusal:\n" + text2)
    else:
        assert rc2 == 0, f"TCP negative leg did not finish cleanly (rc={rc2}):\n{text2}"
        assert endpoint2.connections == 0, (
            f"non-pinned peer opened {endpoint2.connections} TCP connections\nharness:\n{text2}")
