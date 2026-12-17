"""Wire contract for the TollGate mining API, and the ehash packet layer.

This module is the single place the *shape* of the mining API lives on the
Python side. Two implementations are supposed to agree with it byte for byte:

  * ``tollgate-esp32``  — ``main/tollgate_api.c`` serves ``/mining/job`` and
    ``/mining/share``; ``main/remote_miner.c`` calls them.
  * ``tollgate-module-basic-go`` — the gateway on the OpenWrt router.

Nothing here talks to hardware. The tests import it; the tests decide whether
a target is reachable and skip loudly if it is not.

The ehash relay packet format (9-byte header, CRC16-CCITT poly 0x1021 init
0xFFFF, big-endian) is ported from ``tollgate-esp32/components/ehash_relay``
so the format can be exercised with no board, no ESP-IDF, and no toolchain.
``test_mining_contract_units.py`` cross-checks the port against the real C
when ``TOLLGATE_ESP32_SRC`` points at a checkout, so the port cannot drift
silently.
"""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from dataclasses import dataclass

# --------------------------------------------------------------------------
# The contract, stated once
# --------------------------------------------------------------------------

#: GET /mining/job -> 200 body
JOB_FIELDS = ("job_id", "prevhash", "merkle_root", "version", "nbits", "ntime", "hashprice")

#: POST /mining/share -> 200 body
SHARE_RESPONSE_FIELDS = ("accepted", "hashrate_ghs")

#: POST /mining/share request body
SHARE_FIELDS = ("job_id", "nonce", "ntime", "version")

#: Bodies larger than this are refused before parsing (tollgate_api.c:641).
MAX_SHARE_BODY = 512

UINT32_MAX = 0xFFFFFFFF

#: Exact rejection bodies. Cross-implementation agreement is the point, so the
#: strings are asserted literally — a prettier message on one side is a bug.
ERROR_NO_JOB = {"error": "no job"}
ERROR_INVALID_BODY = {"error": "invalid body"}
ERROR_INVALID_JSON = {"error": "invalid json"}
ERROR_MISSING_FIELDS = {"error": "missing fields"}
ERROR_STALE_JOB = {"error": "stale job"}

_HEX64 = re.compile(r"^[0-9a-fA-F]{64}$")


def is_hex64(value) -> bool:
    return isinstance(value, str) and bool(_HEX64.match(value))


def is_uint32(value) -> bool:
    # bool is an int subclass in Python; JSON `true` is not a uint32.
    return isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= UINT32_MAX


def is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def job_problems(job) -> list[str]:
    """Every way a /mining/job body violates the contract, named specifically.

    Returns an empty list for a good body. Each entry is a sentence a human can
    act on, because "job shape wrong" is not a failure signal.
    """
    if not isinstance(job, dict):
        return [f"job body is {type(job).__name__}, expected an object: {job!r}"]

    problems: list[str] = []
    missing = [f for f in JOB_FIELDS if f not in job]
    if missing:
        problems.append(f"missing field(s) {missing}; body keys are {sorted(job)}")
    extra = sorted(set(job) - set(JOB_FIELDS))
    if extra:
        # Not a hard failure on its own, but the contract has exactly seven
        # fields, so an extra one means the two sides have drifted.
        problems.append(f"unexpected extra field(s) {extra}; contract has {list(JOB_FIELDS)}")

    if "job_id" in job and not is_uint32(job["job_id"]):
        problems.append(f"job_id must be a uint32, got {job['job_id']!r}")
    for field in ("prevhash", "merkle_root"):
        if field in job and not is_hex64(job[field]):
            got = job[field]
            problems.append(
                f"{field} must be exactly 64 hex chars, got "
                f"{got!r} (len={len(got) if isinstance(got, str) else 'n/a'})"
            )
    for field in ("version", "nbits", "ntime"):
        if field in job and not is_uint32(job[field]):
            problems.append(f"{field} must be a uint32, got {job[field]!r}")
    if "hashprice" in job and not is_number(job["hashprice"]):
        problems.append(f"hashprice must be a number, got {job['hashprice']!r}")
    return problems


def share_body_problems(body) -> list[str]:
    """Same idea for the 200 response to POST /mining/share."""
    if not isinstance(body, dict):
        return [f"share response is {type(body).__name__}, expected an object: {body!r}"]
    problems: list[str] = []
    missing = [f for f in SHARE_RESPONSE_FIELDS if f not in body]
    if missing:
        problems.append(f"missing field(s) {missing}; body keys are {sorted(body)}")
    if "accepted" in body and not isinstance(body["accepted"], bool):
        problems.append(f"accepted must be a bool, got {body['accepted']!r}")
    if "hashrate_ghs" in body:
        value = body["hashrate_ghs"]
        if not is_number(value):
            problems.append(f"hashrate_ghs must be a number, got {value!r}")
        elif value < 0:
            problems.append(f"hashrate_ghs must be non-negative, got {value!r}")
    return problems


def share_payload(job: dict, nonce: int = 0, ntime: int | None = None,
                  version: int | None = None) -> dict:
    """A share that should be accepted for `job`."""
    return {
        "job_id": job["job_id"],
        "nonce": nonce,
        "ntime": job["ntime"] if ntime is None else ntime,
        "version": job["version"] if version is None else version,
    }


def share_bodies_missing_each_field(job: dict) -> list[tuple[str, dict]]:
    """(field_name, body) for a share missing exactly one required field."""
    full = share_payload(job)
    out = []
    for field in SHARE_FIELDS:
        body = {k: v for k, v in full.items() if k != field}
        out.append((field, body))
    return out


# --------------------------------------------------------------------------
# HTTP client
# --------------------------------------------------------------------------


@dataclass
class Response:
    status: int
    body: bytes
    headers: dict

    def json(self):
        """Parsed JSON, or None if the body is not JSON."""
        try:
            return json.loads(self.body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return None

    @property
    def text(self) -> str:
        return self.body.decode("utf-8", "replace")

    def __str__(self) -> str:
        return f"HTTP {self.status} {self.text[:200]!r}"


class TargetUnreachable(Exception):
    """The base URL did not answer at all — a skip, not a failure."""


class MiningClient:
    """Minimal HTTP client that keeps the status code and the raw body.

    The esp32 suite's HttpHelper shells out to curl and drops the status code,
    which is exactly what these tests need to assert (400 vs 200, and the exact
    error string). This stays stdlib so it needs no venv beyond pytest.
    """

    def __init__(self, base_url: str, timeout: float = 10.0):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def request(self, method: str, path: str, body: bytes | None = None) -> Response:
        url = f"{self.base_url}{path}"
        req = urllib.request.Request(url, data=body, method=method)
        if body is not None:
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return Response(resp.status, resp.read(), dict(resp.headers))
        except urllib.error.HTTPError as exc:  # 4xx/5xx are answers, not errors
            return Response(exc.code, exc.read(), dict(exc.headers or {}))
        except (urllib.error.URLError, OSError) as exc:
            raise TargetUnreachable(f"{url}: {exc}") from exc

    def get_job(self) -> Response:
        return self.request("GET", "/mining/job")

    def post_share(self, payload: dict | bytes | str) -> Response:
        if isinstance(payload, (dict, list)):
            body = json.dumps(payload).encode()
        elif isinstance(payload, str):
            body = payload.encode()
        else:
            body = payload
        return self.request("POST", "/mining/share", body)

    def get_usage(self) -> Response:
        return self.request("GET", "/usage")

    def get_mining_stats(self) -> Response:
        return self.request("GET", "/mining/stats")

    def reachable(self) -> bool:
        try:
            self.get_job()
        except TargetUnreachable:
            return False
        return True


# --------------------------------------------------------------------------
# Credit observables
# --------------------------------------------------------------------------


def usage_allotment(client: MiningClient) -> tuple[int | None, str | None]:
    """Read the session allotment from /usage.

    Returns (allotment_ms, None) on success, (None, reason) when this target
    does not expose one. tollgate-esp32 answers text/plain "remaining/total";
    "-1/-1" means "no active session", which is a real reading, not an error.
    """
    try:
        resp = client.get_usage()
    except TargetUnreachable as exc:
        return None, f"/usage unreachable: {exc}"
    if resp.status != 200:
        return None, f"/usage returned HTTP {resp.status}"
    text = resp.text.strip()
    if "/" not in text:
        return None, f"/usage body is not 'remaining/allotment': {text[:80]!r}"
    remaining_s, _, total_s = text.partition("/")
    try:
        remaining, total = int(remaining_s), int(total_s)
    except ValueError:
        return None, f"/usage body is not two integers: {text[:80]!r}"
    if total < 0:
        return None, "no active session (/usage == '-1/-1'); nothing to measure"
    return total, None


def mining_stats_accepted(client: MiningClient) -> tuple[int | None, str | None]:
    """Read proxy.total_accepted from /mining/stats, when that route exists."""
    try:
        resp = client.get_mining_stats()
    except TargetUnreachable as exc:
        return None, f"/mining/stats unreachable: {exc}"
    if resp.status != 200:
        return None, f"/mining/stats returned HTTP {resp.status}"
    body = resp.json()
    if not isinstance(body, dict) or not isinstance(body.get("proxy"), dict):
        return None, "/mining/stats has no 'proxy' object"
    value = body["proxy"].get("total_accepted")
    if not is_number(value):
        return None, f"/mining/stats proxy.total_accepted is not a number: {value!r}"
    return int(value), None


# --------------------------------------------------------------------------
# ehash packet format — port of components/ehash_relay/src/ehash_relay.c
# --------------------------------------------------------------------------

EHASH_HEADER_SIZE = 9
EHASH_CRC_SIZE = 2
EHASH_MIN_PACKET_SIZE = EHASH_HEADER_SIZE + EHASH_CRC_SIZE
EHASH_NONCE_PAYLOAD_LEN = 16
EHASH_DEFAULT_MAX_HOPS = 4

MSG_TEMPLATE = 0x01
MSG_NONCE = 0x02
MSG_PAYMENT = 0x03

# Return codes, kept identical to ehash_relay.h so a mismatch reads the same
# on both sides.
OK = 0
ERR_INVALID_ARG = -1
ERR_BUFFER_TOO_SMALL = -2
ERR_INVALID_PACKET = -3
ERR_CRC_MISMATCH = -4
ERR_MAX_HOPS = -5
ERR_PAYLOAD_TOO_LARGE = -6
ERR_BAD_MSG_TYPE = -7

#: A block header without its nonce: version|prevhash|merkle_root|ntime|nbits.
GATEWAY_HEADER_LEN = 76


class PacketError(Exception):
    def __init__(self, code: int, message: str = ""):
        self.code = code
        super().__init__(message or f"ehash packet error {code}")


def crc16_ccitt(data: bytes) -> int:
    """CRC16-CCITT, poly 0x1021, init 0xFFFF, not reflected, no final XOR."""
    crc = 0xFFFF
    for byte in data:
        crc ^= byte << 8
        crc &= 0xFFFF
        for _ in range(8):
            if crc & 0x8000:
                crc = ((crc << 1) ^ 0x1021) & 0xFFFF
            else:
                crc = (crc << 1) & 0xFFFF
    return crc


def valid_msg_type(msg_type: int) -> bool:
    return msg_type in (MSG_TEMPLATE, MSG_NONCE, MSG_PAYMENT)


def pack_packet(msg_type: int, hop_count: int, max_hops: int,
                sender_id: int, payload: bytes = b"") -> bytes:
    """Pack a relay packet: header(9) + payload + CRC16(2), fields big-endian."""
    if not valid_msg_type(msg_type):
        raise PacketError(ERR_BAD_MSG_TYPE, f"bad message type 0x{msg_type:02x}")
    if len(payload) > 0xFFFF:
        raise PacketError(ERR_PAYLOAD_TOO_LARGE, "payload exceeds 65535 bytes")
    header = bytes([msg_type, hop_count, max_hops]) + sender_id.to_bytes(4, "big") \
        + len(payload).to_bytes(2, "big")
    crc_region = header + payload
    return crc_region + crc16_ccitt(crc_region).to_bytes(2, "big")


def unpack_packet(buf: bytes) -> dict:
    """Unpack and validate; raises PacketError with the C layer's codes."""
    if len(buf) < EHASH_HEADER_SIZE:
        raise PacketError(ERR_INVALID_PACKET, f"{len(buf)} bytes, header needs 9")
    msg_type, hop_count, max_hops = buf[0], buf[1], buf[2]
    sender_id = int.from_bytes(buf[3:7], "big")
    payload_len = int.from_bytes(buf[7:9], "big")
    if not valid_msg_type(msg_type):
        raise PacketError(ERR_BAD_MSG_TYPE, f"bad message type 0x{msg_type:02x}")
    total = EHASH_HEADER_SIZE + payload_len + EHASH_CRC_SIZE
    if len(buf) < total:
        raise PacketError(ERR_INVALID_PACKET, f"{len(buf)} bytes, header claims {total}")
    crc_region = buf[:EHASH_HEADER_SIZE + payload_len]
    stored = int.from_bytes(buf[EHASH_HEADER_SIZE + payload_len:total], "big")
    if crc16_ccitt(crc_region) != stored:
        raise PacketError(ERR_CRC_MISMATCH,
                          f"CRC stored 0x{stored:04x}, computed 0x{crc16_ccitt(crc_region):04x}")
    return {
        "msg_type": msg_type,
        "hop_count": hop_count,
        "max_hops": max_hops,
        "sender_id": sender_id,
        "payload_len": payload_len,
        "payload": buf[EHASH_HEADER_SIZE:EHASH_HEADER_SIZE + payload_len],
    }


def build_gateway_header(job: dict) -> bytes:
    """The 76-byte miner header: Bitcoin fields little-endian, nonce appended later.

    Mirrors ehash_gateway_build_header(). prevhash/merkle_root are given as hex
    (as /mining/job reports them) and are copied in that byte order.
    """
    version = job["version"]
    ntime = job["ntime"]
    nbits = job["nbits"]
    return (
        version.to_bytes(4, "little")
        + bytes.fromhex(job["prevhash"])
        + bytes.fromhex(job["merkle_root"])
        + ntime.to_bytes(4, "little")
        + nbits.to_bytes(4, "little")
    )


def encode_template(job: dict, gateway_id: int) -> bytes:
    """A TEMPLATE packet ready for the LoRa hop — ehash_gateway_encode_template()."""
    return pack_packet(MSG_TEMPLATE, 0, EHASH_DEFAULT_MAX_HOPS, gateway_id,
                       build_gateway_header(job))


def decode_nonce_payload(payload: bytes) -> tuple[int, int]:
    """(job_id, nonce) from a 16-byte NONCE payload; exact length, as the C does."""
    if len(payload) != EHASH_NONCE_PAYLOAD_LEN:
        raise PacketError(ERR_INVALID_PACKET,
                          f"nonce payload is {len(payload)} bytes, must be exactly 16")
    job_id = int.from_bytes(payload[0:4], "little")
    nonce = int.from_bytes(payload[12:16], "little")
    return job_id, nonce


def encode_nonce(job_id: int, nonce: int, extranonce2: int = 0, ntime: int = 0,
                 sender_id: int = 0) -> bytes:
    """A NONCE packet as a miner sends it up."""
    payload = (job_id.to_bytes(4, "little") + extranonce2.to_bytes(4, "little")
               + ntime.to_bytes(4, "little") + nonce.to_bytes(4, "little"))
    return pack_packet(MSG_NONCE, 0, EHASH_DEFAULT_MAX_HOPS, sender_id, payload)


# --------------------------------------------------------------------------
# Target resolution
# --------------------------------------------------------------------------

DEFAULT_MINING_PORT = 2121


def resolve_base_url() -> tuple[str | None, str]:
    """(base_url, why) for the gateway under test.

    Order, matching the rest of the repo's conventions:
      1. TOLLGATE_MINING_BASE  — explicit, whatever host:port serves mining.
      2. TOLLGATE_SSH_HOST / ROUTER_IP on :2121 — the router convention used by
         tests/conftest.py.

    Returns (None, reason) when neither is set. The caller must skip, not
    guess: a silent default of 127.0.0.1 would test the developer's laptop.
    """
    explicit = os.environ.get("TOLLGATE_MINING_BASE", "").strip()
    if explicit:
        return explicit.rstrip("/"), "TOLLGATE_MINING_BASE"
    host = (os.environ.get("TOLLGATE_SSH_HOST") or os.environ.get("ROUTER_IP") or "").strip()
    if host:
        return f"http://{host}:{DEFAULT_MINING_PORT}", "TOLLGATE_SSH_HOST/ROUTER_IP"
    return None, (
        "no mining target: set TOLLGATE_MINING_BASE=http://<host>:2121 "
        "(or TOLLGATE_SSH_HOST / ROUTER_IP). Nothing was exercised."
    )
