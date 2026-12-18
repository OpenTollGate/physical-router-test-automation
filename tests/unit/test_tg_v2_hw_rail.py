"""Static guards for scripts/tollgate-rs-hw-rail — the tollgate-rs hardware rail and its 8-hour session runner.

Nothing here touches a node or the network. The guards keep what a stand-in rehearsal cannot catch,
or catches too late:

- every experiment (tg-v2-hw-8h-<ID>.sh) carries its BUDGET and EXPECT headers, parses, is executable,
  and ends in the library's verdict (hw8_done) or hands over to the harness that does;
- no check is a tautology: `hw8_bool NAME 1 false` passes whatever happened (it hid two "not measured"
  branches until a rehearsal showed them as PASS); and a boolean row is given a status — `hw8_bool`
  reads its second argument as an exit status, so a `true`/`false` computed for it FAILs the row
  whatever happened (E16's second rehearsal showed two such rows);
- no per-unit value is committed: no RFC 1918 address, no MAC outside the locally administered
  `02:00:00` block the harness makes up — and, on a lab host (where the gitignored .env.local
  exists), none of that lab's own values or labels in any file git would take;
- the templates render: every @@NAME@@ is a TG_HW_* entry of the committed schema (.env.example), and
  every shell template parses once rendered with synthetic values (what install.py --no-env checks).
"""
from __future__ import annotations

import importlib.util
import os
import re
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
RAIL = REPO_ROOT / "scripts" / "tollgate-rs-hw-rail"
EXPERIMENT = re.compile(r"tg-v2-hw-8h-([A-Z][0-9]+)\.sh$")
# hw8_bool NAME STATUS true|false, with a LITERAL status: the name states a property, so the branch where
# it holds may record it true and the other branch may record it false — never the other way round
# (`hw8_bool NAME 1 false` passes whatever happened; it hid two "not measured" branches until a
# rehearsal showed them as PASS). A variable status may still want false (a property phrased negatively).
HW8_BOOL = re.compile(r'hw8_bool\s+(?:"[^"]*"|\S+)\s+([0-9]+)\s+(true|false)')
# the same call's second argument: what hw8_bool compares with 0, so a number or a variable — never
# `$(… && echo true || echo false)`, never the word true (both read as false: the row FAILs whatever happened)
HW8_STATUS = re.compile(r'hw8_bool\s+(?:"[^"]*"|\S+)\s+("[^"]*"|\S+)')
A_STATUS = re.compile(r'^(?:[0-9]+|\$\{?\w+\}?|\$\?)$')
RFC1918 = re.compile(r"\b(?:192\.168|10\.\d+|172\.(?:1[6-9]|2\d|3[01]))\.\d+\.\d+\b")
MAC = re.compile(r"\b(?:[0-9a-f]{2}:){5}[0-9a-f]{2}\b")
# what a rehearsal or a digest shows of a lab: the addresses of the bench leg, the controller's
# interface and coordinator, the nodes' labels
LAB_VALUES = (
    "TG_HW_GW",
    "TG_HW_CLIENT",
    "TG_HW_CONTROLLER",
    "TG_HW_NODE",
    "TG_HW_RADIO",
    "TG_HW_HOSTLEG",
    "TG_HW_COORD",
    "TG_HW_PORTAL_NAME",
    "TG_HW_NODE_NAME",
    "TG_HW_RADIO_NAME",
)
NAMES = [m.group(1) for m in (EXPERIMENT.search(p.name) for p in sorted(RAIL.glob("tg-v2-hw-8h-*.sh"))) if m]


def load_install():
    spec = importlib.util.spec_from_file_location("tg_v2_hw_rail_install", RAIL / "install.py")
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def committed_files() -> list[Path]:
    """The rail's files as git sees them: tracked or untracked-but-not-ignored."""
    listed = subprocess.run(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", "scripts/tollgate-rs-hw-rail"],
        cwd=REPO_ROOT, capture_output=True, text=True, check=False,
    )
    if listed.returncode == 0 and listed.stdout:
        return sorted(REPO_ROOT / name for name in listed.stdout.split("\0") if name)
    return sorted(p for p in RAIL.rglob("*") if p.is_file() and "__pycache__" not in p.parts and p.name != ".env.local")


def shell_scripts(install) -> Iterator[tuple[Path, str]]:
    """(file, its text rendered with synthetic values) of every shell script of the rail: the templates
    install.py renders and the selftest's own scripts."""
    values = install.check(None)
    rendered = {path: rel for path, rel in install.templates()}
    files = sorted(set(rendered) | {p for p in RAIL.rglob("*") if p.is_file() and "__pycache__" not in p.parts and p.name != ".env.local"})
    for path in files:
        try:
            text = path.read_text()
        except (UnicodeDecodeError, OSError):
            continue
        first = text.split("\n", 1)[0]
        if not first.startswith("#!") or not re.search(r"\b(ba)?sh\b", first):
            continue
        yield path, install.render(text, values, rendered.get(path, str(path.relative_to(REPO_ROOT))))


@pytest.mark.parametrize("name", NAMES)
def test_experiment_has_its_header_and_is_executable(name):
    path = RAIL / f"tg-v2-hw-8h-{name}.sh"
    text = path.read_text()
    budget = re.search(r"^# BUDGET: *([0-9]+) *$", text, re.M)
    expect = re.search(r"^# EXPECT: *exit ([0-4]) — \S", text, re.M)
    assert budget, f"{name}: no `# BUDGET: N` line (the runner's unit and deadman are sized from it)"
    assert 1 <= int(budget.group(1)) <= 120, f"{name}: budget {budget.group(1)} min is not a session step"
    assert expect, f"{name}: no `# EXPECT: exit N — …` line (what exit 0 means; the digest prints it)"
    assert os.access(path, os.X_OK), f"{path.name} is not executable"


def test_every_experiment_is_listed():
    # the registry the guards iterate: a new experiment must land in NAMES, i.e. keep the ID's form
    assert len(NAMES) >= 12


@pytest.mark.parametrize("name", NAMES)
def test_experiment_ends_in_the_librarys_verdict(name):
    text = (RAIL / f"tg-v2-hw-8h-{name}.sh").read_text()
    # the harness an experiment execs: E7/B2 → E5's, E15 → E14's soak engine
    hands_over = re.search(r"^exec .*tg-v2-hw-8h-(E5|E14)\.sh", text, re.M)
    assert "hw8_exp_init" in text or hands_over, f"{name}: hw8_exp_init sets the traps that leave a verdict"
    assert "hw8_done" in text or hands_over, f"{name}: neither hw8_done nor a hand-over to another harness"
    assert re.search(r"\bhw8_begin\b", text) or hands_over, f"{name}: hw8_begin names what it starts"


def test_no_check_is_a_tautology():
    bad = []
    for path in sorted(RAIL.glob("tg-v2-hw-8h-*.sh")):
        for lineno, line in enumerate(path.read_text().splitlines(), 1):
            for match in HW8_BOOL.finditer(line):
                if match.group(2) != "true":
                    bad.append(f"{path.name}:{lineno}: {line.strip()[:90]}")
    assert not bad, "a check whose record is not its name:\n" + "\n".join(bad)


def test_a_boolean_row_is_given_a_status():
    """hw8_bool NAME STATUS true|false turns its second argument with 0 into true. A verdict passed there
    instead of a status is never 0: the row FAILs whatever happened — the record rows of E16's second
    rehearsal (its fix is hw8_sanity with a count: the rail's own fetch, not the node, is in doubt)."""
    bad = []
    for path in sorted(RAIL.glob("tg-v2-hw-8h-*.sh")):
        for lineno, line in enumerate(path.read_text().splitlines(), 1):
            for match in HW8_STATUS.finditer(line):
                if not A_STATUS.match(match.group(1).strip('"')):
                    bad.append(f"{path.name}:{lineno}: {match.group(1)[:60]}")
    assert not bad, "hw8_bool's second argument is not a status:\n" + "\n".join(bad)


def test_shell_scripts_parse_once_rendered():
    install = load_install()
    bad = []
    for path, text in shell_scripts(install):
        shell = "bash" if "bash" in text.split("\n", 1)[0] else "sh"
        parsed = subprocess.run([shell, "-n"], input=text, text=True, capture_output=True, check=False)
        if parsed.returncode != 0:
            bad.append(f"{path.relative_to(REPO_ROOT)}: {parsed.stderr.strip().splitlines()[-1] if parsed.stderr else 'no message'}")
    assert not bad, "\n".join(bad)


def test_python_files_compile():
    files = sorted(RAIL.glob("*.py")) + [RAIL / "selftest" / "fakesnap.py", RAIL / "assets" / "sink.py"]
    for path in files:
        compile(path.read_text(), str(path), "exec")  # SyntaxError names the file and the line


def test_placeholders_are_in_the_schema():
    install = load_install()
    schema = set(re.findall(r"^(?:# )?(TG_HW_[A-Z0-9_]+)=", (RAIL / ".env.example").read_text(), re.M))
    used = set(install.placeholders())
    assert used, "no template carries a placeholder any more"
    assert not [n for n in sorted(used) if "TG_HW_" + n not in schema], "a placeholder without a schema line in .env.example"
    assert set(install.check(None)) == used


def test_install_check_accepts_the_templates_without_a_lab():
    check = subprocess.run(
        [sys.executable, str(RAIL / "install.py"), "--check", "--no-env"], cwd=REPO_ROOT, capture_output=True, text=True, check=False
    )
    assert check.returncode == 0, check.stderr
    assert "templates" in check.stdout


def test_no_private_address_or_device_mac_is_committed():
    bad = []
    for path in committed_files():
        if path.name == ".env.local":
            bad.append(f"{path.relative_to(REPO_ROOT)}: the lab env is not ignored")
            continue
        for lineno, line in enumerate(path.read_text(errors="replace").splitlines(), 1):
            if match := RFC1918.search(line):
                bad.append(f"{path.relative_to(RAIL)}:{lineno}: {match.group(0)}")
            for match in MAC.finditer(line):
                if not match.group(0).startswith("02:"):
                    bad.append(f"{path.relative_to(RAIL)}:{lineno}: {match.group(0)}")
    assert not bad, "\n".join(bad)


@pytest.mark.skipif(not (RAIL / ".env.local").exists(), reason="no lab env on this host")
def test_the_labs_own_values_stay_in_the_ignored_env():
    install = load_install()
    env = install.load_env(RAIL / ".env.local")
    values = {key: env[key] for key in LAB_VALUES if len(env.get(key, "")) >= 4}
    assert values, "the lab env names none of the lab's values"
    bad = []
    for path in committed_files():
        text = path.read_text(errors="replace")
        bad += [f"{path.relative_to(RAIL)}: {key}" for key, value in values.items() if value in text]
    assert not bad, "\n".join(bad)


def load_lib():
    spec = importlib.util.spec_from_file_location("tg_v2_hw_rail_lib", RAIL / "tg-v2-hw-8h-lib.py")
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_meshping_reads_the_portal_and_the_controller():
    """A block of echoes as the portal's BusyBox ping prints it and as the controller's iputils prints
    it for a station (B3's path through the class): both must give their line, never nothing."""
    lib = load_lib()
    busybox = "B:1700000000 idle\n64 bytes from 192.0.2.20: icmp_seq=1 ttl=63 time=0.044 ms\n" \
              "64 bytes from 192.0.2.20: icmp_seq=2 ttl=63 time=0.135 ms\n" \
              "20 packets transmitted, 2 packets received, 90% packet loss\n"
    iputils = "B:1700000020 idle\n64 bytes from 192.0.2.20: icmp_seq=1 ttl=63 time=280.044 ms\n" \
              "64 bytes from 192.0.2.20: icmp_seq=2 ttl=63 time=300.135 ms\n" \
              "20 packets transmitted, 2 received, 90% packet loss, time 19496ms\nrtt min/avg/max/mdev = 280.044/290.089/300.135/10.045 ms\n"
    # the quantile is the reply at int(q x n): with two replies every quantile is the second
    want = [("1700000000 idle", 20, 2, 90.0, 0.135, 0.135, 0.135), ("1700000020 idle", 20, 2, 90.0, 300.135, 300.135, 300.135)]
    assert lib.meshping(busybox + iputils) == want
    lost = lib.meshping("B:1700000040 lost\n20 packets transmitted, 0 received, 100% packet loss\n")
    assert lost[0][:4] == ("1700000040 lost", 20, 0, 100.0)


def load_an(name: str):
    spec = importlib.util.spec_from_file_location(f"tg_v2_hw_rail_{name}", RAIL / f"tg-v2-hw-8h-{name}.py")
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_e14_lapse_is_a_stall_within_a_flow():
    """E14's analyzer reads the gateway's line per peer and second as the 12-16 census did, and tells a
    stall from what only looks like one: a download's last second is logged at the floor, and so are a
    payer's seconds away and a fresh payer's first ones. Counted as lapses, B2's rhythm alone would
    fail E15's floor threshold on a perfect gateway."""
    an = load_an("e14-an")
    want, full = 3125000, (3125000, 2832036)

    def run(*seconds, step=1.0):
        ts = [float(i * step) for i in range(len(seconds))]
        return an.lapses(ts, [s for s, _u in seconds], [u for _s, u in seconds], want)

    # the wire soak's own shapes: a stall the flow goes on after (twice), a download that completes
    assert run(full, full, (4096, 2068976), (4096, 3000), (3125000, 77532), full) == ([(2, 2)], 0)
    assert run(full, (4096, 2831984), (4096, 0), (4096, 1500), (3125000, 1432632), full) == ([(1, 3)], 0)
    assert run(full, full, (4096, 2886464), (3125000, 0), (3125000, 0)) == ([], 1)
    # a rhythm of 30 s on and 30 s off, and an idle payer: logged at the reserved rate while nothing is offered
    rhythm = [full] * 30 + [(3125000, 0)] * 30
    assert run(*(rhythm * 3)) == ([], 0)
    assert run(*([(3125000, 0)] * 50)) == ([], 0)
    # a payer that comes back: the gap ends its run, and a floor second before traffic is no stall
    assert run(full, (4096, 2831984), (3125000, 0), full, step=20.0) == ([], 1)
    assert run(*([(4096, 0)] * 5 + [(3125000, 0)] * 3)) == ([], 5)
    # a floor second with traffic waiting: a lapse wherever the flow is
    assert run((3125000, 0), (4096, 2831984), (3125000, 1432632), full) == ([(1, 1)], 0)


def test_e14_counters_ran_up_and_absences(tmp_path):
    """The gateway's byte counters are read as what they ran up to: one that starts over while the payer
    was away (E15's events) is not a decrease; and the seconds a payer was away by plan are read from
    raw/away.txt, clamped to the window."""
    an = load_an("e14-an")
    samples = [(1.0, {"b1.to_payer": 10}), (2.0, {}), (3.0, {"b1.to_payer": 25}), (4.0, {"b1.to_payer": 30}),
               (5.0, {"b1.to_payer": 5}), (6.0, {"b1.to_payer": 9})]
    assert an.ran_up(samples, "b1.to_payer") == 9
    assert an.ran_up(samples[:2], "b1.to_payer") is None
    assert an.ran_up([(1.0, {}), (2.0, {"b1.to_payer": 7})], "b1.to_payer") is None
    (tmp_path / "away.txt").write_text("r 100 130\nb3 200 230\nb1 400 500\nshort\n")
    assert an.away_seconds(tmp_path, 110.0, 300.0) == {"r": 20, "b3": 30}


def test_e14_duty_leaves_the_away_seconds_out(tmp_path):
    """A pull line's end= places its download in time. The download that straddles an away event carries
    the event's seconds — of traffic the stand-in goes on delivering, or of a download that stalled on
    the air: neither is a second of downloading while the payer is there, and that download is no
    reading of the class's rate. E15's first rehearsal read a payer away for 33 s at a duty of 1.08."""
    an = load_an("e14-an")
    assert an.away_intervals(tmp_path, 90.0, 200.0) == {}
    (tmp_path / "away.txt").write_text("r 100 130\n")
    assert an.away_intervals(tmp_path, 90.0, 200.0) == {"r": [(100.0, 130.0)]}
    assert an.away_intervals(tmp_path, 110.0, 120.0) == {"r": [(110.0, 120.0)]}
    good = "http=200 bytes={} speed_Bps=1 time={} brlan_rx=0"
    whole = [good.format(30_000_000, "30.00"), good.format(6_000_000, "30.00"), good.format(30_000_000, "30.00")]
    failed = "http=000 bytes=0 speed_Bps=0 time=0.00 brlan_rx=0"
    ends = ["89", "129", "189", "195"]  # the second download ran from second 99 to 129: 29 of them inside the event
    out: dict[str, object] = {}
    table, want = [("r", "pub", "192.0.2.1", "radio")], {"r": 1_250_000}

    def numbers(log: str) -> dict[str, object]:
        out.clear()
        (tmp_path / "pull-r.log").write_text(log)
        an.pull_numbers(out, tmp_path, table, want, 90.0, 200.0)
        return dict(out)

    stamped = numbers("".join(f"{line} end={end}\n" for line, end in zip(whole + [failed], ends, strict=True)))
    keys = ("r_pulls", "r_pull_failed", "r_received_B", "r_pull_s", "r_away_s", "r_away_in_pulls_s", "r_duty", "r_rate_Bps",
            "r_rate_over_class", "r_pull_rate_over_class_min", "r_pull_rate_over_class_median")
    assert {key: stamped[key] for key in keys} == {
        "r_pulls": 4, "r_pull_failed": 1, "r_received_B": 66_000_000, "r_pull_s": 90.0, "r_away_s": 30,
        "r_away_in_pulls_s": 29.0, "r_duty": "0.7625", "r_rate_Bps": 1_000_000, "r_rate_over_class": "0.8000",
        "r_pull_rate_over_class_min": "0.8000", "r_pull_rate_over_class_median": "0.8000"}
    # without end= the log is read as it was: the event's seconds stay in the download
    plain = numbers("".join(f"{line}\n" for line in whole + [failed]))
    assert plain["r_duty"] == "1.1250" and plain["r_rate_Bps"] == 733_333 and "r_away_in_pulls_s" not in plain
    assert plain["r_pull_rate_over_class_min"] == "0.1600" and plain["r_received_B"] == stamped["r_received_B"]


def test_the_check_suite_finds_its_controllers_in_the_work_directory():
    """T0's suite reaches the gateway and the buyer through the rail's controllers beside itself (the work
    directory, TG_HW_HOME). A hard-coded /tmp/opencode would reach past a rehearsal's stand-ins — into the
    real install's controller, with the lab's own gateway address in it."""
    text = (RAIL / "tg-v2-hw-checks.sh").read_text()
    assert "R=${TG_HW_HOME:-/tmp/opencode}" in text
    assert "G=$R/tg-v2-hw-gwctl.sh" in text and "C=$R/tg-v2-hw-clctl.sh" in text
    assert "/tmp/opencode/" not in text


def test_e17_runs_the_suite_on_b1_alone():
    """E17 runs the suite from its own work directory, and only once b1's session is the gateway's only
    one: the suite reads the gateway's FIRST peer, so a second payer on the gateway would turn every
    gateway row into a reading of someone else."""
    text = (RAIL / "tg-v2-hw-8h-E17.sh").read_text()
    assert "S=$R/tg-v2-hw-checks.sh" in text
    alone = "b1's session is the gateway's only one (the suite reads the gateway's first peer)"
    assert text.count(alone) == 1
    assert text.index("hw8_buy b1") < text.index(alone) < text.index('bash "$S"')
    assert text.index(alone) < text.index("hw8_setup_fail \"the gateway still holds a session of")
    assert 'STRANGER_WAIT="$WAIT"' in text and "V2|V5) WAIT=${HW8_E17_STRANGER_WAIT-125}" in text


def rendered_lib(tmp_path) -> Path:
    """The library as the install renders it (synthetic values), in a file a script can source."""
    install = load_install()
    values = install.check(None)
    rendered = {path: rel for path, rel in install.templates()}
    lib = RAIL / "tg-v2-hw-8h-lib.sh"
    path = tmp_path / "lib.sh"
    path.write_text(install.render(lib.read_text(), values, rendered.get(lib, "tg-v2-hw-8h-lib.sh")))
    return path


def test_e16_waits_for_the_leases_end_only_when_asked(tmp_path):
    """hw8_sleep stops on a lease that is no longer ARMED — every experiment but the closing drill: E16
    asks for the opposite (HW8_LEASE_END=1), the lease's end is what it waits for, and REVERTING is
    still "not ended". The library is run, not read: a stub stands in for the node's lease."""
    lib = rendered_lib(tmp_path)
    stub = tmp_path / "node.sh"   # the portal's lease: ARMED for two reads, REVERTED from the third
    stub.write_text('#!/usr/bin/env bash\nf=$(dirname "$0")/calls; n=$(cat "$f" 2>/dev/null || echo 0); n=$((n + 1)); echo "$n" > "$f"\n'
                    'if [ "$n" -lt 3 ]; then echo "phase: ARMED"; else echo "phase: REVERTED"; fi\n')
    stub.chmod(0o755)
    calls = tmp_path / "calls"
    script = tmp_path / "run.sh"
    script.write_text('set -uo pipefail\n. "$1"\nHW8_W=$2; GW=gw; HW8_EXP=$3; HW8_RUN=$3; HW8_RAW=$3/raw; HW8_NANOM=0; mkdir -p "$HW8_RAW"\nHW8_LEASE_POLL=1\n'
                      f'rm -f "{calls}"\nHW8_LEASE_END=1 hw8_sleep 6; echo "end rc=$? phase=${{HW8_LEASE_ENDED:-none}}"\n'
                      f'rm -f "{calls}"; HW8_LEASE_ENDED=; HW8_LEASE_LOST=\nhw8_sleep 6; echo "plain rc=$? lost=${{HW8_LEASE_LOST:-no}}"\n')
    out = subprocess.run(["bash", str(script), str(lib), str(stub), str(tmp_path)], capture_output=True, text=True, timeout=90)
    assert out.returncode == 0, out.stderr
    assert "end rc=0 phase=REVERTED" in out.stdout, out.stdout + out.stderr
    assert "plain rc=1 lost=1" in out.stdout, out.stdout + out.stderr


def test_e16_touches_the_portal_not_after_its_keeper_stops():
    """E16's order is the drill: what contacts the portal — the radio payer's start, the marks — comes
    before its keeper stops; the wait reads the lease only; the radio payer is read by plain ssh only
    once its lease is purged (before that the read-back is refused: an armed node is touched through
    its lease)."""
    text = (RAIL / "tg-v2-hw-8h-E16.sh").read_text()
    stop = text.index("keeper stop 8hportal")
    assert text.index("hw8_rstart") < text.index("hw8_begin") < stop
    assert stop < text.index('HW8_LEASE_END=1 hw8_sleep "$WAIT"') < text.index("hw8_done")
    assert text.index('"$RADIO" purge') < text.index('hw8_readback "$RADIO"')
    assert "gwr " not in text[stop:] and "gsnap" not in text[stop:] and "gwait" not in text[stop:]


def test_the_radio_payers_traces_go_with_a_revert():
    """The radio payer's payload leaves two traces outside its directory; stop.sh removes them on a
    stop, a revert of the lease never runs stop.sh (B5's path). The push registers the undo step."""
    text = (RAIL / "tg-v2-hw-nclctl.sh").read_text()
    assert text.count('add payload-traces') == 1
    assert "rm -rf /run/tollgate-prta-hw-node-buyer" in text and "rm -f /var/lib/tollgate/budgets-prta-hw-node-buyer.json" in text


def test_a_leases_status_counts_its_payload_processes(tmp_path):
    """The lease's status names the payload processes between `payload processes:` and `payload dir:`.
    E16's first rehearsal read 0 for five: one pattern whose bracket held the space (`[0-9 ][0-9]*` right
    after ` *`) is a match glibc's matcher silently misses on two pids or more."""
    five = "payload processes: 1462 1464 1466 1480 1532    payload dir: present   undo steps: 1"
    none = "payload processes:    payload dir: absent   undo steps: 1"
    script = tmp_path / "count.sh"
    script.write_text('set -uo pipefail\n. "$1"\n'
                      f'echo "five=$(hw8_paypids <<<"{five}")"\necho "none=$(hw8_paypids <<<"{none}")"\n')
    out = subprocess.run(["bash", str(script), str(rendered_lib(tmp_path))], capture_output=True, text=True, timeout=90)
    assert out.returncode == 0, out.stderr
    assert out.stdout.split() == ["five=5", "none=0"], out.stdout + out.stderr
