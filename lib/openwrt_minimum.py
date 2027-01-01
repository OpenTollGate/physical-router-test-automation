"""The minimum supported OpenWrt release on a device under test: **25.12.7**.

Owner ruling, 2026-12-25, verbatim: *"we should focus on 25.12.7 or later since it
has important security updates in effect making any previous version no longer
interesting"* and *"set 25.12.7 as a minimum version across all amperstrand
projects because of the security issue"*.  Anything lower — 25.12.0–25.12.6,
every 24.10.x, older — is out of interest: not a target, not a test-matrix leg,
not something to keep working.

One rule, one sentence and one override for every place PRTA judges a device or
an image:

* :func:`openwrt_standing` — ``supported`` / ``older`` / ``no-release``;
* :func:`evaluate` — the standing plus the override, and the sentence to say;
* :func:`require_supported` — raises :class:`UnsupportedOpenWrt` with that sentence.

**Refused alike:** anything below 25.12.7 *and* a version that names no stable
release — ``SNAPSHOT``, ``25.12.7-rc1``, a git-describe string (what a local
build reports).  A security floor cannot be verified against a version that names
no release.  A bare track is its newest stable release: ``25`` and ``25.12`` stand.

**The override:** ``PRTA_ALLOW_UNSUPPORTED_OPENWRT=1`` — exactly ``1`` — proceeds
with the same sentence said as a warning first.  There is no flag on purpose: the
bench still holds units on older releases, and the override must be reachable
without a code change.  It is for a deliberate exception, never a lane's default.

Where it is wired in: :mod:`lib.fresh_flash` (image + the flashed board),
:mod:`lib.cudy_flash` (the stage-2 image), :mod:`lib.preflight` and
:mod:`lib.test_readiness` (readiness), the ``router`` fixture in
``tests/conftest.py`` (the session gate), ``scripts/install-path-e2e.py``, and
``scripts/offline/install-offline.sh`` (the POSIX-shell copy, held to this module
case for case by ``tests/unit/test_openwrt_minimum.py``).  The rule is stated for
humans in ``README.md`` and ``docs/TESTING.md``.

The module is pure (no SSH, no I/O) so every path can be unit-tested on any host.
"""

from __future__ import annotations

import logging
import os
import re
import warnings
from collections.abc import Mapping
from dataclasses import dataclass

#: the minimum, as people read it — the only place the number is written for Python
MINIMUM_OPENWRT = "25.12.7"
#: the same rule, component by component
MINIMUM_COMPONENTS = (25, 12, 7)
#: the deliberate-exception switch (exactly ``1``)
ALLOW_UNSUPPORTED_ENV = "PRTA_ALLOW_UNSUPPORTED_OPENWRT"
#: why — said in the refusal itself, so nobody has to go looking for the ruling
RULING_NOTE = (
    "owner ruling 2026-12-25: earlier releases lack its security updates and are not supported here"
)

SUPPORTED = "supported"
OLDER = "older"
NO_RELEASE = "no-release"

#: an OpenWrt component is a u32; anything larger names no release
_U32_MAX = 4294967295
#: ``openwrt-<release>-<target>-…`` — the release is dotted-decimal (two components
#: or more, each one or two digits: ``25.12.7``), plus ``-rc<N>`` on a release
#: candidate (which names no stable release).  A date-named build
#: (``openwrt-20251226-x.bin``) and a snapshot (no release in the name) match
#: nothing: a name that carries no release is judged like a snapshot.
_IMAGE_VERSION_RE = re.compile(r"^openwrt-((?:\d{1,2}\.)+\d{1,2})(-rc\d+)?(?=-)", re.IGNORECASE)
_OPENWRT_TOKEN_RE = re.compile(r"openwrt\s+([^|\s]+)", re.IGNORECASE)
_RELEASE_FIELD_RE = re.compile(r"DISTRIB_RELEASE=['\"]?([^'\"|\n]*)")

#: read-only probe.  Both fields carry a marker, so "the device did not answer"
#: (unreachable) is distinguishable from "it answered with nothing".
DEVICE_RELEASE_COMMAND = (
    ". /etc/openwrt_release 2>/dev/null; "
    'printf "DISTRIB_RELEASE=%s\\nDISTRIB_DESCRIPTION=%s\\n" '
    '"$DISTRIB_RELEASE" "$DISTRIB_DESCRIPTION"'
)

log = logging.getLogger(__name__)


class UnsupportedOpenWrt(RuntimeError):
    """The device or image is below the minimum (or names no release) and no override is set."""


def override_set(env: Mapping[str, str] | None = None) -> bool:
    """Is ``PRTA_ALLOW_UNSUPPORTED_OPENWRT`` set to exactly ``1``?"""
    env = os.environ if env is None else env
    return env.get(ALLOW_UNSUPPORTED_ENV, "") == "1"


#: the numeric prefix of a version string: digits separated by single dots
_NUMBER_PREFIX_RE = re.compile(r"\d+(?:\.\d+)*")


def _split(version: str) -> tuple[tuple[int, ...] | None, str]:
    """``(components, rest)`` — the leading numbers of *version* and what follows.

    Components are ``None`` when one is not a u32 (it names no release); ``()``
    when the text does not start with a number at all.
    """
    text = (version or "").strip()
    match = _NUMBER_PREFIX_RE.match(text)
    if not match:
        return (), text
    parts = match.group(0).split(".")
    if any(len(part) > 10 for part in parts):
        return None, text[len(match.group(0)):]
    components = tuple(int(part) for part in parts)
    if any(component > _U32_MAX for component in components):
        return None, text[len(match.group(0)):]
    return components, text[len(match.group(0)):]


def release_components(version: str) -> tuple[int, ...] | None:
    """The leading dotted-decimal components of *version*.

    ``None`` when a component is not a u32 (it names no release); ``()`` when the
    text does not start with a number at all.
    """
    return _split(version)[0]


def openwrt_standing(version: str) -> str:
    """``supported`` / ``older`` / ``no-release`` — how *version* stands against the minimum.

    * a leading number below the minimum → ``older`` (``24.10.2``, ``24.10.x``,
      ``6.6.93``), whatever follows it;
    * a track with fewer numbers than the minimum is its newest stable release
      (``25`` and ``25.12`` stand);
    * anything left over after the numbers (``-rc1``, ``-SNAPSHOT``), or no
      leading number at all (``SNAPSHOT``, ``r28572-5a2996e1a5``) → ``no-release``.
    """
    components, rest = _split(version)
    if not components:
        return NO_RELEASE
    for have, want in zip(components, MINIMUM_COMPONENTS, strict=False):
        if have < want:
            return OLDER
        if have > want:
            break
    return NO_RELEASE if rest else SUPPORTED


def image_version(filename: str) -> str:
    """The release an OpenWrt image *filename* names (``''`` when it names none).

    ``openwrt-25.12.7-mediatek-filogic-glinet_gl-mt3000-squashfs-sysupgrade.bin``
    → ``25.12.7``; ``openwrt-25.12.7-rc1-…`` → ``25.12.7-rc1``; a snapshot
    (``openwrt-mediatek-filogic-…``, no release in the name) and a date-named
    build (``openwrt-20251226-x.bin``) → ``''``.
    """
    match = _IMAGE_VERSION_RE.match(os.path.basename(filename or ""))
    if not match:
        return ""
    if match.group(2) is None and match.string[match.end(1):].startswith("-rc"):
        # "-rc" with no number behind it: not a release name this rule can read
        return ""
    return match.group(1) + (match.group(2) or "")


def version_from_device_output(text: str) -> str:
    """The release a device reports, from any of the forms PRTA reads one in.

    ``DISTRIB_RELEASE`` wins when present — the contents of
    ``/etc/openwrt_release``, the :data:`DEVICE_RELEASE_COMMAND` probe, or a
    recorded probe.  Otherwise the token after ``OpenWrt`` in a description
    (``OpenWrt 25.12.7 r28572-5a2996e1a5|aarch64_cortex-a53``), and failing
    that the first word of the text (an inventory declaration such as
    ``24.10.1``).  ``''`` means the device named no release.
    """
    raw = text or ""
    match = _RELEASE_FIELD_RE.search(raw)
    if match:
        return match.group(1).strip()
    token = _OPENWRT_TOKEN_RE.search(raw)
    if token:
        return token.group(1).strip()
    head = raw.split("|", 1)[0].strip()
    return (head.split() or [""])[0]


def device_release_probe(output: str) -> str | None:
    """What a :data:`DEVICE_RELEASE_COMMAND` probe answered.

    ``None`` when the output carries no ``DISTRIB_RELEASE=`` marker — the device
    did not answer the probe (unreachable, or not an OpenWrt box), which is a
    different fact from ``''`` (it answered, and names no release).
    """
    if "DISTRIB_RELEASE=" not in (output or ""):
        return None
    return version_from_device_output(output)


def reason_text(version: str, *, device: str = "", subject: str = "") -> str:
    """Why the device or image is not supported — the sentence before "Refusing".

    *subject* names the thing in other words (an image, by filename); *device*
    says where the release was read.
    """
    if openwrt_standing(version) == OLDER:
        what = subject or f"OpenWrt {version}" + (f" on {device}" if device else "")
        return (
            f"{what} is below the minimum supported release {MINIMUM_OPENWRT} ({RULING_NOTE})."
        )
    where = f" on {device}" if device else ""
    if subject:
        return (
            f"{subject} names no stable release, so it cannot be shown to be at least "
            f"the minimum supported release {MINIMUM_OPENWRT}."
        )
    return (
        f"OpenWrt version '{version}'{where} names no stable release, so it cannot be shown "
        f"to be at least the minimum supported release {MINIMUM_OPENWRT}."
    )


@dataclass(frozen=True)
class OpenWrtStanding:
    """How one device or image stands against the minimum, override included."""

    version: str
    standing: str
    overridden: bool = False
    device: str = ""
    subject: str = ""

    @property
    def supported(self) -> bool:
        """May the lane proceed — on its own, or because the override is set?"""
        return self.standing == SUPPORTED or self.overridden

    @property
    def verdict(self) -> str:
        """The one sentence to say: a refusal, a warning, or ``''`` when it stands on its own."""
        if self.standing == SUPPORTED:
            return ""
        reason = reason_text(self.version, device=self.device, subject=self.subject)
        if self.overridden:
            return (
                f"WARNING: {ALLOW_UNSUPPORTED_ENV}=1 is set: proceeding anyway. {reason}"
            )
        return (
            f"{reason} Refusing. To proceed anyway, set {ALLOW_UNSUPPORTED_ENV}=1: "
            "it warns and continues."
        )


def _say_override_warning(message: str) -> None:
    """Say a used override out loud: the log, and Python's warnings channel.

    The warning is emitted under a ``default`` filter of its own, so a
    ``-W error`` on the interpreter or pytest's command line cannot turn the
    deliberate override into an error — it proceeds, and it is still on
    screen (a passing pytest session swallows captured output but prints its
    warnings summary).
    """
    log.warning(message)
    with warnings.catch_warnings():
        warnings.simplefilter("default", UserWarning)
        warnings.warn(message, UserWarning, stacklevel=4)  # the caller of evaluate()


def _judge(
    version: str,
    standing_of: str,
    *,
    device: str = "",
    subject: str = "",
    env: Mapping[str, str] | None = None,
) -> OpenWrtStanding:
    result = OpenWrtStanding(
        version=version or "",
        standing=standing_of,
        overridden=override_set(env),
        device=device,
        subject=subject,
    )
    if result.standing != SUPPORTED and result.overridden:
        _say_override_warning(result.verdict)
    return result


def evaluate(
    version: str, *, device: str = "", env: Mapping[str, str] | None = None
) -> OpenWrtStanding:
    """Judge the release a device reports (the override read from *env*)."""
    return _judge(version, openwrt_standing(version), device=device, env=env)


def require_supported(
    version: str, *, device: str = "", env: Mapping[str, str] | None = None
) -> OpenWrtStanding:
    """Like :func:`evaluate`, but raise :class:`UnsupportedOpenWrt` when refused."""
    standing = evaluate(version, device=device, env=env)
    if not standing.supported:
        raise UnsupportedOpenWrt(standing.verdict)
    return standing


#: pytest's exit status when the session gate (``tests/conftest.py``) refuses.
#: 10: outside pytest's own 0–5 (5 = no tests collected), so a refused device is
#: never mistaken for an internal error or an empty run.
SESSION_REFUSED_EXIT_STATUS = 10


def session_gate_verdict(
    release_output: str | None, *, device: str = "", env: Mapping[str, str] | None = None
) -> str | None:
    """What the session gate says about a device's :data:`DEVICE_RELEASE_COMMAND` output.

    ``None`` = nothing to say: the device stands on its own, or it did not answer
    the probe (unreachable — the session's own unreachable-router handling
    reports that; this gate only judges what a device *reports*).  Otherwise the
    sentence: the warning when the override is set, the refusal when it is not.
    """
    version = device_release_probe(release_output or "")
    if version is None:
        return None
    return evaluate(version, device=device, env=env).verdict or None


def image_standing(
    filename: str, *, env: Mapping[str, str] | None = None
) -> OpenWrtStanding:
    """Judge the release an image *filename* names.

    A filename that names no release (a vendor "snapshot" build) is judged as
    naming none; the sentence then carries the whole filename.
    """
    base = os.path.basename(filename or "")
    version = image_version(base)
    subject = f"image {base!r} (OpenWrt {version})" if version else f"image {base!r}"
    return _judge(version, openwrt_standing(version or base), subject=subject, env=env)


def require_supported_image(
    filename: str, *, env: Mapping[str, str] | None = None
) -> OpenWrtStanding:
    """Like :func:`image_standing`, but raise :class:`UnsupportedOpenWrt` when refused.

    The form a flasher calls before its first write: ``scripts/uboot-recover.py``,
    and — by filename — every image a script is asked to upload.
    """
    standing = image_standing(filename, env=env)
    if not standing.supported:
        raise UnsupportedOpenWrt(standing.verdict)
    return standing


def image_refusals(filename: str, *, env: Mapping[str, str] | None = None) -> list[str]:
    """The minimum applied to an image *filename*: ``[]`` means it may be flashed."""
    standing = image_standing(filename, env=env)
    return [] if standing.supported else [standing.verdict]
