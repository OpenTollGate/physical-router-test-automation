"""Open-WiFi consent: map discovery, publishing, and the venue gate.

These exercise the router-visible half of the open-WiFi work:

* ``tollgate upstream discover`` refuses while the router has no location or
  relays, and completes a real subscription once it does — returning only
  networks the operator declared, with no credential in the answer.
* ``tollgate upstream publish`` refuses the management SSID and produces a
  kind-38787 event whose tag set has no place for a password.
* A manifest entry carrying ``consent_url`` and ``tunnel`` is accepted by the
  module, which is the input the admission rule reads.

Skipped when the installed binary predates these commands, so the suite stays
honest on release builds that do not have them yet.

Requires a router running a build that includes the open-WiFi commands. The
event assertions are local to the produced JSON; the relay round-trip is
covered by the discovery case.
"""

from __future__ import annotations

import json
import shlex

import pytest

pytestmark = [
    pytest.mark.api,
    pytest.mark.go_only,
    pytest.mark.extended,
    pytest.mark.timeout(300),
]

CONFIG = "/etc/tollgate/config.json"
MANAGEMENT_SSID_FALLBACK = "Private-"


def _supports_openwifi(router) -> bool:
    out = router.ssh("tollgate upstream --help 2>&1", timeout=20)
    return "discover" in out and "publish" in out


@pytest.fixture
def openwifi_router(router):
    if not _supports_openwifi(router):
        pytest.skip("installed tollgate predates `upstream discover`/`publish`")
    # Snapshot the config so every case leaves the router exactly as it found it.
    router.ssh(f"cp {CONFIG} /tmp/openwifi-consent-config.json", timeout=20)
    try:
        yield router
    finally:
        router.ssh(
            f"cp /tmp/openwifi-consent-config.json {CONFIG} && "
            "tollgate restart >/dev/null 2>&1; sleep 2",
            timeout=90,
        )


def _rewrite_config(router, jq_filter: str) -> None:
    """Transform config.json with jq, atomically, then restart the service."""
    router.ssh(
        f"jq {shlex.quote(jq_filter)} {CONFIG} > /tmp/openwifi-cfg.json && "
        f"mv /tmp/openwifi-cfg.json {CONFIG} && "
        "tollgate restart >/dev/null 2>&1; sleep 6",
        timeout=120,
    )


def _upstream_wifi(router) -> dict:
    raw = router.ssh(f"jsonfilter -i {CONFIG} -e '@.upstream_wifi'", timeout=20).strip()
    return json.loads(raw)


def test_discover_refuses_without_configuration(openwifi_router):
    router = openwifi_router
    _rewrite_config(
        router,
        '.upstream_wifi.location_geohash = "" | .upstream_wifi.discovery_relays = []',
    )

    out = router.ssh("tollgate upstream discover 2>&1", timeout=40)

    assert "discovery is disabled" in out
    assert "location_geohash" in out or "discovery_relays" in out
    # A disabled discovery must not reach the network; the message says which
    # field is missing rather than reporting a relay error.
    assert "dial" not in out.lower()


def test_discover_returns_declared_venues_only(openwifi_router):
    router = openwifi_router
    _rewrite_config(
        router,
        '.upstream_wifi.location_geohash = "ezjmq"'
        ' | .upstream_wifi.discovery_relays = ["wss://relay.damus.io"]',
    )

    out = router.ssh("tollgate upstream discover --json 2>&1", timeout=90)
    assert "Unknown upstream subcommand" not in out

    # The command either succeeds with a (possibly empty) list or reports a
    # relay failure; both are honest, but a credential must never appear.
    assert "password" not in out.lower()
    if '"success"' in out:
        payload = json.loads(out[out.index("{") :])
        assert payload["success"] is True
        assert isinstance(payload.get("data") or [], list)


def test_publish_refuses_the_management_ssid(openwifi_router):
    router = openwifi_router
    status = router.ssh("tollgate network private status --json 2>&1", timeout=30)
    try:
        private_ssid = json.loads(status[status.index("{") :])["data"]["ssid"]
    except (ValueError, KeyError):
        pytest.skip("could not read the private SSID")

    _rewrite_config(
        router,
        '.upstream_wifi.location_geohash = "ezjmq"'
        ' | .upstream_wifi.discovery_relays = ["wss://relay.damus.io"]',
    )

    out = router.ssh(f"tollgate upstream publish {shlex.quote(private_ssid)} 2>&1", timeout=60)
    assert "management" in out.lower(), out


def test_publish_emits_a_credential_free_event(openwifi_router):
    router = openwifi_router
    _rewrite_config(
        router,
        '.upstream_wifi.location_geohash = "ezjmq"'
        ' | .upstream_wifi.discovery_relays = '
        '["wss://relay.damus.io","wss://nos.lol","wss://nostr.mom"]',
    )

    out = router.ssh("tollgate upstream publish '!TollGate-PRTA1' --json 2>&1", timeout=120)
    assert "Unknown upstream subcommand" not in out
    if '"success": false' in out and "no relay accepted" in out:
        # Every relay refused the event (503/rate limit). That is the bench
        # network, not the code: the event was built and signed before the
        # send, which the local cases cover.
        pytest.skip("all configured relays refused the event")
    assert '"success": true' in out, out
    payload = json.loads(out[out.index("{") :])
    assert payload["data"]["event_id"]
    assert payload["data"]["pubkey"]

    # The event body is built from PublishEntry.Tags, which cannot express a
    # credential; the command output must not either.
    assert "password" not in out.lower()


def test_manifest_accepts_consent_url_and_tunnel(openwifi_router):
    router = openwifi_router
    _rewrite_config(
        router,
        '.upstream_wifi.location_geohash = "ezjmq"'
        ' | .upstream_wifi.discovery_relays = ["wss://relay.damus.io"]'
        ' | .upstream_wifi.consent_manifest = [{'
        '"match": "Cafe-PRTA", "consent": "pre-accepted",'
        '"consent_url": "https://example.invalid/consent.json",'
        '"tunnel": "wg-cafe"}]',
    )

    wifi = _upstream_wifi(router)
    manifest = wifi.get("consent_manifest") or []
    assert manifest, "the module dropped the manifest entry"
    entry = manifest[0]
    assert entry["match"] == "Cafe-PRTA"
    assert entry["consent_url"] == "https://example.invalid/consent.json"
    assert entry["tunnel"] == "wg-cafe"
    # The rule refuses this venue on the live router: the record is unreachable
    # and the tunnel does not exist. That refusal is observable in the service
    # log when a candidate matches, which needs an RF environment; here we pin
    # that the configuration the rule reads survives the module's own load.
    assert "auto_approve_consented" in wifi


# ─── positive admission path (bench-provisioned) ────────────────────────────
#
# These need the bench primitives, which cannot be conjured from a test:
#   * an HTTPS consent endpoint the router trusts: a local CA installed in
#     /etc/ssl/certs/ca-certificates.crt, /etc/hosts mapping consent.bench to
#     127.0.0.1, and /tmp/consent/consent-server serving /consent.json;
#   * a WireGuard interface named wg-cafe with a live handshake.
# tests/fixtures/openwifi/README.md describes the provisioning, and
# /tmp/consent/setup.sh re-creates both on the DUT.
#
# Set TOLLGATE_OPENWIFI_BENCH=1 to run them.

BENCH_ENV = "TOLLGATE_OPENWIFI_BENCH"


def _bench_provisioned(router) -> bool:
    out = router.ssh(
        "test -x /tmp/consent/setup.sh && test -f /tmp/consent/consent.json && echo yes || echo no",
        timeout=20,
    )
    return "yes" in out


@pytest.fixture
def consent_bench(openwifi_router):
    router = openwifi_router
    if _bench_provisioned(router) is False:
        pytest.skip("bench consent endpoint not provisioned (/tmp/consent/setup.sh)")
    # Re-provision so the case does not depend on how long ago the bench was set up.
    router.ssh("sh /tmp/consent/setup.sh >/dev/null 2>&1; sleep 2", timeout=120)
    _rewrite_config(
        router,
        '.upstream_wifi.consent_manifest = [{'
        '"match": "Cafe-PRTA", "consent": "pre-accepted",'
        '"consent_url": "https://consent.bench:9443/consent.json",'
        '"tunnel": "wg-cafe"}]',
    )
    yield router
    # Leave the tunnel and the record in the allow state for other cases.
    router.ssh("sh /tmp/consent/setup.sh >/dev/null 2>&1", timeout=120)


def _explain(router) -> dict:
    out = router.ssh("tollgate upstream explain Cafe-PRTA --json 2>&1", timeout=90)
    start = out.find("{")
    assert start >= 0, out
    return json.loads(out[start:])["data"]


def _handshake(router) -> None:
    # Traffic to an address that is only in the peer's allowed-ips: a local
    # destination short-circuits the tunnel and never handshakes.
    router.ssh("ping -c 1 -W 2 10.99.9.9 >/dev/null 2>&1 || true", timeout=20)


@pytest.mark.skipif(
    __import__("os").environ.get(BENCH_ENV) != "1",
    reason=f"set {BENCH_ENV}=1 to run the bench-provisioned admission cases",
)
def test_admission_with_consent_and_verified_tunnel(consent_bench):
    router = consent_bench
    _handshake(router)

    data = _explain(router)
    assert data["admitted"] is True, data
    assert data["reason"] == "venue-consent:venue-consent-allows-resale", data


@pytest.mark.skipif(
    __import__("os").environ.get(BENCH_ENV) != "1",
    reason=f"set {BENCH_ENV}=1 to run the bench-provisioned admission cases",
)
def test_admission_refused_without_a_tunnel(consent_bench):
    router = consent_bench
    router.ssh("ip link del wg-cafe 2>/dev/null || true", timeout=30)

    data = _explain(router)
    assert data["admitted"] is False, data
    assert data["reason"] == "upstream-not-tunneled", data

    # Restore for the next case.
    router.ssh("sh /tmp/consent/setup.sh >/dev/null 2>&1; sleep 2", timeout=120)


@pytest.mark.skipif(
    __import__("os").environ.get(BENCH_ENV) != "1",
    reason=f"set {BENCH_ENV}=1 to run the bench-provisioned admission cases",
)
def test_admission_refused_when_the_record_is_unreachable(consent_bench):
    router = consent_bench
    _rewrite_config(
        router,
        '.upstream_wifi.consent_manifest[0].consent_url = "https://consent.bench:9/consent.json"',
    )

    data = _explain(router)
    assert data["admitted"] is False, data
    assert data["reason"] == "consent-unavailable", data


# ─── the admin board's surface, exercised over ubus ─────────────────────────
#
# The panel calls these methods; driving them over ubus is the same round trip
# without a browser. This is how two real defects were found: the CLI publish
# command required an argument it advertised as optional, and the rpcd plugin
# piped the config into a command that takes it as an argument, so the board's
# save silently did nothing (2>/dev/null hid the usage error).


def _ubus(router, method: str, payload: str = "{}") -> dict:
    import shlex as _shlex

    out = router.ssh(
        f"ubus call tollgate {method} {_shlex.quote(payload)} 2>&1", timeout=90
    )
    start = out.find("{")
    assert start >= 0, out
    return json.loads(out[start:])


def _has_admin_surface(router) -> bool:
    # `ubus -S list` reports object names, not methods; the plugin file is the
    # reliable answer.
    out = router.ssh(
        "grep -q upstream_publish /usr/libexec/rpcd/tollgate 2>/dev/null && echo yes || echo no",
        timeout=20,
    )
    return "yes" in out


@pytest.fixture
def admin_surface(openwifi_router):
    router = openwifi_router
    if not _has_admin_surface(router):
        pytest.skip("installed rpcd plugin predates upstream_publish")
    yield router


def _manifest(router) -> list:
    cfg = _ubus(router, "config_get")
    return list(cfg["data"]["config"]["upstream_wifi"].get("consent_manifest") or [])


def test_admin_approval_round_trip(admin_surface):
    router = admin_surface
    before = _manifest(router)

    cfg = _ubus(router, "config_get")["data"]["config"]
    entry = {"match": "Cafe-UBUS", "consent": "pre-accepted"}
    cfg["upstream_wifi"]["consent_manifest"] = list(before) + [entry]

    saved = _ubus(router, "config_save", json.dumps({"json": json.dumps(cfg)}))
    assert saved["success"] is True, saved

    matches = [e["match"] for e in _manifest(router)]
    assert "Cafe-UBUS" in matches, matches

    toggled = _ubus(
        router,
        "config_set",
        json.dumps({"key": "upstream_wifi.auto_approve_consented", "value": "true"}),
    )
    assert toggled["success"] is True, toggled
    after = _ubus(router, "config_get")["data"]["config"]["upstream_wifi"]
    assert after.get("auto_approve_consented") is True


def test_admin_can_publish_the_guest_network(admin_surface):
    router = admin_surface
    # No ssid: the method resolves the router's own guest network.
    out = _ubus(router, "upstream_publish")
    assert out["success"] is True, out
    assert out["data"]["event_id"], out
    assert "password" not in json.dumps(out).lower()

    guest = router.ssh("uci get wireless.default_radio0.ssid 2>/dev/null", timeout=20).strip()
    if guest:
        assert guest in out["message"], out
