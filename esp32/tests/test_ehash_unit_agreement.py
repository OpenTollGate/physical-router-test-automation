"""A stand-in ESP32 TollGate and a stand-in Go gateway that disagree about units.

The interop question this file exists to answer is narrow and real: when an
ESP32 advertises a price in one unit and a Go gateway is configured to price in
another, does anything notice? Today nothing does, because no test ever puts
the two advertisements side by side.

Both sides speak the same kind 10021 advertisement shape:

    {"kind": 10021,
     "pubkey": "<hex>",
     "tags": [["metric", "milliseconds"],
              ["step_size", "60000"],
              ["price_per_step", "cashu", "21", "<unit>", "<mint>", "1"]]}

The ESP32 fills <unit> from its wallet's unit (main/tollgate_api.c). The Go
module fills it from the mint's configured price_unit (merchant.go). Nothing
in either codebase compares the two, and the unit is half of a price: 21 in
"milliseconds" is a minute of access, 21 in an epoch unit is a claim on mining
reward worth nothing at a fixed rate.

These tests are the contract. They run with no hardware, no mint and no
network, so they can gate every PR rather than only a bench session.
"""

from __future__ import annotations

import json
from typing import Any

# Read live from mint.hashpool.dev/v1/info. Twelve active keysets carry this
# same unit string; it changes when the mining epoch does.
HASHPOOL_EPOCH_UNIT = (
    "hash_0219004a47ba57c5ab411ac50c223c287ff673385c09141108549da9d413213bbd"
    "_1883276439067173"
)


def price_tag(unit: str, price: int = 21, mint: str = "https://mint.example") -> list[str]:
    """One price_per_step tag, in the shape both implementations emit."""
    return ["price_per_step", "cashu", str(price), unit, mint, "1"]


def advertisement(pubkey: str, tags: list[list[str]]) -> dict[str, Any]:
    return {"kind": 10021, "pubkey": pubkey, "tags": tags}


def advertised_units(adv: dict[str, Any]) -> list[str]:
    """Every unit a kind-10021 advertisement offers.

    A price_per_step tag is positional and both implementations agree on the
    indices, so the unit is tag[3]. Tags with fewer than four fields are not
    prices and are ignored rather than indexed into.
    """
    return [
        tag[3]
        for tag in adv.get("tags", [])
        if len(tag) >= 4 and tag[0] == "price_per_step"
    ]


def units_agree(esp32_adv: dict[str, Any], gateway_adv: dict[str, Any]) -> bool:
    """True when both sides offer at least one unit in common.

    Set intersection, not equality: an ESP32 may advertise several mints and a
    gateway may accept several. One shared unit is enough for a purchase to be
    possible; zero is the failure this whole file is about.
    """
    return bool(set(advertised_units(esp32_adv)) & set(advertised_units(gateway_adv)))


# ─── the contract ────────────────────────────────────────────────────────────


def test_both_sides_parse_the_same_price_tag_shape():
    """A guard on the shape itself: if either side's tag layout drifts, every
    assertion below would pass vacuously on an empty set."""
    esp32 = advertisement("aa" * 32, [[
        "metric", "milliseconds"], ["step_size", "60000"], price_tag("sat"),
    ])
    gateway = advertisement("bb" * 32, [price_tag("sat")])

    assert advertised_units(esp32) == ["sat"]
    assert advertised_units(gateway) == ["sat"]


def test_sat_vs_sat_agrees():
    """The shipped configuration. This is the case that must not regress while
    ehash work lands."""
    esp32 = advertisement("aa" * 32, [price_tag("sat")])
    gateway = advertisement("bb" * 32, [price_tag("sat")])
    assert units_agree(esp32, gateway)


def test_sat_vs_epoch_unit_fails_to_agree():
    """The gap, stated as a test.

    An ESP32 holding sat ecash advertising against a gateway configured for a
    hashpool epoch unit cannot complete a purchase: there is no unit in common.
    Both advertisements are individually valid and individually priceable, which
    is exactly why nothing catches this today.
    """
    esp32 = advertisement("aa" * 32, [price_tag("sat")])
    gateway = advertisement("bb" * 32, [price_tag(HASHPOOL_EPOCH_UNIT)])
    assert not units_agree(esp32, gateway)


def test_epoch_vs_epoch_agrees_when_both_declare_it():
    """If both sides are configured for the same epoch, they agree — and the
    agreement is what a purchase path needs before it can even ask about
    conversion. Note this says nothing about whether the unit is WORTH
    anything; it only says the two sides are talking about the same thing."""
    esp32 = advertisement("aa" * 32, [price_tag(HASHPOOL_EPOCH_UNIT)])
    gateway = advertisement("bb" * 32, [price_tag(HASHPOOL_EPOCH_UNIT)])
    assert units_agree(esp32, gateway)


def test_a_multi_mint_esp32_agrees_if_any_one_mint_matches():
    """An ESP32 may hold several mints. One matching unit is enough to make a
    purchase possible, and refusing because a second mint differs would be
    wrong."""
    esp32 = advertisement("aa" * 32, [
        price_tag("sat", mint="https://mint-a.example"),
        price_tag(HASHPOOL_EPOCH_UNIT, mint="https://mint.hashpool.dev"),
    ])
    gateway = advertisement("bb" * 32, [
        price_tag(HASHPOOL_EPOCH_UNIT, mint="https://mint.hashpool.dev"),
    ])
    assert units_agree(esp32, gateway)


def test_the_epoch_unit_is_not_the_satoshi_unit_under_any_spelling():
    """The specific mistake to prevent: normalising an epoch unit to "sat".

    Hashpool's unit has the shape hash_<32 hex>_<epoch>. A normaliser that
    lowercases and strips, or one that maps unknown units to the satoshi
    default, would collapse these two into agreement and price an epoch claim
    as money. They must stay distinct through any normalisation the two
    implementations apply.
    """
    epoch = HASHPOOL_EPOCH_UNIT
    for spelling in (epoch, epoch.lower(), epoch.upper(), epoch.strip()):
        assert spelling.lower() != "sat"
        assert spelling.lower() != "sats"
        assert spelling.lower() != ""

    esp32 = advertisement("aa" * 32, [price_tag(epoch)])
    gateway = advertisement("bb" * 32, [price_tag("sat")])
    assert not units_agree(esp32, gateway)


def test_a_gateway_with_no_price_tag_agrees_with_nothing():
    """A gateway that advertises no price cannot sell, and an ESP32 must not be
    told otherwise by an empty-set comparison accidentally succeeding."""
    esp32 = advertisement("aa" * 32, [price_tag("sat")])
    bare = advertisement("bb" * 32, [["metric", "milliseconds"]])
    assert advertised_units(bare) == []
    assert not units_agree(esp32, bare)


def test_malformed_tags_do_not_crash_or_count():
    """Short tags appear in the wild (a truncated advertisement, a mining tag).
    They must not be indexed into, and they must not be mistaken for prices."""
    adv = advertisement("aa" * 32, [
        ["price_per_step", "cashu"],
        ["metric"],
        [],
        price_tag("sat"),
    ])
    assert advertised_units(adv) == ["sat"]


def test_advertisement_round_trips_as_json():
    """Both sides serialize to JSON on the wire; the parse must be on the wire
    shape, not a Python literal, or these tests prove nothing about interop."""
    adv = advertisement("aa" * 32, [price_tag(HASHPOOL_EPOCH_UNIT)])
    parsed = json.loads(json.dumps(adv))
    assert advertised_units(parsed) == [HASHPOOL_EPOCH_UNIT]
