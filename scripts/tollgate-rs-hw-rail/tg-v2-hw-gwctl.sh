#!/usr/bin/env bash
# Runs ON ai-legion. Controls the rust-v2 GATEWAY on the bench portal @@PORTAL_NAME@@ (key auth).
# Usage: tg-v2-hw-gwctl.sh <start|stop|restart|status|snapshot|peer FIELD|wait FIELD VALUE [TIMEOUT]|logs [N]|nft|tc|counters|budgets|node|kill9|deadman arm [SECS]|deadman cancel>
set -u
GW="${GW:-@@GW@@}"
SSHO="-o ConnectTimeout=8 -o BatchMode=yes -o LogLevel=ERROR"
# Processes whose executable lives under /tmp/tg-v2. Never `pgrep -f /tmp/tg-v2/`:
# the pattern matches the probing shell itself.
RPIDS='for d in /proc/[0-9]*; do e=$(readlink "$d/exe" 2>/dev/null) || continue; case "$e" in /tmp/tg-v2/*) printf "%s " "${d#/proc/}";; esac; done'
vm() { ssh $SSHO "root@$GW" "$@"; }
snapshot() { vm 'socat -t 2 - UNIX-CONNECT:/tmp/tg-v2/run/control.sock 2>/dev/null' </dev/null; }
peer() { snapshot | python3 -c 'import json,sys
try:
    p=(json.load(sys.stdin).get("peers") or [{}])[0]
except Exception:
    p={}  # no node, no snapshot: an empty answer, not a traceback
v=p.get(sys.argv[1]); print("" if v is None else json.dumps(v, sort_keys=True) if isinstance(v,(dict,list)) else v)' "$1" 2>/dev/null; }
waitfor() { local deadline=$(( SECONDS + ${3:-60} )); local v
  while [ $SECONDS -lt $deadline ]; do v=$(peer "$1"); [ "$v" = "$2" ] && { echo "ok: $1=$2"; return 0; }; sleep 1; done
  echo "TIMED OUT: $1 is '$(peer "$1")', wanted '$2'"; return 1; }

case "${1:-status}" in
  start)   vm "/tmp/tg-v2/stop.sh >/dev/null 2>&1; RUST_LOG=${RUST_LOG:-info} /tmp/tg-v2/start.sh 2>&1" ;;
  stop)    vm "/tmp/tg-v2/stop.sh 2>&1; nft list tables | grep -c tollgate | sed 's/^/tollgate tables left: /'; tc qdisc show dev br-lan" </dev/null ;;
  restart) vm "/tmp/tg-v2/stop.sh >/dev/null 2>&1; RUST_LOG=${RUST_LOG:-info} /tmp/tg-v2/start.sh 2>&1; echo RESTARTED" </dev/null ;;
  kill9)   # Only the node, hard: what the kernel objects look like after a crash.
           vm 'for d in /proc/[0-9]*; do [ "$(readlink "$d/exe" 2>/dev/null)" = /tmp/tg-v2/tollgated ] && kill -9 "${d#/proc/}"; done; sleep 1
               echo "node procs left: $(for d in /proc/[0-9]*; do [ "$(readlink "$d/exe" 2>/dev/null)" = /tmp/tg-v2/tollgated ] && echo "${d#/proc/}"; done)"
               echo "tollgate tables left: $(nft list tables | grep -c tollgate)"; tc qdisc show dev br-lan' </dev/null ;;
  node)
           # Respawn only the node, as procd would after a crash: no stop.sh, so no backstop
           # teardown of whatever the crash left in the kernel.
           vm 'cd /tmp/tg-v2 && rm -f /tmp/tg-v2/run/control.sock && RUST_LOG=${RUST_LOG:-info} ./tollgated -c /tmp/tg-v2/tollgate.yaml >/tmp/tg-v2/run/tollgated.log 2>&1 </dev/null &
               i=0; while [ $i -lt 30 ]; do [ -S /tmp/tg-v2/run/control.sock ] && break; sleep 1; i=$((i+1)); done; sleep 2
               echo "node pid: $(for d in /proc/[0-9]*; do [ "$(readlink "$d/exe" 2>/dev/null)" = /tmp/tg-v2/tollgated ] && echo ${d#/proc/}; done)"
               echo "tollgate tables: $(nft list tables | grep -c tollgate)"; tc qdisc show dev br-lan' </dev/null ;;
  logs)    # the daemon logs: under log/ when the payload has that directory (the lease keeps only it), else under run/
      vm 'D=/tmp/tg-v2/log; [ -d "$D" ] || D=/tmp/tg-v2/run
          for f in mintd merchantd tollgated; do echo "--- $f ($(wc -l < $D/$f.log 2>/dev/null) lines)"; grep -v -E "^\s*$" $D/$f.log 2>/dev/null | grep -i -E "error|warn|refus|fail|listen|enforcer|nft|tc |peer|session|grant|purchase|budget|payer" | tail -'"${2:-12}"'; done' </dev/null ;;
  nft)     vm 'nft list table inet tollgate 2>&1' </dev/null ;;
  tc)      vm 'tc qdisc show dev br-lan; echo "--- classes"; tc class show dev br-lan; echo "--- filters"; tc filter show dev br-lan 2>&1 | head -30' </dev/null ;;
  counters) # The per-address counters are maps in the current enforcer (sets in older builds): list whichever is there.
     vm 'for o in down_tx down_rx; do nft -j list map inet tollgate $o 2>/dev/null || nft -j list set inet tollgate $o 2>/dev/null; echo; done
         nft list counters table inet tollgate 2>/dev/null; nft list set inet tollgate allowed 2>/dev/null; nft list set inet tollgate known 2>/dev/null' </dev/null ;;
  budgets) vm 'for f in /var/lib/tollgate/budgets-*.json; do echo "--- $f"; cat "$f"; echo; done' </dev/null ;;
  snapshot) snapshot ;;
  peer)    peer "$2" ;;
  wait)    waitfor "$2" "$3" "${4:-60}" ;;
  deadman)
     case "${2:-}" in
       arm)     # N expands here, before ssh; the remote shell expands only what is escaped.
         vm "setsid /tmp/tg-v2/deadman.sh ${3:-3600} >/dev/null 2>&1 </dev/null & sleep 1; p=\$(cat /tmp/tg-v2/run/deadman.pid 2>/dev/null); echo \"deadman pid=\$p cmdline=[\$(tr '\\\\0' ' ' < /proc/\$p/cmdline 2>/dev/null)]\"" </dev/null ;;
       cancel)
         vm 'p=$(cat /tmp/tg-v2/run/deadman.pid 2>/dev/null); [ -n "$p" ] && grep -q "deadman.sh" /proc/$p/cmdline 2>/dev/null && kill "$p" && echo "deadman $p cancelled" || echo "no deadman running"' </dev/null ;;
       *) echo "usage: $0 deadman arm [SECS]|cancel"; exit 2 ;;
     esac ;;
  status)
    echo "procs: $(vm "$RPIDS")"
    echo "listeners:"; vm 'netstat -tlnp 2>/dev/null | grep -E ":(4747|3338|3337|3340) " | sed "s/  */ /g" | cut -d" " -f4,7' </dev/null
    echo "nft tollgate table: $(vm 'nft list tables 2>/dev/null | grep -c tollgate')"
    echo "tc root: $(vm 'tc qdisc show dev br-lan')"
    echo "router load: $(vm 'cut -d" " -f1-3 /proc/loadavg; grep -E "MemAvailable" /proc/meminfo' | tr '\n' ' ')"
    ;;
  *) echo "usage: $0 start|stop|restart|kill9|node|deadman arm|cancel|status|snapshot|peer FIELD|wait FIELD VALUE [TIMEOUT]|logs [N]|nft|tc|counters|budgets"; exit 2 ;;
esac
