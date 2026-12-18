# shellcheck shell=bash
# Sourced by every part of selftest.sh: the scratch work directory, rendering, checks, cleanup.
#   $T    a second work directory: the rail rendered with SYNTHETIC lab values (TEST-NET addresses, a
#         dummy link as the controller's interface) and stand-ins instead of routers. Nothing a part
#         does reaches a bench; every namespace, link and unit it makes is removed at the end.
#   $RAIL the checkout's scripts/tollgate-rs-hw-rail
RAIL=${RAIL:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)}
T=${T:?selftest: T is the scratch directory of the part}
export TG_HW_HOME="$T"
ST_PASS=0; ST_FAIL=0; CLEANUPS=()
later() { CLEANUPS+=("$1"); }   # a shell command to run at the end (the last registered runs first)
finish() {
  local rc=$? c
  for ((c = ${#CLEANUPS[@]} - 1; c >= 0; c--)); do eval "${CLEANUPS[$c]}" >/dev/null 2>&1; done
  [ "$rc" -eq 0 ] || { bad "the part died (exit $rc)"; }
  echo "== $ST_PART: $ST_PASS passed, $ST_FAIL failed"
  if [ "$ST_FAIL" -eq 0 ]; then rm -rf "$T"; exit 0; fi
  echo "   kept for inspection: $T"; exit 1
}
trap finish EXIT
step() { printf '\n### %s\n' "$*"; }
ok() { echo "PASS $*"; ST_PASS=$((ST_PASS + 1)); }
bad() { echo "FAIL $*"; ST_FAIL=$((ST_FAIL + 1)); }
check() {  # check NAME GOT WANT
  if [ "$2" = "$3" ]; then ok "$1: $2"; else bad "$1: got '$2', want '$3'"; fi; }
has() {  # has NAME TEXT REGEX
  if grep -qE -- "$3" <<<"$2"; then ok "$1: matches $3"; else bad "$1: no '$3' in: $2"; fi; }
rc() {  # rc NAME STATUS WANT
  if [ "$2" = "$3" ]; then ok "$1: exit $2"; else bad "$1: exit $2, want $3"; fi; }
render() {  # render NAME... : install.py's rendering of templates into $T, the selftest's lab values in
            # place of the lab env file. NAME is a template's path relative to the work directory
            # (probes/hw-preflight-meshnode.sh, tg-v2-hw/sampler.sh, tg-v2-hw-bench-lease) or the short
            # form of a flat one (stage → tg-v2-hw-stage.sh).
  python3 - "$T" "$RAIL" "$@" <<'PY'
import importlib.util, pathlib, sys
T, RAIL, names = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2]), sys.argv[3:]
spec = importlib.util.spec_from_file_location("install", RAIL / "install.py")
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
everything = set(m.placeholders())
where = {rel: path for path, rel in m.templates()}
# The lab's addresses, on TEST-NET-2: the bay's LAN is 198.51.100.0/24 (whatever the bench's LAN is: it lives in .env.local, never here) and
# the origin keeps its real address 192.0.2.10, off the LAN's subnet as on the bench. The mesh node and the
# radio payer are reached through `ssh`, and ssh is the rail's one door to a router: a part puts a stand-in
# first on PATH whose ssh refuses every destination that is not a stand-in of this part (exit 255; no
# packet leaves the box).
env = {"TG_HW_" + n: f"synthetic-{n.lower()}" for n in everything if n not in m.KEY_DEFAULTS}
env.update({"TG_HW_GW": "198.51.100.61", "TG_HW_CLIENT": "198.51.100.250", "TG_HW_CONTROLLER": "198.51.100.10",
            "TG_HW_HOSTLEG": "st-dmy", "TG_HW_COORD": "198.51.100.2:20408",
            "TG_HW_MAC_BUYER": "02:00:00:aa:bb:01", "TG_HW_MAC_ORIGIN": "02:00:00:aa:bb:02",
            "TG_HW_NODE": "198.51.100.199", "TG_HW_RADIO": "198.51.100.199"})
values = m.resolve(env, everything)
if names == ["--all"]:  # every template, as a session's work directory has it (by its path in the work directory)
    names = sorted(where)
for name in names:
    rel = name if "/" in name or name in where else f"tg-v2-hw-{name}.sh"
    src = where.get(rel, RAIL / rel)
    out = T / rel
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(m.render(src.read_text(), values, rel))
    out.chmod(0o755)
PY
}
