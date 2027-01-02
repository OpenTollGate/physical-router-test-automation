#!/bin/sh
# Run only in a disposable pinned Debian container; see ../README.md.
# Network is needed for recovery, never for the subsequent package build RUN.
set -eu
export DEBIAN_FRONTEND=noninteractive
: "${OUTPUT_DIR:=/output}"
[ "$(id -u)" = 0 ] || { echo 'Recovery requires container root' >&2; exit 1; }
[ -f /lock/packages.lock.tsv ] && [ -f /lock/packages.sha256 ]
mkdir -p "$OUTPUT_DIR/debs" "$OUTPUT_DIR/signed-lists"
cat > /etc/apt/sources.list.d/debian.sources <<'EOF'
Types: deb
URIs: https://snapshot.debian.org/archive/debian/20270102T000000Z/
Suites: trixie trixie-updates
Components: main
Signed-By: /usr/share/keyrings/debian-archive-keyring.pgp
Check-Valid-Until: no

Types: deb
URIs: https://snapshot.debian.org/archive/debian-security/20270102T000000Z/
Suites: trixie-security
Components: main
Signed-By: /usr/share/keyrings/debian-archive-keyring.pgp
Check-Valid-Until: no
EOF
# The minimal base may lack CA certificates. Use signed HTTP Debian metadata
# solely to bootstrap HTTPS tooling; apt signatures and hashes remain required.
sed 's|https://snapshot.debian.org|http://snapshot.debian.org|g' \
    /etc/apt/sources.list.d/debian.sources > /etc/apt/sources.list.d/bootstrap.sources
mv /etc/apt/sources.list.d/debian.sources /etc/apt/debian.sources.https
mv /etc/apt/sources.list.d/bootstrap.sources /etc/apt/sources.list.d/debian.sources
apt-get -o Acquire::Retries=0 -o Acquire::http::Timeout=45 update
apt-get --no-install-recommends -y install ca-certificates curl gnupg
mv /etc/apt/debian.sources.https /etc/apt/sources.list.d/debian.sources
curl --fail --location --silent --show-error --max-time 60 \
    https://taler.net/taler-systems.gpg -o /usr/share/keyrings/taler-systems.gpg
echo '173823431a6bdaf06d315cd86b2c50937eafac986eb8f127b2953210fba6b79c  /usr/share/keyrings/taler-systems.gpg' | sha256sum -c -
printf '%s\n' \
    'deb [signed-by=/usr/share/keyrings/taler-systems.gpg] https://deb.taler.net/apt/debian trixie main' \
    > /etc/apt/sources.list.d/taler.list
apt-get -o Acquire::Retries=0 -o Acquire::https::Timeout=45 update
cp /var/lib/apt/lists/*InRelease /var/lib/apt/lists/*Packages* "$OUTPUT_DIR/signed-lists/"
cp /etc/apt/sources.list.d/debian.sources /etc/apt/sources.list.d/taler.list "$OUTPUT_DIR/"
cp /usr/share/keyrings/taler-systems.gpg "$OUTPUT_DIR/"
cd "$OUTPUT_DIR/debs"
# apt authenticates index entries and exact archive downloads; committed hashes
# additionally bind the recovered bytes to the previously tested package set.
awk '{print $1 ":" $2 "=" $3}' /lock/packages.lock.tsv | \
    xargs apt-get -o Acquire::Retries=0 -o Acquire::https::Timeout=45 download
sha256sum -c /lock/packages.sha256
printf '%s\n' 'Authenticated package recovery complete; final image not built or tested.'
