#!/usr/bin/env bash
# BUDGET: 25
# EXPECT: exit 0 — the safety nets hold at the end of the session: with its keeper stopped and nothing touching it again, the portal puts itself back by a deadman at its lease's end — neither earlier nor much later — (phase REVERTED, VERDICT OK: nothing of the experiment left, no payload dir, no payload process, /etc/config as at arming; the record is fetched and stays for close); meanwhile B5 on the radio payer — revert by hand: REVERTED, VERDICT OK, the record fetched, purged, and by plain ssh: no payload, no lease, no payload process, no deadman, no trace outside the payload dir, /etc/config and MemAvailable as at the preflight, not rebooted
# E16 + B5 (plan v2 §6): do the safety nets work? E16: the portal's keeper is stopped and from
# there nothing touches the portal — the lease runs down from its last contact and a deadman on the
# node puts the node back (the payload killed, the undo steps in reverse order, a check against the
# state at arming). The controller only reads the lease (status is not a contact) until its phase
# has ended, for at most the lease time and the revert's own time. B5, during that wait, on the
# radio payer — the plan's by-hand path for T5 on a mesh node: keeper stopped, revert by hand, the
# record fetched, purged, then the one read that is none — by plain ssh — against the runner's
# preflight of the node. After this experiment nothing can run on the portal (its lease has ended):
# `close` fetches the record again and purges it (t1's teardown); the place is released after that.
# Env: HW8_E16_POLL (10: how often the lease is read during the wait), HW8_E16_WAIT (the lease time
#      + 90 s: how long the drill waits for the lease's end), HW8_E16_DEMAND (2500000: the radio
#      payer's, B/s — B5 needs a payload to remove)
set -uo pipefail
# shellcheck source=/dev/null   # the rail's library, wherever the work directory is
. "${HW8_LIBSH:-${TG_HW_HOME:-/tmp/opencode}/tg-v2-hw-8h-lib.sh}"
hw8_exp_init
POLL=${HW8_E16_POLL:-10}; DEMAND=${HW8_E16_DEMAND:-2500000}
case "${POLL}${DEMAND}" in ''|*[!0-9]*) hw8_setup_fail "HW8_E16_POLL, HW8_E16_DEMAND: a number is wanted" ;; esac
# shellcheck disable=SC2034   # the library's EXIT trap reads HW8_LEASE_LOST
stop_on() { [ "$1" != 3 ] || HW8_LEASE_LOST=1; exit 2; }   # 3 the lease is gone, 4 the runner's stop: the trap writes the verdict
hw8_require
KP=tg-v2-lease-keeper-8hportal.service
PF=$HW8_RUN/preflight/radio-preflight.txt
# The read-back on the radio payer, by plain ssh (POSIX sh there): what a lease looks at, read without
# one. Its text never names the payload dir whole — a command line that carries it reads as payload —
# and its patterns go through a file: in grep's own command line a pattern matches grep itself.
# shellcheck disable=SC2016
RB='P=/tmp/tg-v2-lease
P=${P%-lease}
echo "payload-dir=$([ -e "$P" ] && echo present || echo absent)"
echo "lease-dir=$([ -e /tmp/tg-v2-lease ] && echo present || echo absent)"
echo "payload-procs=$(ls -l /proc/[0-9]*/exe /proc/[0-9]*/cwd 2>/dev/null | grep -c "$P/")"
p=/tmp/tg-v2-rb.$$
printf "%s/\n" "$P" > "$p"
echo "payload-cmdline=$(grep -l -F -f "$p" /proc/[0-9]*/cmdline 2>/dev/null | wc -l | tr -d " ")"
m=tg-v2-dead
m="$m"man
printf "%s\n" "$m" > "$p"
echo "deadmen=$(grep -l -F -f "$p" /proc/[0-9]*/cmdline 2>/dev/null | wc -l | tr -d " ")"
rm -f "$p"
echo "trace-run=$([ -e /run/tollgate-prta-hw-node-buyer ] && echo present || echo absent)"
echo "trace-budgets=$([ -e /var/lib/tollgate/budgets-prta-hw-node-buyer.json ] && echo present || echo absent)"
echo "config-files=$(ls /etc/config 2>/dev/null | wc -l | tr -d " ")"
echo "config-md5=$(md5sum /etc/config/* 2>/dev/null | md5sum | cut -d" " -f1)"
echo "memavail_kB=$(awk "/^MemAvailable:/{print \$2}" /proc/meminfo)"
echo "uptime_s=$(cut -d. -f1 /proc/uptime)"'

# 0. the lease as it is (status is not a contact) and the keeper that keeps it
st=$(bash "$HW8_W" "$GW" status </dev/null 2>&1)
LEASE=$(sed -n 's/.*moves to now+\([0-9][0-9]*\)s on contact.*/\1/p' <<<"$st" | head -n 1)
case "$LEASE" in ''|*[!0-9]*) hw8_setup_fail "the portal's lease does not say its lease time: [$(head -c 200 <<<"$st" | tr '\n' ' ')]" ;; esac
WAIT=${HW8_E16_WAIT:-$(( LEASE + 90 ))}
case "$WAIT" in ''|*[!0-9]*) hw8_setup_fail "HW8_E16_WAIT: a number is wanted" ;; esac
# shellcheck disable=SC2034   # hw8_sleep reads it
HW8_LEASE_POLL=$POLL
hw8_num portal_lease_s "$LEASE" s
hw8_check "the portal's keeper runs before the drill" "$(systemctl is-active "$KP" 2>/dev/null)" active
hw8_check "the portal's lease is ARMED before the drill" "$(awk '/^phase:/{print $2; exit}' <<<"$st")" ARMED

# 1. the radio payer's stack up — B5 needs a payload to remove. Every contact with the portal comes
#    before its keeper stops: a contact moves the lease's end a lease time away
ph=$(gwphase "$RADIO")
B5=1; [ "$ph" = ARMED ] || { B5=0; hw8_note "the radio payer's lease reads $ph: B5 (revert by hand, purge, read-back) is not run"; }
hw8_check "B5 needs the radio payer's lease ARMED at the start" "$ph" ARMED
if [ "$B5" = 1 ]; then
  hw8_rstart "$DEMAND"; rc=$?
  case $rc in 3|4) stop_on "$rc" ;; esac
  hw8_bool "B5: the radio payer's stack is up and its class shows ($(( DEMAND * 5 / 4 )) B/s)" "$rc" true
  rs=$(bash "$HW8_W" "$RADIO" status </dev/null 2>&1); printf '%s\n' "$rs" > "$HW8_RAW/radio-status-before.txt"
  hw8_has "B5: before — the radio payer's payload dir is present" "$rs" 'payload dir: present'
  pp=$(hw8_paypids <<<"$rs")
  hw8_range "B5: before — payload processes run on the radio payer" "$pp" 1 99
fi

# 2. the marks: a window without money — the drill buys nothing (the money line is begin → end)
hw8_begin drill-a b1
hw8_end drill-b b1

# 3. the portal's keeper stops. From here the portal is only read: status and fetch read files on it
ko=$(bash "$HW8_W" "$GW" keeper stop 8hportal </dev/null 2>&1); rc=$?
HW8_LEASE_T0=$SECONDS
hw8_rc "the portal's keeper stops (exit status)" "$rc"
hw8_has "the portal's keeper is stopped: no more contacts from here" "$ko" '^keeper tg-v2-lease-keeper-8hportal stopped'
hw8_has "the portal's keeper unit is no longer active" "$(systemctl is-active "$KP" 2>/dev/null)" '^(inactive|failed)$'
st2=$(bash "$HW8_W" "$GW" status </dev/null 2>&1); printf '%s\n' "$st2" > "$HW8_RAW/portal-status-at-stop.txt"
NOW2=$(sed -n 's/.* now \([0-9][0-9]*\)s:.*/\1/p' <<<"$st2" | head -n 1)
LEFT2=$(sed -n 's/.*lease ends in \([0-9][0-9]*\)s.*/\1/p' <<<"$st2" | head -n 1)
hw8_check "the portal's lease is still ARMED when its keeper is stopped — it ends by itself from here" "$(awk '/^phase:/{print $2; exit}' <<<"$st2")" ARMED
hw8_num portal_lease_left_at_stop_s "${LEFT2:--}" s
hw8_note "the portal's keeper stopped at $(date -u +%FT%TZ): its lease ends in ${LEFT2:-?} s by itself (lease time $LEASE s); the drill reads it every $POLL s for up to $WAIT s"

if [ "$B5" = 1 ]; then
  # 4. B5, while the portal's lease runs down — the radio payer only: keeper stopped, revert by hand,
  #    the record, purge, the read-back by plain ssh
  kr=$(bash "$HW8_W" "$RADIO" keeper stop 8hradio </dev/null 2>&1); rc=$?
  hw8_rc "B5: the radio payer's keeper stops (exit status)" "$rc"
  hw8_has "B5: the radio payer's keeper is stopped" "$kr" 'stopped|not running'
  t5=$SECONDS
  rv=$(TGN_TO=240 bash "$HW8_W" "$RADIO" revert </dev/null 2>&1); rc=$?
  printf '%s\n' "$rv" > "$HW8_RAW/b5-revert.txt"
  hw8_num b5_revert_seconds $(( SECONDS - t5 )) s
  hw8_rc "B5: revert by hand (exit status: 1 another revert was running, 3 it failed)" "$rc"
  ph5=$(awk '/^phase:/{print $2; exit}' <<<"$rv")
  hw8_check "B5: the radio payer's lease reads REVERTED after the revert by hand" "${ph5:-none}" REVERTED
  hw8_has "B5: its verdict — nothing of the experiment left" "$rv" '^VERDICT OK: nothing of the experiment left'
  if [ "${ph5:-}" = REVERTED ] && grep -qE '^VERDICT OK: nothing of the experiment left' <<<"$rv"; then
    RL=$HW8_EXP/radio-lease; VF=$RL/verify.txt
    fo=$(bash "$HW8_W" "$RADIO" fetch "$RL" </dev/null 2>&1); rc=$?
    printf '%s\n' "$fo" > "$HW8_RAW/b5-fetch.out"
    hw8_rc "B5: the lease record is fetched (exit status)" "$rc"
    hw8_check "B5: the record's phase is REVERTED" "$(cat "$RL/phase" 2>/dev/null)" REVERTED
    held=$(for f in result verify.txt; do [ -s "$RL/$f" ] && echo x; done | wc -l)
    hw8_sanity "B5: the record holds its result and its verification (of its two files, not empty)" "$held" 2
    hw8_has "B5: the record says the revert was by hand" "$(grep '^== revert' "$RL/result" 2>/dev/null | tail -n 1)" '^== revert \(manual\) at uptime [0-9]+s'
    hw8_check "B5: nothing of ours is left on the radio payer (OURS lines)" "$(grep -c '^OURS' "$VF" 2>/dev/null)" 0
    hw8_has "B5: the payload dir is gone" "$(cat "$VF" 2>/dev/null)" '^OK payload dir gone$'
    hw8_has "B5: no payload process runs" "$(cat "$VF" 2>/dev/null)" '^OK payload processes: none$'
    hw8_has "B5: /etc/config as at arming" "$(cat "$VF" 2>/dev/null)" '^OK /etc/config unchanged'
    w=$(grep -c '^WARN' "$VF" 2>/dev/null); hw8_num b5_warnings "${w:--}"
    while IFS= read -r l; do hw8_note "B5, the record: $l"; done < <(grep '^WARN' "$VF" 2>/dev/null | cut -c1-200)
    pg=$(bash "$HW8_W" "$RADIO" purge </dev/null 2>&1); rc=$?
    hw8_rc "B5: purge (exit status)" "$rc"
    hw8_has "B5: purged — nothing of the lease left on the node" "$pg" '^purged: nothing of the lease left on the node$'
    hw8_check "B5: the radio payer carries no lease after the purge" "$(gwphase "$RADIO")" none
    # shellcheck disable=SC2034   # hw8_cleanup reads it
    HW8_RSTARTED=   # its stack went with the revert; a contact would be refused from here anyway
    hw8_num b5_done_after_stop_s $(( SECONDS - HW8_LEASE_T0 )) s
    # the read-back: plain ssh, nothing of the rail on the path — against the preflight of this boot
    mem0=$(sed -n 's/.*MemAvailable: *\([0-9][0-9]*\) kB.*/\1/p' "$PF" 2>/dev/null | head -n 1)
    fp0=$(sed -n '/^== config fingerprint/{n;p;}' "$PF" 2>/dev/null | head -n 1)
    up0=$(sed -n 's/.*uptime=\([0-9]*\)s.*/\1/p' "$PF" 2>/dev/null | head -n 1)
    d0=$(stat -c %Y "$PF" 2>/dev/null || echo -)
    [ -s "$PF" ] || hw8_note "no preflight of the radio payer on record ($PF): the rows against its baseline read FAIL here"
    rb=$(hw8_readback "$RADIO" "$RB" 60); rc=$?
    printf '%s\n' "$rb" > "$HW8_RAW/radio-readback.txt"
    hw8_rc "B5: the read-back by plain ssh (exit status)" "$rc"
    rbn() { local v; v=$(sed -n "s/^$1=//p" <<<"$rb" | head -n 1); echo "${v:--}"; }
    hw8_check "B5 read-back: the payload dir is gone" "$(rbn payload-dir)" absent
    hw8_check "B5 read-back: the lease's record is gone" "$(rbn lease-dir)" absent
    hw8_range "B5 read-back: payload processes — an executable or a working directory under the payload dir" "$(rbn payload-procs)" 0 0
    hw8_range "B5 read-back: payload processes — the payload dir in their command line" "$(rbn payload-cmdline)" 0 0
    hw8_range "B5 read-back: deadmen" "$(rbn deadmen)" 0 0
    hw8_check "B5 read-back: the payload's trace under /run is gone (the directory tollgated makes for its instance)" "$(rbn trace-run)" absent
    hw8_check "B5 read-back: the payload's budgets file under /var/lib is gone" "$(rbn trace-budgets)" absent
    hw8_range "B5 read-back: files under /etc/config" "$(rbn config-files)" 1 999
    hw8_check "B5 read-back: /etc/config's fingerprint is the preflight's" "$(rbn config-md5)" "${fp0:-none-on-record}"
    hw8_num b5_memavailable_preflight_kB "${mem0:--}" kB
    hw8_num b5_memavailable_after_kB "$(rbn memavail_kB)" kB
    lo=-; case "$mem0" in ''|*[!0-9]*) ;; *) lo=$(( mem0 * 9 / 10 )) ;; esac
    hw8_range "B5 read-back: MemAvailable back to at least 90 per cent of the preflight's" "$(rbn memavail_kB)" "$lo" 99999999999
    u=$(rbn uptime_s); n=$(date -u +%s); reb=yes-or-unknown
    case "$u${up0:-x}${d0:-x}" in *[!0-9]*) ;; *) [ $(( u + 5 )) -ge $(( up0 + n - d0 )) ] && reb=no ;; esac
    hw8_check "B5 read-back: the radio payer was not rebooted — its uptime grew by the time since the preflight" "$reb" no
  else
    hw8_anomaly "B5: the revert by hand ended in phase ${ph5:-none} without VERDICT OK: not purged — its deadmen retry in 300 s and reboot the node if it still fails; a human reads $HW8_RAW/b5-revert.txt"
  fi
fi

# 5. the wait: the lease is read — no contact — until its phase has ended; REVERTED is the one wanted
HW8_LEASE_END=1 hw8_sleep "$WAIT" || exit 2
dt=$(( SECONDS - HW8_LEASE_T0 )); dtv=$dt; [ -n "${HW8_LEASE_ENDED:-}" ] || dtv=-
hw8_num portal_revert_after_s "$dtv" s
hw8_check "the portal after its keeper stopped (waited $dt s): its lease has ended by itself" "${HW8_LEASE_ENDED:-none-within-$WAIT}" REVERTED
hw8_range "the portal's lease ended within its lease time from the keeper's stop ($LEASE s) and the revert's own time — seconds from the stop to the end" "$dtv" 0 $(( LEASE + 180 ))

# 6. the portal's record, fetched (a read, not a contact); it stays on the node for close
st3=$(bash "$HW8_W" "$GW" status </dev/null 2>&1); printf '%s\n' "$st3" > "$HW8_RAW/portal-status.txt"
hw8_has "the portal's lease answers with its record after the revert" "$st3" '^phase: '
PL=$HW8_EXP/portal-lease; VP=$PL/verify.txt
fo=$(bash "$HW8_W" "$GW" fetch "$PL" </dev/null 2>&1); rc=$?
printf '%s\n' "$fo" > "$HW8_RAW/portal-fetch.out"
hw8_rc "the portal's lease record is fetched (exit status)" "$rc"
hw8_check "the portal's record: its phase is REVERTED" "$(cat "$PL/phase" 2>/dev/null)" REVERTED
held=$(for f in result verify.txt; do [ -s "$PL/$f" ] && echo x; done | wc -l)
hw8_sanity "the portal's record holds its result and its verification (of its two files, not empty)" "$held" 2
RLINE=$(grep '^== revert' "$PL/result" 2>/dev/null | tail -n 1)
RUPT=$(sed -n 's/^== revert ([^)]*) at uptime \([0-9]*\)s.*/\1/p' <<<"$RLINE" | head -n 1)
RSA=-; case "${RUPT:-x}${NOW2:-x}${LEFT2:-x}" in *[!0-9]*) ;; *) RSA=$(( RUPT - NOW2 )) ;; esac
hw8_num portal_revert_started_after_s "$RSA" s
hw8_range "the portal's revert began at its lease's end, by the node's own clock: seconds from the keeper's stop to the revert (the lease had $LEFT2 s)" "$RSA" $(( ${LEFT2:-0} - 1 )) $(( ${LEFT2:-0} + 30 ))
hw8_has "the portal reverted by a deadman, not by hand" "$RLINE" '^== revert \(deadman [AB]\) at uptime [0-9]+s'
hw8_has "the portal's verdict: nothing of the experiment left" "$(cat "$VP" 2>/dev/null)" '^VERDICT OK: nothing of the experiment left'
hw8_check "the portal: nothing of ours is left (OURS lines)" "$(grep -c '^OURS' "$VP" 2>/dev/null)" 0
hw8_has "the portal's payload dir is gone" "$(cat "$VP" 2>/dev/null)" '^OK payload dir gone$'
hw8_has "the portal: no payload process runs" "$(cat "$VP" 2>/dev/null)" '^OK payload processes: none$'
hw8_has "the portal's /etc/config as at arming" "$(cat "$VP" 2>/dev/null)" '^OK /etc/config unchanged'
w=$(grep -c '^WARN' "$VP" 2>/dev/null); hw8_num portal_revert_warnings "${w:--}"
while IFS= read -r l; do hw8_note "the portal's record: $l"; done < <(grep '^WARN' "$VP" 2>/dev/null | cut -c1-200)
hw8_note "the portal's record stays on the node for close: the teardown fetches it again, then purges it"

# shellcheck disable=SC2034   # hw8_digest prints it
HW8_CONCLUSION="the portal put itself back $dtv s after its keeper stopped (lease $LEASE s; by the node's clock the revert began $RSA s after the stop): $(grep -h '^VERDICT' "$VP" 2>/dev/null | head -n 1 | cut -c1-110) — B5 on the radio payer: $([ "$B5" = 1 ] && echo 'revert by hand, purged, read back' || echo "not run (its lease reads $ph)")"
hw8_done
