#!/usr/bin/env python3
"""UDP offered to a payer at a fixed rate, and what arrived (E3's part b).

  tg-v2-hw-8h-udp.py recv [ADDR@]PORT SECS               in the payer's namespace: what arrives on PORT in SECS
  tg-v2-hw-8h-udp.py send SRC ADDR PORT RATE_BPS SECS [SIZE=1400]   at the origin: SIZE-byte datagrams, RATE bytes/s

recv → `udp_received=B datagrams=N Bps=R seconds=S` (Bps between the first and the last datagram)
send → `udp_sent=B datagrams=N Bps=R seconds=S`
"""
from __future__ import annotations

import socket
import sys
import time


def recv(spec: str, secs: float) -> int:
    addr, port = ("0.0.0.0", spec) if "@" not in spec else spec.rsplit("@", 1)
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4 << 20)
    s.bind((addr, int(port)))
    s.settimeout(0.2)
    end = time.monotonic() + secs
    n = got = 0
    first = last = 0.0
    while time.monotonic() < end:
        try:
            d = s.recv(65535)
        except TimeoutError:
            continue
        now = time.monotonic()
        if not n:
            first = now
        last = now
        n += 1
        got += len(d)
    span = last - first
    print(f"udp_received={got} datagrams={n} Bps={int(got / span) if span > 0.5 else 0} seconds={span:.2f}")
    return 0


def send(src: str, addr: str, port: int, rate: int, secs: float, size: int) -> int:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 4 << 20)
    s.bind((src, 0))
    payload = b"\0" * size
    t0 = time.monotonic()
    end = t0 + secs
    n = 0
    while True:
        now = time.monotonic()
        if now >= end:
            break
        want = int((now - t0) * rate / size)
        while n < want:
            s.sendto(payload, (addr, port))
            n += 1
        time.sleep(0.001)
    span = time.monotonic() - t0
    print(f"udp_sent={n * size} datagrams={n} Bps={int(n * size / span)} seconds={span:.2f}")
    return 0


def main(argv: list[str]) -> int:
    try:
        if len(argv) == 4 and argv[1] == "recv":
            return recv(argv[2], float(argv[3]))
        if len(argv) in (7, 8) and argv[1] == "send":
            return send(argv[2], argv[3], int(argv[4]), int(argv[5]), float(argv[6]), int(argv[7]) if len(argv) == 8 else 1400)
    except ValueError:
        pass
    sys.exit(__doc__)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
