#!/bin/bash
# Host side of the node lease. The node runs /tmp/tg-v2-lease/lease.sh (a copy of
# /tmp/opencode/tg-v2-hw-lease-node.sh).
#   tg-v2-hw-node.sh NODE push                    copy lease.sh to the node (md5-checked, atomic rename)
#   tg-v2-hw-node.sh NODE arm LEASE MAX GATE      push + arm (reboots on experiment leftovers)
#   tg-v2-hw-node.sh NODE arm-drill LEASE MAX GATE  push + arm in WOULD-REBOOT mode: drills on shared nodes
#   tg-v2-hw-node.sh NODE run 'shell command'     record a contact, then run the command (ARMED only)
#   tg-v2-hw-node.sh NODE add NAME  < undo.sh     register an undo step from stdin (ARMED only)
#   tg-v2-hw-node.sh NODE touch|status|revert|cancel|purge   (revert: by hand, the deadmen stay 300 s)
#   tg-v2-hw-node.sh NODE keeper start TAG [SECONDS]
#                                                  systemd unit tg-v2-lease-keeper-TAG: status + contact
#                                                  every SECONDS (default 300) until the node reverted
#   tg-v2-hw-node.sh NODE keeper stop|status TAG
#   tg-v2-hw-node.sh NODE fetch DIR               copy the node's lease record into DIR
#   tg-v2-hw-node.sh NODE readback 'shell command'  by plain ssh, no contact — refused while a lease is armed
# Env: TGN_SSH (extra ssh options), TGN_TO (per-ssh timeout s, 60), TGN_INT (keeper interval s, 300).
set -u
SELF=$(readlink -f "${BASH_SOURCE[0]}")
R=${TG_HW_HOME:-/tmp/opencode}   # TG_HW_HOME: the rehearsal keeps its nodes under another directory
LEASE_LOCAL=${TGN_LEASE:-$R/tg-v2-hw-lease-node.sh}
D=/tmp/tg-v2-lease
KH=${TGN_KNOWN_HOSTS:-$R/tg-v2-hw/known_hosts_mesh}
OPT="-o ConnectTimeout=8 -o BatchMode=yes -o StrictHostKeyChecking=accept-new -o UserKnownHostsFile=$KH -o LogLevel=ERROR ${TGN_SSH:-}"
TO=${TGN_TO:-60}
node=${1:-}
[ -n "$node" ] || { sed -n '2,/^set -u/p' "$SELF" | sed '$d'; exit 2; }
shift
die() { echo "node[$node]: $*" >&2; exit 1; }
nssh() { timeout "$TO" ssh $OPT "root@$node" "$@"; }
word() { case "$1" in ''|*[!A-Za-z0-9_.:-]*) die "unsupported character in argument: '$1'";; esac; }
lease() { local a; for a in "$@"; do word "$a"; done; nssh "sh $D/lease.sh $*"; }

push() {
  local sum rsum
  sum=$(md5sum "$LEASE_LOCAL" | cut -d' ' -f1)
  rsum=$(nssh "mkdir -p $D && cat > $D/lease.sh.new && md5sum $D/lease.sh.new | cut -d' ' -f1" < "$LEASE_LOCAL") || die "cannot reach the node: ${rsum:-no answer}"
  [ "$rsum" = "$sum" ] || die "push: md5 mismatch (sent $sum, the node read back '${rsum}')"
  nssh "if [ -e $D/lease.sh ] && [ \"\$(md5sum $D/lease.sh | cut -d' ' -f1)\" != $sum ] && [ -e $D/armed ]; then echo 'armed with another lease version: not replacing it' >&2; rm -f $D/lease.sh.new; exit 3; fi; chmod +x $D/lease.sh.new && mv $D/lease.sh.new $D/lease.sh && echo \"pushed lease.sh md5 $sum; node uptime \$(cut -d. -f1 /proc/uptime)s\"" || die "push failed"
}
run() {
  nssh "sh $D/lease.sh touch >/dev/null || { echo \"lease: not ARMED (phase \$(cat $D/phase 2>/dev/null)): refusing to run anything\" >&2; exit 3; }; $1" || die "the command failed (rc $?)"
}
add() { word "$1"; nssh "sh $D/lease.sh add $1"; }

keeper() {
  local action=$1 tag=${2:-} unit log int
  case "$tag" in ''|*[!A-Za-z0-9_-]*) die "keeper: TAG must be [A-Za-z0-9_-]";; esac
  unit="tg-v2-lease-keeper-$tag"; log=$R/tg-v2-hw/evidence/keeper-$tag.log
  case "$action" in
    start)
      int=${3:-${TGN_INT:-300}}; case "$int" in ''|*[!0-9]*) die "keeper: SECONDS must be a number";; esac
      mkdir -p "$(dirname "$log")"
      systemctl reset-failed "$unit" 2>/dev/null
      # The work directory travels along: a unit does not inherit the caller's environment, and without
      # it the loop below would resolve R to the default — under a selftest that is another session's
      # directory (its log file included).
      systemd-run --unit="$unit" --collect --property=WorkingDirectory="$R" -p StandardOutput=append:"$log" -p StandardError=append:"$log" \
        /usr/bin/env TG_HW_HOME="$R" /bin/bash "$SELF" "$node" keeper-loop "$tag" "$int" || die "systemd-run failed"
      echo "keeper $unit started (log $log): status + contact every ${int}s until the node has reverted";;
    stop) systemctl stop "$unit" 2>/dev/null && echo "keeper $unit stopped: no more contacts, the node's lease runs down from here" || echo "keeper $unit is not running";;
    status) systemctl show "$unit" -p ActiveState -p SubState -p MainPID -p ActiveEnterTimestamp 2>/dev/null | tr '\n' ' '; echo; tail -n 6 "$log" 2>/dev/null;;
    *) die "keeper start TAG [SECONDS] | stop TAG | status TAG";;
  esac
}

# Runs under systemd. Every round: read the status; while ARMED keep the deadmen at two and record a
# contact. On REVERTED/FAIL it prints the node's report and exits. Unreachable three times in a row:
# stop contacting (the lease now runs down on the node) and wait up to 30 min for the node's report.
keeper-loop() {
  local tag=$1 int=$2 miss=0 st rc ph t
  say() { echo "$(date '+%F %T') keeper[$tag] $*"; }
  ask() { st=$(timeout 40 ssh $OPT "root@$node" "sh $D/lease.sh status" 2>&1); rc=$?; }
  say "start: node $node, status + contact every ${int}s. I never push the node's cap."
  while :; do
    ask
    if [ $rc -ne 0 ] || ! grep -q '^phase:' <<<"$st"; then
      miss=$((miss + 1)); say "no answer (try $miss): $(tail -n 1 <<<"$st" | cut -c1-160)"
      if [ $miss -ge 3 ]; then say "giving up on contact: the lease ends within its lease time after the last contact, then the node reverts itself. Waiting up to 30 min for its report"; break; fi
      sleep 20; continue
    fi
    miss=0; ph=$(awk '/^phase:/{print $2; exit}' <<<"$st")
    case "$ph" in
      ARMED|SETTING_UP)
        [ "$(awk '/^deadmen:/{print NF - 1; exit}' <<<"$st")" -ge 2 ] || say "fewer than two deadmen: $(lease rearm-dm 2>&1 | tr '\n' ' ')"
        say "contact: $(lease touch 2>&1 | cut -c1-110); $(awk '/^armed at/{print}' <<<"$st")"
        ;;
      REVERTED) say "node reports REVERTED:"; say "$st" | sed 's/^/    /'; exit 0;;
      REVERT_FAIL*) say "node reports $ph:"; say "$st" | sed 's/^/    /'; exit 2;;
      CANCELLED) say "lease cancelled:"; say "$st" | sed 's/^/    /'; exit 3;;
      not) say "no lease on the node (never armed, purged, or it rebooted and wiped RAM)"; exit 4;;
      *) say "phase $ph: $(head -n 3 <<<"$st" | tr '\n' ' ')";;
    esac
    sleep "$int"
  done
  for t in $(seq 1 60); do
    sleep 30; ask
    grep -q '^phase:' <<<"$st" || { say "still no answer"; continue; }
    ph=$(awk '/^phase:/{print $2; exit}' <<<"$st")
    case "$ph" in
      REVERTED) say "node back and REVERTED:"; say "$st" | sed 's/^/    /'; exit 0;;
      REVERT_FAIL*) say "node back, reports $ph:"; say "$st" | sed 's/^/    /'; exit 2;;
      not) say "node back with no lease on it: it rebooted (RAM gone, the reboot wiped the payload)"; exit 4;;
      *) say "node back, phase $ph";;
    esac
  done
  say "node did not report within 30 min: nothing more can be done from here"; exit 5
}

fetch() {
  local dir=$1 f
  mkdir -p "$dir"
  for f in phase armed lease max gate result verify.txt dm.log log payload-logs.tgz now.rules; do
    nssh "cat $D/$f" > "$dir/$f" 2>/dev/null; [ -s "$dir/$f" ] || rm -f "$dir/$f"
  done
  nssh "ls -la $D $D/undo $D/base" > "$dir/listing.txt" 2>&1
  echo "fetched into $dir: $(ls "$dir" | tr '\n' ' ')"
}

case "${1:-}" in
  push) push;;
  arm) shift; [ $# -eq 3 ] || die "arm LEASE MAX GATE"; push; lease arm "$@";;
  arm-drill) shift; [ $# -eq 3 ] || die "arm-drill LEASE MAX GATE"; push; nssh "TGL_REBOOT='echo WOULD-REBOOT' sh $D/lease.sh arm $1 $2 $3";;
  run) shift; [ $# -eq 1 ] || die "run 'command'"; run "$1";;
  add) shift; [ $# -eq 1 ] || die "add NAME  < undo.sh"; add "$1";;
  touch|status|purge) lease "$@";;
  revert) lease revert;;
  cancel) lease cancel;;
  keeper) shift; keeper "$@";;
  keeper-loop) shift; keeper-loop "$@";;
  fetch) shift; [ $# -eq 1 ] || die "fetch DIR"; fetch "$1";;
  readback) shift; [ $# -eq 1 ] || die "readback 'command'"; nssh "if [ -e $D/armed ]; then echo \"readback[$node]: the node still carries a lease (phase \$(cat $D/phase 2>/dev/null)): its commands go through run\" >&2; exit 3; fi; $1";;
  *) sed -n '2,/^set -u/p' "$SELF" | sed '$d'; exit 2;;
esac
