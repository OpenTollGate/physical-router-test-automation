"""Unit tests for :mod:`lib.openwrt_minimum` — OpenWrt 25.12.7 is the minimum.

Owner ruling, 2026-12-25: *"we should focus on 25.12.7 or later since it has
important security updates in effect making any previous version no longer
interesting"*.  These tests hold the rule to itself: one standing, one sentence
and one override wherever PRTA judges a device or an image — the Python module,
the POSIX-shell copy in ``scripts/offline/install-offline.sh``, and every place
the gate is wired in.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from lib import fresh_flash as ff
from lib import openwrt_minimum as om
from lib import test_readiness

pytestmark = [pytest.mark.story("P6")]

REPO_ROOT = Path(__file__).resolve().parents[2]
#: the shared POSIX copy of the rule, and the two scripts that inline it
#: (a release bundle's entry point and a curl-piped one-liner must be self-contained)
SHELL_LIB = REPO_ROOT / "scripts" / "lib" / "openwrt-minimum.sh"
SHELL_SCRIPTS = (
    REPO_ROOT / "scripts" / "offline" / "install-offline.sh",
    REPO_ROOT / "scripts" / "flash" / "wipe-to-vanilla-openwrt.sh",
)
SHELL_SCRIPT = SHELL_SCRIPTS[0]
NODE_LIB = REPO_ROOT / "scripts" / "lib" / "openwrt-minimum.mjs"
MARKER_A, MARKER_B = "# >>> openwrt minimum >>>", "# <<< openwrt minimum <<<"
ENV = {om.ALLOW_UNSUPPORTED_ENV: "1"}

#: how a version stands against the minimum — the ONE table every copy answers to
STANDING_CASES = [
    # at or above
    ("25.12.7", om.SUPPORTED),
    ("25.12.8", om.SUPPORTED),
    ("25.13.0", om.SUPPORTED),
    ("26.0.0", om.SUPPORTED),
    ("25.12.7.1", om.SUPPORTED),
    (" 25.12.7 ", om.SUPPORTED),
    ("25.12", om.SUPPORTED),  # a bare track is its newest stable release
    ("25", om.SUPPORTED),
    ("0000000025.12.7", om.SUPPORTED),
    # below
    ("25.12.6", om.OLDER),
    ("25.12.0", om.OLDER),
    ("24.10.1", om.OLDER),
    ("24.10.2", om.OLDER),
    ("24.10.x", om.OLDER),
    ("23.05.3", om.OLDER),
    ("6.6.93", om.OLDER),
    ("24.10", om.OLDER),
    ("24", om.OLDER),
    ("24.10.2-SNAPSHOT", om.OLDER),
    # names no stable release
    ("SNAPSHOT", om.NO_RELEASE),
    ("snapshot", om.NO_RELEASE),
    ("25.12.7-rc1", om.NO_RELEASE),
    ("25.13.0-rc1", om.NO_RELEASE),
    ("r28572-5a2996e1a5", om.NO_RELEASE),
    ("", om.NO_RELEASE),
    ("   ", om.NO_RELEASE),
    ("99999999999", om.NO_RELEASE),  # not a u32
    ("25.12.7-r", om.NO_RELEASE),
    ("25.12.", om.NO_RELEASE),
    ("25.12..7", om.NO_RELEASE),
    ("0000000025.12.7", om.SUPPORTED),
    ("25.12.7-SNAPSHOT", om.NO_RELEASE),
    ("99999999999.1", om.NO_RELEASE),
    ("25.11.9", om.OLDER),
]

#: the release an image FILENAME names — the ONE table every copy answers to.
#: A date-named build and a name that carries no release name none.
IMAGE_CASES = [
    ("openwrt-25.12.7-mediatek-filogic-glinet_gl-mt6000-squashfs-sysupgrade.bin", "25.12.7"),
    ("openwrt-24.10.1-mediatek-filogic-glinet_gl-mt3000-squashfs-sysupgrade.bin", "24.10.1"),
    ("openwrt-25.12.7-rc1-mediatek-filogic-x.bin", "25.12.7-rc1"),
    ("OpenWrt-25.12.7-x86-64-generic-ext4-combined.img.gz", "25.12.7"),
    ("/any/where/openwrt-25.12.70-x.bin", "25.12.70"),
    ("openwrt-20251226-x.bin", ""),  # a date-named build carries no release
    ("openwrt-mediatek-filogic-cudy_wr3000-v1-sysupgrade.bin", ""),  # a snapshot
    ("openwrt-25.12.700-x.bin", ""),
    ("openwrt-025.12.7-x.bin", ""),
    ("openwrt-25.12.7.bin", ""),
    ("openwrt-25.12.7-rc-mediatek-x.bin", ""),
    ("bench-mt3000-25-sysupgrade.bin", ""),
    ("fw.bin", ""),
]

RULING = "(owner ruling 2026-12-25: earlier releases lack its security updates and are not supported here)"
TAIL = f"Refusing. To proceed anyway, set {om.ALLOW_UNSUPPORTED_ENV}=1: it warns and continues."


# ---------------------------------------------------------------------------
# the rule itself
# ---------------------------------------------------------------------------


def test_the_minimum_is_25_12_7():
    assert om.MINIMUM_OPENWRT == "25.12.7"
    assert om.MINIMUM_COMPONENTS == (25, 12, 7)
    assert om.ALLOW_UNSUPPORTED_ENV == "PRTA_ALLOW_UNSUPPORTED_OPENWRT"


@pytest.mark.parametrize(("version", "expected"), STANDING_CASES)
def test_openwrt_standing(version, expected):
    assert om.openwrt_standing(version) == expected


@pytest.mark.parametrize(
    "version", ["25.12.7", "25.12.8", "26.1.0", "25.13", "25.12.7.3", "25", " 25.12.7"]
)
def test_25_12_7_and_later_are_accepted(version):
    assert om.evaluate(version).supported
    assert om.require_supported(version).standing == om.SUPPORTED


@pytest.mark.parametrize("version", ["24.10.0", "24.10.1", "24.10.2", "24.10.4", "24.10.8", "24.10.x", "24.10"])
def test_every_24_10_is_refused(version):
    with pytest.raises(om.UnsupportedOpenWrt, match="is below the minimum supported release 25.12.7"):
        om.require_supported(version, device="router alpha")


@pytest.mark.parametrize("version", ["25.12.0", "25.12.1", "25.12.4", "25.12.5", "25.12.6"])
def test_25_12_0_to_25_12_6_are_refused(version):
    with pytest.raises(om.UnsupportedOpenWrt, match="is below the minimum supported release 25.12.7"):
        om.require_supported(version)


@pytest.mark.parametrize("version", ["SNAPSHOT", "snapshot", "25.12.7-rc1", "r28572-5a2996e1a5", ""])
def test_a_version_that_names_no_stable_release_is_refused(version):
    with pytest.raises(om.UnsupportedOpenWrt, match="names no stable release"):
        om.require_supported(version)
    assert om.evaluate(version).standing == om.NO_RELEASE


# ---------------------------------------------------------------------------
# the sentence — one, everywhere
# ---------------------------------------------------------------------------


def test_the_refusal_for_a_device_below_the_minimum():
    refusal = om.evaluate("24.10.2", device="router alpha").verdict
    assert refusal == (
        f"OpenWrt 24.10.2 on router alpha is below the minimum supported release 25.12.7 {RULING}. {TAIL}"
    )
    with pytest.raises(om.UnsupportedOpenWrt) as excinfo:
        om.require_supported("24.10.2", device="router alpha")
    assert str(excinfo.value) == refusal


def test_the_refusal_for_a_build_that_names_no_release():
    refusal = om.evaluate("SNAPSHOT", device="router alpha").verdict
    assert refusal == (
        "OpenWrt version 'SNAPSHOT' on router alpha names no stable release, so it cannot be shown "
        f"to be at least the minimum supported release 25.12.7. {TAIL}"
    )


def test_the_message_names_the_version_the_minimum_and_the_override():
    for version in ("24.10.1", "25.12.6", "SNAPSHOT", "25.12.7-rc1"):
        refusal = om.evaluate(version, device="router beta").verdict
        assert version in refusal
        assert "25.12.7" in refusal
        assert f"{om.ALLOW_UNSUPPORTED_ENV}=1" in refusal
        assert "Refusing." in refusal


def test_a_supported_device_has_nothing_to_say():
    assert om.evaluate("25.12.7", device="router alpha").verdict == ""
    assert om.evaluate("25.12.7").supported


# ---------------------------------------------------------------------------
# the override — exactly 1, and loud
# ---------------------------------------------------------------------------


def test_the_override_passes_and_warns(caplog):
    with caplog.at_level("WARNING", logger="lib.openwrt_minimum"), pytest.warns(
        UserWarning, match="proceeding anyway"
    ) as recorded:
        standing = om.evaluate("24.10.2", device="router alpha", env=ENV)
    assert standing.supported
    assert standing.standing == om.OLDER  # the fact does not change, only the verdict
    assert standing.verdict == (
        f"WARNING: {om.ALLOW_UNSUPPORTED_ENV}=1 is set: proceeding anyway. "
        f"OpenWrt 24.10.2 on router alpha is below the minimum supported release 25.12.7 {RULING}."
    )
    assert standing.verdict in caplog.text  # said out loud, never silent
    # ... and on Python's warnings channel, where a passing pytest session
    # still prints it (captured output would be swallowed)
    assert str(recorded[0].message) == standing.verdict
    assert recorded[0].filename == __file__
    assert om.require_supported("SNAPSHOT", env=ENV).overridden


@pytest.mark.parametrize("value", ["", "true", "yes", "1 ", " 1", "01", "2", "0"])
def test_the_override_is_exactly_1(monkeypatch, value):
    monkeypatch.setenv(om.ALLOW_UNSUPPORTED_ENV, value)
    assert not om.override_set()
    with pytest.raises(om.UnsupportedOpenWrt):
        om.require_supported("24.10.2")


def test_the_override_reads_os_environ_by_default(monkeypatch):
    monkeypatch.delenv(om.ALLOW_UNSUPPORTED_ENV, raising=False)
    assert not om.evaluate("24.10.2").supported
    monkeypatch.setenv(om.ALLOW_UNSUPPORTED_ENV, "1")
    assert om.evaluate("24.10.2").supported
    assert om.override_set({}) is False  # an explicit env wins over os.environ


# ---------------------------------------------------------------------------
# reading what a device reports
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # the probe
        ("DISTRIB_RELEASE=25.12.7\nDISTRIB_DESCRIPTION=OpenWrt 25.12.7 r1-2\n", "25.12.7"),
        ("DISTRIB_RELEASE=SNAPSHOT\nDISTRIB_DESCRIPTION=OpenWrt SNAPSHOT r1-2\n", "SNAPSHOT"),
        ("DISTRIB_RELEASE=\nDISTRIB_DESCRIPTION=Custom build\n", ""),
        # /etc/openwrt_release itself
        ("DISTRIB_ID='OpenWrt'\nDISTRIB_RELEASE='24.10.1'\nDISTRIB_ARCH='aarch64_cortex-a53'\n", "24.10.1"),
        # the description forms preflight / fresh_flash record
        ("glinet,gl-mt3000\nOpenWrt 25.12.7 r28572-5a2996e1a5|aarch64_cortex-a53|mediatek/filogic", "25.12.7"),
        ("OpenWrt SNAPSHOT r34567-abcdef12|aarch64_cortex-a53|mediatek/filogic", "SNAPSHOT"),
        ("OpenWrt 25.12.7-rc1 r1-2|aarch64_cortex-a53", "25.12.7-rc1"),
        # an inventory declaration
        ("24.10.1", "24.10.1"),
        ("24.10.x or 25.x", "24.10.x"),
        ("24.10.1|aarch64_cortex-a53|mediatek/filogic", "24.10.1"),
        ("", ""),
    ],
)
def test_version_from_device_output(text, expected):
    assert om.version_from_device_output(text) == expected


def test_device_release_probe_tells_no_answer_from_no_release():
    assert om.device_release_probe("") is None
    assert om.device_release_probe("Permission denied") is None
    assert om.device_release_probe("DISTRIB_RELEASE=\nDISTRIB_DESCRIPTION=x\n") == ""


def test_a_date_named_image_carries_no_release():
    """`openwrt-20251226-x.bin` names a date, not a release: refused like a snapshot."""
    assert om.image_version("openwrt-20251226-x.bin") == ""
    assert om.image_refusals("openwrt-20251226-x.bin") == [
        "image 'openwrt-20251226-x.bin' names no stable release, so it cannot be shown to be at "
        f"least the minimum supported release 25.12.7. {TAIL}"
    ]


@pytest.mark.parametrize(("filename", "expected"), IMAGE_CASES)
def test_image_version(filename, expected):
    assert om.image_version(filename) == expected


def test_session_gate_verdict():
    good = "DISTRIB_RELEASE=25.12.7\nDISTRIB_DESCRIPTION=OpenWrt 25.12.7 r1-2\n"
    old = "DISTRIB_RELEASE=24.10.1\nDISTRIB_DESCRIPTION=OpenWrt 24.10.1 r1-2\n"
    assert om.session_gate_verdict(good, device="router alpha") is None
    # a device that did not answer the probe is not this gate's finding
    assert om.session_gate_verdict(None) is None
    assert om.session_gate_verdict("") is None
    refusal = om.session_gate_verdict(old, device="router alpha")
    assert refusal.startswith("OpenWrt 24.10.1 on router alpha is below the minimum supported release")
    assert refusal.endswith(TAIL)
    assert om.session_gate_verdict(old, env=ENV).startswith(
        f"WARNING: {om.ALLOW_UNSUPPORTED_ENV}=1 is set: proceeding anyway."
    )
    assert om.SESSION_REFUSED_EXIT_STATUS == 10


def test_the_refusal_exit_status_is_outside_pytest_s_own_codes():
    """pytest owns 0–5 (3 = internal error, 5 = no tests collected): a refused device is neither."""
    assert om.SESSION_REFUSED_EXIT_STATUS > 5


# ---------------------------------------------------------------------------
# the session gate (tests/conftest.py): refuses before anything is written
# ---------------------------------------------------------------------------


def _conftest():
    for module in list(sys.modules.values()):
        path = (getattr(module, "__file__", "") or "").replace(os.sep, "/")
        if path.endswith("/tests/conftest.py"):
            return module
    raise AssertionError("tests/conftest.py is not loaded")


class _FakeRouter:
    def __init__(self, output: str, host: str = "192.0.2.1") -> None:
        self.output = output
        self.host = host
        self.commands: list[str] = []

    def ssh(self, cmd: str, timeout: int = 30) -> str:
        self.commands.append(cmd)
        return self.output


def test_session_gate_refuses_a_device_below_the_minimum(monkeypatch):
    monkeypatch.delenv(om.ALLOW_UNSUPPORTED_ENV, raising=False)
    monkeypatch.delenv("TOLLGATE_ROUTER_ID", raising=False)
    router = _FakeRouter("DISTRIB_RELEASE=24.10.1\nDISTRIB_DESCRIPTION=OpenWrt 24.10.1 r1-2\n")
    with pytest.raises(pytest.exit.Exception) as excinfo:
        _conftest()._openwrt_minimum_gate(router)
    assert excinfo.value.returncode == om.SESSION_REFUSED_EXIT_STATUS
    assert str(excinfo.value) == (
        f"OpenWrt 24.10.1 on the router 192.0.2.1 is below the minimum supported release 25.12.7 "
        f"{RULING}. {TAIL}"
    )
    assert router.commands == [om.DEVICE_RELEASE_COMMAND]  # one read-only probe, nothing else


def test_session_gate_refuses_a_snapshot_build(monkeypatch):
    monkeypatch.delenv(om.ALLOW_UNSUPPORTED_ENV, raising=False)
    monkeypatch.setenv("TOLLGATE_ROUTER_ID", "alpha")
    router = _FakeRouter("DISTRIB_RELEASE=SNAPSHOT\nDISTRIB_DESCRIPTION=OpenWrt SNAPSHOT r1-2\n")
    with pytest.raises(pytest.exit.Exception, match="OpenWrt version 'SNAPSHOT' on alpha names no stable release"):
        _conftest()._openwrt_minimum_gate(router)


def test_session_gate_lets_a_device_at_the_minimum_through(monkeypatch):
    monkeypatch.delenv(om.ALLOW_UNSUPPORTED_ENV, raising=False)
    router = _FakeRouter("DISTRIB_RELEASE=25.12.7\nDISTRIB_DESCRIPTION=OpenWrt 25.12.7 r1-2\n")
    _conftest()._openwrt_minimum_gate(router)  # no exit


def test_session_gate_override_warns_and_continues(monkeypatch, capsys):
    monkeypatch.setenv(om.ALLOW_UNSUPPORTED_ENV, "1")
    router = _FakeRouter("DISTRIB_RELEASE=24.10.1\nDISTRIB_DESCRIPTION=OpenWrt 24.10.1 r1-2\n")
    _conftest()._openwrt_minimum_gate(router)  # no exit
    assert f"WARNING: {om.ALLOW_UNSUPPORTED_ENV}=1 is set: proceeding anyway." in capsys.readouterr().out


def test_session_gate_does_not_judge_a_device_that_did_not_answer(monkeypatch, capsys):
    monkeypatch.delenv(om.ALLOW_UNSUPPORTED_ENV, raising=False)
    _conftest()._openwrt_minimum_gate(_FakeRouter(""))  # unreachable: no exit here
    assert "***" not in capsys.readouterr().out


# ---------------------------------------------------------------------------
# wired in: fresh_flash (the image + the flashed board)
# ---------------------------------------------------------------------------


def test_the_bench_image_is_the_25_12_7_release_image():
    assert ff.BENCH_IMAGE_FILENAME == (
        "openwrt-25.12.7-mediatek-filogic-glinet_gl-mt3000-squashfs-sysupgrade.bin"
    )
    # sha256 read from the release's own sha256sums (mediatek/filogic), 2026-12-26
    assert ff.BENCH_IMAGE_SHA256 == "c8c4f1c4279828b687b16914c5e61fc15de9b4f906611e7a51c566b309e3ce23"
    assert ff.UPSTREAM_SUMS_URL == "https://downloads.openwrt.org/releases/25.12.7/targets/mediatek/filogic/sha256sums"
    assert ff.BENCH_IMAGE_URL.endswith("/" + ff.BENCH_IMAGE_FILENAME)
    assert ff.validate_image_filename(ff.BENCH_IMAGE_FILENAME) == []


@pytest.mark.parametrize(
    "filename",
    [
        "openwrt-25.12.6-mediatek-filogic-glinet_gl-mt3000-squashfs-sysupgrade.bin",
        "openwrt-25.12.5-mediatek-filogic-glinet_gl-mt3000-squashfs-sysupgrade.bin",
        "openwrt-24.10.1-mediatek-filogic-glinet_gl-mt3000-squashfs-sysupgrade.bin",
        "openwrt-25.12.7-rc1-mediatek-filogic-glinet_gl-mt3000-squashfs-sysupgrade.bin",
        "openwrt-mediatek-filogic-glinet_gl-mt3000-squashfs-sysupgrade.bin",
    ],
)
def test_an_image_below_the_minimum_is_refused_by_name(filename):
    problems = ff.validate_image_filename(filename)
    assert len(problems) == 1, problems
    assert problems[0].endswith(TAIL)
    assert ff.image_standing(filename).supported is False
    assert ff.validate_image_filename(filename, env=ENV) == []  # the override waives it


def test_the_image_refusal_wording():
    refusal = ff.validate_image_filename(
        "openwrt-24.10.1-mediatek-filogic-glinet_gl-mt3000-squashfs-sysupgrade.bin"
    )[0]
    assert refusal == (
        "image 'openwrt-24.10.1-mediatek-filogic-glinet_gl-mt3000-squashfs-sysupgrade.bin' "
        f"(OpenWrt 24.10.1) is below the minimum supported release 25.12.7 {RULING}. {TAIL}"
    )


def test_image_shape_problems_are_still_reported_under_the_override():
    problems = ff.validate_image_filename(
        "openwrt-24.10.1-mediatek-filogic-glinet_gl-mt6000-squashfs-sysupgrade.bin", env=ENV
    )
    assert problems == ["image filename 'openwrt-24.10.1-mediatek-filogic-glinet_gl-mt6000-squashfs-sysupgrade.bin' "
                        "is missing the required token 'gl-mt3000'"]


@pytest.mark.parametrize(
    "release", ["OpenWrt 25.12.7 r28572-5a2996e1a5", "OpenWrt 25.13.0 r1-2", "OpenWrt 26.0.0 r1-2"]
)
def test_post_flash_board_at_or_above_the_minimum_is_ready(release):
    assert ff.fresh_image_ready_violations(f"glinet,gl-mt3000\n{release}|aarch64_cortex-a53") == []


@pytest.mark.parametrize("release", ["OpenWrt 24.10.1 r1-2", "OpenWrt 25.12.5 r33051-f5dae5ece4", "OpenWrt SNAPSHOT r1-2"])
def test_post_flash_board_below_the_minimum_is_a_violation(release):
    problems = ff.fresh_image_ready_violations(f"glinet,gl-mt3000\n{release}|aarch64_cortex-a53")
    assert len(problems) == 1
    assert "the flashed board" in problems[0]
    assert problems[0].endswith(TAIL)


def test_post_flash_board_under_the_override_warns_on_stderr(capsys):
    board = "glinet,gl-mt3000\nOpenWrt 24.10.1 r1-2|aarch64_cortex-a53"
    assert ff.fresh_image_ready_violations(board, env=ENV) == []
    err = capsys.readouterr().err
    assert err.startswith(f"WARNING: {om.ALLOW_UNSUPPORTED_ENV}=1 is set: proceeding anyway.")
    assert "OpenWrt 24.10.1 on the flashed board" in err


# ---------------------------------------------------------------------------
# wired in: readiness (lib/test_readiness.py)
# ---------------------------------------------------------------------------


def test_readiness_check_passes_at_the_minimum():
    check = test_readiness.openwrt_minimum_check("DISTRIB_RELEASE=25.12.7\nDISTRIB_DESCRIPTION=x\n")
    assert check.name == "openwrt_minimum"
    assert check.passed
    assert check.detail == "OpenWrt 25.12.7 is at or above the minimum 25.12.7"


@pytest.mark.parametrize("release", ["24.10.1", "24.10.8", "25.12.6", "SNAPSHOT", ""])
def test_readiness_check_fails_below_the_minimum(release):
    check = test_readiness.openwrt_minimum_check(
        f"DISTRIB_RELEASE={release}\nDISTRIB_DESCRIPTION=x\n", device="the router at 192.0.2.1"
    )
    assert not check.passed
    assert check.detail.endswith(TAIL)


def test_readiness_check_under_the_override_passes_with_the_warning():
    check = test_readiness.openwrt_minimum_check("DISTRIB_RELEASE=24.10.1\n", env=ENV)
    assert check.passed
    assert check.detail.startswith(f"WARNING: {om.ALLOW_UNSUPPORTED_ENV}=1 is set: proceeding anyway.")


# ---------------------------------------------------------------------------
# wired in: images by filename (cudy stage 2 uses the same helper)
# ---------------------------------------------------------------------------


def test_image_version_and_refusals():
    assert om.image_version("openwrt-25.12.7-mediatek-filogic-cudy_wr3000-v1-squashfs-sysupgrade.bin") == "25.12.7"
    assert om.image_version("openwrt-mediatek-filogic-cudy_wr3000-v1-sysupgrade.bin") == ""
    assert om.image_version("/any/where/openwrt-25.12.7-x86-64-generic-ext4-combined.img.gz") == "25.12.7"
    assert om.image_version("openwrt-25.12.7-rc1-mediatek-filogic-x-squashfs-sysupgrade.bin") == "25.12.7-rc1"
    assert om.image_refusals("openwrt-25.12.7-mediatek-filogic-x-squashfs-sysupgrade.bin") == []
    assert om.image_refusals("openwrt-24.10.1-mediatek-filogic-x-squashfs-sysupgrade.bin", env=ENV) == []
    assert om.image_refusals("x/y/openwrt-25.12.6-x-squashfs-sysupgrade.bin")[0].endswith(TAIL)
    assert om.image_refusals("openwrt-mediatek-filogic-x-sysupgrade.bin")[0].startswith(
        "image 'openwrt-mediatek-filogic-x-sysupgrade.bin' names no stable release"
    )


# ---------------------------------------------------------------------------
# the override survives -W error (a test setting must never silence a deliberate override)
# ---------------------------------------------------------------------------


def test_the_override_proceeds_under_W_error():
    program = (
        "import warnings\n"
        "from lib import openwrt_minimum as om\n"
        "warnings.simplefilter('error')\n"
        "s = om.require_supported('24.10.1', device='router alpha', env={'PRTA_ALLOW_UNSUPPORTED_OPENWRT': '1'})\n"
        "print('PROCEEDED', s.supported)\n"
    )
    done = subprocess.run(
        [sys.executable, "-W", "error", "-c", program],
        capture_output=True, text=True, timeout=60, cwd=str(REPO_ROOT),
    )
    assert done.returncode == 0, done.stderr
    assert "PROCEEDED True" in done.stdout
    assert done.stderr.startswith(f"WARNING: {om.ALLOW_UNSUPPORTED_ENV}=1 is set: proceeding anyway.")
    assert "UserWarning: WARNING: PRTA_ALLOW_UNSUPPORTED_OPENWRT=1 is set" in done.stderr  # still a warning


# ---------------------------------------------------------------------------
# the POSIX-shell copy — the shared lib, inlined byte for byte where a script
# must stay self-contained, and held to the Python rule case for case
# ---------------------------------------------------------------------------


def _block(path: Path) -> str:
    text = path.read_text()
    return text[text.index(MARKER_A):text.index(MARKER_B) + len(MARKER_B)]


def _shell_run(
    program: str, *cases: str, shell: str = "sh", env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    environment = {"PATH": os.environ.get("PATH", ""), **(env or {})}
    return subprocess.run(
        [shell, "-c", program, "openwrt-minimum", *cases],
        capture_output=True, text=True, timeout=30, env=environment,
    )


def _lib(program: str) -> str:
    return f". '{SHELL_LIB}'\n{program}\n"


def test_the_two_self_contained_scripts_inline_the_lib_block_byte_for_byte():
    lib = _block(SHELL_LIB)
    assert lib.count("openwrt_standing() {") == 1 and "require_supported_image() {" in lib
    for script in SHELL_SCRIPTS:
        assert script.read_text().count(MARKER_A) == 1 and script.read_text().count(MARKER_B) == 1
        assert _block(script) == lib, f"{script.name} does not carry the lib's block byte for byte"


@pytest.mark.parametrize("shell", ["sh", "bash"])
def test_the_shell_copy_agrees_with_python_case_for_case(shell):
    lib = _block(SHELL_LIB)
    # "   " would collapse through argv: both copies judge it exactly as ""
    cases = [version for version, _ in STANDING_CASES if version.strip()]
    done = _shell_run(lib + '\nfor v in "$@"; do openwrt_standing "$v"; done\n', *cases, shell=shell)
    assert done.returncode == 0, done.stderr
    assert done.stdout.splitlines() == [expected for version, expected in STANDING_CASES if version.strip()]


@pytest.mark.parametrize("shell", ["sh", "bash"])
def test_the_shell_image_version_agrees_with_python(shell):
    program = _lib('for v in "$@"; do openwrt_image_version "$v"; done')
    done = _shell_run(program, *[filename for filename, _ in IMAGE_CASES], shell=shell)
    assert done.returncode == 0, done.stderr
    assert done.stdout.split("\n")[:-1] == [expected for _, expected in IMAGE_CASES]


@pytest.mark.parametrize("shell", ["sh", "bash"])
def test_the_shell_sentences_are_the_python_sentences(shell):
    env = {om.ALLOW_UNSUPPORTED_ENV: "1"}
    done = _shell_run(
        _lib(
            'openwrt_refusal 24.10.2 "unit alpha"; '
            'openwrt_override_warning 24.10.2 "unit alpha"; '
            'openwrt_refusal SNAPSHOT "unit alpha"; '
            'openwrt_image_refusal openwrt-24.10.1-mediatek-filogic-x-squashfs-sysupgrade.bin; '
            'openwrt_image_refusal openwrt-20251226-x.bin; '
            'openwrt_image_override_warning bench-25.bin'
        ),
        shell=shell,
        env=env,
    )
    assert done.returncode == 0, done.stderr
    assert done.stdout.splitlines() == [
        om.evaluate("24.10.2", device="unit alpha").verdict,
        f"WARNING: {om.ALLOW_UNSUPPORTED_ENV}=1 is set: proceeding anyway. {om.reason_text('24.10.2', device='unit alpha')}",
        om.evaluate("SNAPSHOT", device="unit alpha").verdict,
        om.image_standing("openwrt-24.10.1-mediatek-filogic-x-squashfs-sysupgrade.bin").verdict,
        om.image_standing("openwrt-20251226-x.bin").verdict,
        f"WARNING: {om.ALLOW_UNSUPPORTED_ENV}=1 is set: proceeding anyway. "
        + om.reason_text("bench-25.bin", subject="image 'bench-25.bin'"),
    ]
    assert done.stdout.endswith("\n")  # every sentence is newline-terminated


@pytest.mark.parametrize("shell", ["sh", "bash"])
def test_the_shell_gate_refuses_warns_and_passes(shell):
    lib = _block(SHELL_LIB)
    program = lib + """
require_supported_openwrt 25.12.7 "unit alpha"; echo "supported rc=$?"
require_supported_openwrt 24.10.1 "unit alpha"; echo "older rc=$?"
require_supported_openwrt SNAPSHOT "unit alpha"; echo "no-release rc=$?"
require_supported_image fw.bin; echo "image rc=$?"
require_supported_image openwrt-25.12.7-x-squashfs-sysupgrade.bin; echo "image-ok rc=$?"
"""
    refused = _shell_run(program, shell=shell)
    assert refused.stdout.splitlines() == ["supported rc=0", "older rc=1", "no-release rc=1", "image rc=1", "image-ok rc=0"]
    assert refused.stderr.count("Refusing. To proceed anyway, set") == 3
    for value in ("true", "1 ", "yes", "01", ""):
        override = _shell_run(program, shell=shell, env={om.ALLOW_UNSUPPORTED_ENV: value})
        assert override.stdout == refused.stdout, value
    override = _shell_run(program, shell=shell, env={om.ALLOW_UNSUPPORTED_ENV: "1"})
    assert override.stdout.splitlines() == ["supported rc=0", "older rc=0", "no-release rc=0", "image rc=0", "image-ok rc=0"]
    assert override.stderr.count("WARNING: PRTA_ALLOW_UNSUPPORTED_OPENWRT=1 is set: proceeding anyway.") == 3
    assert "Refusing." not in override.stderr


def test_the_lib_carries_the_same_minimum_and_override_as_python():
    text = SHELL_LIB.read_text()
    assert f'OPENWRT_MIN_SUPPORTED="{om.MINIMUM_OPENWRT}"' in text
    assert f'OPENWRT_ALLOW_UNSUPPORTED="{om.ALLOW_UNSUPPORTED_ENV}"' in text
    assert om.RULING_NOTE in text
    assert "exit" not in _block(SHELL_LIB)  # a sourced lib returns; the caller decides how to stop


# ---------------------------------------------------------------------------
# install-offline.sh's own gate block, run with stub gate recorders
# ---------------------------------------------------------------------------


def _shell_gate(rel_ver: str, override: str = "") -> tuple[int, str, str]:
    """Run install-offline.sh's own gate block (with stub gate recorders) for a release."""
    script = SHELL_SCRIPT.read_text()
    function = _block(SHELL_SCRIPT)
    start = script.index("# --- the minimum supported OpenWrt")
    gate = script[start:script.index("# ------------------------------------------------------------------ 1. keepalive FIRST")]
    assert gate.rstrip().endswith("fi")
    stubs = (
        "gate_pass() { printf 'PASS\\t%s\\t%s\\n' \"$1\" \"$2\"; }\n"
        "gate_fail() { printf 'FAIL\\t%s\\t%s\\n' \"$1\" \"$2\"; }\n"
    )
    program = stubs + function + '\nrel_ver="$REL_VER"\n' + gate
    done = subprocess.run(
        ["sh", "-c", program, "openwrt-minimum-gate"],
        capture_output=True, text=True, timeout=30,
        env={"REL_VER": rel_ver, "PATH": os.environ.get("PATH", ""), om.ALLOW_UNSUPPORTED_ENV: override},
    )
    return done.returncode, done.stdout, done.stderr


def test_the_shell_gate_passes_a_router_at_the_minimum():
    rc, out, err = _shell_gate("25.12.7")
    assert (rc, out, err) == (0, "PASS\topenwrt_minimum\tOpenWrt 25.12.7 is at or above the minimum 25.12.7\n", "")


@pytest.mark.parametrize(
    ("release", "reason"),
    [
        ("24.10.1", f"OpenWrt 24.10.1 is below the minimum supported release 25.12.7 {RULING}."),
        ("25.12.6", f"OpenWrt 25.12.6 is below the minimum supported release 25.12.7 {RULING}."),
        ("", "OpenWrt version '' names no stable release, so it cannot be shown to be at least the minimum "
         "supported release 25.12.7."),
        ("SNAPSHOT", "OpenWrt version 'SNAPSHOT' names no stable release, so it cannot be shown to be at least "
         "the minimum supported release 25.12.7."),
        ("25.12.7-rc1", "OpenWrt version '25.12.7-rc1' names no stable release, so it cannot be shown to be at "
         "least the minimum supported release 25.12.7."),
    ],
)
def test_the_shell_gate_refuses_a_router_below_the_minimum(release, reason):
    rc, out, err = _shell_gate(release)
    sentence = f"{reason} {TAIL}"
    assert rc == 11
    assert out == f"FAIL\topenwrt_minimum\t{sentence}\nREFUSED(11): {sentence}\n"
    assert err == f"REFUSED(11): {sentence}\n"
    assert om.reason_text(release) == reason  # the Python rule says the same


@pytest.mark.parametrize("release", ["24.10.1", "SNAPSHOT"])
def test_the_shell_gate_override_passes_and_warns(release):
    rc, out, err = _shell_gate(release, override="1")
    assert rc == 0
    assert out.startswith("PASS\topenwrt_minimum\tWARNING: PRTA_ALLOW_UNSUPPORTED_OPENWRT=1 is set: proceeding anyway. ")
    assert out.startswith(f"PASS\topenwrt_minimum\t{om.evaluate(release, env=ENV).verdict}\n")
    assert err.startswith("WARNING: PRTA_ALLOW_UNSUPPORTED_OPENWRT=1 is set: proceeding anyway. ")


@pytest.mark.parametrize("value", ["true", "yes", "1 ", "2", ""])
def test_the_shell_gate_override_is_exactly_1(value):
    assert _shell_gate("24.10.1", override=value)[0] == 11


# ---------------------------------------------------------------------------
# the Node copy — scripts/lib/openwrt-minimum.mjs, held to the same tables
# ---------------------------------------------------------------------------


def _node(program: str, *args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["node", "--input-type=module", "-e", program, *args],
        capture_output=True, text=True, timeout=60,
        env={**os.environ, om.ALLOW_UNSUPPORTED_ENV: "", **(env or {})},
    )


def test_the_node_copy_agrees_with_python_case_for_case():
    if shutil.which("node") is None:
        pytest.skip("node is not on PATH")
    program = f"""
import {{ openwrtStanding, imageVersion, evaluate, imageStanding }} from '{NODE_LIB.as_uri()}';
const [versions, images] = process.argv.slice(1).map(JSON.parse);
const out = {{
  standing: versions.map((v) => openwrtStanding(v)),
  image: images.map((v) => imageVersion(v)),
  older: evaluate('24.10.2', {{ device: 'unit alpha', env: {{}} }}).verdict,
  none: evaluate('SNAPSHOT', {{ device: 'unit alpha', env: {{}} }}).verdict,
  imageOlder: imageStanding('openwrt-24.10.1-x-squashfs-sysupgrade.bin', {{ env: {{}} }}).verdict,
  imageNone: imageStanding('openwrt-20251226-x.bin', {{ env: {{}} }}).verdict,
  override: evaluate('24.10.2', {{ device: 'unit alpha', env: {{ PRTA_ALLOW_UNSUPPORTED_OPENWRT: '1' }} }}).verdict,
  overrideNo: evaluate('24.10.2', {{ device: 'unit alpha', env: {{ PRTA_ALLOW_UNSUPPORTED_OPENWRT: 'true' }} }}).supported,
}};
process.stdout.write(JSON.stringify(out));
"""
    # "   " would collapse through argv: both copies judge it exactly as ""
    versions = json.dumps([version for version, _ in STANDING_CASES if version.strip()])
    images = json.dumps([filename for filename, _ in IMAGE_CASES])
    done = _node(program, versions, images)
    assert done.returncode == 0, done.stderr
    got = json.loads(done.stdout)
    assert got["standing"] == [expected for version, expected in STANDING_CASES if version.strip()]
    assert got["image"] == [expected for _, expected in IMAGE_CASES]
    assert got["older"] == om.evaluate("24.10.2", device="unit alpha", env={}).verdict
    assert got["none"] == om.evaluate("SNAPSHOT", device="unit alpha", env={}).verdict
    assert got["override"] == om.evaluate("24.10.2", device="unit alpha", env=ENV).verdict
    assert got["imageOlder"] == om.image_standing("openwrt-24.10.1-x-squashfs-sysupgrade.bin", env={}).verdict
    assert got["imageNone"] == om.image_standing("openwrt-20251226-x.bin", env={}).verdict
    assert got["overrideNo"] is False


def test_the_node_copy_throws_the_refusal_and_warns_under_the_override():
    if shutil.which("node") is None:
        pytest.skip("node is not on PATH")
    lib = NODE_LIB.as_uri()
    refused = _node(f"import {{ requireSupportedImage }} from '{lib}'; requireSupportedImage('openwrt-25.12.0-x.bin');")
    assert refused.returncode != 0
    assert om.image_standing("openwrt-25.12.0-x.bin", env={}).verdict in refused.stderr
    warned = _node(
        f"import {{ requireSupportedImage }} from '{lib}'; requireSupportedImage('openwrt-25.12.0-x.bin'); "
        "process.stdout.write('PROCEEDED');",
        env={om.ALLOW_UNSUPPORTED_ENV: "1"},
    )
    assert (warned.returncode, warned.stdout) == (0, "PROCEEDED")
    assert om.image_standing("openwrt-25.12.0-x.bin", env=ENV).verdict in warned.stderr
