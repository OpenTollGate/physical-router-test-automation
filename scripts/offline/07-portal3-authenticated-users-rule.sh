#!/usr/bin/env bash
# PORTAL-3 rule apply/revert helper. Supply ROUTER_IP and ROUTER_PASSWORD externally.
# Resolve the router through DHCP on its own link, not a default-gateway route.
# Historical lane reconstructed for review; no current hardware proof.
# Exit codes: 10 unreachable, 11 auth refused, 12 rule failure, 13 runtime failure,
# 20 dry-run (never PASS). Review bench locking/identity before live use.

set -uo pipefail

RULE='allow tcp port 2121'
OPT='nodogsplash.@nodogsplash[0].authenticated_users_rule'
ROUTER_IP="${ROUTER_IP:-}"
ROUTER_USER="${ROUTER_USER:-root}"
ROUTER_PASSWORD="${ROUTER_PASSWORD:-}"
MODE="${1:-apply}"
KH="$(mktemp -u /tmp/arch3-kh.XXXXXX)"
trap 'rm -f "$KH"' EXIT

[ -z "$ROUTER_IP" ] && { echo "FAIL: set ROUTER_IP (see header: resolve by DHCP on the box's own link)"; exit 2; }
if [ "$MODE" != "--dry-run" ] && [ -z "$ROUTER_PASSWORD" ]; then
  echo "FAIL: set ROUTER_PASSWORD (SSH root password). Refusing to guess a credential."; exit 2
fi

RS() { SSHPASS="$ROUTER_PASSWORD" sshpass -e ssh -o StrictHostKeyChecking=accept-new \
        -o UserKnownHostsFile="$KH" -o ConnectTimeout=8 \
        -o PreferredAuthentications=password -o PubkeyAuthentication=no \
        "$ROUTER_USER@$ROUTER_IP" "$@"; }

if ! timeout 5 bash -c "echo > /dev/tcp/$ROUTER_IP/22" 2>/dev/null; then
  echo "FAIL(10): no TCP/22 on $ROUTER_IP — box not reachable at this address."
  echo "          Re-resolve it: it runs its OWN DHCP server, so lease from its link"
  echo "          (see .tmp-arch3/arp-sweep.sh in hermes-orchestration, or 'dhcpcd -1' on the NIC)."
  exit 10
fi

if [ "$MODE" = "--dry-run" ]; then
  echo "DRY RUN — read-only. Probing $ROUTER_IP ..."
  timeout 6 curl -s -m 6 -o /dev/null -w '  :2121/whoami code=%{http_code}\n' "http://$ROUTER_IP:2121/whoami" || true
  echo "  (dry run never reports PASS; supply ROUTER_PASSWORD for the uci read)"
  exit 20
fi

if ! RS 'echo OK' 2>/dev/null | grep -q OK; then
  echo "FAIL(11): SSH reachable but authentication REFUSED for $ROUTER_USER@$ROUTER_IP."
  echo "          Port 22 answering is not login. Obtain the box's root credential"
  echo "          (or install a key) before re-running — do not guess."
  exit 11
fi

echo "connected to $ROUTER_IP"

RS 'ubus call system board' 2>/dev/null | grep -oE '"(model|board_name|target|version)": *"[^"]*"' | sed 's/^/  /'

echo "--- pre-state ---"
RS "uci -q get $OPT" 2>&1 | sed 's/^/  /' || true

if [ "$MODE" = "--revert" ]; then
  echo "--- reverting ---"
  RS "uci -q del_list $OPT='$RULE' && uci commit nodogsplash && /etc/init.d/nodogsplash restart && echo REVERTED"
  rc=$?
  [ $rc -ne 0 ] && { echo "FAIL(12): revert command returned rc=$rc"; exit 12; }
else
  echo "--- applying rule ---"
  RS "uci add_list $OPT='$RULE' && uci commit nodogsplash && /etc/init.d/nodogsplash restart && echo APPLIED" \
    || { echo "FAIL(12): uci add_list/commit failed"; exit 12; }
fi

echo "--- post-state (read back from the node) ---"
POST="$(RS "uci -q get $OPT" 2>/dev/null)"
echo "$POST" | sed 's/^/  /'
if ! echo "$POST" | grep -q '2121'; then
  echo "FAIL(12): rule for port 2121 is NOT present in nodogsplash config after commit."
  exit 12
fi

sleep 3   # nodogsplash restart settles
CODE="$(timeout 10 curl -s -m 10 -o /dev/null -w '%{http_code}' "http://$ROUTER_IP:2121/whoami" 2>/dev/null)"
echo "  :2121/whoami code=$CODE (expect 200)"
if [ "$CODE" != "200" ]; then
  echo "FAIL(13): rule present in config but :2121/whoami returned '$CODE', not 200."
  echo "          Config correct + runtime wrong is the classic stale-ruleset trap:"
  echo "          the daemon owns the generated ruleset, so a bare config write is not"
  echo "          enough — confirm the restart took, then re-measure from the CLIENT."
  exit 13
fi

echo "PASS: rule present and :2121/whoami returned 200 from the pre-auth client."
exit 0
