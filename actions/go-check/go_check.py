"""Run the checks of one Go module, and stop at the first that fails.

Every input is checked before the first command, and no input reaches a shell.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

PACKAGE = re.compile(r"\.(/[A-Za-z0-9_][A-Za-z0-9._-]*)*", re.ASCII)
TARGET = re.compile(r"[a-z0-9]+/[a-z0-9]+", re.ASCII)
DURATION = re.compile(r"[1-9]\d*(ms|s|m|h)", re.ASCII)
FUZZ_NAME = re.compile(r"Fuzz\w*", re.ASCII)


class Refused(Exception):
    """The module does not pass. The message starts with a stable code."""


def check(working_directory: str, targets: str, timeout: str, fuzz: str, fuzz_time: str) -> None:
    if not shutil.which("go"):
        raise Refused("go_missing: `go` is not on PATH; run actions/setup-go first")
    platforms = [line.strip() for line in targets.splitlines() if line.strip()]
    if not all(map(TARGET.fullmatch, platforms)):
        raise Refused(f"targets_invalid: {targets!r} is not a list of GOOS/GOARCH")
    if not DURATION.fullmatch(timeout) or not DURATION.fullmatch(fuzz_time):
        raise Refused(f"duration_invalid: {timeout!r} and {fuzz_time!r} need a number and a unit")
    fuzzed = [line.split() for line in fuzz.splitlines() if line.strip()]
    for words in fuzzed:
        if len(words) != 2 or not PACKAGE.fullmatch(words[0]) or not FUZZ_NAME.fullmatch(words[1]):
            raise Refused(f"fuzz_invalid: {fuzz!r} is not a list of `<package> <FuzzName>`")
    source = Path(working_directory or ".")
    if not source.is_dir():
        raise Refused(f"working_directory_missing: {working_directory}")
    # As in release-go: a go.work file would check other dependencies than the release has.
    fixed = {"GOFLAGS": "-mod=readonly", "GOTOOLCHAIN": "local", "GOWORK": "off"}
    env = os.environ | fixed

    def run(*command: str, capture: bool = False, **extra: str) -> str:
        print("+", *command, *(f"({key}={value})" for key, value in extra.items()), flush=True)
        done = subprocess.run(command, cwd=source, env=env | extra, text=True, check=False,
                              stdout=subprocess.PIPE if capture else None)
        if done.returncode != 0:
            print(done.stdout or "", end="")
            raise Refused(f"check_failed: {' '.join(command[:3])}")
        return done.stdout or ""

    run("go", "mod", "tidy", "-diff")
    run("go", "mod", "verify")
    gofmt = Path(run("go", "env", "GOROOT", capture=True).strip(), "bin", "gofmt")
    unformatted = run(str(gofmt), "-l", ".", capture=True).splitlines()
    if unformatted:
        raise Refused(f"unformatted: gofmt would change {', '.join(unformatted)}")
    run("go", "vet", "./...")
    run("go", "test", "-race", "-shuffle=on", f"-timeout={timeout}", "./...", CGO_ENABLED="1")
    for target in platforms:
        goos, goarch = target.split("/")
        cross = {"GOOS": goos, "GOARCH": goarch, "CGO_ENABLED": "0"}
        run("go", "vet", "./...", **cross)
        run("go", "build", "-o", os.devnull, "./...", **cross)
    for package, name in fuzzed:
        # `go test -fuzz` succeeds when no test has the name.
        if name not in run("go", "test", f"-list=^{name}$", package, capture=True).split():
            raise Refused(f"fuzz_missing: {package} has no {name}")
        run("go", "test", "-run=^$", f"-fuzz=^{name}$", f"-fuzztime={fuzz_time}", package)


def main() -> int:
    inputs = ("WORKING_DIRECTORY", "TARGETS", "TEST_TIMEOUT", "FUZZ", "FUZZ_TIME")
    try:
        check(*(os.environ.get(f"GO_{name}", "") for name in inputs))
    except Refused as refusal:
        print(f"::error::go_check_refused: {refusal}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
