"""lib/provision.py — provision.v1 deploy for TollGate backends (docs/tollgate-provision.md).

Replaces the ``scp`` + ``apk add --allow-untrusted`` hop chain in
``lib/venue.py`` with the encrypted desired-state channel: the backend
build becomes a content-addressed ARTIFACT, the DUT's state a
``profile.v1``, and the deployment gate is the DUT's own convergence
(ack ledger + ``conwrt profile check``) — the tiers only start against
a PROVEN backend state.

Requires a conwrt binary with the ``provision`` subcommands
(``artifact`` + ``--artifact`` on ``envelope``; conwrt PR #1378) and a
DUT running provisiond (the adoption helper below installs it once).
"""
from __future__ import annotations

import hashlib
import json
import os
import shlex
import subprocess
import time
from pathlib import Path

from lib.venue import VenueConfig, _dut_ssh

#: The conwrt binary (env-overridable; a checkout's target/release/conwrt
#: or an installed one).
CONWRT_BIN = os.environ.get("CONWRT_BIN", "conwrt")


def _run(cmd: list[str], timeout: int = 60) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def content_address(path: str | Path) -> str:
    """The sha256 of a file — the artifact's name in the store."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def put_artifact(file: str | Path, store: str | Path) -> str:
    """``conwrt provision artifact`` — returns the sha256 reference."""
    r = _run([CONWRT_BIN, "provision", "artifact",
              "--file", str(file), "--out", str(store)])
    if r.returncode != 0:
        raise RuntimeError(f"provision artifact failed: {r.stderr.strip()}")
    return content_address(file)


def seal_envelope(
    *,
    profile: str | Path,
    store: str | Path,
    mac: str,
    model_id: str,
    fleet_salt_file: str | Path,
    signing_key_file: str | Path,
    models_dir: str | Path,
    artifacts: list[tuple[str, str, str, str]] = (),
    epoch: str = "auto",
) -> int:
    """``conwrt provision envelope`` with artifacts.

    ``artifacts``: ``(sha256, name, dest, mode)`` tuples — the artifact
    must already be in the store (:func:`put_artifact`). Returns the
    sealed epoch.
    """
    cmd = [CONWRT_BIN, "provision", "envelope",
           "--profile", str(profile),
           "--model-id", model_id,
           "--mac", mac,
           "--epoch", epoch,
           "--fleet-salt-file", str(fleet_salt_file),
           "--signing-key-file", str(signing_key_file),
           "--out", str(store),
           "--dir", str(models_dir)]
    for sha, name, dest, mode in artifacts:
        cmd += ["--artifact", f"{sha}:{name}:{dest}:{mode}"]
    r = _run(cmd, timeout=120)
    if r.returncode != 0:
        raise RuntimeError(f"provision envelope failed: {r.stderr.strip()}")
    # "sealed epoch N for <mac> ..." — parse it back for the wait gate
    for token in r.stdout.split():
        if token.isdigit():
            return int(token)
    raise RuntimeError(f"cannot parse the sealed epoch from: {r.stdout!r}")


def wait_for_ack(store: str | Path, mac12: str, epoch: int,
                 timeout: int = 180) -> dict:
    """Poll the ack ledger until the device reports the epoch complete.

    The agent polls on its own interval; this only watches the ledger
    (a plain file the serve writes). A pending revert or a failed
    check raises — the deployment gate never interprets a red ack as
    success.
    """
    mac12 = mac12.replace(":", "").lower()
    ack_path = Path(store) / "acks" / f"{mac12}.json"
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            ack = json.loads(ack_path.read_text())
        except (OSError, json.JSONDecodeError):
            time.sleep(3)
            continue
        if ack.get("epoch") == epoch:
            failed = [c for c in ack.get("checks", []) if not c.get("pass")]
            if not ack.get("applied") or failed or not ack.get("deadman_cancelled", True):
                raise RuntimeError(
                    f"epoch {epoch} applied but NOT converged: applied={ack.get('applied')} "
                    f"failed_checks={[c.get('description') for c in failed]} "
                    f"deadman_cancelled={ack.get('deadman_cancelled')}"
                )
            return ack
        time.sleep(3)
    raise RuntimeError(f"no ack for epoch {epoch} within {timeout}s — is provisiond running?")


def oracle(cfg: VenueConfig, profile: str | Path, model_id: str,
           models_dir: str | Path, timeout: int = 120) -> bool:
    """``conwrt profile check`` — the independent convergence oracle."""
    cmd = [CONWRT_BIN, "profile", "check",
           "--profile", str(profile),
           "--model-id", model_id,
           "--ip", cfg.address,
           "--dir", str(models_dir)]
    if cfg.password:
        cmd += ["--password", cfg.password]
    else:
        cmd += ["--key", os.environ.get("CONWRT_SSH_KEY", "~/.ssh/id_ed25519")]
    r = _run(cmd, timeout=timeout)
    if r.returncode != 0:
        raise RuntimeError(f"profile check (the oracle) is not green: {r.stdout}{r.stderr}")
    return True


def adopt_provisiond(
    cfg: VenueConfig,
    agent_binary: str | Path,
    server: str,
    mac: str,
    *,
    fleet_pub: str | Path,
    device_key: str | Path,
    interval: int = 15,
    init_src: str | Path | None = None,
) -> None:
    """One-time DUT prep: install provisiond (the P2 flow).

    Places the agent at /usr/bin, the procd init at
    /etc/init.d/provisiond, the keys under /etc/conwrt, writes the
    init's pinned endpoints, enables + starts the service. Idempotent —
    safe to re-run on an already-adopted DUT. Every piece ships as a
    FILE through the venue host (the same two-hop scp the legacy
    deploy used); nothing is interpreted through nested ssh quoting.
    """
    import tempfile
    agent_binary = Path(agent_binary).resolve()
    mac12 = mac.replace(":", "").lower()
    init_text = (
        Path(init_src).read_text() if init_src else _DEFAULT_INIT
    )
    init_text = (
        init_text
        .replace("@SERVER@", server)
        .replace("@MAC@", mac12)
        .replace("{interval}", str(interval))
    )
    with tempfile.TemporaryDirectory(prefix="prta-provision-") as tmp:
        init_file = Path(tmp) / "provisiond"
        init_file.write_text(init_text)
        _dut_ssh(cfg, "mkdir -p /etc/conwrt /usr/bin")
        for src, dest in (
            (agent_binary, "/usr/bin/conwrt-provision-agent"),
            (init_file, "/etc/init.d/provisiond"),
            (Path(fleet_pub).resolve(), "/etc/conwrt/fleet.pub"),
            (Path(device_key).resolve(), "/etc/conwrt/device.key"),
        ):
            subprocess.run(
                ["scp", "-q", "-O", str(src), f"{cfg.host}:~/provision-piece"],
                check=True, timeout=120,
            )
            auth = f"sshpass -p {cfg.password} " if cfg.password else ""
            subprocess.run(
                ["ssh", "-o", "BatchMode=yes", cfg.host,
                 f"{auth}scp -O -o StrictHostKeyChecking=no "
                 f"-o UserKnownHostsFile=/dev/null "
                 f"~/provision-piece root@{cfg.address}:{dest}"],
                check=True, timeout=120,
            )
        _dut_ssh(
            cfg,
            "chmod +x /etc/init.d/provisiond /usr/bin/conwrt-provision-agent; "
            "chmod 600 /etc/conwrt/device.key; "
            "/etc/init.d/provisiond enable; "
            "(/etc/init.d/provisiond restart || /etc/init.d/provisiond start)",
        )
    time.sleep(2)
    if "conwrt-provision-agent" not in _dut_ssh(cfg, "pgrep -f conwrt-provision-agent || true"):
        raise RuntimeError("provisiond did not start — check logread on the DUT")


#: The procd init baked onto the DUT (the conwrt
#: apps/conwrt-provision-agent/openwrt/provisiond.init shape, endpoints
#: pinned per adoption).
_DEFAULT_INIT = """#!/bin/sh /etc/rc.common
START=99
USE_PROCD=1
start_service() {
    procd_open_instance
    procd_set_param command /usr/bin/conwrt-provision-agent \
        --server @SERVER@ --device-mac @MAC@ \
        --device-key /etc/conwrt/device.key \
        --fleet-pubkey /etc/conwrt/fleet.pub \
        --state /etc/conwrt/provision.json \
        --interval {interval}
    procd_set_param respawn
    procd_set_param respawn_threshold 3600
    procd_set_param respawn_timeout 10
    procd_set_param respawn_retry 0
    procd_set_param stdout 1
    procd_set_param stderr 1
    procd_close_instance
}
"""


def deploy_provision(
    cfg: VenueConfig,
    *,
    profile: str | Path,
    artifacts: list[tuple[str | Path, str, str, str]],
    store: str | Path,
    mac: str,
    model_id: str,
    fleet_salt_file: str | Path,
    signing_key_file: str | Path,
    models_dir: str | Path,
    timeout: int = 180,
) -> dict:
    """The full deploy: content-address → seal → wait for the ack → oracle.

    ``artifacts``: ``(local_path, name, dest, mode)`` — each is placed
    into the store and referenced by digest in the envelope. Returns
    the device's ack (the evidence record).
    """
    specs = []
    for path, name, dest, mode in artifacts:
        sha = put_artifact(path, store)
        specs.append((sha, name, dest, mode))
    epoch = seal_envelope(
        profile=profile, store=store, mac=mac, model_id=model_id,
        fleet_salt_file=fleet_salt_file, signing_key_file=signing_key_file,
        models_dir=models_dir, artifacts=specs,
    )
    ack = wait_for_ack(store, mac, epoch, timeout=timeout)
    oracle(cfg, profile, model_id, models_dir)
    return ack
