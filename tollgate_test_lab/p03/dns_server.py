"""Container-local authoritative/recursive DNS server for T12-T15.

The server is deliberately small and dependency-free.  It binds only to a
loopback address inside the disposable lab container and writes one JSON
record per received query to a root-only log file.  It supports:

* ``upstream``: authoritative local zone for the three Taler lab hostnames;
* ``forward``: caching resolver that forwards to the local upstream server;
* ``local_only``: resolver that answers the local zone and returns NXDOMAIN
  for every other name without any upstream/forwarding path;
* ``fail_all``: resolver that returns NXDOMAIN for every name (bounded
  failed-resolution comparison).

The query log is the independent DNS measurement source; HTTP reachability
is measured separately from nginx access logs and active probe outcomes.
"""

from __future__ import annotations

import json
import signal
import socket
import struct
import sys
import threading
import time
from pathlib import Path

QTYPE_A = 1
QTYPE_AAAA = 28
RCODE_NOERROR = 0
RCODE_SERVFAIL = 2
RCODE_NXDOMAIN = 3
RCODE_NAMES = {
    RCODE_NOERROR: "NOERROR",
    RCODE_SERVFAIL: "SERVFAIL",
    RCODE_NXDOMAIN: "NXDOMAIN",
}


def encode_name(name: str) -> bytes:
    labels = [label for label in name.rstrip(".").split(".") if label]
    out = bytearray()
    for label in labels:
        raw = label.encode("ascii")
        if len(raw) > 63:
            raise ValueError("DNS label too long")
        out.append(len(raw))
        out.extend(raw)
    out.append(0)
    return bytes(out)


def _skip_name(data: bytes, offset: int) -> int:
    seen = 0
    while True:
        if offset >= len(data):
            raise ValueError("truncated DNS name")
        length = data[offset]
        offset += 1
        if length & 0xC0 == 0xC0:
            return offset + 1
        if length == 0:
            return offset
        offset += length
        seen += 1
        if seen > 128:
            raise ValueError("DNS name too long")


def parse_query(data: bytes) -> tuple[int, int, str, int, int, int]:
    if len(data) < 12:
        raise ValueError("DNS query shorter than header")
    tid, flags, qdcount, _ancount, _nscount, _arcount = struct.unpack(
        "!HHHHHH", data[:12]
    )
    if qdcount != 1:
        raise ValueError("DNS query must contain exactly one question")
    offset = 12
    labels: list[str] = []
    while True:
        length = data[offset]
        offset += 1
        if length & 0xC0:
            raise ValueError("compressed query names are unsupported")
        if length == 0:
            break
        labels.append(data[offset : offset + length].decode("ascii", errors="replace"))
        offset += length
    qtype, qclass = struct.unpack("!HH", data[offset : offset + 4])
    question_end = offset + 4
    return tid, flags, ".".join(labels).lower(), qtype, qclass, question_end


def build_query(tid: int, qname: str, qtype: int) -> bytes:
    header = struct.pack("!HHHHHH", tid, 0x0100, 1, 0, 0, 0)
    return header + encode_name(qname) + struct.pack("!HH", qtype, 1)


def parse_response(data: bytes) -> tuple[int, list[tuple[int, bytes, int]]]:
    if len(data) < 12:
        raise ValueError("DNS response shorter than header")
    _tid, flags, qdcount, ancount, _nscount, _arcount = struct.unpack(
        "!HHHHHH", data[:12]
    )
    rcode = flags & 0xF
    offset = 12
    for _ in range(qdcount):
        offset = _skip_name(data, offset) + 4
    answers: list[tuple[int, bytes, int]] = []
    for _ in range(ancount):
        offset = _skip_name(data, offset)
        rtype, _rclass, ttl, rdlen = struct.unpack("!HHIH", data[offset : offset + 10])
        offset += 10
        rdata = data[offset : offset + rdlen]
        offset += rdlen
        answers.append((rtype, rdata, ttl))
    return rcode, answers


def build_response(
    query: bytes,
    question_end: int,
    *,
    rcode: int,
    answers: list[tuple[int, bytes, int]],
    aa: bool,
    ra: bool,
    ttl: int,
) -> bytes:
    tid, qflags = struct.unpack("!HH", query[:4])
    flags = 0x8000
    if aa:
        flags |= 0x0400
    if qflags & 0x0100:
        flags |= 0x0100
    if ra:
        flags |= 0x0080
    flags |= rcode & 0xF
    question = query[12:question_end]
    header = struct.pack("!HHHHHH", tid, flags, 1, len(answers), 0, 0)
    body = bytearray(header)
    body.extend(question)
    for rtype, rdata, answer_ttl in answers:
        body.extend(struct.pack("!HHHIH", 0xC00C, rtype, 1, answer_ttl or ttl, len(rdata)))
        body.extend(rdata)
    return bytes(body)


def _answer_ips(answers: list[tuple[int, bytes, int]]) -> list[str]:
    ips: list[str] = []
    for rtype, rdata, _ttl in answers:
        if rtype == QTYPE_A and len(rdata) == 4:
            ips.append(socket.inet_ntop(socket.AF_INET, rdata))
        elif rtype == QTYPE_AAAA and len(rdata) == 16:
            ips.append(socket.inet_ntop(socket.AF_INET6, rdata))
    return ips


class DnsServer:
    def __init__(self, config: dict[str, object]) -> None:
        self.mode = str(config["mode"])
        self.role = str(config.get("role") or self.mode)
        self.bind = str(config["bind"])
        self.port = int(config.get("port", 53))
        records = config.get("records") or {}
        self.records: dict[str, str] = {
            str(name).lower(): str(ip) for name, ip in records.items()
        }
        self.ttl = int(config.get("ttl", 120))
        self.upstream_host = config.get("upstream_host")
        self.upstream_port = int(config.get("upstream_port", 53))
        self.upstream_timeout = float(config.get("upstream_timeout", 2.0))
        self.log_path = Path(str(config["log_path"]))
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self.log_path.touch(mode=0o600, exist_ok=True)
        self.log_lock = threading.Lock()
        self.cache_lock = threading.Lock()
        self.cache: dict[tuple[str, int], dict[str, object]] = {}
        self.stop_event = threading.Event()
        self.sockets: list[socket.socket] = []

    def log(self, entry: dict[str, object]) -> None:
        line = json.dumps(entry, sort_keys=True)
        with self.log_lock:
            with self.log_path.open("a", encoding="utf-8") as handle:
                handle.write(line + "\n")

    def _local_authoritative(
        self, qname: str, qtype: int
    ) -> tuple[int, list[tuple[int, bytes, int]]]:
        if self.mode == "fail_all":
            return RCODE_NXDOMAIN, []
        ip = self.records.get(qname)
        if ip is None:
            return RCODE_NXDOMAIN, []
        if qtype == QTYPE_A:
            packed = socket.inet_aton(ip)
            if ":" not in ip:
                return RCODE_NOERROR, [(QTYPE_A, packed, self.ttl)]
            return RCODE_NOERROR, []
        if qtype == QTYPE_AAAA:
            try:
                packed6 = socket.inet_pton(socket.AF_INET6, ip)
            except OSError:
                return RCODE_NOERROR, []
            if ":" in ip:
                return RCODE_NOERROR, [(QTYPE_AAAA, packed6, self.ttl)]
            return RCODE_NOERROR, []
        return RCODE_NOERROR, []

    def _query_upstream(
        self, qname: str, qtype: int
    ) -> tuple[int, list[tuple[int, bytes, int]]]:
        if not self.upstream_host:
            return RCODE_SERVFAIL, []
        tid = int(time.monotonic_ns() & 0xFFFF)
        query = build_query(tid, qname, qtype)
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.settimeout(self.upstream_timeout)
            sock.sendto(query, (str(self.upstream_host), self.upstream_port))
            data, _addr = sock.recvfrom(4096)
            return parse_response(data)
        except (OSError, ValueError):
            return RCODE_SERVFAIL, []
        finally:
            sock.close()

    def _forward(
        self, qname: str, qtype: int
    ) -> tuple[int, list[tuple[int, bytes, int]], bool, bool, str | None]:
        key = (qname, qtype)
        now = time.monotonic()
        with self.cache_lock:
            cached = self.cache.get(key)
            if cached is not None and float(cached["expires_at"]) > now:
                return (
                    int(cached["rcode"]),
                    list(cached["answers"]),
                    True,
                    False,
                    None,
                )
        rcode, answers = self._query_upstream(qname, qtype)
        error = None if rcode != RCODE_SERVFAIL else "upstream_query_failed"
        if rcode != RCODE_SERVFAIL:
            cache_answers = [(rtype, rdata, self.ttl) for rtype, rdata, _ttl in answers]
            with self.cache_lock:
                self.cache[key] = {
                    "expires_at": time.monotonic() + self.ttl,
                    "rcode": rcode,
                    "answers": cache_answers,
                }
        return rcode, answers, False, True, error

    def _resolve(
        self, qname: str, qtype: int
    ) -> tuple[int, list[tuple[int, bytes, int]], bool | None, bool | None, bool, bool, bool, str | None]:
        if self.mode == "upstream":
            rcode, answers = self._local_authoritative(qname, qtype)
            return rcode, answers, None, None, False, True, False, None
        if self.mode in {"local_only", "fail_all"}:
            rcode, answers = self._local_authoritative(qname, qtype)
            return rcode, answers, None, None, False, False, True, None
        if self.mode == "forward":
            rcode, answers, hit, forwarded, error = self._forward(qname, qtype)
            return rcode, answers, hit, not hit, forwarded, False, True, error
        return RCODE_SERVFAIL, [], None, None, False, False, True, "unknown_mode"

    def handle_query(self, data: bytes, transport: str) -> bytes | None:
        started = time.monotonic()
        try:
            _tid, _flags, qname, qtype, _qclass, question_end = parse_query(data)
        except ValueError as exc:
            self.log(
                {
                    "ts": time.time(),
                    "server": self.role,
                    "mode": self.mode,
                    "transport": transport,
                    "malformed_query": True,
                    "error": str(exc)[:120],
                }
            )
            return None
        try:
            (
                rcode,
                answers,
                cache_hit,
                cache_miss,
                upstream_forwarded,
                aa,
                ra,
                upstream_error,
            ) = self._resolve(qname, qtype)
            response = build_response(
                data,
                question_end,
                rcode=rcode,
                answers=answers,
                aa=aa,
                ra=ra,
                ttl=self.ttl,
            )
        except Exception as exc:  # pragma: no cover - defensive server guard
            self.log(
                {
                    "ts": time.time(),
                    "server": self.role,
                    "mode": self.mode,
                    "transport": transport,
                    "qname": qname,
                    "qtype": qtype,
                    "error": str(exc)[:200],
                }
            )
            return None
        entry: dict[str, object] = {
            "ts": time.time(),
            "server": self.role,
            "mode": self.mode,
            "transport": transport,
            "qname": qname,
            "qtype": "A" if qtype == QTYPE_A else "AAAA" if qtype == QTYPE_AAAA else str(qtype),
            "rcode": rcode,
            "rcode_name": RCODE_NAMES.get(rcode, str(rcode)),
            "answers": _answer_ips(answers),
            "answer_count": len(answers),
            "cache_hit": cache_hit,
            "cache_miss": cache_miss,
            "upstream_forwarded": upstream_forwarded,
            "upstream_error": upstream_error,
            "elapsed_ms": round((time.monotonic() - started) * 1000.0, 3),
        }
        # Log before sending so a client-observed reply always has its query
        # record already flushed to disk.
        self.log(entry)
        return response

    def _serve_udp(self, sock: socket.socket) -> None:
        sock.settimeout(0.5)
        while not self.stop_event.is_set():
            try:
                data, addr = sock.recvfrom(4096)
            except TimeoutError:
                continue
            except OSError:
                break
            response = self.handle_query(data, "udp")
            if response is not None:
                try:
                    sock.sendto(response, addr)
                except OSError:
                    pass

    def _handle_tcp_conn(self, conn: socket.socket) -> None:
        try:
            conn.settimeout(self.upstream_timeout)
            header = b""
            while len(header) < 2:
                chunk = conn.recv(2 - len(header))
                if not chunk:
                    return
                header += chunk
            length = struct.unpack("!H", header)[0]
            data = b""
            while len(data) < length:
                chunk = conn.recv(length - len(data))
                if not chunk:
                    return
                data += chunk
            response = self.handle_query(data, "tcp")
            if response is not None:
                conn.sendall(struct.pack("!H", len(response)) + response)
        except OSError:
            pass
        finally:
            try:
                conn.close()
            except OSError:
                pass

    def _serve_tcp(self, sock: socket.socket) -> None:
        sock.settimeout(0.5)
        while not self.stop_event.is_set():
            try:
                conn, _addr = sock.accept()
            except TimeoutError:
                continue
            except OSError:
                break
            threading.Thread(
                target=self._handle_tcp_conn, args=(conn,), daemon=True
            ).start()

    def serve(self) -> None:
        udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        udp.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        udp.bind((self.bind, self.port))
        tcp = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        tcp.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        tcp.bind((self.bind, self.port))
        tcp.listen(64)
        self.sockets = [udp, tcp]

        def request_stop(_signum: int, _frame: object) -> None:
            self.stop_event.set()

        signal.signal(signal.SIGTERM, request_stop)
        signal.signal(signal.SIGINT, request_stop)
        threads = [
            threading.Thread(target=self._serve_udp, args=(udp,), daemon=True),
            threading.Thread(target=self._serve_tcp, args=(tcp,), daemon=True),
        ]
        for thread in threads:
            thread.start()
        while not self.stop_event.is_set():
            time.sleep(0.1)
        for sock in self.sockets:
            try:
                sock.close()
            except OSError:
                pass
        for thread in threads:
            thread.join(timeout=1.0)


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        sys.stderr.write("usage: dns_server.py <json-config>\n")
        return 2
    config = json.loads(argv[1])
    if not isinstance(config, dict):
        sys.stderr.write("invalid configuration\n")
        return 2
    DnsServer(config).serve()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
