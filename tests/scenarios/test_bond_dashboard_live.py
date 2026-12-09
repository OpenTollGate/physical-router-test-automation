"""Live public bond dashboard: the deployed view is reachable and complete.

Opt-in, because it talks to the real edge:

    TOLLGATE_DASHBOARD_URL=http://bond.orangesync.tech \
        pytest tests/scenarios/test_bond_dashboard_live.py -v

The point is to prove the three things that have broken before: the browser sees
the dashboard without a login, the dashboard is the 23-panel bond view, and the
admin/login surface is not publicly reachable.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request

import pytest

pytestmark = [pytest.mark.smoke]

URL = os.environ.get("TOLLGATE_DASHBOARD_URL", "").rstrip("/")


def _get(path: str, *, expect: int = 200):
    request = urllib.request.Request(URL + path, headers={"Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            body = response.read()
            assert response.status == expect, (path, response.status)
            return body
    except urllib.error.HTTPError as exc:
        assert exc.code == expect, (path, exc.code)
        return exc.read()


def test_public_dashboard_is_configured():
    if not URL:
        pytest.skip("set TOLLGATE_DASHBOARD_URL to run the live dashboard check")


def test_health_and_anonymous_search():
    if not URL:
        pytest.skip("set TOLLGATE_DASHBOARD_URL to run the live dashboard check")
    assert json.loads(_get("/api/health"))["database"] == "ok"
    assert isinstance(json.loads(_get("/api/search")), list)


def test_bond_dashboard_is_the_full_view():
    if not URL:
        pytest.skip("set TOLLGATE_DASHBOARD_URL to run the live dashboard check")
    payload = json.loads(_get("/api/dashboards/uid/mt6000-bond"))
    dashboard = payload["dashboard"]
    assert dashboard["title"] == "MT6000 Multi-WAN Bond"
    assert len(dashboard["panels"]) == 41
    titles = {panel["title"] for panel in dashboard["panels"]}
    for title in (
        "MT6000 CPU",
        "VPS CPU",
        "Client headroom",
        "Network topology",
        "Ingress leases",
        "Scrape / mesh health",
        "Total RX (Mbit/s)",
        "Per-link share (RX %)",
        "Per-link share and health",
    ):
        assert title in titles


def test_login_surface_is_not_public():
    if not URL:
        pytest.skip("set TOLLGATE_DASHBOARD_URL to run the live dashboard check")
    _get("/login", expect=404)
    _get("/api/admin/settings", expect=404)
