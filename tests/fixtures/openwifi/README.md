# Open-WiFi consent bench

`tests/scenarios/test_openwifi_consent.py` has two halves. The first runs
anywhere the router has the `upstream discover|publish|explain` commands. The
second — the positive admission path — needs two primitives that a test cannot
create by itself.

## 1. An HTTPS consent endpoint the router trusts

The router's Go TLS stack uses the system root store, so the bench installs its
own CA:

- a CA and a server certificate for `consent.bench` with `NotBefore` **in the
  past**. The RUT's clock is routinely a minute or two behind the machine that
  mints the certificate, and a certificate generated "now" is not yet valid
  there;
- `/etc/ssl/certs/ca-certificates.crt` gets the CA appended;
- `/etc/hosts` gets `127.0.0.1 consent.bench`;
- `/tmp/consent/consent-server` serves `/consent.json` over TLS on
  `127.0.0.1:9443`. Port 8443 is the router's own admin UI, so it is not free.

## 2. A WireGuard interface with a live handshake

`wg-cafe` peers with `wg-peer` over loopback. The ping destination is
deliberately an address that is **not** local (`10.99.9.9`, in the peer's
allowed-ips): a local destination short-circuits the tunnel and no handshake
happens.

## Provisioning

`/tmp/consent/setup.sh` on the DUT re-creates both, and the test fixture calls
it before each case so a run does not depend on how long ago the bench was set
up. Set `TOLLGATE_OPENWIFI_BENCH=1` to enable the bench cases; without it they
skip rather than fail.

## What the cases assert

| Case | Expected reason |
| --- | --- |
| record valid, tunnel handshaked | `venue-consent:venue-consent-allows-resale` |
| tunnel removed | `upstream-not-tunneled` |
| endpoint unreachable | `consent-unavailable` |
| record denies resale | `owner-denies-resale` (needs a restart: the record is cached) |
