"""Offline delivery contract for the public dependency-recovery instructions."""

from pathlib import Path
import subprocess

import pytest

pytestmark = pytest.mark.isoc_unit
ROOT = Path(__file__).parents[1]


def test_recovery_script_is_valid_posix_shell():
    subprocess.run(["sh", "-n", str(ROOT / "p03/recover-packages.sh")],
                   check=True, timeout=5)


def test_recovery_contract_keeps_authentication_and_exact_lock():
    script = (ROOT / "p03/recover-packages.sh").read_text()
    assert "signed-by=/usr/share/keyrings/taler-systems.gpg" in script
    assert "Signed-By: /usr/share/keyrings/debian-archive-keyring.pgp" in script
    assert "Check-Valid-Until: no" in script
    assert "sha256sum -c /lock/packages.sha256" in script
    assert '/lock/packages.lock.tsv |' in script
    assert "xargs apt-get" in script
    assert "--allow-unauthenticated" not in script
    assert "trusted=yes" not in script
    assert "--insecure" not in script


def test_public_reconstruction_does_not_require_private_bundle():
    readme = (ROOT / "README.md").read_text()
    assert "timeout 840 sh /lock/recover-packages.sh" in readme
    assert '--build-context packages="$PWD/results/dependency-recovery/debs"' in readme
    assert "not** an\nindependently obtainable dependency source" in readme
    assert "NoDNS is deferred" in readme
    assert "/home/" not in readme
    assert ".opencode/plan" not in readme
