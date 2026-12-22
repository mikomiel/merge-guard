"""Publish the draft GitHub Release of one tag. This is the last step of a release.

Every other channel is ready before this step, so a visible release means that each
way to install it works. A published release is immutable, so a second run changes
nothing and only checks it.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from collections.abc import Callable
from typing import Any

ATTEMPTS = 12
PAUSE_SECONDS = 10


class Refused(Exception):
    """The release must not be published. The message starts with a stable code."""


def _api(*args: str) -> Any:
    result = subprocess.run(["gh", "api", *args], capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise Refused(f"github_failed: {args[-1]}: {result.stderr.strip()}")
    return json.loads(result.stdout) if result.stdout.strip() else None


def _wait(read: Callable[[], Any], ready: Callable[[Any], bool]) -> Any:
    """Read until *ready*, because GitHub shows a write with a delay."""
    for attempt in range(ATTEMPTS):
        if attempt:
            time.sleep(PAUSE_SECONDS)
        value = read()
        if ready(value):
            break
    return value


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

    def publish(self) -> None:
        # The edit names the tag, because the API drops the tag of a draft otherwise.
        # `legacy` lets GitHub keep the highest version as the latest release. The
        # default would give that place to a repeated run of an older release.
        _api(
            "--method", "PATCH", "-f", f"tag_name={self.tag}", "-F", "draft=false",
            "-f", "make_latest=legacy", self.path,
        )


def finalize(repository: str, tag: str, sha: str) -> None:
    release = Release(repository, tag, sha)
    release.check_tag()
    state = release.read()
    if state["prerelease"]:
        raise Refused(f"prerelease: {tag} is a pre-release")
    if state["assets"]:
        raise Refused(f"assets_unexpected: {tag} holds files that this run did not build")
    if state["draft"]:
        release.publish()
    published = _wait(release.read, lambda now: not now["draft"] and now.get("immutable") is True)
    if published["draft"] or published.get("immutable") is not True:
        raise Refused(f"not_immutable: {tag} is not an immutable published release")
    release.check_tag()
    print(f"{tag} is published")


def main() -> int:
    try:
        finalize(
            os.environ["GITHUB_REPOSITORY"],
            os.environ["GITHUB_REF"].removeprefix("refs/tags/"),
            os.environ["GITHUB_SHA"],
        )
    except Refused as refusal:
        print(f"::error::release_finalize_refused: {refusal}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
