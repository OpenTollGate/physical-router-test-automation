#!/usr/bin/env bash
# The door into a stand-in node: what `ssh root@ADDR ...` runs as under the selftest. It consumes the
# rail's ssh options, looks the destination up among the stand-ins, and runs the command inside the
# node's network, mount and pid namespaces with the node's own PATH -- the way it would run over a
# real ssh. It keeps no timer of its own: the rail wraps its contacts in `timeout` (GNU timeout
# signals its whole process group, nsenter's child included); a second timer inside would only cut a
# paced channel shorter than the rail asked for.
# NODES/ADDR is sourced (one key per line):
#   init=<host pid of the node's init>  ns=<netns name>  ino=<netns inode>
#   tmp=<dev:ino> run=<dev:ino> varlib=<dev:ino> root=<dev:ino>   what /tmp, /run, /var/lib and
#   /root must be inside the node -- anything else is the host's, and the door refuses to run there
#   fakeenv=(NAME=value ...)           the stand-in's own variables (the fake daemons' hooks)
set -uo pipefail
here=$(dirname "$(readlink -f "$0")")
NODES=${SELFTEST_NODES:-$here/../nodes}
usage() { echo "selftest: ssh: $*" >&2; exit 255; }
while [ $# -gt 0 ]; do
  case $1 in
    -o|-p|-i|-l|-J) [ $# -ge 2 ] || usage "option $1 takes a value"; shift 2 ;;
    -*) shift ;;
    *) break ;;
  esac
done
[ $# -ge 1 ] || usage "no destination"
dest=$1; shift
addr=${dest#*@}
f=$NODES/$addr
# shellcheck disable=SC2012  # names only, for the message
[ -f "$f" ] || usage "$dest is not a stand-in (known: $(ls "$NODES" 2>/dev/null | tr '\n' ' '))"
# The node's table (above): its keys are read below, at the door's one command.
# shellcheck source=/dev/null
. "$f"
if [ -z "${init:-}" ] || [ ! -d "/proc/${init:-0}" ]; then usage "$addr: the stand-in node is down (init ${init:-?} is gone)"; fi
joined=$*
# The checks run first, inside the node: netns inode, then the four directories. Their text never
# names /tmp/tg-v2 on purpose -- a contact whose command line carries that path reads as payload
# to the lease's pay_pids, and `revert` would kill its own contact.
# Both texts are evaluated inside the node (sh -c there), not by this shell.
# shellcheck disable=SC2016
guard='[ "$(readlink /proc/self/ns/net)" = "net:[$2]" ] || { echo "stand-in: not in netns $1" >&2; exit 254; }
for p in "/tmp=$3" "/run=$4" "/var/lib=$5" "/root=$6"; do
  [ "$(stat -c %d:%i "${p%%=*}")" = "${p#*=}" ] || { echo "stand-in: ${p%%=*} does not belong to node $1" >&2; exit 254; }
done
'
# shellcheck disable=SC2016
start='exec sh -c "$0"'
[ -z "$joined" ] && start='exec sh -i'
# --root is the node's own root (/proc/INIT/root): with only the namespace files named, a bare --root has
# nothing to take the root from, and without it the caller keeps the HOST's root -- /tmp would resolve here.
# The node's keys (init, ns, ino, the four directories, fakeenv) come from its table, sourced above.
# shellcheck disable=SC2154
exec nsenter --root="/proc/$init/root" --wd=/ --mount="/proc/$init/ns/mnt" --net="/proc/$init/ns/net" --pid="/proc/$init/ns/pid" -- \
  env -i PATH=/run/st8h/bin:/usr/sbin:/usr/bin:/sbin:/bin HOME=/root TERM=dumb ${fakeenv[@]+"${fakeenv[@]}"} \
  sh -c "${guard}${start}" "$joined" "$ns" "$ino" "$tmp" "$run" "$varlib" "$root"
