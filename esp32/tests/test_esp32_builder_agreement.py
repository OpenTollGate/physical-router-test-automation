"""Unit agreement pinned against the gateway's real advertisement AND the ESP32's real builder.

Two lanes exist for this and they answer different questions.

`test_ehash_unit_agreement.py` proves the contract — two advertisements either
share a unit or they do not — using Python dicts. Fast, dependency-free, and
blind to either implementation changing shape.

`test_gateway_advertisement_fixtures.py` reads the advertisement the Go gateway
ACTUALLY serializes, from the golden fixtures committed in
`tollgate-module-basic-go/src/merchant/testdata/`.

This file closes the last gap: it compiles and runs the ESP32's real
`tollgate_core_advertisement_price_tag` from `components/tollgate_core/` and
feeds its output to the same comparison. Nothing here is a transcription any
more — the C on one side and the gateway's serialized bytes on the other.

That mattered. The first version of this lane compared a hand-written Python
copy of `api_get_discovery`'s tag against a hand-written gateway tag, which
could only ever confirm that two copies of the same assumption agreed. The
extraction in tollgate-esp32 PR #2 (commit 2db87b4) is what makes this possible.

Skips honestly when it cannot find a checkout to compile. A lane that passes
because it silently found nothing is worse than one that does not exist.

Run without hardware, a mint or a network.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

import pytest

def _esp32_root() -> Path:
    import os

    root = os.environ.get("TOLLGATE_ESP32_ROOT", "")
    if not root:
        pytest.skip("TOLLGATE_ESP32_ROOT is not set; cannot compile the ESP32 builder")
    path = Path(root)
    src = path / "components" / "tollgate_core" / "src" / "tollgate_core_advertisement.c"
    if not src.is_file():
        pytest.skip(f"ESP32 advertisement builder not found at {src}")
    return path


def _module_root() -> Path:
    import os

    root = os.environ.get("TOLLGATE_MODULE_ROOT", "")
    if not root:
        pytest.skip("TOLLGATE_MODULE_ROOT is not set; cannot read the gateway fixtures")
    path = Path(root) / "src" / "merchant" / "testdata"
    if not path.is_dir():
        pytest.skip(f"gateway fixtures not found at {path}")
    return path.parent.parent.parent


def _golden(name: str) -> dict[str, Any]:
    path = _module_root() / "src" / "merchant" / "testdata" / name
    if not path.is_file():
        pytest.skip(f"golden fixture not found at {path}")
    return json.loads(path.read_text())


# A tiny C driver. It calls the shipped builder and prints one tag per line so
# the assertions below can parse real output rather than reconstruct it.
_DRIVER = r"""
#include <stdio.h>
#include "tollgate_core_advertisement.h"

static void emit(uint64_t price, const char *unit, const char *mint) {
    char buf[1024];
    if (tollgate_core_advertisement_price_tag(buf, sizeof(buf), price, unit, mint, 1) > 0) {
        printf("%s\n", buf);
    } else {
        printf("ERROR\n");
    }
}

int main(void) {
    emit(21, "sat", "https://mint.example");
    emit(21, "hash_0219004a47ba57c5ab411ac50c223c287ff673385c09141108549da9d413213bbd_1883276439067173",
         "https://mint.hashpool.dev");
    return 0;
}
"""


@pytest.fixture(scope="module")
def esp32_tags() -> list[list[str]]:
    """Compile the ESP32's real builder and return the tags it emits."""
    root = _esp32_root()
    src_dir = root / "components" / "tollgate_core" / "src"

    cc = shutil.which("gcc")
    if cc is None:
        pytest.skip("gcc is not available to compile the ESP32 builder")

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        driver = tmp_path / "driver.c"
        driver.write_text(_DRIVER)

        binary = tmp_path / "driver"
        result = subprocess.run(
            [cc, "-std=gnu17", "-O0", "-DTEST_HOST",
             "-I", str(src_dir),
             str(driver), str(src_dir / "tollgate_core_advertisement.c"),
             "-o", str(binary)],
            capture_output=True, text=True,
        )
        if result.returncode != 0:
            pytest.fail(
                "the ESP32 advertisement builder did not compile standalone:\n"
                f"{result.stderr}"
            )

        run = subprocess.run([str(binary)], capture_output=True, text=True)
        if run.returncode != 0:
            pytest.fail(f"the ESP32 builder failed at runtime:\n{run.stderr}")

    tags: list[list[str]] = []
    for line in run.stdout.splitlines():
        if not line.startswith("["):
            pytest.fail(f"builder emitted something that is not a tag: {line!r}")
        tags.append(json.loads(line))
    assert len(tags) == 2, f"expected two tags from the driver, got {tags}"
    return tags


def test_esp32_builder_emits_the_documented_tag_shape(esp32_tags):
    """Six fields, unit at index 3 — the position the Go gateway and every
    client reads. Counted on the real output, not assumed."""
    sat = esp32_tags[0]
    assert len(sat) == 6, f"tag must have 6 fields, got {len(sat)}: {sat}"
    assert sat[0] == "price_per_step"
    assert sat[1] == "cashu"
    # JSON strings, not numbers: the gateway emits "21" and the firmware this
    # replaced called cJSON_CreateString. This assertion is what caught the
    # builder emitting 21 unquoted -- a break that parses fine and silently
    # stops matching for any client comparing tag fields as strings.
    assert sat[2] == "21", f"price must be a JSON string, got {sat[2]!r}"
    assert sat[5] == "1", f"min_steps must be a JSON string, got {sat[5]!r}"
    assert sat[3] == "sat"
    assert sat[5] == "1"


def test_esp32_builder_emits_the_epoch_unit_verbatim(esp32_tags):
    """The case the lane exists for: an opaque per-epoch unit must survive the
    ESP32's own builder unchanged."""
    epoch = (
        "hash_0219004a47ba57c5ab411ac50c223c287ff673385c09141108549da9d413213bbd"
        "_1883276439067173"
    )
    tag = esp32_tags[1]
    assert tag[3] == epoch, f"epoch unit did not survive: {tag[3]!r}"
    assert tag[3] != "sat"


def test_real_esp32_tag_and_real_gateway_tag_agree_on_hashpool(esp32_tags):
    """The gateway's serialized advertisement and the ESP32's compiled builder
    must offer the same unit, or a purchase cannot complete."""
    gateway = _golden("golden-advertisement-hashpool.json")
    gateway_units = {
        t[3] for t in gateway.get("tags", []) if len(t) >= 4 and t[0] == "price_per_step"
    }

    esp32_units = {tag[3] for tag in esp32_tags if len(tag) >= 4}

    shared = gateway_units & esp32_units
    assert shared, (
        f"no unit in common.\n  gateway={sorted(gateway_units)}\n  esp32={sorted(esp32_units)}\n"
        "Both sides are real output now, so this is a genuine interop failure."
    )


def test_real_esp32_epoch_and_real_gateway_sat_share_nothing(esp32_tags):
    """The original defect, with neither side transcribed."""
    gateway = _golden("golden-advertisement-sat.json")
    gateway_units = {
        t[3] for t in gateway.get("tags", []) if len(t) >= 4 and t[0] == "price_per_step"
    }
    epoch_tag = esp32_tags[1]
    assert not (gateway_units & {epoch_tag[3]})
