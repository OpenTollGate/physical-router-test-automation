#!/usr/bin/env bash
# Runs ON ai-legion. Tier T1 of the plan: the rust-v2 BUYER on the mesh-only WiFi node @@NODE_NAME@@, the
# GATEWAY on the bench portal @@PORTAL_NAME@@, both under a node lease (/tmp/opencode/tg-v2-hw-node.sh).
# The lease is the safety the owner asked for: "tests also on wifi connected devices and then a time at
# which they return back to their mesh state so that we dont get locked out". Every command to a router
# is a lease contact (refused unless the node is ARMED); when the contacts stop, each node puts itself
# back: payload processes killed, undo steps in reverse order, payload dir removed, a check against the
# state at arming. A node that still differs afterwards reboots itself: the node for real, the portal
# only in WOULD-REBOOT mode (shared mesh infrastructure; its door is the controller).
#
#   tg-v2-hw-t1.sh preflight   read-only: both nodes against their baselines, the rail files, the place
#   tg-v2-hw-t1.sh stage       lease the portal; origin + wire stations (tg-v2-hw-stations.sh); the gateway
#                              inside the lease's payload dir; with CLIENT_MODE=node (default) also lease
#                              the node and push the buyer (tg-v2-hw-nclctl.sh push)
#   tg-v2-hw-t1.sh status      both leases, the gateway, the buyer, the keepers
#   tg-v2-hw-t1.sh buyer-reset  ns mode only: the wire stand-in becomes a fresh device (its state dir is
#                              moved into the evidence; stage does it too, see buyer_reset)
#   tg-v2-hw-t1.sh teardown    evidence first; then each lease ends by itself (revert, record fetched,
#                              purge); then tg-v2-hw-teardown.sh --del-pkgs (packages, stations, read-back).
#                              The labgrid place is released by hand after the read-back.
#
# The gateway files are those of tg-v2-hw-stage.sh (router half) with two differences, both forced by the
# lease: they travel through lease contacts, and the daemon logs go to /tmp/tg-v2/log/ (the only
# directory the lease keeps when it removes the payload: payload-logs.tgz). T0's deadman.sh is not
# staged: the lease's two deadmen replace it.
# Env: NODE (@@NODE@@), GW (@@GW@@), CLIENT_MODE (node|ns), LEASE (1200), MAX (3600),
#      KEEP (keeper interval s, 300), NODE_REBOOT (1: the node may reboot itself after a failed revert;
#      0: WOULD-REBOOT), INSTANCE (prta-hw0), EVIDENCE (default evidence/t1/run-MMDD-HHMM), ARM (a variant's
#      directory), TD (the teardown script; a stand-in in the rehearsal), DEADMAN_SECS (what stations.sh
#      gets for its host deadman; the 8-hour runner sets it).
set -u
SELF=$(readlink -f "${BASH_SOURCE[0]}")
NODE="${NODE:-@@NODE@@}"
GW="${GW:-@@GW@@}"
MODE="${CLIENT_MODE:-node}"          # node: the buyer on the WiFi node; ns: T0's wire buyer as its stand-in
LEASE="${LEASE:-1200}"; MAX="${MAX:-3600}"; KEEP="${KEEP:-300}"; NODE_REBOOT="${NODE_REBOOT:-1}"
INSTANCE="${INSTANCE:-prta-hw0}"
R="${TG_HW_HOME:-/tmp/opencode}"   # TG_HW_HOME: the rehearsal keeps its files under another directory
W=$R/tg-v2-hw-node.sh; NC=$R/tg-v2-hw-nclctl.sh; CC=$R/tg-v2-hw-clctl.sh; G=$R/tg-v2-hw-gwctl.sh
S=$R/tg-v2-hw-stations.sh
TD="${TD:-$R/tg-v2-hw-teardown.sh}"   # the rehearsal swaps in a stand-in (its packages step is the portal's)
ARM="${ARM:-$R/tg-v2-hw/bin-arm}"   # a variant's directory (bin-arm-v1 … -v5) stages that build
E=$R/tg-v2-hw/evidence/t1
CURRENT=$E/CURRENT
EV="${EVIDENCE:-}"
CONTROLLER="${CONTROLLER:-@@CONTROLLER@@}"   # the portal's door: the lease pings it
KH=$R/tg-v2-hw/known_hosts_mesh
OPT=(-o ConnectTimeout=8 -o BatchMode=yes -o StrictHostKeyChecking=accept-new -o "UserKnownHostsFile=$KH" -o LogLevel=ERROR)
GWKEY=@@GWKEY@@
export LG_COORDINATOR=@@COORD@@
PLACE="${PLACE:-ap-lan2}"
FP_PORTAL="${FP_PORTAL:-@@FP_PORTAL@@}"
FP_NODE="${FP_NODE:-@@FP_NODE@@}"

say() { echo "$(date +%T) $*"; }
die() { say "$*" >&2; exit 1; }
gw() { TGN_TO="${TGN_TO:-120}" bash "$W" "$GW" "$@"; }      # a lease contact on the portal
nd() { TGN_TO="${TGN_TO:-150}" bash "$W" "$NODE" "$@"; }     # a lease contact on the node
ncl() { NODE="$NODE" GW="$GW" bash "$NC" "$@"; }
psyn() { timeout "${T:-30}" ssh "${OPT[@]}" "root@$1" "$2" </dev/null 2>&1; }            # read-only, no lease yet
pfile() { timeout "${T:-90}" ssh "${OPT[@]}" "root@$1" 'sh -s' < "$2" 2>&1; }            # a read-only probe script
phase_of() { local p; p=$(bash "$W" "$1" status 2>/dev/null | awk '/^phase:/{print $2; exit}'); echo "${p:-none}"; }   # none: no lease script on the node
which_node() { [ "$1" = "$GW" ] && echo portal || echo node; }
keeper_tag() { [ "$1" = "$GW" ] && echo t1 || echo t1node; }

# The portal payload, generated here and sent file by file through a lease contact (md5 read back).
gateway_files() {
  mkdir -p "$1"
  cat > "$1/tollgate.yaml" <<EOF
instance: "$INSTANCE"
identity:
  secret_key: "$GWKEY"
merchant:
  socket: "/tmp/tg-v2/run/merchantd.sock"
mint:
  url: "http://$GW:3338"
  local: "http://127.0.0.1:3337"
  unit: "byte"
vouchers:
  accepted_mints:
    - "http://$GW:3338"
access:
  minimum_flow:
    enabled: true
    bytes_per_second: 4096
grants:
  from_payer_weight: 0
  window_range_ms: [200, 30000]
  min_topup_gap_ms: 200
enforcer:
  kind: ip
  interface: br-lan
network:
  listen: "0.0.0.0:4747"
control_socket: "/tmp/tg-v2/run/control.sock"
EOF
  cat > "$1/mint.yaml" <<EOF
unit: "byte"
url: "http://$GW:3338"
seed_file: "/tmp/tg-v2/state/mint.seed"
file: "/tmp/tg-v2/state/mint.sqlite"
public:
  listen: "0.0.0.0:3338"
private:
  listen: "127.0.0.1:3337"
auto_accept: true
issue_quotes_per_minute: 60
EOF
  cat > "$1/merchant.yaml" <<EOF
listen: "127.0.0.1:3340"
socket: "/tmp/tg-v2/run/merchantd.sock"
control: "/tmp/tg-v2/state/merchantd-control.sock"
mint:
  url: "http://$GW:3338"
  private: "http://127.0.0.1:3337"
  unit: "byte"
accepts:
  - mint: "http://$GW:3338"
    unit: "byte"
wallet:
  file: "/tmp/tg-v2/state/wallet.sqlite"
  seed_file: "/tmp/tg-v2/state/wallet.seed"
  mint: "http://$GW:3338"
  unit: "byte"
EOF
  # BusyBox has no curl, no fractional sleep: the mint probe is uclient-fetch with a 3 s timeout and
  # every wait is a 1 s poll. The ARM core is slower than the vlab's, so the budgets are wider.
  cat > "$1/start.sh" <<'EOF'
#!/bin/sh
# Start the three daemons in dependency order, like packaging/ init script. Logs under /tmp/tg-v2/log:
# the lease keeps that directory when it removes the payload.
cd /tmp/tg-v2 || exit 1
export RUST_LOG="${RUST_LOG:-info}"
pids() {
  for d in /proc/[0-9]*; do
    e=$(readlink "$d/exe" 2>/dev/null) || continue
    case "$e" in /tmp/tg-v2/*) printf '%s ' "${d#/proc/}" ;; esac
  done
}
mkdir -p /tmp/tg-v2/log
rm -f /tmp/tg-v2/run/control.sock /tmp/tg-v2/run/merchantd.sock
./mintd -c /tmp/tg-v2/mint.yaml --control-socket /tmp/tg-v2/run/mintd.sock >/tmp/tg-v2/log/mintd.log 2>&1 &
i=0
while [ $i -lt 45 ]; do
  wget -q -T 3 -O /dev/null http://127.0.0.1:3337/v1/keysets 2>/dev/null && break
  sleep 1; i=$((i+1))
done
echo "mintd ready after ${i}s"
./merchantd -c /tmp/tg-v2/merchant.yaml >/tmp/tg-v2/log/merchantd.log 2>&1 &
i=0
while [ $i -lt 30 ]; do
  [ -S /tmp/tg-v2/run/merchantd.sock ] && break
  sleep 1; i=$((i+1))
done
./tollgated -c /tmp/tg-v2/tollgate.yaml >/tmp/tg-v2/log/tollgated.log 2>&1 &
i=0
while [ $i -lt 45 ]; do
  [ -S /tmp/tg-v2/run/control.sock ] && break
  sleep 1; i=$((i+1))
done
echo "started pids: $(pids)"
EOF
  cat > "$1/stop.sh" <<'EOF'
#!/bin/sh
# Kill only processes whose executable lives under /tmp/tg-v2, in reverse dependency order.
# Never by name pattern: `pgrep -f /tmp/tg-v2/` matches this shell too. SIGTERM lets each
# daemon exit cleanly (the enforcer drops its nftables table and tc root qdisc on a clean exit);
# the last two lines are the same backstop the packaging init script's stop_service() applies.
for p in tollgated merchantd mintd; do
  for d in /proc/[0-9]*; do
    [ "$(readlink "$d/exe" 2>/dev/null)" = "/tmp/tg-v2/$p" ] && kill "${d#/proc/}" 2>/dev/null
  done
done
i=0
while [ $i -lt 20 ]; do
  n=0
  for d in /proc/[0-9]*; do
    exe=$(readlink "$d/exe" 2>/dev/null) || continue
    case "$exe" in /tmp/tg-v2/*) n=$((n+1)) ;; esac
  done
  [ "$n" -eq 0 ] && break; sleep 1; i=$((i+1))
done
nft delete table inet tollgate 2>/dev/null
tc qdisc del dev br-lan root 2>/dev/null
echo "stopped; remaining: $n"
EOF
}

# The wire stand-in must be a fresh device for every run. The gateway's mint state is born with the run
# (a new keyset under the same mint URL), and a wallet that still holds the previous run's keyset for that
# URL fails every funding with "Unknown Keyset" and retries with backoff, forever (dry-run 1, 2026-12-15:
# 23 failed checks, all on that). The old state is kept as evidence under the path given.
buyer_reset() {
  local B="$R/tg-v2-hw/buyer" keep="${1:-}"
  "$CC" stop >/dev/null 2>&1
  rm -f "$B"/run/*.log
  if [ -d "$B/state" ]; then
    if [ -n "$keep" ] && [ -d "$(dirname "$keep")" ]; then rm -rf "$keep"; mv "$B/state" "$keep"; else rm -rf "$B/state"; fi
  fi
  mkdir -p "$B/state"
  echo "wire buyer state reset (old state: ${keep:-discarded}); files now: $(find "$B/state" -mindepth 1 -maxdepth 1 | wc -l)"
}

stage_portal() {
  local want got f lm rm_ out
  # 1. the lease first: arming refuses while /tmp/tg-v2 exists, and from here on every change is a contact.
  out=$(gw arm-drill "$LEASE" "$MAX" "$CONTROLLER") || die "portal: arm-drill failed: $out"
  say "portal: $(head -1 <<<"$out")"
  # 2. what the stations change on the portal (route + send_redirects), saved ON the portal for the undo step.
  # shellcheck disable=SC2016   # the $(…) is the portal's, inside the single quotes that carry it there
  out=$(gw run 'printf "all=%s br-lan=%s\n" "$(sysctl -n net.ipv4.conf.all.send_redirects)" "$(sysctl -n net.ipv4.conf.br-lan.send_redirects)" > /tmp/tg-v2-lease/t1-redirects.base && cat /tmp/tg-v2-lease/t1-redirects.base') || die "portal: redirect baseline: $out"
  say "portal: send_redirects before: $out"
  gw add stations <<'EOF' || die "portal: undo step stations not registered"
ip route del 192.0.2.10/32 2>/dev/null
if [ -f /tmp/tg-v2-lease/t1-redirects.base ]; then
  read a b < /tmp/tg-v2-lease/t1-redirects.base
  sysctl -w net.ipv4.conf.all.send_redirects="${a#all=}" net.ipv4.conf.br-lan.send_redirects="${b#br-lan=}" >/dev/null 2>&1
fi
exit 0
EOF
  # 3. the packages the gateway needs (HTB + its kernel modules, socat for the control socket). They
  #    live in the overlay until teardown's --del-pkgs; a reboot does not remove them, the teardown does.
  out=$(TGN_TO=300 gw run 'apk add tc-full kmod-sched-core socat 2>&1 | tail -6; echo "tc: $(command -v tc) socat: $(command -v socat)"; command -v tc >/dev/null && command -v socat >/dev/null || { echo "PACKAGES MISSING"; exit 9; }; for m in sch_htb sch_fq_codel sch_ingress cls_u32 act_gact; do grep -q "^$m " /proc/modules || modprobe "$m" 2>/dev/null; done; echo "sched modules loaded: $(grep -cE "^(sch_|cls_|act_)" /proc/modules)"') || die "portal: apk add failed: $out"
  say "portal: $(tr '\n' ' ' <<<"$out")"
  # 4. the undo steps, BEFORE what they undo (they run in reverse order: gateway, state, stations).
  gw add gateway <<'EOF' || die "portal: undo step gateway not registered"
/tmp/tg-v2/stop.sh
nft delete table inet tollgate 2>/dev/null
tc qdisc del dev br-lan root 2>/dev/null
exit 0
EOF
  gw add state <<EOF || die "portal: undo step state not registered"
rm -f /var/lib/tollgate/budgets-*.json; rmdir /var/lib/tollgate 2>/dev/null
rm -rf "/run/tollgate-$INSTANCE"
exit 0
EOF
  # 5. the stations (origin and the wire stand-in on this host; on the portal the /32 route and
  #    send_redirects 0/0 for br-lan, through the open door).
  out=$("$S" up 2>&1) || die "stations up failed: $out"
  say "stations: $(tail -1 <<<"$out")"
  # 6. the gateway payload.
  want=$(cd "$ARM" && sha256sum tollgated mintd merchantd)
  got=$(tar czf - -C "$ARM" tollgated mintd merchantd | TGN_TO=900 gw run 'mkdir -p /tmp/tg-v2/state /tmp/tg-v2/run /tmp/tg-v2/log && tar xzf - -C /tmp/tg-v2 && chmod +x /tmp/tg-v2/tollgated /tmp/tg-v2/mintd /tmp/tg-v2/merchantd && cd /tmp/tg-v2 && sha256sum tollgated mintd merchantd') || die "portal: gateway binaries not pushed: $got"
  [ "$got" = "$want" ] || die "portal: the binaries' read-back differs: got [$got] want [$want]"
  say "portal: gateway binaries pushed (sha256 read back): $(cut -c1-12 <<<"$want" | tr '\n' ' ')"
  gateway_files "$EV/portal"
  for f in tollgate.yaml mint.yaml merchant.yaml start.sh stop.sh; do
    lm=$(md5sum "$EV/portal/$f" | cut -d' ' -f1)
    rm_=$(gw run "cat > /tmp/tg-v2/$f && md5sum /tmp/tg-v2/$f" < "$EV/portal/$f" | cut -d' ' -f1) || die "portal: $f not written"
    [ "$rm_" = "$lm" ] || die "portal: $f read back differently ($rm_ vs $lm)"
  done
  out=$(gw run 'chmod +x /tmp/tg-v2/start.sh /tmp/tg-v2/stop.sh && sh -n /tmp/tg-v2/start.sh && sh -n /tmp/tg-v2/stop.sh && ls /tmp/tg-v2 | tr "\n" " "; echo; echo "undo steps: $(ls /tmp/tg-v2-lease/undo | tr "\n" " ")"') || die "portal: payload check failed: $out"
  say "portal: payload: $(tr '\n' ' ' <<<"$out")"
  # 7. the gateway, then the keeper that keeps the lease alive while this lane works.
  out=$(TGN_TO=200 gw run '/tmp/tg-v2/start.sh 2>&1') || die "portal: the gateway did not start: $out"
  say "portal: $(tr '\n' ' ' <<<"$out")"
  say "portal: $(gw keeper start t1 "$KEEP")"
}

stage_node() {
  local out
  # The node for real (NODE_REBOOT=1): a node that still differs after its own revert reboots itself.
  if [ "$NODE_REBOOT" = 1 ]; then out=$(nd arm "$LEASE" "$MAX" "$GW") || die "node: arm failed: $out"
  else out=$(nd arm-drill "$LEASE" "$MAX" "$GW") || die "node: arm-drill failed: $out"; fi
  say "node: $(head -1 <<<"$out")"
  out=$(ncl push 2>&1) || die "node: buyer push failed: $out"
  say "node: $(tr '\n' ' ' <<<"$out" | cut -c1-400)"
  say "node: $(nd keeper start t1node "$KEEP")"
}

preflight() {
  EV="${EVIDENCE:-$E/run-$(date +%m%d-%H%M)-preflight}"; mkdir -p "$EV"
  local ok=0 bad=0 s rc
  ck() { if [ "$2" = "$3" ]; then say "PASS $1 [$3]"; ok=$((ok+1)); else say "FAIL $1: expected [$2] got [$3]"; bad=$((bad+1)); fi; }
  has() { if [ -n "$3" ] && grep -q -- "$2" <<<"$3"; then say "PASS $1"; ok=$((ok+1)); else say "FAIL $1: [$2] not found in: $(head -c 300 <<<"$3" | tr '\n' '|')"; bad=$((bad+1)); fi; }
  for f in "$W" "$NC" "$CC" "$G" "$S" "$TD" "$R/tg-v2-hw-lease-node.sh" "$R/probes/hw-preflight-router.sh" "$R/probes/hw-preflight-meshnode.sh"; do
    [ -s "$f" ] && say "PASS rail file $f ($(md5sum "$f" | cut -c1-12))" || { say "FAIL rail file missing: $f"; bad=$((bad+1)); }
  done
  for f in "$NC" "$0" "$R/tg-v2-hw-t1-checks.sh"; do [ -s "$f" ] && { bash -n "$f" && say "PASS syntax $f" || { say "FAIL syntax $f"; bad=$((bad+1)); }; }; done
  say "arm binaries: $(cd "$ARM" && sha256sum tollgated mintd merchantd | cut -c1-12 | tr '\n' ' ')"
  s=$(labgrid-client who 2>/dev/null | grep " $PLACE "); ck "the place is held (labgrid $PLACE)" 1 "$([ -n "$s" ] && echo 1 || echo 0)"; say "  $s"
  s=$(ip -br addr show @@HOSTLEG@@ 2>&1); has "controller leg @@HOSTLEG@@ has the gate address" "$CONTROLLER" "$s"
  ck "no tg-v2 namespace before the run" "" "$(ip netns list | grep -E '^tg-v2' | tr '\n' ' ')"
  ck "no keeper unit before the run" "" "$(systemctl list-units --all --no-legend 'tg-v2-lease-keeper-*' 2>/dev/null)"
  # The portal, read-only. The probe's exit status is that of its last ls (1 here: no /usr/bin/timeout),
  # so the proof that it ran is its last section.
  s=$(pfile "$GW" "$R/probes/hw-preflight-router.sh"); { echo "$s"; } > "$EV/portal-preflight.txt"
  has "portal: preflight ran to its last section" "== busybox applets of interest" "$s"
  if grep -q -- "$FP_PORTAL  -" <<<"$s"; then say "PASS portal: config fingerprint $FP_PORTAL"; ok=$((ok+1))
  else
    # /etc/config/socat belongs to the socat package that stage installs (teardown --del-pkgs removes it).
    f=$(psyn "$GW" 'md5sum /etc/config/* 2>/dev/null | grep -v " /etc/config/socat$" | md5sum'); n=$(psyn "$GW" 'apk list --installed 2>/dev/null | grep -c "^socat-"')
    if [ "${f%% *}" = "$FP_PORTAL" ] && [ "$n" = 1 ]; then say "PASS portal: config fingerprint $FP_PORTAL without /etc/config/socat (the socat package of a previous stage is still installed)"; ok=$((ok+1))
    else say "FAIL portal: config fingerprint: expected [$FP_PORTAL  -] got [$(grep -A1 'config fingerprint' <<<"$s" | tail -1 | tr '\n' ' ')]"; bad=$((bad+1)); fi
  fi
  has "portal: nft table fw4" "table inet fw4" "$s"; has "portal: nft table mesh11s" "table bridge mesh11s" "$s"
  grep -q "tg_v2\|table inet tollgate" <<<"$s" && { say "FAIL portal: a table of ours or a tollgate table is listed"; bad=$((bad+1)); } || say "PASS portal: no table of ours"
  s=$(psyn "$GW" 'ls -d /tmp/tg-v2* 2>/dev/null; ip -o link | grep -o "tg-[a-z0-9-]*"; echo end')
  ck "portal: nothing of ours in /tmp or in links" "end" "$(tr '\n' ' ' <<<"$s" | sed 's/ *end *$/end/')"
  # Without tc-full (the state after a teardown) the portal's tc is only a busybox symlink: ip link names the root qdisc.
  s=$(psyn "$GW" 'ip -o link show br-lan | grep -o "qdisc [a-zA-Z_]*"'); ck "portal: br-lan root qdisc" "qdisc noqueue" "$s"
  s=$(psyn "$GW" 'echo "all=$(sysctl -n net.ipv4.conf.all.send_redirects) br-lan=$(sysctl -n net.ipv4.conf.br-lan.send_redirects)"'); has "portal: send_redirects 1/1" "all=1 br-lan=1" "$s"
  ck "portal: no origin route" "" "$(psyn "$GW" 'ip -4 route show 192.0.2.10 2>/dev/null')"
  say "  portal: packages of T0 installed: $(psyn "$GW" 'apk list --installed 2>/dev/null | grep -cE "^(tc-full|kmod-sched-core|socat)-"') (0 = as after T0's teardown; stage installs them)"
  if [ "$MODE" = node ]; then
    s=$(pfile "$NODE" "$R/probes/hw-preflight-meshnode.sh"); rc=$?; { echo "$s"; } > "$EV/node-preflight.txt"
    [ $rc -eq 0 ] && say "PASS node: reachable by ssh (probe rc 0)" || { say "FAIL node: not reachable by ssh (rc $rc): $(head -c 300 <<<"$s" | tr '\n' '|')"; bad=$((bad+1)); }
    has "node: config fingerprint $FP_NODE" "$FP_NODE" "$s"
    s=$(psyn "$NODE" 'echo "up $(cut -d. -f1 /proc/uptime)s load $(cut -d" " -f1-3 /proc/loadavg) mem $(grep MemAvailable /proc/meminfo | tr -s " ")"; echo "route to portal: $(ip -4 route get @@GW@@ 2>&1 | head -1)"; echo "route to origin: $(ip -4 route get 192.0.2.10 2>&1 | head -1)"; echo "default: $(ip -4 route show default)"; echo "br-lan: $(ip -4 -br addr show br-lan 2>&1 | tr -s " ")"; echo "ours: $(ls -d /tmp/tg-v2* 2>/dev/null | tr "\n" " ")none-if-empty"; echo "accept_redirects(all)=$(sysctl -n net.ipv4.conf.all.accept_redirects) (br-lan)=$(sysctl -n net.ipv4.conf.br-lan.accept_redirects) ip_forward=$(sysctl -n net.ipv4.ip_forward)"; for a in setsid wget flock nc tr mkfifo wc head sha256sum readlink jsonfilter ip ping netstat; do command -v $a >/dev/null 2>&1 || echo "MISSING applet: $a"; done; echo "tr NUL: $(printf "a\0b\0c" | tr "\0" "\n" | wc -l)"; echo "probe done"')
    { echo "$s"; } > "$EV/node-facts.txt"
    say "  node: $(tr '\n' ';' <<<"$s" | cut -c1-700)"
    has "node: probe ran to the end" "probe done" "$s"; has "node: nothing of ours" "ours: none-if-empty" "$s"
    grep -q "MISSING applet" <<<"$s" && { say "FAIL node: $(grep 'MISSING applet' <<<"$s" | tr '\n' ' ')"; bad=$((bad+1)); } || say "PASS node: every applet the buyer scripts use is there"
    has "node: tr reads NUL (2)" "tr NUL: 2" "$s"
    has "node: its way out is the portal" "via @@GW@@" "$s"
  else
    say "NOTE node skipped: CLIENT_MODE=ns (the wire buyer is the stand-in)"
  fi
  say "== preflight: $ok passed, $bad failed; evidence $EV"
  [ "$bad" = 0 ]
}

case "${1:-}" in
  preflight) preflight ;;
  stage)
    # the run may sit elsewhere (the 8-hour session's evidence): its mark still lives in $E
    EV="${EVIDENCE:-$E/run-$(date +%m%d-%H%M)}"; mkdir -p "$EV" "$E"; echo "$EV" > "$CURRENT"
    [ "$(phase_of "$GW")" = none ] || die "portal: a lease is already there (phase $(phase_of "$GW")): teardown first"
    [ "$MODE" = node ] && { [ "$(phase_of "$NODE")" = none ] || die "node: a lease is already there (phase $(phase_of "$NODE"))"; }
    [ "$MODE" = node ] || { out=$(buyer_reset "$EV/buyer-state-before"); echo "$out" >> "$EV/stage-portal.log"; say "portal: $out"; }
    stage_portal 2>&1 | tee -a "$EV/stage-portal.log"
    [ "${PIPESTATUS[0]}" = 0 ] || die "portal staging failed (see $EV/stage-portal.log); run: $0 teardown"
    if [ "$MODE" = node ]; then
      stage_node 2>&1 | tee "$EV/stage-node.log"; [ "${PIPESTATUS[0]}" = 0 ] || die "node staging failed (the portal stays leased; run: $0 teardown)"
    fi
    "$SELF" status 2>&1 | tee "$EV/stage-status.txt"
    ;;
  status)
    [ -n "$EV" ] || EV=$(cat "$CURRENT" 2>/dev/null); [ -n "$EV" ] && [ -d "$EV" ] || die "no run in progress (no $CURRENT): stage first, or set EVIDENCE"
    say "-- portal lease:";    gw status 2>&1 | sed 's/^/   /'
    say "-- portal keeper:";   bash "$W" "$GW" keeper status t1 2>&1 | head -1 | sed 's/^/   /'
    say "-- gateway:";         "$G" status 2>&1 | sed 's/^/   /'
    say "-- gateway peer:";    for f in access phase shaped_rate reserved_rate budget_expires_in_ms from_payer to_payer; do printf '   %s=%s\n' "$f" "$("$G" peer "$f" 2>/dev/null)"; done
    if [ "$MODE" = node ]; then
      say "-- node lease:";    nd status 2>&1 | sed 's/^/   /'
      say "-- node keeper:";   bash "$W" "$NODE" keeper status t1node 2>&1 | head -1 | sed 's/^/   /'
      say "-- buyer on the node:"; ncl status 2>&1 | sed 's/^/   /'
    else
      say "-- wire buyer (stand-in):"; "$CC" status 2>&1 | sed 's/^/   /'
    fi
    say "-- stations:"; "$S" status 2>&1 | sed 's/^/   /'
    ;;
  buyer-reset)
    [ "$MODE" = ns ] || die "buyer-reset: only the wire stand-in (CLIENT_MODE=ns) keeps its state on this host"
    [ -n "$EV" ] || EV=$(cat "$CURRENT" 2>/dev/null)
    keep=""; [ -n "$EV" ] && [ -d "$EV" ] && keep="$EV/buyer-state-reset-$(date +%H%M%S)"
    say "$(buyer_reset "$keep")"
    ;;
  teardown)
    [ -n "$EV" ] || EV=$(cat "$CURRENT" 2>/dev/null); [ -n "$EV" ] && [ -d "$EV" ] || die "no run in progress (no $CURRENT): stage first, or set EVIDENCE"
    back() {  # back NODE: the lease ends the way it would without us; the record is fetched after
      local n=$1 i ph w; w=$(which_node "$n")
      bash "$W" "$n" keeper stop "$(keeper_tag "$n")" 2>&1 | sed 's/^/   /'
      bash "$W" "$n" revert > "$EV/$w-revert.txt" 2>&1
      for i in $(seq 1 24); do ph=$(phase_of "$n"); case "$ph" in REVERTED|REVERT_FAIL*|CANCELLED) break;; esac; sleep 5; done
      bash "$W" "$n" fetch "$EV/$w-lease" 2>&1 | sed 's/^/   /'
      say "   $w: $(grep -h '^VERDICT\|^OURS\|^DIFF\|^WARN' "$EV/$w-lease/verify.txt" 2>/dev/null | cut -c1-200 | tr '\n' ';')"
      bash "$W" "$n" purge 2>&1 | sed 's/^/   /'
    }
    say "== 1. evidence"
    gw status > "$EV/portal-lease-status-before.txt" 2>&1
    for c in status nft tc counters budgets; do "$G" "$c" > "$EV/gateway-$c.txt" 2>&1; done; "$G" logs 600 > "$EV/gateway-logs.txt" 2>&1
    if [ "$MODE" = node ]; then
      nd status > "$EV/node-lease-status-before.txt" 2>&1
      ncl status > "$EV/node-status.txt" 2>&1; ncl logs 400 > "$EV/node-logs.txt" 2>&1
      ncl stop > "$EV/node-stop.txt" 2>&1; say "   node buyer: $(tr '\n' ' ' < "$EV/node-stop.txt" | cut -c1-200)"
    else
      "$CC" status > "$EV/buyer-status.txt" 2>&1; "$CC" logs 200 > "$EV/buyer-logs.txt" 2>&1
      "$CC" stop > "$EV/buyer-stop.txt" 2>&1; say "   wire buyer: $(tail -1 "$EV/buyer-stop.txt")"
    fi
    say "== 2. the leases end by themselves (revert), records fetched, purged"
    [ "$MODE" = node ] && back "$NODE"
    back "$GW"
    say "== 3. packages, stations, read-back (tg-v2-hw-teardown.sh --del-pkgs; the place stays held)"
    "$TD" --del-pkgs 2>&1 | tee "$EV/teardown.log"; tdrc=${PIPESTATUS[0]}
    [ "$tdrc" = 0 ] || say "FAIL teardown: the teardown script ended with exit $tdrc (see $EV/teardown.log)"
    say "== teardown done; evidence $EV. Release the place by hand after reading the read-back: labgrid-client -p $PLACE release"
    ;;
  *)
    sed -n '2,/^set -u/p' "$0" | sed '$d'; exit 2 ;;
esac
