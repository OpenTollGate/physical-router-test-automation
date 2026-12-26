"""Every flasher refuses BEFORE its first write — each one run for real against stand-ins.

The README says the minimum is enforced, so it has to be true of every script that
writes firmware to a device, not only of the paths under pytest's session gate.
These tests run the actual flashers (bash, Node, Playwright, Python) with
``ssh``/``sshpass``/``scp``/``curl`` replaced by stand-ins that record every call
and do nothing, against an address nothing answers (RFC 5737 TEST-NET-1), and hold
each flasher to three things:

* an image or version below 25.12.7 — or one that names no stable release — is
  refused with the one sentence, and **no tool was called**: nothing was fetched,
  staged, uploaded or flashed;
* ``PRTA_ALLOW_UNSUPPORTED_OPENWRT=1`` (exactly ``1``) turns the refusal into the
  same sentence said as a warning, and the flasher proceeds;
* a version at or above the minimum passes the gate, and the flasher proceeds to
  its own next step.

The stand-ins refuse everything, so "proceeds" always means "reached its next
own refusal" (a missing image, a failed fetch, a missing ``--confirm``, or — for
the watcher that loops — still polling with nothing seen).
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from lib import openwrt_minimum as om

pytestmark = [pytest.mark.story("P6")]

REPO_ROOT = Path(__file__).resolve().parents[2]
#: RFC 5737 TEST-NET-1: nothing answers here, so nothing can be written
TEST_IP = "192.0.2.1"
#: below the minimum, by the name every gate reads
OLD_IMAGE = "openwrt-25.12.0-mt6000-sysupgrade.bin"
OLDER_IMAGE = "openwrt-24.10.8-mediatek-filogic-glinet_gl-mt3000-squashfs-sysupgrade.bin"
GOOD_IMAGE = "openwrt-25.12.7-mediatek-filogic-glinet_gl-mt6000-squashfs-sysupgrade.bin"
OPAQUE_IMAGE = "bench-mt3000-25-sysupgrade.bin"
TAIL = f"Refusing. To proceed anyway, set {om.ALLOW_UNSUPPORTED_ENV}=1: it warns and continues."
OVERRIDE_ENV = {om.ALLOW_UNSUPPORTED_ENV: "1"}

#: a stand-in for a device-side tool: records the call, refuses to do anything
STUB = """#!/bin/sh
printf '%s %s\\n' "$(basename "$0")" "$*" >> "$STUB_LOG"
exit 97
"""
#: a stand-in that answers nothing and succeeds (the `ip` the flash watcher polls)
QUIET_STUB = "#!/bin/sh\nexit 0\n"


def _refusal(what: str) -> str:
    """The one sentence, as lib/openwrt_minimum.py says it for `what` (a version or an image name)."""
    if what[:1].isdigit() or not what:  # a version ("24.10.1", "25.12.0")
        return om.evaluate(what).verdict
    return om.image_standing(what).verdict  # an image, judged by its filename


def _device_writes(calls: list[str]) -> list[str]:
    return [c for c in calls if not c.startswith("curl ")]


@pytest.fixture
def stubs(tmp_path):
    """A PATH directory of stand-ins, the log they write, and an environment to run a flasher in."""
    bin_dir = tmp_path / "stub-bin"
    bin_dir.mkdir()
    for name in ("ssh", "sshpass", "scp", "curl", "wget", "sops"):
        (bin_dir / name).write_text(STUB)
        (bin_dir / name).chmod(0o755)
    (bin_dir / "ip").write_text(QUIET_STUB)
    (bin_dir / "ip").chmod(0o755)
    log = tmp_path / "stub.log"
    home = tmp_path / "home"
    home.mkdir()
    for name in (OLD_IMAGE, OLDER_IMAGE, GOOD_IMAGE, OPAQUE_IMAGE,
                 "openwrt-25.12.5-mediatek-filogic-glinet_gl-mt6000-squashfs-sysupgrade.bin",
                 "openwrt-20251226-x.bin"):
        (tmp_path / name).write_bytes(b"not a real image")
    return SimpleNamespace(
        tmp=tmp_path,
        log=log,
        env={
            **os.environ,
            "PATH": f"{bin_dir}:{os.environ.get('PATH', '')}",
            "STUB_LOG": str(log),
            om.ALLOW_UNSUPPORTED_ENV: "",
            "HOME": str(home),
        },
        calls=lambda: log.read_text().splitlines() if log.exists() else [],
    )


def _run(argv: list[str], env: dict[str, str], cwd: Path | None = None, timeout: int = 120):
    return subprocess.run(argv, capture_output=True, text=True, timeout=timeout, env=env, cwd=cwd)


# ---------------------------------------------------------------------------
# scripts/flash/wipe-to-vanilla-openwrt.sh — the curl-piped one-liner
# ---------------------------------------------------------------------------


def _wipe(stubs, *args, **extra_env):
    env = {**stubs.env, **extra_env}
    return _run(
        ["bash", str(REPO_ROOT / "scripts/flash/wipe-to-vanilla-openwrt.sh"),
         "--ip", TEST_IP, "--password", "x", *args],
        env,
    )


def test_wipe_refuses_a_version_below_the_minimum_before_any_fetch_or_write(stubs):
    done = _wipe(stubs, "--version", "24.10.1", "--commit")
    assert done.returncode == 1
    assert _refusal("24.10.1").replace(" is below", f" on the router at {TEST_IP} is below") in done.stderr
    assert stubs.calls() == []  # no curl, no ssh: nothing fetched, staged or flashed


def test_wipe_refuses_an_image_whose_name_is_below_the_minimum(stubs):
    image = stubs.tmp / "openwrt-25.12.5-mediatek-filogic-glinet_gl-mt3000-squashfs-sysupgrade.bin"
    done = _wipe(stubs, "--image", str(image))
    assert done.returncode == 1
    assert _refusal(image.name) in done.stderr
    assert stubs.calls() == []


def test_wipe_refuses_an_image_whose_name_carries_no_release_before_the_fetch(stubs):
    """A local name such as fw.bin could never be listed in the official sums either: refused by
    the gate, before the release sha256sums is fetched — not one curl."""
    image = stubs.tmp / "fw.bin"
    image.write_bytes(b"x")
    done = _wipe(stubs, "--image", str(image), "--commit")
    assert done.returncode == 1
    assert _refusal("fw.bin") in done.stderr
    assert stubs.calls() == []


def test_wipe_keeps_the_listing_check_for_a_named_release_the_sums_do_not_list(stubs):
    """A name that carries a release at the minimum passes the gate and goes on to the official
    sha256sums, where a local build is not listed: that refusal is the script's own, unchanged."""
    image = stubs.tmp / "openwrt-25.12.7-mybuild.bin"
    image.write_bytes(b"x")
    done = _wipe(stubs, "--image", str(image))
    assert done.returncode == 1 and "FAIL: cannot fetch" in done.stderr  # reached the official sums
    assert "Refusing. To proceed anyway" not in done.stderr
    assert [c.split()[0] for c in stubs.calls()] == ["curl"]


def test_wipe_override_on_a_no_release_name_warns_and_goes_on_to_the_listing_check(stubs):
    image = stubs.tmp / "fw.bin"
    image.write_bytes(b"x")
    done = _wipe(stubs, "--image", str(image), **OVERRIDE_ENV)
    assert done.stderr.startswith(f"WARNING: {om.ALLOW_UNSUPPORTED_ENV}=1 is set: proceeding anyway. image 'fw.bin'")
    assert "FAIL: cannot fetch" in done.stderr
    assert [c.split()[0] for c in stubs.calls()] == ["curl"]


def test_wipe_passes_at_the_minimum_and_goes_on_to_fetch_the_release_sums(stubs):
    done = _wipe(stubs, "--version", "25.12.7")
    assert done.returncode == 1 and "FAIL: cannot fetch" in done.stderr  # the curl stand-in refused
    assert "Refusing. To proceed anyway" not in done.stderr
    assert [c.split()[0] for c in stubs.calls()] == ["curl"]  # reached the fetch; no router touched


def test_wipe_override_warns_and_proceeds(stubs):
    done = _wipe(stubs, "--version", "24.10.1", **OVERRIDE_ENV)
    assert "FAIL: cannot fetch" in done.stderr  # the gate let it through to the fetch
    assert done.stderr.startswith(f"WARNING: {om.ALLOW_UNSUPPORTED_ENV}=1 is set: proceeding anyway. OpenWrt 24.10.1 on the router at")
    assert [c.split()[0] for c in stubs.calls()] == ["curl"]


# ---------------------------------------------------------------------------
# scripts/rig-flash.sh — in-place, from-scratch and switch-upgrade
# ---------------------------------------------------------------------------


def _rig(stubs, *args, **extra_env):
    env = {**stubs.env, "RIG_IMAGE_DIR": str(stubs.tmp / "rig-images"), **extra_env}
    return _run(["bash", str(REPO_ROOT / "scripts/rig-flash.sh"), *args], env)


@pytest.mark.parametrize("lane", [["in-place", "alpha"], ["in-place", "alpha", "24.10.8"],
                                  ["in-place", "beta", "24.10.2"]])
def test_rig_in_place_refuses_the_ap3915i_versions_before_touching_the_unit(stubs, lane):
    version = lane[2] if len(lane) == 3 else "24.10.8"
    done = _rig(stubs, *lane)
    assert done.returncode == 1
    assert f"OpenWrt {version} on unit {lane[1]} (in-place) is below the minimum supported release 25.12.7" in done.stderr
    assert done.stderr.rstrip().endswith(TAIL)
    assert stubs.calls() == []


def test_rig_from_scratch_refuses_before_the_tftp_boot_or_any_write(stubs):
    done = _rig(stubs, "from-scratch", "alpha", "24.10.8", "--confirm")
    assert done.returncode == 1
    assert "OpenWrt 24.10.8 on unit alpha (from-scratch) is below the minimum supported release 25.12.7" in done.stderr
    assert stubs.calls() == []


@pytest.mark.parametrize("version", ["25.12.5", "25.12.1"])
def test_rig_switch_upgrade_refuses_the_old_switch_pins(stubs, version):
    done = _rig(stubs, "switch-upgrade", version, "--confirm")
    assert done.returncode == 1
    assert f"OpenWrt {version} on the lab switch (switch-upgrade) is below the minimum supported release 25.12.7" in done.stderr
    assert stubs.calls() == []


def test_rig_lanes_pass_at_the_minimum_and_reach_their_own_next_gate(stubs):
    done = _rig(stubs, "in-place", "alpha", "25.12.7")
    assert done.returncode == 1 and "no pinned sha256 for 25.12.7" in done.stderr  # its own next gate
    assert "Refusing. To proceed anyway" not in done.stderr and stubs.calls() == []
    done = _rig(stubs, "switch-upgrade")
    assert done.returncode == 2 and "REFUSED: this reboots the lab switch" in done.stdout + done.stderr
    assert "Refusing. To proceed anyway" not in done.stdout + done.stderr and stubs.calls() == []


def test_rig_override_warns_and_proceeds_to_the_confirm_gate(stubs):
    done = _rig(stubs, "switch-upgrade", "25.12.5", **OVERRIDE_ENV)
    assert done.returncode == 2 and "REFUSED: this reboots the lab switch" in done.stdout + done.stderr
    assert done.stderr.startswith("WARNING: PRTA_ALLOW_UNSUPPORTED_OPENWRT=1 is set: proceeding anyway. OpenWrt 25.12.5 on the lab switch (switch-upgrade)")


def test_rig_download_is_not_gated_it_writes_no_device(stubs):
    """`download` fetches images into IMAGE_DIR: the rollback image and the TFTP bait
    for a recovery still have to be fetchable, and nothing is written to a unit."""
    done = _rig(stubs, "download", "24.10.8")
    assert "Refusing. To proceed anyway" not in done.stdout + done.stderr
    assert any(c.startswith("curl ") for c in stubs.calls())  # it got as far as fetching
    assert _device_writes(stubs.calls()) == []


# ---------------------------------------------------------------------------
# scripts/bench/bench-cycle.sh — the bench lanes
# ---------------------------------------------------------------------------


def _cycle(stubs, image: str | None, lane: str = "25/apk", *extra, **extra_env):
    env = {**stubs.env, **extra_env}
    args = ["--router", TEST_IP, "--lane", lane]
    if image is not None:
        args += ["--image", str(stubs.tmp / image), "--confirm", "WIPE"]
    return _run(
        ["bash", str(REPO_ROOT / "scripts/bench/bench-cycle.sh"), *args, *extra,
         "--lock", str(stubs.tmp / "bench.lock")],
        env,
    )


def test_bench_cycle_refuses_the_24_ipk_lane_image_before_the_lock_or_the_trap(stubs):
    done = _cycle(stubs, OLDER_IMAGE, "24/ipk")
    assert done.returncode == 2
    assert "[bench] REFUSED: nothing was flashed, nothing was written to 192.0.2.1" in done.stderr
    assert _refusal(OLDER_IMAGE) in done.stderr
    assert stubs.calls() == []  # no scp, no ssh — and no radios-off teardown either
    assert not (stubs.tmp / "bench.lock").exists()


def test_bench_cycle_refuses_an_image_whose_name_carries_no_release(stubs):
    done = _cycle(stubs, OPAQUE_IMAGE)
    assert done.returncode == 2
    assert _refusal(OPAQUE_IMAGE) in done.stderr
    assert stubs.calls() == []


def test_bench_cycle_passes_at_the_minimum_and_reaches_the_flash_step(stubs):
    done = _cycle(stubs, GOOD_IMAGE)
    assert done.returncode == 10  # its own: the scp stand-in refused → "flash" exit
    assert "Refusing. To proceed anyway" not in done.stderr
    assert any(c.startswith("sshpass -e scp -O ") and c.endswith("/tmp/fw.bin") for c in stubs.calls())


def test_bench_cycle_override_warns_and_proceeds_to_the_flash_step(stubs):
    done = _cycle(stubs, OLDER_IMAGE, "24/ipk", **OVERRIDE_ENV)
    assert done.returncode == 10
    assert f"WARNING: {om.ALLOW_UNSUPPORTED_ENV}=1 is set: proceeding anyway. " in done.stderr
    assert any(c.startswith("sshpass -e scp -O ") for c in stubs.calls())


def test_bench_cycle_no_flash_is_a_config_writer_and_is_not_gated_here(stubs):
    """--no-flash installs a package and configures: that is the non-flashing writer
    class the PR lists as the named follow-up, not this gate."""
    done = _cycle(stubs, None, "24/ipk", "--pkg", str(stubs.tmp / "tollgate-wrt_0.6.0_rc5_aarch64_cortex-a53.ipk"))
    assert "Refusing. To proceed anyway" not in done.stderr
    assert any("pkg.pkg" in c for c in stubs.calls())  # it went on to stage the package


# ---------------------------------------------------------------------------
# scripts/flash-routers.mjs — the watcher that flashes every router it sees
# ---------------------------------------------------------------------------


def _watch(stubs, image: str, **extra_env):
    """Run the watcher; returns (state, stdout, stderr): state is 'exit' or 'looping'."""
    env = {**stubs.env, "TOLLGATE_ENABLE_SYSUPGRADE_FLASHING": "true", "TOLLGATE_ETHERNET_INTERFACES": "lo", **extra_env}
    proc = subprocess.Popen(
        ["node", str(REPO_ROOT / "scripts/flash-routers.mjs"), str(stubs.tmp / image)],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env,
    )
    try:
        out, err = proc.communicate(timeout=6)
    except subprocess.TimeoutExpired:
        proc.kill()
        out, err = proc.communicate()
        return "looping", out, err
    return "exit", out, err


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not on PATH")
def test_the_watcher_refuses_before_it_starts_watching(stubs):
    state, out, err = _watch(stubs, OLD_IMAGE)
    assert state == "exit"
    assert _refusal(OLD_IMAGE) in err
    assert "Monitoring" not in out
    assert stubs.calls() == []


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not on PATH")
def test_the_watcher_passes_at_the_minimum_and_loops_without_a_router(stubs):
    state, out, err = _watch(stubs, GOOD_IMAGE)
    assert state == "looping"
    assert "Monitoring lo for routers to flash" in out
    assert _device_writes(stubs.calls()) == []  # nothing seen, nothing flashed


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not PATH")
def test_the_watcher_override_warns_and_proceeds(stubs):
    state, out, err = _watch(stubs, OLD_IMAGE, **OVERRIDE_ENV)
    assert state == "looping"
    assert f"WARNING: {om.ALLOW_UNSUPPORTED_ENV}=1 is set: proceeding anyway. " in err
    assert _device_writes(stubs.calls()) == []


# ---------------------------------------------------------------------------
# the Playwright flashers — outside pytest's session gate, each with its own
# ---------------------------------------------------------------------------


def _playwright(stubs, spec: str, env: dict[str, str]):
    """Run one spec with a throw-away config (no report dirs, nothing inherited from the repo config)."""
    if not (REPO_ROOT / "node_modules" / ".bin" / "playwright").exists():
        pytest.skip("playwright is not installed (npm ci)")
    out_dir = stubs.tmp / "pw-out"
    cache = REPO_ROOT / "node_modules" / ".cache"
    cache.mkdir(parents=True, exist_ok=True)
    config = cache / "prta-openwrt-minimum.playwright.config.mjs"
    config.write_text(
        "import { defineConfig } from '@playwright/test';\n"
        "export default defineConfig({\n"
        f"  testDir: {json.dumps(str(REPO_ROOT / 'tests'))},\n"
        f"  testMatch: '**/{spec}',\n"
        "  workers: 1, retries: 0, timeout: 20000,\n"
        "  reporter: [['line']],\n"
        f"  outputDir: {json.dumps(str(out_dir))},\n"
        "});\n"
    )
    try:
        return _run(
            [str(REPO_ROOT / "node_modules/.bin/playwright"), "test", "--config", str(config)],
            {**stubs.env, **env, "FORCE_COLOR": "0", "NO_COLOR": "1"},  # one colour-less transcript to read
            cwd=stubs.tmp, timeout=300,  # Playwright empties outputDir: never make it the cwd
        )
    finally:
        config.unlink(missing_ok=True)


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not on PATH")
def test_glinet_flash_spec_refuses_before_the_browser_is_opened(stubs):
    done = _playwright(stubs, "glinet-flash.spec.mjs", {"FIRMWARE_PATH": str(stubs.tmp / OLD_IMAGE), "ROUTER_IP": TEST_IP})
    assert done.returncode != 0
    assert _refusal(OLD_IMAGE) in done.stdout + done.stderr
    assert "flash OpenWrt 25.12.7" in done.stdout  # the spec itself names the minimum as its target


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not on PATH")
def test_glinet_flash_spec_passes_at_the_minimum(stubs):
    done = _playwright(stubs, "glinet-flash.spec.mjs", {"FIRMWARE_PATH": str(stubs.tmp / GOOD_IMAGE), "ROUTER_IP": TEST_IP})
    assert "Refusing. To proceed anyway" not in done.stdout + done.stderr  # past the gate
    assert done.returncode != 0  # and no browser/device answered: nothing was flashed
    assert _device_writes(stubs.calls()) == []


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not on PATH")
def test_uboot_reflash_spec_refuses_before_its_first_request(stubs):
    image = stubs.tmp / "openwrt-25.12.5-mediatek-filogic-glinet_gl-mt6000-squashfs-sysupgrade.bin"
    done = _playwright(
        stubs, "uboot-reflash.spec.mjs",
        {"UBOOT_IMAGE": str(image), "REFLASH_CONFIRM": "I_KNOW_THIS_WIPES_THE_ROUTER", "UBOOT_URL": f"http://{TEST_IP}/"},
    )
    assert done.returncode != 0
    # the beforeAll fails the first test with the one sentence (not with a connect error),
    # and in serial mode nothing else runs: the preflight's first request never happened
    assert _refusal(image.name) in done.stdout
    assert "did not run" in done.stdout
    assert "ECONNREFUSED" not in done.stdout and "ENETUNREACH" not in done.stdout


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not on PATH")
def test_firmware_upgrade_spec_refuses_before_copying_to_the_router(stubs):
    done = _playwright(
        stubs, "firmware-upgrade.spec.mjs",
        {"TOLLGATE_ENABLE_SYSUPGRADE_TESTS": "true", "TOLLGATE_FIRMWARE_IMAGE": str(stubs.tmp / "openwrt-20251226-x.bin")},
    )
    assert done.returncode != 0
    assert _refusal("openwrt-20251226-x.bin") in done.stdout + done.stderr
    assert stubs.calls() == []


# ---------------------------------------------------------------------------
# scripts/build-firmware.py — before the public image builder, before the flash
# ---------------------------------------------------------------------------


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _ReachedBuilder(Exception):
    pass


@pytest.fixture
def build_firmware(monkeypatch, tmp_path):
    module = _load("prta_build_firmware", REPO_ROOT / "scripts/build-firmware.py")
    key = tmp_path / "id_test.pub"
    key.write_text("ssh-ed25519 AAAATEST test\n")

    def arm(version: str) -> list[str]:
        seen: list[str] = []

        def submit(v, target, profile, defaults):
            seen.append(v)
            raise _ReachedBuilder

        monkeypatch.setattr(module, "load_router_config", lambda router_id: {
            "id": "lab-router-a", "model": "m", "sshHost": TEST_IP, "sshUser": "root",
            "openwrtVersion": version, "openwrtTarget": "mediatek/filogic", "openwrtProfile": "glinet_gl-mt3000",
        })
        monkeypatch.setattr(module, "submit_build", submit)
        monkeypatch.setattr(module, "find_ssh_key", lambda explicit=None: str(key))
        monkeypatch.setattr(module, "read_and_strip_key", lambda path: "ssh-ed25519 AAAATEST test")
        monkeypatch.setattr(module, "generate_password", lambda: "not-a-real-password")
        monkeypatch.setattr(module, "build_defaults_script", lambda key_text, password: "")
        return seen

    monkeypatch.setattr(module, "_armed", arm, raising=False)
    return module


@pytest.mark.parametrize("version", ["24.10.1", "24.10.4", "25.12.6", "25.12.0"])
def test_build_firmware_refuses_an_inventory_version_below_the_minimum_before_the_builder(
    build_firmware, monkeypatch, capsys, version
):
    seen = build_firmware._armed(version)
    monkeypatch.setattr(sys, "argv", ["build-firmware.py", "--router", "lab-router-a", "--yes", "--flash"])
    with pytest.raises(SystemExit) as excinfo:
        build_firmware.main()
    assert excinfo.value.code == 1
    err = capsys.readouterr().err
    assert f"OpenWrt {version} on router lab-router-a (inventory openwrtVersion) is below the minimum supported release 25.12.7" in err
    assert err.rstrip().endswith(TAIL)
    assert seen == []  # the public image builder was never asked


def test_build_firmware_passes_at_the_minimum(build_firmware, monkeypatch):
    seen = build_firmware._armed("25.12.7")
    monkeypatch.setattr(sys, "argv", ["build-firmware.py", "--router", "lab-router-a", "--yes", "--flash"])
    with pytest.raises(_ReachedBuilder):
        build_firmware.main()
    assert seen == ["25.12.7"]  # past the gate, as far as the (stubbed) builder


def test_build_firmware_override_warns_and_proceeds(build_firmware, monkeypatch, caplog):
    seen = build_firmware._armed("24.10.1")
    monkeypatch.setenv(om.ALLOW_UNSUPPORTED_ENV, "1")
    monkeypatch.setattr(sys, "argv", ["build-firmware.py", "--router", "lab-router-a", "--yes", "--flash"])
    with pytest.raises(_ReachedBuilder), caplog.at_level("WARNING", logger="lib.openwrt_minimum"):
        build_firmware.main()
    assert seen == ["24.10.1"]
    assert f"WARNING: {om.ALLOW_UNSUPPORTED_ENV}=1 is set: proceeding anyway." in caplog.text


# ---------------------------------------------------------------------------
# scripts/uboot-recover.py — before the host interface is re-addressed, before the upload
# ---------------------------------------------------------------------------


@pytest.fixture
def uboot_recover(monkeypatch):
    module = _load("prta_uboot_recover", REPO_ROOT / "scripts/uboot-recover.py")

    class _PastTheGate(Exception):
        pass

    def must_not_run(what):
        def fail(*args, **kwargs):
            raise _PastTheGate(what)
        return fail

    monkeypatch.setattr(module, "auto_detect_interface", must_not_run("interface autodetect"))
    monkeypatch.setattr(module, "_setup_interface_ips", must_not_run("interface setup"))
    monkeypatch.setattr(module, "upload_firmware", must_not_run("upload"))
    monkeypatch.setattr(module, "PcapMonitor", must_not_run("monitor"), raising=False)
    monkeypatch.setattr(module, "_PastTheGate", _PastTheGate, raising=False)
    return module


def test_uboot_recover_refuses_an_image_below_the_minimum_before_anything_else(uboot_recover, monkeypatch, capsys, tmp_path):
    image = tmp_path / OLD_IMAGE
    image.write_bytes(b"x")
    monkeypatch.setattr(sys, "argv", ["uboot-recover.py", "--image", str(image), "--no-voice"])
    assert uboot_recover.main() == 1
    err = capsys.readouterr().err
    assert _refusal(OLD_IMAGE) in err
    assert err.startswith("REFUSING: image ")


def test_uboot_recover_passes_at_the_minimum(uboot_recover, monkeypatch, tmp_path):
    image = tmp_path / GOOD_IMAGE
    image.write_bytes(b"x")
    monkeypatch.setattr(sys, "argv", ["uboot-recover.py", "--image", str(image), "--no-voice"])
    with pytest.raises(uboot_recover._PastTheGate, match="interface autodetect"):
        uboot_recover.main()  # past the gate: the next thing it does is find the interface


def test_uboot_recover_override_warns_and_proceeds(uboot_recover, monkeypatch, caplog, tmp_path):
    image = tmp_path / "openwrt-25.12.5-mediatek-filogic-glinet_gl-mt6000-squashfs-sysupgrade.bin"
    image.write_bytes(b"x")
    monkeypatch.setenv(om.ALLOW_UNSUPPORTED_ENV, "1")
    monkeypatch.setattr(sys, "argv", ["uboot-recover.py", "--image", str(image), "--no-voice"])
    with pytest.raises(uboot_recover._PastTheGate, match="interface autodetect"), caplog.at_level(
        "WARNING", logger="lib.openwrt_minimum"
    ):
        uboot_recover.main()
    assert om.image_standing(image.name, env=OVERRIDE_ENV).verdict in caplog.text


# ---------------------------------------------------------------------------
# scripts/install-path-e2e.py --flash-and-run — it cannot be what upgrades a bench
# ---------------------------------------------------------------------------


@pytest.fixture
def e2e(monkeypatch):
    module = _load("prta_install_path_e2e", REPO_ROOT / "scripts/install-path-e2e.py")
    import lib.bench_lock as bench_lock

    class _FakeLock:
        path = str(REPO_ROOT / "not-a-real-bench.lock")

        def __init__(self, *args, **kwargs):
            self.holder = SimpleNamespace(raw="stand-in")

        def acquire(self):
            return None

        def release(self):
            return None

        def child_env(self):
            return dict(os.environ)

    def no_pytest(*args, **kwargs):
        raise AssertionError("the bench phase's pytest session must not start")

    monkeypatch.setattr(bench_lock, "BenchLock", _FakeLock)
    monkeypatch.setattr(bench_lock, "bench_lock_cli", lambda: None)
    monkeypatch.setattr(module.subprocess, "call", no_pytest)
    monkeypatch.setenv("TOLLGATE_ENABLE_SYSUPGRADE_FLASHING", "true")
    monkeypatch.setenv(om.ALLOW_UNSUPPORTED_ENV, "")
    monkeypatch.delenv("TOLLGATE_FRESH_FLASH_IMAGE", raising=False)
    return module


def _e2e_bench(e2e, monkeypatch, release: str) -> list[str]:
    asked: list[str] = []

    def ssh_rc(host, command, *, timeout=20):
        asked.append(command)
        if command == e2e.ip.openwrt_release_command():
            return f"OpenWrt {release} r1-2|aarch64_cortex-a53|mediatek/filogic", 0
        return "", 255  # the wallet probe does not answer: its own gate then refuses

    monkeypatch.setattr(e2e, "_ssh_rc", ssh_rc)
    args = e2e.build_parser().parse_args(
        ["--flash-and-run", "--host", TEST_IP, "--ln-address", "nobody@example.invalid"]
    )
    assert e2e.flash_and_run(args) == e2e.EXIT_CHECK_FAILED
    return asked


@pytest.mark.parametrize("release", ["25.12.5", "24.10.8", "SNAPSHOT"])
def test_flash_and_run_refuses_a_bench_below_the_minimum_before_the_wallet_or_pytest(e2e, monkeypatch, capsys, release):
    asked = _e2e_bench(e2e, monkeypatch, release)
    assert asked == [e2e.ip.openwrt_release_command()]  # one read-only probe; no wallet probe, no flash
    out = capsys.readouterr().out
    assert "REFUSING: this phase cannot upgrade a bench below the minimum" in out
    assert om.evaluate(release, device=f"the bench {TEST_IP}").verdict in out  # the one sentence, verbatim
    assert "scripts/fresh-flash.py (it has no session gate)" in out


def test_flash_and_run_passes_a_bench_at_the_minimum_to_the_wallet_gate(e2e, monkeypatch, capsys):
    asked = _e2e_bench(e2e, monkeypatch, "25.12.7")
    assert e2e.ip.openwrt_release_command() in asked
    assert e2e.ff.WALLET_BALANCE_COMMAND in asked  # past the minimum, on to its own next gate
    out = capsys.readouterr().out
    assert "cannot upgrade a bench below the minimum" not in out
    assert "REFUSING TO FLASH" in out  # the wallet stand-in did not answer


def test_flash_and_run_override_warns_and_passes_to_the_wallet_gate(e2e, monkeypatch, capsys, caplog):
    monkeypatch.setenv(om.ALLOW_UNSUPPORTED_ENV, "1")
    asked = _e2e_bench(e2e, monkeypatch, "25.12.6")
    assert e2e.ff.WALLET_BALANCE_COMMAND in asked
    assert "cannot upgrade a bench below the minimum" not in capsys.readouterr().out
    assert f"WARNING: {om.ALLOW_UNSUPPORTED_ENV}=1 is set: proceeding anyway. OpenWrt 25.12.6 on" in caplog.text


# ---------------------------------------------------------------------------
# the map: every script that writes firmware to a device calls the gate
# ---------------------------------------------------------------------------


def test_every_flasher_calls_the_gate():
    """The list is explicit, so a new flasher that forgets the gate has to be added here on purpose."""
    shell_sourced = ["scripts/rig-flash.sh", "scripts/bench/bench-cycle.sh"]
    shell_inlined = ["scripts/offline/install-offline.sh", "scripts/flash/wipe-to-vanilla-openwrt.sh"]
    node = ["scripts/flash-routers.mjs", "tests/browser/glinet-flash.spec.mjs",
            "tests/browser/uboot-reflash.spec.mjs", "tests/destructive/firmware-upgrade.spec.mjs"]
    python_direct = ["scripts/build-firmware.py", "scripts/uboot-recover.py"]
    #: these judge through lib.fresh_flash / lib.cudy_flash, which hold the rule
    python_through_lib = {
        "scripts/fresh-flash.py": "fresh_flash",
        "scripts/cudy-flash.py": "cudy_flash",
        "scripts/install-path-e2e.py": "fresh_flash",
    }
    for path in shell_sourced:
        text = (REPO_ROOT / path).read_text()
        assert "openwrt-minimum.sh" in text and "require_supported_" in text, path
    for path in shell_inlined:
        text = (REPO_ROOT / path).read_text()
        assert "# >>> openwrt minimum >>>" in text and "require_supported_" in text, path
    for path in node:
        text = (REPO_ROOT / path).read_text()
        assert "openwrt-minimum.mjs" in text and "requireSupported" in text, path
    for path in python_direct:
        text = (REPO_ROOT / path).read_text()
        assert "openwrt_minimum" in text and "require_supported" in text, path
    for path, lib in python_through_lib.items():
        assert lib in (REPO_ROOT / path).read_text(), path
