"""Which pull requests could land together, and what their combined tree is.

These functions decide and calculate only. They read no forge and move no ref.
docs/design/batch.md has the reasons for each rule.
"""

from __future__ import annotations

import os
import subprocess
import tempfile
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

from .policy import Unusable, valid_sha

GIT_TIMEOUT_SECONDS = 60
#: The commits between two merges need an identity. They are deleted with the scratch.
_IDENTITY = {f"GIT_{role}_{field}": value for role in ("AUTHOR", "COMMITTER")
             for field, value in (("NAME", "merge-guard"), ("EMAIL", "batch@example.invalid"))}


@dataclass(frozen=True)
class Candidate:
    """One open pull request, as the gate sees it."""

    number: int
    head: str
    #: Every changed path, with both names of a rename. None: unknown or cut off.
    paths: tuple[str, ...] | None
    #: The change needs a human decision.
    sensitive: bool
    #: The gate's own code when the pull request is not ready, otherwise None.
    reason: str | None = None


@dataclass(frozen=True)
class Plan:
    #: Two or more members, oldest first, or nothing.
    members: tuple[Candidate, ...]
    #: One reason for each candidate that is not a member, by number.
    left_out: dict[int, str]


def _usable(candidate: object) -> bool:
    if not isinstance(candidate, Candidate):
        return False
    paths, reason = candidate.paths, candidate.reason
    return (type(candidate.number) is int and candidate.number > 0
            and valid_sha(candidate.head)
            and type(candidate.sensitive) is bool
            and (reason is None or (isinstance(reason, str) and reason != ""))
            and (paths is None or (
                isinstance(paths, tuple) and paths != ()
                and all(isinstance(path, str) and not {"", ".", ".."} & set(path.split("/"))
                        for path in paths))))


def _parents(path: str) -> set[str]:
    parts = path.split("/")
    return {"/".join(parts[:end]) for end in range(1, len(parts))}


def plan(candidates: Iterable[Candidate], max_size: int) -> Plan:
    """Take the oldest candidates that can land together, up to ``max_size``."""
    if type(max_size) is not int or max_size < 2:
        raise Unusable("batch_size_invalid")
    found = list(candidates)
    if (not all(_usable(item) for item in found)
            or len({item.number for item in found}) != len(found)):
        raise Unusable("batch_candidate_invalid")
    heads = Counter(item.head for item in found)
    members: list[Candidate] = []
    left_out: dict[int, str] = {}
    taken: set[str] = set()
    taken_parents: set[str] = set()
    for item in sorted(found, key=lambda one: one.number):
        if item.reason is not None:
            left_out[item.number] = item.reason
        elif heads[item.head] > 1:
            left_out[item.number] = "batch_head_shared"
        elif item.paths is None:
            left_out[item.number] = "batch_paths_unknown"
        elif item.sensitive:
            left_out[item.number] = "batch_sensitive"
        else:
            paths = set(item.paths)
            parents = set().union(*map(_parents, paths))
            # A path that is a folder in another member cannot exist next to it.
            if taken & (paths | parents) or taken_parents & paths:
                left_out[item.number] = "batch_path_shared"
            elif len(members) == max_size:
                left_out[item.number] = "batch_full"
            else:
                members.append(item)
                taken |= paths
                taken_parents |= parents
    if len(members) == 1:
        # One ready pull request is an ordinary merge.
        left_out[members.pop().number] = "batch_alone"
    return Plan(tuple(members), left_out)


def _git(repository: Path, *args: str, **settings: str) -> tuple[int, str]:
    """Run git. A GIT_* variable of the caller could name another repository."""
    inherited = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    done = subprocess.run(["git", "-C", str(repository), *args], capture_output=True,
                          text=True, errors="replace", timeout=GIT_TIMEOUT_SECONDS,
                          check=False, env={**inherited, **settings})
    return done.returncode, done.stdout


def combine(clone: Path, base: str, members: Sequence[Candidate]) -> str:
    """The tree of ``members`` merged one after the other on ``base``.

    Only the commits decide the tree. The merges run in an empty scratch
    repository that reads the objects of ``clone``, so the configuration,
    attributes, replace refs and grafts of the clone have no effect, and nothing
    is written to it.
    """
    if not members or not valid_sha(base) or not all(_usable(item) for item in members):
        raise Unusable("batch_candidate_invalid")
    try:
        with tempfile.TemporaryDirectory(prefix="merge-guard-") as scratch:
            return _merge(clone, Path(scratch), base, members)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise Unusable("batch_git_failed") from exc


def _merge(clone: Path, scratch: Path, base: str, members: Sequence[Candidate]) -> str:
    status, output = _git(clone, "rev-parse", "--path-format=absolute",
                          "--is-shallow-repository", "--git-path", "objects")
    shallow, _, objects = output.removesuffix("\n").partition("\n")
    if status != 0:
        raise Unusable("batch_git_failed")
    if shallow != "false":
        # Without the full history git can take an older merge base and lose a change.
        raise Unusable("batch_clone_shallow")
    settings = {**_IDENTITY, "HOME": str(scratch), "XDG_CONFIG_HOME": str(scratch),
                "GIT_CONFIG_NOSYSTEM": "1", "GIT_ATTR_NOSYSTEM": "1"}
    if _git(scratch, "init", "--quiet", "--bare", "--object-format=sha1", "--template=",
            **settings)[0] != 0:
        raise Unusable("batch_git_failed")
    alternates = scratch / "objects/info/alternates"
    alternates.parent.mkdir(exist_ok=True)
    alternates.write_text(f"{objects}\n", encoding="utf-8")
    tip = base
    for item in members:
        # Like a merge in a checkout of the tip, this reads the attributes of the tip.
        status, output = _git(scratch, f"--attr-source={tip}", "merge-tree", "--write-tree",
                              tip, item.head, **settings)
        # A conflict exits with 1 and still prints a tree on its first line.
        # Another failure prints no tree, and a clean merge prints only the tree.
        if status == 1 and valid_sha(output.partition("\n")[0]):
            raise Unusable(f"batch_conflict: pull request #{item.number}")
        tree = output.removesuffix("\n")
        if status != 0 or not valid_sha(tree):
            raise Unusable("batch_git_failed")
        status, output = _git(scratch, "commit-tree", tree, "-p", tip, "-p", item.head,
                              "-m", f"Merge pull request #{item.number}", **settings)
        tip = output.removesuffix("\n")
        if status != 0 or not valid_sha(tip):
            raise Unusable("batch_git_failed")
    return tree


def verify(clone: Path, base: str, members: Sequence[Candidate], tree: str) -> None:
    """Refuse unless ``tree`` is the tree that :func:`combine` calculates again."""
    if combine(clone, base, members) != tree:
        raise Unusable("batch_tree_mismatch")


def split(members: Sequence[Candidate]) -> tuple[tuple[Candidate, ...], tuple[Candidate, ...]]:
    """Both halves of a failed batch, in the same order."""
    if len(members) < 2:
        raise Unusable("batch_size_invalid")
    middle = (len(members) + 1) // 2
    return tuple(members[:middle]), tuple(members[middle:])
