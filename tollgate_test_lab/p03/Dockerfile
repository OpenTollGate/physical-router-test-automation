# syntax=docker/dockerfile:1.7
# Pinned disposable GNU Taler lab image for TollGate Test Lab P03.
# Base image is pinned by manifest digest. Taler packages come from the signed
# deb.taler.net trixie repository at exact versions.
FROM debian:trixie@sha256:db311a288aef4e4e0a3c2c1de9a948150774c7a16ac449fc117c899faff8902c

ARG DEBIAN_FRONTEND=noninteractive
ARG TALER_KEY_SHA256=173823431a6bdaf06d315cd86b2c50937eafac986eb8f127b2953210fba6b79c

RUN apt-get update \
 && apt-get install --no-install-recommends -y ca-certificates curl gnupg \
 && curl --fail --location --silent --show-error \
      https://taler.net/taler-systems.gpg -o /usr/share/keyrings/taler-systems.gpg \
 && echo "${TALER_KEY_SHA256}  /usr/share/keyrings/taler-systems.gpg" | sha256sum -c - \
 && printf '%s\n' \
      'deb [signed-by=/usr/share/keyrings/taler-systems.gpg] https://deb.taler.net/apt/debian trixie main' \
      > /etc/apt/sources.list.d/taler.list \
 && apt-get update \
 && apt-get install --no-install-recommends -y \
      postgresql=17+278+deb13u1 \
      postgresql-client=17+278+deb13u1 \
      nginx-light=1.26.3-3+deb13u12 \
      openssl=3.5.10-1~deb13u1 \
      curl=8.14.1-2+deb13u7 \
      jq=1.7.1-6+deb13u4 \
      python3=3.13.5-1 \
      python3-pytest=8.3.5-2 \
      python3-pytest-timeout=2.3.1-1 \
      nodejs \
      iproute2=6.15.0-1 \
      procps \
      ca-certificates \
      taler-exchange=1.6.16-0+trixie \
      taler-exchange-offline=1.6.16-0+trixie \
      taler-terms-generator=1.6.16-0+trixie \
      taler-merchant=1.6.24-0+trixie \
      libeufin-bank=1.6.11-0+trixie \
      taler-wallet-cli=1.6.46-0+trixie \
      taler-harness=1.6.46-0+trixie \
 && rm -rf /var/lib/apt/lists/* \
 && python3 --version \
 && node --version \
 && taler-wallet-cli --version \
 && taler-harness --version \
 && /usr/lib/postgresql/17/bin/postgres --version \
 && nginx -v

# Package that ships the upstream test-only wire gateway fakebank binary.
# Kept in a separate layer so the expensive pinned Taler install above is cached.
RUN apt-get update \
 && apt-get install --no-install-recommends -y \
      libtalerexchange-dev=1.6.16-0+trixie \
 && rm -rf /var/lib/apt/lists/* \
 && taler-fakebank-run --version

# T02 per-actor in-container firewall: nftables is pinned from trixie.
RUN apt-get update \
 && apt-get install --no-install-recommends -y \
      nftables=1.1.3-1 \
 && rm -rf /var/lib/apt/lists/* \
 && nft --version
