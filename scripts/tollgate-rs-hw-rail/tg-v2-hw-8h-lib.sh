#!/usr/bin/env bash
# The shell half of the 8-hour rail (plan v2 §5). SOURCED, never run: by every experiment script
# (tg-v2-hw-8h-<id>.sh) and by the runner tg-v2-hw-8h.sh. It is the only code an experiment needs to
# touch a node: every contact with the portal is a lease contact (gwr: refused unless the node is
# ARMED), every contact with the radio payer goes through its lease (rnc, rwr), the wire payers go
# through tg-v2-hw-buyers.sh. An experiment is then a sequence of:
#   hw8_exp_init → checks, numbers, marks, pulls → hw8_done
# and hw8_done writes the verdict, the money line and the DIGEST, and stops what the experiment
# started. Whatever happens to the script, the EXIT trap leaves a verdict. Exit codes: 0 PASS, 1 FAIL,
# 2 ABORTED (a signal, the runner's stop file, a lease that is gone), 3 SETUP (a precondition failed),
# 4 UNSURE (the rail failed a check of itself, or the script ended without hw8_done).
#
# Lifecycle   hw8_require [ID…]        the preconditions of an experiment, or SETUP FAILED
#             hw8_check|rc|range|has|bool NAME …     one check each → verdict.txt (FAIL → FAIL)
#             hw8_sanity NAME GOT WANT               a check of the rail itself (FAIL → UNSURE)
#             hw8_num NAME VALUE [UNIT], hw8_note TEXT, hw8_anomaly TEXT (a note: never fails the run)
#             hw8_begin PREFIX [ID…] … hw8_end PREFIX [ID…]   marks; the money line is begin → end
#             hw8_sleep N, hw8_alive                 time that stops on the runner's word (a stop file, a signal)
#             hw8_done [END_PREFIX]                  the verdict; the exit code is the experiment's
# Gateway     gwr 'command' [TIMEOUT]  (`gwr sh 120 <<'EOF'` for a script; its output; exit 3: the lease is gone)
#             gcap VAR 'command' [TIMEOUT], gwphase, gsnap, gpeer ID FIELD, gwait ID FIELD VALUE [TIMEOUT] [GAP], gwload
#             hw8_readback [NODE] 'command' [TIMEOUT]   a plain ssh, no contact — only for a node without a lease
#             hw8_paypids < status                       how many payload processes a lease's status names
#             hw8_gwsample_push, hw8_gwsample_start NAME [HZ] [K_EVERY], hw8_gwsample_stop NAME
#             hw8_mark PREFIX [ID…], hw8_heavy, hw8_meshping LABEL, hw8_meshpeers NAME, hw8_meshloop SECS [EVERY]
# Wire payers hw8_buy ID DEMAND, hw8_holdings ID, hw8_rx|tx ID, hw8_pull NAME ID SECS,
#             hw8_pulls NAME ID TOTAL [EACH], hw8_pullbg NAME ID TOTAL [EACH] + hw8_pullend NAME,
#             hw8_rxlog_start NAME ID… / hw8_rxlog_stop NAME, hw8_by <command> ID [args…] (tg-v2-hw-buyers.sh)
# Radio payer hw8_radio_lease, hw8_radio_push, hw8_rstart [DEMAND], hw8_rstop, hw8_rmem, rnc <command> [args…], rwr 'command',
#             hw8_nodesample_start NAME [HZ] / hw8_nodesample_stop NAME (the node's sampler over a paced channel)
# Env: TG_HW_HOME (work directory), GW, RADIO, HW8_LIB/W/BY/NC/ST (the scripts; stand-ins in the selftest),
#      HW8_RUN and HW8_ID (the runner sets them), HW8_BUDGET (minutes), HW8_PEERS (the session's peers file),
#      HW8_PAYERS (the ids a mark takes when none are named), HW8_LEAVE_UP=1 (hw8_done leaves the stacks up:
#      an experiment that chains runs shares one session), HW8_MARK_WALLET=1 (radio marks copy the node's
#      wallet), HW8_MESHIF (the portal's mesh interface), HW8_RADIO_BIN (bin-mipsel or a variant's),
#      B_WINDOW_MS B_LEAD_MS B_RESERVE B_BUDGET (the radio payer's `buying:` block, read by its push),
#      HW8_KH (the mesh nodes' known_hosts file), PLACE (the labgrid place), HW8_KEEP (keeper interval s),
#      HW8_LEASE_POLL (30 s: how often hw8_sleep looks at the lease; the selftest shortens it),
#      HW8_LEASE_END=1 (hw8_sleep waits for the lease's end — reverted, failed or gone — instead of
#      stopping on it: the closing drill, E16; it sets HW8_LEASE_ENDED).
# The pure half — keys, parsers, the money line — is tg-v2-hw-8h-lib.py (`py COMMAND`).

R=${TG_HW_HOME:-/tmp/opencode}
HW=$R/tg-v2-hw
HW8_LIB=${HW8_LIB:-$R/tg-v2-hw-8h-lib.py}
HW8_W=${HW8_W:-$R/tg-v2-hw-node.sh}
HW8_BY=${HW8_BY:-$R/tg-v2-hw-buyers.sh}
HW8_NC=${HW8_NC:-$R/tg-v2-hw-nclctl.sh}
HW8_ST=${HW8_ST:-$R/tg-v2-hw-stations.sh}
GW=${GW:-@@GW@@}
RADIO=${RADIO:-@@RADIO@@}
ORIGIN=${ORIGIN:-http://192.0.2.10:8080/blob}
PEERS=${HW8_PEERS:-$HW/peers}
MESHIF=${HW8_MESHIF:-m-11s-r1p1}
CLIENT=${CLIENT:-@@CLIENT@@}
KH=${HW8_KH:-$HW/known_hosts_mesh}
# HW8_OPT: the ssh options of a read-only probe (used by the runner)
# shellcheck disable=SC2034
HW8_OPT=(-o ConnectTimeout=8 -o BatchMode=yes -o StrictHostKeyChecking=accept-new -o "UserKnownHostsFile=$KH" -o LogLevel=ERROR)
HW8_SSH_ALIVE='-o ServerAliveInterval=15 -o ServerAliveCountMax=4'
[ -n "${HW8_PAYERS[*]+x}" ] || HW8_PAYERS=(b1 b2 b3 r)
declare -gA HW8_STARTED=() HW8_JOBS=()

py() { python3 "$HW8_LIB" "$@"; }
hw8_by() { bash "$HW8_BY" "$@" </dev/null; }

# ---------------------------------------------------------------- nodes
hw8_beat() {  # alive, for the runner's watchdog (the keepers live while the heartbeat is young)
  if [ -n "${HW8_RUN:-}" ]; then touch "$HW8_RUN/heartbeat"; fi
}

hw8_context() {  # the runner's own use of this library: its notes go under RUN/runner (no experiment)
  HW8_EXP=$HW8_RUN/runner; HW8_RAW=$HW8_EXP/raw; HW8_MARKS=$HW8_EXP/marks
  HW8_T0=$SECONDS; HW8_NANOM=0; HW8_STARTED=(); HW8_JOBS=()
  mkdir -p "$HW8_RAW"
}

gwr() {  # gwr 'command' [TIMEOUT]: a lease contact on the portal, its output. Exit 3: the lease is gone.
  hw8_beat
  local out rc
  out=$(TGN_TO="${2:-60}" bash "$HW8_W" "$GW" run "$1" 2>&1); rc=$?
  if [ $rc -ne 0 ] && grep -q 'refusing to run anything' <<<"$out"; then
    printf '%s\n' "$out" | tail -n 2 >&2
    return 3
  fi
  printf '%s\n' "$out"
  return "$rc"
}

gcap() {  # gcap VAR 'command' [TIMEOUT]: gwr's output into VAR (a global); gwr's exit status
  local _out _rc
  _out=$(gwr "$2" "${3:-60}"); _rc=$?
  printf -v "$1" '%s' "$_out"
  return "$_rc"
}

gwphase() {  # [NODE]: a lease phase by a contact-free read (no touch): ARMED, REVERTED, … or none
  local p
  p=$(bash "$HW8_W" "${1:-$GW}" status 2>/dev/null </dev/null | awk '/^phase:/{print $2; exit}')
  case "${p:-}" in ''|not) echo none;; *) echo "$p";; esac
}

hw8_readback() {  # [NODE] 'command' [TIMEOUT=60]: a plain ssh, no contact — the one read that is none, for a node
  hw8_beat        # whose lease is purged (refused while one is armed: an armed node is touched through its lease)
  local out rc
  out=$(TGN_TO="${3:-60}" bash "$HW8_W" "${1:-$GW}" readback "$2" 2>&1 </dev/null); rc=$?
  printf '%s\n' "$out"
  return "$rc"
}

hw8_paypids() {  # a lease's status text on stdin → how many payload processes it names (0 when none)
  # Two plain cuts: one pattern whose bracket holds the space (`[0-9 ][0-9]*` right after ` *`) is a match
  # glibc's matcher silently misses on a line of two pids or more (E16's first rehearsal read 0 for five).
  sed -n 's/^payload processes: *//p' | sed 's/ *payload dir:.*//' | wc -w
}

gsnap() { gwr 'socat -t 2 - UNIX-CONNECT:/tmp/tg-v2/run/control.sock 2>/dev/null' 30 </dev/null; }

gpeer() {  # gpeer ID FIELD: one field of one payer in the gateway's snapshot ('' when it is not there)
  local s rc
  s=$(gsnap); rc=$?
  [ $rc -eq 0 ] || return "$rc"
  printf '%s\n' "$s" | py field --peers "$PEERS" - "$1" "$2"
}

gwait() {  # gwait ID FIELD VALUE [TIMEOUT=60] [GAP=2]: 0 shown, 1 timed out, 3 the lease is gone, 4 stopped
  local end=$(( SECONDS + ${4:-60} )) v rc
  while :; do
    v=$(gpeer "$1" "$2"); rc=$?
    [ $rc -eq 3 ] && { hw8_anomaly "lease: the portal's lease is gone while waiting for $1 $2=$3"; return 3; }
    [ $rc -eq 0 ] && [ "$v" = "$3" ] && return 0
    hw8_alive || return 4
    [ $SECONDS -ge $end ] && return 1
    hw8_sleep "${5:-2}" || return 4
  done
}

gwload() {  # the portal's load and MemAvailable, one line
  local o
  o=$(gwr 'cut -d" " -f1-3 /proc/loadavg; grep MemAvailable /proc/meminfo' </dev/null) || return $?
  printf '%s\n' "$o" | paste -sd' ' | sed 's/MemAvailable: /memavail_kB=/; s/ kB//'
}

hw8_gwsample_push() {  # the gateway's sampler onto the portal (inside the payload: the lease removes it), md5 read back
  local want got
  [ -s "$HW/gwsample.sh" ] || { echo "gwsample: no $HW/gwsample.sh" >&2; return 2; }
  want=$(md5sum "$HW/gwsample.sh" | cut -d' ' -f1)
  got=$(gwr 'cat > /tmp/tg-v2/gwsample.sh && md5sum /tmp/tg-v2/gwsample.sh | cut -d" " -f1 && sh -n /tmp/tg-v2/gwsample.sh' 60 < "$HW/gwsample.sh") || return 1
  [ "$(head -n 1 <<<"$got")" = "$want" ] || { echo "gwsample: the portal read back [$(head -n 1 <<<"$got")], not $want" >&2; return 1; }
  echo "gwsample: on the portal (md5 $want)"
}

hw8_stopfile() {  # KEY → the file that ends a background job (one definition, for the stop functions and hw8_stopjobs)
  case "$1" in pull:*) echo "$HW8_RAW/pull-${1#*:}.stop";; *) echo "$HW8_RAW/${1#*:}.stop";; esac
}

hw8_channel() {  # hw8_channel KEY NODE COMMAND LOG HZ: a paced channel to a node — one line of stdin is one
  local key=$1 node=$2 cmd=$3 log=$4 iv to   # sample — until the stop file of KEY; the log gets the node's lines
  iv=$(python3 -c 'import sys; print(f"{1 / float(sys.argv[1]):.6f}")' "$5") || return 2
  to=$(( ${HW8_BUDGET:-20} * 60 + 600 ))
  rm -f "$(hw8_stopfile "$key")"
  # The pipeline runs inside ONE subshell, the job's leader: what `jobs -p` names is what HW8_JOBS holds.
  ( ( while [ ! -e "$(hw8_stopfile "$key")" ]; do date +%s.%N; sleep "$iv"; done ) \
      | TGN_TO="$to" TGN_SSH="$HW8_SSH_ALIVE" bash "$HW8_W" "$node" run "$cmd" > "$log" 2> "$log.err" ) &
  HW8_JOBS[$key]=$!
}

hw8_gwsample_start() {  # NAME [HZ=1] [K_EVERY=5]: the gateway every 1/HZ s into raw/gw-NAME.log (sets every K-th sample)
  hw8_channel "gw:$1" "$GW" "sh /tmp/tg-v2/gwsample.sh paced ${3:-5}" "$HW8_RAW/gw-$1.log" "${2:-1}" || return 1
  echo "gwsample[$1]: ${2:-1} Hz, sets every ${3:-5} → gw-$1.log"
}

hw8_nodesample_start() {  # NAME [HZ=2]: the radio payer's sampler over a paced channel → raw/node-NAME.log
  hw8_channel "node:$1" "$RADIO" "sh /tmp/tg-v2/sampler.sh paced" "$HW8_RAW/node-$1.log" "${2:-2}" || return 1
  echo "nodesample[$1]: ${2:-2} Hz over a paced channel → node-$1.log"
}

running() {  # PID: a job of this shell that has not ended — the process is asked, not bash's job table (from a command substitution bash holds a copy of it that never learns a job ended)
  kill -0 -- "$1" 2>/dev/null || return 1
  case "$(sed 's/.*) //' "/proc/$1/stat" 2>/dev/null)" in Z*) return 1;; esac   # ended, not reaped yet
  return 0
}

killtree() {  # [-SIGNAL] PID: a process and what it started, by parentage (never by name)
  local sig=TERM c
  case "$1" in -*) sig="${1#-}"; shift ;; esac
  for c in $(pgrep -P "$1" 2>/dev/null); do killtree "-$sig" "$c"; done
  kill "-$sig" "$1" 2>/dev/null
}

hw8_waitjob() {  # KEY [SECONDS=15]: a job ends by its stop file; one that does not is killed, tree and all
  local key=$1 lim=${2:-15} i=0
  local pid=${HW8_JOBS[$key]:-}
  [ -n "$pid" ] || return 0
  while running "$pid" && [ "$i" -lt "$lim" ]; do sleep 1; i=$((i + 1)); done
  if running "$pid"; then echo "job[$key]: did not end within ${lim} s: killed" >&2; killtree "$pid"; sleep 1; killtree -KILL "$pid" 2>/dev/null; fi
  wait "$pid" 2>/dev/null
  unset "HW8_JOBS[$key]"
}

hw8_channel_stop() {  # KEY LOG: the stop file, then the channel; how much the log holds
  local key=$1 log=$2
  touch "$(hw8_stopfile "$key")"
  hw8_waitjob "$key" 15
  echo "$key: $(grep -c '^T:\|^D:' "$log" 2>/dev/null) samples, last $(tail -n 1 "$log" 2>/dev/null | cut -c1-19 | cut -d'|' -f1), stderr $(wc -l < "$log.err" 2>/dev/null) line(s)"
}

hw8_gwsample_stop() { hw8_channel_stop "gw:$1" "$HW8_RAW/gw-$1.log"; }
hw8_nodesample_stop() { hw8_channel_stop "node:$1" "$HW8_RAW/node-$1.log"; }

# ---------------------------------------------------------------- wire payers
hw8_props() {  # ID → NS LINK DIR: where a wire station lives (b1's wire is tg-v2-hw-stations.sh's)
  case "$1" in
    b1) HW8_NS=tg-v2-buyer HW8_LINK=tg-b0 HW8_DIR=$HW/buyer ;;
    b2) HW8_NS=tg-v2-b2 HW8_LINK=tg-b20 HW8_DIR=$HW/buyer-b2 ;;
    b3) HW8_NS=tg-v2-b3 HW8_LINK=tg-b30 HW8_DIR=$HW/buyer-b3 ;;
    s) HW8_NS=tg-v2-s HW8_LINK=tg-s0 HW8_DIR= ;;
    x) HW8_NS=tg-v2-x HW8_LINK=tg-x0 HW8_DIR= ;;
    *) return 2 ;;
  esac
}

hw8_rx() {  # ID: the receive counter of a payer's interface, bytes (the radio payer's: a lease contact)
  if [ "$1" = r ]; then rnc cnt </dev/null 2>/dev/null | py nodecount | sed -n 's/^rx=//p'; return; fi
  hw8_props "$1" 2>/dev/null || { echo "rx: not a station: $1" >&2; return 2; }
  ip netns exec "$HW8_NS" cat "/sys/class/net/$HW8_LINK/statistics/rx_bytes" 2>/dev/null
}

hw8_tx() {  # ID: the send counter
  hw8_props "$1" 2>/dev/null || { echo "tx: not a station: $1" >&2; return 2; }
  ip netns exec "$HW8_NS" cat "/sys/class/net/$HW8_LINK/statistics/tx_bytes" 2>/dev/null
}

hw8_holdings() {  # ID: what a wire payer's merchantd holds, as the JSON a mark keeps ([] when there is no answer)
  hw8_props "$1" 2>/dev/null || return 2
  [ -n "$HW8_DIR" ] || return 2
  ip netns exec "$HW8_NS" socat -t 2 - UNIX-CONNECT:"$HW8_DIR/state/merchantd-control.sock" </dev/null 2>/dev/null | py holdingsjson
}

hw8_buy() {  # hw8_buy ID DEMAND: a wire payer's stack restarted at DEMAND B/s; waits for its class (demand x 1.25)
  local id=$1 d=$2 rc
  hw8_props "$id" 2>/dev/null || return 2
  hw8_beat
  hw8_by restart "$id" "$d" >/dev/null 2>&1 || { hw8_anomaly "$id: the stack did not start"; return 1; }
  HW8_STARTED[$id]=1
  gwait "$id" shaped_rate $(( d * 5 / 4 )) "${HW8_BWAIT:-120}" 3; rc=$?
  echo "buy[$id]: demand $d B/s, shaped_rate $(gpeer "$id" shaped_rate) (wait rc $rc)"
  return "$rc"
}

hw8_pull() {  # NAME ID SECS: one download through the gateway → raw/pull-NAME.txt; the tool's own line
  local out
  if [ "$2" = r ]; then out=$(rnc pull "$3" </dev/null 2>&1); else out=$(bash "$HW8_BY" pull "$2" "$3" </dev/null 2>&1); fi
  printf '%s\n' "$out" > "$HW8_RAW/pull-$1.txt"
  head -n 1 "$HW8_RAW/pull-$1.txt"
}

hw8_pulls() {  # NAME ID TOTAL [EACH=25]: back-to-back downloads for TOTAL s → raw/pull-NAME.log; stops on the stop file
  local name=$1 id=$2 total=$3 each=${4:-25} n=0 ok=0 left l
  local end=$(( SECONDS + total ))
  : > "$HW8_RAW/pull-$name.log"; rm -f "$HW8_RAW/pull-$name.stop"
  while [ $SECONDS -lt $end ] && [ ! -e "$HW8_RAW/pull-$name.stop" ]; do
    left=$(( end - SECONDS )); [ "$left" -le "$each" ] && each=$left
    l=$(hw8_pull "$name" "$id" "$each")
# end= (the controller's clock): the analyzer tells by it the download that straddled an away event
    echo "$l end=$(date +%s)" >> "$HW8_RAW/pull-$name.log"; n=$((n + 1))
    case "$l" in http=200*) ok=$((ok + 1));; *) hw8_sleep 2 || break;; esac   # a failed pull is followed by a pause
    hw8_alive || break
  done
  echo "pulls[$name]: $n downloads, $ok whole, $(awk '/^http=/{split($2, a, "="); b += a[2]} END{printf "%d", b}' "$HW8_RAW/pull-$name.log") bytes in ${total} s"
}

hw8_pullbg() {  # NAME ID TOTAL [EACH]: hw8_pulls in the background, while the experiment does something else
  hw8_pulls "$@" > "$HW8_RAW/pull-$1.out" 2>&1 &
  HW8_JOBS["pull:$1"]=$!
}

hw8_pullend() {  # NAME: the stop file, then the job; what it counted
  touch "$(hw8_stopfile "pull:$1")"
  hw8_waitjob "pull:$1" 40
  tail -n 1 "$HW8_RAW/pull-$1.out" 2>/dev/null
}

hw8_rxlog_start() {  # NAME ID…: the receive counter of each wire payer, 5 Hz → raw/rx-NAME.log (a column per ID)
  local name=$1; shift
  rm -f "$HW8_RAW/$name.stop"
  { echo "# $(date '+%F %T') epoch rx_bytes of: $*"
    while [ ! -e "$HW8_RAW/$name.stop" ]; do
      printf '%s' "$(date +%s.%N)"
      for id in "$@"; do printf ' %s' "$(hw8_rx "$id" 2>/dev/null || echo -)"; done
      echo; sleep 0.2
    done; } > "$HW8_RAW/rx-$name.log" 2> "$HW8_RAW/rx-$name.err" &
  HW8_JOBS["rx:$name"]=$!
  echo "rxlog[$name]: 5 Hz, columns: $* → rx-$name.log"
}

hw8_rxlog_stop() {  # NAME
  touch "$HW8_RAW/$1.stop"
  hw8_waitjob "rx:$1" 10
  echo "rxlog[$1]: $(grep -vc '^#' "$HW8_RAW/rx-$1.log" 2>/dev/null) samples"
}

hw8_stopjobs() {  # every background job of this experiment ends by its stop file (idempotent)
  local key
  for key in "${!HW8_JOBS[@]}"; do touch "$(hw8_stopfile "$key")"; done
  for key in "${!HW8_JOBS[@]}"; do hw8_waitjob "$key" 10; done
}

# ---------------------------------------------------------------- marks, samples
hw8_avg2() {  # A B: the mean of two counter readings, the one that is a number when the other is not, '' when neither is
  local a='' b=''
  case "$1" in ''|*[!0-9]*) ;; *) a=$1 ;; esac
  case "$2" in ''|*[!0-9]*) ;; *) b=$2 ;; esac
  if [ -n "$a" ] && [ -n "$b" ]; then echo $(( (a + b) / 2 )); else echo "${a:-$b}"; fi
}

hw8_held() {  # stdin: a payer's holdings as the JSON a mark keeps → the sum of its amounts ('-' when unreadable)
  python3 -c 'import json, sys
try:
    print(sum(int(h.get("amount") or 0) for h in json.load(sys.stdin)))
except ValueError:
    print("-")'
}

hw8_mark() {  # hw8_mark PREFIX [ID…]: one mark of every payer at one instant (PREFIX is relative to marks/).
  local pre=$1; shift    # The gateway's view in two contacts (snapshot + counters, then classes); every
  local ids=("$@") id i=0 out base wal rx rx1 hold walpre   # payer's counter before and after the first.
  [ ${#ids[@]} -gt 0 ] || ids=("${HW8_PAYERS[@]}")
  pre=$HW8_MARKS/$pre; base=$(basename "$pre")
  local rx0s=() hold0s=() have_r=0
  for id in "${ids[@]}"; do
    rx0s[i]=$(hw8_rx "$id" 2>/dev/null || echo -); hold0s[i]=$(hw8_holdings "$id" 2>/dev/null || true); i=$((i + 1))
  done
  walpre=0
  if [ "${HW8_MARK_WALLET:-0}" = 1 ]; then
    for id in "${ids[@]}"; do [ "$id" = r ] && have_r=1; done
    if [ $have_r = 1 ] && rnc wallet "$HW8_MARKS/r-wallet-$base-pre" </dev/null > "$HW8_RAW/wallet-$base-pre.out" 2>&1; then walpre=1; fi
  fi
  date +%s.%N > "$pre.time"
  gcap out 'echo "##HW8:SNAP##"; socat -t 2 - UNIX-CONNECT:/tmp/tg-v2/run/control.sock 2>/dev/null; echo "##HW8:COUNTERS##"; nft list counters table inet tollgate 2>&1' 60 </dev/null \
    || hw8_anomaly "mark $base: the gateway did not answer the first half (rc $?)"
  printf '%s\n' "$out" > "$pre.capture"
  i=0
  for id in "${ids[@]}"; do
    rx1=$(hw8_rx "$id" 2>/dev/null || echo -)
    rx=$(hw8_avg2 "${rx0s[i]}" "$rx1")
    if [ "$id" = r ]; then
      wal=''
      if [ "${HW8_MARK_WALLET:-0}" = 1 ]; then
        if rnc wallet "$HW8_MARKS/r-wallet-$base" </dev/null > "$HW8_RAW/wallet-$base.out" 2>&1; then wal="r-wallet-$base/wallet.tgz"
        else hw8_anomaly "mark $base: the radio payer's wallet was not fetched"; fi
        [ "$walpre" = 1 ] && printf '[]' | py payermark "$pre.json" r "" "r-wallet-$base-pre/wallet.tgz" --before
      fi
      printf '[]' | py payermark "$pre.json" r "$rx" "$wal"
      echo "  r rx=${rx:--} wallet=${wal:-none}"
    else
      hold=$(hw8_holdings "$id" 2>/dev/null || true)
      [ -n "${hold0s[i]}" ] && printf '%s' "${hold0s[i]}" | py payermark "$pre.json" "$id" "" - --before
      printf '%s' "${hold:-[]}" | py payermark "$pre.json" "$id" "$rx" -
      echo "  $id rx=${rx:--} held=$(printf '%s' "${hold:-[]}" | hw8_held) B"
    fi
    i=$((i + 1))
  done
  gcap out 'echo "##HW8:FILTER##"; tc filter show dev br-lan 2>&1; echo "##HW8:CHAIN##"; nft list chain inet tollgate forward 2>&1; echo "##HW8:CLASS##"; tc -s class show dev br-lan 2>&1; echo "##HW8:END##"' 60 </dev/null \
    || hw8_anomaly "mark $base: the gateway did not answer the second half (rc $?)"
  printf '%s\n' "$out" >> "$pre.capture"
  out=$(py splitmark "$pre.capture" "$pre")
  echo "mark $base: $out"
  case "$out" in gw=missing*) hw8_anomaly "mark $base: the gateway's snapshot is missing"; return 1 ;; esac
  return 0
}

hw8_heavy() {  # one heavy sample of the gateway (a lease contact) and of the payers → raw/heavy.log; a line of it back
  {
    echo "== $(date '+%F %T') +$(( SECONDS - HW8_T0 )) s"
    gwr sh 120 <<'EOF' 2>&1
echo "load $(cut -d' ' -f1-3 /proc/loadavg) memavail_kB $(awk '/^MemAvailable/{print $2}' /proc/meminfo)"
for d in /proc/[0-9]*; do
  e=$(readlink "$d/exe" 2>/dev/null) || continue
  case "$e" in /tmp/tg-v2/*)
    echo "proc ${e#/tmp/tg-v2/} pid=${d#/proc/} rss_kB=$(awk '/^VmRSS/{print $2}' "$d/status") hwm_kB=$(awk '/^VmHWM/{print $2}' "$d/status") fds=$(ls "$d/fd" 2>/dev/null | wc -l) threads=$(awk '/^Threads/{print $2}' "$d/status")" ;;
  esac
done
echo "sockets $(netstat -tan 2>/dev/null | grep -c ESTAB) state_kb $(du -sk /tmp/tg-v2/state 2>/dev/null | cut -f1) run_kb $(du -sk /tmp/tg-v2/run 2>/dev/null | cut -f1) log_kb $(du -sk /tmp/tg-v2/log 2>/dev/null | cut -f1) tmp_free_kB $(df -k /tmp | tail -n 1 | tr -s ' ' | cut -d' ' -f4)"
echo "nft known $(nft list set inet tollgate known 2>/dev/null | grep -oE '[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+' | wc -l) allowed $(nft list set inet tollgate allowed 2>/dev/null | grep -oE '[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+' | wc -l) markrules $(nft list chain inet tollgate forward 2>/dev/null | grep -c 'meta mark set') chainrules $(nft list chain inet tollgate forward 2>/dev/null | grep -cE '^[[:space:]]+[a-z]') counters $(nft list counters table inet tollgate 2>/dev/null | grep -cE '^[[:space:]]+counter ')"
echo "classes $(tc class show dev br-lan 2>/dev/null | grep -c 'class htb') qdiscs $(tc -s qdisc show dev br-lan 2>/dev/null | grep -c '^qdisc') filters $(tc filter show dev br-lan 2>/dev/null | grep -cE 'flowid|classid')"   # iproute2 prints flowid (old) or classid (6.x)
for f in tollgated merchantd mintd; do
  L=/tmp/tg-v2/log/$f.log; [ -f "$L" ] || L=/tmp/tg-v2/run/$f.log
  echo "log $f lines $(wc -l < "$L" 2>/dev/null) warn $(grep -c ' WARN ' "$L" 2>/dev/null) error $(grep -c ' ERROR ' "$L" 2>/dev/null) quotes $(grep -c 'mint quote created' "$L" 2>/dev/null) melts $(grep -c 'melt finalized' "$L" 2>/dev/null)"
done
EOF
    hw8_by status all 2>&1 | sed 's/^/station /'
    if [ "${HW8_RSTARTED:-0}" = 1 ]; then rnc mem </dev/null 2>&1 | sed 's/^/radio /'; fi
  } >> "$HW8_RAW/heavy.log"
  tail -n 40 "$HW8_RAW/heavy.log" | grep -E '^(load|proc tollgated|nft )' | tr '\n' ';'; echo
}

hw8_meshping() {  # LABEL: 20 ICMP echoes from the portal to the radio payer (≈ 20 s) → raw/mesh.log; the parser's line
  hw8_beat
  { echo "B:$(date +%s) $1"; gwr "ping -c 20 -W 2 $RADIO 2>&1" 60 </dev/null; } >> "$HW8_RAW/mesh.log"
  py meshping "$HW8_RAW/mesh.log" --last 1
}

hw8_meshpeers() {  # NAME: the portal's mesh stations and their byte counters → raw/meshpeers-NAME.txt; one line each
  gwr "iw dev $MESHIF station dump 2>&1" 60 </dev/null > "$HW8_RAW/meshpeers-$1.txt"
  py meshpeers < "$HW8_RAW/meshpeers-$1.txt"
}

hw8_meshloop() {  # SECS [EVERY=300]: mesh latency and a heavy sample every EVERY s, in the background
  local secs=$1 every=${2:-300}
  local end=$(( SECONDS + secs ))
  rm -f "$HW8_RAW/meshloop.stop"
  ( while [ $SECONDS -lt $end ] && [ ! -e "$HW8_RAW/meshloop.stop" ] && hw8_alive; do
      hw8_meshping auto; hw8_heavy
      hw8_sleep "$every" || break
    done ) >> "$HW8_RAW/meshloop.out" 2>&1 &
  HW8_JOBS[meshloop]=$!
  echo "meshloop: every $every s for $secs s → mesh.log, heavy.log"
}

# ---------------------------------------------------------------- radio payer (a mesh-only node, reached over the radio)
rnc() {  # the node-client of 12-15 against the radio payer (a lease contact each): rnc <command> [args…]
  local -a opt=()   # the client's optional knobs: an assignment that comes out of an expansion is not one
  if [ -n "${B_RESERVE:-}" ]; then opt+=("B_RESERVE=$B_RESERVE"); fi   # to bash (it would run TGN_TO=150 as
  if [ -n "${B_BUDGET:-}" ]; then opt+=("B_BUDGET=$B_BUDGET"); fi      # a command): env takes them as words
  NODE="$RADIO" GW="$GW" BIN="$HW/${HW8_RADIO_BIN:-bin-mipsel}" SKEY="$(py keygen radio)" \
    B_WINDOW_MS="${B_WINDOW_MS:-30000}" B_LEAD_MS="${B_LEAD_MS:-300}" TGN_TO="${TGN_TO:-150}" \
    env "${opt[@]}" bash "$HW8_NC" "$@"
}

rwr() { TGN_TO="${TGN_TO:-150}" bash "$HW8_W" "$RADIO" run "$1"; }   # rwr 'command': one contact on the radio payer

hw8_radio_lease() { TGN_TO=120 bash "$HW8_W" "$RADIO" arm-drill "${HW8_LEASE_SECS:-1200}" "${HW8_MAX_SECS:-34200}" "$GW" </dev/null; }
hw8_radio_push() { rnc push </dev/null; }   # the binaries, the scripts and the config, sha256 read back

hw8_rstart() {  # [DEMAND=2500000]: the radio payer's stack up (the node's sampler with it), then its class on the gateway
  local d=${1:-2500000} rc
  rnc stop </dev/null >/dev/null 2>&1
  hw8_beat
  rnc start "$d" </dev/null || { hw8_anomaly "radio: the stack did not start"; return 1; }
  HW8_RSTARTED=1
  rnc sample start "${HW8_NSAMPLE_HZ:-1}" </dev/null 2>&1 | sed 's/^/radio: /'
  gwait r shaped_rate $(( d * 5 / 4 )) "${HW8_RWAIT:-120}" 3; rc=$?
  echo "radio: demand $d B/s, shaped_rate $(gpeer r shaped_rate) (wait rc $rc)"
  hw8_rmem
  return "$rc"
}

hw8_rstop() {  # the stack down; the node's sampler log fetched first (raw/nodesample-N/)
  local n=0
  [ "${HW8_RSTARTED:-0}" = 1 ] || return 0
  rnc sample stop </dev/null >/dev/null 2>&1
  while [ -e "$HW8_RAW/nodesample-$n" ]; do n=$((n + 1)); done
  rnc sample fetch "$HW8_RAW/nodesample-$n" </dev/null 2>&1 | sed 's/^/radio: /'
  rnc stop </dev/null 2>&1 | sed 's/^/radio: /'
  HW8_RSTARTED=
}

hw8_rmem() {  # the radio payer's memory now; 1 and an anomaly under the floor
  local m kb
  m=$(rnc mem </dev/null 2>&1) || { echo "radio: no answer: $(tail -n 1 <<<"$m")"; return 1; }
  echo "radio: $m"
  kb=$(sed -n 's/.*MemAvailable=\([0-9]*\).*/\1/p' <<<"$m" | head -n 1)
  if [ -n "$kb" ] && [ "$kb" -lt "${HW8_RAM_FLOOR_KB:-25600}" ]; then
    hw8_anomaly "radio: MemAvailable ${kb} kB is under the floor (${HW8_RAM_FLOOR_KB:-25600} kB): lane B ends here"; return 1
  fi
  [ -n "$kb" ]
}

# ---------------------------------------------------------------- the life of an experiment
hw8_record() { HW8_RESULTS+=("$1"); echo "$1" >> "$HW8_EXP/checks.txt"; }

hw8_check() {  # NAME GOT WANT
  if [ "$2" = "$3" ]; then HW8_NPASS=$((HW8_NPASS + 1)); hw8_record "PASS $1: $2"
  else HW8_NFAIL=$((HW8_NFAIL + 1)); hw8_record "FAIL $1: got [$2], want [$3]"; fi
}
hw8_rc() { hw8_check "$1 (exit status)" "${2:-0}" "${3:-0}"; }
hw8_has() {  # NAME TEXT REGEX
  if [ -n "$2" ] && grep -qE -- "$3" <<<"$2"; then HW8_NPASS=$((HW8_NPASS + 1)); hw8_record "PASS $1: matches $3"
  else HW8_NFAIL=$((HW8_NFAIL + 1)); hw8_record "FAIL $1: no '$3' in [$(head -c 200 <<<"$2" | tr '\n' ' ')]"; fi
}
hw8_range() {  # NAME VALUE MIN MAX: a number inside [MIN, MAX]
  if awk -v v="$2" -v a="$3" -v b="$4" 'BEGIN{exit !(a <= v && v <= b)}' 2>/dev/null; then HW8_NPASS=$((HW8_NPASS + 1)); hw8_record "PASS $1: $2 in [$3, $4]"
  else HW8_NFAIL=$((HW8_NFAIL + 1)); hw8_record "FAIL $1: $2 not in [$3, $4]"; fi
}
hw8_bool() { hw8_check "$1" "$([ "$2" = 0 ] && echo true || echo false)" "$3"; }   # NAME STATUS true|false
hw8_sanity() {  # NAME GOT WANT: a check of the rail itself — its failure makes the run UNSURE, not FAIL
  if [ "$2" = "$3" ]; then HW8_NPASS=$((HW8_NPASS + 1)); hw8_record "PASS sanity $1: $2"
  else HW8_NSAN=$((HW8_NSAN + 1)); hw8_record "SANITY-FAIL $1: got [$2], want [$3]"; fi
}
hw8_num() { echo "num $1=$2${3:+ $3}" | tee -a "$HW8_EXP/numbers.txt"; }   # NAME VALUE [UNIT]: a number of the digest
hw8_note() { echo "note $*" | tee -a "$HW8_EXP/notes.txt"; }
hw8_anomaly() { HW8_NANOM=$((HW8_NANOM + 1)); echo "ANOMALY $*" | tee -a "$HW8_EXP/anomalies.txt" >&2; }
hw8_mmss() { printf '%d:%02d' $(( $1 / 60 )) $(( $1 % 60 )); }

hw8_alive() { [ ! -e "$HW8_RUN/stop" ] && [ ! -e "$HW8_RAW/abort" ] && [ -z "${HW8_LEASE_LOST:-}" ]; }

hw8_sleep() {  # N seconds, one at a time: stops on the runner's stop file, a signal, or a lease that is gone
  local end=$(( SECONDS + $1 )) n=0 miss=0 ph
  while [ $SECONDS -lt $end ]; do
    hw8_alive || return 1
    hw8_beat
    n=$((n + 1))
    if [ $n -ge "${HW8_LEASE_POLL:-30}" ]; then   # a contact-free look at the lease every 30 s
      # Read raw, not through gwphase (which folds "no answer" into `none`): one ssh that does not
      # answer is not a lost lease — three in a row are; a node without a lease says so.
      n=0; out=$(bash "$HW8_W" "$GW" status 2>&1 </dev/null); rc=$?
      ph=$(awk '/^phase:/{print $2; exit}' <<<"$out")
      if [ "${HW8_LEASE_END:-0}" = 1 ]; then   # the closing drill (E16): the lease's end is what is waited for
        case "$ph" in
          ARMED|SETTING_UP|REVERTING) miss=0 ;;
          '') miss=$((miss + 1)); [ $miss -ne 3 ] || hw8_anomaly "lease: the portal did not answer its lease three times in a row (the drill waits on)" ;;
          *) [ -n "${HW8_LEASE_ENDED:-}" ] || hw8_note "lease: the portal's lease reads phase $ph at +$(( SECONDS - ${HW8_LEASE_T0:-$SECONDS} )) s of the wait"
             HW8_LEASE_ENDED=$ph; return 0 ;;
        esac
      else
      case "$ph" in
        ARMED|SETTING_UP) miss=0 ;;
        '') if [ "$rc" -eq 255 ]; then
              miss=$((miss + 1)); if [ $miss -ge 3 ]; then HW8_LEASE_LOST=1; hw8_anomaly "lease: the portal did not answer its lease three times in a row"; return 1; fi
            else HW8_LEASE_LOST=1; hw8_anomaly "lease: the portal's lease is gone (no answer but an error: $(head -c 160 <<<"$out" | tr '\n' ' '))"; return 1; fi ;;
        not) HW8_LEASE_LOST=1; hw8_anomaly "lease: the portal has no lease any more"; return 1 ;;
        *) HW8_LEASE_LOST=1; hw8_anomaly "lease: the portal's lease is in phase $ph"; return 1 ;;
      esac
      fi
    fi
    sleep 1
  done
  return 0
}

hw8_signal() {  # a signal of the runner: stop here, the EXIT trap does the rest
  echo "== signal $1 at +$(( SECONDS - HW8_T0 )) s: stopping" >&2
  touch "$HW8_RAW/abort"
  HW8_ABORT=$1
  exit 2
}

hw8_setup_fail() {  # TEXT: a precondition is not met — nothing was measured
  echo "SETUP FAILED: $*" | tee "$HW8_EXP/setup-failed.txt" >&2
  HW8_VERDICT=SETUP; HW8_RC=3
  echo "VERDICT SETUP" > "$HW8_EXP/verdict.txt"
  exit 3
}

hw8_require() {  # [ID…]: what an experiment needs before it changes anything: the portal leased and staged, the
  local id bad="" f s   # peers file, the gateway answering, and for every named payer its station
  for f in "$PEERS" "$HW8_LIB"; do [ -s "$f" ] || bad="$bad $f"; done
  [ -z "$bad" ] || hw8_setup_fail "missing:$bad (run tg-v2-hw-8h.sh stage first)"
  [ "$(gwphase "$GW")" = ARMED ] || hw8_setup_fail "the portal's lease is not ARMED (phase $(gwphase "$GW"))"
  s=$(gsnap </dev/null) || hw8_setup_fail "the gateway does not answer its control socket (exit $?)"
  grep -q '"peers"' <<<"$s" || hw8_setup_fail "the gateway's snapshot carries no peers: [$(head -c 120 <<<"$s")]"
  [ "${#@}" -eq 0 ] || for id in "$@"; do
    case "$id" in
      b1|b2|b3|s|x) hw8_props "$id"; [ -e "/run/netns/$HW8_NS" ] || bad="$bad $id(down)"; [ "$id" = b1 ] || [ "$id" = s ] || [ "$id" = x ] || [ -f "$HW8_DIR/tollgate.yaml" ] || bad="$bad $id(no stack)" ;;
      r) [ "$(bash "$HW8_W" "$RADIO" status 2>/dev/null </dev/null | awk '/^phase:/{print $2; exit}')" = ARMED ] || bad="$bad r(not leased)"; rwr 'test -x /tmp/tg-v2/tollgated && test -x /tmp/tg-v2/sampler.sh' >/dev/null 2>&1 </dev/null || bad="$bad r(not pushed)" ;;
      *) bad="$bad $id(unknown)" ;;
    esac
  done
  [ -z "$bad" ] || hw8_setup_fail "station:$bad"
}

hw8_begin() {  # PREFIX [ID…]: the first mark
  HW8_BEGUN=$1; shift
  HW8_MARKIDS=("$@"); [ ${#HW8_MARKIDS[@]} -gt 0 ] || HW8_MARKIDS=("${HW8_PAYERS[@]}")
  hw8_heavy
  hw8_mark "$HW8_BEGUN" "${HW8_MARKIDS[@]}"
}

hw8_end() {  # PREFIX [ID…]: the last mark
  HW8_ENDED=$1; shift
  [ $# -gt 0 ] || set -- "${HW8_MARKIDS[@]}"
  hw8_mark "$HW8_ENDED" "$@"
  hw8_heavy
}

hw8_cleanup() {  # what this experiment started, down — unless HW8_LEAVE_UP=1
  [ -n "${HW8_CLEANED:-}" ] && return 0
  HW8_CLEANED=1
  hw8_stopjobs
  if [ "${HW8_LEAVE_UP:-0}" != 1 ]; then
    local id
    for id in "${!HW8_STARTED[@]}"; do hw8_by down "$id" >/dev/null 2>&1; done
    hw8_rstop
  fi
}

hw8_verdict() {  # → verdict.txt. Exit: 0 PASS, 1 FAIL, 4 UNSURE, 2 ABORTED (a signal, the runner's stop, the lease gone)
  if [ -e "$HW8_RAW/abort" ] || [ -e "$HW8_RUN/stop" ] || [ -n "${HW8_LEASE_LOST:-}" ]; then HW8_VERDICT=ABORTED; HW8_RC=2
  elif [ "$HW8_NSAN" -gt 0 ]; then HW8_VERDICT=UNSURE; HW8_RC=4
  elif [ "$HW8_NFAIL" -gt 0 ]; then HW8_VERDICT=FAIL; HW8_RC=1
  else HW8_VERDICT=PASS; HW8_RC=0; fi
  echo "VERDICT $HW8_VERDICT" > "$HW8_EXP/verdict.txt"
  echo "== $HW8_ID: $HW8_VERDICT after $(( SECONDS - HW8_T0 )) s: $HW8_NPASS passed, $HW8_NFAIL failed, $HW8_NSAN sanity failed, $HW8_NANOM anomaly note(s)"
  return "$HW8_RC"
}

hw8_done() {  # [END_PREFIX=end]: the end mark, the money line, the stacks down, the verdict (the exit code)
  [ -n "${HW8_BEGUN:-}" ] || hw8_setup_fail "hw8_done without hw8_begin: nothing was measured"
  hw8_stopjobs
  [ -n "${HW8_ENDED:-}" ] || hw8_end "${1:-end}" "${HW8_MARKIDS[@]}"
  py money --peers "$PEERS" "$HW8_MARKS/$HW8_BEGUN" "$HW8_MARKS/$HW8_ENDED" "${HW8_MAXRATIO:-0.02}" > "$HW8_EXP/money.txt" 2>&1 </dev/null || true
  hw8_cleanup
  hw8_verdict
}

hw8_digest() {  # ≤ 30 lines: what a reader opens first (raw data stays on disk; ANOMALY lines say where to look)
  local n
  echo "DIGEST $HW8_ID: $HW8_VERDICT (exit ${HW8_RC:-?}) after $(hw8_mmss $(( SECONDS - HW8_T0 ))) — variant $(cat "$HW8_EXP/variant.txt" 2>/dev/null)"
  [ -n "${HW8_CONCLUSION:-}" ] && echo "$HW8_CONCLUSION"
  if [ -s "$HW8_EXP/expected.txt" ]; then echo "expected:"; head -n 2 "$HW8_EXP/expected.txt" | cut -c1-170 | sed 's/^/  /'; fi
  if [ -s "$HW8_EXP/numbers.txt" ]; then echo "numbers:"; head -n 12 "$HW8_EXP/numbers.txt" | cut -c1-200 | sed 's/^num /  /'; fi
  echo "checks: $HW8_NPASS passed, $HW8_NFAIL failed, $HW8_NSAN sanity failed"
  grep -E '^(FAIL|SANITY-FAIL) ' "$HW8_EXP/checks.txt" 2>/dev/null | head -n 5 | cut -c1-200 | sed 's/^/  /'
  if [ -s "$HW8_EXP/money.txt" ]; then
    echo "money ($(grep -c '^MONEY-ANOMALY' "$HW8_EXP/money.txt") anomaly, $(grep -c '^MONEY-NOTE' "$HW8_EXP/money.txt") note lines):"
    grep '^money ' "$HW8_EXP/money.txt" | cut -c1-330 | sed 's/^/  /'
  fi
  if [ -s "$HW8_RAW/mesh.log" ]; then echo "mesh (last block): $(py meshping "$HW8_RAW/mesh.log" --last 1)"; fi
  if [ -s "$HW8_EXP/notes.txt" ]; then echo "notes:"; head -n 4 "$HW8_EXP/notes.txt" | cut -c1-200 | sed 's/^note /  /'; fi
  if [ -s "$HW8_EXP/anomalies.txt" ]; then
    echo "anomalies ($(wc -l < "$HW8_EXP/anomalies.txt")):"; head -n 6 "$HW8_EXP/anomalies.txt" | cut -c1-220 | sed 's/^ANOMALY /  /'
  fi
  n=$(find "$HW8_RAW" -maxdepth 2 -type f 2>/dev/null | wc -l)
  echo "files: $n under raw/ ($(du -sk "$HW8_EXP" 2>/dev/null | cut -f1) kB), $(find "$HW8_MARKS" -name '*.gw.json' 2>/dev/null | wc -l) marks, $(wc -l < "$HW8_EXP/log.txt" 2>/dev/null) log lines — $HW8_EXP"
}

hw8_finish() {  # the EXIT trap: whatever happened, the experiment ends with a verdict, a digest and a clean station
  local rc=$?
  trap - EXIT TERM HUP INT
  [ -n "${HW8_EXP:-}" ] || exit "$rc"
  if [ -z "${HW8_VERDICT:-}" ]; then
    # The runner's stop file counts too: an experiment that ended because `abort` stopped it is ABORTED
    # (the TERM trap may lose the race against the unit's exit).
    if [ -e "$HW8_RAW/abort" ] || [ -e "${HW8_RUN:-/nonexistent}/stop" ] || [ -n "${HW8_LEASE_LOST:-}" ]; then hw8_verdict; true
    else
      echo "== $HW8_ID: ended without hw8_done (exit $rc at +$(hw8_mmss $(( SECONDS - HW8_T0 )))): UNSURE" >&2
      HW8_VERDICT=UNSURE; HW8_RC=4
      echo "VERDICT UNSURE" > "$HW8_EXP/verdict.txt"
    fi
    hw8_stopjobs
    hw8_cleanup
  fi
  echo "$HW8_VERDICT exit=$HW8_RC started=$HW8_START ended=$(date +%s) seconds=$(( SECONDS - HW8_T0 ))${HW8_ABORT:+ signal=$HW8_ABORT}" > "$HW8_EXP/exit.txt"
  hw8_digest > "$HW8_EXP/DIGEST.txt" 2>/dev/null
  # Only the deadman's timer. Its service may be the one stopping this experiment (the deadman that
  # fired): stopped here, it would never take the stations down, nor the radio payer's stack.
  [ -n "${HW8_DMUNIT:-}" ] && systemctl stop "$HW8_DMUNIT.timer" 2>/dev/null
  exit "$HW8_RC"
}

hw8_exp_init() {  # the first call of every experiment (after the library is sourced)
  : "${HW8_RUN:?}" "${HW8_ID:?}"
  HW8_EXP=$HW8_RUN/$HW8_ID
  HW8_RAW=$HW8_EXP/raw; HW8_MARKS=$HW8_EXP/marks
  mkdir -p "$HW8_RAW" "$HW8_MARKS"
  HW8_T0=$SECONDS; HW8_START=$(date +%s)
  HW8_NPASS=0; HW8_NFAIL=0; HW8_NSAN=0; HW8_NANOM=0; HW8_RESULTS=()
  HW8_LEASE_LOST=; HW8_LEASE_ENDED=; HW8_BEGUN=; HW8_ENDED=; HW8_RSTARTED=; HW8_CLEANED=; HW8_VERDICT=; HW8_CONCLUSION=${HW8_CONCLUSION:-}
  HW8_STARTED=(); HW8_JOBS=()
  cp "$HW8_RUN/variant" "$HW8_EXP/variant.txt" 2>/dev/null || echo unknown > "$HW8_EXP/variant.txt"
  (cd "$(dirname "$(readlink -f "$0")")" 2>/dev/null && md5sum tg-v2-hw-* 2>/dev/null) > "$HW8_EXP/scripts.md5"
  trap hw8_finish EXIT
  trap 'hw8_signal TERM' TERM
  trap 'hw8_signal HUP' HUP
  trap 'hw8_signal INT' INT
  hw8_beat
  echo "== $HW8_ID: start $(date '+%F %T'), budget ${HW8_BUDGET:-20} min, variant $(cat "$HW8_EXP/variant.txt"), evidence $HW8_EXP"
}
