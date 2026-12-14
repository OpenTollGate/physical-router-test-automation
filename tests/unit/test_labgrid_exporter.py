"""Unit tests for the labgrid bench metrics exporter (reachability probe).

The exporter shells out to `labgrid-client`; these tests replace `_run` and
`_probe`, so they need neither a coordinator nor a bench. They pin the metric
shape the Grafana dashboard and alerts consume:

    labgrid_place_reachable{place,address,port}      0|1
    labgrid_place_serial{place}                      0|1
    labgrid_place_available{place,transport}         0|1
    labgrid_place_status{place,...,reachable=...}    1
"""

from __future__ import annotations

import importlib.util
import socket
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "bench" / "labgrid_exporter.py"


def load_exporter():
    spec = importlib.util.spec_from_file_location("labgrid_exporter", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


def show_network(place: str, address: str, acquired: str = "None") -> str:
    return f"""Place '{place}':
  tags: host=x280.fips, lan_ip=192.168.50.205, serial=BG046H5F
  acquired: {acquired}
Matching resource 'NetworkService' (x280/{place}/NetworkService/NetworkService):
  {{'acquired': None,
   'avail': True,
   'cls': 'NetworkService',
   'params': {{'address': '{address}',
              'extra': {{'proxy': 'x280', 'proxy_required': True}},
              'port': 22,
              'username': 'root'}}}}
Matching resource 'RawSerialPort' (x280/{place}/NetworkSerialPort/RawSerialPort):
  {{'acquired': None, 'avail': True, 'cls': 'NetworkSerialPort',
   'params': {{'extra': {{'path': '/dev/serial/by-id/x', 'proxy': 'x280'}},
              'host': 'x280.fips', 'port': 47805, 'speed': 115200}}}}
"""


def show_serial_only(place: str) -> str:
    return f"""Place '{place}':
  acquired: None
Matching resource 'RawSerialPort' (x280/{place}/NetworkSerialPort/RawSerialPort):
  {{'acquired': None, 'avail': True, 'cls': 'NetworkSerialPort',
   'params': {{'extra': {{'path': '/dev/serial/by-id/x', 'proxy': 'x280'}},
              'host': 'x280.fips', 'port': 47806, 'speed': 115200}}}}
"""


def install_bench(monkeypatch, mod, places, show_by_place, probes):
    def fake_run(args):
        if args == ["places"]:
            return 0, "\n".join(places) + "\n"
        place = args[1]
        return 0, show_by_place[place]

    monkeypatch.setattr(mod, "_run", fake_run)
    monkeypatch.setattr(mod, "_probe", lambda address, port: probes.get((address, port), 0))


def test_collect_marks_reachable_and_available(monkeypatch):
    mod = load_exporter()
    install_bench(
        monkeypatch,
        mod,
        ["gl-mt3000"],
        {"gl-mt3000": show_network("gl-mt3000", "192.168.98.1")},
        {("192.168.98.1", 22): 1},
    )
    out = "\n".join(mod.collect())
    assert 'labgrid_place_reachable{place="gl-mt3000",address="192.168.98.1",port="22"} 1' in out
    assert 'labgrid_place_serial{place="gl-mt3000"} 1' in out
    assert 'labgrid_place_available{place="gl-mt3000",transport="network"} 1' in out
    assert (
        'labgrid_place_status{place="gl-mt3000",address="192.168.98.1",'
        'transport="network",reachable="1",available="1",acquired="0",acquirer=""} 1'
    ) in out


def test_collect_unreachable_is_not_available(monkeypatch):
    mod = load_exporter()
    install_bench(
        monkeypatch,
        mod,
        ["gl-mt3000"],
        {"gl-mt3000": show_network("gl-mt3000", "192.168.50.219")},
        {("192.168.50.219", 22): 0},
    )
    out = "\n".join(mod.collect())
    assert 'labgrid_place_reachable{place="gl-mt3000",address="192.168.50.219",port="22"} 0' in out
    assert 'labgrid_place_available{place="gl-mt3000",transport="network"} 0' in out
    assert 'reachable="0",available="0"' in out


def test_collect_serial_only_is_available_and_has_no_reachable_series(monkeypatch):
    mod = load_exporter()
    install_bench(
        monkeypatch,
        mod,
        ["tollgate-af92"],
        {"tollgate-af92": show_serial_only("tollgate-af92")},
        {},
    )
    out = "\n".join(mod.collect())
    assert 'labgrid_place_serial{place="tollgate-af92"} 1' in out
    assert 'labgrid_place_available{place="tollgate-af92",transport="serial"} 1' in out
    assert 'labgrid_place_reachable{place="tollgate-af92"' not in out


def test_collect_leased_place_is_not_available(monkeypatch):
    mod = load_exporter()
    install_bench(
        monkeypatch,
        mod,
        ["gl-mt3000"],
        {"gl-mt3000": show_network("gl-mt3000", "192.168.98.1", acquired="x280/c08r4d0r")},
        {("192.168.98.1", 22): 1},
    )
    out = "\n".join(mod.collect())
    assert 'labgrid_place_acquired{place="gl-mt3000",acquirer="x280/c08r4d0r"} 1' in out
    assert 'labgrid_place_available{place="gl-mt3000",transport="network"} 0' in out
    assert 'acquired="1",acquirer="x280/c08r4d0r"' in out


def test_probe_closed_port_is_zero():
    mod = load_exporter()
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    assert mod._probe("127.0.0.1", port) == 0


def test_probe_open_port_is_one():
    mod = load_exporter()
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    port = server.getsockname()[1]
    try:
        assert mod._probe("127.0.0.1", port) == 1
    finally:
        server.close()
