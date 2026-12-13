# Bond E2E live fixture

Status: **exercised live 2026-12-13** on `x280` with a remote client (`x240`).
This is a test fixture, not production settlement.

## Where this belongs

- **PRTA (here):** the ephemeral bond E2E fixture — fake/test mint, local Nostr
  relay, `ss-manager` lab ports, bond session endpoint, and the client-side
  checks. It is test-only and tied to the router test programme.
- **`tollgate-infrastructure-kit`:** long-lived/shared mints and relays. It
  already owns `cashu_mint` and `strfry`; a production mint/relay belongs there,
  not in a test fixture.
- **No dedicated repo.** The server adapters live in `tg-mptcp-server`; the
  fixture belongs with the tests, and a third repo would duplicate ownership.

## Topology

```text
x240 (client) ── 192.168.2.0/24 ──► x280 (fixture host)
  curl/ss-local                     ├─ fake Cashu mint       :3338  (podman, host network)
  nak discovery                     ├─ nak relay             :7777  (systemd)
                                    ├─ ss-manager            UNIX socket, ports 20000-29999
                                    └─ bond session endpoint :2121  (systemd)
                                          │ per-session ss-server port
                                          ▼
                                       internet egress
```

The management path used here is `192.168.2.201` (USB Ethernet). The host's
WiFi `192.168.2.12` exists but its SSH is filtered by the host firewall; use
the USB address.

## Services

| Service | Where | Notes |
|---|---|---|
| Fake Cashu mint | podman container `fake-cashu-mint-lab` | `--network host`, `-listen :3338`, `-mint-url http://192.168.2.201:3338`; test double, not a real mint |
| Nostr relay | `bond-relay.service` | `nak serve --hostname 0.0.0.0 --port 7777` |
| SS manager | `ss-manager-lab.service` | `--manager-address /run/ss-manager-lab/manager.sock`; per-session ports 20000-29999 |
| Bond session | `bond-session-lab.service` | `bond_session.py` on `:2121`; SQLite journal `/var/lib/tg-meter/bond-sessions.db` |
| Advert | `/etc/tollgate/bond-advert.json` | signed kind-10021, served at `GET /` |

The fixture uses a **no-op budget adapter** so the first live run cannot drop
the host's own traffic. The production budget adapter (`tg_meter.py`) is
unit-tested in `tg-mptcp-server`; when used, scope the rule to the per-session
proxy port in **both** directions. A broad `ip saddr <host>` rule on the host's
own address will drop its outbound SSH once the quota is spent — observed and
reverted during this run.

## Signed advert

The advert is generated on the fixture host:

```sh
bond-advert.py \
  --endpoint 192.168.2.201:20000 \
  --mint http://192.168.2.201:3338 \
  --sec-file /etc/tollgate/bond-advert.nsec \
  --out /etc/tollgate/bond-advert.json \
  --relay ws://127.0.0.1:7777
```

It carries:

```json
["metric","bytes"], ["step_size","1048576"],
["price_per_step","cashu","1","sat","http://192.168.2.201:3338","1"],
["capability","bonding"], ["bonding","mptcp"],
["endpoint","192.168.2.201:20000"], ["accounting","tunnel-bytes"]
```

`nak verify` accepted it; `nak req -k 10021 ws://192.168.2.201:7777` from the
client returned the same event.

## Live evidence

Client `x240`:

1. Fetched a token: `GET http://192.168.2.201:3338/sim/token?amount=2`.
2. Posted it to the session endpoint:

```json
{"session_id":"bond-53b83d299ae4f0ab","client_ip":"192.168.2.4",
 "endpoint":"192.168.2.201:22161","method":"chacha20-ietf-poly1305",
 "allotment":2097152,"metric":"bytes","state":"active"}
```

3. Started `ss-local` with that endpoint/credential and verified egress:

```text
socks egress: 80.187.120.102
direct egress: 80.187.120.102
```

The host-side `ss-manager` created a per-session `ss-server` port; the
credential was not written to the client config or the server state file.

## Reproduce (abbreviated)

```sh
# fixture host (x280)
sudo podman build -f cmd/fake-cashu-mint/Dockerfile -t localhost/fake-cashu-mint:lab .
sudo podman run -d --name fake-cashu-mint-lab --network host \
  localhost/fake-cashu-mint:lab -listen :3338 -mint-url http://192.168.2.201:3338

# relay + ss-manager are systemd units; bond session env/unit point at
# /opt/tollgate-bond/{bond_session.py,bond-session-ss-manager.sh,bond-redeem.sh}

# client
TOKEN=$(curl -sS "http://192.168.2.201:3338/sim/token?amount=2")
curl -sS -X POST --data "$TOKEN" http://192.168.2.201:2121/
```

## Boundaries

- The mint is the **fake-cashu-mint test double**: it checks token shape/amount,
  not a real NUT-03 swap. A real mint/control-plane token and redeem adapter is
  the deployment input; the client/server contract is the same.
- The fixture is deliberately on the **test LAN**, not a public server. Do not
  publish this advert or expose these ports beyond the lab.
- The relay is `nak serve` (in-memory); it is not the shared production relay.
