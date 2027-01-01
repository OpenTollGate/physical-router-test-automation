# lease-v2 (23:59 CET 12-15: verify no longer needs diff or tc — the portal has neither by default)
#!/bin/sh
# Lease and self-revert for a node we can only reach over WiFi. Runs ON the node, by absolute path:
#   sh /tmp/tg-v2-lease/lease.sh <command> [args]
# Commands:
#   arm LEASE MAX GATE   snapshot + two deadmen. LEASE = seconds without contact before the node
#                        reverts itself (default 1200 = 20 min). MAX = seconds from arming after
#                        which it reverts whatever happens (default 3600 = 60 min, no contact can
#                        push it). GATE = controller address the door check pings.
#   touch                a contact: the deadline moves to min(now+LEASE, armed+MAX). ARMED only.
#   status               report. When the phase is REVERTED it also acknowledges: deadmen exit.
#   add NAME             undo step from stdin (a shell script, idempotent). ARMED only.
#   revert               undo the payload now by hand. Deadmen stay as backstop for 300 s on FAIL.
#   cancel               undo the payload now and stop the deadmen. Never reboots.
#   purge [force]        remove the lease directory, only when nothing is left (force: anyway).
#   rearm-dm             start deadmen until two are alive.
#   dm A|B               deadman (started by arm).
# Rules of the game:
#  - The experiment lives under /tmp/tg-v2 only. Its nft tables carry "tg-v2"/"tg_v2" in the name,
#    its rules in foreign tables carry comment "tg-v2", its links are tg-*, its routes use tg-* or
#    192.0.2.x. Nothing under /etc. Every change is registered with `add` BEFORE it is made.
#  - Timers read /proc/uptime: a stale wall clock cannot fool them.
#  - At the deadline: payload processes killed, undo steps in reverse order, then a check against
#    the snapshot. The node reboots ONLY when (a) something of the experiment is still there, or
#    (b) the door is dead AND the node's state differs from the snapshot. Anything else is a warning.
#  - Everything is in RAM: a reboot leaves nothing.
D="${TGL_STATE:-/tmp/tg-v2-lease}"
P="${TGL_PAY:-/tmp/tg-v2}"
REBOOT="${TGL_REBOOT:-reboot}"
IDLE="${TGL_IDLE:-3600}"
SH="${TGL_SH:-sh}"
case "$D" in *tg-v2-lease*) ;; *) echo "lease: refusing state dir $D" >&2; exit 2;; esac
case "$P" in */tg-v2) ;; *) echo "lease: refusing payload dir $P" >&2; exit 2;; esac
[ "${0#/}" != "$0" ] || { echo "lease: call me by absolute path (sh $D/lease.sh ...)" >&2; exit 2; }
case "$1" in ''|-h|--help|help) sed -n '2,/^D=/p' "$0" | sed '$d'; exit 0;; esac
cd /
trap '' HUP

now() { cut -d. -f1 /proc/uptime; }
die() { echo "lease: $*" >&2; exit 1; }
need() { [ -e "$D/armed" ] || die "not armed"; }
phase() { cat "$D/phase" 2>/dev/null; }
w() { echo "$2" > "$D/$1.tmp" && mv "$D/$1.tmp" "$D/$1"; }
log() { echo "$(now) $*" >> "$D/log" 2>/dev/null; logger -t tg-v2-lease "$*" 2>/dev/null; return 0; }

# Pattern files, never a pattern in argv: a grep whose argv holds the pattern matches itself.
pids_matching() { grep -l -f "$1" /proc/[0-9]*/cmdline 2>/dev/null | awk -F/ '{print $3}' | sort -u; return 0; }
# The deadmen by the pid files they write at start. A pid counts only while that process still
# carries the marker as one exact argument (a shell built standalone runs its applets without
# exec, so children share the deadman's cmdline; and any command line that spells the marker
# out would otherwise be counted, and killed, as a deadman). Stale files go on sight.
dm_pids() {
  for f in "$D"/dm-*.pid; do
    [ -e "$f" ] || continue
    p=${f##*/dm-}; p=${p%.pid}
    if [ -n "$p" ] && tr '\0' '\n' 2>/dev/null < "/proc/$p/cmdline" | grep -x -q -F -f "$D/dmpat"; then echo "$p"; else rm -f "$f"; fi
  done
  return 0
}
pay_pids() {
  {
    pids_matching "$D/paypat"
    # run from the payload dir, or an executable under it
    ls -l /proc/[0-9]*/exe /proc/[0-9]*/cwd 2>/dev/null | grep -F -f "$D/paypat" | awk '{p=$(NF-2); sub("/proc/", "", p); sub("/(exe|cwd)$", "", p); print p}'
  } | sort -u
  return 0
}

tables_ours() { nft list tables 2>/dev/null | awk '{print $NF}' | grep -E 'tg[-_]v2' | sort | tr '\n' ' '; return 0; }
rules_norm() {
  nft -a list ruleset 2>/dev/null | sed -E 's/ counter packets [0-9]+ bytes [0-9]+//; s/ packets [0-9]+ bytes [0-9]+//; s/^[[:space:]]+//; s/[[:space:]]+$//' | grep 'handle [0-9]'
  return 0
}
# Shaping qdiscs by kind, read two ways: without tc-full `tc` is a busybox applet that answers
# nothing, and a count of 0 would read as "no shaping qdisc left".
qdisc_kinds() { { tc qdisc show 2>/dev/null | grep -oE 'qdisc [a-zA-Z0-9_]+'; ip -o link show 2>/dev/null | grep -oE 'qdisc [a-zA-Z0-9_]+'; } | awk '{print $2}' | sort -u | tr '\n' ' '; return 0; }
qdiscs() { qdisc_kinds | tr ' ' '\n' | grep -cE '^(htb|hfsc|ingress|tbf)$'; return 0; }
tg_links() { ip -o link show 2>/dev/null | awk -F': ' '{print $2}' | grep -E '^tg-' | sort | tr '\n' ' '; return 0; }
our_routes() { ip -4 route show 2>/dev/null | grep -cE 'tg-|192\.0\.2\.'; return 0; }
addrs() { ip -o -4 addr show 2>/dev/null | awk '{print $2, $3, $4}' | sort; return 0; }
routes_all() { ip -4 route show 2>/dev/null | grep -vE 'tg-|192\.0\.2\.' | sort; return 0; }
links_up() { ip -o link show 2>/dev/null | awk -F': ' '{print $2}' | awk '{u = ($2 ~ /(^<|,)UP(,|>)/) ? "up" : "down"; print $1, u}' | sort; return 0; }
# Namespaces by their mount point, not `ip netns list`: a busybox ip has no netns and would
# answer nothing both at arming and at the check.
netns_l() { { ls /run/netns 2>/dev/null; ls /var/run/netns 2>/dev/null; } | grep -v ':$' | sort -u | tr '\n' ' '; return 0; }
wifi_sum() { iw dev 2>/dev/null | awk '/Interface |ssid |channel |type /{sub(/^[ \t]+/, ""); printf "%s; ", $0} END{print ""}'; return 0; }
sysctls() {
  for k in net/ipv4/ip_forward net/ipv4/conf/all/rp_filter net/ipv4/conf/default/rp_filter net/ipv4/conf/all/accept_redirects net/ipv4/conf/default/accept_redirects net/ipv4/conf/all/forwarding; do
    printf '%s=%s ' "$k" "$(cat "/proc/sys/$k" 2>/dev/null)"
  done
  echo
  return 0
}
door() { ping -c 4 -W 2 "$1" 2>/dev/null | grep -c ' bytes from'; return 0; }

snap() {
  mkdir -p "$D/base"
  tables_ours > "$D/base/tours"; rules_norm > "$D/base/rules"; tg_links > "$D/base/tglinks"; qdiscs > "$D/base/qdisc"
  our_routes > "$D/base/routes"; addrs > "$D/base/addrs"; routes_all > "$D/base/routes_all"; links_up > "$D/base/links"
  netns_l > "$D/base/netns"; wifi_sum > "$D/base/wifi"; sysctls > "$D/base/sysctl"
  ip -4 route show 2>/dev/null | grep '^default ' > "$D/base/defroute"
  md5sum /etc/config/* > "$D/base/etc-config.md5" 2>/dev/null
  return 0
}

V_OURS=0; V_DIFF=0
ours() { echo "OURS $*" >> "$D/verify.txt"; V_OURS=1; }
diffs() { echo "DIFF $*" >> "$D/verify.txt"; V_DIFF=1; }
ok() { echo "OK $*" >> "$D/verify.txt"; }
warn() { echo "WARN $*" >> "$D/verify.txt"; }
same() {  # same FILE READER LABEL
  a=$("$2"); b=$(cat "$1")
  if [ "$a" = "$b" ]; then ok "$3: as at arming"; else diffs "$3 differs from arming: now[$a] then[$b]"; fi
}
extra_in() {  # extra_in NOW THEN -> words of NOW that THEN lacks
  e=""; for x in $1; do case " $2 " in *" $x "*) ;; *) e="$e $x";; esac; done; echo "$e"; return 0
}

verify() {
  : > "$D/verify.txt"; V_OURS=0; V_DIFF=0
  p=$(pay_pids | tr '\n' ' ')
  if [ -n "$p" ]; then ours "payload processes still running: $p"; else ok "payload processes: none"; fi
  if [ -e "$P" ]; then ours "payload dir $P still exists"; else ok "payload dir gone"; fi
  t=$(tables_ours); b=$(cat "$D/base/tours")
  if [ "$t" = "$b" ]; then ok "tables of ours: ${b:-none}"; else ours "tables of ours left: ${t:-none} (at arming: ${b:-none})"; fi
  rules_norm > "$D/now.rules"
  new=$(grep -Fxv -f "$D/base/rules" "$D/now.rules" 2>/dev/null)
  if [ -z "$new" ]; then
    ok "no rule added to existing tables since arming ($(wc -l < "$D/base/rules" | tr -d ' ') rules at arming, $(wc -l < "$D/now.rules" | tr -d ' ') now)"
  else
    o=$(echo "$new" | grep 'tg[-_]v2')
    bn=$(wc -l < "$D/base/rules" | tr -d ' '); kept=$(grep -Fxf "$D/base/rules" "$D/now.rules" 2>/dev/null | wc -l | tr -d ' ')
    if [ -n "$o" ]; then ours "rules of ours left: $(echo "$o" | cut -c1-150 | tr '\n' ';')"
    elif [ "$bn" -gt 0 ] && [ $((kept * 2)) -lt "$bn" ]; then warn "the ruleset was reloaded since arming ($kept of $bn rules kept): rules not comparable"
    else warn "rules appeared since arming without the tg-v2 tag (not rebooted for): $(echo "$new" | cut -c1-150 | tr '\n' ';')"; fi
  fi
  e=$(extra_in "$(tg_links)" "$(cat "$D/base/tglinks")")
  if [ -z "$e" ]; then ok "tg-* links: none of ours left"; else ours "links of ours left:$e"; fi
  if [ "$(qdiscs)" -le "$(cat "$D/base/qdisc")" ]; then ok "no shaping qdisc left"; else ours "shaping qdiscs left: $(qdisc_kinds)"; fi
  if [ "$(our_routes)" -le "$(cat "$D/base/routes")" ]; then ok "no route of ours left"; else ours "routes of ours left: $(ip -4 route show 2>/dev/null | grep -E 'tg-|192\.0\.2\.' | tr '\n' ';')"; fi
  e=$(extra_in "$(netns_l)" "$(cat "$D/base/netns")")
  for x in $e; do case "$x" in *tg[-_]v2*) ours "namespace of ours left: $x";; *) diffs "namespace appeared: $x";; esac; done
  same "$D/base/addrs" addrs "addresses"
  same "$D/base/routes_all" routes_all "routes (ours excluded)"
  same "$D/base/links" links_up "links (present, admin up or down)"
  same "$D/base/wifi" wifi_sum "wifi (interface, type, ssid, channel)"
  same "$D/base/sysctl" sysctls "forwarding sysctls"
  if [ -s "$D/base/defroute" ] && ! ip -4 route show 2>/dev/null | grep -q '^default '; then diffs "default route gone (was: $(cat "$D/base/defroute"))"; fi
  if [ -n "$(ls /etc/config 2>/dev/null)" ]; then
    md5sum /etc/config/* > "$D/now.md5" 2>/dev/null
    # Compared by awk over the two md5 lists (`md5  name`: the name is $2). This node has no diff
    # applet: a diff that cannot run answers nothing, and nothing read as "unchanged".
    c=$( { awk 'NR==FNR{b[$0]=1; next} !($0 in b){print $2}' "$D/base/etc-config.md5" "$D/now.md5"
           awk 'NR==FNR{b[$0]=1; next} !($0 in b){print $2}' "$D/now.md5" "$D/base/etc-config.md5"; } | sort -u | tr '\n' ' ')
    if [ -z "$c" ]; then ok "/etc/config unchanged"; else warn "/etc/config differs from arming (never rebooted for: a reboot would apply it): $c"; fi
  fi
  g=$(cat "$D/gate" 2>/dev/null); r=$(door "$g")
  if [ "$r" -ge 2 ]; then ok "door: $r of 4 pings answered by $g"; d=up; else warn "door: $r of 4 pings answered by $g"; d=down; fi
  # The verdict goes into verify.txt as well: the deadmen and a manual revert read it there.
  if [ "$V_OURS" = 1 ]; then v="VERDICT FAIL: experiment leftovers after the revert"
  elif [ "$d" = down ] && [ "$V_DIFF" = 1 ]; then v="VERDICT FAIL: door unreachable and the node's state differs from arming"
  elif [ "$V_DIFF" = 1 ]; then v="VERDICT OK: nothing of the experiment left; the node differs from arming (door reachable, so not rebooted for), $(grep -c '^WARN' "$D/verify.txt") warning(s)"
  elif [ "$d" = down ]; then v="VERDICT OK: nothing of the experiment left, door unreachable but the node is exactly as at arming, $(grep -c '^WARN' "$D/verify.txt") warning(s)"
  else v="VERDICT OK: nothing of the experiment left, $(grep -c '^WARN' "$D/verify.txt") warning(s)"; fi
  echo "$v" >> "$D/verify.txt"
  cat "$D/verify.txt"
}

revert_now() {
  echo REVERTING > "$D/phase"; log "revert ($1) starts"
  {
    echo "== revert ($1) at uptime $(now)s, node clock $(date 2>/dev/null)"
    for p in $(pay_pids); do kill "$p" 2>/dev/null; done
    for f in $(ls "$D/undo" 2>/dev/null | sort -r); do
      echo "-- undo $f"
      sh "$D/undo/$f" </dev/null 2>&1 & u=$!
      ( sleep 30; kill -9 "$u" 2>/dev/null ) & w=$!
      wait "$u" 2>/dev/null; echo "   exit $?"
      kill "$w" 2>/dev/null; wait "$w" 2>/dev/null
    done
    sleep 2
    for p in $(pay_pids); do kill -9 "$p" 2>/dev/null; done
    if [ -d "$P/log" ]; then
      if [ "$(du -k "$P/log" 2>/dev/null | awk '{print $1}')" -le 4096 ]; then tar czf "$D/payload-logs.tgz" -C "$P" log 2>/dev/null && echo "experiment logs kept in $D/payload-logs.tgz"; else echo "experiment logs larger than 4 MB: not kept"; fi
    fi
    rm -rf "$P"
  } >> "$D/result" 2>&1
  verify >> "$D/result" 2>&1
  log "revert ($1) done: $(grep '^VERDICT' "$D/verify.txt")"
}

# take_lock: 0 = we hold it, 1 = somebody else holds it, 2 = a deadman reverted meanwhile
take_lock() {
  i=0
  while ! mkdir "$D/lock" 2>/dev/null; do
    case "$(phase)" in REVERTED|REVERT_FAIL|REVERT_FAIL_REBOOT|CANCELLED) return 2;; esac
    h=$(cat "$D/lock/pid" 2>/dev/null)
    if [ -n "$h" ] && ! kill -0 "$h" 2>/dev/null; then rm -rf "$D/lock"; log "removed the lock of dead holder $h"; continue; fi
    i=$((i + 1)); [ "$i" -ge 60 ] && return 1; sleep 1
  done
  echo $$ > "$D/lock/pid"
}
# wait_ack: 0 = done (acknowledged, cancelled or idle for long), 1 = our turn again
wait_ack() {
  t0=$(now)
  while :; do
    { [ -e "$D/ACK" ] || [ -e "$D/CANCEL" ]; } && return 0
    [ $(( $(now) - t0 )) -ge "$IDLE" ] && return 0
    [ "$(phase)" = REVERT_FAIL ] && return 1
    h=$(cat "$D/lock/pid" 2>/dev/null)
    if [ -n "$h" ] && ! kill -0 "$h" 2>/dev/null && [ "$(phase)" = REVERTING ]; then log "lock holder $h died mid-revert: taking over"; rm -rf "$D/lock"; return 1; fi
    sleep 5
  done
}
start_dm() { setsid $SH "$0" dm "$1" tg-v2-deadman </dev/null >> "$D/dm.log" 2>&1 & }
top_up_dm() {
  k=$(dm_pids | wc -l | tr -d ' ')
  for d in A B; do [ "$k" -ge 2 ] && break; start_dm "$d"; sleep 1; k=$(dm_pids | wc -l | tr -d ' '); done
  sleep 2
}

dm() {
  dn=${1:-?}
  echo "$dn" > "$D/dm-$$.pid" 2>/dev/null
  log "deadman $dn pid $$ started"
  while :; do
    [ -d "$D" ] || { logger -t tg-v2-lease "deadman $dn: the lease directory is gone, exiting" 2>/dev/null; exit 0; }
    [ -e "$D/CANCEL" ] && { log "deadman $dn: cancelled"; exit 0; }
    [ -e "$D/ACK" ] && { log "deadman $dn: acknowledged"; exit 0; }
    if [ -f "$D/refresh" ]; then
      r=$(cat "$D/refresh" 2>/dev/null); rm -f "$D/refresh"
      case "$r" in ''|*[!0-9]*) ;;
        *) l=$((r + $(cat "$D/lease_secs" 2>/dev/null || echo 0))); m=$(cat "$D/max" 2>/dev/null || echo "$l")
           [ "$l" -gt "$m" ] && l=$m; w lease "$l";;
      esac
    fi
    n=$(now); lease=$(cat "$D/lease" 2>/dev/null || echo "$n")
    if [ "$n" -ge "$lease" ]; then
      if take_lock; then
        revert_now "deadman $dn"
        if grep -q '^VERDICT FAIL' "$D/verify.txt"; then
          if [ -e "$D/CANCEL" ]; then
            log "RESULT: FAIL under a cancel: $(grep '^VERDICT' "$D/verify.txt"): not rebooting"
            echo REVERT_FAIL > "$D/phase"
          else
            log "RESULT: FAIL: $(grep '^OURS\|^DIFF\|^VERDICT' "$D/verify.txt" | cut -c1-160 | tr '\n' ';') -- rebooting"
            echo REVERT_FAIL_REBOOT > "$D/phase"; sync; $REBOOT
            # Still here: the reboot command did not take the node down (refused, missing, or a drill).
            log "the reboot command returned without a reboot: retrying in 300 s unless acknowledged"
            i=0; while [ "$i" -lt 60 ] && [ ! -e "$D/ACK" ] && [ ! -e "$D/CANCEL" ] && [ -d "$D" ]; do sleep 2; i=$((i + 2)); done
            [ -d "$D" ] || exit 0
            echo REVERT_FAIL > "$D/phase"; w lease $(( $(now) + 300 )); rm -rf "$D/lock"; continue
          fi
        else
          log "RESULT: OK: reverted without a reboot: $(grep '^VERDICT' "$D/verify.txt")"
          echo REVERTED > "$D/phase"
        fi
        wait_ack; exit 0
      fi
      wait_ack && exit 0
      continue
    fi
    sleep 5
  done
}

status() {
  n=$(now)
  if [ ! -e "$D/armed" ]; then echo "phase: not armed"; echo "deadmen: $(dm_pids | tr '\n' ' ')"; return 0; fi
  echo "phase: $(phase)"
  echo "armed at uptime $(cat "$D/armed")s, now ${n}s: lease ends in $(( $(cat "$D/lease") - n ))s (moves to now+$(cat "$D/lease_secs")s on contact), cap in $(( $(cat "$D/max") - n ))s"
  echo "deadmen: $(dm_pids | tr '\n' ' ')"
  echo "payload processes: $(pay_pids | tr '\n' ' ')   payload dir: $([ -e "$P" ] && echo present || echo absent)   undo steps: $(ls "$D/undo" 2>/dev/null | wc -l | tr -d ' ')"
  echo "tables: $(nft list tables 2>/dev/null | awk '{print $1, $2, $3}' | tr '\n' ';')"
  if [ -s "$D/result" ]; then echo "--- result:"; cat "$D/result"; fi
  if [ "$(phase)" = REVERTED ] && [ ! -e "$D/ACK" ]; then touch "$D/ACK"; echo "(acknowledged: the deadmen exit now; the record stays until purge)"; fi
  return 0
}

case "$1" in
  arm)
    lease=${2:-1200}; max=${3:-3600}; gate="$4"
    for v in "$lease" "$max"; do case "$v" in ''|*[!0-9]*) die "arm LEASE MAX GATE: whole seconds expected";; esac; done
    [ "$lease" -ge 10 ] && [ "$max" -ge "$lease" ] || die "arm: 10 <= LEASE <= MAX expected"
    [ -n "$gate" ] || die "arm LEASE MAX GATE: the gateway address is required (the door check pings it)"
    [ ! -e "$D/armed" ] || die "already armed (phase $(phase)): revert or cancel, then purge"
    [ ! -e "$P" ] || die "$P exists: the node is not at its baseline"
    r=$(door "$gate"); [ "$r" -ge 2 ] || die "door check failed before arming ($r of 4 pings to $gate): arming here would make every later check ambiguous"
    mkdir -p "$D/undo" "$D/base"
    rm -f "$D/CANCEL" "$D/ACK" "$D/refresh" "$D/result" "$D/verify.txt" "$D/dm.log" "$D/log" "$D/payload-logs.tgz"; rm -rf "$D/lock"
    printf '%s/\n' "$P" > "$D/paypat"; printf '%s\n' tg-v2-deadman > "$D/dmpat"; echo "$gate" > "$D/gate"
    n=$(now); echo "$n" > "$D/armed"; w lease $((n + lease)); w max $((n + max)); w lease_secs "$lease"
    echo SETTING_UP > "$D/phase"; snap
    log "armed: lease ${lease}s on contact, cap ${max}s, gate $gate, payload dir $P"
    echo ARMED > "$D/phase"
    top_up_dm
    k=$(dm_pids | wc -l | tr -d ' ')
    [ "$k" -ge 2 ] || { echo "ARM FAILED: only $k of 2 deadmen alive" >&2; status; exit 1; }
    echo "armed: lease ${lease}s on contact, cap ${max}s from now, $k deadmen alive"; status
    ;;
  touch)
    need; [ "$(phase)" = ARMED ] || die "not ARMED (phase $(phase)): nothing to refresh"
    w refresh "$(now)"; echo "contact recorded at uptime $(now)s (lease $(cat "$D/lease_secs")s on contact, cap at uptime $(cat "$D/max")s)";;
  status) status;;
  add)
    need; [ "$(phase)" = ARMED ] || die "not ARMED (phase $(phase))"
    f=$(printf '%s/%04d-%s' "$D/undo" "$(( $(ls "$D/undo" | wc -l) + 1 ))" "$(printf '%s' "${2:-step}" | tr -c 'A-Za-z0-9._-' '_')")
    cat > "$f"; [ -s "$f" ] || { rm -f "$f"; die "empty undo step: pass the script on stdin"; }
    echo "registered undo step (run in reverse order at revert): $f";;
  revert)
    need
    case "$(phase)" in REVERTED) echo "already reverted"; status; exit 0;; REVERT_FAIL_REBOOT) die "a deadman is rebooting the node";; esac
    take_lock; rc=$?
    [ "$rc" = 0 ] || { [ "$rc" = 2 ] && { echo "a deadman reverted meanwhile"; status; exit 0; }; die "another revert is running (phase $(phase))"; }
    revert_now manual
    if grep -q '^VERDICT FAIL' "$D/verify.txt"; then
      echo REVERT_FAIL > "$D/phase"; w lease $(( $(now) + 300 )); rm -rf "$D/lock"; status
      echo "RESULT: FAIL by hand: 300 s until the deadmen retry and reboot the node if it still fails. Fix and run revert again, or cancel to leave it as it is."; exit 3
    fi
    echo REVERTED > "$D/phase"; rm -rf "$D/lock"; status;;
  cancel)
    need; touch "$D/CANCEL"
    i=0; while [ "$(dm_pids | wc -l | tr -d ' ')" -gt 0 ] && [ "$i" -lt 120 ]; do sleep 1; i=$((i + 1)); done
    for p in $(dm_pids); do kill -9 "$p" 2>/dev/null; done
    case "$(phase)" in REVERTED|REVERT_FAIL) ;; *) take_lock || die "cannot take the lock (phase $(phase))"; revert_now cancel;; esac
    echo CANCELLED > "$D/phase"; rm -rf "$D/lock"; status
    echo "deadmen stopped, payload reverted, nothing armed anymore (no automatic reboot): purge when done looking";;
  purge)
    need
    if [ -z "${2:-}" ]; then
      [ -z "$(pay_pids)" ] && [ ! -e "$P" ] || die "payload still present: revert first"
      case "$(phase)" in
        REVERTED|CANCELLED) grep -q '^VERDICT FAIL' "$D/verify.txt" 2>/dev/null && die "last revert failed: inspect with status, fix by hand, then purge force";;
        REVERT_FAIL) die "last revert failed: inspect with status, fix by hand, then purge force";;
        *) die "phase $(phase): revert or cancel first";;
      esac
    else echo "purge force: removing the record whatever it says"; fi
    # purging is itself the acknowledgement: deadmen exit on ACK, whatever is still alive is killed
    touch "$D/ACK"; i=0; while [ "$(dm_pids | wc -l | tr -d ' ')" -gt 0 ] && [ "$i" -lt 7 ]; do sleep 1; i=$((i + 1)); done
    for p in $(dm_pids); do kill -9 "$p" 2>/dev/null; done
    rm -rf "$D"; echo "purged: nothing of the lease left on the node";;
  rearm-dm)
    need
    case "$(phase)" in REVERTED|REVERT_FAIL|CANCELLED) echo "phase $(phase): no deadman needed";; *) log "rearm-dm (had: $(dm_pids | tr '\n' ' '))"; top_up_dm; echo "deadmen now: $(dm_pids | tr '\n' ' ')";; esac;;
  dm) need; dm "${2:-?}";;
  *) sed -n '2,/^D=/p' "$0" | sed '$d' >&2; exit 2;;
esac
