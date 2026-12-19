#!/bin/sh
# The gateway's sampler on the portal (BusyBox ash), paced from the controller: `paced` prints one
# line per line it reads on stdin (the controller sends its own timestamp: the portal cannot sleep
# fractions of a second, and its wall clock is not the controller's). Nothing here writes anything;
# the snapshot, tc and nft are only read. A sample costs about 130 ms, 330 ms with the sets, which
# are read every K-th sample only. The controller keeps the ssh channel alive (ServerAliveInterval).
#   gwsample.sh paced [K_EVERY]    a line per line on stdin
#   gwsample.sh once [K_EVERY [TICK]]   one line; TICK (the controller's timestamp) defaults to this box's clock
# Env: IF (br-lan), SOCK (the gateway's control socket), KEVERY (5).
# Line (one per sample; `-` where a value could not be read):
#   T:<the stdin line>|U:<uptime>|S:<the snapshot, one JSON line>|C:<class>:<rate_bps>:<ceil_bps>:<bytes>:<pkts>:<dropped>:<backlog_b>;…|Q:<parent>:<kind>:<dropped>:<backlog_b>;…|N:<counter>=<bytes>:<packets>;…|K:<known> <allowed> <mark rules>|L:<load1> <load5> <MemAvailable kB>
# K is there every K-th sample only. A row is closed at its backlog line, at the next header or at
# the end: tc prints the backlog line only when the backlog is not empty on some versions, always on
# others. The implicit pfifo leaf of an HTB class is not listed by tc: a class's `dropped` are its
# enqueue failures; what a grafted leaf (fq_codel) drops is in Q.
# `tg-v2-hw-8h-lib.py sampler FILE` turns the log into CSV.
# Env: IF (br-lan), SOCK (the gateway's control socket), KEVERY (5), TC (tc; a rehearsal host whose
# BusyBox sh runs applets in place of the commands needs TC=/usr/sbin/tc to see classes).
IF=${IF:-br-lan}
SOCK=${SOCK:-/tmp/tg-v2/run/control.sock}
KEVERY=${KEVERY:-5}
TC=${TC:-tc}
n=0
classes() {
  "$TC" -s class show dev "$IF" 2>/dev/null | awk '
    function bits(v,   u) {
      u = ""; if (match(v, /[KMG]bit$/)) u = substr(v, RSTART, 1)
      sub(/[KMG]?bit$/, "", v)
      if (u == "K") return v * 1000; if (u == "M") return v * 1000000; if (u == "G") return v * 1000000000
      return v
    }
    function flush() { if (id != "") printf "%s:%d:%d:%s:%s:%s:%s;", id, bits(r), bits(c), s, p, d, b; id = "" }
    /^class htb/ { flush(); id = $3; r = 0; c = 0; for (i = 4; i < NF; i++) { if ($i == "rate") r = $(i + 1); if ($i == "ceil") c = $(i + 1) }; s = 0; p = 0; d = 0; b = 0; next }
    /^class / { flush(); next }
    id != "" && /^ *Sent / { s = $2; p = $4; d = $7; sub(/,$/, "", d); next }
    id != "" && /^ *backlog / { b = $2; sub(/b$/, "", b); flush(); next }
    END { flush() }
  '
}
qdiscs() {
  "$TC" -s qdisc show dev "$IF" 2>/dev/null | awk '
    function flush() { if (id != "") printf "%s:%s:%s:%s;", id, k, d, b; id = "" }
    /^qdisc / { flush(); if ($4 == "parent") { id = $5; k = $2; d = 0; b = 0 }; next }
    id != "" && /^ *Sent / { d = $7; sub(/,$/, "", d); next }
    id != "" && /^ *backlog / { b = $2; sub(/b$/, "", b); flush(); next }
    END { flush() }
  '
}
counters() {
  nft list counters table inet tollgate 2>/dev/null | awk '
    /^[ \t]*counter / { name = $2; next }
    name != "" && $1 == "packets" { printf "%s=%s:%s;", name, $4, $2; name = "" }
  '
}
sets() {
  echo "K:$(nft list set inet tollgate known 2>/dev/null | grep -oE '[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+' | wc -l) $(nft list set inet tollgate allowed 2>/dev/null | grep -oE '[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+' | wc -l) $(nft list chain inet tollgate forward 2>/dev/null | grep -c 'meta mark set')|"
}
sample() {  # sample K_EVERY TICK
  k=""; if [ "$1" -gt 0 ] && [ $(( n % $1 )) -eq 0 ]; then k=$(sets); fi; n=$((n + 1))
  snap=$(socat -t 2 - UNIX-CONNECT:"$SOCK" </dev/null 2>/dev/null | tr -d '\n')
  read -r l1 l5 _ </proc/loadavg
  m=$(awk '/^MemAvailable/{print $2}' /proc/meminfo)
  echo "T:$2|U:$(cut -d' ' -f1 /proc/uptime)|S:${snap:-none}|C:$(classes)|Q:$(qdiscs)|N:$(counters)|${k}L:${l1:-0} ${l5:-0} ${m:-0}"
}
case "$1" in
  once) shift; sample "${1:-$KEVERY}" "${2:-$(date +%s).$(cut -d' ' -f1 /proc/uptime | cut -d. -f2)}" ;;
  paced) shift; ke=${1:-$KEVERY}; n=0; while IFS= read -r tick; do sample "$ke" "$tick"; done ;;
  *) sed -n '2,/^IF=/p' "$0" | sed '$d'; exit 2 ;;
esac
