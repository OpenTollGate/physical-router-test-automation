"""Contract tests for scripts/deploy-portal.sh.

The script moves files onto a router, so the parts worth pinning are the ones
that decide WHETHER it may touch anything at all, and the ones that decide what
it refuses as input. Everything below runs without a router.
"""

import os
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "deploy-portal.sh"


def run(*args, env=None, cwd=None):
    e = dict(os.environ)
    e.pop("ROUTER_IP", None)
    e.pop("TOLLGATE_SSH_KEY", None)
    e.update(env or {})
    return subprocess.run(
        ["bash", str(SCRIPT), *args],
        capture_output=True, text=True, timeout=60, env=e, cwd=cwd or REPO,
    )


@pytest.fixture()
def portal(tmp_path):
    d = tmp_path / "portal"
    d.mkdir()
    (d / "splash.html").write_text("<html></html>")
    (d / "assets").mkdir()
    (d / "assets" / "app-abc.js").write_text("//")
    return d


def test_requires_build_dir():
    r = run("--router", "192.0.2.1")
    assert r.returncode == 2
    assert "--build-dir is required" in r.stderr


def test_requires_router(portal):
    r = run("--build-dir", str(portal))
    assert r.returncode == 2
    assert "router" in r.stderr


def test_rejects_missing_build_dir(tmp_path):
    r = run("--build-dir", str(tmp_path / "nope"), "--router", "192.0.2.1")
    assert r.returncode == 2
    assert "build directory not found" in r.stderr


def test_rejects_a_directory_that_is_not_a_built_portal(tmp_path):
    """No splash.html means this is not a portal build — refuse before uploading."""
    empty = tmp_path / "empty"
    empty.mkdir()
    r = run("--build-dir", str(empty), "--router", "192.0.2.1")
    assert r.returncode == 2
    assert "no splash.html" in r.stderr


def test_rejects_non_numeric_port(portal):
    r = run("--build-dir", str(portal), "--router", "192.0.2.1", "--port", "abc")
    assert r.returncode == 2
    assert "numeric" in r.stderr


def test_rejects_unknown_argument(portal):
    r = run("--build-dir", str(portal), "--router", "192.0.2.1", "--force")
    assert r.returncode == 2
    assert "unknown argument" in r.stderr


def test_dry_run_lists_the_payload_and_touches_no_network(portal):
    r = run(
        "--build-dir", str(portal), "--router", "192.0.2.1", "--dry-run",
        env={"TOLLGATE_ALLOW_UNLOCKED": "1"},
    )
    assert r.returncode == 0, r.stderr
    assert "splash.html" in r.stdout
    assert "no connection was made" in r.stdout
    # A real run would have probed first; the dry run must not.
    assert "probing" not in r.stdout


def test_refuses_a_protected_device(portal):
    """The fail-closed list, not the inventory, decides this."""
    protected = REPO / "config" / "protected_devices.yaml"
    if "192.168.50.1" not in protected.read_text():
        pytest.skip("protected_devices.yaml no longer lists 192.168.50.1")
    r = run(
        "--build-dir", str(portal), "--router", "192.168.50.1",
        env={"TOLLGATE_ALLOW_UNLOCKED": "1"},
    )
    assert r.returncode == 3, r.stdout + r.stderr
    assert "protected" in r.stderr.lower()
    # Nothing may follow a refusal.
    assert "probing" not in r.stdout
