#!/usr/bin/env bash
# The network of the stand-ins (the dry run of the 8-hour rail, selftest/parts/8h.sh): what stands in for
# the bench LAN, on this host, in namespaces.
#   switch    namespace st8h-sw: the bridge st-br -- the bench's switch; its ports are veth pairs
#   portal    namespace st8h-gw: the gateway stand-in (br-lan @@GW@@, the mesh link m-11s-r1p1 as a dummy
#             link, table inet fw4 as its firewall, forwarding on). `node up gw` adds what makes it a node
#             of its own: its /tmp, /run, /var/lib and /root, its hostname and its pid namespace, under a
#             transient unit -- the stand-in for the portal's RAM disk: everything it started dies with
#             the unit, and nothing it writes under those four paths reaches the host's.
#   radio     namespace st8h-radio: the radio payer's node the same way (br-lan @@RADIO@@, its way out
#             through the portal)
#   control   namespace st8h-ctrl: @@CONTROLLER@@, the controller's leg. The leases' deadmen ping it: a
#             namespace answers, and this host's own firewall does not.
#   host      st-dmy: the veth the stations hang off as macvlans (tg-v2-hw-stations.sh, tg-v2-hw-buyers.sh:
#             @@HOSTLEG@@ of the rendering) -- the buyer's cable in the bench's bay
# selftest/fake-ssh.sh is the door into a node (`ssh root@ADDR` runs inside it); the nodes' table it
# reads is $T/nodes/ADDR.
# Usage: fakenet.sh net up | net down | node up NAME ADDR MAC | node down NAME | addr NAME | pidof NAME
#        (NAME: gw, radio; ADDR: what `ssh root@ADDR` names it; MAC: its br-lan)
# Env: T (the part's scratch directory), SELFTEST_NODES (the door's table directory; default $T/nodes)
set -uo pipefail
T=${T:?fakenet: T is the scratch directory of the part}
here=$(dirname "$(readlink -f "$0")")
NODES=${SELFTEST_NODES:-$T/nodes}
CTRL_IP=${CTRL_IP:-198.51.100.10}
die() { echo "fakenet: $*" >&2; exit 1; }
netns() { ip netns exec "$1" "${@:2}"; }
addr_of() { case $1 in gw) echo "${GWIP:-198.51.100.61}" ;; radio) echo "${RADIOIP:-198.51.100.199}" ;; *) return 2 ;; esac; }
ns_of() { echo "st8h-$1"; }
unit_of() { echo "tg-v2-st8h-node-$1"; }
NETNSSES=(st8h-gw st8h-radio st8h-sw st8h-ctrl)

net_up() {
  local n p
  for n in "${NETNSSES[@]}"; do [ -e "/run/netns/$n" ] && die "namespace $n is already there: net down first"; done
  # No IPv6 anywhere in the stand-ins (default too: it is what new links inherit): a link-local
  # address goes through tentative states and comes and goes, and the lease's verify compares the
  # node's addresses with the baseline it took (tg-v2-hw-lease-node.sh: `same` of addrs).
  for n in "${NETNSSES[@]}"; do
    ip netns add "$n" || die "ip netns add $n"
    ip netns exec "$n" sysctl -qw net.ipv6.conf.all.disable_ipv6=1 net.ipv6.conf.default.disable_ipv6=1
    ip netns exec "$n" ip link set lo up
  done
  for p in st-gw0:st-gw1 st-c0:st-c1 st-r0:st-r1; do ip link add "${p%%:*}" type veth peer name "${p##*:}" || die "veth $p"; done
  ip link add st-dmy type veth peer name st-sw0 || die "veth st-dmy"
  ip link set st-sw0 netns st8h-sw; ip link set st-gw1 netns st8h-sw
  ip link set st-c1 netns st8h-sw; ip link set st-r1 netns st8h-sw
  ip link set st-gw0 netns st8h-gw; ip link set st-c0 netns st8h-ctrl; ip link set st-r0 netns st8h-radio
  ip link set st-dmy up
  netns st8h-sw ip link add st-br type bridge
  netns st8h-sw ip link set st-br type bridge stp_state 0 forward_delay 0   # forwarding at once: no listening/learning delay
  netns st8h-sw ip link set st-br up
  for p in st-sw0 st-gw1 st-c1 st-r1; do netns st8h-sw ip link set "$p" master st-br up; done
  netns st8h-ctrl ip link set st-c0 up
  netns st8h-ctrl ip addr add "$CTRL_IP/24" dev st-c0
  # The portal. The origin is off the LAN's subnet (192.0.2.10/32, delivered on br-lan by a /32 route):
  # rp_filter strict would drop its way back, so it is off on every interface; send_redirects is 1/1
  # before the stations turn it off (tg-v2-hw-stations.sh keeps 1 1 as its baseline and puts it back).
  netns st8h-gw sysctl -qw net.ipv4.ip_forward=1
  netns st8h-gw ip link add br-lan type bridge
  netns st8h-gw ip link set br-lan address 02:00:00:00:00:61
  netns st8h-gw ip link set st-gw0 master br-lan up
  netns st8h-gw ip link set br-lan up
  netns st8h-gw ip addr add "$(addr_of gw)/24" dev br-lan
  netns st8h-gw ip link add m-11s-r1p1 type dummy
  netns st8h-gw ip link set m-11s-r1p1 address 02:00:00:aa:bb:61 up
  netns st8h-gw sysctl -qw net.ipv4.conf.all.rp_filter=0 net.ipv4.conf.default.rp_filter=0 \
    net.ipv4.conf.br-lan.rp_filter=0 net.ipv4.conf.st-gw0.rp_filter=0 \
    net.ipv4.conf.all.send_redirects=1 net.ipv4.conf.br-lan.send_redirects=1 \
    net.ipv4.conf.all.accept_redirects=0
  netns st8h-gw nft -f - <<'EOF'
table inet fw4 {
	chain input {
		type filter hook input priority 0; policy accept;
	}
}
EOF
  # The radio payer: a station with one way out, through the portal.
  netns st8h-radio sysctl -qw net.ipv4.ip_forward=0
  netns st8h-radio ip link add br-lan type bridge
  netns st8h-radio ip link set br-lan address 02:00:00:aa:bb:99
  netns st8h-radio ip link set st-r0 master br-lan up
  netns st8h-radio ip link set br-lan up
  netns st8h-radio ip addr add "$(addr_of radio)/24" dev br-lan
  netns st8h-radio ip route add default via "$(addr_of gw)"
  netns st8h-radio ip link add m-11s-r1p1 type dummy
  netns st8h-radio ip link set m-11s-r1p1 address 02:00:00:aa:bb:99 up
  netns st8h-ctrl ping -c 2 -W 2 "$(addr_of gw)" >/dev/null 2>&1 || die "the portal does not answer the controller (the leases' door check needs it)"
}

net_down() {
  local n
  for n in gw radio; do node_down "$n"; done
  for n in "${NETNSSES[@]}"; do ip netns del "$n" 2>/dev/null; done
  ip link del st-dmy 2>/dev/null
  for n in "${NETNSSES[@]}"; do [ -e "/run/netns/$n" ] && { echo "fakenet: namespace $n is still there" >&2; return 1; }; done
  return 0
}

iw_listing() {  # MAC: what `iw dev` prints on the node (one mesh interface, no radio behind it)
  cat <<EOF
phy#0
	Interface m-11s-r1p1
		ifindex 5
		wdev 0x2
		addr $1
		ssid mesh
		type mesh point
		channel 36 (5180 MHz), width: 20 MHz, center1: 5180 MHz
		txpower 20.00 dBm
EOF
}
iw_station() {  # NAME: what `iw dev m-11s-r1p1 station dump` prints -- the other end of the mesh
  local peer
  case $1 in gw) peer=02:00:00:aa:bb:99 ;; radio) peer=02:00:00:aa:bb:61 ;; *) return 2 ;; esac
  cat <<EOF
Station $peer (on m-11s-r1p1)
	inactive time:	120 ms
	rx bytes:	4096
	rx packets:	16
	tx bytes:	2048
	tx packets:	8
	tx retries:	0
	tx failed:	0
	signal:  	-52 dBm
	signal avg:	-53 dBm
	beacon loss:	0
	beacon rx:	104211
EOF
}

node_up() {  # NAME ADDR MAC: the node's own mounts, hostname and pid namespace under a transient unit
  local name=$1 addr=$2 mac=$3 ns unit nd fe=() init child i hn
  case $name in
    gw) hn=st-gw; fe=(FAKE_SNAPSHOT_FILE=/run/st8h/snapshot.json FAKE_ENFORCER_HOOK=/run/st8h/bin/enforce.sh) ;;
    radio) hn=st-radio ;;
    *) die "node up: gw or radio (got $name)" ;;
  esac
  ns=$(ns_of "$name"); unit=$(unit_of "$name"); nd=$T/n/$name
  [ -e "/run/netns/$ns" ] || die "net up first (no namespace $ns)"
  if systemctl is-active --quiet "$unit.service"; then node_down "$name"; fi
  mkdir -p "$nd/run/st8h/bin" "$nd/var/lib" "$nd/root" "$nd/tmp" "$NODES"
  cp "$here"/nodefs/enforce.sh "$here"/nodefs/ping "$here"/nodefs/iw "$here"/nodefs/apk "$here"/nodefs/modprobe "$here"/nodefs/logread "$nd/run/st8h/bin/"
  for r in reboot poweroff halt; do cp "$here/nodefs/refuse" "$nd/run/st8h/bin/$r"; done
  chmod 755 "$nd/run/st8h/bin/"*
  iw_listing "$mac" > "$nd/run/st8h/iw.txt"
  iw_station "$name" > "$nd/run/st8h/iw-stations.txt"
  [ "$name" = gw ] && echo '{"uptime_ms":1000,"peers":[],"holdings":[]}' > "$nd/run/st8h/snapshot.json"   # no peers until fakesnap.py make
  # ip netns exec execs unshare (the unit's main process), unshare forks the init (PID 1 of the node).
  # -u: its own hostname, BEFORE hostname runs (without it the command would rename this host).
  # /tmp last: every bind mount before it is read from the host's tree.
  systemd-run --unit="$unit" --collect ip netns exec "$ns" unshare -m -u -p -f --mount-proc --kill-child=TERM \
    sh -c "hostname $hn && mount --bind $nd/run /run && mount --bind $nd/var/lib /var/lib && mount --bind $nd/root /root && mount --bind $nd/tmp /tmp || exit 1; trap 'exit 0' TERM INT HUP; while :; do sleep 2 & wait; done" \
    >/dev/null 2>&1 || die "systemd-run: $unit"
  child=
  for ((i = 0; i < 100; i++)); do
    init=$(systemctl show -p MainPID --value "$unit.service" 2>/dev/null)
    child=$(pgrep -P "${init:-0}" 2>/dev/null | head -n 1)
    if [ -n "$child" ] && nsenter --mount="/proc/$child/ns/mnt" -- test -d /run/st8h/bin 2>/dev/null; then break; fi
    child=
    sleep 0.1
  done
  [ -n "$child" ] || { systemctl status "$unit.service" --no-pager 2>&1 | head -n 6 >&2; die "node $name: its init did not come up"; }
  local ino; ino=$(readlink "/proc/$init/ns/net"); ino=${ino#net:[}; ino=${ino%]}
  {
    echo "init=$child ns=$ns ino=$ino tmp=$(stat -c %d:%i "$nd/tmp") run=$(stat -c %d:%i "$nd/run") varlib=$(stat -c %d:%i "$nd/var/lib") root=$(stat -c %d:%i "$nd/root")"
    echo "fakeenv=(${fe[*]+"${fe[*]}"})"
  } > "$NODES/$addr"
}

node_down() {  # NAME: the unit stops (the pid namespace's init exits: everything inside ends), the table entry goes
  local name=$1
  systemctl stop "$(unit_of "$name").service" 2>/dev/null
  systemctl reset-failed "$(unit_of "$name").service" 2>/dev/null
  rm -f "$NODES/$(addr_of "$name")"
}

case "${1:-}" in
  net)
    case "${2:-}" in
      up) net_up || exit $?; echo "fakenet: net up (switch st-br; portal $(addr_of gw), radio $(addr_of radio), controller $CTRL_IP)" ;;
      down) net_down || exit $?; echo "fakenet: net down" ;;
      *) echo "usage: fakenet.sh net up|down" >&2; exit 64 ;;
    esac ;;
  node)
    case "${2:-}" in
      up) node_up "${3:?node up NAME ADDR MAC}" "${4:?node up NAME ADDR MAC}" "${5:?node up NAME ADDR MAC}" && echo "fakenet: node $3 up ($(addr_of "$3"), unit $(unit_of "$3"))" ;;
      down) node_down "${3:?node down NAME}" && echo "fakenet: node $3 down" ;;
      *) echo "usage: fakenet.sh node up NAME ADDR MAC | node down NAME" >&2; exit 64 ;;
    esac ;;
  addr) addr_of "${2:?addr NAME}" ;;
  ns) ns_of "${2:?ns NAME}" ;;
  pidof)  # NAME: the host pid of the node's init (PID 1 inside)
    f=$NODES/$(addr_of "${2:?pidof NAME}"); [ -f "$f" ] || exit 1
    sed -n 's/^init=\([0-9]*\) .*/\1/p' "$f" ;;
  *) sed -n '2,/^set -u/p' "$0" | sed '$d'; exit 64 ;;
esac
