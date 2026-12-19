#!/usr/bin/env bash
# Runs ON ai-legion. Controls the rust-v2 BUYER in namespace tg-v2-buyer (a scope unit holds its
# three daemons, so they outlive the SSH session and die with the scope).
# Usage: tg-v2-hw-clctl.sh <start [demand]|stop|restart [demand]|freeze|thaw|status|snapshot|peer FIELD|wait FIELD VALUE [TIMEOUT]|logs [N]|rate|pull [SECONDS]|route|uplink [SECONDS]>
#   rate      — the client's own view of the session it bought
#   pull N    — time an N-second download from $ORIGIN through the gateway (default 20s)
#   uplink N  — time an N-second upload to $ORIGIN through the gateway
set -u
R=${TG_HW_HOME:-/tmp/opencode}   # TG_HW_HOME: the rehearsal keeps its stacks under another directory
GW="${GW:-@@GW@@}"
ORIGIN="${ORIGIN:-http://192.0.2.10:8080/blob}"
BNS="${BNS:-tg-v2-buyer}"                  # the three below are overridable: the 8h rail's buyer stacks
B="${B:-$R/tg-v2-hw/buyer}"                # (tg-v2-hw-buyers.sh) have their own namespace, directory and unit
BUNIT="${BUNIT:-tg-v2-buyer}"
RPIDS="for d in /proc/[0-9]*; do e=\$(readlink \$d/exe 2>/dev/null) || continue; case \"\$e\" in $B/*) printf '%s ' \"\${d#/proc/}\";; esac; done"
OH=$(python3 -c 'import sys,urllib.parse;u=urllib.parse.urlparse(sys.argv[1]);print(u.hostname)' "$ORIGIN")
ns() { ip netns exec "$BNS" "$@"; }
snapshot() { ns socat -t 2 - UNIX-CONNECT:"$B/run/control.sock" 2>/dev/null </dev/null; }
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
  start)   # A scope, not `nohup &`: the daemons stay in the unit's cgroup, and `systemctl stop` is the backstop.
           # Idempotent: a second start would delete the running node's sockets before failing on its ports.
           if systemctl is-active --quiet "$BUNIT.scope" 2>/dev/null; then echo "already running: $(eval "$RPIDS")"; exit 0; fi
           systemd-run --quiet --scope --unit="$BUNIT" ip netns exec "$BNS" env RUST_LOG="${RUST_LOG:-info}" "$B/start.sh" "${2:-2000000}" </dev/null 2>&1 ;;
  stop)    ns "$B/stop.sh" 2>&1; systemctl stop "$BUNIT.scope" 2>/dev/null || true ;;
  freeze)  # SIGSTOP the node only: alive, session up, renewing nothing. Exit 1 when there is none to signal.
           hit=0; for d in /proc/[0-9]*; do [ "$(readlink "$d/exe" 2>/dev/null)" = "$B/tollgated" ] || continue
             kill -STOP "${d#/proc/}" && echo "frozen ${d#/proc/}" && hit=1; done; [ "$hit" = 1 ] ;;
  thaw)    hit=0; for d in /proc/[0-9]*; do [ "$(readlink "$d/exe" 2>/dev/null)" = "$B/tollgated" ] || continue
             kill -CONT "${d#/proc/}" && echo "thawed ${d#/proc/}" && hit=1; done; [ "$hit" = 1 ] ;;
  restart) "$0" stop >/dev/null 2>&1; "$0" start "${2:-2000000}" >/dev/null 2>&1 ;;
  logs)    for f in merchantd tollgated; do echo "--- $f ($(wc -l < "$B/run/$f.log" 2>/dev/null) lines)"; grep -i -E "error|warn|refus|fail|peer|session|grant|purchase|channel|fund|budget|rate" "$B/run/$f.log" 2>/dev/null | tail -"${2:-12}"; done ;;
  snapshot) snapshot ;;
  peer)    peer "$2" ;;
  wait)    waitfor "$2" "$3" "${4:-60}" ;;
  rate)
    snapshot | python3 -c 'import json,sys; p=(json.load(sys.stdin).get("peers") or [{}])[0]; print({k:p.get(k) for k in ("access","bought_reserved_rate","shaped_rate","budget_expires_in_ms","from_payer","outgoing_channel","reported_balance")})' ;;
  pull)
    D="${2:-20}"
    ns curl -s --max-time "$D" -o /dev/null -w 'http=%{http_code} bytes=%{size_download} speed_Bps=%{speed_download} time=%{time_total}\n' "$ORIGIN"; ns ip route get "$OH" | head -1 ;;
  uplink)  # PUT a sparse file bigger than the window: curl stops at --max-time, the sink discards.
    D="${2:-10}"
    ns curl -s --max-time "$D" -o /dev/null -w 'http=%{http_code} bytes=%{size_upload} speed_Bps=%{speed_upload} time=%{time_total}\n' \
       -T "$R/tg-v2-hw/www/blob-up" "http://$OH:8081/" 2>/dev/null; ns ip route get "$OH" | head -1 ;;
  route)   ns ip route get "$OH"; ns ip route get "$GW"; echo "accept_redirects(all)=$(ns sysctl -n net.ipv4.conf.all.accept_redirects)"; ns ping -c1 -W2 "$GW" | tail -1 ;;
  status)  echo "procs: $(eval "$RPIDS")  scope: $(systemctl is-active "$BUNIT.scope" 2>/dev/null)" ;;
  *) echo "usage: $0 start[demand]|stop|restart[demand]|freeze|thaw|status|snapshot|peer FIELD|wait FIELD VALUE [TIMEOUT]|logs|rate|pull[N]|uplink[N]|route"; exit 2 ;;
esac
