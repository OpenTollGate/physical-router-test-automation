"""Live shell/uci contract for persisted management subnet (PR #1317).

Runs the deployed 99-tollgate-setup library in TOLLGATE_SETUP_LIB_ONLY mode
against an isolated temp uci config directory on the router, so it never
touches /etc/config or the live network. A persisted/provisioned
tollgate.private_subnet must win over a fresh adjacent-/24 derivation.
"""

import pytest

pytestmark = [pytest.mark.story("O6"), pytest.mark.api, pytest.mark.extended]


def test_setup_private_network_honours_persisted_subnet(router):
    # Runs the deployed 99-tollgate-setup in lib-only mode on the router's
    # BusyBox shell against a temp UCI shim: no live /etc/config is touched.
    script = r"""
set -u
TMP="/tmp/tg-prta-1317-$$"
trap 'rm -rf "$TMP"' EXIT
mkdir -p "$TMP/bin"
STATE="$TMP/uci.state"
cat > "$STATE" <<'STATE_EOF'
network.lan.ipaddr=192.168.1.1
network.lan.netmask=255.255.255.0
wireless.private_radio0.ssid=test-private
wireless.private_radio0.key=Alpha-Bravo-Charlie-11
tollgate.private_subnet=10.77.88
STATE_EOF
cat > "$TMP/bin/uci" <<'UCI_EOF'
#!/bin/sh
state="${UCI_STATE:?}"
q=0
[ "${1:-}" = "-q" ] && { q=1; shift; }
cmd="${1:-}"; shift || true
case "$cmd" in
  get)
    vals=$(grep -F -- "$1=" "$state" 2>/dev/null | cut -d= -f2-)
    if [ -z "$vals" ]; then
      [ "$q" = 1 ] || echo "uci: Entry not found" >&2
      exit 1
    fi
    printf '%s\n' "$vals" ;;
  set)
    key="${1%%=*}"; val="${1#*=}"
    grep -v -F -- "$key=" "$state" > "$state.tmp" 2>/dev/null || true
    printf '%s=%s\n' "$key" "$val" >> "$state.tmp"
    mv "$state.tmp" "$state" ;;
  add_list)
    printf '%s\n' "$1" >> "$state" ;;
  add)
    printf '%s=%s\n' "${2:-section}" "${1:-unknown}" >> "$state" ;;
  delete)
    grep -v -F -- "$1=" "$state" > "$state.tmp" 2>/dev/null || true
    mv "$state.tmp" "$state" ;;
  commit|revert|show|export) : ;;
  *) : ;;
esac
exit 0
UCI_EOF
cat > "$TMP/bin/ip" <<'IP_EOF'
#!/bin/sh
echo "1: lo    inet 127.0.0.1/8 scope host lo"
echo "2: br-lan    inet 192.168.1.1/24 brd 192.168.1.255 scope global br-lan"
exit 0
IP_EOF
chmod +x "$TMP/bin/uci" "$TMP/bin/ip"
PATH="$TMP/bin:$PATH"; export PATH
export UCI_STATE="$STATE"
export LOGFILE="$TMP/setup.log"
R2G=radio0; R5G=radio1
TOLLGATE_SETUP_LIB_ONLY=1 . /etc/uci-defaults/99-tollgate-setup >/dev/null 2>&1 || true
setup_private_network >/dev/null 2>&1 || true
echo "ip=$(uci -q get network.private.ipaddr)"
"""
    out = router.ssh(script, timeout=45)
    line = [x for x in out.splitlines() if x.startswith("ip=")]
    assert line, f"no result from isolated setup_private_network: {out[-500:]}"
    assert line[-1] == "ip=10.77.88.1", (
        "setup_private_network did not honour persisted tollgate.private_subnet "
        f"(expected 10.77.88.1): {line[-1]}"
    )
