#!/usr/bin/env bash
# Runs ON ai-legion. The payer stations of the 8-hour rail (plan v2 §6): three wire stand-ins, each with
# a buyer stack of its own — b1 is the stand-in of 12-15 (its wire is tg-v2-hw-stations.sh's), b2 and b3
# are made here from b1's files — plus a stranger that runs no daemon (s) and a clone of b1's address on
# another MAC (x). Every station is a macvlan in vepa mode on @@HOSTLEG@@ (as the stations): none can
# talk to another below the gateway. RAM-only: `down all` removes what `up` made; b1's wire stays
# (stations down takes it).
# Usage: tg-v2-hw-buyers.sh <up|down|fresh|reset|status|list|cfg|pubkey|holdings|wallet|rx|tx|stranger|addr|policer|
#                            start [demand]|stop|restart [demand]|freeze|thaw|snapshot|peer|wait|rate|pull|uplink|route|logs>
#            [b1|b2|b3|s|x|all] [args…]
#   up [all]        b2, b3 and s (x on demand: it shares b1's address);  down [all]  x, s, b3, b2 and b1's stack
#   fresh           down all, and b2/b3 forget their stacks (wallets too): after a new stage, so that no
#                   buyer holds vouchers of a mint that no longer exists
#   cfg ID          rewrite the `buying:` block from B_WINDOW_MS B_LEAD_MS B_RESERVE B_BUDGET (no restart)
#   reset ID        stop the stack and keep its state aside (a fresh wallet and node; KEEP_DIR)
#   stranger [ADDR|off]   the stranger takes ADDR (default: its own) and tells the gateway; it never paid
#   policer ID RATE|off   drop above RATE at the station's door: a slow last hop under a bigger class
#   addr ID add|del PREFIX   one more address (x and IPv6)
#   rx|tx ID, pubkey ID, holdings [ID] [MINT], wallet ID DIR   counters, the key it pays from, what it holds
#   the rest goes to tg-v2-hw-clctl.sh with the station's own namespace, directory and unit
# Env: GW, PARENT, CLIENT, ORIGIN (as the other rail scripts), DEADMAN_SECS (the one stations.sh got),
#      KEEP_DIR, TG_HW_HOME (the work directory), CL and LIB (overridable for dry tests with stand-ins).
set -euo pipefail
R="${TG_HW_HOME:-/tmp/opencode}"
GW="${GW:-@@GW@@}"
PARENT="${PARENT:-@@HOSTLEG@@}"
CLIENT="${CLIENT:-@@CLIENT@@}"
ORIGIN="${ORIGIN:-http://192.0.2.10:8080/blob}"
HW="$R/tg-v2-hw"
CL="${CL:-$R/tg-v2-hw-clctl.sh}"
LIB="${LIB:-$R/tg-v2-hw-8h-lib.py}"
KEEP_DIR="${KEEP_DIR:-$HW/keep}"
DEADMAN=tg-v2-buyers-deadman
SELF=$(readlink -f "$0")
die() { echo "buyers: $*" >&2; exit 2; }
MB=@@MAC_BUYER@@; MP="${MB%:*}"; ML="${MB##*:}"
BASE="${CLIENT%.*}"; LAST="${CLIENT##*.}"
[ "$LAST" -lt 251 ] 2>/dev/null || die "$CLIENT leaves no room for the stations $BASE.251-.253"
[ $((0x$ML)) -le 250 ] 2>/dev/null || die "$MB leaves no room for four more station MACs"

props() {  # ID -> NS DIR SCOPE IP MAC LINK X STACK KEYNAME
  ID=$1
  case "$ID" in
    b1) NS=tg-v2-buyer; DIR=$HW/buyer; SCOPE=tg-v2-buyer; IP=$CLIENT; MAC=$MB; LINK=tg-b0; X=""; STACK=1; KEYNAME="" ;;
    b2) NS=tg-v2-b2; DIR=$HW/buyer-b2; SCOPE=tg-v2-b2; IP=$BASE.251; MAC=$MP:$(printf '%02x' $((0x$ML + 2))); LINK=tg-b20; X=5; STACK=1; KEYNAME=buyer-b2 ;;
    b3) NS=tg-v2-b3; DIR=$HW/buyer-b3; SCOPE=tg-v2-b3; IP=$BASE.252; MAC=$MP:$(printf '%02x' $((0x$ML + 3))); LINK=tg-b30; X=6; STACK=1; KEYNAME=buyer-b3 ;;
    s)  NS=tg-v2-s; DIR=""; SCOPE=""; IP=$BASE.253; MAC=$MP:$(printf '%02x' $((0x$ML + 4))); LINK=tg-s0; X=""; STACK=0; KEYNAME="" ;;
    x)  NS=tg-v2-x; DIR=""; SCOPE=""; IP=$CLIENT; MAC=$MP:$(printf '%02x' $((0x$ML + 5))); LINK=tg-x0; X=""; STACK=0; KEYNAME="" ;;
    *) die "not a station: '$ID' (b1 b2 b3 s x)" ;;
  esac
}
ids() {  # the stations a command takes when none is named
  case "$1" in
    up) echo "b2 b3 s" ;;
    down) echo "x s b3 b2 b1" ;;
    status) echo "b1 b2 b3 s x" ;;
    *) echo "b1 b2 b3" ;;
  esac
}
have() { [ -e "/run/netns/$NS" ]; }   # iproute2 keeps its named namespaces there
ns() { ip netns exec "$NS" "$@"; }
need_stack() { [ "$STACK" = 1 ] || die "$ID runs no stack"; }
daemon() {  # the rest of the command line goes to clctl.sh with this stack's namespace, directory and unit
  BNS="$NS" B="$DIR" BUNIT="$SCOPE" GW="$GW" ORIGIN="$ORIGIN" bash "$CL" "$@"
}
procs() { BNS="$NS" B="$DIR" BUNIT="$SCOPE" GW="$GW" ORIGIN="$ORIGIN" bash "$CL" status 2>/dev/null | sed -n 's/^procs: *\([0-9][0-9 ]*\).*/\1/p'; }

sysctls() {  # a station is a host (as in tg-v2-hw-stations.sh), written before its interface exists
  ip netns exec "$1" sysctl -qw net.ipv4.ip_forward=0 \
    net.ipv4.conf.all.accept_redirects=0 net.ipv4.conf.default.accept_redirects=0 \
    net.ipv4.conf.all.secure_redirects=0 net.ipv4.conf.default.secure_redirects=0 \
    net.ipv4.conf.all.rp_filter=0 net.ipv4.conf.default.rp_filter=0
  [ "$ID" = x ] && return 0   # the clone keeps IPv6: its MAC is not in the gateway's IPv6 gate either
  ip netns exec "$1" sysctl -qw net.ipv6.conf.all.disable_ipv6=1 net.ipv6.conf.default.disable_ipv6=1 \
    net.ipv6.conf.default.accept_ra=0
}
addr_add() {  # one IPv4 address with its default route
  ns ip addr add "$1" dev "$LINK"
  ns ip route replace default via "$GW" dev "$LINK"
  ns sysctl -qw "net.ipv4.conf.$LINK.accept_redirects=0"
}
wire_up() {  # namespace, wire, address, default route. Idempotent: an existing namespace is left alone.
  if have; then echo "$ID: namespace $NS is up already"; return 0; fi
  ip -br link show "$PARENT" | grep -q UP || die "$PARENT is not up"
  local gm=""
  if [ "$ID" = x ]; then   # b1's address on another MAC: the gateway must keep resolving it to b1. So the
    # clone has the gateway as a static neighbour: what b1's wire resolved, else what the host did.
    macof() { grep -oE 'lladdr ([0-9a-f]{2}:){5}[0-9a-f]{2}' | head -1 | cut -d' ' -f2; }   # the columns move: read by name
    gm=$(ip netns exec tg-v2-buyer ip neigh show to "$GW" 2>/dev/null | macof || true)
    [ -n "$gm" ] || gm=$(ip neigh show to "$GW" dev "$PARENT" 2>/dev/null | macof || true)
    [ -n "$gm" ] || die "x: the gateway's MAC is unknown here (b1's wire up, or the host has talked to it)"
  fi
  ip netns add "$NS"
  sysctls "$NS"
  ip link add "$LINK" netns "$NS" link "$PARENT" type macvlan mode vepa
  ip netns exec "$NS" ip link set lo up
  ip netns exec "$NS" ip link set "$LINK" address "$MAC" up
  case "$ID" in
    s) ;;   # no address until `stranger`: an address nobody paid from
    x)   # clone: it never answers ARP (b1 does) and never asks (the gateway is a static neighbour), so
         # it changes no cache anywhere. What it sends is b1's traffic to the gateway; what the gateway
         # sends back goes to b1's wire.
      ns ip neigh replace "$GW" lladdr "$gm" dev "$LINK"
      ns sysctl -qw "net.ipv4.conf.$LINK.arp_ignore=8" "net.ipv4.conf.$LINK.arp_announce=2" "net.ipv4.conf.$LINK.arp_notify=0"
      addr_add "$IP/24" ;;
    *) addr_add "$IP/24" ;;
  esac
  echo "$ID: up ($NS, $LINK, $MAC, $(ns ip -br addr show dev "$LINK" | awk '{print $3}' | tr '\n' ' '))"
}
stack() {  # b2/b3's files, derived once from b1's (tg-v2-hw-stage.sh renders b1's: it must have run)
  [ -f "$DIR/tollgate.yaml" ] && return 0
  [ -f "$HW/buyer/tollgate.yaml" ] || die "no b1 files under $HW/buyer: run tg-v2-hw-stage.sh first"
  local f key bad=""; key=$(python3 "$LIB" keygen "$KEYNAME")
  mkdir -p "$DIR/state" "$DIR/run"
  for f in tollgated mintd merchantd; do ln -f "$HW/bin-x86/$f" "$DIR/$f"; done
  # b1's ports are 13440-13448 and 14847; this stack's have 5 or 6 in place of the 4. Rewritten behind
  # their colon: a bare number could sit inside a key's hex digits.
  for f in tollgate.yaml mint.yaml merchant.yaml start.sh stop.sh; do
    sed -e "s#$HW/buyer#$DIR#g" -e "s/prta-hw-buyer/prta-hw-$ID/g" \
        -e "s/:1344\\([078]\\)/:134${X}\\1/g; s/:14847/:148${X}7/g" \
        -e "s|^  secret_key: \".*\"$|  secret_key: \"$key\"|" "$HW/buyer/$f" > "$DIR/$f"
  done
  # Derived files must be this stack's own, and nothing else may differ from b1's: put b1's spelling
  # back, and the two must be the same text (key aside) — or two stacks would delete each other's sockets.
  back() { sed -e "s/:134${X}\\([078]\\)/:1344\\1/g" -e "s/:148${X}7/:14847/g" -e "s#$DIR#$HW/buyer#g" -e "s/prta-hw-$ID/prta-hw-buyer/g" \
               -e 's/^  secret_key: ".*"$/  secret_key: KEY/' "$1"; }
  grep -q "^  secret_key: \"$key\"$" "$DIR/tollgate.yaml" || bad="key"
  grep -q "^control_socket: \"$DIR/run/control.sock\"$" "$DIR/tollgate.yaml" || bad="control socket"
  grep -q "$HW/buyer/" "$DIR"/*.yaml "$DIR/start.sh" "$DIR/stop.sh" && bad="$bad a path into b1's directory"
  grep -qE ':(1344[078]|14847)' "$DIR"/*.yaml "$DIR/start.sh" "$DIR/stop.sh" && bad="$bad a port of b1's"   # the rewrite did happen
  for f in tollgate.yaml mint.yaml merchant.yaml start.sh stop.sh; do
    if ! cmp -s <(back "$HW/buyer/$f") <(back "$DIR/$f"); then bad="$bad $f"; fi
  done
  if [ -n "$bad" ]; then rm -rf "$DIR"; die "$ID: b1's files did not rewrite into this stack's (${bad# }); stack removed"; fi
  cat >> "$DIR/stop.sh" <<EOF
# What tollgated leaves outside the stack's directory, named after this stack's instance.
rm -rf /run/tollgate-prta-hw-$ID
rm -f /var/lib/tollgate/budgets-prta-hw-$ID.json
EOF
  chmod +x "$DIR/start.sh" "$DIR/stop.sh"
  sh -n "$DIR/start.sh" && sh -n "$DIR/stop.sh"
  echo "$ID: stack made from b1's files (instance prta-hw-$ID, ports 134${X}0-134${X}8, key $KEYNAME)"
}
one_up() {
  case "$ID" in
    b1) echo "b1: its wire is tg-v2-hw-stations.sh's (namespace $(have && echo up || echo DOWN); stack files $([ -f "$DIR/tollgate.yaml" ] && echo present || echo MISSING))" ;;
    b2|b3) stack; wire_up ;;
    *) wire_up ;;
  esac
}
one_down() {
  case "$ID" in
    b1|b2|b3) daemon stop >/dev/null 2>&1 || true ;;
  esac
  case "$ID" in
    b1) echo "b1: stack stopped (its wire is tg-v2-hw-stations.sh's)" ;;
    *) ip netns del "$NS" 2>/dev/null || true; echo "$ID: down" ;;
  esac
}
one_status() {
  local a p=""
  if ! have; then echo "$ID DOWN (ns=$NS ip=$IP mac=$MAC link=$LINK)"; return 0; fi
  a=$(ns ip -br addr show dev "$LINK" | awk '{print $3}' | tr '\n' ' ' || true)
  if [ "$STACK" = 1 ]; then p=$(procs || true); p=" stack=${p:-stopped}"; p=${p% }; fi
  [ "$ID" = x ] && p="$p arp_ignore=$(ns sysctl -n "net.ipv4.conf.$LINK.arp_ignore" 2>/dev/null || true)"
  echo "$ID up (ns=$NS ip=$IP mac=$MAC link=$LINK addr=${a:-none}$p)"
}
deadman() {  # as stations.sh: what `up` made vanishes by itself when this lane is cut off
  local left=0 id
  for id in b2 b3 s x; do props "$id"; have && left=$((left + 1)); done
  systemctl stop "$DEADMAN.timer" 2>/dev/null || true
  systemctl reset-failed "$DEADMAN.service" 2>/dev/null || true
  [ "$left" -gt 0 ] || { echo "deadman: off (no station of this script is up)"; return 0; }
  systemd-run --quiet --on-active="${DEADMAN_SECS:-3600}" --unit="$DEADMAN" "$SELF" down all
  echo "deadman: $DEADMAN.timer fires in ${DEADMAN_SECS:-3600}s"
}

CMD="${1:-status}"
case "$CMD" in
  list)
    printf '%-3s %-12s %-16s %-18s %-7s %-8s %s\n' id namespace ip mac link unit directory
    for ID in b1 b2 b3 s x; do props "$ID"; printf '%-3s %-12s %-16s %-18s %-7s %-8s %s\n' "$ID" "$NS" "$IP" "$MAC" "$LINK" "${SCOPE:--}" "${DIR:--}"; done ;;
  fresh)
    for ID in $(ids down); do props "$ID"; one_down; done
    rm -rf "$HW/buyer-b2" "$HW/buyer-b3"; echo "fresh: b2 and b3 have no stack; 'up' makes them from b1's files"
    deadman ;;
  up|down|status)
    who="${2:-all}"; [ "$who" = all ] && who=$(ids "$CMD")
    for ID in $who; do props "$ID"; "one_$CMD"; done
    if [ "$CMD" != status ]; then deadman; fi ;;
  cfg)
    props "${2:?usage: $0 cfg ID}"; need_stack
    for v in "${B_WINDOW_MS:-30000}" "${B_LEAD_MS:-300}" "${B_BUDGET:-}"; do [ -z "$v" ] || [[ "$v" =~ ^[0-9]+$ ]] || die "cfg: B_WINDOW_MS, B_LEAD_MS and B_BUDGET are numbers"; done
    case "${B_RESERVE:-}" in ""|true|false) ;; *) die "cfg: B_RESERVE is true or false" ;; esac
    python3 - "$DIR/tollgate.yaml" "${B_WINDOW_MS:-30000}" "${B_LEAD_MS:-300}" "${B_RESERVE:-}" "${B_BUDGET:-}" <<'PY' || die "cfg: nothing written"
import shutil, sys, time
from pathlib import Path

import yaml

path, window, lead, reserve, budget = sys.argv[1:6]
block = f"  window_ms: {window}\n  renew_lead_ms: {lead}"
if reserve:
    block += f"\n  reserve: {reserve}"
if budget:
    block += f"\n  budget: {budget}"
lines = Path(path).read_text().split("\n")
try:  # the block runs from the top-level key to the next top-level key
    first = next(n for n, line in enumerate(lines) if line == "buying:")
except StopIteration:
    sys.exit(f"cfg: no top-level `buying:` block in {path}")
last = first + 1
while last < len(lines) and (not lines[last].strip() or lines[last].startswith((" ", "\t"))):
    last += 1
old = yaml.safe_load("\n".join(lines))["buying"]
text = "\n".join(lines[:first] + ["buying:"] + block.split("\n") + lines[last:])
new = yaml.safe_load(text)["buying"]
if not new["renew_lead_ms"] < new["window_ms"]:
    sys.exit("cfg: renew_lead_ms must be shorter than window_ms")
if new.get("reserve") is False and "budget" not in new:
    sys.exit("cfg: reserve: false needs buying.budget: the node pays per use")
backup = Path(path).with_name(Path(path).name + ".prev-" + time.strftime("%m%d-%H%M%S"))
shutil.copy2(path, backup)
Path(path).write_text(text)
print(f"cfg: buying {old} -> {new}; restart to apply (previous: {backup.name})")
PY
    ;;
  reset)
    props "${2:?usage: $0 reset ID}"; need_stack
    daemon stop >/dev/null 2>&1 || true
    mkdir -p "$KEEP_DIR"; stamp=$(date +%m%d-%H%M%S)
    if [ -d "$DIR/state" ]; then mv "$DIR/state" "$KEEP_DIR/$ID-state-$stamp"; fi
    mkdir -p "$DIR/state" "$DIR/run"
    echo "$ID: state kept as $KEEP_DIR/$ID-state-$stamp" ;;
  pubkey)
    props "${2:?usage: $0 pubkey ID}"; need_stack
    if [ -n "$KEYNAME" ]; then secret=$(python3 "$LIB" keygen "$KEYNAME")
    else secret=$(sed -n 's/^  secret_key: "\(.*\)"$/\1/p' "$DIR/tollgate.yaml" | head -1); fi
    [ -n "$secret" ] || die "pubkey: no secret key in $DIR/tollgate.yaml"
    pub=$(python3 "$LIB" pubkey "$secret")
    echo "$pub $(python3 "$LIB" tag "$pub") $ID" ;;
  holdings)
    props "${2:-b1}"; need_stack
    mint=(); [ -z "${3:-}" ] || mint=("$3")
    out=$(ns socat -t 2 - UNIX-CONNECT:"$DIR/state/merchantd-control.sock" </dev/null 2>/dev/null | python3 "$LIB" holdings "${mint[@]}" || true)
    [ -n "$out" ] && echo "$out" || echo "holdings: no answer from $ID's merchantd (stack up?)" ;;
  wallet)
    props "${2:?usage: $0 wallet ID DIR}"; need_stack; d="${3:?usage: $0 wallet ID DIR}"; mkdir -p "$d"
    (cd "$DIR/state" && set -- wallet.sqlite* && [ -f "$1" ] && tar czf "$d/$ID-wallet.tgz" "$@") || die "wallet: no wallet database in $DIR/state"
    mint=(); [ -z "${4:-}" ] || mint=("$4")
    python3 "$LIB" wallet "$d/$ID-wallet.tgz" "${mint[@]}" ;;
  rx|tx)
    props "${2:?usage: $0 rx|tx ID}"; have || die "$ID is down"
    echo "$CMD=$(ns cat "/sys/class/net/$LINK/statistics/${CMD}_bytes")" ;;
  stranger)
    props s; have || die "the stranger's wire is not up: $0 up s"
    a="${2:-$IP}"
    ns ip addr flush dev "$LINK"; ns ip route flush default 2>/dev/null || true
    if [ "$a" != off ]; then
      python3 -c 'import ipaddress, sys; ipaddress.IPv4Address(sys.argv[1])' "$a" || die "stranger: not an IPv4 address: $a"
      ns ip addr add "$a/24" dev "$LINK"; ns ip route add default via "$GW" dev "$LINK"
      ns arping -U -c 3 -I "$LINK" "$a" >/dev/null 2>&1 || true   # tell the gateway who has the address now
    fi
    echo "stranger: $a" ;;
  addr)
    props "${2:?usage: $0 addr ID add|del PREFIX}"; have || die "$ID is down"
    case "${3:-}" in add|del) ;; *) die "addr: add or del" ;; esac
    ns ip addr "$3" "${4:?usage: $0 addr ID add|del PREFIX}" dev "$LINK"
    ns ip -br addr show dev "$LINK" ;;
  policer)
    props "${2:?usage: $0 policer ID RATE|off}"
    case "$ID" in b1|b2|b3) ;; *) die "policer: a station with a stack" ;; esac
    have || die "$ID is down"
    if [ "${3:-}" = off ]; then
      ns tc qdisc del dev "$LINK" ingress 2>/dev/null || true; echo "$ID: policer off"
    else
      rate="${3:?usage: $0 policer ID RATE|off}"
      [[ "$rate" =~ ^[0-9]+[a-z]*$ ]] || die "policer: a tc rate, e.g. 6mbit"
      ns tc qdisc replace dev "$LINK" ingress
      ns tc filter replace dev "$LINK" parent ffff: protocol ip pref 1 u32 match u32 0 0 police rate "$rate" burst 100k drop flowid :1
      echo "$ID: policer $rate at its door (ingress, drop)"
    fi ;;
  start|stop|restart|freeze|thaw|snapshot|peer|wait|rate|pull|uplink|route|logs)
    props "${2:?usage: $0 $CMD ID [args…]}"; need_stack
    daemon "$CMD" "${@:3}" ;;
  *) echo "usage: $0 <up|down|fresh|reset|status|list|cfg|pubkey|holdings|wallet|rx|tx|stranger|addr|policer|"
     echo "                 start [demand]|stop|restart [demand]|freeze|thaw|snapshot|peer|wait|rate|pull|uplink|route|logs> [b1|b2|b3|s|x|all]"; exit 2 ;;
esac
