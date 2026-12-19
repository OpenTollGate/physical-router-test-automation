#!/usr/bin/env bash
# x6: how early a payer must buy the next budget before the gateway runs the session out (soak finding 1).
# The gateway meters what is OFFERED to the payer (a counter before the queue: queued and dropped packets
# included) and charges every second the larger of that and the reserved rate; the payer counts what is
# DELIVERED to it. So the gateway's budget ends before the payer's count does, and a TopUp that leaves the
# payer only renew_lead_ms before its own deadline can land after the gateway has dropped the session to
# the floor. This measures both ends of one purchase at 5 Hz for two leads, everything else unchanged:
#   300 ms   the lead of the rail and of the upstream test configs (the product default is 1200)
#   1200 ms  the product default lead, at the rail's 30 s window
#   1200 ms with a 10 s window: what the product ships (window_ms 10000, renew_lead_ms 1200)
# The payer's count is sampled from this host (its control socket). The gateway's count is sampled on the
# portal by a script that is paced from here: the portal cannot sleep fractions of a second, so the host
# sends it one line per sample over ssh. Both nodes republish their snapshot every 100 ms (the node tick):
# nothing here is sharper than that, or than the 200 ms between two samples. A download runs against the
# payer's session the whole time.
#   tg-v2-hw-t1-x6-lead.sh            results into <run dir>/x6/
# Env: EVIDENCE (run dir; default CURRENT), DEMAND (2500000 B/s, the soak's),
#      SETS ("LEAD:SECS[:WINDOW_MS]" groups; files carry the lead as tag, or LEADw<window in s>)
set -u
SELF=$(readlink -f "${BASH_SOURCE[0]}"); R=${TG_HW_HOME:-/tmp/opencode}   # TG_HW_HOME: the rehearsal with stand-in scripts
CC=$R/tg-v2-hw-clctl.sh; G=$R/tg-v2-hw-gwctl.sh; W=$R/tg-v2-hw-node.sh; AN=$R/tg-v2-hw-x6-analyze.py
BY=$R/tg-v2-hw/buyer; Y=$BY/tollgate.yaml
KH=$R/tg-v2-hw/known_hosts_mesh
OPT6="-o ConnectTimeout=8 -o BatchMode=yes -o StrictHostKeyChecking=accept-new -o UserKnownHostsFile=$KH -o LogLevel=ERROR -o ServerAliveInterval=15 -o ServerAliveCountMax=4"
GW=${GW:-@@GW@@}; CLIENT=${CLIENT:-@@CLIENT@@}; CONTROLLER=${CONTROLLER:-@@CONTROLLER@@}; HOSTLEG=${HOSTLEG:-@@HOSTLEG@@}
EV="${EVIDENCE:-}"; [ -n "$EV" ] || EV=$(cat "$R/tg-v2-hw/evidence/t1/CURRENT" 2>/dev/null)
[ -n "$EV" ] && [ -d "$EV" ] || { echo "x6: no staged run directory (set EVIDENCE)" >&2; exit 2; }
O=$EV/x6; mkdir -p "$O"
DEMAND="${DEMAND:-2500000}"; WANT=$((DEMAND + DEMAND / 4))
SETS="${SETS:-300:480 1200:480 1200:300:10000}"
BS=""; GWS=""; LP=""
say() { echo "$(date +%T) $*"; }
die() { say "x6: $*" >&2; exit 1; }
gwr() { TGN_TO="${TGN_TO:-60}" bash "$W" "$GW" run "$1" 2>&1; }
gpeer() { bash "$G" peer "$1" 2>/dev/null; }
gwclass() { bash "$G" wait "$1" "$2" "${3:-60}" 2>&1; }
ping_route() {  # the wire stand-in sits behind the gateway (macvlan vepa): the controller reaches it through the portal
  if [ "$1" = add ]; then
    ip route replace "$CLIENT/32" via "$GW" dev "$HOSTLEG" 2>/dev/null
    PINGSRC=$(ip route get "$CLIENT" 2>/dev/null | sed -n 's/.* src \([0-9.]*\).*/\1/p')
  else
    ip route del "$CLIENT/32" via "$GW" dev "$HOSTLEG" 2>/dev/null
  fi
  for a in "$CONTROLLER" ${PINGSRC:-}; do   # the replies take the way back through the portal for whoever sends the pings
    if [ "$1" = add ]; then ip netns exec tg-v2-buyer ip route replace "$a/32" via "$GW" 2>/dev/null
    else ip netns exec tg-v2-buyer ip route del "$a/32" via "$GW" 2>/dev/null; fi
  done; }
mark() { gwr 'sh /tmp/tg-v2/x6-node.sh mark' | tail -1; }
push() {  # FILE -> /tmp/tg-v2/<name> on the portal, read back by md5
  local b got; b=$(basename "$1")
  got=$(gwr "cat > /tmp/tg-v2/$b && md5sum /tmp/tg-v2/$b" < "$1" | tail -1 | cut -d' ' -f1)
  [ "$got" = "$(md5sum "$1" | cut -d' ' -f1)" ] || die "$b did not arrive on the portal (read back '$got')"; }
bs_start() {  # LEAD: the payer's own count, about 5 Hz -> budget-LEAD.log: host clock before and after the snapshot, then the fields
  ( while [ ! -e "$O/budget-$1.stop" ]; do
      t0=$(date +%s.%N); s=$(bash "$CC" snapshot 2>/dev/null | python3 "$AN" bsample); t1=$(date +%s.%N)
      echo "$t0 $t1 $s" >> "$O/budget-$1.log"; sleep 0.2; done ) & BS=$!; }
bs_stop() { touch "$O/budget-$1.stop"; wait "$BS" 2>/dev/null; rm -f "$O/budget-$1.stop"; BS=""; }
gw_start() {  # LEAD: the gateway's count, paced from here -> gw-LEAD.log (plain ssh: the node wrapper's timeout would cut it)
  ( while [ ! -e "$O/gw-$1.stop" ]; do echo; sleep 0.2; done ) | ssh $OPT6 "root@$GW" 'sh /tmp/tg-v2/x6-gwsample.sh' > "$O/gw-$1.log" 2> "$O/gw-$1.err" & GWS=$!; }
gw_stop() { touch "$O/gw-$1.stop"; wait "$GWS" 2>/dev/null; rm -f "$O/gw-$1.stop"; GWS=""; }

cat > "$O/x6-node.sh" <<'EOF'
# x6 on the gateway: the log mark and the class counters (the sampler is x6-gwsample.sh, paced from the host)
case "$1" in
  mark) wc -l < /tmp/tg-v2/log/tollgated.log ;;
  class) tc -s class show dev br-lan 2>&1 ;;
esac
EOF
cat > "$O/x6-gwsample.sh" <<'EOF'
# x6 gateway-side sampler, paced from the host: one line on stdin is one sample (the portal cannot sleep
# fractions of a second).  Each sample is bracketed by reads of the portal's clocks: uptime (10 ms steps)
# on both sides of the snapshot, the wall-clock second before and after it.  A line "cross" marks a
# sample during which the wall clock turned a second: the boot offset (wall clock minus uptime) then lies
# between d2-u2 and d2-u1.  The snapshot goes out as it came, one line.
while IFS= read -r tick; do
  d1=$(date +%s); read u1 _ </proc/uptime
  p=$(socat -t 2 - UNIX-CONNECT:/tmp/tg-v2/run/control.sock </dev/null | tr -d '\n')
  read u2 _ </proc/uptime; d2=$(date +%s)
  [ "$d1" != "$d2" ] && echo "cross $u1 $d2 $u2"
  echo "$u1 $u2 ${p:-none}"
done
EOF
for f in x6-node.sh x6-gwsample.sh; do sh -n "$O/$f" || die "$f does not parse"; done
[ -x "$AN" ] || die "$AN is missing or not executable"
grep -q '^  renew_lead_ms: [0-9]*$' "$Y" || die "no renew_lead_ms line in $Y"
grep -q '^  window_ms: [0-9]*$' "$Y" || die "no window_ms line in $Y"
cp "$Y" "$O/tollgate.yaml.before"

cleanup() {  # back to the rail's lead, whatever happened
  [ -n "$LP" ] && kill "$LP" 2>/dev/null; [ -n "$BS" ] && kill "$BS" 2>/dev/null; [ -n "$GWS" ] && kill "$GWS" 2>/dev/null
  rm -f "$O"/gw-*.stop "$O"/budget-*.stop; [ -e "$O/tollgate.yaml.before" ] && cp "$O/tollgate.yaml.before" "$Y"
  bash "$CC" thaw >/dev/null 2>&1; ping_route del
  say "x6: buyer config back to renew_lead_ms $(awk '/renew_lead_ms/{print $2}' "$Y"), routes removed"; }
trap cleanup EXIT

say "x6: the leads and windows of SETS, everything else as in the soak (demand $DEMAND B/s, shaped $WANT B/s); the buyer's config before: window_ms $(awk '/^  window_ms/{print $2}' "$Y"), renew_lead_ms $(awk '/renew_lead_ms/{print $2}' "$Y")"
ph=$(bash "$W" "$GW" status 2>/dev/null | awk '/^phase:/{print $2; exit}'); [ "$ph" = ARMED ] || die "the lease is not ARMED (phase ${ph:-none})"
push "$O/x6-node.sh"; push "$O/x6-gwsample.sh"
ping_route add

for set in $SETS; do
  IFS=: read -r lead secs win <<<"$set"; win=${win:-30000}
  case "${lead:-x}${secs:-x}${win}" in ''|*[!0-9]*) die "SETS: '$set' is not LEAD:SECS[:WINDOW_MS]";; esac
  tag=$lead; [ "$win" = 30000 ] || tag=${lead}w$((win / 1000))
  sed -i -E "s/^(  renew_lead_ms:).*/\1 $lead/; s/^(  window_ms:).*/\1 $win/" "$Y"
  grep -q "^  renew_lead_ms: $lead\$" "$Y" && grep -q "^  window_ms: $win\$" "$Y" || die "the buyer's config is not lead $lead / window $win in $Y"
  bash "$CC" restart "$DEMAND" >/dev/null 2>&1
  say "== set $tag: renew_lead_ms $lead, window_ms $win, for $secs s: $(gwclass shaped_rate "$WANT" 180)"
  { head -12 "$BY/run/tollgated.log"; grep -iE 'lead|purchase' "$BY/run/tollgated.log" | head -8; } > "$O/buyer-start-$tag.log"
  sleep 5
  s=$(bash "$CC" snapshot 2>/dev/null | python3 "$AN" bsample); [ "$(wc -w <<<"$s")" = 6 ] || die "the payer's snapshot does not answer as expected ('$s')"
  say "   the payer now: $s (expires in ms, budget, access, phase, demand, reserved rate)"
  bs_start "$tag"; gw_start "$tag"
  m0=$(mark); c0=$(gpeer to_payer); t0=$(date +%s.%N); echo "t0 $t0 c0 $c0 m0 $m0" > "$O/marks-$tag.txt"
  gwr 'sh /tmp/tg-v2/x6-node.sh class' > "$O/class-$tag-start.txt"
  t0i=$(date +%s); end=$((t0i + secs)); next=$((t0i + 20))
  ( while [ "$(date +%s)" -lt "$end" ]; do
      l=$(bash "$CC" pull 60 2>/dev/null | head -1); echo "$l" >> "$O/pull-$tag.log"
      case "$l" in http=200*) sleep 1;; *) echo "$(date +%T) pull: ${l:-no answer}" >> "$O/progress-$tag.log"; say "   pull: ${l:-no answer}"; sleep 5;; esac
      if [ "$(date +%s)" -ge "$next" ]; then next=$((next + 20)); echo "$(date +%T) $(( $(date +%s) - t0i )) s: $l" >> "$O/progress-$tag.log"; say "   $(( $(date +%s) - t0i )) s: ${l:-no answer}"; fi
    done ) & LP=$!
  say "   $secs s of downloads running (the last one may run a minute longer)"
  wait "$LP"; LP=""
  m1=$(mark); c1=$(gpeer to_payer); t1=$(date +%s.%N); echo "t1 $t1 c1 $c1 m1 $m1" >> "$O/marks-$tag.txt"
  gwr 'sh /tmp/tg-v2/x6-node.sh class' > "$O/class-$tag-end.txt"
  bs_stop "$tag"; gw_stop "$tag"
  gwr "sed -n '${m0},${m1}p' /tmp/tg-v2/log/tollgated.log" > "$O/link-$tag.log"
  python3 "$AN" report "$O" "$tag" "$secs" "$WANT" "$lead" "$win" | tee -a "$O/summary.txt"
done
say "x6 done: $O/summary.txt, one line per budget window in $O/windows-<tag>.txt"
