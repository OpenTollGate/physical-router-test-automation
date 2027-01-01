#!/usr/bin/env bash
# Runs ON ai-legion. Brings up the two T0 stations: the ORIGIN (namespace tg-v2-origin, off-subnet
# 192.0.2.10, its only way back is via the gateway) and the BUYER's wire (namespace tg-v2-buyer,
# @@CLIENT@@ on the bay-1002 leg). Both are macvlans in vepa mode on @@HOSTLEG@@: two stations
# can never talk to each other below the gateway, the way two cables on a switch cannot either.
# RAM-only: `down` deletes the namespaces, the route and the sysctl. Touches nothing that is not
# this lane's.
# Usage: tg-v2-hw-stations.sh <up|down|status|log [N]>
set -euo pipefail
GW="${GW:-@@GW@@}"
PARENT="${PARENT:-@@HOSTLEG@@}"
BNS=tg-v2-buyer; ONS=tg-v2-origin
BIP="${BIP:-@@CLIENT@@}"
BMAC=@@MAC_BUYER@@; OMAC=@@MAC_ORIGIN@@
ADDR="${ADDR:-192.0.2.10}"
PORT="${PORT:-8080}"
ROOT="${TG_HW_HOME:-/tmp/opencode}/tg-v2-hw"
WWW="$ROOT/www"
HTTPUNIT=tg-v2-origin-http
SINKUNIT=tg-v2-origin-sink   # upload sink, :8081 (the stock server answers 501 to PUT/POST)
BUNIT=tg-v2-buyer            # scope that holds the buyer's three daemons
DEADTIMER=tg-v2-hw-deadman
BASE="$ROOT/redirects.baseline"
SSHO=(-o ConnectTimeout=8 -o BatchMode=yes -o LogLevel=ERROR)
gw() { ssh "${SSHO[@]}" "root@$GW" "$@"; }
SELF=$(readlink -f "$0")

# A station is a host: no forwarding, so Linux would follow ICMP redirects unless told not to
# (the vlab lesson: a redirect to the origin's MAC bypasses gateway and shaping). IPv6 off: the
# gateway under test sells IPv4 transit. Written on `default` BEFORE the interface exists.
host_sysctls() {
  ip netns exec "$1" sysctl -qw \
    net.ipv4.ip_forward=0 \
    net.ipv4.conf.all.accept_redirects=0 net.ipv4.conf.default.accept_redirects=0 \
    net.ipv4.conf.all.secure_redirects=0 net.ipv4.conf.default.secure_redirects=0 \
    net.ipv6.conf.all.disable_ipv6=1 net.ipv6.conf.default.disable_ipv6=1 \
    net.ipv6.conf.default.accept_ra=0 \
    net.ipv4.conf.all.rp_filter=0 net.ipv4.conf.default.rp_filter=0
}

case "${1:-status}" in
  up)
    if ip netns list | grep -q "^$BNS"; then "$SELF" down; fi
    ip -br link show "$PARENT" | grep -q UP || { echo "$PARENT is not up"; exit 1; }
    mkdir -p "$WWW"   # a fresh work directory has no www yet: the origin's files are made here
    truncate -s 32G "$WWW/blob"
    truncate -s 96M "$WWW/blob-up"   # bigger than any uplink window: curl's --max-time ends the PUT
    for ns in "$BNS" "$ONS"; do ip netns add "$ns"; host_sysctls "$ns"; done
    ip link add tg-b0 netns "$BNS" link "$PARENT" type macvlan mode vepa
    ip link add tg-o0 netns "$ONS" link "$PARENT" type macvlan mode vepa
    ip netns exec "$BNS" ip link set tg-b0 address "$BMAC" up
    ip netns exec "$BNS" ip addr add "$BIP/24" dev tg-b0
    ip netns exec "$BNS" ip route add default via "$GW" dev tg-b0
    ip netns exec "$BNS" sysctl -qw net.ipv4.conf.tg-b0.accept_redirects=0
    for ns in "$BNS" "$ONS"; do ip netns exec "$ns" ip link set lo up; done
    ip netns exec "$ONS" ip link set tg-o0 address "$OMAC" up
    ip netns exec "$ONS" ip addr add "$ADDR/32" dev tg-o0
    ip netns exec "$ONS" ip route add "$GW/32" dev tg-o0
    ip netns exec "$ONS" ip route add default via "$GW"
    ip netns exec "$ONS" sysctl -qw net.ipv4.conf.tg-o0.accept_redirects=0
    # A unit left in `failed` by an earlier attempt stays loaded, and systemd-run refuses a name that is
    systemctl stop "$HTTPUNIT" "$SINKUNIT" 2>/dev/null || true
    systemctl reset-failed "$HTTPUNIT" "$SINKUNIT" 2>/dev/null || true
    # A transient unit, not `nohup &`: a background job of an SSH session dies with its scope.
    systemd-run --quiet --unit="$HTTPUNIT" \
      ip netns exec "$ONS" python3 -m http.server "$PORT" --bind "$ADDR" --directory "$WWW"
    systemd-run --quiet --unit="$SINKUNIT" \
      ip netns exec "$ONS" python3 "$ROOT/sink.py" "$ADDR" 8081
    # Router side, RAM-only. send_redirects is an OR over all and the interface, so both go to
    # 0 for br-lan to stop redirecting; the baseline is kept for `down`. The /32 route delivers
    # the origin on br-lan instead of following the portal's default route.
    gw "printf 'all=%s br-lan=%s\n' \$(sysctl -n net.ipv4.conf.all.send_redirects) \$(sysctl -n net.ipv4.conf.br-lan.send_redirects)" > "$BASE"
    gw "sysctl -w net.ipv4.conf.all.send_redirects=0 net.ipv4.conf.br-lan.send_redirects=0 >/dev/null; ip route replace $ADDR/32 dev br-lan; ip route get $ADDR | head -1"
    # Host-side deadman (plan §1): the stations vanish by themselves if this lane is cut off.
    systemctl stop "$DEADTIMER.timer" 2>/dev/null || true
    systemd-run --quiet --on-active="${DEADMAN_SECS:-3600}" --unit="$DEADTIMER" "$SELF" down
    sleep 2
    echo "http: $(systemctl is-active "$HTTPUNIT"); sink: $(systemctl is-active "$SINKUNIT"); deadman: $(systemctl is-active "$DEADTIMER.timer"); redirects baseline: $(tr '\n' ' ' < "$BASE")"
    ;;
  down)
    systemctl stop "$DEADTIMER.timer" 2>/dev/null || true
    systemctl stop "$HTTPUNIT" 2>/dev/null || true
    systemctl stop "$SINKUNIT" 2>/dev/null || true
    systemctl stop "$BUNIT.scope" 2>/dev/null || true
    systemctl reset-failed "$HTTPUNIT" "$SINKUNIT" 2>/dev/null || true
    ip netns del "$BNS" 2>/dev/null || true
    ip netns del "$ONS" 2>/dev/null || true
    rm -f "$WWW/blob" "$WWW/blob-up"
    a=1; b=1
    if [ -f "$BASE" ]; then a=$(sed -n 's/^all=//p' "$BASE"); b=$(sed -n 's/^br-lan=//p' "$BASE"); fi
    gw "ip route del $ADDR/32 2>/dev/null; sysctl -w net.ipv4.conf.all.send_redirects=${a:-1} net.ipv4.conf.br-lan.send_redirects=${b:-1} >/dev/null 2>&1
        echo \"router: all=\$(sysctl -n net.ipv4.conf.all.send_redirects) br-lan=\$(sysctl -n net.ipv4.conf.br-lan.send_redirects) route=\$(ip route get $ADDR 2>&1 | head -1)\"" || true
    rm -f "$BASE"
    echo "stations down; namespaces left: $(ip netns list | grep -cE "^$BNS|^$ONS")"
    ;;
  log) journalctl -u "$HTTPUNIT" -n "${2:-15}" --no-pager 2>/dev/null ;;
  status)
    echo "namespaces: $(ip netns list | grep -E "^$BNS|^$ONS" | tr '\n' ' ')"
    echo "http unit: $(systemctl is-active "$HTTPUNIT" 2>/dev/null)  buyer scope: $(systemctl is-active "$BUNIT.scope" 2>/dev/null)  deadman: $(systemctl is-active "$DEADTIMER.timer" 2>/dev/null)"
    for ns in "$BNS" "$ONS"; do
      echo "--- $ns"
      ip netns exec "$ns" ip -br addr 2>/dev/null || continue
      ip netns exec "$ns" ip -4 route | grep -v "^local\|^broadcast" | sed 's/^/  /'
      echo "  accept_redirects=$(ip netns exec "$ns" sysctl -n net.ipv4.conf.all.accept_redirects) disable_ipv6=$(ip netns exec "$ns" sysctl -n net.ipv6.conf.all.disable_ipv6) ip_forward=$(ip netns exec "$ns" sysctl -n net.ipv4.ip_forward)"
    done
    gw "echo \"router: send_redirects all=\$(sysctl -n net.ipv4.conf.all.send_redirects) br-lan=\$(sysctl -n net.ipv4.conf.br-lan.send_redirects); \$(ip route get $ADDR 2>&1 | head -1)\"; ip neigh show dev br-lan | grep -E '$BIP|$ADDR' | sed 's/^/  neigh: /'"
    ip netns exec "$BNS" ping -c1 -W2 "$GW" 2>&1 | tail -1
    ip netns exec "$BNS" curl -s -o /dev/null -m 8 -w "origin through the gateway: http %{http_code}, %{size_download} bytes in %{time_total}s\n" "http://$ADDR:$PORT/" || true
    ;;
  *) echo "usage: $0 up|down|status|log [N]"; exit 2 ;;
esac
