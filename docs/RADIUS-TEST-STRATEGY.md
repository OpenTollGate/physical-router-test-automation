# RADIUS test strategy: fixtures, venues, and what the built-in server inherits

Plan item A2 of the opt-in RADIUS server plan (tollgate-module-basic-go
`.opencode/plan/opt-in-radius-server.md`, operator checkout). Doc-only: what
the RADIUS gateway tests look like today, what the planned built-in RADIUS
server (`src/radiusserver/`, plan items D1–D3) reuses, and what it must add.

## 1. What exists today

### Fixtures (`gateway-tests/conftest.py`)

| Fixture | What it does |
|---|---|
| `radtest` | Pipes a radclient packet (`User-Name`, `User-Password`, `Calling-Station-Id`, `NAS-IP-Address`, `NAS-Identifier`) to `radclient $TOLLGATE_GATEWAY_HOST:1812 auth $TOLLGATE_RADIUS_SECRET`. Secret defaults to `tollgate`; host defaults to `nodns.shop`. 15 s timeout; `FileNotFoundError` → skip. |
| `unique_mac` | Fresh random locally-administered MAC per test — no cross-test session coupling. |
| `gateway_ssh` | Root SSH to the gateway (`TOLLGATE_GATEWAY_SSH_USER`/`_KEY`); used to read `ledger.jsonl` wherever it lives (`find /var/lib/tollgate /opt/tollgate …`). |
| `gateway_http` | Module HTTP API on `:8091`, optional `TOLLGATE_ADMIN_TOKEN` bearer for `/metrics`. |
| `gateway_reachable` | Session-scoped autouse: SSH unreachable → whole module skips, never fails. |

Conventions every RADIUS test follows: `pytestmark = [pytest.mark.api,
pytest.mark.critical]`; skip (not fail) when `radclient` is missing
(`_skip_no_radclient`); the credential embeds a millisecond timestamp
(`lnurlwDP3qXm…`) so the MAC can be reused across tests without replay
collisions.

### What the current tests pin

- `test_radius_auth.py` — LNURLw code in **User-Name** or **User-Password**
  both accepted; **replay of the same code rejected**; a fresh code on the
  same MAC accepted again.
- `test_nasid.py` — the `ledger.jsonl` contract: every entry has a
  timestamp; auth-accept entries carry payment type, token **hash** (never
  the token), and a duration; entries group under the sending NAS-ID.
- `test_settlement.py` — settlement dry-run over the same wire.

**Important:** today's suite targets the *external*
[tollgate-auth-radius](https://github.com/Amperstrand/tollgate-auth)
deployment at `nodns.shop`. The planned built-in server changes the target,
not the fixture shape.

## 2. What the built-in server's tests reuse (D1/D2)

The fixture shape carries over unchanged: same `radtest` packet builder,
same skip-discipline, same `unique_mac` isolation, same SSH-read ledger
assertions. What changes:

| Axis | Today | Built-in server (Mode A) |
|---|---|---|
| Target | `nodns.shop:1812` | the gateway under test itself — QEMU `10.99.99.1:1812`, physical router's LAN IP |
| Secret | static `tollgate` | the per-NAS secret the packaging generates (plan item C3), surfaced to the test via env/SSH read |
| Credential | LNURLw code from the operator | **Cashu token minted in-test** from the lab mint (`http://10.99.99.2:8383` in the local venue), compacted to fit the 253-byte `User-Password` limit |
| Horizon | duration in the ledger | `Session-Timeout` in the `Access-Accept`, cross-checked against the paid-through watermark in `ledger.jsonl` |

The QEMU venue (`scripts/run-local-tests.sh`: CDK mint on
`10.99.99.2:8383`, OpenWrt gateway `10.99.99.1`, Debian client
`10.99.99.100`) is where D1/D2 run in CI; SHC and the physical GL-MT3000
re-run the same files at the other two venues.

### D1 — `gateway-tests/test_radius_cashu.py`

Reusing `_radtest`, `unique_mac`, `_skip_no_radclient`, and the ledger
finder:

1. **Valid token accepted** — mint a token at the lab mint, present it in
   `User-Password` (plus `Calling-Station-Id = unique_mac`) →
   `Access-Accept` with a `Session-Timeout` matching the ledger's
   paid-through watermark for that MAC (tolerance: a few seconds of clock
   skew).
2. **Replay rejected** — the same token a second time → `Access-Reject`
   (wallet `Receive` is the replay boundary; the server never cache-accepts).
3. **Wrong shared secret** → no Accept (radclient reports no reply/reject;
   assert never-accept).
4. **Accounting** — an `Accounting-Request` start for the granted session
   lands an entry in `ledger.jsonl` under the sending NAS-ID.

### D2 — opt-in gating

- **Default off**: with `radius.enabled` unset, port 1812 is not listening
  (`ss -uln` over `gateway_ssh`) and radclient gets silence.
- **Enable path**: set the config, restart the module → listener up, D1
  happy path green.
- **Disable path**: unset again → listener gone.
- **Lockout rule** (decision D5): with RADIUS enabled, SSH and the admin
  HTTP port (`gateway_http`) remain reachable — enabling RADIUS must never
  take down management access.

### D3 — physical venue

Same two files against a real GL-MT3000, plus a WPA2-Enterprise client
association through hostapd (the QEMU venue cannot associate). Evidence
lands in `evidence/` and `PROGRESS.md` per repo convention, bound to the
artifact sha256 and source SHA per
`docs/engineering-policy.md`.

## 3. What must NOT drift

- The credential (token or code) is never logged — assertions hash it
  (mirrors `token_log_hygiene_test.go` upstream).
- Skips for missing tooling stay skips; a red CI means a red behavior, not
  a missing binary.
- One MAC per test unless the test is explicitly about top-up/watermark
  accumulation.
- The external nodns.shop suite keeps running against tollgate-auth; the
  built-in server's suite must not depend on it.
