#!/bin/sh
# shellcheck shell=sh
# =============================================================================
# scripts/lib/openwrt-minimum.sh — the minimum supported OpenWrt, for shell.
# Source this file; do not execute it directly.
#
# The minimum supported OpenWrt on a device under test is 25.12.7. Owner ruling,
# 2026-12-25: "we should focus on 25.12.7 or later since it has important
# security updates in effect making any previous version no longer interesting".
#
# The rule's home is lib/openwrt_minimum.py (Python); scripts/lib/openwrt-minimum.mjs
# is the copy for Node. The block between the markers below is ALSO inlined,
# byte for byte, in the two scripts that must stay self-contained (a release
# bundle's entry point, a curl-piped one-liner):
#   scripts/offline/install-offline.sh
#   scripts/flash/wipe-to-vanilla-openwrt.sh
# tests/unit/test_openwrt_minimum.py holds every copy to the Python rule case for
# case, and the inlined blocks to this file's bytes. Change the rule in all of
# them, in one commit.
#
# Source it next to the script that needs it:
#   . "$(cd "$(dirname "$0")/lib" && pwd)/openwrt-minimum.sh"     (a script in scripts/)
#   . "$HERE/scripts/lib/openwrt-minimum.sh"                      (a script elsewhere)
#
# and call the gate BEFORE the first write to the device:
#   require_supported_openwrt "$version" "unit alpha" || exit 1
#   require_supported_image "$image" || exit 1
#
# The gate judges whatever version it is asked to flash — the pin itself is not
# this file's business. PRTA_ALLOW_UNSUPPORTED_OPENWRT=1 (exactly 1) turns a
# refusal into the same sentence said as a warning, and the caller continues.
# It is for a deliberate exception (a unit waiting for its upgrade), never a
# lane's default.
# =============================================================================

# >>> openwrt minimum >>>
# Refused alike: anything below the minimum, and a version that names no stable
# release (SNAPSHOT, -rc1, a git-describe string; an image name that carries no
# release). A track with fewer numbers than the minimum ("25", "25.12") is its
# newest stable release.
#
#   openwrt_standing VERSION                      prints: supported | older | no-release
#   openwrt_image_version FILENAME                prints the release an image filename names
#   openwrt_reason VERSION [DEVICE]               prints why a version is not supported
#                                                 (nothing, rc 1, when it is supported)
#   openwrt_refusal VERSION [DEVICE]              the sentence to refuse with
#   openwrt_override_warning VERSION [DEVICE]     the same sentence as a warning
#   require_supported_openwrt VERSION [DEVICE]    the gate: rc 1 + the refusal on stderr;
#                                                 the WARNING + rc 0 under the override
#   openwrt_image_reason FILENAME                 the four image forms of the above
#   openwrt_image_refusal FILENAME
#   openwrt_image_override_warning FILENAME
#   require_supported_image FILENAME
OPENWRT_MIN_SUPPORTED="25.12.7"
OPENWRT_ALLOW_UNSUPPORTED="PRTA_ALLOW_UNSUPPORTED_OPENWRT"
OPENWRT_RULING="owner ruling 2026-12-25: earlier releases lack its security updates and are not supported here"

openwrt_standing() {
    owrt_v="$1"
    owrt_v="${owrt_v#"${owrt_v%%[![:space:]]*}"}"   # trimmed on both sides, as the Python rule trims
    owrt_v="${owrt_v%"${owrt_v##*[![:space:]]}"}"
    owrt_nums=""
    while :; do
        owrt_d="${owrt_v%%[!0-9]*}"
        [ -n "$owrt_d" ] || break
        # a component is a u32 (length first: the shell's arithmetic may wrap)
        if [ "${#owrt_d}" -gt 10 ] || [ "$owrt_d" -gt 4294967295 ]; then
            printf 'no-release\n'
            return 0
        fi
        owrt_nums="$owrt_nums $owrt_d"
        owrt_v="${owrt_v#"$owrt_d"}"
        case "$owrt_v" in
            .[0-9]*) owrt_v="${owrt_v#.}" ;;
            *) break ;;
        esac
    done
    [ -n "$owrt_nums" ] || { printf 'no-release\n'; return 0; }
    owrt_i=0
    # shellcheck disable=SC2086  # the components are meant to be split
    for owrt_have in $owrt_nums; do
        owrt_i=$((owrt_i + 1))
        case "$owrt_i" in 1) owrt_want=25 ;; 2) owrt_want=12 ;; 3) owrt_want=7 ;; *) break ;; esac
        if [ "$owrt_have" -lt "$owrt_want" ]; then printf 'older\n'; return 0; fi
        if [ "$owrt_have" -gt "$owrt_want" ]; then break; fi
    done
    if [ -n "$owrt_v" ]; then printf 'no-release\n'; else printf 'supported\n'; fi
    return 0
}

openwrt_image_version() {
    # The release an OpenWrt image FILENAME names ('' when it names none):
    # openwrt-25.12.7-<target>-... -> 25.12.7; openwrt-25.12.7-rc1-... -> 25.12.7-rc1;
    # a snapshot (no release in the name) and a date-named build -> ''.
    owrt_name="$(printf '%s' "${1##*/}" | tr 'A-Z' 'a-z')"
    case "$owrt_name" in
        openwrt-[0-9]*) owrt_rest="${owrt_name#openwrt-}" ;;
        *) printf '\n'; return 0 ;;
    esac
    owrt_ver=""
    while :; do
        owrt_d="${owrt_rest%%[!0-9]*}"
        case "$owrt_d" in ''|???*) break ;; esac      # a component is one or two digits
        owrt_ver="${owrt_ver:+$owrt_ver.}$owrt_d"
        owrt_rest="${owrt_rest#"$owrt_d"}"
        case "$owrt_rest" in
            .[0-9]*) owrt_rest="${owrt_rest#.}" ;;
            *) break ;;
        esac
    done
    case "$owrt_ver" in
        ''|*.*) ;;
        *) printf '\n'; return 0 ;;                  # a single number is a date-named build, not a release
    esac
    case "$owrt_rest" in
        -rc[0-9]*)
            owrt_rc="${owrt_rest#-rc}"
            owrt_rc="${owrt_rc%%[!0-9]*}"
            owrt_rest="${owrt_rest#-rc$owrt_rc}"
            owrt_ver="$owrt_ver-rc$owrt_rc"
            ;;
        -rc*) printf '\n'; return 0 ;;                # "-rc" with no number behind it: not a release
    esac
    case "$owrt_rest" in
        -*) printf '%s\n' "$owrt_ver" ;;
        *) printf '\n' ;;
    esac
    return 0
}

openwrt_reason() {
    owrt_reason_s="$(openwrt_standing "${1:-}")"
    [ "$owrt_reason_s" = supported ] && return 1
    owrt_reason_on="${2:+ on $2}"
    if [ "$owrt_reason_s" = older ]; then
        printf 'OpenWrt %s%s is below the minimum supported release %s (%s).\n' \
            "$1" "$owrt_reason_on" "$OPENWRT_MIN_SUPPORTED" "$OPENWRT_RULING"
    else
        printf "OpenWrt version '%s'%s names no stable release, so it cannot be shown to be at least the minimum supported release %s.\n" \
            "$1" "$owrt_reason_on" "$OPENWRT_MIN_SUPPORTED"
    fi
    return 0
}

openwrt_refusal() {
    printf '%s Refusing. To proceed anyway, set %s=1: it warns and continues.\n' \
        "$(openwrt_reason "$@")" "$OPENWRT_ALLOW_UNSUPPORTED"
}

openwrt_override_warning() {
    printf 'WARNING: %s=1 is set: proceeding anyway. %s\n' \
        "$OPENWRT_ALLOW_UNSUPPORTED" "$(openwrt_reason "$@")"
}

openwrt_image_reason() {
    owrt_img_file="${1##*/}"
    owrt_img_v="$(openwrt_image_version "$owrt_img_file")"
    if [ -n "$owrt_img_v" ]; then
        owrt_img_subject="image '$owrt_img_file' (OpenWrt $owrt_img_v)"
        owrt_img_judged="$owrt_img_v"
    else
        owrt_img_subject="image '$owrt_img_file'"
        owrt_img_judged="$owrt_img_file"
    fi
    owrt_img_s="$(openwrt_standing "$owrt_img_judged")"
    [ "$owrt_img_s" = supported ] && return 1
    if [ "$owrt_img_s" = older ]; then
        printf '%s is below the minimum supported release %s (%s).\n' \
            "$owrt_img_subject" "$OPENWRT_MIN_SUPPORTED" "$OPENWRT_RULING"
    else
        printf '%s names no stable release, so it cannot be shown to be at least the minimum supported release %s.\n' \
            "$owrt_img_subject" "$OPENWRT_MIN_SUPPORTED"
    fi
    return 0
}

openwrt_image_refusal() {
    printf '%s Refusing. To proceed anyway, set %s=1: it warns and continues.\n' \
        "$(openwrt_image_reason "$@")" "$OPENWRT_ALLOW_UNSUPPORTED"
}

openwrt_image_override_warning() {
    printf 'WARNING: %s=1 is set: proceeding anyway. %s\n' \
        "$OPENWRT_ALLOW_UNSUPPORTED" "$(openwrt_image_reason "$@")"
}

require_supported_openwrt() {
    owrt_gate_s="$(openwrt_standing "${1:-}")"
    [ "$owrt_gate_s" = supported ] && return 0
    if [ "${PRTA_ALLOW_UNSUPPORTED_OPENWRT:-}" = 1 ]; then
        openwrt_override_warning "$@" >&2
        return 0
    fi
    openwrt_refusal "$@" >&2
    return 1
}

require_supported_image() {
    owrt_gate_file="${1##*/}"
    owrt_gate_v="$(openwrt_image_version "$owrt_gate_file")"
    owrt_gate_s="$(openwrt_standing "${owrt_gate_v:-$owrt_gate_file}")"
    [ "$owrt_gate_s" = supported ] && return 0
    if [ "${PRTA_ALLOW_UNSUPPORTED_OPENWRT:-}" = 1 ]; then
        openwrt_image_override_warning "$owrt_gate_file" >&2
        return 0
    fi
    openwrt_image_refusal "$owrt_gate_file" >&2
    return 1
}
# <<< openwrt minimum <<<
