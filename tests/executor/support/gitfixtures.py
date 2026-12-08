"""Shared real-git fixtures: a disposable bare origin and a working clone.

This module holds the one bare-origin-plus-clone recipe, so a test that
needs a real repository can ask for one in a line and spend its own body
on the behaviour under test.

**Why a plain module and not ``conftest.py``.**  Some of the real-git
tests are ``unittest.TestCase`` subclasses, which cannot receive pytest
fixtures, and the others are pytest functions.  A plain importable
module serves both.  A conftest registers shared fixtures and hooks, and
it must not grow fixture-building logic, so the recipe lives here, where
a test that needs a real repository can import it instead of writing the
recipe out again.

"""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

# One fixed timestamp for every commit these fixtures create.  Any value
# would do; this one is chosen only for being obviously synthetic.
FIXED_DATE = "2020-01-01T00:00:00+00:00"

# The settings that make a real-git test *reproducible* rather than merely
# runnable:
#
# * ``GIT_CONFIG_GLOBAL`` / ``GIT_CONFIG_SYSTEM`` pointed at /dev/null cut
#   the fixture off from whatever the machine's ``~/.gitconfig`` and
#   ``/etc/gitconfig`` happen to say.  Without them a developer's
#   ``init.defaultBranch``, ``core.hooksPath``, ``merge.ff = false``, or a
#   ``git`` alias silently becomes part of the test's inputs, and the test
#   passes here and fails on the next machine — or, worse, the reverse.
# * ``TZ=UTC`` plus fixed ``GIT_AUTHOR_DATE``/``GIT_COMMITTER_DATE`` pin
#   the commit object bytes, so a given fixture yields the same SHA on
#   every run.  Commit SHAs otherwise vary run to run (they hash the
#   timestamp), which makes a failure impossible to reproduce from its
#   output and rules out ever asserting on a literal SHA.
# * ``LC_ALL=C`` pins git's *message* language, so a test that reads a git
#   message does not depend on the host locale.  Without it, a localized
#   git emits its progress and error text in the host's language, and an
#   assertion on that text would pass under one locale and fail under
#   another.
DETERMINISTIC_GIT_ENV = {
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_CONFIG_SYSTEM": "/dev/null",
    "TZ": "UTC",
    "GIT_AUTHOR_DATE": FIXED_DATE,
    "GIT_COMMITTER_DATE": FIXED_DATE,
    "LC_ALL": "C",
}


def git(
    args: list[str],
    cwd: Path | str,
    *,
    check: bool = True,
) -> subprocess.CompletedProcess[str]:
    """Run one git command in *cwd* and return the completed process.

    Fixture-side only: the code under test runs its own git.  Use this to
    build and inspect the repository, never to stand in for a command the
    code under test should be issuing itself.
    """
    return subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        check=check,
        capture_output=True,
        text=True,
    )


def git_config_deterministic(path: Path | str) -> None:
    """Make *path* — and this process's git — reproducible.

    Two halves, because git splits them that way:

    * Repository-local config carries the committer identity and disables
      commit signing.  ``user.email``/``user.name`` are required for any
      commit at all; ``commit.gpgsign=false`` stops a machine that signs
      by default from blocking on a passphrase prompt.
    * ``DETERMINISTIC_GIT_ENV`` is exported into ``os.environ`` rather
      than passed per-call, because the commands that matter most are not
      ours.  The code under test starts git with no ``env=`` argument, so
      its git invocations inherit this process's environment and there is
      no seam to pass an
      env dict through.  Setting it here is what puts the code under test
      inside the same isolation as the fixture.

    That export is process-wide, so a caller running inside a larger
    session should snapshot and restore these keys (a monkeypatched
    autouse fixture does it in one line) rather than let a pinned commit
    date leak into an unrelated suite's ordering assumptions.
    """
    os.environ.update(DETERMINISTIC_GIT_ENV)
    for key, value in (
        ("user.email", "fixture@example.invalid"),
        ("user.name", "Fixture"),
        ("commit.gpgsign", "false"),
    ):
        git(["config", key, value], path)


@dataclass(frozen=True)
class OriginFixture:
    """A bare origin with one clone that has pushed one commit to it.

    A frozen dataclass rather than a tuple: a tuple's members are paths
    and a SHA in an order no reader can recover from the call site.
    """

    origin: Path
    """The bare repository. Pass ``str(...)`` where production code wants
    an origin URL — a filesystem path is exactly what ``git remote
    get-url origin`` reports back for a clone made from one."""

    clone: Path
    """A working clone of *origin*, checked out on ``main``, clean, with
    the deterministic config applied. Serves as the 'existing checkout'
    for code that operates on one."""

    sha: str
    """HEAD of the initial commit, which is also ``refs/heads/main`` on
    the origin at the moment this fixture returns."""


def make_origin(tmp_path: Path, *, clone_name: str = "clone") -> OriginFixture:
    """Create ``<tmp_path>/origin.git`` and a clone with one commit pushed.

    ``--initial-branch=main`` is not cosmetic here.  The tests, and the code
    under test, work against ``main`` in the clone and as
    ``refs/heads/main`` on the origin, so a fixture that lands on
    whatever ``init.defaultBranch`` says would fail those checks for a
    reason that has nothing to do with the code under test.
    """
    origin = tmp_path / "origin.git"
    git(["init", "--bare", "--initial-branch=main", str(origin)], tmp_path)

    clone = tmp_path / clone_name
    git(["clone", str(origin), str(clone)], tmp_path)
    git_config_deterministic(clone)

    sha = commit_file(clone, "README.md", "initial\n", "initial")
    git(["push", "origin", "main"], clone)
    return OriginFixture(origin=origin, clone=clone, sha=sha)


def clone_origin(fixture: OriginFixture, dest: Path) -> Path:
    """Make a second working clone of *fixture*'s origin at *dest*.

    Two clones of one origin is how a test represents another writer:
    advancing ``main`` from a clone the code under test does not hold is
    the only honest way to produce the races the code under test guards.
    """
    git(["clone", str(fixture.origin), str(dest)], dest.parent)
    git_config_deterministic(dest)
    return dest


def commit_file(
    repo: Path,
    relative_path: str,
    content: str,
    message: str,
) -> str:
    """Write *content*, commit it, and return the new HEAD SHA.

    Parent directories are created, so a test can commit ``a/b/c.txt`` to
    exercise a diff that reports a nested path.
    """
    target = repo / relative_path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content)
    git(["add", "--", relative_path], repo)
    git(["commit", "-m", message], repo)
    return rev_parse(repo)


def rev_parse(repo: Path, ref: str = "HEAD") -> str:
    """Resolve *ref* in *repo* to a full 40-hex SHA."""
    return git(["rev-parse", ref], repo).stdout.strip()
