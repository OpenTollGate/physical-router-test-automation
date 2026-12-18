#!/usr/bin/env bash
# x8: what the gateway does with the budget a payer leaves behind when its node restarts.
# x7 saw "a payer came back to its budget remaining=R" and 1.6 s later authorized = consumed = R, budget 0. The source
# says how that can happen: a session that starts over takes up the kept budget live at once (GrantState::restore:
# authorized = R, consumed = 0) with a NEW meter whose last reading is zero (Meter::new); the Ip enforcer neither deletes
# a peer's named counters when it drops the peer (Ip::remove) nor resets them when it registers it again (`let _ = nft add
# counter` is a no-op on an existing counter), so the new meter's first reading is the counter's whole history, drawn at
# once and capped at R. That makes the wipe depend only on how much the counter holds. Two events, same demand, same
# orderly restart of the node (as x7 A); only the counter's history differs:
#   C  nothing pulled since the stage: the to_payer counter is near zero -> the kept budget should survive the restart
#   D  a pull of PULL seconds before the restart: the counter holds more than the budget left -> the kept budget should go
# Read on the gateway: the full snapshot every half second from 2 s before the restart for NS samples (one line each), the
# named counters before and after, the gateway log from mark to mark. Nothing here changes the gateway's state.
#   tg-v2-hw-t1-x8-restore.sh   results into <run dir>/x8/
# Env: EVIDENCE (run dir; default CURRENT), DEMAND (10000000 B/s), PULL (25 s), NS (48 samples)
set -u
SELF=$(readlink -f "${BASH_SOURCE[0]}"); R=${TG_HW_HOME:-/tmp/opencode}
CC=$R/tg-v2-hw-clctl.sh; G=$R/tg-v2-hw-gwctl.sh; W=$R/tg-v2-hw-node.sh; AN=$R/tg-v2-hw-x8-analyze.py
GW=${GW:-@@GW@@}
EV="${EVIDENCE:-}"; [ -n "$EV" ] || EV=$(cat "$R/tg-v2-hw/evidence/t1/CURRENT" 2>/dev/null)
[ -n "$EV" ] && [ -d "$EV" ] || { echo "x8: no staged run directory (set EVIDENCE)" >&2; exit 2; }
O=$EV/x8; mkdir -p "$O"
DEMAND="${DEMAND:-10000000}"; WANT=$((DEMAND + DEMAND / 4)); PULL="${PULL:-25}"; NS="${NS:-48}"
SNAP=/tmp/tg-v2/x8-snap.txt
say() { echo "$(date +%T) $*"; }
die() { say "x8: $*" >&2; exit 1; }
gwr() { TGN_TO="${TGN_TO:-60}" bash "$W" "$GW" run "$1" 2>&1; }
gwclass() { bash "$G" wait "$1" "$2" "${3:-180}" 2>&1; }
push() {  # FILE -> /tmp/tg-v2/<name> on the portal, read back by md5
  local b got; b=$(basename "$1")
  got=$(gwr "cat > /tmp/tg-v2/$b && md5sum /tmp/tg-v2/$b" < "$1" | tail -1 | cut -d' ' -f1)
  [ "$got" = "$(md5sum "$1" | cut -d' ' -f1)" ] || die "$b did not arrive on the portal (read back '$got')"; }
now() { date +%s.%N; }

cat > "$O/x8-node.sh" <<'EOF'
# x8 on the gateway, read-only: the log mark, one full snapshot, the named counters, a row of snapshots
case "$1" in
  mark) wc -l < /tmp/tg-v2/log/tollgated.log ;;
  snap) echo "$(cut -d' ' -f1 /proc/uptime) $(socat -t 2 - UNIX-CONNECT:/tmp/tg-v2/run/control.sock </dev/null | tr -d '\n')" ;;
  count) wc -l < /tmp/tg-v2/x8-snap.txt 2>/dev/null || echo 0 ;;
  counters) nft list counters table inet tollgate 2>&1 ;;
  sample)  # x8-node.sh sample N: N snapshots half a second apart (BusyBox has no fractional sleep: spin on /proc/uptime)
    i=0; t=0
    while [ "$i" -lt "$2" ]; do
      while :; do read -r u x < /proc/uptime; case "$u" in *."$t"?) break ;; esac; done
      echo "$(cut -d' ' -f1 /proc/uptime) $(socat -t 2 - UNIX-CONNECT:/tmp/tg-v2/run/control.sock </dev/null | tr -d '\n')"
      i=$((i + 1)); if [ "$t" = 0 ]; then t=5; else t=0; fi
    done ;;
esac
EOF
sh -n "$O/x8-node.sh" || die "x8-node.sh does not parse"
[ -x "$AN" ] || die "$AN is missing or not executable"

cleanup() { gwr "rm -f $SNAP /tmp/tg-v2/x8-node.sh" >/dev/null 2>&1; say "x8: sampler files removed from the portal"; }
trap cleanup EXIT

say "x8: the budget a payer leaves behind, across its node's restart; demand $DEMAND B/s, class $WANT B/s; NS $NS samples half a second apart"
ph=$(bash "$W" "$GW" status 2>/dev/null | awk '/^phase:/{print $2; exit}'); [ "$ph" = ARMED ] || die "the lease is not ARMED (phase ${ph:-none})"
push "$O/x8-node.sh"

for ev in C D; do
  bash "$CC" restart "$DEMAND" >/dev/null 2>&1
  say "== $ev: a fresh window: $(gwclass shaped_rate "$WANT" 180)"
  if [ "$ev" = D ]; then
    bash "$CC" pull "$PULL" > "$O/pull-$ev.txt" 2>&1; say "   pulled first: $(head -1 "$O/pull-$ev.txt")"
    sleep 1
  else
    sleep 3
  fi
  gwr 'sh /tmp/tg-v2/x8-node.sh counters' > "$O/counters-$ev-before.txt"
  echo "$(now) $(gwr 'sh /tmp/tg-v2/x8-node.sh snap')" > "$O/before-$ev.txt"
  gwr "sh /tmp/tg-v2/x8-node.sh sample $NS > $SNAP 2>&1 </dev/null &"
  sleep 2
  m0=$(gwr 'sh /tmp/tg-v2/x8-node.sh mark'); t0=$(now)
  bash "$CC" restart "$DEMAND" >/dev/null 2>&1; t1=$(now)
  w=$(gwclass shaped_rate "$WANT" 180); t2=$(now)
  echo "t0 $t0 restart_returned $t1 shaped_again $t2" > "$O/events-$ev.txt"
  say "   node restarted: the command took $(python3 -c "print(f'{$t1 - $t0:.1f}')") s; carried at $WANT again $(python3 -c "print(f'{$t2 - $t0:.1f}')") s after the restart began: $w"
  # the sampler ends by itself after NS half seconds; wait for it, then take what it wrote
  for _ in $(seq 1 $((NS / 2 + 20))); do n=$(gwr 'sh /tmp/tg-v2/x8-node.sh count' | tail -1); [ "${n:-0}" -ge "$NS" ] && break; sleep 2; done
  echo "$(now) $(gwr 'sh /tmp/tg-v2/x8-node.sh snap')" > "$O/after-$ev.txt"
  m1=$(gwr 'sh /tmp/tg-v2/x8-node.sh mark')
  gwr "cat $SNAP" > "$O/snap-$ev.log"
  gwr 'sh /tmp/tg-v2/x8-node.sh counters' > "$O/counters-$ev-after.txt"
  gwr "sed -n '${m0},${m1}p' /tmp/tg-v2/log/tollgated.log" > "$O/gw-$ev.log"
  say "   samples: $(grep -c . "$O/snap-$ev.log") of $NS"
  python3 "$AN" "$O" "$ev" "$t0" | tee -a "$O/summary.txt"
done
say "x8 done: $O/summary.txt"
