"""Complete package lock rejects missing, additional and changed dependencies."""

import json
from pathlib import Path

import pytest

from tollgate_test_lab.p03.package_lock import inventory, verify

pytestmark = pytest.mark.isoc_unit

LOCK = "bootstrap\tamd64\t1.0\ntransitive\tall\t2:3.0-1\n"


def test_committed_lock_hashes_and_sources_agree():
    root = Path(__file__).parents[1] / "p03"
    text = (root / "packages.lock.tsv").read_text()
    assert text.splitlines() == sorted(text.splitlines())
    locked = inventory(text)
    sources = json.loads((root / "packages.sources.json").read_text())
    assert len(sources) == len(locked) == 304
    assert {(r["name"], r["architecture"]): r["version"] for r in sources} == locked
    hashes = dict(line.split("  ", 1)[::-1]
                  for line in (root / "packages.sha256").read_text().splitlines())
    assert hashes == {r["filename"]: r["sha256"] for r in sources}
    assert all(len(value) == 64 for value in hashes.values())


def test_inventory_order_does_not_change_lock():
    verify(LOCK, "transitive\tall\t2:3.0-1\nbootstrap\tamd64\t1.0\n")


@pytest.mark.parametrize("actual", [
    "bootstrap\tamd64\t1.0\n",
    LOCK + "unlocked\tamd64\t1\n",
    LOCK.replace("2:3.0-1", "2:3.0-2"),
    LOCK.replace("amd64", "arm64"),
])
def test_verify_rejects_drift(actual):
    with pytest.raises(ValueError, match="package lock drift"):
        verify(LOCK, actual)


@pytest.mark.parametrize("text", ["", "broken", "a\tall\t\n", LOCK + LOCK])
def test_inventory_rejects_malformed_or_duplicate_entries(text):
    with pytest.raises(ValueError):
        inventory(text)
