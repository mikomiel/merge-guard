"""Publish the draft GitHub Release of one tag. This is the last step of a release.

Every other channel is ready before this step, so a visible release means that each
way to install it works. A published release is immutable, so the draft must first hold
exactly the files of this run. A second run changes nothing and only checks it.
"""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

CHECKSUMS = "SHA256SUMS"
# GitHub replaces other characters in the name of an asset.
FILE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*", re.ASCII)
# The project and the version. A wheel can have a build number before its three tags.
WHEEL = re.compile(r"([^-]+)-([^-]+)(?:-[^-]+)?(?:-[^-]+){3}\.whl")
SDIST = re.compile(r"(.+)-([^-]+)\.tar\.gz")
ATTEMPTS = 12
PAUSE_SECONDS = 10
API_SECONDS = 60
# A large file on a slow line needs more time than any other call.
UPLOAD_SECONDS = 600
PYPI_BYTES = 4 * 1024 * 1024


class Refused(Exception):
    """The release must not be published. The message starts with a stable code."""


def _api(*args: str) -> Any:
    command = ["gh", "api", "--hostname", "github.com", *args]
    limit = UPLOAD_SECONDS if "--input" in args else API_SECONDS
    try:
        result = subprocess.run(
            command, capture_output=True, text=True, check=False, timeout=limit)
        if result.returncode != 0:
            raise Refused(f"github_failed: {args[-1]}: {result.stderr.strip()}")
        return json.loads(result.stdout) if result.stdout.strip() else None
    except subprocess.TimeoutExpired as error:
        raise Refused(f"github_failed: {args[-1]}: no answer in {limit} seconds") from error
    except (OSError, ValueError, RecursionError) as error:
        raise Refused(f"github_failed: {args[-1]}: {error}") from error


def _wait(read: Callable[[], Any], ready: Callable[[Any], bool]) -> Any:
    """Read until *ready*, because GitHub and PyPI show a write with a delay."""
    for attempt in range(ATTEMPTS):
        if attempt:
            time.sleep(PAUSE_SECONDS)
        value = read()
        if ready(value):
            break
    return value


def gather(artifacts: Path, directory: Path) -> None:
    """Move the downloaded files into *directory*, and refuse a name that two of them share.

    The download gives each of several artifacts a folder with the artifact name, and
    unpacks a single artifact straight into *artifacts*. The layout does not say which
    it was, so a single artifact that holds only ``release-*`` folders is read like the first.
    """
    entries = sorted(artifacts.iterdir()) if artifacts.is_dir() else []
    if all(e.name.startswith("release-") and e.is_dir() and not e.is_symlink() for e in entries):
        entries = [path for folder in entries for path in sorted(folder.iterdir())]
    directory.mkdir(exist_ok=True)
    for path in entries:
        target = directory / path.name
        if os.path.lexists(target):
            raise Refused(f"file_duplicate: two artifacts hold a file named {path.name}")
        path.rename(target)


def digests(directory: Path) -> dict[str, str]:
    """The SHA-256 of each file in *directory*, by name."""
    found = {}
    for path in sorted(directory.iterdir()):
        if path.is_symlink() or not path.is_file() or not FILE_NAME.fullmatch(path.name):
            raise Refused(f"file_unusable: {path.name} is not a plain file with a portable name")
        with path.open("rb") as handle:
            found[path.name] = hashlib.file_digest(handle, "sha256").hexdigest()
    return found


def write_checksums(directory: Path) -> None:
    files = digests(directory) if directory.is_dir() else {}
    if not files or CHECKSUMS in files:
        raise Refused(f"files_missing: the build jobs gave no files, or their own {CHECKSUMS}")
    text = "".join(f"{digest}  {name}\n" for name, digest in files.items())
    (directory / CHECKSUMS).write_text(text, encoding="utf-8")
    print(text, end="")


def distributions(project: str, version: str, files: dict[str, str]) -> dict[str, str]:
    """The wheels and the sdist of *project* in *files*. Other archives do not go to PyPI."""

    def plain(name: str) -> str:
        return re.sub(r"[-_.]+", "-", name).lower()

    def ours(name: str) -> bool:
        match = WHEEL.fullmatch(name) or SDIST.fullmatch(name)
        return bool(match) and (plain(match[1]), match[2]) == (plain(project), version)

    return {name: digest for name, digest in files.items() if ours(name)}


def check_pypi(project: str, version: str, files: dict[str, str]) -> None:
    """PyPI must serve every wheel and the sdist, if any, of this run, and nothing else."""
    built = distributions(project, version, files)
    if not any(name.endswith(".whl") for name in built):
        raise Refused(f"pypi_mismatch: this run has no wheel of {project} {version}")

    def read() -> dict[str, str]:
        url = f"https://pypi.org/pypi/{project}/{version}/json"
        # An answer that cannot be read counts as no file, so the next attempt reads again.
        try:
            with urllib.request.urlopen(url, timeout=30) as response:
                body = response.read(PYPI_BYTES + 1)
            if len(body) > PYPI_BYTES:
                return {}
            served = json.loads(body)["urls"]
            return {item["filename"]: item["digests"]["sha256"] for item in served}
        except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError,
                RecursionError):
            return {}

    if _wait(read, lambda served: served == built) != built:
        raise Refused(f"pypi_mismatch: PyPI does not serve the files of {project} {version}")


class Release:
    def __init__(self, repository: str, tag: str, sha: str) -> None:
        self.repo = f"repos/{repository}"
        self.tag, self.sha = tag, sha
        self.path = f"{self.repo}/releases/{self._find()}"

    def _find(self) -> int:
        """A draft has no lookup by tag, so the list of releases is the only way."""

        def read() -> list[int]:
            pages = _api("--paginate", "--slurp", f"{self.repo}/releases?per_page=100")
            return [item["id"] for page in pages for item in page if item["tag_name"] == self.tag]

        found = _wait(read, bool)
        if len(found) != 1:
            raise Refused(f"release_missing: {len(found)} releases have the tag {self.tag}, not 1")
        return found[0]

    def read(self) -> dict[str, Any]:
        return _api(self.path)

    def check_tag(self) -> None:
        target = _api(f"{self.repo}/git/ref/tags/{self.tag}")["object"]
        if (target["type"], target["sha"]) != ("commit", self.sha):
            raise Refused(f"tag_moved: {self.tag} does not name {self.sha}")

    def check_assets(self, files: dict[str, str]) -> None:
        expected = {name: f"sha256:{digest}" for name, digest in files.items()}

        def read() -> dict[str, str | None]:
            return {asset["name"]: asset.get("digest") for asset in self.read()["assets"]}

        if _wait(read, lambda held: held == expected) != expected:
            raise Refused(f"assets_mismatch: {self.tag} does not hold exactly the built files")

    def replace_assets(self, directory: Path | None, files: dict[str, str]) -> None:
        """Empty the draft first: a failed run can leave a broken upload behind."""
        for asset in self.read()["assets"]:
            _api("--method", "DELETE", f"{self.repo}/releases/assets/{asset['id']}")
        for name in files:
            _api(
                "--method", "POST", "-H", "Content-Type: application/octet-stream",
                "--input", str(directory / name),
                f"https://uploads.github.com/{self.path}/assets?name={name}",
            )

    def publish(self) -> None:
        # The edit names the tag, because the API drops the tag of a draft otherwise.
        # `legacy` lets GitHub keep the highest version as the latest release. The
        # default would give that place to a repeated run of an older release.
        try:
            _api(
                "--method", "PATCH", "-f", f"tag_name={self.tag}", "-F", "draft=false",
                "-f", "make_latest=legacy", self.path,
            )
        except Refused as refusal:
            if not isinstance(refusal.__cause__, subprocess.TimeoutExpired):
                raise
            raise Refused(
                f"github_failed: the result of publishing {self.tag} is unknown. GitHub gave no "
                "answer in time. Run the failed jobs again: the new run checks the release"
            ) from refusal


def finalize(repository: str, tag: str, sha: str, directory: Path | None, pypi: str) -> None:
    files = digests(directory) if directory else {}
    if pypi:
        check_pypi(pypi, tag.removeprefix("v"), files)
    release = Release(repository, tag, sha)
    release.check_tag()
    state = release.read()
    if state["prerelease"]:
        raise Refused(f"prerelease: {tag} is a pre-release")
    if state["draft"]:
        release.replace_assets(directory, files)
        release.check_assets(files)
        release.check_tag()
        release.publish()
    published = _wait(release.read, lambda now: not now["draft"] and now.get("immutable") is True)
    if published["draft"] or published.get("immutable") is not True:
        raise Refused(f"not_immutable: {tag} is not an immutable published release")
    release.check_assets(files)
    release.check_tag()
    print(f"{tag} is published with {len(files)} files")


def main(argv: list[str]) -> int:
    directory = Path(os.environ["RELEASE_FILES"]) if os.environ["RELEASE_FILES"] else None
    try:
        if argv == ["checksums"]:
            gather(Path(os.environ["RELEASE_ARTIFACTS"]), directory)
            write_checksums(directory)
        else:
            finalize(
                os.environ["GITHUB_REPOSITORY"],
                os.environ["GITHUB_REF"].removeprefix("refs/tags/"),
                os.environ["GITHUB_SHA"],
                directory,
                os.environ["PYPI_PROJECT"],
            )
    except Refused as refusal:
        print(f"::error::release_finalize_refused: {refusal}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
