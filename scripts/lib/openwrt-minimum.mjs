/**
 * scripts/lib/openwrt-minimum.mjs — the minimum supported OpenWrt, for Node.
 *
 * The minimum supported OpenWrt on a device under test is 25.12.7. Owner ruling,
 * 2026-12-25: "we should focus on 25.12.7 or later since it has important security
 * updates in effect making any previous version no longer interesting".
 *
 * The rule's home is lib/openwrt_minimum.py (Python); scripts/lib/openwrt-minimum.sh
 * is the copy for shell. tests/unit/test_openwrt_minimum.py holds this copy to the
 * Python rule case for case. Change the rule in all of them, in one commit.
 *
 *	import { requireSupportedImage } from './lib/openwrt-minimum.mjs';        // scripts/
 *	import { requireSupportedImage } from '../../scripts/lib/openwrt-minimum.mjs'; // tests/
 *
 * and call the gate BEFORE the first write to the device:
 *
 *	requireSupportedOpenWrt(version, { device: 'unit alpha' });   // throws the refusal
 *	requireSupportedImage(imagePath);                             // same, for an image filename
 *
 * The gate judges whatever version it is asked to flash. PRTA_ALLOW_UNSUPPORTED_OPENWRT=1
 * (exactly 1) turns the refusal into the same sentence said as a warning on stderr
 * (console.warn), and the caller continues. It is for a deliberate exception (a unit
 * waiting for its upgrade), never a lane's default.
 *
 * Refused alike: anything below the minimum, and a version that names no stable
 * release (SNAPSHOT, -rc1, a git-describe string; an image name that carries no
 * release). A track with fewer numbers than the minimum ("25", "25.12") is its
 * newest stable release.
 */

export const MINIMUM_OPENWRT = '25.12.7';
export const MINIMUM_COMPONENTS = [25, 12, 7];
export const ALLOW_UNSUPPORTED_ENV = 'PRTA_ALLOW_UNSUPPORTED_OPENWRT';
export const RULING_NOTE =
	'owner ruling 2026-12-25: earlier releases lack its security updates and are not supported here';
export const SUPPORTED = 'supported';
export const OLDER = 'older';
export const NO_RELEASE = 'no-release';

// an OpenWrt component is a u32; anything larger names no release
const U32_MAX = 4294967295;
const NUMBER_PREFIX = /^\d+(?:\.\d+)*/;
// openwrt-<release>-<target>-...: the release is dotted-decimal (two components or
// more, each one or two digits), plus -rc<N> on a release candidate. A date-named
// build (openwrt-20251226-x.bin) and a snapshot (no release in the name) match
// nothing: a name that carries no release is judged like a snapshot.
const IMAGE_VERSION = /^openwrt-((?:\d{1,2}\.)+\d{1,2})(-rc\d+)?(?=-)/i;

function split(version) {
	const text = String(version ?? '').trim();
	const match = NUMBER_PREFIX.exec(text);
	if (!match) return { components: [], rest: text };
	const prefix = match[0];
	const rest = text.slice(prefix.length);
	const parts = prefix.split('.');
	if (parts.some((part) => part.length > 10)) return { components: null, rest };
	const components = parts.map(Number);
	if (components.some((component) => component > U32_MAX)) return { components: null, rest };
	return { components, rest };
}

/** `supported` | `older` | `no-release` — how a version stands against the minimum. */
export function openwrtStanding(version) {
	const { components, rest } = split(version);
	if (!components || components.length === 0) return NO_RELEASE;
	for (let i = 0; i < components.length && i < MINIMUM_COMPONENTS.length; i += 1) {
		if (components[i] < MINIMUM_COMPONENTS[i]) return OLDER;
		if (components[i] > MINIMUM_COMPONENTS[i]) break;
	}
	return rest ? NO_RELEASE : SUPPORTED;
}

/** The release an OpenWrt image filename names ('' when it names none). */
export function imageVersion(filename) {
	const base = String(filename ?? '').split('/').pop();
	const match = IMAGE_VERSION.exec(base);
	if (!match) return '';
	if (!match[2] && base.slice(match[0].length).startsWith('-rc')) {
		// "-rc" with no number behind it: not a release name this rule can read
		return '';
	}
	return match[1] + (match[2] ?? '');
}

/** Why a device or image is not supported — the sentence before "Refusing". */
export function reasonText(version, { device = '', subject = '' } = {}) {
	const where = device ? ` on ${device}` : '';
	if (openwrtStanding(version) === OLDER) {
		const what = subject || `OpenWrt ${version}${where}`;
		return `${what} is below the minimum supported release ${MINIMUM_OPENWRT} (${RULING_NOTE}).`;
	}
	if (subject) {
		return `${subject} names no stable release, so it cannot be shown to be at least the minimum supported release ${MINIMUM_OPENWRT}.`;
	}
	return `OpenWrt version '${version}'${where} names no stable release, so it cannot be shown to be at least the minimum supported release ${MINIMUM_OPENWRT}.`;
}

function verdictText({ version, standing, overridden, device, subject }) {
	if (standing === SUPPORTED) return '';
	const reason = reasonText(version, { device, subject });
	return overridden
		? `WARNING: ${ALLOW_UNSUPPORTED_ENV}=1 is set: proceeding anyway. ${reason}`
		: `${reason} Refusing. To proceed anyway, set ${ALLOW_UNSUPPORTED_ENV}=1: it warns and continues.`;
}

function judge(version, standing, { device = '', subject = '', env = process.env } = {}) {
	const overridden = env[ALLOW_UNSUPPORTED_ENV] === '1';
	const result = {
		version,
		standing,
		overridden,
		device,
		subject,
		supported: standing === SUPPORTED || overridden,
	};
	result.verdict = verdictText(result);
	if (standing !== SUPPORTED && overridden) {
		// an override is said out loud: no caller can proceed on it silently
		console.warn(result.verdict);
	}
	return result;
}

/** Judge the release a device reports. `env` defaults to `process.env`. */
export function evaluate(version, options = {}) {
	return judge(version ?? '', openwrtStanding(version), options);
}

/** Like {@link evaluate}, but throws the refusal when the device is not supported. */
export function requireSupportedOpenWrt(version, options = {}) {
	const result = evaluate(version, options);
	if (!result.supported) throw new Error(result.verdict);
	return result;
}

/** Judge the release an image *filename* names (a name that names none is judged as naming none). */
export function imageStanding(filename, options = {}) {
	const base = String(filename ?? '').split('/').pop();
	const version = imageVersion(base);
	const subject = version ? `image '${base}' (OpenWrt ${version})` : `image '${base}'`;
	return judge(version, openwrtStanding(version || base), { ...options, subject });
}

/** Like {@link imageStanding}, but throws the refusal when the image is not supported. */
export function requireSupportedImage(filename, options = {}) {
	const result = imageStanding(filename, options);
	if (!result.supported) throw new Error(result.verdict);
	return result;
}
