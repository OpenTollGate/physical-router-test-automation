"""tests/unit/test_provision.py — the provision.v1 deploy layer's logic.

The always-on unit tier: the ledger wait, the artifact specs, the init
templating. The full VM e2e (a real backend deployed through a real
envelope to a QEMU OpenWrt DUT) is the integration tier, gated on
qemu/CONWRT_BIN availability.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from lib import provision


def test_content_address_is_sha256(tmp_path: Path) -> None:
    f = tmp_path / "backend"
    f.write_bytes(b"tollgate-bytes")
    import hashlib
    assert provision.content_address(f) == hashlib.sha256(b"tollgate-bytes").hexdigest()


def test_wait_for_ack_passes_only_a_green_epoch(tmp_path: Path) -> None:
    store = tmp_path / "store"
    (store / "acks").mkdir(parents=True)
    ack = tmp_path / "acks-b4.json"
    ack.write_text(json.dumps({
        "device": "b42d562538 93".replace(" ", ""),  # mac12
        "epoch": 3,
        "applied": True,
        "deadman_cancelled": True,
        "checks": [{"description": "the artifact", "pass": True}],
    }))
    (store / "acks" / "b42d56253893.json").write_text(ack.read_text())
    got = provision.wait_for_ack(store, "b4:2d:56:25:38:93", 3, timeout=5)
    assert got["epoch"] == 3


def test_wait_for_ack_refuses_a_red_ack(tmp_path: Path) -> None:
    store = tmp_path / "store" / "acks"
    store.mkdir(parents=True)
    (store / "b42d56253893.json").write_text(json.dumps({
        "device": "b42d56253893",
        "epoch": 3,
        "applied": True,
        "deadman_cancelled": True,
        "checks": [
            {"description": "the artifact", "pass": False},
        ],
    }))
    with pytest.raises(RuntimeError, match="NOT converged.*the artifact"):
        provision.wait_for_ack(tmp_path / "store", "b42d56253893", 3, timeout=5)


def test_wait_for_ack_refuses_an_unconfirmed_deadman(tmp_path: Path) -> None:
    store = tmp_path / "store" / "acks"
    store.mkdir(parents=True)
    (store / "b42d56253893.json").write_text(json.dumps({
        "device": "b42d56253893",
        "epoch": 3,
        "applied": True,
        "deadman_cancelled": False,  # a pending revert
        "checks": [{"description": "ok", "pass": True}],
    }))
    with pytest.raises(RuntimeError, match="deadman_cancelled=False"):
        provision.wait_for_ack(tmp_path / "store", "b42d56253893", 3, timeout=5)


def test_wait_for_ack_times_out_on_silence(tmp_path: Path) -> None:
    (tmp_path / "store").mkdir()
    with pytest.raises(RuntimeError, match="no ack for epoch 9"):
        provision.wait_for_ack(tmp_path / "store", "b42d56253893", 9, timeout=2)


def test_the_init_pins_the_endpoints() -> None:
    text = provision._DEFAULT_INIT
    out = text.replace("@SERVER@", "10.0.2.2:18080").replace("@MAC@", "b42d56253893") \
              .replace("{interval}", "12")
    assert "--server 10.0.2.2:18080" in out
    assert "--device-mac b42d56253893" in out
    assert "--interval 12" in out
    assert "@SERVER@" not in out and "@MAC@" not in out and "{interval}" not in out
