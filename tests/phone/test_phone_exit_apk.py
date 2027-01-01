"""Installed demo acceptance, destructive only to the demo package's data."""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess

import pytest

from lib.clients.adb import ADBDevice
from lib.phone_exit_apk import BUYER, PACKAGE, SHA256, PhoneExitUI

pytestmark = [pytest.mark.phone_exit_apk, pytest.mark.timeout(180)]


@pytest.fixture(scope="session")
def router():
    """Explicit router-free boundary: inherited deploy_session sees None."""
    return None


@pytest.fixture(scope="module")
def demo_device():
    # Reuse ADBDevice, not the router-dependent multi-client adb fixture.
    if not shutil.which("adb"):
        pytest.skip("phone-exit: adb not on PATH; add Android SDK platform-tools")
    result = subprocess.run(["adb", "devices"], capture_output=True, text=True, timeout=15)
    assert result.returncode == 0, f"adb devices failed: {result.stderr}"
    devices = [line.split()[0] for line in result.stdout.splitlines()[1:]
               if len(line.split()) >= 2 and line.split()[1] == "device"]
    serial = os.environ.get("PHONE_EXIT_SERIAL", "emulator-5554")
    if serial not in devices:
        pytest.skip(f"phone-exit: selected device {serial} not attached/authorized; available={devices}")
    return ADBDevice(serial=serial)


@pytest.fixture(scope="module")
def apk(demo_device):
    path = Path(os.environ.get("PHONE_EXIT_APK", str(Path.home() / ".cache/fips-phone-exit-demo-v0.17.0-demo.1.apk")))
    assert path.is_file(), f"Pinned demo APK missing: {path}"
    actual = hashlib.sha256(path.read_bytes()).hexdigest()
    print(f"PHONE_EXIT_ARTIFACT path={path} sha256={actual}")
    assert actual == SHA256, f"Artifact identity mismatch: expected {SHA256}, observed {actual}; refusing installation"
    return path


@pytest.fixture(scope="module")
def installed(demo_device, apk, results_dir):
    ui = PhoneExitUI(demo_device, Path(results_dir) / "phone-exit")
    result = ui.command("install", "-r", str(apk), timeout=90)
    assert "Success" in result.stdout, f"Install did not report Success: {result.stdout}"
    return ui


@pytest.fixture
def fresh(installed):
    assert installed.command("shell", "pm", "clear", PACKAGE).stdout.strip() == "Success", "pm clear failed; default-off cannot be claimed"
    installed.launch()
    installed.settings()
    yield installed
    installed.command("shell", "am", "force-stop", PACKAGE)


def test_apk_identity(apk):
    assert apk.is_file(), "Artifact identity gate did not return an APK"


def test_install_launch_no_fatal(installed):
    installed.command("logcat", "-c")
    installed.launch()
    installed.evidence("launch")
    log = installed.command("logcat", "-d", "-s", "AndroidRuntime:E").stdout
    (installed.directory / "launch-logcat.txt").write_text(log)
    assert "FATAL EXCEPTION" not in log and "Fatal signal" not in log, f"AndroidRuntime fatal since launch: {log}"


def test_settings_default_off(fresh):
    root = fresh.evidence("fresh-settings")
    assert root.find(".//node[@text='Experimental phone exit']") is not None, "Experimental phone exit card missing"
    assert fresh.find("phone_exit_enabled").get("text") == "Enable experimental phone exit", "Unexpected switch label"
    fresh.state("default-off", False)


def test_invalid_buyer_fails_closed(fresh):
    fresh.enter("npub1invalid")
    fresh.tap("phone_exit_enabled")
    fresh.state("invalid-buyer", False)
    root = fresh.nodes()
    error = root.find(".//node[@text='Enter a valid buyer npub (native-derived fd00::/8 address)']")
    assert error is not None, "Invalid buyer did not show the inline validation error"


def test_save_enable_disable_persistence(fresh):
    fresh.enter(BUYER)
    fresh.tap("phone_exit_save_peer")
    fresh.state("saved-pin-off", False, persisted=True)
    fresh.tap("phone_exit_enabled")
    fresh.state("explicit-enable", True, persisted=True)
    fresh.tap("phone_exit_save_peer")
    fresh.state("resave-disables", False, persisted=True)
    fresh.tap("phone_exit_enabled")
    fresh.state("explicit-reenable", True, persisted=True)
    fresh.tap("phone_exit_enabled")
    fresh.state("explicit-disable", False, persisted=True)
    fresh.launch()
    fresh.settings()
    fresh.state("restart-still-off", False, persisted=True)


def test_upstream_updater_disabled(fresh):
    switch = fresh.find("auto_update", scrolls=24)
    fresh.evidence("updater-disabled")
    assert switch.get("enabled") == "false", f"Upstream updater is interactive: {switch.attrib}"
    assert switch.get("checked") == "false", f"Upstream updater is ON: {switch.attrib}"
    assert switch.get("text") == "Upstream updates disabled in demo", f"Demo updater text missing: {switch.attrib}"
