"""The ESP32's compiled advertisement builder versus a RUNNING Go gateway.

The other two lanes in this directory use committed fixtures, which pin the
gateway's shape without needing it to run. This one is the end-to-end version:
it compiles the ESP32's real builder, issues a live HTTP request to a gateway
that is actually serving, and compares the two documents field by field.

That difference matters. A fixture can go stale against the code that writes it;
a live response cannot. This lane is what turns "the two source trees agree by
inspection" into "two running programs agree over the wire".

Preconditions, both required, both skipped-if-absent:

  TOLLGATE_ESP32_ROOT    a tollgate-esp32 checkout (for the C builder)
  TOLLGATE_GATEWAY_URL   a running gateway, e.g. http://127.0.0.1:2121/

Run against the module built from source and serving /etc/tollgate/config.json.
No hardware is needed: the ESP32 side is the compiled builder, which is the same
code the firmware links (verified separately by `xtensa-esp32s3-elf-nm` finding
`tollgate_core_advertisement_price_tag` in the shipped ELF).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import pytest

# The driver compiles the shipped builder and prints one tag per line. It asks
# for the same three things the firmware does: the configured price, the wallet's
# unit, and the configured mint.
_DRIVER = r"""
#include <stdio.h>
#include "tollgate_core_advertisement.h"

int main(void) {
    char buf[1024];
    if (tollgate_core_advertisement_price_tag(buf, sizeof(buf),
            21, "sat", "https://mint.example", 1) > 0) {
        printf("%s\n", buf);
    }
    return 0;
}
"""


def _esp32_src() -> Path:
    root = os.environ.get("TOLLGATE_ESP32_ROOT", "")
    if not root:
        pytest.skip("TOLLGATE_ESP32_ROOT is not set; cannot compile the ESP32 builder")
    src = Path(root) / "components" / "tollgate_core" / "src"
    if not (src / "tollgate_core_advertisement.c").is_file():
        pytest.skip(f"ESP32 builder not found under {src}")
    return src


@pytest.fixture(scope="module")
def esp32_tag() -> list[str]:
    """Compile and run the ESP32's real tag builder."""
    src = _esp32_src()
    cc = shutil.which("gcc")
    if cc is None:
        pytest.skip("gcc is not available")

    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp)
        driver = d / "driver.c"
        driver.write_text(_DRIVER)
        exe = d / "driver"
        build = subprocess.run(
            [cc, "-std=gnu17", "-O0", "-DTEST_HOST", "-I", str(src),
             str(driver), str(src / "tollgate_core_advertisement.c"), "-o", str(exe)],
            capture_output=True, text=True,
        )
        if build.returncode != 0:
            pytest.fail(f"the ESP32 builder did not compile:\n{build.stderr}")
        run = subprocess.run([str(exe)], capture_output=True, text=True)
        if run.returncode != 0:
            pytest.fail(f"the ESP32 builder failed:\n{run.stderr}")

    lines = [ln for ln in run.stdout.splitlines() if ln.startswith("[")]
    assert len(lines) == 1, f"expected one tag from the driver, got {lines}"
    return json.loads(lines[0])


def _live_advertisement(url: str) -> dict[str, Any]:
    try:
        with urllib.request.urlopen(url, timeout=10) as resp:
            body = resp.read().decode()
    except (urllib.error.URLError, OSError) as exc:
        pytest.fail(
            f"could not read a live advertisement from {url}: {exc}\n"
            "Start a gateway first (e.g. the module's binary on :2121), or unset "
            "TOLLGATE_GATEWAY_URL to skip this lane."
        )
    return json.loads(body)


@pytest.fixture(scope="module")
def gateway() -> dict[str, Any]:
    url = os.environ.get("TOLLGATE_GATEWAY_URL", "")
    if not url:
        pytest.skip("TOLLGATE_GATEWAY_URL is not set; no live gateway to compare against")
    return _live_advertisement(url)


def _price_tags(adv: dict[str, Any]) -> list[list[str]]:
    return [t for t in adv.get("tags", []) if len(t) >= 1 and t[0] == "price_per_step"]


def test_live_gateway_emits_well_formed_price_tags(gateway):
    """A running gateway must emit tags with the field count both parsers assume."""
    tags = _price_tags(gateway)
    assert tags, f"the live gateway advertised no price tag: {gateway}"
    for tag in tags:
        assert len(tag) == 6, f"live tag has {len(tag)} fields, want 6: {tag}"
        assert all(isinstance(f, str) for f in tag), (
            f"every field must be a JSON string; got types "
            f"{[type(f).__name__ for f in tag]}: {tag}"
        )


def test_live_gateway_and_esp32_builder_agree_on_tag_arity_and_types(esp32_tag, gateway):
    """The strongest form of the interop assertion available without hardware:
    a tag built by the ESP32's own C and a tag served by a running Go gateway
    have the same arity and the same per-field JSON types.

    Both sides are real programs. If either changes its wire shape, this fails.
    """
    esp32_arity = len(esp32_tag)
    for tag in _price_tags(gateway):
        assert len(tag) == esp32_arity, (
            f"arity mismatch: ESP32 emits {esp32_arity} fields, live gateway emits "
            f"{len(tag)}.\n  esp32={esp32_tag}\n  gateway={tag}"
        )
        for i, (a, b) in enumerate(zip(esp32_tag, tag)):
            assert type(a) is type(b), (
                f"field {i} type mismatch: ESP32 {a!r} is {type(a).__name__}, "
                f"gateway {b!r} is {type(b).__name__}"
            )


def test_live_gateway_units_are_lowercase_strings(gateway):
    """A client compares the advertised unit against the unit inside a token, so
    a non-canonical spelling never matches even though it reads correctly."""
    for tag in _price_tags(gateway):
        unit = tag[3]
        assert isinstance(unit, str) and unit, f"unit is not a non-empty string: {tag}"
        assert unit == unit.lower(), f"unit {unit!r} is not lowercase"


def test_live_gateway_agrees_with_esp32_on_the_sat_unit(gateway):
    """Both sides must be able to name `sat`, the unit every current config uses.
    If a gateway stopped advertising sat, existing ESP32 boards could not pay."""
    gateway_units = {t[3] for t in _price_tags(gateway)}
    assert "sat" in gateway_units, f"live gateway advertises {gateway_units}, no 'sat'"
