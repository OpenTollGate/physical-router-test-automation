"""Installed phone-exit demo acceptance checks (partial coverage).

Read-only checks verify package/provider isolation and Settings controls.
Five state-changing checks require PHONE_EXIT_ALLOW_RESET=1 and a disposable
emulator: pm clear destroys app identity. They are NOT VERIFIED by the default
run. No traffic, socket-protection or updater-behaviour coverage is claimed.

Run without automatic retries:
  PHONE_SERIAL=emulator-5554 PATH=$HOME/android-sdk/platform-tools:$PATH \
    .venv/bin/python -m pytest tests/phone/test_phone_exit_demo.py \
    -k 'installed or present_without_reset' -p no:rerunfailures
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
import shutil
import subprocess
import time

import pytest

log = logging.getLogger("tollgate.test_phone_exit_demo")

pytestmark = [pytest.mark.phone, pytest.mark.android_only]

DEMO_PKG = os.environ.get("PHONE_EXIT_DEMO_PACKAGE", "org.fips.android.phoneexitdemo")
MAIN_PKG = "org.fips.android"
PREFS = "shared_prefs/fips.xml"

# Pref keys, from PhoneExitConfig.kt. Duplicated here on purpose: if the app
# renames a key, this test must fail rather than silently follow.
K_ENABLED = "phone_exit_enabled"
K_PEER = "phone_exit_peer_npub"

# A well-formed npub with a derivable fd00::/8 address. The demo resolves the
# npub locally (npub -> address, no network), so any valid npub exercises the
# same path a real buyer's would.
VALID_NPUB = "npub1ye3t9plxxm7z44gta970eyanlm2pa9y8fh5k2neukz4x5twn37eqc2lm4a"
MALFORMED = "npub1notakey"


# --------------------------------------------------------------------------
# adb plumbing (raw adb: this lane must not depend on uiautomator2 being
# installed, since the demo's own verification should not need the UI stack)
# --------------------------------------------------------------------------

def _adb_bin() -> str:
    for candidate in (
        os.environ.get("ADB"),
        shutil.which("adb"),
        os.path.expanduser("~/android-sdk/platform-tools/adb"),
        "/usr/lib/android-sdk/platform-tools/adb",
    ):
        if candidate and shutil.which(candidate) or (candidate and os.path.exists(candidate)):
            return candidate
    pytest.skip("adb not found (set ADB=)")


class Device:
    def __init__(self, serial: str):
        self.serial = serial
        self.adb = _adb_bin()

    def sh(self, *args: str, timeout: int = 30) -> subprocess.CompletedProcess:
        cmd = [self.adb, "-s", self.serial, *args]
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)

    def shell(self, cmd: str, timeout: int = 30) -> str:
        r = self.sh("shell", cmd, timeout=timeout)
        return (r.stdout or "").strip()

    def dumpsys(self, what: str, target: str = "") -> str:
        """dumpsys runs inside the device shell, not as an adb subcommand."""
        cmd = f"dumpsys {what} {target}".strip()
        return self.shell(cmd, timeout=60)

    def run_as(self, cmd: str, timeout: int = 30) -> str:
        r = self.sh("shell", f"run-as {DEMO_PKG} {cmd}", timeout=timeout)
        return (r.stdout or "").strip()

    # ---- UI -------------------------------------------------------------
    def dump(self) -> str:
        self.shell("uiautomator dump /sdcard/ui.xml >/dev/null 2>&1")
        return self.shell("cat /sdcard/ui.xml")

    def node(self, xml: str, res_id: str) -> dict | None:
        """Return {text, checked, bounds} for the first node with this id."""
        for m in re.finditer(r"<node[^>]*>", xml):
            tag = m.group(0)
            rid = re.search(r'resource-id="([^"]*)"', tag)
            if not rid or not rid.group(1).endswith(f":id/{res_id}"):
                continue
            bounds = re.search(r'bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', tag)
            if not bounds:
                continue
            x1, y1, x2, y2 = (int(g) for g in bounds.groups())
            return {
                "text": (re.search(r'text="([^"]*)"', tag) or [None, ""])[1],
                "checked": (re.search(r'checked="([^"]*)"', tag) or [None, ""])[1] == "true",
                "xy": ((x1 + x2) // 2, (y1 + y2) // 2),
            }
        return None

    def tap(self, res_id: str) -> None:
        n = self.node(self.dump(), res_id)
        assert n, f"{res_id} not on screen — is the Settings tab open?"
        x, y = n["xy"]
        self.shell(f"input tap {x} {y}")
        time.sleep(0.6)

    def set_text(self, res_id: str, value: str) -> None:
        n = self.node(self.dump(), res_id)
        assert n, f"{res_id} not on screen"
        x, y = n["xy"]
        self.shell(f"input tap {x} {y}")
        time.sleep(0.4)
        # One adb call for the whole clear: 80 round trips over a loaded host
        # can each exceed the 30 s subprocess timeout.
        self.shell("input keyevent KEYCODE_MOVE_END", timeout=60)
        self.shell("input keyevent " + " ".join(["KEYCODE_DEL"] * 80), timeout=120)
        if value:
            self.shell(f"input text '{value}'", timeout=60)
        time.sleep(0.4)

    def open_settings(self) -> None:
        self.shell("input keyevent KEYCODE_WAKEUP")
        self.shell("wm dismiss-keyguard")
        self.shell(f"am start -n {DEMO_PKG}/org.fips.android.MainActivity")
        time.sleep(2.5)
        # The bottom navigation label is a TextView; a small screen may show
        # only the small label, so match either id or the visible text.
        for _ in range(3):
            xml = self.dump()
            if "phone_exit_enabled" in xml:
                return
            target = None
            for m in re.finditer(r"<node[^>]*>", xml):
                tag = m.group(0)
                rid_m = re.search(r'resource-id="([^"]*)"', tag)
                txt_m = re.search(r'text="([^"]*)"', tag)
                rid = rid_m.group(1) if rid_m else ""
                txt = txt_m.group(1) if txt_m else ""
                hit = ("navigation_bar_item" in rid and "Settings" in rid) or (
                    txt.strip() == "Settings"
                )
                if hit:
                    b = re.search(r'bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', tag)
                    if b:
                        x1, y1, x2, y2 = (int(g) for g in b.groups())
                        target = ((x1 + x2) // 2, (y1 + y2) // 2)
                        break
            if target is None:
                # scroll down looking for the card in case Settings is already open
                self.shell("input swipe 160 500 160 150 200")
                time.sleep(0.8)
                continue
            self.shell(f"input tap {target[0]} {target[1]}")
            time.sleep(1.5)
            xml = self.dump()
            if "phone_exit_enabled" in xml:
                return
            # Settings opened but the card is below the fold.
            for _ in range(6):
                self.shell("input swipe 160 500 160 150 200")
                time.sleep(0.5)
                xml = self.dump()
                if "phone_exit_enabled" in xml:
                    return
        raise AssertionError(
            "phone-exit card not reachable in Settings; screen: "
            + re.sub(r"<[^>]+>", "", self.dump())[:300]
        )

    # ---- prefs ----------------------------------------------------------
    def prefs_xml(self) -> str:
        return self.run_as(f"cat {PREFS} 2>/dev/null")

    def pref(self, key: str) -> str | None:
        x = self.prefs_xml()
        m = re.search(rf'<(?:string|boolean|int)[^>]*name="{key}"[^>]*value="([^"]*)"', x)
        if m:
            return m.group(1)
        text = re.search(rf'<string\s+name="{key}">([^<]*)</string>', x)
        return text.group(1) if text else None

    def clear_prefs(self) -> None:
        """Return the demo to a first-run state without reinstalling."""
        if os.environ.get("PHONE_EXIT_ALLOW_RESET") != "1":
            pytest.skip("identity-destructive reset requires PHONE_EXIT_ALLOW_RESET=1 on a disposable device")
        result = self.sh("shell", "pm", "clear", DEMO_PKG)
        assert result.returncode == 0 and result.stdout.strip() == "Success", "app reset failed"
        time.sleep(1.0)


@pytest.fixture(scope="module")
def dev() -> Device:
    serial = os.environ.get("PHONE_SERIAL", "")
    if not serial:
        adb = _adb_bin()
        out = subprocess.run([adb, "devices"], capture_output=True, text=True).stdout
        ready = [l.split()[0] for l in out.splitlines() if l.strip().endswith("device")]
        ready = [s for s in ready if s not in ("List",)]
        if len(ready) != 1:
            pytest.skip(f"need exactly one adb device (found {ready}); set PHONE_SERIAL")
        serial = ready[0]
    d = Device(serial)
    probe = d.sh("get-state")
    if (probe.stdout or "").strip() != "device":
        pytest.skip(f"{serial} not in state=device")
    return d


@pytest.fixture()
def clean(dev: Device):
    dev.clear_prefs()
    dev.open_settings()
    yield dev
    # leave the demo off whatever the test did
    try:
        xml = dev.dump()
        n = dev.node(xml, "phone_exit_enabled")
        if n and n["checked"]:
            dev.tap("phone_exit_enabled")
    except Exception:  # noqa: BLE001 - cleanup must not mask the test result
        pass


# --------------------------------------------------------------------------
# Tier A — install, isolation, and the config contract
# --------------------------------------------------------------------------

def test_demo_build_is_installed_and_isolated_from_the_main_app(dev: Device):
    """Not claimed: 'install on emulator/device'.

    Also pins the isolation the PR describes: its own applicationId, its own
    label, and a FileProvider authority derived from that applicationId rather
    than a hardcoded one.
    """
    dump = dev.dumpsys("package", DEMO_PKG)
    version = re.search(r"versionName=(\S+)", dump)
    assert version, f"{DEMO_PKG} is not installed or has no version"
    log.info("demo version %s", version.group(1))
    assert DEMO_PKG != MAIN_PKG
    assert f"{DEMO_PKG}.fileprovider" in dump, "demo FileProvider authority missing"
    assert f"[{MAIN_PKG}.fileprovider]" not in dump, "upstream provider authority collision"


def test_demo_controls_are_present_without_reset(dev: Device):
    """Observe the installed UI without clearing identity or changing policy."""
    dev.open_settings()
    xml = dev.dump()
    for control in ("phone_exit_peer", "phone_exit_save_peer", "phone_exit_enabled"):
        assert dev.node(xml, control) is not None, f"missing demo control: {control}"
    assert "Experimental phone exit" in xml


def test_vpn_service_start_stop_without_reset(dev: Device):
    """Opt-in lifecycle only; requires prior VPN consent on demo emulator."""
    if os.environ.get("PHONE_EXIT_ALLOW_CONNECT") != "1":
        pytest.skip("set PHONE_EXIT_ALLOW_CONNECT=1 on the demo emulator")
    service = "org.fips.android.FipsVpnService"
    if service in dev.dumpsys("activity services", DEMO_PKG):
        pytest.skip("do not disturb an existing VPN session")
    dev.shell("input keyevent KEYCODE_WAKEUP")
    dev.shell("wm dismiss-keyguard")
    dev.shell(f"am start -n {DEMO_PKG}/org.fips.android.MainActivity")
    time.sleep(2)
    if not dev.node(dev.dump(), "connect_toggle"):
        dev.tap("nav_overview")
    try:
        dev.tap("connect_toggle")
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            state = dev.dumpsys("activity services", DEMO_PKG)
            if service in state and "isForeground=true" in state:
                break
            time.sleep(0.5)
        else:
            pytest.fail("VPN foreground service did not start; check consent")
    finally:
        if service in dev.dumpsys("activity services", DEMO_PKG):
            dev.tap("connect_toggle")
        deadline = time.monotonic() + 15
        while service in dev.dumpsys("activity services", DEMO_PKG):
            assert time.monotonic() < deadline, "VPN service failed graceful shutdown"
            time.sleep(0.5)


def test_installed_apk_matches_expected_sha256(dev: Device, tmp_path):
    """Pull installed bytes; a version label alone is not build provenance."""
    expected = os.environ.get("PHONE_EXIT_EXPECTED_APK_SHA256", "").lower()
    if not expected:
        pytest.skip("set PHONE_EXIT_EXPECTED_APK_SHA256 to verify installed provenance")
    assert re.fullmatch(r"[0-9a-f]{64}", expected), "invalid expected SHA-256"
    result = dev.sh("shell", "pm", "path", DEMO_PKG)
    assert result.returncode == 0, result.stderr
    paths = [line.removeprefix("package:").strip() for line in result.stdout.splitlines()
             if line.startswith("package:")]
    assert len(paths) == 1, "expected one monolithic APK, not absent/split installation"
    local = tmp_path / "installed.apk"
    pulled = dev.sh("pull", paths[0], str(local), timeout=60)
    assert pulled.returncode == 0, pulled.stderr
    assert hashlib.sha256(local.read_bytes()).hexdigest() == expected


def test_demo_switch_matches_persisted_policy_without_reset(dev: Device):
    """The visible switch must reflect persisted policy, not just UI animation.

    This is read-only; it does not claim default-off or forwarding enforcement.
    """
    dev.open_settings()
    node = dev.node(dev.dump(), "phone_exit_enabled")
    assert node is not None
    stored = dev.pref(K_ENABLED)
    assert stored in (None, "false", "true"), "invalid persisted enabled value"
    assert node["checked"] == (stored == "true"), "switch disagrees with saved policy"


def test_demo_is_off_by_default_after_a_clean_install(dev: Device):
    """Not claimed: 'the switch is OFF by default' as an observed property."""
    dev.clear_prefs()
    dev.open_settings()

    n = dev.node(dev.dump(), "phone_exit_enabled")
    assert n is not None, "phone-exit toggle missing from Settings"
    assert n["checked"] is False, "demo exit was enabled on a fresh install"

    # And nothing pinned.
    assert dev.pref(K_PEER) in (None, ""), f"a peer was pinned by default: {dev.pref(K_PEER)}"
    assert dev.pref(K_ENABLED) in (None, "false"), f"enabled pref defaulted to {dev.pref(K_ENABLED)}"


def test_valid_pin_is_saved_and_leaves_the_demo_off(clean: Device):
    """The PR claims 'saving a new pin always leaves demo OFF'. This observes it."""
    clean.set_text("phone_exit_peer", VALID_NPUB)
    clean.tap("phone_exit_save_peer")
    time.sleep(1.0)

    assert clean.pref(K_PEER) == VALID_NPUB, (
        f"pin not persisted: {clean.pref(K_PEER)!r}"
    )
    assert clean.pref(K_ENABLED) in (None, "false"), (
        f"saving a pin left the demo enabled: {clean.pref(K_ENABLED)!r}"
    )
    n = clean.node(clean.dump(), "phone_exit_enabled")
    assert n is not None and n["checked"] is False


def test_malformed_pin_is_refused_and_nothing_is_persisted(clean: Device):
    """Fail-closed on bad input: the pin must not be stored, and the demo must
    not become enabled."""
    clean.set_text("phone_exit_peer", MALFORMED)
    clean.tap("phone_exit_save_peer")
    time.sleep(1.0)

    assert clean.pref(K_PEER) in (None, ""), (
        f"a malformed pin was persisted: {clean.pref(K_PEER)!r}"
    )
    assert clean.pref(K_ENABLED) in (None, "false")
    n = clean.node(clean.dump(), "phone_exit_enabled")
    assert n is not None and n["checked"] is False


def test_enabling_without_a_pin_is_refused_and_the_switch_reverts(clean: Device):
    """The switch must not stay on when there is nothing valid to pin."""
    n = clean.node(clean.dump(), "phone_exit_enabled")
    assert n is not None
    clean.tap("phone_exit_enabled")
    time.sleep(1.0)

    n2 = clean.node(clean.dump(), "phone_exit_enabled")
    assert n2 is not None and n2["checked"] is False, (
        "the demo enabled itself with no pinned buyer"
    )
    assert clean.pref(K_ENABLED) in (None, "false")


def test_enable_then_disable_clears_the_enabled_flag(clean: Device):
    """Disabling must actually persist false, not merely move the switch."""
    clean.set_text("phone_exit_peer", VALID_NPUB)
    clean.tap("phone_exit_save_peer")
    time.sleep(0.8)
    clean.tap("phone_exit_enabled")
    time.sleep(1.0)
    assert clean.pref(K_ENABLED) == "true", (
        f"enabling with a valid pin did not persist: {clean.pref(K_ENABLED)!r}"
    )

    clean.tap("phone_exit_enabled")
    time.sleep(1.0)
    assert clean.pref(K_ENABLED) == "false", (
        f"disabling did not persist false: {clean.pref(K_ENABLED)!r}"
    )


# Integration coverage is not implemented here yet. See the accompanying
# coverage document; absence of a test is not a passing or skipped E2E result.
