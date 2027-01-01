"""S6: the ehash packet round trip, as pure logic — no hardware, no toolchain.

Proves a TEMPLATE packet packs and unpacks byte for byte, and that a single
corrupted byte fails the CRC16. The format is a Python port of
``tollgate-esp32/components/ehash_relay`` (9-byte header, big-endian,
CRC16-CCITT poly 0x1021 init 0xFFFF).

Two layers of truth:

  1. These tests always run. They pin the port's behaviour.
  2. ``test_c_port_agrees_with_the_reference_implementation`` compiles the real
     C against a tiny driver and compares, when ``TOLLGATE_ESP32_SRC`` points
     at a checkout. It skips loudly otherwise, so the port can never silently
     drift away from the implementation it claims to mirror.

Run:
    python -m pytest esp32/tests/test_mining_contract_units.py -v
    TOLLGATE_ESP32_SRC=/path/to/tollgate-esp32 python -m pytest ... -v
"""

from __future__ import annotations

import os
import shutil
import subprocess
import textwrap
from pathlib import Path

import pytest

from mining_contract import (
    EHASH_DEFAULT_MAX_HOPS,
    EHASH_HEADER_SIZE,
    EHASH_MIN_PACKET_SIZE,
    ERR_BAD_MSG_TYPE,
    ERR_CRC_MISMATCH,
    ERR_INVALID_PACKET,
    GATEWAY_HEADER_LEN,
    MSG_NONCE,
    MSG_PAYMENT,
    MSG_TEMPLATE,
    PacketError,
    build_gateway_header,
    crc16_ccitt,
    decode_nonce_payload,
    encode_nonce,
    encode_template,
    pack_packet,
    unpack_packet,
)

pytestmark = [pytest.mark.mining]

SAMPLE_JOB = {
    "job_id": 0xDEADBEEF,
    "prevhash": "00" * 32,
    "merkle_root": "11" * 32,
    "version": 0x20000000,
    "nbits": 0x1D00FFFF,
    "ntime": 0x67000000,
    "hashprice": 12.5,
}

#: The canonical CRC16-CCITT check value: "123456789" -> 0x29B1.
KNOWN_CRC_VECTOR = (b"123456789", 0x29B1)


# --------------------------------------------------------------------------
# CRC16
# --------------------------------------------------------------------------


def test_crc16_matches_the_published_ccitt_check_value():
    data, expected = KNOWN_CRC_VECTOR
    assert crc16_ccitt(data) == expected, (
        f"CRC16-CCITT('123456789') = 0x{crc16_ccitt(data):04x}, want 0x{expected:04x}. "
        f"Wrong poly, init, or reflection — every packet below is then wrong too."
    )


def test_crc16_of_empty_input_is_the_init_value():
    # The C returns 0xFFFF for len == 0; used as the seed, never as a real CRC.
    assert crc16_ccitt(b"") == 0xFFFF


def test_crc16_detects_a_single_flipped_bit():
    data = b"a template payload"
    good = crc16_ccitt(data)
    for bit in range(0, len(data) * 8, 7):
        corrupted = bytearray(data)
        corrupted[bit // 8] ^= 1 << (bit % 8)
        assert crc16_ccitt(bytes(corrupted)) != good, (
            f"flipping bit {bit} of {len(data)} bytes did not change the CRC — "
            f"the checksum is not sensitive to every bit"
        )


# --------------------------------------------------------------------------
# Pack / unpack round trip
# --------------------------------------------------------------------------


def test_template_packet_round_trips_through_the_wire_format():
    """The scenario: a TEMPLATE goes out and comes back identical."""
    gateway_id = 0x0000_0042
    packet = encode_template(SAMPLE_JOB, gateway_id)

    expected_len = EHASH_HEADER_SIZE + GATEWAY_HEADER_LEN + 2
    assert len(packet) == expected_len, (
        f"packet is {len(packet)} bytes; 9 header + 76 gateway header + 2 CRC = "
        f"{expected_len}"
    )
    assert packet[0] == MSG_TEMPLATE, f"first byte is 0x{packet[0]:02x}, want 0x01"
    assert packet[1] == 0, "a freshly originated packet has hop_count 0"
    assert packet[2] == EHASH_DEFAULT_MAX_HOPS
    assert int.from_bytes(packet[3:7], "big") == gateway_id, "sender_id is big-endian"

    pkt = unpack_packet(packet)
    assert pkt["msg_type"] == MSG_TEMPLATE
    assert pkt["hop_count"] == 0
    assert pkt["max_hops"] == EHASH_DEFAULT_MAX_HOPS
    assert pkt["sender_id"] == gateway_id
    assert pkt["payload_len"] == GATEWAY_HEADER_LEN
    assert pkt["payload"] == build_gateway_header(SAMPLE_JOB)


def test_the_76_byte_header_is_little_endian_bitcoin_order():
    """version|prevhash|merkle|ntime|nbits, integers little-endian.

    Getting this backwards produces a header a miner hashes happily and never
    solves; the assertion is on the byte order, not on a value.
    """
    header = build_gateway_header(SAMPLE_JOB)
    assert len(header) == GATEWAY_HEADER_LEN
    assert header[0:4] == bytes([0x00, 0x00, 0x00, 0x20]), (
        f"version 0x20000000 must serialise little-endian, got {header[0:4].hex()}"
    )
    assert header[68:72] == bytes([0x00, 0x00, 0x00, 0x67]), (
        f"ntime 0x67000000 must serialise little-endian, got {header[68:72].hex()}"
    )
    assert header[72:76] == bytes([0xFF, 0xFF, 0x00, 0x1D]), (
        f"nbits 0x1D00FFFF must serialise little-endian, got {header[72:76].hex()}"
    )


def test_nonce_packet_round_trips_and_keeps_the_nonce():
    """A miner's NONCE comes back with its job id and nonce intact."""
    job_id, nonce = 0xDEADBEEF, 0xA5A5_1234
    packet = encode_nonce(job_id, nonce, extranonce2=0x11223344, ntime=0x67000000,
                          sender_id=7)
    pkt = unpack_packet(packet)
    assert pkt["msg_type"] == MSG_NONCE
    assert pkt["payload_len"] == 16, "a NONCE payload is fixed at 16 bytes"
    assert pkt["sender_id"] == 7
    got_job, got_nonce = decode_nonce_payload(pkt["payload"])
    assert (got_job, got_nonce) == (job_id, nonce), (
        f"nonce round trip gave job={got_job:#x} nonce={got_nonce:#x}, want "
        f"job={job_id:#x} nonce={nonce:#x}"
    )


def test_payment_packet_is_a_distinct_type_on_the_same_framing():
    """PAYMENT shares the framing but is not a share; the type byte says so."""
    token = b"cashuB" + bytes(range(60))
    packet = pack_packet(MSG_PAYMENT, 0, 4, 1, token)
    pkt = unpack_packet(packet)
    assert pkt["msg_type"] == MSG_PAYMENT
    assert pkt["payload"] == token


def test_empty_payload_is_the_minimum_packet():
    packet = pack_packet(MSG_TEMPLATE, 0, 4, 0, b"")
    assert len(packet) == EHASH_MIN_PACKET_SIZE == 11
    assert unpack_packet(packet)["payload_len"] == 0


# --------------------------------------------------------------------------
# Corruption — the CRC is the whole point
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "byte_index,allowed",
    [
        (0, {ERR_BAD_MSG_TYPE}),                       # msg_type -> unknown type
        (1, {ERR_CRC_MISMATCH}),                      # hop_count
        (3, {ERR_CRC_MISMATCH}),                      # sender_id high byte
        (8, {ERR_INVALID_PACKET}),                    # payload_len low byte -> length runs past buffer
        (9, {ERR_CRC_MISMATCH}),                      # first payload byte
        (40, {ERR_CRC_MISMATCH}),                     # prevhash
        (84, {ERR_CRC_MISMATCH}),                     # last payload byte
    ],
)
def test_a_single_corrupted_byte_fails_the_crc(byte_index, allowed):
    """Flip one bit anywhere in header or payload -> refused, with a named reason.

    Byte 8 is the low byte of ``payload_len``: corrupting it makes the packet
    claim to be longer than it is, so the C refuses on length before it reaches
    the CRC (``EHASH_ERR_INVALID_PACKET``). Every other byte in the covered
    region must be caught by the checksum itself. Both outcomes are refusals —
    the point is that neither is accepted.
    """
    packet = bytearray(encode_template(SAMPLE_JOB, 1))
    assert byte_index < len(packet) - 2, "test bug: index is inside the CRC trailer"
    packet[byte_index] ^= 0x01

    with pytest.raises(PacketError) as exc:
        unpack_packet(bytes(packet))
    assert exc.value.code in allowed, (
        f"byte {byte_index} corrupted: got error {exc.value.code}, want one of "
        f"{sorted(allowed)}"
    )


def test_a_corrupted_crc_trailer_itself_is_caught():
    packet = bytearray(encode_template(SAMPLE_JOB, 1))
    packet[-1] ^= 0xFF
    with pytest.raises(PacketError) as exc:
        unpack_packet(bytes(packet))
    assert exc.value.code == ERR_CRC_MISMATCH


def test_truncation_is_refused_not_guessed():
    packet = encode_template(SAMPLE_JOB, 1)
    for cut in (EHASH_HEADER_SIZE - 1, EHASH_HEADER_SIZE, len(packet) - 1):
        with pytest.raises(PacketError) as exc:
            unpack_packet(packet[:cut])
        assert exc.value.code == ERR_INVALID_PACKET, (
            f"truncated to {cut} bytes: got error {exc.value.code}, want "
            f"{ERR_INVALID_PACKET}. A short buffer must never parse."
        )


def test_a_non_nonce_payload_is_not_a_share():
    """Exactly 16 bytes: a longer payload means the peers disagree, don't guess."""
    with pytest.raises(PacketError) as exc:
        decode_nonce_payload(b"\x00" * 17)
    assert exc.value.code == ERR_INVALID_PACKET
    with pytest.raises(PacketError):
        decode_nonce_payload(b"\x00" * 15)


def test_an_unknown_message_type_cannot_be_packed():
    with pytest.raises(PacketError) as exc:
        pack_packet(0x7F, 0, 4, 1, b"")
    assert exc.value.code == ERR_BAD_MSG_TYPE


# --------------------------------------------------------------------------
# Cross-check against the real C, when a checkout is available
# --------------------------------------------------------------------------

_DRIVER = textwrap.dedent(
    """
    #include <stdio.h>
    #include <stdint.h>
    #include <string.h>
    #include "ehash_relay.h"

    int main(void) {
        uint8_t payload[76];
        for (int i = 0; i < 76; i++) payload[i] = (uint8_t)(i * 7 + 3);
        uint8_t buf[128];
        int n = ehash_packet_pack(EHASH_MSG_TEMPLATE, 0, 4, 0x42, payload, 76, buf, sizeof buf);
        if (n <= 0) { printf("PACK_FAILED %d\\n", n); return 1; }
        printf("LEN %d\\n", n);
        for (int i = 0; i < n; i++) printf("%02x", buf[i]);
        printf("\\nCRC123456789 %04x\\n", ehash_packet_calc_crc((const uint8_t *)"123456789", 9));

        buf[20] ^= 0x01;
        ehash_packet_t pkt;
        int rc = ehash_packet_unpack(buf, (size_t)n, &pkt);
        printf("CORRUPT_RC %d\\n", rc);
        return 0;
    }
    """
)


@pytest.fixture(scope="module")
def c_reference(tmp_path_factory):
    """Compile the real ehash_relay.c and run it. Skip loudly when unavailable."""
    src_root = _find_esp32_src()
    if not src_root:
        pytest.skip(
            "TOLLGATE_ESP32_SRC not set and no tollgate-esp32 checkout was found "
            "beside this repo or under ~/repos or ~/worktrees, so the Python port "
            "could not be compared with components/ehash_relay/src/ehash_relay.c. "
            "The port's own tests ran; this comparison did not."
        )
    root = Path(src_root)
    relay_c = root / "components/ehash_relay/src/ehash_relay.c"
    relay_h = root / "components/ehash_relay/include"
    if not relay_c.is_file():
        pytest.skip(f"TOLLGATE_ESP32_SRC={root} has no {relay_c.relative_to(root)}")
    cc = shutil.which("cc") or shutil.which("gcc")
    if not cc:
        pytest.skip("no C compiler (cc/gcc) on PATH to build the reference")

    tmp = tmp_path_factory.mktemp("ehash_c")
    driver = tmp / "driver.c"
    driver.write_text(_DRIVER)
    binary = tmp / "driver"
    build = subprocess.run(
        [cc, "-std=c99", "-Wall", "-I", str(relay_h), str(driver), str(relay_c),
         "-o", str(binary)],
        capture_output=True, text=True, timeout=120,
    )
    assert build.returncode == 0, (
        f"the reference C did not compile:\n{build.stdout}\n{build.stderr}"
    )
    run = subprocess.run([str(binary)], capture_output=True, text=True, timeout=60)
    assert run.returncode == 0, f"reference driver failed:\n{run.stdout}\n{run.stderr}"
    return run.stdout


def test_c_port_agrees_with_the_reference_implementation(c_reference):
    """The Python port and the C produce the same bytes and the same verdicts."""
    parts = c_reference.strip().splitlines()
    length = int(parts[0].split()[1])
    c_bytes = bytes.fromhex(parts[1].strip())
    c_crc = int(parts[2].split()[1], 16)
    c_corrupt_rc = int(parts[3].split()[1])

    assert c_crc == crc16_ccitt(b"123456789"), (
        f"published check value disagrees: C 0x{c_crc:04x}, Python "
        f"0x{crc16_ccitt(b'123456789'):04x}"
    )
    assert c_corrupt_rc == ERR_CRC_MISMATCH, (
        f"the C did not reject a corrupted byte: return code {c_corrupt_rc}. "
        f"Either the corruption landed in the type byte or the C's CRC is broken."
    )

    payload = bytes((i * 7 + 3) & 0xFF for i in range(76))
    python_bytes = pack_packet(MSG_TEMPLATE, 0, 4, 0x42, payload)
    assert len(python_bytes) == length == len(c_bytes)
    assert python_bytes == c_bytes, (
        "the Python port and the C disagree byte for byte.\n"
        f"  python: {python_bytes.hex()}\n"
        f"  C     : {c_bytes.hex()}"
    )


# --------------------------------------------------------------------------
# Static drift check: does the C source still say what this port assumes?
# --------------------------------------------------------------------------

_ESP32_SRC_HINT = (
    "Set TOLLGATE_ESP32_SRC=/path/to/tollgate-esp32 to enable the source checks. "
    "Without it nothing was compared against the firmware."
)


@pytest.fixture(scope="module")
def esp32_src() -> Path:
    root = _find_esp32_src()
    if not root:
        pytest.skip(f"TOLLGATE_ESP32_SRC not set and no checkout found. {_ESP32_SRC_HINT}")
    path = Path(root)
    if not (path / "main" / "tollgate_api.c").is_file():
        pytest.skip(f"{path} has no main/tollgate_api.c. {_ESP32_SRC_HINT}")
    return path


def _find_esp32_src() -> str:
    """The configured checkout, or one sitting in the usual places.

    Probing matters because the source comparison is the only cross-implementation
    check that needs no board, and a skip reading "not set" while the tree is right
    there quietly costs that check.
    """
    explicit = os.environ.get("TOLLGATE_ESP32_SRC", "").strip()
    if explicit:
        return explicit
    here = Path(__file__).resolve()
    for cand in (
        here.parents[3] / "tollgate-esp32",   # sibling of this repo
        Path.home() / "repos/tollgate-esp32",
        Path.home() / "worktrees/tollgate-esp32",
    ):
        if (cand / "main" / "tollgate_api.c").is_file():
            return str(cand)
    return ""


def test_the_api_source_still_uses_the_error_strings_this_contract_pins(esp32_src):
    """If the firmware rewords an error, this fails before a board run does."""
    source = (esp32_src / "main" / "tollgate_api.c").read_text(errors="replace")
    # The C writes these as escaped JSON inside C string literals, so the
    # backslashes are not part of the wire text; strip them before matching.
    normalized = source.replace('\\"', '"')
    for literal in ('"error":"no job"', '"error":"invalid body"',
                    '"error":"invalid json"', '"error":"missing fields"',
                    '"error":"stale job"'):
        assert literal in normalized, (
            f"main/tollgate_api.c no longer emits {literal}. The contract in "
            f"mining_contract.py pins that exact string; one of the two moved."
        )
    assert '"accepted"' in normalized and '"hashrate_ghs"' in normalized, (
        "the share response fields are no longer named accepted/hashrate_ghs in "
        "main/tollgate_api.c"
    )


def test_the_api_source_still_caps_the_share_body_at_the_same_size(esp32_src):
    source = (esp32_src / "main" / "tollgate_api.c").read_text(errors="replace")
    assert "content_len > 512" in source, (
        "the share size gate moved. mining_contract.MAX_SHARE_BODY (512) must "
        "match main/tollgate_api.c or the oversized-body test tests nothing."
    )


def test_the_relay_header_still_describes_a_nine_byte_header_and_crc16(esp32_src):
    header = (esp32_src / "components/ehash_relay/include/ehash_relay.h").read_text(
        errors="replace"
    )
    assert "#define EHASH_HEADER_SIZE       9" in header, (
        "EHASH_HEADER_SIZE is no longer 9; the Python port assumes 9-byte headers"
    )
    assert "#define EHASH_MSG_TEMPLATE      0x01" in header
    assert "#define EHASH_MSG_NONCE         0x02" in header
    assert "#define EHASH_MSG_PAYMENT       0x03" in header
    assert "0x1021" in header, "the CRC16 polynomial is no longer documented as 0x1021"
