"""Build the Go programs of a release, prove their version and archive them with their licences.

A release must never carry a wrong or empty version. Without a version variable, Go itself
must record ``v<version>`` of an unmodified checkout in the binary. With one, the linker must
have set the variable.
The same commit and Go version give the same bytes. Nothing that is built here runs.
"""

from __future__ import annotations

import gzip
import io
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

VERSION = re.compile(r"(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)", re.ASCII)
PACKAGE = re.compile(r"\.(/[A-Za-z0-9_][A-Za-z0-9._-]*)*", re.ASCII)
TARGET = re.compile(r"[a-z0-9]+/[a-z0-9]+", re.ASCII)
# An import path, or `main`, and the name of the variable.
VARIABLE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._~/-]*\.[A-Za-z_]\w*", re.ASCII)
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*", re.ASCII)
# `LICENSE`, `LICENSE-APACHE-2.0`, `LICENSE.txt` or `COPYING.LESSER`, but not `license.go`.
LEGAL = re.compile(
    r"(LICEN[CS]ES?|COPYING|NOTICES?|PATENTS)([-_][A-Z0-9_+-]+(\.\d+)*)?"
    r"(\.(TXT|MD|MARKDOWN|RST|ADOC|HTML|LESSER|LGPL|GPL|MIT|BSD|ISC|APACHE|MPL))?",
    re.ASCII,
)
MODULES = "{{with .Module}}{{if not .Main}}{{.Path}}\t{{.Dir}}{{end}}{{end}}"


class Refused(Exception):
    """The programs must not be released. The message starts with a stable code."""


@dataclass
class Build:
    """One program for one target. Every writer, an archive or later a wheel, reads this."""

    name: str
    goos: str
    goarch: str
    program: str
    files: dict[str, bytes]  # by path: the program and the licenses/ tree


def _run(*command: str, cwd: Path, env: dict[str, str] | None = None) -> str:
    done = subprocess.run(command, cwd=cwd, env=env, capture_output=True, text=True, check=False)
    if done.returncode != 0:
        print(done.stdout + done.stderr, end="")
        raise Refused(f"command_failed: {' '.join(command[:3])}")
    return done.stdout


def _lines(value: str, pattern: re.Pattern[str], code: str) -> list[str]:
    found = [line.strip() for line in value.splitlines() if line.strip()]
    if not found or len(set(found)) != len(found) or not all(map(pattern.fullmatch, found)):
        raise Refused(f"{code}: {value!r} is not a list of unique, valid lines")
    return found


def _environment(**target: str) -> dict[str, str]:
    fixed = {"CGO_ENABLED": "0", "GOFLAGS": "-mod=readonly", "GOTOOLCHAIN": "local"}
    # A go.work file would turn other modules into the main module, without their licences.
    return os.environ | fixed | {"GOWORK": "off"} | target


def license_files(module: str, directory: Path) -> dict[str, bytes]:
    """The licence and notice files at the top of *directory*, by name."""
    found = {
        path.name: path.read_bytes()
        for path in sorted(directory.iterdir())
        if LEGAL.fullmatch(path.name.upper()) and path.is_file()
    }
    if not any(name.upper().startswith(("LICEN", "COPYING")) for name in found):
        raise Refused(f"license_missing: {module} has no LICENSE or COPYING file")
    return found


def _licenses(source: Path, package: str, root: Path, env: dict[str, str]) -> dict[str, bytes]:
    """The licences of the repository, the Go library and each module that is linked in."""
    goroot = Path(_run("go", "env", "GOROOT", cwd=source, env=env).strip())
    listed = _run("go", "list", "-deps", "-f", MODULES, package, cwd=source, env=env)
    modules = {"": root, "go": goroot}
    modules |= dict(line.split("\t") for line in listed.splitlines() if line)
    return {
        "/".join(part for part in ("licenses", module, name) if part): content
        for module, directory in modules.items()
        for name, content in license_files(module or "the repository", Path(directory)).items()
    }


def _check_variable(
    source: Path, package: str, variable: str, env: dict[str, str], probe: Path
) -> None:
    """Refuse a variable that the linker did not set.

    The linker ignores an unknown name, an unused variable or a constant without a word.
    When it does set a variable, it adds the symbol ``<variable>.str``, which the
    unstripped *probe* build still has.
    """
    symbols = _run("go", "tool", "nm", str(probe), cwd=source, env=env)
    if not re.search(rf" {re.escape(variable)}\.str$", symbols, re.MULTILINE):
        raise Refused(f"version_variable_unknown: the linker did not set {variable} in {package}")


def build(
    source: Path, root: Path, package: str, target: str, version: str, variable: str, work: Path
) -> Build:
    """Build *package* for *target*, prove its version and collect its licences."""
    goos, goarch = target.split("/")
    env = _environment(GOOS=goos, GOARCH=goarch)
    described = _run("go", "list", "-f", "{{.Name}} {{.ImportPath}}", package, cwd=source, env=env)
    kind, path = described.split()
    # As `go install`: the last part of the import path, but not a major version.
    parts = path.split("/")
    major = len(parts) > 1 and re.fullmatch(r"v([2-9]|[1-9]\d+)", parts[-1])
    name = parts[-2] if major else parts[-1]
    if kind != "main" or not NAME.fullmatch(name):
        raise Refused(f"package_invalid: {package} is not a main package with a portable name")

    def compile_to(output: Path, ldflags: str) -> Path:
        _run("go", "build", "-trimpath", "-buildvcs=true", f"-ldflags={ldflags}",
             "-o", str(output), package, cwd=source, env=env)
        return output

    setting = f"-X {variable}={version}" if variable else ""
    program = compile_to(work / "program", f"-s -w {setting}".strip())
    recorded = _run("go", "version", "-m", str(program), cwd=source, env=env)
    if not re.search(r"^\tbuild\tvcs\.modified=false$", recorded, re.MULTILINE):
        raise Refused(f"version_unproven: {name} was not built from an unmodified Git checkout")
    if variable:
        _check_variable(source, package, variable, env, compile_to(work / "probe", setting))
    else:
        module = re.search(r"^\tmod\t\S+\t(\S+)", recorded, re.MULTILINE)
        if not module or module[1] != f"v{version}":
            raise Refused(
                f"version_unproven: {name} records {module[1] if module else 'no version'}, not "
                f"v{version}; fetch the tags, or name a version-variable for a subdirectory module"
            )
    binary = name + (".exe" if goos == "windows" else "")
    files = {binary: program.read_bytes(), **_licenses(source, package, root, env)}
    if any(str(parent) in files for path in files for parent in PurePosixPath(path).parents):
        raise Refused(f"package_invalid: {name} has the name of a directory in its archive")
    return Build(name, goos, goarch, binary, files)


def write(built: Build, version: str, output: Path, epoch: int) -> None:
    """Write the directory and its ``tar.gz``, with bytes that depend on the build alone."""
    top = f"{built.name}_{version}_{built.goos}_{built.goarch}"
    archive = output / f"{top}.tar.gz"
    if os.path.lexists(output / top) or os.path.lexists(archive):
        raise Refused(f"output_exists: {top} is already in the output directory")
    entries: dict[str, bytes | None] = {top: None}
    for path, content in built.files.items():
        parts = path.split("/")
        for end in range(1, len(parts)):
            entries["/".join([top, *parts[:end]])] = None
        entries[f"{top}/{path}"] = content
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w", format=tarfile.PAX_FORMAT) as tar:
        # A parent sorts before what it holds, so it exists when its files are written.
        for path, content in sorted(entries.items()):
            info = tarfile.TarInfo(path)
            info.mtime = epoch
            executable = content is None or path == f"{top}/{built.program}"
            info.mode = 0o755 if executable else 0o644
            target = output / path
            if content is None:
                info.type = tarfile.DIRTYPE
                target.mkdir()
                tar.addfile(info)
            else:
                info.size = len(content)
                target.write_bytes(content)
                tar.addfile(info, io.BytesIO(content))
            target.chmod(info.mode)
    with archive.open("wb") as handle, gzip.GzipFile(
        filename="", mode="wb", compresslevel=9, fileobj=handle, mtime=epoch
    ) as compressed:
        compressed.write(buffer.getvalue())
    print(archive.name)


def release(
    working_directory: str, version: str, packages: str, targets: str, output: str, variable: str
) -> None:
    if not shutil.which("go"):
        raise Refused("go_missing: `go` is not on PATH; run actions/setup-go first")
    if not VERSION.fullmatch(version):
        raise Refused(f"version_invalid: {version!r} is not X.Y.Z")
    if variable and not VARIABLE.fullmatch(variable):
        raise Refused(f"version_variable_invalid: {variable!r} is not importpath.name")
    mains = _lines(packages, PACKAGE, "packages_invalid")
    platforms = _lines(targets, TARGET, "targets_invalid")
    source = Path(working_directory or ".").resolve()
    if not source.is_dir():
        raise Refused(f"working_directory_missing: {working_directory}")
    root = Path(_run("git", "rev-parse", "--show-toplevel", cwd=source).strip()).resolve()
    destination = Path(output).resolve()
    # A file inside the checkout would also mark the next program as modified.
    if not output or destination.is_relative_to(root):
        raise Refused(f"output_inside_checkout: {output!r} must be a directory outside {root.name}")
    epoch = int(_run("git", "log", "-1", "--format=%ct", cwd=source).strip())
    with tempfile.TemporaryDirectory() as temporary:
        # Build all of them before the first file is written.
        builds = [
            build(source, root, package, target, version, variable, Path(temporary))
            for package in mains
            for target in platforms
        ]
    if len({(one.name, one.goos, one.goarch) for one in builds}) != len(builds):
        raise Refused("package_invalid: two packages have the same name")
    destination.mkdir(parents=True, exist_ok=True)
    for one in builds:
        write(one, version, destination, epoch)


def main() -> int:
    inputs = ("WORKING_DIRECTORY", "VERSION", "PACKAGES", "TARGETS", "OUTPUT", "VERSION_VARIABLE")
    try:
        release(*(os.environ.get(f"GO_{name}", "") for name in inputs))
    except Refused as refusal:
        print(f"::error::release_go_refused: {refusal}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
