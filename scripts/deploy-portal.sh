#!/usr/bin/env bash
# Hot-deploy a built captive-portal SPA onto a running router's nodogsplash
# document root, then verify it actually serves.
#
# This is the "I built the portal, put it on this device now" step. It is not
# the image/bake path (scripts/deploy-configwizzard-release.sh installs the
# portal INTO a built image) and not the QEMU lab path (scripts/deploy-local-vm.sh
# expects /tmp/cw-build/dist). Ported from a fork branch that assumed a
# two-hop SHC-host → QEMU-VM topology and a /www document root; both are gone,
# so this talks to one host over SSH and writes where nodogsplash actually
# serves from today.
#
# Usage:
#   scripts/deploy-portal.sh --build-dir <dir> --router <host> [options]
#
# Options:
#   --build-dir <dir>    Built portal (must contain splash.html). Required.
#   --router <host>      Router address/hostname. Required (or ROUTER_IP).
#   --docroot <path>     Target directory. Default /etc/nodogsplash/htdocs.
#   --port <n>           Portal port for the verify probe. Default 2050.
#   --user <user>        SSH user. Default root.
#   --no-verify          Skip the post-deploy HTTP probe.
#   --dry-run            Print the transfer plan; touch nothing.
#
# Auth:
#   Uses your normal ssh configuration (agent, ~/.ssh/config, TOLLGATE_SSH_KEY).
#   There is deliberately no password path: a password on the command line is
#   visible to every process on the box, and `StrictHostKeyChecking=no` turns a
#   MITM into a silent success. Both were in the branch this replaces.
#
# Safety:
#   - Protected production/control devices are refused (scripts/check-protected.py).
#   - The bench lease is required unless TOLLGATE_ALLOW_UNLOCKED=1, matching
#     scripts/test-pr.sh: a deploy onto a bench box someone else is testing is
#     the same class of mistake as running tests there.
#   - The previous document root is copied aside on the device before the swap,
#     so a bad build is one `mv` from undone.
#
# Exit codes: 0 ok, 1 deploy/verify failure, 2 usage/environment error,
#             3 refused (protected device or lease not held).

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(dirname "$SCRIPT_DIR")"

BUILD_DIR=""
ROUTER="${ROUTER_IP:-}"
DOCROOT="/etc/nodogsplash/htdocs"
PORTAL_PORT="${PORTAL_PORT:-2050}"
SSH_USER="${TOLLGATE_SSH_USER:-root}"
VERIFY=1
DRY_RUN=0

usage() { sed -n '2,45p' "${BASH_SOURCE[0]}"; }

die() { echo "ERROR: $*" >&2; exit 2; }

while [ $# -gt 0 ]; do
  case "$1" in
    --build-dir) BUILD_DIR="${2:-}"; shift 2 ;;
    --router)    ROUTER="${2:-}"; shift 2 ;;
    --docroot)   DOCROOT="${2:-}"; shift 2 ;;
    --port)      PORTAL_PORT="${2:-}"; shift 2 ;;
    --user)      SSH_USER="${2:-}"; shift 2 ;;
    --no-verify) VERIFY=0; shift ;;
    --dry-run)   DRY_RUN=1; shift ;;
    -h|--help)   usage; exit 0 ;;
    *)           die "unknown argument: $1 (see --help)" ;;
  esac
done

[ -n "$BUILD_DIR" ] || die "--build-dir is required"
[ -d "$BUILD_DIR" ] || die "build directory not found: $BUILD_DIR"
[ -f "$BUILD_DIR/splash.html" ] || die "no splash.html in $BUILD_DIR — is that a built portal?"
[ -n "$ROUTER" ] || die "--router (or ROUTER_IP) is required"
case "$PORTAL_PORT" in ''|*[!0-9]*) die "--port must be numeric" ;; esac

SSH_OPTS=(-o BatchMode=yes -o ConnectTimeout=15)
[ -n "${TOLLGATE_SSH_KEY:-}" ] && SSH_OPTS+=(-i "$TOLLGATE_SSH_KEY")
[ -n "${TOLLGATE_SSH_JUMP:-}" ] && SSH_OPTS+=(-J "$TOLLGATE_SSH_JUMP")
TARGET="${SSH_USER}@${ROUTER}"

echo "== captive portal deploy =="
echo "  build dir:  $BUILD_DIR"
echo "  router:     $TARGET"
echo "  docroot:    $DOCROOT"
echo "  verify:     http://$ROUTER:$PORTAL_PORT/splash.html"
echo

if [ "$DRY_RUN" -eq 1 ]; then
  echo "[dry-run] would check: $(basename "$BUILD_DIR") -> $TARGET:$DOCROOT"
  echo "[dry-run] files:"
  (cd "$BUILD_DIR" && find . -type f | sed 's/^/    /' | head -40)
  count=$(cd "$BUILD_DIR" && find . -type f | wc -l)
  echo "[dry-run] $count file(s), $(du -sh "$BUILD_DIR" | cut -f1)"
  echo "[dry-run] no connection was made, nothing was changed"
  exit 0
fi

# --- refuse protected devices / unleased bench boxes ----------------------
if [ -x "$SCRIPT_DIR/check-protected.py" ] || [ -f "$SCRIPT_DIR/check-protected.py" ]; then
  if ! python3 "$SCRIPT_DIR/check-protected.py" --address "$ROUTER" >/dev/null 2>&1; then
    echo "REFUSED: $ROUTER is a protected production/control device." >&2
    exit 3
  fi
fi
if [ "${TOLLGATE_ALLOW_UNLOCKED:-0}" != "1" ]; then
  if ! (cd "$REPO_DIR" && python3 -c 'from lib.hardware_lock import require_hardware_lock; require_hardware_lock()' >/dev/null 2>&1); then
    echo "REFUSED: the machine-global bench lease is not held." >&2
    echo "         Run: scripts/hw-bench-lease exec --purpose 'deploy-portal' -- $0 ..." >&2
    echo "         or set TOLLGATE_ALLOW_UNLOCKED=1 for a non-bench device." >&2
    exit 3
  fi
fi

# --- probe reachability before moving anything ----------------------------
echo "[1/4] probing $TARGET ..."
ssh "${SSH_OPTS[@]}" "$TARGET" 'echo ok' >/dev/null || {
  echo "ERROR: cannot ssh to $TARGET (agent/key/permissions?)" >&2
  exit 1
}
echo "      ok"

# --- transfer -------------------------------------------------------------
STAMP="$(date +%Y%m%d%H%M%S)"
TARBALL="/tmp/portal-deploy-${STAMP}.tar.gz"
echo "[2/4] packaging and uploading ..."
tar -C "$BUILD_DIR" -czf "$TARBALL" .
scp "${SSH_OPTS[@]}" -q "$TARBALL" "$TARGET:/tmp/portal-deploy.tar.gz"
rm -f "$TARBALL"
echo "      ok ($(du -h /dev/null 2>/dev/null | head -1 >/dev/null; echo "$(stat -c%s "$TARBALL" 2>/dev/null || echo '?')") )" || true
echo "      uploaded"

# --- swap, keeping the previous docroot recoverable ----------------------
echo "[3/4] swapping $DOCROOT (previous kept as $DOCROOT.bak.$STAMP) ..."
ssh "${SSH_OPTS[@]}" "$TARGET" "set -e
  mkdir -p '$(dirname "$DOCROOT")'
  if [ -d '$DOCROOT' ] && [ -n \"\$(ls -A '$DOCROOT' 2>/dev/null)\" ]; then
    rm -rf '$DOCROOT.bak.$STAMP'
    cp -a '$DOCROOT' '$DOCROOT.bak.$STAMP'
  fi
  mkdir -p '$DOCROOT'
  tar -xzf /tmp/portal-deploy.tar.gz -C '$DOCROOT'
  rm -f /tmp/portal-deploy.tar.gz
  /etc/init.d/nodogsplash reload >/dev/null 2>&1 || /etc/init.d/nodogsplash restart >/dev/null 2>&1 || true
  echo swapped"
echo "      ok  (undo: ssh $TARGET 'rm -rf $DOCROOT && mv $DOCROOT.bak.$STAMP $DOCROOT')"

# --- verify ---------------------------------------------------------------
if [ "$VERIFY" -eq 0 ]; then
  echo "[4/4] skipped (--no-verify)"
  exit 0
fi
echo "[4/4] verifying http://$ROUTER:$PORTAL_PORT/splash.html ..."
CODE=$(ssh "${SSH_OPTS[@]}" "$TARGET" \
  "wget -qO- --timeout=8 --tries=2 'http://127.0.0.1:$PORTAL_PORT/splash.html' 2>/dev/null | head -c 200 >/dev/null && echo 200 || echo 000" \
  2>/dev/null || echo 000)
if [ "$CODE" = "200" ]; then
  echo "      ok — portal serves"
  exit 0
fi
echo "WARN: probe got '$CODE'. The swap landed but the portal is not answering on :$PORTAL_PORT." >&2
echo "      Check: ssh $TARGET 'ls $DOCROOT | head; /etc/init.d/nodogsplash status'"
exit 1
