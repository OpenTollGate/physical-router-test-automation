#!/usr/bin/env python3
"""Install the tollgate-rs hardware rail into its work directory (default /tmp/opencode).

The rail is kept as templates. Every lab-specific value — addresses, the controller's interface,
config fingerprints, the stand-ins' MACs, the key fixtures — is an ``@@NAME@@`` placeholder here and
comes from a lab env file: ``.env.local`` next to this script (gitignored; ``.env.example`` is the
committed schema). Nothing with a per-unit address is ever committed.

Why render instead of sourcing the env at run time: the installed scripts are plain text, the same
text the routers and ``bash -n``/shellcheck see, and ``--verify`` proves that the work directory holds
exactly what this checkout renders.

    install.py                  render into the work directory
    install.py --verify         exit 1 when the work directory differs from this checkout + lab env
    install.py --check          validate templates and env, write nothing (what the unit tests run)
    install.py --list           the templates and the placeholders each one carries

The work directory is never edited in place while the rail runs (bash reads a script incrementally:
overwriting a running script corrupts its execution past the file offset). install.py therefore
refuses to write while a unit of the rail is active.
"""

from __future__ import annotations

import argparse
import importlib.util
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
ENV_PREFIX = "TG_HW_"
PLACEHOLDER = re.compile(r"@@([A-Z0-9_]+)@@")
# The three key fixtures default to the one owner (lib/tollgate_rs.py): public test keys of
# tollgate-rs's own topologies, controlling nothing but a mint that gives its vouchers away.
KEY_DEFAULTS = {"GWKEY": "GATEWAY_SECRET", "GWPUB": "GATEWAY_PUBKEY", "CLKEY": "CLIENT_SECRET"}
RAIL_UNITS = "tg-v2-*"


class RailError(RuntimeError):
    pass


def templates() -> list[tuple[Path, str]]:
    """(template, path relative to the work directory). Flat rail files, the probes, the assets, the bench lock."""
    out: list[tuple[Path, str]] = []
    out += [(p, p.name) for p in sorted(HERE.glob("tg-v2-hw-*")) if p.is_file()]
    out += [(p, f"probes/{p.name}") for p in sorted((HERE / "probes").glob("*.sh"))]
    out += [(p, f"tg-v2-hw/{p.name}") for p in sorted((HERE / "assets").glob("*")) if p.is_file()]
    # The bench lease lives outside the rail (lib/bench_lock.py's CLI, shared with the other bench lanes) and
    # carries no placeholder: the runner calls it as tg-v2-hw-bench-lease from the work directory. Installed
    # there the CLI imports lib.bench_lock from its own directory, so the library is rendered beside it.
    bench_lease, bench_lock = REPO / "scripts" / "hw-bench-lease", REPO / "lib" / "bench_lock.py"
    for path in (bench_lease, bench_lock):
        if not path.is_file():
            raise RailError(f"missing: {path} (the bench lease the runner locks)")
    out.append((bench_lease, "tg-v2-hw-bench-lease"))
    out.append((bench_lock, "lib/bench_lock.py"))
    return out


def placeholders() -> dict[str, set[str]]:
    """placeholder name -> the templates that carry it"""
    found: dict[str, set[str]] = {}
    for path, rel in templates():
        for name in PLACEHOLDER.findall(path.read_text()):
            found.setdefault(name, set()).add(rel)
    return found


def load_env(path: Path | None) -> dict[str, str]:
    """KEY=VALUE lines, ``#`` comments, optional single or double quotes around the value."""
    env: dict[str, str] = {}
    if path is None or not path.exists():
        return env
    for lineno, raw in enumerate(path.read_text().splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if not key.startswith(ENV_PREFIX):
            raise RailError(f"{path}:{lineno}: keys start with {ENV_PREFIX}: '{key}'")
        env[key] = value
    return env


def resolve(env: dict[str, str], names: set[str]) -> dict[str, str]:
    """placeholder name -> value; the key fixtures fall back to lib/tollgate_rs.py."""
    sys.path.insert(0, str(REPO))
    try:
        spec = importlib.util.find_spec("lib.tollgate_rs")
        owner = importlib.util.module_from_spec(spec)
        assert spec.loader is not None  # for the type checker; a package always has a loader
        spec.loader.exec_module(owner)
    except (ImportError, AttributeError):  # pragma: no cover - the checkout is broken
        owner = None
    values, missing = {}, []
    for name in sorted(names):
        value = env.get(ENV_PREFIX + name, "")
        if not value and name in KEY_DEFAULTS:
            value = str(getattr(owner, KEY_DEFAULTS[name], "")) if owner else ""
        if not value:
            missing.append(name)
        values[name] = value
    if missing:
        raise RailError(
            "no value for: " + ", ".join(f"{ENV_PREFIX}{n}" for n in missing) + f" (lab env file; see {HERE / '.env.example'})"
        )
    return values


def render(text: str, values: dict[str, str], rel: str) -> str:
    used: set[str] = set()

    def sub(match: re.Match[str]) -> str:
        used.add(match.group(1))
        return values[match.group(1)]

    out = PLACEHOLDER.sub(sub, text)
    if "@@" in out:
        raise RailError(f"{rel}: a placeholder is left over after rendering")
    return out


def rail_active() -> list[str]:
    """Units of the rail that are active right now (a script of a running unit must not be replaced)."""
    try:
        proc = subprocess.run(
            ["systemctl", "list-units", "--all", "--no-legend", "--plain", RAIL_UNITS],
            capture_output=True,
            text=True,
            timeout=20,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    active = []
    for line in proc.stdout.splitlines():
        cols = line.split()
        if len(cols) >= 3 and cols[2] in ("active", "activating", "reloading"):
            active.append(cols[0])
    return active


def check(env_path: Path | None) -> dict[str, str]:
    """Validate templates and env without writing. Without a lab env every placeholder gets a synthetic
    value (what CI does: it proves the templates are well-formed, not that a lab is configured)."""
    names = set(placeholders())
    if env_path is None:
        return {name: f"synthetic-{name.lower()}" for name in sorted(names)}
    return resolve(load_env(env_path), names)


def install(work: Path, env_path: Path | None, force: bool = False) -> list[str]:
    values = check(env_path)
    active = rail_active() if work == Path("/tmp/opencode") else []
    if active and not force:
        raise RailError(
            "units of the rail are active (" + ", ".join(active) + "): a running script must not be replaced; "
            "stop them first, or pass --force when you know they hold no script open"
        )
    written = []
    for path, rel in templates():
        target = work / rel
        data = render(path.read_text(), values, rel)
        if target.exists() and target.read_text() == data:
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile("w", dir=target.parent, delete=False) as tmp:
            tmp.write(data)
            os.chmod(tmp.name, 0o755)
        os.replace(tmp.name, target)  # atomic: never a half-written script
        written.append(rel)
    return written


def verify(work: Path, env_path: Path | None) -> list[str]:
    """Files in the work directory that differ from this checkout."""
    values = check(env_path)
    drift = []
    for path, rel in templates():
        target = work / rel
        if not target.exists():
            drift.append(f"{rel}: missing")
        elif target.read_text() != render(path.read_text(), values, rel):
            drift.append(f"{rel}: differs")
    return drift


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--work", default="/tmp/opencode", type=Path, help="work directory (default /tmp/opencode)")
    parser.add_argument("--env", type=Path, help="lab env file (default .env.local next to this script)")
    parser.add_argument("--no-env", action="store_true", help="validate with synthetic values (no lab configured)")
    parser.add_argument("--verify", action="store_true", help="compare the work directory with this checkout")
    parser.add_argument("--check", action="store_true", help="validate only, write nothing")
    parser.add_argument("--list", action="store_true", help="list templates and placeholders")
    parser.add_argument("--force", action="store_true", help="write even while units of the rail are active")
    args = parser.parse_args(argv)
    env_path = None if args.no_env else (args.env or HERE / ".env.local")
    try:
        if args.list:
            for name, rels in sorted(placeholders().items()):
                print(f"@@{name}@@  {len(rels)} file(s): {' '.join(sorted(rels))[:150]}")
            return 0
        if args.verify:
            drift = verify(args.work, env_path)
            if drift:
                print("WORK DIRECTORY DIFFERS from this checkout:\n  " + "\n  ".join(drift))
                return 1
            print(f"ok: {args.work} holds exactly what this checkout renders ({len(templates())} files)")
            return 0
        if args.check:
            values = check(env_path)
            print(f"ok: {len(templates())} templates, {len(values)} placeholders resolve"
                  + (f" from {env_path}" if env_path else " (synthetic: no lab env)"))
            return 0
        written = install(args.work, env_path, args.force)
        print(f"installed {len(written)} file(s) into {args.work}" + (f": {' '.join(written)}" if written else " (unchanged)"))
        return 0
    except RailError as exc:
        print(f"install: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
