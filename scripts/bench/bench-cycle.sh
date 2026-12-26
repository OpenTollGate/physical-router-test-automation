#!/usr/bin/env bash
# bench-cycle.sh — one OpenWrt bench run for the TollGate trust pipeline.
#
#   acquire the bench lock
#     -> (optional) clean flash of a lane image
#     -> install the package under test
#     -> smoke: module running + portal answering
#     -> radios OFF            <- GUARANTEED by a trap (EXIT/INT/TERM)
#
# The radios-off teardown runs on EVERY exit path, so a failed, killed or
# Ctrl-C'd run still leaves the APs down (neighbours cannot wander in).
#
# Usage:
#   bench-cycle.sh --router IP --lane 24/ipk|25/apk|otg \
#       [--image FILE] [--pkg FILE] [--no-flash] [--confirm WIPE] \
#       [--static-ip IP] [--lock FILE] [--result FILE]
#
# Env:  TOLLGATE_LUCI_PASSWORD  (default: benchpw2026)
#       BENCH_SSH_OPTS          (extra ssh opts)
#
# Exit: 0 ok; 2 usage (also: an image below the minimum OpenWrt 25.12.7 — refused
#      before anything is written); 3 lock busy; 10 flash; 20 install; 30 smoke.
set -uo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"

# The minimum supported OpenWrt (owner ruling 2026-12-25): the shared shell gate.
# shellcheck source=../lib/openwrt-minimum.sh
. "$HERE/../lib/openwrt-minimum.sh"
PW="${TOLLGATE_LUCI_PASSWORD:-benchpw2026}"
SSH_OPTS=(-o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null
          -o ConnectTimeout=10 -o PreferredAuthentications=password
          -o PubkeyAuthentication=no
          # The package re-addresses the box mid-install; drop a dead
          # connection fast instead of hanging on TCP.
          -o ServerAliveInterval=10 -o ServerAliveCountMax=3)
[ -n "${BENCH_SSH_OPTS:-}" ] && SSH_OPTS+=($BENCH_SSH_OPTS)

ROUTER=""; LANE=""; IMAGE=""; PKG=""; NO_FLASH=0; CONFIRM=""
LOCK="$HOME/.hermes/state/bench.lock"; RESULT=""; STATIC_IP=""; GATEWAY_IFACE="${BENCH_GATEWAY_IFACE:-}"

usage() { sed -n '2,30p' "$0" | sed 's/^# \{0,1\}//'; exit 2; }

while [ $# -gt 0 ]; do
  case "$1" in
    --router) ROUTER="$2"; shift 2 ;;
    --lane)   LANE="$2";   shift 2 ;;
    --image)  IMAGE="$2";  shift 2 ;;
    --pkg)    PKG="$2";    shift 2 ;;
    --lock)   LOCK="$2";   shift 2 ;;
    --result) RESULT="$2"; shift 2 ;;
    --static-ip) STATIC_IP="$2"; shift 2 ;;
    --gateway-iface) GATEWAY_IFACE="$2"; shift 2 ;;
    --no-flash) NO_FLASH=1; shift ;;
    --confirm) CONFIRM="$2"; shift 2 ;;
    -h|--help) usage ;;
    *) echo "unknown arg: $1" >&2; usage ;;
  esac
done

[ -n "$ROUTER" ] && [ -n "$LANE" ] || usage
case "$LANE" in 24/ipk|25/apk|otg) ;; *) echo "bad --lane: $LANE" >&2; exit 2 ;; esac

# ── 0. the minimum supported OpenWrt ────────────────────────────────────────
# The image is judged by its name before anything else happens here — no lock,
# no teardown trap, nothing sent to the router: a refused flash leaves the box
# exactly as it is. PRTA_ALLOW_UNSUPPORTED_OPENWRT=1 is the deliberate exception
# (scripts/lib/openwrt-minimum.sh warns, and the flash proceeds).
if [ "$NO_FLASH" = 0 ] && [ -n "$IMAGE" ]; then
  require_supported_image "$IMAGE" || { echo "[bench] REFUSED: nothing was flashed, nothing was written to $ROUTER" >&2; exit 2; }
fi
# A destructive flash requires an explicit acknowledgement.
if [ "$NO_FLASH" = 0 ] && [ -n "$IMAGE" ] && [ "$CONFIRM" != "WIPE" ]; then
  echo "refusing: a clean flash wipes config; pass --confirm WIPE" >&2; exit 2
fi

mkdir -p "$(dirname "$LOCK")" "$(dirname "${RESULT:-/dev/null}")" 2>/dev/null || true

log() { printf '[bench] %s\n' "$*" >&2; }
ssh_r() { SSHPASS="$PW" sshpass -e ssh "${SSH_OPTS[@]}" "root@$ROUTER" "$1"; }
scp_r() { SSHPASS="$PW" sshpass -e scp -O "${SSH_OPTS[@]}" "$1" "root@$ROUTER:$2"; }

cleanup() {
  local rc=$?
  log "teardown: radios OFF (rc=$rc)"
  # Never fail the teardown; retry once, log if it cannot reach the box.
  "$HERE/radios-off.sh" "$ROUTER" >/dev/null 2>&1 || \
    { log "WARN: could not reach $ROUTER for radios-off (will re-assert)"; sleep 2
      "$HERE/radios-off.sh" "$ROUTER" >/dev/null 2>&1 || \
      log "WARN: radios-off FAILED for $ROUTER"; }
  exit "$rc"
}
trap cleanup EXIT INT TERM

wait_ssh() {
  local i
  for i in $(seq 1 60); do
    ssh_r 'echo up' 2>/dev/null | grep -q up && return 0
    sleep 5
  done
  return 1
}

# ── run under the shared bench lock ─────────────────────────────────────────
exec 9>"$LOCK"
if ! flock -n 9; then echo "[bench] another run holds $LOCK" >&2; exit 3; fi
echo "bench-cycle lane=$LANE router=$ROUTER pid=$$ started=$(date -u +%FT%TZ)" >&9 2>/dev/null || true

json() { printf '{"lane":"%s","router":"%s","flash":"%s","install":"%s","smoke":"%s","rc":%s}\n' \
  "$LANE" "$ROUTER" "$1" "$2" "$3" "$4"; }

FLASH=skipped; INSTALL=skipped; SMOKE=skipped

# ── 1. clean flash ──────────────────────────────────────────────────────────
if [ "$NO_FLASH" = 0 ] && [ -n "$IMAGE" ]; then
  log "flashing $IMAGE (sysupgrade -n)"
  scp_r "$IMAGE" /tmp/fw.bin || { json failed skipped skipped 10; exit 10; }
  ssh_r "sysupgrade -n /tmp/fw.bin" >/dev/null 2>&1 || true
  sleep 20
  # A bench image bakes the LAN IP, so the box comes back at --static-ip.
  [ -n "$STATIC_IP" ] && ROUTER="$STATIC_IP"
  wait_ssh || { log "router did not come back after flash"; json done skipped skipped 10; exit 10; }
  FLASH=ok
fi

# ── 2. install package ──────────────────────────────────────────────────────
if [ -n "$PKG" ]; then
  log "installing $PKG"
  scp_r "$PKG" /tmp/pkg.pkg || INSTALL=scp_failed
  case "$LANE" in
    24/ipk) ssh_r "TOLLGATE_ADMIN_PASSWORD='$PW' opkg install --force-reinstall /tmp/pkg.pkg" ;;
    25/apk|otg) ssh_r "apk add --allow-untrusted --force-overwrite /tmp/pkg.pkg" ;;
  esac >/dev/null 2>&1 || true
fi

# The package re-addresses the box on install; rediscover it as the .1 of
# the bench link's subnet (the box is the DHCP server/gateway there).
if [ -n "$GATEWAY_IFACE" ]; then
  net="$(ip -o -4 addr show dev "$GATEWAY_IFACE" 2>/dev/null | awk '{print $4}' | head -1)"
  base="$(printf '%s' "$net" | cut -d/ -f1 | cut -d. -f1-3)"
  [ -n "$base" ] && { ROUTER="$base.1"; log "rediscovered router at $ROUTER (bench link $GATEWAY_IFACE)"; }
fi

# Verify the install on the (possibly re-addressed) box: the SSH exit above
# is unreliable because the package re-addresses mid-install.
if [ -n "$PKG" ] && [ "$INSTALL" != "scp_failed" ]; then
  if ssh_r "apk info -e tollgate-wrt >/dev/null 2>&1 || opkg list-installed 2>/dev/null | grep -q '^tollgate-wrt'" 2>/dev/null; then
    INSTALL=ok
  else
    INSTALL=failed
  fi
fi

# ── 2b. pin a stable LAN IP (the package re-addresses the box on install) ──
if [ -n "$STATIC_IP" ]; then
  log "pinning LAN to $STATIC_IP"
  # The cabled port is not always in br-lan (e.g. the TollGate admin path is
  # br-private); pin whichever section owns a PHY-backed bridge port.
  ssh_r "ip=$STATIC_IP; sec=''; for s in lan private; do d=\$(uci get network.\$s.device 2>/dev/null) || continue; for p in \$(ls /sys/class/net/\$d/brif 2>/dev/null); do [ -e /sys/class/net/\$p/device ] && { sec=\$s; break 2; }; done; done; sec=\${sec:-lan}; uci set network.\$sec.ipaddr=\$ip; uci set network.\$sec.netmask=255.255.255.0; uci commit network; echo pinned network.\$sec.ipaddr=\$ip; /etc/init.d/network reload" >/dev/null 2>&1 || true
  sleep 10
  ROUTER="$STATIC_IP"
  wait_ssh || { log "router not reachable at $STATIC_IP after pin"; json "$FLASH" "$INSTALL" ip_pin_failed 20; exit 20; }
fi

# ── 3. smoke ────────────────────────────────────────────────────────────────
if ssh_r 'pgrep -f tollgate-wrt >/dev/null' 2>/dev/null; then
  if ssh_r 'wget -qO- http://127.0.0.1/ 2>/dev/null | grep -qi tollgate' 2>/dev/null; then
    SMOKE=portal_ok
  else SMOKE=no_portal; fi
else SMOKE=no_module; fi

log "smoke: flash=$FLASH install=$INSTALL smoke=$SMOKE"
[ -n "$RESULT" ] && json "$FLASH" "$INSTALL" "$SMOKE" 0 >"$RESULT"

# cleanup trap will radios-off and exit with this status
[ "$SMOKE" = portal_ok ] && exit 0
[ "$SMOKE" = no_module ] && exit 30
exit 30
