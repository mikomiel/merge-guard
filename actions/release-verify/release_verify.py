"""Prove that the tag of this run is a release of ``main``, and say whether it is the latest.

Anyone who can push a tag starts a release workflow, so nothing about the tag is
trusted. Its commit must be on ``main``, and the version in its name must be the
version that the release pull request wrote into that commit. The checks read Git
objects only: no file of the tagged commit runs.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path

MAIN = "refs/remotes/origin/main"
MANIFEST = ".release-please-manifest.json"
TAG = re.compile(r"v(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)", re.ASCII)


class Refused(Exception):
    """The tag is not a release of ``main``. The message starts with a stable code."""


def _git(*args: str) -> str | None:
    result = subprocess.run(
        ["git", "--no-pager", *args], capture_output=True, text=True, check=False
    )
    return result.stdout if result.returncode == 0 else None


def _commit(ref: str) -> str | None:
    value = _git("rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")
    return value.strip() if value else None


def _versions(commit: str) -> dict[str, object]:
    """The version that each version file of *commit* names. The manifest is required.

    A ``pyproject.toml`` without a ``[project]`` table only configures tools.
    """
    found: dict[str, object] = {MANIFEST: None}
    try:
        found[MANIFEST] = json.loads(_git("show", f"{commit}:{MANIFEST}") or "")["."]
    except (ValueError, KeyError, TypeError):
        pass
    pyproject = _git("show", f"{commit}:pyproject.toml")
    if pyproject is not None:
        try:
            data = tomllib.loads(pyproject)
            if "project" in data:
                found["pyproject.toml"] = data["project"]["version"]
        except (tomllib.TOMLDecodeError, KeyError, TypeError):
            found["pyproject.toml"] = None
    return found


def check_release(tag: str) -> str:
    """Return the commit of *tag*, or refuse."""
    commit = _commit(f"refs/tags/{tag}")
    if commit is None:
        raise Refused(f"tag_missing: {tag} names no commit in this checkout")
    if (_git("cat-file", "-t", f"refs/tags/{tag}") or "").strip() != "commit":
        raise Refused(f"tag_annotated: {tag} is not a lightweight tag, as release-please makes it")
    result = subprocess.run(["git", "merge-base", "--is-ancestor", commit, MAIN], check=False)
    if result.returncode != 0:
        raise Refused(f"tag_not_on_main: {tag} ({commit}) is not on main")
    for path, version in _versions(commit).items():
        if version != tag[1:]:
            raise Refused(f"version_mismatch: {tag} does not match {version} in {path}")
    return commit


def is_latest(tag: str) -> bool:
    """True when no release of ``main`` is higher than *tag*.

    A higher tag that is not a release of ``main`` does not count, so a stray one
    cannot hold back ``latest`` for good.
    """
    listed = _git("tag", "--list", "v*")
    if listed is None:
        raise Refused("tags_unreadable: the tag list cannot be read")

    def key(name: str) -> tuple[int, ...]:
        return tuple(int(part) for part in name[1:].split("."))

    for other in filter(TAG.fullmatch, listed.split()):
        if key(other) > key(tag):
            try:
                check_release(other)
            except Refused as refusal:
                print(f"{other} does not compete for latest: {refusal}")
            else:
                return False
    return True


def verify(ref: str, sha: str) -> dict[str, str]:
    tag = ref.removeprefix("refs/tags/")
    if tag == ref or not TAG.fullmatch(tag):
        raise Refused(f"not_a_release_tag: {ref} is not refs/tags/vMAJOR.MINOR.PATCH")
    if _commit(MAIN) is None:
        raise Refused("main_missing: the checkout has no origin/main to check the tag against")
    commit = check_release(tag)
    if not commit == sha == _commit("HEAD"):
        raise Refused(f"commit_mismatch: {tag} is at {commit}, but this run is at {sha}")
    return {"version": tag[1:], "latest": "true" if is_latest(tag) else "false"}


def main() -> int:
    try:
        outputs = verify(os.environ["GITHUB_REF"], os.environ["GITHUB_SHA"])
    except Refused as refusal:
        print(f"::error::release_verify_refused: {refusal}")
        return 1
    with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as handle:
        for name, value in outputs.items():
            print(f"{name}={value}")
            handle.write(f"{name}={value}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
