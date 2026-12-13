# Bond E2E live fixture

Status: **exercised live 2026-12-13** on `x280` with a remote client (`x240`).
This is a test fixture, not production settlement.

## Where this belongs

- **PRTA (here):** the ephemeral bond E2E fixture — test mint, local Nostr
  relay, `ss-manager` lab ports, bond session endpoint, and the client-side
  checks. It is test-only and tied to the router test programme.
- **`tollgate-infrastructure-kit`:** long-lived/shared mints, relays, and the
  control plane. It owns the `testnut` and `tollgate_ingress` roles.
- **`tg-mptcp-server`:** the server session endpoint and settlement adapters.
- **No dedicated repo.** A third repo would duplicate ownership and drift.

## Topology

```text
x240 (client) ── 192.168.2.0/24 ──► x280 (fixture host)
  cdk-cli / ss-local                 ├─ testnut (real HTTPS)  ─┐
                                     ├─ nak relay             :7777
                                     ├─ ss-manager            UNIX socket, 20000-29999
                                     └─ bond session endpoint :2121
                                           │ per-session ss-server port
                                           ▼
                                        internet egress

testserver2 (23.182.128.51)
  ├─ testnut.orangesync.tech   cdk-mintd fakewallet :8091
  ├─ tollgate-ingress          uvicorn :8099 (bearer auth)
  └─ Caddy                     public TLS when ACME permits
```

The management path used here is `192.168.2.201` (USB Ethernet). The host's
WiFi `192.168.2.12` exists but its SSH is filtered by the host firewall; use
the USB address.

## Services

| Service | Where | Notes |
|---|---|---|
| Testnut mint | `testserver2`, container `mint-testnut` | `cdk-mintd-grpc:0.17.3`, fakewallet, loopback `:8091`, management `:50058`; `https://testnut.orangesync.tech` |
| Control plane | `testserver2`, `tollgate-ingress.service` | pinned `tollgate-ingress`, loopback `:8099`, required bearer token, `cdk-redeem.sh` |
| Nostr relay | `x280`, `bond-relay.service` | `nak serve --hostname 0.0.0.0 --port 7777` |
| SS manager | `x280`, `ss-manager-lab.service` | `--manager-address /run/ss-manager-lab/manager.sock`; per-session ports 20000-29999 |
| Bond session | `x280`, `bond-session-lab.service` | `bond_session.py` on `:2121`; SQLite journal `/var/lib/tg-meter/bond-sessions.db` |
| Advert | `/etc/tollgate/bond-advert.json` | signed kind-10021, served at `GET /` |

The fixture uses a **no-op budget adapter** so a live run cannot drop the
host's own traffic. The production budget adapter (`tg_meter.py`) is
unit-tested in `tg-mptcp-server`; when used, scope the rule to the per-session
proxy port in **both** directions. A broad `ip saddr <host>` rule on the host's
own address dropped its outbound SSH once the quota was spent — observed and
reverted during this run.

## Settlement paths

Both adapters live in `tg-mptcp-server` and are selected with
`BOND_SESSION_REDEEM_COMMAND`.

### Direct mint (`bond-redeem-cdk.sh`)

1. `cdk-cli decode-token` validates the mint and face value.
2. `cdk-cli receive --allow-untrusted` claims the token into the server wallet.
3. `allotment = received_sat * BOND_CDK_BYTES_PER_SAT`.

Steady state on `x280`:

```sh
BOND_SESSION_REDEEM_COMMAND=/opt/tollgate-bond/bond-redeem-cdk.sh
BOND_CDK_CLI=/usr/local/bin/cdk-cli
BOND_CDK_WALLET=/var/lib/tollgate/cdk-wallet
BOND_CDK_MINT=https://testnut.orangesync.tech
BOND_CDK_BYTES_PER_SAT=1048576
```

### Ingress (`bond-redeem-ingress.sh`)

1. Quote → commit → receipt against `tollgate-ingress`.
2. Settle the receipt with the token; only `state=settled` grants.
3. `allotment = receipt_msat * BOND_INGRESS_BYTES_PER_SAT / 1000`.

The adapter config is kept at `/etc/tollgate/bond-session-ingress.env` on
`x280`. The control-plane bearer token is in
`/etc/tollgate/ingress.env` on `testserver2`.

## Signed advert

The advert is generated on the fixture host and points at the real test mint:

```sh
bond-advert.py \
  --endpoint 192.168.2.201:20000 \
  --mint https://testnut.orangesync.tech \
  --sec-file /etc/tollgate/bond-advert.nsec \
  --out /etc/tollgate/bond-advert.json \
  --relay ws://127.0.0.1:7777
```

It carries:

```json
["metric","bytes"], ["step_size","1048576"],
["price_per_step","cashu","1","sat","https://testnut.orangesync.tech","1"],
["capability","bonding"], ["bonding","mptcp"],
["endpoint","192.168.2.201:20000"], ["accounting","tunnel-bytes"]
```

`nak verify` accepts it; `nak req -k 10021 ws://192.168.2.201:7777` from the
client returns the same event.

## Live evidence

Client `x240` in both runs:

1. Minted a real token with `cdk-cli -w <wallet> mint https://testnut.orangesync.tech 1`.
2. Created a token with `cdk-cli ... send` (V4, 382 chars).
3. Posted it to `http://192.168.2.201:2121/`.
4. Started `ss-local` with the returned endpoint/credential and checked egress.

Direct-mint run:

```json
{"session_id":"bond-c1d8b1eae201b7e9","client_ip":"192.168.2.4",
 "endpoint":"192.168.2.201:29585","method":"chacha20-ietf-poly1305",
 "allotment":1048576,"metric":"bytes","state":"active"}
```

```text
socks egress:  80.187.120.102   (x280's WAN)
direct egress: 167.235.218.44   (x240's own WAN)
```

Ingress run (same client, `bond-redeem-ingress.sh` active on `x280`):

```json
{"session_id":"bond-0743fc4d5690ffab","client_ip":"192.168.2.4",
 "endpoint":"192.168.2.201:27451","method":"chacha20-ietf-poly1305",
 "allotment":1048576,"metric":"bytes","state":"active"}
```

The control plane recorded the settlement:

```text
{"receipt":"receipt-97ede2a6087f4ed6","state":"settled",
 "mint":"https://testnut.orangesync.tech","amount_msat":1000,
 "detail":"cdk receive 1 sat"}
```

A replayed token returns the same active session (idempotent retry) and does
not create a second payment. A token from another mint is rejected by the
adapter before it reaches the wallet.

## Public TLS / FIPS note

The control plane's public vhost is deployed, but Let's Encrypt rate-limited
new certificates for `orangesync.tech` during this run (50 certs/168h). Caddy
keeps retrying and will obtain `ingress.orangesync.tech` after the window
(`retry after 2026-12-14 00:28 UTC`). The role treats the public probe as
best-effort for that reason.

For the ingress-path test before the certificate existed, `x280` reached the
loopback-bound API over the FIPS mesh:

- `socat` on `testserver2` bound the FIPS address port `17443` to
  `127.0.0.1:8099` (systemd transient unit `tg-ingress-fips`).
- `table inet fips` is an explicit port allowlist on `testserver2`; a scoped
  rule allowed `fd36:3c0f:d6f:8029:ea50:958b:672e:bb0` (x280) to `17443`.
- `BOND_INGRESS_URL=http://[fdfd:c0e5:...:7149]:17443` in the ingress env.

Both the socat unit and the nft rule are test-only and must be recreated after
a reboot. Prefer `https://ingress.orangesync.tech` once the certificate is
issued.

## Reproduce (abbreviated)

```sh
# testserver2 (IaC)
ansible-playbook -i inventory/hosts.yml playbooks/deploy-testnut.yml \
  -e target_hosts=vps2 -e base_domain=example.com
ansible-playbook -i inventory/hosts.yml playbooks/deploy-tollgate-ingress.yml \
  -e target_hosts=vps2 -e base_domain=example.com \
  -e tollgate_ingress_mint=https://testnut.example.com

# x280: relay + ss-manager are systemd units; the bond session points at
# /opt/tollgate-bond/{bond_session.py,bond-session-ss-manager.sh,bond-redeem-*.sh}

# client
cdk-cli -w /tmp/e2e mint https://testnut.orangesync.tech 1
TOKEN=$(printf '1\n' | cdk-cli -w /tmp/e2e send 2>/dev/null | tail -1)
curl -sS -X POST --data "$TOKEN" http://192.168.2.201:2121/
```

## Boundaries

- `testnut` is a **fakewallet** mint: it understands NUT-04/05 shapes and
  settles quotes instantly, but it is not backed by real sats. Never reuse the
  production mint's mnemonic or data.
- The fixture is deliberately on the **test LAN**, not a public server. Do not
  publish this advert or expose these ports beyond the lab.
- The relay is `nak serve` (in-memory); it is not the shared production relay.
- The control plane is test-only on `testserver2`; its bearer token must not be
  reused for production.
