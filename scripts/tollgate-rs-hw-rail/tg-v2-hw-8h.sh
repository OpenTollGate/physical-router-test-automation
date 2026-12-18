#!/usr/bin/env bash
# The runner of the 8-hour rail (plan v2 §3 and §5). Runs ON ai-legion, from the work directory, by hand:
# one command per step, each with a fixed meaning, so that a fresh context can run the session from the
# runbook. Every experiment is a script of its own (tg-v2-hw-8h-<id>.sh; see tg-v2-hw-8h-lib.sh) that
# `run` starts detached under a fixed budget and `wait` reads back.
#
#   tg-v2-hw-8h.sh init [NAME]        a session directory (evidence/8h/NAME, the current session)
#   tg-v2-hw-8h.sh lock | unlock      the bench lease (a systemd unit that holds it) and the labgrid place
#   tg-v2-hw-8h.sh preflight          read-only: both nodes against their baselines, the rail files
#   tg-v2-hw-8h.sh stage [V]          portal lease (LEASE 1200 s, MAX 34200 s), gateway V0 or variant V,
#                                     session keeper, heartbeat watchdog, stations, peers file
#   tg-v2-hw-8h.sh radio lease|push|start [DEMAND]|stop|status|logs [N]|wallet|mem|sample …|pull [S]|uplink [MB]|fetchlogs
#                                     the radio payer on the mesh-only node (thin wrappers over tg-v2-hw-nclctl.sh)
#   tg-v2-hw-8h.sh swap V             the gateway's tollgated replaced by variant V's (sha256 read back), restarted
#   tg-v2-hw-8h.sh cfg FILE           the gateway's tollgate.yaml replaced, restarted (rolled back when it does not answer)
#   tg-v2-hw-8h.sh run ID [K=V…]      experiment ID detached, under its budget (# BUDGET in the script)
#   tg-v2-hw-8h.sh wait [ID]          blocks until it ends (≤ budget + 12 min), prints the digest, exits with its code
#   tg-v2-hw-8h.sh go ID [K=V…]       run, then wait
#   tg-v2-hw-8h.sh gap [MIN]          the window after an experiment in which the next may start (default 20 min)
#   tg-v2-hw-8h.sh status | abort | digest [ID] | evidence | close [now]
#
# The safety chain is the plan's §3, unchanged: the nodes' leases (20 min without a contact and a node
# puts itself back; 9.5 h cap), the keepers (a contact every 300 s while this runner's heartbeat is at
# most 20 min old), the watchdog (a 60 s timer: a stale heartbeat stops the keepers), the experiment
# deadman (budget + 15 min: the local cleanup when an experiment did not end). The heartbeat is beaten
# while a runner command runs and during the gap window after an experiment. A controller that dies
# takes the session with it: worst case 40 min later the portal has put itself back.
# Exit codes of `wait` (the experiment's): 0 PASS, 1 FAIL, 2 ABORTED, 3 SETUP (a precondition failed), 4 UNSURE.
# Env: TG_HW_HOME, HW8_UNITPFX (tg-v2-8h; the selftest uses another), HW8_NOLOCK=1 (a rehearsal without
#      the bench lease and the place), HW8_T1/HW8_STAGE/HW8_LEASE/HW8_LABGRID (the scripts; stand-ins in
#      the selftest), HW8_STALE (1200 s), HW8_GAP_MIN (20), HW8_EVID (where `evidence` copies a session),
#      HW8_READY_TRIES (30 tries of 2 s: what stage, swap and cfg give the gateway's control socket),
#      HW8_RENDER_B1=1 (stage renders B1's files again even when they exist), HW8_HOST_DEADMAN_SECS
#      (34200: the stations' host deadman; the rehearsal shortens it).

set -uo pipefail
R=${TG_HW_HOME:-/tmp/opencode}
HW8_UNITPFX=${HW8_UNITPFX:-tg-v2-8h}
# The library is sourced from the work directory (next to this file).
# shellcheck source=/dev/null
. "${HW8_LIBSH:-$R/tg-v2-hw-8h-lib.sh}"
# The stations' host deadman (buyers.sh re-arms it on every up, down and restart) has to outlive the
# longest soak; buyers.sh's own default (3600 s) is for a hand-run lane. Exported: the experiments
# run detached without this environment and get it again in `run`.
export DEADMAN_SECS=${DEADMAN_SECS:-${HW8_HOST_DEADMAN_SECS:-34200}}
SELF=$(readlink -f "$0")
T1=${HW8_T1:-$R/tg-v2-hw-t1.sh}
STAGE=${HW8_STAGE:-$R/tg-v2-hw-stage.sh}
BL=${HW8_LEASE:-$R/tg-v2-hw-bench-lease}
LG=${HW8_LABGRID:-labgrid-client}
PLACE=${PLACE:-ap-lan2}
PFX=$HW8_UNITPFX
E8=$HW/evidence/8h
KEEPERS=(8hportal 8hradio)

die() { echo "8h: $*" >&2; exit 1; }
say() { echo "$(date +%T) $*"; }
t1s() { sed -E 's/^([0-9]{2}:){2}[0-9]{2} //' "$1"; }   # t1 prefixes each line of its own with the time (its say()): match them without it
units() { systemctl list-units --all --no-legend --plain "$1" 2>/dev/null | awk '{print $1}'; }

session() {  # HW8_RUN: the current session (evidence/8h/CURRENT); the runner's own notes go under runner/
  HW8_RUN=${HW8_RUN:-$(cat "$E8/CURRENT" 2>/dev/null || true)}
  { [ -n "$HW8_RUN" ] && [ -d "$HW8_RUN" ]; } || die "no session: run '$0 init' first"
  hw8_context
}

long() {  # long LABEL CMD…: a step of minutes (stage, teardown) under a beater, so that the watchdog
  local b rc   # that stops the keepers sees a live controller
  shift        # the label is for the reader of the code: the command starts after it
  ( while :; do hw8_beat; sleep 20; done ) & b=$!
  "$@"; rc=$?
  kill "$b" 2>/dev/null; wait "$b" 2>/dev/null
  return "$rc"
}

expdir() {  # ID: the directory of its latest run
  local d best=''
  for d in "$HW8_RUN"/[0-9][0-9]-"$1"; do [ -d "$d" ] && best=$d; done; echo "$best"
}
lastexp() {  # the directory of the latest run
  local d best=''
  for d in "$HW8_RUN"/[0-9][0-9]-*; do [ -d "$d" ] && best=$d; done; echo "$best"
}
expid() { basename "$1" | cut -d- -f2-; }

unit_stop() {  # PATTERN…: every unit that matches (timers and services)
  local pat u
  for pat in "$@"; do for u in $(units "$pat"); do systemctl stop "$u" 2>/dev/null; done; done
}

dmjoin() {  # a deadman still at work (it stopped its own experiment) is left to finish: its cleanup of the stations must not land in the next run
  local d id i
  for d in "$HW8_RUN"/[0-9][0-9]-*; do
    [ -d "$d" ] || continue; id=$(expid "$d")
    for ((i = 0; i < 150; i++)); do systemctl is-active --quiet "$PFX-dm-$id.service" 2>/dev/null || break; sleep 2; done
    if systemctl is-active --quiet "$PFX-dm-$id.service" 2>/dev/null; then
      echo "WARN deadman of $(basename "$d") still at work after 300 s: stopped by hand" >&2
      systemctl stop "$PFX-dm-$id.service" 2>/dev/null
    fi
  done
}

gwready() {  # the gateway answers its control socket with a snapshot (HW8_READY_TRIES tries of 2 s: 30)
  local _ tries=${HW8_READY_TRIES:-30}
  case "$tries" in ''|*[!0-9]*) tries=30 ;; esac
  for _ in $(seq 1 "$tries"); do
    gsnap </dev/null 2>/dev/null | grep -q '"peers"' && return 0
    sleep 2
  done
  return 1
}

# ---------------------------------------------------------------- session, locks
cmd_init() {
  local name=${1:-session-$(date +%m%d-%H%M)}
  HW8_RUN=$E8/$name
  mkdir -p "$HW8_RUN/runner/raw"
  echo "$HW8_RUN" > "$E8/CURRENT"
  touch "$HW8_RUN/heartbeat"; : > "$HW8_RUN/runs.txt"
  { echo "session $name"
    echo "started $(date '+%F %T') by ${USER:-?} on $(hostname)"
    echo "rail $(cd "$R" && md5sum tg-v2-hw-8h-lib.sh tg-v2-hw-8h-lib.py tg-v2-hw-8h.sh 2>/dev/null | cut -c1-12 | tr '\n' ' ')"
    echo "plan $(md5sum "$R/tg-v2-8h-session-plan-v2.md" 2>/dev/null | cut -c1-12)"
  } > "$HW8_RUN/session.txt"
  echo "session: $HW8_RUN"
}

cmd_lock() {
  session
  local rc
  if [ "${HW8_NOLOCK:-0}" = 1 ]; then
    touch "$HW8_RUN/locked"; echo "lock: HW8_NOLOCK=1 (rehearsal): no bench lease, no place"; return 0
  fi
  "$BL" require >/dev/null 2>&1; rc=$?
  if [ $rc -ne 0 ]; then
    systemd-run --unit="$PFX-benchlock" --collect "$BL" hold --purpose "tg-v2 8-hour session" --task "$HW8_RUN" \
      --resource "the bench portal and its mesh nodes" >/dev/null 2>&1 || die "bench lease: the holder did not start"
    sleep 2
  fi
  "$BL" require >/dev/null 2>&1 || die "bench lease: not held ($("$BL" status 2>&1 | tr '\n' ';' | cut -c1-300))"
  echo "bench lease: held ($("$BL" status 2>&1 | grep -i 'holder' | head -n 1 | tr -s ' '))"
  if "$LG" who 2>/dev/null | grep -q " $PLACE "; then
    echo "place $PLACE: already held ($("$LG" who 2>/dev/null | grep " $PLACE " | head -n 1 | tr -s ' '))"
  else
    "$LG" -p "$PLACE" lock 2>&1 | tail -n 2
    "$LG" who 2>/dev/null | grep -q " $PLACE " || die "place $PLACE: not held after lock"
    echo "place $PLACE: held"
  fi
  touch "$HW8_RUN/locked"
}

cmd_unlock() {
  session
  systemctl stop "$PFX-benchlock.service" 2>/dev/null
  if [ "${HW8_NOLOCK:-0}" = 1 ]; then echo "unlock: rehearsal: nothing to release"
  else "$LG" -p "$PLACE" release 2>&1 | tail -n 1; echo "place $PLACE: released; bench lease: released"; fi
  rm -f "$HW8_RUN/locked"
}

locked() {  # what stage needs: the bench lease and the place, or an explicit rehearsal
  [ "${HW8_NOLOCK:-0}" = 1 ] && return 0
  [ -e "$HW8_RUN/locked" ] || die "not locked: run '$0 lock' first (or HW8_NOLOCK=1 for a rehearsal)"
}

# ---------------------------------------------------------------- preflight, stage
cmd_preflight() {
  session
  mkdir -p "$HW8_RUN/preflight"
  if ! "$LG" who 2>/dev/null | grep -q " $PLACE "; then echo "NOTE preflight: the place $PLACE is not held (t1 checks it; run lock first)"; fi
  hw8_beat
  if EVIDENCE="$HW8_RUN/preflight" CLIENT_MODE=ns bash "$T1" preflight > "$HW8_RUN/preflight/t1-preflight.log" 2>&1; then echo "portal: PASS (t1 preflight)"; else echo "portal: FAIL (t1 preflight)"; fi
  t1s "$HW8_RUN/preflight/t1-preflight.log" | grep -E '^(FAIL|==) ' | head -n 12
  # the radio payer, read-only (no lease yet): the probe script over plain ssh
  hw8_beat
  timeout 90 ssh "${HW8_OPT[@]}" "root@$RADIO" 'sh -s' < "$R/probes/hw-preflight-meshnode.sh" > "$HW8_RUN/preflight/radio-preflight.txt" 2>&1
  local rc=$?
  if [ $rc -eq 0 ] && grep -q 'config fingerprint' "$HW8_RUN/preflight/radio-preflight.txt"; then echo "radio: PASS (probe ran, fingerprint $(grep -A1 'config fingerprint' "$HW8_RUN/preflight/radio-preflight.txt" | tail -n 1 | cut -c1-12))"
  else echo "radio: FAIL (probe rc $rc): $(head -c 300 "$HW8_RUN/preflight/radio-preflight.txt" | tr '\n' '|')"; fi
  grep -E 'MemAvailable|tg-v2' "$HW8_RUN/preflight/radio-preflight.txt" | head -n 4
}

keepers_start() {  # the portal's session keeper (t1's own is stopped) — the radio payer's comes with `radio lease`
  local k
  for k in $(units 'tg-v2-lease-keeper-t1.service'); do systemctl stop "$k" 2>/dev/null; done
  bash "$HW8_W" "$GW" keeper start 8hportal "${HW8_KEEP:-300}" </dev/null
}

watchdog_start() {  # the 60 s timer that beats during a gap window and stops the keepers on a stale heartbeat
  systemctl stop "$PFX-heartbeat.timer" "$PFX-heartbeat.service" 2>/dev/null
  systemd-run --on-active=60s --on-unit-active=60s --unit="$PFX-heartbeat" --collect \
    /usr/bin/env TG_HW_HOME="$R" HW8_UNITPFX="$PFX" HW8_RUN="$HW8_RUN" ${HW8_STALE:+HW8_STALE="$HW8_STALE"} "$SELF" heartbeat \
    >/dev/null 2>&1 || die "watchdog: the timer did not start"
  echo "watchdog: $PFX-heartbeat.timer (every 60 s; stale after ${HW8_STALE:-1200} s)"
}

cmd_stage() {
  session
  local v=${1:-} arm=$HW/bin-arm tag=V0 id pub base out
  # the argument names the directory's suffix (bin-arm-v3); the tag drops the v
  [ -n "$v" ] && { arm=$HW/bin-arm-$v; tag=V${v#v}; }
  [ -d "$arm" ] || die "no such variant directory: $arm"
  [ "$(gwphase)" = none ] || die "the portal already carries a lease (phase $(gwphase)): run close first"
  locked
  hw8_beat
  if [ ! -s "$HW/buyer/tollgate.yaml" ] || [ "${HW8_RENDER_B1:-0}" = 1 ]; then
    bash "$STAGE" --buyer-only > "$HW8_RUN/stage-b1.log" 2>&1 || die "B1's files: see $HW8_RUN/stage-b1.log"
    echo "b1 files: $(tail -n 1 "$HW8_RUN/stage-b1.log" | cut -c1-120)"
  fi
  if ! long "stage" env CLIENT_MODE=ns LEASE="${HW8_LEASE_SECS:-1200}" MAX="${HW8_MAX_SECS:-34200}" KEEP=300 ARM="$arm" \
      DEADMAN_SECS="${HW8_HOST_DEADMAN_SECS:-34200}" \
      EVIDENCE="$HW8_RUN/stage" bash "$T1" stage > "$HW8_RUN/stage.log" 2>&1; then
    grep -E 'FAIL|failed|error|die' "$HW8_RUN/stage.log" | tail -n 6 >&2
    die "stage failed (see $HW8_RUN/stage.log): the portal may hold a lease: run '$0 close'"
  fi
  t1s "$HW8_RUN/stage.log" | grep -E '^(PASS|FAIL|==|portal:|node:|stations:)' | tail -n 14 | cut -c1-220
  keepers_start
  watchdog_start
  if [ -e "$HW8_RUN/watchdog-fired" ]; then   # re-staged after the watchdog ended the keepers: they are new
    echo "$(date '+%F %T') stage after a fired watchdog: keepers restarted, run allowed again" >> "$HW8_RUN/runs.txt"
    rm -f "$HW8_RUN/watchdog-fired"
  fi
  hw8_beat
  hw8_gwsample_push || echo "WARN gwsample: not on the portal (hw8_gwsample_start will not work)"
  hw8_beat
  long "stations" bash "$HW8_BY" fresh > "$HW8_RUN/stage-stations.log" 2>&1 || die "stations: $(tail -n 3 "$HW8_RUN/stage-stations.log" | tr '\n' ';')"
  long "stations" bash "$HW8_BY" up all >> "$HW8_RUN/stage-stations.log" 2>&1 || die "stations: $(tail -n 3 "$HW8_RUN/stage-stations.log" | tr '\n' ';')"
  echo "stations: $(tail -n 1 "$HW8_RUN/stage-stations.log" | cut -c1-160)"
  hw8_beat
  base=${CLIENT%.*}
  : > "$PEERS"
  for id in b1 b2 b3; do
    pub=$(bash "$HW8_BY" pubkey "$id" 2>/dev/null | cut -d' ' -f1)
    [ -n "$pub" ] || die "no key for $id"
    case $id in b1) out=$CLIENT;; b2) out=$base.251;; b3) out=$base.252;; esac
    echo "$id $pub $out wire" >> "$PEERS"
  done
  echo "r $(py pubkey "$(py keygen radio)") $RADIO radio" >> "$PEERS"
  echo "$tag $(sha256sum "$arm/tollgated" | cut -c1-12)" > "$HW8_RUN/variant"
  echo "peers: $(tr '\n' ';' < "$PEERS" | cut -c1-200)"
  echo "variant: $(cat "$HW8_RUN/variant")"
  echo "portal: phase $(gwphase); gateway: $(gwready && echo answers its control socket || echo DOES NOT ANSWER); session: $HW8_RUN"
}

# ---------------------------------------------------------------- the radio payer
cmd_radio() {
  session
  local ph dest n
  case "${1:-status}" in
    lease)
      bash "$HW8_W" "$RADIO" arm-drill "${HW8_LEASE_SECS:-1200}" "${HW8_MAX_SECS:-34200}" "$GW" </dev/null || die "radio: arm-drill failed"
      bash "$HW8_W" "$RADIO" keeper start 8hradio "${HW8_KEEP:-300}" </dev/null ;;
    push) hw8_radio_push ;;
    start) hw8_rstart "${2:-2500000}" ;;
    stop) rnc sample stop </dev/null >/dev/null 2>&1; rnc stop </dev/null ;;
    status) bash "$HW8_W" "$RADIO" status </dev/null 2>&1; rnc status </dev/null 2>&1 | head -n 6 ;;
    logs) rnc logs "${2:-200}" </dev/null ;;
    wallet) dest=${2:-$HW8_RUN/radio-wallet-$(date +%H%M%S)}; rnc wallet "$dest" </dev/null && py wallet "$dest/wallet.tgz" ;;
    mem) rnc mem </dev/null ;;
    sample) shift; rnc sample "$@" </dev/null ;;
    pull) rnc pull "${2:-10}" </dev/null ;;
    uplink) rnc uplink "${2:-2}" </dev/null ;;
    fetchlogs) rnc fetchlogs "$HW8_RUN/radio-logs-$(date +%H%M%S)" </dev/null ;;
    *) die "radio: lease|push|start [demand]|stop|status|logs [N]|wallet|mem|sample …|pull [S]|uplink [MB]|fetchlogs" ;;
  esac
}

# ---------------------------------------------------------------- the gateway's binary and config
cmd_swap() {
  session
  local v=$1 arm=$HW/bin-arm-$1 want got
  [ -d "$arm" ] || die "no such variant directory: $arm"
  [ "$(gwphase)" = ARMED ] || die "the portal is not ARMED (phase $(gwphase))"
  want=$(sha256sum "$arm/tollgated" | cut -d' ' -f1)
  # The binary itself over the contact's stdin. `cat >` leaves a 0644 file: without the chmod the swap
  # would put a binary on the portal that cannot run.
  got=$(gwr 'cat > /tmp/tg-v2/tollgated.new && chmod +x /tmp/tg-v2/tollgated.new && sha256sum /tmp/tg-v2/tollgated.new | cut -d" " -f1' 900 < "$arm/tollgated") || die "swap: the upload did not succeed"
  [ "$(head -n 1 <<<"$got")" = "$want" ] || die "swap: the portal read back another sha256 ($got)"
  hw8_beat
  gwr sh 240 <<'EOF' || die "swap: the gateway did not restart"
cd /tmp/tg-v2 && ./stop.sh && mv tollgated.new tollgated && ./start.sh
EOF
  gwready || { echo "WARN swap: the gateway does not answer its control socket yet"; gwload; }
  echo "V${v#v} $(sha256sum "$arm/tollgated" | cut -c1-12)" > "$HW8_RUN/variant"
  echo "variant: $(cat "$HW8_RUN/variant")"
}

cmd_cfg() {
  session
  local f=$1 want got
  [ -s "$f" ] || die "cfg: no such file: $f"
  [ "$(gwphase)" = ARMED ] || die "the portal is not ARMED (phase $(gwphase))"
  gwr 'test -f /tmp/tg-v2/tollgate.yaml.prev || cp /tmp/tg-v2/tollgate.yaml /tmp/tg-v2/tollgate.yaml.prev' </dev/null || die "cfg: the portal did not answer"
  want=$(md5sum "$f" | cut -d' ' -f1)
  got=$(gwr 'cat > /tmp/tg-v2/tollgate.yaml.new && md5sum /tmp/tg-v2/tollgate.yaml.new | cut -d" " -f1' 60 < "$f") || die "cfg: the upload did not succeed"
  [ "$(head -n 1 <<<"$got")" = "$want" ] || die "cfg: the portal read back another md5 ($got)"
  hw8_beat
  if gwr sh 240 <<'EOF'
cd /tmp/tg-v2 && ./stop.sh && mv tollgate.yaml.new tollgate.yaml && ./start.sh
EOF
  then
    if gwready; then cp "$f" "$HW8_RUN/cfg-$(date +%H%M%S)-$(basename "$f")"; echo "cfg: $(basename "$f") (md5 $want) is the gateway's config; gateway restarted"; return 0; fi
    echo "WARN cfg: the gateway does not answer with the new config: rolling back" >&2
  fi
  # A start that left the gateway silent may have left its mint and merchant running: they stop first, or
  # the restart would run a second pair beside them.
  gwr 'cd /tmp/tg-v2 && ./stop.sh; rm -f tollgate.yaml.new && mv tollgate.yaml.prev tollgate.yaml && ./start.sh' </dev/null 240
  gwready && echo "cfg: rolled back to the previous config" || echo "WARN cfg: the gateway does not answer after the rollback either"
  return 1
}

# ---------------------------------------------------------------- experiments
cmd_run() {
  session
  local id=$1; shift
  local script=$R/tg-v2-hw-8h-$id.sh name n=0 exp budget kv d
  [ -s "$script" ] || die "no experiment script: $script"
  [ -e "$HW8_RUN/stop" ] && die "the session is stopped ($HW8_RUN/stop): remove the file to go on"
  [ -e "$HW8_RUN/watchdog-fired" ] && die "the watchdog stopped the keepers ($HW8_RUN/watchdog-fired): the leases are ending; stage again"
  for kv in "$@"; do [[ "$kv" =~ ^[A-Za-z_][A-Za-z0-9_]*= ]] || die "run: arguments are K=V (got: $kv)"; done
  for d in "$HW8_RUN"/[0-9][0-9]-*; do [ -d "$d" ] && n=$((n + 1)); done; n=$((n + 1))
  name=$(printf '%02d-%s' "$n" "$id"); exp=$HW8_RUN/$name
  budget=$(sed -n 's/^# BUDGET: *\([0-9][0-9]*\).*/\1/p' "$script" | head -n 1); budget=${budget:-20}
  systemctl stop "$PFX-exp-$id.service" "$PFX-dm-$id.timer" "$PFX-dm-$id.service" 2>/dev/null
  systemctl reset-failed "$PFX-exp-$id.service" "$PFX-dm-$id.service" 2>/dev/null
  mkdir -p "$exp"
  sed -n 's/^# EXPECT: *//p' "$script" > "$exp/expected.txt"
  echo "$budget" > "$exp/budget"
  # a clean station: every stack down, the namespaces made new (the wallets persist)
  dmjoin   # first: the deadman of an earlier run may still be taking its stations down
  hw8_beat
  bash "$HW8_BY" down all > "$exp/pre-clean.log" 2>&1 || { tail -n 3 "$exp/pre-clean.log" >&2; die "run: the stations did not clean up"; }
  bash "$HW8_BY" up all >> "$exp/pre-clean.log" 2>&1 || { tail -n 3 "$exp/pre-clean.log" >&2; die "run: the stations did not come up"; }
  if [ "$(gwphase "$RADIO")" = ARMED ]; then rnc stop </dev/null >> "$exp/pre-clean.log" 2>&1; fi
  # a gateway that answers: an experiment that crashed it (E4) may have left it down. It is started
  # again the way the stage does it, once; one that still does not answer ends the run here.
  if ! HW8_READY_TRIES=3 gwready; then
    echo "$(date -u +%FT%TZ) the gateway does not answer its control socket before $name: stop.sh and start.sh, as the stage runs them" >> "$exp/pre-clean.log"
    gwr 'cd /tmp/tg-v2 && ./stop.sh && ./start.sh' 240 </dev/null >> "$exp/pre-clean.log" 2>&1
    { gwready && echo "$(date -u +%FT%TZ) the gateway answers again"; } >> "$exp/pre-clean.log" 2>&1 || die "run: the gateway does not answer its control socket (see $exp/pre-clean.log)"
  fi
  rm -f "$HW8_RUN/gap-until"
  hw8_beat
  systemd-run --unit="$PFX-exp-$id" --collect -p StandardOutput=append:"$exp/log.txt" -p StandardError=append:"$exp/log.txt" \
    -p WorkingDirectory="$R" /usr/bin/env TG_HW_HOME="$R" HW8_UNITPFX="$PFX" HW8_RUN="$HW8_RUN" HW8_ID="$name" HW8_DMUNIT="$PFX-dm-$id" HW8_BUDGET="$budget" DEADMAN_SECS="$DEADMAN_SECS" "$@" \
    /usr/bin/timeout -k 90 $(( (budget + 10) * 60 )) /bin/bash "$script" >/dev/null 2>&1 || die "run: systemd-run failed for $PFX-exp-$id"
  # TG_HW_HOME and the unit prefix travel along: the experiment and the deadman find the library and their units.
  systemd-run --on-active="$(( (budget + 15) * 60 ))s" --unit="$PFX-dm-$id" --collect \
    /usr/bin/env TG_HW_HOME="$R" HW8_UNITPFX="$PFX" HW8_RUN="$HW8_RUN" "$SELF" expdeadman "$name" "$exp" >/dev/null 2>&1 || die "run: the deadman timer did not start"
  echo "$name start $(date +%s) budget=$budget args=$*" >> "$HW8_RUN/runs.txt"
  echo "started $name (unit $PFX-exp-$id, budget $budget min, deadman $PFX-dm-$id at +$(( (budget + 15) * 60 )) s): $exp"
}

cmd_wait() {
  session
  local id=${1:-} name exp budget lim t0=$SECONDS rc code line
  if [ -z "$id" ]; then name=$(lastexp); [ -n "$name" ] || die "wait: no experiment yet"; id=$(expid "$name"); fi
  exp=$(expdir "$id"); [ -n "$exp" ] || die "wait: no run of $id"
  name=$(basename "$exp")
  budget=$(cat "$exp/budget" 2>/dev/null || echo 20)
  lim=$(( (budget + 12) * 60 ))
  while [ $(( SECONDS - t0 )) -lt $lim ]; do
    hw8_beat
    [ -s "$exp/exit.txt" ] && break
    systemctl is-active --quiet "$PFX-exp-$id.service" || { sleep 3; break; }   # its exit is written last
    sleep 3
  done
  hw8_beat
  systemctl stop "$PFX-dm-$id.timer" 2>/dev/null   # the timer only: a deadman that fired is stopping its experiment, and is left to finish
  dmjoin
  if [ -s "$exp/exit.txt" ]; then
    line=$(cat "$exp/exit.txt")
    # what the radio payer's sampler wrote, when the experiment did not bring it home itself
    if grep -q '^radio: demand' "$exp/log.txt" 2>/dev/null && [ "$(gwphase "$RADIO")" = ARMED ] && ! ls -d "$exp"/raw/nodesample-* >/dev/null 2>&1; then
      rnc sample fetch "$exp/raw/nodesample-after" </dev/null > "$exp/raw/nodesample-after.out" 2>&1
    fi
    echo "$name end $(date +%s) $line verdict=$(cat "$exp/verdict.txt" 2>/dev/null)" >> "$HW8_RUN/runs.txt"
    cat "$exp/DIGEST.txt" 2>/dev/null || tail -n 30 "$exp/log.txt"
    cmd_gap
    code=$(sed -n 's/.*exit=\([0-9]*\).*/\1/p' <<<"$line"); code=${code:-4}
    case $code in 0) rc=PASS;; 1) rc=FAIL;; 2) rc=ABORTED;; 3) rc=SETUP;; *) rc=UNSURE;; esac
    echo "== $name: $rc (exit $code)"
    exit "$code"
  fi
  echo "== $name: NO VERDICT after $(( SECONDS - t0 )) s (the experiment is still running under its budget, or died without one)"
  tail -n 15 "$exp/log.txt" 2>/dev/null
  exit 0
}

cmd_gap() {  # [MIN]: after an experiment, the window in which the next may start without the watchdog ending the session
  local m=${1:-${HW8_GAP_MIN:-20}}
  echo $(( $(date +%s) + m * 60 )) > "$HW8_RUN/gap-until"
  hw8_beat
  echo "gap: the next run may start within $m min (the keepers live that long without a command)"
}

cmd_status() {
  session
  local hb now age exp u k gap
  echo "-- session: $HW8_RUN ($(wc -l < "$HW8_RUN/runs.txt" 2>/dev/null) run(s))"
  now=$(date +%s); hb=$(stat -c %Y "$HW8_RUN/heartbeat" 2>/dev/null || echo "$now"); age=$(( now - hb ))
  gap=none; [ -f "$HW8_RUN/gap-until" ] && gap="$(( ( $(cat "$HW8_RUN/gap-until") - now ) / 60 )) min left"
  echo "-- heartbeat: ${age} s old (stale after ${HW8_STALE:-1200} s); gap window: $gap"
  [ -e "$HW8_RUN/watchdog-fired" ] && echo "-- WATCHDOG FIRED: $(cat "$HW8_RUN/watchdog-fired")"
  [ -e "$HW8_RUN/stop" ] && echo "-- STOPPED: $HW8_RUN/stop is there"
  for k in "${KEEPERS[@]}"; do echo "-- keeper $k: $(systemctl is-active "tg-v2-lease-keeper-$k.service" 2>/dev/null)"; done
  echo "-- portal lease: $(gwphase)  radio lease: $(gwphase "$RADIO")  variant: $(cat "$HW8_RUN/variant" 2>/dev/null)"
  echo "-- stations:"; bash "$HW8_BY" status all 2>&1 | sed 's/^/   /'
  echo "-- units:"; systemctl list-units --all --no-legend --plain "$PFX-*" 2>/dev/null | awk '{print "   " $1, $3, $4}'
  echo "-- runs:"; tail -n 8 "$HW8_RUN/runs.txt" | sed 's/^/   /'
}

cmd_abort() {  # every experiment of the session ends now (ABORTED); the leases and keepers stay
  session
  touch "$HW8_RUN/stop"
  unit_stop "$PFX-exp-*.service" "$PFX-dm-*.timer" "$PFX-dm-*.service"
  hw8_beat
  bash "$HW8_BY" down all
  if [ "$(gwphase "$RADIO")" = ARMED ]; then rnc sample stop </dev/null >/dev/null 2>&1; rnc stop </dev/null; fi
  echo "aborted: the experiments are stopped, the leases and the keepers stay. Remove $HW8_RUN/stop to run again; '$0 close' ends the session."
}

cmd_digest() {
  session
  local id=${1:-} name
  if [ -z "$id" ]; then name=$(lastexp); else name=$(expdir "$id"); fi
  { [ -n "$name" ] && [ -s "$name/DIGEST.txt" ]; } || die "digest: nothing yet"
  cat "$name/DIGEST.txt"
}

# ---------------------------------------------------------------- the timers
cmd_heartbeat() {  # the watchdog (a 60 s timer): beats during a gap window; stops the keepers on a stale heartbeat
  local now hb age u
  now=$(date +%s)
  if [ -f "$HW8_RUN/gap-until" ] && [ "$now" -lt "$(cat "$HW8_RUN/gap-until")" ]; then touch "$HW8_RUN/heartbeat"; fi
  hb=$(stat -c %Y "$HW8_RUN/heartbeat" 2>/dev/null || echo "$now"); age=$(( now - hb ))
  if [ "$age" -gt "${HW8_STALE:-1200}" ]; then
    for u in "${KEEPERS[@]}"; do systemctl stop "tg-v2-lease-keeper-$u.service" 2>/dev/null; done
    if [ ! -e "$HW8_RUN/watchdog-fired" ]; then
      echo "$(date '+%F %T') heartbeat ${age} s old: keepers stopped; the leases end by themselves within LEASE (20 min)" > "$HW8_RUN/watchdog-fired"
    fi
  fi
}

cmd_expdeadman() {  # NAME EXP: the experiment's budget is 5 min past: it did not end by itself
  local name=$1 exp=$2 id
  id=$(expid "$name")
  if [ -s "$exp/exit.txt" ]; then exit 0; fi
  { echo "$(date '+%F %T') deadman: $name has no verdict at budget + 15 min: experiment stopped, stations cleaned, leases kept"; } > "$exp/DEADMAN.txt"
  systemctl stop "$PFX-exp-$id.service" 2>/dev/null
  bash "$HW8_BY" down all >/dev/null 2>&1
  if [ "$(gwphase "$RADIO")" = ARMED ]; then rnc stop </dev/null >/dev/null 2>&1; fi
}

# ---------------------------------------------------------------- the end
cmd_evidence() {
  session
  local dest=${HW8_EVID:-/root/tg-v2-hw-evidence-$(date +%F)/8h}
  mkdir -p "$dest"
  if command -v rsync >/dev/null 2>&1; then rsync -a "$HW8_RUN/" "$dest/"; else cp -a "$HW8_RUN/." "$dest/"; fi
  (cd "$dest" && find . -type f ! -name 'MD5SUMS*' -print0 | sort -z | xargs -0 md5sum > MD5SUMS.tmp && mv MD5SUMS.tmp MD5SUMS)
  echo "evidence: $dest ($(du -sh "$dest" | cut -f1), $(wc -l < "$dest/MD5SUMS") files)"
}

cmd_close() {
  session
  local ph
  systemctl stop "$PFX-heartbeat.timer" "$PFX-heartbeat.service" 2>/dev/null
  unit_stop "$PFX-exp-*.service" "$PFX-dm-*.timer" "$PFX-dm-*.service"
  hw8_beat
  bash "$HW8_BY" down all
  # the radio payer first: the way to it is the portal
  ph=$(gwphase "$RADIO")
  if [ "$ph" != none ]; then
    mkdir -p "$HW8_RUN/close"
    bash "$HW8_W" "$RADIO" keeper stop 8hradio </dev/null
    bash "$HW8_W" "$RADIO" revert </dev/null > "$HW8_RUN/close/radio-revert.txt" 2>&1
    for _ in $(seq 1 24); do ph=$(gwphase "$RADIO"); case "$ph" in REVERTED|REVERT_FAIL*|CANCELLED) break ;; esac; sleep 5; done
    bash "$HW8_W" "$RADIO" fetch "$HW8_RUN/close/radio-lease" </dev/null 2>&1 | sed 's/^/   /'
    echo "radio: $(grep -h '^VERDICT\|^OURS\|^DIFF\|^WARN' "$HW8_RUN/close/radio-lease/verify.txt" 2>/dev/null | cut -c1-200 | tr '\n' ';')"
    bash "$HW8_W" "$RADIO" purge </dev/null 2>&1 | sed 's/^/   /'
  else
    echo "radio: no lease (phase $ph): nothing to revert"
  fi
  # the portal: t1's teardown takes the evidence, then ends the lease (revert, record fetched, purged)
  # and removes the packages. `now` is after the closing drill, when the portal has already put itself
  # back: the same teardown, with nothing left to revert.
  bash "$HW8_W" "$GW" keeper stop 8hportal </dev/null
  if long "close" env EVIDENCE="$HW8_RUN/stage" CLIENT_MODE=ns bash "$T1" teardown > "$HW8_RUN/close.log" 2>&1; then echo "portal: teardown done"
  else echo "WARN portal: teardown ended with an error (see $HW8_RUN/close.log)"; fi
  t1s "$HW8_RUN/close.log" | grep -E '^(==|   portal:|   PASS|   FAIL|FAIL|WARN)' | tail -n 14
  echo "portal: phase $(gwphase)"
  [ -e "$HW8_RUN/locked" ] && cmd_unlock
  cmd_evidence
  echo "closed: $HW8_RUN"
}

usage() { sed -n '2,/^(set -u/p' "$SELF" | grep '^#' | sed 's/^# \{0,1\}//'; exit "${1:-1}"; }

case "${1:-}" in
  init) shift; cmd_init "$@" ;;
  lock) cmd_lock ;;
  unlock) cmd_unlock ;;
  preflight) cmd_preflight ;;
  stage) shift; cmd_stage "$@" ;;
  radio) shift; cmd_radio "$@" ;;
  swap) shift; cmd_swap "$@" ;;
  cfg) shift; cmd_cfg "$@" ;;
  run) shift; cmd_run "$@" ;;
  wait) shift; cmd_wait "$@" ;;
  go) id=$2; shift; cmd_run "$@" && cmd_wait "$id" ;;
  gap) shift; cmd_gap "$@" ;;
  status) cmd_status ;;
  abort) cmd_abort ;;
  digest) shift; cmd_digest "$@" ;;
  heartbeat) cmd_heartbeat ;;
  expdeadman) shift; cmd_expdeadman "$@" ;;
  evidence) cmd_evidence ;;
  close) shift; cmd_close "$@" ;;
  -h|--help|help) usage 0 ;;
  *) echo "8h: unknown command: ${1:-}" >&2; usage 1 ;;
esac
