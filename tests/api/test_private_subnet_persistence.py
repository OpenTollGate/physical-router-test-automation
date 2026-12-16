"""Live shell/uci contract for persisted management subnet (PR #1317).

Runs the deployed 99-tollgate-setup library in TOLLGATE_SETUP_LIB_ONLY mode
against an isolated temp uci config directory on the router, so it never
touches /etc/config or the live network. A persisted/provisioned
tollgate.private_subnet must win over a fresh adjacent-/24 derivation.
"""

import pytest

pytestmark = [pytest.mark.story("O6"), pytest.mark.api, pytest.mark.extended]


def test_setup_private_network_honours_persisted_subnet(router):
    script = r'''
set -u
TMP="/tmp/tg-prta-1317-$$"
trap 'rm -rf "$TMP"' EXIT
mkdir -p "$TMP/uci" "$TMP/bin"
uci -c "$TMP/uci" set network.lan=interface
uci -c "$TMP/uci" set network.lan.ipaddr='192.168.1.1'
uci -c "$TMP/uci" set network.lan.netmask='255.255.255.0'
uci -c "$TMP/uci" set wireless.private_radio0=wifi-iface
uci -c "$TMP/uci" set wireless.private_radio0.ssid='test-private'
uci -c "$TMP/uci" set wireless.private_radio0.key='Alpha-Bravo-Charlie-11'
uci -c "$TMP/uci" set tollgate.private_subnet='10.77.88'
uci -c "$TMP/uci" commit
cat > "$TMP/bin/ip" <<'EOS'
#!/bin/sh
echo "1: lo    inet 127.0.0.1/8 scope host lo"
echo "2: br-lan    inet 192.168.1.1/24 brd 192.168.1.255 scope global br-lan"
EOS
chmod +x "$TMP/bin/ip"
uci() { command uci -c "$TMP/uci" "$@"; }
PATH="$TMP/bin:$PATH"
export PATH
export LOGFILE="$TMP/setup.log"
R2G=radio0
R5G=radio1
TOLLGATE_SETUP_LIB_ONLY=1 . /etc/uci-defaults/99-tollgate-setup >/dev/null 2>&1 || true
setup_private_network >/dev/null 2>&1 || true
echo "ip=$(uci -q get network.private.ipaddr)"
'''
    out = router.ssh(script, timeout=45)
    line = [x for x in out.splitlines() if x.startswith("ip=")]
    assert line, f"no result from isolated setup_private_network: {out[-500:]}"
    assert line[-1] == "ip=10.77.88.1", (
        "setup_private_network did not honour persisted tollgate.private_subnet "
        f"(expected 10.77.88.1): {line[-1]}"
    )
