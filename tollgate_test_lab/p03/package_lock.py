"""Fail-closed comparison of the complete installed Debian package inventory."""

from __future__ import annotations

import argparse
import subprocess
from pathlib import Path


FORMAT = "${Package}\t${Architecture}\t${Version}\n"


def inventory(text: str) -> dict[tuple[str, str], str]:
    packages = {}
    for line in text.splitlines():
        fields = line.split("\t")
        if len(fields) != 3 or not all(fields):
            raise ValueError("package inventory requires name, architecture and version")
        name, arch, version = fields
        key = (name, arch)
        if key in packages:
            raise ValueError(f"duplicate package: {name}:{arch}")
        packages[key] = version
    if not packages:
        raise ValueError("empty package inventory")
    return packages


def verify(expected: str, actual: str) -> None:
    locked = inventory(expected)
    installed = inventory(actual)
    if locked != installed:
        missing = sorted(set(locked) - set(installed))
        extra = sorted(set(installed) - set(locked))
        changed = sorted(k for k in locked.keys() & installed.keys()
                         if locked[k] != installed[k])
        raise ValueError(f"package lock drift: missing={missing}, extra={extra}, changed={changed}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("lock", type=Path)
    args = parser.parse_args()
    actual = subprocess.check_output(["dpkg-query", "-W", "-f=" + FORMAT], text=True)
    verify(args.lock.read_text(), actual)
    print("Complete package inventory matches lock")


if __name__ == "__main__":
    main()
