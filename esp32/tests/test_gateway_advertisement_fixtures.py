"""Unit agreement pinned against the Go gateway's real advertisement, not a stand-in.

`test_ehash_unit_agreement.py` proves the *contract* — that two advertisements
either share a unit or they do not. It builds both sides as Python dicts, which
makes it fast and dependency-free, and also means it cannot notice the day the
Go gateway starts emitting a different shape: the stand-in would still emit the
old one and the tests would still pass.

This file closes that gap. It reads the advertisement the gateway ACTUALLY
produces — the golden fixtures committed in
`tollgate-module-basic-go/src/merchant/testdata/` — and compares them against
the shape the ESP32 emits from `main/tollgate_api.c` (api_get_discovery).

Two facts are established here that no test in either repository can establish
alone:

  1. the Go gateway's serialized advertisement carries the unit in the position
     and spelling the ESP32 parser reads (tag[3], lowercase, verbatim);
  2. a hashpool epoch unit survives the gateway's own canonicalisation intact.

The fixtures are the gateway's output. The ESP32 side is still a transcription of
`api_get_discovery`, because that function builds its JSON inline with cJSON and
has no host-testable builder — see the note in `esp32_advertisement()`.

Run without hardware, a mint or a network.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest

# Where the Go module's golden fixtures live. PRTA and the module are separate
# checkouts, so this is resolved from the environment rather than guessed —
# an absent variable is a skip, not a silent pass.
MODULE_ROOT = os.environ.get("TOLLGATE_MODULE_ROOT", "")

HASHPOOL_EPOCH_UNIT = (
    "hash_0219004a47ba57c5ab411ac50c223c287ff673385c09141108549da9d413213bbd"
    "_1883276439067173"
)


def _golden(name: str) -> dict[str, Any]:
    """Load a golden advertisement produced by the Go gateway."""
    if not MODULE_ROOT:
        pytest.skip(
            "TOLLGATE_MODULE_ROOT is not set; cannot read the gateway's own "
            "advertisement fixtures. Set it to a tollgate-module-basic-go checkout."
        )
    path = Path(MODULE_ROOT) / "src" / "merchant" / "testdata" / name
    if not path.is_file():
        pytest.skip(f"golden fixture not found at {path}")
    return json.loads(path.read_text())


def esp32_advertisement(units: list[str]) -> dict[str, Any]:
    """The advertisement `api_get_discovery` emits, transcribed.

    Transcribed deliberately, and honestly: `api_get_discovery` in
    `main/tollgate_api.c` builds this JSON inline with cJSON, so there is no
    function a host test can call. What this transcription pins is the SHAPE the
    ESP32 writes (six-field tag, unit at index 3, tips tag, metric/step_size) so
    the comparison against the gateway's real output is meaningful.

    It does NOT prove the ESP32 emits this. Closing that requires either
    extracting the tag builder from `api_get_discovery` into `tollgate_core`
    (which already has host tests) or an integration run against a board. Until
    then this is a shape contract, not a device assertion.
    """
    tags: list[list[str]] = [["metric", "milliseconds"], ["step_size", "60000"]]
    for unit in units:
        tags.append(["price_per_step", "cashu", "21", unit, "https://mint.example", "1"])
    tags.append(["tips", "1", "2", "5"])
    return {"kind": 10021, "pubkey": "aa" * 32, "tags": tags}


def price_tags(adv: dict[str, Any]) -> list[list[str]]:
    return [t for t in adv.get("tags", []) if len(t) >= 1 and t[0] == "price_per_step"]


def advertised_units(adv: dict[str, Any]) -> list[str]:
    return [t[3] for t in price_tags(adv) if len(t) >= 4]


# ─── the gateway's real output ───────────────────────────────────────────────


def test_gateway_sat_advertisement_parses_as_the_esp32_expects():
    """The shipped configuration, read from the gateway's own fixture."""
    gateway = _golden("golden-advertisement-sat.json")

    tags = price_tags(gateway)
    assert len(tags) == 1, f"expected one price tag, got {tags}"
    tag = tags[0]
    assert len(tag) == 6, f"price tag must have 6 fields for the ESP32 parser, got {len(tag)}: {tag}"
    assert tag[1] == "cashu", f"asset type changed: {tag[1]!r}"
    assert tag[3] == "sat", f"advertised unit is {tag[3]!r}, expected 'sat'"
    assert tag[5] == "1", f"min steps is {tag[5]!r}"


def test_gateway_hashpool_advertisement_carries_the_epoch_unit_verbatim():
    """The case the whole lane exists for: an epoch unit must survive the
    gateway's canonicalisation in full, not be normalised to 'sat' or truncated."""
    gateway = _golden("golden-advertisement-hashpool.json")

    units = advertised_units(gateway)
    assert units == [HASHPOOL_EPOCH_UNIT], (
        f"gateway advertises {units}, expected the epoch unit verbatim"
    )
    # The epoch half is the part that rotates; losing it silently makes the tag
    # look valid while pointing at an earlier mining epoch.
    assert units[0].endswith("_1883276439067173")
    assert units[0] != "sat"


def test_gateway_and_esp32_agree_on_the_hashpool_unit():
    """With a hashpool mint configured on both sides, the two advertisements
    share a unit, so a purchase is at least possible."""
    gateway = _golden("golden-advertisement-hashpool.json")
    esp32 = esp32_advertisement([HASHPOOL_EPOCH_UNIT])

    shared = set(advertised_units(gateway)) & set(advertised_units(esp32))
    assert shared == {HASHPOOL_EPOCH_UNIT}, (
        f"no unit in common: gateway={advertised_units(gateway)} "
        f"esp32={advertised_units(esp32)}"
    )


def test_gateway_sat_and_esp32_hashpool_share_nothing():
    """The original defect, stated against the gateway's real bytes: a sat
    advertisement and an epoch advertisement have no unit in common, so the
    purchase cannot complete. Nothing in either codebase reports this."""
    gateway = _golden("golden-advertisement-sat.json")
    esp32 = esp32_advertisement([HASHPOOL_EPOCH_UNIT])

    assert not (set(advertised_units(gateway)) & set(advertised_units(esp32)))


def test_gateway_units_are_lowercase_on_the_wire():
    """A client compares the advertised unit against the unit inside a token,
    and Cashu units are lowercase. A non-canonical spelling in the advertisement
    looks right to a human and never matches a real token."""
    for name in ("golden-advertisement-sat.json", "golden-advertisement-hashpool.json"):
        for unit in advertised_units(_golden(name)):
            assert unit == unit.lower(), f"{name}: advertised unit {unit!r} is not lowercase"
