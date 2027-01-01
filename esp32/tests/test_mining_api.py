"""S1-S5: the mining wire contract, against a live gateway.

Target: ``TOLLGATE_MINING_BASE`` (e.g. ``http://10.47.41.1:2121``), or
``TOLLGATE_SSH_HOST``/``ROUTER_IP`` on :2121. The same tests are supposed to
pass against ``tollgate-esp32`` (which serves this API today) and against
``tollgate-module-basic-go`` (which does not yet).

Every test here skips with an explicit reason when the target is unreachable,
when the gateway has no upstream job, or when the credit observable it needs
is not wired. None of them pass silently: ``esp32/tests/conftest.py`` prints a
loud block counting the skips.

Run:
    TOLLGATE_MINING_BASE=http://10.47.41.1:2121 \
        python -m pytest esp32/tests/test_mining_api.py -v
"""

from __future__ import annotations

import json
from collections.abc import Callable

import pytest

from mining_contract import (
    ERROR_INVALID_BODY,
    ERROR_INVALID_JSON,
    ERROR_MISSING_FIELDS,
    ERROR_NO_JOB,
    ERROR_STALE_JOB,
    JOB_FIELDS,
    MAX_SHARE_BODY,
    SHARE_FIELDS,
    MiningClient,
    TargetUnreachable,
    job_problems,
    mining_stats_accepted,
    resolve_base_url,
    share_bodies_missing_each_field,
    share_body_problems,
    share_payload,
    usage_allotment,
)

pytestmark = [pytest.mark.mining]


# --------------------------------------------------------------------------
# Fixtures — each one that cannot proceed skips with a sentence that names
# the missing thing.
# --------------------------------------------------------------------------


@pytest.fixture(scope="session")
def mining_base() -> str:
    base, why = resolve_base_url()
    if not base:
        pytest.skip(why)
    return base


@pytest.fixture(scope="session")
def mining(mining_base) -> MiningClient:
    client = MiningClient(mining_base)
    try:
        resp = client.get_job()
    except TargetUnreachable as exc:
        pytest.skip(
            f"mining target {mining_base} unreachable ({exc}). "
            f"Set TOLLGATE_MINING_BASE to a gateway that is up."
        )
    if resp.status not in (200, 503):
        pytest.skip(
            f"{mining_base}/mining/job answered {resp}; a gateway without the "
            f"route (404) cannot be exercised. The Go gateway may still be "
            f"missing /mining/job — that is the gap these tests exist to find."
        )
    return client


@pytest.fixture(scope="session")
def job(mining) -> dict:
    """A live /mining/job body, or a skip that says the gateway has no job."""
    resp = mining.get_job()
    if resp.status == 503:
        assert resp.json() == ERROR_NO_JOB, (
            f"503 body must be exactly {ERROR_NO_JOB}, got {resp.text[:200]!r}"
        )
        pytest.skip(
            "gateway answers 503 {'error':'no job'}: no upstream stratum job is "
            "available (pool down, or proxy not connected). Nothing about share "
            "handling can be observed without a job."
        )
    assert resp.status == 200, f"GET /mining/job returned {resp}"
    body = resp.json()
    problems = job_problems(body)
    assert not problems, "GET /mining/job does not match the contract: " + "; ".join(problems)
    return body


# --------------------------------------------------------------------------
# Fetch-then-submit, the way a miner actually works
# --------------------------------------------------------------------------

#: How many times a share may be re-fetched and resubmitted before a run of
#: "stale job" answers is called a defect rather than a block arriving.
FRESH_SHARE_ATTEMPTS = 3


def submit_fresh_share(client: MiningClient, nonce: int, attempts: int = FRESH_SHARE_ATTEMPTS):
    """Fetch the current job, then submit a share for it.

    Retries when the gateway answers ``stale job``: a real block can land between
    the GET and the POST, and a miner resolves that by fetching a new job — so
    failing on the first stale answer would be a false failure. A gateway that
    answers stale for *every* attempt is a different and real defect (work it
    hands out can never be used), and that is reported as such.

    Returns (response, job_used).
    """
    last = None
    for attempt in range(1, attempts + 1):
        got = client.get_job()
        if got.status != 200:
            pytest.skip(
                f"GET /mining/job returned {got} while preparing a share; the "
                f"gateway has no work to submit against"
            )
        current = got.json()
        assert isinstance(current, dict), (
            f"GET /mining/job body is {type(current).__name__}, not an object: "
            f"{got.text[:200]!r}"
        )
        problems = job_problems(current)
        assert not problems, (
            "job read before submit violates the contract: " + "; ".join(problems)
        )
        payload = share_payload(current, nonce=nonce)
        resp = client.post_share(payload)
        if not (resp.status == 400 and resp.json() == ERROR_STALE_JOB):
            return resp, current
        last = current["job_id"]
        del attempt

    pytest.fail(
        f"{attempts} consecutive fetch-then-submit cycles were all answered "
        f"'stale job' (last job_id {last}). A miner can never use the work this "
        f"gateway hands out, so no share can be credited at all."
    )


# --------------------------------------------------------------------------
# S1 — job shape
# --------------------------------------------------------------------------


def test_s1_job_shape(mining, job):
    """All seven fields, right types, 64-hex hashes, uint32 job_id.

    Failure signals, each named: a missing field, an extra field, a hash that
    is not exactly 64 hex chars, a value that is not a uint32, a hashprice that
    is not a number.
    """
    problems = job_problems(job)
    assert not problems, "job shape violates the contract: " + "; ".join(problems)

    # Stated one by one, because a single aggregate assert hides which side of
    # the pair drifted when it fails.
    assert set(job) == set(JOB_FIELDS), (
        f"field set is {sorted(job)}, contract has {sorted(JOB_FIELDS)}"
    )
    for field in ("prevhash", "merkle_root"):
        assert len(job[field]) == 64, f"{field} is {len(job[field])} chars, must be 64"
        assert all(c in "0123456789abcdefABCDEF" for c in job[field]), (
            f"{field} contains non-hex characters: {job[field]!r}"
        )


def test_s1_job_is_stable_enough_to_be_read_twice(mining, job):
    """Two back-to-back reads both parse and both keep the same job identity.

    A gateway that reshuffles every request would make a miner's share stale
    before it is sent; that is the failure this catches, and it is distinct
    from S2's rotation check.
    """
    again = mining.get_job()
    assert again.status == 200, f"second GET /mining/job returned {again}"
    body = again.json()
    assert not job_problems(body), "second read violates the contract: " + "; ".join(
        job_problems(body)
    )
    if body["job_id"] == job["job_id"]:
        assert body["prevhash"] == job["prevhash"], (
            "same job_id but a different prevhash — the id no longer identifies "
            f"the work: {job['prevhash']} -> {body['prevhash']}"
        )


# --------------------------------------------------------------------------
# S2 — freshness: work against a dead block must be refused
# --------------------------------------------------------------------------


def test_s2_share_for_a_job_the_gateway_does_not_hold_is_stale(mining, job):
    """A structurally valid share naming an id the gateway is not on -> 400 stale job.

    This is the deterministic half of the freshness check: it does not depend
    on a block arriving between two requests. The id chosen cannot collide with
    the live one, so the gateway must recognise it as not-current.
    """
    bogus_id = (job["job_id"] + 1) % (2**32)
    payload = share_payload(job, nonce=0)
    payload["job_id"] = bogus_id

    resp = mining.post_share(payload)
    assert resp.status == 400, (
        f"share for job_id={bogus_id} (gateway holds {job['job_id']}) returned "
        f"{resp}; a share against a job the gateway does not hold must be "
        f"refused with 400, not credited"
    )
    assert resp.json() == ERROR_STALE_JOB, (
        f"expected exactly {ERROR_STALE_JOB}, got {resp.text[:200]!r}. "
        f"Cross-implementation agreement is the point of this assertion."
    )


def test_s2_rotation_makes_the_previous_job_stale(mining, job):
    """If the job rotates between two reads, a share on the old id is stale.

    Skipped — not passed — when the job has not rotated by the time this runs,
    because then there is nothing to prove. The skip says how to make it
    happen (wait for a block, or point at a gateway whose pool delivers one).
    The deterministic staleness check always runs regardless.
    """
    old = job
    new = None
    for _ in range(5):
        resp = mining.get_job()
        if resp.status != 200:
            break
        candidate = resp.json()
        if isinstance(candidate, dict) and candidate.get("job_id") != old["job_id"]:
            new = candidate
            break

    if new is None:
        pytest.skip(
            "the job did not rotate, so there is no old job to test against. "
            "This is the one scenario that needs a real block to land; the "
            "deterministic check "
            "(test_s2_share_for_a_job_the_gateway_does_not_hold_is_stale) still ran."
        )

    payload = share_payload(old, nonce=0)
    resp = mining.post_share(payload)
    assert resp.status == 400, (
        f"after the job rotated {old['job_id']} -> {new['job_id']}, a share for the "
        f"old job returned {resp}; a miner's stale work was accepted"
    )
    assert resp.json() == ERROR_STALE_JOB, (
        f"expected {ERROR_STALE_JOB}, got {resp.text[:200]!r}"
    )


# --------------------------------------------------------------------------
# S3 — share happy path
# --------------------------------------------------------------------------


def test_s3_valid_share_returns_a_well_formed_answer(mining):
    """200, accepted is a bool, hashrate_ghs is a non-negative number.

    Deliberately does not require accepted == true: the gateway forwards to a
    pool, and a pool may reject a share (difficulty, duplicates) while the wire
    contract is perfectly intact.
    """
    resp, job_used = submit_fresh_share(mining, nonce=0x1234_5678)
    assert resp.status == 200, (
        f"a valid share for job_id={job_used['job_id']} returned {resp}; the "
        f"contract says 200 with accepted/hashrate_ghs even when a pool rejects "
        f"the share"
    )
    body = resp.json()
    assert isinstance(body, dict), f"share response is not a JSON object: {resp.text[:200]!r}"
    problems = share_body_problems(body)
    assert not problems, "share response violates the contract: " + "; ".join(problems)


def test_s3_accepted_share_is_reported_as_accepted(mining):
    """When the gateway reports accepted:true, the fields agree with each other.

    Skipped when the pool rejected the share: on a gateway whose proxy has no
    live pool every share comes back accepted:false, which is a pool state, not
    a contract violation — and pretending otherwise would be a false failure.
    """
    resp, _ = submit_fresh_share(mining, nonce=0x2468_ACE0)
    assert resp.status == 200, f"valid share returned {resp}"
    body = resp.json()
    assert isinstance(body, dict), f"share response is not a JSON object: {resp.text[:200]!r}"
    if not body.get("accepted"):
        pytest.skip(
            "the pool rejected this share (accepted:false) — no upstream pool may "
            "be connected. The 200-with-bool contract still held; acceptance "
            "itself needs a live pool."
        )
    assert body["accepted"] is True
    assert body["hashrate_ghs"] >= 0


# --------------------------------------------------------------------------
# S4 — rejections, exact strings
# --------------------------------------------------------------------------


def test_s4_oversized_body_is_refused_before_parsing(mining):
    """> 512 bytes -> 400 {"error":"invalid body"}, even though the JSON is valid.

    The body is valid JSON on purpose: it proves the size gate runs before the
    parser, not that the parser rejects long input.
    """
    big = {"job_id": 1, "nonce": 2, "ntime": 3, "version": 4, "pad": "x" * (MAX_SHARE_BODY + 100)}
    body = json.dumps(big).encode()
    assert len(body) > MAX_SHARE_BODY, "test bug: body is not oversized"
    resp = mining.post_share(body)
    assert resp.status == 400, f"{len(body)}-byte body returned {resp}, must be 400"
    assert resp.json() == ERROR_INVALID_BODY, (
        f"expected exactly {ERROR_INVALID_BODY}, got {resp.text[:200]!r}"
    )


def test_s4_empty_body_is_refused(mining):
    """Zero-length body -> 400 {"error":"invalid body"} (content_len <= 0).

    Skipped, not failed, if the target closes the connection on a 0-length
    POST: that is an HTTP-stack behaviour difference, not a contract verdict,
    and calling it a wire failure would be wrong.
    """
    try:
        resp = mining.post_share(b"")
    except TargetUnreachable as exc:
        pytest.skip(f"target dropped the empty POST instead of answering: {exc}")
    assert resp.status == 400, f"empty body returned {resp}, must be 400"
    assert resp.json() == ERROR_INVALID_BODY, (
        f"expected {ERROR_INVALID_BODY}, got {resp.text[:200]!r}"
    )


def test_s4_non_json_body_is_refused(mining):
    """Not JSON, under the size limit -> 400 {"error":"invalid json"}."""
    resp = mining.post_share(b"garbage_not_json")
    assert resp.status == 400, f"non-JSON body returned {resp}, must be 400"
    assert resp.json() == ERROR_INVALID_JSON, (
        f"expected exactly {ERROR_INVALID_JSON}, got {resp.text[:200]!r}. If the "
        f"gateway answers 'invalid body' here, its size gate is misfiring."
    )


@pytest.mark.parametrize("field", SHARE_FIELDS)
def test_s4_missing_required_field_is_named(mining, job, field):
    """Dropping any one of the four fields -> 400 {"error":"missing fields"}."""
    bodies = dict(share_bodies_missing_each_field(job))
    resp = mining.post_share(bodies[field])
    assert resp.status == 400, f"share missing '{field}' returned {resp}, must be 400"
    assert resp.json() == ERROR_MISSING_FIELDS, (
        f"share missing '{field}': expected exactly {ERROR_MISSING_FIELDS}, "
        f"got {resp.text[:200]!r}"
    )


def test_s4_missing_fields_beats_stale_job(mining, job):
    """Precedence: an empty object is 'missing fields', not 'stale job'.

    Both are 400, so only the string distinguishes them. This pins the order
    of the checks, which is where two independently written handlers drift.
    """
    resp = mining.post_share({})
    assert resp.status == 400, f"empty object returned {resp}"
    assert resp.json() == ERROR_MISSING_FIELDS, (
        "a body with no fields must be reported as "
        f"{ERROR_MISSING_FIELDS} before the job check; got {resp.text[:200]!r}"
    )


def test_s4_json_of_the_wrong_type_is_not_a_share(mining):
    """A JSON array parses but has no fields -> 'missing fields', not a 500.

    The esp32 handler dereferences object items; a top-level array must not
    crash it. A 500 here means the parser trusts the type it was given.
    """
    resp = mining.post_share([1, 2, 3])
    assert resp.status == 400, (
        f"a JSON array returned {resp}; a non-object body is a client error, "
        f"not a server error"
    )
    assert resp.json() in (ERROR_MISSING_FIELDS, ERROR_INVALID_JSON), (
        f"expected {ERROR_MISSING_FIELDS} (or {ERROR_INVALID_JSON} if the handler "
        f"type-checks first), got {resp.text[:200]!r}"
    )


# --------------------------------------------------------------------------
# S5 — replay: the same work must not be credited twice
# --------------------------------------------------------------------------

#: Observables that a gateway may expose, in preference order. Each returns
#: (value, None) or (None, reason-why-unusable).
CREDIT_OBSERVABLES = (
    ("/mining/stats proxy.total_accepted", mining_stats_accepted),
    ("/usage allotment total", usage_allotment),
)


def _pick_observable(client: MiningClient) -> tuple[str, Callable[[MiningClient], tuple[int | None, str | None]]]:
    reasons = []
    for name, reader in CREDIT_OBSERVABLES:
        value, why = reader(client)
        if value is not None:
            return name, reader
        reasons.append(f"{name}: {why}")
    pytest.skip(
        "no credit observable is wired on this target, so double-crediting "
        "cannot be observed (and a green result would be meaningless): "
        + "; ".join(reasons)
    )


def test_s5_the_observable_actually_moves_for_a_novel_share(mining):
    """Precondition for the replay check: a fresh share must move the counter.

    Without this, "the counter did not move on the replay" is satisfied by a
    counter that never moves at all — the exact false pass this test forbids.
    """
    name, reader = _pick_observable(mining)
    before, why = reader(mining)
    assert before is not None, f"{name} became unreadable: {why}"

    resp, _ = submit_fresh_share(mining, nonce=0x0BAD_F00D)
    assert resp.status == 200, f"novel share returned {resp}"
    body = resp.json()
    assert isinstance(body, dict), f"share response is not an object: {resp.text[:200]!r}"
    if not body.get("accepted"):
        pytest.skip(
            f"the pool rejected the novel share (accepted:false), so {name} cannot "
            f"be shown to move. Replay accounting cannot be judged from a share "
            f"the pool never accepted."
        )

    after, why = reader(mining)
    assert after is not None, f"{name} became unreadable: {why}"
    assert after > before, (
        f"{name} did not move after an accepted novel share ({before} -> {after}). "
        f"That counter is not wired to share acceptance, so it cannot be used to "
        f"prove a replay was refused — fix the observable before trusting S5."
    )


def test_s5_replaying_the_same_share_is_not_credited_twice(mining):
    """Submit one share twice; the second must add nothing.

    The *identical* body is submitted twice, with the observable read in
    between. What is asserted is the delta across the second submit — not a
    particular answer code, because a gateway may refuse a replay either with
    ``accepted:false`` at HTTP 200 or by making it a no-op. Both are honest.
    Crediting it twice is not.
    """
    name, reader = _pick_observable(mining)

    first, job_used = submit_fresh_share(mining, nonce=0x0D15_EA5E)
    assert first.status == 200, f"first submit returned {first}"
    first_body = first.json()
    assert isinstance(first_body, dict), f"share response is not an object: {first.text[:200]!r}"
    if not first_body.get("accepted"):
        pytest.skip(
            "the pool rejected the share being replayed (accepted:false), so "
            "there is no credit to double-count."
        )
    after_first, why = reader(mining)
    assert after_first is not None, f"{name} unreadable after first submit: {why}"

    # The same job_id and nonce, byte for byte — a miner resending, not mining.
    payload = share_payload(job_used, nonce=0x0D15_EA5E)
    second = mining.post_share(payload)

    if second.status == 400:
        # Refusing the replay outright is honest, provided it says why.
        assert second.json() == ERROR_STALE_JOB, (
            f"a replayed share was refused with 400 {second.text[:200]!r}; the "
            f"only 400 the contract allows here is {ERROR_STALE_JOB}"
        )
        after_second, why = reader(mining)
        assert after_second is not None, f"{name} unreadable after replay: {why}"
        assert after_second == after_first, (
            f"{name} moved {after_first} -> {after_second} across a share the "
            f"gateway refused as stale. A refusal must not credit."
        )
        return

    assert second.status == 200, (
        f"replaying the same share returned {second}; the contract keeps pool "
        f"rejections at HTTP 200 with accepted:false"
    )
    body = second.json()
    assert isinstance(body, dict), f"replay response is not an object: {second.text[:200]!r}"
    problems = share_body_problems(body)
    assert not problems, "replay response violates the contract: " + "; ".join(problems)

    after_second, why = reader(mining)
    assert after_second is not None, f"{name} unreadable after replay: {why}"
    assert after_second == after_first, (
        f"REPLAY WAS CREDITED: the identical share body (job_id={job_used['job_id']}, "
        f"nonce=0x0D15EA5E) was submitted twice and {name} moved "
        f"{after_first} -> {after_second} (second answer said accepted="
        f"{body['accepted']}). Identical work must not buy bandwidth twice."
    )
