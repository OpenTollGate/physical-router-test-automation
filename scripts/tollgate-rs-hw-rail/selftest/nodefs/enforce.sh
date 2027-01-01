#!/bin/sh
# The enforcer hook of the stand-in gateway (FAKE_ENFORCER_HOOK of selftest/faked.c): what the real
# tollgated's enforcer (kind: ip) does to the node when it starts and undoes when it exits cleanly --
# the nftables table and br-lan's root qdisc with one class and one filter per payer. Here they are the
# files selftest/fakesnap.py wrote in /run/st8h (fixture.nft, htb.txt); with no fixture there is nothing
# to load yet (stage: the gateway has no peers), and the run directory is still made, as the real one's.
# A kill -9 leaves the table and the qdisc on the node, as it does on the real one.
# Usage: enforce.sh start CONFIG | stop
state=/run/st8h/enforced
case "$1" in
  start)
    [ -s "$2" ] || { echo "enforce.sh: start: no config at $2" >&2; exit 1; }
    iface=$(sed -n 's/^  interface: //p' "$2")
    inst=$(sed -n 's/^instance: *"\(.*\)"$/\1/p' "$2")
    [ -n "$iface" ] || { echo "enforce.sh: no enforcer interface in $2" >&2; exit 1; }
    mkdir -p /var/lib/tollgate "/run/tollgate-$inst" || exit 1
    printf 'iface=%s\ninst=%s\n' "$iface" "$inst" > "$state"
    [ -s /run/st8h/fixture.nft ] || { echo "enforce.sh: table inet tollgate: nothing to load yet (no fixture)"; exit 0; }
    [ -s /run/st8h/htb.txt ] || { echo "enforce.sh: no htb.txt beside the fixture" >&2; exit 1; }
    nft delete table inet tollgate 2>/dev/null
    nft -f /run/st8h/fixture.nft || { echo "enforce.sh: the fixture did not load" >&2; exit 1; }
    while read -r line; do
      [ -n "$line" ] || continue
      # The line is tc's command line without its first word, and carries no quoting: one word each.
      # shellcheck disable=SC2046
      tc $(printf '%s' "$line" | sed "s/IFACE/$iface/g") || { echo "enforce.sh: tc $line failed" >&2; exit 1; }
    done < /run/st8h/htb.txt
    echo "enforce.sh: table inet tollgate and htb on $iface loaded"
    ;;
  stop)
    iface=$(sed -n 's/^iface=//p' "$state" 2>/dev/null)
    inst=$(sed -n 's/^inst=//p' "$state" 2>/dev/null)
    nft delete table inet tollgate 2>/dev/null
    [ -n "$iface" ] && tc qdisc del dev "$iface" root 2>/dev/null
    [ -n "$inst" ] && rm -rf "/run/tollgate-$inst"
    rm -f "$state"
    echo "enforce.sh: table inet tollgate and the root qdisc of ${iface:-?} removed"
    ;;
  *) echo "usage: enforce.sh start CONFIG | stop" >&2; exit 64 ;;
esac
