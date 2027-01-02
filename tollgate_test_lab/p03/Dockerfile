# syntax=docker/dockerfile:1.7
# linux/amd64 recovery build. Supply the authenticated package directory as
# --build-context packages=/path/to/preserved/debs; see ../README.md.
FROM debian:trixie@sha256:db311a288aef4e4e0a3c2c1de9a948150774c7a16ac449fc117c899faff8902c

ARG DEBIAN_FRONTEND=noninteractive
COPY tollgate_test_lab/p03/packages.lock.tsv /opt/taler-lock/packages.lock.tsv
COPY tollgate_test_lab/p03/packages.sha256 /opt/taler-lock/packages.sha256
COPY tollgate_test_lab/p03/package_lock.py /opt/taler-lock/package_lock.py

# No repository or package-cache fallback: every archive is checked against
# hashes authenticated by signed Debian snapshot / Taler repository metadata.
# Mount rather than COPY keeps .deb archives out of the resulting image.
RUN --network=none --mount=type=bind,from=packages,source=.,target=/packages \
    cd /packages \
 && sha256sum -c /opt/taler-lock/packages.sha256 \
 && cd / \
 && apt-get --no-install-recommends -y install /packages/*.deb \
 && python3 /opt/taler-lock/package_lock.py /opt/taler-lock/packages.lock.tsv \
 && rm -rf /var/lib/apt/lists/* \
 && python3 --version \
 && node --version \
 && taler-wallet-cli --version \
 && taler-harness --version \
 && /usr/lib/postgresql/17/bin/postgres --version \
 && nginx -v \
 && taler-fakebank-run --version \
 && nft --version
