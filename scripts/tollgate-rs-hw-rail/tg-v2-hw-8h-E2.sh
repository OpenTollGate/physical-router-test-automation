#!/usr/bin/env bash
# BUDGET: 25
# EXPECT: exit 0 — three payers at 2.5, 5 and 8 MB/s each get their class while all pull (received within 80–105 percent of it) and are metered to within 2 percent; the stranger is forwarded at wire speed, down and up, as no peer of the gateway; a lapsed payer's uplink is held near 460 kB/s by its floor (finding 3); under grants.max_rate the reserved rates together fill the cap and no more, a payer that asked for more is held at what was left, and every one is still metered
# E2 (plan v2 §6): many payers at once, and who rides for free (T4 on the wire), V0.
#   1. b1 2.5 / b2 5 / b3 8 MB/s, all downloading for HW8_DL s: class rate against received per payer,
#      the counter against received, the portal's load and RSS (heavy samples), the gateway's sampler.
#   2. b3's node stops under load: what b3 still receives (finding 8's number; E5 has the detail).
#   3. the stranger: a download and an upload — wire speed, no class, no counter.
#   4. b2 frozen until its budget lapses (the floor, 4096 B/s): a HW8_UP s upload, then thawed.
#   5. grants.max_rate = HW8_CAP_RATE in the gateway's config, all three demanding 8 MB/s (their class:
#      10). The cap is one purse: what a payer holds is gone for the next, and a refusal names what is
#      left, which the payer takes (the source's session tests say so). The rail's config goes back on
#      in every case.
# Env: HW8_DL (300), HW8_ST (30 s of the stranger's download, and of its upload), HW8_UP (120), HW8_STOP
#      (20), HW8_CAP_RATE (15000000 — one payer's whole class and half of another's), HW8_CAPS (40 s of
#      pulling under the cap), HW8_NO_CAP (1: part 5 is skipped).
set -uo pipefail
# shellcheck source=/dev/null   # the rail's library, wherever the work directory is
. "${HW8_LIBSH:-${TG_HW_HOME:-/tmp/opencode}/tg-v2-hw-8h-lib.sh}"
hw8_exp_init
[ -e /run/netns/tg-v2-s ] || hw8_by up s >/dev/null   # the stage makes the stranger's wire; a `down all` may have taken it
hw8_require b1 b2 b3 s
DL=${HW8_DL:-300}; ST=${HW8_ST:-30}; UP=${HW8_UP:-120}; STOP=${HW8_STOP:-20}
CAP=${HW8_CAP_RATE:-15000000}; CAPS=${HW8_CAPS:-40}; ASK=8000000   # what every payer asks under the cap
FLOOR=${HW8_FLOOR:-4096}
declare -A DEM=([b1]=2500000 [b2]=5000000 [b3]=8000000) V=()
# shellcheck disable=SC2034   # the library's EXIT trap reads HW8_LEASE_LOST
stop_on() { [ "$1" != 3 ] || HW8_LEASE_LOST=1; exit 2; }   # 3 the lease is gone, 4 the runner's stop: the trap writes the verdict
ratio() { python3 -c 'import sys; a, b = float(sys.argv[1] or 0), float(sys.argv[2] or 0); print(f"{a / b:.3f}" if b else "0.000")' "$1" "$2"; }
mn() { sed -n "s#^money $2: .* $3 \([+-][0-9]*\).*#\1#p" "$HW8_RAW/money-$1.txt" | head -n 1; }        # TAG PAYER FIELD (signed; `#` separates: a field may hold a slash)
mf() { sed -n "s#^money $2: .* $3 \([0-9.]*\).*#\1#p" "$HW8_RAW/money-$1.txt" | head -n 1; }           # TAG PAYER FIELD (a plain number)
rates() {  # RX_LOG FROM TO → V[...]: the per-column bytes and rates between a column's first and last reading inside [FROM, TO]
  local k v; V=()
  python3 "$R/tg-v2-hw-8h-rxrate.py" "$@" > "$1.rates" 2>&1 || hw8_anomaly "$1: the rate parser did not run"
  while IFS='=' read -r k v; do V[$k]=$v; done < "$1.rates"
}
three() {  # NAME SECS: b1, b2 and b3 pull for SECS between marks → raw/money-NAME.txt; TA..TB: the pulls' own time
  hw8_begin "$1-a" b1 b2 b3
  local id
  for id in b1 b2 b3; do hw8_pullbg "$1-$id" "$id" "$2"; done
  TA=$(date +%s.%N); hw8_sleep "$2" || exit 2; TB=$(date +%s.%N)
  for id in b1 b2 b3; do hw8_pullend "$1-$id" >/dev/null; done
  hw8_end "$1-b" b1 b2 b3
  py money --peers "$PEERS" "$HW8_MARKS/$1-a" "$HW8_MARKS/$1-b" "${HW8_MAXRATIO:-0.02}" > "$HW8_RAW/money-$1.txt" 2>&1 </dev/null
}
nup() {  # ID SECS: a station's upload to the sink, a bare curl from its own namespace → the tool's own line
  local out
  hw8_props "$1"
  out=$(ip netns exec "$HW8_NS" curl -s --max-time "$2" -o /dev/null -w 'http=%{http_code} bytes=%{size_upload} speed_Bps=%{speed_upload} time=%{time_total}\n' \
        -T "$HW/www/blob-up" "http://192.0.2.10:8081/" </dev/null 2>&1)
  head -n 1 <<<"$out"
}
ndl() {  # ID SECS: a station's download from the origin, a bare curl from its own namespace → the tool's own line
  local out
  hw8_props "$1"
  out=$(ip netns exec "$HW8_NS" curl -s --max-time "$2" -o /dev/null -w 'http=%{http_code} bytes=%{size_download} speed_Bps=%{speed_download} time=%{time_total}\n' \
        "$ORIGIN" </dev/null 2>&1)
  head -n 1 <<<"$out"
}
speed() { sed -n 's/.*speed_Bps=\([0-9]*\).*/\1/p' <<<"$1" | head -n 1; }

# ---- what the parts share
out=$(hw8_by stranger); rc=$?   # the stranger's address: nobody ever paid from it (set again, whatever ran before)
[ $rc -eq 0 ] || hw8_setup_fail "the stranger's address is not set: $out"
sip=$(sed -n 's/^stranger: //p' <<<"$out" | head -n 1)
[ -n "$sip" ] || hw8_setup_fail "the stranger's address is not read: $out"
http() { sed -n 's/.*http=\([0-9]*\).*/\1/p' <<<"$1" | head -n 1; }
cls() { gpeer "$1" shaped_rate; }   # a payer's class now (gpeer's exit status)
dc() { echo $(( ${DEM[$1]} * 5 / 4 )); }   # the class a wire payer's demand makes (a quarter over it)
over() {  # VALUE BASE → their ratio, '' when either is not a whole number
  case "$1" in ''|*[!0-9]*) echo '' ;; *) case "$2" in ''|*[!0-9]*) echo '' ;; *) ratio "$1" "$2" ;; esac ;; esac
}
gwanswers() {  # the gateway answers its control socket with a snapshot again: 0 yes, 1 not within 60 s, 3 the lease is gone
  local _ s rc
  for _ in $(seq 1 30); do
    s=$(gsnap); rc=$?
    [ $rc -eq 3 ] && return 3
    grep -q '"peers"' <<<"$s" && return 0
    hw8_sleep 2 || { [ -z "${HW8_LEASE_LOST:-}" ] || return 3; return 4; }
  done
  return 1
}
gcfgset() {  # FILE: the gateway's config replaced (its md5 read back) and the gateway restarted on it
  local want got
  [ -s "$1" ] || { hw8_anomaly "cfg: no such config: $1"; return 1; }
  gwr 'test -f /tmp/tg-v2/tollgate.yaml.prev || cp /tmp/tg-v2/tollgate.yaml /tmp/tg-v2/tollgate.yaml.prev' </dev/null || return $?
  want=$(md5sum "$1" | cut -d' ' -f1)
  got=$(gwr 'cat > /tmp/tg-v2/tollgate.yaml.new && md5sum /tmp/tg-v2/tollgate.yaml.new | cut -d" " -f1' 60 < "$1") || return $?
  [ "$(head -n 1 <<<"$got")" = "$want" ] || { hw8_anomaly "cfg: the portal read back another md5 ($got)"; return 1; }
  hw8_beat
  gwr sh 240 <<'EOF' || return $?
cd /tmp/tg-v2 && ./stop.sh && mv tollgate.yaml.new tollgate.yaml && ./start.sh
EOF
  gwanswers
}

# 1. three payers, all downloading: each gets its class, each is metered
P1=""
for id in b1 b2 b3; do
  hw8_buy "$id" "${DEM[$id]}"; rc=$?
  case $rc in 3|4) stop_on "$rc" ;; esac
  hw8_bool "1: $id has its class at ${DEM[$id]} B/s" "$rc" true
done
hw8_rxlog_start E2 b1 b2 b3 >/dev/null; hw8_gwsample_start E2 1 5 >/dev/null
hw8_begin full-a b1 b2 b3
for id in b1 b2 b3; do hw8_pullbg "full-$id" "$id" "$DL"; done
t1a=$(date +%s.%N); t0=$SECONDS; hw8_note "1: at 0 s: $(hw8_heavy)"
for q in 1 2 3; do   # the portal's load and memory at the quarters (a sample takes a few seconds itself)
  n=$(( t0 + q * DL / 4 - SECONDS )); if [ "$n" -gt 0 ]; then hw8_sleep "$n" || exit 2; fi
  hw8_note "1: at $(( q * DL / 4 )) s: $(hw8_heavy)"
done
n=$(( t0 + DL - SECONDS )); if [ "$n" -gt 0 ]; then hw8_sleep "$n" || exit 2; fi
t1b=$(date +%s.%N)   # the pulls' own time: the receive log outlives them, and idles before them
for id in b1 b2 b3; do hw8_pullend "full-$id" >/dev/null; done
hw8_rxlog_stop E2 >/dev/null; hw8_gwsample_stop E2 >/dev/null
hw8_end full-b b1 b2 b3
py money --peers "$PEERS" "$HW8_MARKS/full-a" "$HW8_MARKS/full-b" "${HW8_MAXRATIO:-0.02}" > "$HW8_RAW/money-full.txt" 2>&1 </dev/null
rates "$HW8_RAW/rx-E2.log" "$t1a" "$t1b"
for id in b1 b2 b3; do
  c=$(cls "$id"); rc=$?; case $rc in 3|4) stop_on "$rc" ;; esac
  r=$(over "${V[${id}_Bps]:-}" "$c"); m=$(mf full "$id" 'counter/rx')
  hw8_range "1: $id receives what its class gives (its rate over the class)" "${r:-x}" 0.80 1.05
  hw8_range "1: $id is metered to what it receives (counter over received)" "${m:-x}" 0.98 1.02
  hw8_num "1_${id}_rate_over_class" "${r:-?}"; hw8_num "1_${id}_counter_over_rx" "${m:-?}"
  P1="$P1 $id ${r:-?} of its class, metered ${m:-?};"
done
hw8_has "1: no payer's money line carries an anomaly" "$(grep -c '^MONEY-ANOMALY' "$HW8_RAW/money-full.txt")" '^0$'
hw8_note "1: $(grep '^money ' "$HW8_RAW/money-full.txt" | cut -c1-330 | tr '\n' '|')"

# 2. b3's node stops under load: what b3 still gets, and whether the others keep theirs
hw8_rxlog_start E2-stop b1 b2 b3 >/dev/null
for id in b1 b2 b3; do hw8_pullbg "stop-$id" "$id" $(( STOP + 20 )); done
hw8_sleep 5 || exit 2
hw8_begin stop-away-a b1 b2 b3
ta=$(date +%s.%N); hw8_by stop b3 >/dev/null
hw8_sleep "$STOP" || exit 2
tb=$(date +%s.%N); hw8_by start b3 "${DEM[b3]}" >/dev/null
hw8_end stop-away-b b1 b2 b3
gwait b3 shaped_rate "$(dc b3)" 60 3 </dev/null; rc=$?
case $rc in 3|4) stop_on "$rc" ;; esac
hw8_bool "2: b3's class is back within 60 s" "$rc" true
for id in b1 b2 b3; do hw8_pullend "stop-$id" >/dev/null; done
hw8_rxlog_stop E2-stop >/dev/null
py money --peers "$PEERS" "$HW8_MARKS/stop-away-a" "$HW8_MARKS/stop-away-b" "${HW8_MAXRATIO:-0.02}" > "$HW8_RAW/money-stop-away.txt" 2>&1 </dev/null
rates "$HW8_RAW/rx-E2-stop.log" "$ta" "$tb"
d=$(mn stop-away b3 drawn); x=$(mn stop-away b3 rx)
r3=$(over "${V[b3_Bps]:-}" "$(dc b3)"); m3=$(over "${d#+}" "$x")
hw8_num 2_b3_received_while_away_B "${V[b3_bytes]:-?}"
hw8_num 2_b3_rate_over_class_while_away "${r3:-?}"
hw8_num 2_b3_metered_while_away "${m3:-?}"
for id in b1 b2; do
  r=$(over "${V[${id}_Bps]:-}" "$(dc "$id")")
  hw8_range "2: $id keeps at least 60 percent of its class while b3's node is away" "${r:-x}" 0.60 1.05
  hw8_num "2_${id}_rate_over_class_while_b3_away" "${r:-?}"
done
hw8_note "2: b3's money line while away: $(grep '^money b3' "$HW8_RAW/money-stop-away.txt" | cut -c1-330)"
P2="b3 away $STOP s: received ${V[b3_bytes]:-?} B, ${r3:-?} of its class, metered ${m3:-?}; b1 ${V[b1_Bps]:-?} B/s, b2 ${V[b2_Bps]:-?} B/s meanwhile"

# 3. the stranger: no class, no counter, wire speed both ways
l=$(ndl s "$ST"); u=$(nup s "$ST")
hw8_note "3: the stranger: download $l| upload $u"
hw8_range "3: the stranger's download answers (http status)" "$(http "$l")" 200 299
hw8_range "3: the stranger's upload answers (http status)" "$(http "$u")" 200 299
hw8_range "3: the stranger downloads at wire speed (B/s)" "$(speed "$l")" 20000000 999999999999
hw8_range "3: the stranger uploads at wire speed (B/s)" "$(speed "$u")" 10000000 999999999999
hw8_check "3: the stranger is no peer of the gateway (its address in the snapshot)" "$(gsnap </dev/null | grep -cF -- "$sip")" 0
P3="stranger: down $(speed "$l") B/s, up $(speed "$u") B/s"

# 4. b2 frozen until its budget lapses: the floor holds its uplink (finding 3); thawed, it pays again
hw8_by freeze b2 >/dev/null; hw8_rc "4: b2's stack is frozen" "$?" 0
gwait b2 shaped_rate "$FLOOR" 90 3 </dev/null; rc=$?
case $rc in 3|4) stop_on "$rc" ;; esac
hw8_bool "4: b2's class drops to the floor while its stack is frozen (within 90 s)" "$rc" true
hw8_begin floor-a b1 b2 b3
l=$(hw8_by uplink b2 "$UP")
hw8_end floor-b b1 b2 b3
py money --peers "$PEERS" "$HW8_MARKS/floor-a" "$HW8_MARKS/floor-b" "${HW8_MAXRATIO:-0.02}" > "$HW8_RAW/money-floor.txt" 2>&1 </dev/null
f=$(speed "$l"); d=$(mn floor b2 drawn)
hw8_note "4: b2's uplink at the floor: $l"
hw8_range "4: finding 3 — a lapsed payer's uplink is held near 460 kB/s (B/s)" "${f:-x}" 200000 900000
hw8_num 4_uplink_at_the_floor_Bps "${f:-?}"; hw8_num 4_b2_drawn_during_that_uplink_B "${d:-?}"
hw8_by thaw b2 >/dev/null; hw8_rc "4: b2's stack is thawed" "$?" 0
gwait b2 shaped_rate "$(dc b2)" 60 3 </dev/null; rc=$?
case $rc in 3|4) stop_on "$rc" ;; esac
hw8_bool "4: b2's class is back within 60 s of the thaw" "$rc" true
l=$(hw8_by uplink b2 20); p=$(speed "$l")
hw8_note "4: b2's uplink paying again: $l"
hw8_range "4: a paying payer's uplink runs free (B/s)" "${p:-x}" 5000000 999999999999
hw8_num 4_uplink_paying_Bps "${p:-?}"
P4="frozen b2: uplink ${f:-?} B/s at the floor, drawn ${d:-?} B; thawed: ${p:-?} B/s"

# 5. grants.max_rate: one purse — what a payer holds is gone for the next; a refusal names what is left
P5="not run (HW8_NO_CAP)"
if [ "${HW8_NO_CAP:-0}" != 1 ]; then
  P5="not run: the gateway's config was not read"
  o=$HW8_RAW/tollgate.yaml.orig; n=$HW8_RAW/tollgate.yaml.cap
  gwr 'cat /tmp/tg-v2/tollgate.yaml' 60 </dev/null > "$o" 2>/dev/null
  hw8_sanity "5: the gateway's config is read (it has a grants block)" "$(grep -c '^grants:' "$o" 2>/dev/null)" 1
  if grep -q '^grants:' "$o" 2>/dev/null; then
    python3 - "$o" "$n" "$CAP" <<'PYEOF' || hw8_anomaly "5: the capped config was not written (python rc $?)"
import sys
src, dst, cap = sys.argv[1], sys.argv[2], int(sys.argv[3])
lines = open(src).read().split("\n")
g = next((i for i, l in enumerate(lines) if l.rstrip() == "grants:"), None)
if g is None:
    sys.exit("no grants block")
end = next((j for j in range(g + 1, len(lines)) if lines[j].strip() and not lines[j][0].isspace()), len(lines))
block = lines[g + 1:end]
hit = [i for i, l in enumerate(block) if l.split(":")[0].strip() == "max_rate"]
new = f"  max_rate: {cap}"
if hit:
    block[hit[0]] = new
else:
    block.insert(0, new)
open(dst, "w").write("\n".join(lines[:g + 1] + block + lines[end:]))
try:
    import yaml
    assert int(yaml.safe_load(open(dst))["grants"]["max_rate"]) == cap
except ImportError:
    pass
PYEOF
    gcfgset "$n"; rc=$?
    case $rc in 3|4) stop_on "$rc" ;; esac
    hw8_bool "5: the gateway runs with the capped config" "$rc" true
    if [ "$rc" -eq 0 ]; then
      for id in b1 b2 b3; do hw8_by restart "$id" "$ASK" >/dev/null 2>&1 || hw8_anomaly "$id: the stack did not restart"; done
      hw8_sleep 20 || exit 2
      sum=0; under=0; P5="cap $CAP B/s:"
      for id in b1 b2 b3; do
        rr=$(gpeer "$id" reserved_rate); rc=$?; case $rc in 3|4) stop_on "$rc" ;; esac
        sr=$(cls "$id"); rc=$?; case $rc in 3|4) stop_on "$rc" ;; esac
        hw8_num "5_${id}_reserved_rate" "${rr:-?}" B/s; hw8_num "5_${id}_shaped_rate" "${sr:-?}" B/s
        case $rr in ''|*[!0-9]*) rr=0 ;; esac; sum=$(( sum + rr ))
        [ "${sr:-0}" -lt $(( ASK * 5 / 4 )) ] && under=$(( under + 1 ))
        P5="$P5 $id reserved ${rr:-?}, class ${sr:-?};"
      done
      s=$(over "$sum" "$CAP")
      hw8_range "5: the reserved rates together fill the cap, and no more (their sum over the cap)" "${s:-x}" 0.95 1.05
      hw8_range "5: payers held below the class they asked for" "$under" 1 3
      hw8_rxlog_start cap b1 b2 b3 >/dev/null
      three cap "$CAPS"
      hw8_rxlog_stop cap >/dev/null
      rates "$HW8_RAW/rx-cap.log" "$TA" "$TB"
      for id in b1 b2 b3; do
        c=$(cls "$id"); r=$(over "${V[${id}_Bps]:-}" "$c"); m=$(mf cap "$id" 'counter/rx')
        if [ "${c:-0}" -ge 100000 ]; then hw8_range "5: $id receives what it was given (its rate over its class)" "${r:-x}" 0.60 1.05; fi
        [ -z "$m" ] || hw8_range "5: $id is metered to what it receives (counter over received)" "$m" 0.98 1.02
        hw8_num "5_${id}_rate_over_class" "${r:-?}"; hw8_num "5_${id}_counter_over_rx" "${m:-?}"
      done
      hw8_has "5: no payer's money line carries an anomaly" "$(grep -c '^MONEY-ANOMALY' "$HW8_RAW/money-cap.txt")" '^0$'
      hw8_note "5: $(grep '^money ' "$HW8_RAW/money-cap.txt" | cut -c1-330 | tr '\n' '|')"
    fi
    gcfgset "$o"; rc=$?
    case $rc in 3|4) stop_on "$rc" ;; esac
    hw8_bool "5: the rail's config is back on (the gateway restarted with it)" "$rc" true
    P5="$P5 config back on: $([ "$rc" -eq 0 ] && echo yes || echo NO)"
  fi
fi

# shellcheck disable=SC2034   # hw8_digest prints it
HW8_CONCLUSION="1:$P1 | 2: $P2 | 3: $P3 | 4: $P4 | 5: $P5"
hw8_done
