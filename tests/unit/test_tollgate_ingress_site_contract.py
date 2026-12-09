"""Cross-repo contract: the tollgate-ingress site schema, renderer and dashboard.

This is the generic half of the fleet: addresses, WAN port roles, DHCP servers and
the public dashboard hostname live in a site document; the roles and dashboard are
generic.  The test runs against a sibling `tollgate-ingress` checkout:

    TOLLGATE_INGRESS_ROOT=/path/to/tollgate-ingress pytest \
        tests/unit/test_tollgate_ingress_site_contract.py -v

The GitHub workflow `.github/workflows/tollgate-ingress-contract.yml` checks the
sibling out and sets the variable, so this is real CI coverage rather than an
always-skipped placeholder.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest
import yaml

pytestmark = [pytest.mark.regression]


def _ingress_root() -> Path:
    candidates = []
    if os.environ.get("TOLLGATE_INGRESS_ROOT"):
        candidates.append(Path(os.environ["TOLLGATE_INGRESS_ROOT"]))
    candidates.extend(
        [
            Path.home() / "worktrees/tollgate-ingress",
            Path("/workspace/tollgate-ingress"),
        ]
    )
    for candidate in candidates:
        if (candidate / "sites/hermes/site.yaml").is_file():
            return candidate
    pytest.skip(
        "tollgate-ingress checkout not found; set TOLLGATE_INGRESS_ROOT"
    )


@pytest.fixture(scope="module")
def ingress():
    root = _ingress_root()
    sys.path.insert(0, str(root / "src"))
    from tollgate_ingress import site as site_mod

    return root, site_mod


def test_hermes_site_is_valid_and_has_the_expected_facts(ingress):
    root, site_mod = ingress
    site = site_mod.load_site(root / "sites/hermes/site.yaml")
    assert site["metadata"]["name"] == "hermes"
    spec = site["spec"]

    nodes = {node["name"]: node for node in spec["nodes"]}
    assert {"mt6000", "nr7101", "x280", "hermes-nvme", "mptcp-hel1"} <= set(nodes)
    assert nodes["mt6000"]["addresses"]["lan"] == "192.168.50.1"
    assert nodes["mt6000"]["dhcp"]["range"] == "100-249"
    assert nodes["nr7101"]["dhcp"]["range"] == "251-251"

    dhcp_servers = {
        node["name"]
        for node in spec["nodes"]
        if "dhcp-server" in node["roles"]
    }
    assert dhcp_servers == {"mt6000", "nr7101"}

    legs = {leg["id"]: leg for leg in spec["wan_legs"]}
    assert set(legs) == {"wan3", "wan4", "wwan5"}
    assert legs["wan3"]["device"] == "lan3"
    assert legs["wan3"]["kind"] == "cellular"
    assert legs["wan3"]["mptcp"]["backup"] is True
    assert legs["wan3"]["cost"]["model"] == "metered"
    assert legs["wan4"]["device"] == "lan5"
    assert legs["wan4"]["mptcp"]["backup"] is False
    assert legs["wwan5"]["device"] == "phy1-sta0"
    assert legs["wwan5"]["mptcp"]["backup"] is False

    obs = spec["observability"]
    assert obs["public_hostname"] == "bond.orangesync.tech"
    assert obs["anonymous_viewer"] is True
    assert obs["public_admin"] is False
    assert obs["host"] == "hermes-nvme"


def test_render_produces_the_deployment_contract(ingress, tmp_path):
    root, site_mod = ingress
    site = site_mod.load_site(root / "sites/hermes/site.yaml")
    files = site_mod.render_site(site, tmp_path)

    inventory = files["inventory"].read_text()
    assert "[bond_clients]" in inventory
    assert "mt6000 ansible_host=192.168.50.1" in inventory
    assert "ansible_port=65222" in inventory

    scrape = yaml.safe_load(files["scrape"].read_text())
    jobs = {job["job_name"]: job for job in scrape["scrape_configs"]}
    assert set(jobs) == {"mt6000", "vps", "node", "ingress"}
    assert jobs["mt6000"]["static_configs"][0]["targets"] == ["127.0.0.1:19101"]
    assert jobs["vps"]["static_configs"][0]["targets"] == ["127.0.0.1:19100"]

    caddy = files["caddy"].read_text()
    assert "http://bond.orangesync.tech {" in caddy
    assert "bond.orangesync.tech {" in caddy
    assert "Strict-Transport-Security" in caddy
    assert "reverse_proxy 127.0.0.1:3000" in caddy
    assert "/login" in caddy
    assert "respond 404" in caddy

    nft = files["nft_exporter"].read_text()
    assert "tcp dport 9101" in nft
    assert "fdb8:d8ff:833c:6814:5865:55ac:3c98:afd9" in nft

    exporter = json.loads(files["exporter"].read_text())
    assert exporter["devices"] == ["lan3", "lan5", "phy1-sta0"]


def test_dashboard_contract(ingress):
    root, _ = ingress
    dashboard = json.loads((root / "dashboards/mt6000-bond.json").read_text())
    assert dashboard["uid"] == "mt6000-bond"
    assert dashboard["title"] == "MT6000 Multi-WAN Bond"
    assert len(dashboard["panels"]) == 29
    titles = {panel["title"] for panel in dashboard["panels"]}
    for title in (
        "Links down",
        "Active WANs (of 3)",
        "Total RX (Mbit/s)",
        "Link status, share and health",
        "Scrape / mesh health",
    ):
        assert title in titles
    for panel in dashboard["panels"]:
        if panel["type"] in {"row", "canvas"}:
            continue
        assert panel["datasource"]["uid"] == "victoriametrics"
        assert panel["targets"], panel["title"]
    text = json.dumps(dashboard)
    assert "[fd36:" not in text
    assert "127.0.0.1:19101" in text


def test_role_is_generic_and_anonymous_capable(ingress):
    root, _ = ingress
    role = root / "ansible/roles/observability"
    compose = (role / "files/docker-compose.yml").read_text()
    assert "network_mode: host" in compose
    assert "-httpListenAddr=127.0.0.1:8428" in compose
    assert 'GF_AUTH_ANONYMOUS_ENABLED: "${OBS_ANONYMOUS_VIEWER:-true}"' in compose
    tasks = (role / "tasks/main.yml").read_text()
    assert "scrape.yml.j2" in tasks
    assert "obs_allowed_sources" in tasks
    for needle in ("fd36:", "fdb8:", "192.168.50.", "23.182.128.219"):
        assert needle not in tasks, needle
