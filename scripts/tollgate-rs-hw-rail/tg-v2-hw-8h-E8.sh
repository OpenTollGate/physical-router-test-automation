#!/usr/bin/env bash
# BUDGET: 16
# EXPECT: exit 0 — on V3 a wire payer buying at the soak's demand (2.5 MB/s) is charged what its class delivered, so its budget lasts to its deadline: in both x6 sets — the shipped lead (1200 ms) with a 10 s window, and the soak's lead (300 ms) with 30 s — no budget window runs out before the next one comes (the soak on master: lapses, 2.1–2.8 % of the seconds at the floor), about 0 % of the gateway's logged seconds are at the floor, the gateway's counter over the downloads' bytes is 1.00–1.08 (master: 1.045) and the download rate is unchanged; and the figure charged is the class's own count (to_payer ÷ class bytes = 1.00)
# E8 (plan v2 §6): finding 6 on V3 (plan v2 §4a: to_payer comes from the HTB class's statistics — what the
# class dequeued — not from the nft counter before the class queue). T1-wire's x6
# (tg-v2-hw-t1-x6-lead.sh) runs unchanged, as a child process, once per set with this experiment's
# directory as its run dir: it sets the wire payer b1's lead and window, samples both ends of every
# purchase at 5 Hz while downloads run, and its analyzer (tg-v2-hw-x6-analyze.py) reads each set into one
# "=>" line — those become this experiment's checks. Around each set a mark pair of b1 sets the figure the
# gateway charged against the class's own count and the payer's wire. The money line is the mark pair's.
# Env: HW8_DEMAND (2500000 B/s, the soak's), HW8_X6_SETS ("LEAD:SECS[:WINDOW_MS]" sets: 1200:300:10000
#      and 300:480), HW8_X6_MINWIN (3: windows a set must have measured to be read), HW8_NEED_VARIANT (V3)
set -uo pipefail
# shellcheck source=/dev/null   # the rail's library, wherever the work directory is
. "${HW8_LIBSH:-${TG_HW_HOME:-/tmp/opencode}/tg-v2-hw-8h-lib.sh}"
hw8_exp_init
HAVE=$(cut -d' ' -f1 "$HW8_EXP/variant.txt" 2>/dev/null)
NEED=${HW8_NEED_VARIANT:-V3}
[ "$HAVE" = "$NEED" ] || hw8_setup_fail "variant ${HAVE:-unknown} — this experiment is read against $NEED (tg-v2-hw-8h.sh swap $NEED first)"
DEMAND=${HW8_DEMAND:-2500000}; SETS=${HW8_X6_SETS:-1200:300:10000 300:480}; MINWIN=${HW8_X6_MINWIN:-3}
X6=$R/tg-v2-hw-t1-x6-lead.sh; XAN=$R/tg-v2-hw-x6-analyze.py
[ -x "$X6" ] || hw8_setup_fail "$X6 is missing or not executable"
[ -x "$XAN" ] || hw8_setup_fail "$XAN is missing or not executable"
hw8_require b1
# shellcheck disable=SC2034   # the library's EXIT trap reads HW8_LEASE_LOST
stop_on() { [ "$1" != 3 ] || HW8_LEASE_LOST=1; exit 2; }   # 3 the lease is gone, 4 the runner's stop: the trap writes the verdict
O=$HW8_EXP/x6   # x6's run directory: its files stay with this experiment's evidence
S=$O/summary.txt; Y=$R/tg-v2-hw/buyer/tollgate.yaml   # the wire payer b1's config: x6 edits its lead and window
[ -f "$Y" ] || hw8_setup_fail "the wire payer's config is not there ($Y): run tg-v2-hw-8h.sh stage first"
cp "$Y" "$HW8_RAW/buyer-tollgate.yaml.before"
# shellcheck disable=SC2034,SC2154   # the library's cleanup reads HW8_STARTED
HW8_STARTED[b1]=1   # x6 restarts b1's stack itself; the cleanup ends it as every experiment does
num() { case $1 in ''|*[!0-9]*) return 1 ;; *) return 0 ;; esac; }   # an unsigned integer
ratio() {  # A B: A over B, three decimals ('-' unless both are integers and B is not 0)
  if num "${1#+}" && num "${2#+}" && [ "${2#+}" != 0 ]; then awk -v a="${1#+}" -v b="${2#+}" 'BEGIN { printf "%.3f", a / b }'; else echo -; fi; }
pct() {  # A B: A as a share of B, in percent ('-' unless both are integers and B is not 0)
  if num "${1#+}" && num "${2#+}" && [ "${2#+}" != 0 ]; then awk -v a="${1#+}" -v b="${2#+}" 'BEGIN { printf "%.2f", 100 * a / b }'; else echo -; fi; }
title() {  # TAG: how the analyzer names a set in its lines
  case $1 in *w*) echo "renew_lead_ms ${1%w*}, window_ms $(( ${1#*w} * 1000 ))" ;; *) echo "renew_lead_ms $1" ;; esac; }
setblock() {  # TAG: the analyzer's lines of that set, from its "== x6 set:" line to the next set's
  awk -v t="$(title "$1")" 'index($0, "== x6 set: " t ",") == 1 { f = 1; print; next } /^== x6 set: / { f = 0 } f' "$S" 2>/dev/null; }
dashline() { grep -m1 "^=> $(title "$1"): " "$S" 2>/dev/null; }
dashvals() {  # a "=>" line on stdin -> EARLY LEAVES LAPSES WINDOWS FLOOR LINKS ('-' where the line has it not)
  python3 -c '
import re, sys
s = sys.stdin.read()
def g(p):
    m = re.search(p, s)
    return m.group(1) if m else "-"
print(g(r"the budget ends ([0-9.]+) s early"), g(r"leaves ([+-][0-9.]+) s"), g(r"lapses in ([0-9]+) of"),
      g(r"lapses in [0-9]+ of ([0-9]+) windows"), g(r"the floor in ([0-9]+) of"), g(r"the floor in [0-9]+ of ([0-9]+) logged seconds"))
' ; }
mval() {  # LINE KEY: the field after KEY ('' when it is not there)
  awk -v k="$2" '{ for (i = 1; i < NF; i++) if ($i == k) { print $(i + 1); exit } }' <<<"$1"; }
mval2() {  # LINE KEY: the second field after KEY (the class line: "class 1:2 +N")
  awk -v k="$2" '{ for (i = 1; i < NF - 1; i++) if ($i == k) { print $(i + 2); exit } }' <<<"$1"; }
XPID=""
x6run() {  # LOG: x6 with this set in the background — beaten, and stopped on the runner's word (x6 itself never sleeps); XRC is its exit status. Returns 1 when a stop ended it (x6 is killed then)
  local t0=$SECONDS
  XRC=
  EVIDENCE="$HW8_EXP" GW="$GW" DEMAND="$DEMAND" SETS="$set" bash "$X6" > "$1" 2>&1 </dev/null &
  XPID=$!
  while running "$XPID"; do
    hw8_sleep 5 || { killtree -TERM "$XPID"; wait "$XPID" 2>/dev/null; XPID=""; echo "== x6 ended by a stop after $(( SECONDS - t0 )) s" >> "$1"; return 1; }
  done
  wait "$XPID"; XRC=$?; XPID=""
  return 0
}
e8_restore() { cmp -s "$Y" "$HW8_RAW/buyer-tollgate.yaml.before" || cp "$HW8_RAW/buyer-tollgate.yaml.before" "$Y"; }   # x6's own trap puts the config back; this is for the paths that kill x6
e8_finish() {  # the library's EXIT trap, behind what this experiment must undo first
  local rc=$?
  [ -z "$XPID" ] || killtree -KILL "$XPID"
  e8_restore
  (exit "$rc"); hw8_finish
}
trap e8_finish EXIT

hw8_begin e8 b1
CONC=""; SEEN=" "
for set in $SETS; do
  IFS=: read -r lead secs win <<<"$set"; win=${win:-30000}
  case "${lead:-x}${secs:-x}${win}" in ''|*[!0-9]*) hw8_setup_fail "HW8_X6_SETS: '$set' is not LEAD:SECS[:WINDOW_MS]" ;; esac
  tag=$lead; [ "$win" = 30000 ] || tag=${lead}w$(( win / 1000 ))
  case "$SEEN" in *" $tag "*) hw8_setup_fail "HW8_X6_SETS: '$set' names the tag $tag a second time" ;; esac
  SEEN="$SEEN$tag "
  lbl="$tag (renew_lead_ms $lead, window_ms $win, for $secs s)"
  hw8_mark "x6-$tag-a" b1
  t0=$SECONDS
  x6run "$HW8_RAW/x6-$tag.log" || exit 2
  hw8_num "x6_${tag}_seconds" $(( SECONDS - t0 )) s
  hw8_rc "$lbl: x6 ran to its end" "$XRC"
  hw8_mark "x6-$tag-b" b1
  e8_restore
  py money --peers "$PEERS" "$HW8_MARKS/x6-$tag-a" "$HW8_MARKS/x6-$tag-b" "${HW8_MAXRATIO:-0.02}" > "$HW8_RAW/money-$tag.txt" 2>&1 </dev/null || true
  line=$(dashline "$tag"); blk=$(setblock "$tag")
  if [ -z "$line" ]; then
    hw8_bool "$lbl: x6 measured the set (its => line)" 1 true
    hw8_note "$tag: no => line in $S: $(tail -n 2 "$HW8_RAW/x6-$tag.log" | tr '\n' ' ' | cut -c1-220)"
    CONC="$CONC$tag: not measured; "
  else
    hw8_bool "$lbl: x6 measured the set (its => line)" 0 true
    read -r early leaves lapses wins floor links <<<"$(dashvals <<<"$line")"
    hw8_num "${tag}_budget_ends_early_s" "$early" s
    hw8_num "${tag}_what_the_lead_leaves_s" "$leaves" s
    hw8_range "$lbl: budget windows the set measured" "$wins" "$MINWIN" 999999
    hw8_check "$lbl: windows that ran out before the next budget came" "$lapses" 0
    hw8_range "$lbl: the gateway's logged seconds in the set" "$links" 30 9999999
    hw8_range "$lbl: at the floor (share of the gateway's logged seconds, %)" "$(pct "$floor" "$links")" 0 1.0
    CONC="$CONC$tag: lapses $lapses of $wins, at the floor $floor of $links s; "
  fi
  pl=$(grep -m1 '^pulls: ' <<<"$blk")
  got=$(sed -nE 's/^pulls: .* received ([0-9.]+) MB in .*/\1/p' <<<"$pl")
  rate=$(sed -nE 's/^pulls: .* = ([0-9.]+) MB\/s.*/\1/p' <<<"$pl")
  case "${got:-x}${rate:-x}" in ''|*[!0-9.]*) hw8_bool "$lbl: x6's pull line names the bytes received and the rate" 1 true ;; *) hw8_bool "$lbl: x6's pull line names the bytes received and the rate" 0 true ;; esac
  lo=$(awk -v d="$DEMAND" 'BEGIN { printf "%.2f", d * 0.88 / 1000000 }'); hi=$(awk -v d="$DEMAND" 'BEGIN { printf "%.2f", d * 1.30 / 1000000 }')
  hw8_num "${tag}_download_rate_MBps" "$rate" MB/s
  hw8_range "$lbl: the downloads ran at about the demand (MB/s)" "${rate:--}" "$lo" "$hi"
  rec=$(grep -m1 '^offered, delivered, received: ' <<<"$blk")
  cnt=$(sed -nE "s/^offered, delivered, received: the gateway's counter ([0-9.]+) MB .*/\1/p" <<<"$rec")
  cr=$(awk -v a="$cnt" -v b="$got" 'BEGIN { print (a ~ /^[0-9.]+$/ && b ~ /^[0-9.]+$/ && b + 0 > 0) ? sprintf("%.3f", a / b) : "-" }')
  hw8_num "${tag}_gateway_counter_MB" "${cnt:--}" MB
  hw8_num "${tag}_downloads_got_MB" "${got:--}" MB
  hw8_num "${tag}_counter_over_received" "$cr"
  hw8_range "$lbl: the gateway's counter over the downloads' bytes (x6's own marks)" "$cr" 1.00 1.08
  CONC="${CONC}counter ÷ received $cr; "
  m=$(grep -m1 '^money b1:' "$HW8_RAW/money-$tag.txt" 2>/dev/null)
  T=$(mval "$m" to_payer); C=$(mval "$m" counter); K=$(mval2 "$m" class); D=$(mval "$m" dropped); Rx=$(mval "$m" rx)
  hw8_num "${tag}_to_payer_B" "${T:--}" B
  hw8_num "${tag}_nft_counter_B" "${C:--}" B   # the counter before the class queue: what master charged
  hw8_num "${tag}_class_bytes_B" "${K:--}" B
  hw8_num "${tag}_class_dropped_packets" "${D:--}" ""
  hw8_range "$lbl: charged over what the class delivered (to_payer ÷ class bytes; V3 reads the class)" "$(ratio "$T" "$K")" 0.98 1.02
  hw8_range "$lbl: charged over what the payer's wire received (to_payer ÷ rx)" "$(ratio "$T" "$Rx")" 0.98 1.02
  CONC="${CONC}to_payer ÷ class $(ratio "$T" "$K"); "
done
cmp -s "$Y" "$HW8_RAW/buyer-tollgate.yaml.before"; hw8_bool "the wire payer's config is as it was (lead and window)" "$?" true
# shellcheck disable=SC2034   # hw8_digest prints it
HW8_CONCLUSION="E8 on $HAVE: $CONC— no window running out and ≈ 0 % at the floor = finding 6 gone on V3 (the soak on master: lapses, 2.1–2.8 % at the floor, counter ÷ received 1.045)"
hw8_done
