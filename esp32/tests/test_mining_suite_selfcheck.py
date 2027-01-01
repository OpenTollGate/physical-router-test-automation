"""Does the scenario suite actually discriminate? Prove it, offline.

The S1-S5 tests skip when there is no gateway. A suite that can only skip has
not been shown to work, so this test runs the scenario file against a stub that
implements the contract, and against stubs with one deliberate defect each, and
asserts which tests pass, skip, and fail in every case.

That is the difference between "the suite is green" and "the suite can tell a
correct gateway from a wrong one".

The stubs are test doubles. Nothing here is evidence that a real gateway works;
that needs a real target and the S1-S5 tests against it.

Run: python -m pytest esp32/tests/test_mining_suite_selfcheck.py -v
"""

from __future__ import annotations

import os
import re
import socket
import subprocess
import sys
import threading
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from mock_mining_gateway import serve  # noqa: E402

pytestmark = [pytest.mark.mining]

SCENARIO_FILE = str(Path(__file__).parent / "test_mining_api.py")


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class Stub:
    def __init__(self, mode: str, rotate_every: int = 0):
        self.port = _free_port()
        self.server = serve(self.port, mode, rotate_every)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self) -> str:
        self.thread.start()
        return f"http://127.0.0.1:{self.port}"

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)


def run_scenarios(base_url: str) -> tuple[int, dict[str, str]]:
    """Run the scenario file against base_url. Returns (exit code, {test: outcome})."""
    env = dict(os.environ, TOLLGATE_MINING_BASE=base_url)
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", SCENARIO_FILE, "-v", "--no-header", "-p", "no:cacheprovider"],
        env=env, capture_output=True, text=True, timeout=300,
    )
    outcomes: dict[str, str] = {}
    for line in proc.stdout.splitlines():
        match = re.match(r"^(\S+::\S+) (PASSED|FAILED|SKIPPED|ERROR)", line)
        if match:
            outcomes[match.group(1).split("::")[-1]] = match.group(2)
    return proc.returncode, outcomes


def test_a_conformant_gateway_passes_the_whole_suite():
    with Stub("conformant") as base:
        code, outcomes = run_scenarios(base)
    failed = [name for name, result in outcomes.items() if result in ("FAILED", "ERROR")]
    assert not failed, (
        f"a gateway that implements the contract failed these scenarios: {failed}. "
        f"The suite is rejecting correct behaviour — fix the test, not the gateway."
    )
    assert code == 0, f"scenario suite exited {code} against a conformant gateway"
    passed = [n for n, r in outcomes.items() if r == "PASSED"]
    assert len(passed) >= 15, (
        f"only {len(passed)} scenarios passed against a conformant gateway: {sorted(passed)}"
    )


def test_rotation_is_observed_and_the_stale_job_is_refused():
    """With a stub that rotates every 2 reads, S2's rotation test must really run.

    This closes the honest-skip hole: without it, S2's rotation case could skip
    forever and nobody would notice.
    """
    with Stub("conformant", rotate_every=2) as base:
        code, outcomes = run_scenarios(base)
    rotation = outcomes.get("test_s2_rotation_makes_the_previous_job_stale")
    assert rotation == "PASSED", (
        f"S2 rotation test was {rotation} against a stub that rotates; it must "
        f"pass when a rotation actually happens, or the skip is hiding a defect"
    )
    assert code == 0


def test_a_replay_blind_gateway_fails_the_replay_scenario():
    """The whole point of S5: identical work credited twice must be caught."""
    with Stub("replay-blind") as base:
        code, outcomes = run_scenarios(base)
    replay = outcomes.get("test_s5_replaying_the_same_share_is_not_credited_twice")
    assert replay == "FAILED", (
        f"a gateway that credits every identical share twice left the replay "
        f"scenario as {replay}. S5 does not catch double-crediting."
    )
    assert code != 0


def test_a_stale_blind_gateway_fails_the_staleness_scenario():
    """A gateway accepting work for a job it no longer holds must be caught."""
    with Stub("stale-blind") as base:
        code, outcomes = run_scenarios(base)
    stale = outcomes.get("test_s2_share_for_a_job_the_gateway_does_not_hold_is_stale")
    assert stale == "FAILED", (
        f"a gateway that accepts shares for a job it no longer holds left the "
        f"staleness scenario as {stale}"
    )
    assert code != 0


def test_no_observable_makes_s5_skip_rather_than_pass():
    """With no credit observable, S5 must skip loudly — never assert a pass."""
    with Stub("no-observable") as base:
        code, outcomes = run_scenarios(base)
    for name in ("test_s5_the_observable_actually_moves_for_a_novel_share",
                 "test_s5_replaying_the_same_share_is_not_credited_twice"):
        assert outcomes.get(name) == "SKIPPED", (
            f"{name} was {outcomes.get(name)} against a gateway with no observable. "
            f"It must skip: a green result there would be a false pass."
        )
    # Everything not gated on the observable still has to pass.
    assert code == 0, f"the suite failed for reasons other than the missing observable (exit {code})"


@pytest.mark.parametrize("base_url", ["http://127.0.0.1:1"])
def test_an_unreachable_target_skips_every_scenario(base_url):
    """Nothing listening -> every scenario skips, none passes silently."""
    code, outcomes = run_scenarios(base_url)
    assert code == 0, f"an unreachable target produced exit {code}; it must only skip"
    assert outcomes, "the suite produced no test outcomes at all"
    not_skipped = {n: r for n, r in outcomes.items() if r != "SKIPPED"}
    assert not not_skipped, (
        f"against an unreachable target these were not skipped: {not_skipped}"
    )
